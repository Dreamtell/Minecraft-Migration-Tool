# -*- coding: utf-8 -*-
"""core.mca.filters + versions + chunkdata：表达式语法、各字段求值、整维度批量过滤。
run: python tools/test_mca_filters.py
"""

import sys
import tempfile
import unittest
from pathlib import Path

import nbtlib
import numpy as np
from nbtlib import tag

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Minecraft迁移工具"))

from core.mca import compression as C
from core.mca.chunkdata import ChunkData, DimensionRegions
from core.mca.filters import (FilterError, ParseError, apply, matches, parse,
                              parse_duration)
from core.mca.region import Region, Slot
from core.mca.selection import Selection


# ----------------------------------------------------------------- 造区块

def modern_chunk(dv=3465, blocks=("minecraft:stone",), biomes=("minecraft:plains",),
                 x=0, z=0, y=64, inhabited=0, last_update=0, status="minecraft:full",
                 tile_entities=0):
    section = tag.Compound({
        "Y": tag.Byte(0),
        "block_states": tag.Compound({
            "palette": tag.List[tag.Compound](
                [tag.Compound({"Name": tag.String(b)}) for b in blocks]),
        }),
        "biomes": tag.Compound({
            "palette": tag.List[tag.String]([tag.String(b) for b in biomes]),
        }),
    })
    root = {
        "DataVersion": tag.Int(dv),
        "xPos": tag.Int(x), "zPos": tag.Int(z), "yPos": tag.Int(y),
        "InhabitedTime": tag.Long(inhabited),
        "LastUpdate": tag.Long(last_update),
        "Status": tag.String(status),
        "sections": tag.List[tag.Compound]([section]),
    }
    if tile_entities:
        root["block_entities"] = tag.List[tag.Compound](
            [tag.Compound({"id": tag.String("minecraft:chest")}) for _ in range(tile_entities)])
    return nbtlib.File(root, root_name="")


def flattened_chunk(dv=2586, blocks=("minecraft:stone",), x=0, z=0, y=64,
                    inhabited=0, last_update=0, status="minecraft:full",
                    tile_entities=0):
    level = {
        "xPos": tag.Int(x), "zPos": tag.Int(z), "yPos": tag.Int(y),
        "InhabitedTime": tag.Long(inhabited),
        "LastUpdate": tag.Long(last_update),
        "Status": tag.String(status),
        "Sections": tag.List[tag.Compound]([tag.Compound({
            "Y": tag.Byte(0),
            "Palette": tag.List[tag.Compound](
                [tag.Compound({"Name": tag.String(b)}) for b in blocks]),
        })]),
        "Biomes": tag.IntArray(np.array([1, 2, 3], dtype=np.int32)),
    }
    if tile_entities:
        level["TileEntities"] = tag.List[tag.Compound](
            [tag.Compound({"id": tag.String("minecraft:chest")}) for _ in range(tile_entities)])
    return nbtlib.File({"DataVersion": tag.Int(dv), "Level": tag.Compound(level)}, root_name="")


def legacy_chunk(dv=1343, x=0, z=0, inhabited=0, last_update=0):
    level = {
        "xPos": tag.Int(x), "zPos": tag.Int(z),
        "InhabitedTime": tag.Long(inhabited),
        "LastUpdate": tag.Long(last_update),
        "Sections": tag.List[tag.Compound]([tag.Compound({
            "Y": tag.Byte(0),
            "Blocks": tag.ByteArray(np.zeros(16, dtype=np.int8)),
        })]),
        "Biomes": tag.ByteArray(np.zeros(16, dtype=np.int8)),
    }
    return nbtlib.File({"DataVersion": tag.Int(dv), "Level": tag.Compound(level)}, root_name="")


