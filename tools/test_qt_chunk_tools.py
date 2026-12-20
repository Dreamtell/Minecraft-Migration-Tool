"""Exercise the Tools menu exclusively on disposable Anvil files."""

import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from test_qt_chunk_page import (APP, CFG, C, QtCore, QtWidgets, Selection, Region,
                                modern_chunk, entities_chunk, page, pump, pump_until,
                                tag, use_config, write_region, make_world)
from PySide6.QtTest import QTest
from core.mca import editor
from core.mca.errors import McaError


def setUpModule():
    use_config(CFG)


def selected(*xs):
    result = Selection()
    for x in xs:
        result.add_chunk(x, 0)
    return result


class EditorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.world = Path(tmp.name) / "world"
        self.backup = Path(tmp.name) / "backup"
        self.a = self.world / "region/r.0.0.mca"
        self.b = self.world / "region/r.-1.0.mca"
        for path, x, value in [(self.a, 0, 123), (self.b, -1, 456)]:
            data = modern_chunk(x, 0)
            data["InhabitedTime"] = tag.Long(value)
            write_region(path, {x & 31: (data, C.ZLIB, value)})
        self.entity = self.world / "entities/r.0.0.mca"
        write_region(self.entity, {0: (entities_chunk(0, 0), C.ZLIB, 100)})
        self.pair = selected(-1, 0)

    def run_edit(self, request, selection=None):
        selection = selection or self.pair
        before = self.a.read_bytes()
        plan = editor.edit_chunks(self.world, selection, request)
        self.assertEqual(self.a.read_bytes(), before)
        return editor.edit_chunks(self.world, selection, request,
                                  expected=plan["stamps"], backup=self.backup)

    def test_swap_across_region_with_missing_side(self):
        old = self.entity.read_bytes()
        result = self.run_edit({"swap": True})
        self.assertEqual(result["changed"], 2)
        self.assertEqual(Region.open(self.a).get_chunk(0)["InhabitedTime"], 456)
        other = Region.open(self.b).get_chunk(31)
        self.assertEqual((other["xPos"], other["InhabitedTime"]), (-1, 123))
        self.assertFalse(self.entity.exists())
        moved = Region.open(self.world / "entities/r.-1.0.mca").get_chunk(31)
        self.assertEqual(list(moved["Position"]), [-1, 0])
        self.assertEqual(moved["Entities"][0]["Pos"][0], -7.5)
        self.assertEqual((self.backup / "entities/r.0.0.mca").read_bytes(), old)

    def test_write_failure_restores_originals(self):
        expected = {p: p.read_bytes() for p in self.world.rglob("*.mca")}
        replace = editor._replace
        calls = []

        def fail_once(src, dest):
            calls.append(dest)
            if len(calls) == 2:
                raise OSError("simulated failure")
            replace(src, dest)

        with mock.patch.object(editor, "_replace", fail_once), self.assertRaises(McaError):
            self.run_edit({"swap": True})
        self.assertGreaterEqual(len(calls), 3)
        self.assertEqual({p: p.read_bytes() for p in self.world.rglob("*.mca")}, expected)

    def test_batch_skips_missing_and_preserves_type(self):
        result = self.run_edit({"field": "InhabitedTime", "value": "999"}, selected(-1, 0, 1))
        self.assertEqual((result["changed"], result["skipped"]), (2, 1))
        tag_value = Region.open(self.b).get_chunk(31)["InhabitedTime"]
        self.assertIsInstance(tag_value, tag.Long)
        self.assertEqual(tag_value, 999)
        self.assertEqual(Region.open(self.backup / "region/r.-1.0.mca").get_chunk(31)["InhabitedTime"], 456)

    def test_scalar_and_guard(self):
        info = editor.inspect_chunk(self.world, (0, 0))
        self.assertIn((("Status",), "String", "minecraft:full"), info["fields"])
        self.assertNotIn(("xPos",), [row[0] for row in info["fields"]])
        with self.assertRaises(ValueError):
            self.run_edit({"changes": {("xPos",): "25"}}, selected(0))
        self.run_edit({"changes": {("Status",): "minecraft:empty"}}, selected(0))
        self.assertEqual(Region.open(self.a).get_chunk(0)["Status"], "minecraft:empty")

    def test_changed_files_and_invalid_inputs(self):
        request = {"swap": True}
        plan = editor.edit_chunks(self.world, self.pair, request)
        self.a.write_bytes(self.a.read_bytes() + bytes(4096))
        with self.assertRaises(ValueError):
            editor.edit_chunks(self.world, self.pair, request, expected=plan["stamps"], backup=self.backup)
        for sel in (self.pair.inverted_selection(), selected(0), selected(0, 1)):
            with self.assertRaises(ValueError):
                editor.edit_chunks(self.world, sel, request)
        self.assertFalse(self.backup.exists())

    def test_sum_on_inverted_selection_and_negative_x(self):
        self.assertEqual(editor.sum_selection(self.world, self.pair, "InhabitedTime"),
                         dict(total=579, count=2, errors=0))
        self.assertEqual(editor.sum_selection(self.world, selected(0).invert(), "InhabitedTime"),
                         dict(total=456, count=1, errors=0))

    def test_entire_dimension_rejects_removed_files_after_plan(self):
        request = {"field": "InhabitedTime", "value": "0", "entire": True}
        plan = editor.edit_chunks(self.world, selected(), request)
        self.assertEqual(plan["changed"], 2)
        self.b.unlink()
        with self.assertRaises(ValueError):
            editor.edit_chunks(self.world, selected(), request, expected=plan["stamps"], backup=self.backup)
        self.assertFalse(self.backup.exists())

    def test_cancel_sum_and_preview(self):
        cancel = threading.Event()
        cancel.set()
        request = {"field": "InhabitedTime", "value": "99"}
        self.assertTrue(editor.edit_chunks(self.world, self.pair, request, cancel=cancel)["cancelled"])
        self.assertTrue(editor.sum_selection(self.world, self.pair, "bytes", cancel=cancel)["cancelled"])
        self.assertEqual(Region.open(self.a).get_chunk(0)["InhabitedTime"], 123)

    def test_external_swap_and_backup(self):
        from core.mca import region
        import numpy as np
        data = modern_chunk(0, 0)
        data["noise"] = tag.ByteArray(np.random.default_rng(123).integers(
            -128, 127, size=1050000, dtype=np.int8))
        write_region(self.a, {0: (data, C.ZLIB, 123)})
        original = self.a.with_name(region.mcc_name(0, 0))
        before = original.read_bytes()
        self.run_edit({"swap": True})
        self.assertFalse(original.exists())
        self.assertEqual((self.backup / "region" / original.name).read_bytes(), before)
        self.assertTrue(self.b.with_name(region.mcc_name(-1, 0)).exists())
        self.assertEqual(Region.open(self.b).get_chunk(31)["noise"].tobytes(), data["noise"].tobytes())

    def test_corrupt_and_backup_inside_world_block_writes(self):
        request = {"field": "InhabitedTime", "value": "12"}
        before = self.a.read_bytes()
        plan = editor.edit_chunks(self.world, self.pair, request)
        with self.assertRaises(McaError):
            editor.edit_chunks(self.world, self.pair, request, expected=plan["stamps"],
                               backup=self.world / "backup")
        self.b.write_bytes(b"broken header")
        with self.assertRaises(McaError):
            editor.edit_chunks(self.world, self.pair, request)
        self.assertEqual(self.a.read_bytes(), before)


class MenuTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.world = make_world(self.root / "world")
        self.win = page.ChunkWindow(world_dir=self.world)
        self.addCleanup(self.close_window)
        self.win.show()
        self.win.activateWindow()
        pump(30)
        self.win._on_scan_done(page.scan_selection(self.world, workers=1), "terrain")
        self.win.backup_check.setChecked(True)
        self.win.backup_edit.setText(str(self.root / "backup"))
        self.win.preview_map.setFocus()
        self.actions = self.win._menu_actions
        self.path = self.world / "region/r.0.0.mca"

    def close_window(self):
        self.win.close()
        self.win.wait_all_workers(5000)
        pump(20)
        self.win.deleteLater()
        APP.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)

    def wait(self):
        self.assertTrue(pump_until(lambda: not self.win.is_busy() and self.win._thread is None, 5))
        pump(10)

    def test_close_pauses_queued_render_until_reopened(self):
        w = self.win
        w._schedule_render_refresh()
        self.assertTrue(w._terrain_timer.isActive())
        w.close()
        self.assertFalse(w._terrain_timer.isActive())
        w._schedule_render_refresh()
        self.assertFalse(w._terrain_timer.isActive())
        with mock.patch.object(w, "_apply_render_settings") as apply:
            w._flush_terrain_queue()
            apply.assert_not_called()
        w.show()
        self.assertTrue(w._terrain_timer.isActive())

    def test_shortcuts_and_selection(self):
        actions = self.win.menu_bar.actions()[2].menu().actions()
        self.assertEqual([a.shortcut().toString() for a in actions if not a.isSeparator()],
                         ["Ctrl+Shift+I", "Ctrl+F", "Ctrl+N", "Ctrl+B", "Ctrl+M",
                          "Ctrl+H", "O", "N", ""])
        self.assertTrue(self.actions["tools_import"].isEnabled())
        self.assertFalse(self.actions["tools_edit"].isEnabled())
        self.win.select_rect(0, 0, 0, 0)
        self.assertTrue(self.actions["tools_edit"].isEnabled())
        self.win.select_rect(1, 0, 1, 0)
        self.assertFalse(self.actions["tools_edit"].isEnabled())
        self.assertTrue(self.actions["tools_swap"].isEnabled())
        self.win._invert_selection()
        self.assertFalse(self.actions["tools_swap"].isEnabled())
        self.assertFalse(self.actions["tools_fields"].isEnabled())
        self.win.expr_edit.setFocus()
        QTest.keyClicks(self.win.expr_edit, "no")
        self.assertEqual(self.win.expr_edit.text(), "no")
        self.assertIsNone(self.win._metric)

    def test_menu_retargets_and_hides(self):
        from utils import fx
        self.addCleanup(fx.set_level, fx.current())
        fx.set_level("standard")
        menu = self.win.menu_bar.actions()[2].menu()
        menu.popup(self.win.mapToGlobal(QtCore.QPoint(10, 10)))
        menu.setActiveAction(self.actions["tools_import"])
        menu.grab()
        menu._slide.setCurrentTime(menu._slide.duration())
        menu.setActiveAction(self.actions["tools_overlay"])
        menu._slide.setCurrentTime(45)
        mid = menu._slide.currentValue()
        self.assertLess(mid.top(), menu._row.top())
        menu.setActiveAction(self.actions["tools_filter"])
        self.assertEqual(menu._slide.startValue(), mid)
        self.assertTrue(pump_until(lambda: menu._slide.currentValue() == menu._row, 1))
        menu.hide()
        self.assertIsNone(menu._row)
        self.assertEqual(menu._slide.state(), QtCore.QAbstractAnimation.Stopped)

    def test_button_click_selection_and_fx_off(self):
        from utils import fx
        self.addCleanup(fx.set_level, fx.current())
        fx.set_level("standard")
        btn = self.win.reset_btn
        before = btn.geometry()
        QTest.mouseClick(btn, QtCore.Qt.LeftButton)
        self.assertEqual(btn._wave.state(), QtCore.QAbstractAnimation.Running)
        btn._wave.setCurrentTime(60)
        btn.grab()
        self.assertEqual(btn.geometry(), before)
        self.win.select_rect(0, 0, 0, 0)
        pulse = self.win.selection_label._pulse
        self.assertEqual(pulse.state(), QtCore.QAbstractAnimation.Running)
        self.assertEqual(self.win._selection_count, 1)
        self.assertTrue(pump_until(lambda: pulse.state() == QtCore.QAbstractAnimation.Stopped, 2))
        fx.set_level("off")
        QTest.mouseClick(btn, QtCore.Qt.LeftButton)
        self.win.undo_selection()
        self.assertEqual(self.win._selection_count, 0)
        for animation in (pulse, btn._wave):
            self.assertEqual(animation.state(), QtCore.QAbstractAnimation.Stopped)

    def test_dialog_reveal_stops_when_hidden(self):
        from utils import fx
        self.addCleanup(fx.set_level, fx.current())
        fx.set_level("light")
        dialog = page.ToolDialog(self.win)
        dialog.show()
        self.assertEqual(dialog._reveal.duration(), fx.ms(330))
        dialog.grab()
        dialog.hide()
        self.assertEqual(dialog._reveal.state(), QtCore.QAbstractAnimation.Stopped)

    def test_overlay_and_sum(self):
        self.win.select_rect(0, 0, 2, 0)
        QTest.keyClick(self.win.preview_map, QtCore.Qt.Key_N)
        self.assertEqual(self.win._metric, "bytes")
        view = self.win.preview_map
        self.assertTrue(pump_until(lambda: (0, 0) in view.overlay_tiles, 5))
        pixmap, values = view.overlay_tiles[0, 0]
        self.assertFalse(pixmap.isNull())
        self.assertEqual(set(values), {0, 1, 2})
        self.actions["tools_sum"].trigger()
        self.wait()
        self.assertEqual(self.win._last_payload["total"], sum(values.values()))
        QTest.keyClick(self.win.preview_map, QtCore.Qt.Key_O)
        self.assertEqual(self.win._palette, 1)
        self.win._set_metric(None)
        self.assertFalse(view.overlay_tiles)
        self.assertFalse(self.actions["tools_sum"].isEnabled())

    def test_swap_confirm_and_cancel(self):
        self.win.select_rect(0, 0, 1, 0)
        before = self.path.read_bytes()
        for confirm in (False, True):
            with mock.patch.object(self.win, "_ask_plan", return_value=confirm) as ask:
                self.actions["tools_swap"].trigger()
                self.wait()
                ask.assert_called_once()
            if not confirm:
                self.assertEqual(self.path.read_bytes(), before)
                self.assertFalse((self.root / "backup").exists())
        self.assertEqual(Region.open(self.path).get_slot(0).timestamp, 101)
        self.assertEqual((self.root / "backup/region/r.0.0.mca").read_bytes(), before)
        self.assertEqual(self.win._selection_count, 2)

    def test_selection_changed_during_confirmation_cancels(self):
        self.win.select_rect(0, 0, 1, 0)
        before = self.path.read_bytes()

        def change_selection(*args):
            self.win._clear_selection()
            self.win.select_rect(1, 0, 2, 0)
            return True

        with mock.patch.object(self.win, "_ask_plan", side_effect=change_selection):
            self.actions["tools_swap"].trigger()
            self.wait()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse((self.root / "backup").exists())

    def test_poi_reposition(self):
        from test_qt_chunk_page import poi_chunk
        poi = poi_chunk()
        poi["Sections"][0]["Records"] = tag.List[tag.Compound]([
            tag.Compound({"pos": tag.IntArray([8, 4, 8])})])
        path = self.world / "poi/r.0.0.mca"
        write_region(path, {0: (poi, C.ZLIB, 100)})
        self.win.select_rect(0, 0, 1, 0)
        with mock.patch.object(self.win, "_ask_plan", return_value=True):
            self.actions["tools_swap"].trigger()
            self.wait()
        pos = Region.open(path).get_chunk(1)["Sections"][0]["Records"][0]["pos"]
        self.assertEqual(list(pos), [24, 4, 8])

    def test_edit_dialog_end_to_end(self):
        self.win.select_rect(0, 0, 0, 0)

        def edit(dialog):
            table = dialog.findChild(QtWidgets.QTableWidget)
            for i in range(table.rowCount()):
                if table.item(i, 0).text() == "Status":
                    table.item(i, 2).setText("minecraft:empty")
                    return 1
            return 0

        with mock.patch.object(QtWidgets.QDialog, "exec", edit), \
                mock.patch.object(self.win, "_ask_plan", return_value=True):
            self.actions["tools_edit"].trigger()
            self.wait()
        self.assertEqual(Region.open(self.path).get_chunk(0)["Status"], "minecraft:empty")

    def test_field_scope_opt_in(self):
        def choose(dialog):
            scope, field = dialog.findChildren(QtWidgets.QComboBox)
            field.setCurrentText("Status")
            dialog.findChild(QtWidgets.QLineEdit).setText("minecraft:empty")
            ok = dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok)
            self.assertFalse(ok.isEnabled())
            scope.setCurrentIndex(1)
            self.assertTrue(ok.isEnabled())
            return 1

        with mock.patch.object(QtWidgets.QDialog, "exec", choose), \
                mock.patch.object(self.win, "_ask_plan", return_value=True) as ask:
            self.actions["tools_fields"].trigger()
            self.wait()
            self.assertIn("整个维度", ask.call_args.args[1])
        region = Region.open(self.path)
        self.assertTrue(all(region.get_chunk(i)["Status"] == "minecraft:empty" for i in range(3)))

    def test_filter_and_import_open_dialogs(self):
        def choose(dialog):
            dialog.findChild(QtWidgets.QLineEdit).setText("DataVersion >= 3465")
            return 1

        with mock.patch.object(QtWidgets.QDialog, "exec", choose):
            self.actions["tools_filter"].trigger()
            self.wait()
        self.assertEqual(self.win._selection_count, 3)
        source = make_world(self.root / "source")
        with mock.patch.object(QtWidgets.QFileDialog, "getExistingDirectory", return_value=str(source)):
            self.actions["tools_import"].trigger()
            self.wait()
        self.assertTrue(self.win.import_btn.isEnabled())
        self.assertFalse(self.actions["tools_fields"].isEnabled())

    def test_overlay_dialog_and_stale_read(self):
        def choose(dialog):
            metric, palette = dialog.findChildren(QtWidgets.QComboBox)
            metric.setCurrentIndex(metric.findData("DataVersion"))
            palette.setCurrentIndex(1)
            return 1

        with mock.patch.object(QtWidgets.QDialog, "exec", choose):
            self.actions["tools_overlay"].trigger()
        self.assertEqual(self.win._metric, "DataVersion")
        self.assertEqual(self.win._palette, 1)
        key = self.win._scan_dim, self.win._metric, self.win._overlay_generation
        self.win._clear_selection(keep_map=False)
        self.win._overlay_ready((key, (0, 0), {0: 1234}, 0))
        self.assertFalse(self.win.preview_map.overlay_tiles)
        self.assertFalse(self.win.overlay_label.isVisible())


if __name__ == "__main__":
    unittest.main()
