"""Motion smoke tests, with the same temporary config as the settings tests."""
import unittest

from test_qt_main_settings_parity import APP, QtCore as C, QtWidgets as W, pump
from PySide6.QtTest import QTest
from ui import qt_motion
from utils import fx


class Feedback(unittest.TestCase):
    def setUp(self):
        self.addCleanup(fx.set_level, fx.current())
        fx.set_level("standard")
        self.assertIs(qt_motion.install(APP), qt_motion.install(APP))
        self.win = W.QDialog()
        self.layout = W.QVBoxLayout(self.win)
        self.addCleanup(self.close)

    def close(self):
        self.win.hide()
        self.win.deleteLater()
        APP.sendPostedEvents(None, C.QEvent.DeferredDelete)
        pump(10)

    def show(self, *widgets):
        for widget in widgets:
            self.layout.addWidget(widget)
        self.win.show()
        self.win.activateWindow()
        pump(25)

    def test_input_button_and_idle(self):
        button, edit = W.QPushButton("OK"), W.QLineEdit()
        self.show(button, edit)
        clicks = []
        button.clicked.connect(lambda: clicks.append(1))
        before = button.geometry()
        QTest.mouseClick(button, C.Qt.LeftButton)
        self.assertEqual(clicks, [1])
        layer = button._interaction_accent
        self.assertTrue(layer.isVisible())
        self.assertTrue(layer.testAttribute(C.Qt.WA_TransparentForMouseEvents))
        self.assertEqual(layer.mode, "press")
        self.assertLess(layer.height(), button.height())
        edit.setFocus(C.Qt.TabFocusReason)
        QTest.keyClicks(edit, "Motion")
        pump(30)
        self.assertTrue(edit._interaction_accent.isVisible())
        self.assertEqual(edit.text(), "Motion")
        self.assertEqual(button.geometry(), before)
        self.win.grab()
        pump(600)
        self.assertFalse(any(a.isVisible() for a in self.win.findChildren(qt_motion._Accent)))

    def test_feedback_stays_blue_across_themes_and_custom_accents(self):
        button = W.QPushButton("OK")
        self.show(button)
        for bg, blue in (("#ffffff", "#2563eb"), ("#202020", "#60a5fa")):
            self.win._theme = {"bg": bg, "accent_ink": "#ffffff", "theme_accent": "#ff0000"}
            QTest.mouseClick(button, C.Qt.LeftButton)
            layer = button._interaction_accent
            self.assertEqual(layer.color.name(), blue)
            layer.anim.setCurrentTime(layer.anim.duration() // 3)
            image = layer.grab().toImage()
            pixel = image.pixelColor(image.width() // 2, image.height() // 2)
            self.assertGreater(pixel.blue(), pixel.red())

    def test_completion_lists_and_tabs(self):
        tabs = W.QTabBar()
        tabs.addTab("one")
        tabs.addTab("two")
        view = W.QListWidget()
        view.addItems(["row", "other"])
        bar = W.QProgressBar()
        self.show(view, tabs, bar)
        tabs.setCurrentIndex(1)
        QTest.mouseClick(view.viewport(), C.Qt.LeftButton,
                         pos=view.visualItemRect(view.item(1)).center())
        bar.setValue(100)
        self.assertEqual(view.currentRow(), 1)
        self.assertEqual(tabs.currentIndex(), 1)
        for widget in (view.viewport(), tabs, self.win):
            self.assertIsNone(getattr(widget, "_interaction_accent", None))
        self.assertTrue(bar._interaction_accent.isVisible())
        bar.setValue(0)
        self.assertFalse(bar._interaction_accent.isVisible())
        self.win.hide()
        self.win.show()
        self.assertIsNone(getattr(view.viewport(), "_interaction_accent", None))

    def test_off_and_existing_effects(self):
        from ui.qt_main.chunk_motion import MotionButton
        from ui.qt_main.grad_button import GradientButton
        a = MotionButton("chunk", self.win)
        b = GradientButton("gradient")
        btn = W.QPushButton("plain")
        self.show(a, b, btn)
        for custom in (a, b):
            self.assertFalse(getattr(custom, "_interaction_attached", False))
        fx.set_level("off")
        pump(45)
        QTest.mouseClick(btn, C.Qt.LeftButton)
        self.assertFalse(any(a.isVisible() for a in self.win.findChildren(qt_motion._Accent)))

    def test_history_cards_use_only_their_rounded_selection_border(self):
        from ui.qt_main.history import ArchiveListWidget, HistoryCardDelegate
        view = ArchiveListWidget()
        view.setItemDelegate(HistoryCardDelegate(dict, view))
        view.addItems(["first", "second"])
        self.show(view)
        QTest.mouseClick(view.viewport(), C.Qt.LeftButton,
                         pos=view.visualItemRect(view.item(0)).center())
        self.assertEqual(view.currentRow(), 0)
        self.assertIsNone(getattr(view.viewport(), "_interaction_accent", None))
        QTest.keyClick(view, C.Qt.Key_Down)
        self.assertEqual(view.currentRow(), 1)
        self.assertIsNone(getattr(view.viewport(), "_interaction_accent", None))

    def test_mod_cards_skip_generic_rail_and_keep_solid_viewport(self):
        from ui.qt_big_view import QtBigView
        from utils.theme import DARK_THEME, LIGHT_THEME
        view = QtBigView(["a.jar", "b.jar"], True, "", "mods", DARK_THEME, online_tags=False)
        self.addCleanup(view.close)
        view.show()
        pump(40)
        cards = view.cards
        viewport = cards.viewport()
        self.assertTrue(viewport.autoFillBackground())
        index = cards.model().index(0, 0)
        QTest.mouseClick(viewport, C.Qt.LeftButton, pos=cards.visualRect(index).center())
        self.assertTrue(view.store.at(0).checked)
        cards.clicked.emit(index)
        QTest.keyClick(cards, C.Qt.Key_Down)
        self.assertIsNone(getattr(viewport, "_interaction_accent", None))
        view.set_theme(LIGHT_THEME)
        pump(20)
        self.assertTrue(viewport.autoFillBackground())

    def test_feedback_uses_display_interval_and_stops_on_hide(self):
        from unittest.mock import patch
        from ui.qt_main.chunk_motion import MotionButton
        from ui.qt_tabs import PillTabs
        from utils.theme import DARK_THEME
        button = MotionButton("test", self.win)
        tabs = PillTabs(DARK_THEME)
        tabs.add("A")
        tabs.add("B")
        self.show(button, tabs)
        with patch("utils.anim.refresh_hz", return_value=144):
            from PySide6.QtGui import QEnterEvent
            pos = C.QPointF(button.rect().center())
            APP.sendEvent(button, QEnterEvent(pos, pos, pos))
            tabs.set_current(1)
            QTest.mousePress(button, C.Qt.LeftButton)
            qt_motion._play(self.win, "edge", C.QRect(0, 0, 100, 3))
            for anim in (tabs._anim, button._hover, button._wave, self.win._interaction_accent.anim):
                self.assertEqual(anim._timer.interval(), 7)
        QTest.mouseRelease(button, C.Qt.LeftButton)
        self.win.hide()
        self.assertEqual(button._wave.state(), C.QAbstractAnimation.Stopped)
        self.assertEqual(button._hover.currentValue(), 0.)

    def test_keyboard_scroll_and_reopen(self):
        view = W.QTreeWidget()
        for i in range(50):
            W.QTreeWidgetItem(view, [str(i)])
        self.show(view)
        view.setCurrentItem(view.topLevelItem(0))
        QTest.keyClick(view, C.Qt.Key_Down)
        self.assertEqual(view.currentIndex().row(), 1)
        self.assertIsNone(getattr(view.viewport(), "_interaction_accent", None))
        view.verticalScrollBar().setValue(10)
        QTest.keyClick(view, C.Qt.Key_End)
        self.assertEqual(view.currentIndex().row(), 49)
        self.win.hide()
        self.win.show()
        self.assertIsNone(getattr(view.viewport(), "_interaction_accent", None))

    def test_menu_combo_and_slider(self):
        combo, slider = W.QComboBox(), W.QSlider(C.Qt.Horizontal)
        combo.addItems(["one", "two"])
        self.show(combo, slider)
        combo.activated.emit(1)
        slider.sliderReleased.emit()
        for widget in (combo, slider):
            self.assertIsNone(getattr(widget, "_interaction_accent", None))
        menu = W.QMenu(self.win)
        first = menu.addAction("a")
        last = menu.addAction("b")
        menu.popup(self.win.pos())
        menu.setActiveAction(first)
        menu.setActiveAction(last)
        self.assertIs(menu.activeAction(), last)
        self.assertIsNone(getattr(menu, "_interaction_accent", None))
        menu.hide()

    @staticmethod
    def enter(widget):
        from PySide6.QtGui import QEnterEvent
        pos = C.QPointF(widget.rect().center())
        APP.sendEvent(widget, QEnterEvent(pos, pos, pos))

    def test_hover_is_local_to_unanimated_buttons_and_explicit_links(self):
        from ui.qt_button_icons import IconButton
        from ui.qt_main.crash_page import CrashLink
        from ui.qt_main.pack_warning import _LinkLabel
        button = W.QPushButton("OK")
        edit = W.QLineEdit()
        check = W.QCheckBox("remember")
        edit.setClearButtonEnabled(True)
        edit.setText("abc")
        styled = W.QPushButton("styled")
        styled.setStyleSheet("border-radius: 8px")
        styled.setCheckable(True)
        label = W.QLabel("link")
        label.setCursor(C.Qt.PointingHandCursor)
        swatch = W.QToolButton()
        swatch.setAccessibleName("#123456")
        swatch.setFixedSize(26, 26)
        link = CrashLink()
        link.set_path_available("sample")
        targets = (button, styled, swatch, IconButton("开始分析"), link,
                   _LinkLabel("收起", "#111111", "#eeeeee", "#ffffff"))
        untouched = (check, W.QToolButton(), label, IconButton("📂 打开"))
        self.show(edit, *targets, *untouched)
        for widget in targets:
            with self.subTest(button=widget.text()):
                geometry = widget.geometry()
                self.enter(widget)
                layer = widget._interaction_accent
                self.assertTrue(layer.isVisible())
                self.assertEqual(layer.mode, "edge")
                self.assertEqual(layer.parentWidget(), widget)
                self.assertTrue(layer.testAttribute(C.Qt.WA_TransparentForMouseEvents))
                self.assertTrue(widget.rect().contains(layer.geometry()))
                self.assertEqual(widget.geometry(), geometry)
                APP.sendEvent(widget, C.QEvent(C.QEvent.Leave))
                self.assertFalse(layer.isVisible())
                self.assertEqual(layer.anim.state(), C.QAbstractAnimation.Stopped)
        for widget in (*untouched, *edit.findChildren(W.QToolButton)):
            self.enter(widget)
            self.assertFalse(getattr(widget, "_interaction_attached", False))
            self.assertIsNone(getattr(widget, "_interaction_accent", None))
        QTest.mouseClick(edit, C.Qt.LeftButton)
        self.assertIsNone(getattr(edit, "_interaction_accent", None))
        button.setFocus()
        QTest.keyClick(button, C.Qt.Key_Space)
        self.assertEqual(button._interaction_accent.mode, "press")
        edit.setFocus(C.Qt.BacktabFocusReason)
        self.assertEqual(edit._interaction_accent.mode, "focus")
        button.setFocus()
        self.assertFalse(edit._interaction_accent.isVisible())

    def test_hover_contrasts_with_blue_buttons_and_swatch_colors(self):
        from ui.qt_main.dialog_style import apply_button_styles, set_button_kind
        primary = W.QPushButton("选择文件")
        set_button_kind(primary, "neutral")
        apply_button_styles(self.win)
        swatch = W.QToolButton()
        swatch.setAccessibleName("#367be8")
        swatch.setStyleSheet("background: #367be8")
        self.show(primary, swatch)
        for button in (primary, swatch):
            self.enter(button)
            self.assertGreater(button._interaction_accent.color.lightness(), 210)
        swatch.setStyleSheet("background: #ffe330")
        self.enter(swatch)
        self.assertLess(swatch._interaction_accent.color.lightness(), 90)

    def test_hover_finishes_once_and_stops_on_disable_hide_and_fx_off(self):
        button = W.QPushButton("OK")
        self.show(button)
        self.enter(button)
        layer = button._interaction_accent
        layer.anim.setCurrentTime(layer.anim.duration())
        self.assertFalse(layer.isVisible())
        self.enter(button)
        button.setEnabled(False)
        self.assertFalse(layer.isVisible())
        self.enter(button)
        self.assertFalse(layer.isVisible())
        button.setEnabled(True)
        self.enter(button)
        self.assertTrue(layer.isVisible())
        self.win.hide()
        self.assertFalse(layer.isVisible())
        self.assertEqual(layer.anim.state(), C.QAbstractAnimation.Stopped)
        fx.set_level("off")
        self.win.show()
        self.enter(button)
        self.assertFalse(layer.isVisible())

    def test_message_buttons_have_blue_hover_edges_only(self):
        from PySide6.QtGui import QEnterEvent
        from ui.qt_main.messages import MessageDock
        from utils.theme import LIGHT_THEME, DARK_THEME
        from utils.message_store import MessageStore
        store = MessageStore()
        store.add("测试消息")
        dock = MessageDock(self.win, store, LIGHT_THEME)
        self.show()
        dock.show()
        dock._slide_anim.setCurrentTime(dock._slide_anim.duration())
        for theme, blue in ((LIGHT_THEME, "#2563eb"), (DARK_THEME, "#60a5fa")):
            dock.set_theme(theme)
            for tab in (dock.all_tab, dock.issues_tab, dock.clear_btn):
                pos = C.QPointF(tab.rect().center())
                APP.sendEvent(tab, QEnterEvent(pos, pos, pos))
                layer = tab._interaction_accent
                self.assertTrue(layer.isVisible())
                self.assertEqual(layer.color.name(), blue)
                self.assertEqual(layer.geometry(), C.QRect(5, tab.height()-5, tab.width()-10, 3))
                layer.anim.setCurrentTime(round(layer.anim.duration() * .29))
                img = layer.grab().toImage()
                pixel = img.pixelColor(img.width() // 2, img.height() // 2)
                self.assertGreater(pixel.blue(), pixel.green())
                APP.sendEvent(tab, C.QEvent(C.QEvent.Leave))
                self.assertFalse(layer.isVisible())
        self.enter(dock.clear_btn)
        dock.dismiss()
        self.assertFalse(layer.isVisible())
        self.enter(dock.clear_btn)
        self.assertFalse(layer.isVisible())
        dock.toggle()
        dock._slide_anim.setCurrentTime(dock._slide_anim.duration())
        fx.set_level("off")
        APP.sendEvent(tab, QEnterEvent(pos, pos, pos))
        self.assertFalse(layer.isVisible())
        dock.hide()

    def test_clearing_filtered_messages_stops_hover_and_refreshes_once(self):
        from unittest.mock import patch
        from ui.qt_main.messages import MessageDock
        from utils.theme import LIGHT_THEME
        from utils.message_store import MessageStore
        store = MessageStore()
        store.add("测试消息")
        dock = MessageDock(self.win, store, LIGHT_THEME)
        self.show()
        dock.show()
        dock._slide_anim.setCurrentTime(dock._slide_anim.duration())
        dock.issues_tab.click()
        dock.search.setText("测试")
        button = dock.clear_btn
        button.click()
        self.enter(button)
        layer = button._interaction_accent
        self.assertTrue(layer.isVisible())
        with patch.object(dock, "refresh", wraps=dock.refresh) as refresh:
            button.click()
            refresh.assert_called_once_with()
        self.assertFalse(button.isEnabled())
        self.assertFalse(layer.isVisible())
        self.assertEqual(layer.anim.state(), C.QAbstractAnimation.Stopped)
        dock.hide()

    def test_main_and_settings(self):
        from ui.qt_main.window import QtMainWindow
        from ui.qt_main.settings import SettingsDialog
        from ui.qt_main.history import HistoryDialog
        from ui.qt_main.crash_page import CrashWindow
        main = QtMainWindow()
        try:
            main.show()
            pump(50)
            self.assertTrue(main.mod_text._interaction_attached)
            self.enter(main.bottom_bar.net_badge)
            self.assertTrue(main.bottom_bar.net_badge._interaction_accent.isVisible())
            dlg = SettingsDialog(main, {"theme": "dark"})
            dlg.show()
            pump(30)
            self.assertFalse(getattr(dlg.close_btn, "_interaction_attached", False))
            self.assertFalse(getattr(dlg.search, "_interaction_attached", False))
            main.toggle_message_center()
            dock = main._msg_dock
            dock._slide_anim.setCurrentTime(dock._slide_anim.duration())
            for widget in (dock.list, dock.search, dock.header_close, dock.clear_btn, dock.all_tab):
                self.assertFalse(getattr(widget, "_interaction_attached", False))
            dock.hide()
            self.assertFalse(getattr(dlg._tabs.tabBar(), "_interaction_attached", False))
            dlg._tabs.setCurrentIndex(1)
            pump(40)
            dlg.grab()
            dlg.hide()
            main.grab()
            for window in (HistoryDialog(main), CrashWindow(main)):
                window.show()
                pump(30)
                self.assertIsNone(getattr(window, "_interaction_accent", None))
                window.grab()
                window.hide()
        finally:
            main.hide()
            main._close_session_log()
            main.deleteLater()
            APP.sendPostedEvents(None, C.QEvent.DeferredDelete)

    def test_settings_knob_and_cards(self):
        from ui.qt_main.settings_widgets import OptionCards, SliderRow
        slider = SliderRow(1, 10, 4)
        cards = OptionCards([("a", "A", "First"), ("b", "B", "Next")])
        self.show(slider, cards)
        changes = []
        slider.valueChanged.connect(changes.append)
        QTest.mousePress(slider, C.Qt.LeftButton, pos=C.QPoint(80, 15))
        self.assertFalse(changes)
        pump(35)
        self.assertTrue(slider._glow.currentValue() > 0)
        QTest.mouseRelease(slider, C.Qt.LeftButton, pos=C.QPoint(80, 15))
        self.assertEqual(changes, [slider.value()])
        cards.setValue("b", emit=True)
        pump(50)
        self.assertEqual(cards.value(), "b")
        self.assertGreater(cards._slide.currentValue(), 0)
        self.win.grab()
        cards.setValue("a", emit=True)
        self.win.hide()
        for anim in (cards._slide, slider._glow):
            self.assertEqual(anim.state(), C.QAbstractAnimation.Stopped)
        fx.set_level("off")
        self.win.show()
        cards.setValue("b", emit=True)
        self.assertEqual(cards._slide.state(), C.QAbstractAnimation.Stopped)

    def test_drop_feedback_does_not_intercept_files(self):
        from PySide6 import QtGui as G
        from ui.qt_main.window import ListEdit
        files = []
        edit = ListEdit(on_files=files.extend)
        self.show(edit)
        mime = C.QMimeData()
        mime.setUrls([C.QUrl.fromLocalFile(__file__)])
        args = (C.Qt.CopyAction, mime, C.Qt.LeftButton, C.Qt.NoModifier)
        enter = G.QDragEnterEvent(C.QPoint(8, 8), *args)
        APP.sendEvent(edit.viewport(), enter)
        self.assertTrue(enter.isAccepted())
        layer = edit.viewport()._interaction_accent
        self.assertEqual(layer.mode, "drop")
        drop = G.QDropEvent(C.QPointF(8, 8), *args)
        APP.sendEvent(edit.viewport(), drop)
        self.assertTrue(drop.isAccepted())
        self.assertEqual(files, [mime.urls()[0].toLocalFile()])
        self.assertEqual(layer.mode, "edge")

    def test_large_and_diff_views(self):
        from ui.qt_big_view import QtBigView
        from ui.qt_diff_view import QtDiffView
        from utils.theme import DARK_THEME, LIGHT_THEME
        for view in (QtBigView([], False, "", "test", DARK_THEME, online_tags=False),
                     QtDiffView([], LIGHT_THEME)):
            try:
                view.show()
                pump(40)
                self.assertIsNone(getattr(view, "_interaction_accent", None))
                self.assertTrue(view.cards.property("customRowHighlight"))
                self.assertFalse(getattr(view.cards, "_interaction_attached", False))
                view.stack.setCurrentWidget(view.table)
                pump(20)
                self.assertFalse(getattr(view.table, "_interaction_attached", False))
                view.grab()
            finally:
                view.close()
                view.deleteLater()
                pump(20)


if __name__ == "__main__":
    unittest.main()
