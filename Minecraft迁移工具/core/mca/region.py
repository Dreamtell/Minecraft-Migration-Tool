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

import io
import os
import re
import shutil
import struct
import tempfile
import time
from pathlib import Path

import nbtlib

from . import compression as comp_mod
from .errors import ChunkReadError, McaError, OversizedChunkError, RegionFormatError
from .nbtio import data_version, serialize_nbt

HEADER_SIZE = 8192
SECTOR_SIZE = 4096
CHUNKS_PER_REGION = 1024
MAX_SECTORS = 255
MAX_INLINE_PAYLOAD = MAX_SECTORS * SECTOR_SIZE - 5      # 1044475，与 Java 版同一个数
MAX_EXTERNAL_PAYLOAD = 64 * 1024 * 1024
MAX_REGION_PAYLOAD = 128 * 1024 * 1024  # 含引用的 .mcc，不计扇区留白和文件尾部空洞
MAX_NBT_READS = 1 << 20  # 限制列表等产生的大量 Python 对象，紧凑的整块数组仅需一次读取。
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


class ExternalRollbackError(McaError):
    """区域头发布失败，且部分 .mcc 未能还原。"""

    def __init__(self, original, failures):
        self.changed_files = list(failures)
        details = "；".join(f"{path}（{error}，原件 {backup or '原先不存在'}）"
                           for path, (backup, error) in failures.items())
        super().__init__(f"{original}，未能还原外置区块 {details}")


