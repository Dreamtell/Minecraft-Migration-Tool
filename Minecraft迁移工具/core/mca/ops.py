# core/mca/ops.py
"""删除 / 导出 / 导入区块（对应 MCA Selector 的 DeleteSelectionJob、ExportSelectionJob、ImportJob）。

三个操作都基于 Region / DimensionRegions，按"区域文件"为单位读出、修改、原子写回：

    delete_chunks(regions, selection)          从 region/entities/poi 里删掉选中的区块
    export_chunks(regions, selection, out)      把选中的区块复制成一个新的维度目录
    import_chunks(source, target, selection)    从另一个维度导入，可带偏移

共同约定：
  * dry_run=True 时只统计、不落盘，可以用它先给用户看计划
  * 指定备份目录时，删除和导入在第一次写入前备份整批 .mca 和引用的 .mcc
  * 导入按区块决定是否跳过，地形、实体和兴趣点全部准备好后才允许写入
  * 不带偏移时原样搬运压缩数据，带偏移时解压、重定位、按原压缩类型重压
"""

import struct
import tempfile
from contextlib import nullcontext
from operator import index as integer_index
from pathlib import Path

from . import compression as comp_mod
from .backup import backup_regions
from .chunkdata import KINDS, DimensionRegions
from .errors import ChunkReadError, McaError, OversizedChunkError, RegionFormatError
from .nbtio import data_version, parse_nbt, serialize_nbt
from .region import MAX_INLINE_PAYLOAD, OVERSIZE_MIN_DATA_VERSION, Slot, chunk_index
from .relocate import (relocate_entities_chunk, relocate_poi_chunk, relocate_region_chunk,
                       section_range)
from .selection import Selection, chunk_to_region


class OpReport:
    """一次删除/导出/导入的结果。"""

    __slots__ = ("dry_run", "deleted", "exported", "imported", "skipped",
                 "files", "backups", "errors")

    def __init__(self, dry_run=False):
        self.dry_run = dry_run
        self.deleted = 0
        self.exported = 0
        self.imported = 0
        self.skipped = 0
        self.files = []
        self.backups = []
        self.errors = []              # [(chunk_x, chunk_z, 原因)]

    def __repr__(self):
        return ("<OpReport%s 删除 %d / 导出 %d / 导入 %d / 跳过 %d / 错误 %d>"
                % (" dry-run" if self.dry_run else "", self.deleted, self.exported,
                   self.imported, self.skipped, len(self.errors)))


# ----------------------------------------------------------------- 工具

def _check_simple(selection):
    if selection.inverted:
        raise ValueError("反选状态下没有有限的区块集合；请先取消反选再执行")


def _target_files(target, coords, kinds, report):
    """不能重写含坏槽的目标文件，Region.save 只会保留可读槽。"""
    try:
        files = {}
        for kind in kinds:
            region = target.region(kind, *coords)
            if region.corrupt:
                index, reason = next(iter(region.corrupt.items()))
                raise RegionFormatError("区块 %s 损坏，跳过整组区域文件：%s"
                                        % (region.chunk_coords(index), reason))
            files[kind] = region
        return files
    except (McaError, OSError) as exc:
        report.errors.append((coords[0] * 32, coords[1] * 32, "%s: %s" % (kind, exc)))
        return None


# 暂存文件只在一次导入中顺序读写，记录槽序号、压缩类型、时间戳和载荷长度。
_SLOT_HEADER = struct.Struct(">HBIQ")
_SPOOL_LIMIT = 8 * 1024 * 1024


def _stage_changes(changes, spool):
    """导入只在内存保留每个区域的槽数，删除只需记住槽序号。"""
    for coords, group in changes:
        if spool is None:
            yield coords, group
            continue
        counts = {}
        for kind, slots in group.items():
            counts[kind] = len(slots)
            for index, slot in slots.items():
                spool.write(_SLOT_HEADER.pack(index, slot.compression, slot.timestamp,
                                              len(slot.data)))
                spool.write(slot.data)
        yield coords, counts


