"""Qt OpenGL 子画布，仅由 ui.qt_gpu.attach 在桌面硬件探测通过后加载。"""
import weakref

from PySide6 import QtCore, QtGui
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from ui.qt_gpu import _hardware
from utils.helpers import trace_exc


class Canvas(QOpenGLWidget):
    """不接管事件。失败时在当前绘制调用结束后撤下画布，恢复宿主原有绘制。"""

    def __init__(self, parent, draw):
        super().__init__(parent)
        self._draw = weakref.WeakMethod(draw)
        self.failed = False
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        self.setGeometry(parent.rect())

    def showEvent(self, event):
        super().showEvent(event)
        if not self.size().isEmpty() and not self.isValid():
            self.fail()

    def initializeGL(self):
        try:
            if not _hardware(self.context()):
                self.fail()
        except Exception:
            self.fail()

    def fail(self):
        if not self.failed:
            self.failed = True
            QtCore.QTimer.singleShot(0, self, self._fallback)

    def _fallback(self):
        self.hide()
        self.parentWidget().update()

    def paintGL(self):
        draw = self._draw()
        if self.failed or draw is None:
            return
        try:
            with QtGui.QPainter(self) as painter:
                if not painter.isActive():
                    self.fail()
                    return
                draw(painter)
        except Exception:
            trace_exc("qt_gl_canvas", "paintGL")
            self.fail()
