# -*- coding: utf-8 -*-
"""快照保存/恢复的异常路径测试（P0-1、P0-2 的回归）。

只在 Windows 跑：快照用 DPAPI 加密。
"""
import contextlib
import io
import os
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
sys.path.insert(0, TOOLS)

import snapshot as snap  # noqa: E402


class SnapshotCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = os.path.join(self.tmp.name, "snapshots")
        self.ud = os.path.join(self.tmp.name, "userdata")
        os.makedirs(self.store, exist_ok=True)
        os.makedirs(self.ud, exist_ok=True)
        self.patches = [
            mock.patch.object(snap, "STORE", self.store),
            mock.patch.object(snap, "USER_DATA", self.ud),
            mock.patch.object(snap, "client_running", lambda: False),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def write(self, rel, data=b"x"):
        p = os.path.join(self.ud, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)

    def build_snap(self, name, files):
        """直接构造一个合法的快照（zip + DPAPI），用于测写盘阶段失败。"""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for rel, data in files.items():
                zf.writestr(rel, data)
        enc = snap.dpapi_protect(buf.getvalue())
        with open(os.path.join(self.store, name + ".snap"), "wb") as f:
            f.write(enc)


class TestRestoreFailures(SnapshotCase):
    def test_missing_snapshot_returns_3(self):
        self.assertEqual(snap.cmd_restore("nope", auto_backup=False), 3)

    def test_corrupt_snapshot_returns_5_and_writes_nothing(self):
        snap_path = os.path.join(self.store, "bad.snap")
        with open(snap_path, "wb") as f:
            f.write(b"this is not a dpapi blob")
        self.write("keep.txt", b"untouched")

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = snap.cmd_restore("bad", auto_backup=False)
        out = buf.getvalue()

        self.assertEqual(rc, 5)
        self.assertEqual(os.listdir(self.ud), ["keep.txt"], "损坏快照不应写入任何文件")
        # 返工项 1：rc=5 分支必须打印原快照路径 + 回退指引
        self.assertIn(snap_path, out, "解密失败分支要打印原快照完整路径")
        self.assertIn("回退指引", out, "解密失败分支要打印回退指引")

    def test_unzip_failure_returns_5_and_prints_path(self):
        """DPAPI 解得开、但内容不是 zip：走解压失败分支，同样要打印快照路径。"""
        snap_path = os.path.join(self.store, "badzip.snap")
        with open(snap_path, "wb") as f:
            f.write(snap.dpapi_protect(b"not a zip at all"))
        self.write("keep.txt", b"untouched")

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = snap.cmd_restore("badzip", auto_backup=False)
        out = buf.getvalue()

        self.assertEqual(rc, 5)
        self.assertEqual(os.listdir(self.ud), ["keep.txt"])
        self.assertIn(snap_path, out, "解压失败分支要打印原快照完整路径")
        self.assertIn("回退指引", out, "解压失败分支要打印回退指引")

    def test_valid_zip_roundtrip(self):
        # 用真实会被收集的文件名，否则 collect() 认为没东西可存
        self.write("account-credentials.head", b"hello")
        self.write("Network/Cookies", b"world")
        self.assertEqual(snap.cmd_save("acc-09"), 0)

        os.remove(os.path.join(self.ud, "account-credentials.head"))
        os.remove(os.path.join(self.ud, "Network", "Cookies"))

        self.assertEqual(snap.cmd_restore("acc-09", auto_backup=False), 0)
        with open(os.path.join(self.ud, "account-credentials.head"), "rb") as f:
            self.assertEqual(f.read(), b"hello")
        with open(os.path.join(self.ud, "Network", "Cookies"), "rb") as f:
            self.assertEqual(f.read(), b"world")

    def test_signed_out_tombstone_removed(self):
        self.write("account-credentials.head", b"hello")
        self.assertEqual(snap.cmd_save("acc-09"), 0)
        tomb = os.path.join(self.ud, "account-credentials.signed-out")
        with open(tomb, "w") as f:
            f.write("{}")

        self.assertEqual(snap.cmd_restore("acc-09", auto_backup=False), 0)
        self.assertFalse(os.path.exists(tomb), "恢复后必须清掉登出墓碑")

    def test_write_phase_failure_returns_6_and_keeps_snapshot(self):
        # 造一个目标路径被文件占住的场景：磁盘上的 sub 是文件，快照里要写 sub/x.txt
        self.build_snap("half", {"a.txt": b"1", "sub/x.txt": b"2"})
        with open(os.path.join(self.ud, "sub"), "wb") as f:
            f.write(b"i am a file")

        rc = snap.cmd_restore("half", auto_backup=False)

        self.assertEqual(rc, 6)
        self.assertTrue(os.path.isfile(os.path.join(self.store, "half.snap")),
                        "失败不得覆盖或删除原快照")


class TestSwitchAbort(SnapshotCase):
    """P0-1：回存当前号失败必须中止，不能继续恢复目标号。"""

    def test_abort_when_save_current_fails(self):
        self.build_snap("acc-02", {"a.txt": b"target"})
        state = {"active": "acc-01"}
        restore_spy = mock.Mock(return_value=0)

        with mock.patch.object(snap, "load_state", lambda: dict(state)), \
             mock.patch.object(snap, "save_state", mock.Mock()), \
             mock.patch.object(snap, "cmd_save", return_value=4), \
             mock.patch.object(snap, "cmd_restore", restore_spy), \
             mock.patch.object(snap, "kill_client", return_value=True), \
             mock.patch.object(snap, "record_quota", mock.Mock()), \
             mock.patch.object(snap, "launch_client", mock.Mock()):
            rc = snap.cmd_switch("acc-02")

        self.assertEqual(rc, 5)
        restore_spy.assert_not_called()
        self.assertEqual(state["active"], "acc-01", "中止时不得修改 active")

    def test_abort_when_save_raises(self):
        """cmd_save 直接抛异常（目录只读 / 磁盘满）也必须按回存失败中止。"""
        self.build_snap("acc-02", {"a.txt": b"target"})
        state = {"active": "acc-01"}
        restore_spy = mock.Mock(return_value=0)

        with mock.patch.object(snap, "load_state", lambda: dict(state)), \
             mock.patch.object(snap, "save_state", mock.Mock()), \
             mock.patch.object(snap, "cmd_save", side_effect=PermissionError("denied")), \
             mock.patch.object(snap, "cmd_restore", restore_spy), \
             mock.patch.object(snap, "kill_client", return_value=True), \
             mock.patch.object(snap, "record_quota", mock.Mock()), \
             mock.patch.object(snap, "client_running", return_value=True), \
             mock.patch.object(snap, "launch_client", mock.Mock()):
            rc = snap.cmd_switch("acc-02")

        self.assertEqual(rc, 5, "抛异常也要走同一条中止分支")
        restore_spy.assert_not_called()
        self.assertEqual(state["active"], "acc-01", "中止时不得修改 active")

    def test_abort_when_unknown_account_temp_save_fails(self):
        """活跃账号未知（state 无 active）且临时回存失败时，同样中止。"""
        self.build_snap("acc-02", {"a.txt": b"target"})
        state = {}
        restore_spy = mock.Mock(return_value=0)
        save_state_spy = mock.Mock()

        with mock.patch.object(snap, "load_state", lambda: dict(state)), \
             mock.patch.object(snap, "save_state", save_state_spy), \
             mock.patch.object(snap, "collect", return_value=[("/tmp/x", "x")]), \
             mock.patch.object(snap, "cmd_save", return_value=4), \
             mock.patch.object(snap, "cmd_restore", restore_spy), \
             mock.patch.object(snap, "kill_client", return_value=True), \
             mock.patch.object(snap, "record_quota", mock.Mock()), \
             mock.patch.object(snap, "client_running", return_value=True), \
             mock.patch.object(snap, "launch_client", mock.Mock()):
            rc = snap.cmd_switch("acc-02")

        self.assertEqual(rc, 5)
        restore_spy.assert_not_called()
        save_state_spy.assert_not_called()

    def test_proceeds_when_save_current_ok(self):
        self.build_snap("acc-02", {"a.txt": b"target"})
        state = {"active": "acc-01"}

        with mock.patch.object(snap, "load_state", lambda: dict(state)), \
             mock.patch.object(snap, "save_state", mock.Mock()), \
             mock.patch.object(snap, "cmd_save", return_value=0), \
             mock.patch.object(snap, "cmd_restore", return_value=0), \
             mock.patch.object(snap, "kill_client", return_value=True), \
             mock.patch.object(snap, "launch_client", mock.Mock()), \
             mock.patch.object(snap, "record_quota", mock.Mock()):
            rc = snap.cmd_switch("acc-02")

        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
