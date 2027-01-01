# core/scanner.py
import hashlib
import io
import itertools
import zipfile
import json
import re
import threading
import tempfile
import tomllib
from contextlib import nullcontext
from functools import partial
from pathlib import Path

# 仅在生成界面文案时导入 i18n，避免元数据扫描子进程加载 tkinter。

# 模组图标缓存目录（和日志文件一样放用户目录，不动用户实例里的东西）
ICON_CACHE_DIR = Path.home() / ".minecraft_migrate_icons"


def normalize_mod_name(name):
    """去除文件名中的 [前缀] 部分"""
    if name.startswith("[") and "]" in name:
        return name.split("]", 1)[1].strip()
    return name


def _version_parts(v):
    """把版本号切成可比较的段：数字段是 (0, 数值)，字母段是 (1, 小写串)。

    支持 `1.20.1`、`0.14.21`、`2.0.0-beta.1`、`1.19.2-0.14.21`、`v1.2` 这类写法。
    解析不出来（空串 / "?" / 全是符号）返回 None。
    """
    s = str(v or "").strip().lstrip("vV")
    if not s or s == "?":
        return None
    out = []
    for p in re.split(r"[.\-_+ ]+", s):
        if not p:
            continue
        if p.isdigit():
            out.append((0, int(p)))
            continue
        m = re.match(r"^(\d+)([a-zA-Z].*)$", p)      # 1a / 2b3 这种黏在一起的
        if m:
            out.append((0, int(m.group(1))))
            out.append((1, m.group(2).lower()))
        else:
            out.append((1, p.lower()))
    # 一个数字段都没有（"abc"、"beta" 这种）就当没法比，别硬给个大小结论
    return out if any(p[0] == 0 for p in out) else None


def compare_versions(a, b):
    """Compare release numbers first, then numeric/alphabetic prerelease segments."""
    def parse(value):
        value = str(value or "").strip().lstrip("vV").split("+", 1)[0]
        match = re.fullmatch(r"(\d+(?:\.\d+)*)(?:[-_.]?([a-zA-Z][a-zA-Z0-9._-]*|\d+(?:\.\d+)*))?", value)
        if not match:
            return None
        numbers = [int(p) for p in match[1].split(".")]
        while numbers and numbers[-1] == 0:
            numbers.pop()
        suffix = match[2]
        # Numeric suffix segments compare numerically as well (MC/mod pairs).
        pre = None if suffix is None else tuple(
            (0, int(p)) if p.isdigit() else (1, p.casefold())
            for p in re.findall(r"[a-zA-Z]+|\d+", suffix))
        return numbers, pre
    pa, pb = parse(a), parse(b)
    if pa is None or pb is None:
        return None
    for x, y in itertools.zip_longest(pa[0], pb[0], fillvalue=0):
        if x != y:
            return 1 if x > y else -1
    if pa[1] is None or pb[1] is None:
        return 0 if pa[1] == pb[1] else (1 if pa[1] is None else -1)
    return (pa[1] > pb[1]) - (pa[1] < pb[1])


def split_cn_name(filename):
    """把 "[中文名] 英文名-版本.jar" 拆成 (中文名, 英文名)。

    中文名不是从 jar 里读的——整合包习惯把中文名写在方括号里，直接拿它当
    "中文名"用，比联网翻译省事也准。
    注意：方括号里必须**含汉字**才算中文名，否则像 "[1.20.1] SecurityCraft"
    这种版本方括号会被误当成名字。
    """
    stem = Path(filename).stem
    if stem.startswith("[") and "]" in stem:
        inside = stem[1:stem.index("]")].strip()
        rest = stem[stem.index("]") + 1:].strip()
        if inside and any("\u4e00" <= ch <= "\u9fff" for ch in inside):
            return inside, (rest or stem)
    return "", stem


# 分类标签的"推测"规则：jar 里没有分类信息（那是 PCL2 自己的在线资料库），
# 这里只能按描述/名字里的关键词猜，界面上要标明是推测。
_TAG_RULES = (
    ("优化", ("optimiz", "performance", "fps", "lag", "faster", "smooth", "优化", "性能")),
    ("画面", ("shader", "graphic", "visual", "render", "光影", "画质", "texture")),
    ("信息显示", ("hud", "tooltip", "overlay", "minimap", "jei", "rei ", "显示", "信息")),
    ("科技", ("machine", "energy", "factory", "tech", "engineering", "kinetic",
              "contraption", "机械", "能源", "科技")),
    ("魔法", ("magic", "spell", "arcane", "ritual", "魔法")),
    ("冒险", ("dungeon", "adventure", "structure", "dimension", "biome", "冒险", "地牢", "维度")),
    ("装备", ("weapon", "armor", "sword", "combat", "装备", "武器", "战斗")),
    ("存储", ("storage", "backpack", "container", "drawer", "存储", "背包", "容器")),
    ("建筑", ("building", "decoration", "furniture", "建筑", "装饰")),
    ("生物", ("mob ", "creature", "animal", "boss", "entity", "生物", "怪物")),
    ("农业", ("farm", "crop", "cooking", "agriculture", "农业", "作物", "食物")),
    ("任务", ("quest", "mission", "任务")),
    ("音效", ("sound", "music", "audio", "音效", "音乐")),
    ("前置库", ("library", "api", "framework", "前置", "库")),
    ("多人", ("multiplayer", "network", "联机", "服务器")),
)


