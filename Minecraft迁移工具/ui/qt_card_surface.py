"""正式卡片视口。沿用 QListView 的命中、滚动条和委托，Qt Quick 只合成可见行。"""
import math
from pathlib import Path
import time
import weakref

from PySide6 import QtCore, QtGui, QtWidgets
from shiboken6 import isValid

from ui import qt_gpu
from utils import anim
from utils.helpers import trace_exc


_CARD_WINDOWS = weakref.WeakSet()


def register_window(win):
    _CARD_WINDOWS.add(win)
    win.set_card_background()


def _open_windows():
    """包括未启用 Qt Quick 的放大查看和差异窗口。"""
    return (win for win in tuple(_CARD_WINDOWS) if isValid(win) and win._alive)


def set_background_for_all(path):
    for win in _open_windows():
        win.set_card_background(path)


def set_offset_for_all(x, y):
    for win in _open_windows():
        source = win._popup_bg.source
        if source.media is None:  # 使用主窗画面时，取景已经由主窗同步。
            source.set_offset(x, y)


class CardMotion:
    """每格短促起步、匀减速滑停。同向输入叠加，反向立即清掉余速。"""
    _ramp = .014
    _cruise = .010
    _brake = .106
    duration = _ramp + _cruise + _brake
    # 梯形速度曲线的面积。保持 70ms 等效匀速时间，峰值速度和每格距离都不变。
    _area = (_ramp + _brake) / 2 + _cruise

    def __init__(self, view, pitch):
        self.step = pitch
        self.view = weakref.proxy(view)
        self.clear()

    def clear(self):
        self.pulses = []
        self.residual = 0.
        self.position = float(self.view.verticalScrollBar().value())

    @classmethod
    def progress(cls, age):
        if age < cls._ramp:
            return age * age / (2 * cls._ramp * cls._area)
        if age < cls._ramp + cls._cruise:
            return (age - cls._ramp / 2) / cls._area
        remaining = max(0., cls.duration - age)
        return 1 - remaining * remaining / (2 * cls._brake * cls._area)

    def period(self):
        hz = anim.refresh_hz(self.view.window()) or 60
        return 1 / (min(hz, anim.FPS_CAP) if anim.FPS_CAP > 0 else hz)

    def advance(self, delta):
        bar = self.view.verticalScrollBar()
        self.position = max(0., min(bar.maximum(), self.position + delta))
        value = round(self.position)
        if value != bar.value():
            bar.setValue(value)
        elif self.view.surface is not None and not self.view.surface.widget.isHidden():
            # 高刷屏减速末尾，相邻帧可能落在同一个整数，Qt 不再发滚动信号。
            self.view.surface.set_offset(value)
        if self.position in (0, bar.maximum()):
            self.view._sw_cancel()
        elif not self.pulses:
            self.view._sw_stop()

    def wheel(self, event):
        view = self.view
        bar = view.verticalScrollBar()
        delta = -event.angleDelta().y() * self.step / 120
        if self.pulses and self.pulses[0][0] * delta < 0:
            view._sw_cancel()
        if not self.pulses and bar.value() == (0 if delta < 0 else bar.maximum()):
            event.ignore()
            return
        event.accept()
        lead = 0. if self.pulses else min(.0112, 1.75 * self.period())
        first = math.copysign(min(self.step, abs(delta)), delta)
        self.pulses.append((first, lead))
        if first != delta:
            self.pulses.append((delta - first, 0.))
        if not view._sw_active:
            view._sw_active = True
            view._sw_last = time.perf_counter()
            view._sw_ensure_timer()
        if lead:
            self.advance(first * self.progress(lead))

    def tick(self, now):
        view = self.view
        if not self.pulses:
            return False
        now = time.perf_counter() if now is None else now
        elapsed = now - view._sw_last
        if elapsed <= 0:
            return True
        view._sw_last = now
        period = self.period()
        self.residual = min(3 * period, self.residual + elapsed - period)
        correction = max(-.25 * period, min(.35 * period, self.residual / 6))
        self.residual -= correction
        dt = (period + correction) / view.GLIDE_SCALE
        pending = []
        delta = 0.
        for distance, age in self.pulses:
            delta += distance * (self.progress(age + dt) - self.progress(age))
            if age + dt < self.duration:
                pending.append((distance, age + dt))
        self.pulses = pending
        self.advance(delta)
        return bool(self.pulses)


