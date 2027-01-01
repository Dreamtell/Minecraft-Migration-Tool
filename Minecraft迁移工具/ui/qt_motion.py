"""Shared, short-lived accents for Qt controls without their own motion."""

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W

from ui.qt_button_icons import IconButton, IconToolButton, split
from ui.qt_frame_anim import FrameAnim
from utils import fx


class _Accent(W.QWidget):
    """A clipped child, never a layout item, focus target or mouse receiver."""

    def __init__(self, owner):
        super().__init__(owner)
        self.setAttribute(C.Qt.WA_TransparentForMouseEvents)
        self.setAttribute(C.Qt.WA_NoSystemBackground)
        self.setFocusPolicy(C.Qt.NoFocus)
        self.setObjectName("interactionAccent")
        self.anim = FrameAnim(self)
        self.anim.setStartValue(0.)
        self.anim.setEndValue(1.)
        self.anim.setEasingCurve(C.QEasingCurve.OutQuad)
        self.anim.valueChanged.connect(self._frame)
        self.anim.finished.connect(self.hide)
        self.mode = ""
        self.target = C.QRect()
        self.hide()

    def _frame(self, value):
        if fx.anim_scale():
            self.update()
        else:
            self.hide()

    def hideEvent(self, event):
        self.anim.stop()
        if not self.isHidden():
            self.hide()
        super().hideEvent(event)

    def play(self, mode, rect, duration):
        if rect.isEmpty():
            return
        owner = self.parentWidget()
        self.anim.stop()
        self.mode, self.target = mode, rect
        # HistoryDialog stores its host in an attribute called window.
        window = W.QWidget.window(owner)
        theme = getattr(window, "_theme", None) or getattr(window, "theme", None)
        bg = theme.get("bg") if isinstance(theme, dict) else None
        base = G.QColor(bg) if bg else owner.palette().window().color()
        self.color = G.QColor("#60a5fa" if base.lightness() < 135 else "#2563eb")
        if mode == "edge" and isinstance(owner, (W.QPushButton, W.QToolButton)):
            # 语义渐变按钮使用白字，调色板可能只给出系统默认色。色板用实际底色。
            if owner.property("tone"):
                self.color = G.QColor("#e0f2fe")
            else:
                face = owner.palette().button().color()
                if face.saturation() > 100:
                    self.color = G.QColor("#172554" if G.qGray(face.rgb()) > 165 else "#e0f2fe")
        self.setGeometry(rect)
        self.raise_()
        self.show()
        self.anim.setDuration(fx.ms(duration))
        self.anim.start()

    def paintEvent(self, event):
        t = float(self.anim.currentValue())
        p = G.QPainter(self)
        p.setRenderHint(G.QPainter.Antialiasing)
        p.setPen(C.Qt.NoPen)
        p.translate(-self.pos())
        r = C.QRectF(self.target)
        color = G.QColor(self.color)
        if self.mode == "drop":
            color.setAlpha(round(230 * (1 - t**3)))
            p.setPen(G.QPen(color, 2.))
            inset = 2 + 6 * (1 - t)
            p.drawRoundedRect(r.adjusted(inset, inset, -inset, -inset), 8, 8)
        else:
            width = r.width()
            x = r.left() + width * t
            if self.mode in ("focus", "press"):
                width = max(1., width * t)
                x = r.center().x()
            grad = G.QLinearGradient(x - width * .5, 0, x + width * .5, 0)
            color.setAlpha(0)
            grad.setColorAt(0, color)
            grad.setColorAt(1, color)
            # Keep progress text legible even at the brightest point.
            peak = {"complete": 42, "press": 132, "focus": 150}.get(self.mode, 200)
            color.setAlpha(round(peak * (1 - t**3)))
            grad.setColorAt(.5, color)
            p.setBrush(grad)
            p.drawRoundedRect(r, 1.5, 1.5)
        p.end()


def _play(owner, mode, rect, duration=240):
    if not fx.anim_scale() or not owner.isVisible() or not owner.isEnabled():
        return
    rect = rect.intersected(owner.rect())
    if rect.isEmpty():
        return
    layer = getattr(owner, "_interaction_accent", None)
    if layer is None:
        layer = owner._interaction_accent = _Accent(owner)
    layer.play(mode, rect, duration)


