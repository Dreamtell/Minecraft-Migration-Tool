# -*- coding: utf-8 -*-
"""NBT 偏移重定位回归。

这些测试只在内存中构造 NBT，不读取或写入真实存档。
"""

import sys
import unittest
from pathlib import Path

import nbtlib
from nbtlib import tag

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Minecraft迁移工具"))

from core.mca.relocate import (relocate_entities_chunk, relocate_poi_chunk,
                               relocate_region_chunk)
from core.mca.nbtio import parse_nbt, serialize_nbt


def ints(values):
    return tag.IntArray(list(values))


class RegionRelocateTests(unittest.TestCase):
    def test_modern_coordinates_and_nested_records(self):
        chest = tag.Compound({
            "id": tag.String("minecraft:chest"),
            "x": tag.Int(3), "y": tag.Int(70), "z": tag.Int(5),
        })
        passenger = tag.Compound({
            "id": tag.String("minecraft:zombie"),
            "Pos": tag.List[tag.Double]([tag.Double(2), tag.Double(64), tag.Double(4)]),
        })
        entity = tag.Compound({
            "id": tag.String("minecraft:turtle"),
            "Pos": tag.List[tag.Double]([tag.Double(3), tag.Double(70), tag.Double(5)]),
            "HomePosX": tag.Int(1), "HomePosY": tag.Int(64), "HomePosZ": tag.Int(2),
            "Passengers": tag.List[tag.Compound]([passenger]),
        })
        root = nbtlib.File({
            "DataVersion": tag.Int(3465), "xPos": tag.Int(0), "zPos": tag.Int(0),
            "yPos": tag.Int(-4),
            "sections": tag.List[tag.Compound]([
                tag.Compound({"Y": tag.Byte(0)}),
                tag.Compound({"Y": tag.Byte(1)}),
            ]),
            "block_entities": tag.List[tag.Compound]([chest]),
            "block_ticks": tag.List[tag.Compound]([
                tag.Compound({"x": tag.Int(3), "y": tag.Int(70), "z": tag.Int(5)})
            ]),
            "entities": tag.List[tag.Compound]([entity]),
            "structures": tag.Compound({
                "References": tag.Compound({"minecraft:test": tag.LongArray([0])}),
                "starts": tag.Compound({
                    "minecraft:test": tag.Compound({
                        "id": tag.String("minecraft:test"), "ChunkX": tag.Int(0),
                        "ChunkZ": tag.Int(0), "BB": ints((0, 64, 0, 3, 67, 3)),
                        "Children": tag.List[tag.Compound]([tag.Compound({
                            "TPX": tag.Int(1), "TPY": tag.Int(64), "TPZ": tag.Int(2),
                            "BB": ints((0, 64, 0, 3, 67, 3)),
                        })]),
                    })
                }),
            }),
        }, root_name="")

        root = parse_nbt(serialize_nbt(root))
        self.assertTrue(relocate_region_chunk(root, (16, 16, -16)))
        root = parse_nbt(serialize_nbt(root))
        self.assertEqual((int(root["xPos"]), int(root["zPos"])), (1, -1))
        self.assertEqual(int(root["sections"][0]["Y"]), 1)
        self.assertEqual([root["block_ticks"][0][k] for k in "xyz"], [19, 86, -11])
        block = root["block_entities"][0]
        self.assertEqual((int(block["x"]), int(block["y"]), int(block["z"])), (19, 86, -11))
        self.assertEqual([int(v) for v in root["entities"][0]["Passengers"][0]["Pos"]], [18, 80, -12])
        self.assertEqual([float(v) for v in root["entities"][0]["Pos"]], [19, 86, -11])
        self.assertEqual(int(root["entities"][0]["HomePosX"]), 17)
        self.assertEqual([int(v) for v in root["structures"]["starts"]["minecraft:test"]["BB"]],
                         [16, 80, -16, 19, 83, -13])
        self.assertEqual(int(root["structures"]["starts"]["minecraft:test"]["ChunkX"]), 1)
        self.assertEqual(root["structures"]["References"]["minecraft:test"][0], -(1 << 32) + 1)

    def test_legacy_level_layout_and_embedded_entities(self):
        root = nbtlib.File({
            "DataVersion": tag.Int(1343), "Level": tag.Compound({
                "xPos": tag.Int(-1), "zPos": tag.Int(2),
                "Sections": tag.List[tag.Compound]([tag.Compound({"Y": tag.Byte(0)})]),
                "TileEntities": tag.List[tag.Compound]([tag.Compound({
                    "id": tag.String("minecraft:structure_block"), "x": tag.Int(-1),
                    "y": tag.Int(2), "z": tag.Int(3), "posX": tag.Int(4),
                    "posY": tag.Int(5), "posZ": tag.Int(6),
                })]),
                "Entities": tag.List[tag.Compound]([tag.Compound({
                    "id": tag.String("minecraft:item_frame"),
                    "Pos": tag.List[tag.Double]([tag.Double(0), tag.Double(2), tag.Double(0)]),
                    "TileX": tag.Int(1), "TileY": tag.Int(2), "TileZ": tag.Int(3),
                })]),
            })
        }, root_name="")
        self.assertTrue(relocate_region_chunk(root, (-16, 16, 32)))
        level = root["Level"]
        self.assertEqual((int(level["xPos"]), int(level["zPos"])), (-2, 4))
        self.assertEqual(int(level["Sections"][0]["Y"]), 1)
        tile = level["TileEntities"][0]
        self.assertEqual((int(tile["x"]), int(tile["y"]), int(tile["z"])), (-17, 18, 35))
        # 结构方块的 posX/Y/Z 是相对坐标，不随世界位置平移。
        self.assertEqual((int(tile["posX"]), int(tile["posY"]), int(tile["posZ"])), (4, 5, 6))
        entity = level["Entities"][0]
        self.assertEqual([float(v) for v in entity["Pos"]], [-16, 18, 32])
        self.assertEqual([int(entity[k]) for k in ("TileX", "TileY", "TileZ")], [-15, 18, 35])

    def test_y_offset_must_be_whole_section(self):
        root = nbtlib.File({"xPos": tag.Int(0), "zPos": tag.Int(0)}, root_name="")
        with self.assertRaisesRegex(ValueError, "16"):
            relocate_region_chunk(root, (0, 1, 0))

    def test_no_clipping_of_blocks_or_mod_data(self):
        for data in ({"block_states": tag.Compound({"palette": tag.List[tag.String](
                         ["minecraft:stone"])})}, {"mod:extra": tag.Int(1)}):
            root = tag.Compound({
                "xPos": tag.Int(0), "zPos": tag.Int(0), "yPos": tag.Int(-4),
                "sections": tag.List[tag.Compound]([tag.Compound({"Y": tag.Byte(19), **data})]),
            })
            with self.assertRaisesRegex(ValueError, "超出高度范围"):
                relocate_region_chunk(root, (0, 16, 0))

    def test_full_height_world_can_move_past_air(self):
        palette = tag.Compound({"palette": tag.List[tag.String](["minecraft:air"])})
        biomes = tag.Compound({"palette": tag.List[tag.String](["minecraft:plains"])})
        section_list = tag.List[tag.Compound]([
            tag.Compound({"Y": tag.Byte(y), "block_states": palette, "biomes": biomes})
            for y in range(-4, 20)])
        section_list.append(tag.Compound({"Y": tag.Byte(-5), "SkyLight": tag.ByteArray([1])}))
        root = nbtlib.File({"xPos": tag.Int(1), "zPos": tag.Int(-1), "yPos": tag.Int(-4),
                            "sections": section_list, "isLightOn": tag.Byte(1)})
        self.assertTrue(relocate_region_chunk(root, (0, 16, 0)))
        root = parse_nbt(serialize_nbt(root))
        self.assertEqual([s["Y"] for s in root["sections"]], list(range(-4, 20)))
        self.assertEqual(root["sections"][0]["biomes"], biomes)
        self.assertEqual(root["isLightOn"], 0)
        self.assertEqual(root["yPos"], -4)

    def test_packed_heights_shift_across_word_boundary(self):
        # 第八列恰好从第一个 long 的最高位开始（旧版）或从下一个 long 开始。
        for n, first, second in [(36, -(1 << 63), 32), (37, 0, 65)]:
            with self.subTest(words=n):
                packed = tag.LongArray([first, second] + [0] * (n - 2))
                root = nbtlib.File({"Level": tag.Compound({
                    "xPos": tag.Int(0), "zPos": tag.Int(0),
                    "Heightmaps": tag.Compound({"WORLD_SURFACE": packed}),
                })})
                self.assertTrue(relocate_region_chunk(root, (0, 16, 0)))
                root = parse_nbt(serialize_nbt(root))
                values = root["Level"]["Heightmaps"]["WORLD_SURFACE"]
                self.assertEqual(list(values), [first, 40 if n == 36 else 81] + [0] * (n - 2))

    def test_legacy_section_metadata_moves_down(self):
        rows = tag.List[tag.List[tag.Short]]([tag.List[tag.Short]() for _ in range(16)])
        rows[2].append(tag.Short(12))
        level = tag.Compound({
            "xPos": tag.Int(0), "zPos": tag.Int(0),
            "HeightMap": ints([0, 65]), "PostProcessing": rows,
            "Biomes": ints([y for y in range(16) for _ in range(64)]),
        })
        root = parse_nbt(serialize_nbt(nbtlib.File({"Level": level})))
        self.assertTrue(relocate_region_chunk(root, (0, -16, 0)))
        level = parse_nbt(serialize_nbt(root))["Level"]
        self.assertEqual(list(level["HeightMap"]), [0, 49])
        self.assertEqual(list(level["PostProcessing"][1]), [12])
        self.assertFalse(level["PostProcessing"][2])
        self.assertEqual(level["Biomes"][0], 1)
        self.assertEqual(level["Biomes"][64], 2)
        self.assertEqual(level["Biomes"][-1], 15)

    def test_structure_references_handle_signed_x_and_z_separately(self):
        references = tag.Compound({"village": tag.LongArray([-1, 0, (1 << 32) - 1])})
        level = tag.Compound({"xPos": tag.Int(-1), "zPos": tag.Int(-1),
                              "Structures": tag.Compound({"References": references})})
        self.assertTrue(relocate_region_chunk({"Level": level}, (16, 0, 16)))
        self.assertEqual(list(references["village"]), [0, (1 << 32) + 1, 1 << 32])


