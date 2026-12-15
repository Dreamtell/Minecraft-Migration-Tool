# core/mca/terrain.py
"""区块地表着色：给每个区块算一个 RGB 颜色，用于「区块管理」的分布图。

数据来源
    颜色表来自 MCA Selector（MIT，Querz）的
    `mapping/java_1_20/colors_23w12a.json` 和 `mapping/color_properties.json`，
    放在 core/mca/data/ 下随程序分发。表里是每个方块的平均贴图色；草方块、
    树叶、水这类方块存的是灰度色 + 一个染色标记，真正上色时再乘生物群系的
    颜色（这里统一用平原，避免为了取生物群系再解一遍 biome 调色板）。

取色方式
    和 MCA Selector 的 ChunkRenderer 一样，不看 Heightmaps（这个整合包的存档里
    高度图和实际地表对不上），而是从区块最上面一节往下找，取第一列不透明方块。
    一个区块取 5 列（中心 + 四角偏内），把颜色平均成一个像素。

只支持 1.13+ 的调色板格式（sections + block_states.palette / 旧版 Palette）。
更老的数字 ID 格式没有方块名，返回 None，由界面回退成纯色点。
"""

import base64
import json
import struct
from pathlib import Path

# Java 版 BlockColor 的属性位
TRANSPARENT = 0x01
GRASS_TINT = 0x02
FOLIAGE_TINT = 0x04
WATER = 0x08
FOLIAGE = 0x10
STATIC_TINT = 0x20
STATIC_COLOR = 0x40
DRY_FOLIAGE_TINT = 0x80
TINTED = GRASS_TINT | FOLIAGE_TINT | WATER | DRY_FOLIAGE_TINT

DEFAULT_BIOME = "minecraft:plains"
FALLBACK_COLOR = 0x8B8B8B          # 模组方块不在表里时用的中性灰
MISSING_COLOR = 0xFFFFFF

_DATA_DIR = Path(__file__).resolve().parent / "data"
_TABLE_NAME = "colors_1_20.json"
_PROPERTIES_NAME = "color_properties_1_20.json"

# 一个区块里取样的列 (x, z)，都在 0..15 内
_SAMPLES = ((8, 8), (4, 4), (12, 4), (4, 12), (12, 12))

_palette = None                    # 进程内只读一次
_color_cache = {}                  # (name, properties_tuple) -> RGB


class TerrainPalette:
    """1.20 方块颜色表。线程内只读，扫描 worker 里可以放心共用。"""

    def __init__(self, data, properties=None):
        self._states = data.get("states") or {}
        self._colors = data.get("colors") or {}
        self._tints = data.get("tints") or {}
        props = properties or {}
        self.transparent = frozenset(props.get("transparent") or ())
        self.water = frozenset(props.get("water") or ())
        self.foliage = frozenset(props.get("foliage") or ())

    # ---------------------------------------------------------------- 颜色

    def state_key(self, properties):
        """和 Java 的 BlockStates.getState 一样，把方块属性编码成 BitSet 的 base64。

        JSON 里的键是 `BitSet.toByteArray()` 的 Base64（小端字节序）。
        """
        bits = 0
        for key, value in (properties or {}).items():
            index = (self._states.get(str(key)) or {}).get(str(value))
            if index is not None:
                bits |= 1 << int(index)
        if bits == 0:
            return ""
        width = (bits.bit_length() + 7) // 8
        return base64.b64encode(bits.to_bytes(width, "little")).decode("ascii")

    def block_color(self, name, properties=None, biome=None):
        """方块名 + 属性 + 生物群系 -> 0xRRGGBB。透明方块返回 None。"""
        name = str(name or "")
        if not name or name in self.transparent:
            return None
        props_tuple = tuple(sorted((str(k), str(v)) for k, v in (properties or {}).items()))
        biome = str(biome or "") or DEFAULT_BIOME
        cache_key = (name, props_tuple, biome)
        cached = _color_cache.get(cache_key)
        if cached is not None:
            return cached

        entry = self._colors.get(name)
        color, flags = self._resolve_entry(entry, props_tuple)
        if color is None:
            color, flags = MISSING_COLOR, 0
        if flags & TINTED:
            color = _apply_tint(color, self._tint_color(flags, biome))
        _color_cache[cache_key] = color
        return color

    def is_waterlogged(self, name, properties=None):
        """同 Java BlockStates.isWaterlogged：properties.waterlogged == true。"""
        props = dict(properties or {})
        return str(props.get("waterlogged", "")).lower() == "true"

    def _resolve_entry(self, entry, props_tuple):
        """处理三种条目：纯色字符串、{color,properties}、{states,default}。"""
        if entry is None:
            return None, 0
        if isinstance(entry, str):
            return _parse_hex(entry), 0
        if not isinstance(entry, dict):
            return None, 0
        if "color" in entry:
            return _parse_hex(entry.get("color")), int(entry.get("properties") or 0)
        if "states" in entry:
            key = self.state_key(dict(props_tuple))
            picked = (entry.get("states") or {}).get(key, entry.get("default"))
            return self._resolve_entry(picked, props_tuple)
        return None, 0

    def _tint_color(self, flags, biome=None):
        tints = self._tints.get(str(biome or "")) or self._tints.get(DEFAULT_BIOME) or ()
        if flags & GRASS_TINT:
            index = 0
        elif flags & FOLIAGE_TINT:
            index = 1
        elif flags & WATER:
            index = 2
        else:                              # DRY_FOLIAGE_TINT：表里只有 3 列，借用树叶色
            index = 1
        if index < len(tints):
            return _parse_hex(tints[index])
        return 0xFFFFFF


