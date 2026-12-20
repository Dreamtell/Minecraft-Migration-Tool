# core/mca/scan.py
"""维度扫描：按区域读取区块、求过滤表达式、可选算地表色。

这里只依赖 core.mca，不 import Qt / UI，所以既能被界面的 QThread 调用，也能作为
multiprocessing 的子进程入口（Windows 用 spawn，子进程会重新 import 本模块）。

两种跑法
    scan_dimension(..., workers=1)      单进程，边扫边回调进度
    scan_dimension(..., workers=N)      把区域切成小批，交给 ProcessPoolExecutor
                                        （默认按 CPU 数自动决定；区域太少时仍走单进程）

每批结果都是纯 dict（Selection.dump 的位串 + terrain 的 bytes），父进程按区域合并。
区域之间互不重叠，所以合并只是 update，不需要再算一遍位集。
"""

import logging
import os
import struct
import time
from pathlib import Path

try:
    from concurrent.futures.process import BrokenProcessPool
except ImportError:                    # pragma: no cover - 老 Python 没有这个类
    BrokenProcessPool = RuntimeError

_LOG = logging.getLogger(__name__)

MAX_UNREADABLE_REPORTED = 200         # 预览结果里最多回传多少条坏块
MAX_BROKEN_REGIONS_REPORTED = 50      # 最多回传多少个坏区域
PARALLEL_MIN_REGIONS = 8              # 区域文件数下限
PARALLEL_MIN_BYTES = 48 * 1024 * 1024  # 区域文件总量下限：小维度并行反而更慢
MAX_WORKERS = 8
MAX_RENDER_WORKERS = 4                # 实测 4 个进程最快；再多受磁盘/内存带宽拖累
REGIONS_PER_TASK = 2                  # 一个任务扫几个区域（兼顾负载均衡与 IPC 开销）
_WORKERS_ENV = "MCTOOL_MCA_WORKERS"
_RENDER_WORKERS_ENV = "MCTOOL_MCA_RENDER_WORKERS"


def scan_payload(dim_dir, expression) -> dict:
    """扫描结果骨架（成功与失败都带齐所有键，UI 不用 .get 兜底）。"""
    return {
        "ok": False,
        "action": "scan",
        "dim_dir": str(dim_dir or ""),
        "expression": str(expression or ""),
        "all": not str(expression or "").strip(),
        "count": 0,
        "selection": {},
        "terrain": {},
        "terrain_failures": 0,
        "regions": 0,
        "scanned_regions": 0,
        "unreadable": [],
        "unreadable_total": 0,
        "broken_regions": [],
        "broken_total": 0,
        "needs_lz4": False,
        "error": "",
        "error_kind": "",
        "elapsed": 0.0,
    }


def header_occupancy(path):
    """按槽位顺序返回 128 字节位图，供计数和远景共用。"""
    try:
        with open(path, "rb") as handle:
            header = handle.read(4096)
    except OSError:
        return b""
    if len(header) < 4096:
        return b""
    # 高 24 位是扇区偏移，低 8 位是长度，两者均非零才存在。
    bits = bytearray(128)
    for index, (slot,) in enumerate(struct.iter_unpack(">I", header)):
        if slot >= 256 and slot & 255:
            bits[index >> 3] |= 128 >> (index & 7)
    return bytes(bits)


