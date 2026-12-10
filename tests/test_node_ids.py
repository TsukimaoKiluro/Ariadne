"""节点编号：nA0007 方案（每块 9999，块号 A..Z→AA…）。"""
import os
import sqlite3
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


print("== 1. 格式与进位 ==")
cases = {
    1: "nA0001", 7: "nA0007", 19: "nA0019", 20: "nA0020",
    9999: "nA9999", 10000: "nB0001", 19998: "nB9999", 19999: "nC0001",
    259974: "nZ9999", 259975: "nAA0001", 519948: "nAZ9999", 519949: "nBA0001",
}
for seq, want in cases.items():
    got = core.yushang_id_of(seq)
    check("%d → %s" % (seq, want), got == want, got)

print("== 2. 解析与回环 ==")
for seq in (1, 7, 9998, 9999, 10000, 259975, 519949):
    got = core.yushang_seq_of(core.yushang_id_of(seq))
    check("seq_of(id_of(%d))" % seq, got == seq, got)
check("1..29999 全回环", all(core.yushang_seq_of(core.yushang_id_of(n)) == n
                            for n in range(1, 30000)))
check("老编号 n0007 → 7", core.yushang_seq_of("n0007") == 7, core.yushang_seq_of("n0007"))
check("老编号 n0019 → 19", core.yushang_seq_of("n0019") == 19)
check("非法 id 返回 0", core.yushang_seq_of("nope") == 0 and core.yushang_seq_of("") == 0)

print("== 3. 真实分配：老库接着新号 ==")
tmp = tempfile.mkdtemp()
db = os.path.join(tmp, "ledger.db")
conn = core.yushang_connect(db, tmp)
first = core.yushang_add_node(conn, "第一个", type="issue")
second = core.yushang_add_node(conn, "第二个", type="issue")
check("第一号是 nA0001", first == "nA0001", first)
check("第二号是 nA0002", second == "nA0002", second)
conn.execute("INSERT INTO yushang_meta(k, v) VALUES('seq_nodes', '19') "
             "ON CONFLICT(k) DO UPDATE SET v='19'")
third = core.yushang_add_node(conn, "老库后续", type="issue")
check("老库 19 个后接 nA0020", third == "nA0020", third)
conn.close()

print("== 4. meta 丢了也能续号（按现有最大 id 兜底）==")
db2 = os.path.join(tmp, "ledger2.db")
conn2 = core.yushang_connect(db2, tmp)
core.yushang_add_node(conn2, "占位", type="issue")
conn2.execute("DELETE FROM yushang_meta WHERE k='seq_nodes'")
conn2.commit()
bumped = core.yushang_add_node(conn2, "meta 缺失后", type="issue")
check("缺失时接现有最大号", bumped == "nA0002", bumped)
conn2.close()

print("== 5. id 排序仍是时间序（同块内）==")
ids = [core.yushang_id_of(n) for n in (1, 2, 10, 9999)]
check("同块字典序 = 序号序", ids == sorted(ids), ids)

print("\nALL PASS (%d assertions)" % ok if bad == 0 else "\nFAILED %d" % bad)
sys.exit(0 if bad == 0 else 1)
