# -*- coding: utf-8 -*-
"""core/mca/maprender.py：1 方块 = 1 像素的地图渲染。

run: python tools/test_mca_maprender.py
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

import numpy as np                              # noqa: E402
import nbtlib                                   # noqa: E402
from nbtlib import tag                          # noqa: E402

from core.mca import maprender, nbtio, terrain  # noqa: E402


def _entry(name, properties=None):
    data = {"Name": tag.String(name)}
    if properties:
        data["Properties"] = tag.Compound(
            {key: tag.String(str(value)) for key, value in properties.items()})
    return tag.Compound(data)


def packed_section(y, palette, blocks, biomes=None):
    """palette: [name | (name, props)]；blocks: {(x, local_y, z): index}。"""
    entries = [_entry(item) if isinstance(item, str) else _entry(*item)
               for item in palette]
    states = {
        "palette": tag.List[tag.Compound](entries),
        "data": tag.LongArray(_pack(blocks)),
    }
    compound = {"Y": tag.Byte(y), "block_states": tag.Compound(states)}
    if biomes is not None:
        compound["biomes"] = biomes
    return tag.Compound(compound)


def _pack(blocks):
    data = np.zeros(256, dtype=np.int64)
    for (x, local_y, z), value in blocks.items():
        index = local_y * 256 + z * 16 + x
        data[index // 16] |= np.int64(value) << ((index % 16) * 4)
    return data


def _byte_array(words):
    """5009 的 NBT ByteArray 以大端序保存 long，包括最高位为 1 的字节。"""
    return tag.ByteArray(np.asarray(words, dtype=">i8").view(np.int8))


def biome_compound(names, values=None):
    data = {}
    if values is not None:
        # 每个 long 留出不足一个索引的尾部空间。
        bits = max(1, (len(names) - 1).bit_length())
        per = 64 // bits
        words = np.zeros((64 + per - 1) // per, dtype=np.int64)
        for index, value in enumerate(values):
            words[index // (64 // bits)] |= np.int64(value) << (
                (index % (64 // bits)) * bits)
        data["data"] = tag.LongArray(words)
    return tag.Compound({
        "palette": tag.List[tag.String]([tag.String(name) for name in names]),
        **data,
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


def flat(name="minecraft:stone", y=4, local=0, x=0, z=0, biomes=None, props=None):
    entry = (name, props) if props else name
    return chunk([packed_section(y, ["minecraft:air", entry],
                                 {(x, local, z): 1}, biomes=biomes)])


def plateau(name="minecraft:stone", y=4):
    """整块 16×16 同高，用于测试内部像素的明暗。"""
    return chunk([packed_section(
        y, ["minecraft:air", name],
        {(x, 0, z): 1 for x in range(16) for z in range(16)})])


class ColorTests(unittest.TestCase):
    def render(self, nbt, chunk_x=0, chunk_z=0):
        bufs = maprender.new_buffers()
        written = maprender.render_chunk(nbt, chunk_x, chunk_z, bufs)
        return bufs, written

    def test_flat_stone_is_one_pixel_per_block(self):
        bufs, written = self.render(flat("minecraft:stone", y=4, local=0))
        self.assertEqual(written, 1)
        self.assertEqual(int(bufs.color[0, 0]), 0xFF7D7D7D)
        self.assertTrue(bool(bufs.touched[0, 0]))
        self.assertFalse(bool(bufs.touched[0, 1]))

    def test_grass_uses_plains_tint(self):
        bufs, _ = self.render(flat("minecraft:grass_block"))
        self.assertEqual(int(bufs.color[0, 0]), 0xFF536C33)

    def test_grass_uses_swamp_biome_tint(self):
        nbt = chunk([packed_section(
            4, ["minecraft:air", "minecraft:grass_block"], {(0, 0, 0): 1},
            biomes=biome_compound(["minecraft:swamp"]))])
        bufs, _ = self.render(nbt)
        self.assertEqual(int(bufs.color[0, 0]), 0xFF3C702C)

    def test_leaves_use_jungle_tint(self):
        nbt = chunk([packed_section(
            4, ["minecraft:air", ("minecraft:oak_leaves", {"distance": "7"})],
            {(0, 0, 0): 1},
            biomes=biome_compound(["minecraft:jungle"]))])
        bufs, _ = self.render(nbt)
        self.assertEqual(int(bufs.color[0, 0]), 0xFF1B6906)

    def test_unknown_block_is_white(self):
        bufs, _ = self.render(flat("mod:not_in_table"))
        self.assertEqual(int(bufs.color[0, 0]), 0xFFFFFFFF)

    def test_chunk_coordinates_place_pixels(self):
        bufs, _ = self.render(flat("minecraft:stone", y=0, local=3, x=1, z=1),
                              chunk_x=33, chunk_z=2)
        # 区块 (33,2) -> 区域 (1,0)，区域内偏移 (16,32)
        self.assertEqual(int(bufs.color[32 + 1, 16 + 1]), 0xFF7D7D7D)
        self.assertEqual(int(bufs.color[0, 0]), 0)

    def test_empty_chunk_writes_nothing(self):
        nbt = chunk([packed_section(4, ["minecraft:air"], {})])
        bufs, written = self.render(nbt)
        self.assertEqual(written, 0)
        self.assertFalse(bufs.touched.any())
        self.assertFalse(bufs.color.any())

    def test_legacy_level_sections(self):
        bufs, _ = self.render(chunk(
            [packed_section(0, ["minecraft:air", "minecraft:dirt"],
                            {(0, 0, 0): 1})], legacy=True))
        self.assertEqual(int(bufs.color[0, 0]), 0xFF866043)

    def test_top_section_wins(self):
        nbt = chunk([
            packed_section(4, ["minecraft:air", "minecraft:stone"], {(0, 0, 0): 1}),
            packed_section(5, ["minecraft:air", "minecraft:dirt"], {(0, 0, 0): 1}),
        ])
        bufs, _ = self.render(nbt)
        self.assertEqual(int(bufs.color[0, 0]), 0xFF866043)

    def test_water_tracks_surface_and_bottom(self):
        nbt = chunk([
            packed_section(3, ["minecraft:air", "minecraft:sand"], {(0, 6, 0): 1}),
            packed_section(4, ["minecraft:air", "minecraft:water"], {(0, 0, 0): 1}),
        ])
        bufs, _ = self.render(nbt)
        self.assertEqual(int(bufs.color[0, 0]), 0xFF2B519C)       # 水面像素
        self.assertEqual(int(bufs.terrain_h[0, 0]), 54)           # 水底
        self.assertEqual(int(bufs.water_h[0, 0]), 64)             # 水面
        self.assertEqual(int(bufs.water_rgb[0, 0]), 0xFFDBCFA3)   # 沙

    def test_waterlogged_block_is_water_surface(self):
        nbt = chunk([packed_section(
            4, ["minecraft:air", ("minecraft:stone", {"waterlogged": "true"})],
            {(0, 0, 0): 1})])
        bufs, _ = self.render(nbt)
        self.assertEqual(int(bufs.color[0, 0]), 0xFF2B519C)
        self.assertEqual(int(bufs.terrain_h[0, 0]), 63)
        self.assertEqual(int(bufs.water_h[0, 0]), 64)
        self.assertEqual(int(bufs.water_rgb[0, 0]), 0xFF7D7D7D)

    def test_byte_palette_colours_and_biome_tint(self):
        biomes = biome_compound(["minecraft:plains", "minecraft:swamp"])
        biomes["data"] = _byte_array([1])
        section = packed_section(4, ["minecraft:air", "minecraft:grass_block"],
                                 {(0, 0, 0): 1, (8, 0, 8): 1}, biomes)
        states = section["block_states"]
        states["data"] = _byte_array(states["data"])
        states["palette"] = tag.List[tag.Compound]([
            tag.Compound({"": tag.String("minecraft:air")}),
            tag.Compound({"id": tag.String("minecraft:grass_block")}),
        ])
        nbt = chunk([section])
        nbt["DataVersion"] = tag.Int(5009)
        nbt = nbtio.parse_nbt(nbtio.serialize_nbt(nbtlib.File(nbt)))
        bufs, count = self.render(nbt)
        self.assertEqual(count, 2)
        self.assertEqual(int(bufs.color[0, 0]), 0xFF3C702C)  # 沼泽
        self.assertEqual(int(bufs.color[8, 8]), 0xFF536C33)  # 平原
        self.assertEqual(terrain.chunk_terrain_color(nbt), 0x536C33)

    def test_lowercase_properties_and_empty_id_key(self):
        nbt = flat()
        nbt["DataVersion"] = tag.Int(5009)
        states = nbt["sections"][0]["block_states"]
        states["palette"][1] = tag.Compound({
            "": tag.String("minecraft:stone"),
            "properties": tag.Compound({"waterlogged": tag.String("true")}),
        })
        states["data"] = _byte_array(states["data"])
        bufs, _ = self.render(nbt)
        self.assertEqual(int(bufs.color[0, 0]), 0xFF2B519C)
        self.assertEqual(int(bufs.water_rgb[0, 0]), 0xFF7D7D7D)

    def test_bad_byte_arrays_are_isolated(self):
        good = packed_section(4, ["minecraft:air", "minecraft:grass_block"],
                              {(8, 0, 8): 1}, biome_compound(["minecraft:swamp"]))
        good["biomes"]["data"] = tag.ByteArray([1, 2, 3])
        bad = packed_section(5, ["minecraft:air", "minecraft:dirt"], {})
        nbt = chunk([bad, good])
        nbt["DataVersion"] = tag.Int(5009)
        for length in (0, 8, 2040, 2047, 2049, 2056):
            with self.subTest(length=length):
                bad["block_states"]["data"] = tag.ByteArray(np.zeros(length, dtype=np.int8))
                bufs, count = self.render(nbt)
                self.assertEqual(count, 1)
                self.assertEqual(int(bufs.color[8, 8]), 0xFF536C33)
                self.assertEqual(terrain.chunk_terrain_color(nbt), 0x536C33)


class ShadeTests(unittest.TestCase):
    def shade(self, nbt):
        bufs = maprender.new_buffers()
        maprender.render_chunk(nbt, 0, 0, bufs)
        maprender.compose_region(bufs)
        return bufs

    def test_altitude_shading_matches_java(self):
        # 16×16 全铺，取内部像素，避免区域边界的高度 0 参与坡度
        self.assertEqual(int(self.shade(plateau(y=4)).color[8, 8]), 0xFF7D7D7D)
        self.assertEqual(int(self.shade(plateau(y=8)).color[8, 8]),
                         0xFF959595)       # y=128，+24
        self.assertEqual(int(self.shade(plateau(y=0)).color[8, 8]),
                         0xFF656565)       # y=0，-24

    def test_water_depth_blend(self):
        nbt = chunk([
            packed_section(3, ["minecraft:air", "minecraft:sand"], {(0, 6, 0): 1}),
            packed_section(4, ["minecraft:air", "minecraft:water"], {(0, 0, 0): 1}),
        ])
        bufs = self.shade(nbt)
        self.assertEqual(int(bufs.color[0, 0]), 0xFF6D809E)       # depth=10
        self.assertEqual(int(bufs.raw_color[0, 0]), 0xFF2B519C)

    def test_flat_land_is_not_shaded(self):
        nbt = chunk([packed_section(
            4, ["minecraft:air", "minecraft:stone"],
            {(x, 0, z): 1 for x in range(16) for z in range(16)})])
        bufs = maprender.new_buffers()
        maprender.render_chunk(nbt, 0, 0, bufs)
        maprender.compose_region(bufs)
        self.assertEqual(int(bufs.color[0, 0]), 0xFF7D7D7D)


class LodTests(unittest.TestCase):
    def test_lod_samples_top_left_pixel(self):
        bufs = maprender.new_buffers()
        bufs.color[0, 0] = np.uint32(0xFF7D7D7D)
        bufs.color[1, 1] = np.uint32(0xFF866043)   # 不应被 zoom=2 采到
        bufs.terrain_h[:, :] = 64
        bufs.water_h[:, :] = 64
        lod = maprender.lod_pixels(bufs, 2)
        self.assertEqual(lod.shape, (256, 256))
        self.assertEqual(int(lod[0, 0]), 0xFF7D7D7D)
        self.assertEqual(int(lod[1, 1]), 0)

    def test_lod_resamples_height_for_shading(self):
        bufs = maprender.new_buffers()
        bufs.color[:, :] = np.uint32(0xFF7D7D7D)
        bufs.terrain_h[:, :] = 64
        bufs.water_h[:, :] = 64
        bufs.terrain_h[64, 64] = 72           # zoom=2 后成为 (32,32)，只影响海拔
        bufs.water_h[64, 64] = 72
        lod = maprender.lod_pixels(bufs, 2)
        self.assertEqual(int(lod[32, 30]), 0xFF7D7D7D)
        self.assertEqual(int(lod[32, 32]), 0xFF808080)   # (72-64)*12/256*8≈3


class CacheTests(unittest.TestCase):
    def test_cache_roundtrip_writes_four_zooms(self):
        bufs = maprender.new_buffers()
        # 4×4 个区块铺满，让采样点 (264,264) 四周都有地形
        for chunk_x in range(16, 20):
            for chunk_z in range(16, 20):
                maprender.render_chunk(plateau(), chunk_x, chunk_z, bufs)
        maprender.compose_region(bufs)
        with tempfile.TemporaryDirectory() as temp:
            dim = Path(temp) / "world" / "region"
            dim.mkdir(parents=True)
            region = dim / "r.0.0.mca"
            region.write_bytes(b"")
            paths = maprender.write_region_cache(
                Path(temp) / "cache", Path(temp) / "world", 0, 0, region, bufs,
                indices=range(16))
            self.assertEqual(len(paths), 5)
            for zoom in (1, 2, 4, 8):
                tile = maprender.load_region_tile(
                    Path(temp) / "cache", Path(temp) / "world", 0, 0, zoom)
                self.assertIsNotNone(tile, zoom)
                self.assertEqual(tile.shape, (512 // zoom, 512 // zoom))
                # 区块内部 (264,264)，四周同高，不应有坡度明暗
                self.assertEqual(int(tile[264 // zoom, 264 // zoom]), 0xFF7D7D7D)
            header = maprender.load_region_tile(
                Path(temp) / "cache", Path(temp) / "world", 0, 0, 16)
            self.assertEqual(header.shape, (32, 32))
            self.assertEqual(int(header[0, 0]), maprender.HEADER_COLOR)
            self.assertEqual(int(header[0, 16]), 0)        # 只登记了 0..15

    def test_header_pixels_map_chunk_index(self):
        header = maprender.header_pixels([0, 33, 1023, 1024, -1])
        self.assertEqual(int(header[0, 0]), maprender.HEADER_COLOR)
        self.assertEqual(int(header[1, 1]), maprender.HEADER_COLOR)   # 33 -> (1,1)
        self.assertEqual(int(header[31, 31]), maprender.HEADER_COLOR)
        self.assertEqual(int(header[0, 1]), 0)                        # 越界不写
        self.assertEqual(int(header.reshape(-1).astype(bool).sum()), 3)

    def test_missing_cache_returns_none(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assertIsNone(maprender.load_region_tile(
                Path(temp), Path(temp) / "world", 0, 0, 1))

    def test_invalid_zoom_returns_none(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assertIsNone(maprender.load_region_tile(
                Path(temp), Path(temp) / "world", 0, 0, 3))


class UnpackTests(unittest.TestCase):
    @staticmethod
    def _packed_longs(values, bits):
        """Java 1.16+：每个 long 只放 64//bits 个索引，绝不跨 long。"""
        per_long = 64 // bits
        words = np.zeros((len(values) + per_long - 1) // per_long, dtype=np.int64)
        for index, value in enumerate(values):
            words[index // per_long] |= np.int64(value) << ((index % per_long) * bits)
        return words

    @staticmethod
    def _continuous_longs(values, bits):
        """Java 1.13–1.15：连续位流，索引可以跨 long。"""
        bits_list = []
        for value in values:
            bits_list.extend((int(value) >> bit) & 1 for bit in range(bits))
        words = np.zeros((len(bits_list) + 63) // 64, dtype=np.int64)
        for position, bit in enumerate(bits_list):
            words[position // 64] |= np.int64(bit) << (position % 64)
        return words

    def _sample(self, bits):
        # 覆盖调色板边界值，且让 index 跨过 long 边界
        limit = (1 << bits) - 1
        return [(index * 7 + 3) % (limit + 1) for index in range(4096)]

    def test_padded_bits_5_6_7_do_not_cross_longs(self):
        for bits in (5, 6, 7):
            values = self._sample(bits)
            data = self._packed_longs(values, bits)
            got = maprender.unpack_indices(data, 4096, bits=bits)
            self.assertEqual(got.tolist(), values, "bits=%d" % bits)

    def test_signed_byte_array_matches_long_array(self):
        for bits in (4, 5, 6, 7, 8):
            with self.subTest(bits=bits):
                values = self._sample(bits)
                words = self._packed_longs(values, bits)
                data = _byte_array(words)
                self.assertTrue(np.any(np.asarray(data) < 0))
                self.assertEqual(maprender.unpack_indices(data, 4096).tolist(), values)
                self.assertEqual(maprender.unpack_indices(tag.LongArray(words), 4096).tolist(),
                                 values)

    def test_biome_byte_array_preserves_high_and_low_bits(self):
        biomes = biome_compound(["minecraft:plains", "minecraft:swamp"])
        biomes["data"] = tag.ByteArray([-128, 0, 0, 0, 0, 0, 0, 1])
        values = maprender._biome_volume({"biomes": biomes}).reshape(-1)
        self.assertEqual(np.flatnonzero(values == "minecraft:swamp").tolist(), [0, 63])

    def test_biome_three_and_four_bit_palettes_both_have_four_words(self):
        for size in (5, 9):
            names = ["test:biome_%d" % i for i in range(size)]
            expected = [i % size for i in range(64)]
            biomes = biome_compound(names, expected)
            self.assertEqual(len(biomes["data"]), 4)
            for data in (biomes["data"], _byte_array(biomes["data"])):
                biomes["data"] = data
                values = maprender._biome_volume({"biomes": biomes}).reshape(-1)
                self.assertEqual(values.tolist(), [names[i] for i in expected])

    def test_invalid_storage_type_or_incomplete_words(self):
        for data in (tag.IntArray(np.zeros(256, dtype=np.int32)),
                     tag.ByteArray([1]), tag.LongArray([0])):
            with self.assertRaises(ValueError):
                maprender.unpack_indices(data, 4096)

    def test_continuous_legacy_is_different_at_bit_5(self):
        """同样的 long 数组，用错布局解出来的值必须不同（防止回归到连续位流）。"""
        values = self._sample(5)
        data = self._packed_longs(values, 5)
        padded = maprender.unpack_indices(data, 4096, bits=5)
        legacy = maprender.unpack_indices(data, 4096, bits=5, legacy_continuous=True)
        self.assertNotEqual(padded.tolist(), legacy.tolist())

    def test_legacy_continuous_spans_longs(self):
        for bits in (5, 6, 7):
            values = self._sample(bits)
            data = self._continuous_longs(values, bits)
            got = maprender.unpack_indices(data, 4096, bits=bits,
                                           legacy_continuous=True)
            self.assertEqual(got.tolist(), values, "bits=%d" % bits)

    def test_legacy_map_and_thumbnail_share_continuous_layout(self):
        for bits in (5, 6, 7):
            with self.subTest(bits=bits):
                index = 1 << (bits - 1)
                names = [_entry("minecraft:air") for _ in range(index)]
                names.append(_entry("minecraft:stone"))
                values = [0] * 4096
                values[15 * 256 + 4 * 16 + 12] = index
                section = tag.Compound({
                    "Y": tag.Byte(0), "Palette": tag.List[tag.Compound](names),
                    "BlockStates": tag.LongArray(self._continuous_longs(values, bits)),
                })
                nbt = tag.Compound({
                    "DataVersion": tag.Int(2230),
                    "Level": tag.Compound({"Sections": tag.List[tag.Compound]([section])}),
                })
                bufs = maprender.new_buffers()
                self.assertEqual(maprender.render_chunk(nbt, 0, 0, bufs), 1)
                self.assertEqual(int(bufs.color[4, 12]), 0xFF7D7D7D)
                self.assertEqual(terrain.chunk_terrain_color(nbt), 0x7D7D7D)

    def test_four_bit_fast_path(self):
        data = np.zeros(256, dtype=np.int64)
        index = 5 * 256 + 3 * 16 + 2          # y=5,z=3,x=2 -> 值 9
        data[index // 16] |= np.int64(9) << ((index % 16) * 4)
        values = maprender.unpack_indices(data, 4096)
        self.assertEqual(int(values[index]), 9)
        self.assertEqual(values.shape, (4096,))

    def test_biome_position_matches_java_index(self):
        section = tag.Compound({"biomes": tag.Compound({
            "palette": tag.List[tag.String](
                [tag.String("minecraft:plains"), tag.String("minecraft:swamp")]),
            # 1 long = 1 bit：bit0=1（swamp），其余为 0（plains）
            "data": tag.LongArray(np.asarray([1], dtype=np.int64)),
        })})
        biomes = maprender._biome_volume(section)
        self.assertEqual(str(biomes[0, 0, 0]), "minecraft:swamp")
        self.assertEqual(str(biomes[1, 1, 1]), "minecraft:plains")


class RenderModeTests(unittest.TestCase):
    """Y 高度 / 仅此层 / 洞穴与 MCA Selector 的 drawChunk / drawLayer / drawCaves 对齐。"""

    def render(self, nbt, **kwargs):
        bufs = maprender.new_buffers()
        maprender.render_chunk(nbt, 0, 0, bufs, **kwargs)
        return bufs

    def test_height_caps_above_layer(self):
        nbt = flat("minecraft:stone", y=5, local=0)
        bufs = self.render(nbt, height=64)         # Y=64 < 方块所在 Y=80
        self.assertFalse(bool(bufs.touched[0, 0]))
        bufs = self.render(nbt, height=80)
        self.assertTrue(bool(bufs.touched[0, 0]))

    def test_layer_only_draws_one_layer(self):
        nbt = flat("minecraft:stone", y=4, local=0)
        bufs = self.render(nbt, height=64, layer_only=True)
        self.assertTrue(bool(bufs.touched[0, 0]))
        bufs = self.render(nbt, height=65, layer_only=True)   # 这一层是空气
        self.assertFalse(bool(bufs.touched[0, 0]))

    def test_layer_only_ignores_blocks_below(self):
        """仅此层不是“向下找”：下面再厚也不能替代切片高度。"""
        nbt = flat("minecraft:stone", y=4, local=0)
        bufs = self.render(nbt, height=68, layer_only=True)  # y=4*16+4，仍是空气
        self.assertFalse(bool(bufs.touched[0, 0]))

    def test_caves_skip_surface_block(self):
        nbt = chunk([
            packed_section(4, ["minecraft:air", "minecraft:dirt"], {(0, 0, 0): 1}),
            packed_section(3, ["minecraft:air", "minecraft:stone"], {(0, 0, 0): 1}),
        ])
        bufs = self.render(nbt, caves=True)
        self.assertTrue(bool(bufs.touched[0, 0]))
        self.assertEqual(int(bufs.terrain_h[0, 0]), 3 * 16)   # 画到下面的石头
        self.assertEqual(int(bufs.color[0, 0]), 0xFF7D7D7D)
        normal = self.render(nbt)
        self.assertEqual(int(normal.terrain_h[0, 0]), 4 * 16)  # 普通模式仍画地表

    def test_caves_wins_over_layer_only(self):
        nbt = chunk([
            packed_section(4, ["minecraft:air", "minecraft:dirt"], {(0, 0, 0): 1}),
            packed_section(3, ["minecraft:air", "minecraft:stone"], {(0, 0, 0): 1}),
        ])
        bufs = self.render(nbt, caves=True, layer_only=True, height=319)
        self.assertEqual(int(bufs.terrain_h[0, 0]), 3 * 16)

    def test_render_key_changes_with_every_option(self):
        keys = {
            maprender.render_key(319, False, False),
            maprender.render_key(318, False, False),
            maprender.render_key(319, True, False),
            maprender.render_key(319, False, True),
        }
        self.assertEqual(len(keys), 4)
        self.assertNotIn("v2_h319_t", keys)  # 旧版错误解码的 ByteArray 贴图不能复用

    def test_stops_after_all_columns_filled(self):
        """地表已经铺满、没有待找水底的列时，下面的 section 不必再解。"""
        from unittest import mock
        full = {(x, 0, z): 1 for x in range(16) for z in range(16)}
        nbt = chunk([
            packed_section(5, ["minecraft:air", "minecraft:stone"], full),
            packed_section(4, ["minecraft:air", "minecraft:dirt"], full),
        ])
        original = maprender._section_arrays
        calls = []

        def counting(*args, **kwargs):
            calls.append(1)
            return original(*args, **kwargs)

        with mock.patch.object(maprender, "_section_arrays", counting):
            bufs = self.render(nbt)
        self.assertEqual(len(calls), 1)
        self.assertEqual(int(bufs.terrain_h[0, 0]), 5 * 16)

    def test_air_only_section_skips_unpack_and_biomes(self):
        from unittest import mock
        air_section = tag.Compound({
            "Y": tag.Byte(4),
            "block_states": tag.Compound({
                "palette": tag.List[tag.Compound]([_entry("minecraft:air")]),
            }),
        })
        nbt = chunk([air_section])
        with mock.patch.object(maprender, "_biome_volume",
                               side_effect=AssertionError("不该为空气算群系")):
            bufs = self.render(nbt)
        self.assertFalse(bool(bufs.touched.any()))

    def test_tile_is_a_miss_after_region_file_changes(self):
        import os
        import tempfile
        base = tempfile.mkdtemp(prefix="mca-stamp-")
        root = Path(base)
        dim = root / "world"
        (dim / "region").mkdir(parents=True)
        region = dim / "region" / "r.0.0.mca"
        region.write_bytes(b"x" * 64)
        cache = root / "cache"
        bufs = self.render(flat())
        maprender.write_region_cache(cache, dim, 0, 0, region, bufs, key="k")
        self.assertIsNotNone(maprender.load_region_tile(
            cache, dim, 0, 0, 1, key="k", region_path=region))
        self.assertTrue(maprender.has_fresh_tile(
            cache, dim, 0, 0, 1, "k", region))
        region.write_bytes(b"x" * 128)                 # size 变了，stamp 必须变
        self.assertIsNone(maprender.load_region_tile(
            cache, dim, 0, 0, 1, key="k", region_path=region))
        self.assertFalse(maprender.has_fresh_tile(
            cache, dim, 0, 0, 1, "k", region))
        os.utime(region, ns=(1, 1))                    # mtime 变了也一样
        self.assertFalse(maprender.has_fresh_tile(
            cache, dim, 0, 0, 1, "k", region))

    def test_cache_is_isolated_per_render_key(self):
        import tempfile
        dim = tempfile.mkdtemp()
        bufs = self.render(flat())
        maprender.write_region_cache(tempfile.mkdtemp(), dim, 0, 0, "r.0.0.mca",
                                     bufs, key="v2_h319_t")
        cache = maprender.cache_dir()
        # 用真实的全局缓存目录做一次往返
        bufs = self.render(flat())
        maprender.write_region_cache(cache, dim, 0, 0, "r.0.0.mca", bufs,
                                     key="v2_h319_t")
        self.assertIsNotNone(maprender.load_region_tile(
            cache, dim, 0, 0, 1, key="v2_h319_t"))
        self.assertIsNone(maprender.load_region_tile(
            cache, dim, 0, 0, 1, key="v2_h319_l"))
        maprender.clear_region_cache(cache, dim, 0, 0, "v2_h319_t")
        self.assertIsNone(maprender.load_region_tile(
            cache, dim, 0, 0, 1, key="v2_h319_t"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
