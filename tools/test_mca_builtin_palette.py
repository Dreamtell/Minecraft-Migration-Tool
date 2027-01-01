"""发行模组色表。验证维护者合并、独立世界、外部覆盖和缓存更新。"""

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import build_mca_palette as builder
from core.mca import color_table, maprender, pack_palette, scan, terrain
from core.mca.height_render import HeightCache
from test_mca_pack_integration import BLOCK, BLUE, RED, pack
from test_mca_scan import modern_chunk, write_region


class BuiltinTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.output = self.root / "mod_colors_1_20.json"
        self.world = self.root / "独立存档"
        self.world.mkdir()
        self.cache = self.root / "cache"
        self.enterContext(patch.object(terrain, "_palette", None))
        color_table.bundled.cache_clear()
        self.addCleanup(color_table.bundled.cache_clear)

    def capture(self, colors, file="mct-colors.json", version="1.20.1"):
        path = self.root / file
        path.write_text(json.dumps({"format": 1, "minecraft": version, "colors": colors,
                                    "unrelated": "discard-this"}), encoding="utf-8")
        return path

    def use_test_table(self):
        self.enterContext(patch.object(color_table, "BUILTIN", self.output))
        color_table.bundled.cache_clear()

    def test_cumulative_import_is_deterministic_and_preserves_vanilla(self):
        first = self.capture({BLOCK: "#123456", "abc:ink": "#000000", "minecraft:grass_block": "#010101"})
        second = self.capture({BLOCK: {"default": "#888888", "states": {
            "waterlogged=false,axis=x": "#112233"}}, "xyz:stone": "#FF0000"}, "second.json")
        args = (self.output, [first, second])
        self.assertEqual(builder.build(*args, dry_run=True)["total"], 3)
        self.assertFalse(self.output.exists())
        self.assertEqual(builder.build(*args),
                         dict(total=3, namespaces=2, added=3, updated=0, states=1))
        original = self.output.read_bytes()
        self.assertNotIn(b"discard-this", original)
        self.assertNotIn(b"minecraft:", original)
        self.assertIn(b"axis=x,waterlogged=false", original)
        with patch.object(builder, "_replace", side_effect=AssertionError):
            self.assertEqual(builder.build(*args)["updated"], 0)
        self.assertEqual(self.output.read_bytes(), original)
        self.use_test_table()
        palette = terrain.load_palette()
        self.assertEqual(palette.block_color("abc:ink"), 0)
        self.assertEqual(palette.block_color(BLOCK), 0x888888)
        self.assertEqual(palette.block_color(BLOCK, {"waterlogged": "false", "axis": "x"}), 0x112233)
        self.assertEqual(palette.block_color("minecraft:grass_block"), 0x536C33)
        self.assertEqual(palette.block_color("minecraft:water"), 0x2B519C)
        self.assertIsNone(palette.block_color("minecraft:air"))

    def test_invalid_input_or_failed_write_leaves_published_table_intact(self):
        first = self.capture({BLOCK: "#234567"})
        builder.build(self.output, [first])
        original = self.output.read_bytes()
        good = self.capture({"xyz:new": "#333333"})
        for bad in [self.capture({BLOCK: "#invalid"}, "bad.json"),
                    self.capture({BLOCK: "#123456"}, "version.json", "1.21"),
                    self.capture({BLOCK: {"default": "#333333", "states": {
                        "a=1,a=2": "#123456"}}}, "state.json")]:
            with self.assertRaises(ValueError):
                builder.build(self.output, [good, bad])
            self.assertEqual(self.output.read_bytes(), original)
        with patch.object(builder.os, "replace", side_effect=OSError):
            with self.assertRaises(OSError):
                builder.build(self.output, [good])
        self.assertEqual(self.output.read_bytes(), original)
        with patch.object(color_table, "MAX_COLORS", 1):
            with self.assertRaises(ValueError):
                builder.build(self.output, [good])
        self.assertEqual(self.output.read_bytes(), original)

    def test_jar_samples_only_fill_gaps_and_do_not_load_resource_packs(self):
        mods = self.root / "mods"
        jar = mods / "ruby.jar"
        pack(jar, RED)
        with ZipFile(jar, "a") as out:
            out.writestr("assets/minecraft/blockstates/stone.json",
                         '{"variants":{"":{"model":"abc:block/planks_model"}}}')
            out.writestr("assets/abc/blockstates/unknown.json",
                         '{"variants":{"":{"model":"abc:block/missing"}}}')
        pack(self.root / "resourcepacks" / "custom.zip", BLUE, texture_only=True)
        (self.root / "options.txt").write_text('resourcePacks:["file/custom.zip"]', encoding="utf-8")
        self.assertEqual(builder.build(self.output, [], mods=[mods])["total"], 1)
        self.use_test_table()
        self.assertEqual(color_table.bundled().colors, {BLOCK: RED})
        captured = self.capture({BLOCK: "#123456"})
        self.assertEqual(builder.build(self.output, [captured])["updated"], 1)
        self.assertEqual(builder.build(self.output, [], mods=[mods])["updated"], 0)
        color_table.bundled.cache_clear()
        self.assertEqual(color_table.bundled().colors, {BLOCK: 0x123456})

    def test_only_offline_texture_gets_biome_tint(self):
        with patch("mca_texture_samples.sample_textures", return_value={BLOCK: (0x939393, terrain.GRASS_TINT)}):
            builder.build(self.output, [], mods=[self.root])
        self.use_test_table()
        self.assertEqual(terrain.load_palette().block_color(BLOCK), 0x536C33)
        builder.build(self.output, [self.capture({BLOCK: "#939393"})])
        color_table.bundled.cache_clear()
        self.assertEqual(color_table.bundled().tints, {})
        palette = terrain.load_palette(pack_palette.PalettePlan())
        self.assertEqual(palette.block_color(BLOCK, biome="minecraft:swamp"), 0x939393)

    def test_external_sources_win_and_damaged_bundle_does_not_break_vanilla(self):
        builder.build(self.output, [self.capture({BLOCK: "#111111"})])
        self.use_test_table()

        def palette():
            plan = pack_palette.prepare_palette(self.world, cache_dir=self.cache)
            colors = terrain.load_palette(plan)
            self.addCleanup(colors.close)
            return colors

        self.assertEqual(palette().block_color(BLOCK), 0x111111)
        pack(self.world / "resources.zip", RED)
        self.assertEqual(palette().block_color(BLOCK), RED)
        self.capture({BLOCK: "#222222"}, "独立存档/mct-colors.json")
        self.assertEqual(palette().block_color(BLOCK), 0x222222)
        self.output.write_bytes(b"{")
        color_table.bundled.cache_clear()
        self.assertFalse(color_table.bundled().colors)
        self.assertEqual(terrain.load_palette().block_color("minecraft:stone"), 0x7D7D7D)
        self.assertEqual(palette().block_color(BLOCK), 0x222222)

    def test_updated_bundle_invalidates_tiles_and_height_cache(self):
        self.use_test_table()
        region = self.world / "region" / "r.0.0.mca"
        write_region(region, {0: modern_chunk(0, 0, BLOCK)})
        original = region.read_bytes()
        heights = HeightCache()
        keys = set()
        for rgb in (RED, BLUE):
            builder.build(self.output, [self.capture({BLOCK: f"#{rgb:06X}"})])
            color_table.bundled.cache_clear()  # 模拟安装新版后重新启动
            result = scan.render_regions(self.world, [(0, 0)], cache_dir=self.cache,
                                         render_height=7, render_layer_only=True, workers=1)
            self.assertTrue(result["ok"], result.get("error"))
            key = result["key"]
            self.assertEqual(key, maprender.render_key(7, True))
            keys.add(key)
            pixels = maprender.load_region_tile(self.cache, self.world, 0, 0, 1, key=key)
            self.assertEqual(int(pixels[8, 8]), 0xFF000000 | rgb)
            tiles = []
            heights.render(self.world, [(0, 0)], 7, True, False, 1, threading.Event(), tiles.append)
            self.assertEqual(tiles[0]["key"], key)
            self.assertEqual(int(tiles[0]["pixels"][8, 8]), 0xFF000000 | rgb)
        self.assertEqual(len(keys), 2)
        self.assertEqual(region.read_bytes(), original)

    def test_distributed_table_reaches_worker_processes_without_external_files(self):
        table = color_table.bundled()
        self.assertTrue(table.colors)
        self.assertFalse(any(key.startswith("minecraft:") for key in table.colors))
        name = "create:brass_block"
        rgb = table.resolve(name, ())[0]
        self.assertNotEqual(rgb, terrain.MISSING_COLOR)
        for x in (0, 1):
            write_region(self.world / "region" / f"r.{x}.0.mca", {0: modern_chunk(32 * x, 0, name)})
        result = scan.scan_dimension(self.world, workers=2, terrain=True, cache_dir=self.cache)
        self.assertTrue(result["ok"], result.get("error"))
        for x in (0, 1):
            self.assertEqual(result["terrain"][f"{x},0"][:4], (0xFF000000 | rgb).to_bytes(4, "little"))


if __name__ == "__main__":
    unittest.main()
