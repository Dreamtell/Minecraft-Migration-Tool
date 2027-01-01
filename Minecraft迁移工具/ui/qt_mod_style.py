"""Qt 模组卡片与详情共用的绘制和短过渡。"""
from __future__ import annotations

from html import escape
from math import sin, tau

from PySide6 import QtCore, QtGui, QtWidgets

from ui.qt_data_colors import ink, qt_ranges
from ui.qt_frame_anim import FrameAnim
from ui.qt_scenery import Scenery
from utils import fx

Qt = QtCore.Qt


def cards_qss(theme, edge):
    return f"""
        QListView {{ background:{theme['bg']}; border:none; outline:none; }}
        QScrollBar:vertical {{ background:transparent; width:10px; margin:2px; }}
        QScrollBar::handle:vertical {{ background:{edge}; min-height:24px; border-radius:3px; }}
        QScrollBar::handle:vertical:hover {{ background:{theme['card_sel_bar']}; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height:0; }}
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background:transparent; }}
    """


def fallback_icon(title):
    """同名条目在列表和详情中使用相同的像素方块。"""
    name = str(title or "M").strip() or "M"
    colors = ("#298478", "#5964be", "#af5a44", "#3876b7", "#9060b3", "#397b50")
    base = QtGui.QColor(colors[sum(map(ord, name)) % len(colors)])
    pm = QtGui.QPixmap(112, 112)
    pm.fill(Qt.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    path = QtGui.QPainterPath()
    path.addRoundedRect(QtCore.QRectF(pm.rect()), 24, 24)
    p.setClipPath(path)
    gradient = QtGui.QLinearGradient(0, 0, 90, 112)
    gradient.setColorAt(0, base.lighter(130))
    gradient.setColorAt(1, base.darker(140))
    p.fillRect(pm.rect(), gradient)
    for x, y in ((0, 1), (1, 0), (2, 0), (5, 7), (6, 6), (7, 5), (7, 7)):
        p.fillRect(x * 14, y * 14, 14, 14, QtGui.QColor(255, 255, 255, 34))
    p.setPen(Qt.white)
    p.setFont(QtGui.QFont("Microsoft YaHei", 36, QtGui.QFont.Bold))
    p.drawText(pm.rect(), Qt.AlignCenter, name[0].upper()[:1])
    p.end()
    return pm


def draw_icon(p, rect, pm):
    path = QtGui.QPainterPath()
    path.addRoundedRect(rect, rect.width() / 5, rect.height() / 5)
    p.save()
    p.setClipPath(path, Qt.IntersectClip)
    p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
    p.fillRect(rect, QtGui.QColor(255, 255, 255, 32))
    size = QtCore.QSizeF(pm.size()).scaled(rect.size(), Qt.KeepAspectRatio)
    target = QtCore.QRectF(QtCore.QPointF(), size)
    target.moveCenter(rect.center())
    p.drawPixmap(target, pm, QtCore.QRectF(pm.rect()))
    p.restore()


class SingleLineLabel(QtWidgets.QLabel):
    """长文件名、搜索提示不撑宽弹窗；悬停能查看完整内容。"""

    def __init__(self, text=""):
        super().__init__()
        self._data_theme = self._line_cache = None
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self.setText(text)

    def setText(self, text, *, data_kind=None):
        self._data_kind = data_kind
        self._line_cache = None
        super().setText(text)
        self.setToolTip(f"<p>{escape(text)}</p>" if text else "")

    def set_theme(self, theme):
        """数据行按需启用分段上色。普通标题、简介保持原有样式。"""
        self._data_theme = theme
        self._line_cache = None
        self.update()

    def clear(self):
        self.setText("")

    def _colored_line(self, line):
        # 先识别完整文件名，再把颜色裁到省略后可见的 UTF-16 字符范围。
        length = len(line.encode("utf-16-le", "surrogatepass")) // 2
        formats = []
        for start, size, kind in qt_ranges(self.text()):
            if start >= length:
                break
            span = QtGui.QTextLayout.FormatRange()
            span.start, span.length = start, min(size, length - start)
            fmt = QtGui.QTextCharFormat()
            fmt.setForeground(QtGui.QColor(ink(self._data_theme, kind)))
            span.format = fmt
            formats.append(span)
        if not formats:
            return None
        layout = QtGui.QTextLayout(line, self.font(), self)
        layout.setFormats(formats)
        layout.setCacheEnabled(True)
        layout.beginLayout()
        layout.createLine()
        layout.endLayout()
        return layout

    def paintEvent(self, event):
        key = self.text(), self.width(), self.font().key(), self.logicalDpiY()
        if self._line_cache is None or self._line_cache[0] != key:
            line = self.fontMetrics().elidedText(self.text(), Qt.ElideRight, self.width())
            layout = self._colored_line(line) if self._data_theme and not self._data_kind else None
            self._line_cache = key, line, layout
        _, line, layout = self._line_cache
        with QtGui.QPainter(self) as p:
            color = self.palette().windowText().color()
            if self._data_theme and self._data_kind:
                color = QtGui.QColor(ink(self._data_theme, self._data_kind))
            p.setPen(color)
            if layout is None:
                p.drawText(self.rect(), self.alignment(), line)
                return
            box = QtWidgets.QStyle.alignedRect(self.layoutDirection(), self.alignment(),
                                               layout.boundingRect().size().toSize(), self.rect())
            layout.draw(p, QtCore.QPointF(box.topLeft()))


class FilterCombo(QtWidgets.QComboBox):
    """圆角下拉区覆盖原生边框时，补回方向指示。"""

    def wheelEvent(self, event):
        # 路过收起的筛选器时不要误改版本并触发网络请求。
        event.ignore()

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(QtGui.QPen(self.palette().buttonText().color(), 1.5,
                            Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.translate(self.width() - 13, self.height() / 2)
        p.drawPolyline([QtCore.QPointF(-4, -2), QtCore.QPointF(0, 2), QtCore.QPointF(4, -2)])
        p.end()


class _SearchLens(QtWidgets.QWidget):
    """沿横向八字轨迹探查，只有搜索提示可见时才订阅帧时钟。"""

    def __init__(self):
        super().__init__()
        self.setFixedSize(128, 74)
        self._busy = False
        self._scan = FrameAnim(self)
        self._scan.setDuration(1560)
        self._scan.setStartValue(0.0)
        self._scan.setEndValue(1.0)
        self._scan.valueChanged.connect(self.update)
        self._scan.finished.connect(self._sync)
        # 合并相邻像素，亚像素平移时方块之间不会露出背景。
        path = QtGui.QPainterPath()
        for y, line in enumerate(("  ####", " #    #", "# #    #", "#      #",
                                  "#      #", "#      #", " #    ##", "  #######",
                                  "       ###", "        ##")):
            for x, block in enumerate(line):
                if block == "#":
                    path.addRect(x * 6, y * 6, 6, 6)
        self._lens = path.simplified()

    def set_busy(self, busy):
        self._busy = busy
        self._sync()

    def _sync(self):
        if self._busy and self.isVisible() and fx.anim_scale():
            self._scan.start()
        else:
            self._scan.stop()
            self._scan.setCurrentTime(0)

    def showEvent(self, event):
        super().showEvent(event)
        self._sync()

    def hideEvent(self, event):
        self._scan.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        angle = tau * self._scan.currentValue()
        sweep = sin(angle)
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.translate(34 + 18 * sweep, 7 - 5 * sin(2 * angle))
        p.fillPath(self._lens, self.color)
        # 探到两端时，镜框旁闪一下十字星。
        p.setOpacity(sweep ** 6)
        x = 59 if sweep > 0 else -11
        p.fillRect(x - 6, 8, 12, 4, self.color)
        p.fillRect(x - 2, 4, 4, 4, self.color)
        p.fillRect(x - 2, 12, 4, 4, self.color)
        p.end()


class SearchPlaceholder(QtWidgets.QWidget):
    """搜索期间和没有结果时占用列表位置。"""

    def __init__(self, theme):
        super().__init__()
        layout = QtWidgets.QVBoxLayout(self)
        layout.addStretch()
        self.icon = _SearchLens()
        layout.addWidget(self.icon, 0, Qt.AlignCenter)
        self.message = QtWidgets.QLabel()
        self.message.setAlignment(Qt.AlignCenter)
        self.message.setTextFormat(Qt.PlainText)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.scene = Scenery("observatory", theme, 112)
        layout.addWidget(self.scene)
        layout.addStretch()
        self.set_theme(theme)

    def set_theme(self, theme):
        self.scene.set_theme(theme)
        self.message.setStyleSheet("color:%s; font-size:10pt;" % theme["muted_fg"])
        self.icon.color = QtGui.QColor(theme["card_sel_bar"])
        self.icon.update()


class ModBanner(QtWidgets.QWidget):
    """分层像素山景。按尺寸缓存，日月在首次展示时升起。"""

    def __init__(self, item, dark):
        super().__init__()
        self.dark = dark
        self.title = str(item.title)
        self.filename = str(item.name)
        self.setToolTip(self.filename)
        self.setAccessibleName(self.title)
        self.icon = QtGui.QPixmap(item.icon_path) if item.icon_path else QtGui.QPixmap()
        if self.icon.isNull():
            self.icon = fallback_icon(self.title)
        self.setFixedHeight(110)
        self._landscape = None
        self._rise = 1.0
        self._deferred = False
        self._anim = FrameAnim(self)
        self._anim.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._step)

    def showEvent(self, event):
        super().showEvent(event)
        self._start_rise()

    def defer_rise(self, deferred):
        """详情侧滑期间展示日月的起点，交还实时页面时再起播。"""
        if self._deferred != deferred:
            self._deferred = deferred
            if self.isVisible():
                self._start_rise()

    def _start_rise(self):
        self._anim.stop()
        if self._deferred:
            self._step(0.)
            return
        duration = min(280, fx.ms(260, floor=0))
        if duration:
            self._anim.setDuration(duration)
            self._anim.setStartValue(0.0)
            self._anim.setEndValue(1.0)
            self._anim.start()
        else:
            self._step(1.0)

    def hideEvent(self, event):
        self._anim.stop()
        super().hideEvent(event)

    def _step(self, progress):
        self._rise = progress
        self.update(self.width() - 194, 4, 56, 90)

    def _mountains(self):
        pm = QtGui.QPixmap(self.size())
        pm.fill(Qt.transparent)
        p = QtGui.QPainter(pm)
        width, height = self.width(), self.height()
        colors = (("#53609b", "#334477", "#162e50") if self.dark
                  else ("#67b9bd", "#398e96", "#176972"))
        # 沿山脊按 5px 台阶采样，近景再叠松林。
        for color, peaks in zip(colors, (
                (70, 58, 81, 51, 65, 24, 66, 79, 39, 64, 31),
                (80, 72, 88, 67, 42, 76, 84, 56, 81, 61, 50),
                (95, 85, 96, 89, 77, 94, 80, 100, 92, 83, 77))):
            for x in range(0, width, 5):
                pos = x * 10 / width
                i = int(pos)
                y = peaks[i] + (peaks[i + 1] - peaks[i]) * (pos - i)
                p.fillRect(x, int(y // 5) * 5, 5, height, QtGui.QColor(color))
        for offset, scale in ((18, 6), (55, 4), (79, 5), (120, 3), (218, 3),
                              (248, 4), (290, 6), (319, 4), (359, 3)):
            x = width - offset
            for i, half in enumerate((0, 1, 1, 2, 1, 2, 3, 0, 0, 0)):
                p.fillRect(x - half * scale, height - (10 - i) * scale - 10,
                           (2 * half + 1) * scale, scale, QtGui.QColor(colors[-1]))
        p.end()
        return pm

    def paintEvent(self, event):
        key = self.width(), self.dark
        if self._landscape is None or self._key != key:
            self._landscape = self._mountains()
            self._key = key
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        clip = QtGui.QPainterPath()
        clip.addRoundedRect(QtCore.QRectF(self.rect()), 14, 14)
        p.setClipPath(clip)
        sky = QtGui.QLinearGradient(0, 0, 0, self.height())
        sky.setColorAt(0, QtGui.QColor("#212e66" if self.dark else "#50b8dc"))
        sky.setColorAt(1, QtGui.QColor("#db91a0" if self.dark else "#ffdd9c"))
        p.fillRect(self.rect(), sky)
        for x, y in ((46, 15), (116, 32), (206, 12), (258, 34), (320, 14), (401, 24)):
            p.fillRect(self.width() - x, y, 3 if self.dark else 42,
                       3 if self.dark else 5, QtGui.QColor(255, 255, 255, 164))
        x, y = self.width() - 181, 17 + 34 * (1 - self._rise)
        for pad in (6, 12):
            p.fillRect(QtCore.QRectF(x - pad, y - pad, 30 + pad * 2, 30 + pad * 2),
                       QtGui.QColor(255, 244, 192, 30))
        p.fillRect(QtCore.QRectF(x, y, 30, 30), QtGui.QColor("#ffefbf"))
        p.drawPixmap(0, 0, self._landscape)
        shade = QtGui.QLinearGradient(0, 0, self.width(), 0)
        shade.setColorAt(0, QtGui.QColor("#192643" if self.dark else "#10536a"))
        shade.setColorAt(.48, QtGui.QColor(13, 36, 62, 192))
        shade.setColorAt(.80, Qt.transparent)
        p.fillRect(self.rect(), shade)
        draw_icon(p, QtCore.QRectF(22, 23, 64, 64), self.icon)
        for text, top, size, color, mode in (
                (self.title, 23, 17, "#ffffff", Qt.ElideRight),
                (self.filename, 56, 10, "#dceaf8", Qt.ElideMiddle)):
            font = QtGui.QFont("Microsoft YaHei", size)
            font.setBold(size == 17)
            p.setFont(font)
            p.setPen(QtGui.QColor(color))
            rect = QtCore.QRect(104, top, int(self.width() * .67) - 104, 32)
            p.drawText(rect, Qt.AlignVCenter | Qt.AlignLeft,
                       p.fontMetrics().elidedText(text, mode, rect.width()))
        p.end()


class ModTabBar(QtWidgets.QTabBar):
    """保留原生页签点击、键盘和焦点处理，单独画滑动的选中底色。"""

    def __init__(self):
        super().__init__()
        self.setDrawBase(False)
        self._color = self.palette().highlight().color()
        self._index = -1
        self._moving = None
        self._slide = FrameAnim(self)
        self.keyboard_select = False
        self._slide.setEasingCurve(QtCore.QEasingCurve.InOutCubic)
        self._slide.valueChanged.connect(self._move_indicator)
        self._slide.finished.connect(self._settle)
        self.currentChanged.connect(self._select)

    def set_color(self, color):
        self._color = QtGui.QColor(color)
        self.update()

    def _move_indicator(self, rect):
        self._moving = rect
        self.update()

    def _target(self):
        return QtCore.QRectF(self.tabRect(self._index)).adjusted(0, 0, -6, 0)

    def indicator_rect(self):
        # 静止时以当前布局为准，兼容首帧、字体缩放、切语言和窗口缩放。
        return self._moving if self._moving is not None else self._target()

    def _settle(self):
        self._moving = None
        self.update()

    def _select(self, index):
        start = self.indicator_rect()
        self._index = index
        self._slide.stop()
        duration = min(280, fx.ms(260, floor=0))
        if not self.isVisible() or start.isEmpty() or not duration or self.keyboard_select:
            self._settle()
            return
        # 连点反向时从正在显示的位置接续。
        self._slide.setDuration(duration)
        self._slide.setStartValue(start)
        self._slide.setEndValue(self._target())
        self._slide.start()

    def keyPressEvent(self, event):
        self.keyboard_select = True
        try:
            super().keyPressEvent(event)
        finally:
            self.keyboard_select = False

    def hideEvent(self, event):
        self._slide.stop()
        self._settle()
        super().hideEvent(event)

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(self._color)
        p.drawRoundedRect(self.indicator_rect(), 9, 9)
        p.end()
        super().paintEvent(event)


class ModTabs(QtWidgets.QTabWidget):
    """页签与指示条共用键盘切换标记，内容过渡交给排版完成后的宿主。"""

    def __init__(self):
        super().__init__()
        self.setDocumentMode(True)
        self.setTabBar(ModTabBar())

    def keyPressEvent(self, event):
        bar = self.tabBar()
        bar.keyboard_select = True
        try:
            super().keyPressEvent(event)
        finally:
            bar.keyboard_select = False
