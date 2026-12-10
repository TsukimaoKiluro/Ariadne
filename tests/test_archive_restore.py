"""归档/恢复全链路自检：core -> 事件 -> who，逐条断言。"""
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
ledger = os.path.join(tmp, "ledger.db")
conn = core.yushang_connect(ledger)
os.environ["YUSHANG_ARI_MODEL"] = "deepseek-flash"
root = core.yushang_add_node(conn, title="归档自检根", created_by="human")
kid = core.yushang_add_node(conn, title="一个被证伪的做法", parent_id=root, created_by="ai")

# 1. 归档（已过时 = 归档）
core.yushang_prune(conn, kid, "archive", "这条路走不通", actor="ai")
row = conn.execute("SELECT status FROM yushang_nodes WHERE id=?", (kid,)).fetchone()
check("archive 后 status=archived", row["status"] == "archived", row["status"])

# 2. 归档节点仍在库里（不是物理删除）
alive = conn.execute("SELECT COUNT(*) c FROM yushang_nodes WHERE id=?", (kid,)).fetchone()["c"]
check("归档不物理删除", alive == 1, alive)

# 3. 事件留痕 + 模型
ev = conn.execute(
    "SELECT action, actor, model, payload FROM yushang_events WHERE node_id=? ORDER BY seq DESC LIMIT 1",
    (kid,)).fetchone()
check("archive 事件已记录", ev["action"] == "archive", ev["action"])
check("事件带模型名", ev["model"] == "deepseek-flash", ev["model"])
check("事件带归档理由", "走不通" in (ev["payload"] or ""), ev["payload"])

# 4. 恢复
core.yushang_restore(conn, kid, actor="ai")
row = conn.execute("SELECT status FROM yushang_nodes WHERE id=?", (kid,)).fetchone()
check("restore 后不再是 archived", row["status"] != "archived", row["status"])

# 5. 合并（merged 也属于"已过时"，面板同样灰字删除线）
other = core.yushang_add_node(conn, title="被并入的目标", parent_id=root, created_by="human")
core.yushang_prune(conn, kid, "merge", "同一件事", merged_into=other, actor="ai")
row = conn.execute("SELECT status, merged_into FROM yushang_nodes WHERE id=?", (kid,)).fetchone()
check("merge 后 status=merged", row["status"] == "merged", row["status"])
check("merge 记录去向", row["merged_into"] == other, row["merged_into"])

# 6. 休眠（defer）不是归档，不应被划掉
deferred = core.yushang_add_node(conn, title="以后再说的", parent_id=root, created_by="human")
core.yushang_prune(conn, deferred, "defer", "先放一边", actor="ai")
row = conn.execute("SELECT status, parked FROM yushang_nodes WHERE id=?", (deferred,)).fetchone()
check("defer 仍是 open 且 parked=1", row["status"] == "open" and row["parked"] == 1,
      (row["status"], row["parked"]))

# 7. who 能查到归档动作与模型
text = core.yushang_who(conn, kid, 20)
check("who 输出含 archive 与 restore", "archive" in text and "restore" in text, text[:60])
check("who 输出含模型名", "deepseek-flash" in text, text[:80])

# 8. 归档节点不能 claim（不许并进工作集）
try:
    core.yushang_claim(conn, kid, actor="ai")
    check("归档节点拒绝 claim", False, "没报错")
except core.YushangAriError as failure:
    check("归档节点拒绝 claim", "归档" in str(failure) or "merged" in str(failure), str(failure))

print("\nALL PASS (%d assertions)" % ok if bad == 0 else "\nFAILED %d" % bad)
sys.exit(0 if bad == 0 else 1)
