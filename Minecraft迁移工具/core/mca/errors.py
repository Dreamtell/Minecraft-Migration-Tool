# core/mca/errors.py
"""区块级存档读写的异常。

全部继承 McaError，调用方想"这一整块都不管"时只接一个类就够；
想区分"这个区块坏了，别的还能用"时接 ChunkReadError。
"""


class McaError(Exception):
    """core.mca 抛出的所有异常的基类。"""


class RegionFormatError(McaError):
    """区域文件整体读不了：文件名不合规、文件头被截断等。"""


class ChunkReadError(McaError):
    """单个区块读不出来（越界、被截断、解压失败、NBT 解析失败……）。

    其它区块不受影响：区域文件头仍然有效。
    """


class UnsupportedCompressionError(ChunkReadError):
    """区块用了本模块不认识的压缩类型（比如 1.20.5 起允许的自定义算法 127）。

    注意：不认识只是"不能解开看内容"。整理碎片、搬运这类只动原始字节的操作
    不需要解压，这种区块照样能原样保留。
    """


class DecompressionError(ChunkReadError):
    """压缩数据本身损坏（zlib / gzip / LZ4 解不开，或校验和对不上）。"""


class OversizedChunkError(McaError):
    """区块压缩后超过 255 个扇区，又不满足"外置 .mcc"的版本要求（DataVersion >= 2203）。"""
