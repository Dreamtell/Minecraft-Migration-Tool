# -*- coding: utf-8 -*-
"""core.mca.Region：区域文件读写、坏块处理、外置 .mcc、原子保存。

用代码合成区域文件，不依赖外部存档；run: python tools/test_mca_region.py
另外用真实的（含故意做坏的）第三方区域文件，拿独立的读取库逐块对过账，见交接文档。
"""

import os
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Minecraft迁移工具"))

import nbtlib
import numpy as np
from nbtlib import tag

from core.mca import (ChunkReadError, OversizedChunkError, Region, RegionFormatError,
                      UnsupportedCompressionError, chunk_index, compression as C, mcc_name,
                      parse_region_name)
from core.mca.nbtio import serialize_nbt

SECTOR = 4096


def make_chunk(cx=0, cz=0, data_version=3465, extra=None):
    """一个最小的区块 NBT：不求像真的，求能区分。"""
    body = {"DataVersion": tag.Int(data_version), "xPos": tag.Int(cx), "zPos": tag.Int(cz),
            "Status": tag.String("minecraft:full")}
    if extra:
        body.update(extra)
    return nbtlib.File(body, root_name="")


def big_chunk(cx, cz, data_version=3465, size=1_200_000):
    """压缩后一定超过 255 扇区的区块：随机字节压不动，配合"不压缩"最快。

    nbtlib 的 ByteArray 是有符号 int8，所以用 numpy 按 int8 解释这些字节。
    """
    blob = os.urandom(size)
    arr = np.frombuffer(blob, dtype=np.int8)
    return make_chunk(cx, cz, data_version, {"blob": tag.ByteArray(arr)}), blob


def blob_of(nbt):
    """big_chunk 的逆操作：把 ByteArray 还原成 bytes。"""
    return np.asarray(nbt["blob"], dtype=np.int8).view(np.uint8).tobytes()


class TempDirCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="mca-region-test-")
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def region(self, name="r.0.0.mca"):
        return Region.open(self.dir / name)

    def header(self, path):
        buf = Path(path).read_bytes()
        return (struct.unpack_from(">1024I", buf, 0), struct.unpack_from(">1024I", buf, SECTOR))


class NamingTests(unittest.TestCase):
    def test_parse_region_name(self):
        self.assertEqual(parse_region_name("r.0.0.mca"), (0, 0))
        self.assertEqual(parse_region_name("r.-3.12.mca"), (-3, 12))
        for bad in ("r.0.0.mcr", "r.0.mca", "region.0.0.mca", "r.a.0.mca", "r.0.0.mca.bak", "xr.0.0.mca"):
            self.assertIsNone(parse_region_name(bad), bad)

    def test_chunk_index_handles_negative_coordinates(self):
        self.assertEqual(chunk_index(0, 0), 0)
        self.assertEqual(chunk_index(31, 31), 1023)
        self.assertEqual(chunk_index(-1, -1), 1023)
        self.assertEqual(chunk_index(-32, -32), 0)
        self.assertEqual(chunk_index(33, 2), 1 + 2 * 32)

    def test_mcc_name(self):
        self.assertEqual(mcc_name(-32, 5), "c.-32.5.mcc")


class OpenTests(TempDirCase):
    def test_missing_file_is_an_empty_region(self):
        r = self.region()
        self.assertEqual((len(r), r.corrupt, r.region_x, r.region_z), (0, {}, 0, 0))

    def test_zero_byte_file_is_an_empty_region(self):
        (self.dir / "r.0.0.mca").write_bytes(b"")
        self.assertEqual(len(self.region()), 0)

    def test_header_only_file_is_an_empty_region(self):
        (self.dir / "r.0.0.mca").write_bytes(bytes(8192))
        r = self.region()
        self.assertEqual((len(r), r.corrupt), (0, {}))

    def test_short_file_is_a_format_error(self):
        (self.dir / "r.0.0.mca").write_bytes(b"\0" * 5000)
        with self.assertRaises(RegionFormatError):
            self.region()

    def test_bad_file_name_is_a_format_error(self):
        with self.assertRaises(RegionFormatError):
            Region.open(self.dir / "region.mca")

    def test_index_bounds(self):
        r = self.region()
        for bad in (-1, 1024):
            with self.assertRaises(IndexError):
                r.set_chunk(bad, make_chunk())
            with self.assertRaises(IndexError):
                r.delete_chunk(bad)