def entities_chunk(dv=3465, ids=("minecraft:zombie",), modern=True):
    entries = tag.List[tag.Compound]([tag.Compound({"id": tag.String(i)}) for i in ids])
    if modern:
        return nbtlib.File({"DataVersion": tag.Int(dv),
                            "Position": tag.IntArray(np.zeros(3, dtype=np.int32)),
                            "Entities": entries}, root_name="")
    return nbtlib.File({"DataVersion": tag.Int(dv),
                        "Level": tag.Compound({"Entities": entries})}, root_name="")


def chunk_data(region=None, entities=None, timestamp=0, compression=C.ZLIB):
    return ChunkData(0, 0, region=region, entities=entities,
                     timestamp=timestamp, compression=compression)


class NumberFieldTests(unittest.TestCase):
    def test_data_version(self):
        d = chunk_data(modern_chunk(dv=3465))
        self.assertTrue(matches("DataVersion = 3465", d))
        self.assertTrue(matches("DataVersion >= 3000", d))
        self.assertTrue(matches("DataVersion < 3000", d) is False)
        self.assertTrue(matches("DataVersion != 3465", d) is False)

    def test_missing_data_version_defaults_to_100(self):
        d = chunk_data(nbtlib.File({"xPos": tag.Int(0)}, root_name=""))
        self.assertTrue(matches("DataVersion = 100", d))

    def test_inhabited_time_as_ticks(self):
        d = chunk_data(modern_chunk(inhabited=1200))
        self.assertTrue(matches("InhabitedTime > 1000", d))
        self.assertFalse(matches("InhabitedTime > 1200", d))
        self.assertTrue(matches("InhabitedTime >= 1200", d))

    def test_inhabited_time_accepts_durations(self):
        d = chunk_data(modern_chunk(inhabited=600))          # 30 秒 = 600 刻度
        self.assertTrue(matches("InhabitedTime >= 30s", d))
        self.assertFalse(matches("InhabitedTime > 30s", d))
        self.assertTrue(matches("InhabitedTime < 1h", d))

    def test_positions_in_both_layouts(self):
        modern = chunk_data(modern_chunk(x=5, z=-7, y=63))
        flat = chunk_data(flattened_chunk(x=5, z=-7, y=63))
        for d in (modern, flat):
            self.assertTrue(matches("xPos = 5 AND zPos = -7 AND yPos = 63", d))

    def test_last_update(self):
        d = chunk_data(modern_chunk(last_update=1700000000))
        self.assertTrue(matches("LastUpdate = 1700000000", d))
        self.assertTrue(matches("LastUpdate > 1600000000", d))

    def test_timestamp_comes_from_the_region_header(self):
        d = chunk_data(modern_chunk(), timestamp=12345)
        self.assertTrue(matches("Timestamp = 12345", d))
        self.assertTrue(matches("Timestamp > 12000", d))

    def test_entity_and_tile_entity_amounts(self):
        d = chunk_data(modern_chunk(tile_entities=2),
                       entities_chunk(ids=("minecraft:zombie", "minecraft:cow")))
        self.assertTrue(matches("#Entities = 2", d))
        self.assertTrue(matches("#Entities >= 1", d))
        self.assertTrue(matches("#TileEntities = 2", d))
        self.assertTrue(matches("#TileEntities < 3", d))

    def test_entity_amount_without_entities_file_is_zero(self):
        self.assertTrue(matches("#Entities = 0", chunk_data(modern_chunk())))

    def test_old_layout_tile_entities(self):
        d = chunk_data(flattened_chunk(tile_entities=3))
        self.assertTrue(matches("#TileEntities = 3", d))

    def test_missing_field_never_matches(self):
        d = chunk_data(nbtlib.File({"DataVersion": tag.Int(3465)}, root_name=""))
        for expr in ("xPos = 0", "InhabitedTime > 0", "LastUpdate != 1"):
            self.assertFalse(matches(expr, d), expr)


