# ui/qt_main/tray.py
"""Qt 版托盘 + 第二实例唤起。

为什么不复用 ui/tray.py(pywin32):那套是为 Tk 主线程设计的(消息靠 Tk 的 after
泵抽),而 Qt 主窗口有自己的事件循环 —— QSystemTrayIcon 直接挂在上面,不需要
任何轮询,也不依赖 pywin32。

第二次启动由 app.py 通知原进程。Qt 直接监听同一用户的 Windows 事件。
"""
import sys
from pathlib import Path

_QT_DIR = Path(__file__).resolve().parent.parent.parent / "_qt"
if _QT_DIR.is_dir() and str(_QT_DIR) not in sys.path:
    sys.path.insert(0, str(_QT_DIR))

from PySide6 import QtWidgets, QtCore, QtGui  # noqa: E402

from utils.i18n import tr  # noqa: E402


def watch_show_requests(instance, window):
    """让 Qt 在界面线程处理唤起，不需要轮询，也不依赖托盘可用。"""
    from shiboken6 import VoidPtr

    # PySide6 的 HANDLE 绑定需要 VoidPtr，直接传 Python int 会抛 ValueError。
    watcher = QtCore.QWinEventNotifier(VoidPtr(instance.event), window)
    watcher.activated.connect(window.show_from_tray)
    return watcher


class QtTray(QtCore.QObject):
    """托盘图标。菜单:打开主界面 / 关闭窗口时收进托盘(勾选) / 退出。

    信号:
      open_requested   —— 左键单击或菜单「打开主界面」
      exit_requested   —— 菜单「退出」(是否真退由主窗口判断任务状态)
      close_to_tray_toggled(bool) —— 勾选状态变化
    """

    open_requested = QtCore.Signal()
    exit_requested = QtCore.Signal()
    close_to_tray_toggled = QtCore.Signal(bool)

    def __init__(self, icon_path=None, parent=None):
        super().__init__(parent)
        icon = QtGui.QIcon(icon_path) if icon_path else QtGui.QIcon()
        if icon.isNull():
            # 先从应用图标取(启动时设的就是 1.ico),再不成就自己再找一遍文件;
            # 都没有才退系统图标 —— 原来直接退 SP_ComputerIcon,托盘里会变成一台"电脑"
            app = QtWidgets.QApplication.instance()
            if app is not None:
                icon = app.windowIcon()
        if icon.isNull():
            try:
                from ui.qt_main.winstyle import icon_path as _icon_path
                _p = _icon_path()
                if _p:
                    icon = QtGui.QIcon(_p)
            except Exception:
                pass
        if icon.isNull():
            icon = QtWidgets.QApplication.style().standardIcon(
                QtWidgets.QStyle.SP_ComputerIcon)
        self.tray = QtWidgets.QSystemTrayIcon(icon, self)

        menu = QtWidgets.QMenu()
        self.act_open = menu.addAction("")
        self.act_open.triggered.connect(self.open_requested.emit)
        self.act_close_to_tray = menu.addAction("")
        self.act_close_to_tray.setCheckable(True)
        self.act_close_to_tray.toggled.connect(self.close_to_tray_toggled.emit)
        menu.addSeparator()
        self.act_exit = menu.addAction("")
        self.act_exit.triggered.connect(self.exit_requested.emit)
        self._menu = menu               # 持有引用,防止被回收
        self.refresh_language()
        self._sync_menu_theme()
        menu.aboutToShow.connect(self._sync_menu_theme)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_activated)

    def refresh_language(self, hidden=False):
        """保留原来的动作、勾选状态及信号连接。"""
        self.act_open.setText(tr("打开主界面"))
        self.act_close_to_tray.setText(tr("关闭窗口时收进托盘"))
        self.act_exit.setText(tr("退出"))
        self.set_tooltip(tr("Minecraft 整合包迁移工具(后台运行中,点这里打开)") if hidden
                         else tr("Minecraft 整合包迁移工具"))

    def _sync_menu_theme(self):
        # 托盘菜单是独立弹窗，主窗口隐藏后仍须跟随最近一次换色。
        from ui.qt_main import look
        theme = getattr(self.parent(), "theme", None)
        if theme and self._menu.styleSheet() != look.menu_qss(theme):
            look.style_menu(self._menu, theme)

    @staticmethod
    def available():
        return QtWidgets.QSystemTrayIcon.isSystemTrayAvailable()

    def show(self):
        self.tray.show()

    def hide(self):
        self.tray.hide()

    def set_close_to_tray(self, on):
        """同步勾选状态(不触发 toggled 回环)。"""
        self.act_close_to_tray.blockSignals(True)
        self.act_close_to_tray.setChecked(bool(on))
        self.act_close_to_tray.blockSignals(False)

    def set_tooltip(self, text):
        self.tray.setToolTip(text)

    def notify(self, title, msg, ms=4000):
        """托盘气泡通知(Windows 上走系统通知)。"""
        try:
            self.tray.showMessage(title, msg, QtWidgets.QSystemTrayIcon.Information, ms)
        except Exception:
            pass

    def _on_activated(self, reason):
        if reason in (QtWidgets.QSystemTrayIcon.Trigger,
                      QtWidgets.QSystemTrayIcon.DoubleClick):
            self.open_requested.emit()
