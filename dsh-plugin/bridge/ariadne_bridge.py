#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Ariadne bridge —— 给 DSH 插件的 Host 半用的结构化 JSON 通道。

与 ari/mcp_server.py 的分工：
  MCP 面向模型，返回可以直接读的文本；
  这个桥面向 UI，返回可渲染的结构化数据（节点 / 因果边 / 分组 / 统计 / 历史）。

写入一律走 ari.core 的同一批函数，和 CLI、MCP 是同一条代码路径，
不在这里重写状态机。

协议：stdin / stdout 各一行一个 JSON 对象。
  请求  {"id": 1, "op": "snapshot", "args": {"limit": 6}}
  成功  {"id": 1, "ok": true,  "value": {...}}
  失败  {"id": 1, "ok": false, "error": {"code": "...", "message": "..."}}

用法：
  python ariadne_bridge.py --project-dir F:\\Ariadne-分枝管理 [--db ...]
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

files_mod = None
leases_mod = None

# 宿主 guard 是同步的，读不了 RPC：每次租约变动都把这个快照落盘，供它同步读。
YUSHANG_LEASE_FILE = os.path.join(tempfile.gettempdir(), "dsh-ariadne-leases.json")

YUSHANG_BRIDGE_VERSION = "0.2.0"
YUSHANG_MAX_NODES = 4000
YUSHANG_ACTIVITY_LIMIT = 40
YUSHANG_GIT_TTL_SECONDS = 2.5
YUSHANG_GIT_CACHE: dict = {"key": None, "at": 0.0, "value": None}

YUSHANG_ARTIFACT = None  # (ari_core, ari_bootstrap, load_error)


def yushang_load(project_dir: str):
    """把项目目录塞进 sys.path 并导入 ari；失败时记录原因而不是直接崩掉。"""
    global YUSHANG_ARTIFACT
    if YUSHANG_ARTIFACT is not None:
        return YUSHANG_ARTIFACT
    global files_mod, leases_mod
    core = boot = None
    err = ""
    path = str(Path(project_dir).resolve())
    if path not in sys.path:
        sys.path.insert(0, path)
    try:
        from ari import core as core_mod  # noqa: WPS433
        core = core_mod
    except Exception as exc:  # pragma: no cover - 环境问题
        err = "cannot import ari.core from %s: %s" % (path, exc)
    try:
        from ari import files as files_mod
        from ari import leases as leases_mod
    except Exception as exc:
        raise YushangBridgeError("bridge-failed", "cannot import ari.files: %s" % exc)
    try:
        from ari import bootstrap as boot_mod  # noqa: WPS433
        boot = boot_mod
    except Exception:
        boot = None
    YUSHANG_ARTIFACT = (core, boot, err)
    return YUSHANG_ARTIFACT


def yushang_require():
    core, boot, err = YUSHANG_ARTIFACT if YUSHANG_ARTIFACT else (None, None, "")
    if core is None:
        raise YushangBridgeError("ariadne-import", err or "ari.core not loaded")
    return core, boot


class YushangBridgeError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def yushang_int(value, default: int, low: int, high: int) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, num))


def yushang_text(value) -> str:
    return value if isinstance(value, str) else ""