class ExtraFieldTests(unittest.TestCase):
    """#ProtoEntities 与 LightPopulated：各自三种落点、缺失、非法值。"""

    # ---- #ProtoEntities -------------------------------------------------

    def test_proto_entities_counts_root_list(self):
        entries = tag.List[tag.Compound](
            [tag.Compound({"id": tag.String("minecraft:item")}) for _ in range(3)])
        d = chunk_data(nbtlib.File({"DataVersion": tag.Int(3465),
                                    "entities": entries}, root_name=""))
        self.assertTrue(matches("#ProtoEntities = 3", d))
        self.assertTrue(matches("#ProtoEntities >= 2", d))
        self.assertFalse(matches("#ProtoEntities > 3", d))

    def test_proto_entities_missing_is_zero(self):
        self.assertTrue(matches("#ProtoEntities = 0", chunk_data(modern_chunk())))

    def test_proto_entities_ignores_level_entities(self):
        """1.12 及更早的 Level.entities 是正式实体，不算 proto。"""
        legacy = legacy_chunk()
        legacy["Level"]["Entities"] = tag.List[tag.Compound](
            [tag.Compound({"id": tag.String("minecraft:pig")}) for _ in range(2)])
        d = chunk_data(legacy)
        self.assertTrue(matches("#ProtoEntities = 0", d))

    # ---- LightPopulated --------------------------------------------------

    def test_light_populated_modern_root(self):
        # 构造函数返回的就是 nbtlib.File（File 继承 Compound，本身就是 dict），没有 .root
        root = modern_chunk()
        root["isLightOn"] = tag.Byte(1)
        d = chunk_data(nbtlib.File(root, root_name=""))
        self.assertTrue(matches("LightPopulated = 1", d))
        self.assertFalse(matches("LightPopulated = 0", d))

    def test_light_populated_flattened_level(self):
        root = flattened_chunk()
        root["Level"]["isLightOn"] = tag.Byte(0)
        d = chunk_data(nbtlib.File(root, root_name=""))
        self.assertTrue(matches("LightPopulated = 0", d))
        self.assertTrue(matches("LightPopulated != 1", d))

    def test_light_populated_old_name(self):
        root = legacy_chunk()
        root["Level"]["LightPopulated"] = tag.Byte(1)
        d = chunk_data(nbtlib.File(root, root_name=""))
        self.assertTrue(matches("LightPopulated = 1", d))

    def test_light_populated_missing_never_matches(self):
        d = chunk_data(modern_chunk())
        self.assertFalse(matches("LightPopulated = 0", d))
        self.assertFalse(matches("LightPopulated = 1", d))

    def test_light_populated_rejects_other_values(self):
        # 字段级的值错误会被 parse() 包成 ParseError（带字段名和位置），
        # 与文件里 "DataVersion = abc" 那条既有约定一致；FilterError 是内层异常。
        for raw in ("2", "-1", "true"):
            with self.assertRaises(ParseError, msg=raw):
                parse("LightPopulated = " + raw)

    def test_new_fields_round_trip_through_query(self):
        for expr in ("LightPopulated = 1", "#ProtoEntities > 2"):
            self.assertEqual(parse(expr).to_query(), expr)


