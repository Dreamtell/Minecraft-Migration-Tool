"""执行日志的可见行映射。原文只保存脱敏后的字符串，明细按页临时排版。"""
from collections import deque
from dataclasses import dataclass
import time

from PySide6 import QtCore, QtGui, QtWidgets

from ui.qt_frame_anim import FrameAnim
from ui.qt_data_colors import ink
from ui.qt_main.list_progress import ListProgress
from utils import fx
from utils.i18n import tr, trp


_PAGE = 100
_TEMPLATES = {
    "SUCCESS": ("✅ 已复制: {0}", "✅ 已复制 {0} 个"),
    "SIMULATE": ("[模拟] 将复制: {0}", "[模拟] 将复制 {0} 个"),
    "INFO": ("⏭️ 目标已存在，按设置跳过: {0}", "⏭️ 已跳过 {0} 个"),
}


@dataclass
class _Run:
    level: str
    lines: list[str]
    prefix: str = ""
    replacements: int = 0
    page: int = -1
    shown: int = 0
    displayed: int = 0
    summary: str = ""

    def caption(self):
        if self.summary:
            return self.summary
        recent = self.lines[-1][len(self.prefix):]
        copies = len(self.lines) - self.replacements
        if not self.replacements:
            title = trp(_TEMPLATES[self.level][1], len(self.lines))
        elif not copies:
            title = trp("[模拟] 将覆盖 {0} 个", self.replacements)
        else:
            title = trp("[模拟] 将复制 {0} 个，覆盖 {1} 个", copies, self.replacements)
        if self.page < 0:
            return trp("{0}  ·  最近 {1}", title, recent)
        return title


_GUTTER = 23