def yushang_node(core, row, blockers_map) -> dict:
    """一个节点的 UI 视图：数据库列 + 阻塞者 + 子节点计数。"""
    node_id = row["id"]
    return {
        "id": node_id,
        "type": row["type"],
        "title": row["title"],
        "detail": row["detail"],
        "status": row["status"],
        "severity": row["severity"],
        "parentId": row["parent_id"] or "",
        "acceptance": row["acceptance"],
        "invariants": row["invariants"],
        "evidence": row["evidence"],
        "resolution": row["resolution"],
        "archiveReason": row["archive_reason"],
        "mergedInto": row["merged_into"] or "",
        "parked": int(row["parked"] or 0),
        "depth": int(row["depth"] or 0),
        "createdBy": row["created_by"],
        "source": row["source"],
        "project": row["project"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
        "blockers": blockers_map.get(node_id, []),
    }


def yushang_blocker_map(core, conn) -> dict:
    """一次性算出所有未关闭节点的阻塞者，避免 N+1。"""
    out = {}
    rows = conn.execute(
        "SELECT e.to_id AS to_id, e.kind AS kind, n.id AS id, n.title AS title, "
        "n.status AS status, n.severity AS severity FROM yushang_edges e "
        "JOIN yushang_nodes n ON n.id = e.from_id "
        "WHERE e.kind IN ('blocks','depends') "
        "AND n.status NOT IN ('verified','resolved','archived','merged')"
    ).fetchall()
    for r in rows:
        out.setdefault(r["to_id"], []).append({
            "id": r["id"], "title": r["title"], "status": r["status"],
            "severity": r["severity"], "kind": r["kind"],
        })
    for value in out.values():
        value.sort(key=lambda b: core.yushang_sev_rank(b["severity"]))
    return out


def yushang_counts(core, conn, project: str = "") -> dict:
    where = " WHERE project=?" if project else ""
    args = (project,) if project else ()
    counts = {}
    for r in conn.execute(
            "SELECT status, COUNT(*) c FROM yushang_nodes" + where + " GROUP BY status", args):
        counts[r["status"]] = int(r["c"])
    return counts


def yushang_edge_list(conn) -> list:
    rows = conn.execute(
        "SELECT from_id, to_id, kind, created_at FROM yushang_edges ORDER BY created_at, from_id"
    ).fetchall()
    return [{"from": r["from_id"], "to": r["to_id"], "kind": r["kind"],
             "createdAt": r["created_at"]} for r in rows]


def yushang_activity(core, conn, limit: int = 25) -> list:
    rows = conn.execute(
        "SELECT e.seq, e.ts, e.node_id, e.action, e.actor, e.payload, n.title "
        "FROM yushang_events e LEFT JOIN yushang_nodes n ON n.id = e.node_id "
        "ORDER BY e.seq DESC LIMIT ?", (limit,)).fetchall()
    out = []
    for r in rows:
        try:
            payload = json.loads(r["payload"] or "{}")
        except ValueError:
            payload = {}
        out.append({
            "seq": int(r["seq"]), "ts": r["ts"], "nodeId": r["node_id"] or "",
            "nodeTitle": r["title"] or "", "action": r["action"], "actor": r["actor"],
            "payload": payload,
        })
    return out


def yushang_stats(core, conn) -> dict:
    counts = {}
    for r in conn.execute("SELECT status, COUNT(*) c FROM yushang_nodes GROUP BY status"):
        counts[r["status"]] = int(r["c"])
    total = sum(counts.values())
    maxdepth = conn.execute("SELECT COALESCE(MAX(depth), 0) d FROM yushang_nodes").fetchone()["d"]
    by_ai = conn.execute("SELECT COUNT(*) c FROM yushang_nodes WHERE created_by='ai'").fetchone()["c"]
    pruned = conn.execute("SELECT COUNT(*) c FROM yushang_nodes WHERE status='archived'").fetchone()["c"]
    restored = conn.execute("SELECT COUNT(*) c FROM yushang_events WHERE action='restore'").fetchone()["c"]
    dupes = conn.execute("SELECT COUNT(*) c FROM yushang_edges WHERE kind='duplicates'").fetchone()["c"]
    accepted = conn.execute("SELECT COUNT(*) c FROM yushang_events WHERE action='accept'").fetchone()["c"]
    spawn_events = conn.execute(
        "SELECT COUNT(*) c FROM yushang_events WHERE action='add_node' AND actor='ai'").fetchone()["c"]
    adopted = conn.execute(
        "SELECT COUNT(*) c FROM yushang_nodes WHERE source='adopted' AND parked=1 "
        "AND status NOT IN ('archived','merged','verified')").fetchone()["c"]
    return {
        "total": int(total),
        "counts": counts,
        "maxDepth": int(maxdepth or 0),
        "aiCreated": int(by_ai),
        "humanCreated": int(total - by_ai),
        "archived": int(pruned),
        "restored": int(restored),
        "restoreRate": (round(100.0 * restored / pruned) if pruned else None),
        "aiCandidates": int(spawn_events),
        "aiAccepted": int(accepted),
        "duplicatesBlocked": int(dupes),
        "adoptedInbox": int(adopted),
    }


def yushang_snapshot(core, conn, args) -> dict:
    project = yushang_text(args.get("project")).strip()
    limit = yushang_int(args.get("limit"), 6, 1, 50)
    where = " AND project=?" if project else ""
    pargs = (project,) if project else ()

    blockers_map = yushang_blocker_map(core, conn)
    rows = conn.execute(
        "SELECT * FROM yushang_nodes" + (" WHERE 1=1" + where if project else "") +
        " ORDER BY seq, id LIMIT ?", pargs + (YUSHANG_MAX_NODES,)).fetchall()
    nodes = [yushang_node(core, r, blockers_map) for r in rows]

    active = [n for n in nodes if n["status"] == "active" and not n["parked"]]
    active.sort(key=lambda n: n["updatedAt"], reverse=True)

    ready_all = [n for n in nodes
                 if n["status"] == "open" and not n["parked"] and not n["blockers"]]
    ready_all.sort(key=lambda n: (core.yushang_sev_rank(n["severity"]), n["createdAt"]))
    ready = ready_all[:limit]

    blocked = [n for n in nodes if n["status"] == "blocked" and not n["parked"]]
    blocked.sort(key=lambda n: (core.yushang_sev_rank(n["severity"]), n["createdAt"]))
    blocked = blocked[:5]

    proposed = [n for n in nodes if n["status"] == "proposed" and not n["parked"]]
    proposed.sort(key=lambda n: n["createdAt"])
    proposed = proposed[:5]

    inbox_nodes = [n for n in nodes
                   if n["source"] == "adopted" and n["parked"]
                   and n["status"] not in ("archived", "merged", "verified")]
    inbox_nodes.sort(key=lambda n: (core.yushang_sev_rank(n["severity"]), n["id"]))
    inbox_high = sum(1 for n in inbox_nodes if n["severity"] == "high")

    projects = [r["project"] for r in conn.execute(
        "SELECT DISTINCT project FROM yushang_nodes ORDER BY project").fetchall()]

    git_info = yushang_git_info(yushang_workspace(), yushang_db_path(conn), rows)
    for node in nodes:
        node["git"] = git_info["nodes"].get(node["id"], "")

    return {
        "bridgeVersion": YUSHANG_BRIDGE_VERSION,
        "db": yushang_db_path(conn),
        "workspace": yushang_workspace(),
        "ariSource": yushang_ari_source(),
        "ledger": yushang_ledger(),
        "generatedAt": core.yushang_now(),
        "filters": {"project": project, "limit": limit},
        "capabilities": {
            "statuses": list(core.YUSHANG_STATUSES),
            "types": list(core.YUSHANG_TYPES),
            "severities": list(core.YUSHANG_SEVERITIES),
            "edgeKinds": list(core.YUSHANG_EDGE_KINDS),
            "pruneActions": ["archive", "defer", "merge"],
            "maxDepth": core.YUSHANG_MAX_DEPTH,
        },
        "projects": projects,
        "counts": yushang_counts(core, conn, project),
        "stats": yushang_stats(core, conn),
        "git": git_info,
        "leases": leases_mod.yushang_lease_list(conn),
        "active": active,
        "next": ready,
        "nextTotal": len(ready_all),
        "blocked": blocked,
        "proposed": proposed,
        "inbox": {"count": len(inbox_nodes), "high": inbox_high, "items": inbox_nodes[:5]},
        "nodes": nodes,
        "edges": yushang_edge_list(conn),
        "activity": yushang_activity(core, conn, 20),
    }


def yushang_node_detail(core, conn, args) -> dict:
    node_id = yushang_text(args.get("id")).strip()
    if not node_id:
        raise YushangBridgeError("bad-request", "id is required")
    row = core.yushang_row(conn, node_id)
    blockers_map = yushang_blocker_map(core, conn)
    node = yushang_node(core, row, blockers_map)
    node["git"] = yushang_git_info(yushang_workspace(), yushang_db_path(conn), [row])["nodes"].get(node_id, "")
    node["path"] = core.yushang_path(conn, row)
    node["children"] = [
        {"id": k["id"], "title": k["title"], "status": k["status"],
         "severity": k["severity"], "type": k["type"], "parked": int(k["parked"] or 0)}
        for k in core.yushang_children(conn, node_id)
    ]
    node["edgesOut"] = [
        {"kind": r["kind"], "id": r["id"], "title": r["title"], "status": r["status"]}
        for r in conn.execute(
            "SELECT e.kind, n.id, n.title, n.status FROM yushang_edges e "
            "JOIN yushang_nodes n ON n.id = e.to_id WHERE e.from_id=? ORDER BY e.kind",
            (node_id,)).fetchall()]
    node["edgesIn"] = [
        {"kind": r["kind"], "id": r["id"], "title": r["title"], "status": r["status"]}
        for r in conn.execute(
            "SELECT e.kind, n.id, n.title, n.status FROM yushang_edges e "
            "JOIN yushang_nodes n ON n.id = e.from_id WHERE e.to_id=? ORDER BY e.kind",
            (node_id,)).fetchall()]
    node["history"] = [
        {"seq": int(r["seq"]), "ts": r["ts"], "action": r["action"], "actor": r["actor"],
         "payload": yushang_json(r["payload"])}
        for r in conn.execute(
            "SELECT * FROM yushang_events WHERE node_id=? ORDER BY seq DESC LIMIT 20",
            (node_id,)).fetchall()]
    return node


def yushang_json(raw):
    try:
        return json.loads(raw or "{}")
    except ValueError:
        return {}


def yushang_git(args, cwd, timeout=10):
    return subprocess.run(
        ["git", *args], cwd=cwd,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=timeout, check=False,
    )


def yushang_git_out(args, cwd) -> str:
    try:
        done = yushang_git(args, cwd)
    except Exception:
        return ""
    if done.returncode != 0:
        return ""
    return done.stdout.decode("utf-8", "replace").strip()


def yushang_git_snapshot_rows(root: str, ledger_rel: str) -> dict:
    """把 HEAD 里的账本读出来，得到每个节点在最后一次提交时的状态。"""
    try:
        done = yushang_git(["show", "HEAD:" + ledger_rel], root)
    except Exception:
        return {}
    if done.returncode != 0 or not done.stdout:
        return {}
    handle = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
            tmp.write(done.stdout)
            handle = tmp.name
        import sqlite3  # 只在需要读快照时才引入
        conn = sqlite3.connect("file:%s?mode=ro" % handle.replace("\\", "/"), uri=True)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute("SELECT id, status, updated_at FROM yushang_nodes").fetchall()
            return {r["id"]: {"status": r["status"], "updated_at": r["updated_at"]} for r in rows}
        finally:
            conn.close()
    except Exception:
        return {}
    finally:
        if handle:
            try:
                os.unlink(handle)
            except OSError:
                pass


def yushang_git_info(workspace: str, db_path: str, node_rows) -> dict:
    """每条枝的 git 三态：committed / modified / untracked。HEAD 快照与当前行逐一比对。"""
    now = time.time()
    key = "%s|%s" % (workspace, db_path)
    cached = YUSHANG_GIT_CACHE.get("value")
    if cached and YUSHANG_GIT_CACHE.get("key") == key and (now - YUSHANG_GIT_CACHE.get("at", 0.0)) < YUSHANG_GIT_TTL_SECONDS:
        info = dict(cached)
    else:
        info = {"repo": False, "nodes": {}}
        root = yushang_git_out(["rev-parse", "--show-toplevel"], workspace)
        if root:
            info["repo"] = True
            info["root"] = root
            info["branch"] = yushang_git_out(["rev-parse", "--abbrev-ref", "HEAD"], root) or "HEAD"
            info["head"] = yushang_git_out(["rev-parse", "--short", "HEAD"], root)
            info["subject"] = yushang_git_out(["log", "-1", "--format=%s"], root)
            info["upstream"] = yushang_git_out(
                ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], root)
            if info["upstream"]:
                counts = yushang_git_out(["rev-list", "--left-right", "--count", "@{u}...HEAD"], root)
                parts = counts.replace("\t", " ").split()
                if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                    info["behind"] = int(parts[0])
                    info["ahead"] = int(parts[1])
            try:
                ledger_rel = os.path.relpath(db_path, root).replace("\\", "/")
            except ValueError:
                ledger_rel = ""
            info["ledgerRel"] = ledger_rel
            tracked = False
            if ledger_rel and not ledger_rel.startswith(".."):
                done = yushang_git(["ls-files", "--error-unmatch", ledger_rel], root)
                tracked = done.returncode == 0
            info["ledgerTracked"] = tracked
            if tracked:
                porcelain = yushang_git_out(["status", "--porcelain", "--", ledger_rel], root)
                info["ledgerDirty"] = porcelain != ""
                info["conflict"] = any(
                    line[:2] in ("UU", "AA", "DD", "AU", "UA", "DU", "UD")
                    for line in porcelain.splitlines())
                head_rows = yushang_git_snapshot_rows(root, ledger_rel)
                states = {}
                for row in node_rows:
                    node_id = row["id"]
                    head = head_rows.get(node_id)
                    if head is None:
                        states[node_id] = "untracked"
                    elif head["status"] == row["status"] and head["updated_at"] == row["updated_at"]:
                        states[node_id] = "committed"
                    else:
                        states[node_id] = "modified"
                info["nodes"] = states
                info["committedCount"] = sum(1 for v in states.values() if v == "committed")
                info["pendingCount"] = sum(1 for v in states.values() if v != "committed")
            else:
                info["ledgerDirty"] = None
                info["nodes"] = {row["id"]: "untracked" for row in node_rows}
                info["committedCount"] = 0
                info["pendingCount"] = len(node_rows)
        YUSHANG_GIT_CACHE.update({"key": key, "at": now, "value": info})
    return {
        "repo": info.get("repo", False),
        "root": info.get("root", ""),
        "branch": info.get("branch", ""),
        "head": info.get("head", ""),
        "subject": info.get("subject", ""),
        "upstream": info.get("upstream", ""),
        "ahead": info.get("ahead", 0),
        "behind": info.get("behind", 0),
        "ledgerRel": info.get("ledgerRel", ""),
        "ledgerTracked": info.get("ledgerTracked", False),
        "ledgerDirty": info.get("ledgerDirty"),
        "conflict": info.get("conflict", False),
        "committedCount": info.get("committedCount", 0),
        "pendingCount": info.get("pendingCount", 0),
        "nodes": dict(info.get("nodes", {})),
    }


