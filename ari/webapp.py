"""ari app —— 用 DSH 侧栏同一套技术栈：本机 HTTP 服务 + 网页，然后开成应用窗口。

DSH 侧边栏是 Web（React + 客户端插件，跑在 dsh web 那个壳里）。所以这里不画 tkinter，
而是：起一个只听 127.0.0.1 的小服务 → 吐一个自包含网页 → 用 Edge/Chrome 的
`--app=` 模式打开，得到一个没有地址栏、没有标签页的真窗口，配色与面板语法跟侧栏一致。

    ari app              起服务并开窗口
    ari app --no-window   只起服务、打印 URL（自己拿浏览器开）
    ari app --port 8777   换端口
"""

import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from . import appwin
from . import core
from . import tui as tui_mod

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
BIND_HOST = "127.0.0.1"
DEFAULT_PORT = 8777


def yushang_open_ledger(state):
    """每请求一个连接：ThreadingHTTPServer 每个请求都是新线程，sqlite 连接不能跨线程复用。"""
    return core.yushang_connect(state.get("db") or None, state.get("workspace") or "")


from .web.render import yushang_panel_lines
from . import endpoints as endpoints_mod


def yushang_git_line(workspace):
    """页头那行 git：分支 + 短提交 + 未提交数量；不是仓库就返回空串。"""
    import subprocess

    def run(args):
        try:
            out = subprocess.run(["git"] + args, cwd=workspace, capture_output=True,
                                 text=True, timeout=5)
            return out.stdout.strip()
        except Exception:
            return ""

    branch = run(["rev-parse", "--abbrev-ref", "HEAD"])
    head = run(["rev-parse", "--short", "HEAD"])
    if not branch or not head:
        return ""
    dirty = len([line for line in run(["status", "--porcelain"]).splitlines() if line.strip()])
    return "%s %s · 未提交 %d" % (branch, head, dirty)


class YushangWebHandler(BaseHTTPRequestHandler):
    server_version = "AriadnePanel/1.0"

    def log_message(self, fmt, *args):   # 静音访问日志，别污染终端
        return

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except Exception:
            pass

    def do_GET(self):
        path = urlparse(self.path).path
        state = self.server.yushang_state
        if path in ("/", "/index.html", "/panel"):
            try:
                with open(os.path.join(WEB_DIR, "panel.html"), encoding="utf-8") as handle:
                    self._send(200, handle.read(), "text/html; charset=utf-8")
            except Exception as failure:
                self._send(500, json.dumps({"error": str(failure)}))
            return
        if path == "/api/panel":
            conn = None
            try:
                workspace = state.get("workspace") or ""
                project = state.get("project") or ""
                db = state.get("db") or os.path.join(workspace, ".ariadne", "ledger.db")
                try:
                    lines = yushang_panel_lines(db, workspace, project)
                except Exception:
                    conn = yushang_open_ledger(state)
                    lines = [{"segs": [[t, g] for t, g in line["segments"]]}
                             for line in appwin.yushang_rich_lines(conn, project)]
                payload = {
                    "workspace": workspace,
                    "project": project,
                    "db": db,
                    "git": yushang_git_line(workspace),
                    "at": time.strftime("%H:%M:%S"),
                    "lines": lines,
                }
                self._send(200, json.dumps(payload, ensure_ascii=False))
            except Exception as failure:
                self._send(500, json.dumps({"error": str(failure)}, ensure_ascii=False))
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass
            return
        if path == "/api/projects":
            scan = tui_mod.yushang_scan_workspaces()
            rows = tui_mod.yushang_picker_rows(scan)
            self._send(200, json.dumps({"projects": rows}, ensure_ascii=False))
            return
        if path == "/health":
            self._send(200, json.dumps({"ok": True, "port": self.server.server_address[1]}))
            return
        self._send(404, json.dumps({"error": "not found"}))

    def do_POST(self):
        path = urlparse(self.path).path
        state = self.server.yushang_state
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            payload = {}
        if path == "/api/command":
            command = str(payload.get("cmd") or "").strip()
            conn = None
            try:
                conn = yushang_open_ledger(state)
                output, stop = tui_mod.yushang_dispatch(conn, command, state.get("project") or "")
                self._send(200, json.dumps({"output": output, "exit": bool(stop)}, ensure_ascii=False))
            except Exception as failure:
                self._send(200, json.dumps({"output": "× %s" % failure, "exit": False},
                                           ensure_ascii=False))
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass
            return
        if path == "/api/open":
            workspace = str(payload.get("workspace") or "")
            project = str(payload.get("project") or "default")
            db = str(payload.get("db") or "")
            try:
                if state.get("conn") is not None:
                    state["conn"].close()
            except Exception:
                pass
            state["workspace"], state["project"], state["db"] = workspace, project, db
            try:
                probe = yushang_open_ledger(state)
                try:
                    real_db = probe.execute("PRAGMA database_list").fetchone()[2]
                finally:
                    probe.close()
                tui_mod.yushang_registry_add(workspace, real_db)
            except Exception:
                pass
            self._send(200, json.dumps({"ok": True}))
            return
        self._send(404, json.dumps({"error": "not found"}))


