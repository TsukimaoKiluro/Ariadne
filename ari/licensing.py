#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""离线授权：个人免费、商业付费。

设计取舍（重要）：**不联网校验**。一个本地 CLI 要联网就得有服务器、要处理断网、
还要考虑隐私；所以用非对称签名做离线校验：

  发行方（你）用私钥签一张 license 文件（JSON），私钥只在你机器上，不进仓库；
  用户机器上只带公钥，`ari license activate` 存进 ~/.ariadne/license.json；
  任何地方校验都只是本地验签 + 看字段，不发请求、不收集信息。

签名用 RSA-2048 + SHA-256 + PKCS#1 v1.5 填充，纯标准库（pow + hashlib）。
不引第三方依赖，也不依赖 openssl 二进制。安全性足够做「商业授权」这种场景：
伪造需要分解模数或拿到私钥，而私钥不发布。
"""

import base64
import hashlib
import json
import os
import secrets
import sys
import time
from pathlib import Path

YUSHANG_HOME = Path(os.environ.get("ARIADNE_HOME") or (Path.home() / ".ariadne"))
YUSHANG_LICENSE_FILE = YUSHANG_HOME / "license.json"

# 发行方公钥（换成你自己 issue_license.py --init 生成的 n / e）
YUSHANG_PUBLIC_KEY = {
    "n": int(
             "a78ed677a0221569ed38c7420245ea845ce5d452cd33cfb62400069dc71dba86"
             "1f0e33e36e5d17e961429c4648e74334dbac63402752f20a705339e675a09a45"
             "39f8bf578d02674ee743a2973d5dc78bc385295e3482491e2977086d80cb0296"
             "a5eadc5ea9357442ea12d746de6bbba3b98447afa6abc8966dd0e3dec54bc3aa"
             "6786e0a565cccdd7458e74be42b337df57d84944490ab9c4ab7c6bba2ac6118a"
             "a11446d6ee86374ab01844709a13d779b381951d0e1ad26bce1e09c6b4fa90b2"
             "a087f5204ef2c14be4d38cb4e2589f68ac6026bdb01e2735bbf8ce2a705ee25f"
             "02617ce01cd4042f14ef65075bf95a4b74c9e38ad56d22bd60bfa413d5bc3851", 16),
    "e": 65537,
}

YUSHANG_SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")
YUSHANG_KINDS = {"personal": "个人使用（免费）", "commercial": "商业使用（已付费）"}


class YushangLicenseError(Exception):
    """授权文件不合法：语法错、验签失败、过期、类型未知。"""


# ---------------- RSA（仅签名/验签所需的那一小部分） ----------------

def yushang_is_probable_prime(value: int, rounds: int = 24) -> bool:
    if value < 2:
        return False
    for small in (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37):
        if value % small == 0:
            return value == small
    d = value - 1
    shift = 0
    while d % 2 == 0:
        d //= 2
        shift += 1
    for _ in range(rounds):
        base = secrets.randbelow(value - 3) + 2
        x = pow(base, d, value)
        if x in (1, value - 1):
            continue
        for _ in range(shift - 1):
            x = pow(x, 2, value)
            if x == value - 1:
                break
        else:
            return False
    return True


def _prime(bits: int) -> int:
    while True:
        candidate = secrets.randbits(bits) | (1 << (bits - 1)) | 1
        if yushang_is_probable_prime(candidate):
            return candidate


def yushang_keygen(bits: int = 2048) -> dict:
    """生成一对密钥。私钥留在发行方机器上，公钥写进代码。"""
    e = 65537
    while True:
        p = _prime(bits // 2)
        q = _prime(bits // 2)
        if p == q:
            continue
        phi = (p - 1) * (q - 1)
        if phi % e == 0:
            continue
        break
    n = p * q
    d = pow(e, -1, phi)
    return {"n": n, "e": e, "d": d, "bits": bits}


def _emsa_pkcs1_v15(message: bytes, modulus_bits: int) -> bytes:
    digest = hashlib.sha256(message).digest()
    body = YUSHANG_SHA256_DIGEST_INFO + digest
    size = (modulus_bits + 7) // 8
    padding_length = size - len(body) - 3
    if padding_length < 8:
        raise YushangLicenseError("密钥太短，装不下 SHA-256 填充")
    return b"\x00\x01" + b"\xff" * padding_length + b"\x00" + body


def yushang_sign(payload: dict, private_key: dict) -> str:
    """给授权字段签名，返回 base64 签名字符串。"""
    message = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")).encode("utf-8")
    encoded = _emsa_pkcs1_v15(message, private_key["bits"])
    signature = pow(int.from_bytes(encoded, "big"), private_key["d"], private_key["n"])
    return base64.b64encode(signature.to_bytes((private_key["bits"] + 7) // 8, "big")).decode("ascii")


def yushang_verify(payload: dict, signature_b64: str, public_key: dict = None) -> bool:
    key = public_key or YUSHANG_PUBLIC_KEY
    if not key.get("n"):
        raise YushangLicenseError("发行方公钥还没写进代码（tools/issue_license.py --init）")
    bits = key["n"].bit_length()
    size = (bits + 7) // 8
    try:
        signature = int.from_bytes(base64.b64decode(signature_b64), "big")
    except Exception:
        raise YushangLicenseError("签名不是合法 base64")
    if signature >= key["n"]:
        raise YushangLicenseError("签名数值越界")
    recovered = pow(signature, key["e"], key["n"]).to_bytes(size, "big")
    message = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")).encode("utf-8")
    return recovered == _emsa_pkcs1_v15(message, bits)


# ---------------- 授权文件 ----------------

YUSHANG_LICENSE_FIELDS = ("kind", "holder", "seats", "issued", "expires")


def yushang_issue(kind: str, holder: str, private_key: dict, seats: int = 1,
                  days: int = 3650) -> dict:
    if kind not in YUSHANG_KINDS:
        raise YushangLicenseError("kind 只能是 %s" % "/".join(YUSHANG_KINDS))
    now = int(time.time())
    payload = {
        "kind": kind,
        "holder": holder,
        "seats": int(seats),
        "issued": now,
        "expires": now + int(days) * 86400,
    }
    return {"license": payload, "sig": yushang_sign(payload, private_key)}


def yushang_load_text(text: str, public_key: dict = None) -> dict:
    try:
        data = json.loads(text)
    except Exception:
        raise YushangLicenseError("不是 JSON")
    payload = data.get("license")
    signature = data.get("sig") or ""
    if not isinstance(payload, dict):
        raise YushangLicenseError("缺 license 字段")
    missing = [name for name in ("kind", "holder", "expires") if name not in payload]
    if missing:
        raise YushangLicenseError("缺字段：%s" % ", ".join(missing))
    # 只对已知字段验签：多出来的字段不影响判定，也不会被当成授权
    signed = {name: payload[name] for name in YUSHANG_LICENSE_FIELDS if name in payload}
    if not yushang_verify(signed, signature, public_key):
        raise YushangLicenseError("签名不对（文件被改过，或者不是这个发行方签的）")
    if payload["kind"] not in YUSHANG_KINDS:
        raise YushangLicenseError("kind 未知：%s" % payload["kind"])
    if int(payload.get("expires") or 0) < int(time.time()):
        raise YushangLicenseError("授权已过期：%s" % time.strftime(
            "%Y-%m-%d", time.localtime(int(payload["expires"]))))
    return payload


def yushang_activate(path: str, public_key: dict = None) -> dict:
    text = Path(path).read_text(encoding="utf-8")
    payload = yushang_load_text(text, public_key)
    YUSHANG_HOME.mkdir(parents=True, exist_ok=True)
    YUSHANG_LICENSE_FILE.write_text(text, encoding="utf-8")
    return payload


def yushang_current(public_key: dict = None):
    """返回当前生效的授权；没有就返回 None（按个人免费对待）。"""
    if not YUSHANG_LICENSE_FILE.exists():
        return None
    try:
        return yushang_load_text(YUSHANG_LICENSE_FILE.read_text(encoding="utf-8"), public_key)
    except YushangLicenseError:
        return None


def yushang_render_status(public_key: dict = None) -> str:
    payload = yushang_current(public_key)
    if payload is None:
        if YUSHANG_LICENSE_FILE.exists():
            return ("授权：文件存在但无效（签名/过期）\n按个人使用对待；商业使用需要有效授权。\n"
                    "文件：%s" % YUSHANG_LICENSE_FILE)
        return ("授权：未激活 —— 按个人使用（免费）\n"
                "商业使用请购买授权后 ari license activate <文件>\n"
                "状态文件：%s" % YUSHANG_LICENSE_FILE)
    return "\n".join([
        "授权：%s" % YUSHANG_KINDS[payload["kind"]],
        "持有者：%s" % payload["holder"],
        "席位：%s" % payload.get("seats", 1),
        "签发：%s" % time.strftime("%Y-%m-%d", time.localtime(int(payload["issued"]))),
        "到期：%s" % time.strftime("%Y-%m-%d", time.localtime(int(payload["expires"]))),
    ])


def yushang_assert_commercial_allowed() -> bool:
    """历史遗留的商业闸。项目已改为 MIT：商业使用免费，这里永远放行。

    原来的实现：

    CI 里可以设 YUSHANG_LICENSE_REQUIRED=1 强制检查；
    日常个人使用根本不会走到这里。
    """
    return True
    payload = yushang_current()
    if payload is not None and payload["kind"] in ("personal", "commercial"):
        return True
    if os.environ.get("YUSHANG_LICENSE_REQUIRED") == "1":
        sys.stderr.write("需要 Aridade 商业授权：ari license activate <文件>\n")
        return False
    return True