def count_chunks(dim_dir, progress=None, cancel=None, *, occupancy=None) -> dict:
    """只数区块，不解析 NBT：每个区域只读 4 KiB header。

    空表达式的「预览」只需要把地图画出来，不应该为了一个数字把 18 万个区块
    全部解压+解析。返回结构与 ``scan_dimension`` 的 payload 对齐，selection
    为空（和 MCA Selector 打开世界时一致，不选中任何区块）。
    """
    started = time.time()
    dim_text = str(dim_dir or "").strip()
    payload = scan_payload(dim_text, "")
    if not dim_text:
        raise ValueError("还没选择维度目录")
    dim = Path(dim_text).expanduser()
    if not dim.is_dir():
        raise ValueError("维度目录不存在：%s" % dim_text)
    dim_text = str(dim)
    payload["dim_dir"] = dim_text

    from . import DimensionRegions, McaError

    total = 0
    scanned = 0
    broken = 0
    try:
        with DimensionRegions(dim) as regions:
            coords = sorted(set(regions.region_coords()))
            payload["regions"] = len(coords)
            for position, (region_x, region_z) in enumerate(coords):
                if cancel is not None and cancel.is_set():
                    payload.update(ok=True, cancelled=True,
                                   elapsed=time.time() - started)
                    return payload
                path = dim / "region" / ("r.%d.%d.mca" % (region_x, region_z))
                bits = header_occupancy(path)
                total += int.from_bytes(bits, "big").bit_count()
                if occupancy is not None:
                    occupancy[region_x, region_z] = bits
                scanned += 1
                _emit(progress, position + 1, len(coords))
    except (McaError, OSError, RuntimeError) as exc:
        payload.update(ok=False, error=str(exc), error_kind=type(exc).__name__,
                       elapsed=time.time() - started)
        return payload

    payload.update(
        ok=True,
        count=int(total),
        selection={"version": 1, "inverted": False, "regions": {}},
        terrain={},
        scanned_regions=scanned,
        broken_total=broken,
        elapsed=time.time() - started,
    )
    return payload


def _emit(progress, done, total):
    if progress is None:
        return
    try:
        progress({"phase": "scan", "done": int(done), "total": int(total)})
    except Exception:                  # 进度回调坏了不能影响扫描
        pass


