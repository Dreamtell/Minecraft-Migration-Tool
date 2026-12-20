"""One filesystem inventory shared by preview, space checking and execution."""
import hashlib
import os
import stat
from pathlib import Path
from core.migrator import (_checked_path, _check_cancel, _is_safe_world_name,
                           _modids_for, _is_safe_path, match_mod)
from core.scanner import compare_versions, get_mod_metadata
from utils.i18n import trp


def _same_mod_files(paths, check_cancel=None):
    """Exact comparison only when cheap metadata cannot rule out equality."""
    _check_cancel(check_cancel)
    if len(paths) < 2:
        return True
    size = paths[0].stat().st_size
    for path in paths[1:]:
        _check_cancel(check_cancel)
        if path.stat().st_size != size:
            return False
    for path in paths[1:]:
        with paths[0].open("rb") as first, path.open("rb") as other:
            while True:
                _check_cancel(check_cancel)
                chunk = first.read(1024 * 1024)
                if chunk != other.read(1024 * 1024):
                    return False
                if not chunk:
                    break
    return True


def _choose_mod(paths, check_cancel=None):
    """Keep the same selection rules without hashing every full JAR first."""
    metadata = []
    for path in paths:
        _check_cancel(check_cancel)
        metadata.append(get_mod_metadata(path))
    versions = [entry[1] for entry in metadata]
    # Declared versions come from the archive bytes. Different declarations
    # prove inequality; filename-inferred versions deliberately do not.
    declared = {version for _, version, kind in metadata
                if kind in ("Fabric", "Forge", "NeoForge")}
    if len(declared) < 2 and _same_mod_files(paths, check_cancel):
        return paths[0], "identical"
    if any(compare_versions(v, v) is None for v in versions):
        return paths[0], "unknown"
    best = 0
    for index in range(1, len(paths)):
        if compare_versions(versions[index], versions[best]) > 0:
            best = index
    tied = [path for path, version in zip(paths, versions)
            if compare_versions(version, versions[best]) == 0]
    reason = "newest" if _same_mod_files(tied, check_cancel) else "equal_version"
    return paths[best], reason


