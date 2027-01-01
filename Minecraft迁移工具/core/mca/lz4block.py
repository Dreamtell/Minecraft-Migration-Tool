# core/mca/lz4block.py
"""lz4-java 的 LZ4Block 流格式（区域文件压缩类型 4，Minecraft 1.20.5 起可选）。

它**不是**标准 LZ4 帧格式（那个以 04 22 4D 18 开头，lz4.frame 读不了），
所以不能直接把整段数据交给 lz4 库，要自己解析块头。

每个块（全部小端）：
    "LZ4Block"(8) | token(1) | 压缩后长度(4) | 原始长度(4) | 校验(4) | 数据
    token 高半字节：0x10 = 原样存储，0x20 = LZ4；低半字节 = 块大小指数 - 10
    校验 = 原始数据的 XXH32（种子 0x9747B28C）取低 28 位
    流以一个"两个长度和校验都是 0"的 RAW 块结尾

常量与合法性检查对照 lz4-java 1.9.0 源码；字节布局用 JDK 实际跑出来的结果核对过
（tools/test_mca_codec.py 里的 JDK_* 常量就是那份标准答案）。

读：流结尾缺少结束块时照样接受（只要数据恰好停在块边界）。lz4-java 在这种情况下
会报 EOF，但这里的目标是尽量读出损坏存档里还能用的数据；写出时一定带结束块。
"""

import io
import struct

from .compression import check_output_size
from .errors import DecompressionError

try:
    import lz4.block as _lz4
except ImportError:                          # requirements.txt 里是必需项
    _lz4 = None

try:
    import xxhash as _xxhash                 # 可选：有它校验和快一个数量级
except ImportError:
    _xxhash = None

MAGIC = b"LZ4Block"
HEADER_LENGTH = 21                           # 8 + 1 + 4 + 4 + 4
METHOD_RAW = 0x10
METHOD_LZ4 = 0x20
COMPRESSION_LEVEL_BASE = 10
BLOCK_SIZE = 1 << 16                         # lz4-java 默认块大小
LEVEL = 6                                    # = ceil(log2(BLOCK_SIZE)) - 10
SEED = 0x9747B28C
CHECK_MASK = 0x0FFFFFFF
MAX_COMPRESSION_RATIO = 255                  # lz4-java 用它挡"解压炸弹"

_P1, _P2, _P3, _P4, _P5 = 2654435761, 2246822519, 3266489917, 668265263, 374761393
_M = 0xFFFFFFFF


def _rotl(x, r):
    return ((x << r) | (x >> (32 - r))) & _M


def xxh32_py(data, seed=0):
    """纯 Python 的 XXH32（没装 xxhash 时的后备；测试里与 xxhash 逐长度对拍过）。"""
    n = len(data)
    i = 0
    if n >= 16:
        v1 = (seed + _P1 + _P2) & _M
        v2 = (seed + _P2) & _M
        v3 = seed & _M
        v4 = (seed - _P1) & _M
        while i <= n - 16:
            a, b, c, d = struct.unpack_from("<4I", data, i)
            v1 = (_rotl((v1 + a * _P2) & _M, 13) * _P1) & _M
            v2 = (_rotl((v2 + b * _P2) & _M, 13) * _P1) & _M
            v3 = (_rotl((v3 + c * _P2) & _M, 13) * _P1) & _M
            v4 = (_rotl((v4 + d * _P2) & _M, 13) * _P1) & _M
            i += 16
        h = (_rotl(v1, 1) + _rotl(v2, 7) + _rotl(v3, 12) + _rotl(v4, 18)) & _M
    else:
        h = (seed + _P5) & _M
    h = (h + n) & _M
    while i + 4 <= n:
        (k,) = struct.unpack_from("<I", data, i)
        h = (_rotl((h + k * _P3) & _M, 17) * _P4) & _M
        i += 4
    while i < n:
        h = (_rotl((h + data[i] * _P5) & _M, 11) * _P1) & _M
        i += 1
    h ^= h >> 15
    h = (h * _P2) & _M
    h ^= h >> 13
    h = (h * _P3) & _M
    h ^= h >> 16
    return h