def guess_tags(desc="", name="", modid=""):
    """按关键词推测分类标签（离线、零维护，界面上要写明"推测"）。"""
    text = f"{desc} {name} {modid}".lower()
    tags = [tag for tag, keys in _TAG_RULES if any(k in text for k in keys)]
    return tags[:3]


def get_mod_icon(jar_path, cache_dir=None, *, _archive=None):
    """取模组图标（返回缓存 PNG 的路径；没有图标返回 None）。

    图标来源：Fabric 的 `icon` 字段 / Forge 的 `logoFile` → 包根 icon.png →
    根目录唯一的小图。结果按 路径+mtime+size 缓存：有图标存 PNG、没有就写个
    .none 标记，所以只有第一次会解压，之后都读缓存。
    """
    jar_path = Path(jar_path)
    # cache_dir 允许传字符串（测试/临时目录都这么用），这里统一转 Path，
    # 不然 "str" / "文件名" 会在下面直接 TypeError。
    cache = Path(cache_dir) if cache_dir else Path(ICON_CACHE_DIR)
    try:
        st = jar_path.stat()
        # Python 的 hash 在不同进程间随机，扫描子进程重启后也要能命中缓存。
        identity = f"{jar_path.resolve()}\0{st.st_mtime_ns}\0{st.st_size}"
        key = hashlib.sha256(identity.encode("utf-8", "surrogatepass")).hexdigest()
    except Exception:
        return None
    png = cache / f"{key}.png"
    none_mark = cache / f"{key}.none"
    if png.exists():
        return png
    if none_mark.exists():
        return None
    entry = None
    try:
        with (nullcontext(_archive) if _archive is not None else zipfile.ZipFile(jar_path)) as zf:
            names = zf.namelist()
            lower = {n.lower(): n for n in names}
            if "fabric.mod.json" in names:
                try:
                    data = json.loads(zf.read("fabric.mod.json").decode("utf-8", "ignore"))
                    icon = data.get("icon")
                    if isinstance(icon, dict):
                        for size in sorted(icon, key=lambda x: -int(x) if str(x).isdigit() else 0):
                            if str(icon[size]).lower() in lower:
                                entry = lower[str(icon[size]).lower()]
                                break
                    elif isinstance(icon, str) and icon.lower() in lower:
                        entry = lower[icon.lower()]
                except Exception:
                    pass
            if entry is None and "meta-inf/mods.toml" in lower:
                try:
                    text = zf.read(lower["meta-inf/mods.toml"]).decode("utf-8", "ignore")
                    m = re.search(r'logoFile\s*=\s*"([^"]+)"', text)
                    if m and m.group(1).lower() in lower:
                        entry = lower[m.group(1).lower()]
                except Exception:
                    pass
            if entry is None and "icon.png" in lower:
                entry = lower["icon.png"]
            if entry is None:
                roots = [n for n in names
                         if "/" not in n and n.lower().endswith((".png", ".jpg", ".jpeg"))]
                if len(roots) == 1:
                    entry = roots[0]
            raw = zf.read(entry) if entry else None
    except Exception:
        raw = None
    try:
        cache.mkdir(parents=True, exist_ok=True)
        if not raw:
            none_mark.write_bytes(b"")
            return None
        from PIL import Image
        im = Image.open(io.BytesIO(raw)).convert("RGBA")
        im.thumbnail((96, 96), Image.LANCZOS)
        # 重检或重复条目可能同时读写同一缓存，读者只能看见完整 PNG。
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(dir=cache, suffix=".tmp", delete=False) as f:
                tmp = Path(f.name)
                im.save(f, "PNG")
            tmp.replace(png)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
        return png
    except Exception:
        if png.exists():
            return png
        try:
            none_mark.write_bytes(b"")
        except Exception:
            pass
        return None


def _jar_version(zf):
    """Read only main attributes. Per-entry versions belong to other resources."""
    try:
        with zf.open("META-INF/MANIFEST.MF") as stream:
            raw = stream.read(128 * 1024)
    except (KeyError, OSError, RuntimeError, zipfile.BadZipFile):
        return None
    # Continuations may even split a UTF-8 code point.
    main = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n").split(b"\n\n", 1)[0]
    for line in main.replace(b"\n ", b"").split(b"\n"):
        key, _, value = line.partition(b":")
        if key.lower() == b"implementation-version":
            try:
                version = value.decode("utf-8").strip()
            except UnicodeError:
                return None
            if version and len(version) <= 256 and not any(c in version for c in "\x00$}{"):
                return version
    return None


