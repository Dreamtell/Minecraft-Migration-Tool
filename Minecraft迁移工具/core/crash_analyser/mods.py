# core/crash_analyser/mods.py
"""从实例目录收集 mod 列表，喂给崩溃规则。

规则里需要 mod 列表的地方有三类：
    1. 只判断"装没装"（Optifine / Rubidium / KubeJS / IrlandaCore …）；
    2. 需要版本（Indium 看 sodium 版本、Create6 看 create/railways 版本）；
    3. 需要 mixin 配置名到 jar 的映射（MixinApply 定位冲突方）。

数据来源按可信度排序：
    * 实例根目录的 modlist.txt（Crash Assistant 自己写出的，含 mixinConfigs / jar-in-jar）
    * mods/*.jar 的元数据（fabric.mod.json / META-INF/mods.toml / neoforge.mods.toml），
      这里复用 core/scanner.py 的解析，不重复造轮子
    * jar 里顶层 ``*.mixins.json`` 条目（modlist.txt 不存在时的兜底，属于启发式）

不联网、不改动用户的 jar。
"""

import zipfile
from pathlib import Path

from .mod_health import loader_tags
from .modlist import Mod, parse_modlist_file


def load_mods(instance_dir, *, jar_health=None):
    """先按 modlist.txt 再按 jar 名收集模组，可同时填充本次诊断的健康检查数据。"""
    instance_dir = Path(instance_dir)
    mods = {}

    modlist = instance_dir / "modlist.txt"
    if modlist.is_file():
        try:
            for mod in parse_modlist_file(modlist, instance_dir / "mods"):
                mods[mod.jar_name] = mod
        except Exception:
            # modlist.txt 损坏不该阻断诊断：退回只扫 jar
            pass

    mods_dir = instance_dir / "mods"
    if mods_dir.is_dir():
        for jar in sorted(mods_dir.glob("*.jar")):
            mod = mods.get(jar.name)
            if mod is None:
                mod = Mod(jar_name=jar.name)
                mods[jar.name] = mod

            needs_metadata = mod.mod_id is None or mod.version is None
            if not needs_metadata and mod.mixin_configs and jar_health is None:
                continue
            try:
                with zipfile.ZipFile(jar) as archive:
                    if needs_metadata:
                        metadata = _read_metadata(jar, archive)
                        if metadata:
                            mod.mod_id = mod.mod_id or metadata[0]
                            mod.version = mod.version or metadata[1]
                    if not mod.mixin_configs:
                        mod.mixin_configs = _mixin_configs_from_jar(archive)
                    if jar_health is not None:
                        jar_health[jar] = True, loader_tags(archive)
            except (OSError, zipfile.BadZipFile):
                if jar_health is not None:
                    jar_health[jar] = False, set()

    return list(mods.values())


def _read_metadata(jar_path, archive):
    """复用 core/scanner.get_mod_metadata，返回 (modid, version) 或 None。"""
    try:
        from core.scanner import get_mod_metadata
    except Exception:
        return None
    try:
        mod_id, version, _loader = get_mod_metadata(jar_path, _archive=archive)
    except Exception:
        return None
    mod_id = _clean(mod_id)
    version = _clean(version)
    if mod_id is None and version is None:
        return None
    return mod_id, version


def _clean(value):
    if value is None:
        return None
    value = str(value).strip()
    if not value or value in ("未知", "?", "Unknown"):
        return None
    if any(marker in value for marker in ("${", "{")):
        return None
    return value


def _mixin_configs_from_jar(archive):
    """顶层 mixin 配置文件名（`xxx.mixins.json` / `mixins.xxx.json`）。

    这是 modlist.txt 缺失时的兜底：足够给 MixinApply 把配置映射回 jar，
    但不如运行时写出的 modlist.txt 精确（后者还含 jar-in-jar 的归属）。
    """
    result = []
    for name in archive.NameToInfo:
        if "/" in name:
            continue
        lower = name.lower()
        if lower.endswith(".mixins.json") or (lower.startswith("mixins.") and lower.endswith(".json")):
            result.append(name)
    return sorted(result)
