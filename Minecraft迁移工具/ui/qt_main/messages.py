# ui/qt_main/messages.py
"""Qt 版消息中心:贴主窗口右下角的悬浮抽屉,外观对齐 Tk ui/message_center.py。

和 Tk 版共用同一份存档(utils.message_store),warn/error 跨次运行保留。
Tk 版是自绘的无边框滑出抽屉(贴右下、宽 372、最高 560、圆角 + 描边);
Qt 这边用 QDockWidget 承载(QMainWindow.addDockWidget 的调用方不变),
但 **show 的时候就地改成浮动、无边框的 Tool 窗**,再摆到主窗口右下角 ——
所以观感是"卡片从右下角滑出来",而不是占满右侧一整条停靠面板。
"""

import sys
import time
from pathlib import Path

_QT_DIR = Path(__file__).resolve().parent.parent.parent / "_qt"
if _QT_DIR.is_dir() and str(_QT_DIR) not in sys.path:
    sys.path.insert(0, str(_QT_DIR))

from PySide6 import QtWidgets, QtCore, QtGui  # noqa: E402

from utils.i18n import tr, trp  # noqa: E402
from ui.qt_main.smooth import SmoothList  # noqa: E402
from ui.qt_main import fonts, look  # noqa: E402
from ui.qt_main.grad_button import GradientButton, tk  # noqa: E402
from utils.dpi import px as _dpi_px  # noqa: E402
from ui.qt_frame_anim import FrameAnim  # noqa: E402
from ui.qt_button_icons import IconToolButton  # noqa: E402
from utils.message_store import 外观, 级别名  # noqa: E402

# 设计尺寸全部照抄 Tk ui/message_center.py（Tk 里是物理像素）：
#   _宽 372 / _边距 10 / _高上限 560；卡片圆角 10、内边 11、图标列 17。
_宽 = 372
_边距 = 10
_高上限 = 560
_圆角 = 12               # Qt 自己画抗锯齿圆角；Tk 在 Win11 上交给 DWM，约 8px
_卡半径 = 10
_内边 = 11
_图标列 = 17
_卡间距 = 6
_正文行上限 = 4          # 正文最多几行，再长就省略（Tk 卡片也不会无限长）
_滑入ms = 170            # 同 Tk 抽屉

_MSG_TITLE_PT = 11       # 级别名（未读加粗）
_MSG_BODY_PT = 10        # 正文
_MSG_META_PT = 8         # 时间 / 上次运行 / ×N


def _u(value):
    """Tk 的设计像素 → Qt 逻辑像素。

    message_center.py 里所有尺寸都走 `px()`（= 设计值 × UI_SCALE 物理像素），
    Qt 这边再按屏幕缩放折回逻辑像素才和 Tk 等比：
        372 × UI_SCALE 物理 ÷ DPR = 372 逻辑（UI_SCALE≈DPR 时）。
    """
    try:
        return max(1, int(round(tk(_dpi_px(value)))))
    except Exception:
        return max(1, int(round(float(value))))


def _mix(a, b, t):
    ca, cb = QtGui.QColor(a), QtGui.QColor(b)
    t = max(0.0, min(1.0, float(t)))
    return QtGui.QColor(int(ca.red() + (cb.red() - ca.red()) * t),
                        int(ca.green() + (cb.green() - ca.green()) * t),
                        int(ca.blue() + (cb.blue() - ca.blue()) * t))


def _分组(items):
    """连续重复的消息折成一行（同 Tk 抽屉）：

    · 带 key 的（开关反复拨）按键合并，文案取最后一条；
    · 不带 key 的，文案和级别都一样才算同一条。
    """
    groups = []
    for x in items:
        top = groups[-1][-1] if groups else None
        same = False
        if top is not None:
            if x.get("key"):
                same = top.get("key") == x.get("key")
            else:
                same = (not top.get("key")
                        and top.get("text") == x.get("text")
                        and top.get("level") == x.get("level"))
        if same:
            groups[-1].append(x)
        else:
            groups.append([x])
    rows = []
    for group in groups:
        x = group[-1]                       # 用最后一条的时间与文案
        level = x.get("level") if x.get("level") in 外观 else "info"
        rows.append({
            "level": level,
            "text": str(x.get("text") or ""),
            "t": float(x.get("t") or 0),
            "旧": bool(x.get("旧")),
            "未读": any(bool(v.get("未读")) for v in group),
            "n": sum(int(v.get("n") or 1) for v in group),
        })
    return rows


