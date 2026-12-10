"""Ariadne CLI：人用的那一侧。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from . import bootstrap as boot
from .core import (
    YUSHANG_MAX_DEPTH,
    YUSHANG_SEVERITIES,
    YUSHANG_TYPES,
    YushangAriError,
    yushang_accept,
    yushang_add_node,
    yushang_claim,
    yushang_connect,
    yushang_export_md,
    yushang_find,
    yushang_ledger_info,
    yushang_link,
    yushang_open_work,
    yushang_prune,
    yushang_release,
    yushang_render_show,
    yushang_render_tree,
    yushang_resolve,
    yushang_restore,
    yushang_set_status,
    yushang_spawn_candidates,
    yushang_stats,
    yushang_working_set,
)


def yushang_build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default="", help="直接指定账本文件（优先级最高）")
    common.add_argument("--workspace", default="", help="工作区目录（默认当前目录，向上找 .ariadne/ledger.db）")
    common.add_argument("--project", default="", help="项目分区名（同一账本内的软分区）")

    p = argparse.ArgumentParser(prog="ari", description="Ariadne — 问题树 / 因果边 / 剪枝 的问题账本")
    p.add_argument("--version", action="version", version="ari " + __version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", parents=[common], help="初始化当前工作区的账本")
    sub.add_parser("where", parents=[common], help="这个目录用的是哪个账本")

    a = sub.add_parser("add", parents=[common], help="新建节点")
    a.add_argument("title")
    a.add_argument("--type", default="issue", choices=list(YUSHANG_TYPES))
    a.add_argument("--sev", "--severity", dest="severity", default="med", choices=list(YUSHANG_SEVERITIES))
    a.add_argument("--parent", default="")
    a.add_argument("--detail", default="")
    a.add_argument("--accept", default="", help="验收标准")
    a.add_argument("--inv", default="", help="不许变的行为")

    t = sub.add_parser("tree", parents=[common], help="打印树")
    t.add_argument("root", nargs="?", default="")
    t.add_argument("--root", dest="root_flag", default="", help="同位置参数")
    t.add_argument("--depth", type=int, default=0)
    t.add_argument("--all", action="store_true", help="包含已归档")

    s = sub.add_parser("show", parents=[common], help="看一个节点")
    s.add_argument("node")

    w = sub.add_parser("ws", parents=[common], help="工作集（给 AI 的上下文边界）")
    w.add_argument("--limit", type=int, default=6)

    k = sub.add_parser("work", parents=[common], help="把节点设为 active（排他：其它 active 降回 open）")
    k.add_argument("node")

    cl = sub.add_parser("claim", parents=[common], help="并入 active（可多个：子代理并行用）")
    cl.add_argument("node")

    rl = sub.add_parser("release", parents=[common], help="active -> open（并发里先做完先放手）")
    rl.add_argument("node")

    lk = sub.add_parser("link", parents=[common], help="连一条边")
    lk.add_argument("src")
    lk.add_argument("dst")
    lk.add_argument("--kind", default="depends", choices=["spawns", "blocks", "duplicates", "depends"])

    c = sub.add_parser("cand", parents=[common], help="从当前节点提衍生问题候选（proposed）")
    c.add_argument("parent")
    c.add_argument("--title", action="append", required=True, help="候选标题，可重复")
    c.add_argument("--budget", type=int, default=0)

    ac = sub.add_parser("accept", parents=[common], help="确认候选进工作集")
    ac.add_argument("node")

    r = sub.add_parser("resolve", parents=[common], help="标记解决")
    r.add_argument("node")
    r.add_argument("-r", "--resolution", required=True)
    r.add_argument("-e", "--evidence", default="")
    r.add_argument("--verified", action="store_true")

    pr = sub.add_parser("prune", parents=[common], help="剪枝：archive | defer | merge")
    pr.add_argument("node")
    pr.add_argument("--action", required=True, choices=["archive", "defer", "merge"])
    pr.add_argument("--reason", required=True)
    pr.add_argument("--into", default="")
    pr.add_argument("--force", action="store_true")

    rs = sub.add_parser("restore", parents=[common], help="撤销剪枝/休眠")
    rs.add_argument("node")

    st = sub.add_parser("status", parents=[common], help="直接改状态")
    st.add_argument("node")
    st.add_argument("value")

    fnd = sub.add_parser("find", parents=[common], help="搜索")
    fnd.add_argument("query")

    sub.add_parser("stats", parents=[common], help="统计")

    ex = sub.add_parser("export", parents=[common], help="导出 markdown")
    ex.add_argument("-o", "--out", default="")

    bs = sub.add_parser("bootstrap", parents=[common], help="老项目接入：确定性扫描历史债务")
    bs.add_argument("action", choices=["plan", "apply", "reset"])
    bs.add_argument("--root", default=".")
    bs.add_argument("--limit", type=int, default=40)
    bs.add_argument("--yes", action="store_true")
    bs.add_argument("--with-docs", action="store_true", help="连 .md/.rst/.txt 一起扫（误报率高）")

    ad = sub.add_parser("adopt", parents=[common], help="INBOX 操作")
    ad.add_argument("action", choices=["pull", "list"])
    ad.add_argument("node", nargs="?", default="")

    return p


def yushang_main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = yushang_build_parser()
    ns = parser.parse_args(argv)
    db = ns.db or ""
    project = getattr(ns, "project", "") or ""
    info = yushang_ledger_info(ns.workspace)
    conn = yushang_connect(db or None, ns.workspace)

    try:
        if ns.cmd == "where":
            print("ledger:    %s" % info["db"])
            print("workspace: %s" % info["workspace"])
            print("resolved:  %s" % info["source"])
            print("nodes:     %s" % conn.execute(
                "SELECT COUNT(*) c FROM yushang_nodes").fetchone()["c"])

        elif ns.cmd == "init":
            db_path = Path(db) if db else info["db"]
            print("ledger:    %s" % db_path.resolve())
            print("workspace: %s" % info["workspace"])
            print(yushang_stats(conn))

        elif ns.cmd == "add":
            nid = yushang_add_node(conn, title=ns.title, type=ns.type, parent_id=ns.parent,
                                   detail=ns.detail, acceptance=ns.accept, invariants=ns.inv,
                                   severity=ns.severity, project=project or "default")
            print("added %s  %s" % (nid, ns.title))

        elif ns.cmd == "tree":
            print(yushang_render_tree(conn, ns.root or ns.root_flag, ns.depth, ns.all, project))

        elif ns.cmd == "show":
            print(yushang_render_show(conn, ns.node))

        elif ns.cmd == "ws":
            print(yushang_working_set(conn, ns.limit, project))

        elif ns.cmd == "work":
            print(yushang_open_work(conn, ns.node))

        elif ns.cmd == "claim":
            print(yushang_claim(conn, ns.node))

        elif ns.cmd == "release":
            print(yushang_release(conn, ns.node))

        elif ns.cmd == "link":
            print(yushang_link(conn, ns.src, ns.dst, ns.kind))

        elif ns.cmd == "cand":
            cands = [{"title": t, "severity": "med"} for t in ns.title]
            print(yushang_spawn_candidates(conn, ns.parent, cands, ns.budget))

        elif ns.cmd == "accept":
            print(yushang_accept(conn, ns.node))

        elif ns.cmd == "resolve":
            print(yushang_resolve(conn, ns.node, ns.resolution, ns.evidence, ns.verified))

        elif ns.cmd == "prune":
            print(yushang_prune(conn, ns.node, ns.action, ns.reason, ns.into, ns.force))

        elif ns.cmd == "restore":
            print(yushang_restore(conn, ns.node))

        elif ns.cmd == "status":
            print(yushang_set_status(conn, ns.node, ns.value))

        elif ns.cmd == "find":
            print(yushang_find(conn, ns.query))

        elif ns.cmd == "stats":
            print(yushang_stats(conn))

        elif ns.cmd == "export":
            text = yushang_export_md(conn)
            if ns.out:
                Path(ns.out).write_text(text, encoding="utf-8")
                print("written: %s" % Path(ns.out).resolve())
            else:
                print(text)

        elif ns.cmd == "bootstrap":
            if ns.action == "plan":
                print(boot.yushang_bootstrap_plan(conn, ns.root, ns.limit, project or "default",
                                                  ns.with_docs))
            elif ns.action == "apply":
                print(boot.yushang_bootstrap_apply(conn, ns.root, ns.limit, project or "default",
                                                    include_docs=ns.with_docs))
            else:
                print(boot.yushang_bootstrap_reset(conn, project, ns.yes))

        elif ns.cmd == "adopt":
            if ns.action == "pull":
                if not ns.node:
                    raise YushangAriError("adopt pull 需要 node id")
                print(boot.yushang_adopt_pull(conn, ns.node))
            else:
                rows = conn.execute(
                    "SELECT id, severity, title FROM yushang_nodes WHERE source='adopted' AND parked=1 "
                    "AND status NOT IN ('archived','merged','verified') "
                    "ORDER BY CASE severity WHEN 'high' THEN 0 WHEN 'med' THEN 1 ELSE 2 END, id LIMIT 50"
                ).fetchall()
                if not rows:
                    print("(inbox empty)")
                for r in rows:
                    print("%s [%s] %s" % (r["id"], r["severity"], r["title"]))
        return 0
    except YushangAriError as exc:
        print("ERR: %s" % exc, file=sys.stderr)
        return 2
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(yushang_main())
