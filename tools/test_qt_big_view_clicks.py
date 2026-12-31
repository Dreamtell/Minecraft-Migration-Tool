"""Qt 放大查看的单击与双击，走真实视口事件，包括系统送来的 DblClick。"""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))


def setUpModule():
    global app, view, QtCore, QtGui
    from _testcfg import use_temp_config, install_qt_autorelease
    use_temp_config("mctool-card-click-")
    os.environ.update(QT_QPA_PLATFORM="offscreen", MCTOOL_LANG="zh")
    from ui import qt_big_view as view
    from PySide6 import QtCore, QtGui
    app = view.QtWidgets.QApplication.instance() or view.QtWidgets.QApplication([])
    install_qt_autorelease()


class DiffApplyTests(unittest.TestCase):
    def setUp(self):
        from ui.qt_diff_view import QtDiffView
        from utils.theme import LIGHT_THEME
        self.apply = Mock()
        rows = [(name, status, name, "1", "", "", "", "", "") for name, status in
                [("new.jar", "新增"), ("up.jar", "更新"), ("down.jar", "降级"),
                 ("target.jar", "目标独有")]]
        self.diff = QtDiffView(rows, LIGHT_THEME, apply_callback=self.apply)
        self.addCleanup(self.diff.close)

    def test_diff_theme_recolors_overview_cards_and_toolbar(self):
        from utils.theme import DARK_THEME
        win = self.diff
        before = win.overview._colors
        win.set_theme(DARK_THEME)
        self.assertNotEqual(before, win.overview._colors)
        self.assertEqual(win.overview._colors, win.store.overview_colors())
        self.assertEqual(win.overview.theme, DARK_THEME)
        self.assertEqual(win.scroll_progress.theme, DARK_THEME)
        self.assertEqual(win.cards.viewport().palette().base().color().name(), DARK_THEME["bg"])
        for button in win.frame.findChildren(view.AnimButton):
            self.assertEqual(button.theme, DARK_THEME)

    def test_diff_uses_the_same_slide_and_preserves_selection(self):
        from PySide6.QtTest import QTest
        win = self.diff
        win.show()
        app.processEvents()
        before = win.store.checked_data()
        pos = win.cards.visualRect(win.card_model.index(0, 0)).center()
        QTest.mouseClick(win.cards.viewport(), QtCore.Qt.RightButton, pos=pos)
        layer = win.pages.reveal
        for opening in (True, False):
            if not opening:
                win.pages.detail.close_btn.click()
            self.assertTrue(layer.isVisible())
            self.assertEqual(layer.anim.duration(), 210)
            layer.anim.setCurrentTime(70)
            self.assertAlmostEqual(layer.progress, 4 / 27 if opening else 23 / 27)
            layer.anim.setCurrentTime(210)
        self.assertIsNone(win.pages.detail)
        self.assertEqual(win.store.checked_data(), before)
        self.apply.assert_not_called()

    def test_apply_all_includes_hidden_source_rows_only(self):
        self.diff._set_checked(lambda it: True)
        self.assertIn("可应用&nbsp;3", self.diff.summary.text())
        self.diff.store.query = "target"
        self.diff.store.rebuild()
        self.diff.btn_apply.click()
        self.apply.assert_called_once_with(["new.jar", "up.jar", "down.jar"])

    def test_target_only_preserves_list_and_window(self):
        self.diff.show()
        self.diff.btn_only.click()
        self.assertIn("可应用&nbsp;0", self.diff.summary.text())
        with patch.object(view.QtWidgets.QMessageBox, "warning") as warning:
            self.diff.btn_apply.click()
        self.apply.assert_not_called()
        self.assertIn("目标独有", warning.call_args.args[2])
        self.assertTrue(self.diff.isVisible())

    def test_filter_actions_preserve_hidden_without_adding_downgrades(self):
        self.diff.search.setText("up.jar")
        self.diff.btn_all.click()  # within the debounce period
        self.assertEqual(self.diff.store.checked_data(), ["new.jar", "up.jar"])
        self.assertIn("另有&nbsp;1", self.diff.summary.text())
        self.diff.btn_none.click()
        self.assertEqual(self.diff.store.checked_data(), ["new.jar"])
        self.diff.search.setText("not-found")
        self.diff.btn_upd.click()
        self.diff.btn_apply.click()
        self.apply.assert_called_once_with(["new.jar"])

    def test_icon_priority_tracks_filter_and_async_completion(self):
        import threading
        win = self.diff
        win._icon_queue = {i: it.name for i, it in enumerate(win.store.items)}
        win.store.set_query("down")
        worker = []

        def decode(path):
            worker.append(threading.get_ident())
            return path + ".png"

        with patch.object(win, "_schedule_icon"), patch("core.scanner.get_mod_icon", decode):
            win._icon_tick()
            item, future = win._icon_pending
            self.assertEqual(future.result(3), "down.jar.png")
            self.assertNotEqual(worker[0], threading.get_ident())
            win.store.set_query("new")
            win._icon_tick()
            self.assertEqual(item.icon_path, "down.jar.png")
            self.assertEqual(win._icon_pending[1].result(3), "new.jar.png")
            win.close()
            win._icon_tick()
            self.assertIsNone(win._icon_pending)


