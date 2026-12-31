# ui/qt_main/settings_widgets.py
"""设置窗的分段选项、主题预览、滑杆、步进、开关和分区。"""
from PySide6 import QtCore, QtGui, QtWidgets

from ui.qt_frame_anim import FrameAnim
from ui.qt_main import look
from ui.qt_main.switch_row import SwitchRow
from ui.qt_button_icons import IconButton
from utils import fx

from utils.i18n import tr


def _c(theme, key, fallback):
    return QtGui.QColor(theme.get(key) or fallback)


def _mix(甲, 乙, 比例):
    """甲往乙混（比例 0~1）：轨道描边、悬停底都从「底色 → 主色」推，不猜主题键。"""
    a, b = QtGui.QColor(甲), QtGui.QColor(乙)
    if not a.isValid():
        a = QtGui.QColor("#ffffff")
    if not b.isValid():
        b = QtGui.QColor("#888888")
    k = max(0.0, min(1.0, float(比例)))
    return QtGui.QColor(int(a.red() + (b.red() - a.red()) * k),
                        int(a.green() + (b.green() - a.green()) * k),
                        int(a.blue() + (b.blue() - a.blue()) * k))


def _fg_on(color):
    """亮底用深色字、暗底用白字（同 Tk SegmentedControl._accent_fg）。"""
    c = QtGui.QColor(color)
    lum = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
    return "#202020" if lum > 170 else "#ffffff"


