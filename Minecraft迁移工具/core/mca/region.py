# core/mca/region.py
"""区域文件（r.<x>.<z>.mca）的读写，含外置的 c.<x>.<z>.mcc。

区域、实体（entities/）、兴趣点（poi/）三种文件容器格式完全一样，都用这个类。

文件布局：
    0    ~ 4095   1024 项 × 4 字节：前 3 字节 = 起始扇区号（大端），后 1 字节 = 扇区数
    4096 ~ 8191   1024 项 × 4 字节：最后修改时间（Unix 秒，大端）
    之后          区块数据，每个区块从 4096 字节边界开始：
                  长度(4，大端，含下一字节) | 压缩类型(1) | 压缩数据 | 补零到扇区边界
    区块序号 = (区块x & 31) + (区块z & 31) * 32

设计取舍：
  * 区块以**压缩后的原始字节**保存在内存里，用到时才解压、解析。没改过的区块保存时
    原样写回，不解压也不重新压缩——整理碎片、删除别的区块都不会动它们，快且无损。
  * 读到坏区块不抛异常，记在 `corrupt` 里，其余区块照常可用。注意：保存时坏区块会
    被丢掉（它们本来就没有可用数据，与 Java 版行为一致），要提示用户就读 `corrupt`。
  * 保存永远是"写临时文件 + os.replace"，写到一半断电不会留下半个区域文件。
  * 单个区块压缩后超过 255 个扇区（1044475 字节）就必须外置到 .mcc；Java 版对
    DataVersion < 2203 的区块在这种情况下拒绝保存，这里一致。

线程安全：一个 Region 对象不是线程安全的；不同文件之间互不影响，可以多线程/多进程
各开各的。
"""

import os
import re
import struct
import tempfile
import time
from pathlib import Path

from . import compression as comp_mod
from .errors import (ChunkReadError, OversizedChunkError, RegionFormatError)
from .nbtio import data_version, parse_nbt, serialize_nbt

HEADER_SIZE = 8192
SECTOR_SIZE = 4096
CHUNKS_PER_REGION = 1024
MAX_SECTORS = 255
MAX_INLINE_PAYLOAD = MAX_SECTORS * SECTOR_SIZE - 5      # 1044475，与 Java 版同一个数
OVERSIZE_MIN_DATA_VERSION = 2203                          # 1.15 起才允许外置 .mcc

_NAME_RE = re.compile(r"^r\.(-?\d+)\.(-?\d+)\.mca$")


def parse_region_name(name):
    """'r.-1.2.mca' -> (-1, 2)；文件名不合规返回 None。"""
    m = _NAME_RE.match(name)
    return (int(m.group(1)), int(m.group(2))) if m else None


def chunk_index(chunk_x, chunk_z):
    """区块绝对（或区域内）坐标 -> 区域内序号 0..1023。负坐标也对（& 31 取模）。"""
    return (chunk_x & 31) + (chunk_z & 31) * 32


def mcc_name(chunk_x, chunk_z):
    return "c.%d.%d.mcc" % (chunk_x, chunk_z)


class Slot:
    """一个区块在内存里的样子：压缩后的原始字节 + 元数据。

    compression 是基础类型（已去掉外置标志）。external 只记录"读进来时是不是外置的"，
    用来在保存后清理不再需要的 .mcc；保存时是否外置只看大小。
    """
    __slots__ = ("compression", "data", "timestamp", "external")

    def __init__(self, compression, data, timestamp=0, external=False):
        self.compression = compression
        self.data = data
        self.timestamp = timestamp
        self.external = external

    def __repr__(self):
        return "Slot(%s, %d 字节, ts=%d%s)" % (
            comp_mod.name_of(self.compression), len(self.data), self.timestamp,
            ", 外置" if self.external else "")


