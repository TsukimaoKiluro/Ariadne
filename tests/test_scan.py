"""扫描与全列：抬头用指定大字、扫描能找到多个工作区、列表不截断。"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ari import core, tui  # noqa: E402

ok = 0
bad = 0


def check(name, cond, detail=""):
    global ok, bad
    if cond:
        ok += 1
        print("PASS", name)
    else:
        bad += 1
        print("FAIL", name, detail)


print("== 1. 抬头是用户指定的那三行 ==")
expected = [
    "█▀▀█ █▀▀▄ ▀█▀ █▀▀█ █▀▀▄ █▄ █ █▀▀▀",
    "█▄▄█ █▄▄▀  █  █▀▀█ █  █ █ ▀█ █▀▀ ",
    "▀  ▀ ▀  ▀ ▀▀▀ ▀  ▀ ▀▀▀  ▀  ▀ ▀▀▀▀",
]
check("三行逐字一致", tui.YUSHANG_BANNER == expected, tui.YUSHANG_BANNER)
picker = tui.yushang_render_picker({"workspaces": [], "truncated": False, "roots": ["/tmp"]})
check("选择器里印的就是这三行", all(line in picker for line in expected), picker[:120])

print("== 2. 全局扫描：多个工作区都能找到 ==")
tmp = tempfile.mkdtemp()
made = []
for index in range(3):
    ws = os.path.join(tmp, "proj%d" % index)
    os.makedirs(os.path.join(ws, ".ariadne"), exist_ok=True)
    conn = core.yushang_connect(os.path.join(ws, ".ariadne", "ledger.db"), ws)
    for node in range(index + 1):
        core.yushang_add_node(conn, "项目 %d 的第 %d 个节点" % (index, node),
                              type="task", project="proj%d" % index)
    conn.close()
    made.append(ws)

# 深埋的账本（超过 max_depth）与 node_modules 里的账本都不该被扫到
deep = os.path.join(tmp, "a", "b", "c", "d", "e", "f", "deep")
os.makedirs(os.path.join(deep, ".ariadne"), exist_ok=True)
dconn = core.yushang_connect(os.path.join(deep, ".ariadne", "ledger.db"), deep)
core.yushang_add_node(dconn, "深埋的", type="task")
dconn.close()
skipped = os.path.join(tmp, "node_modules", "pkg")
os.makedirs(os.path.join(skipped, ".ariadne"), exist_ok=True)
sconn = core.yushang_connect(os.path.join(skipped, ".ariadne", "ledger.db"), skipped)
core.yushang_add_node(sconn, "依赖里的", type="task")
sconn.close()

scan = tui.yushang_scan_workspaces(roots=[tmp], max_depth=3, budget=20)
found = [entry["workspace"] for entry in scan["workspaces"]]
check("三个工作区都扫到", len([p for p in found if os.sep + "proj" in p]) == 3, found)
check("深埋的不扫（超深度）", not any(p.endswith("deep") for p in found), found)
check("node_modules 跳过", not any("node_modules" in p for p in found), found)
check("未超时", scan["truncated"] is False)

print("== 3. 列表全列：不截断 ==")
rows = tui.yushang_picker_rows(scan)
# 登记簿里的历史工作区也会入列，所以只断言「这三个都在」，不写死总行数
scanned = {row["workspace"] for row in rows}
check("三个工作区都在扫描结果里", {os.path.abspath(p) for p in made} <= scanned, sorted(scanned))
check("行数不少于三个工作区", len(rows) >= 3, len(rows))
many = {"workspaces": [], "truncated": False, "roots": [tmp]}
for index in range(12):
    many["workspaces"].append({"workspace": os.path.join(tmp, "p%02d" % index),
                               "db": os.path.join(tmp, "p%02d" % index, ".ariadne", "ledger.db"),
                               "projects": [{"project": "proj%02d" % index, "total": index + 1,
                                             "active": 0, "ready": index}],
                               "total": index + 1, "active": 0, "ready": index})
text = tui.yushang_render_picker(many)
check("12 项全列出", text.count("节点") == 12, text.count("节点"))
check("没有『还有 N 项』", "还有" not in text)
check("编号到 12", "  12 " in text, text.splitlines()[-3:])
check("末尾报告总数", "共 12 项" in text)

print("== 4. 指定 --limit 才截断 ==")
limited = tui.yushang_render_picker(many, limit=5)
check("limit=5 只列 5", limited.count("节点") == 5, limited.count("节点"))
check("并报告剩余", "还有 7 项" in limited)

print("\nALL PASS (%d assertions)" % ok if bad == 0 else "\nFAILED %d" % bad)
sys.exit(0 if bad == 0 else 1)
