"""桥的冒烟测试：不需要 DSH，直接跑 Python 桥。

    python tests/bridge_smoke.py

覆盖：
  1. ping / snapshot / node / activity 的往返，act 的拒绝路径；
  2. 写入链路只在库副本上跑；
  3. 一个工作区一个账本：不给 --db 时由 ari.core 解析到 <workspace>/.ariadne/ledger.db；
  4. UTF-8 往返无损、workspace / ledger 原样回传。
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = PLUGIN_DIR.parent
BRIDGE = PLUGIN_DIR / "bridge" / "ariadne_bridge.py"
SOURCE_DB = PROJECT_DIR / "data" / "ariadne.db"

FAILED: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> None:
    if condition:
        print("PASS  %s" % label)
        return
    FAILED.append(label)
    print("FAIL  %s  %s" % (label, detail))


def copy_db(target: Path) -> Path:
    conn = sqlite3.connect(str(SOURCE_DB))
    try:
        conn.execute("VACUUM INTO ?", (str(target),))
    finally:
        conn.close()
    return target


def run(workspace: Path, requests: list[dict], db: Path | None = None) -> list[dict]:
    payload = "\n".join(json.dumps(item, ensure_ascii=False) for item in requests) + "\n"
    argv = [sys.executable, str(BRIDGE), "--ari-source", str(PROJECT_DIR), "--workspace", str(workspace)]
    if db is not None:
        argv += ["--db", str(db)]
    finished = subprocess.run(
        argv,
        input=payload.encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(workspace),
        timeout=120,
    )
    out = finished.stdout.decode("utf-8", "replace").strip().splitlines()
    if finished.returncode != 0 and not out:
        print(finished.stderr.decode("utf-8", "replace"))
    return [json.loads(line) for line in out if line.strip()]


def main() -> int:
    if not SOURCE_DB.exists():
        print("no ledger at %s — run `python -m ari init` first" % SOURCE_DB)
        return 2

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        db = copy_db(root / "copy.db")
        replies = run(root, [
            {"id": 1, "op": "ping"},
            {"id": 2, "op": "snapshot", "args": {"limit": 6}},
            {"id": 3, "op": "snapshot", "args": {"limit": 2}},
            {"id": 4, "op": "node", "args": {"id": "n0001"}},
            {"id": 5, "op": "activity", "args": {"limit": 3}},
            {"id": 6, "op": "node", "args": {"id": ""}},
            {"id": 7, "op": "act", "args": {"action": "resolve", "id": "n0001", "resolution": "x", "verified": True}},
            {"id": 8, "op": "fetch", "args": {}},
        ], db)
        by_id = {item["id"]: item for item in replies}

        check("8 replies for 8 requests", len(replies) == 8, str(len(replies)))
        check("ping carries a version", bool(by_id[1]["value"]["bridgeVersion"]))
        check("explicit db wins the resolution", by_id[1]["value"]["ledger"]["source"] == "arg:db")
        snapshot = by_id[2]["value"]
        check("snapshot lists nodes", len(snapshot["nodes"]) > 0)
        check("snapshot splits NEXT by limit",
              len(snapshot["next"]) <= 6 and len(by_id[3]["value"]["next"]) <= 2)
        check("snapshot has capability table",
              all(step in snapshot["capabilities"]["pruneActions"] for step in ("archive", "defer", "merge")))
        check("node detail carries history", isinstance(by_id[4]["value"]["history"], list))
        check("empty id is a bad request", by_id[6]["ok"] is False and by_id[6]["error"]["code"] == "bad-request")
        check("verified without evidence is refused",
              by_id[7]["ok"] is False and "evidence" in by_id[7]["error"]["message"])
        check("unknown op is refused", by_id[8]["ok"] is False)

        # 叶规则：open_work/claim 只能落在叶上，n0001 是根（有子节点）会被拒。
        # 先给 n0001 切一片叶，再用这片叶跑写入链路。
        seeded = run(root, [
            {"id": 1, "op": "act", "args": {"action": "add_node", "title": "叶(冒烟)", "parentId": "n0001"}},
        ], db)
        leaf = seeded[0]["value"]["nodeId"]
        replies = run(root, [
            {"id": 1, "op": "act", "args": {"action": "open_work", "id": leaf}},
            {"id": 2, "op": "act", "args": {"action": "prune", "id": leaf, "pruneAction": "defer", "reason": "smoke"}},
            {"id": 3, "op": "act", "args": {"action": "restore", "id": leaf}},
            {"id": 4, "op": "act", "args": {"action": "add_node", "title": "中文标题·分支管理", "acceptance": "UTF-8 往返无损"}},
            {"id": 5, "op": "snapshot", "args": {}},
            {"id": 6, "op": "act", "args": {"action": "claim", "id": leaf}},
            {"id": 7, "op": "act", "args": {"action": "claim", "id": "n0004"}},
            {"id": 8, "op": "act", "args": {"action": "release", "id": leaf}},
        ], db)
        by_id = {item["id"]: item for item in replies}
        check("open_work returns a brief", by_id[1]["ok"] and ("NODE " + leaf) in by_id[1]["value"]["message"])
        check("prune keeps the row", by_id[2]["ok"] and "restore" in by_id[2]["value"]["message"])
        direct = run(root, [{"id": 1, "op": "act", "args": {"action": "claim", "id": "n0001"}}], db)
        check("claim on the root is refused by the leaf rule",
              direct[0]["ok"] is False and "只在叶里工作" in direct[0]["error"]["message"],
              direct[0].get("error", {}).get("message", "")[:60])
        check("restore is available", by_id[3]["ok"] and by_id[3]["value"]["message"].startswith("restored"))
        titles = [node["title"] for node in by_id[5]["value"]["nodes"]]
        check("UTF-8 title survives the bridge", "中文标题·分支管理" in titles, str(titles[-3:]))
        # 叶规则要先切一片叶（+1），加上 UTF-8 用例（+1），所以比基线多 2。
        check("counts grew by exactly two (leaf seed + utf8 node)",
              by_id[5]["value"]["stats"]["total"] == snapshot["stats"]["total"] + 2,
              str(by_id[5]["value"]["stats"]["total"]))
        check("workspace is reported back", by_id[5]["value"]["workspace"] == str(root))
        check("claim passes through", by_id[6]["ok"] and "active=" in by_id[6]["value"]["message"],
              by_id[6].get("value", {}).get("message", ""))
        check("two claims coexist", by_id[7]["ok"] and "(active=2)" in by_id[7]["value"]["message"],
              by_id[7].get("value", {}).get("message", ""))
        check("release leaves one active", by_id[8]["ok"] and "(active=1)" in by_id[8]["value"]["message"],
              by_id[8].get("value", {}).get("message", ""))

        # 一个工作区一个账本：不给 --db 时，引擎在工作区里新建 .ariadne/ledger.db
        workspace = root / "fresh-project"
        workspace.mkdir()
        (workspace / ".git").mkdir()
        replies = run(workspace, [
            {"id": 1, "op": "ping"},
            {"id": 2, "op": "act", "args": {"action": "add_node", "title": "新工作区的第一条"}},
            {"id": 3, "op": "snapshot", "args": {}},
        ])
        by_id = {item["id"]: item for item in replies}
        ledger = by_id[1]["value"]["ledger"]
        check("fresh workspace resolves inside itself",
              Path(ledger["db"]) == workspace / ".ariadne" / "ledger.db", ledger["db"])
        check("resolution source is new-in-workspace",
              "new-in-workspace" in ledger["source"], ledger["source"])
        check("fresh ledger starts at one node", len(by_id[3]["value"]["nodes"]) == 1)
        check("workspace ledgers stay separate",
              by_id[3]["value"]["nodes"][0]["title"] == "新工作区的第一条")

    print()
    if FAILED:
        print("FAILED: " + ", ".join(FAILED))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
