"""模组与配置清单的 Qt 放大查看窗口。后台工作进程负责批量 JAR 解析。"""

from __future__ import annotations

from html import escape
import importlib.util
import re
import sys
import threading
import time
import webbrowser
from functools import lru_cache
from pathlib import Path

# 开发期兜底：项目目录或仓库根目录下解压的 PySide6（正式使用应当 pip install PySide6）
try:
    _HAS_PYSIDE = importlib.util.find_spec("PySide6") is not None
except Exception:                            # pragma: no cover
    _HAS_PYSIDE = False
if not _HAS_PYSIDE:                          # pragma: no cover
    for _cand in (Path(__file__).resolve().parent.parent / "_qt",
                  Path(__file__).resolve().parent.parent.parent / "_qt"):
        if (_cand / "PySide6").is_dir() and str(_cand) not in sys.path:
            sys.path.insert(0, str(_cand))
            break

from PySide6 import QtCore, QtGui, QtWidgets   # noqa: E402
from shiboken6 import isValid                                   # noqa: E402

from core.scanner import (iter_mod_details,                      # noqa: E402
                          guess_tags, split_cn_name,
                          detect_instance_env)
from core.migrator import _is_safe_path                          # noqa: E402
from core import mod_identify                                       # noqa: E402
from core.mod_search import (fetch_icon,                                 # noqa: E402
                             fetch_project_latest,
                             fetch_project_latest_curseforge,
                             format_downloads,
                             normalize_online_version,
                             categories_cn)
from utils.helpers import (get_icon_path, style_window_hwnd, text_delta,  # noqa: E402
                           trace_exc, trace_line)
from utils.i18n import tr, trf, trp                                 # noqa: E402
from ui.qt_data_colors import DataHighlighter, DataLabel, ink
from ui.qt_win import fit_window, timer_hooks                          # noqa: E402
from ui.qt_frame_anim import FrameAnim, TransitionInput, draw_slide, translate_slide  # noqa: E402
from ui.qt_gpu import PaintWidget                                      # noqa: E402
from ui.qt_project_art import PageEntrance                 # noqa: E402
from ui import qt_button_icons                             # noqa: E402
from ui import qt_mod_style as mod_style                   # noqa: E402
from ui.qt_scenery import Scenery                          # noqa: E402
from utils import fx                                        # noqa: E402
# 滚轮缓动的帧节奏：跟随显示器刷新率（本机 4ms），动画期间把系统定时器精度提到 1ms。
# 只 import 模块、不 from ... import frame_ms：测试里要 monkeypatch 它做 12ms/4ms 对照。
from utils import anim                                              # noqa: E402
# 页签：设置窗口那套圆角药丸的 Qt 版（两边长得一样，才是同一套控件）

ROLE_ITEM = QtCore.Qt.UserRole + 1     # 让委托直接拿到 Entry 对象
# 高度固定才开得齐 uniformItemSizes（不等高的话滚动范围要逐行问 sizeHint）。
CARD_H = 78
CARD_GLIDE_S = 0.120  # 每格三分之二张，兼顾连续翻阅和单帧位移
CARD_MARGIN = 5
ICON_PX = 48
RADIUS = 12

# Qt 主界面直接建窗时可能沿用系统双击间隔。卡片单独使用项目设定的上限。
DOUBLE_CLICK_MS = 175
DOUBLE_CLICK_SLOP = 6       # 两次点击的位移阈值（px），超过就不算同一次双击


def _qt_valid(obj):
    # shiboken6.isValid(None) 也返回 True。构造和销毁期间子控件可能还没有或已经清空。
    return obj is not None and isValid(obj)


# 放大查看支持 Ctrl+V 粘贴文件；主窗口清单也支持直接拖放。
TAG_COLORS = {
    "Fabric": ("#dbb69b", "#3b2c22"),
    "Quilt": ("#8b5cf6", "#ffffff"),
    "NeoForge": ("#f16436", "#ffffff"),
    "Forge": ("#5b6e7f", "#ffffff"),
    "客户端": ("#2f7fd1", "#ffffff"),
    "服务端": ("#2e7d32", "#ffffff"),
    "通用": ("#6b7280", "#ffffff"),
    # 差异扫描窗口卡片上的状态 chip（和它的状态圆点同色系）
    "新增": ("#2e7d32", "#ffffff"),
    "更新": ("#e65100", "#ffffff"),
    "降级": ("#c62828", "#ffffff"),
    "目标独有": ("#546e7a", "#ffffff"),
    # 联网搜索的"平台来源"：和表格「来源」列同色，卡片上也要一眼能认
    "Modrinth": ("#1bd96a", "#08301a"),
    "CurseForge": ("#f16436", "#ffffff"),
}
_TAG_FALLBACK = [("#7c6cf0", "#ffffff"), ("#0ea5a4", "#ffffff"), ("#c2410c", "#ffffff"),
                 ("#4d7c0f", "#ffffff"), ("#a21caf", "#ffffff"), ("#0369a1", "#ffffff")]


def available() -> bool:
    """PySide6 是否可用（本模块能 import 就说明可用）。"""
    return True


def _set_window_icon(window):
    """独立子窗使用与主窗口相同的图标。"""
    path = get_icon_path()
    if path:
        window.setWindowIcon(QtGui.QIcon(path))


# --------------------------------------------------------------------------- #
# 颜色工具
# --------------------------------------------------------------------------- #
def _rgb(color) -> tuple:
    c = QtGui.QColor(color)
    return c.red(), c.green(), c.blue()


def _hex(rgb) -> str:
    r, g, b = (max(0, min(255, int(v))) for v in rgb)
    return "#%02x%02x%02x" % (r, g, b)


@lru_cache(maxsize=512)
def _mix(c1, c2, t: float) -> str:
    """把 c2 按比例 t 混进 c1（t=0 全是 c1，t=1 全是 c2）。"""
    a, b = _rgb(c1), _rgb(c2)
    return _hex(tuple(a[i] + (b[i] - a[i]) * t for i in range(3)))


def _qcolor(color, alpha: int = 255) -> QtGui.QColor:
    c = QtGui.QColor(color)
    c.setAlpha(alpha)
    return c


def _fail_red(theme: dict) -> str:
    """"缺失 / 失败"用的红。

    以前这里是 `theme.get("danger_fg", "#8b0000")` —— 主题里根本没有 `danger_fg`，
    于是永远落到 #8b0000（暗红），在浅色背景上发褐、深色主题下更是几乎看不见。
    现在按主题明暗取鲜红，和开关卡片上的警示红同一档。
    """
    try:
        if _is_dark(theme):
            return "#ff6b6b"
    except Exception:
        pass
    return "#e53935"


def _is_dark(theme: dict) -> bool:
    """主题是不是深色（按背景亮度算，和 Tk 侧 is_dark_theme 同一判据）。"""
    try:
        c = QtGui.QColor(theme.get("bg", "#ffffff"))
        return (c.red() * 0.299 + c.green() * 0.587 + c.blue() * 0.114) < 128
    except Exception:
        return False


def _tag_color(tag: str) -> tuple:
    if tag in TAG_COLORS:
        return TAG_COLORS[tag]
    return _TAG_FALLBACK[sum(map(ord, str(tag))) % len(_TAG_FALLBACK)]


_LOADER_LABELS = {"fabric": "Fabric", "forge": "Forge",
                  "neoforge": "NeoForge", "quilt": "Quilt"}


def _loader_label(slug) -> str:
    """加载器 slug → 界面上的写法（fabric → Fabric）。认不出来就原样返回。"""
    s = str(slug or "").strip()
    return _LOADER_LABELS.get(s.lower(), s)


# --------------------------------------------------------------------------- #
# 扫描（在工作线程里跑，只碰磁盘和纯函数）
# --------------------------------------------------------------------------- #
def resolve_entry(entry: str, is_mod: bool, mods_dir, config_dir):
    """解析清单条目为磁盘对象：模组=jar，config=配置目录下的相对路径。"""
    p = Path(entry)
    if is_mod:
        if p.is_file() and p.suffix.lower() == ".jar":
            return p
        if mods_dir is not None:
            cand = mods_dir / p.name if (p.suffix == "" and p.name) else mods_dir / entry
            if cand.is_file():
                return cand
        return None
    if config_dir is not None:
        cand = config_dir / entry if not p.is_absolute() else p
        if cand.exists():
            return cand
    return None


def _inspect_entry(entry, is_mod, mods_dir, config_dir, source_path):
    """只检查路径和文件大小。缺失条目也要清掉上次扫描的详情。"""
    base = {"status": "❌ 缺失", "name": Path(entry).name or entry, "path": str(entry),
            "type": "?", "modid": "?", "version": "?", "size": "?", "cn": "", "desc": "",
            "disp": "", "tags": [], "tags_online": False, "icon_path": None}
    if is_mod:
        base["cn"], _ = split_cn_name(base["name"])
    elif source_path:
        base["path"] = str(Path(source_path) / "config" / entry)
    try:
        obj = resolve_entry(entry, is_mod, mods_dir, config_dir)
        if obj is not None:
            size = round(obj.stat().st_size / 1024, 1) if obj.is_file() else ""
            base.update(status="✅ 存在", name=obj.name, path=str(obj), size=size)
            if not is_mod:
                base.update(type=tr("文件夹") if obj.is_dir() else tr("文件"), modid="", version="")
    except (OSError, ValueError):
        pass
    return base


def _mod_details(info, icon_path):
    desc = str(info.get("description", "") or "").replace("\n", " ").strip()
    base_tags = ([info["mod_type"]] if info.get("mod_type") in ("Fabric", "Forge") else [])
    if info.get("env"):
        base_tags.append(info["env"])
    tags = guess_tags(desc, info.get("name", ""), info.get("modid", ""))
    return {"type": info.get("mod_type", "?"), "modid": info.get("modid", "?"),
            "version": info.get("version", "?"), "disp": str(info.get("name") or "").strip(),
            "desc": "" if desc in ("无", "未知") else tr(desc), "tags": base_tags + tags,
            "tags_online": False, "icon_path": icon_path}, base_tags


class _ScanSignals(QtCore.QObject):
    batch = QtCore.Signal(object, object)  # 本轮取消标记、[(Entry, 数据, 是否完成)]
    environment = QtCore.Signal(object, object)


class _ScanTask(QtCore.QRunnable):
    def __init__(self, items, ctx, signals, cancel, detect_env):
        super().__init__()
        self.items = list(items)
        self.ctx = ctx
        self.signals = signals
        self.cancel = cancel
        self.detect_env = detect_env

    def run(self):
        try:
            self._scan()
        except Exception:
            # 意外 I/O 或解析故障也要让本批退出“检测中”，保留已收到的结果。
            if not self.cancel.is_set():
                trace_exc("qt_big_view", "scan")
                self.signals.batch.emit(self.cancel, [(it, {}, True) for it in self.items])

    def _scan(self):
        # 先让整份清单的存在性落定，读 JAR 和可选的联网查标签都排在后面。
        ctx = self.ctx
        mods = []
        batch = []
        for item in self.items:
            if self.cancel.is_set():
                return
            data = _inspect_entry(item.entry, ctx["is_mod"], ctx["mods_dir"],
                                  ctx["config_dir"], ctx["source_path"])
            needs_details = ctx["is_mod"] and data["status"] == "✅ 存在"
            if needs_details:
                mods.append((item, data["path"]))
            batch.append((item, data, not needs_details))
            if len(batch) == 32:
                self.signals.batch.emit(self.cancel, batch)
                batch = []
        if batch:
            self.signals.batch.emit(self.cancel, batch)

        if self.detect_env and not self.cancel.is_set():
            try:
                env = detect_instance_env(ctx["source_path"])
            except Exception:
                trace_exc("qt_big_view", "detect_instance_env")
            else:
                self.signals.environment.emit(self.cancel, env)
        if not mods or self.cancel.is_set():
            return
        details = iter_mod_details(path for _, path in mods)
        online = []
        batch = []
        for (item, path), (info, icon) in zip(mods, details):
            if self.cancel.is_set():
                return
            data, base_tags = _mod_details(info, icon)
            if ctx["online_tags"]:
                online.append((item, path, info, base_tags))
            batch.append((item, data, not ctx["online_tags"]))
            if len(batch) == 8:
                self.signals.batch.emit(self.cancel, batch)
                batch = []
        if batch:
            self.signals.batch.emit(self.cancel, batch)
        if online and not self.cancel.is_set():
            # 沿用两路并发。联网慢时，其余卡片仍能先显示本地名称和图标。
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=2) as pool:
                for _ in pool.map(self._online_tags, online):
                    if self.cancel.is_set():
                        break

    def _online_tags(self, request):
        if self.cancel.is_set():
            return
        item, path, info, base_tags = request
        data = {}
        try:
            from core.mod_search import fetch_categories_cached
            cats = fetch_categories_cached(info.get("modid") or Path(path).stem,
                                           modid=info.get("modid", ""), name=info.get("name", ""))
            if cats:
                data = {"tags": base_tags + cats, "tags_online": True}
        except Exception:
            pass
        if not self.cancel.is_set():
            self.signals.batch.emit(self.cancel, [(item, data, True)])


# --------------------------------------------------------------------------- #
# 数据
# --------------------------------------------------------------------------- #
class Entry:
    """一条清单条目。sel_t = 选中动画进度(0..1)，pop_t = 进场/退场进度(0..1)，都由委托绘制使用。"""
    __slots__ = ("entry", "key", "is_new", "checked", "sel_t", "pop_t", "failed", "status",
                 "name", "path", "type", "modid", "version", "size", "cn", "disp", "desc",
                 "tags", "tags_online", "icon_path", "scanned")

    def __init__(self, entry: str, is_new: bool = False):
        self.entry = entry
        self.key = Path(entry).name.lower()
        self.is_new = is_new
        self.checked = False
        self.sel_t = 0.0
        self.pop_t = 1.0            # 1=完全就位；新加的会先被设成 0，再动画到 1
        self.failed = False         # 迁移/扫描时报过错（主界面标红的那几条，见 _refresh_failed）
        self.status = "…"
        self.name = Path(entry).name or entry
        self.path = str(entry)
        self.type = "?"
        self.modid = "?"
        self.version = "?"
        self.size = "?"
        self.cn = ""
        self.disp = ""
        self.desc = ""
        self.tags = []
        self.tags_online = False
        self.icon_path = None
        self.scanned = False

    def apply(self, meta: dict, complete=True):
        for k, v in meta.items():
            if k in Entry.__slots__ or k in ("status", "name", "path", "type", "modid",
                                              "version", "size", "cn", "disp", "desc",
                                              "tags", "tags_online", "icon_path"):
                setattr(self, k, v)
        self.scanned = complete

    # ---- 卡片显示用的派生字段 ----
    @property
    def title(self) -> str:
        return (self.cn or "").strip() or (self.disp or "").strip() or self.name

    @property
    def subtitle(self) -> str:
        cn = (self.cn or "").strip()
        disp = (self.disp or "").strip()
        if cn and disp and disp != cn:
            return disp
        if cn and not disp and self.name != cn:
            return self.name
        return ""


class Store(QtCore.QObject):
    """清单数据 + 当前显示顺序 + 选中集合。"""
    reset = QtCore.Signal()             # 顺序/搜索/排序变化：整表重载
    row_data = QtCore.Signal(int)       # 显示行号，某行数据变了
    # 末尾增删走增量时用（别整份 reset）：范围为**显示顺序**里的行号
    rows_inserted = QtCore.Signal(int, int)
    rows_removed = QtCore.Signal(int, int)
    jars_ready = QtCore.Signal(object)

    def __init__(self, entries, is_mod, source_path, online_tags, parent=None):
        super().__init__(parent)
        self.is_mod = is_mod
        self.source_path = source_path or ""
        self.online_tags = online_tags
        self.items = [Entry(e) for e in entries]
        self.order = list(range(len(self.items)))
        self._pos = {id(it): i for i, it in enumerate(self.items)}
        self.query = ""
        self.sort_col = None
        self.sort_rev = False
        sp = Path(self.source_path) if self.source_path else None
        self.mods_dir = (sp / "mods") if (sp and is_mod) else None
        self.config_dir = (sp / "config") if (sp and not is_mod) else None
        self._signals = _ScanSignals()
        self._signals.batch.connect(self._on_scanned)
        self._cancel = threading.Event()
        self._pending = set()
        self._dirty = set()

    # ---- 查询 ----
    def ctx(self) -> dict:
        return {"is_mod": self.is_mod, "mods_dir": self.mods_dir,
                "config_dir": self.config_dir, "online_tags": self.online_tags,
                "source_path": self.source_path}

    def at(self, row: int) -> Entry:
        return self.items[self.order[row]]

    def row_of(self, item) -> int:
        """item 在当前显示顺序里的行号（-1 = 被搜索/过滤隐藏了）。
        O(1)：扫描结果是一条一条回来的，用 list.index 的话三千条模组就是平方级。"""
        return self._pos.get(id(item), -1)

    # ---- 顺序 / 排序 / 搜索 ----
    def rebuild(self):
        q = self.query.strip().lower()
        idxs = list(range(len(self.items)))
        if q:
            idxs = [i for i in idxs
                    if q in self.items[i].entry.lower() or q in self.items[i].name.lower()]
        if self.sort_col is not None:
            idxs.sort(key=self._sort_key(self.sort_col), reverse=self.sort_rev)
        self.order = idxs
        self._pos = {id(self.items[i]): r for r, i in enumerate(idxs)}
        self._dirty.clear()             # reset 会把整个模型刷一遍，攒着的就没用了
        self.reset.emit()

    def _sort_key(self, col):
        def key(i):
            it = self.items[i]
            if col == "status":
                return {"✅ 存在": 0, "❌ 缺失": 1}.get(it.status, 2)
            if col == "size":
                try:
                    return float(it.size)
                except (TypeError, ValueError):
                    return -1.0
            v = getattr(it, col, "") or ""
            return str(v).lower()
        return key

    def set_sort(self, col, rev):
        self.sort_col, self.sort_rev = col, rev
        self.rebuild()

    def set_query(self, text):
        self.query = text or ""     # 只改显示范围，选中态一律保留
        self.rebuild()

    # ---- 扫描 ----
    def _start_scan(self, items, *, detect_env=False):
        if not items:
            return
        self._pending.update(id(it) for it in items)
        task = _ScanTask(items, self.ctx(), self._signals, self._cancel, detect_env)
        QtCore.QThreadPool.globalInstance().start(task)

    def cancel_scan(self):
        self._cancel.set()
        self._pending.clear()
        self._dirty.clear()

    def scan_all(self):
        self.cancel_scan()
        self._cancel = threading.Event()
        for it in self.items:
            it.scanned = False
        self._start_scan(self.items, detect_env=bool(self.source_path))

    @staticmethod
    def jar_of(item):
        return item.path if item.status == "✅ 存在" else ""

    def _on_scanned(self, cancel, batch):
        if cancel.is_set():
            return
        for item, meta, complete in batch:
            item.apply(meta, complete)
            if complete:
                self._pending.discard(id(item))
            self._dirty.add(id(item))
        if self.is_mod:
            paths = [item.path for item, meta, _ in batch if meta.get("status") == "✅ 存在"]
            if paths:
                self.jars_ready.emit(paths)

    def take_dirty(self) -> set:
        """取走这轮攒下的"数据变了"的条目 id（取完即清空）。"""
        out = self._dirty
        self._dirty = set()
        return out

    @property
    def scanning(self) -> bool:
        return bool(self._pending)

    # ---- 选中 ----
    def toggle(self, row: int) -> bool:
        if not (0 <= row < len(self.order)):
            return False
        it = self.items[self.order[row]]
        self.set_checked(row, not it.checked)
        return it.checked

    def set_checked(self, row: int, value: bool):
        """直接设定选中态（同文件名条目共享，与 Tk 版一致）。"""
        if not (0 <= row < len(self.order)):
            return
        it = self.items[self.order[row]]
        it.checked = bool(value)
        for other in self.items:
            if other is not it and other.key == it.key:
                other.checked = it.checked

    def checked_all(self, on: bool, visible_only: bool = False):
        rng = self.order if visible_only else range(len(self.items))
        for i in rng:
            self.items[i].checked = on

    def invert(self, visible_only: bool = True):
        rng = self.order if visible_only else range(len(self.items))
        for i in rng:
            self.items[i].checked = not self.items[i].checked

    def selected_items(self) -> list:
        return [it for it in self.items if it.checked]

    def counts(self) -> tuple:
        total = len(self.items)
        sel = sum(1 for it in self.items if it.checked)
        ok = sum(1 for it in self.items if it.status == "✅ 存在")
        miss = sum(1 for it in self.items if it.status == "❌ 缺失")
        return total, len(self.order), sel, ok, miss

    def overview_colors(self, theme=None) -> list:
        """右侧总览条的配色：**每个当前显示的行**一个颜色（顺序 = 屏幕上的顺序）。

        "正常"的行给 `(色, 半透明)` 淡下去（存在 → 绿、未检测 → 灰），
        原色按优先级显示：缺失或失败红、勾选蓝、新加橙。
        """
        th = dict(theme or {})
        选 = th.get("card_sel_bar", "#2f7fd1")
        缺 = th.get("fail_fg", "#c62828")
        在 = th.get("ok_fg", "#2e7d32")
        新 = th.get("warn_fg", "#e65100")
        灰 = th.get("muted_fg", "#9e9e9e")
        淡 = OverviewBar._ALPHA_DIM
        出 = []
        for i in self.order:
            it = self.items[i]
            if it.status == "❌ 缺失" or it.failed:
                出.append(缺)
            elif it.checked:
                出.append(选)
            elif it.is_new:
                出.append(新)
            elif it.status == "✅ 存在":
                出.append((在, 淡))            # 正常：半透明，当背景
            else:
                出.append((灰, 淡))            # 还没检测：也淡
        return 出

    # ---- 增删 ----
    def remove_selected(self) -> int:
        keep = [it for it in self.items if not it.checked]
        n = len(self.items) - len(keep)
        self.items = keep
        self.entries_changed()
        return n

    def remove_one(self, row: int) -> bool:
        if not (0 <= row < len(self.order)):
            return False
        self.items.pop(self.order[row])
        self.entries_changed()
        return True

    def add_entries(self, paths) -> int:
        have = {it.entry for it in self.items}
        new = [p for p in paths if p not in have]
        if not new:
            return 0
        self.items.extend(Entry(p, is_new=True) for p in new)
        self.entries_changed()
        self._start_scan(self.items[-len(new):])
        return len(new)

    def entries_changed(self):
        self.rebuild()

    def set_entries(self, entries):
        """主界面清单变了：换成新内容（实时重载）。返回 (行数, 有没有变化)。

        还存在的条目**复用原来的对象** —— 勾选态、扫描出来的元数据、图标都留着；
        只有新来的条目才重新起扫描。这样"主界面加了两行"不会让已经扫好的上千条重扫。

        两个省时间的点：
        · 内容跟现在一模一样就直接返回。子进程每次收到的都是完整清单（包括它自己刚
          写回的那一趟），不早退的话每次都要白白重排重画一遍。
        · 改动集中在**一整段**（末尾加一行、中间删一行、改一行、粘一段）且当前没有
          搜索词和排序时走增量插入/删除 —— 整份 reset 会让视图把可见区域整个重排重画
          （1000 条实测：reset 19.6ms + 重画，增量是 0.4ms）。
        """
        新 = [str(e) for e in (entries or []) if str(e).strip()]
        当前 = [it.entry for it in self.items]
        if 新 == 当前:
            return len(self.items), False
        if not (self.query or "").strip() and self.sort_col is None and self.order == list(range(len(当前))):
            # 公共前/后缀：夹在中间那一段才是真正变了的部分
            前 = 0
            while 前 < len(当前) and 前 < len(新) and 当前[前] == 新[前]:
                前 += 1
            后 = 0
            while (后 < len(当前) - 前 and 后 < len(新) - 前
                   and 当前[len(当前) - 1 - 后] == 新[len(新) - 1 - 后]):
                后 += 1
            删数 = len(当前) - 前 - 后
            增数 = len(新) - 前 - 后
            if 增数 or 删数:
                # 被换掉的那一段里，文本还留着的条目**复用原对象** —— 勾选态、
                # 扫描结果、图标都别丢（换顺序、改一行都是这种）
                池 = {}
                for it in self.items[前:前 + 删数]:
                    池.setdefault(it.entry, []).append(it)
                del self.items[前:前 + 删数]
                插入, 待扫 = [], []
                for e in 新[前:前 + 增数]:
                    复用 = 池.get(e)
                    if 复用:
                        插入.append(复用.pop(0))
                    else:
                        it = Entry(e)
                        插入.append(it)
                        待扫.append(it)
                self.items[前:前] = 插入
                self.order = list(range(len(self.items)))
                self._pos = {id(it): r for r, it in enumerate(self.items)}
                if 增数 == 删数:
                    # 行数没变（改内容/换顺序）：只告诉视图"这几行数据变了"，
                    # 连布局和滚动条都不用动
                    for r in range(前, 前 + 增数):
                        self.row_data.emit(r)
                else:
                    if 删数:
                        self.rows_removed.emit(前, 前 + 删数 - 1)
                    if 增数:
                        self.rows_inserted.emit(前, 前 + 增数 - 1)
                self._start_scan(待扫)
                return len(self.items), True
        # 其余情况（中间改/重排/有过滤）：整份重建
        旧 = {}
        for it in self.items:
            旧.setdefault(it.entry, it)
        items, 待扫 = [], []
        用过 = set()
        for e in 新:
            it = 旧.get(e)
            if it is None or id(it) in 用过:
                # 没有过的条目，或同一条重复出现：另造一个（_pos 是按 id 索引的，
                # 同一个对象不能在一份清单里出现两次）
                it = Entry(e)
                待扫.append(it)
            else:
                用过.add(id(it))
            items.append(it)
        self.items = items
        self.entries_changed()
        self._start_scan(待扫)
        return len(items), True

    def entry_texts(self) -> list:
        return [it.entry for it in self.items]


# --------------------------------------------------------------------------- #
# 控件：带动画的按钮
# --------------------------------------------------------------------------- #
def _style_view_palette(view, th: dict):
    """给表格/列表配色走调色板。

    **绝不能给视图设 QSS**：实测 `QTableView` 一旦有样式表，Qt 就用不了"位图滚动"
    （blit 已画好的视口、只补新露出的那条）快路径，滚一步整块重绘 —— 26px 一步从
    5.2ms 变成 35.4ms（6.8 倍），滚轮动画直接被拖到 ~20fps。表头自己的 QSS 是安全的。
    """
    pal = view.palette()
    pal.setColor(QtGui.QPalette.Base, QtGui.QColor(th.get("bg", "#ffffff")))
    pal.setColor(QtGui.QPalette.Text, QtGui.QColor(th.get("fg", "#000000")))
    pal.setColor(QtGui.QPalette.Highlight, QtGui.QColor(th.get("card_sel_bg", "#d4e6f8")))
    pal.setColor(QtGui.QPalette.HighlightedText,
                 QtGui.QColor(th.get("card_sel_fg", "#0d3d63")))
    view.setPalette(pal)
    # 视口（QAbstractScrollArea 的 viewport）**有自己的一份调色板**，只改 view 不动它，
    # 换主题后表格主体会保持旧底色（深色窗口里一大块白，实测踩过）。必须一起设。
    vp = view.viewport()
    if vp is not None:
        vp.setPalette(pal)
        vp.update()


def _边的颜色(th):

    """描边色：主题里没有 border 键，从底色往字色混 20% 推一个（深浅都合适）。"""

    bg = QtGui.QColor(th.get("bg") or "#2e2e2e")

    fg = QtGui.QColor(th.get("fg") or "#ffffff")

    if not bg.isValid():

        bg = QtGui.QColor("#2e2e2e")

    if not fg.isValid():

        fg = QtGui.QColor("#ffffff")

    c = QtGui.QColor(int(bg.red() + (fg.red() - bg.red()) * 0.20),

                     int(bg.green() + (fg.green() - bg.green()) * 0.20),

                     int(bg.blue() + (fg.blue() - bg.blue()) * 0.20))

    return c.name()





def _输入底色(th):

    """输入框/下拉框的底色：主题里有 entry_bg 就用它（浅色是 #ffffff，深色 #3e3e3e）。"""

    return th.get("entry_bg") or th.get("card_bg") or "#2a2a2a"





def _entry_qss(th):

    """搜索框：圆角、留内边距、无 3D 边框（Qt 默认那种立体边太旧）。"""

    return (

        "QLineEdit {"

        "  background: %s; color: %s;"

        "  border: 1px solid %s; border-radius: 8px;"

        "  padding-left: 12px; padding-right: 10px;"

        "  selection-background-color: %s;"

        "}"

        "QLineEdit:focus { border: 1px solid %s; }"

    ) % (_输入底色(th),

         th.get("fg", "#eaeaea"),

         _边的颜色(th),

         th.get("card_sel_bg", "#d4e6f8"),

         th.get("card_sel_bar") or th.get("accent_bg", "#2f7fd1"))





