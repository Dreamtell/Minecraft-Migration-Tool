# utils/anim.py
"""Qt 动画共用的显示器刷新率和 Windows 高精度计时器。

动画启动时 hold()，停止时 release()。按窗口所在屏幕的刷新率排帧，
实际位移按经过时间算；取不到窗口刷新率时先查主屏，再退回 60 Hz。
"""
import ctypes
from ctypes import wintypes

FPS_CAP = 0            # 0 = 不限制帧率上限，完全跟随显示器真实刷新率（240/360/480/500Hz+ 均直接拉满）
_MS_MIN = 1            # 最低 1ms，不人为锁死在 240Hz (4ms)
_MS_MAX = 33           # 30Hz 屏也不给比 33ms 更慢的
_DEFAULT_HZ = 60

_hz_cache = {}         # 设备名 -> Hz（同一块屏只查一次）
_hz_error = False
_hr_holders = 0        # 定时器精度的引用计数


# ---------------------------------------------------------------- 定时器精度
def hold():
    """声明"接下来要跑高帧率动画"：把系统定时器精度提到 1ms（引用计数）。"""
    global _hr_holders
    _hr_holders += 1
    if _hr_holders == 1:
        try:
            ctypes.windll.winmm.timeBeginPeriod(1)
        except Exception:
            pass


def release():
    """结束一次 hold()。计数回零才真的还回去。多还不会把计数搞成负数。"""
    global _hr_holders
    if _hr_holders <= 0:
        return
    _hr_holders -= 1
    if _hr_holders == 0:
        try:
            ctypes.windll.winmm.timeEndPeriod(1)
        except Exception:
            pass


def holding():
    """当前是否占着高精度定时器（诊断/自检用）。"""
    return _hr_holders > 0


# ---------------------------------------------------------------- 刷新率
def _primary_hz():
    try:
        gdi = ctypes.windll.gdi32
        user = ctypes.windll.user32
        hdc = user.GetDC(0)
        if not hdc:
            return 0
        try:
            return int(gdi.GetDeviceCaps(hdc, 116))     # VERTREFRESH
        finally:
            user.ReleaseDC(0, hdc)
    except Exception:
        return 0


def _device_hz(device):
    """按 \\\\.\\DISPLAYn 取刷新率（EnumDisplaySettingsW 的 dmDisplayFrequency）。"""
    class DEVMODEW(ctypes.Structure):
        _fields_ = [
            ("dmDeviceName", wintypes.WCHAR * 32),
            ("dmSpecVersion", wintypes.WORD), ("dmDriverVersion", wintypes.WORD),
            ("dmSize", wintypes.WORD), ("dmDriverExtra", wintypes.WORD),
            ("dmFields", wintypes.DWORD),
            ("dmPositionX", ctypes.c_long), ("dmPositionY", ctypes.c_long),
            ("dmDisplayOrientation", wintypes.DWORD), ("dmDisplayFixedOutput", wintypes.DWORD),
            ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short),
            ("dmYResolution", ctypes.c_short), ("dmTTOption", ctypes.c_short),
            ("dmCollate", ctypes.c_short), ("dmFormName", wintypes.WCHAR * 32),
            ("dmLogPixels", wintypes.WORD), ("dmBitsPerPel", wintypes.DWORD),
            ("dmPelsWidth", wintypes.DWORD), ("dmPelsHeight", wintypes.DWORD),
            ("dmDisplayFlags", wintypes.DWORD), ("dmDisplayFrequency", wintypes.DWORD),
            ("dmICMMethod", wintypes.DWORD), ("dmICMIntent", wintypes.DWORD),
            ("dmMediaType", wintypes.DWORD), ("dmDitherType", wintypes.DWORD),
            ("dmReserved1", wintypes.DWORD), ("dmReserved2", wintypes.DWORD),
            ("dmPanningWidth", wintypes.DWORD), ("dmPanningHeight", wintypes.DWORD),
        ]
    dm = DEVMODEW()
    dm.dmSize = ctypes.sizeof(DEVMODEW)
    ENUM_CURRENT_SETTINGS = -1
    if ctypes.windll.user32.EnumDisplaySettingsW(device, ENUM_CURRENT_SETTINGS, ctypes.byref(dm)):
        return int(dm.dmDisplayFrequency)
    return 0


def _hwnd_of(win):
    """接受 Qt 窗口或裸 HWND；无有效句柄时由调用方退回主屏。"""
    if isinstance(win, int):
        return win
    try:
        return int(win.winId())
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return 0


def _monitor_device(win):
    """窗口所在那块屏的设备名（\\\\.\\DISPLAYn）。拿不到返回 None。"""
    try:
        user = ctypes.windll.user32
        user.GetParent.restype = ctypes.c_void_p
        user.GetParent.argtypes = [ctypes.c_void_p]
        user.MonitorFromWindow.restype = ctypes.c_void_p
        user.MonitorFromWindow.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        hwnd = _hwnd_of(win)
        if not hwnd:
            return None
        hwnd = int(user.GetParent(ctypes.c_void_p(hwnd)) or hwnd)   # 顶层 hwnd
        MONITOR_DEFAULTTONEAREST = 2
        hmon = user.MonitorFromWindow(ctypes.c_void_p(hwnd), MONITOR_DEFAULTTONEAREST)
        if not hmon:
            return None

        class MONITORINFOEXW(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD),
                        ("szDevice", wintypes.WCHAR * 32)]

        mi = MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if user.GetMonitorInfoW(ctypes.c_void_p(hmon), ctypes.byref(mi)):
            return mi.szDevice or None
    except Exception:
        pass
    return None


def refresh_hz(win=None):
    """窗口所在显示器的刷新率；查不到按主屏，再不行 60。"""
    global _hz_error
    # Qt 可直接报告窗口当前的屏幕，换屏和系统变频后也不受设备名缓存影响。
    # 不导入 Qt，不要求创建原生子窗口。裸 HWND 仍按原路径查询。
    screen = getattr(win, "screen", None)
    if callable(screen):
        try:
            hz = float(screen().refreshRate())
            if 24 <= hz <= 1000:
                return hz
        except (AttributeError, RuntimeError, TypeError, ValueError):
            pass
    device = _monitor_device(win) if win is not None and not _hz_error else None
    if device is not None:
        hz = _hz_cache.get(device)
        if hz:
            return hz
        try:
            hz = _device_hz(device)
        except Exception:
            hz = 0
            _hz_error = True
        if hz >= 24:
            _hz_cache[device] = hz
            return hz
    hz = _hz_cache.get("")
    if hz:
        return hz
    hz = _primary_hz() or _DEFAULT_HZ
    if hz < 24:
        hz = _DEFAULT_HZ
    _hz_cache[""] = hz
    return hz


def frame_ms(win=None):
    """一帧隔多久（毫秒）。跟随显示器真实刷新率，不限制上限（FPS_CAP > 0 时才封顶）。"""
    hz = refresh_hz(win) or _DEFAULT_HZ
    if FPS_CAP and FPS_CAP > 0:
        hz = min(hz, FPS_CAP)
    ms = int(round(1000.0 / float(max(1, hz))))
    return max(_MS_MIN, min(_MS_MAX, ms))