class _NumberMotion:
    """只在视口里替换数字，复制、查找和排版始终使用真实标题。"""

    def __init__(self, editor):
        self.editor = editor
        self.anim = FrameAnim(editor.viewport())
        self.anim.valueChanged.connect(self._step)
        self.anim.finished.connect(self.cancel)
        self.cursor = None
        self.run = None

    def cancel(self):
        if self.cursor is not None:
            self.anim.stop()
            self.cursor = self.run = None
            self.editor.setExtraSelections([])

    def start(self, block, run, previous, paging):
        scale = fx.anim_scale()
        if scale <= 0 or not self.editor.isVisible() or self.editor.extraSelections():
            return
        text = block.text()
        if paging:
            start = text.rfind(" ", 0, text.rfind(" / ")) + 1
            end = len(text)
            first = previous * _PAGE
            last = min(first + _PAGE, len(run.lines))
            self.old_range = f"{first + 1}–{last} / {len(run.lines)}"
        else:
            # 混合摘要没有总数，避免把最近路径里的同值数字当成计数。
            if 0 < run.replacements < len(run.lines):
                return
            start = text.find(str(len(run.lines)))
            end = start + len(str(len(run.lines)))
        if start < 0 or end <= start:
            return
        # QTextCursor 使用 UTF-16 偏移，标题前缀可能带有 emoji。
        cursor = QtGui.QTextCursor(block)
        cursor.setPosition(block.position() + len(text[:start].encode("utf-16-le")) // 2)
        left = self.editor.cursorRect(cursor)
        cursor.setPosition(cursor.position() + end - start, QtGui.QTextCursor.KeepAnchor)
        right = self.editor.cursorRect(cursor)
        if left.y() != right.y() or not left.united(right).intersects(self.editor.viewport().rect()):
            return
        mask = QtWidgets.QTextEdit.ExtraSelection()
        mask.cursor = cursor
        mask.format.setForeground(QtGui.QColor(QtCore.Qt.transparent))
        self.editor.setExtraSelections([mask])
        self.cursor = cursor
        self.run = run
        self.paging = paging
        self.previous = previous
        self.target = run.page if paging else len(run.lines)
        self.anim.setEasingCurve(QtCore.QEasingCurve.InOutSine if paging else QtCore.QEasingCurve.OutQuad)
        self.anim.setDuration(round((165 if paging else 145) * scale))
        self.anim.setStartValue(float(previous))
        self.anim.setEndValue(float(self.target))
        self.anim.start()

    def _step(self, value):
        if self.cursor is not None:
            self.editor.viewport().update(self._rect())

    def _rect(self):
        cursor = QtGui.QTextCursor(self.cursor)
        right = self.editor.cursorRect(cursor)
        cursor.setPosition(cursor.selectionStart())
        rect = self.editor.cursorRect(cursor).united(right)
        rect.setRight(right.left() - 1)
        if self.paging:
            # 返回第一页时旧范围更长，保留它完整滑出的空间。
            rect.setWidth(max(rect.width(), self.editor.fontMetrics().horizontalAdvance(self.old_range) + 2))
        return rect

    def paint(self, painter):
        if self.cursor is None:
            return
        rect = self._rect()
        fmt = self.cursor.charFormat()
        value = self.anim.currentValue()
        painter.save()
        painter.setClipRect(rect)
        painter.setFont(fmt.font().resolve(self.editor.font()))
        painter.setPen(fmt.foreground().color())
        # 沿用正文的基线，避免 emoji 改变行高后数字在动画结束时跳动。
        block = self.cursor.block()
        offset = self.cursor.selectionStart() - block.position()
        for span in block.layout().formats():
            if span.start <= offset < span.start + span.length:
                painter.setPen(span.format.foreground().color())
                break
        line = block.layout().lineForTextPosition(self.cursor.selectionStart() - block.position())
        baseline = rect.top() - round(line.y()) + line.y() + line.ascent()
        start = line.cursorToX(self.cursor.selectionStart() - block.position())[0]
        left = rect.left() + start - round(start)
        metrics = QtGui.QFontMetricsF(painter.font())
        new = self.cursor.selectedText()
        if self.paging:
            old = self.old_range
            direction = 1 if self.target > self.previous else -1
            progress = abs(value - self.previous)
        else:
            old = str(int(value))
            direction = 1
            progress = value - int(value)
            new = str(min(int(value) + 1, self.target))
            # 快速追赶时仅更新整数，接近目标再滚动，避免每帧都出现半截数字。
            if self.target - value > 3:
                progress = 0.0
            if len(old) == len(new):
                common = 0
                while common < len(old) and old[common] == new[common]:
                    common += 1
                if common:
                    prefix = old[:common]
                    old, new = old[common:], new[common:]
                    painter.drawText(QtCore.QPointF(left, baseline), prefix)
        distance = rect.height() * 0.78 * direction
        for label, offset, opacity in ((old, -progress, 1 - progress), (new, 1 - progress, progress)):
            if opacity > 0:
                painter.setOpacity(opacity)
                x = left
                if not self.paging:
                    x += metrics.horizontalAdvance(self.cursor.selectedText()) - metrics.horizontalAdvance(label)
                painter.drawText(QtCore.QPointF(x, baseline + offset * distance), label)
        painter.restore()


class _PageButton(QtGui.QPyTextObject):
    """内联按钮随标题排版，换行时文字和箭头始终在一起。"""

    def __init__(self, editor):
        super().__init__(editor)
        self.viewport = editor.viewport()
        self.hover = self.down = None
        self.slide = FrameAnim(self.viewport)
        self.slide.setStartValue(0.0)
        self.slide.setEndValue(1.0)
        self.slide.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        self.slide.valueChanged.connect(self._step)
        self.offset = 0.0
        editor.document().documentLayout().registerHandler(QtGui.QTextFormat.UserObject, self)

    def _step(self, value):
        self.offset = value
        self.viewport.update()

    def set_hover(self, key):
        if self.hover == key:
            return
        self.hover = key
        self.slide.stop()
        self.offset = 0.0
        scale = fx.anim_scale()
        if key and scale > 0:
            self.slide.setDuration(max(1, round(115 * scale)))
            self.slide.start()
        self.viewport.update()

    def intrinsicSize(self, doc, pos, fmt):
        link = fmt.toCharFormat()
        metrics = QtGui.QFontMetricsF(link.font())
        return QtCore.QSizeF(metrics.horizontalAdvance(link.toolTip()) + 28,
                             metrics.height() + 4)

    def drawObject(self, painter, rect, doc, pos, fmt):
        link = fmt.toCharFormat()
        action = link.anchorHref()
        previous = action.endswith("prev")
        enabled = not action.startswith("disabled")
        dark = self.viewport.palette().base().color().lightness() < 128
        key = (doc.findBlock(pos).blockNumber(), action)
        active = enabled and self.hover == key
        fill = QtGui.QColor("#72bdff" if dark else "#176bc3")
        ink = QtGui.QColor("#09233d" if dark else "#ffffff")
        if not enabled:
            fill = QtGui.QColor("#35475b" if dark else "#e6edf5")
            ink = QtGui.QColor("#acbed2" if dark else "#66788c")
        elif active:
            fill = fill.darker(115) if self.down == key else fill.lighter(115)
        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(rect.adjusted(0, 1, 0, -1), 6, 6)
        painter.setPen(ink)
        painter.setFont(link.font())
        label = rect.adjusted(18, 0, -7, 0) if previous else rect.adjusted(7, 0, -18, 0)
        painter.drawText(label, QtCore.Qt.AlignCenter, link.toolTip())
        x = rect.left() + 10 if previous else rect.right() - 10
        painter.translate(x, rect.center().y())
        painter.scale(-1 if previous else 1, 1)
        if active:
            painter.translate(1.5 * self.offset, 0)
        _draw_chevron(painter, ink, 1.8)
        painter.restore()


def _draw_toggle(painter, rect, fraction, dark):
    """固定尺寸的矢量折叠标记，不依赖日志字体里三角字符的字形。"""
    painter.save()
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    painter.translate(QtCore.QRectF(rect).center())
    painter.setPen(QtCore.Qt.NoPen)
    painter.setBrush(QtGui.QColor("#72bdff" if dark else "#176bc3"))
    painter.drawRoundedRect(QtCore.QRectF(-8.5, -7.5, 17, 15), 4, 4)
    painter.rotate(90 * fraction)
    _draw_chevron(painter, QtGui.QColor("#09233d" if dark else "#ffffff"), 2.1)
    painter.restore()


def _draw_chevron(painter, color, width):
    pen = QtGui.QPen(color, width)
    pen.setCapStyle(QtCore.Qt.RoundCap)
    pen.setJoinStyle(QtCore.Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(QtCore.Qt.NoBrush)
    painter.drawPolyline(QtGui.QPolygonF([
        QtCore.QPointF(-1.5, -3.5), QtCore.QPointF(2, 0), QtCore.QPointF(-1.5, 3.5)
    ]))


def _toggle_rect(cursor_rect):
    rect = QtCore.QRect(cursor_rect)
    rect.translate(-_GUTTER, 0)
    rect.setWidth(17)
    return rect


class _FoldTransition(QtCore.QObject):
    """用展开和收起状态的视口拼出中间帧，明细下方的内容随边界平移。"""

    def __init__(self, viewport):
        super().__init__(viewport)
        self.viewport = viewport
        self.active = False
        self.anim = FrameAnim(viewport)
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        self.anim.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        self.anim.valueChanged.connect(self._step)
        self.anim.finished.connect(self.cancel)
        self.capturing = None

    def cancel(self):
        if not self.active:
            return
        self.active = False
        self.anim.stop()
        self.viewport.update()
        self.expanded = self.closed = None

    def capture(self, editor, block, count):
        # 两张快照都不包含正在旋转的图标，也不截取悬浮的回到底部按钮。
        self.capturing = block.blockNumber()
        try:
            viewport = editor.viewport()
            ratio = viewport.devicePixelRatioF()
            image = QtGui.QPixmap(viewport.size() * ratio)
            image.setDevicePixelRatio(ratio)
            image.fill(QtCore.Qt.transparent)
            viewport.render(image, QtCore.QPoint(), QtGui.QRegion(),
                            QtWidgets.QWidget.RenderFlag(0))
        finally:
            self.capturing = None
        cursor = QtGui.QTextCursor(block)
        icon = _toggle_rect(editor.cursorRect(cursor))
        first = block.next()
        top = editor.cursorRect(QtGui.QTextCursor(first)).top()
        if count:
            # 文件路径可能换行，按真实排版测量展开高度。
            following = editor.document().findBlockByNumber(first.blockNumber() + count)
            end = editor.cursorRect(QtGui.QTextCursor(following)).top()
            self.distance = max(0, min(end, viewport.height()) - top)
        return image, icon, top

    def play(self, before, after, index, opening, start):
        self.active = True
        self.index = index
        self.opening = opening
        self.expanded, self.closed = (after, before) if opening else (before, after)
        self.fraction = start
        self.anim.setStartValue(start)
        self.anim.setEndValue(float(opening))
        remaining = abs(float(opening) - start)
        duration = (180 if opening else 150) * max(0.35, remaining)
        self.anim.setDuration(max(1, round(duration * fx.anim_scale())))
        self.anim.start()
        self.viewport.update()

    def _step(self, fraction):
        self.fraction = fraction
        self.viewport.update()

    def paint(self):
        fraction = self.fraction
        expanded, open_icon, open_top = self.expanded
        closed, closed_icon, closed_top = self.closed
        # 锚点随主视口滚动，首尾都落在实际布局的位置。
        shift = round((open_icon.y() - closed_icon.y()) * fraction)
        icon = closed_icon.translated(0, shift)
        head, head_icon, head_bottom = self.expanded if self.opening else self.closed
        offset = icon.y() - head_icon.y()
        top = head_bottom + offset
        bottom = top + round(self.distance * fraction)
        painter = QtGui.QPainter(self.viewport)
        width = self.viewport.width()
        if offset > 0:
            painter.setClipRect(0, 0, width, offset)
            painter.drawPixmap(0, shift, closed)
        painter.setClipRect(0, max(0, offset), width, max(0, top - max(0, offset)))
        painter.drawPixmap(0, offset, head)
        # 只改变文字透明度，避免用透明视口的调色板颜色覆盖玻璃面板。
        fade = min(18, bottom - top, round(100 * (1 - fraction)))
        painter.setClipRect(0, top, width, bottom - top - fade)
        painter.drawPixmap(0, top - open_top, expanded)
        for y in range(bottom - fade, bottom, 2):
            painter.setClipRect(0, y, width, min(2, bottom - y))
            painter.setOpacity((bottom - y) / fade)
            painter.drawPixmap(0, top - open_top, expanded)
        painter.setOpacity(1.0)
        painter.setClipRect(0, bottom, width, max(0, self.viewport.height() - bottom))
        painter.drawPixmap(0, bottom - closed_top, closed)
        painter.setClipping(False)
        _draw_toggle(painter, icon, fraction, self.viewport.palette().base().color().lightness() < 128)
        painter.end()


class SmartLog(QtCore.QObject):
    """rows 与正文块一一对应（不含末尾空块）。展开的临时行用 None 占位。"""

    def __init__(self, editor, refresh, flush_fades):
        super().__init__(editor)
        self.editor = editor
        self.refresh = refresh
        self.flush_fades = flush_fades
        self.limit = editor.document().maximumBlockCount()
        self.timer = QtCore.QTimer(self)
        # timeout 触发时仍需能区分待刷新与已停止；flush 自行停止定时器。
        self.timer.setInterval(65)
        self.timer.timeout.connect(self.flush)
        self.transition = _FoldTransition(editor.viewport())
        self.numbers = _NumberMotion(editor)
        self.buttons = _PageButton(editor)
        editor.verticalScrollBar().valueChanged.connect(self._scrolled)
        editor.paint_toggles = self.paint_toggles
        editor.motion_allowed = self.motion_allowed
        editor.viewport().setMouseTracking(True)
        editor.viewport().installEventFilter(self)
        self.clear()

    def _scrolled(self):
        self.transition.cancel()
        self.buttons.set_hover(None)

    def motion_allowed(self):
        return (not self.transition.active and self.transition.capturing is None
                and self.numbers.cursor is None and not self.buttons.hover and not self.buttons.down)

    def paint_toggles(self, painter=None):
        editor = self.editor
        viewport = editor.viewport()
        if not self.rows:
            return
        first = editor.cursorForPosition(QtCore.QPoint(0, 0)).blockNumber()
        last = editor.cursorForPosition(viewport.rect().bottomLeft()).blockNumber()
        dark = viewport.palette().base().color().lightness() < 128
        own = painter is None
        if own:
            painter = QtGui.QPainter(viewport)
        for index in range(first, min(last + 1, len(self.rows))):
            run = self.rows[index]
            if run is None or len(run.lines) < 3 or index == self.transition.capturing:
                continue
            block = editor.document().findBlockByNumber(index)
            rect = editor.cursorRect(QtGui.QTextCursor(block))
            _draw_toggle(painter, _toggle_rect(rect), float(run.page >= 0), dark)
        self.numbers.paint(painter)
        if own:
            painter.end()

    def clear(self):
        self.timer.stop()
        self.numbers.cancel()
        self.transition.cancel()
        self.editor.document().setMaximumBlockCount(self.limit)
        self.rows = []
        self.tail = None
        self.detail_count = 0
        self.total = 0
        self.discarded = 0
        self.pressed = None
        self.buttons.set_hover(None)
        self.buttons.down = None

    def append(self, message, level):
        """返回 True 表示已经并入摘要，无需追加正文块。"""
        normalized = message.replace("\r\n", "\n").replace("\r", "\n")
        lines = normalized.replace("\u2029", "\n").split("\n")
        self.total += len(lines)
        template = _TEMPLATES.get(level)
        prefix = trp(template[0], "") if template and len(lines) == 1 else ""
        replacing = False
        if prefix and level == "SIMULATE" and not message.startswith(prefix):
            prefix = trp("[模拟] 将覆盖：{0}", "")
            replacing = True
        if not prefix or not message.startswith(prefix) or len(message) == len(prefix):
            self.flush()
            self.tail = None
            self.rows.extend(_Run(level, [line]) for line in lines)
            return False

        # 每个可折叠级别对应一组操作，模拟复制和覆盖按原顺序共用一组。
        if self.tail is None or self.tail.level != level:
            self.flush()
            self.tail = _Run(level, [message], prefix, replacements=int(replacing))
            self.rows.append(self.tail)
            return False

        run = self.tail
        run.lines.append(message)
        run.prefix = prefix
        run.replacements += int(replacing)
        if len(run.lines) == 2:
            self.rows.append(None)
            return False
        if len(run.lines) == 3:
            self.flush_fades()
            self._render(len(self.rows) - 2, run, 1)
        elif not self.timer.isActive():
            self.timer.start()
        return True

    @property
    def position(self):
        """当前原文行号，批量裁剪旧记录时仍然单调递增。"""
        return self.discarded + self.total

    def summarize_since(self, start, title):
        """只合并本次写入的普通信息，一个参数值可能包含段落分隔符。"""
        count = self.position - start
        if count < 3 or len(self.rows) < count:
            return
        rows = self.rows[-count:]
        if any(r is None or r.level != "INFO" or r.prefix or len(r.lines) != 1 for r in rows):
            return
        self.flush_fades()
        self.tail = None
        run = _Run("INFO", [r.lines[0] for r in rows], summary=title)
        self.rows[-count] = run
        self._render(len(self.rows) - count, run, count - 1)

    def flush(self):
        if self.timer.isActive():
            self.timer.stop()
            run = self.tail
            self._render(len(self.rows) - 1 - run.shown, run, run.shown)

    def trim(self, count):
        self.numbers.cancel()
        # 不把明细或尚未合并的第二行单独留在文档头。
        while count < len(self.rows) and self.rows[count] is None:
            count += 1
        for run in self.rows[:count]:
            if run is not None:
                self.total -= len(run.lines)
                self.discarded += len(run.lines)
                self.detail_count -= run.shown
        del self.rows[:count]
        return count

    def originals(self, start, end):
        """放大窗口按原始行号取一页，避免把整组展开到主文档。"""
        offset = 0
        for run in self.rows:
            if run is None:
                continue
            stop = offset + len(run.lines)
            if stop > start:
                for line in run.lines[max(0, start - offset):end - offset]:
                    yield line, run.level
            if stop >= end:
                break
            offset = stop

    def _render(self, index, run, old_count, clicked=False):
        editor = self.editor
        previous = run.displayed
        if self.numbers.run is run and not self.numbers.paging:
            previous = self.numbers.anim.currentValue()
        self.numbers.cancel()
        run.displayed = len(run.lines)
        doc = editor.document()
        block = doc.findBlockByNumber(index)
        cursor = QtGui.QTextCursor(block)
        bar = editor.verticalScrollBar()
        old_scroll = bar.value()
        follow = not clicked and old_scroll >= bar.maximum() - 4
        before = None
        if clicked:
            # 快速反向时承接屏幕上的展开比例，避免从另一端重新播放。
            progress = float(bool(old_count))
            if self.transition.active and self.transition.index == index:
                progress = self.transition.fraction
            self.transition.cancel()
            opening = run.page >= 0
            if opening != bool(old_count) and editor.isVisible() and fx.anim_scale() > 0:
                before = self.transition.capture(editor, block, old_count)
            if opening:
                rect = editor.cursorRect(cursor)
                overflow = rect.bottom() + 3 * rect.height() - editor.viewport().height()
                # 尽量露出三行明细，日志区太矮时优先保留标题和翻页按钮。
                old_scroll += min(max(0, overflow), rect.top())
        fmt = block.begin().fragment().charFormat()
        state = block.userState()
        start = run.page * _PAGE
        details = run.lines[start:start + _PAGE] if run.page >= 0 else []
        # 高频更新只改标题，已显示的完整页无需重复插入。
        replace = clicked or len(run.lines) == 3 or len(details) != old_count
        self.detail_count += len(details) - run.shown
        run.shown = len(details)
        if replace:
            self.rows[index + 1:index + 1 + old_count] = [None] * run.shown
        cap = self.limit + self.detail_count
        if cap > doc.maximumBlockCount():
            doc.setMaximumBlockCount(cap)
        cursor.beginEditBlock()
        end = doc.findBlockByNumber(index + (old_count if replace else 0))
        cursor.setPosition(end.position() + end.length() - 1, QtGui.QTextCursor.KeepAnchor)
        cursor.insertText(run.caption(), fmt)
        header = cursor.blockFormat()
        if header.leftMargin() != _GUTTER:
            header.setLeftMargin(_GUTTER)
            cursor.setBlockFormat(header)
        if details and len(run.lines) > _PAGE:
            # 变化的数字范围放在按钮后面，连续翻页时点击位置固定。
            cursor.insertText("   ", fmt)
            for action, label, enabled in (
                ("prev", tr("上一页"), start > 0),
                ("next", tr("下一页"), start + len(details) < len(run.lines)),
            ):
                if action == "next":
                    cursor.insertText("\u00a0", fmt)
                link = QtGui.QTextCharFormat(fmt)
                link.setObjectType(QtGui.QTextFormat.UserObject)
                link.setVerticalAlignment(QtGui.QTextCharFormat.AlignTop)
                link.setFontWeight(QtGui.QFont.Weight.DemiBold)
                link.setAnchor(True)
                link.setAnchorHref(action if enabled else "disabled-" + action)
                link.setToolTip(label)
                cursor.insertText("\ufffc", link)
            cursor.insertText(f"   {start + 1}–{start + len(details)} / {len(run.lines)}", fmt)
        cursor.block().setUserState(state)
        if replace:
            header.setLeftMargin(0)
            for line in details:
                cursor.insertBlock(header, fmt)
                cursor.insertText(line, fmt)
                cursor.block().setUserState(state)
        cursor.endEditBlock()
        if cap < doc.maximumBlockCount():
            doc.setMaximumBlockCount(cap)
        bar.setValue(bar.maximum() if follow else old_scroll)
        self.refresh()
        if not clicked and previous and previous < run.displayed and not self.transition.active:
            self.numbers.start(doc.findBlockByNumber(index), run, previous, False)
        if before is not None:
            # 删除明细时 Qt 会合并段落，原来的 QTextBlock 已失效。
            after = self.transition.capture(editor, doc.findBlockByNumber(index), len(details))
            self.transition.play(before, after, index, opening, progress)

    def eventFilter(self, watched, event):
        kind = event.type()
        # 复用原视口的底色与实时视频，只替换 QTextEdit 本帧的正文绘制。
        if kind == QtCore.QEvent.Paint and self.transition.active:
            self.transition.paint()
            return True
        if kind in (QtCore.QEvent.Wheel, QtCore.QEvent.PaletteChange, QtCore.QEvent.Hide):
            self.transition.cancel()
            self.numbers.cancel()
        if kind == QtCore.QEvent.Leave:
            self.buttons.set_hover(None)
        if kind not in (QtCore.QEvent.MouseMove, QtCore.QEvent.MouseButtonPress,
                        QtCore.QEvent.MouseButtonDblClick, QtCore.QEvent.MouseButtonRelease):
            return False
        point = event.position().toPoint()
        index = self.editor.cursorForPosition(point).blockNumber()
        run = self.rows[index] if index < len(self.rows) else None
        header = run is not None and len(run.lines) >= 3
        action = self.editor.anchorAt(point) if header else ""
        key = (index, action) if action else None
        disabled = action.startswith("disabled")
        self.buttons.set_hover(None if disabled else key)
        if kind == QtCore.QEvent.MouseMove:
            cursor = QtCore.Qt.PointingHandCursor if header else QtCore.Qt.IBeamCursor
            watched.setCursor(QtCore.Qt.ArrowCursor if disabled else cursor)
            return False
        if event.button() != QtCore.Qt.LeftButton:
            return False
        if kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick) and key:
            self.pressed = None
            self.buttons.down = key
            watched.update()
            return True
        if kind == QtCore.QEvent.MouseButtonDblClick:
            return False
        if kind == QtCore.QEvent.MouseButtonPress:
            self.pressed = (point, run) if header else None
            return False
        if self.buttons.down:
            down, self.buttons.down = self.buttons.down, None
            watched.update()
            if down == key and action in ("next", "prev"):
                previous = run.page
                run.page += 1 if action == "next" else -1
                self._render(index, run, run.shown, clicked=True)
                self.numbers.start(self.editor.document().findBlockByNumber(index), run, previous, True)
            return True
        pressed, self.pressed = self.pressed, None
        if not pressed or pressed[1] is not run or self.editor.textCursor().hasSelection():
            return False
        if (point - pressed[0]).manhattanLength() >= QtWidgets.QApplication.startDragDistance():
            return False
        if action:
            return False
        run.page = 0 if run.page < 0 else -1
        self._render(index, run, run.shown, clicked=True)
        return False


class _ProgressLabel(QtWidgets.QLabel):
    """任务进行时只扫亮进度文字，文件名保持原色。"""

    def __init__(self):
        super().__init__()
        self.status_width = 0
        self.sweep = FrameAnim(self)
        self.sweep.setDuration(1400)  # 与开始按钮的文字波浪同周期
        self.sweep.setStartValue(0.0)
        self.sweep.setEndValue(1.0)
        self.sweep.valueChanged.connect(self._repaint_status)
        self.sweep.finished.connect(self.sync_motion)

    def sync_motion(self):
        enabled = (self.isVisible() and not self.window().isMinimized()
                   and self.status_width > 0 and fx.anim_scale() > 0)
        if enabled and self.sweep.state() == QtCore.QAbstractAnimation.Stopped:
            self.sweep.start()
        elif not enabled and self.sweep.state() == QtCore.QAbstractAnimation.Running:
            self.sweep.stop()
            self.update()

    def hideEvent(self, event):
        self.sweep.stop()
        super().hideEvent(event)

    def _repaint_status(self, _value):
        self.update(0, 0, self.status_width, self.height())

    def paintEvent(self, event):
        scale = fx.anim_scale()
        width = min(self.status_width, self.width())
        theme = getattr(self.window(), "theme", None)
        ink_color = QtGui.QColor(ink(theme, "number"))
        if scale <= 0 or width <= 0 or self.sweep.state() == QtCore.QAbstractAnimation.Stopped:
            with QtGui.QPainter(self) as painter:
                self._draw_parts(painter, width, ink_color, theme)
            return
        muted = QtGui.QColor(ink_color)
        muted.setAlphaF(ink_color.alphaF() * (1 - 0.40 * min(1.0, scale)))
        radius = width * 0.42
        center = self.sweep.currentValue() * (width + 2 * radius) - radius
        gradient = QtGui.QLinearGradient(center - radius, 0, center + radius, 0)
        # 只改变正文不透明度，亮带中心保留几个完整字形的原色。
        gradient.setColorAt(0.10, muted)
        gradient.setColorAt(0.40, ink_color)
        gradient.setColorAt(0.60, ink_color)
        gradient.setColorAt(0.90, muted)
        # 用同一行的坐标裁剪，避免分段排版导致文件名偏移。动画帧只重绘进度区。
        with QtGui.QPainter(self) as painter:
            self._draw_parts(painter, width, QtGui.QPen(QtGui.QBrush(gradient), 1), theme)

    def _draw_parts(self, painter, width, pen, theme):
        painter.setClipRect(0, 0, width, self.height())
        painter.setPen(pen)
        painter.drawText(self.contentsRect(), self.alignment(), self.text())
        if self.width() > width:
            painter.setClipRect(width, 0, self.width() - width, self.height())
            painter.setPen(QtGui.QColor(ink(theme, "path")))
            painter.drawText(self.contentsRect(), self.alignment(), self.text())


class LogProgress(QtWidgets.QWidget):
    """迁移期间共用日志脚注。进度回调只在文件完成时到达。"""

    def __init__(self, theme):
        super().__init__()
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self.label = _ProgressLabel()
        self.label.setTextFormat(QtCore.Qt.PlainText)
        self.label.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self.bar = ListProgress(theme, height=4)
        layout.addWidget(self.label)
        layout.addWidget(self.bar)
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._refresh)
        self.hide()

    def begin(self, files, size, dry_run):
        self.files = files
        self.size = size
        self.dry_run = dry_run
        self.samples = deque([(time.monotonic(), 0)])
        self.latest = (0, "", 0)
        self.bar.set_fraction(0)
        self.show()
        self._refresh()
        self.timer.start()

    def report(self, index, filename, size):
        if not self.timer.isActive():
            return
        self.latest = (index, filename, size)
        now = time.monotonic()
        if now - self.samples[-1][0] >= 0.05:
            self.samples.append((now, size))
            while len(self.samples) > 2 and self.samples[1][0] <= now - 1:
                self.samples.popleft()

    def _refresh(self):
        index, filename, size = self.latest
        fraction = size / self.size if self.size else index / max(1, self.files)
        fraction = min(1.0, max(0.0, fraction))
        self.bar.set_fraction(fraction)
        parts = [trp("{0} / {1} 个文件", index, self.files), f"{int(fraction * 100)}%"]
        start, base = self.samples[0]
        end = self.samples[-1][0]
        if self.dry_run:
            parts.insert(0, tr("模拟运行"))
        elif end - start >= 0.25 and size > base and time.monotonic() - end < 1.5:
            speed = (size - base) / (end - start)
            if speed >= 1048576:
                parts.append(f"{speed / 1048576:.1f} MiB/s")
            else:
                parts.append(f"{speed / 1024:.1f} KiB/s")
            if self.size > size:
                seconds = max(1, round((self.size - size) / speed))
                parts.append(trp("剩约 {0}:{1:02d}", *divmod(seconds, 60)))
        metrics = self.label.fontMetrics()
        width = self.label.width()
        sep = "  ·  "
        text = sep.join(parts)
        self.label.status_width = metrics.horizontalAdvance(text)
        self.label.setToolTip(text + sep + filename if filename else text)
        room = width - metrics.horizontalAdvance(text + sep)
        if filename and room > metrics.horizontalAdvance("…"):
            text += sep + metrics.elidedText(filename, QtCore.Qt.ElideMiddle, room)
        self.label.setText(metrics.elidedText(text, QtCore.Qt.ElideRight, width))
        self.label.sync_motion()

    def finish(self):
        self.timer.stop()
        self.label.status_width = 0
        self.label.clear()
        self.label.setToolTip("")
        self.hide()
