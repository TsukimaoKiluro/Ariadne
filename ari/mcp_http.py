#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Ariadne MCP over HTTP —— 让 ChatGPT / Claude / DSH 同时连一个工作区。

与 ari.mcp_server 的分工：
  协议逻辑（initialize / tools/list / tools/call）完全复用 mcp_server.yushang_handle，
  这里只加一个 HTTP 传输层，不做第二套业务实现。

为什么是 HTTP：stdio 只能一对一（一个客户端一个进程），
多个 agent 要共用同一个账本就必须有一个常驻端点。并发安全靠三件事：
  1. SQLite WAL + busy_timeout（ari.core.yushang_connect）
  2. 每次请求独立连接、用完就关（不共享 conn 跨线程）
  3. 文件租约表 yushang_leases（写前申请，8 秒自动放手，60 秒兜底）

端点：
  POST /mcp      JSON-RPC 2.0（单条或批量），Streamable HTTP 语义
  GET  /health   账本信息 + 当前租约，给运维和面板看
  GET  /mcp      405（本服务不提供 SSE 流，工具都是即时应答）
"""

import json
import sys
import os
import errno
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ari import core as core_mod          # noqa: E402
from ari import leases as leases_mod      # noqa: E402
from ari import mcp_server                # noqa: E402
from ari import endpoints as endpoints_mod  # noqa: E402

YUSHANG_DEFAULT_PORT = 8770
YUSHANG_MAX_BODY = 4 * 1024 * 1024


class YushangMcpHandler(BaseHTTPRequestHandler):
    server_version = "ariadne-mcp/1.0"
    protocol_version = "HTTP/1.1"

    # ---------- 输出 ----------
    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "content-type, mcp-protocol-version")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")

    def _json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):  # 静音默认日志，避免污染 stdio 客户端
        if os.environ.get("YUSHANG_MCP_HTTP_VERBOSE"):
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # ---------- 请求 ----------
    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if self.path.split("?")[0] == "/health":
            workspace = getattr(self.server, "yushang_workspace", "") or ""
            conn = core_mod.yushang_connect(None, workspace)
            try:
                counts = {}
                for row in conn.execute(
                        "SELECT status AS state, COUNT(*) c FROM yushang_nodes GROUP BY status"):
                    counts[row["state"]] = int(row["c"])
                counts["total"] = sum(counts.values())
                self._json({
                    "ok": True,
                    "server": "ariadne",
                    "protocol": mcp_server.YUSHANG_PROTOCOL,
                    "ledger": str(core_mod.yushang_resolve_ledger(workspace)["db"]),
                    "tools": len(mcp_server.YUSHANG_TOOLS),
                    "counts": counts,
                    "leases": leases_mod.yushang_lease_list(conn),
                })
            finally:
                conn.close()
            return
        self._json({"ok": False, "error": "GET /mcp 不提供 SSE；用 POST /mcp"}, 405)

    def do_POST(self):
        if self.path.split("?")[0] not in ("/mcp", "/"):
            self._json({"ok": False, "error": "not found"}, 404)
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > YUSHANG_MAX_BODY:
            self._json({"ok": False, "error": "bad content-length"}, 400)
            return
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception:
            self._json({"jsonrpc": "2.0", "id": None,
                        "error": {"code": -32700, "message": "parse error"}}, 400)
            return

        # 批量：逐条处理，丢掉通知（None）
        if isinstance(payload, list):
            replies = [self._one(item) for item in payload]
            replies = [item for item in replies if item is not None]
            if not replies:
                self.send_response(202)
                self._cors()
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self._json(replies)
            return

        reply = self._one(payload)
        if reply is None:
            # 通知：202 无正文，符合 Streamable HTTP
            self.send_response(202)
            self._cors()
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._json(reply)

    def _one(self, msg):
        if not isinstance(msg, dict):
            return {"jsonrpc": "2.0", "id": None,
                    "error": {"code": -32600, "message": "invalid request"}}
        try:
            return mcp_server.yushang_handle(msg)
        except Exception as exc:  # 单条失败不拖垮整批
            return {"jsonrpc": "2.0", "id": msg.get("id"),
                    "error": {"code": -32603, "message": str(exc)}}


class YushangMcpServer(ThreadingHTTPServer):
    # Windows 的 SO_REUSEADDR 允许重复绑定同一端口，那会让"端口被占用"永远探测不到
    allow_reuse_address = False
    daemon_threads = True


def yushang_port_busy(host, port):
    import socket
    if not port:
        return False
    try:
        with socket.create_connection((host, port), timeout=0.25):
            return True
    except OSError:
        return False


def yushang_bind_http(host, port, workspace=""):
    """按请求端口绑定；被占用就退回 0（系统分配），返回 (server, 真实端口)。"""
    if yushang_port_busy(host, port):
        busy_port, port = port, 0
        print("[ariadne-mcp] 端口 %d 已被占用，改用系统分配端口 …" % busy_port,
              file=sys.stderr, flush=True)
    try:
        server = YushangMcpServer((host, port), YushangMcpHandler)
    except OSError as failure:
        busy = failure.errno in (errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", 10048)) or \
            getattr(failure, "winerror", None) == 10048
        if busy is False:
            raise
        server = YushangMcpServer((host, 0), YushangMcpHandler)
        print("[ariadne-mcp] 端口 %d 被占用，改用系统分配端口 %d"
              % (port, server.server_address[1]), file=sys.stderr, flush=True)
    server.daemon_threads = True
    server.yushang_workspace = workspace
    return server, server.server_address[1]


def yushang_serve_http(host="127.0.0.1", port=YUSHANG_DEFAULT_PORT, workspace=""):
    server, actual = yushang_bind_http(host, port, workspace)
    ledger = core_mod.yushang_resolve_ledger(workspace)
    url = "http://%s:%d/mcp" % (host, actual)
    endpoints_mod.yushang_publish("mcp-http", {"host": host, "port": actual, "url": url,
                                               "workspace": ledger["workspace"]})
    banner = ("[ariadne-mcp] %s  ledger=%s  workspace=%s  tools=%d"
              % (url, ledger["db"], ledger["workspace"], len(mcp_server.YUSHANG_TOOLS)))
    print(banner, file=sys.stderr, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    argv = sys.argv[1:]
    host = "127.0.0.1"
    port = YUSHANG_DEFAULT_PORT
    workspace = ""
    index = 0
    while index < len(argv):
        item = argv[index]
        if item == "--host" and index + 1 < len(argv):
            host = argv[index + 1]
            index += 2
        elif item == "--port" and index + 1 < len(argv):
            port = int(argv[index + 1])
            index += 2
        elif item == "--workspace" and index + 1 < len(argv):
            workspace = argv[index + 1]
            index += 2
        else:
            index += 1
    raise SystemExit(yushang_serve_http(host, port, workspace))
