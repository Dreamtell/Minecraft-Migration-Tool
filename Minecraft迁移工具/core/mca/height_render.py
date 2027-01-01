"""区块地图交互切层。每个窗口的地形线程独占一个有界缓存。

按 section Y 聚合已有区块，保留 16 位列掩码和调色后的方块索引。
同一区域切高度只需截断掩码并查最高位，不再逐块解析 NBT。
"""
from collections import OrderedDict
from pathlib import Path
import zlib

import numpy as np

from . import maprender, terrain
from .errors import McaError
from .pack_sources import SourceChangedError
from .region import Region

# 第 i 位表示这一列在局部高度 i 是否实心。0 的结果仅用作占位。
_TOP = np.array([max(0, i.bit_length() - 1) for i in range(65536)], dtype=np.uint8)
_BITS = np.left_shift(np.uint16(1), np.arange(16, dtype=np.uint16))


def _mask(opaque):
    packed = np.packbits(opaque, axis=0, bitorder="little")
    return packed[0].astype(np.uint16) | (packed[1].astype(np.uint16) << 8)


class _Palette:
    """区域内去重，属性只保留绘图要用到的颜色和标志。"""

    def __init__(self, palette):
        self.palette = palette
        self.failures = 0
        self.ids = {(0, 0, False, False, False): 0}
        self.uniform = {}

    def code(self, name, props, biome):
        rgb = self.palette.block_color(name, props, biome)
        if rgb is None:
            return 0
        water = name in self.palette.water
        logged = not water and self.palette.is_waterlogged(name, props)
        surface = maprender._water_argb(self.palette, biome) if water or logged else 0
        entry = (0xFF000000 | int(rgb), surface, water, logged, name not in self.palette.foliage)
        return self.ids.setdefault(entry, len(self.ids))

    def section(self, section, legacy):
        entries, data = terrain._section_data(section)
        if data is None and entries and len(entries) == 1 and "biomes" not in section:
            name, props = terrain._palette_entry(entries[0])
            code = self.code(name, props, "")
            if not code:
                return None
            if code not in self.uniform:
                self.uniform[code] = np.full((16, 16, 16), code,
                                             dtype=np.uint16 if code <= 65535 else np.uint32)
            return self.uniform[code]
        arrays = maprender._section_arrays(section, self.palette, legacy, diagnostics=self)
        return self.encode(arrays) if arrays is not None else None

    def encode(self, arrays):
        names, props, indices, _, _, _, biomes = arrays
        values = set(biomes.flat)
        dtype = np.uint32 if len(self.ids) + len(values) * len(names) > 65535 else np.uint16
        safe = np.minimum(indices, len(names))
        if len(values) == 1:
            biome = next(iter(values))
            lut = [self.code(n, p, biome) for n, p in zip(names, props)]
            return np.asarray(lut + [0], dtype=dtype)[safe]
        # 避免为大型模组调色板枚举所有方块与群系的笛卡尔积。
        out = np.zeros(indices.shape, dtype=dtype)
        for biome in values:
            mask = (biomes == biome).repeat(4, 0).repeat(4, 1).repeat(4, 2)
            used = safe[mask]
            lut = np.zeros(len(names) + 1, dtype=dtype)
            for i in np.unique(used):
                if i < len(names):
                    lut[i] = self.code(names[i], props[i], biome)
            out[mask] = lut[used]
        return out


class _Band:
    """一个高度段内，按区块序号连续排列每个区块的 256 列。"""

    def __init__(self, sections, water, solid):
        indices, codes = zip(*sections)
        self.indices = np.asarray(indices, dtype=np.int32)
        if len(codes) > 1 and all(entry is codes[0] for entry in codes):
            code = codes[0][0, 0, 0]
            self.uniform = code
            self.opaque = np.full(len(indices) * 256, 65535, dtype=np.uint16)
            empty = np.zeros_like(self.opaque)
            self.land = empty if water[code] else self.opaque
            self.solid = self.opaque if solid[code] else empty
            self.size = self.indices.nbytes + 2 * self.opaque.nbytes
            return
        self.uniform = None
        grid = np.stack(codes, axis=1).reshape(16, -1)
        if grid.max() <= 255:
            grid = grid.astype(np.uint8)
        self.opaque = _mask(grid != 0)
        self.land = self.opaque & ~_mask(water[grid])
        self.solid = _mask(solid[grid])
        # 地下大量重复石头。只解开实际命中的高度段，避免四个完整区域互相挤出缓存。
        self.dtype = grid.dtype
        self.packed = zlib.compress(grid, 1)
        self.size = (self.indices.nbytes + self.opaque.nbytes + self.land.nbytes
                     + self.solid.nbytes + len(self.packed))

    def codes(self):
        if self.uniform is not None:
            return np.broadcast_to(self.uniform, (16, len(self.opaque)))
        return np.frombuffer(zlib.decompress(self.packed), dtype=self.dtype).reshape(16, -1)

    def lookup(self, mask):
        heights = _TOP[mask]
        return heights, np.take_along_axis(self.codes(), heights[None, :], axis=0)[0]


