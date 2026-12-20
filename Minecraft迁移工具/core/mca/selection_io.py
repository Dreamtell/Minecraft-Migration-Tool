"""MCA Selector 的分号 CSV（区域或绝对区块坐标）和 Selection.dump 的 JSON。

只交换有限选区。Java 的 inverted 需要额外指定维度范围才能安全展开。
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from .selection import CHUNKS_PER_REGION, ChunkSet, Selection, chunk_to_region

_INT = re.compile(r"[+-]?[0-9]{1,10}")
_HEX = re.compile(r"[0-9a-fA-F]{256}")
_MIN_INT = -(1 << 31)
_MAX_INT = (1 << 31) - 1
_ALL = (1 << CHUNKS_PER_REGION) - 1


def _path(path):
    try:
        result = Path(path)
    except TypeError as exc:
        raise ValueError("选区路径不是有效路径") from exc
    suffix = result.suffix.lower()
    if suffix not in (".csv", ".json"):
        raise ValueError("选区文件必须使用 .csv 或 .json 后缀")
    return result, suffix


def _coordinate(text, label):
    if not _INT.fullmatch(text):
        raise ValueError("%s坐标必须是 32 位整数" % label)
    value = int(text, 10)
    if not _MIN_INT <= value <= _MAX_INT:
        raise ValueError("%s坐标超出有符号 32 位范围" % label)
    return value


def _validate_region(rx, rz, label):
    # 整区域也必须能展开为绝对区块坐标，否则减去一个区块后就不能再保存为 CSV。
    if any(not _MIN_INT // 32 <= value <= _MAX_INT // 32 for value in (rx, rz)):
        raise ValueError("%s超出 32 位区块坐标范围" % label)


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("JSON 选区存在重复字段 %r" % key[:40])
        result[key] = value
    return result


def _validate_json(data):
    if not isinstance(data, dict):
        raise ValueError("JSON 选区根节点必须是对象")
    if set(data) != {"version", "inverted", "regions"}:
        raise ValueError("JSON 选区必须只包含 version、inverted、regions")
    if type(data["version"]) is not int or data["version"] != 1:
        raise ValueError("不认识的 JSON 选区版本")
    if type(data["inverted"]) is not bool:
        raise ValueError("JSON 选区 inverted 必须是布尔值")
    if data["inverted"]:
        raise ValueError("暂不支持反选，请先转换为有限选区")
    regions = data["regions"]
    if not isinstance(regions, dict):
        raise ValueError("JSON 选区 regions 必须是对象")
    for key, value in regions.items():
        if key.count(",") != 1:
            raise ValueError("JSON 选区区域键必须是 rx,rz")
        rx, rz = (_coordinate(part, "JSON 区域") for part in key.split(","))
        _validate_region(rx, rz, "JSON 区域")
        if key != f"{rx},{rz}":
            raise ValueError("JSON 选区区域键必须与 Selection.dump 的格式一致")
        if not isinstance(value, str) or not _HEX.fullmatch(value):
            raise ValueError("JSON 区域 %s 的位串必须是 256 个十六进制字符" % key)
        if int(value, 16) == 0:
            raise ValueError("JSON 选区不能保存空区域 %s" % key)


def _load_csv(stream):
    result = Selection()
    # 每行至多四个带符号十进制整数，错误输入也不用一次性读入超长行。
    for number, raw in enumerate(iter(lambda: stream.readline(64), ""), 1):
        line = raw.rstrip("\n")
        if line == "inverted":
            raise ValueError("暂不支持反选，请先转换为有限选区")
        fields = line.split(";")
        if len(fields) not in (2, 4):
            raise ValueError("CSV 第 %d 行应为 rx;rz 或 rx;rz;cx;cz" % number)
        label = "CSV 第 %d 行" % number
        rx, rz = (_coordinate(part, label) for part in fields[:2])
        _validate_region(rx, rz, label)
        if len(fields) == 2:
            result.regions[rx, rz] = ChunkSet(_ALL)
            continue
        cx, cz = (_coordinate(part, label) for part in fields[2:])
        if chunk_to_region(cx, cz) != (rx, rz):
            raise ValueError("%s的区块 (%d,%d) 不属于区域 (%d,%d)"
                             % (label, cx, cz, rx, rz))
        result.add_chunk(cx, cz)
    return result


def load_selection(path) -> Selection:
    """按后缀读取有限选区。格式错误抛 ValueError，文件访问失败抛 OSError。"""
    path, suffix = _path(path)
    try:
        with path.open("r", encoding="utf-8-sig") as stream:
            if suffix == ".csv":
                return _load_csv(stream)
            data = json.load(stream, object_pairs_hook=_unique_keys)
    except UnicodeDecodeError as exc:
        raise ValueError("选区文件必须使用 UTF-8 编码") from exc
    except json.JSONDecodeError as exc:
        raise ValueError("JSON 格式错误，第 %d 行第 %d 列" % (exc.lineno, exc.colno)) from exc
    except RecursionError as exc:
        raise ValueError("JSON 选区嵌套过深") from exc
    _validate_json(data)
    return Selection.load(data)


def _write_csv(selection, stream):
    for rx, rz in selection.region_coords():
        chunks = selection.regions[rx, rz]
        if chunks.bits == _ALL:
            stream.write(f"{rx};{rz}\n")
            continue
        for index in chunks:
            cx = rx * 32 + index % 32
            cz = rz * 32 + index // 32
            stream.write(f"{rx};{rz};{cx};{cz}\n")


def _target_stamp(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if path.is_symlink() or not path.is_file():
        raise ValueError("只允许替换普通选区文件")
    return info.st_ino, info.st_mtime_ns, info.st_size


def save_selection(selection, path) -> None:
    """临时文件写入成功后才替换目标，避免误覆盖无关 JSON、CSV 或中途变化的文件。"""
    path, suffix = _path(path)
    if not isinstance(selection, Selection):
        raise ValueError("要保存的对象不是 Selection")
    if selection.inverted:
        raise ValueError("暂不支持反选，请先转换为有限选区")
    for region, chunks in selection.regions.items():
        if (not isinstance(region, tuple) or len(region) != 2
                or any(type(v) is not int or not _MIN_INT <= v <= _MAX_INT for v in region)
                or not isinstance(chunks, ChunkSet)):
            raise ValueError("选区含无效的区域坐标或区块位集")
        _validate_region(*region, "选区区域")

    before = _target_stamp(path)
    if before is not None:
        try:
            load_selection(path)
        except ValueError as exc:
            raise ValueError("目标不是有效的有限选区，已拒绝覆盖。%s" % exc) from exc
    stream = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         dir=path.parent, prefix=".selection-", suffix=".tmp",
                                         delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            if suffix == ".csv":
                _write_csv(selection, stream)
            else:
                json.dump(selection.dump(), stream, ensure_ascii=False, indent=1)
            stream.flush()
            os.fsync(stream.fileno())
        if _target_stamp(path) != before:
            raise ValueError("保存期间目标文件已变化，已停止覆盖")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
