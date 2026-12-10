"""不变量：已写入的子叶不可重命名、不可删除。"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ari import core  # noqa: E402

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
leaf = core.yushang_add_node(conn, "已写入的叶", type="task")
print("== 1. 重命名被拒 ==")
try:
    core.yushang_rename(conn, leaf, "改个名")
    check("重命名必须抛错", False, "居然改成功了")
except core.YushangAriError as failure:
    text = str(failure)
    check("重命名被拒", True)
    check("理由点名节点", leaf in text, text[:60])
    check("理由给替代动作", "新建一个叶" in text and "prune" in text, text[:120])

print("== 2. 删除被拒 ==")
try:
    core.yushang_delete(conn, leaf, "不想要了")
    check("删除必须抛错", False, "居然删掉了")
except core.YushangAriError as failure:
    text = str(failure)
    check("删除被拒", True)
    check("理由是只标记不抹除", "只标记不抹除" in text, text[:60])
    check("理由给三种替代", "archive" in text and "defer" in text and "merge" in text)

print("== 3. 标题与原行都没被动过 ==")
row = core.yushang_row(conn, leaf)
check("标题未变", row["title"] == "已写入的叶", row["title"])
check("行还在", row["id"] == leaf)

print("== 4. 拒绝动作留下审计事件 ==")
acts = [r["action"] for r in conn.execute(
    "SELECT action FROM yushang_events WHERE node_id=? ORDER BY seq", (leaf,)).fetchall()]
check("有 rename_refused", "rename_refused" in acts, acts)
check("有 delete_refused", "delete_refused" in acts, acts)

print("== 5. 归档仍然可用（正路没被堵）==")
core.yushang_prune(conn, leaf, "archive", "验证归档可用")
row = core.yushang_row(conn, leaf)
check("归档后仍在库里", row["status"] == "archived", row["status"])

conn.close()
print("\nALL PASS (%d assertions)" % ok if bad == 0 else "\nFAILED %d" % bad)
sys.exit(0 if bad == 0 else 1)
