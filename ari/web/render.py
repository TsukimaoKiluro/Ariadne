"""DSH 侧栏面板的逐行还原：把 dsh-plugin/client.js 里 LedgerTab 画出来的那些行，
在服务端按同样的字形、色调、前缀与顺序拼出来，前端只负责上色。

对照源码：client.js 的 GLYPH / STATUS_TONE / GIT_BADGE / heatColor / forestOf /
nodeSegments / LedgerTab 正文部分。
"""

import sqlite3
import time

GLYPH = {
    "proposed": "◇",
    "open": "○",
    "active": "●",
    "blocked": "⊘",
    "resolved": "◐",
    "verified": "✓",
    "archived": "·",
    "merged": "⇥",
}

STATUS_TONE = {
    "active": "ok",
    "verified": "ok",
    "blocked": "err",
    "proposed": "magenta",
    "resolved": "warn",
    "merged": "magenta",
    "archived": "dim",
    "open": "text",
}

GIT_BADGE = {
    "committed": ("✔", "ok"),
    "modified": ("±", "warn"),
    "untracked": ("+", "dim"),
    "conflict": ("⚠", "err"),
    "merged": ("→", "dim"),
}

HEAT_GREEN = (78, 201, 122)
HEAT_GRAY = (107, 116, 128)
OBSOLETE = ("archived", "merged")
HEAT_TONES = ("open", "proposed", "blocked")


def yushang_heat_color(value):
    """heat 1.0 → #4ec97a，0.0 → #6b7480（和源码 blend(HEAT_GREEN, HEAT_GRAY) 同一条线）。"""
    ratio = max(0.0, min(1.0, float(value)))
    rgb = [int(round(HEAT_GREEN[i] + (HEAT_GRAY[i] - HEAT_GREEN[i]) * (1 - ratio))) for i in range(3)]
    return "rgb(%d,%d,%d)" % tuple(rgb)


def _segment(text, tone, style=None):
    seg = {"t": text, "tone": tone}
    if style:
        seg["style"] = style
    return seg


def _heat_of(row):
    stamp = row.get("updated_at") or row.get("created_at") or ""
    try:
        moment = time.mktime(time.strptime(str(stamp)[:19], "%Y-%m-%d %H:%M:%S"))
    except (ValueError, TypeError):
        return 0.5
    hours = max(0.0, (time.time() - moment) / 3600.0)
    return max(0.0, min(1.0, 1.0 - hours / 48.0))


def yushang_node_segments(row, prefix=""):
    segments = []
    status = row.get("status") or "open"
    obsolete = status in OBSOLETE
    dim_style = {"color": "#5c6773"} if obsolete else None
    if prefix:
        segments.append(_segment(prefix, "dim", dim_style))

    heat = _heat_of(row)
    if status in HEAT_TONES:
        tone = "text"
        style = dim_style or {"color": yushang_heat_color(heat)}
    else:
        tone = "dim" if obsolete else STATUS_TONE.get(status, "text")
        style = dim_style

    segments.append(_segment(GLYPH.get(status, "?"), tone, style))
    segments.append(_segment(" " + str(row.get("id", "")), "dim" if obsolete else "id", dim_style))

    if (row.get("source") or "") == "user":
        segments.append(_segment(" ◆", "text", dim_style or {"color": "#c678dd"}))

    title_style = {"color": "#5c6773", "textDecoration": "line-through"} if obsolete else None
    if not obsolete and status == "active":
        title_style = {"background": "rgba(78, 201, 122, 0.34)", "borderRadius": "2px"}
    segments.append(_segment(" " + str(row.get("title", "")), "dim" if obsolete else "text", title_style))

    segments.append(_segment("  " + (row.get("severity") or ""), "dim", dim_style))

    state = row.get("git_state")
    if state in GIT_BADGE:
        mark, tone_name = GIT_BADGE[state]
        segments.append(_segment(" " + mark, tone_name, dim_style))
    return segments