def _combo_qss(th):

    """下拉框：和搜索框同一套圆角 / 边框，别一个圆的一个方的一个立体的。"""

    return (

        "QComboBox {"

        "  background: %s; color: %s;"

        "  border: 1px solid %s; border-radius: 8px;"

        "  padding: 2px 10px;"

        "}"

        "QComboBox:hover { border: 1px solid %s; }"

        "QComboBox::drop-down { width:22px; border:none; }"

        "QComboBox QAbstractItemView {"

        "  background: %s; color: %s; outline: 0;"

        "  selection-background-color: %s;"

        "}"

    ) % (_输入底色(th),

         th.get("fg", "#eaeaea"),

         _边的颜色(th),

         th.get("card_sel_bar") or th.get("accent_bg", "#2f7fd1"),

         _输入底色(th), th.get("fg", "#eaeaea"),

         th.get("card_sel_bg", "#d4e6f8"))





def _header_qss(th: dict) -> str:
    return ("QHeaderView::section{background:%s;color:%s;border:none;"
            "border-right:1px solid %s;padding:4px 6px;}"
            "QHeaderView::section:hover{background:%s;}"
            % (th.get("ttk_bg", "#eaeaea"), th.get("fg"), th.get("muted_fg"),
               th.get("hover_bg")))


def _apply_table_fonts(view):
    """表格字号对齐 Tk 版 VirtualTable：正文 12pt、表头 12pt 粗、表头高 32、行高 26。

    Tk 建表时是 font=("微软雅黑", 12)、row_height=26、header_height=32，表头用同尺寸
    粗体（mw_big_view.py:361、ui/virtual_table.py:143/305）。Qt 这边不显式设的话
    吃的是全局 9pt，和 Tk 一比明显小一圈。
    """
    view.setFont(QtGui.QFont("Microsoft YaHei", 12))
    hh = view.horizontalHeader()
    hf = QtGui.QFont("Microsoft YaHei", 12)
    hf.setBold(True)
    hh.setFont(hf)
    hh.setFixedHeight(32)
    vh = view.verticalHeader()
    # 12pt 的单元格 sizeHint 是 28（文字高 20 + 默认上下各 4 的边距），只设
    # defaultSectionSize 会被它顶到 28；先封顶 26、再把默认行高压回 26，才和
    # Tk 的 row_height=26 一致（顺序不能反：封顶前已经排好版的行不会被回头改小）
    vh.setMaximumSectionSize(26)
    vh.setDefaultSectionSize(26)                        # 行高保持 Tk 的 26


class NetUsageChart(QtWidgets.QWidget):
    """本工具网络用量的折线图（最近 60 秒，每 2 秒一个桶）。

    数据来自 utils.netmeter 的事件记录 —— 它只记**我们自己**的 HTTP 请求，
    所以图上一点点流量都看得见（不像整机流量计，10KB 淹没在 GB 级基数里）。
    """

    def __init__(self, theme: dict, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.setMinimumHeight(150)

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        try:
            from utils import netmeter
            标, 上, 下 = netmeter.buckets(window_sec=60.0, bucket_sec=2.0)
        except Exception:
            return
        W, H = self.width(), self.height()
        左, 右, 上边, 下边 = 44, 10, 12, 22
        图宽 = max(1, W - 左 - 右)
        图高 = max(1, H - 上边 - 下边)
        bg = self.theme.get("bg", "#2e2e2e")
        p.fillRect(self.rect(), QtGui.QColor(bg))
        最大 = max(1, max(上 + 下))
        # 网格 + 底部时间轴
        p.setPen(QtGui.QPen(QtGui.QColor(self.theme.get("border", "#3a3a3a")), 1))
        for k in range(5):
            y = 上边 + 图高 * k / 4.0
            p.drawLine(左, int(y), 左 + 图宽, int(y))
        p.setPen(QtGui.QColor(self.theme.get("muted_fg", "#9a9a9a")))
        p.setFont(QtGui.QFont("Microsoft YaHei", 8))
        p.drawText(QtCore.QRectF(0, 上边 - 6, 左 - 4, 14),
                   int(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter),
                   netmeter.format_bytes(最大))
        p.drawText(QtCore.QRectF(0, 上边 + 图高 - 6, 左 - 4, 14),
                   int(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter), "0")
        p.drawText(QtCore.QRectF(左, H - 18, 图宽, 14),
                   int(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter), tr("60 秒前"))
        p.drawText(QtCore.QRectF(左, H - 18, 图宽, 14),
                   int(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter), tr("现在"))
        # 两条折线：下行（绿）/ 上行（橙）
        n = len(标)
        for 数据, 色 in ((下, "#66bb6a"), (上, "#ffb74d")):
            路径 = QtGui.QPainterPath()
            for i, v in enumerate(数据):
                x = 左 + 图宽 * (i / max(1, n - 1))
                y = 上边 + 图高 * (1.0 - v / 最大)
                if i == 0:
                    路径.moveTo(x, y)
                else:
                    路径.lineTo(x, y)
            p.setPen(QtGui.QPen(QtGui.QColor(色), 2))
            p.drawPath(路径)
        # 图例
        p.setFont(QtGui.QFont("Microsoft YaHei", 8))
        p.setPen(QtGui.QColor("#66bb6a"))
        p.drawText(QtCore.QRectF(左, 上边 - 2, 60, 14),
                   int(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter), tr("↓ 下行"))
        p.setPen(QtGui.QColor("#ffb74d"))
        p.drawText(QtCore.QRectF(左 + 66, 上边 - 2, 60, 14),
                   int(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter), tr("↑ 上行"))


class BusyBar(QtWidgets.QWidget):
    """搜索进度条与放大镜共用窗口帧时钟，切到其他页就暂停。"""

    def __init__(self, color="#ff9800", height=4, parent=None):
        super().__init__(parent)
        self._color = QtGui.QColor(color)
        self._h = height
        self.setFixedHeight(height)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self._busy = False
        self._flow = FrameAnim(self)
        self._flow.setDuration(1100)
        self._flow.setStartValue(0.)
        self._flow.setEndValue(1.)
        self._flow.valueChanged.connect(self.update)
        self._flow.finished.connect(self._sync)

    def start(self):
        self._busy = True
        self._sync()

    def _sync(self):
        if self._busy and self.isVisible() and fx.anim_scale():
            self._flow.start()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync()

    def hideEvent(self, event):
        self._flow.stop()
        super().hideEvent(event)

    def stop(self):
        self._busy = False
        self._flow.stop()

    def shown(self):
        return self._flow.state() == QtCore.QAbstractAnimation.Running

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        半径 = h / 2.0
        # 轨道（很淡的一条），让"有进度条"这件事看得出来
        轨 = QtGui.QColor(self._color)
        轨.setAlpha(46)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(轨)
        p.drawRoundedRect(QtCore.QRectF(0, 0, w, h), 半径, 半径)
        # 走动的块：宽度 28%，位置 = 经过时间 / 1.1 秒 取余
        块宽 = max(24.0, w * 0.28)
        相位 = self._flow.currentValue()
        左 = -块宽 + 相位 * (w + 块宽)
        矩形 = QtCore.QRectF(左, 0, 块宽, h)
        p.setBrush(self._color)
        p.drawRoundedRect(矩形, 半径, 半径)
        p.end()


class AnimButton(QtWidgets.QPushButton):
    """自绘渐变按钮：悬停会浮起来 + 扫过一道光，按下会沉下去、松手弹回来。

    QSS 的 `:hover` 是瞬变、没有惯性，这里用三个 FrameAnim（跟随刷新率）驱动自绘：
    - _a  悬停进度：190ms OutBack（末端带过冲，就是"灵动"的来源）
    - _sweep 扫光：进悬停时从左到右扫一次（340ms），只在自绘里画一条渐变亮带
    - _press 按下：90ms 沉下去，松开 200ms OutBack 弹回来
    全程只重绘这一个按钮（30×~90 px），实测单帧 0.1ms 级。
    """

    def __init__(self, text, color1, color2, theme, text_color="#ffffff", parent=None):
        super().__init__(text, parent)
        self.c1, self.c2 = color1, color2
        self.fg = text_color
        self.theme = theme
        self._t = 0.0        # 悬停进度（可能 >1，OutBack 的过冲）
        self._sweep = -1.0   # 扫光位置，-1 = 不画
        self._press = 0.0    # 按下进度
        self._soft_disable = False   # 临时禁用时用"压暗的品牌色"而不是系统灰
        self.setFixedHeight(30)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setFont(QtGui.QFont("Microsoft YaHei", 9))
        self._a = FrameAnim(self)
        self._a.valueChanged.connect(self._on_val)
        self._sw = FrameAnim(self)
        self._sw.setEasingCurve(QtCore.QEasingCurve.InOutSine)
        self._sw.valueChanged.connect(self._on_sweep)
        self._sw.finished.connect(self._sweep_done)
        self._pa = FrameAnim(self)
        self._pa.valueChanged.connect(self._on_press)

    @classmethod
    def secondary(cls, text, theme):
        """次要操作使用随主题变化的中性底色。"""
        return cls(text, None, None, theme)

    # ---- 动画进度 ----
    def _on_val(self, v):
        self._t = float(v)
        self.update()

    def _on_sweep(self, v):
        self._sweep = float(v)
        self.update()

    def _sweep_done(self):
        self._sweep = -1.0
        self.update()

    def _on_press(self, v):
        self._press = float(v)
        self.update()

    def _animate(self, anim, target, duration, curve=None):
        # 和主窗口一致，按压、回弹和悬停按固定时长反馈。
        anim.stop()
        # 改时长或曲线会重新计算当前值，快速反向时先记住屏幕上的位置。
        cur = self._t if anim is self._a else self._press if anim is self._pa else 0.
        with QtCore.QSignalBlocker(anim):
            anim.setDuration(duration)
            if curve is not None:
                anim.setEasingCurve(curve)
            anim.setStartValue(cur)
            anim.setEndValue(float(target))
        anim.start()

    def hideEvent(self, event):
        for motion in (self._a, self._pa, self._sw):
            motion.stop()
        self._t = self._press = 0.
        self._sweep = -1.
        super().hideEvent(event)

    def enterEvent(self, ev):
        if self.isEnabled():
            self._animate(self._a, 1.0, 190, QtCore.QEasingCurve.OutBack)
            self._animate(self._sw, 1.0, 340)          # 扫光每次进入都重来一遍
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self._animate(self._a, 0.0, 150, QtCore.QEasingCurve.OutCubic)
        super().leaveEvent(ev)

    def mousePressEvent(self, ev):
        self._animate(self._pa, 1.0, 90, QtCore.QEasingCurve.OutCubic)
        super().mousePressEvent(ev)

    def mouseReleaseEvent(self, ev):
        self._animate(self._pa, 0.0, 200, QtCore.QEasingCurve.OutBack)
        super().mouseReleaseEvent(ev)

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        t = self._t
        press = self._press
        # 悬停浮起 1.6px、按下沉 1.4px（按下时浮起量收掉一半，像真的被按下去）
        lift = -1.6 * t * (1.0 - press * 0.5) + 1.4 * press
        inset = 1.5 + 1.4 * press - .6 * t
        r = QtCore.QRectF(inset, 2.0 + lift, self.width() - 2 * inset, self.height() - 4)
        if self.c1 is None:
            bg = self.theme["bg"]
            ink = self.theme["fg"]
            over = max(0.0, min(1.0, t)) if self.isEnabled() else 0.0
            c1 = c2 = _mix(bg, ink, .085 + .075 * over)
            fg = ink if self.isEnabled() else self.theme["muted_fg"]
        elif not self.isEnabled():
            if getattr(self, "_soft_disable", False):
                # "搜索中"这种临时禁用：保持品牌色，只压暗，不要变成系统灰
                bg = (self.theme or {}).get("bg", "#2e2e2e")
                c1 = _mix(self.c1, bg, 0.55)
                c2 = _mix(self.c2, bg, 0.55)
                fg = _mix("#ffffff", bg, 0.30)
            else:
                c1 = c2 = _mix(self.theme["bg"], self.theme["fg"], .06)
                fg = self.theme["muted_fg"]
        else:
            over = min(1.18, max(0.0, t))          # OutBack 过冲削顶
            c1 = _mix(self.c1, _mix(self.c1, "#ffffff", 0.30), over)
            c2 = _mix(self.c2, _mix(self.c2, "#ffffff", 0.30), over)
            fg = self.fg
        g = QtGui.QLinearGradient(r.topLeft(), r.bottomRight())
        g.setColorAt(0.0, QtGui.QColor(c1))
        g.setColorAt(1.0, QtGui.QColor(c2))
        p.setPen(QtCore.Qt.NoPen)
        # 阴影：悬停变大变深、按下收窄（浮起来/按下去的空间感全靠它）
        if self.isEnabled() and self.c1:
            for dy, a in ((3.6, 20), (2.4, 30), (1.2, 42)):
                k = (0.4 + 0.6 * min(1.0, max(0.0, t))) * (1.0 - 0.55 * press)
                p.setBrush(_qcolor("#000000", int(a * k)))
                p.drawRoundedRect(r.adjusted(-0.6, dy, 0.6, dy), 8, 8)
        p.setBrush(QtGui.QBrush(g))
        p.drawRoundedRect(r, 8, 8)
        # 扫光：一条斜向亮带扫过按钮面
        if self.isEnabled() and self._sweep >= 0.0:
            path = QtGui.QPainterPath()
            path.addRoundedRect(r, 8, 8)
            p.setClipPath(path)
            x = r.left() - r.width() * .65 + self._sweep * (r.width() * 1.75)
            band = QtGui.QLinearGradient(x, r.top(), x + r.width() * .55, r.top() + 12)
            band.setColorAt(0.0, _qcolor("#ffffff", 0))
            band.setColorAt(0.5, _qcolor("#ffffff", 85))
            band.setColorAt(1.0, _qcolor("#ffffff", 0))
            p.setBrush(QtGui.QBrush(band))
            p.drawRect(r)
            p.setClipping(False)
        p.setPen(QtGui.QColor(fg))
        p.setFont(self.font())
        qt_button_icons.paint_label(self, p, r, self.text())
        p.end()


# --------------------------------------------------------------------------- #
# 表格视图
# --------------------------------------------------------------------------- #
# 表头保留原文，由 headerData 按当前语言翻译，避免沿用模块首次加载时的语言。
_COLS = (("status", "🔵 状态", 88), ("name", "📄 文件名", 220), ("path", "📁 完整路径", 320),
         ("type", "🧩 类型", 92), ("modid", "🆔 Mod ID", 150), ("version", "🔖 版本", 110),
         ("size", "💾 大小KB", 84))
_COLS_CFG = (("status", "🔵 状态", 88), ("name", "📄 名称", 220),
             ("path", "📁 相对路径/完整路径", 380), ("type", "🏷️ 类型", 100))

_FILE_KINDS = {"name": "path", "path": "path", "type": "id", "modid": "id",
               "version": "id", "size": "number"}
_STATUS_KINDS = {"✅ 存在": "good", "❌ 缺失": "bad", "新增": "good", "更新": "warn", "降级": "bad"}


def _has_value(value):
    return value not in (None, "", "—", "?", "…", "未知", "Unknown")


def _file_kind(item, column):
    if column == "status":
        return _STATUS_KINDS.get(item.status)
    if column in _FILE_KINDS and _has_value(getattr(item, column, None)):
        return _FILE_KINDS[column]
    return None


def _version_kind(result):
    if result.get("ver_status") == "error":
        return "bad"
    if result.get("ver_status") == "no_match" or result.get("updatable"):
        return "warn"
    return "id"


class TableModel(QtCore.QAbstractTableModel):
    def __init__(self, store: Store, theme: dict, parent=None):
        super().__init__(parent)
        self.store = store
        self.theme = theme
        self.cols = _COLS if store.is_mod else _COLS_CFG
        self.hover_row = -1
        # 行底色/前景色按"状态组合"缓存：一帧要画 100 多个单元格，每个都现算
        # _mix() + QColor() 的话光这一项就 1ms 起（滚动时每帧都算）。组合只有几十种。
        self._bg_cache = {}
        self._fg_cache = {}
        store.reset.connect(self._on_reset)
        store.row_data.connect(self._on_row)
        # 增量信号只有 Store 有（差异窗口那个 DiffStore 没实现，拿 getattr 兜一下）
        for _名, _槽 in (("rows_inserted", self._on_rows_inserted),
                       ("rows_removed", self._on_rows_removed)):
            _信号 = getattr(store, _名, None)
            if _信号 is not None:
                _信号.connect(_槽)

    def _on_reset(self):
        self.beginResetModel()
        self.endResetModel()

    def _on_rows_inserted(self, first, last):
        """末尾加了条目：只告诉视图"这里多了几行"，别整份 reset（重排重画整屏）。"""
        self.beginInsertRows(QtCore.QModelIndex(), first, last)
        self.endInsertRows()

    def _on_rows_removed(self, first, last):
        self.beginRemoveRows(QtCore.QModelIndex(), first, last)
        self.endRemoveRows()

    def _on_row(self, row):
        if 0 <= row < len(self.store.order):
            self.dataChanged.emit(self.index(row, 0),
                                  self.index(row, self.columnCount() - 1))

    def rowCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.store.order)

    def columnCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.cols)

    def headerData(self, section, orientation, role=QtCore.Qt.DisplayRole):
        if orientation == QtCore.Qt.Horizontal and role == QtCore.Qt.DisplayRole:
            return tr(self.cols[section][1])
        return None

    def _status_pixmap(self, status):
        cache = getattr(self, "_status_cache", None)
        if cache is None:
            cache = self._status_cache = {}
        if status in cache:
            return cache[status]
        color = {"✅ 存在": self.theme.get("ok_fg", "#2e7d32"),
                 "❌ 缺失": _fail_red(self.theme)}.get(
                     status, self.theme.get("muted_fg", "#808080"))
        pm = QtGui.QPixmap(12, 12)
        pm.fill(QtCore.Qt.transparent)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(color))
        p.drawEllipse(1, 1, 10, 10)
        p.end()
        cache[status] = pm
        return pm

    def data(self, index, role=QtCore.Qt.DisplayRole):
        if not index.isValid():
            return None
        row, cname = index.row(), self.cols[index.column()][0]
        it = self.store.at(row)
        if role == ROLE_ITEM:
            return it
        if role == QtCore.Qt.DisplayRole:
            if cname == "status":
                return {"✅ 存在": tr("存在"), "❌ 缺失": tr("缺失")}.get(it.status, tr("检测中"))
            if cname == "name":
                return it.name
            if cname == "path":
                return it.path
            if cname == "type":
                v = it.type if it.type and it.type != "?" else "…"
                if v in ("文件夹", "文件"):
                    v = ("📁 " if v == "文件夹" else "📄 ") + tr(v)
                elif v != "…":
                    v = "🧩 " + v
                return v
            v = getattr(it, cname, "")
            return "…" if v in (None, "") else str(v)
        if role == QtCore.Qt.DecorationRole and cname == "status":
            return self._status_pixmap(it.status)
        if role == QtCore.Qt.TextAlignmentRole and cname == "size":
            return int(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        if role == QtCore.Qt.ToolTipRole:
            return "%s\n%s" % (it.title, it.path)
        if role == QtCore.Qt.BackgroundRole:
            key = (bool(it.checked), it.status, bool(it.is_new), row == self.hover_row)
            c = self._bg_cache.get(key)
            if c is None:
                c = self._make_bg(it, row == self.hover_row)
                self._bg_cache[key] = c
            return c
        if role == QtCore.Qt.ForegroundRole and it.checked:
            c = self._fg_cache.get("sel")
            if c is None:
                c = self._fg_cache["sel"] = QtGui.QColor(
                    self.theme.get("card_sel_fg", "#0d3d63"))
            return c
        if role == QtCore.Qt.ForegroundRole and it.failed:
            # 迁移报错的那几条：文字直接用鲜红，一眼能认出来
            c = self._fg_cache.get("fail")
            if c is None:
                c = self._fg_cache["fail"] = QtGui.QColor(_fail_red(self.theme))
            return c
        if role == QtCore.Qt.ForegroundRole:
            kind = _file_kind(it, cname)
            if kind:
                if kind not in self._fg_cache:
                    self._fg_cache[kind] = QtGui.QColor(ink(self.theme, kind))
                return self._fg_cache[kind]
        return None

    def _make_bg(self, it, hovered: bool):
        th = self.theme
        if it.checked:
            return QtGui.QColor(_mix(th.get("bg", "#ffffff"),
                                     th.get("card_sel_bg", "#d4e6f8"), 0.85))
        if it.status == "❌ 缺失":
            return QtGui.QColor(th.get("hover_missing_bg", "#ffe0e0"))
        if it.is_new:
            return QtGui.QColor(_mix(th.get("bg", "#ffffff"),
                                     th.get("hover_new_bg", "#fff6c9"), 0.9))
        if hovered:
            return QtGui.QColor(th.get("hover_bg", "#eef3f8"))
        return None


_ACTIVE_SCROLL_COUNT = 0


def active_scroll_count() -> int:
    """当前正在进行平滑滚动动画的控件数量（供动态壁纸在滚动瞬间暂缓全窗重绘）。"""
    return _ACTIVE_SCROLL_COUNT


class _PrecHold:
    """一次 anim.hold() 的占用（同时维护全局活跃平滑滚动计数）。

    为什么单独一个对象、而不是在控件上放个标志位：控件销毁时的 `destroyed` 信号
    **只会调用 lambda / 模块级函数，绑定方法（self.method）不会被调用**（本机实测：
    bound 槽 0 次命中，lambda 命中）。所以"销毁"这条出口不能碰任何 PySide 对象，只留
    一个纯 Python 小对象负责把精度还回去。
    """
    __slots__ = ("held",)

    def __init__(self):
        self.held = False

    def acquire(self):
        global _ACTIVE_SCROLL_COUNT
        if not self.held:
            self.held = True
            _ACTIVE_SCROLL_COUNT += 1
            anim.hold()

    def release(self):
        global _ACTIVE_SCROLL_COUNT
        if self.held:
            self.held = False
            _ACTIVE_SCROLL_COUNT = max(0, _ACTIVE_SCROLL_COUNT - 1)
            anim.release()


class _SmoothWheel:
    """主窗口和子窗口共用的滚轮缓动。由控件自己的 ScrollClock 驱动。

    Qt 的 `ScrollPerPixel` 只指定滚动单位，滚轮本身还是一次跳到位。

    帧间隔跟随显示器刷新率，位移按实际时间算。每格用三次 Hermite 曲线滑到目标，
    连滚时沿用当前速度，不会每格都重新急冲、减速；触控板像素事件仍然直接跟手。

    **定时器精度**：动画期间 `anim.hold()` 把系统定时器精度提到 1ms，走完/让位/隐藏/
    销毁就 `anim.release()`（引用计数在 anim 里；`_PrecHold` 保证一次动画只 hold
    一次，绝不是每帧一进一出）。
    """
    CARD_SCROLL = False
    WHEEL_DURATION_S = 0.112   # 默认档单格约 7 帧 @ 60Hz，连滚从最后一次输入算收尾
    WHEEL_MAX_DT_S = 0.024     # 重绘偶尔阻塞时不在一帧里补完所有积压的时间
    WHEEL_SNAP_PX = 0.6        # 离目标不足这么多像素就吸附收工
    # 设置中 1 到 5 档的滑行时长倍率，1.0 为原速。
    # 由设置里的 scroll_speed 档位决定；整个进程共用一份，所以只在 _SmoothWheel 上改。
    _SPEED_SCALES = (1.60, 1.30, 1.00, 0.85, 0.75)
    GLIDE_SCALE = 1.0
    _speed_loaded = False

    @classmethod
    def set_speed(cls, level) -> int:
        """按设置里的档位（1 最慢 … 5 最快，3 = 原速）改手感速度，返回真正生效的档位。"""
        try:
            n = int(level)
        except Exception:
            n = 3
        n = max(1, min(5, n))
        _SmoothWheel.GLIDE_SCALE = _SmoothWheel._SPEED_SCALES[n - 1]
        _SmoothWheel._speed_loaded = True
        return n

    @classmethod
    def apply_config_speed(cls) -> int:
        """从配置里读回档位并生效；读不到就按默认第 3 档。"""
        try:
            from utils.config import load_raw_config
            level = (load_raw_config() or {}).get("scroll_speed", 3)
        except Exception:
            level = 3
        return cls.set_speed(level)

    def wheel_px(self) -> float:
        """一格滚轮滚多少像素（子类覆盖）。

        默认取 Tk `SmoothScroller.for_canvas` 的 48px。原来的 78 是个没人用的死值
        ——现有的派生类全都覆盖了它——但新加控件时忘了覆盖就会一格跳太远。
        """
        return 48.0

    # ---- 状态（懒初始化，免得跟 Shiboken 的多继承 MRO 打架）----
    def _sw_setup(self):
        if not _SmoothWheel._speed_loaded:      # 本进程第一次用滚轮缓动：读一次设置里的档位
            self.apply_config_speed()
        self._sw_prec = _PrecHold()        # anim.hold() 的持有标记（与控件解耦）
        self._sw_cancel()
        self._sw_last = time.perf_counter()
        bar = self.verticalScrollBar()
        bar.sliderPressed.connect(self._sw_cancel)
        bar.actionTriggered.connect(self._sw_cancel)
        # 销毁是最后一道出口；这里必须用 lambda（destroyed 不调绑定方法，见 _PrecHold）
        self.destroyed.connect(lambda *_, _st=self._sw_prec: _st.release())

    # ---- 定时器精度：占/还是成对的，出口全在这两个方法上 ----
    def _sw_hold(self):
        prec = getattr(self, "_sw_prec", None)
        if prec is not None:
            prec.acquire()

    def _sw_release(self):
        prec = getattr(self, "_sw_prec", None)
        if prec is not None:
            prec.release()

    def _sw_busy(self) -> bool:
        """动画在跑，或者定时器精度还占着（hide/close 这两条出口用）。"""
        if getattr(self, "_sw_active", False):
            return True
        prec = getattr(self, "_sw_prec", None)
        return bool(prec is not None and prec.held)

    def _sw_stop_timer(self):
        timer = getattr(self, "_sw_timer", None)
        if timer is not None:
            try:
                timer.stop()
            except Exception:              # 控件正在销毁时 QTimer 可能已经没了
                pass

    def _sw_stop(self):
        """自然结束时保留浮点位置，避免高精度滚轮每次不足一像素的位移被舍掉。"""
        self._sw_active = False
        self._sw_velocity = 0.0
        self._sw_remaining = 0.0
        self._sw_stop_timer()
        self._sw_release()

    def _sw_cancel(self, *_a):
        """拖动、翻页或切换内容时让位，丢弃旧目标和小数余量。"""
        self._sw_stop()
        bar = self.verticalScrollBar()
        self._sw_cur = self._sw_target = float(bar.value())
        self._sw_maximum = bar.maximum()

    def _sw_sync(self, bar):
        # 日志追加时 setTextCursor 会先滚到底再恢复原位。只在下一帧/下次输入
        # 检查最终位置，不能在 valueChanged 里因中途经过的值取消动画。
        value = bar.value()
        if value == round(self._sw_cur):
            # 缩短列表或放大窗口时，当前位置可能没变，旧目标却已经越界。
            # 及时收回目标和斜率，避免滚到底后仍空转，下一格反向也不必先抵消余量。
            target = max(bar.minimum(), min(bar.maximum(), self._sw_target))
            if target != self._sw_target:
                self._sw_target = float(target)
                self._sw_limit_velocity()
            return
        if (self._sw_active and self._sw_target < self._sw_cur
                and value == bar.maximum() > self._sw_maximum):
            return  # 刚开始向上翻就有新日志跟尾：保留用户正在看的内容
        self._sw_cancel()

    def tick_scroll(self, now=None) -> bool:
        """推进一步。返回是否还在动（用于省 CPU）。"""
        if not getattr(self, "_sw_active", False):
            return False
        timed = now is None
        now = time.perf_counter() if now is None else now
        dt = min(self.WHEEL_MAX_DT_S, now - self._sw_last)
        if timed and dt > 0:
            # 以当前显示周期吸收定时器早晚抖动；丢帧后不把几帧位移挤在一帧里。
            hz = anim.refresh_hz(QtWidgets.QWidget.window(self)) or 60
            period = 1 / (min(hz, anim.FPS_CAP) if anim.FPS_CAP > 0 else hz)
            dt = max(period * .75, min(period * 1.25, dt * .35 + period * .65))
        if dt <= 0.0:
            return True
        self._sw_last = now
        bar = self.verticalScrollBar()
        self._sw_sync(bar)
        if not self._sw_active:
            return False
        self._sw_maximum = bar.maximum()
        left = self._sw_target - self._sw_cur
        span = self._sw_remaining
        if dt >= span or abs(left) < self.WHEEL_SNAP_PX:
            self._sw_cur = self._sw_target
            self._sw_stop()
            bar.setValue(round(self._sw_cur))
            return self._sw_active

        # 在剩余曲线上前进 dt。起点斜率是当前速度 × 剩余时间，终点速度为零。
        # 同时求出下一帧的速度，便于新滚轮事件接续，而不是重启一条静止曲线。
        t = dt / span
        slope = self._sw_velocity * span
        self._sw_cur += left * t * t * (3 - 2 * t) + slope * t * (1 - t) ** 2
        self._sw_velocity = (1 - t) * (6 * t * left + (1 - 3 * t) * slope) / span
        self._sw_remaining -= dt
        bar.setValue(round(self._sw_cur))
        return self._sw_active

    def _sw_ensure_timer(self):
        """每次起滚按当前屏幕重新排帧。只查顶层窗口，避免把子控件升级为原生 HWND。"""
        timer = getattr(self, "_sw_timer", None)
        if timer is None:
            from ui.qt_scroll_clock import ScrollClock
            timer = ScrollClock(self)
            timer.timeout.connect(self._sw_step)
            self._sw_timer = timer
        self._sw_hold()                   # 只有动画期间才占高精度定时器
        timer.follow(QtWidgets.QWidget.window(self))

    def _sw_step(self):
        if not self.isVisible():          # 窗口已经藏了：动画没人看，收掉并还精度
            self._sw_cancel()
            return
        if self.tick_scroll():
            self._sw_timer.follow(QtWidgets.QWidget.window(self))

    def wheelEvent(self, ev):
        # 历史窗在第一次滚动前就可能调用 _sw_cancel，不能用 _sw_active 判断初始化。
        if not hasattr(self, "_sw_prec"):
            self._sw_setup()
        bar = self.verticalScrollBar()
        pix = ev.pixelDelta()
        ang = ev.angleDelta()
        if not pix.isNull() and pix.y():          # 触控板：本身就是连续小步，直接跟手
            delta = -float(pix.y())
            self._sw_cancel()
            target = max(bar.minimum(), min(bar.maximum(), bar.value() + delta))
            if target == bar.value():
                ev.ignore()  # 嵌套列表到边界后交给外层页面
                return
            self._sw_cur = self._sw_target = float(target)
            bar.setValue(round(target))
            ev.accept()
            return
        if not ang.y():
            ev.ignore()
            return
        notches = ang.y() / 120.0                 # 一格 = 120
        delta = -notches * self.wheel_px()        # 滚轮向上 = 内容往上 = value 变小
        self._sw_sync(bar)
        target = self._sw_target + delta
        if (target - self._sw_cur) * delta < 0:
            # 轻轻反滚也要立即转向。反滚幅度已足以越过当前位置时保留净位移。
            target = self._sw_cur + delta
        target = max(float(bar.minimum()), min(float(bar.maximum()), target))
        if target == self._sw_target:
            # 尚在滑向边界时不让内外层一起动；真正到头才放行给外层。
            if self._sw_active:
                ev.accept()
            else:
                ev.ignore()
            return
        ev.accept()
        self._sw_target = target
        self._sw_remaining = self.WHEEL_DURATION_S * self.GLIDE_SCALE
        if self.CARD_SCROLL and self._sw_active and self._sw_velocity * delta > 0:
            # 连滚脉冲重叠时放缓减速，避免每格之间出现明显的速度低谷。
            self._sw_remaining *= 1.4
        self._sw_limit_velocity()
        if not self._sw_active:
            self._sw_active = True
            self._sw_maximum = bar.maximum()
            self._sw_last = time.perf_counter()
            self._sw_ensure_timer()               # 连滚只改目标，不重启时钟和定时器

    def _sw_limit_velocity(self):
        # 反向时立即消掉旧速度；新目标很近时限斜率，保证曲线单调、不过冲。
        left = self._sw_target - self._sw_cur
        if self._sw_velocity * left <= 0:
            self._sw_velocity = 0.0
        elif abs(self._sw_velocity) * self._sw_remaining > 3 * abs(left):
            self._sw_velocity = 3 * left / self._sw_remaining

    def hideEvent(self, ev):
        """窗口一藏起来就收掉动画：否则定时器精度会被一直占着。"""
        if self._sw_busy():
            self._sw_cancel()
        super().hideEvent(ev)

    def closeEvent(self, ev):
        """关窗（子控件 close() 走的是 hide()，顶层控件走这里）：同样收干净。"""
        if self._sw_busy():
            self._sw_cancel()
        super().closeEvent(ev)


class _SolidListView(_SmoothWheel):
    """表格与卡片使用纯色底。恢复被样式表关闭的视口填充，让 Qt 只补画新露出的行。"""

    wallpaper = False

    def showEvent(self, event):
        super().showEvent(event)
        self.viewport().setAutoFillBackground(not self.wallpaper)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.StyleChange:
            self.viewport().setAutoFillBackground(not self.wallpaper)

    def scrollContentsBy(self, dx, dy):
        # 动态样式重新 polish 时也会关闭视口填充，不一定发送 StyleChange。
        if self.viewport().autoFillBackground() == self.wallpaper:
            self.viewport().setAutoFillBackground(not self.wallpaper)
        super().scrollContentsBy(dx, dy)


class FilterList(_SolidListView, QtWidgets.QListView):
    """筛选下拉列表。每格滑动三项，不改变已确认的选项。"""

    def __init__(self):
        super().__init__()
        self.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)

    def wheel_px(self):
        return 3 * max(20, self.sizeHintForRow(0))


