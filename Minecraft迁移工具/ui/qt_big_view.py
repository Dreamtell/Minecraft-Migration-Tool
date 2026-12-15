"""放大查看窗口 —— PySide6 试点实现。

为什么试点：圆角、投影、逐帧动画、平滑滚动在 Tk 里都要手工画图和缓存
（card_list.py 里那一堆 rounded_image / _corner_photo 就是为此存在的），
Qt 里是原生能力。

Qt 主界面直接建窗，Tk 主界面通过 --qt-host 子进程建窗。
两种入口都使用 Qt 事件循环，批量 JAR 解析交给独立工作进程。

不依赖 Tk：本文件只通过 hooks 里的 write_back 与主窗口交互。
"""

from __future__ import annotations

import difflib
import importlib.util
import re
import sys
import threading
import time
import webbrowser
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

from core.scanner import (iter_mod_details,                      # noqa: E402
                          guess_tags, split_cn_name,
                          compare_versions, detect_instance_env)
from core.migrator import _is_safe_path                          # noqa: E402
from core.mod_search import (fetch_icon,                                 # noqa: E402
                             fetch_project_latest,
                             fetch_project_latest_curseforge,
                             format_downloads,
                             normalize_online_version, search_modrinth,
                             categories_cn)
# 联网流量：本模块跑在 Qt **子进程**里，请求都发生在这里。
# 显式 import 一次 —— netmeter 被 import 就会起上报线程，否则主界面看不到这边的流量。
try:
    from utils import netmeter  # noqa: F401
except Exception:
    pass
from utils.helpers import (get_icon_path, style_window_hwnd, text_delta,  # noqa: E402
                           trace_exc, trace_line)
# 滚动速度档位表只此一份（Tk 版 SmoothScroller 的 1~5 档），Qt 滚轮缓动直接读它
from utils.helpers import SmoothScroller as _TkSmoothScroller      # noqa: E402
# 界面语言：Qt 侧没法包 Tk 那套，靠"包住会显示文字的 Qt API" + 这里显式的 tr()。
# 中文（默认）时 tr() 原样返回，行为不变；英文时由 ui/qt_host.py 里的 install_qt() 激活。
from utils.i18n import tr, trf                                      # noqa: E402
from ui.qt_win import fit_window                          # noqa: E402
from ui.qt_frame_anim import FrameAnim                     # noqa: E402
# 滚轮缓动的帧节奏：跟随显示器刷新率（本机 4ms），动画期间把系统定时器精度提到 1ms。
# 只 import 模块、不 from ... import frame_ms：测试里要 monkeypatch 它做 12ms/4ms 对照。
from utils import anim                                              # noqa: E402
# 页签：设置窗口那套圆角药丸的 Qt 版（两边长得一样，才是同一套控件）

ROLE_ITEM = QtCore.Qt.UserRole + 1     # 让委托直接拿到 Entry 对象
# 卡片高度对齐 Tk 版：ModCardList 是 ROW_H=64、GAP=6（卡面 58）。这里上下也各留一点
# 外边距（见 CardDelegate.paint 的 rect 内缩），卡面 57px，和 Tk 的 58 基本一致。
# 高度固定才开得齐 uniformItemSizes（不等高的话滚动范围要逐行问 sizeHint）。
CARD_H = 64
CARD_MARGIN = 5
ICON_PX = 44
RADIUS = 9

# 双击判定：不用 Qt 的 doubleClicked，自己看"上一次点击"（见 QtBigView._card_press）。
# 为什么：Qt 的 doubleClicked 只管时间，不管两次落在哪儿 —— 快速点两张不同的卡片、
# 或者在同一张卡上差半张卡的位置，都会当成双击弹出详情（用户报"双击过于敏感"）。
# Tk 版是先认出条目、再由系统判双击，这里按同一口径手写：
# 同一条目 + 间隔不超过 QApplication.doubleClickInterval() + 落点位移 < 6px。
# DOUBLE_CLICK_MS 仍是应用级的双击间隔（ensure_app 里统一设），也是双击后
# 吃掉紧随那次 clicked 的等待时长。
DOUBLE_CLICK_MS = 175
DOUBLE_CLICK_SLOP = 6       # 两次点击的位移阈值（px），超过就不算同一次双击


# ---- 关于拖入：Qt 窗口上做不了（三种接法都实测会偶发崩解释器） ----
# 1) Qt 自带的 OLE 拖放（setAcceptDrops + dragEnterEvent/dropEvent）：一拖就崩
#    （Fatal Python error: PyEval_RestoreThread ... GIL is released）。
# 2) QWidget.nativeEvent + WM_DROPFILES：连跑 6 次崩 3 次。
# 3) QAbstractNativeEventFilter + WM_DROPFILES：连跑 8 次崩 6 次。
# 共同病根：这些回调都是 Windows 消息层**直接**调进 Python，绕过了 Tk 的 after 泵 ——
# 而这个进程里 Qt 的所有回调本来都靠那个泵在 Tk 主线程里派发。
# 所以 Qt 窗口改成「Ctrl+V 粘贴文件」（纯 QClipboard API，不碰消息层，见 keyPressEvent），
# 拖入继续由 Tk 侧提供：主界面三个清单区、Tk 版放大窗口。

# 加载器 / 环境标签配色（与 card_list.TAG_COLORS 保持同一套观感）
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


# --------------------------------------------------------------------------- #
# 颜色工具
# --------------------------------------------------------------------------- #
def _rgb(color) -> tuple:
    c = QtGui.QColor(color)
    return c.red(), c.green(), c.blue()


def _hex(rgb) -> str:
    r, g, b = (max(0, min(255, int(v))) for v in rgb)
    return "#%02x%02x%02x" % (r, g, b)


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

    def _on_scanned(self, cancel, batch):
        if cancel.is_set():
            return
        for item, meta, complete in batch:
            item.apply(meta, complete)
            if complete:
                self._pending.discard(id(item))
            self._dirty.add(id(item))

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
        需要一眼看到的给原色：勾选蓝、缺失红、新加橙。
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
            if it.checked:
                出.append(选)
            elif it.status == "❌ 缺失" or it.failed:
                出.append(缺)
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
    """一条自己画的"不确定进度"细条。

    为什么不用 QProgressBar(range 0,0)：Fusion 风格的不确定态是**按固定步进**在跳
    （约 10 步/秒），看着就是一格一格挪。这里用 QTimer 16ms + 真实经过时间算位置，
    60fps 连续平移，块宽 28%、一趟 1.1 秒、走到右端从左边接上。
    """

    def __init__(self, color="#ff9800", height=4, parent=None):
        super().__init__(parent)
        self._color = QtGui.QColor(color)
        self._h = height
        self.setFixedHeight(height)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self._t0 = time.perf_counter()
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(self._帧毫秒())
        self._timer.timeout.connect(self._tick)
        self._paints = 0

    @staticmethod
    def _帧毫秒():
        """按显示器刷新率给间隔（写死 16ms 在 144Hz 上大概是 62fps，比桌面其它动画慢一半）。"""
        try:
            from PySide6 import QtGui as _QG
            屏 = _QG.QGuiApplication.primaryScreen()
            率 = float(屏.refreshRate()) if 屏 is not None else 0.0
            if 率 >= 30:
                return max(1, int(round(1000.0 / 率)))
        except Exception:
            pass
        return 16

    def start(self):
        # 每次开始重新问一次：窗口被拖到另一块刷新率不同的屏上也能跟上
        try:
            self._timer.setInterval(self._帧毫秒())
        except Exception:
            pass
        self._t0 = time.perf_counter()
        self._timer.start()

    def stop(self):
        self._timer.stop()

    def shown(self):
        return self._timer.isActive()

    def _tick(self):
        if not self.isVisible():
            return
        self.update()

    def paintEvent(self, _ev):
        self._paints += 1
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
        周期 = 1.1
        相位 = ((time.perf_counter() - self._t0) % 周期) / 周期
        左 = -块宽 + 相位 * (w + 块宽)
        矩形 = QtCore.QRectF(左, 0, 块宽, h)
        p.setBrush(self._color)
        p.drawRoundedRect(矩形, 半径, 半径)
        p.end()