def hover_edge(widget, active):
    """鼠标进入时只扫过一次底边，离开即停，不覆盖后续的按压反馈。"""
    if active and fx.anim_scale() > 0:
        inset = min(5, widget.width() // 5)
        _play(widget, "edge", widget.rect().adjusted(inset, widget.height()-5, -inset, -2), 300)
    else:
        layer = getattr(widget, "_interaction_accent", None)
        if layer is not None and layer.mode == "edge":
            layer.hide()


def _underline(widget, mode):
    # 只占下沿中间一小段，避开文字、图标和两端圆角。
    width = min(widget.width() - 16, 56 if mode == "press" else 104)
    if width >= 12 and widget.height() >= 18:
        _play(widget, mode, C.QRect((widget.width()-width)//2, widget.height()-4, width, 2),
              155 if mode == "press" else 210)


def _hover_button(widget):
    """只补普通按钮和主动加入的链接，避开自绘按钮、动画图标和 Qt 内部工具。"""
    if type(widget) is W.QPushButton or getattr(widget, "_hover_accent", False):
        return True
    if type(widget) in (IconButton, IconToolButton):
        return not split(widget.text())[0]
    if type(widget) is W.QToolButton:
        parent = widget.parentWidget()
        return (not isinstance(parent, (W.QLineEdit, W.QTabBar, W.QComboBox, W.QAbstractSpinBox))
                and bool(widget.text() or widget.accessibleName() or not widget.icon().isNull()))
    return False


def _plain_button(widget):
    return (type(widget) is W.QPushButton and bool(widget.text().strip())
            and not widget.isFlat() and not widget.isCheckable() and not widget.menu()
            and widget.icon().isNull() and not widget.styleSheet())


def _plain_edit(widget):
    if type(widget) is not W.QLineEdit:
        return False
    parent = widget.parentWidget()
    if parent and isinstance(parent.parentWidget(), W.QAbstractItemView):
        return False
    return (not widget.isReadOnly()
            and not widget.styleSheet() and widget.hasFrame()
            and not isinstance(parent, (W.QAbstractSpinBox, W.QComboBox, W.QAbstractItemView)))


class _Motion(C.QObject):
    """Listen to show events and attach local handlers once, including late dialogs."""

    def eventFilter(self, obj, event):
        if (event.type() == C.QEvent.Show and isinstance(obj, W.QWidget)
                and not getattr(obj, "_interaction_attached", False)):
            self._attach(obj)
        return False

    def _attach(self, widget):
        # 只为标准控件补充反馈。自绘子类、复合控件和列表使用自己的交互状态。
        hover = _hover_button(widget)
        if not hover and not isinstance(widget, (W.QDialog, W.QTextEdit, W.QLineEdit, W.QProgressBar)):
            return
        if isinstance(W.QWidget.window(widget), W.QFileDialog):
            return
        if isinstance(widget, W.QDialog) and hasattr(widget, "_dropped_local_paths"):
            widget.installEventFilter(self.input)
        elif isinstance(widget, W.QTextEdit) and getattr(widget, "_on_files", None):
            widget.viewport().installEventFilter(self.input)
        elif hover or _plain_edit(widget):
            widget.installEventFilter(self.input)
        elif type(widget) is W.QProgressBar and not widget.styleSheet():
            widget.valueChanged.connect(self._progress)
        else:
            return
        widget._interaction_attached = True

    def _progress(self, value):
        bar = self.sender()
        if bar.maximum() > bar.minimum() and value == bar.maximum():
            _play(bar, "complete", bar.rect(), 240)
        elif (layer := getattr(bar, "_interaction_accent", None)) is not None:
            layer.hide()


class _Input(C.QObject):
    def eventFilter(self, obj, event):
        kind = event.type()
        if kind in (C.QEvent.Hide, C.QEvent.Resize, C.QEvent.Wheel, C.QEvent.EnabledChange,
                    C.QEvent.DragLeave):
            layer = getattr(obj, "_interaction_accent", None)
            if layer is not None:
                layer.hide()
        elif kind in (C.QEvent.Enter, C.QEvent.Leave) and _hover_button(obj):
            hover_edge(obj, kind == C.QEvent.Enter)
        elif kind in (C.QEvent.DragEnter, C.QEvent.Drop):
            source = obj if isinstance(obj, W.QDialog) else obj.parentWidget()
            if (source and (getattr(source, "_on_files", None)
                            or hasattr(source, "_dropped_local_paths"))
                    and not getattr(source, "_busy", False)
                    and any(url.isLocalFile() for url in event.mimeData().urls())):
                if kind == C.QEvent.DragEnter:
                    _play(obj, "drop", obj.rect(), 490)
                else:
                    _underline(obj, "edge")
        elif kind == C.QEvent.FocusIn and _plain_edit(obj):
            # 窗口自动激活、鼠标放置插入点时不闪动，只辅助键盘定位。
            if event.reason() in (C.Qt.TabFocusReason, C.Qt.BacktabFocusReason,
                                  C.Qt.ShortcutFocusReason):
                _underline(obj, "focus")
        elif kind == C.QEvent.FocusOut and isinstance(obj, W.QLineEdit):
            layer = getattr(obj, "_interaction_accent", None)
            if layer is not None:
                layer.hide()
        elif kind in (C.QEvent.MouseButtonPress, C.QEvent.KeyPress) and _plain_button(obj):
            if kind == C.QEvent.MouseButtonPress:
                if event.button() == C.Qt.LeftButton:
                    _underline(obj, "press")
            elif not event.isAutoRepeat() and event.key() in (C.Qt.Key_Space, C.Qt.Key_Return,
                                                              C.Qt.Key_Enter):
                _underline(obj, "press")
        return False


def install(app):
    motion = getattr(app, "_interaction_motion", None)
    if motion is None:
        motion = app._interaction_motion = _Motion(app)
        motion.input = _Input(motion)
        app.installEventFilter(motion)
    return motion
