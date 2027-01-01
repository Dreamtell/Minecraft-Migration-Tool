"""崩溃诊断的同窗详情。只浏览本轮结果，切页和查找都不接触实例目录。"""

from html.parser import HTMLParser
import re

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

from ui import qt_gpu
from ui.qt_button_icons import IconButton
from ui.qt_frame_anim import FrameAnim, TransitionInput, draw_slide
from ui.qt_main import fonts, look
from ui.qt_main.popup_backdrop import page_snapshot, paint_under
from ui.qt_main.smooth import SmoothLogText
from ui.qt_mod_style import FilterCombo, SingleLineLabel
from utils import fx
from utils.i18n import tr, trf


# 仅给已裁剪的纯文本着色。所有分支都从词边界或固定前缀开始，避开长路径的反复回溯。
_TOKENS = re.compile(
    r"(?P<muted>^\s*\[\d\d:\d\d:\d\d[.,\d]*\]|\b(?:DEBUG|TRACE)\b|\.\.\. \d+ more)"
    r"|(?P<error>Caused by:|\b(?:ERROR|FATAL|EXCEPTION_ACCESS_VIOLATION|SIGSEGV)\b"
    r"|\b[\w$]*(?:Error|Exception|Throwable)\b|Failure message:|Problematic frame:)"
    r"|(?P<warn>\b(?:WARN|WARNING|Suppressed)\b|Description:|^-- .+ --$)"
    r"|(?P<file>\b[\w$-]+\.(?:java|kt|scala|groovy|js|py):\d+|(?<![\w.-])[\w.-]+\.jar\b|\bINFO\b)"
    r"|(?P<accent>\bat (?=\S)|(?<=[.$])(?:[\w$]+|<\w+>)(?=\()|(?<![\w.])(?:[\w$]+\.)+[A-Z][\w$]*)"
)