class HeightRegion:
    def __init__(self, region, cancel, colors=None):
        from .scan import _check_chunk_position

        palette = _Palette(colors or terrain.load_palette())
        bands = {}
        self.indices = region.indices()
        self.stamp = maprender.region_stamp(region.path)
        self.failures = len(region.corrupt)
        for index in self.indices:
            if cancel.is_set():
                return
            try:
                nbt = region.get_chunk(index)
                _check_chunk_position(nbt, *region.chunk_coords(index))
                legacy = terrain.legacy_continuous(nbt)
                for y, section in terrain._sections(nbt):
                    codes = palette.section(section, legacy)
                    if codes is not None:
                        bands.setdefault(y, []).append((index, codes))
            except SourceChangedError:
                raise
            except Exception:
                # 与批量渲染一致，坏块不阻止相邻区块出图。
                self.failures += 1
        self.failures += palette.failures
        colors, surface, water, logged, solid = zip(*palette.ids)
        self.colors = np.asarray(colors, dtype=np.uint32)
        self.surface = np.asarray(surface, dtype=np.uint32)
        self.water = np.asarray(water)
        self.logged = np.asarray(logged)
        self.bands = {}
        solid = np.asarray(solid)
        for y in sorted(bands, reverse=True):
            if cancel.is_set():
                return
            self.bands[y] = _Band(bands.pop(y), self.water, solid)
        self.size = sum(band.size for band in self.bands.values()) + len(colors) * 16 + 65536
        self.ceiling = next((16 * y + int(_TOP[band.opaque.max()])
                             for y, band in self.bands.items() if band.opaque.any()), None)

    def render(self, height, layer_only, caves, cancel):
        # 每一行是一个区块；仅在合成前还原为区域像素顺序。
        color = np.zeros((1024, 256), dtype=np.uint32)
        top = np.zeros(color.shape, dtype=np.int16)
        bottom = np.zeros_like(top)
        under = np.zeros_like(color)
        seen = np.zeros(color.shape, dtype=bool)
        gap = np.zeros_like(seen)
        limit = height >> 4
        if caves:
            # 相邻区块未必同时省略某个空气节，要逐区块跟踪上一段高度。
            previous_y = np.full(1024, limit + 1, dtype=np.int32)
        for y, band in self.bands.items():
            if cancel.is_set():
                return None
            if y > limit or (layer_only and not caves and y != limit):
                continue
            rows = band.indices
            cap = height & 15 if y == limit else 15
            cut = (1 << (cap + 1)) - 1
            if layer_only and not caves:
                color[rows] = self.colors[band.codes()[cap]].reshape(-1, 256)
                top[rows] = np.where(color[rows] != 0, height, 0)
                bottom[rows] = top[rows]
                break
            pending = gap[rows].ravel()
            filled = seen[rows].ravel()
            if caves:
                # 由上向下找实心、空气、实心，跨 section 延续状态。
                skipped = previous_y[rows] > y + 1
                previous_y[rows] = y
                if skipped.any():
                    pending.reshape(-1, 256)[skipped] |= seen[rows[skipped]]
                solid = band.solid & cut
                first = np.where(filled, cut, (2 << _TOP[solid].astype(np.int32)) - 1)
                air = (~solid & first).astype(np.uint16)
                air[~filled & (solid == 0)] = 0
                below = _BITS[_TOP[air]] - 1
                valid = np.where(pending, solid, solid & below)
                hit = valid != 0
                new = hit & (color[rows].ravel() == 0)
                seen[rows] = (filled | (solid != 0)).reshape(-1, 256)
                gap[rows] = (pending | (air != 0)).reshape(-1, 256)
                if not new.any():
                    continue
                local, ids = band.lookup(valid)
                self._store(color, rows, new, self.colors[ids])
                self._store(top, rows, new, y * 16 + local.astype(np.int16))
                bottom[rows] = top[rows]
                continue

            mask = band.opaque & cut
            new = ~filled & (mask != 0)
            if new.any():
                local, ids = band.lookup(mask)
                h = y * 16 + local.astype(np.int16)
                surface = self.surface[ids]
                self._store(color, rows, new, np.where(surface, surface, self.colors[ids]))
                self._store(top, rows, new, h)
                self._store(bottom, rows, new, h - self.logged[ids])
                self._store(under, rows, new & self.logged[ids], self.colors[ids])
                pending |= new & self.water[ids]
                seen[rows] = (filled | new).reshape(-1, 256)
            if pending.any():
                land = band.land & cut
                hit = pending & (land != 0)
                if hit.any():
                    local, ids = band.lookup(land)
                    self._store(bottom, rows, hit, y * 16 + local.astype(np.int16))
                    self._store(under, rows, hit, self.colors[ids])
                    pending &= ~hit
                gap[rows] = pending.reshape(-1, 256)
            if new.any() and seen.all() and not gap.any():
                break
        if not color.any():
            return None
        bufs = maprender.new_buffers()
        for dst, src in ((bufs.color, color), (bufs.water_h, top),
                         (bufs.terrain_h, bottom), (bufs.water_rgb, under)):
            dst[:] = src.reshape(32, 32, 16, 16).transpose(0, 2, 1, 3).reshape(512, 512)
        bufs.touched[:] = bufs.color != 0
        return bufs

    @staticmethod
    def _store(dest, rows, mask, values):
        if mask.any():
            dest[rows] = np.where(mask.reshape(-1, 256), values.reshape(-1, 256), dest[rows])


