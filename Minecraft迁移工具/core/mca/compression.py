# core/mca/compression.py
"""区块压缩类型：编号、解压、压缩。

区域文件里每个区块头有 1 字节压缩类型：
    1 = GZip   2 = Zlib（默认）   3 = 不压缩   4 = LZ4Block（1.20.5 起可选）
    127 = 自定义算法（1.20.5 起允许，后面跟一个算法标识串；本模块不支持）
最高位（0x80）是"外置标志"：数据不在区域文件里，而在同目录的 c.<x>.<z>.mcc 里，
区域文件里只剩 1 字节压缩类型。本模块只处理"基础类型"（去掉 0x80 的那 7 位）。

与 Java 版 MCA Selector 对齐的一处宽容：类型 0 当成不压缩来读。Minecraft 本身
不认 0，Java 版却按不压缩解，这里保持一致，能读出的区块不丢。
"""

import gzip
import io
import zlib

from .errors import DecompressionError, OversizedChunkError, UnsupportedCompressionError

NONE = 0
GZIP = 1
ZLIB = 2
UNCOMPRESSED = 3
LZ4 = 4
CUSTOM = 127

EXTERNAL_FLAG = 0x80
MAX_DECOMPRESSED_BYTES = 64 * 1024 * 1024

_NAMES = {NONE: "none", GZIP: "gzip", ZLIB: "zlib", UNCOMPRESSED: "uncompressed",
          LZ4: "lz4", CUSTOM: "custom"}

# 能被解压的类型 / 能用来写新区块的类型
READABLE = frozenset((NONE, GZIP, ZLIB, UNCOMPRESSED, LZ4))
WRITABLE = frozenset((GZIP, ZLIB, UNCOMPRESSED, LZ4))


def name_of(comp):
    return _NAMES.get(comp, "unknown(%d)" % comp)


def check_output_size(size):
    if size > MAX_DECOMPRESSED_BYTES:
        raise DecompressionError(f"区块解压后超过 {MAX_DECOMPRESSED_BYTES} 字节的安全上限")


def decompress(comp, data):
    """压缩数据 -> 未压缩的 NBT 字节。

    类型不认识抛 UnsupportedCompressionError，数据坏了抛 DecompressionError，
    两者都是 ChunkReadError，调用方只想"这个区块读不了"时接 ChunkReadError 即可。
    """
    if comp in (NONE, UNCOMPRESSED):
        check_output_size(len(data))
        return bytes(data)
    if comp == ZLIB:
        d = zlib.decompressobj()
        try:
            raw = d.decompress(data, MAX_DECOMPRESSED_BYTES + 1)
        except zlib.error as exc:
            raise DecompressionError("zlib 解压失败：%s" % exc) from exc
        check_output_size(len(raw))
        if not d.eof:                        # 数据在流结束前就没了
            raise DecompressionError("zlib 流被截断")
        return raw
    if comp == GZIP:
        try:
            # GzipFile 兼容拼接的成员，分段读以限制总输出，并保留尾部 CRC 校验。
            out = io.BytesIO()
            with gzip.GzipFile(fileobj=io.BytesIO(data), mode="rb") as src:
                while part := src.read(min(65536, MAX_DECOMPRESSED_BYTES + 1 - out.tell())):
                    check_output_size(out.tell() + len(part))
                    out.write(part)
            return out.getvalue()
        except (OSError, EOFError, zlib.error) as exc:
            raise DecompressionError("gzip 解压失败：%s" % exc) from exc
    if comp == LZ4:
        from . import lz4block
        return lz4block.decompress(data)
    raise UnsupportedCompressionError("不支持的压缩类型 %s" % name_of(comp))


def compress(comp, raw):
    """未压缩的 NBT 字节 -> 压缩数据。只接受 WRITABLE 里的类型。"""
    if len(raw) > MAX_DECOMPRESSED_BYTES:
        raise OversizedChunkError(f"区块原始数据超过 {MAX_DECOMPRESSED_BYTES} 字节的安全上限")
    if comp == ZLIB:
        return zlib.compress(raw)
    if comp == GZIP:
        return gzip.compress(raw, mtime=0)   # mtime=0：同样的输入得到同样的字节
    if comp == UNCOMPRESSED:
        return bytes(raw)
    if comp == LZ4:
        from . import lz4block
        return lz4block.compress(raw)
    raise UnsupportedCompressionError("不能用 %s 写区块" % name_of(comp))
