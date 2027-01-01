"""临时维度验证区块写入的路径、来源和外置文件保护。"""

import os
import unittest
from pathlib import Path
from unittest import mock

from test_mca_ops import (C, DimensionRegions, OpsBase, Region, Slot, delete_chunks,
                          entities_chunk, export_chunks, import_chunks, modern_chunk,
                          tag, write_region)
from core.mca.nbtio import serialize_nbt


class WriteSafetyTests(OpsBase):
    def setUp(self):
        super().setUp()
        self.target = self.tmp / "target"
        self.backup = self.tmp / "backup"
        self.sel = self.only((0, 0))
        self.source_file = self.world / "region" / "r.0.0.mca"
        self.dest_file = self.target / "region" / "r.0.0.mca"

    def transfer(self, **options):
        return import_chunks(DimensionRegions(self.world), DimensionRegions(self.target),
                             self.sel, **options)

    def assert_refused(self, **options):
        before = self.snapshot(self.target)
        for dry in (True, False):
            report = self.transfer(dry_run=dry, backup_root=self.backup, **options)
            self.assertTrue(report.errors)
            self.assertEqual(report.imported, 0)
            self.assertFalse(report.files or report.backups)
            self.assertEqual(self.snapshot(self.target), before)

    def test_junction_cannot_redirect_import_delete_or_export(self):
        self.make_world()
        before = self.snapshot(self.world)
        self.target.mkdir()
        alias = self.target / "region"
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(self.world / "region"), str(alias))
            self.addCleanup(alias.rmdir)
        else:
            alias.symlink_to(self.world / "region", target_is_directory=True)
            self.addCleanup(alias.unlink)
        self.assert_refused(offset=(16, 0, 0), overwrite=True)
        for dry in (True, False):
            report = delete_chunks(DimensionRegions(self.target), self.sel, dry_run=dry)
            self.assertTrue(report.errors)
            self.assertFalse(report.files)
            report = export_chunks(DimensionRegions(self.target), self.sel, self.tmp / "out",
                                   dry_run=dry)
            self.assertTrue(report.errors)
            self.assertFalse(report.files)
        self.assertEqual(self.snapshot(self.world), before)
        self.assertFalse((self.tmp / "out").exists())

    def test_zero_offset_checks_bad_compression_in_each_component(self):
        write_region(self.dest_file, {0: (modern_chunk(0, 0), C.GZIP, 49)})
        for kind in ("region", "entities", "poi"):
            with self.subTest(kind=kind):
                self.make_world()
                bad = Region.open(self.world / kind / "r.0.0.mca")
                bad.set_slot(0, Slot(C.ZLIB, b"broken stream"))
                bad.save()
                self.assert_refused(overwrite=True)
                report = export_chunks(DimensionRegions(self.world), self.sel, self.tmp / "out")
                self.assertTrue(report.errors)
                self.assertFalse(report.exported or report.files)

    def test_truncated_nbt_cannot_replace_valid_data(self):
        write_region(self.dest_file, {0: (modern_chunk(0, 0), C.GZIP, 49)})
        source = Region.open(self.source_file)
        # 缺少结束标记时 nbtlib 默认会把 EOF 解释成 TAG_End。
        source.set_slot(0, Slot(C.UNCOMPRESSED, serialize_nbt(modern_chunk(0, 0))[:-1]))
        source.save()
        self.assert_refused(overwrite=True)

    def test_invalid_external_does_not_replace_target(self):
        write_region(self.dest_file, {0: (modern_chunk(0, 0), C.GZIP, 49)})
        write_region(self.source_file, {0: (self.large_chunk(), C.UNCOMPRESSED, 1)})
        path = self.source_file.with_name("c.0.0.mcc")
        data = path.read_bytes()
        for payload in (b"", data[:-60], b"invalid"):
            with self.subTest(size=len(payload)):
                path.write_bytes(payload)
                self.assert_refused(overwrite=True)

    def test_mismatching_terrain_or_entities_refuse_entire_chunk(self):
        for kind, data in (("region", modern_chunk(5, 0)), ("entities", entities_chunk(0, -1))):
            with self.subTest(kind=kind):
                self.make_world()
                write_region(self.world / kind / "r.0.0.mca", {0: (data, C.ZLIB, 1)})
                self.assert_refused(offset=(16, 0, -16))
                self.assert_refused()

    def test_orphan_external_survives_even_with_overwrite(self):
        write_region(self.source_file, {0: (self.large_chunk(), C.UNCOMPRESSED, 1)})
        write_region(self.dest_file, {1: (modern_chunk(1, 0), C.ZLIB, 1)})
        self.dest_file.with_name("c.0.0.mcc").write_bytes(b"unreferenced data")
        for overwrite in (True, False):
            self.assert_refused(overwrite=overwrite)
        self.assertFalse(self.backup.exists())

    def test_negative_offset_conflict_in_other_component(self):
        self.make_world()
        data = entities_chunk(0, 0)
        data["extra"] = self.large_chunk()["extra"]
        write_region(self.world / "entities" / "r.0.0.mca", {0: (data, C.UNCOMPRESSED, 1)})
        (self.target / "entities").mkdir(parents=True)
        (self.target / "entities" / "c.-1.0.mcc").write_bytes(b"orphan")
        self.assert_refused(offset=(-16, 0, 0))

    def external_pair(self):
        write_region(self.dest_file, {0: (self.large_chunk(), C.UNCOMPRESSED, 10)})
        source = self.large_chunk()
        source["label"] = tag.String("changed")
        write_region(self.source_file, {0: (source, C.UNCOMPRESSED, 20),
                                        1: (self.large_chunk(1), C.UNCOMPRESSED, 30)})
        self.sel = self.only((0, 0), (1, 0))

    def test_failed_header_or_second_external_restores_files(self):
        self.external_pair()
        before = self.snapshot(self.target)
        replace = os.replace

        def fail(src, dst):
            if Path(dst) == locked:
                raise PermissionError("locked")
            return replace(src, dst)

        for locked in (self.dest_file, self.dest_file.with_name("c.1.0.mcc")):
            with self.subTest(locked=locked), mock.patch("os.replace", side_effect=fail):
                report = self.transfer(overwrite=True)
                self.assertTrue(report.errors)
                self.assertFalse(report.imported or report.files)
                self.assertEqual(self.snapshot(self.target), before)

    def test_failed_rollback_records_changed_file_and_keeps_recovery_copy(self):
        self.external_pair()
        external = self.dest_file.with_name("c.0.0.mcc")
        before = external.read_bytes()
        replace = os.replace
        replaced = False

        def fail(src, dst):
            nonlocal replaced
            if Path(dst) == self.dest_file or (Path(dst) == external and replaced):
                raise PermissionError("locked")
            if Path(dst) == external:
                replaced = True
            return replace(src, dst)

        with mock.patch("os.replace", side_effect=fail):
            report = self.transfer(overwrite=True, backup_root=self.backup)
        self.assertEqual(report.files, [external])
        self.assertEqual(report.imported, 0)
        self.assertTrue(report.errors)
        self.assertNotEqual(before, external.read_bytes())
        self.assertEqual((self.backup / "region" / external.name).read_bytes(), before)
        recovery = [p for p in external.parent.iterdir() if p.read_bytes() == before]
        self.assertEqual(len(recovery), 1)
        self.assertIn(str(recovery[0]), report.errors[0][2])
        self.assertFalse(external.with_name("c.1.0.mcc").exists())

    def test_successful_replacement_cleans_recovery_files(self):
        self.external_pair()
        before = self.snapshot(self.target)
        report = self.transfer(overwrite=True, backup_root=self.backup)
        self.assertEqual((report.imported, report.errors), (2, []))
        self.assertEqual(self.snapshot(self.backup), before)
        self.assertEqual(self.snapshot(self.target), self.snapshot(self.world))

    def test_reimport_after_deleting_last_external_reuses_cache(self):
        self.external_pair()
        target = DimensionRegions(self.target)
        self.assertEqual(delete_chunks(target, self.sel).deleted, 1)
        report = import_chunks(DimensionRegions(self.world), target, self.sel)
        self.assertEqual((report.imported, report.errors), (2, []))
        self.assertEqual(self.snapshot(self.target), self.snapshot(self.world))

    def test_deleting_neighbor_keeps_unchanged_external_in_place(self):
        self.external_pair()
        path = self.source_file.with_name("c.0.0.mcc")
        with mock.patch("core.mca.region._atomic_write") as publish_external:
            report = delete_chunks(DimensionRegions(self.world), self.only((1, 0)))
        self.assertEqual((report.deleted, report.errors), (1, []))
        publish_external.assert_not_called()
        self.assertTrue(path.exists())
        self.assertFalse(path.with_name("c.1.0.mcc").exists())

    def test_saving_copy_does_not_change_source_ownership(self):
        source = Region.open(self.source_file)
        source.set_chunk(0, self.large_chunk(), compression=C.UNCOMPRESSED)
        self.dest_file.parent.mkdir(parents=True)
        source.save(self.dest_file)
        source.save()
        self.assertEqual(self.snapshot(self.target), self.snapshot(self.world))

    def test_kept_empty_region_also_keeps_original_external_reference(self):
        self.external_pair()
        before = self.snapshot(self.target)
        region = Region.open(self.dest_file)
        region.delete_chunk(0)
        region.save(delete_if_empty=False)
        self.assertEqual(self.snapshot(self.target), before)


if __name__ == "__main__":
    unittest.main()
