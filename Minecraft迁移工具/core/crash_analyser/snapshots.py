# core/crash_analyser/snapshots.py
"""mod 列表快照与差分：给"A 是不是刚装/刚更新的"提供依据。

崩溃规则的几条组合规则（AzureLib / EpicFight / Create6）只在"最近有 mod 变动"
时才报；上游靠 Crash Assistant 自己的 ModListDiff。Python 侧没有注入，
所以每次诊断时留一份快照，下次对比。

存放位置跟配置文件走：``Path(CONFIG_FILE).parent / "crash_snapshots"``
（和 ``migration_history`` 的约定一致，``MCTOOL_CONFIG`` 指向临时文件时快照也跟着走）。

语义：
    * 第一次运行**没有上一份快照** → 差分为空（不能把"全部 mod"当成新增，
      否则第一次点诊断就会把三条组合规则全炸出来）；
    * 比较键优先用 mod id，没有 id 时退回 jar 名（同一版本换了文件名不算更新）；
    * 版本任一为空时不算"更新"，避免把 "未知" 当成变化。
"""

import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from .modlist import Mod

SNAPSHOT_DIRNAME = "crash_snapshots"


@dataclass
class ModDiff:
    added: list = field(default_factory=list)
    removed: list = field(default_factory=list)
    updated: list = field(default_factory=list)

    @property
    def is_empty(self):
        return not (self.added or self.removed or self.updated)


def snapshot_root():
    from utils.config import CONFIG_FILE
    return Path(CONFIG_FILE).parent / SNAPSHOT_DIRNAME


def snapshot_path(instance_dir):
    key = hashlib.sha1(str(Path(instance_dir).absolute()).lower().encode("utf-8")).hexdigest()[:12]
    return snapshot_root() / ("%s.json" % key)


def load_snapshot(instance_dir):
    """返回上次快照的 mod 列表（列表元素是 dict）；没有则 None。"""
    path = snapshot_path(instance_dir)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    mods = data.get("mods")
    return mods if isinstance(mods, list) else None


def save_snapshot(instance_dir, mods):
    from utils.file_io import atomic_json
    path = snapshot_path(instance_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(path, {
        "instance": str(Path(instance_dir).absolute()),
        "saved_at": int(time.time()),
        "mods": [_entry(mod) for mod in mods],
    })
    return path


def diff_and_update(instance_dir, mods, update=True):
    """对比"上次快照"和当前 mod 列表；默认顺手把当前写成新快照。"""
    previous = load_snapshot(instance_dir)
    if update:
        try:
            save_snapshot(instance_dir, mods)
        except OSError:
            pass
    if previous is None:
        return ModDiff()
    return diff_mods(previous, mods)


def diff_mods(previous, current):
    """previous 可以是 dict 列表（快照）或 Mod 列表，current 是 Mod 列表。"""
    prev_map = {_key(_field(item, "mod_id"), _field(item, "jar_name")): item for item in previous}
    curr_map = {_key(mod.mod_id, mod.jar_name): mod for mod in current}

    diff = ModDiff()
    for key, mod in curr_map.items():
        old = prev_map.get(key)
        if old is None:
            diff.added.append(mod)
            continue
        old_version = _field(old, "version")
        if old_version and mod.version and old_version != mod.version:
            diff.updated.append(mod)

    for key, old in prev_map.items():
        if key not in curr_map:
            diff.removed.append(_as_mod(old))
    return diff


def _as_mod(item):
    if isinstance(item, dict):
        return Mod(jar_name=item.get("jar") or "", mod_id=item.get("mod_id"),
                   version=item.get("version"))
    return item


def _entry(mod):
    return {"jar": mod.jar_name, "mod_id": mod.mod_id, "version": mod.version}


def _field(item, name):
    return item.get(name) if isinstance(item, dict) else getattr(item, name, None)


def _key(mod_id, jar_name):
    value = mod_id or jar_name or ""
    return value.lower()
