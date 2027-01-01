# ui/qt_main/messages.py
"""Qt 版消息中心:贴主窗口右下角的悬浮抽屉,外观对齐 Tk ui/message_center.py。

和 Tk 版共用同一份存档(utils.message_store),warn/error 跨次运行保留。
Tk 版是自绘的无边框滑出抽屉(贴右下、宽 372、最高 560、圆角 + 描边);
Qt 直接创建无边框浮窗，透明容器固定在主窗口右下，圆角底板和内容一起滑动。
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
from ui.qt_data_colors import DataLabel, ink
from ui.qt_main.toast import draw_level_icon, message_formats
from ui.qt_main import fonts, look, popup_backdrop  # noqa: E402
from ui.qt_main.grad_button import tk  # noqa: E402
from utils import fx
from utils.dpi import px as _dpi_px  # noqa: E402
from ui.qt_motion import hover_edge
from ui.qt_frame_anim import FrameAnim  # noqa: E402
from ui.qt_button_icons import IconToolButton, draw as draw_icon  # noqa: E402
from utils.message_store import 外观, 级别名  # noqa: E402

# 设计尺寸全部照抄 Tk ui/message_center.py（Tk 里是物理像素）：
#   _宽 372 / _边距 10 / _高上限 560；卡片圆角 10、内边 11、图标列 17。
_宽 = 372
_边距 = 10
_高上限 = 560
_圆角 = 12               # Qt 自己画抗锯齿圆角；Tk 在 Win11 上交给 DWM，约 8px
_卡半径 = 10
_内边 = 11
_卡间距 = 6
_正文行上限 = 3          # 点击长消息可展开全文
_滑入ms = 128
_滑出ms = 108

_MSG_TITLE_PT = 10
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
        if same and bool(top.get("旧")) == bool(x.get("旧")):
            groups[-1].append(x)
        else:
            groups.append([x])
    rows = []
    for group in groups:
        x = group[-1]                       # 用最后一条的时间与文案
        level = x.get("level") if x.get("level") in 外观 else "info"
        rows.append({
            # 全部() 返回浅拷贝，同一时刻的不同消息也能在刷新时独立定位。
            "identity": (id(x), x.get("t")),
            "level": level,
            "text": str(x.get("text") or ""),
            "t": float(x.get("t") or 0),
            "旧": bool(x.get("旧")),
            "未读": any(bool(v.get("未读")) for v in group),
            "n": sum(int(v.get("n") or 1) for v in group),
        })
    return rows


class _MessageDelegate(QtWidgets.QStyledItemDelegate):
    """等级徽标、时间、重复次数与可展开的正文。"""

    def __init__(self, view, dock):
        super().__init__(view)
        self.dock = dock
        self.f_title_bold = fonts.role_font(_MSG_TITLE_PT, True)
        self.f_body = fonts.role_font(_MSG_BODY_PT)
        self.f_meta = fonts.role_font(_MSG_META_PT)
        # 预建字体度量：240Hz 平滑滚动每帧都会 paint 所有可见卡片，别在 paint 里反复建 QFontMetrics
        self._fm_title_bold = QtGui.QFontMetrics(self.f_title_bold)
        self._fm_meta = QtGui.QFontMetrics(self.f_meta)
        self._wrap_cache = {}
        self.update_metrics()

    def update_metrics(self):
        # 各行共用这些尺寸。按批次读取缩放，量高、绘制和展开采用同一套边距。
        self.pad = _u(_内边)
        self.gap = _u(_卡间距)
        self.title_h = max(self._fm_title_bold.height(), _u(18))
        self.text_gap = _u(4)
        self.more_h = _u(14)
        self.min_height = 2 * self.pad + self.title_h + self.text_gap + self.gap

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
    def _body(self, index, width):
        """量高与绘制共用排版结果，滚动时不重复拆行。"""
        row = self._row(index)
        expanded = self.dock._expanded == row["identity"]
        key = (row["text"], int(width), expanded)
        if key in self._wrap_cache:
            return self._wrap_cache[key]
        text = row["text"].replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\u2028")
        opt = QtGui.QTextOption()
        opt.setWrapMode(QtGui.QTextOption.WrapAtWordBoundaryOrAnywhere)
        layout = QtGui.QTextLayout(text, self.f_body)
        layout.setFormats(message_formats(text, self.dock.theme))
        layout.setTextOption(opt)
        layout.setCacheEnabled(True)
        layout.beginLayout()
        y = 0
        clipped = False
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(max(1, width))
            if not expanded and layout.lineCount() > _正文行上限:
                clipped = True
                break
            line.setPosition(QtCore.QPointF(0, y))
            y += line.height()
        layout.endLayout()
        result = layout, int(y), clipped
        if len(self._wrap_cache) >= 512:
            self._wrap_cache.clear()
        self._wrap_cache[key] = result
        return result

    # ------------------------------------------------------------ 绘制
    def sizeHint(self, option, index):
        row = self._row(index)
        if row is None:
            return super().sizeHint(option, index)
        width = self._width(option)
        _, height, clipped = self._body(index, width - 2 * self.pad)
        return QtCore.QSize(width, self.min_height + height + (self.more_h if clipped else 0))

    def paint(self, painter, option, index):
        row = self._row(index)
        if row is None:
            super().paint(painter, option, index)
            return
        view = self._view()
        colors = view.colors()
        level = row.get("level") if row.get("level") in 外观 else "info"
        level_color = 外观[level][1]
        old = bool(row.get("旧"))
        width = self._width(option)

        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        rect = option.rect
        card = QtCore.QRectF(rect.left() + 2, rect.top() + 1,
                             max(10, rect.width() - 4),
                             max(10, rect.height() - self.gap - 1))
        radius = _u(_卡半径)

        hovered = index.row() == view.hover_row()
        pressed = index.row() == view.press_row()
        bg_key = "row_press" if pressed else ("row_hover" if hovered else "row_bg")
        path = QtGui.QPainterPath()
        path.addRoundedRect(card, radius, radius)
        painter.setBrush(QtGui.QColor(colors[bg_key]))
        painter.setPen(QtGui.QPen(QtGui.QColor(colors["accent"] if hovered else colors["edge"]), 1))
        painter.drawPath(path)
        pad, title_h = self.pad, self.title_h
        top = card.top() + pad
        x, right = card.left() + pad, card.right() - pad
        center = top + title_h / 2
        # 等级图标和未读圆点分开，已读后仍可辨认错误和警告。
        badge = QtCore.QRectF(x, top, title_h, title_h)
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(_mix(colors[bg_key], level_color, .18))
        painter.drawEllipse(badge)
        draw_level_icon(painter, level, _mix(level_color, colors["fg"], .22),
                        badge.center().x(), center, title_h * .22, 1.8)
        x += title_h + _u(7)
        if row["未读"]:
            painter.setBrush(QtGui.QColor(level_color))
            painter.setPen(QtCore.Qt.NoPen)
            painter.drawEllipse(QtCore.QPointF(right - 4, center), 3.5, 3.5)
            right -= _u(14)
        try:
            when = time.strftime("%H:%M", time.localtime(row["t"]))
        except (ValueError, OverflowError, OSError):
            when = ""
        if old:
            when = tr("(上次运行)") + "  " + when
        when = self._fm_meta.elidedText(when, QtCore.Qt.ElideLeft, int((right - x) * .58))
        time_w = self._fm_meta.horizontalAdvance(when) + 2
        painter.setFont(self.f_meta)
        painter.setPen(view.time_ink)
        painter.drawText(QtCore.QRectF(right - time_w, top, time_w, title_h),
                         QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter, when)
        avail = max(1, int(right - time_w - x - 5))
        title = tr(级别名[level])
        if row["n"] > 1:
            title += "  ×%d" % row["n"]
        painter.setFont(self.f_title_bold)
        painter.setPen(view.level_ink[level])
        painter.drawText(QtCore.QRectF(x, top, avail, title_h), QtCore.Qt.AlignVCenter,
                         self._fm_title_bold.elidedText(title, QtCore.Qt.ElideRight, avail))

        layout, height, clipped = self._body(index, width - 2 * pad)
        pos = QtCore.QPointF(card.left() + pad, top + title_h + self.text_gap)
        painter.setPen(QtGui.QColor(colors["muted"] if old else colors["fg"]))
        # 超过正文上限的行只用于判断省略。
        for i in range(_正文行上限 if clipped else layout.lineCount()):
            layout.lineAt(i).draw(painter, pos)
        if clipped:
            painter.setPen(QtGui.QColor(colors["accent"]))
            painter.drawText(QtCore.QRectF(pos.x(), pos.y() + height, width - 2 * pad, self.more_h),
                             QtCore.Qt.AlignCenter, "···")
        painter.restore()


class _DrawerButton(QtWidgets.QToolButton):
    """滑动快照结束后再开始悬停动画。"""

    def enterEvent(self, event):
        super().enterEvent(event)
        if not self.window()._slide_cache.isEnabled():
            hover_edge(self, True)

    def leaveEvent(self, event):
        hover_edge(self, False)
        super().leaveEvent(event)

    def changeEvent(self, event):
        if event.type() == QtCore.QEvent.EnabledChange and not self.isEnabled():
            hover_edge(self, False)
        super().changeEvent(event)


class _SlideCache(QtWidgets.QGraphicsEffect):
    """只在滑动时复用整板透明快照，真实子控件仍照常接受输入。"""

    def __init__(self, panel):
        super().__init__(panel)
        self.pix = None
        self.setEnabled(False)

    def invalidate(self):
        self.pix = None

    def stop(self):
        self.setEnabled(False)
        self.invalidate()

    def draw(self, painter):
        if self.pix is None or self.pix.devicePixelRatioF() != self.parent().devicePixelRatioF():
            pix = self.sourcePixmap(QtCore.Qt.LogicalCoordinates, None, QtWidgets.QGraphicsEffect.NoPad)
            if pix.isNull():
                self.drawSource(painter)
                return
            self.pix = pix
        painter.drawPixmap(0, 0, self.pix)


class _Panel(QtWidgets.QWidget):
    """抽屉的圆角卡片底（底色 + 1px 描边）；内容是它的子控件，随窗口缩放重排。"""

    def __init__(self, dock):
        super().__init__(dock.widget())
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
        painter.fillPath(path, popup_backdrop.brush(self, colors["card_bg"]))
        painter.setPen(QtGui.QPen(QtGui.QColor(colors["border"]), 1))
        painter.drawPath(path)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.dock.layout_content()


class MessageDock(QtWidgets.QDockWidget):
    """右下角浮动抽屉。用户操作可反转动画，主窗隐藏时直接停止。"""

    def __init__(self, parent, store, theme, close_on_outside_click=False):
        super().__init__(tr("消息中心"), parent)
        self.store = store
        self.theme = dict(theme or {})
        self._parent = parent
        self._outside = False
        self._bell = None
        self._rows = []
        self._expanded = None
        self._recent = set()
        self._hover = -1
        self._press = -1
        self._slide = 1.0
        self.closing = False
        self.setWindowFlags(QtCore.Qt.Tool | QtCore.Qt.FramelessWindowHint)
        self.setObjectName("message_dock")       # saveState 需要 objectName
        self.setAllowedAreas(QtCore.Qt.RightDockWidgetArea | QtCore.Qt.LeftDockWidgetArea)
        # 浮动时不要系统标题栏/边框：自己画圆角卡片（空标题栏 = 不占高度）
        self.setTitleBarWidget(QtWidgets.QWidget(self))
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setMinimumSize(0, 0)
        self.setContentsMargins(0, 0, 0, 0)

        # QDockWidget 管理固定的裁剪容器，避免在动画中反复重排内容或移动原生窗口。
        viewport = QtWidgets.QWidget(self)
        viewport.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        self.setWidget(viewport)
        self.panel = _Panel(self)
        self._slide_cache = _SlideCache(self.panel)
        self.panel.setGraphicsEffect(self._slide_cache)
        viewport.installEventFilter(self)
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
        self.title_label.setFont(fonts.role_font(13, True))
        h.addWidget(self.title_label)
        self.badge_label = DataLabel(header)
        self.badge_label.setFont(fonts.role_font(_MSG_META_PT))
        h.addWidget(self.badge_label)
        h.addStretch(1)
        self.header_close = IconToolButton(header)
        self.header_close.setText("×")
        self.header_close.setAccessibleName(tr("关闭"))
        self.header_close.setFont(fonts.role_font(14))
        self.header_close.setFixedSize(_u(26), _u(26))
        self.header_close.setAutoRaise(True)
        self.header_close.setCursor(QtCore.Qt.PointingHandCursor)
        self.header_close.clicked.connect(self.dismiss)
        h.addWidget(self.header_close)
        root.addWidget(header)

        tools = QtWidgets.QVBoxLayout()
        tools.setContentsMargins(_u(14), 0, _u(14), _u(8))
        tools.setSpacing(_u(8))
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText(tr("搜索消息"))
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumHeight(_u(32))
        tools.addWidget(self.search)
        tabs = QtWidgets.QHBoxLayout()
        tabs.setSpacing(_u(6))
        self.all_tab, self.issues_tab = _DrawerButton(), _DrawerButton()
        self.filters = QtWidgets.QButtonGroup(self)
        for tab in (self.all_tab, self.issues_tab):
            self.filters.addButton(tab)
            tab.setCheckable(True)
            tab.setCursor(QtCore.Qt.PointingHandCursor)
            tab.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            tab.setMinimumHeight(_u(28))
            tabs.addWidget(tab)
        self.all_tab.setChecked(True)
        tools.addLayout(tabs)
        root.addLayout(tools)

        # ---- 中部：空态 / 消息卡片列表 ----
        self.stack = QtWidgets.QStackedWidget(self._content)
        self.empty_page = QtWidgets.QWidget(self.stack)
        ev = QtWidgets.QVBoxLayout(self.empty_page)
        ev.setContentsMargins(_u(20), _u(20), _u(20), _u(20))
        ev.setSpacing(_u(8))
        ev.addStretch(1)
        self.empty_icon = QtWidgets.QLabel(self.empty_page)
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
        self.list.verticalScrollBar().valueChanged.connect(self._slide_cache.invalidate)
        self.list.setWordWrap(True)
        self.list.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.list.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.list.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.list.setUniformItemSizes(False)
        self.list.setSpacing(0)
        self.list.setFocusPolicy(QtCore.Qt.StrongFocus)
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
        self.list.itemClicked.connect(self._toggle_body)
        QtGui.QShortcut(QtGui.QKeySequence("Return"), self.list,
                        activated=lambda: self._toggle_body(self.list.currentItem()),
                        context=QtCore.Qt.WidgetShortcut)
        self.list.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._copy_at)
        self.search.textChanged.connect(self._filter_changed)
        self.issues_tab.toggled.connect(self._filter_changed)
        for key, slot in (("Ctrl+F", self.search.setFocus), ("Escape", self._escape)):
            QtGui.QShortcut(QtGui.QKeySequence(key), self, activated=slot)
        QtGui.QShortcut(QtGui.QKeySequence.Copy, self.list, activated=self._copy_current,
                        context=QtCore.Qt.WidgetShortcut)
        lv.addWidget(self.list, 1)
        self.stack.addWidget(list_holder)
        self.list_holder = list_holder
        root.addWidget(self.stack, 1)

        # 底栏保留操作提示和清空入口，关闭统一放在标题栏。
        footer = QtWidgets.QWidget(self._content)
        f = QtWidgets.QHBoxLayout(footer)
        f.setContentsMargins(_u(14), _u(6), _u(14), _u(10))
        f.setSpacing(_u(8))
        self.footnote_label = QtWidgets.QLabel(tr("点击展开长消息，右键复制全文"), footer)
        self.footnote_label.setWordWrap(True)
        self.footnote_label.setFont(fonts.role_font(_MSG_META_PT))
        f.addWidget(self.footnote_label, 1)
        self.clear_btn = _DrawerButton(footer)
        self.clear_btn.setText(tr("清空"))
        self.clear_btn.setFont(fonts.role_font(9))
        self.clear_btn.setAutoRaise(True)
        self.clear_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.clear_btn.setToolTip(tr("清空所有消息，包括未显示的记录"))
        self.clear_btn.clicked.connect(self._confirm_clear)
        self._confirm_timer = QtCore.QTimer(self)
        self._confirm_timer.setSingleShot(True)
        self._confirm_timer.timeout.connect(self._reset_clear)
        self._copy_timer = QtCore.QTimer(self)
        self._copy_timer.setSingleShot(True)
        self._copy_timer.timeout.connect(self._reset_hint)
        f.addWidget(self.clear_btn)
        root.addWidget(footer)

        self._slide_anim = FrameAnim(self, smooth_long_frames=True)
        self._slide_anim.valueChanged.connect(self._apply_slide)
        self._slide_anim.finished.connect(self._finish_slide)

        self._apply_theme()
        try:
            if parent is not None:
                parent.installEventFilter(self)
        except Exception:
            pass
        # 等 showEvent 确定抽屉尺寸后再排版，避免按构造时的临时宽度换行。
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
        accent = theme.get("accent_ink") or ("#84c4ff" if dark else "#1565c0")
        return {
            "accent": accent,
            "edge": _mix(row_bg, fg, .10).name(),
            "tint": _mix(card_bg, accent, .15).name(),
            "fg": fg,
            "muted": muted,
            "card_bg": card_bg,
            "row_bg": row_bg,
            "border": border,
            "row_hover": _mix(row_bg, accent, 0.09).name(),
            "row_press": _mix(row_bg, accent, 0.16).name(),
        }

    def card_bg(self):
        return self.colors()["card_bg"]

    @staticmethod
    def _paint_label(label, color):
        label.setStyleSheet("background:transparent;border:none;color:%s;" % color)

    def _apply_theme(self):
        colors = self.colors()
        fg, muted = colors["fg"], colors["muted"]
        self.time_ink = QtGui.QColor(ink(self.theme, "number"))
        self.level_ink = {level: QtGui.QColor(ink(self.theme, kind))
                          for level, kind in (("info", "key"), ("ok", "good"),
                                              ("warn", "warn"), ("error", "bad"))}
        self.badge_label.set_theme(self.theme)
        for label in (self.title_label, self.empty_title):
            self._paint_label(label, fg)
        for label in (self.footnote_label, self.empty_hint):
            self._paint_label(label, muted)
        size = _u(36)
        dpr = self.devicePixelRatioF()
        icon = QtGui.QPixmap(round(size * dpr), round(size * dpr))
        icon.setDevicePixelRatio(dpr)
        icon.fill(QtCore.Qt.transparent)
        with QtGui.QPainter(icon) as painter:
            draw_icon(self.empty_icon, painter, "🔔", QtCore.QRectF(0, 0, size, size),
                      colors["accent"], schedule=False, hovered=False)
        self.empty_icon.setPixmap(icon)
        self.header_close.setStyleSheet(
            "QToolButton{color:%s;background:transparent;border:none;padding:0 2px;}"
            "QToolButton:hover{color:%s;}" % (muted, fg))
        self.clear_btn.setStyleSheet(
            "QToolButton{color:%s;background:transparent;border:none;padding:2px 6px;}"
            "QToolButton:hover{color:%s;}" % (muted, fg))
        self.badge_label.setStyleSheet(
            "background:%(tint)s;color:%(accent)s;border-radius:9px;padding:2px 8px;" % colors)
        self.search.setStyleSheet(
            "QLineEdit{background:%(row_bg)s;color:%(fg)s;border:1px solid %(edge)s;"
            "border-radius:8px;padding:0 9px;}QLineEdit:focus{border-color:%(accent)s;}" % colors)
        for tab in (self.all_tab, self.issues_tab):
            tab.setStyleSheet(
                "QToolButton{background:%(row_bg)s;color:%(muted)s;border:none;border-radius:7px;}"
                "QToolButton:hover{background:%(row_hover)s;color:%(fg)s;}"
                "QToolButton:checked{background:%(tint)s;color:%(accent)s;font-weight:bold;}" % colors)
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
        self.refresh(keep_position=True)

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
        """内容相对底板固定，只有底板在透明容器里移动。"""
        inset = _u(_圆角) + _u(2)
        self._content.setGeometry(inset, inset, max(1, self.panel.width() - 2 * inset),
                                  max(1, self.panel.height() - 2 * inset))

    def _apply_slide(self, value):
        self._slide = float(value)
        bounds = self.widget().rect()
        self.panel.setGeometry(bounds.translated(round(self._slide * bounds.width()), 0))

    def _animate(self, closing):
        anim = self._slide_anim
        anim.stop()
        self.closing = closing
        end = 1.0 if closing else 0.0
        distance = abs(end - self._slide)
        # “全开”也保持快速响应，轻档仍缩短时长。
        scale = min(1.0, fx.anim_scale())
        if scale <= 0 or distance * self.width() < 1:
            self._finish_slide()
            return
        # 避免收回快照把半帧光带定格在按钮上。
        for button in (self.all_tab, self.issues_tab, self.clear_btn):
            hover_edge(button, False)
        self._slide_cache.setEnabled(True)
        # 反转时短距离也要留出起停时间，避免在几毫秒内突然消失。
        duration = round((_滑出ms if closing else _滑入ms) * scale * distance ** 0.5)
        # QVariantAnimation 更换端点时会按旧进度重算当前值，不能把这些中间值画出来。
        with QtCore.QSignalBlocker(anim):
            anim.setCurrentTime(0)
            anim.setDuration(duration)
            anim.setEasingCurve(QtCore.QEasingCurve.InOutSine if closing else QtCore.QEasingCurve.OutQuad)
            anim.setStartValue(self._slide)
            anim.setEndValue(end)
        anim.start()

    def _finish_slide(self):
        self._slide_cache.stop()
        if self.closing:
            self.hide()
        else:
            self._apply_slide(0.0)
            for button in (self.all_tab, self.issues_tab, self.clear_btn):
                if button.underMouse():
                    hover_edge(button, True)

    def dismiss(self):
        if self.isVisible() and not self.closing:
            self._animate(True)

    def toggle(self):
        if not self.isVisible():
            self.show()
        elif self.closing:
            if self.store is not None and self.store.未读:
                self._read_messages()
            self._animate(False)
        else:
            self.dismiss()

    def showEvent(self, event):
        super().showEvent(event)
        self.place_overlay()
        self._apply_slide(1.0)
        self._read_messages()
        self._animate(False)

    def hideEvent(self, event):
        self._reset_clear()
        self._copy_timer.stop()
        self._reset_hint()
        self._recent.clear()
        self._slide_anim.stop()
        self._slide_cache.stop()
        self.closing = False
        self._apply_slide(1.0)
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
        if obj is self.widget() and ev.type() == QtCore.QEvent.Resize:
            self._slide_cache.invalidate()
            self._apply_slide(self._slide)
            return False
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
                    self._slide_cache.invalidate()
                    self._press = self.list.indexAt(pos).row()
                    self.list.viewport().update()
            elif kind == QtCore.QEvent.MouseButtonRelease:
                self._slide_cache.invalidate()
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
            self.dismiss()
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
        self._slide_cache.invalidate()
        self.list.viewport().update()

    # ------------------------------------------------------------ 数据/重画
    def _filter_changed(self):
        self._expanded = None
        self._reset_clear()
        self.refresh()

    def _escape(self):
        if self._confirm_timer.isActive():
            self._reset_clear()
        elif self.search.text():
            self.search.clear()
        else:
            self.dismiss()

    def _toggle_body(self, item):
        if item is None:
            return
        index = self.list.indexFromItem(item)
        if not index.isValid():
            return
        row = self._rows[index.row()]
        width = self.delegate._width() - 2 * self.delegate.pad
        if self._expanded == row["identity"]:
            self._expanded = None
        elif self.delegate._body(index, width)[2]:
            self._expanded = row["identity"]
        else:
            return
        self.list.doItemsLayout()
        self.list.scrollToItem(item, QtWidgets.QAbstractItemView.PositionAtTop)
        self._slide_cache.invalidate()
        self.list.viewport().update()

    def _copy_at(self, pos):
        item = self.list.itemAt(pos)
        if item is not None:
            self.list.setCurrentItem(item)
            self._copy_current()

    def _copy_current(self):
        row = self.list.currentRow()
        if 0 <= row < len(self._rows):
            QtWidgets.QApplication.clipboard().setText(self._rows[row]["text"])
            self.footnote_label.setText(tr("已复制消息"))
            self._copy_timer.start(1500)
            self._slide_cache.invalidate()

    def _reset_hint(self):
        self._slide_cache.invalidate()
        self.footnote_label.setText(tr("点击展开长消息，右键复制全文"))

    def _confirm_clear(self):
        self._slide_cache.invalidate()
        if self._confirm_timer.isActive():
            self._reset_clear()
            self._clear()
        else:
            self.clear_btn.setText(tr("确认清空全部"))
            self._confirm_timer.start(3000)

    def _reset_clear(self):
        self._slide_cache.invalidate()
        self._confirm_timer.stop()
        self.clear_btn.setText(tr("清空"))

    def refresh(self, keep_position=False):
        self._slide_cache.invalidate()
        bar = self.list.verticalScrollBar()
        pos = bar.value()
        follow = not keep_position or pos >= bar.maximum() - 2
        anchor = -1 if follow else self.list.indexAt(QtCore.QPoint(4, 0)).row()
        if 0 <= anchor < len(self._rows):
            stamp = self._rows[anchor]["identity"]
            offset = self.list.visualItemRect(self.list.item(anchor)).top()
        else:
            stamp = None
        rows = _分组(self.store.全部()) if self.store is not None else []
        self._recent.intersection_update(row["identity"] for row in rows)
        for row in rows:
            if row["未读"]:
                self._recent.add(row["identity"])
            row["未读"] = row["identity"] in self._recent
        query = self.search.text().strip().casefold()
        matches = [r for r in rows if query in r["text"].casefold()]
        issues = [r for r in matches if r["level"] in ("warn", "error")]
        self.all_tab.setText(tr("全部消息") + "  " + str(len(matches)))
        self.issues_tab.setText(tr("警告与错误") + "  " + str(len(issues)))
        self._rows = issues if self.issues_tab.isChecked() else matches
        self._hover = self._press = -1
        self.delegate.update_metrics()
        self.list.clear()
        # 从空页切到长列表时，先预留必需的滚动条，免得视口变窄后整批重新换行。
        reserve_bar = (self.stack.currentWidget() is self.empty_page
                       and len(self._rows) * self.delegate.min_height > self.panel.height())
        if reserve_bar:
            self.list.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOn)
        for row in self._rows:
            item = QtWidgets.QListWidgetItem()
            item.setData(QtCore.Qt.AccessibleTextRole, row["text"])
            self.list.addItem(item)
        if self._rows:
            self.stack.setCurrentWidget(self.list_holder)
            if reserve_bar:
                self.list.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
            if follow:
                # scrollToBottom 会完成待处理的布局，避免再强制量一遍全部行高。
                self.list.scrollToBottom()
            else:
                self.list.doItemsLayout()
                # 超过容量后最老的消息会被移除，尽量让阅读中的卡片停在原处。
                if stamp is not None:
                    for i, row in enumerate(self._rows):
                        if row["identity"] == stamp:
                            pos = bar.value() + self.list.visualItemRect(self.list.item(i)).top() - offset
                            break
                bar.setValue(pos)
        else:
            self.empty_title.setText(tr("没有匹配的消息") if rows else tr("还没有消息"))
            self.empty_hint.setText(tr("试试其他关键词或切换到全部消息") if rows else
                                    tr("操作提示会记在这里，吐司消失后也能回看"))
            self.stack.setCurrentWidget(self.empty_page)
        self.badge_label.setText(trp("{0} 条", len(rows)) if rows else "")
        self.badge_label.setVisible(bool(rows))
        self.clear_btn.setEnabled(bool(rows))
        self.list.viewport().update()

    def _read_messages(self):
        # 重开或清空时只刷新一次，防止上次的筛选条件遮住新消息。
        with QtCore.QSignalBlocker(self.search), QtCore.QSignalBlocker(self.issues_tab):
            self.search.clear()
            self.all_tab.setChecked(True)
        self._expanded = None
        self.refresh()
        if self.store is not None:
            self.store.标记已读()
            p = self._overlay_parent()
            if hasattr(p, "_refresh_msg_badge"):
                p._refresh_msg_badge()

    def _clear(self):
        if self.store is None:
            return
        self.store.clear()
        self._read_messages()

    def closeEvent(self, event):
        # 只关面板，**不拆**「点外面就收起」的事件过滤器：铃铛再打开时它还要继续生效
        # （拆掉的话重新打开后面板就再不响应外部点击了）。面板隐藏时 eventFilter
        # 第一句 isVisible() 就返回，留着不白占事件循环。
        super().closeEvent(event)
