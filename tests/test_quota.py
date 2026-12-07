# -*- coding: utf-8 -*-
"""额度读取的异常分类测试（P0-3 的回归）。

不打真网络：全部用假的 HTTP 响应，验证「哪类错误 → 哪种 kind」。
"""
import os
import sys
import unittest
from unittest import mock

import requests

TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
sys.path.insert(0, TOOLS)

import quota  # noqa: E402


class FakeResp:
    def __init__(self, code, payload=None, raw=None):
        self.status_code = code
        self._payload = payload
        self._raw = raw

    def json(self):
        if self._raw is not None:
            raise ValueError(self._raw)
        return self._payload


OK_BODY = {
    "data": {
        "status": {
            "plan": "free",
            "serviceState": "active",
            "display": {"subtitle": "Resets 2026.12.14"},
            "usage": {
                "remainingPercent": 82,
                "progress": 18,
                "resetAt": "2026-12-14T06:42:11.234Z",
                "breakdown": {"items": [
                    {"key": "complex_tasks", "display": {"title": "Complex tasks"},
                     "usedPercent": 0},
                ]},
            },
        }
    }
}


class TestFetchErrorKinds(unittest.TestCase):
    def call(self, resp=None, exc=None):
        with mock.patch.object(quota.requests, "get") as g:
            if exc:
                g.side_effect = exc
            else:
                g.return_value = resp
            return quota.fetch("tok")

    def test_ok(self):
        r = self.call(FakeResp(200, OK_BODY))
        self.assertTrue(r["ok"])
        self.assertEqual(r["remainingPercent"], 82)

    def test_401_is_auth(self):
        self.assertEqual(self.call(FakeResp(401))["kind"], "auth")

    def test_403_is_auth(self):
        self.assertEqual(self.call(FakeResp(403))["kind"], "auth")

    def test_429_is_rate(self):
        self.assertEqual(self.call(FakeResp(429))["kind"], "rate")

    def test_500_is_server(self):
        self.assertEqual(self.call(FakeResp(503))["kind"], "server")

    def test_timeout(self):
        self.assertEqual(self.call(exc=requests.Timeout())["kind"], "timeout")

    def test_connection_error_is_network(self):
        self.assertEqual(self.call(exc=requests.ConnectionError())["kind"], "network")

    def test_bad_json_is_parse(self):
        self.assertEqual(self.call(FakeResp(200, raw="<html>gateway</html>"))["kind"], "parse")

    def test_never_raises(self):
        # 任何意外异常都要被兜住（面板线程里抛出来就会锁死刷新）
        r = self.call(exc=RuntimeError("boom"))
        self.assertFalse(r["ok"])


class TestReadQuotaErrorKinds(unittest.TestCase):
    def test_key_failure(self):
        with mock.patch.object(quota, "chromium_key", side_effect=OSError("no dpapi")):
            r = quota.read_quota(None)
        self.assertFalse(r["ok"])
        self.assertEqual(r["kind"], "key")

    def test_no_credentials(self):
        with mock.patch.object(quota, "chromium_key", return_value=b"k"), \
             mock.patch.object(quota, "credentials_from_live", return_value=None), \
             mock.patch.object(quota, "credentials_from_snapshot", return_value=None):
            r = quota.read_quota(None)
        self.assertEqual(r["kind"], "cred")

    def test_cred_decrypt_failure(self):
        with mock.patch.object(quota, "chromium_key", return_value=b"k"), \
             mock.patch.object(quota, "credentials_from_live",
                               side_effect=ValueError("bad blob")):
            r = quota.read_quota(None)
        self.assertEqual(r["kind"], "cred")

    def test_missing_token(self):
        cred = {"record": {"user": {"email": "a@b.c"}}}
        with mock.patch.object(quota, "chromium_key", return_value=b"k"), \
             mock.patch.object(quota, "credentials_from_live", return_value=cred):
            r = quota.read_quota(None)
        self.assertEqual(r["kind"], "cred")

    def test_fetch_exception_is_crash_not_raise(self):
        cred = {"record": {"accessToken": "tok", "accessTokenExpiresAt": 0,
                           "user": {"email": "a@b.c"}}}
        with mock.patch.object(quota, "chromium_key", return_value=b"k"), \
             mock.patch.object(quota, "credentials_from_live", return_value=cred), \
             mock.patch.object(quota, "fetch", side_effect=RuntimeError("boom")):
            r = quota.read_quota(None)
        self.assertFalse(r["ok"])
        self.assertEqual(r["kind"], "crash")

    # ---- 收尾字段畸形：凭证记录本身坏掉时也不能抛出去（一审返工项 3）----
    def test_bad_expires_at_does_not_raise(self):
        cred = {"record": {"accessToken": "tok", "accessTokenExpiresAt": "not-a-number",
                           "user": {"email": "a@b.c"}}}
        with mock.patch.object(quota, "chromium_key", return_value=b"k"), \
             mock.patch.object(quota, "credentials_from_live", return_value=cred), \
             mock.patch.object(quota, "fetch", return_value={"ok": True}):
            r = quota.read_quota(None)      # 不得抛 TypeError
        self.assertFalse(r["ok"])
        self.assertEqual(r["kind"], "crash")

    def test_bad_user_field_does_not_raise(self):
        cred = {"record": {"accessToken": "tok", "accessTokenExpiresAt": 0,
                           "user": "not-a-dict"}}
        with mock.patch.object(quota, "chromium_key", return_value=b"k"), \
             mock.patch.object(quota, "credentials_from_live", return_value=cred), \
             mock.patch.object(quota, "fetch", return_value={"ok": True}):
            r = quota.read_quota(None)      # 不得抛 AttributeError
        self.assertFalse(r["ok"])
        self.assertEqual(r["kind"], "crash")


if __name__ == "__main__":
    unittest.main()