def _read_slots(spool, count):
    slots = {}
    for _ in range(count):
        header = spool.read(_SLOT_HEADER.size)
        if len(header) != _SLOT_HEADER.size:
            raise OSError("导入暂存文件头不完整")
        index, compression, timestamp, size = _SLOT_HEADER.unpack(header)
        data = spool.read(size)
        if len(data) != size:
            raise OSError("导入暂存区块数据不完整")
        slots[index] = Slot(compression, data, timestamp)
    return slots


def _apply_changes(target, changes, report, backup_root, *, deleting=False):
    """预览或未开启备份时逐区域处理。开启备份时先准备整批再写盘。"""
    if report.dry_run or backup_root is None:
        return _write_changes(target, changes, report, deleting)
    with (nullcontext() if deleting else
          tempfile.SpooledTemporaryFile(max_size=_SPOOL_LIMIT)) as spool:
        plan = list(_stage_changes(changes, spool))
        if spool is not None:
            spool.seek(0)
        originals = (target.region(kind, *coords)
                     for coords, group in plan for kind in group)
        report.backups = backup_regions(originals, backup_root)
        return _write_changes(target, plan, report, deleting, spool)


def _write_changes(target, changes, report, deleting, spool=None):
    for coords, group in changes:
        affected = set()
        try:
            if spool is not None:
                # 同一目标区域内的所有数据读齐后再落第一个文件。
                kind = "暂存区块"
                group = {name: _read_slots(spool, count) for name, count in group.items()}
            for kind, slots in group.items():
                region = target.region(kind, *coords)
                if not report.dry_run:
                    for index, slot in slots.items():
                        if slot is None:
                            region.delete_chunk(index)
                        else:
                            region.set_slot(index, slot)
                    region.path.parent.mkdir(parents=True, exist_ok=True)
                    region.save()
                if deleting or not report.dry_run:
                    report.files.append(region.path)  # 包括删空后已移除的文件
                affected.update(slots)
        except (McaError, OSError) as exc:
            # 不让保存失败的内存镜像混进下一次调用。已保存的文件保留在报告里。
            target.close()
            report.errors.append((coords[0] * 32, coords[1] * 32,
                                  "%s 写入失败，已停止后续写入：%s" % (kind, exc)))
            break
        if deleting:
            report.deleted += len(affected)
        else:
            report.imported += len(affected)
    return report


# ----------------------------------------------------------------- 删除

def _deletions(regions, selection, report):
    for coords in selection.region_coords():
        files = _target_files(regions, coords, KINDS, report)
        if files is None:
            continue
        selected = selection.chunks_in_region(*coords)
        group = {}
        for kind, region in files.items():
            slots = dict.fromkeys(i for i in region.slots if i in selected)
            if slots:
                group[kind] = slots
        if group:
            yield coords, group


def delete_chunks(regions, selection, *, dry_run=False, backup_root=None):
    """删除所选位置的地形、实体和兴趣点，同一位置只计一次。"""
    _check_simple(selection)
    report = OpReport(dry_run)
    changes = _deletions(regions, selection, report)
    return _apply_changes(regions, changes, report, backup_root, deleting=True)


# ----------------------------------------------------------------- 导出

def export_chunks(regions, selection, out_root, *, copy_entities=True, copy_poi=True,
                  dry_run=False):
    """把选区里的区块复制成一个新的维度目录（out_root/region、entities、poi）。

    保留原来的压缩类型和时间戳；entities / poi 只有选区里确实有数据时才写。
    """
    with DimensionRegions(out_root) as target:
        report = import_chunks(regions, target, selection, overwrite=True, dry_run=dry_run,
                               copy_entities=copy_entities, copy_poi=copy_poi)
    report.exported, report.imported = report.imported, 0
    return report


# ----------------------------------------------------------------- 导入

