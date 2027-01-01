"""从本地资源按需估算方块顶面的基色。不运行模组的模型加载器或染色代码。"""

import io
import json
import re
import struct
import zlib
from itertools import islice

import numpy as np
from PIL import Image

from .terrain import FOLIAGE_TINT, GRASS_TINT, WATER


def _asset(ref, folder, suffix):
    """资源标识符省略命名空间时，游戏默认使用 minecraft。"""
    if not isinstance(ref, str) or len(ref) > 512:
        return None
    namespace, _, path = ref.rpartition(":")
    if not re.fullmatch(r"[a-z0-9_.-]+", namespace or "minecraft") or namespace in (".", ".."):
        return None
    if not re.fullmatch(r"[a-z0-9_./-]+", path) or any(
            part in ("", ".", "..") for part in path.split("/")):
        return None
    return f"assets/{namespace or 'minecraft'}/{folder}/{path}{suffix}"


def _matches(condition, props, depth=0):
    if depth > 12 or not isinstance(condition, dict):
        return False
    for key, value in condition.items():
        if key in ("OR", "AND"):
            if not isinstance(value, list):
                return False
            combine = any if key == "OR" else all
            if not combine(_matches(part, props, depth + 1) for part in value):
                return False
        else:
            if key not in props or not isinstance(value, (str, int)):
                return False
            negate = str(value).startswith("!")
            values = str(value).removeprefix("!").split("|")
            if (str(props[key]) in values) == negate:
                return False
    return True


def _choices(state, props):
    variants = state.get("variants")
    if isinstance(variants, dict):
        for key, value in variants.items():
            if key:
                parts = [pair.split("=", 1) for pair in key.split(",")]
                if all(len(pair) == 2 for pair in parts) and _matches(dict(parts), props):
                    yield value
                    break
        else:
            if "" in variants:
                yield variants[""]
    parts = state.get("multipart")
    if isinstance(parts, list):
        for part in parts:
            if isinstance(part, dict) and _matches(part.get("when", {}), props):
                yield part.get("apply")


def _models(state, props):
    for choice in _choices(state, props):
        # 一种状态可能按权重随机选择不同模型。地图采用最高权重的可用模型。
        if isinstance(choice, list):
            def weight(model):
                value = model.get("weight")
                return value if isinstance(value, int) else 1
            yield from sorted((m for m in choice if isinstance(m, dict)), key=weight, reverse=True)
        elif isinstance(choice, dict):
            yield choice


def _texture(ref, textures):
    for _ in range(16):
        if isinstance(ref, dict):
            ref = ref.get("sprite")
        if not isinstance(ref, str):
            break
        if not ref.startswith("#"):
            return ref
        ref = textures.get(ref[1:])


def _tint(name, texture, tinted):
    """常见的生物群系染色。自定义代码算出的颜色无法从资源文件中还原。"""
    path = texture.rsplit("/", 1)[-1]
    if path in ("water_still", "water_flow"):
        return WATER
    if tinted or path in ("grass_block_top", "grass", "short_grass", "fern"):
        if "leaves" in path or "leaves" in name or path == "vine":
            return FOLIAGE_TINT
        if "grass" in path or "grass" in name or "fern" in path:
            return GRASS_TINT
    return 0


def _frame_weights(meta, count):
    """常见的竖排正方形动画。指定帧序列时，按实际显示时长取色。"""
    animation = meta.get("animation")
    frames = animation.get("frames") if isinstance(animation, dict) else None
    if not isinstance(frames, list) or not frames:
        return None
    weights = np.zeros(count, dtype=np.float64)
    for frame in frames[:4096]:
        duration = animation.get("frametime", 1)
        if isinstance(frame, dict):
            duration = frame.get("time", duration)
            frame = frame.get("index")
        if (isinstance(frame, int) and 0 <= frame < count
                and isinstance(duration, int) and 0 < duration < 2 ** 31):
            weights[frame] += duration
    return weights if weights.any() else None


