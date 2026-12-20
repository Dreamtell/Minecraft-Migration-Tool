"""主窗口与独立 Qt 宿主共用的调色板。换色不修改进程的启动选项。"""
from PySide6 import QtGui


def apply_palette(app, theme):
    role = QtGui.QPalette
    current = app.palette()
    palette = QtGui.QPalette(current)
    fg = theme.get("fg", "#eeeeee")
    for key, color in (
        (role.Window, theme.get("bg", "#202020")),
        (role.WindowText, fg),
        (role.Base, theme.get("entry_bg", "#2a2a2a")),
        (role.Text, fg),
        (role.Button, theme.get("ttk_bg", "#333333")),
        (role.ButtonText, fg),
        (role.Highlight, theme.get("card_sel_bar", "#2f7fd1")),
        (role.HighlightedText, "#ffffff"),
    ):
        palette.setColor(key, QtGui.QColor(color))
    if palette != current:
        app.setPalette(palette)