def scan_region_batch(dim_dir, region_coords, expression="", terrain=False,
                      progress=None, progress_total=None, cancel=None,
                      render=False, cache_dir=None,
                      render_height=319, render_layer_only=False, render_caves=False):
    """扫一批区域，返回只含这批区域结果的 dict。

    这是进程池的任务函数，必须是模块级函数（Windows spawn 按名字 pickle）。
    region_coords 是 [(rx, rz), ...]；progress 只在单进程模式下传，回调的
    total 用 progress_total（整维度区域数）。cancel 是 threading.Event 之类，
    置位后在下一个区块/区域边界停下并返回已扫到的部分。
    """
    from . import DimensionRegions, McaError, Selection, parse_filter
    from . import terrain as terrain_mod
    from . import maprender

    started = time.time()
    text = str(expression or "").strip()
    total = len(region_coords) if progress_total is None else int(progress_total)
    selection = Selection()
    unreadable = []
    broken = []
    unreadable_total = 0
    broken_total = 0
    needs_lz4 = False
    scanned = 0
    terrain_failures = 0
    cancelled = False
    palette = terrain_mod.load_palette() if terrain else None
    render_palette = terrain_mod.load_palette() if render else None
    terrain_regions = {}
    rendered = []
    render_failures = 0
    render_key = maprender.render_key(render_height, render_layer_only, render_caves)

    try:
        group = parse_filter(text) if text else None
        with DimensionRegions(dim_dir) as regions:
            for position, (region_x, region_z) in enumerate(region_coords):
                if cancel is not None and cancel.is_set():
                    cancelled = True
                    break
                try:
                    region = regions.region("region", region_x, region_z)
                    indices = region.indices()
                except (McaError, OSError) as exc:
                    broken_total += 1
                    if len(broken) < MAX_BROKEN_REGIONS_REPORTED:
                        broken.append([region_x, region_z, str(exc)])
                    _emit(progress, position + 1, total)
                    continue
                if render:
                    try:
                        empty_file = Path(region.path).stat().st_size == 0
                    except OSError:
                        empty_file = True
                    if empty_file:
                        # 0 字节 .mca 在 Java 版里等同于“区域不存在”，不能画成黑块
                        maprender.clear_region_cache(
                            cache_dir or maprender.cache_dir(), dim_dir,
                            region_x, region_z, render_key)
                        scanned += 1
                        _emit(progress, position + 1, total)
                        continue
                bufs = maprender.new_buffers() if render else None
                for index in indices:
                    if cancel is not None and cancel.is_set():
                        cancelled = True
                        break
                    chunk_x, chunk_z = region.chunk_coords(index)
                    try:
                        if group is None:
                            # 不过滤时不需要 entities / poi，少解两份 NBT
                            chunk_nbt = region.get_chunk(index)
                            matched = True
                        else:
                            data = regions.chunk_data(chunk_x, chunk_z)
                            chunk_nbt = data.region if data is not None else None
                            matched = data is not None and group.matches(data)
                    except RuntimeError as exc:            # 缺 lz4 包
                        needs_lz4 = True
                        unreadable_total += 1
                        if len(unreadable) < MAX_UNREADABLE_REPORTED:
                            unreadable.append([chunk_x, chunk_z, str(exc)])
                        continue
                    except (McaError, OSError) as exc:     # 解压/NBT/副文件头坏
                        unreadable_total += 1
                        if len(unreadable) < MAX_UNREADABLE_REPORTED:
                            unreadable.append([chunk_x, chunk_z, str(exc)])
                        continue
                    except Exception as exc:               # 过滤器/单块数据意外错误
                        unreadable_total += 1
                        if len(unreadable) < MAX_UNREADABLE_REPORTED:
                            unreadable.append([chunk_x, chunk_z, str(exc)])
                        continue
                    if chunk_nbt is None:
                        continue
                    if matched:
                        selection.add_chunk(chunk_x, chunk_z)
                    if bufs is not None:
                        try:
                            maprender.render_chunk(
                                chunk_nbt, chunk_x, chunk_z, bufs,
                                palette=render_palette,
                                height=render_height,
                                layer_only=render_layer_only,
                                caves=render_caves)
                        except Exception:       # 单个区块坏了不影响整次扫描
                            render_failures += 1
                    # 旧地形色路径（terrain=True）保留给不落盘缓存的调用方。
                    if palette is not None:
                        try:
                            rgb = terrain_mod.chunk_terrain_color(chunk_nbt, palette)
                        except Exception:       # 单个区块的数据坏了不影响整次扫描
                            rgb = None
                            terrain_failures += 1
                        if rgb is not None:
                            buf = terrain_regions.get((region_x, region_z))
                            if buf is None:
                                buf = bytearray(terrain_mod.COLOR_BYTES)
                                terrain_regions[(region_x, region_z)] = buf
                            struct.pack_into("<I", buf, index * 4,
                                             0xFF000000 | (int(rgb) & 0xFFFFFF))
                if bufs is not None:
                    try:
                        maprender.compose_region(
                            bufs, caves=render_caves, layer_only=render_layer_only)
                        if not bufs.touched.any():
                            # 全是空气的区块（常见于只存实体的 region）不落黑图
                            maprender.clear_region_cache(
                                cache_dir or maprender.cache_dir(), dim_dir,
                                region_x, region_z, render_key)
                        else:
                            maprender.write_region_cache(
                                cache_dir or maprender.cache_dir(), dim_dir,
                                region_x, region_z, region.path, bufs,
                                indices=indices, key=render_key,
                                caves=render_caves, layer_only=render_layer_only)
                            rendered.append([region_x, region_z])
                    except Exception:
                        render_failures += 1
                if cancelled:
                    break
                scanned += 1
                _emit(progress, position + 1, total)
    except (McaError, OSError, RuntimeError) as exc:
        return {
            "ok": False, "error": str(exc), "error_kind": type(exc).__name__,
            "regions": len(region_coords),
        }

    return {
        "ok": True,
        "cancelled": cancelled,
        "count": int(selection.count()),
        "selection": selection.dump(),
        "terrain": {("%d,%d" % key): bytes(buf)
                    for key, buf in terrain_regions.items()},
        "terrain_failures": terrain_failures,
        "rendered": rendered,
        "render_failures": render_failures,
        "regions": len(region_coords),
        "scanned_regions": scanned,
        "unreadable": unreadable,
        "unreadable_total": unreadable_total,
        "broken_regions": broken,
        "broken_total": broken_total,
        "needs_lz4": needs_lz4,
        "elapsed": time.time() - started,
    }


