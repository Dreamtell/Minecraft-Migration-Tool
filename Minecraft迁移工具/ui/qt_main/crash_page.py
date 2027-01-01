# ui/qt_main/crash_page.py
"""Qt「崩溃诊断」独立窗口：把 core/crash_analyser 的结论渲染成卡片。

为什么是独立窗口
    规则引擎是**纯文件分析**（读 logs/、crash-reports/、hs_err_pid*.log 和 mods/ 元数据），
    和迁移流程没有依赖关系，所以不做成药丸页签、也不内嵌在路径卡下面；从顶栏
    「🩺 崩溃诊断」或源路径卡里的「诊断这个实例的崩溃 ›」打开，与「设置」「查看历史」
    同一套窗口体系：**非模态、单例**（已经开着就 raise + activate，不重复开）。

线程
    分析要筛选本次故障日志、扫 jar、执行离线规则，绝不能占主线程：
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
import html as _html
import json as _json
import os
import re as _re
import subprocess as _subprocess
import sys
from pathlib import Path

_QT_DIR = Path(__file__).resolve().parent.parent.parent / "_qt"
if _QT_DIR.is_dir() and str(_QT_DIR) not in sys.path:
    sys.path.insert(0, str(_QT_DIR))

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

from ui.qt_frame_anim import FrameAnim, TransitionInput, draw_slide  # noqa: E402
from ui import qt_gpu
from ui.qt_button_icons import IconButton  # noqa: E402
from ui.qt_data_colors import DataLabel, colored_html, ink
from ui import qt_button_icons as icons
from ui.qt_mod_style import SingleLineLabel
from ui.qt_main import fonts, look  # noqa: E402
from ui.qt_main.crash_detail import CrashDetail, DetailSlide  # noqa: E402
from ui.qt_main.dialog_style import theme_for  # noqa: E402
from ui.qt_main.grad_button import GradientButton, tk  # noqa: E402
from ui.qt_main.smooth import SmoothList, SmoothScrollArea  # noqa: E402
from ui.qt_win import fit_window  # noqa: E402
from ui.qt_scenery import Scenery  # noqa: E402
from utils import fx, i18n  # noqa: E402
from utils.i18n import tr, trf, trp  # noqa: E402

# 动作 → 处理函数（处理函数签名：handler(窗口, action_dict)）。
# 目前**没有**任何可用落点：core 只产出描述，Tk 和 Qt 都还没接上「定位缺失的类」
# 「在 mods 里搜索」，所以保持为空 —— 卡片上就不画按钮，而不是画一个点不动的。
ACTION_HANDLERS = {}

# 正在跑的线程（模块级持有，窗口销毁也不会把 running 的 QThread 一起带走）
_LIVE_THREADS = set()

CARD_RADIUS = 12
CARD_GAP = 10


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
    fg = th.get("fg") or "#000000"
    dark = look.is_dark(th)
    return {
        "bg": "#202b3c" if dark else "#ffffff",
        "edge": "#344359" if dark else "#d7e1ee",
        "fg": fg,
        "muted": "#b1c1d6" if dark else "#51647e",
        "accent": "#89c3ff" if dark else "#175cb5",
        "warn": "#ffc56e" if dark else "#9a500a",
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


# 只移除规则的排版标签，保留 Java 堆栈中的 <init>、<clinit> 以及版本比较符。
_HTML_TAG_RE = _re.compile(r"</?(?:strong|span|code|b|i|em|a)(?:\s[^>]*)?>", _re.I)
_REPORT_PARTS = _re.compile(f"({_HTML_TAG_RE.pattern}|<br\\s*/?>)", _re.I)


def _report_html(body, theme, fail):
    """只给规则正文中的数据片段上色。已有强调色、链接和复制原文不动。"""
    result = []
    roles = []
    for i, part in enumerate(_REPORT_PARTS.split(body)):
        if not part:
            continue
        if i % 2:  # 分隔符只包含已知的行内标签和换行。
            if part.startswith("</"):
                if roles:
                    roles.pop()
            elif not part.lower().startswith("<br"):
                part = part.replace("style='color: red;'", f"style='color: {fail};'")
                roles.append("keep" if part.startswith("<a") or "style=" in part else "inline")
            result.append(part)
            continue
        value = _html.unescape(part)
        if "keep" in roles:
            result.append(_html.escape(value))
        elif value.rstrip().endswith((":", "：")):
            # 英文参数名可能包含空格，整段是同一个字段。
            result.append(colored_html(value, theme, data_kind="key"))
        elif roles or _re.search(r"[\d.:：=\\/]", value):
            html = colored_html(value, theme)
            if roles and "<span" not in html:
                html = colored_html(value, theme, data_kind="id")
            result.append(html)
        else:
            # 保留叙述句的原色，避免把普通说明中的游戏名称标成参数。
            result.append(_html.escape(value))
    return "".join(result)


def strip_html(text):
    """把 RichText 规则消息转成干净纯文本，供「复制诊断报告」使用。"""
    s = str(text or "").replace("\r\n", "\n")
    s = _re.sub(r"<br\s*/?>", "\n", s, flags=_re.IGNORECASE)
    s = _HTML_TAG_RE.sub("", s)
    return _html.unescape(s).strip()


def _selection_text(data):
    """只展示文件名；同一份说明用于界面、无障碍描述和复制报告。"""
    selection = data.get("selection") or {}
    reasons = {
        "manual": tr("手动指定"), "referenced": tr("日志明确引用的报告"),
        "report": tr("最近的故障报告"), "latest": tr("最近运行日志"),
        "companion": tr("同次运行的日志"), "fallback": tr("补充异常线索"),
        "launcher": tr("启动器日志"), "script": tr("相关脚本日志"),
        "archive": tr("最近可读的归档日志"),
    }
    summary, details = [], []
    for source in selection.get("sources") or ():
        notes = [reasons.get(source["reason"], tr("本次日志"))]
        if source.get("normal_stop"):
            notes.append(tr("检测到正常停止标记"))
        if source.get("session_trimmed"):
            notes.append(tr("仅最后一次启动"))
        if source.get("truncated"):
            notes.append(tr("仅读取首尾"))
        if source.get("focused"):
            notes.append(tr("已定位末次致命异常"))
        details.append("%s  ·  %s" % (source.get("label", source["name"]), " · ".join(notes)))
    if selection.get("ignored"):
        summary.append(trf("已跳过 {n} 份", n=selection["ignored"]))
    if selection.get("unreadable"):
        summary.append(trf("{n} 份无法读取", n=selection["unreadable"]))
    return "  ·  ".join(details[:1] + summary), "\n".join(details + summary)


def _empty_conclusion(data):
    """无命中时，报告和窗口给出同一个结论，避免把正常退出写成未知崩溃。"""
    if not data.get("logs"):
        return (tr("📭 这个实例里没有日志"),
                tr("没有找到可读的游戏日志。请检查实例路径，或直接添加日志、崩溃报告和 .log.gz 文件。"))
    if (data.get("selection") or {}).get("normal_stop"):
        return (tr("最近一次运行已正常退出"),
                tr("检测到正常停止标记，没有把之前的故障当作本次崩溃。要排查之前的问题，请直接添加当时的报告或日志。"))
    return (tr("🤔 没有命中任何已知原因"),
            tr("所选日志没有足够的崩溃线索。若游戏之后又启动过，请直接添加出错时的崩溃报告或历史日志。"))


def _plain_finding(item, mode="both"):
    """单卡跟随阅读模式；复制全报告时始终包括两种解读。"""
    plain = strip_html(item.get("plain_message"))
    title = str(item.get("title") or "")
    plain_title = str(item.get("plain_title") or "").strip()
    if mode != "tech" and plain_title:
        title = f"{plain_title} ({title})"
    lines = [title]
    if item.get("kind") == "health":
        lines.append(tr("仅检查当前实例，不一定与本次崩溃有关"))
    elif item.get("kind") == "context":
        lines.append(tr("补充线索，结合首条结论查看"))
    if item.get("logs"):
        lines.append(trp("相关日志: {0}", ", ".join(dict.fromkeys(item["logs"]))))
    if mode != "tech" and plain:
        lines.extend([tr("[大白话]"), plain])
    if mode != "plain" or not plain:
        body = strip_html(item.get("message"))
        if body:
            lines.extend([tr("[专业详情]"), body])
    return "\n".join(lines)


def format_plain_report(payload):
    """把一次分析结果格式化成可直接粘贴求助/发帖的纯文本诊断报告（含大白话与专业详情）。"""
    data = payload if isinstance(payload, dict) else {}
    lines = []
    env = data.get("env") or {}
    env_bits = []
    if env.get("mc_version"):
        env_bits.append("MC %s" % env["mc_version"])
    if env.get("loader"):
        ver = (" %s" % env["loader_version"]) if env.get("loader_version") else ""
        env_bits.append("%s%s" % (env["loader"], ver))
    if env.get("java_version"):
        env_bits.append("Java %s" % env["java_version"])
    if env.get("mods_count"):
        env_bits.append("Mods: %d" % int(env["mods_count"]))
    if env.get("renderer"):
        env_bits.append("GPU: %s" % env["renderer"])

    findings = data.get("findings") or ()
    lines.append("=== " + tr("Minecraft 崩溃诊断报告") + " ===")
    if env_bits:
        lines.append(trp("环境: {0}", " | ".join(env_bits)))
    lines.append(trf("统计: 已分析 {n} 个日志 · 命中 {m} 条结论",
                     n=int(data.get("logs") or 0), m=len(findings)))
    _, details = _selection_text(data)
    if details:
        lines.extend([tr("本次日志") + ":", details])
    overview = data.get("overview_plain")
    if isinstance(overview, dict) and overview.get("message"):
        lines.extend(["", tr("【大白话速览】"), strip_html(overview["message"])])
    if not findings:
        lines.extend(["", *_empty_conclusion(data)])
    for idx, item in enumerate(findings, 1):
        lines.extend(["", f"[{idx}] " + _plain_finding(item)])
    return "\n".join(lines).strip() + "\n"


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
    """这个实例的 logs 或 crash-reports 目录（Path），找不到返回 None。

    布局以 core/crash_analyser/logs.py 的 collect_logs 为准：优先 <实例>/logs，
    其次 <实例>/.minecraft/logs；如果传入路径本身就是 logs / crash-reports / crash-report，
    直接返回它自己；若只有 crash-reports 文件夹，也回退打开它。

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
    if root.is_file():
        return root.parent if root.parent.is_dir() else None
    if root.is_dir() and root.name.lower() in ("logs", "crash-reports", "crash-report"):
        return root
    for folder in (
        root / "logs",
        root / ".minecraft" / "logs",
        root / "crash-reports",
        root / "crash-report",
        root / ".minecraft" / "crash-reports",
        root / ".minecraft" / "crash-report",
    ):
        if folder.is_dir():
            return folder
    return None


