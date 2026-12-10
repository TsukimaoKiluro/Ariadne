"""Ariadne 终端面板：启动 → 全局扫描 → 选工作区/项目 → 进面板。

为什么有它：DSH 侧边栏只服务一个会话，而账本要让**多个 AI 同时干活**（Claude、Codex、
DSH 子代理）。所以给一个纯标准库的 TUI：任何终端里 `ari` 就能起来，先用给定的大字抬头，
再扫一遍本机的工作区（找 `.ariadne/ledger.db`），把每个工作区里的项目列出来，选一个进面板。
面板底部是命令栏；AI 之间靠账本里的 claim 与文件租约协同，不靠进程内状态。

非交互环境（CI、管道、被别的 AI 调用）用 `--once` 或自动降级：渲染一帧就退出，绝不挂键盘。
"""

import os
import sqlite3
import sys
import time

from . import cli as cli_mod
from . import core
from . import leases as leases_mod

# 用户指定的抬头，和 DSH 侧边栏一致
YUSHANG_BANNER = [
    "█▀▀█ █▀▀▄ ▀█▀ █▀▀█ █▀▀▄ █▄ █ █▀▀▀",
    "█▄▄█ █▄▄▀  █  █▀▀█ █  █ █ ▀█ █▀▀ ",
    "▀  ▀ ▀  ▀ ▀▀▀ ▀  ▀ ▀▀▀  ▀  ▀ ▀▀▀▀",
]

YUSHANG_HELP = [
    ("1..9", "选工作区/项目（数字就是列表里的编号）"),
    ("r", "重新全局扫描"),
    ("w <id>", "开一个叶（open_work）——只在这里工作"),
    ("c <id>", "claim（并行协作时用）"),
    ("x <id> [evidence]", "resolve：带 evidence 才算 verified"),
    ("p <id> archive|defer|merge <理由>", "剪枝（永不物理删除）"),
    ("l <path>", "申请租约（写文件前必须）"),
    ("u <path> [--force]", "释放租约"),
    ("a <标题>", "建节点（当前项目、挂根）"),
    ("h", "这份帮助"),
    ("q", "退出"),
]

# 扫描时直接跳过的目录：这些里面不会是我们自己的工作区，深挖只会慢
YUSHANG_SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "dist", "build", "target", "out",
    "__pycache__", ".venv", "venv", "env", ".tox", ".next", ".nuxt", ".cache",
    ".gradle", ".idea", ".vscode", "site-packages", "AppData", "Windows",
    "Program Files", "Program Files (x86)", "ProgramData", "$Recycle.Bin",
    "System Volume Information", "OneDriveTemp",
}

# 读键：Windows 用 msvcrt，其他平台 termios+select；两者都支持超时
if os.name == "nt":
    import msvcrt

    def _read_key():
        ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0"):
            code = msvcrt.getwch()
            return {"H": "up", "P": "down", "M": "right", "K": "left"}.get(code, "")
        if ch == "\r":
            return "enter"
        if ch == "\x1b":
            return "esc"
        if ch in ("\x08", "\x7f"):
            return "backspace"
        if ch == "\x03":
            return "quit"
        return ch
else:
    import termios
    import tty

    def _read_key():
        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            ch = sys.stdin.read(1)
            if ch == "\x1b":
                seq = sys.stdin.read(2)
                return {"[A": "up", "[B": "down", "[C": "right", "[D": "left"}.get(seq, "esc")
            if ch in ("\r", "\n"):
                return "enter"
            if ch in ("\x7f", "\b"):
                return "backspace"
            if ch == "\x03":
                return "quit"
            return ch
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)


def yushang_read_key_timeout(seconds=15.0):
    """最多等 seconds 秒读一个键；超时返回 None。面板不能因为没键盘就挂死。"""
    deadline = time.time() + seconds
    if os.name == "nt":
        while time.time() < deadline:
            if msvcrt.kbhit():
                return _read_key()
            time.sleep(0.05)
        return None
    import select
    try:
        ready, _, _ = select.select([sys.stdin], [], [], seconds)
    except Exception:
        return None
    return _read_key() if ready else None


