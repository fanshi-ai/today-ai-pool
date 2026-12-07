# -*- coding: utf-8 -*-
"""面板额度状态复位测试（P0-3 的回归）。

不创建 Tk 窗口：用 object.__new__ 拿到实例再喂桩，
这样 CI 里不需要桌面环境也能验证「失败后必须复位」。
"""
import os
import sys
import time
import unittest
from unittest import mock

TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
sys.path.insert(0, TOOLS)

import panel  # noqa: E402


def make_panel():
    p = object.__new__(panel.Panel)
    p.busy = False
    p.fetching = False
    p.fetch_started = 0.0
    p.force_quota = False
    p.said = []
    p.say = lambda msg, color=None: p.said.append(msg)
    p.refresh = lambda: None
    return p


class TestDoneQuota(unittest.TestCase):
    def test_failure_resets_flags(self):
        p = make_panel()
        p.fetching = True
        p.force_quota = True

        with mock.patch.object(panel, "load_data", return_value={}):
            p.done_quota("acc-01", {"ok": False, "kind": "timeout",
                                    "error": "网络超时"})

        self.assertFalse(p.fetching)
        self.assertFalse(p.force_quota)
        self.assertIn("网络超时", p.said[-1])

    def test_failure_keeps_old_data(self):
        p = make_panel()
        p.fetching = True
        old = {"acc-01": {"quota": 82, "quotaFetchedAt": time.time() - 300}}

        with mock.patch.object(panel, "load_data", return_value=old), \
             mock.patch.object(panel, "save_data") as save:
            p.done_quota("acc-01", {"ok": False, "kind": "server", "error": "服务端异常"})

        save.assert_not_called()
        self.assertEqual(old["acc-01"]["quota"], 82)
        self.assertIn("上次成功", p.said[-1])

    def test_failure_mentions_retry(self):
        p = make_panel()
        p.fetching = True
        with mock.patch.object(panel, "load_data", return_value={}):
            p.done_quota("acc-01", {"ok": False, "error": "x"})
        self.assertIn("刷新", p.said[-1])


class TestMaybeFetchQuota(unittest.TestCase):
    def test_exception_in_reader_resets_fetching(self):
        p = make_panel()
        p.after = lambda delay, fn: fn()

        with mock.patch.object(panel.snap, "load_state", return_value={"active": "acc-01"}), \
             mock.patch.object(panel, "load_data", return_value={}), \
             mock.patch.object(panel.quota_reader, "read_quota",
                               side_effect=RuntimeError("boom")):
            p.maybe_fetch_quota()
            # 等后台线程跑完
            for _ in range(100):
                if not p.fetching:
                    break
                time.sleep(0.02)

        self.assertFalse(p.fetching, "read_quota 抛错后 fetching 必须复位")
        self.assertIn("失败", p.said[-1])

    def test_cooldown_blocks_second_call(self):
        p = make_panel()
        calls = []

        def fake_read(*a, **k):
            calls.append(1)
            return {"ok": False, "error": "x"}

        p.after = lambda delay, fn: fn()
        data = {"acc-01": {"quotaFetchedAt": time.time()}}

        with mock.patch.object(panel.snap, "load_state", return_value={"active": "acc-01"}), \
             mock.patch.object(panel, "load_data", return_value=data), \
             mock.patch.object(panel.quota_reader, "read_quota", side_effect=fake_read):
            p.maybe_fetch_quota()   # 60 秒内，应直接返回
        self.assertEqual(calls, [])

    def test_manual_refresh_bypasses_cooldown(self):
        p = make_panel()
        p.after = lambda delay, fn: fn()
        calls = []

        def fake_read(*a, **k):
            calls.append(1)
            return {"ok": False, "error": "x"}

        with mock.patch.object(panel.snap, "load_state", return_value={"active": "acc-01"}), \
             mock.patch.object(panel, "load_data",
                               return_value={"acc-01": {"quotaFetchedAt": time.time()}}), \
             mock.patch.object(panel.quota_reader, "read_quota", side_effect=fake_read):
            p.refresh = lambda: p.maybe_fetch_quota()   # 真实 refresh 里就会走到这里
            p.manual_refresh()      # 点刷新 = 强制重读
            for _ in range(100):
                if calls or not p.fetching:
                    break
                time.sleep(0.02)

        self.assertEqual(len(calls), 1)

    def test_watchdog_unsticks_dead_thread(self):
        p = make_panel()
        p.fetching = True
        p.fetch_started = time.time() - 999   # 假装线程挂了两分钟

        with mock.patch.object(panel.snap, "load_state", return_value={"active": "acc-01"}), \
             mock.patch.object(panel, "load_data", return_value={}), \
             mock.patch.object(panel.quota_reader, "read_quota",
                              return_value={"ok": True, "remainingPercent": 1, "items": []}), \
             mock.patch.object(panel, "save_data"):
            p.after = lambda delay, fn: fn()
            p.maybe_fetch_quota()
            for _ in range(100):
                if not p.fetching:
                    break
                time.sleep(0.02)

        self.assertFalse(p.fetching, "看门狗应把卡住的 fetching 放开")


if __name__ == "__main__":
    unittest.main()