# ======================================================================
# 路径卡里的小链接
# ======================================================================
class CrashLink(QtWidgets.QPushButton):
    """「诊断这个实例的崩溃 ›」：只包住文字本身的小链接按钮，跟着主题换色。

    没填路径时由 `set_path_available("")` 置灰，悬停提示对应的空路径文案；
    水平 SizePolicy 设为 Fixed，避免放进 QVBoxLayout 后被拉成一整行导致点右边空白也触发。
    """

    _hover_accent = True

    def __init__(self, parent=None, theme=None, on_click=None, empty_tip=None):
        super().__init__(tr("诊断这个实例的崩溃 ›"), parent)
        self._empty_tip = empty_tip or "先选择旧版整合包路径"
        self.setObjectName("crashLink")
        self.setFlat(True)
        self.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        self.setMinimumHeight(int(round(tk(22))))
        self.setToolTip(tr(self._empty_tip))
        if on_click is not None:
            self.clicked.connect(lambda _=False: on_click())
        self.set_theme(theme)

    def set_theme(self, theme):
        c = card_colors(theme)
        hover = c["accent"]
        self.setStyleSheet(
            "QPushButton#crashLink { background: transparent; border: none; padding: 0;"
            " text-align: left; color: %s; font-size: 9pt; }"
            "QPushButton#crashLink:hover { color: %s; text-decoration: underline; }"
            "QPushButton#crashLink:disabled { color: %s; text-decoration: none; }"
            % (c["accent"], hover, c["muted"]))
        self.adjustSize()

    def set_path_available(self, path):
        """路径非空才能点（是否**有效**交给打开的窗口去判断，和按钮可用性无关）。"""
        has_path = bool(str(path or "").strip())
        self.setEnabled(has_path)
        self.setToolTip("" if has_path else tr(self._empty_tip))


def make_crash_link(parent, theme=None, on_click=None, empty_tip=None):
    """给主界面路径卡用的文字链接。"""
    return CrashLink(parent, theme=theme, on_click=on_click, empty_tip=empty_tip)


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


# 展示模式：both（大白话 + 专业详情，默认）、plain（仅大白话）、tech（仅专业详情）
DISPLAY_MODES = ("both", "plain", "tech")


class _ReportBody(QtWidgets.QLabel):
    """报告正文在卡片创建后固定。滚动区反复试算宽度时复用富文本高度。"""

    def __init__(self, parent):
        self._heights = {}
        super().__init__(parent)
        self.setTextFormat(QtCore.Qt.RichText)
        self.setWordWrap(True)
        self.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)

    def heightForWidth(self, width):
        if width not in self._heights:
            if len(self._heights) >= 16:
                self._heights.clear()
            self._heights[width] = super().heightForWidth(width)
        return self._heights[width]

    def changeEvent(self, event):
        self._heights.clear()
        super().changeEvent(event)


def _detail_button(parent, label):
    button = IconButton(label, parent)
    button.setAutoDefault(False)
    button.setProperty("diagnostic", True)
    button.setObjectName("crashDetailButton")
    button.setCursor(QtCore.Qt.PointingHandCursor)
    return button


