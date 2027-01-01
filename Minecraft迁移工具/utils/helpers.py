"""清单增量、错误跟踪和 Windows 原生窗口工具。导入时不加载界面库。"""
import sys
import time
from pathlib import Path

from utils import i18n


def text_delta(旧, 新):
    """两串清单条目之间的"新增 / 删除"（多重集口径，重复条目也算得对）。

    用途：放大查看把清单改动写回主界面时**只写变化** —— 主界面在放大查看开着的时候
    被编辑过，整份覆盖会把那些编辑盖回去（用户报过）。只发增删、由主界面应用到
    当前文本上，用户另外敲的行就不受影响。

    返回 (新增, 删除)，两个列表都保持各自原来的顺序。
    """
    try:
        from collections import Counter
    except Exception:                                   # pragma: no cover
        return list(新), list(旧)
    旧计, 新计 = Counter(旧), Counter(新)
    新增 = []
    剩余 = dict(旧计)
    for x in 新:
        if 剩余.get(x, 0) > 0:
            剩余[x] -= 1
        else:
            新增.append(x)
    删除 = []
    剩余 = dict(新计)
    for x in 旧:
        if 剩余.get(x, 0) > 0:
            剩余[x] -= 1
        else:
            删除.append(x)
    return 新增, 删除


def _click_log_path():
    try:
        from utils.config import CONFIG_FILE
        return CONFIG_FILE.parent / ".minecraft_migrate_clicks.log"
    except Exception:
        return None


def trace_line(msg):
    """往日志里补一行（记录详情窗有没有真的弹出来之类）。"""
    p = _click_log_path()
    if p is None:
        return
    try:
        # 轨迹日志（~/.minecraft_migrate_clicks.log）同样是用户报障时会发过来的东西，
        # 而且异常栈经常把请求细节一起带出来 —— 先脱敏再落盘。
        from utils import secrets
        msg = secrets.redact(msg)
    except Exception:
        pass
    try:
        with open(p, "a", encoding="utf-8") as f:
            f.write("%s | %s\n" % (time.strftime("%H:%M:%S"), msg))
    except Exception:
        pass


def trace_exc(where="", exc=None):
    """把回调里吞掉的异常写进日志（PySide6 只把它打到 stderr，界面看着就是"没反应"）。

    三种调法都接得住（仓库里三种都有）：
      · trace_exc("位置", e)           —— 标准用法
      · trace_exc()                     —— 在 except 块里裸调：取当前正在处理的异常
        （以前签名是必填两参，这样调会在 except 里再抛 TypeError，把本该吞掉的异常
        变成崩溃）
      · trace_exc("位置", "说明文字")   —— 第二参不是异常：当说明拼进位置，异常仍取当前的
        （以前会因为字符串没有 __traceback__ 被静默吞掉，什么都没记）
    """
    try:
        import sys as _sys
        import traceback
        if not isinstance(exc, BaseException):
            if exc is not None:
                where = ("%s/%s" % (where, exc)) if where else str(exc)
            exc = _sys.exc_info()[1]
        if exc is None:
            trace_line(i18n.trp("!! {0} 抛异常: {1}", where or "?", "(无异常对象)"))
            return
        trace_line(i18n.trp("!! {0} 抛异常: {1}", where or "?", "".join(
            traceback.format_exception(type(exc), exc, exc.__traceback__))[-600:]))
    except Exception:
        pass


def get_icon_path():
    """依次在打包资源、产品目录及当前目录中查找图标。"""
    try:
        base = getattr(sys, "_MEIPASS", None)
        cands = ([Path(base) / "1.ico"] if base else []) + [
            Path(__file__).resolve().parent.parent / "1.ico",
            Path.cwd() / "1.ico"]
        for p in cands:
            if p.exists():
                return str(p)
    except Exception:
        pass
    return None


def style_window_hwnd(hwnd, dark=False, round_corners=True):
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        dwm = ctypes.windll.dwmapi
        h = ctypes.c_void_p(int(hwnd))

        def _set(attr, value):
            v = ctypes.c_int(value)
            dwm.DwmSetWindowAttribute(h, ctypes.c_uint(attr), ctypes.byref(v),
                                      ctypes.sizeof(v))

        # 只把 immersive dark 设回 0 不会恢复浅色标题栏(DWM 对第一次的 dark 有粘性),
        # 所以标题栏底色 / 字色要显式再写一遍
        _set(20, 1 if dark else 0)                     # DWMWA_USE_IMMERSIVE_DARK_MODE
        if dark:
            r = g = b = 0x20
            tr = tg = tb = 0xff
        else:
            r = g = b = 0xf0
            tr = tg = tb = 0x00
        _set(35, r | (g << 8) | (b << 16))             # DWMWA_CAPTION_COLOR(0x00BBGGRR)
        _set(36, tr | (tg << 8) | (tb << 16))          # DWMWA_TEXT_COLOR
        if round_corners:
            _set(33, 2)                                # DWMWA_WINDOW_CORNER_PREFERENCE=圆角
        return True
    except Exception:
        return False
