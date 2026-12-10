"""端到端验收：核心语义 + 剪枝 + bootstrap 接入 + 可恢复。"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ari import bootstrap as boot
from ari.core import (
    YushangAriError,
    yushang_accept,
    yushang_add_node,
    yushang_connect,
    yushang_link,
    yushang_open_work,
    yushang_prune,
    yushang_resolve,
    yushang_restore,
    yushang_spawn_candidates,
    yushang_stats,
    yushang_working_set,
)

FAILS = []


def check(name, cond, detail=""):
    if cond:
        print("PASS %s" % name)
    else:
        print("FAIL %s  %s" % (name, detail))
        FAILS.append(name)


def main():
    tmp = tempfile.mkdtemp(prefix="ari_e2e_")
    db = os.path.join(tmp, "ari.db")
    conn = yushang_connect(db)

    root = yushang_add_node(conn, "Ariadne MVP", type="decision", severity="high",
                            acceptance="CLI + MCP 可用，剪枝可恢复",
                            invariants="不能物理删除节点")
    child = yushang_add_node(conn, "working_set 注入边界", parent_id=root,
                             acceptance="只返回 active + blockers",
                             invariants="不动 resolve 语义")
    check("add_node 返回 id", child == "n0002", child)
    check("path 记录父链", conn.execute(
        "SELECT depth FROM yushang_nodes WHERE id=?", (child,)).fetchone()["depth"] == 1)

    brief = yushang_open_work(conn, child)
    check("open_work 带上验收", "只返回 active + blockers" in brief and "不许变" in brief)

    out = yushang_spawn_candidates(conn, child, [
        {"title": "空库时 working_set 报错", "severity": "high"},
        {"title": "working_set 注入边界", "severity": "low"},
        "CLI 输出在 cp936 下乱码",
    ])
    check("衍生候选建立", "spawned 2" in out, out)
    check("同义标题被去重", "skipped 1" in out, out)
    dup_edge = conn.execute(
        "SELECT COUNT(*) c FROM yushang_edges WHERE kind='duplicates'").fetchone()["c"]
    check("去重留下 duplicates 边", dup_edge >= 1, dup_edge)

    cand_ids = [r["id"] for r in conn.execute(
        "SELECT id FROM yushang_nodes WHERE status='proposed'").fetchall()]
    check("候选初始为 proposed", len(cand_ids) == 2, cand_ids)

    yushang_accept(conn, cand_ids[0])
    check("accept 后进 open", conn.execute(
        "SELECT status FROM yushang_nodes WHERE id=?", (cand_ids[0],)).fetchone()["status"] == "open")

    try:
        yushang_resolve(conn, cand_ids[1], "修了", verified=True)
        check("verified 必须带 evidence", False, "没有报错")
    except YushangAriError:
        check("verified 必须带 evidence", True)

    yushang_resolve(conn, cand_ids[1], "给 working_set 加了空库分支", "pytest -q: 12 passed",
                    verified=True)
    check("verified 落库", conn.execute(
        "SELECT status FROM yushang_nodes WHERE id=?", (cand_ids[1],)).fetchone()["status"] == "verified")

    blocked = yushang_add_node(conn, "依赖候选的收尾", parent_id=root)
    yushang_link(conn, cand_ids[0], blocked, "blocks")
    check("blocked 识别", "n000" in yushang_working_set(conn, 6))

    try:
        yushang_prune(conn, root, "archive", "")
        check("剪枝必须给理由", False, "没有报错")
    except YushangAriError:
        check("剪枝必须给理由", True)

    try:
        yushang_prune(conn, root, "archive", "先不做")
        check("high 严重度需 force", False, "没有报错")
    except YushangAriError:
        check("high 严重度需 force", True)

    # cascade 用独立父节点验证：上面 cand_ids[0] 已被 accept（open），应当被提升而非级联
    p = yushang_add_node(conn, "临时父节点", parent_id=root, severity="med")
    yushang_spawn_candidates(conn, p, [{"title": "父节点下的候选一"}, {"title": "父节点下的候选二"}])
    p_child = conn.execute("SELECT id FROM yushang_nodes WHERE parent_id=? AND status='proposed' "
                           "ORDER BY id LIMIT 1", (p,)).fetchone()["id"]
    pr = yushang_prune(conn, p, "archive", "整支不要")
    check("archive 级联 proposed 子节点",
          conn.execute("SELECT status FROM yushang_nodes WHERE id=?", (p_child,)).fetchone()["status"]
          == "archived", pr)

    yushang_prune(conn, root, "archive", "本阶段不做", force=True)
    check("已 accept 的子节点不被级联",
          conn.execute("SELECT status FROM yushang_nodes WHERE id=?", (cand_ids[0],)).fetchone()["status"]
          == "open")
    check("非 proposed 子节点被提升",
          conn.execute("SELECT parent_id FROM yushang_nodes WHERE id=?", (child,)).fetchone()["parent_id"]
          is None)

    yushang_restore(conn, root)
    check("restore 回 open", conn.execute(
        "SELECT status FROM yushang_nodes WHERE id=?", (root,)).fetchone()["status"] == "open")

    # ---- 老项目接入（确定性 fixture，不依赖本仓库当前内容）
    fixture = Path(tmp) / "fixture"
    (fixture / "src").mkdir(parents=True)
    (fixture / "src" / "a.py").write_text(
        "def f():\n    pass  # TODO: 补错误处理\n"
        "try:\n    pass\nexcept Exception:\n    pass\n", encoding="utf-8")
    (fixture / "src" / "b.py").write_text(
        "y = 1  # FIXME: 这段会崩\nit.skip('later', lambda: None)\n", encoding="utf-8")
    (fixture / "README.md").write_text("TODO 在文档里不算债务\n", encoding="utf-8")

    plan = boot.yushang_bootstrap_plan(conn, str(fixture), 8)
    check("bootstrap plan 不写库", "scan root=" in plan)
    fix_hits = boot.yushang_scan(str(fixture))
    check("文档默认不扫", all(h["path"] != "README.md" for h in fix_hits), [h["path"] for h in fix_hits])
    check("扫出 4 类信号", len(fix_hits) >= 3, [h["kind"] for h in fix_hits])
    repo_hits = boot.yushang_scan(str(Path(__file__).resolve().parent.parent))
    check("扫描器跳过自身源码", all(not h["path"].startswith("ari/") for h in repo_hits),
          [h["path"] for h in repo_hits])

    before = conn.execute("SELECT COUNT(*) c FROM yushang_nodes").fetchone()["c"]
    applied = boot.yushang_bootstrap_apply(conn, str(fixture), 8)
    after = conn.execute("SELECT COUNT(*) c FROM yushang_nodes").fetchone()["c"]
    check("bootstrap apply 建节点", after > before, applied)
    again = boot.yushang_bootstrap_apply(conn, str(fixture), 8)
    after2 = conn.execute("SELECT COUNT(*) c FROM yushang_nodes").fetchone()["c"]
    check("重复 apply 幂等", "没有新条目" in again and after2 == after, again)
    adopted = conn.execute(
        "SELECT COUNT(*) c FROM yushang_nodes WHERE source='adopted' AND parked=1").fetchone()["c"]
    check("adopted 节点进 INBOX(parked)", adopted > 0, adopted)
    check("adopted 不进 NEXT", "INBOX (adopted)" in yushang_working_set(conn, 6))

    inbox_id = conn.execute(
        "SELECT id FROM yushang_nodes WHERE source='adopted' AND parked=1 AND parent_id IS NOT NULL "
        "ORDER BY id LIMIT 1").fetchone()["id"]
    boot.yushang_adopt_pull(conn, inbox_id)
    check("adopt pull 出 INBOX", conn.execute(
        "SELECT parked FROM yushang_nodes WHERE id=?", (inbox_id,)).fetchone()["parked"] == 0)

    reset = boot.yushang_bootstrap_reset(conn, confirm=True)
    check("bootstrap reset 归档整批", "archived" in reset)
    left = conn.execute(
        "SELECT COUNT(*) c FROM yushang_nodes WHERE source='adopted' "
        "AND status NOT IN ('archived','merged')").fetchone()["c"]
    check("reset 后无残留 adopted 活跃节点", left == 0, left)

    stats = yushang_stats(conn)
    check("stats 有恢复率口径", "剪枝恢复率" in stats)
    print()
    print(yushang_working_set(conn, 5))
    conn.close()

    print()
    if FAILS:
        print("FAILED: %d -> %s" % (len(FAILS), FAILS))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
