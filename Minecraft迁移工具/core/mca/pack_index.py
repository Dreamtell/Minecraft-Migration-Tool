"""区块地图用的资源路径索引。每个包单独缓存，工作进程只接收来源清单。"""

import hashlib
import os
import tempfile
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import numpy as np

from .pack_sources import AssetReader, SourceChangedError, iter_assets, iter_directory_index


# 高 48 位是路径摘要，低 15 位是清单序号。目录包另存一条文件元数据摘要，
# 第 16 位区分路径和元数据。缓存不包含路径，最终仍用原始资源名读取。
_SOURCE_MASK = 0x7FFF
_METADATA = 0x8000
_MAX_ENTRIES = 2_000_000
_MAX_PER_SOURCE = 200_000
_last = None


@dataclass(frozen=True)
class IndexPlan:
    sources: tuple[tuple[str, str], ...]
    cache_dir: str | None


def _key(path):
    digest = hashlib.blake2b(path.encode("utf-8"), digest_size=6).digest()
    return int.from_bytes(digest, "big") << 16


def _file_key(token):
    return (int.from_bytes(token[:6], "big") << 16) | _METADATA


def _contains(entries, key):
    value = np.uint64(key)
    pos = entries.searchsorted(value)
    return pos < entries.size and entries[pos] == value


def _verify_file(entries, index, source, token):
    if not _contains(entries, _file_key(token) | index):
        raise SourceChangedError(source)


def _load(file, version):
    try:
        length = file.stat().st_size - 16
        if length < 0 or length > _MAX_PER_SOURCE * 8 or length % 8:
            return None
        with file.open("rb") as stream:
            expected = stream.read(16)
            data = stream.read(length + 1)
        if (len(data) == length
                and hashlib.blake2b(data, salt=version, digest_size=16).digest() == expected):
            keys = np.frombuffer(data, dtype="<u8")
            if not np.any(keys & _SOURCE_MASK):
                return keys
    except OSError:
        pass
    return None


def _store(file, version, keys):
    temp = None
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=file.parent, delete=False) as stream:
            temp = Path(stream.name)
            stream.write(hashlib.blake2b(keys, salt=version, digest_size=16).digest())
            stream.write(keys)
        os.replace(temp, file)
    except OSError:
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass


def _source_keys(source, stamp, cache_dir, cancel, write):
    if cache_dir:
        token = hashlib.blake2b(source.encode("utf-8"), digest_size=16).hexdigest()
        file = Path(cache_dir) / "asset-index-v1" / (token + ".idx")
        version = hashlib.blake2b((token + stamp).encode("utf-8"), digest_size=16).digest()
        keys = _load(file, version)
        if keys is not None:
            return keys
    if stamp.startswith("dir:"):
        values = (entry for name, token in iter_directory_index(source, stamp, cancel)
                  for entry in (_key(name), _file_key(token)))
    else:
        values = (_key(name) for name in iter_assets(source, cancel, stamp))
    keys = np.fromiter(values, dtype="<u8")
    if cache_dir and write and (cancel is None or not cancel.is_set()):
        _store(file, version, keys)
    return keys


def _assemble(plan, cancel=None, *, write=False):
    """只保留最近一份只读索引。达到预算后的来源按需直接读取。"""
    global _last
    previous = _last
    if previous is not None and previous[0] == plan:
        return previous
    raw = bytearray()
    indexed = 0
    for index, (source, stamp) in enumerate(plan.sources):
        if cancel is not None and cancel.is_set():
            return None
        keys = _source_keys(source, stamp, plan.cache_dir, cancel, write)
        if cancel is not None and cancel.is_set():
            return None
        if index > _SOURCE_MASK or len(raw) + keys.nbytes > _MAX_ENTRIES * 8:
            break
        raw.extend((keys | index).tobytes())
        indexed += 1
    entries = np.frombuffer(raw, dtype="<u8")
    entries.sort()
    entries.flags.writeable = False
    result = plan, entries, indexed
    _last = result
    return result


def prepare_index(sources, cache_dir, cancel=None) -> IndexPlan:
    """在后台准备分包索引，取消时不发布残缺的总索引。"""
    plan = IndexPlan(tuple((str(p), str(v)) for p, v in sources),
                     str(Path(cache_dir).absolute()) if cache_dir else None)
    if (cancel is not None and cancel.is_set()) or _assemble(plan, cancel, write=True) is None:
        return IndexPlan((), None)
    return plan


class IndexedAssets:
    """每个线程/进程独立持有读取器，资源缺失时继续向更低优先级回退。"""

    def __init__(self, index_plan):
        self._plan, self._entries, self._indexed = _assemble(index_plan)
        self._reader = AssetReader()
        self._overflow = None

    def _candidates(self, path):
        yield from range(len(self._plan.sources) - 1, self._indexed - 1, -1)
        key = _key(path)
        entries = self._entries
        left = entries.searchsorted(np.uint64(key))
        right = entries.searchsorted(np.uint64(key | _SOURCE_MASK), side="right")
        for tag in entries[left:right][::-1]:
            index = int(tag) & _SOURCE_MASK
            if index < self._indexed:
                yield index

    def read(self, path):
        if not isinstance(path, str) or not path or len(path) > 512 or not path.isascii():
            return None
        for index in self._candidates(path):
            source, stamp = self._plan.sources[index]
            check = None
            if stamp.startswith("dir:"):
                entries, tag = self._entries, index
                if index >= self._indexed:
                    # 超出总预算时只暂存最近一个目录包，仍逐文件核实修改和删除。
                    if self._overflow is None or self._overflow[0] != index:
                        keys = _source_keys(source, stamp, self._plan.cache_dir, None, False)
                        self._overflow = index, np.sort(keys)
                    entries, tag = self._overflow[1], 0
                    if not _contains(entries, _key(path)):
                        continue
                check = partial(_verify_file, entries, tag, source)
            data = self._reader.read(source, path, stamp, check)
            if data:
                return data
        return None

    def close(self):
        self._overflow = None
        self._reader.close()
