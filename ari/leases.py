"""资源调配：文件 / 目录租约。

规则（硬约束）：
  1. 任何 AI 在写 / 改 / 删一个文件之前，必须先拿到租约。
  2. 已被别人占用 -> 拒绝，并把持有者（哪个模型、什么时候动的、还要等多久）原样返回。
  3. 60 秒没有 touch 就自动释放——防止崩溃 / 断线的 AI 把文件永久锁死。
  4. 目录租约覆盖子树：锁住 dsh-plugin/ 就等于锁住 dsh-plugin/client.js。
"""

import os
import time

YUSHANG_LEASE_TTL = 60          # 秒：多久没动静自动释放
YUSHANG_LEASE_HEARTBEAT = 20    # 秒：建议的 touch 间隔（面板提示用）

DDL = """
CREATE TABLE IF NOT EXISTS yushang_leases (
    path       TEXT PRIMARY KEY,
    raw        TEXT NOT NULL DEFAULT '',
    node_id    TEXT NOT NULL DEFAULT '',
    model      TEXT NOT NULL DEFAULT '',
    session_id TEXT NOT NULL DEFAULT '',
    acquired_at REAL NOT NULL,
    touched_at  REAL NOT NULL,
    ttl        INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_yushang_leases_model ON yushang_leases(model);
"""


class YushangLeaseError(Exception):
    """拿不到租约：被别的模型占着。消息里带持有者信息。"""


def yushang_norm_path(path: str, root: str = "") -> str:
    """绝对化 + 大小写归一 + 去掉尾部分隔符。目录与文件用同一套比较。"""
    base = root or os.getcwd()
    full = path if os.path.isabs(path) else os.path.join(base, path)
    full = os.path.abspath(full)
    if full != os.sep:
        full = full.rstrip("\\/")
    return os.path.normcase(full)


def yushang_ensure(conn) -> None:
    for statement in DDL.strip().split(";"):
        statement = statement.strip()
        if statement:
            conn.execute(statement)


def yushang_sweep(conn, now: float = None) -> int:
    """清掉超时的租约，返回释放个数。读之前先扫，避免锁死。"""
    yushang_ensure(conn)
    stamp = now if now is not None else time.time()
    cur = conn.execute(
        "DELETE FROM yushang_leases WHERE touched_at + ttl <= ?", (stamp,))
    return cur.rowcount or 0


def _rows(conn):
    return conn.execute(
        "SELECT * FROM yushang_leases ORDER BY touched_at DESC").fetchall()


def _conflict(conn, target: str):
    """返回与 target 冲突的持有者（自己锁自己不算冲突，同目录树双向算冲突）。"""
    for row in _rows(conn):
        held = row["path"]
        if target == held or target.startswith(held + os.sep) or held.startswith(target + os.sep):
            return row
    return None


def yushang_acquire(conn, path: str, model: str = "", node_id: str = "",
                    session_id: str = "", ttl: int = YUSHANG_LEASE_TTL,
                    root: str = "") -> str:
    """拿租约。成功返回人类可读结果；被占时抛 YushangLeaseError 说明持有者。"""
    yushang_ensure(conn)
    now = time.time()
    yushang_sweep(conn, now)
    target = yushang_norm_path(path, root)
    holder = _conflict(conn, target)
    if holder is not None:
        if holder["model"] == (model or "") and holder["path"] == target:
            conn.execute("UPDATE yushang_leases SET touched_at=?, ttl=? WHERE path=?",
                         (now, ttl, target))
            conn.commit()
            return "renewed %s (holder=%s)" % (path, holder["model"] or "?")
        wait = max(0, int(holder["touched_at"] + holder["ttl"] - now))
        raise YushangLeaseError(
            "%s 正被 %s 占用（节点 %s，最后活动 %ds 前，%ds 后自动释放）。"
            "请等待，或先让对方 ari_lease_release 放手。"
            % (path, holder["model"] or "未知模型", holder["node_id"] or "-",
               int(now - holder["touched_at"]), wait))
    conn.execute(
        "INSERT INTO yushang_leases(path, raw, node_id, model, session_id, acquired_at, "
        "touched_at, ttl) VALUES(?,?,?,?,?,?,?,?) "
        "ON CONFLICT(path) DO UPDATE SET model=?, node_id=?, touched_at=?, ttl=?",
        (target, path, node_id, model or "", session_id, now, now, ttl,
         model or "", node_id, now, ttl),
    )
    conn.commit()
    return "leased %s -> %s (ttl %ds)" % (path, model or "?", ttl)


def yushang_touch(conn, path: str, model: str = "", root: str = "") -> str:
    yushang_ensure(conn)
    target = yushang_norm_path(path, root)
    now = time.time()
    row = conn.execute("SELECT * FROM yushang_leases WHERE path=?", (target,)).fetchone()
    if row is None:
        return "no lease on %s" % path
    if model and row["model"] and row["model"] != model:
        return "not yours: %s holds %s" % (row["model"], path)
    conn.execute("UPDATE yushang_leases SET touched_at=? WHERE path=?", (now, target))
    conn.commit()
    return "touched %s" % path


def yushang_release(conn, path: str, model: str = "", force: bool = False,
                    root: str = "") -> str:
    yushang_ensure(conn)
    target = yushang_norm_path(path, root)
    row = conn.execute("SELECT * FROM yushang_leases WHERE path=?", (target,)).fetchone()
    if row is None:
        return "nothing to release: %s" % path
    if not force and model and row["model"] and row["model"] != model:
        return "not yours: %s holds %s（用 --force 才抢）" % (row["model"], path)
    conn.execute("DELETE FROM yushang_leases WHERE path=?", (target,))
    conn.commit()
    return "released %s" % path


def yushang_check(conn, path: str, root: str = "") -> str:
    """谁占着这个路径？不改变状态。"""
    yushang_ensure(conn)
    yushang_sweep(conn)
    target = yushang_norm_path(path, root)
    row = _conflict(conn, target)
    if row is None:
        return "free: %s" % path
    wait = max(0, int(row["touched_at"] + row["ttl"] - time.time()))
    return "held by %s（节点 %s，%ds 后自动释放）: %s" % (
        row["model"] or "未知模型", row["node_id"] or "-", wait, row["raw"])


def yushang_render_leases(conn) -> str:
    yushang_ensure(conn)
    yushang_sweep(conn)
    rows = _rows(conn)
    if not rows:
        return "no active leases"
    now = time.time()
    lines = ["== leases =="]
    for row in rows:
        idle = int(now - row["touched_at"])
        left = max(0, int(row["touched_at"] + row["ttl"] - now))
        lines.append("%-22s %-18s %-8s idle %2ds  剩 %2ds" % (
            row["raw"][-22:], row["model"] or "-", row["node_id"] or "-", idle, left))
    return "\n".join(lines)


def yushang_lease_list(conn):
    """给面板用的结构化列表（已扫过期）。"""
    yushang_ensure(conn)
    yushang_sweep(conn)
    now = time.time()
    out = []
    for row in _rows(conn):
        out.append({
            "path": row["raw"],
            "model": row["model"],
            "nodeId": row["node_id"],
            "idle": int(now - row["touched_at"]),
            "remaining": max(0, int(row["touched_at"] + row["ttl"] - now)),
            "ttl": row["ttl"],
        })
    return out
