#!/usr/bin/env python
"""提交前的租约审计（硬性规定的一条腿）。

git 只允许提交"被某个租约覆盖"的文件：租约来自账本 yushang_leases，
按目录前缀覆盖子路径。没有租约就拒绝提交，并把缺口逐条列出来。
退出码：0 放行，1 拒绝。

用法：python check_leases.py <workspace>
环境变量：YUSHANG_LEASE_ENFORCE=off 时整体跳过（应急用）。
"""

import os
import sqlite3
import subprocess
import sys


def yushang_norm(path):
    return str(path).replace("\\", "/").rstrip("/").lower()


def yushang_rel(path, workspace):
    key = yushang_norm(path)
    root = yushang_norm(workspace)
    if key == root:
        return ""
    if key.startswith(root + "/"):
        return key[len(root) + 1:]
    return key  # 已经是相对路径


def yushang_staged(workspace):
    try:
        out = subprocess.run(
            ["git", "diff", "--cached", "--name-only", "-z"],
            cwd=workspace, capture_output=True, check=True).stdout
    except subprocess.CalledProcessError:
        return []
    return [item for item in out.decode("utf-8", "replace").split("\0") if item.strip()]


def yushang_leases(workspace):
    db = os.path.join(workspace, ".ariadne", "ledger.db")
    if not os.path.exists(db):
        return []
    conn = sqlite3.connect("file:%s?mode=ro" % yushang_norm(db), uri=True, timeout=5)
    try:
        rows = conn.execute("SELECT path, model FROM yushang_leases").fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        conn.close()
    result = []
    for path, model in rows:
        rel = yushang_rel(path, workspace).strip("/")
        # "." 或工作区根 → 视为覆盖整个工作区（空串表示通配）
        if rel in (".", ""):
            rel = ""
        result.append((rel, model or "?"))
    return result


def main(argv):
    if os.environ.get("YUSHANG_LEASE_ENFORCE", "").lower() == "off":
        print("[lease] YUSHANG_LEASE_ENFORCE=off：跳过提交前审计")
        return 0
    workspace = os.path.abspath(argv[1] if len(argv) > 1 else ".")
    staged = yushang_staged(workspace)
    if not staged:
        return 0

    leases = yushang_leases(workspace)
    uncovered = []
    for item in staged:
        key = yushang_norm(item)
        hit = None
        for path, model in leases:
            if path == "":                     # 工作区级租约：覆盖全部文件
                hit = (path or ".", model)
                break
            if key == path or key.startswith(path.rstrip("/") + "/"):
                hit = (path, model)
                break
        if hit is None:
            uncovered.append(item)

    if not uncovered:
        print("[lease] 提交放行：%d 个文件都被租约覆盖（%d 条租约）" % (len(staged), len(leases)))
        return 0

    print("[lease] 拒绝提交：下面 %d 个文件没有任何租约覆盖" % len(uncovered), file=sys.stderr)
    for item in uncovered[:20]:
        print("  - " + item, file=sys.stderr)
    if len(uncovered) > 20:
        print("  ...共 %d 个" % len(uncovered), file=sys.stderr)
    print("", file=sys.stderr)
    print("先申请：ari lease <path> --model <agent>", file=sys.stderr)
    print("确认已覆盖：ari leases", file=sys.stderr)
    print("应急跳过：YUSHANG_LEASE_ENFORCE=off git commit ...", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
