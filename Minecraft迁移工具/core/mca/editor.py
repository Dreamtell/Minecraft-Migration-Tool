"""Chunk tools. Prepare changes off-world and compare inputs again before publishing."""

import math
import os
import shutil
import tempfile
from pathlib import Path

import nbtlib as nbt

from .backup import backup_regions
from .chunkdata import DimensionRegions
from .errors import McaError
from .mutf8 import encode_mutf8
from .ops import _prepare_slot
from .region import Region, chunk_index, mcc_name
from .versions import access_for_chunk

FIELDS = {"InhabitedTime": nbt.Long, "LastUpdate": nbt.Long, "Status": nbt.String,
          "isLightOn": nbt.Byte, "LightPopulated": nbt.Byte, "TerrainPopulated": nbt.Byte}
_PROTECTED = {"xPos", "yPos", "zPos", "DataVersion", "Position", "Pos", "UUID",
              "UUIDMost", "UUIDLeast", "x", "y", "z", "Y", "id"}


def _value(cls, text):
    if cls is nbt.String:
        if len(encode_mutf8(text)) > 65535:
            raise ValueError("字符串过长")
        return cls(text)
    if issubclass(cls, float):
        value = float(text)
        if not math.isfinite(value) or (cls is nbt.Float and abs(value) > 3.4028234663852886e38):
            raise ValueError("浮点数超出范围")
        return cls(value)
    return cls(int(text))


def _field_value(key, old, text):
    """Apply the same chunk field constraints in the batch and scalar editors."""
    if key not in FIELDS or not isinstance(old, FIELDS[key]):
        raise ValueError(f"{key} 类型与预期不符")
    if key == "Status" and not text.strip():
        raise ValueError("Status 不能为空")
    if FIELDS[key] is nbt.Byte and text not in ("0", "1"):
        raise ValueError(f"{key} 只能为 0 或 1")
    new = _value(type(old), text)
    if key in ("LastUpdate", "InhabitedTime") and new < 0:
        raise ValueError(f"{key} 不能为负数")
    return new


def _scalars(node, prefix=()):
    # Edit typed leaves only. Never reparse the entire chunk as SNBT (empty lists,
    # arrays and float precision could otherwise change on an unrelated edit).
    if isinstance(node, dict):
        entries = node.items()
    elif isinstance(node, nbt.List):
        entries = enumerate(node)
    else:
        return
    for key, tag in entries:
        if key in _PROTECTED:
            continue
        path = prefix + (key,)
        if isinstance(tag, (int, float, str)):
            # nbtlib formats numbers as Long(123) etc. Show parseable values instead.
            yield path, type(tag).__name__, str(tag.unpack())
        elif isinstance(tag, (dict, nbt.List)):
            yield from _scalars(tag, path)


def _stamp(path):
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


def _open(root, kind, coord, stamps):
    path = root / kind / ("r.%d.%d.mca" % coord)
    if path.resolve() != path:
        raise ValueError(f"拒绝写入链接路径 {path}")
    stamps[path] = _stamp(path)
    region = Region.open(path)
    if region.corrupt:
        raise McaError(f"区域含损坏的区块，已停止 {path}")
    for index, slot in region.slots.items():
        if slot.external:
            side = path.with_name(mcc_name(*region.chunk_coords(index)))
            if side.resolve() != side:
                raise ValueError(f"拒绝写入链接路径 {side}")
            stamps[side] = _stamp(side)
    return region


def inspect_chunk(dim, point):
    stamps = {}
    x, z = point
    region = _open(Path(dim).resolve(), "region", (x >> 5, z >> 5), stamps)
    data = region.get_chunk(chunk_index(x, z))
    if data is None:
        raise ValueError(f"区块 {point} 不存在")
    fields = []
    for row in _scalars(data):
        fields.append(row)
        if len(fields) > 50000:
            raise ValueError("区块包含超过 50000 个字段，请使用批量字段工具")
    return dict(fields=fields, stamps=stamps)