class _RichMarkdown(HTMLParser):
    """Convert safe analysis guidance from HTML tags into Markdown structure."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self._red = []
        self._closed_emphasis = False

    def _start_emphasis(self):
        # Adjacent HTML emphasis tags need a delimiter between their Markdown
        # equivalents, otherwise e.g. ``**label:** **file**`` is ambiguous.
        if self._closed_emphasis:
            self.parts.append(" ")
        self._closed_emphasis = False
        self.parts.append("**")

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("p", "div"):
            self.parts.append("\n\n")
            self._closed_emphasis = False
        elif tag == "br":
            self.parts.append("\n")
            self._closed_emphasis = False
        elif tag in ("strong", "b"):
            self._start_emphasis()
        elif tag == "span":
            red = "color: red" in (attrs.get("style") or "").lower()
            self._red.append(red)
            if red:
                self._start_emphasis()
        elif tag in ("ul", "ol"):
            self.parts.append("\n")
        elif tag == "li":
            self.parts.append("- ")
        elif tag == "code":
            self.parts.append("`")

    def handle_endtag(self, tag):
        if tag in ("p", "div", "li"):
            self.parts.append("\n")
            self._closed_emphasis = False
        elif tag in ("strong", "b"):
            self.parts.append("**")
            self._closed_emphasis = True
        elif tag == "code":
            self.parts.append("`")
        elif tag == "span" and self._red:
            if self._red.pop():
                self.parts.append("**")
                self._closed_emphasis = True
        elif tag in ("ul", "ol"):
            self.parts.append("\n")

    def handle_data(self, data):
        if self._closed_emphasis:
            # CommonMark requires an emphasis closer to be followed by
            # whitespace or punctuation. CJK letters and filenames are word
            # characters too, so separate them from the closing ``**``.
            if data and data[0].isalnum():
                self.parts.append(" ")
            self._closed_emphasis = False
        self.parts.append(data)

    def markdown(self, text):
        self.feed(text or "")
        self.close()
        result = "".join(self.parts)
        result = re.sub(r"[ \t]+\n", "\n", result)
        return re.sub(r"\n{3,}", "\n\n", result).strip()


def _rich_html_to_markdown(text):
    return _RichMarkdown().markdown(text)


_PATTERN_TOKENS = re.compile(
    r"(?P<file>\\.|\[(?:\\.|[^\]\\])*\])"
    r"|(?P<accent>\((?:\?(?:[aiLmsux-]*:|<?[!=]))?|[)|])"
    r"|(?P<warn>[\^$*+?]|\{\d+(?:,\d*)?\})"
)


def _markdown_runs(block):
    """直接读取 Qt 解析出的结构，保留列表、强调、链接和可复制的原文。"""
    fmt = block.blockFormat()
    if fmt.stringProperty(QtGui.QTextFormat.BlockCodeLanguage) == "regex":
        # 只在正则代码块内分色。按 UTF-16 推进，避免表情符号后的标点偏移。
        text = block.text()
        pos, previous = block.position(), 0
        for match in _PATTERN_TOKENS.finditer(text):
            pos += len(text[previous:match.start()].encode("utf-16-le")) // 2
            length = len(match[0].encode("utf-16-le")) // 2
            yield pos, length, match.lastgroup
            pos += length
            previous = match.end()
        return

    it = block.begin()
    while not it.atEnd():
        fragment = it.fragment()
        it += 1
        style = fragment.charFormat()
        if fmt.headingLevel() or style.isAnchor():
            role = "accent"
        elif style.fontFixedPitch() or fmt.hasProperty(QtGui.QTextFormat.BlockCodeFence):
            role = "file"
        elif style.fontWeight() >= QtGui.QFont.Bold:
            role = "warn"
        elif style.fontItalic() or fmt.intProperty(QtGui.QTextFormat.BlockQuoteLevel):
            role = "muted"
        else:
            continue
        yield fragment.position(), fragment.length(), role


class _LogColors(QtGui.QSyntaxHighlighter):
    def __init__(self, document):
        self.formats = {}
        super().__init__(document)

    def set_colors(self, colors):
        for name in ("muted", "error", "warn", "file", "accent"):
            style = QtGui.QTextCharFormat()
            style.setForeground(QtGui.QColor(colors[name]))
            if name == "error":
                style.setFontWeight(QtGui.QFont.Bold)
            self.formats[name] = style
        self.rehighlight()

    def highlightBlock(self, text):
        if not self.formats:
            return
        # Python 的位置按码点，QTextDocument 按 UTF-16 单元。普通 ASCII 无须转换。
        start = extra = 0
        for match in _TOKENS.finditer(text):
            a, b = match.span()
            if not text.isascii():
                extra += sum(ord(ch) > 0xffff for ch in text[start:a])
            offset = a + extra
            if not text.isascii():
                extra += sum(ord(ch) > 0xffff for ch in text[a:b])
            kind = match.lastgroup
            if kind == "accent" and match[0].endswith(("Exception", "Error", "Throwable")):
                kind = "error"
            self.setFormat(offset, b + extra - offset, self.formats[kind])
            start = b


class _Numbers(QtWidgets.QWidget):
    """随文本按像素滚动。只在每个逻辑行的第一行绘制原始行号。"""

    def paintEvent(self, event):
        view = self.parentWidget()
        c = view.colors
        if not c:
            return
        with QtGui.QPainter(self) as painter:
            painter.fillRect(self.rect(), QtGui.QColor(c["gutter"]))
            block = view.cursorForPosition(QtCore.QPoint()).block()
            while block.isValid() and block.blockNumber() < len(view.numbers):
                y = view.cursorRect(QtGui.QTextCursor(block)).top()
                if y >= self.height():
                    break
                number = view.numbers[block.blockNumber()]
                active = number is not None and number == view.target
                painter.setPen(QtGui.QColor(c["error" if active else "muted"]))
                h = view.fontMetrics().height()
                if active:
                    painter.fillRect(0, y, 3, h, QtGui.QColor(c["error"]))
                painter.drawText(0, y, self.width() - 8, h, Qt.AlignRight | Qt.AlignVCenter,
                                 str(number) if number is not None else "…")
                block = block.next()


class _LogView(SmoothLogText):
    def __init__(self):
        super().__init__()
        self.setAccessibleName(tr("日志与堆栈"))
        self.setReadOnly(True)
        self.setWordWrapMode(QtGui.QTextOption.WrapAnywhere)
        self.setAcceptRichText(False)
        self.setAcceptDrops(False)
        self.setUndoRedoEnabled(False)
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setMinimumSize(0, 0)
        font = QtGui.QFont("Consolas", 10)
        font.setStyleHint(QtGui.QFont.Monospace)
        self.setFont(font)
        self.document().setDocumentMargin(7)
        self.setTabStopDistance(4 * self.fontMetrics().horizontalAdvance(" "))
        self.colors = {}
        self.numbers = []
        self.target = self._sample = None
        self._column = 0
        self.gutter = _Numbers(self)
        self.gutter.setFont(font)
        self.highlight = _LogColors(self.document())
        self.verticalScrollBar().valueChanged.connect(lambda: self.gutter.update())

    def set_colors(self, colors):
        self.colors = colors
        self.highlight.set_colors(colors)
        self._highlight_target()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "gutter"):
            self._fit_gutter()

    def _fit_gutter(self):
        rect = self.viewport().geometry()
        self.gutter.setGeometry(0, rect.top(), rect.left(), rect.height())
        self.gutter.update()

    def display(self, sample, target, column=0):
        self._sw_cancel()
        if self._sample is not sample:
            self._sample = sample
            self.target = None
            self.numbers = []
            lines = []
            for number, text in sample.get("rows", ()):
                if self.numbers and number != self.numbers[-1] + 1:
                    self.numbers.append(None)
                    lines.append("⋯")
                self.numbers.append(number)
                lines.append(text)
            width = self.fontMetrics().horizontalAdvance(str(max(99, self.numbers[-1]))) + 18 if lines else 0
            self.setViewportMargins(width, 0, 0, 0)
            self.setPlainText("\n".join(lines))
            self._fit_gutter()
        target = target if target in self.numbers else None
        self._column = column if target is not None else 0
        if target != self.target:
            if self.target is not None:
                self._tint_line(QtGui.QBrush())
            self.target = target
            self._highlight_target()
        self.locate()

    def _tint_line(self, brush):
        # 逻辑段落底色覆盖所有折行，选中文字或查找时仍保留命中位置。
        block = self.document().findBlockByNumber(self.numbers.index(self.target))
        fmt = QtGui.QTextBlockFormat()
        fmt.setBackground(brush)
        QtGui.QTextCursor(block).mergeBlockFormat(fmt)

    def _highlight_target(self):
        if self.target is not None:
            self._tint_line(QtGui.QColor(self.colors["focus"]))
        self.gutter.update()

    def locate(self):
        self._sw_cancel()
        index = self.numbers.index(self.target) if self.target is not None else 0
        block = self.document().findBlockByNumber(index)
        cursor = QtGui.QTextCursor(block)
        if self._column:
            units = len(block.text()[:self._column].encode("utf-16-le")) // 2
            cursor.setPosition(block.position() + units)
        self.setTextCursor(cursor)
        bar = self.verticalScrollBar()
        bar.setValue(bar.value() + self.cursorRect(cursor).top() - self.viewport().height() // 3)
        horizontal = self.horizontalScrollBar()
        x = horizontal.value() + self.cursorRect(cursor).left()
        width = self.viewport().width()
        horizontal.setValue(x - width // 5 if x > width // 2 else 0)


def _button(label, slot):
    button = IconButton(label)
    button.setAutoDefault(False)
    button.setProperty("diagnostic", True)
    button.setCursor(Qt.PointingHandCursor)
    button.clicked.connect(slot)
    return button


def _heading(text):
    label = QtWidgets.QLabel(text)
    label.setFont(fonts.label_font())
    return label


def _panel(name):
    frame = QtWidgets.QFrame()
    frame.setObjectName(name)
    frame.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Ignored)
    layout = QtWidgets.QVBoxLayout(frame)
    layout.setContentsMargins(12, 12, 12, 12)
    layout.setSpacing(10)
    return frame, layout


class _ExcerptStatus(SingleLineLabel):
    """窄列只画简写，不挤压定位按钮或在查找时改变视口高度。"""

    summary = compact = ""

    def paintEvent(self, event):
        if (not self.compact or self.text() != self.summary
                or self.fontMetrics().horizontalAdvance(self.summary) <= self.width()):
            return super().paintEvent(event)
        with QtGui.QPainter(self) as painter:
            painter.setPen(self.palette().windowText().color())
            line = self.fontMetrics().elidedText(self.compact, Qt.ElideRight, self.width())
            painter.drawText(self.rect(), self.alignment(), line)


class CrashDetail(QtWidgets.QWidget):
    back_requested = QtCore.Signal()

    def __init__(self, empty_conclusion):
        super().__init__()
        self.empty_conclusion = empty_conclusion
        self._file_status = ""
        self._sample_numbers = False
        self.setObjectName("crashDetail")
        self.payload = {}
        self.index = None
        self.refs = []
        self.colors = {}
        self._analysis_markdown = ""
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(14)
        bar = QtWidgets.QHBoxLayout()
        bar.setSpacing(8)
        self.back_btn = _button(tr("← 返回结果"), lambda: self.back_requested.emit())
        bar.addWidget(self.back_btn)
        self.title = SingleLineLabel()
        self.title.setFont(fonts.role_font(13, True))
        bar.addSpacing(4)
        bar.addWidget(self.title, 1)
        self.counter = QtWidgets.QLabel()
        self.previous = _button("❮", lambda: self.display(self.payload, self.index - 1))
        self.next = _button("❯", lambda: self.display(self.payload, self.index + 1))
        self.previous.setAccessibleName(tr("上一条结论"))
        self.next.setAccessibleName(tr("下一条结论"))
        for widget in (self.previous, self.counter, self.next):
            bar.addWidget(widget)
        root.addLayout(bar)

        self.split = QtWidgets.QSplitter(Qt.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(12)
        root.addWidget(self.split, 1)
        self.log_panel, left = _panel("logPane")
        self.log_panel.setMinimumWidth(285)
        self.split.addWidget(self.log_panel)
        sources = QtWidgets.QHBoxLayout()
        log_title = _heading(tr("日志与堆栈"))
        log_title.setMinimumHeight(26)
        sources.addWidget(log_title)
        self.filename = SingleLineLabel()
        self.filename.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        sources.addWidget(self.filename, 1)
        self.source = FilterCombo()
        self.source.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self.source.setAccessibleName(tr("本次日志"))
        self.source.currentIndexChanged.connect(self._source_changed)
        sources.addWidget(self.source, 1)
        left.addLayout(sources)

        find = QtWidgets.QHBoxLayout()
        find.setSpacing(5)
        self.query = QtWidgets.QLineEdit()
        self.query.setPlaceholderText(tr("查找片段") + "   Ctrl+F")
        self.query.setAccessibleName(tr("查找片段"))
        self.query.setClearButtonEnabled(True)
        self.query.setMaxLength(256)
        self.query.setMinimumWidth(50)
        self.query.returnPressed.connect(self._find)
        self.query.textChanged.connect(self._query_changed)
        find.addWidget(self.query, 1)
        self.prev_hit = _button("↑", lambda: self._find(True))
        self.next_hit = _button("↓", self._find)
        self.prev_hit.setAccessibleName(tr("上一个匹配项"))
        self.next_hit.setAccessibleName(tr("下一个匹配项"))
        self.wrap = _button(tr("换行"), self._wrap)
        self.wrap.setObjectName("wrap")
        self.wrap.setCheckable(True)
        self.wrap.setChecked(True)
        for widget in (self.prev_hit, self.next_hit, self.wrap):
            find.addWidget(widget)
        for button in (self.previous, self.next, self.prev_hit, self.next_hit):
            button.setObjectName("step")
            button.setFixedWidth(32)
        left.addLayout(find)
        self.code = _LogView()
        self.code.setObjectName("trace")
        editor = QtWidgets.QFrame()
        editor.setObjectName("editor")
        editor_box = QtWidgets.QVBoxLayout(editor)
        editor_box.setContentsMargins(3, 6, 3, 6)
        editor_box.addWidget(self.code)
        left.addWidget(editor, 1)
        foot = QtWidgets.QHBoxLayout()
        self.locate_btn = _button("", self._locate)
        self.locate_btn.setObjectName("jump")
        self.status = _ExcerptStatus()
        self.status.setFont(fonts.hint_font())
        self.status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        foot.addWidget(self.locate_btn)
        foot.addWidget(self.status, 1)
        left.addLayout(foot)

        panel, right = _panel("findingPane")
        panel.setMinimumWidth(240)
        self.split.addWidget(panel)
        self.split.setSizes([520, 336])
        info = QtWidgets.QHBoxLayout()
        info.addWidget(_heading(tr("分析结果")))
        info.addStretch()
        self.badge = QtWidgets.QLabel()
        self.badge.setObjectName("kind")
        info.addWidget(self.badge)
        right.addLayout(info)
        self.analysis = SmoothLogText()
        self.analysis.setAccessibleName(tr("分析结果"))
        self.analysis.setFont(fonts.body_font())
        self.analysis.setReadOnly(True)
        self.analysis.setAcceptDrops(False)
        self.analysis.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.analysis.setWordWrapMode(QtGui.QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.analysis.document().setDocumentMargin(6)
        right.addWidget(self.analysis, 1)
        for key, fn in (("Ctrl+F", self._focus_search), ("F3", self._find),
                        ("Shift+F3", lambda: self._find(True)), ("Alt+Left", self.back_requested.emit)):
            shortcut = QtGui.QShortcut(QtGui.QKeySequence(key), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(fn)

    def _focus_search(self):
        if self.query.isVisible():
            self.query.setFocus()
            self.query.selectAll()

    def _query_changed(self, text):
        self.prev_hit.setEnabled(bool(text))
        self.next_hit.setEnabled(bool(text))
        self.status.setText(self._file_status)
        cursor = self.code.textCursor()
        cursor.clearSelection()
        self.code.setTextCursor(cursor)

    def _find(self, backward=False):
        text = self.query.text()
        if not text or not self.code.isVisible():
            return
        self.code._sw_cancel()
        flags = QtGui.QTextDocument.FindBackward if backward else QtGui.QTextDocument.FindFlags()
        doc = self.code.document()
        cursor = doc.find(text, self.code.textCursor(), flags)
        if cursor.isNull():
            cursor = doc.find(text, doc.characterCount() - 1 if backward else 0, flags)
        if cursor.isNull():
            self.status.setText(tr("片段中没有匹配项"))
            return
        self.code.setTextCursor(cursor)
        self.code.ensureCursorVisible()
        number = self.code.numbers[cursor.blockNumber()]
        label = trf("样本第 {n} 行", n=number) if self._sample_numbers else trf("第 {n} 行", n=number)
        self.status.setText(label if number else self._file_status)

    def _locate(self):
        self.status.setText(self._file_status)
        self.code.locate()

    def _wrap(self, checked):
        self.code.setLineWrapMode(QtWidgets.QTextEdit.WidgetWidth if checked else QtWidgets.QTextEdit.NoWrap)
        self.code.gutter.update()
        self.code.ensureCursorVisible()

    def reset(self):
        self.payload = {}
        self.index = None
        self.refs = []
        self.source.clear()
        self.query.clear()
        self.code.display({}, None)
        self.analysis.clear()
        self._analysis_markdown = ""

    def display(self, payload, index):
        items = payload.get("findings") or ()
        if index is not None and not 0 <= index < len(items):
            return
        self.payload, self.index = payload, index
        item = items[index] if index is not None else {}
        for widget in (self.previous, self.counter, self.next):
            widget.setVisible(index is not None and len(items) > 1)
        if index is not None:
            self.previous.setEnabled(index > 0)
            self.next.setEnabled(index + 1 < len(items))
            self.counter.setText(f"{index + 1} / {len(items)}")
        samples = payload.get("excerpts") or ()
        sources = (payload.get("selection") or {}).get("sources") or ()
        self.refs = list(item.get("evidence") or ()) if item else [{"source": i} for i in range(len(samples))]
        self.log_panel.setVisible(bool(self.refs))
        with QtCore.QSignalBlocker(self.source):
            self.source.clear()
            for ref in self.refs:
                src = sources[ref["source"]]
                self.source.addItem(src.get("label") or src["name"])
        self.filename.setVisible(len(self.refs) == 1)
        self.source.setVisible(len(self.refs) > 1)
        self.filename.setText(self.source.currentText())
        self._source_changed(0)

    def _source_changed(self, index):
        if index < 0:
            return
        ref = self.refs[index] if self.refs else {}
        sample = self.payload["excerpts"][ref["source"]] if ref else {}
        item = self.payload["findings"][self.index] if self.index is not None else {}
        self.title.setText(ref.get("plain_title") or item.get("plain_title") or item.get("title") or tr("日志片段"))
        self._sample_numbers = bool(sample.get("sample_numbers"))
        count = len(sample.get("rows", ()))
        self._file_status = "  ·  ".join(filter(None, (
            tr("样本行号") if self._sample_numbers else "",
            tr("1 行") if count == 1 else trf("{n} 行", n=count),
            tr("已截取") if sample.get("partial") else "",
            tr("已遮蔽敏感参数") if sample.get("redacted") else "",
        )))
        self.status.summary = self._file_status
        self.status.compact = " · ".join(filter(None, (
            tr("样本") if self._sample_numbers else tr("已截取") if sample.get("partial") else "",
            tr("已遮蔽") if sample.get("redacted") else "",
        )))
        self.query.clear()
        self.code.display(sample, ref.get("line"), ref.get("column", 0))
        self.code.setAccessibleDescription(self._file_status)
        self._query_changed("")
        self.locate_btn.setVisible(self.code.target is not None)
        if self.code.target is not None:
            self.locate_btn.setText(trf("定位样本第 {n} 行", n=self.code.target) if self._sample_numbers
                                    else trf("定位到第 {n} 行", n=self.code.target))
        self._render_analysis(ref)

    def _render_analysis(self, ref):
        item = self.payload["findings"][self.index] if self.index is not None else {}
        kind = item.get("kind")
        self.badge.setText({
            "context": tr("补充线索"), "summary": tr("报告摘要"), "health": tr("实例检查"),
            "rule": tr("日志规则"),
        }.get(kind, tr("本次日志")))
        parts = []

        overview = self.payload.get("overview_plain")
        if isinstance(overview, dict):
            overview_title = overview.get("title")
            overview_text = _rich_html_to_markdown(overview.get("message", ""))
            parts.extend((f"## {tr('总览')}", ""))
            if overview_title:
                parts.extend((f"**{overview_title}**", ""))
            if overview_text:
                parts.extend((overview_text, ""))
        parts.extend((f"## {tr('当前结论')}", ""))
        if not item:
            title, body = self.empty_conclusion(self.payload)
            parts.extend((f"### {title}", "", body))
        elif kind == "summary":
            parts.append(f"> {tr('已从异常链和报告结构中提取线索，这条摘要没有单独的规则。')}")
        else:
            rule_type = {
                "regex": tr("正则规则"), "custom": tr("组合规则"), "extended": tr("扩展规则"),
            }.get(item.get("rule_type"), tr("实例检查") if kind == "health" else tr("日志规则"))
            marker = chr(96)
            rule_title = str(item.get("title", "")).replace(marker, chr(92) + marker)
            parts.extend((
                f"### {tr('命中规则')}",
                marker + rule_title + marker,
                "",
                f"*{rule_type} · {trf('优先级 {n}', n=item.get('priority', 0))}*",
                "",
            ))
            if kind == "health":
                parts.append(f"> {tr('依据来自实例检查，没有对应的日志行。')}")
            elif ref.get("omitted"):
                parts.append(f"> {tr('命中行超出了本次片段的容量。请单独选择这份文件再分析。')}")
            elif not ref.get("line"):
                parts.append(f"> {tr('这条规则综合多项信息判断，未定位到单独的日志行。')}")
            elif kind == "context":
                parts.append(f"> {tr('补充线索，结合首条结论查看')}")
        for title, key in ((tr("排查建议"), "plain_message"), (tr("专业详情"), "message")):
            content = ref.get(key, item.get(key))
            if content:
                parts.extend((f"### {title}", "", _rich_html_to_markdown(content), ""))
        if ref.get("pattern"):
            marker = chr(96) * 3
            pattern = str(ref["pattern"]).replace(marker, chr(96) + " " + chr(96) + " " + chr(96))
            parts.extend((f"### {tr('匹配表达式')}", "", marker + "regex", pattern, marker))
        self.analysis._sw_cancel()
        markdown = "\n".join(parts).strip()
        if self._analysis_markdown != markdown:
            self._analysis_markdown = markdown
            self.analysis.document().setMarkdown(markdown, QtGui.QTextDocument.MarkdownDialectGitHub)
            self._style_analysis()
        else:
            self.analysis.setTextCursor(QtGui.QTextCursor(self.analysis.document()))
        self.analysis.verticalScrollBar().setValue(0)
        self.analysis.horizontalScrollBar().setValue(0)

    def _style_analysis(self):
        # setMarkdown 不套用 HTML 样式表。先收集位置，避免改色时拆分正在遍历的片段。
        doc = self.analysis.document()
        runs = []
        block = doc.begin()
        while block.isValid():
            runs.extend(_markdown_runs(block))
            block = block.next()
        cursor = QtGui.QTextCursor(doc)
        cursor.beginEditBlock()
        for pos, length, role in runs:
            cursor.setPosition(pos)
            cursor.setPosition(pos + length, QtGui.QTextCursor.KeepAnchor)
            style = QtGui.QTextCharFormat()
            style.setForeground(QtGui.QColor(self.colors[role]))
            cursor.mergeCharFormat(style)
        cursor.endEditBlock()

    def set_theme(self, theme, colors):
        dark = look.is_dark(theme)
        c = self.colors = dict(colors)
        c.update(
            error="#ff979b" if dark else "#b22538", file="#6bdcc9" if dark else "#08715f",
            focus="#472c3d" if dark else "#ffe6e8", gutter="#192638" if dark else "#eef4fc",
            code="#121e30" if dark else "#f8fbff", tint="#273e5c" if dark else "#e5f0ff",
        )
        self.setStyleSheet(f"""
            QFrame#logPane, QFrame#findingPane {{
                background:{c['bg']}; border:1px solid {c['edge']}; border-radius:13px;
            }}
            QSplitter::handle {{ background:transparent; }}
            QSplitter::handle:hover {{ background:{c['accent']}; margin:46px 5px; border-radius:1px; }}
            QLabel#kind, QPushButton#jump, QPushButton[diagnostic="true"]:checked {{
                color:{c['accent']}; background:{c['tint']}; border:1px solid transparent;
                border-radius:7px; font-size:9pt; padding:3px 8px; min-height:18px;
            }}
            QPushButton#jump:hover, QPushButton[diagnostic="true"]:checked:hover {{
                border-color:{c['accent']};
            }}
            QPushButton#wrap {{ padding:0 7px; }}
            QPushButton#step {{ padding:0; font-size:13pt; }}
            QComboBox {{
                color:{c['fg']}; background:{c['code']}; border:1px solid {c['edge']};
                border-radius:8px; padding:4px 22px 4px 8px; font-size:9pt;
            }}
            QComboBox::drop-down {{ border:0; width:0; }}
            QComboBox QAbstractItemView {{
                color:{c['fg']}; background:{c['bg']}; selection-background-color:{c['tint']};
                selection-color:{c['accent']}; border:1px solid {c['edge']}; outline:0;
            }}
            QTextEdit {{
                color:{c['fg']}; background:{c['bg']}; border:0;
                selection-background-color:#2267be; selection-color:white;
            }}
            QFrame#editor {{ background:{c['code']}; border-radius:9px; }}
            QTextEdit#trace {{ background:{c['code']}; }}
            QTextEdit QScrollBar:vertical {{ background:transparent; width:10px; }}
            QTextEdit QScrollBar:horizontal {{ background:transparent; height:10px; }}
            QTextEdit QScrollBar::handle {{
                background:{c['muted']}; border-radius:3px; min-height:26px; min-width:26px; margin:2px;
            }}
            QTextEdit QScrollBar::add-line, QTextEdit QScrollBar::sub-line {{ height:0; width:0; }}
            QTextEdit QScrollBar::add-page, QTextEdit QScrollBar::sub-page {{ background:transparent; }}
        """)
        for label in (self.filename, self.counter, self.status):
            label.setStyleSheet("color:%s; background:transparent" % c["muted"])
        self.code.set_colors(c)
        if self._analysis_markdown:
            self._style_analysis()


class _SlideInput(TransitionInput):
    """允许返回命令在动画途中折返，其余输入直接交给目标页面。"""

    def eventFilter(self, obj, event):
        if obj is self._handle:
            window = self.parent().parentWidget()
            if window.pages.currentIndex() == 1:
                if event.type() == QtCore.QEvent.KeyPress and event.key() == Qt.Key_Escape:
                    return False
                if event.type() == QtCore.QEvent.MouseButtonPress:
                    button = window.detail.back_btn
                    if event.button() == Qt.BackButton or (
                            event.button() == Qt.LeftButton and button.rect().contains(
                                button.mapFromGlobal(event.globalPosition().toPoint()))):
                        return False
        return super().eventFilter(obj, event)


class DetailSlide(qt_gpu.PaintWidget):
    """两张前景按显示器节奏合成，壁纸固定。允许 Esc 在过渡中途折返。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.hide()
        self.progress = 0.
        self.report = self.detail = None
        self.anim = FrameAnim(self, smooth_long_frames=True)
        self.anim.setEasingCurve(QtCore.QEasingCurve.InOutCubic)
        self.anim.valueChanged.connect(self._step)
        self.anim.finished.connect(self.finish)
        self._input = _SlideInput(self, self.finish)
        parent.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() in (QtCore.QEvent.Resize, QtCore.QEvent.DevicePixelRatioChange, QtCore.QEvent.Hide):
            self.finish()
        return False

    def switch(self, stack, opening, *, animate=True):
        target = int(opening)
        if stack.currentIndex() == target:
            if not animate:
                self.finish()
            return
        self.anim.stop()
        fresh = self.isHidden()
        start = 1 - target if fresh else self.progress
        duration = round(fx.ms(210, floor=0) * abs(target - start)) if animate and self.parentWidget().isVisible() else 0
        if duration and fresh:
            before = page_snapshot(stack.currentWidget(), Qt.transparent)
        stack.setCurrentIndex(target)
        if opening:
            stack.currentWidget().code.locate()
        if not duration:
            self.finish()
            return
        if fresh:
            after = page_snapshot(stack.currentWidget(), Qt.transparent)
            self.report, self.detail = (before, after) if opening else (after, before)
        self.progress = float(start)
        with QtCore.QSignalBlocker(self.anim):
            self.anim.setCurrentTime(0)
            self.anim.setDuration(duration)
            self.anim.setStartValue(float(start))
            self.anim.setEndValue(float(target))
        self.setGeometry(self.parentWidget().rect())
        self.raise_()
        self.show()
        self.update()
        self.anim.start()

    def _step(self, value):
        if not fx.anim_scale():
            self.finish()
            return
        self.progress = value
        self.update()

    def finish(self):
        self.anim.stop()
        self.hide()
        self.report = self.detail = None

    def draw_content(self, painter):
        paint_under(self, painter, self.background)
        t = self.progress
        if self.report is not None and t < 1.:
            painter.setOpacity(1. - t)
            painter.drawPixmap(0, 0, self.report)
        if self.detail is not None and t > 0.:
            painter.setOpacity(t)
            draw_slide(painter, self.detail, QtCore.QPointF(40. * (1. - t), 0.))