def _parse_hex(value):
    if isinstance(value, int):
        return value & 0xFFFFFF
    text = str(value or "").strip().lstrip("#")
    try:
        return int(text, 16) & 0xFFFFFF
    except ValueError:
        return None


def _apply_tint(color, tint):
    """同 MCA Selector 的 ColorMapping.applyTint：两个通道各自 >> 8 后相乘。"""
    red = ((tint >> 16 & 0xFF) * (color >> 16 & 0xFF)) >> 8
    green = ((tint >> 8 & 0xFF) * (color >> 8 & 0xFF)) >> 8
    blue = ((tint & 0xFF) * (color & 0xFF)) >> 8
    return (red << 16) | (green << 8) | blue


def load_palette():
    """读取随程序分发的颜色表；文件缺失/损坏时返回 None（界面回退纯色）。"""
    global _palette
    if _palette is not None:
        return _palette
    try:
        data = json.loads((_DATA_DIR / _TABLE_NAME).read_text(encoding="utf-8"))
        props_path = _DATA_DIR / _PROPERTIES_NAME
        properties = json.loads(props_path.read_text(encoding="utf-8")) \
            if props_path.exists() else {}
    except (OSError, ValueError):
        return None
    _palette = TerrainPalette(data, properties)
    return _palette


# ------------------------------------------------------------------ 取地表


def _sections(nbt):
    """1.18+ 在根上，1.13~1.17 在 Level 里。返回 [(Y, section), ...]。"""
    if nbt is None:
        return []
    level = nbt.get("Level")
    container = level if level is not None else nbt
    sections = container.get("sections")
    if sections is None:
        sections = container.get("Sections")
    out = []
    for section in sections or ():
        try:
            out.append((int(section.get("Y", 0)), section))
        except (TypeError, ValueError):
            continue
    return out


def _palette_entry(entry):
    """调色板的一项 -> (方块名, {属性: 值})。兼容 1.13 的字符串调色板。"""
    if hasattr(entry, "get"):
        name = str(entry.get("Name", ""))
        properties = entry.get("Properties")
        props = {}
        if properties is not None:
            for key in properties:
                props[str(key)] = str(properties[key])
        return name, props
    return str(entry), {}


def _section_data(section):
    """返回 (palette, data)。1.18+ 在 block_states 下，1.13~1.17 在 section 上。"""
    states = section.get("block_states")
    if states is not None:
        return states.get("palette"), states.get("data")
    return section.get("Palette"), section.get("BlockStates")


def _color_lookup(palette, entries):
    """调色板索引 -> RGB（透明/越界为 None），每个分区只算一次。"""
    colors = []
    for entry in entries:
        colors.append(palette.block_color(*_palette_entry(entry)))
    return colors


def chunk_terrain_color(nbt, palette=None):
    """返回这个区块的 0xRRGGBB 地表色；没有可用方块数据时返回 None。"""
    palette = palette or load_palette()
    if palette is None:
        return None
    sections = _sections(nbt)
    if not sections:
        return None
    sections.sort(key=lambda item: item[0], reverse=True)

    pending = list(_SAMPLES)
    colors = []
    for _, section in sections:
        if not pending:
            break
        entries, data = _section_data(section)
        if not entries:
            continue
        if data is None or len(entries) == 1:
            # 整个分区只有一种方块：空气跳过，其它方块直接是这些列的地表
            color = palette.block_color(*_palette_entry(entries[0]))
            if color is None:
                continue
            colors.extend([color] * len(pending))
            pending.clear()
            break
        lookup = _color_lookup(palette, entries)
        bits = max(4, len(data) * 64 // 4096)
        per_long = 64 // bits
        mask = (1 << bits) - 1
        still = []
        for x, z in pending:
            found = None
            for local_y in range(15, -1, -1):
                index = (local_y * 256) + ((z & 15) * 16) + (x & 15)
                value = (int(data[index // per_long]) >> ((index % per_long) * bits)) & mask
                if value < len(lookup):
                    found = lookup[value]
                    if found is not None:
                        break
            if found is None:
                still.append((x, z))
            else:
                colors.append(found)
        pending = still

    if not colors:
        return None
    count = len(colors)
    red = sum(color >> 16 & 0xFF for color in colors) // count
    green = sum(color >> 8 & 0xFF for color in colors) // count
    blue = sum(color & 0xFF for color in colors) // count
    return (red << 16) | (green << 8) | blue


# ------------------------------------------------------------------ 紧凑编码

COLOR_BYTES = 1024 * 4                 # 一个区域 32×32 个区块，每块 4 字节 ARGB


def region_color_bytes(colors):
    """{区块序号: RGB} -> 4096 字节的 ARGB little-endian，给界面直接 frombuffer。"""
    buf = bytearray(COLOR_BYTES)
    for index, rgb in colors.items():
        struct.pack_into("<I", buf, index * 4, 0xFF000000 | (int(rgb) & 0xFFFFFF))
    return bytes(buf)
