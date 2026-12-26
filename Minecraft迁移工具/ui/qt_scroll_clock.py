"""滚轮和补间用的按屏幕周期排帧的时钟，只在动画进行时唤醒 Qt 主线程。"""
import ctypes
import sys
import time

from PySide6 import QtCore

from utils import anim


def main_list_scrolling(window):
    """只有本窗口里会触发 QWidget 合成的滚动才需要给前景让帧。"""
    cards = getattr(window, "cards", None)
    if getattr(cards, "_sw_active", False):
        surface = getattr(cards, "surface", None)
        if surface is None or surface.widget.isHidden():
            return True
    return any(getattr(getattr(window, name, None), "_sw_active", False)
               for name in ("mod_text", "config_text", "extra_text", "log_text", "table"))


def _waitable_timer(parent):
    """让 Qt 监听自动复位的高精度计时器，无忙等，也不用 Python 帧线程。"""
    if sys.platform != "win32" or not hasattr(QtCore, "QWinEventNotifier"):
        return None
    from shiboken6 import VoidPtr

    kernel = ctypes.WinDLL("kernel32")
    create = kernel.CreateWaitableTimerExW
    create.restype = ctypes.c_void_p
    # CREATE_WAITABLE_TIMER_HIGH_RESOLUTION，SYNCHRONIZE | TIMER_MODIFY_STATE。
    handle = create(None, None, 0x2, 0x100002)
    if not handle:
        return None  # 旧系统不支持高精度标志
    ptr = ctypes.c_void_p(handle)
    try:
        # 显式传 VoidPtr 和 parent，避免绑定层把单个 QObject 参数当成 HANDLE。
        notifier = QtCore.QWinEventNotifier(VoidPtr(handle), parent)
        notifier.setEnabled(False)
        # QWinEventNotifier 不拥有句柄；先让它从事件循环注销，再关闭句柄。
        notifier.destroyed.connect(lambda *_: kernel.CloseHandle(ptr))
    except Exception:
        kernel.CloseHandle(ptr)
        raise
    return notifier, kernel, ptr


class DisplayClock(QtCore.QObject):
    """Windows 上普通精确定时器也可能变成约 15.6ms 一拍。失败时沿用 Qt。"""
    timeout = QtCore.Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self._qt = QtCore.QTimer(self)
        self._qt.setTimerType(QtCore.Qt.PreciseTimer)
        self._qt.timeout.connect(self.timeout.emit)
        self._deadline = 0
        try:
            self._native = _waitable_timer(self)
            if self._native:
                self._native[0].activated.connect(self._wake)
        except (AttributeError, ImportError, OSError, RuntimeError, TypeError, ValueError):
            self._native = None

    def isActive(self):
        return bool(self._deadline) or self._qt.isActive()

    def timerId(self):
        return self._native[2].value if self._deadline else self._qt.timerId()

    def interval(self):
        return self._qt.interval()

    def follow(self, window):
        """刷新率未变时保持原截止时刻；只查询顶层窗口。"""
        hz = anim.refresh_hz(window) or 60
        self._set_rate(min(hz, anim.FPS_CAP) if anim.FPS_CAP > 0 else hz)

    def _set_rate(self, hz):
        period = round(1_000_000_000 / hz)
        if self.isActive():
            if self._period == period:
                return
            self.stop()
        self._period = period
        self._qt.setInterval(max(1, round(1000 / hz)))
        if not self._native:
            self._qt.start()
            return
        self._deadline = time.perf_counter_ns() + self._period
        self._native[0].setEnabled(True)
        self._arm()

    def _arm(self):
        _, kernel, ptr = self._native
        # 负值为相对时间，单位 100ns；每次只排一帧，不积压过期通知。
        due = ctypes.c_int64(-max(1, (self._deadline - time.perf_counter_ns()) // 100))
        if not kernel.SetWaitableTimer(ptr, ctypes.byref(due), 0, None, None, False):
            self.stop()
            self._native = None
            self._qt.start()

    def _wake(self):
        if not self._deadline:
            return
        now = time.perf_counter_ns()
        # 快速停下再起滚时，上一轮已入队的通知可能晚到。不要提前消耗新一轮首帧。
        if self._deadline - now > self._period // 2:
            self._arm()
            return
        # 周期以原来的目标时刻为准，避免 144/165/240 Hz 整毫秒取整和回调耗时累积。
        # 如果渲染落后，不连续追赶旧帧；实际位移仍由 tick_scroll 按时间推进。
        self._deadline = max(self._deadline + self._period, now + self._period // 4)
        self._arm()
        self.timeout.emit()

    def stop(self):
        if self._deadline:
            self._deadline = 0
            notifier, kernel, ptr = self._native
            notifier.setEnabled(False)
            kernel.CancelWaitableTimer(ptr)
        self._qt.stop()


class ScrollClock(DisplayClock):
    """单独标识滚轮时钟，供装饰动画判断是否需要让路。"""

    def start(self, hz):
        self._set_rate(hz)
