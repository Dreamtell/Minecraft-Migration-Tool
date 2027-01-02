# -*- coding: utf-8 -*-
"""Qt「区块管理」窗口（ui/qt_main/chunk_page.py）的回归测试。

两层：
  · 纯函数层（discover_dimensions / validate_expression / scan_selection /
    do_delete / do_export / do_import）—— 直接在临时小世界上真跑，不 mock；
  · 窗口层 —— 离屏构造，验证控件、维度填充、预览计数、忙碌态与单例复用。

所有数据都在 tempfile 里造，绝不碰真实存档/配置。
run: QT_QPA_PLATFORM=offscreen python tools/test_qt_chunk_page.py
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_tmp = tempfile.TemporaryDirectory(prefix="mctool-qt-chunk-")
CFG = Path(_tmp.name) / "config.json"
CFG.write_text('{"language":"zh","theme":"dark","net_float_on":false}', encoding="utf-8")
os.environ["MCTOOL_CONFIG"] = str(CFG)
os.environ["MCTOOL_LANG"] = "zh"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

from _testcfg import install_qt_autorelease, use_config   # noqa: E402
install_qt_autorelease()

import nbtlib                                   # noqa: E402
import numpy as np                              # noqa: E402
from nbtlib import tag                          # noqa: E402

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

from core.mca import compression as C           # noqa: E402
from core.mca.region import Region               # noqa: E402
from core.mca.selection import Selection         # noqa: E402
from ui.qt_main import chunk_page as page        # noqa: E402
from utils.theme import DARK_THEME, LIGHT_THEME  # noqa: E402

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def setUpModule():
    use_config(CFG)


def grab_color(image, x, y):
    """grab() 的图像使用设备像素，测试坐标来自控件的逻辑像素。"""
    ratio = image.devicePixelRatio()
    return image.pixelColor(int((x + .5) * ratio), int((y + .5) * ratio))


def pump(ms):
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        APP.processEvents(QtCore.QEventLoop.AllEvents, 5)
        time.sleep(0.002)


def pump_until(predicate, timeout=20.0):
    end = time.perf_counter() + timeout
    while time.perf_counter() < end:
        APP.processEvents(QtCore.QEventLoop.AllEvents, 5)
        if predicate():
            return True
        time.sleep(0.005)
    return False


# ----------------------------------------------------------------- 造数据

def modern_chunk(x, z, blocks=("minecraft:stone",), dv=3465):
    section = tag.Compound({
        "Y": tag.Byte(0),
        "block_states": tag.Compound({
            "palette": tag.List[tag.Compound](
                [tag.Compound({"Name": tag.String(b)}) for b in blocks]),
        }),
    })
    return nbtlib.File({
        "DataVersion": tag.Int(dv),
        "xPos": tag.Int(x), "zPos": tag.Int(z), "yPos": tag.Int(-4),
        "Status": tag.String("minecraft:full"),
        "sections": tag.List[tag.Compound]([section]),
    }, root_name="")


def entities_chunk(x, z, ids=("minecraft:zombie",)):
    entities = tag.List[tag.Compound]([
        tag.Compound({"id": tag.String(i),
                      "Pos": tag.List[tag.Double]([
                          tag.Double(8.5), tag.Double(64.0), tag.Double(8.5)])})
        for i in ids])
    return nbtlib.File({
        "DataVersion": tag.Int(3465),
        "Position": tag.IntArray(np.array([x, z], dtype=np.int32)),
        "Entities": entities,
    }, root_name="")


def poi_chunk():
    return nbtlib.File({
        "DataVersion": tag.Int(3465),
        "Sections": tag.List[tag.Compound]([tag.Compound({"Y": tag.Byte(0)})]),
    }, root_name="")


def write_region(path, chunks):
    """chunks: {区块序号: (nbt, 压缩类型, 时间戳)}"""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    region = Region.open(path)
    for index, (nbt, compression, timestamp) in chunks.items():
        region.set_chunk(index, nbt, compression=compression, timestamp=timestamp)
    region.save()
    return region


def make_world(root, chunks=((0, 0, ("minecraft:oak_log",)),
                             (1, 0, ("minecraft:stone",)),
                             (2, 0, ("minecraft:stone",)))):
    """在 root 下造一个维度目录（region/entities/poi）。"""
    root = Path(root)
    for kind in ("region", "entities", "poi"):
        (root / kind).mkdir(parents=True, exist_ok=True)
    write_region(root / "region" / "r.0.0.mca", {
        x + z * 32: (modern_chunk(x, z, blocks), C.ZLIB, 100 + x)
        for x, z, blocks in chunks
    })
    write_region(root / "entities" / "r.0.0.mca", {
        x + z * 32: (entities_chunk(x, z), C.ZLIB, 100 + x)
        for x, z, _ in chunks
    })
    write_region(root / "poi" / "r.0.0.mca", {
        x + z * 32: (poi_chunk(), C.ZLIB, 100 + x)
        for x, z, _ in chunks
    })
    return root


def block_names(region_path, x, z):
    nbt = Region.open(region_path).get_chunk_at(x, z)
    if nbt is None:
        return set()
    names = set()
    for section in nbt.get("sections") or ():
        states = section.get("block_states") if hasattr(section, "get") else None
        palette = states.get("palette") if states is not None else None
        for entry in palette or ():
            name = entry.get("Name") if hasattr(entry, "get") else entry
            if name is not None:
                names.add(str(name))
    return names


class TmpBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="mca-chunk-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.world = make_world(self.tmp / "world")


# ----------------------------------------------------------------- 维度发现

class DiscoverTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="mca-dims-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "saves" / "World"

    def test_missing_or_empty(self):
        self.assertEqual(page.discover_dimensions(""), [])
        self.assertEqual(page.discover_dimensions(None), [])
        self.assertEqual(page.discover_dimensions(self.root), [])   # 目录还不存在

    def test_standard_dimensions(self):
        for relative in ("", "DIM-1", "DIM1", "dimensions/foo/bar"):
            (self.root / relative / "region").mkdir(parents=True)
        found = page.discover_dimensions(self.root)
        kinds = [item["kind"] for item in found]
        labels = [item["label"] for item in found]
        self.assertEqual(kinds, ["overworld", "nether", "end", "custom"])
        self.assertIn("主世界", labels)
        self.assertIn("下界", labels)
        self.assertIn("末地", labels)
        self.assertIn("foo:bar", labels)
        self.assertEqual(found[0]["dim_dir"], str(self.root.resolve()))

    def test_legacy_dim_directory(self):
        (self.root / "DIM42" / "region").mkdir(parents=True)
        found = page.discover_dimensions(self.root)
        self.assertEqual([item["kind"] for item in found], ["legacy"])
        self.assertEqual(found[0]["label"], "DIM42")

    def test_entities_only_dimension_counts(self):
        (self.root / "entities").mkdir(parents=True)
        found = page.discover_dimensions(self.root)
        self.assertEqual(len(found), 1)
        self.assertFalse(found[0]["has_region"])
        self.assertEqual(found[0]["region_files"], 0)

    def test_region_file_count(self):
        (self.root / "region").mkdir(parents=True)
        (self.root / "region" / "r.0.0.mca").write_bytes(b"")
        (self.root / "region" / "r.-1.2.mca").write_bytes(b"")
        (self.root / "region" / "notes.txt").write_text("x", encoding="utf-8")
        found = page.discover_dimensions(self.root)
        self.assertEqual(found[0]["region_files"], 2)


# ----------------------------------------------------------------- 表达式

class ExpressionTests(unittest.TestCase):
    def test_empty_is_valid(self):
        page.validate_expression("")
        page.validate_expression("   ")
        page.validate_expression(None)

    def test_valid_expression(self):
        page.validate_expression('Palette contains "minecraft:oak_log"')
        page.validate_expression("DataVersion >= 3465 AND #Entities > 0")

    def test_invalid_expression_raises(self):
        with self.assertRaises(ValueError):
            page.validate_expression("DataVersion = ")
        with self.assertRaises(ValueError):
            page.validate_expression("NoSuchField = 1")
        with self.assertRaises(ValueError):
            page.validate_expression("DataVersion = abc")


# ----------------------------------------------------------------- 扫描

class ScanTests(TmpBase):
    def test_empty_expression_selects_every_chunk(self):
        data = page.scan_selection(self.world)
        self.assertTrue(data["ok"], data.get("error"))
        self.assertTrue(data["all"])
        self.assertEqual(data["count"], 3)
        self.assertEqual(data["unreadable_total"], 0)
        self.assertEqual(data["broken_total"], 0)
        self.assertEqual(Selection.load(data["selection"]).count(), 3)

    def test_expression_filters_chunks(self):
        data = page.scan_selection(self.world, 'Palette contains "minecraft:oak_log"')
        self.assertTrue(data["ok"])
        self.assertEqual(data["count"], 1)
        selection = Selection.load(data["selection"])
        self.assertTrue(selection.is_chunk_selected(0, 0))
        self.assertFalse(selection.is_chunk_selected(1, 0))

    def test_progress_callback_is_reported(self):
        seen = []
        page.scan_selection(self.world, progress=seen.append)
        self.assertTrue(seen)
        self.assertTrue(all(item["phase"] == "scan" for item in seen))
        self.assertEqual(seen[-1]["done"], seen[-1]["total"])

    def test_scan_returns_terrain_colors(self):
        data = page.scan_selection(self.world, terrain=True)
        self.assertTrue(data["ok"], data.get("error"))
        terrain = data.get("terrain") or {}
        self.assertIn("0,0", terrain)
        raw = terrain["0,0"]
        self.assertEqual(len(raw), 4096)
        pixels = np.frombuffer(raw, dtype="<u4")
        # 三个区块：oak_log / stone / stone，都应该有颜色，且是不透明的
        self.assertEqual(int((pixels >> 24).astype(bool).sum()), 3)
        self.assertEqual(int(pixels[0] & 0xFFFFFF), 0x977949)   # oak_log
        self.assertEqual(int(pixels[1] & 0xFFFFFF), 0x7d7d7d)   # stone

    def test_scan_without_terrain_keeps_payload_small(self):
        data = page.scan_selection(self.world)
        self.assertEqual(data.get("terrain") or {}, {})

    def test_missing_dimension_raises(self):
        with self.assertRaises(ValueError):
            page.scan_selection(self.tmp / "nope")

    def test_broken_region_does_not_abort_scan(self):
        (self.world / "region" / "r.1.0.mca").write_bytes(b"garbage" * 100)
        data = page.scan_selection(self.world)
        self.assertTrue(data["ok"])
        self.assertEqual(data["count"], 3)
        self.assertGreaterEqual(data["broken_total"], 1)
        self.assertTrue(data["broken_regions"])


# ----------------------------------------------------------------- 删除

class DeleteTests(TmpBase):
    def test_dry_run_touches_nothing(self):
        path = self.world / "region" / "r.0.0.mca"
        before = path.read_bytes()
        selection = page.scan_selection(self.world)
        plan = page.do_delete(self.world, selection["selection"], dry_run=True)
        self.assertTrue(plan["ok"])
        self.assertTrue(plan["dry_run"])
        self.assertEqual(plan["deleted"], 3)
        self.assertEqual(path.read_bytes(), before)

    def test_real_delete_removes_chunks(self):
        selection = page.scan_selection(self.world)["selection"]
        report = page.do_delete(self.world, selection, dry_run=False)
        self.assertTrue(report["ok"])
        self.assertEqual(report["deleted"], 3)
        self.assertEqual(Region.open(self.world / "region" / "r.0.0.mca").indices(), [])

    def test_backup_is_written_before_delete(self):
        path = self.world / "region" / "r.0.0.mca"
        before = path.read_bytes()
        backup = self.tmp / "backup"
        selection = page.scan_selection(self.world)["selection"]
        report = page.do_delete(self.world, selection, dry_run=False, backup_root=backup)
        self.assertTrue(report["ok"])
        copied = backup / "region" / "r.0.0.mca"
        self.assertTrue(copied.exists())
        self.assertEqual(copied.read_bytes(), before)
        self.assertTrue(report["backups"])

    def test_backup_inside_dimension_is_refused(self):
        selection = page.scan_selection(self.world)["selection"]
        with self.assertRaises(ValueError):
            page.do_delete(self.world, selection, backup_root=self.world / "bk",
                           dry_run=False)

    def test_inverted_delete_only_counts_existing_terrain(self):
        all_chunks = Selection.from_chunks([(0, 0), (1, 0), (2, 0)])
        write_region(self.world / "entities" / "r.1.0.mca",
                     {0: (entities_chunk(32, 0), C.ZLIB, 15)})
        before = {p: p.read_bytes() for p in self.world.rglob("*.mca")}
        for inverse, expected in ((Selection(inverted=True), 3),
                                  (all_chunks.inverted_selection(), 0)):
            plan = page.do_delete(self.world, inverse, dry_run=True)
            self.assertTrue(plan["ok"], plan)
            self.assertEqual(plan["deleted"], expected)
            self.assertTrue(inverse.inverted)
        self.assertEqual({p: p.read_bytes() for p in self.world.rglob("*.mca")}, before)

    def test_inverse_plan_watches_regions_outside_exclusions(self):
        path = self.world / "region" / "r.-1.-1.mca"
        write_region(path, {1023: (modern_chunk(-1, -1), C.ZLIB, 40)})
        inverse = Selection.from_chunks([(1, 0)]).inverted_selection().dump()
        plan = page.ChunkDeleteWorker(self.world, inverse)._work()
        self.assertEqual(plan["deleted"], 3)
        # 保持区块坐标不变，只改一个没有排除项的区域里的内容。
        write_region(path, {1023: (modern_chunk(-1, -1, ("minecraft:dirt",)), C.ZLIB, 41)})
        before = {p: p.read_bytes() for p in self.world.rglob("*.mca")}
        real = page.ChunkDeleteWorker(self.world, inverse, dry_run=False)
        real.expected = plan["snapshot"]
        with self.assertRaisesRegex(ValueError, "重新预览"):
            real._work()
        self.assertEqual({p: p.read_bytes() for p in self.world.rglob("*.mca")}, before)

    def test_inverse_plan_cannot_expand_after_confirmation(self):
        inverse = Selection(inverted=True).dump()
        plan = page.ChunkDeleteWorker(self.world, inverse)._work()
        self.assertEqual(plan["deleted"], 3)
        write_region(self.world / "region" / "r.1.0.mca",
                     {0: (modern_chunk(32, 0), C.ZLIB, 17)})
        before = {p: p.read_bytes() for p in self.world.rglob("*.mca")}
        real = page.ChunkDeleteWorker(self.world, inverse, dry_run=False)
        real.expected = plan["snapshot"]
        with self.assertRaisesRegex(ValueError, "重新预览"):
            real._work()
        self.assertEqual({p: p.read_bytes() for p in self.world.rglob("*.mca")}, before)

    def test_inverse_delete_rejects_incomplete_scan(self):
        (self.world / "region" / "r.1.0.mca").write_bytes(b"broken")
        with self.assertRaisesRegex(ValueError, "损坏"):
            page.ChunkDeleteWorker(self.world, Selection(inverted=True).dump())._work()


# ----------------------------------------------------------------- 导出

class ExportTests(TmpBase):
    def test_dry_run_writes_nothing(self):
        out = self.tmp / "export"
        selection = page.scan_selection(self.world)["selection"]
        plan = page.do_export(self.world, selection, out, dry_run=True)
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["exported"], 3)
        self.assertFalse(out.exists())

    def test_export_writes_selected_chunks(self):
        out = self.tmp / "export"
        selection = Selection.from_chunks([(0, 0), (2, 0)])
        report = page.do_export(self.world, selection, out, dry_run=False)
        self.assertTrue(report["ok"])
        self.assertEqual(report["exported"], 2)
        self.assertEqual(Region.open(out / "region" / "r.0.0.mca").indices(), [0, 2])
        self.assertTrue((out / "entities" / "r.0.0.mca").exists())

    def test_export_into_source_is_refused(self):
        selection = Selection.from_chunks([(0, 0)])
        with self.assertRaises(ValueError):
            page.do_export(self.world, selection, self.world, dry_run=True)


# ----------------------------------------------------------------- 导入

class ImportTests(TmpBase):
    def setUp(self):
        super().setUp()
        self.source = make_world(self.tmp / "source", [(0, 0, ("minecraft:oak_log",))])
        self.target = Path(self.tmp / "target")
        for kind in ("region", "entities", "poi"):
            (self.target / kind).mkdir(parents=True, exist_ok=True)

    def source_selection(self):
        return page.scan_selection(self.source)["selection"]

    def test_zero_offset_imports_bytes(self):
        report = page.do_import(self.source, self.target, self.source_selection(),
                                dry_run=False)
        self.assertTrue(report["ok"], report.get("error"))
        self.assertEqual(report["imported"], 1)
        source_slot = Region.open(self.source / "region" / "r.0.0.mca").get_slot(0)
        target_slot = Region.open(self.target / "region" / "r.0.0.mca").get_slot(0)
        self.assertEqual(source_slot.data, target_slot.data)

    def test_block_offset_moves_chunk(self):
        report = page.do_import(self.source, self.target, self.source_selection(),
                                offset=(16, 16, 0), dry_run=False)
        self.assertTrue(report["ok"], report.get("error"))
        indices = Region.open(self.target / "region" / "r.0.0.mca").indices()
        self.assertEqual(indices, [1])
        self.assertTrue(block_names(self.target / "region" / "r.0.0.mca", 1, 0))
        terrain = Region.open(self.target / "region" / "r.0.0.mca").get_chunk(1)
        entities = Region.open(self.target / "entities" / "r.0.0.mca").get_chunk(1)
        self.assertEqual(int(terrain["sections"][0]["Y"]), 1)
        self.assertEqual(float(entities["Entities"][0]["Pos"][1]), 80.0)

    def test_existing_target_is_skipped_without_overwrite(self):
        write_region(self.target / "region" / "r.0.0.mca",
                     {0: (modern_chunk(0, 0, ("minecraft:dirt",)), C.ZLIB, 1)})
        report = page.do_import(self.source, self.target, self.source_selection(),
                                dry_run=False, overwrite=False)
        self.assertTrue(report["ok"])
        self.assertEqual(report["skipped"], 1)
        self.assertEqual(report["imported"], 0)
        self.assertEqual(block_names(self.target / "region" / "r.0.0.mca", 0, 0),
                         {"minecraft:dirt"})
        self.assertEqual(report["files"], [])
        self.assertFalse((self.target / "entities" / "r.0.0.mca").exists())
        self.assertFalse((self.target / "poi" / "r.0.0.mca").exists())

    def test_side_data_alone_blocks_whole_import(self):
        path = self.target / "poi" / "r.0.0.mca"
        write_region(path, {0: (poi_chunk(), C.ZLIB, 1)})
        before = path.read_bytes()
        backup = self.tmp / "backup"
        for dry_run in (True, False):
            report = page.do_import(self.source, self.target, self.source_selection(),
                                    dry_run=dry_run, overwrite=False, backup_root=backup)
            self.assertTrue(report["ok"], report)
            self.assertEqual((report["imported"], report["skipped"]), (0, 1))
            self.assertEqual(report["files"], [])
            self.assertEqual(report["backups"], [])
        self.assertEqual(list(self.target.rglob("*.mca")), [path])
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(backup.exists())

    def test_backup_must_stay_outside_both_dimensions(self):
        for backup in (self.source, self.source / "bk", self.target, self.target / "bk"):
            with self.subTest(backup=backup), self.assertRaises(ValueError):
                page.do_import(self.source, self.target, self.source_selection(),
                               backup_root=backup, dry_run=False)
        self.assertEqual(list(self.target.rglob("*.mca")), [])

    def test_overwrite_replaces_existing(self):
        write_region(self.target / "region" / "r.0.0.mca",
                     {0: (modern_chunk(0, 0, ("minecraft:dirt",)), C.ZLIB, 1)})
        report = page.do_import(self.source, self.target, self.source_selection(),
                                dry_run=False, overwrite=True)
        self.assertTrue(report["ok"])
        self.assertEqual(report["imported"], 1)
        self.assertEqual(block_names(self.target / "region" / "r.0.0.mca", 0, 0),
                         {"minecraft:oak_log"})

    def test_same_source_and_target_is_refused(self):
        with self.assertRaises(ValueError):
            page.do_import(self.source, self.source, self.source_selection(), dry_run=True)

    def test_inverted_selection_is_refused(self):
        with self.assertRaises(ValueError):
            page.do_import(self.source, self.target, Selection(inverted=True), dry_run=True)

    def test_non_multiple_of_16_offset_is_refused(self):
        """三个方向必须对齐区段。"""
        for offset in ((1, 0, 0), (0, 0, -1), (15, 0, 0), (16, 0, 17),
                       (0, -1, 0), (0, 16.5, 0)):
            with self.assertRaises(ValueError, msg=offset):
                page.do_import(self.source, self.target, self.source_selection(),
                               offset=offset, dry_run=True)
        # 16 的倍数（含负数）照常可用
        report = page.do_import(self.source, self.target, self.source_selection(),
                                offset=(-16, 0, 32), dry_run=True)
        self.assertTrue(report["ok"], report.get("error"))


# ----------------------------------------------------------------- 窗口

class WindowTests(TmpBase):
    def setUp(self):
        super().setUp()
        self.win = page.ChunkWindow(None, None, None)
        self.addCleanup(self._close)
        self.win.show()
        pump(30)

    def _close(self):
        self.win.wait_all_workers(5000)
        self.win.hide()
        self.win.deleteLater()
        pump(30)

    def test_title_and_controls(self):
        self.assertIn("区块管理", self.win.windowTitle())
        for name in ("path_edit", "browse_btn", "dim_combo", "expr_edit", "preview_btn",
                     "select_all_btn", "clear_sel_btn", "delete_btn", "export_btn",
                     "export_edit", "import_btn", "import_src_combo", "offset_x",
                     "offset_y", "offset_z", "overwrite_check", "backup_check",
                     "log_view", "status_label", "selection_label", "menu_bar"):
            self.assertTrue(hasattr(self.win, name), name)

    def test_menu_bar_restores_view_selection_and_tools(self):
        menus = [menu.title() for menu in self.win.menu_bar.findChildren(QtWidgets.QMenu)]
        self.assertEqual(menus[:3], ["查看", "选区", "工具"])
        self.assertIn("区块网格", [a.text() for a in self.win.menu_bar.actions()[0].menu().actions()])
        self.assertIn("坐标框选", [a.text() for a in self.win.menu_bar.actions()[1].menu().actions()])

    def test_color_menu_remains_clickable_beside_credit(self):
        bar = self.win.menu_bar
        action = bar.actions()[3]
        self.assertEqual(action.text(), "地图配色")
        credit = bar.cornerWidget()
        self.assertIn("Querz", credit.toolTip())
        for extra in (135, 700, 135):
            bar.setFixedWidth(bar.actionGeometry(action).right() + extra)
            pump(25)
            rect = bar.actionGeometry(action)
            self.assertFalse(rect.intersects(credit.geometry()))
            self.assertEqual(bar.actionAt(rect.center()), action)
            if extra == 700:
                self.assertEqual(credit.text(), credit.accessibleName())

    def test_world_dir_fills_dimensions(self):
        self.win.set_world_dir(self.world)
        self.assertEqual(self.win.dim_combo.count(), 1)
        self.assertEqual(Path(self.win.current_dim_dir()), self.world.resolve())
        self.assertTrue(self.win.preview_btn.isEnabled())

    def test_bad_world_dir_shows_hint_and_no_dimensions(self):
        self.win.set_world_dir(self.tmp / "not-a-world")
        self.assertEqual(self.win.dim_combo.count(), 0)
        self.assertEqual(self.win.current_dim_dir(), "")
        self.assertFalse(self.win.preview_btn.isEnabled())
        self.assertTrue(self.win.world_hint.isVisible())

    def test_cancel_scan_sets_worker_event(self):
        import threading
        event = threading.Event()
        old = self.win._worker
        self.win._worker = mock.Mock(cancel=event)
        try:
            self.win.cancel_scan()
            self.assertTrue(event.is_set())
        finally:
            self.win._worker = old

    def test_cancelled_scan_does_not_replace_selection(self):
        self.win._selection_dump = {"version": 1, "inverted": False,
                                    "regions": {"0,0": "01"}}
        self.win._on_scan_done({"ok": True, "cancelled": True}, "preview")
        self.assertIn("取消", self.win.status_label.text())
        self.assertIsNotNone(self.win._selection_dump)

    def test_empty_preview_loads_terrain_without_selection(self):
        """和 MCA Selector 一致：打开地图不选中任何区块。"""
        self.win.set_world_dir(self.world)
        self.win.start_scan()
        self.assertTrue(pump_until(lambda: not self.win.is_busy(), 20),
                        "扫描线程没有在 20 秒内结束")
        pump(30)
        self.assertIn("未选中", self.win.status_label.text())
        self.assertIn("还没有选区", self.win.selection_label.text())
        self.assertIsNone(self.win.selection_dump())
        self.assertEqual(self.win.preview_map.point_count(), 0)
        self.assertTrue(self.win.preview_map.has_image())
        self.assertEqual(self.win._selection_count, 0)

    def test_empty_preview_does_not_scan_chunks(self):
        """留空预览只数 header：绝不调用 scan_dimension/scan_selection。"""
        from unittest import mock
        self.win.set_world_dir(self.world)
        with mock.patch.object(page, "scan_selection",
                               side_effect=AssertionError("不该全量扫描")):
            self.win.start_scan()
            self.assertTrue(pump_until(lambda: not self.win.is_busy(), 20))
        self.assertIn("未选中", self.win.status_label.text())
        self.assertTrue(pump_until(lambda: not self.win._needs_render(0, 0), 15),
                        "空预览应该把可见区域地形浇出来")

    def test_expression_preview_scans_without_rendering(self):
        """有表达式时只求选区，底图交给可见区域懒渲染。"""
        from unittest import mock
        payload = {"ok": True, "count": 3, "dim_dir": str(self.world),
                   "selection": {"version": 1, "inverted": False,
                                 "regions": {"0,0": "0111"}},
                   "unreadable_total": 0, "broken_total": 0}
        self.win.set_world_dir(self.world)
        with mock.patch.object(page, "scan_selection", return_value=payload) as scan:
            self.win.expr_edit.setText("DataVersion >= 0")
            self.win.start_scan()
            self.assertTrue(pump_until(lambda: not self.win.is_busy(), 20))
        self.assertFalse(scan.call_args.kwargs.get("render", True))

    def test_queue_skips_regions_with_fresh_tiles(self):
        self.win.set_world_dir(self.world)
        self.win.start_scan()
        self.assertTrue(pump_until(lambda: not self.win.is_busy(), 20))
        self.assertTrue(pump_until(lambda: not self.win._needs_render(0, 0), 15))
        self.win._terrain_queue.clear()
        self.win._queue_visible_regions()
        self.assertNotIn((0, 0), self.win._terrain_queue,
                         "已有新鲜缓存的可见区域不该再排队渲染")
        self.assertFalse(self.win._needs_render(0, 0))
        self.win.set_world_dir(self.world)
        self.win.start_scan(select_all=True)
        self.assertTrue(pump_until(lambda: not self.win.is_busy(), 20))
        pump(30)
        self.assertIn("3", self.win.selection_label.text())
        self.assertEqual(self.win.selection_dump()["regions"].keys().__len__(), 1)
        self.assertEqual(self.win.preview_map.point_count(), 3)
        self.assertTrue(self.win.preview_map.has_image())

    def test_y_controls_match_mca_selector(self):
        self.assertEqual(self.win.y_slider.minimum(), -64)
        self.assertEqual(self.win.y_slider.maximum(), 319)
        self.assertEqual(self.win.y_spin.minimum(), -64)
        self.assertEqual(self.win.y_spin.maximum(), 2047)
        self.assertEqual(self.win.y_spin.value(), 319)
        self.assertFalse(self.win.layer_check.isChecked())
        self.assertFalse(self.win.caves_check.isChecked())

    def _wait_for_map(self):
        w = self.win
        self.assertTrue(pump_until(lambda: not (
            w.is_busy() or w._thread or w._terrain_thread or w._terrain_queue
            or w._terrain_timer.isActive())))
        w.preview_map.grab()

    def test_palette_import_refresh_and_reset_keep_view_selection_and_history(self):
        w, view = self.win, self.win.preview_map
        w.set_world_dir(self.world)
        w.start_scan(select_all=True)
        self._wait_for_map()
        w._invert_selection()
        view.go_to(8, 8)
        offset = QtCore.QPointF(view._offset)
        selection, undo = w.selection_dump(), list(w._undo)
        original = view._render_key
        file = self.tmp / "client.json"
        file.write_text('{"format":1,"colors":{"minecraft:oak_log":"#ff0000"}}', encoding="utf-8")
        with mock.patch.object(QtWidgets.QFileDialog, "getOpenFileName", return_value=(str(file), "")):
            w._menu_actions["palette_table"].trigger()
            self._wait_for_map()
        self.assertEqual(view.palette_plan.count, 1)
        first = view._render_key
        self.assertNotEqual(first, original)
        red = view._region_image(0, 0).toImage().pixelColor(8, 8)
        self.assertGreater(red.red(), red.blue())
        file.write_text('{"format":1,"colors":{"minecraft:oak_log":"#0000ff"}}', encoding="utf-8")
        w._menu_actions["palette_refresh"].trigger()
        self._wait_for_map()
        blue = view._region_image(0, 0).toImage().pixelColor(8, 8)
        self.assertGreater(blue.blue(), blue.red())
        self.assertNotEqual(first, view._render_key)
        file.write_text("broken", encoding="utf-8")
        before = view._render_key
        w._menu_actions["palette_refresh"].trigger()
        self._wait_for_map()
        self.assertEqual(view._render_key, before)
        self.assertIn("已保留", w.status_label.text())
        w._menu_actions["palette_auto"].trigger()
        self._wait_for_map()
        self.assertEqual(view._render_key, original)
        self.assertEqual(view._offset, offset)
        self.assertEqual(w.selection_dump(), selection)
        self.assertEqual(list(w._undo), undo)

    def test_link_before_preview_and_isolate_source_and_other_world(self):
        w, view = self.win, self.win.preview_map
        w.set_world_dir(self.world)
        instance = self.tmp / "整合包"
        instance.mkdir()
        table = instance / "mct-colors.json"
        table.write_text('{"format":1,"colors":{"minecraft:stone":"#22cc44"}}', encoding="utf-8")
        with mock.patch.object(QtWidgets.QFileDialog, "getExistingDirectory", return_value=str(instance)):
            w._menu_actions["palette_instance"].trigger()
            self._wait_for_map()
        self.assertEqual(view.palette_plan.table, str(table))
        self.assertEqual(w._palette_options, {"instance": str(instance)})
        other = make_world(self.tmp / "different")
        self.assertTrue(w.add_import_source(other))
        w._on_scan_done(page.ChunkScanWorker(other, render=False)._work(), "import_scan")
        self.assertFalse(view.palette_plan.table)
        self.assertFalse(w._menu_actions["palette_table"].isEnabled())
        w.start_scan()
        self._wait_for_map()
        self.assertEqual(view.palette_plan.table, str(table))
        w.set_world_dir(other)
        self.assertFalse(w._palette_options)
        w.start_scan()
        self._wait_for_map()
        self.assertFalse(view.palette_plan.table)

    def test_pack_change_stops_stale_jobs_until_refresh(self):
        from core.mca.pack_sources import SourceChangedError
        w = self.win
        w.set_world_dir(self.world)
        with mock.patch("core.mca.maprender.render_chunk", side_effect=SourceChangedError("file")) as run:
            w.start_scan()
            self._wait_for_map()
            self.assertTrue(w._palette_stale)
            self.assertIn("刷新方块颜色", w.status_label.text())
            w._queue_visible_regions()
            w._on_region_needed(0, 0)
            self.assertFalse(w._terrain_queue)
            self.assertEqual(run.call_count, 1)
        w._menu_actions["palette_refresh"].trigger()
        self._wait_for_map()
        self.assertFalse(w._palette_stale)
        self.assertIsNotNone(w.preview_map._region_image(0, 0))

    def test_surface_batch_presents_near_tiles_before_completion_and_reads_cache_off_gui(self):
        import threading
        from core.mca import maprender
        w, view = self.win, self.win.preview_map
        view.setFixedSize(1100, 1100)
        coords = [(x, z) for x in (-2, -1, 0, 1) for z in (-1, 0)]
        for x, z in coords:
            write_region(self.world / "region" / f"r.{x}.{z}.mca", {
                0: (modern_chunk(32 * x, 32 * z), C.ZLIB, 10)})
        w.set_world_dir(self.world)
        gate = threading.Event()
        started = threading.Event()
        loads = []
        load, render = maprender.load_region_tile, maprender.render_chunk

        def track(*args, **kwargs):
            loads.append(QtCore.QThread.currentThread() == APP.thread())
            return load(*args, **kwargs)

        def pause_second_region(*args, **kwargs):
            if started.is_set():
                gate.wait(5)
            started.set()
            return render(*args, **kwargs)

        with mock.patch.dict(os.environ, MCTOOL_MCA_RENDER_WORKERS="1"), \
                mock.patch.object(maprender, "load_region_tile", side_effect=track):
            with mock.patch.object(maprender, "render_chunk", side_effect=pause_second_region):
                w.start_scan()
                try:
                    self.assertTrue(pump_until(lambda: any(view._tiles.values()), 4))
                    self.assertTrue(w._terrain_thread)
                    self.assertIn("pending", view._tile_states.values())
                finally:
                    gate.set()
                self._wait_for_map()
            self.assertEqual(view.terrain_regions(), set(coords))
            self.assertTrue(all(view._region_image(*c) is not None for c in coords))
            self.assertFalse(view._tile_states)
            loads.clear()
            with mock.patch.object(maprender, "render_chunk", side_effect=AssertionError) as rerender:
                w.start_scan()
                self._wait_for_map()
                rerender.assert_not_called()
            self.assertEqual(loads, [False] * len(coords))
            self.assertTrue(all(view._region_image(*c) is not None for c in coords))
            self.assertFalse(view._tile_states)

    def test_disjoint_pan_cancels_old_work_and_queues_return_trip(self):
        w, view = self.win, self.win.preview_map
        w.set_world_dir(self.world)
        w._on_scan_done(page.ChunkTerrainPreviewWorker(self.world)._work(), "terrain")
        worker = page.ChunkTerrainWorker(self.world, [(0, 0)])
        w._terrain_worker = worker
        view.go_to(10**6, 10**6)
        self.assertTrue(worker.cancel.is_set())
        view.go_to(0, 0)
        self.assertEqual(w._terrain_queue, {(0, 0)})
        w._on_terrain_progress(dict(rendered=[(0, 0)], pixels=[[1]], zoom=1))
        self.assertIsNone(view._region_image(0, 0))
        w._terrain_worker = None
        self._wait_for_map()
        self.assertIsNotNone(view._region_image(0, 0))

    def test_height_failure_shows_successes_and_clears_pending_even_without_attempts(self):
        w, view = self.win, self.win.preview_map
        w.set_world_dir(self.world)
        view.set_dimension(self.world)
        coords = [(0, 0), (1, 0)]
        w._terrain_worker = page.ChunkTerrainWorker(self.world, coords, render_height=64,
                                                    height_cache=w._height_cache)
        try:
            view._tile_states.update(dict.fromkeys(coords, "pending"))
            w._on_terrain_progress(dict(rendered=[coords[0]], pixels=[[0xFF112233]], zoom=1))
            w._on_terrain_failed("second region")
            self.assertIsNotNone(view._region_image(0, 0))
            self.assertEqual(view._tile_states, {(1, 0): "failed"})
            self.assertFalse(w._terrain_pending_tiles)
            self.assertFalse(w._terrain_pending_results)
            view.set_tile_state((1, 0), "pending")
            w._on_terrain_done(dict(ok=False, error="early error", attempted=[]))
            self.assertEqual(view._tile_states, {(1, 0): "failed"})
        finally:
            w._terrain_worker = None

    def test_height_drag_cancels_surface_and_release_skips_intermediate_slice(self):
        w = self.win
        surface = page.ChunkTerrainWorker(self.world, [(0, 0)])
        w._terrain_worker = surface
        w.y_slider.setSliderDown(True)
        try:
            w.y_slider.setValue(72)
            self.assertTrue(pump_until(surface.cancel.is_set, 2))
            layer = page.ChunkTerrainWorker(self.world, [(0, 0)], render_height=72,
                                           height_cache=w._height_cache)
            w._terrain_worker = layer
            w.y_slider.setValue(40)
            pump(40)
            self.assertFalse(layer.cancel.is_set())
            w.y_slider.setSliderDown(False)
            self.assertTrue(pump_until(layer.cancel.is_set, 2))
            self.assertEqual(w.preview_map._render_height, 40)
        finally:
            w._terrain_worker = None
            w.y_slider.setSliderDown(False)

    def test_remote_only_world_opens_on_generated_chunk_and_rescan_keeps_view(self):
        w, view = self.win, self.win.preview_map
        other = self.tmp / "remote"
        write_region(other / "region" / "r.-26.9.mca", {
            3 + 32 * 12: (modern_chunk(-26 * 32 + 3, 9 * 32 + 12), C.ZLIB, 10)})
        write_region(other / "region" / "r.0.0.mca", {})
        w.set_world_dir(other)
        w.start_scan()
        self._wait_for_map()
        self.assertEqual(view.chunk_at(view.rect().center()), (-26 * 32 + 3, 9 * 32 + 12))
        self.assertIsNotNone(view._region_image(-26, 9))
        self.assertIsNone(w.selection_dump())
        view.reset_view()
        view.set_scale(2)
        offset = QtCore.QPointF(view._offset)
        w.start_scan()
        self._wait_for_map()
        self.assertEqual(view._offset, offset)
        self.assertEqual(view.scale(), 2)

    def test_palette_phase_and_generated_chunk_placeholder(self):
        w, view = self.win, self.win.preview_map
        worker = page.ChunkTerrainPreviewWorker(self.world)
        worker.progress.connect(w._on_progress)
        data = worker._work()
        self.assertEqual(w.progress_bar.maximum(), 0)
        self.assertIn("正在读取方块颜色", w.status_label.text())
        image = view._chunk_outline(data["occupancy"][(0, 0)])
        self.assertGreater(image.pixelColor(2, 0).alpha(), 0)
        self.assertEqual(image.pixelColor(3, 0).alpha(), 0)
        self.assertIn("蓝灰色", view._terrain_notice({"pending", "outline"}, False))

    def test_height_batch_commits_tiles_together(self):
        w = self.win
        w._terrain_worker = page.ChunkTerrainWorker(self.world, [(0, 0), (1, 0)],
                                                    render_height=64, height_cache=w._height_cache)
        calls = []
        original = w.preview_map.accept_tile
        w.preview_map.accept_tile = lambda *args: calls.append(args)
        try:
            w._on_terrain_progress({"rendered": [[0, 0]], "pixels": [[1]],
                                    "zoom": 1, "stamp": "a", "key": "k"})
            self.assertEqual(calls, [])
            w._on_terrain_progress({"rendered": [[1, 0]], "pixels": [[2]],
                                    "zoom": 1, "stamp": "b", "key": "k"})
            self.assertEqual(calls, [])
            w._on_terrain_done({})
            self.assertEqual([item[0] for item in calls], [(0, 0), (1, 0)])
        finally:
            w.preview_map.accept_tile = original
            w._terrain_worker = None

    def test_far_zoom_reuses_preview_headers_without_disk_or_terrain_jobs(self):
        from core.mca import maprender
        w = self.win
        w.set_world_dir(self.world)
        w.start_scan()
        self._wait_for_map()
        view = w.preview_map
        self.assertEqual(set(view._occupancy), {(0, 0)})
        view.set_show_region_grid(False)
        with mock.patch.object(maprender, "region_stamp", return_value=None) as stat, \
                mock.patch.object(maprender, "load_region_tile", return_value=None) as load, \
                mock.patch.object(w, "_on_region_needed") as need:
            for scale in (16, 32, 48, page.MAX_SCALE, 16):
                view.set_scale(scale)
                view.go_to(0, 0)
                image = view.grab().toImage()
                origin = (view.region_rect(0, 0).topLeft() * image.devicePixelRatio()).toPoint()
                self.assertEqual(image.pixelColor(origin).rgb(), maprender.HEADER_COLOR)
                self.assertFalse(w._terrain_queue)
            stat.assert_not_called()
            load.assert_not_called()
            need.assert_not_called()
        view.set_scale(1)
        self._wait_for_map()
        self.assertIsNotNone(view._region_image(0, 0))

    def test_mid_zoom_reads_cache_off_gui_thread_and_replaces_stale_queue(self):
        from core.mca import maprender
        w = self.win
        w.set_world_dir(self.world)
        w.start_scan()
        self._wait_for_map()
        view = w.preview_map
        calls = []
        load = maprender.load_region_tile

        def track(*args, **kwargs):
            calls.append(QtCore.QThread.currentThread() == APP.thread())
            return load(*args, **kwargs)

        with mock.patch.object(maprender, "load_region_tile", side_effect=track):
            view.set_scale(4)
            view.go_to(0, 0)
            self.assertEqual(w._terrain_queue, {(0, 0)})
            view.go_to(10**6, 10**6)
            self.assertFalse(w._terrain_queue)
            view.go_to(0, 0)
            self._wait_for_map()
            self.assertEqual(view._region_image(0, 0).width(), 128)
            self.assertEqual(calls, [False])
            view.set_scale(8)
            view.set_scale(32)
            self.assertFalse(w._terrain_queue)
            view.set_scale(4)
            self.assertFalse(w._terrain_queue)
            self.assertEqual(view._region_image(0, 0).width(), 128)

    def test_far_zoom_after_expression_scan_fetches_only_visible_headers(self):
        w = self.win
        w.set_world_dir(self.world)
        w._on_scan_done(page.scan_selection(self.world), "preview")
        view = w.preview_map
        view.set_scale(32)
        view.go_to(0, 0)
        with mock.patch.object(w._height_cache, "render") as render:
            self._wait_for_map()
            render.assert_not_called()
        self.assertEqual(view._occupancy[(0, 0)][0], 0b11100000)
        self.assertTrue(view._pages)
        view.set_dimension(self.tmp / "other")
        self.assertFalse(view._occupancy)
        self.assertFalse(view._pages)

    def test_height_drag_updates_while_held_and_reuses_recent_tiles(self):
        from unittest.mock import patch
        w = self.win
        w.set_world_dir(self.world)
        w.start_scan()
        self._wait_for_map()
        view = w.preview_map
        w.y_slider.setSliderDown(True)
        try:
            with patch.object(w._height_cache, "render", wraps=w._height_cache.render) as render:
                w.y_slider.setValue(200)
                self._wait_for_map()
                self.assertEqual(view._render_height, 200)
                self.assertEqual(render.call_count, 0)  # 高于最高方块
                w.y_slider.setValue(7)
                self._wait_for_map()
                self.assertEqual(view._render_height, 7)
                first = view._region_image(0, 0).toImage()
                self.assertEqual(render.call_count, 1)
                for y in range(8, 15):
                    w.y_slider.setValue(y)
                self._wait_for_map()
                self.assertEqual(view._render_height, 14)
                self.assertEqual(render.call_count, 2)
                w.y_slider.setValue(7)
                self._wait_for_map()
                self.assertEqual(view._region_image(0, 0).toImage(), first)
                self.assertEqual(render.call_count, 2)
                view.set_scale(2)
                self._wait_for_map()
                self.assertEqual(view._region_image(0, 0).width(), 256)
                view.set_scale(1)
                self._wait_for_map()
                self.assertEqual(view._region_image(0, 0).toImage(), first)
                self.assertEqual(render.call_count, 3)
        finally:
            w.y_slider.setSliderDown(False)

    def test_y_change_keeps_pixels_while_busy_then_renders(self):
        w = self.win
        w.set_world_dir(self.world)
        w.start_scan()
        self._wait_for_map()
        view = w.preview_map
        view.go_to(8, 8)
        center = view.rect().center()
        self.assertIsNotNone(view._region_image(0, 0))
        w._set_busy(True, "save_selection")
        w.y_slider.setValue(8)
        self.assertTrue(pump_until(lambda: view._render_height == 8))
        self.assertEqual(w._terrain_queue, {(0, 0)})
        self.assertIsNone(view._region_image(0, 0))
        image = view.grab().toImage()
        self.assertNotEqual(grab_color(image, center.x(), center.y()), QtGui.QColor(page.EMPTY_COLOR))
        w._set_busy(False)
        self._wait_for_map()
        self.assertIsNotNone(view._region_image(0, 0))
        self.assertNotIn((0, 0), view._tile_states)

    def test_empty_layer_and_surface_preserve_selection_and_view(self):
        w = self.win
        w.set_world_dir(self.world)
        w.start_scan(select_all=True)
        self._wait_for_map()
        view = w.preview_map
        view.set_scale(0.5)
        view.go_to(21, 9)
        selection = w.selection_dump()
        offset = QtCore.QPointF(view._offset)
        w.caves_check.setChecked(True)
        w.layer_check.setChecked(True)
        self.assertFalse(w.caves_check.isChecked())
        w.y_spin.setValue(-20)
        self._wait_for_map()
        self.assertEqual(view._tile_states[(0, 0)], "empty")
        self.assertIn("-20", view._terrain_notice({"empty"}, False))
        self.assertFalse(view._terrain_notice({"empty"}, True))
        self.assertIn((0, 0), view._reference)
        self.assertIsNone(view._region_image(0, 0))
        w.surface_btn.click()
        self._wait_for_map()
        self.assertEqual(w.y_slider.value(), 319)
        self.assertEqual(w.y_spin.value(), 319)
        self.assertFalse(w.layer_check.isChecked())
        self.assertIsNotNone(view._region_image(0, 0))
        self.assertEqual(w.selection_dump(), selection)
        self.assertEqual(view._offset, offset)
        self.assertEqual(view.scale(), 0.5)
        view.set_dimension(self.tmp / "different")
        self.assertFalse(view._reference)

    def test_old_y_result_cannot_mark_new_layer_empty(self):
        w = self.win
        worker = page.ChunkTerrainWorker(self.world, [(0, 0)])
        w._terrain_worker = worker
        w.y_spin.setValue(7)
        w._apply_render_settings()
        self.assertTrue(worker.cancel.is_set())
        w._on_terrain_done({"attempted": [[0, 0]], "key": "old"})
        self.assertFalse(w._terrain_skipped)
        self.assertFalse(w.preview_map._tile_states)
        w._terrain_worker = None
        w._on_terrain_done({"attempted": [[0, 0]], "failures": 1})
        self.assertFalse(w._terrain_skipped)
        self.assertEqual(w.preview_map._tile_states[(0, 0)], "failed")

    def test_y_spin_updates_render_mode_after_debounce(self):
        self.win.set_world_dir(self.world)
        self.win.start_scan()
        self.assertTrue(pump_until(lambda: not self.win.is_busy(), 20))
        self.assertEqual(self.win.preview_map._render_height, 319)

        self.win.y_spin.setValue(64)
        self.assertEqual(self.win.y_slider.value(), 64)      # 滑条同步
        self.assertTrue(pump_until(lambda: self.win._render_height == 64, 5))
        self.assertEqual(self.win.preview_map._render_height, 64)
        from core.mca import maprender
        self.assertEqual(self.win.preview_map._render_key,
                         maprender.render_key(64, False, False))

        self.win.layer_check.setChecked(True)
        self.assertTrue(pump_until(lambda: self.win._render_layer_only, 5))
        self.assertEqual(self.win.preview_map._render_key,
                         maprender.render_key(64, True, False))
        self.win.set_world_dir(self.world)
        self.win.expr_edit.setText("NoSuchField = 1")
        self.win.start_scan()
        self.assertFalse(self.win.is_busy())
        self.assertIn("表达式", self.win.status_label.text())

    def test_clear_selection(self):
        self.win.set_world_dir(self.world)
        self.win.start_scan(select_all=True)
        self.assertTrue(pump_until(lambda: not self.win.is_busy(), 20))
        self.win._clear_selection()
        self.assertIsNone(self.win.selection_dump())
        self.assertIn("还没有选区", self.win.selection_label.text())
        self.assertEqual(self.win.preview_map.point_count(), 0)
        # 清空选区不影响地形底图，地图仍可直接框选
        self.assertTrue(self.win.preview_map.has_image())
        self.assertEqual(self.win._scan_dim, str(self.win.current_dim_dir()))

    def test_map_drag_updates_selection(self):
        self.win.set_world_dir(self.world)
        self.win.start_scan(select_all=True)
        self.assertTrue(pump_until(lambda: not self.win.is_busy(), 20))
        before = self.win._selection_count
        self.assertGreater(before, 0)
        self.win._on_map_selection(0, 0, 0, 0, False)
        self.assertEqual(self.win._selection_count, before - 1)
        self.assertEqual(self.win.preview_map.point_count(), before - 1)
        self.win._on_map_selection(0, 0, 0, 0, True)
        self.assertEqual(self.win._selection_count, before)
        self.assertEqual(self.win.preview_map.point_count(), before)
        self.assertIn("个区块", self.win.selection_label.text())

    def test_map_drag_on_fresh_terrain_starts_new_selection(self):
        """空表达式只加载地形，此时在图上框选就是新建选区。"""
        self.win.set_world_dir(self.world)
        self.win.start_scan()
        self.assertTrue(pump_until(lambda: not self.win.is_busy(), 20))
        self.assertIsNone(self.win.selection_dump())
        self.assertTrue(self.win.preview_map.has_image())
        self.win._on_map_selection(1, 0, 2, 0, True)
        self.assertEqual(self.win._selection_count, 2)
        self.assertEqual(self.win.preview_map.point_count(), 2)
        self.assertIsNotNone(self.win.selection_dump())

    def test_busy_disables_actions(self):
        self.win.set_world_dir(self.world)
        self.win._set_busy(True, "preview")
        self.assertFalse(self.win.preview_btn.isEnabled())
        self.assertFalse(self.win.select_all_btn.isEnabled())
        self.assertTrue(self.win.path_edit.isReadOnly())
        self.win._set_busy(False)
        self.assertTrue(self.win.preview_btn.isEnabled())
        self.assertFalse(self.win.path_edit.isReadOnly())

    def test_offset_spinboxes_step_by_chunk(self):
        self.assertEqual(self.win.offset_x.singleStep(), 16)
        self.assertEqual(self.win.offset_y.singleStep(), 16)
        self.assertEqual(self.win.offset_z.singleStep(), 16)

    def test_import_blocks_unaligned_y_before_planning(self):
        self.win.set_world_dir(self.world)
        source = make_world(self.tmp / "other")
        self.assertTrue(self.win.add_import_source(str(source)))
        self.win._import_scan = page.scan_selection(source)
        self.win.offset_y.setValue(-1)
        with mock.patch.object(self.win, "_start_worker") as start:
            self.win.start_import()
        start.assert_not_called()
        self.assertIn("16", self.win.status_label.text())

    def test_editing_world_path_invalidates_old_dimensions(self):
        """改成另一个路径后，旧维度必须立刻作废，否则删除会打到上一个存档。"""
        self.win.set_world_dir(self.world)
        self.assertEqual(self.win.dim_combo.count(), 1)
        other = make_world(self.tmp / "other-world")
        self.win.path_edit.setText(str(other))
        self.assertEqual(self.win.dim_combo.count(), 0)
        self.assertEqual(self.win.current_dim_dir(), "")
        self.assertEqual(self.win.import_src_combo.count(), 0)
        self.assertFalse(self.win.delete_btn.isEnabled())
        self.assertTrue(self.win.world_hint.isVisible())
        self.win.path_edit.returnPressed.emit()        # 回车重新发现维度
        self.assertEqual(self.win.dim_combo.count(), 1)
        self.assertEqual(Path(self.win.current_dim_dir()), other.resolve())

    def test_changing_import_source_drops_old_scan(self):
        self.win._import_scan = {"count": 3, "selection": {"inverted": False}}
        self.win.import_count_label.setText("3")
        self.win._on_import_src_changed()
        self.assertIsNone(self.win._import_scan)
        self.assertEqual(self.win.import_count_label.text(), "")
        self.assertFalse(self.win.import_btn.isEnabled())

    def test_source_map_cannot_delete_or_export_previous_target_selection(self):
        self.win.set_world_dir(self.world)
        self.win.export_edit.setText(str(self.tmp / "out"))
        self.win._on_scan_done(page.scan_selection(self.world), "select_all")
        self.assertTrue(self.win.delete_btn.isEnabled())
        source = make_world(self.tmp / "source", [(5, 5, ("minecraft:stone",))])
        self.assertTrue(self.win.add_import_source(str(source)))
        self.win._on_scan_done(page.scan_selection(source), "import_scan")
        self.assertFalse(self.win.delete_btn.isEnabled())
        self.assertFalse(self.win.export_btn.isEnabled())
        self.assertFalse(self.win.clear_sel_btn.isEnabled())
        self.assertTrue(self.win.import_btn.isEnabled())
        self.win._on_map_selection(5, 5, 5, 5, True)
        self.assertIsNone(self.win.selection_dump())

    def test_rendered_or_failed_tiles_are_not_cached_as_empty(self):
        self.win._on_terrain_done({"attempted": [[0, 0], [1, 1]], "rendered": [[0, 0]],
                                   "key": "test"})
        self.assertEqual(self.win._terrain_skipped, {(1, 1, "test")})
        self.win._on_terrain_done({"attempted": [[2, 2]], "key": "test", "error": "missing lz4"})
        self.assertNotIn((2, 2, "test"), self.win._terrain_skipped)
        self.assertIn("missing lz4", self.win.log_view.toPlainText())

    def test_pending_chain_dropped_on_close_clears_busy(self):
        """关窗后排队任务被丢掉时，busy 必须复位，否则下次打开全是灰按钮。"""
        self.win._busy = True
        self.win._busy_action = "delete"
        self.win._pending = lambda: None
        self.win._closing = True
        try:
            self.win._on_thread_finished()
        finally:
            self.win._closing = False
        self.assertFalse(self.win._busy)
        self.assertIsNone(self.win._pending)
        # 用不依赖世界目录的控件判断：浏览按钮可点、路径框不再只读
        self.assertTrue(self.win.browse_btn.isEnabled())
        self.assertFalse(self.win.path_edit.isReadOnly())

    def test_set_theme_is_safe(self):
        self.win.set_theme(DARK_THEME)
        self.win.set_theme(LIGHT_THEME)
        self.win.set_theme(None)
        self.win.set_theme({})

    def test_card_content_keeps_section_margins(self):
        """卡片内容的布局边距必须沿用 SectionFrame 的 contentsMargins。

        设成 0 会让内容盖住卡片标题、贴住左边框（标签被输入框压住的截图问题）。
        """
        for card in (self.win.dim_card, self.win.filter_card,
                     self.win.select_card, self.win.action_card):
            margin = card.contentsMargins()
            layout_margin = card.layout().contentsMargins()
            self.assertEqual(
                (layout_margin.left(), layout_margin.top(),
                 layout_margin.right(), layout_margin.bottom()),
                (margin.left(), margin.top(), margin.right(), margin.bottom()))
            self.assertGreater(layout_margin.left(), 4)
            self.assertGreater(layout_margin.top(), 8)      # 给标题让出的高度

    def test_external_import_source_can_be_added(self):
        """「选择存档」能把导出的维度目录加进导入来源，而不是只能选当前存档的维度。"""
        self.win.set_world_dir(self.world)
        exported = make_world(self.tmp / "exported",
                              [(0, 0, ("minecraft:stone",))])
        self.assertTrue(self.win.add_import_source(str(exported)))
        self.assertEqual(Path(self.win._import_source_dir()), Path(exported).resolve())
        self.assertIn("外部", self.win.import_src_combo.currentText())
        self.assertIsNone(self.win._import_scan)
        self.assertEqual(self.win.import_count_label.text(), "")
        # 重复添加同一目录不产生重复项
        count = self.win.import_src_combo.count()
        self.assertTrue(self.win.add_import_source(str(exported)))
        self.assertEqual(self.win.import_src_combo.count(), count)
        # 没有 region/ 的目录拒绝
        self.assertFalse(self.win.add_import_source(str(self.tmp / "nope")))
        self.assertIn("不存在", self.win.status_label.text())

    def test_import_source_survives_refresh(self):
        """刷新目标世界的维度时，外部导入来源必须保留，不能悄悄回到目标维度。"""
        self.win.set_world_dir(self.world)
        exported = make_world(self.tmp / "exported",
                              [(0, 0, ("minecraft:stone",))])
        self.assertTrue(self.win.add_import_source(str(exported)))
        self.win.refresh_dimensions()
        self.assertIn("外部", self.win.import_src_combo.currentText())
        self.assertEqual(Path(self.win._import_source_dir()), Path(exported).resolve())

    def test_source_equal_to_target_is_refused(self):
        """把当前维度自己当导入来源时要说清楚，而不是静默变成一行灰按钮。"""
        self.win.set_world_dir(self.world)
        self.assertFalse(self.win.add_import_source(str(self.world)))
        self.assertIn("当前维度", self.win.status_label.text())
        self.assertFalse(self.win.import_scan_btn.isEnabled())

    def test_browse_source_scans_immediately(self):
        """点「选择存档」选好后立刻扫描，马上就能看到可导入的区块数。"""
        self.win.set_world_dir(self.world)
        exported = make_world(self.tmp / "exported",
                              [(4, 4, ("minecraft:stone",))])
        with mock.patch.object(page.QtWidgets.QFileDialog, "getExistingDirectory",
                               return_value=str(exported)):
            self.win._browse_import_source()
        self.assertTrue(pump_until(lambda: not self.win.is_busy(), 20))
        pump(40)
        self.assertEqual(int((self.win._import_scan or {}).get("count") or 0), 1)
        self.assertIn("1", self.win.import_count_label.text())

    def test_import_from_external_directory_flow(self):
        """完整链路：选外部导出的维度 → 扫描源 → 导入计划确认 → 区块落进当前维度。"""
        self.win.set_world_dir(self.world)
        exported = make_world(self.tmp / "exported",
                              [(5, 5, ("minecraft:stone",))])
        self.assertTrue(self.win.add_import_source(str(exported)))
        self.win.start_import_scan()
        self.assertTrue(pump_until(lambda: not self.win.is_busy(), 20))
        pump(60)
        self.assertEqual(int((self.win._import_scan or {}).get("count") or 0), 1)
        self.win._ask_plan = lambda *a, **k: True
        self.win.start_import()
        self.assertTrue(pump_until(lambda: not self.win.is_busy(), 30))
        pump(50)
        region = Region.open(self.world / "region" / "r.0.0.mca")
        self.assertIn(5 + 5 * 32, region.indices())        # 区块 (5,5) 的序号
        self.assertTrue(block_names(self.world / "region" / "r.0.0.mca", 5, 5))

    def test_import_plan_text_warns_when_nothing_would_be_written(self):
        """全部区块都会因「目标已有」被跳过时，计划框必须显式警告。"""
        self.win.set_world_dir(self.world)
        duplicate = make_world(self.tmp / "dup", [(0, 0, ("minecraft:stone",))])
        self.win.add_import_source(str(duplicate))
        text = self.win._import_plan_text({"imported": 0, "skipped": 1})
        self.assertIn("不会写入任何区块", text)
        self.assertIn("覆盖已有", text)

    def test_plans_explain_backup_and_whole_chunk_policy(self):
        self.win.set_world_dir(self.world)
        self.win.backup_check.setChecked(True)
        self.win.backup_edit.setText(str(self.tmp / "backup"))
        self.win.offset_y.setValue(16)
        plan = self.win._import_plan_text({"imported": 1, "skipped": 1})
        self.assertIn("整块跳过", plan)
        self.assertIn("同时移动方块", plan)
        self.assertIn(".mcc", plan)
        self.win.overwrite_check.setChecked(True)
        overwrite = self.win._import_plan_text({"imported": 1})
        self.assertIn("保留目标", overwrite)
        self.assertNotIn("整块跳过", overwrite)
        delete = self.win._delete_plan_text({"deleted": 1, "corrupt": [[1, 2, 3]],
                                             "errors": [(1, 2, "corrupt")]})
        self.assertIn(".mcc", delete)
        self.assertIn("跳过", delete)
        self.assertIn("r.1.2.mca", delete)

    def test_failed_import_is_not_reported_as_empty_selection(self):
        self.win.set_world_dir(self.world)
        report = {"imported": 0, "skipped": 1, "errors": [(1, 2, "invalid NBT")]}
        with mock.patch.object(self.win, "_build_real_worker") as worker, \
                mock.patch.object(page.QtWidgets.QMessageBox, "information") as info:
            self.win._on_plan_done(report, "import_plan")
            worker.assert_not_called()
            self.assertIn("失败", info.call_args.args[2])
            self.assertNotIn("覆盖已有", info.call_args.args[2])
            self.win._on_op_done(report, "import")
        self.assertIn("失败", self.win.status_label.text())
        self.assertIn("invalid NBT", self.win.log_view.toPlainText())

    def test_import_all_skipped_explains_nothing_was_written(self):
        """目标已有同名区块且没勾覆盖时会写入 0 个；必须弹窗说明，并确实没改文件。"""
        self.win.set_world_dir(self.world)                 # 已有区块 (0,0)
        duplicate = make_world(self.tmp / "dup", [(0, 0, ("minecraft:stone",))])
        self.assertTrue(self.win.add_import_source(str(duplicate)))
        self.win.start_import_scan()
        self.assertTrue(pump_until(lambda: not self.win.is_busy(), 20))
        pump(60)
        path = self.world / "region" / "r.0.0.mca"
        before = path.read_bytes()
        self.win._ask_plan = mock.Mock(return_value=True)
        shown = []
        with mock.patch.object(page.QtWidgets.QMessageBox, "information",
                               lambda *a, **k: shown.append(a)):
            self.win.start_import()
            self.assertTrue(pump_until(lambda: not self.win.is_busy(), 30))
            pump(50)
        self.win._ask_plan.assert_not_called()
        self.assertIsNotNone(self.win._import_scan)
        self.assertEqual(len(shown), 1)
        self.assertIn("没有写入任何区块", self.win.status_label.text())
        self.assertEqual(path.read_bytes(), before)

    def test_delete_plan_with_only_errors_does_not_write(self):
        self.win.set_world_dir(self.world)
        self.win._set_busy(True, "delete_plan")
        data = {"deleted": 0, "errors": [(1, 2, "corrupt region")]}
        with mock.patch.object(self.win, "_ask_plan") as ask:
            self.win._on_plan_done(data, "delete_plan")
        ask.assert_not_called()
        self.assertFalse(self.win.is_busy())
        self.assertIn("未执行删除", self.win.status_label.text())
        self.assertIn("corrupt region", self.win.log_view.toPlainText())

    def test_empty_export_plan_never_starts_writing(self):
        self.win.set_world_dir(self.world)
        self.win._set_busy(True, "export_plan")
        with mock.patch.object(self.win, "_ask_plan") as ask:
            self.win._on_plan_done({"exported": 0, "errors": [(1, 2, "corrupt")]}, "export_plan")
        ask.assert_not_called()
        self.assertFalse(self.win.is_busy())
        self.assertIn("未执行导出", self.win.status_label.text())

    def test_delete_flow_confirms_then_writes(self):
        """完整链路：全选 → 出计划 → 确认 → 真删 → 自动重扫。"""
        self.win.set_world_dir(self.world)
        self.win.start_scan(select_all=True)
        self.assertTrue(pump_until(lambda: not self.win.is_busy(), 20))
        pump(60)                                       # 等 _on_thread_finished 收走线程
        self.win._ask_plan = lambda *a, **k: True      # 跳过模态确认框
        self.win.start_delete()
        self.assertTrue(pump_until(lambda: not self.win.is_busy(), 30),
                        "删除流程没有在 30 秒内结束")
        pump(50)
        self.assertEqual(Region.open(self.world / "region" / "r.0.0.mca").indices(), [])
        # 自动重扫：表达式为空 → 只加载地形，不选中任何区块
        self.assertIn("还没有选区", self.win.selection_label.text())
        self.assertIsNone(self.win.selection_dump())

    def test_inverse_delete_menu_cancel_then_confirm(self):
        w = self.win
        w.set_world_dir(self.world)
        w.start_scan()
        self.assertTrue(pump_until(lambda: not w.is_busy() and w._thread is None))
        self.assertTrue(w.select_rect(1, 0, 1, 0))
        w._menu_actions["selection_invert"].trigger()
        self.assertTrue(w.selection_dump()["inverted"])
        w.export_edit.setText(str(self.tmp / "export"))
        self.assertFalse(w.export_btn.isEnabled())
        self.assertTrue(w.delete_btn.isEnabled())
        self.assertTrue(w._menu_actions["selection_delete"].isEnabled())
        backup = self.tmp / "backup"
        w.backup_check.setChecked(True)
        w.backup_edit.setText(str(backup))
        before = {p: p.read_bytes() for p in self.world.rglob("*.mca")}
        with mock.patch.object(w, "_ask_plan", return_value=False) as ask:
            w._menu_actions["selection_delete"].trigger()
            self.assertTrue(pump_until(lambda: not w.is_busy() and w._thread is None))
        ask.assert_called_once()
        self.assertIn("反选", ask.call_args.args[1])
        self.assertIn("删除 2 个区块", ask.call_args.args[1])
        self.assertIn("已取消删除", w.status_label.text())
        self.assertEqual({p: p.read_bytes() for p in self.world.rglob("*.mca")}, before)
        self.assertFalse(backup.exists())
        self.assertTrue(w.selection_dump()["inverted"])
        with mock.patch.object(w, "_ask_plan", return_value=True) as ask:
            w.delete_btn.click()
            self.assertTrue(pump_until(lambda: not w.is_busy() and w._thread is None, 30))
        ask.assert_called_once()
        for path, original in before.items():
            self.assertEqual(Region.open(path).indices(), [1], w.status_label.text())
            self.assertEqual((backup / path.relative_to(self.world)).read_bytes(), original)
        self.assertIsNone(w.selection_dump())

    def test_export_flow_confirms_then_writes(self):
        out = self.tmp / "exported"
        self.win.set_world_dir(self.world)
        self.win.start_scan(select_all=True)
        self.assertTrue(pump_until(lambda: not self.win.is_busy(), 20))
        pump(60)                                       # 等 _on_thread_finished 收走线程
        self.win.export_edit.setText(str(out))
        self.win._refresh_actions()
        self.win._ask_plan = lambda *a, **k: True
        self.win.start_export()
        self.assertTrue(pump_until(lambda: not self.win.is_busy(), 30),
                        "导出流程没有在 30 秒内结束")
        pump(50)
        self.assertTrue((out / "region" / "r.0.0.mca").exists())
        self.assertEqual(Region.open(out / "region" / "r.0.0.mca").indices(), [0, 1, 2])

    def test_close_is_hide_only(self):
        self.win.close()
        self.assertFalse(self.win.isVisible())


class PreviewMapTests(unittest.TestCase):
    """区块地图：scale/offset 模型、按下即写、整数 LOD、磁盘缓存。"""

    def make_widget(self, size=420):
        widget = page.ChunkPreview(DARK_THEME)
        self.addCleanup(widget.deleteLater)
        widget.resize(size, size)
        widget.show()
        pump(20)
        return widget

    def mouse(self, widget, kind, pos, button, buttons):
        event = QtGui.QMouseEvent(
            kind, pos, widget.mapToGlobal(pos.toPoint()),
            button, buttons, QtCore.Qt.NoModifier)
        if kind == QtCore.QEvent.MouseButtonPress:
            widget.mousePressEvent(event)
        elif kind == QtCore.QEvent.MouseMove:
            widget.mouseMoveEvent(event)
        else:
            widget.mouseReleaseEvent(event)

    def test_selection_dump_decodes_to_the_right_chunks(self):
        from core.mca.selection import Selection
        sel = Selection.from_chunks([(0, 0), (3, 2), (-1, -1), (40, 40)])
        widget = self.make_widget()
        widget.set_selection(sel.dump(), "测试")
        self.assertEqual(widget.point_count(), 4)
        self.assertFalse(widget.has_image())       # 没有维度就没有底图
        widget.clear()
        self.assertEqual(widget.point_count(), 0)
        self.assertFalse(widget.has_dimension())

    def test_clear_selection_keeps_map(self):
        from core.mca.selection import Selection
        widget = self.make_widget()
        widget.set_dimension(r"C:\tmp\world\region")
        widget.set_selection_obj(Selection.from_chunks([(0, 0)]))
        widget.clear_selection()
        self.assertEqual(widget.point_count(), 0)
        self.assertTrue(widget.has_dimension())
        self.assertTrue(widget.has_image())

    def test_missing_tile_requests_one_render_per_region(self):
        from core.mca import maprender
        widget = self.make_widget()
        widget.set_dimension(str(self.tmp / "dim-without-cache") if hasattr(self, "tmp")
                             else r"C:\tmp\no-cache-dim")
        requests = []
        widget.regionNeeded.connect(lambda rx, rz: requests.append((rx, rz)))
        widget.update()
        pump(30)
        requests.clear()                               # 视野内区域的首次请求先排掉
        self.assertIsNone(widget._region_image(3, 4))
        pump(20)
        self.assertEqual(requests, [(3, 4)])
        self.assertIsNone(widget._region_image(3, 4))   # 已请求过，不重复排队
        pump(20)
        self.assertEqual(requests, [(3, 4)])

    def test_zoomed_slice_checks_only_pixels_inside_view(self):
        widget = self.make_widget()
        widget.set_dimension("slice")
        widget.set_scale(0.1)
        image = QtGui.QImage(512, 512, QtGui.QImage.Format_ARGB32)
        image.fill(QtCore.Qt.transparent)
        image.setPixelColor(9, 9, QtGui.QColor("green"))
        pixmap = QtGui.QPixmap.fromImage(image)
        widget.go_to(250, 250)
        self.assertFalse(widget._visible_pixels((0, 0), pixmap))
        widget.go_to(9, 9)
        self.assertTrue(widget._visible_pixels((0, 0), pixmap))

    def test_set_render_mode_clears_tile_cache(self):
        from core.mca import maprender
        widget = self.make_widget()
        self.assertEqual(widget._render_key, maprender.render_key())
        widget.set_dimension(r"C:\tmp\cache-dim")
        widget._tiles[("x",)] = "stale"
        widget._requested.add((0, 0, "old"))
        self.assertTrue(widget.set_render_mode(64, True, False))
        self.assertFalse(widget._tiles)
        self.assertFalse(widget._requested)
        self.assertEqual(widget._render_key, maprender.render_key(64, True, False))
        self.assertFalse(widget.set_render_mode(64, True, False))   # 没变
        self.assertEqual(widget.visible_regions()[0][0], -1)         # 初始视角在 (0,0)

    def test_marked_image_uses_selection_color(self):
        from core.mca.selection import Selection
        widget = self.make_widget()
        widget.set_dimension(r"C:\tmp\world\region")
        sel = Selection.from_chunks([(0, 0)])
        widget.set_selection_obj(sel)
        bits = sel.regions[(0, 0)].bits
        image = widget._marked_image(0, 0, bits).toImage()
        self.assertEqual(image.pixelColor(0, 0).alpha(), page.SELECT_COLOR.alpha())
        self.assertEqual(image.pixelColor(1, 1).alpha(), 0)

    def test_cached_region_tile_is_drawn(self):
        import tempfile
        from unittest import mock
        from core.mca import maprender
        from core.mca.selection import Selection
        import numpy as np

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            dim = root / "world" / "region"
            dim.mkdir(parents=True)
            region = dim / "r.0.0.mca"
            region.write_bytes(b"")
            bufs = maprender.new_buffers()
            bufs.color[:16, :16] = np.uint32(0xFF7D7D7D)
            bufs.terrain_h[:16, :16] = 64
            bufs.water_h[:16, :16] = 64
            maprender.compose_region(bufs)
            maprender.write_region_cache(
                root / "cache", root / "world", 0, 0, region, bufs)
            widget = self.make_widget()
            widget.set_dimension(str(root / "world"))
            widget.set_selection_obj(Selection())
            with mock.patch.object(maprender, "cache_dir", lambda: root / "cache"):
                pixmap = widget._region_image(0, 0)
            self.assertIsNotNone(pixmap)
            self.assertEqual(pixmap.width(), 512)
            self.assertEqual(pixmap.toImage().pixelColor(8, 8).name(), "#7d7d7d")

    def test_left_press_selects_immediately_and_drag_keeps_selecting(self):
        from core.mca.selection import Selection
        widget = self.make_widget()
        widget.set_dimension(r"C:\tmp\world\region")
        widget.set_selection_obj(Selection())
        widget.set_editable(True)
        seen = []
        widget.chunksSelected.connect(lambda *args: seen.append(args))
        start = QtCore.QPointF(210, 210)
        end = QtCore.QPointF(260, 210)

        self.mouse(widget, QtCore.QEvent.MouseButtonPress, start,
                   QtCore.Qt.LeftButton, QtCore.Qt.LeftButton)
        self.assertEqual(len(seen), 1)              # 按下就写，不等松手
        self.mouse(widget, QtCore.QEvent.MouseMove, end,
                   QtCore.Qt.NoButton, QtCore.Qt.LeftButton)
        self.assertEqual(len(seen), 2)              # 拖动持续写
        self.mouse(widget, QtCore.QEvent.MouseButtonRelease, end,
                   QtCore.Qt.LeftButton, QtCore.Qt.NoButton)
        self.assertEqual(len(seen), 2)              # 松手不提交、不撤销
        self.assertTrue(seen[0][4])
        self.assertNotEqual(seen[0], seen[1])       # 拖动把选区向右扩了
        self.assertEqual(seen[0][:4], (0, 0, 0, 0))
        self.assertEqual(seen[1][:4], (0, 0, 3, 0))

    def test_right_press_deselects_immediately(self):
        from core.mca.selection import Selection
        widget = self.make_widget()
        widget.set_dimension(r"C:\tmp\world\region")
        widget.set_selection_obj(Selection.from_chunks([(0, 0)]))
        seen = []
        widget.chunksSelected.connect(lambda *args: seen.append(args))
        self.mouse(widget, QtCore.QEvent.MouseButtonPress, QtCore.QPointF(210, 210),
                   QtCore.Qt.RightButton, QtCore.Qt.RightButton)
        self.assertEqual(len(seen), 1)
        self.assertFalse(seen[0][4])

    def test_zoomed_out_map_marks_whole_regions(self):
        from core.mca.selection import Selection
        widget = self.make_widget()
        widget.set_dimension(r"C:\tmp\world\region")
        widget.set_selection_obj(Selection())
        widget.set_scale(2.0)                       # > 1.5：整区域粒度
        chunks, regions = [], []
        widget.chunksSelected.connect(lambda *args: chunks.append(args))
        widget.regionsMarked.connect(lambda *args: regions.append(args))
        self.mouse(widget, QtCore.QEvent.MouseButtonPress, QtCore.QPointF(210, 210),
                   QtCore.Qt.LeftButton, QtCore.Qt.LeftButton)
        self.assertEqual(len(chunks), 0)
        self.assertEqual(len(regions), 1)

    def test_zoom_level_only_uses_powers_of_two(self):
        widget = self.make_widget()
        for scale, expected in ((0.05, 1), (0.5, 1), (0.999, 1), (1.0, 1),
                                (1.999, 1), (2.0, 2), (3.9, 2), (4.0, 4),
                                (15.9, 8), (16.0, 16), (63.9999, 32)):
            widget.set_scale(scale)
            self.assertEqual(widget.zoom_level(), expected, scale)
        widget.set_scale(16.0)
        self.assertEqual(widget._tile_zoom(), 16)      # header-only

    def test_overview_negative_pages_sparse_blocks_and_selection(self):
        from core.mca import maprender
        widget = self.make_widget(512)
        widget.set_dimension("overview")
        widget.set_show_region_grid(False)
        widget.invalidate_tiles({(-1, -1): bytes(127) + b"\x01", (0, 0): b"\x80" + bytes(127)})
        for scale in (16, 32):
            widget.set_scale(scale)
            widget.go_to(0, 0)
            img = widget.grab().toImage()
            self.assertEqual(grab_color(img, 255, 255).rgb(), maprender.HEADER_COLOR)
            self.assertEqual(grab_color(img, 256, 256).rgb(), maprender.HEADER_COLOR)
            self.assertEqual(grab_color(img, 257, 257), page.BACKGROUND_COLOR)
            self.assertEqual(grab_color(img, 254, 258), page.EMPTY_COLOR)
        widget.set_scale(16)
        widget.go_to(0, 0)
        sel = Selection.from_chunks([(0, 0)])
        widget.set_selection_obj(sel)
        normal = widget.grab().toImage()
        widget.set_selection_obj(sel.inverted_selection())
        inverse = widget.grab().toImage()
        self.assertGreater(grab_color(normal, 256, 256).red(), grab_color(inverse, 256, 256).red())
        self.assertLess(grab_color(normal, 255, 255).red(), grab_color(inverse, 255, 255).red())

    def test_large_selection_uses_cached_pages_and_invalidates_on_edit(self):
        widget = self.make_widget(512)
        widget.set_dimension("overview")
        widget.set_show_region_grid(False)
        coords = [(x, z) for x in range(-8, 8) for z in range(-8, 8)]
        widget.invalidate_tiles({c: bytes(128) for c in coords})
        widget.set_scale(16)
        widget.go_to(0, 0)
        selection = Selection.from_chunks([(x * 32, z * 32) for x, z in coords])
        widget.set_selection_obj(selection)
        with mock.patch.object(widget, "_marked_image", wraps=widget._marked_image) as mark:
            first = widget.grab().toImage()
            cached = widget._selection_pages[0, 0]
            widget.grab()
            self.assertIs(cached, widget._selection_pages[0, 0])
            mark.assert_not_called()
        self.assertGreater(grab_color(first, 256, 256).red(), grab_color(first, 257, 256).red())
        widget.set_selection_obj(selection.inverted_selection())
        self.assertFalse(widget._selection_pages)
        inverse = widget.grab().toImage()
        self.assertLess(grab_color(inverse, 256, 256).red(), grab_color(inverse, 257, 256).red())

    def test_dense_overview_keeps_full_view_in_cache(self):
        widget = self.make_widget()
        widget.resize(1920, 1080)
        widget.set_dimension("dense")
        widget.set_scale(page.MAX_SCALE)
        widget.go_to(0, 0)
        widget.invalidate_tiles(dict.fromkeys(widget.visible_regions(), b"\xff" * 128))
        widget.grab()
        before = dict(widget._pages)
        self.assertGreater(len(before), 512)
        widget.grab()
        self.assertEqual(len(before), len(widget._pages))
        self.assertTrue(all(widget._pages[k] is v for k, v in before.items()))
        self.assertLessEqual(sum(p.sizeInBytes() for p in before.values()), 64 << 20)

    def test_wheel_zoom_keeps_the_block_under_the_cursor(self):
        from core.mca.selection import Selection
        widget = self.make_widget()
        widget.set_dimension(r"C:\tmp\world\region")
        widget.set_selection_obj(Selection.from_chunks([(0, 0), (20, 20)]))
        pos = QtCore.QPointF(210, 210)
        before = widget.block_at(pos)
        event = QtGui.QWheelEvent(
            pos, widget.mapToGlobal(pos.toPoint()),
            QtCore.QPoint(0, 0), QtCore.QPoint(0, 120),
            QtCore.Qt.NoButton, QtCore.Qt.NoModifier, QtCore.Qt.NoScrollPhase, False)
        widget.wheelEvent(event)
        self.assertAlmostEqual(widget.scale(), 1.0 / 1.07, places=6)
        after = widget.block_at(pos)
        self.assertLessEqual(abs(after[0] - before[0]), 1)
        self.assertLessEqual(abs(after[1] - before[1]), 1)

    def test_middle_drag_pans_by_screen_delta_times_scale(self):
        widget = self.make_widget()
        widget.set_dimension(r"C:\tmp\world\region")
        widget.reset_view()
        before = widget.offset()
        start = QtCore.QPointF(200, 200)
        end = QtCore.QPointF(230, 220)
        self.mouse(widget, QtCore.QEvent.MouseButtonPress, start,
                   QtCore.Qt.MiddleButton, QtCore.Qt.MiddleButton)
        self.mouse(widget, QtCore.QEvent.MouseMove, end,
                   QtCore.Qt.NoButton, QtCore.Qt.MiddleButton)
        after = widget.offset()
        self.assertAlmostEqual(after.x(), before.x() - 30 * widget.scale())
        self.assertAlmostEqual(after.y(), before.y() - 20 * widget.scale())


class SingletonTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="mca-single-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.host = QtWidgets.QWidget()
        self.host.show()
        pump(20)

    def tearDown(self):
        win = getattr(self.host, "_chunk_win", None)
        if win is not None:
            win.wait_all_workers(5000)
            win.hide()
            win.deleteLater()
            self.host._chunk_win = None
        self.host.hide()
        self.host.deleteLater()
        pump(30)

    def test_same_instance_is_reused(self):
        first = page.open_chunk_window(self.host, DARK_THEME)
        second = page.open_chunk_window(self.host, LIGHT_THEME)
        self.assertIs(first, second)
        self.assertIs(self.host._chunk_win, first)
        self.assertIn("区块管理", first.windowTitle())

    def test_world_dir_is_applied(self):
        world = make_world(self.tmp / "world")
        win = page.open_chunk_window(self.host, DARK_THEME, str(world))
        self.assertEqual(win.dim_combo.count(), 1)
        self.assertEqual(Path(win.current_dim_dir()), world.resolve())


class MainWindowEntryTests(unittest.TestCase):
    """顶栏入口：主窗口里那颗「⛏ 区块管理」按钮真的能开窗，并且复用单例。"""

    @classmethod
    def setUpClass(cls):
        from ui.qt_main.window import QtMainWindow
        cls.W = QtMainWindow

    def test_topbar_button_opens_chunk_window(self):
        from utils import config as _cfg
        _cfg.save_raw_config({"language": "zh", "theme": "dark", "net_float_on": False})
        w = self.W()
        w.resize(1180, 900)
        w.show()
        pump(60)
        win = None
        try:
            self.assertTrue(hasattr(w, "chunk_btn"))
            self.assertIn("区块管理", w.chunk_btn.text())
            w.chunk_btn.click()
            pump(60)
            win = getattr(w, "_chunk_win", None)
            self.assertIsNotNone(win, "点击顶栏按钮后没有打开区块管理窗口")
            self.assertIn("区块管理", win.windowTitle())
            w.chunk_btn.click()                       # 第二下必须复用同一实例
            pump(30)
            self.assertIs(w._chunk_win, win)
        finally:
            win = getattr(w, "_chunk_win", None)
            if win is not None:
                win.wait_all_workers(5000)
                win.hide()
                win.deleteLater()
                w._chunk_win = None
            w.hide()
            w._close_session_log()
            w.deleteLater()
            pump(30)


if __name__ == "__main__":
    unittest.main()
