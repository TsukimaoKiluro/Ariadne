"""Ariadne 核心领域逻辑：问题树 / 因果边 / 工作集 / 剪枝。

所有对外函数返回可直接展示的纯文本，CLI 与 MCP 共用同一套渲染，
避免两处语义漂移。
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .schema import (
    YUSHANG_DDL,
    YUSHANG_EVENT_MIGRATIONS,
    YUSHANG_MIGRATIONS,
    YUSHANG_SCHEMA_VERSION,
)

YUSHANG_STATUSES = (
    "proposed", "open", "active", "blocked",
    "resolved", "verified", "archived", "merged",
)
YUSHANG_TYPES = ("issue", "sub", "risk", "decision", "task", "verify")
YUSHANG_SEVERITIES = ("low", "med", "high")
YUSHANG_EDGE_KINDS = ("spawns", "blocks", "duplicates", "depends")
YUSHANG_DEAD = ("archived", "merged")
YUSHANG_DONE = ("resolved", "verified", "archived", "merged")

YUSHANG_MAX_DEPTH = 8
YUSHANG_DEFAULT_BUDGET = 5
YUSHANG_HARD_BUDGET = 8


class YushangAriError(Exception):
    """领域错误：CLI / MCP 直接展示 message，不带 traceback。"""


def yushang_now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


YUSHANG_LEDGER_DIR = ".ariadne"
YUSHANG_LEDGER_FILE = "ledger.db"
YUSHANG_PROJECT_MARKERS = (
    ".git", ".hg", ".svn", "package.json", "pyproject.toml", "setup.py",
    "requirements.txt", "Cargo.toml", "go.mod", "pom.xml", "build.gradle",
    "composer.json", "Gemfile", "CMakeLists.txt",
)
YUSHANG_HOME_LEDGER_DIR = Path.home() / ".dsh" / "ariadne"


def yushang_looks_like_workspace(p: Path) -> bool:
    return any((p / m).exists() for m in YUSHANG_PROJECT_MARKERS)


def yushang_candidate_ledgers(d: Path):
    """一个目录下可能存在的账本位置：新位置优先，兼容老的 data/ariadne.db。"""
    return (
        d / YUSHANG_LEDGER_DIR / YUSHANG_LEDGER_FILE,
        d / "data" / "ariadne.db",
    )


def yushang_find_ledger_up(start: Path):
    """从 start 向上找已有账本：子目录天然复用所在工作区的那一份。"""
    cur = Path(start).resolve()
    if cur.is_file():
        cur = cur.parent
    for _ in range(64):
        for cand in yushang_candidate_ledgers(cur):
            if cand.exists():
                return cand
        if cur.parent == cur:
            break
        cur = cur.parent
    return None


def yushang_resolve_ledger(workspace="") -> dict:
    """账本解析：显式 db > 显式 workspace > 环境变量 > 向上找 > 当前目录 > 兜底。

    返回 dict(db, workspace, source)。source 用于把"我到底在跟哪个账本说话"
    显式暴露出来，免得会话里悄悄写进别的工作区。
    """
    env_db = os.environ.get("YUSHANG_ARI_DB")
    if env_db:
        return {"db": Path(env_db), "workspace": Path(env_db).resolve().parent,
                "source": "env:YUSHANG_ARI_DB"}

    raw_ws = workspace or os.environ.get("YUSHANG_ARI_WORKSPACE") or os.getcwd()
    ws = Path(raw_ws).resolve()
    if ws.is_file():
        ws = ws.parent
    source = "arg:workspace" if workspace else (
        "env:YUSHANG_ARI_WORKSPACE" if os.environ.get("YUSHANG_ARI_WORKSPACE") else "cwd")

    found = yushang_find_ledger_up(ws)
    if found:
        return {"db": found, "workspace": ws, "source": source + "+walkup"}

    if yushang_looks_like_workspace(ws):
        return {"db": ws / YUSHANG_LEDGER_DIR / YUSHANG_LEDGER_FILE,
                "workspace": ws, "source": source + "+new-in-workspace"}

    fallback = YUSHANG_HOME_LEDGER_DIR / YUSHANG_LEDGER_FILE
    return {"db": fallback, "workspace": ws, "source": source + "+fallback-home"}


def yushang_ledger_info(workspace="") -> dict:
    info = yushang_resolve_ledger(workspace)
    info["exists"] = info["db"].exists()
    return info


def yushang_connect(db_path=None, workspace="") -> sqlite3.Connection:
    path = Path(db_path) if db_path else yushang_resolve_ledger(workspace)["db"]
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=20, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    yushang_init(conn)
    return conn


def yushang_init(conn: sqlite3.Connection) -> None:
    conn.executescript(YUSHANG_DDL)
    yushang_migrate(conn)
    conn.execute(
        "INSERT INTO yushang_meta(k, v) VALUES('schema_version', ?) "
        "ON CONFLICT(k) DO UPDATE SET v=excluded.v",
        (YUSHANG_SCHEMA_VERSION,),
    )
    row = conn.execute("SELECT v FROM yushang_meta WHERE k='seq_nodes'").fetchone()
    if not row:
        conn.execute("INSERT INTO yushang_meta(k, v) VALUES('seq_nodes', '0')")


def yushang_migrate(conn: sqlite3.Connection) -> None:
    """老库补齐新列：只做加法，不删不改既有数据。"""
    have = {r["name"] for r in conn.execute("PRAGMA table_info(yushang_nodes)")}
    for col, ddl in YUSHANG_MIGRATIONS.items():
        if col not in have:
            conn.execute(ddl)
    have_events = {r["name"] for r in conn.execute("PRAGMA table_info(yushang_events)")}
    for col, ddl in YUSHANG_EVENT_MIGRATIONS.items():
        if col not in have_events:
            conn.execute(ddl)
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_yushang_nodes_fp "
        "ON yushang_nodes(fingerprint) WHERE fingerprint <> ''")


@contextmanager
def yushang_tx(conn: sqlite3.Connection):
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def yushang_event(conn, node_id, action, payload=None, actor="human", model=""):
    """写一条事件。model 记录"是谁产出的"，缺省取进程内的 YUSHANG_ARI_MODEL。"""
    stamp = (model or os.environ.get("YUSHANG_ARI_MODEL", "") or "").strip()
    conn.execute(
        "INSERT INTO yushang_events(ts, node_id, action, actor, model, payload) "
        "VALUES(?,?,?,?,?,?)",
        (yushang_now(), node_id, action, actor, stamp,
         json.dumps(payload or {}, ensure_ascii=False)),
    )


def yushang_who(conn, node_id: str = "", limit: int = 20) -> str:
    """溯源：谁（人/哪个模型）在什么时候动了哪条枝、做了什么。默认不面板显示，只按需查。"""
    where = "WHERE node_id=?" if node_id else ""
    args = (node_id,) if node_id else ()
    rows = conn.execute(
        "SELECT seq, ts, node_id, action, actor, model, payload FROM yushang_events "
        + where + " ORDER BY seq DESC LIMIT ?", args + (max(1, int(limit)),)).fetchall()
    if not rows:
        return "no events" + (" for %s" % node_id if node_id else "")
    titles = {}
    if node_id == "":
        for r in conn.execute("SELECT id, title FROM yushang_nodes").fetchall():
            titles[r["id"]] = r["title"]
    lines = ["== who ==" + ("  node=%s" % node_id if node_id else "")]
    for r in rows:
        try:
            payload = json.loads(r["payload"] or "{}")
        except ValueError:
            payload = {}
        note = payload.get("resolution") or payload.get("reason") or payload.get("title") or ""
        if not note and payload.get("status"):
            note = "status=" + str(payload["status"])
        if not note:
            note = ""
        title = titles.get(r["node_id"], "")
        who = (r["model"] or "").strip() or ("-" if r["actor"] == "ai" else "human")
        lines.append("%s  %-8s  %-24s  %s %s%s" % (
            r["ts"], who, r["action"], r["node_id"] or "-",
            (title or "")[:30], ("  " + str(note)[:60]) if note else ""))
    return "\n".join(lines)


YUSHANG_ID_BLOCK = 9999      # 每个字母块装 9999 个：A0001..A9999，再进 B
YUSHANG_ID_DIGITS = 4


def yushang_id_letters(block: int) -> str:
    """块号转字母：0→A，25→Z，26→AA，27→AB…… 26 进制但不用 0 位。"""
    letters = ""
    value = block
    while True:
        letters = chr(ord("A") + value % 26) + letters
        value = value // 26 - 1
        if value < 0:
            break
    return letters


def yushang_id_of(n: int) -> str:
    """序号 → 节点 id。1→nA0001，9999→nA9999，10000→nB0001。"""
    if n < 1:
        raise YushangAriError("节点序号必须为正")
    block, offset = divmod(n - 1, YUSHANG_ID_BLOCK)
    return "n%s%0*d" % (yushang_id_letters(block), YUSHANG_ID_DIGITS, offset + 1)


def yushang_seq_of(node_id: str) -> int:
    """id → 序号；老编号 n0007 仍按 7 解析，认不出返回 0。"""
    text = (node_id or "").strip()
    if len(text) < 2 or text[0] != "n":
        return 0
    tail = text[1:]
    if tail.isdigit():
        return int(tail)
    letters = 0
    while letters < len(tail) and tail[letters].isalpha():
        letters += 1
    if letters == 0 or letters == len(tail):
        return 0
    digits = tail[letters:]
    if digits.isdigit() is False:
        return 0
    block = 0
    for ch in tail[:letters].upper():
        block = block * 26 + (ord(ch) - ord("A") + 1)
    block -= 1
    return block * YUSHANG_ID_BLOCK + int(digits)


def yushang_next_seq(conn) -> int:
    """拿下一个序号（单调，不从 0 回退）。"""
    row = conn.execute("SELECT v FROM yushang_meta WHERE k='seq_nodes'").fetchone()
    n = int(row["v"]) if row else 0
    if n == 0:
        rows = conn.execute("SELECT id FROM yushang_nodes").fetchall()
        n = max([yushang_seq_of(r["id"]) for r in rows] or [0])
    n += 1
    conn.execute(
        "INSERT INTO yushang_meta(k, v) VALUES('seq_nodes', ?) "
        "ON CONFLICT(k) DO UPDATE SET v=excluded.v",
        (str(n),),
    )
    return n


def yushang_backfill_seq(conn) -> int:
    """老行补 seq。排序不能靠 id 字典序：nAA0001 会排到 nB0001 前面。"""
    rows = conn.execute("SELECT id FROM yushang_nodes WHERE seq IS NULL OR seq=0").fetchall()
    fixed = 0
    for row in rows:
        value = yushang_seq_of(row["id"])
        if value <= 0:
            continue
        conn.execute("UPDATE yushang_nodes SET seq=? WHERE id=?", (value, row["id"]))
        fixed += 1
    if fixed:
        conn.commit()
    return fixed


def yushang_next_id(conn) -> str:
    """分配下一个 id。老库已有 n0001..n0019 时不重编号，新号直接接到 nA0020。"""
    return yushang_id_of(yushang_next_seq(conn))


YUSHANG_IMMUTABLE = ("title",)


def yushang_rename(conn, node_id: str, title: str = "", actor: str = "human") -> str:
    """节点一旦写入就不可重命名：id 与标题是历史锚点，改名等于抹掉溯源。

    要表达新语义就新建一个叶并用 spawns 连过去；要作废用 yushang_prune(archive)。
    """
    row = yushang_row(conn, node_id)
    yushang_event(conn, row["id"], "rename_refused", {"title": title}, actor)
    raise YushangAriError(
        "节点 %s「%s」已写入账本，标题不可修改。\n"
        "  要改语义：新建一个叶（ari add ...）说明新结论，再用 spawns 指回 %s；\n"
        "  要作废：ari prune %s archive --reason \"...\"（只归档，不删行）。"
        % (row["id"], row["title"], row["id"], row["id"]))


def yushang_delete(conn, node_id: str, reason: str = "", actor: str = "human") -> str:
    """节点不可物理删除：账本的不变量是「只标记不抹除」。"""
    row = yushang_row(conn, node_id)
    yushang_event(conn, row["id"], "delete_refused", {"reason": reason}, actor)
    raise YushangAriError(
        "节点 %s「%s」不可删除——账本只标记不抹除。\n"
        "  作废：ari prune %s archive --reason \"...\"（可 ari restore 恢复）；\n"
        "  休眠：ari prune %s defer --reason \"...\"；\n"
        "  并线：ari prune %s merge --into <目标id> --reason \"...\"."
        % (row["id"], row["title"], row["id"], row["id"], row["id"]))


def yushang_norm(text: str) -> str:
    t = (text or "").strip().lower()
    t = re.sub(r"[\s\u3000_\-—·:：,，.。;；!！?？()（）\[\]【】'\"“”/\\\\|]+", "", t)
    return t


def yushang_glyphs():
    if os.environ.get("YUSHANG_ARI_ASCII") == "1":
        return {
            "proposed": "?", "open": "o", "active": "*", "blocked": "x",
            "resolved": "~", "verified": "+", "archived": ".", "merged": ">",
        }
    return {
        "proposed": "◇", "open": "○", "active": "●", "blocked": "⊘",
        "resolved": "◐", "verified": "✓", "archived": "·", "merged": "⇥",
    }


def yushang_row(conn, node_id: str) -> sqlite3.Row:
    if not node_id:
        raise YushangAriError("node_id is required")
    row = conn.execute("SELECT * FROM yushang_nodes WHERE id=?", (node_id,)).fetchone()
    if not row:
        raise YushangAriError("node not found: %s" % node_id)
    return row


def yushang_children(conn, node_id: str):
    return conn.execute(
        "SELECT * FROM yushang_nodes WHERE parent_id=? ORDER BY "
        "CASE severity WHEN 'high' THEN 0 WHEN 'med' THEN 1 ELSE 2 END, id",
        (node_id,),
    ).fetchall()


def yushang_live_children(conn, node_id: str):
    """活的子节点：已归档/已并入的子枝不算，父节点因此在业务上重新变成叶。"""
    return [k for k in yushang_children(conn, node_id) if k["status"] not in YUSHANG_DEAD]


YUSHANG_LEAF_RULE = (
    "只在叶里工作。%s 有 %d 个活的子节点（%s），它是一根枝，不是一个可交付的点。"
    "正确做法：先确定它归属的根（从这层往上找到没有父节点的根），"
    "再用 ari_add_node 在根或它的枝下新建一个具体、可验收的叶，然后 claim 那个新叶。"
    "在这之前，禁止在这个节点上执行任何工作。"
)


def yushang_require_leaf(conn, node_id: str) -> None:
    """硬规则：active/claim 只能落在叶上。父节点必须先切出叶。"""
    live = yushang_live_children(conn, node_id)
    if not live:
        return
    names = ", ".join("%s %s" % (k["id"], (k["title"] or "")[:18]) for k in live[:4])
    if len(live) > 4:
        names += " …共 %d 个" % len(live)
    raise YushangAriError(YUSHANG_LEAF_RULE % (node_id, len(live), names))


def yushang_leaf_hint(conn, node_id: str) -> str:
    """给 work/claim 失败后的一句话补救：列出可以直接当叶的候选。"""
    live = yushang_live_children(conn, node_id)
    if not live:
        return ""
    pick = [k for k in live if k["status"] in ("open", "proposed", "blocked")] or live
    return "可选的叶：" + "、".join("%s %s" % (k["id"], (k["title"] or "")[:24]) for k in pick[:5])


def yushang_path(conn, row) -> str:
    ids = [row["id"]]
    cur = row
    guard = 0
    while cur["parent_id"] and guard < 32:
        parent = conn.execute(
            "SELECT id, parent_id FROM yushang_nodes WHERE id=?", (cur["parent_id"],)
        ).fetchone()
        if not parent:
            break
        ids.append(parent["id"])
        cur = parent
        guard += 1
    return " > ".join(reversed(ids))


def yushang_blockers(conn, node_id: str):
    rows = conn.execute(
        "SELECT n.id, n.title, n.status, n.severity, e.kind FROM yushang_edges e "
        "JOIN yushang_nodes n ON n.id = e.from_id "
        "WHERE e.to_id=? AND e.kind IN ('blocks','depends') "
        "AND n.status NOT IN ('verified','resolved','archived','merged') "
        "ORDER BY CASE n.severity WHEN 'high' THEN 0 WHEN 'med' THEN 1 ELSE 2 END",
        (node_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def yushang_sev_rank(sev: str) -> int:
    return {"high": 0, "med": 1, "low": 2}.get(sev, 3)



def yushang_add_node(
    conn,
    title: str,
    type: str = "issue",
    parent_id: str = "",
    detail: str = "",
    acceptance: str = "",
    invariants: str = "",
    severity: str = "med",
    created_by: str = "human",
    status: str = "",
    project: str = "default",
    source: str = "human",
    fingerprint: str = "",
    parked: int = 0,
) -> str:
    title = (title or "").strip()
    if not title:
        raise YushangAriError("title is required")
    if type not in YUSHANG_TYPES:
        raise YushangAriError("type must be one of %s" % ", ".join(YUSHANG_TYPES))
    if severity not in YUSHANG_SEVERITIES:
        raise YushangAriError("severity must be one of %s" % ", ".join(YUSHANG_SEVERITIES))
    status = status or ("proposed" if created_by == "ai" else "open")
    if status not in YUSHANG_STATUSES:
        raise YushangAriError("bad status: %s" % status)

    depth = 0
    if parent_id:
        parent = yushang_row(conn, parent_id)
        depth = int(parent["depth"]) + 1
        if depth > YUSHANG_MAX_DEPTH:
            raise YushangAriError(
                "depth limit %d reached under %s — 把这条挂到更高层节点，或先合并同义问题"
                % (YUSHANG_MAX_DEPTH, parent_id)
            )

    now = yushang_now()
    with yushang_tx(conn):
        node_id = yushang_next_id(conn)
        conn.execute(
            "INSERT INTO yushang_nodes(id, type, title, detail, status, severity, parent_id, "
            "acceptance, invariants, depth, created_by, source, fingerprint, parked, project, "
            "created_at, updated_at, seq) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (node_id, type, title, detail, status, severity, parent_id or None,
             acceptance, invariants, depth, created_by, source, fingerprint, parked, project, now, now,
             yushang_seq_of(node_id)),
        )
        if parent_id:
            conn.execute(
                "INSERT OR IGNORE INTO yushang_edges(from_id, to_id, kind, created_at) VALUES(?,?,'spawns',?)",
                (parent_id, node_id, now),
            )
        yushang_event(conn, node_id, "add_node",
                      {"title": title, "parent": parent_id, "status": status}, created_by)
    return node_id


def yushang_link(conn, from_id: str, to_id: str, kind: str = "depends") -> str:
    if kind not in YUSHANG_EDGE_KINDS:
        raise YushangAriError("edge kind must be one of %s" % ", ".join(YUSHANG_EDGE_KINDS))
    yushang_row(conn, from_id)
    yushang_row(conn, to_id)
    if from_id == to_id:
        raise YushangAriError("cannot link a node to itself")
    with yushang_tx(conn):
        conn.execute(
            "INSERT OR IGNORE INTO yushang_edges(from_id, to_id, kind, created_at) VALUES(?,?,?,?)",
            (from_id, to_id, kind, yushang_now()),
        )
        yushang_event(conn, from_id, "link", {"to": to_id, "kind": kind})
    return "%s -[%s]-> %s" % (from_id, kind, to_id)


def yushang_open_work(conn, node_id: str, actor: str = "human") -> str:
    row = yushang_row(conn, node_id)
    if row["status"] in YUSHANG_DEAD:
        raise YushangAriError("node %s is %s, restore it first (ari restore %s)"
                              % (node_id, row["status"], node_id))
    yushang_require_leaf(conn, node_id)
    blockers = yushang_blockers(conn, node_id)
    now = yushang_now()
    with yushang_tx(conn):
        conn.execute(
            "UPDATE yushang_nodes SET status='open', updated_at=? WHERE status='active' AND id<>?",
            (now, node_id),
        )
        conn.execute(
            "UPDATE yushang_nodes SET status='active', parked=0, updated_at=? WHERE id=?",
            (now, node_id),
        )
        yushang_event(conn, node_id, "open_work", {"blockers": [b["id"] for b in blockers]}, actor)
    return yushang_render_brief(conn, node_id, blockers)


def yushang_claim(conn, node_id: str, actor: str = "human") -> str:
    """多活跃：把节点设为 active，但不降级其它 active。

    给子代理并行用。open_work 仍然是排他的（"这一轮只做一件"的约定），
    claim 是显式的例外：谁想并行，谁自己承担并发。
    """
    row = yushang_row(conn, node_id)
    if row["status"] in YUSHANG_DEAD:
        raise YushangAriError("node %s is %s, restore it first (ari restore %s)"
                              % (node_id, row["status"], node_id))
    yushang_require_leaf(conn, node_id)
    blockers = yushang_blockers(conn, node_id)
    with yushang_tx(conn):
        conn.execute(
            "UPDATE yushang_nodes SET status='active', parked=0, updated_at=? WHERE id=?",
            (yushang_now(), node_id),
        )
        yushang_event(conn, node_id, "claim", {"blockers": [b["id"] for b in blockers]}, actor)
    actives = conn.execute(
        "SELECT id, title FROM yushang_nodes WHERE status='active' ORDER BY seq, id").fetchall()
    lines = ["CLAIM %s  %s   (active=%d)" % (node_id, row["title"], len(actives))]
    if blockers:
        lines.append("blocked_by: " + ", ".join("%s(%s)" % (b["id"], b["status"]) for b in blockers))
    lines.append("同时 active: " + ", ".join(a["id"] for a in actives))
    return "\n".join(lines)


def yushang_release(conn, node_id: str, actor: str = "human") -> str:
    """active -> open。并发协作里谁先做完谁先放手。"""
    row = yushang_row(conn, node_id)
    if row["status"] != "active":
        raise YushangAriError("node %s is %s, not active" % (node_id, row["status"]))
    with yushang_tx(conn):
        conn.execute("UPDATE yushang_nodes SET status='open', updated_at=? WHERE id=?",
                     (yushang_now(), node_id))
        yushang_event(conn, node_id, "release", {}, actor)
    left = conn.execute("SELECT COUNT(*) c FROM yushang_nodes WHERE status='active'").fetchone()["c"]
    return "released %s  %s   (active=%d)" % (node_id, row["title"], left)


def yushang_render_brief(conn, node_id: str, blockers=None) -> str:
    row = yushang_row(conn, node_id)
    if blockers is None:
        blockers = yushang_blockers(conn, node_id)
    kids = yushang_children(conn, node_id)
    lines = []
    lines.append("[NODE %s] %s" % (row["id"], row["title"]))
    lines.append("type=%s severity=%s status=%s by=%s created=%s"
                 % (row["type"], row["severity"], row["status"], row["created_by"], row["created_at"][:16]))
    lines.append("path: %s" % yushang_path(conn, row))
    if row["acceptance"]:
        lines.append("acceptance: %s" % row["acceptance"])
    if row["invariants"]:
        lines.append("invariants(不许变): %s" % row["invariants"])
    if row["detail"]:
        lines.append("detail: %s" % row["detail"])
    if row["evidence"]:
        lines.append("evidence: %s" % row["evidence"])
    if row["resolution"]:
        lines.append("resolution: %s" % row["resolution"])
    if blockers:
        lines.append("blocked_by: " + "; ".join(
            "%s(%s,%s)" % (b["id"], b["status"], b["severity"]) for b in blockers))
    else:
        lines.append("blocked_by: none")
    if kids:
        lines.append("children: " + ", ".join(
            "%s(%s)" % (k["id"], k["status"]) for k in kids))
    lines.append("--")
    lines.append("会话约定: 只改 acceptance 覆盖的最小面，不动 invariants；")
    lines.append("完成后调用 ari_resolve_node；发现的衍生问题用 ari_spawn_candidates 提候选，不要直接挂树。")
    return "\n".join(lines)


def yushang_find_duplicate(conn, title: str):
    key = yushang_norm(title)
    if not key:
        return None
    rows = conn.execute(
        "SELECT id, title, status FROM yushang_nodes WHERE status NOT IN ('archived','merged')"
    ).fetchall()
    best = None
    for r in rows:
        k = yushang_norm(r["title"])
        if not k:
            continue
        if k == key:
            return dict(r)
        short, long_ = (key, k) if len(key) <= len(k) else (k, key)
        if len(short) >= 4 and short in long_:
            ratio = len(short) / float(len(long_))
            if ratio >= 0.6 and (best is None or ratio > best[0]):
                best = (ratio, dict(r))
    return best[1] if best else None


def yushang_spawn_candidates(conn, parent_id: str, candidates, budget: int = 0, actor: str = "ai") -> str:
    if not isinstance(candidates, (list, tuple)) or not candidates:
        raise YushangAriError("candidates must be a non-empty list")
    parent = yushang_row(conn, parent_id)
    if parent["status"] in YUSHANG_DEAD:
        raise YushangAriError("parent %s is %s — cannot spawn" % (parent_id, parent["status"]))
    cap = budget if budget and budget > 0 else YUSHANG_DEFAULT_BUDGET
    cap = min(cap, YUSHANG_HARD_BUDGET)
    if len(candidates) > cap:
        raise YushangAriError(
            "候选数 %d 超过本次预算 %d — 先挑最关键的 %d 条，其余留在会话里口述"
            % (len(candidates), cap, cap)
        )

    created, skipped = [], []
    for cand in candidates:
        if isinstance(cand, str):
            cand = {"title": cand}
        if not isinstance(cand, dict):
            raise YushangAriError("each candidate must be an object or a string")
        title = (cand.get("title") or "").strip()
        if not title:
            raise YushangAriError("candidate title is required")
        dup = yushang_find_duplicate(conn, title)
        if dup:
            skipped.append({"id": dup["id"], "title": dup["title"],
                            "status": dup["status"], "input": title})
            with yushang_tx(conn):
                conn.execute(
                    "INSERT OR IGNORE INTO yushang_edges(from_id, to_id, kind, created_at) VALUES(?,?,'duplicates',?)",
                    (parent_id, dup["id"], yushang_now()),
                )
                yushang_event(conn, dup["id"], "spawn_duplicate",
                              {"parent": parent_id, "input": title}, actor)
            continue
        if int(parent["depth"]) + 1 > YUSHANG_MAX_DEPTH:
            skipped.append({"id": "", "title": title, "status": "depth-limit", "input": title})
            continue
        node_id = yushang_add_node(
            conn,
            title=title,
            type=cand.get("type", "issue"),
            parent_id=parent_id,
            detail=cand.get("detail", ""),
            acceptance=cand.get("acceptance", ""),
            invariants=cand.get("invariants", ""),
            severity=cand.get("severity", "med"),
            created_by="ai",
            status="proposed",
            project=parent["project"],
        )
        created.append({"id": node_id, "title": title, "severity": cand.get("severity", "med")})

    lines = ["spawned %d / budget %d  parent=%s" % (len(created), cap, parent_id)]
    for c in created:
        lines.append("  + %s %s  %s" % (c["id"], c["severity"], c["title"]))
    if skipped:
        lines.append("skipped %d (重复/超深)" % len(skipped))
        for d in skipped:
            tag = d["id"] or "--"
            lines.append("  = %s [%s] %s" % (tag, d["status"], d["input"]))
    lines.append("这些候选是 proposed 状态，等你 accept_candidate 才进工作集。")
    return "\n".join(lines)


def yushang_accept(conn, node_id: str, actor: str = "human") -> str:
    row = yushang_row(conn, node_id)
    if row["status"] != "proposed":
        raise YushangAriError("node %s is %s, not proposed" % (node_id, row["status"]))
    with yushang_tx(conn):
        conn.execute("UPDATE yushang_nodes SET status='open', updated_at=? WHERE id=?",
                     (yushang_now(), node_id))
        yushang_event(conn, node_id, "accept", {}, actor)
    return "accepted %s  %s" % (node_id, row["title"])


def yushang_resolve(conn, node_id: str, resolution: str, evidence: str = "",
                    verified: bool = False, actor: str = "human") -> str:
    row = yushang_row(conn, node_id)
    resolution = (resolution or "").strip()
    if not resolution:
        raise YushangAriError("resolution is required — 写清楚改了哪一面")
    if row["status"] in YUSHANG_DEAD:
        raise YushangAriError("node %s is %s" % (node_id, row["status"]))
    evidence = (evidence or "").strip()
    if verified and not evidence:
        raise YushangAriError("verified 需要 evidence（测试输出 / commit / 复现步骤）")
    status = "verified" if (verified and evidence) else "resolved"
    now = yushang_now()
    with yushang_tx(conn):
        conn.execute(
            "UPDATE yushang_nodes SET status=?, resolution=?, evidence=?, updated_at=? WHERE id=?",
            (status, resolution, evidence, now, node_id),
        )
        yushang_event(conn, node_id, "resolve", {"status": status, "resolution": resolution}, actor)

    lines = ["%s %s  %s" % (status, node_id, row["title"])]
    if status == "resolved":
        lines.append("还没验证：跑一遍验收，再用 --verified --evidence 补到 verified。")
    unblocked = []
    for b in conn.execute(
        "SELECT DISTINCT n.id, n.title FROM yushang_edges e JOIN yushang_nodes n ON n.id=e.to_id "
        "WHERE e.from_id=? AND e.kind IN ('blocks','depends') AND n.status='blocked'", (node_id,)
    ).fetchall():
        if not yushang_blockers(conn, b["id"]):
            unblocked.append((b["id"], b["title"]))
    if unblocked:
        lines.append("这些阻塞项现在可以动:")
        for nid, title in unblocked:
            lines.append("  %s  %s" % (nid, title))
    return "\n".join(lines)



def yushang_prune(conn, node_id: str, action: str, reason: str, merged_into: str = "",
                  force: bool = False, actor: str = "human") -> str:
    row = yushang_row(conn, node_id)
    reason = (reason or "").strip()
    if not reason:
        raise YushangAriError("reason is required — 剪枝必须留下理由，否则等于系统遗忘")
    if action not in ("archive", "defer", "merge"):
        raise YushangAriError("action must be archive | defer | merge")
    if row["status"] in YUSHANG_DEAD:
        raise YushangAriError("node %s already %s" % (node_id, row["status"]))
    if row["severity"] == "high" and action in ("archive", "merge") and not force:
        raise YushangAriError("high severity 节点剪枝需要 force=true 显式确认")

    kids = yushang_children(conn, node_id)
    notes = []
    now = yushang_now()

    with yushang_tx(conn):
        if action == "merge":
            if not merged_into:
                raise YushangAriError("merge 需要 merged_into 目标节点")
            target = yushang_row(conn, merged_into)
            if target["id"] == node_id:
                raise YushangAriError("cannot merge into itself")
            for k in kids:
                conn.execute("UPDATE yushang_nodes SET parent_id=?, updated_at=? WHERE id=?",
                             (merged_into, now, k["id"]))
                notes.append("child %s -> %s" % (k["id"], merged_into))
            conn.execute(
                "INSERT OR IGNORE INTO yushang_edges(from_id, to_id, kind, created_at) VALUES(?,?,'duplicates',?)",
                (node_id, merged_into, now))
            conn.execute(
                "UPDATE yushang_nodes SET status='merged', merged_into=?, archive_reason=?, updated_at=? WHERE id=?",
                (merged_into, reason, now, node_id))
            yushang_event(conn, node_id, "merge", {"into": merged_into, "reason": reason}, actor)
        elif action == "defer":
            conn.execute("UPDATE yushang_nodes SET parked=1, updated_at=? WHERE id=?", (now, node_id))
            yushang_event(conn, node_id, "defer", {"reason": reason}, actor)
            notes.append("parked=1，保留原状态，不占工作集")
        else:
            for k in kids:
                if k["status"] == "proposed":
                    conn.execute(
                        "UPDATE yushang_nodes SET status='archived', archive_reason=?, updated_at=? WHERE id=?",
                        ("cascade from %s: %s" % (node_id, reason), now, k["id"]))
                    notes.append("cascade archive %s" % k["id"])
                else:
                    conn.execute("UPDATE yushang_nodes SET parent_id=?, updated_at=? WHERE id=?",
                                 (row["parent_id"], now, k["id"]))
                    notes.append("promote %s -> %s" % (k["id"], row["parent_id"] or "root"))
            conn.execute(
                "UPDATE yushang_nodes SET status='archived', archive_reason=?, updated_at=? WHERE id=?",
                (reason, now, node_id))
            yushang_event(conn, node_id, "archive", {"reason": reason}, actor)

    lines = ["%s %s  %s" % (action, node_id, row["title"])]
    lines.append("reason: %s" % reason)
    lines.extend("  " + n for n in notes)
    lines.append("可恢复: ari restore %s" % node_id)
    return "\n".join(lines)


def yushang_restore(conn, node_id: str, actor: str = "human") -> str:
    row = yushang_row(conn, node_id)
    if row["status"] not in YUSHANG_DEAD and not row["parked"]:
        raise YushangAriError("node %s is %s / parked=%s, nothing to restore"
                              % (node_id, row["status"], row["parked"]))
    with yushang_tx(conn):
        conn.execute(
            "UPDATE yushang_nodes SET status='open', parked=0, archive_reason='', merged_into='', "
            "updated_at=? WHERE id=?", (yushang_now(), node_id))
        yushang_event(conn, node_id, "restore", {"from": row["status"]}, actor)
    return "restored %s  %s" % (node_id, row["title"])


def yushang_set_status(conn, node_id: str, status: str, actor: str = "human") -> str:
    if status not in YUSHANG_STATUSES:
        raise YushangAriError("bad status: %s" % status)
    yushang_row(conn, node_id)
    with yushang_tx(conn):
        conn.execute("UPDATE yushang_nodes SET status=?, updated_at=? WHERE id=?",
                     (status, yushang_now(), node_id))
        yushang_event(conn, node_id, "set_status", {"status": status}, actor)
    return "status %s -> %s" % (node_id, status)


def yushang_working_set(conn, limit: int = 6, project: str = "") -> str:
    g = yushang_glyphs()
    where = " AND project=?" if project else ""
    args = (project,) if project else ()

    active = conn.execute(
        "SELECT * FROM yushang_nodes WHERE status='active' AND parked=0" + where + " ORDER BY updated_at DESC",
        args).fetchall()

    counts = {}
    for r in conn.execute("SELECT status, COUNT(*) c FROM yushang_nodes WHERE 1=1" + where + " GROUP BY status", args):
        counts[r["status"]] = r["c"]

    rows = conn.execute(
        "SELECT * FROM yushang_nodes WHERE status='open' AND parked=0" + where +
        " ORDER BY CASE severity WHEN 'high' THEN 0 WHEN 'med' THEN 1 ELSE 2 END, created_at", args).fetchall()
    # NEXT 只给叶：父节点是一根枝，不是一件能交付的活（不在叶里的活被 core 拒绝）。
    rows = [r for r in rows if not yushang_live_children(conn, r["id"])]
    ready = [r for r in rows if not yushang_blockers(conn, r["id"])][:limit]
    blocked = conn.execute(
        "SELECT * FROM yushang_nodes WHERE status='blocked' AND parked=0" + where +
        " ORDER BY CASE severity WHEN 'high' THEN 0 WHEN 'med' THEN 1 ELSE 2 END, created_at LIMIT 5", args).fetchall()
    proposed = conn.execute(
        "SELECT * FROM yushang_nodes WHERE status='proposed' AND parked=0" + where + " ORDER BY created_at LIMIT 5",
        args).fetchall()

    lines = ["== Ariadne working set == %s%s" % (
        yushang_now()[:16], ("  project=" + project) if project else "")]
    if active:
        for a in active:
            lines.append("ACTIVE %s %s [%s] %s" % (g["active"], a["id"], a["severity"], a["title"]))
            if a["acceptance"]:
                lines.append("        acc: %s" % a["acceptance"])
            if a["invariants"]:
                lines.append("        inv: %s" % a["invariants"])
            bl = yushang_blockers(conn, a["id"])
            if bl:
                lines.append("        blocked_by: " + ", ".join("%s(%s)" % (b["id"], b["status"]) for b in bl))
    else:
        lines.append("ACTIVE %s (none) — 用 ari work <id> 选一个" % g["active"])

    if ready:
        lines.append("NEXT (可动, 按严重度)")
        for i, r in enumerate(ready, 1):
            lines.append("  %d. %s %s [%s] %s" % (i, g[r["status"]], r["id"], r["severity"], r["title"]))
    if blocked:
        lines.append("BLOCKED")
        for r in blocked:
            bl = yushang_blockers(conn, r["id"])
            who = ",".join(b["id"] for b in bl) or "-"
            lines.append("  %s %s [%s] %s  <- %s" % (g["blocked"], r["id"], r["severity"], r["title"], who))
    if proposed:
        lines.append("PROPOSED (等你确认: ari accept <id>)")
        for r in proposed:
            lines.append("  %s %s [%s] %s" % (g["proposed"], r["id"], r["severity"], r["title"]))

    inbox = conn.execute(
        "SELECT COUNT(*) c, COALESCE(SUM(CASE severity WHEN 'high' THEN 1 ELSE 0 END),0) h "
        "FROM yushang_nodes WHERE source='adopted' AND parked=1 "
        "AND status NOT IN ('archived','merged','verified')" + where, args).fetchone()
    if inbox["c"]:
        lines.append("INBOX (adopted) %d 项 high=%d  — 不进工作集; 要做: ari adopt pull <id>"
                     % (inbox["c"], inbox["h"]))
        top = conn.execute(
            "SELECT id, severity, title FROM yushang_nodes WHERE source='adopted' AND parked=1 "
            "AND status NOT IN ('archived','merged','verified')" + where +
            " ORDER BY CASE severity WHEN 'high' THEN 0 WHEN 'med' THEN 1 ELSE 2 END, id LIMIT 3", args)
        for r in top.fetchall():
            lines.append("  %s %s [%s] %s" % (g["proposed"], r["id"], r["severity"], r["title"][:80]))

    order = ["active", "open", "blocked", "proposed", "resolved", "verified", "archived", "merged"]
    cstr = " ".join("%s=%d" % (k, counts.get(k, 0)) for k in order if counts.get(k, 0))
    lines.append("COUNTS " + (cstr or "empty"))
    lines.append("RULE 只在叶里工作：目标有活的子节点就不是叶，先定根、新建叶，再 work/claim")
    lines.append("RULE 只修 ACTIVE 一件; 其余登记不展开; 衍生问题走 spawn_candidates 提候选")
    return "\n".join(lines)



def yushang_render_tree(conn, root_id: str = "", max_depth: int = 0, show_all: bool = False,
                        project: str = "") -> str:
    g = yushang_glyphs()
    if max_depth <= 0:
        max_depth = YUSHANG_MAX_DEPTH + 2

    if root_id:
        roots = [yushang_row(conn, root_id)]
    elif project:
        roots = conn.execute(
            "SELECT * FROM yushang_nodes WHERE parent_id IS NULL AND project=? ORDER BY seq, id", (project,)
        ).fetchall()
    else:
        roots = conn.execute(
            "SELECT * FROM yushang_nodes WHERE parent_id IS NULL ORDER BY seq, id").fetchall()
    if not roots:
        return "(empty tree)"

    lines = []

    def emit(row, prefix, is_last, depth):
        if row["status"] in YUSHANG_DEAD and not show_all:
            return
        branch = "" if depth == 0 else ("└─ " if is_last else "├─ ")
        lines.append("%s%s%s %s [%s] %s%s" % (
            prefix, branch, g.get(row["status"], "?"), row["id"], row["severity"], row["title"],
            ("  parked" if row["parked"] else ""),
        ))
        if depth >= max_depth:
            return
        kids = [k for k in yushang_children(conn, row["id"])
                if show_all or k["status"] not in YUSHANG_DEAD]
        for i, k in enumerate(kids):
            emit(k, prefix + ("" if depth == 0 else ("   " if is_last else "│  ")),
                 i == len(kids) - 1, depth + 1)

    for i, r in enumerate(roots):
        emit(r, "", i == len(roots) - 1, 0)
    if not lines:
        return "(all pruned — use --all)"
    return "\n".join(lines)


def yushang_render_show(conn, node_id: str) -> str:
    row = yushang_row(conn, node_id)
    kids = yushang_children(conn, node_id)
    edges_out = conn.execute(
        "SELECT e.kind, n.id, n.title FROM yushang_edges e JOIN yushang_nodes n ON n.id=e.to_id "
        "WHERE e.from_id=? ORDER BY e.kind", (node_id,)).fetchall()
    edges_in = conn.execute(
        "SELECT e.kind, n.id, n.title FROM yushang_edges e JOIN yushang_nodes n ON n.id=e.from_id "
        "WHERE e.to_id=? ORDER BY e.kind", (node_id,)).fetchall()

    lines = ["[NODE %s] %s" % (row["id"], row["title"])]
    lines.append("type=%s severity=%s status=%s parked=%s by=%s project=%s"
                 % (row["type"], row["severity"], row["status"], row["parked"],
                    row["created_by"], row["project"]))
    lines.append("path: %s" % yushang_path(conn, row))
    lines.append("created %s   updated %s" % (row["created_at"][:16], row["updated_at"][:16]))
    for label in ("acceptance", "invariants", "detail", "evidence", "resolution", "archive_reason"):
        if row[label]:
            lines.append("%s: %s" % (label, row[label]))
    if row["merged_into"]:
        lines.append("merged_into: %s" % row["merged_into"])
    if kids:
        lines.append("children: " + ", ".join("%s(%s)" % (k["id"], k["status"]) for k in kids))
    if edges_out:
        lines.append("out: " + "; ".join("%s->%s" % (e["kind"], e["id"]) for e in edges_out))
    if edges_in:
        lines.append("in: " + "; ".join("%s<-%s" % (e["kind"], e["id"]) for e in edges_in))
    ev = conn.execute("SELECT * FROM yushang_events WHERE node_id=? ORDER BY seq DESC LIMIT 8",
                      (node_id,)).fetchall()
    if ev:
        lines.append("history:")
        for e in reversed(ev):
            lines.append("  %s %s by %s" % (e["ts"][:16], e["action"], e["actor"]))
    return "\n".join(lines)


def yushang_find(conn, query: str, limit: int = 20) -> str:
    q = "%" + (query or "").strip() + "%"
    rows = conn.execute(
        "SELECT * FROM yushang_nodes WHERE title LIKE ? OR detail LIKE ? OR acceptance LIKE ? "
        "ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'open' THEN 1 WHEN 'blocked' THEN 2 ELSE 3 END, id LIMIT ?",
        (q, q, q, limit)).fetchall()
    if not rows:
        return "(no match)"
    return "\n".join("%s [%s/%s] %s" % (r["id"], r["status"], r["severity"], r["title"]) for r in rows)


def yushang_stats(conn) -> str:
    counts = {}
    for r in conn.execute("SELECT status, COUNT(*) c FROM yushang_nodes GROUP BY status"):
        counts[r["status"]] = r["c"]
    total = sum(counts.values())
    maxdepth = conn.execute("SELECT COALESCE(MAX(depth), 0) d FROM yushang_nodes").fetchone()["d"]
    by_ai = conn.execute("SELECT COUNT(*) c FROM yushang_nodes WHERE created_by='ai'").fetchone()["c"]
    pruned = conn.execute("SELECT COUNT(*) c FROM yushang_nodes WHERE status='archived'").fetchone()["c"]
    restored = conn.execute("SELECT COUNT(*) c FROM yushang_events WHERE action='restore'").fetchone()["c"]
    dupes = conn.execute("SELECT COUNT(*) c FROM yushang_edges WHERE kind='duplicates'").fetchone()["c"]
    accepted = conn.execute("SELECT COUNT(*) c FROM yushang_events WHERE action='accept'").fetchone()["c"]
    spawn_events = conn.execute("SELECT COUNT(*) c FROM yushang_events WHERE action='add_node' AND actor='ai'").fetchone()["c"]
    lines = ["nodes=%d  max_depth=%d  ai_created=%d  human_created=%d" % (total, maxdepth, by_ai, total - by_ai)]
    lines.append("  " + " ".join("%s=%d" % (k, v) for k, v in sorted(counts.items())))
    lines.append("archived=%d  restored=%d  剪枝恢复率=%s" % (
        pruned, restored, ("%.0f%%" % (100.0 * restored / pruned)) if pruned else "n/a"))
    adopted = conn.execute(
        "SELECT COUNT(*) c FROM yushang_nodes WHERE source='adopted' AND parked=1 "
        "AND status NOT IN ('archived','merged','verified')").fetchone()["c"]
    lines.append("ai_candidates=%d  ai_accepted=%d  duplicates_blocked=%d" % (spawn_events, accepted, dupes))
    lines.append("adopted_inbox=%d (parked, 不进工作集)" % adopted)
    return "\n".join(lines)


def yushang_export_md(conn) -> str:
    fence = chr(96) * 3
    lines = ["# Ariadne 问题账本", "", "导出时间: %s" % yushang_now(), "", "## 树", "", fence]
    lines.append(yushang_render_tree(conn, show_all=True))
    lines.append(fence)
    lines.append("")
    lines.append("## 未关闭节点")
    lines.append("")
    lines.append("| id | 状态 | 严重度 | 标题 | 验收 | 证据 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for r in conn.execute(
        "SELECT * FROM yushang_nodes WHERE status NOT IN ('verified','archived','merged') ORDER BY depth, id"
    ).fetchall():
        lines.append("| %s | %s | %s | %s | %s | %s |" % (
            r["id"], r["status"], r["severity"], r["title"].replace("|", "/"),
            (r["acceptance"] or "").replace("|", "/"), (r["evidence"] or "").replace("|", "/")))
    lines.append("")
    return "\n".join(lines)
