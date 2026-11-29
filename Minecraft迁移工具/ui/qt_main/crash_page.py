# ui/qt_main/crash_page.py
"""Qt「崩溃诊断」独立窗口：把 core/crash_analyser 的结论渲染成卡片。

为什么是独立窗口
    规则引擎是**纯文件分析**（读 logs/、crash-reports/、hs_err_pid*.log 和 mods/ 元数据），
    和迁移流程没有依赖关系，所以不做成药丸页签、也不内嵌在路径卡下面；从顶栏
    「🩺 崩溃诊断」或源路径卡里的「诊断这个实例的崩溃 ›」打开，与「设置」「查看历史」
    同一套窗口体系：**非模态、单例**（已经开着就 raise + activate，不重复开）。

线程
    分析要读几百 MB 日志、扫 jar、跑 48 条规则，绝不能占主线程：
    `CrashWorker` 放进 `QThread`，只通过 Signal 把**纯数据**（dict / list）送回来。
    快照写入（`diff_and_update`）有副作用，只在用户点「开始分析」时调一次；
    分析期间按钮置灰、重复点击直接忽略。

    ⚠ 线程**不挂在窗口下面**（`QThread()` 无 parent），而是登记在模块级 `_LIVE_THREADS`：
    窗口在分析途中被关掉时只是隐藏，线程照常收尾；即使窗口被销毁，正在跑的 QThread
    也不会跟着被删（Qt 里删一个 running 的 QThread 会直接 abort 进程）。

空状态分三种（文案不同，别合并）
    1. 路径无效      —— 复用 core/instance_check，连线程都不起；
    2. 实例有效但没日志 —— 线程照常跑（`logs == 0`）；
    3. 有日志但没命中 —— `analyse` 返回空列表。

动作按钮（`Finding.actions`）
    本仓库里 `find_missing_class` / `search_mods` **没有任何 UI 落点**（Tk、Qt 都没有），
    所以这里不显示按钮，也不自己造一套：`ACTION_HANDLERS` 留空，谁先做出对应能力谁
    往里注册 `kind -> 处理函数`，卡片会自动长出按钮。缺什么见 docs/CRASH_ANALYSER_INTEGRATION.md。

语言
    `analyse(..., language=utils.i18n.language())`：卡片正文和界面文案同一种语言；
    正文里的 HTML（`<strong>`、`<span style=...>`）原样交给 QLabel 的 RichText 渲染，
    **不剥标签**（core 有意保留展示格式）。
"""
import os
import sys
from pathlib import Path

_QT_DIR = Path(__file__).resolve().parent.parent.parent / "_qt"
if _QT_DIR.is_dir() and str(_QT_DIR) not in sys.path:
    sys.path.insert(0, str(_QT_DIR))

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

from ui.qt_frame_anim import FrameAnim  # noqa: E402
from ui.qt_main import look  # noqa: E402
from ui.qt_main.dialog_style import theme_for  # noqa: E402
from ui.qt_main.grad_button import GradientButton, tk  # noqa: E402
from ui.qt_main.smooth import SmoothScrollArea  # noqa: E402
from ui.qt_win import fit_window  # noqa: E402
from utils import fx, i18n  # noqa: E402
from utils.i18n import tr, trf, trp  # noqa: E402

# 动作 → 处理函数（处理函数签名：handler(窗口, action_dict)）。
# 目前**没有**任何可用落点：core 只产出描述，Tk 和 Qt 都还没接上「定位缺失的类」
# 「在 mods 里搜索」，所以保持为空 —— 卡片上就不画按钮，而不是画一个点不动的。
ACTION_HANDLERS = {}

# 正在跑的线程（模块级持有，窗口销毁也不会把 running 的 QThread 一起带走）
_LIVE_THREADS = set()

CARD_RADIUS = 8
CARD_GAP = 8


