# -*- coding: utf-8 -*-
"""区块管理选区编辑。离屏使用临时世界，选区文件与地图缓存均位于临时目录。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["MCTOOL_LANG"] = "zh"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Minecraft迁移工具"))
sys.path.insert(0, str(ROOT / "tools"))

from _testcfg import flush_deferred_deletes, use_config, use_temp_config  # noqa: E402

CFG = use_temp_config("mctool-qt-chunk-selection-")
CFG.write_text('{"language":"zh","theme":"dark","net_float_on":false}', encoding="utf-8")

import nbtlib  # noqa: E402
from PySide6 import QtCore, QtGui, QtTest, QtWidgets  # noqa: E402

from core.mca.region import Region  # noqa: E402
from core.mca.selection import Selection  # noqa: E402
from ui.qt_main import chunk_page as page  # noqa: E402

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def setUpModule():
    use_config(CFG)


def make_dimension(path, x=0):
    (path / "region").mkdir(parents=True)
    region = Region.open(path / "region" / "r.0.0.mca")
    region.set_chunk(x, nbtlib.File({"DataVersion": nbtlib.Int(3465),
                                    "xPos": nbtlib.Int(x), "zPos": nbtlib.Int(0)}))
    region.save()
    return path


class SelectionEditTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="mca-selection-edit-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        world = make_dimension(self.tmp / "world")
        make_dimension(world / "DIM-1", x=1)
        self.win = page.ChunkWindow(world_dir=world)
        self.addCleanup(self.close_window)
        self.win.show()
        APP.processEvents()
        self.win._on_scan_done(page.scan_selection(world, workers=1), "terrain")
        self.win.preview_map.reset_view()

    def close_window(self):
        self.win.hide()
        self.win.wait_all_workers(5000)
        self.win.deleteLater()
        flush_deferred_deletes()

    def wait_for_files(self):
        timer = QtCore.QElapsedTimer()
        timer.start()
        while self.win._thread is not None and timer.elapsed() < 5000:
            APP.processEvents()
            QtCore.QThread.msleep(2)
        self.assertFalse(self.win.is_busy(), self.win.status_label.text())
        self.assertIsNone(self.win._thread)

    def assert_selection(self, *chunks):
        data = self.win.selection_dump()
        selected = set(Selection.load(data)) if data else set()
        self.assertEqual(selected, set(chunks))
        self.assertEqual(self.win.preview_map.point_count(), len(chunks))
        self.assertEqual(self.win.delete_btn.isEnabled(), bool(chunks))
        self.assertEqual(self.win.save_sel_btn.isEnabled(), bool(chunks))

    def drag(self, button, *xs):
        """默认比例每区块 16 像素，按同一行各区块中心传入完整的按下、移动、释放事件。"""
        widget = self.win.preview_map
        none = QtCore.Qt.NoButton

        def send(kind, x, changed, held):
            pos = QtCore.QPointF(widget.width() / 2 + x * 16 + 8, widget.height() / 2 + 8)
            APP.sendEvent(widget, QtGui.QMouseEvent(
                kind, pos, widget.mapToGlobal(pos), changed, held, QtCore.Qt.NoModifier))

        send(QtCore.QEvent.MouseButtonPress, xs[0], button, button)
        for x in xs[1:]:
            send(QtCore.QEvent.MouseMove, x, none, button)
        send(QtCore.QEvent.MouseButtonRelease, xs[-1], button, none)

    def test_each_drag_and_clear_is_one_undo_step(self):
        w = self.win
        self.assertFalse(w.undo_sel_btn.isEnabled())
        self.drag(QtCore.Qt.LeftButton, 0, 1, 2, 3)
        all_four = ((0, 0), (1, 0), (2, 0), (3, 0))
        ends = ((0, 0), (3, 0))
        self.assert_selection(*all_four)
        self.drag(QtCore.Qt.RightButton, 2, 1)
        self.assert_selection(*ends)
        w.clear_sel_btn.click()
        self.assert_selection()
        for expected in (ends, all_four, ()):
            w.undo_sel_btn.click()
            self.assert_selection(*expected)
        self.assertFalse(w.undo_sel_btn.isEnabled())
        for expected in (all_four, ends, ()):
            w.redo_sel_btn.click()
            self.assert_selection(*expected)
        self.assertFalse(w.redo_sel_btn.isEnabled())

    def test_rect_includes_both_ends_and_new_edit_discards_redo(self):
        w = self.win
        w.select_rect(0, 32, -1, 31)
        self.assert_selection((-1, 31), (0, 31), (-1, 32), (0, 32))
        w.select_rect(-1, 31, -1, 32, selected=False)
        self.assert_selection((0, 31), (0, 32))
        w.undo_selection()
        self.assertTrue(w.redo_sel_btn.isEnabled())
        w._on_map_selection(0, 32, 0, 32, False)
        self.assertFalse(w.redo_sel_btn.isEnabled())
        w.redo_selection()
        self.assert_selection((-1, 31), (0, 31), (-1, 32))

    def test_shortcuts_only_change_history_on_map(self):
        w = self.win
        w.select_rect(2, 3, 2, 3)
        w.preview_map.setFocus()
        APP.processEvents()
        QtTest.QTest.keyClick(w.preview_map, QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier)
        self.assert_selection()
        QtTest.QTest.keyClick(w.preview_map, QtCore.Qt.Key_Y, QtCore.Qt.ControlModifier)
        self.assert_selection((2, 3))
        w.expr_edit.setFocus()
        w.expr_edit.insert("Status")
        QtTest.QTest.keyClick(w.expr_edit, QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier)
        self.assertEqual(w.expr_edit.text(), "")
        self.assert_selection((2, 3))

    def test_coordinate_dialog_and_large_rectangle_guard(self):
        w = self.win
        w.rect_btn.click()
        APP.processEvents()
        dialog = w.findChild(QtWidgets.QDialog)
        self.assertIsNotNone(dialog)
        fields = dialog.findChildren(QtWidgets.QSpinBox)
        buttons = {btn.text(): btn for btn in dialog.findChildren(QtWidgets.QPushButton)}
        for field, value in zip(fields, (-1875000, -1, 1875000, 0)):
            field.setValue(value)
        self.assertFalse(buttons["加选"].isEnabled())
        self.assertFalse(buttons["减选"].isEnabled())
        self.assertFalse(w.select_rect(-1875000, 0, 1875000, 0))
        self.assert_selection()
        fields[0].setValue(-1)
        fields[2].setValue(0)
        buttons["加选"].click()
        self.assert_selection((-1, -1), (-1, 0), (0, -1), (0, 0))
        center = QtCore.QPointF(w.preview_map.width() / 2, w.preview_map.height() / 2)
        self.assertEqual(w.preview_map.block_at(center), (0, 0))
        w.undo_selection()
        self.assert_selection()

    def test_no_op_does_not_drop_redo_or_make_empty_history_steps(self):
        w = self.win
        w.select_rect(0, 0, 0, 0)
        w.select_rect(1, 0, 1, 0)
        w.undo_selection()
        self.drag(QtCore.Qt.LeftButton, 0)
        self.drag(QtCore.Qt.RightButton, 7)
        self.assertTrue(w.redo_sel_btn.isEnabled())
        w.undo_selection()
        self.assert_selection()
        self.assertFalse(w.undo_sel_btn.isEnabled())

    def test_region_drag_and_history_limit(self):
        w = self.win
        w.preview_map.set_scale(2.0)
        self.assertIn("整区域", w.mode_label.text())
        self.drag(QtCore.Qt.LeftButton, 0, 16)
        self.assertEqual(w.preview_map.point_count(), 2048)
        w.undo_selection()
        self.assert_selection()
        for i in range(page.SELECTION_HISTORY + 1):
            w.select_rect(i, 0, i, 0)
        for _ in range(page.SELECTION_HISTORY):
            w.undo_selection()
        self.assert_selection((0, 0))
        self.assertFalse(w.undo_sel_btn.isEnabled())

    def test_rescan_clears_history_only_on_success(self):
        w = self.win
        w.select_rect(1, 1, 1, 1)
        w._on_scan_done({"ok": True, "cancelled": True}, "preview")
        self.assert_selection((1, 1))
        self.assertTrue(w.undo_sel_btn.isEnabled())
        w._on_scan_done(page.scan_selection(w.current_dim_dir(), workers=1), "select_all")
        self.assert_selection((0, 0))
        self.assertFalse(w.undo_sel_btn.isEnabled())
        self.assertFalse(w.redo_sel_btn.isEnabled())

    def test_dimension_switch_discards_both_history_stacks(self):
        w = self.win
        w.select_rect(0, 0, 0, 0)
        w.select_rect(1, 0, 1, 0)
        w.undo_selection()
        self.assertTrue(w.undo_sel_btn.isEnabled())
        self.assertTrue(w.redo_sel_btn.isEnabled())
        w.dim_combo.setCurrentIndex(1)
        self.assertEqual(Path(w.current_dim_dir()), self.tmp / "world" / "DIM-1")
        self.assertIsNone(w.selection_dump())
        self.assertFalse(w.undo_sel_btn.isEnabled())
        self.assertFalse(w.redo_sel_btn.isEnabled())
        w._on_scan_done(page.scan_selection(w.current_dim_dir(), workers=1), "terrain")
        self.assertFalse(w.undo_sel_btn.isEnabled())
        self.assertFalse(w.redo_sel_btn.isEnabled())
        w.undo_selection()
        self.assert_selection()
        w.redo_selection()
        self.assert_selection()

    def test_json_and_csv_replace_selection_and_can_be_undone(self):
        w = self.win
        self.assertTrue(w.load_sel_btn.isEnabled())
        for suffix in (".json", ".csv"):
            with self.subTest(suffix=suffix):
                path = self.tmp / ("跨区选区" + suffix)
                w.select_rect(-1, 31, 0, 31)
                w.save_selection_file(path)
                self.wait_for_files()
                self.assertGreater(path.stat().st_size, 0)
                w.clear_sel_btn.click()
                w.select_rect(7, 8, 7, 8)
                w.load_selection_file(path)
                self.wait_for_files()
                self.assert_selection((-1, 31), (0, 31))
                w.undo_selection()
                self.assert_selection((7, 8))
                w.redo_selection()
                self.assert_selection((-1, 31), (0, 31))
                w.clear_sel_btn.click()

    def test_locate_first_chunk_and_load_identical_file(self):
        w = self.win
        self.assertFalse(w.locate_btn.isEnabled())
        w.select_rect(-91, -100, -90, -99)
        w.preview_map.set_scale(2)
        w.locate_btn.click()
        center = QtCore.QPointF(w.preview_map.width() / 2, w.preview_map.height() / 2)
        self.assertEqual(w.preview_map.chunk_at(center), (-91, -100))
        path = self.tmp / "same.json"
        Selection.load(w.selection_dump()).save(path)
        w.load_selection_file(path)
        self.wait_for_files()
        self.assertIn("未做修改", w.status_label.text())
        w.undo_selection()
        self.assert_selection()

    def test_export_preserves_hand_edited_selection_and_history(self):
        w = self.win
        w.select_rect(0, 0, 0, 0)
        w.select_rect(9, 9, 9, 9)
        w.export_edit.setText(str(self.tmp / "export"))
        with mock.patch.object(w, "_ask_plan", return_value=True):
            w.start_export()
            timer = QtCore.QElapsedTimer()
            timer.start()
            while w.is_busy() and timer.elapsed() < 10000:
                QtTest.QTest.qWait(10)
            self.wait_for_files()
        self.assertTrue((self.tmp / "export" / "region" / "r.0.0.mca").is_file())
        self.assert_selection((0, 0), (9, 9))
        w.undo_selection()
        self.assert_selection((0, 0))

    def test_file_dialog_suffix_and_failed_write(self):
        w = self.win
        w.select_rect(3, -1, 3, -1)
        path = self.tmp / "example.csv"
        with mock.patch.object(QtWidgets.QFileDialog, "getSaveFileName",
                               return_value=(str(path.with_suffix("")), "MCA Selector (*.csv)")):
            w.save_sel_btn.click()
            self.wait_for_files()
        self.assertEqual(path.read_text(encoding="utf-8"), "0;-1;3;-1\n")
        path.write_text("other data", encoding="utf-8")
        w.save_selection_file(path)
        self.wait_for_files()
        self.assertEqual(path.read_text(encoding="utf-8"), "other data")
        self.assertIn("失败", w.status_label.text())
        self.assert_selection((3, -1))
        w.undo_selection()
        self.assert_selection()

    def test_bad_file_keeps_selection_and_redo(self):
        w = self.win
        w.select_rect(-2, 1, -2, 1)
        w.select_rect(0, 0, 0, 0)
        w.undo_selection()
        for name, text in (("bad.json", '{"version":1,'), ("bad.csv", "0;0;0;0\ninvalid")):
            path = self.tmp / name
            path.write_text(text, encoding="utf-8")
            with self.subTest(name=name), mock.patch.object(QtWidgets, "QMessageBox"):
                w.load_selection_file(path)
                self.wait_for_files()
                self.assertIn("失败", w.status_label.text())
                self.assert_selection((-2, 1))
                self.assertTrue(w.redo_sel_btn.isEnabled())
        w.redo_selection()
        self.assert_selection((-2, 1), (0, 0))

    def assert_editing_blocked(self):
        w = self.win
        for button in (w.undo_sel_btn, w.redo_sel_btn, w.clear_sel_btn,
                       w.load_sel_btn, w.save_sel_btn):
            self.assertFalse(button.isEnabled(), button.text())
        before = Selection.load(w.selection_dump()).dump() if w.selection_dump() else None
        path = self.tmp / "other.json"
        Selection.from_chunks([(44, 0)]).save(path)
        for operation in (w.undo_selection, w.redo_selection,
                          lambda: w.select_rect(3, 0, 4, 0),
                          lambda: w._on_map_selection(5, 0, 6, 0, True),
                          lambda: w.load_selection_file(path)):
            operation()
            self.assertEqual(w.selection_dump(), before)

    def test_busy_preserves_selection_and_history(self):
        w = self.win
        w.select_rect(2, 1, 2, 1)
        w.select_rect(1, 1, 1, 1)
        w.undo_selection()
        w._set_busy(True, "preview")
        try:
            self.assert_editing_blocked()
        finally:
            w._set_busy(False)
        self.assert_selection((2, 1))
        w.redo_selection()
        self.assert_selection((1, 1), (2, 1))

    def test_source_map_does_not_restore_or_edit_target_selection(self):
        w = self.win
        w.select_rect(0, 0, 2, 0)
        w.clear_sel_btn.click()
        self.assertTrue(w.undo_sel_btn.isEnabled())
        source = make_dimension(self.tmp / "source", x=5)
        self.assertTrue(w.add_import_source(str(source)))
        w._on_scan_done(page.scan_selection(source, workers=1), "import_scan")
        self.assertIsNone(w.selection_dump())
        self.assert_editing_blocked()
        self.drag(QtCore.Qt.RightButton, 5)
        self.assertEqual(w.preview_map.point_count(), 1)
        self.assertFalse(w.delete_btn.isEnabled())
        self.assertTrue(w.import_btn.isEnabled())
        self.assertIn("只读", w.mode_label.text())
        w.import_src_combo.setCurrentIndex(0)
        self.assertFalse(w.preview_map.has_dimension())
        self.assertFalse(w.import_btn.isEnabled())


if __name__ == "__main__":
    unittest.main()