def _region_bytes(dim, region_coords):
    """区域文件总大小；读不到的文件按 0 算（只用于决定要不要并行）。"""
    total = 0
    for region_x, region_z in region_coords:
        try:
            total += (dim / "region" / ("r.%d.%d.mca" % (region_x, region_z))).stat().st_size
        except OSError:
            continue
    return total


def _should_parallel(dim, region_coords):
    if len(region_coords) < PARALLEL_MIN_REGIONS:
        return False
    return _region_bytes(dim, region_coords) >= PARALLEL_MIN_BYTES


def _worker_count(requested, region_count):
    limit = max(1, min(MAX_WORKERS, region_count))
    if requested is not None:
        try:
            requested = int(requested)
        except (TypeError, ValueError):
            requested = 0
        if requested > 0:
            return max(1, min(requested, limit))
    if region_count < PARALLEL_MIN_REGIONS:
        return 1
    raw = os.environ.get(_WORKERS_ENV, "").strip()
    if raw:
        try:
            value = int(raw)
            if value > 0:
                return max(1, min(value, limit))
        except ValueError:
            pass
    cpu = os.cpu_count() or 2
    return max(1, min(MAX_WORKERS, cpu - 2, region_count))


def _scan_parallel(dim_text, text, coords, terrain, workers, progress, cancel=None,
                   render=False, cache_dir=None,
                   render_height=319, render_layer_only=False, render_caves=False):
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor, as_completed

    tasks = [coords[i:i + REGIONS_PER_TASK]
             for i in range(0, len(coords), REGIONS_PER_TASK)]
    results = [None] * len(tasks)
    done = 0
    total = len(coords)
    cancelled = False
    # 强制 spawn：Windows 本来就是 spawn；Linux/macOS 上从 Qt 线程 fork 会带着
    # 一把锁和已初始化的 GUI 状态进子进程，风险远大于多出来的启动开销。
    pool = ProcessPoolExecutor(max_workers=workers,
                               mp_context=multiprocessing.get_context("spawn"))
    futures = {}
    try:
        for position, task in enumerate(tasks):
            # cancel 是 threading.Event，不能跨进程 pickle；并行时只在父进程的
            # as_completed 循环里检查，子进程把手上的 2 个区域扫完就停。
            futures[pool.submit(scan_region_batch, dim_text, task, text, terrain,
                                None, None, None, render, cache_dir,
                                render_height, render_layer_only, render_caves)] = position
        for future in as_completed(futures):
            position = futures[future]
            if future.cancelled():
                continue
            results[position] = future.result()
            done += len(tasks[position])
            _emit(progress, done, total)
            if cancel is not None and cancel.is_set():
                cancelled = True
                pool.shutdown(wait=False, cancel_futures=True)
                break
    finally:
        pool.shutdown(wait=not cancelled, cancel_futures=cancelled)
    return [part for part in results if part is not None], cancelled


