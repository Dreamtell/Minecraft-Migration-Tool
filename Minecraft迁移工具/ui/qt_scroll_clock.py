"""滚轮用的按屏幕周期排帧的时钟，只在动画进行时唤醒 Qt 主线程。"""
import ctypes
import sys
import time

from PySide6 import QtCore


def main_list_scrolling(window):
    """只让本窗口的空闲动效让路，不能根据全进程的滚动状态判断。"""
    return any(getattr(getattr(window, name, None), "_sw_active", False)
               for name in ("mod_text", "config_text", "extra_text", "log_text"))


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


class ScrollClock(QtCore.QObject):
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

    def start(self, hz):
        if self.isActive():
            return
        self._period = round(1_000_000_000 / hz)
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
