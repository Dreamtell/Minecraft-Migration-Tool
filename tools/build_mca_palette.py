"""维护者工具。将一份或多份 Forge 采色结果增量并入发行版，离线贴图只补空缺。"""

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

from core.mca import color_table
from core.mca.pack_sources import SourceChangedError


def _hex(rgb):
    return f"#{rgb:06X}"


def _entry(value):
    if isinstance(value, int):
        return _hex(value)
    default, states = value
    return {"default": _hex(default), "states": {k: _hex(v) for k, v in sorted(states.items())}}


def _serialize(colors, tints):
    # 每个 ID 一行，按名字排序，便于检查增量。只写颜色和染色标志。
    def rows(entries):
        return ",\n".join(f'    "{key}": {json.dumps(value)}' for key, value in entries)

    body = rows((key, _entry(colors[key])) for key in sorted(colors))
    flags = rows(sorted(tints.items()))
    text = ('{\n  "format": 1,\n  "minecraft": "' + color_table.VERSION + '",\n'
            '  "colors": {\n' + body + '\n  },\n  "tints": {\n' + flags + '\n  }\n}\n')
    raw = text.encode("utf-8")
    color_table.decode(raw, builtin=True)  # 多份合法输入合并后也可能超过发行表上限。
    return raw


def _replace(output, raw):
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as f:
            tmp = Path(f.name)
            f.write(raw)
        os.replace(tmp, output)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def build(output, captures, *, mods=(), client=None, dry_run=False):
    if any(path.resolve() == output.resolve() for path in captures):
        raise ValueError("采色输入和内置表不能指向同一文件")
    try:
        original = color_table.read_bytes(output)
    except FileNotFoundError:
        old = color_table.ColorTable()
    else:
        old = color_table.decode(original, builtin=True)
    colors = dict(old.colors)
    tints = dict(old.tints)
    # 不把某个资源包或单一生物群系的原版颜色变成所有用户的默认值。
    for path in captures:
        try:
            table = color_table.decode(color_table.read_bytes(path), require_version=True)
        except ValueError as exc:
            raise ValueError(f"{path} 采色表无效 ({exc})") from exc
        for name, entry in table.colors.items():
            if not name.startswith("minecraft:"):
                # 同名方块整条更新，避免混用不同模组版本的属性和状态。
                colors[name] = entry
                tints.pop(name, None)
    if mods:
        from mca_texture_samples import sample_textures

        for directory in mods:
            samples = sample_textures(directory, client)
            for name, (rgb, tint) in samples.items():
                if name not in colors and not name.startswith("minecraft:"):
                    colors[name] = rgb
                    if tint:
                        tints[name] = tint
    if not colors:
        raise ValueError("没有可收录的模组方块，已跳过原版方块")
    if any(name.startswith("minecraft:") for name in colors):
        raise ValueError("旧内置模组表含有原版方块，请先核对")
    raw = _serialize(colors, tints)
    added = len(colors) - len(old.colors)
    updated = sum(colors[key] != value or tints.get(key) != old.tints.get(key)
                  for key, value in old.colors.items())
    if not dry_run and (added or updated):
        _replace(output, raw)
    return {
        "total": len(colors), "added": added, "updated": updated,
        "namespaces": len({key.partition(":")[0] for key in colors}),
        "states": sum(len(entry[1]) for entry in colors.values() if isinstance(entry, tuple)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("captures", type=Path, nargs="*", help="1.20.1 的 mct-colors.json，可传多份，后者优先")
    parser.add_argument("--mods", type=Path, action="append", default=[], help="用 mods 目录中的贴图补缺，可重复")
    parser.add_argument("--client", type=Path, help="离线补缺用的 1.20.1 原版客户端 JAR")
    parser.add_argument("--output", type=Path, default=color_table.BUILTIN, help="默认增量更新程序内置表")
    parser.add_argument("--dry-run", action="store_true", help="只校验并统计，不写文件")
    args = parser.parse_args()
    if not args.captures and not args.mods:
        parser.error("请传入采色表或指定 --mods")
    if args.client and not args.mods:
        parser.error("--client 需要配合 --mods")
    try:
        stats = build(args.output, args.captures, mods=args.mods, client=args.client, dry_run=args.dry_run)
    except SourceChangedError as exc:
        parser.error(f"采色期间资源发生变化，请重新采集 {exc}")
    except (OSError, ValueError, RecursionError, OverflowError) as exc:
        parser.error(str(exc))
    print("共 {total} 个方块，{namespaces} 个命名空间，{states} 个异色状态。新增 {added}，更新 {updated}。".format(**stats))
    if args.dry_run:
        print("预览完成，未写入文件。")
    elif stats["added"] or stats["updated"]:
        print(f"已更新 {args.output}")
    else:
        print("内置表没有变化。")


if __name__ == "__main__":
    main()
