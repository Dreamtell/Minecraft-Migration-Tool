"""执行日志的可见行映射。原文只保存脱敏后的字符串，明细按页临时排版。"""
from collections import deque
from dataclasses import dataclass
import time

from PySide6 import QtCore, QtGui, QtWidgets

from ui.qt_frame_anim import FrameAnim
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
    page: int = -1
    shown: int = 0

    def caption(self):
        recent = self.lines[-1][len(self.prefix):]
        title = trp(_TEMPLATES[self.level][1], len(self.lines))
        if self.page < 0:
            return trp("▶ {0}  ·  最近 {1}", title, recent)
        return "▼ " + title


class _FoldTransition(QtWidgets.QWidget):
    """点击时抓取变化区域，按展开方向揭示新行，避免新旧文字叠印。"""

    def __init__(self, viewport):
        super().__init__(viewport)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.hide()
        self.anim = FrameAnim(self)
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        self.anim.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        self.anim.valueChanged.connect(self._step)
        self.anim.finished.connect(self.hide)

    def capture(self, top, arrow, angle):
        self.anim.stop()
        self.hide()
        viewport = self.parentWidget()
        scale = fx.anim_scale()
        if not viewport.isVisible() or scale <= 0:
            return
        rect = viewport.rect()
        rect.setTop(max(0, top))
        if rect.isEmpty():
            return
        self.setGeometry(rect)
        self.image = viewport.grab(rect)
        self.arrow = arrow.translated(-rect.topLeft())
        self.angle = angle
        self.phase = 0.0
        self.anim.setDuration(max(1, round(180 * scale)))
        self.show()
        self.raise_()
        self.anim.start()

    def _step(self, phase):
        self.phase = phase
        self.update()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        height = round(self.height() * (1.0 - self.phase))
        top = 0 if self.angle < 0 else self.height() - height
        painter.save()
        painter.setClipRect(0, top, self.width(), height)
        painter.drawPixmap(0, 0, self.image)
        painter.restore()
        if self.angle:
            # 单独旋转箭头，文字保持在原像素位置，避免整行随动画抖动。
            # 用箭头左侧的空白列遮住新旧两个静态字形。
            strip = QtCore.QRectF(self.arrow.x() - 1, self.arrow.y(), 1, self.arrow.height())
            scale = self.image.devicePixelRatio()
            source = QtCore.QRectF(strip.x() * scale, strip.y() * scale,
                                   scale, strip.height() * scale)
            painter.drawPixmap(QtCore.QRectF(self.arrow), self.image, source)
            painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
            center = QtCore.QRectF(self.arrow).center()
            painter.translate(center)
            painter.rotate(self.angle * self.phase)
            painter.translate(-center)
            painter.setClipRect(self.arrow)
            painter.drawPixmap(0, 0, self.image)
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
        editor.viewport().setMouseTracking(True)
        editor.viewport().installEventFilter(self)
        self.clear()

    def clear(self):
        self.timer.stop()
        self.transition.anim.stop()
        self.transition.hide()
        self.editor.document().setMaximumBlockCount(self.limit)
        self.rows = []
        self.tail = None
        self.detail_count = 0
        self.total = 0
        self.discarded = 0
        self.pressed = None

    def append(self, message, level):
        """返回 True 表示已经并入摘要，无需追加正文块。"""
        normalized = message.replace("\r\n", "\n").replace("\r", "\n")
        lines = normalized.replace("\u2029", "\n").split("\n")
        self.total += len(lines)
        template = _TEMPLATES.get(level)
        prefix = trp(template[0], "") if template and len(lines) == 1 else ""
        if not prefix or not message.startswith(prefix) or len(message) == len(prefix):
            self.flush()
            self.tail = None
            self.rows.extend(_Run(level, [line]) for line in lines)
            return False

        if self.tail is None or self.tail.level != level or self.tail.prefix != prefix:
            self.flush()
            self.tail = _Run(level, [message], prefix)
            self.rows.append(self.tail)
            return False

        run = self.tail
        run.lines.append(message)
        if len(run.lines) == 2:
            self.rows.append(None)
            return False
        if len(run.lines) == 3:
            self.flush_fades()
            self._render(len(self.rows) - 2, run, 1)
        elif not self.timer.isActive():
            self.timer.start()
        return True

    def flush(self):
        if self.timer.isActive():
            self.timer.stop()
            run = self.tail
            self._render(len(self.rows) - 1 - run.shown, run, run.shown)

    def trim(self, count):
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
        doc = editor.document()
        block = doc.findBlockByNumber(index)
        cursor = QtGui.QTextCursor(block)
        bar = editor.verticalScrollBar()
        old_scroll = bar.value()
        follow = not clicked and old_scroll >= bar.maximum() - 4
        if clicked:
            rect = editor.cursorRect(cursor)
            # 摘要贴近底部时，至少露出前三行，翻页不滚走标题。
            if run.page >= 0:
                overflow = rect.bottom() + 3 * rect.height() - editor.viewport().height()
                old_scroll += max(0, overflow)
            moved = old_scroll != bar.value()
            after_arrow = QtGui.QTextCursor(cursor)
            after_arrow.movePosition(QtGui.QTextCursor.NextCharacter)
            arrow = rect.united(editor.cursorRect(after_arrow))
            angle = 0
            if not moved and bool(old_count) != (run.page >= 0):
                angle = -90 if old_count else 90
            self.transition.capture(0 if moved else rect.top(), arrow, angle)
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
        if details and len(run.lines) > _PAGE:
            cursor.insertText(f"   {start + 1}–{start + len(details)} / {len(run.lines)}", fmt)
            for action, label, enabled in (
                ("prev", tr("上一页"), start > 0),
                ("next", tr("下一页"), start + len(details) < len(run.lines)),
            ):
                if enabled:
                    link = QtGui.QTextCharFormat(fmt)
                    link.setAnchor(True)
                    link.setAnchorHref(action)
                    link.setFontUnderline(True)
                    cursor.insertText("   " + label, link)
        cursor.block().setUserState(state)
        if replace:
            for line in details:
                cursor.insertBlock(block.blockFormat(), fmt)
                cursor.insertText(line, fmt)
                cursor.block().setUserState(state)
        cursor.endEditBlock()
        if cap < doc.maximumBlockCount():
            doc.setMaximumBlockCount(cap)
        bar.setValue(bar.maximum() if follow else old_scroll)
        self.refresh()

    def eventFilter(self, watched, event):
        kind = event.type()
        # 展开时滚动条出现也会触发 Resize，视口会自行裁掉溢出的快照。
        if kind == QtCore.QEvent.Wheel:
            self.transition.hide()
        if kind not in (QtCore.QEvent.MouseMove, QtCore.QEvent.MouseButtonPress,
                        QtCore.QEvent.MouseButtonRelease):
            return False
        point = event.position().toPoint()
        index = self.editor.cursorForPosition(point).blockNumber()
        run = self.rows[index] if index < len(self.rows) else None
        header = run is not None and len(run.lines) >= 3
        if kind == QtCore.QEvent.MouseMove:
            watched.setCursor(QtCore.Qt.PointingHandCursor if header else QtCore.Qt.IBeamCursor)
            return False
        if event.button() != QtCore.Qt.LeftButton:
            return False
        if kind == QtCore.QEvent.MouseButtonPress:
            self.pressed = (point, run) if header else None
            return False
        pressed, self.pressed = self.pressed, None
        if not pressed or pressed[1] is not run or self.editor.textCursor().hasSelection():
            return False
        if (point - pressed[0]).manhattanLength() >= QtWidgets.QApplication.startDragDistance():
            return False
        action = self.editor.anchorAt(point)
        if action == "next":
            run.page += 1
        elif action == "prev":
            run.page -= 1
        else:
            run.page = 0 if run.page < 0 else -1
        self._render(index, run, run.shown, clicked=True)
        return False


class LogProgress(QtWidgets.QWidget):
    """迁移期间共用日志脚注。进度回调只在文件完成时到达。"""

    def __init__(self, theme):
        super().__init__()
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self.label = QtWidgets.QLabel()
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
        self.label.setToolTip(text + sep + filename if filename else text)
        room = width - metrics.horizontalAdvance(text + sep)
        if filename and room > metrics.horizontalAdvance("…"):
            text += sep + metrics.elidedText(filename, QtCore.Qt.ElideMiddle, room)
        self.label.setText(metrics.elidedText(text, QtCore.Qt.ElideRight, width))

    def finish(self):
        self.timer.stop()
        self.label.clear()
        self.label.setToolTip("")
        self.hide()