def xxh32(data, seed=0):
    if _xxhash is not None:
        return _xxhash.xxh32_intdigest(data, seed=seed)
    return xxh32_py(data, seed)


def _require_lz4():
    if _lz4 is None:
        raise RuntimeError("读写 LZ4 压缩的区块需要 lz4 包：pip install lz4")


def _block_check(raw):
    return xxh32(raw, SEED) & CHECK_MASK


def decompress(data):
    """LZ4Block 流 -> 原始字节。损坏时抛 DecompressionError。"""
    _require_lz4()
    data = bytes(data)
    n = len(data)
    pos = 0
    out = io.BytesIO()
    while pos < n:
        if n - pos < HEADER_LENGTH:
            raise DecompressionError("LZ4 块头被截断")
        if data[pos:pos + 8] != MAGIC:
            raise DecompressionError("LZ4 块魔数不对")
        token = data[pos + 8]
        method = token & 0xF0
        level = COMPRESSION_LEVEL_BASE + (token & 0x0F)
        comp_len, orig_len, check = struct.unpack_from("<III", data, pos + 9)
        pos += HEADER_LENGTH

        if method not in (METHOD_RAW, METHOD_LZ4):
            raise DecompressionError("LZ4 块压缩方式未知：0x%02X" % method)
        # 对照 lz4-java：长度字段按有符号 32 位读，负数一律算损坏
        if comp_len >= 1 << 31 or orig_len >= 1 << 31:
            raise DecompressionError("LZ4 块长度字段为负")
        if (orig_len > 1 << level
                or (orig_len == 0) != (comp_len == 0)
                or (method == METHOD_RAW and orig_len != comp_len)
                or (method == METHOD_LZ4 and comp_len >= orig_len)
                or (method == METHOD_LZ4 and orig_len > comp_len * MAX_COMPRESSION_RATIO)):
            raise DecompressionError("LZ4 块头长度字段互相矛盾")

        if orig_len == 0:                    # 结束块
            if check != 0:
                raise DecompressionError("LZ4 结束块校验字段应为 0")
            break
        if pos + comp_len > n:
            raise DecompressionError("LZ4 块数据被截断")
        # 在原生解码器分配下一块前检查整个流的累计字节数。
        check_output_size(out.tell() + orig_len)
        payload = data[pos:pos + comp_len]
        pos += comp_len

        if method == METHOD_RAW:
            raw = payload
        else:
            try:
                raw = _lz4.decompress(payload, uncompressed_size=orig_len)
            except Exception as exc:         # lz4.block.LZ4BlockError 等
                raise DecompressionError("LZ4 解压失败：%s" % exc) from exc
            if len(raw) != orig_len:
                raise DecompressionError("LZ4 解压后长度 %d，块头声明 %d" % (len(raw), orig_len))
        if _block_check(raw) != check:
            raise DecompressionError("LZ4 块校验和对不上")
        out.write(raw)
    return out.getvalue()


def compress(data):
    """原始字节 -> LZ4Block 流（64 KiB 一块，结尾带结束块）。"""
    _require_lz4()
    data = bytes(data)
    out = []
    for start in range(0, len(data), BLOCK_SIZE):
        raw = data[start:start + BLOCK_SIZE]
        packed = _lz4.compress(raw, mode="default", store_size=False)
        if len(packed) >= len(raw):          # 压不动就原样存，和 lz4-java 一致
            method, payload = METHOD_RAW, raw
        else:
            method, payload = METHOD_LZ4, packed
        out.append(MAGIC + bytes([method | LEVEL])
                   + struct.pack("<III", len(payload), len(raw), _block_check(raw)))
        out.append(payload)
    out.append(MAGIC + bytes([METHOD_RAW | LEVEL]) + b"\0" * 12)
    return b"".join(out)
