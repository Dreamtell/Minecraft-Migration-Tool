"""区块地图的颜色来源。准备工作在后台完成，渲染进程共用同一份取色计划。"""

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from .color_table import capture, from_snapshot
from .model_colors import ModelColors
from .pack_index import IndexedAssets, IndexPlan, prepare_index
from .pack_sources import discover_sources, world_and_instance


FILE_NAME = "mct-colors.json"


@dataclass(frozen=True)
class PalettePlan:
    signature: str = ""
    index: IndexPlan = IndexPlan((), None)
    table: str = ""
    count: int = 0
    skipped: tuple[str, ...] = ()
    # 保留小型快照，换包或重新导出时，已在运行的子进程仍按旧签名绘制。
    snapshot: bytes = field(default=b"", repr=False)


def prepare_palette(dim_dir, *, cache_dir=None, instance=None, table=None, cancel=None):
    """手动选表优先，其次是世界目录、实例目录。损坏的表不阻断地图预览。"""
    from . import maprender

    if not dim_dir or (cancel is not None and cancel.is_set()):
        return PalettePlan()
    world, root = world_and_instance(dim_dir, instance)
    paths = [Path(table)] if table else [world / FILE_NAME]
    if not table and root:
        paths.append(root / FILE_NAME)
    skipped = []
    snapshot, count, selected = b"", 0, ""
    for path in paths:
        try:
            snapshot, count = capture(path)
        except FileNotFoundError:
            if table:
                skipped.append(str(path))
        except (OSError, ValueError, RecursionError, OverflowError):
            skipped.append(str(path))
        else:
            selected = str(path)
            break
    sources = discover_sources(dim_dir, cancel=cancel, instance=instance)
    index = prepare_index(sources, cache_dir or maprender.cache_dir(), cancel) if sources else IndexPlan((), None)
    if cancel is not None and cancel.is_set():
        return PalettePlan()
    signature = ""
    if snapshot or index.sources:
        digest = hashlib.blake2b(digest_size=12)
        digest.update(json.dumps(index.sources).encode())
        digest.update(snapshot)
        signature = digest.hexdigest()
    return PalettePlan(signature, index, selected, count, tuple(skipped), snapshot)


# 只匹配完整名称或下划线分隔的后缀；未知机器、装饰等不猜色。
_SIMILAR = {
    "grass_block": "grass_block", "leaves": "oak_leaves", "planks": "oak_planks",
    "log": "oak_log", "wood": "oak_wood", "stem": "crimson_stem",
    "sandstone": "sandstone", "sand": "sand", "snow": "snow_block",
    "ice": "ice", "gravel": "gravel", "dirt": "dirt", "soil": "dirt",
    "cobblestone": "cobblestone", "stone": "stone", "ore": "stone",
    "bricks": "bricks", "deepslate": "deepslate", "basalt": "basalt",
    "water": "water", "lava": "lava", "terracotta": "terracotta",
}


class PackColors:
    """单个渲染任务独占资源句柄，持久缓存只保存可重新生成的模型颜色。"""

    def __init__(self, plan):
        self.plan = plan
        self._table = from_snapshot(plan.snapshot) if plan.snapshot else None
        self._assets = None
        self._db = None
        self._pending = {}
        self._resolved = {}

    def _open(self):
        self._assets = IndexedAssets(self.plan.index)
        self._models = ModelColors(self._assets.read)
        if not self.plan.index.cache_dir:
            return
        try:
            path = Path(self.plan.index.cache_dir) / "model-colors-v1.sqlite"
            self._db = sqlite3.connect(path, timeout=0.2)
            self._db.execute("CREATE TABLE IF NOT EXISTS colors "
                             "(k BLOB PRIMARY KEY, rgb INTEGER, flags INTEGER) WITHOUT ROWID")
        except sqlite3.Error:
            self._drop_db()

    def _drop_db(self):
        if self._db is not None:
            self._db.close()
            self._db = None

    def _flush(self):
        if self._db is not None and self._pending:
            try:
                with self._db:
                    self._db.executemany("INSERT OR REPLACE INTO colors VALUES (?, ?, ?)",
                                         ((k, *v) for k, v in self._pending.items()))
            except sqlite3.Error:
                self._drop_db()
        self._pending.clear()

    def close(self):
        if self._assets is not None:
            self._assets.close()
        self._flush()
        self._drop_db()

    def resolve(self, name, props):
        if self._table is not None:
            entry = self._table.resolve(name, props)
            if entry is not None:
                return entry
        if not self.plan.index.sources:
            return None
        key = (name, props)
        if key not in self._resolved:
            if len(self._resolved) >= 8192:
                self._resolved.clear()
            self._resolved[key] = self._model(name, props)
        return self._resolved[key]

    def _model(self, name, props):
        if self._assets is None:
            self._open()
        key = hashlib.blake2b(json.dumps((self.plan.signature, name, props)).encode(),
                              digest_size=16).digest()
        if self._db is not None:
            try:
                row = self._db.execute("SELECT rgb, flags FROM colors WHERE k=?", (key,)).fetchone()
                if (row and all(isinstance(v, int) for v in row)
                        and -1 <= row[0] <= 0xFFFFFF and 0 <= row[1] <= 255):
                    return row if row[0] >= 0 else None
            except sqlite3.Error:
                self._drop_db()
        color = self._models.resolve(name, dict(props))
        if self._db is not None:
            self._pending[key] = color or (-1, 0)
            if len(self._pending) >= 128:
                self._flush()
        return color

    @staticmethod
    def estimate(name):
        block = name.rpartition(":")[2]
        for suffix, vanilla in _SIMILAR.items():
            if block == suffix or block.endswith("_" + suffix):
                return "minecraft:" + vanilla
        return None
