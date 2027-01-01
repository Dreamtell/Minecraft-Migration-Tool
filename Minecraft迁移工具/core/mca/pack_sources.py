"""离线地图的本地资源来源。只读归档和目录，不解压到磁盘、不加载模组代码。"""

import hashlib
import io
import json
import os
import re
import stat
import struct
import zipfile
import zlib
from collections import OrderedDict
from itertools import islice
from pathlib import Path, PureWindowsPath


_ASSET = re.compile(
    r"assets/[a-z0-9_.-]+/(?:(?:blockstates|models)/[a-z0-9_./-]+\.json"
    r"|textures/[a-z0-9_./-]+\.png(?:\.mcmeta)?)")
_MAX_FILES = 100_000
_MAX_JSON = 1 << 20
_MAX_PNG = 8 << 20
_MAX_ARCHIVES = 6
_ERRORS = (OSError, EOFError, ValueError, RuntimeError, OverflowError, struct.error,
           zipfile.BadZipFile, zlib.error)


class SourceChangedError(RuntimeError):
    """资源版本已失效，上层需要放弃本轮渲染并重新准备配色。"""


def archive_stamp(info):
    # 同名归档被原子替换时，文件标识也会变。
    return f"{info.st_mtime_ns:x}-{info.st_size:x}-{info.st_ino:x}"


def _file_token(name, info):
    # Windows 的 scandir 不提供文件号，创建时间无需另一次系统调用。
    identity = getattr(info, "st_birthtime_ns", info.st_ino)
    raw = f"{name}:{info.st_mtime_ns}:{info.st_size}:{identity}"
    return hashlib.blake2b(raw.encode(), digest_size=12).digest()


def _directory_stamp(tokens):
    return "dir:" + hashlib.blake2b(b"".join(sorted(tokens)), digest_size=12).hexdigest()


def _asset_name(name):
    return (isinstance(name, str) and len(name) <= 512 and _ASSET.fullmatch(name)
            and all(part and not part.endswith(".") for part in name.split("/")))


