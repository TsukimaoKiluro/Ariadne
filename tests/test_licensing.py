"""授权自检：签发→验签→激活→篡改被拒→过期被拒→公钥不匹配被拒。"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

home = tempfile.mkdtemp()
os.environ["ARIADNE_HOME"] = home
os.environ["YUSHANG_LICENSE_FILE"] = os.path.join(home, "license.json")

from ari import licensing  # noqa: E402

ok = 0
bad = 0


def check(name, cond, detail=""):
    global ok, bad
    if cond:
        ok += 1
        print("PASS", name)
    else:
        bad += 1
        print("FAIL", name, detail)


print("== 0. 生成密钥（1024 位，够快且够测）==")
key = licensing.yushang_keygen(1024)
public = {"n": key["n"], "e": key["e"]}
check("密钥可用", key["n"].bit_length() >= 1000, key["n"].bit_length())

print("== 1. 签发 → 验签 ==")
doc = licensing.yushang_issue("commercial", "某公司", key, seats=5, days=30)
text = json.dumps(doc, ensure_ascii=False)
payload = licensing.yushang_load_text(text, public)
check("验签通过", payload["holder"] == "某公司" and payload["seats"] == 5, payload)

print("== 2. 篡改任意字段都过不了 ==")
bad_doc = json.loads(text)
bad_doc["license"]["seats"] = 999
try:
    licensing.yushang_load_text(json.dumps(bad_doc), public)
    check("改席位被拒", False, "没报错")
except licensing.YushangLicenseError as failure:
    check("改席位被拒", "签名" in str(failure), str(failure))

bad_doc = json.loads(text)
bad_doc["sig"] = "AAAA" + bad_doc["sig"][4:]
try:
    licensing.yushang_load_text(json.dumps(bad_doc), public)
    check("改签名被拒", False, "没报错")
except licensing.YushangLicenseError:
    check("改签名被拒", True)

print("== 3. 过期被拒 ==")
expired = licensing.yushang_issue("commercial", "过期公司", key, seats=1, days=-1)
try:
    licensing.yushang_load_text(json.dumps(expired), public)
    check("过期被拒", False, "没报错")
except licensing.YushangLicenseError as failure:
    check("过期被拒", "过期" in str(failure), str(failure))

print("== 4. 别人的私钥签的也过不了 ==")
other = licensing.yushang_keygen(1024)
forged = licensing.yushang_issue("commercial", "冒名公司", other, seats=1, days=30)
try:
    licensing.yushang_load_text(json.dumps(forged), public)
    check("异钥签名被拒", False, "没报错")
except licensing.YushangLicenseError:
    check("异钥签名被拒", True)

print("== 5. 激活与状态 ==")
path = Path(home) / "license.json"
path.write_text(text, encoding="utf-8")
licensing.YUSHANG_LICENSE_FILE = path
payload = licensing.yushang_activate(str(path), public)
check("激活成功", payload["holder"] == "某公司", payload)
licensing.YUSHANG_PUBLIC_KEY = public
status = licensing.yushang_render_status(public)
check("状态显示商业已付费", "商业使用" in status and "某公司" in status, status)
check("闸放行", licensing.yushang_assert_commercial_allowed() is True)

print("== 6. 没有授权时按个人免费放行，但强制检查会拦 ==")
licensing.YUSHANG_LICENSE_FILE = Path(home) / "nope.json"
check("默认放行个人使用", licensing.yushang_assert_commercial_allowed() is True)
os.environ["YUSHANG_LICENSE_REQUIRED"] = "1"
check("强制检查被拦", licensing.yushang_assert_commercial_allowed() is False)
os.environ.pop("YUSHANG_LICENSE_REQUIRED")
check("状态文本说明未激活", "未激活" in licensing.yushang_render_status(public),
      licensing.yushang_render_status(public))

print("\nALL PASS (%d assertions)" % ok if bad == 0 else "\nFAILED %d" % bad)
sys.exit(0 if bad == 0 else 1)