class Region:
    """一个区域文件的内存镜像。用 Region.open(path) 读，save() 写。"""

    def __init__(self, path, region_x, region_z):
        self.path = Path(path)
        self.region_x = region_x
        self.region_z = region_z
        self.slots = {}          # 序号 -> Slot（只含有数据的区块）
        self.corrupt = {}        # 序号 -> 原因（头里登记了、但读不出数据的区块）
        self._stale = []         # 读进来是外置、后来被删掉的区块序号：保存后清掉它们的 .mcc

    # ------------------------------------------------------------------ 读

    @classmethod
    def open(cls, path):
        """读区域文件。文件不存在或为空 -> 空区域；头不完整 -> RegionFormatError。"""
        path = Path(path)
        coords = parse_region_name(path.name)
        if coords is None:
            raise RegionFormatError("区域文件名不合规（应为 r.<x>.<z>.mca）：%s" % path.name)
        region = cls(path, *coords)
        if not path.exists():
            return region
        buf = path.read_bytes()
        if not buf:
            return region
        if len(buf) < HEADER_SIZE:
            raise RegionFormatError("区域文件头不完整（%d 字节，至少要 %d）：%s"
                                    % (len(buf), HEADER_SIZE, path))
        region._parse(buf)
        return region

    def _parse(self, buf):
        size = len(buf)
        entries = struct.unpack_from(">1024I", buf, 0)
        stamps = struct.unpack_from(">1024I", buf, SECTOR_SIZE)
        for i, entry in enumerate(entries):
            offset = entry >> 8
            if offset == 0:
                continue
            if offset < 2:
                self.corrupt[i] = "起始扇区 %d 落在文件头里" % offset
                continue
            start = offset * SECTOR_SIZE
            if start + 5 > size:
                self.corrupt[i] = "起始位置 %d 超出文件末尾 %d" % (start, size)
                continue
            (length,) = struct.unpack_from(">I", buf, start)
            end = start + 4 + length
            if length < 1:
                self.corrupt[i] = "长度字段为 %d" % length
                continue
            if end > size:
                self.corrupt[i] = "数据被截断（需要到 %d，文件只有 %d）" % (end, size)
                continue
            ctype = buf[start + 4]
            external = bool(ctype & comp_mod.EXTERNAL_FLAG)
            base = ctype & ~comp_mod.EXTERNAL_FLAG
            if external:
                cx, cz = self.chunk_coords(i)
                mcc = self.path.with_name(mcc_name(cx, cz))
                try:
                    payload = mcc.read_bytes()
                except OSError as exc:
                    self.corrupt[i] = "外置文件 %s 读不了：%s" % (mcc.name, exc)
                    continue
            else:
                payload = buf[start + 5:end]
            self.slots[i] = Slot(base, payload, stamps[i], external)

    # ------------------------------------------------------------ 查询

    def chunk_coords(self, index):
        """序号 -> 区块绝对坐标 (cx, cz)。"""
        return (self.region_x * 32 + index % 32, self.region_z * 32 + index // 32)

    def has_chunk(self, index):
        return index in self.slots

    def indices(self):
        """有数据的区块序号，升序。"""
        return sorted(self.slots)

    def __len__(self):
        return len(self.slots)

    def get_slot(self, index):
        return self.slots.get(index)

    def get_chunk(self, index):
        """解压并解析一个区块，返回 nbtlib.File；没有这个区块返回 None。

        坏数据抛 ChunkReadError（含 UnsupportedCompressionError / DecompressionError）。
        每次调用都重新解析，返回的对象归调用方所有，改完用 set_chunk 放回来。
        """
        slot = self.slots.get(index)
        if slot is None:
            return None
        return parse_nbt(comp_mod.decompress(slot.compression, slot.data))

    def get_chunk_at(self, chunk_x, chunk_z):
        return self.get_chunk(chunk_index(chunk_x, chunk_z))

    # ------------------------------------------------------------ 改

    def set_chunk(self, index, nbt_file, *, compression=None, timestamp=None):
        """把解析过的区块放回去（立即压缩）。

        compression 缺省：沿用原来的压缩类型；原来没有、或原来的类型写不了（自定义 / 0），
        用 zlib。timestamp 缺省：沿用原来的；原来没有就取当前时间。
        压缩后超过 255 扇区而 DataVersion < 2203 时抛 OversizedChunkError。
        """
        self._check_index(index)
        old = self.slots.get(index)
        if compression is None:
            compression = old.compression if old and old.compression in comp_mod.WRITABLE \
                else comp_mod.ZLIB
        elif compression not in comp_mod.WRITABLE:
            raise ValueError("不能用压缩类型 %s 写区块" % comp_mod.name_of(compression))
        payload = comp_mod.compress(compression, serialize_nbt(nbt_file))
        if len(payload) > MAX_INLINE_PAYLOAD and data_version(nbt_file) < OVERSIZE_MIN_DATA_VERSION:
            raise OversizedChunkError(
                "区块 %s 压缩后 %d 字节，需要外置 .mcc，但 DataVersion=%d < %d 不支持外置"
                % (self.chunk_coords(index), len(payload), data_version(nbt_file),
                   OVERSIZE_MIN_DATA_VERSION))
        if timestamp is None:
            timestamp = old.timestamp if old else int(time.time())
        self.slots[index] = Slot(compression, payload, timestamp, old.external if old else False)
        self.corrupt.pop(index, None)

    def set_slot(self, index, slot):
        """直接放一个已压缩的 Slot（区块搬运用；不检查内容）。"""
        self._check_index(index)
        old = self.slots.get(index)
        self.slots[index] = Slot(slot.compression, slot.data, slot.timestamp,
                                 old.external if old else False)
        self.corrupt.pop(index, None)

    def delete_chunk(self, index):
        """删掉一个区块。删的是已读出的，还是头里登记了但坏掉的，都行。"""
        self._check_index(index)
        old = self.slots.pop(index, None)
        self.corrupt.pop(index, None)
        if old is not None and old.external:
            self._stale.append(index)

    @staticmethod
    def _check_index(index):
        if not 0 <= index < CHUNKS_PER_REGION:
            raise IndexError("区块序号要在 0..1023：%r" % (index,))

    # ------------------------------------------------------------ 写

    def save(self, dest=None, *, delete_if_empty=True):
        """写回文件（缺省写回自己的路径）。返回 True = 写了文件；False = 没有任何区块。

        没有任何区块时：delete_if_empty=True（缺省，与 Java 版一致）删掉目标文件，
        因为"没有这个区域文件"和"全空的区域文件"在游戏里是一回事。
        dest 的文件名必须合规；外置的 .mcc 按 dest 自己的坐标命名、写在 dest 同目录。
        """
        dest = Path(dest) if dest is not None else self.path
        coords = parse_region_name(dest.name)
        if coords is None:
            raise RegionFormatError("目标文件名不合规（应为 r.<x>.<z>.mca）：%s" % dest.name)
        same_file = _same_path(dest, self.path)
        dest_x, dest_z = coords

        if not self.slots:
            if delete_if_empty and dest.exists():
                dest.unlink()
            if same_file:
                self._cleanup_mcc(dest, set())
            return False

        header = bytearray(HEADER_SIZE)
        externals = {}                       # 序号 -> 外置数据
        fd, tmp_name = tempfile.mkstemp(prefix=dest.name + ".", suffix=".tmp", dir=str(dest.parent))
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(bytes(HEADER_SIZE))
                sector = 2
                for i in sorted(self.slots):
                    slot = self.slots[i]
                    if len(slot.data) > MAX_INLINE_PAYLOAD:
                        externals[i] = slot.data
                        body = struct.pack(">IB", 1, slot.compression | comp_mod.EXTERNAL_FLAG)
                    else:
                        body = struct.pack(">IB", len(slot.data) + 1, slot.compression) + slot.data
                    count = -(-len(body) // SECTOR_SIZE)
                    out.write(body)
                    out.write(bytes(count * SECTOR_SIZE - len(body)))
                    struct.pack_into(">I", header, i * 4, (sector << 8) | count)
                    struct.pack_into(">I", header, SECTOR_SIZE + i * 4, slot.timestamp & 0xFFFFFFFF)
                    sector += count
                out.seek(0)
                out.write(header)
                out.flush()
                os.fsync(out.fileno())
            # 先落外置文件，再换区域文件：区域文件是"目录"，一旦换上就必须指得到数据
            written_mcc = set()
            for i, data in externals.items():
                cx = dest_x * 32 + i % 32
                cz = dest_z * 32 + i // 32
                target = dest.with_name(mcc_name(cx, cz))
                _atomic_write(target, data)
                written_mcc.add(target.name)
            os.replace(tmp, dest)
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
        if same_file:
            self._cleanup_mcc(dest, written_mcc)
        for i in self.slots:                 # 保存后外置状态以刚写出的为准
            self.slots[i].external = i in externals
        self._stale.clear()
        return True

    def _cleanup_mcc(self, dest, keep_names):
        """删掉"原来外置、现在不外置了"的 .mcc。尽力而为：删不掉不算错。"""
        candidates = set(self._stale)
        for i, slot in self.slots.items():
            if slot.external:
                candidates.add(i)
        for i in candidates:
            cx, cz = self.chunk_coords(i)
            name = mcc_name(cx, cz)
            if name in keep_names:
                continue
            try:
                dest.with_name(name).unlink()
            except OSError:
                pass


def _same_path(a, b):
    try:
        return os.path.samefile(a, b) if Path(a).exists() and Path(b).exists() \
            else Path(os.path.abspath(a)) == Path(os.path.abspath(b))
    except OSError:
        return Path(os.path.abspath(a)) == Path(os.path.abspath(b))


def _atomic_write(target, data):
    fd, tmp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
