"""git 三态冒烟：committed / modified / untracked。

在临时仓库里跑，不碰真实工作区：
  1. 账本进仓库并提交 → 所有节点 committed，ledgerDirty=False
  2. 改一个节点（open_work）不提交 → 该节点 modified，其余仍 committed，ledgerDirty=True
  3. 再提交一次 → 全部回到 committed
  4. 新增节点不提交 → 新节点 untracked
  5. 账本没被 git 跟踪时 → 全部 untracked，committed=0

    python tests/git_smoke.py
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = PLUGIN_DIR.parent
BRIDGE = PLUGIN_DIR / "bridge" / "ariadne_bridge.py"
SOURCE_DB = PROJECT_DIR / ".ariadne" / "ledger.db"

FAILED: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> None:
    if condition:
        print("PASS  %s" % label)
        return
    FAILED.append(label)
    print("FAIL  %s  %s" % (label, detail))


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, check=False)


def bridge(workspace: Path, requests: list[dict]) -> list[dict]:
    payload = "\n".join(json.dumps(item, ensure_ascii=False) for item in requests) + "\n"
    done = subprocess.run(
        [sys.executable, str(BRIDGE), "--ari-source", str(PROJECT_DIR), "--workspace", str(workspace)],
        input=payload.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        cwd=str(workspace), timeout=120,
    )
    if done.returncode != 0 and not done.stdout:
        print(done.stderr.decode("utf-8", "replace"))
    return [json.loads(line) for line in done.stdout.decode("utf-8", "replace").splitlines() if line.strip()]


def snapshot(workspace: Path) -> dict:
    replies = bridge(workspace, [{"id": 1, "op": "snapshot", "args": {}}])
    return replies[0]["value"]


def git_states(snap: dict) -> dict:
    return {node["id"]: node.get("git", "") for node in snap["nodes"]}


def main() -> int:
    if not SOURCE_DB.exists():
        print("no ledger at %s" % SOURCE_DB)
        return 2

    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp) / "repo"
        repo.mkdir()
        git(repo, "init", "-b", "main")
        git(repo, "config", "user.email", "smoke@example.com")
        git(repo, "config", "user.name", "smoke")
        ledger = repo / ".ariadne" / "ledger.db"
        ledger.parent.mkdir()
        shutil.copyfile(SOURCE_DB, ledger)
        git(repo, "add", "-A")
        git(repo, "commit", "-m", "ledger baseline")

        snap = snapshot(repo)
        states = git_states(snap)
        info = snap["git"]
        check("repo detected", info["repo"] is True)
        check("branch and head reported", info["branch"] == "main" and info["head"] != "", f"{info['branch']} {info['head']}")
        check("ledger tracked and clean", info["ledgerTracked"] is True and info["ledgerDirty"] is False)
        check("every node committed", set(states.values()) == {"committed"}, str(sorted(set(states.values()))))

        # 改一个节点但不提交
        bridge(repo, [{"id": 1, "op": "act", "args": {"action": "prune", "id": "n0001", "pruneAction": "defer", "reason": "smoke"}}])
        snap = snapshot(repo)
        states = git_states(snap)
        check("touched node is modified", states.get("n0001") == "modified", states.get("n0001"))
        check("others stay committed", states.get("n0002") == "committed", states.get("n0002"))
        check("ledger shows dirty", snap["git"]["ledgerDirty"] is True)
        check("pending count is one", snap["git"]["pendingCount"] == 1, str(snap["git"]["pendingCount"]))

        # 提交后回到 committed
        git(repo, "add", "-A")
        git(repo, "commit", "-m", "work n0001")
        snap = snapshot(repo)
        states = git_states(snap)
        check("commit clears modified", states.get("n0001") == "committed", states.get("n0001"))

        # 新节点不提交 → untracked
        bridge(repo, [{"id": 1, "op": "act", "args": {"action": "add_node", "title": "新的未提交节点"}}])
        snap = snapshot(repo)
        states = git_states(snap)
        fresh = [node["id"] for node in snap["nodes"] if node["title"] == "新的未提交节点"]
        check("new node found", len(fresh) == 1, str(fresh))
        check("new node is untracked", fresh and states.get(fresh[0]) == "untracked", str(fresh))
        check("older nodes stay committed", states.get("n0001") == "committed")

        # 账本不进 git → 全部 untracked
        bare = Path(tmp) / "bare"
        bare.mkdir()
        git(bare, "init", "-b", "main")
        (bare / ".ariadne").mkdir()
        shutil.copyfile(SOURCE_DB, bare / ".ariadne" / "ledger.db")
        snap = snapshot(bare)
        check("untracked ledger reports no commits", snap["git"]["committedCount"] == 0)
        check("untracked ledger marks nodes untracked",
              set(git_states(snap).values()) == {"untracked"}, str(sorted(set(git_states(snap).values()))))

        # upstream / ahead：本地领先远端一个提交
        remote = Path(tmp) / "remote.git"
        subprocess.run(["git", "init", "--bare", "-b", "main", str(remote)],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        git(repo, "remote", "add", "origin", str(remote))
        git(repo, "push", "-u", "origin", "main")
        (repo / "note.txt").write_text("local only", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-m", "local ahead")
        snap = snapshot(repo)
        check("upstream reported", snap["git"].get("upstream") == "origin/main", str(snap["git"].get("upstream")))
        check("ahead counts local commits", snap["git"].get("ahead") == 1, str(snap["git"].get("ahead")))
        check("behind stays zero", snap["git"].get("behind") == 0, str(snap["git"].get("behind")))

        # 冲突：两条分支都改账本，合并时必然冲突（二进制不会被自动合并）
        git(repo, "checkout", "-b", "other")
        bridge(repo, [{"id": 1, "op": "act", "args": {"action": "add_node", "title": "分支上的节点"}}])
        git(repo, "add", "-A")
        git(repo, "commit", "-m", "other side")
        git(repo, "checkout", "main")
        bridge(repo, [{"id": 1, "op": "act", "args": {"action": "add_node", "title": "主干上的节点"}}])
        git(repo, "add", "-A")
        git(repo, "commit", "-m", "main side")
        merge = git(repo, "merge", "other", "-m", "merge other")
        snap = snapshot(repo)
        check("merge really conflicted", merge.returncode != 0, merge.stdout.decode("utf-8", "replace")[-160:])
        check("conflict flag raised", snap["git"].get("conflict") is True, str(snap["git"].get("conflict")))

    print()
    if FAILED:
        print("FAILED: " + ", ".join(FAILED))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
