"""Qt 设置窗的静态玻璃极光背景。

背景只在尺寸、主题或特效档位变化时绘制一次，之后重复贴一张 QPixmap。
这样分段条、开关、滑块和页签的动画只占用前景重绘预算，不会再和星点、
线段物理及全窗合成争抢 GUI 线程。

保留 ``step`` 和旧的状态字段是为了让旧探针可以安全调用。它们现在是
兼容接口，不会推进动画，也不会改变鼠标附近的画面。
"""
import math
import random

from PySide6 import QtCore, QtGui


# 四档仍沿用已有的 fx_level 配置。数值表达静态装饰密度和光晕强度，
# 不再代表每帧要运行的粒子数量。
LEVEL_PARAMS = {
    "off":      {"lines": 0,  "stars": 0,  "glow": 0.0},
    "light":    {"lines": 8,  "stars": 18, "glow": 0.58},
    "standard": {"lines": 12, "stars": 28, "glow": 0.84},
    "full":     {"lines": 16, "stars": 42, "glow": 1.08},
}

_DARK_ACCENT = {"a1": (66, 126, 255), "a2": (145, 103, 246), "a3": (39, 206, 224)}
_LIGHT_ACCENT = {"a1": (62, 119, 235), "a2": (126, 91, 218), "a3": (20, 164, 190)}
_SEED_SEGS = 20261221
_SEED_STARS = 20261222


def _level(name):
    return name if name in LEVEL_PARAMS else "standard"


def _color(value, fallback):
    c = QtGui.QColor(value or fallback)
    return c if c.isValid() else QtGui.QColor(fallback)


def _blend(a, b, amount):
    amount = max(0.0, min(1.0, float(amount)))
    return QtGui.QColor(
        round(a.red() * (1.0 - amount) + b.red() * amount),
        round(a.green() * (1.0 - amount) + b.green() * amount),
        round(a.blue() * (1.0 - amount) + b.blue() * amount),
        255,
    )


