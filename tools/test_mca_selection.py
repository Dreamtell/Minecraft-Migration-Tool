# -*- coding: utf-8 -*-
"""core.mca.selection：ChunkSet / Selection 的位运算、反选、半径、合并、持久化。
run: python tools/test_mca_selection.py
"""

import random
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Minecraft迁移工具"))

from core.mca.selection import (CHUNKS_PER_REGION, ChunkSet, Selection, chunk_index,
                                chunk_to_region)


class ChunkSetTests(unittest.TestCase):
    def test_set_get_clear_toggle(self):
        s = ChunkSet()
        self.assertEqual(len(s), 0)
        s.set(0)
        s.set(1023)
        s.set(513)
        self.assertTrue(s.get(0) and s.get(1023) and s.get(513))
        self.assertEqual(len(s), 3)
        self.assertIn(513, s)
        s.clear(513)
        self.assertFalse(s.get(513))
        self.assertEqual(len(s), 2)
        s.toggle(0)
        self.assertFalse(s.get(0))
        s.toggle(0)
        self.assertTrue(s.get(0))

    def test_index_bounds(self):
        s = ChunkSet()
        for bad in (-1, 1024):
            with self.assertRaises(IndexError):
                s.set(bad)
            with self.assertRaises(IndexError):
                s.get(bad)

    def test_iteration_is_ascending(self):
        s = ChunkSet()
        for i in (900, 1, 64, 63, 1023):
            s.set(i)
        self.assertEqual(list(s), [1, 63, 64, 900, 1023])

    def test_fill_and_clear(self):
        s = ChunkSet()
        s.fill()
        self.assertEqual(len(s), CHUNKS_PER_REGION)
        s.clear_all()
        self.assertEqual(len(s), 0)
        self.assertFalse(s)

    def test_set_operations(self):
        a = ChunkSet.from_bytes((1 << 3 | 1 << 70).to_bytes(128, "little"))
        b = ChunkSet.from_bytes((1 << 70 | 1 << 900).to_bytes(128, "little"))
        self.assertEqual(list(a | b), [3, 70, 900])
        self.assertEqual(list(a & b), [70])
        self.assertEqual(list(a - b), [3])
        self.assertEqual(list(a ^ b), [3, 900])
        self.assertEqual(list(a.xnor(b)), [i for i in range(1024) if i not in (3, 900)])
        self.assertEqual(list(a.flip()), [i for i in range(1024) if i not in (3, 70)])

    def test_inplace_operations(self):
        a = ChunkSet()
        a.set(1)
        a |= ChunkSet(1 << 2)
        self.assertEqual(list(a), [1, 2])
        a &= ChunkSet(1 << 2)
        self.assertEqual(list(a), [2])
        a -= ChunkSet(1 << 2)
        self.assertEqual(list(a), [])
        a ^= ChunkSet(1 << 5)
        self.assertEqual(list(a), [5])

    def test_bytes_and_hex_roundtrip(self):
        s = ChunkSet()
        for i in (0, 1, 63, 64, 1023):
            s.set(i)
        self.assertEqual(len(s.to_bytes()), 128)
        self.assertEqual(ChunkSet.from_bytes(s.to_bytes()), s)
        self.assertEqual(ChunkSet.from_hex(s.to_hex()), s)
        with self.assertRaises(ValueError):
            ChunkSet.from_bytes(b"\0" * 127)
        with self.assertRaises(ValueError):
            ChunkSet(1 << 1024)

    def test_equality_and_hash(self):
        a = ChunkSet(5)
        b = ChunkSet(5)
        self.assertEqual(a, b)
        self.assertEqual(hash(a), hash(b))
        self.assertNotEqual(a, ChunkSet(6))
        self.assertNotEqual(a, 5)


class CoordinateTests(unittest.TestCase):
    def test_chunk_index_handles_negative_coordinates(self):
        self.assertEqual(chunk_index(0, 0), 0)
        self.assertEqual(chunk_index(31, 31), 1023)
        self.assertEqual(chunk_index(-1, -1), 1023)
        self.assertEqual(chunk_index(-32, -32), 0)
        self.assertEqual(chunk_index(-31, 0), 1)

    def test_chunk_to_region(self):
        self.assertEqual(chunk_to_region(0, 0), (0, 0))
        self.assertEqual(chunk_to_region(31, 31), (0, 0))
        self.assertEqual(chunk_to_region(32, -1), (1, -1))
        self.assertEqual(chunk_to_region(-32, -32), (-1, -1))


