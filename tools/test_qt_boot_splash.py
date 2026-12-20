# -*- coding: utf-8 -*-
"""启动闪屏（ui/qt_main/boot_splash.py）的回归测试。

闪屏是独立进程（ui/splash_qt.py），正式入口 app_qt.run 和预览入口
`python -m ui.qt_main` 必须走同一套：先拉子进程 → 建主窗口 → 补足最短
时长 → 收闪屏 → 显示主窗口。预览入口以前整段都没有，所以从 `python
-m ui.qt_main` 启动的 Qt 窗口永远看不到启动动画（用户报的「Qt版启动
动画没了」）。

这里不真拉子进程：把 splash_qt.launch/wait_ready 换成假的句柄，
只验时序、最短时长、关掉开关时不碰 Qt。
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_tmp = tempfile.TemporaryDirectory(prefix="mctool-boot-splash-")
CFG = Path(_tmp.name) / "config.json"
CFG.write_text('{"language":"zh","theme":"dark","splash":true}', encoding="utf-8")
os.environ["MCTOOL_CONFIG"] = str(CFG)
os.environ["MCTOOL_LANG"] = "zh"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

from _testcfg import use_config as _use_config   # noqa: E402
from _testcfg import install_qt_autorelease  # noqa: E402
install_qt_autorelease()
_CFG_PATH = os.environ["MCTOOL_CONFIG"]


def setUpModule():
    _use_config(_CFG_PATH)


def write_cfg(**kw):
    import json
    base = {"language": "zh", "theme": "dark", "splash": True}
    base.update(kw)
    Path(_CFG_PATH).write_text(json.dumps(base), encoding="utf-8")


class FakeHandle:
    def __init__(self):
        self.closed = 0
        self.killed = 0

    def close(self):
        self.closed += 1

    def kill(self):
        self.killed += 1


class BootSplashTests(unittest.TestCase):
    def setUp(self):
        from ui.qt_main import boot_splash
        self.bs = boot_splash
        write_cfg()

    def test_关掉启动动画时不拉子进程(self):
        write_cfg(splash=False)
        launched = []
        with mock.patch("ui.splash_qt.launch", side_effect=lambda: launched.append(1)):
            handle, t0 = self.bs.start()
        self.assertIsNone(handle)
        self.assertEqual(launched, [])
        self.assertLessEqual(t0, time.perf_counter())

    def test_fx关掉时也不拉子进程(self):
        """fx_level=off 派生 splash=False —— 档位总开关要压过单项开关。"""
        write_cfg(fx_level="off", splash=True)
        with mock.patch("ui.splash_qt.launch", side_effect=AssertionError("不该拉子进程")):
            handle, _t0 = self.bs.start()
        self.assertIsNone(handle)

    def test_拉起闪屏并返回句柄(self):
        fake = FakeHandle()
        with mock.patch("ui.splash_qt.launch", return_value=fake) as launched, \
             mock.patch("ui.splash_qt.wait_ready", return_value=fake) as waited:
            handle, _t0 = self.bs.start()
        self.assertTrue(launched.called)
        self.assertTrue(waited.called)
        self.assertIs(handle, fake)

    def test_子进程起不来时返回None(self):
        with mock.patch("ui.splash_qt.launch", return_value=None), \
             mock.patch("ui.splash_qt.wait_ready", return_value=None):
            handle, _t0 = self.bs.start()
        self.assertIsNone(handle)

    def test_finish_补足最短时长再关(self):
        fake = FakeHandle()
        t0 = time.perf_counter()
        self.bs.finish(fake, t0, min_sec=0.25)
        elapsed = time.perf_counter() - t0
        self.assertGreaterEqual(elapsed, 0.25)
        self.assertEqual(fake.closed, 1)

    def test_warmup_uses_only_remaining_splash_time(self):
        win = mock.Mock()
        with mock.patch.object(time, "perf_counter", side_effect=[1., 1.08, 1.1]), \
                mock.patch.object(time, "sleep") as sleep:
            self.bs.finish(FakeHandle(), 1., min_sec=.25, window=win)
            win.grab.assert_called_once_with()
            win.tabs.pages.prewarm_before_show.assert_called_once_with()
            self.assertAlmostEqual(sleep.call_args.args[0], .15)
        win.reset_mock()
        self.bs.finish(None, time.perf_counter(), window=win)
        self.bs.finish(FakeHandle(), time.perf_counter() - 2, window=win)
        win.grab.assert_not_called()

    def test_finish_已经超时不额外等待(self):
        fake = FakeHandle()
        spent = self.bs.SPLASH_MIN_SEC + 10
        t0 = time.perf_counter() - spent
        began = time.perf_counter()
        self.bs.finish(fake, t0)
        self.assertLess(time.perf_counter() - began, 0.2)
        self.assertEqual(fake.closed, 1)

    def test_finish_没有句柄也不炸(self):
        self.bs.finish(None, time.perf_counter())

    def test_finish_关不掉也吞掉异常(self):
        class Boom(FakeHandle):
            def close(self):
                raise RuntimeError("关了炸")
        self.bs.finish(Boom(), time.perf_counter())


class PreviewEntryTests(unittest.TestCase):
    """`python -m ui.qt_main` 必须和正式入口一样有启动闪屏，且顺序一致。"""

    def test_预览入口走闪屏且顺序正确(self):
        from ui.qt_main import __main__ as entry

        events = []

        class FakeApp:
            @staticmethod
            def instance():
                return None

            def __init__(self, *a, **kw):
                events.append("app")

            def setQuitOnLastWindowClosed(self, *a):
                pass

            def exec(self):
                events.append("exec")
                return 0

        class FakeWin:
            def __init__(self):
                events.append("build")

            def show(self):
                events.append("show")

        with mock.patch("PySide6.QtWidgets.QApplication", FakeApp), \
             mock.patch("ui.qt_main.fonts.install"), \
             mock.patch("ui.qt_main.window.QtMainWindow", FakeWin), \
             mock.patch.object(entry.boot_splash, "start",
                               side_effect=lambda: (events.append("splash.start"), (object(), 0.0))[1]), \
             mock.patch.object(entry.boot_splash, "finish",
                               side_effect=lambda *a, **kw: events.append("splash.finish")):
            entry.main()

        self.assertEqual(events, ["app", "splash.start", "build",
                                  "splash.finish", "show", "exec"])


if __name__ == "__main__":
    unittest.main()