# ======================================================================
# 结构色：从主题里取，取不到就按深浅现混
# ======================================================================
def _mix(c0, c1, t):
    """两个 #rrggbb 按 t 混色（同 precheck._混）。"""
    try:
        a, b = str(c0).lstrip("#"), str(c1).lstrip("#")
        ra, ga, ba = (int(a[i:i + 2], 16) for i in (0, 2, 4))
        rb, gb, bb = (int(b[i:i + 2], 16) for i in (0, 2, 4))
        return "#%02x%02x%02x" % (int(ra + (rb - ra) * t),
                                  int(ga + (gb - ga) * t),
                                  int(ba + (bb - ba) * t))
    except Exception:
        return "#888888"


def card_colors(theme):
    """卡片配色（跟随主题；键名沿用 utils/theme.py 的语义）。"""
    th = dict(theme or {})
    bg = th.get("bg") or "#f0f0f0"
    fg = th.get("fg") or "#000000"
    dark = look.is_dark(th)
    return {
        "bg": th.get("card_bg") or _mix(bg, fg, 0.06 if dark else 0.02),
        "edge": th.get("border") or _mix(bg, fg, 0.18 if dark else 0.14),
        "fg": fg,
        "muted": th.get("muted_fg") or _mix(fg, bg, 0.45),
        "accent": th.get("card_sel_bar") or ("#4da3f0" if dark else "#1565c0"),
        "warn": th.get("warn_fg") or ("#ffb74d" if dark else "#c77700"),
        "fail": th.get("fail_fg") or ("#ff8a8a" if dark else "#c62828"),
    }


# ======================================================================
# 小工具
# ======================================================================
def rich_text(message):
    """规则消息 → QLabel 富文本。

    core 出来的消息里换行是 `\\n`，而 Qt 的富文本会把换行并成空格（整段挤成一行），
    所以逐行换成 `<br/>`；**HTML 标签原样保留**，不做转义、不剥标签。
    """
    return str(message or "").replace("\r\n", "\n").replace("\n", "<br/>")


def _skipped_count():
    """未启用规则条数；core 拿不到时给 0（界面不能因此打不开）。"""
    try:
        from core.crash_analyser import skipped_rules
        return len(skipped_rules())
    except Exception:
        return 0


def status_text(logs_n, findings_n, skipped_n):
    """状态行：已分析 N 个日志 · 命中 M 条 · K 条规则未启用。"""
    return trf("已分析 {n} 个日志 · 命中 {m} 条 · {k} 条规则未启用",
               n=int(logs_n), m=int(findings_n), k=int(skipped_n))


def logs_folder(instance_dir):
    """这个实例的 logs 目录（Path），找不到返回 None。

    布局以 core/crash_analyser/logs.py 的 collect_logs 为准：优先 <实例>/logs，
    其次 <实例>/.minecraft/logs。这里**故意重新判一遍**而不去调 collect_logs ——
    后者要读文件、建 Log 对象，只为了拿个目录太贵，而且包外也没导出目录。

    ⚠ 必须先判空串再构造 Path：`Path("") == Path(".")`，cwd 里正好有 logs/ 时
    会把它当成实例的日志目录（用户看到的就是"点了打开日志，开的是项目目录"）。
    """
    text = str(instance_dir or "").strip()
    if not text:
        return None
    try:
        root = Path(text)
    except (TypeError, ValueError):
        return None
    for folder in (root / "logs", root / ".minecraft" / "logs"):
        if folder.is_dir():
            return folder
    return None


# ======================================================================
# 路径卡里的小链接
# ======================================================================
class CrashLink(QtWidgets.QPushButton):
    """「诊断这个实例的崩溃 ›」：一小行链接样式的按钮，跟着主题换色。

    没填路径时由 `set_path_available("")` 置灰，悬停提示「先选择旧版整合包路径」。
    """

    def __init__(self, parent=None, theme=None, on_click=None):
        super().__init__(tr("诊断这个实例的崩溃 ›"), parent)
        self.setObjectName("crashLink")
        self.setFlat(True)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        self.setMinimumHeight(int(round(tk(22))))
        self.setToolTip(tr("先选择旧版整合包路径"))
        if on_click is not None:
            self.clicked.connect(lambda _=False: on_click())
        self.set_theme(theme)

    def set_theme(self, theme):
        c = card_colors(theme)
        hover = c["accent"]
        self.setStyleSheet(
            "QPushButton#crashLink { background: transparent; border: none; padding: 0;"
            " text-align: left; color: %s; font-size: 9pt; }"
            "QPushButton#crashLink:hover { color: %s; }"
            "QPushButton#crashLink:disabled { color: %s; }"
            % (c["accent"], hover, c["muted"]))

    def set_path_available(self, path):
        """路径非空才能点（是否**有效**交给打开的窗口去判断，和按钮可用性无关）。"""
        has_path = bool(str(path or "").strip())
        self.setEnabled(has_path)
        self.setToolTip("" if has_path else tr("先选择旧版整合包路径"))


