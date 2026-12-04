# core/mca/chunkdata.py
"""把一个区块凑齐：region/、entities/、poi/ 三份数据加区域文件头里的时间戳。

MCA Selector 的 ChunkData 就是这个意思。过滤、统计、导出都从这里拿数据，
这样调用方不用自己记三个目录、三份文件、同一个区块序号。

一个维度目录长这样：
    <world>/region/r.<x>.<z>.mca      方块数据（必需）
    <world>/entities/r.<x>.<z>.mca    实体（1.9+ 才有）
    <world>/poi/r.<x>.<z>.mca         兴趣点（1.14+ 才有）

实体/兴趣点文件缺失或损坏时按"没有数据"处理（过滤器看到空集合），不让整个区块
不可用；方块数据读不出来才抛 ChunkReadError。
"""

from collections import OrderedDict
from pathlib import Path

from . import versions
from .errors import ChunkReadError
from .region import Region, chunk_index, parse_region_name
from .selection import chunk_to_region

KINDS = ("region", "entities", "poi")


class ChunkData:
    """同一个区块的三份 NBT（可能缺）以及区域文件头里的元数据。"""

    __slots__ = ("chunk_x", "chunk_z", "region", "entities", "poi",
                 "timestamp", "compression")

    def __init__(self, chunk_x, chunk_z, region=None, entities=None, poi=None,
                 timestamp=0, compression=0):
        self.chunk_x = chunk_x
        self.chunk_z = chunk_z
        self.region = region
        self.entities = entities
        self.poi = poi
        self.timestamp = timestamp
        self.compression = compression

    @property
    def data_version(self):
        """三份数据里第一份能读出 DataVersion 的；都没有就是默认值 100。"""
        for nbt in (self.region, self.entities, self.poi):
            if nbt is not None:
                return versions.data_version(nbt)
        return versions.DEFAULT_DATA_VERSION

    @property
    def access(self):
        return versions.access_for(self.data_version)

    def __repr__(self):
        return "<ChunkData (%d,%d) DataVersion=%d>" % (self.chunk_x, self.chunk_z,
                                                       self.data_version)


class DimensionRegions:
    """一个维度目录的按需读取，区域文件按最近使用缓存。

    cache_size 数的是同时打开的 Region 对象个数（region/entities/poi 各算一个）。
    """

    def __init__(self, root, cache_size=6):
        self.root = Path(root)
        self.cache_size = max(3, int(cache_size))
        self._cache = OrderedDict()

    # ---------------------------------------------------------------- 文件

    def region(self, kind, region_x, region_z):
        """取一个区域文件对象（文件不存在时是空区域）。"""
        if kind not in KINDS:
            raise ValueError("未知的目录类型：%r" % (kind,))
        key = (kind, region_x, region_z)
        cached = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
            return cached
        path = self.root / kind / ("r.%d.%d.mca" % (region_x, region_z))
        region = Region.open(path)
        self._cache[key] = region
        while len(self._cache) > self.cache_size:
            self._cache.popitem(last=False)
        return region

    def region_coords(self):
        """region/ 目录里存在的区域坐标，升序。"""
        directory = self.root / "region"
        if not directory.is_dir():
            return []
        coords = []
        for path in directory.iterdir():
            if path.suffix != ".mca":
                continue
            parsed = parse_region_name(path.name)
            if parsed is not None:
                coords.append(parsed)
        return sorted(coords)

    def close(self):
        self._cache.clear()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ---------------------------------------------------------------- 区块

    def chunk_data(self, chunk_x, chunk_z):
        """这个区块的完整数据；区域文件里没有这个区块时返回 None。

        方块数据存在但读不出来（压缩坏了、NBT 坏了）抛 ChunkReadError。
        """
        region_x, region_z = chunk_to_region(chunk_x, chunk_z)
        index = chunk_index(chunk_x, chunk_z)
        region = self.region("region", region_x, region_z)
        slot = region.get_slot(index)
        if slot is None:
            return None
        region_nbt = region.get_chunk(index)
        return ChunkData(
            chunk_x, chunk_z,
            region=region_nbt,
            entities=self._side_chunk("entities", region_x, region_z, index),
            poi=self._side_chunk("poi", region_x, region_z, index),
            timestamp=slot.timestamp,
            compression=slot.compression,
        )

    def _side_chunk(self, kind, region_x, region_z, index):
        """实体/兴趣点：文件不在、区块不在、读坏了，都当作没有。"""
        path = self.root / kind / ("r.%d.%d.mca" % (region_x, region_z))
        if not path.exists():
            return None
        region = self.region(kind, region_x, region_z)
        if region.get_slot(index) is None:
            return None
        try:
            return region.get_chunk(index)
        except ChunkReadError:
            return None