def _info(path):
    """忽略软链接、目录联接和其它重解析点。"""
    try:
        info = path.stat(follow_symlinks=False)
    except (OSError, ValueError):
        return None
    if (not stat.S_ISLNK(info.st_mode)
            and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        return info
    return None


def _directory(path):
    info = _info(path)
    return bool(info and stat.S_ISDIR(info.st_mode))


def _world(dim):
    if dim.parent.name.lower() == "saves" or (dim / "level.dat").is_file():
        return dim
    if dim.name.startswith("DIM"):
        return dim.parent
    for depth, parent in enumerate(islice(dim.parents, 12)):
        if parent.name.lower() == "saves":
            break
        if depth and parent.name == "dimensions":
            return parent.parent
    return dim


def world_and_instance(dim_dir, instance=None):
    """返回存档和实例根目录。手工指定实例优先，独立存档不向上猜测整合包。"""
    world = _world(Path(dim_dir).absolute())
    if instance:
        instance = Path(instance).absolute()
    elif world.parent.name.lower() == "saves":
        instance = world.parent.parent
    elif (world.name.lower() in ("world", "world_nether", "world_the_end")
          or (world.parent / "server.properties").is_file()):
        instance = world.parent
    else:
        instance = None
    return world, instance if instance and _directory(instance) else None


def _enabled(instance):
    options = instance / "options.txt"
    info = _info(options)
    if not info or not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_JSON:
        return
    try:
        with options.open("rb") as f:
            lines = f.read(_MAX_JSON).decode("utf-8-sig").splitlines()
        raw = next((s.partition(":")[2] for s in lines if s.startswith("resourcePacks:")), "[]")
        packs = json.loads(raw)
    except (OSError, ValueError, RecursionError):
        return
    if not isinstance(packs, list):
        return
    for value in packs[:128]:
        if not isinstance(value, str) or value == "vanilla":
            continue
        name = value.removeprefix("file/")
        if (name and len(name) <= 255 and not name.endswith((".", " "))
                and not re.search(r'[/\\:\x00]', name)
                and not PureWindowsPath(name).is_reserved()):
            yield name


def _sources(instance, world, cancel):
    mods = instance / "mods" if instance else None
    if mods and _directory(mods):
        jars = []
        try:
            with os.scandir(mods) as entries:
                for entry in islice(entries, 8192):
                    if cancel is not None and cancel.is_set():
                        return
                    if not entry.name.startswith(".") and entry.name.lower().endswith(".jar"):
                        jars.append(entry.name)
        except OSError:
            pass
        for name in sorted(jars, key=str.casefold):
            yield mods / name, False
    if instance and _directory(instance / "resourcepacks"):
        for name in _enabled(instance):
            yield instance / "resourcepacks" / name, True
    yield world / "resources.zip", False


def _loose_assets(root, cancel):
    """只进入资源命名空间中的模型、方块状态和纹理子目录。"""
    base = root / "assets"
    if not _directory(base):
        return
    remaining = _MAX_FILES
    pending = [(base, "assets", 0)]
    while pending and remaining:
        folder, prefix, depth = pending.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if cancel is not None and cancel.is_set():
                        return
                    if not remaining:
                        return
                    remaining -= 1
                    if depth == 1 and entry.name not in ("blockstates", "models", "textures"):
                        continue
                    name = prefix + "/" + entry.name
                    if len(name) > 512 or not re.fullmatch(r"[a-z0-9_.-]+", entry.name):
                        continue
                    info = _info(entry)
                    if not info:
                        continue
                    if stat.S_ISDIR(info.st_mode) and depth < 24:
                        pending.append((entry.path, name, depth + 1))
                    elif stat.S_ISREG(info.st_mode) and _asset_name(name):
                        yield name, info
        except OSError:
            continue


def discover_sources(dim_dir, cancel=None, instance=None):
    """按从低到高的覆盖顺序返回 (绝对路径, 版本指纹)。单独存档也使用世界资源。"""
    if not dim_dir or (cancel is not None and cancel.is_set()):
        return []
    if not _directory(Path(dim_dir)):
        return []
    world, instance = world_and_instance(dim_dir, instance)
    result = []
    for source, loose in _sources(instance, world, cancel):
        if cancel is not None and cancel.is_set():
            return []
        info = _info(source)
        if not info:
            continue
        if stat.S_ISREG(info.st_mode) and (not loose or source.suffix.lower() == ".zip"):
            version = archive_stamp(info)
        elif loose and stat.S_ISDIR(info.st_mode):
            # 目录时间戳不会反映已有贴图的修改。按文件元数据计算与遍历顺序无关的指纹。
            parts = [_file_token(name, s) for name, s in _loose_assets(source, cancel)]
            if not parts:
                continue
            version = _directory_stamp(parts)
        else:
            continue
        result.append((str(source), version))
    return [] if cancel is not None and cancel.is_set() else result


class _BoundedFile(io.BufferedReader):
    # ZipFile 在打开时会一次读入整个中央目录。目录过大的归档跳过。
    def read(self, size=-1):
        if size > 8 << 20:
            raise zipfile.BadZipFile("oversized ZIP directory")
        return super().read(size)


def iter_directory_index(source, stamp, cancel=None):
    """建索引与发现之间也可能发生更改，校验整包后才能发布索引。"""
    root = Path(source)
    tokens = []
    if _directory(root):
        for name, info in _loose_assets(root, cancel):
            token = _file_token(name, info)
            tokens.append(token)
            yield name, token
    if (cancel is None or not cancel.is_set()) and _directory_stamp(tokens) != stamp:
        raise SourceChangedError(source)


def iter_assets(source, cancel=None, stamp=None):
    """枚举候选路径，不解压文件内容。"""
    if cancel is not None and cancel.is_set():
        return
    path = Path(source)
    if stamp is None and _directory(path):
        for name, _ in _loose_assets(path, cancel):
            yield name
        return
    reader = AssetReader()
    try:
        for item in reader._archive(path, stamp).infolist():
            if cancel is not None and cancel.is_set():
                return
            if _asset_name(item.filename):
                yield item.filename
    except SourceChangedError:
        raise
    except _ERRORS:
        return
    finally:
        reader.close()


class AssetReader:
    """单线程按需读取。限制每个文件大小、打开的归档数以及常驻目录项数。"""

    def __init__(self):
        self._opened = OrderedDict()

    def _discard(self):
        _, (stream, archive, _) = self._opened.popitem(last=False)
        archive.close()
        stream.close()

    def close(self):
        while self._opened:
            self._discard()

    def _archive(self, source, stamp=None):
        if source in self._opened:
            stream, archive, checked_stamp = self._opened[source]
            if stamp is not None and stamp != checked_stamp:
                if checked_stamp is not None or archive_stamp(os.fstat(stream.fileno())) != stamp:
                    raise SourceChangedError(source)
                self._opened[source] = stream, archive, stamp
            self._opened.move_to_end(source)
            return archive
        info = _info(source)
        if not info or not stat.S_ISREG(info.st_mode):
            if stamp is not None:
                raise SourceChangedError(source)
            raise OSError("invalid archive")
        try:
            stream = _BoundedFile(io.FileIO(source, "rb"))
        except FileNotFoundError as exc:
            if stamp is not None:
                raise SourceChangedError(source) from exc
            raise
        try:
            # 校验实际打开的句柄，避免路径检查后到打开前再次换包。
            if stamp is not None and archive_stamp(os.fstat(stream.fileno())) != stamp:
                raise SourceChangedError(source)
            archive = zipfile.ZipFile(stream)
        except Exception:
            stream.close()
            raise
        self._opened[source] = stream, archive, stamp
        while len(self._opened) > 1 and (
                len(self._opened) > _MAX_ARCHIVES
                or sum(len(z.infolist()) for _, z, _ in self._opened.values()) > _MAX_FILES):
            self._discard()
        return archive

    def read(self, source, path, stamp=None, verify_file=None):
        if not _asset_name(path):
            return None
        limit = _MAX_PNG if path.endswith(".png") else _MAX_JSON
        root = Path(source)
        try:
            loose = stamp.startswith("dir:") if stamp else root not in self._opened and _directory(root)
            if loose:
                if stamp and not _directory(root):
                    raise SourceChangedError(root)
                if stamp and verify_file is None:
                    # 独立调用时没有文件索引，需核实目录。地图读取始终提供校验函数。
                    for _ in iter_directory_index(root, stamp):
                        pass
                node = root
                for part in path.split("/"):
                    if PureWindowsPath(part).is_reserved():
                        return None
                    node = node / part
                    info = _info(node)
                    if not info:
                        if verify_file is not None:
                            raise SourceChangedError(root)
                        return None
                if verify_file is not None:
                    verify_file(_file_token(path, info))
                if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
                    return None
                with node.open("rb") as file:
                    data = file.read(info.st_size + 1)
                    if verify_file is not None:
                        verify_file(_file_token(path, os.fstat(file.fileno())))
            else:
                archive = self._archive(root, stamp)
                member = archive.getinfo(path)
                if (member.file_size > limit or member.compress_size > limit + 65536
                        or member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                    return None
                with archive.open(member) as file:
                    data = file.read(limit + 1)
            return data if len(data) <= limit else None
        except SourceChangedError:
            raise
        except FileNotFoundError as exc:
            if verify_file is not None:
                raise SourceChangedError(root) from exc
            return None
        except (KeyError, *_ERRORS):
            return None
