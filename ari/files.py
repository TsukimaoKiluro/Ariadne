"""节点 <-> 文件关联：路径只是提示，身份是内容。

answering "文件改了/改名了/删了，关联还在吗？"：
  - 改了内容  -> state=modified，链接保留，snippet 用来判断锚点还在不在
  - 改名/移动 -> 用 git 的改名检测 + blob sha 找新路径，写回，state=moved
  - 删除了    -> state=missing，链接照样保留，blob sha 还在，git show 能取回内容
链接永远不会因为文件变动而消失，变的只是 state。
"""

import hashlib
import io
import os
import subprocess


def yushang_file_sha(path: str) -> str:
    try:
        data = io.open(path, "rb").read()
    except OSError:
        return ""
    return hashlib.sha1(data).hexdigest()


def yushang_file_snippet(path: str, length: int = 120) -> str:
    """抓一段代表性文本：取前两行非空内容拼起来，锚点更好认。"""
    try:
        text = io.open(path, encoding="utf-8", errors="replace").read(4000)
    except OSError:
        return ""
    picked = [line.strip() for line in text.splitlines() if line.strip()][:2]
    return " / ".join(picked)[:length]


def yushang_git(root: str, *args, timeout: int = 8):
    try:
        done = subprocess.run(
            ["git"] + list(args), cwd=root, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if done.returncode != 0:
        return ""
    return done.stdout.decode("utf-8", "replace").strip()


def yushang_git_blob(root: str, path: str) -> str:
    """已提交文件在 HEAD 里的 blob sha；未跟踪/已删除返回空。"""
    return yushang_git(root, "rev-parse", "HEAD:" + path.replace("\\", "/"))


def yushang_git_rename_from(root: str, path: str) -> str:
    """顺着 git 历史找改名：返回新路径或空串。"""
    out = yushang_git(root, "log", "--follow", "--diff-filter=R", "-M",
                      "--name-status", "--format=", "--", path)
    best = ""
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and parts[0].startswith("R"):
            best = parts[2].strip()
    return best


def yushang_git_find_blob(root: str, blob: str) -> str:
    """全历史里找这个 blob 现在落在哪个路径（git >= 2.17）。"""
    if not blob:
        return ""
    out = yushang_git(root, "log", "--all", "--find-object=" + blob,
                      "--name-only", "--format=", "-n", "20")
    for line in out.splitlines():
        candidate = line.strip()
        if candidate and os.path.exists(os.path.join(root, candidate)):
            return candidate
    return ""


def yushang_file_grep(root: str, snippet: str, limit_files: int = 4000):
    """按内容找回被改名且 git 认不出的文件：返回候选路径或空串。"""
    snippet = (snippet or "").strip()
    if len(snippet) < 8:
        return ""
    needle = snippet[:60]
    seen = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in
                       (".git", "node_modules", "__pycache__", ".venv", "dist", "build")]
        for fn in filenames:
            seen += 1
            if seen > limit_files:
                return ""
            full = os.path.join(dirpath, fn)
            try:
                if os.path.getsize(full) > 400_000:
                    continue
                text = io.open(full, encoding="utf-8", errors="replace").read()
            except OSError:
                continue
            if needle in text:
                return os.path.relpath(full, root).replace("\\", "/")
    return ""


def yushang_link_file(conn, node_id: str, path: str, root: str = ".",
                      created_by: str = "human") -> str:
    core = _core()
    core.yushang_row(conn, node_id)
    rel = path.replace("\\", "/")
    full = os.path.join(root, rel) if not os.path.isabs(path) else path
    if not os.path.exists(full):
        raise core.YushangAriError(
            "file not found: %s（关联要先能读到文件，才能给它记指纹）" % rel)
    sha = yushang_file_sha(full)
    snippet = yushang_file_snippet(full)
    blob = yushang_git_blob(root, rel)
    with core.yushang_tx(conn):
        conn.execute(
            "INSERT INTO yushang_node_files(node_id, path, blob, sha, snippet, state, note, "
            "created_at, checked_at) VALUES(?,?,?,?,?,'ok','',?,?) "
            "ON CONFLICT(node_id, path) DO UPDATE SET sha=?, blob=?, snippet=?, state='ok', "
            "note='', checked_at=?",
            (node_id, rel, blob, sha, snippet, core.yushang_now(), core.yushang_now(),
             sha, blob, snippet, core.yushang_now()),
        )
        core.yushang_event(conn, node_id, "link_file",
                           {"path": rel, "sha": sha[:12]}, created_by)
    return "linked %s -> %s  (%s)" % (node_id, rel, sha[:12])