class SmoothTable(_SolidListView, QtWidgets.QTableView):
    def wheel_px(self) -> float:
        try:
            return max(18, self.verticalHeader().defaultSectionSize()) * 3.0
        except Exception:
            return 78.0


class _CardScrollBar(QtWidgets.QScrollBar):
    """卡片位置逐帧更新，只合并视频上方的滑块和进度指示器重绘。"""
    progressChanged = QtCore.Signal()

    def __init__(self, view):
        super().__init__(QtCore.Qt.Vertical, view)
        self.video = self.quick_glide = False
        self._pending = QtCore.QTimer(self)
        self._pending.setTimerType(QtCore.Qt.PreciseTimer)
        self._pending.setSingleShot(True)
        # 低帧率或暂停的视频不能拖住滑块。
        self._pending.setInterval(24)
        self._pending.timeout.connect(self._repaint_progress)

    def sliderChange(self, change):
        if change == self.SliderChange.SliderValueChange:
            if self.video and self.quick_glide and not self.isSliderDown():
                # QAbstractSlider 的值和 valueChanged 照常生效，QListView 的
                # indexAt、滚动信号与 Quick 偏移始终一致。略过的只是 update()。
                if not self._pending.isActive():
                    self._pending.start()
                return
            self._pending.stop()
            self.progressChanged.emit()
        super().sliderChange(change)

    def _repaint_progress(self):
        self.update()
        self.progressChanged.emit()

    def flush(self):
        if self._pending.isActive():
            self._pending.stop()
            self._repaint_progress()


class SmoothCards(_SolidListView, QtWidgets.QListView):
    CARD_SCROLL = True
    WHEEL_DURATION_S = CARD_GLIDE_S

    def __init__(self, parent=None):
        super().__init__(parent)
        # 卡片自身已有选中描边和勾标，跳过通用列表的左侧竖线。
        self.setProperty("customRowHighlight", True)
        self.surface = self.motion = None

    def enable_card_surface(self):
        from ui.qt_card_surface import CardMotion, attach
        self.motion = CardMotion(self, CARD_H)
        self.WHEEL_DURATION_S = self.motion.duration
        self.surface = attach(self, CARD_H)
        self.model().modelAboutToBeReset.connect(self._sw_cancel)
        self.verticalScrollBar().rangeChanged.connect(self._sw_cancel)

    def wheel_px(self) -> float:
        return self.motion.step if self.motion else CARD_H * 2 / 3

    def wheelEvent(self, event):
        if self.motion is None or event.pixelDelta().y() or not event.angleDelta().y():
            return super().wheelEvent(event)
        if not hasattr(self, "_sw_prec"):
            self._sw_setup()
        self.motion.wheel(event)

    def mousePressEvent(self, event):
        # 按下时固定指针下的卡片，避免惯性把另一行滑到松手位置。
        if self._sw_busy():
            self._sw_cancel()
        super().mousePressEvent(event)

    def _sw_ensure_timer(self):
        if (self.surface is not None and self.surface.widget.isVisible()
                and self.surface.scene.isExposed()):
            bar = self.verticalScrollBar()
            if isinstance(bar, _CardScrollBar):
                bar.quick_glide = True
            self.surface.root.setProperty("moving", True)
        else:
            super()._sw_ensure_timer()

    def _sw_stop_timer(self):
        if self.surface is not None:
            self.surface.root.setProperty("moving", False)
            self.surface.root.setProperty("offset", self.verticalScrollBar().value())
        bar = self.verticalScrollBar()
        if isinstance(bar, _CardScrollBar):
            bar.quick_glide = False
            bar.flush()
        super()._sw_stop_timer()

    def _sw_cancel(self, *_):
        super()._sw_cancel()
        if self.motion is not None:
            self.motion.clear()

    def tick_scroll(self, now=None):
        if self.motion is not None:
            return self.motion.tick(now)
        return super().tick_scroll(now)

    def scrollContentsBy(self, dx, dy):
        motion = getattr(self, "motion", None)
        if motion is not None and self.verticalScrollBar().value() != round(motion.position):
            self._sw_cancel()  # 进度条、键盘或总览条跳转
        if getattr(self, "surface", None) is None or self.surface.widget.isHidden():
            return super().scrollContentsBy(dx, dy)
        # 由场景图直接合成新位置，不再让 QWidget 移动原生子窗口。
        self.surface.set_offset(self.verticalScrollBar().value())

    def paintEvent(self, event):
        if self.surface is None or not self.surface.paint_viewport():
            super().paintEvent(event)

    def hideEvent(self, event):
        delegate = self.itemDelegate()
        if isinstance(delegate, CardDelegate):
            delegate.settle()
        super().hideEvent(event)


class _CardClicks(QtCore.QObject):
    """放大清单和联网搜索共用抬手判定。原生双击只算第二次按下。"""

    actionClicked = QtCore.Signal(int, str)

    def __init__(self, view):
        super().__init__(view)
        self.cancel()
        view.verticalScrollBar().valueChanged.connect(self.cancel)
        view.model().modelAboutToBeReset.connect(self.cancel)
        view.viewport().installEventFilter(self)

    def cancel(self):
        self.down = self.last = None

    @staticmethod
    def _near(pos, other):
        delta = pos - other
        return delta.x() ** 2 + delta.y() ** 2 < DOUBLE_CLICK_SLOP ** 2

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t in (QtCore.QEvent.Leave, QtCore.QEvent.Wheel, QtCore.QEvent.Hide,
                 QtCore.QEvent.WindowDeactivate):
            self.cancel()
        elif t == QtCore.QEvent.MouseMove:
            click = self.down or self.last
            if click and not self._near(ev.position().toPoint(), click[2]):
                self.cancel()
        elif t in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick):
            if ev.button() != QtCore.Qt.LeftButton:
                self.cancel()
                return t == QtCore.QEvent.MouseButtonDblClick
            view = self.parent()
            if view._sw_busy():
                view._sw_cancel()
            view.setFocus(QtCore.Qt.MouseFocusReason)
            pos = ev.position().toPoint()
            delegate = view.itemDelegate()
            row, action = delegate.target_at(pos)
            if row < 0:
                self.cancel()
            else:
                # 队列积压时按实际输入时间判定。
                stamp = ev.timestamp() or time.perf_counter() * 1000
                self.down = (delegate.store.at(row), stamp, pos, action)
            return True
        elif t == QtCore.QEvent.MouseButtonRelease and ev.button() == QtCore.Qt.LeftButton:
            self._release(ev.position().toPoint())
            return True
        return False

    def _release(self, pos):
        down, last = self.down, self.last
        self.cancel()
        if down is None:
            return
        view = self.parent()
        delegate = view.itemDelegate()
        item, stamp, start, action = down
        row, target = delegate.target_at(pos)
        if (row < 0 or delegate.store.at(row) is not item or action != target
                or not self._near(pos, start)):
            return
        if action:
            self.actionClicked.emit(row, action)
            return
        index = view.model().index(row, 0)
        # 消费原生鼠标事件后仍要同步键盘焦点行，否则按方向键会跳回首行。
        view.setCurrentIndex(index)
        if (delegate.store.is_mod and last and last[0] is item
                and 0 <= stamp - last[1] <= DOUBLE_CLICK_MS and self._near(start, last[2])):
            view.doubleClicked.emit(index)
        else:
            self.last = (item, stamp, start)
            view.clicked.emit(index)


class SmoothTextEdit(_SmoothWheel, QtWidgets.QTextEdit):
    """只读描述框：滚轮也用主界面那套缓动。

    原来它就是 QTextEdit 自带的滚轮 —— 一格"啪"地跳好几行，和别的列表手感明显不一样
    （用户：把滚轮都改成主界面那种）。一格给约三行文字的量。
    """
    def wheel_px(self) -> float:
        try:
            return max(16.0, float(self.fontMetrics().lineSpacing())) * 3.0
        except Exception:
            return 48.0


class _DescEdit(SmoothTextEdit):
    """模组详情的描述框：一格只走约一行。

    Tk 那边特意降档（ui/dialogs.py:700-701 的注释）：描述面板一般就几行，
    一格 3 行会"一滑到底"，这里按 px_per_notch=22 来。
    """

    def wheel_px(self) -> float:
        return 22.0


class CardModel(QtCore.QAbstractListModel):
    def __init__(self, store: Store, parent=None):
        super().__init__(parent)
        self.store = store
        store.reset.connect(self._on_reset)
        store.row_data.connect(self._on_row)
        # 增量信号只有 Store 有（差异窗口那个 DiffStore 没实现，拿 getattr 兜一下）
        for _名, _槽 in (("rows_inserted", self._on_rows_inserted),
                       ("rows_removed", self._on_rows_removed)):
            _信号 = getattr(store, _名, None)
            if _信号 is not None:
                _信号.connect(_槽)

    def _on_reset(self):
        self.beginResetModel()
        self.endResetModel()

    def _on_rows_inserted(self, first, last):
        self.beginInsertRows(QtCore.QModelIndex(), first, last)
        self.endInsertRows()

    def _on_rows_removed(self, first, last):
        self.beginRemoveRows(QtCore.QModelIndex(), first, last)
        self.endRemoveRows()

    def _on_row(self, row):
        if 0 <= row < len(self.store.order):
            idx = self.index(row, 0)
            self.dataChanged.emit(idx, idx)

    def rowCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.store.order)

    def data(self, index, role=QtCore.Qt.DisplayRole):
        if index.isValid() and role in (ROLE_ITEM, QtCore.Qt.ToolTipRole):
            it = self.store.at(index.row())
            if role == ROLE_ITEM:
                return it
            if isinstance(it, SearchCardItem):
                return it.match_tip()
        return None


class ScrollProgress(QtWidgets.QWidget):
    """列表上方那条细进度条：**从左往右填充**，填到哪儿就是看到哪儿（到底 100%）。

    填充段是"液态"的 —— 一道柔光会沿着它循环流过，观感和锁屏遮罩那条流动红边同源
    （暗→亮→暗 + 每帧平移）：那边是手工拼渐变瓦片，这边直接用 `QLinearGradient` 画。
    由窗口的 Qt 定时器驱动；
    没有内容可滚、或者窗口不可见时自动停，不白烧 CPU。

    百分比数字由旁边那个小 QLabel 显示（6px 的细条里塞不下文字，见 _build 里的 scroll_pct）。
    """

    def __init__(self, theme, parent=None):
        super().__init__(parent)
        self.theme = dict(theme)
        self._fill = 0.0                    # 0..1：已经滑过的比例（0 起步：空列表就该是空的）
        self._flow = 0.0                    # 0..1：高光走到哪儿了
        self._job = None
        self._after = None
        self._cancel = None
        self.setFixedHeight(6)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)

    # ---- 驱动 ----
    def set_pump(self, after, cancel):
        """传入窗口的定时和取消回调（拿不到就退化成不流动的静态条）。"""
        self._after = after
        self._cancel = cancel
        self._sync_anim()

    def set_range(self, value, maximum, page, rows=None):
        """按滚动条算进度：顶部 0%、滑到底 100%。返回填充比例。

        内容不满一屏（maximum 为 0）时默认满格 —— 屏幕上摆着的就是全部内容。
        但**一条内容都没有**（rows == 0）时必须是 0%：空列表把进度条画满，
        看着像"已经滑到底 / 全都看完了"，恰好相反。
        """
        if maximum <= 0:
            self._fill = 0.0 if (rows is not None and rows <= 0) else 1.0
        else:
            self._fill = max(0.0, min(1.0, float(value) / float(maximum)))
        self._sync_anim()
        self.update()
        return self._fill

    def _sync_anim(self):
        """只有"还有内容没滑完 + 窗口看得见"才让高光跑起来。

        填充为 0（空列表）时也不用跑：paintEvent 直接 return，跑动画纯属白烧 CPU。
        """
        需要 = (self._after is not None and 0.0 < self._fill < 0.999
                and self.isVisible())
        if 需要 and self._job is None:
            self._step()
        elif not 需要 and self._job is not None:
            self.stop()

    def _step(self):
        try:
            if not self.isVisible():        # 窗口关了/藏了就别再排（对象可能已经没了）
                self._job = None
                return
        except RuntimeError:
            self._job = None
            return
        self._flow = (self._flow + 0.018) % 1.0
        # 运动中的 set_range 已在刷新进度条，流光复用这次绘制即可。
        if not getattr(getattr(self.window(), "cards", None), "_sw_active", False):
            self.update()
        try:
            self._job = self._after(33, self._step) if self._after is not None else None
        except Exception:
            self._job = None

    def stop(self):
        """停掉流动（窗口关掉、或者没有内容可滚时调）。"""
        if self._job is not None and self._cancel is not None:
            try:
                self._cancel(self._job)
            except Exception:
                pass
        self._job = None

    def set_theme(self, theme):
        self.theme = dict(theme)
        self.update()

    def hideEvent(self, ev):
        self.stop()
        super().hideEvent(ev)

    def showEvent(self, ev):
        super().showEvent(ev)
        self._sync_anim()

    # ---- 画 ----
    def paintEvent(self, ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        r = QtCore.QRectF(self.rect()).adjusted(0.0, 1.0, 0.0, -1.0)
        高 = r.height()
        半径 = 高 / 2.0
        th = self.theme
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(th.get("entry_bg", "#e8e8e8")))          # 轨道
        p.drawRoundedRect(r, 半径, 半径)
        if self._fill <= 0.0:
            return
        宽 = max(6.0, r.width() * self._fill)
        填充 = QtCore.QRectF(r.left(), r.top(), 宽, 高)
        基色 = QtGui.QColor(th.get("card_sel_bar", "#2f7fd1"))
        # 底色：暗→常规→亮，横向渐变，有点"液面"的层次
        底 = QtGui.QLinearGradient(填充.left(), 0.0, 填充.right(), 0.0)
        底.setColorAt(0.0, 基色.darker(118))
        底.setColorAt(0.55, 基色)
        底.setColorAt(1.0, 基色.lighter(115))
        p.setBrush(QtGui.QBrush(底))
        p.drawRoundedRect(填充, 半径, 半径)
        # 液态高光：一道柔光沿填充段循环流过（和锁屏红边一个路子）
        if self._job is not None and 宽 > 36.0:
            p.save()
            # 按**圆角路径**裁，不是矩形：否则高光会在两端圆角外面露出方角
            圆角路径 = QtGui.QPainterPath()
            圆角路径.addRoundedRect(填充, 半径, 半径)
            p.setClipPath(圆角路径)
            光宽 = max(48.0, 宽 * 0.38)
            x = 填充.left() - 光宽 + (宽 + 光宽) * self._flow
            光 = QtGui.QLinearGradient(x, 0.0, x + 光宽, 0.0)
            透 = QtGui.QColor(255, 255, 255, 0)
            光.setColorAt(0.0, 透)
            光.setColorAt(0.5, QtGui.QColor(255, 255, 255, 110))
            光.setColorAt(1.0, 透)
            p.setBrush(QtGui.QBrush(光))
            p.drawRect(QtCore.QRectF(x, r.top(), 光宽, 高))
            p.restore()


class OverviewBar(QtWidgets.QWidget):
    """列表右侧那条"总览"（VSCode minimap 那种）：把整份列表压成一条竖缩略图。

    - 每一行一个小色块，颜色由外部按语义给（状态 / 存在性 / 勾选）；
    - 半透明方框 = 当前看得见的那一段；
    - 点一下或按住拖 = 跳到那儿（把点到的那一行对到视口中间，和 VSCode 手感一致）。

    行数少、根本不够一屏时方框占满整条 —— 那就当"整个列表长什么样"的缩略图看。
    颜色是 `set_colors()` 整体塞进来的，控件本身不认识 store（两个窗口的 store 不一样）。
    """

    jumped = QtCore.Signal(float)       # 0..1：视口中心要挪到整份列表的哪个位置

    # 半透明的浓度：只给"正常"那一类状态用（0=看不见、255=原色）。
    # 总览是"看分布 + 找异常"的：正常（存在 / 新增）淡下去当背景，
    # 异常（缺失 / 降级 / 更新）用原色，一眼就从一片淡色里跳出来。
    _ALPHA_DIM = 110

    def __init__(self, theme, parent=None):
        super().__init__(parent)
        self.theme = dict(theme)
        self._colors = []
        self._track = None
        self._v0, self._v1 = 0.0, 1.0
        self._hover = False
        self._dragging = False
        self.setFixedWidth(14)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setMouseTracking(True)
        self.setToolTip(tr("总览：整份列表的缩略图 · 点或拖可跳转"))

    # ---- 对外 ----
    def set_colors(self, colors):
        """颜色列表：每一项可以是 `"#rrggbb"`（原色），也可以是 `(色, alpha)`。

        需要"淡下去"的行由调用方给成元组（正常状态）；异常状态给纯色就行 ——
        这样"哪些该安静、哪些该醒目"由语义决定，控件只管画。
        """
        colors = list(colors or [])
        if self._colors == colors:
            return
        self._colors = colors
        self._track = None
        self.update()

    def set_viewport(self, first, last):
        self._v0 = max(0.0, min(1.0, float(first)))
        self._v1 = max(self._v0, min(1.0, float(last)))
        self.update()

    def set_theme(self, theme):
        self.theme = dict(theme)
        self._track = None
        self.update()

    # ---- 画 ----
    @staticmethod
    def _color_of(项):
        """颜色项 → QColor：`"#rrggbb"` = 原色，`(色, alpha)` = 半透明。无效返回 None。"""
        if not 项:
            return None
        if isinstance(项, (tuple, list)):
            色, 透明 = 项[0], int(项[1])
        else:
            色, 透明 = 项, 255              # 纯色 = 原色（异常状态要醒目）
        画色 = QtGui.QColor(色)
        if not 画色.isValid():
            return None
        画色.setAlpha(max(0, min(255, 透明)))
        return 画色

    def _draw_track(self, p, r):
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        高 = r.height()
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(self.theme.get("entry_bg", "#e8e8e8")))
        p.drawRoundedRect(r, 3.0, 3.0)
        n = len(self._colors)
        if n and 高 > 2.0:
            每行 = 高 / n
            p.setBrush(QtCore.Qt.NoBrush)
            if 每行 >= 4.0:
                # 行高够：一行一个小方块（圆角），上下留 1px 缝；左右也各留 1px，
                # 免得色块顶到圆角背景的边上被啃掉一截
                p.setRenderHint(QtGui.QPainter.Antialiasing, True)
                块高 = 每行 - 1.0
                for i in range(n):
                    画色 = self._color_of(self._colors[i])
                    if 画色 is None:
                        continue
                    p.setBrush(画色)
                    p.drawRoundedRect(
                        QtCore.QRectF(r.left() + 1.0, r.top() + i * 每行,
                                      r.width() - 2.0, 块高), 1.0, 1.0)
            else:
                # 行高不够：**一个像素行一个色，每个像素行只画一次**。
                # 两个坑都在这一步里避掉：
                #  · 别画"细带子 + 圆角"：圆角半径 1px 在 1~3px 高的块上会退化成
                #    一条细透镜，抗锯齿一平均颜色就被冲淡 —— 实测 300 条时勾选蓝
                #    只剩 50%，看着就跟"正常"那种**刻意**淡下去的颜色一样。
                #  · 也别让细带子互相叠：半透明的颜色叠一层就深一层，实测 1200 条时
                #    该淡下去的绿会叠到 0.76，整条反而比稀疏时更艳。
                # 一个像素行取一次色：颜色保持原样、也不会露白缝。
                p.setRenderHint(QtGui.QPainter.Antialiasing, False)
                上 = max(0, int(r.top()))
                下 = min(self.height(), int(r.top() + 高) + 1)
                for y in range(上, 下):
                    i = int((y + 0.5 - r.top()) / 每行)
                    if not (0 <= i < n):
                        continue
                    画色 = self._color_of(self._colors[i])
                    if 画色 is None:
                        continue
                    p.setBrush(画色)
                    p.drawRect(QtCore.QRectF(r.left() + 1.0, float(y),
                                             r.width() - 2.0, 1.0))

    def paintEvent(self, _ev):
        # 滚动只移视口框。颜色、主题、尺寸或屏幕缩放变化时重建底图。
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        dpr = self.devicePixelRatioF()
        size = self.size() * dpr
        if (self._track is None or self._track.size() != size
                or self._track.devicePixelRatioF() != dpr):
            track = QtGui.QPixmap(size)
            track.setDevicePixelRatio(dpr)
            track.fill(QtCore.Qt.transparent)
            with QtGui.QPainter(track) as painter:
                self._draw_track(painter, r)
            self._track = track
        p = QtGui.QPainter(self)
        p.drawPixmap(0, 0, self._track)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        高 = r.height()
        基色 = QtGui.QColor(self.theme.get("card_sel_bar", "#2f7fd1"))
        y0 = r.top() + 高 * self._v0
        y1 = r.top() + 高 * self._v1
        框 = QtCore.QRectF(r.left(), y0, r.width(), max(6.0, y1 - y0))
        填充 = QtGui.QColor(基色)
        # 静止时**不填**：填一层半透明蓝会把下面的色块染偏色（"原色"就不准了），
        # 悬停/拖动时才给一点填充，提示"你现在拖的就是这一段"
        填充.setAlpha(70 if (self._hover or self._dragging) else 0)
        边色 = QtGui.QColor(基色)
        边色.setAlpha(235)
        笔 = QtGui.QPen(边色)
        笔.setWidth(1)
        p.setPen(笔)
        p.setBrush(填充)
        p.drawRoundedRect(框, 2.0, 2.0)

    # ---- 交互 ----
    def _比例(self, y):
        return max(0.0, min(1.0, float(y) / max(1, self.height())))

    def mousePressEvent(self, ev):
        if ev.button() == QtCore.Qt.LeftButton:
            self._dragging = True
            self.jumped.emit(self._比例(ev.position().y()))

    def mouseMoveEvent(self, ev):
        if self._dragging:
            self.jumped.emit(self._比例(ev.position().y()))

    def mouseReleaseEvent(self, _ev):
        self._dragging = False
        self.update()

    def enterEvent(self, ev):
        self._hover = True
        self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self._hover = False
        self.update()
        super().leaveEvent(ev)


class TableDelegate(QtWidgets.QStyledItemDelegate):
    """表格视图的默认绘制 + 一点"进场/退场"效果。

    表格本来用的是 Qt 默认委托（直接画文本），要动透明度就得自己包一层：
    pop_t < 1 时整行半透明、并从左边 12px 滑到位。**不动其它任何绘制逻辑**，
    pop_t 到 1 就直接交给父类，零额外开销。
    """

    def paint(self, painter, option, index):
        it = index.data(ROLE_ITEM)
        pop = float(getattr(it, "pop_t", 1.0) or 1.0) if it is not None else 1.0
        if pop >= 0.999:
            super().paint(painter, option, index)
            return
        painter.save()
        painter.setOpacity(0.10 + 0.90 * pop)
        painter.translate(-(1.0 - pop) * 12, 0)
        super().paint(painter, option, index)
        painter.restore()


