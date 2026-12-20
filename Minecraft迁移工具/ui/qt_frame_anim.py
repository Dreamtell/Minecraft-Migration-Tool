# ui/qt_frame_anim.py
"""高刷新率下也能跑满帧的补间（Qt 版 `QVariantAnimation` 的替身）。

**为什么不用 QVariantAnimation**：它内部固定按 **16ms** 推进，与屏幕刷新率无关。
本机 240Hz 屏实测 130/150/170/190/340/600ms 的动画分别只有 9/10/11/12/22/38 次
`valueChanged`（相邻帧 p50 15.98ms）。而 Tk 版所有自绘动画都走 `utils.anim.FrameLoop`，
按 `anim.frame_ms()` 排帧 —— 240Hz 下 **4ms**、约 230fps。同样的时长，Qt 只有 1/4 的
帧数，OutBack 的过冲和 OutCubic 的收尾就变成看得见的台阶。

Qt 6 已经删掉了 `QAbstractAnimation.setUpdateInterval`（实测 `dir()` 里没有任何
interval 成员），所以只能自己排帧：内部仍用 `QVariantAnimation` **算插值**（缓动曲线
仍由 `QEasingCurve` 算，结果与原来逐帧一致），但从不 `start()` 它，只按真实经过时间
`setCurrentTime()`；同窗补间共用一个 DisplayClock，Windows 优先使用高精度周期。

对外接口是 `QVariantAnimation` 的一个子集，把
`QtCore.QVariantAnimation(self)` 直接换成 `FrameAnim(self)` 即可，其余调用一行不用改：

    setDuration / setEasingCurve / setStartValue / setEndValue / currentValue
    start / stop / state / duration / valueChanged / finished

要注意的两点（都踩过）：
  · `valueChanged` 不能做信号对信号连接（PySide6 6.12 直接抛 RuntimeError），只能转一道；
  · 调用方会用 `state()` 判断"动画还在跑"（停止时不要去抢滚动位置），所以必须实现。

只向顶层窗口查询刷新率，避免把普通子控件升级成原生窗口。
"""
import time

from PySide6 import QtCore, QtGui, QtWidgets
from shiboken6 import isValid

from ui.qt_scroll_clock import DisplayClock
from utils import anim


def _window(widget):
    # 历史窗口等控件将 window 用作宿主属性。
    while isinstance(widget, QtCore.QObject):
        if isinstance(widget, QtWidgets.QWidget):
            return QtWidgets.QWidget.window(widget)
        widget = widget.parent()
    return None


def _frame_ms(widget):
    return anim.frame_ms(_window(widget))


def translate_slide(painter, point):
    """高 DPI 和原尺寸图片都保留亚像素位移，静止时按物理像素对齐。"""
    scale = painter.device().devicePixelRatioF()
    device = point * scale
    fractional = (device - QtCore.QPointF(device.toPoint())).manhattanLength() > .001
    painter.translate(point)
    if fractional or scale != 1:
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
    if fractional:
        # Qt 栅格后端对纯平移直接取整，即使指定 SmoothPixmapTransform。
        # 微小缩放让它走双线性采样，万像素高度的误差也只有 0.0001px。
        painter.scale(1.0, 1.00000001)


def draw_slide(painter, pixmap, offset):
    """平移切页快照。数值沿用纵向偏移，QPointF 支持横向和纵向亚像素。"""
    painter.save()
    translate_slide(painter, offset if isinstance(offset, QtCore.QPointF) else QtCore.QPointF(0, offset))
    painter.drawPixmap(0, 0, pixmap)
    painter.restore()


class TransitionInput(QtCore.QObject):
    """只在快照可见时，在 Qt 命中控件之前交还输入。事件仍由 Qt 原样分发。"""

    def __init__(self, overlay, finish):
        super().__init__(overlay)
        self._finish = finish
        self._handle = None
        overlay.installEventFilter(self)

    def eventFilter(self, obj, event):
        kind = event.type()
        if obj is self.parent():
            if kind == QtCore.QEvent.Show:
                self._handle = obj.window().windowHandle()
                if self._handle is not None:
                    self._handle.installEventFilter(self)
            elif kind == QtCore.QEvent.Hide:
                if self._handle is not None and isValid(self._handle):
                    self._handle.removeEventFilter(self)
                self._handle = None
        elif kind in (QtCore.QEvent.Wheel, QtCore.QEvent.MouseButtonPress):
            overlay = self.parent()
            if overlay.rect().contains(overlay.mapFromGlobal(event.globalPosition().toPoint())):
                self._finish()
        elif kind in (QtCore.QEvent.KeyPress, QtCore.QEvent.TouchBegin):
            self._finish()
        return False


class FrameTimer(DisplayClock):
    """自绘进度使用的时钟。跨屏或系统变频时切换周期，不重置动画进度。"""

    def __init__(self, owner):
        super().__init__(owner)
        self.timeout.connect(self.start)

    def start(self):
        self.follow(_window(self.parent()))


class _FrameClock(FrameTimer):
    """同窗只唤醒一次。最后一个动画停止或销毁时立即停表。"""

    def __init__(self, owner):
        super().__init__(owner)
        self.users = 0