def _read_forge_metadata(zf):
    """Read a declared mod table, never a dependency or a commented example."""
    for entry, loader in (("META-INF/mods.toml", "Forge"),
                          ("META-INF/neoforge.mods.toml", "NeoForge")):
        try:
            content = zf.read(entry).decode("utf-8-sig")
            data = tomllib.loads(content)
        except (KeyError, ValueError, UnicodeError):
            continue  # Unknown is safer than retiring an unrelated installed mod.
        mods = data.get("mods")
        if not isinstance(mods, list):
            continue
        for mod in mods:
            if (isinstance(mod, dict) and isinstance(mod.get("modId"), str)
                    and mod["modId"].strip()):
                if str(mod.get("version", "")).strip() == "${file.jarVersion}":
                    resolved = _jar_version(zf)
                    if resolved:
                        mod["version"] = resolved
                return mod, data, loader
    return {}, {}, ""


def get_mod_metadata(jar_path, *, _archive=None):
    """
    从 jar 中读取 modid、version、mod_type
    返回: (modid, version, mod_type)
    """
    jar_path = Path(jar_path)

    def is_placeholder(v):
        if not v:
            return True
        return any(x in v for x in ('${', '$', '{', '}'))

    try:
        with (nullcontext(_archive) if _archive is not None else zipfile.ZipFile(jar_path)) as zf:
            has_fabric = 'fabric.mod.json' in zf.NameToInfo
            if has_fabric:
                try:
                    with zf.open('fabric.mod.json') as f:
                        content = f.read().decode('utf-8', errors='ignore')
                        try:
                            data = json.loads(content)
                            modid = data.get('id')
                            version = data.get('version')
                            if modid and not is_placeholder(version):
                                return modid, version or "?", "Fabric"
                            elif modid:
                                filename = jar_path.name
                                ver_match = re.search(r'[-_]v?(\d+\.\d+(\.\d+)?)',
                                                      filename)
                                if ver_match:
                                    return modid, ver_match.group(1), "Fabric(文件名推断)"
                                return modid, "?", "Fabric(占位符)"
                        except json.JSONDecodeError:
                            modid_match = re.search(r'"id"\s*:\s*"([^"]+)"', content)
                            version_match = re.search(r'"version"\s*:\s*"([^"]+)"',
                                                      content)
                            if modid_match:
                                modid = modid_match.group(1)
                                version = version_match.group(1) if version_match else None
                                if is_placeholder(version):
                                    filename = jar_path.name
                                    ver_match = re.search(r'[-_]v?(\d+\.\d+(\.\d+)?)',
                                                          filename)
                                    if ver_match:
                                        return modid, ver_match.group(1), "Fabric(正则解析)"
                                    return modid, "?", "Fabric(正则解析)"
                                return modid, version or "?", "Fabric(正则解析)"
                except Exception:
                    pass

                filename = jar_path.name
                ver_match = re.search(r'[-_]v?(\d+\.\d+(\.\d+)?)', filename)
                if ver_match:
                    return "未知", ver_match.group(1), "Fabric(仅文件名)"
                return "未知", "?", "Fabric(未知)"

            mod, _, loader = _read_forge_metadata(zf)
            if mod:
                modid = mod["modId"].strip()
                version = str(mod.get("version") or "")
                if is_placeholder(version):
                    ver_match = re.search(r'[-_]v?(\d+\.\d+(\.\d+)?)', jar_path.name)
                    if ver_match:
                        return modid, ver_match.group(1), loader + "(文件名推断)"
                    return modid, "?", loader + "(占位符)"
                return modid, version, loader

            filename = jar_path.name
            version_match = re.search(r'[-_]v?(\d+\.\d+(\.\d+)?)', filename)
            if version_match:
                return "未知", version_match.group(1), "文件名推断"
            return None, None, None
    except Exception:
        return None, None, None


def _clean_meta(value, default="未知"):
    """清理占位符/空值（如 ${file.jarVersion}），返回默认值。"""
    if value is None:
        return default
    s = str(value).strip()
    if not s or s == default:
        return default
    # Maven/Gradle 占位符：${file.jarVersion} 或 $xxx
    if s.startswith("$"):
        return default
    return s


