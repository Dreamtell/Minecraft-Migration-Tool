"""自绘渐变按钮的防连点守卫（同 Tk create_gradient_button 的 click_guard_ms，默认 300ms）。

覆盖：
  · 守卫期内连点只认第一下（含系统双击事件）
  · 守卫过期后恢复可点；click_guard_ms=0 关掉守卫
  · 被吞掉的按下不留「按下」状态、不触发 clicked
  · 代码里直接 .click() 不受守卫影响（保持现有测试与脚本调用的行为）
  · 主题按钮的守卫长于全开档揭示动画，主界面里连点只切一次
"""
import os
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_tmp = tempfile.TemporaryDirectory(prefix="mctool-qt-clickguard-")
CFG = os.path.join(_tmp.name, "config.json")
with open(CFG, "w", encoding="utf-8") as fh:
    fh.write('{"language":"zh","theme":"light","net_float_on":false}')
os.environ["MCTOOL_CONFIG"] = CFG
os.environ["MCTOOL_LANG"] = "zh"
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "Minecraft迁移工具")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from _testcfg import use_config as _use_config   # noqa: E402
from _testcfg import install_qt_autorelease  # noqa: E402
install_qt_autorelease()


def setUpModule():
    _use_config(CFG)


from PySide6 import QtCore, QtGui, QtTest, QtWidgets  # noqa: E402
from utils import config as _cfg  # noqa: E402

_cfg.CONFIG_FILE = CFG
APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
LEFT = QtCore.Qt.LeftButton


def pump(ms):
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        APP.processEvents(QtCore.QEventLoop.AllEvents, 5)
        time.sleep(0.002)


class GuardTests(unittest.TestCase):
    def _button(self, **kw):
        from ui.qt_main.grad_button import GradientButton
        btn = GradientButton("测试", kind="neutral", **kw)
        btn.show()
        pump(20)
        self.hits = 0

        def bump():
            self.hits += 1
        btn.clicked.connect(bump)
        self.addCleanup(btn.deleteLater)
        return btn

    def test_rapid_clicks_only_count_the_first(self):
        btn = self._button()
        for _ in range(5):
            QtTest.QTest.mouseClick(btn, LEFT)
        self.assertEqual(self.hits, 1)

    def _real_double_click(self, btn):
        """系统双击的真实事件序列：按下、松开、DblClick、松开。

        QTest.mouseDClick 在这个环境里只发一个 DblClick（连普通 QPushButton 都不触发
        clicked），不能代表真实序列，所以手动拼。DblClick 默认实现会转给 mousePressEvent，
        这正是双击的第二下会再触发一次 clicked 的原因。
        """
        pos = QtCore.QPointF(btn.width() / 2.0, btn.height() / 2.0)
        glob = QtCore.QPointF(btn.mapToGlobal(pos.toPoint()))

        def send(kind, buttons):
            ev = QtGui.QMouseEvent(kind, pos, glob, LEFT, buttons, QtCore.Qt.NoModifier)
            QtWidgets.QApplication.sendEvent(btn, ev)
        send(QtCore.QEvent.MouseButtonPress, LEFT)
        send(QtCore.QEvent.MouseButtonRelease, QtCore.Qt.NoButton)
        send(QtCore.QEvent.MouseButtonDblClick, LEFT)
        send(QtCore.QEvent.MouseButtonRelease, QtCore.Qt.NoButton)

    def test_a_system_double_click_counts_once(self):
        btn = self._button()
        self._real_double_click(btn)
        self.assertEqual(self.hits, 1)

    def test_without_the_guard_a_double_click_fires_twice(self):
        """对照：守卫关掉时同一套事件序列会触发两次，说明上面那条测的确实是守卫。"""
        btn = self._button(click_guard_ms=0)
        self._real_double_click(btn)
        self.assertEqual(self.hits, 2)

    def test_clickable_again_after_the_guard_expires(self):
        btn = self._button(click_guard_ms=60)
        QtTest.QTest.mouseClick(btn, LEFT)
        pump(120)
        QtTest.QTest.mouseClick(btn, LEFT)
        self.assertEqual(self.hits, 2)

    def test_zero_turns_the_guard_off(self):
        btn = self._button(click_guard_ms=0)
        for _ in range(4):
            QtTest.QTest.mouseClick(btn, LEFT)
        self.assertEqual(self.hits, 4)

    def test_a_swallowed_press_leaves_no_pressed_state(self):
        btn = self._button()
        QtTest.QTest.mouseClick(btn, LEFT)
        QtTest.QTest.mousePress(btn, LEFT)
        self.assertFalse(btn.isDown(), "被守卫吞掉的按下不应让按钮进入按下状态")
        QtTest.QTest.mouseRelease(btn, LEFT)
        self.assertEqual(self.hits, 1)
        self.assertFalse(btn.isDown())

    def test_a_swallowed_release_does_not_break_the_next_real_click(self):
        btn = self._button(click_guard_ms=60)
        QtTest.QTest.mouseClick(btn, LEFT)
        QtTest.QTest.mouseClick(btn, LEFT)            # 被吞
        pump(120)
        QtTest.QTest.mouseClick(btn, LEFT)            # 守卫过期，必须正常生效
        self.assertEqual(self.hits, 2)

    def test_programmatic_click_is_not_guarded(self):
        btn = self._button()
        for _ in range(3):
            btn.click()
        self.assertEqual(self.hits, 3)

    def test_disabled_button_stays_silent(self):
        btn = self._button(click_guard_ms=0)
        btn.setEnabled(False)
        QtTest.QTest.mouseClick(btn, LEFT)
        self.assertEqual(self.hits, 0)


class MainWindowGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui.qt_main.window import QtMainWindow
        cls.W = QtMainWindow

    def setUp(self):
        self.w = self.W()
        self.w.show()
        pump(40)

    def tearDown(self):
        self.w._migration_running = False
        self.w.hide()
        self.w._close_session_log()
        self.w.deleteLater()
        pump(30)

    def test_theme_button_guard_outlasts_the_reveal_animation(self):
        from unittest.mock import patch
        from ui.qt_main.window import FrameAnim, fx

        with patch.object(fx, "anim_scale", return_value=fx.PRESETS["full"]["anim"]):
            self.w._toggle_theme()
        overlay = next(c for c in self.w.children() if getattr(c, "_reveal", None))
        duration = overlay.findChild(FrameAnim).duration()
        self.assertGreater(duration, 0)
        self.assertLessEqual(duration, 320)
        self.assertGreater(self.w.theme_btn._click_guard_ms, duration)
        self.assertLessEqual(self.w.theme_btn._click_guard_ms, 500)

    def test_rapid_theme_clicks_switch_only_once(self):
        before = self.w.theme
        for _ in range(4):
            QtTest.QTest.mouseClick(self.w.theme_btn, LEFT)
            pump(60)
        self.assertIsNot(self.w.theme, before, "第一下应当切了主题")
        after_burst = self.w.theme
        # 缩短实例上的守卫，只验证过期后能再切。
        self.w.theme_btn._click_guard_ms = 60
        pump(80)                                      # 守卫过期
        QtTest.QTest.mouseClick(self.w.theme_btn, LEFT)
        pump(60)
        self.assertIsNot(self.w.theme, after_burst, "守卫过期后应当能再切回去")
        pump(80)


if __name__ == "__main__":
    unittest.main()
