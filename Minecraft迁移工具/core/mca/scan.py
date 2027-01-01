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
from operator import index as integer_index

import numpy as np

from .pack_sources import SourceChangedError
from .errors import ChunkReadError, RegionFormatError
from .region import HEADER_SIZE, SECTOR_SIZE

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


def _read_header(path):
    """仅读取位置表。区块内容、外置文件与 NBT 留给完整扫描验证。"""
    with open(path, "rb") as handle:
        size = os.fstat(handle.fileno()).st_size
        if not size:
            return b"", []
        header = handle.read(SECTOR_SIZE)
    if size < HEADER_SIZE or len(header) < SECTOR_SIZE:
        raise RegionFormatError(f"区域文件头不完整（{size} 字节，至少要 {HEADER_SIZE}）")
    # 一次验证 1024 个槽位，实际数据至少要放得下长度和压缩类型的 5 字节。
    slots = np.frombuffer(header, dtype=">u4")
    offsets = slots >> 8
    valid = ((offsets >= 2) & (offsets <= (size - 5) // SECTOR_SIZE)
             & ((slots & 255) != 0))
    invalid = np.flatnonzero((slots != 0) & ~valid).tolist()
    return np.packbits(valid).tobytes(), invalid


def header_occupancy(path):
    """按槽位顺序返回 128 字节位图，远景遇到坏文件留空。"""
    try:
        return _read_header(path)[0]
    except (OSError, RegionFormatError):
        return b""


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
                try:
                    bits, invalid = _read_header(path)
                except (OSError, RegionFormatError) as exc:
                    payload["broken_total"] += 1
                    if len(payload["broken_regions"]) < MAX_BROKEN_REGIONS_REPORTED:
                        payload["broken_regions"].append([region_x, region_z, str(exc)])
                    bits, invalid = b"", ()
                else:
                    scanned += 1
                payload["unreadable_total"] += len(invalid)
                for index in invalid:
                    if len(payload["unreadable"]) >= MAX_UNREADABLE_REPORTED:
                        break
                    payload["unreadable"].append(
                        [region_x * 32 + index % 32, region_z * 32 + index // 32,
                         "区域文件头中的区块位置或长度无效"])
                total += int.from_bytes(bits, "big").bit_count()
                if occupancy is not None:
                    occupancy[region_x, region_z] = bits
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


def _check_chunk_position(nbt, chunk_x, chunk_z, entities=None):
    """兼容旧版 Level 和没有坐标的样本，拒绝把错位数据用于选区或预览。"""
    if nbt is None:
        return
    level = nbt.get("Level")
    if level is not None and not hasattr(level, "get"):
        raise ChunkReadError("区块 Level 字段格式不正确")
    for key, expected in (("xPos", chunk_x), ("zPos", chunk_z)):
        for source in (nbt, level) if level is not None else (nbt,):
            value = source.get(key)
            if value is not None and (not isinstance(value, int) or value != expected):
                raise ChunkReadError(f"区块坐标与文件位置不符（{key} 应为 {expected}）")
    if entities is not None and "Position" in entities:
        position = entities["Position"]
        if len(position) != 2 or tuple(map(integer_index, position)) != (chunk_x, chunk_z):
            raise ChunkReadError("实体区块坐标与文件位置不符")


def scan_region_batch(dim_dir, region_coords, expression="", terrain=False,
                      progress=None, progress_total=None, cancel=None,
                      render=False, cache_dir=None,
                      render_height=319, render_layer_only=False, render_caves=False,
                      palette_plan=None):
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
    if (terrain or render) and palette_plan is None:
        from .pack_palette import prepare_palette
        palette_plan = prepare_palette(dim_dir, cache_dir=cache_dir, cancel=cancel)
    colors = terrain_mod.load_palette(palette_plan) if terrain or render else None
    palette = colors if terrain else None
    render_palette = colors if render else None
    terrain_regions = {}
    rendered = []
    render_failures = 0
    render_key = maprender.render_key(render_height, render_layer_only, render_caves, palette_plan)

    try:
        group = parse_filter(text) if text else None
        with DimensionRegions(dim_dir) as regions:
            for position, (region_x, region_z) in enumerate(region_coords):
                if cancel is not None and cancel.is_set():
                    cancelled = True
                    break
                before = unreadable_total + render_failures
                if render:
                    path = Path(dim_dir) / "region" / ("r.%d.%d.mca" % (region_x, region_z))
                    stamp = maprender.region_stamp(path)
                try:
                    region = regions.region("region", region_x, region_z)
                    indices = region.indices()
                except (McaError, OSError) as exc:
                    broken_total += 1
                    if len(broken) < MAX_BROKEN_REGIONS_REPORTED:
                        broken.append([region_x, region_z, str(exc)])
                    _emit(progress, position + 1, total)
                    continue
                unreadable_total += len(region.corrupt)
                for index, reason in region.corrupt.items():
                    if len(unreadable) >= MAX_UNREADABLE_REPORTED:
                        break
                    unreadable.append([*region.chunk_coords(index), reason])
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
                        data = None
                        if group is None:
                            # 不过滤时不需要 entities / poi，少解两份 NBT
                            chunk_nbt = region.get_chunk(index)
                        else:
                            data = regions.chunk_data(chunk_x, chunk_z)
                            chunk_nbt = data.region if data is not None else None
                        _check_chunk_position(chunk_nbt, chunk_x, chunk_z,
                                              data.entities if data is not None else None)
                        matched = group is None or (data is not None and group.matches(data))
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
                        except SourceChangedError:
                            raise
                        except Exception:       # 单个区块坏了不影响整次扫描
                            render_failures += 1
                    # 旧地形色路径（terrain=True）保留给不落盘缓存的调用方。
                    if palette is not None:
                        try:
                            rgb = terrain_mod.chunk_terrain_color(chunk_nbt, palette)
                        except SourceChangedError:
                            raise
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
                # 包括最后一个区块内收到的取消。半张图不能覆盖或清除原缓存。
                if cancelled or (cancel is not None and cancel.is_set()):
                    cancelled = True
                    break
                if bufs is not None:
                    render_failures += bufs.failures
                    if not stamp or maprender.region_stamp(region.path) != stamp:
                        render_failures += 1
                    if unreadable_total + render_failures != before:
                        # 本区域没有完整结果，不能覆盖之前可用的贴图。
                        scanned += 1
                        _emit(progress, position + 1, total)
                        continue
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
                                indices=indices, key=render_key, stamp=stamp,
                                caves=render_caves, layer_only=render_layer_only)
                            rendered.append([region_x, region_z])
                    except Exception:
                        render_failures += 1
                scanned += 1
                _emit(progress, position + 1, total)
    except (McaError, OSError, RuntimeError) as exc:
        return {
            "ok": False, "error": str(exc), "error_kind": type(exc).__name__,
            "regions": len(region_coords),
        }
    finally:
        if colors is not None:
            colors.close()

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
                   render_height=319, render_layer_only=False, render_caves=False,
                   palette_plan=None):
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor, as_completed

    if cancel is not None and cancel.is_set():
        return [], True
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
            if cancel is not None and cancel.is_set():
                cancelled = True
                return [], True
            # cancel 是 threading.Event，不能跨进程 pickle；并行时只在父进程的
            # as_completed 循环里检查，子进程把手上的 2 个区域扫完就停。
            futures[pool.submit(scan_region_batch, dim_text, task, text, terrain,
                                None, None, None, render, cache_dir,
                                render_height, render_layer_only, render_caves, palette_plan)] = position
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


