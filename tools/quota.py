# -*- coding: utf-8 -*-
"""读额度：从本地登录凭证里取出 accessToken，调官方只读接口 GET /v1/pricing/status。

白帽说明
--------
* 只读自己账号的用量，不修改任何服务端数据，不做刷新、不绕过校验。
* 凭证只在本机内存里解密使用，不落盘、不上传、不写日志。
* 用途仅为在自己的面板上显示「我自己的号还剩多少额度」。

技术要点
--------
凭证文件 `account-credentials.slot-*` 是 Chromium 的 `v10` 格式：
    b"v10" + nonce(12) + AES-256-GCM(ciphertext + tag)
密钥来自 `Local State` 的 `os_crypt.encrypted_key`（DPAPI 包裹，去掉 "DPAPI" 前缀后解）。
"""
import base64
import json
import os
import sys
import time

import requests
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import snapshot as snap  # noqa: E402

API = "https://api.today.ai/v1/pricing/status"
HEADERS = {
    "Accept": "application/json",
    "x-client-platform": "desktop",
    "x-app-version": "1.29.1",
}


# ---------- 解密链路 ----------
def chromium_key():
    """从 Local State 取 Chromium 主密钥（DPAPI 保护）。"""
    ls = os.path.join(os.environ["APPDATA"], "Today", "Local State")
    data = json.load(open(ls, encoding="utf-8"))
    blob = base64.b64decode(data["os_crypt"]["encrypted_key"])
    if blob[:5] != b"DPAPI":
        raise ValueError("Local State 的密钥不是 DPAPI 包裹，无法解")
    return snap.dpapi_unprotect(blob[5:])


def decrypt_v10(key, data):
    if data[:3] != b"v10":
        raise ValueError("不是 v10 格式")
    return AESGCM(key).decrypt(data[3:15], data[15:], None)


def credentials_from_live(key):
    """当前登录账号的凭证（读 head 里指向的最新槽）。"""
    ud = os.path.join(os.environ["APPDATA"], "Today")
    best = None
    for name in ("account-credentials.slot-a", "account-credentials.slot-b"):
        p = os.path.join(ud, name)
        if not os.path.isfile(p):
            continue
        try:
            obj = json.loads(decrypt_v10(key, open(p, "rb").read()))
        except Exception:
            continue
        if best is None or obj.get("generation", 0) > best.get("generation", 0):
            best = obj
    return best


def credentials_from_snapshot(key, name):
    """从快照里取凭证（用于非当前账号）。注意：token 可能已被客户端刷新作废。"""
    import io
    import zipfile
    path = os.path.join(snap.STORE, name + ".snap")
    if not os.path.isfile(path):
        return None
    plain = snap.dpapi_unprotect(open(path, "rb").read())
    zf = zipfile.ZipFile(io.BytesIO(plain))
    best = None
    for n in ("account-credentials.slot-a", "account-credentials.slot-b"):
        try:
            obj = json.loads(decrypt_v10(key, zf.read(n)))
        except Exception:
            continue
        if best is None or obj.get("generation", 0) > best.get("generation", 0):
            best = obj
    return best


# ---------- 接口 ----------
# 失败一律返回 {"ok": False, "kind": ..., "error": 中文说明}
# kind 给面板用来决定提示措辞：timeout / network / auth / rate / server / parse / cred / key / crash
def _fail(kind, msg):
    return {"ok": False, "kind": kind, "error": msg}