class SaveLoadTests(TempDirCase):
    def test_roundtrip_content_and_layout(self):
        r = self.region("r.-1.2.mca")
        picks = [0, 1, 31, 32, 500, 1023]
        for i in picks:
            cx, cz = r.chunk_coords(i)
            r.set_chunk(i, make_chunk(cx, cz), timestamp=1_700_000_000 + i)
        self.assertTrue(r.save())
        path = self.dir / "r.-1.2.mca"
        self.assertEqual(path.stat().st_size % SECTOR, 0)

        entries, stamps = self.header(path)
        starts = sorted((e >> 8, e & 0xFF) for e in entries if e)
        self.assertEqual(starts[0][0], 2, "第一个区块必须紧跟 2 个头扇区")
        for (s1, n1), (s2, _) in zip(starts, starts[1:]):
            self.assertEqual(s1 + n1, s2, "区块之间不能有空洞")
        self.assertEqual(starts[-1][0] + starts[-1][1], path.stat().st_size // SECTOR)

        again = Region.open(path)
        self.assertEqual(again.indices(), sorted(picks))
        for i in picks:
            cx, cz = again.chunk_coords(i)
            nbt = again.get_chunk(i)
            self.assertEqual((int(nbt["xPos"]), int(nbt["zPos"])), (cx, cz))
            self.assertEqual(again.get_slot(i).timestamp, 1_700_000_000 + i)
            self.assertEqual(stamps[i], 1_700_000_000 + i)

    def test_get_chunk_at_uses_absolute_coordinates(self):
        r = self.region("r.1.-1.mca")                       # 覆盖区块 x 32..63, z -32..-1
        r.set_chunk(chunk_index(40, -3), make_chunk(40, -3))
        r.save()
        nbt = Region.open(self.dir / "r.1.-1.mca").get_chunk_at(40, -3)
        self.assertEqual((int(nbt["xPos"]), int(nbt["zPos"])), (40, -3))
        self.assertIsNone(Region.open(self.dir / "r.1.-1.mca").get_chunk_at(41, -3))

    def test_untouched_chunks_survive_resave_byte_for_byte(self):
        r = self.region()
        for i, comp in enumerate((C.GZIP, C.ZLIB, C.UNCOMPRESSED, C.LZ4)):
            r.set_chunk(i, make_chunk(i, 0), compression=comp, timestamp=100 + i)
        r.save()
        first = Region.open(self.dir / "r.0.0.mca")
        first.set_chunk(9, make_chunk(9, 0))                # 只动一个别的区块
        first.save()
        second = Region.open(self.dir / "r.0.0.mca")
        for i in range(4):
            a, b = first.get_slot(i), second.get_slot(i)
            self.assertEqual((a.compression, a.data, a.timestamp), (b.compression, b.data, b.timestamp), i)

    def test_every_writable_compression_roundtrips_through_a_file(self):
        r = self.region()
        for i, comp in enumerate(sorted(C.WRITABLE)):
            r.set_chunk(i, make_chunk(i, 0), compression=comp)
        r.save()
        again = Region.open(self.dir / "r.0.0.mca")
        for i, comp in enumerate(sorted(C.WRITABLE)):
            self.assertEqual(again.get_slot(i).compression, comp)
            self.assertEqual(int(again.get_chunk(i)["xPos"]), i)

    def test_new_chunks_default_to_zlib_and_replacing_keeps_the_type(self):
        r = self.region()
        r.set_chunk(0, make_chunk())
        self.assertEqual(r.get_slot(0).compression, C.ZLIB)
        r.set_chunk(1, make_chunk(), compression=C.LZ4)
        r.set_chunk(1, make_chunk(extra={"k": tag.Int(1)}))
        self.assertEqual(r.get_slot(1).compression, C.LZ4)

    def test_replacing_a_chunk_with_unwritable_type_falls_back_to_zlib(self):
        r = self.region()
        r.slots[0] = Region(self.dir / "r.0.0.mca", 0, 0).slots.get(0) or \
            __import__("core.mca.region", fromlist=["Slot"]).Slot(C.CUSTOM, b"opaque", 5)
        r.set_chunk(0, make_chunk())
        self.assertEqual(r.get_slot(0).compression, C.ZLIB)
        self.assertEqual(r.get_slot(0).timestamp, 5, "时间戳缺省沿用旧的")

    def test_cannot_write_with_an_unwritable_type(self):
        r = self.region()
        for comp in (C.NONE, C.CUSTOM, 9):
            with self.assertRaises(ValueError):
                r.set_chunk(0, make_chunk(), compression=comp)

    def test_new_chunk_timestamp_defaults_to_now(self):
        r = self.region()
        before = int(time.time())
        r.set_chunk(0, make_chunk())
        self.assertTrue(before <= r.get_slot(0).timestamp <= int(time.time()) + 1)

    def test_timestamp_uses_all_32_bits(self):
        r = self.region()
        r.set_chunk(0, make_chunk(), timestamp=0xFFFFFFFF)
        r.save()
        self.assertEqual(Region.open(self.dir / "r.0.0.mca").get_slot(0).timestamp, 0xFFFFFFFF)

    def test_strings_with_nul_and_emoji_survive_a_real_file(self):
        text = "a\0b \U0001F600 中"
        r = self.region()
        r.set_chunk(0, make_chunk(extra={"name": tag.String(text)}), compression=C.UNCOMPRESSED)
        r.save()
        again = Region.open(self.dir / "r.0.0.mca")
        self.assertEqual(str(again.get_chunk(0)["name"]), text)
        self.assertIn(b"a\xc0\x80b ", again.get_slot(0).data)          # 磁盘上是 Java 能读的 MUTF-8

    def test_delete_then_save_drops_only_that_chunk(self):
        r = self.region()
        for i in range(3):
            r.set_chunk(i, make_chunk(i, 0))
        r.save()
        r = self.region()
        r.delete_chunk(1)
        r.delete_chunk(1)                                   # 重复删不报错
        r.save()
        self.assertEqual(self.region().indices(), [0, 2])

    def test_saving_an_empty_region_deletes_the_file(self):
        r = self.region()
        r.set_chunk(0, make_chunk())
        r.save()
        path = self.dir / "r.0.0.mca"
        self.assertTrue(path.exists())
        r = self.region()
        r.delete_chunk(0)
        self.assertFalse(r.save())
        self.assertFalse(path.exists())

    def test_saving_an_empty_region_can_keep_the_file(self):
        path = self.dir / "r.0.0.mca"
        r = self.region()
        r.set_chunk(0, make_chunk())
        r.save()
        r = self.region()
        r.delete_chunk(0)
        self.assertFalse(r.save(delete_if_empty=False))
        self.assertTrue(path.exists())

    def test_save_to_another_location_leaves_the_source_alone(self):
        r = self.region()
        r.set_chunk(0, make_chunk())
        r.save()
        src = self.dir / "r.0.0.mca"
        before = src.read_bytes()
        (self.dir / "out").mkdir()
        r.save(self.dir / "out" / "r.0.0.mca")
        self.assertEqual(src.read_bytes(), before)
        self.assertEqual(Region.open(self.dir / "out" / "r.0.0.mca").indices(), [0])

    def test_save_rejects_a_bad_destination_name(self):
        r = self.region()
        r.set_chunk(0, make_chunk())
        with self.assertRaises(RegionFormatError):
            r.save(self.dir / "backup.mca")

    def test_no_temp_files_left_behind(self):
        r = self.region()
        r.set_chunk(0, make_chunk())
        r.save()
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["r.0.0.mca"])


