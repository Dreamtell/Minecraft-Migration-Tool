"""交互切层必须与原地图逐列一致，跨高度不重复解析 NBT。"""
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_mca_maprender import packed_section, biome_compound
from test_mca_scan import modern_chunk, write_region
from core.mca import maprender, Region
from core.mca.height_render import HeightCache


class HeightTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "region" / "r.-1.0.mca"
        self.cancel = threading.Event()
        self.cache = HeightCache()
        self.nbt = modern_chunk(-32, 0)
        self.nbt["sections"].clear()
        palette = ["minecraft:air", "minecraft:stone", "minecraft:water",
                   ("minecraft:oak_stairs", {"waterlogged": "true"}),
                   "minecraft:oak_leaves", "minecraft:grass_block"]
        rng = np.random.default_rng(927)
        for y in (-2, -1, 0, 2):
            blocks = {(int(x), int(h), int(z)): int(v)
                      for x, h, z, v in rng.integers([0, 0, 0, 1], [16, 16, 16, 6], (500, 4))}
            biomes = biome_compound(["minecraft:swamp", "minecraft:plains"], [0, 1] * 32)
            self.nbt["sections"].append(packed_section(y, palette, blocks, biomes))
        write_region(self.path, {0: self.nbt, 1023: modern_chunk(-1, 31)})

    def test_surface_water_layer_and_caves_match_reference(self):
        region = Region.open(self.path)
        data = self.cache.get(self.path, self.cancel)
        self.assertFalse(data.failures)
        for height in (-33, -32, -17, -1, 0, 12, 31, 42, 319, 2047):
            for layer, caves in ((False, False), (True, False), (False, True)):
                with self.subTest(height=height, layer=layer, caves=caves):
                    ref = maprender.new_buffers()
                    for index in region.indices():
                        maprender.render_chunk(region.get_chunk(index), *region.chunk_coords(index),
                                               ref, height=height, layer_only=layer, caves=caves)
                    actual = data.render(height, layer, caves, self.cancel)
                    if not ref.touched.any():
                        self.assertIsNone(actual)
                        continue
                    for name in ("color", "terrain_h", "water_h", "water_rgb", "touched"):
                        np.testing.assert_array_equal(getattr(actual, name), getattr(ref, name))

    def test_only_current_zoom_is_rendered_and_no_repeat_reads(self):
        data = self.cache.get(self.path, self.cancel)
        with patch.object(Region, "get_chunk", side_effect=AssertionError("重复解压")), \
                patch.object(maprender, "write_region_cache", side_effect=AssertionError("写盘")):
            for zoom in (1, 2, 4, 8, 16):
                results = []
                self.cache.render(self.root, [(-1, 0)], 7, False, False,
                                  zoom, self.cancel, results.append)
                self.assertEqual(len(results), 1)
                self.assertFalse(results[0]["failures"])
                ref = data.render(7, False, False, self.cancel)
                maprender.compose_region(ref)
                expected = (maprender.header_pixels(data.indices) if zoom == 16
                            else maprender.lod_pixels(ref, zoom))
                np.testing.assert_array_equal(results[0]["pixels"], expected)

    def test_cancel_budget_and_file_change(self):
        self.cancel.set()
        self.assertIsNone(self.cache.get(self.path, self.cancel))
        self.assertFalse(self.cache.regions)
        self.cancel.clear()
        before = self.cache.get(self.path, self.cancel)
        write_region(self.path, {1: modern_chunk(-31, 0)})
        after = self.cache.get(self.path, self.cancel)
        self.assertIsNot(before, after)
        self.assertEqual(self.cache.used, after.size)
        small = HeightCache(max_bytes=1)
        self.assertIsNotNone(small.get(self.path, self.cancel))
        self.assertFalse(small.regions)

    def test_bad_region_does_not_block_next_tile(self):
        self.path.write_bytes(b"bad")
        write_region(self.path.with_name("r.0.0.mca"), {0: modern_chunk(0, 0)})
        results = []
        self.cache.render(self.root, [(-1, 0), (0, 0)], 7, False, False, 1,
                          self.cancel, results.append)
        self.assertEqual(results[0]["failures"], 1)
        self.assertEqual(results[1]["rendered"], [(0, 0)])

    def test_uniform_sections_keep_all_columns(self):
        path = self.path.with_name("r.0.0.mca")
        write_region(path, {0: modern_chunk(0, 0), 1: modern_chunk(1, 0)})
        data = self.cache.get(path, self.cancel)
        self.assertEqual(data.render(9, False, False, self.cancel).touched.sum(), 512)
        self.assertEqual(data.render(9, True, False, self.cancel).touched.sum(), 512)


if __name__ == "__main__":
    unittest.main()