class CardDelegate(QtWidgets.QStyledItemDelegate):
    """放大查看、联网搜索和差异扫描共享。动画只影响绘制，不移动命中区域。"""
    ACTIONS = (("info", "ℹ️"), ("reveal", "📂"), ("remove", "🗑"))
    ACTION_W = 30

    def __init__(self, store, theme, parent=None):
        super().__init__(parent)
        self.store = store
        self.theme = theme
        # 操作图标：config 清单不是模组，没有"模组详情"这回事，所以那个图标不出现。
        # store 还可以声明 `card_actions` 来自定义（差异窗口只给 info/reveal，没有"移除"）。
        支持 = getattr(store, "card_actions", None)
        if 支持 is not None:
            self.actions = tuple(a for a in CardDelegate.ACTIONS if a[0] in 支持)
        else:
            self.actions = (CardDelegate.ACTIONS if store.is_mod
                            else tuple(a for a in CardDelegate.ACTIONS if a[0] != "info"))
        self._hover_row = self._leaving = -1
        self._enter_start = self._leave_start = 0.0
        self._hover_t = self._intro_t = 1.0
        self._spring = QtCore.QEasingCurve(QtCore.QEasingCurve.OutBack)
        self._spring.setOvershoot(2.2)
        self._hover_anim = FrameAnim(parent)
        self._hover_anim.valueChanged.connect(self._hover_frame)
        self._intro = FrameAnim(parent)
        self._intro.valueChanged.connect(self._intro_frame)
        self._hover_action = None
        if parent is not None:
            self._rehit = QtCore.QTimer(self)
            self._rehit.setSingleShot(True)
            self._rehit.timeout.connect(self._refresh_hover)
            parent.verticalScrollBar().valueChanged.connect(self._on_scroll)
        self._pix = {}
        self._row_tiles = {}
        # 字号对齐 Tk 卡片（ui/card_list.py：标题 11pt 粗，副标题/描述/chip 都是 9pt）
        self._f_title = QtGui.QFont("Microsoft YaHei", 11)
        self._f_title.setBold(True)
        self._f_small = QtGui.QFont("Microsoft YaHei", 9)

    def _get_hover_row(self):
        return self._hover_row

    def _hover_amount(self, row):
        if row < 0:
            return 0.0
        if row == self._hover_row:
            spring = self._spring.valueForProgress(self._hover_t)
            return self._enter_start + (1 - self._enter_start) * spring
        if row == self._leaving:
            return self._leave_start * (1 - self._hover_t) ** 3
        return 0.0

    def _set_hover_row(self, row):
        if self._hover_row == row:
            return
        self._hover_anim.stop()
        view = self.parent()
        if view is not None:
            qt_button_icons.forget(view.viewport())
        if view is not None and self._leaving >= 0 and self._hover_t < 1:
            view.update(view.model().index(self._leaving, 0))
        # 快速划回上一行时，两张卡都从当前画面续播。
        entering = self._hover_amount(row)
        self._leave_start = self._hover_amount(self._hover_row)
        self._enter_start = entering
        self._leaving, self._hover_row = self._hover_row, row
        duration = fx.ms(215 if row >= 0 else 150, floor=0)
        if view is None:
            return
        if not duration:
            self._hover_frame(1.0)
            return
        self._hover_anim.setDuration(duration)
        self._hover_anim.setStartValue(0.0)
        self._hover_anim.setEndValue(1.0)
        # 同一帧内再次反向时，Qt 可能因插值器仍在零点而跳过首帧信号。
        self._hover_frame(0.0)
        self._hover_anim.start()

    hover_row = property(_get_hover_row, _set_hover_row)

    def _get_hover_action(self):
        return self._hover_action

    def _set_hover_action(self, action):
        if self._hover_action != action:
            self._hover_action = action
            # 放大查看与差异窗口都从新命中按钮的静止帧开始。
            if self.parent() is not None:
                qt_button_icons.forget(self.parent().viewport())

    hover_action = property(_get_hover_action, _set_hover_action)

    def _hover_frame(self, value):
        self._hover_t = value
        view = self.parent()
        for row in (self._hover_row, self._leaving):
            if row >= 0:
                view.update(view.model().index(row, 0))

    def reveal(self):
        """只为首屏开一条时间线，滚到后面的条目始终可读。"""
        self._intro.stop()
        duration = min(240, fx.ms(195, floor=0))
        if not duration or not self.parent().isVisible():
            self._intro_frame(1.0)
            return
        self._intro.setDuration(duration)
        self._intro.setStartValue(0.0)
        self._intro.setEndValue(1.0)
        # 同一帧收到第二批结果时，插值器还在零点，不会再发一次初始值。
        self._intro_frame(0.)
        self._intro.start()

    def _intro_frame(self, value):
        self._intro_t = value
        view = self.parent()
        surface = getattr(view, "surface", None)
        if surface is not None and not surface.widget.isHidden():
            surface.root.setProperty("intro", value)
        else:
            view.viewport().update()

    def settle(self):
        self._finish_intro()
        self._hover_anim.stop()
        self._rehit.stop()
        self._hover_row = self._leaving = -1
        self._hover_t = 1.
        self.hover_action = None
        self.parent().setCursor(QtCore.Qt.ArrowCursor)

    def _finish_intro(self):
        if self._intro_t < 1.0:
            self._intro.stop()
            self._intro_frame(1.0)

    def sizeHint(self, option, index):
        return QtCore.QSize(200, CARD_H)

    def _on_scroll(self):
        self._finish_intro()
        view = self.parent()
        surface = getattr(view, "surface", None)
        # 起滚时退出旧卡片的悬停，滑动期间不逐行启动弹跳或图标动画。
        if getattr(view, "_sw_active", False) and self.hover_row >= 0:
            self.hover_row = -1
        if self.hover_action is not None:
            self.hover_action = None
            view.setCursor(QtCore.Qt.ArrowCursor)
            if surface is not None:
                surface.scene.setCursor(view.cursor())
        if (surface is not None and surface.pointer is not None) or view.viewport().underMouse():
            self._rehit.start(70)

    def _refresh_hover(self):
        viewport = self.parent().viewport()
        surface = getattr(self.parent(), "surface", None)
        if surface is not None and not surface.widget.isHidden():
            if surface.pointer is not None and surface.scene.isExposed():
                self.hover_at(surface.pointer)
                surface.scene.setCursor(self.parent().cursor())
        elif viewport.isVisible() and viewport.underMouse():
            self.hover_at(viewport.mapFromGlobal(QtGui.QCursor.pos()))

    def target_at(self, pos):
        view = self.parent()
        idx = view.indexAt(pos)
        if idx.isValid():
            rect = view.visualRect(idx)
            for i, (name, _) in enumerate(self.actions):
                if self.action_rect(rect, i).contains(pos):
                    return idx.row(), name
        return idx.row(), None

    def hover_at(self, pos):
        view = self.parent()
        if getattr(view, "_sw_active", False):
            # Quick 已保存最新指针位置，普通视口会在停稳后读取系统光标位置。
            if not self._rehit.isActive():
                self._rehit.start(70)
            return
        row, action = self.target_at(pos)
        if (row, action) != (self.hover_row, self.hover_action):
            self.hover_row = row
            self.hover_action = action
            if row >= 0:
                view.update(view.model().index(row, 0))
        view.setCursor(QtCore.Qt.PointingHandCursor if action else QtCore.Qt.ArrowCursor)

    def action_rect(self, rect, i) -> QtCore.QRect:
        """第 i 个操作图标的矩形（从右往左排）。"""
        x = rect.right() - 8 - (len(self.actions) - i) * self.ACTION_W
        return QtCore.QRect(x, rect.center().y() - 12, self.ACTION_W, 24)

    def _icon(self, it):
        key = it.icon_path
        if not key:
            return None
        if key in self._pix:
            return self._pix[key]
        pm = QtGui.QPixmap(key)
        if pm.isNull():
            self._pix[key] = None
            return None
        pm = pm.scaled(ICON_PX * 2, ICON_PX * 2, QtCore.Qt.KeepAspectRatio,
                       QtCore.Qt.SmoothTransformation)
        # 上限抬到 800 并且只清一次就够：以前是「超过 200 全清」，一屏 30 行来回滚
        # 就能把缓存打穿、每次都重新读盘 + SmoothTransformation 缩放，滚动时明显掉帧。
        if len(self._pix) > 800:
            self._pix.clear()
        self._pix[key] = pm
        return pm

    def _status_color(self, it):
        """状态色：调用方可以给 store 挂一个 `status_color(it)` 钩子。

        卡片上的状态现在是第二行的文字 chip（存在/缺失），这个颜色就拿来当它的底色；
        放大窗口默认走"✅ 存在 / ❌ 缺失"那套判据，联网搜索/差异窗口通过钩子自己给色。
        """
        fn = getattr(self.store, "status_color", None)
        if fn is not None:
            try:
                c = fn(it)
                if c:
                    return c
            except Exception:
                pass
        return {"✅ 存在": self.theme.get("ok_fg", "#2e7d32"),
                "❌ 缺失": _fail_red(self.theme)}.get(
                    it.status, self.theme.get("muted_fg", "#999999"))

    def _status_chip(self, it):
        """先按原文取状态基色，再翻译显示文字。空状态不占用卡片空间。"""
        raw = str(getattr(it, "status", "") or "").strip()
        if raw in ("", "…"):
            # 放大查看刚建表时状态是"…"，Tk 把它显示成灰色的"检测中"；
            # 搜索列表的空状态则根本不画 chip
            if raw == "…":
                return tr("检测中"), "#546e7a"
            return "", ""
        label = raw.replace("✅", "").replace("❌", "").strip()
        hit = {"存在": ("#2e7d32", "#ffffff"),
               "缺失": ("#c62828", "#ffffff")}.get(label)
        if hit is None:
            hit = TAG_COLORS.get(raw) or TAG_COLORS.get(label)
        if hit is None:
            hit = (self._status_color(it), "#ffffff")
        return tr(label), hit[0]

    def _config_icon(self, it):
        """config 清单的卡片图标：文件夹 / 文件（带扩展名角标），区分一眼就看得出。

        图由 utils/file_icons 用 PIL 现画（Tk 卡片也用同一份），这里转成 QPixmap 缓存；
        换主题时 _pix.clear() 会把它一起丢掉，按新的深浅重画。
        """
        try:
            from utils.file_icons import config_entry_is_dir, config_entry_icon, _ext_of
            is_dir = config_entry_is_dir(it.entry, it.type)
            ext = "" if is_dir else _ext_of(it.entry)
            dark = _is_dark(self.theme)
        except Exception:
            return None
        key = ("cfg", is_dir, ext, dark)
        if key in self._pix:
            return self._pix[key]
        pm = None
        try:
            im = config_entry_icon(("x/" if is_dir else "x." + ext) if (is_dir or ext) else "x",
                                   "文件夹" if is_dir else "文件", size=ICON_PX * 2, dark=dark)
            if im is not None:
                im = im.convert("RGBA")
                qi = QtGui.QImage(im.tobytes("raw", "RGBA"), im.width, im.height,
                                  im.width * 4, QtGui.QImage.Format_RGBA8888).copy()
                pm = QtGui.QPixmap.fromImage(qi)
        except Exception:
            pm = None
        self._pix[key] = pm
        return pm

    def _fallback_icon(self, title):
        key = ("fb", title)
        if key not in self._pix:
            if len(self._pix) > 800:
                self._pix.clear()
            self._pix[key] = mod_style.fallback_icon(title)
        return self._pix[key]

    def paint(self, painter, option, index):
        it = index.data(ROLE_ITEM)
        if it is None:
            return
        row = index.row()
        # 首屏只改变整行的位置和透明度。Qt Quick 在 CardSurface.qml 中合成同一效果，
        # 不把时间线画进纹理，否则每一帧都要重排、栅格化、上传全部可见行。
        if row < 10 and self._intro_t < 1:
            progress = min(1., max(0., (self._intro_t - row * .03) / .73))
            remaining = (1. - progress) ** 3
            painter.save()
            painter.setOpacity(1. - .62 * remaining)
            translate_slide(painter, QtCore.QPointF(14. * remaining, 4. * remaining))
            self.paint_row(painter, option, it, row)
            painter.restore()
        else:
            self.paint_row(painter, option, it, row)

    def paint_row(self, painter, option, it, row):
        lift = self._hover_amount(row)
        sel = min(1.0, max(0.0, float(it.sel_t)))
        pop = float(getattr(it, "pop_t", 1.0))
        # 整数缩放下逐像素滚动也会多次补画同一行。视口复用静态行位图，
        # 离屏绘制沿用原来的分数缩放缓存策略，动画中的行仍逐帧实画。
        view = self.parent()
        if (view is not None and not lift and sel in (0., 1.) and pop == 1.
                and option.rect.isValid()):
            device = painter.device()
            dpr = device.devicePixelRatioF()
            # 离屏画布(测试替身、导出)仍走实画，避免静态缓存绕过它的绘制设备。
            if not dpr.is_integer() or device is view.viewport():
                tile = self.row_tile(option, it, row, dpr, lift, sel, pop)
                painter.drawPixmap(option.rect.topLeft(), tile)
                return
        self._paint_card(painter, option, it, row, lift, sel, pop)

    def row_tile(self, option, it, row, dpr, lift, sel, pop):
        """Qt Quick 与视口快照复用同一张静态行图，动态行不覆盖静态缓存。"""
        rect = option.rect
        sel = min(1., max(0., float(sel)))
        static = not lift and sel in (0., 1.) and pop == 1.
        if static:
            key = (rect.size(), dpr, self.theme, it, sel, it.failed, it.title, it.subtitle,
                   it.name, it.version, it.desc, it.status, tuple(it.tags or ()), it.icon_path,
                   getattr(it, "type", None))
            cached = self._row_tiles.get(row)
            if cached is not None and cached[0] == key:
                return cached[1]
            # 只留视口附近的行，避免长列表滚动时缓存随条目数增长。
            rows = self.parent().viewport().height() // rect.height() + 2
            if len(self._row_tiles) >= rows * 2:
                self._row_tiles = {i: tile for i, tile in self._row_tiles.items()
                                   if abs(i - row) < rows}
        tile = QtGui.QPixmap(rect.size() * dpr)
        tile.setDevicePixelRatio(dpr)
        tile.fill(QtCore.Qt.transparent)
        with QtGui.QPainter(tile) as local:
            local.translate(-rect.topLeft())
            self._paint_card(local, option, it, row, lift, sel, pop)
        if static:
            self._row_tiles[row] = (key, tile)
        return tile

    def _paint_card(self, painter, option, it, row, lift, sel, pop):
        hover = min(1.0, lift)
        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        if pop < 1:
            painter.setOpacity(painter.opacity() * pop)
            painter.translate(-(1 - pop) * 16, 0)
        rect = QtCore.QRectF(option.rect).adjusted(CARD_MARGIN, 4, -CARD_MARGIN, -4)
        th = self.theme
        accent = th.get("card_sel_bar", "#3286df")
        fill = _mix(th.get("entry_bg", "#ffffff"), accent, .07 * hover)
        if sel:
            fill = _mix(fill, th.get("card_sel_bg", "#d4e6f8"), sel)
        fg = th.get("fg", "#222222")
        muted = _mix(fill, fg, .69)
        edge = _mix(fill, fg, .10)
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(_qcolor("#000000", int(12 + 22 * hover)))
        painter.drawRoundedRect(rect.translated(0, 1 + hover), RADIUS, RADIUS)
        # 底板和内容一起浮起，对齐物理像素。过冲留给图标，避免文字回落时抖一格。
        if hover:
            dpr = painter.device().devicePixelRatioF()
            painter.translate(0, -round(2 * hover * dpr) / dpr)
        border = _mix(edge, accent, max(.55 * hover, sel))
        # 底色与描边对齐同一外沿，壁纸只改变卡片底色透明度。
        # 常态/悬停 1 物理像素、选中 2 物理像素，和清单聚焦框同一规格。
        from ui.qt_main import look
        panel = _qcolor(fill, 205 if getattr(self.parent(), "wallpaper", False) else 255)
        look.draw_physical_rounded_border(painter, rect, RADIUS, border,
                                          2 if sel >= .5 else 1, fill=panel)

        icon = QtCore.QRectF(rect.left() + 13, rect.center().y() - ICON_PX / 2,
                             ICON_PX, ICON_PX)
        pm = self._icon(it) if self.store.is_mod else self._config_icon(it)
        grow = 2 * lift
        artwork = icon.adjusted(-grow, -grow, grow, grow)
        artwork.translate(0, -lift)
        mod_style.draw_icon(painter, artwork, pm or self._fallback_icon(it.title))
        if sel > .01:
            painter.save()
            painter.translate(artwork.bottomRight() - QtCore.QPointF(3, 3))
            # 选中底色沿用原进度，勾标单独弹出再收回到原尺寸。
            badge = sel + 2 * sel * (1 - sel)
            painter.scale(badge, badge)
            painter.setPen(QtGui.QPen(QtGui.QColor(fill), 2))
            painter.setBrush(QtGui.QColor(th.get("accent_fill", "#236aca")))
            painter.drawEllipse(QtCore.QPointF(), 10, 10)
            painter.setPen(QtGui.QPen(QtGui.QColor(th.get("accent_ink", "#ffffff")), 2, QtCore.Qt.SolidLine,
                                      QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
            painter.drawPolyline([QtCore.QPointF(-4, 0), QtCore.QPointF(-1, 3),
                                  QtCore.QPointF(5, -3)])
            painter.restore()

        left = icon.right() + 15
        right = rect.right() - 16
        if self.actions:
            right -= len(self.actions) * self.ACTION_W
        top = rect.top() + 9
        align = QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter
        painter.setFont(self._f_small)
        if _has_value(it.version):
            version = str(it.version)
            if isinstance(it, SearchCardItem):
                version = it.version_text()
            elif not version.lower().startswith("v"):
                version = "v" + version
            version = self._elide(painter, version, (right - left) * .32)
            width = painter.fontMetrics().horizontalAdvance(version) + 2
            right -= width
            kind = _version_kind(it._r) if isinstance(it, SearchCardItem) else "id"
            painter.setPen(QtGui.QColor(ink(th, kind)))
            painter.drawText(QtCore.QRectF(right, top, width, 24), align, version)
            right -= 14

        painter.setFont(self._f_title)
        title_color = ink(th, "path") if it.title == it.name else fg
        painter.setPen(QtGui.QColor(_fail_red(th) if it.failed else title_color))
        title = self._elide(painter, it.title, right - left)
        painter.drawText(QtCore.QRectF(left, top, right - left, 24), align, title)
        sx = left + painter.fontMetrics().horizontalAdvance(title) + 12
        painter.setFont(self._f_small)
        sub = it.subtitle or it.name
        if sub and sub != it.title and right - sx > 45:
            # 搜索副标题最后一段是下载量。按现有省略宽度分段，不额外排版描述。
            text = self._elide(painter, tr(sub), right - sx)
            author, marker, downloads = text.partition("⬇") if isinstance(it, SearchCardItem) else (text, "", "")
            painter.setPen(QtGui.QColor(ink(th, "path" if sub == it.name else "id")))
            painter.drawText(QtCore.QRectF(sx, top, right - sx, 24), align, author)
            if marker:
                sx += painter.fontMetrics().horizontalAdvance(author)
                painter.setPen(QtGui.QColor(ink(th, "number")))
                painter.drawText(QtCore.QRectF(sx, top, right - sx, 24), align, marker + downloads)

        right = rect.right() - 16 - len(self.actions) * self.ACTION_W
        status, color = self._status_chip(it)
        if status and isinstance(it, SearchCardItem) and not it._r.get("is_match"):
            status = "⬆ " + status
        chips = [(status, color)] if status else []
        for tag in it.tags or []:
            if tag and tag != it.status:
                chips.append((tr(str(tag)), _tag_color(str(tag))[0]))
        x = left
        for label, color in chips[:4]:
            width = painter.fontMetrics().horizontalAdvance(label) + 16
            if x + width > right - (82 if it.desc else 0):
                break
            chip = QtCore.QRectF(x, top + 28, width, 21)
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(QtGui.QColor(_mix(fill, color, .18)))
            painter.drawRoundedRect(chip, 6, 6)
            painter.setPen(QtGui.QColor(_mix(color, fg, .56)))
            painter.drawText(chip, QtCore.Qt.AlignCenter, label)
            x += width + 6
        if it.desc and right - x > 30:
            if x > left:
                x += 5
            painter.setPen(QtGui.QColor(muted))
            painter.drawText(QtCore.QRectF(x, top + 28, right - x, 21), align,
                             self._elide(painter, it.desc, right - x))

        if hover and self.actions:
            painter.setOpacity(painter.opacity() * hover)
            viewport = self.parent().viewport() if self.parent() is not None else None
            area = QtCore.QRect()
            for i, (name, glyph) in enumerate(self.actions):
                r = self.action_rect(option.rect, i)
                active = row == self.hover_row and name == self.hover_action
                painter.setPen(QtCore.Qt.NoPen)
                painter.setBrush(_qcolor(fg, 38 if active else 12))
                painter.drawRoundedRect(QtCore.QRectF(r.adjusted(2, 0, -2, 0)), 6, 6)
                # 浮起整张卡时仍只让鼠标命中的操作图标动。
                if active:
                    area = r
                slot = QtCore.QRectF(r.adjusted(5, 2, -5, -2))
                qt_button_icons.draw(viewport, painter, glyph.rstrip("\ufe0f"), slot,
                                     fg, schedule=False, hovered=active)
            if viewport is not None and row == self.hover_row and viewport.isVisible():
                if area.isEmpty() or not viewport.isEnabled():
                    qt_button_icons.forget(viewport)
                else:
                    qt_button_icons.schedule_area(viewport, area.adjusted(0, -3, 0, 0))
        painter.restore()

    @staticmethod
    def _elide(painter, text, width) -> str:
        return painter.fontMetrics().elidedText(str(text), QtCore.Qt.ElideRight,
                                               max(10, int(width)))


# --------------------------------------------------------------------------- #
# 详情窗口（Qt 版）
# --------------------------------------------------------------------------- #
class _CardInput(TransitionInput):
    """返回命令直接交给详情页，避免通用输入处理先把侧滑跳到终点。"""

    def eventFilter(self, obj, event):
        kind = event.type()
        if isinstance(obj, DetailDialog):
            # 在移动的按钮边缘按下时，Qt 会把松手事件发给下面的详情页。
            # 即使松手前动画已结束，仍按按下时的可见范围判断能否返回。
            if kind == QtCore.QEvent.Hide:
                obj.removeEventFilter(self)
            elif kind == QtCore.QEvent.MouseButtonRelease and event.button() == QtCore.Qt.LeftButton:
                obj.removeEventFilter(self)
                if self._back_rect.contains(event.position().toPoint()) and obj.close_btn.isVisible():
                    obj.close_btn.click()
                return True
            return False
        if obj is self._handle and kind in (QtCore.QEvent.KeyPress, QtCore.QEvent.MouseButtonPress):
            layer = self.parent()
            stack = layer.parentWidget()
            if stack.currentIndex() == 1 and self._return_input(stack.detail, layer.offset(), event):
                return False
        return super().eventFilter(obj, event)

    def _return_input(self, detail, offset, event):
        button = detail.close_btn
        if event.type() == QtCore.QEvent.KeyPress:
            return event.key() == QtCore.Qt.Key_Escape or (button.hasFocus() and event.key() in (
                QtCore.Qt.Key_Space, QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter))
        if not button.isVisible() or event.button() != QtCore.Qt.LeftButton:
            return False
        pos = button.mapFromGlobal(event.globalPosition().toPoint())
        if button.rect().contains(pos):
            return True
        moved = button.rect().translated(round(offset), 0)
        if not moved.contains(pos):
            return False
        self._back_rect = moved.translated(button.mapTo(detail, QtCore.QPoint()))
        detail.installEventFilter(self)
        return True


class _CardReveal(PaintWidget):
    """与 QuickCards.qml 共用一条运动规律。列表原地淡出，详情从右侧滑入。"""

    def __init__(self, stack):
        super().__init__(stack)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.setAttribute(QtCore.Qt.WA_OpaquePaintEvent)
        self.hide()
        self.cards = self.detail = None
        self.progress = 0.
        self._input = _CardInput(self, stack.finish)
        self.anim = FrameAnim(self, smooth_long_frames=True)
        self.anim.setEasingCurve(QtCore.QEasingCurve.InOutCubic)
        self.anim.valueChanged.connect(self._step)
        self.anim.finished.connect(stack.finish)

    @staticmethod
    def snapshot(page):
        # 无壁纸时也保留透明边距，避免滑动的纯色底再次遮暗列表。
        from ui.qt_main.popup_backdrop import page_snapshot
        return page_snapshot(page, QtCore.Qt.transparent)

    def refresh_detail(self):
        stack = self.parentWidget()
        if self.isVisible() and stack.currentIndex() == 1:
            # 缓存命中时只替换内容，继续原来的时间线。
            self.detail = self.snapshot(stack.detail)
            self.update()

    def play(self, opening):
        self.anim.stop()
        start, end = (0., 1.) if opening else (1., 0.)
        if not self.isHidden():
            start = self.progress
        duration = round(fx.ms(210, floor=0) * abs(end - start))
        if not duration:
            self.parentWidget().finish()
            return
        # 折返时保留两张前景和当前进度，不让旧时间线发出端点帧。
        with QtCore.QSignalBlocker(self.anim):
            self.anim.setCurrentTime(0)
            self.anim.setDuration(duration)
            self.anim.setStartValue(start)
            self.anim.setEndValue(end)
        self.progress = start
        self.setGeometry(self.parentWidget().rect())
        self.raise_()
        self.show()
        self.update()
        self.anim.start()

    def _step(self, progress):
        if not fx.anim_scale():
            self.parentWidget().finish()
            return
        self.progress = progress
        self.update()

    def offset(self):
        return 40. * (1. - self.progress)

    def draw_content(self, p):
        from ui.qt_main.popup_backdrop import paint_under
        paint_under(self, p, self.parentWidget().host.theme["bg"])
        t = self.progress
        if self.cards is not None and t < 1:
            p.setOpacity(1. - t)
            p.drawPixmap(0, 0, self.cards)
        if self.detail is not None and t > 0:
            p.setOpacity(t)
            draw_slide(p, self.detail, QtCore.QPointF(self.offset(), 0))


class DetailStack(QtWidgets.QStackedWidget):
    """卡片与详情共用顶层窗口，列表和过滤条件在详情期间留在原页。"""

    _detail_warmed = False

    def __init__(self, host, frame):
        super().__init__(host)
        self.host = host
        self.addWidget(frame)
        self.detail = None
        self._last_detail = None
        self._project_cache = None
        self._entering_cards = None
        self.reveal = None
        self.back_key = QtGui.QShortcut(QtGui.QKeySequence("Esc"), self)
        self.back_key.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
        self.back_key.setEnabled(False)
        self.back_key.activated.connect(self._escape)

    def _escape(self):
        search = getattr(self.detail, "_search_panel", None)
        if search is not None and search.isVisible() and search._project is not None:
            search._project.close()
        else:
            self.back()

    def bind_cards(self, cards, callback):
        # 显示后才添加第一个 QOpenGLWidget 会让 Qt 隐藏并重建顶层窗口。
        # 仅在有详情入口的窗口提前创建，离屏预热和每次打开详情都复用它。
        self.reveal = _CardReveal(self)
        self.entrance = PageEntrance(self)
        self.currentChanged.connect(self.entrance.finish)
        self.open_row = callback
        cards.viewport().installEventFilter(self)

    def _warm_detail(self):
        # 字体和样式缓存由同进程的放大窗口、差异窗口共用，只离屏绘制一次。
        host = getattr(self, "host", None)
        cards = getattr(host, "cards", None) if host is not None else None
        if not _qt_valid(host) or not _qt_valid(cards):
            return
        if (DetailStack._detail_warmed or not cards.isVisible()
                or self.detail is not None or fx.anim_scale() <= 0):
            return
        if cards._sw_busy() or QtWidgets.QApplication.mouseButtons():
            QtCore.QTimer.singleShot(300, self, self._warm_detail)
            return
        page = DetailDialog(Entry(""), self.host.theme, None, self, back=self.back)
        try:
            page.resize(self.size().boundedTo(QtCore.QSize(880, 600)))
            page.grab()
            DetailStack._detail_warmed = True
        finally:
            page.deleteLater()

    def eventFilter(self, obj, ev):
        if not _qt_valid(self):
            return False
        host = getattr(self, "host", None)
        cards = getattr(host, "cards", None) if _qt_valid(host) else None
        if not _qt_valid(cards):
            return False
        if ev.type() == QtCore.QEvent.Show and not DetailStack._detail_warmed:
            QtCore.QTimer.singleShot(400, self, self._warm_detail)
        # 吃掉按下和系统随后生成的菜单事件，避免勾选或重复打开。
        if ev.type() == QtCore.QEvent.ContextMenu:
            return True
        if ev.type() in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick,
                         QtCore.QEvent.MouseButtonRelease) and ev.button() == QtCore.Qt.RightButton:
            if ev.type() == QtCore.QEvent.MouseButtonRelease:
                index = cards.indexAt(ev.position().toPoint())
                if index.isValid() and self.detail is None:
                    self.open_row(index.row())
            return True
        return super().eventFilter(obj, ev)

    def _drop_last_detail(self):
        if self._last_detail is not None:
            self._last_detail.deleteLater()
            self._last_detail = None

    def _detail_page(self, item, display, on_reveal, project, online):
        host = self.host
        # 扫描、改名和差异行都可能改变详情内容。只复用同一条目、同一核验结果
        # 和相同的可见字段，不能用可能随排序而变的行号作为缓存键。
        key = (item, display.entry, display.path, display.name, display.title, display.icon_path,
               display.type, display.modid, display.version, display.size, display.status,
               display.desc, tuple(display.tags or ()), display.scanned, dict(host.env or {}),
               dict(project) if project else None)
        page = self._last_detail
        if not online and page is not None and page.cache_key == key:
            matched = page.matched_page
            if matched is None or (not matched.closed and
                                   (matched.project is not None or "project" in matched.pending)):
                self._last_detail = None
                if matched is not None:
                    matched.set_parked(False)
                return page
        self._drop_last_detail()
        if project and self._project_cache is None:
            from ui.qt_project import CardProjectCache
            self._project_cache = CardProjectCache(self)
        page = DetailDialog(display, host.theme, on_reveal, self, env=host.env, back=self.back,
                            mods_dir=getattr(host.store, "mods_dir", None), project=project,
                            card_cache=self._project_cache)
        page.cache_key = key
        return page

    def open_item(self, row, on_reveal, *, display_item=None, online=False, project=None):
        host = self.host
        if not host._alive or not 0 <= row < len(host.store.order):
            return None
        if self.detail is not None and self.currentIndex() == 0:
            self.finish()  # 返回动画尚未结束，不能把新请求送进旧详情。
        if self.detail is not None:
            if online:
                self.detail.tabs.setCurrentIndex(1)
            return self.detail
        cards = host.cards
        if cards._sw_busy():
            cards._sw_cancel()
        item = host.store.at(row)
        page = self._detail_page(item, display_item or item, on_reveal, project, online)
        if online:
            # 直达搜索时先构造目标页，避免内层页签动画和整页侧滑叠加。
            page.tabs.setCurrentIndex(1)
        DetailStack._detail_warmed = True
        self.detail = page
        self.item = item
        self.addWidget(page)
        self.back_key.setEnabled(True)
        layer = self.reveal
        animate = self.isVisible() and fx.anim_scale() > 0
        page.banner.defer_rise(animate)
        if animate:
            host.card_delegate._finish_intro()
        if cards.surface is not None:
            cards.surface.suspend()
        if animate:
            layer.cards = layer.snapshot(self.widget(0))
            # 原生 Quick 子窗不在 QWidget 快照中，也不能盖到过渡层之上。
            # 搜索结果可能提前到达，交接完成前由视口直接绘制行图。
            panel = getattr(page, "_search_panel", None)
            if panel is not None and panel.cards.surface is not None:
                self._entering_cards = panel.cards
                panel.cards.surface.suspend()
        self.setCurrentWidget(page)
        page.close_btn.setFocus()
        if animate:
            layer.detail = layer.snapshot(page)
            layer.play(True)
        return page

    def back(self):
        if self.detail is None or self.currentIndex() == 0:
            return
        self.detail.entrance.finish()
        animate = self.isVisible() and fx.anim_scale() > 0
        layer = self.reveal
        if animate and layer.isHidden():
            search = getattr(self.detail, "_search_panel", None)
            if search is not None and search.cards.isVisible() and search.cards.surface is not None:
                search.cards.surface.suspend()
            layer.detail = layer.snapshot(self.detail)
            # 切回列表之前暂停，避免第一帧原生子窗先于淡入出现。
            if self.host.cards.surface is not None:
                self.host.cards.surface.suspend()
        self.setCurrentIndex(0)
        self.host.cards.setFocus(QtCore.Qt.OtherFocusReason)
        if animate:
            if layer.cards is None:
                layer.cards = layer.snapshot(self.widget(0))
            layer.play(False)
        else:
            self.finish()

    def finish(self):
        if self.reveal is None:
            return
        self.reveal.anim.stop()
        self.reveal.hide()
        self.reveal.cards = self.reveal.detail = None
        entering, self._entering_cards = self._entering_cards, None
        if self.currentIndex() == 1 and self.detail is not None:
            self.detail.banner.defer_rise(False)
            if entering is not None and entering.surface is not None:
                entering.surface.resume()
        if self.currentIndex() == 0 and self.detail is not None:
            surface = self.host.cards.surface
            if surface is not None and surface.widget.isHidden():
                surface.resume()
            self.back_key.setEnabled(False)
            page = self.detail
            self.removeWidget(page)
            self.detail = self.item = None
            # 只保留最近一页。搜索页有独立的导航和原生子窗，退出即释放。
            if self.host._alive and not hasattr(page, "_search_panel"):
                self._last_detail = page
                matched = page.matched_page
                if matched is not None:
                    matched.set_parked(True)
                    matched.tabs.setCurrentIndex(0)
                    page.tabs.setCurrentWidget(matched)
            else:
                page.deleteLater()
        if not self.host._alive:
            self._drop_last_detail()
            if self._project_cache is not None:
                self._project_cache.clear()
                self._project_cache = None

    def set_theme(self, theme):
        self.finish()
        self._drop_last_detail()
        if self.detail is not None:
            self.detail.set_theme(theme)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.reveal is not None and not self.reveal.isHidden():
            self.finish()

    def hideEvent(self, event):
        self.finish()
        super().hideEvent(event)


class DetailDialog(QtWidgets.QDialog):
    """本地信息、独立的联网搜索和右键直达的已核验项目共用一个详情页。"""

    def __init__(self, it: Entry, theme: dict, on_reveal, parent=None, env=None, back=None,
                 *, mods_dir=None, project=None, card_cache=None):
        super().__init__(parent)
        self._mods_dir = mods_dir
        self.theme = theme
        self.env = dict(env or {})
        self.setWindowTitle(tr("模组详情"))
        if back is None:
            _set_window_icon(self)
            fit_window(self, 720, 520, 940, 700)
        else:
            self.setWindowFlags(QtCore.Qt.Widget)
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(16, 10, 16, 12)
        self.tabs = mod_style.ModTabs()
        self.entrance = (parent.entrance if back is not None and isinstance(parent, DetailStack)
                         else PageEntrance(self))
        outer.addWidget(self.tabs)
        page = QtWidgets.QWidget()
        self.tabs.addTab(page, tr("📋 本地详情") if project else tr("📋 详情"))
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(0, 10, 0, 0)
        lay.setSpacing(10)
        self.banner = mod_style.ModBanner(it, _is_dark(theme))
        lay.addWidget(self.banner)

        info = QtWidgets.QFrame()
        info.setObjectName("modInfo")
        grid = QtWidgets.QGridLayout(info)
        grid.setContentsMargins(14, 10, 14, 10)
        grid.setHorizontalSpacing(15)
        grid.setVerticalSpacing(3)
        fields = (("Mod ID", it.modid), (tr("版本"), it.version),
                  (tr("类型"), it.type), (tr("大小(KB)"), it.size),
                  (tr("状态"), tr(it.status)))
        status_kind = _STATUS_KINDS.get(it.status)
        kinds = ("id", "id", "id", "number", status_kind)
        for column, (title, value) in enumerate(fields):
            label = QtWidgets.QLabel(title)
            label.setObjectName("meta")
            grid.addWidget(label, 0, column)
            grid.addWidget(self._field(title, value, kinds[column]), 1, column)
            grid.setColumnStretch(column, 3 if column < 2 else 2)
        lay.addWidget(info)

        path = QtWidgets.QHBoxLayout()
        path.addWidget(QtWidgets.QLabel(tr("📁 完整路径")))
        self.path_field = self._field(tr("📁 完整路径"), it.path, "path")
        self.path_field.setObjectName("modPath")
        self.path_field.setFixedHeight(32)
        path.addWidget(self.path_field, 1)
        lay.addLayout(path)

        heading = QtWidgets.QHBoxLayout()
        heading.addWidget(QtWidgets.QLabel(tr("📝 描述")))
        heading.addStretch(1)
        self._tags = []
        for tag in (it.tags or [])[:8]:
            label = QtWidgets.QLabel(tr(str(tag)))
            label.setTextFormat(QtCore.Qt.PlainText)
            label.setToolTip(label.text())
            label.setAlignment(QtCore.Qt.AlignCenter)
            label.setMinimumWidth(0)
            label.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Fixed)
            heading.addWidget(label)
            self._tags.append((label, _tag_color(str(tag))[0]))
        lay.addLayout(heading)
        self._desc = _DescEdit()
        self._desc.setReadOnly(True)
        self._desc.setPlainText(it.desc or tr("（该模组未提供描述）"))
        self._desc_colors = DataHighlighter(self._desc.document(), theme)
        lay.addWidget(self._desc, 1)
        btns = QtWidgets.QHBoxLayout()
        btns.addStretch(1)
        self.reveal = AnimButton(tr("📂 打开所在位置"), "#277ad9", "#335ec5", theme)
        self.reveal.setEnabled(bool(it.path))
        self.reveal.clicked.connect(lambda: on_reveal(it.path))
        self.close_btn = AnimButton.secondary(tr("← 返回列表") if back else tr("关闭"), theme)
        self.close_btn.clicked.connect(back or self.accept)
        for button in (self.reveal, self.close_btn):
            button.setFixedHeight(36)
            button.setMinimumWidth(button.sizeHint().width() + 20)
        btns.addWidget(self.reveal)
        if back:
            # QTabWidget 按 sizeHint 给角落留位，直接放带最小宽度的按钮会裁掉右边。
            self.close_btn.setFixedHeight(30)
            corner = QtWidgets.QWidget()
            layout = QtWidgets.QHBoxLayout(corner)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.addWidget(self.close_btn)
            self.tabs.setCornerWidget(corner)
        else:
            btns.addWidget(self.close_btn)
        lay.addLayout(btns)
        self._back = back
        self._style_detail(theme)
        from ui.qt_main.popup_backdrop import attach
        attach(self, manual=back is not None)
        self._item = it
        if back:
            # 初次进入只构造可见内容。联网控件等用户切到第二页时再初始化。
            self._search_tab = QtWidgets.QWidget()
            self.tabs.addTab(self._search_tab, tr("🌐 联网搜索"))
            self.tabs.currentChanged.connect(self._load_search)
        else:
            self._load_search(1)
        self.matched_page = None
        if project and _verified_project(project):
            # 直达与搜索是两条独立路径。不要为了显示一个项目而启动关键词、图标和版本搜索。
            from ui.qt_project import ProjectPage
            hit = dict(project, title=project.get("title") or it.title)
            filters = (self.env.get("mc") or "", self.env.get("loader") or "")
            matched = self.matched_page = ProjectPage(hit, filters, it.icon_path, theme, self.tabs,
                                                      card_cache=card_cache)
            matched.back_button.hide()  # 外侧常驻「返回列表」
            matched.back.connect(back or self.accept)
            matched.descriptionReady.connect(self._description_ready)
            matched.tabs.currentChanged.connect(self.entrance.finish)
            platform = "CurseForge" if matched.source == "curseforge" else "Modrinth"
            self.tabs.addTab(matched, trp("{0} 详情", platform))
            self.tabs.setCurrentWidget(matched)
        # 先构造懒加载的联网页，再截取可见内容，避免首帧是一块空白。
        self.tabs.currentChanged.connect(self._tab_changed)

    def _description_ready(self):
        if not self.matched_page.isVisible():
            return
        self.entrance.refresh()
        stack = self.parentWidget()
        if isinstance(stack, DetailStack) and stack.detail is self:
            stack.reveal.refresh_detail()

    def _tab_changed(self, index):
        self.entrance.finish()
        panel = getattr(self, "_search_panel", None)
        if panel is not None:
            self._sync_navigation()
        if index < 0 or self.tabs.tabBar().keyboard_select:
            return
        surface = panel.cards.surface if index == 1 and panel is not None else None
        self.entrance.play(self.tabs.currentWidget(), 1 if index else -1, self.theme["bg"],
                           surface=surface)

    def _load_search(self, index):
        if index != 1 or hasattr(self, "_search_panel"):
            return
        it = self._item
        try:
            # 后台还没填充路径时，清单条目可能只是相对于实例 mods 目录的文件名。
            path = it.path
            if self._mods_dir and not it.scanned and not Path(path).is_absolute():
                path = str(self._mods_dir / it.entry)
            panel = OnlineSearchDialog(it.title, guess_query(it), str(it.version or ""),
                                       str(it.modid or ""), self.theme,
                                       self._search_tab if self._back else self, env=self.env, host=self,
                                       jar_path=path)
            panel.btn_close.hide()
            if self._back:
                panel.installEventFilter(self)
                layout = QtWidgets.QVBoxLayout(self._search_tab)
                layout.setContentsMargins(0, 0, 0, 0)
                layout.addWidget(panel)
                # 给已显示的标签页动态加子控件，Qt 默认要到下一轮才 show。
                # 在截取首帧前就完成显示和排版，避免只有背景的空快照。
                panel.show()
                layout.activate()
            else:
                self.tabs.addTab(panel, tr("🌐 联网搜索"))
            self._search_panel = panel
            panel.projectChanged.connect(self._sync_navigation)
        except Exception as e:
            trace_exc(tr("DetailDialog/联网搜索标签"), e)

    def _sync_navigation(self):
        # 阅读项目时只保留一层导航，返回搜索后再显示宿主标签和返回列表按钮。
        reading = self.tabs.currentIndex() == 1 and self._search_panel._project is not None
        self.tabs.tabBar().setVisible(not reading)
        if self.tabs.cornerWidget() is not None:
            self.tabs.cornerWidget().setVisible(not reading)
        # 页签栏的显隐会异步改变内容区域高度。只交付这一处布局请求，
        # 让返回快照和落地后的结果列表对齐，不在这里重入整个事件循环。
        QtCore.QCoreApplication.sendPostedEvents(self.tabs, QtCore.QEvent.LayoutRequest)

    def eventFilter(self, obj, ev):
        # 嵌套的 QDialog 默认自行吞掉 Esc，宿主未激活时快捷键也收不到。
        if (ev.type() == QtCore.QEvent.KeyPress and ev.key() == QtCore.Qt.Key_Escape
                and obj is getattr(self, "_search_panel", None)):
            self._back()
            return True
        return super().eventFilter(obj, ev)

    def reject(self):
        if self._back:
            self._back()
        else:
            super().reject()

    @staticmethod
    def _field(title, value, kind):
        text = str(value) if value is not None and value != "" else "—"
        field = QtWidgets.QLineEdit(text)
        if kind and _has_value(text):
            field.setProperty("dataKind", kind)
        field.setReadOnly(True)
        field.setCursorPosition(0)
        field.setAccessibleName(title)
        field.setToolTip(text)
        field.setMinimumWidth(0)
        field.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        return field

    def _style_detail(self, theme):
        bg, fg, surface = theme["bg"], theme["fg"], theme["entry_bg"]
        edge = _mix(surface, fg, .14)
        muted = theme["muted_fg"]
        accent = theme["card_sel_bar"]
        self.banner.dark = _is_dark(theme)
        self.banner.update()
        self.tabs.tabBar().set_color(theme["card_sel_bg"])
        self.reveal.theme = self.close_btn.theme = theme
        self._desc_colors.set_theme(theme)
        tab_padding = 12 if self._back else 8
        # 内嵌详情直接透出卡片窗口的背景，避免重复取景。
        self.setStyleSheet(f"""
            QDialog {{ background:{"transparent" if self._back else bg}; }}
            QLabel {{ color:{fg}; }}
            QLabel#meta {{ color:{muted}; }}
            QTabWidget::pane {{ border:0; }}
            QTabBar::tab {{ padding:{tab_padding}px 20px; color:{muted}; margin-right:6px;
                            font-weight:bold; border:none; background:transparent; }}
            QTabBar::tab:hover {{ color:{fg}; }}
            QTabBar::tab:selected {{ color:{theme['card_sel_fg']}; }}
            QFrame#modInfo, QTextEdit {{ background:{surface}; border:1px solid {edge};
                                        border-radius:12px; }}
            QFrame#modInfo QLineEdit {{ color:{fg}; background:transparent;
                                        font-weight:bold; border:0; padding:0; }}
            QLineEdit#modPath {{ color:{fg}; background:{surface}; border:1px solid {edge};
                                 border-radius:8px; padding:0 10px; }}
            QLineEdit#modPath:focus {{ border-color:{accent}; }}
            QLineEdit#modPath[dataKind="path"] {{ color:{ink(theme, "path")}; }}
            QFrame#modInfo QLineEdit[dataKind="id"] {{ color:{ink(theme, "id")}; }}
            QFrame#modInfo QLineEdit[dataKind="number"] {{ color:{ink(theme, "number")}; }}
            QFrame#modInfo QLineEdit[dataKind="bad"] {{ color:{ink(theme, "bad")}; }}
            QFrame#modInfo QLineEdit[dataKind="warn"] {{ color:{ink(theme, "warn")}; }}
            QFrame#modInfo QLineEdit[dataKind="good"] {{ color:{ink(theme, "good")}; }}
            QTextEdit {{ padding:12px; color:{fg}; font-size:10pt; }}
        """)
        for label, color in self._tags:
            label.setStyleSheet("background:%s;color:%s;border-radius:6px;padding:3px 8px;"
                                % (_mix(bg, color, .17), _mix(color, fg, .58)))

    def resizeEvent(self, event):
        self.entrance.finish()
        super().resizeEvent(event)

    def set_theme(self, theme: dict):
        self.entrance.finish()
        self.theme = dict(theme)
        self._style_detail(self.theme)
        if self.matched_page is not None:
            self.matched_page.set_theme(self.theme)
        if hasattr(self, "_search_panel"):
            self._search_panel.set_theme(self.theme)
        if getattr(self, "_native_styled", False):
            style_window_hwnd(int(self.winId()), _is_dark(self.theme))
        self.update()

    def showEvent(self, ev):
        """详情窗也上原生深色标题栏。"""
        super().showEvent(ev)
        if self.isWindow() and not getattr(self, "_native_styled", False):
            self._native_styled = True
            style_window_hwnd(int(self.winId()), _is_dark(self.theme))