class CorruptionTests(TempDirCase):
    def build(self):
        """三个好块（0,1,2）写成真文件，返回路径与原始字节。"""
        r = self.region()
        for i in range(3):
            r.set_chunk(i, make_chunk(i, 0), timestamp=10 + i)
        r.save()
        path = self.dir / "r.0.0.mca"
        return path, bytearray(path.read_bytes())

    def put_entry(self, buf, index, offset, count):
        struct.pack_into(">I", buf, index * 4, (offset << 8) | count)

    def check_one_corrupt(self, mutate, index=5):
        path, buf = self.build()
        mutate(buf)
        path.write_bytes(bytes(buf))
        r = Region.open(path)
        self.assertEqual(r.indices(), [0, 1, 2], "好块不受影响")
        self.assertIn(index, r.corrupt)
        self.assertNotIn(index, r.slots)
        for i in range(3):
            self.assertEqual(int(r.get_chunk(i)["xPos"]), i)
        return r, path

    def test_entry_pointing_into_the_header(self):
        self.check_one_corrupt(lambda b: self.put_entry(b, 5, 1, 1))

    def test_entry_beyond_end_of_file(self):
        self.check_one_corrupt(lambda b: self.put_entry(b, 5, 9999, 1))

    def test_zero_length_field(self):
        def mutate(b):
            sector = len(b) // SECTOR                       # 文件末尾追加一个全零扇区，块 5 指向它
            b.extend(bytes(SECTOR))
            self.put_entry(b, 5, sector, 1)
        r, _ = self.check_one_corrupt(mutate, index=5)
        self.assertIn("长度", r.corrupt[5])

    def test_length_runs_past_end_of_file(self):
        path, buf = self.build()
        last = max(e >> 8 for e in struct.unpack_from(">1024I", buf, 0) if e)
        struct.pack_into(">I", buf, last * SECTOR, 10_000_000)
        path.write_bytes(bytes(buf))
        r = Region.open(path)
        self.assertEqual(len(r.corrupt), 1)
        self.assertEqual(len(r), 2)

    def test_file_cut_in_the_middle_of_a_chunk(self):
        path, buf = self.build()
        path.write_bytes(bytes(buf[: 2 * SECTOR + 5 + 3 + 2 * SECTOR]))      # 砍掉后面的区块
        r = Region.open(path)
        self.assertTrue(r.corrupt)
        self.assertEqual(len(r) + len(r.corrupt), 3)

    def test_sector_count_zero_but_data_is_there_is_still_read(self):
        path, buf = self.build()
        entries = struct.unpack_from(">1024I", buf, 0)
        self.put_entry(buf, 1, entries[1] >> 8, 0)          # 扇区数写成 0，数据其实完好
        path.write_bytes(bytes(buf))
        r = Region.open(path)
        self.assertEqual(r.indices(), [0, 1, 2])
        r.save()
        entries, _ = self.header(path)
        self.assertGreater(entries[1] & 0xFF, 0, "保存后头里的扇区数被修好")

    def test_resave_drops_corrupt_entries_and_keeps_the_rest_intact(self):
        r, path = self.check_one_corrupt(lambda b: self.put_entry(b, 5, 9999, 1))
        r.save()
        again = Region.open(path)
        self.assertEqual((again.indices(), again.corrupt), ([0, 1, 2], {}))
        for i in range(3):
            self.assertEqual(again.get_slot(i).data, r.get_slot(i).data)

    def test_garbage_payload_is_a_chunk_error_not_a_crash(self):
        r = self.region()
        r.slots[0] = __import__("core.mca.region", fromlist=["Slot"]).Slot(C.ZLIB, b"garbage", 1)
        r.set_chunk(1, make_chunk(1, 0))
        with self.assertRaises(ChunkReadError):
            r.get_chunk(0)
        self.assertEqual(int(r.get_chunk(1)["xPos"]), 1)

    def test_unsupported_compression_is_readable_as_a_slot_and_passes_through_save(self):
        Slot = __import__("core.mca.region", fromlist=["Slot"]).Slot
        r = self.region()
        r.slots[7] = Slot(C.CUSTOM, b"\x00\x0bfoo.bar.baz opaque-bytes", 77)
        r.set_chunk(8, make_chunk(8, 0))
        r.save()
        again = self.region()
        slot = again.get_slot(7)
        self.assertEqual((slot.compression, slot.data, slot.timestamp),
                         (C.CUSTOM, b"\x00\x0bfoo.bar.baz opaque-bytes", 77))
        with self.assertRaises(UnsupportedCompressionError):
            again.get_chunk(7)
        self.assertEqual(int(again.get_chunk(8)["xPos"]), 8)

    def test_set_chunk_clears_a_corrupt_marker(self):
        r, _ = self.check_one_corrupt(lambda b: self.put_entry(b, 5, 9999, 1))
        r.set_chunk(5, make_chunk(5, 0))
        self.assertNotIn(5, r.corrupt)


