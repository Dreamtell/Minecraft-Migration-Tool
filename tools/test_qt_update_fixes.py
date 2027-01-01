"""本轮审查修掉的几处问题的回归测试（Qt 侧）。

覆盖：
  · 清空日志不再连带清掉「定位错误」的条目
  · 日志放大查看与主日志一样有块数上限，清空时一起清
  · 计数动画被中断后会被删除（stop() 不发 finished）
  · 尾部药丸长按：鼠标抓取被收回 / 左键已松开时取消
  · 滑动中改页签文字，选中药丸不会停在旧几何
  · 日志淡入重排、总览条首帧、切页动画和延迟窗口同步主题
  · 底栏折线遍历前先做快照（跨线程 append 不会炸）
"""
import os
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_tmp = tempfile.TemporaryDirectory(prefix="mctool-qt-update-fixes-")
CFG = Path(_tmp.name) / "config.json"
CFG.write_text('{"language":"zh","theme":"dark","net_float_on":false}', encoding="utf-8")
os.environ["MCTOOL_CONFIG"] = str(CFG)
os.environ["MCTOOL_LANG"] = "zh"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

from _testcfg import use_config as _use_config   # noqa: E402
from _testcfg import install_qt_autorelease  # noqa: E402
install_qt_autorelease()
_CFG_PATH = os.environ["MCTOOL_CONFIG"]


def setUpModule():
    _use_config(_CFG_PATH)


from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402
from utils import config as _cfg  # noqa: E402
from utils.theme import DARK_THEME, LIGHT_THEME  # noqa: E402

_cfg.CONFIG_FILE = CFG
APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def pump(ms):
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        APP.processEvents(QtCore.QEventLoop.AllEvents, 5)
        time.sleep(0.002)


class _WinBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui.qt_main.window import QtMainWindow
        cls.W = QtMainWindow

    def setUp(self):
        self.w = self.W()
        self.w.show()
        pump(30)

    def tearDown(self):
        self.w._migration_running = False
        self.w.hide()
        self.w._close_session_log()
        self.w.deleteLater()
        pump(30)


class _LogWindowBase(_WinBase):
    def setUp(self):
        super().setUp()
        # 高缩放离屏屏幕很小，视口不足一行时空文档也会出现滚动条。
        self.w.resize(1024, 820)
        pump(30)
        self.assertGreater(self.w.log_text.viewport().height(), self.w.log_text.fontMetrics().height())


class ClearLogTests(_LogWindowBase):
    def test_clear_log_keeps_the_locate_error_entries(self):
        """「定位错误」的条目来自三个清单，和日志文字无关；清日志不该把它一起清掉。"""
        self.w._failed_items = [(0, "a.jar"), (1, "b.orig")]
        self.w._refresh_fail_button()
        self.assertTrue(self.w.fail_btn.isEnabled())
        self.w.log("❌ 出错了", "ERROR")
        self.w._clear_log()
        self.assertEqual(self.w._failed_items, [(0, "a.jar"), (1, "b.orig")])
        self.assertTrue(self.w.fail_btn.isEnabled())
        self.assertIn("2", self.w.fail_btn.text())

    def test_clear_log_still_empties_the_display_and_session(self):
        self.w.log("一行日志", "INFO")
        self.assertTrue(self.w.log_text.toPlainText().strip())
        self.w._clear_log()
        self.assertEqual(self.w.log_text.toPlainText().strip(), "")

    def test_clear_log_empties_the_big_log_too(self):
        self.w.log("一行日志", "INFO")
        self.w._open_big_log_view()
        pump(20)
        self.assertTrue(self.w._log_big_text.toPlainText().strip())
        self.w._clear_log()
        self.assertEqual(self.w._log_big_text.toPlainText().strip(), "")
        self.assertIn("0", self.w._log_big_count.text())

    def test_clear_log_stops_pending_fade_animations(self):
        self.w._clear_log()
        for i in range(2):
            self.w.log("第 %d 行" % i, "INFO")
        self.assertTrue(getattr(self.w, "_log_fade_anims", []))
        self.w._clear_log()
        self.assertEqual(getattr(self.w, "_log_fade_anims", []), [])
        pump(250)                       # 原来排队的动画如果还在，这里会去改已删除的块
        self.assertEqual(self.w.log_text.document().blockCount(), 1)