_ACTIVE_ANIM_COUNT = 0


def active_count() -> int:
    """当前正在运行的 FrameAnim 数量（供动态壁纸卡片缓存决定是否直通重绘）。"""
    return _ACTIVE_ANIM_COUNT


class _AnimHold:
    """FrameAnim 专用的高精度定时器计数守卫，保证停下或销毁时成对 release()。"""
    __slots__ = ("held", "clock", "connection")

    def __init__(self):
        self.held = False
        self.clock = None

    def acquire(self, clock, step):
        global _ACTIVE_ANIM_COUNT
        if self.clock is not clock:
            self.release()
            self.connection = clock.timeout.connect(step)
            self.clock = clock
            clock.users += 1
        clock.start()
        if not self.held:
            self.held = True
            _ACTIVE_ANIM_COUNT += 1
            try:
                anim.hold()
            except Exception:
                self.held = False
                _ACTIVE_ANIM_COUNT = max(0, _ACTIVE_ANIM_COUNT - 1)

    def release(self):
        global _ACTIVE_ANIM_COUNT
        clock, self.clock = self.clock, None
        if clock is not None and isValid(clock):
            QtCore.QObject.disconnect(self.connection)
            clock.users -= 1
            if not clock.users:
                clock.stop()
        if self.held:
            self.held = False
            _ACTIVE_ANIM_COUNT = max(0, _ACTIVE_ANIM_COUNT - 1)
            try:
                anim.release()
            except Exception:
                pass


class FrameAnim(QtCore.QObject):
    """按真实时间排帧的补间。用法同 QVariantAnimation 的子集。"""

    valueChanged = QtCore.Signal(object)
    finished = QtCore.Signal()

    def __init__(self, widget, *, smooth_long_frames=False):
        super().__init__(widget if isinstance(widget, QtCore.QObject) else None)
        self._w = widget
        self._smooth_long_frames = smooth_long_frames
        self._calc = QtCore.QVariantAnimation(self)     # 只借它算插值，从不 start()
        self._calc.valueChanged.connect(lambda v: self.valueChanged.emit(v))
        self._timer = None
        self._t0 = 0.0
        self._prec = _AnimHold()
        self.destroyed.connect(lambda *_, _p=self._prec: _p.release())

    # ---- 与 QVariantAnimation 同名的接口 ----
    def setDuration(self, ms):
        self._calc.setDuration(max(1, int(ms)))

    def duration(self):
        return int(self._calc.duration())

    def setEasingCurve(self, curve):
        self._calc.setEasingCurve(curve)

    def easingCurve(self):
        return self._calc.easingCurve()

    def setStartValue(self, value):
        self._calc.setStartValue(value)

    def startValue(self):
        return self._calc.startValue()

    def setEndValue(self, value):
        self._calc.setEndValue(value)

    def currentValue(self):
        return self._calc.currentValue()

    def setCurrentTime(self, ms):
        """跳到指定进度，播放中的下一帧从新位置继续。"""
        ms = max(0, min(int(ms), self.duration()))
        if self._prec.clock is not None:
            self._t0 = time.perf_counter() - ms / 1000.0
        self._advance(ms)

    def state(self):
        """Running / Stopped。调用方用它判断"动画还在跑"。"""
        if self._prec.clock is not None:
            return QtCore.QAbstractAnimation.Running
        return QtCore.QAbstractAnimation.Stopped

    def stop(self):
        """停下，但**保留当前值**：调用方常拿 currentValue() 当下一段的起点。"""
        self._prec.release()

    def start(self, _delete_policy=None):
        """开始。参数只为兼容旧的 `start(DeleteWhenStopped)` 调用，一律忽略。"""
        self._calc.setCurrentTime(0)
        owner = _window(self._w) or self
        clock = getattr(owner, "_frame_anim_clock", None)
        if clock is None or not isValid(clock):
            clock = owner._frame_anim_clock = _FrameClock(owner)
        self._timer = clock
        self._prec.acquire(clock, self._step)
        self._deferred_ms = 0
        self._t0 = time.perf_counter()

    # ---- 内部 ----
    def _step(self):
        elapsed = int((time.perf_counter() - self._t0) * 1000)
        # 窗口首次布局、字体栅格化可能挡住开头几帧。起步时只推进约两个
        # 刷新周期，避免 OutBack 等曲线第一帧就越过回弹峰值。抽屉全程保护。
        current = self._calc.currentTime()
        if (current < 32 or self._smooth_long_frames) and self._deferred_ms < 90:
            limit = max(16, 2 * self._timer.interval())
            excess = elapsed - current - limit
            if excess > 0:
                delay = min(excess, 90 - self._deferred_ms)
                self._deferred_ms += delay
                self._t0 += delay / 1000.0
                elapsed -= delay
        self._advance(min(elapsed, self.duration()))

    def _advance(self, ms):
        self._calc.setCurrentTime(ms)
        if ms < self.duration() or self._prec.clock is None:
            return
        self.stop()
        self.finished.emit()         # setCurrentTime 不会发 finished，自己发