class CardClickTests(unittest.TestCase):
    def setUp(self):
        from utils.theme import LIGHT_THEME
        self.addCleanup(app.setDoubleClickInterval, app.doubleClickInterval())
        app.setDoubleClickInterval(500)
        self.win = view.QtBigView([f"{i}.jar" for i in range(25)], True, "", "mods",
                                  LIGHT_THEME, online_tags=False)
        self.addCleanup(self.win.close)
        self.win._open_detail = Mock()
        self.win.show()
        app.processEvents()
        self.cards = self.win.cards
        self.pos = self.cards.visualRect(self.win.card_model.index(0, 0)).center()

    def send(self, event_type, stamp, pos):
        left = QtCore.Qt.LeftButton
        buttons = QtCore.Qt.NoButton if event_type == QtCore.QEvent.MouseButtonRelease else left
        event = QtGui.QMouseEvent(event_type, QtCore.QPointF(pos),
                                  QtCore.QPointF(self.cards.viewport().mapToGlobal(pos)),
                                  left, buttons, QtCore.Qt.NoModifier)
        event.setTimestamp(stamp)
        app.sendEvent(self.cards.viewport(), event)

    def click(self, stamp, pos=None, native_double=False):
        pos = self.pos if pos is None else pos
        kind = QtCore.QEvent.MouseButtonDblClick if native_double else QtCore.QEvent.MouseButtonPress
        self.send(kind, stamp, pos)
        self.send(QtCore.QEvent.MouseButtonRelease, stamp + 30, pos)

    def test_overview_keeps_missing_and_failed_red_when_checked(self):
        store = self.win.store
        store.at(0).status = "❌ 缺失"
        store.at(1).status = "✅ 存在"
        store.at(1).failed = True
        store.at(2).status = "✅ 存在"
        self.win._refresh_overview()
        red = self.win.theme["fail_fg"]
        blue = self.win.theme["card_sel_bar"]
        self.click(1000)
        self.assertTrue(store.at(0).checked)
        self.assertEqual(self.win.overview._colors[0], red)
        self.win._on_check("all")
        self.assertEqual(self.win.overview._colors[:3], [red, red, blue])
        self.win._on_check("none")
        self.assertEqual(self.win.overview._colors[:2], [red, red])

    def test_slow_native_double_is_two_immediate_toggles(self):
        self.click(1000)
        self.assertTrue(self.win.store.at(0).checked)
        self.click(1250, native_double=True)
        self.win._open_detail.assert_not_called()
        self.assertFalse(self.win.store.at(0).checked)
        self.assertEqual(app.doubleClickInterval(), 500)

    def test_fast_double_restores_selection_and_third_click_works(self):
        self.win.store.set_checked(0, True)
        self.click(1000)
        self.click(1140, native_double=True)
        self.win._open_detail.assert_called_once_with(0)
        self.assertTrue(self.win.store.at(0).checked)
        self.click(1250)
        self.assertFalse(self.win.store.at(0).checked)
        self.win._open_detail.assert_called_once_with(0)

    def test_scroll_breaks_pair_even_on_same_item(self):
        self.click(1000)
        self.cards.verticalScrollBar().setValue(3)
        self.click(1110)
        self.win._open_detail.assert_not_called()
        self.assertFalse(self.win.store.at(0).checked)

    def test_time_and_distance_limits_for_regular_presses(self):
        self.click(1000)
        self.click(1175, self.pos + QtCore.QPoint(5, 0))
        self.win._open_detail.assert_called_once_with(0)
        self.win._open_detail.reset_mock()
        self.click(2000)
        self.click(2176)
        self.click(2300, self.pos + QtCore.QPoint(6, 0))
        self.win._open_detail.assert_not_called()

    def test_second_press_must_finish_on_card_body(self):
        self.click(1000)
        self.send(QtCore.QEvent.MouseButtonDblClick, 1120, self.pos)
        self.win._open_detail.assert_not_called()
        self.send(QtCore.QEvent.MouseButtonRelease, 1150, self.pos + QtCore.QPoint(0, 64))
        self.win._open_detail.assert_not_called()
        self.assertTrue(self.win.store.at(0).checked)
        self.assertFalse(self.win.store.at(1).checked)

    def test_drag_and_distant_clicks_do_not_open_details(self):
        self.send(QtCore.QEvent.MouseButtonPress, 1000, self.pos)
        self.send(QtCore.QEvent.MouseButtonRelease, 1030, self.pos + QtCore.QPoint(19, 0))
        self.click(1120)
        self.click(1250, self.pos + QtCore.QPoint(12, 0))
        self.win._open_detail.assert_not_called()

    def test_adjacent_cards_and_action_icons(self):
        self.win._card_action = Mock()
        self.click(1000)
        rect = self.cards.visualRect(self.win.card_model.index(1, 0))
        self.click(1120, rect.center())
        self.assertEqual(self.win.store.counts()[2], 2)
        action = self.win.card_delegate.actions[0][0]
        self.click(1210, self.win.card_delegate.action_rect(rect, 0).center())
        self.win._card_action.assert_called_once_with(1, action)
        self.win._open_detail.assert_not_called()

    def test_right_click_opens_in_place_and_returns_to_same_position(self):
        from PySide6.QtTest import QTest
        del self.win._open_detail
        bar = self.cards.verticalScrollBar()
        bar.setValue(530)
        pos = QtCore.QPoint(100, 100)
        item = self.win.store.at(self.cards.indexAt(pos).row())
        before = item.checked
        pages = self.win.pages
        QTest.mouseClick(self.cards.viewport(), QtCore.Qt.RightButton, pos=pos)
        detail = pages.detail
        self.assertIs(detail.window(), self.win)
        self.assertIs(pages.item, item)
        self.assertIsNone(app.activePopupWidget())
        self.assertEqual(item.checked, before)
        self.assertFalse(hasattr(detail, "_search_panel"))
        self.assertTrue(pages.reveal.isVisible())
        pages.reveal.anim.setCurrentTime(pages.reveal.anim.duration())
        app.processEvents()
        self.assertEqual(detail.close_btn.visibleRegion().boundingRect(), detail.close_btn.rect())
        with patch.object(self.win, "_on_remove") as remove:
            QTest.keyClick(self.win, QtCore.Qt.Key_Delete)
            remove.assert_not_called()
        with patch.object(view.OnlineSearchDialog, "_auto_searched", True, create=True):
            detail.tabs.setCurrentIndex(1)
            app.processEvents()
            self.assertIs(detail._search_panel.window(), self.win)
            QTest.keyClick(detail._search_panel.entry, QtCore.Qt.Key_Escape)
        pages.reveal.anim.setCurrentTime(pages.reveal.anim.duration())
        self.assertIsNone(pages.detail)
        self.assertEqual(pages.count(), 1)
        self.assertIsNone(pages.reveal.cards)
        self.assertTrue(self.cards.isVisible())
        self.assertEqual(bar.value(), 530)
        self.assertEqual(item.checked, before)

    def test_detail_slide_matches_quick_cards_in_both_directions(self):
        pages = self.win.pages
        layer = pages.reveal
        self.win.card_delegate._intro_frame(.15)
        detail = pages.open_item(3, None)
        self.assertEqual(self.win.card_delegate._intro_t, 1.)
        self.assertEqual(detail.banner._anim.state(), QtCore.QAbstractAnimation.Stopped)
        self.assertEqual(detail.banner._rise, 0.)
        # 用两块不重叠的色标测位移和透明度，避免依赖当前字体、主题或实际屏幕的 DPR。
        def mark(x):
            pm = QtGui.QPixmap(140, 40)
            pm.fill(QtCore.Qt.transparent)
            with QtGui.QPainter(pm) as painter:
                painter.fillRect(x, 12, 8, 8, QtCore.Qt.black)
            return pm

        base = QtGui.QColor(self.win.theme["bg"]).red()
        for opening in (True, False):
            with self.subTest(opening=opening):
                if not opening:
                    pages.back()
                self.assertEqual(layer.anim.duration(), 210)
                self.assertEqual(layer.anim.easingCurve().type(), QtCore.QEasingCurve.InOutCubic)
                for shot in (layer.cards, layer.detail):
                    self.assertEqual(shot.size(), pages.size() * pages.devicePixelRatioF())
                    self.assertEqual(shot.devicePixelRatioF(), pages.devicePixelRatioF())
                layer.cards, layer.detail = mark(10), mark(70)
                for ms, fade in ((70, 4 / 27), (105, .5), (140, 23 / 27)):
                    layer.anim.setCurrentTime(ms)
                    t = fade if opening else 1 - fade
                    self.assertAlmostEqual(layer.progress, t)
                    frame = QtGui.QImage(140, 40, QtGui.QImage.Format_RGB32)
                    with QtGui.QPainter(frame) as painter:
                        layer.draw_content(painter)
                    x = 70 + round(40 * (1 - t))
                    self.assertAlmostEqual(frame.pixelColor(14, 16).red(), base * t, delta=2)
                    self.assertAlmostEqual(frame.pixelColor(x + 4, 16).red(), base * (1 - t), delta=2)
                    self.assertEqual(frame.pixelColor(x - 2, 16).red(), base)
                    self.assertEqual(frame.pixelColor(x + 4, 10).red(), base)
                    self.assertTrue(detail.mask().isEmpty())
                    self.assertEqual(detail.geometry(), pages.rect())
                layer.anim.setCurrentTime(210)
                self.assertTrue(layer.isHidden())
                self.assertIsNone(layer.cards)
                self.assertIsNone(layer.detail)
                if opening:
                    self.assertEqual(detail.banner._anim.state(), QtCore.QAbstractAnimation.Running)
        self.assertIsNone(pages.detail)
        self.assertTrue(self.cards.isVisible())

    def test_detail_return_input_reverses_the_displayed_frame(self):
        from PySide6.QtTest import QTest
        pages = self.win.pages
        layer = pages.reveal
        handle = self.win.windowHandle()
        for mouse in (True, False):
            with self.subTest(mouse=mouse):
                detail = pages.open_item(0, None)
                layer.anim.setCurrentTime(105)
                before = layer.grab().toImage()
                with patch.object(layer, "snapshot", side_effect=AssertionError("折返不应重新截取画面")):
                    if mouse:
                        button = detail.close_btn
                        pos = button.mapTo(self.win, button.rect().center())
                        QTest.mouseClick(handle, QtCore.Qt.LeftButton, pos=pos)
                    else:
                        QTest.keyClick(handle, QtCore.Qt.Key_Escape)
                self.assertEqual(pages.currentIndex(), 0)
                self.assertEqual(layer.progress, .5)
                self.assertEqual(layer.grab().toImage(), before)
                self.assertEqual(layer.anim.duration(), 105)
                layer.anim.setCurrentTime(105)
                self.assertIsNone(pages.detail)
                self.assertFalse(pages.back_key.isEnabled())

    def test_slide_back_button_moving_edge_obeys_release(self):
        from PySide6.QtTest import QTest
        pages = self.win.pages
        layer = pages.reveal
        handle = self.win.windowHandle()
        left = QtCore.Qt.LeftButton
        for action in ("click", "hold", "drag"):
            with self.subTest(action=action):
                button = pages.open_item(0, None).close_btn
                layer.anim.setCurrentTime(105)
                # 画面右移 20px，取实际控件右侧 8px 处。
                pos = button.mapTo(self.win, QtCore.QPoint(button.width() + 7, button.height() // 2))
                self.assertTrue(self.win.rect().contains(pos))
                QTest.mousePress(handle, left, pos=pos)
                self.assertEqual(pages.currentIndex(), 1)
                self.assertTrue(layer.isVisible())
                if action == "hold":
                    layer.anim.setCurrentTime(210)
                elif action == "drag":
                    pos += QtCore.QPoint(0, button.height())
                QTest.mouseRelease(handle, left, pos=pos)
                self.assertEqual(pages.currentIndex(), 1 if action == "drag" else 0)
                if action == "drag":
                    pages.back()
                self.assertEqual(layer.anim.duration(), 210 if action == "hold" else 105)
                layer.anim.setCurrentTime(layer.anim.duration())

    def test_early_search_results_refresh_the_slide_without_restarting(self):
        pages = self.win.pages
        layer = pages.reveal
        with patch.object(view.OnlineSearchDialog, "_auto_searched", True, create=True):
            panel = pages.open_item(0, None, online=True)._search_panel
            layer.anim.setCurrentTime(105)
            first = layer.detail
            panel._on_results([dict(title="Example")], "", "")
            self.assertNotEqual(first.toImage(), layer.detail.toImage())
            self.assertEqual(panel.card_delegate._intro_t, 1.)
            self.assertEqual(layer.progress, .5)
            self.assertTrue(panel.entrance.isHidden())
            self.assertTrue(layer.isVisible())
            pages.back()
            returning = layer.detail
            panel._on_error("offline")
            self.assertIs(returning, layer.detail)
            pages.finish()

    def test_detail_warmup_is_hidden_and_runs_once(self):
        pages = self.win.pages
        with patch.object(view.DetailStack, "_detail_warmed", False), patch.object(
                view, "DetailDialog", wraps=view.DetailDialog) as create:
            pages._warm_detail()
            pages._warm_detail()
            self.assertEqual(create.call_count, 1)
            self.assertTrue(pages._detail_warmed)
        self.assertIsNone(pages.detail)
        self.assertEqual(pages.count(), 1)
        self.assertTrue(self.cards.isVisible())
        self.assertTrue(pages.reveal.isHidden())

    def test_theme_refreshes_cached_selection_and_overview(self):
        from ui.qt_main.accent import palette
        from utils.theme import DARK_THEME
        win = self.win
        item = win.store.at(0)
        item.checked = True
        item.status = "✅ 存在"
        win._refresh_overview()
        index = win.table_model.index(0, 0)
        before = index.data(QtCore.Qt.BackgroundRole)
        before_fg = index.data(QtCore.Qt.ForegroundRole)
        theme = palette(DARK_THEME, "#db4383")
        win.set_theme(theme)
        self.assertTrue(item.checked)
        self.assertNotEqual(index.data(QtCore.Qt.BackgroundRole), before)
        self.assertNotEqual(index.data(QtCore.Qt.ForegroundRole), before_fg)
        self.assertEqual(index.data(QtCore.Qt.ForegroundRole).name(), theme["card_sel_fg"])
        self.assertEqual(win.overview._colors[0], theme["card_sel_bar"])
        self.assertEqual(win.overview.theme, theme)

    def test_reverse_mid_open_then_switch_theme(self):
        from utils.theme import DARK_THEME
        del self.win._open_detail
        self.click(1000)
        self.click(1120, native_double=True)
        pages = self.win.pages
        anim = pages.reveal.anim
        anim.setCurrentTime(80)
        progress = pages.reveal.progress
        self.assertTrue(0 < progress < 1)
        snapshots = pages.reveal.cards, pages.reveal.detail
        pages.layout().invalidate()
        QtCore.QCoreApplication.sendPostedEvents(pages, QtCore.QEvent.LayoutRequest)
        pages.back()
        self.assertTrue(pages.layout().isEnabled())
        self.assertAlmostEqual(anim.startValue(), progress)
        self.assertEqual(pages.reveal.progress, progress)
        self.assertEqual((pages.reveal.cards, pages.reveal.detail), snapshots)
        self.assertEqual(pages.detail.geometry(), pages.rect())
        self.assertTrue(pages.detail.mask().isEmpty())
        anim.setCurrentTime(anim.duration())
        self.assertIsNone(pages.detail)
        self.win._card_action(0, "info")
        self.win.set_theme(DARK_THEME)
        self.assertTrue(pages.reveal.isHidden())
        self.assertEqual(pages.detail.y(), 0)
        self.assertEqual(pages.detail.theme, DARK_THEME)
        pages.detail.close_btn.click()
        self.win.resize(self.win.width() + 7, self.win.height())
        app.processEvents()
        self.assertIsNone(pages.detail)
        self.assertEqual(pages.count(), 1)

    def test_diff_right_click_uses_jar_path_without_changing_note(self):
        from PySide6.QtTest import QTest
        from ui.qt_diff_view import QtDiffView
        from utils.theme import DARK_THEME
        diff = QtDiffView([("sample.jar", "新增", "", "1", "note", "", "", "", "D:/sample.jar")],
                          DARK_THEME)
        self.addCleanup(diff.close)
        diff.show()
        app.processEvents()
        with patch.object(diff, "_schedule_icon") as schedule, patch.object(
                diff.cards, "_sw_busy", return_value=True):
            diff._icon_queue = [0]
            diff._icon_tick()
            schedule.assert_called_once()
            self.assertEqual(diff._icon_queue, [0])
        pos = diff.cards.visualRect(diff.card_model.index(0, 0)).center()
        with patch.object(view.fx, "anim_scale", return_value=0), patch.object(
                diff.pages.reveal, "snapshot", side_effect=AssertionError("关闭动画时不应截取画面")):
            QTest.mouseClick(diff.cards.viewport(), QtCore.Qt.RightButton, pos=pos)
            self.assertTrue(diff.pages.reveal.isHidden())
            self.assertEqual(diff.pages.detail.path_field.text(), "D:/sample.jar")
            self.assertEqual(diff.store.at(0).path, "note")
            self.assertTrue(diff.store.at(0).checked)
            diff.pages.detail.close_btn.click()
            self.assertIsNone(diff.pages.detail)
            self.assertTrue(diff.cards.isVisible())

    def test_config_keeps_file_actions(self):
        from utils.theme import LIGHT_THEME
        win = view.QtBigView(["a.cfg"], False, "", "config", LIGHT_THEME, online_tags=False)
        self.addCleanup(win.close)
        win.show()
        app.processEvents()
        with patch.object(win, "_row_menu") as menu:
            win.cards.customContextMenuRequested.emit(QtCore.QPoint(60, 40))
            menu.assert_called_once()
        self.assertIsNone(win.pages.detail)
        self.assertIsNone(win.pages.reveal)
