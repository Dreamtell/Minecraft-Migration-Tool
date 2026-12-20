"""Windows 单实例的真进程回归。使用独立对象名，不触碰正在使用的程序。"""
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

PRODUCT = Path(__file__).resolve().parents[1] / "Minecraft迁移工具"
sys.path.insert(0, str(PRODUCT))

if sys.platform == "win32":
    from utils import single_instance as si


# 保留 app.main 的实际加锁和释放顺序。退出交接用真实 Qt 窗口，其他场景只等待通知。
_CHILD = r"""
import os, sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from utils import single_instance as si
si._PREFIX = sys.argv[2]
work = Path.cwd()
frozen = os.environ["MCTOOL_MAIN"] == "tk"
sys.argv = [str(work / ("renamed.exe" if frozen else "app.py"))]
sys.executable = str(work / "python.exe")
import app
sys.frozen = frozen
app.ctypes.windll.user32.MessageBoxW = lambda *args: sys.exit(9)
def wait_until_released(*args):
    (work / "owner").touch()
    while not (work / "exit").exists():
        time.sleep(0.01)
    return True

if os.environ.get("TEST_CLOSING"):
    from types import SimpleNamespace
    from ui.qt_main import tray, window
    from PySide6 import QtCore

    class ClosingWindow(window.QtMainWindow):
        def __init__(self):
            super().__init__()
            self._chunk_win = SimpleNamespace(wait_all_workers=wait_until_released)
            QtCore.QTimer.singleShot(0, self.request_quit)

    tray.QtTray.available = staticmethod(lambda: False)
    window.QtMainWindow = ClosingWindow
else:
    app._运行主界面 = wait_until_released
(work / "ready").touch()
while not (work.parent / "go").exists():
    time.sleep(0.01)
app.main()
"""


