#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""本机常驻：把 HTTP MCP 端点在本机拉起来、停下去、开机自启、顺手给桌面客户端写配置。

设计取舍：
  - 只监听 127.0.0.1，不碰防火墙、不开公网端口。要跨机器自己套隧道，不在这里做。
  - 后台进程用 pythonw（Windows 没控制台窗口）或 python -c 的 detached 方式，
    stdout/stderr 全进 ~/.ariadne/service.log，出问题看日志就行。
  - pid/port 写在 ~/.ariadne/service.json，status/stop 只认这个文件，
    不去猜端口上跑的是谁。
"""

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

YUSHANG_HOME = Path(os.environ.get("ARIADNE_HOME") or (Path.home() / ".ariadne"))
YUSHANG_STATE = YUSHANG_HOME / "service.json"
YUSHANG_LOG = YUSHANG_HOME / "service.log"
YUSHANG_MCP_JSON = YUSHANG_HOME / "mcp.json"
YUSHANG_DEFAULT_PORT = 8770


def yushang_ensure_home() -> Path:
    YUSHANG_HOME.mkdir(parents=True, exist_ok=True)
    return YUSHANG_HOME


def yushang_read_state() -> dict:
    try:
        return json.loads(YUSHANG_STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def yushang_write_state(payload: dict) -> None:
    yushang_ensure_home()
    YUSHANG_STATE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def yushang_port_alive(port: int, timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/health" % port, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def yushang_pid_alive(pid: int) -> bool:
    if not pid:
        return False
    try:
        if os.name == "nt":
            output = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
                                    capture_output=True, text=True, timeout=10).stdout
            return str(pid) in output
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def yushang_start(port: int = YUSHANG_DEFAULT_PORT, workspace: str = "") -> dict:
    """起一个后台端点。已经在跑就直接返回现状，不重复起。"""
    state = yushang_read_state()
    if state.get("pid") and yushang_pid_alive(int(state["pid"])) and yushang_port_alive(int(state.get("port") or port)):
        return {"ok": True, "already": True, **state}

    yushang_ensure_home()
    executable = sys.executable
    if os.name == "nt":
        pythonw = Path(executable).with_name("pythonw.exe")
        if pythonw.exists():
            executable = str(pythonw)
    command = [executable, "-m", "ari.mcp_http", "--port", str(port)]
    if workspace:
        command += ["--workspace", workspace]

    log_handle = open(YUSHANG_LOG, "a", encoding="utf-8", buffering=1)
    kwargs = {
        "cwd": os.environ.get("ARIADNE_CWD") or os.getcwd(),
        "stdout": log_handle,
        "stderr": log_handle,
        "stdin": subprocess.DEVNULL,
    }
    if os.name == "nt":
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    process = subprocess.Popen(command, **kwargs)

    payload = {
        "pid": process.pid,
        "port": port,
        "workspace": workspace or kwargs["cwd"],
        "url": "http://127.0.0.1:%d/mcp" % port,
        "log": str(YUSHANG_LOG),
        "startedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    deadline = time.time() + 12
    while time.time() < deadline:
        if yushang_port_alive(port):
            yushang_write_state(payload)
            return {"ok": True, "already": False, **payload}
        if process.poll() is not None:
            break
        time.sleep(0.25)
    yushang_write_state({**payload, "pid": 0, "failed": True})
    return {"ok": False, "error": "端点没起来，看日志：%s" % YUSHANG_LOG, **payload}


def yushang_stop() -> dict:
    state = yushang_read_state()
    pid = int(state.get("pid") or 0)
    killed = False
    if pid and yushang_pid_alive(pid):
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                           capture_output=True, text=True, timeout=15)
        else:
            os.kill(pid, 15)
        killed = True
    port = int(state.get("port") or 0)
    if port and yushang_port_alive(port):
        return {"ok": False, "error": "端口 %d 还在应答，可能有别的实例占着" % port, "killed": killed}
    yushang_write_state({"pid": 0, "stoppedAt": time.strftime("%Y-%m-%dT%H:%M:%S")})
    return {"ok": True, "killed": killed}


def yushang_status() -> dict:
    state = yushang_read_state()
    pid = int(state.get("pid") or 0)
    port = int(state.get("port") or YUSHANG_DEFAULT_PORT)
    return {
        "running": bool(pid and yushang_pid_alive(pid) and yushang_port_alive(port)),
        "pid": pid,
        "port": port,
        "url": "http://127.0.0.1:%d/mcp" % port,
        "workspace": state.get("workspace", ""),
        "log": str(YUSHANG_LOG),
        "state": str(YUSHANG_STATE),
        "autostart": yushang_autostart_enabled(),
    }


# ---------------- 开机自启（HKCU\...\Run，不需要管理员） ----------------

YUSHANG_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
YUSHANG_RUN_NAME = "AriadneMcp"


def yushang_autostart_enabled() -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, YUSHANG_RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, YUSHANG_RUN_NAME)
            return bool(value)
    except Exception:
        return False


def yushang_autostart(on: bool, port: int = YUSHANG_DEFAULT_PORT) -> dict:
    if os.name != "nt":
        return {"ok": False, "error": "开机自启只在 Windows 上实现；其他平台用手动 systemd/user 服务"}
    import winreg
    executable = sys.executable
    pythonw = Path(executable).with_name("pythonw.exe")
    if pythonw.exists():
        executable = str(pythonw)
    command = '"%s" -m ari.mcp_http --port %d' % (executable, port)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, YUSHANG_RUN_KEY, 0,
                            winreg.KEY_SET_VALUE) as key:
            if on:
                winreg.SetValueEx(key, YUSHANG_RUN_NAME, 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, YUSHANG_RUN_NAME)
                except FileNotFoundError:
                    pass
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "autostart": on, "command": command if on else ""}


# ---------------- 给本机客户端写配置 ----------------

def yushang_client_configs(port: int = YUSHANG_DEFAULT_PORT, workspace: str = "") -> dict:
    """写出本机 MCP 配置：通用一份，能识别的桌面客户端顺手合并进去。

    合并原则：只加/换 "ariadne" 这一个键，别的键原样保留；改之前先备份。
    """
    yushang_ensure_home()
    cwd = workspace or os.getcwd()
    entry = {"command": sys.executable, "args": ["-m", "ari.mcp_server"], "cwd": cwd}
    remote = {"url": "http://127.0.0.1:%d/mcp" % port}
    payload = {
        "mcpServers": {"ariadne": entry},
        "ariadneHttp": remote,
        "note": "stdio 给 Claude Code/Desktop；HTTP 给能填 URL 的客户端，先 ari serve start",
    }
    YUSHANG_MCP_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    written = []
    appdata = os.environ.get("APPDATA")
    candidates = []
    if appdata:
        candidates.append(Path(appdata) / "Claude" / "claude_desktop_config.json")
    candidates.append(Path.home() / ".claude" / "claude_desktop_config.json")

    for path in candidates:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            existing = {}
            if path.exists():
                backup = path.with_suffix(path.suffix + ".ariadne.bak")
                if not backup.exists():
                    backup.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
                try:
                    existing = json.loads(path.read_text(encoding="utf-8")) or {}
                except Exception:
                    existing = {}
            servers = existing.get("mcpServers")
            if not isinstance(servers, dict):
                servers = {}
            servers["ariadne"] = entry
            existing["mcpServers"] = servers
            path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
            written.append(str(path))
        except Exception:
            continue
    return {"ok": True, "generic": str(YUSHANG_MCP_JSON), "clients": written, "entry": entry,
            "http": remote["url"]}


def yushang_format_status(info: dict) -> str:
    if info["running"]:
        head = "运行中  pid %d  %s" % (info["pid"], info["url"])
    else:
        head = "未运行  端口 %d（ari serve start 起来）" % info["port"]
    lines = [head, "workspace: %s" % (info["workspace"] or "-"),
             "自启:      %s" % ("开" if info["autostart"] else "关"),
             "状态文件:  %s" % info["state"],
             "日志:      %s" % info["log"]]
    return "\n".join(lines)