# --------------------------------------------------------------------------- #
# 联网搜索（Modrinth + CurseForge）
# --------------------------------------------------------------------------- #
def guess_query(it: Entry) -> str:
    """给一条清单条目猜联网搜索词：优先模组自己的名字 / Mod ID，其次文件名去掉版本号。"""
    for cand in (getattr(it, "disp", ""), getattr(it, "modid", "")):
        cand = mod_identify.meta_text(cand)
        if cand:
            return cand
    return mod_identify.filename_query(it.name)


class _IconSignals(QtCore.QObject):
    done = QtCore.Signal(int, int, str)            # 批次号, 行号, 本地图标路径（失败是空串）


class _IconTask(QtCore.QRunnable):
    """后台把一条搜索结果的图标抓回来（下载+磁盘缓存都在 core.mod_search.fetch_icon）。

    图标是"锦上添花"：失败、超时、没图标地址都只是不画，界面照旧用字母兜底，
    所以这里不抛错、不上报，只把结果发回主线程。
    """

    def __init__(self, row: int, url: str, signals: "_IconSignals", gen: int = 0):
        super().__init__()
        self.row, self.url, self.signals = row, url, signals
        self.gen = gen
        self.setAutoDelete(True)

    def run(self):
        try:
            路径 = fetch_icon(self.url)
        except Exception:
            路径 = ""
        try:
            self.signals.done.emit(self.gen, self.row, 路径)
        except Exception:
            pass


class _SearchSignals(QtCore.QObject):
    results = QtCore.Signal(object, str, str, object)  # 结果列表、本地 ID、名称、部分来源的错误
    error = QtCore.Signal(str)
    progress = QtCore.Signal(str)
    version = QtCore.Signal(int, int, str, str, str, str)  # 批次, 行号, 最新版本, 下载链接, 状态, 失败原因


class _SearchTask(QtCore.QRunnable):
    def __init__(self, query, limit, signals, modid="", mc_version="", loader="", jar_path=""):
        super().__init__()
        self.query, self.limit, self.signals = query, limit, signals
        self.modid, self.jar_path = modid, jar_path
        self.mc_version, self.loader = mc_version, loader

    def run(self):
        try:
            rows, errors = mod_identify.search_projects(
                self.query, jar_path=self.jar_path, limit=self.limit,
                mc_version=self.mc_version, loader=self.loader, progress=self.signals.progress.emit)
        except Exception as exc:
            self.signals.error.emit(str(exc))
            return
        self.signals.results.emit(rows, self.modid, self.query, errors)


class _VersionTask(QtCore.QRunnable):
    def __init__(self, row: int, project_id: str, signals: _SearchSignals,
                 mc_version="", loader="", source=None, slug="", website="", generation=0):
        super().__init__()
        self.generation = generation
        self.row, self.pid, self.signals = row, project_id, signals
        self.mc_version, self.loader = mc_version, loader
        self.source, self.slug, self.website = source, slug, website
        self.setAutoDelete(True)

    def run(self):
        # **按来源分发**：CurseForge 的 project_id 只能用它自己的 /mods/{id}/files 取，
        # 拿 Modrinth 接口去查必然失败 —— 表现就是"CurseForge 的版本全部获取失败"。
        try:
            if getattr(self, "source", None) == "curseforge":
                d = fetch_project_latest_curseforge(
                    self.pid, mc_version=self.mc_version, loader=self.loader,
                    slug=getattr(self, "slug", ""),
                    website=getattr(self, "website", ""))
            else:
                d = fetch_project_latest(self.pid, mc_version=self.mc_version,
                                         loader=self.loader)
        except Exception:
            d = {"latest_version": "", "download_url": "", "status": "error"}
        try:
            self.signals.version.emit(self.generation, self.row, d.get("latest_version", ""),
                                      d.get("download_url", ""),
                                      d.get("status", "ok"), d.get("error", ""))
        except RuntimeError:
            pass


class SearchModel(QtCore.QAbstractTableModel):
    """搜索结果与版本状态。优先显示已核对的项目，用户自行选择。"""
    COLS = (("name", "📄 名称", 225), ("source", "🏷️ 来源", 100),
            ("author", "👤 作者", 105),
            ("downloads", "⬇️ 下载量", 90), ("version", "🔖 最新版本", 215),
            ("slug", "🆔 项目ID", 115))

    def __init__(self, theme: dict, local_version: str = "", parent=None):
        super().__init__(parent)
        self.theme = theme
        self.local_version = local_version
        self.rows = []          # dict：原始结果 + score/is_match/updatable/latest_version
        self.hover_row = -1     # 鼠标划过的那一行（由视图那边驱动，和放大查看同一套）
        self.filters = ("", "")  # 本次搜索用的 (MC 版本, 加载器)，只用于文案

    def set_results(self, results, modid: str, name: str):
        self.beginResetModel()
        self.hover_row = -1          # 上一次搜的悬停行号对新结果没意义，留着可能越界
        self.rows = (list(results) if all("match_kind" in r for r in results) else
                     mod_identify.rank_results(results, modid, name, limit=None))
        self.endResetModel()

    def apply_version(self, row: int, vnum: str, url: str, status: str = "ok", error: str = ""):
        if not (0 <= row < len(self.rows)):
            return
        r = self.rows[row]
        r["latest_version"], r["download_url"] = vnum, url
        r["ver_status"] = status
        r["ver_error"] = error if status == "error" else ""
        r["updatable"] = status == "ok" and mod_identify.has_update(r, vnum, self.local_version)
        idx = self.index(row, 0)
        self.dataChanged.emit(idx, self.index(row, self.columnCount() - 1))

    def filter_text(self) -> str:
        """当前过滤条件的人类可读写法（"1.20.1 · Fabric"），没过滤返回空串。"""
        mc, loader = self.filters
        return " · ".join(x for x in (str(mc or ""), _loader_label(loader)) if x)

    def rowCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.COLS)

    def headerData(self, section, orientation, role=QtCore.Qt.DisplayRole):
        if orientation == QtCore.Qt.Horizontal and role == QtCore.Qt.DisplayRole:
            return tr(self.COLS[section][1])
        return None

    def item(self, row: int) -> dict:
        return self.rows[row] if 0 <= row < len(self.rows) else {}

    def data(self, index, role=QtCore.Qt.DisplayRole):
        if not index.isValid():
            return None
        r = self.rows[index.row()]
        key = self.COLS[index.column()][0]
        if role == QtCore.Qt.DisplayRole:
            if key == "name":
                return "  ".join(filter(None, (tr(mod_identify.match_label(r)), r.get("title"))))
            if key == "author":
                return r.get("author", "")
            if key == "source":
                # 品牌名不翻译。Qt 这边能**给单格真上色**，所以直接做成实心色块（更明显）
                return "CurseForge" if r.get("source") == "curseforge" else "Modrinth"
            if key == "downloads":
                return format_downloads(r.get("downloads", 0))
            if key == "version":
                st = r.get("ver_status")
                if st == "no_match":
                    过滤 = self.filter_text()
                    return (tr("无 %s 的版本") % 过滤) if 过滤 else tr("没有可用版本")
                if st == "error":
                    return tr("获取失败")
                v = r.get("latest_version", "")
                return (v + tr(" ⬆ 可更新")) if r.get("updatable") else (v or tr("获取中…"))
            return r.get("slug", "")
        if role == QtCore.Qt.ToolTipRole:
            行 = [r.get("title", ""), r.get("description", "")]
            st = r.get("ver_status")
            if st == "no_match":
                过滤 = self.filter_text()
                行.append(tr("这个项目没有「%s」的构建") % 过滤 if 过滤
                          else tr("这个项目没有可用的版本文件"))
            elif st == "error":
                行.append(r.get("ver_error") or tr("版本信息没取到（网络或接口失败），可在外面手动打开项目页看"))
            行.append(r.get("project_url", ""))
            return "\n".join(x for x in 行 if x)
        if role == QtCore.Qt.BackgroundRole:
            th = self.theme
            row = index.row()
            # 来源列：给**这一格**上品牌色实心底（CurseForge 橙 / Modrinth 绿），
            # 比一行灰字明显得多。悬停/最相似/可更新那些整行底色都不覆盖它 ——
            # "这条来自哪个平台"是恒定信息，不该被状态色盖住。
            if key == "source" and r.get("source") in ("curseforge", "modrinth"):
                return QtGui.QColor("#F16436" if r.get("source") == "curseforge"
                                    else "#12A854")
            if row == self.hover_row:
                return QtGui.QColor(th.get("hover_bg", "#eef3f8"))
            if r.get("is_match"):
                # 「最相似」只给一层很淡的品牌色带：选中那行是实心品牌蓝 + 白字，
                # 必须一眼分得出「我点的是这行」。原来两者都用主题里的 muted 色
                # （highlight_bg / card_sel_bg 一个钢蓝一个近灰），实拍长得几乎一样，
                # 等于没有「选中」这个反馈。
                # "最相似"用**实心品牌蓝**（和选中那行同一个颜色）：两条 ★ 一定
                # 长得一模一样，不会出现"同是 ★ 却深浅不同"的怪现象。
                return QtGui.QColor(th.get("card_sel_bar", "#2f7fd1"))
            # 「可更新」不再整行铺底色（那块琥珀底比选中蓝还抢眼，浅色主题下
            # #ffeaa7 甚至更亮）：改成只在版本列显示「⬆ 可更新」并用橙色字。
            return None
        if role == QtCore.Qt.ForegroundRole:
            th = self.theme
            # 来源列那格是品牌色实心底，必须用白字（否则深色主题下糊成一片）
            if key == "source" and r.get("source") in ("curseforge", "modrinth"):
                return QtGui.QColor("#ffffff")
            if r.get("is_match"):
                # 整行是实心品牌蓝（见上面 BackgroundRole），字必须白
                return QtGui.QColor("#ffffff")
            # 文字色得跟着底走：悬停底是深灰（深色主题）时，蓝/黄行原来的那支字色会糊掉
            row = index.row()
            if row == self.hover_row:
                return QtGui.QColor(th.get("hover_fg") or th.get("fg", "#000000"))
            if key == "version":
                if not _has_value(r.get("latest_version")) and r.get("ver_status") not in ("error", "no_match"):
                    return None
                return QtGui.QColor(ink(th, _version_kind(r)))
            if key in ("downloads", "slug", "author", "name"):
                return QtGui.QColor(ink(th, "number" if key == "downloads" else
                                       "path" if key == "name" else "id"))
        return None


class SearchCardItem:
    """把一行搜索结果包装成 CardDelegate 认得的形状（委托读的是属性，不是字典）。

    卡片委托要的字段：title / subtitle / name / version / desc / tags / status /
    icon_path / checked / failed / sel_t / pop_t。搜索结果没有本地图标，
    icon_path 留空，图标到达前使用首字母方块。
    """

    def __init__(self, r: dict, theme: dict):
        self.sel_t = 0.0            # 选中进度（卡片委托用它画选中底色和勾标）
        self.pop_t = 1.0            # 进场动画进度；搜索结果不需要，直接到位
        self.checked = False        # 搜索列表没有勾选语义
        self.failed = False
        self.icon_path = None
        self.sync(r, theme)

    def sync(self, r: dict, theme: dict):
        self._r = r
        self.title = str(r.get("title") or "")
        self.name = str(r.get("slug") or "")
        self.desc = str(r.get("description") or "")
        release = r.get("matched_version")
        self.subtitle = "  ·  ".join(filter(None, (
            trp("发布版本 {0}", release) if release else "", r.get("author"),
            "⬇" + format_downloads(r.get("downloads") or 0))))
        self.version = normalize_online_version(r.get("latest_version")) or ""
        if r.get("ver_status") == "no_match":
            self.version = tr("没有可用版本")
        elif r.get("ver_status") == "error":
            self.version = tr("获取失败")
        self.status = tr(mod_identify.match_label(r)) or (tr("可更新") if r.get("updatable") else "")
        # Modrinth 的 categories 里混着加载器和分类：加载器单独拿出来（Fabric/NeoForge…），
        # 其余走中文分类映射。卡片上"这个项目支持哪些加载器"是最该一眼看到的信息。
        slugs = list(r.get("categories") or [])
        # 平台来源排第一：卡片上原本只有加载器/分类 chip，看不出这条是
        # Modrinth 还是 CurseForge（表格有「来源」列，卡片没有）
        源 = "CurseForge" if str(r.get("source") or "").lower() == "curseforge" else "Modrinth"
        标签 = [源]
        标签 += ([self.status] if self.status else [])
        # 精确命中展示该文件的加载器。项目分类可能同时包含其他构建的加载器。
        loaders = slugs
        if r.get("matched_file_id"):
            loaders = r.get("matched_loaders") or r.get("matched_games")
        标签 += [_loader_label(s) for s in (loaders or []) if str(s).lower() in _LOADER_LABELS]
        标签 += categories_cn(slugs)
        self.tags = list(dict.fromkeys(t for t in 标签 if t))[:6]
        self.theme = theme
        return self

    def version_text(self):
        if self._r.get("ver_status") in ("error", "no_match"):
            return self.version
        return trp("最新 {0}", self.version) + (" ↑" if self._r.get("updatable") else "")

    def match_tip(self):
        r = self._r
        parts = [self.title]
        if r.get("declared_versions"):
            declarations = " · ".join(f"{loader} {version}" for loader, version in r["declared_versions"])
            parts.append(trp("包内声明  {0}", declarations))
        if r.get("matched_file_id"):
            parts.extend([trp("本地文件对应的发布版本 {0}", r.get("matched_version") or "—"),
                          r.get("matched_filename"), trp("文件或版本 ID  {0}", r["matched_file_id"]),
                          " · ".join(r.get("matched_loaders", [])),
                          ", ".join(r.get("matched_games", []))])
        elif r.get("is_match"):
            parts.append(tr("仅按模组信息或名称匹配，请核对项目。"))
        parts.append(self.desc)
        return "<p>" + "<br>".join(escape(str(s)) for s in parts if s) + "</p>"

    def dot_color(self, theme: dict) -> str:
        if self._r.get("match_kind") == "exact":
            return theme.get("ok_fg", "#2e7d32")
        if self._r.get("is_match"):
            return theme.get("card_sel_bar", "#2f7fd1")
        if self.status == tr("可更新"):
            return theme.get("warn_fg", "#e65100")
        return theme.get("muted_fg", "#999999")

    def status_color(self, item=None):
        return self.dot_color(self.theme)


