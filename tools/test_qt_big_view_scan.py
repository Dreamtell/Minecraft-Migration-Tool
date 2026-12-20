"""放大查看：存在性先返回，JAR 解析隔离，卡片只刷新可见行。"""
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))


def setUpModule():
    global app, view, scanner
    from _testcfg import use_temp_config, install_qt_autorelease
    use_temp_config("mctool-bigview-")
    os.environ.update(QT_QPA_PLATFORM="offscreen", MCTOOL_LANG="zh")
    from core import scanner
    from ui import qt_big_view as view
    app = view.ensure_app()
    install_qt_autorelease()


class BigScanTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.mods = self.root / "mods"
        self.mods.mkdir()
        self.enterContext(mock.patch.object(scanner, "ICON_CACHE_DIR", self.root / "icons"))

    def make_jar(self, name):
        with zipfile.ZipFile(self.mods / name, "w") as jar:
            jar.writestr("fabric.mod.json", json.dumps({
                "id": Path(name).stem, "version": "1.2", "name": "Test Mod",
            }))
        return name

    def wait_for(self, predicate):
        deadline = time.monotonic() + 15
        while not predicate():
            self.assertLess(time.monotonic(), deadline)
            app.processEvents()
            time.sleep(0.005)

    def test_bulk_details_out_of_process_and_correct_order(self):
        from PIL import Image
        names = [self.make_jar(f"mod{i}.jar") for i in range(20)]
        icon = io.BytesIO()
        Image.new("RGB", (32, 32), "green").save(icon, "PNG")
        with zipfile.ZipFile(self.mods / names[0], "a") as jar:
            jar.writestr("icon.png", icon.getvalue())
        (self.mods / names[3]).write_bytes(b"broken")
        store = view.Store(names + ["missing.jar"], True, str(self.root), False)
        with mock.patch.object(scanner, "get_full_mod_metadata",
                               wraps=scanner.get_full_mod_metadata) as local:
            store.scan_all()
            self.wait_for(lambda: not store.scanning)
            local.assert_not_called()
        self.assertEqual(store.counts(), (21, 21, 0, 20, 1))
        self.assertTrue(all(it.scanned for it in store.items))
        self.assertEqual(store.items[3].modid, "未知")
        self.assertEqual(store.items[19].modid, "mod19")
        self.assertEqual(store.items[19].version, "1.2")
        with mock.patch.object(zipfile, "ZipFile", side_effect=AssertionError("cache miss")):
            cached = scanner.get_mod_icon(self.mods / names[0])
        self.assertEqual(store.items[0].icon_path, cached)
        with Image.open(cached) as image:
            image.verify()

    def test_incremental_updates_reuse_entries_and_scan_only_new_files(self):
        name = self.make_jar("original.jar")
        store = view.Store([name], True, str(self.root), False)
        store.scan_all()
        self.wait_for(lambda: not store.scanning)
        store.toggle(0)
        first = store.items[0]
        with mock.patch.object(scanner, "get_full_mod_metadata",
                               wraps=scanner.get_full_mod_metadata) as read:
            store.add_entries([self.make_jar("added.jar")])
            self.wait_for(lambda: not store.scanning)
            store.set_entries([name, self.make_jar("replacement.jar")])
            self.wait_for(lambda: not store.scanning)
            self.assertEqual(read.call_count, 2)
        self.assertIs(store.items[0], first)
        self.assertTrue(first.checked)
        self.assertEqual(store.items[1].modid, "replacement")

    def test_rescan_ignores_late_results_and_preserves_selection(self):
        name = self.make_jar("first.jar")
        store = view.Store([name, "missing.jar"], True, str(self.root), False)
        gate = threading.Event()
        started = threading.Event()

        def slow(paths):
            started.set()
            gate.wait(10)
            yield {"modid": "old"}, None

        with mock.patch.object(view, "iter_mod_details", slow):
            try:
                store.scan_all()
                self.wait_for(lambda: started.is_set() and store.counts()[3:] == (1, 1))
                self.assertTrue(store.scanning)
                store.toggle(0)
                (self.mods / name).unlink()
                store.scan_all()
                self.wait_for(lambda: not store.scanning)
            finally:
                gate.set()
        self.assertTrue(view.QtCore.QThreadPool.globalInstance().waitForDone(5000))
        app.processEvents()
        self.assertEqual(store.counts(), (2, 2, 1, 0, 2))
        self.assertEqual(store.items[0].modid, "?")

    def test_local_cards_ready_before_online_tags(self):
        names = [self.make_jar(f"test{i}.jar") for i in range(3)]
        store = view.Store(names, True, str(self.root), True)
        gate = threading.Event()

        def lookup(*args, **kwargs):
            gate.wait(10)
            return ["API"]

        with mock.patch("core.mod_search.fetch_categories_cached", lookup):
            try:
                store.scan_all()
                self.wait_for(lambda: store.items[-1].modid == "test2")
                self.assertTrue(store.scanning)
            finally:
                gate.set()
            self.wait_for(lambda: not store.scanning)
        self.assertTrue(all(it.tags == ["Fabric", "API"] for it in store.items))

    def test_cards_only_notify_visible_rows_and_close_cancels(self):
        from utils.theme import LIGHT_THEME
        from ui.qt_host import _make_hooks
        win = view.QtBigView([f"{i}.jar" for i in range(300)], True, str(self.root),
                             "mods", LIGHT_THEME, False, _make_hooks(view.QtCore), cards=True)
        self.addCleanup(win.close)
        win.show()
        self.wait_for(lambda: not win.store.scanning)
        win.cards.verticalScrollBar().setValue(1500)
        app.processEvents()
        rows = []
        win.store.row_data.connect(rows.append)
        win.store._dirty = {id(it) for it in win.store.items}
        win._flush_rows()
        rect = win.cards.viewport().rect()
        visible = [r for r in range(300) if rect.intersects(win.cards.visualRect(win.card_model.index(r, 0)))]
        self.assertGreater(min(visible), 0)
        self.assertEqual(sorted(rows), visible)
        win.store.scan_all()
        token = win.store._cancel
        win.close()
        self.assertTrue(token.is_set())
        self.assertFalse(win.store.scanning)