def _render_worker_count(requested, region_count, large=False):
    """大区域即使只有几张也值得并行，小批轻量任务避开 spawn 开销。"""
    if requested is not None:
        try:
            requested = int(requested)
        except (TypeError, ValueError):
            requested = 0
        if requested > 0:
            return max(1, min(requested, max(1, min(MAX_RENDER_WORKERS,
                                                   region_count))))
    if region_count < 8 and not large:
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
                           cache_dir, palette_plan, cancel=None, *, zoom=1, on_tile=None):
    from . import DimensionRegions, McaError
    from . import terrain as terrain_mod
    from . import maprender

    cache_dir = cache_dir or maprender.cache_dir()
    palette = terrain_mod.load_palette(palette_plan)
    key = maprender.render_key(height, layer_only, caves, palette_plan)
    rendered = []
    attempted = []
    failed_regions = []
    failures = 0
    try:
        with DimensionRegions(dim_text) as regions:
            for region_x, region_z in region_coords:
                if cancel is not None and cancel.is_set():
                    break
                attempted.append([region_x, region_z])
                before = failures
                try:
                    region_path = (Path(dim_text) / "region"
                                   / ("r.%d.%d.mca" % (region_x, region_z)))
                    stamp = maprender.region_stamp(region_path)
                    region = regions.region("region", region_x, region_z)
                    if region_path.stat().st_size == 0:
                        maprender.clear_region_cache(
                            cache_dir, dim_text, region_x, region_z, key)
                        continue
                    bufs = maprender.new_buffers()
                    chunk_indices = region.indices()
                    failures += len(region.corrupt)
                    for index in chunk_indices:
                        if cancel is not None and cancel.is_set():
                            break
                        chunk_x, chunk_z = region.chunk_coords(index)
                        try:
                            nbt = region.get_chunk(index)
                            _check_chunk_position(nbt, chunk_x, chunk_z)
                        except (McaError, OSError):
                            failures += 1
                            continue
                        try:
                            maprender.render_chunk(
                                nbt, chunk_x, chunk_z, bufs, palette=palette,
                                height=height, layer_only=layer_only,
                                caves=caves)
                        except SourceChangedError:
                            raise
                        except Exception:
                            failures += 1
                    failures += bufs.failures
                    # 切换高度中断时，半张图不能写成新鲜缓存，也不能算作空区域。
                    if cancel is not None and cancel.is_set():
                        attempted.pop()
                        break
                    if not stamp or maprender.region_stamp(region_path) != stamp:
                        failures += 1
                        continue
                    if bufs.touched.any():
                        maprender.compose_region(bufs, caves=caves, layer_only=layer_only)
                        complete = failures == before
                        if complete:
                            try:
                                maprender.write_region_cache(
                                    cache_dir, dim_text, region_x, region_z, region.path,
                                    bufs, indices=chunk_indices, key=key, stamp=stamp,
                                    caves=caves, layer_only=layer_only)
                            except OSError:
                                if on_tile is None:
                                    raise
                                # 缓存目录不可写时，仍能把内存中的图交给预览。
                                failures += 1
                        if on_tile is not None:
                            if zoom == 16:
                                pixels = maprender.header_pixels(chunk_indices)
                            elif zoom == 1:
                                pixels = bufs.color
                            else:
                                pixels = maprender.lod_pixels(bufs, zoom, caves=caves,
                                                               layer_only=layer_only)
                            ceiling = None
                            if complete and height == maprender.DEFAULT_HEIGHT and not (caves or layer_only):
                                ceiling = int(bufs.water_h[bufs.touched].max())
                            on_tile(dict(rendered=[(region_x, region_z)], key=key, pixels=pixels,
                                         zoom=zoom, stamp=stamp if complete else None, ceiling=ceiling))
                        rendered.append([region_x, region_z])
                    elif failures == before:
                        maprender.clear_region_cache(
                            cache_dir, dim_text, region_x, region_z, key)
                except (McaError, OSError):
                    failures += 1
                finally:
                    if failures != before:
                        failed_regions.append([region_x, region_z])
    except (McaError, OSError, RuntimeError) as exc:
        return {"ok": False, "error": str(exc), "error_kind": type(exc).__name__,
                "rendered": rendered, "failed_regions": failed_regions,
                "attempted": attempted, "failures": failures, "key": key}
    finally:
        if palette is not None:
            palette.close()
    return {"ok": True, "rendered": rendered, "attempted": attempted, "failed_regions": failed_regions,
            "failures": failures, "key": key}


