"""Isolated live-log, retention, persistence and user-override regressions."""
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

_temp = tempfile.TemporaryDirectory(prefix="mctool-live-log-")
os.environ["MCTOOL_CONFIG"] = str(Path(_temp.name) / "config.json")
os.environ["MCTOOL_LANG"] = "zh"
Path(os.environ["MCTOOL_CONFIG"]).write_text('{"language":"zh"}', encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

from _testcfg import use_config as _use_config   # noqa: E402
_CFG_PATH = os.environ["MCTOOL_CONFIG"]


def setUpModule():                     # 全量跑时各模块各用各的临时配置
    _use_config(_CFG_PATH)


from ui.qt_main.window import QtMainWindow
from utils import secrets
from utils.session_log import SessionLog


class _LogHost(SimpleNamespace):
    # 复用主窗口的脱敏与落盘逻辑，仅替代依赖图形界面的控件。
    _record_log = QtMainWindow._record_log


class SessionLogTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=_temp.name)
        self.store = SessionLog(self.temp.name)
        # 折叠显示也不能跳过脱敏和逐行持久化，无需为此创建图形窗口。
        self.host = _LogHost(_session_log=self.store, _refresh_log_status=lambda: None,
                             _smart_log=SimpleNamespace(append=lambda *_: True), _log_following=True)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_full_file_survives_tail_limit_clear_and_two_megabytes(self):
        for n in range(12000):
            self.store.append("row %05d %s" % (n, "x" * 190))
        self.assertEqual(len(self.store.lines), 5000)
        text = self.store.path.read_text(encoding="utf-8")
        self.assertGreater(self.store.path.stat().st_size, 2 * 1024 * 1024)
        self.assertEqual(len(text.splitlines()), 12000)
        self.assertTrue(text.startswith("row 00000"))
        self.assertIn("row 11999", text)
        self.store.clear()
        self.store.append("after clear")
        text = self.store.path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("row 00000"))
        self.assertTrue(text.endswith("after clear\n"))

    def test_workers_do_not_drop_or_interleave_lines(self):
        def writer(worker):
            for n in range(400):
                self.store.append("%d:%d" % (worker, n))
        workers = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        lines = self.store.path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1600)
        self.assertEqual(set(lines), {"%d:%d" % (i, n) for i in range(4) for n in range(400)})

    def test_sessions_use_separate_files_and_save_false_stays_in_view(self):
        self.store.append("ui only", save=False)
        self.assertIsNone(self.store.path)
        self.store.append("first")
        other = SessionLog(self.temp.name)
        try:
            other.append("second")
            self.assertNotEqual(self.store.path, other.path)
            self.assertNotIn("ui only", self.store.path.read_text(encoding="utf-8"))
        finally:
            other.close()

    def test_disk_failure_is_exposed_without_breaking_live_output(self):
        with mock.patch.object(Path, "open", side_effect=OSError("disk full")):
            self.store.append("error details", "ERROR")
        self.assertEqual(self.store.error, "disk full")
        self.assertIn("error details", self.store.snapshot()[2][-1][2])

    def test_log_entry_redacts_before_persisting(self):
        with mock.patch.object(secrets, "redact", return_value="token=[REDACTED]"):
            QtMainWindow.log(self.host, "token=example-private-token")
        text = self.store.path.read_text(encoding="utf-8")
        self.assertNotIn("example-private-token", text)
        self.assertIn("[REDACTED]", text)

    def test_repeated_errors_are_preserved(self):
        QtMainWindow.log(self.host, "same error", "ERROR")
        QtMainWindow.log(self.host, "same error", "ERROR")
        self.assertEqual(self.store.path.read_text(encoding="utf-8"), "same error\nsame error\n")


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        _temp.cleanup()
