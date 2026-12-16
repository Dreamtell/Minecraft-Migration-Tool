"""Qt 强调色。保存原始色值，按当前深浅主题派生控件颜色。"""
import re

from PySide6 import QtCore, QtGui, QtWidgets

from ui.qt_main.dialog_style import set_button_kind
from utils.i18n import language, tr


def normalize(value):
    if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        return value.lower()
    return ""


def _mix(a, b, amount):
    left = QtGui.QColor(a).getRgb()[:3]
    right = QtGui.QColor(b).getRgb()[:3]
    return QtGui.QColor(*(round(x + (y - x) * amount) for x, y in zip(left, right))).name()


def _luminance(color):
    def linear(channel):
        return channel / 12.92 if channel <= .04045 else ((channel + .055) / 1.055) ** 2.4

    r, g, b = QtGui.QColor(color).getRgbF()[:3]
    return .2126 * linear(r) + .7152 * linear(g) + .0722 * linear(b)


def _ink(color):
    return "#000000" if _luminance(color) > .179 else "#ffffff"


def _contrast(a, b):
    low, high = sorted((_luminance(a), _luminance(b)))
    return (high + .05) / (low + .05)


def palette(base, value):
    raw = normalize(value)
    if not raw:
        return base
    bg, fg = base["entry_bg"], base["fg"]
    # 极浅或极深的自选色在同色背景上需要加深或提亮。
    for step in range(21):
        bar = _mix(raw, fg, step / 20)
        if _contrast(bar, bg) >= 3:
            break
    ink = _ink(bar)
    away = "#ffffff" if ink == "#000000" else "#000000"
    tint = _mix(bg, bar, .20)
    return dict(base, theme_accent=raw, accent_ink=ink, card_sel_bar=bar,
                accent_gradient=(bar, _mix(bar, away, .12)),
                accent_hover=(_mix(bar, away, .16), _mix(bar, away, .28)),
                switch_on=bar, card_sel_bg=tint, card_sel_fg=fg,
                accent_bg=tint, highlight_bg=tint, ttk_select_bg=tint,
                ttk_select_fg=fg, text_sel_bg=_mix(bg, bar, .32),
                text_sel_fg=fg, tab_num_sel_fg=ink)


class AccentPicker(QtWidgets.QWidget):
    changed = QtCore.Signal(str)
    COLORS = ("#367be8", "#8056de", "#db4383", "#e85c37", "#da941b", "#25975e", "#008d9c")

    def __init__(self, value, theme):
        super().__init__()
        self._theme = theme
        self._value = normalize(value)
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.swatches = {}
        for color in self.COLORS:
            button = QtWidgets.QToolButton()
            button.setFixedSize(26, 26)
            button.setCursor(QtCore.Qt.PointingHandCursor)
            button.setAccessibleName(color)
            button.setToolTip(color)
            button.clicked.connect(lambda checked=False, c=color: self.choose(c))
            self.swatches[color] = button
            layout.addWidget(button)
        self.custom = QtWidgets.QPushButton()
        self.custom.setAccessibleName(tr("选择主题色"))
        self.custom.setToolTip(tr("选择主题色"))
        self.custom.clicked.connect(self._pick)
        self.reset = QtWidgets.QPushButton(tr("恢复默认"))
        self.reset.clicked.connect(lambda: self.choose(""))
        for button in (self.custom, self.reset):
            set_button_kind(button, "neutral")
            layout.addWidget(button)
        self.set_theme(theme)

    def value(self):
        return self._value

    def choose(self, value):
        value = normalize(value)
        if value != self._value:
            self._value = value
            self.set_theme(self._theme)
            self.changed.emit(value)

    def set_theme(self, theme):
        self._theme = theme
        self.custom.setText(self._value.upper() or tr("自定义…"))
        if self._value:
            ink = _ink(self._value)
            self.custom.setStyleSheet(
                f"QPushButton {{background:{self._value}; color:{ink};"
                "border:1px solid transparent; border-radius:8px; padding:0 9px;"
                "min-height:28px;max-height:28px;}"
                f"QPushButton:hover,QPushButton:focus {{border-color:{ink};}}")
        else:
            self.custom.setStyleSheet("")
        self.reset.setEnabled(bool(self._value))
        for color, button in self.swatches.items():
            selected = self._value == color
            button.setText("✓" if selected else "")
            ink = _ink(color)
            button.setStyleSheet(
                f"QToolButton {{background:{color}; color:{ink}; font-weight:bold;"
                "border:2px solid transparent; border-radius:13px; padding:0;}"
                f"QToolButton:hover,QToolButton:focus {{border-color:{theme['fg']};}}")

    def _pick(self):
        initial = self._value or self._theme.get("card_sel_bar", self.COLORS[0])
        dialog = QtWidgets.QColorDialog(QtGui.QColor(initial), self)
        dialog.setOption(QtWidgets.QColorDialog.DontUseNativeDialog)
        dialog.setWindowTitle(tr("选择主题色"))
        if language() == "zh":
            # 使用 Qt 自带的取色器翻译，只更新该对话框，避免切换全局语言。
            translator = QtCore.QTranslator()
            translator.load("qtbase_zh_CN", QtCore.QLibraryInfo.path(QtCore.QLibraryInfo.TranslationsPath))
            for widget in dialog.findChildren(QtWidgets.QWidget):
                if isinstance(widget, (QtWidgets.QLabel, QtWidgets.QPushButton)):
                    source = widget.text()
                    label = (translator.translate("QColorDialog", source)
                             or translator.translate("QPlatformTheme", source))
                    if label:
                        widget.setText(label)
        dialog.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        dialog.colorSelected.connect(lambda color: self.choose(color.name()))
        dialog.open()
