"""Read-only rollback inventory shared by the history dialogs and restore worker."""
from pathlib import Path
import tempfile

from core import migrator as m
from core.migration_plan import _inventory_tree, _stamp
from utils.i18n import trp


def _snapshot(path, cancel):
    def fingerprint(item):
        stamp = _stamp(item, cancel, digest=True)
        if stamp is None:
            raise ValueError(trp("预览后文件已变化，请重新检查：{0}", item))
        return stamp

    if not path.exists():
        return {}
    if not path.is_dir():
        return {".": fingerprint(path)}
    state = {".": None}
    for item, directory, _ in _inventory_tree(path, cancel):
        state[item.relative_to(path).as_posix()] = None if directory else fingerprint(item)
    return state


def build_restore_plan(target, backup, parts, world="", record_id="", check_cancel=None):
    """Freeze both sides. None is a directory, missing keys denote absent paths."""
    target, backup = Path(target).resolve(), Path(backup)
    parts = frozenset(parts)
    if not parts or not parts.issubset(m._RESTORE_PARTS):
        raise ValueError(trp("请选择要回滚的内容"))
    if not target.is_dir() or not backup.is_dir():
        raise ValueError(trp("❌ 恢复失败：备份目录不存在"))
    if any(p.is_symlink() or p.is_junction() for p in (backup, m.get_backup_path(target))):
        raise ValueError(trp("不支持符号链接或目录联接：{0}", backup))
    backup = backup.resolve()
    manifest_path = m._checked_path(backup, m._BACKUP_MANIFEST)
    manifest = m.read_manifest(backup)
    expected = record_id or (manifest.get("record") if isinstance(manifest, dict) else "")
    if not m.valid_record_manifest(backup, expected):
        raise ValueError(trp("备份清单不完整或与记录不符"))
    flags = manifest or {}
    changes = {"add": [], "replace": [], "remove": [], "keep": [], "archive": []}
    states, worlds, extras = {}, [], []
    plan = dict(target=target, backup=backup, parts=parts, record_id=record_id,
                world=world, manifest=_stamp(manifest_path, check_cancel, digest=True),
                states=states, changes=changes, worlds=worlds, extras=extras, flags=manifest)

    def inspect(rel, source, existed, directory=None):
        current = m._checked_path(target, rel)
        if existed is None and manifest is not None and not source.exists():
            raise ValueError(trp("{0}: 备份不完整或路径类型不符", rel))
        if existed is None and not source.exists():
            return
        if source.exists() and current.exists() and source.is_dir() != current.is_dir():
            raise ValueError(trp("目标路径类型冲突：{0}", current))
        if (existed is not None and existed != source.exists()) or (
                directory is not None and any(p.exists() and p.is_dir() != directory
                                              for p in (source, current))):
            raise ValueError(trp("{0}: 备份不完整或路径类型不符", rel))
        old, now = _snapshot(source, check_cancel), _snapshot(current, check_cancel)
        states[rel] = old, now
        if rel == "saves":
            groups = {}
            for index, tree in enumerate((old, now)):
                for key, stamp in tree.items():
                    if key != ".":
                        name = key.split("/", 1)[0]
                        groups.setdefault(Path(name), ({}, {}))[index][key] = stamp
            for group, (before, after) in sorted(groups.items()):
                name = str(group)
                m._checked_path(current, name)
                if before.keys() == after.keys() and all(
                        (v and v[-1]) == (after[k] and after[k][-1]) for k, v in before.items()):
                    continue
                if after and (world or not before) and name.casefold() != str(world or "").casefold():
                    changes["keep"].append("saves/" + name)
                    continue
                if after:
                    changes["archive"].append("saves/" + name)
                worlds.append((name, bool(before), bool(after)))
                compare("saves", before, after)
        else:
            compare(rel, old, now)

    def compare(rel, old, now):
        for key in sorted(old.keys() | now.keys()):
            path = rel if key == "." else f"{rel}/{key}"
            if key in old and old[key] is not None:
                changes["replace" if now.get(key) else "add"].append(path)
            if key in now and now[key] is not None and not old.get(key):
                changes["remove"].append(path)

    for name in m._BACKUP_DIRS:
        if name in parts:
            inspect(name, m._checked_path(backup, name), flags.get("dirs", {}).get(name), True)
    if "files" in parts:
        for name in m._BACKUP_ROOT_FILES:
            inspect(name, m._checked_path(backup, Path(m._BACKUP_FILES_SUBDIR) / name),
                    flags.get("files", {}).get(name), False)
    if "extras" in parts:
        for raw, existed in sorted(flags.get("extras", {}).items(), key=lambda kv: len(kv[0])):
            rel = m._norm_rel(raw)
            if not rel:
                raise ValueError(trp("不安全路径：{0}", raw))
            path = Path(rel)
            if path.parts[0].casefold() == "saves":
                if "saves" not in states:
                    changes["keep"].append(rel)
                continue
            if any(path == Path(parent) or Path(parent) in path.parents for parent in states):
                continue
            extras.append(rel)
            inspect(rel, m._checked_path(backup, Path(m._BACKUP_EXTRAS_SUBDIR) / rel), existed)
        for parent in flags.get("created_parents", []):
            m._checked_path(target, parent)

    plan["summary"] = trp("新增 {0} · 覆盖 {1} · 移除 {2} · 原位保留 {3} · 另存 {4}",
                          *(len(items) for items in changes.values()))
    if changes["archive"]:
        plan["summary"] += "\n" + trp("当前存档将另存到目标实例的 .migrate_backup_recovery-* 目录")
    lines = []
    for key, label in (("keep", trp("原位保留")), ("archive", trp("另存当前存档")),
                       ("remove", trp("移除文件")), ("replace", trp("覆盖文件")),
                       ("add", trp("新增文件"))):
        lines.extend(f"{label}    {value}" for value in changes[key])
    plan["text"] = "\n".join(lines[:500])
    if len(lines) > 500:
        plan["text"] += "\n" + trp("另有 {0} 项未显示", len(lines) - 500)
    return plan


def restore_worlds(plan, log):
    """Keep unrelated worlds in place and move changed originals out of pruning scope."""
    target = m._checked_path(plan["target"], "saves")
    source = m._checked_path(plan["backup"], "saves")
    recovery = None
    if source.is_dir():
        target.mkdir(exist_ok=True)
    for name, restore, archive in plan["worlds"]:
        dst = m._checked_path(target, name)
        if archive:
            if recovery is None:
                recovery = Path(tempfile.mkdtemp(prefix=".migrate_backup_recovery-", dir=plan["target"]))
                if log:
                    log(trp("当前存档另存位置：{0}", recovery), "WARNING")
            dst.rename(recovery / name)
        try:
            if restore:
                src = m._checked_path(source, name)
                if src.is_dir():
                    m._replace_tree_by_copy(src, dst)
                else:
                    m._atomic_copy_file(src, dst)
        except Exception:
            if archive and not dst.exists():
                (recovery / name).rename(dst)
            raise
    if not source.exists() and target.is_dir() and not any(target.iterdir()):
        target.rmdir()
