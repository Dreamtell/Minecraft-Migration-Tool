# core/mca/maprender.py
"""MCA Selector 风格的地图渲染：1 方块 = 1 像素。

一个区域固定 512×512 像素（32×32 个区块，每区块 16×16 列）。渲染顺序：
  1. ``render_chunk`` 从最高 section 往下，逐列找最上层不透明方块，写入
     ``RegionBuffers`` 的颜色、地表高度、水底颜色和水面高度；
  2. ``compose_region`` 对 512×512 做坡度和海拔明暗（水面做水底混色）；
  3. ``write_region_cache`` 写出 z1/z2/z4/z8 四张地形图和一张 z16 区块存在性图，
     界面用 ``load_region_tile`` 直接读，不在 UI 线程解析 NBT。

位解包严格按 Java 的 long 索引：每个 long 从最低位开始存 index，
``index = y*256 + z*16 + x``。nbtlib 的 LongArray 是 ``>i8``，必须先
``astype(np.uint64)`` 转成本机字节序，否则整体位序会反。
"""

import functools
import hashlib
import math
import zlib
from pathlib import Path

import numpy as np

from . import terrain

REGION_PX = 512
CHUNK_PX = 16
SIZE_IN_CHUNKS = 32
DEFAULT_HEIGHT = 319

ALL_CHUNK_BITS = (1 << 1024) - 1
HEADER_COLOR = 0xFF00A300


class RegionBuffers:
    __slots__ = ("color", "terrain_h", "water_rgb", "water_h", "touched", "raw_color")

    def __init__(self):
        self.color = np.zeros((REGION_PX, REGION_PX), dtype=np.uint32)
        self.terrain_h = np.zeros((REGION_PX, REGION_PX), dtype=np.int16)
        self.water_rgb = np.zeros((REGION_PX, REGION_PX), dtype=np.uint32)
        self.water_h = np.zeros((REGION_PX, REGION_PX), dtype=np.int16)
        self.touched = np.zeros((REGION_PX, REGION_PX), dtype=bool)
        self.raw_color = None


def new_buffers():
    return RegionBuffers()


# ------------------------------------------------------------------ 位解包


def _as_u64(data):
    if data is None:
        return np.zeros(0, dtype=np.uint64)
    array = np.asarray(data, dtype=np.int64).reshape(-1)
    # LongArray 是 >i8；astype 会按数值转换成本机 uint64，.view(uint8) 才是小端。
    return array.astype(np.uint64)


