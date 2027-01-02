# ui/qt_main/chunk_page.py
"""Qt「区块管理」独立窗口：core/mca 的界面落点。

为什么是独立窗口
    区块的读取、过滤、删除、导出、导入全部是**纯文件操作**，和迁移流程没有依赖关系。
    从顶栏「⛏ 区块管理」打开，与「设置」「查看历史」「崩溃诊断」同一套窗口体系：
    非模态、单例（已经开着就 raise + activate，不重复开）。

线程
    扫描 / 删除 / 导出 / 导入都读写成百 MB 的区域文件，绝不能占主线程：
    每个任务一个 `QThread` + QObject worker，只通过 Signal 回传**纯数据**（dict/list）。
    线程**不挂窗口 parent**，模块级 `_LIVE_THREADS` 持有；窗口关闭只是 hide，
    线程照常收尾，结果回写到隐藏窗口。退出时由主窗口 `wait_all_workers()` 统一收。

安全闸门
    删除 / 导出 / 导入一律先 `dry_run=True` 出计划，弹确认框（显示区块数、跳过数、
    坏块数、备份目录、覆盖策略），确认后才 `dry_run=False` 真执行。
    反选删除只处理当前维度已有的地形区块。导入、导出仍要求有限选区。
    备份目录不允许落在维度目录内。
"""
import logging
import math
import operator
import os
import re
import sys
import threading
import time
from collections import deque
from functools import lru_cache
from pathlib import Path

import numpy as np

_QT_DIR = Path(__file__).resolve().parent.parent.parent / "_qt"
if _QT_DIR.is_dir() and str(_QT_DIR) not in sys.path:
    sys.path.insert(0, str(_QT_DIR))

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

from ui.qt_main import look  # noqa: E402
from ui.qt_data_colors import DataHighlighter, DataLabel, ink  # noqa: E402
from ui.qt_gpu import PaintWidget  # noqa: E402
from ui.qt_main.chunk_tools import ChunkTools  # noqa: E402
from ui.qt_main.chunk_motion import MotionButton, MotionMenu, PulseLabel, ToolDialog  # noqa: E402
from ui.qt_main.dialog_style import theme_for  # noqa: E402
from ui.qt_main.folder_picker import pick_folders  # noqa: E402
from ui.qt_main.smooth import SmoothLogText, SmoothScrollArea  # noqa: E402
from ui.qt_win import fit_window  # noqa: E402
from utils.i18n import tr, trp  # noqa: E402

_LIVE_THREADS = set()                 # 同 crash_page.py:60
_LOG = logging.getLogger(__name__)
MAX_LOG_LINES = 2000                  # 日志框最多保留的行数
MAX_RECT_REGIONS = 16384              # 巨大坐标跨度不能在界面线程中无限分配区域
SELECTION_HISTORY = 32
_REGION_FILE_RE = re.compile(r"^r\.(-?\d+)\.(-?\d+)\.mca$")
_KIND_DIRS = ("region", "entities", "poi")

# ---- MCA Selector 地图模型（数值与 Java 版一致） ----
REGION_BLOCKS = 512            # Tile.SIZE
CHUNK_BLOCKS = 16              # Tile.CHUNK_SIZE
MIN_SCALE = 0.05               # Config.java: 每个屏幕像素最多代表 20 方块
MAX_SCALE = 63.9999            # Config.java
CHUNK_GRID_SCALE = 1.5         # TileMap.java: scale > 1.5 时按整区域选择
ALL_CHUNK_BITS = (1 << 1024) - 1
REGION_GRID_COLOR = QtGui.QColor(0, 0, 0, 128)
CHUNK_GRID_COLOR = QtGui.QColor(225, 233, 240, 72)
EMPTY_COLOR = QtGui.QColor(51, 51, 51, 255)
SELECT_COLOR = QtGui.QColor(255, 115, 0, 165)
BACKGROUND_COLOR = QtGui.QColor(0, 0, 0, 255)

# 动作名 → 日志里显示的中文（纯函数/已校验入口都会用到）
_ACTION_NAMES = {
    "clear_cache": "清除缓存",
    "preview": "预览",
    "terrain": "加载地图",
    "palette": "地图配色",
    "select_all": "全选",
    "import_scan": "扫描源",
    "load_selection": "打开选区",
    "save_selection": "保存选区",
    "delete_plan": "删除",
    "delete": "删除",
    "export_plan": "导出",
    "export": "导出",
    "import_plan": "导入",
    "import": "导入",
}

# 忙碌时状态行的阶段文案
_PHASE_TEXT = {
    "clear_cache": "正在清除当前维度的地图缓存…",
    "inspect": "正在读取区块…",
    "edit_preview": "正在检查区块修改…",
    "edit_apply": "正在准备备份并写入区块…",
    "sum": "正在统计选区…",
    "preview": "正在扫描…",
    "terrain": "正在加载地图…",
    "palette": "正在读取方块颜色…",
    "select_all": "正在扫描…",
    "import_scan": "正在扫描源维度…",
    "load_selection": "正在读取选区…",
    "save_selection": "正在保存选区…",
    "delete_plan": "正在统计要删除的区块…",
    "delete": "正在删除…",
    "export_plan": "正在统计要导出的区块…",
    "export": "正在导出…",
    "import_plan": "正在统计要导入的区块…",
    "import": "正在导入…",
}


# ======================================================================
# 模块级纯函数（不依赖 Qt / 不 import core.mca，测试可直接调）
# ======================================================================
def discover_dimensions(world_dir) -> list:
    """扫描世界目录，返回可用的维度列表（纯路径判断，不 import core.mca）。

    识别规则（全部按“至少存在 region/entities/poi 之一才收录”）：
      主世界   <world>/{region,entities,poi}
      下界     <world>/DIM-1/{region,entities,poi}
      末地     <world>/DIM1/{region,entities,poi}
      自定义   <world>/dimensions/<namespace>/<path>/{region,entities,poi}（含多级路径）
      旧模组   <world>/DIM*（排除 DIM-1、DIM1）
    world_dir 本身含 region/entities/poi 时也算一个「主世界」条目（兼容
    服务端把维度拆成 world_nether/ 这种独立世界目录的用法）。

    任何文件系统异常都只记 debug 后跳过，本函数不冒泡。
    """
    text = str(world_dir or "").strip()
    if not text:
        return []
    try:
        root = Path(text)
        if not root.is_dir():
            return []
    except (OSError, ValueError):
        return []

    out = []
    seen = set()

    def _flags(base):
        found = {}
        for kind in _KIND_DIRS:
            try:
                found[kind] = (base / kind).is_dir()
            except OSError as exc:
                _LOG.debug("维度子目录检查失败 %s/%s：%s", base, kind, exc)
                found[kind] = False
        return found

    def _count_region_files(base):
        count = 0
        directory = base / "region"
        try:
            for child in directory.iterdir():
                if _REGION_FILE_RE.match(child.name):
                    count += 1
        except OSError as exc:
            _LOG.debug("统计区域文件失败 %s：%s", directory, exc)
        return count

    def _add(kind, base, label, namespace="", path_name=""):
        base = Path(base)
        try:
            resolved = str(base.resolve())
        except OSError as exc:
            _LOG.debug("解析维度目录失败 %s：%s", base, exc)
            resolved = os.path.abspath(str(base))
        key = os.path.normcase(resolved)
        if key in seen:
            return
        flags = _flags(base)
        if not any(flags.values()):
            return
        seen.add(key)
        has_region = bool(flags.get("region"))
        out.append({
            "kind": kind,
            "namespace": str(namespace or ""),
            "path": str(path_name or ""),
            "dim_dir": resolved,
            "label": str(label),
            "region_files": _count_region_files(base) if has_region else 0,
            "has_region": has_region,
            "has_entities": bool(flags.get("entities")),
            "has_poi": bool(flags.get("poi")),
        })

    _add("overworld", root, "主世界")
    # 支持多级资源路径。跳过数据目录和链接，避免沿联接遍历别的存档。
    def _real_dir(path):
        return path.is_dir() and not path.is_symlink() and not path.is_junction()

    for kind, name, label in (("nether", "DIM-1", "下界"), ("end", "DIM1", "末地")):
        try:
            if _real_dir(root / name):
                _add(kind, root / name, label)
        except OSError as exc:
            _LOG.debug("检查维度失败 %s：%s", name, exc)

    customs = []
    dimensions = root / "dimensions"
    try:
        if _real_dir(dimensions):
            namespaces = sorted(dimensions.iterdir(), key=lambda p: p.name.lower())
        else:
            namespaces = []
    except OSError as exc:
        _LOG.debug("读取 dimensions 目录失败 %s：%s", dimensions, exc)
        namespaces = []
    for namespace in namespaces:
        try:
            if not _real_dir(namespace):
                continue
            children = list(namespace.iterdir())
        except OSError as exc:
            _LOG.debug("读取命名空间失败 %s：%s", namespace, exc)
            continue
        while children:
            child = children.pop()
            try:
                if not _real_dir(child):
                    continue
                customs.append((namespace.name, child.relative_to(namespace).as_posix(), child))
                children.extend(p for p in child.iterdir() if p.name not in _KIND_DIRS)
            except OSError as exc:
                _LOG.debug("检查自定义维度失败 %s：%s", child, exc)
                continue
    for namespace_name, path_name, child in sorted(
            customs, key=lambda item: (item[0].lower(), item[1].lower())):
        _add("custom", child, "%s:%s" % (namespace_name, path_name),
             namespace_name, path_name)

    # 旧模组维度：<world>/DIM*（排除 DIM-1 / DIM1）
    legacy = []
    try:
        for child in root.iterdir():
            try:
                if not _real_dir(child):
                    continue
            except OSError as exc:
                _LOG.debug("检查旧维度失败 %s：%s", child, exc)
                continue
            name = child.name
            if not name.upper().startswith("DIM"):
                continue
            if name in ("DIM-1", "DIM1"):
                continue
            legacy.append(child)
    except OSError as exc:
        _LOG.debug("读取旧维度失败 %s：%s", root, exc)
    for child in sorted(legacy, key=lambda p: p.name.lower()):
        _add("legacy", child, child.name)

    return out


def validate_expression(expression) -> None:
    """空串合法（表示不过滤/全选）；否则调 core.mca.parse_filter，语法错抛 ParseError。

    ParseError 原样冒泡（ValueError 子类），供 UI 在主线程直接显示位置。
    """
    text = str(expression or "").strip()
    if not text:
        return
    from core.mca import parse_filter
    parse_filter(text)


def scan_selection(dim_dir, expression="", *, progress=None, terrain=False, workers=None,
                   cancel=None, render=False, render_height=319,
                   render_layer_only=False, render_caves=False, palette_plan=None) -> dict:
    """扫描一个维度目录，返回命中区块的 Selection.dump() 与坏块/坏区域统计。

    expression 为空（None 或 ""）表示不过滤：该维度 region/ 里登记的全部区块。
    render=True 时同时渲染地图并写入磁盘缓存（预览用）；render_height /
    render_layer_only / render_caves 与 MCA Selector 的渲染高度、仅此层、洞穴一致。
    terrain=True 是旧的平均色路径（分布图用），两者互不影响。
    workers=None 自动按 CPU 数并行；workers=1 强制单进程（测试/排查用）。
    progress(payload) 可选，payload = {"phase": "scan", "done": i, "total": n}。
    """
    from core.mca.scan import scan_dimension
    return scan_dimension(dim_dir, expression, progress=progress, terrain=terrain,
                          workers=workers, cancel=cancel, render=render,
                          render_height=render_height,
                          render_layer_only=render_layer_only,
                          render_caves=render_caves, palette_plan=palette_plan)


def _delete_selection(dim_dir, value):
    """反选只列出本维度有地形的坐标，供计划校验和删除共用。"""
    sel = _as_selection(value, allow_inverted=True)
    if not sel.inverted:
        return sel

    from core.mca.scan import count_chunks
    from core.mca.selection import ChunkSet, Selection

    # 只读位置表。不能用地图缓存或筛选结果代替本次磁盘上的全部地形。
    occupancy = {}
    scan = count_chunks(dim_dir, occupancy=occupancy)
    if not scan["ok"]:
        raise ValueError(scan["error"])
    if scan["broken_total"] or scan["unreadable_total"]:
        raise ValueError(tr("反选扫描发现损坏的区域或区块，未执行删除。请检查存档后重试。"))
    finite = Selection()
    for coords, packed in occupancy.items():
        if not packed:
            continue
        # 扫描位图每字节从高位开始，ChunkSet 从低位开始。
        flags = np.unpackbits(np.frombuffer(packed, dtype=np.uint8))
        present = int.from_bytes(np.packbits(flags, bitorder="little").tobytes(), "little")
        selected = present & sel.per_region_bits(coords)
        if selected:
            finite.regions[coords] = ChunkSet(selected)
    return finite


def do_delete(dim_dir, selection, *, backup_root=None, dry_run=True, detect_corrupt=True,
              progress=None) -> dict:
    """删除选区区块。dry_run=True 只出计划，不落盘。

    detect_corrupt=True 时（只给 dry-run 计划用）先统计地形文件的坏块。
    核心层会跳过需要改写损坏文件的区域，并在 errors 中报告。
    """
    started = time.time()
    dim = _check_dir(dim_dir, "维度目录")
    _check_backup_root(dim, backup_root)
    sel = _delete_selection(dim, selection)

    from core.mca import DimensionRegions, McaError, delete_chunks

    corrupt = []
    regions = DimensionRegions(dim)
    try:
        if dry_run and detect_corrupt:
            for region_x, region_z in sel.region_coords():
                try:
                    region = regions.region("region", region_x, region_z)
                except (McaError, OSError):
                    continue
                if region.corrupt:
                    corrupt.append([region_x, region_z, len(region.corrupt)])
        report = delete_chunks(regions, sel, dry_run=bool(dry_run),
                               backup_root=str(backup_root) if backup_root else None)
    except (McaError, OSError, RuntimeError) as exc:
        _LOG.warning("删除区块失败 %s：%s", dim, exc)
        return _op_error("delete", dry_run, exc, started, corrupt)
    finally:
        regions.close()

    result = _report_dict(report, "delete", started)
    result["corrupt"] = corrupt
    return result


def do_export(dim_dir, selection, out_dir, *, copy_entities=True, copy_poi=True,
              dry_run=True, progress=None) -> dict:
    """把选区区块导出成一个新的维度目录（out_dir/region、entities、poi）。"""
    started = time.time()
    sel = _as_selection(selection)
    src = _check_dir(dim_dir, "维度目录")
    out_text = str(out_dir or "").strip()
    if not out_text:
        raise ValueError("还没选导出目录")
    out = Path(out_text).expanduser()
    if _same_path(out, src):
        raise ValueError("导出目录不能等于源维度目录")
    if _same_path(out / "region", src / "region"):
        raise ValueError("导出目录的 region/ 与源维度是同一个目录")

    from core.mca import DimensionRegions, McaError, export_chunks

    regions = DimensionRegions(src)
    try:
        report = export_chunks(regions, sel, out,
                               copy_entities=bool(copy_entities),
                               copy_poi=bool(copy_poi),
                               dry_run=bool(dry_run))
    except (McaError, OSError, RuntimeError) as exc:
        _LOG.warning("导出区块失败 %s：%s", src, exc)
        return _op_error("export", dry_run, exc, started)
    finally:
        regions.close()
    return _report_dict(report, "export", started)


def do_import(source_dir, target_dir, selection, *, offset=(0, 0, 0), overwrite=False,
              copy_entities=True, copy_poi=True, backup_root=None, dry_run=True,
              progress=None) -> dict:
    """把源维度选区块导入目标维度。offset 是 (x, y, z) 方块数。

    三轴按 16 方块的整段移动。默认只向空位置写入，遇到已有数据则整块跳过。
    """
    started = time.time()
    sel = _as_selection(selection)
    src = _check_dir(source_dir, "源维度目录")
    dst = _check_dir(target_dir, "目标维度目录")
    if _same_path(src, dst):
        raise ValueError("源维度和目标维度不能是同一个目录")
    try:
        ox, oy, oz = (int(value) if isinstance(value, str) else operator.index(value)
                      for value in offset)
    except (TypeError, ValueError):
        raise ValueError(tr("偏移必须是三个整数（方块）"))
    if ox % 16 or oy % 16 or oz % 16:
        raise ValueError(tr("X、Y、Z 偏移都必须是 16 的倍数。"))
    _check_backup_root(src, backup_root)
    _check_backup_root(dst, backup_root)

    from core.mca import DimensionRegions, McaError, import_chunks

    source = DimensionRegions(src)
    target = DimensionRegions(dst)
    try:
        report = import_chunks(source, target, sel,
                               offset=(ox, oy, oz),
                               overwrite=bool(overwrite),
                               dry_run=bool(dry_run),
                               copy_entities=bool(copy_entities),
                               copy_poi=bool(copy_poi),
                               backup_root=str(backup_root) if backup_root else None)
    except (McaError, OSError, RuntimeError) as exc:
        _LOG.warning("导入区块失败 %s → %s：%s", src, dst, exc)
        return _op_error("import", dry_run, exc, started)
    finally:
        source.close()
        target.close()
    return _report_dict(report, "import", started)


# ======================================================================
# 纯函数内部工具
# ======================================================================
def _as_selection(value, *, allow_inverted=False):
    from core.mca import Selection
    if isinstance(value, dict):
        try:
            sel = Selection.load(value)
        except Exception as exc:
            raise ValueError("选区数据无效：%s" % exc) from exc
    elif value is None:
        raise ValueError("还没有选区")
    else:
        sel = value
    if getattr(sel, "inverted", False) and not allow_inverted:
        raise ValueError("反选状态下没有有限的区块集合；请先取消反选再执行")
    return sel


def _check_dir(path, what):
    text = str(path or "").strip()
    if not text:
        raise ValueError("还没选择%s" % what)
    try:
        target = Path(text).expanduser()
    except (TypeError, ValueError) as exc:
        raise ValueError("%s路径无效：%s" % (what, exc)) from exc
    if not target.is_dir():
        raise ValueError("%s不存在：%s" % (what, text))
    try:
        return target.resolve()
    except OSError:
        return Path(os.path.abspath(str(target)))


def _check_backup_root(dim_dir, backup_root):
    """备份目录不能在维度目录里（等于或在其内部都拒绝）。"""
    text = str(backup_root or "").strip()
    if not text:
        return
    if not _same_path(text, dim_dir) and not _is_within(text, dim_dir):
        return
    raise ValueError(tr("备份目录不能放在源维度或目标维度内。"))


def _same_path(a, b) -> bool:
    return _norm_path(a) == _norm_path(b)


def _norm_path(path) -> str:
    try:
        return os.path.normcase(str(Path(path).resolve()))
    except (OSError, TypeError, ValueError):
        try:
            return os.path.normcase(os.path.abspath(str(path)))
        except (TypeError, ValueError):
            return os.path.normcase(str(path))


def _is_within(path, parent) -> bool:
    """path 是否在 parent 内部（不包含等于）。"""
    try:
        child = Path(_norm_path(path))
        base = Path(_norm_path(parent))
    except (TypeError, ValueError):
        return False
    return child != base and base in child.parents


def _report_dict(report, action, started) -> dict:
    """core.mca.OpReport → 纯 dict（第 1.7 节的通用报告结构）。"""
    errors = []
    for item in getattr(report, "errors", None) or ():
        try:
            x, z, reason = item
        except (TypeError, ValueError):
            continue
        try:
            x, z = int(x), int(z)
        except (TypeError, ValueError):
            pass
        errors.append([x, z, str(reason)])
    return {
        "ok": not errors,
        "partial": bool(errors),
        "action": action,
        "dry_run": bool(getattr(report, "dry_run", False)),
        "deleted": int(getattr(report, "deleted", 0) or 0),
        "exported": int(getattr(report, "exported", 0) or 0),
        "imported": int(getattr(report, "imported", 0) or 0),
        "skipped": int(getattr(report, "skipped", 0) or 0),
        "files": [str(p) for p in (getattr(report, "files", None) or ())],
        "backups": [str(p) for p in (getattr(report, "backups", None) or ())],
        "errors": errors,
        "corrupt": [],
        "error": "",
        "error_kind": "",
        "elapsed": time.time() - started,
    }


def _op_error(action, dry_run, exc, started, corrupt=None) -> dict:
    """core 调用抛出致命异常 → 完整报告结构（ok=False）。"""
    return {
        "ok": False,
        "partial": False,
        "action": action,
        "dry_run": bool(dry_run),
        "deleted": 0,
        "exported": 0,
        "imported": 0,
        "skipped": 0,
        "files": [],
        "backups": [],
        "errors": [],
        "corrupt": list(corrupt or ()),
        "error": str(exc),
        "error_kind": type(exc).__name__,
        "elapsed": time.time() - started,
    }


# ======================================================================
# 后台任务
# ======================================================================
class _ChunkWorkerBase(QtCore.QObject):
    """所有区块任务的基类。只回传纯 dict/list。"""

    progress = QtCore.Signal(object)   # {"phase": str, "done": int, "total": int}
    finished = QtCore.Signal(object)   # 纯 dict（第 1 节各函数的返回值）
    failed = QtCore.Signal(str)        # 致命错误文案（str(error)）

    def __init__(self, parent=None):
        super().__init__(parent)

    @QtCore.Slot()
    def run(self):
        try:
            self.finished.emit(self._work())
        except Exception as error:      # 线程边界：任何异常都要回主线程
            self.failed.emit(str(error))

    def _work(self):                    # 子类实现
        raise NotImplementedError


class ToolWorker(_ChunkWorkerBase):
    def __init__(self, action, dim, selection, request=None, expected=None, backup=None):
        super().__init__()
        self.action, self.dim, self.selection = action, dim, selection
        self.cancel = threading.Event() if action in ("edit_preview", "sum") else None
        self.request, self.expected, self.backup = request, expected, backup

    def _work(self):
        from core.mca.editor import edit_chunks, inspect_chunk, sum_selection
        if self.action == "inspect":
            point = next(iter(self.selection))
            result = dict(point=point, **inspect_chunk(self.dim, point))
        elif self.action == "sum":
            result = sum_selection(self.dim, self.selection, self.request, cancel=self.cancel,
                                   progress=self.progress.emit)
            result["metric"] = self.request
        else:
            result = edit_chunks(self.dim, self.selection, self.request,
                                 expected=self.expected, backup=self.backup, cancel=self.cancel,
                                 progress=self.progress.emit if self.cancel else None)
            result["request"] = self.request
        result["dim"] = self.dim
        result["selection"] = self.selection
        return result


class _SelectionFileWorker(_ChunkWorkerBase):
    """选区交换文件可能有数百万行，读取、校验和原子写入均放在后台。"""

    def __init__(self, dim_dir, path, selection=None):
        super().__init__()
        self.dim_dir = dim_dir
        self.path = Path(path)
        self.selection = selection

    def _work(self):
        from core.mca import Selection
        from core.mca.selection_io import load_selection, save_selection
        result = {"dim_dir": self.dim_dir, "path": str(self.path)}
        if self.selection is None:
            result["selection"] = load_selection(self.path).dump()
        else:
            save_selection(Selection.load(self.selection), self.path)
        return result


