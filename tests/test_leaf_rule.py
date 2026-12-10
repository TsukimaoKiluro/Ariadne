"""叶规则自检：不在叶里禁止工作；必须定根建叶；归档子节点后父节点重新成为叶。"""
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


def rejects(fn, needle):
    try:
        fn()
    except core.YushangAriError as failure:
        return needle in str(failure), str(failure)
    return False, "没有报错"


tmp = tempfile.mkdtemp()
conn = core.yushang_connect(os.path.join(tmp, "ledger.db"))
root = core.yushang_add_node(conn, title="根", created_by="human")
mid = core.yushang_add_node(conn, title="中间枝", parent_id=root, created_by="human")
leaf = core.yushang_add_node(conn, title="真叶", parent_id=mid, created_by="human")
sibling = core.yushang_add_node(conn, title="另一片叶", parent_id=mid, created_by="human")

# 1. 父节点 / 中间节点都不是叶：work 与 claim 都拒绝
for node, name in ((root, "根"), (mid, "中间枝")):
    good, why = rejects(lambda n=node: core.yushang_open_work(conn, n, actor="ai"), "只在叶里工作")
    check("work 拒绝非叶：%s" % name, good, why)
    good, why = rejects(lambda n=node: core.yushang_claim(conn, n, actor="ai"), "只在叶里工作")
    check("claim 拒绝非叶：%s" % name, good, why)

# 2. 错误信息必须给出补救路径：定根 + 建叶
good, why = rejects(lambda: core.yushang_claim(conn, mid, actor="ai"), "新建")
check("错误信息给出「新建叶」的补救", good, why)
good, _ = rejects(lambda: core.yushang_claim(conn, root, actor="ai"), "根")
check("错误信息提到归属的根", good)

# 3. 叶可以正常开工
work_text = core.yushang_open_work(conn, leaf, actor="ai")
check("work 叶通过", "status=active" in work_text, work_text[:60])
core.yushang_release(conn, leaf, actor="ai")
check("claim 叶通过", "CLAIM" in core.yushang_claim(conn, sibling, actor="ai"))
core.yushang_release(conn, sibling, actor="ai")

# 4. working set 的 NEXT 不把父节点当活
ws = core.yushang_working_set(conn, limit=6)
next_block = ws.split("NEXT", 1)[1].split("COUNTS", 1)[0]
check("NEXT 不含根", root not in next_block, next_block[:80])
check("NEXT 不含中间枝", mid not in next_block, next_block[:80])
check("NEXT 含叶", leaf in next_block or sibling in next_block, next_block[:80])
check("RULE 写明叶规则", "只在叶里工作" in ws)

# 5. 子节点全部归档后，父节点重新成为叶（活子节点判定）
core.yushang_prune(conn, leaf, "archive", "不做了", actor="ai")
core.yushang_prune(conn, sibling, "archive", "也不做了", actor="ai")
check("子节点归档后 mid 重新是叶", "CLAIM" in core.yushang_claim(conn, mid, actor="ai"))
core.yushang_release(conn, mid, actor="ai")

# 6. 新建叶的完整路径：定根 -> add_node -> claim
new_leaf = core.yushang_add_node(conn, title="新切出来的叶", parent_id=root, created_by="ai")
check("新建叶可 claim", "CLAIM" in core.yushang_claim(conn, new_leaf, actor="ai"))
core.yushang_release(conn, new_leaf, actor="ai")

print("\nALL PASS (%d assertions)" % ok if bad == 0 else "\nFAILED %d" % bad)
sys.exit(0 if bad == 0 else 1)
