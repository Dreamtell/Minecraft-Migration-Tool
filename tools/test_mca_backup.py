"""独立验证区域备份的快照隔离、完整性和失败处理。"""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

from core.mca import McaError, Region, Slot, compression
from core.mca.backup import backup_regions
from core.mca.region import MAX_INLINE_PAYLOAD


class BackupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="mca-backup-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.backup = self.root / "backup"

    def region(self, kind="region", world="world", marker=b"A", external=False):
        path = self.root / world / kind / "r.-1.-1.mca"
        path.parent.mkdir(parents=True, exist_ok=True)
        original = Region.open(path)
        payload = marker * (MAX_INLINE_PAYLOAD + 1) if external else marker
        original.set_slot(1023, Slot(compression.UNCOMPRESSED, payload, 123))
        original.save()
        return Region.open(path)

    def test_disabled_empty_or_new_target_creates_nothing(self):
        self.assertEqual(backup_regions(None, None), [])
        self.assertEqual(backup_regions([], self.backup), [])
        missing = Region.open(self.root / "world" / "region" / "r.0.0.mca")
        self.assertEqual(backup_regions([missing], self.backup), [])
        self.assertFalse(self.backup.exists())

    def test_external_names_use_absolute_coords_and_stay_with_their_kind(self):
        regions = [self.region(kind, external=True) for kind in ("region", "entities", "poi")]
        orphan = regions[0].path.with_name("c.-2.-1.mcc")
        orphan.write_bytes(b"orphan")
        files = backup_regions(iter(regions + regions), self.backup)
        self.assertEqual(len(files), 6)
        for region in regions:
            path = self.backup / region.path.parent.name / region.path.name
            self.assertIn(path, files)
            self.assertIn(path.with_name("c.-1.-1.mcc"), files)
            self.assertFalse(path.with_name(orphan.name).exists())
            self.assertEqual(Region.open(path).get_slot(1023).data, region.get_slot(1023).data)

    def test_reuse_keeps_each_dimension_and_each_batch_independent(self):
        first = self.region(external=True)
        second = self.region(world="nether", marker=b"B", external=True)
        poi = self.region("poi", world="nether")
        initial = backup_regions([first], self.backup)
        later = backup_regions([second, poi], self.backup)
        again = backup_regions([second, poi], self.backup)
        self.assertEqual(initial[0].parent.parent, self.backup)
        self.assertEqual(len(later), 3)
        batch = later[0].parent.parent
        self.assertEqual(batch.parent, self.backup)
        self.assertEqual({path.parent.parent for path in later}, {batch})
        self.assertNotEqual(again[0].parent.parent, batch)
        self.assertEqual(Region.open(initial[0]).get_slot(1023).data, first.get_slot(1023).data)
        self.assertEqual(Region.open(later[0]).get_slot(1023).data, second.get_slot(1023).data)

    def test_never_merges_into_a_directory_with_an_orphan_sidecar(self):
        original = self.region(external=True)
        old = self.backup / "region" / "c.-1.-1.mcc"
        old.parent.mkdir(parents=True)
        old.write_bytes(b"prior")
        copied = backup_regions([original], self.backup)
        self.assertNotIn(old, copied)
        self.assertEqual(old.read_bytes(), b"prior")
        self.assertFalse(Region.open(copied[0]).corrupt)

    def test_mixed_dimensions_and_backup_in_world_are_rejected_before_copy(self):
        first = self.region()
        second = self.region(world="nether")
        with self.assertRaises(McaError):
            backup_regions([first, second], self.backup)
        self.assertFalse(self.backup.exists())
        inside = first.path.parent.parent / "backup"
        with self.assertRaises(McaError):
            backup_regions([first], inside)
        self.assertFalse(inside.exists())

    def test_missing_external_both_before_and_after_open(self):
        original = self.region(external=True)
        external = original.path.with_name("c.-1.-1.mcc")
        external.unlink()
        with self.assertRaises(OSError):
            backup_regions([original], self.backup)
        broken = Region.open(original.path)
        self.assertIn(1023, broken.corrupt)
        with self.assertRaisesRegex(McaError, r"c\.-1\.-1\.mcc"):
            backup_regions([broken], self.backup)
        self.assertFalse(self.backup.exists())

    def test_empty_external_cannot_be_a_recoverable_backup(self):
        original = self.region(external=True)
        original.path.with_name("c.-1.-1.mcc").write_bytes(b"")
        with self.assertRaises(McaError):
            backup_regions([Region.open(original.path)], self.backup)
        self.assertFalse(self.backup.exists())

    def test_failed_external_copy_preserves_previous_batch_and_cleans_staging(self):
        original = self.region(external=True)
        prior = backup_regions([original], self.backup)
        unchanged = {p: p.read_bytes() for p in prior}
        copy = shutil.copy2

        def fail_second(source, dest):
            if source.suffix == ".mcc":
                raise PermissionError("denied")
            return copy(source, dest)

        with mock.patch("core.mca.backup.shutil.copy2", side_effect=fail_second):
            with self.assertRaises(PermissionError):
                backup_regions([original], self.backup)
        self.assertEqual(list(self.backup.iterdir()), [self.backup / "region"])
        self.assertEqual({p: p.read_bytes() for p in prior}, unchanged)

    def test_initial_publish_rolls_back_after_directory_rename_fails(self):
        originals = [self.region(), self.region("entities")]
        rename = Path.rename
        attempts = []

        def fail_second(path, dest):
            if dest.parent == self.backup:
                attempts.append(dest)
                if len(attempts) == 2:
                    raise PermissionError("locked")
            return rename(path, dest)

        with mock.patch.object(Path, "rename", fail_second):
            with self.assertRaises(PermissionError):
                backup_regions(originals, self.backup)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(list(self.backup.iterdir()), [])

    def test_source_changed_during_batch_discards_staged_files(self):
        original = self.region(external=True)
        copy = shutil.copy2

        def change_earlier_copy(source, dest):
            if source.suffix == ".mcc":
                original.path.write_bytes(b"replaced")
            return copy(source, dest)

        with mock.patch("core.mca.backup.shutil.copy2", side_effect=change_earlier_copy):
            with self.assertRaises(McaError):
                backup_regions([original], self.backup)
        self.assertEqual(list(self.backup.iterdir()), [])

    def test_stale_region_cache_cannot_publish_an_unreadable_copy(self):
        cached = self.region()
        # 同一路径后来写入了外置区块，旧缓存里没有 .mcc 引用。
        self.region(external=True)
        with self.assertRaisesRegex(McaError, "备份副本"):
            backup_regions([cached], self.backup)
        self.assertEqual(list(self.backup.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