def yushang_forest(rows, show_archive=True):
    """client.js forestOf 的等价实现：按严重度排序，用 ├─ / └─ / │  画出真树。"""
    present = {str(row.get("id")) for row in rows}
    by_parent = {}
    for row in rows:
        parent = row.get("parent_id") or ""
        if parent and parent not in present:
            parent = ""
        by_parent.setdefault(parent, []).append(row)

    rank = {"high": 0, "med": 1, "low": 2}
    for bucket in by_parent.values():
        bucket.sort(key=lambda r: (rank.get(r.get("severity"), 3), str(r.get("id"))))

    def visible(row):
        if show_archive:
            return True
        return row.get("status") not in OBSOLETE and not row.get("parked")

    forest = []
    for root in by_parent.get("", []):
        if not visible(root):
            continue
        branch = []
        stack = [(child, "") for child in reversed(by_parent.get(root.get("id"), []))]
        # 递归改成显式栈，保持和源码一样的缩进前缀
        def walk(items, prefix):
            shown = [item for item in items if visible(item)]
            for index, node in enumerate(shown):
                last = index == len(shown) - 1
                branch.append({"node": node, "prefix": prefix + ("└─ " if last else "├─ ")})
                walk(by_parent.get(node.get("id"), []), prefix + ("   " if last else "│  "))

        walk(by_parent.get(root.get("id"), []), "")
        forest.append({"root": root, "rows": branch})
    return forest


def yushang_panel_lines(db_path, workspace, project):
    rows = _load_rows(db_path, project)
    counts = {}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    active = [r for r in rows if r["status"] == "active"]
    following = [r for r in rows if r["status"] in ("open", "proposed")]
    forest = yushang_forest(rows, show_archive=True)
    leases = _load_leases(db_path)
    activity = _load_events(db_path)
    inbox = counts.get("inbox", 0)

    lines = []

    # 1) 计数行
    segs = []
    segs.append(_segment("ACTIVE ", "dim"))
    segs.append(_segment(str(counts.get("active", 0)), "ok"))
    segs.append(_segment("   NEXT ", "dim"))
    segs.append(_segment(str(len(following)), "accent"))
    segs.append(_segment("   BLOCKED ", "dim"))
    segs.append(_segment(str(counts.get("blocked", 0)), "err"))
    segs.append(_segment("   待确认 ", "dim"))
    segs.append(_segment(str(counts.get("proposed", 0)), "magenta"))
    segs.append(_segment("   INBOX ", "dim"))
    segs.append(_segment(str(inbox), "warn"))
    lines.append({"segs": segs, "class": ""})

    # 2) 符号图例
    lines.append({"class": "ari-legend", "segs": [
        _segment("◆", "text", {"color": "#c678dd"}), _segment("用户提出 ", "text"),
        _segment("○", "text", {"color": "#4ec97a"}), _segment("热度 ", "text"),
        _segment("ACTIVE", "text", {"background": "rgba(78, 201, 122, 0.34)",
                                    "borderRadius": "2px", "padding": "0 3px"}),
        _segment(" 在做 ", "text"),
        _segment("已归档", "text", {"color": "#5c6773", "textDecoration": "line-through"}),
        _segment(" 灰字划线", "text"),
    ]})

    # 3) git 图例
    lines.append({"class": "ari-legend", "segs": [
        _segment("✔", "ok"), _segment(" 已提交 ", "text"),
        _segment("±", "warn"), _segment(" ±HEAD ", "text"),
        _segment("+", "dim"), _segment(" 未入库 ", "text"),
        _segment("⚠", "err"), _segment(" ⚠冲突 ", "text"),
        _segment("→", "dim"), _segment(" →合并", "text"),
    ]})

    # 4) 工作集
    lines.append({"class": "ari-sec", "segs": [_segment("工作集", "accent")]})
    if not active:
        lines.append({"segs": [_segment("没有 ACTIVE。用 work <id> 选一个。", "dim")]})
    for row in active:
        lines.append({"segs": yushang_node_segments(row)})
    if not following:
        lines.append({"segs": [_segment("没有待办。", "dim")]})
    for index, row in enumerate(following, start=1):
        segs = [_segment("  %d. " % index, "dim")]
        segs.extend(yushang_node_segments(row))
        lines.append({"segs": segs})

    # 5) 因果树
    lines.append({"class": "ari-sec", "segs": [
        _segment("因果树 · %d 根 · 含归档（标题划线）" % len(forest), "accent")]})
    for index, branch in enumerate(forest, start=1):
        root = branch["root"]
        segs = [_segment("根 %d  " % index, "dim")]
        segs.extend(yushang_node_segments(root))
        segs.append(_segment("  (%d 项)" % len(branch["rows"]), "dim"))
        lines.append({"segs": segs})
        for row in branch["rows"]:
            lines.append({"segs": yushang_node_segments(row["node"], "  " + row["prefix"])})

    # 6) 资源调配
    lines.append({"class": "ari-sec", "segs": [
        _segment("资源调配 · %d 个租约%s" % (
            len(leases), "" if leases else "（没有 AI 在占用文件）"), "accent")]})
    for lease in leases[:8]:
        hot = int(lease.get("remaining") or 0) <= 15
        lines.append({"segs": [
            _segment("  " + str(lease.get("path") or "")[-44:].ljust(44), "dim"),
            _segment(" " + str(lease.get("model") or "?").ljust(20), "warn" if hot else "ok"),
            _segment(" idle %2ds " % int(lease.get("idle") or 0), "dim"),
            _segment("剩 %2ds" % int(lease.get("remaining") or 0), "warn" if hot else "dim"),
        ]})

    # 7) 最近事件
    if activity:
        lines.append({"class": "ari-sec", "segs": [_segment("最近事件", "accent")]})
        for event in activity[:8]:
            lines.append({"segs": [
                _segment(str(event.get("ts") or "")[5:16] + "  ", "dim"),
                _segment(str(event.get("node_id") or "-"), "id"),
                _segment("  " + str(event.get("action") or ""), "text"),
                _segment("  " + str(event.get("actor") or event.get("model") or ""), "magenta"),
            ]})

    # 8) 状态行
    lines.append({"class": "ari-sec", "segs": [
        _segment("nodes %d · depth %d · ai %s · recover %s" % (
            len(rows), _depth(rows), len(active) > 0 and "on" or "idle", "ok"), "dim")]})
    return lines


