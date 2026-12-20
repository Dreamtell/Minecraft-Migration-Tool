"""可选的 Qt Widgets OpenGL 绘制层。原控件继续负责布局、命中、模型和降级绘制。"""
import os
import weakref
from functools import lru_cache

from PySide6 import QtCore, QtGui, QtWidgets
from shiboken6 import isValid

from core.config_schema import normalize_ui_gpu
from utils.config import load_raw_config
from utils.helpers import trace_exc


@lru_cache(maxsize=1)
def _startup_mode():
    # 顶层窗口创建之后不要再切换其合成后端。Qt 主窗和独立 Qt 宿主各读一次。
    return normalize_ui_gpu(load_raw_config().get("ui_gpu"))


def enabled(feature, *, allow_auto=False):
    """进程开关优先，单项开关可以收窄范围。软件渲染和离屏时保持普通视口。"""
    platform = QtGui.QGuiApplication.platformName()
    if (platform in ("offscreen", "minimal")
            or os.getenv("QT_OPENGL", "").lower() == "software"
            or os.getenv("QT_QUICK_BACKEND", "").lower() == "software"
            or QtCore.QCoreApplication.testAttribute(QtCore.Qt.AA_UseSoftwareOpenGL)):
        return False
    mode = {"0": "off", "1": "on"}.get(os.getenv("MCTOOL_UI_GPU"), _startup_mode())
    if mode == "off" or os.getenv("MCTOOL_" + feature + "_GPU") == "0":
        return False
    if feature in ("CARD", "HISTORY"):
        # Qt Quick 由系统选择后端，Windows 通常为 Direct3D。保留原有跨平台卡片。
        return feature == "CARD" or platform == "windows"
    if (platform != "windows" or (os.getenv("QT_WIDGETS_RHI") == "1"
            and os.getenv("QT_WIDGETS_RHI_BACKEND", "").lower() != "opengl")):
        return False
    # 普通文本和小面积切换通常只需局部重画。单独使用 GL 有可能多等一次垂直同步。
    return mode == "on" or allow_auto or feature in ("MAP", "VIDEO")


def _hardware(context, renderer=None):
    if renderer is None:
        renderer = context.functions().glGetString(0x1F01) or ""  # GL_RENDERER
    return (not context.isOpenGLES() and context.format().version() >= (3, 3)
            and bool(renderer) and not any(name in str(renderer).lower() for name in
                                          ("llvmpipe", "softpipe", "gdi generic", "software", "swiftshader")))


@lru_cache(maxsize=1)
def _supported():
    # 先用离屏表面验证驱动。直接向顶层窗添加不支持的 GL 子控件可能令整个窗口黑屏。
    probe = QtGui.QOpenGLContext()
    if not probe.create():
        return False
    previous = QtGui.QOpenGLContext.currentContext()
    previous_surface = previous.surface() if previous else None
    surface = QtGui.QOffscreenSurface()
    surface.setFormat(probe.format())
    surface.create()
    try:
        if not surface.isValid() or not probe.makeCurrent(surface):
            return False
        try:
            return _hardware(probe)
        finally:
            probe.doneCurrent()
            if previous and previous_surface:
                previous.makeCurrent(previous_surface)
    finally:
        surface.destroy()


def attach(parent, draw, feature, *, allow_auto=False):
    """在宿主窗口首次显示前调用。QtOpenGLWidgets 为可选依赖。"""
    if not enabled(feature, allow_auto=allow_auto):
        return None
    try:
        if _supported():
            from ui.qt_gl_canvas import Canvas
            return Canvas(parent, draw)
    except Exception:
        trace_exc("qt_gpu", "attach")
    return None


def active(canvas):
    return canvas is not None and isValid(canvas) and not canvas.failed


class VideoOverlay:
    """把透明内容直接合成在已有的视频纹理上，避免独立透明 GL 子窗重复乘 alpha。"""

    def __init__(self, widget, draw, *, full_window=False):
        self._widget = weakref.ref(widget)
        self._draw = weakref.WeakMethod(draw)
        self.full_window = full_window
        self.failed = False
        self.layer = None

    def start(self, layer):
        if self.failed or not active(layer):
            return False
        if layer is not self.layer:
            self.stop()
            self.layer = layer
            layer.overlays.append(self)
        layer.request_frame()
        return True

    def stop(self):
        layer, self.layer = self.layer, None
        if layer is not None and isValid(layer) and self in layer.overlays:
            layer.overlays.remove(self)
            if not layer.failed:
                layer.request_frame()
        widget = self._widget()
        if widget is not None and isValid(widget):
            widget.update()

    def paint(self, painter):
        widget, draw = self._widget(), self._draw()
        if (not active(self.layer) or widget is None or not isValid(widget) or not widget.isVisible()
                or draw is None or widget.window() is not self.layer.window()):
            self.stop()
            return
        win = widget.window()
        point = widget.mapTo(win, QtCore.QPoint()) - self.layer.mapTo(win, QtCore.QPoint())
        painter.save()
        try:
            painter.translate(point)
            painter.setClipRect(widget.rect())
            draw(painter)
        except Exception:
            # 只关闭出错的前景，下一帧恢复它的 QWidget 绘制，视频照常播放。
            self.failed = True
            self.stop()
            trace_exc("qt_gpu", "VideoOverlay.paint")
        finally:
            painter.restore()


class PaintWidget(QtWidgets.QWidget):
    """只维护一份绘制代码。GL 使用 Qt 纹理缓存，回退时直接绘制到原 QWidget。"""

    def __init__(self, parent=None, *, feature="ANIMATION"):
        super().__init__(parent)
        self.canvas = attach(self, self.draw_content, feature)

    def draw_content(self, painter):
        raise NotImplementedError

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if active(self.canvas):
            self.canvas.setGeometry(self.rect())

    def update(self, *args):
        canvas = getattr(self, "canvas", None)
        if active(canvas) and not canvas.isHidden():
            canvas.update()
        else:
            super().update(*args)

    def paintEvent(self, event):
        if active(self.canvas) and not self.canvas.isHidden():
            return
        with QtGui.QPainter(self) as painter:
            self.draw_content(painter)