class SelectionBasicsTests(unittest.TestCase):
    def test_empty(self):
        s = Selection()
        self.assertTrue(s.is_empty())
        self.assertEqual(s.count(), 0)
        self.assertFalse(s.is_chunk_selected(0, 0))
        self.assertEqual(list(s), [])

    def test_add_remove_and_negative_coordinates(self):
        s = Selection()
        s.add_chunk(3, 4)
        s.add_chunk(-1, -1)
        self.assertTrue(s.is_chunk_selected(3, 4))
        self.assertFalse(s.is_chunk_selected(4, 4))
        self.assertTrue(s.is_chunk_selected(-1, -1))
        self.assertEqual(s.count(), 2)
        s.remove_chunk(3, 4)
        self.assertFalse(s.is_chunk_selected(3, 4))
        self.assertEqual(s.count(), 1)

    def test_set_selected_honours_inversion(self):
        s = Selection()
        s.set_selected(1, 1, True)
        self.assertTrue(s.is_chunk_selected(1, 1))
        s.set_selected(1, 1, False)
        self.assertFalse(s.is_chunk_selected(1, 1))

        inv = Selection(inverted=True)
        inv.set_selected(1, 1, True)          # 反选下"选中"= 从洞里拿掉
        self.assertTrue(inv.is_chunk_selected(1, 1))
        self.assertTrue(inv.is_chunk_selected(9, 9))
        inv.set_selected(2, 2, False)         # 反选下"取消"= 打一个洞
        self.assertFalse(inv.is_chunk_selected(2, 2))
        self.assertTrue(inv.chunks_in_region(0, 0).get(chunk_index(2, 2)), "洞 = 原始位为真")

    def test_toggle(self):
        s = Selection()
        s.toggle_chunk(5, 5)
        self.assertTrue(s.is_chunk_selected(5, 5))
        s.toggle_chunk(5, 5)
        self.assertFalse(s.is_chunk_selected(5, 5))

    def test_iter_chunks_order_and_count(self):
        s = Selection()
        for chunk in ((5, 0), (0, 5), (-1, -1), (1024, 1024)):
            s.add_chunk(*chunk)
        coords = list(s)
        self.assertEqual(len(coords), 4)
        # 区域升序；同一区域内按序号升序（(5,0) 序号 5 在 (0,5) 序号 160 前面）
        self.assertEqual(coords, [(-1, -1), (5, 0), (0, 5), (1024, 1024)])

    def test_count_and_iter_refuse_inverted(self):
        s = Selection(inverted=True)
        with self.assertRaises(ValueError):
            s.count()
        with self.assertRaises(ValueError):
            list(s.iter_chunks())
        self.assertTrue(s.is_empty() is False)

    def test_clear(self):
        s = Selection()
        s.add_chunk(1, 1)
        s.invert()
        s.clear()
        self.assertFalse(s.inverted)
        self.assertEqual(s.count(), 0)


