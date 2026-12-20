"""日志运动期间的绘制缓存。文档、选区、折叠和滚动位置始终由 QTextEdit 管理。"""
from collections import OrderedDict

from PySide6 import QtCore, QtGui

from ui import qt_gpu
from ui.qt_main import backdrop


class LogMotion(QtCore.QObject):
    """滚动复用分片，逐行入场复用静止正文和新行。停稳后交还原生文字。"""

    TILE = 128
    MAX_BYTES = 24 * 1024 * 1024

    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.viewport = editor.viewport()
        self.canvas = qt_gpu.attach(self.viewport, self._draw, "LOG")
        if self.canvas:
            self.canvas.hide()
        self.video = qt_gpu.VideoOverlay(self.viewport, self._draw)
        self.background = None
        self.key = None
        self.tiles = OrderedDict()
        self.arriving = []
        self.still = None

    def active(self):
        return qt_gpu.active(self.video.layer) or (qt_gpu.active(self.canvas) and not self.canvas.isHidden())

    def stop(self):
        if self.video.layer is not None:
            self.video.stop()
        if qt_gpu.active(self.canvas) and not self.canvas.isHidden():
            self.canvas.hide()
            self.viewport.update()
        self.background = None
        self._clear()

    def _clear(self):
        self.key = self.still = None
        self.tiles.clear()
        self.arriving.clear()

    def can_draw(self):
        editor = self.editor
        return (qt_gpu.active(self.canvas) and editor.isVisible() and editor.isReadOnly()
                and not self.viewport.size().isEmpty() and not editor.textCursor().hasSelection()
                and not editor.extraSelections() and (editor.motion_allowed is None or editor.motion_allowed()))

    def refresh(self):
        editor = self.editor
        if not self.can_draw():
            self.stop()
            return False
        vp = self.viewport
        if not getattr(editor, "_sw_active", False):
            # 上浮行已经不透明、剩余位移不足半个物理像素时，直接画最终字形。
            # 不等下一次 GL 合成，以免同步抓图或新日志紧接着到来时仍看到上一帧。
            last = min((anim.currentValue() for anim in editor.arrivals), default=1.)
            remaining = (1. - last) ** 2
            if remaining <= .1 and round(self._distance() * remaining * vp.devicePixelRatioF()) == 0:
                self.stop()
                return False
        if not self.active():
            if getattr(editor, "_bd_glass", None) is not None:
                self.background = editor.window().findChild(backdrop.Backdrop)
                if self.background is None:
                    return False
                if self.background.is_animated():
                    if not self.video.start(self.background._video_layer):
                        return False  # GIF 和软件视频保留实时背景
                    vp.update()
                    return True
            self.canvas.setGeometry(vp.rect())
            self.canvas.lower()
            self.canvas.show()
        if self.video.layer is not None:
            self.video.layer.request_frame()
        else:
            self.canvas.update()
        return self.active()

    def paint_event(self):
        if not self.active():
            return False
        if not self.can_draw():
            self.stop()
            return False
        if self.video.layer is not None:
            # 擦掉 backing store 中的面板和文字。按钮仍是后画的原生子控件。
            with QtGui.QPainter(self.viewport) as p:
                p.setCompositionMode(QtGui.QPainter.CompositionMode_Source)
                p.fillRect(self.viewport.rect(), QtCore.Qt.transparent)
        return True

    def _pixmap(self, height, transparent=False):
        size = QtCore.QSize(self.viewport.width(), 0) * self.scale
        size.setHeight(height)
        image = QtGui.QPixmap(size)
        if image.isNull():
            raise RuntimeError("Cannot allocate log tile")
        image.setDevicePixelRatio(self.scale)
        image.fill(QtCore.Qt.transparent if transparent or self.background else self.base)
        return image

    def _draw(self, p):
        vp, editor, doc = self.viewport, self.editor, self.editor.document()
        self.scale = vp.devicePixelRatioF()
        self.base = vp.palette().base().color()
        rect = vp.rect().adjusted(0, 0, 1, 1)
        if self.background:
            if self.video.layer is None:
                self.background.draw_static(p, vp)
            p.fillRect(rect, backdrop.panel_color(editor.window(), log=True))
        else:
            p.fillRect(rect, self.base)
        x, y = editor.horizontalScrollBar().value(), editor.verticalScrollBar().value()
        moving = {b.blockNumber(): a for a, b in editor.arrivals.items() if b.isValid()}
        # 原生文字相对顶层窗口栅格化，子画布的原点却已经对齐物理像素。
        origin = QtCore.QPointF(vp.mapTo(vp.window(), QtCore.QPoint())) * self.scale
        self.shift = origin - QtCore.QPointF(origin.toPoint())
        key = (doc.revision(), vp.size(), self.scale, x, editor.font().key(), editor.palette().cacheKey(),
               self.shift, tuple(moving), y if moving else None)
        if key != self.key:
            self._clear()
            self.key = key
        if moving:
            self._draw_arrivals(p, moving, x, y)
        else:
            self._draw_scroll(p, x, y)
        if editor.paint_toggles:
            editor.paint_toggles(p)

    def _draw_scroll(self, p, x, y):
        editor, vp = self.editor, self.viewport
        pos = float(y)
        target = y
        if getattr(editor, "_sw_active", False) and round(editor._sw_cur) == y:
            pos = editor._sw_cur
            if getattr(editor, "_sw_remaining", 0) > 0:
                target = round(editor._sw_target)
        # 连滚时不断改变目标。只在接近最后落点时重新对齐一次，避免每格重建分片，
        # 也避免分数缩放下停稳交还原生文字时，字形上下跳一个物理像素。
        scale = self.scale
        phase = target * scale % 1
        if self.tiles and self.phase != phase and abs(target - pos) <= 3:
            self.tiles.clear()
        if not self.tiles:
            self.phase = phase
        offset = max(0, round(pos * scale - self.phase))
        layout = editor.document().documentLayout()
        first = max(0, int(offset / scale) // self.TILE * self.TILE)
        for top in range(first, int(pos) + vp.height() + 2, self.TILE):
            start = round(top * scale)
            tile = self.tiles.get(top)
            if tile is None:
                tile = self._pixmap(round((top + self.TILE) * scale) - start)
                ctx = QtGui.QAbstractTextDocumentLayout.PaintContext()
                ctx.palette = editor.palette()
                ctx.clip = QtCore.QRectF(x, top - 2, vp.width(), self.TILE + 4)
                with QtGui.QPainter(tile) as tp:
                    tp.translate(-x + self.shift.x() / scale, (self.shift.y() - self.phase - start) / scale)
                    layout.draw(tp, ctx)
                self.tiles[top] = tile
                while len(self.tiles) > 1 and len(self.tiles) * tile.width() * tile.height() * 4 > self.MAX_BYTES:
                    self.tiles.popitem(last=False)
            self.tiles.move_to_end(top)
            p.drawPixmap(QtCore.QPointF(0., (start - offset) / scale), tile)

    def _distance(self):
        return self.editor.fontMetrics().lineSpacing() * .35

    def _draw_arrivals(self, p, moving, x, y):
        editor, vp = self.editor, self.viewport
        if self.still is None:
            self.still = self._pixmap((vp.size() * self.scale).height())
            origin = QtCore.QPointF(-x, -y) + self.shift / self.scale
            first = editor.cursorForPosition(QtCore.QPoint()).blockNumber()
            last = editor.cursorForPosition(vp.rect().bottomLeft()).blockNumber()
            doc = editor.document()
            block = doc.findBlockByNumber(max(0, first - 1))
            with QtGui.QPainter(self.still) as text:
                text.setPen(editor.palette().text().color())
                while block.isValid() and block.blockNumber() <= last + 1:
                    number = block.blockNumber()
                    if number in moving:
                        bounds = doc.documentLayout().blockBoundingRect(block).toAlignedRect()
                        top = round(max(-12, bounds.top() - y - 8) * self.scale)
                        bottom = round(min(vp.height(), bounds.bottom() - y + 9) * self.scale)
                        if bottom > top:
                            tile = self._pixmap(bottom - top, transparent=True)
                            with QtGui.QPainter(tile) as tp:
                                tp.setPen(text.pen())
                                block.layout().draw(tp, origin - QtCore.QPointF(0., top / self.scale))
                            self.arriving.append((number, top, tile))
                    else:
                        block.layout().draw(text, origin)
                    block = block.next()
        p.drawPixmap(0, 0, self.still)
        distance = self._distance()
        for number, top, image in self.arriving:
            t = moving[number].currentValue()
            if t > 0:
                remaining = (1 - t) ** 2
                p.setOpacity(min(1., (1 - remaining) / .9))
                dy = (top + round(distance * remaining * self.scale)) / self.scale
                p.drawPixmap(QtCore.QPointF(0., dy), image)
        p.setOpacity(1.)
