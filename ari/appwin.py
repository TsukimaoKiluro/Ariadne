"""ari app —— 原生窗口，长得跟 DSH 侧边栏那块终端面板一样。

要像，就得跟 DSH 面板同一个视觉语法，而不是把纯文本塞进文本框：
  · 顶部三行 ASCII 抬头
  · 计数条（ACTIVE/NEXT/BLOCKED/待确认/已解决/已验证/已归档）
  · 树：灰色树线、状态字形、黄色 id、按状态/热度上色、用户需求 ◆、ACTIVE 绿底
  · 归档节点整行灰 + 中划线
  · 资源调配（租约）：谁占着哪个文件、还剩几秒
  · 最近事件
  · 底部一行图例

渲染成「一行 = 若干 (文本, 样式) 片段」，再交给 tk 逐段上色 —— 这样颜色是按片段来的，
不是整行一个色，和 DSH 面板是一个路子。
"""

import os
import subprocess
import sys

from . import core
from . import tui as tui_mod

BANNER = [
    "█▀▀█ █▀▀▄ ▀█▀ █▀▀█ █▀▀▄ █▄ █ █▀▀▀",
    "█▄▄█ █▄▄▀  █  █▀▀█ █  █ █ ▀█ █▀▀ ",
    "▀  ▀ ▀  ▀ ▀▀▀ ▀  ▀ ▀▀▀  ▀  ▀ ▀▀▀▀",
]

BG = "#0d1117"
FG = "#c9d1d9"
DIM = "#6e7681"
ID = "#e3b341"
GREEN = "#3fb950"
RED = "#f85149"
BLUE = "#58a6ff"
PURPLE = "#bc8cff"
YELLOW = "#d29922"
ACTIVE_BG = "#12301f"
RECENT_BG = "#0f2417"

GLYPH = {
    "proposed": "◇", "open": "○", "active": "●", "blocked": "⊘",
    "resolved": "◐", "verified": "✓", "archived": "·", "merged": "→",
}
SEV = {"high": RED, "med": YELLOW, "low": DIM}
STATUS_TONE = {
    "blocked": RED, "resolved": BLUE, "verified": GREEN,
    "archived": DIM, "merged": DIM, "proposed": PURPLE,
}


def yushang_rich_lines(conn, project="", show_archive=True):
    """返回 [(segments, bg)]；segments = [(text, tag)]，tag 是下面 tag_color 里的键。"""
    rows = conn.execute("SELECT * FROM yushang_nodes ORDER BY seq, id").fetchall()
    nodes = [dict(row) for row in rows]
    by_parent = {}
    for node in nodes:
        if project and (node.get("project") or "default") != project:
            continue
        key = node.get("parent_id") or ""
        by_parent.setdefault(key, []).append(node)
    rank = {"high": 0, "med": 1, "low": 2}
    for bucket in by_parent.values():
        bucket.sort(key=lambda n: (rank.get(n.get("severity"), 3), n.get("id", "")))

    counts = {"active": 0, "open": 0, "proposed": 0, "blocked": 0,
              "resolved": 0, "verified": 0, "archived": 0, "merged": 0}
    for node in nodes:
        if project and (node.get("project") or "default") != project:
            continue
        status = node.get("status") or "open"
        counts[status] = counts.get(status, 0) + 1

    lines = []

    def push(segments, bg=""):
        lines.append({"segments": segments, "bg": bg})

    push([("ACTIVE ", "dim"), (str(counts.get("active", 0)), "ok"),
          ("   NEXT ", "dim"), (str(counts.get("open", 0) + counts.get("proposed", 0)), "id"),
          ("   BLOCKED ", "dim"), (str(counts.get("blocked", 0)), "err" if counts.get("blocked") else "dim"),
          ("   待确认 ", "dim"), (str(counts.get("proposed", 0)), "dim"),
          ("   已解决 ", "dim"), (str(counts.get("resolved", 0)), "dim"),
          ("   已验证 ", "dim"), (str(counts.get("verified", 0)), "ok"),
          ("   已归档 ", "dim"), (str(counts.get("archived", 0) + counts.get("merged", 0)), "dim")])
    push([])

    archived = 0
    for root in by_parent.get("", []):
        _walk(root, "", by_parent, show_archive, push)
    if show_archive is False:
        archived = counts.get("archived", 0) + counts.get("merged", 0)

    push([])
    leases = []
    try:
        from . import leases as leases_mod
        leases = leases_mod.yushang_lease_list(conn)
    except Exception:
        leases = []
    if leases:
        push([("资源调配 · %d 个租约" % len(leases), "dim")])
        for lease in leases[:8]:
            remaining = max(0, int(float(lease.get("remaining") or 0)))
            push([("  ", "dim"), (lease.get("path", ""), "id"),
                  ("  ", "dim"), (lease.get("model", "") or "?", "user"),
                  ("  ", "dim"), ("%ds" % remaining, "dim")])
    else:
        push([("资源调配 · 0 个租约（没有 AI 在占用文件）", "dim")])

    push([])
    push([("最近事件", "dim")])
    events = conn.execute(
        "SELECT ts, node_id, action, actor, model FROM yushang_events "
        "ORDER BY seq DESC LIMIT 6").fetchall()
    for event in events:
        who = event["model"] or event["actor"] or ""
        push([("  ", "dim"), (event["node_id"] or "-", "id"),
              ("  ", "dim"), (event["action"] or "", "text"),
              ("  ", "dim"), (who, "user"),
              ("  ", "dim"), (event["ts"] or "", "dim")])

    push([])
    push([("○ ", "ok"), ("热度=越近越暖  ", "dim"),
          ("● ", "ok"), ("ACTIVE  ", "dim"),
          ("✓ ", "ok"), ("已验证  ", "dim"),
          ("· ", "dim"), ("归档（灰+中划线）  ", "dim"),
          ("◆ ", "user"), ("用户提出", "dim")])
    return lines


