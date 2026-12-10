"""本机常驻自检：起→探活→状态→停→状态；配置写出；不留下野进程。"""
import json
import os
import socket
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

root = tempfile.mkdtemp()
os.environ["ARIADNE_HOME"] = os.path.join(root, "home")
os.environ["ARIADNE_CWD"] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from ari import core, service  # noqa: E402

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


sock = socket.socket()
sock.bind(("127.0.0.1", 0))
port = sock.getsockname()[1]
sock.close()

print("== 1. 起服务 ==")
started = service.yushang_start(port=port, workspace=root)
check("start 返回 ok", started.get("ok") is True, started)
check("端口在应答", service.yushang_port_alive(port), port)
check("状态文件写了 pid", service.yushang_read_state().get("pid") == started.get("pid"),
      service.yushang_read_state())

print("== 2. 重复起不重复拉进程 ==")
again = service.yushang_start(port=port, workspace=root)
check("第二次是 already", again.get("already") is True, again)
check("pid 没变", again.get("pid") == started.get("pid"), again)

print("== 3. status ==")
info = service.yushang_status()
check("status.running 为真", info["running"] is True, info)
check("status 有 url 和日志", "127.0.0.1" in info["url"] and info["log"].endswith("service.log"), info)
text = service.yushang_format_status(info)
check("人能读的状态里有运行中", "运行中" in text and "自启" in text, text)

print("== 4. 真的能当 MCP 用 ==")
import urllib.request  # noqa: E402
body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode()
req = urllib.request.Request("http://127.0.0.1:%d/mcp" % port, data=body,
                             headers={"Content-Type": "application/json"})
with urllib.request.urlopen(req, timeout=10) as resp:
    listing = json.loads(resp.read().decode())
check("tools/list 21 个", len(listing["result"]["tools"]) == 21, len(listing["result"]["tools"]))

print("== 5. 给客户端写配置 ==")
conf = service.yushang_client_configs(port=port, workspace=root)
check("通用配置落盘", Path(conf["generic"]).exists(), conf["generic"])
payload = json.loads(Path(conf["generic"]).read_text(encoding="utf-8"))
check("stdia 条目指向 mcp_server", payload["mcpServers"]["ariadne"]["args"] == ["-m", "ari.mcp_server"], payload)
check("http 地址带端口", str(port) in payload["ariadneHttp"]["url"], payload["ariadneHttp"])

print("== 6. 停掉 ==")
stopped = service.yushang_stop()
time.sleep(0.6)
check("stop ok", stopped.get("ok") is True, stopped)
check("端口不再应答", not service.yushang_port_alive(port), port)
check("status.running 为假", service.yushang_status()["running"] is False, service.yushang_status())

print("\nALL PASS (%d assertions)" % ok if bad == 0 else "\nFAILED %d" % bad)
sys.exit(0 if bad == 0 else 1)