class YushangWebServer(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True


def yushang_port_busy(port, host=None):
    import socket
    if not port:
        return False
    try:
        with socket.create_connection((host or BIND_HOST, port), timeout=0.25):
            return True
    except OSError:
        return False


def yushang_bind(port, workspace="", project="", db=""):
    """端口被占用就退回系统分配（0），并把真实端口登记到 endpoints.json。"""
    state = {"workspace": workspace or os.getcwd(),
             "project": project or "default", "db": db}
    if yushang_port_busy(port):
        print("端口 %d 已被占用，改用系统分配端口 …" % port, flush=True)
        port = 0
    try:
        httpd = YushangWebServer((BIND_HOST, port), YushangWebHandler)
    except OSError as failure:
        busy = getattr(failure, "winerror", None) == 10048 or failure.errno in (98, 48, 10048)
        if busy is False:
            raise
        httpd = YushangWebServer((BIND_HOST, 0), YushangWebHandler)
        print("端口 %d 被占用，改用系统分配端口 %d" % (port, httpd.server_address[1]), flush=True)
    httpd.yushang_state = state
    return httpd


def yushang_serve(port=DEFAULT_PORT, workspace="", project="", db=""):
    httpd = yushang_bind(port, workspace, project, db)
    actual = httpd.server_address[1]
    url = "http://%s:%d/" % (BIND_HOST, actual)
    endpoints_mod.yushang_publish("web", {"host": BIND_HOST, "port": actual, "url": url,
                                          "workspace": httpd.yushang_state["workspace"],
                                          "project": httpd.yushang_state["project"]})
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, url


def yushang_open_window(url, size=(1120, 780)):
    """用 Edge/Chrome 的 --app 模式开窗口：没有地址栏，就是个应用窗口。"""
    edge = None
    for candidate in (
        os.path.join(os.environ.get("ProgramFiles(x86)", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("ProgramFiles", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("ProgramFiles", ""), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
    ):
        if candidate and os.path.isfile(candidate):
            edge = candidate
            break
    args = ["--app=%s" % url, "--window-size=%d,%d" % size,
            "--disable-features=Translate", "--no-first-run"]
    if edge is None:
        if os.name == "nt":
            subprocess.Popen(["cmd", "/c", "start", "", url], close_fds=True)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", url])
        return None
    return subprocess.Popen([edge] + args, close_fds=True)


def yushang_main(argv=None):
    port = DEFAULT_PORT
    workspace, project, db = "", "", ""
    no_window = False
    args = list(argv or [])
    index = 0
    while index < len(args):
        item = args[index]
        if item == "--port" and index + 1 < len(args):
            port = int(args[index + 1]); index += 2
        elif item in ("--workspace", "-w") and index + 1 < len(args):
            workspace = args[index + 1]; index += 2
        elif item in ("--project", "-p") and index + 1 < len(args):
            project = args[index + 1]; index += 2
        elif item == "--db" and index + 1 < len(args):
            db = args[index + 1]; index += 2
        elif item == "--no-window":
            no_window = True; index += 1
        elif item in ("-h", "--help"):
            print(__doc__)
            return 0
        else:
            if workspace == "":
                workspace = item
            index += 1

    try:
        httpd, url = yushang_serve(port, workspace, project, db)
    except OSError as failure:
        print("端口 %d 起不来（%s），换个端口：ari app --port 8778" % (port, failure))
        return 1
    print("面板服务：%s  （Ctrl+C 结束）" % url, flush=True)
    if no_window:
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        return 0
    process = yushang_open_window(url)
    # 窗口进程死掉不代表页面关了：Edge 已有实例时 --app 会立刻返回。
    # 所以用页面心跳判断：超过 120 秒没有任何请求，才认为窗口关了。
    idle_limit = 120.0
    state = httpd.yushang_state
    state["last_seen"] = time.time()
    try:
        while True:
            time.sleep(2.0)
            if process is not None and process.poll() not in (None, 0):
                break
            if time.time() - float(state.get("last_seen") or time.time()) > idle_limit:
                break
    except KeyboardInterrupt:
        pass
    finally:
        try:
            httpd.shutdown()
        except Exception:
            pass
    return 0