def yushang_db_path(conn) -> str:
    try:
        row = conn.execute("PRAGMA database_list").fetchone()
        return row["file"] or ""
    except Exception:
        return ""


YUSHANG_CONTEXT = {"ariSource": "", "workspace": "", "ledger": {}}


def yushang_workspace() -> str:
    return YUSHANG_CONTEXT["workspace"]


def yushang_ari_source() -> str:
    return YUSHANG_CONTEXT["ariSource"]


def yushang_ledger() -> dict:
    """引擎解析出的账本（db / workspace / source / exists）——插件不自己猜路径。"""
    return dict(YUSHANG_CONTEXT.get("ledger") or {})


def yushang_act(core, boot, conn, args) -> dict:
    """写入动作。actor 固定 human：UI 前的操作者是人。"""
    action = yushang_text(args.get("action")).strip()
    node_id = yushang_text(args.get("id")).strip()

    if action == "open_work":
        if not node_id:
            raise YushangBridgeError("bad-request", "id is required")
        message = core.yushang_open_work(conn, node_id, actor="human")
        return {"action": action, "nodeId": node_id, "message": message}

    if action == "claim":
        if not node_id:
            raise YushangBridgeError("bad-request", "id is required")
        return {"action": action, "nodeId": node_id,
                "message": core.yushang_claim(conn, node_id, actor="human")}

    if action == "release":
        if not node_id:
            raise YushangBridgeError("bad-request", "id is required")
        return {"action": action, "nodeId": node_id,
                "message": core.yushang_release(conn, node_id, actor="human")}

    if action == "accept":
        if not node_id:
            raise YushangBridgeError("bad-request", "id is required")
        return {"action": action, "nodeId": node_id,
                "message": core.yushang_accept(conn, node_id, actor="human")}

    if action == "resolve":
        if not node_id:
            raise YushangBridgeError("bad-request", "id is required")
        return {"action": action, "nodeId": node_id, "message": core.yushang_resolve(
            conn, node_id,
            yushang_text(args.get("resolution")),
            yushang_text(args.get("evidence")),
            bool(args.get("verified")),
            actor="human",
        )}

    if action == "prune":
        if not node_id:
            raise YushangBridgeError("bad-request", "id is required")
        return {"action": action, "nodeId": node_id, "message": core.yushang_prune(
            conn, node_id,
            yushang_text(args.get("pruneAction")).strip() or yushang_text(args.get("mode")).strip(),
            yushang_text(args.get("reason")),
            yushang_text(args.get("mergedInto")).strip(),
            bool(args.get("force")),
            actor="human",
        )}

    if action == "restore":
        if not node_id:
            raise YushangBridgeError("bad-request", "id is required")
        return {"action": action, "nodeId": node_id,
                "message": core.yushang_restore(conn, node_id, actor="human")}

    if action == "add_node":
        title = yushang_text(args.get("title")).strip()
        if not title:
            raise YushangBridgeError("bad-request", "title is required")
        new_id = core.yushang_add_node(
            conn,
            title=title,
            type=yushang_text(args.get("type")).strip() or "issue",
            parent_id=yushang_text(args.get("parentId")).strip(),
            detail=yushang_text(args.get("detail")),
            acceptance=yushang_text(args.get("acceptance")),
            invariants=yushang_text(args.get("invariants")),
            severity=yushang_text(args.get("severity")).strip() or "med",
            created_by="human",
            source=yushang_text(args.get("origin")).strip() or "human",
            project=yushang_text(args.get("project")).strip() or "default",
        )
        return {"action": action, "nodeId": new_id, "message": "added %s  %s" % (new_id, title)}

    if action == "spawn_candidates":
        parent_id = yushang_text(args.get("parentId")).strip()
        if not parent_id:
            raise YushangBridgeError("bad-request", "parentId is required")
        candidates = args.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            raise YushangBridgeError("bad-request", "candidates must be a non-empty array")
        return {"action": action, "nodeId": parent_id, "message": core.yushang_spawn_candidates(
            conn, parent_id, candidates, yushang_int(args.get("budget"), 5, 1, 8), actor="human")}

    if action == "adopt_pull":
        if boot is None:
            raise YushangBridgeError("ariadne-import", "ari.bootstrap not available")
        if not node_id:
            raise YushangBridgeError("bad-request", "id is required")
        return {"action": action, "nodeId": node_id,
                "message": boot.yushang_adopt_pull(conn, node_id, actor="human")}

    raise YushangBridgeError("bad-request", "unknown action: %s" % (action or "(empty)"))