class SearchCardStore(QtCore.QObject):
    """把搜索结果喂给 CardModel / CardDelegate。

    和差异窗口的 `DiffStore` 一样，只实现那两个控件用到的那点接口
    （order / at / is_mod / reset / row_data）。数据源仍然是 `SearchModel.rows`，
    所以表格和卡片永远是同一批数据、不会各存一份。
    """

    reset = QtCore.Signal()
    row_data = QtCore.Signal(int)
    card_actions = ()          # 搜索结果没有"打开所在位置/移出清单"这类动作
    is_mod = True

    def __init__(self, theme: dict, model, parent=None):
        super().__init__(parent)
        self.theme = dict(theme or {})
        self.model = model
        self.items = []
        self.order = []

    def rebuild(self):
        """搜索结果换了一批：整份重建。"""
        self.items = [SearchCardItem(r, self.theme) for r in self.model.rows]
        self.order = list(range(len(self.items)))
        self.reset.emit()

    def at(self, row):
        if 0 <= row < len(self.order):
            return self.items[self.order[row]]
        return None

    def status_color(self, item):
        """已核对文件用绿色，仅匹配信息的候选用蓝色。"""
        return item.dot_color(self.theme)

    def touch(self, row):
        """某一行的数据变了（版本回来了）：同步内容并只重画那一张卡。"""
        if 0 <= row < len(self.items):
            self.items[row].sync(self.model.rows[row], self.theme)
            self.row_data.emit(row)


def _verified_project(hit):
    """只有文件级匹配可以绕过结果选择。疑似匹配和同名项目绝不自动打开。"""
    file_id = hit.get("matched_file_id")
    if hit.get("match_kind") != "exact" or not file_id:
        return False
    pid = hit.get("project_id")
    if hit.get("source") == "curseforge":
        return type(pid) is int and pid > 0 and type(file_id) is int and file_id > 0
    data = hit.get("project_data")
    return (hit.get("source", "modrinth") == "modrinth" and isinstance(pid, str)
            and isinstance(file_id, str) and bool(re.fullmatch(r"[A-Za-z0-9_-]+", file_id))
            and bool(re.fullmatch(r"[A-Za-z0-9_-]+", pid))
            and (data is None or (isinstance(data, dict) and data.get("id") == pid)))


class OnlineSearchDialog(QtWidgets.QDialog):
    """展示各平台候选。精确匹配只做标记和排序，不改变用户的选择或导航。"""

    projectChanged = QtCore.Signal()

    def __init__(self, title: str, query: str, local_version: str, modid: str,
                 theme: dict, parent=None, env=None, *, host=None, jar_path=""):
        super().__init__(parent)
        self.theme = dict(theme)
        self.entrance = host.entrance if host is not None else PageEntrance(self)
        self._navigation = host.tabs if host is not None else None
        self.modid = modid
        self._jar_path = jar_path
        self._initial_query = query.strip()
        # env = {"mc": "1.20.1", "loader": "fabric", "src": "…"}，来自实例环境探测；
        # 没有就不过滤（认不出来宁可不猜，猜错会把本该搜到的模组挡掉）
        self.env = dict(env or {})
        if host is not None:
            # 先确定嵌入方式，避免建好全部控件后再改窗口属性和重排样式。
            self.setWindowFlags(QtCore.Qt.Widget)
        else:
            self.setWindowTitle(tr("联网搜索 - %s") % title)
            _set_window_icon(self)
            self.resize(880, 520)
            self.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
        self._signals = _SearchSignals()
        self._signals.results.connect(self._on_results)
        self._signals.error.connect(self._on_error)
        self._search_gen = 0
        self._searching = False
        self._filter_pending = False
        self._signals.version.connect(self._on_version)
        # 图标任务是"每条结果各抓一次"，用单独的信号对象，别和搜索/版本混在一起
        self._icon_signals = _IconSignals(self)
        self._icon_signals.done.connect(self._on_icon)
        self._build(title, query, local_version)
        self.cards.verticalScrollBar().valueChanged.connect(self._scroll_started)
        self._signals.progress.connect(self.placeholder.message.setText)
        self._source_warning = ""
        self.set_theme(self.theme)
        from ui.qt_main.popup_backdrop import attach
        attach(self, manual=host is not None)

    def _popup_background_changed(self):
        _sync_card_wallpaper(self)

    # ---------------- UI ----------------
    def _build(self, title, query, local_version):
        th = self.theme
        self.pages = QtWidgets.QStackedLayout(self)
        self.results_page = QtWidgets.QWidget()
        self.pages.addWidget(self.results_page)
        lay = QtWidgets.QVBoxLayout(self.results_page)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)

        # 搜索页的来源标记随结果更新；标题由窗口或标签页提供。
        self.sources = {}
        self._project = None
        self._result_filters = ("", "")
        sources = QtWidgets.QHBoxLayout()
        context = title
        if mod_identify.meta_text(local_version):
            context += "   ·   " + trp("包内版本 {0}", local_version)
        self.context_label = mod_style.SingleLineLabel(context)
        sources.addWidget(self.context_label, 1)
        self.btn_detail = AnimButton.secondary(tr("项目详情"), th)
        self.btn_detail.setFixedHeight(32)
        self.btn_detail.setMinimumWidth(self.btn_detail.sizeHint().width() + 20)
        self.btn_detail.clicked.connect(lambda: self._open_detail())
        sources.addWidget(self.btn_detail)
        for source in ("Modrinth", "CurseForge"):
            label = DataLabel(source, theme=th, only=("number",))
            self.sources[source] = label
            sources.addWidget(label)
        lay.addLayout(sources)

        row = QtWidgets.QHBoxLayout()
        row.setSpacing(8)
        self.entry = QtWidgets.QLineEdit(query)
        self.entry.textChanged.connect(self._query_changed)
        if self._jar_path:
            self.entry.setToolTip(tr("核对 JAR 并标出精确匹配，由你选择平台。修改搜索词后只按关键词搜索。"))
        # 占位文字直接顶替原来那个"搜索词:"标签 —— 少一个控件，输入框还能宽 60 像素
        self.entry.setPlaceholderText(tr("搜模组名、Mod ID，或者 jar 文件名"))
        self.entry.setFixedHeight(38)
        self.entry.setClearButtonEnabled(True)
        self.entry.setMinimumWidth(320)
        self.btn = AnimButton(tr("🔍 联网搜索"), "#138886", "#106f86", th)
        self.btn.setFixedWidth(max(132, self.btn.sizeHint().width() + 16))
        self.btn.setFixedHeight(42)
        row.addWidget(self.entry, 1)
        row.addWidget(self.btn)
        lay.addLayout(row)

        self._build_filter_row(lay, th)

        self.status = mod_style.SingleLineLabel()
        self.status.setFixedHeight(self.status.fontMetrics().height() + 4)
        lay.addWidget(self.status)
        self.search_bar = BusyBar(th["card_sel_bar"], 3)
        policy = self.search_bar.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.search_bar.setSizePolicy(policy)
        self.search_bar.hide()
        lay.addWidget(self.search_bar)

        # 排序、版本和下载状态仍由 SearchModel 管理。无需在首开时构造隐藏表格。
        self.model = SearchModel(th, local_version, self)
        self.card_store = SearchCardStore(th, self.model, self)
        self.card_model = CardModel(self.card_store, self)
        self.cards = SmoothCards()
        self.cards.setModel(self.card_model)
        self.cards.setUniformItemSizes(True)
        self.cards.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.cards.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.cards.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.cards.setMouseTracking(True)
        self.card_delegate = CardDelegate(self.card_store, th, self.cards)
        self.cards.setItemDelegate(self.card_delegate)
        self._card_clicks = _CardClicks(self.cards)
        self.cards.clicked.connect(self._on_card_click)
        self.cards.doubleClicked.connect(self._open_detail)
        self.cards.viewport().setMouseTracking(True)
        self.cards.viewport().installEventFilter(self)
        self._sel_row = -1

        self.stack = QtWidgets.QStackedWidget()
        self.stack.addWidget(self.cards)
        self.cards.enable_card_surface()
        lay.addWidget(self.stack, 1)

        self.placeholder = mod_style.SearchPlaceholder(th)
        self.placeholder.message.setText(
            tr("选择平台和项目，双击卡片查看详情。"))
        self.stack.addWidget(self.placeholder)
        self.stack.setCurrentWidget(self.placeholder)

        act = QtWidgets.QHBoxLayout()
        act.setSpacing(6)
        self.btn_page = AnimButton.secondary(tr("🌍 打开项目页"), th)
        self.btn_dl = AnimButton(tr("⬇️ 打开下载页"), "#3f8ae0", "#2f6fd0", th)
        self.btn_copy = AnimButton.secondary(tr("📋 复制下载链接"), th)
        self.btn_close = AnimButton.secondary(tr("关闭"), th)
        for b in (self.btn_page, self.btn_dl, self.btn_copy):
            b.setFixedHeight(36)
            b.setMinimumWidth(b.sizeHint().width() + 16)
            act.addWidget(b)
        act.addStretch(1)
        self.btn_close.setFixedHeight(36)
        act.addWidget(self.btn_close)
        lay.addLayout(act)

        self.btn.clicked.connect(self.search)
        self.entry.returnPressed.connect(self.search)
        self.btn_page.clicked.connect(self._open_project_page)
        self.btn_dl.clicked.connect(self._open_download_page)
        self.btn_copy.clicked.connect(self._copy_download)
        self.btn_close.clicked.connect(self.close)
        self._update_row_buttons()

    # ---------------- 版本 / 加载器过滤 ----------------
    def _build_filter_row(self, lay, th):
        """一行「只看：版本 ▾ 加载器 ▾」。

        默认填的是从实例里探测到的值（见 core.scanner.detect_instance_env），
        探测不准时可以自己敲/清空。过滤是**服务端**做的（Modrinth facets），
        所以候选池本身就不含不兼容的项目，而不是搜完再筛。
        """
        行 = QtWidgets.QHBoxLayout()
        行.setSpacing(6)
        提示 = QtWidgets.QLabel(tr("只看："))
        提示.setStyleSheet("color:%s;" % th.get("muted_fg"))
        self.lbl_prefix = 提示
        行.addWidget(提示)

        self.cb_mc = mod_style.FilterCombo()
        self.cb_mc.setView(FilterList())
        self.cb_mc.setEditable(True)            # 探测不到 / 探测错了，自己敲一个
        self.cb_mc.setFixedHeight(26)
        self.cb_mc.setMinimumWidth(120)
        self.cb_mc.setToolTip(tr("筛选可用版本和候选项目，不影响本地 JAR 的精确识别。") if self._jar_path
                              else tr("只搜支持这个 MC 版本的项目；清空或选「不限版本」就是不过滤"))
        self.cb_mc.addItem(tr("不限版本"), "")
        for v in ("1.21.4", "1.21.1", "1.20.6", "1.20.1", "1.19.2", "1.18.2", "1.16.5"):
            self.cb_mc.addItem(v, v)
        探测_mc = str(self.env.get("mc") or "").strip()
        if 探测_mc:
            if self.cb_mc.findData(探测_mc) < 0:
                self.cb_mc.insertItem(1, 探测_mc, 探测_mc)
            self.cb_mc.setCurrentIndex(self.cb_mc.findData(探测_mc))
        else:
            self.cb_mc.setCurrentIndex(0)
        行.addWidget(self.cb_mc)

        self.cb_loader = mod_style.FilterCombo()
        self.cb_loader.setView(FilterList())
        self.cb_loader.setFixedHeight(26)
        self.cb_loader.setToolTip(self.cb_mc.toolTip() if self._jar_path else tr("只搜这个加载器的项目"))
        for 显示, 值 in ((tr("不限加载器"), ""), ("Fabric", "fabric"), ("Forge", "forge"),
                        ("NeoForge", "neoforge"), ("Quilt", "quilt")):
            self.cb_loader.addItem(显示, 值)
        探测_loader = str(self.env.get("loader") or "").strip()
        self.cb_loader.setCurrentIndex(max(0, self.cb_loader.findData(探测_loader)))
        for _cb in (self.cb_mc, self.cb_loader):
            _cb.setFixedHeight(30)
            _cb.setStyleSheet(_combo_qss(th))
        行.addWidget(self.cb_loader)
        self.lbl_filter = mod_style.SingleLineLabel()
        self.lbl_filter.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        self.lbl_filter.setStyleSheet("color:%s;" % th.get("muted_fg"))
        if 探测_mc or 探测_loader:
            self.lbl_filter.setText(tr("自动识别自 %s") % (self.env.get("src") or tr("实例")))
        else:
            self.lbl_filter.setText(tr("没认出你的实例版本，可手动选"))
        行.addWidget(self.lbl_filter, 1)
        # 表格 / 卡片改成页签（放在结果区正上方，和设置窗口同一套药丸），
        # 这一行只留过滤条件和用量图。
        # 本工具的网络用量折线图（只统计我们自己的请求，数据在 utils/netmeter 里）
        self.btn_net = AnimButton.secondary(tr("📈 用量"), th)
        self.btn_net.setFixedWidth(84)
        self.btn_net.setToolTip(tr("本工具的网络用量（最近 60 秒折线图）"))
        self.btn_net.clicked.connect(self._show_net_usage)
        行.addWidget(self.btn_net)

        lay.addLayout(行)

        # 连接放在最后：上面 setCurrentIndex 会触发 currentIndexChanged，
        # 那时表格和按钮还没建好
        self.cb_mc.currentIndexChanged.connect(self._on_filter_changed)
        self.cb_loader.currentIndexChanged.connect(self._on_filter_changed)
        try:
            self.cb_mc.lineEdit().editingFinished.connect(self._on_filter_changed)
        except Exception:
            pass

    def set_theme(self, theme: dict):
        self.entrance.finish()
        th = self.theme = dict(theme)
        bg = "transparent" if self._navigation is not None else th["bg"]
        self.setStyleSheet("QDialog{background:%s;}" % bg)
        self.context_label.setStyleSheet("color:%s;font-size:13pt;font-weight:bold;" % th["fg"])
        for label in (self.context_label, self.status, self.lbl_filter):
            label.set_theme(th)
        for source, label in self.sources.items():
            label.set_theme(th)
            color = _tag_color(source)[0]
            label.setStyleSheet("background:%s;color:%s;border-radius:7px;"
                                "padding:4px 10px;font-weight:bold;"
                                % (_mix(th["bg"], color, .16), _mix(color, th["fg"], .57)))
        self._style_search_status()
        for w in (self.lbl_prefix, self.lbl_filter):
            w.setStyleSheet("color:%s;" % th["muted_fg"])
        self.entry.setStyleSheet(_entry_qss(th) + "QLineEdit { font-size:11pt; }")
        for cb in (self.cb_mc, self.cb_loader):
            cb.setStyleSheet(_combo_qss(th))
        self.search_bar._color = QtGui.QColor(th["card_sel_bar"])
        self.placeholder.set_theme(th)
        self.model.theme = th
        self.model.layoutChanged.emit()
        self.card_store.theme = self.card_delegate.theme = th
        self.card_delegate._pix.clear()
        _style_card_surface(self)
        self.cards.viewport().update()
        if self._project is not None:
            self._project.set_theme(th)
        for button in (self.btn, self.btn_detail, self.btn_page, self.btn_dl, self.btn_copy,
                       self.btn_close, self.btn_net):
            button.theme = th
            button.update()
        if self.isWindow() and getattr(self, "_native_styled", False):
            style_window_hwnd(int(self.winId()), _is_dark(th))
        self.update()

    def _filters(self):
        """当前过滤条件 (MC 版本, 加载器)；空串表示不过滤。"""
        mc = ""
        try:
            t = self.cb_mc.currentText().strip()
            mc = "" if t in ("", tr("不限"), tr("不限版本")) else t
        except Exception:
            pass
        loader = ""
        try:
            loader = str(self.cb_loader.currentData() or "")
        except Exception:
            pass
        return mc, loader

    def _on_filter_changed(self, *_a):
        """改了过滤条件就重搜 —— 候选池都不一样了，留着旧结果会误导。"""
        if not getattr(self, "model", None) or not getattr(self, "btn", None):
            return                          # 还在建窗口
        if self._searching:
            # 不能把正在查询的旧结果标成新版本。连续修改只补搜最后一组。
            self._filter_pending = self._filters() != self.model.filters
            return
        self.search()

    def eventFilter(self, obj, ev):
        if obj is self.cards.viewport():
            if ev.type() == QtCore.QEvent.MouseMove and not self.cards._sw_busy():
                self._card_hover(self.cards.indexAt(ev.position().toPoint()).row())
            elif ev.type() == QtCore.QEvent.Leave:
                self._card_hover(-1)
        return super().eventFilter(obj, ev)

    def _card_hover(self, row):
        if row == self.card_delegate.hover_row:
            return
        self.card_delegate.hover_row = row

    def _show_net_usage(self):
        """弹一个「网络用量」窗口：最近 60 秒的上下行折线图。"""
        try:
            from utils import netmeter
        except Exception:
            return
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(tr("📈 网络用量（本工具）"))
        _set_window_icon(dlg)
        dlg.resize(620, 300)
        布局 = QtWidgets.QVBoxLayout(dlg)
        图 = NetUsageChart(self.theme, dlg)
        布局.addWidget(图, 1)
        说明 = QtWidgets.QLabel(
            tr("只统计本工具自己的请求（搜索 / 取版本），不含系统其他程序。")
            + "  " + tr("当前累计：")
            + netmeter.format_bytes(sum(netmeter.own_snapshot())), dlg)
        说明.setStyleSheet("color:#9a9a9a; font-size:12px;")
        布局.addWidget(说明)
        关 = AnimButton(tr("关闭"), "#607d8b", "#4b5563", self.theme, parent=dlg)
        关.setFixedWidth(96)
        关.clicked.connect(dlg.accept)
        底 = QtWidgets.QHBoxLayout()
        底.addWidget(Scenery("lighthouse", self.theme, 40), 1)
        底.addWidget(关)
        布局.addLayout(底)
        dlg.exec()

    def _select_card(self, row, animate=False):
        """卡片视图里"选中哪一行" —— 底部那几个按钮作用在它上面。

        `animate`：点卡片时用 160ms 缓动把 sel_t 推过去（选中底色、描边和勾标），
        不像以前那样瞬间跳变；切页签/程序里换行时直接到位，免得一开页就看见动画。
        """
        if not animate or not fx.anim_scale():
            self._settle_selection()
            if row == self._sel_row:
                return
        old, self._sel_row = self._sel_row, row
        for r in (old, row):
            if 0 <= r < len(self.card_store.items):
                it = self.card_store.items[r]
                target = 1.0 if r == row else 0.0
                if animate and fx.anim_scale():
                    self._animate_card_sel(it, target)
                else:
                    it.sel_t = target
        if hasattr(self, "cards"):
            self.cards.viewport().update()

    def _settle_selection(self):
        animations = getattr(self, "_card_sel_anims", {})
        if animations:
            for motion in animations.values():
                motion.stop()
                motion.deleteLater()
            animations.clear()
            for row, item in enumerate(self.card_store.items):
                item.sel_t = float(row == self._sel_row)
            self.cards.viewport().update()

    def _animate_card_sel(self, it, target):
        """单张卡片的选中进度动画（FrameAnim，只重画这一张）。"""
        anims = self.__dict__.setdefault("_card_sel_anims", {})
        key = id(it)
        old = anims.pop(key, None)
        if old is not None:
            old.stop()
            old.deleteLater()
        a = FrameAnim(self)
        a.setDuration(fx.ms(160))
        a.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        a.setStartValue(float(it.sel_t or 0.0))
        a.setEndValue(float(target))

        def _frame(v, item=it):
            item.sel_t = float(v)
            try:
                row = self.card_store.items.index(item)
                idx = self.card_model.index(row, 0)
                self.card_model.dataChanged.emit(idx, idx)
            except Exception:
                pass

        a.valueChanged.connect(_frame)
        a.finished.connect(lambda k=key: anims.pop(k, None))
        a.finished.connect(a.deleteLater)
        anims[key] = a
        a.start()

    def _on_card_click(self, index):
        if not index.isValid():
            return
        # 再点一次选中的卡片取消选中。
        row = index.row()
        self._select_card(-1 if row == self._sel_row else row, animate=True)
        self._update_row_buttons()

    def showEvent(self, ev):
        super().showEvent(ev)
        if self.isWindow() and not getattr(self, "_native_styled", False):
            self._native_styled = True
            style_window_hwnd(int(self.winId()), _is_dark(self.theme))
        if not getattr(self, "_auto_searched", False):
            QtCore.QTimer.singleShot(0, self, self._initial_lookup)

    def _query_changed(self):
        # 用户先于首帧计时器输入时，等显式搜索，不能把尚未提交的词发出去。
        self._auto_searched = True
        self._filter_pending = False

    def _initial_lookup(self):
        if self.isVisible() and not getattr(self, "_auto_searched", False):
            self.search(initial=True)

    # ---------------- 搜索 ----------------
    def _style_search_status(self):
        if self._searching:
            self.status.setStyleSheet("color:%s;font-weight:bold;" % self.theme["fg"])
        else:
            self.status.setStyleSheet("color:%s;" % self.theme["muted_fg"])

    def _开始搜索动画(self, initial):
        if not initial:
            self.entrance.finish()
        self._settle_selection()
        self._style_search_status()
        self.placeholder.message.setText(tr("正在搜索…"))
        self.stack.setCurrentWidget(self.placeholder)
        self.placeholder.icon.set_busy(True)
        self._update_row_buttons()
        self.btn._soft_disable = True
        self.btn.setText(tr("⟳ 搜索中…"))
        self.btn.setEnabled(False)
        if fx.anim_scale():
            self.search_bar.show()
            self.search_bar.start()
        if initial and not self._refresh_card_slide():
            self.entrance.refresh()

    def _停止搜索动画(self):
        self.placeholder.icon.set_busy(False)
        self._style_search_status()
        self.btn.setEnabled(True)
        self.btn._soft_disable = False
        self.btn.setText(tr("🔍 联网搜索"))
        self.search_bar.stop()
        self.search_bar.hide()

    def search(self, *, initial=False):
        self._auto_searched = True
        if getattr(self, "_searching", False):
            return
        q = self.entry.text().strip()
        if not q:
            self.status.setText(tr("请输入搜索词。"))
            return
        mc, loader = self._filters()
        self.model.filters = (mc, loader)
        过滤 = self.model.filter_text()
        jar_path = self._jar_path if q == self._initial_query else ""
        if jar_path:
            self.status.setText(tr("正在核对 JAR 文件指纹…"))
        else:
            self.status.setText(tr("🔍 正在搜索…（Modrinth + CurseForge%s）")
                                % (tr("，只看 %s") % 过滤 if 过滤 else ""))

        self._searching = True
        self._开始搜索动画(initial)
        if jar_path and self.model.rows:
            # 这次核对若遇到文件被替换或消失，不能重新展示上次的精确匹配。
            self._search_gen += 1
            self._sel_row = -1
            self.model.set_results([], "", "")
            self.card_store.rebuild()
            for source, label in self.sources.items():
                label.setText(source)
        # 记下这次搜索开始时的"本进程请求数 / 字节数"，结果出来时算差值显示
        try:
            from utils import netmeter
            self._net_base = netmeter.own_snapshot()
            self._net_req_base = netmeter.own_requests()
        except Exception:
            self._net_base = None
            self._net_req_base = 0

        # 不在构造/切页途中重入 processEvents；网络任务只通过信号回到界面线程。
        QtCore.QThreadPool.globalInstance().start(
            _SearchTask(q, 8, self._signals, self.modid if jar_path else "", mc, loader, jar_path))

    def _finish_search(self):
        self._searching = False
        self._停止搜索动画()
        if self._filter_pending:
            self._filter_pending = False
            if self.entry.text().strip():
                self.search()
                return True
        return False

    def _on_results(self, results, modid, name, errors=()):
        if self._finish_search():
            return
        self._source_warning = ("  ⚠ " + "；".join(errors)) if errors else ""
        if self.isVisible() and self._project is None:
            self.entrance.finish()
        self._settle_selection()
        mc, loader = self.model.filters
        self._search_gen += 1  # 图标、版本和下载链接都只更新同批结果
        self._result_filters = (mc, loader)
        self.model.set_results(results, modid, name)
        self._versions_done = 0
        self.card_delegate.settle()
        self.card_store.rebuild()          # 卡片视图看的是同一批 rows
        for source, label in self.sources.items():
            count = sum(str(r.get("source") or "modrinth").lower() == source.lower()
                        for r in self.model.rows)
            label.setText(f"{source}   {count}")
        self._sel_row = -1
        # 由用户选择要操作的项目，避免把相似度标记误当作选中状态。
        self._update_row_buttons()
        n = len(self.model.rows)
        if not n:
            过滤 = self.model.filter_text()
            self.status.setText(self._source_warning)
            self.placeholder.message.setText(
                tr("没有找到相关模组%s，换个关键词试试。")
                % (tr("（当前只看 %s）") % 过滤 if 过滤 else ""))
            self.stack.setCurrentWidget(self.placeholder)
            self._refresh_card_slide()
            return
        self.stack.setCurrentWidget(self.cards)
        self.cards.scrollToTop()
        extra = self._match_summary()
        过滤 = self.model.filter_text()
        前缀 = tr("（已按 %s 过滤）") % 过滤 if 过滤 else ""
        self.status.setText(tr("找到 %d 个结果。%s%s 版本/下载链接加载中…") % (n, extra, 前缀))
        # 外层正在淡入时直接截取完整结果，避免截到首屏行入场的透明起点。
        if not self._refresh_card_slide():
            self.card_delegate.reveal()
        pool = QtCore.QThreadPool.globalInstance()
        for i, r in enumerate(self.model.rows):
            if r.get("project_id"):
                pool.start(_VersionTask(i, r["project_id"], self._signals, mc, loader,
                                        r.get("source"), r.get("slug", ""),
                                        r.get("project_url", ""), self._search_gen))
            # 图标另开一路：搜索结果自带 icon_url，下回来就缓存在本地，第二次 0 请求
            if r.get("icon_url") and i < 24:      # 一屏最多 24 个，别把线程池占满
                pool.start(_IconTask(i, r["icon_url"], self._icon_signals, self._search_gen))

    def _on_icon(self, gen: int, row: int, path: str):
        """某条结果的图标到了：挂到卡片条目上，只重画那一张。

        带批次号：图标是慢网络，回来时用户可能已经换了关键词 —— 旧批次的图标
        绝不能贴到新结果上（行号会撞）。
        """
        if gen != getattr(self, "_search_gen", 0) or not path:
            return
        try:
            it = self.card_store.at(row)
        except Exception:
            it = None
        if it is None:
            return
        it.icon_path = path
        if (self._project is not None and it._r.get("source", "modrinth") == self._project.source
                and it._r.get("project_id") == self._project.pid):
            self._project.set_icon(path)
        try:
            idx = self.card_model.index(row, 0)
            self.card_model.dataChanged.emit(idx, idx)
        except Exception:
            pass

    def _on_error(self, msg):
        if self._finish_search():
            return
        if self.isVisible() and self._project is None:
            self.entrance.finish()
        if self.model.rows:
            self.model.filters = self._result_filters
            self.stack.setCurrentWidget(self.cards)
            self._update_row_buttons()
            self.status.setText("❌ %s" % msg)
        else:
            self.status.clear()
            self.placeholder.message.setText("❌ %s" % msg)
            self.stack.setCurrentWidget(self.placeholder)
        self._refresh_card_slide()

    def _match_summary(self):
        summary = mod_identify.match_summary(self.model.rows)
        if any(r.get("declared_versions") for r in self.model.rows):
            summary += "  " + tr("包内版本声明不同，悬停查看。")
        return summary + self._source_warning

    def _on_version(self, generation, row, vnum, url, status="ok", error=""):
        if generation != self._search_gen:
            return
        self.model.apply_version(row, vnum, url, status, error)
        if error and error not in self._source_warning:
            self._source_warning += "  ⚠ " + error
        self.card_store.touch(row)         # 卡片上的版本/标签跟着刷新
        self._versions_done += 1
        total = sum(1 for r in self.model.rows if r.get("project_id"))
        if total and self._versions_done >= total and not self._searching:
            summary = self._match_summary()
            if not all(r.get("match_kind") == "exact" for r in self.model.rows):
                summary += "  " + trp("共 {0} 个结果", len(self.model.rows))
            self.status.setText(summary + self._net_usage_text())

    def _net_usage_text(self):
        """本次查询用掉的请求数和流量（子进程自己算的，精确）。

        用户会关心"查一次花多少"——一次搜索大概 10 KB，一个整合包扫完几百 KB，
        比看"整机流量"有意义得多（整机那 10KB 根本看不出来）。
        """
        try:
            from utils import netmeter
            if self._net_base is None:
                return ""
            上, 下 = netmeter.own_snapshot()
            请求 = netmeter.own_requests() - self._net_req_base
            字节 = (上 + 下) - (self._net_base[0] + self._net_base[1])
            return " ｜ " + tr("%d 个请求 / %s") % (
                请求, netmeter.format_bytes(字节))
        except Exception:
            return ""

    # ---------------- 动作 ----------------
    def _current(self) -> dict:
        """底部操作只作用于选中的卡片。取消选择或结果已更新时返回空字典。"""
        return self.model.item(self._sel_row)

    def _update_row_buttons(self):
        """CurseForge 只有已核对的文件才有可内嵌展示的项目摘要。"""
        hit = self._current()
        有 = not getattr(self, "_searching", False) and bool(hit)
        self.btn_detail.setEnabled(bool(有 and hit.get("project_id")
                                       and (hit.get("source", "modrinth") == "modrinth" or _verified_project(hit))))
        for 名 in ("btn_page", "btn_dl", "btn_copy"):
            钮 = getattr(self, 名, None)
            if 钮 is None:
                continue
            try:
                钮.setEnabled(有)
            except Exception:
                pass

    def _open_detail(self, index=None):
        if self._searching:
            return
        self.entrance.finish()
        if index is not None and index.isValid():
            self._select_card(index.row())
            self._update_row_buttons()
        hit = self._current()
        if not hit.get("project_id") or (hit.get("source", "modrinth") != "modrinth" and not _verified_project(hit)):
            return self._open_project_page()
        from ui.qt_project import ProjectPage
        self._settle_selection()
        if self._project is not None:
            if self._project.pid == hit["project_id"] and self._project.filters == self._result_filters:
                return
            self._project.close()
        item = self.card_store.at(self._sel_row)
        self._result_position = self.cards.verticalScrollBar().value()
        self._project = ProjectPage(hit, self._result_filters, item.icon_path, self.theme, self)
        self._project.back.connect(self._project_closed)
        self._project.descriptionReady.connect(self.entrance.refresh)
        self._project.descriptionReady.connect(self._refresh_card_slide)
        self._project.tabs.currentChanged.connect(self.entrance.finish)
        self._project.body.verticalScrollBar().valueChanged.connect(self._scroll_started)
        self.pages.addWidget(self._project)
        self.pages.setCurrentWidget(self._project)
        self.projectChanged.emit()
        self._project.body.setFocus(QtCore.Qt.OtherFocusReason)
        self._navigate(1)

    def _scroll_started(self):
        if self.entrance.isVisible() and self.sender().isVisible():
            self.entrance.finish()

    def _refresh_card_slide(self):
        outer = self.entrance.parentWidget()
        if isinstance(outer, DetailStack) and outer.reveal.isVisible() and self.isVisible():
            outer.reveal.refresh_detail()
            return True
        return False

    def _navigate(self, direction):
        # 缓存命中可能早于外层侧滑完成，此时只替换前景，不叠加内层动画。
        if self._refresh_card_slide():
            return
        target = self._navigation or self.pages.currentWidget()
        self.entrance.play(target, direction, self.theme["bg"], surface=self.cards.surface)

    def _project_closed(self):
        self.entrance.finish()
        page = self._project
        self._project = None
        # 先恢复外层页签的布局。若先显示结果再挪动原生 Quick 子窗，
        # Windows 可能把子窗的透明区域合成为黑色，即使抓取的纹理仍然透明。
        self.projectChanged.emit()
        self.pages.setCurrentWidget(self.results_page)
        self.pages.removeWidget(page)
        page.deleteLater()
        self.cards.setFocus(QtCore.Qt.OtherFocusReason)
        self.cards.verticalScrollBar().setValue(self._result_position)
        self._navigate(-1)

    def resizeEvent(self, event):
        if self._navigation is None:
            self.entrance.finish()
        super().resizeEvent(event)

    def hideEvent(self, event):
        self._settle_selection()
        super().hideEvent(event)

    def _open_project_page(self, *_a):
        r = self._current()
        if r.get("project_url"):
            webbrowser.open(r["project_url"])
        else:
            self.status.setText(tr("先搜出结果、再点一行。"))

    def _open_download_page(self):
        r = self._current()
        url = r.get("download_url")
        if url:
            webbrowser.open(url)
        else:
            self.status.setText(tr("这一项还没拿到下载链接（或该项目没有可用文件）。"))

    def _copy_download(self):
        r = self._current()
        url = r.get("download_url")
        if url:
            QtWidgets.QApplication.clipboard().setText(url)
            self.status.setText(tr("已复制下载链接：%s") % url)
        else:
            self.status.setText(tr("这一项还没拿到下载链接。"))


