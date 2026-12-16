# -*- coding: utf-8 -*-
"""core.mca.ops：删除 / 导出 / 导入（含偏移重定位、干跑、备份）。
run: python tools/test_mca_ops.py
"""

import hashlib
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import nbtlib
import numpy as np
from nbtlib import tag

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Minecraft迁移工具"))

from core.mca import compression as C
from core.mca.chunkdata import DimensionRegions
from core.mca.ops import delete_chunks, export_chunks, import_chunks
from core.mca.region import MAX_INLINE_PAYLOAD, Region, Slot
from core.mca.selection import Selection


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


def entities_chunk(x, z, ids=("minecraft:zombie",), pos=(8.5, 64.0, 8.5)):
    entities = tag.List[tag.Compound]([
        tag.Compound({"id": tag.String(i),
                      "Pos": tag.List[tag.Double]([tag.Double(pos[0]), tag.Double(pos[1]),
                                                   tag.Double(pos[2])])})
        for i in ids])
    return nbtlib.File({
        "DataVersion": tag.Int(3465),
        "Position": tag.IntArray(np.array([x, z], dtype=np.int32)),
        "Entities": entities,
    }, root_name="")


def poi_chunk():
    return nbtlib.File({
        "DataVersion": tag.Int(3465),
        "Sections": tag.Compound({"4": tag.Compound({
            "Records": tag.List[tag.Compound]([
                tag.Compound({"pos": tag.IntArray([3, 70, 5])}),
            ]),
        })}),
    }, root_name="")


def write_region(path, chunks):
    """chunks: {区块序号: (nbt, 压缩类型, 时间戳)}"""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    region = Region.open(path)
    for index, (nbt, compression, timestamp) in chunks.items():
        region.set_chunk(index, nbt, compression=compression, timestamp=timestamp)
    region.save()
    return region


class OpsBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="mca-ops-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.world = self.tmp / "world"
        for kind in ("region", "entities", "poi"):
            (self.world / kind).mkdir(parents=True)

    def kind(self, name):
        return DimensionRegions(self.world / name) if (self.world / name).exists() \
            else None

    def make_world(self):
        write_region(self.world / "region" / "r.0.0.mca", {
            0: (modern_chunk(0, 0, ("minecraft:oak_log",)), C.ZLIB, 100),
            1: (modern_chunk(1, 0), C.GZIP, 200),
            2: (modern_chunk(2, 0, ("minecraft:stone",)), C.UNCOMPRESSED, 300),
        })
        write_region(self.world / "entities" / "r.0.0.mca", {
            0: (entities_chunk(0, 0), C.ZLIB, 100),
            1: (entities_chunk(1, 0), C.ZLIB, 200),
        })
        write_region(self.world / "poi" / "r.0.0.mca", {
            0: (poi_chunk(), C.ZLIB, 100),
        })

    def only(self, *chunks):
        return Selection.from_chunks(chunks)

    def snapshot(self, root):
        return {p.relative_to(root): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in root.rglob("*") if p.is_file()}

    def large_chunk(self, x=0):
        nbt = modern_chunk(x, 0)
        nbt["extra"] = tag.ByteArray(np.zeros(MAX_INLINE_PAYLOAD, dtype=np.int8))
        return nbt


