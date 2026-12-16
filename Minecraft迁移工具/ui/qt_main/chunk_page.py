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
    反选 Selection 一律拒绝；备份目录不允许落在维度目录内。
"""
import logging
import math
import operator
import os
import re
import sys
import threading
import time
from pathlib import Path

import numpy as np

_QT_DIR = Path(__file__).resolve().parent.parent.parent / "_qt"
if _QT_DIR.is_dir() and str(_QT_DIR) not in sys.path:
    sys.path.insert(0, str(_QT_DIR))

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

from ui.qt_frame_anim import FrameAnim  # noqa: E402  （本窗口不做卡片淡入，可不引用）
from ui.qt_main import look  # noqa: E402
from ui.qt_main.dialog_style import theme_for  # noqa: E402
from ui.qt_main.folder_picker import pick_folders  # noqa: E402
from ui.qt_main.grad_button import GradientButton  # noqa: E402
from ui.qt_main.rounded_edit import RoundedLineEdit  # noqa: E402
from ui.qt_main.smooth import SmoothScrollArea  # noqa: E402
from ui.qt_win import fit_window  # noqa: E402
from utils.i18n import tr, trf, trp  # noqa: E402

_LIVE_THREADS = set()                 # 同 crash_page.py:60
_LOG = logging.getLogger(__name__)
MAX_LOG_LINES = 2000                  # 日志框最多保留的行数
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
CHUNK_GRID_COLOR = QtGui.QColor(169, 169, 169, 128)
EMPTY_COLOR = QtGui.QColor(51, 51, 51, 255)
SELECT_COLOR = QtGui.QColor(255, 115, 0, 204)
BACKGROUND_COLOR = QtGui.QColor(0, 0, 0, 255)

# 动作名 → 日志里显示的中文（纯函数/已校验入口都会用到）
_ACTION_NAMES = {
    "preview": "预览",
    "terrain": "加载地图",
    "select_all": "全选",
    "import_scan": "扫描源",
    "delete_plan": "删除",
    "delete": "删除",
    "export_plan": "导出",
    "export": "导出",
    "import_plan": "导入",
    "import": "导入",
}

# 忙碌时状态行的阶段文案
_PHASE_TEXT = {
    "preview": "正在扫描…",
    "terrain": "正在加载地图…",
    "select_all": "正在扫描…",
    "import_scan": "正在扫描源维度…",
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
      自定义   <world>/dimensions/<namespace>/<path>/{region,entities,poi}（只下一层）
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
    _add("nether", root / "DIM-1", "下界")
    _add("end", root / "DIM1", "末地")

    # 自定义维度：<world>/dimensions/<namespace>/<path>（只下一层）
    customs = []
    dimensions = root / "dimensions"
    try:
        if dimensions.is_dir():
            namespaces = sorted(dimensions.iterdir(), key=lambda p: p.name.lower())
        else:
            namespaces = []
    except OSError as exc:
        _LOG.debug("读取 dimensions 目录失败 %s：%s", dimensions, exc)
        namespaces = []
    for namespace in namespaces:
        try:
            if not namespace.is_dir():
                continue
            children = sorted(namespace.iterdir(), key=lambda p: p.name.lower())
        except OSError as exc:
            _LOG.debug("读取命名空间失败 %s：%s", namespace, exc)
            continue
        for child in children:
            try:
                if not child.is_dir():
                    continue
            except OSError as exc:
                _LOG.debug("检查自定义维度失败 %s：%s", child, exc)
                continue
            customs.append((namespace.name, child.name, child))
    for namespace_name, path_name, child in sorted(
            customs, key=lambda item: (item[0].lower(), item[1].lower())):
        _add("custom", child, "%s:%s" % (namespace_name, path_name),
             namespace_name, path_name)

    # 旧模组维度：<world>/DIM*（排除 DIM-1 / DIM1）
    legacy = []
    try:
        for child in root.iterdir():
            try:
                if not child.is_dir():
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
                   render_layer_only=False, render_caves=False) -> dict:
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
                          render_caves=render_caves)


def do_delete(dim_dir, selection, *, backup_root=None, dry_run=True, detect_corrupt=True,
              progress=None) -> dict:
    """删除选区区块。dry_run=True 只出计划，不落盘。

    detect_corrupt=True 时（只给 dry-run 计划用）先统计地形文件的坏块。
    核心层会跳过需要改写损坏文件的区域，并在 errors 中报告。
    """
    started = time.time()
    sel = _as_selection(selection)
    dim = _check_dir(dim_dir, "维度目录")
    _check_backup_root(dim, backup_root)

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
def _as_selection(value):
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
    if getattr(sel, "inverted", False):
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


class ChunkScanWorker(_ChunkWorkerBase):
    """扫描一个维度目录（预览 / 全选 / 扫描源）。"""

    def __init__(self, dim_dir, expression="", parent=None, cancel=None, *,
                 render=True, render_height=319, render_layer_only=False,
                 render_caves=False):
        super().__init__(parent)
        self.dim_dir = str(dim_dir or "")
        self.expression = str(expression or "")
        self.cancel = cancel if cancel is not None else threading.Event()
        self.render = bool(render)
        self.render_height = int(render_height)
        self.render_layer_only = bool(render_layer_only)
        self.render_caves = bool(render_caves)

    def _work(self):
        return scan_selection(
            self.dim_dir, self.expression, progress=self.progress.emit,
            render=self.render, cancel=self.cancel,
            render_height=self.render_height,
            render_layer_only=self.render_layer_only,
            render_caves=self.render_caves)


class ChunkTerrainPreviewWorker(_ChunkWorkerBase):
    """空表达式预览：只数区块并让地图按可见区域懒渲染，不解析 NBT。"""

    def __init__(self, dim_dir, parent=None, cancel=None):
        super().__init__(parent)
        self.dim_dir = str(dim_dir or "")
        self.cancel = cancel if cancel is not None else threading.Event()

    def _work(self):
        from core.mca.scan import count_chunks
        return count_chunks(self.dim_dir, progress=self.progress.emit,
                            cancel=self.cancel)


class ChunkTerrainWorker(_ChunkWorkerBase):
    """按可见区域懒渲染地图（Y / 仅此层 / 洞穴切换后用，不产出选区）。"""

    def __init__(self, dim_dir, region_coords, *, render_height=319,
                 render_layer_only=False, render_caves=False, cancel=None):
        super().__init__(None)
        self.dim_dir = str(dim_dir or "")
        self.region_coords = list(region_coords)
        self.render_height = int(render_height)
        self.render_layer_only = bool(render_layer_only)
        self.render_caves = bool(render_caves)
        self.cancel = cancel if cancel is not None else threading.Event()

    def _work(self):
        from core.mca.scan import render_regions
        return render_regions(
            self.dim_dir, self.region_coords,
            render_height=self.render_height,
            render_layer_only=self.render_layer_only,
            render_caves=self.render_caves,
            cancel=self.cancel)


class ChunkDeleteWorker(_ChunkWorkerBase):
    """删除选区区块（计划 / 真跑各起一次）。"""

    def __init__(self, dim_dir, selection, *, backup_root=None, dry_run=True,
                 detect_corrupt=False, parent=None):
        super().__init__(parent)
        self.dim_dir = str(dim_dir or "")
        self.selection = selection
        self.backup_root = str(backup_root) if backup_root else None
        self.dry_run = bool(dry_run)
        self.detect_corrupt = bool(detect_corrupt)

    def _work(self):
        return do_delete(self.dim_dir, self.selection,
                         backup_root=self.backup_root,
                         dry_run=self.dry_run,
                         detect_corrupt=self.detect_corrupt,
                         progress=self.progress.emit)


class ChunkExportWorker(_ChunkWorkerBase):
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

    def _work(self):
        return do_export(self.dim_dir, self.selection, self.out_dir,
                         copy_entities=self.copy_entities,
                         copy_poi=self.copy_poi,
                         dry_run=self.dry_run,
                         progress=self.progress.emit)


class ChunkImportWorker(_ChunkWorkerBase):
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

    def _work(self):
        return do_import(self.source_dir, self.target_dir, self.selection,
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
class ChunkPreview(QtWidgets.QWidget):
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

    chunksSelected = QtCore.Signal(int, int, int, int, bool)
    regionsMarked = QtCore.Signal(int, int, int, int, bool)
    hovered = QtCore.Signal(int, int)
    viewChanged = QtCore.Signal()
    regionNeeded = QtCore.Signal(int, int)

    def __init__(self, theme=None, parent=None):
        super().__init__(parent)
        self._theme = dict(theme or {})
        self._dim_dir = ""
        self._scale = 1.0
        self._offset = None              # QPointF，方块坐标
        self._first_pos = None           # 选择锚点（屏幕坐标）
        self._last_pos = None            # 平移上一帧（屏幕坐标）
        self._hover_block = None
        self._keys = set()
        self._selection = None           # core.mca.Selection
        self._editable = True
        self._disabled = True
        self._render_height = 319
        self._render_layer_only = False
        self._render_caves = False
        from core.mca import maprender
        self._render_key = maprender.render_key(self._render_height)
        self._requested = set()           # 已请求懒渲染的 (rx,rz,key)
        self._tiles = {}                 # (rx,rz,zoom,key) -> QPixmap | None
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

    # ---------------- 对外 ----------------
    def set_theme(self, theme):
        self._theme = dict(theme or {})
        self._marked.clear()
        self.update()

    def clear(self, note=""):
        self._dim_dir = ""
        self._selection = None
        self._tiles.clear()
        self._marked.clear()
        self._offset = None
        self._scale = 1.0
        self._first_pos = self._last_pos = None
        self._disabled = True
        self._editable = False
        self.update()

    def set_dimension(self, dim_dir):
        """换维度：清空贴图缓存并按原版把视角重置到方块 (0,0)。"""
        text = str(dim_dir or "")
        if text == self._dim_dir:
            return
        self._dim_dir = text
        self._tiles.clear()
        self._requested.clear()
        self._marked.clear()
        self._offset = None
        self._scale = 1.0
        self._first_pos = self._last_pos = None
        self._disabled = not bool(text)
        self.update()
        self.viewChanged.emit()

    def dimension(self):
        return self._dim_dir

    def has_dimension(self):
        return bool(self._dim_dir)

    def set_editable(self, editable):
        self._editable = bool(editable)

    def set_render_mode(self, height=319, layer_only=False, caves=False):
        """切换 Y/仅此层/洞穴；返回是否真的变了。"""
        from core.mca import maprender
        key = maprender.render_key(height, layer_only, caves)
        if (key == self._render_key
                and int(height) == self._render_height
                and bool(layer_only) == self._render_layer_only
                and bool(caves) == self._render_caves):
            return False
        self._render_height = int(height)
        self._render_layer_only = bool(layer_only)
        self._render_caves = bool(caves)
        self._render_key = key
        self._tiles.clear()
        self._requested.clear()
        self.update()
        return True

    def invalidate_tiles(self):
        """重新扫描后强制重读磁盘缓存（包括之前没渲染出来的区域）。"""
        self._tiles.clear()
        self._requested.clear()
        self._marked.clear()
        self.update()

    def refresh_region(self, region_x, region_z):
        """懒渲染完成后只丢这一区域的贴图，避免整屏闪烁。"""
        for key in list(self._tiles):
            if key[0] == int(region_x) and key[1] == int(region_z):
                self._tiles.pop(key, None)
        self.update()

    def set_selection_obj(self, selection, label=""):
        if isinstance(selection, dict):
            try:
                from core.mca import Selection
                selection = Selection.load(selection)
            except (TypeError, ValueError):
                selection = None
        self._selection = selection if selection is not None else None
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

    def _region_image(self, region_x, region_z):
        if not self._dim_dir:
            return None
        zoom = self._tile_zoom()
        key = (region_x, region_z, zoom, self._render_key)
        if key in self._tiles:
            image = self._tiles.pop(key)
            self._tiles[key] = image
            return image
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
                array = np.ascontiguousarray(data, dtype=np.uint32)
                height, width = array.shape[:2]
                qimage = QtGui.QImage(array.data, width, height, width * 4,
                                      QtGui.QImage.Format_ARGB32)
                image = QtGui.QPixmap.fromImage(qimage.copy())
            except (TypeError, ValueError):
                image = None
        if image is None and self._dim_dir:
            # 缓存里还没有这个区域（从未扫描或换了 Y/模式）：请窗口去懒渲染一次
            token = (region_x, region_z, self._render_key)
            if token not in self._requested:
                self._requested.add(token)
                QtCore.QTimer.singleShot(
                    0, lambda rx=region_x, rz=region_z:
                    self.regionNeeded.emit(rx, rz))
        self._tiles[key] = image
        if len(self._tiles) > self.MAX_TILE_CACHE:
            self._tiles.pop(next(iter(self._tiles)), None)
        return image

    def _marked_image(self, region_x, region_z, bits):
        key = (region_x, region_z, int(bits))
        cached = self._marked.get(key)
        if cached is not None:
            return cached
        image = QtGui.QImage(32, 32, QtGui.QImage.Format_ARGB32)
        image.fill(0)
        color = QtGui.QColor(SELECT_COLOR)
        value = int(bits)
        for index in range(1024):
            if (value >> index) & 1:
                image.setPixelColor(index & 31, index >> 5, color)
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

    # ---------------- 绘制 ----------------
    def paintEvent(self, event):
        self._ensure_offset()
        painter = QtGui.QPainter(self)
        painter.fillRect(self.rect(), QtGui.QColor(BACKGROUND_COLOR))
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, False)
        painter.setClipRect(self.rect())

        if not self._dim_dir:
            painter.setPen(QtGui.QColor("#888888"))
            painter.drawText(self.rect(), QtCore.Qt.AlignCenter,
                             tr(self.EMPTY_TEXT))
            painter.end()
            return

        for region_z, region_x in self._visible_regions():
            rect = self.region_rect(region_x, region_z)
            image = self._region_image(region_x, region_z)
            if image is None:
                if self._show_nonexistent:
                    painter.fillRect(rect, QtGui.QColor(EMPTY_COLOR))
            else:
                painter.drawPixmap(rect, image, QtCore.QRectF(image.rect()))
            self._draw_selection(painter, region_x, region_z, rect,
                                 image is None)

        if self._show_chunk_grid and self._scale <= CHUNK_GRID_SCALE:
            self._draw_grid(painter, chunk_step=CHUNK_BLOCKS,
                            color=CHUNK_GRID_COLOR)
        if self._show_region_grid:
            self._draw_grid(painter, chunk_step=REGION_BLOCKS,
                            color=REGION_GRID_COLOR)
        painter.end()

    def _visible_regions(self):
        self._ensure_offset()
        ox, oz = self._offset.x(), self._offset.y()
        s = self._scale
        min_rx = int(math.floor(ox / REGION_BLOCKS))
        min_rz = int(math.floor(oz / REGION_BLOCKS))
        max_rx = int(math.floor((ox + self.width() * s) / REGION_BLOCKS))
        max_rz = int(math.floor((oz + self.height() * s) / REGION_BLOCKS))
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

    def _draw_selection(self, painter, region_x, region_z, rect, missing):
        selection = self._selection
        if selection is None:
            return
        chunk_set = selection.regions.get((region_x, region_z))
        raw = chunk_set.bits if chunk_set is not None else 0
        if selection.inverted:
            if raw == 0 or missing:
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
        self._first_pos = pos
        self._last_pos = None
        button = event.button()
        if button == QtCore.Qt.LeftButton and self._is_command(event.modifiers()):
            self._last_pos = QtCore.QPointF(pos)
        elif button == QtCore.Qt.LeftButton:
            self._mark(pos, True)
        elif button == QtCore.Qt.RightButton:
            self._mark(pos, False)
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
        elif buttons & QtCore.Qt.LeftButton:
            self._mark(pos, True)
        elif buttons & QtCore.Qt.RightButton:
            self._mark(pos, False)
        event.accept()

    def mouseReleaseEvent(self, event):
        self._last_pos = None
        self._first_pos = None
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


# ======================================================================
# 窗口
# ======================================================================
class ChunkWindow(QtWidgets.QDialog):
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
        self._selection_obj = None     # 活的 Selection 对象（地图直接原地改）
        self._hover_block = None       # 鼠标所在方块坐标（状态栏用）
        self._import_scan = None       # 源维度扫描结果（dict，含 selection）
        self._external_sources = []    # 用户通过「选择存档」加进来的外部维度条目
        self._last_payload = None
        self._loaded_world = ""        # 当前维度列表是按哪个世界目录发现的
        self._render_height = 319      # MCA Selector renderHeight
        self._render_layer_only = False
        self._render_caves = False
        self._terrain_queue = set()    # 待懒渲染的可见区域 (rx, rz)
        self._terrain_skipped = set()  # 渲染后仍没有地形的 (rx, rz, key)，负缓存
        self._terrain_dim = ""         # 地图当前显示/需要渲染的维度（可与选区维度不同）
        self._terrain_thread = None
        self._terrain_worker = None
        self._syncing_y = False

        self._terrain_timer = QtCore.QTimer(self)
        self._terrain_timer.setSingleShot(True)
        self._terrain_timer.setInterval(120)
        self._terrain_timer.timeout.connect(self._flush_terrain_queue)

        self.setWindowTitle(tr("⛏ 区块管理"))
        self.setModal(False)
        fit_window(self, 1100, 720, 1400, 1000)

        self._build_ui()
        self._apply_style()
        self._refresh_actions()
        self._log(tr("先选世界目录和维度，再点「预览」。所有写操作都会先出计划、确认后才执行。"))
        if world_dir is None or not str(world_dir).strip():
            self.refresh_dimensions()
        else:
            self.set_world_dir(world_dir)

    # ---------------- 界面搭建 ----------------
    @staticmethod
    def _card_body(card, horizontal=False, spacing=6):
        """给 SectionFrame 铺内容布局，并沿用卡片自己的边距。

        SectionFrame 的标题和 3D 边是靠 contentsMargins 让位的；如果这里再把布局边距
        设成 0，内容会盖住标题、贴住左边框（用户截图里标签被输入框压住就是这个原因）。
        """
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
        self.y_spin = QtWidgets.QSpinBox(self.map_card)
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
        parent_layout.addLayout(row)

        self.y_slider.valueChanged.connect(self._on_y_slider)
        self.y_spin.valueChanged.connect(self._on_y_spin)
        self.layer_check.toggled.connect(self._on_render_mode_toggled)
        self.caves_check.toggled.connect(self._on_render_mode_toggled)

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

    def _on_render_mode_toggled(self, _checked=False):
        self._schedule_render_refresh()

    def _schedule_render_refresh(self):
        """拖动 Y 时防抖，松手/停顿后只重渲染可见区域。"""
        self._terrain_timer.start()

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
        self._terrain_queue.clear()
        self._terrain_skipped.clear()
        self._terrain_timer.stop()
        self.preview_map.set_render_mode(height, layer_only, caves)
        dim = self._terrain_dim or self._scan_dim
        if dim:
            self.preview_map.set_dimension(dim)
            self._queue_visible_regions(dim)

    def _needs_render(self, region_x, region_z, dim_dir=None):
        """缓存里已有新鲜贴图 / 已知没有地形，就不用再排渲染。"""
        dim_dir = str(dim_dir or self._terrain_dim or self._scan_dim)
        if not dim_dir:
            return False
        from core.mca import maprender
        token = (int(region_x), int(region_z), maprender.render_key(
            self._render_height, self._render_layer_only, self._render_caves))
        if token in self._terrain_skipped:
            return False
        region_path = (Path(dim_dir) / "region"
                       / ("r.%d.%d.mca" % (int(region_x), int(region_z))))
        return not maprender.has_fresh_tile(
            maprender.cache_dir(), dim_dir, region_x, region_z, 1,
            token[2], region_path)

    def _queue_visible_regions(self, dim_dir=None):
        if dim_dir is not None:
            self._terrain_dim = str(dim_dir)
        if not self._terrain_dim:
            self._terrain_dim = str(self._scan_dim or "")
        if not self._terrain_dim or self._busy:
            return
        for region_x, region_z in self.preview_map.visible_regions():
            if self._needs_render(region_x, region_z, self._terrain_dim):
                self._terrain_queue.add((int(region_x), int(region_z)))
        if self._terrain_queue and self._terrain_thread is None:
            self._terrain_timer.start()

    def _on_region_needed(self, region_x, region_z):
        if self._busy or not self._terrain_dim:
            return
        if not self._needs_render(region_x, region_z, self._terrain_dim):
            return
        self._terrain_queue.add((int(region_x), int(region_z)))
        if self._terrain_thread is None:
            self._terrain_timer.start()

    def _flush_terrain_queue(self):
        # 防抖计时器既管「Y/模式变了」也管「可见区域还没缓存」
        self._apply_render_settings()
        if (self._terrain_thread is not None or self._busy
                or not self._terrain_dim):
            return
        if not self._terrain_queue:
            return
        coords = []
        # 一次多取几块区域，摊薄进程池的 spawn 开销；进程内再按 4 路并行
        while self._terrain_queue and len(coords) < 24:
            coords.append(self._terrain_queue.pop())
        worker = ChunkTerrainWorker(
            self._terrain_dim, coords,
            render_height=self._render_height,
            render_layer_only=self._render_layer_only,
            render_caves=self._render_caves)
        thread = QtCore.QThread()                  # 无 parent，窗口关闭也能收尾
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_terrain_done)
        worker.failed.connect(self._on_terrain_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._on_terrain_thread_finished)
        thread.finished.connect(lambda t=thread: _forget_thread(t))
        _LIVE_THREADS.add(thread)
        self._terrain_thread, self._terrain_worker = thread, worker
        thread.start()

    def _on_terrain_done(self, payload):
        if isinstance(payload, dict):
            rendered = {tuple(item) for item in (payload.get("rendered") or ())}
            for region_x, region_z in rendered:
                self.preview_map.refresh_region(region_x, region_z)
            key = str(payload.get("key") or "")
            for region_x, region_z in payload.get("attempted") or ():
                token = (int(region_x), int(region_z), key)
                if (region_x, region_z) not in rendered and not payload.get("error"):
                    # 0 字节/全空气：记成负缓存，平移回来不再反复重试
                    self._terrain_skipped.add(token)
            if payload.get("error"):
                self._on_terrain_failed(payload["error"])
            elif payload.get("failures"):
                self._log(trp("地图局部渲染失败 {0} 次", int(payload["failures"])), "WARN")
        self.preview_map.update()

    def _on_terrain_failed(self, message):
        self._log(trp("地图局部渲染失败：{0}", message), "WARN")

    def _on_terrain_thread_finished(self):
        self._terrain_thread = None
        self._terrain_worker = None
        if self._terrain_queue and not self._busy:
            self._terrain_timer.start()

    # ---------------- 界面 ----------------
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
        self.scroll.setMinimumWidth(380)
        self.inner = QtWidgets.QWidget()
        self.inner.setObjectName("chunkInner")
        inner_layout = QtWidgets.QVBoxLayout(self.inner)
        inner_layout.setContentsMargins(0, 0, 6, 0)
        inner_layout.setSpacing(8)
        self.scroll.setWidget(self.inner)
        body.addWidget(self.scroll, 3)
        root.addLayout(body, 1)

        # ---- 存档与维度 ----
        self.dim_card = look.SectionFrame(tr("📁 存档与维度"), self._theme, self.inner)
        dim_layout = self._card_body(self.dim_card)

        world_row = QtWidgets.QHBoxLayout()
        world_row.setContentsMargins(0, 0, 0, 0)
        world_row.setSpacing(6)
        world_row.addWidget(self._row_label(tr("世界目录"), self.dim_card, 62))
        self.path_edit = RoundedLineEdit("", theme=self._theme, parent=self.dim_card)
        self.path_edit.setPlaceholderText(tr("存档里含 region/ 的那一层（通常是 saves/<世界名>）"))
        world_row.addWidget(self.path_edit, 1)
        self.browse_btn = GradientButton("📂", kind="neutral", theme=self._theme, height=30)
        self.browse_btn.setToolTip(tr("选择世界目录"))
        world_row.addWidget(self.browse_btn)
        dim_layout.addLayout(world_row)

        dim_row = QtWidgets.QHBoxLayout()
        dim_row.setContentsMargins(0, 0, 0, 0)
        dim_row.setSpacing(6)
        dim_row.addWidget(self._row_label(tr("维度"), self.dim_card, 62))
        self.dim_combo = QtWidgets.QComboBox(self.dim_card)
        self.dim_combo.setMinimumWidth(180)
        dim_row.addWidget(self.dim_combo, 1)
        self.refresh_dims_btn = GradientButton("🔄", kind="neutral", theme=self._theme,
                                               height=30)
        self.refresh_dims_btn.setToolTip(tr("重新发现这个存档里的维度"))
        dim_row.addWidget(self.refresh_dims_btn)
        dim_layout.addLayout(dim_row)

        self.dim_hint = QtWidgets.QLabel(self.dim_card)
        self.dim_hint.setWordWrap(True)
        dim_layout.addWidget(self.dim_hint)

        self.world_hint = QtWidgets.QLabel(self.dim_card)
        self.world_hint.setWordWrap(True)
        self.world_hint.hide()
        dim_layout.addWidget(self.world_hint)
        inner_layout.addWidget(self.dim_card)

        # ---- 过滤与预览 ----
        self.filter_card = look.SectionFrame(tr("🔎 过滤与预览"), self._theme, self.inner)
        filter_layout = self._card_body(self.filter_card)

        expr_row = QtWidgets.QHBoxLayout()
        expr_row.setContentsMargins(0, 0, 0, 0)
        expr_row.setSpacing(6)
        expr_row.addWidget(self._row_label(tr("表达式"), self.filter_card))
        self.expr_edit = RoundedLineEdit("", theme=self._theme, parent=self.filter_card)
        self.expr_edit.setPlaceholderText(tr("留空 = 只加载地形，不选中区块"))
        expr_row.addWidget(self.expr_edit, 1)
        self.preview_btn = GradientButton(tr("🔍 预览"), kind="add", theme=self._theme,
                                          height=30)
        self.preview_btn.setToolTip(tr("按表达式扫描这个维度，命中数写进下方统计"))
        expr_row.addWidget(self.preview_btn)
        filter_layout.addLayout(expr_row)

        self.expr_hint = QtWidgets.QLabel(self.filter_card)
        self.expr_hint.setWordWrap(True)
        self.expr_hint.setText(tr(
            '示例：DataVersion >= 3465 · Status = full · #Entities > 0 · '
            'InhabitedTime > 30m · Palette contains "minecraft:oak_log"；'
            '运算符只认大写 AND/OR，字段与比较符之间必须有空格，名字含下划线要加双引号。'
            '空表达式 = 只加载地形，不选中任何区块（要全选用「全选」）。'))
        filter_layout.addWidget(self.expr_hint)

        self.status_label = QtWidgets.QLabel(self.filter_card)
        self.status_label.setWordWrap(True)
        filter_layout.addWidget(self.status_label)
        inner_layout.addWidget(self.filter_card)

        # ---- 区块分布 ----
        self.map_card = look.SectionFrame(tr("🗺 区块分布"), self._theme, self)
        map_layout = self._card_body(self.map_card)
        self._build_render_controls(map_layout)
        self.preview_map = ChunkPreview(self._theme, self.map_card)
        map_layout.addWidget(self.preview_map, 1)
        self.map_status = QtWidgets.QLabel(self.map_card)
        self.map_status.setText(tr("方块: -, - · 区块: -, - · 区域: -, - · 比例: 1.00 · 已选: 0"))
        self.map_status.setWordWrap(True)
        map_layout.addWidget(self.map_status)
        legend = QtWidgets.QLabel(self.map_card)
        legend.setText(tr("白色 = 颜色表里没有的模组方块（与 MCA Selector 一致）"))
        legend.setWordWrap(True)
        map_layout.addWidget(legend)
        self.preview_map.setToolTip(
            tr("滚轮缩放 · 中键/Ctrl+左键平移 · 左键加选 · 右键取消 · Shift 连选"))
        self.map_card.setMinimumWidth(480)
        body.addWidget(self.map_card, 5)

        # ---- 选择 ----
        self.select_card = look.SectionFrame(tr("☑ 选择"), self._theme, self.inner)
        select_layout = self._card_body(self.select_card, horizontal=True)
        self.select_all_btn = GradientButton(tr("全选"), kind="neutral", theme=self._theme,
                                             height=28)
        self.select_all_btn.setToolTip(tr("把该维度所有已登记区块都选上（忽略表达式）"))
        select_layout.addWidget(self.select_all_btn)
        self.clear_sel_btn = GradientButton(tr("清空"), kind="neutral", theme=self._theme,
                                            height=28)
        select_layout.addWidget(self.clear_sel_btn)
        self.selection_label = QtWidgets.QLabel(tr("还没有选区"), self.select_card)
        select_layout.addWidget(self.selection_label, 1)
        inner_layout.addWidget(self.select_card)

        # ---- 操作 ----
        self.action_card = look.SectionFrame(tr("🛠 操作"), self._theme, self.inner)
        action_layout = self._card_body(self.action_card)

        delete_row = QtWidgets.QHBoxLayout()
        delete_row.setContentsMargins(0, 0, 0, 0)
        delete_row.setSpacing(6)
        self.delete_btn = GradientButton(tr("🗑 删除选中"), kind="danger", theme=self._theme,
                                         height=30)
        self.delete_btn.setToolTip(tr("先出计划再确认；可以顺便备份原区域文件"))
        delete_row.addWidget(self.delete_btn)
        self.backup_check = QtWidgets.QCheckBox(tr("先备份"), self.action_card)
        delete_row.addWidget(self.backup_check)
        self.backup_edit = RoundedLineEdit("", theme=self._theme, parent=self.action_card)
        self.backup_edit.setPlaceholderText(tr("备份目录（不能放在世界目录里）"))
        delete_row.addWidget(self.backup_edit, 1)
        self.backup_browse_btn = GradientButton("📂", kind="neutral", theme=self._theme,
                                                height=28)
        self.backup_browse_btn.setToolTip(tr("选择备份目录"))
        delete_row.addWidget(self.backup_browse_btn)
        action_layout.addLayout(delete_row)

        export_row = QtWidgets.QHBoxLayout()
        export_row.setContentsMargins(0, 0, 0, 0)
        export_row.setSpacing(6)
        self.export_btn = GradientButton(tr("📤 导出选中"), kind="neutral", theme=self._theme,
                                         height=30)
        self.export_btn.setToolTip(tr("导出成一个新的维度目录（out/region、entities、poi）"))
        export_row.addWidget(self.export_btn)
        self.export_edit = RoundedLineEdit("", theme=self._theme, parent=self.action_card)
        self.export_edit.setPlaceholderText(tr("导出目标目录（会被当成一个新的维度目录）"))
        export_row.addWidget(self.export_edit, 1)
        self.export_browse_btn = GradientButton("📂", kind="neutral", theme=self._theme,
                                                height=28)
        self.export_browse_btn.setToolTip(tr("选择导出目录"))
        export_row.addWidget(self.export_browse_btn)
        action_layout.addLayout(export_row)

        import_row = QtWidgets.QHBoxLayout()
        import_row.setContentsMargins(0, 0, 0, 0)
        import_row.setSpacing(6)
        import_row.addWidget(self._row_label(tr("来源"), self.action_card, 60))
        self.import_src_combo = QtWidgets.QComboBox(self.action_card)
        self.import_src_combo.setMinimumWidth(120)
        self.import_src_combo.setToolTip(
            tr("本存档里的维度；也可以用右侧「选择存档」挑外部目录"))
        import_row.addWidget(self.import_src_combo, 1)
        self.import_src_browse_btn = GradientButton(tr("📂"), kind="neutral",
                                                    theme=self._theme, height=28)
        self.import_src_browse_btn.setToolTip(
            tr("选择已导出的维度目录，或另一个存档的世界目录"))
        import_row.addWidget(self.import_src_browse_btn)
        self.import_scan_btn = GradientButton(tr("扫描源"), kind="neutral", theme=self._theme,
                                              height=28)
        self.import_scan_btn.setToolTip(tr("按上面的表达式扫描源维度，得到要导入的区块"))
        import_row.addWidget(self.import_scan_btn)
        self.import_count_label = QtWidgets.QLabel("", self.action_card)
        import_row.addWidget(self.import_count_label)
        action_layout.addLayout(import_row)

        import_row2 = QtWidgets.QHBoxLayout()
        import_row2.setContentsMargins(0, 0, 0, 0)
        import_row2.setSpacing(6)
        import_row2.addWidget(self._row_label(tr("偏移 x/y/z"), self.action_card, 84))
        self.offset_x = QtWidgets.QSpinBox(self.action_card)
        self.offset_x.setRange(-30000000, 30000000)
        # 水平方向按区块，垂直方向按区段移动
        self.offset_x.setSingleStep(16)
        self.offset_x.setMinimumWidth(78)
        self.offset_x.setMaximumWidth(88)
        import_row2.addWidget(self.offset_x)
        self.offset_y = QtWidgets.QSpinBox(self.action_card)
        self.offset_y.setRange(-2048, 2048)
        self.offset_y.setSingleStep(16)
        self.offset_y.setMinimumWidth(60)
        self.offset_y.setMaximumWidth(70)
        import_row2.addWidget(self.offset_y)
        self.offset_z = QtWidgets.QSpinBox(self.action_card)
        self.offset_z.setRange(-30000000, 30000000)
        self.offset_z.setSingleStep(16)
        self.offset_z.setMinimumWidth(78)
        self.offset_z.setMaximumWidth(88)
        import_row2.addWidget(self.offset_z)
        for spin in (self.offset_x, self.offset_y, self.offset_z):
            spin.setToolTip(tr("X、Y、Z 偏移都必须是 16 的倍数。"))
        import_row2.addStretch(1)
        action_layout.addLayout(import_row2)

        import_row3 = QtWidgets.QHBoxLayout()
        import_row3.setContentsMargins(0, 0, 0, 0)
        import_row3.setSpacing(6)
        self.overwrite_check = QtWidgets.QCheckBox(tr("覆盖已有"), self.action_card)
        import_row3.addWidget(self.overwrite_check)
        import_row3.addStretch(1)
        self.import_btn = GradientButton(tr("📥 导入"), kind="add", theme=self._theme,
                                         height=30)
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
        self.log_view = QtWidgets.QPlainTextEdit(self)
        self.log_view.setObjectName("chunkLog")
        self.log_view.setReadOnly(True)
        self.log_view.setUndoRedoEnabled(False)
        self.log_view.setLineWrapMode(QtWidgets.QPlainTextEdit.WidgetWidth)
        self.log_view.setMaximumBlockCount(MAX_LOG_LINES)
        self.log_view.setMinimumHeight(90)
        self.log_view.setMaximumHeight(150)
        log_font = QtGui.QFont(self.log_view.font())
        log_font.setFamily("Consolas")
        log_font.setPointSizeF(9.0)
        self.log_view.setFont(log_font)
        inner_layout.addWidget(self.log_view)

        # ---- 底栏 ----
        bar = QtWidgets.QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.addStretch(1)
        self.close_btn = QtWidgets.QPushButton(tr("✕ 关闭"), self)
        look.style_button(self.close_btn, "neutral")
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
        for widget in self.findChildren(GradientButton):
            widget.set_theme(self._theme)
        for widget in self.findChildren(RoundedLineEdit):
            widget.set_theme(self._theme)
        for widget in self.findChildren(look.SectionFrame):
            widget.set_theme(self._theme)
        self.preview_map.set_theme(self._theme)
        self._sync_card_margins()
        self._restyle_labels()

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
            self._show_world_hint(tr("⚠ 请选择世界目录（含 region/ 的那一层）"))
            return
        try:
            is_dir = Path(text).is_dir()
        except OSError:
            is_dir = False
        if not is_dir:
            self._reset_dimensions()
            self._show_world_hint(trp("⚠ 世界目录不存在：{0}", text))
            return
        entries = discover_dimensions(text)
        self._dimensions = list(entries or ())
        if not entries:
            self._reset_dimensions()
            self._show_world_hint(tr("⚠ 这个目录里没找到 region/、entities/ 或 poi/，请选存档里世界的那一层"))
            return
        self.world_hint.hide()
        self._fill_dimensions(entries, keep)

    # ---------------- 样式 ----------------
    def _apply_style(self):
        th = self._theme
        bg, fg = th.get("bg", "#f0f0f0"), th.get("fg", "#000000")
        entry_bg, entry_fg = th.get("entry_bg", "#ffffff"), th.get("entry_fg", "#000000")
        edge = look.entry_border(th)
        self.setStyleSheet(look.button_rules(th) + f"""
            QDialog {{ background: {bg}; }}
            QLabel {{ color: {fg}; }}
            QScrollArea {{ background: transparent; }}
            QWidget#chunkInner {{ background: transparent; }}
            QComboBox, QSpinBox {{
                background: {entry_bg}; color: {entry_fg};
                border: 1px solid {edge}; border-radius: 8px; padding: 0 6px; min-height: 24px;
            }}
            QCheckBox {{ color: {fg}; background: transparent; }}
            QPlainTextEdit#chunkLog {{
                background: {entry_bg}; color: {entry_fg};
                border: 1px solid {edge}; border-radius: 8px;
                font-family: Consolas, "Courier New", monospace; font-size: 9pt;
            }}
        """)
        self._restyle_labels()

    def _restyle_labels(self):
        muted = self._theme.get("muted_fg", "#6b6b6b")
        for label in (self.dim_hint, self.expr_hint, self.status_label, self.selection_label,
                      self.world_hint, self.import_count_label, self.map_status):
            label.setStyleSheet(
                "color: %s; background: transparent; font-size: 9pt;" % muted)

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
        self.dim_hint.setText(tr("还没有可用的维度"))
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
        if self._scan_dim and dim_dir and not _same_path(self._scan_dim, dim_dir):
            self._clear_selection(silent=True, keep_map=False)
        if self._import_scan is not None:
            self._import_scan = None
            self.import_count_label.setText("")
        self._refresh_actions()

    def _on_import_src_changed(self):
        if self._filling_dims:
            return
        # 换源之后旧扫描结果不能再用：它的 selection 来自另一个维度
        self._import_scan = None
        self.import_count_label.setText("")
        self._refresh_actions()

    def _on_world_text_changed(self):
        text = self.path_edit.text().strip()
        if text != self._loaded_world:
            # 路径改了但还没重新发现维度：旧维度条目立刻作废，
            # 否则删除 / 导出会按上一个存档的维度执行。
            self._loaded_world = text
            self._reset_dimensions()
            if text:
                self._show_world_hint(tr("世界目录已修改，按回车或点 🔄 重新发现维度"))
            else:
                self._show_world_hint(tr("⚠ 请选择世界目录（含 region/ 的那一层）"))
        self._refresh_actions()

    # ---------------- 选择状态 ----------------
    def _has_selection(self) -> bool:
        return (bool(self._selection_dump) and self._selection_count > 0
                and not self._selection_inverted)

    def _clear_selection(self, silent=False, keep_map=True):
        """清空选区。

        keep_map=True（用户点「清空」）：保留维度与贴图缓存，地图仍可直接框选；
        换维度 / 换世界时必须 keep_map=False，否则会拿上一个维度的地图继续编辑。
        """
        has_map = bool(keep_map and self._scan_dim)
        self._selection_dump = None
        self._selection_count = 0
        self._selection_inverted = False
        self.selection_label.setText(tr("还没有选区"))
        if has_map:
            from core.mca import Selection
            self._selection_obj = Selection()
            self.preview_map.set_editable(True)
            self.preview_map.set_selection_obj(self._selection_obj)
        else:
            self._scan_dim = ""
            self._selection_obj = None
            self.preview_map.clear()
        self._update_map_status()
        self._refresh_actions()
        if not silent:
            self._log(tr("已清空选区"))

    def _on_map_selection(self, x1, z1, x2, z2, selected, unit="chunk"):
        """地图上直接改选区：按下即写，拖动持续写，松手不提交。

        unit="region" 时 scale > 1.5，矩形两端是区域坐标；否则是区块坐标。
        """
        if self._busy or not self._scan_dim:
            return
        from core.mca import ChunkSet, Selection

        selection = self._selection_obj
        if selection is None:
            dump = self._selection_dump
            try:
                selection = Selection.load(dump) if isinstance(dump, dict) else Selection()
            except (TypeError, ValueError):
                selection = Selection()
        x1, x2 = sorted((int(x1), int(x2)))
        z1, z2 = sorted((int(z1), int(z2)))
        if unit == "region":
            for region_x in range(x1, x2 + 1):
                for region_z in range(z1, z2 + 1):
                    bits = ALL_CHUNK_BITS if selected != selection.inverted else 0
                    if bits:
                        selection.regions[(region_x, region_z)] = ChunkSet(bits)
                    else:
                        selection.regions.pop((region_x, region_z), None)
        else:
            selection.select_area(x1, z1, x2, z2, selected)

        self._selection_obj = selection
        self._selection_dump = selection.dump()
        self._selection_inverted = bool(selection.inverted)
        self._selection_count = int(selection.count()) if not selection.inverted else 0
        label = self._dim_label_for_dir(self._scan_dim)
        if selection.inverted:
            self.selection_label.setText(trp("已选 ∞（反选，{0}）", label))
        elif self._selection_count:
            self.selection_label.setText(
                trp("已选 {0} 个区块（{1}）", self._selection_count, label))
        else:
            self.selection_label.setText(tr("还没有选区"))
        self.preview_map.set_selection_obj(selection)
        self._update_map_status()
        self._refresh_actions()

    def _on_map_view_changed(self):
        # 缩放/平移后新露出来的区域，缓存里可能还没有：排进懒渲染队列
        if self._scan_dim and not self._busy:
            self._queue_visible_regions()

    def _on_map_hover(self, block_x, block_z):
        if block_x < -(1 << 30):
            self._hover_block = None
        else:
            self._hover_block = (int(block_x), int(block_z))
        self._update_map_status()

    def _update_map_status(self):
        if not hasattr(self, "map_status"):
            return
        if not self._scan_dim or self._hover_block is None:
            coords = tr("方块: -, - · 区块: -, - · 区域: -, -")
        else:
            bx, bz = self._hover_block
            coords = trp("方块: {0}, {1} · 区块: {2}, {3} · 区域: {4}, {5}",
                         bx, bz, bx >> 4, bz >> 4, bx >> 9, bz >> 9)
        if self._selection_obj is not None and self._selection_obj.inverted:
            chosen = "∞"
        else:
            chosen = str(self.preview_map.selection_count())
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
        self.clear_sel_btn.setEnabled(not busy and self._selection_dump is not None)
        self.delete_btn.setEnabled(not busy and has_sel)
        self.backup_check.setEnabled(not busy)
        self.backup_edit.setEnabled(not busy and self.backup_check.isChecked())
        self.backup_browse_btn.setEnabled(not busy and self.backup_check.isChecked())
        self.export_btn.setEnabled(
            not busy and has_sel and bool(self.export_edit.text().strip()))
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
        self._restore_button_labels()

    def _restore_button_labels(self):
        busy = bool(self._busy)
        action = str(self._busy_action or "")
        scanning = busy and action in ("preview", "select_all", "import_scan")
        self.preview_btn.setText(tr("扫描中…") if scanning else tr("🔍 预览"))
        self.delete_btn.setText(
            tr("删除中…") if busy and action in ("delete_plan", "delete") else tr("🗑 删除选中"))
        self.export_btn.setText(
            tr("导出中…") if busy and action in ("export_plan", "export") else tr("📤 导出选中"))
        self.import_btn.setText(
            tr("导入中…") if busy and action in ("import_plan", "import") else tr("📥 导入"))

    def _set_busy(self, busy, action=""):
        self._busy = bool(busy)
        self._busy_action = str(action or "") if busy else ""
        if busy:
            self.progress_bar.setRange(0, 0)
        else:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(0)
        self._refresh_actions()
        if busy:
            self._set_status(tr(_PHASE_TEXT.get(action, "正在处理…")))

    # ---------------- 状态与日志 ----------------
    def _set_status(self, text, kind=None):
        self.status_label.setText(str(text))
        color = self._theme.get("muted_fg", "#6b6b6b")
        if kind == "error":
            color = self._theme.get("fail_fg", "#c62828")
        elif kind == "ok":
            color = self._theme.get("ok_fg", self._theme.get("fg", "#000000"))
        self.status_label.setStyleSheet(
            "color: %s; background: transparent; font-size: 9pt;" % color)

    def _log(self, message, level="INFO"):
        text = str(message)
        if str(level).upper() != "INFO":
            text = "%s %s" % (str(level).upper(), text)
        self.log_view.appendPlainText("[%s] %s" % (time.strftime("%H:%M:%S"), text))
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
        self._import_scan = None
        self.import_count_label.setText("")
        self._refresh_actions()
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
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._on_thread_finished)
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

    def _on_thread_finished(self):
        self._thread = None
        self._worker = None
        pending, self._pending = self._pending, None
        if pending is not None:
            if self._closing:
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
        if action in ("preview", "terrain", "select_all", "import_scan"):
            self._set_busy(False)
            self._on_scan_done(data, action)
            return
        if action.endswith("_plan"):
            self._on_plan_done(data, action)
            return
        self._set_busy(False)
        self._on_op_done(data, action)

    @QtCore.Slot(str)
    def _on_task_failed(self, message):
        action = self._busy_action
        self._set_busy(False)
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
            # 地图即将切换为只读来源。此时不能沿用旧的目标选区删除或导出。
            self._clear_selection(silent=True, keep_map=False)
            self._terrain_queue.clear()
            self._import_scan = data
            self.import_count_label.setText(trp("源维度命中 {0} 个区块", count))
            source_dim = str(data.get("dim_dir") or "")
            self.preview_map.set_dimension(source_dim)
            self.preview_map.invalidate_tiles()
            self._terrain_skipped.clear()
            self.preview_map.set_selection(
                data.get("selection"),
                trp("来源：{0} · {1} 个区块", self._import_source_label(), count),
                editable=False)
            self._queue_visible_regions(source_dim)
            self._log(trp("源维度扫描：命中 {0} 个区块 · 不可读 {1} 个 · 坏区域 {2} 个",
                          count, unreadable, broken))
            self._log_scan_problems(data)
            self._refresh_actions()
            return

        selection = data.get("selection") or {}
        self._scan_dim = str(data.get("dim_dir") or "")
        self._selection_dump = dict(selection) if isinstance(selection, dict) else None
        self._selection_count = count
        self._selection_inverted = bool(self._selection_dump.get("inverted")) \
            if self._selection_dump else False
        from core.mca import Selection
        try:
            self._selection_obj = (Selection.load(self._selection_dump)
                                   if self._selection_dump else Selection())
        except (TypeError, ValueError):
            self._selection_obj = Selection()

        text = trp("命中 {0} 个区块 · 不可读 {1} 个 · 坏区域 {2} 个",
                   count, unreadable, broken)
        if data.get("needs_lz4"):
            text += tr("（有区块用了 LZ4，请安装 lz4 后重试）")
        label = self._dim_label_for_dir(self._scan_dim)
        # 重新扫描保留当前视角/缩放；换维度时 set_dimension 自己会重新居中。
        self.preview_map.set_dimension(self._scan_dim)
        self.preview_map.invalidate_tiles()
        self._terrain_skipped.clear()
        self._terrain_dim = self._scan_dim
        self.preview_map.set_editable(True)
        if action == "terrain":
            # 与 MCA Selector 一致：只是把地图画出来，不选中任何区块
            self._selection_dump = None
            self._selection_count = 0
            self._selection_inverted = False
            self._selection_obj = Selection()
            self.preview_map.set_selection_obj(self._selection_obj)
            self._set_status(trp("地形已加载 · 共 {0} 个区块（未选中）", count))
            self.selection_label.setText(tr("还没有选区"))
            self._log(trp("加载地图：{0} 个区块 · 不可读 {1} 个 · 坏区域 {2} 个",
                          count, unreadable, broken))
            self._queue_visible_regions(self._scan_dim)
            self._log_scan_problems(data)
            self._refresh_actions()
            return
        self.preview_map.set_selection_obj(self._selection_obj)
        if action == "select_all":
            self._set_status(tr("已全选") + " · " + text)
            self.selection_label.setText(trp("已选 {0} 个区块（{1}）", count, tr("全选")))
            self._log(trp("已全选：命中 {0} 个区块 · 不可读 {1} 个 · 坏区域 {2} 个",
                          count, unreadable, broken))
        else:
            self._set_status(text)
            self.selection_label.setText(trp("已选 {0} 个区块（{1}）", count, label))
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

    def _session_lock_present(self) -> bool:
        world = self.path_edit.text().strip()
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

    def _delete_plan_text(self, plan):
        dim_label = self._current_dim_label()
        lines = [
            trp("将删除 {0} 个区块，涉及 {1} 个区域文件。",
                int(plan.get("deleted") or 0), len(plan.get("files") or [])),
            trp("维度：{0}", dim_label),
            self._backup_plan_text(),
            tr("⚠ 部分区域文件删空后会直接消失。"),
        ]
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
        if self._session_lock_present():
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
        if kind == "delete":
            ok = self._ask_plan(tr("确认删除"), self._delete_plan_text(data))
        elif kind == "export":
            ok = self._ask_plan(tr("确认导出"), self._export_plan_text(data))
        else:
            ok = self._ask_plan(tr("确认导入"), self._import_plan_text(data))
        if not ok:
            self._set_busy(False)
            self._log(trp("已取消{0}", self._action_name(kind)))
            return
        worker = self._build_real_worker(kind)
        if worker is None:
            self._set_busy(False)
            self._set_status(tr("任务参数已失效，请重新操作"), "error")
            return
        self._chain(worker, kind)

    def _build_real_worker(self, kind):
        dim = self.current_dim_dir()
        if kind == "delete":
            if not dim or not self._has_selection():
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

        if kind == "import":
            self._import_scan = None
            self.import_count_label.setText("")
        self.refresh_dimensions()
        # 写入失败前可能已经保存部分文件，必须让地图重新读取磁盘内容。
        if kind != "import" or imported or data.get("files"):
            self._auto_rescan()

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
            self._chain(ChunkTerrainPreviewWorker(dim), "terrain")
            return
        self._chain(ChunkScanWorker(
            dim, expression, render=False,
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
            self._start_worker(ChunkTerrainPreviewWorker(dim), "terrain")
            return
        if not select_all and not self._check_expression():
            return
        action = "select_all" if select_all else "preview"
        # 表达式预览只需要选区，地图交给可见区域懒渲染；render=True 会把
        # 整个维度重新渲染一遍，比 Java 版慢一个数量级。
        self._start_worker(ChunkScanWorker(
            dim, expression, render=False,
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
        if self._selection_inverted:
            self._set_status(tr("反选状态下不能删除，请先清空并重新预览"))
            return
        if not self._has_selection():
            self._set_status(tr("还没有选区"))
            return
        if self._scan_dim and not _same_path(self._scan_dim, dim):
            self._set_status(tr("当前选区不属于这个维度，请重新预览"))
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
        if not self._import_scan or int(self._import_scan.get("count") or 0) <= 0 or not dump:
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
        self._closing = False
        super().showEvent(event)

    def closeEvent(self, event):
        """关窗只是隐藏：任务线程照常收尾，结果回到隐藏的窗口（下次打开还在）。

        不在 closeEvent 里 quit/wait —— 在跑的任务会把主线程卡住甚至死锁；
        线程由模块级 _LIVE_THREADS 兜着，退出时统一 wait_all_workers。
        """
        self._closing = True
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