class LogArrivalTests(_LogWindowBase):
    def setUp(self):
        super().setUp()
        self.w._clear_log()
        self.w._open_big_log_view()
        pump(40)
        self.boxes = (self.w.log_text, self.w._log_big_text)

    def test_same_motion_without_document_edits(self):
        w = self.w
        w._migration_running = True
        with mock.patch("ui.qt_main.window.fx.anim_scale", return_value=1.0):
            w.log("❌ Example", "ERROR")
        anim, = w._log_fade_anims
        revisions = [box.document().revision() for box in self.boxes]
        frames = []
        for ms in (0, 45, anim.duration() - 1, anim.duration()):
            anim.setCurrentTime(ms)
            frames.append([box.viewport().grab().toImage() for box in self.boxes])
        for i, box in enumerate(self.boxes):
            self.assertEqual(box.document().revision(), revisions[i])
            self.assertFalse(box.arrivals)
            empty, moving, settled, final = (pair[i] for pair in frames)
            self.assertEqual(settled, final)
            # 红底随字一起上浮。只看前 100 个物理像素，避开滚动条和浮标。
            def first_change(frame):
                for y in range(frame.height()):
                    for x in range(min(100, frame.width())):
                        if frame.pixel(x, y) != empty.pixel(x, y):
                            return y
                self.fail("新行不可见")
            self.assertGreater(first_change(moving), first_change(final))

    def test_stagger_then_fast_output_and_effects_off(self):
        w = self.w
        with mock.patch("ui.qt_main.window.fx.anim_scale", return_value=1.0):
            for n in range(3):
                w.log(str(n))
            first, second, third = w._log_fade_anims
            self.assertGreater(first.currentValue(), second.currentValue())
            self.assertGreater(second.currentValue(), third.currentValue())
            for n in range(3, 100):
                w.log(str(n))
        self.assertFalse(w._log_fade_anims)
        for box in self.boxes:
            self.assertFalse(box.arrivals)
            self.assertEqual(box.toPlainText().splitlines(), list(map(str, range(100))))
        w._clear_log()
        with mock.patch("ui.qt_main.window.fx.anim_scale", return_value=0):
            w.log("no motion")
        self.assertFalse(w._log_fade_anims)

    def test_reading_and_refresh_interrupt_only_their_own_view(self):
        w = self.w
        main, big = self.boxes
        with mock.patch("ui.qt_main.window.fx.anim_scale", return_value=1.0):
            w.log("first")
            main.setTextCursor(main.document().find("first"))
            w.log("second")
            self.assertFalse(main.arrivals)
            self.assertEqual(main.textCursor().selectedText(), "first")
            self.assertTrue(big.arrivals)
            w._refresh_big_log()
            self.assertFalse(big.arrivals)
            w._flush_log_fades()
            self.assertEqual(big.toPlainText(), main.toPlainText())