# ---------------- 全局扫描 ----------------

def yushang_projects(conn):
    """一个已连上的账本里的项目清单（面板/测试用；扫描走 yushang_scan_workspaces）。"""
    rows = conn.execute(
        "SELECT project, COUNT(*) AS total, "
        "SUM(CASE WHEN status='active' THEN 1 ELSE 0 END) AS active, "
        "SUM(CASE WHEN status IN ('open','proposed') THEN 1 ELSE 0 END) AS ready "
        "FROM yushang_nodes GROUP BY project "
        "ORDER BY active DESC, ready DESC, total DESC").fetchall()
    return [{"project": (row["project"] or "default"), "total": row["total"],
             "active": row["active"] or 0, "ready": row["ready"] or 0} for row in rows]


YUSHANG_REGISTRY = os.path.join(os.path.expanduser("~"), ".ariadne", "workspaces.json")


def yushang_registry_load():
    """读登记簿：以前 ari 开过的工作区。启动时先列这些，秒出。"""
    try:
        import json
        with open(YUSHANG_REGISTRY, encoding="utf-8") as handle:
            data = json.load(handle)
    except Exception:
        return []
    items = data.get("workspaces") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict) and item.get("workspace")]


def yushang_registry_add(workspace, db):
    """把工作区登记进 ~/.ariadne/workspaces.json（幂等，最多留 100 条）。"""
    if not workspace or not db:
        return
    import json
    os.makedirs(os.path.dirname(YUSHANG_REGISTRY), exist_ok=True)
    items = yushang_registry_load()
    key = os.path.abspath(workspace).lower()
    items = [item for item in items if os.path.abspath(item["workspace"]).lower() != key]
    items.insert(0, {"workspace": os.path.abspath(workspace), "db": os.path.abspath(db),
                     "last_seen": time.strftime("%Y-%m-%d %H:%M:%S")})
    try:
        with open(YUSHANG_REGISTRY, "w", encoding="utf-8") as handle:
            json.dump({"workspaces": items[:100]}, handle, ensure_ascii=False, indent=1)
    except Exception:
        pass


def yushang_all_drives():
    """Windows 上把存在的盘都当根（跳过 A/B 软驱）。其他平台只给 /。"""
    if os.name != "nt":
        return ["/"]
    drives = []
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        root = letter + ":\\"
        if os.path.isdir(root):
            drives.append(root)
    return drives


def yushang_scan_roots(extra=None):
    """扫描根：显式给的 roots 最优先；没给才回落到 home 与当前盘根。

    显式给了就**只扫**给的（外加 YUSHANG_SCAN_ROOTS），否则 `--root` 这种用法
    会莫名其妙把整台机器也扫进来。
    """
    explicit = [p for p in (extra or []) if p]
    env = os.environ.get("YUSHANG_SCAN_ROOTS", "")
    from_env = [p for p in env.replace(";", os.pathsep).split(os.pathsep) if p.strip()]
    if explicit or from_env:
        roots = explicit + from_env
    else:
        roots = [os.path.expanduser("~")]
        roots.extend(yushang_all_drives())
        roots.insert(0, os.getcwd())
    unique = []
    for item in roots:
        path = os.path.abspath(item)
        if os.path.isdir(path) and path not in unique:
            unique.append(path)
    return unique


def yushang_read_ledger(ledger_path):
    """只读打开一个账本，读项目清单与规模；坏库/被占用就返回 None。"""
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % ledger_path.replace("\\", "/"), uri=True)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                "SELECT project, COUNT(*) AS total, "
                "SUM(CASE WHEN status='active' THEN 1 ELSE 0 END) AS active, "
                "SUM(CASE WHEN status IN ('open','proposed') THEN 1 ELSE 0 END) AS ready "
                "FROM yushang_nodes GROUP BY project "
                "ORDER BY active DESC, ready DESC, total DESC").fetchall()
        finally:
            conn.close()
    except Exception:
        return None
    projects = [{"project": (row["project"] or "default"), "total": row["total"],
                 "active": row["active"] or 0, "ready": row["ready"] or 0} for row in rows]
    workspace = os.path.dirname(os.path.dirname(ledger_path))
    return {
        "workspace": workspace,
        "db": ledger_path,
        "projects": projects,
        "total": sum(item["total"] for item in projects),
        "active": sum(item["active"] for item in projects),
        "ready": sum(item["ready"] for item in projects),
    }


