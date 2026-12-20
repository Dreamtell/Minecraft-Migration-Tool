# -*- coding: utf-8 -*-
"""core/mca/terrain.py：1.20 方块颜色表与区块地表取色。

run: python tools/test_mca_terrain.py
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

import numpy as np                              # noqa: E402
from nbtlib import tag                          # noqa: E402

from core.mca import terrain                    # noqa: E402


def packed_section(y, palette, blocks):
    """blocks: {(x, y_local, z): palette_index} -> 1.20 section。

    4 bits/entry，256 个 long，索引 = y*256 + z*16 + x（和 Java 版一致）。
    """
    data = np.zeros(256, dtype=np.int64)
    for (x, local_y, z), value in blocks.items():
        index = local_y * 256 + z * 16 + x
        data[index // 16] |= np.int64(value) << ((index % 16) * 4)
    return tag.Compound({
        "Y": tag.Byte(y),
        "block_states": tag.Compound({
            "palette": tag.List[tag.Compound](
                [tag.Compound({"Name": tag.String(name)}) for name in palette]),
            "data": tag.LongArray(data),
        }),
    })


def uniform_section(y, name):
    return tag.Compound({
        "Y": tag.Byte(y),
        "block_states": tag.Compound({
            "palette": tag.List[tag.Compound](
                [tag.Compound({"Name": tag.String(name)})]),
        }),
    })


def chunk(sections, *, legacy=False):
    root = tag.Compound({
        "DataVersion": tag.Int(3465),
        "xPos": tag.Int(0), "zPos": tag.Int(0), "yPos": tag.Int(-4),
        "sections": tag.List[tag.Compound](sections),
    })
    if legacy:
        return tag.Compound({"DataVersion": tag.Int(2586), "Level": root,
                             "sections": tag.List[tag.Compound]([])})
    return root


class PaletteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.palette = terrain.load_palette()

    def test_table_is_shipped(self):
        self.assertIsNotNone(self.palette, "core/mca/data 下的颜色表没读出来")

    def test_plain_block_colors(self):
        self.assertEqual(self.palette.block_color("minecraft:stone"), 0x7D7D7D)
        self.assertEqual(self.palette.block_color("minecraft:dirt_path"), 0x947941)

    def test_tinted_blocks_use_plains_tint(self):
        # 草方块：0x939393 × 平原草色 0x91bd59 >> 8
        self.assertEqual(self.palette.block_color("minecraft:grass_block"), 0x536C33)
        self.assertEqual(self.palette.block_color("minecraft:water"), 0x2B519C)

    def test_transparent_has_no_color(self):
        for name in ("minecraft:air", "minecraft:cave_air", "minecraft:barrier"):
            self.assertIsNone(self.palette.block_color(name), name)

    def test_unknown_block_falls_back_to_white(self):
        # 与 MCA Selector 的 MISSING_COLOR 一致：表外方块是纯白，不是灰
        self.assertEqual(self.palette.block_color("mod:not_in_table"), 0xFFFFFF)

    def test_state_bitset_matches_java_base64(self):
        # 树叶的 persistent/distance/waterlogged 都会占位，键应能查回同一个颜色
        color = self.palette.block_color("minecraft:oak_leaves", {
            "persistent": "false", "distance": "7", "waterlogged": "false"})
        self.assertEqual(color, 0x42601A)


class ChunkColorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.palette = terrain.load_palette()

    def test_top_opaque_block_wins(self):
        samples = ((8, 8), (4, 4), (12, 4), (4, 12), (12, 12))
        nbt = chunk([
            uniform_section(-4, "minecraft:air"),
            packed_section(0, ["minecraft:air", "minecraft:stone",
                               "minecraft:grass_block"], {
                (x, 5, z): 2 for x, z in samples
            }),
        ])
        color = terrain.chunk_terrain_color(nbt, self.palette)
        self.assertIsNotNone(color)
        self.assertEqual(color, 0x536C33)                  # 草方块

    def test_uniform_section_shortcut(self):
        nbt = chunk([uniform_section(-4, "minecraft:stone")])
        self.assertEqual(terrain.chunk_terrain_color(nbt, self.palette), 0x7D7D7D)

    def test_air_sections_are_skipped(self):
        nbt = chunk([uniform_section(-4, "minecraft:stone"),
                     uniform_section(0, "minecraft:air")])
        self.assertEqual(terrain.chunk_terrain_color(nbt, self.palette), 0x7D7D7D)

    def test_legacy_level_sections_are_supported(self):
        nbt = chunk([uniform_section(0, "minecraft:dirt")], legacy=True)
        self.assertEqual(terrain.chunk_terrain_color(nbt, self.palette), 0x866043)

    def test_no_sections_returns_none(self):
        self.assertIsNone(terrain.chunk_terrain_color(tag.Compound({}), self.palette))

    def test_region_bytes_are_argb_little_endian(self):
        raw = terrain.region_color_bytes({0: 0x336699, 33: 0x010203})
        values = np.frombuffer(raw, dtype="<u4")
        self.assertEqual(int(values[0]), 0xFF336699)
        self.assertEqual(int(values[33]), 0xFF010203)
        self.assertEqual(int(values[1]), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