class TextFieldTests(unittest.TestCase):
    def test_status(self):
        d = chunk_data(modern_chunk(status="minecraft:features"))
        self.assertTrue(matches("Status = minecraft:features", d))
        self.assertFalse(matches("Status = full", d))
        self.assertTrue(matches("Status != full", d))

    def test_status_without_namespace_is_minecraft(self):
        d = chunk_data(modern_chunk(status="minecraft:features"))
        self.assertTrue(matches("Status = features", d))
        self.assertFalse(matches("Status = feature", d), "前缀不是等值匹配")

    def test_status_in_old_layout(self):
        d = chunk_data(flattened_chunk(status="minecraft:features"))
        self.assertTrue(matches("Status = minecraft:features", d))

    def test_status_is_unknown_in_legacy_chunks(self):
        d = chunk_data(legacy_chunk())
        self.assertFalse(matches("Status = full", d))
        self.assertFalse(matches("Status != full", d), "查不到的字段两个方向都不成立")

    def test_compression(self):
        for comp, name in ((C.GZIP, "gzip"), (C.ZLIB, "zlib"), (C.LZ4, "lz4"),
                           (C.UNCOMPRESSED, "uncompressed")):
            d = chunk_data(modern_chunk(), compression=comp)
            self.assertTrue(matches("Compression = %s" % name, d), name)
            self.assertTrue(matches("Compression = %s" % name.upper(), d), "大写也认")
        self.assertFalse(matches("Compression = gzip", chunk_data(modern_chunk(), compression=C.ZLIB)))
        self.assertTrue(matches("Compression != gzip", chunk_data(modern_chunk(), compression=C.ZLIB)))

    def test_palette_contains_and_intersects(self):
        d = chunk_data(modern_chunk(blocks=("minecraft:stone", "minecraft:oak_log",
                                           "examplemod:machine")))
        self.assertTrue(matches('Palette contains "minecraft:oak_log"', d))
        self.assertTrue(matches('Palette contains "minecraft:stone,minecraft:oak_log"', d))
        self.assertFalse(matches('Palette contains "minecraft:stone,minecraft:dirt"', d))
        self.assertTrue(matches('Palette !contains "minecraft:dirt"', d))
        self.assertTrue(matches('Palette intersects "minecraft:dirt,minecraft:stone"', d))
        self.assertFalse(matches('Palette intersects "minecraft:dirt"', d))
        self.assertTrue(matches('Palette !intersects "minecraft:dirt"', d))

    def test_palette_accepts_unquoted_names_without_underscore(self):
        d = chunk_data(modern_chunk(blocks=("minecraft:stone",)))
        self.assertTrue(matches("Palette contains minecraft:stone", d))

    def test_5009_palette_understands_id_and_empty_key(self):
        nbt = modern_chunk(dv=5009)
        section = nbt["sections"][0]
        section["block_states"]["palette"] = tag.List[tag.Compound]([
            tag.Compound({"": tag.String("minecraft:stone")}),
            tag.Compound({"id": tag.String("minecraft:dirt")}),
        ])
        section["biomes"]["palette"] = tag.List[tag.Compound]([
            tag.Compound({"id": tag.String("minecraft:swamp")}),
        ])
        d = chunk_data(nbt)
        self.assertTrue(matches('Palette = "minecraft:stone,minecraft:dirt"', d))
        self.assertTrue(matches("Biome contains minecraft:swamp", d))
        self.assertFalse(matches("Palette contains minecraft:air", d))

    def test_palette_equality_compares_the_whole_set(self):
        exact = chunk_data(modern_chunk(blocks=("minecraft:stone", "minecraft:dirt")))
        self.assertTrue(matches('Palette = "minecraft:dirt,minecraft:stone"', exact))
        self.assertFalse(matches('Palette = "minecraft:stone"', exact))
        self.assertTrue(matches('Palette != "minecraft:stone"', exact))

    def test_palette_without_namespace_is_minecraft(self):
        d = chunk_data(modern_chunk(blocks=("minecraft:oak_log",)))
        self.assertTrue(matches('Palette contains "oak_log"', d))

    def test_palette_in_old_layout(self):
        d = chunk_data(flattened_chunk(blocks=("minecraft:oak_log",)))
        self.assertTrue(matches('Palette contains "minecraft:oak_log"', d))

    def test_palette_is_unknown_in_legacy_chunks(self):
        d = chunk_data(legacy_chunk())
        self.assertFalse(matches('Palette contains "minecraft:stone"', d))
        self.assertTrue(matches('Palette !contains "minecraft:stone"', d))
        self.assertFalse(matches('Palette = "minecraft:stone"', d))
        self.assertTrue(matches('Palette != "minecraft:stone"', d))

    def test_biome_in_modern_chunks(self):
        d = chunk_data(modern_chunk(biomes=("minecraft:plains", "examplemod:fungal")))
        self.assertTrue(matches("Biome contains minecraft:plains", d))
        self.assertTrue(matches('Biome intersects "minecraft:desert,minecraft:plains"', d))
        self.assertTrue(matches('Biome !contains "minecraft:desert"', d))

    def test_biome_is_unknown_before_1_18(self):
        d = chunk_data(flattened_chunk())
        self.assertFalse(matches("Biome contains minecraft:plains", d))
        self.assertTrue(matches("Biome !contains minecraft:plains", d))

    def test_entities(self):
        d = chunk_data(modern_chunk(), entities_chunk(ids=("minecraft:zombie", "examplemod:pet")))
        self.assertTrue(matches("Entities contains minecraft:zombie", d))
        self.assertTrue(matches("Entities contains zombie", d))
        self.assertTrue(matches("Entities intersects examplemod:pet", d))
        self.assertFalse(matches("Entities contains minecraft:cow", d))
        self.assertTrue(matches("Entities !contains minecraft:cow", d))

    def test_entities_in_old_layout(self):
        d = chunk_data(flattened_chunk(), entities_chunk(dv=2586, modern=False))
        self.assertTrue(matches("Entities contains minecraft:zombie", d))

    def test_inline_entities_and_unqualified_status(self):
        region = flattened_chunk(status="full")
        region["Level"]["Entities"] = entities_chunk()["Entities"]
        d = chunk_data(region)
        self.assertTrue(matches("Entities contains zombie AND #Entities = 1", d))
        self.assertFalse(matches("#Entities = 0", d))
        self.assertTrue(matches("#ProtoEntities = 0", d))
        self.assertTrue(matches("Status = minecraft:full", d))
        self.assertFalse(matches("Status != full", d))
        self.assertFalse(matches("Status = example:full", d))

        # 独立实体区块存在时不重复计入地形文件中的旧数据。
        d = chunk_data(region, entities_chunk(ids=("minecraft:cow",)))
        self.assertTrue(matches("Entities contains cow AND #Entities = 1", d))
        self.assertFalse(matches("Entities contains zombie", d))
        self.assertTrue(matches("#Entities = 0", chunk_data(region, entities_chunk(ids=()))))

    def test_entities_without_file(self):
        d = chunk_data(modern_chunk())
        self.assertFalse(matches("Entities contains minecraft:zombie", d))
        self.assertTrue(matches("Entities !contains minecraft:zombie", d))