def _edit(data, request):
    if "field" in request:
        key = request["field"]
        level = data.get("Level", data)
        if key not in level:
            return False
        old = level[key]
        new = _field_value(key, old, request["value"])
        level[key] = new
        return old != new
    changed = False
    for path, text in request["changes"].items():
        if not path or _PROTECTED.intersection(path):
            raise ValueError("不能直接修改坐标或标识")
        old = data
        for key in path:
            if not isinstance(old, (dict, nbt.List)):
                raise ValueError("只能修改 NBT 数值或字符串")
            parent = old
            old = parent[key]
        if not isinstance(old, (int, float, str)):
            raise ValueError("只能修改 NBT 数值或字符串")
        # A nested mod tag can share a name with a chunk field but use another type.
        if key in FIELDS and (parent is data or parent is data.get("Level")):
            new = _field_value(key, old, text)
        else:
            new = _value(type(old), text)
        if new != old:
            parent[key] = new
            changed = True
    return changed


def _swap(root, points, stamps):
    coords = [(x >> 5, z >> 5) for x, z in points]
    indices = [chunk_index(*point) for point in points]
    for kind in ("region", "entities", "poi"):
        regions = {coord: _open(root, kind, coord, stamps) for coord in set(coords)}
        slots = [regions[c].get_slot(i) for c, i in zip(coords, indices)]
        if kind == "region" and None in slots:
            raise ValueError("交换需要两个已生成的地形区块")
        if not any(slots):
            continue
        for n, slot in enumerate(slots):
            other = 1 - n
            target, index = regions[coords[other]], indices[other]
            if slot is None:
                target.delete_chunk(index)
                continue
            x, z = points[n]
            tx, tz = points[other]
            moved, _ = _prepare_slot(kind, slot, ((tx-x)*16, 0, (tz-z)*16), None)
            target.set_slot(index, moved)
            if kind != "poi":
                data = target.get_chunk(index)
                level = data.get("Level", data)
                pos = (level["xPos"], level["zPos"]) if kind == "region" else level["Position"]
                if tuple(pos) != (tx, tz):
                    raise ValueError(f"{kind} 区块坐标与文件位置不符")
        yield from regions.values()


def _replace(src, dest):
    dest.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as out:
        tmp = Path(out.name)
    try:
        shutil.copy2(src, tmp)
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


def _verify(stamps):
    for path, stamp in stamps.items():
        if path.resolve() != path or _stamp(path) != stamp:
            raise ValueError(f"预览后源文件已变化，请重新操作 {path}")


def _publish(root, stage, originals, stamps, backup):
    _verify(stamps)
    external_before = set()

    def sources():
        for path in originals:
            region = Region.open(path)
            for index, slot in region.slots.items():
                if slot.external:
                    external_before.add(path.with_name(mcc_name(*region.chunk_coords(index))))
            yield region

    saved = backup_regions(sources(), backup)
    snapshot = saved[0].parent.parent
    _verify(stamps)
    # External payloads must exist before the corresponding header is published.
    targets = [root / p.relative_to(stage) for p in stage.glob("*/*.mcc")]
    for p in targets:
        if p not in stamps and (p.exists() or p.is_symlink()):
            raise ValueError(f"外置区块文件冲突 {p}")
    targets += originals
    targets += sorted(external_before.difference(targets))
    done = []
    try:
        for path in targets:
            _verify({path: stamps.get(path)})
            src = stage / path.relative_to(root)
            if src.exists():
                _replace(src, path)
            else:
                path.unlink(missing_ok=True)
            done.append(path)
    except Exception as exc:
        failures = []
        for path in reversed(done):
            before = snapshot / path.relative_to(root)
            try:
                if before.exists():
                    _replace(before, path)
                else:
                    path.unlink(missing_ok=True)
            except OSError:
                failures.append(str(path))
        raise McaError(f"写入失败 {exc}，未恢复文件 {failures}，备份 {snapshot}") from exc
    return str(snapshot)


