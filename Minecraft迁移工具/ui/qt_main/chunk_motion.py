"""Short, event-driven feedback for the chunk editor. No map or layout animation."""

from PySide6 import QtCore, QtGui, QtWidgets

from ui.qt_data_colors import DataLabel
from ui.qt_frame_anim import FrameAnim
from utils import fx


def _animation(widget, curve=QtCore.QEasingCurve.OutCubic):
    animation = FrameAnim(widget)
    animation.setEasingCurve(curve)
    animation.valueChanged.connect(widget._update_frame)
    return animation


def _play(animation, start, end, ms):
    animation.stop()
    animation.setDuration(fx.ms(ms, floor=0))
    animation.setStartValue(start)
    animation.setEndValue(end)
    animation.start()


def _color(widget, alpha=255):
    owner = widget.window()
    accent = owner.property("chunkAccent") or "#56d9bc"
    color = QtGui.QColor(accent)
    color.setAlpha(max(0, min(255, int(alpha))))
    return color


class _Frame:
    def _update_frame(self, _value):
        self.update()


class MotionMenu(QtWidgets.QMenu, _Frame):
    """Native actions and hit testing, with a gliding accent at the active row."""

    def __init__(self, title, parent):
        super().__init__(title, parent)
        self._slide = _animation(self, QtCore.QEasingCurve.OutQuart)
        self._row = None
        self.hovered.connect(self._follow)

    def _follow(self, action):
        if not action or not action.isEnabled() or action.isSeparator():
            self._row = None
            self._slide.stop()
            self.update()
            return
        target = QtCore.QRectF(self.actionGeometry(action)).adjusted(4, 1, -4, -1)
        if self._row == target:
            return
        if self._row is None:
            start = target.adjusted(0, target.height() * .36, 0, -target.height() * .36)
        else:
            start = self._slide.currentValue() or self._row
        self._row = target
        _play(self._slide, start, target, 165)

    def hideEvent(self, event):
        self._slide.stop()
        self._row = None
        super().hideEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        action = self.activeAction()
        if not action or not action.isEnabled() or action.isSeparator():
            return
        self._follow(action)
        rect = self._slide.currentValue() if fx.anim_scale() else self._row
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setPen(QtCore.Qt.NoPen)
        gradient = QtGui.QLinearGradient(rect.topLeft(), rect.topRight())
        gradient.setColorAt(0, _color(self, 64))
        gradient.setColorAt(1, _color(self, 16))
        painter.setBrush(gradient)
        painter.drawRoundedRect(rect, 5, 5)
        painter.setBrush(_color(self))
        height = max(3., rect.height() * .60)
        painter.drawRoundedRect(QtCore.QRectF(rect.left(), rect.center().y() - height / 2,
                                              3, height), 1.5, 1.5)
        painter.end()


class MotionButton(QtWidgets.QPushButton, _Frame):
    """Clip the click ripple to the button. Leave focus and disabled states to Qt."""

    def __init__(self, text, parent):
        super().__init__(text, parent)
        self._hover = _animation(self)
        self._wave = _animation(self, QtCore.QEasingCurve.OutQuad)
        self._origin = QtCore.QPointF()

    def enterEvent(self, event):
        super().enterEvent(event)
        if self.isEnabled() and fx.anim_scale():
            _play(self._hover, self._hover.currentValue() or 0., 1., 175)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        if self._hover.currentValue() or self._hover.state() == QtCore.QAbstractAnimation.Running:
            _play(self._hover, self._hover.currentValue(), 0., 125)

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton and self.isEnabled() and fx.anim_scale():
            self._origin = event.position()
            _play(self._wave, 0., 1., 340)
        super().mousePressEvent(event)

    def hideEvent(self, event):
        self._wave.stop()
        self._hover.stop()
        self._hover.setStartValue(0.)
        self._hover.setCurrentTime(0)
        super().hideEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.isEnabled() or not fx.anim_scale():
            return
        hover = self._hover.currentValue() or 0.
        wave = self._wave.state() == QtCore.QAbstractAnimation.Running
        if not wave and not hover:
            return
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setPen(QtCore.Qt.NoPen)
        clip = QtGui.QPainterPath()
        rect = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        clip.addRoundedRect(rect, 6, 6)
        painter.setClipPath(clip)
        color = (_color(self) if self.property("kind") == "normal"
                 else QtGui.QColor("white"))
        if hover:
            color.setAlpha(round(180 * hover))
            painter.setBrush(color)
            half = rect.width() * .32 * hover
            painter.drawRoundedRect(QtCore.QRectF(rect.center().x() - half, rect.bottom() - 3,
                                                  2 * half, 2), 1, 1)
        if wave:
            t = self._wave.currentValue()
            color.setAlpha(round(65 * (1 - t)))
            painter.setBrush(color)
            radius = max(self.width(), self.height()) * t
            painter.drawEllipse(self._origin, radius, radius)
        painter.end()


class PulseLabel(DataLabel, _Frame):
    """A single sweep for a committed selection or a change of overlay."""

    def __init__(self, text, parent):
        super().__init__(text, parent)
        self._pulse = _animation(self, QtCore.QEasingCurve.OutQuad)

    def pulse(self):
        if self.isVisible() and fx.anim_scale():
            _play(self._pulse, 0., 1., 410)

    def hideEvent(self, event):
        self._pulse.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._pulse.state() != QtCore.QAbstractAnimation.Running or not fx.anim_scale():
            return
        t = self._pulse.currentValue()
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setPen(QtCore.Qt.NoPen)
        x = self.width() * (1.5 * t - .25)
        gradient = QtGui.QLinearGradient(x - 60, 0, x + 60, 0)
        gradient.setColorAt(0, _color(self, 0))
        gradient.setColorAt(.5, _color(self, 72 * (1 - t)))
        gradient.setColorAt(1, _color(self, 0))
        painter.setBrush(gradient)
        painter.drawRoundedRect(QtCore.QRectF(self.rect()), 6, 6)
        painter.setBrush(_color(self, 220 * (1 - t)))
        painter.drawRoundedRect(QtCore.QRectF(0, self.height() - 2, self.width() * t, 2), 1, 1)
        painter.end()


class ToolDialog(QtWidgets.QDialog, _Frame):
    def __init__(self, parent):
        super().__init__(parent)
        self.setProperty("chunkAccent", parent.property("chunkAccent"))
        self._reveal = _animation(self)

    def showEvent(self, event):
        super().showEvent(event)
        if fx.anim_scale():
            _play(self._reveal, 0., 1., 330)

    def hideEvent(self, event):
        self._reveal.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        t = self._reveal.currentValue() if fx.anim_scale() else 1.
        if t is None:
            return
        painter = QtGui.QPainter(self)
        gradient = QtGui.QLinearGradient(0, 0, self.width(), 0)
        gradient.setColorAt(0, _color(self))
        gradient.setColorAt(.6, _color(self, 140))
        gradient.setColorAt(1, _color(self, 0))
        painter.fillRect(QtCore.QRectF(0, 0, self.width() * t, 3), gradient)
        if t < 1:
            glow = QtGui.QRadialGradient(self.width() * t, 0, 110)
            glow.setColorAt(0, _color(self, 95 * (1 - t)))
            glow.setColorAt(1, _color(self, 0))
            painter.fillRect(self.rect(), glow)
        painter.end()