def yushang_dispatch(conn, request: dict) -> dict:
    op = yushang_text(request.get("op")).strip()
    args = request.get("args") if isinstance(request.get("args"), dict) else {}
    core, boot = yushang_require()

    def lease_op(action):
        result = _lease_op(action)
        yushang_dump_leases(conn)
        return result

    def _lease_op(action):
        """租约：顶层 op 与 act 动作共用一套。"""
        path = yushang_text(args.get("path")).strip()
        model = yushang_text(args.get("model")).strip()
        root = yushang_text(args.get("root")).strip() or "."
        if action == "lease_release":
            return {"text": leases_mod.yushang_release(
                conn, path, model, args.get("force") is True, root)}
        try:
            return {"text": leases_mod.yushang_acquire(
                conn, path, model, yushang_text(args.get("nodeId")).strip(),
                yushang_text(args.get("sessionId")).strip(),
                yushang_int(args.get("ttl"), leases_mod.YUSHANG_LEASE_TTL, 5, 3600), root)}
        except leases_mod.YushangLeaseError as failure:
            raise YushangBridgeError("lease-busy", str(failure))

    if op == "act" and yushang_text(args.get("action")).strip() in ("lease_acquire", "lease_release"):
        return lease_op(yushang_text(args.get("action")).strip())
    if op == "lease_acquire" or op == "lease_release":
        return lease_op(op)
    if op == "leases":
        return {"text": leases_mod.yushang_render_leases(conn),
                "items": leases_mod.yushang_lease_list(conn)}

    if op == "ping":
        return {"bridgeVersion": YUSHANG_BRIDGE_VERSION, "db": yushang_db_path(conn),
                "workspace": yushang_workspace(), "ariSource": yushang_ari_source(),
                "ledger": yushang_ledger(), "schema": core.__name__}
    if op == "snapshot":
        yushang_dump_leases(conn)
        snap = yushang_snapshot(core, conn, args)
        yushang_dump_active(conn, snap.get("nodes") or [], snap.get("active") or [])
        return snap
    if op == "node":
        return yushang_node_detail(core, conn, args)
    if op == "activity":
        return {"items": yushang_activity(core, conn, yushang_int(args.get("limit"), 25, 1, 200))}
    if op == "act":
        # 溯源：这次写是谁产出的（模型名），随事件落库，不参与任何面板渲染
        os.environ["YUSHANG_ARI_MODEL"] = str(args.get("model") or "") if isinstance(args, dict) else ""
        value = yushang_act(core, boot, conn, args)
        # WAL 里的写入不会进主库文件，git 也就看不见。每次写完强制落盘，
        # 这样 git 三态（±HEAD）和账本文件才是同一个东西。
        try:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except Exception:
            pass
        return value
    if op == "link_file":
        return {"text": files_mod.yushang_link_file(
            conn, yushang_text(args.get("nodeId")).strip(),
            yushang_text(args.get("path")).strip(),
            yushang_text(args.get("root")).strip() or ".")}
    if op == "files":
        return {"text": files_mod.yushang_render_files(
            conn, yushang_text(args.get("nodeId")).strip())}
    if op == "check_files":
        return {"text": files_mod.yushang_check_files(
            conn, yushang_text(args.get("root")).strip() or ".")}
    if op == "who":
        return {"text": core.yushang_who(
            conn,
            yushang_text(args.get("node_id")).strip(),
            yushang_int(args.get("limit"), 20, 1, 200),
        )}
    raise YushangBridgeError("bad-request", "unknown op: %s" % (op or "(empty)"))


