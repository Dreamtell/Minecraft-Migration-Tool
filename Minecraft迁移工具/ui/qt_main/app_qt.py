# ui/qt_main/app_qt.py
"""Qt 主界面的正式启动入口(app.py 在 main_window_backend == "qt" 时调这里)。

和 Tk 版 app.main() 的分工对应:
  - 单实例:app.py 已经持锁，QWinEventNotifier 等待同一用户的唤起请求（见 tray.py）
  - 语言:首次启动(配置里没有 language 键)用 Qt 小窗问一次,再 i18n.install_qt()
    (⚠ 不能用 set_language/install:那两个会往进程里装 Tk 控件钩子)
  - 闪屏:复用 ui/splash_qt 的独立进程闪屏(launch → wait_ready → close)
  - 托盘:QSystemTrayIcon(ui/qt_main/tray.py),不依赖 pywin32
  - 通知:winotify(和 Tk 版同一个 app_id),装不上就退回托盘气泡

⚠ 这个进程里**绝不 import tkinter 界面模块**:Tk 和 Qt 共享主线程就是 HANDOFF.md
  里那个 GIL 致命错误的根源。app.py 走到这里之前只 import 了 tkinter 模块本身
  (没建 Tk()),不会起 Tcl 解释器,不冲突。
"""
import sys
from pathlib import Path

from utils import fx

_QT_DIR = Path(__file__).resolve().parent.parent.parent / "_qt"
if _QT_DIR.is_dir() and str(_QT_DIR) not in sys.path:
    sys.path.insert(0, str(_QT_DIR))

# 闪屏最短时长：真实定义在 boot_splash（两个入口共用），这里只留个别名，
# 老的引用（和排查脚本）还能拿到。
from ui.qt_main.boot_splash import SPLASH_MIN_SEC  # noqa: E402,F401


def qt_available():
    """只探测不 import(和 mw_qt._qt_available 同一个原则)。"""
    try:
        import importlib.util
        return importlib.util.find_spec("PySide6") is not None
    except Exception:
        return False


def _send_toast(title, msg):
    try:
        from winotify import Notification, audio
        t = Notification(app_id="迁移工坊", title=title, msg=msg, duration="short")
        t.set_audio(audio.Default, loop=False)
        t.show()
        return True
    except Exception:
        return False


def _ask_language_qt(QtWidgets, icon_path):
    """首次启动选语言(Qt 版的 ui/lang_picker.ask_language)。返回 "zh" / "en"。"""
    from PySide6 import QtGui
    dlg = QtWidgets.QDialog()
    dlg.setWindowTitle("Language / 语言")
    if icon_path:
        dlg.setWindowIcon(QtGui.QIcon(icon_path))
    v = QtWidgets.QVBoxLayout(dlg)
    v.addWidget(QtWidgets.QLabel("请选择界面语言 / Choose your language"))
    row = QtWidgets.QHBoxLayout()
    pick = {"v": "zh"}
    for text, code in (("中文", "zh"), ("English", "en")):
        b = QtWidgets.QPushButton(text)
        b.setMinimumHeight(36)
        b.clicked.connect(lambda _=False, c=code: (pick.__setitem__("v", c), dlg.accept()))
        row.addWidget(b)
    v.addLayout(row)
    dlg.exec()
    return pick["v"]


def run(icon_path=None, *, instance=None, restart_app=None):
    """建 QApplication + 主窗口 + 托盘,跑事件循环。返回退出码。"""
    from PySide6 import QtWidgets, QtGui
    from utils.config import load_raw_config, save_raw_config
    from utils import i18n

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
    # 与大视图 ensure_app 一致，避免第一次换肤才切换样式、重新初始化整窗控件。
    if app.style().objectName().lower() != "fusion":
        app.setStyle("Fusion")
    from ui.qt_main import fonts          # 字体分层：全局基准 9pt，具体控件按角色覆写
    fonts.install(app)
    from ui import qt_motion
    qt_motion.install(app)
    if icon_path:
        app.setWindowIcon(QtGui.QIcon(icon_path))

    from ui.qt_main.tray import QtTray, watch_show_requests

    # 首次启动先问语言 —— 必须在 install() 和界面模块 import 之前
    if "language" not in load_raw_config():
        try:
            lang = _ask_language_qt(QtWidgets, icon_path)
        except Exception:
            lang = "zh"
        try:
            i18n.set_language_qt(lang)          # 不走 install()(那是 Tk 钩子)
            save_raw_config({"language": lang})
        except Exception:
            pass
    i18n.install_qt()

    cfg = fx.from_config(load_raw_config())
    try:                                  # 特效强度：闪屏/吐司/浮标都读这份缓存
        fx.bootstrap(cfg)
    except Exception:
        pass
    try:                                  # 平滑滚动速度档位：启动时读一次，设置里改了会立刻生效
        from ui.qt_big_view import _SmoothWheel
        _SmoothWheel.set_speed(cfg.get("scroll_speed", 3))
    except Exception:
        pass

    # 闪屏(独立进程,失败就不显示,别挡启动)。时序与预览入口共用一份:
    # 拉起子进程 → 建主窗口 → 补足最短时长 → 收闪屏 → 显示主窗口
    from ui.qt_main import boot_splash
    splash, splash_t0 = boot_splash.start()

    from ui.qt_main.window import QtMainWindow
    win = QtMainWindow()
    # 设置页切语言后要能调它（设置窗按名字找 restart_app）；
    # 测试里直接建 QtMainWindow 不走这里，拿不到就退回"请手动重启"。
    win.restart_app = restart_app

    # 主窗口背景图:铺在 central widget 最底下。卡片(look.SectionFrame)只画边线、
    # 不填底色,所以图会从卡片内部透出来,而日志框/输入框各自不透明、可读性不受影响。
    from ui.qt_main import backdrop as _backdrop
    _backdrop.install(win)

    # 托盘:关窗不再退出,由 close_action 决定;没有系统托盘就退回"关窗即退出"
    tray = None
    if QtTray.available():
        try:
            tray = QtTray(icon_path, parent=win)
            tray.show()
            win.attach_tray(tray, notify_cb=lambda t, m: _send_toast(t, m) or tray.notify(t, m))
        except Exception:
            tray = None
    if tray is not None:
        app.setQuitOnLastWindowClosed(False)   # 收进托盘时窗口全隐藏,进程得活着
    else:
        app.setQuitOnLastWindowClosed(True)

    # 凑够闪屏最短时长,再收闪屏、显示主窗口
    boot_splash.finish(splash, splash_t0, window=win)
    win.show()
    win.raise_()
    win.activateWindow()

    # 事件在拿锁前就已创建，闪屏期间的二次启动也能在主窗就绪后送达。
    watcher = watch_show_requests(instance, win) if instance is not None else None
    if watcher is not None:
        win.shutdown_started.connect(instance.begin_shutdown)
        # 无托盘时关闭最后一个窗口也能直接结束事件循环。
        app.aboutToQuit.connect(instance.begin_shutdown)
    try:
        code = app.exec()
    finally:
        if watcher is not None:
            win.shutdown_started.disconnect(instance.begin_shutdown)
            app.aboutToQuit.disconnect(instance.begin_shutdown)
            watcher.setEnabled(False)
        if tray is not None:
            tray.hide()
    return code