def yushang_resolve_file(conn, row, root: str = "."):
    """就地重新解析一条关联，返回 (state, note, new_path_or_empty)。"""
    path, sha, blob, snippet = row["path"], row["sha"], row["blob"], row["snippet"]
    full = os.path.join(root, path)
    if os.path.exists(full):
        now_sha = yushang_file_sha(full)
        if now_sha == sha:
            return "ok", "", ""
        # 内容变了：链接保留；看锚点还在不在（snippet 可能是多行拼接，逐行看）
        body = io.open(full, encoding="utf-8", errors="replace").read()
        parts = [part.strip() for part in (snippet or "").split(" / ") if len(part.strip()) >= 6]
        anchor = ("锚点仍在" if any(part in body for part in parts)
                  else "锚点已不在，建议重新 link")
        return "modified", anchor, ""
    # 路径没了：先当改名处理
    moved = yushang_git_rename_from(root, path) or yushang_git_find_blob(root, blob)
    if moved and os.path.exists(os.path.join(root, moved)):
        return "moved", "git 认出改名", moved
    guessed = yushang_file_grep(root, snippet)
    if guessed:
        return "moved", "按内容找回（git 没认出来，可能是未提交的改名）", guessed
    return "missing", "文件已不在仓库里；blob=%s，可用 git show <commit>:%s 取回" % (
        blob[:12] or "-", path), ""


def yushang_check_files(conn, root: str = ".", node_id: str = "") -> str:
    """体检所有关联：只更新 state 与路径，不删任何一行。"""
    core = _core()
    where = " WHERE node_id=?" if node_id else ""
    args = (node_id,) if node_id else ()
    rows = conn.execute("SELECT * FROM yushang_node_files" + where + " ORDER BY node_id, path",
                        args).fetchall()
    if not rows:
        return "no file links" + (" for %s" % node_id if node_id else "")
    counts = {}
    moved_lines = []
    with core.yushang_tx(conn):
        for row in rows:
            state, note, new_path = yushang_resolve_file(conn, row, root)
            counts[state] = counts.get(state, 0) + 1
            if state == "moved" and new_path:
                full = os.path.join(root, new_path)
                conn.execute(
                    "UPDATE yushang_node_files SET path=?, sha=?, blob=?, snippet=?, state=?, "
                    "note=?, checked_at=? WHERE node_id=? AND path=?",
                    (new_path, yushang_file_sha(full), yushang_git_blob(root, new_path),
                     yushang_file_snippet(full), state, note, core.yushang_now(),
                     row["node_id"], row["path"]),
                )
                moved_lines.append("%s: %s -> %s" % (row["node_id"], row["path"], new_path))
                core.yushang_event(conn, row["node_id"], "file_moved",
                                   {"from": row["path"], "to": new_path}, "human")
            else:
                conn.execute(
                    "UPDATE yushang_node_files SET state=?, note=?, checked_at=? "
                    "WHERE node_id=? AND path=?",
                    (state, note, core.yushang_now(), row["node_id"], row["path"]),
                )
    lines = ["== check =="]
    for key in ("ok", "modified", "moved", "missing"):
        if counts.get(key):
            lines.append("%-9s %d" % (key, counts[key]))
    lines.extend(moved_lines[:10])
    return "\n".join(lines)


def yushang_render_files(conn, node_id: str = "") -> str:
    where = " WHERE node_id=?" if node_id else ""
    args = (node_id,) if node_id else ()
    rows = conn.execute(
        "SELECT * FROM yushang_node_files" + where + " ORDER BY node_id, path", args).fetchall()
    if not rows:
        return "no linked files" + (" for %s" % node_id if node_id else "")
    lines = ["== files ==" + ("  node=%s" % node_id if node_id else "")]
    for r in rows:
        lines.append("%-8s %-6s %-40s %s" % (
            r["node_id"], r["state"], r["path"], r["note"][:48]))
    return "\n".join(lines)


def _core():
    from . import core
    return core