def _average_png(raw, metadata):
    """按不透明度加权，大图在解码前拒绝。"""
    if not raw or len(raw) > 8 << 20:
        return None
    try:
        with Image.open(io.BytesIO(raw), formats=("PNG",)) as image:
            if image.width * image.height > 2 ** 20 or max(image.size) > 16384:
                return None
            rgba = np.asarray(image.convert("RGBA"))
    except (OSError, ValueError, SyntaxError, OverflowError, struct.error, zlib.error,
            Image.DecompressionBombError):
        return None
    height, width = rgba.shape[:2]
    weights = None
    if height > width and height % width == 0:
        weights = _frame_weights(metadata(), height // width)
    frames = rgba.reshape(1 if weights is None else len(weights), -1, 4)
    alpha = frames[:, :, 3]
    sums = np.einsum("ijk,ij->ik", frames[:, :, :3], alpha, dtype=np.int64)
    totals = alpha.sum(axis=1)
    total = totals[0] if weights is None else weights @ totals
    if total:
        channels = sums[0] if weights is None else weights @ sums
        r, g, b = map(int, channels / total)
        return (r << 16) | (g << 8) | b


class ModelColors:
    """read 逐条读取按资源包优先级覆盖后的 bytes，缺失时返回 None。"""

    def __init__(self, read):
        self._read = read

    def _json(self, path):
        raw = self._read(path) if path else None
        if raw and len(raw) <= 256 << 10:
            try:
                data = json.loads(raw)
                if isinstance(data, dict):
                    return data
            except (ValueError, RecursionError):
                pass
        return {}

    def _faces(self, model):
        """子模型覆盖父模型的同名纹理，elements 整组继承，最后再展开 #引用。"""
        textures = {}
        elements = None
        ref = model.get("model")
        seen = set()
        leaves = False
        for _ in range(12):
            path = _asset(ref, "models", ".json")
            if not path or path in seen:
                break
            seen.add(path)
            leaves |= path.endswith("/block/leaves.json")
            data = self._json(path)
            if isinstance(data.get("textures"), dict):
                for key, value in data["textures"].items():
                    textures.setdefault(key, value)
            if elements is None and isinstance(data.get("elements"), list):
                elements = data["elements"]
            ref = data.get("parent")

        # 只有绕 X 轴旋转会改变朝上的面。若原版模板缺失，按常见槽位补取。
        x = model.get("x", 0)
        face = ("up", "south", "down", "north")[(x // 90) % 4] if isinstance(x, int) else "up"
        for element in elements or ():
            faces = element.get("faces") if isinstance(element, dict) else None
            entry = faces.get(face) if isinstance(faces, dict) else None
            if isinstance(entry, dict):
                index = entry.get("tintindex")
                yield _texture(entry.get("texture"), textures), isinstance(index, int) and index >= 0

        primary = {"up": "top", "down": "bottom"}.get(face, "side")
        for slot in (face, primary, "end", "all", "top", "texture", "cross", "side", "particle"):
            if slot in textures:
                yield _texture(textures[slot], textures), leaves

    def _textures(self, name, props, state):
        for model in islice(_models(state, props), 12):
            yield from self._faces(model)
        # 资源包有时仅替换贴图，实例里没有对应的原版模型。
        namespace, _, block = name.rpartition(":")
        prefix = (namespace or "minecraft") + ":block/"
        if block in ("water", "lava"):
            yield prefix + block + "_still", False
        if props.get("axis", "y") == "y" and block.endswith(("_log", "_stem", "_pillar", "grass_block")):
            yield prefix + block + "_top", False
        yield prefix + block, block.endswith("_leaves")

    def resolve(self, name: str, properties: dict | None = None) -> tuple[int, int] | None:
        """返回 (0xRRGGBB, 群系染色标志)，无可用贴图时交给内置色表。"""
        path = _asset(name, "blockstates", ".json")
        if not path:
            return None
        state = self._json(path)
        if not state:
            namespace, _, block = name.rpartition(":")
            state = {"variants": {"": {"model": (namespace or "minecraft") + ":block/" + block}}}
        tried = set()
        for ref, tinted in self._textures(name, properties or {}, state):
            path = _asset(ref, "textures", ".png")
            if path and path not in tried:
                tried.add(path)
                color = _average_png(self._read(path), lambda: self._json(path + ".mcmeta"))
                if color is not None:
                    return color, _tint(name, ref, tinted)
                if len(tried) >= 16:
                    break
        return None
