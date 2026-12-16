"""Shared, short-lived accents for Qt controls without their own motion."""

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W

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

    def play(self, mode, rect, duration, origin=None):
        if rect.isEmpty():
            return
        if mode == "rail" and self.mode == mode and self.isVisible() and rect == self.target:
            return
        owner = self.parentWidget()
        previous = self._rail() if self.mode == mode == "rail" and self.isVisible() else rect
        self.anim.stop()
        self.mode, self.target = mode, rect
        self.start = previous
        self.origin = origin or rect.center()
        base = owner.palette().window().color()
        # HistoryDialog stores its host in an attribute called window.
        window = W.QWidget.window(owner)
        theme = getattr(window, "_theme", None) or getattr(window, "theme", None)
        if isinstance(theme, dict) and theme.get("bg"):
            base = G.QColor(theme["bg"])
        self.color = G.QColor("#51ddc3" if base.lightness() < 135 else "#078477")
        self.setGeometry(rect.united(previous))
        self.raise_()
        self.show()
        self.anim.setDuration(fx.ms(duration))
        self.anim.start()

    def _rail(self):
        t = min(1., float(self.anim.currentValue()) * 1.25)
        return C.QRect(round(self.start.x() + (self.target.x()-self.start.x()) * t),
                       round(self.start.y() + (self.target.y()-self.start.y()) * t),
                       self.target.width(), self.target.height())

    def paintEvent(self, event):
        t = float(self.anim.currentValue())
        p = G.QPainter(self)
        p.setRenderHint(G.QPainter.Antialiasing)
        p.setPen(C.Qt.NoPen)
        p.translate(-self.pos())
        r = C.QRectF(self.target)
        color = G.QColor(self.color)
        if self.mode == "wave":
            clip = G.QPainterPath()
            clip.addRoundedRect(r.adjusted(1, 1, -1, -1), 6, 6)
            p.setClipPath(clip)
            color.setAlpha(round(86 * (1-t)))
            p.setBrush(color)
            radius = t * max(r.width(), r.height())
            p.drawEllipse(C.QPointF(self.origin), radius, radius)
        elif self.mode == "rail":
            row = C.QRectF(self._rail())
            color.setAlpha(round(225 * (1 - t**4)))
            p.setBrush(color)
            p.drawRoundedRect(row, 2, 2)
        elif self.mode == "drop":
            color.setAlpha(round(230 * (1 - t**3)))
            p.setPen(G.QPen(color, 2.))
            inset = 2 + 6 * (1 - t)
            p.drawRoundedRect(r.adjusted(inset, inset, -inset, -inset), 8, 8)
        else:
            width = r.width()
            x = r.left() + width * t
            if self.mode == "focus":
                width = max(1., width * t)
                x = r.center().x()
            grad = G.QLinearGradient(x - width * .5, 0, x + width * .5, 0)
            color.setAlpha(0)
            grad.setColorAt(0, color)
            grad.setColorAt(1, color)
            # Keep progress text legible even at the brightest point.
            peak = 72 if self.mode == "complete" else 245
            color.setAlpha(round(peak * (1 - t**3)))
            grad.setColorAt(.5, color)
            p.setBrush(grad)
            p.drawRoundedRect(r, 1.5, 1.5)
        p.end()


def _play(owner, mode, rect, duration=340, origin=None):
    if not fx.anim_scale() or not owner.isVisible() or not owner.isEnabled():
        return
    layer = getattr(owner, "_interaction_accent", None)
    if layer is None:
        layer = owner._interaction_accent = _Accent(owner)
    layer.play(mode, rect.intersected(owner.rect()), duration, origin)


def _underline(widget, mode="focus"):
    _play(widget, mode, widget.rect().adjusted(5, widget.height()-5, -5, -2), 395)