class SegmentedControl(QtWidgets.QWidget):
    """分段选择（对齐 Tk 的 utils/helpers.SegmentedControl）。

    Tk 那套尺寸：**高 28**，轨道与高亮块的圆角都等于高的一半；每段宽 = 最长文字宽
    + 30（带国旗图标再加 20），整条宽度按内容算、**不随父容器拉伸**；切换时高亮块
    130ms OutCubic 滑过去；悬停底只在「悬停的不是当前段」时画。
    """

    valueChanged = QtCore.Signal(object)

    _DURATION = 130          # 滑动时长（毫秒），同 Tk 的 _DURATION = 0.13 秒
    PAD_X = 15               # 每段左右内边距（Tk 同值 => 段宽 = 文字宽 + 30）
    INSET = 2                # 高亮块离轨道边的距离

    def __init__(self, items, value=None, theme=None, parent=None, height=28, min_seg_w=0):
        """items: [(label, value)] 或 [(label, value, icon_kind)]。icon_kind 目前只用于语言行的国旗。"""
        super().__init__(parent)
        self._items = [(it[0], it[1], it[2] if len(it) > 2 else None) for it in items]
        self._theme = dict(theme or {})
        self._value = value if value is not None else (self._items[0][1] if self._items else None)
        self._hover = -1
        self._h = int(height)
        self._min_seg_w = int(min_seg_w)
        self._seg_px = 0
        self._t = float(self._index())        # 高亮块的段位置（滑动时是小数，同 Tk 的 _t）
        self.setMouseTracking(True)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self._fit_width()
        self._anim = FrameAnim(self)
        self._anim.setDuration(self._DURATION)
        self._anim.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)

    # ---- 数据 ----
    def value(self):
        return self._value

    def setValue(self, value, emit=False):
        if value == self._value:
            return
        self._value = value
        if self._anim is not None and self.isVisible() and fx.anim_scale():
            self._slide()            # 只有真的露在屏幕上才动（同 Tk 的 winfo_ismapped）
        else:
            self._anim.stop()
            self._t = float(self._index())
        self.update()
        if emit:
            self.valueChanged.emit(value)

    def items(self):
        return list(self._items)

    def set_theme(self, theme):
        self._theme = dict(theme or {})
        self._fit_width()            # 文案跟着语言变长变短时宽度要重算（同 Tk 的 refresh_language）
        self.update()

    # ---- 几何 ----
    def _index(self):
        for i, it in enumerate(self._items):
            if it[1] == self._value:
                return i
        return 0

    def _font(self):
        f = QtGui.QFont(self.font())
        f.setPointSizeF(9.0)
        f.setBold(False)
        return f

    def _measure(self):
        """每段宽 = 最长文字宽 + 30，带国旗图标再加 20（同 Tk 的 _seg_w 构造）。"""
        if not self._items:
            return max(self._min_seg_w, self.PAD_X * 2)
        fm = QtGui.QFontMetrics(self._font())
        widest = max(fm.horizontalAdvance(str(it[0])) for it in self._items)
        icon_w = 20 if any(it[2] for it in self._items) else 0
        # 九段前缀选择还要为左侧标签留位，包括未安装中文字体的环境。
        padding = 3 if len(self._items) > 5 else self.PAD_X
        return max(self._min_seg_w, int(widest + icon_w + padding * 2))

    def _fit_width(self):
        """整条宽度按内容钉死：Tk 是 configure(width=...)，**不随父容器拉伸**。"""
        self._seg_px = self._measure()
        self.setFixedSize(self._seg_px * max(1, len(self._items)) + self.INSET * 2, self._h)

    def _seg_w(self):
        """每段的像素宽（旧名字，测试 test_fx_level 还按这个方法点算坐标）。"""
        return self._seg_px

    def _cell(self, i):
        """第 i 段的格子（轨道内等宽的一格，起点 = INSET + i * 段宽）。"""
        return QtCore.QRectF(self.INSET + i * self._seg_px, 0, self._seg_px, self._h)

    def _pill(self, 位置):
        """段位置（可以是小数，滑动中是浮点）的高亮块矩形：格子里四周各让 INSET。"""
        return QtCore.QRectF(self.INSET + 位置 * self._seg_px + self.INSET, self.INSET,
                             max(8, self._seg_px - self.INSET * 2),
                             max(8, self._h - self.INSET * 2))

    def _on_anim(self, v):
        try:
            self._t = float(v)
        except Exception:
            pass
        self.update()

    def _slide(self):
        self._anim.stop()
        self._anim.setStartValue(float(self._t))
        self._anim.setEndValue(float(self._index()))
        self._anim.start()

    def keyPressEvent(self, event):
        step = {QtCore.Qt.Key_Left: -1, QtCore.Qt.Key_Right: 1}.get(event.key())
        if step is None:
            return super().keyPressEvent(event)
        i = self._index() + step
        if 0 <= i < len(self._items):
            self.setValue(self._items[i][1], emit=True)
        event.accept()

    def _index_at(self, x):
        i = int((x - self.INSET) // max(1, self._seg_px))
        return i if 0 <= i < len(self._items) else -1

    # ---- 事件 ----
    def mousePressEvent(self, e):
        if e.button() != QtCore.Qt.LeftButton:
            return
        i = self._index_at(int(e.position().x()))
        if i >= 0:
            self.setValue(self._items[i][1], emit=True)

    def mouseMoveEvent(self, e):
        i = self._index_at(int(e.position().x()))
        if i != self._hover:
            self._hover = i
            self.update()

    def leaveEvent(self, e):
        self._hover = -1
        self.update()
        super().leaveEvent(e)

    # ---- 绘制 ----
    def _accent(self):
        th = self._theme
        return _c(th, "card_sel_bar", th.get("switch_on") or th.get("accent_bg") or "#2f7fd1")

    def paintEvent(self, _e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        th = self._theme
        h = self.height()
        # 轨道与卡片采用同一冷暖色调，分段间保留清晰的间隔。
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(_mix(section_color(th), _c(th, "fg", "#23354a"), .075))
        p.drawRoundedRect(QtCore.QRectF(0, 0, self.width(), h), 10, 10)
        if self.hasFocus():
            look.draw_physical_rounded_border(p, self.rect(), 10, self._accent())

        cur = self._index() if self._items else -1
        radius = min(8., (h - self.INSET * 2) / 2.0)
        p.setPen(QtCore.Qt.NoPen)
        # 悬停底：只在「悬停的不是当前段」时露出来 —— 原来写在 elif 里，
        # 只要有一段被选中就永远走不到，鼠标划过毫无反馈（Tk 的 _redraw 是独立的 if）
        if 0 <= self._hover < len(self._items) and self._hover != cur:
            p.setBrush(_mix(_c(th, "entry_bg", "#ffffff"), self._accent(), 0.16))
            p.drawRoundedRect(self._pill(self._hover), radius, radius)
        if cur >= 0:
            p.setBrush(_c(th, "accent_fill", self._accent()))
            p.drawRoundedRect(self._pill(self._t), radius, radius)

        p.setFont(self._font())
        on_fg = QtGui.QColor(th["accent_ink"]) if th.get("accent_ink") else _fg_on(self._accent())
        for i, (label, _v, icon) in enumerate(self._items):
            cell = self._cell(i)
            on = i == cur
            p.setPen(QtGui.QColor(on_fg if on else _c(th, "fg", "#222222")))
            if icon:
                # 国旗靠左、文字紧跟其后（Tk：图标距高亮块左边 12px，文字从 33px 起）
                pill_x = self.INSET * 2 + i * self._seg_px
                self._paint_flag(p, QtCore.QRectF(pill_x + 10, (h - 13) / 2.0, 20, 13), icon)
                p.drawText(QtCore.QRectF(pill_x + 37, 0, max(8, self._seg_px - 41), h),
                           QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, label)
            else:
                p.drawText(cell, QtCore.Qt.AlignCenter, label)

    @staticmethod
    def _paint_flag(p, rect, kind):
        """语言行的小国旗(简化画法:两条/三条色带 + 边框即可,和 Tk 的 20px 小旗同观感)。"""
        w, h = 20, 13
        x = rect.x() + 2
        y = rect.center().y() - h / 2
        flag = QtCore.QRectF(x, y, w, h)
        bands = {"cn": [("#de2910", 1.0)], "us": [("#b22234", 1.0)]}.get(kind)
        p.save()
        p.setPen(QtGui.QPen(QtGui.QColor("#9e9e9e"), 1))
        if kind == "cn":
            p.setBrush(QtGui.QColor("#de2910"))
            p.drawRect(flag)
            p.setBrush(QtGui.QColor("#ffde00"))
            p.setPen(QtCore.Qt.NoPen)
            p.drawEllipse(QtCore.QRectF(x + 3, y + 3, 4, 4))
        elif kind == "us":
            p.setBrush(QtGui.QColor("#ffffff"))
            p.drawRect(flag)
            p.setPen(QtCore.Qt.NoPen)
            for i in range(7):
                if i % 2 == 0:
                    p.setBrush(QtGui.QColor("#b22234"))
                    p.drawRect(QtCore.QRectF(x, y + i * h / 7.0, w, h / 7.0))
            p.setBrush(QtGui.QColor("#3c3b6e"))
            p.drawRect(QtCore.QRectF(x, y, w * 0.45, h * 0.5))
        else:
            p.setBrush(QtGui.QColor("#ffffff"))
            p.drawRect(flag)
        p.restore()


class ThemeChoices(SegmentedControl):
    """只画两张小窗口示意，不抓取主界面、背景图或视频帧。"""

    def __init__(self, value, theme):
        super().__init__([(tr("浅色").capitalize(), "light"), (tr("深色").capitalize(), "dark")],
                         value, theme, height=62, min_seg_w=162)

    def paintEvent(self, event):
        th = self._theme
        accent = self._accent()
        fg = _c(th, "fg", "#243346")
        bg = section_color(th)
        with QtGui.QPainter(self) as p:
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            for i, (label, value, _) in enumerate(self._items):
                active = self._value == value
                r = self._cell(i).adjusted(4, 2, -4, -2)
                amount = max(0., 1. - abs(i - self._t))
                base = _mix(bg, fg, .075 if self._hover == i else .035)
                outline = _mix(base, fg, .16)
                look.draw_physical_rounded_border(p, r, 10, _mix(outline, accent, amount),
                                                  2 if active else 1, fill=_mix(base, accent, amount * .13))
                # 左边是主题色、侧栏与两行内容的缩略预览。右边用文字和勾选标明状态。
                face = QtGui.QColor("#1a2330" if value == "dark" else "#f8fbff")
                lines = QtGui.QColor("#788ca6" if value == "dark" else "#a5b5c8")
                x, y = r.x() + 11, r.center().y() - 17
                look.draw_physical_rounded_border(p, QtCore.QRectF(x, y, 51, 34),
                                                  5, _mix(face, lines, .55), fill=face)
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(_mix(lines, face, .60))
                p.drawRoundedRect(QtCore.QRectF(x + 4, y + 4, 12, 26), 2, 2)
                for dx, dy, width, ink in ((5, 8, 10, accent), (20, 8, 24, lines),
                                           (20, 15, 17, lines), (20, 22, 12, accent)):
                    p.setBrush(ink)
                    p.drawRoundedRect(QtCore.QRectF(x + dx, y + dy, width, 3), 1.5, 1.5)
                font = self._font()
                font.setBold(active)
                p.setFont(font)
                p.setPen(fg)
                p.drawText(r.adjusted(73, 0, -26, 0), QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft, label)
                if active:
                    p.setPen(QtGui.QPen(accent, 2, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
                    p.drawPolyline([QtCore.QPointF(r.right() + dx, r.center().y() + dy)
                                    for dx, dy in ((-23, 0), (-19, 4), (-12, -4))])
            if self.hasFocus():
                look.draw_physical_rounded_border(p, self.rect(), 11, accent)


class SliderRow(QtWidgets.QWidget):
    """整宽滑杆 + 右端大号数值(开始前倒计时、历史保存份数)。

    Tk 版是 ui/slider_row.SliderRow:轨道 6px、圆点 14px、右端数值 11 号粗体,松手才回调。
    几何按 Tk 的 _track_span 逐像素算:轨道左端 = PAD + 圆点半径(两端的半圆正好
    包住圆点),右端 = 宽 - 数值宽 - 12 - 圆点半径。这样圆点在两端时和轨道同心,
    数值也紧挨着轨道(原来是写死的 46px,轨道短了一截、圆点整体偏左)。
    """

    valueChanged = QtCore.Signal(int)

    _TRACK_H = 6         # 轨道粗细(同 Tk)
    _KNOB = 14           # 圆点直径(同 Tk)
    _GAP = 12            # 轨道右端与数值之间的空隙(同 Tk)
    _PAD = 2             # 轨道左端留白(同 Tk)

    def __init__(self, minimum, maximum, value, theme=None, parent=None, width_hint=320):
        super().__init__(parent)
        self._min, self._max = int(minimum), int(maximum)
        self._value = max(self._min, min(self._max, int(value)))
        self._theme = dict(theme or {})
        self._dragging = False
        self._hover = False
        self._glow = FrameAnim(self)
        self._glow.setEasingCurve(QtCore.QEasingCurve.OutBack)
        self._glow.valueChanged.connect(self._update_glow)
        self.setMinimumWidth(int(width_hint))
        self.setFixedHeight(34)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setMouseTracking(True)

    def _update_glow(self, _value):
        self.update()

    def _animate_knob(self):
        self._glow.stop()
        if fx.anim_scale():
            start = self._glow.currentValue() or 0.
            self._glow.setDuration(fx.ms(225))
            self._glow.setStartValue(start)
            self._glow.setEndValue(1.7 if self._dragging else float(self._hover))
            self._glow.start()
        self.update()

    def hideEvent(self, event):
        self._glow.stop()
        self._dragging = self._hover = False
        self._glow.setStartValue(0.)
        self._glow.setEndValue(0.)
        super().hideEvent(event)

    def enterEvent(self, e):
        self._hover = True
        self._animate_knob()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self._animate_knob()
        super().leaveEvent(e)

    def value(self):
        return self._value

    def setValue(self, v, emit=False):
        v = max(self._min, min(self._max, int(v)))
        if v == self._value:
            return
        self._value = v
        self.update()
        if emit:
            self.valueChanged.emit(v)

    def set_theme(self, theme):
        self._theme = dict(theme or {})
        self.update()

    def _value_font(self):
        f = QtGui.QFont(self.font())
        f.setPointSizeF(11.0)
        f.setBold(True)
        return f

    def _label_w(self):
        """右侧数值要占多宽(位数会变,按最宽的那个量,同 Tk 的 _label_w)。"""
        fm = QtGui.QFontMetrics(self._value_font())
        return max(fm.horizontalAdvance(str(self._min)),
                   fm.horizontalAdvance(str(self._max))) + 2

    def _track(self):
        w = max(40, self.width())
        左 = self._PAD + self._KNOB // 2
        右 = w - self._label_w() - self._GAP - self._KNOB // 2
        if 右 <= 左:
            右 = 左 + 1
        return QtCore.QRectF(左, self.height() / 2.0 - self._TRACK_H / 2.0,
                             右 - 左, self._TRACK_H)

    def _value_at(self, x):
        t = self._track()
        if t.width() <= 0:
            return self._min
        k = (x - t.x()) / t.width()
        k = max(0.0, min(1.0, k))
        return int(round(self._min + k * (self._max - self._min)))

    def mousePressEvent(self, e):
        if e.button() == QtCore.Qt.LeftButton:
            self._dragging = True
            self.setValue(self._value_at(e.position().x()))
            self._animate_knob()

    def mouseMoveEvent(self, e):
        if self._dragging:
            self.setValue(self._value_at(e.position().x()))

    def mouseReleaseEvent(self, e):
        if self._dragging:
            self._dragging = False
            self._animate_knob()
            self.valueChanged.emit(self._value)     # 松手才回调,同 Tk

    def wheelEvent(self, e):
        # 滚轮**不改数值**(同 Tk ui/slider_row.py:207-210):设置页是滚动浏览的,
        # 鼠标划过滑条就把参数改了太容易误触(用户反馈过)。ignore 之后事件冒到父级,
        # 正好被 SmoothScrollArea 的缓动接住 —— 滚的是页面。
        e.ignore()

    def keyPressEvent(self, e):
        if e.key() in (QtCore.Qt.Key_Left, QtCore.Qt.Key_Down):
            self.setValue(self._value - 1, emit=True)
        elif e.key() in (QtCore.Qt.Key_Right, QtCore.Qt.Key_Up):
            self.setValue(self._value + 1, emit=True)
        else:
            super().keyPressEvent(e)

    def paintEvent(self, _e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        th = self._theme
        t = self._track()
        圆角 = self._TRACK_H / 2.0                 # 胶囊:半径 = 轨道高的一半(Tk 同值)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(_mix(section_color(th), _c(th, "fg", "#23354a"), .16))
        p.drawRoundedRect(t, 圆角, 圆角)
        k = 0.0 if self._max == self._min else (self._value - self._min) / float(self._max - self._min)
        cx = t.x() + t.width() * k
        填宽 = max(0.0, cx - t.x())
        if 填宽 > 0.5:
            # 填充条也从左端半圆起画,右端藏在圆点下面(Tk 同一画法)
            p.setBrush(_c(th, "switch_on", "#4da3f0"))
            p.drawRoundedRect(QtCore.QRectF(t.x(), t.y(), 填宽, t.height()),
                              min(圆角, 填宽 / 2.0), min(圆角, 填宽 / 2.0))
        # 圆点：实心主色球,与轨道同心；悬停/拖动时放大一档(同 Tk 的 14→16px)
        glow = 1.7 if self._dragging else float(self._hover)
        if fx.anim_scale() and self._glow.state() == QtCore.QAbstractAnimation.Running:
            glow = max(0., self._glow.currentValue())
        radius = 7. + glow
        if glow and fx.anim_scale():
            halo = _c(th, "switch_on", "#4da3f0")
            halo.setAlpha(min(95, int(38 * glow)))
            p.setBrush(halo)
            outer = radius + 3.5 * glow
            p.drawEllipse(QtCore.QPointF(cx, t.center().y()), outer, outer)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(_c(th, "switch_on", "#4da3f0"))
        p.drawEllipse(QtCore.QPointF(cx, t.center().y()), radius, radius)

        p.setFont(self._value_font())
        p.setPen(_c(th, "fg", "#23354a"))
        # 数值右端贴控件右边 1px(Tk 的 value 文本 anchor="e", x = w - 1)
        p.drawText(QtCore.QRectF(self.width() - 61, 0, 60, self.height()),
                   QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter, str(self._value))


class StepperRow(QtWidgets.QWidget):
    """平滑滚动速度的减速、当前档位与加速。"""

    valueChanged = QtCore.Signal(int)

    def __init__(self, minimum, maximum, value, theme=None, parent=None):
        super().__init__(parent)
        self._min, self._max = int(minimum), int(maximum)
        self._value = max(self._min, min(self._max, int(value)))
        self._theme = dict(theme or {})
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.minus_btn = IconButton("－")
        self.plus_btn = IconButton("＋")
        self.minus_btn.setAccessibleName(tr("减慢滚动"))
        self.plus_btn.setAccessibleName(tr("加快滚动"))
        for b in (self.minus_btn, self.plus_btn):
            b.setToolTip(b.accessibleName())
            b.setFixedSize(32, 30)
            b.setCursor(QtCore.Qt.PointingHandCursor)
        self.value_label = QtWidgets.QLabel(str(self._value))
        self.value_label.setFixedWidth(26)
        self.value_label.setAlignment(QtCore.Qt.AlignCenter)
        f = self.value_label.font()
        f.setPointSizeF(11.0)
        f.setBold(True)
        self.value_label.setFont(f)
        lay.addStretch(1)
        lay.addWidget(self.minus_btn)
        lay.addWidget(self.value_label)
        lay.addWidget(self.plus_btn)
        self.minus_btn.clicked.connect(lambda: self.setValue(self._value - 1, emit=True))
        self.plus_btn.clicked.connect(lambda: self.setValue(self._value + 1, emit=True))
        self.set_theme(theme)

    def value(self):
        return self._value

    def setValue(self, v, emit=False):
        v = max(self._min, min(self._max, int(v)))
        changed = v != self._value
        self._value = v
        self._sync()
        if emit and changed:
            self.valueChanged.emit(v)

    def set_theme(self, theme):
        self._theme = th = dict(theme or {})
        fg = _c(th, "fg", "#23354a")
        base = section_color(th)
        accent = _c(th, "card_sel_bar", "#347cc6")
        self.value_label.setStyleSheet(f"color: {fg.name()};")
        self.setStyleSheet(
            "QPushButton {color:%s;background:%s;border:none;border-radius:8px;padding:0;}"
            "QPushButton:hover,QPushButton:focus {background:%s;}"
            "QPushButton:disabled {color:%s;background:%s;}" % (
                fg.name(), _mix(base, fg, .09).name(), _mix(base, accent, .28).name(),
                _mix(base, fg, .40).name(), _mix(base, fg, .04).name()))
        self._sync()

    def _sync(self):
        self.value_label.setText(str(self._value))
        self.minus_btn.setEnabled(self._value > self._min)
        self.plus_btn.setEnabled(self._value < self._max)


class OptionCards(QtWidgets.QWidget):
    """三张单选卡(关闭方式)。Tk 版是 OptionCards:标题 + 副标题两行,选中描边。"""

    valueChanged = QtCore.Signal(object)

    def __init__(self, cards, value=None, theme=None, parent=None):
        """cards: [(value, title, subtitle)]"""
        super().__init__(parent)
        self._cards = [(str(v), str(t), str(s)) for v, t, s in cards]
        self.setAccessibleName(" ".join(f"{t} {s}" for _, t, s in self._cards))
        self._slide = FrameAnim(self)
        self._slide.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        self._slide.valueChanged.connect(self._repaint_card)
        self._value = value if value is not None else (self._cards[0][0] if self._cards else None)
        self._theme = dict(theme or {})
        self._hover = -1
        self.setMouseTracking(True)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setFixedHeight(64)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)

    def value(self):
        return self._value

    def setValue(self, v, emit=False):
        if v == self._value:
            return
        keys = [card[0] for card in self._cards]
        moving = self._slide.state() == QtCore.QAbstractAnimation.Running
        start = self._slide.currentValue() if moving else None
        self._slide.stop()
        if emit and self.isVisible() and fx.anim_scale() and self._value in keys and v in keys:
            self._slide.setDuration(fx.ms(235))
            self._slide.setStartValue(float(keys.index(self._value)) if start is None else start)
            self._slide.setEndValue(float(keys.index(v)))
            self._slide.start()
        self._value = v
        self.update()
        if emit:
            self.valueChanged.emit(v)

    def _repaint_card(self, _value):
        self.update()

    def hideEvent(self, event):
        self._slide.stop()
        super().hideEvent(event)

    def set_theme(self, theme):
        self._theme = dict(theme or {})
        self.update()

    def keyPressEvent(self, event):
        step = {QtCore.Qt.Key_Left: -1, QtCore.Qt.Key_Right: 1}.get(event.key())
        if step is None:
            return super().keyPressEvent(event)
        keys = [k for k, _, _ in self._cards]
        i = keys.index(self._value) + step if self._value in keys else 0
        if 0 <= i < len(keys):
            self.setValue(keys[i], emit=True)
        event.accept()

    def _card_w(self):
        n = max(1, len(self._cards))
        return max(120, (self.width() - 8 * (n - 1)) // n)

    def _index_at(self, x):
        w = self._card_w()
        for i in range(len(self._cards)):
            if i * (w + 8) <= x <= i * (w + 8) + w:
                return i
        return -1

    def mousePressEvent(self, e):
        if e.button() == QtCore.Qt.LeftButton:
            i = self._index_at(int(e.position().x()))
            if i >= 0:
                self.setValue(self._cards[i][0], emit=True)

    def mouseMoveEvent(self, e):
        i = self._index_at(int(e.position().x()))
        if i != self._hover:
            self._hover = i
            self.update()

    def leaveEvent(self, e):
        self._hover = -1
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, _e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        th = self._theme
        w = self._card_w()
        accent = _c(th, "card_sel_bar", th.get("switch_on") or "#2f7fd1")
        moving = self._slide.state() == QtCore.QAbstractAnimation.Running and fx.anim_scale()
        pos = self._slide.currentValue() if moving else None
        for i, (v, title, sub) in enumerate(self._cards):
            r = QtCore.QRectF(i * (w + 8), 1, w, self.height() - 2)
            on = v == self._value
            base = _mix(section_color(th), _c(th, "fg", "#23354a"), .04)
            if moving:
                face = _mix(base, accent, .14 * max(0., 1 - abs(i - pos)))
            elif on:
                face = _mix(base, accent, 0.14)          # 同 Tk：选中卡混 14% 主色
            elif i == self._hover:
                face = _mix(base, QtGui.QColor("#808080"), 0.05)   # 悬停：往灰混 5%
            else:
                face = base
            edge = accent if on and not moving else _mix(base, _c(th, "bg", "#f0f0f0"), 0.6)
            look.draw_physical_rounded_border(p, r, 10, edge, 2 if on and not moving else 1, fill=face)
            f = self.font()
            f.setPointSizeF(9.5)
            f.setBold(on)
            p.setFont(f)
            p.setPen(_c(th, "fg", "#000000"))
            p.drawText(QtCore.QRectF(r.x() + 12, r.y() + 10, r.width() - 20, 20),
                       QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                       p.fontMetrics().elidedText(title, QtCore.Qt.ElideRight, w - 20))
            f2 = self.font()
            f2.setPointSizeF(9.0)
            f2.setBold(False)
            p.setFont(f2)
            p.setPen(_c(th, "muted_fg", "#888888"))
            p.drawText(QtCore.QRectF(r.x() + 12, r.y() + 31, r.width() - 20, 20),
                       QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                       p.fontMetrics().elidedText(sub, QtCore.Qt.ElideRight, w - 20))
            if on and self.hasFocus():
                look.draw_physical_rounded_border(p, r.adjusted(3, 3, -3, -3), 8, accent)
        if moving:
            select = QtCore.QRectF(pos * (w + 8), 1, w, self.height() - 2)
            look.draw_physical_rounded_border(p, select, 10, accent, 2)


def section_color(theme):
    """设置表单与按钮树共用同色实底，壁纸只在卡片间露出。"""
    base = _c(theme, "bg", "#f0f3f8")
    return _mix(base, "#1b2739", .68) if base.lightness() < 128 else _mix(base, "#ffffff", .92)


class SettingsSwitch(SwitchRow):
    """设置页专用的整行开关。文字左对齐，右端给开关和可选的操作按钮留位。"""

    def __init__(self, theme, title, desc="", action=None):
        super().__init__(theme, title, desc, compact=True, accent="switch_on")
        self._pressed = False
        self._action = action
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setAttribute(QtCore.Qt.WA_Hover)
        if action is not None:
            row = QtWidgets.QHBoxLayout(self)
            row.setContentsMargins(0, 0, 60, 0)
            row.addStretch()
            row.addWidget(action)

    def _fit(self):
        self._h = 52 if self._desc else 36
        self.setFixedHeight(self._h)
        self.setAccessibleName(self._title)
        self.setAccessibleDescription(self._desc)
        self.setToolTip("\n".join(filter(None, (self._title, self._desc))))
        self.updateGeometry()
        self.update()

    def mousePressEvent(self, event):
        self._pressed = event.button() == QtCore.Qt.LeftButton
        event.accept()

    def mouseReleaseEvent(self, event):
        pressed, self._pressed = self._pressed, False
        if pressed:
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key_Space:
            if not event.isAutoRepeat():
                self.toggle()
            event.accept()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        th = self._theme
        fg = _c(th, "fg", "#23354a")
        face = section_color(th)
        accent = self._accent()
        dim = _mix(face, fg, .68)
        with QtGui.QPainter(self) as p:
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            if self.hasFocus() or self.underMouse() and self.isEnabled():
                look.draw_physical_rounded_border(p, self.rect(), 8,
                                                  accent if self.hasFocus() else QtCore.Qt.transparent,
                                                  fill=_mix(face, accent, .08))
            right = self.width() - (72 + self._action.width() if self._action else 56)
            for text, font, y, ink in ((self._title, self._title_font(), 4 if self._desc else 6, fg),
                                       (self._desc, self._desc_font(), 25, dim)):
                if not text:
                    continue
                p.setFont(font)
                p.setPen(ink if self.isEnabled() else dim)
                area = QtCore.QRect(6, y, max(0, right - 6), 21)
                p.drawText(area, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                           p.fontMetrics().elidedText(text, QtCore.Qt.ElideRight, area.width()))
            x, y = self.width() - 44, self.height() / 2 - 10
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(_mix(_mix(face, fg, .36), accent if self.isEnabled() else dim, self._t))
            p.drawRoundedRect(QtCore.QRectF(x, y, 38, 20), 10, 10)
            p.setBrush(QtCore.Qt.white)
            p.drawEllipse(QtCore.QRectF(x + 3 + 18 * self._t, y + 3, 14, 14))


class SettingsSection(QtWidgets.QWidget):
    """在同一张实底卡上组织相关设置。标题右侧只放简短的生效条件。"""

    def __init__(self, title, theme, note="", parent=None):
        super().__init__(parent)
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(17, 15, 17, 16)
        outer.setSpacing(10)
        self.header = header = QtWidgets.QHBoxLayout()
        header.setContentsMargins(6, 0, 6, 0)
        self.head = QtWidgets.QLabel(title)
        f = self.head.font()
        f.setPointSizeF(11.0)
        f.setBold(True)
        self.head.setFont(f)
        header.addWidget(self.head, 1)
        self.note = QtWidgets.QLabel(note) if note else None
        if self.note is not None:
            header.addWidget(self.note)
        outer.addLayout(header)
        self.body = QtWidgets.QVBoxLayout()
        self.body.setSpacing(8)
        outer.addLayout(self.body)
        self.set_theme(theme)

    def set_theme(self, theme):
        fg = _c(theme, "fg", "#23354a")
        self._surface = section_color(theme)
        self._edge = _mix(self._surface, fg, .12)
        self.head.setStyleSheet("color:%s; background:transparent;" % fg.name())
        if self.note is not None:
            accent = _c(theme, "card_sel_bar", "#347cc6")
            self.note.setStyleSheet(
                "color:%s; background:%s; font-size:8.5pt; border-radius:6px; padding:3px 8px;" %
                (_mix(fg, accent, .32).name(), _mix(self._surface, accent, .13).name()))
        self.update()

    def paintEvent(self, event):
        with QtGui.QPainter(self) as p:
            look.draw_physical_rounded_border(p, self.rect(), 14, self._edge, fill=self._surface)

    def add(self, widget, spacing=0):
        if spacing:
            self.body.addSpacing(spacing)
        self.body.addWidget(widget)
        return widget

    def add_layout(self, layout, spacing=0):
        if spacing:
            self.body.addSpacing(spacing)
        self.body.addLayout(layout)
        return layout


class MutedLabel(QtWidgets.QLabel):
    """说明文字跟随主题，较长时折行。"""

    def __init__(self, text="", theme=None, parent=None):
        super().__init__(text, parent)
        self.setWordWrap(True)
        self.setTextFormat(QtCore.Qt.PlainText)
        self.setContentsMargins(6, 0, 6, 0)
        f = self.font()
        f.setPointSizeF(9.0)
        self.setFont(f)
        self.set_theme(theme)

    def set_theme(self, theme):
        th = dict(theme or {})
        self.setStyleSheet("color: %s;" % (th.get("muted_fg") or "#888888"))


def make_row(label_text, widget, theme=None, *, stretch=False):
    """表单标签在同一列，滑杆和背景文件名使用剩余宽度。"""
    box = QtWidgets.QWidget()
    lay = QtWidgets.QHBoxLayout(box)
    lay.setContentsMargins(6, 2, 6, 2)
    lay.setSpacing(12)
    lab = QtWidgets.QLabel(label_text.rstrip("：:"))
    if stretch:
        lab.setFixedWidth(118)
    lab.setWordWrap(True)
    lab.setBuddy(widget)
    if not widget.accessibleName():
        widget.setAccessibleName(lab.text())
    f = lab.font()
    f.setPointSizeF(9.0)
    lab.setFont(f)
    th = dict(theme or {})
    # 打标：设置窗换主题时靠这个属性把这批裸 QLabel 一起重新上色（见
    # settings.SettingsDialog.set_theme）。不加的话颜色是构造时写死的。
    lab.setProperty("rowLabel", True)
    lab.setStyleSheet("color: %s;" % (th.get("fg") or "#000000"))
    lay.addWidget(lab, 0 if stretch else 1)
    lay.addWidget(widget, 1 if stretch else 0)
    return box, lab