class EntityRelocateTests(unittest.TestCase):
    def test_absolute_position_and_special_targets(self):
        entity = tag.Compound({
            "id": tag.String("minecraft:dolphin"),
            "Pos": tag.List[tag.Double]([tag.Double(1), tag.Double(2), tag.Double(3)]),
            "TreasurePosX": tag.Int(4), "TreasurePosY": tag.Int(5), "TreasurePosZ": tag.Int(6),
            "Leash": tag.Compound({"X": tag.Int(7), "Y": tag.Int(8), "Z": tag.Int(9)}),
        })
        root = nbtlib.File({"Position": ints((0, -1)), "Entities": tag.List[tag.Compound]([entity])}, root_name="")
        self.assertTrue(relocate_entities_chunk(root, (-16, 16, 32)))
        self.assertEqual([int(v) for v in root["Position"]], [-1, 1])
        self.assertEqual([float(v) for v in entity["Pos"]], [-15, 18, 35])
        self.assertEqual([int(entity[k]) for k in ("TreasurePosX", "TreasurePosY", "TreasurePosZ")], [-12, 21, 38])
        self.assertEqual([int(entity["Leash"][k]) for k in "XYZ"], [-9, 24, 41])

    def test_missing_position_is_reported(self):
        root = nbtlib.File({"Position": ints((0, 0)), "Entities": tag.List[tag.Compound]()}, root_name="")
        self.assertTrue(relocate_entities_chunk(root, (0, 0, 0)))
        root.pop("Position")
        self.assertFalse(relocate_entities_chunk(root, (16, 0, 0)))

    def test_villager_targets_and_nested_compass_keep_uuid(self):
        root = nbtlib.File(nbtlib.parse_nbt("""
            {Position:[I;0,0],Entities:[{id:"minecraft:villager",UUID:[I;4,3,2,1],
               Brain:{memories:{"minecraft:home":{value:{pos:[I;1,16,2]}},
                                "minecraft:job_site":{pos:[3,16,4]}}},
               Inventory:[{components:{"minecraft:container":[{item:{
                   id:"minecraft:compass",components:{
                     "minecraft:lodestone_tracker":{target:{pos:[I;5,16,6]}}}}}]}}]}]}
        """))
        root = parse_nbt(serialize_nbt(root))
        self.assertTrue(relocate_entities_chunk(root, (16, -16, -16)))
        villager = parse_nbt(serialize_nbt(root))["Entities"][0]
        self.assertEqual(list(villager["UUID"]), [4, 3, 2, 1])
        memories = villager["Brain"]["memories"]
        self.assertEqual(list(memories["minecraft:home"]["value"]["pos"]), [17, 0, -14])
        self.assertEqual(list(memories["minecraft:job_site"]["pos"]), [19, 0, -12])
        item = villager["Inventory"][0]["components"]["minecraft:container"][0]["item"]
        tracker = item["components"]["minecraft:lodestone_tracker"]
        self.assertEqual(list(tracker["target"]["pos"]), [21, 0, -10])


