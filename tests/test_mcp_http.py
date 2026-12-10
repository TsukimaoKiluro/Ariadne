"""HTTP MCP 传输自检：多客户端共用同一个账本，工具可调，租约冲突可跨连接生效。"""
import json
import os
import sys
import tempfile
import threading
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ari import core, leases, mcp_http  # noqa: E402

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


# 独立账本，别弄脏真工作区
root = tempfile.mkdtemp()
db = os.path.join(root, "ledger.db")
os.environ["YUSHANG_ARI_DB"] = db
conn = core.yushang_connect(db, root)
core.yushang_add_node(conn, title="HTTP 传输根", type="issue", project="default")
conn.close()

import socket  # noqa: E402
sock = socket.socket()
sock.bind(("127.0.0.1", 0))
port = sock.getsockname()[1]
sock.close()

thread = threading.Thread(
    target=mcp_http.yushang_serve_http, args=("127.0.0.1", port, root), daemon=True)
thread.start()

import time  # noqa: E402
time.sleep(0.6)
base = "http://127.0.0.1:%d" % port


def rpc(payload):
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(base + "/mcp", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


print("== 1. initialize / tools/list ==")
init = rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
check("initialize 返回 serverInfo", init["result"]["serverInfo"]["name"] == "ariadne", init)
listing = rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
check("tools/list 有 21 个工具", len(listing["result"]["tools"]) == 21,
      len(listing["result"]["tools"]))

print("== 2. 通知返回 202、无正文 ==")
req = urllib.request.Request(base + "/mcp",
                             data=json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode(),
                             headers={"Content-Type": "application/json"})
with urllib.request.urlopen(req, timeout=10) as resp:
    check("通知 202", resp.status == 202, resp.status)

print("== 3. 调工具（跨 HTTP）==")
call = rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "ari_tree", "arguments": {}}})
check("ari_tree 有内容", not call["result"]["isError"] and "HTTP 传输根" in call["result"]["content"][0]["text"],
      call["result"]["content"][0]["text"][:80])

print("== 4. 批量请求 ==")
batch = rpc([
    {"jsonrpc": "2.0", "id": 10, "method": "ping"},
    {"jsonrpc": "2.0", "id": 11, "method": "tools/call",
     "params": {"name": "ari_where", "arguments": {}}},
])
check("批量两条都回", len(batch) == 2 and batch[0]["result"] == {}, batch)

print("== 5. 跨连接租约冲突（模拟两个 agent）==")
first = rpc({"jsonrpc": "2.0", "id": 20, "method": "tools/call",
             "params": {"name": "ari_lease", "arguments": {"path": "src/app.py", "model": "gpt-6.1-sol"}}})
check("A 拿到租约", not first["result"]["isError"], first["result"]["content"][0]["text"])
second = rpc({"jsonrpc": "2.0", "id": 21, "method": "tools/call",
              "params": {"name": "ari_lease", "arguments": {"path": "src/app.py", "model": "claude-opus-5-5"}}})
text = second["result"]["content"][0]["text"]
check("B 被拒且点名持有者", second["result"]["isError"] and "gpt-6.1-sol" in text, text)

print("== 6. 并发写账本不出 database is locked ==")
errors = []


def worker(index):
    try:
        reply = rpc({"jsonrpc": "2.0", "id": 100 + index, "method": "tools/call",
                     "params": {"name": "ari_add_node",
                                "arguments": {"title": "并发节点 %d" % index, "type": "issue"}}})
        if reply["result"]["isError"]:
            errors.append(reply["result"]["content"][0]["text"])
    except Exception as exc:
        errors.append(str(exc))


threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
[t.start() for t in threads]
[t.join() for t in threads]
check("6 个并发写全部成功", not errors, errors[:2])

print("== 7. /health ==")
with urllib.request.urlopen(base + "/health", timeout=10) as resp:
    health = json.loads(resp.read().decode("utf-8"))
check("health 有账本与租约", health["ok"] and "ledger" in health and isinstance(health["leases"], list),
      list(health)[:5])
check("health 里能看到那个租约", any(item["model"] == "gpt-6.1-sol" for item in health["leases"]),
      health["leases"])

print("\nALL PASS (%d assertions)" % ok if bad == 0 else "\nFAILED %d" % bad)
sys.exit(0 if bad == 0 else 1)