class SelectionAreaTests(unittest.TestCase):
    def test_random_rectangles_match_point_edits_with_and_without_inversion(self):
        rng = random.Random(321024)
        for inverted in (False, True):
            actual = Selection(inverted)
            expected = Selection(inverted)
            for _ in range(100):
                x1, z1 = rng.randint(-64, 64), rng.randint(-64, 64)
                x2, z2 = x1 + rng.randint(-48, 48), z1 + rng.randint(-48, 48)
                selected = rng.choice((True, False))
                with self.subTest(inverted=inverted, selected=selected, rect=(x1, z1, x2, z2)):
                    actual.select_area(x1, z1, x2, z2, selected)
                    for x in range(min(x1, x2), max(x1, x2) + 1):
                        for z in range(min(z1, z2), max(z1, z2) + 1):
                            expected.set_selected(x, z, selected)
                    self.assertEqual(actual.inverted, expected.inverted)
                    self.assertEqual(actual.regions, expected.regions)

    def test_large_rectangles_preserve_border_and_unrelated_regions(self):
        # 2048 × 4096 区块，删去内部后只留一圈边框，避免逐区块枚举。
        untouched = (5000, -5000)
        s = Selection.from_chunks([untouched])
        s.select_area(-1024, -2048, 1023, 2047)
        self.assertEqual(s.count(), 2048 * 4096 + 1)
        self.assertEqual(len(s), 64 * 128 + 1)
        s.deselect_area(1022, 2046, -1023, -2047)
        self.assertEqual(s.count(), 2 * (2048 + 4096) - 4 + 1)
        for edge in ((-1024, 0), (1023, 0), (0, -2048), (0, 2047), untouched):
            self.assertIn(edge, s)
        self.assertNotIn((0, 0), s)
        self.assertNotIn((0, 0), s.regions)
        s.deselect_area(-1024, -2048, 1023, 2047)
        self.assertEqual(list(s), [untouched])

    def test_select_area_inclusive_and_reversed(self):
        s = Selection()
        s.select_area(2, 2, 4, 3)
        self.assertEqual(s.count(), 3 * 2)
        self.assertTrue(s.is_chunk_selected(2, 2) and s.is_chunk_selected(4, 3))
        self.assertFalse(s.is_chunk_selected(5, 3))
        s2 = Selection()
        s2.select_area(4, 3, 2, 2)          # 角点反着给也要行
        self.assertEqual(list(s2), list(s))

    def test_select_area_across_regions_and_negative(self):
        s = Selection()
        s.select_area(-1, -1, 0, 0)
        self.assertEqual(s.count(), 4)
        # 区块 (-1,-1)、(0,0) 等 4 个区块分别在 4 个不同的区域里
        self.assertEqual(s.region_coords(), [(-1, -1), (-1, 0), (0, -1), (0, 0)])
        self.assertTrue(s.chunks_in_region(-1, -1).get(1023))
        self.assertTrue(s.chunks_in_region(0, 0).get(0))

    def test_deselect_area(self):
        s = Selection()
        s.select_area(0, 0, 3, 3)
        s.deselect_area(1, 1, 1, 1)
        self.assertEqual(s.count(), 15)
        self.assertFalse(s.is_chunk_selected(1, 1))

    def test_area_with_inversion_selects_effectively(self):
        s = Selection(inverted=True)
        s.select_area(0, 0, 1, 1)           # 反选下"选中"四个区块 = 填掉四个洞
        self.assertTrue(s.is_chunk_selected(0, 0))
        self.assertTrue(s.is_chunk_selected(1, 1))
        self.assertTrue(s.is_chunk_selected(9, 9))
        self.assertFalse(s.chunks_in_region(0, 0).get(0), "填掉的洞 = 原始位清零")

    def test_count_in_area(self):
        s = Selection()
        s.add_chunk(1, 1)
        s.add_chunk(99, 99)
        self.assertEqual(s.count_in_area(0, 0, 2, 2), 1)
        inv = Selection(inverted=True)
        inv.add_chunk(1, 1)                 # 洞
        self.assertEqual(inv.count_in_area(0, 0, 1, 1), 3)


class SelectionDiscTests(unittest.TestCase):
    def test_radius_zero_is_one_chunk(self):
        s = Selection()
        s.select_disc(10, -10, 0)
        self.assertEqual(list(s), [(10, -10)])

    def test_radius_one_shape(self):
        s = Selection()
        s.select_disc(0, 0, 1)              # (1+0.3)² = 1.69，四个正方向在内，对角不在
        self.assertEqual(s.count(), 5)
        for chunk in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)):
            self.assertTrue(s.is_chunk_selected(*chunk), chunk)
        self.assertFalse(s.is_chunk_selected(1, 1))

    def test_radius_two_count(self):
        s = Selection()
        s.select_disc(0, 0, 2)              # (2.3)² = 5.29：25 格里去掉四个对角
        self.assertEqual(s.count(), 21)

    def test_disc_respects_bounds(self):
        bounds = Selection()
        bounds.select_area(0, 0, 0, 0)
        s = Selection()
        s.select_disc(0, 0, 2, bounds)
        self.assertEqual(list(s), [(0, 0)])

    def test_negative_radius(self):
        with self.assertRaises(ValueError):
            Selection().select_disc(0, 0, -1)

    def test_add_radius_grows_existing_selection(self):
        s = Selection()
        s.add_chunk(0, 0)
        s.add_radius(1)
        self.assertEqual(s.count(), 1 + 4, "中心 + 四个正方向；原区块不重复")

    def test_add_radius_refuses_inverted(self):
        with self.assertRaises(ValueError):
            Selection(inverted=True).add_radius(1)

    def test_add_radius_with_bounds(self):
        bounds = Selection()
        bounds.select_area(0, 0, 0, 0)
        s = Selection()
        s.add_chunk(0, 0)
        s.add_radius(1, bounds)
        self.assertEqual(list(s), [(0, 0)])


def _model(selection, window=40):
    return {(x, z) for x in range(-window, window + 1)
            for z in range(-window, window + 1) if selection.is_chunk_selected(x, z)}