class ParserTests(unittest.TestCase):
    def test_roundtrip_of_valid_expressions(self):
        for text in (
            "DataVersion = 3465",
            "DataVersion = 3465 AND xPos > 0",
            "Status = full OR Status = features",
            "(Status = full OR Status = features) AND DataVersion > 3000",
            "!(Status = full)",
            'Palette contains "minecraft:oak_log,minecraft:stone"',
            "InhabitedTime >= 1h30m AND #Entities < 10",
        ):
            with self.subTest(text=text):
                group = parse(text)
                self.assertEqual(str(parse(str(group))), str(group))

    def test_chained_and_or(self):
        group = parse("xPos = 1 AND yPos = 2 OR zPos = 3 AND DataVersion = 4")
        self.assertEqual(len(group.children), 4)
        self.assertEqual([c.operator for c in group.children], ["AND", "AND", "OR", "AND"])

    def test_quoted_value_with_escapes(self):
        group = parse('Palette = "a\\"b"')
        self.assertEqual(group.children[0].value, ('minecraft:a"b',))
        self.assertEqual(str(parse(str(group))), str(group))

    def test_errors(self):
        cases = {
            "": "空",
            "()": "空",
            "!( )": "空",
            "(())": "空",
            "xPos = 99 OR ()": "空",
            "xPos = 1 AND ( )": "空",
            "Nope = 1": "没有这个过滤字段",
            "DataVersion": "没有这个比较符",
            "DataVersion contains 1": "不支持比较符",
            "DataVersion = ": "缺少值",
            "DataVersion=1": "没有这个过滤字段",           # 必须用空格分开
            "DataVersion = 1 and xPos = 0": "只认 AND / OR",
            "!DataVersion = 1": "只有整组可以取反",
            "(DataVersion = 1": "缺少右括号",
            "DataVersion = 1 )": "多余内容",
            "DataVersion = 1 AND": "没有这个过滤字段",
            "DataVersion = abc": "值有问题",
            'Palette contains "unterminated': "引号没有闭合",
            'Palette contains "a\\q"': "不支持的转义",
            'Palette contains "minecraft:oak_log" extra': "只认 AND / OR",
        }
        for text, fragment in cases.items():
            with self.subTest(text=text):
                with self.assertRaises(ParseError) as cm:
                    parse(text)
                self.assertIn(fragment, str(cm.exception))

    def test_unquoted_underscore_is_a_known_quirk(self):
        # Java 版同样只允许 [a-zA-Z0-9,-+:]：不带引号的 oak_log 会被截断
        with self.assertRaises(ParseError):
            parse("Palette contains minecraft:oak_log")
        parse('Palette contains "minecraft:oak_log"')

    def test_duration_parsing(self):
        self.assertEqual(parse_duration("30s"), 30)
        self.assertEqual(parse_duration("1h30m"), 5400)
        self.assertEqual(parse_duration("2d"), 172800)
        self.assertEqual(parse_duration("1 year"), 31536000)
        self.assertEqual(parse_duration("3 minutes"), 180)
        for bad in ("abc", "1h junk", ""):
            with self.assertRaises(FilterError):
                parse_duration(bad)


