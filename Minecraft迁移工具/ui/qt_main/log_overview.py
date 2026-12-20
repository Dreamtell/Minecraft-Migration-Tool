"""Compact, clickable log overview for the Qt main window.

两种宽度（同一套点/拖跳转逻辑）：
  · 默认 14px —— 主日志卡右侧的细色条（Tk ui/log_overview.py）；
  · ≥48px   —— 放大日志窗右侧的缩略图列（Tk ui/log_minimap.py），
               用 row_with_overview(editor, theme, width=tk(120)) 一行封装。

两种宽度都是「一行日志 = 一根独立小条」：条高 1~2px，条与条之间留 1px 空隙
（PyCharm 的代码总览就是这样）。只有长日志缩放后同一处挤了多行时才合并成一根，
合并后的颜色取等级最高的那条。条的位置按「内容高与视口高的较大者」归一化，
折行的长行按其首行位置摆放。
"""

from PySide6 import QtCore, QtGui, QtWidgets


_LEVELS = {
    2: ("WARNING", "log_warning_fg", 1),
    3: ("ERROR", "log_error_fg", 0),
    4: ("SUCCESS", "log_success_fg", 2),
    5: ("SIMULATE", "log_simulate_fg", 3),
}
# 每个色点画成一根独立的小横条：条高 2px、条与条之间留 1px 空隙（PyCharm 的代码总览
# 就是这种"一行一根小条"的样子）。以前的 4px 实心块把相邻行连成一根连续的色带，
# 看着像柱子，分不出行与行。
_BAR_H = 2
_ROW_GAP = 1
_MIN_BOX_H = 12
_HIT_PAD = 2

# 两种用法：
#   · 主界面日志卡右侧的**细色条**（默认 14 逻辑像素，Tk ui/log_overview.py 同款）；
#   · 放大日志窗右侧的**缩略图列**（Tk ui/log_minimap.py 那种）。窗口够宽（≥ _MINIMAP_W）
#     就按缩略图画：每行一条小横条，等级行按日志配色上色，还能看出空行与长短。
# 交互（点/拖跳转、视口框）两种模式完全一样。
_MINIMAP_W = 48
_MINIMAP_CHARS = 100        # 一条横条最多代表这么多个字符（再长就占满整列）
_INFO_MIX = 0.30            # INFO 行横条 = 日志底色往正文色混这么多（压低，让彩色行跳出来）
_SIDE_MIX = 0.12            # 缩略图左边那条 1px 分隔线
_BAND_ALPHA = 46            # 等级行的淡色底


def _mix(a, b, amount):
    ca, cb = QtGui.QColor(a), QtGui.QColor(b)
    return QtGui.QColor(*(round(x + (y - x) * amount) for x, y in zip(
        (ca.red(), ca.green(), ca.blue()), (cb.red(), cb.green(), cb.blue()))))


