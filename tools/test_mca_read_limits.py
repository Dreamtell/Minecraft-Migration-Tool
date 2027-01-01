"""用小样本和临时上限验证区域读写预算、索引重叠和框选删除。"""

import gzip
import io
import struct
import unittest
from pathlib import Path
from unittest import mock

from test_mca_ops import (C, DimensionRegions, OpsBase, Region, Slot, delete_chunks,
                          entities_chunk, import_chunks, modern_chunk, write_region)
from core.mca import lz4block, region
from core.mca.errors import ChunkReadError, DecompressionError, OversizedChunkError


class CodecLimits(unittest.TestCase):
    def test_all_codecs_accept_exact_limit_and_refuse_one_more_byte(self):
        for codec in C.READABLE:
            raw = b"x" * 1024
            payload = raw if codec == C.NONE else C.compress(codec, raw)
            with self.subTest(codec=codec), mock.patch.object(C, "MAX_DECOMPRESSED_BYTES", 1024):
                self.assertEqual(C.decompress(codec, payload), raw)
            with self.subTest(codec=codec), mock.patch.object(C, "MAX_DECOMPRESSED_BYTES", 1023):
                with self.assertRaisesRegex(DecompressionError, "1023"):
                    C.decompress(codec, payload)
                if codec in C.WRITABLE:
                    with self.assertRaises(OversizedChunkError):
                        C.compress(codec, raw)

    def test_gzip_members_share_one_limit_and_keep_crc_checks(self):
        payload = gzip.compress(b"A" * 80) + gzip.compress(b"B" * 80)
        with mock.patch.object(C, "MAX_DECOMPRESSED_BYTES", 160):
            self.assertEqual(C.decompress(C.GZIP, payload), b"A" * 80 + b"B" * 80)
            with self.assertRaises(DecompressionError):
                C.decompress(C.GZIP, payload[:-1])
        with mock.patch.object(C, "MAX_DECOMPRESSED_BYTES", 159):
            with self.assertRaisesRegex(DecompressionError, "159"):
                C.decompress(C.GZIP, payload)

    def test_lz4_checks_sum_before_native_allocation(self):
        block = lz4block.compress(b"A" * 4096)
        stream = block[:-lz4block.HEADER_LENGTH] + block
        with mock.patch.object(C, "MAX_DECOMPRESSED_BYTES", 4096), mock.patch.object(
                lz4block._lz4, "decompress", wraps=lz4block._lz4.decompress) as decode:
            with self.assertRaisesRegex(DecompressionError, "4096"):
                lz4block.decompress(stream)
            decode.assert_called_once()