def _init_render_worker(stop, options):
    # spawn 后只传一次色表快照。取消标记只能通过进程初始化参数共享。
    global _render_stop, _render_options
    _render_stop, _render_options = stop, options


def _render_region_task(coord):
    """一个区域完成即可回传。Qt 回调只在父进程的工作线程执行。"""
    dim, height, layer, caves, cache, plan, zoom, send_pixels = _render_options
    tiles = []
    result = _render_regions_serial(
        dim, [coord], height, layer, caves, cache, plan, cancel=_render_stop,
        zoom=zoom, on_tile=tiles.append if send_pixels else None)
    return result, tiles


def render_regions(dim_dir, region_coords, *, render_height=319,
                   render_layer_only=False, render_caves=False,
                   cache_dir=None, cancel=None, workers=None, palette_plan=None,
                   zoom=1, on_tile=None):
    """按需绘制区域。on_tile 在调用线程逐张收到当前缩放的像素。

    先解码实际需要的缓存层，只有未命中或解码失败才进入渲染池。
    attempted 包含空区域，但不包含中途取消的区域。
    """
    from . import maprender

    dim = Path(dim_dir).expanduser()
    dim_text = str(dim)
    cache_dir = cache_dir or maprender.cache_dir()
    coords = [(int(x), int(z)) for x, z in region_coords]
    if coords and palette_plan is None:
        from .pack_palette import prepare_palette
        palette_plan = prepare_palette(dim_text, cache_dir=cache_dir, cancel=cancel)
    key = maprender.render_key(render_height, render_layer_only, render_caves, palette_plan)
    if zoom not in (1, 2, 4, 8, 16):
        raise ValueError("Invalid map zoom")
    result = dict(ok=True, rendered=[], attempted=[], failed_regions=[], failures=0, key=key)
    missing = []
    for coord in coords:
        if cancel is not None and cancel.is_set():
            return result
        path = dim / "region" / ("r.%d.%d.mca" % coord)
        pixels = maprender.load_region_tile(cache_dir, dim_text, *coord, zoom, key, path)
        if pixels is None:
            missing.append(coord)
            continue
        result["attempted"].append(list(coord))
        result["rendered"].append(list(coord))
        if on_tile is not None:
            on_tile(dict(rendered=[coord], pixels=pixels, zoom=zoom, key=key))

    if not missing or (cancel is not None and cancel.is_set()):
        return result

    def merge(part):
        result["rendered"].extend(part["rendered"])
        result["attempted"].extend(part["attempted"])
        result["failed_regions"].extend(part["failed_regions"])
        result["failures"] += part["failures"]
        if not part["ok"]:
            result.update(ok=False, error=part["error"], error_kind=part["error_kind"])

    def serial(todo):
        merge(_render_regions_serial(
            dim_text, todo, render_height, render_layer_only, render_caves,
            cache_dir, palette_plan, cancel=cancel, zoom=zoom, on_tile=on_tile))
        return result

    large = len(missing) >= 2 and _region_bytes(dim, missing) >= 8 * 1024 * 1024
    count = _render_worker_count(workers, len(missing), large)
    if count <= 1:
        return serial(missing)

    import multiprocessing
    from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait

    context = multiprocessing.get_context("spawn")
    options = (dim_text, render_height, render_layer_only, render_caves,
               cache_dir, palette_plan, zoom, on_tile is not None)
    try:
        stop = context.Event()
        with ProcessPoolExecutor(max_workers=count, mp_context=context,
                                 initializer=_init_render_worker, initargs=(stop, options)) as pool:
            pending = {pool.submit(_render_region_task, coord) for coord in missing}
            while pending:
                if cancel is not None and cancel.is_set():
                    stop.set()
                    for future in pending:
                        future.cancel()
                    break
                ready, pending = wait(pending, timeout=0.05, return_when=FIRST_COMPLETED)
                for future in ready:
                    if cancel is not None and cancel.is_set():
                        stop.set()
                        break
                    part, tiles = future.result()
                    merge(part)
                    if not part["ok"]:
                        stop.set()
                        return result
                    for tile in tiles:
                        on_tile(tile)
    except (OSError, BrokenProcessPool):
        # 已经交给界面的区域不用再画。
        done = set(map(tuple, result["attempted"]))
        return serial([coord for coord in missing if coord not in done])
    return result


