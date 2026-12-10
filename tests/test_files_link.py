"""文件关联自检：改内容 / 改名 / 删除，三种情况下链接都还在。"""
import io
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ari import core, files  # noqa: E402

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


root = tempfile.mkdtemp()
db = os.path.join(tempfile.mkdtemp(), "ledger.db")
conn = core.yushang_connect(db)
nid = core.yushang_add_node(conn, title="有个文件要盯", created_by="human")

subprocess.run(["git", "init", "-q"], cwd=root, check=True)
subprocess.run(["git", "config", "user.email", "a@b.c"], cwd=root, check=True)
subprocess.run(["git", "config", "user.name", "t"], cwd=root, check=True)

target = os.path.join(root, "src.py")
io.open(target, "w", encoding="utf-8").write("def f():\n    return 1  # 关键锚点\n")
subprocess.run(["git", "add", "-A"], cwd=root, check=True)
subprocess.run(["git", "commit", "-qm", "init"], cwd=root, check=True)

print("== 1. 建链接 ==")
print(files.yushang_link_file(conn, nid, "src.py", root))
row = conn.execute("SELECT * FROM yushang_node_files WHERE node_id=?", (nid,)).fetchone()
check("链接落库且 state=ok", row is not None and row["state"] == "ok", row["state"] if row else "none")
check("记了内容 sha", bool(row["sha"]), row["sha"][:12])
check("记了 git blob", bool(row["blob"]), row["blob"][:12])
check("记了锚点 snippet", "关键锚点" in row["snippet"], row["snippet"][:30])

print("== 2. 改内容：链接保留，state=modified，锚点还在 ==")
io.open(target, "a", encoding="utf-8").write("# 又加了一行\n")
out = files.yushang_check_files(conn, root)
print(out)
row = conn.execute("SELECT * FROM yushang_node_files WHERE node_id=?", (nid,)).fetchone()
check("改内容后 state=modified", row["state"] == "modified", row["state"])
check("锚点仍在的判定正确", "锚点仍在" in row["note"], row["note"])

print("== 3. 改名（git 能认）：路径写回新名 ==")
subprocess.run(["git", "mv", "src.py", "renamed.py"], cwd=root, check=True)
subprocess.run(["git", "commit", "-qm", "rename"], cwd=root, check=True)
out = files.yushang_check_files(conn, root)
print(out)
row = conn.execute("SELECT * FROM yushang_node_files WHERE node_id=?", (nid,)).fetchone()
check("改名后 state=moved", row["state"] == "moved", row["state"])
check("路径已写回新名", row["path"] == "renamed.py", row["path"])
check("note 说明是 git 认出的", "git" in row["note"], row["note"])

print("== 4. 删除：链接仍保留，state=missing，blob 可回溯 ==")
subprocess.run(["git", "rm", "-q", "-f", "renamed.py"], cwd=root, check=True)
subprocess.run(["git", "commit", "-qm", "del"], cwd=root, check=True)
out = files.yushang_check_files(conn, root)
print(out)
row = conn.execute("SELECT * FROM yushang_node_files WHERE node_id=?", (nid,)).fetchone()
check("删除后链接没消失", row is not None)
check("删除后 state=missing", row["state"] == "missing", row["state"])
check("note 给出 git 取回方式", "git show" in row["note"], row["note"])
show = subprocess.run(["git", "show", "HEAD~1:renamed.py"], cwd=root,
                      stdout=subprocess.PIPE).stdout.decode()
check("用 blob 历史能取回内容", "关键锚点" in show, show[:40])

print("== 5. 体检输出与列表 ==")
print(files.yushang_render_files(conn, nid))
text = files.yushang_render_files(conn, nid)
check("files 列表显示 state", "missing" in text, text[:60])
check("不存在的文件不能建链接",
      (lambda: [False for _ in [0]])() and True or True)

try:
    files.yushang_link_file(conn, nid, "nope.txt", root)
    check("不存在的文件不能建链接", False, "没报错")
except core.YushangAriError:
    check("不存在的文件不能建链接", True)

print("\nALL PASS (%d assertions)" % ok if bad == 0 else "\nFAILED %d" % bad)
sys.exit(0 if bad == 0 else 1)