class PoiRelocateTests(unittest.TestCase):
    def test_compound_sections_and_record_positions(self):
        root = nbtlib.File({"Sections": tag.Compound({
            "-1": tag.Compound({"Records": tag.List[tag.Compound]([
                tag.Compound({"pos": ints((-2, -4, 5))})
            ])})
        })}, root_name="")
        self.assertTrue(relocate_poi_chunk(root, (16, 16, -16)))
        section = root["Sections"]["0"]
        self.assertEqual([int(v) for v in section["Records"][0]["pos"]], [14, 12, -11])

    def test_bad_record_is_rejected_without_silent_copy(self):
        root = nbtlib.File({"Sections": tag.List[tag.Compound]([
            tag.Compound({"Y": tag.Byte(0), "Records": tag.List[tag.Compound]([
                tag.Compound({"pos": ints((1, 2))})
            ])})
        ])}, root_name="")
        with self.assertRaises(ValueError):
            relocate_poi_chunk(root, (16, 0, 0))

    def test_unknown_record_layout_is_rejected(self):
        root = nbtlib.File({"Sections": tag.Compound({
            "0": tag.Compound({"Records": tag.LongArray([5])})})})
        with self.assertRaisesRegex(ValueError, "POI"):
            relocate_poi_chunk(root, (16, 0, 0))


if __name__ == "__main__":
    unittest.main(verbosity=2)
