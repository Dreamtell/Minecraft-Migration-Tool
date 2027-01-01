"""内存资源验证区块地图中的模型取色，无需安装或启动游戏。"""
import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

from core.mca.model_colors import ModelColors
from core.mca.terrain import FOLIAGE_TINT, GRASS_TINT, WATER


def png(rgb, size=(16, 16)):
    pixels = Image.new("RGBA", size)
    if isinstance(rgb, list):
        pixels.putdata(rgb)
    else:
        pixels.paste("#%06x" % rgb, (0, 0, *size))
    data = io.BytesIO()
    pixels.save(data, "PNG")
    return data.getvalue()


class ModelColorTests(unittest.TestCase):
    def setUp(self):
        self.resources = {}
        self.read = mock.Mock(side_effect=self.resources.get)
        self.colors = ModelColors(self.read)
        self.resources["assets/mod/textures/block/red.png"] = png(0xFF0000)
        self.resources["assets/mod/textures/block/blue.png"] = png(0x0000FF)

    def put(self, path, data):
        self.resources["assets/" + path + ".json"] = json.dumps(data).encode()

    def test_variant_parent_chain_alias_and_top_face(self):
        self.put("mod/blockstates/tree", {"variants": {
            "": {"model": "mod:block/default"},
            "axis=y,lit=true": [{"model": "mod:block/default"},
                                {"model": "mod:block/tree", "weight": 5}]}})
        self.put("mod/models/block/default", {"textures": {"all": "mod:block/blue"}})
        self.put("mod/models/block/tree", {"parent": "shared:block/wood",
                                           "textures": {"cap": "mod:block/red"}})
        self.put("shared/models/block/wood", {
            "parent": "block/column",
            "textures": {"end": "#cap", "cap": "mod:block/blue", "side": "mod:block/blue"}})
        self.put("minecraft/models/block/column", {
            "elements": [{"faces": {"up": {"texture": "#end"}, "south": {"texture": "#side"}}}]})
        self.assertEqual(self.colors.resolve("mod:tree", {"axis": "y", "lit": "true"}), (0xFF0000, 0))
        self.assertNotIn(mock.call("assets/mod/textures/block/blue.png"), self.read.call_args_list)
        self.assertEqual(self.colors.resolve("mod:tree", {"axis": "x"}), (0x0000FF, 0))

    def test_rotated_log_without_vanilla_model_prefers_side(self):
        self.put("mod/blockstates/wood", {"variants": {
            "axis=x": {"model": "mod:block/log", "x": 90, "y": 90},
            "axis=y": {"model": "mod:block/log"}}})
        self.put("mod/models/block/log", {"parent": "minecraft:block/cube_column",
                                          "textures": {"side": "mod:block/blue", "end": "mod:block/red"}})
        self.assertEqual(self.colors.resolve("mod:wood", {"axis": "x"}), (0x0000FF, 0))
        self.assertEqual(self.colors.resolve("mod:wood", {"axis": "y"}), (0xFF0000, 0))

    def test_multipart_and_tint(self):
        self.put("mod/blockstates/silver_leaves", {"multipart": [
            {"when": {"AND": [{"open": "true"}, {"OR": [{"facing": "north|south"}, {"lit": "true"}]}]},
             "apply": {"model": "mod:block/base"}},
            {"apply": {"model": "mod:block/fallback"}}]})
        self.put("mod/models/block/base", {
            "elements": [{"faces": {"up": {"texture": "#leaf", "tintindex": 0}}}],
            "textures": {"leaf": "mod:block/red"}})
        self.put("mod/models/block/fallback", {"textures": {"particle": "mod:block/blue"}})
        result = self.colors.resolve("mod:silver_leaves", {"open": "true", "facing": "south"})
        self.assertEqual(result, (0xFF0000, FOLIAGE_TINT))
        self.assertEqual(self.colors.resolve("mod:silver_leaves", {"open": "false"}), (0x0000FF, 0))

    def test_alpha_weighted_animation_and_transparent(self):
        path = "assets/mod/textures/block/ore.png"
        self.resources[path] = png([(255, 0, 0, 255), (0, 0, 255, 128), (0, 255, 0, 0)], (1, 3))
        self.assertEqual(self.colors.resolve("mod:ore"), (0xA90055, 0))
        self.resources[path] = png([(255, 255, 255, 0)], (1, 1))
        self.assertIsNone(self.colors.resolve("mod:ore"))

    def test_only_overrides_no_models(self):
        for block, texture, flags in (("water", "water_still", WATER),
                                      ("grass_block", "grass_block_top", GRASS_TINT),
                                      ("oak_leaves", "oak_leaves", FOLIAGE_TINT),
                                      ("oak_log", "oak_log_top", 0)):
            self.resources[f"assets/minecraft/textures/block/{texture}.png"] = png(0x909090)
            self.assertEqual(self.colors.resolve("minecraft:" + block), (0x909090, flags))
        self.assertIn(mock.call("assets/minecraft/blockstates/water.json"), self.read.call_args_list)

    def test_animation_skips_unused_frames_and_respects_duration(self):
        path = "assets/mod/textures/block/ore.png"
        self.resources[path] = png([(255, 0, 0, 255), (0, 0, 255, 255), (0, 255, 0, 255)], (1, 3))
        self.resources[path + ".mcmeta"] = json.dumps({
            "animation": {"frametime": 2, "frames": [0, {"index": 1, "time": 1}]}}).encode()
        self.assertEqual(self.colors.resolve("mod:ore"), (0xAA0055, 0))
        self.read.assert_called_with(path + ".mcmeta")

    def test_resource_change_no_cross_instance_cache(self):
        self.put("mod/models/block/ore", {"textures": {"all": "mod:block/red"}})
        self.assertEqual(self.colors.resolve("mod:ore"), (0xFF0000, 0))
        self.resources["assets/mod/textures/block/red.png"] = png(0x113355)
        self.assertEqual(ModelColors(self.read).resolve("mod:ore"), (0x113355, 0))

    def test_cycles_and_malformed_models_bounded(self):
        self.put("mod/models/block/ore", {"parent": "mod:block/other",
                                          "textures": {"top": "#end", "end": "#top"}})
        self.put("mod/models/block/other", {"parent": "mod:block/ore", "elements": [None, 1, {}]})
        self.assertIsNone(self.colors.resolve("mod:ore"))
        self.assertLess(self.read.call_count, 8)
        self.resources["assets/mod/blockstates/ore.json"] = b"[}"
        self.resources["assets/mod/textures/block/ore.png"] = b"not a PNG"
        self.assertIsNone(self.colors.resolve("mod:ore"))

    def test_oversize_skipped_before_decode(self):
        self.resources["assets/mod/textures/block/big.png"] = png(0xAABBCC, (1025, 1024))
        with mock.patch.object(Image.Image, "convert", side_effect=AssertionError("decoded")):
            self.assertIsNone(self.colors.resolve("mod:big"))

    def test_invalid_resource_names_never_reach_reader(self):
        for key in ("../bad", "demo:/etc", "a:b:c", "..:file", "mod:foo/../bar", "m:folder\\bad"):
            self.assertIsNone(self.colors.resolve(key))
        self.read.assert_not_called()


if __name__ == "__main__":
    unittest.main()
