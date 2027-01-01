"""存档预览、确认与正式写入之间的回归。只用临时世界。"""
import os
import unittest
from unittest import mock

from test_qt_chunk_page import (
    C, QtWidgets, Selection, TmpBase, grab_color, make_world,
    modern_chunk, page, pump, pump_until, write_region,
)


class GuardTests(TmpBase):
    def setUp(self):
        super().setUp()
        self.w = page.ChunkWindow(world_dir=self.world)
        self.addCleanup(self.close_window)
        self.w.show()
        pump(20)

    def close_window(self):
        self.w.close()
        self.wait()
        self.assertTrue(self.w.wait_all_workers(5000))
        self.w.deleteLater()
        pump(20)

    def wait(self):
        self.assertTrue(pump_until(lambda: self.w._thread is None and not self.w.is_busy()))
        pump(10)

    def select(self, end=0):
        self.w.start_scan()
        self.wait()
        self.w.select_rect(0, 0, end, 0)

    def test_delete_stops_if_selected_area_grows(self):
        self.select(3)
        path = self.world / "region/r.0.0.mca"
        before = []

        def change(_title, text):
            self.assertIn("删除 3 个", text)
            write_region(path, {3: (modern_chunk(3, 0), C.ZLIB, 9)})
            before.append(path.read_bytes())
            return True

        with mock.patch.object(self.w, "_ask_plan", side_effect=change):
            self.w.start_delete()
            self.wait()
        self.assertEqual(path.read_bytes(), before[0])
        self.assertIn("重新预览", self.w.status_label.text())

    def test_export_stops_if_new_target_appears(self):
        self.select()
        dest = self.tmp / "out"
        self.w.export_edit.setText(str(dest))
        path = dest / "region/r.0.0.mca"
        saved = []

        def change(*_):
            write_region(path, {0: (modern_chunk(0, 0, ("minecraft:iron_block",)), C.ZLIB, 2)})
            saved.append(path.read_bytes())
            return True

        with mock.patch.object(self.w, "_ask_plan", side_effect=change):
            self.w.start_export()
            self.wait()
        self.assertEqual(path.read_bytes(), saved[0])
        self.assertIn("重新预览", self.w.status_label.text())

    def test_plan_checks_contents_when_size_and_time_are_preserved(self):
        selection = Selection.from_chunks([(0, 0)]).dump()
        plan = page.ChunkDeleteWorker(self.world, selection)._work()
        worker = page.ChunkDeleteWorker(self.world, selection, dry_run=False)
        worker.expected = plan["snapshot"]
        path = self.world / "region/r.0.0.mca"
        stamp = path.stat()
        data = bytearray(path.read_bytes())
        data[4099] ^= 1
        path.write_bytes(data)
        os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        with self.assertRaisesRegex(ValueError, "重新预览"):
            worker._work()
        self.assertEqual(path.read_bytes(), data)

    def test_partial_previews_do_not_start_writes(self):
        for kind, counter in (("delete", "deleted"), ("export", "exported"), ("import", "imported")):
            self.w._set_busy(True, kind + "_plan")
            with mock.patch.object(self.w, "_ask_plan") as ask:
                self.w._on_plan_done({counter: 1, "errors": [(32, 0, "locked")]}, kind + "_plan")
            ask.assert_not_called()
            self.assertFalse(self.w.is_busy())
            self.assertIn("未写入任何文件", self.w.status_label.text())

    def test_unapplied_target_expression_keeps_selection_and_warns(self):
        w = self.w
        w.expr_edit.setText("xPos = 0")
        w.start_scan()
        self.wait()
        previous = w.selection_dump()
        w.expr_edit.setText("xPos = 1")
        self.assertIn("原选区", w.status_label.text())
        self.assertEqual(previous, w.selection_dump())
        for text in (w._delete_plan_text({"deleted": 1}), w._export_plan_text({"exported": 1})):
            self.assertIn("未应用", text)

    def test_import_stops_if_source_changes(self):
        src = make_world(self.tmp / "other")
        w = self.w
        w.add_import_source(src)
        w.start_import_scan()
        self.wait()
        w.offset_x.setValue(16 * 32)
        w.overwrite_check.setChecked(True)

        def change(*_):
            write_region(src / "region/r.0.0.mca",
                         {0: (modern_chunk(0, 0, ("minecraft:dirt",)), C.ZLIB, 17)})
            return True

        with mock.patch.object(w, "_ask_plan", side_effect=change) as ask:
            w.start_import()
            self.wait()
        ask.assert_called_once()
        self.assertFalse((self.world / "region/r.1.0.mca").exists())
        self.assertIn("重新预览", w.status_label.text())

    def test_negative_offset_sidecar_and_option_changes_break_plan(self):
        src = make_world(self.tmp / "source")
        args = (src, self.world, Selection.from_chunks([(0, 0)]).dump())
        plan = page.ChunkImportWorker(*args, offset=(-16, 0, 0))._work()
        real = page.ChunkImportWorker(*args, offset=(-16, 0, 0), dry_run=False)
        real.expected = plan["snapshot"]
        path = self.world / "region/c.-1.0.mcc"
        path.write_bytes(b"orphan")
        with self.assertRaisesRegex(ValueError, "重新预览"):
            real._work()
        self.assertEqual(path.read_bytes(), b"orphan")
        path.unlink()
        real.overwrite = True
        with self.assertRaisesRegex(ValueError, "重新预览"):
            real._work()

    def test_sources_and_invalid_scan(self):
        w = self.w
        for name in ("one", "two"):
            src = make_world(self.tmp / name)
            self.assertTrue(w.add_import_source(src))
        (src / "session.lock").write_bytes(b"")
        combo = w.import_src_combo
        self.assertNotEqual(combo.itemText(combo.count() - 1), combo.itemText(combo.count() - 2))
        w.start_import_scan()
        self.wait()
        plan = w._import_plan_text({"imported": 3})
        for fragment in (str(src), str(self.world), "session.lock"):
            self.assertIn(fragment, plan)
        self.assertTrue(w.import_btn.isEnabled())
        w.expr_edit.setText('Palette contains "minecraft:oak_log"')
        self.assertFalse(w.import_btn.isEnabled())
        self.assertFalse(w.preview_map.has_dimension())
        w.start_import_scan()
        self.wait()
        self.assertEqual(w._import_scan["count"], 1)
        with mock.patch.object(w, "_check_expression", return_value=False):
            w.start_import_scan()
        self.assertIsNone(w._import_scan)
        self.assertFalse(w.import_btn.isEnabled())

    def test_nested_dimensions_and_remote_first_scan(self):
        other = self.tmp / "nested"
        dim = other / "dimensions/mod/level/room"
        write_region(dim / "region/r.-8.4.mca",
                     {0: (modern_chunk(-256, 128), C.ZLIB, 10)})
        self.assertEqual([d["label"] for d in page.discover_dimensions(other)], ["mod:level/room"])
        w = self.w
        for all_chunks in (True, False):
            w.set_world_dir(self.world)
            w.set_world_dir(other)
            w.expr_edit.setText("xPos = -256")
            w.start_scan(select_all=all_chunks)
            self.wait()
            self.assertEqual(w.preview_map.chunk_at(w.preview_map.rect().center()), (-256, 128))

    def test_csv_menu_defaults_to_csv(self):
        self.select()
        stem = self.tmp / "choice"
        with mock.patch.object(QtWidgets.QFileDialog, "getSaveFileName",
                               return_value=(str(stem), "")) as choose:
            self.w._menu_actions["selection_save_csv"].trigger()
            self.wait()
        self.assertTrue(choose.call_args.args[3].startswith("MCA Selector (*.csv)"))
        self.assertTrue(stem.with_suffix(".csv").exists())

    def test_inverted_selection_before_first_tile(self):
        view = self.w.preview_map
        view.set_dimension("missing")
        view.set_show_region_grid(False)
        view.set_show_chunk_grid(False)
        view.go_to(8, 8)
        view.set_selection_obj(Selection.from_chunks([(0, 0)]).inverted_selection())
        image = view.grab().toImage()
        x, y = view.width() // 2, view.height() // 2
        self.assertLess(grab_color(image, x, y).red(), grab_color(image, x + 16, y).red())

    def test_clear_cache_removes_disk_tiles_and_preserves_selection(self):
        from core.mca import maprender
        self.select()
        w = self.w
        selection = w.selection_dump()
        old_cache = w._height_cache
        tile = maprender.tile_path(maprender.cache_dir(), self.world, 5, 5, 2,
                                   maprender.render_key(), "1.1")
        tile.parent.mkdir(parents=True, exist_ok=True)
        tile.write_bytes(b"stale")
        w._menu_actions["selection_clear_cache"].trigger()
        self.wait()
        self.assertFalse(tile.exists())
        self.assertIsNot(old_cache, w._height_cache)
        self.assertEqual(selection, w.selection_dump())

    def test_exit_wait_does_not_need_gui_events(self):
        self.w.start_scan()
        self.w.cancel_scan()
        self.assertTrue(self.w.wait_all_workers(3000))
        self.wait()

    def test_tray_cannot_force_stop_a_write(self):
        from ui.qt_main.window import QtMainWindow
        host = mock.Mock(_chunk_win=self.w)
        host._chunk_write_in_progress = lambda: QtMainWindow._chunk_write_in_progress(host)
        with mock.patch.object(QtWidgets.QMessageBox, "warning") as warning:
            for action in ("export", "import", "delete", "edit_apply"):
                self.w._set_busy(True, action)
                QtMainWindow._tray_exit(host)
                self.w._set_busy(False)
            self.assertEqual(warning.call_count, 4)
            host.request_quit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