class LogOverview(QtWidgets.QWidget):
    """Paint log-level marks and a draggable viewport indicator beside a QTextEdit.

    直接放进任意横向布局即可（主日志卡、放大日志窗都用同一份）：

        overview = LogOverview(editor, theme, host, width=tk(120))

    width 不给就是主界面那条 14px 细色条；给到 48 以上就按缩略图列画。
    """

    def __init__(self, editor, theme, parent=None, width=None):
        super().__init__(parent)
        self.editor = editor
        self.theme = dict(theme)
        self._pixmap = QtGui.QPixmap()
        self._markers = []
        self._segments = []
        self._layout_key = None
        self._dragging = False
        self._grab_offset = 0.0
        self._refresh_timer = QtCore.QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(80)
        self._refresh_timer.timeout.connect(self._rebuild)
        self._fixed_width = max(8, int(width)) if width else 14
        self.setFixedWidth(self._fixed_width)
        self.setMinimumHeight(1)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self._editor_viewport = self.editor.viewport()

        document = self.editor.document()
        document.contentsChanged.connect(self.schedule_rebuild)
        document.documentLayout().documentSizeChanged.connect(self.schedule_rebuild)
        self.editor.verticalScrollBar().valueChanged.connect(self._on_scroll)
        self.editor.verticalScrollBar().rangeChanged.connect(self.schedule_rebuild)
        self.editor.installEventFilter(self)
        self._editor_viewport.installEventFilter(self)
        self.schedule_rebuild()

    def width_is_minimap(self):
        """够宽就按缩略图列画（主日志卡的细色条走另一条绘制路径）。"""
        return self.width() >= _MINIMAP_W

    def _geometry_key(self, revision=None):
        # 翻页时字数和行数可能完全相同，仍须按新页的等级和行长绘制。
        if revision is None:
            revision = self.editor.document().revision()
        return (self.width_is_minimap(), self.height(), self._editor_viewport.size(),
                revision)

    def text_recolored(self, previous_revision):
        # 只合并文字颜色也会触发 contentsChanged。仅在旧布局有效时跳过这次重排。
        if self._layout_key == self._geometry_key(previous_revision):
            self._layout_key = self._geometry_key()
            self._refresh_timer.stop()

    def set_theme(self, theme):
        self.theme = dict(theme)
        # 换肤动画马上会截图。文档和布局均未变化时直接给现有标记换色。
        if self._layout_key == self._geometry_key():
            self._paint_track()
        else:
            self._refresh_timer.stop()
            self._rebuild()

    def schedule_rebuild(self, *_args):
        if not self._refresh_timer.isActive():
            self._refresh_timer.start()

    def eventFilter(self, watched, event):
        if (watched is self.editor or watched is self._editor_viewport) and \
                event.type() == QtCore.QEvent.Resize:
            self.schedule_rebuild()
        return super().eventFilter(watched, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.schedule_rebuild()

    def _view_fraction(self):
        view_h = max(1, self.editor.viewport().height())
        doc_h = max(float(self.editor.document().documentLayout().documentSize().height()),
                    float(view_h))
        return min(1.0, view_h / doc_h)

    def _viewport_center_fraction(self):
        bar = self.editor.verticalScrollBar()
        maximum = bar.maximum()
        view_fraction = self._view_fraction()
        top = (bar.value() / maximum) * (1.0 - view_fraction) if maximum else 0.0
        return top + view_fraction / 2.0

    def _viewport_box(self):
        bar = self.editor.verticalScrollBar()
        height = max(1, self.height())
        maximum = max(0, bar.maximum())
        view_fraction = self._view_fraction()
        # 一屏就放得下（或只多出几个像素）时不画框：这时框会铺满整根总览条，
        # 看着像"日志已经满了"，其实用户根本没滚过。同 Tk 的 _box_geom
        # （yview 覆盖 ≥ 99.9% 就返回 None）。
        if maximum <= 4 or view_fraction >= 0.995:
            return None

        box_h = max(_MIN_BOX_H, min(height, height * view_fraction))
        center = self._viewport_center_fraction() * height
        # Markers are painted on integer rows.  Expanding the hit box to the
        # surrounding integer rows keeps a marker and its viewport indicator
        # aligned at fractional document positions (notably at 125% scaling).
        y0 = max(0.0, min(height - box_h, center - box_h / 2.0))
        y1 = min(float(height), y0 + box_h)
        return float(max(0, int(y0))), float(min(height, int(y1 + 0.9999)))

    def _bar_metrics(self, height):
        """每行小条的高度与行距（= 条高 + _ROW_GAP）。

        总览条被压到只有两三个像素高时条高退到 1px，否则固定 2px：
        1px 的条在十几像素宽的色条里也看得见，2px 则和 PyCharm 代码总览的细条一致。
        """
        bar_h = _BAR_H if height >= _BAR_H + _ROW_GAP else 1
        return bar_h, bar_h + _ROW_GAP

    def _layout_rows(self, items, ranks, height):
        """把每一行日志摆成一根独立的小条：条高 bar_h、条间留 _ROW_GAP 的空隙。

        items 是 [(y, 等级, 载荷)]，按 y 顺序逐行放（居中在那一行的位置上）；只有它
        和上一根会撞在一起（长日志缩放后 1px 就是好几行）时才并进上一根，等级取最高
        的那条（ERROR 压过 WARNING，原有优先级不变）。返回 [[y0, y1, 等级, [载荷]]]，
        这里的 y0/y1 就是实际绘制的几何，点击吸附、跳转、可见区框全跟着它走。
        """
        bar_h, _pitch = self._bar_metrics(height)
        last_top = height - bar_h
        rows = []
        for y, state, payload in sorted(items, key=lambda item: item[0]):
            top = max(0, min(last_top, y - bar_h // 2))
            if rows and top < rows[-1][1] + _ROW_GAP:
                row = rows[-1]
                if state is not None and (row[2] is None or ranks[state] < ranks[row[2]]):
                    row[2] = state
                row[3].append(payload)
                continue
            rows.append([top, min(height, top + bar_h), state, [payload]])
        return rows

    def _rebuild(self):
        height = max(1, self.height())
        minimap = self.width_is_minimap()

        doc = self.editor.document()
        doc_layout = doc.documentLayout()
        # ⚠ 分母取「内容高」和「视口高」的较大者：日志还没写满一屏时，按内容高
        # 归一化会把那几行摊满整根总览条，看着像"已经满了"；按视口高算，内容
        # 只占顶部对应的那一截，下面留空——和滚动条"不可滚"的状态一致。
        doc_h = max(1.0, float(doc_layout.documentSize().height()),
                    float(max(1, self.editor.viewport().height())))
        markers = []
        blocks = []                     # 缩略图用：每行的 y、等级、长度比例、块号
        block = doc.begin()
        while block.isValid():
            state = block.userState()
            rect = doc_layout.blockBoundingRect(block)
            # Match Tk's line-start position: a wrapped paragraph is marked at its
            # first visual line, not at the paragraph's vertical midpoint.
            y = max(0, min(height - 1, round(rect.top() * height / doc_h)))
            if state in _LEVELS:
                markers.append((y, block.blockNumber(), state))
            if minimap:
                body = block.text().strip()
                frac = min(1.0, len(body) / float(_MINIMAP_CHARS)) if body else 0.0
                blocks.append((y, state if state in _LEVELS else None, frac,
                               block.blockNumber()))
            block = block.next()

        ranks = {state: level[2] for state, level in _LEVELS.items()}
        if minimap:
            # 缩略图把每一行日志都画出来（含 INFO），条位所以按 blocks 排；
            # 命中用的 _segments 直接由这套几何生成，不会和画出来的错位。
            items = [(y, state, (y, block_number, state, frac))
                     for y, state, frac, block_number in blocks
                     if state is not None or frac > 0]
        else:
            items = [(y, state, (y, block_number, state))
                     for y, block_number, state in markers]
        self._markers = markers
        self._segments = self._layout_rows(items, ranks, height)
        self._layout_key = self._geometry_key()
        self._paint_track()

    def _paint_track(self):
        width, height = max(1, self.width()), max(1, self.height())
        dpr = max(1.0, self.devicePixelRatioF())
        pixmap = QtGui.QPixmap(round(width * dpr), round(height * dpr))
        pixmap.setDevicePixelRatio(dpr)
        bg = QtGui.QColor(self.theme.get("bg", "#2e2e2e"))
        fg = QtGui.QColor(self.theme.get("fg", "#ffffff"))
        minimap = self.width_is_minimap()
        if minimap and self.theme.get("log_bg"):
            bg = QtGui.QColor(self.theme["log_bg"])
        pixmap.fill(bg if minimap else _mix(bg, fg, 0.10))
        palette = {state: QtGui.QColor(self.theme.get(key, "#888888"))
                   for state, (_name, key, _priority) in _LEVELS.items()}
        painter = QtGui.QPainter(pixmap)
        if minimap:
            self._paint_minimap(painter, width, height, self._segments, palette, bg, fg)
        else:
            for y0, y1, state, _marks in self._segments:
                painter.fillRect(QtCore.QRectF(1, y0, width - 2, y1 - y0), palette[state])

        painter.end()
        self._pixmap = pixmap
        self.update()

    def _paint_minimap(self, painter, width, height, rows, palette, bg, fg):
        """缩略图列：每行一条横条（长度 ∝ 字符数），等级行上色 + 淡色底。

        几何由 _layout_rows 给：一行一根 1~2px 的小条，条与条之间留 1px 空隙，
        不再把相邻行连成一片。同一根里挤了多行日志时，颜色取等级最高的那条、
        长度取最长的 —— 和总览条"ERROR 压过 WARNING"的优先级一致。
        """
        painter.fillRect(QtCore.QRectF(0, 0, 1, height), _mix(bg, fg, _SIDE_MIX))
        info = _mix(bg, fg, _INFO_MIX)
        span = max(2.0, width - 6.0)
        for y0, y1, state, payload in rows:
            frac = max((item[3] for item in payload), default=0.0)
            if state == 3:                  # 只有 ERROR 行垫淡色底（同 Tk 缩略图）
                band = QtGui.QColor(palette[state])
                band.setAlpha(_BAND_ALPHA)
                painter.fillRect(QtCore.QRectF(0, y0, width, y1 - y0), band)
            color = palette[state] if state is not None else info
            painter.fillRect(QtCore.QRectF(3, y0, max(2.0, frac * span), y1 - y0), color)

    def _accent_color(self):
        """与卡片总览共用经过深浅主题对比度调整的强调色，兼容显式覆盖。"""
        return QtGui.QColor(self.theme.get("accent") or self.theme.get("card_sel_bar") or "#4a90d9")

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        if not self._pixmap.isNull():
            painter.drawPixmap(0, 0, self._pixmap)
        box = self._viewport_box()
        if box is not None:
            y0, y1 = box
            accent = self._accent_color()
            fill = QtGui.QColor(accent)
            fill.setAlpha(70)
            painter.fillRect(QtCore.QRectF(1, y0, self.width() - 2, y1 - y0), fill)
            painter.setPen(QtGui.QPen(accent, 1))
            painter.drawRect(QtCore.QRectF(1.5, y0 + 0.5, self.width() - 3,
                                           max(1.0, y1 - y0 - 1)))

    def _snap(self, y):
        nearest = None
        nearest_distance = None
        for y0, y1, state, marks in self._segments:
            distance = 0 if y0 <= y < y1 else min(abs(y - y0), abs(y - y1))
            if distance <= _HIT_PAD and (nearest_distance is None or
                                         distance < nearest_distance):
                nearest = (state, marks)
                nearest_distance = distance
        if nearest is None:
            return None
        state, marks = nearest
        marker = min((item for item in marks if item[2] == state),
                     key=lambda item: abs(item[0] - y), default=None)
        return (marker[1], marker[2]) if marker is not None else None

    def _block_start_visible(self, block_number):
        block = self.editor.document().findBlockByNumber(block_number)
        if not block.isValid():
            return False
        rect = self.editor.cursorRect(QtGui.QTextCursor(block))
        return rect.bottom() >= 0 and rect.top() < self.editor.viewport().height()

    def _goto_block(self, block_number):
        block = self.editor.document().findBlockByNumber(block_number)
        if not block.isValid():
            return
        line_y = self.editor.cursorRect(QtGui.QTextCursor(block)).top()
        center_y = self.editor.viewport().height() / 2.0
        bar = self.editor.verticalScrollBar()
        bar.setValue(max(0, min(bar.maximum(), round(bar.value() + line_y - center_y))))

    def _center_on(self, center_fraction):
        bar = self.editor.verticalScrollBar()
        maximum = bar.maximum()
        view_fraction = self._view_fraction()
        travel_fraction = 1.0 - view_fraction
        if maximum <= 0 or travel_fraction <= 0:
            return
        top = max(0.0, min(travel_fraction, center_fraction - view_fraction / 2.0))
        bar.setValue(round(top / travel_fraction * maximum))

    def _frac_at(self, y):
        return max(0.0, min(1.0, float(y) / max(1, self.height())))

    def _jump_to(self, y):
        marker = self._snap(round(y))
        if marker is not None:
            self._goto_block(marker[0])
        else:
            self._center_on(self._frac_at(y))

    def _on_scroll(self, *_args):
        self.update()

    def mousePressEvent(self, event):
        if event.button() != QtCore.Qt.LeftButton:
            return super().mousePressEvent(event)

        y = event.position().y()
        marker = self._snap(round(y))
        box = self._viewport_box()
        if box is not None and box[0] <= y <= box[1] and \
                (marker is None or self._block_start_visible(marker[0])):
            self._dragging = True
            self._grab_offset = self._frac_at(y) - self._viewport_center_fraction()
            event.accept()
            return

        if marker is not None:
            self._goto_block(marker[0])
        else:
            self._center_on(self._frac_at(y))
        self._dragging = True
        self._grab_offset = self._frac_at(y) - self._viewport_center_fraction()
        event.accept()

    def mouseMoveEvent(self, event):
        if not self._dragging:
            return super().mouseMoveEvent(event)
        center = self._frac_at(event.position().y()) - self._grab_offset
        self._center_on(center)
        event.accept()

    def mouseReleaseEvent(self, event):
        self._dragging = False
        self._grab_offset = 0.0
        super().mouseReleaseEvent(event)


def row_with_overview(editor, theme, width=None):
    """把编辑器和总览列装进一个横向行，返回 (row, overview)。

    放大日志窗只差这两行：

        self._log_big_row, self._log_big_overview = row_with_overview(
            self._log_big_text, self.theme)
        v.addWidget(self._log_big_row, 1)

    width 不给就是 Tk 缩略图的 120 物理像素（按屏幕缩放换成逻辑像素）。
    editor 会从原来的父控件挪进 row（Qt 自己 reparent）。
    """
    if width is None:
        try:
            from ui.qt_main.grad_button import tk
            width = tk(120)
        except Exception:
            width = 120
    row = QtWidgets.QWidget()
    layout = QtWidgets.QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(4)
    layout.addWidget(editor, 1)
    overview = LogOverview(editor, theme, row, width=width)
    layout.addWidget(overview)
    return row, overview