class _MessageDelegate(QtWidgets.QStyledItemDelegate):
    """把一条消息画成一张圆角卡片（Tk 抽屉里的卡片是 PIL 圆角底图 + 原生文字）。

    排版（用户逐张截图点过）：
      · 标题行：级别图标（级别色）+ 级别名 11pt（未读加粗）+「(上次运行)」8pt，
        时间 8pt **右对齐**，×N 是级别色实心小胶囊；
      · 正文 10pt，自动折行，最多 _正文行上限 行，放不下就省略；
      · 未读卡片左侧一条级别色竖条。
    """

    def __init__(self, view, dock):
        super().__init__(view)
        self.dock = dock
        self.f_title = fonts.role_font(_MSG_TITLE_PT)
        self.f_title_bold = fonts.role_font(_MSG_TITLE_PT, True)
        self.f_body = fonts.role_font(_MSG_BODY_PT)
        self.f_meta = fonts.role_font(_MSG_META_PT)
        self.f_chip = fonts.role_font(_MSG_META_PT, True)
        self.f_icon = fonts.role_font(_MSG_BODY_PT, True)
        # 预建字体度量：240Hz 平滑滚动每帧都会 paint 所有可见卡片，别在 paint 里反复建 QFontMetrics
        self._fm_title = QtGui.QFontMetrics(self.f_title)
        self._fm_title_bold = QtGui.QFontMetrics(self.f_title_bold)
        self._fm_body = QtGui.QFontMetrics(self.f_body)
        self._fm_meta = QtGui.QFontMetrics(self.f_meta)
        self._fm_chip = QtGui.QFontMetrics(self.f_chip)
        self._wrap_cache = {}

    def clear_cache(self):
        self._wrap_cache.clear()

    def _view(self):
        return self.dock

    def _row(self, index):
        rows = getattr(self._view(), "_rows", [])
        return rows[index.row()] if 0 <= index.row() < len(rows) else None

    def _width(self, option=None):
        view = self._view()
        width = view.list.viewport().width() if view is not None else 0
        if width <= 40 and option is not None:
            width = option.rect.width()
        return max(60, int(width) - 4)       # 卡片左右各留 2px

    # ------------------------------------------------------------ 排版量高
    def _measure_lines(self, text, width):
        """QTextLayout 量行数（WrapAtWordBoundaryOrAnywhere，长单词也不会溢出）。"""
        layout = QtGui.QTextLayout(text, self.f_body)
        opt = QtGui.QTextOption()
        opt.setWrapMode(QtGui.QTextOption.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(opt)
        layout.beginLayout()
        count = 0
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(max(1, int(width)))
            count += 1
        layout.endLayout()
        return count

    def _body(self, index, width):
        """返回 (显示文本, 行数, 行高)。超长时按能装下的最长前缀 + 省略号结尾。"""
        key = (index.row(), int(width))
        cached = self._wrap_cache.get(key)
        if cached is not None:
            return cached
        row = self._row(index) or {}
        text = (str(row.get("text") or "")
                .replace("\r", " ").replace("\n", "  "))
        line_h = max(1, self._fm_body.lineSpacing())
        max_lines = _正文行上限
        lines = self._measure_lines(text, width)
        if lines > max_lines:
            lo, hi = 0, len(text)
            while lo < hi:                   # 二分：最长的能装进 max_lines 行的前缀
                mid = (lo + hi + 1) // 2
                trial = text[:mid].rstrip() + "…"
                if self._measure_lines(trial, width) <= max_lines:
                    lo = mid
                else:
                    hi = mid - 1
            text = text[:lo].rstrip() + "…"
            lines = self._measure_lines(text, width)
        result = (text, max(1, min(max_lines, lines)), line_h)
        self._wrap_cache[key] = result
        return result

    def _metrics(self, index, width):
        pad = _u(_内边)
        title_h = max(self._fm_title.height(), _u(16))
        _text, lines, line_h = self._body(index, width - 2 * pad - _u(_图标列))
        body_h = lines * line_h
        return pad, title_h, body_h

    def _card_height(self, index, width):
        pad, title_h, body_h = self._metrics(index, width)
        return 2 * pad + title_h + _u(4) + body_h

    # ------------------------------------------------------------ 绘制
    def sizeHint(self, option, index):
        row = self._row(index)
        if row is None:
            return super().sizeHint(option, index)
        width = self._width(option)
        return QtCore.QSize(width, self._card_height(index, width) + _u(_卡间距))

    def paint(self, painter, option, index):
        row = self._row(index)
        if row is None:
            super().paint(painter, option, index)
            return
        view = self._view()
        colors = view.colors()
        level = row.get("level") if row.get("level") in 外观 else "info"
        icon, level_color = 外观[level]
        old = bool(row.get("旧"))
        width = self._width(option)

        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        rect = option.rect
        gap = _u(_卡间距)
        card = QtCore.QRectF(rect.left() + 2, rect.top() + 1,
                             max(10, rect.width() - 4),
                             max(10, rect.height() - gap - 1))
        radius = _u(_卡半径)

        hovered = index.row() == view.hover_row()
        pressed = index.row() == view.press_row()
        bg_key = "row_press" if pressed else ("row_hover" if hovered else "row_bg")
        path = QtGui.QPainterPath()
        path.addRoundedRect(card, radius, radius)
        painter.fillPath(path, QtGui.QColor(colors[bg_key]))

        pad, title_h, _body_h = self._metrics(index, width)
        top = card.top() + pad

        if row.get("未读"):                  # 未读：左边一条级别色竖条
            bar = QtCore.QRectF(card.left() + 1.5, card.top() + _u(7),
                                3, max(6.0, card.height() - _u(14)))
            bar_path = QtGui.QPainterPath()
            bar_path.addRoundedRect(bar, 1.5, 1.5)
            painter.fillPath(bar_path, QtGui.QColor(level_color))

        icon_color = _mix(level_color, colors["row_bg"], 0.45) if old else QtGui.QColor(level_color)
        text_color = QtGui.QColor(colors["muted"] if old else colors["fg"])
        painter.setFont(self.f_icon)
        painter.setPen(icon_color)
        painter.drawText(QtCore.QRectF(card.left() + pad, top, _u(_图标列), title_h),
                         QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, icon)

        # 时间：8pt，右对齐（同用户要求；Tk 的卡片把它放在正文下面的那行）
        when = ""
        try:
            when = time.strftime("%H:%M", time.localtime(float(row.get("t") or 0)))
        except Exception:
            pass
        meta_fm = self._fm_meta
        right = card.right() - pad
        time_w = meta_fm.horizontalAdvance(when)
        painter.setFont(self.f_meta)
        painter.setPen(QtGui.QColor(colors["muted"]))
        painter.drawText(QtCore.QRectF(right - time_w - 2, top, time_w + 2, title_h),
                         QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter, when)

        # 标题行：图标列右边是级别名（未读加粗）+ 上次运行 + ×N
        x = card.left() + pad + _u(_图标列)
        avail = max(20.0, right - time_w - _u(10) - x)
        unread = bool(row.get("未读"))
        title_font = self.f_title_bold if unread else self.f_title
        title_fm = self._fm_title_bold if unread else self._fm_title
        name = tr(级别名.get(level, ""))
        name = title_fm.elidedText(name, QtCore.Qt.ElideRight, int(avail))
        painter.setFont(title_font)
        painter.setPen(text_color)
        painter.drawText(QtCore.QRectF(x, top, avail, title_h),
                         QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, name)
        x += title_fm.horizontalAdvance(name)

        if old:
            tag = tr("(上次运行)")
            painter.setFont(self.f_meta)
            painter.setPen(QtGui.QColor(colors["muted"]))
            painter.drawText(QtCore.QRectF(x + _u(6), top, meta_fm.horizontalAdvance(tag) + 4,
                                           title_h),
                             QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, tag)
            x += _u(6) + meta_fm.horizontalAdvance(tag)

        count = int(row.get("n") or 1)
        if count > 1:
            chip_text = "×%d" % count
            chip_fm = self._fm_chip
            chip_w = chip_fm.horizontalAdvance(chip_text) + _u(12)
            chip_h = _u(16)
            chip_x = x + _u(8)
            if chip_x + chip_w <= right - time_w - _u(4):
                chip = QtCore.QRectF(chip_x, top + (title_h - chip_h) / 2.0,
                                     chip_w, chip_h)
                chip_path = QtGui.QPainterPath()
                chip_path.addRoundedRect(chip, chip_h / 2.0, chip_h / 2.0)
                painter.fillPath(chip_path, QtGui.QColor(level_color))
                # 同 Tk：黄/绿底配深字，其余配白字
                chip_fg = "#1b1b1b" if level in ("warn", "ok") else "#ffffff"
                painter.setFont(self.f_chip)
                painter.setPen(QtGui.QColor(chip_fg))
                painter.drawText(chip, QtCore.Qt.AlignCenter, chip_text)

        # 正文：10pt 自动折行
        body_text, _lines, _line_h = self._body(index, width - 2 * pad - _u(_图标列))
        opt = QtGui.QTextOption()
        opt.setWrapMode(QtGui.QTextOption.WrapAtWordBoundaryOrAnywhere)
        layout = QtGui.QTextLayout(body_text, self.f_body)
        layout.setTextOption(opt)
        layout.beginLayout()
        y = 0.0
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(max(1, width - 2 * pad - _u(_图标列)))
            # QTextLayout 不会自己给行排 y；不设 position 所有行会叠在 0 处
            line.setPosition(QtCore.QPointF(0, y))
            y += line.height()
        layout.endLayout()
        painter.setPen(text_color)
        layout.draw(painter, QtCore.QPointF(
            card.left() + pad + _u(_图标列),
            top + title_h + _u(4)))
        painter.restore()


class _Panel(QtWidgets.QWidget):
    """抽屉的圆角卡片底（底色 + 1px 描边）；内容是它的子控件，随窗口缩放重排。"""

    def __init__(self, dock):
        super().__init__(dock)
        self.dock = dock
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)

    def paintEvent(self, _event):
        colors = self.dock.colors()
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        radius = float(_u(_圆角))
        rect = QtCore.QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        path = QtGui.QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        painter.fillPath(path, QtGui.QColor(colors["card_bg"]))
        painter.setPen(QtGui.QPen(QtGui.QColor(colors["border"]), 1))
        painter.drawPath(path)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.dock.layout_content()