# --------------------------------------------------------------------------- #
# 主窗口
# --------------------------------------------------------------------------- #
def _style_card_surface(owner):
    th, cards = owner.theme, owner.cards
    bg = "transparent" if cards.wallpaper else th["bg"]
    cards.setStyleSheet(mod_style.cards_qss(dict(th, bg=bg), _mix(th["bg"], th["fg"], .3)))
    cards.viewport().setAutoFillBackground(not cards.wallpaper)


def _sync_card_wallpaper(owner):
    """壁纸只影响卡片底板。取景或底图变化不清空缓存，也不打断滚动。"""
    cards = owner.cards
    active = owner._popup_bg.has_image()
    if cards.wallpaper == active:
        return
    cards._sw_cancel()
    cards.wallpaper = active
    owner.card_delegate._row_tiles.clear()
    _style_card_surface(owner)
    if cards.surface is not None:
        cards.surface.wallpaper_changed()
    cards.viewport().update()


class CardWindow(QtWidgets.QWidget):
    """放大查看和差异窗口都使用静态模糊壁纸，滚动和进度不再等待视频帧。"""

    _matches = None

    def showEvent(self, event):
        super().showEvent(event)
        if self.isWindow():
            style_window_hwnd(int(self.winId()), _is_dark(self.theme))
        self.set_card_matching(self._match_enabled)

    def set_card_matching(self, enabled):
        self._match_enabled = bool(enabled and self.store.is_mod)
        if not self._match_enabled:
            if self._matches is not None:
                self._matches.stop()
                self._matches = None
        elif self._matches is None and self._alive and self.isVisible():
            from core.card_match import CardMatches
            self._matches = CardMatches()
            self.destroyed.connect(self._matches.stop)
            self._queue_matches(self.store.jar_of(it) for it in self.store.items)

    def _queue_matches(self, paths):
        if self._matches is not None:
            self._matches.submit(paths)

    def _matched_project(self, row):
        if self._matches is not None and 0 <= row < len(self.store.order):
            path = self.store.jar_of(self.store.at(row))
            hit = self._matches.lookup(path) if path else None
            if hit and _verified_project(hit):
                return hit
        return None

    def set_card_background(self, path=None):
        from ui.qt_main.popup_backdrop import for_cards
        for_cards(self, path)

    def _popup_background_changed(self):
        _sync_card_wallpaper(self)
        self._style_card_frame()

    def _style_card_frame(self):
        bg = "transparent" if self.cards.wallpaper else self.theme["bg"]
        style = "#root{background:%s;}" % bg
        if self.frame.styleSheet() != style:
            self.frame.setStyleSheet(style)
            # 内嵌详情与搜索共用此底色。无壁纸时不依赖系统窗口调色板。
            palette = self.pages.palette()
            palette.setColor(QtGui.QPalette.Window, QtGui.QColor(self.theme["bg"]))
            self.pages.setPalette(palette)
            self.pages.setAutoFillBackground(not self.cards.wallpaper)


