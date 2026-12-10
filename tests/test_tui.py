"""终端面板：选项目 → 进面板 → 底部命令；以及 `ari` 裸启动不挂死。"""
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ari import core, leases, tui  # noqa: E402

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


tmp = tempfile.mkdtemp()
conn = core.yushang_connect(os.path.join(tmp, "ledger.db"), tmp)
alpha = core.yushang_add_node(conn, "A 项目第一个叶", type="task", project="alpha")
beta = core.yushang_add_node(conn, "B 项目第一个叶", type="task", project="beta")
core.yushang_add_node(conn, "A 项目第二个叶", type="task", project="alpha")

print("== 1. 项目列表 ==")
projects = tui.yushang_projects(conn)
names = [item["project"] for item in projects]
check("两个项目都在", set(names) >= {"alpha", "beta"}, names)
check("节点数对", {p["project"]: p["total"] for p in projects}["alpha"] == 2, projects)

print("== 2. 选项目的渲染 ==")
scan = {"workspaces": [{"workspace": tmp, "db": os.path.join(tmp, ".ariadne", "ledger.db"),
                        "projects": projects,
                        "total": sum(p["total"] for p in projects),
                        "active": 0, "ready": sum(p["ready"] for p in projects)}],
        "truncated": False, "roots": [tmp]}
picker = tui.yushang_render_picker(scan)
check("有抬头", "█▀▀█" in picker, picker[:40])
check("列出项目名", "alpha" in picker and "beta" in picker, picker[:200])
check("给了选法提示", "输入编号" in picker)

print("== 3. 面板命令 ==")
text, stop = tui.yushang_dispatch(conn, "h", "alpha")
check("h 给帮助", "open_work" in text or "work" in text, text[:60])
check("h 不退出", stop is False)

text, _ = tui.yushang_dispatch(conn, "w " + alpha, "alpha")
check("w 能开叶", alpha in text, text[:60])

text, _ = tui.yushang_dispatch(conn, "x %s 已用测试验证" % alpha, "alpha")
check("x 带证据 = verified", "verified" in text, text[:80])

text, _ = tui.yushang_dispatch(conn, "a 面板里建的新任务", "alpha")
check("a 新建节点", "n" in text or "add" in text.lower(), text[:60])

lease_path = os.path.join(tmp, "src", "main.py")
text, _ = tui.yushang_dispatch(conn, "l " + lease_path, "alpha")
check("l 申请租约", "main.py" in text or "租约" in text, text[:80])
held = [row for row in leases.yushang_lease_list(conn) if "main.py" in str(row.get("path", ""))]
check("租约真的落库", len(held) >= 1, held)
text, _ = tui.yushang_dispatch(conn, "u " + lease_path, "alpha")
check("u 释放租约", "main.py" in text or "释放" in text, text[:80])

text, _ = tui.yushang_dispatch(conn, "改个不存在的命令", "alpha")
check("未知命令给反馈", text.startswith("×"), text[:60])

text, stop = tui.yushang_dispatch(conn, "q", "alpha")
check("q 退出", stop is True)

print("== 4. 面板渲染与脚本喂键 ==")
frame = tui.yushang_panel(conn, tmp, "alpha", once=True)
check("帧里有树", alpha in frame, frame[:60])
check("帧里有命令栏", "命令" in frame)
screen = tui.yushang_launch(workspace=tmp, project="alpha", once=True)[0]
check("launch --once 走通", "命令" in screen)

print("== 5. 裸 `ari` 启动不挂死 ==")
env = dict(os.environ)
env["PYTHONPATH"] = ROOT
try:
    run = subprocess.run([sys.executable, "-m", "ari", "--workspace", tmp, "--once"],
                         capture_output=True, text=True, timeout=30, cwd=ROOT, env=env)
    check("退出码 0", run.returncode == 0, (run.stderr or "")[-200:])
    check("打印了面板", "ACTIVE" in (run.stdout or ""), (run.stdout or "")[:80])
except subprocess.TimeoutExpired:
    check("裸 ari 不挂死", False, "30 秒超时")

conn.close()
print("\nALL PASS (%d assertions)" % ok if bad == 0 else "\nFAILED %d" % bad)
sys.exit(0 if bad == 0 else 1)