class LogThemeTests(_LogWindowBase):
    def test_rewrap_during_fade_restores_every_character(self):
        w = self.w
        w._clear_log()
        w._log_fade_recent = []
        with mock.patch("ui.qt_main.window.fx.anim_scale", return_value=1.0):
            w.log("long path " * 100, "WARNING")
        fade = w._log_fade_anims[-1]
        fade.setCurrentTime(30)
        w.log_text.setFixedWidth(160)
        w.log_text.document().size()
        fade.setCurrentTime(fade.duration())
        block = w.log_text.document().begin()
        self.assertGreater(block.layout().lineCount(), 1)
        it = block.begin()
        while not it.atEnd():
            color = it.fragment().charFormat().foreground().color()
            self.assertEqual(color, QtGui.QColor(w.theme["log_warning_fg"]))
            it += 1

    def test_switch_updates_both_logs_before_reveal(self):
        from ui.qt_main import accent
        w = self.w
        w._clear_log()
        w._open_big_log_view()
        w.log("warning", "WARNING")
        pairs = ((w.log_text, w.log_overview), (w._log_big_text, w._log_big_overview))
        for box, overview in pairs:
            overview._rebuild()
        for base in (LIGHT_THEME, DARK_THEME):
            theme = accent.palette(base, "#8056de")
            w._switch_theme(theme)
            for box, overview in pairs:
                self.assertEqual(overview._accent_color().name(), theme["card_sel_bar"])
                self.assertEqual(box.palette().base().color().name(), theme["log_bg"])
                fmt = box.document().begin().begin().fragment().charFormat()
                self.assertEqual(fmt.foreground().color(), QtGui.QColor(theme["log_warning_fg"]))
                before = overview._pixmap.toImage()
                overview._rebuild()
                self.assertEqual(before, overview._pixmap.toImage())

    def test_log_colors_can_change_without_changing_the_editor_background(self):
        from ui.qt_main import accent
        w = self.w
        w._clear_log()
        w.log("ordinary", "INFO")
        w.log("failure", "ERROR")
        theme = dict(w.theme, log_info_fg="#dedede", danger_bg="#661112")
        w._switch_theme(theme)
        doc = w.log_text.document()
        self.assertEqual(doc.find("ordinary").charFormat().foreground().color().name(), "#dedede")
        self.assertEqual(doc.find("failure").charFormat().background().color().name(), "#661112")
        revision = doc.revision()
        rows = w.log_overview._segments
        w._switch_theme(accent.palette(theme, "#8056de"))
        self.assertEqual(doc.revision(), revision)
        self.assertIs(w.log_overview._segments, rows)

    def test_accent_switch_finishes_fade_before_capture(self):
        from ui.qt_main import accent, theme_transition
        w = self.w
        w._clear_log()
        w._log_fade_recent = []
        with mock.patch("ui.qt_main.window.fx.anim_scale", return_value=1.0):
            w.log("still fading", "INFO")
            w._log_fade_anims[-1].setCurrentTime(30)

            def capture(window, reveal):
                self.assertFalse(window._log_fade_anims)
                fmt = window.log_text.document().begin().begin().fragment().charFormat()
                self.assertEqual(fmt.foreground().color(), QtGui.QColor(window.theme["log_info_fg"]))
                return None, None

            with mock.patch.object(theme_transition, "capture", side_effect=capture) as spy:
                w._switch_theme(accent.palette(w.theme, "#8056de"), reveal=True)
            spy.assert_called_once()


class ChildThemeTests(_WinBase):
    def test_network_chart_recolors_both_labels_even_when_hidden(self):
        self.w._open_net_chart()
        dialog = self.w._net_chart
        for theme in (LIGHT_THEME, DARK_THEME):
            self.w._switch_theme(theme)
            dialog.show()
            for label in (dialog.stats, dialog.note):
                self.assertEqual(label.palette().windowText().color(), QtGui.QColor(theme["muted_fg"]))
            dialog.hide()


class BigLogTests(_WinBase):
    def test_big_log_has_the_same_block_cap_as_the_main_log(self):
        self.w._open_big_log_view()
        pump(20)
        self.assertEqual(self.w._log_big_text.document().maximumBlockCount(),
                         self.w.log_text.document().maximumBlockCount())
        self.assertGreater(self.w._log_big_text.document().maximumBlockCount(), 1000)

    def test_interrupted_count_animation_is_deleted(self):
        """stop() 不发 finished，原来只有 finished 里 deleteLater → 每轮漏一个动画。"""
        self.w._open_big_log_view()
        pump(20)
        self.w._log_big_count_display = 0
        self.w._update_big_log_count()            # 起一个 180ms 的计数动画
        anim = self.w._log_big_count_anim
        self.assertIsNotNone(anim)
        self.w._update_big_log_count()            # 中途再来一次：旧动画被 stop + deleteLater
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        with self.assertRaises(RuntimeError):     # 已删除的 QObject 再访问会抛
            anim.objectName()