class GroupSemanticsTests(unittest.TestCase):
    """Group.matches 逐行照搬 Java GroupFilter：AND 从左往右，遇到假就跳过后面的 AND。"""

    def setUp(self):
        self.d = chunk_data(modern_chunk(dv=1, x=0, z=0, y=64))
        self.assertTrue(matches("xPos = 0", self.d))
        self.assertTrue(matches("yPos = 64", self.d))
        self.assertFalse(matches("DataVersion = 2", self.d))

    def test_and_or_precedence_matches_java(self):
        self.assertTrue(matches("xPos = 0 AND DataVersion = 1", self.d))
        self.assertFalse(matches("xPos = 0 AND DataVersion = 2", self.d))
        self.assertTrue(matches("xPos = 9 OR DataVersion = 1", self.d))
        # A AND B OR C = (A ∧ B) ∨ C
        self.assertTrue(matches("xPos = 0 AND DataVersion = 2 OR yPos = 64", self.d))
        self.assertFalse(matches("xPos = 9 AND DataVersion = 1 OR yPos = 1", self.d))
        # A OR B AND C = A ∨ (B ∧ C)
        self.assertFalse(matches("xPos = 9 OR DataVersion = 2 AND yPos = 64", self.d))
        self.assertTrue(matches("xPos = 0 OR DataVersion = 2 AND yPos = 1", self.d))

    def test_groups_and_negation(self):
        self.assertTrue(matches("!(xPos = 9)", self.d))
        self.assertFalse(matches("!(xPos = 0)", self.d))
        self.assertFalse(matches("!(xPos = 0 OR DataVersion = 2)", self.d))
        self.assertTrue(matches("!(xPos = 9 OR DataVersion = 2)", self.d))
        self.assertTrue(matches("(xPos = 0 OR DataVersion = 2) AND yPos = 64", self.d))

    def test_nested_negated_group(self):
        self.assertTrue(matches("!((xPos = 0 AND yPos = 64) OR xPos = 9)", self.d) is False)
        self.assertTrue(matches("!((xPos = 1 AND yPos = 64) OR xPos = 9)", self.d))