def _walk(node, prefix, by_parent, show_archive, push):
    status = node.get("status") or "open"
    if show_archive is False and status in ("archived", "merged"):
        for child in by_parent.get(node["id"], []):
            _walk(child, prefix, by_parent, show_archive, push)
        return
    obsolete = status in ("archived", "merged")
    children = [child for child in by_parent.get(node["id"], [])
                if show_archive or (child.get("status") or "") not in ("archived", "merged")]
    tone = "strike" if obsolete else "text"
    glyph_tag = "dim" if obsolete else (
        "ok" if status in ("active", "verified") else
        "err" if status == "blocked" else
        "info" if status == "resolved" else
        "user" if status == "proposed" else "text")
    segments = [(prefix, "dim")] if prefix else []
    segments += [(GLYPH.get(status, "?"), glyph_tag), (" " + node["id"], tone if obsolete else "id"),
                 (" " + (node.get("title") or ""), tone)]
    if (node.get("source") or "") == "user":
        segments.append((" ◆", "user"))
    segments.append(("  " + (node.get("severity") or ""), "dim"))
    bg = ""
    if status == "active":
        bg = ACTIVE_BG
    elif node.get("status") == "open" and (node.get("updated_at") or "") >= _recent_cut():
        bg = RECENT_BG
    push(segments, bg)
    for index, child in enumerate(children):
        last = index == len(children) - 1
        _walk(child, prefix + ("└─ " if last else "├─ "),
              by_parent, show_archive, push)


def _recent_cut(seconds=120):
    import time
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - seconds))