def attach(view, pitch, *, surface_type=None):
    """在顶层窗显示前建好合成层。缺 Quick、离屏测试或显式禁用时沿用栅格绘制。"""
    if not qt_gpu.enabled("CARD"):
        return None
    widget = None
    try:
        from PySide6 import QtQuick

        class Images(QtQuick.QQuickImageProvider):
            def __init__(self):
                super().__init__(QtQuick.QQuickImageProvider.Pixmap)
                self.tiles = {}
                self.wallpaper = QtGui.QPixmap()

            def requestPixmap(self, key, size, requested):
                pixmap = self.wallpaper if key.startswith("wall/") else self.tiles.get(key, QtGui.QPixmap())
                size.setWidth(pixmap.width())
                size.setHeight(pixmap.height())
                return pixmap

        scene = QtQuick.QQuickView()
        if QtQuick.QQuickWindow.graphicsApi() == QtQuick.QSGRendererInterface.Direct3D11:
            # 带 alpha 的 D3D11 子窗可由 DirectComposition 合成。普通 HWND 交换链
            # 嵌入 QWidget 后在部分高刷屏上会隔帧提交。只改这个子窗。
            fmt = scene.format()
            fmt.setAlphaBufferSize(8)
            scene.setFormat(fmt)
        scene.setFlag(QtCore.Qt.WindowDoesNotAcceptFocus)
        scene.setResizeMode(QtQuick.QQuickView.SizeRootObjectToView)
        images = Images()
        scene.engine().addImageProvider("rows", images)
        scene.setSource(QtCore.QUrl.fromLocalFile(str(Path(__file__).with_name("CardSurface.qml"))))
        if not scene.rootObject():
            raise RuntimeError(str(scene.errors()))
        # 放在同一页栈里，作为列表的兄弟控件。直接挂在 QAbstractScrollArea
        # 下面会让 Qt 为整条祖先链及沿途的兄弟控件创建原生窗口。
        widget = QtWidgets.QWidget.createWindowContainer(scene, view.parentWidget())
        widget.setFocusPolicy(QtCore.Qt.NoFocus)
        return (surface_type or Surface)(view, widget, scene, images, pitch)
    except Exception:
        trace_exc("qt_card_surface", "attach")
        if widget is not None:
            widget.hide()
            widget.deleteLater()
        return None