class ReadLimits(OpsBase):
    def setUp(self):
        super().setUp()
        self.path = self.world / "region" / "r.0.0.mca"
        self.sel = self.only((0, 0))

    def assert_delete_refused(self):
        before = self.snapshot(self.world)
        for dry in (True, False):
            report = delete_chunks(DimensionRegions(self.world), self.sel, dry_run=dry)
            self.assertTrue(report.errors)
            self.assertEqual(report.deleted, 0)
            self.assertFalse(report.files)
            self.assertEqual(self.snapshot(self.world), before)

    def test_large_sparse_file_only_reads_the_registered_payload(self):
        self.make_world()
        reads = []

        class MeteredFile(io.BytesIO):
            def fileno(self):
                return 0

            def read(self, count=-1):
                if count < 0 or count > region.HEADER_SIZE:
                    raise AssertionError(f"unbounded read {count}")
                reads.append(count)
                return super().read(count)

        # 只模拟大文件的元数据，不创建大文件。
        stream = MeteredFile(self.path.read_bytes())
        with mock.patch.object(Path, "open", return_value=stream), mock.patch.object(
                region.os, "fstat", return_value=mock.Mock(st_size=1 << 40)):
            loaded = Region.open(self.path)
        self.assertEqual(loaded.indices(), [0, 1, 2])
        self.assertLess(sum(reads), region.HEADER_SIZE + region.SECTOR_SIZE)

    def test_truncated_nbt_integer_list_cannot_fill_with_zeroes(self):
        raw = b"\x0a\x00\x00\x09\x00\x01x\x03" + struct.pack(">I", 1024)
        loaded = Region.open(self.path)
        loaded.set_slot(0, Slot(C.UNCOMPRESSED, raw))
        with self.assertRaisesRegex(ChunkReadError, "截断"):
            loaded.get_chunk(0)

    def test_read_budget_counts_list_items_but_preserves_compact_arrays(self):
        raw = b"\x0a\x00\x00\x09\x00\x01x\x03" + struct.pack(">I", 32) + bytes(129)
        array = b"\x0a\x00\x00\x0b\x00\x01x" + struct.pack(">I", 32) + bytes(129)
        with mock.patch.object(region, "MAX_NBT_READS", 16):
            with self.assertRaisesRegex(ChunkReadError, "16"):
                Slot(C.UNCOMPRESSED, raw).decode()
            self.assertEqual(len(Slot(C.UNCOMPRESSED, array).decode()["x"]), 32)

    def test_duplicate_sectors_are_never_loaded_repeatedly(self):
        self.make_world()
        data = bytearray(self.path.read_bytes())
        data[:4096] = data[:4] * 1024
        self.path.write_bytes(data)
        loaded = Region.open(self.path)
        self.assertEqual(len(loaded.corrupt), 1024)
        self.assertFalse(loaded.slots)
        self.assert_delete_refused()

    def test_partly_overlapping_sectors_protect_both_entries(self):
        self.make_world()
        data = bytearray(self.path.read_bytes())
        data[3] = 2
        self.path.write_bytes(data)
        loaded = Region.open(self.path)
        self.assertEqual(set(loaded.corrupt), {0, 1})
        self.assertEqual(loaded.indices(), [2])
        self.assert_delete_refused()

    def test_zero_sector_count_allows_recovery_but_blocks_editing(self):
        self.make_world()
        data = bytearray(self.path.read_bytes())
        data[3] = 0
        self.path.write_bytes(data)
        loaded = Region.open(self.path)
        self.assertIn(0, loaded.corrupt)
        self.assertIsNotNone(loaded.get_chunk(0))
        self.assert_delete_refused()

    def test_payload_length_must_fit_declared_sectors(self):
        self.make_world()
        data = bytearray(self.path.read_bytes())
        struct.pack_into(">I", data, region.HEADER_SIZE, region.SECTOR_SIZE)
        self.path.write_bytes(data)
        loaded = Region.open(self.path)
        self.assertIn(0, loaded.corrupt)
        self.assertNotIn(0, loaded.slots)
        self.assert_delete_refused()

    def test_external_file_size_and_total_region_limits_protect_existing_files(self):
        with mock.patch.object(region, "MAX_INLINE_PAYLOAD", 10):
            first = Region.open(self.path)
            first.set_slot(0, Slot(C.UNCOMPRESSED, b"x" * 10))
            first.set_slot(1, Slot(C.UNCOMPRESSED, b"y" * 50))
            first.save()
            before = self.snapshot(self.world)
            with mock.patch.object(region, "MAX_EXTERNAL_PAYLOAD", 50), mock.patch.object(
                    region, "MAX_REGION_PAYLOAD", 60):
                self.assertEqual(Region.open(self.path).indices(), [0, 1])
            for key, size in (("MAX_EXTERNAL_PAYLOAD", 49), ("MAX_REGION_PAYLOAD", 59)):
                with self.subTest(key=key), mock.patch.object(region, key, size):
                    loaded = Region.open(self.path)
                    self.assertIn(str(size), loaded.corrupt[1])
                    self.assertEqual(loaded.indices(), [0])
                    self.assert_delete_refused()
                    with self.assertRaises(OversizedChunkError):
                        first.save()
                    self.assertEqual(self.snapshot(self.world), before)

    def test_inline_total_budget_is_shared_by_slots(self):
        self.make_world()
        size = len(Region.open(self.path).get_slot(0).data)
        with mock.patch.object(region, "MAX_REGION_PAYLOAD", size):
            loaded = Region.open(self.path)
            self.assertEqual(loaded.indices(), [0])
            self.assertEqual(set(loaded.corrupt), {1, 2})
            self.assert_delete_refused()

    def test_merged_entity_budget_refuses_terrain_and_entities_together(self):
        target = self.tmp / "target"
        write_region(self.path, {0: (modern_chunk(0, 0), C.ZLIB, 5)})
        source_file = self.world / "entities" / self.path.name
        write_region(source_file, {0: (entities_chunk(0, 0), C.UNCOMPRESSED, 5)})
        other = target / "entities" / self.path.name
        write_region(other, {1: (entities_chunk(1, 0), C.UNCOMPRESSED, 5)})
        before = self.snapshot(target)
        limit = max(len(Region.open(path).get_slot(i).data)
                    for path, i in ((self.path, 0), (source_file, 0), (other, 1)))
        with mock.patch.object(region, "MAX_REGION_PAYLOAD", limit):
            for dry in (True, False):
                result = import_chunks(DimensionRegions(self.world), DimensionRegions(target),
                                       self.sel, dry_run=dry)
                self.assertIn("entities", result.errors[0][2])
                self.assertFalse(result.imported or result.files)
                self.assertEqual(self.snapshot(target), before)

    def test_selected_misplaced_terrain_or_entities_cannot_be_deleted(self):
        for kind, nbt in (("region", modern_chunk(-4, 0)), ("entities", entities_chunk(0, 8))):
            with self.subTest(kind=kind):
                self.make_world()
                write_region(self.world / kind / self.path.name, {0: (nbt, C.ZLIB, 5)})
                self.assert_delete_refused()

    def test_missing_legacy_coordinates_are_not_a_mismatch(self):
        terrain = modern_chunk(0, 0)
        del terrain["xPos"], terrain["zPos"]
        entities = entities_chunk(0, 0)
        del entities["Position"]
        write_region(self.path, {0: (terrain, C.ZLIB, 5)})
        write_region(self.world / "entities" / self.path.name, {0: (entities, C.ZLIB, 5)})
        result = delete_chunks(DimensionRegions(self.world), self.sel)
        self.assertEqual((result.deleted, result.errors), (1, []))


if __name__ == "__main__":
    unittest.main()