class ChunkPaletteWorker(_ChunkWorkerBase):
    """只刷新着色时不重扫选区，也不清空视角或撤销栈。"""

    def __init__(self, dim_dir, parent=None, cancel=None, *, palette_options=None):
        super().__init__(parent)
        self.dim_dir = str(dim_dir or "")
        self.cancel = cancel if cancel is not None else threading.Event()
        self.options = dict(palette_options or {})

    def _work(self):
        from core.mca.pack_palette import prepare_palette
        from core.mca.pack_sources import SourceChangedError
        try:
            plan = prepare_palette(self.dim_dir, cancel=self.cancel, **self.options)
        except SourceChangedError as error:
            raise RuntimeError(tr("模组或资源包已变化，请刷新方块颜色或重新预览。")) from error
        instance = self.options.get("instance")
        linked = not instance or any((Path(instance) / name).is_dir()
                                     for name in ("mods", "resourcepacks"))
        if not linked and plan.table:
            linked = Path(plan.table).parent == Path(instance)
        return dict(dim_dir=self.dim_dir, palette_plan=plan, options=self.options,
                    linked=linked, cancelled=self.cancel.is_set())


class ChunkScanWorker(ChunkPaletteWorker):
    """扫描一个维度目录（预览 / 全选 / 扫描源）。"""

    def __init__(self, dim_dir, expression="", parent=None, cancel=None, *,
                 render=True, render_height=319, render_layer_only=False,
                 render_caves=False, palette_options=None):
        super().__init__(dim_dir, parent, cancel, palette_options=palette_options)
        self.expression = str(expression or "")
        self.render = bool(render)
        self.render_height = int(render_height)
        self.render_layer_only = bool(render_layer_only)
        self.render_caves = bool(render_caves)

    def _work(self):
        data = super()._work()
        result = scan_selection(
            self.dim_dir, self.expression, progress=self.progress.emit,
            render=self.render, cancel=self.cancel,
            render_height=self.render_height,
            render_layer_only=self.render_layer_only,
            render_caves=self.render_caves,
            palette_plan=data["palette_plan"] if self.render else None)
        result["palette_plan"] = data["palette_plan"]
        return result


class ChunkTerrainPreviewWorker(ChunkPaletteWorker):
    """空表达式预览：只数区块并让地图按可见区域懒渲染，不解析 NBT。"""

    def _work(self):
        from core.mca.scan import count_chunks
        occupancy = {}
        last_percent = -1

        def report(payload):
            # 大存档有上万个区域，避免逐文件排队更新 Qt 控件。
            nonlocal last_percent
            percent = payload["done"] * 100 // payload["total"]
            if percent != last_percent:
                last_percent = percent
                self.progress.emit(payload)

        result = count_chunks(self.dim_dir, progress=report,
                              cancel=self.cancel, occupancy=occupancy)
        result["occupancy"] = occupancy
        if result.get("ok") and not result.get("cancelled"):
            self.progress.emit({"phase": "palette"})
            result.update(super()._work())
        return result


class ChunkTerrainWorker(_ChunkWorkerBase):
    """按可见区域懒渲染地图（Y / 仅此层 / 洞穴切换后用，不产出选区）。"""

    def __init__(self, dim_dir, region_coords, *, render_height=319,
                 render_layer_only=False, render_caves=False, cancel=None,
                 height_cache=None, zoom=1, palette_plan=None, reuse_stamps=None):
        super().__init__(None)
        self.dim_dir = str(dim_dir or "")
        self.region_coords = list(region_coords)
        self.height_cache = height_cache
        self.reuse_stamps = reuse_stamps or {}
        self.palette_plan = palette_plan
        self.zoom = zoom
        self.render_height = int(render_height)
        self.render_layer_only = bool(render_layer_only)
        self.render_caves = bool(render_caves)
        self.cancel = cancel if cancel is not None else threading.Event()

    def _work(self):
        from core.mca.pack_sources import SourceChangedError
        try:
            return self._render()
        except SourceChangedError as error:
            return {"ok": False, "error_kind": type(error).__name__, "error": str(error)}

    def _render(self):
        if self.zoom == 16:
            # 表达式扫描、导入来源和清缓存后没有预览位图，后台补读文件头。
            from core.mca.scan import header_occupancy
            root = Path(self.dim_dir) / "region"
            occupancy = {}
            for coord in self.region_coords:
                if self.cancel.is_set():
                    break
                occupancy[coord] = header_occupancy(root / ("r.%d.%d.mca" % coord))
            return {"occupancy": occupancy}
        if self.palette_plan is None:
            from core.mca.pack_palette import prepare_palette
            self.palette_plan = prepare_palette(self.dim_dir, cancel=self.cancel)
        from core.mca import maprender
        root = Path(self.dim_dir) / "region"
        key = maprender.render_key(self.render_height, self.render_layer_only,
                                   self.render_caves, self.palette_plan)
        missing = []
        for coord in self.region_coords:
            if self.cancel.is_set():
                return {}
            path = root / ("r.%d.%d.mca" % coord)
            stamp = self.reuse_stamps.get(coord)
            if stamp and maprender.region_stamp(path) == stamp:
                self.progress.emit(dict(rendered=[coord], reuse=True, zoom=self.zoom, key=key))
                continue
            if self.height_cache is not None:
                pixels = maprender.load_region_tile(maprender.cache_dir(), self.dim_dir,
                                                    *coord, self.zoom, key, path)
                if pixels is not None:
                    self.progress.emit(dict(rendered=[coord], pixels=pixels,
                                            zoom=self.zoom, key=key))
                    continue
            missing.append(coord)
        if not missing:
            return {}
        if self.height_cache is not None:
            return self.height_cache.render(
                self.dim_dir, missing, self.render_height,
                self.render_layer_only, self.render_caves, self.zoom,
                self.cancel, self.progress.emit, palette_plan=self.palette_plan)
        # 地表只解析到各列的首个可见方块和水底。缓存命中与新图都逐张回传。
        from core.mca.scan import render_regions
        return render_regions(
            self.dim_dir, missing,
            render_height=self.render_height,
            render_layer_only=self.render_layer_only,
            render_caves=self.render_caves, zoom=self.zoom,
            cancel=self.cancel, palette_plan=self.palette_plan, on_tile=self.progress.emit)


class _ClearCacheWorker(_ChunkWorkerBase):
    def __init__(self, dim):
        super().__init__()
        self.dim = dim

    def _work(self):
        from core.mca.maprender import clear_dimension_cache
        return {"removed": clear_dimension_cache(self.dim)}


class _PlannedOperation(_ChunkWorkerBase):
    """在工作线程核对预览前后、用户确认后三次的文件状态和操作参数。"""

    expected = None

    def _plan_selection(self):
        return _as_selection(self.selection)

    def _work(self):
        from core.mca.plan import operation_snapshot
        selection = self._plan_selection()
        before = operation_snapshot(selection, **self._inputs())
        if not self.dry_run and self.expected != before:
            raise ValueError(tr("文件或操作参数已变化，请重新预览。"))
        # 校验后只执行这份有限选区，避免反选再次展开时把新增区块也删掉。
        result = self._execute(selection)
        if self.dry_run:
            if before != operation_snapshot(self._plan_selection(), **self._inputs()):
                raise ValueError(tr("文件或操作参数已变化，请重新预览。"))
            result["snapshot"] = before
        return result


class ChunkDeleteWorker(_PlannedOperation):
    """删除选区区块（计划 / 真跑各起一次）。"""

    def __init__(self, dim_dir, selection, *, backup_root=None, dry_run=True,
                 detect_corrupt=False, parent=None):
        super().__init__(parent)
        self.dim_dir = str(dim_dir or "")
        self.selection = selection
        self.backup_root = str(backup_root) if backup_root else None
        self.dry_run = bool(dry_run)
        self.detect_corrupt = bool(detect_corrupt)

    def _plan_selection(self):
        # 反选记录的是排除项。先按现有地形展开，快照才能覆盖实际受影响的文件。
        return _delete_selection(self.dim_dir, self.selection)

    def _inputs(self):
        return dict(source=self.dim_dir, options=("delete", self.backup_root))

    def _execute(self, selection):
        return do_delete(self.dim_dir, selection,
                         backup_root=self.backup_root,
                         dry_run=self.dry_run,
                         detect_corrupt=self.detect_corrupt,
                         progress=self.progress.emit)


class ChunkExportWorker(_PlannedOperation):
    """把选区导出成新的维度目录（计划 / 真跑各起一次）。"""

    def __init__(self, dim_dir, selection, out_dir, *, copy_entities=True, copy_poi=True,
                 dry_run=True, parent=None):
        super().__init__(parent)
        self.dim_dir = str(dim_dir or "")
        self.selection = selection
        self.out_dir = str(out_dir or "")
        self.copy_entities = bool(copy_entities)
        self.copy_poi = bool(copy_poi)
        self.dry_run = bool(dry_run)

    def _inputs(self):
        return dict(source=self.dim_dir, target=self.out_dir,
                    options=("export", self.copy_entities, self.copy_poi))

    def _execute(self, selection):
        return do_export(self.dim_dir, selection, self.out_dir,
                         copy_entities=self.copy_entities,
                         copy_poi=self.copy_poi,
                         dry_run=self.dry_run,
                         progress=self.progress.emit)


class ChunkImportWorker(_PlannedOperation):
    """把源维度选区块导入目标维度（计划 / 真跑各起一次）。"""

    def __init__(self, source_dir, target_dir, selection, *, offset=(0, 0, 0),
                 overwrite=False, copy_entities=True, copy_poi=True, backup_root=None,
                 dry_run=True, parent=None):
        super().__init__(parent)
        self.source_dir = str(source_dir or "")
        self.target_dir = str(target_dir or "")
        self.selection = selection
        self.offset = tuple(offset or (0, 0, 0))
        self.overwrite = bool(overwrite)
        self.copy_entities = bool(copy_entities)
        self.copy_poi = bool(copy_poi)
        self.backup_root = str(backup_root) if backup_root else None
        self.dry_run = bool(dry_run)

    def _inputs(self):
        return dict(source=self.source_dir, target=self.target_dir, offset=self.offset,
                    options=("import", self.overwrite, self.copy_entities,
                             self.copy_poi, self.backup_root))

    def _execute(self, selection):
        return do_import(self.source_dir, self.target_dir, selection,
                         offset=self.offset,
                         overwrite=self.overwrite,
                         copy_entities=self.copy_entities,
                         copy_poi=self.copy_poi,
                         backup_root=self.backup_root,
                         dry_run=self.dry_run,
                         progress=self.progress.emit)


def _forget_thread(thread):
    _LIVE_THREADS.discard(thread)


# ======================================================================
# 区块分布图
# ======================================================================
def _colors(theme):
    """本窗口的地图与卡片共享一套色阶。"""
    if look.is_dark(theme):
        return dict(bg="#101820", card="#1a2531", edge="#314150", fg="#edf4fb",
                    muted="#a4b6c8", field="#111c27", button="#253545", hover="#33495c",
                    accent="#56d9bc", tint="#1c403e", danger="#ff978d", warn="#472d35",
                    disabled="#7b91a5", canvas="#101e2a", dot="#283c4a")
    return dict(bg="#ecf1f5", card="#ffffff", edge="#d4dfe8", fg="#182d40",
                muted="#536e83", field="#f5f8fb", button="#f1f5f9", hover="#dfeaf3",
                accent="#007663", tint="#ddf6ed", danger="#b73039", warn="#ffecec",
                disabled="#768a9b", canvas="#e9f2f7", dot="#c4d6e0")


class _ChunkCard(look.SectionFrame):
    def _fit_margins(self):
        # 外框和内部布局各承担一半留白。
        self.setContentsMargins(7, 9 + self._title_h() // 2, 7, 7)

    def paintEvent(self, event):
        colors = _colors(self._theme)
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setBrush(QtGui.QColor(colors["card"]))
        p.setPen(QtGui.QColor(colors["edge"]))
        p.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 12, 12)
        top = self.contentsMargins().top()
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(colors["accent"]))
        p.drawRoundedRect(QtCore.QRectF(14, top - 6, 4, 13), 2, 2)
        font = self.font()
        font.setBold(True)
        p.setFont(font)
        p.setPen(QtGui.QColor(colors["fg"]))
        p.drawText(26, 0, self.width() - 40, top * 2,
                   QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft, self.title())
        p.end()


class _ChunkSpin(QtWidgets.QSpinBox):
    """Windows 原生箭头在深色输入框上可能不可见，沿用样式给出的点击区域。"""

    def paintEvent(self, event):
        super().paintEvent(event)
        option = QtWidgets.QStyleOptionSpinBox()
        self.initStyleOption(option)
        style = QtWidgets.QStyle
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setPen(QtGui.QPen(self.palette().text(), 1.3))
        for control, sign in ((style.SC_SpinBoxUp, 1), (style.SC_SpinBoxDown, -1)):
            rect = self.style().subControlRect(style.CC_SpinBox, option, control, self)
            x, y = rect.center().toTuple()
            painter.drawPolyline([QtCore.QPointF(x - 3, y + sign), QtCore.QPointF(x, y - sign),
                                  QtCore.QPointF(x + 3, y + sign)])
        painter.end()


def _button(text, parent, kind="normal"):
    button = MotionButton(tr(text), parent)
    button.setAutoDefault(False)
    button.setProperty("kind", kind)
    button.setCursor(QtCore.Qt.PointingHandCursor)
    return button