class HeightCache:
    """只由地图的串行工作线程访问。区域变化或超出预算时淘汰。"""

    def __init__(self, max_bytes=256 << 20):
        self.max_bytes = max_bytes
        self.used = 0
        self.regions = OrderedDict()

    def get(self, path, cancel, colors=None, signature=None):
        if signature is None:
            signature = maprender.palette_signature()
        stamp = maprender.region_stamp(path)
        if stamp is None:
            raise FileNotFoundError(path)
        old = self.regions.pop(path, None)
        if old is not None:
            if old[0] == (stamp, signature):
                self.regions[path] = old
                return old[1]
            self.used -= old[1].size
        data = HeightRegion(Region.open(path), cancel, colors)
        if cancel.is_set():
            return None
        if data.stamp != stamp:
            raise OSError(str(path))
        if data.size <= self.max_bytes and not data.failures:
            while self.used + data.size > self.max_bytes:
                _, (_, evicted) = self.regions.popitem(last=False)
                self.used -= evicted.size
            self.regions[path] = ((stamp, signature), data)
            self.used += data.size
        return data

    def render(self, dim, coords, height, layer_only, caves, zoom, cancel, emit,
               *, palette_plan=None):
        if palette_plan is None:
            from .pack_palette import prepare_palette
            palette_plan = prepare_palette(dim, cancel=cancel)
        colors = terrain.load_palette(palette_plan)
        try:
            return self._render(dim, coords, height, layer_only, caves, zoom, cancel, emit,
                                palette_plan, colors)
        finally:
            if colors is not None:
                colors.close()

    def _render(self, dim, coords, height, layer_only, caves, zoom, cancel, emit,
                palette_plan, colors):
        key = maprender.render_key(height, layer_only, caves, palette_plan)
        signature = maprender.palette_signature(palette_plan)
        for coord in coords:
            if cancel.is_set():
                break
            path = Path(dim) / "region" / ("r.%d.%d.mca" % coord)
            try:
                data = self.get(path, cancel, colors, signature)
            except (McaError, OSError):
                emit(dict(key=key, attempted=[coord], rendered=[], failures=1))
                continue
            if data is None:
                break
            bufs = data.render(height, layer_only, caves, cancel)
            if cancel.is_set():
                break
            if maprender.region_stamp(path) != data.stamp:
                emit(dict(key=key, attempted=[coord], rendered=[], failures=1))
                continue
            pixels = None
            if bufs is not None:
                if height == 319 and not layer_only and not caves:
                    maprender.compose_region(bufs)
                    if not data.failures:
                        maprender.write_region_cache(maprender.cache_dir(), dim, *coord,
                                                     path, bufs, indices=data.indices, key=key,
                                                     stamp=data.stamp)
                if zoom == 16:
                    pixels = maprender.header_pixels(data.indices)
                elif zoom == 1:
                    if bufs.raw_color is None:
                        maprender.compose_region(bufs, caves=caves, layer_only=layer_only)
                    pixels = bufs.color
                else:
                    pixels = maprender.lod_pixels(bufs, zoom, caves=caves, layer_only=layer_only)
            if not cancel.is_set():
                emit(dict(key=key, attempted=[coord], rendered=[coord] if pixels is not None else [],
                          failures=data.failures, pixels=pixels, zoom=zoom,
                          stamp=None if data.failures else data.stamp, ceiling=data.ceiling))
        return {}
