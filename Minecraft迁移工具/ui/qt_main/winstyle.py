"""Qt 窗口与托盘复用轻量的图标定位、DWM 标题栏和原生圆角设置。"""
import sys

from utils import helpers
from utils.helpers import get_icon_path as icon_path


def style_window_hwnd(hwnd, dark=False, round_corners=True):
    if sys.platform != "win32":
        return False
    return helpers.style_window_hwnd(hwnd, dark, round_corners)