class DeleteTests(OpsBase):
    def test_delete_removes_from_all_three_files(self):
        self.make_world()
        regions = DimensionRegions(self.world)
        report = delete_chunks(regions, self.only((0, 0), (1, 0)))
        self.assertEqual(report.deleted, 2)
        self.assertEqual(report.errors, [])

        region = Region.open(self.world / "region" / "r.0.0.mca")
        self.assertEqual(region.indices(), [2])
        self.assertEqual(Region.open(self.world / "entities" / "r.0.0.mca").indices(), [])
        self.assertEqual(Region.open(self.world / "poi" / "r.0.0.mca").indices(), [])

    def test_untouched_chunks_keep_their_bytes(self):
        self.make_world()
        before = Region.open(self.world / "region" / "r.0.0.mca").get_slot(2)
        delete_chunks(DimensionRegions(self.world), self.only((0, 0)))
        after = Region.open(self.world / "region" / "r.0.0.mca").get_slot(2)
        self.assertEqual((before.compression, before.data, before.timestamp),
                         (after.compression, after.data, after.timestamp))

    def test_dry_run_touches_nothing(self):
        self.make_world()
        path = self.world / "region" / "r.0.0.mca"
        before = path.read_bytes()
        report = delete_chunks(DimensionRegions(self.world), self.only((0, 0)), dry_run=True)
        self.assertTrue(report.dry_run)
        self.assertEqual(report.deleted, 1)
        self.assertEqual(path.read_bytes(), before)
        self.assertIn(path, report.files)

    def test_backup_copies_whole_files(self):
        self.make_world()
        before = self.snapshot(self.world)
        backup = self.tmp / "backup"
        report = delete_chunks(DimensionRegions(self.world), self.only((0, 0)),
                               backup_root=backup)
        self.assertEqual(len(report.backups), 3)
        self.assertTrue((backup / "region" / "r.0.0.mca").exists())
        self.assertTrue((backup / "entities" / "r.0.0.mca").exists())
        self.assertEqual(self.snapshot(backup), before)

    def test_backup_is_restorable_with_selected_and_unselected_external_chunks(self):
        path = self.world / "region" / "r.0.0.mca"
        write_region(path, {i: (self.large_chunk(i), C.UNCOMPRESSED, 20) for i in (0, 1)})
        backup = self.tmp / "backup"
        before = self.snapshot(self.world)
        report = delete_chunks(DimensionRegions(self.world), self.only((0, 0)), backup_root=backup)
        self.assertEqual(report.deleted, 1)
        self.assertEqual(self.snapshot(backup), before)
        self.assertFalse(path.with_name("c.0.0.mcc").exists())
        restored = Region.open(backup / "region" / path.name)
        self.assertFalse(restored.corrupt)
        self.assertEqual([int(restored.get_chunk(i)["xPos"]) for i in (0, 1)], [0, 1])

    def test_delete_preview_does_not_change_cached_region(self):
        self.make_world()
        regions = DimensionRegions(self.world)
        cached = regions.region("region", 0, 0)
        delete_chunks(regions, self.only((0, 0)), dry_run=True)
        self.assertEqual(cached.indices(), [0, 1, 2])
        delete_chunks(regions, self.only((1, 0)))
        self.assertEqual(Region.open(cached.path).indices(), [0, 2])

    def test_missing_external_in_other_slot_protects_whole_region(self):
        self.make_world()
        path = self.world / "poi" / "r.0.0.mca"
        write_region(path, {1: (self.large_chunk(1), C.UNCOMPRESSED, 45)})
        path.with_name("c.1.0.mcc").unlink()
        before = self.snapshot(self.world)
        for dry in (True, False):
            report = delete_chunks(DimensionRegions(self.world), self.only((0, 0)), dry_run=dry)
            self.assertTrue(report.errors)
            self.assertEqual(report.deleted, 0)
            self.assertEqual(self.snapshot(self.world), before)

    def test_deleting_a_missing_chunk_is_not_an_error(self):
        self.make_world()
        report = delete_chunks(DimensionRegions(self.world), self.only((9, 9)))
        self.assertEqual((report.deleted, report.errors), (0, []))

    def test_backup_failure_in_later_region_prevents_all_deletes(self):
        self.make_world()
        write_region(self.world / "region" / "r.1.0.mca", {
            0: (self.large_chunk(32), C.UNCOMPRESSED, 5)})
        before = self.snapshot(self.world)
        original = shutil.copy2

        def copy(source, dest):
            if source.suffix == ".mcc":
                raise PermissionError("locked")
            return original(source, dest)

        regions = DimensionRegions(self.world, cache_size=3)
        with mock.patch("core.mca.backup.shutil.copy2", side_effect=copy):
            with self.assertRaises(PermissionError):
                delete_chunks(regions, self.only((0, 0), (32, 0)), backup_root=self.tmp / "bk")
        self.assertEqual(self.snapshot(self.world), before)
        self.assertTrue(regions.region("region", 0, 0).has_chunk(0))

    def test_orphan_entities_and_poi_count_as_one_deleted_position(self):
        self.make_world()
        (self.world / "region" / "r.0.0.mca").unlink()
        for dry in (True, False):
            report = delete_chunks(DimensionRegions(self.world), self.only((0, 0)), dry_run=dry)
            self.assertEqual(report.deleted, 1)
        for kind in ("entities", "poi"):
            self.assertFalse(Region.open(self.world / kind / "r.0.0.mca").has_chunk(0))

    def test_inverted_selection_is_refused(self):
        with self.assertRaises(ValueError):
            delete_chunks(DimensionRegions(self.world), Selection(inverted=True))

    def test_deleting_everything_removes_the_files(self):
        self.make_world()
        report = delete_chunks(DimensionRegions(self.world), self.only((0, 0), (1, 0), (2, 0)))
        self.assertEqual(report.deleted, 3)
        self.assertEqual(len(report.files), 3)
        self.assertTrue(all(not path.exists() for path in report.files))
        self.assertFalse((self.world / "region" / "r.0.0.mca").exists())