class PillLongPressTests(unittest.TestCase):
    # 产品把长按阈值写死成 LONG_PRESS_S=1.0（ui/qt_main/main_tabs.py）；除
    # test_held_button_still_fires_after_one_second（用原值跑）外，其余用例
    # patch 到 0.15s，别每个都干等一秒。press_progress()/_tick_press 都在调用时
    # 读这个全局，所以触发阈值和进度比例会一起缩。
    HOLD_S = 0.15

    def setUp(self):
        self._lp = mock.patch("ui.qt_main.main_tabs.LONG_PRESS_S", self.HOLD_S)
        self._lp.start()
        self.addCleanup(self._lp.stop)

    def make(self):
        from ui.qt_main.main_tabs import MainTabs
        t = MainTabs(DARK_THEME)
        for i in range(3):
            t.addTab(QtWidgets.QLabel("page%d" % i), "标签%d" % i)
        t.resize(900, 300)
        t.show()
        pump(30)
        self.addCleanup(t.deleteLater)
        return t

    def press(self, t, hold_ms=None):
        """按下并等到「确实在计时」再返回。

        阈值在 setUp 里被缩到 0.15s，原来固定 pump(40) 只剩 110ms 余量；并行跑时
        pump 一旦多跑 90ms，长按就先触发了，取消类用例会假失败。改成按进度推：
        进度 0.15 约 22ms，离触发点仍很远，机器再慢也只在「还没触发」的状态里返回。
        """
        QtTest = __import__("PySide6.QtTest", fromlist=["QTest"]).QTest
        _, tails = t.bar.layout_items()
        pos = QtCore.QPoint(int(tails[0][0] + 10), 20)
        QtTest.mousePress(t.bar, QtCore.Qt.LeftButton, pos=pos)
        end = time.perf_counter() + (hold_ms / 1000.0 if hold_ms else 0.5)
        while t.bar.press_progress() < 0.15 and time.perf_counter() < end:
            pump(5)
        self.assertGreater(t.bar.press_progress(), 0.05)
        return QtTest, pos

    def test_ungrab_mouse_cancels_the_long_press(self):
        """系统把鼠标抓取收回时收不到 mouseReleaseEvent，1 秒后不能照样触发。"""
        t = self.make()
        fired = []
        t.add_tail("b", "apply", "🔁 应用", lambda: fired.append(1))
        self.press(t)
        QtCore.QCoreApplication.sendEvent(t.bar, QtCore.QEvent(QtCore.QEvent.UngrabMouse))
        self.assertEqual(t.bar.press_progress(), 0.0)
        pump(300)
        self.assertEqual(fired, [])

    def test_window_deactivate_cancels_the_long_press(self):
        t = self.make()
        fired = []
        t.add_tail("b", "apply", "🔁 应用", lambda: fired.append(1))
        self.press(t)
        QtCore.QCoreApplication.sendEvent(t.bar, QtCore.QEvent(QtCore.QEvent.WindowDeactivate))
        pump(300)
        self.assertEqual(fired, [])

    def test_released_button_without_event_cancels_the_long_press(self):
        """按住期间左键已被松开（事件丢了）—— 下一拍必须自己发现并取消。"""
        t = self.make()
        fired = []
        t.add_tail("b", "apply", "🔁 应用", lambda: fired.append(1))
        QtTest, pos = self.press(t)
        with mock.patch.object(QtGui.QGuiApplication, "mouseButtons",
                               return_value=QtCore.Qt.NoButton):
            pump(40)
        self.assertEqual(t.bar.press_progress(), 0.0)
        pump(300)
        self.assertEqual(fired, [])

    def test_held_button_still_fires_after_one_second(self):
        """这一个用**产品原值 1.0s** 跑：其余用例把阈值缩短了，这里证明默认值没被改。"""
        with mock.patch("ui.qt_main.main_tabs.LONG_PRESS_S", 1.0):
            t = self.make()
            fired = []
            t.add_tail("b", "apply", "🔁 应用", lambda: fired.append(1))
            self.press(t, hold_ms=250)
            pump(1000)
            self.assertEqual(fired, [1])


class TabGeometryTests(unittest.TestCase):
    def make(self):
        from ui.qt_main.main_tabs import MainTabs
        t = MainTabs(DARK_THEME)
        for i in range(3):
            t.addTab(QtWidgets.QLabel("page%d" % i), "标签%d" % i)
        t.resize(900, 300)
        t.show()
        pump(30)
        self.addCleanup(t.deleteLater)
        return t

    def test_theme_change_replaces_old_slide_with_live_page(self):
        tabs = self.make()
        tabs.setCurrentIndex(1, animate=True)
        self.assertTrue(tabs.pages._sliding)
        tabs.set_theme(LIGHT_THEME)
        self.assertTrue(tabs.pages._slide.isHidden())
        self.assertTrue(tabs.pages._cur_page.isVisible())
        self.assertEqual(tabs.pages._cur_page.y(), 0)

    def test_set_tab_text_during_slide_recalibrates_selection(self):
        t = self.make()
        t.setCurrentIndex(1, animate=True)
        pump(20)                                   # 动画跑到一半
        t.setTabText(1, "🧩 模组清单 12345")         # 宽度大变
        tabs, _ = t.bar.layout_items()
        self.assertEqual((t.bar._sel_x, t.bar._sel_w),
                         (float(tabs[1][0]), float(tabs[1][1])))
        self.assertNotEqual(t.bar._anim.state(), QtCore.QAbstractAnimation.Running)

    def test_selection_snaps_to_the_current_tab_after_animation_ends(self):
        t = self.make()
        t.setCurrentIndex(2, animate=True)
        pump(400)                                  # 等动画跑完（170ms）
        tabs, _ = t.bar.layout_items()
        self.assertEqual((t.bar._sel_x, t.bar._sel_w),
                         (float(tabs[2][0]), float(tabs[2][1])))