def yushang_serve(argv) -> int:
    parser = argparse.ArgumentParser(description="Ariadne bridge (stdio JSON)")
    parser.add_argument("--ari-source", default="",
                        help="ari 包的源码位置（PYTHONPATH 来源），默认取 --project-dir")
    parser.add_argument("--workspace", default="",
                        help="这个桥服务的工作区；一个工作区一个账本")
    parser.add_argument("--project-dir", default=os.environ.get("YUSHANG_ARI_PROJECT", ""),
                        help="兼容旧参数：同时充当 ari-source 与 workspace")
    parser.add_argument("--db", default="",
                        help="显式账本路径；留空则由 ari.core 按工作区解析（推荐）")
    opts = parser.parse_args(argv)

    fallback = str(Path(__file__).resolve().parent.parent)
    workspace = str(Path(opts.workspace or opts.project_dir or fallback).resolve())
    ari_source = str(Path(opts.ari_source or opts.project_dir or fallback).resolve())
    YUSHANG_CONTEXT["workspace"] = workspace
    YUSHANG_CONTEXT["ariSource"] = ari_source

    try:
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    yushang_load(ari_source)
    core, _boot, load_error = YUSHANG_ARTIFACT
    conn = None
    if core is not None:
        try:
            ledger = core.yushang_ledger_info(workspace)
            if opts.db:
                ledger = {"db": Path(opts.db), "workspace": Path(workspace),
                          "source": "arg:db", "exists": Path(opts.db).exists()}
            YUSHANG_CONTEXT["ledger"] = {
                "db": str(ledger["db"]),
                "workspace": str(ledger["workspace"]),
                "source": ledger["source"],
                "exists": bool(ledger["exists"]),
            }
            conn = core.yushang_connect(opts.db or None, workspace)
            YUSHANG_CONTEXT["ledger"]["exists"] = conn is not None
        except Exception as exc:
            load_error = "cannot open db: %s" % exc

    sys.stderr.write("[ariadne-bridge] ready workspace=%s ari=%s ledger=%s (%s)%s\n" % (
        workspace, ari_source, YUSHANG_CONTEXT["ledger"].get("db", "?"),
        YUSHANG_CONTEXT["ledger"].get("source", "?"),
        (" error=" + load_error) if load_error else ""))
    sys.stderr.flush()

    for line in sys.stdin:
        line = line.lstrip("\ufeff").strip()
        if not line:
            continue
        request_id = None
        try:
            request = json.loads(line)
            if not isinstance(request, dict):
                raise ValueError("request must be an object")
            request_id = request.get("id")
            if conn is None:
                raise YushangBridgeError("ariadne-import", load_error or "bridge not initialised")
            value = yushang_dispatch(conn, request)
            reply = {"id": request_id, "ok": True, "value": value}
        except YushangBridgeError as exc:
            reply = {"id": request_id, "ok": False, "error": {"code": exc.code, "message": exc.message}}
        except Exception as exc:  # 领域错误带上原因，非领域错误带末行 traceback
            name = type(exc).__name__
            last = traceback.format_exc(limit=3).strip().splitlines()[-1]
            reply = {"id": request_id, "ok": False,
                     "error": {"code": "ariadne-error" if name == "YushangAriError" else "internal",
                               "message": str(exc) if name == "YushangAriError" else last}}
        try:
            sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            sys.stdout.flush()
        except UnicodeEncodeError:
            sys.stdout.write(json.dumps(reply, ensure_ascii=True) + "\n")
            sys.stdout.flush()

    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
    return 0