def fetch(token):
    try:
        r = requests.get(API, headers={**HEADERS, "Authorization": "Bearer " + token}, timeout=20)
    except requests.Timeout:
        return _fail("timeout", "网络超时（20 秒无响应），检查代理或网络")
    except requests.RequestException as e:
        return _fail("network", f"网络不通（{type(e).__name__}），检查代理或网络")
    except Exception as e:  # noqa: BLE001
        # 代理库、证书库等抛出的非 requests 异常也要兜住，否则面板线程会被打死
        return _fail("crash", f"请求异常（{type(e).__name__}: {e}）")

    if r.status_code == 401:
        return _fail("auth", "登录凭证已过期（401），重新登录这个号并重存快照")
    if r.status_code == 403:
        return _fail("auth", "无权限（403），该账号可能已被限制")
    if r.status_code == 429:
        return _fail("rate", "请求过于频繁（429），过一会儿再试")
    if 500 <= r.status_code < 600:
        return _fail("server", f"服务端异常（HTTP {r.status_code}），稍后重试")
    if r.status_code != 200:
        return _fail("server", f"接口返回异常（HTTP {r.status_code}）")

    try:
        st = (r.json().get("data") or {}).get("status") or {}
    except Exception:  # noqa: BLE001
        return _fail("parse", "返回内容不是合法 JSON，可能被代理/网关拦截")

    usage = st.get("usage") or {}
    items = (usage.get("breakdown") or {}).get("items") or []
    return {
        "ok": True,
        "plan": st.get("plan"),
        "serviceState": st.get("serviceState"),
        "remainingPercent": usage.get("remainingPercent"),
        "usedPercent": usage.get("progress"),
        "resetAt": usage.get("resetAt"),
        "subtitle": (st.get("display") or {}).get("subtitle"),
        "items": [
            {
                "key": it.get("key"),
                "title": (it.get("display") or {}).get("title"),
                "usedPercent": it.get("usedPercent"),
            }
            for it in items
        ],
    }


def read_quota(snapshot_name=None, use_live=True):
    """snapshot_name=None 表示读当前登录账号；否则读指定快照。

    不向外抛异常：任何环节出错都返回 {"ok": False, "kind", "error"}，
    免得面板线程里一个 throw 就把刷新能力锁死。
    """
    try:
        key = chromium_key()
    except Exception as e:  # noqa: BLE001
        return _fail("key", f"读取本机密钥失败（{type(e).__name__}），换机器/换用户后需要重新登录取快照")

    try:
        cred = None
        if snapshot_name is None and use_live:
            cred = credentials_from_live(key)
        if cred is None:
            cred = credentials_from_snapshot(key, snapshot_name or "")
    except Exception as e:  # noqa: BLE001
        return _fail("cred", f"解密本地凭证失败（{type(e).__name__}）")

    if not cred or "record" not in cred:
        return _fail("cred", "没有可用的本地凭证（客户端未登录，或该号还没存快照）")

    rec = cred["record"]
    token = rec.get("accessToken")
    if not token:
        return _fail("cred", "凭证里没有 accessToken，重新登录该号并重存快照")

    try:
        out = fetch(token)
    except Exception as e:  # noqa: BLE001
        return _fail("crash", f"读取额度异常（{type(e).__name__}: {e}）")

    # 收尾这段也要包：凭证记录本身畸形时（expiresAt 不是数字、user 不是 dict、
    # 时间戳越界）同样会抛，不能让它们穿出 read_quota 打破"对外永不抛"的承诺。
    try:
        exp = rec.get("accessTokenExpiresAt", 0) / 1000
        out["email"] = rec.get("user", {}).get("email", "")
        out["expiresAt"] = (
            time.strftime("%Y-%m-%d %H:%M", time.localtime(exp)) if exp else ""
        )
    except Exception as e:  # noqa: BLE001
        return _fail("crash", f"凭证记录字段异常（{type(e).__name__}: {e}），建议重新登录该号并重存快照")
    return out


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else None
    r = read_quota(target)
    if not r.get("ok"):
        print("✗", r.get("error"))
        sys.exit(1)
    print(f"套餐 {r['plan']}   剩余 {r['remainingPercent']}%   已用 {r['usedPercent']}%")
    print(f"重置 {r['resetAt']}   服务状态 {r['serviceState']}")
    for it in r["items"]:
        print(f"  {it['title'] or it['key']:<12} {it['usedPercent']}%")
