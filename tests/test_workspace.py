"""账本解析：一个工作区一个账本。"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ari.core import (
    YUSHANG_HOME_LEDGER_DIR,
    yushang_connect,
    yushang_ledger_info,
    yushang_resolve_ledger,
)

FAILS = []


def check(name, cond, detail=""):
    if cond:
        print("PASS %s" % name)
    else:
        print("FAIL %s  %s" % (name, detail))
        FAILS.append(name)


def main():
    os.environ.pop("YUSHANG_ARI_DB", None)
    os.environ.pop("YUSHANG_ARI_WORKSPACE", None)
    tmp = Path(tempfile.mkdtemp(prefix="ari_ws_")).resolve()

    # 新工作区：有项目标记时账本建在自己目录下
    proj = tmp / "proj"
    (proj / ".git").mkdir(parents=True)
    info = yushang_resolve_ledger(str(proj))
    check("新工作区账本落在 .ariadne/", info["db"] == proj / ".ariadne" / "ledger.db", info)
    yushang_connect(str(info["db"])).close()

    # 子目录向上复用同一本账
    deep = proj / "src" / "api" / "v2"
    deep.mkdir(parents=True)
    info2 = yushang_resolve_ledger(str(deep))
    check("子目录复用父级账本", info2["db"] == proj / ".ariadne" / "ledger.db", info2)
    check("解析来源标注 walkup", "walkup" in info2["source"], info2["source"])

    # 兄弟工作区各用各的
    proj2 = tmp / "proj2"
    (proj2 / ".git").mkdir(parents=True)
    info3 = yushang_resolve_ledger(str(proj2))
    check("不同工作区不同账本", info3["db"] != info["db"], info3["db"])

    # 老布局兼容：data/ariadne.db
    legacy = tmp / "legacy"
    (legacy / "data").mkdir(parents=True)
    (legacy / "data" / "ariadne.db").write_bytes(b"")
    info4 = yushang_resolve_ledger(str(legacy))
    check("兼容老 data/ariadne.db", info4["db"] == legacy / "data" / "ariadne.db", info4)

    # .ariadne 优先于老布局
    (legacy / ".ariadne").mkdir()
    (legacy / ".ariadne" / "ledger.db").write_bytes(b"")
    info5 = yushang_resolve_ledger(str(legacy))
    check("新布局优先于老布局", info5["db"] == legacy / ".ariadne" / "ledger.db", info5)

    # 不是工作区、向上也找不到账本：退到 home 兜底，且标注出来
    plain = tmp / "plain"
    plain.mkdir()
    info6 = yushang_resolve_ledger(str(plain))
    check("非工作区退到 home 兜底", info6["db"] == YUSHANG_HOME_LEDGER_DIR / "ledger.db", info6)
    check("兜底标注 fallback", "fallback-home" in info6["source"], info6["source"])

    # 显式 db 最高优先级
    os.environ["YUSHANG_ARI_DB"] = str(tmp / "pin.db")
    info7 = yushang_resolve_ledger(str(proj))
    check("YUSHANG_ARI_DB 压倒一切", info7["db"] == tmp / "pin.db", info7)
    os.environ.pop("YUSHANG_ARI_DB", None)

    # ledger_info 带 exists
    info8 = yushang_ledger_info(str(proj))
    check("ledger_info 报告存在性", info8["exists"] is True, info8)

    print()
    if FAILS:
        print("FAILED: %d -> %s" % (len(FAILS), FAILS))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