class OverviewAccentTests(unittest.TestCase):
    def test_accent_is_not_the_text_color_in_either_theme(self):
        from ui.qt_main.log_overview import LogOverview
        editor = QtWidgets.QTextEdit()
        self.addCleanup(editor.deleteLater)
        for theme in (DARK_THEME, LIGHT_THEME):
            ov = LogOverview(editor, theme)
            self.addCleanup(ov.deleteLater)
            self.assertEqual(ov._accent_color().name(), theme["card_sel_bar"])
            self.assertNotEqual(ov._accent_color().name().lower(),
                                theme["accent_fg"].lower())

    def test_accent_follows_an_explicit_theme_override(self):
        from ui.qt_main.log_overview import LogOverview
        editor = QtWidgets.QTextEdit()
        self.addCleanup(editor.deleteLater)
        ov = LogOverview(editor, {**DARK_THEME, "accent": "#123456"})
        self.addCleanup(ov.deleteLater)
        self.assertEqual(ov._accent_color().name().lower(), "#123456")


class WindowSizingTests(_WinBase):
    """主窗口尺寸：与 Tk 同一个设计稿（1000×1080）、居中、最小高度不压内容。"""

    def content_need(self):
        c = self.w._main_scroll.widget()
        return max(c.layout().minimumSize().height(), c.layout().minimumHeightForWidth(c.width()))

    @contextmanager
    def screen_size(self, width, height):
        screen = mock.Mock()
        screen.availableGeometry.return_value = QtCore.QRect(0, 0, width, height)
        with mock.patch.object(self.w, "screen", return_value=screen):
            # 替换 screen() 不会发出 screenChanged，先应用新屏幕的约束再测量。
            self.w._update_window_constraints()
            yield

    def test_design_size_matches_tk(self):
        """与 Tk 同一个设计稿 1000×1080；离屏平台屏幕只有 800×800，会被 90% 夹小。"""
        from PySide6 import QtWidgets as W
        screen = self.w.screen() or W.QApplication.primaryScreen()
        cap_w = int(screen.availableGeometry().width() * 0.9) if screen else 1000
        cap_h = int(screen.availableGeometry().height() * 0.9) if screen else 1080
        self.assertEqual(self.w.height(), min(max(1080, self.w.minimumHeight()), cap_h))
        self.assertEqual(self.w.width(), min(max(1000, self.w.minimumWidth()), cap_w))

    def screen_cap_h(self):
        from PySide6 import QtWidgets as W
        screen = self.w.screen() or W.QApplication.primaryScreen()
        return max(160, int(screen.availableGeometry().height() * 0.9)) if screen else 10 ** 6

    def test_log_and_overview_share_the_available_height_on_small_screens(self):
        w = self.w
        w._clear_log()
        for i in range(60):
            w.log(f"line {i}")
        for height, theme in ((1080, LIGHT_THEME), (720, DARK_THEME)):
            w.resize(720, height)
            w._switch_theme(theme)
            pump(40)
            w._log_jump_to_bottom()
            box = w.log_text
            self.assertEqual(box.height(), w.log_overview.height())
            self.assertLessEqual(box.height(), box.parentWidget().height())
            last = box.document().find("line 59")
            self.assertTrue(box.viewport().rect().intersects(box.cursorRect(last)))

    def test_minimum_height_is_not_below_the_content(self):
        """原来最小高度写死 680，内容要 741 —— 拖到最小会把清单区压掉 61px。

        屏幕放不下时按可用区域的 90% 夹住（离屏虚拟屏只有 800 高，所以这里期望值是夹取后的）。
        """
        self.w.resize(self.w.minimumWidth(), 400)
        pump(40)
        self.assertEqual(self.w.minimumHeight(),
                         min(max(self.content_need(), 700), self.screen_cap_h()))

    def test_minimum_height_never_crushes_content_when_the_screen_allows(self):
        cap = self.screen_cap_h()
        self.w.resize(720, 900)
        pump(40)
        need = self.content_need()
        if need <= cap:
            self.assertGreaterEqual(self.w.minimumHeight(), need)
        else:
            self.assertEqual(self.w.minimumHeight(), cap)      # 屏幕真放不下时只能夹到上限

    def test_minimum_height_follows_narrower_widths(self):
        """内容需要的高度随宽度变化（窄窗要更高），最小高度要跟着涨。"""
        self.w.resize(1000, 900)
        pump(40)
        wide_need = self.content_need()
        self.w.resize(720, 900)
        pump(40)
        narrow_need = self.content_need()
        self.assertEqual(self.w.minimumHeight(),
                         min(max(wide_need, narrow_need, 700), self.screen_cap_h()))

    def test_min_width_does_not_grow_with_the_window(self):
        """清单最宽的一行决定下限，路径框当前宽度不能让最大化后的窗口无法还原。"""
        w = self.w
        with self.screen_size(2048, 1300):
            w.resize(1000, 1080)
            pump(60)
            base = w.minimumWidth()
            widths = []
            for i, strip in enumerate(w._list_strips):
                w.tabs.setCurrentIndex(i, animate=False)
                pump(15)
                row = strip.row
                buttons = [row.itemAt(j).widget() for j in range(row.count()) if row.itemAt(j).widget()]
                padding = w.width() - strip.viewport().width()
                widths.append(padding + sum(b.width() for b in buttons) + (len(buttons) - 1) * row.spacing())
                self.assertEqual(strip.horizontalScrollBar().maximum(), 0)
            self.assertEqual(base, max(720, *widths))
            w.resize(1600, 1200)
            pump(60)
            self.assertEqual(w.minimumWidth(), base)
            w.resize(1000, 1080)
            pump(60)
            self.assertEqual(w.minimumWidth(), base)
            self.assertEqual(w.width(), max(base, 1000))

    def test_narrow_screen_scrolls_only_the_single_button_row(self):
        from PySide6.QtTest import QTest

        w = self.w
        with self.screen_size(680, 800):
            w.resize(400, 400)
            pump(60)
            self.assertEqual(w.minimumSize(), QtCore.QSize(612, 720))
            self.assertEqual(w._main_scroll.horizontalScrollBar().maximum(), 0)
            outer = w._main_scroll.verticalScrollBar()
            self.assertGreater(outer.maximum(), 0)
            page_height = w.tabs.pages.height()
            for i, editor in enumerate((w.mod_text, w.config_text, w.extra_text)):
                with self.subTest(page=i):
                    w.tabs.setCurrentIndex(i, animate=False)
                    pump(20)
                    self.assertEqual(w.tabs.pages.height(), page_height)
                    strip = w._list_strips[i]
                    view = strip.viewport()
                    bar = strip.horizontalScrollBar()
                    self.assertTrue(bar.isVisible())
                    self.assertGreater(bar.maximum(), 0)
                    buttons = [strip.row.itemAt(j).widget() for j in range(strip.row.count())
                               if strip.row.itemAt(j).widget()]
                    for left, right in zip(buttons, buttons[1:]):
                        self.assertEqual(left.y(), right.y())
                        self.assertGreater(right.x() - left.geometry().right(), strip.row.spacing())
                    origin = editor.mapTo(w, QtCore.QPoint())
                    # QTest 给窗口发滚轮用物理像素，命中真实按钮，覆盖子控件的事件传递。
                    pos = buttons[0].mapTo(w, buttons[0].rect().center())
                    self.assertIs(w.childAt(pos), buttons[0])
                    outer_y = outer.value()
                    for pixels, angle in ((0, -120), (-12, 0)):
                        bar.setValue(0)
                        QTest.wheelEvent(w.windowHandle(), pos * w.devicePixelRatioF(),
                                         QtCore.QPoint(0, angle), QtCore.QPoint(pixels, 0))
                        self.assertGreater(bar.value(), 0)
                        self.assertEqual(outer.value(), outer_y)
                    for position, button in ((0, buttons[0]), (bar.maximum(), buttons[-1])):
                        bar.setValue(position)
                        pos = button.mapTo(view, QtCore.QPoint())
                        self.assertTrue(view.rect().contains(QtCore.QRect(pos, button.size())))
                    self.assertEqual(editor.mapTo(w, QtCore.QPoint()), origin)
            outer.setValue(outer.maximum())
            self.assertLessEqual(w.bottom_bar.mapTo(w, w.bottom_bar.rect().bottomRight()).y(), w.height() - 1)
            w.resize(1600, 1200)
            pump(60)
            self.assertEqual(outer.maximum(), 0)
            self.assertEqual(outer.value(), 0)
            self.assertEqual(w._list_strips[-1].horizontalScrollBar().maximum(), 0)

    def test_single_pixel_overflow_on_a_short_screen(self):
        """只有竖条也占掉宽度后仍放不下时，才给按钮行加横条。"""
        from math import ceil

        w = self.w
        with self.screen_size(2048, 800):
            w.resize(400, 400)
            pump(60)
            widest = max(w._list_strips, key=lambda s: s.row.minimumSize().width())
            w.tabs.setCurrentIndex(w._list_strips.index(widest), animate=False)
            pump(20)
            self.assertGreater(w._main_scroll.verticalScrollBar().maximum(), 0)
            self.assertEqual(widest.viewport().width(), widest.row.minimumSize().width())
            self.assertEqual(widest.horizontalScrollBar().maximum(), 0)
            width, height = w.width(), widest.viewport().height()
        with self.screen_size(ceil((width - 1) / 0.9), 800):
            w.resize(400, 400)
            pump(60)
            self.assertEqual(w.width(), width - 1)
            self.assertEqual(widest.horizontalScrollBar().maximum(), 1)
            self.assertEqual(widest.viewport().height(), height)
            w.resize(width, w.height())
            pump(40)
            self.assertEqual(widest.horizontalScrollBar().maximum(), 0)
            self.assertEqual(widest.height(), height)

    def test_button_preferences_recalculate_the_minimum_width(self):
        w = self.w
        with self.screen_size(2048, 1300):
            w.resize(1250, 1080)
            pump(60)
            base = w.minimumWidth()
            w.config["buttons_hidden"] = [k for group in ("mods", "config", "extra")
                                          for k in w._btn_rows[group]["keys"][2:]]
            w.config["button_order"] = {"mods": ["add_mods", "mod_magnify"]}
            w._apply_button_prefs()
            pump(40)
            reduced = w.minimumWidth()
            self.assertLess(reduced, base)
            self.assertIs(w._list_strips[0].row.itemAt(0).widget(), w._btn_widgets["add_mods"])
            w.resize(400, 1080)
            pump(40)
            self.assertEqual(w.minimumWidth(), reduced)
            w.config["buttons_hidden"] = []
            w._apply_button_prefs()
            pump(60)
            self.assertEqual(w.minimumWidth(), base)
            self.assertEqual(w.width(), base)

    def test_expanded_warning_takes_only_its_wrapped_height(self):
        w = self.w
        with self.screen_size(2048, 1400), mock.patch("ui.qt_main.window.save_raw_config"):
            w.resize(400, 400)
            pump(60)
            initial = w.minimumHeight()
            self.assertEqual(w.height(), initial)
            w.pack_warning_bar.set_collapsed(False)
            pump(60)
            self.assertGreater(w.minimumHeight(), initial)
            self.assertEqual(w.height(), w.minimumHeight())
            self.assertEqual(w.minimumHeight(), self.content_need())
            self.assertEqual(w._main_scroll.verticalScrollBar().maximum(), 0)
            w.pack_warning_bar.set_collapsed(True)
            pump(60)
            self.assertEqual(w.minimumHeight(), initial)

    def test_window_is_centered_like_tk(self):
        from PySide6 import QtWidgets as W
        screen = self.w.screen() or W.QApplication.primaryScreen()
        if screen is None:
            self.skipTest("没有屏幕信息")
        av = screen.availableGeometry()
        want_x = av.x() + max(0, (av.width() - self.w.width()) // 2)
        self.assertEqual(self.w.x(), want_x)

    def test_history_returns_a_snapshot_not_the_live_deque(self):
        """探测线程会在后台往同一个 deque 里 append，直接遍历会抛「deque mutated」。"""
        import collections
        from ui.qt_main.bottom_bar import SparkLine
        live = collections.deque([(1.0, 20), (2.0, 30)])
        with mock.patch("ui.mw_net.rtt_history", lambda: live):
            got = SparkLine._history()
        self.assertIsInstance(got, list)
        live.append((3.0, 40))                     # 快照之后的写入不应影响返回值
        self.assertEqual(got, [(1.0, 20), (2.0, 30)])
        self.assertEqual(len(live), 3)


if __name__ == "__main__":
    unittest.main()