def _inventory_tree(path, check_cancel=None):
    """One scandir pass, using its cached type/size and rejecting links first."""
    pending = [Path(path)]
    while pending:
        _check_cancel(check_cancel)
        directory = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                _check_cancel(check_cancel)
                info = entry.stat(follow_symlinks=False)
                if (stat.S_ISLNK(info.st_mode)
                        or getattr(info, "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1)):
                    raise ValueError(trp("不支持符号链接或目录联接：{0}", entry.path))
                item = Path(entry.path)
                if stat.S_ISDIR(info.st_mode):
                    yield item, True, 0
                    pending.append(item)
                elif stat.S_ISREG(info.st_mode):
                    yield item, False, info.st_size


def _stamp(path, check_cancel, *, digest=False):
    _check_cancel(check_cancel)
    try:
        st = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(trp("目标路径类型冲突：{0}", path))
    key = st.st_size, st.st_mtime_ns, st.st_ino, st.st_ctime_ns
    if digest:
        h = hashlib.sha256()
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                _check_cancel(check_cancel)
                h.update(chunk)
        key += (h.digest(),)
    return key


def verify_item(item, target, check_cancel=None):
    """Never extend the approved removal set at execution time."""
    if item["action"] in ("keep", "conflict"):
        return
    _check_cancel(check_cancel)
    for path, expected in item["stamps"].items():
        if path != item["src"]:
            _checked_path(target, path.relative_to(target))
        if _stamp(path, check_cancel, digest=bool(expected and len(expected) == 5)) != expected:
            raise ValueError(trp("预览后文件已变化，请重新检查：{0}", path))


def _plan_actions(plan, ids, loaders, check_cancel):
    target = plan["target"]
    mods = target / "mods"
    active = [it for it in plan["files"] if it["dst"].parent == mods
              and it["dst"].suffix.lower() == ".jar"]
    installed = {}
    by_id = {}
    if active:
        _checked_path(target, "mods")
        paths = sorted(p for p in mods.glob("*.jar") if p.is_file())
        plan["target_jars"] = {p.name: _stamp(p, check_cancel) for p in paths}
        for path in paths:
            _checked_path(target, path.relative_to(target))
        installed = _modids_for(paths, check_cancel, loaders=loaders)
        for path in paths:
            if path not in installed:
                raise ValueError(trp("预览后文件已变化，请重新检查：{0}", path))
            if installed[path]:
                by_id.setdefault(installed[path], []).append(path)
    reserved = {it["dst"] for it in active}
    counts = dict(add=0, replace=0, keep=0, retire=0, conflict=0)
    details = {key: [] for key in counts}
    for item in plan["files"]:
        _check_cancel(check_cancel)
        src, dst = item["src"], item["dst"]
        before = _stamp(dst, check_cancel)
        action = "add" if before is None else ("replace" if item["overwrite"] else "keep")
        if dst.parent == mods and dst.suffix.lower() == ".jar":
            mid = ids[src]
            item.update(modid=mid, retire={})
            if action != "keep":
                candidates = by_id.get(mid, [])
                conflicts = [p for p in candidates if loaders[p] != loaders[src]
                             or (p != dst and p in reserved)]
                if before and (installed.get(dst) != mid or loaders.get(dst) != loaders[src]):
                    conflicts.append(dst)
                if conflicts or item.get("conflict"):
                    action = "conflict"
                    if conflicts:
                        item["conflict"] = trp("模组 ID、加载器或目标路径冲突，保留原文件：{0}",
                                               " / ".join(p.name for p in dict.fromkeys(conflicts)))
                else:
                    item["retire"] = {p: _stamp(p, check_cancel, digest=True)
                                      for p in candidates if p != dst}
        item["action"] = action
        counts[action] += 1
        details[action].append(item["label"])
        if action == "conflict":
            details[action][-1] += "  ·  " + item["conflict"]
        if action in ("keep", "conflict"):
            continue
        retiring = item.get("retire", {})
        counts["retire"] += len(retiring)
        details["retire"].extend(f"{p.name} → {dst.name}" for p in retiring)
        strong = "retire" in item and (bool(retiring) or before is not None)
        if strong and before:
            before = _stamp(dst, check_cancel, digest=True)
        source_stamp = _stamp(src, check_cancel, digest=strong)
        if not source_stamp or source_stamp[0] != item["size"] or None in retiring.values():
            raise ValueError(trp("预览后文件已变化，请重新检查：{0}", src))
        item["stamps"] = {src: source_stamp, dst: before, **retiring}
    summary = trp("新增 {0} · 覆盖 {1} · 移走 {2} · 跳过 {3} · 冲突 {4}",
                  counts["add"], counts["replace"], counts["retire"], counts["keep"],
                  counts["conflict"])
    plan["impact"] = {"summary": summary, "counts": counts, "details": details}
    # Limit text layout on the GUI thread. Keep the full inventory for execution.
    lines = [f"{label}    {error}" for _, label, error in plan["errors"]]
    lines.extend(plan["warnings"])
    lines.extend(r["message"] for r in plan["mod_resolutions"])
    total = len(lines) + sum(len(items) for items in details.values())
    for key, heading in (("conflict", trp("冲突，未复制")), ("retire", trp("移走旧模组")),
                         ("replace", trp("覆盖文件")), ("keep", trp("保留目标文件")),
                         ("add", trp("新增文件"))):
        if len(lines) < 500:
            lines.extend(f"{heading}    {label}" for label in details[key][:500 - len(lines)])
    if total > 500:
        lines = lines[:500] + [trp("另有 {0} 项未显示", total - 500)]
    plan["impact"]["text"] = "\n".join(lines)


def verify_plan(plan, check_cancel=None):
    """Recheck the inventory before any write, including newly installed aliases."""
    target = plan["target"]
    if "target_jars" in plan:
        mods = _checked_path(target, "mods")
        now = {p.name: _stamp(p, check_cancel) for p in mods.glob("*.jar") if p.is_file()}
        if now != plan["target_jars"]:
            raise ValueError(trp("预览后文件已变化，请重新检查：{0}", mods))
    for item in plan["files"]:
        verify_item(item, target, check_cancel)


def build_migration_plan(src, tgt, world, mods, configs, extras=None,
                         overwrite=False, extra_overwrite=True, marker=None,
                         check_cancel=None):
    source, target = Path(src).resolve(), Path(tgt).resolve()
    if (source == target or source.is_relative_to(target)
            or target.is_relative_to(source)):
        raise ValueError(trp("源目录和目标目录不能重叠"))
    if not source.is_dir() or not target.is_dir():
        raise ValueError(trp("源目录和目标目录必须存在"))
    if world and not _is_safe_world_name(world):
        raise ValueError(trp("存档名称必须是单个文件夹名称：{0}", world))
    prefix = str(marker or "").strip()
    if prefix:
        prefix += " "
    plan = {"source": source, "target": target, "files": [], "dirs": [],
            "errors": [], "warnings": [], "mod_resolutions": [],
            "total_files": 0, "total_size": 0}
    seen_files, seen_dirs = {}, set()
    seen_mods = set()
    # Scope directory reuse to this read-only inventory. Execution still calls
    # _checked_path on every endpoint immediately before changing files.
    checked_dirs = {target}

    def check_target(dst):
        parent = dst.parent
        if parent not in checked_dirs:
            _checked_path(target, parent.relative_to(target))
            if parent.exists() and not parent.is_dir():
                raise ValueError(trp("目标路径类型冲突：{0}", parent))
            checked_dirs.add(parent)
        if not _is_safe_path(dst.relative_to(target)):
            raise ValueError(trp("不安全路径：{0}", dst))
        if dst.is_symlink() or dst.is_junction():
            raise ValueError(trp("不支持符号链接或目录联接：{0}", dst))

    def add_file(src_file, dst, category, policy, size=None):
        _check_cancel(check_cancel)
        check_target(dst)
        # A mods/ entry in Extras must not re-add a selected mod without its
        # rename marker or override the dedicated mod list's overwrite policy.
        if (category == "extra" and dst.parent == target / "mods"
                and src_file in seen_mods):
            return
        if dst.is_dir():
            raise ValueError(trp("目标路径类型冲突：{0}", dst))
        key = str(dst).casefold()
        if key in seen_files:
            if seen_files[key] != src_file:
                raise ValueError(trp("多个源文件指向同一个目标：{0}", dst))
            return
        if src_file.is_symlink() or src_file.is_junction():
            raise ValueError(trp("不支持符号链接或目录联接：{0}", src_file))
        if size is None:
            size = src_file.stat().st_size
        seen_files[key] = src_file
        plan["files"].append({"src": src_file, "dst": dst,
                              "category": category, "overwrite": policy,
                              "size": size, "label": str(dst.relative_to(target))})

    def add_dir(src_dir, dst_dir, category):
        check_target(dst_dir)
        if dst_dir.exists() and not dst_dir.is_dir():
            raise ValueError(trp("目标路径类型冲突：{0}", dst_dir))
        checked_dirs.add(dst_dir)
        key = str(dst_dir).casefold()
        if key not in seen_dirs:
            seen_dirs.add(key)
            plan["dirs"].append({"src": src_dir, "dst": dst_dir,
                                 "category": category,
                                 "label": str(dst_dir.relative_to(target))})

    def add_entry(rel, category, policy, optional=False):
        src_entry, dst_entry = _checked_path(source, rel), _checked_path(target, rel)
        if not src_entry.exists():
            if optional:
                plan["warnings"].append(trp("⚠️ 源存档不存在: {0}，跳过", src_entry))
            else:
                plan["errors"].append((category, str(rel), trp("源不存在")))
            return
        if src_entry.is_file():
            add_file(src_entry, dst_entry, category, policy)
            return
        add_dir(src_entry, dst_entry, category)
        for item, is_dir, size in sorted(_inventory_tree(src_entry, check_cancel)):
            _check_cancel(check_cancel)
            child = dst_entry / item.relative_to(src_entry)
            if is_dir:
                add_dir(item, child, category)
            else:
                add_file(item, child, category, policy, size=size)

    src_mods = _checked_path(source, "mods")
    source_files = {p.name: p for p in src_mods.glob("*.jar") if p.is_file()}
    for raw in dict.fromkeys(mods or []):
        _check_cancel(check_cancel)
        direct = Path(raw)
        if direct.is_absolute() and direct.is_file() and direct.suffix.lower() == ".jar":
            src_file = direct.resolve()
        else:
            matched = match_mod(raw, source_files, {})
            if not matched:
                plan["errors"].append(("mods", str(raw), trp("未找到匹配的文件")))
                continue
            src_file = _checked_path(source, Path("mods") / matched)
        if src_file in seen_mods:
            continue
        seen_mods.add(src_file)
        if src_file.is_symlink() or src_file.is_junction():
            raise ValueError(trp("不支持符号链接或目录联接：{0}", src_file))
        dst = _checked_path(target, Path("mods") / (prefix + src_file.name))
        add_file(src_file, dst, "mods", overwrite)
    if world:
        add_entry(Path("saves") / world, "saves", True, optional=True)
    for rel in dict.fromkeys(configs or []):
        # Validate before joining; an absolute/parent path must not discard config/.
        if not _is_safe_path(rel):
            raise ValueError(trp("不安全路径：{0}", rel))
        add_entry(Path("config") / rel, "config", True)
    for rel in dict.fromkeys(extras or []):
        add_entry(rel, "extra", extra_overwrite)

    # Resolve all jars installed in mods/, including files selected via Extras.
    jars = []
    for item in plan["files"]:
        _check_cancel(check_cancel)
        if item["dst"].parent == target / "mods" and item["dst"].suffix.lower() == ".jar":
            jars.append(item)
    loaders = {}
    ids = _modids_for((item["src"] for item in jars), check_cancel, loaders=loaders)
    selected_ids = {}
    for item in jars:
        if item["src"] not in ids:
            raise ValueError(trp("预览后文件已变化，请重新检查：{0}", item["src"]))
        modid = ids[item["src"]]
        if modid:
            selected_ids.setdefault(modid, []).append(item)
    excluded = set()
    for modid, items in selected_ids.items():
        if len(items) < 2:
            continue
        _check_cancel(check_cancel)
        if len({loaders[it["src"]] for it in items}) > 1:
            for item in items:
                item["conflict"] = trp("同一 Mod ID 选中了不同加载器的文件：{0}", modid)
            continue
        chosen, reason = _choose_mod([item["src"] for item in items], check_cancel)
        skipped = [item for item in items if item["src"] != chosen]
        excluded.update(item["dst"] for item in skipped)
        reason_text = trp({
            "identical": "文件内容相同，保留清单中第一份",
            "newest": "优先保留较新版本",
            "equal_version": "版本相同但内容不同，保留该版本在清单中的第一份",
            "unknown": "版本无法可靠比较，保留清单中第一份",
        }[reason])
        plan["mod_resolutions"].append({
            "modid": modid, "kept": str(chosen),
            "skipped": [str(item["src"]) for item in skipped],
            "skipped_categories": [item["category"] for item in skipped],
            "reason": reason,
            "message": trp("自动处理重复模组 {0}：保留 {1}；跳过 {2}。原因：{3}。",
                            modid, chosen.name,
                            " / ".join(item["src"].name for item in skipped), reason_text),
        })
    plan["files"] = [item for item in plan["files"] if item["dst"] not in excluded]
    _plan_actions(plan, ids, loaders, check_cancel)
    copied = [item for item in plan["files"] if item["action"] in ("add", "replace")]
    plan["total_files"] = len(copied)
    plan["total_size"] = sum(item["size"] for item in copied)
    return plan


def backup_size(target, extras=None, check_cancel=None):
    """Count stored backup ranges, including the separate extras snapshot."""
    from core.migrator import _BACKUP_DIRS, _BACKUP_ROOT_FILES
    target = Path(target).resolve()
    seen, total = set(), 0
    ranges = [("fixed", rel) for rel in list(_BACKUP_DIRS) + list(_BACKUP_ROOT_FILES)]
    ranges.extend(("extras", rel) for rel in (extras or []))
    for group, rel in ranges:
        item = _checked_path(target, rel)
        paths = ([(item, False, item.stat().st_size)] if item.is_file() else
                 _inventory_tree(item, check_cancel) if item.is_dir() else [])
        for child, is_dir, size in paths:
            _check_cancel(check_cancel)
            key = (group, str(child).casefold())
            if not is_dir and key not in seen:
                seen.add(key)
                total += size
    return total
