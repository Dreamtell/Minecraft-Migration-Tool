"""Qt 列表：把真实滚轮事件发到视口，按固定时间采样，避免受 CI 帧率影响。"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['MCTOOL_LANG'] = 'zh'
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Minecraft迁移工具'))

from _testcfg import install_qt_autorelease, use_temp_config

CFG = use_temp_config('mctool-list-scroll-')
install_qt_autorelease()

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtTest import QTest
from ui.qt_main import crash_page, precheck, preset_menu
from ui.qt_main.smooth import SmoothList, SmoothScrollArea, SmoothTree
from utils.theme import DARK_THEME

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def wheel(view, angle=-120, pixels=0):
    point = QtCore.QPointF(20, 20)
    event = QtGui.QWheelEvent(point, point, QtCore.QPoint(0, pixels), QtCore.QPoint(0, angle),
                              QtCore.Qt.NoButton, QtCore.Qt.NoModifier, QtCore.Qt.NoScrollPhase, False)
    APP.sendEvent(view.viewport(), event)


class ListScrollingTests(unittest.TestCase):
    def check_popup(self, popup, view, distance=48):
        self.addCleanup(popup.deleteLater)
        self.addCleanup(popup.hide)
        popup.show()
        APP.processEvents()
        bar = view.verticalScrollBar()
        self.assertGreater(bar.maximum(), 60)
        bar.setValue(0)
        wheel(view)
        self.assertEqual(bar.value(), 0, '滚轮事件不应同步跳完整格')
        start = view._sw_last
        positions = [0]
        for ms in range(16, 161, 16):
            view.tick_scroll(start + ms / 1000)
            positions.append(bar.value())
        self.assertGreater(positions[1], 0)
        self.assertEqual(positions[-1], distance)
        self.assertTrue(all(0 <= b - a < distance / 3 for a, b in zip(positions, positions[1:])), positions)
        wheel(view, angle=0, pixels=7)
        self.assertEqual(bar.value(), distance - 7)

    def test_precheck_entries(self):
        entries = [('warn', f'item {n}') for n in range(40)]
        card = precheck._Card(None, precheck.配色(DARK_THEME), 'test', 条目=entries)
        self.check_popup(card, card.findChild(QtWidgets.QScrollArea))

    def test_migration_details_are_plain_and_scroll_in_pixels(self):
        text = '\n'.join(f'<b>file {i}</b>' for i in range(80))
        impact = dict(text=text, summary='80', counts=dict(conflict=0))

        def inspect(dlg):
            details = dlg.findChild(QtWidgets.QTextEdit)
            self.assertTrue(details.isReadOnly())
            self.assertEqual(details.toPlainText(), text)
            self.check_popup(dlg, details, details.wheel_px())

        with mock.patch.object(precheck._Card, 'exec', inspect):
            self.assertFalse(precheck.ask_migrate_confirm(None, DARK_THEME, dict(impact=impact)))

    def test_chunk_fields_scroll_and_stop_on_filter(self):
        from ui.qt_main import chunk_tools

        def inspect(dlg):
            table = dlg.findChild(QtWidgets.QTableWidget)
            self.check_popup(dlg, table, table.wheel_px())
            wheel(table)
            self.assertTrue(table._sw_busy())
            dlg.findChild(QtWidgets.QLineEdit).setText('field-30')
            self.assertFalse(table._sw_busy())
            self.assertFalse(table.isRowHidden(30))
            self.assertTrue(table.isRowHidden(31))
            self.assertTrue(table.item(30, 2).flags() & QtCore.Qt.ItemIsEditable)

        fields = [((f'field-{i}',), 'String', 'value') for i in range(100)]
        host = QtWidgets.QWidget()
        self.addCleanup(host.deleteLater)
        with mock.patch.object(chunk_tools.ToolDialog, 'exec', inspect):
            self.assertIsNone(chunk_tools._edit_dialog(host, (0, 0), fields))

    def test_chunk_log_follows_only_while_at_bottom(self):
        from ui.qt_main import chunk_page

        window = chunk_page.ChunkWindow(None, None, None)
        log = window.log_view
        self.assertEqual(log.document().maximumBlockCount(), chunk_page.MAX_LOG_LINES)
        log.setPlainText('\n'.join(str(i) for i in range(45)))
        self.check_popup(window, log, log.wheel_px())
        bar = log.verticalScrollBar()
        pos = bar.value()
        log.selectAll()
        selected = log.textCursor().selectedText()
        bar.setValue(pos)
        window._log('<b>plain</b>')
        self.assertEqual(log.textCursor().selectedText(), selected)
        self.assertEqual(bar.value(), pos)
        self.assertTrue(log.toPlainText().endswith('<b>plain</b>'))
        log.document().setMaximumBlockCount(log.document().blockCount())
        bar.setValue(bar.maximum() // 2)
        anchor = log.cursorForPosition(QtCore.QPoint())
        y = log.cursorRect(anchor).top()
        window._log('new at limit')
        self.assertEqual(log.cursorRect(anchor).top(), y)
        bar.setValue(bar.maximum())
        window._log('follow')
        self.assertEqual(bar.value(), bar.maximum())
        wheel(log, angle=120)
        window._log('stay')
        log.tick_scroll(log._sw_last + .02)
        self.assertLess(bar.value(), bar.maximum())
        log.document().setMaximumBlockCount(3)
        window._log('last')
        self.assertEqual(log.document().blockCount(), 3)
        self.assertTrue(log.toPlainText().endswith('last'))

    def test_preset_folders(self):
        menu = preset_menu.PresetMenu(None, DARK_THEME)
        menu.scroll.setFixedHeight(120)
        self.check_popup(menu, menu.scroll)

    def test_crash_files(self):
        dialog = crash_page.CrashWindow(None, DARK_THEME)
        if not hasattr(dialog, 'files_list'):
            dialog.deleteLater()
            self.skipTest('此版本尚无自选文件列表')
        dialog.files_list.addItems([str(n) for n in range(100)])
        dialog.files_list.show()
        self.check_popup(dialog, dialog.files_list, 60)

    def make_list(self):
        view = SmoothList()
        self.addCleanup(view.deleteLater)
        self.addCleanup(view.hide)
        view.resize(320, 180)
        view.addItems([str(n) for n in range(200)])
        view.show()
        APP.processEvents()
        return view

    def test_card_wheel_distance_and_frame_steps(self):
        from ui.qt_big_view import SmoothCards, CARD_H
        from ui.qt_main import history

        for cls, height in ((SmoothCards, CARD_H),
                            (history.ArchiveListWidget, history.CARD_H + history.CARD_GAP)):
            view = cls()
            self.addCleanup(view.deleteLater)
            self.addCleanup(view.hide)
            view.resize(360, 180)
            rows = [str(i) for i in range(100)]
            if cls is SmoothCards:
                view.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
                view.setModel(QtCore.QStringListModel(rows, view))
            else:
                view.addItems(rows)
            view.show()
            APP.processEvents()
            bar = view.verticalScrollBar()
            for hz in (60, 120, 144, 240):
                with self.subTest(view=cls.__name__, hz=hz):
                    bar.setValue(0)
                    wheel(view)
                    start = view._sw_last
                    values = [0]
                    for frame in range(1, hz // 4 + 1):
                        view.tick_scroll(start + frame / hz)
                        values.append(bar.value())
                    steps = [b - a for a, b in zip(values, values[1:])]
                    self.assertGreaterEqual(min(steps), 0)
                    distance = round(height * 2 / 3) if cls is SmoothCards else height
                    # 三次缓动的峰值速度为平均速度的 1.5 倍。
                    peak = 1.5 * distance / (view.WHEEL_DURATION_S * hz)
                    self.assertLessEqual(max(steps), 1 + peak)
                    self.assertEqual(values[round(.125 * hz)], distance)
                    self.assertEqual(bar.value(), distance)
                    self.assertFalse(view._sw_busy())
                    wheel(view, angle=0, pixels=7)
                    self.assertEqual(bar.value(), distance - 7)
                    bar.setValue(0)
                    for _ in range(3):
                        wheel(view)
                    start = view._sw_last
                    for frame in range(1, hz // 4 + 1):
                        view.tick_scroll(start + frame / hz)
                    self.assertEqual(bar.value(), height * 2 if cls is SmoothCards else height * 3)

    def test_archive_reverse_discards_pending_forward_motion(self):
        from ui.qt_main.history import ArchiveListWidget
        view = ArchiveListWidget()
        self.addCleanup(view.deleteLater)
        self.addCleanup(view.hide)
        view.resize(340, 200)
        view.addItems([str(n) for n in range(100)])
        view.show()
        APP.processEvents()
        bar = view.verticalScrollBar()
        bar.setValue(300)
        for _ in range(3):
            wheel(view)
        view.tick_scroll(view._sw_last + .016)
        position = bar.value()
        wheel(view, angle=120)
        view.tick_scroll(view._sw_last + .016)
        self.assertLess(bar.value(), position)
        self.assertEqual(view._sw_target, position - view.wheel_px())

    def test_archive_press_and_keyboard_stop_inertia_before_selecting(self):
        from ui.qt_main.history import ArchiveListWidget, HistoryCardDelegate
        view = ArchiveListWidget()
        self.addCleanup(view.deleteLater)
        self.addCleanup(view.hide)
        view.setItemDelegate(HistoryCardDelegate(dict, view))
        view.addItems([str(i) for i in range(12)])
        view.resize(340, 430)
        view.show()
        APP.processEvents()
        bar = view.verticalScrollBar()
        for action in ('press', 'key'):
            with self.subTest(action=action):
                view.setCurrentRow(0)
                bar.setValue(0)
                wheel(view, angle=-360)
                view.tick_scroll(view._sw_last + .016)
                self.assertTrue(view._sw_busy())
                before = bar.value()
                point = view.visualItemRect(view.item(1)).center()
                if action == 'press':
                    QTest.mousePress(view.viewport(), QtCore.Qt.LeftButton, pos=point)
                    self.assertFalse(view._sw_busy())
                    QTest.mouseRelease(view.viewport(), QtCore.Qt.LeftButton, pos=point)
                else:
                    QTest.keyClick(view, QtCore.Qt.Key_Down)
                self.assertEqual(view.currentRow(), 1)
                self.assertFalse(view.tick_scroll(view._sw_last + .016))
                self.assertEqual(bar.value(), before)

    def test_card_frame_stall_is_smoothed_at_display_rate(self):
        from ui.qt_big_view import SmoothCards
        view = SmoothCards()
        self.addCleanup(view.deleteLater)
        self.addCleanup(view.hide)
        view.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        view.setModel(QtCore.QStringListModel([str(i) for i in range(200)], view))
        view.show()
        APP.processEvents()
        bar = view.verticalScrollBar()
        for hz in (60, 120, 144, 240):
            with self.subTest(hz=hz), mock.patch("ui.qt_big_view.anim.refresh_hz", return_value=hz):
                bar.setValue(0)
                wheel(view)
                now = view._sw_last
                for frame in range(hz):
                    if frame in (round(hz * .07), round(hz * .14)):
                        wheel(view)
                    stalled = frame == round(hz * .18)
                    now += .035 if stalled else 1 / hz
                    before = bar.value()
                    with mock.patch("ui.qt_big_view.time.perf_counter", return_value=now):
                        view.tick_scroll()
                    if stalled:
                        self.assertGreater(bar.value(), before)
                        self.assertLessEqual(bar.value() - before, 1 + 1100 / hz)
                self.assertEqual(bar.value(), 3 * view.wheel_px())
                self.assertFalse(view._sw_busy())

    def test_continuous_wheel_keeps_moving_between_notches(self):
        view = self.make_list()
        bar = view.verticalScrollBar()
        wheel(view)
        start = view._sw_last
        positions = [bar.value()]
        for frame in range(1, 26):
            if frame in (5, 9, 13, 17):
                wheel(view)
            view.tick_scroll(start + frame * .016)
            positions.append(bar.value())
        steps = [b - a for a, b in zip(positions, positions[1:])]
        self.assertEqual(positions[-1], 300)
        self.assertGreater(min(steps[2:18]), 6, steps)
        self.assertLess(max(steps), 24, steps)
        self.assertFalse(view._sw_busy())

    def test_tree_at_edge_passes_wheel_and_touchpad_to_settings_page(self):
        page = SmoothScrollArea()
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.hide)
        page.resize(350, 180)
        holder = QtWidgets.QWidget()
        holder.resize(310, 1500)
        tree = SmoothTree(holder)
        tree.resize(300, 150)
        tree.addTopLevelItems([QtWidgets.QTreeWidgetItem([str(i)]) for i in range(45)])
        page.setWidget(holder)
        page.show()
        APP.processEvents()
        inner, outer = tree.verticalScrollBar(), page.verticalScrollBar()
        self.assertGreater(inner.maximum(), 0)
        inner.setValue(inner.maximum())
        # 让 Qt 从顶层窗口分派事件，直接 sendEvent(viewport) 不会冒泡。
        pos = tree.viewport().mapTo(page, QtCore.QPoint(30, 30))
        QTest.wheelEvent(page.windowHandle(), pos, QtCore.QPoint(), QtCore.QPoint(0, -3))
        self.assertEqual(outer.value(), 3)
        QTest.wheelEvent(page.windowHandle(), pos, QtCore.QPoint(0, -120))
        for _ in range(8):
            page.tick_scroll(page._sw_last + .016)
        self.assertEqual(outer.value(), 51)
        self.assertFalse(tree._sw_busy())

    def test_high_resolution_wheel_preserves_fractional_pixels(self):
        view = self.make_list()
        for _ in range(120):
            wheel(view, angle=-1)  # 每次只有半像素，一共一格。
            view.tick_scroll(view._sw_last + .008)
        for _ in range(8):
            view.tick_scroll(view._sw_last + .016)
        self.assertEqual(view.verticalScrollBar().value(), 60)
        self.assertFalse(view._sw_busy())

    def test_log_append_does_not_interrupt_scrolling_up(self):
        from ui.qt_main.window import QtMainWindow
        with mock.patch.object(QtMainWindow, '_probe_network'):
            window = QtMainWindow()
            self.addCleanup(window.deleteLater)
            self.addCleanup(window.hide)
            self.addCleanup(window._close_session_log)
            window.show()
            view = window.log_text
            view.setPlainText('line\n' * 150)
            APP.processEvents()
            bar = view.verticalScrollBar()
            self.assertGreater(bar.maximum(), 500)
            for at_end in (False, True):
                with self.subTest(at_end=at_end):
                    start = bar.maximum() if at_end else 400
                    bar.setValue(start)
                    wheel(view, angle=120)
                    for _ in range(10):
                        window.log('next line', 'PLAIN')
                        view.tick_scroll(view._sw_last + .016)
                    self.assertEqual(bar.value(), start - view.wheel_px())
                    self.assertFalse(view._sw_busy())

    def test_delayed_frame_does_not_jump_to_end(self):
        view = self.make_list()
        wheel(view)
        view.tick_scroll(view._sw_last + .090)
        self.assertTrue(0 < view.verticalScrollBar().value() < 30)
        wheel(view, angle=0, pixels=-7)
        self.assertFalse(view._sw_busy())

    def test_external_jump_wins_over_pending_scroll(self):
        view = self.make_list()
        # 历史窗会在首次滚动前刷新列表并取消动画，不能因此漏装滚动条信号。
        view._sw_cancel()
        wheel(view)
        view.tick_scroll(view._sw_last + .016)
        view.verticalScrollBar().setValue(400)
        view.tick_scroll(view._sw_last + .016)
        self.assertEqual(view.verticalScrollBar().value(), 400)
        self.assertFalse(view._sw_busy())


if __name__ == '__main__':
    unittest.main(verbosity=2)
