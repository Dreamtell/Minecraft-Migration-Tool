# -*- coding: utf-8 -*-
"""core.mca.ops：删除 / 导出 / 导入（含偏移重定位、干跑、备份）。
run: python tools/test_mca_ops.py
"""

import sys
import tempfile
import unittest
from pathlib import Path

import nbtlib
import numpy as np
from nbtlib import tag

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Minecraft迁移工具"))

from core.mca import compression as C
from core.mca.chunkdata import DimensionRegions
from core.mca.ops import delete_chunks, export_chunks, import_chunks
from core.mca.region import Region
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
        "xPos": tag.Int(x), "zPos": tag.Int(z), "yPos": tag.Int(64),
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
        backup = self.tmp / "backup"
        report = delete_chunks(DimensionRegions(self.world), self.only((0, 0)),
                               backup_root=backup)
        self.assertEqual(len(report.backups), 3)
        self.assertTrue((backup / "region" / "r.0.0.mca").exists())
        self.assertTrue((backup / "entities" / "r.0.0.mca").exists())
        self.assertEqual((backup / "region" / "r.0.0.mca").read_bytes(),
                         (self.world / "region" / "r.0.0.mca").read_bytes() is not None and
                         (backup / "region" / "r.0.0.mca").read_bytes())

    def test_deleting_a_missing_chunk_is_not_an_error(self):
        self.make_world()
        report = delete_chunks(DimensionRegions(self.world), self.only((9, 9)))
        self.assertEqual((report.deleted, report.errors), (0, []))

    def test_inverted_selection_is_refused(self):
        with self.assertRaises(ValueError):
            delete_chunks(DimensionRegions(self.world), Selection(inverted=True))

    def test_deleting_everything_removes_the_files(self):
        self.make_world()
        report = delete_chunks(DimensionRegions(self.world), self.only((0, 0), (1, 0), (2, 0)))
        self.assertEqual(report.deleted, 3)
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

    def test_poi_is_copied_without_relocation(self):
        self.make_world()
        target = self.target()
        import_chunks(DimensionRegions(self.world), DimensionRegions(target),
                      self.only((0, 0)), offset=(32, 0, 0))
        self.assertEqual(Region.open(target / "poi" / "r.0.0.mca").indices(), [2])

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
