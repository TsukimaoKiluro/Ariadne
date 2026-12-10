"""bootstrap：对已有项目做确定性盘点，把历史债务导入 INBOX 车道。

设计约束（对应"老项目接入会混乱"这个问题）：
  1. 扫描是确定性的，不调模型。同样的代码扫两遍结果一致，可对账。
  2. 每个条目带 fingerprint，重复 apply 不会产重复节点。
  3. 导入的节点一律 source='adopted' + parked=1，默认不进工作集。
  4. 全部可一键回滚：bootstrap reset 把它们归档（不删行），审计留痕。
  5. 深度封顶 2 层（root -> 区域 -> 条目），不做自由建树。
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from .core import (
    YushangAriError,
    yushang_event,
    yushang_now,
    yushang_tx,
)

YUSHANG_SCAN_EXTS = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".vue", ".svelte", ".go", ".rs",
    ".java", ".kt", ".cs", ".cpp", ".cc", ".c", ".h", ".hpp", ".rb", ".php",
    ".swift", ".m", ".mm", ".dart", ".lua", ".sh", ".ps1", ".sql", ".css",
    ".scss", ".html", ".yml", ".yaml", ".toml", ".json",
}

# 文档类默认不扫：里面全是示例词（TODO/FIXME 的说明），误报率极高。
YUSHANG_DOC_EXTS = {".md", ".rst", ".txt"}

# 自己的说明文档永远不扫，即使开了 --with-docs：README 里写着"规则会抓 FIXME/HACK/TODO"，
# 扫它就是自己抓自己，产出的全是假债务（真实踩过：README.md 的规则说明被登记成 high）。
YUSHANG_DOC_NAME_SKIP = {"readme", "changelog", "contributing", "license", "notice", "authors"}

# 扫描器自己的源码永远跳过：规则表里写着 TODO/FIXME 字面量，扫自己必然自命中。
YUSHANG_SELF_DIR = Path(__file__).resolve().parent

YUSHANG_SKIP_DIRS = {
    ".git", ".svn", "node_modules", "dist", "build", "out", "target",
    ".venv", "venv", "__pycache__", ".next", ".nuxt", ".cache", "coverage",
    "data", ".idea", ".vscode", "vendor", "Pods",
}

YUSHANG_MAX_FILE_BYTES = 400_000
YUSHANG_MAX_HITS_PER_FILE = 12

YUSHANG_PATTERNS = [
    ("fixme", re.compile(r"\b(FIXME|HACK|XXX)\b[:\s]*(.{0,110})"), "high"),
    ("todo", re.compile(r"\bTODO\b[:\s]*(.{0,110})"), "med"),
    ("skipped-test", re.compile(r"(it\.skip|describe\.skip|test\.skip|\bxit\(|\bxdescribe\(|@pytest\.mark\.skip)"), "high"),
    ("suppress", re.compile(r"(@ts-ignore|@ts-expect-error|eslint-disable|# noqa|# type: ignore|//nolint)"), "low"),
    ("swallowed-error", re.compile(r"catch\s*(\([^)]{0,40}\))?\s*\{\s*\}"), "high"),
]

YUSHANG_SEV_ORDER = {"high": 0, "med": 1, "low": 2}


def yushang_scan(root=".", project="default", include_docs=False):
    """确定性扫描：返回候选债务条目列表（不写库）。"""
    base = Path(root).resolve()
    if not base.exists():
        raise YushangAriError("scan root not found: %s" % base)
    exts = set(YUSHANG_SCAN_EXTS) | (YUSHANG_DOC_EXTS if include_docs else set())
    hits = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in YUSHANG_SKIP_DIRS and not d.startswith(".")]
        for fn in filenames:
            p = Path(dirpath) / fn
            if p.suffix.lower() not in exts:
                continue
            if p.stem.lower() in YUSHANG_DOC_NAME_SKIP:
                continue
            try:
                if YUSHANG_SELF_DIR in p.resolve().parents:
                    continue
            except OSError:
                pass
            try:
                if p.stat().st_size > YUSHANG_MAX_FILE_BYTES:
                    continue
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            rel = str(p.relative_to(base)).replace("\\", "/")
            is_doc = p.suffix.lower() in YUSHANG_DOC_EXTS
            parts = [seg.lower() for seg in rel.split("/")]
            is_test = any(seg in ("tests", "test", "__tests__", "spec") or seg.startswith("test_")
                          for seg in parts[:-1]) or p.stem.lower().startswith("test_")
            per_file = 0
            for lineno, line in enumerate(text.splitlines(), 1):
                if per_file >= YUSHANG_MAX_HITS_PER_FILE:
                    break
                for kind, pat, sev in YUSHANG_PATTERNS:
                    # 文档里只认 TODO 这类可执行条目；FIXME/HACK/suppress 在说明文里
                    # 基本都是"规则长什么样"的引文，扫进来就是假债务。
                    if is_doc and kind != "todo":
                        continue
                    # 测试目录里只认 skipped-test：fixture 字符串里写着 TODO/FIXME 是
                    # 为了测扫描器，不是真债务（真实踩过：自己把自己的测试夹具当成 high）。
                    if is_test and kind not in ("skipped-test", "suppress"):
                        continue
                    m = pat.search(line)
                    if not m:
                        continue
                    snippet = (m.group(m.lastindex) if m.lastindex else m.group(0)) or ""
                    snippet = re.sub(r"\s+", " ", snippet).strip()[:110]
                    fp = hashlib.sha1(
                        ("%s|%s|%s" % (kind, rel, snippet.lower())).encode("utf-8")
                    ).hexdigest()[:16]
                    hits.append({
                        "kind": kind,
                        "path": rel,
                        "line": lineno,
                        "snippet": snippet or m.group(0),
                        "severity": sev,
                        "fingerprint": fp,
                        "project": project,
                    })
                    per_file += 1
                    break
    return hits


def yushang_bootstrap_plan(conn, root=".", limit=40, project="default", include_docs=False):
    """只看不写：列出将被导入的条目（按严重度 + 路径排序）。"""
    hits = yushang_scan(root, project, include_docs)
    existing = {r["fingerprint"] for r in conn.execute(
        "SELECT fingerprint FROM yushang_nodes WHERE fingerprint <> ''").fetchall()}
    fresh = [h for h in hits if h["fingerprint"] not in existing]
    fresh.sort(key=lambda h: (YUSHANG_SEV_ORDER.get(h["severity"], 3), h["path"], h["line"]))
    by_kind = {}
    for h in hits:
        by_kind[h["kind"]] = by_kind.get(h["kind"], 0) + 1
    lines = ["scan root=%s" % Path(root).resolve()]
    lines.append("hits=%d  已在库=%d  可导入=%d  limit=%d"
                 % (len(hits), len(hits) - len(fresh), len(fresh), limit))
    lines.append("by_kind: " + " ".join("%s=%d" % (k, v) for k, v in sorted(by_kind.items())))
    if not fresh:
        lines.append("没有新条目 — 库已经跟代码同步，或这个项目很干净。")
        return "\n".join(lines)
    lines.append("将导入（前 %d 条）:" % min(limit, len(fresh)))
    for h in fresh[:limit]:
        lines.append("  [%s] %s:%d  %s" % (h["severity"], h["path"], h["line"], h["snippet"]))
    if len(fresh) > limit:
        lines.append("  ... 还有 %d 条，用 --limit 调大，或分批导入" % (len(fresh) - limit))
    lines.append("确认后: ari bootstrap apply --root <dir> --limit <n>")
    return "\n".join(lines)


def yushang_bootstrap_area(path: str) -> str:
    parts = path.split("/")
    if len(parts) == 1:
        return "(root)"
    if parts[0] in ("src", "app", "lib", "packages", "internal") and len(parts) > 2:
        return "/".join(parts[:2])
    return parts[0]


def yushang_bootstrap_apply(conn, root=".", limit=40, project="default",
                            dry_run=False, actor="human", include_docs=False):
    """把扫描结果导入 INBOX 车道：root(adopted) -> area(adopted) -> 条目(parked)。"""
    from .core import yushang_add_node  # 局部导入避免循环

    if dry_run:
        return yushang_bootstrap_plan(conn, root, limit, project, include_docs)

    hits = yushang_scan(root, project, include_docs)
    existing = {r["fingerprint"] for r in conn.execute(
        "SELECT fingerprint FROM yushang_nodes WHERE fingerprint <> ''").fetchall()}
    fresh = [h for h in hits if h["fingerprint"] not in existing]
    if not fresh:
        return "没有新条目可导入（扫描 %d 条，全部已在库）" % len(hits)
    fresh.sort(key=lambda h: (YUSHANG_SEV_ORDER.get(h["severity"], 3), h["path"], h["line"]))
    chosen = fresh[:limit]

    root_title = "Adopted baseline %s · %d 项历史债务" % (yushang_now()[:10], len(chosen))
    root_id = yushang_add_node(
        conn,
        title=root_title,
        type="decision",
        detail="由 ari bootstrap 对已有项目确定性扫描导入。全部条目 parked=1，不进工作集；"
               "要做事先 ari adopt pull <id>。整批可回滚：ari bootstrap reset。",
        severity="med",
        created_by="human",
        status="open",
        project=project,
    )
    conn.execute("UPDATE yushang_nodes SET source='adopted', parked=1 WHERE id=?", (root_id,))
    yushang_event(conn, root_id, "bootstrap_root", {"count": len(chosen), "hits": len(hits)}, actor)

    areas = {}
    created = 0
    for h in chosen:
        area = yushang_bootstrap_area(h["path"])
        if area not in areas:
            area_title = "area: %s" % area
            dup = conn.execute(
                "SELECT id FROM yushang_nodes WHERE title=? AND source='adopted' AND status<>'archived' "
                "ORDER BY seq, id LIMIT 1", (area_title,)).fetchone()
            if dup:
                areas[area] = dup["id"]
            else:
                aid = yushang_add_node(conn, title=area_title, type="sub", parent_id=root_id,
                                       severity="low", created_by="human", status="open", project=project)
                conn.execute("UPDATE yushang_nodes SET source='adopted', parked=1 WHERE id=?", (aid,))
                areas[area] = aid
        title = "%s %s:%d %s" % (h["kind"], h["path"], h["line"], h["snippet"])
        node_id = yushang_add_node(
            conn,
            title=title[:160],
            type="issue",
            parent_id=areas[area],
            detail="source: %s:%d\nkind: %s" % (h["path"], h["line"], h["kind"]),
            severity=h["severity"],
            created_by="human",
            status="open",
            project=project,
        )
        conn.execute("UPDATE yushang_nodes SET source='adopted', parked=1, fingerprint=? WHERE id=?",
                     (h["fingerprint"], node_id))
        created += 1

    lines = ["imported %d 项到 INBOX 车道  root=%s" % (created, root_id)]
    lines.append("tree: ari tree %s" % root_id)
    lines.append("全部 parked=1，不进工作集。要做事: ari adopt pull <id>")
    lines.append("整批回滚: ari bootstrap reset --yes")
    return "\n".join(lines)


def yushang_adopt_pull(conn, node_id, actor="human"):
    row = conn.execute(
        "SELECT id, title, source, parked FROM yushang_nodes WHERE id=?", (node_id,)
    ).fetchone()
    if not row:
        raise YushangAriError("node not found: %s" % node_id)
    if row["source"] != "adopted":
        raise YushangAriError("node %s 不是 adopted 来源，不需要 pull" % node_id)
    with yushang_tx(conn):
        conn.execute("UPDATE yushang_nodes SET parked=0, updated_at=? WHERE id=?",
                     (yushang_now(), node_id))
        yushang_event(conn, node_id, "adopt_pull", {}, actor)
    return "pulled into working set: %s  %s" % (node_id, row["title"])


def yushang_bootstrap_reset(conn, project="", confirm=False, actor="human"):
    if not confirm:
        raise YushangAriError("bootstrap reset 会归档全部 adopted 节点，加 --yes 确认")
    where = "source='adopted' AND status NOT IN ('archived','merged')"
    args = ()
    if project:
        where += " AND project=?"
        args = (project,)
    rows = conn.execute("SELECT id FROM yushang_nodes WHERE " + where, args).fetchall()
    now = yushang_now()
    with yushang_tx(conn):
        for r in rows:
            conn.execute(
                "UPDATE yushang_nodes SET status='archived', archive_reason=?, updated_at=? WHERE id=?",
                ("bootstrap reset by user", now, r["id"]))
        yushang_event(conn, "", "bootstrap_reset", {"count": len(rows)}, actor)
    return "archived %d 个 adopted 节点（可 ari restore 逐个恢复）" % len(rows)
