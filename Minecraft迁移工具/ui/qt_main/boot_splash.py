# -*- coding: utf-8 -*-
"""启动闪屏：正式入口（app_qt.run）和预览入口（python -m ui.qt_main）共用一份。

闪屏是**独立进程**（ui/splash_qt.py），主线程再忙它也照样满帧，所以两边
的顺序完全一致：

    拉起子进程 → 建主窗口（这段时间被闪屏盖住）→ 补足最短时长 → 收闪屏 → 显示主窗口

为什么抽出来：预览入口以前整段都没有，从 `python -m ui.qt_main` 起来的 Qt
窗口永远看不到启动动画（用户报的「Qt版启动动画没了」就是这么来的）。
以后加新的 Qt 入口，只要 start()/finish() 成对调用就自动有了。
"""
import time

# 闪屏最短显示时长（秒）。主窗口构建只要 ~0.7s，不兜底的话立方体刚起转就
# 淡出了；超过这个时间就立刻淡出，不会平白拖慢启动。（与 app.py 的
# SPLASH_MIN_SEC 保持一致）
SPLASH_MIN_SEC = 1.5


def start():
    """拉起闪屏子进程并等它 READY。返回 (句柄或 None, 起始时间)。

    起始时间在**尝试之前**取，所以即使子进程起得慢、构建又快，也不会把
    "拉起子进程那 0.4s" 白白算成用户等待。关掉启动动画、或拿不到 PySide6
    时返回 None —— 调用方照常往下走，finish() 是空操作。
    """
    t0 = time.perf_counter()
    try:
        from utils.config import load_raw_config
        from utils import fx
        cfg = fx.from_config(load_raw_config())
        if not bool(cfg.get("splash", True)):
            return None, t0
        from ui import splash_qt
        return splash_qt.wait_ready(splash_qt.launch()), t0
    except Exception:
        return None, t0


def finish(handle, t0, min_sec=SPLASH_MIN_SEC, *, window=None):
    """补足最短显示时长，然后让闪屏播收起动画。没有句柄时什么都不做。

    只发 close、不等子进程退出：收起动画在子进程里播，主窗口紧接着就显示
    出来，两边的淡入淡出正好叠在一起。
    """
    if handle is None:
        return
    deadline = t0 + min_sec
    # 只借用闪屏本来就要等的时间。隐藏绘制让 Qt 先完成字体栅格化、
    # 布局和按钮缓存，不显示主窗，也不提前派发输入和后台任务。
    if window is not None and deadline - time.perf_counter() >= 0.12:
        try:
            window.grab()
            if deadline - time.perf_counter() >= 0.04:
                window.tabs.pages.prewarm_before_show()
        except (AttributeError, MemoryError, RuntimeError):
            pass  # 离屏绘制不可用时由首次显示正常排版。
    try:
        remain = deadline - time.perf_counter()
        if remain > 0:
            time.sleep(remain)
    except Exception:
        pass
    try:
        handle.close()
    except Exception:
        pass