def _merge_parts(parts, payload, started, cancelled=False):
    """把若干批结果合成一份 scan_payload；任何一批致命失败就整体失败。"""
    from .selection import Selection

    regions = {}
    terrain = {}
    unreadable = []
    broken = []
    scanned = 0
    unreadable_total = 0
    broken_total = 0
    terrain_failures = 0
    render_failures = 0
    rendered = []
    needs_lz4 = False
    for part in parts:
        if not part or not part.get("ok"):
            error = (part or {}).get("error") or "扫描子进程失败"
            payload.update(ok=False, error=error,
                           error_kind=(part or {}).get("error_kind", ""),
                           elapsed=time.time() - started)
            return payload
        cancelled = cancelled or bool(part.get("cancelled"))
        scanned += int(part.get("scanned_regions") or 0)
        unreadable_total += int(part.get("unreadable_total") or 0)
        broken_total += int(part.get("broken_total") or 0)
        terrain_failures += int(part.get("terrain_failures") or 0)
        render_failures += int(part.get("render_failures") or 0)
        rendered.extend(part.get("rendered") or ())
        needs_lz4 = needs_lz4 or bool(part.get("needs_lz4"))
        regions.update((part.get("selection") or {}).get("regions") or {})
        terrain.update(part.get("terrain") or {})
        unreadable.extend(part.get("unreadable") or ())
        broken.extend(part.get("broken_regions") or ())
    # 命中最稳的算法是从合并后的位集重新数：多批的 count 相加只在区域严格
    # 不重叠时成立，而 region_coords() 允许 r.7.0.mca / r.07.0.mca 这种同坐标
    # 的重复文件名。去重之后这里再数一遍，双保险。
    selection = Selection.load({"version": 1, "inverted": False, "regions": regions})
    payload.update(
        ok=True,
        cancelled=cancelled,
        count=selection.count(),
        selection={"version": 1, "inverted": False, "regions": regions},
        terrain=terrain,
        terrain_failures=terrain_failures,
        rendered=rendered,
        render_failures=render_failures,
        scanned_regions=scanned,
        unreadable=unreadable[:MAX_UNREADABLE_REPORTED],
        unreadable_total=unreadable_total,
        broken_regions=broken[:MAX_BROKEN_REGIONS_REPORTED],
        broken_total=broken_total,
        needs_lz4=needs_lz4,
        elapsed=time.time() - started,
    )
    return payload


def _render_worker_count(requested, region_count):
    """懒渲染的并行度：默认 clamp(cpu-2, 1, 4)，实测 4 个进程最快。

    区域太少（<8）时 spawn 开销大于收益，直接单进程。
    """
    if requested is not None:
        try:
            requested = int(requested)
        except (TypeError, ValueError):
            requested = 0
        if requested > 0:
            return max(1, min(requested, max(1, min(MAX_RENDER_WORKERS,
                                                   region_count))))
    if region_count < 8:
        return 1
    limit = max(1, min(MAX_RENDER_WORKERS, region_count))
    raw = os.environ.get(_RENDER_WORKERS_ENV, "").strip()
    if raw:
        try:
            value = int(raw)
            if value > 0:
                return max(1, min(value, limit))
        except ValueError:
            pass
    cpu = os.cpu_count() or 2
    return max(1, min(MAX_RENDER_WORKERS, cpu - 2, region_count))


