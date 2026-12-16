"""写入区域文件前创建可恢复的批次备份。

备份对象是已经打开、尚未写回的 :class:`~core.mca.region.Region` 实例。
区域文件本身只保存外置区块的索引，实际区块内容位于同目录的 ``c.*.mcc``
文件中。因此备份时必须同时复制两类文件。

首次备份保持 ``<root>/<kind>/<name>`` 布局。重复使用目录时，整个批次放进
唯一的快照子目录，避免跨维度覆盖同名区域或混用旧版外置文件。
"""

from __future__ import annotations

import os
import shutil
import tempfile
import uuid
from pathlib import Path

from .chunkdata import KINDS
from .errors import McaError
from .region import Region, mcc_name


def _source_files(regions, root):
    """只记录路径，不保留整批区域的压缩数据。一份快照只对应一个维度。"""
    dimension = None
    files = {}
    for region in regions:
        path = region.path
        if path in files:
            continue
        # 打开时缺失的 .mcc 只会登记在 corrupt 中，不能直接跳过这些槽位。
        if region.corrupt:
            index, reason = next(iter(region.corrupt.items()))
            raise McaError("无法完整备份 %s，区块 %s 损坏：%s"
                           % (path, region.chunk_coords(index), reason))
        if not region.slots and not path.exists():
            continue  # 导入时即将新建的区域没有旧文件
        if path.parent.name not in KINDS:
            raise McaError("区域文件不在有效的维度子目录中：%s" % path)
        if dimension is None:
            dimension = path.parent.parent
            if root.resolve().is_relative_to(dimension.resolve()):
                raise McaError("备份目录不能放在源维度或目标维度内。")
        elif dimension != path.parent.parent:
            raise McaError("一次只能备份一个维度，不能混合 %s 和 %s"
                           % (dimension, path.parent.parent))
        files[path] = (path.stat(), len(region))
        for index, slot in region.slots.items():
            if slot.external:
                external = path.with_name(mcc_name(*region.chunk_coords(index)))
                info = external.stat()
                if not info.st_size or info.st_size != len(slot.data):
                    raise McaError("外置区块为空或已发生变化：%s" % external)
                files[external] = (info, None)
    return files


def backup_regions(regions, backup_root) -> list[Path]:
    """在修改任何区域前调用，传入从磁盘打开且尚未修改的 Region 迭代器。

    返回全部备份文件路径。原始文件缺失、复制失败或内容变化时抛异常，
    调用方须停止本次写入。没有旧文件或未指定备份目录时不创建目录。
    """
    if backup_root is None:
        return []
    root = Path(backup_root)
    files = _source_files(regions, root)
    if not files:
        return []

    root.mkdir(parents=True, exist_ok=True)
    # 将同批的所有 .mca 和 .mcc 保持在一起，不拼接到先前备份中。
    # 临时目录放在目标盘上，复制全部成功后再改名发布。
    with tempfile.TemporaryDirectory(prefix=".backup-stage-", dir=root) as tmp:
        stage = Path(tmp)
        relative = []
        for source in files:
            rel = Path(source.parent.name) / source.name
            dest = stage / rel
            dest.parent.mkdir(exist_ok=True)
            shutil.copy2(source, dest)
            relative.append(rel)

        # 比对整个批次，包含复制先后两份文件期间发生的变动。
        for source, (before, expected_count) in files.items():
            after = source.stat()
            dest = stage / source.parent.name / source.name
            if (before.st_size != dest.stat().st_size or before.st_size != after.st_size
                    or before.st_mtime_ns != after.st_mtime_ns or before.st_ino != after.st_ino):
                raise McaError("备份时原文件发生变化：%s" % source)
            if expected_count is not None:
                # 逐个打开副本以核实所有外置引用，保留压缩数据，不解码 NBT。
                restored = Region.open(dest)
                if restored.corrupt or len(restored) != expected_count:
                    raise McaError("备份副本的区块或外置文件不完整：%s" % source)
                del restored

        if any(os.path.lexists(root / kind) for kind in KINDS):
            snapshot = root / ("snapshot-" + uuid.uuid4().hex)
            stage.rename(snapshot)
        else:
            snapshot = root
            # 兼容旧版首次备份的目录结构。整目录改名，避免覆盖并发操作中新写入的文件。
            published = []
            try:
                for kind in list(stage.iterdir()):
                    published.append(kind.rename(root / kind.name))
            except OSError:
                for directory in published:
                    directory.rename(stage / directory.name)
                raise
        return [snapshot / rel for rel in relative]