def make_crash_link(parent, theme=None, on_click=None):
    """给主界面路径卡用的一行小链接。"""
    return CrashLink(parent, theme=theme, on_click=on_click)


# ======================================================================
# 卡片
# ======================================================================
class _CardBase(QtWidgets.QFrame):
    """自绘圆角卡片（不用 QSS 背景：圆角外要露容器的底，交给 painter）。"""

    def __init__(self, theme=None, parent=None):
        super().__init__(parent)
        self._theme = dict(theme or {})
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setAttribute(QtCore.Qt.WA_StyledBackground, False)

    def set_theme(self, theme):
        self._theme = dict(theme or {})
        self.update()

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        c = card_colors(self._theme)
        rect = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QtGui.QPen(QtGui.QColor(c["edge"]), 1))
        p.setBrush(QtGui.QColor(c["bg"]))
        p.drawRoundedRect(rect, CARD_RADIUS, CARD_RADIUS)
        p.end()


def _title_font(base, pt=10.5):
    f = QtGui.QFont(base)
    f.setPointSizeF(float(pt))
    f.setBold(True)
    return f


class FindingCard(_CardBase):
    """一条命中结论：标题 + 正文（RichText）+ 相关日志 + 动作按钮。"""

    def __init__(self, item, theme=None, parent=None):
        super().__init__(theme, parent)
        self.priority = int(item.get("priority") or 0)
        self.title_label = QtWidgets.QLabel(str(item.get("title") or ""), self)
        self.title_label.setFont(_title_font(self.title_label.font()))
        self.body_label = QtWidgets.QLabel(self)
        self.body_label.setTextFormat(QtCore.Qt.RichText)
        self.body_label.setWordWrap(True)
        self.body_label.setText(rich_text(item.get("message")))
        self.body_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.logs_label = QtWidgets.QLabel(self)
        self.logs_label.setWordWrap(True)
        names = [str(n) for n in (item.get("logs") or []) if str(n or "").strip()]
        if names:
            self.logs_label.setText(trp("相关日志：{0}", "、".join(dict.fromkeys(names))))
        else:
            self.logs_label.hide()

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        lay.addWidget(self.title_label)
        lay.addWidget(self.body_label)
        if names:
            lay.addWidget(self.logs_label)

        self.action_buttons = []
        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        for action in item.get("actions") or []:
            kind = str(action.get("kind") or "")
            handler = ACTION_HANDLERS.get(kind)
            if handler is None:
                # 没有落点 → 不画按钮（见模块说明）；只在报告里登记缺口
                continue
            btn = GradientButton(str(action.get("label") or kind), kind="neutral",
                                 theme=self._theme)
            btn.clicked.connect(
                lambda _=False, a=dict(action), h=handler: h(self.window(), a))
            row.addWidget(btn)
            self.action_buttons.append(btn)
        if self.action_buttons:
            row.addStretch(1)
            lay.addLayout(row)

        self.set_theme(theme)

    def set_theme(self, theme):
        super().set_theme(theme)
        c = card_colors(self._theme)
        # 高优先级（>0）用警示色标标题，普通规则用强调色
        self.title_label.setStyleSheet(
            "color: %s; background: transparent;"
            % (c["warn"] if self.priority > 0 else c["accent"]))
        self.body_label.setStyleSheet("color: %s; background: transparent;" % c["fg"])
        self.logs_label.setStyleSheet(
            "color: %s; background: transparent; font-size: 8.5pt;" % c["muted"])
        for btn in getattr(self, "action_buttons", ()):
            if hasattr(btn, "set_theme"):
                btn.set_theme(self._theme)