def _render_regions_serial(dim_text, region_coords, height, layer_only, caves,
                           cache_dir, cancel=None):
    from . import DimensionRegions, McaError
    from . import terrain as terrain_mod
    from . import maprender

    cache_dir = cache_dir or maprender.cache_dir()
    palette = terrain_mod.load_palette()
    key = maprender.render_key(height, layer_only, caves)
    rendered = []
    attempted = []
    failures = 0
    try:
        with DimensionRegions(dim_text) as regions:
            for region_x, region_z in region_coords:
                if cancel is not None and cancel.is_set():
                    break
                attempted.append([region_x, region_z])
                try:
                    region_path = (Path(dim_text) / "region"
                                   / ("r.%d.%d.mca" % (region_x, region_z)))
                    if (cache_dir and maprender.has_fresh_tile(
                            cache_dir, dim_text, region_x, region_z, 1, key,
                            region_path)):
                        # 缓存与区域文件 mtime+size 完全一致：一次解析都不做
                        rendered.append([region_x, region_z])
                        continue
                    region = regions.region("region", region_x, region_z)
                    if region_path.stat().st_size == 0:
                        maprender.clear_region_cache(
                            cache_dir, dim_text, region_x, region_z, key)
                        continue
                    bufs = maprender.new_buffers()
                    chunk_indices = region.indices()
                    for index in chunk_indices:
                        if cancel is not None and cancel.is_set():
                            break
                        chunk_x, chunk_z = region.chunk_coords(index)
                        try:
                            nbt = region.get_chunk(index)
                        except (McaError, OSError):
                            failures += 1
                            continue
                        try:
                            maprender.render_chunk(
                                nbt, chunk_x, chunk_z, bufs, palette=palette,
                                height=height, layer_only=layer_only,
                                caves=caves)
                        except Exception:
                            failures += 1
                    # 切换高度中断时，半张图不能写成新鲜缓存，也不能算作空区域。
                    if cancel is not None and cancel.is_set():
                        attempted.pop()
                        break
                    maprender.compose_region(
                        bufs, caves=caves, layer_only=layer_only)
                    if bufs.touched.any():
                        maprender.write_region_cache(
                            cache_dir, dim_text, region_x, region_z, region.path,
                            bufs, indices=chunk_indices, key=key,
                            caves=caves, layer_only=layer_only)
                        rendered.append([region_x, region_z])
                    else:
                        maprender.clear_region_cache(
                            cache_dir, dim_text, region_x, region_z, key)
                except (McaError, OSError):
                    failures += 1
    except (McaError, OSError, RuntimeError) as exc:
        return {"ok": False, "error": str(exc), "rendered": rendered,
                "attempted": attempted, "failures": failures, "key": key}
    return {"ok": True, "rendered": rendered, "attempted": attempted,
            "failures": failures, "key": key}


def _render_regions_task(args):
    """进程池入口：一组区域，串行渲染（palette 每进程只加载一次）。"""
    dim_text, coords, height, layer_only, caves, cache_dir = args
    return _render_regions_serial(dim_text, coords, height, layer_only, caves,
                                  cache_dir)


def render_regions(dim_dir, region_coords, *, render_height=319,
                   render_layer_only=False, render_caves=False,
                   cache_dir=None, cancel=None, workers=None):
    """只渲染若干区域的地图缓存，不解析过滤器、不产出选区。

    workers=None 自动（最多 4 个进程）。用于 Y / 仅此层 / 洞穴切换后按可见
    区域懒加载，避免为了看一眼 Y=64 把整个 502 区域的世界重扫一遍。
    返回的 ``attempted`` 包含没能产出贴图的区域（0 字节/全空气），UI 据此做
    负缓存，避免平移到同一处时反复重试。
    """
    from . import maprender

    dim_text = str(Path(dim_dir).expanduser())
    cache_dir = cache_dir or maprender.cache_dir()
    coords = [(int(x), int(z)) for x, z in region_coords]
    if not coords:
        return {"ok": True, "rendered": [], "attempted": [], "failures": 0,
                "key": maprender.render_key(render_height, render_layer_only,
                                            render_caves)}
    count = _render_worker_count(workers, len(coords))
    if count <= 1 or len(coords) == 1:
        return _render_regions_serial(
            dim_text, coords, render_height, render_layer_only, render_caves,
            cache_dir, cancel=cancel)

    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor
    from concurrent.futures.process import BrokenProcessPool

    groups = [coords[i::count] for i in range(count)]
    tasks = [(dim_text, group, render_height, render_layer_only, render_caves,
              cache_dir) for group in groups if group]
    parts = []
    try:
        with ProcessPoolExecutor(
                max_workers=len(tasks),
                mp_context=multiprocessing.get_context("spawn")) as pool:
            futures = [pool.submit(_render_regions_task, task) for task in tasks]
            for future in futures:
                parts.append(future.result())
    except (OSError, BrokenProcessPool):
        # 进程池起不来/被回收：退回单进程，结果一样只是慢一点
        return _render_regions_serial(
            dim_text, coords, render_height, render_layer_only, render_caves,
            cache_dir, cancel=cancel)

    rendered = []
    attempted = []
    failures = 0
    key = maprender.render_key(render_height, render_layer_only, render_caves)
    for part in parts:
        if not part.get("ok"):
            return {"ok": False, "error": part.get("error") or "渲染子进程失败",
                    "rendered": rendered, "attempted": attempted,
                    "failures": failures, "key": key}
        rendered.extend(part.get("rendered") or ())
        attempted.extend(part.get("attempted") or ())
        failures += int(part.get("failures") or 0)
    return {"ok": True, "rendered": rendered, "attempted": attempted,
            "failures": failures, "key": key}