class SelectionAlgebraTests(unittest.TestCase):
    """合并/相减在四种反选组合下都要与"逐个坐标比"一致。"""

    def make(self, inverted, chunks):
        s = Selection(inverted=inverted)
        for chunk in chunks:
            s.add_chunk(*chunk)
        return s

    def check(self, a, b, expected_merged, expected_subtracted):
        merged = a.merged(b)
        subtracted = a.subtracted(b)
        self.assertEqual(_model(merged), expected_merged, "并集")
        self.assertEqual(_model(subtracted), expected_subtracted, "差集")

    def test_both_not_inverted(self):
        a = self.make(False, [(0, 0), (1, 0)])
        b = self.make(False, [(1, 0), (5, 5)])
        self.check(a, b, {(0, 0), (1, 0), (5, 5)}, {(0, 0)})

    def test_a_inverted(self):
        a = self.make(True, [(0, 0)])          # 除了 (0,0)
        b = self.make(False, [(1, 0)])
        everything = {(x, z) for x in range(-40, 41) for z in range(-40, 41)}
        self.check(a, b, everything - {(0, 0)}, everything - {(0, 0), (1, 0)})

    def test_b_inverted(self):
        a = self.make(False, [(1, 0)])
        b = self.make(True, [(0, 0)])
        everything = {(x, z) for x in range(-40, 41) for z in range(-40, 41)}
        self.check(a, b, everything - {(0, 0)}, set())

    def test_both_inverted(self):
        a = self.make(True, [(0, 0)])
        b = self.make(True, [(1, 0)])
        everything = {(x, z) for x in range(-40, 41) for z in range(-40, 41)}
        self.check(a, b, everything, {(1, 0)})

    def test_subtract_inverted_keeps_only_common_holes_in_finite_input(self):
        a = self.make(False, [(-1, 0), (2, 1), (32, 1)])
        b = self.make(True, [(-1, 0), (2, 1), (33, 1)])
        a.subtract(b)
        self.assertFalse(a.inverted)
        self.assertEqual(set(a), {(-1, 0), (2, 1)})

    def test_merge_and_subtract_mutate_in_place(self):
        a = Selection()
        a.add_chunk(0, 0)
        b = Selection()
        b.add_chunk(1, 1)
        a.merge(b)
        self.assertEqual(a.count(), 2)
        a.subtract(b)
        self.assertEqual(list(a), [(0, 0)])

    def test_invert_is_effective_complement(self):
        s = Selection()
        s.add_chunk(0, 0)
        s.invert()
        self.assertTrue(s.inverted)
        self.assertFalse(s.is_chunk_selected(0, 0))
        self.assertTrue(s.is_chunk_selected(1, 1))
        s.invert()
        self.assertTrue(s.is_chunk_selected(0, 0))
        self.assertFalse(s.is_chunk_selected(1, 1))

    def test_inverted_selection_returns_copy(self):
        s = Selection()
        s.add_chunk(0, 0)
        inv = s.inverted_selection()
        self.assertTrue(inv.inverted)
        self.assertFalse(s.inverted)
        inv.add_chunk(2, 2)
        self.assertFalse(s.is_chunk_selected(2, 2))


class SelectionPersistenceTests(unittest.TestCase):
    def test_dump_load_roundtrip(self):
        s = Selection()
        for chunk in ((0, 0), (1, 1), (-33, 7), (1000, -1000)):
            s.add_chunk(*chunk)
        back = Selection.load(s.dump())
        self.assertFalse(back.inverted)
        self.assertEqual(list(back), list(s))
        self.assertEqual(back.count(), s.count())

    def test_dump_skips_empty_regions(self):
        s = Selection()
        s.add_chunk(0, 0)
        s.remove_chunk(0, 0)
        self.assertEqual(s.dump()["regions"], {})

    def test_inverted_roundtrip(self):
        s = Selection(inverted=True)
        s.add_chunk(3, 3)
        back = Selection.load(s.dump())
        self.assertTrue(back.inverted)
        self.assertFalse(back.is_chunk_selected(3, 3))
        self.assertTrue(back.is_chunk_selected(4, 4))

    def test_file_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "selection.json"
            s = Selection()
            s.add_chunk(1, 2)
            s.save(path)
            back = Selection.load_file(path)
            self.assertEqual(list(back), [(1, 2)])

    def test_rejects_unknown_version(self):
        with self.assertRaises(ValueError):
            Selection.load({"version": 99, "regions": {}})

    def test_from_chunks(self):
        s = Selection.from_chunks([(1, 1), (2, 2)])
        self.assertEqual(s.count(), 2)
        self.assertTrue(s.is_chunk_selected(2, 2))

    def test_copy_is_independent(self):
        s = Selection()
        s.add_chunk(0, 0)
        c = s.copy()
        c.add_chunk(1, 1)
        self.assertFalse(s.is_chunk_selected(1, 1))


if __name__ == "__main__":
    unittest.main()
