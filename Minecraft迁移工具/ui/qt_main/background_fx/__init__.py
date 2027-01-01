"""互动背景实验台共用绘制约定。坐标统一为 1280 × 720，单位为秒。"""
from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QImage, QPainter, QTransform

W, H = 1280, 720
AREA = QRectF(0, 0, W, H)


class Scene:
    """分区导出 SCENES = (场景类, ...)。实例不持有窗口、计时器或配置。

    paint_base / paint_cover 仅在准备画布时调用。draw 每帧绘制，不能推进时间。
    运动放在 step，按下左键由 click 接收。x、y 和 hover 已由宿主平滑。
    """

    key = title = subtitle = move_hint = click_hint = ""
    art = ""  # 可选，同目录的原画。双层时上半为底图，下半为透明前景。
    layered = False
    framing = (.5, .5)  # 画布等比铺满后，左侧、上侧各承担多少比例的裁切量。

    def __init__(self):
        self.time = self.hover = 0.0
        self.x, self.y = W / 2, H / 2

    def advance(self, dt: float, pointer: QPointF | None):
        dt = min(.05, max(0., dt))
        self.time += dt
        if pointer is not None:
            if self.hover < .02:
                self.x, self.y = pointer.x(), pointer.y()
            follow = 1 - math.exp(-18 * dt)
            self.x += (pointer.x() - self.x) * follow
            self.y += (pointer.y() - self.y) * follow
        self.hover += (float(pointer is not None) - self.hover) * (1 - math.exp(-8 * dt))
        self.step(dt)

    def step(self, dt: float):
        pass

    def click(self, x: float, y: float):
        pass

    def paint_base(self, painter: QPainter):
        pass

    def paint_cover(self, painter: QPainter):
        pass

    def draw(self, painter: QPainter):
        raise NotImplementedError


@lru_cache(maxsize=3)
def _read_art(name):
    # 缩略图、实际画布和变更尺寸共用解码结果。只缓存一个分区的原画。
    image = QImage(str(Path(__file__).with_name(name)))
    if image.isNull():
        raise OSError(f"无法加载背景原画 {name}")
    return image


class Surface:
    """把静态远近景烘到当前视口，帧缓冲原地复用，移窗期间只需贴最后一帧。"""

    def __init__(self, scene: Scene, size: QSize):
        self.scene = scene
        self.size = size
        scale = max(size.width() / W, size.height() / H)
        ax, ay = scene.framing
        self.camera = QTransform(scale, 0, 0, scale,
                                 (size.width() - W * scale) * ax,
                                 (size.height() - H * scale) * ay)
        self.inverse = self.camera.inverted()[0]
        art = _read_art(scene.art) if scene.art else QImage()
        self.base = self._layer(art, False)
        self.cover = self._layer(art, True) if scene.layered else None
        self.frame = QImage(size, QImage.Format_RGB32)
        self.render()

    def _layer(self, art, front):
        image = QImage(self.size, QImage.Format_ARGB32_Premultiplied if front else QImage.Format_RGB32)
        image.fill(Qt.transparent if front else Qt.black)
        with QPainter(image) as p:
            p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            p.setTransform(self.camera)
            if not art.isNull():
                h = art.height() // (2 if self.scene.layered else 1)
                p.drawImage(AREA, art, QRectF(0, h if front else 0, art.width(), h))
            (self.scene.paint_cover if front else self.scene.paint_base)(p)
        return image

    def paint(self, p: QPainter, viewport: QSize):
        """同一套场景直接绘入 GPU 画布，离屏或无硬件支持时绘入软件帧。"""
        p.save()
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.scale(viewport.width() / self.size.width(), viewport.height() / self.size.height())
        p.drawImage(0, 0, self.base)
        p.save()
        p.setTransform(self.camera, True)
        self.scene.draw(p)
        p.restore()
        if self.cover is not None:
            p.drawImage(0, 0, self.cover)
        p.restore()

    def render(self):
        with QPainter(self.frame) as p:
            self.paint(p, self.size)
