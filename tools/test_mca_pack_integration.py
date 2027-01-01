"""离线地图取色。真实 MCA 文件、模组与资源包都在临时目录内生成。"""
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_mca_scan import modern_chunk, write_region
from core.mca import maprender, scan, terrain
from core.mca.height_render import HeightCache
from core.mca.pack_palette import prepare_palette


BLOCK = "abc:ruby_planks"
RED, GREEN, BLUE = 0xC83212, 0x1ABB53, 0x233FDF


def pack(path, rgb, *, texture_only=False):
    """模型刻意引用不同名的贴图，覆盖包不需要重复提供模型。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    png = io.BytesIO()
    Image.new("RGB", (16, 16), "#%06x" % rgb).save(png, format="PNG")
    with ZipFile(path, "w") as out:
        out.writestr("pack.mcmeta", '{"pack":{"pack_format":15,"description":"test"}}')
        if not texture_only:
            out.writestr("assets/abc/blockstates/ruby_planks.json", json.dumps({
                "variants": {"": {"model": "abc:block/planks_model"}}}))
            out.writestr("assets/abc/models/block/planks_model.json", json.dumps({
                "parent": "minecraft:block/cube_all",
                "textures": {"all": "abc:block/ruby_top"}}))
        out.writestr("assets/abc/textures/block/ruby_top.png", png.getvalue())


class PackIntegrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="mca-pack-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        cfg = self.root / "config.json"
        cfg.write_text('{"language":"zh"}', encoding="utf-8")
        self.enterContext(patch.dict(os.environ, MCTOOL_CONFIG=str(cfg)))
        self.cache = self.root / "cache"
        self.instance = self.root / "整合包"
        self.jar = self.instance / "mods" / "abc.jar"
        self.world = self.instance / "saves" / "测试世界"
        self.standalone = self.root / "独立存档"

    def render(self, world, rgb, coords=((0, 0),), **kwargs):
        # 只看 Y=7，避免高度阴影改变贴图原色。以实际生成的磁盘瓦片为准。
        result = scan.render_regions(world, coords, cache_dir=self.cache,
                                     render_height=7, render_layer_only=True, **kwargs)
        self.assertTrue(result["ok"], result.get("error"))
        self.assertEqual(result["failures"], 0)
        self.assertCountEqual(map(tuple, result["rendered"]), coords)
        for x, z in coords:
            pixels = maprender.load_region_tile(
                self.cache, world, x, z, 1, key=result["key"],
                region_path=world / "region" / ("r.%d.%d.mca" % (x, z)))
            self.assertIsNotNone(pixels)
            self.assertEqual(int(pixels[8, 8]), 0xFF000000 | rgb)
        return result["key"]

    def test_enabled_pack_replacement_and_removal_recolor_unchanged_region(self):
        pack(self.jar, RED)
        region = self.world / "region" / "r.0.0.mca"
        write_region(region, {0: modern_chunk(0, 0, BLOCK)})
        original = region.read_bytes()
        overlay = self.instance / "resourcepacks" / "theme.zip"
        pack(overlay, GREEN, texture_only=True)
        options = self.instance / "options.txt"
        options.write_text('resourcePacks:["vanilla"]', encoding="utf-8")
        base = self.render(self.world, RED)
        options.write_text('resourcePacks:["vanilla","file/theme.zip"]', encoding="utf-8")
        green = self.render(self.world, GREEN)
        self.assertNotEqual(base, green)
        stamp = overlay.stat().st_mtime_ns + 2_000_000_000
        pack(overlay, BLUE, texture_only=True)
        os.utime(overlay, ns=(stamp, stamp))
        self.assertNotEqual(green, self.render(self.world, BLUE))
        options.write_text('resourcePacks:["vanilla"]', encoding="utf-8")
        self.render(self.world, RED)
        self.assertEqual(region.read_bytes(), original)

    def test_standalone_estimates_then_uses_world_resources(self):
        region = self.standalone / "region" / "r.0.0.mca"
        write_region(region, {0: modern_chunk(0, 0, BLOCK)})
        plan = prepare_palette(self.standalone, cache_dir=self.cache)
        palette = terrain.load_palette(plan)
        estimate = palette.block_color(BLOCK)
        self.assertNotIn(estimate, (None, terrain.MISSING_COLOR))
        self.assertEqual(palette.block_color("abc:undefinedxyz"), terrain.MISSING_COLOR)
        self.assertEqual(palette.block_color("minecraft:stone"), 0x7D7D7D)
        before = self.render(self.standalone, estimate)
        pack(self.standalone / "resources.zip", GREEN)
        self.assertNotEqual(before, self.render(self.standalone, GREEN))

    def test_height_cache_follows_manually_linked_instance(self):
        write_region(self.standalone / "region" / "r.0.0.mca",
                     {0: modern_chunk(0, 0, BLOCK)})
        other = self.root / "整合包二"
        pack(self.jar, RED)
        pack(other / "mods" / "abc.jar", BLUE)
        heights = HeightCache()
        for instance, rgb in ((self.instance, RED), (other, BLUE), (self.instance, RED)):
            plan = prepare_palette(self.standalone, cache_dir=self.cache, instance=instance)
            key = self.render(self.standalone, rgb, palette_plan=plan)
            tiles = []
            heights.render(self.standalone, [(0, 0)], 7, True, False, 1,
                           threading.Event(), tiles.append, palette_plan=plan)
            self.assertEqual(len(tiles), 1)
            self.assertEqual(tiles[0]["key"], key)
            self.assertEqual(int(tiles[0]["pixels"][8, 8]), 0xFF000000 | rgb)

    def test_spawn_keeps_manual_link_for_all_regions(self):
        pack(self.jar, BLUE)
        coords = [(0, 0), (1, 0)]
        for x, z in coords:
            write_region(self.standalone / "region" / ("r.%d.%d.mca" % (x, z)),
                         {0: modern_chunk(x * 32, z * 32, BLOCK)})
        plan = prepare_palette(self.standalone, cache_dir=self.cache, instance=self.instance)
        self.render(self.standalone, BLUE, coords, palette_plan=plan, workers=2)


if __name__ == "__main__":
    unittest.main()