class SettingsBg:
    """一次绘制、长期复用的设置窗背景。"""

    def __init__(self, theme=None, level="standard", scale=1.0):
        self._theme = dict(theme or {})
        self._level = _level(level)
        self._scale = max(0.5, float(scale or 1.0))
        self._lines = []
        self._stars = []
        self._bg_pm = None
        self._bg_stamp = None
        self._rebuild()

    # ------------------------------------------------------------------ 配置
    def set_theme(self, theme):
        new = dict(theme or {})
        if new == self._theme:
            return
        self._theme = new
        self.invalidate()

    def set_level(self, level):
        level = _level(level)
        if level == self._level:
            return
        self._level = level
        self._rebuild()
        self.invalidate()

    def set_scale(self, scale):
        scale = max(0.5, float(scale or 1.0))
        if abs(scale - self._scale) < 1e-3:
            return
        self._scale = scale
        self._rebuild()
        self.invalidate()

    def invalidate(self):
        self._bg_pm = None
        self._bg_stamp = None

    # ------------------------------------------------------------------ 状态
    def level(self):
        return self._level

    def is_off(self):
        return self._level == "off"

    def _u(self, value):
        return int(round(float(value) * self._scale))

    def _dark(self):
        try:
            from ui.qt_main.look import is_dark
            return bool(is_dark(self._theme))
        except Exception:
            return str(self._theme.get("bg", "#f0f0f0")).lower() in {
                "#2e2e2e", "#1e1e1e", "#252525", "#202020",
            }

    def _palette(self):
        theme = self._theme
        dark = self._dark()
        accents = _DARK_ACCENT if dark else _LIGHT_ACCENT
        return {
            "bg": str(theme.get("bg") or ("#202633" if dark else "#eef3fb")),
            "fg": str(theme.get("fg") or ("#e8edf8" if dark else "#1b2433")),
            "muted": str(theme.get("muted_fg") or ("#8995ab" if dark else "#68758b")),
            "line": str(theme.get("border") or ("#3a465d" if dark else "#d4ddeb")),
            "dark": dark,
            "a1": accents["a1"],
            "a2": accents["a2"],
            "a3": accents["a3"],
        }

    def _rebuild(self):
        params = LEVEL_PARAMS[self._level]
        self._lines = self._build_lines(params["lines"])
        self._stars = self._build_stars(params["stars"])

    def _build_lines(self, count):
        rnd = random.Random(_SEED_SEGS)
        result = []
        for _ in range(int(count)):
            result.append({
                "x": rnd.uniform(0.04, 0.96),
                "y": rnd.uniform(0.08, 0.94),
                "angle": rnd.uniform(-math.pi, math.pi),
                "length": rnd.uniform(26.0, 76.0),
            })
        return result

    def _build_stars(self, count):
        rnd = random.Random(_SEED_STARS)
        return [
            (rnd.uniform(0.03, 0.97), rnd.uniform(0.06, 0.95),
             rnd.uniform(0.7, 1.8), rnd.uniform(0.16, 0.42))
            for _ in range(int(count))
        ]

    # ------------------------------------------------------------------ 绘制
    def paint(self, painter, width, height):
        """绘制缓存背景。首次调用后只执行一次贴图。"""
        if self.is_off() or width <= 1 or height <= 1:
            return
        palette = self._palette()
        key = (
            int(width), int(height), self._level, round(self._scale, 3),
            palette["bg"], palette["line"], palette["dark"],
            palette["a1"], palette["a2"], palette["a3"],
        )
        if self._bg_pm is None or self._bg_stamp != key:
            self._bg_pm = self._render_static(int(width), int(height), palette)
            self._bg_stamp = key
        painter.drawPixmap(0, 0, self._bg_pm)

    def _render_static(self, width, height, palette):
        pm = QtGui.QPixmap(max(1, width), max(1, height))
        base = _color(palette["bg"], "#202633" if palette["dark"] else "#eef3fb")
        pm.fill(base)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.Antialiasing)

        # 低对比度底色渐变，保持原主题色作为视觉锚点。
        top = _blend(base, QtGui.QColor("#0d1b31" if palette["dark"] else "#ffffff"),
                     0.30 if palette["dark"] else 0.32)
        bottom = _blend(base, QtGui.QColor("#11131f" if palette["dark"] else "#dbe8fb"),
                        0.24 if palette["dark"] else 0.18)
        gradient = QtGui.QLinearGradient(0, 0, width, height)
        gradient.setColorAt(0.0, top)
        gradient.setColorAt(0.58, base)
        gradient.setColorAt(1.0, bottom)
        p.fillRect(0, 0, width, height, QtGui.QBrush(gradient))

        strength = LEVEL_PARAMS[self._level]["glow"]
        if strength:
            self._paint_glow(p, width, height, palette, strength)
            self._paint_grid(p, width, height, palette, strength)
            self._paint_constellation(p, width, height, palette, strength)
        self._paint_vignette(p, width, height, palette)
        p.end()
        pm.setDevicePixelRatio(1.0)
        return pm

    def _paint_glow(self, p, width, height, palette, strength):
        p.setPen(QtCore.Qt.NoPen)
        for key, x, y, radius, alpha in (
                ("a1", 0.18, 0.18, 0.72, 48),
                ("a2", 0.84, 0.36, 0.80, 42),
                ("a3", 0.48, 0.92, 0.64, 36)):
            color = QtGui.QColor(*palette[key])
            r = max(width, height) * radius
            glow = QtGui.QRadialGradient(QtCore.QPointF(width * x, height * y), r)
            glow.setColorAt(0.0, QtGui.QColor(color.red(), color.green(), color.blue(),
                                              round(alpha * strength)))
            glow.setColorAt(0.52, QtGui.QColor(color.red(), color.green(), color.blue(),
                                               round(alpha * strength * 0.38)))
            glow.setColorAt(1.0, QtGui.QColor(color.red(), color.green(), color.blue(), 0))
            p.setBrush(QtGui.QBrush(glow))
            p.drawEllipse(QtCore.QPointF(width * x, height * y), r, r)

    def _paint_grid(self, p, width, height, palette, strength):
        step = max(42, self._u(62))
        color = QtGui.QColor(*palette["a1"])
        color.setAlpha(round((22 if palette["dark"] else 15) * strength))
        p.setPen(QtGui.QPen(color, 1.0))
        lines = []
        for x in range(-step, width + step, step):
            lines.append(QtCore.QLineF(x, 0, x, height))
        for y in range(-step, height + step, step):
            lines.append(QtCore.QLineF(0, y, width, y))
        p.drawLines(lines)

    def _paint_constellation(self, p, width, height, palette, strength):
        line_color = QtGui.QColor(*palette["a2"])
        line_color.setAlpha(round(98 * strength))
        p.setPen(QtGui.QPen(line_color, 1.0))
        lines = []
        for segment in self._lines:
            cx, cy = segment["x"] * width, segment["y"] * height
            half = self._u(segment["length"]) * 0.5
            dx = math.cos(segment["angle"]) * half
            dy = math.sin(segment["angle"]) * half
            lines.append(QtCore.QLineF(cx - dx, cy - dy, cx + dx, cy + dy))
        if lines:
            p.drawLines(lines)

        dot_color = QtGui.QColor(*palette["a3"])
        p.setPen(QtCore.Qt.NoPen)
        for x, y, radius, alpha in self._stars:
            dot_color.setAlpha(round(255 * alpha * strength))
            p.setBrush(dot_color)
            p.drawEllipse(QtCore.QPointF(x * width, y * height), radius, radius)

        # 三个固定的细环形成“玻璃仪表盘”层次，不含动画和定时器。
        ring = QtGui.QColor(*palette["a1"])
        ring.setAlpha(round(50 * strength))
        p.setBrush(QtCore.Qt.NoBrush)
        p.setPen(QtGui.QPen(ring, 1.0))
        for rect, start, span in (
                (QtCore.QRectF(width * 0.60, height * 0.06, width * 0.58, height * 0.58), 205, 82),
                (QtCore.QRectF(-width * 0.18, height * 0.58, width * 0.64, height * 0.64), 25, 70),
                (QtCore.QRectF(width * 0.35, height * 0.70, width * 0.30, height * 0.30), 130, 55),
        ):
            p.drawArc(rect, start * 16, span * 16)

    def _paint_vignette(self, p, width, height, palette):
        alpha = 52 if palette["dark"] else 18
        vignette = QtGui.QRadialGradient(QtCore.QPointF(width * 0.5, height * 0.47),
                                         max(width, height) * 0.78)
        vignette.setColorAt(0.0, QtGui.QColor(0, 0, 0, 0))
        vignette.setColorAt(0.68, QtGui.QColor(0, 0, 0, 0))
        vignette.setColorAt(1.0, QtGui.QColor(0, 0, 0, alpha))
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QBrush(vignette))
        p.drawRect(0, 0, width, height)
