# core/mca/ops.py
"""删除 / 导出 / 导入区块（对应 MCA Selector 的 DeleteSelectionJob、ExportSelectionJob、ImportJob）。

三个操作都基于 Region / DimensionRegions，按"区域文件"为单位读出、修改、原子写回：

    delete_chunks(regions, selection)          从 region/entities/poi 里删掉选中的区块
    export_chunks(regions, selection, out)      把选中的区块复制成一个新的维度目录
    import_chunks(source, target, selection)    从另一个维度导入，可带偏移

共同约定：
  * dry_run=True 时只统计、不落盘，可以用它先给用户看计划
  * backup_root 给定时，修改前把要动的原文件复制到 <backup_root>/<region|entities|poi>/ 下
    （按整个区域文件备份，不是按区块；颗粒粗但简单可靠）
  * 单个区块读不出来只记进 report.errors，其它区块照常处理
  * 不带偏移的导入是字节级搬运（压缩数据原样写回）；带偏移时解压、改坐标、按原压缩类型重压
  * 带偏移的导入会更新区块的 xPos/zPos 和实体的 Position / Pos；Java 版还处理了海豚、
    乌龟、末影水晶等实体的特殊坐标字段，这里没有做，偏移导入这些实体会留下旧坐标
"""

import shutil
from pathlib import Path

import numpy as np
from nbtlib import tag

from . import compression as comp_mod
from . import versions
from .errors import ChunkReadError, RegionFormatError
from .region import Region, Slot, chunk_index
from .selection import chunk_to_region

KIND_DIRS = ("region", "entities", "poi")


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


def _backup(paths, backup_root, report):
    if backup_root is None:
        return
    backup_root = Path(backup_root)
    for path in paths:
        path = Path(path)
        if not path.exists():
            continue
        dest = backup_root / path.parent.name / path.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)
        report.backups.append(dest)


def _record_file(report, path):
    path = Path(path)
    if path.exists():
        report.files.append(path)


def _level_or_root(nbt):
    """1.18 之前坐标在 Level 里，之后在根上。返回该写入的复合标签。"""
    level = nbt.get("Level")
    return level if level is not None else nbt


def relocate_region_chunk(nbt, offset_blocks):
    """按方块偏移改写区块的 xPos/zPos。缺坐标字段时返回 False（Java 版同样跳过）。"""
    dx, dz = offset_blocks[0] // 16, offset_blocks[2] // 16
    if dx == 0 and dz == 0:
        return True
    target = _level_or_root(nbt)
    x = target.get("xPos")
    z = target.get("zPos")
    if x is None or z is None:
        return False
    target["xPos"] = tag.Int(int(x) + dx)
    target["zPos"] = tag.Int(int(z) + dz)
    return True