def get_full_mod_metadata(jar_path, *, _archive=None):
    """
    从 jar 中读取完整的模组元数据（用于详情展示）
    返回字典: {modid, version, mod_type, name, description, authors, dependencies}
    """
    info = {
        "modid": "未知",
        "version": "未知",
        "mod_type": "未知",
        "name": "未知",
        "description": "无",
        "authors": "无",
        "dependencies": "无"
    }
    try:
        with (nullcontext(_archive) if _archive is not None else zipfile.ZipFile(jar_path)) as zf:
            if 'fabric.mod.json' in zf.NameToInfo:
                with zf.open('fabric.mod.json') as f:
                    content = f.read().decode('utf-8', errors='ignore')
                    try:
                        data = json.loads(content)
                        info["mod_type"] = "Fabric"
                        info["modid"] = _clean_meta(data.get("id", "未知"))
                        info["version"] = _clean_meta(data.get("version", "未知"))
                        info["name"] = _clean_meta(data.get("name", "未知"))
                        info["description"] = data.get("description", "无")
                        info["authors"] = ", ".join(data.get("authors",
                                                             [])) if data.get("authors") else "无"
                        info["dependencies"] = ", ".join(data.get("depends",
                                                                  {}).keys()) if data.get("depends") else "无"
                        # 只有 Fabric 有可靠的 client/server 声明；Forge 那边判不准，留空
                        env = str(data.get("environment", "") or "").lower()
                        info["env"] = {"client": "客户端", "server": "服务端"}.get(env, "")
                    except:
                        pass
            if "META-INF/mods.toml" in zf.NameToInfo or "META-INF/neoforge.mods.toml" in zf.NameToInfo:
                mod, data, loader = _read_forge_metadata(zf)
                if mod and info["mod_type"] == "Fabric":
                    # 同一包里可能残留另一加载器的旧版本。仅同 ID 且主清单能佐证时
                    # 改用另一份声明展示。不同 ID 不能合并，迁移判据不走此函数。
                    version = _clean_meta(mod.get("version"))
                    if (info["modid"] != _clean_meta(mod.get("modId"))
                            or version in ("未知", info["version"])):
                        return info
                    info["declared_versions"] = (("Fabric", info["version"]), (loader, version))
                    if _jar_version(zf) != version:
                        return info
                    info.pop("env", None)
                    info["dependencies"] = "无"
                if mod:
                    info["modid"] = _clean_meta(mod.get("modId"))
                    info["version"] = _clean_meta(mod.get("version"))
                    info["name"] = _clean_meta(mod.get("displayName"))
                    info["description"] = mod.get("description") or "无"
                    info["authors"] = mod.get("authors") or mod.get("author") or "无"
                    dependencies = data.get("dependencies", {})
                    if isinstance(dependencies, dict):
                        entries = dependencies.get(mod["modId"], [])
                        if isinstance(entries, list):
                            info["dependencies"] = ", ".join(
                                str(d["modId"]) for d in entries
                                if isinstance(d, dict) and d.get("modId")) or "无"
                    info["mod_type"] = loader
    except Exception as e:
        info["description"] = f"读取错误: {e}"
    return info


# zipfile 用 Python 遍历整个 JAR 中央目录。多个解析线程轮流占 GIL，会让
# GUI 和后台视频解码线程同时饿死。只把成批的冷解析移出进程，缓存和进度留在父进程。
_PROCESS_MIN_JARS = 16
_PARSE_BATCH = 8


def _parse_batch(paths):
    return [get_mod_metadata(path) for path in paths]


def iter_mod_metadata(paths):
    """按输入顺序返回元数据。一次只发一小批，取消后无需等整个整合包读完。"""
    yield from _iter_parsed(paths, _parse_batch)


def _details_batch(paths, *, cache_dir):
    """放大查看同时需要详情和图标，共用一次 JAR 中央目录解析。"""
    results = []
    for path in paths:
        try:
            with zipfile.ZipFile(path) as archive:
                info = get_full_mod_metadata(path, _archive=archive)
                icon = get_mod_icon(path, cache_dir, _archive=archive)
        except Exception:
            # 单个损坏的文件沿用详情页的错误描述，不影响同批其它模组。
            info, icon = get_full_mod_metadata(path), None
        results.append((info, icon))
    return results


def iter_mod_details(paths):
    """按输入顺序返回 (完整元数据, 本地图标路径)，不在子进程内联网。"""
    yield from _iter_parsed(paths, partial(_details_batch, cache_dir=ICON_CACHE_DIR))


def _iter_parsed(paths, parse_batch):
    paths = list(paths)
    done = 0
    if len(paths) >= _PROCESS_MIN_JARS and threading.current_thread() is not threading.main_thread():
        import multiprocessing as mp
        from concurrent.futures import ProcessPoolExecutor

        # 与区块扫描一样用 spawn，绝不从 GUI 进程 fork Qt 的线程和锁。
        if not mp.current_process().daemon:
            try:
                with ProcessPoolExecutor(max_workers=1, mp_context=mp.get_context("spawn")) as pool:
                    while done < len(paths):
                        batch = paths[done:done + _PARSE_BATCH]
                        results = pool.submit(parse_batch, batch).result()
                        done += len(batch)
                        yield from results
            except (OSError, RuntimeError):
                # 进程不可用或中途退出：只补未交付的部分，不重复发进度。
                pass
    for path in paths[done:]:
        yield from parse_batch([path])


# v2 may have cached the Minecraft version instead of the manifest version.
_METADATA_CACHE_VERSION = 3


