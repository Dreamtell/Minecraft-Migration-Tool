"""GPT 区的三幅互动风景。原画按 2 倍分辨率离线绘制，运行时只计算运动部分。"""
from __future__ import annotations

from collections import deque
from functools import lru_cache
from math import atan2, cos, exp, hypot, pi, sin, tau
from random import Random

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QImage, QLinearGradient, QPainter, QPainterPath,
                           QPen, QPolygonF, QRadialGradient, QTransform)

from . import H, W, Scene


def _color(hex_color, alpha):
    color = QColor(hex_color)
    color.setAlpha(max(0, min(255, round(alpha))))
    return color


def _glow(p, x, y, r, color, alpha):
    light = QRadialGradient(x, y, r)
    for t, a in ((0, 1), (.3, .48), (1, 0)):
        light.setColorAt(t, _color(color, a * alpha))
    p.setPen(Qt.NoPen)
    p.setBrush(light)
    p.drawEllipse(QPointF(x, y), r, r)


def _spark(p, x, y, r, alpha):
    p.setPen(Qt.NoPen)
    p.setBrush(_color("#f4ffff", alpha))
    p.drawEllipse(QPointF(x, y), .26 * r, r)
    p.drawEllipse(QPointF(x, y), .86 * r, .23 * r)


@lru_cache(maxsize=2)
def _rays(violet):
    """预制每一列的极光色谱，动画只改变列高与取样位置。"""
    rng = Random(148 if violet else 852)
    image = QImage(168, 960, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    stops = (("#e032ff", "#8239fc", "#3797ff", "#b475ff") if violet else
             ("#2c54fe", "#00e4fc", "#00ffa9", "#83ffe6"))
    with QPainter(image) as p:
        for x in range(image.height()):
            strength = (.71 + .11 * sin(.092 * x) + .065 * sin(.33 * x) + rng.uniform(-.14, .14))
            h = 100 + 16 * sin(x * .031) + 13 * sin(.074 * x) + rng.uniform(-2, 3)
            g = QLinearGradient(140 - h, 0, 165, 0)
            for f, i, a in ((0, 0, 0), (.36, 0, 12), (.63, 1, 54), (.8, 2, 158),
                            (.84, 3, 102), (.92, 1, 17), (1, 1, 0)):
                g.setColorAt(f, _color(stops[i], a * strength * (.64 if violet else .97)))
            p.fillRect(0, x, 168, 1, g)
    return image


class Aurora(Scene):
    key, title, subtitle = "aurora", "极光夜泊", "POLAR COVE"
    move_hint, click_hint = "移动牵引极光", "轻点召唤流星"
    art = "fjord.webp"
    framing = (.70, .15)  # 窄窗保留月亮和木屋，宽窗保留极光。

    def __init__(self):
        super().__init__()
        self.lights = QImage(136, 640, QImage.Format_ARGB32_Premultiplied)
        self.showers = deque(maxlen=4)
        rng = Random(186)
        self.stars = [(rng.uniform(10, 1270), rng.uniform(6, 235), rng.random() * tau)
                      for _ in range(60)]
        self.ripples = [(rng.uniform(379, 760), rng.uniform(452, 664), rng.uniform(3, 34))
                        for _ in range(86)]

    def click(self, x, y):
        self.showers.append((self.time, x, y))

    def step(self, dt):
        while self.showers and self.time - self.showers[0][0] > 1.75:
            self.showers.popleft()

    def _curtain(self, p):
        self.lights.fill(Qt.transparent)
        t = self.time
        # 按行拷贝连续的像素，最后整体转置。逐条直接画竖线会频繁跨行读写。
        with QPainter(self.lights) as q:
            for layer in (1, 0):
                sheet = _rays(layer)
                drift = int(151 + 140 * sin(t * .091 + layer))
                q.setCompositionMode(QPainter.CompositionMode_Source if layer else QPainter.CompositionMode_Plus)
                for i in range(640):
                    x = i * 2
                    local = self.hover / (1 + ((x - self.x) / 162) ** 2)
                    u = x + 52 * sin(t * .42 + x * .006) + 43 * layer
                    wave = (26 * sin(u * .015 + t * .32 + layer * 2)
                            + 9 * sin(u * .027 - t * .25) + 39 * sin(u * .0052 - .89 + layer))
                    y = 133 + wave - 27 * layer
                    y += local * (41 + self.y * .26 - y)
                    q.drawImage(round(.5 * y) - 140, i, sheet, 0, i + drift, 168, 1)
        p.save()
        p.setCompositionMode(QPainter.CompositionMode_Plus)
        p.drawImage(QRectF(0, 0, W, 272), self.lights.transformed(QTransform(0, 1, 1, 0, 0, 0)))
        p.restore()

    @staticmethod
    def _meteor(p, x, y, age):
        if not 0 < age < 1.23:
            return
        progress = min(1., age / .72)
        a = min(1., progress * 5, (1.23 - age) * 2)
        dx, dy = (-1 if x > W / 2 else 1), (1 if y < 110 else -1)
        head = QPointF(x + dx * 550 * (1 - progress), y + dy * 251 * (1 - progress))
        trail = head + QPointF(dx * 234, dy * 107) * min(1., a * 2)
        g = QLinearGradient(head, trail)
        g.setColorAt(0, _color("#fffeed", 245 * a))
        g.setColorAt(.33, _color("#9ffff5", 142 * a))
        g.setColorAt(1, _color("#74bfff", 0))
        p.setPen(QPen(g, 2.3, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(head, trail)
        _glow(p, head.x(), head.y(), 21, "#7feeff", a * 198)
        _spark(p, head.x(), head.y(), a * 7, 255 * a)
        if progress == 1:
            for i in range(13):
                r = (age - .72) * (54 + i * 10)
                _spark(p, x + r * sin(2.4 * i), y + r * cos(2.4 * i), 3 * a, 255 * a)

    def draw(self, p):
        t = self.time
        self._curtain(p)
        for x, y, phase in self.stars:
            a = .5 + .49 * sin(t * 1.78 + phase)
            _spark(p, x, y, .55 + 2.5 * a, a * 183)
        for x, y, width in self.ripples:
            a = .5 + .49 * sin(t * 1.84 + x)
            p.fillRect(QRectF(x + sin(y + t) * 6, y, width * a, 1), _color("#94ffe6", a * 92))
        if self.hover > .01:
            _glow(p, self.x, self.y, 70, "#70fff5", self.hover * 92)
            for i in range(12):
                k = t * .45 + i * 2.4
                r = 18 + i * 3.8
                _spark(p, self.x + cos(k) * r, self.y + sin(k) * r, 2.8, self.hover * 221)
        for start, x, y in self.showers:
            for i, offset in enumerate((0, -90, 90)):
                self._meteor(p, x + offset, y - (75 if i else 0), t - start - i * .14)


@lru_cache(maxsize=4)
def _koi_body(style):
    """鱼身只缓存锦纹，胸鳍、尾鳍和躯干各段按连续角度摆动。"""
    image = QImage(220, 144, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    rng = Random(44 + style)
    with QPainter(image) as p:
        p.scale(2, 2)
        p.translate(80, 36)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        shape = QPainterPath(QPointF(18, 0))
        shape.cubicTo(19, -7, 6, -14, -7, -16)
        shape.cubicTo(-39, -20, -48, -8, -71, -5)
        shape.lineTo(-71, 5)
        shape.cubicTo(-48, 8, -39, 20, -7, 16)
        shape.cubicTo(6, 14, 19, 7, 18, 0)
        p.fillPath(shape, QColor(("#fff5df", "#ffad21", "#fff9ec", "#fff7c5")[style]))
        p.save()
        p.setClipPath(shape)
        patches = (
                (1, 0, 11, "#fb3819"), (-24, -6, 11, "#ff451a"),
                (-42, 6, 9, "#f44116"), (-58, -4, 6, "#ff6121"),
                (-14, 9, 6, "#1c2837"), (-38, -8, 8, "#182935"), (-59, 2, 5, "#203047"))
        for cx, cy, radius, ink in patches[:(4, 4, 7, 1)[style]]:
            p.setBrush(QColor("#ff7610" if style == 1 else ink))
            for _ in range(13):
                a = rng.random() * tau
                r = radius * rng.uniform(.26, .81)
                p.drawEllipse(QPointF(cx + r * cos(a), cy + r * sin(a)), radius * .57, radius * .46)
        g = QLinearGradient(0, -17, 0, 17)
        for t, col, a in ((0, "#583727", 127), (.23, "#ff9938", 26), (.54, "#ffffff", 16),
                          (.74, "#fff8ce", 50), (1, "#813120", 133)):
            g.setColorAt(t, _color(col, a))
        p.fillPath(shape, g)
        p.setPen(QPen(_color("#fff7cf", 86), .65))
        for j in range(-3, 4):
            for i in range(10):
                p.drawArc(QRectF(-21 - i * 5 + (j % 2) * 2.5, j * 4 - 3, 7, 6), 123 * 16, 105 * 16)
        p.restore()
        p.setPen(QPen(_color("#fff7bc", 126), 1.1))
        p.drawLine(QPointF(-50, .5), QPointF(-14, .5))
        for sign in (-1, 1):
            p.setBrush(QColor("#251b25"))
            p.drawEllipse(QPointF(6, sign * 10.9), 2.7, 2.05)
            p.setPen(Qt.NoPen)
            p.setBrush(Qt.white)
            p.drawEllipse(QPointF(7, sign * 10.9), .8, .8)
            p.setPen(QPen(_color("#fff7bc", 176), 1.1))
            p.drawLine(QPointF(15, sign * 5), QPointF(16, sign * 10))
    return image


@lru_cache(maxsize=2)
def _fin(gold):
    image = QImage(64, 48, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    with QPainter(image) as p:
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(2, 2)
        p.translate(29, 3)
        p.setPen(QPen(_color("#ffffdd", 202), .8))
        p.setBrush(_color("#ffeab4" if gold else "#fff7df", 160))
        fin = QPainterPath(QPointF(0, 0))
        fin.cubicTo(-5, 20, -25, 20, -20, 15)
        fin.quadTo(-17, 1, -12, -1)
        p.drawPath(fin)
    return image


@lru_cache(maxsize=1)
def _tail():
    image = QImage(136, 112, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    with QPainter(image) as p:
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(2, 2)
        p.translate(64, 28)
        p.setPen(QPen(_color("#ffffdd", 202), .8))
        p.setBrush(_color("#fff7df", 160))
        tail = QPainterPath(QPointF(2, -4.5))
        tail.cubicTo(-29, -3, -33, -21, -61, -19)
        tail.quadTo(-44, -12, -43, 0)
        tail.quadTo(-46, 13, -62, 18)
        tail.cubicTo(-33, 20, -29, 3, 2, 4.5)
        p.drawPath(tail)
        p.setPen(QPen(_color("#fffbee", 119), .65))
        for offset in (-14, -10, -6, 6, 10, 14):
            vein = QPainterPath(QPointF(-14, 0))
            vein.quadTo(-31, 0, -50 + (14 - abs(offset)), offset)
            p.drawPath(vein)
    return image


class _Koi:
    # 鱼身纹理各段的末端坐标，头部保留完整轮廓，尾柄用更短的段。
    _JOINTS = (-15, -24, -33, -42, -51, -60, -72)

    def __init__(self, x, y, heading, size, style, phase):
        self.x, self.y, self.heading, self.size, self.style = x, y, heading, size, style
        self.seed = self.phase = phase
        self.speed = 52.
        self.turn = 0.
        self.spine = [heading] * len(self._JOINTS)

    def _steer(self, vx, vy, feed, moving, school):
        # 鱼头向前看一小段，遇到邻鱼躯干时侧让和减速，不直接平移位置。
        hx, hy = cos(self.heading), sin(self.heading)
        ahead = 18 * self.size + .08 * self.speed
        nose_x, nose_y = self.x + ahead * hx, self.y + ahead * hy
        open_water = 1.
        for other in school:
            if other is self:
                continue
            a, b = nose_x - other.x, nose_y - other.y
            reach = (self.size + other.size) * (41 - 4 * feed - 4 * moving)
            if a * a + b * b > (reach + 90) ** 2:
                continue
            c, s = cos(other.heading), sin(other.heading)
            along = min(55 * other.size, max(0., -a * c - b * s))
            a, b = a + along * c, b + along * s
            gap = max(1., hypot(a, b))
            avoid = max(0., 1 - gap / reach)
            vx += 3.1 * avoid * a / gap
            vy += 3.1 * avoid * b / gap
            open_water = min(open_water, 1 - .76 * avoid)
        # 靠近岸边时先向开阔水面转弯，同时制动。
        bx = max(0., 116 - nose_x) - max(0., nose_x - (W - 116))
        by = max(0., 98 - nose_y) - max(0., nose_y - (H - 98))
        vx += bx * .024
        vy += by * .024
        open_water *= max(.22, 1 - max(abs(bx), abs(by)) / 66)

        return atan2(hx * vy - hy * vx, hx * vx + hy * vy), open_water

    def swim(self, dt, x, y, interest, feed, moving, school):
        dx, dy = x - self.x, y - self.y
        distance = max(1., hypot(dx, dy))
        error, open_water = self._steer(dx / distance, dy / distance, feed, moving, school)
        rest = interest * (1 - .82 * moving) * (52 + 20 * self.size + 24 * sin(self.seed)) * (1 - .53 * feed)
        remaining = max(0., distance - rest)
        # 接近 180° 的掉头保留原转向，避免左右振荡。限制角加速度和近距离转弯速度。
        if abs(error) > 2.8 and self.turn * error < -.9:
            error = -error
        pursuit = min(1., remaining / 167)
        turn_limit = (.56 + pursuit * (5.6 + 1.45 * moving)) / self.size ** .19
        turn_limit = min(turn_limit, 1.2 + self.speed / 36 + 1.8 * pursuit)
        steer = max(-turn_limit, min(turn_limit, 8.7 * error))
        delta = (steer - self.turn) * (1 - exp(-13 * dt))
        self.turn += max(-54 * dt, min(54 * dt, delta))
        self.heading += self.turn * dt
        cruise = 95 + interest * (589 + 87 * cos(self.seed) - 29 * self.size + 168 * moving)
        facing = .16 + .84 * max(0., cos(error))
        target = (23 + 4 * cos(self.seed) + cruise * (1 - exp(-remaining / 143)) * facing) * open_water
        self.speed += (target - self.speed) * (1 - exp(-dt * (8.5 if target > self.speed else 13)))
        self.x += cos(self.heading) * self.speed * dt
        self.y += sin(self.heading) * self.speed * dt
        self.phase = (self.phase + dt * (3.45 + self.speed * .018) / self.size ** .25) % tau

        # 转弯从头部沿脊柱传到尾柄。快游时各段跟进更快。
        lead = self.heading
        follow = 1 - exp(-dt * (26 + .054 * self.speed) / self.size ** .35)
        for i, angle in enumerate(self.spine):
            lead = angle + (lead - angle) * follow
            self.spine[i] = lead

    def draw(self, p):
        # 各节共用截面方向，衔接处按脊柱斜率剪切纹理，转向时保持斑纹和鱼鳞连续。
        p.save()
        p.translate(self.x, self.y)
        p.scale(self.size, self.size)
        strength = .46 + min(1., self.speed / 280) * .65
        wave = self.phase
        mid = self.spine[3]
        head = self.spine[0] + .035 * strength * sin(wave)
        p.save()
        p.rotate((head + mid) * 90 / pi)
        p.setPen(Qt.NoPen)
        p.setBrush(_color("#05212e", 79))
        p.drawEllipse(QPointF(-24, 5), 41, 16)
        p.restore()
        for side in (-1, 1):
            p.save()
            p.rotate(head * 180 / pi)
            p.scale(1, side)
            p.translate(-10, 12)
            p.rotate(7 * sin(wave + side * .38) + side * self.turn * 2)
            p.drawImage(QRectF(-29, -3, 32, 24), _fin(self.style == 1))
            p.restore()

        body = _koi_body(self.style)
        x = y = 0.
        axis = .66 * head + .34 * mid
        co, si = cos(axis), sin(axis)
        parent = p.transform()
        strips = []
        start = 20
        for i, end in enumerate(self._JOINTS):
            angle = self.spine[i] + (.035 + i * i * .0047) * strength * sin(wave - .47 * i)
            dx, dy = cos(angle), sin(angle)
            if not i:
                x, y = start * dx, start * dy
            length = start - end
            start = end
            strips.append((QTransform(dx, dy, -si, co, x, y), end, length))
            x -= length * dx
            y -= length * dy
        p.translate(x + 8 * dx, y + 8 * dy)
        p.rotate((self.spine[-1] - .042 * self.turn + .44 * strength * sin(wave - 3.93)) * 180 / pi)
        p.drawImage(QRectF(-64, -28, 68, 56), _tail())
        # 从尾向前覆画，接缝重叠不到半个场景像素，避免旋转时露出底色。
        for local, end, length in reversed(strips):
            p.setTransform(local * parent)
            p.drawImage(QRectF(-length, -18, length + .35, 36), body,
                        QRectF((80 + end) * 2, 36, length * 2 + .7, 72))
        p.restore()


def _water_ring(p, x, y, r, width, alpha, ratio=.91):
    # 波峰两侧柔和过渡，避免无多重采样的 GL 画布上细线随半径跳动。
    # 内外半径只改变几何参数，让不同大小的水圈共用同一色带。
    edge = width * .5 + .6
    center = QPointF()
    light = QRadialGradient(center, r + edge, center, max(0., r - edge))
    light.setColorAt(0, QColor(221, 255, 247, 0))
    light.setColorAt(.44, QColor("#ddfff7"))
    light.setColorAt(.56, QColor("#ddfff7"))
    light.setColorAt(1, QColor(221, 255, 247, 0))
    p.save()
    p.translate(x, y)
    p.scale(1., ratio)
    p.setOpacity(alpha / 255)
    p.setPen(Qt.NoPen)
    p.setBrush(light)
    p.drawEllipse(center, r + edge, r + edge)
    p.restore()


class Pond(Scene):
    key, title, subtitle = "pond", "荷塘锦鲤", "LOTUS POND"
    move_hint, click_hint = "移动引鱼跟随", "轻点投喂"
    art, layered = "lotus.webp", True

    def __init__(self):
        super().__init__()
        self.school = [_Koi(*pose, i * 2.4) for i, pose in enumerate((
            (921, 365, 2.66, .65, 1), (835, 469, -1.16, 1.04, 0), (619, 393, 2.58, 1.52, 2),
            (501, 514, -2.52, .73, 3), (353, 384, -.89, 1.1, 1),
            (484, 258, .48, 1.39, 0), (752, 275, -2.81, .89, 3)))]
        self.rings = deque(maxlen=5)
        self.prev_x, self.prev_y = self.x, self.y
        self.vx = self.vy = 0.

    def click(self, x, y):
        self.rings.append((self.time, x, y))

    def step(self, dt):
        t = self.time
        while self.rings and t - self.rings[0][0] > 2.65:
            self.rings.popleft()
        x, y, pull = self.x, self.y, self.hover
        feed = 0.
        if self.rings:
            start, food_x, food_y = self.rings[-1]
            # 光标移开时恢复追随，不必等最后一圈涟漪消失。
            offset = hypot(x - food_x, y - food_y) * self.hover
            feed = min(1., (2.65 - t + start) * 2) / (1 + (offset / 128) ** 2)
            x += (food_x - x) * feed
            y += (food_y - y) * feed
            pull += (1 - pull) * feed
        # 根据近期指针速度给出短距离预判。滤掉刚进入画布和跳跃移动产生的尖峰。
        vx, vy = self.x - self.prev_x, self.y - self.prev_y
        self.prev_x, self.prev_y = self.x, self.y
        decay = exp(-16 * dt)
        gain = (1 - decay) / max(dt, .001) if self.hover > .15 and hypot(vx, vy) < 160 else 0.
        self.vx = self.vx * decay + vx * gain
        self.vy = self.vy * decay + vy * gain
        velocity = hypot(self.vx, self.vy)
        moving = min(1., velocity / 290) * self.hover * (1 - feed)
        lead = min(.24, 148 / max(1., velocity)) * self.hover * (1 - feed)
        x, y = x + lead * self.vx, y + lead * self.vy
        x, y = min(1160, max(120, x)), min(606, max(114, y))
        # 低帧率下细分转向积分，避免一次更新就越过目标或避让范围。
        steps = max(1, round(dt * 120))
        for _ in range(steps):
            for koi in self.school:
                seed = koi.seed
                a = seed * 2.2 + t * (.23 + .04 * cos(seed))
                gx = 640 + 298 * cos(a) + 65 * sin(1.8 * a)
                gy = 360 + 175 * sin(1.3 * a + seed)
                # 自然分开目标，保留靠近水面的轻微游动，避免全体绕着光标同步打圈。
                spread = (1 - .62 * feed - .24 * moving) * (106 + 57 * sin(seed * 1.37))
                tx = x + spread * cos(seed + .42 * sin(t * .83 + seed))
                ty = y + spread * sin(seed + .42 * cos(t * .71 + seed))
                tx, ty = min(1180, max(100, tx)), min(634, max(86, ty))
                koi.swim(dt / steps, gx + (tx - gx) * pull, gy + (ty - gy) * pull,
                         pull, feed, moving, self.school)

    def draw(self, p):
        t = self.time
        for koi in self.school:
            koi.draw(p)
        for i in range(34):
            x, y = 627 + 440 * sin(i * 4.1 + .07 * t), 349 + 263 * cos(i * .94 + .081 * t)
            _spark(p, x, y, 1.8 + sin(t + i), 94 + 93 * sin(1.9 * t + i))
        if self.hover > .01:
            _glow(p, self.x, self.y, 64, "#cbffff", self.hover * 63)
            _water_ring(p, self.x, self.y, 18 + 3 * sin(t * 3), 1.6, self.hover * 158, 1.)
        for start, x, y in self.rings:
            age = t - start
            a = min(1., 2.65 - age)
            for i in range(3):
                r = (age - i * .16) * 106
                if r > 0:
                    _water_ring(p, x, y, r, 1.6 - .38 * i, a * (176 - 40 * age))
            p.setPen(Qt.NoPen)
            for i in range(12):
                r = (7 + i * 3.4) * (1 - exp(-6 * age))
                p.setBrush(_color("#ffcd68", 255 * a))
                p.drawEllipse(QPointF(x + cos(i * 2.4) * r, y + sin(i * 2.4) * r), 3 * a, 2.2 * a)


@lru_cache(maxsize=1)
def _sails():
    image = QImage(584, 584, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    with QPainter(image) as p:
        p.scale(2, 2)
        p.translate(146, 146)
        p.setRenderHint(QPainter.Antialiasing)
        for _ in range(4):
            p.setPen(QPen(QColor("#672841"), 5, Qt.SolidLine, Qt.FlatCap))
            p.drawLine(0, 0, 0, -138)
            p.setPen(QPen(QColor("#ffcb77"), 1))
            p.drawLine(-2, -9, -2, -137)
            p.setPen(QPen(QColor("#723141"), 2))
            p.drawLine(-8, -35, -8, -137)
            p.drawLine(18, -33, 20, -137)
            for y in range(35, 138, 10):
                p.drawLine(-9, -y, 22, -y)
            fabric = QLinearGradient(0, -36, 0, -135)
            fabric.setColorAt(0, QColor("#d57242"))
            fabric.setColorAt(.37, QColor("#ffcd73"))
            fabric.setColorAt(1, QColor("#fff4be"))
            p.setPen(QPen(QColor("#934436"), 1))
            p.setBrush(fabric)
            p.drawPolygon(QPolygonF([QPointF(2, -38), QPointF(17, -51),
                                     QPointF(19, -133), QPointF(2, -136)]))
            p.setPen(QPen(_color("#ac4529", 117), 1.2))
            for y in range(55, 134, 20):
                p.drawLine(3, -y, 18, -y)
            p.rotate(90)
        for r, col in ((11, "#461932"), (7.6, "#b55837"), (4, "#58203a")):
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(col))
            p.drawEllipse(QPointF(), r, r)
    return image


_PETALS = ("#ffffb7", "#ffd53c", "#ff8723", "#fff9d7", "#fa4c1d")


@lru_cache(maxsize=1)
def _petal_path():
    petal = QPainterPath(QPointF(-1, 0))
    petal.cubicTo(-.2, -.98, 1.5, -.76, 1, 0)
    petal.quadTo(.75, .59, -1, 0)
    return petal


def _petal(p, x, y, angle, size, index, opacity):
    p.save()
    p.translate(x, y)
    p.rotate(angle * 180 / pi)
    p.scale(size, size * (.35 + .55 * abs(cos(angle * 1.4))))
    p.fillPath(_petal_path(), _color(_PETALS[index % len(_PETALS)], opacity * 249))
    p.restore()


class Meadow(Scene):
    key, title, subtitle = "meadow", "风过花野", "GOLDEN MEADOW"
    move_hint, click_hint = "左右移动调节风速", "轻点卷起花瓣"
    art = "hills.webp"
    framing = (.83, .31)  # 风车的轮轴在右上方。

    def __init__(self):
        super().__init__()
        self.angle, self.speed, self.wind = 36., 11., 0.
        self.gusts = deque(maxlen=4)
        rng = Random(313)
        self.petals = [(rng.random() * W, rng.uniform(128, H + 80), rng.uniform(.4, 1.4))
                       for _ in range(64)]

    def click(self, x, y):
        self.gusts.append((self.time, x, y))

    def step(self, dt):
        while self.gusts and self.time - self.gusts[0][0] > 2:
            self.gusts.popleft()
        boost = 72 * exp(-2.2 * (self.time - self.gusts[-1][0])) if self.gusts else 0.
        target = 11 + (self.x / W * 69 - 8) * self.hover + boost
        self.speed += (target - self.speed) * (1 - exp(-3 * dt))
        self.angle = (self.angle + self.speed * dt) % 360
        self.wind += (.47 + self.speed * .044) * dt

    def draw(self, p):
        t = self.time
        p.save()
        p.translate(919, 275)
        p.rotate(self.angle)
        p.drawImage(QRectF(-146, -146, 292, 292), _sails())
        p.restore()
        # 雁群沿远山上方横移，振翅相位互相错开。
        p.setPen(QPen(_color("#652338", 207), 2, Qt.SolidLine, Qt.RoundCap))
        for i in range(-3, 4):
            x = (565 + t * 17 - abs(i) * 34) % 1440 - 70
            y = 167 + i * 18 + 8 * sin(t * .72 + i * 1.76)
            w = 10 + 2 * sin(i)
            flap = 5 * sin(t * 4.13 + i) - 3
            bird = QPainterPath(QPointF(x - w, y + flap))
            bird.quadTo(x - w * .33, y - 4, x, y)
            bird.quadTo(x + w * .45, y - 5, x + w, y + flap)
            p.drawPath(bird)
        for i, (x0, y0, scale) in enumerate(self.petals):
            x = (x0 + self.wind * 53 * scale) % (W + 50) - 25
            y = y0 + sin(i + self.wind * .81) * 38 * scale
            influence = self.hover / (1 + ((x - self.x) ** 2 + (y - self.y) ** 2) / 15000)
            _petal(p, x + 65 * influence, y - 148 * influence, i + self.wind * scale,
                   6 * scale, i, .78)
        if self.hover > .01:
            for i in range(10):
                a = i * 2.4 + self.wind * 2.05
                r = 17 + i * 6
                _petal(p, self.x + cos(a) * r, self.y + sin(a) * r * .58, a, 5.8, i, self.hover)
        for start, x, y in self.gusts:
            age = t - start
            for i in range(26):
                a = i * 2.4 + 3.6 * age
                r = (35 + (i * 47 % 147)) * (1 - exp(-2.7 * age))
                _petal(p, x + r * cos(a) + age * 88, y + r * sin(a) * .7 - 62 * age,
                       a + i, 4 + i % 6, i, min(1., 2 - age))


SCENES = (Aurora, Pond, Meadow)