class AnimButton(QtWidgets.QPushButton):
    """自绘渐变按钮：悬停会浮起来 + 扫过一道光，按下会沉下去、松手弹回来。

    QSS 的 `:hover` 是瞬变、没有惯性，这里用三个 FrameAnim（跟随刷新率）驱动自绘：
    - _a  悬停进度：190ms OutBack（末端带过冲，就是"灵动"的来源）
    - _sweep 扫光：进悬停时从左到右扫一次（320ms），只在自绘里画一条渐变亮带
    - _press 按下：80ms 沉下去，松开 200ms OutBack 弹回来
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
        self._a.setDuration(190)
        self._a.setEasingCurve(QtCore.QEasingCurve.OutBack)
        self._a.valueChanged.connect(self._on_val)
        self._sw = FrameAnim(self)
        self._sw.setDuration(340)
        self._sw.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        self._sw.valueChanged.connect(self._on_sweep)
        self._sw.finished.connect(self._sweep_done)
        self._pa = FrameAnim(self)
        self._pa.setDuration(90)
        self._pa.valueChanged.connect(self._on_press)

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

    def _animate(self, anim, target, duration=None, curve=None):
        if duration is not None:
            anim.setDuration(duration)
        if curve is not None:
            anim.setEasingCurve(curve)
        cur = anim.currentValue()
        anim.stop()
        anim.setStartValue(0.0 if cur is None else float(cur))
        anim.setEndValue(float(target))
        anim.start()

    def enterEvent(self, ev):
        if self.isEnabled():
            self._animate(self._a, 1.0)
            self._animate(self._sw, 1.0)          # 扫光每次进入都重来一遍
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self._animate(self._a, 0.0, 150, QtCore.QEasingCurve.OutCubic)
        super().leaveEvent(ev)

    def mousePressEvent(self, ev):
        self._animate(self._pa, 1.0)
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
        lift = -1.6 * min(1.0, max(0.0, t)) * (1.0 - press * 0.5) + 1.4 * press
        r = QtCore.QRectF(1.5, 2.0 + lift, self.width() - 3, self.height() - 4)
        if not self.isEnabled():
            if getattr(self, "_soft_disable", False):
                # "搜索中"这种临时禁用：保持品牌色，只压暗，不要变成系统灰
                bg = (self.theme or {}).get("bg", "#2e2e2e")
                c1 = _mix(self.c1, bg, 0.55)
                c2 = _mix(self.c2, bg, 0.55)
                fg = _mix("#ffffff", bg, 0.30)
            else:
                c1, c2, fg = "#9e9e9e", "#bdbdbd", "#f0f0f0"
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
        if self.isEnabled():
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
            x = r.left() - r.width() * 1.1 + self._sweep * (r.width() * 2.2)
            band = QtGui.QLinearGradient(x, r.top(), x + r.width() * 0.55, r.bottom())
            band.setColorAt(0.0, _qcolor("#ffffff", 0))
            band.setColorAt(0.5, _qcolor("#ffffff", 44))
            band.setColorAt(1.0, _qcolor("#ffffff", 0))
            p.setBrush(QtGui.QBrush(band))
            p.drawRect(r)
            p.setClipping(False)
        p.setPen(QtGui.QColor(fg))
        p.setFont(self.font())
        p.drawText(r, QtCore.Qt.AlignCenter, self.text())
        p.end()


# --------------------------------------------------------------------------- #
# 表格视图
# --------------------------------------------------------------------------- #
_COLS = (("status", tr("🔵 状态"), 88), ("name", tr("📄 文件名"), 220), ("path", tr("📁 完整路径"), 320),
         ("type", tr("🧩 类型"), 92), ("modid", "🆔 Mod ID", 150), ("version", tr("🔖 版本"), 110),
         ("size", tr("💾 大小KB"), 84))
_COLS_CFG = (("status", tr("🔵 状态"), 88), ("name", tr("📄 名称"), 220),
             ("path", tr("📁 相对路径/完整路径"), 380), ("type", tr("🏷️ 类型"), 100))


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
            return self.cols[section][1]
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


# 滚轮动画定时器的类型。实测（大视图连续滚 1.4s，真 app.exec()，本机 240Hz）：
#   CoarseTimer  381 帧 244fps  p50 4.01  p90 5.00  max 9.16ms
#   PreciseTimer 378 帧 244fps  p50 4.01  p90 4.97  max 9.31ms
# 结论：4ms 两种类型都排得出来 —— Qt 在 Windows 上不吃 GetMessage 那 15.6ms 粒度
# （和 Tk 的 after 完全不同，见 utils/anim.py），所以"4ms 排不出来"这条不用 Precise 也能过。
# 选 Precise 只是不想让 CoarseTimer 那 5% 容差/整数对齐在大视图"边滚边重绘"时冒出来。
SW_TIMER_TYPE = QtCore.Qt.PreciseTimer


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
    """Qt 主窗口与独立 Qt 宿主共用的滚轮缓动。由控件自己的 QTimer 驱动。

    Qt 的 `ScrollPerPixel` 只指定滚动单位，滚轮本身还是一次跳到位。

    帧间隔跟随显示器刷新率，位移按实际时间算。每格用三次 Hermite 曲线滑到目标，
    连滚时沿用当前速度，不会每格都重新急冲、减速；触控板像素事件仍然直接跟手。

    **定时器精度**：动画期间 `anim.hold()` 把系统定时器精度提到 1ms，走完/让位/隐藏/
    销毁就 `anim.release()`（引用计数在 anim 里；`_PrecHold` 保证一次动画只 hold
    一次，绝不是每帧一进一出）。
    """
    WHEEL_DURATION_S = 0.112   # 默认档单格约 7 帧 @ 60Hz，连滚从最后一次输入算收尾
    WHEEL_MAX_DT_S = 0.024     # 重绘偶尔阻塞时不在一帧里补完所有积压的时间
    WHEEL_SNAP_PX = 0.6        # 离目标不足这么多像素就吸附收工
    # 手感速度旋钮（同 Tk 版 SmoothScroller.GLIDE_SCALE）：1.0 = 原速，>1 滑得更久更慢。
    # 由设置里的 scroll_speed 档位决定；整个进程共用一份，所以只在 _SmoothWheel 上改。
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
        _SmoothWheel.GLIDE_SCALE = _TkSmoothScroller._SPEED_SCALES[n - 1]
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
            return
        if (self._sw_active and self._sw_target < self._sw_cur
                and value == bar.maximum() > self._sw_maximum):
            return  # 刚开始向上翻就有新日志跟尾：保留用户正在看的内容
        self._sw_cancel()

    def tick_scroll(self, now=None) -> bool:
        """推进一步。返回是否还在动（用于省 CPU）。"""
        if not getattr(self, "_sw_active", False):
            return False
        now = time.perf_counter() if now is None else now
        dt = min(self.WHEEL_MAX_DT_S, now - self._sw_last)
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
        """滚轮动画**自驱动**：收到滚轮就起一个跟随刷新率的 QTimer，走完自己停。

        间隔每次启动都重新问 `anim.frame_ms(self.window())`：窗口被拖到另一块屏就不一样了。
        ⚠ 必须传顶层窗口 `self.window()` 而不是 `self`：`anim.frame_ms` 内部会调 `winId()`，
        对子控件调 `winId()` 会把控件强制升级成 Windows 原生 HWND（`WA_NativeWindow`），
        破坏 Qt 轻量合成与透明叠加，并显著拉低滚动重绘帧率。
        """
        timer = getattr(self, "_sw_timer", None)
        if timer is None:
            timer = QtCore.QTimer(self)
            timer.setTimerType(SW_TIMER_TYPE)
            timer.timeout.connect(self._sw_step)
            self._sw_timer = timer
        win = self.window() if hasattr(self, "window") else self
        ms = anim.frame_ms(win)           # 本机 4ms（240Hz -> 约 228fps）
        if timer.interval() != ms:
            timer.setInterval(ms)
        self._sw_hold()                   # 只有动画期间才占高精度定时器
        if not timer.isActive():
            timer.start()

    def _sw_step(self):
        if not self.isVisible():          # 窗口已经藏了：动画没人看，收掉并还精度
            self._sw_cancel()
            return
        self.tick_scroll()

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
        target = max(float(bar.minimum()), min(float(bar.maximum()), self._sw_target + delta))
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
        # 反向时立即消掉旧速度；新目标很近时限斜率，保证曲线单调、不过冲。
        left = target - self._sw_cur
        if self._sw_velocity * left <= 0:
            self._sw_velocity = 0.0
        elif abs(self._sw_velocity) * self._sw_remaining > 3 * abs(left):
            self._sw_velocity = 3 * left / self._sw_remaining
        if not self._sw_active:
            self._sw_active = True
            self._sw_maximum = bar.maximum()
            self._sw_last = time.perf_counter()
            self._sw_ensure_timer()               # 连滚只改目标，不重启时钟和定时器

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


class SmoothTable(_SmoothWheel, QtWidgets.QTableView):
    def wheel_px(self) -> float:
        try:
            return max(18, self.verticalHeader().defaultSectionSize()) * 3.0
        except Exception:
            return 78.0


class SmoothCards(_SmoothWheel, QtWidgets.QListView):
    def wheel_px(self) -> float:
        return float(CARD_H)      # 一格滚一张卡（Tk 版卡片列表也是这么定的）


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
        if index.isValid() and role == ROLE_ITEM:
            return self.store.at(index.row())
        return None


class ScrollProgress(QtWidgets.QWidget):
    """列表上方那条细进度条：**从左往右填充**，填到哪儿就是看到哪儿（到底 100%）。

    填充段是"液态"的 —— 一道柔光会沿着它循环流过，观感和锁屏遮罩那条流动红边同源
    （暗→亮→暗 + 每帧平移）：那边是手工拼渐变瓦片，这边直接用 `QLinearGradient` 画。
    逐帧由 **Tk 的 after** 驱动（和窗口里别的动画一样在那个泵里跑，不用 QTimer）：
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
        """把 Tk 的 after / after_cancel 交进来（拿不到就退化成不流动的静态条）。"""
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
        self._colors = list(colors or [])
        self.update()

    def set_viewport(self, first, last):
        self._v0 = max(0.0, min(1.0, float(first)))
        self._v1 = max(self._v0, min(1.0, float(last)))
        self.update()

    def set_theme(self, theme):
        self.theme = dict(theme)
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

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        th = self.theme
        高 = r.height()
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(th.get("entry_bg", "#e8e8e8")))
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
                画色表 = [self._color_of(x) for x in self._colors]
                上 = max(0, int(r.top()))
                下 = min(self.height(), int(r.top() + 高) + 1)
                for y in range(上, 下):
                    i = int((y + 0.5 - r.top()) / 每行)
                    if not (0 <= i < n):
                        continue
                    画色 = 画色表[i]
                    if 画色 is None:
                        continue
                    p.setBrush(画色)
                    p.drawRect(QtCore.QRectF(r.left() + 1.0, float(y),
                                             r.width() - 2.0, 1.0))
        # ---- 视口框：现在看得见的那一段 ----
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)      # 上面可能为了平口关掉了
        基色 = QtGui.QColor(th.get("card_sel_bar", "#2f7fd1"))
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
    """自绘卡片：圆角 + 伪阴影 + 选中蓝底 + 左侧高亮条 + 悬停操作图标。"""
    ACTIONS = (("info", "ℹ️"), ("reveal", "📂"), ("remove", "🗑"))
    ACTION_W = 26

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
        self.hover_row = -1
        self.hover_action = None
        self._pix = {}
        # 字号对齐 Tk 卡片（ui/card_list.py：标题 11pt 粗，副标题/描述/chip 都是 9pt）
        self._f_title = QtGui.QFont("Microsoft YaHei", 11)
        self._f_title.setBold(True)
        self._f_small = QtGui.QFont("Microsoft YaHei", 9)
        self._f_tiny = QtGui.QFont("Microsoft YaHei", 9)
        self._f_icon = QtGui.QFont("Microsoft YaHei", 10)

    def sizeHint(self, option, index):
        return QtCore.QSize(200, CARD_H)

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
        pm = pm.scaled(ICON_PX, ICON_PX, QtCore.Qt.KeepAspectRatio,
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
        """第二行最左边那个状态 chip：文字 + 底色（Tk 卡片的同款）。

        Tk 里状态是"✅ 存在 / ❌ 缺失"（文字 chip，底 #2e7d32 / #c62828、白字、
        高 17、圆角 8），差异窗口是"新增/更新/目标独有"（配色见 card_list.TAG_COLORS）。
        这里同样按原文查色、显示时才翻；查不到再退到 store 的状态色钩子。
        返回 (文字, 底色, 字色)；文字为空表示这张卡不画状态 chip（搜索列表的空状态）。
        """
        raw = str(getattr(it, "status", "") or "").strip()
        if raw in ("", "…"):
            # 放大查看刚建表时状态是"…"，Tk 把它显示成灰色的"检测中"；
            # 搜索列表的空状态则根本不画 chip
            if raw == "…":
                return tr("检测中"), "#546e7a", "#ffffff"
            return "", "", ""
        label = raw.replace("✅", "").replace("❌", "").strip()
        hit = {"存在": ("#2e7d32", "#ffffff"),
               "缺失": ("#c62828", "#ffffff")}.get(label)
        if hit is None:
            hit = TAG_COLORS.get(raw) or TAG_COLORS.get(label)
        if hit is None:
            hit = (self._status_color(it), "#ffffff")
        return tr(label), hit[0], hit[1]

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

    def _fallback_icon(self):
        """没图标时画的兜底方块：模组是 M，config 清单是 C。

        （config 里那些是配置文件/文件夹，"M" 会让人以为是模组）
        """
        letter = "M" if self.store.is_mod else "C"
        key = ("fb", letter)
        hit = self._pix.get(key)
        if hit is not None:
            return hit
        pm = QtGui.QPixmap(ICON_PX, ICON_PX)
        pm.fill(QtCore.Qt.transparent)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(self.theme.get("muted_fg", "#7a7a7a")))
        p.drawRoundedRect(0, 0, ICON_PX, ICON_PX, 8, 8)
        p.setPen(QtGui.QColor("#ffffff"))
        f = QtGui.QFont("Microsoft YaHei", 14)
        f.setBold(True)
        p.setFont(f)
        p.drawText(pm.rect(), QtCore.Qt.AlignCenter, letter)
        p.end()
        # 和图标的缓存放一起（换主题时 _pix.clear() 会把兜底图一起丢掉重画）
        self._pix[key] = pm
        self._fb = pm
        return pm

    def paint(self, painter, option, index):
        it = index.data(ROLE_ITEM)
        if it is None:
            return
        th = self.theme
        row = index.row()
        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        rect = QtCore.QRectF(option.rect).adjusted(CARD_MARGIN, CARD_MARGIN // 2 + 1,
                                                   -CARD_MARGIN, -CARD_MARGIN // 2 - 1)
        sel = float(it.sel_t or 0.0)
        # 进场/退场：半透明 + 从左边滑进来（pop_t 到 1 时这两步都是零成本）
        pop = float(getattr(it, "pop_t", 1.0) or 1.0)
        if pop < 0.999:
            painter.setOpacity(0.10 + 0.90 * pop)
            painter.translate(-(1.0 - pop) * 16, 0)
        hovered = (row == self.hover_row)
        card_bg = th.get("entry_bg", "#f7f7f7")
        fill = card_bg
        if hovered:
            fill = _mix(card_bg, th.get("hover_bg", "#eef3f8"), 0.75)
        if sel > 0.0:
            fill = _mix(fill, th.get("card_sel_bg", "#d4e6f8"), sel)
        # 伪阴影：3 层递减 alpha，比 QGraphicsDropShadowEffect 便宜得多（每帧少一次模糊）
        if hovered or sel > 0.0:
            painter.setPen(QtCore.Qt.NoPen)
            for i, (dy, a) in enumerate(((3, 26), (2, 34), (1, 44))):
                painter.setBrush(_qcolor("#000000", int(a * max(sel, 0.45 if hovered else 0))))
                painter.drawRoundedRect(rect.adjusted(-1 + i, dy, 1 - i, dy), RADIUS, RADIUS)
        painter.setPen(QtGui.QPen(QtGui.QColor(_mix(fill, "#000000", 0.10)), 1))
        painter.setBrush(QtGui.QColor(fill))
        painter.drawRoundedRect(rect, RADIUS, RADIUS)
        # 左侧高亮条：选中时"长出来"
        if sel > 0.01:
            bar = QtCore.QRectF(rect.left() + 1, rect.top() + 5 + (1 - sel) * 8, 3.5,
                                (rect.height() - 10) * sel)
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(QtGui.QColor(th.get("card_sel_bar", "#2f7fd1")))
            painter.drawRoundedRect(bar, 1.7, 1.7)

        fg = QtGui.QColor(th.get("card_sel_fg" if sel > 0.5 else "fg", "#222222"))
        if it.failed and sel <= 0.5:
            fg = QtGui.QColor(_fail_red(th))       # 出错条目：卡片标题也标红
        muted = QtGui.QColor(th.get("card_sel_fg" if sel > 0.5 else "muted_fg", "#777777"))

        # ---- 图标 ----
        # 状态不再用圆点：Tk 卡片是第二行最左边的文字 chip（见下），这里只画图标
        ix = rect.left() + 14
        iy = rect.center().y() - ICON_PX / 2
        pm = (self._icon(it) if self.store.is_mod else self._config_icon(it)) \
            or self._fallback_icon()
        # config 图标是 2 倍尺寸画好的，缩到 ICON_PX 要平滑采样，否则角标字和描边发糙
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        painter.drawPixmap(QtCore.QRectF(ix, iy, ICON_PX, ICON_PX), pm,
                           QtCore.QRectF(pm.rect()))
        tx = ix + ICON_PX + 12
        right_reserved = 8 + len(self.actions) * self.ACTION_W + 8
        tw = rect.right() - tx - right_reserved

        # ---- 第一行：标题（副标题紧跟在它右边，和 Tk 一样同一条线） ----
        # 位置照 Tk 卡片：标题垂直中心在卡面顶部往下 13px（card_list.py 的 y0+16、
        # 卡面从 y0+3 起），所以这里从 +3 起、按字体高度居中。
        painter.setFont(self._f_title)
        painter.setPen(fg)
        title_h = max(16, painter.fontMetrics().height())
        title = self._elide(painter, it.title, tw)
        painter.drawText(QtCore.QRectF(tx, rect.top() + 3, tw, title_h),
                         int(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter), title)
        title_w = painter.fontMetrics().horizontalAdvance(title)
        painter.setFont(self._f_small)
        painter.setPen(muted)
        # 标题/副标题是**数据**（模组自己的名字），但里面可能夹着我们产的占位词
        # （"未知" / "无" 这类）—— 按段过一遍 tr，查不到就原样，模组名不受影响
        sub_parts = [tr(p) for p in (it.subtitle, it.name if it.subtitle != it.name else "")
                     if p]
        sub = " · ".join(dict.fromkeys(sub_parts))
        if it.version and it.version != "?":
            sub = (sub + "  " if sub else "") + "v" + str(it.version)
        sx = tx + title_w + 8
        # 和 Tk 一样：右边至少留 60px 才画副标题，否则挤成一条缝不如不画
        if sub and sx < tx + tw - 60:
            painter.drawText(QtCore.QRectF(sx, rect.top() + 3, tx + tw - sx, title_h),
                             int(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter),
                             self._elide(painter, sub, tx + tw - sx))

        # ---- 第二行：状态 chip（文字）+ 分类 chip + 描述，一条线上 ----
        # Tk：chip 高 17、圆角 8，从卡面顶部往下 29px 起（y0+32）；描述紧跟 chip 后面
        row2_y = rect.top() + 29
        chip_h = 17.0
        painter.setFont(self._f_tiny)
        fm = painter.fontMetrics()
        cx = tx
        chips = []
        status_text, status_bg, status_fg = self._status_chip(it)
        if status_text:
            chips.append((status_text, status_bg, status_fg))
        for tag in it.tags or []:
            # 搜索卡片的状态本身也在 tags 里（"最相似"/"可更新"），别画两遍
            if not tag or str(tag) == str(it.status or ""):
                continue
            # 标签是**数据**（"科技" / "Fabric" 之类，查配色表用的就是原文），
            # 只有画到卡片上这一刻才翻 —— 颜色仍按原文查（见 _tag_color）
            bgc, fgc = _tag_color(str(tag))
            chips.append((tr(str(tag)), bgc, fgc))
        for label, bgc, fgc in chips[:4]:      # Tk 也只画前 4 个
            w = fm.horizontalAdvance(label) + 14
            if cx + w > tx + tw - 120:         # 右边给描述留一段（Tk 同款）
                break
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(QtGui.QColor(bgc))
            painter.drawRoundedRect(QtCore.QRectF(cx, row2_y, w, chip_h), 8, 8)
            painter.setPen(QtGui.QColor(fgc))
            painter.drawText(QtCore.QRectF(cx, row2_y, w, chip_h),
                             int(QtCore.Qt.AlignCenter), label)
            cx += w + 5

        # ---- 描述：跟在 chip 后面，同一行（Tk 也是这么排的） ----
        if it.desc:
            gap = 6 if cx > tx else 0
            dw = tx + tw - cx - gap
            if dw > 20:
                painter.setPen(muted)
                painter.drawText(QtCore.QRectF(cx + gap, row2_y, dw, chip_h),
                                 int(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter),
                                 self._elide(painter, it.desc, dw))

        # ---- 悬停操作图标 ----
        if hovered:
            painter.setFont(self._f_icon)
            for i, (name, glyph) in enumerate(self.actions):
                r = self.action_rect(option.rect, i)
                active = (name == self.hover_action)
                if active:
                    painter.setPen(QtCore.Qt.NoPen)
                    painter.setBrush(QtGui.QColor(_mix(fill, "#000000", 0.12)))
                    painter.drawRoundedRect(QtCore.QRectF(r), 6, 6)
                painter.setPen(fg if active else muted)
                painter.drawText(QtCore.QRectF(r), int(QtCore.Qt.AlignCenter), glyph)
        painter.restore()

    @staticmethod
    def _elide(painter, text, width) -> str:
        return painter.fontMetrics().elidedText(str(text), QtCore.Qt.ElideRight,
                                               max(10, int(width)))


# --------------------------------------------------------------------------- #
# 详情窗口（Qt 版）
# --------------------------------------------------------------------------- #
class DetailDialog(QtWidgets.QDialog):
    """模组详情：两个标签页 —— 「📋 详情」和「🌐 联网搜索」。

    联网搜索以前只在 Tk 版详情窗口里有（`ui/dialogs.show_mod_detail` 那块搜索区），
    Qt 版一直缺，用户切过来之后问"我的联网搜索去哪了"。这里直接复用本模块现成的
    联网搜索面板（`OnlineSearchDialog`）当第二个标签页，逻辑和工具栏那颗
    「🌐 联网搜索」完全一样。
    """

    def __init__(self, it: Entry, theme: dict, on_reveal, parent=None, env=None):
        super().__init__(parent)
        self.theme = theme
        self.env = dict(env or {})
        self.setWindowTitle(tr("模组详情"))
        # 尺寸统一走 ui/qt_win.fit_window：最小 720x520（再小联网搜索页会被挤成一条缝），
        # 打开时 940x700 —— 之前按屏幕 72% 算出来 1120x820，用户嫌太大
        fit_window(self, 720, 520, 940, 700)
        self.setStyleSheet("QDialog{background:%s;} QLabel{color:%s;}"
                           % (theme.get("bg"), theme.get("fg")))
        外层 = QtWidgets.QVBoxLayout(self)
        外层.setContentsMargins(10, 8, 10, 10)
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setDocumentMode(True)
        外层.addWidget(self.tabs)
        页 = QtWidgets.QWidget()
        self.tabs.addTab(页, tr("📋 详情"))
        lay = QtWidgets.QVBoxLayout(页)
        lay.setContentsMargins(8, 10, 8, 6)
        lay.setSpacing(10)
        head = QtWidgets.QHBoxLayout()
        pm = QtGui.QPixmap(it.icon_path) if it.icon_path else QtGui.QPixmap()
        icon = QtWidgets.QLabel()
        icon.setFixedSize(56, 56)
        if not pm.isNull():
            icon.setPixmap(pm.scaled(56, 56, QtCore.Qt.KeepAspectRatio,
                                     QtCore.Qt.SmoothTransformation))
        head.addWidget(icon)
        box = QtWidgets.QVBoxLayout()
        t = QtWidgets.QLabel(it.title)
        f = t.font()
        f.setPointSize(13)
        f.setBold(True)
        t.setFont(f)
        box.addWidget(t)
        sub = QtWidgets.QLabel(it.name)
        sub.setStyleSheet("color:%s" % theme.get("muted_fg"))
        self._sub_lbl = sub
        box.addWidget(sub)
        head.addLayout(box, 1)
        lay.addLayout(head)
        info = QtWidgets.QLabel(
            tr("Mod ID：%s\n版本：%s\n类型：%s\n大小：%s KB\n状态：%s\n路径：%s")
            % (it.modid, it.version, it.type, it.size, tr(it.status), it.path))
        info.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        info.setWordWrap(True)
        lay.addWidget(info)
        if it.tags:
            tag_row = QtWidgets.QHBoxLayout()
            tag_row.addWidget(QtWidgets.QLabel(tr("分类：")))
            for tag in it.tags[:8]:
                lb = QtWidgets.QLabel(str(tag))
                bgc, fgc = _tag_color(str(tag))
                lb.setStyleSheet("background:%s;color:%s;border-radius:7px;padding:1px 8px;"
                                 % (bgc, fgc))
                tag_row.addWidget(lb)
            tag_row.addStretch(1)
            lay.addLayout(tag_row)
        desc = _DescEdit()                # 滚轮缓动;一格约一行(Tk: px_per_notch=22)
        desc.setReadOnly(True)
        desc.setPlainText(it.desc or tr("（该模组未提供描述）"))
        desc.setStyleSheet("QTextEdit{background:%s;color:%s;border:1px solid %s;"
                           "border-radius:8px;padding:6px;}"
                           % (theme.get("entry_bg"), theme.get("fg"),
                              theme.get("muted_fg")))
        self._desc = desc
        lay.addWidget(desc, 1)
        btns = QtWidgets.QHBoxLayout()
        btns.addStretch(1)
        reveal = QtWidgets.QPushButton(tr("📂 打开所在位置"))
        reveal.clicked.connect(lambda: on_reveal(it.path))
        close = QtWidgets.QPushButton(tr("关闭"))
        close.setStyleSheet("QPushButton{background:#e53935;color:#ffffff;border:none;"
                            "border-radius:6px;padding:6px 18px;}"
                            "QPushButton:hover{background:#c62828;}")
        close.clicked.connect(self.accept)
        btns.addWidget(reveal)
        btns.addWidget(close)
        lay.addLayout(btns)
        # ---- 第二个标签页：联网搜索（和工具栏那颗按钮同一套面板） ----
        try:
            panel = OnlineSearchDialog(it.title, guess_query(it), str(it.version or ""),
                                       str(it.modid or ""), theme, self, env=self.env)
            try:
                panel.btn_close.hide()          # 做成标签页就不需要里面那个"关闭"
            except Exception:
                pass
            panel.setAttribute(QtCore.Qt.WA_DeleteOnClose, False)
            self.tabs.addTab(panel, tr("🌐 联网搜索"))
            self._search_panel = panel
        except Exception as e:
            trace_exc(tr("DetailDialog/联网搜索标签"), e)

    def set_theme(self, theme: dict):
        """换主题：本窗和里面的「联网搜索」页一起重刷（主界面切主题时由大视图推过来）。"""
        th = dict(theme or {})
        self.theme = th
        try:
            self.setStyleSheet("QDialog{background:%s;} QLabel{color:%s;}"
                               % (th.get("bg"), th.get("fg")))
        except Exception:
            pass
        try:
            self._sub_lbl.setStyleSheet("color:%s" % th.get("muted_fg"))
        except Exception:
            pass
        try:
            self._desc.setStyleSheet(
                "QTextEdit{background:%s;color:%s;border:1px solid %s;"
                "border-radius:8px;padding:6px;}"
                % (th.get("entry_bg"), th.get("fg"), th.get("muted_fg")))
        except Exception:
            pass
        try:
            self._search_panel.set_theme(th)
        except Exception:
            pass
        try:
            style_window_hwnd(int(self.winId()), _is_dark(th))
        except Exception:
            pass
        try:
            self.update()
        except Exception:
            pass

    def showEvent(self, ev):
        """详情窗也上原生深色标题栏（和 Tk 版详情窗一致）。"""
        super().showEvent(ev)
        if not getattr(self, "_native_styled", False):
            self._native_styled = True
            style_window_hwnd(int(self.winId()), _is_dark(self.theme))


# --------------------------------------------------------------------------- #
# 联网搜索（Modrinth + CurseForge）—— 和 Tk 版详情窗口同一套打分/置顶逻辑
# --------------------------------------------------------------------------- #
def _norm(s) -> str:
    """归一化：小写、去括号内容、非字母数字合并为空格，便于相似度比较。"""
    s = (str(s) or "").lower().strip()
    s = re.sub(r"[\(\[].*?[\)\]]", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return s.strip()


def match_score(r: dict, modid: str, name: str) -> int:
    """给小候选打分：slug 与本地 modid 完全相同 100 分，名称相同 90 分，其余按文本相似度。"""
    mid, nm = _norm(modid), _norm(name)
    slug, title = _norm(r.get("slug")), _norm(r.get("title"))
    if mid and slug == mid:
        return 100
    if nm and slug == nm:
        return 90

    def ratio(a, b):
        if not a or not b:
            return 0.0
        return difflib.SequenceMatcher(None, a, b).ratio()

    best = 0.0
    if mid:
        best = max(best, ratio(slug, mid), ratio(title, mid))
    if nm:
        best = max(best, ratio(slug, nm), ratio(title, nm))
    return int(best * 70)


def guess_query(it: Entry) -> str:
    """给一条清单条目猜联网搜索词：优先模组自己的名字 / Mod ID，其次文件名去掉版本号。"""
    for cand in (getattr(it, "disp", ""), getattr(it, "modid", "")):
        cand = str(cand or "").strip()
        if cand and cand != "?":
            return cand
    stem = Path(it.name).stem
    base = re.sub(r"[-_ ]?v?\d[\w.\-+]*$", "", stem).strip("-_ ")   # 粗略剥掉版本尾巴
    # 剥完常剩一个残尾：iris-mc1.20.1-1.6.5 → "iris-mc"、AppleSkin-mc… → "AppleSkin-mc"。
    # 顺手也把结尾的加载器去掉（sodium-fabric → sodium）：它只会缩小命中面。
    base = re.sub(r"[-_ .]+(?:mc|fabric|forge|neoforge|quilt|beta|alpha|release)$",
                  "", base, flags=re.I)
    return base or stem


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
    results = QtCore.Signal(object, str, str)      # 结果列表, modid, 名称（用于打分）
    error = QtCore.Signal(str)
    info = QtCore.Signal(str)                      # 非致命的提示（某个源没查成）
    version = QtCore.Signal(int, str, str, str)    # 行号, 最新版本, 下载链接, 状态


class _SearchTask(QtCore.QRunnable):
    def __init__(self, query: str, limit: int, signals: _SearchSignals, modid="", name="",
                 mc_version="", loader=""):
        super().__init__()
        self.query, self.limit = query, limit
        self.signals = signals
        self.modid, self.name = modid, name
        self.mc_version, self.loader = mc_version, loader
        self.setAutoDelete(True)

    def run(self):                                  # 工作线程：只做网络，不碰界面
        res = []
        错误 = []
        # 先搜 Modrinth（不需要 Key）
        try:
            res.extend(search_modrinth(self.query, limit=self.limit,
                                       mc_version=self.mc_version, loader=self.loader))
        except Exception as e:
            错误.append("Modrinth：%s" % e)
        # 再搜 CurseForge（配了 Key 才搜；没 Key 记一条提示，让用户知道为什么少了半边）
        try:
            from utils import secrets
            if secrets.get_key():
                from core.mod_search import search_curseforge
                res.extend(search_curseforge(self.query, limit=self.limit,
                                             mc_version=self.mc_version,
                                             loader=self.loader))
            else:
                错误.append("CurseForge：没配置 API Key（可在设置里填）")
        except Exception as e:
            错误.append("CurseForge：%s" % e)
        if not res:
            self.signals.error.emit("；".join(错误) or "没搜到结果")
            return
        try:
            self.signals.results.emit(res, self.modid, self.name)
        except RuntimeError:
            pass
        # 部分来源失败时补一条提示（结果已经发出去了，不打断展示）
        if 错误:
            try:
                self.signals.info.emit("⚠ " + "；".join(错误))
            except Exception:
                pass


class _VersionTask(QtCore.QRunnable):
    def __init__(self, row: int, project_id: str, signals: _SearchSignals,
                 mc_version="", loader="", source=None, slug="", website=""):
        super().__init__()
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
            self.signals.version.emit(self.row, d.get("latest_version", ""),
                                      d.get("download_url", ""),
                                      d.get("status", "ok"))
        except RuntimeError:
            pass


class SearchModel(QtCore.QAbstractTableModel):
    """搜索结果表：0 列是名称，最相似项置顶并标绿；本地版本不一致的标黄（可更新）。"""
    COLS = (("name", tr("📄 名称"), 225), ("source", tr("🏷️ 来源"), 100),
            ("author", tr("👤 作者"), 105),
            ("downloads", tr("⬇️ 下载量"), 90), ("version", tr("🔖 最新版本"), 215),
            ("slug", tr("🆔 项目ID"), 115))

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
        scored = [(match_score(r, modid, name), i, r) for i, r in enumerate(results)]
        scored.sort(key=lambda t: (-t[0], t[1]))
        self.rows = []
        best = scored[0][0] if scored else 0
        # 每个来源各挑一条最相似的（阈值和 Tk 版一致）。
        # 只标全局第一名的话，Modrinth 那条一旦命中，CurseForge 里**一模一样**的
        # 那个项目就永远拿不到 ★（用户报的：「curseforge 平台也要筛出最相似一项」）。
        各源最优 = {}
        for pos, (score, _i, r) in enumerate(scored):
            if score >= 20:
                各源最优.setdefault(str(r.get("source") or "modrinth"), pos)
        标记位 = set(各源最优.values())
        for pos, (score, _i, r) in enumerate(scored):
            r = dict(r)
            r["score"] = score
            r["is_match"] = pos in 标记位
            self.rows.append(r)
        self.endResetModel()

    def apply_version(self, row: int, vnum: str, url: str, status: str = "ok"):
        if not (0 <= row < len(self.rows)):
            return
        r = self.rows[row]
        r["latest_version"], r["download_url"] = vnum, url
        r["ver_status"] = status
        r["updatable"] = self._is_updatable(vnum)
        idx = self.index(row, 0)
        self.dataChanged.emit(idx, self.index(row, self.columnCount() - 1))

    def _is_updatable(self, vnum: str) -> bool:
        """线上版本是不是比本地新（不是"字符串不一样"）。

        Modrinth 的 version_number 带 MC 版本和加载器（`mc1.20.1-0.5.13-fabric`），
        本地 jar 里只有 `0.5.13`。直接比字符串永远不相等 —— 过滤一开，每行都会标
        "⬆ 可更新"，这个标记就等于废了。所以先归一化再按版本号比大小；
        比不出大小时退回"字符串不等"，宁可多说一句也不漏掉真的更新。
        """
        local = str(self.local_version or "").strip()
        if not vnum or not local:
            return False
        a, b = normalize_online_version(vnum), normalize_online_version(local)
        c = compare_versions(a, b)
        return (c == 1) if c is not None else (a != b)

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
            return self.COLS[section][1]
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
                return ("★ " + r.get("title", "")) if r.get("is_match") else r.get("title", "")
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
                行.append(tr("版本信息没取到（网络或接口失败），可在外面手动打开项目页看"))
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
            if r.get("updatable") and not r.get("is_match"):
                return QtGui.QColor(th.get("warn_fg", "#e65100"))
        return None


class SearchCardItem:
    """把一行搜索结果包装成 CardDelegate 认得的形状（委托读的是属性，不是字典）。

    卡片委托要的字段：title / subtitle / name / version / desc / tags / status /
    icon_path / checked / failed / sel_t / pop_t。搜索结果没有本地图标，
    icon_path 留空就行（委托会画那个"M"兜底方块）。
    """

    def __init__(self, r: dict, theme: dict):
        self.sel_t = 0.0            # 选中进度（卡片委托用它画选中蓝底 + 左侧竖条）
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
        self.subtitle = "%s · ⬇%s" % (r.get("author") or "?",
                                      format_downloads(r.get("downloads") or 0))
        v = str(r.get("latest_version") or "")
        self.version = normalize_online_version(v) if v else ""
        self.status = (tr("最相似") if r.get("is_match")
                       else (tr("可更新") if r.get("updatable") else ""))
        # Modrinth 的 categories 里混着加载器和分类：加载器单独拿出来（Fabric/NeoForge…），
        # 其余走中文分类映射。卡片上"这个项目支持哪些加载器"是最该一眼看到的信息。
        slugs = list(r.get("categories") or [])
        # 平台来源排第一：卡片上原本只有加载器/分类 chip，看不出这条是
        # Modrinth 还是 CurseForge（表格有「来源」列，卡片没有）
        源 = "CurseForge" if str(r.get("source") or "").lower() == "curseforge" else "Modrinth"
        标签 = [源]
        标签 += ([self.status] if self.status else [])
        标签 += [_loader_label(s) for s in slugs if str(s).lower() in _LOADER_LABELS]
        标签 += categories_cn(slugs)
        self.tags = list(dict.fromkeys(t for t in 标签 if t))[:6]
        self.theme = theme
        return self

    def dot_color(self, theme: dict) -> str:
        """左边那个状态圆点的颜色。"""
        if self.status == "最相似":
            return theme.get("card_sel_bar", "#2f7fd1")
        if self.status == "可更新":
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
        """状态圆点色（CardDelegate 的钩子）：最相似=蓝、可更新=橙、其余灰。"""
        return item.dot_color(self.theme)

    def touch(self, row):
        """某一行的数据变了（版本回来了）：同步内容并只重画那一张卡。"""
        if 0 <= row < len(self.items):
            self.items[row].sync(self.model.rows[row], self.theme)
            self.row_data.emit(row)


class OnlineSearchDialog(QtWidgets.QDialog):
    """联网搜索窗口（非模态）：搜 Modrinth、最相似置顶、双击打开项目页。

    非模态是硬要求：本窗口的 Qt 事件由 Tk 的 after 泵推着跑，一旦 exec() 开嵌套事件循环，
    Tk 主界面会整块冻住（详情窗踩过这个坑，实测 549ms 里 Tk 心跳 0 次）。
    """

    def __init__(self, title: str, query: str, local_version: str, modid: str,
                 theme: dict, parent=None, env=None):
        super().__init__(parent)
        self.theme = dict(theme)
        self.modid = modid
        # env = {"mc": "1.20.1", "loader": "fabric", "src": "…"}，来自实例环境探测；
        # 没有就不过滤（认不出来宁可不猜，猜错会把本该搜到的模组挡掉）
        self.env = dict(env or {})
        self._widen_note = ""       # "自动放宽过滤"的说明，下一次结果里带出来
        self._widen_tried = False   # 同一次搜索只自动放宽一次，别来回弹
        self.setWindowTitle(tr("联网搜索 - %s") % title)
        self.resize(880, 520)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
        self._signals = _SearchSignals()
        self._signals.results.connect(self._on_results)
        self._signals.error.connect(self._on_error)
        self._signals.info.connect(lambda m: self.status.setText(m))
        self._signals.version.connect(self._on_version)
        # 图标任务是"每条结果各抓一次"，用单独的信号对象，别和搜索/版本混在一起
        self._icon_signals = _IconSignals(self)
        self._icon_signals.done.connect(self._on_icon)
        self._build(title, query, local_version)

    # ---------------- UI ----------------
    def _build(self, title, query, local_version):
        th = self.theme
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)

        head = QtWidgets.QLabel(tr("🌐 联网搜索"))
        f = head.font()
        f.setPointSize(14)
        f.setBold(True)
        head.setFont(f)
        head.setStyleSheet("color:%s; background:transparent;" % th.get("fg"))
        self.head = head
        lay.addWidget(head)
        # 副标题：原来那行「联网搜索（Modrinth + CurseForge）· 模组名」又长又挤，
        # 12 号字里塞了三件事；拆成"标题说干什么、副标题说搜的是谁"。
        self.sub = QtWidgets.QLabel(tr("Modrinth + CurseForge · 正在搜：%s") % title)
        self.sub.setStyleSheet("color:%s; background:transparent;" % th.get("muted_fg"))
        lay.addWidget(self.sub)

        row = QtWidgets.QHBoxLayout()
        row.setSpacing(8)
        self.entry = QtWidgets.QLineEdit(query)
        # 占位文字直接顶替原来那个"搜索词:"标签 —— 少一个控件，输入框还能宽 60 像素
        self.entry.setPlaceholderText(tr("搜模组名、Mod ID，或者 jar 文件名"))
        self.entry.setFixedHeight(34)
        self.entry.setClearButtonEnabled(True)
        self.entry.setMinimumWidth(320)
        self.entry.setStyleSheet(_entry_qss(th))
        self.btn = AnimButton(tr("🔍 联网搜索"), "#00bcd4", "#0097a7", th)
        self.btn.setFixedWidth(132)
        self.btn.setFixedHeight(34)
        row.addWidget(self.entry, 1)
        row.addWidget(self.btn)
        lay.addLayout(row)

        self._build_filter_row(lay, th)

        self.status = QtWidgets.QLabel("回车或点「联网搜索」开始；最相似的会置顶并标 ★。"
                                       "双击一行打开项目主页。")
        self.status.setStyleSheet("color:%s;" % th.get("muted_fg"))
        lay.addWidget(self.status)

        # 搜索中的"动画"：状态行下面一条 3px 的不确定进度条（QProgressBar 自己会走），
        # 外加状态行开头的转圈字符。以前是用一块橙色大字盖在结果区正中，
        # 二次搜索时会糊在列表上 —— 现在搜索期间列表照常可见、也能继续滚。
        # 自己画的细条（QProgressBar 的不确定态是 10 步/秒地跳，看着帧数很低）
        self.search_bar = BusyBar("#ff9800", 4)
        lay.addWidget(self.search_bar)

        self._spin_frames = "◐◓◑◒"
        self._spin_i = 0
        self._spin_text = ""
        self._spin_timer = QtCore.QTimer(self)
        self._spin_timer.setInterval(100)
        self._spin_timer.timeout.connect(self._转一圈)

        # 联网搜索只保留卡片视图（表格那套已经删掉）：以前这里有一对
        # 「表格 / 卡片」药丸，用户觉得表格那列数据没卡片直观，只留卡片。
        self.model = SearchModel(th, local_version, self)
        self.table = SmoothTable()
        self.table.setModel(self.model)
        self.table.setShowGrid(False)
        self.table.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.table.setFocusPolicy(QtCore.Qt.NoFocus)
        # 以前这里是 NoSelection（照抄放大查看的表格）：点一行**一点反馈都没有**，
        # 用户以为"这个列表根本选不了"，也就不知道右边那几个按钮拿哪一行开刀。
        # 现在可选中，整行高亮；下面那几个按钮作用的就是选中的这一行。
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        # 不按键也要收到 mouseMoveEvent，行悬停才有反应
        self.table.setMouseTracking(True)
        self.table.viewport().setMouseTracking(True)
        # 用事件过滤器盯住 viewport，而不是替换视图的 mouseMoveEvent：过滤器是 Qt 原生
        # 机制，滚动区内部的转交也拦得到，行为确定
        self.table.viewport().installEventFilter(self)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.verticalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Fixed)
        _style_view_palette(self.table, th)
        # 这张表 NoFocus，选中态吃的是调色板的 Inactive 组：不补这一组，点中的行会退回
        # 系统灰，跟主题里那支选中蓝对不上（看起来像"没选中"）
        pal = self.table.palette()
        for _grp in (QtGui.QPalette.Active, QtGui.QPalette.Inactive):
            # 选中用**品牌蓝实心**（不是 card_sel_bg 那个近灰的淡色）：三套状态里
            # 它最亮最实，才对得起「我点的是这一行」。白字保证对比度。
            pal.setColor(_grp, QtGui.QPalette.Highlight,
                         QtGui.QColor(th.get("card_sel_bar", "#2f7fd1")))
            pal.setColor(_grp, QtGui.QPalette.HighlightedText, QtGui.QColor("#ffffff"))
        self.table.setPalette(pal)
        _apply_table_fonts(self.table)      # 正文 12pt、表头 12pt 粗、表头高 32（对齐 Tk）
        hh = self.table.horizontalHeader()
        hh.setStyleSheet(_header_qss(th))
        hh.setHighlightSections(False)
        for i, (_k, _t, w) in enumerate(SearchModel.COLS):
            self.table.setColumnWidth(i, w)
            hh.setSectionResizeMode(i, QtWidgets.QHeaderView.Interactive)
        hh.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.table.doubleClicked.connect(self._open_project_page)
        # 再点一次同一行 = 取消选中（用户要求：选中的高亮要能再点一下点掉）
        self.table.clicked.connect(self._on_row_clicked)

        # ---- 卡片视图：和放大查看/差异窗口同一套自绘卡片 ----
        # 数据源是同一个 SearchModel.rows，所以两个视图永远一致（不会各存一份）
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
        self.cards.clicked.connect(self._on_card_click)
        self.cards.doubleClicked.connect(lambda *_a: self._open_project_page())
        self.cards.viewport().setMouseTracking(True)
        self.cards.viewport().installEventFilter(self)
        self._sel_row = -1                  # 卡片视图里选中的那一行（表格用 Qt 自己的选中）

        self.stack = QtWidgets.QStackedWidget()
        self.stack.addWidget(self.table)       # 模型/排序还用得到它，只是不再显示
        self.stack.addWidget(self.cards)
        self.stack.setCurrentIndex(1)          # 只显示卡片
        lay.addWidget(self.stack, 1)

        # 结果区**正中间**的"搜索中"大字：搜索时显示、结果回来就隐藏。
        # 放在这里而不是状态栏：用户视线在结果区，中间一大块橙色字最不容易错过。
        # ⚠ 父控件用**对话框自己**、坐标从 stack 映射过来：父设成 QStackedWidget 的话，
        # 这个标签可能被当成"另一页"，切换表格/卡片时跟着消失。
        self.busy = QtWidgets.QLabel(tr("⟳ 正在搜索…"), self)
        self.busy.setAlignment(QtCore.Qt.AlignCenter)
        self.busy.setStyleSheet(
            "font-size: 22px; font-weight: bold; color: #ff9800;"
            " background: rgba(0, 0, 0, 0);")
        self.busy.hide()

        def _fit_busy(_e=None):
            try:
                tl = self.stack.mapTo(self, QtCore.QPoint(0, 0))
                self.busy.setGeometry(QtCore.QRect(tl, self.stack.size()))
            except Exception:
                pass

        _fit_busy()
        self._fit_busy = _fit_busy

        act = QtWidgets.QHBoxLayout()
        act.setSpacing(6)
        self.btn_page = AnimButton(tr("🌍 打开项目页"), "#43a047", "#2e7d32", th)
        self.btn_dl = AnimButton(tr("⬇️ 打开下载页"), "#3f8ae0", "#2f6fd0", th)
        self.btn_copy = AnimButton(tr("📋 复制下载链接"), "#6b7280", "#4b5563", th)
        self.btn_close = AnimButton(tr("关闭"), "#e53935", "#c62828", th)
        for b in (self.btn_page, self.btn_dl, self.btn_copy):
            b.setFixedHeight(32)
            act.addWidget(b)
        act.addStretch(1)
        self.btn_close.setFixedHeight(32)
        act.addWidget(self.btn_close)
        lay.addLayout(act)

        self.btn.clicked.connect(self.search)
        self.entry.returnPressed.connect(self.search)
        self.btn_page.clicked.connect(self._open_project_page)
        self.btn_dl.clicked.connect(self._open_download_page)
        self.btn_copy.clicked.connect(self._copy_download)
        self.btn_close.clicked.connect(self.close)
        # 表格的选中态一变就重算那三个按钮的亮/灰（刚打开、没结果时是灰的）
        try:
            self.table.selectionModel().selectionChanged.connect(
                lambda *_a: self._update_row_buttons())
        except Exception:
            pass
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

        self.cb_mc = QtWidgets.QComboBox()
        self.cb_mc.setEditable(True)            # 探测不到 / 探测错了，自己敲一个
        self.cb_mc.setFixedHeight(26)
        self.cb_mc.setMinimumWidth(120)
        self.cb_mc.setToolTip(tr("只搜支持这个 MC 版本的项目；清空或选「不限版本」就是不过滤"))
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

        self.cb_loader = QtWidgets.QComboBox()
        self.cb_loader.setFixedHeight(26)
        self.cb_loader.setToolTip(tr("只搜这个加载器的项目"))
        for 显示, 值 in ((tr("不限加载器"), ""), ("Fabric", "fabric"), ("Forge", "forge"),
                        ("NeoForge", "neoforge"), ("Quilt", "quilt")):
            self.cb_loader.addItem(显示, 值)
        探测_loader = str(self.env.get("loader") or "").strip()
        self.cb_loader.setCurrentIndex(max(0, self.cb_loader.findData(探测_loader)))
        for _cb in (self.cb_mc, self.cb_loader):
            _cb.setFixedHeight(30)
            _cb.setStyleSheet(_combo_qss(th))
        行.addWidget(self.cb_loader)
        行.addStretch(1)

        self.lbl_filter = QtWidgets.QLabel()
        self.lbl_filter.setStyleSheet("color:%s;" % th.get("muted_fg"))
        if 探测_mc or 探测_loader:
            self.lbl_filter.setText(tr("自动识别自 %s") % (self.env.get("src") or tr("实例")))
        else:
            self.lbl_filter.setText(tr("没认出你的实例版本，可手动选"))
        行.addWidget(self.lbl_filter)
        # 表格 / 卡片改成页签（放在结果区正上方，和设置窗口同一套药丸），
        # 这一行只留过滤条件和用量图。
        # 本工具的网络用量折线图（只统计我们自己的请求，数据在 utils/netmeter 里）
        self.btn_net = AnimButton(tr("📈 用量"), "#8e6bd8", "#6f4fbd", th)
        self.btn_net.setFixedWidth(84)
        self.btn_net.setToolTip(tr("本工具的网络用量（最近 60 秒折线图）"))
        self.btn_net.clicked.connect(self._show_net_usage)
        行.addWidget(self.btn_net)

        # 搜索中的醒目标记：过滤行右端一枚橙色胶囊（不盖结果区，但一直在视线里）
        self.busy_pill = QtWidgets.QLabel(tr("⟳ 正在搜索…"))
        self.busy_pill.setAlignment(QtCore.Qt.AlignCenter)
        self.busy_pill.setFixedHeight(24)
        self.busy_pill.setStyleSheet(
            "QLabel { background: #ff9800; color: #ffffff; border-radius: 12px;"
            " padding: 0 12px; font-weight: bold; }")
        self.busy_pill.hide()
        行.addWidget(self.busy_pill)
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
        """换主题：把这一页里**手工上色**的控件重刷一遍。

        Qt 的 setStyleSheet 是把颜色写死在控件上的，主题一换不会自己重算。
        主界面切主题时如果这一页还开着（详情窗的非模态页），不重刷就会留下
        "深色窗口里一块浅色表头"这种花脸。这里按建窗顺序再走一遍，幂等。
        """
        th = dict(theme or {})
        self.theme = th
        try:
            self.setStyleSheet("QDialog{background:%s;}" % th.get("bg"))
        except Exception:
            pass
        for w, key in ((getattr(self, "head", None), "fg"),
                       (getattr(self, "sub", None), "muted_fg"),
                       (getattr(self, "status", None), "muted_fg"),
                       (getattr(self, "lbl_prefix", None), "muted_fg"),
                       (getattr(self, "lbl_filter", None), "muted_fg")):
            if w is not None:
                try:
                    w.setStyleSheet("color:%s;background:transparent;" % th.get(key))
                except Exception:
                    pass
        try:
            self.entry.setStyleSheet(_entry_qss(th))
        except Exception:
            pass
        for cb in (getattr(self, "cb_mc", None), getattr(self, "cb_loader", None)):
            if cb is not None:
                try:
                    cb.setStyleSheet(_combo_qss(th))
                except Exception:
                    pass
        try:                                   # 结果区：模型
            self.model.theme = th
            self.model.layoutChanged.emit()
        except Exception:
            pass
        try:                                   # 结果区：卡片
            self.card_store.theme = th
            self.card_delegate.theme = th
            self.card_delegate._pix.clear()
            self.card_delegate._fb = None
            self.cards.viewport().update()
            self.card_model.layoutChanged.emit()
        except Exception:
            pass
        try:                                   # 结果区：表格本体 + 表头 + 选中色
            _style_view_palette(self.table, th)
            hh = self.table.horizontalHeader()
            hh.setStyleSheet(_header_qss(th))
            pal = self.table.palette()
            for _grp in (QtGui.QPalette.Active, QtGui.QPalette.Inactive):
                pal.setColor(_grp, QtGui.QPalette.Highlight,
                             QtGui.QColor(th.get("card_sel_bar", "#2f7fd1")))
                pal.setColor(_grp, QtGui.QPalette.HighlightedText,
                             QtGui.QColor("#ffffff"))
            self.table.setPalette(pal)
        except Exception:
            pass
        for _b in (getattr(self, "btn_page", None), getattr(self, "btn_dl", None),
                   getattr(self, "btn_copy", None)):
            if _b is not None:                 # AnimButton 自绘，主题在实例上
                try:
                    _b.theme = th
                    _b.update()
                except Exception:
                    pass
        try:
            self.update()
        except Exception:
            pass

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
        mc, loader = self._filters()
        self.model.filters = (mc, loader)
        self.search()

    # ---------------- 行悬停（表格 / 卡片） ----------------
    def eventFilter(self, obj, ev):
        """鼠标在 viewport 上移动 → 亮起所在行；离开 → 复位。不消耗事件。"""
        try:
            t = ev.type()
            if obj is self.table.viewport():
                if t == QtCore.QEvent.MouseMove:
                    idx = self.table.indexAt(ev.pos())
                    self._set_hover(idx.row() if idx.isValid() else -1)
                elif t == QtCore.QEvent.MouseButtonPress:
                    # 按下去的这一瞬间 Qt 还没改选中态，正好用来记"这行原来选中没有"；
                    # 松手后 clicked 里据此判断"是不是第二次点同一行"。
                    idx = self.table.indexAt(ev.pos())
                    self._按下前行 = idx.row() if idx.isValid() else -1
                    _选择 = self.table.selectionModel()
                    self._按下前已选 = bool(
                        idx.isValid() and _选择 is not None
                        and _选择.isRowSelected(idx.row(), QtCore.QModelIndex()))
                elif t == QtCore.QEvent.Leave:
                    self._set_hover(-1)
            elif obj is self.cards.viewport():
                if t == QtCore.QEvent.MouseMove:
                    idx = self.cards.indexAt(ev.pos())
                    self._card_hover(idx.row() if idx.isValid() else -1)
                elif t == QtCore.QEvent.Leave:
                    self._card_hover(-1)
        except Exception:
            pass
        return super().eventFilter(obj, ev)

    def _card_hover(self, row):
        if row == self.card_delegate.hover_row:
            return
        self.card_delegate.hover_row = row
        self.cards.viewport().update()

    # ---------------- 表格 / 卡片切换 ----------------
    def _show_net_usage(self):
        """弹一个「网络用量」窗口：最近 60 秒的上下行折线图。"""
        try:
            from utils import netmeter
        except Exception:
            return
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(tr("📈 网络用量（本工具）"))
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
        底.addStretch(1)
        底.addWidget(关)
        布局.addLayout(底)
        dlg.exec()

    def _select_card(self, row, animate=False):
        """卡片视图里"选中哪一行" —— 底部那几个按钮作用在它上面。

        `animate`：点卡片时用 160ms 缓动把 sel_t 推过去（选中蓝底 + 左侧竖条一起长出来），
        不像以前那样瞬间跳变；切页签/程序里换行时直接到位，免得一开页就看见动画。
        """
        if row == self._sel_row and not animate:
            return
        old, self._sel_row = self._sel_row, row
        for r in (old, row):
            if 0 <= r < len(self.card_store.items):
                it = self.card_store.items[r]
                target = 1.0 if r == row else 0.0
                if animate:
                    self._animate_card_sel(it, target)
                else:
                    it.sel_t = target
        if hasattr(self, "cards"):
            self.cards.viewport().update()

    def _animate_card_sel(self, it, target):
        """单张卡片的选中进度动画（FrameAnim，只重画这一张）。"""
        anims = self.__dict__.setdefault("_card_sel_anims", {})
        key = id(it)
        old = anims.pop(key, None)
        if old is not None:
            try:
                old.stop()
            except Exception:
                pass
        a = FrameAnim(self)
        a.setDuration(160)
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
        anims[key] = a
        a.start()

    def _on_row_clicked(self, index):
        """表格里点一下选中、再点同一下取消。"""
        if not index.isValid():
            return
        row = index.row()
        if row == getattr(self, "_按下前行", -1) and getattr(self, "_按下前已选", False):
            self.table.clearSelection()
            # currentIndex 也得清：不清的话它仍指着那一行，_current() 会继续把它
            # 当"选中的"，底部按钮就还能拿它开刀。
            self.table.setCurrentIndex(QtCore.QModelIndex())
            self._按下前已选 = False
            self._update_row_buttons()

    def _on_card_click(self, index):
        if not index.isValid():
            return
        # 再点一次已经选中的卡片 = 取消选中（和表格那边一致）
        row = index.row()
        self._select_card(-1 if row == self._sel_row else row, animate=True)
        self._update_row_buttons()

    def _set_hover(self, row):
        """只重绘换过的那两行（划出去的和划进来的），整表刷一帧太亏。"""
        old = self.model.hover_row
        if old == row:
            return
        self.model.hover_row = row
        # 划在某一行上就给手型光标：这一行能点（仓库里"可点"的统一提示，别处用 hand2）
        try:
            self.table.viewport().setCursor(
                QtCore.Qt.PointingHandCursor if row >= 0 else QtCore.Qt.ArrowCursor)
        except Exception:
            pass
        self._repaint(old, row)

    def _repaint(self, *rows):
        for r in filter(lambda x: x >= 0, rows):
            self.model.dataChanged.emit(self.model.index(r, 0),
                                        self.model.index(r, self.model.columnCount() - 1))

    def showEvent(self, ev):
        super().showEvent(ev)
        if not getattr(self, "_native_styled", False):
            self._native_styled = True
            style_window_hwnd(int(self.winId()), _is_dark(self.theme))
        if not getattr(self, "_auto_searched", False):
            self._auto_searched = True
            QtCore.QTimer.singleShot(200, self.search)   # 打开就直接搜一次

    # ---------------- 搜索 ----------------
    def _转一圈(self):
        if not getattr(self, "_searching", False):
            return
        self._spin_i = (self._spin_i + 1) % len(self._spin_frames)
        self._画搜索中文字(self._spin_frames[self._spin_i])

    def _画搜索中文字(self, 转):
        try:
            self.status.setText(("%s %s" % (转, self._spin_text)).strip())
        except Exception:
            pass

    def _开始搜索动画(self):
        # 醒目提示：橙色胶囊 + 状态行变橙加粗 + 搜索按钮禁用（保持品牌色压暗）
        try:
            self.busy_pill.show()
        except Exception:
            pass
        try:
            self.status.setStyleSheet("color: #ff9800; font-weight: bold;")
        except Exception:
            pass
        try:
            self.btn._soft_disable = True
            self.btn.setText(tr("⟳ 搜索中…"))
            self.btn.setEnabled(False)
        except Exception:
            pass
        try:
            _t = self.status.text() or ""
            # 去掉上一次残留的转圈字符，否则每轮会越堆越多（"◓ ◓ ◓ …"）
            while _t[:1] in ("◐", "◓", "◑", "◒"):
                _t = _t[1:].lstrip()
            self._spin_text = _t or tr("正在搜索…")
        except Exception:
            self._spin_text = tr("正在搜索…")
        try:
            self.search_bar.show()
            self.search_bar.start()
            self._spin_i = 0
            self._画搜索中文字(self._spin_frames[0])
            self._spin_timer.start()
        except Exception:
            pass

    def _停止搜索动画(self):
        try:
            self.busy_pill.hide()
        except Exception:
            pass
        try:
            self.status.setStyleSheet(
                "color: %s;" % (self.theme or {}).get("muted_fg", "#888"))
        except Exception:
            pass
        try:
            self.btn.setEnabled(True)
            self.btn._soft_disable = False
            self.btn.setText(tr("🔍 联网搜索"))
        except Exception:
            pass
        try:
            self._spin_timer.stop()
        except Exception:
            pass
        try:
            self.search_bar.stop()
            self.search_bar.hide()
        except Exception:
            pass
        try:
            if self._spin_text:
                self.status.setText(self._spin_text)
        except Exception:
            pass

    def search(self):
        # 搜索中再点一次直接忽略。**不能靠 setEnabled(False) 防连点**：AnimButton 的
        # paintEvent 在禁用态会把颜色硬编码成灰色（"#9e9e9e"），橙色"⟳ 搜索中…"根本
        # 显不出来 —— 用户报"并没有实现"就是这个原因。
        if getattr(self, "_searching", False):
            return
        q = self.entry.text().strip()
        if not q:
            self.status.setText(tr("请输入搜索词。"))
            return
        mc, loader = self._filters()
        self.model.filters = (mc, loader)
        self._widen_tried = False       # 这次搜索允许自动放宽一次
        过滤 = self.model.filter_text()
        self.status.setText(tr("🔍 正在搜索…（Modrinth + CurseForge%s）")
                            % (tr("，只看 %s") % 过滤 if 过滤 else ""))
        # 按钮本身也换成醒目的"⟳ 搜索中…"。
        # ⚠ **不要 setEnabled(False)**：AnimButton.paintEvent 在禁用态会把颜色硬编码成
        # 灰色，橙色根本显不出来。改用 _searching 标记挡连点。
        try:
            self.btn.setText(tr("⟳ 搜索中…"))
        except Exception:
            pass
        self._searching = True
        self._开始搜索动画()
        # 记下这次搜索开始时的"本进程请求数 / 字节数"，结果出来时算差值显示
        try:
            from utils import netmeter
            self._net_base = netmeter.own_snapshot()
            self._net_req_base = netmeter.own_requests()
        except Exception:
            self._net_base = None
            self._net_req_base = 0
        # 结果区正中显示"⟳ 正在搜索…"（内联，别再定义方法：插在 __init__ 中间会把
        # 后面的代码吞进去，上次就是这么把 th 弄成未定义的）
        try:
            self._fit_busy()
            # 不再把"正在搜索"盖在结果区正中（会糊在列表上）
            self.busy.hide()
        except Exception:
            pass
        # **先把这句话画到屏幕上**再开线程：QRunnable 里的 urllib 请求会抢 GIL，
        # 主线程重绘可能被一路推迟到搜索结束 —— 用户看到的就是"点了没反应，过半天
        # 才蹦出个搜索中"。processEvents 只处理挂起的绘制事件，代价很小。
        try:
            QtWidgets.QApplication.processEvents()
        except Exception:
            pass
        QtCore.QThreadPool.globalInstance().start(
            _SearchTask(q, 8, self._signals, self.modid, q, mc, loader))

    def _on_results(self, results, modid, name):
        self._searching = False
        self._停止搜索动画()
        try:
            self.busy.hide()
        except Exception:
            pass
        self.btn.setEnabled(True)
        try:
            self.btn.setText(tr("🔍 联网搜索"))
        except Exception:
            pass
        mc, loader = self.model.filters
        # 带着**版本**过滤一条都没搜到：先自动放宽版本再搜一次。
        # 探测出来的版本偶尔会错（整合包自己的版本号就可能长得像 MC 版本），
        # 与其让人对着空列表发愣，不如自己退一步并说明原因。
        # 加载器不认识就放宽的收益不大（那层是读 jar 元数据认的，比较准），所以只放宽版本。
        if not results and mc and not self._widen_tried:
            self._widen_tried = True
            self._widen_note = tr("按 %s 没搜到东西 —— 可能是版本认错了，已自动放宽版本再搜一次。") % mc
            self.cb_mc.setCurrentIndex(0)          # 触发 _on_filter_changed → 重搜
            return
        备注 = self._widen_note
        self._widen_note = ""
        self._search_gen = getattr(self, "_search_gen", 0) + 1   # 图标批次号
        self.model.set_results(results, modid, name)
        self.card_store.rebuild()          # 卡片视图看的是同一批 rows
        self._sel_row = -1
        # 不再自动选中第一行：两条 ★ 都应该是"实心品牌蓝"这一种样子，
        # 一旦自动选中，选中那行会被选择色再盖一层（连来源色块都被盖掉），
        # 看上去就像"同是 ★ 却深浅不同"。要操作时自己点一行即可。
        self.table.clearSelection()
        self._update_row_buttons()
        n = len(self.model.rows)
        if not n:
            过滤 = self.model.filter_text()
            self.status.setText(备注 + " " if 备注 else "" +
                                tr("没有找到相关模组%s，换个关键词试试。")
                                % (tr("（当前只看 %s）") % 过滤 if 过滤 else ""))
            return
        best = self.model.rows[0].get("score", 0)
        extra = (tr("★为各平台各自最相似的那条。") if best >= 20
                 else tr("未找到相似度足够的候选。"))
        过滤 = self.model.filter_text()
        前缀 = tr("（已按 %s 过滤）") % 过滤 if 过滤 else ""
        self.status.setText(("%s " % 备注 if 备注 else "")
                            + tr("找到 %d 个结果。%s%s 版本/下载链接加载中…") % (n, extra, 前缀))
        pool = QtCore.QThreadPool.globalInstance()
        for i, r in enumerate(self.model.rows):
            if r.get("project_id"):
                pool.start(_VersionTask(i, r["project_id"], self._signals, mc, loader,
                                    r.get("source"), r.get("slug", ""),
                                    r.get("project_url", "")))
            # 图标另开一路：搜索结果自带 icon_url，下回来就缓存在本地，第二次 0 请求
            if r.get("icon_url") and i < 24:      # 一屏最多 24 个，别把线程池占满
                pool.start(_IconTask(i, r["icon_url"], self._icon_signals,
                                     getattr(self, "_search_gen", 0)))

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
        try:
            idx = self.card_model.index(row, 0)
            self.card_model.dataChanged.emit(idx, idx)
        except Exception:
            pass

    def _on_error(self, msg):
        self._searching = False
        self._停止搜索动画()
        try:
            self.busy.hide()
        except Exception:
            pass
        self.btn.setEnabled(True)
        try:
            self.btn.setText(tr("🔍 联网搜索"))
        except Exception:
            pass
        self.status.setText("❌ %s" % msg)

    def _on_version(self, row, vnum, url, status="ok"):
        self.model.apply_version(row, vnum, url, status)
        self.card_store.touch(row)         # 卡片上的版本/标签跟着刷新
        self._versions_done = getattr(self, "_versions_done", 0) + 1
        total = sum(1 for r in self.model.rows if r.get("project_id"))
        if total and self._versions_done >= total:
            过滤 = self.model.filter_text()
            # 按来源计数：一眼看清两个源各出了几条（用户要"分清哪个是 CurseForge"）
            计数 = {"curseforge": 0, "modrinth": 0}
            for r in self.model.rows:
                k = r.get("source") or "modrinth"
                if k in 计数:
                    计数[k] += 1
            self.status.setText(
                tr("🟧 CurseForge %d 条 · 🟩 Modrinth %d 条 ｜ ") % (
                    计数["curseforge"], 计数["modrinth"])
                + tr("找到 %d 个结果。版本/下载链接已全部就绪%s（⬆ = 比本地新）。")
                % (len(self.model.rows),
                   tr("，按 %s 过滤") % 过滤 if 过滤 else "")
                + self._net_usage_text())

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
    def _card_mode(self) -> bool:
        """现在是卡片视图吗——联网搜索已经删掉表格页，恒为 True。

        保留这个函数是因为底部的「打开项目页 / 下载页」按 `_current()` 取行，
        那条路径还走它（以后真把表格删干净了，这里一起删）。
        """
        return True

    def _current(self) -> dict:
        """当前选中的那一行（表格看 Qt 选中，卡片看 _sel_row）—— 底部按钮作用在它上面。

        什么都没选中就返回空字典。以前这里 `else 0` 兜底成第 0 行，于是"再点一次
        取消选中"之后按「打开下载页」还会偷偷去开第一条 —— 高亮没了却还在操作它。
        """
        if not self.model.rows:
            return {}
        if self._card_mode():
            row = self._sel_row
        else:
            idx = self.table.currentIndex()
            row = idx.row() if idx.isValid() else -1
        if row < 0:
            return {}
        return self.model.item(max(0, min(row, len(self.model.rows) - 1)))

    def _update_row_buttons(self):
        """底部三个操作按钮跟着"有没有选中行"亮/灰 —— 没选中就没有操作对象。"""
        有 = bool(self._current())
        for 名 in ("btn_page", "btn_dl", "btn_copy"):
            钮 = getattr(self, 名, None)
            if 钮 is None:
                continue
            try:
                钮.setEnabled(有)
            except Exception:
                pass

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
class QtBigView(QtWidgets.QWidget):
    """Qt 主界面与独立 Qt 宿主共用的放大查看窗口。"""

    def __init__(self, entries, is_mod, source_path, title, theme, online_tags=True,
                 hooks=None, parent=None, cards=False):
        super().__init__(parent)
        self.theme = dict(theme)
        self.hooks = hooks or {}
        self.title_text = title
        self._alive = True
        self.store = Store(entries, is_mod, source_path, online_tags, parent=self)
        # 打开那一刻的清单快照：写回时拿它算"这边改了什么"（见 _write_back）
        self._snapshot = [str(x) for x in (entries or [])]
        # 实例探测可能要抽读多个 JAR，放到扫描线程，首帧无需等它。
        self.env = {"mc": "", "loader": "", "src": ""}
        self.store._signals.environment.connect(self._on_environment)
        self.setWindowTitle(tr("放大查看 - %s") % title)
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
        outer.addWidget(frame)
        lay = QtWidgets.QVBoxLayout(frame)
        lay.setContentsMargins(12, 8, 12, 10)
        lay.setSpacing(8)

        # ---- 标题栏 ----
        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(6)
        self.title_label = QtWidgets.QLabel(tr("🗂 放大查看 · %s") % self.title_text)
        f = self.title_label.font()
        f.setPointSize(11)
        f.setBold(True)
        self.title_label.setFont(f)
        bar.addWidget(self.title_label)
        tag = QtWidgets.QLabel(tr("PySide6 试点"))
        self.tag_label = tag
        bar.addWidget(tag)
        bar.addStretch(1)
        self.hint_tag = QtWidgets.QLabel(tr("🪟 系统原生窗口"))
        self.hint_tag.setStyleSheet("color:%s;" % th.get("muted_fg"))
        bar.addWidget(self.hint_tag)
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
                tools.addWidget(_btns[_k])
        tools.addStretch(1)
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText(tr("🔍 搜索（文件名 / 完整路径）"))
        self.search.setFixedHeight(30)
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(240)
        tools.addWidget(self.search)
        lay.addLayout(tools)
        # ⚠ 窗口最小宽度按工具栏**实测**来定：英文按钮比中文宽一截，最小宽还停在
        # 880 的话，窗口一窄搜索框就被挤扁/裁掉（用户报过"搜索框显示不全"）。
        # 留 12% 余量给以后可能变长的文案；屏幕比这更窄时按屏幕收着点，别开出屏幕外。
        try:
            可见按钮 = [_btns[k] for k in _seq if _btns.get(k) is not None]
            需要 = (sum(b.sizeHint().width() for b in 可见按钮)
                    + 6 * (len(可见按钮) + 2) + self.search.minimumWidth())
            需要 = int(需要 * 1.12)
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
        lay.addWidget(self.summary)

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
        self.cards.setModel(self.card_model)
        self.cards.setUniformItemSizes(True)
        self.cards.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.cards.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.cards.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.cards.setMouseTracking(True)
        self.card_delegate = CardDelegate(self.store, th, self.cards)
        self.cards.setItemDelegate(self.card_delegate)
        self.cards.clicked.connect(self._on_card_click)
        # 注意：**不接** doubleClicked。双击由 _card_press 自己判定（同一条目 +
        # 间隔 + 位移），Qt 的原生双击太容易误触，详见模块顶部的说明。
        self.cards.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.cards.customContextMenuRequested.connect(self._on_card_menu)
        self.cards.viewport().setMouseTracking(True)
        self.cards.viewport().installEventFilter(self)

        self.stack = QtWidgets.QStackedWidget()
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.cards)
        # 列表上方的滚动进度条：从左往右填充，右边跟一个百分比数字
        self.scroll_progress = ScrollProgress(th, self)
        self.scroll_pct = QtWidgets.QLabel("0%")
        self.scroll_pct.setFixedWidth(44)
        self.scroll_pct.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        滚动行 = QtWidgets.QHBoxLayout()
        滚动行.setContentsMargins(2, 0, 2, 0)
        滚动行.setSpacing(8)
        滚动行.addWidget(self.scroll_progress, 1)
        滚动行.addWidget(self.scroll_pct)
        lay.addLayout(滚动行)
        # 液太高光由 Tk 的 after 驱动（和窗口里别的动画同一个泵）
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
        for sb in (self.table.verticalScrollBar(), self.cards.verticalScrollBar()):
            sb.valueChanged.connect(self._update_scroll_progress)
            sb.rangeChanged.connect(lambda *_a: self._update_scroll_progress())
        self.stack.currentChanged.connect(lambda *_a: self._update_scroll_progress())
        # 只保留卡片视图；表格模型暂时保留用于兼容内部排序/滚动代码。
        self.stack.setCurrentIndex(1)

        # ---- 底栏 ----
        # 原生窗口框自己就能从四边拖拽缩放，不需要 QSizeGrip
        bottom = QtWidgets.QHBoxLayout()
        self.hint = QtWidgets.QLabel(self._HINT_DEFAULT)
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
        self._card_hit = (-1, None)
        self._dc_row = None             # 双击后要吃掉一次 clicked 的行号（见 _eat_click）
        # 上一次卡片点击：(行号, 时间, 落点)。手写双击判定用，见 _card_press
        self._last_click = None
        # 摘要常驻 200ms 刷一次：扫描结果是分批回来的，如果只在 reset 时统计，
        # 扫描期间计数会一直停在 0。200ms 一次全量统计，三千条也只要 0.3ms。
        self._summary_text = ""
        self._sum_timer = QtCore.QTimer(self)
        self._sum_timer.setInterval(200)
        self._sum_timer.timeout.connect(self._on_sum_tick)
        self._sum_timer.start()
        self.store.reset.connect(self._on_reset_view)
        self._apply_style()
        self._update_summary()
        self._refresh_failed()               # 打开时先把主界面记着的出错条目标出来
        self.store.scan_all()

    # ---------------- 主题 ----------------
    def _apply_style(self):
        """所有 QSS 集中在这里，主题切换时重跑一遍即可（自绘控件读 self.theme）。"""
        th = self.theme
        self.frame.setStyleSheet("#root{background:%s;}" % th.get("bg", "#ffffff"))
        self.title_label.setStyleSheet("color:%s;" % th.get("fg"))
        self.tag_label.setStyleSheet("color:%s;background:%s;border-radius:7px;padding:1px 8px;"
                                     % (th.get("accent_fg"), th.get("accent_bg")))
        self.search.setStyleSheet(
            "QLineEdit{background:%s;color:%s;border:1px solid %s;border-radius:8px;"
            "padding:0 10px;}"
            "QLineEdit:focus{border:2px solid %s;}"
            % (th.get("entry_bg"), th.get("fg"), th.get("muted_fg"), th.get("card_sel_bar")))
        # 摘要行是富文本（每段数字单独染色），这里只管字号和行距，颜色写在 HTML 里
        self.summary.setStyleSheet("color:%s;font-size:10pt;padding:2px 0;"
                                  % th.get("muted_fg"))
        # 摘要行是富文本，换主题后颜色写在 HTML 里，得立刻重出一遍（否则要等 200ms 那次刷新）
        if hasattr(self, "_summary_text"):
            self._update_summary()
        self.hint.setStyleSheet("color:%s;" % th.get("muted_fg"))
        self.hint_tag.setStyleSheet("color:%s;" % th.get("muted_fg"))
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
        self.cards.setStyleSheet("QListView{background:%s;border:none;outline:none;}"
                                 % th.get("bg"))
        self.update()

    def set_theme(self, theme: dict):
        """主界面切主题时同步配色（窗口不关、选中态不丢）。"""
        self.theme = dict(theme)
        self.table_model.theme = self.theme
        self.card_delegate.theme = self.theme
        self.card_delegate._pix.clear()
        self.card_delegate._fb = None
        self.table_model._status_cache = {}
        ensure_app(self.theme)
        self._apply_style()
        if self._native_styled:
            # 标题栏也跟着换深浅（DWM 对第一次的 dark 有粘性，所以每次都显式写一遍）
            style_window_hwnd(int(self.winId()), self._is_dark())
        for w in (self.table.viewport(), self.cards.viewport()):
            w.update()
        self.table_model.layoutChanged.emit()
        self.card_model.layoutChanged.emit()
        # 已打开的子窗（详情 / 联网搜索）是**独立顶层窗**，不跟着上面这套刷新，
        # 得把新主题显式推过去 —— 否则会出现"大视图浅色、详情窗还是深色"的花脸。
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
        t = ev.type()
        if t == QtCore.QEvent.Wheel and obj is self.table.horizontalHeader():
            self.table.wheelEvent(ev)
            return True
        if obj is self.table.viewport():
            if t == QtCore.QEvent.MouseMove:
                self._table_mouse_move(ev)
            elif t == QtCore.QEvent.Leave:
                self._table_leave(ev)
        else:
            # getattr：表格的过滤器装得比卡片早，建窗口期间就可能进来事件
            cards = getattr(self, "cards", None)
            if cards is not None and obj is cards.viewport():
                if t == QtCore.QEvent.MouseMove:
                    self._card_mouse_move(ev)
                elif t == QtCore.QEvent.Leave:
                    self._card_leave(ev)
                elif t in (QtCore.QEvent.MouseButtonPress,
                           QtCore.QEvent.MouseButtonDblClick):
                    # 第二次按下 Qt 可能报 Press，也可能（间隔极短时）报 DblClick，
                    # 两种都要过一遍自己的判定 —— 见 _card_press
                    if ev.button() == QtCore.Qt.LeftButton:
                        self._card_press(ev)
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

    # 交互规则就两条：
    #   单击 = 选中/取消选中
    #   双击 = 打开详情，且**不改选中态**
    # 表格视图仍接 Qt 的 doubleClicked（表格在放大窗口里不显示，只留给内部兼容）；
    # 卡片视图改成 _card_press 自己判（同一条目 + 间隔 + 位移），否则 Qt 会把
    # "快速点两张卡 / 同一张卡差半张卡的位置"也认成双击。
    # 双击的第一次按下会先走 clicked 翻一次选中态，判成双击时立刻撤回（_restore_row_instant），
    # 并记下这一行，让抬起时那次 clicked 不再翻转（_eat_click）。
    # 间隔由 ensure_app() 里的 setDoubleClickInterval(DOUBLE_CLICK_MS) 统一设定。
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
    def _card_mouse_move(self, ev):
        idx = self.cards.indexAt(ev.pos())
        row = idx.row() if idx.isValid() else -1
        action = None
        if row >= 0:
            rect = self.cards.visualRect(idx)
            for i, (name, _g) in enumerate(self.card_delegate.actions):
                if self.card_delegate.action_rect(rect, i).contains(ev.pos()):
                    action = name
                    break
        if (row, action) != (self.card_delegate.hover_row, self.card_delegate.hover_action):
            self.card_delegate.hover_row = row
            self.card_delegate.hover_action = action
            self.cards.viewport().update()
        self._card_hit = (row, action)      # 点击时直接复用这里算出的命中结果
        self.cards.setCursor(QtCore.Qt.PointingHandCursor if action else QtCore.Qt.ArrowCursor)

    def _card_leave(self, ev=None):
        self.card_delegate.hover_row = -1
        self.card_delegate.hover_action = None
        self._card_hit = (-1, None)
        self.cards.viewport().update()

    def _on_card_click(self, index):
        if not index.isValid():
            return
        row, act = getattr(self, "_card_hit", (-1, None))
        if act and row == index.row():
            self._card_action(row, act)      # 点的是悬停图标：只执行图标动作，不改选中
            return
        if self._eat_click(index.row()):
            return
        self._toggle_row(index.row())

    def _card_press(self, ev):
        """卡片按下时自己判双击（不用 Qt 的 doubleClicked，原因见模块顶部）。

        口径和 Tk 版一致：同一条目 + 距上一次点击不超过应用双击间隔 +
        两次落点位移 < DOUBLE_CLICK_SLOP。悬停图标上的连点不算双击（那是点两次图标）。
        判定通过时立刻走 _double_row，并靠 _dc_row 吃掉紧扣着的那次 clicked，
        选中态不会因为双击闪一下。
        """
        pos = ev.position().toPoint()
        idx = self.cards.indexAt(pos)
        row = idx.row() if idx.isValid() else -1
        act = None
        if row >= 0:
            rect = self.cards.visualRect(idx)
            for i, (name, _g) in enumerate(self.card_delegate.actions):
                if self.card_delegate.action_rect(rect, i).contains(pos):
                    act = name
                    break
        if row < 0 or act:
            self._last_click = None      # 空白处/图标上不参与双击配对
            return
        now = time.monotonic()
        key = id(self.store.at(row))     # 记条目本身：两次点击之间列表重排也不会认错
        last = self._last_click
        self._last_click = (key, now, pos)
        if last is None:
            return
        last_key, last_t, last_pos = last
        interval = QtWidgets.QApplication.doubleClickInterval() / 1000.0
        dx = pos.x() - last_pos.x()
        dy = pos.y() - last_pos.y()
        if (key == last_key
                and 0.0 <= now - last_t <= interval
                and dx * dx + dy * dy < DOUBLE_CLICK_SLOP * DOUBLE_CLICK_SLOP):
            self._last_click = None           # 三连击不再接着触发第二次双击
            self._double_row(row)

    def _on_card_menu(self, pos):
        idx = self.cards.indexAt(pos)
        if not idx.isValid():
            return
        self.cards.setCurrentIndex(idx)
        self._row_menu(self.cards, idx.row(), self.cards.viewport().mapToGlobal(pos))

    def _on_table_menu(self, pos):
        """表格视图右键 = 卡片视图同一套菜单（开详情/切换选中不依赖双击，这里全都有）。"""
        idx = self.table.indexAt(pos)
        if not idx.isValid():
            return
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
        if self.store.is_mod:
            menu.addSeparator()
            menu.addAction(tr("🌐 联网搜索（Modrinth + CurseForge）")).setData("online")

        def _picked(pick):
            if pick is not None:
                self._card_action(row, pick.data())

        menu.triggered.connect(_picked)
        self._track(menu)
        menu.popup(global_pos)               # 非阻塞：Tk 那边继续跑

    def _card_action(self, row, action):
        it = self.store.at(row)
        if action == "info":
            self._open_detail(row)
        elif action == "online":
            self._cur_row = row
            self._on_online_search()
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
        want = not it.checked                 # 第一下已经翻过一次，翻回来就是原状态
        self.store.set_checked(row, want)
        self._on_sel_frame(it, 1.0 if want else 0.0)
        self._update_summary()

    def _animate_sel(self, it, target):
        key = id(it)
        old = self._sel_anims.get(key)
        if old is not None:
            old.stop()
        anim = FrameAnim(self)
        anim.setDuration(170)
        anim.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        anim.setStartValue(float(it.sel_t or 0.0))
        anim.setEndValue(float(target))
        anim.valueChanged.connect(lambda v, item=it: self._on_sel_frame(item, v))
        anim.finished.connect(lambda k=key: self._sel_anims.pop(k, None))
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

        **逐帧用 Tk 的 after 推，不用 QVariantAnimation**：退场播完要立刻重建模型，
        而 QVariantAnimation 的收尾和 beginResetModel 撞在一起会让解释器崩
        （实测 0xC0000409 / PyEval_RestoreThread）。逐帧推的收尾就落在 Tk 的 after
        回调里，和别的 Tk 操作同一个上下文，安全；顺带也和窗口里别的动画（平滑滚动）
        用同一套驱动方式。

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
        if after is None:                   # 没有 after 钩子（独立使用本模块时）：直接到位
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
            self._run_pending_remove(fn)    # 这会儿在 Tk 的 after 回调里，可以放心重建模型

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

        **必须交给 Tk 的 after 去写**：这里有时是从 Qt 的事件回调里进来的
        （比如退场动画结束后那条 QTimer），而那时主线程正卡在 `processEvents()` 里。
        在那里面直接改 Tk 控件会让两套消息循环打架 —— 实测删除时必崩
        （`PyEval_RestoreThread ... the GIL is released`）。hooks 里给了 defer
        就走它，没有就退化成直接调用（老调用方仍然能用）。
        """
        cb = self.hooks.get("write_back")
        if cb is None:
            return
        当前 = [str(x) for x in self.store.entry_texts()]
        新增, 删除 = text_delta(self._snapshot, 当前)
        self._snapshot = list(当前)      # 立刻记账：重复写回不会把同一条加两遍
        defer = self.hooks.get("defer")

        def 执行():
            try:
                cb(当前, 新增, 删除)
            except TypeError:
                # 老调用方只吃一个参数（整份覆盖）
                try:
                    cb(当前)
                except Exception:
                    pass
            except Exception:
                pass

        if defer is not None:
            try:
                defer(执行)
                return
            except Exception:
                pass
        执行()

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
        dlg.open()                       # 非阻塞对话框：Tk 主界面在这期间照样能响应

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

    _HINT_DEFAULT = tr("单击=选中 · 双击=详情 · 右键=菜单 · Ctrl+V=粘贴文件 · Esc=关闭")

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
    # 关键：Qt 的 exec() 会开一个嵌套事件循环，而我们的 Qt 事件是由 Tk 的 after
    # 回调推着跑的 —— 一旦 exec()，那个 after 就回不来，整个 Tk 主界面会冻住
    # （实测 549ms 的对话框期间 Tk 心跳 0 次）。所以全部改成 open()/popup() + 回调。
    def _track(self, widget):
        """登记非模态窗口，防止被 Python 回收。

        清理"已经关掉的"要**先攒着，再交给 Tk 的 after 去释放**：这个方法是在 Qt 的
        processEvents 回调里被调到的，如果在 Qt 的事件处理栈里让 wrapper 的引用归零
        （shiboken 随即析构 C++ 对象），就会踩到 shiboken 的 tstate 保存/恢复 ——
        表现是致命的 `PyEval_RestoreThread ... the GIL is released`（用户实测：反复
        开关模组详情窗口时崩）。
        """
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

    def _drop_dialogs(self, dialogs):
        """把一批已关闭的窗口交回主线程释放（绝不在 Qt 回调栈里析构）。"""
        def _drop():
            for d in list(dialogs):
                try:
                    d.deleteLater()
                except Exception:
                    pass
            dialogs.clear()               # 引用在这里才归零，而这是在 Tk 的 after 里

        defer = self.hooks.get("defer")
        if defer is not None:
            try:
                defer(_drop)
                return
            except Exception:
                pass
        _drop()

    def _open_detail(self, row):
        """打开详情窗（非模态）：主界面和放大查看窗口都能继续用。

        **窗口的创建/显示要回到 Tk 的 after 里做**（`hooks["defer"]`）：点 ℹ 这个动作
        本身就跑在 `processEvents` 的回调里，而在 Qt 的事件处理栈上 `show()` 一个新窗口
        会让 shiboken 重入它的线程状态保存/恢复 —— 表现就是致命的
        `PyEval_RestoreThread ... the GIL is released`（用户实测反复开关详情时崩）。

        「模组详情」只对模组清单成立 —— config 清单里那行是配置文件，这里直接挡掉；
        同一个模组只开一个窗（连点两下 ℹ 不该堆窗口）。
        """
        if not self.store.is_mod:
            return None
        defer = self.hooks.get("defer")
        if defer is None:
            return self._open_detail_now(row)
        结果 = {"v": None}
        try:
            defer(lambda: 结果.__setitem__("v", self._open_detail_now(row)))
        except Exception as e:
            trace_exc("_open_detail(defer)", e)
        return 结果["v"]          # 真实 after 是异步的，这里通常是 None（调用方不依赖）

    def _open_detail_now(self, row):
        """真正建窗并显示 —— 必须在 Tk 的 after 上下文里调。"""
        try:
            it = self.store.at(row)
            key = it.key
            for d in getattr(self, "_dialogs", []):
                try:
                    if getattr(d, "_detail_key", None) == key and d.isVisible():
                        d.raise_()
                        d.activateWindow()
                        trace_line(tr("detail 复用 row=%d key=%s") % (row, key))
                        return d
                except RuntimeError:
                    continue
            dlg = DetailDialog(it, self.theme, self._reveal, self, env=self.env)
            dlg._detail_key = key
            dlg.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
            self._track(dlg)
            dlg.show()
            dlg.raise_()
            dlg.activateWindow()
            trace_line("detail row=%d key=%s visible=%s active=%s geom=%d,%d %dx%d"
                       % (row, it.entry, dlg.isVisible(), dlg.isActiveWindow(),
                          dlg.x(), dlg.y(), dlg.width(), dlg.height()))
            return dlg
        except Exception as e:                    # 别让它静默变成"点了没反应"
            trace_exc("_open_detail_now", e)
            return None

    def _on_online_search(self):
        """联网搜索当前行（和 Tk 版详情窗口同一套 Modrinth 逻辑）。

        非模态窗口 + Qt 线程池联网，主界面在这期间照常能点、能滚。
        """
        if not self.store.items:
            return
        row = getattr(self, "_cur_row", -1)
        if not (0 <= row < len(self.store.order)):
            sel = [i for i, it in enumerate(self.store.items) if it.checked]
            row = self.store.row_of(self.store.items[sel[0]]) if sel else 0
        it = self.store.at(max(0, row))

        def _show():
            dlg = OnlineSearchDialog(it.title, guess_query(it), str(it.version or ""),
                                     str(it.modid or ""), self.theme, self, env=self.env)
            self._track(dlg)
            dlg.show()
            dlg.raise_()
            dlg.activateWindow()
            return dlg
        self._defer(_show)
        return None

    def _defer(self, fn):
        """把"建窗 / 显示窗口"这类重操作丢回 Tk 的 after，不在 Qt 的事件栈上做。

        实测：在 `processEvents` 回调栈里 `show()` 一个新窗口会让 shiboken 重入它的
        线程状态保存/恢复，出致命的 `PyEval_RestoreThread ... the GIL is released`
        （用户反复开关模组详情窗口时崩过）。
        """
        defer = self.hooks.get("defer")
        if defer is None:
            fn()
            return
        try:
            defer(fn)
        except Exception:
            fn()

    def _message(self, title, text):
        def _show():
            box = QtWidgets.QMessageBox(self)
            box.setWindowTitle(title)
            box.setText(text)
            box.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
            self._track(box)
            box.open()
        self._defer(_show)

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
        self._defer(_show)

    # ---------------- 状态 ----------------
    def _on_reset_view(self):
        self._update_summary()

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
        总数=主题前景色加粗、已选>0=选中蓝、存在>0=绿、缺失>0=红（为 0 的那个压成灰，
        免得"存在 0"顶着绿色看着像好消息）、正在扫描=橙。主题换了也会跟着重出
        （_apply_style 里会立刻调一次）。
        """
        total, shown, sel, ok, miss = self.store.counts()
        th = self.theme
        fg = th.get("fg", "#eeeeee")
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

        parts = [num(tr("共 %d 项") % total, fg, True)]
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

    # ---------------- Tk 侧驱动 ----------------
    def pump(self):
        """Tk 的 after 回调里调用（每个泵帧一次）。

        - 先推进滚轮缓动：一个泵帧正好一步，不会被 QTimer 抢帧（见 _SmoothWheel 注释）
        - 再把 Qt 的事件（绘制/动画/输入）跑一轮
        """
        now = time.perf_counter()
        if getattr(self.table, "_sw_active", False):
            self.table.tick_scroll(now)
        if getattr(self.cards, "_sw_active", False):
            self.cards.tick_scroll(now)
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.processEvents(QtCore.QEventLoop.AllEvents, 8)

    def is_alive(self) -> bool:
        return self._alive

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
            style_window_hwnd(int(self.winId()), self._is_dark())
            # 预热首帧：字体/样式/绘制路径的首次初始化很贵（实测首次滚动单帧 33ms），
            # 开窗时先把两张视图整块画一遍，用户第一次滚轮就不会撞上这一下。
            QtCore.QTimer.singleShot(150, self._warm_paint)

    def _warm_paint(self):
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
        # 引用归零交给 Tk 的 after（closeEvent 也在 Qt 的处理栈上）
        self._dialogs = []
        if dialogs:
            defer = self.hooks.get("defer")

            def _drop():
                for d in list(dialogs):
                    try:
                        d.deleteLater()
                    except Exception:
                        pass
                dialogs.clear()

            if defer is not None:
                try:
                    defer(_drop)
                except Exception:
                    _drop()
            else:
                _drop()
        self._sum_timer.stop()
        self.store.cancel_scan()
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
    app.setQuitOnLastWindowClosed(False)      # 关掉 Qt 窗口不能退出进程（Tk 还在跑）
    app.setFont(QtGui.QFont("Microsoft YaHei", 9))
    try:
        # 窗口图标：Qt 不设的话标题栏/任务栏是 Windows 那个通用占位图标
        # （和主窗口的 1.ico 完全不是一个东西）。设成应用级默认图标，Qt 的所有
        # 顶层窗口（放大查看、详情、联网搜索…）都跟着用。
        _ico = get_icon_path()
        if _ico:
            app.setWindowIcon(QtGui.QIcon(_ico))
    except Exception:
        pass
    try:
        # 双击间隔：应用级统一写死 DOUBLE_CLICK_MS（免得用户改了系统双击速度后
        # 这个窗口跟着变）。卡片视图的手写双击判定读的就是这个值（见 _card_press）。
        app.setDoubleClickInterval(DOUBLE_CLICK_MS)
    except Exception:
        pass
    if theme:
        try:
            # 只有当前还不是 Fusion 才 setStyle。Qt 的 setStyle 会重新给**每一个存活的
            # 控件**发 polish 事件（连带重建它们的 style 缓存），窗口越多越慢；这个函数
            # 每次切主题都会走一遍，无条件 setStyle 就是「多开几个窗口后切主题卡一下」的原因。
            # 配色真正生效的是下面的 setPalette（很便宜，而且不依赖 style），
            # 本文件所有外观都是控件级 setStyleSheet/自绘，不靠 setStyle 的副作用。
            if app.style().objectName().lower() != "fusion":
                app.setStyle("Fusion")
            pal = QtGui.QPalette()
            pal.setColor(QtGui.QPalette.Window, QtGui.QColor(theme.get("bg", "#202020")))
            pal.setColor(QtGui.QPalette.WindowText, QtGui.QColor(theme.get("fg", "#eeeeee")))
            pal.setColor(QtGui.QPalette.Base, QtGui.QColor(theme.get("entry_bg", "#2a2a2a")))
            pal.setColor(QtGui.QPalette.Text, QtGui.QColor(theme.get("fg", "#eeeeee")))
            pal.setColor(QtGui.QPalette.Button, QtGui.QColor(theme.get("ttk_bg", "#333333")))
            pal.setColor(QtGui.QPalette.ButtonText, QtGui.QColor(theme.get("fg", "#eeeeee")))
            pal.setColor(QtGui.QPalette.Highlight, QtGui.QColor(theme.get("card_sel_bar",
                                                                         "#2f7fd1")))
            pal.setColor(QtGui.QPalette.HighlightedText, QtGui.QColor("#ffffff"))
            app.setPalette(pal)
        except Exception:
            pass
    return app


def show_big_view(entries, is_mod, source_path, title, theme, online_tags=True, hooks=None,
                  cards=False):
    """创建窗口并显示，返回 QtBigView（Tk 侧需要拿它做 pump 循环）。"""
    app = ensure_app(theme)
    view = QtBigView(entries, is_mod, source_path, title, theme, online_tags, hooks,
                     cards=cards)
    view.show_centered()
    app.processEvents(QtCore.QEventLoop.AllEvents, 10)
    return view