def yushang_main(argv=None, selftest_ms=0):
    import tkinter as tk
    from tkinter import ttk

    args = list(argv or [])
    workspace, project, db, index = "", "", "", 0
    while index < len(args):
        item = args[index]
        if item in ("--workspace", "-w") and index + 1 < len(args):
            workspace = args[index + 1]; index += 2
        elif item in ("--project", "-p") and index + 1 < len(args):
            project = args[index + 1]; index += 2
        elif item == "--db" and index + 1 < len(args):
            db = args[index + 1]; index += 2
        else:
            if workspace == "":
                workspace = item
            index += 1

    scan = tui_mod.yushang_scan_workspaces()
    rows = tui_mod.yushang_picker_rows(scan)
    if not rows:
        rows = [{"workspace": workspace or os.getcwd(), "db": db, "project": "default"}]
    state = {"conn": None, "workspace": "", "project": ""}

    root = tk.Tk()
    root.title("Ariadne · 账本面板")
    root.geometry("1060x760")
    root.configure(bg=BG)

    header = tk.Frame(root, bg=BG)
    header.pack(fill="x", padx=12, pady=(10, 0))
    banner = tk.Label(header, text="\n".join(BANNER), justify="left", anchor="w",
                      bg=BG, fg=GREEN, font=("Cascadia Mono", 10, "bold"))
    banner.pack(anchor="w")

    bar = tk.Frame(root, bg=BG)
    bar.pack(fill="x", padx=12, pady=(6, 4))
    tk.Label(bar, text="项目", bg=BG, fg=DIM, font=("Cascadia Mono", 10)).pack(side="left")
    labels = ["%s  ·  %s" % (row["project"], row["workspace"]) for row in rows]
    picker = ttk.Combobox(bar, values=labels, state="readonly", width=70,
                          font=("Cascadia Mono", 10))
    picker.current(0)
    picker.pack(side="left", padx=8)

    body = tk.Text(root, bg=BG, fg=FG, insertbackground=FG, wrap="none",
                   font=("Cascadia Mono", 10), padx=14, pady=8,
                   borderwidth=0, highlightthickness=0)
    body.pack(fill="both", expand=True, padx=12, pady=4)
    body.configure(state="disabled")
    for name, color in (("text", FG), ("dim", DIM), ("id", ID), ("ok", GREEN),
                        ("err", RED), ("info", BLUE), ("user", PURPLE),
                        ("warn", YELLOW), ("strike", DIM)):
        body.tag_configure(name, foreground=color)
    body.tag_configure("strike", overstrike=True, foreground=DIM)
    body.tag_configure("row_active", background=ACTIVE_BG)
    body.tag_configure("row_recent", background=RECENT_BG)

    input_row = tk.Frame(root, bg="#161b22")
    input_row.pack(fill="x", side="bottom")
    tk.Label(input_row, text=" ari ›", bg="#161b22", fg=GREEN,
             font=("Cascadia Mono", 10, "bold")).pack(side="left", pady=8)
    entry = tk.Entry(input_row, bg="#161b22", fg=FG, insertbackground=FG,
                     font=("Cascadia Mono", 10), borderwidth=0)
    entry.pack(side="left", fill="x", expand=True, padx=(2, 8), pady=8)
    tk.Label(input_row, text="h 帮助 · q 关闭 · Enter 执行 ", bg="#161b22", fg=DIM,
             font=("Cascadia Mono", 9)).pack(side="right", padx=8)

    def paint():
        try:
            lines = yushang_rich_lines(state["conn"], state["project"])
        except Exception as failure:
            lines = [{"segments": [("× 读取账本失败：%s" % failure, "err")], "bg": ""}]
        body.configure(state="normal")
        body.delete("1.0", "end")
        for item in lines:
            row_tags = [item["bg"] == ACTIVE_BG and "row_active" or
                        (item["bg"] == RECENT_BG and "row_recent" or "")]
            row_tag = "row_active" if item["bg"] == ACTIVE_BG else (
                "row_recent" if item["bg"] == RECENT_BG else "")
            start = body.index("end-1c")
            for text, tag in item["segments"]:
                body.insert("end", text, (tag,))
            body.insert("end", "\n")
            if row_tag:
                body.tag_add(row_tag, start, "end-1c")
        body.configure(state="disabled")
        body.see("end")
        root.title("Ariadne · %s / %s" % (state["workspace"], state["project"]))

    def connect(row):
        if state["conn"] is not None:
            try:
                state["conn"].close()
            except Exception:
                pass
        state["conn"] = core.yushang_connect(row.get("db") or None, row["workspace"])
        state["workspace"] = row["workspace"]
        state["project"] = row["project"]
        try:
            real_db = state["conn"].execute("PRAGMA database_list").fetchone()[2]
            tui_mod.yushang_registry_add(row["workspace"], real_db)
        except Exception:
            pass
        paint()

    def submit(_event=None):
        command = entry.get().strip()
        entry.delete(0, "end")
        if command in ("q", "quit", "exit"):
            root.destroy()
            return
        if command:
            tui_mod.yushang_dispatch(state["conn"], command, state["project"])
        paint()

    picker.bind("<<ComboboxSelected>>", lambda _e: connect(rows[picker.current()]))
    entry.bind("<Return>", submit)
    root.bind("<Escape>", lambda _e: entry.delete(0, "end"))

    def tick():
        if not root.winfo_exists():
            return
        try:
            paint()
        except Exception:
            pass
        root.after(3000, tick)

    connect(rows[0])
    root.after(3000, tick)
    if selftest_ms > 0:
        root.after(selftest_ms, root.destroy)
    root.mainloop()
    try:
        if state["conn"] is not None:
            state["conn"].close()
    except Exception:
        pass
    if selftest_ms > 0:
        print("APP WINDOW OK")
    return 0


def yushang_console_command(argv):
    tail = " ".join('"%s"' % item if " " in item else item for item in (argv or []))
    inner = "ari tui" + (" " + tail if tail else "")
    if os.name != "nt":
        return ["x-terminal-emulator", "-e", "sh", "-c", inner]
    wt = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WindowsApps", "wt.exe")
    if os.path.isfile(wt):
        return [wt, "-w", "-1", "new-tab", "--title", "Ariadne", "cmd", "/k", inner]
    return ["cmd.exe", "/c", "start", "Ariadne", "cmd", "/k", inner]


def yushang_open_console_window(argv=None, print_only=False):
    command = yushang_console_command(argv)
    if print_only:
        print(" ".join(command))
        return 0
    flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0
    subprocess.Popen(command, creationflags=flags, close_fds=True)
    print("已在独立窗口打开 Ariadne 面板。")
    return 0