def edit_chunks(dim, selection, request, *, expected=None, backup=None, cancel=None, progress=None):
    """No backup argument means preview. Rebuild the exact same plan before writing."""
    root = Path(dim).resolve()
    entire = bool(request.get("entire"))
    if entire and ("field" not in request or request.get("swap") or "changes" in request):
        raise ValueError("只有字段工具可指定整个维度")
    if selection.inverted or (not entire and not selection.count()):
        raise ValueError("需要有限选区")
    if backup and not expected:
        raise ValueError("请先生成预览")
    if expected:
        _verify(expected)
    stamps, originals = {}, []
    changed = examined = 0

    def edited():
        nonlocal changed, examined
        if request.get("swap"):
            if selection.count() != 2:
                raise ValueError("请选择两个区块")
            yield from _swap(root, list(selection), stamps)
            examined = changed = 2
            return
        if "changes" in request and selection.count() != 1:
            raise ValueError("请选择一个区块")
        if entire:
            with DimensionRegions(root) as regions:
                coords = regions.region_coords()
        else:
            coords = selection.region_coords()
        for number, coord in enumerate(coords):
            if progress:
                progress({"phase": "scan", "done": number, "total": len(coords)})
            region = _open(root, "region", coord, stamps)
            chunks = region.indices() if entire else selection.regions[coord]
            examined += len(chunks)
            dirty = False
            for index in chunks:
                if cancel and cancel.is_set():
                    return
                data = region.get_chunk(index)
                if data is not None and _edit(data, request):
                    region.set_chunk(index, data)
                    changed += 1
                    dirty = True
            if dirty:
                yield region

    with tempfile.TemporaryDirectory(prefix="mca-edit-") as temp:
        stage = Path(temp)
        for region in edited():
            originals.append(region.path)
            if backup:
                dest = stage / region.path.relative_to(root)
                dest.parent.mkdir(exist_ok=True)
                region.save(dest)
        if cancel and cancel.is_set():
            return dict(cancelled=True)
        _verify(stamps)
        if expected is not None and expected != stamps:
            raise ValueError("区块文件列表已变化，请重新操作")
        result = dict(stamps=stamps, changed=changed, files=len(originals),
                      skipped=examined - changed)
        if backup and originals:
            result["snapshot"] = _publish(root, stage, originals, stamps, backup)
        return result


def metric_values(dim, coord, metric, indices=None, cancelled=None):
    region = Region.open(Path(dim) / "region" / ("r.%d.%d.mca" % coord))
    values = {}
    errors = 0
    for index in region.indices() if indices is None else indices:
        if cancelled and cancelled.is_set():
            return {}, 0
        if index in region.corrupt:
            errors += 1
            continue
        slot = region.get_slot(index)
        if slot is None:
            continue
        try:
            if metric == "bytes":
                value = len(slot.data)
            elif metric == "timestamp":
                value = slot.timestamp
            else:
                data = region.get_chunk(index)
                if metric == "block_entities":
                    value = access_for_chunk(data).tile_entity_count(data)
                else:
                    value = data.get(metric, data.get("Level", {}).get(metric, 0))
            values[index] = int(value or 0)
        except (McaError, AttributeError, TypeError, ValueError, OverflowError):
            errors += 1
    if indices is None:
        errors += len(region.corrupt)
    return values, errors


def sum_selection(dim, selection, metric, *, cancel=None, progress=None):
    total = count = errors = 0
    if selection.inverted:
        with DimensionRegions(dim) as regions:
            coords = regions.region_coords()
    else:
        coords = selection.region_coords()
    for number, coord in enumerate(coords):
        if progress:
            progress({"phase": "scan", "done": number, "total": len(coords)})
        chunks = selection.regions.get(coord)
        if selection.inverted:
            chunks = chunks.flip() if chunks else None
        values, bad = metric_values(dim, coord, metric, chunks, cancel)
        if cancel and cancel.is_set():
            return dict(cancelled=True)
        total += sum(values.values())
        count += len(values)
        errors += bad
    return dict(total=total, count=count, errors=errors)