def unpack_indices(data, count, bits=None, *, legacy_continuous=False):
    """LongArray -> count 个索引。

    ``legacy_continuous`` 对应 1.13–1.15（DataVersion < 2529）的连续位流：
    一个索引可以跨两个 long。1.16+ 之后（包括 1.18/1.20）改成“每个 long
    只放 floor(64/bits) 个索引，绝不跨 long”，必须用 ``index // per`` 和
    ``(index % per) * bits`` 取值；两者在 5/6/7 bit 时结果完全不同。
    """
    array = _as_u64(data)
    if count <= 0:
        return np.zeros(0, dtype=np.uint16)
    if bits is None:
        bits = max(4, array.size * 64 // count) if array.size else 4
    if array.size == 0 or bits <= 0:
        return np.zeros(count, dtype=np.uint16)
    if bits == 4 and count == 4096 and array.size * 8 == count // 2:
        raw = array.view(np.uint8)
        out = np.empty((raw.size, 2), dtype=np.uint8)
        out[:, 0] = raw & 0x0F
        out[:, 1] = raw >> 4
        return out.reshape(-1).astype(np.uint16)
    if legacy_continuous:
        raw = array.view(np.uint8)
        stream = np.unpackbits(raw, bitorder="little")
        need = count * bits
        if stream.size < need:
            stream = np.concatenate(
                [stream, np.zeros(need - stream.size, dtype=np.uint8)])
        stream = stream[:need].reshape(count, bits).astype(np.uint32)
        weights = (np.uint32(1) << np.arange(bits, dtype=np.uint32))
        return (stream * weights).sum(axis=1).astype(np.uint16)

    per_long = 64 // bits
    if per_long <= 0:                      # 超过 64 位的调色板不可能存在
        return np.zeros(count, dtype=np.uint16)
    index = np.arange(count, dtype=np.int64)
    shifts = ((index % per_long) * bits).astype(np.uint64)
    mask = np.uint64((1 << bits) - 1)
    values = (array[index // per_long] >> shifts) & mask
    return values.astype(np.uint16)


# ------------------------------------------------------------------ section


def _biome_volume(section):
    """返回 shape=(4,4,4) 的生物群系名字（y,z,x）。"""
    compound = section.get("biomes")
    if compound is None:
        return np.full((4, 4, 4), "", dtype=object)
    palette = compound.get("palette")
    names = [str(entry) for entry in (palette or ())]
    if not names:
        names = [""]
    data = compound.get("data")
    if data is None:
        indices = np.zeros(64, dtype=np.uint16)
    else:
        arr = _as_u64(data)
        biome_bits = int(arr.size)              # Java: biomes.length >> 3 = long 数
        indices = unpack_indices(data, 64, bits=biome_bits)
    position = np.clip(indices.reshape(4, 4, 4), 0, len(names) - 1)
    lookup = np.asarray(names, dtype=object)
    return lookup[position]


def _section_arrays(section, palette, legacy_continuous=False):
    entries, data = terrain._section_data(section)
    if not entries:
        return None
    parsed = [terrain._palette_entry(entry) for entry in entries]
    names = [item[0] for item in parsed]
    props = [item[1] for item in parsed]
    if data is None:
        # 单方块 palette 没有 data：整节都是这一个方块。空气/透明方块占多数的
        # 空 section 直接跳过，别为它解 4096 个索引、算 64 个群系再查颜色。
        if len(names) == 1:
            name, prop = names[0], props[0]
            if (name in palette.transparent and name not in palette.water
                    and not palette.is_waterlogged(name, prop)):
                return None
        indices = np.zeros(4096, dtype=np.uint16)
    else:
        indices = unpack_indices(data, 4096, legacy_continuous=legacy_continuous)
    indices = indices.reshape(16, 16, 16)       # (y, z, x)
    transparent = np.asarray([name in palette.transparent for name in names], dtype=bool)
    water = np.asarray([name in palette.water for name in names], dtype=bool)
    waterlogged = np.asarray(
        [palette.is_waterlogged(name, prop) for name, prop in zip(names, props)], dtype=bool)
    biomes = _biome_volume(section)
    return names, props, indices, transparent, water, waterlogged, biomes


def _colour_lookup(palette, names, props, biomes, entry_index, biome_pos):
    """取 (palette_index, biome_position) 对应的 ARGB；只计算用到的组合。"""
    if entry_index.size == 0:
        return np.zeros(0, dtype=np.uint32)
    entry_index = entry_index.astype(np.int64)
    biome_pos = biome_pos.astype(np.int64)
    n_biomes = int(biome_pos.max()) + 1 if biome_pos.size else 1
    flat = entry_index * max(1, n_biomes) + biome_pos
    unique = np.unique(flat)
    lut = np.zeros((len(names) * max(1, n_biomes),), dtype=np.uint32)
    biome_names = np.empty(max(1, n_biomes), dtype=object)
    # 由 flat 反推 biome 名字；biome_pos 是 _biome_position 的结果
    # 这里直接由调用方传入的 biomes 建名字表更简单，见 _biome_position。
    # 用 biomes 的取值集合建表。
    values, first = np.unique(biomes.reshape(-1).astype(str), return_index=True)
    # values 的顺序与 _biome_position 的排序一致
    for position, value in enumerate(values):
        if position < len(biome_names):
            biome_names[position] = value
    for item in unique:
        item = int(item)
        entry = item // max(1, n_biomes)
        biome = item % max(1, n_biomes)
        if entry >= len(names):
            continue
        biome_name = biome_names[biome] if biome < len(biome_names) else terrain.DEFAULT_BIOME
        rgb = palette.block_color(names[entry], props[entry], biome_name)
        lut[item] = (0xFF000000 | int(rgb)) if rgb is not None else 0
    return lut[flat]


def _biome_position(biomes):
    values = sorted({str(value) for value in biomes.reshape(-1)})
    lookup = {value: index for index, value in enumerate(values)}
    out = np.zeros((4, 4, 4), dtype=np.uint8)
    for name, index in lookup.items():
        out[biomes == name] = index
    return out, values


def _water_argb(palette, biome_name):
    rgb = palette.block_color("minecraft:water", {}, biome_name)
    return 0xFF000000 | int(rgb) if rgb is not None else 0xFF2B519C


def _write_columns(bufs, chunk_x, chunk_z, xs, zs, color, terrain_h,
                   water_rgb, water_h):
    if xs.size == 0:
        return
    shape = np.asarray(xs).shape

    def spread(value, dtype):
        array = np.asarray(value, dtype=dtype)
        if array.ndim == 0:
            return np.full(shape, array.item(), dtype=dtype)
        return array

    color = spread(color, np.uint32)
    terrain_h = spread(terrain_h, np.int16)
    water_rgb = spread(water_rgb, np.uint32)
    water_h = spread(water_h, np.int16)
    px = (int(chunk_x) & 31) * CHUNK_PX + xs
    py = (int(chunk_z) & 31) * CHUNK_PX + zs
    valid = color != 0
    if not valid.any():
        return
    px, py = px[valid], py[valid]
    bufs.color[py, px] = color[valid] | np.uint32(0xFF000000)
    bufs.terrain_h[py, px] = terrain_h[valid]
    bufs.water_rgb[py, px] = water_rgb[valid]
    bufs.water_h[py, px] = water_h[valid]
    bufs.touched[py, px] = True


def _write_bottom(bufs, chunk_x, chunk_z, xs, zs, terrain_h, water_rgb):
    """只更新水底高度/颜色；水面像素颜色保持不变。"""
    if xs.size == 0:
        return
    px = (int(chunk_x) & 31) * CHUNK_PX + xs
    py = (int(chunk_z) & 31) * CHUNK_PX + zs
    bufs.terrain_h[py, px] = np.asarray(terrain_h, dtype=np.int16)
    bufs.water_rgb[py, px] = np.asarray(water_rgb, dtype=np.uint32)


def _legacy_continuous(nbt):
    """1.13–1.15 的调色板是连续位流；1.16（2529）起按 long 对齐。"""
    try:
        data_version = int(nbt.get("DataVersion") or 0)
    except (TypeError, ValueError):
        data_version = 0
    return 0 < data_version < 2529


def _render_layer(nbt, chunk_x, chunk_z, bufs, palette, height, legacy):
    """只画 y=height 这一层（Java drawLayer）；没有该 section 就留空。"""
    section_y = int(height) >> 4
    local_y = int(height) & 0xF
    section = None
    for sy, candidate in terrain._sections(nbt):
        if int(sy) == section_y:
            section = candidate
            break
    if section is None:
        return 0
    arrays = _section_arrays(section, palette, legacy_continuous=legacy)
    if arrays is None:
        return 0
    names, props, indices, transparent, _water, _waterlogged, biomes = arrays
    n_entries = len(names)
    if not n_entries:
        return 0
    row = indices[local_y]
    safe = np.clip(row, 0, n_entries - 1)
    opaque = (~transparent[safe]) & (row < n_entries)
    if not opaque.any():
        return 0
    zs, xs = np.nonzero(opaque)
    ti = safe[zs, xs].astype(np.int64)
    biome_pos, biome_values = _biome_position(biomes)
    bpos = biome_pos[local_y >> 2, zs >> 2, xs >> 2].astype(np.int64)
    colour = _colour_lookup(palette, names, props, biomes, ti, bpos)
    use = colour != 0
    _write_columns(bufs, chunk_x, chunk_z, xs[use], zs[use], colour[use],
                   np.full(use.sum(), height, dtype=np.int16), 0,
                   np.full(use.sum(), height, dtype=np.int16))
    return int(use.sum())


def _render_caves(nbt, chunk_x, chunk_z, bufs, palette, height, legacy):
    """Java drawCaves：跳过表层实心块，画第一处空气之下的第一个实心方块。"""
    section_limit = int(height) >> 4
    sections = []
    for sy, section in terrain._sections(nbt):
        sy = int(sy)
        if sy > section_limit:
            continue
        arrays = _section_arrays(section, palette, legacy_continuous=legacy)
        if arrays is not None:
            sections.append((sy, arrays))
    if not sections:
        return 0
    sections.sort(key=lambda item: item[0], reverse=True)

    hits = []
    for z in range(16):
        for x in range(16):
            ignored = 0
            done = False
            for section_y, arrays in sections:
                names, props, indices, transparent, _water, _wl, biomes = arrays
                n_entries = len(names)
                if not n_entries:
                    continue
                start = 15
                if section_y == section_limit:
                    start = int(height) & 0xF
                for local_y in range(start, -1, -1):
                    value = int(indices[local_y, z, x])
                    name = names[value] if value < n_entries else ""
                    solid = (bool(name) and not bool(transparent[value])
                             and name not in palette.foliage)
                    if solid:
                        if done:
                            biome_pos, biome_values = _biome_position(biomes)
                            bpos = biome_pos[local_y >> 2, z >> 2, x >> 2]
                            bname = biome_values[int(bpos)]
                            rgb = palette.block_color(
                                name, props[value] if value < len(props) else None, bname)
                            if rgb is not None:
                                hits.append((x, z, section_y * 16 + local_y,
                                             int(rgb) & 0xFFFFFF))
                            break
                        ignored += 1
                    elif ignored > 0:
                        done = True
                else:
                    continue
                break

    if not hits:
        return 0
    xs = np.asarray([item[0] for item in hits], dtype=np.int64)
    zs = np.asarray([item[1] for item in hits], dtype=np.int64)
    hs = np.asarray([item[2] for item in hits], dtype=np.int16)
    colours = np.asarray([0xFF000000 | item[3] for item in hits], dtype=np.uint32)
    _write_columns(bufs, chunk_x, chunk_z, xs, zs, colours, hs, 0, hs)
    return len(hits)


def render_chunk(nbt, chunk_x, chunk_z, bufs, palette=None,
                 height=DEFAULT_HEIGHT, shade_water=True, caves=False,
                 layer_only=False):
    """把一个区块的 16×16 列写进 bufs，返回写入的列数。

    height 是 Java 的 renderHeight：普通模式只看该 Y 及以下；layer_only 只画
    y=height 这一层；caves 跳过表层、画第一处空气下方。caves 优先于 layer_only。
    """
    palette = palette or terrain.load_palette()
    if palette is None or nbt is None:
        return 0
    legacy = _legacy_continuous(nbt)
    if caves:
        return _render_caves(nbt, chunk_x, chunk_z, bufs, palette, height, legacy)
    if layer_only:
        return _render_layer(nbt, chunk_x, chunk_z, bufs, palette, height, legacy)

    section_limit = int(height) >> 4
    sections = [(int(y), section) for y, section in terrain._sections(nbt)
                if int(y) <= section_limit]
    if not sections:
        return 0
    sections.sort(key=lambda item: item[0], reverse=True)

    filled = np.zeros((16, 16), dtype=bool)
    water_cols = np.zeros((16, 16), dtype=bool)
    written = 0

    for section_y, section in sections:
        arrays = _section_arrays(section, palette, legacy_continuous=legacy)
        if arrays is None:
            continue
        names, props, indices, transparent, water, waterlogged, biomes = arrays
        n_entries = len(names)
        safe = np.clip(indices, 0, max(0, n_entries - 1))
        opaque = (~transparent[safe]) & (indices < n_entries)
        if section_y == section_limit:
            cap = int(height) & 0xF
            if cap < 15:
                opaque[cap + 1:] = False
        if not opaque.any() and not water_cols.any():
            continue

        biome_pos, biome_values = _biome_position(biomes)

        # 1) 未填列：找本节最高不透明方块
        if (~filled).any() and opaque.any():
            rev = opaque[::-1]
            has = rev.any(axis=0)
            top_rel = np.argmax(rev, axis=0)
            top_y = (15 - top_rel).astype(np.int16)
            new = has & ~filled
            if new.any():
                zs, xs = np.nonzero(new)
                ty = top_y[zs, xs].astype(np.int64)
                ti = safe[ty, zs, xs].astype(np.int64)
                bpos = biome_pos[ty >> 2, zs >> 2, xs >> 2].astype(np.int64)
                bname = np.asarray(biome_values, dtype=object)[bpos]
                colour = _colour_lookup(palette, names, props, biomes, ti, bpos)
                base = section_y * 16 + ty
                is_water = water[ti]
                is_wl = waterlogged[ti] & ~is_water
                normal = ~is_water & ~is_wl
                if normal.any():
                    _write_columns(bufs, chunk_x, chunk_z, xs[normal], zs[normal],
                                   colour[normal], base[normal], 0, base[normal])
                    filled[zs[normal], xs[normal]] = True
                    written += int(normal.sum())
                if is_wl.any():
                    wx = xs[is_wl]
                    wz = zs[is_wl]
                    wcolour = np.asarray(
                        [_water_argb(palette, bname[i]) for i in range(len(bname))],
                        dtype=np.uint32)[is_wl]
                    _write_columns(bufs, chunk_x, chunk_z, wx, wz, wcolour,
                                   base[is_wl] - 1, colour[is_wl], base[is_wl])
                    filled[wz, wx] = True
                    written += int(is_wl.sum())
                if is_water.any():
                    wx = xs[is_water]
                    wz = zs[is_water]
                    wcolour = np.asarray(
                        [_water_argb(palette, bname[i]) for i in range(len(bname))],
                        dtype=np.uint32)[is_water]
                    _write_columns(bufs, chunk_x, chunk_z, wx, wz, wcolour,
                                   base[is_water], 0, base[is_water])
                    water_cols[wz, wx] = True
                    filled[wz, wx] = True
                    written += int(is_water.sum())

        # 2) 已经找到水面的列：往下找第一块非水的不透明方块
        if water_cols.any() and opaque.any():
            non_water = opaque & ~water[safe]
            cand = non_water & water_cols[None, :, :]
            if cand.any():
                rev = cand[::-1]
                has_bottom = rev.any(axis=0)
                bottom_y = (15 - np.argmax(rev, axis=0)).astype(np.int64)
                hit = has_bottom & water_cols
                if hit.any():
                    zs, xs = np.nonzero(hit)
                    by = bottom_y[zs, xs]
                    bi = safe[by, zs, xs].astype(np.int64)
                    bpos = biome_pos[by >> 2, zs >> 2, xs >> 2].astype(np.int64)
                    bottom_colour = _colour_lookup(
                        palette, names, props, biomes, bi, bpos)
                    _write_bottom(bufs, chunk_x, chunk_z, xs, zs,
                                  section_y * 16 + by, bottom_colour)
                    water_cols[zs, xs] = False

        # 每一列都已经有地表、也没有待找水底的列：下面的 section 不必再看
        if not (~filled).any() and not water_cols.any():
            break

    return int(filled.sum())


# ------------------------------------------------------------------ 明暗


def _shade_arrays(color, terrain_h, water_rgb, water_h, *,
                  shade=True, shade_water=True, shade_altitude=True):
    """原地给一张 size×size 的 ARGB 图加明暗；与 TileImage.shade 对齐。"""
    if color.size == 0 or not shade:
        return
    mask = color != 0
    if not mask.any():
        return
    if not shade_water:
        water_h = terrain_h.copy()
    h = water_h.astype(np.int32)
    th = terrain_h.astype(np.int32)
    water_mask = mask & (th != h)
    if water_mask.any():
        ratio = (0.5 - 0.5 / 40.0 * (h - th)).astype(np.float32)
        surface = color
        bottom = water_rgb
        sr = ((surface >> 16) & 0xFF).astype(np.float32)
        sg = ((surface >> 8) & 0xFF).astype(np.float32)
        sb = (surface & 0xFF).astype(np.float32)
        br = ((bottom >> 16) & 0xFF).astype(np.float32)
        bg = ((bottom >> 8) & 0xFF).astype(np.float32)
        bb = (bottom & 0xFF).astype(np.float32)
        r = (sr * (1.0 - ratio) + br * ratio).astype(np.uint32)
        g = (sg * (1.0 - ratio) + bg * ratio).astype(np.uint32)
        b = (sb * (1.0 - ratio) + bb * ratio).astype(np.uint32)
        blended = (np.uint32(0xFF000000) | (r << 16) | (g << 8) | b)
        color[water_mask] = blended[water_mask]

    land = mask & ~water_mask
    if not land.any():
        return
    size = h.shape[0]
    x_shade = np.empty_like(h)
    x_shade[:, 0] = h[:, 1] - h[:, 0]
    x_shade[:, -1] = h[:, -1] - h[:, -2]
    if size > 2:
        x_shade[:, 1:-1] = (h[:, 2:] - h[:, :-2]) * 2
    z_shade = np.empty_like(h)
    z_shade[0, :] = h[1, :] - h[0, :]
    z_shade[-1, :] = h[-1, :] - h[-2, :]
    if size > 2:
        z_shade[1:-1, :] = (h[2:, :] - h[:-2, :]) * 2
    shade_value = np.clip(x_shade + z_shade, -8, 8).astype(np.float32)
    altitude = 0.0
    if shade_altitude:
        altitude = np.clip((h - 64) * (12.0 / 256.0), -4.0, 12.0)
    amount = ((shade_value + altitude) * 8.0).astype(np.int32)
    r = np.clip(((color >> 16) & 0xFF).astype(np.int32) + amount, 0, 255)
    g = np.clip(((color >> 8) & 0xFF).astype(np.int32) + amount, 0, 255)
    b = np.clip((color & 0xFF).astype(np.int32) + amount, 0, 255)
    shaded = (np.uint32(0xFF000000) | (r.astype(np.uint32) << 16)
              | (g.astype(np.uint32) << 8) | b.astype(np.uint32))
    color[land] = shaded[land]


def _flat_shade(color, terrain_h):
    """Java 洞穴模式的 flatShade：只用高度，不做坡度/水底混色。"""
    mask = color != 0
    if not mask.any():
        return
    altitude = np.trunc(terrain_h.astype(np.float32) / 4.0).astype(np.int32)
    amount = np.clip(altitude, -50, 50) * 4
    r = np.clip(((color >> 16) & 0xFF).astype(np.int32) + amount, 0, 255)
    g = np.clip(((color >> 8) & 0xFF).astype(np.int32) + amount, 0, 255)
    b = np.clip((color & 0xFF).astype(np.int32) + amount, 0, 255)
    shaded = (np.uint32(0xFF000000) | (r.astype(np.uint32) << 16)
              | (g.astype(np.uint32) << 8) | b.astype(np.uint32))
    color[mask] = shaded[mask]


def compose_region(bufs, shade=True, shade_water=True, shade_altitude=True,
                   caves=False, layer_only=False):
    if bufs.raw_color is None:
        bufs.raw_color = bufs.color.copy()
    if layer_only:
        return
    if caves:
        _flat_shade(bufs.color, bufs.terrain_h)
        return
    _shade_arrays(bufs.color, bufs.terrain_h, bufs.water_rgb, bufs.water_h,
                  shade=shade, shade_water=shade_water,
                  shade_altitude=shade_altitude)


def lod_pixels(bufs, zoom, caves=False, layer_only=False):
    zoom = int(zoom)
    if zoom <= 1:
        return bufs.color.copy()
    raw = bufs.raw_color if bufs.raw_color is not None else bufs.color
    color = raw[::zoom, ::zoom].copy()
    terrain_h = bufs.terrain_h[::zoom, ::zoom].copy()
    if layer_only:
        return color
    if caves:
        _flat_shade(color, terrain_h)
        return color
    water_rgb = bufs.water_rgb[::zoom, ::zoom].copy()
    water_h = bufs.water_h[::zoom, ::zoom].copy()
    _shade_arrays(color, terrain_h, water_rgb, water_h)
    return color


def header_pixels(indices, color=HEADER_COLOR):
    out = np.zeros((32, 32), dtype=np.uint32)
    for index in indices:
        index = int(index)
        if 0 <= index < 1024:
            out[index >> 5, index & 31] = np.uint32(color)
    return out


# ------------------------------------------------------------------ 缓存


def cache_dir():
    from utils.config import CONFIG_FILE
    return Path(CONFIG_FILE).parent / "map_cache"


def _dimension_key(dim_dir):
    """维度路径 -> 缓存目录名。同一路径会被地图高频查询，缓存住 resolve。"""
    return _dimension_key_cached(str(dim_dir))


@functools.lru_cache(maxsize=64)
def _dimension_key_cached(dim_dir):
    text = str(Path(dim_dir).expanduser().resolve())
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def render_key(height=DEFAULT_HEIGHT, layer_only=False, caves=False):
    """渲染模式键：Y / 仅此层 / 洞穴任一变化都必须换一套缓存。"""
    mode = "c" if caves else ("l" if layer_only else "t")
    return "v2_h%d_%s" % (int(height), mode)


def region_stamp(region_path):
    """区域文件的缓存指纹；文件不存在/读不到时返回 None。"""
    try:
        stat = Path(region_path).stat()
    except (OSError, TypeError, ValueError):
        return None
    return "%d.%d" % (stat.st_mtime_ns, stat.st_size)


def tile_path(cache_dir, dim_dir, region_x, region_z, zoom, key, stamp):
    return (_mode_folder(cache_dir, dim_dir, key) / ("z%d" % int(zoom))
            / ("r.%d.%d.%s.bin" % (int(region_x), int(region_z), stamp)))


def has_fresh_tile(cache_dir, dim_dir, region_x, region_z, zoom, key,
                   region_path):
    """磁盘上是否已有与区域文件 mtime+size 完全对应的贴图。

    只做一次 stat + 一次 exists，不读缓存内容；UI 用它跳过重复渲染。
    """
    stamp = region_stamp(region_path)
    if not stamp:
        return False
    return tile_path(cache_dir, dim_dir, region_x, region_z, zoom, key,
                     stamp).exists()


def _mode_folder(cache_dir, dim_dir, key):
    return Path(cache_dir) / _dimension_key(dim_dir) / str(key)


def clear_region_cache(cache_dir, dim_dir, region_x, region_z, key):
    """删掉某个区域在指定渲染模式下的所有缩放缓存。"""
    folder = _mode_folder(cache_dir, dim_dir, key)
    for old in folder.glob("z*/r.%d.%d.*.bin" % (int(region_x), int(region_z))):
        try:
            old.unlink()
        except OSError:
            pass


def write_region_cache(cache_dir, dim_dir, region_x, region_z, region_path, bufs,
                       indices=None, key=None, caves=False, layer_only=False):
    """写 z1/z2/z4/z8；给了 indices 时再写 z16（32×32 区块存在性）。"""
    key = key or render_key(caves=caves, layer_only=layer_only)
    folder = _mode_folder(cache_dir, dim_dir, key)
    stamp = region_stamp(region_path) or "0.0"
    paths = []
    for zoom in (1, 2, 4, 8):
        data = (bufs.color if zoom == 1
                else lod_pixels(bufs, zoom, caves=caves, layer_only=layer_only))
        target_dir = folder / ("z%d" % zoom)
        target_dir.mkdir(parents=True, exist_ok=True)
        for old in target_dir.glob("r.%d.%d.*.bin" % (region_x, region_z)):
            try:
                old.unlink()
            except OSError:
                pass
        target = target_dir / ("r.%d.%d.%s.bin" % (region_x, region_z, stamp))
        payload = zlib.compress(np.ascontiguousarray(data, dtype="<u4").tobytes())
        target.write_bytes(payload)
        paths.append(str(target))
    if indices is not None:
        # zoom >= 16 和 MCA Selector 一样只看区块存在性：32×32，每格一个区块。
        target_dir = folder / "z16"
        target_dir.mkdir(parents=True, exist_ok=True)
        for old in target_dir.glob("r.%d.%d.*.bin" % (region_x, region_z)):
            try:
                old.unlink()
            except OSError:
                pass
        target = target_dir / ("r.%d.%d.%s.bin" % (region_x, region_z, stamp))
        payload = zlib.compress(
            np.ascontiguousarray(header_pixels(indices), dtype="<u4").tobytes())
        target.write_bytes(payload)
        paths.append(str(target))
    return paths


def load_region_tile(cache_dir, dim_dir, region_x, region_z, zoom, key=None,
                     region_path=None):
    """读一块区域贴图。

    给了 ``region_path`` 时按当前 mtime+size 精确定位文件：区域被改过就直接
    miss（并让调用方重渲染），不会像旧的 glob+取最新那样读到过期图片。
    """
    zoom = int(zoom)
    if zoom not in (1, 2, 4, 8, 16):
        return None
    folder = _mode_folder(cache_dir, dim_dir, key or render_key()) / ("z%d" % zoom)
    if region_path is not None:
        stamp = region_stamp(region_path)
        if not stamp:
            return None
        target = tile_path(cache_dir, dim_dir, region_x, region_z, zoom,
                           key or render_key(), stamp)
        files = [target] if target.exists() else []
    else:
        files = list(folder.glob("r.%d.%d.*.bin" % (int(region_x), int(region_z))))
        files.sort(key=lambda path: path.stat().st_mtime_ns, reverse=True)
    if not files:
        return None
    size = 32 if zoom == 16 else REGION_PX // zoom
    try:
        raw = zlib.decompress(files[0].read_bytes())
        array = np.frombuffer(raw, dtype="<u4")
        if array.size != size * size:
            return None
        return array.reshape(size, size).copy()
    except (OSError, ValueError, zlib.error):
        return None
