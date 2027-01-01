# utils/dpi.py
"""建窗前声明 Windows 高 DPI 感知。px() 供需要物理像素的控件使用。

窗口布局使用 Qt 逻辑像素；MCTOOL_UI_SCALE 只覆盖这里的设计稿换算。
"""

import ctypes
import os


def enable_awareness():
    """声明进程 DPI 感知。必须在任何窗口创建之前调用；重复调用无害。"""
    try:
        # Win10 1703+：per-monitor v2
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return "per-monitor-v2"
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)      # PROCESS_PER_MONITOR_DPI_AWARE
        return "per-monitor"
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()           # Vista+：系统级
        return "system"
    except Exception:
        pass
    return "none"


# 设计稿的主窗口尺寸
DESIGN_W, DESIGN_H = 1000, 1080


def _detect_scale():
    """UI 缩放 = min(系统 DPI 比例, 屏幕能放下设计稿的比例)。

    只按 DPI 取 1.5 的话，1080*1.5=1620 比 1600 高的屏幕还大，直接缩放会截断，
    宽高比就变了（内容是「被压扁」的观感）。所以这里用**单一系数**同时
    满足 DPI 和屏幕尺寸 —— 等比缩放，绝不各轴单独截断。
    """
    try:
        forced = float(os.environ.get("MCTOOL_UI_SCALE", "0"))
        if forced > 0:
            return forced
    except Exception:
        pass

    scale = 1.0
    try:
        hdc = ctypes.windll.user32.GetDC(0)
        dpi = ctypes.windll.gdi32.GetDeviceCaps(hdc, 88)    # LOGPIXELSX
        ctypes.windll.user32.ReleaseDC(0, hdc)
        if dpi and dpi > 0:
            scale = max(1.0, dpi / 96.0)
    except Exception:
        pass

    try:
        sw = ctypes.windll.user32.GetSystemMetrics(0)       # SM_CXSCREEN
        sh = ctypes.windll.user32.GetSystemMetrics(1)       # SM_CYSCREEN
        if sw > 0 and sh > 0:
            # 留出标题栏 / 任务栏 / 一点边距
            fit = min((sw - 40) / DESIGN_W, (sh - 90) / DESIGN_H)
            scale = min(scale, fit)
    except Exception:
        pass

    # 向下取到 2 位小数，避免出现 1.4067 这种让像素尺寸出小数的值
    return max(1.0, int(scale * 100) / 100.0)


# 导入即生效：必须先声明感知，再算缩放（顺序反了 DPI 读到的就是虚拟化后的 96）
DPI_MODE = enable_awareness()
UI_SCALE = _detect_scale()


def px(value):
    """把设计稿里的像素值换算成当前缩放下的像素值（至少 1）。"""
    try:
        return max(1, int(round(float(value) * UI_SCALE)))
    except Exception:
        return int(value)