class ChunkPreview(PaintWidget):
    """MCA Selector 风格的地图视图。

    坐标模型与 Java 版一致：``_scale`` 是「一个屏幕像素代表多少方块」，
    ``_offset`` 是画布左上角对应的方块坐标。scale=1 时 1 方块=1 像素；
    scale>=16 时 1 区块约 1 像素。所有底图都按整数 zoomLevel 从区域缓存
    (z1/z2/z4/z8) 取图，drawPixmap 关闭平滑，避免小数缩放把地形糊掉。

    选区在按下鼠标时立即写入，拖动过程中持续写入，松开不提交；左键加选，
    右键取消，Shift 涂刷。scale>1.5 时按整区域操作，否则按区块操作。
    """

    EMPTY_TEXT = "先选择世界和维度，再点「预览」"
    MAX_TILE_CACHE = 160
    PAGE = 8  # 远景每页 8×8 个区域，每个区块对应一个像素。

    strokeFinished = QtCore.Signal()
    chunksSelected = QtCore.Signal(int, int, int, int, bool)
    regionsMarked = QtCore.Signal(int, int, int, int, bool)
    hovered = QtCore.Signal(int, int)
    viewChanged = QtCore.Signal()
    regionNeeded = QtCore.Signal(int, int)

    def __init__(self, theme=None, parent=None):
        super().__init__(parent, feature="MAP")
        if self.canvas is not None:
            # OpenGL 画笔依靠多重采样平滑细网格。只给地图分配这部分显存。
            fmt = self.canvas.format()
            fmt.setSamples(4)
            self.canvas.setFormat(fmt)
        self._theme = dict(theme or {})
        self._dim_dir = ""
        self._scale = 1.0
        self._offset = None              # QPointF，方块坐标
        self._drawing = False
        self._first_pos = None           # 选择锚点（屏幕坐标）
        self._last_pos = None            # 平移上一帧（屏幕坐标）
        self._hover_block = None
        self._keys = set()
        self._selection = None           # core.mca.Selection
        self.overlay_tiles = {}
        self._editable = True
        self._disabled = True
        self._render_height = 319
        self._render_layer_only = False
        self._render_caves = False
        from core.mca import maprender
        self._render_key = maprender.render_key(self._render_height)
        self.palette_plan = None
        self._requested = set()           # 已请求懒渲染的 (rx,rz,key)
        self._tiles = {}                 # (rx,rz,zoom,key) -> QPixmap | None
        self._managed_tiles = False       # 窗口负责所有比例的异步加载
        self._tile_cost = 0
        self._reference = {}             # 仅保留同维度视野内上次画出的真实贴图
        self._tile_states = {}           # 当前模式下缺图的原因，按区域记录
        self._recent_tiles = {}          # 同维度最近切过的高度，最多 64 MiB
        self._region_index = None
        self._occupancy = {}
        self._page_keys = set()
        self._pages = {}
        self._selection_pages = {}
        self._selection_keys = set()
        self._page_step = 1
        self._page_rgb = False
        self._view_key = None
        self._marked = {}                # (rx,rz,bits) -> QPixmap
        self._show_region_grid = True
        self._show_chunk_grid = True
        self._show_nonexistent = True

        self._key_timer = QtCore.QTimer(self)
        self._key_timer.setInterval(33)
        self._key_timer.timeout.connect(self._on_key_tick)

        self.setMinimumHeight(300)
        self.setMouseTracking(True)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setContextMenuPolicy(QtCore.Qt.NoContextMenu)
        self.setCursor(QtCore.Qt.ArrowCursor)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                           QtWidgets.QSizePolicy.Expanding)

    def set_theme(self, theme):
        self._theme = dict(theme or {})
        self._marked.clear()
        self.update()

    def clear(self, note=""):
        self.finish_stroke()
        self._dim_dir = ""
        self.set_palette(None)
        self._selection = None
        self._selection_keys.clear()
        self.invalidate_tiles()
        self._offset = None
        self._scale = 1.0
        self._first_pos = self._last_pos = None
        self._disabled = True
        self._editable = False
        self.update()

    def set_dimension(self, dim_dir, *, occupancy=None):
        """先看原点；裁剪过的存档若原点附近没有区块，就定位到已生成区块。"""
        text = str(dim_dir or "")
        if text == self._dim_dir:
            return
        self.finish_stroke()
        self._dim_dir = text
        self.invalidate_tiles(occupancy)
        self._offset = None
        self._scale = 1.0
        self._first_pos = self._last_pos = None
        self._disabled = not bool(text)
        if occupancy:
            self._focus_generated_area()
        self.update()
        self.viewChanged.emit()

    def _focus_generated_area(self):
        # 每个区域的 128 字节位图按行排列，先只检查原点视野覆盖的几张。
        for rx, rz in self.terrain_regions():
            bits = self._occupancy[rx, rz]
            if not bits:
                continue
            rect = self.region_rect(rx, rz)
            x0 = max(0, math.floor(-rect.left() / CHUNK_BLOCKS))
            z0 = max(0, math.floor(-rect.top() / CHUNK_BLOCKS))
            x1 = math.ceil((self.width() - rect.left()) / CHUNK_BLOCKS)
            z1 = math.ceil((self.height() - rect.top()) / CHUNK_BLOCKS)
            grid = np.unpackbits(np.frombuffer(bits, np.uint8)).reshape(32, 32)
            if grid[z0:z1, x0:x1].any():
                return
        empty = bytes(128)
        nearest = min((c for c, bits in self._occupancy.items() if bits and bits != empty),
                      key=lambda c: (c[0] + 0.5)**2 + (c[1] + 0.5)**2, default=None)
        if nearest is None:
            return
        bits = self._occupancy[nearest]
        z, x = np.nonzero(np.unpackbits(np.frombuffer(bits, np.uint8)).reshape(32, 32))
        i = np.argmin((x - 15.5)**2 + (z - 15.5)**2)
        self._offset = QtCore.QPointF(nearest[0] * REGION_BLOCKS + int(x[i]) * 16 + 8 - self.width() / 2,
                                       nearest[1] * REGION_BLOCKS + int(z[i]) * 16 + 8 - self.height() / 2)

    def dimension(self):
        return self._dim_dir

    def has_dimension(self):
        return bool(self._dim_dir)

    def set_editable(self, editable):
        self._editable = bool(editable)
        if not self._editable:
            self.finish_stroke()

    def is_drawing(self):
        return self._drawing

    def finish_stroke(self):
        self._last_pos = self._first_pos = None
        if self._drawing:
            self._drawing = False
            self.strokeFinished.emit()

    def set_palette(self, plan):
        self.palette_plan = plan
        if self.set_render_mode(self._render_height, self._render_layer_only, self._render_caves):
            # 切高度可临时借用上一帧，切颜色来源则不能借用。
            self._reference.clear()
            self._recent_tiles.clear()

    def set_render_mode(self, height=319, layer_only=False, caves=False):
        """切换 Y/仅此层/洞穴；返回是否真的变了。"""
        from core.mca import maprender
        key = maprender.render_key(height, layer_only, caves, self.palette_plan)
        if (key == self._render_key
                and int(height) == self._render_height
                and bool(layer_only) == self._render_layer_only
                and bool(caves) == self._render_caves):
            return False
        self._render_height = int(height)
        self._render_layer_only = bool(layer_only)
        self._render_caves = bool(caves)
        self._render_key = key
        self._view_key = None
        self._tile_states.clear()
        self._tiles.clear()
        self._tile_cost = 0
        self._requested.clear()
        self.update()
        return True

    def invalidate_tiles(self, occupancy=None):
        """重新扫描后强制重读磁盘缓存（包括之前没渲染出来的区域）。"""
        self._region_index = set(occupancy) if occupancy is not None else None
        self._occupancy = occupancy if occupancy is not None else {}
        self._page_keys = {(x // self.PAGE, z // self.PAGE) for x, z in self._occupancy}
        self._pages.clear()
        self._selection_pages.clear()
        self.invalidate_colors()

    def invalidate_colors(self):
        """换色不重建区域索引。表达式扫描后的占用位图可能只覆盖部分区域。"""
        self._view_key = None
        self._tiles.clear()
        self._tile_cost = 0
        self._reference.clear()
        self._recent_tiles.clear()
        self._tile_states.clear()
        self._requested.clear()
        self._marked.clear()
        self.update()

    def _cache_image(self, key, image):
        # 按实际像素预算淘汰。64×64 的远处贴图不应占用整张 512×512 的额度。
        previous = self._tiles.pop(key, None)
        if previous is not None:
            self._tile_cost -= previous.width() * previous.height()
        self._tiles[key] = image
        if image is not None:
            self._tile_cost += image.width() * image.height()
        while self._tile_cost > self.MAX_TILE_CACHE * 512**2 or len(self._tiles) > 10000:
            old = self._tiles.pop(next(iter(self._tiles)))
            if old is not None:
                self._tile_cost -= old.width() * old.height()

    def reusable_tiles(self, coords, zoom):
        """缓存中的图留在 GUI 线程，交给后台核对的只有区域文件指纹。"""
        wanted = set(coords)
        candidates = {}
        for key, (image, ceiling) in reversed(self._recent_tiles.items()):
            coord = key[:2]
            if coord not in wanted or key[2] != zoom:
                continue
            # 默认地表的最高可见点不保证 Y>319 的自定义世界也没有方块。
            if key[3] != self._render_key and (
                    self._render_layer_only or self._render_caves or ceiling is None
                    or not ceiling <= self._render_height <= 319):
                continue
            candidates[coord] = (key[4], image, ceiling)
            wanted.remove(coord)
            if not wanted:
                break
        return candidates

    def accept_tile(self, coord, zoom, pixels, stamp, ceiling=None):
        # 只在 GUI 线程建 QPixmap；同一高度换缩放后仍可重新请求。
        self._tile_states.pop(coord, None)
        self._requested.discard((*coord, self._render_key))
        key = (*coord, zoom, self._render_key)
        image = pixels if isinstance(pixels, QtGui.QPixmap) else self._pixmap(pixels)
        self._cache_image(key, image)
        self.update()
        if stamp:
            if (self._render_layer_only or self._render_caves
                    or ceiling is None or self._render_height < ceiling):
                ceiling = None
            self._recent_tiles.pop((*key, stamp), None)
            self._recent_tiles[(*key, stamp)] = (image, ceiling)
            if len(self._recent_tiles) > 64:
                self._recent_tiles.pop(next(iter(self._recent_tiles)))

    @staticmethod
    def _pixmap(data):
        array = np.ascontiguousarray(data, dtype=np.uint32)
        height, width = array.shape[:2]
        qimage = QtGui.QImage(array.data, width, height, width * 4,
                              QtGui.QImage.Format_ARGB32)
        return QtGui.QPixmap.fromImage(qimage.copy())

    def set_tile_state(self, coord, state):
        self._tile_states[coord] = state
        self.update()

    def refresh_region(self, region_x, region_z):
        """懒渲染完成后只丢这一区域的贴图，避免整屏闪烁。"""
        self._tile_states.pop((region_x, region_z), None)
        for zoom in (1, 2, 4, 8, 16):
            old = self._tiles.pop((region_x, region_z, zoom, self._render_key), None)
            if old is not None:
                self._tile_cost -= old.width() * old.height()
        self.update()

    def set_selection_obj(self, selection, label=""):
        if isinstance(selection, dict):
            try:
                from core.mca import Selection
                selection = Selection.load(selection)
            except (TypeError, ValueError):
                selection = None
        self._selection = selection if selection is not None else None
        self._selection_pages.clear()
        self._selection_keys = ({(x // self.PAGE, z // self.PAGE) for x, z in selection.regions}
                                if selection and len(selection.regions) > 128 else set())
        self._marked.clear()
        self.update()

    # 兼容旧调用：dump + colors；地图不再接受颜色参数
    def set_selection(self, dump, label="", colors=None, editable=None,
                      reset_view=False):
        self.set_selection_obj(dump, label)
        if editable is not None:
            self.set_editable(editable)
        if reset_view:
            self.reset_view()

    def focus_initial_matches(self):
        """首次没有区域头的扫描只在视野中没有命中时移动地图。"""
        selection = self._selection
        if not selection or selection.inverted or not selection.regions:
            return
        x0, z0 = self.chunk_at(QtCore.QPoint(0, 0))
        x1, z1 = self.chunk_at(self.rect().bottomRight())
        if selection.count_in_area(x0, z0, x1, z1):
            return
        cx, cz = next(iter(selection))
        self.go_to(cx * CHUNK_BLOCKS + 8, cz * CHUNK_BLOCKS + 8)

    def clear_selection(self, label="", note=""):
        from core.mca import Selection
        self.set_selection_obj(Selection(), label)

    def selection_count(self):
        sel = self._selection
        if sel is None:
            return 0
        if sel.inverted:
            return -1
        return int(sel.count())

    def point_count(self):
        return max(0, self.selection_count())

    def scale(self):
        return self._scale

    def offset(self):
        return self._offset

    def zoom_level(self):
        value = int(self._scale)
        if value < 1:
            return 1
        return max(1, 1 << (value.bit_length() - 1))

    def has_image(self):
        return self.has_dimension()

    def bounds(self):
        return None

    def reset_zoom(self):
        self._scale = 1.0
        self.viewChanged.emit()
        self.update()

    def reset_view(self):
        self._scale = 1.0
        self._offset = QtCore.QPointF(-self.width() / 2.0, -self.height() / 2.0)
        self.viewChanged.emit()
        self.update()

    def go_to(self, block_x, block_z):
        self._ensure_offset()
        self._offset = QtCore.QPointF(
            float(block_x) - self.width() * self._scale / 2.0,
            float(block_z) - self.height() * self._scale / 2.0)
        self.viewChanged.emit()
        self.update()

    def set_scale(self, scale):
        old = self._scale
        self._scale = min(max(float(scale), MIN_SCALE), MAX_SCALE)
        if old != self._scale:
            self.viewChanged.emit()
            self.update()

    def set_show_region_grid(self, show):
        self._show_region_grid = bool(show)
        self.update()

    def set_show_chunk_grid(self, show):
        self._show_chunk_grid = bool(show)
        self.update()

    # ---------------- 坐标 ----------------
    @staticmethod
    def _is_command(modifiers):
        # Java 原版是 Meta；Windows 上 Win 键常被系统占用，额外接受 Ctrl。
        return bool(modifiers & (QtCore.Qt.MetaModifier | QtCore.Qt.ControlModifier))

    def block_at(self, pos):
        self._ensure_offset()
        return (int(math.floor(self._offset.x() + pos.x() * self._scale)),
                int(math.floor(self._offset.y() + pos.y() * self._scale)))

    def chunk_at(self, pos):
        bx, bz = self.block_at(pos)
        return bx >> 4, bz >> 4

    def region_at(self, pos):
        bx, bz = self.block_at(pos)
        return bx >> 9, bz >> 9

    def region_rect(self, region_x, region_z):
        self._ensure_offset()
        s = self._scale
        return QtCore.QRectF((region_x * REGION_BLOCKS - self._offset.x()) / s,
                             (region_z * REGION_BLOCKS - self._offset.y()) / s,
                             REGION_BLOCKS / s, REGION_BLOCKS / s)

    def _ensure_offset(self):
        if self._offset is None:
            self._offset = QtCore.QPointF(-self.width() / 2.0,
                                          -self.height() / 2.0)

    # ---------------- 贴图 ----------------
    def _tile_zoom(self):
        level = self.zoom_level()
        # 与 Java 一致：zoom >= 16 只画 32×32 的区块存在性（header-only）
        return 16 if level >= 16 else level

    def visible_regions(self):
        """当前屏幕上能看到的区域坐标 [(rx, rz), ...]。"""
        return [(rx, rz) for rz, rx in self._visible_regions()]

    def terrain_regions(self):
        """只查询当前维度实际存在的区域，不为屏幕上的每格空地访问磁盘。"""
        if self._region_index is None:
            from core.mca.region import parse_region_name
            try:
                names = os.listdir(Path(self._dim_dir) / "region") if self._dim_dir else []
                self._region_index = {c for name in names if (c := parse_region_name(name))}
            except OSError:
                self._region_index = set()
        return self._in_view(self._region_index)

    def _in_view(self, coords):
        x0, z0, x1, z1 = self._region_bounds()
        if len(coords) < (x1 - x0 + 1) * (z1 - z0 + 1):
            return {c for c in coords if x0 <= c[0] <= x1 and z0 <= c[1] <= z1}
        return {c for c in self.visible_regions() if c in coords}

    def _region_image(self, region_x, region_z):
        if not self._dim_dir:
            return None
        zoom = self._tile_zoom()
        key = (region_x, region_z, zoom, self._render_key)
        if key in self._tiles:
            image = self._tiles.pop(key)
            self._tiles[key] = image
            return image
        if self._managed_tiles:
            return None
        image = None
        try:
            from core.mca import maprender
            region_path = (Path(self._dim_dir) / "region"
                           / ("r.%d.%d.mca" % (region_x, region_z)))
            data = maprender.load_region_tile(
                maprender.cache_dir(), self._dim_dir, region_x, region_z, zoom,
                key=self._render_key, region_path=region_path)
        except Exception:
            data = None
        if data is not None:
            try:
                image = self._pixmap(data)
            except (TypeError, ValueError):
                image = None
        if image is None and self._dim_dir:
            # 缓存里还没有这个区域（从未扫描或换了 Y/模式）：请窗口去懒渲染一次
            token = (region_x, region_z, self._render_key)
            if token not in self._requested:
                self._requested.add(token)
                # 把回调绑定到地图，销毁或换维度后不再投递旧贴图请求。
                QtCore.QTimer.singleShot(
                    0, self, lambda dim=self._dim_dir:
                    self.regionNeeded.emit(region_x, region_z)
                    if dim == self._dim_dir and token in self._requested else None)
        self._cache_image(key, image)
        return image

    def _marked_image(self, region_x, region_z, bits):
        key = (region_x, region_z, int(bits))
        cached = self._marked.get(key)
        if cached is not None:
            return cached
        image = QtGui.QImage(32, 32, QtGui.QImage.Format_ARGB32)
        raw = np.frombuffer(int(bits).to_bytes(128, "little"), np.uint8)
        pixels = np.frombuffer(image.bits(), np.uint32)
        pixels[:] = np.unpackbits(raw, bitorder="little") * np.uint32(SELECT_COLOR.rgba())
        pixmap = QtGui.QPixmap.fromImage(image)
        self._marked[key] = pixmap
        if len(self._marked) > 512:
            self._marked.pop(next(iter(self._marked)), None)
        return pixmap

    # ---------------- 选区 ----------------
    def _mark(self, pos, add):
        if self._disabled or not self._editable:
            return
        if QtWidgets.QApplication.keyboardModifiers() & QtCore.Qt.ShiftModifier:
            self._first_pos = QtCore.QPointF(pos)
        if self._first_pos is None:
            self._first_pos = QtCore.QPointF(pos)
        if self._scale > CHUNK_GRID_SCALE:
            a = self.region_at(self._first_pos)
            b = self.region_at(pos)
            x1, x2 = sorted((a[0], b[0]))
            z1, z2 = sorted((a[1], b[1]))
            self.regionsMarked.emit(x1, z1, x2, z2, bool(add))
        else:
            a = self.chunk_at(self._first_pos)
            b = self.chunk_at(pos)
            x1, x2 = sorted((a[0], b[0]))
            z1, z2 = sorted((a[1], b[1]))
            self.chunksSelected.emit(x1, z1, x2, z2, bool(add))
        self.update()

    def _draw_placeholder(self, painter):
        colors = _colors(self._theme)
        painter.fillRect(self.rect(), QtGui.QColor(colors["canvas"]))
        painter.save()
        painter.translate(self.width() // 2, self.height() // 2 - 16)
        point = QtCore.QPointF
        dots = QtGui.QPen(QtGui.QColor(colors["dot"]), 2)
        dots.setCapStyle(QtCore.Qt.RoundCap)
        painter.setPen(dots)
        painter.drawPoints([point(x, y)
                            for x in range(-self.width() // 40 * 20, self.width() // 2, 20)
                            for y in range(-self.height() // 40 * 20, self.height() // 2 + 20, 20)
                            if abs(x) > 160 or y < -90 or y > 90])
        # 空地图的等轴测小岛，全部在逻辑像素中绘制，随 DPI 缩放。
        painter.setPen(QtCore.Qt.NoPen)

        def block(x, y, radius, height, top, left, right):
            a, b = point(x - radius, y), point(x, y + radius / 2)
            c, d = point(x + radius, y), point(x, y - radius / 2)
            h = point(0, height)
            for color, face in ((left, [a, b, b + h, a + h]),
                                (right, [b, c, c + h, b + h]), (top, [a, b, c, d])):
                painter.setBrush(QtGui.QColor(color))
                painter.drawPolygon(QtGui.QPolygonF(face))

        block(0, -9, 48, 16, "#c99163", "#b17b55", "#865646")
        block(0, -16, 48, 8, "#96d86c", "#60ab54", "#408453")
        block(-10, -39, 7, 23, "#f6cb8d", "#ab7049", "#814c37")
        block(-10, -51, 21, 16, "#67d99c", "#20ad86", "#168671")
        block(-10, -62, 15, 12, "#92e8ab", "#44c691", "#23997a")
        block(18, -19, 9, 7, "#e1ecea", "#aec5cd", "#7596a5")
        block(6, -11, 6, 5, "#e1ecea", "#aec5cd", "#7596a5")
        font = self.font()
        font.setBold(True)
        font.setPixelSize(18)
        painter.setFont(font)
        painter.setPen(QtGui.QColor(colors["fg"]))
        painter.drawText(-200, 42, 400, 28, QtCore.Qt.AlignCenter, tr("打开存档地图"))
        painter.setFont(self.font())
        painter.setPen(QtGui.QColor(colors["muted"]))
        painter.drawText(-self.width() // 2, 74, self.width(), 24, QtCore.Qt.AlignCenter,
                         tr(self.EMPTY_TEXT))
        painter.restore()

    def _visible_pixels(self, coord, pixmap):
        """放大后，区域有方块不代表落在视野里的部分也有方块。"""
        rect = self.region_rect(*coord)
        clip = rect.intersected(QtCore.QRectF(self.rect()))
        if clip.isEmpty():
            return False
        scale = pixmap.width() / rect.width()
        source = clip.translated(-rect.topLeft())
        bounds = QtCore.QRectF(source.x() * scale, source.y() * scale,
                               source.width() * scale, source.height() * scale).toAlignedRect()
        alpha = pixmap.toImage().convertToFormat(QtGui.QImage.Format_Alpha8)
        pixels = np.ndarray((alpha.height(), alpha.width()), dtype=np.uint8,
                            buffer=alpha.constBits(), strides=(alpha.bytesPerLine(), 1))
        return pixels[bounds.top():bounds.bottom() + 1, bounds.left():bounds.right() + 1].any()

    def add_occupancy(self, data):
        self._occupancy.update(data)
        for x, z in data:
            key = x // self.PAGE, z // self.PAGE
            self._page_keys.add(key)
            self._pages.pop(key, None)
            self._selection_pages.pop(key, None)
        self.update()

    def _overview_page(self, px, pz, selected=False):
        from core.mca.maprender import HEADER_COLOR
        cache = self._selection_pages if selected else self._pages
        key = px, pz
        if key in cache:
            cache[key] = cache.pop(key)
            return cache[key]
        n = self.PAGE
        size = 32 // self._page_step
        image = QtGui.QImage(n * size, n * size, QtGui.QImage.Format_Indexed8)
        pixels = np.frombuffer(image.bits(), np.uint8).reshape(n, size, n, size)
        coords = [(px * n + x, pz * n + z) for z in range(n) for x in range(n)]
        if selected:
            image.setColorTable([0, SELECT_COLOR.rgba()])
            regions = self._selection.regions
            packed = b"".join(regions[c].bits.to_bytes(128, "little")
                              if c in regions
                              else bytes(128) for c in coords)
            values = np.unpackbits(np.frombuffer(packed, np.uint8), bitorder="little")
            if self._selection.inverted:
                values ^= 1
        else:
            image.setColorTable([EMPTY_COLOR.rgba(), BACKGROUND_COLOR.rgba(), HEADER_COLOR])
            blocks = [self._occupancy.get(c) for c in coords]
            packed = b"".join(bits or bytes(128) for bits in blocks)
            values = np.unpackbits(np.frombuffer(packed, np.uint8))
        values = values.reshape(n, n, 32, 32)
        if self._page_step == 2:
            # 一个屏幕像素覆盖至少 2×2 个区块。四格取并集，避免孤立区块被抽样丢掉。
            rows = values[:, :, 0::2] | values[:, :, 1::2]
            values = rows[:, :, :, 0::2] | rows[:, :, :, 1::2]
        if not selected:
            if self._show_nonexistent:
                values += np.array(blocks, dtype=bool).reshape(n, n, 1, 1)
            else:
                values += 1
        pixels[:] = values.transpose(0, 2, 1, 3)
        # 常用窗口直接缓存原生 RGB，避免每次平移都让 Qt 重新转换调色板。
        # 高分辨率下保留索引色，使整屏能放进同一份 64 MiB 预算。
        if self._page_rgb:
            image = image.convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied
                                          if selected else QtGui.QImage.Format_RGB32)
        cache[key] = image
        if len(cache) > (64 << 20) // image.sizeInBytes():
            cache.pop(next(iter(cache)))
        return image

    def _draw_overview(self, painter, selected=False):
        step = 2 if self._scale >= 32 * self.devicePixelRatioF() else 1
        rgb = self.width() * self.height() * self.devicePixelRatioF()**2 <= 2600000
        if step != self._page_step or rgb != self._page_rgb:
            self._page_step = step
            self._page_rgb = rgb
            self._pages.clear()
            self._selection_pages.clear()
        n = self.PAGE
        keys = self._selection_keys if selected else self._page_keys
        inverted = selected and self._selection.inverted
        x0, z0, x1, z1 = self._region_bounds()
        for pz in range(z0 // n, z1 // n + 1):
            for px in range(x0 // n, x1 // n + 1):
                if not inverted and (px, pz) not in keys:
                    continue
                rect = self.region_rect(px * n, pz * n)
                rect.setSize(rect.size() * n)
                if inverted and (px, pz) not in keys:
                    painter.fillRect(rect, SELECT_COLOR)
                else:
                    painter.drawImage(rect, self._overview_page(px, pz, selected))

    def _draw_overlays(self, painter):
        for coord in self._in_view(self.overlay_tiles):
            tile = self.overlay_tiles[coord]
            if tile and tile[0] is not None:
                painter.drawPixmap(self.region_rect(*coord), tile[0], QtCore.QRectF(0, 0, 32, 32))
        selection = self._selection
        if selection is None:
            return
        if self._selection_keys and self._tile_zoom() == 16:
            self._draw_overview(painter, selected=True)
            return
        coords = self._in_view(selection.regions)
        if selection.inverted:
            # 反选的空白背景一次填充，排除有局部例外的区域。
            outside = QtGui.QRegion(self.rect())
            for coord in coords:
                outside -= QtGui.QRegion(self.region_rect(*coord).toRect())
            painter.save()
            painter.setClipRegion(outside)
            painter.fillRect(self.rect(), SELECT_COLOR)
            painter.restore()
        for coord in coords:
            self._draw_selection(painter, *coord, self.region_rect(*coord))

    # ---------------- 绘制 ----------------
    def draw_content(self, painter):
        self._draw_map(painter)
        if isinstance(self.parentWidget(), _ChunkCard):
            # 只补画圆角外的四个小角，地图瓦片、网格和选区仍按原始像素坐标绘制。
            rect = QtCore.QRectF(self.rect())
            corners = QtGui.QPainterPath()
            corners.addRect(rect.adjusted(-1, -1, 1, 1))
            corners.addRoundedRect(rect, 9, 9)
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.fillPath(corners, QtGui.QColor(_colors(self._theme)["card"]))

    def _draw_map(self, painter):
        self._ensure_offset()
        painter.fillRect(self.rect().adjusted(0, 0, 1, 1), QtGui.QColor(BACKGROUND_COLOR))
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, False)
        painter.setClipRect(self.rect())

        if not self._dim_dir:
            self._draw_placeholder(painter)
            return

        painter.setRenderHint(QtGui.QPainter.Antialiasing, False)
        if self._show_nonexistent:
            painter.fillRect(self.rect(), EMPTY_COLOR)
        if self._tile_zoom() == 16:
            self._draw_overview(painter)
            self._draw_overlays(painter)
            notice = ""
        else:
            notice = self._draw_terrain(painter)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, self._scale < 16)
        if self._show_chunk_grid and self._scale <= CHUNK_GRID_SCALE:
            self._draw_grid(painter, chunk_step=CHUNK_BLOCKS,
                            color=CHUNK_GRID_COLOR)
        if self._show_region_grid:
            self._draw_grid(painter, chunk_step=REGION_BLOCKS,
                            color=REGION_GRID_COLOR)
        if notice:
            box = painter.fontMetrics().boundingRect(notice).adjusted(-12, -6, 12, 6)
            box.moveCenter(QtCore.QPoint(self.width() // 2, 12 + box.height() // 2))
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(QtGui.QColor(22, 31, 43, 230))
            painter.drawRoundedRect(box, 8, 8)
            painter.setPen(QtGui.QColor("#f7fafc"))
            painter.drawText(box, QtCore.Qt.AlignCenter, notice)

    @staticmethod
    @lru_cache(maxsize=256)
    def _chunk_outline(bits):
        # 只显示文件头登记的区块范围，等真实地表返回后替换。颜色与选区分开。
        image = QtGui.QImage(bits, 32, 32, 4, QtGui.QImage.Format_Mono)
        image.setColorTable([0, 0x80597990])
        return image.convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied)

    def _draw_terrain(self, painter):
        # 先确定整屏是否为空。部分为空时不能用别的高度填补空洞。
        tiles = {coord: self._region_image(*coord) for coord in self.terrain_regions()}
        has_image = any(image is not None for image in tiles.values())
        states = set()
        if has_image and (self._render_height != 319 or self._render_layer_only
                          or self._render_caves):
            has_image = any(self._visible_pixels(coord, image)
                            for coord, image in tiles.items() if image is not None)
            if not has_image:
                states.add("empty")
        reference = {}
        for coord, image in tiles.items():
            rect = self.region_rect(*coord)
            if image is None or not has_image:
                old = self._reference.get(coord)
                state = self._tile_states.get(coord)
                states.add(state)
                if old is not None and (state == "pending" or not has_image):
                    reference[coord] = old
                    painter.setOpacity(0.68 if state == "pending" else 0.35)
                    painter.drawPixmap(rect, old, QtCore.QRectF(old.rect()))
                    painter.setOpacity(1.0)
                    states.add("reference")
                elif state == "pending" and self._occupancy.get(coord):
                    painter.drawImage(rect, self._chunk_outline(self._occupancy[coord]))
                    states.add("outline")
            else:
                reference[coord] = image
                if self._show_nonexistent and image.hasAlphaChannel():
                    painter.fillRect(rect, BACKGROUND_COLOR)
                painter.drawPixmap(rect, image, QtCore.QRectF(image.rect()))
        self._reference = reference
        self._draw_overlays(painter)
        return self._terrain_notice(states, has_image)

    def _terrain_notice(self, states, has_image):
        if "pending" in states:
            if "reference" in states:
                return trp("正在渲染 Y={0} · 淡色为上次地图", self._render_height)
            if "outline" in states:
                return tr("正在绘制地形 · 蓝灰色为已生成区块")
            return tr("正在加载地图…")
        if "failed" in states:
            return trp("Y={0} 部分区域加载失败 · 请重新预览", self._render_height)
        if "empty" in states and not has_image:
            if self._render_height == 319 and not self._render_layer_only and not self._render_caves:
                return tr("当前视野无可见方块")
            return trp("Y={0} 无可见方块 · 淡色为上次地图 · 点「地表」恢复", self._render_height)
        return ""

    def _region_bounds(self):
        self._ensure_offset()
        ox, oz = self._offset.x(), self._offset.y()
        s = self._scale
        min_rx = int(math.floor(ox / REGION_BLOCKS))
        min_rz = int(math.floor(oz / REGION_BLOCKS))
        max_rx = math.ceil((ox + self.width() * s) / REGION_BLOCKS) - 1
        max_rz = math.ceil((oz + self.height() * s) / REGION_BLOCKS) - 1
        return min_rx, min_rz, max_rx, max_rz

    def _visible_regions(self):
        min_rx, min_rz, max_rx, max_rz = self._region_bounds()
        for rz in range(min_rz, max_rz + 1):
            for rx in range(min_rx, max_rx + 1):
                yield rz, rx

    def _draw_grid(self, painter, chunk_step, color):
        self._ensure_offset()
        scale = self._scale
        step = chunk_step / scale
        if step <= 0:
            return
        pen = QtGui.QPen(QtGui.QColor(color), 1.0)
        pen.setCosmetic(True)
        painter.setPen(pen)
        start_x = (((int(self._offset.x()) // chunk_step)
                    * chunk_step) - self._offset.x()) / scale
        start_y = (((int(self._offset.y()) // chunk_step)
                    * chunk_step) - self._offset.y()) / scale
        width, height = self.width(), self.height()
        x = start_x
        while x <= width + 0.5:
            painter.drawLine(QtCore.QPointF(x, 0), QtCore.QPointF(x, height))
            x += step
        y = start_y
        while y <= height + 0.5:
            painter.drawLine(QtCore.QPointF(0, y), QtCore.QPointF(width, y))
            y += step

    def _draw_selection(self, painter, region_x, region_z, rect):
        selection = self._selection
        if selection is None:
            return
        chunk_set = selection.regions.get((region_x, region_z))
        raw = chunk_set.bits if chunk_set is not None else 0
        if selection.inverted:
            if raw == 0:
                painter.fillRect(rect, QtGui.QColor(SELECT_COLOR))
                return
            selected_bits = (~raw) & ALL_CHUNK_BITS
        else:
            if raw == ALL_CHUNK_BITS:
                painter.fillRect(rect, QtGui.QColor(SELECT_COLOR))
                return
            if raw == 0:
                return
            selected_bits = raw
        image = self._marked_image(region_x, region_z, selected_bits)
        painter.drawPixmap(rect, image, QtCore.QRectF(0, 0, 32, 32))

    # ---------------- 鼠标 ----------------
    def mousePressEvent(self, event):
        self.setFocus()
        pos = QtCore.QPointF(event.position())
        self.finish_stroke()
        self._first_pos = pos
        button = event.button()
        if button == QtCore.Qt.LeftButton and self._is_command(event.modifiers()):
            self._last_pos = QtCore.QPointF(pos)
        elif (button in (QtCore.Qt.LeftButton, QtCore.Qt.RightButton)
              and not self._disabled and self._editable):
            self._drawing = True
            self._mark(pos, button == QtCore.Qt.LeftButton)
        elif button == QtCore.Qt.MiddleButton:
            self._last_pos = QtCore.QPointF(pos)
        event.accept()

    def mouseMoveEvent(self, event):
        pos = QtCore.QPointF(event.position())
        block_x, block_z = self.block_at(pos)
        self._hover_block = (block_x, block_z)
        self.hovered.emit(block_x, block_z)

        buttons = event.buttons()
        panning = (buttons & QtCore.Qt.MiddleButton) or (
            (buttons & QtCore.Qt.LeftButton)
            and self._is_command(event.modifiers()))
        if panning:
            if self._last_pos is None:
                self._last_pos = QtCore.QPointF(pos)
            delta = pos - self._last_pos
            self._offset = QtCore.QPointF(
                self._offset.x() - delta.x() * self._scale,
                self._offset.y() - delta.y() * self._scale)
            self._last_pos = QtCore.QPointF(pos)
            self.viewChanged.emit()
            self.update()
        elif self._drawing and buttons & QtCore.Qt.LeftButton:
            self._mark(pos, True)
        elif self._drawing and buttons & QtCore.Qt.RightButton:
            self._mark(pos, False)
        event.accept()

    def mouseReleaseEvent(self, event):
        self.finish_stroke()
        event.accept()

    def leaveEvent(self, event):
        self._hover_block = None
        self.hovered.emit(-(1 << 31), -(1 << 31))
        super().leaveEvent(event)

    def wheelEvent(self, event):
        dy = event.angleDelta().y()
        if not dy:
            dy = event.angleDelta().x()
        if not dy:
            event.ignore()
            return
        jy = dy / 3.0
        factor = (1.03 + jy / 1000.0) if dy > 0 else (0.97 + jy / 1000.0)
        self._zoom_factor(factor, QtCore.QPointF(event.position()))
        event.accept()

    def _zoom_factor(self, factor, center):
        self._ensure_offset()
        old = self._scale
        new = old / factor
        new = min(max(new, MIN_SCALE), MAX_SCALE)
        if abs(new - old) < 1e-12:
            return
        self._scale = new
        self._offset = QtCore.QPointF(
            self._offset.x() + center.x() * (old - new),
            self._offset.y() + center.y() * (old - new))
        self.viewChanged.emit()
        self.update()

    # ---------------- 键盘 ----------------
    def keyPressEvent(self, event):
        key = event.key()
        mods = event.modifiers()
        if key in (QtCore.Qt.Key_Plus, QtCore.Qt.Key_Equal) and not (
                mods & QtCore.Qt.ControlModifier):
            self._zoom_factor(1.05, QtCore.QPointF(
                self.width() / 2.0, self.height() / 2.0))
            event.accept()
            return
        if key == QtCore.Qt.Key_Minus and not (
                mods & QtCore.Qt.ControlModifier):
            self._zoom_factor(0.95, QtCore.QPointF(
                self.width() / 2.0, self.height() / 2.0))
            event.accept()
            return
        if (key == QtCore.Qt.Key_0
                and mods & QtCore.Qt.ControlModifier):
            self.reset_zoom()
            event.accept()
            return
        if key in (QtCore.Qt.Key_W, QtCore.Qt.Key_A,
                   QtCore.Qt.Key_S, QtCore.Qt.Key_D,
                   QtCore.Qt.Key_Up, QtCore.Qt.Key_Left,
                   QtCore.Qt.Key_Down, QtCore.Qt.Key_Right):
            self._keys.add(key)
            if not self._key_timer.isActive():
                self._key_timer.start()
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        self._keys.discard(event.key())
        if not self._keys and self._key_timer.isActive():
            self._key_timer.stop()
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        self.finish_stroke()
        self._keys.clear()
        self._key_timer.stop()
        super().focusOutEvent(event)

    def _on_key_tick(self):
        if not self._keys:
            self._key_timer.stop()
            return
        self._ensure_offset()
        shift = bool(QtWidgets.QApplication.keyboardModifiers()
                     & QtCore.Qt.ShiftModifier)
        step = (10.0 if shift else 5.0) * self._scale
        dx = dz = 0.0
        if QtCore.Qt.Key_W in self._keys or QtCore.Qt.Key_Up in self._keys:
            dz -= step
        if QtCore.Qt.Key_S in self._keys or QtCore.Qt.Key_Down in self._keys:
            dz += step
        if QtCore.Qt.Key_A in self._keys or QtCore.Qt.Key_Left in self._keys:
            dx -= step
        if QtCore.Qt.Key_D in self._keys or QtCore.Qt.Key_Right in self._keys:
            dx += step
        if dx or dz:
            self._offset = QtCore.QPointF(self._offset.x() + dx,
                                          self._offset.y() + dz)
            self.viewChanged.emit()
            self.update()

    # ---------------- 尺寸 ----------------
    def resizeEvent(self, event):
        if self._offset is None:
            self._offset = QtCore.QPointF(-self.width() / 2.0,
                                          self.height() / 2.0 * -1.0)
        super().resizeEvent(event)
        if self._dim_dir:
            self.viewChanged.emit()


# ======================================================================
# 窗口
# ======================================================================
class _ChunkMenuBar(QtWidgets.QMenuBar):
    """先留出所有菜单的位置，再按实际字体宽度缩短署名。"""

    def resizeEvent(self, event):
        super().resizeEvent(event)
        credit = self.cornerWidget()
        actions = self.actions()
        if credit is None or not actions:
            return
        metrics = credit.fontMetrics()
        padding = credit.sizeHint().width() - metrics.horizontalAdvance(credit.text())
        available = self.width() - self.actionGeometry(actions[-1]).right() - padding - 12
        labels = (credit.accessibleName(), "MCA Selector · Querz", "Querz")
        text = next((s for s in labels if metrics.horizontalAdvance(s) <= available), "ⓘ")
        if credit.text() != text:
            credit.setText(text)
            # 仅更新按钮文字不会让 QMenuBar 重新计算右上角占用宽度。
            self.setCornerWidget(credit)


class ChunkWindow(QtWidgets.QDialog, ChunkTools):
    """区块管理窗口（非模态、单例复用；由 open_chunk_window 创建）。"""

    def __init__(self, host=None, theme=None, world_dir=None):
        super().__init__(host)
        self._host = host
        self._theme = dict(theme) if isinstance(theme, dict) and theme else theme_for(self)
        self._busy = False
        self._busy_action = ""
        self._closing = False
        self._thread = None
        self._worker = None
        self._pending = None
        self._dimensions = []          # discover_dimensions 的结果
        self._filling_dims = False     # 填 combo 时屏蔽 currentIndexChanged
        self._selection_dump = None    # 当前维度的选区（Selection.dump()）
        self._selection_count = 0
        self._selection_inverted = False
        self._scan_dim = ""            # 当前选区所属维度目录
        self._selection_obj = None     # 地图与历史共用快照，编辑时复制
        self._undo = deque(maxlen=SELECTION_HISTORY)
        self._redo = deque(maxlen=SELECTION_HISTORY)
        self._stroke_saved = False
        self._hover_block = None       # 鼠标所在方块坐标（状态栏用）
        self._import_scan = None       # 源维度扫描结果（dict，含 selection）
        self._target_expression = ""
        self._external_sources = []    # 用户通过「选择存档」加进来的外部维度条目
        self._last_payload = None
        self._loaded_world = ""        # 当前维度列表是按哪个世界目录发现的
        self._palette_options = {}     # 仅关联当前世界，源维度独立发现
        self._palette_stale = False
        self._render_height = 319      # MCA Selector renderHeight
        self._render_layer_only = False
        self._render_caves = False
        self._terrain_queue = set()    # 待懒渲染的可见区域 (rx, rz)
        self._terrain_skipped = set()  # 渲染后仍没有地形的 (rx, rz, key)，负缓存
        self._terrain_dim = ""         # 地图当前显示/需要渲染的维度（可与选区维度不同）
        self._terrain_thread = None
        self._terrain_worker = None
        self._terrain_reuse = {}
        self._terrain_pending_tiles = {}
        self._terrain_pending_results = []
        from core.mca.height_render import HeightCache
        self._height_cache = HeightCache()
        self._syncing_y = False

        self._terrain_timer = QtCore.QTimer(self)
        self._terrain_timer.setSingleShot(True)
        self._terrain_timer.setInterval(8)
        self._terrain_timer.setTimerType(QtCore.Qt.PreciseTimer)
        self._terrain_timer.timeout.connect(self._flush_terrain_queue)

        self.setWindowTitle(tr("区块管理"))
        self.setModal(False)
        fit_window(self, 980, 620, 1400, 1000)

        self._build_ui()
        self._apply_style()
        self._refresh_actions()
        self._log(tr("存档写入前会显示计划，请核对后再确认。"))
        if world_dir is None or not str(world_dir).strip():
            self.refresh_dimensions()
        else:
            self.set_world_dir(world_dir)

    # ---------------- 界面搭建 ----------------
    @staticmethod
    def _card_body(card, horizontal=False, spacing=6):
        """标题由卡片绘制，内部布局与卡片保持相同的留白。"""
        if horizontal:
            layout = QtWidgets.QHBoxLayout(card)
        else:
            layout = QtWidgets.QVBoxLayout(card)
        m = card.contentsMargins()
        layout.setContentsMargins(m.left(), m.top(), m.right(), m.bottom())
        layout.setSpacing(spacing)
        return layout

    @staticmethod
    def _row_label(text, parent, width=0):
        """行首标签：统一一个最小宽度，几条输入框的左边缘才对得齐。"""
        label = QtWidgets.QLabel(str(text), parent)
        if width:
            label.setMinimumWidth(int(width))
        return label

    def _build_render_controls(self, parent_layout):
        """地图上方的 Y 控件：与 MCA Selector 的 renderHeight/仅此层/洞穴一致。"""
        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(self._row_label(tr("Y"), self.map_card, 14))
        self.y_slider = QtWidgets.QSlider(QtCore.Qt.Horizontal, self.map_card)
        self.y_slider.setRange(-64, 319)
        self.y_slider.setValue(319)
        self.y_slider.setMinimumWidth(150)
        self.y_slider.setToolTip(tr("渲染高度：普通模式只看该 Y 及以下；仅此层/洞穴模式以它为切片"))
        row.addWidget(self.y_slider, 1)
        self.y_spin = _ChunkSpin(self.map_card)
        self.y_spin.setRange(-64, 2047)
        self.y_spin.setValue(319)
        self.y_spin.setFixedWidth(68)
        row.addWidget(self.y_spin)
        self.layer_check = QtWidgets.QCheckBox(tr("仅此层"), self.map_card)
        self.layer_check.setToolTip(tr("只画 Y 所在的一层（Java: renderLayerOnly）"))
        row.addWidget(self.layer_check)
        self.caves_check = QtWidgets.QCheckBox(tr("洞穴"), self.map_card)
        self.caves_check.setToolTip(tr("跳过表层，画第一处空气下方的方块（Java: renderCaves）"))
        row.addWidget(self.caves_check)
        self.surface_btn = _button("地表", self.map_card)
        self.surface_btn.setToolTip(tr("恢复普通模式和 Y=319，保留视角与选区"))
        self.surface_btn.clicked.connect(self._restore_surface)
        row.addWidget(self.surface_btn)
        parent_layout.addLayout(row)

        self.y_slider.valueChanged.connect(self._on_y_slider)
        self.y_slider.sliderReleased.connect(self._schedule_render_refresh)
        self.y_spin.valueChanged.connect(self._on_y_spin)
        self.layer_check.toggled.connect(self._on_render_mode_toggled)
        self.caves_check.toggled.connect(self._on_render_mode_toggled)

    def _restore_surface(self):
        self.layer_check.setChecked(False)
        self.caves_check.setChecked(False)
        self.y_spin.setValue(319)
        self._apply_render_settings()

    def _on_y_slider(self, value):
        if self._syncing_y:
            return
        self._syncing_y = True
        try:
            self.y_spin.setValue(int(value))
        finally:
            self._syncing_y = False
        self._schedule_render_refresh()

    def _on_y_spin(self, value):
        if self._syncing_y:
            return
        self._syncing_y = True
        try:
            self.y_slider.setValue(max(-64, min(319, int(value))))
        finally:
            self._syncing_y = False
        self._schedule_render_refresh()

    def _on_render_mode_toggled(self, checked=False):
        if checked:
            other = self.layer_check if self.sender() is self.caves_check else self.caves_check
            other.setChecked(False)
        self._schedule_render_refresh()

    def _schedule_render_refresh(self):
        """合并同一帧内的变化，连续拖动不推迟定时器。"""
        if not self._closing and not self._terrain_timer.isActive():
            self._terrain_timer.start()

    def _reset_terrain_requests(self):
        if self._terrain_worker is not None:
            self._terrain_worker.cancel.set()
        self._terrain_reuse.clear()
        self._terrain_pending_tiles.clear()
        self._terrain_pending_results.clear()
        self._terrain_queue.clear()
        self._terrain_skipped.clear()
        self.preview_map._view_key = None

    def _apply_render_settings(self):
        height = int(self.y_spin.value())
        layer_only = bool(self.layer_check.isChecked())
        caves = bool(self.caves_check.isChecked())
        if ((height, layer_only, caves)
                == (self._render_height, self._render_layer_only, self._render_caves)):
            return
        self._render_height = height
        self._render_layer_only = layer_only
        self._render_caves = caves
        self._reset_terrain_requests()
        self._terrain_timer.stop()
        self.preview_map.set_render_mode(height, layer_only, caves)
        dim = self._terrain_dim or self._scan_dim
        if dim:
            self.preview_map.set_dimension(dim)
            self._queue_visible_regions(dim)

    def _needs_render(self, region_x, region_z):
        """只查内存；磁盘命中、损坏和文件变化都由地形线程核实。"""
        view = self.preview_map
        key = view._render_key
        return (bool(self._terrain_dim)
                and (region_x, region_z, key) not in self._terrain_skipped
                and view._tiles.get((region_x, region_z, view._tile_zoom(), key)) is None)

    def _queue_visible_regions(self, dim_dir=None):
        if self._palette_stale:
            return
        if dim_dir is not None:
            self._terrain_dim = str(dim_dir)
        if not self._terrain_dim:
            self._terrain_dim = str(self._scan_dim or "")
        view = self.preview_map
        zoom = view._tile_zoom()
        key = (self._terrain_dim, zoom, view._region_bounds(), view._render_key)
        if key == view._view_key:
            return
        if view._view_key is not None and view._view_key[:2] != key[:2]:
            self._reset_terrain_requests()
            view._tile_states.clear()
        view._view_key = key
        if (zoom == 16 and view._region_index is not None
                and len(view._occupancy) == len(view._region_index)):
            self._terrain_queue.clear()
            return
        visible = view.terrain_regions()
        worker = self._terrain_worker
        if worker and not worker.cancel.is_set():
            if visible.isdisjoint(worker.region_coords):
                worker.cancel.set()
                self._terrain_pending_tiles.clear()
                self._terrain_pending_results.clear()
            else:
                visible.difference_update(worker.region_coords)
        if zoom == 16:
            self._terrain_queue = {c for c in visible if c not in view._occupancy}
        else:
            self._terrain_queue = {c for c in visible if self._needs_render(*c)}
            for coord in self._terrain_queue:
                view._tile_states[coord] = "pending"
        if self._terrain_queue and not self._busy and self._terrain_thread is None:
            self._schedule_render_refresh()

    def _on_region_needed(self, region_x, region_z):
        if not self._palette_stale and self._terrain_dim:
            self._queue_visible_regions()

    def _flush_terrain_queue(self):
        # 关窗后不能在 wait_all_workers 已经返回时再创建渲染线程。
        if self._closing:
            return
        # 只等待小批切层帧，旧地表大批次要及时取消。松手直接切到最终高度。
        if (self._terrain_worker is not None and self._terrain_worker.height_cache is not None
                and self.y_slider.isSliderDown()):
            return
        self._apply_render_settings()
        if (self._terrain_thread is not None or self._busy
                or not self._terrain_dim):
            return
        if not self._terrain_queue:
            return
        self._terrain_timer.stop()
        center = self.preview_map.region_at(self.preview_map.rect().center())

        def distance(coord):
            return (coord[0] - center[0]) ** 2 + (coord[1] - center[1]) ** 2

        zoom = self.preview_map._tile_zoom()
        # 切层时分小批从视野中心出图，避免大视野拖动时等待进程池。
        interactive = (self._render_height != 319 or self._render_layer_only
                       or self._render_caves)
        batch_size = 256 if zoom == 16 else (4 if interactive else 24)
        coords = sorted(self._terrain_queue, key=distance)[:batch_size]
        self._terrain_queue.difference_update(coords)
        self._terrain_reuse = self.preview_map.reusable_tiles(coords, zoom)
        worker = ChunkTerrainWorker(
            self._terrain_dim, coords,
            render_height=self._render_height,
            render_layer_only=self._render_layer_only,
            render_caves=self._render_caves, zoom=zoom,
            palette_plan=self.preview_map.palette_plan,
            height_cache=self._height_cache if interactive else None,
            reuse_stamps={c: entry[0] for c, entry in self._terrain_reuse.items()})
        thread = QtCore.QThread()                  # 无 parent，窗口关闭也能收尾
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_terrain_progress)
        worker.finished.connect(self._on_terrain_done)
        worker.failed.connect(self._on_terrain_failed)
        # quit 是线程安全的。退出时主线程可能正在 wait，不能再等它派发 quit。
        worker.finished.connect(thread.quit, QtCore.Qt.DirectConnection)
        worker.failed.connect(thread.quit, QtCore.Qt.DirectConnection)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(self._on_terrain_thread_finished)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(lambda t=thread: _forget_thread(t))
        _LIVE_THREADS.add(thread)
        self._terrain_thread, self._terrain_worker = thread, worker
        thread.start()

    def _on_terrain_progress(self, payload):
        """地表逐张显示。切高度时仍一起替换，避免两层地形交错。"""
        if not isinstance(payload, dict):
            return
        worker = self._terrain_worker
        if worker and worker.cancel.is_set():
            return
        if payload.get("reuse"):
            coord = tuple(payload["rendered"][0])
            stamp, image, ceiling = self._terrain_reuse[coord]
            payload = dict(payload, pixels=image, stamp=stamp, ceiling=ceiling)
        if worker and worker.height_cache is None and payload.get("pixels") is not None:
            for coord in payload["rendered"]:
                self.preview_map.accept_tile(tuple(coord), payload["zoom"], payload["pixels"],
                                             payload.get("stamp"), payload.get("ceiling"))
            return
        self._terrain_pending_results.append(payload)
        for coord in payload.get("rendered") or ():
            self._terrain_pending_tiles[tuple(coord)] = payload

    def _commit_terrain_pending(self):
        pending = self._terrain_pending_tiles
        results = list(self._terrain_pending_results)
        self._terrain_pending_tiles = {}
        self._terrain_pending_results = []
        for coord, tile in pending.items():
            if tile.get("pixels") is not None:
                self.preview_map.accept_tile(coord, tile["zoom"], tile["pixels"],
                                             tile.get("stamp"), tile.get("ceiling"))
            else:
                self.preview_map.refresh_region(*coord)
        return results

    def _on_terrain_done(self, payload):
        if self._terrain_worker and self._terrain_worker.cancel.is_set():
            self._terrain_pending_tiles.clear()
            self._terrain_pending_results.clear()
            return
        if isinstance(payload, dict) and payload.get("error_kind") == "SourceChangedError":
            self._palette_stale = True
            self._reset_terrain_requests()
            self.preview_map._tile_states.clear()
            message = tr("模组或资源包已变化，请刷新方块颜色或重新预览。")
            self._set_status(message, "error")
            self._log(message, "WARN")
            self.preview_map.update()
            return
        results = self._commit_terrain_pending()
        if isinstance(payload, dict) and "occupancy" in payload:
            self.preview_map.add_occupancy(payload["occupancy"])
            return
        if isinstance(payload, dict) and payload.get("ok") is False and not payload.get("error"):
            payload = dict(payload, error=payload.get("error_kind") or tr("未知错误"))
        if isinstance(payload, dict) and (payload.get("attempted") or payload.get("error")):
            results.append(payload)
        rendered = {tuple(item) for result in results
                    for item in (result.get("rendered") or ())}
        for result in results:
            key = str(result.get("key") or "")
            failed = set(map(tuple, result.get("failed_regions") or ()))
            for region_x, region_z in result.get("attempted") or ():
                coord = (region_x, region_z)
                if coord in rendered or result.get("error"):
                    continue
                if coord in failed or (result.get("failures") and "failed_regions" not in result):
                    self.preview_map.set_tile_state(coord, "failed")
                else:
                    self._terrain_skipped.add((*coord, key))
                    self.preview_map.set_tile_state(coord, "empty")
            if result.get("error"):
                # 地表图已经逐张显示，切层图也已在上面提交。只标记没有结果的区域。
                if self._terrain_worker:
                    view = self.preview_map
                    for coord in self._terrain_worker.region_coords:
                        if coord not in rendered and view._tile_states.get(coord) == "pending":
                            view.set_tile_state(coord, "failed")
                self._log(trp("地图局部渲染失败：{0}", result["error"]), "WARN")
            elif result.get("failures"):
                self._log(trp("地图局部渲染失败 {0} 次", int(result["failures"])), "WARN")
        self.preview_map.update()

    def _on_terrain_failed(self, message):
        self._on_terrain_done({"ok": False, "error": message})

    @QtCore.Slot()
    def _on_terrain_thread_finished(self):
        if self._terrain_thread is not None:
            self._terrain_thread.wait()
        self._terrain_thread = None
        self._terrain_worker = None
        self._terrain_reuse.clear()
        if self._busy_action == "clear_cache" and self._thread is None:
            if self._closing:
                self._set_busy(False)
            else:
                self._launch_pending(_ClearCacheWorker(self.preview_map.dimension()), "clear_cache")
            return
        self._apply_render_settings()
        if self._terrain_queue and not self._busy:
            self._schedule_render_refresh()

    # ---------------- 界面 ----------------
    def _build_map_tools(self, layout):
        row = QtWidgets.QHBoxLayout()
        self.undo_sel_btn = _button("撤销", self.map_card)
        self.undo_sel_btn.setToolTip(tr("撤销选区修改（地图内 Ctrl+Z），无法撤销存档写入。"))
        self.redo_sel_btn = _button("重做", self.map_card)
        self.redo_sel_btn.setToolTip(tr("重做选区修改（地图内 Ctrl+Y）"))
        self.rect_btn = _button("坐标框选", self.map_card)
        self.reset_btn = _button("回到原点", self.map_card)
        self.undo_sel_btn.clicked.connect(self.undo_selection)
        self.redo_sel_btn.clicked.connect(self.redo_selection)
        self.rect_btn.clicked.connect(self._open_rectangle)
        self.reset_btn.clicked.connect(self.preview_map.reset_view)
        for key, action in (("Ctrl+Z", self.undo_selection), ("Ctrl+Y", self.redo_selection),
                            ("Ctrl+Shift+Z", self.redo_selection)):
            shortcut = QtGui.QShortcut(QtGui.QKeySequence(key), self.preview_map)
            shortcut.setContext(QtCore.Qt.WidgetShortcut)
            shortcut.activated.connect(action)
        for button in (self.undo_sel_btn, self.redo_sel_btn, self.rect_btn, self.reset_btn):
            row.addWidget(button)
        row.addStretch()
        self.chunk_grid = QtWidgets.QCheckBox(tr("区块网格"), self.map_card)
        self.region_grid = QtWidgets.QCheckBox(tr("区域网格"), self.map_card)
        for check, setter in ((self.chunk_grid, self.preview_map.set_show_chunk_grid),
                              (self.region_grid, self.preview_map.set_show_region_grid)):
            check.setChecked(True)
            check.toggled.connect(setter)
            row.addWidget(check)
        layout.addLayout(row)

    def _open_rectangle(self):
        if self.is_busy() or not self._has_target_map():
            return
        dim = self._scan_dim
        dialog = ToolDialog(self)
        dialog.setWindowTitle(tr("坐标框选"))
        layout = QtWidgets.QVBoxLayout(dialog)
        layout.setContentsMargins(20, 20, 20, 18)
        layout.setSpacing(12)
        layout.addWidget(QtWidgets.QLabel(tr("输入区块坐标 X、Z，范围包含两个端点。"), dialog))
        grid = QtWidgets.QGridLayout()
        layout.addLayout(grid)
        center = self.preview_map.chunk_at(QtCore.QPointF(
            self.preview_map.width() / 2, self.preview_map.height() / 2))
        fields = []
        for row, name in enumerate((tr("起点"), tr("终点"))):
            grid.addWidget(QtWidgets.QLabel(name, dialog), row, 0)
            for column, axis in enumerate(("X", "Z")):
                spin = _ChunkSpin(dialog)
                spin.setRange(-1875000, 1875000)
                spin.setValue(center[column])
                spin.setPrefix(axis + "  ")
                spin.setAccessibleName(name + " " + axis)
                spin.setMinimumWidth(124)
                fields.append(spin)
                grid.addWidget(spin, row, column + 1)
        summary = DataLabel(dialog, theme=self._theme)
        layout.addWidget(summary)
        actions = QtWidgets.QHBoxLayout()
        layout.addLayout(actions)
        locate = _button("仅定位", dialog)
        cancel = _button("取消", dialog)
        subtract = _button("减选", dialog)
        add = _button("加选", dialog, "primary")
        actions.addWidget(locate)
        actions.addStretch()
        for button in (cancel, subtract, add):
            actions.addWidget(button)

        def update_count():
            x1, z1, x2, z2 = (spin.value() for spin in fields)
            valid = self._rect_fits(x1, z1, x2, z2)
            add.setEnabled(valid)
            subtract.setEnabled(valid)
            w, h = abs(x1 - x2) + 1, abs(z1 - z2) + 1
            summary.setText(trp("{0} × {1} · 共 {2} 个区块", w, h, w * h) if valid else
                            trp("单次最多框选 {0} 个区域，请缩小范围。", MAX_RECT_REGIONS))

        def apply_rect(selected):
            if self._has_target_map() and self._scan_dim == dim and not self.is_busy():
                x1, z1, x2, z2 = (spin.value() for spin in fields)
                if selected is not None:
                    self.select_rect(x1, z1, x2, z2, selected)
                self.preview_map.go_to((x1 + x2 + 1) * 8, (z1 + z2 + 1) * 8)
            dialog.accept()

        for spin in fields:
            spin.valueChanged.connect(update_count)
        update_count()
        cancel.clicked.connect(dialog.reject)
        locate.clicked.connect(lambda: apply_rect(None))
        add.clicked.connect(lambda: apply_rect(True))
        subtract.clicked.connect(lambda: apply_rect(False))
        fields[0].selectAll()
        dialog.finished.connect(dialog.deleteLater)
        dialog.open()

    def _build_ui(self):
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 10)
        root.setSpacing(8)
        # 左栏放配置与操作，右栏整列留给地图：地图高度不再被上面的卡片挤成一条。
        body = QtWidgets.QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(8)

        self.scroll = SmoothScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.scroll.setMinimumWidth(392)
        self.inner = QtWidgets.QWidget()
        self.inner.setObjectName("chunkInner")
        inner_layout = QtWidgets.QVBoxLayout(self.inner)
        inner_layout.setContentsMargins(0, 0, 6, 0)
        inner_layout.setSpacing(8)
        self.scroll.setWidget(self.inner)
        body.addWidget(self.scroll, 3)
        root.addLayout(body, 1)

        # ---- 存档与维度 ----
        self.dim_card = _ChunkCard(tr("存档与维度"), self._theme, self.inner)
        dim_layout = self._card_body(self.dim_card)

        world_row = QtWidgets.QHBoxLayout()
        world_row.setContentsMargins(0, 0, 0, 0)
        world_row.setSpacing(6)
        world_row.addWidget(self._row_label(tr("世界目录"), self.dim_card, 62))
        self.path_edit = QtWidgets.QLineEdit(self.dim_card)
        self.path_edit.setPlaceholderText(tr("选择含 region/ 的世界目录"))
        world_row.addWidget(self.path_edit, 1)
        self.browse_btn = _button("浏览", self.dim_card, "primary")
        self.browse_btn.setToolTip(tr("选择世界目录"))
        world_row.addWidget(self.browse_btn)
        dim_layout.addLayout(world_row)

        dim_row = QtWidgets.QHBoxLayout()
        dim_row.setContentsMargins(0, 0, 0, 0)
        dim_row.setSpacing(6)
        dim_row.addWidget(self._row_label(tr("维度"), self.dim_card, 62))
        self.dim_combo = QtWidgets.QComboBox(self.dim_card)
        self.dim_combo.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        dim_row.addWidget(self.dim_combo, 1)
        self.refresh_dims_btn = _button("刷新", self.dim_card)
        self.refresh_dims_btn.setToolTip(tr("重新发现这个存档里的维度"))
        dim_row.addWidget(self.refresh_dims_btn)
        dim_layout.addLayout(dim_row)

        self.dim_hint = DataLabel(self.dim_card, theme=self._theme)
        self.dim_hint.setWordWrap(True)
        dim_layout.addWidget(self.dim_hint)

        self.world_hint = DataLabel(self.dim_card, theme=self._theme)
        self.world_hint.setWordWrap(True)
        self.world_hint.hide()
        dim_layout.addWidget(self.world_hint)
        inner_layout.addWidget(self.dim_card)

        # ---- 过滤与预览 ----
        self.filter_card = _ChunkCard(tr("过滤与预览"), self._theme, self.inner)
        filter_layout = self._card_body(self.filter_card)

        expr_row = QtWidgets.QHBoxLayout()
        expr_row.setContentsMargins(0, 0, 0, 0)
        expr_row.setSpacing(6)
        expr_row.addWidget(self._row_label(tr("表达式"), self.filter_card, 62))
        self.expr_edit = QtWidgets.QLineEdit(self.filter_card)
        self.expr_edit.setPlaceholderText(tr("留空 = 只加载地形，不选中区块"))
        expr_row.addWidget(self.expr_edit, 1)
        self.preview_btn = _button("预览", self.filter_card, "primary")
        self.preview_btn.setToolTip(tr("按表达式扫描这个维度，命中数写进下方统计"))
        expr_row.addWidget(self.preview_btn)
        filter_layout.addLayout(expr_row)

        self.expr_hint = DataLabel(self.filter_card, theme=self._theme)
        self.expr_hint.setWordWrap(True)
        self.expr_hint.setText(tr("示例  InhabitedTime > 30m   ·   悬停查看语法"))
        self.expr_hint.setToolTip(tr(
            '示例：DataVersion >= 3465 · Status = full · #Entities > 0 · '
            'InhabitedTime > 30m · Palette contains "minecraft:oak_log"；'
            '运算符只认大写 AND/OR，字段与比较符之间必须有空格，名字含下划线要加双引号。'
            '空表达式 = 只加载地形，不选中任何区块（要全选用「全选」）。'))
        filter_layout.addWidget(self.expr_hint)

        self.status_label = DataLabel(self, theme=self._theme)
        self.status_label.setWordWrap(True)
        inner_layout.addWidget(self.filter_card)

        # ---- 区块分布 ----
        self.map_card = _ChunkCard(tr("区块地图"), self._theme, self)
        map_layout = self._card_body(self.map_card)
        self._build_render_controls(map_layout)
        self.preview_map = ChunkPreview(self._theme, self.map_card)
        self.preview_map._managed_tiles = True
        self._build_map_tools(map_layout)
        self._build_menu_bar(root)
        map_layout.addWidget(self.preview_map, 1)
        readout = QtWidgets.QHBoxLayout()
        self.mode_label = QtWidgets.QLabel(tr("等待预览"), self.map_card)
        self.mode_label.setObjectName("modeLabel")
        readout.addWidget(self.mode_label)
        self.map_status = DataLabel(self.map_card, theme=self._theme)
        self.map_status.setWordWrap(True)
        readout.addWidget(self.map_status, 1)
        map_layout.addLayout(readout)
        self._update_map_status()
        self.legend = QtWidgets.QLabel(
            tr("左键加选 · 右键取消 · Shift 涂刷 · 中键平移 · 滚轮缩放"), self.map_card)
        self.legend.setWordWrap(True)
        map_layout.addWidget(self.legend)
        self.legend.setToolTip(tr("缺少贴图时按同类方块估色。仍无法识别的方块显示为白色。可在「地图配色」导入采色表。"))
        self.map_card.setMinimumWidth(480)
        body.addWidget(self.map_card, 5)

        # ---- 选择 ----
        self.select_card = _ChunkCard(tr("当前选区"), self._theme, self.inner)
        select_layout = self._card_body(self.select_card)
        self.selection_label = PulseLabel(tr("还没有选区"), self.select_card)
        self.selection_label.set_theme(self._theme)
        self.selection_label.setWordWrap(True)
        selection_info = QtWidgets.QHBoxLayout()
        selection_info.addWidget(self.selection_label, 1)
        self.locate_btn = _button("定位首块", self.select_card)
        self.locate_btn.setToolTip(tr("将地图移到选区中的第一个区块。"))
        self.locate_btn.clicked.connect(self._locate_first_chunk)
        selection_info.addWidget(self.locate_btn)
        select_layout.addLayout(selection_info)
        selection_tools = QtWidgets.QHBoxLayout()
        self.select_all_btn = _button("全选", self.select_card)
        self.select_all_btn.setToolTip(tr("把该维度所有已登记区块都选上（忽略表达式）"))
        self.clear_sel_btn = _button("清空", self.select_card)
        self.load_sel_btn = _button("打开选区", self.select_card)
        self.load_sel_btn.setToolTip(tr("用 JSON 或 CSV 坐标替换当前选区，可撤销。请核对世界和维度。"))
        self.save_sel_btn = _button("保存选区", self.select_card)
        self.save_sel_btn.setToolTip(tr("仅保存区块坐标，不含地形、世界名或维度。"))
        for button in (self.select_all_btn, self.clear_sel_btn, self.load_sel_btn, self.save_sel_btn):
            selection_tools.addWidget(button)
        select_layout.addLayout(selection_tools)
        inner_layout.addWidget(self.select_card)

        # ---- 操作 ----
        self.action_card = _ChunkCard(tr("备份与写入"), self._theme, self.inner)
        action_layout = self._card_body(self.action_card)

        delete_row = QtWidgets.QHBoxLayout()
        delete_row.setContentsMargins(0, 0, 0, 0)
        delete_row.setSpacing(6)
        self.delete_btn = _button("删除选中", self.action_card, "danger")
        self.delete_btn.setToolTip(tr("删除区块无法撤销，请先备份。确认计划后才会写入。"))
        self.backup_check = QtWidgets.QCheckBox(tr("先备份"), self.action_card)
        self.backup_check.setMinimumWidth(76)
        delete_row.addWidget(self.backup_check)
        self.backup_edit = QtWidgets.QLineEdit(self.action_card)
        self.backup_edit.setPlaceholderText(tr("备份目录（不能放在世界目录里）"))
        delete_row.addWidget(self.backup_edit, 1)
        self.backup_browse_btn = _button("浏览", self.action_card)
        self.backup_browse_btn.setToolTip(tr("选择备份目录"))
        delete_row.addWidget(self.backup_browse_btn)
        action_layout.addLayout(delete_row)

        export_row = QtWidgets.QHBoxLayout()
        export_row.setContentsMargins(0, 0, 0, 0)
        export_row.setSpacing(6)
        self.export_btn = _button("导出选中", self.action_card)
        self.export_btn.setToolTip(tr("导出成一个新的维度目录（out/region、entities、poi）"))
        self.export_btn.setMinimumWidth(76)
        export_row.addWidget(self.export_btn)
        self.export_edit = QtWidgets.QLineEdit(self.action_card)
        self.export_edit.setPlaceholderText(tr("导出目标目录，建议选空目录"))
        export_row.addWidget(self.export_edit, 1)
        self.export_browse_btn = _button("浏览", self.action_card)
        self.export_browse_btn.setToolTip(tr("选择导出目录"))
        export_row.addWidget(self.export_browse_btn)
        action_layout.addLayout(export_row)

        import_row = QtWidgets.QHBoxLayout()
        import_row.setContentsMargins(0, 0, 0, 0)
        import_row.setSpacing(6)
        import_row.addWidget(self._row_label(tr("来源"), self.action_card, 76))
        self.import_src_combo = QtWidgets.QComboBox(self.action_card)
        self.import_src_combo.setMinimumWidth(80)
        self.import_src_combo.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self.import_src_combo.setToolTip(
            tr("选择本存档的维度，或点「浏览」添加外部存档。"))
        import_row.addWidget(self.import_src_combo, 1)
        self.import_src_browse_btn = _button("浏览", self.action_card)
        self.import_src_browse_btn.setToolTip(
            tr("选择已导出的维度目录，或另一个存档的世界目录"))
        import_row.addWidget(self.import_src_browse_btn)
        self.import_scan_btn = _button("扫描源", self.action_card)
        self.import_scan_btn.setToolTip(tr("按上面的表达式扫描源维度，得到要导入的区块"))
        import_row.addWidget(self.import_scan_btn)
        self.import_count_label = DataLabel("", self.action_card, theme=self._theme)
        action_layout.addLayout(import_row)

        import_row2 = QtWidgets.QHBoxLayout()
        import_row2.setContentsMargins(0, 0, 0, 0)
        import_row2.setSpacing(6)
        import_row2.addWidget(self._row_label(tr("偏移 x/y/z"), self.action_card, 76))
        self.offset_x = _ChunkSpin(self.action_card)
        self.offset_x.setRange(-30000000, 30000000)
        # 水平方向按区块，垂直方向按区段移动
        self.offset_x.setSingleStep(16)
        self.offset_x.setMinimumWidth(72)
        self.offset_x.setMaximumWidth(116)
        import_row2.addWidget(self.offset_x)
        self.offset_y = _ChunkSpin(self.action_card)
        self.offset_y.setRange(-2048, 2048)
        self.offset_y.setSingleStep(16)
        self.offset_y.setMinimumWidth(60)
        self.offset_y.setMaximumWidth(70)
        import_row2.addWidget(self.offset_y)
        self.offset_z = _ChunkSpin(self.action_card)
        self.offset_z.setRange(-30000000, 30000000)
        self.offset_z.setSingleStep(16)
        self.offset_z.setMinimumWidth(72)
        self.offset_z.setMaximumWidth(116)
        import_row2.addWidget(self.offset_z)
        for spin in (self.offset_x, self.offset_y, self.offset_z):
            spin.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
            spin.setToolTip(tr("X、Y、Z 偏移都必须是 16 的倍数。"))

        action_layout.addLayout(import_row2)

        import_row3 = QtWidgets.QHBoxLayout()
        import_row3.setContentsMargins(0, 0, 0, 0)
        import_row3.setSpacing(6)
        self.overwrite_check = QtWidgets.QCheckBox(tr("覆盖已有"), self.action_card)
        import_row3.addWidget(self.delete_btn)
        import_row3.addWidget(self.overwrite_check)
        import_row3.addWidget(self.import_count_label, 1)
        self.import_count_label.setWordWrap(True)
        self.import_btn = _button("导入", self.action_card, "primary")
        self.import_btn.setToolTip(tr("把源维度扫描到的区块导入当前维度"))
        import_row3.addWidget(self.import_btn)
        action_layout.addLayout(import_row3)
        inner_layout.addWidget(self.action_card)

        # ---- 进度条 ----
        self.progress_bar = QtWidgets.QProgressBar(self)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setMaximumHeight(8)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        root.addWidget(self.progress_bar)

        # ---- 日志 ----
        self.log_view = SmoothLogText(self)
        self.log_view.setObjectName("chunkLog")
        self.log_view.setReadOnly(True)
        self.log_view.setUndoRedoEnabled(False)
        self.log_view.setLineWrapMode(QtWidgets.QTextEdit.WidgetWidth)
        self.log_view.document().setMaximumBlockCount(MAX_LOG_LINES)
        self._log_colors = DataHighlighter(self.log_view.document(), self._theme)
        self.log_view.setMinimumHeight(68)
        self.log_view.setMaximumHeight(130)
        self.log_view.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Ignored)
        self.log_view.setPlaceholderText(tr("操作日志"))
        inner_layout.addWidget(self.log_view, 1)
        inner_layout.setAlignment(QtCore.Qt.AlignTop)

        # ---- 底栏 ----
        bar = QtWidgets.QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.addWidget(self.status_label, 1)
        self.cancel_btn = _button("取消扫描", self)
        self.cancel_btn.clicked.connect(self.cancel_scan)
        bar.addWidget(self.cancel_btn)
        self.close_btn = _button("关闭窗口", self)
        self.close_btn.clicked.connect(self.close)
        bar.addWidget(self.close_btn)
        root.addLayout(bar)

        # ---- 信号 ----
        self.browse_btn.clicked.connect(lambda _=False: self._browse_world())
        self.refresh_dims_btn.clicked.connect(lambda _=False: self.refresh_dimensions())
        self.dim_combo.currentIndexChanged.connect(lambda _=0: self._on_dim_changed())
        self.path_edit.textChanged.connect(lambda _="": self._on_world_text_changed())
        self.path_edit.returnPressed.connect(self.refresh_dimensions)
        self.preview_btn.clicked.connect(lambda _=False: self.start_scan())
        self.select_all_btn.clicked.connect(lambda _=False: self.start_scan(select_all=True))
        self.clear_sel_btn.clicked.connect(lambda _=False: self._clear_selection())
        self.load_sel_btn.clicked.connect(lambda: self._choose_selection())
        self.save_sel_btn.clicked.connect(lambda: self._choose_selection(save=True))
        self.preview_map.strokeFinished.connect(self._end_stroke)
        self.preview_map.chunksSelected.connect(
            lambda x1, z1, x2, z2, on: self._on_map_selection(
                x1, z1, x2, z2, on, unit="chunk"))
        self.preview_map.regionsMarked.connect(
            lambda x1, z1, x2, z2, on: self._on_map_selection(
                x1, z1, x2, z2, on, unit="region"))
        self.preview_map.hovered.connect(self._on_map_hover)
        self.preview_map.viewChanged.connect(self._update_map_status)
        self.preview_map.viewChanged.connect(self._on_map_view_changed)
        self.preview_map.regionNeeded.connect(self._on_region_needed)
        self.delete_btn.clicked.connect(lambda _=False: self.start_delete())
        self.export_btn.clicked.connect(lambda _=False: self.start_export())
        self.import_btn.clicked.connect(lambda _=False: self.start_import())
        self.import_scan_btn.clicked.connect(lambda _=False: self.start_import_scan())
        self.import_src_browse_btn.clicked.connect(
            lambda _=False: self._browse_import_source())
        self.backup_browse_btn.clicked.connect(
            lambda _=False: self._browse_into(self.backup_edit, tr("选择备份目录")))
        self.export_browse_btn.clicked.connect(
            lambda _=False: self._browse_into(self.export_edit, tr("选择导出目录")))
        self.backup_check.toggled.connect(lambda _=False: self._refresh_actions())
        self.backup_edit.textChanged.connect(lambda _="": self._refresh_actions())
        self.export_edit.textChanged.connect(lambda _="": self._refresh_actions())
        self.overwrite_check.toggled.connect(lambda _=False: self._refresh_actions())
        self.import_src_combo.currentIndexChanged.connect(lambda _=0: self._on_import_src_changed())
        self.expr_edit.returnPressed.connect(self.start_scan)
        self.expr_edit.textChanged.connect(self._filter_changed)

    def _build_menu_bar(self, root):
        """恢复 MCA Selector 风格的顶部菜单，并复用窗口已有操作。"""
        self.menu_bar = _ChunkMenuBar(self)
        self.menu_bar.setNativeMenuBar(False)
        self.menu_bar.setObjectName("chunkMenuBar")
        def menu(title):
            popup = MotionMenu(tr(title), self.menu_bar)
            self.menu_bar.addMenu(popup)
            return popup

        view = menu("查看")
        action = view.addAction(tr("重新加载预览"))
        action.setShortcut(QtGui.QKeySequence("F5"))
        action.triggered.connect(lambda _=False: self.start_scan())
        view.addSeparator()
        for text, widget in ((tr("区块网格"), self.chunk_grid),
                             (tr("区域网格"), self.region_grid)):
            action = view.addAction(text)
            action.setCheckable(True)
            action.setChecked(True)
            action.toggled.connect(widget.setChecked)
        view.addSeparator()
        action = view.addAction(tr("地表"))
        action.triggered.connect(lambda _=False: self._restore_surface())
        action = view.addAction(tr("重置视图"))
        action.setShortcut(QtGui.QKeySequence("Ctrl+0"))
        action.triggered.connect(lambda _=False: self.preview_map.reset_view())

        self._menu_actions = {}

        def add_action(menu, key, text, slot=None, shortcut=None, enabled=True,
                       tooltip=""):
            action = menu.addAction(text)
            self._menu_actions[key] = action
            if slot is not None:
                action.triggered.connect(lambda _=False, slot=slot: slot())
            if shortcut:
                action.setShortcut(QtGui.QKeySequence(shortcut))
            action.setEnabled(enabled)
            if tooltip:
                action.setToolTip(tooltip)
            return action

        selection = menu("选区")
        add_action(selection, "selection_clear", tr("清除"), self._clear_selection,
                   "Ctrl+L")
        add_action(selection, "selection_invert", tr("反转"), self._invert_selection,
                   "Ctrl+U")
        add_action(selection, "selection_invert_regions", tr("反转选定的区域"),
                   self._invert_selected_regions, "Ctrl+Shift+U")
        add_action(selection, "selection_copy", tr("复制区块"),
                   enabled=False, tooltip=tr("当前版本尚未接入区块剪贴板"))
        add_action(selection, "selection_paste", tr("粘贴区块"),
                   enabled=False, tooltip=tr("当前版本尚未接入区块剪贴板"))
        add_action(selection, "selection_export", tr("导出选定的区块"),
                   self.start_export, "Ctrl+Shift+E")
        add_action(selection, "selection_delete", tr("删除选定的区块"),
                   self.start_delete, "Ctrl+D")
        add_action(selection, "selection_load_csv", tr("从 .csv 导入选区"),
                   self._choose_selection, "Ctrl+I")
        add_action(selection, "selection_save_csv", tr("将选定的区块导出为 .csv"),
                   lambda: self._choose_selection(save=True, csv=True), "Ctrl+E")
        add_action(selection, "selection_image", tr("导出为图片"),
                   enabled=False, tooltip=tr("当前版本尚未接入图片导出"))
        add_action(selection, "selection_clear_cache", tr("清除缓存"),
                   self._purge_map_cache, "Ctrl+J")

        selection.addSeparator()
        add_action(selection, "selection_undo", tr("撤销"), self.undo_selection)
        add_action(selection, "selection_redo", tr("重做"), self.redo_selection)
        add_action(selection, "selection_all", tr("全选"),
                   lambda: self.start_scan(select_all=True))
        add_action(selection, "selection_rect", tr("坐标框选"), self._open_rectangle)
        add_action(selection, "selection_open", tr("打开选区"), self._choose_selection)
        add_action(selection, "selection_save", tr("保存选区"),
                   lambda: self._choose_selection(save=True))

        tools = menu("工具")
        self._build_tools(tools, add_action)

        colors = menu("地图配色")
        self._palette_info = colors.addAction(tr("预览后显示颜色来源"))
        self._palette_info.setEnabled(False)
        colors.addSeparator()
        add_action(colors, "palette_table", tr("导入采色表…"), self._choose_palette_table)
        add_action(colors, "palette_instance", tr("关联整合包…"), self._choose_palette_instance)
        colors.addSeparator()
        add_action(colors, "palette_refresh", tr("刷新方块颜色"), self._reload_palette)
        add_action(colors, "palette_auto", tr("恢复自动识别"), lambda: self._reload_palette({}))

        credit = QtWidgets.QToolButton(self.menu_bar)
        credit.setObjectName("mcaCredit")
        credit.setText(tr("基于 MCA Selector · 原作者 Querz"))
        credit.setAccessibleName(credit.text())
        credit.setToolTip(credit.text() + "\n" + tr("在 GitHub 上查看 MCA Selector 原项目（MIT 许可）"))
        credit.setCursor(QtCore.Qt.PointingHandCursor)
        credit.setFocusPolicy(QtCore.Qt.StrongFocus)
        credit.clicked.connect(lambda: QtGui.QDesktopServices.openUrl(
            QtCore.QUrl("https://github.com/Querz/mcaselector")))
        self.menu_bar.setCornerWidget(credit, QtCore.Qt.TopRightCorner)
        root.insertWidget(0, self.menu_bar)

    def _invert_selection(self):
        if self.is_busy() or not self._has_target_map() or self._selection_obj is None:
            return
        self._edit_selection(self._selection_obj.inverted_selection())

    def _invert_selected_regions(self):
        """在当前选区已有的区域内翻转位集，保持结果为有限选区。"""
        if self.is_busy() or not self._has_target_map() or self._selection_obj is None:
            return
        from core.mca import Selection
        current = self._selection_obj
        if current.inverted:
            self._set_status(tr("反选状态无法只翻转选定区域，请先使用“反转”。"), "error")
            return
        result = Selection()
        for region, chunks in current.regions.items():
            flipped = chunks.flip()
            if flipped:
                result.regions[region] = flipped
        self._edit_selection(result)

    def _choose_palette_table(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, tr("选择客户端导出的采色表"), self.current_dim_dir(),
            tr("方块采色表 (*.json)"))
        if path:
            self._reload_palette(dict(self._palette_options, table=path))

    def _choose_palette_instance(self):
        path = QtWidgets.QFileDialog.getExistingDirectory(
            self, tr("选择含 mods 或 resourcepacks 的实例目录"), self.current_dim_dir())
        if path:
            self._reload_palette(dict(self._palette_options, instance=path))

    def _reload_palette(self, options=None):
        if self.is_busy() or not self.current_dim_dir():
            return
        options = self._palette_options if options is None else options
        worker = ChunkPaletteWorker if self._has_target_map() else ChunkTerrainPreviewWorker
        self._start_worker(worker(self.current_dim_dir(), palette_options=options), "palette")

    def _on_palette_done(self, data):
        if not data.get("ok", True):
            self._on_scan_done(data, "terrain")
            return
        if data.get("cancelled") or data.get("dim_dir") != self.current_dim_dir():
            self._set_status(tr("扫描已取消"))
            return
        plan, options = data["palette_plan"], data["options"]
        if options.get("table") and not plan.table:
            self._set_status(tr("采色表无效或无法读取，已保留原配色。"), "error")
            return
        if not data["linked"]:
            self._set_status(tr("所选目录没有模组、资源包或采色表，已保留原配色。"), "error")
            return
        self._palette_options = options
        if "occupancy" in data:
            self._on_scan_done(data, "terrain")
            return
        self._reset_terrain_requests()
        self._apply_palette(plan)
        self.preview_map.invalidate_colors()
        self._queue_visible_regions(self._scan_dim)
        self._set_status(self._palette_info.text(), "ok")

    def _apply_palette(self, plan):
        self._palette_stale = False
        self.preview_map.set_palette(plan)
        if plan and plan.count:
            text = trp("客户端采色 · {0} 种方块", plan.count)
            self._log(trp("已读取采色表 {0}", plan.table))
        elif plan and plan.index.sources:
            text = trp("本地贴图 · {0} 个资源来源", len(plan.index.sources))
        else:
            text = tr("内置颜色与同类方块估色")
        self._palette_info.setText(text)
        if plan:
            for path in plan.skipped:
                self._log(trp("已跳过无法读取的采色表 {0}", path), "WARN")

    def _purge_map_cache(self):
        """只在用户主动清缓存时清理整个维度的磁盘贴图。"""
        if self.is_busy() or not self.preview_map.has_dimension():
            return
        self._reset_terrain_requests()
        if self._terrain_thread is not None:
            # 等旧渲染线程退出后再清盘，避免它把旧结果重新写回来。
            self._set_busy(True, "clear_cache")
        else:
            self._start_worker(_ClearCacheWorker(self.preview_map.dimension()), "clear_cache")

    def _clear_map_cache(self):
        if self.is_busy():
            return
        from core.mca.height_render import HeightCache
        self._height_cache = HeightCache()
        self._reset_overlay()
        self.preview_map.invalidate_tiles()
        self._reset_terrain_requests()
        self._queue_visible_regions(self.preview_map.dimension() or self._terrain_dim or self._scan_dim)
        self._set_status(tr("已清除当前地图缓存，正在重新加载可见区域。"), "ok")

    # ---------------- 对外 ----------------
    def set_world_dir(self, path):
        """填世界目录；None = 不改；_busy 时忽略（避免 A 的结果渲染到 B 的路径下）。"""
        if path is None or self._busy:
            return
        text = str(path).strip()
        if text == self.path_edit.text().strip():
            return
        self.path_edit.setText(text)
        self.refresh_dimensions()

    def set_theme(self, theme):
        """主界面切主题时调用；幂等。"""
        if not isinstance(theme, dict) or not theme:
            return
        self._theme = dict(theme)
        self._apply_style()
        for label in self.findChildren(DataLabel):
            label.set_theme(self._theme)
        self._log_colors.set_theme(self._theme)
        for widget in self.findChildren(look.SectionFrame):
            widget.set_theme(self._theme)
        self.preview_map.set_theme(self._theme)
        self._sync_card_margins()

    def _sync_card_margins(self):
        """字体变化会重算 SectionFrame 的 contentsMargins，卡片布局要跟着走一遍。"""
        for card in (self.dim_card, self.filter_card, self.select_card,
                     self.action_card, self.map_card):
            layout = card.layout()
            if layout is None:
                continue
            m = card.contentsMargins()
            layout.setContentsMargins(m.left(), m.top(), m.right(), m.bottom())

    def is_busy(self) -> bool:
        if self._busy:
            return True
        try:
            return self._thread is not None and bool(self._thread.isRunning())
        except RuntimeError:
            return False

    def is_analysing(self) -> bool:
        """主窗口 busy_task_name 用；和 is_busy 等价。"""
        return self.is_busy()

    def is_writing(self) -> bool:
        """这些任务可能正在发布区域文件，退出时不能走强制终止路径。"""
        return self._busy and self._busy_action in ("delete", "export", "import", "edit_apply")

    def wait_for_worker(self, ms=10000) -> bool:
        thread = self._thread
        if thread is None:
            return True
        try:
            return bool(thread.wait(int(ms)))
        except RuntimeError:
            return True

    def cancel_scan(self):
        """给正在跑的扫描发取消信号；后台线程在下一个区块/区域边界停下。"""
        worker = self._worker
        event = getattr(worker, "cancel", None)
        if event is not None:
            try:
                event.set()
            except Exception:
                pass

    def wait_all_workers(self, ms=3000) -> bool:
        current = self._thread
        ok = self.wait_for_worker(ms)
        for thread in list(_LIVE_THREADS):
            if thread is current:          # 上面已经等过，别等第二遍
                continue
            try:
                thread.wait(int(ms))
                running = thread.isRunning()
            except RuntimeError:           # 底层 QThread 已经 deleteLater 掉了
                _LIVE_THREADS.discard(thread)
                continue
            if not running:
                _LIVE_THREADS.discard(thread)
        for thread in list(_LIVE_THREADS):
            try:
                if thread.isRunning():
                    return False
            except RuntimeError:
                _LIVE_THREADS.discard(thread)
        return ok

    def current_dim_dir(self) -> str:
        data = self.dim_combo.currentData() if self.dim_combo.currentIndex() >= 0 else None
        return str(data.get("dim_dir") or "") if isinstance(data, dict) else ""

    def selection_dump(self):
        return self._selection_dump

    def refresh_dimensions(self, preserve=True):
        """重新发现维度（只做廉价统计，不打开区域文件、不自动扫描）。"""
        text = self.path_edit.text().strip()
        self._loaded_world = text
        keep = self.current_dim_dir() if preserve else ""
        if not text:
            self._reset_dimensions()
            self._show_world_hint(tr("选择世界后会自动列出可用维度。"))
            return
        try:
            is_dir = Path(text).is_dir()
        except OSError:
            is_dir = False
        if not is_dir:
            self._reset_dimensions()
            self._show_world_hint(trp("世界目录不存在：{0}", text))
            return
        entries = discover_dimensions(text)
        self._dimensions = list(entries or ())
        if not entries:
            self._reset_dimensions()
            self._show_world_hint(tr("这个目录里没找到 region/、entities/ 或 poi/，请选存档里世界的那一层"))
            return
        self.world_hint.hide()
        self.dim_hint.show()
        self._fill_dimensions(entries, keep)

    # ---------------- 样式 ----------------
    def _apply_style(self):
        c = _colors(self._theme)
        c.update(number=ink(self._theme, "number"), identifier=ink(self._theme, "id"),
                 path=ink(self._theme, "path"))
        self.setProperty("chunkAccent", c["accent"])
        for popup in self.menu_bar.findChildren(MotionMenu):
            popup.setProperty("chunkAccent", c["accent"])
        self.setStyleSheet("""
            QDialog { background: %(bg)s; }
            QMenuBar, QMenu, QTableWidget, QHeaderView::section {
                background: %(field)s; color: %(fg)s; gridline-color: %(edge)s;
            }
            QMenuBar { border: 1px solid %(edge)s; border-radius: 9px; padding: 2px 4px; }
            QMenuBar::item { background: transparent; padding: 3px 8px; border-radius: 6px; }
            QToolButton#mcaCredit {
                background: transparent; color: %(muted)s; border: none;
                border-radius: 6px; padding: 2px 8px;
            }
            QToolButton#mcaCredit:hover, QToolButton#mcaCredit:focus {
                background: %(tint)s; color: %(accent)s;
            }
            QTableWidget { border: 1px solid %(edge)s; border-radius: 10px; padding: 5px; }
            QMenu { border: 1px solid %(edge)s; padding: 3px; }
            QMenu::item { padding: 5px 12px; }
            QMenu::separator { height: 1px; background: %(edge)s; margin: 3px 5px; }
            QMenu::item:disabled { color: %(disabled)s; }
            QMenu::item:selected:enabled { background: transparent; }
            QMenuBar::item:selected { background: %(hover)s; }
            QLabel, QCheckBox { color: %(fg)s; background: transparent; }
            QLabel#modeLabel {
                background: %(tint)s; color: %(accent)s; font-weight: bold;
                border-radius: 6px; padding: 4px 9px;
            }
            QScrollArea, QWidget#chunkInner { background: transparent; }
            QComboBox, QSpinBox, QLineEdit, QTextEdit#chunkLog {
                background: %(field)s; color: %(fg)s; selection-background-color: #237e81;
                border: 1px solid %(edge)s; border-radius: 6px; padding: 0 6px; min-height: 26px;
            }
            QLineEdit:enabled { color: %(path)s; }
            QComboBox:enabled { color: %(identifier)s; }
            QSpinBox:enabled, QSpinBox QLineEdit:enabled { color: %(number)s; }
            QComboBox:focus, QSpinBox:focus, QLineEdit:focus { border-color: %(accent)s; }
            QSpinBox::up-button, QSpinBox::down-button { border: none; width: 16px; }
            QCheckBox::indicator { width: 12px; height: 12px; }
            QCheckBox::indicator:unchecked { border: 1px solid %(muted)s; border-radius: 4px; }
            QCheckBox::indicator:unchecked:hover { border-color: %(accent)s; }
            QComboBox QAbstractItemView { background: %(field)s; color: %(fg)s; }
            QTextEdit#chunkLog { color: %(muted)s; padding: 6px; }
            QLineEdit:disabled, QCheckBox:disabled, QSpinBox:disabled, QComboBox:disabled {
                color: %(disabled)s;
            }
            QPushButton {
                background: %(button)s; color: %(fg)s; border: 1px solid %(edge)s;
                border-radius: 7px; padding: 4px 10px; min-height: 18px;
            }
            QPushButton[kind="primary"] { background: #087967; border-color: #087967; color: white; }
            QPushButton[kind="danger"] { color: %(danger)s; background: %(warn)s; border-color: %(warn)s; }
            QPushButton:hover { border-color: %(accent)s; background: %(hover)s; }
            QPushButton[kind="primary"]:hover { background: #096855; }
            QPushButton[kind="danger"]:hover { background: #b8313e; border-color: #b8313e; color: white; }
            QPushButton:focus { border-color: %(accent)s; }
            QPushButton:pressed { padding: 5px 10px 3px; }
            QPushButton:disabled { background: %(field)s; color: %(disabled)s; border-color: %(edge)s; }
            QSlider:horizontal { min-height: 20px; }
            QSlider::groove:horizontal { height: 4px; border-radius: 2px; background: %(edge)s; }
            QSlider::sub-page:horizontal { background: %(accent)s; border-radius: 2px; }
            QSlider::handle:horizontal { background: %(accent)s; width: 14px; border-radius: 7px; margin: -5px 0; }
            QScrollBar:vertical { background: transparent; width: 8px; margin: 0; }
            QScrollBar::handle:vertical { background: %(edge)s; min-height: 32px; border-radius: 4px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
            QProgressBar { background: %(edge)s; border: none; border-radius: 3px; }
            QProgressBar::chunk { background: %(accent)s; border-radius: 3px; }
        """ % c)
        self._restyle_labels()

    def _restyle_labels(self):
        c = _colors(self._theme)
        for label in (self.dim_hint, self.expr_hint, self.world_hint, self.legend,
                      self.import_count_label, self.map_status):
            label.setStyleSheet("color: %s;" % c["muted"])
        self.selection_label.setStyleSheet("font-weight: bold;")
        self.expr_edit.setStyleSheet("QLineEdit:enabled { color: %s; }" % ink(self._theme, "key"))
        self._set_status(self.status_label.text(), getattr(self, "_status_kind", None))

    # ---------------- 维度列表 ----------------
    def _reset_dimensions(self):
        self._dimensions = []
        self._fill_dimensions([], "")
        self._clear_selection(silent=True, keep_map=False)
        self._import_scan = None
        self.import_count_label.setText("")
        self._refresh_actions()

    def _show_world_hint(self, text):
        self.world_hint.setText(str(text))
        self.world_hint.show()
        self.dim_hint.hide()
        self._refresh_actions()

    def _fill_dimensions(self, entries, keep_dim):
        keep_source = self._import_source_dir()
        self._filling_dims = True
        try:
            self.dim_combo.clear()
            for entry in entries:
                self.dim_combo.addItem(self._dim_label(entry), entry)
            self.import_src_combo.clear()
            for entry in entries:
                self.import_src_combo.addItem(self._dim_label(entry), entry)
            # 外部导入来源跨刷新保留：刷新目标世界时不能把用户选好的存档悄悄丢掉
            for entry in self._external_sources:
                wanted = str(entry.get("dim_dir") or "")
                if any(_same_path(str(item.get("dim_dir") or ""), wanted)
                       for item in entries):
                    continue
                self.import_src_combo.addItem(self._dim_label(entry), entry)
            index = self._index_of_dim(keep_dim)
            if self.dim_combo.count():
                self.dim_combo.setCurrentIndex(index if index >= 0 else 0)
            target = self.current_dim_dir()
            source_index = -1
            if keep_source and not _same_path(keep_source, target):
                for position in range(self.import_src_combo.count()):
                    data = self.import_src_combo.itemData(position)
                    if (isinstance(data, dict)
                            and _same_path(str(data.get("dim_dir") or ""), keep_source)):
                        source_index = position
                        break
            if source_index < 0:
                # 默认挑一个和当前目标不同的源；只有一个维度就选它（按钮自己会灰）
                for position in range(self.import_src_combo.count()):
                    data = self.import_src_combo.itemData(position)
                    if (isinstance(data, dict)
                            and not _same_path(str(data.get("dim_dir") or ""), target)):
                        source_index = position
                        break
            if self.import_src_combo.count() and source_index < 0:
                source_index = 0
            if source_index >= 0:
                self.import_src_combo.setCurrentIndex(source_index)
        finally:
            self._filling_dims = False
        self._on_dim_changed()

    def _dim_label(self, entry):
        if not isinstance(entry, dict):
            return ""
        label = tr(str(entry.get("label") or ""))
        if entry.get("external_world"):
            label = str(entry["external_world"]) + " · " + label
        if entry.get("has_region"):
            return label + trp("（{0} 个区域文件）", int(entry.get("region_files") or 0))
        return label + tr("（无 region/，扫描结果为 0）")

    def _index_of_dim(self, dim_dir):
        if not dim_dir:
            return -1
        for position, entry in enumerate(self._dimensions):
            if _same_path(entry.get("dim_dir") or "", dim_dir):
                return position
        return -1

    def _dim_label_for_dir(self, dim_dir):
        index = self._index_of_dim(dim_dir)
        if index >= 0:
            return self._dim_label(self._dimensions[index])
        return str(dim_dir or "")

    def _current_dim_label(self):
        data = self.dim_combo.currentData() if self.dim_combo.currentIndex() >= 0 else None
        return self._dim_label(data) if isinstance(data, dict) else ""

    def _import_source_dir(self):
        data = (self.import_src_combo.currentData()
                if self.import_src_combo.currentIndex() >= 0 else None)
        return str(data.get("dim_dir") or "") if isinstance(data, dict) else ""

    def _import_source_label(self):
        data = (self.import_src_combo.currentData()
                if self.import_src_combo.currentIndex() >= 0 else None)
        return self._dim_label(data) if isinstance(data, dict) else ""

    def _on_dim_changed(self):
        if self._filling_dims:
            return
        self.import_src_combo.setToolTip(self._import_source_dir())
        data = self.dim_combo.currentData() if self.dim_combo.currentIndex() >= 0 else None
        entry = data if isinstance(data, dict) else None
        if entry is None:
            self.dim_hint.setText(tr("还没有可用的维度"))
        else:
            label = tr(str(entry.get("label") or ""))
            count = int(entry.get("region_files") or 0)
            if entry.get("has_region"):
                text = trp("当前维度：{0} · region 下 {1} 个区域文件", label, count)
            else:
                text = trp("当前维度：{0} · 没有 region/ 目录，扫描结果为 0", label)
            extra = [name for name in ("entities", "poi") if entry.get("has_" + name)]
            if extra:
                text += trp(" · 另有 {0}", " / ".join(extra))
            self.dim_hint.setText(text)
        dim_dir = self.current_dim_dir()
        if ((self._scan_dim and (not dim_dir or not _same_path(self._scan_dim, dim_dir)))
                or (not self._scan_dim and self.preview_map.has_dimension())):
            self._clear_selection(silent=True, keep_map=False)
        if self._import_scan is not None:
            self._import_scan = None
            self.import_count_label.setText("")
        self._refresh_actions()

    def _on_import_src_changed(self):
        if self._filling_dims:
            return
        self.import_src_combo.setToolTip(self._import_source_dir())
        self._invalidate_import_scan()
        self._refresh_actions()

    def _filter_changed(self):
        self._invalidate_import_scan()
        if self._has_target_map() and self._has_selection():
            if self.expr_edit.text().strip() != self._target_expression:
                self._set_status(tr("筛选条件已改变，地图仍保留原选区。请重新预览。"), "warn")
            else:
                self._set_status(self.selection_label.text())

    def _invalidate_import_scan(self):
        if self._import_scan is None:
            return
        # 换源后也移走旧的只读地图，避免把之前的高亮误认为新来源。
        if not self._scan_dim and self.preview_map.has_dimension():
            self._clear_selection(silent=True, keep_map=False)
        self._import_scan = None
        self.import_count_label.setText("")
        self._set_status(tr("请重新扫描来源以更新导入选区。"))
        self._refresh_actions()

    def _on_world_text_changed(self):
        text = self.path_edit.text().strip()
        if text != self._loaded_world:
            # 路径改了但还没重新发现维度：旧维度条目立刻作废，
            # 否则删除 / 导出会按上一个存档的维度执行。
            self._loaded_world = text
            self._palette_options = {}
            self._reset_dimensions()
            if text:
                self._show_world_hint(tr("世界目录已修改，按回车或点「刷新」重新发现维度"))
            else:
                self._show_world_hint(tr("选择世界后会自动列出可用维度。"))
        self._refresh_actions()

    # ---------------- 选择状态 ----------------
    def _has_selection(self) -> bool:
        return (bool(self._selection_dump) and self._selection_count > 0
                and not self._selection_inverted)

    def _has_delete_selection(self) -> bool:
        return (self._has_target_map() and bool(self._selection_dump)
                and (self._selection_inverted or self._selection_count > 0))

    def _has_target_map(self):
        return (bool(self._scan_dim) and self._selection_obj is not None
                and self.preview_map.dimension() == self._scan_dim
                and self.current_dim_dir() == self._scan_dim)

    def _reset_history(self):
        self.preview_map.finish_stroke()
        self._undo.clear()
        self._redo.clear()

    def _clear_selection(self, silent=False, keep_map=True):
        if keep_map:
            if self.is_busy() or not self._has_target_map():
                return
            from core.mca import Selection
            self._edit_selection(Selection())
        else:
            self._reset_history()
            self._scan_dim = self._terrain_dim = ""
            self._reset_terrain_requests()
            self._hover_block = None
            self.preview_map.clear()
            self._palette_info.setText(tr("预览后显示颜色来源"))
            self._reset_overlay()
            self._show_selection(None)
        if not silent:
            self._log(tr("已清空选区"))

    def _show_selection(self, selection):
        self._selection_obj = selection
        self._selection_inverted = selection is not None and selection.inverted
        self._selection_count = 0 if selection is None or selection.inverted else selection.count()
        self._selection_dump = (selection.dump() if self._selection_count or self._selection_inverted
                                else None)
        if self._selection_inverted:
            text = trp("已选 ∞（反选，{0}）", self._dim_label_for_dir(self._scan_dim))
        elif self._selection_count:
            text = trp("已选 {0} 个区块", self._selection_count)
        else:
            text = tr("还没有选区")
        self.selection_label.setText(text)
        self.preview_map.set_selection_obj(selection)
        self._update_map_status()
        self._set_status(tr("选区可以撤销，存档写入前请先备份。"))
        self._refresh_actions()

    def _edit_selection(self, selection):
        old = self._selection_obj
        if old.inverted == selection.inverted and old.regions == selection.regions:
            return False
        # 拖动时每次移动都更新地图，但只在第一笔真实变化前保留快照。
        if not self._stroke_saved:
            self._undo.append(old)
            self._redo.clear()
            self._stroke_saved = self.preview_map.is_drawing()
        self._show_selection(selection)
        if not self._stroke_saved:
            self.selection_label.pulse()
        return True

    def _end_stroke(self):
        if self._stroke_saved:
            self.selection_label.pulse()
        self._stroke_saved = False

    def _step_history(self, source, target):
        if self.is_busy() or not self._has_target_map() or not source:
            return
        self.preview_map.finish_stroke()
        target.append(self._selection_obj)
        self._show_selection(source.pop())
        self.selection_label.pulse()

    def undo_selection(self):
        self._step_history(self._undo, self._redo)

    def redo_selection(self):
        self._step_history(self._redo, self._undo)

    @staticmethod
    def _rect_fits(x1, z1, x2, z2):
        width = abs(x2 // 32 - x1 // 32) + 1
        depth = abs(z2 // 32 - z1 // 32) + 1
        return width * depth <= MAX_RECT_REGIONS

    def select_rect(self, x1, z1, x2, z2, selected=True):
        """以区块为单位，含两个端点。不会创建或写入区域文件。"""
        if self.is_busy() or not self._has_target_map():
            return False
        if not self._rect_fits(x1, z1, x2, z2):
            self._set_status(trp("单次最多框选 {0} 个区域，请缩小范围。", MAX_RECT_REGIONS), "error")
            return False
        selection = self._selection_obj.copy()
        selection.select_area(x1, z1, x2, z2, selected)
        return self._edit_selection(selection)

    def _on_map_selection(self, x1, z1, x2, z2, selected, unit="chunk"):
        if unit == "region":
            x1, x2 = sorted((x1, x2))
            z1, z2 = sorted((z1, z2))
            x1, z1, x2, z2 = x1 * 32, z1 * 32, x2 * 32 + 31, z2 * 32 + 31
        self.select_rect(x1, z1, x2, z2, selected)

    def _locate_first_chunk(self):
        if self.is_busy() or not self._has_target_map() or not self._has_selection():
            return
        cx, cz = next(iter(self._selection_obj))
        if max(abs(cx), abs(cz)) > 1875000:
            self._set_status(tr("首个区块超出地图定位范围。"), "error")
            return
        if self.preview_map.scale() > 1:
            self.preview_map.set_scale(1)
        self.preview_map.go_to(cx * CHUNK_BLOCKS + 8, cz * CHUNK_BLOCKS + 8)
        self.preview_map.setFocus()

    def _choose_selection(self, save=False, csv=False):
        if self.is_busy() or not self._has_target_map():
            return
        if save:
            filters = ("MCA Selector (*.csv);;JSON (*.json)" if csv
                       else "JSON (*.json);;MCA Selector (*.csv)")
            name, kind = QtWidgets.QFileDialog.getSaveFileName(
                self, tr("保存选区"), "selection", filters)
            if name and not Path(name).suffix:
                name += ".csv" if "*.csv" in kind or (not kind and csv) else ".json"
                if Path(name).exists() and QtWidgets.QMessageBox.question(
                        self, tr("保存选区"), trp("替换已有选区文件 {0}？", name),
                        QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                        QtWidgets.QMessageBox.No) != QtWidgets.QMessageBox.Yes:
                    return
            if name:
                self.save_selection_file(name)
        else:
            name, _ = QtWidgets.QFileDialog.getOpenFileName(
                self, tr("打开选区"), "", tr("选区文件 (*.json *.csv)"))
            if name:
                self.load_selection_file(name)

    def save_selection_file(self, path):
        if not self.is_busy() and self._has_target_map() and self._has_selection():
            self._start_worker(_SelectionFileWorker(self._scan_dim, path, self._selection_dump),
                               "save_selection")

    def load_selection_file(self, path):
        if not self.is_busy() and self._has_target_map():
            self._start_worker(_SelectionFileWorker(self._scan_dim, path), "load_selection")

    def _on_selection_file_done(self, data):
        if data["dim_dir"] != self._scan_dim or not self._has_target_map():
            return
        if "selection" in data:
            from core.mca import Selection
            if self._edit_selection(Selection.load(data["selection"])):
                text = trp("已载入 {0} 个区块坐标，可撤销。", self._selection_count)
            else:
                text = tr("文件与当前选区相同，未做修改。")
        else:
            text = trp("已保存 {0} 个区块坐标。", self._selection_count)
        self._set_status(text, "ok")
        self._log(text + " " + data["path"])

    def _on_map_view_changed(self):
        # 缩放/平移后新露出来的区域，缓存里可能还没有：排进懒渲染队列
        if self.preview_map.has_dimension():
            self._queue_visible_regions(self.preview_map.dimension())

    def _on_map_hover(self, block_x, block_z):
        if block_x < -(1 << 30):
            self._hover_block = None
        else:
            self._hover_block = (int(block_x), int(block_z))
        if self._metric:
            self._show_overlay_label()
        self._update_map_status()

    def _update_map_status(self):
        if not hasattr(self, "map_status"):
            return
        if not self.preview_map.has_dimension() or self._hover_block is None:
            coords = tr("方块: -, - · 区块: -, - · 区域: -, -")
        else:
            bx, bz = self._hover_block
            coords = trp("方块: {0}, {1} · 区块: {2}, {3} · 区域: {4}, {5}",
                         bx, bz, bx >> 4, bz >> 4, bx >> 9, bz >> 9)
        if self._scan_dim:
            chosen = "∞" if self._selection_inverted else str(self._selection_count)
            mode = tr("整区域选择") if self.preview_map.scale() > CHUNK_GRID_SCALE else tr("区块选择")
        else:
            chosen = str(self.preview_map.selection_count())
            mode = tr("来源只读") if self.preview_map.has_dimension() else tr("等待预览")
        self.mode_label.setText(mode)
        self.map_status.setText(
            trp("{0} · 比例: {1:.2f} · 已选: {2}",
                coords, self.preview_map.scale(), chosen))

    # ---------------- 按钮状态 ----------------
    def _refresh_actions(self):
        # 不只信 _busy：任务回包到线程真正结束之间 _busy 已经 False，
        # 这期间按钮必须还灰着，否则会点出第二个 worker（_start_worker 抛「已有任务在跑」）。
        busy = self.is_busy()
        world_text = self.path_edit.text().strip()
        try:
            has_world = bool(world_text) and Path(world_text).is_dir()
        except OSError:
            has_world = False
        has_dim = bool(self.current_dim_dir())
        has_sel = self._has_selection()

        self.browse_btn.setEnabled(not busy)
        self.dim_combo.setEnabled(not busy)
        self.refresh_dims_btn.setEnabled(not busy and has_world)
        self.preview_btn.setEnabled(not busy and has_dim)
        self.select_all_btn.setEnabled(not busy and has_dim)
        editable = not busy and self._has_target_map()
        self.preview_map.set_editable(editable)
        for key in ("palette_table", "palette_instance", "palette_refresh", "palette_auto"):
            self._menu_actions[key].setEnabled(not busy and has_dim and (
                editable or not self.preview_map.has_dimension()))
        self.clear_sel_btn.setEnabled(editable and self._selection_dump is not None)
        self.undo_sel_btn.setEnabled(editable and bool(self._undo))
        self.redo_sel_btn.setEnabled(editable and bool(self._redo))
        self.rect_btn.setEnabled(editable)
        self.load_sel_btn.setEnabled(editable)
        self.save_sel_btn.setEnabled(editable and has_sel)
        self.locate_btn.setEnabled(editable and has_sel)
        self.reset_btn.setEnabled(self.preview_map.has_dimension())
        self.import_src_browse_btn.setEnabled(not busy)
        self.progress_bar.setVisible(busy)
        self.cancel_btn.setVisible(self._busy and self._busy_action in (
            "preview", "terrain", "palette", "select_all", "import_scan", "edit_preview", "sum"))
        self.delete_btn.setEnabled(not busy and self._has_delete_selection())
        self.backup_check.setEnabled(not busy)
        self.backup_edit.setEnabled(not busy and self.backup_check.isChecked())
        self.backup_browse_btn.setEnabled(not busy and self.backup_check.isChecked())
        self.export_btn.setEnabled(
            editable and has_sel and bool(self.export_edit.text().strip()))
        self.export_edit.setEnabled(not busy)
        self.export_browse_btn.setEnabled(not busy)
        self.import_src_combo.setEnabled(not busy)
        source = self._import_source_dir()
        self.import_scan_btn.setEnabled(
            not busy and bool(source) and not _same_path(source, self.current_dim_dir()))
        imported = int((self._import_scan or {}).get("count") or 0)
        self.import_btn.setEnabled(
            not busy and bool(self._import_scan) and imported > 0)
        for spin in (self.offset_x, self.offset_y, self.offset_z):
            spin.setEnabled(not busy)
        self.overwrite_check.setEnabled(not busy)
        self.path_edit.setReadOnly(busy)
        self.expr_edit.setReadOnly(busy)
        for name, button in (("clear", self.clear_sel_btn), ("undo", self.undo_sel_btn),
                             ("redo", self.redo_sel_btn), ("all", self.select_all_btn),
                             ("export", self.export_btn), ("delete", self.delete_btn),
                             ("load_csv", self.load_sel_btn), ("save_csv", self.save_sel_btn),
                             ("open", self.load_sel_btn), ("save", self.save_sel_btn),
                             ("rect", self.rect_btn)):
            self._menu_actions["selection_" + name].setEnabled(button.isEnabled())
        self._menu_actions["selection_invert"].setEnabled(editable)
        self._menu_actions["selection_invert_regions"].setEnabled(editable and has_sel)
        self._menu_actions["selection_clear_cache"].setEnabled(not busy and self.preview_map.has_dimension())
        self._refresh_tools(not busy and has_dim, editable, has_sel)
        self._restore_button_labels()

    def _restore_button_labels(self):
        busy = bool(self._busy)
        action = str(self._busy_action or "")
        scanning = busy and action in ("preview", "terrain", "select_all", "import_scan")
        self.preview_btn.setText(tr("扫描中…") if scanning else tr("预览"))
        self.delete_btn.setText(
            tr("删除中…") if busy and action in ("delete_plan", "delete") else tr("删除选中"))
        self.export_btn.setText(
            tr("导出中…") if busy and action in ("export_plan", "export") else tr("导出选中"))
        self.import_btn.setText(
            tr("导入中…") if busy and action in ("import_plan", "import") else tr("导入"))

    def _set_busy(self, busy, action=""):
        self._busy = bool(busy)
        self._busy_action = str(action or "") if busy else ""
        if busy:
            self.progress_bar.setRange(0, 0)
        else:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(0)
            self._schedule_overlay()
            if self._terrain_queue and self._terrain_thread is None:
                self._schedule_render_refresh()
        self._refresh_actions()
        if busy:
            self._set_status(tr(_PHASE_TEXT.get(action, "正在处理…")))

    # ---------------- 状态与日志 ----------------
    def _set_status(self, text, kind=None):
        self.status_label.setText(str(text))
        self._status_kind = kind
        c = _colors(self._theme)
        color = {"error": ink(self._theme, "bad"), "ok": ink(self._theme, "good"),
                 "warn": ink(self._theme, "warn")}.get(kind, c["muted"])
        self.status_label.setStyleSheet("color: %s;" % color)

    def _log(self, message, level="INFO"):
        text = str(message)
        if str(level).upper() != "INFO":
            text = "%s %s" % (str(level).upper(), text)
        self.log_view.append_plain_line("[%s] %s" % (time.strftime("%H:%M:%S"), text))
        host = self._host
        fn = getattr(host, "log", None)
        try:
            if callable(fn):
                fn(text, level)
        except Exception:
            pass

    def _action_name(self, action):
        return tr(_ACTION_NAMES.get(str(action), "操作"))

    # ---------------- 浏览 ----------------
    def _browse_world(self):
        start = self.path_edit.text().strip() or str(Path.home())
        path = QtWidgets.QFileDialog.getExistingDirectory(self, tr("选择世界目录"), start)
        if path:
            self.path_edit.setText(path)
            self.refresh_dimensions()

    def _browse_into(self, edit, title):
        start = edit.text().strip() or str(Path.home())
        path = QtWidgets.QFileDialog.getExistingDirectory(self, title, start)
        if path:
            edit.setText(path)

    def _browse_import_source(self):
        start = (self._import_source_dir() or self.path_edit.text().strip()
                 or str(Path.home()))
        path = QtWidgets.QFileDialog.getExistingDirectory(
            self, tr("选择要导入的存档或维度目录"), start)
        if path and self.add_import_source(path):
            # 选完直接扫一遍源维度：让用户立刻看到「有多少区块可导入」，
            # 而不是只多一个下拉项、看起来什么都没发生。
            self.start_import_scan()

    def add_import_source(self, path) -> bool:
        """把外部目录加进「导入来源」下拉框并选中。

        可以是世界根目录（含 region/ 的那层），也可以是导出的维度目录；
        用 discover_dimensions 识别里面的维度。返回是否添加成功。
        """
        text = str(path or "").strip()
        if not text:
            return False
        try:
            is_dir = Path(text).is_dir()
        except OSError:
            is_dir = False
        if not is_dir:
            self._set_status(trp("目录不存在：{0}", text))
            return False
        entries = discover_dimensions(text)
        if not entries:
            self._set_status(tr("这个目录里没有 region/、entities/ 或 poi/，不是存档或维度目录"))
            return False
        target = self.current_dim_dir()
        usable = [entry for entry in entries
                  if not (target and _same_path(str(entry.get("dim_dir") or ""), target))]
        if not usable:
            self._set_status(tr("这个目录就是当前维度，不能作为导入来源；"
                                "请选择另一个存档或导出的维度目录"))
            return False
        first = -1
        self._filling_dims = True
        try:
            for entry in usable:
                wanted = str(entry.get("dim_dir") or "")
                # 记进外部来源列表：刷新目标世界后下拉框里仍保留它
                if not any(_same_path(str(item.get("dim_dir") or ""), wanted)
                           for item in self._external_sources):
                    item = dict(entry)
                    item["external_world"] = str(Path(text).resolve())
                    item["label"] = trp("{0}（外部）", tr(str(item.get("label") or "")))
                    self._external_sources.append(item)
                position = -1
                for index in range(self.import_src_combo.count()):
                    data = self.import_src_combo.itemData(index)
                    if (isinstance(data, dict)
                            and _same_path(str(data.get("dim_dir") or ""), wanted)):
                        position = index
                        break
                if position < 0:
                    item = next((it for it in self._external_sources
                                 if _same_path(str(it.get("dim_dir") or ""), wanted)),
                                dict(entry))
                    self.import_src_combo.addItem(self._dim_label(item), item)
                    position = self.import_src_combo.count() - 1
                if first < 0:
                    first = position
            if first >= 0:
                self.import_src_combo.setCurrentIndex(first)
        finally:
            self._filling_dims = False
        self._on_import_src_changed()
        self._log(trp("导入来源已设为：{0}", self._import_source_label()))
        return True

    # ---------------- 线程生命周期 ----------------
    def _start_worker(self, worker, action, *, keep_busy=False):
        if self._thread is not None or (self.is_busy() and not keep_busy):
            raise RuntimeError("已有任务在跑")
        self._set_busy(True, action)
        thread = QtCore.QThread()                  # ★ 无 parent
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_progress)
        worker.finished.connect(self._on_task_done)
        worker.failed.connect(self._on_task_failed)
        # 主线程可能正在同步等待退出，不能依赖它来派发 quit。
        worker.finished.connect(thread.quit, QtCore.Qt.DirectConnection)
        worker.failed.connect(thread.quit, QtCore.Qt.DirectConnection)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(self._on_thread_finished)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(lambda t=thread: _forget_thread(t))
        _LIVE_THREADS.add(thread)
        self._thread, self._worker = thread, worker
        thread.start()

    def _queue_worker(self, factory):
        """把下一个任务排队，等旧线程收尾（_on_thread_finished）后再起。"""
        self._pending = factory

    def _launch_pending(self, worker, action):
        try:
            self._start_worker(worker, action, keep_busy=True)
        except Exception as error:
            self._set_busy(False)
            self._set_status(trp("任务启动失败：{0}", error), "error")
            self._log(trp("❌ 任务启动失败：{0}", error), "ERROR")

    def _chain(self, worker, action):
        """保持 busy，在旧线程结束后启动下一个任务（自动刷新预览等）。"""
        self._set_busy(True, action)
        if self._thread is None:
            self._launch_pending(worker, action)
        else:
            self._queue_worker(lambda: self._launch_pending(worker, action))

    @QtCore.Slot()
    def _on_thread_finished(self):
        # finished 发出时，工作线程还可能在执行 worker 的延迟析构。
        # 先等它收尾，再释放 Python 引用、串起下一次写入。
        if self._thread is not None:
            self._thread.wait()
        self._thread = None
        self._worker = None
        pending, self._pending = self._pending, None
        if pending is not None:
            if self._closing and self._busy_action != "edit_apply":
                # 关窗后不再续跑自动任务，但必须把 busy 摘掉，
                # 否则下次打开窗口所有按钮都是灰的。
                self._set_busy(False)
            else:
                QtCore.QTimer.singleShot(0, pending)
        elif self._busy:
            # 正常收尾路径一般已经 _set_busy(False)；这里兜住异常收尾
            self._set_busy(False)
        self._refresh_actions()

    # ---------------- 线程回包 ----------------
    @QtCore.Slot(object)
    def _on_progress(self, payload):
        if not isinstance(payload, dict):
            return
        if payload.get("phase") == "palette":
            self.progress_bar.setRange(0, 0)
            self._set_status(tr("正在读取方块颜色…"))
            return
        try:
            done = int(payload.get("done") or 0)
            total = int(payload.get("total") or 0)
        except (TypeError, ValueError):
            return
        if total <= 0:
            return
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(max(0, min(100, int(done * 100 / total))))
        if payload.get("phase") == "scan":
            self._set_status(trp("正在扫描 {0}/{1} 个区域文件…", done, total))

    @QtCore.Slot(object)
    def _on_task_done(self, payload):
        if not self._busy:
            return
        action = self._busy_action
        data = payload if isinstance(payload, dict) else {}
        self._last_payload = data
        if action == "clear_cache":
            self._queue_worker(self._finish_cache_clear)
            return
        if action == "palette":
            self._set_busy(False)
            self._on_palette_done(data)
            return
        if action in ("inspect", "edit_preview", "edit_apply", "sum"):
            # Dialog event loops must only run after the originating thread has finished.
            self._queue_worker(lambda: self._finish_tool(data, action))
            return
        if action in ("preview", "terrain", "select_all", "import_scan"):
            self._set_busy(False)
            self._on_scan_done(data, action)
            return
        if action in ("load_selection", "save_selection"):
            self._set_busy(False)
            self._on_selection_file_done(data)
            return
        if action.endswith("_plan"):
            # 等待旧线程完全退出，避免确认框的嵌套事件循环提前解除忙碌状态。
            self._queue_worker(lambda: self._on_plan_done(data, action))
            return
        self._set_busy(False)
        self._on_op_done(data, action)

    def _finish_cache_clear(self):
        self._set_busy(False)
        self._clear_map_cache()

    def _finish_tool(self, data, action):
        self._set_busy(False)
        if data.get("cancelled"):
            self._set_status(tr("扫描已取消"))
            return
        self._set_status("")
        self._tool_result(data, action)

    @QtCore.Slot(str)
    def _on_task_failed(self, message):
        action = self._busy_action
        self._set_busy(False)
        if action in ("edit_apply", "clear_cache"):
            self._clear_map_cache()
        self._set_status(trp("操作失败：{0}", message), "error")
        self._log(trp("❌ {0}失败：{1}", self._action_name(action), message), "ERROR")

    # ---------------- 扫描结果 ----------------
    def _on_scan_done(self, data, action):
        if not data.get("ok"):
            self._set_status(trp("扫描失败：{0}", data.get("error") or ""), "error")
            self._log(trp("❌ 扫描失败：{0}", data.get("error") or ""), "ERROR")
            return
        if data.get("cancelled"):
            self._set_status(tr("扫描已取消"))
            self._log(tr("⏹ 扫描已取消"), "WARN")
            self._refresh_actions()
            return
        count = int(data.get("count") or 0)
        unreadable = int(data.get("unreadable_total") or 0)
        broken = int(data.get("broken_total") or 0)
        if action == "import_scan":
            if (str(data.get("expression") or "").strip() != self.expr_edit.text().strip()
                    or not _same_path(data.get("dim_dir"), self._import_source_dir())):
                self._set_status(tr("请重新扫描来源以更新导入选区。"), "warn")
                return
            # 地图即将切换为只读来源。此时不能沿用旧的目标选区删除或导出。
            self._clear_selection(silent=True, keep_map=False)
            self._import_scan = data
            self.import_count_label.setText(trp("源维度命中 {0} 个区块", count))
            source_dim = str(data.get("dim_dir") or "")
            self._apply_palette(data.get("palette_plan"))
            self.preview_map.set_dimension(source_dim)
            self.preview_map.set_selection(
                data.get("selection"),
                trp("来源：{0} · {1} 个区块", self._import_source_label(), count),
                editable=False)
            self.preview_map.focus_initial_matches()
            self._queue_visible_regions(source_dim)
            self._update_map_status()
            self._set_status(self.import_count_label.text())
            self._log(trp("源维度扫描：命中 {0} 个区块 · 不可读 {1} 个 · 坏区域 {2} 个",
                          count, unreadable, broken))
            self._log_scan_problems(data)
            self._refresh_actions()
            return

        from core.mca import Selection
        self._reset_history()
        self._scan_dim = str(data.get("dim_dir") or "")
        self._target_expression = str(data.get("expression") or "").strip()
        dump = data.get("selection")
        try:
            selection = Selection.load(dump) if dump and action != "terrain" else Selection()
        except (TypeError, ValueError):
            selection = Selection()

        text = trp("命中 {0} 个区块 · 不可读 {1} 个 · 坏区域 {2} 个",
                   count, unreadable, broken)
        if data.get("needs_lz4"):
            text += tr("（有区块用了 LZ4，请安装 lz4 后重试）")
        label = self._dim_label_for_dir(self._scan_dim)
        # 重新扫描保留当前视角/缩放；换维度时 set_dimension 自己会重新居中。
        self._reset_terrain_requests()
        self._terrain_dim = self._scan_dim
        self._apply_palette(data.get("palette_plan"))
        first_view = self.preview_map.dimension() != self._scan_dim
        if not first_view:
            self.preview_map.invalidate_tiles(data.get("occupancy"))
        else:
            self.preview_map.set_dimension(self._scan_dim, occupancy=data.get("occupancy"))
        self._show_selection(selection)
        if first_view and action != "terrain":
            self.preview_map.focus_initial_matches()
        self._reset_overlay()
        if action == "terrain":
            self._set_status(trp("共 {0} 个区块（未选中）", count))
            self._log(trp("加载地图：{0} 个区块 · 不可读 {1} 个 · 坏区域 {2} 个",
                          count, unreadable, broken))
        elif action == "select_all":
            self._set_status(tr("已全选") + " · " + text)
            self._log(trp("已全选：命中 {0} 个区块 · 不可读 {1} 个 · 坏区域 {2} 个",
                          count, unreadable, broken))
        else:
            self._set_status(text)
            self._log(trp("预览「{0}」：命中 {1} 个区块 · 不可读 {2} 个 · 坏区域 {3} 个",
                          label, count, unreadable, broken))
        self._queue_visible_regions(self._scan_dim)
        self._log_scan_problems(data)
        self._refresh_actions()

    def _log_scan_problems(self, data):
        unreadable = list(data.get("unreadable") or ())
        broken = list(data.get("broken_regions") or ())
        for item in broken[:10]:
            try:
                region_x, region_z, reason = item
            except (TypeError, ValueError):
                continue
            self._log(trp("坏区域 r.{0}.{1}.mca：{2}", region_x, region_z, reason), "WARN")
        if int(data.get("broken_total") or 0) > len(broken):
            self._log(trp("还有 {0} 个坏区域未列出",
                          int(data.get("broken_total") or 0) - len(broken)), "WARN")
        for item in unreadable[:10]:
            try:
                chunk_x, chunk_z, reason = item
            except (TypeError, ValueError):
                continue
            self._log(trp("坏区块 ({0}, {1})：{2}", chunk_x, chunk_z, reason), "WARN")
        if int(data.get("unreadable_total") or 0) > len(unreadable):
            self._log(trp("还有 {0} 个不可读区块未列出",
                          int(data.get("unreadable_total") or 0) - len(unreadable)), "WARN")

    # ---------------- 计划确认 ----------------
    def _ask_plan(self, title, text) -> bool:
        return QtWidgets.QMessageBox.question(
            self, title, text,
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No) == QtWidgets.QMessageBox.Yes

    def _session_lock_present(self, world=None) -> bool:
        world = world or self.path_edit.text().strip()
        if not world:
            return False
        try:
            return (Path(world) / "session.lock").exists()
        except OSError:
            return False

    def _backup_plan_text(self):
        backup = self.backup_edit.text().strip() if self.backup_check.isChecked() else ""
        if not backup:
            return tr("不备份")
        return trp("备份：{0}", backup) + "\n" + tr(
            "写入前备份原 .mca 和关联的 .mcc。已有备份会保留，恢复需手动操作。")

    def _target_selection_text(self):
        if self.expr_edit.text().strip() != self._target_expression:
            return tr("当前筛选条件未应用，本次只处理地图上的选区。")
        return tr("本次只处理地图上的选区。")

    def _delete_plan_text(self, plan):
        dim_label = self._current_dim_label()
        lines = [
            trp("将删除 {0} 个区块，涉及 {1} 个区域文件。",
                int(plan.get("deleted") or 0), len(plan.get("files") or [])),
            trp("维度：{0}", dim_label),
            self._target_selection_text(),
            self._backup_plan_text(),
            tr("⚠ 部分区域文件删空后会直接消失。"),
        ]
        if self._selection_inverted:
            lines.insert(2, tr("反选将删除当前维度内已生成的选中区块，范围包括屏幕外的区块。"))
        if plan.get("errors"):
            lines.append(trp("删除计划中有 {0} 个错误，受影响的区域将跳过，详情见日志。",
                             len(plan["errors"])))
        corrupt = list(plan.get("corrupt") or ())
        if corrupt:
            lines.append(tr("以下地形文件含坏块，删除时会跳过需要改写这些文件的区域。"))
            for item in corrupt[:10]:
                try:
                    region_x, region_z, count = item
                except (TypeError, ValueError):
                    continue
                lines.append("  r.%s.%s.mca（%s 块）" % (region_x, region_z, count))
        if self._session_lock_present():
            lines.append(tr("检测到 session.lock，游戏可能正在运行，请先退出游戏。"))
        lines.append(tr("是否继续？"))
        return "\n".join(lines)

    def _export_plan_text(self, plan):
        lines = [
            trp("将导出 {0} 个区块到：{1}", int(plan.get("exported") or 0),
                self.export_edit.text().strip()),
            self._target_selection_text(),
            tr("目标目录已有同名区域文件时会合并，同序号区块会被直接覆盖。导出不会自动备份。"),
        ]
        if plan.get("errors"):
            lines.append(trp("导出计划中有 {0} 个错误，受影响的区块将跳过，详情见日志。",
                             len(plan["errors"])))
        if self._session_lock_present():
            lines.append(tr("检测到 session.lock，游戏可能正在运行，请先退出游戏。"))
        lines.append(tr("是否继续？"))
        return "\n".join(lines)

    def _import_plan_text(self, plan):
        if not plan.get("imported"):
            return self._empty_import_text(plan, preview=True)
        offset = self._offset()
        overwrite = self.overwrite_check.isChecked()
        lines = [
            trp("将把「{0}」的 {1} 个区块导入「{2}」。",
                self._import_source_label(), int(plan.get("imported") or 0),
                self._current_dim_label()),
            trp("来源维度路径：{0}", self._import_source_dir()),
            trp("目标维度路径：{0}", self.current_dim_dir()),
            trp("来源筛选：{0}", self.expr_edit.text().strip() or tr("全选")),
            trp("方块偏移：({0}, {1}, {2}) → 区块偏移 ({3}, {4})",
                offset[0], offset[1], offset[2], offset[0] // 16, offset[2] // 16),
            tr("Y 偏移会同时移动方块、实体和兴趣点。"),
            tr("导入会保留实体 UUID。同一世界内复制可能产生重复的实体标识。"),
            trp("目标已有区块：{0}", tr("覆盖") if overwrite else tr("跳过")),
            trp("计划跳过 {0} 个已存在的目标区块。", int(plan.get("skipped") or 0)),
        ]
        if overwrite:
            lines.append(tr("源区块缺少实体或兴趣点数据时，会保留目标中对应的数据。"))
        else:
            lines.append(tr("目标位置已有地形、实体或兴趣点数据时，整块跳过。"))
        lines.append(self._backup_plan_text())
        if plan.get("errors"):
            lines.append(trp("导入计划中有 {0} 个错误，受影响的区块将跳过，详情见日志。",
                             len(plan["errors"])))
        source = self.import_src_combo.currentData() or {}
        external = source.get("external_world")
        if self._session_lock_present() or (external and self._session_lock_present(external)):
            lines.append(tr("检测到 session.lock，游戏可能正在运行，请先退出游戏。"))
        lines.append(tr("是否继续？"))
        return "\n".join(lines)

    @staticmethod
    def _empty_import_text(data, *, preview=False):
        if data.get("errors"):
            if preview:
                return trp("导入计划失败，共 {0} 个错误，未执行导入，详情见日志。",
                           len(data["errors"]))
            return trp("导入失败，共 {0} 个错误，详情见日志。", len(data["errors"]))
        text = tr("这次不会写入任何区块。") if preview else tr("没有写入任何区块。")
        if data.get("skipped"):
            reason = trp("目标已有数据，已跳过 {0} 个区块。请勾选「覆盖已有」或调整偏移。",
                         data["skipped"])
        else:
            reason = tr("源选区中没有可导入的地形区块。")
        return text + " " + reason

    def _on_plan_done(self, data, action):
        kind = str(action).split("_", 1)[0]
        if data.get("error"):
            self._set_busy(False)
            self._show_failure(data, kind)
            return
        if not self.isVisible():
            self._set_busy(False)
            self._log(tr("窗口已关闭，已取消"))
            self._log(trp("已取消{0}", self._action_name(kind)))
            return
        for item in list(data.get("errors") or ())[:20]:
            try:
                x, z, reason = item
            except (TypeError, ValueError):
                continue
            self._log("  (%s, %s) %s" % (x, z, reason), "WARN")
        if kind == "export" and not data.get("exported"):
            self._set_busy(False)
            text = (trp("导出计划中有 {0} 个错误，未执行导出，详情见日志。", len(data["errors"]))
                    if data.get("errors") else tr("选区中没有可导出的地形区块。"))
            self._set_status(text, "error" if data.get("errors") else None)
            self._log(text, "ERROR" if data.get("errors") else "INFO")
            return
        if kind == "delete" and not data.get("deleted"):
            self._set_busy(False)
            text = (trp("删除计划中有 {0} 个错误，未执行删除，详情见日志。", len(data["errors"]))
                    if data.get("errors") else tr("选区中没有可删除的区块。"))
            self._set_status(text, "error" if data.get("errors") else None)
            self._log(text, "ERROR" if data.get("errors") else "INFO")
            return
        if kind == "import" and not data.get("imported"):
            # 计划为空时保留扫描结果，允许修改覆盖策略或偏移后重新预览。
            self._set_busy(False)
            text = self._empty_import_text(data)
            self._set_status(text, "error" if data.get("errors") else None)
            self._log(text, "ERROR" if data.get("errors") else "WARN")
            QtWidgets.QMessageBox.information(self, tr("没有导入区块"), self._import_plan_text(data))
            return
        # 暂时打不开的区域在确认后可能恢复可读，不能让执行范围扩大。
        if data.get("errors"):
            self._set_busy(False)
            text = trp("预览中有 {0} 个错误，未写入任何文件。请检查日志后重新预览。",
                       len(data["errors"]))
            self._set_status(text, "error")
            self._log(text, "ERROR")
            return
        if kind == "delete":
            ok = self._ask_plan(tr("确认删除"), self._delete_plan_text(data))
        elif kind == "export":
            ok = self._ask_plan(tr("确认导出"), self._export_plan_text(data))
        else:
            ok = self._ask_plan(tr("确认导入"), self._import_plan_text(data))
        if not ok or self._closing or not self.isVisible():
            self._set_busy(False)
            text = trp("已取消{0}", self._action_name(kind))
            self._set_status(text)
            self._log(text)
            return
        worker = self._build_real_worker(kind)
        if worker is None or not data.get("snapshot"):
            self._set_busy(False)
            self._set_status(tr("任务参数已失效，请重新操作"), "error")
            return
        worker.expected = data.pop("snapshot")
        self._chain(worker, kind)

    def _build_real_worker(self, kind):
        dim = self.current_dim_dir()
        if kind == "delete":
            if not dim or not self._has_delete_selection():
                return None
            backup = self._checked_backup_root()
            if backup[0] is False:
                return None
            return ChunkDeleteWorker(dim, self._selection_dump,
                                     backup_root=(backup[1] or None),
                                     dry_run=False, detect_corrupt=False)
        if kind == "export":
            out_text = self.export_edit.text().strip()
            if not dim or not self._has_selection() or not out_text:
                return None
            return ChunkExportWorker(dim, self._selection_dump, out_text, dry_run=False)
        if kind == "import":
            source = self._import_source_dir()
            dump = (self._import_scan or {}).get("selection")
            if not dim or not source or not dump:
                return None
            backup = self._checked_backup_root(source)
            if backup[0] is False:
                return None
            return ChunkImportWorker(source, dim, dump,
                                     offset=self._offset(),
                                     overwrite=self.overwrite_check.isChecked(),
                                     backup_root=(backup[1] or None),
                                     dry_run=False)
        return None

    # ---------------- 操作结果 ----------------
    def _show_failure(self, data, kind):
        error = data.get("error") or ""
        self._set_status(trp("操作失败：{0}", error), "error")
        self._log(trp("❌ {0}失败：{1}", self._action_name(kind), error), "ERROR")
        if kind in ("delete", "export", "import"):
            self._log(tr("⚠ 失败可能发生在写入过程中，已经写出的区域文件不会回滚；"
                         "需要时请用备份恢复。"), "WARN")

    def _on_op_done(self, data, action):
        kind = str(action)
        errors = list(data.get("errors") or ())
        if not data.get("ok") and data.get("error"):
            self._show_failure(data, kind)
            return
        deleted = int(data.get("deleted") or 0)
        exported = int(data.get("exported") or 0)
        imported = int(data.get("imported") or 0)
        skipped = int(data.get("skipped") or 0)
        if kind == "import" and imported == 0 and not errors:
            text = self._empty_import_text(data)
            self._set_status(text, "error")
            self._log("⚠ " + text, "ERROR")
            QtWidgets.QMessageBox.information(self, tr("没有导入区块"), text)
        elif errors:
            if kind == "import" and imported == 0:
                text = self._empty_import_text(data)
            else:
                text = trp("{0}部分失败，共 {1} 个错误，请重新预览。",
                           self._action_name(kind), len(errors))
            self._set_status(text, "error")
            self._log(text, "ERROR")
            for item in errors[:20]:
                try:
                    x, z, reason = item
                except (TypeError, ValueError):
                    continue
                self._log("  (%s, %s) %s" % (x, z, reason), "ERROR")
        else:
            text = trp("完成：删除 {0} / 导出 {1} / 导入 {2} / 跳过 {3}",
                       deleted, exported, imported, skipped)
            self._set_status(text, "ok")
            self._log(trp("{0}完成：删除 {1} / 导出 {2} / 导入 {3} / 跳过 {4}",
                          self._action_name(kind), deleted, exported, imported, skipped))
        self._log(trp("已变更区域文件 {0} 个", len(data.get("files") or ())))
        for path in list(data.get("files") or ())[:5]:
            self._log(trp("已变更：{0}", path))
        backups = data.get("backups") or ()
        for path in backups[:5]:
            self._log(trp("备份：{0}", path))
        if len(backups) > 5:
            self._log(trp("已备份 {0} 个文件，日志仅列出前 5 个。", len(backups)))
        if errors and data.get("files"):
            self._log(tr("部分文件已变更，操作不会自动回滚。请核对日志，必要时手动恢复。"), "WARN")

        # 导出不改变当前维度。重新扫描会丢掉手工选区及其撤销历史。
        if kind == "export":
            return
        if kind == "import":
            self._import_scan = None
            self.import_count_label.setText("")
        # 即使有部分错误，只要已改动目标世界就必须重新读取磁盘内容。
        if deleted or imported or data.get("files"):
            self._clear_selection(silent=True, keep_map=False)
            self.refresh_dimensions()
            self._auto_rescan()
        else:
            self._refresh_actions()

    def _auto_rescan(self):
        """真跑完成后按当前表达式重新扫描，保证“当前选择”和磁盘一致。"""
        dim = self.current_dim_dir()
        if not dim:
            return
        try:
            validate_expression(self.expr_edit.text())
        except Exception:
            return
        expression = self.expr_edit.text()
        if not expression.strip():
            self._chain(ChunkTerrainPreviewWorker(dim, palette_options=self._palette_options), "terrain")
            return
        self._chain(ChunkScanWorker(
            dim, expression, render=False, palette_options=self._palette_options,
            render_height=self._render_height,
            render_layer_only=self._render_layer_only,
            render_caves=self._render_caves), "preview")

    # ---------------- 各按钮流程 ----------------
    def _offset(self):
        return (int(self.offset_x.value()), int(self.offset_y.value()),
                int(self.offset_z.value()))

    def _checked_backup_root(self, source=None):
        """返回 (ok, 备份目录文本)；勾了备份但目录无效时已经弹过警告。"""
        if not self.backup_check.isChecked():
            return True, ""
        text = self.backup_edit.text().strip()
        if not text:
            QtWidgets.QMessageBox.warning(
                self, tr("备份目录无效"), tr("勾选了「先备份」但还没选备份目录"))
            return False, ""
        world = self.path_edit.text().strip()
        try:
            if world:
                _check_backup_root(world, text)
            if source:
                _check_backup_root(source, text)
        except ValueError as error:
            QtWidgets.QMessageBox.warning(self, tr("备份目录无效"), str(error))
            return False, ""
        return True, text

    def _check_expression(self):
        """校验表达式；返回 False 时已经在状态行/日志里说明原因。"""
        try:
            validate_expression(self.expr_edit.text())
        except ImportError as error:
            self._set_status(trp("缺少依赖：{0}", error), "error")
            self._log(trp("❌ 缺少依赖：{0}", error), "ERROR")
            return False
        except Exception as error:
            self._set_status(trp("表达式有误：{0}", error), "error")
            self._log(trp("❌ 表达式有误：{0}", error), "ERROR")
            return False
        return True

    def start_scan(self, select_all=False):
        """预览 / 全选：起后台任务。

        表达式留空时只数区块并把可见区域浇出来，不解析 18 万块 NBT；
        与 MCA Selector 打开世界一致，默认不选中任何区块。
        """
        if self.is_busy():
            return
        dim = self.current_dim_dir()
        if not dim:
            self._set_status(tr("请先选择维度"))
            return
        expression = "" if select_all else self.expr_edit.text()
        if not select_all and not expression.strip():
            self._start_worker(ChunkTerrainPreviewWorker(dim, palette_options=self._palette_options), "terrain")
            return
        if not select_all and not self._check_expression():
            return
        action = "select_all" if select_all else "preview"
        # 表达式预览只需要选区，地图交给可见区域懒渲染；render=True 会把
        # 整个维度重新渲染一遍，比 Java 版慢一个数量级。
        self._start_worker(ChunkScanWorker(
            dim, expression, render=False, palette_options=self._palette_options,
            render_height=self._render_height,
            render_layer_only=self._render_layer_only,
            render_caves=self._render_caves), action)

    def start_delete(self):
        if self.is_busy():
            return
        dim = self.current_dim_dir()
        if not dim:
            self._set_status(tr("请先选择维度"))
            return
        if self._scan_dim and not _same_path(self._scan_dim, dim):
            self._set_status(tr("当前选区不属于这个维度，请重新预览"))
            return
        if not self._has_delete_selection():
            self._set_status(tr("还没有选区"))
            return
        checked = self._checked_backup_root()
        if checked[0] is False:
            return
        worker = ChunkDeleteWorker(dim, self._selection_dump,
                                   backup_root=(checked[1] or None),
                                   dry_run=True, detect_corrupt=True)
        self._start_worker(worker, "delete_plan")

    def start_export(self):
        if self.is_busy():
            return
        dim = self.current_dim_dir()
        if not dim:
            self._set_status(tr("请先选择维度"))
            return
        if not self._has_selection():
            self._set_status(tr("还没有选区"))
            return
        out_text = self.export_edit.text().strip()
        if not out_text:
            self._set_status(tr("还没选导出目录"))
            return
        if self._scan_dim and not _same_path(self._scan_dim, dim):
            self._set_status(tr("当前选区不属于这个维度，请重新预览"))
            return
        worker = ChunkExportWorker(dim, self._selection_dump, out_text, dry_run=True)
        self._start_worker(worker, "export_plan")

    def start_import(self):
        if self.is_busy():
            return
        target = self.current_dim_dir()
        if not target:
            self._set_status(tr("请先选择目标维度"))
            return
        source = self._import_source_dir()
        if not source or _same_path(source, target):
            self._set_status(tr("请选择一个不同于当前维度的源维度"))
            return
        dump = (self._import_scan or {}).get("selection")
        if (not self._import_scan or int(self._import_scan.get("count") or 0) <= 0 or not dump
                or not _same_path(self._import_scan.get("dim_dir"), source)
                or str(self._import_scan.get("expression") or "").strip() != self.expr_edit.text().strip()):
            self._set_status(tr("请先点「扫描源」得到要导入的区块"))
            return
        checked = self._checked_backup_root(source)
        if checked[0] is False:
            return
        offset = self._offset()
        if any(value % 16 for value in offset):
            self._set_status(tr("X、Y、Z 偏移都必须是 16 的倍数。"), "error")
            return
        worker = ChunkImportWorker(source, target, dump,
                                   offset=offset,
                                   overwrite=self.overwrite_check.isChecked(),
                                   backup_root=(checked[1] or None),
                                   dry_run=True)
        self._start_worker(worker, "import_plan")

    def start_import_scan(self):
        if self.is_busy():
            return
        self._invalidate_import_scan()
        source = self._import_source_dir()
        if not source:
            self._set_status(tr("请先选择一个源维度"))
            return
        if _same_path(source, self.current_dim_dir()):
            self._set_status(tr("请选择一个不同于当前维度的源维度"))
            return
        if not self._check_expression():
            return
        self._start_worker(ChunkScanWorker(
            source, self.expr_edit.text(), render=False,
            render_height=self._render_height,
            render_layer_only=self._render_layer_only,
            render_caves=self._render_caves), "import_scan")

    # ---------------- 生命周期 ----------------
    def showEvent(self, event):
        if self._closing:
            self._closing = False
            self._schedule_render_refresh()
        self._schedule_overlay()
        super().showEvent(event)

    def closeEvent(self, event):
        """关窗只是隐藏：任务线程照常收尾，结果回到隐藏的窗口（下次打开还在）。

        不在 closeEvent 里 quit/wait —— 在跑的任务会把主线程卡住甚至死锁；
        线程由模块级 _LIVE_THREADS 兜着，退出时统一 wait_all_workers。
        """
        self._closing = True
        self._terrain_timer.stop()
        self._overlay_timer.stop()
        if self._overlay_reader:
            self._overlay_reader.cancel.set()
        super().closeEvent(event)


# ======================================================================
# 单一入口
# ======================================================================
def open_chunk_window(host, theme=None, world_dir=None):
    """打开 / 唤起区块管理窗口（单例：已开着就聚焦，不重复开）。

    host 一般是 QtMainWindow；world_dir=None 表示“不改用户已填的路径”。
    """
    win = getattr(host, "_chunk_win", None) if host is not None else None
    if win is not None:
        try:
            win.set_theme(theme if isinstance(theme, dict) and theme else theme_for(win))
            win.set_world_dir(world_dir)       # None / busy 时自己忽略
            if not win.isVisible():
                win.show()
            win.raise_()
            win.activateWindow()
            return win
        except RuntimeError:                   # 底层 C++ 对象已销毁
            if host is not None:
                host._chunk_win = None

    theme_dict = theme if isinstance(theme, dict) and theme else theme_for(host)
    win = ChunkWindow(host, theme_dict, world_dir)
    if host is not None:
        try:
            host._chunk_win = win
        except Exception:
            pass
    win.show()
    win.raise_()
    win.activateWindow()
    return win
