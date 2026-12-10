"""MCP 协议冒烟：真起进程、真收发 JSON-RPC。"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BASE = str(Path(__file__).resolve().parent.parent)


def main():
    tmp = tempfile.mkdtemp(prefix="ari_mcp_")
    env = dict(os.environ)
    env["YUSHANG_ARI_DB"] = os.path.join(tmp, "ari.db")
    env["PYTHONPATH"] = BASE
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                    "clientInfo": {"name": "test", "version": "0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "ari_add_node",
                    "arguments": {"title": "冒烟节点", "acceptance": "能建出来",
                                  "severity": "high"}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
         "params": {"name": "ari_working_set", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
         "params": {"name": "ari_spawn_candidates",
                    "arguments": {"parent_id": "n0001",
                                  "candidates": ["衍生一", "衍生二"]}}},
        {"jsonrpc": "2.0", "id": 6, "method": "tools/call",
         "params": {"name": "ari_resolve_node",
                    "arguments": {"node_id": "n0002", "resolution": "x", "verified": True}}},
        {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
         "params": {"name": "nope_tool", "arguments": {}}},
    ]
    payload = "\n".join(json.dumps(m, ensure_ascii=False) for m in msgs) + "\n"
    proc = subprocess.run([sys.executable, "-m", "ari.mcp_server"], input=payload,
                          capture_output=True, text=True, encoding="utf-8", env=env, cwd=BASE,
                          timeout=60)
    if proc.returncode != 0:
        print("server stderr:\n" + proc.stderr)
        print("FAIL server exit=%s" % proc.returncode)
        return 1
    lines = [l for l in proc.stdout.splitlines() if l.strip()]
    replies = [json.loads(l) for l in lines]
    by_id = {r.get("id"): r for r in replies if r.get("id") is not None}

    fails = []

    def check(name, cond, detail=""):
        if cond:
            print("PASS %s" % name)
        else:
            print("FAIL %s  %s" % (name, detail))
            fails.append(name)

    check("initialize 回 serverInfo",
          by_id.get(1, {}).get("result", {}).get("serverInfo", {}).get("name") == "ariadne",
          by_id.get(1))
    tools = by_id.get(2, {}).get("result", {}).get("tools", [])
    check("tools/list 21 个工具", len(tools) == 21, len(tools))
    names = {t.get("name") for t in tools}
    check("并发与溯源工具在位", {"ari_claim", "ari_release", "ari_who", "ari_link_file", "ari_check_files", "ari_lease", "ari_leases", "ari_lease_release"} <= names, sorted(names))
    check("每个工具都能带 workspace", all(
        "workspace" in (t.get("inputSchema") or {}).get("properties", {}) for t in tools))
    check("add_node 成功", not by_id.get(3, {}).get("result", {}).get("isError", True),
          by_id.get(3))
    ws = by_id.get(4, {}).get("result", {}).get("content", [{}])[0].get("text", "")
    check("working_set 有内容", "Ariadne working set" in ws, ws[:120])
    check("spawn 建立 2 个候选", "spawned 2" in by_id.get(5, {}).get("result", {})
          .get("content", [{}])[0].get("text", ""), by_id.get(5))
    check("verified 缺 evidence 报错", by_id.get(6, {}).get("result", {}).get("isError") is True,
          by_id.get(6))
    check("未知工具返回错误", "unknown tool" in json.dumps(by_id.get(7, {}), ensure_ascii=False))

    if fails:
        print("FAILED: %s" % fails)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