class ExportTests(OpsBase):
    def test_export_writes_only_selected_chunks(self):
        self.make_world()
        out = self.tmp / "export"
        report = export_chunks(DimensionRegions(self.world), self.only((0, 0), (2, 0)), out)
        self.assertEqual(report.exported, 2)
        self.assertEqual(report.errors, [])

        region = Region.open(out / "region" / "r.0.0.mca")
        self.assertEqual(region.indices(), [0, 2])
        self.assertEqual(region.get_slot(0).compression, C.ZLIB)
        self.assertEqual(region.get_slot(2).compression, C.UNCOMPRESSED)
        self.assertEqual(region.get_slot(0).timestamp, 100)
        self.assertEqual(Region.open(out / "entities" / "r.0.0.mca").indices(), [0])
        self.assertEqual(Region.open(out / "poi" / "r.0.0.mca").indices(), [0])

    def test_exported_bytes_are_identical(self):
        self.make_world()
        out = self.tmp / "export"
        export_chunks(DimensionRegions(self.world), self.only((0, 0)), out)
        source = Region.open(self.world / "region" / "r.0.0.mca").get_slot(0)
        exported = Region.open(out / "region" / "r.0.0.mca").get_slot(0)
        self.assertEqual(source.data, exported.data)

    def test_export_can_skip_entities_and_poi(self):
        self.make_world()
        out = self.tmp / "export"
        export_chunks(DimensionRegions(self.world), self.only((0, 0)), out,
                      copy_entities=False, copy_poi=False)
        self.assertTrue((out / "region" / "r.0.0.mca").exists())
        self.assertFalse((out / "entities").exists())
        self.assertFalse((out / "poi").exists())

    def test_export_dry_run_writes_nothing(self):
        self.make_world()
        out = self.tmp / "export"
        report = export_chunks(DimensionRegions(self.world), self.only((0, 0)), out,
                               dry_run=True)
        self.assertEqual(report.exported, 1)
        self.assertFalse(out.exists())

    def test_export_into_an_existing_world_merges(self):
        self.make_world()
        out = self.tmp / "export"
        export_chunks(DimensionRegions(self.world), self.only((0, 0)), out)
        export_chunks(DimensionRegions(self.world), self.only((2, 0)), out)
        self.assertEqual(Region.open(out / "region" / "r.0.0.mca").indices(), [0, 2])

    def test_export_does_not_drop_unselected_corrupt_target_slots(self):
        self.make_world()
        out = self.tmp / "export"
        path = out / "entities" / "r.0.0.mca"
        write_region(path, {1: (self.large_chunk(1), C.UNCOMPRESSED, 10)})
        path.with_name("c.1.0.mcc").unlink()
        before = self.snapshot(out)
        for dry in (True, False):
            report = export_chunks(DimensionRegions(self.world), self.only((0, 0)), out,
                                   dry_run=dry)
            self.assertEqual((report.exported, report.imported), (0, 0))
            self.assertTrue(report.errors)
            self.assertEqual(before, self.snapshot(out))