def relocate_entities_chunk(nbt, offset_blocks):
    """改写实体区块的 Position 和每个实体的 Pos（1.17 起实体坐标是绝对的）。"""
    ox, oy, oz = offset_blocks
    if ox == 0 and oy == 0 and oz == 0:
        return True
    target = _level_or_root(nbt)
    position = target.get("Position")
    if position is not None and len(position) >= 2:
        # nbtlib 的数组是 numpy 只读视图，只能整体换一个新数组
        target["Position"] = tag.IntArray(np.array(
            [int(position[0]) + ox // 16, int(position[1]) + oz // 16], dtype=np.int32))
    for entity in target.get("Entities") or ():
        pos = entity.get("Pos") if hasattr(entity, "get") else None
        if pos is not None and len(pos) == 3:
            entity["Pos"] = tag.List[tag.Double]([
                tag.Double(float(pos[0]) + ox),
                tag.Double(float(pos[1]) + oy),
                tag.Double(float(pos[2]) + oz),
            ])
    return True


# ----------------------------------------------------------------- 删除

def delete_chunks(regions, selection, *, dry_run=False, backup_root=None):
    """删除选区内的区块（region、entities、poi 同时删）。

    regions 是 DimensionRegions；selection 的坐标是区块坐标。
    没有该区块的地方跳过，不算错误。
    """
    _check_simple(selection)
    report = OpReport(dry_run)
    per_region = {}
    for chunk_x, chunk_z in selection.iter_chunks():
        region = chunk_to_region(chunk_x, chunk_z)
        per_region.setdefault(region, []).append(chunk_index(chunk_x, chunk_z))

    for (region_x, region_z), indices in sorted(per_region.items()):
        for kind in KIND_DIRS:
            try:
                region = regions.region(kind, region_x, region_z)
            except (RegionFormatError, OSError) as exc:
                report.errors.append((region_x * 32, region_z * 32, "%s: %s" % (kind, exc)))
                continue
            touched = False
            for index in indices:
                if region.get_slot(index) is None:
                    continue
                region.delete_chunk(index)
                touched = True
                if kind == "region":
                    report.deleted += 1
            if not touched:
                continue
            path = region.path
            if not dry_run:
                _backup([path], backup_root, report)
                try:
                    region.save()
                except OSError as exc:
                    report.errors.append((region_x * 32, region_z * 32, str(exc)))
                    continue
                _record_file(report, path)
            else:
                _record_file(report, path)
    return report


# ----------------------------------------------------------------- 导出

def export_chunks(regions, selection, out_root, *, copy_entities=True, copy_poi=True,
                  dry_run=False):
    """把选区里的区块复制成一个新的维度目录（out_root/region、entities、poi）。

    保留原来的压缩类型和时间戳；entities / poi 只有选区里确实有数据时才写。
    """
    _check_simple(selection)
    report = OpReport(dry_run)
    out_root = Path(out_root)
    kinds = ["region"]
    if copy_entities:
        kinds.append("entities")
    if copy_poi:
        kinds.append("poi")

    per_region = {}
    for chunk_x, chunk_z in selection.iter_chunks():
        region = chunk_to_region(chunk_x, chunk_z)
        per_region.setdefault(region, []).append(chunk_index(chunk_x, chunk_z))

    for (region_x, region_z), indices in sorted(per_region.items()):
        for kind in kinds:
            try:
                source = regions.region(kind, region_x, region_z)
            except (RegionFormatError, OSError) as exc:
                report.errors.append((region_x * 32, region_z * 32, "%s: %s" % (kind, exc)))
                continue
            picked = [index for index in indices if source.get_slot(index) is not None]
            if not picked:
                continue
            if not dry_run:
                (out_root / kind).mkdir(parents=True, exist_ok=True)
            # 用 open 而不是新建：目标目录里已有别的区块时保留它们（可重复导出到同一目录）
            dest = Region.open(out_root / kind / source.path.name)
            for index in picked:
                dest.set_slot(index, source.get_slot(index))
                if kind == "region":
                    report.exported += 1
            if dry_run:
                continue
            try:
                dest.save()
            except OSError as exc:
                report.errors.append((region_x * 32, region_z * 32, str(exc)))
                continue
            _record_file(report, dest.path)
    return report


# ----------------------------------------------------------------- 导入

def import_chunks(source, target, selection, *, offset=(0, 0, 0), overwrite=False,
                  dry_run=False, copy_entities=True, copy_poi=True, backup_root=None):
    """把 source 选区里的区块导入 target，可带方块偏移。

    offset 是 (x, y, z) 方块数；x/z 换算成区块偏移用向下取整（与 Java 的 >>4 一致）。
    目标位置已有区块且 overwrite=False 时跳过。
    返回的 report.imported 是真正写入的目标区块数。
    """
    _check_simple(selection)
    if len(offset) != 3:
        raise ValueError("offset 必须是 (x, y, z) 三个方块数")
    report = OpReport(dry_run)
    kinds = ["region"]
    if copy_entities:
        kinds.append("entities")
    if copy_poi:
        kinds.append("poi")
    zero_offset = tuple(offset) == (0, 0, 0)

    # 先把目标区域文件读进来（覆盖判断和写入都靠它），按区域归并
    pending = {}          # (kind, region) -> {index: (nbt_executor, slot)}
    for chunk_x, chunk_z in selection.iter_chunks():
        target_x = chunk_x + offset[0] // 16
        target_z = chunk_z + offset[2] // 16
        for kind in kinds:
            try:
                source_region = source.region(kind, *chunk_to_region(chunk_x, chunk_z))
            except (RegionFormatError, OSError) as exc:
                report.errors.append((chunk_x, chunk_z, "%s: %s" % (kind, exc)))
                continue
            source_index = chunk_index(chunk_x, chunk_z)
            slot = source_region.get_slot(source_index)
            if slot is None:
                continue
            region = chunk_to_region(target_x, target_z)
            index = chunk_index(target_x, target_z)
            try:
                target_region = target.region(kind, *region)
            except (RegionFormatError, OSError) as exc:
                report.errors.append((target_x, target_z, "目标区域打不开：%s" % exc))
                continue
            if target_region.get_slot(index) is not None and not overwrite:
                if kind == "region":
                    report.skipped += 1
                continue
            pending.setdefault((kind, region), {})[index] = (chunk_x, chunk_z, slot)

    for (kind, region), entries in sorted(pending.items(), key=lambda item: (item[0][0], item[0][1])):
        target_region = target.region(kind, *region)
        if not dry_run:
            _backup([target_region.path], backup_root, report)
        touched = False
        for index, (chunk_x, chunk_z, slot) in sorted(entries.items()):
            try:
                new_slot = _prepare_slot(kind, slot, offset, zero_offset)
            except ChunkReadError as exc:
                report.errors.append((chunk_x, chunk_z, str(exc)))
                continue
            if new_slot is None:
                report.errors.append((chunk_x, chunk_z, "重定位失败：区块缺坐标字段"))
                continue
            target_region.set_slot(index, new_slot)
            touched = True
            if kind == "region":
                report.imported += 1
        if touched and not dry_run:
            try:
                target_region.path.parent.mkdir(parents=True, exist_ok=True)
                target_region.save()
            except OSError as exc:
                report.errors.append((region[0] * 32, region[1] * 32, str(exc)))
                continue
            _record_file(report, target_region.path)
    return report


def _prepare_slot(kind, slot, offset, zero_offset):
    """返回要写进目标文件的 Slot；重定位失败返回 None。"""
    if zero_offset or kind == "poi":
        return Slot(slot.compression, slot.data, slot.timestamp)
    from .nbtio import parse_nbt, serialize_nbt
    nbt = parse_nbt(comp_mod.decompress(slot.compression, slot.data))
    if kind == "region":
        if not relocate_region_chunk(nbt, offset):
            return None
    elif kind == "entities":
        if not relocate_entities_chunk(nbt, offset):
            return None
    compression = slot.compression if slot.compression in comp_mod.WRITABLE else comp_mod.ZLIB
    payload = comp_mod.compress(compression, serialize_nbt(nbt))
    return Slot(compression, payload, slot.timestamp)
