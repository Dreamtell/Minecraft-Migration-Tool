"""Qt 唯一启动路径：重启交接、兼容旧设置、依赖缺失时安全退出。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_temp = tempfile.TemporaryDirectory(prefix="mctool-qt-fallback-")
os.environ["MCTOOL_CONFIG"] = str(Path(_temp.name) / "config.json")
os.environ["MCTOOL_LANG"] = "zh"
Path(os.environ["MCTOOL_CONFIG"]).write_text('{"language":"zh"}', encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

from _testcfg import use_config as _use_config   # noqa: E402
from _testcfg import install_qt_autorelease  # noqa: E402
install_qt_autorelease()
_CFG_PATH = os.environ["MCTOOL_CONFIG"]


def setUpModule():                     # 全量跑时各模块各用各的临时配置
    _use_config(_CFG_PATH)

import app  # noqa: E402


class _Exit(Exception):
    pass


class QtStartupTests(unittest.TestCase):
    def test_restart_passes_one_handoff_flag(self):
        with mock.patch.object(sys, "argv", ["app.py", "--wait-for-instance"]), \
                mock.patch("subprocess.Popen") as popen, \
                mock.patch.object(app.os, "_exit", side_effect=_Exit):
            with self.assertRaises(_Exit):
                app._重启Qt进程()
        self.assertEqual(popen.call_count, 1)
        self.assertNotIn("env", popen.call_args.kwargs)
        self.assertEqual(popen.call_args.args[0], [
            sys.executable, os.path.abspath("app.py"), app._RESTART_FLAG])

    def test_frozen_restart_does_not_repeat_executable(self):
        with mock.patch.object(sys, "frozen", True, create=True), \
                mock.patch.object(sys, "argv", ["My Tool.exe", "keep me"]), \
                mock.patch("subprocess.Popen") as popen, \
                mock.patch.object(app.os, "_exit", side_effect=_Exit):
            with self.assertRaises(_Exit):
                app._重启Qt进程()
        self.assertEqual(popen.call_args.args[0], [sys.executable, "keep me", app._RESTART_FLAG])
        self.assertTrue(popen.call_args.kwargs["close_fds"])

    def test_failed_restart_keeps_current_process(self):
        with mock.patch("subprocess.Popen", side_effect=OSError("failed")), \
                mock.patch.object(app.os, "_exit") as exit_now:
            with self.assertRaises(OSError):
                app._重启Qt进程()
        exit_now.assert_not_called()

    def test_cancelled_elevation_keeps_current_process(self):
        with mock.patch.object(sys, "argv", ["a b/app.py", "with spaces"]), \
                mock.patch.object(app.ctypes.windll.shell32, "ShellExecuteW", return_value=5) as run, \
                mock.patch.object(app.os, "_exit") as exit_now:
            self.assertFalse(app._启动替换进程(as_admin=True))
        self.assertIn('"with spaces"', run.call_args.args[3])
        self.assertIn(app._RESTART_FLAG, run.call_args.args[3])
        exit_now.assert_not_called()

    def test_duplicate_exits_before_any_backend(self):
        with mock.patch.object(app.SingleInstance, "acquire", return_value=None) as lock, \
                mock.patch.object(app, "_运行主界面") as gui, \
                mock.patch.object(app, "_清理程序目录里的空临时目录"):
            with self.assertRaises(SystemExit) as result:
                app.main()
        lock.assert_called_once_with(restarting=False)
        self.assertEqual(result.exception.code, 0)
        gui.assert_not_called()

    def test_handoff_flag_consumed_and_lock_released_on_gui_error(self):
        with mock.patch.object(sys, "argv", ["app.py", app._RESTART_FLAG]), \
                mock.patch.object(app.SingleInstance, "acquire") as lock, \
                mock.patch.object(app, "_运行主界面", side_effect=RuntimeError("gui")), \
                mock.patch.object(app, "_清理程序目录里的空临时目录"):
            with self.assertRaisesRegex(RuntimeError, "gui"):
                app.main()
            self.assertNotIn(app._RESTART_FLAG, sys.argv)
        lock.assert_called_once_with(restarting=True)
        lock.return_value.close.assert_called_once_with()

    def test_lock_failure_is_not_a_duplicate_or_a_second_window(self):
        with mock.patch.object(app.SingleInstance, "acquire", side_effect=PermissionError("denied")), \
                mock.patch.object(app.ctypes.windll.user32, "MessageBoxW") as warning, \
                mock.patch.object(app, "trace_exc"), mock.patch.object(app, "_运行主界面") as gui, \
                mock.patch.object(app, "_清理程序目录里的空临时目录"):
            with self.assertRaises(SystemExit) as result:
                app.main()
        self.assertEqual(result.exception.code, 1)
        self.assertIn("denied", warning.call_args.args[1])
        gui.assert_not_called()

    def test_obsolete_settings_cannot_switch_away_from_qt(self):
        Path(_CFG_PATH).write_text(
            '{"language":"zh","main_window_backend":"tk","qt_enabled":false}', encoding="utf-8")
        instance = object()
        with mock.patch.dict(os.environ, {"MCTOOL_MAIN": "tk"}), \
                mock.patch("ui.qt_main.app_qt.run", return_value=0) as run, \
                mock.patch("subprocess.Popen") as child, self.assertRaises(SystemExit) as result:
            app._运行主界面(instance)
        self.assertEqual(result.exception.code, 0)
        self.assertIs(run.call_args.kwargs["instance"], instance)
        self.assertIs(run.call_args.kwargs["restart_app"], app._重启Qt进程)
        child.assert_not_called()
        self.assertNotIn("tkinter", sys.modules)

    def test_missing_qt_reports_failure_once_without_relaunch(self):
        with mock.patch.dict(sys.modules, {"ui.qt_main.app_qt": None}), \
                mock.patch.object(app, "trace_exc"), mock.patch.object(app, "_启动报错") as warn, \
                mock.patch("subprocess.Popen") as child, self.assertRaises(SystemExit) as result:
            app._运行主界面(object())
        self.assertEqual(result.exception.code, 1)
        warn.assert_called_once()
        self.assertIn("requirements.txt", warn.call_args.args[0])
        child.assert_not_called()
        self.assertNotIn("tkinter", sys.modules)


if __name__ == "__main__":
    unittest.main()