def scan_mod_differences(src_path, tgt_path, progress_queue=None, total=0):
    """
    扫描两个 mods 目录的差异，返回差异列表
    每个元素: (display_name, status, real_name, size_kb, note, modid, version, mod_type, file_path)
    status: "新增" / "更新" / "降级" / "目标独有"
    """
    from utils.i18n import trp

    src_path = Path(src_path)
    tgt_path = Path(tgt_path)

    if src_path == tgt_path:
        return []
    if not src_path.exists() or not tgt_path.exists():
        return None

    src_mods = src_path / "mods"
    tgt_mods = tgt_path / "mods"

    if not src_mods.exists() or not tgt_mods.exists():
        return None

    def load_cache(cache_path):
        try:
            with open(cache_path, 'r', encoding='utf-8') as f:
                cache = json.load(f)
            return cache if isinstance(cache, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_cache(cache_path, cache):
        temp_path = None
        try:
            # Replace only after a complete write; concurrent scans use distinct temps.
            with tempfile.NamedTemporaryFile(
                    mode='w', encoding='utf-8', dir=cache_path.parent,
                    prefix=f".{cache_path.name}.", suffix='.tmp', delete=False) as f:
                temp_path = Path(f.name)
                json.dump(cache, f, indent=2)
            temp_path.replace(cache_path)
            temp_path = None
        except (OSError, TypeError, ValueError):
            pass
        finally:
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    src_cache_file = src_path / "mods_meta_cache.json"
    tgt_cache_file = tgt_path / "mods_meta_cache.json"
    src_cached_metadata = load_cache(src_cache_file)
    tgt_cached_metadata = load_cache(tgt_cache_file)
    # Rebuild from the current inventory so deleted/renamed files do not linger.
    src_cache = {}
    tgt_cache = {}

    src_paths = list(src_mods.glob("*.jar"))
    tgt_paths = list(tgt_mods.glob("*.jar"))
    # 先按目录顺序占位：缓存命中项先返回，不能因此改变差异列表和同 ID 匹配顺序。
    src_files = dict.fromkeys(path.name for path in src_paths)
    tgt_files = dict.fromkeys(path.name for path in tgt_paths)
    current = 0

    def collect(path, stat, is_source, fingerprint, metadata):
        nonlocal current
        current += 1
        files = src_files if is_source else tgt_files
        cache = src_cache if is_source else tgt_cache
        modid, version, mod_type = metadata
        files[path.name] = {
            "name": path.name, "path": path, "size": stat.st_size, "mtime": stat.st_mtime,
            "norm": normalize_mod_name(path.name), "modid": modid, "version": version,
            "mod_type": mod_type,
        }
        if fingerprint is not None:
            cache[path.name] = {
                "parser_version": _METADATA_CACHE_VERSION, "fingerprint": fingerprint,
                "modid": modid, "version": version, "mod_type": mod_type,
            }
        if progress_queue:
            progress_queue.put((current, path.name))

    pending = []
    keys = ("modid", "version", "mod_type")
    for is_source, paths, cache in ((True, src_paths, src_cached_metadata),
                                    (False, tgt_paths, tgt_cached_metadata)):
        for path in paths:
            stat = path.stat()
            fingerprint = f"{stat.st_mtime_ns}_{stat.st_size}"
            hit = cache.get(path.name)
            if (isinstance(hit, dict) and hit.get("parser_version") == _METADATA_CACHE_VERSION
                    and hit.get("fingerprint") == fingerprint
                    and all(k in hit and (hit[k] is None or isinstance(hit[k], str)) for k in keys)):
                collect(path, stat, is_source, fingerprint, (hit[k] for k in keys))
            else:
                pending.append((path, fingerprint, is_source))

    # 两边的未命中项共用一次子进程；文件在解析期间变过则不能写进缓存。
    parsed = iter_mod_metadata(path for path, _, _ in pending)
    for (path, before, is_source), metadata in zip(pending, parsed, strict=True):
        stat = path.stat()
        fingerprint = f"{stat.st_mtime_ns}_{stat.st_size}"
        collect(path, stat, is_source, before if before == fingerprint else None, metadata)
    save_cache(src_cache_file, src_cache)
    save_cache(tgt_cache_file, tgt_cache)

    def identity(info):
        raw = info["modid"]
        mid = raw.strip().lower() if isinstance(raw, str) else ""
        if mid in ("未知", "unknown", "?", "无") or mid.startswith("$"):
            mid = ""
        # “Forge(文件名推断)”等括号内描述版本来源，不是另一个加载器。
        loader = (info["mod_type"] or "").partition("(")[0]
        return mid, loader if loader in ("Fabric", "Forge", "NeoForge") else ""

    # 先预留所有同名覆盖，再按身份、去前缀文件名依次配对。每个目标只用一次。
    matches = {name: name for name in src_files if name in tgt_files}
    processed_tgt_names = set(matches)
    source_ids = set()
    source_keys = set()
    target_loaders = {}
    for info in tgt_files.values():
        mid, loader = identity(info)
        if mid and loader:
            target_loaders.setdefault(mid, set()).add(loader)
    by_id = {}
    by_norm = {}
    for name, info in tgt_files.items():
        if name in processed_tgt_names:
            continue
        key = identity(info)
        if key[0]:
            by_id.setdefault(key, []).append(name)
        by_norm.setdefault(info["norm"], []).append(name)

    for name, info in src_files.items():
        key = identity(info)
        if key[0]:
            source_ids.add(key[0])
            source_keys.add(key)
        candidates = by_id.get(key)
        if name not in matches and candidates:
            matches[name] = candidates.pop()
            processed_tgt_names.add(matches[name])

    for name, info in src_files.items():
        if name in matches:
            continue
        mid, loader = identity(info)
        for candidate in by_norm.get(info["norm"], ()):
            if candidate in processed_tgt_names:
                continue
            other_id, other_loader = identity(tgt_files[candidate])
            if mid and other_id and mid != other_id:
                continue
            if loader and other_loader and loader != other_loader:
                continue
            matches[name] = candidate
            processed_tgt_names.add(candidate)
            break

    results = []
    for src_name, src_info in src_files.items():
        tgt_name = matches.get(src_name)
        if tgt_name is not None:
            tgt_info = tgt_files[tgt_name]
            update_reason = []
            mid, loader = identity(src_info)
            other_id, other_loader = identity(tgt_info)
            if mid and other_id and mid != other_id:
                update_reason.append("modId不同")
            if loader and other_loader and loader != other_loader:
                update_reason.append(trp("加载器不同：{0} → {1}", other_loader, loader))
            identity_changed = bool(update_reason)
            if (src_info["version"] and src_info["version"] != "?" and
                    tgt_info["version"] and tgt_info["version"] != "?" and
                    src_info["version"] != tgt_info["version"]):
                update_reason.append(trp("版本 {0} → {1}", tgt_info['version'],
                                             src_info['version']))
            if src_info["size"] != tgt_info["size"]:
                update_reason.append("大小变化")
            if src_info["mtime"] > tgt_info["mtime"]:
                update_reason.append("源更新")

            if update_reason:
                # 光"版本不同"还不够：**目标版本比源高**时复制过去是降级，
                # 不能叫"更新"（用户反馈）。比不出来（版本号缺失/格式古怪）就按原样算更新。
                状态 = "更新"
                备注 = ", ".join(update_reason)
                # 同名覆盖可能换了模组或加载器，此时不能用版本高低盖掉冲突提示。
                比 = None
                if not identity_changed:
                    比 = compare_versions(src_info.get("version"), tgt_info.get("version"))
                if 比 is not None and 比 < 0:
                    状态 = "降级"
                    备注 = trp("目标版本更高：{0} → {1}（复制过去会降级，建议保留目标的）",
                              tgt_info["version"], src_info["version"])
                results.append((
                    src_name,
                    状态,
                    src_name,
                    round(src_info["size"] / 1024, 1),
                    备注,
                    src_info["modid"] or "?",
                    src_info["version"] or "?",
                    src_info["mod_type"] or "未知",
                    str(src_info["path"])
                ))
        else:
            mid, loader = identity(src_info)
            conflict = loader and target_loaders.get(mid, set()) - {loader}
            results.append((
                src_name,
                "新增",
                src_name,
                round(src_info["size"] / 1024, 1),
                trp("目标有同 ID 的其他加载器模组，迁移时将跳过此文件。") if conflict else "仅存在于源目录",
                src_info["modid"] or "?",
                src_info["version"] or "?",
                src_info["mod_type"] or "未知",
                str(src_info["path"])
            ))

    for tgt_name, tgt_info in tgt_files.items():
        if tgt_name not in processed_tgt_names:
            results.append((
                tgt_name,
                "目标独有",
                tgt_name,
                round(tgt_info["size"] / 1024, 1),
                (trp("源目录有相同 Mod ID，迁移该模组时此文件可能被移走。")
                 if identity(tgt_info) in source_keys else
                 trp("同 ID 但加载器不同，不会移走此文件。")
                 if identity(tgt_info)[0] in source_ids else "仅存在于目标（建议保留）"),
                tgt_info["modid"] or "?",
                tgt_info["version"] or "?",
                tgt_info["mod_type"] or "未知",
                str(tgt_info["path"])
            ))

    if progress_queue:
        progress_queue.put(None)
    return results


# --------------------------------------------------------------------------- #
# 实例环境探测（MC 版本 + 加载器）
# --------------------------------------------------------------------------- #
# 用途：联网搜索按"你这个实例能用的版本/加载器"过滤候选池。
# 关键是**宁可不猜也不要猜错** —— 猜错会把本该搜得到的模组过滤掉，
# 那比多显示几条不兼容的结果糟糕得多。所以每一层拿不准就返回空串、放弃过滤。
_MOD_LOADERS = ("neoforge", "fabric", "quilt", "forge")     # 判定顺序：先长后短
# MC 版本号的形状。**必须收紧**：整合包自己的版本号也长成 5.11.9 / 2.0.0 这样，
# 松一点点（"数字.数字"就算）就会把整合包版本当成 MC 版本，再拿去过滤 → 一条都搜不到。
#   1.20.1 / 1.21   经典 1.x
#   26.3            年份式新版本号（两位数年份起）
#   24w14a          快照
_MC_VERSION_RE = re.compile(
    r"^(?:1\.\d{1,2}(?:\.\d{1,2})?|[2-9]\d\.\d+(?:\.\d+)?|\d{2}w\d{2}[a-z]?)$")
# 模组**文件名**里只认经典 1.x 和快照：文件名里 23.9.7 这种更像是模组自己的版本号
# （Xaero's Minimap 就是这命名），年份式的留给 version.json / 目录名那两层去认。
_MC_FILENAME_RE = re.compile(r"^(?:1\.\d{1,2}(?:\.\d{1,2})?|\d{2}w\d{2}[a-z]?)$")

_ENV_CACHE = {}
_ENV_CACHE_LOCK = threading.Lock()
_JAR_SAMPLE = 8          # 抽查几个 jar 判加载器就够，别为几百个模组挨个开压缩包
_NAME_SAMPLE = 40        # 文件名只看名字、不用解压，多抽几个让"投票"更准


def _env_stamp(root):
    """Stat inputs cheaply; avoid re-opening sampled JARs on every query."""
    try:
        paths = [root, root / "mods", root / "versions", root / (root.name + ".json")]
        paths.extend(sorted((root / "versions").glob("*/version.json")))
        paths.extend(sorted((root / "mods").glob("*.jar")))
        stamp = []
        for path in paths:
            try:
                st = path.stat()
                stamp.append((str(path), st.st_mtime_ns, st.st_size))
            except FileNotFoundError:
                stamp.append((str(path), None, None))
        return tuple(stamp)
    except OSError:
        return None


def _loader_of(text):
    """从一段文字里认加载器（文件名 / 库名 / 目录名都适用）。

    必须先查 neoforge 再查 forge："neoforge" 里含 "forge"，
    顺序反了会把 NeoForge 认成 Forge。
    """
    s = str(text or "").lower()
    for name in _MOD_LOADERS:
        if name in s:
            return name
    return ""


def _mc_of(text):
    """从一段文字里挑出像 MC 版本号的那一段（1.20.1 / 1.21 / 26.3 / 24w14a）。"""
    for piece in re.split(r"[^0-9A-Za-z.]+", str(text or "")):
        if _MC_VERSION_RE.match(piece):
            return piece
    return ""


def _mc_exact(value):
    """只认"整个字段就是这个版本"。`>=1.20.1`、`~1.20.1`、`*` 这类范围一律不认。"""
    s = str(value or "").strip()
    return s if _MC_VERSION_RE.match(s) else ""


def _env_from_version_json(root):
    """第 1 层：versions/*/version.json（最权威，里面直接写着版本和库）。"""
    from utils.i18n import trp

    候选 = []
    vdir = root / "versions"
    if vdir.is_dir():
        try:
            for d in sorted(vdir.iterdir()):
                j = d / "version.json"
                if d.is_dir() and j.is_file():
                    候选.append((d.name, j))
        except Exception:
            pass
    # 有的整合包根目录本身就是个版本目录（<根目录名>.json 跟它同名）
    自己 = root / (root.name + ".json")
    if 自己.is_file():
        候选.append((root.name, 自己))

    for 名, j in 候选:
        try:
            data = json.loads(j.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        mc = _mc_of(data.get("inheritsFrom")) or _mc_of(data.get("id")) or _mc_of(名)
        loader = ""
        for lib in (data.get("libraries") or []):
            lib_name = lib.get("name") if isinstance(lib, dict) else lib
            loader = _loader_of(lib_name)
            if loader:
                break
        if not loader:
            loader = _loader_of(名)
        if mc or loader:
            return mc, loader, trp("version.json（{0}）", 名)
    return "", "", ""


def _env_from_jars(root):
    """第 3 层：抽查 mods 里的 jar，看它带的是哪家的元数据。

    只能判加载器；MC 版本顺带看 fabric.mod.json 的 depends.minecraft，
    但那通常是 ">=1.20.1" 这种范围，认不出就不认。
    """
    from utils.i18n import trp

    mods = root / "mods"
    if not mods.is_dir():
        return "", "", ""
    try:
        # 不排序：模组多的实例排几千个路径纯属浪费，抽查哪几个都行
        jars = list(itertools.islice(mods.glob("*.jar"), _JAR_SAMPLE))
    except Exception:
        return "", "", ""
    if not jars:
        return "", "", ""

    票 = {}
    mc = ""
    for jar in jars:
        try:
            with zipfile.ZipFile(jar, "r") as zf:      # 只开一次：先看名单，再读需要的那份
                名单 = set(zf.namelist())
                if "fabric.mod.json" in 名单:
                    票["fabric"] = 票.get("fabric", 0) + 1
                    if not mc:
                        try:
                            meta = json.loads(zf.read("fabric.mod.json")
                                              .decode("utf-8", errors="ignore"))
                            # 只认写死的版本；">=1.20.1" 这种范围不能当成实例的版本
                            mc = _mc_exact((meta.get("depends") or {}).get("minecraft"))
                        except Exception:
                            pass
                    continue
                if "META-INF/neoforge.mods.toml" in 名单:
                    票["neoforge"] = 票.get("neoforge", 0) + 1
                elif "META-INF/mods.toml" in 名单:
                    # Forge 和 NeoForge 都有 mods.toml，只能看里面提没提 neoforge
                    try:
                        文本 = zf.read("META-INF/mods.toml").decode("utf-8", errors="ignore")
                        键 = "neoforge" if "neoforge" in 文本.lower() else "forge"
                    except Exception:
                        键 = "forge"
                    票[键] = 票.get(键, 0) + 1
        except Exception:
            continue
    if not 票:
        return "", "", ""
    loader = max(票.items(), key=lambda kv: kv[1])[0]
    return mc, loader, trp("mods 里的模组元数据（抽查 {0} 个）", len(jars))


def _env_from_filenames(root):
    """第 3 层：从模组**文件名**里认 MC 版本（不用解压，最便宜的一层）。

    很多整合包的 jar 名里就写着 MC 版本：`sodium-fabric-0.5.8+mc1.20.1.jar`、
    `AppleSkin-mc1.20.1-forge-2.5.1.jar`、`Xaeros_Minimap_23.9.7_Fabric_1.20.jar`。
    取"出现次数最多的那个"：模组自己的版本号各不相同，MC 版本会反复出现，投票能把它顶上来。
    只有一个候选、它又只出现一次、旁边还有别的候选 —— 那就不猜。
    """
    from utils.i18n import trp

    mods = root / "mods"
    if not mods.is_dir():
        return "", ""
    try:
        names = [p.name for p in itertools.islice(mods.glob("*.jar"), _NAME_SAMPLE)]
    except Exception:
        return "", ""
    票 = {}
    for 名 in names:
        干净 = 名[:-4] if 名.lower().endswith(".jar") else 名
        干净 = re.sub(r"[^0-9A-Za-z.]+", " ", 干净)      # 分隔符统一成空格
        干净 = re.sub(r"\bmc(?=\d)", " ", 干净, flags=re.I)   # "mc1.20.1" → "1.20.1"
        for tok in 干净.split():
            if _MC_FILENAME_RE.match(tok):
                票[tok] = 票.get(tok, 0) + 1
    if not 票:
        return "", ""
    最多 = max(票.values())
    if 最多 < 2 and len(票) > 1:
        return "", ""
    for tok, 次 in 票.items():
        if 次 == 最多:
            return tok, trp("模组文件名（{0} 个文件里出现 {1} 次）", len(names), 次)
    return "", ""


def detect_instance_env(root):
    """尽力识别一个整合包实例的 MC 版本与加载器。

    返回 {"mc": "1.20.1", "loader": "fabric", "src": "…说明从哪认出来的"}；
    认不出来的字段是空串（调用方就不要拿它过滤）。

    依次尝试（可靠度从高到低）：
      1. versions/*/version.json —— 里面直接写着 inheritsFrom 和 libraries
      2. 实例目录名 —— "1.20.1-fabric" 这种，几乎都带版本号
      3. mods 里的**文件名** —— `sodium-fabric-0.5.8+mc1.20.1.jar` 这种（投票）
      4. mods 里抽查几个 jar 的元数据 —— 只能判加载器（顺带碰运气认版本）

    **整合包自己的版本号（5.11.9 这种）不能被当成 MC 版本** —— 目录名里很常见，
    认错了拿去过滤就是"一条都搜不到"。所以版本号的形状卡得很死（见 _MC_VERSION_RE）。
    """
    from utils.i18n import trp

    if not root:
        return {"mc": "", "loader": "", "src": ""}
    try:
        键 = str(Path(root).resolve())
    except Exception:
        键 = str(root)

    p = Path(root)
    stamp = _env_stamp(p)
    with _ENV_CACHE_LOCK:
        hit = _ENV_CACHE.get(键)
        if stamp is not None and hit and hit[0] == stamp:
            return dict(hit[1])
    mc, loader = "", ""
    mc_src, loader_src = "", ""      # 版本和加载器可能来自不同的层，分别记来源
    if p.is_dir():
        版_mc, 版_loader, 版_src = _env_from_version_json(p)
        if 版_mc:
            mc, mc_src = 版_mc, 版_src
        if 版_loader:
            loader, loader_src = 版_loader, 版_src
        名_mc, 名_loader = _mc_of(p.name), _loader_of(p.name)
        if not mc and 名_mc:
            mc, mc_src = 名_mc, "实例目录名"
        if not loader and 名_loader:
            loader, loader_src = 名_loader, "实例目录名"
        if not mc:
            文件_mc, 文件_src = _env_from_filenames(p)
            if 文件_mc:
                mc, mc_src = 文件_mc, 文件_src
        if not loader:
            罐_mc, 罐_loader, 罐_src = _env_from_jars(p)
            if not mc and 罐_mc:
                mc, mc_src = 罐_mc, 罐_src
            if not loader and 罐_loader:
                loader, loader_src = 罐_loader, 罐_src

    来源 = []
    if mc:
        来源.append(trp("版本来自{0}", trp(mc_src) if mc_src else trp("未知来源")))
    if loader:
        来源.append(trp("加载器来自{0}", trp(loader_src) if loader_src else trp("未知来源")))
    结果 = {"mc": mc, "loader": loader, "src": "；".join(来源)}
    if stamp is not None and stamp == _env_stamp(p) and (mc or loader):
        with _ENV_CACHE_LOCK:
            if len(_ENV_CACHE) >= 128:
                _ENV_CACHE.clear()
            _ENV_CACHE[键] = (stamp, dict(结果))
    return 结果