def yushang_scan_workspaces(roots=None, max_depth=5, budget=8.0):
    """广度优先找所有 `<工作区>/.ariadne/ledger.db`。

    找到工作区就不往里钻（一个工作区一个账本）；预算用尽就带着 truncated 返回，
    绝不为了让扫描跑完把启动卡成几十秒。
    """
    roots = yushang_scan_roots(roots)
    deadline = time.time() + budget
    found, seen = [], set()
    # 登记簿优先：以前开过的工作区不靠遍历也能立刻列出
    for item in yushang_registry_load():
        db = item.get("db") or os.path.join(item["workspace"], ".ariadne", "ledger.db")
        if not os.path.isfile(db):
            continue
        real = os.path.realpath(db)
        if real in seen:
            continue
        seen.add(real)
        entry = yushang_read_ledger(db)
        if entry is not None:
            found.append(entry)
    queue = [(root, 0) for root in roots]
    truncated = False
    while queue:
        if time.time() > deadline:
            truncated = True
            break
        base, depth = queue.pop(0)
        ledger = os.path.join(base, ".ariadne", "ledger.db")
        if os.path.isfile(ledger):
            real = os.path.realpath(ledger)
            if real not in seen:
                seen.add(real)
                entry = yushang_read_ledger(ledger)
                if entry is not None:
                    found.append(entry)
            continue
        if depth >= max_depth:
            continue
        try:
            iterator = os.scandir(base)
        except OSError:
            continue
        with iterator:
            for item in iterator:
                try:
                    if item.is_dir(follow_symlinks=False) is False:
                        continue
                except OSError:
                    continue
                if item.name in YUSHANG_SKIP_DIRS or item.name.startswith("."):
                    continue
                if "temp" in item.name.lower() or "tmp" in item.name.lower():
                    continue   # 临时目录里的账本是测试残留，不是工作区
                queue.append((item.path, depth + 1))
    found.sort(key=lambda entry: (entry["active"], entry["ready"], entry["total"]), reverse=True)
    return {"workspaces": found, "truncated": truncated, "roots": roots}


def yushang_picker_rows(scan):
    """把扫描结果摊平成可编号的行：一行 = 一个工作区里的一个项目。"""
    rows = []
    for entry in scan["workspaces"]:
        projects = entry["projects"] or [{"project": "default", "total": 0, "active": 0, "ready": 0}]
        for item in projects:
            rows.append({"workspace": entry["workspace"], "db": entry["db"],
                         "project": item["project"], "total": item["total"],
                         "active": item["active"], "ready": item["ready"]})
    return rows


def yushang_render_picker(scan, limit=None):
    lines = [""] + YUSHANG_BANNER + [""]
    rows = yushang_picker_rows(scan)
    roots = "、".join(scan.get("roots") or [])
    lines.append("  扫描根  " + roots)
    if scan.get("truncated"):
        lines.append("  ⚠ 扫描到时间上限，列表可能不全（YUSHANG_SCAN_ROOTS 可指定目录，--no-scan 跳过）")
    lines.append("")
    if not rows:
        lines.append("  没找到任何 .ariadne/ledger.db。在项目里跑 ari init，或 ari --workspace <目录> 直接开。")
    shown = rows if limit is None else rows[:limit]
    for index, row in enumerate(shown, start=1):
        path = row["workspace"]
        home = os.path.expanduser("~")
        if path.lower().startswith(home.lower()):
            path = "~" + path[len(home):]
        lines.append("   %d  %-18s  %-34s  %3d 节点  ·  ACTIVE %d  ·  可动 %d"
                     % (index, row["project"], path, row["total"], row["active"], row["ready"]))
    if limit is not None and len(rows) > limit:
        lines.append("      …还有 %d 项（去掉 --limit 看全）" % (len(rows) - limit))
    lines += ["", "  共 %d 项。输入编号后 Enter 选（可多位），直接 Enter 选第一个，q 退出。" % len(rows), ""]
    return "\n".join(lines)