class _Motion(C.QObject):
    """Listen to show events and attach local handlers once, including late dialogs."""

    def eventFilter(self, obj, event):
        if event.type() == C.QEvent.Show and isinstance(obj, W.QWidget):
            if isinstance(obj, _Accent) or type(obj).__module__.endswith("chunk_motion"):
                return False
            if isinstance(obj, (W.QDialog, W.QMainWindow)) or (
                    obj.isWindow() and type(obj).__name__ in ("QtBigView", "QtDiffView")):
                if not isinstance(obj, W.QFileDialog):
                    _play(obj, "edge", C.QRect(0, 0, obj.width(), 3), 520)
            if not getattr(obj, "_interaction_attached", False):
                self._attach(obj)
        return False

    def _attach(self, widget):
        if isinstance(widget, W.QLabel) and widget.cursor().shape() == C.Qt.PointingHandCursor:
            widget.installEventFilter(self.input)
        elif isinstance(widget, W.QDialog) and hasattr(widget, "_dropped_local_paths"):
            widget.installEventFilter(self.input)
        elif isinstance(widget, W.QAbstractButton):
            # Custom painted buttons already animate pressure, hover and release.
            if hasattr(widget, "_pa") or type(widget).__name__ in ("FlipButton", "AnimButton"):
                return
            widget.installEventFilter(self.input)
        elif isinstance(widget, (W.QLineEdit, W.QAbstractSpinBox, W.QComboBox,
                                 W.QTextEdit, W.QPlainTextEdit, W.QSlider)):
            if isinstance(widget, W.QLineEdit) and isinstance(
                    widget.parentWidget(), (W.QAbstractSpinBox, W.QComboBox)):
                return
            widget.installEventFilter(self.input)
            if isinstance(widget, W.QComboBox):
                widget.activated.connect(self._activated)
            elif isinstance(widget, W.QSlider):
                widget.sliderReleased.connect(self._activated)
            elif isinstance(widget, W.QTextEdit) and getattr(widget, "_on_files", None):
                widget.viewport().installEventFilter(self.input)
        elif isinstance(widget, W.QAbstractItemView) and not isinstance(widget, W.QHeaderView):
            if widget.property("customRowHighlight"):
                return
            widget.clicked.connect(self._row)
            widget.activated.connect(self._row)
            widget.installEventFilter(self.input)
            widget.viewport().installEventFilter(self.input)
            widget.horizontalScrollBar().valueChanged.connect(self._scroll)
            widget.verticalScrollBar().valueChanged.connect(self._scroll)
        elif isinstance(widget, (W.QMenu, W.QMenuBar)):
            widget.hovered.connect(self._menu)
        elif isinstance(widget, W.QTabBar):
            if hasattr(widget, "_anim"):
                return
            widget.currentChanged.connect(self._tab)
        elif isinstance(widget, W.QProgressBar):
            widget.valueChanged.connect(self._progress)
        else:
            return
        widget._interaction_attached = True

    def _activated(self):
        _underline(self.sender(), "edge")

    def _progress(self, value):
        bar = self.sender()
        if bar.maximum() > bar.minimum() and value == bar.maximum():
            _play(bar, "complete", bar.rect(), 480)
        elif (layer := getattr(bar, "_interaction_accent", None)) is not None:
            layer.hide()

    def _tab(self, index):
        bar = self.sender()
        if index >= 0:
            rect = bar.tabRect(index)
            _play(bar, "focus", C.QRect(rect.left()+4, rect.bottom()-3, rect.width()-8, 3))

    def _menu(self, action):
        menu = self.sender()
        if action and action.isEnabled() and not action.isSeparator():
            r = menu.actionGeometry(action)
            if isinstance(menu, W.QMenuBar):
                rect = C.QRect(r.left()+3, r.bottom()-2, r.width()-6, 3)
            else:
                rect = C.QRect(r.left()+2, r.top()+3, 3, r.height()-6)
            _play(menu, "rail", rect, 310)

    def _row(self, index):
        _row_accent(self.sender(), index)

    def _scroll(self):
        bar = self.sender()
        view = bar.parentWidget()
        while view is not None and not isinstance(view, W.QAbstractItemView):
            view = view.parentWidget()
        if view is not None:
            layer = getattr(view.viewport(), "_interaction_accent", None)
            if layer is not None:
                layer.hide()


def _row_accent(view, index):
    if not index.isValid() or not view.isVisible() or not fx.anim_scale():
        return
    rect = view.visualRect(index)
    if not rect.isEmpty():
        _play(view.viewport(), "rail",
              C.QRect(max(1, rect.x()+1), rect.y()+2, 3, rect.height()-4), 405)


class _Input(C.QObject):
    def eventFilter(self, obj, event):
        kind = event.type()
        if kind in (C.QEvent.Hide, C.QEvent.Resize, C.QEvent.Wheel, C.QEvent.EnabledChange,
                    C.QEvent.DragLeave):
            layer = getattr(obj, "_interaction_accent", None)
            if layer is not None:
                layer.hide()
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
        elif isinstance(obj, W.QAbstractItemView):
            if kind == C.QEvent.KeyRelease and event.key() in (
                    C.Qt.Key_Up, C.Qt.Key_Down, C.Qt.Key_Left, C.Qt.Key_Right,
                    C.Qt.Key_Home, C.Qt.Key_End, C.Qt.Key_PageDown, C.Qt.Key_PageUp):
                _row_accent(obj, obj.currentIndex())
        elif kind == C.QEvent.FocusIn and isinstance(
                obj, (W.QLineEdit, W.QAbstractSpinBox, W.QComboBox, W.QTextEdit,
                      W.QPlainTextEdit, W.QSlider)):
            if isinstance(obj, (W.QLineEdit, W.QTextEdit, W.QPlainTextEdit)) and obj.isReadOnly():
                return False
            if not isinstance(obj.parentWidget(), W.QAbstractItemView):
                _underline(obj)
        elif isinstance(obj, (W.QAbstractButton, W.QLabel)):
            if kind == C.QEvent.Enter:
                _underline(obj, "edge")
            elif kind == C.QEvent.MouseButtonPress and event.button() == C.Qt.LeftButton:
                _play(obj, "wave", obj.rect(), 320, event.position().toPoint())
            elif kind == C.QEvent.KeyPress and event.key() in (C.Qt.Key_Space, C.Qt.Key_Return):
                _play(obj, "wave", obj.rect(), 320)
        return False


def install(app):
    motion = getattr(app, "_interaction_motion", None)
    if motion is None:
        motion = app._interaction_motion = _Motion(app)
        motion.input = _Input(motion)
        app.installEventFilter(motion)
    return motion
