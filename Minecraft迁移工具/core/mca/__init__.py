# core/mca/__init__.py
"""Minecraft 区域文件（.mca / .mcc）与区块 NBT 的读写、选择与过滤。

移植自 Querz/mcaselector（MIT）的 io/mca、selection、filter、version 中与界面无关
的部分：

    region      区域/实体/POI 文件容器（含外置 .mcc），保存时无损、原子替换
    compression GZip / Zlib / 不压缩 / LZ4Block 四种区块压缩
    lz4block    lz4-java 的 LZ4Block 流格式（不是标准 LZ4 帧）
    mutf8       Java 修改版 UTF-8，装进 nbtlib（否则含 NUL/emoji 的字符串会被写坏）
    nbtio       NBT 字节 <-> nbtlib 对象
    versions    按 DataVersion 读字段（1.12 及更早的方块/群系数字 id 不支持按名字查）
    chunkdata   一个区块的三份数据（region / entities / poi）与维度目录
    selection   ChunkSet / Selection：按区域存 1024 位掩码，支持反选、半径、合并
    filters     过滤表达式：解析、求值、在维度上批量挑区块
    errors      异常类型

用法：
    from core.mca import DimensionRegions, Region, Selection, apply_filter

    regions = DimensionRegions(world / "DIM0")          # 含 region/ entities/ poi/
    result = apply_filter(regions, 'Palette contains "minecraft:oak_log"')
    print(result.count, result.unreadable)

    r = Region.open(world / "region" / "r.0.0.mca")
    nbt = r.get_chunk_at(3, 4)
    r.set_chunk(3 + 4 * 32, nbt)
    r.save()

导入本包会给 nbtlib 打 MUTF-8 补丁（进程级，见 mutf8.py）。
"""

from . import compression, versions
from .chunkdata import ChunkData, DimensionRegions
from .errors import (ChunkReadError, DecompressionError, McaError, OversizedChunkError,
                     RegionFormatError, UnsupportedCompressionError)
from .filters import FilterResult, ParseError, apply as apply_filter, parse as parse_filter
from .ops import OpReport, delete_chunks, export_chunks, import_chunks
from .region import Region, Slot, chunk_index, mcc_name, parse_region_name
from .selection import ChunkSet, Selection, chunk_to_region

__all__ = [
    # 区域文件
    "Region", "Slot", "chunk_index", "mcc_name", "parse_region_name",
    # 区块数据与版本
    "ChunkData", "DimensionRegions", "versions", "compression",
    # 选择
    "ChunkSet", "Selection", "chunk_to_region",
    # 过滤
    "apply_filter", "parse_filter", "FilterResult", "ParseError",
    # 删除 / 导出 / 导入
    "delete_chunks", "export_chunks", "import_chunks", "OpReport",
    # 异常
    "McaError", "RegionFormatError", "ChunkReadError", "UnsupportedCompressionError",
    "DecompressionError", "OversizedChunkError",
]