class ApplyTests(unittest.TestCase):
    """在真实的区域文件上跑：region/entities/poi 三个目录 + 过滤 + 选区限制。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="mca-filters-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "world"
        for kind in ("region", "entities", "poi"):
            (self.root / kind).mkdir(parents=True)
        region = Region.open(self.root / "region" / "r.0.0.mca")
        region.set_chunk(0, modern_chunk(blocks=("minecraft:oak_log",), x=0, z=0),
                         timestamp=100)
        region.set_chunk(1, modern_chunk(blocks=("minecraft:stone",), x=1, z=0),
                         compression=C.GZIP, timestamp=200)
        region.set_chunk(2, flattened_chunk(blocks=("minecraft:oak_log",), x=2, z=0))
        region.set_chunk(3, modern_chunk(blocks=("minecraft:oak_log",), x=3, z=0),
                         compression=C.LZ4, timestamp=300)
        region.save()
        entities = Region.open(self.root / "entities" / "r.0.0.mca")
        entities.set_chunk(0, entities_chunk())
        entities.save()

    def regions(self):
        return DimensionRegions(self.root)

    def test_palette_filter_over_a_real_world(self):
        result = apply(self.regions(), 'Palette contains "minecraft:oak_log"')
        self.assertEqual(sorted(result.selection), [(0, 0), (2, 0), (3, 0)])
        self.assertEqual(result.count, 3)
        self.assertEqual(result.unreadable, [])

    def test_entities_and_compression_filters(self):
        self.assertEqual(list(apply(self.regions(), "Entities contains minecraft:zombie").selection),
                         [(0, 0)])
        self.assertEqual(list(apply(self.regions(), "Compression = lz4").selection), [(3, 0)])
        self.assertEqual(list(apply(self.regions(), "Compression = gzip").selection), [(1, 0)])
        self.assertEqual(list(apply(self.regions(), "Timestamp = 100").selection), [(0, 0)])

    def test_bounds_limit_the_scan(self):
        bounds = Selection()
        bounds.add_chunk(2, 0)
        result = apply(self.regions(), 'Palette contains "minecraft:oak_log"', bounds=bounds)
        self.assertEqual(list(result.selection), [(2, 0)])
        self.assertTrue(bounds.inverted is False)

    def test_bounds_union_of_regions(self):
        bounds = Selection()
        bounds.add_chunk(0, 0)
        bounds.add_chunk(1, 0)
        result = apply(self.regions(), "DataVersion > 0", bounds=bounds)
        self.assertEqual(sorted(result.selection), [(0, 0), (1, 0)])

    def test_unreadable_chunk_is_reported_not_fatal(self):
        region = Region.open(self.root / "region" / "r.0.0.mca")
        region.slots[5] = Slot(C.ZLIB, b"this is not zlib at all", 1)
        region.save()
        result = apply(self.regions(), 'Palette contains "minecraft:oak_log"')
        self.assertEqual(sorted(result.selection), [(0, 0), (2, 0), (3, 0)])
        self.assertEqual([(x, z) for x, z, _ in result.unreadable], [(5, 0)])

    def test_empty_expression_is_an_error(self):
        with self.assertRaises(ParseError):
            apply(self.regions(), "")

    def test_broken_region_file_does_not_abort_the_scan(self):
        # 区域文件头被截断：这个文件跳过，记进 broken_regions，其它区域照常扫
        (self.root / "region" / "r.1.0.mca").write_bytes(b"\0" * 100)
        result = apply(self.regions(), 'Palette contains "minecraft:oak_log"')
        self.assertEqual(sorted(result.selection), [(0, 0), (2, 0), (3, 0)])
        self.assertEqual([(x, z) for x, z, _ in result.broken_regions], [(1, 0)])

    def test_missing_region_directory_yields_nothing(self):
        empty = Path(self._tmp.name) / "nowhere"
        empty.mkdir()
        result = apply(DimensionRegions(empty), "DataVersion > 0")
        self.assertEqual(result.count, 0)

    def test_region_coords_only_lists_valid_names(self):
        (self.root / "region" / "notes.txt").write_text("x", encoding="utf-8")
        (self.root / "region" / "r.1.-2.mca").write_bytes(bytes(8192))
        self.assertEqual(self.regions().region_coords(), [(0, 0), (1, -2)])


if __name__ == "__main__":
    unittest.main()
