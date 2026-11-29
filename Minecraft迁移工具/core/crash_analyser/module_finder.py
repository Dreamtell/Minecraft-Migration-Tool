# core/crash_analyser/module_finder.py
"""在 mods 目录里按类名/包名找 jar：对应 Crash Assistant 的 ModuleFinder。

用途只有一处：MixinApply 判断"这条 mixin 冲突是哪个 jar 引起的"。
规则命中时才扫描，所以这里的性能不是关键路径。

与 Java 版的差异：
    * Java 的 JarEntriesScanner 会递归扫 jar-in-jar 并把容器名报成
      ``outer.jar!nested.jar``；这里只扫顶层 jar，报告顶层 jar 名 ——
      对用户来说"去 mods 里删哪个文件"更直接，也避免把嵌套路径当文件名显示。
    * Java 用线程池并发扫；这里串行（单次最多几百个 jar，且只在命中时调用）。
"""

import zipfile
from pathlib import Path

PACKAGE = "PACKAGE"
CLASS_OR_PACKAGE = "CLASS_OR_PACKAGE"


def normalize_module_name(module_name):
    """`com.example.Foo` / `com/example/Foo.class` → `com/example/foo/`（Java 同款）。"""
    module_name = module_name.lower().replace(".", "/")
    if not module_name.endswith("/"):
        module_name += "/"
    return module_name


def _matches(entry_name, is_dir, search_term, mode):
    normalized = normalize_module_name(entry_name)
    is_class = entry_name.endswith(".class")
    if not is_class and not is_dir:
        return False
    if is_dir:
        return normalized == search_term
    if mode == PACKAGE:
        return False

    without_ext = entry_name[:-6]
    if normalize_module_name(without_ext) == search_term:
        return True

    class_name = without_ext.rsplit("/", 1)[-1].lower()
    if class_name + "/" == search_term:
        return True
    # 内部类 Foo$Bar：Java 版按 $ 拆开后逐个比对
    return any(part + "/" == search_term for part in class_name.split("$"))


def jar_contains_entries(search_terms, jar_path, mode=CLASS_OR_PACKAGE):
    """返回该 jar 是否含有任一搜索词（已归一化）。"""
    prefixes = [normalize_module_name(term) for term in search_terms]
    try:
        with zipfile.ZipFile(jar_path) as jar:
            for info in jar.infolist():
                name = info.filename
                is_dir = info.is_dir()
                if not (is_dir or name.endswith(".class")):
                    continue
                for prefix in prefixes:
                    if _matches(name, is_dir, prefix, mode):
                        return True
    except (OSError, zipfile.BadZipFile):
        return False
    return False


def find_jars_in_folder(search_terms, mods, mods_folder, mode=CLASS_OR_PACKAGE):
    """在 mods 目录里找出包含这些包/类的 jar 名（顶层文件名，去重保序）。"""
    mods_folder = Path(mods_folder)
    if not mods_folder.is_dir():
        return []
    jar_map = {}
    for path in mods_folder.rglob("*.jar"):
        jar_map.setdefault(path.name, path)

    results = []
    seen = set()
    for mod in mods:
        if mod.jar_name in seen or mod.jar_name not in jar_map:
            continue
        if jar_contains_entries(search_terms, jar_map[mod.jar_name], mode):
            results.append(mod.jar_name)
            seen.add(mod.jar_name)
    return results