YUSHANG_ACTIVE_FILE = os.path.join(tempfile.gettempdir(), "dsh-ariadne-active.json")


def yushang_dump_active(conn, nodes, active) -> None:
    """把 ACTIVE 列表和"是不是叶"写出去，宿主 guard 同步读它判闸。"""
    try:
        child_count = {}
        for row in conn.execute("SELECT parent_id, status, parked FROM yushang_nodes").fetchall():
            parent = row["parent_id"] or ""
            if parent == "" or row["status"] in ("archived", "merged") or row["parked"]:
                continue
            child_count[parent] = child_count.get(parent, 0) + 1
        payload = {
            "at": time.time(),
            "workspace": yushang_workspace(),
            "active": [
                {
                    "id": node["id"],
                    "title": node["title"],
                    "status": node["status"],
                    "leaf": child_count.get(node["id"], 0) == 0,
                }
                for node in active
            ],
        }
        with open(YUSHANG_ACTIVE_FILE, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
    except Exception:
        pass


def yushang_dump_leases(conn) -> None:
    """把当前租约写成 JSON，宿主 guard 同步读它做判定。"""
    try:
        items = leases_mod.yushang_lease_list(conn) if leases_mod is not None else []
        with open(YUSHANG_LEASE_FILE, "w", encoding="utf-8") as handle:
            json.dump({"at": time.time(), "leases": items}, handle, ensure_ascii=False)
    except Exception:
        pass

if __name__ == "__main__":
    raise SystemExit(yushang_serve(sys.argv[1:]))