def _depth(rows):
    by_id = {str(r.get("id")): r for r in rows}
    best = 0
    for row in rows:
        depth, node = 0, row
        while node.get("parent_id") and str(node.get("parent_id")) in by_id and depth < 64:
            node = by_id[str(node["parent_id"])]
            depth += 1
        best = max(best, depth)
    return best


def _connect(db_path):
    conn = sqlite3.connect("file:%s?mode=ro" % db_path.replace("\\", "/"), uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _load_rows(db_path, project):
    try:
        conn = _connect(db_path)
    except sqlite3.Error:
        return []
    try:
        cur = conn.execute(
            "SELECT id, parent_id, status, title, severity, source, seq, created_at, updated_at "
            "FROM yushang_nodes ORDER BY seq, id")
        rows = []
        for item in cur.fetchall():
            row = dict(item)
            if project and project != "default":
                pass
            rows.append(row)
        return rows
    except sqlite3.Error:
        return []
    finally:
        conn.close()


def _load_leases(db_path):
    try:
        conn = _connect(db_path)
    except sqlite3.Error:
        return []
    try:
        cur = conn.execute(
            "SELECT path, model, remaining, idle FROM yushang_leases ORDER BY id DESC LIMIT 8")
        return [dict(item) for item in cur.fetchall()]
    except sqlite3.Error:
        return []
    finally:
        conn.close()


def _load_events(db_path):
    try:
        conn = _connect(db_path)
    except sqlite3.Error:
        return []
    try:
        cur = conn.execute(
            "SELECT ts, node_id, action, actor, model FROM yushang_events ORDER BY seq DESC LIMIT 8")
        return [dict(item) for item in cur.fetchall()]
    except sqlite3.Error:
        return []
    finally:
        conn.close()