@unittest.skipUnless(sys.platform == "win32", "Windows named objects")
class SingleInstanceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="mc-single-")))
        self.enterContext(mock.patch.object(si, "_PREFIX", si._PREFIX + ".test." + uuid.uuid4().hex))

    def _launch(self, index, *, closing=False):
        work = self.root / str(index)
        tmp = work / "temp"
        tmp.mkdir(parents=True)
        cfg = work / "config.json"
        cfg.write_text('{"language":"zh","splash":false,"net_float_on":false}', encoding="utf-8")
        env = dict(os.environ, USERPROFILE=str(work), LOCALAPPDATA=str(work),
                   TEMP=str(tmp), TMP=str(tmp), TMPDIR=str(tmp), MCTOOL_CONFIG=str(cfg),
                   MCTOOL_LANG="zh", MCTOOL_MAIN="tk" if index % 2 else "qt",
                   QT_QPA_PLATFORM="offscreen", TEST_CLOSING="1" if closing else "")
        proc = subprocess.Popen([sys.executable, "-B", "-c", _CHILD, str(PRODUCT), si._PREFIX],
                                env=env, cwd=work)
        self.addCleanup(self._stop, proc)
        return proc

    @staticmethod
    def _stop(proc):
        if proc.poll() is None:
            proc.kill()
        proc.wait(5)

    def _until(self, predicate):
        deadline = time.monotonic() + 12
        while not predicate():
            if time.monotonic() >= deadline:
                self.fail("等待单实例测试进程超时")
            time.sleep(0.01)

    def test_concurrent_different_programs_configs_and_temp_dirs(self):
        group = [self._launch(i) for i in range(4)]
        self._until(lambda: len(list(self.root.glob("*/ready"))) == len(group))
        (self.root / "go").touch()
        self._until(lambda: sum(p.poll() is None for p in group) == 1)
        self._until(lambda: any(self.root.glob("*/owner")))
        owners = list(self.root.glob("*/owner"))
        self.assertEqual(len(owners), 1)
        (owners[0].parent / "exit").touch()
        self.assertEqual([p.wait(5) for p in group], [0] * len(group))
        self.assertFalse(list(self.root.rglob("*.lock")))
        new = si.SingleInstance.acquire()
        self.assertIsNotNone(new)
        new.close()

    def test_read_only_file_and_folder_at_old_lock_path_do_not_block_startup(self):
        for index, stem in enumerate(("app", "renamed")):
            work = self.root / str(index)
            proc = self._launch(index)
            self._until(lambda: (work / "ready").exists())
            name = str(work / stem).replace(":", "").replace("\\", "-") + "-.lock"
            legacy = work / "temp" / name
            if index == 0:
                legacy.write_bytes(b"old lock")
                legacy.chmod(stat.S_IREAD)
                self.addCleanup(legacy.chmod, stat.S_IWRITE)
            else:
                legacy.mkdir()
            (work / "exit").touch()
            gate = self.root / "go"
            gate.touch()
            self.assertEqual(proc.wait(10), 0)
            gate.unlink()
            self.assertTrue((work / "owner").exists())
            if index == 0:
                self.assertEqual(legacy.read_bytes(), b"old lock")
            else:
                self.assertTrue(legacy.is_dir())

    def test_object_creation_error_is_reported_and_retry_succeeds(self):
        # 同名但类型错误的内核对象会让 CreateMutexExW 失败，不能按已有主窗处理。
        name = f"{si._PREFIX}.{si._user_sid()}.Instance"
        collision = si._create_event(None, name, 0, si._SYNCHRONIZE)
        self.assertTrue(collision)
        try:
            with self.assertRaises(OSError) as error:
                si.SingleInstance.acquire()
            self.assertEqual(error.exception.winerror, 6)  # ERROR_INVALID_HANDLE
        finally:
            si._close(collision)
        new = si.SingleInstance.acquire()
        self.assertIsNotNone(new)
        self.addCleanup(new.close)
        self.assertFalse(new.take_show_request())

    def test_launch_during_qt_worker_shutdown_waits_for_handoff(self):
        owner = self._launch(0, closing=True)
        (self.root / "go").touch()
        self._until(lambda: (self.root / "0" / "owner").exists())
        # 旧窗口在等区块线程结束。零等待必须超时，不能拿到锁，也不能误报已唤起。
        with mock.patch.object(si, "_HANDOFF_TIMEOUT_MS", 0):
            with self.assertRaises(OSError) as error:
                si.SingleInstance.acquire()
            self.assertEqual(error.exception.winerror, si._WAIT_TIMEOUT)
        (self.root / "0" / "exit").touch()
        new = si.SingleInstance.acquire()
        self.assertIsNotNone(new)
        self.addCleanup(new.close)
        self.assertEqual(owner.wait(5), 0)
        self.assertFalse(new.take_show_request())

    def test_explicit_restart_does_not_notify_original_window(self):
        owner = self._launch(0)
        (self.root / "go").touch()
        self._until(lambda: (self.root / "0" / "owner").exists())
        with mock.patch.object(si, "_HANDOFF_TIMEOUT_MS", 0):
            with self.assertRaises(OSError) as error:
                si.SingleInstance.acquire(restarting=True)
            self.assertEqual(error.exception.winerror, si._WAIT_TIMEOUT)
        (self.root / "0" / "exit").touch()
        new = si.SingleInstance.acquire(restarting=True)
        self.assertIsNotNone(new)
        self.addCleanup(new.close)
        self.assertEqual(owner.wait(5), 0)

    def test_abandoned_mutex_can_be_taken_over(self):
        owner = self._launch(1)
        (self.root / "go").touch()
        self._until(lambda: (self.root / "1" / "owner").exists())
        with ExitStack() as handles:
            # 保持另一份句柄，确保接管的是遗弃的互斥量，不能靠销毁后重建蒙混过关。
            si._open_objects(handles)
            self._stop(owner)
            new = si.SingleInstance.acquire()
            self.assertIsNotNone(new)
            new.close()

    def test_second_launch_notifies_once_without_taking_lock(self):
        owner = si.SingleInstance.acquire()
        self.addCleanup(owner.close)
        (self.root / "go").touch()
        for i in (0, 1):
            self.assertEqual(self._launch(i).wait(10), 0)
            self.assertTrue(owner.take_show_request())
            self.assertFalse(owner.take_show_request())

    def test_qt_receives_signal_sent_before_window_was_ready(self):
        from ui.qt_main.tray import QtCore, watch_show_requests

        class Window(QtCore.QObject):
            called = 0

            def show_from_tray(self):
                self.called += 1

        qt = QtCore.QCoreApplication.instance() or QtCore.QCoreApplication([])
        owner = si.SingleInstance.acquire()
        self.addCleanup(owner.close)
        (self.root / "go").touch()
        self.assertEqual(self._launch(1).wait(10), 0)
        window = Window()
        watcher = watch_show_requests(owner, window)
        try:
            def received():
                qt.processEvents()
                return window.called > 0
            self._until(received)
            self.assertEqual(window.called, 1)
            self.assertFalse(owner.take_show_request())
        finally:
            watcher.setEnabled(False)


if __name__ == "__main__":
    unittest.main()
