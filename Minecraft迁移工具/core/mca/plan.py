"""Snapshot the inputs to a region operation across a user confirmation."""

import hashlib
import os
import re
from pathlib import Path

from .chunkdata import KINDS

_DATA_FILE = re.compile(r"(?:r\.(-?\d+)\.(-?\d+)\.mca|c\.(-?\d+)\.(-?\d+)\.mcc)", re.I)


def _dimension_files(directory, coords):
    """Only watch affected regions, including absent slots and orphan sidecars.

    Enumerate directory entries once per kind instead of stat'ing up to 1024
    potential external chunk files for every region in a large selection.
    """
    root = Path(directory).expanduser().resolve()
    stamps = {}
    for kind in KINDS:
        folder = root / kind
        if folder.resolve() != folder:
            raise ValueError(f"拒绝写入链接路径 {folder}")
        try:
            entries = os.scandir(folder)
        except FileNotFoundError:
            continue
        with entries:
            for entry in entries:
                match = _DATA_FILE.fullmatch(entry.name)
                if not match:
                    continue
                rx, rz, x, z = match.groups()
                coord = (int(rx), int(rz)) if rx else (int(x) >> 5, int(z) >> 5)
                if coord not in coords:
                    continue
                if not entry.is_file(follow_symlinks=False) or entry.is_symlink():
                    raise ValueError(f"拒绝写入链接路径 {entry.path}")
                # Same-length edits can preserve timestamps. Hash in bounded
                # buffers on the worker thread, never load a whole world here.
                with open(entry.path, "rb") as handle:
                    stat = os.fstat(handle.fileno())
                    digest = hashlib.file_digest(handle, "sha256").digest()
                stamps[kind, entry.name] = (stat.st_dev, stat.st_ino, stat.st_size,
                                            stat.st_mtime_ns, stat.st_ctime_ns, digest)
    return root, stamps


def operation_snapshot(selection, source, target=None, *, offset=(0, 0, 0), options=()):
    """Bind a preview to its arguments and the state of all relevant files."""
    coords = set(selection.region_coords())
    src = _dimension_files(source, coords)
    dst = None
    if target is not None:
        dx, _, dz = offset
        if dx or dz:
            # One translated region spans at most four destination regions.
            xs = {dx // 512, (dx + 511) // 512}
            zs = {dz // 512, (dz + 511) // 512}
            coords = {(rx + x, rz + z) for rx, rz in coords for x in xs for z in zs}
        dst = _dimension_files(target, coords)
    return selection.dump(), src, dst, offset, options