class FindingCard(_CardBase):
    """一条命中结论：标题 + 大白话解读区 + 专业详情正文（RichText）+ 相关日志 + 动作按钮。"""

    copy_requested = QtCore.Signal(str)

    def __init__(self, item, theme=None, parent=None, display_mode="both", *, overview=False):
        super().__init__(theme, parent)
        self.setProperty("overview", overview)
        self._item = item
        self.priority = int(item.get("priority") or 0)
        self._display_mode = display_mode if display_mode in DISPLAY_MODES else "both"
        self._has_plain = bool(str(item.get("plain_message") or "").strip())

        self.title_label = DataLabel(str(item.get("title") or ""), self)
        self.title_label.setWordWrap(True)
        self.title_label.setFont(_title_font(self.title_label.font()))

        self.plain_title_label = DataLabel(self)
        self.plain_title_label.setWordWrap(True)
        self.plain_title_label.setFont(_title_font(self.plain_title_label.font(), 10.0))
        plain_title = str(item.get("plain_title") or "").strip()
        if plain_title:
            self.plain_title_label.setText(trp("💬 大白话：{0}", plain_title))
        else:
            self.plain_title_label.hide()

        self.plain_body_label = _ReportBody(self)
        self._plain_text = rich_text(item.get("plain_message"))

        self.plain_box = QtWidgets.QFrame(self)
        self.plain_box.setObjectName("crashPlainBox")
        plain_lay = QtWidgets.QVBoxLayout(self.plain_box)
        plain_lay.setContentsMargins(10, 8, 10, 8)
        plain_lay.setSpacing(4)
        if plain_title:
            plain_lay.addWidget(self.plain_title_label)
        plain_lay.addWidget(self.plain_body_label)

        self.tech_header_label = QtWidgets.QLabel(tr("专业详情"), self)
        self.tech_header_label.setFont(_title_font(self.tech_header_label.font(), 9.0))

        self.body_label = _ReportBody(self)
        self._tech_text = rich_text(item.get("message"))
        self.logs_label = DataLabel(self)
        self.logs_label.setWordWrap(True)
        names = [str(n) for n in (item.get("logs") or []) if str(n or "").strip()]
        if item.get("kind") == "health":
            self.logs_label.setText(tr("仅检查当前实例，不一定与本次崩溃有关"))
        elif names:
            prefix = tr("补充线索，结合首条结论查看") + "  ·  " if item.get("kind") == "context" else ""
            self.logs_label.setText(prefix + trp("相关日志：{0}", "、".join(dict.fromkeys(names))))
        else:
            self.logs_label.hide()

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(9)
        header = QtWidgets.QHBoxLayout()
        header.addWidget(self.title_label, 1)
        self.copy_btn = IconButton(tr("📋 复制总览") if overview else tr("📋 复制本条"), self)
        self.copy_btn.setAutoDefault(False)
        self.copy_btn.setProperty("diagnostic", True)
        self.copy_btn.setObjectName("crashCopyCard")
        self.copy_btn.setToolTip(tr("仅复制这张卡片当前显示的内容"))
        self.copy_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.copy_btn.clicked.connect(self._copy_card)
        header.addWidget(self.copy_btn)
        if not overview:
            self.detail_btn = _detail_button(self, tr("ℹ 查看详情"))
            header.addWidget(self.detail_btn)
        lay.addLayout(header)
        lay.addWidget(self.plain_box)
        lay.addWidget(self.tech_header_label)
        lay.addWidget(self.body_label)
        if self.logs_label.text():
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

        self.set_display_mode(self._display_mode)
        self.set_theme(theme)

    def _copy_card(self):
        if self.property("overview"):
            text = self.title_label.text() + "\n" + strip_html(self._item.get("message"))
        else:
            text = _plain_finding(self._item, self._display_mode)
        self.copy_requested.emit(text)

    def set_display_mode(self, mode):
        """切换单张卡片的显示模式：both / plain / tech。"""
        mode = mode if mode in DISPLAY_MODES else "both"
        self._display_mode = mode
        show_plain = self._has_plain and mode in ("both", "plain")
        show_tech = (mode in ("both", "tech")) or (not self._has_plain)
        # 构造时让可见子控件随卡片一起显示，避免样式生效前提前排版。
        for widget, visible in ((self.plain_box, show_plain),
                                (self.tech_header_label, show_plain and show_tech),
                                (self.body_label, show_tech)):
            if widget.isHidden() == visible:
                widget.setVisible(visible)

    def set_theme(self, theme):
        super().set_theme(theme)
        c = card_colors(self._theme)
        dark = look.is_dark(self._theme)
        plain_bg = _mix(c["bg"], c["accent"], 0.14 if dark else 0.08)
        for label in (self.title_label, self.plain_title_label, self.logs_label):
            label.set_theme(self._theme)
        for label, body in ((self.plain_body_label, self._plain_text), (self.body_label, self._tech_text)):
            label.setText(_report_html(body, self._theme, c["fail"]))
        # 高优先级（>0）用警示色标标题，普通规则用强调色
        self.title_label.setStyleSheet(
            "color: %s; background: transparent;"
            % (c["warn"] if self.priority > 0 and not self.property("overview") else c["accent"]))
        self.plain_box.setStyleSheet(
            "QFrame#crashPlainBox { background: %s; border: none; border-radius: 8px; }"
            % plain_bg)
        self.plain_title_label.setStyleSheet("color: %s; background: transparent;" % c["accent"])
        self.plain_body_label.setStyleSheet("color: %s; background: transparent;" % c["fg"])
        self.tech_header_label.setStyleSheet("color: %s; background: transparent;" % c["muted"])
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
        self.title_label = DataLabel(str(title or ""), self)
        self.title_label.setWordWrap(True)
        self.title_label.setFont(_title_font(self.title_label.font(), 10.0))
        self.body_label = DataLabel(str(body or ""), self)
        self.body_label.setWordWrap(True)
        self.body_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.priority = 0
        self.action_buttons = []
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(22, 22, 22, 22)
        lay.setSpacing(10)
        self.title_label.setAlignment(QtCore.Qt.AlignCenter)
        self.body_label.setAlignment(QtCore.Qt.AlignCenter)
        lay.addWidget(self.title_label)
        lay.addWidget(self.body_label)
        self.set_theme(theme)

    def set_theme(self, theme):
        super().set_theme(theme)
        c = card_colors(self._theme)
        self.title_label.set_theme(self._theme)
        self.body_label.set_theme(self._theme)
        self.title_label.setStyleSheet("color: %s; background: transparent;" % c["fg"])
        self.body_label.setStyleSheet(
            "color: %s; background: transparent; font-size: 9pt;" % c["muted"])
        for scene in self.findChildren(Scenery):
            scene.set_theme(self._theme)


# ======================================================================
# 后台分析（独立子进程隔离 GIL，彻底避免拖卡主界面动态视频背景）
# ======================================================================
CRASH_SUBPROCESS_ARG = "--crash-analyse"


def run_analysis_payload(instance_dir="", language=None, custom_files=None):
    """仅进程内回退时才需要在界面进程加载分析引擎。"""
    from core.crash_analyser.runner import run_analysis_payload as run

    return run(instance_dir, language, custom_files)


def _analysis_subprocess_cmd():
    """返回拉起崩溃分析独立子进程的命令与工作目录；不可用时返回 (None, None)。"""
    app_root = Path(__file__).resolve().parents[2]
    if getattr(sys, "frozen", False):
        return [sys.executable, CRASH_SUBPROCESS_ARG], str(app_root)
    app_py = app_root / "app.py"
    if not app_py.is_file():
        return None, None
    # 直接启动分析引擎，跳过界面依赖和单实例锁。
    code = (
        "import sys; sys.path.insert(0, %r); "
        "from core.crash_analyser.runner import run_analysis_subprocess_cli; "
        "raise SystemExit(run_analysis_subprocess_cli())"
    ) % str(app_root)
    return [sys.executable, "-c", code], str(app_root)


