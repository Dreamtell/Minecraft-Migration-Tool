"""只在工具条留白和空状态显示的静态像素插图。"""
from functools import lru_cache

from PySide6 import QtCore, QtGui, QtWidgets

from ui.window_art import HEIGHT, fit_scene, landscape


@lru_cache(maxsize=32)
def _image(name, night, span):
    art = landscape(name, night, span)
    # 格式转换会复制像素并预乘透明度。缓存不持有窗口或屏幕资源。
    pixels = art.tobytes()
    image = QtGui.QImage(pixels, span, HEIGHT, span * 4, QtGui.QImage.Format_RGBA8888)
    return image.convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied)


def draw_scenery(painter, area, name, night):
    """保留中央主体，两翼随可用空间裁切。太窄时整幅让位。"""
    fitted = fit_scene(area.width(), area.height())
    if fitted is None:
        return
    span, (w, h) = fitted
    target = QtCore.QRect(0, 0, w, h)
    target.moveCenter(area.center())
    painter.save()
    painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, h < HEIGHT)
    painter.drawImage(target, _image(name, night, span))
    painter.restore()


class Scenery(QtWidgets.QWidget):
    """替代布局中的弹簧。允许宽高都缩到零，不参与焦点、命中或滚动。"""

    def __init__(self, name, theme, height=48):
        super().__init__()
        self.name = name
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        # 允许高过同排的固定高度按钮，仍可随窗口收缩。
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Expanding)
        self.setMaximumHeight(height)
        self.set_theme(theme)

    def sizeHint(self):
        return QtCore.QSize(0, self.maximumHeight())

    def set_theme(self, theme):
        night = QtGui.QColor(theme.get("bg", "#ffffff")).lightness() < 128
        if getattr(self, "night", None) != night:
            self.night = night
            self.update()

    def paintEvent(self, event):
        with QtGui.QPainter(self) as painter:
            draw_scenery(painter, self.rect(), self.name, self.night)