def import_chunks(source, target, selection, *, offset=(0, 0, 0), overwrite=False,
                  dry_run=False, copy_entities=True, copy_poi=True, backup_root=None):
    """按地形区块导入，默认目标位置的任一组成部分已存在就整块跳过。

    offset 单位为方块。保留核心 API 对 X/Z 向下取整的约定，实体和 POI
    同步使用取整后的方块偏移。Y 必须整节移动，Qt 入口三轴均要求整节。
    """
    _check_simple(selection)
    try:
        x, y, z = map(integer_index, offset)
    except (ValueError, TypeError) as exc:
        raise ValueError("偏移必须是三个整数（方块）") from exc
    if y % 16:
        raise ValueError("Y 偏移必须是 16 的倍数")
    if source.root.resolve() == target.root.resolve():
        raise ValueError("源维度和目标维度不能是同一个目录")
    if backup_root is not None and Path(backup_root).resolve().is_relative_to(source.root.resolve()):
        raise ValueError("备份目录不能放在源维度里")

    offset = (x // 16 * 16, y, z // 16 * 16)
    kinds = ["region"]
    if copy_entities:
        kinds.append("entities")
    if copy_poi:
        kinds.append("poi")
    report = OpReport(dry_run)
    changes = _imports(source, target, selection, offset, overwrite, kinds, report)
    return _apply_changes(target, changes, report, backup_root)


def _imports(source, target, selection, offset, overwrite, kinds, report):
    dx, dz = offset[0] // 16, offset[2] // 16
    # 一个目标区域可能跨四个源区域。只按目标聚合，避免多次写回同一文件。
    dest = selection if not (dx or dz) else Selection.from_chunks(
        (cx + dx, cz + dz) for cx, cz in selection.iter_chunks())
    for coords in dest.region_coords():
        files = _target_files(target, coords, kinds if overwrite else KINDS, report)
        if files is None:
            continue
        group = {}
        for index in dest.chunks_in_region(*coords):
            tx, tz = files["region"].chunk_coords(index)
            cx, cz = tx - dx, tz - dz
            src_coords = chunk_to_region(cx, cz)
            src_index = chunk_index(cx, cz)
            prepared = {}
            bounds = None
            try:
                for kind in kinds:
                    region = source.region(kind, *src_coords)
                    if src_index in region.corrupt:
                        raise ChunkReadError(region.corrupt[src_index])
                    slot = region.get_slot(src_index)
                    if kind == "region":
                        if slot is None:
                            break  # 缺少源地形，不能单独导入实体或 POI
                        if not overwrite and any(f.has_chunk(index) for f in files.values()):
                            report.skipped += 1
                            break
                    if slot is not None:
                        prepared[kind], bounds = _prepare_slot(kind, slot, offset, bounds)
            except (McaError, OSError, ValueError, TypeError, KeyError, AttributeError,
                    IndexError, OverflowError, struct.error, RuntimeError) as exc:
                report.errors.append((cx, cz, "%s: %s" % (kind, exc)))
                continue
            # 只有该坐标的所有数据都可用时才纳入写入计划。
            for kind, slot in prepared.items():
                group.setdefault(kind, {})[index] = slot
        if group:
            yield coords, group


def _prepare_slot(kind, slot, offset, bounds):
    """地形先于实体和 POI 处理，同一坐标共用地形给出的高度范围。"""
    if not any(offset):
        return slot, bounds
    nbt = parse_nbt(comp_mod.decompress(slot.compression, slot.data))
    if kind == "region":
        if offset[1]:
            bounds = section_range(nbt)
        moved = relocate_region_chunk(nbt, offset)
    elif kind == "entities":
        moved = relocate_entities_chunk(nbt, offset)
    else:
        moved = relocate_poi_chunk(nbt, offset, bounds=bounds)
    if not moved:
        raise ChunkReadError("重定位失败，区块缺少坐标或区段数据")
    compression = slot.compression if slot.compression in comp_mod.WRITABLE else comp_mod.ZLIB
    payload = comp_mod.compress(compression, serialize_nbt(nbt))
    if len(payload) > MAX_INLINE_PAYLOAD and data_version(nbt) < OVERSIZE_MIN_DATA_VERSION:
        raise OversizedChunkError("重定位后的区块过大，当前版本不支持外置 .mcc")
    return Slot(compression, payload, slot.timestamp), bounds
