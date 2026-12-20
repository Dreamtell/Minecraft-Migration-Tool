# -*- coding: utf-8 -*-
"""按窗口标题截取窗口自身画面（被遮挡也能拿到）：python shot_ui.py <标题> <输出.png>

用 PrintWindow + PW_RENDERFULLCONTENT：ImageGrab 只能截屏幕上看得见的部分，
窗口被别的窗口压住时会截到别人，所以这里走 GDI。
"""
import ctypes
import sys
from ctypes import wintypes

from PIL import Image

TITLE = sys.argv[1] if len(sys.argv) > 1 else "模组跨版本迁移 · 演示"
OUT = sys.argv[2] if len(sys.argv) > 2 else "_demo_modmig/shot_ui.png"

ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

hwnd = user32.FindWindowW(None, TITLE)
if not hwnd:
    raise SystemExit("窗口没找到: " + TITLE)

rect = wintypes.RECT()
user32.GetWindowRect(hwnd, ctypes.byref(rect))
w, h = rect.right - rect.left, rect.bottom - rect.top

hdc = user32.GetWindowDC(hwnd)
mem = gdi32.CreateCompatibleDC(hdc)
bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
gdi32.SelectObject(mem, bmp)
ok = user32.PrintWindow(hwnd, mem, 2)          # PW_RENDERFULLCONTENT


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]


bi = BITMAPINFOHEADER()
bi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
bi.biWidth = w
bi.biHeight = -h
bi.biPlanes = 1
bi.biBitCount = 32
bi.biCompression = 0

buf = ctypes.create_string_buffer(w * h * 4)
gdi32.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bi), 0)
Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1).save(OUT)
print("PrintWindow=%d saved=%s size=(%d, %d)" % (ok, OUT, w, h))

gdi32.DeleteObject(bmp)
gdi32.DeleteDC(mem)
user32.ReleaseDC(hwnd, hdc)