# ---------------- 面板 ----------------

def yushang_dispatch(conn, line, project):
    """面板底部的命令。返回 (输出, 是否退出)。"""
    text = (line or "").strip()
    if text == "":
        return "", False
    parts = text.split()
    verb = parts[0].lower()
    rest = parts[1:]
    model = os.environ.get("YUSHANG_ARI_MODEL") or "human"

    def need(index, label):
        if len(rest) <= index:
            raise core.YushangAriError("用法：%s %s" % (verb, label))
        return rest[index]

    try:
        if verb in ("q", "quit", "exit"):
            return "退出。", True
        if verb in ("h", "help"):
            return "\n".join("  %-34s %s" % (keys, desc) for keys, desc in YUSHANG_HELP), False
        if verb in ("w", "work"):
            return core.yushang_open_work(conn, need(0, "<id>"), actor="ai"), False
        if verb in ("c", "claim"):
            return core.yushang_claim(conn, need(0, "<id>"), actor="ai"), False
        if verb in ("x", "resolve"):
            node_id = need(0, "<id> [evidence]")
            evidence = " ".join(rest[1:]).strip()
            return core.yushang_resolve(
                conn, node_id, resolution="(面板内 resolve)",
                evidence=evidence, verified=evidence != "", actor="ai"), False
        if verb in ("p", "prune"):
            node_id = need(0, "<id>")
            action = rest[1] if len(rest) > 1 else "archive"
            reason = " ".join(rest[2:]).strip() or "panel prune"
            merged = ""
            if action == "merge" and len(rest) > 2:
                merged, reason = rest[2], " ".join(rest[3:]).strip() or "panel merge"
            return core.yushang_prune(conn, node_id, action, reason, merged_into=merged,
                                      actor="ai"), False
        if verb in ("l", "lease"):
            return leases_mod.yushang_acquire(conn, need(0, "<path>"), model=model), False
        if verb in ("u", "unlease"):
            return leases_mod.yushang_release(conn, need(0, "<path>"), model=model,
                                             force="--force" in rest), False
        if verb in ("a", "add"):
            title = " ".join(rest).strip()
            if title == "":
                raise core.YushangAriError("用法：a <标题>")
            return core.yushang_add_node(conn, title, type="task", project=project,
                                         created_by="ai"), False
        raise core.YushangAriError("没有这个命令：%s（h 看帮助）" % verb)
    except (core.YushangAriError, leases_mod.YushangLeaseError) as failure:
        return "× " + str(failure), False


def yushang_panel(conn, workspace, project, keys=None, once=False):
    """进入面板。keys 给了就按脚本喂键（测试与演示用），once 只渲染一帧。"""
    feed = list(keys or [])
    log = []
    last = ""
    while True:
        body = cli_mod.yushang_render_dash(conn, project=project)
        screen = [] if once else ["\x1b[2J\x1b[H"]
        screen.append(body)
        if log:
            screen.append("")
            screen.append("  " + "\n  ".join(log[-4:]))
        screen.append("")
        screen.append("  ── 命令 · h 帮助 · q 退出 ──────────────────────────────")
        last = "\n".join(screen)
        if once or not feed:
            break
        action = feed.pop(0)
        if action in ("q", "quit"):
            break
        if action in ("r", "refresh"):
            log.append("↻ 已刷新")
            continue
        if isinstance(action, str) and action.startswith(":"):
            text, stop = yushang_dispatch(conn, action[1:], project)
            log.append(text)
            if stop:
                break
    return last


