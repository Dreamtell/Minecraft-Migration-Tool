"""Modrinth 项目页的像素山谷、版本时间线和切换过渡。"""
from functools import lru_cache
from random import Random

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from shiboken6 import isValid

from ui.qt_data_colors import ink
from ui.qt_frame_anim import FrameAnim, TransitionInput, draw_slide
from ui.qt_gpu import PaintWidget
from utils import fx

Qt = C.Qt


@lru_cache(maxsize=2)
def _valley(night):
    """以一个像素为一格画远山、湖面和林中小屋。只在昼夜切换时重画。"""
    rng = Random(97)
    art = G.QImage(202, 44, G.QImage.Format_RGB32)
    with G.QPainter(art) as p:
        def block(x, y, w, h, color):
            p.fillRect(x, y, w, h, G.QColor(color))

        sky = G.QLinearGradient(0, 0, 0, 34)
        for stop, day, dark in ((0, "#61bafa", "#182453"), (.55, "#a8e5fe", "#4e569a"),
                                (1, "#ffebb7", "#e99094")):
            sky.setColorAt(stop, G.QColor(dark if night else day))
        p.fillRect(art.rect(), sky)
        if night:
            for _ in range(64):
                x, y = rng.randrange(201), rng.randrange(22)
                block(x, y, 1, 1, rng.choice(("#8b9ed3", "#c4d4ff", "#8493c7")))
            for x, y in ((84, 10), (166, 6), (114, 6), (188, 12)):
                block(x - 1, y, 3, 1, "#a6b6f1")
                block(x, y - 1, 1, 3, "#f3f7ff")
        else:
            for x, y, w in ((36, 9, 25), (96, 6, 11), (152, 9, 17), (183, 4, 19)):
                block(x, y, w, 2, "#d4f1ff")
                block(x + 3, y - 2, w // 2, 3, "#f2fbff")
                block(x + w - 3, y, 6, 1, "#edf9ff")
        for pad in (6, 3, 1):
            block(131 - pad, 7 - pad, 9 + pad * 2, 9 + pad * 2, "#19fff9ca")
        block(131, 7, 9, 9, "#fff0bf" if night else "#fff6b5")
        if night:
            for x, y in ((133, 9), (136, 13), (132, 12)):
                block(x, y, 2, 2, "#e4ddb6")
        for x, y, w in ((76, 16, 24), (124, 15, 12), (148, 13, 18), (175, 8, 11)):
            block(x, y, w, 1, "#77ffcecb" if night else "#aaf7fdff")

        def ridge(points, lit, shade, snow=None):
            for (left, a), (right, b) in zip(points, points[1:]):
                for x in range(left, right):
                    y = a + (b - a) * (x - left) // (right - left)
                    block(x, y, 1, 35 - y, lit if b < a else shade)
                    if snow and y < 17:
                        block(x, y, 1, max(1, (17 - y) // 2 + rng.randrange(3)), snow)

        ridge([(0, 28), (58, 12), (78, 25), (97, 10), (107, 20), (112, 17),
               (129, 28), (153, 16), (159, 22), (178, 12), (202, 24)],
              *(("#6066a8", "#444d8f", "#c5ccff") if night else ("#95c5dc", "#609ccc", "#f1faff")))
        ridge([(0, 34), (68, 21), (84, 28), (102, 23), (124, 32), (144, 24),
               (160, 29), (184, 17), (202, 22)],
              *(("#353f77", "#2c366a") if night else ("#569ca7", "#468799")))
        block(0, 34, 202, 10, "#364b87" if night else "#60bdd0")
        for y in range(34, 44):
            for _ in range(7):
                block(rng.randrange(202), y, rng.randrange(2, 9), 1, "#40d1eafa")
            block(131 + rng.randrange(-3, 3), y, rng.randrange(3, 11), 1,
                  "#d5a6a0" if night else "#ffecb3")

        def pine(x, y, size, color):
            block(x, y - size, 1, size, color)
            for row in range(2, size - 2):
                radius = (row + 1) // 4 + (row % 4 == 3)
                block(x - radius, y - size + row, 2 * radius + 1, 1, color)

        bank = "#1c2b53" if night else "#22687b"
        front = "#101c3c" if night else "#124754"
        for x in range(202):
            if x < 110 or x > 148:
                y = 34 - min(9, max(0, 110 - x, x - 148) // 7) + rng.randrange(2)
                block(x, y, 1, 36 - y, bank)
                if x % 3 == 0:
                    pine(x, y + 1, rng.randrange(4, 11), bank)
        block(149, 34, 45, 3, front)
        block(158, 30, 34, 5, front)
        # 尖顶木屋与湖中的窗光。
        block(161, 25, 17, 8, "#764959" if night else "#aa6646")
        block(161, 25, 9, 8, "#b56d55" if night else "#e9a162")
        block(173, 18, 2, 7, "#493446")
        for i in range(6):
            block(165 - i, 20 + i, 10 + i * 2, 1, "#432f51" if night else "#894533")
            block(166 - i, 21 + i, i * 2, 1, "#ae645d" if night else "#d9834c")
            block(164 - i, 20 + i, 2, 1, "#e9aaa1" if night else "#ffcf88")
        for x in (162, 167, 172, 175):
            block(x, 27, 2, 3, "#ffe899" if night else "#fff0bf")
        block(164, 28, 2, 5, "#4d344a")
        for x, y in ((173, 16), (172, 14), (170, 13), (169, 11)):
            block(x, y, 2, 2, "#77f6e8ff")
        for y in range(37, 44, 2):
            block(163 + rng.randrange(6), y, rng.randrange(2, 6), 1, "#a8fba571")
        for x, y, size in ((76, 41, 22), (88, 40, 17), (108, 41, 9),
                           (155, 35, 12), (183, 35, 18), (192, 37, 31), (200, 36, 23)):
            pine(x, y, size, front)
        for x in range(202):
            y = min(44, 35 + x // 14, 31 + (202 - x) // 2)
            block(x, y, 1, 44 - y, front)
    return art


class Landscape(W.QWidget):
    def __init__(self):
        super().__init__()
        self.night = None

    def set_theme(self, background, edge):
        self.background, self.edge = G.QColor(background), G.QColor(edge)
        night = self.background.lightness() < 128
        if night != self.night:
            self.art = _valley(night)
            self.night = night
        self.update()

    def paintEvent(self, event):
        with G.QPainter(self) as p:
            p.setRenderHint(G.QPainter.Antialiasing)
            clip = G.QPainterPath()
            clip.addRoundedRect(C.QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 14, 14)
            p.setClipPath(clip)
            p.fillRect(self.rect(), self.background)
            width = min(round(self.width() * .61), round(self.height() * 5.5))
            left = self.width() - width
            p.drawImage(C.QRect(left, 0, width, self.height()), self.art)
            shade = G.QLinearGradient(left, 0, self.width(), 0)
            for stop, alpha in ((0., 255), (.32, 238), (.43, 140), (.57, 0)):
                color = G.QColor(self.background)
                color.setAlpha(alpha)
                shade.setColorAt(stop, color)
            p.fillRect(self.rect(), shade)
            p.setClipping(False)
            p.setPen(self.edge)
            p.drawPath(clip)


class PageEntrance(PaintWidget):
    """短距侧滑。前景快速落位，窄边光带标记前进/返回方向；只持有目标页快照。"""

    def __init__(self, tabs):
        super().__init__(tabs)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.target = None
        self.hide()
        self.snapshot = None
        self._surface = None
        self._input = TransitionInput(self, self.finish)
        self.anim = FrameAnim(self, smooth_long_frames=True)
        self.anim.setStartValue(0.)
        self.anim.setEndValue(1.)
        self.anim.setEasingCurve(C.QEasingCurve.OutCubic)
        self.anim.valueChanged.connect(self._step)
        self.anim.finished.connect(self.finish)

    def finish(self):
        self.anim.stop()
        self.snapshot = self.target = None
        surface, self._surface = self._surface, None
        self.hide()
        if surface is not None and isValid(surface) and surface.view.surface is surface:
            surface.resume()

    def hideEvent(self, event):
        if self.target is not None:
            self.finish()
        super().hideEvent(event)

    def play(self, target, direction, background, *, vertical=False, surface=None):
        self.finish()
        duration = min(215, fx.ms(125 if vertical else (160 if direction > 0 else 135), floor=0))
        if not duration or not target.isVisible() or target.size().isEmpty():
            return
        # Qt Quick 原生子窗不会出现在 QWidget.grab() 中，并且会盖在过渡层之上。
        # 只恢复自己接管的表面，外层列表可能也在执行收回动画。
        if surface is not None and surface.widget.isVisible():
            self._surface = surface
            surface.suspend()
        self.target = target
        self.background = G.QColor(background)
        self.offset = (C.QPointF(0, min(12, target.height() // 24)) if vertical
                       else C.QPointF(min(28, target.width() // 28), 0)) * direction
        self.refresh()
        self.progress = 0.
        self.raise_()
        self.show()
        self.anim.setDuration(duration)
        self.anim.start()

    def refresh(self):
        if self.target is not None:
            origin = self.target.mapTo(self.parentWidget(), C.QPoint())
            self.setGeometry(C.QRect(origin, self.target.size()))
            # 独立 Qt 宿主从大视图开始导入，qt_main 包会反向加载大视图，需延迟导入。
            from ui.qt_main.popup_backdrop import page_snapshot
            self.snapshot = page_snapshot(self.target, self.background)
            # 首次排版若恰好赶在第一拍之前，不让抓图耗时吃掉开头的位移。
            # 已经动起来的页面只换快照，后续资源到达不重启动画。
            if self.anim.state() == C.QAbstractAnimation.Running and self.progress == 0.:
                self.anim.setCurrentTime(0)

    def _step(self, value):
        if not fx.anim_scale():
            self.finish()
            return
        self.progress = value
        self.update()

    def draw_content(self, p):
        from ui.qt_main.popup_backdrop import paint_under
        paint_under(self, p, self.background)
        if self.snapshot is not None:
            # 表格和文字始终保持 1:1。只在滑动前沿画一条窄渐变，不移动底图。
            remaining = 1. - self.progress
            offset = self.offset * remaining
            if offset.x():
                offset.setY(4 * remaining)
                x = offset.x() if offset.x() > 0 else self.width() + offset.x()
                shadow = max(-6., min(6., offset.x()))
                shade = G.QLinearGradient(x, 0, x - shadow, 0)
                shade.setColorAt(0, G.QColor(7, 17, 36, round(45 * remaining)))
                shade.setColorAt(1, Qt.transparent)
                p.fillRect(C.QRectF(min(x, x - shadow), 0, abs(shadow), self.height()), shade)
            p.setOpacity(1. - .28 * remaining)
            draw_slide(p, self.snapshot, offset)


class ReleaseDelegate(W.QStyledItemDelegate):
    """用时间线串起同页的版本，各行共用一个委托。"""

    def __init__(self, view):
        super().__init__(view)
        self.tiles = {}

    def sizeHint(self, option, index):
        return C.QSize(150, max(56, option.fontMetrics.height() * 2 + 18))

    def paint(self, painter, option, index):
        th = self.parent().theme
        selected = bool(option.state & W.QStyle.State_Selected)
        hovered = bool(option.state & W.QStyle.State_MouseOver)
        # 分数缩放时 Qt 常需重画整栏。每个版本只保留一张当前状态的图。
        scale = painter.device().devicePixelRatioF()
        row = index.row()
        key = option.rect.size(), scale, option.font.key(), selected, hovered
        cached = self.tiles.get(row)
        if cached is None or cached[0] != key:
            tile = G.QPixmap(option.rect.size() * scale)
            tile.setDevicePixelRatio(scale)
            tile.fill(G.QColor(th["entry_bg"]))
            with G.QPainter(tile) as p:
                self._draw(p, option, index, th, selected, hovered)
            self.tiles[row] = key, tile
        else:
            tile = cached[1]
        painter.drawPixmap(option.rect.topLeft(), tile)

    def _draw(self, painter, option, index, th, selected, hovered):
        rect = C.QRect(C.QPoint(), option.rect.size())
        accent = G.QColor(th["card_sel_bar"])
        painter.setRenderHint(G.QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        if selected or hovered:
            color = G.QColor(th["card_sel_bg"])
            if not selected:
                color.setAlpha(110)
            painter.setBrush(color)
            painter.drawRoundedRect(rect.adjusted(2, 2, -2, -2), 9, 9)
        y = rect.center().y()
        x = rect.left() + 17
        line = G.QColor(th["muted_fg"])
        line.setAlpha(75)
        top = rect.top() if index.row() else y
        bottom = rect.bottom() + 1 if index.row() + 1 < index.model().rowCount() else y
        painter.fillRect(x, top, 1, bottom - top, line)
        painter.setBrush(accent if selected else G.QColor(th["muted_fg"]))
        radius = 4 if selected else 2.5
        painter.drawEllipse(C.QPointF(x + .5, y), radius, radius)
        title, _, meta = index.data().partition("\n")
        loader = index.data(Qt.UserRole) or ""
        font = G.QFont(option.font)
        height = option.fontMetrics.height() + 2
        for label, offset, strong in ((title, -height, True), (meta, 0, False)):
            font.setBold(strong)
            painter.setFont(font)
            color = th["muted_fg"] if label == "—" else ink(th, "id" if strong else "number")
            painter.setPen(G.QColor(color))
            box = C.QRect(x + 13, y + offset, rect.width() - 39, height)
            if strong and loader:
                metrics = option.fontMetrics
                space = min(round(box.width() * .56), metrics.horizontalAdvance(loader))
                painter.setFont(option.font)
                painter.drawText(box, Qt.AlignVCenter | Qt.AlignRight,
                                 metrics.elidedText(loader, Qt.ElideRight, space))
                painter.setFont(font)
                box.setRight(box.right() - space - 5)
            text = painter.fontMetrics().elidedText(label, Qt.ElideRight, box.width())
            painter.drawText(box, Qt.AlignVCenter | Qt.AlignLeft, text)
