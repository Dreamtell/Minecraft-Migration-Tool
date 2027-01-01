"""Forge 导出和随程序发布的模组色表共用方块 ID、状态键和颜色校验。"""

import hashlib
import json
import re
import stat
import zlib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path


BUILTIN = Path(__file__).resolve().parent / "data" / "mod_colors_1_20.json"
VERSION = "1.20.1"
MAX_BYTES = 16 << 20
MAX_COLORS = 150_000
_BLOCK = re.compile(r"[a-z0-9_.-]+:[a-z0-9_./-]+")
_STATE = re.compile(r"[a-z0-9_]+=[a-z0-9_.-]+(?:,[a-z0-9_]+=[a-z0-9_.-]+)*")
_RGB = re.compile(r"#[0-9a-fA-F]{6}")


@dataclass(frozen=True)
class ColorTable:
    colors: dict[str, int | tuple[int, dict[str, int]]] = field(default_factory=dict)
    # 仅离线贴图可能需要按群系染色。Forge 采色已经是最终 RGB。
    tints: dict[str, int] = field(default_factory=dict)
    signature: str = ""

    def resolve(self, name, props):
        entry = self.colors.get(name)
        if entry is None:
            return None
        if isinstance(entry, tuple):
            default, states = entry
            entry = states.get(",".join(k + "=" + v for k, v in props), default)
        return entry, self.tints.get(name, 0)


def _rgb(value):
    if not isinstance(value, str) or not _RGB.fullmatch(value):
        raise ValueError("RGB")
    return int(value[1:], 16)


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def decode(raw, *, builtin=False, require_version=False):
    # 先拦截异常数量的 JSON 容器，避免小文件展开成数百万个对象。
    if (len(raw) > MAX_BYTES or raw.count(b"{") + raw.count(b"[") > 2 * MAX_COLORS + 4
            or raw.count(b",") > 2_000_000):
        raise ValueError("size")
    data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
    if (not isinstance(data, dict) or type(data.get("format")) is not int
            or data["format"] != 1 or not isinstance(data.get("colors"), dict)
            or not data["colors"]):
        raise ValueError("format")
    if (builtin or require_version) and data.get("minecraft") != VERSION:
        raise ValueError(f"需要 Minecraft {VERSION} 采色表")
    result = {}
    total = len(data["colors"])
    for block, entry in data["colors"].items():
        if total > MAX_COLORS or len(block) > 512 or not _BLOCK.fullmatch(block):
            raise ValueError("block")
        if isinstance(entry, str):
            result[block] = _rgb(entry)
            continue
        if not isinstance(entry, dict) or not isinstance(entry.get("states"), dict):
            raise ValueError("states")
        total += len(entry["states"])
        if total > MAX_COLORS:
            raise ValueError("count")
        states = {}
        for key, value in entry["states"].items():
            if len(key) > 2048 or not _STATE.fullmatch(key):
                raise ValueError("state")
            pairs = key.split(",")
            if len({pair.partition("=")[0] for pair in pairs}) != len(pairs):
                raise ValueError("duplicate property")
            key = ",".join(sorted(pairs, key=lambda pair: pair.partition("=")[0]))
            if key in states:
                raise ValueError("duplicate state")
            states[key] = _rgb(value)
        result[block] = (_rgb(entry.get("default")), states)
    if not builtin:
        return ColorTable(result)
    tints = data.get("tints", {})
    if not isinstance(tints, dict) or any(
            name not in result or type(flag) is not int or flag not in (2, 4, 8)
            for name, flag in tints.items()):
        raise ValueError("tints")
    signature = hashlib.blake2b(raw, digest_size=8).hexdigest()
    return ColorTable(result, tints, signature)


def read_bytes(path):
    info = path.stat(follow_symlinks=False)
    if (not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("file")
    with path.open("rb") as stream:
        return stream.read(MAX_BYTES + 1)


@lru_cache(maxsize=1)
def from_snapshot(snapshot):
    return decode(zlib.decompress(snapshot))


def capture(path):
    snapshot = zlib.compress(read_bytes(path), 1)
    return snapshot, len(from_snapshot(snapshot).colors)


@lru_cache(maxsize=1)
def bundled():
    """每个进程只读一次，不把整份内置表打包进每个区域的任务参数。"""
    try:
        return decode(read_bytes(BUILTIN), builtin=True)
    except (OSError, ValueError, RecursionError, OverflowError):
        return ColorTable()