class QtBigView(CardWindow):
    """模组和配置清单的放大查看窗口。"""

    def __init__(self, entries, is_mod, source_path, title, theme, online_tags=True,
                 hooks=None, parent=None, cards=False, *, card_matching=True):
        super().__init__(parent)
        self.theme = dict(theme)
        self.hooks = {**timer_hooks(self), **(hooks or {})}
        self.title_text = title
        self._alive = True
        self.store = Store(entries, is_mod, source_path, online_tags, parent=self)
        self._match_enabled = card_matching
        self.store.jars_ready.connect(self._queue_matches)
        # 打开那一刻的清单快照：写回时拿它算"这边改了什么"（见 _write_back）
        self._snapshot = [str(x) for x in (entries or [])]
        # 实例探测可能要抽读多个 JAR，放到扫描线程，首帧无需等它。
        self.env = {"mc": "", "loader": "", "src": ""}
        self.store._signals.environment.connect(self._on_environment)
        self.setWindowTitle(tr("放大查看 - %s") % title)
        _set_window_icon(self)
        fit_window(self, 860, 540, 1000, 660)
        # 放大查看统一使用卡片视图。保留 cards 参数以兼容旧调用方，实际不再允许切回表格。
        self._start_cards = True
        # 原生窗口框（不是无边框 + 半透明）：
        # layered 窗口会被 DWM 跳过弹出/关闭/最小化动画，换成原生框后系统动画、原生
        # 阴影、四边拖拽缩放全都回来了；圆角和深色标题栏走 DWM 属性（见 showEvent）。
        self._build()

    # ---------------- UI ----------------
    def _build(self):
        th = self.theme
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)         # 原生窗口自带边框/阴影，不用留白
        frame = QtWidgets.QFrame()
        self.frame = frame
        frame.setObjectName("root")
        self.pages = DetailStack(self, frame)
        outer.addWidget(self.pages)
        lay = QtWidgets.QVBoxLayout(frame)
        lay.setContentsMargins(12, 8, 12, 10)
        lay.setSpacing(8)

        # ---- 标题栏 ----
        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(6)
        self.title_label = DataLabel(tr("🗂 放大查看 · %s") % self.title_text, theme=self.theme)
        f = self.title_label.font()
        f.setPointSize(13)
        f.setBold(True)
        self.title_label.setFont(f)
        bar.addWidget(self.title_label)
        self.scene = Scenery("harbour", th)
        bar.addWidget(self.scene, 1)
        lay.addLayout(bar)

        # ---- 工具条 ----
        tools = QtWidgets.QHBoxLayout()
        tools.setSpacing(6)
        is_mod = self.store.is_mod
        self.btn_detect = AnimButton(tr("🔍 检测存在性"), "#3f8ae0", "#2f6fd0", th)
        self.btn_del = AnimButton(tr("🗑 移出清单"), "#e0574f", "#c62828", th)
        self.btn_add = AnimButton(tr("➕ 添加模组"), "#3fb27f", "#2e8b57", th) if is_mod else None
        self.btn_all = AnimButton(tr("☑ 全选"), "#7c6cf0", "#5b4bd6", th)
        self.btn_inv = AnimButton(tr("⇄ 反选"), "#7c6cf0", "#5b4bd6", th)
        # 不要写"清空"：它清的是**勾选**（选中态），不是清空清单 —— 那有"移出清单"负责，
        # 两个都叫清空会让人以为清单被删了
        self.btn_none = AnimButton(tr("⬜ 清空勾选"), "#e53935", "#c62828", th)
        self.btn_all.setToolTip(tr("勾选当前显示的所有条目（不会改清单内容）"))
        self.btn_inv.setToolTip(tr("把已勾选 / 未勾选反过来（只作用于当前显示）"))
        self.btn_none.setToolTip(tr("取消所有勾选（只清选中态，清单内容不动）"))
        self.btn_online = (AnimButton(tr("🌐 联网搜索"), "#7e57c2", "#5e35b1", th)
                           if is_mod else None)
        # 定位错误：跳到下一个"迁移/扫描时报过错的条目"（主界面记着那份名单，见 hooks.failed）
        self.btn_fail = AnimButton(tr("📍 定位错误"), "#e53935", "#c62828", th)
        self.btn_fail.setToolTip(tr("跳到下一个出错的条目（清单里标红的那几条）"))
        # 工具条按钮按「界面按钮」的配置摆：隐藏的不加、顺序照配置（和 Tk 版共用一套 key，
        # 两个窗口各自有哪几个按钮就摆哪几个）。改完设置后下次打开这个窗口生效。
        _btns = {"bv_detect": self.btn_detect, "bv_remove": self.btn_del,
                 "bv_add": self.btn_add, "bv_all": self.btn_all,
                 "bv_invert": self.btn_inv, "bv_none": self.btn_none,
                 "bv_online": self.btn_online,
                 "bv_fail": self.btn_fail}
        try:
            from ui import button_prefs as _bp
            _seq = [k for k in _bp.keys("bigview") if k in _btns]
            _known = set(_bp.DEFAULTS.get("bigview", ()))
            _seq += [k for k in _btns if k not in _known]
        except Exception:
            _seq = list(_btns)
        for _k in _seq:
            if _btns.get(_k) is not None:
                _btns[_k].setFixedHeight(34)
                _btns[_k].setMinimumWidth(_btns[_k].sizeHint().width() + 10)
                tools.addWidget(_btns[_k])
        tools.addStretch(1)
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText(tr("🔍 搜索（文件名 / 完整路径）"))
        self.search.setFixedHeight(34)
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(310)
        bar.addWidget(self.search)
        lay.addLayout(tools)
        # 搜索框与标题同行，工具栏宽度按当前语言及可见按钮实测。
        try:
            需要 = max(tools.minimumSize().width(), bar.minimumSize().width()) + 24
            屏幕 = QtWidgets.QApplication.primaryScreen()
            上限 = int(屏幕.availableGeometry().width() * 0.96) if 屏幕 else 需要
            self.setMinimumWidth(max(880, min(需要, 上限)))
        except Exception:
            pass

        self.btn_detect.clicked.connect(self._on_detect)
        self.btn_del.clicked.connect(self._on_remove)
        if self.btn_add is not None:
            self.btn_add.clicked.connect(self._on_add)
        self.btn_all.clicked.connect(lambda: self._on_check("all"))
        self.btn_inv.clicked.connect(lambda: self._on_check("invert"))
        self.btn_none.clicked.connect(lambda: self._on_check("none"))
        self.btn_fail.clicked.connect(self._goto_next_failed)
        if self.btn_online is not None:
            self.btn_online.clicked.connect(self._on_online_search)
        self.search.textChanged.connect(self._on_search)

        # ---- 摘要 ----
        # 富文本：每段数字按语义单独上色（见 _update_summary），别再整行一个灰白
        self.summary = QtWidgets.QLabel("")
        self.summary.setTextFormat(QtCore.Qt.RichText)

        # ---- 内容：表格 / 卡片 ----
        self.table_model = TableModel(self.store, th, self)
        self.table = SmoothTable()
        self.table.setModel(self.table_model)
        self.table.setShowGrid(False)
        self.table.setFrameShape(QtWidgets.QFrame.NoFrame)
        # 表格不拿焦点：省掉单元格虚线焦点框，也让 Esc/Ctrl+A 这些快捷键直接落到窗口上
        self.table.setFocusPolicy(QtCore.Qt.NoFocus)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.table.setHorizontalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.table.setWordWrap(False)
        self.table.setMouseTracking(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        # 固定行高：不固定的话 QTableView 每次都要逐行问 sizeHintForRow 才能算出滚动范围，
        # 上千行时滚动会一卡一卡
        self.table.verticalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Fixed)
        _apply_table_fonts(self.table)      # 正文 12pt、表头 12pt 粗、表头高 32（对齐 Tk）
        hh = self.table.horizontalHeader()
        hh.setSectionsClickable(True)
        hh.setSortIndicatorShown(True)
        hh.setHighlightSections(False)
        for i, (_k, _t, w) in enumerate(self.table_model.cols):
            self.table.setColumnWidth(i, w)
            hh.setSectionResizeMode(i, QtWidgets.QHeaderView.Interactive)
        path_col = next((i for i, c in enumerate(self.table_model.cols) if c[0] == "path"), 2)
        hh.setSectionResizeMode(path_col, QtWidgets.QHeaderView.Stretch)
        hh.sectionClicked.connect(self._on_header_click)
        hh.installEventFilter(self)          # 鼠标停在表头上也能滚（Tk 版也绑了表头）
        self.table.clicked.connect(self._on_table_click)
        self.table.doubleClicked.connect(self._on_table_double)
        self.table.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._on_table_menu)
        # 悬停高亮靠 viewport 上的事件过滤器。**不能**替换视图的 mouseMoveEvent/leaveEvent，
        # 原因见 eventFilter 里的说明（Qt 不会把 Leave 转给视图的 leaveEvent）
        self.table.viewport().setMouseTracking(True)
        self.table.viewport().installEventFilter(self)
        self.table.setItemDelegate(TableDelegate(self.table))

        self.card_model = CardModel(self.store, self)
        self.cards = SmoothCards()
        self.cards.setVerticalScrollBar(_CardScrollBar(self.cards))
        self.cards.setModel(self.card_model)
        self.cards.setUniformItemSizes(True)
        self.cards.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.cards.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.cards.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.cards.setMouseTracking(True)
        self.card_delegate = CardDelegate(self.store, th, self.cards)
        self.cards.setItemDelegate(self.card_delegate)
        self._card_clicks = _CardClicks(self.cards)
        self._card_clicks.actionClicked.connect(lambda row, action: self._card_action(row, action))
        self.cards.clicked.connect(lambda index: self._toggle_row(index.row()))
        self.cards.doubleClicked.connect(self._on_card_double)
        self.cards.viewport().setMouseTracking(True)
        self.cards.viewport().installEventFilter(self)
        if self.store.is_mod:
            self.pages.bind_cards(self.cards, self._right_click_detail)
        else:
            self.cards.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
            self.cards.customContextMenuRequested.connect(self._on_card_menu)

        self.stack = QtWidgets.QStackedWidget()
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.cards)
        self.cards.enable_card_surface()
        # 列表上方的滚动进度条：从左往右填充，右边跟一个百分比数字
        self.scroll_progress = ScrollProgress(th, self)
        self.scroll_pct = DataLabel("0%", theme=self.theme)
        self.scroll_pct.setFixedWidth(44)
        self.scroll_pct.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        滚动行 = QtWidgets.QHBoxLayout()
        滚动行.setContentsMargins(2, 0, 2, 0)
        滚动行.setSpacing(8)
        滚动行.addWidget(self.summary)
        滚动行.addWidget(self.scroll_progress, 1)
        滚动行.addWidget(self.scroll_pct)
        lay.addLayout(滚动行)
        self.scroll_progress.set_pump(self.hooks.get("after"), self.hooks.get("after_cancel"))
        # 列表 + 右侧总览条（VSCode minimap 那种：整份列表压成一条竖缩略图）
        列表行 = QtWidgets.QHBoxLayout()
        列表行.setContentsMargins(0, 0, 0, 0)
        列表行.setSpacing(0)            # 紧贴滚动条：中间留缝会让左边看着多出几像素
        列表行.addWidget(self.stack, 1)
        self.overview = OverviewBar(th, self)
        列表行.addWidget(self.overview)
        lay.addLayout(列表行, 1)
        self.overview.jumped.connect(self._jump_to_overview)
        self._refresh_overview()        # 打开就有，不等 200ms 那次摘要刷新
        self.table.verticalScrollBar().valueChanged.connect(self._update_scroll_progress)
        self.cards.verticalScrollBar().progressChanged.connect(self._update_scroll_progress)
        for sb in (self.table.verticalScrollBar(), self.cards.verticalScrollBar()):
            sb.rangeChanged.connect(lambda *_a: self._update_scroll_progress())
        self.stack.currentChanged.connect(lambda *_a: self._update_scroll_progress())
        # 只保留卡片视图；表格模型暂时保留用于兼容内部排序/滚动代码。
        self.stack.setCurrentIndex(1)

        # ---- 底栏 ----
        # 原生窗口框自己就能从四边拖拽缩放，不需要 QSizeGrip
        bottom = QtWidgets.QHBoxLayout()
        self.hint = DataLabel(self._HINT_DEFAULT, theme=self.theme)
        self._hint_backup = None
        self._hint_timer = None
        bottom.addWidget(self.hint)
        bottom.addStretch(1)
        lay.addLayout(bottom)

        self._sel_anims = {}
        self._pop_anims = {}            # 进场/退场动画（键 = id(item)）
        self._pending_remove = None     # 退场动画播完要真删的那批条目
        self._remove_left = 0           # 还有几条退场动画没播完
        self._dialogs = []              # 非模态对话框/菜单的引用（防回收）
        self._dc_row = None             # 表格双击后要吃掉一次 clicked
        # 摘要常驻 200ms 刷一次：扫描结果是分批回来的，如果只在 reset 时统计，
        # 扫描期间计数会一直停在 0。200ms 一次全量统计，三千条也只要 0.3ms。
        self._summary_text = ""
        self._sum_timer = QtCore.QTimer(self)
        self._sum_timer.setInterval(200)
        self._sum_timer.timeout.connect(self._on_sum_tick)
        self._sum_timer.start()
        self.store.reset.connect(self._update_summary)
        from ui.qt_card_surface import register_window
        register_window(self)
        self._apply_style()
        self._update_summary()
        self._refresh_failed()               # 打开时先把主界面记着的出错条目标出来
        self.store.scan_all()

    # ---------------- 主题 ----------------
    def _apply_style(self):
        """所有 QSS 集中在这里，主题切换时重跑一遍即可（自绘控件读 self.theme）。"""
        th = self.theme
        self._style_card_frame()
        _style_card_surface(self)
        self.scene.set_theme(th)
        for label in (self.title_label, self.scroll_pct, self.hint):
            label.set_theme(th)
        self.title_label.setStyleSheet("color:%s;" % th.get("fg"))
        for button in self.frame.findChildren(AnimButton):
            button.theme = th
        self.search.setStyleSheet(_entry_qss(th))
        # 摘要行是富文本（每段数字单独染色），这里只管字号和行距，颜色写在 HTML 里
        self.summary.setStyleSheet("color:%s;font-size:10pt;padding:2px 0;"
                                  % th.get("muted_fg"))
        # 摘要行是富文本，换主题后颜色写在 HTML 里，得立刻重出一遍（否则要等 200ms 那次刷新）
        if hasattr(self, "_summary_text"):
            self._update_summary()
        self.hint.setStyleSheet("color:%s;" % th.get("muted_fg"))
        if getattr(self, "scroll_progress", None) is not None:
            self.scroll_progress.set_theme(th)
            self.scroll_pct.setStyleSheet("color:%s;font-size:9pt;" % th.get("muted_fg"))
            self._update_scroll_progress()
        if getattr(self, "overview", None) is not None:
            self.overview.set_theme(th)
            self._refresh_overview()
        # 表格配色走调色板，**绝不能**给它设 QSS（见 _style_view_palette 的注释）
        _style_view_palette(self.table, th)
        self.table.horizontalHeader().setStyleSheet(_header_qss(th))
        self.update()

    def set_theme(self, theme: dict):
        """主界面切主题时同步配色（窗口不关、选中态不丢）。"""
        self.theme = dict(theme)
        self.pages.set_theme(self.theme)
        self.table_model.theme = self.theme
        self.table_model._bg_cache.clear()
        self.table_model._fg_cache.clear()
        self.card_delegate.theme = self.theme
        self.card_delegate._pix.clear()
        self.table_model._status_cache = {}
        # 全局调色板由主窗口统一切换，子窗只重绘自身。
        self._apply_style()
        if getattr(self, "_native_styled", False):
            # 标题栏也跟着换深浅（DWM 对第一次的 dark 有粘性，所以每次都显式写一遍）
            style_window_hwnd(int(self.winId()), self._is_dark())
        for w in (self.table.viewport(), self.cards.viewport()):
            w.update()
        self.table_model.layoutChanged.emit()
        self.card_model.layoutChanged.emit()
        # 其他独立子窗也要同步主题。
        for _w in list(getattr(self, "_dialogs", []) or []):
            _fn = getattr(_w, "set_theme", None)
            if callable(_fn):
                try:
                    _fn(self.theme)
                except Exception:
                    pass

    # ---------------- 交互：表格 / 卡片 ----------------
    def eventFilter(self, obj, ev):
        """表头滚轮转发给表格本体；表格/卡片的 viewport 负责悬停高亮。

        悬停**必须**盯 viewport，不能替换视图的 mouseMoveEvent / leaveEvent：
        `QAbstractScrollArea::viewportEvent()` 对 Leave 落到 default 分支直接
        `return false`（源码注释：let the viewport widget handle the event），
        `QAbstractItemView::viewportEvent()` 只清它自己内部的 hover 索引、也不调用
        视图的 leaveEvent()。也就是说那个替换版永远不会被执行 —— 鼠标移出列表以后，
        最后划过的那一行/那张卡片会一直亮着。过滤器则一定看得到 Leave。
        """
        if not _qt_valid(self):
            return False
        table = getattr(self, "table", None)
        if not _qt_valid(table):
            return False
        t = ev.type()
        if t == QtCore.QEvent.Wheel and obj is table.horizontalHeader():
            table.wheelEvent(ev)
            return True
        if obj is table.viewport():
            if t == QtCore.QEvent.MouseMove:
                self._table_mouse_move(ev)
            elif t == QtCore.QEvent.Leave:
                self._table_leave(ev)
        else:
            # getattr：表格的过滤器装得比卡片早，建窗口期间就可能进来事件
            cards = getattr(self, "cards", None)
            if _qt_valid(cards) and obj is cards.viewport():
                if t == QtCore.QEvent.MouseMove:
                    self.card_delegate.hover_at(ev.position().toPoint())
                elif t == QtCore.QEvent.Leave:
                    self.card_delegate.hover_row = -1
                    self.card_delegate.hover_action = None
        return super().eventFilter(obj, ev)

    def _table_mouse_move(self, ev):
        idx = self.table.indexAt(ev.pos())
        row = idx.row() if idx.isValid() else -1
        self._set_hover(row)

    def _table_leave(self, ev=None):
        self._set_hover(-1)

    def _set_hover(self, row):
        old = self.table_model.hover_row
        if old == row:
            return
        self.table_model.hover_row = row
        for r in filter(lambda x: x >= 0, (old, row)):
            self.table_model.dataChanged.emit(self.table_model.index(r, 0),
                                              self.table_model.index(
                                                  r, self.table_model.columnCount() - 1))

    # 表格保留原生 doubleClicked，卡片在第二次松手后独立判定。
    def _on_table_click(self, index):
        if not index.isValid():
            return
        if self._eat_click(index.row()):
            return
        self._toggle_row(index.row())

    def _on_table_double(self, index):
        if not index.isValid():
            return
        self._double_row(index.row())

    def _double_row(self, row):
        """双击：撤回第一下的选中变化 → 开详情 → 吃掉紧随其后的那次 clicked。

        config 清单没有"模组详情"这回事（那是模组才有的），所以那边双击等于两次单击。
        """
        self._restore_row_instant(row)
        self._dc_row = row
        QtCore.QTimer.singleShot(DOUBLE_CLICK_MS, self._clear_dc_row)
        if self.store.is_mod:
            self._open_detail(row)

    def _eat_click(self, row):
        """双击抬手那次 clicked 不再翻选中态（只吃同一行的那一次）。"""
        if self._dc_row == row:
            self._dc_row = None
            return True
        self._dc_row = None
        return False

    def _clear_dc_row(self):
        self._dc_row = None

    def _on_header_click(self, col):
        name = self.table_model.cols[col][0]
        if self.store.sort_col == name:
            self.store.sort_rev = not self.store.sort_rev
        else:
            self.store.sort_col, self.store.sort_rev = name, False
        self.table.horizontalHeader().setSortIndicator(
            col, QtCore.Qt.DescendingOrder if self.store.sort_rev else QtCore.Qt.AscendingOrder)
        self.store.rebuild()

    # ---------------- 交互：卡片 ----------------
    def _on_card_double(self, index):
        self._restore_row_instant(index.row())
        self._open_detail(index.row())

    def _right_click_detail(self, row):
        hit = self._matched_project(row)
        if hit:
            return self._open_detail(row, project=hit)
        return self._open_detail(row)

    def _on_card_menu(self, pos):
        idx = self.cards.indexAt(pos)
        if not idx.isValid():
            return
        if self.store.is_mod:
            return self._right_click_detail(idx.row())
        self.cards.setCurrentIndex(idx)
        self._row_menu(self.cards, idx.row(), self.cards.viewport().mapToGlobal(pos))

    def _on_table_menu(self, pos):
        idx = self.table.indexAt(pos)
        if not idx.isValid():
            return
        if self.store.is_mod:
            return self._open_detail(idx.row())
        self.table.setCurrentIndex(idx)
        self._row_menu(self.table, idx.row(), self.table.viewport().mapToGlobal(pos))

    def _row_menu(self, view, row, global_pos):
        menu = QtWidgets.QMenu(view)
        menu.setStyleSheet("QMenu{background:%s;color:%s;border:1px solid %s;}"
                           "QMenu::item:selected{background:%s;}"
                           % (self.theme.get("bg"), self.theme.get("fg"),
                              self.theme.get("muted_fg"), self.theme.get("hover_bg")))
        act = {"info": tr("ℹ 详情"), "reveal": tr("📂 打开所在位置"), "remove": tr("🗑 移出清单")}
        self._cur_row = row
        for name, _g in self.card_delegate.actions:      # config 清单里没有"详情"
            menu.addAction(act[name]).setData(name)
        # 选中/取消选中给一个不依赖时间的入口：双击窗口很小（见 DOUBLE_CLICK_MS），
        # 靠双击切换选中本来就不靠谱，这里补一条
        it_here = self.store.at(row)
        menu.addSeparator()
        menu.addAction(tr("☐ 取消选中") if it_here.checked else tr("☑ 选中")).setData("toggle")

        def _picked(pick):
            if pick is not None:
                self._card_action(row, pick.data())

        menu.triggered.connect(_picked)
        self._track(menu)
        menu.popup(global_pos)               # 非阻塞菜单

    def _card_action(self, row, action):
        it = self.store.at(row)
        if action == "info":
            self._open_detail(row)
        elif action == "reveal":
            self._reveal(it.path)
        elif action == "toggle":
            self._toggle_row(row)          # 不依赖双击窗口的选中/取消选中
        elif action == "remove":
            # 单条移除也播一下退场：播完再真删
            it = self.store.at(row)
            self._pending_remove = lambda r=row: self._finish_remove_one(r)
            self._remove_left = 1
            self._animate_pop(it, 0.0)

    # ---------------- 通用动作 ----------------
    def _toggle_row(self, row):
        it = self.store.at(row)
        want = self.store.toggle(row)
        self._animate_sel(it, 1.0 if want else 0.0)
        self._update_summary()

    def _restore_row_instant(self, row):
        """瞬间把这一行恢复成"第一下点击之前"的状态（不走动画）。

        双击的第二下本来就会把选中态翻回去，但若让它跑 170ms 动画，用户看到的是
        "高亮亮起来又收回去"。双击应该完全不动高亮：取消正在跑的动画、直接把进度打到终值。
        """
        it = self.store.at(row)
        anim = self._sel_anims.pop(id(it), None)
        if anim is not None:
            anim.stop()
            anim.deleteLater()
        want = not it.checked                 # 第一下已经翻过一次，翻回来就是原状态
        self.store.set_checked(row, want)
        self._on_sel_frame(it, 1.0 if want else 0.0)
        self._update_summary()

    def _animate_sel(self, it, target):
        key = id(it)
        old = self._sel_anims.pop(key, None)
        if old is not None:
            old.stop()
            old.deleteLater()
        if not fx.anim_scale():
            self._on_sel_frame(it, target)
            return
        anim = FrameAnim(self)
        anim.setDuration(fx.ms(170))
        anim.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        anim.setStartValue(float(it.sel_t or 0.0))
        anim.setEndValue(float(target))
        anim.valueChanged.connect(lambda v, item=it: self._on_sel_frame(item, v))
        anim.finished.connect(lambda k=key: self._sel_anims.pop(k, None))
        anim.finished.connect(anim.deleteLater)
        self._sel_anims[key] = anim
        anim.start()

    def _on_sel_frame(self, it, v):
        it.sel_t = float(v)
        row = self.store.row_of(it)
        if row >= 0:
            idx = self.card_model.index(row, 0)
            self.card_model.dataChanged.emit(idx, idx)
            self.table_model.dataChanged.emit(self.table_model.index(row, 0),
                                              self.table_model.index(row,
                                                                     self.table_model.columnCount() - 1))

    # ---------------- 加/删的进场退场动画 ----------------
    def _animate_pop(self, it, target, duration=190):
        """条目进场（0→1）/ 退场（1→0）。

        使用单次 Qt 定时器逐帧推进，避免在动画收尾时重入模型重置。

        进场：新加的条目从半透明、略偏左滑到位；
        退场：先播完再真正从清单里删（见 _do_remove_selected），不然行会「啪」地消失。
        """
        after = self.hooks.get("after")
        key = id(it)
        old = self._pop_anims.pop(key, None)
        cancel = self.hooks.get("after_cancel")
        if old is not None and cancel is not None:
            try:
                cancel(old)
            except Exception:
                pass
        duration = fx.ms(duration, floor=0)
        if after is None or not duration:
            it.pop_t = float(target)
            self._on_pop_frame(it, target)
            self._on_pop_done(key, it, float(target))
            return
        起点 = float(it.pop_t)
        开始 = time.perf_counter()
        秒 = max(0.001, duration / 1000.0)

        def 帧():
            k = min(1.0, max(0.0, (time.perf_counter() - 开始) / 秒))
            缓动 = (1.0 - (1.0 - k) ** 3) if target >= 起点 else (k ** 3)
            v = 起点 + (target - 起点) * 缓动
            it.pop_t = v
            self._on_pop_frame(it, v)
            if k >= 1.0:
                self._pop_anims.pop(key, None)
                self._on_pop_done(key, it, float(target))
                return
            try:
                self._pop_anims[key] = after(16, 帧)
            except Exception:
                self._pop_anims.pop(key, None)

        帧()

    def _on_pop_frame(self, it, v):
        it.pop_t = float(v)
        row = self.store.row_of(it)
        if row < 0:
            return
        idx = self.card_model.index(row, 0)
        self.card_model.dataChanged.emit(idx, idx)
        self.table_model.dataChanged.emit(self.table_model.index(row, 0),
                                          self.table_model.index(
                                              row, self.table_model.columnCount() - 1))

    def _on_pop_done(self, key, it, target):
        self._pop_anims.pop(key, None)
        it.pop_t = float(target)
        if target > 0.001:                  # 进场播完，没事了
            return
        self._remove_left = max(0, self._remove_left - 1)
        if self._remove_left == 0 and self._pending_remove is not None:
            fn, self._pending_remove = self._pending_remove, None
            self._run_pending_remove(fn)

    def _run_pending_remove(self, fn):
        try:
            fn()                            # 动画播完才真删
        except Exception:
            trace_exc("qt_big_view", tr("退场动画结束后执行删除"))

    def _add_with_pop(self, paths) -> int:
        """加条目，并给新加的那几条播进场动画（返回新增数量）。"""
        before = len(self.store.items)
        n = self.store.add_entries(paths)
        for it in self.store.items[before:before + n]:
            it.pop_t = 0.0
            self._animate_pop(it, 1.0)
        return n

    def _on_environment(self, cancel, env):
        if not cancel.is_set():
            self.env = env

    def _on_detect(self):
        self.store.scan_all()

    def _on_check(self, mode):
        if mode == "all":
            self.store.checked_all(True, visible_only=True)
        elif mode == "none":
            self.store.checked_all(False, visible_only=True)
        else:
            self.store.invert(visible_only=True)
        for i in self.store.order:
            self._on_sel_frame(self.store.items[i], 1.0 if self.store.items[i].checked else 0.0)
        self._update_summary()

    def _on_search(self, text):
        self.store.set_query(text)

    def set_entries(self, entries):
        """主界面清单变了（实时重载）：换成新内容，勾选态与滚动位置尽量保留。

        收到这个之后 `_snapshot` 必须跟着更新 —— 它表示"上次跟主界面同步过的内容"，
        不更新的话下一次写回算出来的增删就是错的（会把主界面刚加/刚删的再翻一遍）。

        这里**不写回**：内容就是从主界面来的，再回去只会白跑一趟。
        """
        try:
            视图 = self._active_view()
            旧位置 = 视图.verticalScrollBar().value()
        except Exception:
            视图, 旧位置 = None, None
        n, 变了 = self.store.set_entries(entries)
        self._snapshot = [str(x) for x in self.store.entry_texts()]
        if not 变了:
            return n, False             # 一模一样：连摘要/总览条都不用重算
        if 视图 is not None and 旧位置 is not None:
            try:
                视图.verticalScrollBar().setValue(旧位置)
            except Exception:
                pass
        self._update_summary()
        self._refresh_overview()
        return n, True

    def _write_back(self):
        """把清单的**变化**写回主界面（增删后立刻同步，和 Tk 版行为一致；关窗时再补一次）。

        只发"相对上次写回的增删"，不发整份清单：本窗口里的条目是**打开那一刻的快照**，
        用户在主界面编辑的内容这边根本不知道，整份覆盖会把那些编辑盖回去（用户报过）。

        """
        cb = self.hooks.get("write_back")
        if cb is None:
            return
        当前 = [str(x) for x in self.store.entry_texts()]
        新增, 删除 = text_delta(self._snapshot, 当前)
        self._snapshot = list(当前)      # 立刻记账：重复写回不会把同一条加两遍
        try:
            cb(当前, 新增, 删除)
        except Exception:
            trace_exc("QtBigView/write_back")

    # ---------------- 添加条目（Ctrl+V 粘贴 / 工具栏选择文件） ----------------
    def _drop_paths(self, paths):
        """把（粘贴或拖进来的）路径变成清单条目。

        和 Tk 版一个口径：
          · 模组窗口只收 `.jar`，存**完整路径**；
          · config 窗口收文件/文件夹，存**相对 config 目录**的路径（用 / 分隔，
            文件夹结尾加 /），带 `_is_safe_path` 校验，越界/不在 config 下的丢掉。
        """
        收, 跳过 = [], 0
        if self.store.is_mod:
            for p in paths:
                if Path(p).suffix.lower() == ".jar":
                    # 统一成本机风格的反斜杠路径：Qt 的 toLocalFile() 给的是正斜杠，
                    # 和 Tk 版（拖入/选择文件）写进去的格式不一致，看着别扭也不好比对
                    收.append(str(Path(p)))
                else:
                    跳过 += 1
        else:
            base = self.store.config_dir
            if base is None:
                self._message(tr("添加提示"), tr("请先在主界面设置源整合包目录，再往这里拖。"))
                return
            for p in paths:
                tp = Path(p)
                try:
                    rel = tp.relative_to(base)
                except ValueError:
                    跳过 += 1
                    continue
                rel_s = str(rel).replace("\\", "/")
                if not _is_safe_path(rel_s):
                    跳过 += 1
                    continue
                if (base / rel_s).is_dir():
                    rel_s = rel_s.rstrip("/") + "/"
                收.append(rel_s)
        if not 收:
            self._message(tr("添加提示"),
                          tr("只支持拖入 .jar 模组文件。") if self.store.is_mod
                          else tr("拖入的文件不在源整合包的 config 目录下。"))
            return
        n = self._add_with_pop(收)
        if not n:
            self._message(tr("添加提示"), tr("这些条目已经在清单里了。"))
            return
        self._write_back()
        提示 = (tr("已添加 %d 个模组。") % n) if self.store.is_mod else (tr("已添加 %d 个条目。") % n)
        if 跳过:
            提示 += tr("（另有 %d 项被跳过）") % 跳过
        self._message(tr("添加成功"), 提示)

    def _on_remove(self):
        if self._pending_remove is not None:
            return                          # 上一批的退场动画还没播完
        n = len(self.store.selected_items())
        if not n:
            self._message(tr("提示"), tr("请先选中要移出的条目（单击行/卡片即选中）。"))
            return
        self._confirm(tr("移出清单"), tr("把选中的 %d 项从清单里移出？（不会删除磁盘文件）") % n,
                      self._do_remove_selected)

    def _do_remove_selected(self):
        """先让「看得见的那几条」淡出，动画播完再真删；看不见的直接删掉就行。"""
        items = self.store.selected_items()
        可见 = [it for it in items if self.store.row_of(it) >= 0]
        if not 可见:
            self.store.remove_selected()
            self._write_back()
            return
        self._pending_remove = self._finish_remove_selected
        self._remove_left = len(可见)
        for it in 可见:
            self._animate_pop(it, 0.0)

    def _finish_remove_selected(self):
        self.store.remove_selected()
        self._write_back()

    def _finish_remove_one(self, row):
        if self.store.remove_one(row):
            self._write_back()

    def _on_add(self):
        dlg = QtWidgets.QFileDialog(self, tr("选择要添加的模组（可多选）"))
        dlg.setFileMode(QtWidgets.QFileDialog.ExistingFiles)
        dlg.setNameFilters([tr("Minecraft 模组 (*.jar)"), tr("所有文件 (*.*)")])
        if self.store.source_path:
            dlg.setDirectory(self.store.source_path)
        dlg.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)

        def _picked(files):
            if not files:
                return
            n = self._add_with_pop(list(files))
            if n:
                self._write_back()
                self._message(tr("添加成功"), tr("已添加 %d 个模组。") % n)

        dlg.filesSelected.connect(_picked)
        self._track(dlg)
        dlg.open()

    def _refresh_failed(self):
        """把主界面记下的"出错条目"同步到列表（主界面 hooks.failed 给的是 [(页, 名, 页名)]）。

        顺带管住工具栏那个「📍 定位错误」：一条错都没有时置灰点不动
        （点了也只会说"这次没有出错的条目"，不如直接不给点）。
        """
        名单 = set()
        try:
            fn = self.hooks.get("failed")
            for 项 in (fn() if fn else []):
                try:
                    名单.add(str(项[1]).lower())
                except Exception:
                    continue
        except Exception:
            名单 = set()
        变化 = False
        for it in self.store.items:
            新值 = bool(it.key in 名单)
            if 新值 != it.failed:
                it.failed = 新值
                变化 = True
        if 变化:
            self.store.reset.emit()          # 一次全刷，省得逐行发 dataChanged
        n = sum(1 for it in self.store.items if it.failed)
        try:
            btn = getattr(self, "btn_fail", None)
            if btn is not None and btn.isEnabled() != (n > 0):
                btn.setEnabled(n > 0)
        except Exception:
            pass
        return n

    def _goto_next_failed(self):
        """跳到下一个出错的条目（清单里标红那几条），循环跳。

        **不弹窗**（用户嫌烦）：结果直接写在底栏提示上，3 秒后恢复。
        """
        n = self._refresh_failed()
        if not n:
            self._hint_temp(tr("这次没有出错的条目"))
            return
        命中 = [r for r in range(len(self.store.order))
               if self.store.at(r).failed]
        if not 命中:
            self._hint_temp(tr("出错的条目被搜索/过滤挡住了，先清一下搜索框"))
            return
        self._fail_cursor = (getattr(self, "_fail_cursor", -1) + 1) % len(命中)
        row = 命中[self._fail_cursor]
        视图 = self._active_view()
        try:
            模型 = 视图.model()
            idx = 模型.index(row, 0)
            视图.setCurrentIndex(idx)
            视图.scrollTo(idx, QtWidgets.QAbstractItemView.PositionAtCenter)
        except Exception:
            trace_exc("qt_big_view", tr("滚动到出错条目"))
        it = self.store.at(row)
        self._hint_temp(tr("📍 第 %d/%d 个出错条目：%s")
                        % (self._fail_cursor + 1, len(命中), it.name))

    @property
    def _HINT_DEFAULT(self):
        if self.store.is_mod:
            return tr("单击=选中 · 右键=匹配详情 · 双击=本地详情 · Ctrl+V=粘贴文件 · Esc=关闭")
        return tr("单击=选中 · 右键=菜单 · Ctrl+V=粘贴文件 · Esc=关闭")

    def _hint_temp(self, 文本, 毫秒=3000):
        """底栏临时说一句（不弹窗），到点恢复原来的提示。"""
        try:
            if getattr(self, "_hint_backup", None) is None:
                self._hint_backup = self.hint.text()  # 只记第一次的原话，连点几次也不会串味
            self.hint.setText(文本 if 文本.startswith("📍") else "📍 " + 文本)
            t = getattr(self, "_hint_timer", None)
            if t is None:
                t = QtCore.QTimer(self)
                t.setSingleShot(True)
                t.timeout.connect(self._hint_restore)
                self._hint_timer = t
            t.start(毫秒)                              # 重开计时，最后点的那次说了算
        except Exception:
            pass

    def _hint_restore(self):
        try:
            self.hint.setText(getattr(self, "_hint_backup", None) or self._HINT_DEFAULT)
        except Exception:
            pass
        finally:
            self._hint_backup = None

    def _toggle_view(self):
        """兼容旧调用方：视图固定为卡片，不再提供表格切换。"""
        try:
            self.stack.setCurrentIndex(1)
            self._update_scroll_progress()
        except Exception:
            pass

    def _reveal(self, path):
        if not path or not Path(path).exists():
            self._message(tr("提示"), tr("该文件不在磁盘上，无法定位。"))
            return
        import subprocess
        subprocess.Popen(["explorer", "/select,", str(path)])

    # ---------------- 对话框（一律非阻塞） ----------------
    def _track(self, widget):
        """保留非模态对话框，已关闭的对象交给 Qt 延迟释放。"""
        live, dead = [], []
        for d in getattr(self, "_dialogs", []):
            try:
                if d.isVisible():
                    live.append(d)
                else:
                    dead.append(d)
            except RuntimeError:          # C++ 对象已销毁
                dead.append(d)
        live.append(widget)
        self._dialogs = live
        if dead:
            self._drop_dialogs(dead)
        return widget

    @staticmethod
    def _drop_dialogs(dialogs):
        for dialog in dialogs:
            if _qt_valid(dialog):
                dialog.deleteLater()

    def _open_detail(self, row, *, online=False, project=None):
        if self.store.is_mod:
            self._card_clicks.cancel()
            self._cur_row = row
            return self.pages.open_item(row, self._reveal, online=online, project=project)

    def _on_online_search(self):
        """与右键详情共用同一页和返回路径，直接选中联网搜索。"""
        if not self.store.order:
            return
        row = getattr(self, "_cur_row", -1)
        if not (0 <= row < len(self.store.order)):
            row = next((i for i in range(len(self.store.order)) if self.store.at(i).checked), 0)
        self._open_detail(row, online=True)

    def _message(self, title, text):
        def _show():
            box = QtWidgets.QMessageBox(self)
            box.setWindowTitle(title)
            box.setText(text)
            box.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
            self._track(box)
            box.open()
        _show()

    def _confirm(self, title, text, on_yes):
        def _show():
            box = QtWidgets.QMessageBox(self)
            box.setWindowTitle(title)
            box.setText(text)
            box.setStandardButtons(QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No)
            box.setDefaultButton(QtWidgets.QMessageBox.Yes)
            box.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
            box.finished.connect(lambda r: on_yes()
                                 if r == QtWidgets.QMessageBox.Yes else None)
            self._track(box)
            box.open()
        _show()

    # ---------------- 状态 ----------------
    def _active_view(self):
        """当前露在外面的是表格还是卡片（哪张看得见就按哪张算可见行）。"""
        return self.cards if self.stack.currentIndex() == 1 else self.table

    def _update_scroll_progress(self):
        """按当前视图的滚动条更新顶部进度条与右边那个百分比。"""
        try:
            sb = self._active_view().verticalScrollBar()
            try:
                # 当前**显示**的条数（搜索过滤后）：0 条时进度条必须是空的
                行数 = len(self.store.order)
            except Exception:
                行数 = None
            比例 = self.scroll_progress.set_range(sb.value(), sb.maximum(),
                                                 sb.pageStep(), rows=行数)
            self.scroll_pct.setText("%d%%" % round(比例 * 100))
            self._sync_overview_viewport(sb)
        except Exception:
            trace_exc("qt_big_view", tr("更新滚动进度"))

    def _sync_overview_viewport(self, sb=None):
        """总览条上的视口框：跟着滚动条走（0..1 的一小段）。"""
        try:
            if sb is None:
                sb = self._active_view().verticalScrollBar()
            总 = float(sb.maximum() + sb.pageStep())
            if 总 <= 0:
                self.overview.set_viewport(0.0, 1.0)
                return
            起 = sb.value() / 总
            止 = (sb.value() + sb.pageStep()) / 总
            self.overview.set_viewport(起, 止)
        except Exception:
            pass

    def _refresh_overview(self):
        """总览条的颜色：整个（当前显示的）列表一行一个色块。

        跟着摘要一起刷 —— 勾选、扫描回数据、过滤、排序都会走到 `_update_summary`。
        """
        try:
            self.overview.set_colors(self.store.overview_colors(self.theme))
            self._sync_overview_viewport()
        except Exception:
            trace_exc("qt_big_view", tr("刷新总览条"))

    def _jump_to_overview(self, 比例):
        """在总览条上点/拖：把那个位置对到视口中间（和 VSCode 一致）。"""
        try:
            sb = self._active_view().verticalScrollBar()
            page = float(sb.pageStep())
            总 = float(sb.maximum()) + page
            目标 = int(比例 * 总 - page / 2.0)
            sb.setValue(max(sb.minimum(), min(sb.maximum(), 目标)))
        except Exception:
            trace_exc("qt_big_view", tr("总览条跳转"))

    def _on_sum_tick(self):
        """200ms 一次：先把攒下的扫描结果刷给"看得见的行"，再更新摘要。"""
        self._flush_rows()
        self._update_summary()

    def _flush_rows(self):
        """只给可见行发 dataChanged（扫描期间一条一条全发会把窗口拖卡）。

        不可见的行干脆不发：滚过去的时候视图本来就要重画它，那时直接从数据里读到的
        已经是最新状态，所以不需要补发，也不用记账。
        """
        dirty = self.store.take_dirty()
        if not dirty:
            return
        view = self._active_view()
        pos = self.store._pos
        # QListView 没有 QTableView.rowAt。两种视图都用视口坐标查可见行。
        rect = view.viewport().rect()
        top = view.indexAt(rect.topLeft()).row()
        if top < 0:
            return
        bot = view.indexAt(QtCore.QPoint(0, rect.bottom())).row()
        if bot < 0:  # 列表不足一屏，底部是空白
            bot = len(self.store.order) - 1
        for i in dirty:
            r = pos.get(i)
            if r is not None and top <= r <= bot:
                self.store.row_data.emit(r)

    def _update_summary(self):
        """顶部摘要行：按语义上色（整行一个灰白色太素，看不出哪个数字要紧）。

        QLabel 支持富文本，就把每段数字单独染色：
        总数=数字色加粗、已选>0=选中蓝、存在>0=绿、缺失>0=红（为 0 的那个压成灰，
        免得"存在 0"顶着绿色看着像好消息）、正在扫描=橙。主题换了也会跟着重出
        （_apply_style 里会立刻调一次）。
        """
        total, shown, sel, ok, miss = self.store.counts()
        th = self.theme
        muted = th.get("muted_fg", "#9a9a9a")
        accent = th.get("card_sel_bar", "#2f7fd1")
        good = th.get("ok_fg") or th.get("log_success_fg", "#2e7d32")
        bad = th.get("fail_fg", "#c62828")
        warn = th.get("log_warning_fg", "#e65100")
        dot = '<span style="color:%s;"> · </span>' % muted

        def num(text, color, bold=False):
            body = "<b>%s</b>" % text if bold else text
            return '<span style="color:%s;">%s</span>' % (color, body)

        def label(text, color=muted):
            return '<span style="color:%s;">%s</span>' % (color, text)

        parts = [num(tr("共 %d 项") % total, ink(th, "number"), True)]
        if shown != total:
            # 搜索/过滤把显示数压下来了，值得单独提示一句
            parts.append(num(tr("显示 %d 项") % shown, accent if shown else muted, True))
        parts.append(num(tr("已选 %d 项") % sel, accent if sel else muted, bool(sel)))
        parts.append(
            label(tr("存在 ")) + num("%d" % ok, good if ok else muted, bool(ok))
            + label(tr(" / 缺失 ")) + num("%d" % miss, bad if miss else muted, bool(miss)))
        if self.store.scanning:
            parts.append(label(tr("检测中…"), warn))

        html = dot.join(parts)
        if html != self._summary_text:          # 内容没变就不 setText，省掉重绘
            self._summary_text = html
            self.summary.setText(html)
        title = tr("🗂 放大查看 · %s（%d）") % (self.title_text, total)
        if title != getattr(self, "_title_shown", ""):
            self._title_shown = title
            self.title_label.setText(title)
        self._refresh_overview()

    def show_centered(self):
        """在首次显示前完成原生窗口定位，避免先出现在默认位置再居中瞬移。"""
        self.ensurePolished()
        try:
            if self.layout() is not None:
                self.layout().activate()
        except Exception:
            pass
        try:
            self.setAttribute(QtCore.Qt.WA_NativeWindow, True)
            self.winId()
        except Exception:
            pass
        try:
            scr_obj = QtWidgets.QApplication.screenAt(QtGui.QCursor.pos())
        except Exception:
            scr_obj = None
        if scr_obj is None:
            scr_obj = self.screen() or QtWidgets.QApplication.primaryScreen()
        scr = scr_obj.availableGeometry()
        frame = self.frameGeometry()
        frame.moveCenter(scr.center())
        border = self.frameGeometry().topLeft() - self.geometry().topLeft()
        self.move(frame.topLeft() - border)
        self.show()
        self.raise_()
        self.activateWindow()

    def showEvent(self, ev):
        """窗口一出来就上原生外观：深色/浅色标题栏 + Win11 圆角。

        这里必须是 showEvent：HWND 到这一步才真正存在；而且**不能**用无边框+半透明，
        那样 DWM 会跳过弹出/关闭/最小化的原生动画（用户看到的就是"啪一下没了"）。
        """
        super().showEvent(ev)
        if not getattr(self, "_native_styled", False):
            self._native_styled = True
            self.card_delegate.reveal()
            # 预热首帧：字体/样式/绘制路径的首次初始化很贵（实测首次滚动单帧 33ms），
            # 开窗时先把两张视图整块画一遍，用户第一次滚轮就不会撞上这一下。
            QtCore.QTimer.singleShot(150, self._warm_paint)

    def _warm_paint(self):
        if self.pages.detail is not None or not self.isVisible():
            return
        for w in (getattr(self, "table", None), getattr(self, "cards", None)):
            if w is None:
                continue
            try:
                w.viewport().grab()
            except Exception:
                pass

    def _is_dark(self) -> bool:
        """主题是不是深色（和 Tk 侧 is_dark_theme 同一判据：比背景色亮度）。"""
        return _is_dark(self.theme)

    def keyPressEvent(self, ev):
        k = ev.key()
        if self.pages.detail is not None:
            if k == QtCore.Qt.Key_Escape:
                self.pages._escape()
            return
        if k == QtCore.Qt.Key_Escape:
            self.close()
        elif k == QtCore.Qt.Key_Delete:
            self._on_remove()
        elif ev.modifiers() & QtCore.Qt.ControlModifier:
            if k == QtCore.Qt.Key_V:
                # 把资源管理器里 Ctrl+C 复制的文件加进清单。
                # 拖放在 Qt 窗口上做不了（三种接法都实测会偶发崩解释器，见文件头注释）；
                # 粘贴走 QClipboard，纯 Qt API、不碰 Windows 消息层。
                self._paste_files()
            elif k == QtCore.Qt.Key_A:
                self._on_check("all")
            elif k == QtCore.Qt.Key_F:
                self.search.setFocus()
        super().keyPressEvent(ev)

    def _paste_files(self):
        """剪贴板里如果是"复制的文件"，就按添加条目处理（和拖入同一个入口）。"""
        try:
            md = QtWidgets.QApplication.clipboard().mimeData()
            if md is None or not md.hasUrls():
                return
            paths = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
            if paths:
                self._drop_paths(paths)
        except Exception:
            trace_exc("qt_big_view", tr("处理 Ctrl+V 粘贴"))

    def closeEvent(self, ev):
        self._alive = False
        self.pages.setCurrentIndex(0)
        self.pages.finish()
        try:
            self.scroll_progress.stop()     # 别让液太高光在窗口没了以后还排 after
        except Exception:
            pass
        dialogs = list(getattr(self, "_dialogs", []))
        for d in dialogs:
            try:
                d.close()
            except RuntimeError:
                pass
        self._dialogs = []
        self._drop_dialogs(dialogs)
        self._sum_timer.stop()
        self.store.cancel_scan()
        self.set_card_matching(False)
        self._write_back()
        super().closeEvent(ev)


# --------------------------------------------------------------------------- #
# 对外入口
# --------------------------------------------------------------------------- #
def ensure_app(theme: dict = None):
    """确保 QApplication 存在并把字体/调色板设成应用主题。"""
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)      # 子窗口关闭不代表应用退出
    app.setFont(QtGui.QFont("Microsoft YaHei", 9))
    _set_window_icon(app)
    try:
        # 供使用原生双击事件的控件使用。放大查看卡片独立判定。
        app.setDoubleClickInterval(DOUBLE_CLICK_MS)
    except Exception:
        pass
    if theme:
        from ui.qt_palette import apply_palette
        if app.style().objectName().lower() != "fusion":
            app.setStyle("Fusion")
        apply_palette(app, theme)
    return app


def show_big_view(entries, is_mod, source_path, title, theme, online_tags=True, hooks=None,
                  cards=False):
    """创建窗口并显示，返回 QtBigView。"""
    app = ensure_app(theme)
    view = QtBigView(entries, is_mod, source_path, title, theme, online_tags, hooks,
                     cards=cards)
    view.show_centered()
    app.processEvents(QtCore.QEventLoop.AllEvents, 10)
    return view