def yushang_launch(workspace="", project="", keys=None, once=False, db="", scan=True,
                   roots=None):
    """启动器：全局扫描 → 选一行 → 连那本账 → 进面板。"""
    scan_result = {"workspaces": [], "truncated": False, "roots": []}
    if scan:
        scan_result = yushang_scan_workspaces(roots=roots)
        if workspace:
            # 显式工作区优先：把自己的账本排到最前
            for index, entry in enumerate(scan_result["workspaces"]):
                if os.path.abspath(entry["workspace"]).lower() == os.path.abspath(workspace).lower():
                    scan_result["workspaces"].insert(0, scan_result["workspaces"].pop(index))
                    break
    rows = yushang_picker_rows(scan_result)

    chosen_db = db
    chosen_workspace = workspace
    chosen_project = project

    if chosen_project == "" or chosen_db == "":
        if rows:
            pick = None
            if chosen_project:
                for row in rows:
                    if row["project"] == chosen_project and (
                            chosen_workspace == "" or
                            row["workspace"].lower() == os.path.abspath(chosen_workspace).lower()):
                        pick = row
                        break
            if pick is None:
                if chosen_workspace:
                    for row in rows:
                        if row["workspace"].lower() == os.path.abspath(chosen_workspace).lower():
                            pick = row
                            break
                else:
                    pick = rows[0]
            if pick is not None:
                chosen_db, chosen_workspace, chosen_project = pick["db"], pick["workspace"], pick["project"]
        elif chosen_workspace == "":
            chosen_workspace = os.getcwd()

    if chosen_project == "":
        chosen_project = "default"

    conn = core.yushang_connect(chosen_db or None, chosen_workspace)
    try:
        try:
            ledger_row = conn.execute("PRAGMA database_list").fetchone()
            yushang_registry_add(chosen_workspace or os.getcwd(),
                                 (ledger_row[2] if ledger_row else chosen_db) or "")
        except Exception:
            pass
        head = ""
        if once:
            if scan:
                head = yushang_render_picker(scan_result) + "\n已选：%s / %s\n" % (chosen_workspace, chosen_project)
            return head + yushang_panel(conn, chosen_workspace, chosen_project, once=True), conn
        if scan:
            print(yushang_render_picker(scan_result))
            pick = None
            answer = ""
            if sys.stdin.isatty():
                try:
                    answer = input("  选择编号（Enter=第一个，q=退出）: ").strip()
                except EOFError:
                    answer = ""
            if answer.lower() in ("q", "quit"):
                return "退出。", conn
            if answer.isdigit() and 1 <= int(answer) <= len(rows):
                pick = rows[int(answer) - 1]
            if pick is not None:
                chosen_db, chosen_workspace, chosen_project = pick["db"], pick["workspace"], pick["project"]
                conn.close()
                conn = core.yushang_connect(chosen_db, chosen_workspace)
        text = yushang_panel(conn, chosen_workspace, chosen_project, keys=list(keys or []))
        return text, conn
    finally:
        try:
            conn.close()
        except Exception:
            pass


def yushang_main(argv):
    """`ari` / `ari tui` 的入口。"""
    workspace = ""
    project = ""
    db = ""
    keys = []
    once = False
    scan = True
    roots = []
    index = 0
    while index < len(argv):
        item = argv[index]
        if item in ("--workspace", "-w") and index + 1 < len(argv):
            workspace = argv[index + 1]; index += 2
        elif item in ("--project", "-p") and index + 1 < len(argv):
            project = argv[index + 1]; index += 2
        elif item == "--db" and index + 1 < len(argv):
            db = argv[index + 1]; index += 2
        elif item in ("--root", "-r") and index + 1 < len(argv):
            roots.append(argv[index + 1]); index += 2
        elif item == "--no-scan":
            scan = False; index += 1
        elif item in ("--once", "-1"):
            once = True; index += 1
        elif item in ("--keys", "-k") and index + 1 < len(argv):
            keys = argv[index + 1].split(); index += 2
        elif item in ("-h", "--help"):
            print(__doc__)
            print("\n".join("  %-34s %s" % (k, d) for k, d in YUSHANG_HELP))
            return 0
        else:
            if workspace == "":
                workspace = item
            index += 1
    text, conn = yushang_launch(workspace=workspace, project=project, keys=keys,
                                once=once, db=db, scan=scan, roots=roots or None)
    print(text)
    return 0
