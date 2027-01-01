"""给发行版采集模组的基准色。只读取指定的模组和原版 JAR，不加载实例资源包。"""

import re
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))
from core.mca.model_colors import ModelColors  # noqa: E402
from core.mca.pack_index import IndexedAssets, prepare_index  # noqa: E402
from core.mca.pack_sources import archive_stamp, iter_assets  # noqa: E402


_STATE = re.compile(r"assets/([^/]+)/blockstates/(.+)\.json")
_MISSING = re.compile(r"(?:^|[/_])(?:missing(?:no|_?texture)?|placeholder)(?:[._/]|$)")
_PREFERRED = {
    "axis": ("y",), "half": ("top", "upper"), "type": ("top", "single", "default"),
    "open": ("false", "closed"), "waterlogged": ("false",), "facing": ("north",),
    "shape": ("straight",), "up": ("true",),
}


def _score(props):
    return sum(v in _PREFERRED.get(k, ("false", "0", "off")) for k, v in props.items())


def _condition(when, depth=0):
    """从 multipart 的一个条件中取一组可用属性，不展开所有组合。"""
    props = {}
    if isinstance(when, dict) and depth < 12:
        for key, value in when.items():
            if key in ("AND", "OR") and isinstance(value, list):
                parts = (_condition(item, depth + 1) for item in value)
                if key == "OR":
                    props.update(max(parts, key=_score, default={}))
                else:
                    for part in parts:
                        props.update(part)
            elif isinstance(value, (str, int)) and not str(value).startswith("!"):
                props[key] = max(str(value).split("|"), key=lambda v: _score({key: v}))
    return props


def _representatives(state):
    variants = state.get("variants")
    if isinstance(variants, dict):
        for key in variants:
            if not key:
                yield {}
            elif all("=" in pair for pair in key.split(",")):
                yield dict(pair.split("=", 1) for pair in key.split(","))
    parts = state.get("multipart")
    if isinstance(parts, list):
        for part in parts:
            if isinstance(part, dict) and part.get("apply"):
                yield _condition(part.get("when"))


def sample_textures(mods_dir: Path, client: Path | None = None) -> dict[str, tuple[int, int]]:
    """返回方块 ID 到 (RGB, 群系染色标志) 的映射。没有可靠贴图时不写入估色。"""
    sources = []
    if client is not None:
        client = Path(client).resolve(strict=True)
        sources.append((str(client), archive_stamp(client.stat())))
    states = {}
    for jar in sorted(Path(mods_dir).absolute().iterdir(), key=lambda p: p.name.casefold()):
        if (jar.suffix.lower() != ".jar" or jar.name.startswith(".")
                or jar.is_symlink() or not jar.is_file()):
            continue
        stamp = archive_stamp(jar.stat())
        has_assets = False
        for path in iter_assets(jar, stamp=stamp):
            has_assets = True
            match = _STATE.fullmatch(path)
            if match and match[1] != "minecraft" and not _MISSING.search(match[2]):
                states[f"{match[1]}:{match[2]}"] = path
        if has_assets:
            sources.append((str(jar), stamp))

    result = {}
    with closing(IndexedAssets(prepare_index(sources, cache_dir=None))) as assets:
        models = ModelColors(lambda path: None if _MISSING.search(path) else assets.read(path))
        # 按命名空间集中处理，避免六个归档的读取器在大型整合包中反复换包。
        for name, path in sorted(states.items()):
            state = models._json(path)
            candidates = sorted(_representatives(state), key=_score, reverse=True)
            for props in candidates[:4]:
                color = models.resolve(name, props)
                if color is not None:
                    result[name] = color
                    break
    return result