def scan_dimension(dim_dir, expression="", *, progress=None, terrain=False, workers=None,
                   cancel=None, render=False, cache_dir=None,
                   render_height=319, render_layer_only=False, render_caves=False):
    """扫描一个维度目录。workers=None 自动；workers=1 强制单进程。

    cancel 是 threading.Event 之类，置位后在区块/区域边界停下，返回已扫到的部分
    （payload["cancelled"] 为 True）。
    """
    started = time.time()
    text = str(expression or "").strip()
    dim_text = str(dim_dir or "").strip()
    payload = scan_payload(dim_text, text)
    if not dim_text:
        raise ValueError("还没选择维度目录")
    dim = Path(dim_text).expanduser()
    if not dim.is_dir():
        raise ValueError("维度目录不存在：%s" % dim_text)
    # 校验用的是展开后的路径，后续扫描也必须用同一个，否则 "~/world" 会出现
    # “父进程数到 9 个区域、子进程一个也找不到”的静默空结果。
    dim_text = str(dim)
    payload["dim_dir"] = dim_text

    from . import DimensionRegions, McaError

    try:
        with DimensionRegions(dim) as regions:
            # r.7.0.mca 与 r.07.0.mca 会解析成同一个坐标；DimensionRegions 按
            # 坐标拼真实文件名，重复坐标会重复扫同一份文件，必须先去重。
            coords = sorted(set(regions.region_coords()))
    except (McaError, OSError, RuntimeError) as exc:
        payload.update(ok=False, error=str(exc), error_kind=type(exc).__name__,
                       elapsed=time.time() - started)
        return payload

    payload["regions"] = len(coords)
    if not coords:
        payload.update(ok=True, selection={"version": 1, "inverted": False, "regions": {}},
                       elapsed=time.time() - started)
        return payload
    if cancel is not None and cancel.is_set():
        payload.update(ok=True, cancelled=True,
                       selection={"version": 1, "inverted": False, "regions": {}},
                       elapsed=time.time() - started)
        return payload

    forced = workers is not None or bool(os.environ.get(_WORKERS_ENV, "").strip())
    if not forced and not _should_parallel(dim, coords):
        worker_count = 1
    else:
        worker_count = _worker_count(workers, len(coords))
    if worker_count > 1:
        try:
            parts, cancelled = _scan_parallel(dim_text, text, coords, terrain, worker_count,
                                              progress, cancel=cancel,
                                              render=render, cache_dir=cache_dir,
                                              render_height=render_height,
                                              render_layer_only=render_layer_only,
                                              render_caves=render_caves)
        except (OSError, BrokenProcessPool) as exc:   # 只是进程池起不来
            _LOG.warning("并行扫描失败，改单进程：%s", exc)
            _emit(progress, 0, len(coords))           # 进度条从头算，别倒着跳
            parts = [scan_region_batch(dim_text, coords, text, terrain,
                                       progress=progress, progress_total=len(coords),
                                       cancel=cancel, render=render,
                                       cache_dir=cache_dir,
                                       render_height=render_height,
                                       render_layer_only=render_layer_only,
                                       render_caves=render_caves)]
            cancelled = False
    else:
        parts = [scan_region_batch(dim_text, coords, text, terrain,
                                   progress=progress, progress_total=len(coords),
                                   cancel=cancel, render=render,
                                   cache_dir=cache_dir,
                                   render_height=render_height,
                                   render_layer_only=render_layer_only,
                                   render_caves=render_caves)]
        cancelled = False
    return _merge_parts(parts, payload, started, cancelled=cancelled)
