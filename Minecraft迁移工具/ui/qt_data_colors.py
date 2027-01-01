"""Qt 数据着色。只处理明确的数据展示区，不改剪贴板、文件内容或用户输入。"""
from html import escape

from PySide6 import QtCore, QtGui, QtWidgets

from ui.data_tokens import spans
from utils.theme import DARK_THEME, LIGHT_THEME


# 标识符和成功分开，避免仅凭绿色把一个版本号看成兼容性结论。
_COLORS = {
    "path":   ("#115aa5", "#89c4ff"),
    "number": (LIGHT_THEME["data_num_fg"], DARK_THEME["data_num_fg"]),
    "id":     ("#006963", "#62d8cc"),
    "key":    ("#465497", "#abbcff"),
    "good":   ("#176635", "#80db9e"),
    "warn":   ("#904700", "#ffc16c"),
    "bad":    ("#ac262c", "#ff9299"),
}


def _dark(theme):
    return QtGui.QColor((theme or {}).get("bg", "#ffffff")).lightness() < 128


def ink(theme, kind):
    """返回适合当前主题表面的数据色。"""
    return _COLORS[kind][_dark(theme)]


def colored_html(text, theme, *, data_kind=None, only=None):
    """仅接收纯文本。先按原始字符位置分段，再分别转义。"""
    text = str(text)
    parts = []
    last = 0
    dark = _dark(theme)
    ranges = ((0, len(text), data_kind),) if data_kind and text else spans(text)
    for start, end, kind in ranges:
        if only is not None and kind not in only:
            continue
        parts.append(escape(text[last:start]))
        parts.append(f'<span style="color:{_COLORS[kind][dark]}">{escape(text[start:end])}</span>')
        last = end
    parts.append(escape(text[last:]))
    return "".join(parts).replace("\n", "<br>")


def _label_theme(label):
    window = label.window()
    for name in ("theme", "_theme"):
        theme = getattr(window, name, None)
        if isinstance(theme, dict) and "bg" in theme:
            return theme
    return DARK_THEME if label.palette().window().color().lightness() < 128 else LIGHT_THEME


class DataLabel(QtWidgets.QLabel):
    """纯文本标签。保留原文用于搜索、复制、动态翻译和无障碍读取。"""

    def __init__(self, text="", parent=None, *, theme=None, data_kind=None, only=None, **kwargs):
        if isinstance(text, QtWidgets.QWidget):
            parent, text = text, ""
        super().__init__(parent, **kwargs)
        self._data_kind = data_kind
        self._only = only
        self._data_dark = _dark(theme) if theme is not None else None
        self._value_text = ""
        super().setTextFormat(QtCore.Qt.RichText)
        self.setText(text)

    def text(self):
        return self._value_text

    def clear(self):
        self._value_text = ""
        super().clear()

    def setText(self, text):
        from utils.i18n import tr
        value = str(text) if self._data_kind in ("id", "path") else tr(str(text))
        if self._value_text != value:
            self._value_text = value
            self._render_value()

    def set_theme(self, theme):
        dark = _dark(theme)
        if dark != self._data_dark:
            self._data_dark = dark
            self._render_value(keep_selection=True)

    def _render_value(self, *, keep_selection=False):
        dark = self._data_dark
        theme = _label_theme(self) if dark is None else DARK_THEME if dark else LIGHT_THEME
        if not self._value_text:
            super().clear()
            return
        start = self.selectionStart() if keep_selection else -1
        if start >= 0:
            length = len(self.selectedText().encode("utf-16-le", "surrogatepass")) // 2
        html = colored_html(self._value_text, theme, data_kind=self._data_kind, only=self._only)
        super().setText(f'<span style="white-space:pre-wrap">{html}</span>')
        if start >= 0:
            self.setSelection(start, length)

    def changeEvent(self, event):
        super().changeEvent(event)
        if (event.type() in (QtCore.QEvent.ParentChange, QtCore.QEvent.PaletteChange)
                and getattr(self, "_data_dark", None) is None and getattr(self, "_value_text", "")):
            self._render_value(keep_selection=True)


def qt_ranges(text):
    """QTextLayout 按 UTF-16 计位置。只向前走一次，避免带 emoji 的长行反复切片。"""
    end = pos = 0
    for start, stop, kind in spans(text):
        pos += len(text[end:start].encode("utf-16-le", "surrogatepass")) // 2
        size = len(text[start:stop].encode("utf-16-le", "surrogatepass")) // 2
        yield pos, size, kind
        end, pos = stop, pos + size


class DataHighlighter(QtGui.QSyntaxHighlighter):
    """在显示层着色，保留段落级别、底色、选择、撤销栈与折叠映射。"""

    def __init__(self, document, theme):
        self._dark = _dark(theme)
        self._colors = self._palette()
        super().__init__(document)

    def _palette(self):
        return {kind: QtGui.QColor(pair[self._dark]) for kind, pair in _COLORS.items()}

    def set_theme(self, theme):
        if _dark(theme) != self._dark:
            self._dark = not self._dark
            self._colors = self._palette()
            self.rehighlight()

    def highlightBlock(self, text):
        if text:
            for start, size, kind in qt_ranges(text):
                self.setFormat(start, size, self._colors[kind])