class InfoCard(_CardBase):
    """空状态 / 正在分析的说明卡：粗标题 + 灰色正文。"""

    def __init__(self, title, body, theme=None, parent=None):
        super().__init__(theme, parent)
        self.title_label = QtWidgets.QLabel(str(title or ""), self)
        self.title_label.setFont(_title_font(self.title_label.font(), 10.0))
        self.body_label = QtWidgets.QLabel(str(body or ""), self)
        self.body_label.setWordWrap(True)
        self.body_label.setTextFormat(QtCore.Qt.PlainText)
        self.body_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.priority = 0
        self.action_buttons = []
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        lay.addWidget(self.title_label)
        lay.addWidget(self.body_label)
        self.set_theme(theme)

    def set_theme(self, theme):
        super().set_theme(theme)
        c = card_colors(self._theme)
        self.title_label.setStyleSheet("color: %s; background: transparent;" % c["fg"])
        self.body_label.setStyleSheet(
            "color: %s; background: transparent; font-size: 9pt;" % c["muted"])


# ======================================================================
# 后台分析
# ======================================================================
class CrashWorker(QtCore.QObject):
    """在 QThread 里跑 load_mods → diff_and_update → from_instance_dir → analyse。

    只回传纯数据（dict/list），不把 Log / Finding 对象带过线程边界 —— 主线程那边
    不需要再碰 core，也不担心 reader 缓存是哪个线程填的。
    """

    finished = QtCore.Signal(object)      # payload: {"logs": n, "findings": [...], "skipped": k}
    failed = QtCore.Signal(str)

    def __init__(self, instance_dir, language=None, parent=None):
        super().__init__(parent)
        self.instance_dir = str(instance_dir)
        self.language = language or i18n.language()

    @QtCore.Slot()
    def run(self):
        try:
            from core.crash_analyser import (
                analyse, diff_and_update, from_instance_dir, load_mods, skipped_rules)
            mods = load_mods(self.instance_dir)
            # 先建上下文（只读），再动快照：diff_and_update **有副作用**（写快照），
            # 只在用户点「开始分析」这一刻调用一次，且不放在 from_instance_dir 之前。
            ctx = from_instance_dir(self.instance_dir, mods=mods)
            ctx.mod_diff = diff_and_update(self.instance_dir, mods)
            findings = analyse(ctx.logs, ctx, language=self.language)
            items = []
            for finding in findings:
                names = []
                for log in finding.logs:
                    name = getattr(log, "file_name", None) or Path(log.path).name
                    if name not in names:
                        names.append(name)
                items.append({
                    "title": finding.reason_name,
                    "message": finding.message,
                    "priority": finding.priority,
                    "logs": names,
                    "actions": [dict(a) for a in (finding.actions or [])],
                })
            payload = {"logs": len(ctx.logs), "findings": items,
                       "skipped": len(skipped_rules()), "language": self.language}
        except Exception as error:                       # 规则/日志损坏都不该炸掉窗口
            self.failed.emit(str(error))
            return
        self.finished.emit(payload)


def _forget_thread(thread):
    _LIVE_THREADS.discard(thread)