class MessageDock(QtWidgets.QDockWidget):
    """消息中心面板。refresh() 从 store 重画列表;显示出来时把未读清零。

    外部用法不变（window.py / 测试仍然 addDockWidget + show/hide + set_theme）；
    内部自己把停靠面板变成右下角的悬浮卡片。
    """

    def __init__(self, parent, store, theme, close_on_outside_click=False):
        super().__init__(tr("消息中心"), parent)
        self.store = store
        self.theme = dict(theme or {})
        self._parent = parent
        self._outside = False
        self._bell = None
        self._rows = []
        self._hover = -1
        self._press = -1
        self._slide = 0.0
        self._becoming_overlay = False
        self.setObjectName("message_dock")       # saveState 需要 objectName
        self.setAllowedAreas(QtCore.Qt.RightDockWidgetArea | QtCore.Qt.LeftDockWidgetArea)
        # 浮动时不要系统标题栏/边框：自己画圆角卡片（空标题栏 = 不占高度）
        self.setTitleBarWidget(QtWidgets.QWidget(self))
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setMinimumSize(0, 0)
        self.setContentsMargins(0, 0, 0, 0)

        self.panel = _Panel(self)
        self.setWidget(self.panel)
        self._content = QtWidgets.QWidget(self.panel)

        root = QtWidgets.QVBoxLayout(self._content)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- 顶栏：消息中心 + 条数徽标 + ✕（同 Tk 的顶栏文案） ----
        header = QtWidgets.QWidget(self._content)
        h = QtWidgets.QHBoxLayout(header)
        h.setContentsMargins(_u(14), _u(12), _u(14), _u(8))
        h.setSpacing(_u(10))
        self.title_label = QtWidgets.QLabel(tr("消息中心"), header)
        self.title_label.setFont(fonts.role_font(_MSG_TITLE_PT, True))
        h.addWidget(self.title_label)
        h.addStretch(1)
        self.badge_label = QtWidgets.QLabel("", header)
        self.badge_label.setFont(fonts.role_font(_MSG_META_PT))
        h.addWidget(self.badge_label)
        self.header_close = IconToolButton(header)
        self.header_close.setText("✕")
        self.header_close.setFont(fonts.role_font(_MSG_TITLE_PT))
        self.header_close.setAutoRaise(True)
        self.header_close.setCursor(QtCore.Qt.PointingHandCursor)
        self.header_close.clicked.connect(self.close)
        h.addWidget(self.header_close)
        root.addWidget(header)

        # ---- 中部：空态 / 消息卡片列表 ----
        self.stack = QtWidgets.QStackedWidget(self._content)
        self.empty_page = QtWidgets.QWidget(self.stack)
        ev = QtWidgets.QVBoxLayout(self.empty_page)
        ev.setContentsMargins(_u(20), _u(20), _u(20), _u(20))
        ev.setSpacing(_u(8))
        ev.addStretch(1)
        self.empty_icon = QtWidgets.QLabel("🔔", self.empty_page)
        self.empty_icon.setFont(fonts.role_font(20))
        self.empty_icon.setAlignment(QtCore.Qt.AlignHCenter)
        ev.addWidget(self.empty_icon)
        self.empty_title = QtWidgets.QLabel(tr("还没有消息"), self.empty_page)
        self.empty_title.setFont(fonts.role_font(10))
        self.empty_title.setAlignment(QtCore.Qt.AlignHCenter)
        ev.addWidget(self.empty_title)
        self.empty_hint = QtWidgets.QLabel(tr("操作提示会记在这里，吐司消失后也能回看"),
                                           self.empty_page)
        self.empty_hint.setFont(fonts.role_font(_MSG_META_PT))
        self.empty_hint.setAlignment(QtCore.Qt.AlignHCenter)
        self.empty_hint.setWordWrap(True)
        ev.addWidget(self.empty_hint)
        ev.addStretch(1)
        self.stack.addWidget(self.empty_page)

        list_holder = QtWidgets.QWidget(self.stack)
        lv = QtWidgets.QVBoxLayout(list_holder)
        lv.setContentsMargins(_u(12), _u(2), _u(6), _u(8))
        self.list = SmoothList(list_holder)
        self.list.setObjectName("msgList")
        self.list.setWordWrap(True)
        self.list.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.list.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.list.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.list.setUniformItemSizes(False)
        self.list.setSpacing(0)
        self.list.setFocusPolicy(QtCore.Qt.NoFocus)      # Tk 的 Canvas 列表 takefocus=0
        self.list.setMouseTracking(True)
        self.list.viewport().setMouseTracking(True)
        # 全局 QSS 给 QListWidget 画了白底圆角框；卡片自己画底，这里只留透明 + 滚动条
        self.list.setStyleSheet(
            "QListWidget#msgList{background:transparent;border:none;padding:0;}"
            "QListWidget#msgList::item{background:transparent;border:none;padding:0;}"
            "QListWidget#msgList::item:hover{background:transparent;}"
            "QListWidget#msgList::item:selected{background:transparent;}")
        self.delegate = _MessageDelegate(self.list, self)
        self.list.setItemDelegate(self.delegate)
        self.list.viewport().installEventFilter(self)
        lv.addWidget(self.list, 1)
        self.stack.addWidget(list_holder)
        self.list_holder = list_holder
        root.addWidget(self.stack, 1)

        # ---- 底栏：灰字脚注 + 清空（幽灵）+ ✕ 关闭（实心渐变，同 Tk） ----
        footer = QtWidgets.QWidget(self._content)
        f = QtWidgets.QHBoxLayout(footer)
        f.setContentsMargins(_u(14), _u(6), _u(14), _u(10))
        f.setSpacing(_u(8))
        self.footnote_label = QtWidgets.QLabel(tr("灰字为上次运行留下"), footer)
        self.footnote_label.setFont(fonts.role_font(_MSG_META_PT))
        f.addWidget(self.footnote_label)
        f.addStretch(1)
        self.clear_btn = QtWidgets.QToolButton(footer)
        self.clear_btn.setText(tr("清空"))
        self.clear_btn.setFont(fonts.role_font(9))
        self.clear_btn.setAutoRaise(True)
        self.clear_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.clear_btn.clicked.connect(self._clear)
        f.addWidget(self.clear_btn)
        self.close_btn = GradientButton(tr("✕ 关闭"), kind="neutral", theme=self.theme,
                                        height=24, font_pt=9.0)
        # Tk 的 ✕ 关闭 是 width=px(58)/height=px(24)；GradientButton 自量宽会按 15 磅
        # 缓存吃成 100+，这里改成显式尺寸，底栏按钮才和 Tk 一样小巧
        self.close_btn.setFixedWidth(_u(58))
        self.close_btn.setFixedHeight(_u(24))
        self.close_btn.clicked.connect(self.close)
        f.addWidget(self.close_btn)
        root.addWidget(footer)

        self._slide_anim = FrameAnim(self)
        self._slide_anim.setDuration(_滑入ms)
        self._slide_anim.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        self._slide_anim.setStartValue(1.0)
        self._slide_anim.setEndValue(0.0)
        self._slide_anim.valueChanged.connect(self._apply_slide)

        self._apply_theme()
        try:
            if parent is not None:
                parent.installEventFilter(self)
        except Exception:
            pass
        self.visibilityChanged.connect(self._on_visible)
        self.refresh()
        self.set_close_on_outside_click(close_on_outside_click)

    # ------------------------------------------------------------ 颜色/主题
    def colors(self):
        theme = self.theme or {}
        dark = look.is_dark(theme)
        fg = theme.get("fg", "#000000")
        muted = theme.get("muted_fg", "#888888")
        card_bg = theme.get("card_bg") or ("#262626" if dark else "#ffffff")
        row_bg = theme.get("row_bg") or ("#2f2f2f" if dark else "#f5f5f5")
        border = theme.get("border") or ("#3c3c3c" if dark else "#d8d8d8")
        return {
            "fg": fg,
            "muted": muted,
            "card_bg": card_bg,
            "row_bg": row_bg,
            "border": border,
            "row_hover": _mix(row_bg, fg, 0.06).name(),
            "row_press": _mix(row_bg, fg, 0.10).name(),
        }

    def card_bg(self):
        return self.colors()["card_bg"]

    @staticmethod
    def _paint_label(label, color):
        pal = label.palette()
        pal.setColor(QtGui.QPalette.WindowText, QtGui.QColor(color))
        label.setPalette(pal)

    def _apply_theme(self):
        colors = self.colors()
        fg, muted = colors["fg"], colors["muted"]
        for label in (self.title_label, self.empty_title):
            self._paint_label(label, fg)
        for label in (self.badge_label, self.footnote_label, self.empty_hint,
                      self.empty_icon):
            self._paint_label(label, muted)
        self.header_close.setStyleSheet(
            "QToolButton{color:%s;background:transparent;border:none;padding:0 2px;}"
            "QToolButton:hover{color:%s;}" % (muted, fg))
        self.clear_btn.setStyleSheet(
            "QToolButton{color:%s;background:transparent;border:none;padding:2px 6px;}"
            "QToolButton:hover{color:%s;}" % (muted, fg))
        self.close_btn.set_theme(self.theme)
        self.close_btn.set_corner_bg(colors["card_bg"])
        pal = self.list.palette()
        pal.setColor(QtGui.QPalette.Base, QtGui.QColor(colors["card_bg"]))
        pal.setColor(QtGui.QPalette.Window, QtGui.QColor(colors["card_bg"]))
        pal.setColor(QtGui.QPalette.Text, QtGui.QColor(fg))
        self.list.setPalette(pal)
        self.delegate.clear_cache()
        self.panel.update()

    def set_theme(self, theme):
        self.theme = dict(theme or {})
        self._apply_theme()
        self.refresh()

    # ------------------------------------------------------------ 抽屉几何
    def _overlay_parent(self):
        return self._parent if self._parent is not None else self.parentWidget()

    def place_overlay(self):
        """贴主窗口右下角（同 Tk _目标几何）：宽 372、最高 560、离右/下边 10。"""
        parent = self._overlay_parent()
        if parent is None:
            return
        try:
            origin = parent.mapToGlobal(QtCore.QPoint(0, 0))
            mw, mh = parent.width(), parent.height()
        except Exception:
            return
        margin = _u(_边距)
        width = min(_u(_宽), max(_u(180), mw - 2 * margin))
        height = int(min(_u(_高上限), max(_u(160), mh - 2 * margin)))
        x = origin.x() + mw - width - margin
        y = origin.y() + mh - height - margin
        self.setGeometry(x, y, width, height)

    def layout_content(self):
        """内容整体缩进圆角里（同 Tk 的内缩），滑入时横向平移它。"""
        inset = _u(_圆角) + _u(2)
        width = max(1, self.panel.width() - 2 * inset)
        height = max(1, self.panel.height() - 2 * inset)
        x = inset + int(round(self._slide * self.panel.width()))
        self._content.setGeometry(x, inset, width, height)

    def _apply_slide(self, value):
        try:
            self._slide = float(value)
        except Exception:
            self._slide = 0.0
        self.layout_content()

    def _slide_in(self):
        self._slide_anim.stop()
        self._slide = 1.0
        self.layout_content()
        self._slide_anim.start()

    # ------------------------------------------------------------ 显示/收起
    def showEvent(self, event):
        super().showEvent(event)
        if self._becoming_overlay:
            return
        if not self.isFloating():
            # 第一次 show：从"停靠面板"改成右下角的无边框浮窗。
            # 调用方（window.py）的 addDockWidget 不用改。
            self._becoming_overlay = True
            try:
                self.setFloating(True)
                self.setWindowFlags(QtCore.Qt.Tool | QtCore.Qt.FramelessWindowHint)
                self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
                self.place_overlay()
                self.show()
            finally:
                self._becoming_overlay = False
        self.place_overlay()
        self._slide_in()

    def hideEvent(self, event):
        self._slide_anim.stop()
        self._slide = 0.0
        self.layout_content()
        super().hideEvent(event)

    # ---- 点消息中心以外就收起(配置键 msg_click_outside_close,默认关;同 Tk 版) ----
    def set_close_on_outside_click(self, on):
        """开着才在整个应用上挂点击监听;关掉就摘掉,不白占事件循环。"""
        on = bool(on)
        if on == self._outside:
            return
        self._outside = on
        app = QtWidgets.QApplication.instance()
        if app is None:
            return
        if on:
            app.installEventFilter(self)
        else:
            app.removeEventFilter(self)

    def set_bell(self, widget):
        """铃铛按钮自己负责开关面板,不能被「点外面」当成外部点击(否则点铃铛 = 先关再开)。"""
        self._bell = widget

    def _inside_dock_or_bell(self, obj):
        w = obj if isinstance(obj, QtWidgets.QWidget) else None
        while w is not None:
            if w is self or w is self._bell:
                return True
            w = w.parentWidget()
        return False

    def eventFilter(self, obj, ev):
        # 跟着主窗口走：移动/缩放时重新贴右下；最小化/藏进托盘时一起收起
        if obj is self._parent:
            kind = ev.type()
            if kind in (QtCore.QEvent.Move, QtCore.QEvent.Resize):
                if self.isFloating():
                    self.place_overlay()
            elif kind == QtCore.QEvent.WindowStateChange:
                try:
                    if self._parent.isMinimized() and self.isVisible():
                        self.hide()
                except Exception:
                    pass
            elif kind == QtCore.QEvent.Hide:
                if self.isVisible():
                    self.hide()
            return False

        if obj is self.list.viewport():
            kind = ev.type()
            if kind == QtCore.QEvent.MouseMove:
                pos = ev.position().toPoint() if hasattr(ev, "position") else ev.pos()
                self.set_hover_row(self.list.indexAt(pos).row())
            elif kind == QtCore.QEvent.Leave:
                self.set_hover_row(-1)
            elif kind == QtCore.QEvent.MouseButtonPress:
                if ev.button() == QtCore.Qt.LeftButton:
                    pos = ev.position().toPoint() if hasattr(ev, "position") else ev.pos()
                    self._press = self.list.indexAt(pos).row()
                    self.list.viewport().update()
            elif kind == QtCore.QEvent.MouseButtonRelease:
                self._press = -1
                self.list.viewport().update()
            return False

        if (self._outside and self.isVisible()
                and ev.type() == QtCore.QEvent.MouseButtonPress
                and isinstance(obj, QtWidgets.QWidget)
                and obj is not self._parent
                and obj.window() is self._parent
                and not self._inside_dock_or_bell(obj)):
            # 只在点中主窗口里的控件时收起；弹出的对话框 / 菜单是别的顶层窗口,不算。
            # ⚠ 鼠标按下会沿父控件链往上冒:点面板里的控件时,事件随后还会被送给主窗口本身
            # (它不在面板里),必须把「主窗口自己」排除掉,否则点面板也被当成点外面
            self.hide()
        return False

    # ------------------------------------------------------------ 悬停/点击反馈
    def hover_row(self):
        return self._hover

    def press_row(self):
        return self._press

    def set_hover_row(self, row):
        row = int(row)
        if row == self._hover:
            return
        self._hover = row
        self.list.viewport().update()

    # ------------------------------------------------------------ 数据/重画
    def refresh(self):
        items = self.store.全部() if self.store is not None else []
        self._rows = _分组(items)
        self._hover = -1
        self._press = -1
        self.list.clear()
        self.delegate.clear_cache()
        for _row in self._rows:
            self.list.addItem(QtWidgets.QListWidgetItem(""))
        if self._rows:
            self.stack.setCurrentWidget(self.list_holder)
            self.list.doItemsLayout()
            self.list.scrollToBottom()
            # 布局还没算完时 scrollToBottom 到不了底；排到下一轮事件再补一次
            QtCore.QTimer.singleShot(0, self.list.scrollToBottom)
        else:
            self.stack.setCurrentWidget(self.empty_page)
        self.badge_label.setText(trp("{0} 条", len(self._rows)) if self._rows else "")
        self.list.viewport().update()

    def _on_visible(self, visible):
        if visible and self.store is not None:
            self.store.标记已读()
            self.refresh()
            p = self._overlay_parent()
            if hasattr(p, "_refresh_msg_badge"):
                p._refresh_msg_badge()

    def _clear(self):
        if self.store is None:
            return
        self.store.clear()
        self.refresh()
        p = self._overlay_parent()
        if hasattr(p, "_refresh_msg_badge"):
            p._refresh_msg_badge()

    def closeEvent(self, event):
        # 只关面板，**不拆**「点外面就收起」的事件过滤器：铃铛再打开时它还要继续生效
        # （拆掉的话重新打开后面板就再不响应外部点击了）。面板隐藏时 eventFilter
        # 第一句 isVisible() 就返回，留着不白占事件循环。
        super().closeEvent(event)
