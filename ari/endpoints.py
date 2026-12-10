"""运行时端点登记：端口不写死，谁起来了就把真实端口写进一个固定文件。

写：<home>/.ariadne/endpoints.json（每个服务一个 key，带 pid 与时间戳）
读：其它进程（客户端、面板、脚本）从这份文件取真实地址，不靠猜默认端口。

形状：
    {"mcp-http": {"host": "127.0.0.1", "port": 51234, "url": "...", "pid": 123, "at": "..."},
     "web":      {...}}
"""

import json
import os
import time


def yushang_endpoints_path():
    home = os.path.expanduser("~/.ariadne")
    return os.path.join(home, "endpoints.json")


def yushang_publish(name, payload):
    """登记一个端点；读-改-写，坏文件直接重建，不吞掉别人的条目。"""
    path = yushang_endpoints_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    except OSError:
        return None
    current = {}
    try:
        with open(path, encoding="utf-8") as handle:
            loaded = json.load(handle)
            if isinstance(loaded, dict):
                current = loaded
    except (OSError, ValueError):
        current = {}
    entry = dict(payload or {})
    entry.setdefault("pid", os.getpid())
    entry.setdefault("at", time.strftime("%Y-%m-%d %H:%M:%S"))
    entry = {key: (str(value) if not isinstance(value, (int, float, bool, str, type(None))) else value)
             for key, value in entry.items()}
    current[name] = entry
    try:
        temp = path + ".tmp"
        with open(temp, "w", encoding="utf-8") as handle:
            json.dump(current, handle, ensure_ascii=False, indent=2, default=str)
        os.replace(temp, path)
    except Exception:
        return None
    return path


def yushang_read(name=None):
    try:
        with open(yushang_endpoints_path(), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {} if name is None else None
    if name is None:
        return data if isinstance(data, dict) else {}
    return data.get(name) if isinstance(data, dict) else None