class ImportTests(OpsBase):
    def target(self):
        root = self.tmp / "target"
        for kind in ("region", "entities", "poi"):
            (root / kind).mkdir(parents=True)
        return root

    def test_import_without_offset_copies_bytes(self):
        self.make_world()
        target = self.target()
        report = import_chunks(DimensionRegions(self.world), DimensionRegions(target),
                               self.only((0, 0), (1, 0)))
        self.assertEqual(report.imported, 2)
        self.assertEqual(report.errors, [])

        source = Region.open(self.world / "region" / "r.0.0.mca")
        dest = Region.open(target / "region" / "r.0.0.mca")
        self.assertEqual(dest.indices(), [0, 1])
        for index in (0, 1):
            self.assertEqual(source.get_slot(index).data, dest.get_slot(index).data)
            self.assertEqual(source.get_slot(index).timestamp, dest.get_slot(index).timestamp)
        self.assertEqual(Region.open(target / "entities" / "r.0.0.mca").indices(), [0, 1])

    def test_import_skips_existing_chunks_without_overwrite(self):
        self.make_world()
        target = self.target()
        select = self.only((0, 0), (1, 0))
        import_chunks(DimensionRegions(self.world), DimensionRegions(target), select)
        write_region(target / "region" / "r.0.0.mca", {
            0: (modern_chunk(0, 0, ("minecraft:dirt",)), C.ZLIB, 999)})
        report = import_chunks(DimensionRegions(self.world), DimensionRegions(target), select)
        self.assertEqual((report.imported, report.skipped), (0, 2))
        chunk = Region.open(target / "region" / "r.0.0.mca").get_chunk(0)
        self.assertEqual(str(chunk["sections"][0]["block_states"]["palette"][0]["Name"]),
                         "minecraft:dirt")

    def test_import_with_overwrite_replaces(self):
        self.make_world()
        target = self.target()
        select = self.only((0, 0))
        import_chunks(DimensionRegions(self.world), DimensionRegions(target), select)
        write_region(target / "region" / "r.0.0.mca", {
            0: (modern_chunk(0, 0, ("minecraft:dirt",)), C.ZLIB, 999)})
        report = import_chunks(DimensionRegions(self.world), DimensionRegions(target), select,
                               overwrite=True)
        self.assertEqual(report.imported, 1)
        chunk = Region.open(target / "region" / "r.0.0.mca").get_chunk(0)
        self.assertEqual(str(chunk["sections"][0]["block_states"]["palette"][0]["Name"]),
                         "minecraft:oak_log")

    def test_any_target_component_blocks_entire_chunk_without_writes(self):
        self.make_world()
        for kind in ("region", "entities", "poi"):
            with self.subTest(kind=kind):
                root = self.tmp / kind
                path = root / kind / "r.0.0.mca"
                write_region(path, {0: (modern_chunk(0, 0), C.GZIP, 22)})
                before = self.snapshot(root)
                backup = self.tmp / "unused"
                for dry in (True, False):
                    report = import_chunks(DimensionRegions(self.world), DimensionRegions(root),
                                           self.only((0, 0)), dry_run=dry, backup_root=backup)
                    self.assertEqual((report.imported, report.skipped), (0, 1))
                    self.assertFalse(report.files or report.backups or report.errors)
                    self.assertEqual(self.snapshot(root), before)
                    self.assertFalse(backup.exists())

    def test_skipped_chunk_cannot_get_side_data_via_neighbor(self):
        self.make_world()
        target = self.target()
        write_region(target / "region" / "r.0.0.mca", {
            0: (modern_chunk(0, 0), C.GZIP, 222)})
        report = import_chunks(DimensionRegions(self.world), DimensionRegions(target),
                               self.only((0, 0), (1, 0)))
        self.assertEqual((report.imported, report.skipped), (1, 1))
        self.assertEqual(Region.open(target / "entities" / "r.0.0.mca").indices(), [1])
        self.assertFalse((target / "poi" / "r.0.0.mca").exists())

    def test_no_source_terrain_cannot_write_orphan_entities(self):
        self.make_world()
        (self.world / "region" / "r.0.0.mca").unlink()
        target = self.target()
        report = import_chunks(DimensionRegions(self.world), DimensionRegions(target),
                               self.only((0, 0)), overwrite=True)
        self.assertEqual(report.imported, 0)
        self.assertEqual(self.snapshot(target), {})

    def test_overwrite_keeps_absent_or_disabled_side_data(self):
        self.make_world()
        target = self.target()
        for kind, data in (("entities", entities_chunk(0, 0)), ("poi", poi_chunk())):
            write_region(target / kind / "r.0.0.mca", {0: (data, C.GZIP, 999)})
        original = self.snapshot(target)
        for enabled in (False, True):
            if enabled:
                for kind in ("entities", "poi"):
                    (self.world / kind / "r.0.0.mca").unlink()
            report = import_chunks(DimensionRegions(self.world), DimensionRegions(target),
                                   self.only((0, 0)), overwrite=True, copy_entities=enabled,
                                   copy_poi=enabled)
            self.assertEqual(report.imported, 1)
            self.assertEqual(report.files, [target / "region" / "r.0.0.mca"])
            self.assertTrue(original.items() <= self.snapshot(target).items())

    def test_y_offset_rejects_poi_outside_terrain_height_before_writing(self):
        self.make_world()
        data = poi_chunk()
        row = data["Sections"].pop("4")
        row["Records"][0]["pos"] = tag.IntArray([3, 315, 5])
        data["Sections"]["19"] = row
        write_region(self.world / "poi" / "r.0.0.mca", {0: (data, C.ZLIB, 1)})
        target = self.target()
        for dry in (True, False):
            report = import_chunks(DimensionRegions(self.world), DimensionRegions(target),
                                   self.only((0, 0)), dry_run=dry, offset=(0, 16, 0))
            self.assertEqual(report.imported, 0)
            self.assertIn("poi", report.errors[0][2])
            self.assertFalse(self.snapshot(target))

    def test_preview_and_execution_can_share_cache(self):
        self.make_world()
        src, dst = DimensionRegions(self.world), DimensionRegions(self.target())
        selection = self.only((0, 0))
        preview = import_chunks(src, dst, selection, dry_run=True)
        self.assertFalse(dst.region("entities", 0, 0).indices())
        report = import_chunks(src, dst, selection)
        self.assertEqual((preview.imported, report.imported, report.skipped), (1, 1, 0))

    def test_unreadable_poi_prevents_partial_relocation(self):
        self.make_world()
        bad = Region.open(self.world / "poi" / "r.0.0.mca")
        bad.set_slot(0, Slot(C.ZLIB, b"invalid-zlib"))
        bad.save()
        target = self.target()
        for dry in (True, False):
            report = import_chunks(DimensionRegions(self.world), DimensionRegions(target),
                                   self.only((0, 0), (1, 0)), offset=(16, 0, 0), dry_run=dry)
            self.assertEqual(report.imported, 1)
            self.assertEqual(len(report.errors), 1)
            self.assertIn("poi", report.errors[0][2])
        for kind in ("region", "entities"):
            self.assertEqual(Region.open(target / kind / "r.0.0.mca").indices(), [2])

    def test_overwrite_backs_up_original_external_data_first(self):
        self.make_world()
        target = self.target()
        path = target / "region" / "r.0.0.mca"
        write_region(path, {0: (self.large_chunk(), C.UNCOMPRESSED, 42)})
        backup = self.tmp / "backup"
        before = self.snapshot(target)
        report = import_chunks(DimensionRegions(self.world), DimensionRegions(target),
                               self.only((0, 0)), overwrite=True, backup_root=backup)
        self.assertEqual(report.imported, 1)
        self.assertEqual(self.snapshot(backup), before)
        self.assertEqual(len(report.backups), 2)
        self.assertFalse(path.with_name("c.0.0.mcc").exists())

    def test_staged_import_survives_cache_eviction_and_tempfile_rollover(self):
        target = self.target()
        for i in range(6):
            name = "r.%s.0.mca" % i
            write_region(self.world / "region" / name, {0: (modern_chunk(i*32, 0), C.ZLIB, i)})
            write_region(self.world / "entities" / name, {
                0: (entities_chunk(i*32, 0), C.GZIP, i)})
            write_region(target / "region" / name, {1: (modern_chunk(i*32+1, 0), C.ZLIB, 9)})
        backup = self.tmp / "backup"
        before = self.snapshot(target)
        with mock.patch("core.mca.ops._SPOOL_LIMIT", 1):
            report = import_chunks(DimensionRegions(self.world, 3), DimensionRegions(target, 3),
                                   self.only(*[(i * 32, 0) for i in range(6)]),
                                   offset=(16, 0, 0), overwrite=True, backup_root=backup)
        self.assertEqual((report.imported, report.errors), (6, []))
        self.assertEqual(before, self.snapshot(backup))
        for i in range(6):
            data = DimensionRegions(target).chunk_data(i * 32 + 1, 0)
            self.assertEqual(data.timestamp, i)
            self.assertEqual(data.region["xPos"], i * 32 + 1)
            self.assertEqual(list(data.entities["Position"]), [i * 32 + 1, 0])

    def test_staging_failure_does_not_write_to_target(self):
        self.make_world()
        target = self.target()
        backup = self.tmp / "backup"
        with mock.patch("core.mca.ops.tempfile.SpooledTemporaryFile") as spool:
            spool.return_value.__enter__.return_value.write.side_effect = OSError("disk full")
            with self.assertRaisesRegex(OSError, "disk full"):
                import_chunks(DimensionRegions(self.world), DimensionRegions(target),
                              self.only((0, 0)), backup_root=backup)
        self.assertFalse(self.snapshot(target))
        self.assertFalse(backup.exists())

    def test_import_with_block_offset_moves_and_relocates(self):
        self.make_world()
        target = self.target()
        report = import_chunks(DimensionRegions(self.world), DimensionRegions(target),
                               self.only((0, 0)), offset=(32, 0, 0))
        self.assertEqual(report.imported, 1)
        dest = Region.open(target / "region" / "r.0.0.mca")
        self.assertEqual(dest.indices(), [2])                  # 区块 (2, 0)
        chunk = dest.get_chunk(2)
        self.assertEqual((int(chunk["xPos"]), int(chunk["zPos"])), (2, 0))

    def test_save_error_stops_next_region_and_discards_unsaved_cache(self):
        self.make_world()
        write_region(self.world / "region" / "r.1.0.mca", {0: (modern_chunk(32, 0), C.ZLIB, 5)})
        target = DimensionRegions(self.target())
        with mock.patch.object(Region, "save", side_effect=PermissionError("locked")) as save:
            report = import_chunks(DimensionRegions(self.world), target, self.only((0, 0), (32, 0)))
        save.assert_called_once()
        self.assertEqual((report.imported, len(report.errors)), (0, 1))
        self.assertFalse(target.region("region", 0, 0).has_chunk(0))
        self.assertFalse(self.snapshot(target.root))

    def test_offset_moves_into_another_region(self):
        self.make_world()
        target = self.target()
        select = self.only((30, 0), (31, 0))
        # 源世界没有这两个区块，先造出来
        write_region(self.world / "region" / "r.0.0.mca", {
            30: (modern_chunk(30, 0), C.ZLIB, 1),
            31: (modern_chunk(31, 0), C.ZLIB, 2),
        })
        import_chunks(DimensionRegions(self.world), DimensionRegions(target), select,
                      offset=(32, 0, 0))
        # (30,0)、(31,0) 各加 32 方块 = 2 个区块，落到 (32,0)、(33,0)，即区域 (1,0) 的 0、1 号
        self.assertEqual(Region.open(target / "region" / "r.1.0.mca").indices(), [0, 1])
        self.assertEqual(int(Region.open(target / "region" / "r.1.0.mca").get_chunk(0)["xPos"]), 32)
        self.assertFalse((target / "region" / "r.0.0.mca").exists())

    def test_offset_moves_entities_position_and_pos(self):
        self.make_world()
        target = self.target()
        import_chunks(DimensionRegions(self.world), DimensionRegions(target),
                      self.only((0, 0)), offset=(32, 0, 0))
        chunk = Region.open(target / "entities" / "r.0.0.mca").get_chunk(2)
        self.assertEqual([int(v) for v in chunk["Position"]], [2, 0])
        pos = chunk["Entities"][0]["Pos"]
        self.assertEqual([float(v) for v in pos], [40.5, 64.0, 8.5])

    def test_negative_offset_rounds_down_like_java(self):
        self.make_world()
        target = self.target()
        import_chunks(DimensionRegions(self.world), DimensionRegions(target),
                      self.only((0, 0)), offset=(-1, 0, 0))
        # -1 >> 4 == -1：区块 (0,0) 落到 (-1, 0)
        region = Region.open(target / "region" / "r.-1.0.mca")
        self.assertEqual(region.get_chunk(31)["xPos"], -1)
        entity = Region.open(target / "entities" / "r.-1.0.mca").get_chunk(31)
        self.assertEqual(entity["Entities"][0]["Pos"][0], -7.5)

    def test_import_dry_run_writes_nothing(self):
        self.make_world()
        target = self.target()
        report = import_chunks(DimensionRegions(self.world), DimensionRegions(target),
                               self.only((0, 0)), dry_run=True)
        self.assertEqual(report.imported, 1)
        self.assertEqual(list((target / "region").iterdir()), [])

    def test_import_backup_copies_existing_target_files(self):
        self.make_world()
        target = self.target()
        import_chunks(DimensionRegions(self.world), DimensionRegions(target), self.only((0, 0)))
        backup = self.tmp / "backup"
        import_chunks(DimensionRegions(self.world), DimensionRegions(target),
                      self.only((1, 0)), backup_root=backup)
        self.assertTrue((backup / "region" / "r.0.0.mca").exists())

    def test_block_entity_and_poi_follow_terrain_across_negative_boundary(self):
        self.make_world()
        chunk = modern_chunk(0, 0)
        chunk["block_entities"] = tag.List[tag.Compound]([tag.Compound({
            "id": tag.String("minecraft:chest"), "x": tag.Int(3),
            "y": tag.Int(70), "z": tag.Int(5),
        })])
        write_region(self.world / "region" / "r.0.0.mca", {0: (chunk, C.GZIP, 23)})
        target = self.target()
        report = import_chunks(DimensionRegions(self.world), DimensionRegions(target),
                               self.only((0, 0)), offset=(-16, 16, 32))
        self.assertEqual(report.errors, [])

        def moved(kind):
            return Region.open(target / kind / "r.-1.0.mca").get_chunk_at(-1, 2)

        terrain = moved("region")
        self.assertEqual(int(terrain["sections"][0]["Y"]), 1)
        chest = terrain["block_entities"][0]
        self.assertEqual([int(chest[k]) for k in "xyz"], [-13, 86, 37])
        poi = moved("poi")["Sections"]["5"]["Records"][0]
        self.assertEqual(list(poi["pos"]), [-13, 86, 37])
        self.assertEqual(list(moved("entities")["Entities"][0]["Pos"]), [-7.5, 80.0, 40.5])

    def test_partial_vertical_section_is_refused(self):
        with self.assertRaises(ValueError):
            import_chunks(DimensionRegions(self.world), DimensionRegions(self.target()),
                          self.only((0, 0)), offset=(0, 1, 0))

    def test_bad_offset_shape(self):
        with self.assertRaises(ValueError):
            import_chunks(DimensionRegions(self.world), DimensionRegions(self.target()),
                          self.only((0, 0)), offset=(1, 2))

    def test_inverted_selection_is_refused(self):
        with self.assertRaises(ValueError):
            import_chunks(DimensionRegions(self.world), DimensionRegions(self.target()),
                          Selection(inverted=True))


if __name__ == "__main__":
    unittest.main()
