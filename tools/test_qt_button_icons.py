"""按钮图标的分层绘制、共享节拍及空闲让路。"""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["MCTOOL_LANG"] = "zh"
from _testcfg import install_qt_autorelease, use_temp_config

use_temp_config("mct-btn-motion-")
install_qt_autorelease()

from PySide6 import QtCore, QtGui, QtWidgets
from ui import qt_button_icons as icons
from ui.qt_main.grad_button import GradientButton
from ui.qt_scroll_clock import ScrollClock
from utils import fx

app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class ButtonIconTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(fx.set_level, fx.current())
        fx.set_level("standard")
        self.win = QtWidgets.QWidget()
        self.win.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
        self.row = QtWidgets.QVBoxLayout(self.win)

    def tearDown(self):
        self.win.hide()
        self.win.deleteLater()
        app.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)

    def show(self, *buttons):
        for btn in buttons:
            self.row.addWidget(btn)
        self.win.show()
        app.processEvents()
        for btn in buttons:
            btn.setAttribute(QtCore.Qt.WA_UnderMouse, False)
            btn.grab()
        self.assertFalse(any(c.isActive() for c in self.win.findChildren(icons._IconClock)))

    def hover(self, btn):
        btn.setAttribute(QtCore.Qt.WA_UnderMouse)
        btn.grab()
        return self.win._button_icon_clock

    def test_motion_is_local_and_preserves_label_and_static_face(self):
        btn = GradientButton("📂 Open directory")
        self.show(btn)
        before = btn.size()
        with patch.object(icons.time, "perf_counter", return_value=1.) as now:
            first = btn.grab().toImage()
            face = btn._face_cache
            now.return_value += .7
            self.assertEqual(first, btn.grab().toImage())
            clock = self.hover(btn)
            self.assertEqual(first, btn.grab().toImage())
            now.return_value += .55
            second = btn.grab().toImage()
        self.assertIs(btn._face_cache, face)
        self.assertNotEqual(first, second)
        region = clock.targets[btn]
        self.assertLess(region.width(), btn.width() // 2)
        x = round((region.right() + 2) * first.devicePixelRatioF())
        self.assertEqual(first.copy(x, 0, first.width() - x, first.height()),
                         second.copy(x, 0, second.width() - x, second.height()))
        self.assertEqual(btn.size(), before)
        self.assertEqual(btn.text(), "📂 Open directory")
        btn.setAttribute(QtCore.Qt.WA_UnderMouse, False)
        self.assertEqual(first, btn.grab().toImage())
        self.assertFalse(clock.isActive())
        self.hover(btn)
        btn.setText("纯文字")
        btn.grab()
        self.assertNotIn(btn, clock.targets)

    def test_shared_clock_yields_to_scroll_and_stops_on_disable_or_hide(self):
        a, b = GradientButton("⚙"), GradientButton("🗑️ 清空")
        plain = GradientButton("打开完整日志")
        self.show(a, b, plain)
        clock = self.hover(a)
        self.assertEqual(set(clock.targets), {a})
        self.assertEqual(len(self.win.findChildren(icons._IconClock)), 1)
        scroll = ScrollClock(self.win)
        with patch.object(a, "update") as update:
            scroll.start(240)
            clock._tick()
            update.assert_not_called()
            scroll.stop()
            clock._tick()
            update.assert_called_once_with(clock.targets[a])
        a.setEnabled(False)
        self.assertFalse(clock.isActive())
        self.assertIs(self.hover(b), clock)
        self.assertEqual(set(clock.targets), {b})
        b.hide()
        self.assertFalse(clock.isActive())
        a.setEnabled(True)
        self.hover(a)
        self.assertTrue(clock.isActive())

    def test_independent_background_clocks_do_not_animate_unhovered_icons(self):
        from ui.qt_main.grad_button import HoloGradientButton, RadarGradientButton
        chunk = self.win.chunk_btn = GradientButton("区块管理")
        scan = HoloGradientButton("🔍 扫描差异")
        radar = RadarGradientButton("🩺 崩溃诊断")
        self.show(chunk, scan, radar)
        terrain = chunk._terrain
        with patch.object(icons.time, "perf_counter", return_value=5.) as now, \
                patch.object(terrain, "_paint_block", wraps=terrain._paint_block) as block, \
                patch.object(icons, "_sprite", wraps=icons._sprite) as sprite:
            for hovered in (False, True, False):
                for btn in (chunk, scan, radar):
                    btn.setAttribute(QtCore.Qt.WA_UnderMouse, hovered)
                    btn.grab()
                    now.return_value += .6
                    btn.grab()
                    if btn is chunk:
                        self.assertEqual(block.call_args.args[2] != 0., hovered)
                    else:
                        self.assertEqual(sprite.call_args.args[3] != 0, hovered)
        self.assertFalse(self.win.findChildren(icons._IconClock))

    def test_diagnostic_wave_moves_across_the_display(self):
        def frame(n):
            return icons._sprite("🩺", 22, "#ffffff", n).toImage()

        first, moved = frame(0), frame(9)
        changed = [x for x in range(22) if any(
            first.pixel(x, y) != moved.pixel(x, y) for y in range(22))]
        self.assertGreaterEqual(len(changed), 10)
        self.assertEqual(first, frame(36))

    def test_effect_level_off_and_resume(self):
        btn = GradientButton("☀", icon="sun", icon_only=True)
        self.show(btn)
        clock = self.hover(btn)
        fx.set_level("off")
        icons.sync_effects()
        self.assertFalse(clock.isActive())
        with patch.object(icons.time, "perf_counter", return_value=0.) as now:
            first = btn.grab().toImage()
            now.return_value = .7
            self.assertEqual(first, btn.grab().toImage())
        fx.set_level("light")
        icons.sync_effects()
        self.assertTrue(clock.isActive())
        self.assertEqual(clock.interval(), 66)

    def test_native_controls_keep_badges_and_click_signals(self):
        bell = icons.IconToolButton()
        bell.setText("🔔 12")
        btn = icons.IconButton("↑ 上移")
        self.show(bell, btn)
        clock = self.hover(bell)
        self.assertEqual(set(clock.targets), {bell})
        app.sendEvent(bell, QtCore.QEvent(QtCore.QEvent.Leave))
        self.assertFalse(clock.isActive())
        self.hover(btn)
        self.assertEqual(set(clock.targets), {btn})
        calls = []
        bell.clicked.connect(lambda: calls.append(bell.text()))
        bell.click()
        self.assertEqual(calls, ["🔔 12"])
        self.assertEqual(btn.text(), "↑ 上移")

    def test_settings_arrow_only_updates_its_hit_box_and_stops_on_scroll(self):
        from ui.qt_main.settings import _BtnTree
        from utils.theme import LIGHT_THEME
        tree = _BtnTree()
        tree.set_theme(LIGHT_THEME)
        tree.setFixedSize(460, 180)
        group = QtWidgets.QTreeWidgetItem(tree, ["group"])
        for i in range(20):
            QtWidgets.QTreeWidgetItem(group, [str(i)])
        group.setExpanded(True)
        self.show(tree)
        viewport = tree.viewport()
        area = tree._actions(group.child(0))[1]
        pos = QtCore.QPointF(area.center())
        app.sendEvent(viewport, QtGui.QMouseEvent(QtCore.QEvent.MouseMove, pos, pos,
                      QtCore.Qt.NoButton, QtCore.Qt.NoButton, QtCore.Qt.NoModifier))
        viewport.grab()
        clock = self.win._button_icon_clock
        self.assertEqual(clock.targets[viewport], area)
        tree.hide()
        tree.show()
        viewport.grab()
        self.assertIsNone(tree._hover)
        self.assertFalse(clock.isActive())
        app.sendEvent(viewport, QtGui.QMouseEvent(QtCore.QEvent.MouseMove, pos, pos,
                      QtCore.Qt.NoButton, QtCore.Qt.NoButton, QtCore.Qt.NoModifier))
        viewport.grab()
        self.assertTrue(clock.isActive())
        tree.verticalScrollBar().setValue(20)
        self.assertNotIn(viewport, clock.targets)
        self.assertFalse(clock.isActive())

    def test_toast_close_only_moves_under_the_pointer(self):
        from ui.qt_main.toast import ToastHost
        from utils.theme import LIGHT_THEME
        self.show()
        host = ToastHost(self.win, LIGHT_THEME)
        card = host.show("消息", sticky=True)
        for pos, active in ((card._close_rect().center(), True), (QtCore.QPointF(35, 10), False),
                            (card._close_rect().center(), True)):
            app.sendEvent(card, QtGui.QMouseEvent(QtCore.QEvent.MouseMove, pos, pos,
                          QtCore.Qt.NoButton, QtCore.Qt.NoButton, QtCore.Qt.NoModifier))
            card.grab()
            self.assertEqual(card in self.win._button_icon_clock.targets, active)
            self.assertEqual(self.win._button_icon_clock.isActive(), active)
        card.hide()
        card.show()
        card.grab()
        self.assertFalse(self.win._button_icon_clock.isActive())
        host.clear()

    def test_precheck_close_preserves_confirmation_keys(self):
        from PySide6.QtTest import QTest
        from ui.qt_main import precheck
        from utils.theme import LIGHT_THEME
        for key, expected in ((None, False), (QtCore.Qt.Key_Return, True), (QtCore.Qt.Key_Escape, False)):
            dlg = precheck._Card(self.win, precheck.配色(LIGHT_THEME), "检查",
                                 按钮=[("确定", True, True), ("取消", False, False)])
            dlg._last_value = lambda: False
            dlg.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
            dlg.show()
            close = dlg.findChild(icons.IconToolButton)
            self.assertEqual(close.focusPolicy(), QtCore.Qt.NoFocus)
            if key is None:
                close.setAttribute(QtCore.Qt.WA_UnderMouse)
                close.grab()
                self.assertTrue(dlg._button_icon_clock.isActive())
                QTest.mouseClick(close, QtCore.Qt.LeftButton)
            else:
                QTest.keyClick(dlg, key)
            self.assertIs(dlg.value(), expected)
            dlg.hide()
            dlg.deleteLater()

    def test_card_buttons_only_schedule_the_hovered_action_area(self):
        from ui.qt_big_view import QtBigView
        from utils.theme import DARK_THEME
        view = QtBigView([f"example{i}.jar" for i in range(40)], True, "", "mods",
                         DARK_THEME, online_tags=False)
        self.addCleanup(view.deleteLater)
        self.addCleanup(view.close)
        view.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
        view.show()
        app.processEvents()
        delegate = view.card_delegate
        viewport = view.cards.viewport()
        delegate.hover_row = 0
        delegate._hover_frame(1.)
        viewport.grab()
        self.assertFalse(any(viewport in c.targets for c in view.findChildren(icons._IconClock)))
        delegate.hover_action = delegate.actions[0][0]
        viewport.grab()
        clock = view._button_icon_clock
        first = clock.targets[viewport]
        delegate.hover_action = delegate.actions[1][0]
        viewport.grab()
        self.assertFalse(first.intersects(clock.targets[viewport]))
        viewport.setAttribute(QtCore.Qt.WA_UnderMouse)
        rect = view.cards.visualRect(view.cards.model().index(0, 0))
        pos = delegate.action_rect(rect, 0).center()
        view.cards.verticalScrollBar().setValue(rect.height())
        self.assertNotIn(viewport, clock.targets)
        self.assertTrue(delegate._rehit.isActive())
        with patch.object(QtGui.QCursor, "pos", return_value=viewport.mapToGlobal(pos)):
            delegate._refresh_hover()
        self.assertEqual(delegate.hover_row, 1)
        self.assertEqual(delegate.hover_action, delegate.actions[0][0])
        delegate.hover_at(QtCore.QPoint(15, pos.y()))
        viewport.grab()
        self.assertNotIn(viewport, clock.targets)
        delegate.hover_row = -1
        self.assertNotIn(viewport, clock.targets)

    def test_diff_card_click_after_scroll_uses_new_target(self):
        from PySide6.QtTest import QTest
        from ui.qt_diff_view import QtDiffView
        from utils.theme import DARK_THEME
        data = [(f"example{i}.jar", "新增", "", "1", "", "", "", "") for i in range(40)]
        view = QtDiffView(data, DARK_THEME)
        self.addCleanup(view.deleteLater)
        self.addCleanup(view.close)
        view.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
        view.stack.setCurrentWidget(view.cards)
        view.show()
        app.processEvents()
        rect = view.cards.visualRect(view.card_model.index(0, 0))
        pos = view.card_delegate.action_rect(rect, 0).center()
        view.card_delegate.hover_at(pos)
        view.cards.verticalScrollBar().setValue(rect.height())
        with patch.object(view, "_card_action") as action:
            QTest.mouseClick(view.cards.viewport(), QtCore.Qt.LeftButton, pos=pos)
            action.assert_called_once_with(1, "info")
        self.assertTrue(view.store.at(1).checked)

    def test_tabs_only_animate_one_target_until_locked(self):
        from ui.qt_main.main_tabs import MainTabs
        from utils.theme import DARK_THEME
        tabs = MainTabs(DARK_THEME)
        tabs.addTab(QtWidgets.QWidget(), "📂 模组")
        tabs.addTab(QtWidgets.QWidget(), "📄 config")
        tabs.add_tail("clear", "warn", "🗑 清空", lambda: None)
        self.win.resize(640, 320)
        self.show(tabs)
        bar = tabs.bar
        bar._hover = 0
        bar.grab()
        clock = self.win._button_icon_clock
        first = clock.targets[bar]
        bar._hover, bar._tail_hover = -1, 0
        bar.grab()
        self.assertFalse(first.intersects(clock.targets[bar]))
        tabs.set_locked(True)
        bar.grab()
        self.assertFalse(clock.isActive())

    def test_icons_are_not_static_and_fallback_survives_fractional_scaling(self):
        self.assertEqual(icons.split("🗑️ Clear list"), ("🗑", "Clear list"))
        self.assertEqual(icons.split("options.txt"), ("", "options.txt"))
        self.assertEqual(icons.split("× 12"), ("", "× 12"))
        for text in ("×", "‹", "›"):
            self.assertEqual(icons.split(text), (text, ""))
        for glyph in ("📂", "📋", "🗑", "➕", "🔎", "🩺", "⚙", "moon", "sun",
                      "📥", "📄", "📍", "🚀", "🔔", "📌", "←", "🌐", "⏳", "⤡", "－",
                      "×", "✕", "‹", "›", "↩"):
            with self.subTest(glyph=glyph):
                frames = set()
                for frame in (0, 18, 36, 54):
                    img = icons._sprite(glyph, 23, "#ffffff", frame).toImage()
                    frames.add(bytes(img.constBits()))
                self.assertGreater(len(frames), 1)


if __name__ == "__main__":
    unittest.main()
