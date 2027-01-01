"""主窗口壁纸的静态模糊底图。每个来源只取一次画面，各弹窗独立取景、配色。"""
from __future__ import annotations

import math
import os

from PySide6 import QtCore, QtGui, QtWidgets
from shiboken6 import isValid

from ui.qt_main import backdrop

_PREVIEW_SIDE = 512


def _blur(image):
    """先缩到小图再高斯模糊，耗时和缓存不随屏幕尺寸增长。保留预乘透明度。"""
    if image is None or image.isNull():
        return QtGui.QImage()
    from PIL import Image, ImageFilter

    if max(image.width(), image.height()) > _PREVIEW_SIDE:
        image = image.scaled(_PREVIEW_SIDE, _PREVIEW_SIDE, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
    fmt = QtGui.QImage.Format_RGBA8888_Premultiplied
    image = image.convertToFormat(fmt)
    size = image.width(), image.height()
    small = Image.frombytes("RGBA", size, bytes(image.constBits()), "raw", "RGBA", image.bytesPerLine())
    small = small.filter(ImageFilter.GaussianBlur(max(1., min(size) * .006)))
    return QtGui.QImage(small.tobytes(), *size, size[0] * 4, fmt).copy()


class Source(QtCore.QObject):
    """只从壁纸媒体取图，不截取主窗口内容。视频尚未就绪时只等第一次有效帧。"""

    changed = QtCore.Signal()

    def __init__(self, parent, media=None):
        super().__init__(parent)
        self.media = media
        self.image = QtGui.QImage()
        self.offset = media.offset() if media else (0, 0)
        self.path = media.path() if media else ""
        self._waiting = False
        self._player = None

    def set_offset(self, x, y):
        if self.offset != (x, y):
            self.offset = (x, y)
            self.changed.emit()

    def reset(self):
        self._disconnect()
        self.image = QtGui.QImage()
        self.path = self.media.path()
        self.changed.emit()

    def _disconnect(self):
        if self._waiting:
            self.media.videoFrameReady.disconnect(self._ready)
            self._waiting = False

    def frame(self):
        if self.image.isNull() and self.media is not None and isValid(self.media) and self.media.has_image():
            bd = self.media
            frame = (bd._current_anim_image(preview_side=_PREVIEW_SIDE)
                     if bd.is_animated() else bd._src.toImage())
            if frame is not None and not frame.isNull():
                self.image = _blur(frame)
            elif bd.is_video() and not self._waiting:
                self._waiting = True
                bd.videoFrameReady.connect(self._ready)
        return self.image

    @QtCore.Slot()
    def _ready(self):
        if not self.frame().isNull():
            self._disconnect()
            self.changed.emit()

    def load_file(self, path):
        """独立 Qt 宿主没有主窗播放器，视频取到单帧就释放，不创建音频输出。"""
        self._stop()
        self.path = str(path or "")
        self.offset = backdrop.current_offset()
        self.image = QtGui.QImage()
        if self.path and os.path.isfile(self.path):
            if backdrop.is_video_path(self.path):
                mm = backdrop._qt_multimedia()
                if mm is not None:
                    player = self._player = mm.QMediaPlayer(self)
                    sink = mm.QVideoSink(player)
                    player.setVideoSink(sink)
                    sink.videoFrameChanged.connect(self._receive)
                    player.errorOccurred.connect(lambda *_: self._stop(player))
                    player.setSource(QtCore.QUrl.fromLocalFile(os.path.abspath(self.path)))
                    QtCore.QTimer.singleShot(5000, player, lambda: self._stop(player))
                    player.play()
            else:
                reader = QtGui.QImageReader(self.path)
                size = reader.size()
                if size.isValid() and max(size.width(), size.height()) > _PREVIEW_SIDE:
                    reader.setScaledSize(size.scaled(_PREVIEW_SIDE, _PREVIEW_SIDE, QtCore.Qt.KeepAspectRatio))
                self.image = _blur(reader.read())
        self.changed.emit()

    def _receive(self, frame):
        if self._player is None or self.sender() is not self._player.videoSink() or not frame.isValid():
            return
        self.image = _blur(frame.toImage())
        if not self.image.isNull():
            self._stop()
            self.changed.emit()

    def _stop(self, expected=None):
        if expected is not None and self._player is not expected:
            return  # 换图前排队的错误或超时不应停止新播放器。
        player, self._player = self._player, None
        if player is not None:
            player.stop()
            player.deleteLater()


def _source(widget):
    """嵌套子窗沿父链找实际来源。无父级的大视图和托盘菜单用当前主窗。"""
    node = widget
    while node is not None:
        source = getattr(node, "_popup_source", None)
        if source is not None and isValid(source):
            return source
        bg = getattr(node, "_popup_bg", None)
        if bg is not None and isValid(bg.source):
            return bg.source
        node = node.parentWidget()
    for owner, bd, _ in reversed(backdrop._INSTALLED):
        if isValid(owner) and isValid(bd):
            return getattr(owner, "_popup_source", None)
    return None


def _tint(widget):
    theme = getattr(widget, "theme", None) or getattr(widget, "_theme", None)
    if isinstance(theme, dict) and theme.get("bg"):
        return QtGui.QColor(theme["bg"])
    palette = widget.palette()
    color = palette.color(QtGui.QPalette.Window)
    if color.alpha() == 0:
        # 透明 QSS 会把 Window 置为透明黑，浅色菜单仍然应配浅底。
        dark = palette.color(QtGui.QPalette.WindowText).lightness() > 140
        return QtGui.QColor("#10151e" if dark else "#fafcff")
    return color


# Qt 会自行重铺菜单和提示框的底色，只在有图时临时让出，其他样式保留。
_TIP_RULE = "\nQToolTip { background:transparent; }"
_MENU_RULE = ("\nQMenu { background:transparent; border:1px solid rgba(128,146,170,95);"
              " border-radius:10px; } QMenu::item { border-radius:6px; }")
_MENU_SPACING = ("\nQMenu { padding:6px; } QMenu::item { padding:6px 18px 6px 12px; }"
                 " QMenu::item:selected { background:palette(highlight); color:palette(highlighted-text); }"
                 " QMenu::separator { height:1px; background:rgba(128,146,170,95); margin:4px 8px; }")


def prepare_menu(menu):
    # Windows 需要在创建 HWND 前开启透明外沿。菜单内容仍由 QMenu 处理。
    # 常驻菜单可能先于第一次选择壁纸创建，不能只判断当前是否有图。
    if _source(menu) is not None:
        menu.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        menu.setWindowFlag(QtCore.Qt.FramelessWindowHint)


class PopupBackdrop(QtCore.QObject):
    """普通对话框在内容绘制前铺图。已有自绘背景的控件通过 brush() 复用原轮廓。"""

    def __init__(self, widget, source, manual=False):
        super().__init__(widget)
        self.manual = manual
        self.source = source
        self.key = self.pixmap = None
        self.menu = isinstance(widget, QtWidgets.QMenu)
        self.tip = isinstance(widget, QtWidgets.QLabel) and widget.windowType() == QtCore.Qt.ToolTip
        self._tip_margins = None
        widget._popup_bg = self
        widget.installEventFilter(self)
        source.changed.connect(self.refresh)

    def has_image(self):
        return isValid(self.source) and not self.source.frame().isNull()

    def set_source(self, source):
        if source is self.source:
            return
        if isValid(self.source):
            self.source.changed.disconnect(self.refresh)
        self.source = source
        source.changed.connect(self.refresh)
        self.refresh()

    def _overlay_style(self, widget, active):
        old = widget.styleSheet()
        rule = _MENU_RULE if self.menu else _TIP_RULE
        style = old.removesuffix(rule).removesuffix(_MENU_SPACING)
        if active:
            # 自绘滑块菜单和托盘已定义行高与选中效果，沿用各自样式。
            if self.menu and "QMenu::item" not in style and not widget.property("chunkAccent"):
                style += _MENU_SPACING
            style += rule
        if style != old:
            widget.setStyleSheet(style)

    @QtCore.Slot()
    def refresh(self):
        self.key = self.pixmap = None
        widget = self.parent()
        if self.menu or self.tip:
            self._overlay_style(widget, not widget.isHidden() and self.has_image())
        if hasattr(widget, "_popup_background_changed"):
            widget._popup_background_changed()
        widget.update()

    def render(self, base=None):
        if not self.has_image():
            return None
        widget = self.parent()
        dpr = widget.devicePixelRatioF()
        base = _tint(widget) if base is None else QtGui.QColor(base)
        key = widget.size(), dpr, base.rgba()
        if self.key == key:
            return self.pixmap
        w, h = max(1, widget.width()), max(1, widget.height())
        source = self.source
        image = source.image
        src, dst = backdrop._cover_draw_rects(image.width(), image.height(), w, h, *source.offset)
        pm = QtGui.QPixmap(math.ceil(w * dpr), math.ceil(h * dpr))
        pm.setDevicePixelRatio(dpr)
        dark = base.lightness() < 140
        # 标题、说明和操作行通常直接落在壁纸上。上下沿加深遮罩，避免亮背景吃掉小字。
        veil = QtGui.QColor("#10151e" if dark else "#fafcff")
        pm.fill(veil)
        with QtGui.QPainter(pm) as painter:
            painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
            painter.setOpacity(.28 if dark else .26)
            painter.drawImage(dst, image, src)
            painter.setOpacity(1.)
            shade = QtGui.QLinearGradient(0, 0, 0, h)
            for stop, alpha in ((0., 92), (.18, 59), (.5, 22), (.83, 54), (1., 96)):
                veil.setAlpha(alpha)
                shade.setColorAt(stop, veil)
            painter.fillRect(widget.rect(), shade)
        self.pixmap, self.key = pm, key
        return pm

    def eventFilter(self, widget, event):
        kind = event.type()
        if kind == QtCore.QEvent.Close and isValid(self.source) and self.source.parent() is widget:
            self.source._stop()
        elif kind == QtCore.QEvent.Hide:
            self.key = self.pixmap = None
            self._tip_margins = None
            if self.menu or self.tip:
                self._overlay_style(widget, False)
        elif kind == QtCore.QEvent.Show and (self.menu or self.tip):
            if self.tip:
                # 在透明底色触发重新应用样式前，保存 Qt 已算好外阴影和内边距的留白。
                self._tip_margins = widget.contentsMargins()
            self.refresh()
        elif kind == QtCore.QEvent.StyleChange and self._tip_margins is not None:
            # Windows 11 样式会重置留白，导致文字跑到圆角框外。Qt 复用
            # QTipLabel 切换来源时还会替换局部样式表，且不会再发 Show。
            if widget.contentsMargins() != self._tip_margins:
                widget.setContentsMargins(self._tip_margins)
            if not widget.styleSheet().endswith(_TIP_RULE) and self.has_image():
                self._overlay_style(widget, True)
        elif kind == QtCore.QEvent.Paint and not self.manual:
            pm = self.render()
            if pm is not None:
                with QtGui.QPainter(widget) as p:
                    if self.menu or self.tip:
                        p.setRenderHint(QtGui.QPainter.Antialiasing)
                        p.setPen(QtCore.Qt.NoPen)
                        p.setBrush(pm)
                        if self.tip:
                            from ui.qt_main.look import tooltip_body
                            rect, radius = tooltip_body(widget)
                        else:
                            rect, radius = QtCore.QRectF(widget.rect()), 10
                        p.drawRoundedRect(rect, radius, radius)
                    else:
                        p.drawPixmap(0, 0, pm)
        return False


def attach(widget, *, manual=False, source=None):
    bg = getattr(widget, "_popup_bg", None)
    source = source or _source(widget)
    if source is None:
        return None
    if bg is None:
        bg = PopupBackdrop(widget, source, manual)
        bg.refresh()
    elif bg.source is not source:
        bg.set_source(source)
    return bg


def on_show(widget):
    if isinstance(widget, QtWidgets.QFileDialog) and not widget.testOption(
            QtWidgets.QFileDialog.DontUseNativeDialog):
        return
    attach(widget, manual=getattr(widget, "_paints_popup_background", False))
    if (widget.isWindow() and not widget.windowFlags() & QtCore.Qt.FramelessWindowHint
            and isinstance(widget, QtWidgets.QDialog) and widget.windowHandle() is not None
            and QtGui.QGuiApplication.platformName() == "windows"):
        # 保留系统边框、阴影与缩放手柄，只有真实顶层窗口才设置 DWM 圆角。
        from ui.qt_main.winstyle import style_window_hwnd
        style_window_hwnd(int(widget.winId()), _tint(widget).lightness() < 140)


class HostFilter(QtCore.QObject):
    """独立 Qt 宿主没有主窗口过滤器，补接卡片打开的菜单、消息框等。"""

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QtCore.QEvent.Polish and isinstance(obj, QtWidgets.QMenu):
            prepare_menu(obj)
        elif kind == QtCore.QEvent.Show and isinstance(obj, (QtWidgets.QDialog, QtWidgets.QMenu)):
            on_show(obj)
        return False


def brush(widget, base):
    bg = getattr(widget, "_popup_bg", None) or attach(widget, manual=True)
    pm = bg.render(base) if bg is not None else None
    return QtGui.QBrush(pm if pm is not None else QtGui.QColor(base))


def page_snapshot(widget, fallback=None):
    """有壁纸时只截取内容，让卡片和页签移动时底图保持静止。"""
    bg = getattr(widget.window(), "_popup_bg", None)
    active = bg is not None and bg.has_image()
    if not active and fallback is None:
        return widget.grab()
    dpr = widget.devicePixelRatioF()
    shot = QtGui.QPixmap(widget.size() * dpr)
    shot.setDevicePixelRatio(dpr)
    shot.fill(QtCore.Qt.transparent if active else fallback)
    widget.render(shot, QtCore.QPoint(), QtGui.QRegion(), QtWidgets.QWidget.DrawChildren)
    return shot


def paint_under(widget, painter, fallback):
    """不透明的图表和动画快照也要让圆角外沿与对话框壁纸对齐。"""
    window = widget.window()
    bg = getattr(window, "_popup_bg", None)
    pm = bg.render() if bg is not None else None
    if pm is None:
        painter.fillRect(widget.rect().adjusted(0, 0, 1, 1), QtGui.QColor(fallback))
    else:
        painter.drawPixmap(-widget.mapTo(window, QtCore.QPoint()), pm)


def for_cards(widget, path):
    """主窗口与独立宿主共用卡片绘制路径。不要在子窗再播放一份视频。"""
    source = _source(widget)
    if path is None:
        path = source.path if source is not None else backdrop.current_path()
    path = str(path or "")
    if source is None or source.path != path:
        if source is None or source.media is not None:
            source = Source(widget)
        source.load_file(path)
    return attach(widget, source=source)
