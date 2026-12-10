"""Ariadne 数据库结构定义（issues ledger / 问题账本）。"""

YUSHANG_SCHEMA_VERSION = "2"

YUSHANG_DDL = """
CREATE TABLE IF NOT EXISTS yushang_meta (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS yushang_nodes (
    id             TEXT PRIMARY KEY,
    type           TEXT NOT NULL DEFAULT 'issue',
    title          TEXT NOT NULL,
    detail         TEXT NOT NULL DEFAULT '',
    status         TEXT NOT NULL DEFAULT 'open',
    severity       TEXT NOT NULL DEFAULT 'med',
    parent_id      TEXT,
    acceptance     TEXT NOT NULL DEFAULT '',
    invariants     TEXT NOT NULL DEFAULT '',
    evidence       TEXT NOT NULL DEFAULT '',
    resolution     TEXT NOT NULL DEFAULT '',
    archive_reason TEXT NOT NULL DEFAULT '',
    merged_into    TEXT NOT NULL DEFAULT '',
    parked         INTEGER NOT NULL DEFAULT 0,
    depth          INTEGER NOT NULL DEFAULT 0,
    created_by     TEXT NOT NULL DEFAULT 'human',
    source         TEXT NOT NULL DEFAULT 'human',
    fingerprint    TEXT NOT NULL DEFAULT '',
    project        TEXT NOT NULL DEFAULT 'default',
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_yushang_nodes_status ON yushang_nodes(status);
CREATE INDEX IF NOT EXISTS idx_yushang_nodes_parent ON yushang_nodes(parent_id);
CREATE INDEX IF NOT EXISTS idx_yushang_nodes_project ON yushang_nodes(project);
CREATE INDEX IF NOT EXISTS idx_yushang_nodes_source ON yushang_nodes(source);
CREATE UNIQUE INDEX IF NOT EXISTS idx_yushang_nodes_fp ON yushang_nodes(fingerprint) WHERE fingerprint <> '';

CREATE TABLE IF NOT EXISTS yushang_edges (
    from_id    TEXT NOT NULL,
    to_id      TEXT NOT NULL,
    kind       TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (from_id, to_id, kind)
);

CREATE INDEX IF NOT EXISTS idx_yushang_edges_to ON yushang_edges(to_id);

-- 节点与文件的关联。核心原则：路径只是提示，身份是内容。
-- blob=gitsha（已跟踪时）, sha=内容 sha1, snippet=命中行附近的文本（重定位用）。
-- state: ok | modified | moved | missing；链接永不因为文件变动而删除。
CREATE TABLE IF NOT EXISTS yushang_node_files (
    node_id    TEXT NOT NULL,
    path       TEXT NOT NULL,
    blob       TEXT NOT NULL DEFAULT '',
    sha        TEXT NOT NULL DEFAULT '',
    snippet    TEXT NOT NULL DEFAULT '',
    state      TEXT NOT NULL DEFAULT 'ok',
    note       TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    checked_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (node_id, path)
);

CREATE TABLE IF NOT EXISTS yushang_events (
    seq     INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      TEXT NOT NULL,
    node_id TEXT,
    action  TEXT NOT NULL,
    actor   TEXT NOT NULL DEFAULT 'human',
    model   TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_yushang_events_node ON yushang_events(node_id);
"""

# 老库升级用：列名 -> 建列语句
YUSHANG_MIGRATIONS = {
    "source": "ALTER TABLE yushang_nodes ADD COLUMN source TEXT NOT NULL DEFAULT 'human'",
    "seq": "ALTER TABLE yushang_nodes ADD COLUMN seq INTEGER NOT NULL DEFAULT 0",
    "fingerprint": "ALTER TABLE yushang_nodes ADD COLUMN fingerprint TEXT NOT NULL DEFAULT ''",
}

# 事件表的加法式迁移（谁产出的：人 / 哪个模型）
YUSHANG_EVENT_MIGRATIONS = {
    "model": "ALTER TABLE yushang_events ADD COLUMN model TEXT NOT NULL DEFAULT ''",
}


def yushang_schema_statements():
    out = []
    buf = []
    for line in YUSHANG_DDL.splitlines():
        stripped = line.strip()
        if stripped.startswith("--"):
            continue
        buf.append(line)
        if stripped.endswith(";"):
            stmt = "\n".join(buf).strip()
            if stmt and stmt != ";":
                out.append(stmt)
            buf = []
    tail = "\n".join(buf).strip()
    if tail:
        out.append(tail)
    return out
