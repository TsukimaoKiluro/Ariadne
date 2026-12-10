"""多活跃（并发协作）语义：claim 可并存，open_work 仍排他，release 只放自己。

    python tests/test_multi_active.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ari import core  # noqa: E402

FAILED: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> None:
    if condition:
        print("PASS  %s" % label)
        return
    FAILED.append(label)
    print("FAIL  %s  %s" % (label, detail))


def actives(conn) -> list[str]:
    return [r["id"] for r in conn.execute(
        "SELECT id FROM yushang_nodes WHERE status='active' ORDER BY id").fetchall()]


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        conn = core.yushang_connect(str(Path(tmp) / "ledger.db"))
        root = core.yushang_add_node(conn, title="并发根", created_by="human")
        a = core.yushang_add_node(conn, title="子代理 A 的枝", parent_id=root, created_by="human")
        b = core.yushang_add_node(conn, title="子代理 B 的枝", parent_id=root, created_by="human")
        c = core.yushang_add_node(conn, title="子代理 C 的枝", parent_id=root, created_by="human")

        out = core.yushang_claim(conn, a, actor="ai")
        check("claim 返回 active 计数", "(active=1)" in out, out)
        check("第一个 claim 后只有它 active", actives(conn) == [a], str(actives(conn)))

        core.yushang_claim(conn, b, actor="ai")
        check("第二个 claim 并存", actives(conn) == [a, b], str(actives(conn)))

        out = core.yushang_claim(conn, c, actor="ai")
        check("第三个 claim 也并存", actives(conn) == [a, b, c], str(actives(conn)))
        check("claim 输出列出同时 active", a in out and b in out and c in out, out)

        ws = core.yushang_working_set(conn)
        check("工作集打印所有 ACTIVE", all(node in ws for node in (a, b, c)), ws.splitlines()[:6])

        # open_work 仍然排他
        core.yushang_open_work(conn, a, actor="human")
        check("open_work 把其它 active 降回 open", actives(conn) == [a], str(actives(conn)))

        # 重新 claim 后 release 只放自己
        core.yushang_claim(conn, b, actor="ai")
        core.yushang_claim(conn, c, actor="ai")
        out = core.yushang_release(conn, b, actor="ai")
        check("release 只放自己", actives(conn) == [a, c], str(actives(conn)))
        check("release 报告剩余 active", "(active=2)" in out, out)

        # release 非 active 报错
        try:
            core.yushang_release(conn, b, actor="ai")
            check("release 非 active 报错", False, "没有报错")
        except core.YushangAriError as exc:
            check("release 非 active 报错", "not active" in str(exc), str(exc))

        # 归档的枝不能 claim
        core.yushang_prune(conn, c, "archive", "测完就归档", actor="human")
        try:
            core.yushang_claim(conn, c, actor="ai")
            check("归档枝 claim 报错", False, "没有报错")
        except core.YushangAriError as exc:
            check("归档枝 claim 报错", "archived" in str(exc), str(exc))

        # 事件流里能看出是谁动的
        events = conn.execute(
            "SELECT action, actor FROM yushang_events WHERE action IN ('claim','release') ORDER BY seq").fetchall()
        check("claim/release 进事件流", len(events) >= 5, str(len(events)))
        check("事件带 actor", all(e["actor"] in ("ai", "human") for e in events))

        conn.close()

    print()
    if FAILED:
        print("FAILED: " + ", ".join(FAILED))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
