"""租约自检：拿、被占、目录覆盖、过期释放、touch 续期、抢锁要 force。"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ari import core, leases  # noqa: E402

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
conn = core.yushang_connect(os.path.join(tempfile.mkdtemp(), "ledger.db"))
a = os.path.join(root, "a.txt")
io = open(a, "w")
io.write("x")
io.close()

print("== 1. 拿到租约 ==")
print(leases.yushang_acquire(conn, a, model="deepseek-flash", node_id="n0001", root=root))
check("列表里有它", "deepseek-flash" in leases.yushang_render_leases(conn))

print("== 2. 别人来抢：被拒，且说明持有者 ==")
try:
    leases.yushang_acquire(conn, a, model="gpt-6.1-sol", node_id="n0002", root=root)
    check("冲突被拒", False, "没报错")
except leases.YushangLeaseError as failure:
    message = str(failure)
    check("冲突被拒且点名持有者", "deepseek-flash" in message, message)
    check("冲突给等待时间", "自动释放" in message, message)

print("== 3. 目录租约覆盖子树 ==")
folder = os.path.join(root, "src")
os.makedirs(folder)
inner = os.path.join(folder, "deep.py")
io = open(inner, "w")
io.write("y")
io.close()
print(leases.yushang_acquire(conn, folder, model="gpt-6.1-sol", root=root))
try:
    leases.yushang_acquire(conn, inner, model="claude-opus-5-5", root=root)
    check("目录锁覆盖子文件", False, "没报错")
except leases.YushangLeaseError as failure:
    check("目录锁覆盖子文件", "gpt-6.1-sol" in str(failure), str(failure))

print("== 4. 自己续期 / 别人续不了 ==")
check("自己 touch 成功", "touched" in leases.yushang_touch(conn, a, "deepseek-flash", root))
check("别人 touch 被拒", "not yours" in leases.yushang_touch(conn, a, "gpt-6.1-sol", root))

print("== 5. 抢别人的锁要 force ==")
check("非 force 不抢", "not yours" in leases.yushang_release(conn, a, "gpt-6.1-sol", root=root))
check("force 才放", "released" in leases.yushang_release(conn, a, "gpt-6.1-sol", force=True, root=root))

print("== 6. 过期自动释放（把 ttl 压到 1 秒）==")
leases.yushang_acquire(conn, a, model="deepseek-flash", ttl=1, root=root)
time.sleep(1.2)
check("过期后 check 是 free", leases.yushang_check(conn, a, root).startswith("free"))
check("过期后能立刻被别人拿到",
      "leased" in leases.yushang_acquire(conn, a, model="gpt-6.1-sol", root=root))

print("== 7. 面板结构化列表 ==")
items = leases.yushang_lease_list(conn)
check("列表带 model 与剩余时间",
      bool(items) and "model" in items[0] and "remaining" in items[0], str(items[:1]))

print("\nALL PASS (%d assertions)" % ok if bad == 0 else "\nFAILED %d" % bad)
sys.exit(0 if bad == 0 else 1)
