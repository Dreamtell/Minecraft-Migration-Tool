"""执行日志的小型工具按钮，沿用主窗口的按钮排序、点击保护和主题更新。"""
from PySide6 import QtCore, QtGui

from ui.qt_data_colors import ink
from ui.qt_main.grad_button import GradientButton


# 16×16 逻辑像素；笔画由 Qt 按当前屏幕缩放。
_LINES = {
    "expand": (((2, 6), (2, 2), (6, 2)), ((10, 2), (14, 2), (14, 6)),
               ((14, 10), (14, 14), (10, 14)), ((6, 14), (2, 14), (2, 10))),
    "folder": (((1, 13), (1, 3), (6, 3), (8, 5), (15, 5), (15, 13), (1, 13)), ((1, 7), (15, 7))),
    "clear": (((2, 4), (14, 4)), ((6, 2), (10, 2)), ((4, 4), (5, 14), (11, 14), (12, 4)),
              ((8, 7), (8, 11))),
    "locate": (((8, 1), (8, 4)), ((8, 12), (8, 15)), ((1, 8), (4, 8)), ((12, 8), (15, 8))),
    "file": (((3, 1), (10, 1), (13, 4), (13, 15), (3, 15), (3, 1)),
             ((6, 7), (10, 7)), ((6, 10), (10, 10))),
    "prev": (((10, 3), (5, 8), (10, 13)),),
    "next": (((6, 3), (11, 8), (6, 13)),),
    "close": (((3, 3), (13, 13)), ((3, 13), (13, 3))),
    "refresh": (((2, 2), (2, 6), (6, 6)),),
}


class LogToolButton(GradientButton):
    def __init__(self, text, *, glyph, **kwargs):
        self.glyph = glyph
        self._strokes = [QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in points])
                         for points in _LINES[glyph]]
        super().__init__(text, bold=False, height=26, logical_size=True, **kwargs)
        self.setAccessibleName(self._caption())

    def _caption(self):
        return self._text.lstrip("📂📍🗑️🔄❌ ")

    def setText(self, text):
        super().setText(text)
        self.setAccessibleName(self._caption())

    def _width_now(self):
        return self.fontMetrics().horizontalAdvance(self._caption()) + 40

    def paintEvent(self, event):
        active = self.isEnabled()
        hover = min(1.0, max(0.0, self._t)) if active else 0
        danger = self.glyph == "locate" or (self.glyph in ("close", "clear") and hover > 0)
        accent = QtGui.QColor(ink(self._theme, "bad" if danger else "path"))
        muted = QtGui.QColor(self._theme.get("muted_fg", "#808080"))
        text = QtGui.QColor(self._theme.get("fg", "#202020"))
        if not active:
            text = accent = muted
        elif danger or self.glyph == "file" or hover:
            text = accent
        fill = QtGui.QColor(accent)
        rest = 0 if self.glyph == "file" or not active else 0.07
        fill.setAlphaF(rest + 0.08 * hover + 0.08 * self._press)
        with QtGui.QPainter(self) as painter:
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(fill)
            painter.drawRoundedRect(QtCore.QRectF(self.rect()), 7, 7)
            painter.translate(0, self._press)
            painter.setPen(text)
            painter.drawText(self.rect().adjusted(30, 0, -4, 0),
                             QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, self._caption())
            painter.translate(8, self.height() / 2 - 8)
            painter.setBrush(QtCore.Qt.NoBrush)
            painter.setPen(QtGui.QPen(accent, 1.45, QtCore.Qt.SolidLine,
                                      QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
            for stroke in self._strokes:
                painter.drawPolyline(stroke)
            if self.glyph == "locate":
                painter.drawEllipse(QtCore.QPointF(8, 8), 5, 5)
            elif self.glyph == "refresh":
                painter.drawArc(QtCore.QRectF(2, 2, 12, 12), 160 * 16, -300 * 16)