def scan_dimension(dim_dir, expression="", *, progress=None, terrain=False, workers=None,
                   cancel=None, render=False, cache_dir=None,
                   render_height=319, render_layer_only=False, render_caves=False,
                   palette_plan=None):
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

    if not (terrain or render):
        palette_plan = None  # 纯选区扫描无需向每个子任务复制整份采色表。
    elif palette_plan is None:
        from .pack_palette import prepare_palette
        palette_plan = prepare_palette(dim_text, cache_dir=cache_dir, cancel=cancel)
        if cancel is not None and cancel.is_set():
            return _merge_parts([], payload, started, cancelled=True)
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
                                              render_caves=render_caves, palette_plan=palette_plan)
        except (OSError, BrokenProcessPool) as exc:   # 只是进程池起不来
            _LOG.warning("并行扫描失败，改单进程：%s", exc)
            _emit(progress, 0, len(coords))           # 进度条从头算，别倒着跳
            parts = [scan_region_batch(dim_text, coords, text, terrain,
                                       progress=progress, progress_total=len(coords),
                                       cancel=cancel, render=render,
                                       cache_dir=cache_dir,
                                       render_height=render_height,
                                       render_layer_only=render_layer_only,
                                       render_caves=render_caves, palette_plan=palette_plan)]
            cancelled = False
    else:
        parts = [scan_region_batch(dim_text, coords, text, terrain,
                                   progress=progress, progress_total=len(coords),
                                   cancel=cancel, render=render,
                                   cache_dir=cache_dir,
                                   render_height=render_height,
                                   render_layer_only=render_layer_only,
                                   render_caves=render_caves, palette_plan=palette_plan)]
        cancelled = False
    return _merge_parts(parts, payload, started, cancelled=cancelled)