# ======================================================================
# 窗口
# ======================================================================
class CrashWindow(QtWidgets.QDialog):
    """崩溃诊断窗口（非模态、单例复用；由 open_crash_window 创建）。"""

    def __init__(self, host=None, theme=None, instance_dir=None):
        super().__init__(host)
        self._host = host
        self._theme = dict(theme) if isinstance(theme, dict) and theme else theme_for(self)
        self._busy = False
        self._thread = None
        self._worker = None
        self.cards = []
        self.skipped_count = _skipped_count()

        self.setWindowTitle(tr("🩺 崩溃诊断"))
        self.setModal(False)
        fit_window(self, 640, 420, 860, 640)

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 10)
        root.setSpacing(8)

        # ---- 顶部一行：实例路径 + 浏览 + 开始分析 + 状态行 ----
        top = QtWidgets.QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        self.path_edit = QtWidgets.QLineEdit(self)
        self.path_edit.setPlaceholderText(
            tr("整合包实例目录（含 mods/ 和 logs/ 的那个文件夹）"))
        self.path_edit.setMinimumWidth(220)
        self.path_edit.returnPressed.connect(self.start_analysis)
        top.addWidget(self.path_edit, 3)

        self.browse_btn = GradientButton("📂", kind="neutral", theme=self._theme,
                                        height=30)
        self.browse_btn.setToolTip(tr("浏览…（选择要诊断的实例目录）"))
        self.browse_btn.clicked.connect(self._browse)
        top.addWidget(self.browse_btn)

        self.analyse_btn = GradientButton(tr("开始分析"), kind="add", theme=self._theme,
                                          height=30)
        self.analyse_btn.setToolTip(tr("读取日志、比对模组快照并跑规则"))
        self.analyse_btn.clicked.connect(self.start_analysis)
        top.addWidget(self.analyse_btn)

        self.status_label = QtWidgets.QLabel(
            trf("尚未分析 · {k} 条规则未启用", k=self.skipped_count), self)
        self.status_label.setWordWrap(True)
        self.status_label.setMinimumWidth(150)
        self.status_label.setMaximumWidth(340)
        top.addWidget(self.status_label, 2)
        root.addLayout(top)

        # ---- 结论卡片（可滚动；滚轮平滑，同设置窗） ----
        self.scroll = SmoothScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.inner = QtWidgets.QWidget()
        self.inner.setObjectName("crashInner")
        self.cards_layout = QtWidgets.QVBoxLayout(self.inner)
        self.cards_layout.setContentsMargins(0, 0, 6, 0)
        self.cards_layout.setSpacing(CARD_GAP)
        self.cards_layout.addStretch(1)
        self.scroll.setWidget(self.inner)
        root.addWidget(self.scroll, 1)

        # ---- 底部：打开实例日志文件夹 + 关闭（同设置窗的「✕ 关闭」，改完即生效） ----
        bar = QtWidgets.QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        self.open_logs_btn = GradientButton(tr("📂 打开日志文件夹"), kind="neutral",
                                            theme=self._theme, height=30)
        # 和主界面那颗同名按钮（本工具会话日志）不是一回事，tooltip 里说清楚，
        # 否则用户以为诊断窗里能翻到崩溃分析自己的记录
        self._logs_tip = tr("打开这个 MC 实例的 logs 文件夹。"
                            "不是主界面「执行日志」里的那份（那是本工具自己的会话日志）")
        self.open_logs_btn.clicked.connect(self._open_logs_folder)
        bar.addWidget(self.open_logs_btn)
        bar.addStretch(1)
        self.close_btn = QtWidgets.QPushButton(tr("✕ 关闭"), self)
        look.style_button(self.close_btn, "neutral")
        self.close_btn.clicked.connect(self.close)
        bar.addWidget(self.close_btn)
        root.addLayout(bar)

        # 路径一变就跟着变可用性：set_instance_dir / 浏览 / 手输 都走 textChanged
        self.path_edit.textChanged.connect(self._refresh_open_logs_btn)

        self._apply_style()
        self.set_instance_dir(instance_dir)
        self._refresh_open_logs_btn()
        self._add_info(tr("先选择实例目录"), tr(
            "点开上方的「📂」选一个整合包实例（就是那个有 mods/ 和 logs/ 的文件夹），"
            "然后点「开始分析」。分析在后台线程跑，窗口不会卡住。"))

    # ---------------- 对外 ----------------
    def set_instance_dir(self, path):
        """填路径；None 表示不改（单例复用时别把用户填的清掉）。

        ⚠ 分析进行中不许改：否则 A 的分析结果会渲染在 B 的路径下面
        （实测：分析 A 时从路径卡点开诊断窗并带入 B，最后显示「B 的路径 + A 的错误」）。
        """
        if path is None:
            return
        if getattr(self, "_busy", False):
            return
        self.path_edit.setText(str(path))

    def set_theme(self, theme):
        """主窗口切了主题且这个窗口还开着时跟着换（幂等）。"""
        if not isinstance(theme, dict) or not theme:
            return
        self._theme = dict(theme)
        self._apply_style()
        for widget in (self.browse_btn, self.analyse_btn, self.open_logs_btn):
            widget.set_theme(self._theme)
        for card in self.cards:
            card.set_theme(self._theme)

    def wait_for_worker(self, ms=10000):
        """等后台线程结束（测试 / 退出前用）。没有线程就直接返回 True。"""
        thread = self._thread
        if thread is None:
            return True
        try:
            return bool(thread.wait(int(ms)))
        except RuntimeError:                 # 底层对象已经销毁
            return True

    def is_analysing(self):
        """后台分析还在跑吗？主窗口的忙态判定要问这一句（见 busy_task_name）。"""
        if getattr(self, "_busy", False):
            return True
        thread = getattr(self, "_thread", None)
        try:
            return thread is not None and bool(thread.isRunning())
        except RuntimeError:
            return False

    def wait_all_workers(self, ms=3000):
        """退出前把所有还在跑的分析线程收掉（模块级登记，可能不止本窗口一个）。"""
        ok = self.wait_for_worker(ms)
        for thread in list(_LIVE_THREADS):
            try:
                thread.wait(int(ms))
            except RuntimeError:
                pass
            _LIVE_THREADS.discard(thread)
        return ok

    # ---------------- 样式 ----------------
    def _apply_style(self):
        th = self._theme
        bg = th.get("bg", "#f0f0f0")
        fg = th.get("fg", "#000000")
        muted = th.get("muted_fg", "#6b6b6b")
        entry_bg = th.get("entry_bg", "#ffffff")
        entry_fg = th.get("entry_fg", "#000000")
        edge = look.entry_border(th)
        sel_bg = th.get("text_sel_bg", "#bcdcff")
        sel_fg = th.get("text_sel_fg", "#0b2b45")
        self.setStyleSheet(look.button_rules(th) + f"""
            QDialog {{ background: {bg}; }}
            QLabel {{ color: {fg}; }}
            QLineEdit {{
                background: {entry_bg}; color: {entry_fg};
                border: 1px solid {edge}; border-radius: 10px; padding: 0 9px;
                min-height: 28px; max-height: 28px;
                selection-background-color: {sel_bg}; selection-color: {sel_fg};
            }}
            QScrollArea {{ background: transparent; }}
            QWidget#crashInner {{ background: transparent; }}
        """)
        self.status_label.setStyleSheet(
            "color: %s; background: transparent; font-size: 9pt;" % muted)

    # ---------------- 卡片操作 ----------------
    def _clear_cards(self):
        for card in self.cards:
            self.cards_layout.removeWidget(card)
            card.setParent(None)
            card.deleteLater()
        self.cards = []

    def _add_widget(self, widget):
        # 末尾永远留一根 stretch：卡片按顺序插在它前面
        self.cards_layout.insertWidget(max(0, self.cards_layout.count() - 1), widget)
        self.cards.append(widget)
        self._fade_in(widget)

    def _add_info(self, title, body):
        self._add_widget(InfoCard(title, body, self._theme, self.inner))

    def _add_card(self, item):
        self._add_widget(FindingCard(item, self._theme, self.inner))

    def _fade_in(self, widget):
        """卡片淡入：时长乘 fx.anim_scale()，特效关闭（0）时直接到位。"""
        if not self.isVisible():
            return
        try:
            scale = float(fx.anim_scale())
        except Exception:
            scale = 1.0
        if scale <= 0.0:
            return
        try:
            effect = QtWidgets.QGraphicsOpacityEffect(widget)
            widget.setGraphicsEffect(effect)
            anim = FrameAnim(widget)
            anim.setDuration(max(1, int(round(150.0 * scale))))
            anim.setEasingCurve(QtCore.QEasingCurve.OutCubic)
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.valueChanged.connect(
                lambda value, e=effect: e.setOpacity(float(value)))
            anim.finished.connect(lambda w=widget: w.setGraphicsEffect(None))
            widget._fade_anim = anim          # 挂在卡片上，动画期间不被回收
            anim.start()
        except Exception:
            pass

    # ---------------- 交互 ----------------
    def _browse(self):
        path = QtWidgets.QFileDialog.getExistingDirectory(
            self, tr("选择整合包实例目录"), self.path_edit.text() or str(Path.home()))
        if path:
            self.path_edit.setText(path)

    def _refresh_open_logs_btn(self, *_):
        """路径为空就置灰（同 CrashLink：置灰时把原因写进 tooltip）。

        只看"有没有填"，不看"填得对不对"：路径有效与否等点了才知道，
        在这里去 stat 一遍只会让用户每敲一个字就卡一下。

        ⚠ 分析中（_busy）**不禁用**这颗：它只读，不改任何状态，
        而分析期间恰恰是用户最想自己翻一眼日志的时候。这也是它没进 _set_busy 的原因。
        """
        has_path = bool(self.path_edit.text().strip())
        self.open_logs_btn.setEnabled(has_path)
        self.open_logs_btn.setToolTip(self._logs_tip if has_path
                                      else tr("先选择实例目录"))

    def _open_logs_folder(self):
        """打开这个 MC 实例的 logs 文件夹（只读，不改分析状态）。

        logs 还没生成是常态（游戏没启动过），这时退一步打开实例根目录并说明原因 ——
        直接弹「不存在」会让用户以为按钮坏了。实例根目录也不在才真报错。
        """
        path = self.path_edit.text().strip()
        if not path:
            return
        root = Path(path)
        target = logs_folder(path)
        note = ""
        if target is None:
            if not root.is_dir():
                QtWidgets.QMessageBox.warning(self, tr("错误"), trp("⚠ 目录不存在：{0}", path))
                return
            target = root
            note = trp("日志文件夹还没生成，已打开实例目录：{0}", root)
        try:
            if sys.platform == "win32":
                os.startfile(str(target))
            else:
                import subprocess
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open",
                                  str(target)])
        except Exception as error:
            QtWidgets.QMessageBox.critical(
                self, tr("错误"), trp("无法打开文件夹：{0}", error))
            return
        # 打开成功才提示：失败时状态行留着上一次的分析结果，别被一句"已打开"盖掉
        if note:
            self.status_label.setText(note)

    def _set_busy(self, busy):
        self._busy = bool(busy)
        self.analyse_btn.setEnabled(not busy)
        self.browse_btn.setEnabled(not busy)
        self.path_edit.setReadOnly(busy)
        self.analyse_btn.setText(tr("正在分析…") if busy else tr("开始分析"))

    def _show_invalid(self, reason):
        self._clear_cards()
        self._add_info(tr("❌ 不是有效的整合包实例"),
                       trp("原因：{0}。请选择包含 mods/、config/ 和日志的实例根目录。",
                           reason))
        self.status_label.setText(trp("⚠ 路径无效：{0}", reason))

    @QtCore.Slot()
    def start_analysis(self):
        """点「开始分析」：校验路径 → 起后台线程。分析期间重复点击直接忽略。"""
        if self._busy:
            return
        path = self.path_edit.text().strip()
        if not path:
            self._show_invalid(tr("还没填实例路径"))
            return
        try:
            from core.instance_check import is_valid_instance
            valid, reason, _details = is_valid_instance(path)
        except Exception as error:                 # 校验本身出错也按路径无效处理
            self._show_invalid(str(error))
            return
        if not valid:
            self._show_invalid(tr(reason))
            return

        self._set_busy(True)
        self._clear_cards()
        self.status_label.setText(tr("正在读取日志并跑规则…"))
        self._add_info(tr("正在分析…"),
                       tr("正在收集日志、比对模组快照并跑规则，请稍候。"))

        thread = QtCore.QThread()                  # 不挂 parent：窗口销毁也不能带走它
        worker = CrashWorker(path, i18n.language())
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_analysis_done)
        worker.failed.connect(self._on_analysis_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)     # 窗口先没了也照样回收线程对象
        thread.finished.connect(self._on_thread_finished)
        thread.finished.connect(lambda t=thread: _forget_thread(t))
        _LIVE_THREADS.add(thread)
        self._thread, self._worker = thread, worker
        thread.start()

    # ---------------- 线程回包 ----------------
    @QtCore.Slot()
    def _on_thread_finished(self):
        # 线程对象由 thread.finished → thread.deleteLater 回收（见 start_analysis）；
        # 这里只放掉引用。不在窗口销毁时调用也没关系，模块级 _LIVE_THREADS 兜着。
        self._thread = None
        self._worker = None

    @QtCore.Slot(object)
    def _on_analysis_done(self, payload):
        if not self._busy:
            return                                  # 窗口早已收尾/重置
        self._set_busy(False)
        data = payload if isinstance(payload, dict) else {}
        logs_n = int(data.get("logs") or 0)
        items = list(data.get("findings") or [])
        self.skipped_count = int(data.get("skipped") or self.skipped_count)

        self._clear_cards()
        if logs_n <= 0:
            self._add_info(tr("📭 这个实例里没有日志"), tr(
                "没找到 logs/latest.log、crash-reports/crash-*.txt 或 hs_err_pid*.log。"
                "先启动一次游戏（最好让它自然崩溃一次）再来诊断。"))
        elif not items:
            self._add_info(tr("🤔 没有命中任何已知原因"), trf(
                "已把日志跑过所有已启用的规则（另有 {s} 条未启用），没有匹配上任何已知崩溃原因。"
                "可以在完整日志里搜 java.lang.Exception、查看 hs_err 文件，或把日志发出来人工看。",
                s=self.skipped_count))
        for item in items:
            self._add_card(item)
        self.status_label.setText(status_text(logs_n, len(items), self.skipped_count))
        self._log(trp("崩溃诊断：{0}",
                      status_text(logs_n, len(items), self.skipped_count)))

    @QtCore.Slot(str)
    def _on_analysis_failed(self, message):
        if not self._busy:
            return
        self._set_busy(False)
        self._clear_cards()
        self._add_info(tr("❌ 分析失败"), str(message or tr("未知错误")))
        self.status_label.setText(tr("分析失败，详情见下方"))
        self._log(trp("❌ 崩溃诊断失败：{0}", message), "ERROR")

    def _log(self, message, level="INFO"):
        """顺手写进主窗口的执行日志（宿主可能不是主窗口，失败就算了）。"""
        host = self._host
        fn = getattr(host, "log", None)
        try:
            if callable(fn):
                fn(message, level)
        except Exception:
            pass

    # ---------------- 生命周期 ----------------
    def closeEvent(self, event):
        """关窗只是隐藏：分析线程照常收尾，结果回到隐藏的窗口（下次打开还在）。

        QDialog 默认 close 就是 hide，这里显式依赖这一点 —— 窗口对象由宿主
        `_crash_win` 持有并复用，下次点按钮只 show，不重建。
        """
        super().closeEvent(event)


# ======================================================================
# 单一入口
# ======================================================================
def open_crash_window(host, theme=None, instance_dir=None):
    """打开 / 唤起崩溃诊断窗口（单例：已经开着就聚焦，不重复开）。

    host 一般是 QtMainWindow（窗口会作为它的子窗口，跟着主题和生命周期走）；
    theme 不给就从 host 继承。
    """
    win = getattr(host, "_crash_win", None) if host is not None else None
    if win is not None:
        try:
            win.set_theme(theme if isinstance(theme, dict) and theme else theme_for(win))
            win.set_instance_dir(instance_dir)
            if not win.isVisible():
                win.show()
            win.raise_()
            win.activateWindow()
            return win
        except RuntimeError:                    # 底层 C++ 对象已经销毁
            if host is not None:
                host._crash_win = None

    theme_dict = theme if isinstance(theme, dict) and theme else theme_for(host)
    win = CrashWindow(host, theme_dict, instance_dir)
    if host is not None:
        try:
            host._crash_win = win
        except Exception:
            pass
    win.show()
    win.raise_()
    win.activateWindow()
    return win
