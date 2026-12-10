"""Ariadne CLI：人用的那一侧。"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from . import __version__
from . import bootstrap as boot
from . import files as files_mod
from . import leases as leases_mod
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
    yushang_who,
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

    le = sub.add_parser("lease", parents=[common], help="申请文件/目录租约（写前必须）")
    le.add_argument("path")
    le.add_argument("--model", default="")
    le.add_argument("--node", default="")
    le.add_argument("--ttl", type=int, default=60)
    le.add_argument("--root", default=".")

    les = sub.add_parser("leases", parents=[common], help="看谁占着哪些文件")

    ul = sub.add_parser("unlease", parents=[common], help="释放租约")
    ul.add_argument("path")
    ul.add_argument("--model", default="")
    ul.add_argument("--force", action="store_true")
    ul.add_argument("--root", default=".")

    fl = sub.add_parser("file", parents=[common], help="把节点关联到一个文件")
    fl.add_argument("node")
    fl.add_argument("path")
    fl.add_argument("--root", default=".")

    fls = sub.add_parser("files", parents=[common], help="列出文件关联与状态")
    fls.add_argument("node", nargs="?", default="")

    ck = sub.add_parser("checkfiles", parents=[common], help="体检：重解析所有文件关联")
    ck.add_argument("--root", default=".")

    wh = sub.add_parser("who", parents=[common], help="溯源：谁 / 哪个模型做了什么")
    wh.add_argument("node", nargs="?", default="")
    wh.add_argument("--limit", type=int, default=20)

    st = sub.add_parser("status", parents=[common], help="直接改状态")
    st.add_argument("node")
    st.add_argument("value")

    fnd = sub.add_parser("find", parents=[common], help="搜索")
    fnd.add_argument("query")

    sub.add_parser("stats", parents=[common], help="统计")

    dash = sub.add_parser("dash", parents=[common], help="一屏看板：计数 + 树 + 租约 + 图例")
    dash.add_argument("--root", default="")
    dash.add_argument("--depth", type=int, default=0)
    dash.add_argument("--all", action="store_true")
    dash.add_argument("--limit", type=int, default=8)

    lc = sub.add_parser("license", parents=[common], help="授权：status/activate/check/issue")
    lc.add_argument("action", nargs="?", default="status",
                    choices=["status", "activate", "check", "issue"])
    lc.add_argument("path", nargs="?", default="")
    lc.add_argument("--holder", default="")
    lc.add_argument("--seats", type=int, default=1)
    lc.add_argument("--days", type=int, default=3650)

    sv = sub.add_parser("serve", parents=[common], help="本机常驻端点：start/stop/status/autostart/install")
    sv.add_argument("action", nargs="?", default="status",
                    choices=["start", "stop", "status", "autostart", "install"])
    sv.add_argument("value", nargs="?", default="", choices=["", "on", "off"])
    sv.add_argument("--port", type=int, default=8770)

    mh = sub.add_parser("mcp-http", parents=[common], help="前台跑 HTTP MCP 端点（调试用）")
    mh.add_argument("--host", default="127.0.0.1")
    mh.add_argument("--port", type=int, default=8770)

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
    """入口：`ari` 或 `ari tui` 进面板；其余走子命令。"""
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("app", "window", "gui", "tk"):
        from . import appwin
        from . import webapp
        if args[0] == "window":
            return appwin.yushang_open_console_window(
                [a for a in args[1:] if a != "--print"], print_only="--print" in args)
        if args[0] == "tk":
            return appwin.yushang_main(args[1:])
        return webapp.yushang_main(args[1:])
    yushang_has_command = any(not item.startswith("-") for item in args)
    if (args == [] or args[0] in ("tui", "panel")
            or (args[0].startswith("-") and args[0] not in ("-h", "--help", "--version")
                and not yushang_has_command)):
        from . import tui as tui_mod
        return tui_mod.yushang_main(args[1:])
    return _yushang_cli_main(args)


def _yushang_cli_main(argv=None) -> int:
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

        elif ns.cmd == "dash":
            print(yushang_render_dash(conn, ns.root, ns.depth, ns.all, project, ns.limit))

        elif ns.cmd == "license":
            from . import licensing as licensing_mod
            if ns.action == "activate":
                if not ns.path:
                    print("用法：ari license activate <license.json>")
                else:
                    try:
                        payload = licensing_mod.yushang_activate(ns.path)
                        print("已激活：%s / %s / 到期 %s"
                              % (licensing_mod.YUSHANG_KINDS[payload["kind"]], payload["holder"],
                                 time.strftime("%Y-%m-%d", time.localtime(int(payload["expires"])))))
                    except licensing_mod.YushangLicenseError as failure:
                        print("激活失败：%s" % failure)
                        return 1
            elif ns.action == "check":
                payload = licensing_mod.yushang_current()
                if payload is not None:
                    print("OK %s" % payload["kind"])
                else:
                    print("NO_LICENSE")
                    return 1
            else:
                print(licensing_mod.yushang_render_status())

        elif ns.cmd == "serve":
            from . import service as service_mod
            if ns.action == "start":
                result = service_mod.yushang_start(ns.port, ns.workspace)
                print("端点已起：%s  pid %s" % (result.get("url"), result.get("pid"))
                      if result.get("ok") else result.get("error"))
            elif ns.action == "stop":
                result = service_mod.yushang_stop()
                print("已停" if result.get("ok") else result.get("error"))
            elif ns.action == "autostart":
                result = service_mod.yushang_autostart(ns.value != "off", ns.port)
                print("开机自启 %s" % ("开" if ns.value != "off" else "关")
                      if result.get("ok") else result.get("error"))
            elif ns.action == "install":
                result = service_mod.yushang_client_configs(ns.port, ns.workspace)
                print("通用配置：%s" % result["generic"])
                for path in result["clients"]:
                    print("已合并：  %s" % path)
                if not result["clients"]:
                    print("没找到桌面客户端配置，用通用那份手动填")
                print("HTTP：    %s" % result["http"])
            else:
                print(service_mod.yushang_format_status(service_mod.yushang_status()))

        elif ns.cmd == "mcp-http":
            from . import mcp_http as mcp_http_mod
            conn.close()
            return mcp_http_mod.yushang_serve_http(ns.host, ns.port, ns.workspace)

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

        elif ns.cmd == "lease":
            print(leases_mod.yushang_acquire(conn, ns.path, ns.model, ns.node,
                                             "", ns.ttl, ns.root))

        elif ns.cmd == "leases":
            print(leases_mod.yushang_render_leases(conn))

        elif ns.cmd == "unlease":
            print(leases_mod.yushang_release(conn, ns.path, ns.model, ns.force, ns.root))

        elif ns.cmd == "file":
            print(files_mod.yushang_link_file(conn, ns.node, ns.path, ns.root))

        elif ns.cmd == "files":
            print(files_mod.yushang_render_files(conn, ns.node))

        elif ns.cmd == "checkfiles":
            print(files_mod.yushang_check_files(conn, ns.root))

        elif ns.cmd == "who":
            print(yushang_who(conn, ns.node, ns.limit))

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

YUSHANG_LEGEND = (
    "◆ 用户提出  ○ 热度(绿=本轮动过,灰=≥5轮前)  ACTIVE 绿底=在做(可多条)  "
    "已归档=灰字+划线  ✔已提交 ±与HEAD不一致 +未纳入git ⚠账本冲突 →合并去向"
)


def yushang_render_dash(conn, root="", depth=0, show_all=False, project="", limit=8):
    """一屏看板。和 DSH 面板同源，但这里是 bash 里跑的主界面。"""
    rows = conn.execute(
        "SELECT status, COUNT(*) c FROM yushang_nodes GROUP BY status").fetchall()
    counts = {row["status"]: int(row["c"]) for row in rows}
    active = counts.get("active", 0)
    open_count = counts.get("open", 0)
    blocked = counts.get("blocked", 0)
    proposed = counts.get("proposed", 0)
    resolved = counts.get("resolved", 0)
    verified = counts.get("verified", 0)
    archived = counts.get("archived", 0)

    lines = []
    lines.append("ACTIVE %d   NEXT %d   BLOCKED %d   待确认 %d   已解决 %d   已验证 %d   已归档 %d"
                 % (active, open_count, blocked, proposed, resolved, verified, archived))
    lines.append("")

    tree = yushang_render_tree(conn, root or None, depth, show_all, project)
    lines.extend(tree.rstrip().splitlines())
    lines.append("")

    try:
        from . import leases as leases_mod
        lease_items = leases_mod.yushang_lease_list(conn)
    except Exception:
        lease_items = []
    if lease_items:
        lines.append("资源调配 · %d 个租约（写前申请，8 秒自动放手，60 秒兜底）" % len(lease_items))
        for item in lease_items[:limit]:
            lines.append("  %-46s %-20s idle %2ds  剩 %2ds"
                         % ((item["path"] or "")[-46:], item["model"] or "-",
                            item["idle"], item["remaining"]))
    else:
        lines.append("资源调配 · 0 个租约（没有 AI 在占用文件）")
    lines.append("")

    recent = conn.execute(
        "SELECT node_id, action, actor, model, ts FROM yushang_events "
        "ORDER BY seq DESC LIMIT ?", (limit,)).fetchall()
    if recent:
        lines.append("最近事件")
        for row in recent:
            who = row["model"] or row["actor"] or "-"
            lines.append("  %-8s %-14s %-18s %s"
                         % (row["node_id"] or "-", row["action"], who,
                            str(row["ts"])[:19]))
        lines.append("")

    lines.append(YUSHANG_LEGEND)
    return "\n".join(lines)