class ExternalMccTests(TempDirCase):
    def test_inline_limit_is_exactly_255_sectors(self):
        """差一个字节就是一个字节：5 字节块头 + 载荷正好填满 255 个扇区时仍在区域文件里，
        多 1 字节就要外置。头里的扇区数只有 1 字节，错一位就是 256 溢出成 0。"""
        from core.mca.region import MAX_INLINE_PAYLOAD, Slot
        self.assertEqual(MAX_INLINE_PAYLOAD, 1044475)
        for size, external in ((MAX_INLINE_PAYLOAD, False), (MAX_INLINE_PAYLOAD + 1, True)):
            with self.subTest(size=size):
                name = "r.0.0.mca" if not external else "r.1.0.mca"
                r = Region(self.dir / name, *parse_region_name(name))
                r.slots[0] = Slot(C.UNCOMPRESSED, b"\x5a" * size, 1)
                r.save()
                entries, _ = self.header(self.dir / name)
                count = entries[0] & 0xFF
                self.assertEqual(count, 1 if external else 255)
                again = Region.open(self.dir / name)
                self.assertEqual(again.get_slot(0).external, external)
                self.assertEqual(len(again.get_slot(0).data), size)

    def test_oversized_chunk_goes_to_mcc_and_comes_back(self):
        chunk, blob = big_chunk(3, 4)
        r = self.region()
        r.set_chunk(chunk_index(3, 4), chunk, compression=C.UNCOMPRESSED)
        r.save()
        mcc = self.dir / "c.3.4.mcc"
        self.assertTrue(mcc.exists())
        buf = (self.dir / "r.0.0.mca").read_bytes()
        entries, _ = self.header(self.dir / "r.0.0.mca")
        e = entries[chunk_index(3, 4)]
        self.assertEqual(e & 0xFF, 1, "区域文件里只占 1 个扇区")
        start = (e >> 8) * SECTOR
        self.assertEqual(struct.unpack_from(">IB", buf, start), (1, 0x80 | C.UNCOMPRESSED))

        again = self.region()
        slot = again.get_slot(chunk_index(3, 4))
        self.assertTrue(slot.external)
        self.assertEqual(blob_of(again.get_chunk(chunk_index(3, 4))), blob)

    def test_mcc_name_follows_negative_region_coordinates(self):
        chunk, _ = big_chunk(-32, -32)
        r = self.region("r.-1.-1.mca")
        r.set_chunk(0, chunk, compression=C.UNCOMPRESSED)
        r.save()
        self.assertTrue((self.dir / "c.-32.-32.mcc").exists())

    def test_shrinking_an_external_chunk_removes_the_mcc(self):
        chunk, _ = big_chunk(0, 0)
        r = self.region()
        r.set_chunk(0, chunk, compression=C.UNCOMPRESSED)
        r.save()
        r = self.region()
        r.set_chunk(0, make_chunk(0, 0))
        r.save()
        self.assertFalse((self.dir / "c.0.0.mcc").exists())
        self.assertEqual(int(self.region().get_chunk(0)["xPos"]), 0)

    def test_deleting_an_external_chunk_removes_the_mcc(self):
        chunk, _ = big_chunk(0, 0)
        r = self.region()
        r.set_chunk(0, chunk, compression=C.UNCOMPRESSED)
        r.set_chunk(1, make_chunk(1, 0))
        r.save()
        r = self.region()
        r.delete_chunk(0)
        r.save()
        self.assertFalse((self.dir / "c.0.0.mcc").exists())
        self.assertEqual(self.region().indices(), [1])

    def test_deleting_the_last_chunk_cleans_up_the_mcc_too(self):
        chunk, _ = big_chunk(0, 0)
        r = self.region()
        r.set_chunk(0, chunk, compression=C.UNCOMPRESSED)
        r.save()
        r = self.region()
        r.delete_chunk(0)
        self.assertFalse(r.save())
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), [])

    def test_oversized_chunk_before_1_15_is_refused_and_state_is_unchanged(self):
        chunk, _ = big_chunk(0, 0, data_version=2202)
        r = self.region()
        r.set_chunk(0, make_chunk(0, 0))
        with self.assertRaises(OversizedChunkError):
            r.set_chunk(0, chunk, compression=C.UNCOMPRESSED)
        self.assertEqual(int(r.get_chunk(0)["xPos"]), 0, "失败的 set_chunk 不能破坏原区块")

    def test_boundary_data_version_2203_is_allowed(self):
        chunk, _ = big_chunk(0, 0, data_version=2203)
        r = self.region()
        r.set_chunk(0, chunk, compression=C.UNCOMPRESSED)
        r.save()
        self.assertTrue((self.dir / "c.0.0.mcc").exists())

    def test_missing_mcc_is_a_corrupt_entry_not_a_crash(self):
        chunk, _ = big_chunk(0, 0)
        r = self.region()
        r.set_chunk(0, chunk, compression=C.UNCOMPRESSED)
        r.set_chunk(1, make_chunk(1, 0))
        r.save()
        (self.dir / "c.0.0.mcc").unlink()
        again = self.region()
        self.assertEqual((again.indices(), sorted(again.corrupt)), ([1], [0]))

    def test_save_elsewhere_names_mcc_by_destination_and_keeps_source_mcc(self):
        chunk, _ = big_chunk(0, 0)
        r = self.region()
        r.set_chunk(0, chunk, compression=C.UNCOMPRESSED)
        r.save()
        (self.dir / "out").mkdir()
        r.save(self.dir / "out" / "r.1.0.mca")               # 区域 (1,0)：区块 (32,0)
        self.assertTrue((self.dir / "out" / "c.32.0.mcc").exists())
        self.assertTrue((self.dir / "c.0.0.mcc").exists(), "源目录的 .mcc 不能被动")
        moved = Region.open(self.dir / "out" / "r.1.0.mca")
        self.assertEqual(moved.chunk_coords(0), (32, 0))
        self.assertTrue(moved.get_slot(0).external)

    def test_mcc_is_written_before_the_region_file_points_to_it(self):
        chunk, _ = big_chunk(0, 0)
        r = self.region()
        r.set_chunk(0, chunk, compression=C.UNCOMPRESSED)
        seen = {}
        real_replace = os.replace

        def spy(src, dst):
            if str(dst).endswith(".mca"):
                seen["mcc_existed_when_region_replaced"] = (self.dir / "c.0.0.mcc").exists()
            return real_replace(src, dst)

        with mock.patch("core.mca.region.os.replace", side_effect=spy):
            r.save()
        self.assertTrue(seen["mcc_existed_when_region_replaced"])


class AtomicSaveTests(TempDirCase):
    def test_failed_replace_leaves_the_original_untouched_and_no_temp_files(self):
        r = self.region()
        r.set_chunk(0, make_chunk(0, 0))
        r.save()
        path = self.dir / "r.0.0.mca"
        original = path.read_bytes()

        r = self.region()
        r.set_chunk(1, make_chunk(1, 0))
        with mock.patch("core.mca.region.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                r.save()
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["r.0.0.mca"])

    def test_failure_while_writing_leaves_no_temp_files(self):
        r = self.region()
        r.set_chunk(0, make_chunk(0, 0))
        with mock.patch("core.mca.region.struct.pack_into", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                r.save()
        self.assertEqual(list(self.dir.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
