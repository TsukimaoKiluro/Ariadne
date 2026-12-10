#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""发行方工具：生成密钥、签发授权、验证授权。**不要把这个脚本和私钥提交到仓库。**

用法：
    python tools/issue_license.py --init                     # 生成密钥对，打印公钥常量
    python tools/issue_license.py --issue "某某公司" --seats 5 --days 365
    python tools/issue_license.py --verify license.json

私钥写在 ~/.ariadne/issuer.json（0600）。丢了就换一对新密钥重签，
旧授权会全部失效——所以生成后先备份一份离线。
"""

import json
import os
import stat
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ari import licensing  # noqa: E402

KEY_FILE = licensing.YUSHANG_HOME / "issuer.json"


def load_key():
    if not KEY_FILE.exists():
        raise SystemExit("还没有私钥：先跑 --init")
    return json.loads(KEY_FILE.read_text(encoding="utf-8"))


def save_key(key):
    licensing.YUSHANG_HOME.mkdir(parents=True, exist_ok=True)
    KEY_FILE.write_text(json.dumps(key), encoding="utf-8")
    try:
        os.chmod(KEY_FILE, stat.S_IRUSR | stat.S_IWUSR)
    except Exception:
        pass


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0

    if argv[0] == "--init":
        bits = int(argv[1]) if len(argv) > 1 else 2048
        key = licensing.yushang_keygen(bits)
        save_key(key)
        print("私钥已写入：%s（%d 位）" % (KEY_FILE, bits))
        print("把它备份到离线介质，然后把这个公钥写进 ari/licensing.py 的 YUSHANG_PUBLIC_KEY：")
        print()
        print('    "n": int("%x", 16),' % key["n"])
        print('    "e": %d,' % key["e"])
        return 0

    if argv[0] == "--issue":
        key = load_key()
        holder = argv[1] if len(argv) > 1 else "未命名"
        seats, days, kind = 1, 365, "commercial"
        index = 2
        while index < len(argv):
            item = argv[index]
            if item == "--seats" and index + 1 < len(argv):
                seats = int(argv[index + 1]); index += 2
            elif item == "--days" and index + 1 < len(argv):
                days = int(argv[index + 1]); index += 2
            elif item == "--kind" and index + 1 < len(argv):
                kind = argv[index + 1]; index += 2
            else:
                index += 1
        doc = licensing.yushang_issue(kind, holder, key, seats, days)
        slug = "".join(ch for ch in holder if ch.isalnum() or ch in "-_")[:40] or "license"
        out = Path("license-%s.json" % slug)
        out.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        print("已签发：%s" % out.resolve())
        print("持有者 %s / 席位 %d / 有效期 %d 天 / 类型 %s" % (holder, seats, days, kind))
        return 0

    if argv[0] == "--verify":
        path = argv[1] if len(argv) > 1 else "license.json"
        payload = licensing.yushang_load_text(Path(path).read_text(encoding="utf-8"))
        print("验签通过：%s / %s / 到期 %s" % (
            licensing.YUSHANG_KINDS[payload["kind"]], payload["holder"],
            licensing.time.strftime("%Y-%m-%d", licensing.time.localtime(int(payload["expires"])))))
        return 0

    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