class _ChunkStream(io.BytesIO):
    """nbtlib 遇到数值读不满时会返回 0，可能为截断的列表补出海量对象。"""

    def __init__(self, data):
        super().__init__(data)
        self.remaining = MAX_NBT_READS

    def read(self, size):
        if self.remaining <= 0:
            raise ValueError(f"区块 NBT 读取次数超过 {MAX_NBT_READS} 次的安全上限")
        self.remaining -= 1
        if size < 0:
            raise ValueError("区块 NBT 数组长度为负")
        data = super().read(size)
        if len(data) != size:
            raise EOFError("区块 NBT 被截断")
        return data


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

    def decode(self):
        raw = comp_mod.decompress(self.compression, self.data)
        try:
            return nbtlib.File.parse(_ChunkStream(raw))
        except Exception as exc:
            raise ChunkReadError(f"区块 NBT 解析失败 {exc}") from exc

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
        self.corrupt = {}        # 序号 -> 容器异常原因。零扇区的可恢复数据也会标记。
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
        with path.open("rb") as src:
            header = src.read(HEADER_SIZE)
            if not header:
                return region
            if len(header) < HEADER_SIZE:
                raise RegionFormatError("区域文件头不完整（%d 字节，至少要 %d）：%s"
                                        % (len(header), HEADER_SIZE, path))
            region._parse(src, header, os.fstat(src.fileno()).st_size)
        return region

    def _parse(self, src, header, size):
        entries = struct.unpack_from(">1024I", header, 0)
        stamps = struct.unpack_from(">1024I", header, SECTOR_SIZE)
        spans = []
        for i, entry in enumerate(entries):
            if not entry:
                continue
            offset, count = entry >> 8, entry & 255
            if offset < 2:
                self.corrupt[i] = "起始扇区 %d 落在文件头里" % offset
                continue
            spans.append((offset, offset + max(1, count), i))

        # 先查扇区交集，避免数百个索引重复加载同一份数据。冲突双方均不可写。
        spans.sort()
        last_end = 0
        for offset, end, i in spans:
            if offset < last_end:
                self.corrupt[i] = self.corrupt[owner] = f"区块扇区重叠，起始扇区 {offset}"
            if end > last_end:
                last_end, owner = end, i

        remaining = MAX_REGION_PAYLOAD
        for offset, limit, i in spans:
            if i in self.corrupt:
                continue
            if not (entries[i] & 255):
                # 旧版允许抢救零扇区中仍完好的小区块。保留低层读取，编辑入口拒绝写回。
                self.corrupt[i] = "区块占用扇区数为 0"
            start = offset * SECTOR_SIZE
            if start + 5 > size:
                self.corrupt[i] = "起始位置 %d 超出文件末尾 %d" % (start, size)
                continue
            src.seek(start)
            prefix = src.read(5)
            if len(prefix) != 5:
                self.corrupt[i] = "区块头被截断"
                continue
            length, ctype = struct.unpack(">IB", prefix)
            end = start + 4 + length
            if length < 1:
                self.corrupt[i] = "长度字段为 %d" % length
                continue
            if end > size:
                self.corrupt[i] = "数据被截断（需要到 %d，文件只有 %d）" % (end, size)
                continue
            if end > limit * SECTOR_SIZE:
                self.corrupt[i] = "区块长度超出分配的扇区"
                continue
            external = bool(ctype & comp_mod.EXTERNAL_FLAG)
            base = ctype & ~comp_mod.EXTERNAL_FLAG
            if external:
                try:
                    payload = self._read_external(i, remaining)
                except (OSError, ChunkReadError) as exc:
                    self.corrupt[i] = f"外置区块读取失败 {exc}"
                    continue
            else:
                if length - 1 > remaining:
                    self.corrupt[i] = f"区域载荷超过 {MAX_REGION_PAYLOAD} 字节的安全上限"
                    continue
                payload = src.read(length - 1)
                if len(payload) != length - 1:
                    self.corrupt[i] = "区块数据被截断"
                    continue
            remaining -= len(payload)
            self.slots[i] = Slot(base, payload, stamps[i], external)

    def _read_external(self, index, remaining):
        mcc = self.path.with_name(mcc_name(*self.chunk_coords(index)))
        if mcc.is_symlink():
            raise ChunkReadError(f"外置区块文件不能使用链接 {mcc}")
        with mcc.open("rb") as src:
            size = os.fstat(src.fileno()).st_size
            if not size:
                raise ChunkReadError(f"外置区块文件为空 {mcc}")
            if size > MAX_EXTERNAL_PAYLOAD:
                raise ChunkReadError(f"外置区块超过 {MAX_EXTERNAL_PAYLOAD} 字节的安全上限 {mcc}")
            if size > remaining:
                raise ChunkReadError(f"区域载荷超过 {MAX_REGION_PAYLOAD} 字节的安全上限 {mcc}")
            data = src.read(size)
            if len(data) != size or src.read(1):
                raise ChunkReadError(f"读取时文件大小变化 {mcc}")
            return data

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
        return slot.decode()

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

    def check_external_target(self, index):
        """只允许替换本区域已引用的 .mcc，预览和落盘共用。"""
        path = self.path.with_name(mcc_name(*self.chunk_coords(index)))
        old = self.get_slot(index)
        referenced = (old is not None and old.external) or index in self._stale
        if path.is_symlink() or (not referenced and os.path.lexists(path)):
            raise RegionFormatError(f"外置区块文件冲突 {path}")
        if referenced and not path.is_file():
            raise RegionFormatError(f"外置区块文件已缺失 {path}")
        return path, referenced

    def check_payload_sizes(self, changes=None):
        """预览合并结果与实际写回使用相同限制，避免先写地形才发现实体文件超限。"""
        slots = self.slots if not changes else self.slots | changes
        if any(len(slot.data) > MAX_EXTERNAL_PAYLOAD for slot in slots.values()):
            raise OversizedChunkError(f"外置区块超过 {MAX_EXTERNAL_PAYLOAD} 字节的安全上限")
        if sum(len(slot.data) for slot in slots.values()) > MAX_REGION_PAYLOAD:
            raise OversizedChunkError(f"区域载荷超过 {MAX_REGION_PAYLOAD} 字节的安全上限")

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
            if same_file and delete_if_empty:
                self._cleanup_mcc(dest, set())
                self._stale.clear()
            return False

        self.check_payload_sizes()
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
            # 写入第一份外置数据前先确认整组没有同名孤立文件。
            targets = {}
            for i, data in externals.items():
                if same_file:
                    target, replacing = self.check_external_target(i)
                else:
                    replacing = False
                    target = dest.with_name(mcc_name(dest_x * 32 + i % 32, dest_z * 32 + i // 32))
                    if os.path.lexists(target):
                        raise RegionFormatError(f"外置区块文件冲突 {target}")
                targets[target] = data, replacing
            _publish(tmp, dest, targets)
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
        if same_file:
            self._cleanup_mcc(dest, {p.name for p in targets})
            for i, slot in self.slots.items():
                slot.external = i in externals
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


def _same_payload(path, data):
    """跳过未变化的外置文件，不为比较再驻留整份超大区块。"""
    if path.stat().st_size != len(data):
        return False
    view = memoryview(data)
    step = 256 * 1024
    with path.open("rb") as src:
        return all(src.read(step) == view[i:i + step] for i in range(0, len(view), step))


def _publish(tmp, dest, targets):
    """先发布 .mcc 再替换区域头。失败时逆序恢复此次已发布的外置文件。"""
    backups = {}
    written = []
    try:
        for path, (data, replacing) in targets.items():
            if path.is_symlink() or (not replacing and os.path.lexists(path)):
                raise RegionFormatError(f"外置区块文件冲突 {path}")
            if replacing:
                if _same_payload(path, data):
                    continue
                with tempfile.NamedTemporaryFile(prefix=path.name + ".", suffix=".bak",
                                                 dir=path.parent, delete=False) as out:
                    backups[path] = Path(out.name)
                shutil.copy2(path, backups[path])
            _atomic_write(path, data)
            written.append(path)
        os.replace(tmp, dest)
    except BaseException as exc:
        failures = {}
        for path in reversed(written):
            backup = backups.pop(path, None)
            try:
                if backup is None:
                    path.unlink(missing_ok=True)
                else:
                    os.replace(backup, path)
            except OSError as error:
                # 留下无法还原的副本，报告其确切位置。
                failures[path] = (backup, error)
        if failures:
            raise ExternalRollbackError(exc, failures) from exc
        raise
    finally:
        for backup in backups.values():
            try:
                backup.unlink()
            except OSError:
                pass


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