class Surface(QtCore.QObject):
    def __init__(self, view, widget, scene, images, pitch):
        super().__init__(view)
        self.view = weakref.proxy(view)
        self.widget = widget
        self.scene = scene
        self.root = scene.rootObject()
        self.images = images
        self.pitch = pitch
        self.serial = 0
        self.keys = {}
        self.pointer = None
        self.suspended = False
        self._wallpaper_fallback = False
        self._wallpaper_key = None
        self._first = -1
        self.root.setProperty("pitch", pitch)
        self.root.pulse.connect(view.tick_scroll)
        scene.installEventFilter(self)
        scene.sceneGraphError.connect(self.failed, QtCore.Qt.QueuedConnection)
        view.installEventFilter(self)
        view.viewport().installEventFilter(self)
        widget.hide()
        scene.setColor(self._background())

    def _background(self):
        if getattr(self.view, "wallpaper", False):
            return QtGui.QColor(QtCore.Qt.transparent)
        return QtGui.QColor(self.view.itemDelegate().theme["bg"])

    def wallpaper_changed(self):
        """D3D11 继续使用合成层，其他后端有壁纸时由原视口绘制。"""
        from PySide6 import QtQuick
        # setColor 会改变 alphaBufferSize。必须先设颜色再检查，否则从纯色切回壁纸会误降级。
        self.scene.setColor(self._background())
        self._wallpaper_fallback = self.view.wallpaper and not (
            self.scene.rendererInterface().graphicsApi() == QtQuick.QSGRendererInterface.Direct3D11
            and self.scene.format().alphaBufferSize() >= 8)
        self.keys.clear()
        self._first = -1
        if not self.view.wallpaper:
            self._clear_wallpaper()
        if self._wallpaper_fallback:
            self.widget.hide()
        elif not self.suspended:
            self.resume()

    def _clear_wallpaper(self):
        if self._wallpaper_key is not None:
            self.root.setProperty("wallpaper", "")
            self.images.wallpaper = QtGui.QPixmap()
            self._wallpaper_key = None

    def _sync_wallpaper(self, vp, dpr):
        # Windows 缩放或调整子窗尺寸后，D3D11 的透明间隙可能被桌面合成为黑色。
        # 裁一张与视口严格对齐的底图交给 Quick，滚动只移动前景行。
        window = vp.window()
        bg = getattr(window, "_popup_bg", None)
        pm = bg.render() if bg is not None else None
        if pm is None:
            self._clear_wallpaper()
            return
        origin = vp.mapTo(window, QtCore.QPoint()) * dpr
        rect = QtCore.QRect(origin, vp.size() * dpr)
        key = pm.cacheKey(), rect
        if key == self._wallpaper_key:
            return
        self._wallpaper_key = key
        self.images.wallpaper = pm.copy(rect)
        self.root.setProperty("wallpaper", f"image://rows/wall/{self.images.wallpaper.cacheKey()}")

    def failed(self, *_):
        if isValid(self.widget) and self.view.surface is self:
            self.view._sw_cancel()
            self.scene.removeEventFilter(self)
            self.widget.hide()
            self.view.removeEventFilter(self)
            self.view.viewport().removeEventFilter(self)
            self.view.surface = None
            self.view.viewport().update()
            self.widget.deleteLater()
            self.deleteLater()

    def eventFilter(self, obj, event):
        t = event.type()
        if obj is self.scene:
            if t in (QtCore.QEvent.MouseMove, QtCore.QEvent.Wheel, QtCore.QEvent.MouseButtonPress):
                self.pointer = event.position().toPoint()
            elif t in (QtCore.QEvent.Leave, QtCore.QEvent.Hide):
                self.pointer = None
            # 惯性滚动只记录悬停位置，避免底层列表重绘经过的行。按键拖动照常转发。
            if (t == QtCore.QEvent.MouseMove and not event.buttons()
                    and getattr(self.view, "CARD_SCROLL", False) and getattr(self.view, "_sw_active", False)):
                return True
            # 原生窗口和视口坐标一致，交给原来的点击、双击和菜单过滤器。
            if t in (QtCore.QEvent.MouseMove, QtCore.QEvent.MouseButtonPress,
                     QtCore.QEvent.MouseButtonRelease, QtCore.QEvent.MouseButtonDblClick,
                     QtCore.QEvent.Wheel, QtCore.QEvent.ContextMenu, QtCore.QEvent.Leave, QtCore.QEvent.ToolTip):
                vp = self.view.viewport()
                QtCore.QCoreApplication.sendEvent(vp, event)
                if t == QtCore.QEvent.MouseMove:
                    self.scene.setCursor(self.view.cursor())
                return True
        elif t in (QtCore.QEvent.Move, QtCore.QEvent.Resize):
            self._place()
        elif t == QtCore.QEvent.Hide:
            self.widget.hide()
        elif (t == QtCore.QEvent.Show and obj is self.view.viewport()
              and not self.suspended and not self._wallpaper_fallback):
            self._place()
            self.widget.show()
        return False

    def _place(self):
        vp = self.view.viewport()
        origin = vp.mapTo(self.widget.parentWidget(), QtCore.QPoint())
        self.widget.setGeometry(QtCore.QRect(origin, vp.size()))

    def paint_viewport(self):
        """由 SmoothCards 在绘制视口时调用。交接帧和整页快照都沿用 Quick 的行图。"""
        if self._wallpaper_fallback:
            return False
        if not self.suspended:
            if self.widget.isHidden():
                return False
            self.sync()
            return True
        vp = self.view.viewport()
        dpr = vp.devicePixelRatioF()
        offset = self.view.verticalScrollBar().value()
        _, _, rows = self._visible_rows(vp, offset, dpr)
        with QtGui.QPainter(vp) as painter:
            # 原生子窗的原点和行顶是分别对齐物理像素的。整页 render 时若先相加
            # 再取整，125% 下每隔一行文字就会在第一帧跳动一个像素。
            origin = painter.deviceTransform().dy()
            adjust = math.floor(origin + .5) - origin
            for row, (_, _, tile) in rows.items():
                top = math.floor((row * self.pitch - offset) * dpr + .5)
                painter.drawPixmap(QtCore.QPointF(0, (top + adjust) / dpr), tile)
        return True

    def suspend(self):
        self.view._sw_cancel()
        self.suspended = True
        if self.widget.isVisible() and getattr(self.view, "CARD_SCROLL", False):
            # Windows 会立刻撤走原生子窗。先把它下面的 QWidget 补齐，
            # 只交付本窗的绘制请求，不在右键回调里重入输入和定时器。
            self.view.viewport().repaint()
            QtCore.QCoreApplication.sendPostedEvents(self.view.window(), QtCore.QEvent.UpdateRequest)
        self.widget.hide()

    def resume(self):
        self.suspended = False
        if self._wallpaper_fallback or not self.view.viewport().isVisible():
            return
        self._place()
        self.sync()
        if self.view.surface is self:
            self.widget.show()

    def sync(self):
        try:
            self._sync()
        except Exception:
            trace_exc("qt_card_surface", "sync")
            self.failed()

    def set_offset(self, offset):
        """滚动中的轻量路径。同行移动只改合成偏移，跨行才补充纹理。"""
        if self.view.surface is not self or not isValid(self.widget):
            return
        first = int(offset) // self.pitch
        if first == self._first:
            self.root.setProperty("offset", self._display_offset(offset))
            return
        self.sync()

    def _display_offset(self, offset):
        motion = self.view.motion
        if motion.pulses and round(motion.position) == offset:
            return motion.position
        return offset

    def _sync(self):
        view = self.view
        vp = view.viewport()
        if not vp.isVisible() or vp.width() < 1:
            return
        model = view.model()
        delegate = view.itemDelegate()
        offset = view.verticalScrollBar().value()
        dpr = vp.devicePixelRatioF()
        if getattr(view, "wallpaper", False) and not self._wallpaper_fallback:
            self._sync_wallpaper(vp, dpr)
        self._first, count, alive = self._visible_rows(vp, offset, dpr)
        self.root.setProperty("background", self._background())
        self.root.setProperty("slotsCount", count)
        self.root.setProperty("offset", self._display_offset(offset))
        self.root.setProperty("intro", getattr(delegate, "_intro_t", 1.0))
        self.images.tiles = {serial: tile for _, serial, tile in alive.values()}
        if alive != self.keys or self.root.property("rowsCount") != model.rowCount():
            self.root.setProperty("rowsCount", model.rowCount())
            self.root.setProperty("sources", {str(i): data[1] for i, data in alive.items()})
        self.keys = alive

    def _visible_rows(self, vp, offset, dpr):
        first = offset // self.pitch
        count = vp.height() // self.pitch + 2
        rows = range(first, min(first + count, self.view.model().rowCount()))
        return first, count, self._rows(rows, self.view.itemDelegate(), vp.width(), offset, dpr)

    def _rows(self, rows, delegate, width, offset, dpr):
        alive = {}
        for row in rows:
            item = delegate.store.at(row)
            lift = delegate._hover_amount(row)
            action = delegate.hover_action if row == delegate.hover_row else None
            key = (width, dpr, delegate.theme, item, item.sel_t, item.pop_t,
                   item.failed, item.title, item.subtitle, item.name, item.version, item.desc,
                   item.status, tuple(item.tags or ()), item.icon_path, getattr(item, 'type', None),
                   lift, action)
            cached = self.keys.get(row)
            if cached is None or cached[0] != key or action:
                option = QtWidgets.QStyleOptionViewItem()
                option.rect = QtCore.QRect(0, row * self.pitch - offset, width, self.pitch)
                tile = delegate.row_tile(option, item, row, dpr, lift, item.sel_t, item.pop_t)
                self.serial += 1
                cached = key, str(self.serial), tile
            alive[row] = cached
        return alive
