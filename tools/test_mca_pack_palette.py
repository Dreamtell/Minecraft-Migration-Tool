"""Forge 客户端采色表、离线模型和独立存档的组合回归。"""

import json
import pickle
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from test_mca_pack_integration import BLOCK, RED, pack
from test_mca_scan import modern_chunk, write_region
from core.mca import maprender, pack_palette, scan, terrain


class PaletteTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.instance = self.root / "整合包"
        self.world = self.instance / "saves" / "测试"
        self.dim = self.world / "dimensions" / "mod" / "moon"
        self.dim.mkdir(parents=True)
        self.cache = self.root / "cache"

    def plan(self, **kwargs):
        return pack_palette.prepare_palette(self.dim, cache_dir=self.cache, **kwargs)

    def palette(self, **kwargs):
        colors = terrain.load_palette(self.plan(**kwargs))
        self.addCleanup(colors.close)
        return colors

    def table(self, directory, colors):
        path = directory / "mct-colors.json"
        path.write_text(json.dumps({"format": 1, "minecraft": "1.20.1", "colors": colors}),
                        encoding="utf-8")
        return path

    def test_state_order_default_black_and_no_double_tint(self):
        self.table(self.world, {
            "mct:wood": {"default": "#123ABC", "states": {"axis=x,waterlogged=false": "#FEDCBA"}},
            "minecraft:grass_block": "#12AB34", "mct:black": "#000000",
        })
        palette = self.palette()
        self.assertEqual(palette.block_color("mct:wood"), 0x123ABC)
        self.assertEqual(palette.block_color("mct:wood", {"axis": "z"}), 0x123ABC)
        self.assertEqual(palette.block_color("mct:wood", {"waterlogged": "false", "axis": "x"}),
                         0xFEDCBA)
        self.assertEqual(palette.block_color("mct:black"), 0)
        for biome in ("minecraft:swamp", "minecraft:desert"):
            self.assertEqual(palette.block_color("minecraft:grass_block", biome=biome), 0x12AB34)
        self.assertIsNone(palette.block_color("minecraft:air"))

    def test_manual_world_instance_and_texture_priority(self):
        pack(self.instance / "mods" / "ruby.jar", RED)
        self.table(self.instance, {BLOCK: "#010101"})
        self.assertEqual(self.palette().block_color(BLOCK), 0x010101)
        self.table(self.world, {BLOCK: "#020202"})
        self.assertEqual(self.palette().block_color(BLOCK), 0x020202)
        manual = self.table(self.root, {BLOCK: "#030303"})
        self.assertEqual(self.palette(table=manual).block_color(BLOCK), 0x030303)
        self.table(self.root, {"abc:other": "#123456"})
        self.assertEqual(self.palette(table=manual).block_color(BLOCK), RED)

    def test_broken_or_oversized_table_falls_back_without_partial_import(self):
        self.table(self.instance, {BLOCK: "#FFFFFF"})
        invalid = self.world / "mct-colors.json"
        for raw in ["{", "[]", '{"format":true,"colors":{"a:b":"#abcdef"}}',
                    '{"format":2,"colors":{"a:b":"#abcdef"}}',
                    '{"format":1,"colors":{"a:b":"#123456","a:c":"#FFF"}}',
                    '{"format":1,"colors":{"a:b":{"default":"#000000","states":[]}}}']:
            invalid.write_text(raw, encoding="utf-8")
            plan = self.plan()
            self.assertEqual(plan.skipped, (str(invalid),))
            self.assertEqual(plan.count, 1)
        with invalid.open("wb") as stream:
            stream.truncate((16 << 20) + 1)
        self.assertEqual(self.plan().skipped, (str(invalid),))
        self.assertFalse(self.plan(table=invalid).table)
        self.assertFalse(self.plan(table=self.root / "missing").table)

    def test_manual_snapshot_survives_replacement_and_spawn(self):
        table = self.table(self.root, {BLOCK: "#FECE12"})
        original = self.plan(table=table)
        self.table(self.root, {BLOCK: "#123456"})
        updated = self.plan(table=table)
        self.assertNotEqual(original.signature, updated.signature)
        restored = pickle.loads(pickle.dumps(original))
        self.assertEqual(terrain.load_palette(restored).block_color(BLOCK), 0xFECE12)
        self.assertEqual(terrain.load_palette(updated).block_color(BLOCK), 0x123456)
        self.assertEqual(terrain.load_palette().block_color(BLOCK), terrain.MISSING_COLOR)
        for x in (0, 1):
            write_region(self.dim / "region" / f"r.{x}.0.mca", {0: modern_chunk(32 * x, 0, BLOCK)})
        result = scan.scan_dimension(self.dim, workers=2, palette_plan=restored,
                                     terrain=True, render=True, cache_dir=self.cache,
                                     render_height=7, render_layer_only=True)
        self.assertTrue(result["ok"])
        key = maprender.render_key(7, True, False, restored)
        for x in (0, 1):
            self.assertEqual(result["terrain"][f"{x},0"][:4], bytes.fromhex("12cefeff"))
            pixels = maprender.load_region_tile(self.cache, self.dim, x, 0, 1, key=key)
            self.assertEqual(pixels[8, 8], 0xFFFECE12)

    def test_offline_color_cache_is_optional_and_reused(self):
        pack(self.instance / "mods" / "ruby.jar", RED)
        first = self.palette()
        self.assertEqual(first.block_color(BLOCK), RED)
        first.close()
        with patch.object(pack_palette.ModelColors, "resolve", side_effect=AssertionError):
            second = self.palette()
            self.assertEqual(second.block_color(BLOCK), RED)
            second.close()
        (self.cache / "model-colors-v1.sqlite").write_bytes(b"broken")
        self.assertEqual(self.palette().block_color(BLOCK), RED)

    def test_estimation_preserves_tint_and_unknowns(self):
        palette = self.palette()
        for biome in ("minecraft:plains", "minecraft:swamp"):
            self.assertEqual(palette.block_color("mod:silver_leaves", biome=biome),
                             palette.block_color("minecraft:oak_leaves", biome=biome))
        self.assertEqual(palette.block_color("mod:limestone"), terrain.MISSING_COLOR)
        self.assertEqual(palette.block_color("mod:arcane_ore"), 0x7D7D7D)

    def test_cancel_skips_resource_work_and_filter_only_never_indexes(self):
        event = threading.Event()
        event.set()
        write_region(self.dim / "region" / "r.0.0.mca", {0: modern_chunk(0, 0, BLOCK)})
        with patch.object(pack_palette, "discover_sources", side_effect=AssertionError):
            self.assertFalse(self.plan(cancel=event).signature)
            self.assertTrue(scan.scan_dimension(self.dim, workers=1)["ok"])

    def test_filter_only_does_not_send_snapshot_to_pool(self):
        for x in (0, 1):
            write_region(self.dim / "region" / f"r.{x}.0.mca", {0: modern_chunk(32 * x, 0, BLOCK)})
        with patch.object(scan, "_scan_parallel", return_value=([], False)) as run:
            scan.scan_dimension(self.dim, workers=2, palette_plan=object())
            self.assertIsNone(run.call_args.kwargs["palette_plan"])

    def test_cancel_during_prepare_never_starts_pool(self):
        cancel = threading.Event()
        for x in (0, 1):
            write_region(self.dim / "region" / f"r.{x}.0.mca", {0: modern_chunk(32 * x, 0, BLOCK)})

        def interrupt(*args, **kwargs):
            cancel.set()
            return pack_palette.PalettePlan()

        with patch.object(pack_palette, "prepare_palette", side_effect=interrupt), \
                patch("concurrent.futures.ProcessPoolExecutor", side_effect=AssertionError):
            result = scan.scan_dimension(self.dim, workers=2, cancel=cancel, terrain=True)
            self.assertTrue(result["cancelled"])
            cancel.clear()
            result = scan.render_regions(self.dim, [(0, 0), (1, 0)], workers=2, cancel=cancel,
                                         cache_dir=self.cache)
            self.assertFalse(result["attempted"])

    def test_cancel_during_last_chunk_preserves_old_tiles(self):
        write_region(self.dim / "region" / "r.0.0.mca", {0: modern_chunk(0, 0, BLOCK)})
        cancel = threading.Event()
        with patch.object(maprender, "render_chunk", side_effect=lambda *a, **kw: cancel.set()), \
                patch.object(maprender, "clear_region_cache") as clear, \
                patch.object(maprender, "write_region_cache") as write:
            result = scan.scan_dimension(self.dim, render=True, cache_dir=self.cache, cancel=cancel)
            self.assertTrue(result["cancelled"])
            self.assertFalse(result["rendered"])
            clear.assert_not_called()
            write.assert_not_called()

    def test_replaced_jar_cannot_poison_previous_colors_or_tiles(self):
        from core.mca.height_render import HeightCache
        from core.mca.pack_sources import SourceChangedError
        from test_mca_pack_integration import BLUE
        write_region(self.dim / "region" / "r.0.0.mca", {0: modern_chunk(0, 0, BLOCK)})
        jar = self.instance / "mods" / "ruby.jar"
        pack(jar, RED)
        old = self.plan()
        replacement = jar.with_suffix(".tmp")
        pack(replacement, BLUE)
        replacement.replace(jar)
        cache = HeightCache()
        with patch.object(maprender, "write_region_cache") as write, \
                patch.object(maprender, "clear_region_cache") as clear:
            kwargs = dict(cache_dir=self.cache, palette_plan=old)
            for result in (scan.scan_dimension(self.dim, render=True, **kwargs),
                           scan.scan_dimension(self.dim, terrain=True, **kwargs),
                           scan.render_regions(self.dim, [(0, 0)], **kwargs)):
                self.assertFalse(result["ok"])
                self.assertEqual(result["error_kind"], "SourceChangedError")
            with self.assertRaises(SourceChangedError):
                cache.render(self.dim, [(0, 0)], 319, False, False, 1, threading.Event(),
                             self.fail, palette_plan=old)
            self.assertFalse(cache.regions)
            clear.assert_not_called()
            write.assert_not_called()
        self.assertEqual(self.palette().block_color(BLOCK), BLUE)


if __name__ == "__main__":
    unittest.main()