def _run_analysis_in_subprocess(instance_dir, language, custom_files):
    """在独立子进程中运行分析；子进程本身不可拉起时返回 None 交由调用方回退进程内执行。"""
    cmd, cwd = _analysis_subprocess_cmd()
    if not cmd:
        return None
    req_bytes = _json.dumps({
        "instance_dir": instance_dir,
        "language": language,
        "custom_files": list(custom_files or ()),
    }, ensure_ascii=False).encode("utf-8")
    creationflags = getattr(_subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    try:
        proc = _subprocess.run(
            cmd,
            input=req_bytes,
            stdout=_subprocess.PIPE,
            stderr=_subprocess.PIPE,
            cwd=cwd,
            env=env,
            creationflags=creationflags,
            timeout=120,
        )
    except Exception:
        return None
    raw_out = (proc.stdout or b"").strip()
    if not raw_out:
        return None
    try:
        resp = _json.loads(raw_out.decode("utf-8", errors="replace"))
    except Exception:
        return None
    if not isinstance(resp, dict) or "ok" not in resp:
        return None
    return resp


class CrashWorker(QtCore.QObject):
    """在 QThread 里调度崩溃分析（优先独立子进程隔离 GIL，彻底不卡主界面视频背景）。

    支持三种输入组合：
      1. 只给整合包实例目录（原路径）→ 扫 mods + 快照差分 + 收集 logs/crash-reports/hs_err；
      2. 给 crash-reports / logs / 散装日志目录或单个文件 → 不强求 mods/config，有就自动反推；
      3. 给自定义文件/目录列表 custom_files → 只用自选来源。目录各取一组，手选文件逐一保留。

    为什么优先独立子进程：
      扫描几百个 mod JAR（zipfile 纯 Python 解析）与几十条日志正则会连续霸占 Python GIL
      长达 2~5 秒，把同进程主线程的 60fps 动态视频背景绘制拖卡。放在独立子进程里运行，
      主进程 QThread 只在 OS 层面阻塞等待管道返回（自动释放 GIL），主界面丝滑不掉帧。
      若子进程因极端环境无法拉起，自动静默回退到进程内 `run_analysis_payload`。
    """

    finished = QtCore.Signal(object)      # payload: {"logs": n, "findings": [...], "skipped": k}
    failed = QtCore.Signal(str)

    def __init__(self, instance_dir="", language=None, custom_files=None, parent=None,
                 use_subprocess=True):
        super().__init__(parent)
        self.instance_dir = str(instance_dir or "").strip()
        self.custom_files = [str(p) for p in (custom_files or ()) if str(p or "").strip()]
        self.language = language or i18n.language()
        self.use_subprocess = bool(use_subprocess)

    @QtCore.Slot()
    def run(self):
        try:
            if self.use_subprocess:
                resp = _run_analysis_in_subprocess(
                    self.instance_dir, self.language, self.custom_files
                )
                if resp is not None:
                    if resp.get("ok"):
                        self.finished.emit(resp.get("payload") or {})
                    else:
                        self.failed.emit(str(resp.get("error") or tr("未知错误")))
                    return
            payload = run_analysis_payload(
                instance_dir=self.instance_dir,
                language=self.language,
                custom_files=self.custom_files,
            )
        except Exception as error:                       # 规则/日志损坏都不该炸掉窗口
            self.failed.emit(str(error))
            return
        self.finished.emit(payload)


def _forget_thread(thread):
    _LIVE_THREADS.discard(thread)


# ======================================================================
# 窗口
# ======================================================================
class _ReportScroll(SmoothScrollArea):
    """按报告可见高度调整鼠标滚轮步长，触控板仍按像素跟手。"""

    def wheel_px(self) -> float:
        height = self.viewport().height()
        # 默认一格约四分之一屏，窄小视口至少保留半屏上下文。
        return min(height / 2, max(72, min(128, round(height / 4))))

    def wheelEvent(self, event):
        if getattr(self, "_sw_active", False) and not event.pixelDelta().y():
            remaining = self._sw_target - self._sw_cur
            if remaining * event.angleDelta().y() > 0:
                self._sw_cancel()
        super().wheelEvent(event)


class _ResultTransition(qt_gpu.PaintWidget):
    """只合成视口快照：切换阅读模式从上向下揭示，诊断卡片从总览向下依次落位。"""

    def __init__(self, scroll):
        super().__init__(scroll.parentWidget())
        self.scroll = scroll
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.setAttribute(QtCore.Qt.WA_OpaquePaintEvent)
        self.hide()
        self.before = None
        self.preparing = False
        self.slices = []
        self.progress = self.departure = 0.0
        self.kind = ""
        self.anim = FrameAnim(self)
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        self.anim.valueChanged.connect(self._step)
        self.anim.finished.connect(self._finish)
        self.ready = QtCore.QTimer(self)
        self.ready.setSingleShot(True)
        self.ready.timeout.connect(self._after_layout)
        self._input = TransitionInput(self, self.cancel)
        scroll.verticalScrollBar().sliderPressed.connect(self.cancel)
        scroll.verticalScrollBar().actionTriggered.connect(self.cancel)
        scroll.installEventFilter(self)
        scroll.viewport().installEventFilter(self)

    def _cover_viewport(self):
        viewport = self.scroll.viewport()
        origin = viewport.mapTo(self.parentWidget(), QtCore.QPoint())
        self.setGeometry(QtCore.QRect(origin, viewport.size()))
        return viewport

    def _current_frame(self):
        if not self.isVisible():
            return self.scroll.viewport().grab()
        # 连点时按当前进度合成，不抓父窗或 GL 缓冲，不重复截取壁纸。
        dpr = self.devicePixelRatioF()
        frame = QtGui.QPixmap(self.size() * dpr)
        frame.setDevicePixelRatio(dpr)
        with QtGui.QPainter(frame) as painter:
            self.draw_content(painter)
        return frame

    def begin(self, opening=False, preparing=False, mode=False):
        scale = fx.anim_scale()
        if not self.scroll.isVisible() or scale <= 0:
            self.cancel()
            return
        self.scroll._sw_cancel()
        self.ready.stop()
        self.anim.stop()
        self._cover_viewport()
        self.before = None if opening else self._current_frame()
        self.preparing = preparing
        self.kind = "report" if preparing else "mode" if mode else "opening" if opening else "info"
        self.departure = self.progress = 0.0
        self.slices.clear()
        self.raise_()
        self.show()
        self.update()
        if preparing:
            # 只在排版期间略微退远，首屏可用即接续，不等动画跑满。
            self.anim.setDuration(round(105 * scale))
            self.anim.start()
        else:
            self.ready.start(0)

    def _after_layout(self):
        if self.kind == "mode":
            # 收起正文后先排好卡片，再让滚动区校正视口和滚动位置。
            # 仅投递本页已有的布局请求，避免 processEvents 重入业务回调。
            inner = self.scroll.widget()
            cards = inner.findChildren(_CardBase, options=QtCore.Qt.FindDirectChildrenOnly)
            for widget in (*cards, inner, self.scroll.viewport(), self.scroll):
                QtCore.QCoreApplication.sendPostedEvents(widget, QtCore.QEvent.LayoutRequest)
        self.reveal(None)

    def reveal(self, cards):
        if cards is not None and not self.preparing:
            return
        self.anim.stop()
        self.preparing = False
        scale = fx.anim_scale()
        if scale <= 0 or not self.isVisible():
            self.cancel()
            return
        viewport = self._cover_viewport()
        snapshot = viewport.grab()
        if snapshot.isNull():
            self.cancel()
            return
        if cards is None:
            self.slices.append((0., snapshot))
        else:
            # 同一视口原点，裁切边界落在物理像素上，避免 125% 时文字落位跳动。
            dpr = snapshot.devicePixelRatioF()
            for card in cards:
                if card is None or not card.isVisible():
                    continue
                top = card.mapTo(viewport, QtCore.QPoint()).y()
                if top >= viewport.height():
                    break
                bounds = QtCore.QRectF(0, top * dpr, snapshot.width(), card.height() * dpr)
                rect = bounds.toAlignedRect().intersected(snapshot.rect())
                if not rect.isEmpty():
                    self.slices.append((rect.y() / dpr, snapshot.copy(rect)))
        if not self.slices:
            self.cancel()
            return
        self.progress = 0.0
        duration = {"report": 215, "mode": 155, "opening": 165, "info": 135}[self.kind]
        self.anim.setDuration(round(duration * scale))
        self.anim.start()
        self.update()

    def _step(self, value):
        if fx.anim_scale() <= 0:
            self.cancel()
            return
        if self.preparing:
            self.departure = .25 * (1 - (1 - value) ** 2)
        else:
            self.progress = value
        self.update()

    def _finish(self):
        if not self.preparing:
            self.cancel()

    def cancel(self):
        self.ready.stop()
        self.anim.stop()
        self.hide()
        self.before = None
        self.preparing = False
        self.slices.clear()

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind in (QtCore.QEvent.Wheel, QtCore.QEvent.MouseButtonPress, QtCore.QEvent.KeyPress,
                    QtCore.QEvent.TouchBegin, QtCore.QEvent.DevicePixelRatioChange):
            self.cancel()
        elif obj is self.scroll and kind in (QtCore.QEvent.Move, QtCore.QEvent.Resize, QtCore.QEvent.Hide):
            self.cancel()
        # 只监听 scroll 和它的 viewport。销毁时 viewport 仍可发事件，
        # 此时不能再通过已释放的 scroll 取 viewport()。
        elif obj is not self.scroll and kind == QtCore.QEvent.Resize and self.slices:
            self.cancel()
        return False

    def draw_content(self, painter):
        painter.fillRect(self.rect().adjusted(0, 0, 1, 1), self.background)
        t = self.progress
        if self.kind == "mode" and self.slices and self.before is not None:
            # 沿行方向揭示新布局，未变的总览与标题保持原位，不横向切开文字。
            y = round(self.height() * (1 - (1 - t) ** 3))
            painter.save()
            painter.setClipRect(0, y, self.width(), self.height() - y)
            painter.drawPixmap(0, 0, self.before)
            painter.setClipRect(0, 0, self.width(), y)
            painter.drawPixmap(0, 0, self.slices[0][1])
            painter.restore()
            painter.setOpacity(1.6 * t * (1 - t))
            painter.fillRect(QtCore.QRectF(0, y, self.width(), 1), self.accent)
            return
        if self.before is not None:
            out = self.departure + (1 - self.departure) * min(1., t / .19)
            if out < 1:
                painter.setOpacity(1 - out)
                draw_slide(painter, self.before, -9 * out)
        for index, (top, image) in enumerate(self.slices):
            # 先落总览，后续行相隔约 20 ms；无回弹，不缩放文字。
            delay = (0 if self.before is None else .14) + min(.18, index * .09)
            u = max(0., (t - delay) / (1 - delay))
            if u:
                painter.setOpacity(min(1., u * 2.6))
                dy = (10 + min(index, 2) * 3) * (1 - u) ** 3
                draw_slide(painter, image, top + dy)


class _ScanLine(QtWidgets.QWidget):
    """只重绘分析提示下方的小条，隐藏时暂停。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setFixedSize(156, 5)
        self.sweep = FrameAnim(self)
        self.sweep.setStartValue(-.35)
        self.sweep.setEndValue(1.0)
        self.sweep.setDuration(900)
        self.sweep.valueChanged.connect(lambda _: self.update())
        self.sweep.finished.connect(self.sweep.start)

    def showEvent(self, event):
        self.sweep.start()

    def hideEvent(self, event):
        self.sweep.stop()

    def paintEvent(self, event):
        accent = QtGui.QColor(card_colors(self.parentWidget()._theme)["accent"])
        clear = QtGui.QColor(accent)
        clear.setAlpha(0)
        # 分段脉冲延续首屏的顺序感，只有小条本身重绘。
        center = self.sweep.currentValue() * 1.35
        with QtGui.QPainter(self) as p:
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(accent)
            for i in range(10):
                strength = max(0., 1 - abs(i / 9 - center) * 3)
                height = 2 + 3 * strength
                p.setOpacity(.18 + .8 * strength)
                p.drawRoundedRect(QtCore.QRectF(i * 16, (5 - height) / 2, 12, height), 1.5, 1.5)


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
        self.custom_files = []                   # 用户自选或拖入的文件 / 文件夹路径（保序去重）
        self._last_payload = None                # 最近一次分析结果（供复制诊断报告使用）
        self.display_mode = "both"               # both（大白话+专业）/ plain（仅大白话）/ tech（仅专业）
        self.overview_card = None                # 顶部大白话速览卡（不计入 self.cards，避免影响卡片计数）
        self.skipped_count = _skipped_count()

        self.setWindowTitle(tr("崩溃诊断"))
        self.setFont(fonts.body_font())
        self.setModal(False)
        self.setAcceptDrops(True)
        fit_window(self, 660, 460, 880, 680)

        self.pages = QtWidgets.QStackedLayout(self)
        self.pages.setContentsMargins(0, 0, 0, 0)
        self.report_page = QtWidgets.QWidget()
        self.pages.addWidget(self.report_page)
        self.detail = None
        self.slide = DetailSlide(self)
        root = QtWidgets.QVBoxLayout(self.report_page)
        self.setObjectName("crashWindow")
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(12)
        header = QtWidgets.QHBoxLayout()
        header.setSpacing(10)
        mark = QtWidgets.QLabel(self)
        mark.setObjectName("crashMark")
        mark.setFixedSize(40, 40)
        mark.setAlignment(QtCore.Qt.AlignCenter)
        mark.setPixmap(QtGui.QIcon(icons._sprite("🩺", 64, "#ffffff")).pixmap(
            QtCore.QSize(28, 28), self.devicePixelRatioF()))
        header.addWidget(mark)
        title = QtWidgets.QLabel(tr("崩溃诊断"), self)
        title.setFont(_title_font(self.font(), 15))
        header.addWidget(title)
        root.addLayout(header)
        source = QtWidgets.QFrame(self)
        source.setObjectName("crashSource")
        source_layout = QtWidgets.QVBoxLayout(source)
        source_layout.setContentsMargins(14, 12, 14, 12)
        source_layout.setSpacing(9)
        root.addWidget(source)

        # ---- 分析来源与操作 ----
        top = QtWidgets.QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        self.path_edit = QtWidgets.QLineEdit(self)
        self.path_edit.setPlaceholderText(
            tr("实例目录、crash-reports 或 logs 文件夹"))
        self.path_edit.setMinimumWidth(220)
        self.path_edit.returnPressed.connect(self.start_analysis)
        top.addWidget(self.path_edit, 3)

        self.browse_btn = IconButton("📂", self)
        self.browse_btn.setToolTip(tr("浏览文件夹（实例目录、crash-reports 或 logs 文件夹）"))
        self.browse_btn.clicked.connect(self._browse)
        top.addWidget(self.browse_btn)

        self.analyse_btn = IconButton(tr("开始分析"), self)
        self.analyse_btn.setObjectName("crashAnalyse")
        self.analyse_btn.setToolTip(tr("读取日志、崩溃报告、比对模组快照并跑规则"))
        self.analyse_btn.clicked.connect(self.start_analysis)
        top.addWidget(self.analyse_btn)

        self.status_label = DataLabel(
            trf("尚未分析 · {k} 条规则未启用", k=self.skipped_count), self)
        self.status_label.setWordWrap(True)
        self.status_label.setMinimumWidth(150)
        self.status_label.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        header.addWidget(self.status_label, 1)
        source_layout.addLayout(top)

        # ---- 自定义文件区：可自选文件 / 拖入窗口 / 移除 / 清空 ----
        custom_bar = QtWidgets.QHBoxLayout()
        custom_bar.setContentsMargins(0, 0, 0, 0)
        custom_bar.setSpacing(6)

        self.add_files_btn = IconButton(tr("➕ 添加文件"), self)
        self.add_files_btn.setToolTip(
            tr("手动选择一个或多个日志 / 崩溃报告文件（支持 .log / .txt / hs_err），也可以直接拖入本窗口"))
        self.add_files_btn.clicked.connect(self._browse_files)
        custom_bar.addWidget(self.add_files_btn)

        self.clear_files_btn = IconButton(tr("清空自选"), self)
        self.clear_files_btn.setToolTip(tr("清空下方自选 / 拖入的文件列表"))
        self.clear_files_btn.clicked.connect(self.clear_custom_files)
        custom_bar.addWidget(self.clear_files_btn)

        self.custom_hint_label = DataLabel(self)
        self.custom_hint_label.setWordWrap(True)
        custom_bar.addWidget(self.custom_hint_label, 1)

        self.mode_btn = IconButton(self._mode_btn_label(), self)
        self.mode_btn.setToolTip(tr("切换分析结果展示方式：大白话+专业 / 仅大白话 / 仅专业详情"))
        self.mode_btn.clicked.connect(self._cycle_display_mode)
        source_layout.addLayout(custom_bar)

        self.files_list = SmoothList(self)
        self.files_list.setObjectName("crashFilesList")
        self.files_list.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.files_list.setMaximumHeight(92)
        self.files_list.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.files_list.customContextMenuRequested.connect(self._files_context_menu)
        self.files_list.itemDoubleClicked.connect(lambda item: self.remove_custom_file(item.data(QtCore.Qt.UserRole)))
        self.files_list.setToolTip(tr("双击或右键可移除单条；支持直接把文件或文件夹拖入窗口"))
        self.files_list.hide()
        source_layout.addWidget(self.files_list)
        results = QtWidgets.QHBoxLayout()
        heading = QtWidgets.QLabel(tr("诊断结果"), self)
        heading.setFont(_title_font(self.font(), 11))
        results.addWidget(heading)
        self.evidence_label = SingleLineLabel()
        self.evidence_label.setAccessibleName(tr("本次日志"))
        results.addSpacing(6)
        results.addWidget(self.evidence_label, 1)
        results.addWidget(self.mode_btn)
        self.copy_report_btn = IconButton(tr("📋 一键复制"), self)
        self.copy_report_btn.setAccessibleName(tr("复制完整诊断报告"))
        self.copy_report_btn.setShortcut(QtGui.QKeySequence("Ctrl+Shift+C"))
        self.copy_report_btn.setToolTip(
            tr("复制环境摘要、日志来源和全部结论（含大白话与专业详情），不附原始日志。") + "  Ctrl+Shift+C")
        self.copy_report_btn.setEnabled(False)
        self.copy_report_btn.clicked.connect(self._copy_report)
        results.addWidget(self.copy_report_btn)
        root.addLayout(results)

        # ---- 结论卡片（可滚动；滚轮平滑，同设置窗） ----
        self.scroll = _ReportScroll(self)
        self.scroll.setObjectName("crashResults")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.inner = QtWidgets.QWidget()
        self.inner.setObjectName("crashInner")
        self.cards_layout = QtWidgets.QVBoxLayout(self.inner)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.setSpacing(CARD_GAP)
        self.cards_layout.addStretch(1)
        self.scroll.setWidget(self.inner)
        root.addWidget(self.scroll, 1)
        self._transition = _ResultTransition(self.scroll)
        self._card_timer = QtCore.QTimer(self)
        self._card_timer.setSingleShot(True)
        self._card_timer.setTimerType(QtCore.Qt.PreciseTimer)
        self._card_timer.setInterval(10)
        self._card_timer.timeout.connect(self._append_result)

        # ---- 底部：打开实例日志文件夹 + 关闭（同设置窗的「✕ 关闭」，改完即生效） ----
        bar = QtWidgets.QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        self.open_logs_btn = IconButton(tr("📂 打开日志文件夹"), self)
        # 和主界面那颗同名按钮（本工具会话日志）不是一回事，tooltip 里说清楚，
        # 否则用户以为诊断窗里能翻到崩溃分析自己的记录
        self._logs_tip = tr("打开这个 MC 实例的 logs 文件夹。"
                            "不是主界面「执行日志」里的那份（那是本工具自己的会话日志）")
        self.open_logs_btn.clicked.connect(self._open_logs_folder)
        bar.addWidget(self.open_logs_btn)
        self.copy_feedback = SingleLineLabel()
        self.copy_feedback.setAlignment(QtCore.Qt.AlignCenter)
        bar.addWidget(self.copy_feedback, 1)
        self._feedback_timer = QtCore.QTimer(self)
        self._feedback_timer.setSingleShot(True)
        self._feedback_timer.timeout.connect(self.copy_feedback.clear)
        self.close_btn = IconButton(tr("✕ 关闭"), self)
        for btn in (self.browse_btn, self.analyse_btn, self.add_files_btn, self.clear_files_btn,
                    self.mode_btn, self.open_logs_btn, self.copy_report_btn, self.close_btn):
            btn.setAutoDefault(False)
            btn.setProperty("diagnostic", True)
            btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.close_btn.clicked.connect(self.close)
        bar.addWidget(self.close_btn)
        root.addLayout(bar)

        # 路径一变就跟着变可用性：set_instance_dir / 浏览 / 手输 都走 textChanged
        self.path_edit.textChanged.connect(self._refresh_open_logs_btn)

        self._apply_style()
        self.set_instance_dir(instance_dir)
        self._refresh_open_logs_btn()
        self._refresh_custom_files_ui()
        self._add_info(tr("先选择实例目录或添加日志文件"),
                       tr("支持 latest.log、debug.log、崩溃报告和 hs_err 文件。"))
        empty = self.cards[0]
        empty.layout().insertStretch(0)
        # 滚动区按卡片的 heightForWidth 决定是否滚动。先排提示，再把余高给插画。
        scene = Scenery("workshop", self._theme, 144)
        scene.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Ignored)
        empty.layout().insertWidget(1, scene, 1)
        empty.layout().addStretch()
        self.cards_layout.setStretch(0, 1)
        self.cards_layout.setStretch(1, 0)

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
        if str(path) != self.path_edit.text():
            self._back_to_report(animate=False)
        self.path_edit.setText(str(path))

    def set_theme(self, theme):
        """主窗口切了主题且这个窗口还开着时跟着换（幂等）。"""
        if not isinstance(theme, dict) or not theme:
            return
        self.slide.finish()
        self._transition.cancel()
        self._theme = dict(theme)
        self._apply_style()
        if self.overview_card is not None:
            self.overview_card.set_theme(self._theme)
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
        c = card_colors(th)
        dark = look.is_dark(th)
        bg = "#141d2c" if dark else "#f2f6fc"
        self.slide.background = QtGui.QColor(bg)
        self._transition.background = QtGui.QColor(bg)
        self._transition.accent = QtGui.QColor(c["accent"])
        fg, muted, edge = c["fg"], c["muted"], c["edge"]
        entry_bg, entry_fg = ("#152031" if dark else "#f7faff"), ink(th, "path")
        hover = "#304866" if dark else "#e5f0ff"
        sel_bg = th.get("text_sel_bg", "#bcdcff")
        sel_fg = th.get("text_sel_fg", "#0b2b45")
        self.setStyleSheet(look.button_rules(th) + f"""
            QDialog#crashWindow {{ background: {bg}; }}
            QFrame#crashSource {{ background: {c["bg"]}; border: 1px solid {edge}; border-radius: 12px; }}
            QLabel#crashMark {{ background: #175cba; border-radius: 11px; }}
            QPushButton[diagnostic="true"] {{
                background: {c["bg"]}; color: {fg}; border: 1px solid {edge};
                border-radius: 8px; min-height: 30px; padding: 0 12px; font-size: 9pt;
            }}
            QPushButton[diagnostic="true"]:hover {{ background: {hover}; border-color: {c["accent"]}; }}
            QPushButton[diagnostic="true"]:pressed {{ background: {edge}; }}
            QPushButton[diagnostic="true"]:focus {{ border-color: {c["accent"]}; }}
            QPushButton#crashCopyCard {{
                background: transparent; color: {c["accent"]}; border-color: transparent;
                min-height: 24px; padding: 0 6px;
            }}
            QPushButton#crashCopyCard:hover, QPushButton#crashCopyCard:focus {{
                background: {hover}; border-color: {edge};
            }}
            QPushButton#crashDetailButton {{
                background: {hover}; color: {c['accent']}; border-color: transparent;
                min-height: 26px; padding: 0 9px;
            }}
            QPushButton#crashDetailButton:hover, QPushButton#crashDetailButton:focus {{
                border-color: {c['accent']};
            }}
            QPushButton#crashDetailButton:pressed {{ background: {edge}; }}
            QPushButton#crashAnalyse {{
                background: #2064cf; color: white; border: 1px solid #2064cf;
                min-width: 92px; font-weight: bold;
            }}
            QPushButton#crashAnalyse:hover {{ background: #2874e4; }}
            QPushButton#crashAnalyse:pressed {{ background: #164fae; }}
            QPushButton[diagnostic="true"]:disabled, QPushButton#crashAnalyse:disabled {{
                background: {entry_bg}; color: {muted}; border-color: {edge};
            }}
            QLabel {{ color: {fg}; }}
            QLineEdit {{
                background: {entry_bg}; color: {entry_fg};
                border: 1px solid {edge}; border-radius: 10px; padding: 0 9px;
                min-height: 28px; max-height: 28px;
                selection-background-color: {sel_bg}; selection-color: {sel_fg};
            }}
            QLineEdit:focus {{ border-color: {c["accent"]}; }}
            QScrollArea#crashResults {{
                background: {bg}; border: 1px solid {edge}; border-radius: 12px; padding: 6px;
            }}
            QScrollArea QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
            QScrollArea QScrollBar::handle:vertical {{
                background: {muted}; border-radius: 3px; min-height: 30px; margin: 0 0 0 4px;
            }}
            QScrollArea QScrollBar::add-page:vertical, QScrollArea QScrollBar::sub-page:vertical {{
                background: transparent;
            }}
            QScrollArea QScrollBar::add-line:vertical, QScrollArea QScrollBar::sub-line:vertical {{
                height: 0;
            }}
            QListWidget#crashFilesList {{
                background: {entry_bg}; color: {entry_fg};
                border: 1px solid {edge}; border-radius: 8px; padding: 3px 6px;
                selection-background-color: {sel_bg}; selection-color: {sel_fg};
            }}
        """)
        if self.detail is not None:
            self._style_detail(c)
        # 内容区与结果面板同色，保留实底让 Qt 滚动时复用已画好的富文本。
        palette = self.inner.palette()
        palette.setColor(self.inner.backgroundRole(), QtGui.QColor(bg))
        self.inner.setPalette(palette)
        self.inner.setAutoFillBackground(True)
        for label in (self.status_label, self.custom_hint_label, self.evidence_label, self.copy_feedback):
            label.set_theme(th)
        self.status_label.setStyleSheet(
            "color: %s; background: transparent; font-size: 9pt;" % muted)
        self.evidence_label.setStyleSheet("color: %s; background: transparent; font-size: 9pt;" % muted)
        self.custom_hint_label.setStyleSheet(
            "color: %s; background: transparent; font-size: 8.5pt;" % muted)

    # ---------------- 卡片操作 ----------------
    def _mode_btn_label(self):
        return {
            "both": tr("💬 显示：大白话 + 专业"),
            "plain": tr("💬 显示：仅大白话"),
            "tech": tr("🔧 显示：仅专业详情"),
        }.get(self.display_mode, tr("💬 显示：大白话 + 专业"))

    def set_display_mode(self, mode):
        """切换诊断结论展示风格（both / plain / tech），实时更新现有卡片。"""
        if mode not in DISPLAY_MODES or mode == self.display_mode:
            return
        if self.overview_card or any(isinstance(card, FindingCard) for card in self.cards):
            self._transition.begin(mode=True)
        self.display_mode = mode
        self.mode_btn.setText(self._mode_btn_label())
        if self.overview_card is not None:
            self.overview_card.setVisible(mode in ("both", "plain"))
        for card in self.cards:
            if isinstance(card, FindingCard):
                card.set_display_mode(mode)

    def _cycle_display_mode(self):
        idx = DISPLAY_MODES.index(self.display_mode) if self.display_mode in DISPLAY_MODES else 0
        self.set_display_mode(DISPLAY_MODES[(idx + 1) % len(DISPLAY_MODES)])

    def _clear_cards(self, preparing=False):
        self._back_to_report(animate=False)
        if self.detail is not None:
            self.detail.reset()
        self.scroll._sw_cancel()
        self._transition.begin(preparing=preparing)
        if not preparing:
            self._last_payload = None
            self.copy_report_btn.setEnabled(False)
            self._feedback_timer.stop()
            self.copy_feedback.clear()
            self.evidence_label.clear()
            self.evidence_label.setAccessibleDescription("")
        if self.overview_card is not None:
            self.cards_layout.removeWidget(self.overview_card)
            self.overview_card.hide()
            self.overview_card.deleteLater()
            self.overview_card = None
        for card in self.cards:
            self.cards_layout.removeWidget(card)
            card.hide()
            card.deleteLater()
        self.cards = []
        self.cards_layout.setStretch(0, 1)

    def _add_widget(self, widget):
        # 末尾永远留一根 stretch：卡片按顺序插在它前面
        self.cards_layout.insertWidget(max(0, self.cards_layout.count() - 1), widget)
        self.cards.append(widget)

    def _add_info(self, title, body):
        self._add_widget(InfoCard(title, body, self._theme, self.inner))

    def _add_card(self, item):
        card = FindingCard(item, self._theme, self.inner, display_mode=self.display_mode)
        card.copy_requested.connect(self._copy_text)
        index = len(self.cards)
        card.detail_btn.clicked.connect(lambda: self.open_detail(index))
        self._add_widget(card)
        # 立刻参与布局，让下一轮取快照时滚动条已经占好宽度。
        card.show()

    def _set_overview_card(self, overview):
        if not isinstance(overview, dict) or not overview.get("message"):
            return
        card = FindingCard(
            {"title": overview.get("title") or tr("💡 大白话总览（先看这里）"),
             "message": overview.get("message") or "",
             "priority": 9999},
            self._theme, self.inner, display_mode="tech", overview=True,
        )
        # 插入到所有 FindingCard 之前，但单独挂在 self.overview_card 上不干扰 self.cards 顺序/数量
        self.cards_layout.insertWidget(0, card)
        card.copy_requested.connect(self._copy_text)
        self.overview_card = card
        self.overview_card.setVisible(self.display_mode in ("both", "plain"))

    def _style_detail(self, colors):
        self.detail.set_theme(self._theme, colors)
        # 单份日志和多份日志分别使用标签和下拉框，保留完整文件名及原有省略行为。
        path = ink(self._theme, "path")
        self.detail.filename.setStyleSheet(f"color:{path}; background:transparent")
        self.detail.source.setStyleSheet(f"QComboBox, QComboBox QAbstractItemView {{ color:{path}; }}")
        self.detail.counter.setStyleSheet(f"color:{ink(self._theme, 'number')}; background:transparent")
        self.detail.status.set_theme(self._theme)

    def _prepare_detail(self):
        if self.detail is None:
            self.detail = CrashDetail(_empty_conclusion)
            self.pages.addWidget(self.detail)
            self._style_detail(card_colors(self._theme))
            self.detail.back_requested.connect(self._back_to_report)

    def _warm_detail(self):
        # 只在结果入场和滚动都结束后预建空控件，不排版日志，也不持续轮询。
        if (self.isVisible() and self.cards and hasattr(self.cards[0], "detail_btn")
                and not self._busy and not self._transition.isVisible()
                and not getattr(self.scroll, "_sw_active", False)):
            self._prepare_detail()

    def open_detail(self, index=None):
        """复用本轮子进程的样本。没有结论时仍可浏览已读取的片段。"""
        data = self._last_payload
        if not data or self.pages.currentIndex() != 0:
            return
        if index is None:
            if not data.get("excerpts"):
                return
        elif not 0 <= index < len(data.get("findings") or ()):
            return
        self._transition.cancel()
        self.scroll._sw_cancel()
        self._report_y = self.scroll.verticalScrollBar().value()
        self._origin = index if index is not None else 0
        self._prepare_detail()
        if self.detail.index != index:
            self.slide.finish()  # 返回途中又点了另一条结论，旧快照不能复用
        self.detail.display(data, index)
        self.slide.switch(self.pages, True)
        self.detail.back_btn.setFocus(QtCore.Qt.OtherFocusReason)

    def _back_to_report(self, *, animate=True):
        if self.pages.currentIndex() != 1:
            if not animate:
                self.slide.finish()
            return
        self.detail.code._sw_cancel()
        self.detail.analysis._sw_cancel()
        self.slide.switch(self.pages, False, animate=animate)
        if self._origin < len(self.cards):
            button = getattr(self.cards[self._origin], "detail_btn", None)
            if button is not None:
                button.setFocus(QtCore.Qt.OtherFocusReason)
        self.scroll.verticalScrollBar().setValue(self._report_y)

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key_Escape and self.pages.currentIndex() == 1:
            self._back_to_report()
            event.accept()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.BackButton and self.pages.currentIndex() == 1:
            self._back_to_report()
            event.accept()
            return
        super().mousePressEvent(event)

    # ---------------- 交互 ----------------
    def _browse(self):
        path = QtWidgets.QFileDialog.getExistingDirectory(
            self, tr("选择实例或崩溃报告目录"), self.path_edit.text() or str(Path.home()))
        if path:
            self.path_edit.setText(path)

    def _browse_files(self):
        start_dir = self.path_edit.text().strip() or str(Path.home())
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self,
            tr("选择要分析的日志或崩溃报告文件"),
            start_dir,
            tr("日志与崩溃报告 (*.log *.txt *.gz);;所有文件 (*.*)"),
        )
        if paths:
            self.add_custom_files(paths)

    def add_custom_files(self, paths):
        """追加自定义文件或目录（保序去重，忽略不存在的路径），返回本次新增数量。"""
        if getattr(self, "_busy", False):
            return 0
        existing = {self._norm_key(p) for p in self.custom_files}
        added = 0
        for raw in paths or ():
            text = str(raw or "").strip()
            if not text:
                continue
            p = Path(text)
            if not p.exists():
                continue
            key = self._norm_key(p)
            if key in existing:
                continue
            existing.add(key)
            self.custom_files.append(str(p))
            added += 1
        if added:
            self._back_to_report(animate=False)
            self._refresh_custom_files_ui()
        return added

    def remove_custom_file(self, path):
        if getattr(self, "_busy", False) or not path:
            return
        target = self._norm_key(path)
        before = len(self.custom_files)
        self.custom_files = [p for p in self.custom_files if self._norm_key(p) != target]
        if len(self.custom_files) != before:
            self._refresh_custom_files_ui()

    def clear_custom_files(self):
        if getattr(self, "_busy", False):
            return
        if self.custom_files:
            self.custom_files = []
            self._refresh_custom_files_ui()

    @staticmethod
    def _norm_key(path):
        try:
            return str(Path(path).resolve()).lower()
        except OSError:
            return str(Path(path).absolute()).lower()

    def _refresh_custom_files_ui(self):
        from core.crash_analyser import infer_log_type
        self.files_list.clear()
        for number, raw in enumerate(self.custom_files, 1):
            p = Path(raw)
            if p.is_dir():
                tag = "📁"
                label = "%s %s  (%s)" % (tag, p.name or raw, raw)
            else:
                # 添加文件时只展示名称推断，读取/解压留给诊断后台。
                ltype = infer_log_type(p, read_header=False).name
                label = "📄 %s  [%s]  (%s)" % (p.name, ltype, p.parent.name or str(p.parent))
            if len(self.custom_files) > 1:
                label = "[%d] %s" % (number, label)
            item = QtWidgets.QListWidgetItem(label)
            item.setData(QtCore.Qt.UserRole, raw)
            item.setToolTip(raw)
            self.files_list.addItem(item)
        has_items = bool(self.custom_files)
        self.files_list.setVisible(has_items)
        self.clear_files_btn.setEnabled(has_items and not self._busy)
        self.clear_files_btn.setVisible(has_items)
        if has_items:
            self.custom_hint_label.setText(
                trf("只分析自选的 {n} 项。文件夹按最近一次运行筛选，双击可移除。", n=len(self.custom_files)))
        else:
            self.custom_hint_label.setText(
                tr("目录只分析最近一次运行。要查看旧故障，直接拖入对应的日志文件。"))

    def _files_context_menu(self, pos):
        item = self.files_list.itemAt(pos)
        if item is None or self._busy:
            return
        menu = QtWidgets.QMenu(self)
        act_rm = menu.addAction(tr("移除此项"))
        act_clear = menu.addAction(tr("清空全部自选"))
        chosen = menu.exec(self.files_list.mapToGlobal(pos))
        if chosen is act_rm:
            self.remove_custom_file(item.data(QtCore.Qt.UserRole))
        elif chosen is act_clear:
            self.clear_custom_files()

    def _dropped_local_paths(self, mime):
        if mime is None or not mime.hasUrls():
            return []
        out = []
        for url in mime.urls():
            if url.isLocalFile():
                local = url.toLocalFile()
                if local:
                    out.append(local)
        return out

    def dragEnterEvent(self, event):
        if not self._busy and self._dropped_local_paths(event.mimeData()):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if not self._busy and self._dropped_local_paths(event.mimeData()):
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event):
        if self._busy:
            event.ignore()
            return
        paths = self._dropped_local_paths(event.mimeData())
        if not paths:
            event.ignore()
            return
        event.acceptProposedAction()
        # 如果当前主路径框为空且只拖入了一个完整整合包实例目录，直接填入路径框更顺手；
        # 其余情况（单个/多个日志文件、crash-reports 文件夹、或已有路径）一律加入自选列表。
        if (len(paths) == 1 and not self.custom_files and not self.path_edit.text().strip()
                and Path(paths[0]).is_dir()):
            p = Path(paths[0])
            if (p / "mods").is_dir() or (p / ".minecraft" / "mods").is_dir():
                self.set_instance_dir(str(p))
                return
        added = self.add_custom_files(paths)
        if added:
            self.status_label.setText(trf("已拖入 {n} 项，点「开始分析」即可诊断", n=added))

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
        self.add_files_btn.setEnabled(not busy)
        self.clear_files_btn.setEnabled((not busy) and bool(self.custom_files))
        self.path_edit.setReadOnly(busy)
        self.analyse_btn.setText(tr("正在分析…") if busy else tr("开始分析"))

    def _show_invalid(self, reason):
        self._clear_cards()
        self._add_info(tr("❌ 路径无效或无可分析目标"),
                       trp("原因：{0}。请选择整合包实例目录、crash-reports / logs 文件夹，或直接添加/拖入日志文件。",
                           reason))
        self.status_label.setText(trp("⚠ 路径无效：{0}", reason))

    @QtCore.Slot()
    def start_analysis(self):
        """点「开始分析」：校验路径/自选文件 → 起后台线程。分析期间重复点击直接忽略。"""
        if self._busy:
            return
        path = self.path_edit.text().strip()
        custom = list(self.custom_files)

        if not path and not custom:
            self._show_invalid(tr("还没填路径，也没有添加日志文件"))
            return

        if path and not custom:
            p = Path(path)
            if not p.exists():
                self._show_invalid(tr("路径不存在"))
                return
            # 既兼容完整整合包实例（is_valid_instance），也放行 crash-reports / logs 目录
            # 或直接含可分析日志的目录/单个文件；只有什么都没有且没有自选文件时才拦下。
            from core.crash_analyser import has_analyzable_logs
            analyzable = has_analyzable_logs(p)
            if not analyzable:
                try:
                    from core.instance_check import is_valid_instance
                    valid, reason, _details = is_valid_instance(path)
                except Exception as error:
                    self._show_invalid(str(error))
                    return
                if not valid:
                    self._show_invalid(tr(reason))
                    return

        self._set_busy(True)
        self._clear_cards()
        self.status_label.setText(tr("正在筛选日志并诊断…"))
        self._add_info(tr("正在分析…"),
                       tr("正在核对故障报告、相关日志和实例模组。"))
        if fx.anim_scale() > 0:
            card = self.cards[0]
            card.layout().addWidget(_ScanLine(card), 0, QtCore.Qt.AlignCenter)

        thread = QtCore.QThread()                  # 不挂 parent：窗口销毁也不能带走它
        worker = CrashWorker(path, i18n.language(), custom_files=custom)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_analysis_done)
        worker.failed.connect(self._on_analysis_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)     # 窗口先没了也照样回收线程对象
        thread.finished.connect(lambda t=thread: self._on_thread_finished(t))
        thread.finished.connect(lambda t=thread: _forget_thread(t))
        _LIVE_THREADS.add(thread)
        self._thread, self._worker = thread, worker
        self._live_workers = getattr(self, "_live_workers", set())
        self._live_workers.add((thread, worker))
        thread.finished.connect(lambda pair=(thread, worker): self._live_workers.discard(pair))
        thread.start()

    # ---------------- 线程回包 ----------------
    def _on_thread_finished(self, thread=None):
        # 线程对象由 thread.finished → thread.deleteLater 回收（见 start_analysis）；
        # 只在当前持有的是这根刚结束的线程时才清引用，避免连续两次分析时旧线程尾包误清掉新线程！
        if thread is None or self._thread is thread:
            self._thread = None
            self._worker = None

    @QtCore.Slot(object)
    def _on_analysis_done(self, payload):
        if not self._busy:
            return                                  # 窗口早已收尾/重置
        data = payload if isinstance(payload, dict) else {}
        self._last_payload = data
        items = data.get("findings") or []
        self.skipped_count = int(data.get("skipped") or self.skipped_count)
        self._clear_cards(preparing=True)
        self.scroll.verticalScrollBar().setValue(0)
        summary, details = _selection_text(data)
        self.evidence_label.setText(summary)
        self.evidence_label.setToolTip("<p>" + _html.escape(details).replace("\n", "<br>") + "</p>" if details else "")
        self.evidence_label.setAccessibleDescription(details)
        if not items:
            self._add_info(*_empty_conclusion(data))
            if any(sample.get("rows") for sample in data.get("excerpts", ())):
                card = self.cards[0]
                card.detail_btn = _detail_button(card, tr("查看日志片段"))
                card.detail_btn.clicked.connect(lambda: self.open_detail())
                card.layout().addWidget(card.detail_btn, 0, QtCore.Qt.AlignHCenter)
        if items and data.get("overview_plain"):
            self._set_overview_card(data["overview_plain"])
        self._card_timer.start()

    def _append_result(self):
        # 每次只排一张，给 Qt 留出处理布局、输入和绘制的机会。
        items = self._last_payload.get("findings") or []
        complete = len(self.cards) >= len(items)
        if self._transition.preparing and (complete or self.scroll.verticalScrollBar().maximum() > 0):
            self._transition.reveal([self.overview_card, *self.cards])
        if not complete:
            self._add_card(items[len(self.cards)])
            self._card_timer.start()
            return
        self._set_busy(False)
        if self.detail is None and self.cards and hasattr(self.cards[0], "detail_btn"):
            QtCore.QTimer.singleShot(360, self, self._warm_detail)
        self.copy_report_btn.setEnabled(bool(items or self._last_payload.get("logs")))
        logs_n = int(self._last_payload.get("logs") or 0)
        status = status_text(logs_n, len(items), self.skipped_count)
        self.status_label.setText(status)
        self._log(trp("崩溃诊断：{0}", status))

    def _copy_report(self):
        """把最近一次分析结果以纯文本形式复制到剪贴板。"""
        if self.copy_report_btn.isEnabled() and self._last_payload and not self._busy:
            self._copy_text(format_plain_report(self._last_payload), report=True)

    def _copy_text(self, text, *, report=False):
        if not text or not self._last_payload:
            return
        # Windows 剪贴板被占用时 setText 可能只记录警告而不抛异常。
        ok = False
        try:
            clipboard = QtWidgets.QApplication.clipboard()
            if clipboard is not None:
                clipboard.setText(text)
                ok = clipboard.text().replace("\r\n", "\n") == text.replace("\r\n", "\n")
        except (RuntimeError, OSError):
            pass
        feedback = tr("已复制完整报告") if report else tr("已复制卡片内容")
        self.copy_feedback.setText(feedback if ok else tr("复制失败，请稍后重试"),
                                   data_kind="good" if ok else "bad")
        self._feedback_timer.start(2500 if ok else 4500)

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
    def showEvent(self, event):
        super().showEvent(event)
        self._transition.begin(opening=True)

    def hideEvent(self, event):
        self._back_to_report(animate=False)
        self._transition.cancel()
        super().hideEvent(event)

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
