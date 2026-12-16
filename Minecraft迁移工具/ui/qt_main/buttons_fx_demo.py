# ui/qt_main/buttons_fx_demo.py
"""工具栏按钮动效实验台。仅模拟操作，不读取模组或写入用户配置。

    python -m ui.qt_main.buttons_fx_demo
    python -m ui.qt_main.buttons_fx_demo --light --variant H --target add
    python -m ui.qt_main.buttons_fx_demo --toolbars --shot toolbar.png

在“应用到”或工具栏中选按钮，数字键 1–8 选方案。勾选“保留其他特效”可在
底部工具栏组合多个方案。点击当前特效按钮模拟 2 秒操作，持续时间跟随播放速度。
空格暂停或继续，T 切换主题，S 切换全部演示。
"""

from __future__ import annotations

import argparse
from functools import lru_cache
import math
import os
from pathlib import Path
import sys
import time
from typing import NamedTuple

if not __package__:  # 支持直接从 IDE 运行这个文件
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root))
    for portable in (root / "_qt", root.parent / "_qt"):
        if portable.is_dir():
            sys.path.append(str(portable))

from PySide6 import QtCore, QtGui, QtWidgets
from ui.qt_main.grad_button import GradientButton, PADX, PADY, measure_width, tk


DARK = {
    "is_dark": True, "bg": "#10141d", "card": "#191f2b", "fg": "#f1f5fc",
    "muted": "#a0adc2", "border": "#303a4b", "accent": "#77e2ce",
    "active": "#213c3e", "hover": "#263041", "button": "#142e2d",
}
LIGHT = {
    "is_dark": False, "bg": "#f1f4f8", "card": "#ffffff", "fg": "#19253a",
    "muted": "#53647b", "border": "#d5dfe9", "accent": "#067a71",
    "active": "#d6f3ed", "hover": "#e5ecf4", "button": "#ffffff",
}


class _Target(NamedTuple):
    symbol: str
    label: str
    busy: str
    kind: str


TARGETS = {
    "view": _Target("📂", "放大查看", "打开中…", "neutral"),
    "add": _Target("➕", "添加模组", "添加中…", "add"),
    "scan": _Target("🔍", "扫描差异", "扫描中…", "add"),
    "clear": _Target("🗑️", "清空清单", "清空中…", "danger"),
    "check": _Target("🔎", "检查存在", "检查中…", "neutral"),
}

VARIANTS = (
    ("scanner", "雷达扫描", "青色光束依次点亮差异标记"),
    ("prism", "双色棱镜", "左右移动鼠标，拖动双色分界"),
    ("aurora", "星幕极光", "极光缓慢交叠，亮线沿边缘巡游"),
    ("holo", "全息附魔", "斜纹上自动扫过一道虹彩"),
    ("ember", "熔金余烬", "火星从炽热的金色边缘升起"),
    ("circuit", "脉冲电路", "蓝色脉冲沿两侧线路汇入节点"),
    ("crystal", "紫晶折光", "晶面依次折射，棱角闪烁星芒"),
    ("forest", "林间萤火", "萤火在层叠的松林间浮动"),
)

# 预览卡的环境光、方案编号、选中描边共用同一组色相。
_ACCENTS = {
    "scanner": ("#55e2ca", "#007d70"), "prism": ("#92aaff", "#405aca"),
    "aurora": ("#77d2ff", "#036d99"), "holo": ("#c7abff", "#7352bd"),
    "ember": ("#ffae62", "#a14a13"), "circuit": ("#67bcff", "#1464be"),
    "crystal": ("#f59bed", "#a13799"), "forest": ("#a3dc76", "#41762b"),
}


def _accent(key, dark):
    return _ACCENTS[key][0 if dark else 1]


def _frame_ms(widget) -> int:
    try:
        from utils import anim
        win = widget.window() if widget is not None else None
        return max(1, int(anim.frame_ms(win)))
    except Exception:
        return 8


class _PrecGuard:
    """配对管理 anim.hold() / release()，销毁时靠纯 Python 对象安全归还。"""
    __slots__ = ("held",)

    def __init__(self):
        self.held = False

    def acquire(self):
        if not self.held:
            self.held = True
            try:
                from utils import anim
                anim.hold()
            except Exception:
                self.held = False

    def release(self):
        if self.held:
            self.held = False
            try:
                from utils import anim
                anim.release()
            except Exception:
                pass


def _clamp(v, lo=0.0, hi=1.0):
    return lo if v < lo else hi if v > hi else v


def _lerp_color(c1: str, c2: str, k: float) -> QtGui.QColor:
    a, b = QtGui.QColor(c1), QtGui.QColor(c2)
    k = _clamp(k)
    return QtGui.QColor(
        int(a.red() + (b.red() - a.red()) * k),
        int(a.green() + (b.green() - a.green()) * k),
        int(a.blue() + (b.blue() - a.blue()) * k),
    )


def _alpha(color, value):
    c = QtGui.QColor(color)
    c.setAlphaF(_clamp(value))
    return c


def _glow(p, x, y, radius, color, alpha):
    g = QtGui.QRadialGradient(x, y, radius)
    g.setColorAt(0, _alpha(color, alpha))
    g.setColorAt(1, _alpha(color, 0))
    p.fillRect(QtCore.QRectF(x - radius, y - radius, 2 * radius, 2 * radius), g)


def _polygon(points):
    return QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in points])


# 以下四幅纹理统一在 212 × 56 的坐标系绘制，工具栏与特写保持同一构图。
def _ember(p, t):
    _glow(p, 94 + 66 * math.sin(t * 1.4), 78, 84, "#ff9a26", 0.65)
    for i in range(29):
        # 每颗火星有固定的起点和速度，升到顶端前渐隐。
        age = (i * 0.618 + t * (0.31 + 0.06 * (i % 5))) % 1
        x = (i * 83 % 212) + 9 * math.sin(i + 3 * age) + 6 * age
        y = 58 - age * (35 + i * 11 % 28)
        k = math.sin(age * math.pi) ** 0.65
        if 48 < x < 164 and 12 < y < 43:
            k *= 0.32
        size = (1.2 + (i % 4) * 0.55) * k
        _glow(p, x, y, 6, "#ff7823", k * 0.74)
        p.fillRect(QtCore.QRectF(x-size/2, y-size, size, size*1.5),
                   _alpha("#ffe18d" if i % 3 else "#ff8a46", k))
    for i in range(3):
        ridge = [(x, 49 + 3 * i + 2 * math.sin(x * 0.14 + t * 2 + i)
                  + 1.5 * math.sin(x * 0.33 - t)) for x in range(0, 216, 4)]
        p.setBrush(("#ef5223", "#ff952f", "#ffe583")[i])
        p.drawPolygon(_polygon(ridge + [(216, 57), (0, 57)]))


def _circuit(p, t):
    # 两端电路镜像，脉冲沿折线按距离前进。
    for side in range(2):
        p.save()
        if side:
            p.translate(212, 56)
            p.rotate(180)
        for i, (start, end, width) in enumerate(((3, 10, 73), (11, 21, 46),
                                                 (32, 32, 32), (47, 39, 53), (54, 48, 84))):
            trace = _polygon([(-2, start), (width * .36, start),
                              (width * .36 + abs(end-start), end), (width, end)])
            p.setPen(QtGui.QPen(_alpha("#7adfff", .53), 1))
            p.drawPolyline(trace)
            path = QtGui.QPainterPath()
            path.addPolygon(trace)
            u = (0.6 * t + i * .37 + side * .23) % 1
            pos = path.pointAtPercent(u)
            p.setBrush(_alpha("#affaff", .24 + .76 * u**5))
            p.drawEllipse(trace.last(), 2.1, 2.1)
            _glow(p, pos.x(), pos.y(), 10, "#19dfff", .86)
            p.setPen(QtGui.QPen(QtGui.QColor("#d0ffff"), 1.7))
            p.drawLine(path.pointAtPercent(max(0, u - .08)), pos)
        p.restore()


def _crystal(p, t):
    for side in range(2):
        p.save()
        if side:
            p.translate(212, 56)
            p.rotate(180)
        # 从边缘伸出的晶簇。各棱面有独立朝向，反光不会一起明灭。
        for i, (x, y, w, slant) in enumerate(((3, 4, 20, -9), (52, 26, 14, -22),
                                              (29, 10, 16, -11), (13, 33, 20, -10))):
            tip, foot = (x, y), (x + slant, 62)
            left, right = (x - w, y + 12), (x + w * .67, y + 17)
            mid = (x - 1, y + 21)
            faces = ((tip, left, mid), (tip, mid, right),
                     (left, mid, foot, (foot[0] - w, 62)), (mid, right, (foot[0]+w, 62), foot))
            for j, face in enumerate(faces):
                shine = (.5 + .5 * math.cos(t * 2.5 - i * 1.7 + j + side)) ** 4
                color = ("#ffb5f8", "#c664f0", "#844bdc", "#e557c5")[j]
                p.setBrush(_alpha(color, .45 + .51 * shine))
                p.drawPolygon(_polygon(face))
        for i, (x, y) in enumerate(((29, 10), (51, 26), (83, 48), (126, 8))):
            k = (.5 + .5 * math.sin(3 * t + i * 2.4 + side * 3)) ** 3
            _glow(p, x, y, 11, "#ffb3ff", k)
            p.setBrush(_alpha("#fff7ff", k))
            p.drawPolygon(_polygon([(x, y-6), (x+1, y-1), (x+5, y), (x+1, y+1),
                                     (x, y+6), (x-1, y+1), (x-5, y), (x-1, y-1)]))
        p.restore()


@lru_cache(maxsize=3)
def _pines(layer):
    """树影固定，单层轮廓可在不同大小的按钮间复用。"""
    path = QtGui.QPainterPath()
    path.setFillRule(QtCore.Qt.WindingFill)
    points = [(0, 0), (6, .45), (3, .45), (9, .74), (5, .74), (13, 1)]
    for i in range(14):
        x = i * 17 - 3 + layer * 4
        height = 12 + (abs(x - 106) / 106) ** 2 * 35 + (i * 17 % 11) - layer * 6
        y = 58 - height
        path.addPolygon(_polygon([(x + dx, y + dy * height) for dx, dy in points]
                                 + [(x - dx, y + dy * height) for dx, dy in reversed(points)]))
    return path


def _forest(p, t):
    _glow(p, 175, 28, 45, "#f9f490", .45)
    p.setBrush(QtGui.QColor("#fffacc"))
    p.drawEllipse(QtCore.QPointF(175, 13), 5.6, 5.6)
    for layer, color in enumerate(("#26766a", "#104844", "#082f31")):
        p.fillPath(_pines(layer), QtGui.QColor(color))
    for i in range(17):
        # 先在文字周围分布固定起点，再叠加浮动，避免越过边界时突然跳位。
        x, y = 8 + i * 71 % 197, 7 + i * 23 % 42
        if 52 < x < 159:
            y = 9 if i % 2 else 47
        x += 4 * math.sin(t + i)
        y += 3 * math.cos(t * 1.4 + 2 * i)
        k = .16 + .84 * (.5 + .5 * math.sin(2.3 * t + i * 4.4)) ** 2
        _glow(p, x, y, 8, "#d7ff51", .7 * k)
        p.setBrush(_alpha("#fbffbe", k))
        p.drawEllipse(QtCore.QPointF(x, y), 1.5, 1.5)


_TEXTURES = {
    "ember": ("#551b34", "#b14320", _ember),
    "circuit": ("#1546bc", "#092463", _circuit),
    "crystal": ("#70289c", "#491c80", _crystal),
    "forest": ("#095157", "#229268", _forest),
}


def _draw_effect_face(
    p: QtGui.QPainter,
    r: QtCore.QRectF,
    radius: float,
    variant: str,
    phase: float,
    hover: float,
    mouse_u: float,
    scanning: bool,
    is_dark: bool,
):
    """文字下方的底面与纹理。速度已由实验台的共享时钟积分。"""
    path = QtGui.QPainterPath()
    path.addRoundedRect(r, radius, radius)

    w, h = r.width(), r.height()
    hv = _clamp(hover)

    # 1) 按方案画基础彩色底面 + 专属纹理（裁在圆角按钮面内部）
    p.save()
    p.setClipPath(path)

    if variant in _TEXTURES:
        top, bottom, draw = _TEXTURES[variant]
        bg = QtGui.QLinearGradient(r.topLeft(), r.bottomLeft())
        bg.setColorAt(0, _lerp_color(top, "#ffffff", .10 * hv))
        bg.setColorAt(1, _lerp_color(bottom, "#ffffff", .08 * hv))
        p.fillRect(r, bg)
        p.setPen(QtCore.Qt.NoPen)
        p.translate(r.topLeft())
        p.scale(w / 212.0, h / 56.0)
        draw(p, phase)
    elif variant == "scanner":
        # 方案 A：雷达激光扫描仪 —— 深海青蓝 → 翡翠青
        top_c = _lerp_color("#0c7c73" if is_dark else "#0e8e84", "#ffffff", 0.16 * hv)
        bot_c = _lerp_color("#095566" if is_dark else "#0a687c", "#ffffff", 0.16 * hv)
        bg = QtGui.QLinearGradient(r.topLeft(), r.bottomLeft())
        bg.setColorAt(0.0, top_c)
        bg.setColorAt(1.0, bot_c)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QBrush(bg))
        p.drawRect(r)

        # 微弱雷达矩阵刻度底纹（科技感但不抢文字）
        grid_step = max(6.0, h * 0.26)
        p.setPen(QtGui.QPen(QtGui.QColor(150, 255, 240, int(18 + 14 * hv)), 0.7))
        gx = r.left() + grid_step * 0.5
        while gx < r.right():
            p.drawLine(QtCore.QPointF(gx, r.top()), QtCore.QPointF(gx, r.bottom()))
            gx += grid_step
        gy = r.top() + grid_step * 0.5
        while gy < r.bottom():
            p.drawLine(QtCore.QPointF(r.left(), gy), QtCore.QPointF(r.right(), gy))
            gy += grid_step

        # 光束和拖尾完全离开右边缘后再开始下一轮。
        cycle = (phase * 0.42) % 1.0
        bx = r.left() + w * (cycle * 1.8 - .2)

        if bx < r.right() + w * .34:
            # 拖尾辉光（激光束后方柔和青绿光晕）
            tail_w = w * 0.34
            tg = QtGui.QLinearGradient(bx - tail_w, r.top(), bx + w * 0.06, r.top())
            tg.setColorAt(0.0, QtGui.QColor(72, 255, 224, 0))
            tg.setColorAt(0.72, QtGui.QColor(72, 255, 224, int(52 + 34 * hv + (28 if scanning else 0))))
            tg.setColorAt(0.92, QtGui.QColor(225, 255, 250, int(115 + 45 * hv)))
            tg.setColorAt(1.0, QtGui.QColor(225, 255, 250, 0))
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QBrush(tg))
            p.drawRect(QtCore.QRectF(bx - tail_w, r.top(), tail_w + w * 0.06, h))

            # 细锐激光核心线
            core_pen = QtGui.QPen(QtGui.QColor(220, 255, 252, int(170 + 60 * hv)), max(1.2, h * 0.05))
            p.setPen(core_pen)
            p.drawLine(QtCore.QPointF(bx, r.top()), QtCore.QPointF(bx, r.bottom()))

        # 差异微光点：激光刚刚扫过时短暂亮起的小青/琥珀点（象征检测到差异！）
        blips = (
            (0.22, 0.26, QtGui.QColor(130, 255, 215)),
            (0.46, 0.74, QtGui.QColor(255, 214, 102)),
            (0.74, 0.30, QtGui.QColor(130, 255, 215)),
            (0.86, 0.68, QtGui.QColor(255, 160, 122)),
        )
        p.setPen(QtCore.Qt.NoPen)
        for bu, bv, bcol in blips:
            px = r.left() + w * bu
            py = r.top() + h * bv
            dist = bx - px
            # 刚被激光扫过 0..0.38*w 时亮起然后柔和衰减
            if 0.0 <= dist <= w * 0.38:
                k = (1.0 - dist / (w * 0.38)) ** 1.6
                # 外光环
                halo = QtGui.QColor(bcol)
                halo.setAlpha(int(110 * k))
                p.setBrush(halo)
                p.drawEllipse(QtCore.QPointF(px, py), h * 0.14 * (0.7 + 0.5 * (1.0 - k)),
                              h * 0.14 * (0.7 + 0.5 * (1.0 - k)))
                # 亮核
                core = QtGui.QColor(255, 255, 255, int(225 * k))
                p.setBrush(core)
                p.drawEllipse(QtCore.QPointF(px, py), max(1.2, h * 0.05), max(1.2, h * 0.05))

        # 顶边 1px 亮青高光
        p.fillRect(QtCore.QRectF(r.left(), r.top(), w, 1.0),
                   QtGui.QColor(160, 255, 245, int(75 + 60 * hv)))

    elif variant == "prism":
        # 方案 B：双色差异棱镜 —— 左翡翠青（源） ↔ 右电光蓝紫（目标），对比分割线跟手滑动
        # 平时分割线在 0.36..0.64 之间缓缓呼吸巡游；悬停时紧跟鼠标 mouse_u
        idle_u = 0.50 + 0.18 * math.sin(phase * 1.15)
        split_u = idle_u * (1.0 - hv) + _clamp(mouse_u, 0.12, 0.88) * hv
        sx = r.left() + w * split_u
        slant = h * 0.38  # 斜切角度，视觉更有速度感

        # 整面先铺右侧「目标蓝紫」渐变
        r_top = _lerp_color("#3b6cff" if is_dark else "#3b72f6", "#ffffff", 0.15 * hv)
        r_bot = _lerp_color("#6c42d9" if is_dark else "#5b3fd6", "#ffffff", 0.15 * hv)
        rg = QtGui.QLinearGradient(r.topLeft(), r.bottomLeft())
        rg.setColorAt(0.0, r_top)
        rg.setColorAt(1.0, r_bot)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QBrush(rg))
        p.drawRect(r)

        # 左侧「源翡翠青」斜切多边形
        left_poly = QtGui.QPolygonF([
            QtCore.QPointF(r.left() - 2.0, r.top() - 2.0),
            QtCore.QPointF(sx + slant * 0.5, r.top() - 2.0),
            QtCore.QPointF(sx - slant * 0.5, r.bottom() + 2.0),
            QtCore.QPointF(r.left() - 2.0, r.bottom() + 2.0),
        ])
        l_top = _lerp_color("#18b888" if is_dark else "#15b081", "#ffffff", 0.15 * hv)
        l_bot = _lerp_color("#0e8a78" if is_dark else "#0e8575", "#ffffff", 0.15 * hv)
        lg = QtGui.QLinearGradient(r.topLeft(), r.bottomLeft())
        lg.setColorAt(0.0, l_top)
        lg.setColorAt(1.0, l_bot)
        p.setBrush(QtGui.QBrush(lg))
        p.drawPolygon(left_poly)

        # 柔和棱镜融合过渡光带（盖在分割线两侧，既看得出左右双色又不生硬）
        band_w = max(14.0, w * 0.24)
        p.save()
        p.translate(sx, r.center().y())
        p.rotate(math.degrees(math.atan2(slant, h)))
        mg = QtGui.QLinearGradient(-band_w * 0.5, 0.0, band_w * 0.5, 0.0)
        mg.setColorAt(0.0, QtGui.QColor(255, 255, 255, 0))
        mg.setColorAt(0.42, QtGui.QColor(210, 255, 255, int(48 + 38 * hv)))
        mg.setColorAt(0.50, QtGui.QColor(255, 255, 255, int(135 + 65 * hv)))
        mg.setColorAt(0.58, QtGui.QColor(225, 215, 255, int(48 + 38 * hv)))
        mg.setColorAt(1.0, QtGui.QColor(255, 255, 255, 0))
        p.setBrush(QtGui.QBrush(mg))
        p.drawRect(QtCore.QRectF(-band_w * 0.5, -h, band_w, h * 2.0))
        # 中心细锐棱镜光丝
        p.fillRect(QtCore.QRectF(-0.7, -h, 1.4, h * 2.0),
                   QtGui.QColor(255, 255, 255, int(155 + 75 * hv)))
        p.restore()

        # 上半轻微玻璃折光，拉通左右统一质感
        gl = QtGui.QLinearGradient(r.topLeft(), QtCore.QPointF(r.left(), r.top() + h * 0.45))
        gl.setColorAt(0.0, QtGui.QColor(255, 255, 255, int(42 + 25 * hv)))
        gl.setColorAt(1.0, QtGui.QColor(255, 255, 255, 0))
        p.setBrush(QtGui.QBrush(gl))
        p.drawRect(QtCore.QRectF(r.left(), r.top(), w, h * 0.45))

    elif variant == "aurora":
        # 方案 C：星曜极光徽章 —— 呼应 FlipButton 的深邃高定质感（暗底/彩底自适应）
        if is_dark:
            c_top = _lerp_color("#16323a", "#214b57", hv)
            c_bot = _lerp_color("#0c1c26", "#132d3d", hv)
        else:
            c_top = _lerp_color("#1b6d85", "#2486a2", hv)
            c_bot = _lerp_color("#14496a", "#1c5e88", hv)
        bg = QtGui.QLinearGradient(r.topLeft(), r.bottomLeft())
        bg.setColorAt(0.0, c_top)
        bg.setColorAt(1.0, c_bot)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QBrush(bg))
        p.drawRect(r)

        # 内部柔和极光丝绸光流（青绿 + 冰蓝 + 微紫，极度克制顺滑）
        blobs = (
            (0.25 + 0.35 * math.sin(phase * 0.85), 0.35 + 0.25 * math.cos(phase * 0.70),
             QtGui.QColor(56, 232, 185, int(92 + 52 * hv)), 0.58),
            (0.75 + 0.32 * math.cos(phase * 0.75 + 1.2), 0.65 + 0.25 * math.sin(phase * 0.90),
             QtGui.QColor(82, 168, 255, int(88 + 48 * hv)), 0.55),
            (0.50 + 0.38 * math.sin(phase * 0.60 + 2.8), 0.50 + 0.20 * math.cos(phase * 1.05),
             QtGui.QColor(178, 130, 255, int(62 + 40 * hv)), 0.48),
        )
        for ux, uy, col, rk in blobs:
            cx, cy = r.left() + w * ux, r.top() + h * uy
            rad = max(h * 1.15, w * rk)
            rg = QtGui.QRadialGradient(QtCore.QPointF(cx, cy), rad)
            rg.setColorAt(0.0, col)
            c_end = QtGui.QColor(col)
            c_end.setAlpha(0)
            rg.setColorAt(1.0, c_end)
            p.setBrush(QtGui.QBrush(rg))
            p.drawRect(r)

        # 左侧竖直小强调条（和 FlipButton「开始迁移」同款家族基因！）
        bar_h = h * 0.52
        bar_r = QtCore.QRectF(r.left() + 3.2, r.center().y() - bar_h * 0.5, 2.6, bar_h)
        p.setBrush(QtGui.QColor(96, 245, 200, int(190 + 60 * hv)))
        p.drawRoundedRect(bar_r, 1.3, 1.3)

        # 顶部 1px 玻璃高光倒角线
        top_g = QtGui.QLinearGradient(r.topLeft(), r.topRight())
        top_g.setColorAt(0.0, QtGui.QColor(130, 255, 225, 20))
        top_g.setColorAt(0.5, QtGui.QColor(210, 255, 245, int(115 + 75 * hv)))
        top_g.setColorAt(1.0, QtGui.QColor(140, 190, 255, 20))
        p.setPen(QtGui.QPen(QtGui.QBrush(top_g), 1.0))
        p.drawLine(QtCore.QPointF(r.left() + radius * 0.4, r.top() + 0.8),
                   QtCore.QPointF(r.right() - radius * 0.4, r.top() + 0.8))

    elif variant == "holo":
        # 方案 D 的虹彩始终自动扫过，指针只影响亮度。
        c_top = _lerp_color("#1b7f79" if is_dark else "#1e968f", "#ffffff", 0.14 * hv)
        c_bot = _lerp_color("#2e4896" if is_dark else "#3258b5", "#ffffff", 0.14 * hv)
        bg = QtGui.QLinearGradient(r.topLeft(), r.bottomRight())
        bg.setColorAt(0.0, c_top)
        bg.setColorAt(1.0, c_bot)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QBrush(bg))
        p.drawRect(r)

        # 全息虹彩带：完整行程 [-0.75, +1.75] 确保两端完全出界，循环回绕零跳变
        # 无论平时还是悬停高亮均保持连续自动扫光，悬停时仅增强光泽亮度
        shift = (phase * 0.26) % 1.0
        foil_w = w * 0.82
        a_hi = int(68 + 64 * hv + (28 if scanning else 0))
        a_mid = int(42 + 44 * hv)
        core = min(195, int(a_hi * 1.25))
        cx = r.left() + w * (-0.75 + shift * 2.50)
        p.save()
        p.translate(cx, r.center().y())
        p.rotate(-26.0)
        fg = QtGui.QLinearGradient(-foil_w * 0.5, 0.0, foil_w * 0.5, 0.0)
        fg.setColorAt(0.00, QtGui.QColor(120, 255, 220, 0))
        fg.setColorAt(0.22, QtGui.QColor(95, 245, 220, a_mid))
        fg.setColorAt(0.40, QtGui.QColor(145, 200, 255, a_hi))
        fg.setColorAt(0.52, QtGui.QColor(255, 255, 255, core))
        fg.setColorAt(0.65, QtGui.QColor(220, 145, 255, a_hi))
        fg.setColorAt(0.82, QtGui.QColor(255, 210, 140, a_mid))
        fg.setColorAt(1.00, QtGui.QColor(255, 210, 140, 0))
        p.setBrush(QtGui.QBrush(fg))
        p.drawRect(QtCore.QRectF(-foil_w * 0.5, -h * 1.5, foil_w, h * 3.0))
        p.restore()

        # 细碎微斜网格（像真实镭射闪卡的微棱纹）
        p.save()
        p.translate(r.center())
        p.rotate(-32.0)
        diag = math.hypot(w, h) * 1.2
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, int(14 + 14 * hv)), 0.8))
        x = -diag * 0.5
        while x < diag * 0.5:
            p.drawLine(QtCore.QPointF(x, -diag * 0.5), QtCore.QPointF(x, diag * 0.5))
            x += 5.0
        p.restore()

        # 5 颗缓慢闪烁的附魔小星芒（十字符号微闪，很有 MC 附魔灵气）
        stars = (
            (0.14, 0.28, 0.0), (0.31, 0.76, 1.3), (0.64, 0.24, 2.5),
            (0.84, 0.72, 3.8), (0.91, 0.30, 5.1),
        )
        for su, sv, sph in stars:
            tw = (0.5 + 0.5 * math.sin(phase * 2.2 + sph)) ** 3.0
            if tw > 0.12:
                sx, sy = r.left() + w * su, r.top() + h * sv
                sr = max(1.8, h * 0.11 * (0.6 + 0.6 * tw))
                sc = QtGui.QColor(255, 255, 255, int((150 + 85 * hv) * tw))
                p.setPen(QtGui.QPen(sc, 1.0))
                p.drawLine(QtCore.QPointF(sx - sr, sy), QtCore.QPointF(sx + sr, sy))
                p.drawLine(QtCore.QPointF(sx, sy - sr), QtCore.QPointF(sx, sy + sr))

    p.restore()

    # 2) 外描边（方案 C 带边框巡游流光，其余带精致微发光边，让它在一排普通按钮里一眼是主角）
    inset_r = r.adjusted(0.6, 0.6, -0.6, -0.6)
    ir = max(1.0, radius - 0.6)
    p.setBrush(QtCore.Qt.NoBrush)
    if variant == "scanner":
        edge = QtGui.QColor(115, 255, 235, int(95 + 115 * hv + (40 if scanning else 0)))
        p.setPen(QtGui.QPen(edge, 1.0))
        p.drawRoundedRect(inset_r, ir, ir)
    elif variant == "prism":
        eg = QtGui.QLinearGradient(r.topLeft(), r.topRight())
        eg.setColorAt(0.0, QtGui.QColor(115, 255, 215, int(110 + 100 * hv)))
        eg.setColorAt(1.0, QtGui.QColor(170, 155, 255, int(110 + 100 * hv)))
        p.setPen(QtGui.QPen(QtGui.QBrush(eg), 1.05))
        p.drawRoundedRect(inset_r, ir, ir)
    elif variant == "aurora":
        # 基础精细边框 + 沿圆角巡游的高光流线
        base_edge = QtGui.QColor(96, 230, 200, int(90 + 115 * hv))
        p.setPen(QtGui.QPen(base_edge, 1.1))
        p.drawRoundedRect(inset_r, ir, ir)
        border_path = QtGui.QPainterPath()
        border_path.addRoundedRect(inset_r, ir, ir)
        flow_ph = (phase * 0.34) % 1.0
        length = 0.24
        steps = 30
        prev_pt = None
        for i in range(steps + 1):
            u = i / float(steps)
            pt = border_path.pointAtPercent((flow_ph + length * u) % 1.0)
            if prev_pt is not None and (pt - prev_pt).manhattanLength() < w * 0.25:
                k = math.sin(math.pi * u)
                c = QtGui.QColor(215, 255, 248, int((185 + 65 * hv) * (k ** 0.8)))
                pen = QtGui.QPen(c, 1.6)
                pen.setCapStyle(QtCore.Qt.RoundCap)
                p.setPen(pen)
                p.drawLine(prev_pt, pt)
            prev_pt = pt
    elif variant == "holo":
        eg = QtGui.QLinearGradient(r.topLeft(), r.bottomRight())
        eg.setColorAt(0.0, QtGui.QColor(135, 255, 235, int(105 + 110 * hv)))
        eg.setColorAt(0.5, QtGui.QColor(235, 215, 255, int(115 + 110 * hv)))
        eg.setColorAt(1.0, QtGui.QColor(150, 185, 255, int(105 + 110 * hv)))
        p.setPen(QtGui.QPen(QtGui.QBrush(eg), 1.1))
        p.drawRoundedRect(inset_r, ir, ir)
    else:
        p.setPen(QtGui.QPen(_alpha(_accent(variant, True), .65 + .32 * hv), 1.15))
        p.drawRoundedRect(inset_r, ir, ir)


class _EffectButton(GradientButton):
    """同一按钮可以挂载或移除动效，保留原控件、信号和普通渐变外观。"""

    def __init__(self, target, theme, *, large=False):
        spec = TARGETS[target]
        label = f"{spec.symbol} {spec.label}"
        width = 270 if large else max(measure_width(label), measure_width("⏳ " + spec.busy))
        super().__init__(label, kind=spec.kind, theme=theme, height=30, width=width,
                         font_pt=min(9, tk(15)), click_guard_ms=0)
        self._large = large
        self._target = target
        self._variant = None
        self._phase = 0.0
        self._scanning = False
        self._progress = 0.0
        self._mouse_u = .5
        self.setMouseTracking(True)
        self.set_corner_bg("transparent")
        self.setAccessibleName(spec.label)
        if large:
            self.setMinimumWidth(168)
            self.setFixedHeight(66)
            self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            self.setFont(_font(17, True))
        else:
            self.setMinimumWidth(82)

    def set_effect(self, variant):
        self._variant = variant
        if variant is None:
            self.set_scanning(False)
        self.update()

    def set_target(self, target):
        self._target = target
        self.set_kind(TARGETS[target].kind)
        self._refresh_label()

    def _refresh_label(self):
        spec = TARGETS[self._target]
        symbol, label = ("⏳", spec.busy) if self._scanning else (spec.symbol, spec.label)
        self.setText(f"{symbol} {label}")
        self.setAccessibleName(label)

    def set_scanning(self, on):
        if self._scanning != on:
            self._scanning = on
            self._refresh_label()

    def mouseMoveEvent(self, event):
        self._mouse_u = _clamp(event.position().x() / max(1, self.width()))
        if self._variant == "prism":
            self.update()
        super().mouseMoveEvent(event)

    def paintEvent(self, event):
        if self._variant is None or not self.isEnabled():
            return super().paintEvent(event)
        with QtGui.QPainter(self) as p:
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            hover, press = _clamp(self._t), _clamp(self._press)
            dx, dy = (3, 5) if self._large else (tk(PADX), tk(PADY))
            lift = dy * (-.78 * hover * (1 - .5 * press) + .65 * press)
            r = QtCore.QRectF(dx, dy + lift, self.width() - 2 * dx, self.height() - 2 * dy)
            radius = 12 if self._large else tk(8)
            p.setPen(QtCore.Qt.NoPen)
            for y, alpha in ((1, 38), (2, 26), (3, 14)):
                p.setBrush(QtGui.QColor(0, 0, 0, alpha))
                p.drawRoundedRect(r.translated(0, y * dy / 3), radius, radius)
            _draw_effect_face(p, r, radius, self._variant, self._phase, hover,
                              self._mouse_u, self._scanning, self._theme["is_dark"])
            if self._scanning:
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(QtGui.QColor(255, 255, 255, 210))
                p.drawRoundedRect(QtCore.QRectF(r.left()+radius, r.bottom()-3,
                                               (r.width()-2*radius)*self._progress, 2), 1, 1)
            self._draw_label(p, r)

    def _draw_label(self, p, r):
        # 使用矢量图标，两个尺寸的文字和图标都能对齐居中。
        size = 18 if self._large else min(13, r.height() * .62)
        gap = 9 if self._large else 5
        spec = TARGETS[self._target]
        text = spec.busy if self._scanning else spec.label
        font = self.font()
        if not self._large:
            font.setPixelSize(max(9, min(13, int(r.height() * .68))))
        p.setFont(font)
        width = QtGui.QFontMetricsF(font).horizontalAdvance(text) + 2
        x = r.center().x() - (width + size + gap) / 2
        y = r.center().y()
        p.setBrush(QtCore.Qt.NoBrush)
        for offset, color in ((1, "#77000000"), (0, "#ffffff")):
            pen = QtGui.QPen(QtGui.QColor(color), size * .115)
            pen.setCapStyle(QtCore.Qt.RoundCap)
            p.setPen(pen)
            p.drawText(QtCore.QRectF(x + size + gap, r.top() + offset, width, r.height()),
                       QtCore.Qt.AlignCenter, text)
            top = y - size / 2 + offset
            if self._scanning:
                start = int(-(self._phase % 1) * 360 * 16)
                p.drawArc(QtCore.QRectF(x, top, size, size), start, 265 * 16)
            else:
                p.save()
                p.translate(x, top)
                p.scale(size / 20, size / 20)
                pen.setWidthF(2)
                pen.setJoinStyle(QtCore.Qt.RoundJoin)
                p.setPen(pen)
                self._draw_symbol(p)
                p.restore()

    def _draw_symbol(self, p):
        if self._target == "view":
            p.drawPolygon(_polygon([(0, 4), (7, 4), (9, 6), (18, 6),
                                     (18, 9), (4, 9), (1, 17), (0, 17)]))
            p.drawPolyline(_polygon([(18, 9), (20, 9), (17, 17), (1, 17)]))
        elif self._target == "add":
            p.drawLine(10, 2, 10, 18)
            p.drawLine(2, 10, 18, 10)
        elif self._target == "clear":
            p.drawLine(1, 4, 19, 4)
            p.drawPolyline(_polygon([(7, 4), (7, 1), (13, 1), (13, 4)]))
            p.drawPolyline(_polygon([(3, 4), (4, 19), (16, 19), (17, 4)]))
            for x in (8, 12):
                p.drawLine(x, 8, x, 15)
        else:
            p.drawEllipse(QtCore.QRectF(0, 0, 15, 15))
            p.drawLine(13, 13, 19, 19)
            if self._target == "check":
                p.drawPolyline(_polygon([(4, 7), (7, 10), (11, 5)]))


def _font(px, bold=False):
    font = QtGui.QFont()
    font.setFamilies(["Microsoft YaHei UI", "Microsoft YaHei", "Noto Sans CJK SC", "sans-serif"])
    font.setPixelSize(px)
    font.setBold(bold)
    return font


def _label(text, px=13, bold=False, muted=False):
    label = QtWidgets.QLabel(text)
    label.setFont(_font(px, bold))
    label.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
    if muted:
        label.setObjectName("muted")
    return label


def _icon(kind, color):
    """使用矢量控制图标，不依赖系统符号字体。"""
    pm = QtGui.QPixmap(72, 72)
    pm.fill(QtCore.Qt.transparent)
    with QtGui.QPainter(pm) as p:
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.scale(3, 3)
        ink = QtGui.QColor(color)
        pen = QtGui.QPen(ink, 1.8)
        pen.setCapStyle(QtCore.Qt.RoundCap)
        pen.setJoinStyle(QtCore.Qt.RoundJoin)
        p.setPen(pen)
        if kind == "logo":
            p.setPen(QtCore.Qt.NoPen)
            for points, c in (([(12,1),(22,6.5),(12,12),(2,6.5)], "#86fbe8"),
                              ([(2,8),(11.3,13),(11.3,23),(2,17.5)], "#26bba9"),
                              ([(12.7,13),(22,8),(22,17.5),(12.7,23)], "#5283ed")):
                p.setBrush(QtGui.QColor(c))
                p.drawPolygon(_polygon(points))
        elif kind == "pause":
            for x in (6, 14):
                p.fillRect(x, 4, 4, 16, ink)
        elif kind == "play":
            p.setBrush(ink)
            p.drawPolygon(_polygon([(6, 4), (19, 12), (6, 20)]))
        elif kind == "sun":
            p.drawEllipse(QtCore.QPointF(12, 12), 4, 4)
            p.translate(12, 12)
            for _ in range(8):
                p.drawLine(0, 8, 0, 10)
                p.rotate(45)
        elif kind == "moon":
            moon = QtGui.QPainterPath()
            moon.addEllipse(QtCore.QRectF(3, 3, 18, 18))
            p.drawPath(moon.subtracted(moon.translated(6, -5)))
        elif kind == "scan":
            p.translate(12, 12)
            for _ in range(4):
                p.drawPolyline(_polygon([(-9, -4), (-9, -9), (-4, -9)]))
                p.rotate(90)
            p.drawLine(-8, 0, 8, 0)
        elif kind == "grid":
            for x in (3, 13.5):
                for y in (3, 13.5):
                    p.drawRoundedRect(QtCore.QRectF(x, y, 7.5, 7.5), 1.5, 1.5)
        elif kind == "rows":
            for y in (5, 12, 19):
                p.drawLine(3, y, 5, y)
                p.drawLine(9, y, 21, y)
    return QtGui.QIcon(pm)


@lru_cache(maxsize=8)
def _dots(half_columns):
    return _polygon([(x * 12, y * 13) for y in range(-3, 4)
                     for x in range(1 - half_columns, half_columns)])


class _VariantPanel(QtWidgets.QWidget):
    """同一方案有放大卡片和工具栏两种排版。"""

    chosen = QtCore.Signal(int)

    def __init__(self, index, large):
        super().__init__()
        self.index, self.large = index, large
        self.selected = False
        self.theme = DARK
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setMinimumHeight(169 if large else 56)
        self.setAttribute(QtCore.Qt.WA_Hover)

    def mouseReleaseEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.chosen.emit(self.index)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        th = self.theme
        key = VARIANTS[self.index][0]
        color = _accent(key, th["is_dark"])
        with QtGui.QPainter(self) as p:
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
            outline = color if self.selected else th["border"]
            if self.underMouse() and not self.selected:
                outline = _lerp_color(outline, color, .55)
            p.setPen(QtGui.QPen(QtGui.QColor(outline), 1.6 if self.selected else 1))
            p.setBrush(QtGui.QColor(th["card"]))
            p.drawRoundedRect(r, 14, 14)
            if self.large:
                # 同宽卡片共用点阵，一次画完所有点。
                center = r.center() + QtCore.QPointF(0, 3)
                p.save()
                p.translate(center)
                p.setPen(QtGui.QPen(_alpha(color, .24), 1.25))
                p.drawPoints(_dots(int(r.width() / 24)))
                p.scale(1, .55)
                _glow(p, 0, 12, min(148, r.width()*.54), color,
                      .32 if th["is_dark"] else .16)
                p.restore()
                if self.selected:
                    p.translate(r.right() - 24, 25)
                    p.setPen(QtCore.Qt.NoPen)
                    p.setBrush(QtGui.QColor(color))
                    p.drawEllipse(QtCore.QPointF(), 8, 8)
                    p.setPen(QtGui.QPen(QtGui.QColor(th["card"]), 1.7))
                    p.drawPolyline(_polygon([(-4, 0), (-1, 3), (4, -3)]))


class _TargetPicker(QtWidgets.QComboBox):
    """主题切换时使用文字同色的下拉箭头。"""

    def paintEvent(self, event):
        super().paintEvent(event)
        with QtGui.QPainter(self) as p:
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            p.translate(self.width() - 18, self.height() / 2)
            pen = QtGui.QPen(self.palette().buttonText(), 1.8)
            pen.setCapStyle(QtCore.Qt.RoundCap)
            pen.setJoinStyle(QtCore.Qt.RoundJoin)
            p.setPen(pen)
            p.drawPolyline(_polygon([(-4, -2), (0, 2), (4, -2)]))


class ScanDiffShowcase(QtWidgets.QWidget):
    """在放大预览和真实模组工具栏中切换，两个视图共享同一份动效状态。"""

    def __init__(self, theme=None, *, target="scan"):
        super().__init__()
        self._theme = dict(theme or DARK)
        self._scanning = self._paused = False
        self._speed = 1.0
        self._scan_elapsed = 0.0
        self._selected = 0
        self._phases = [1.1, .7, 1.7, 1.52, 1.25, .8, 1.4, .9]
        self._remaining = [0.] * len(VARIANTS)
        self._target = target
        self._kept = {}  # 仅底部工具栏保留其他按钮的方案，八行对比始终只突出当前目标。
        self._cards, self._previews, self._row_buttons = [], [], []
        self._panels, self._badges = [], []
        self._clock = QtCore.QTimer(self)
        self._clock.setTimerType(QtCore.Qt.PreciseTimer)
        self._clock.timeout.connect(self._tick)
        self._prec = _PrecGuard()
        self.destroyed.connect(lambda *_, guard=self._prec: guard.release())
        self.setObjectName("showcase")
        self.setFont(_font(13))
        self._build()
        self.set_target(self._target)
        self._apply_theme()
        self.resize(1176, 710)
        self._shortcuts = []
        for i in range(len(VARIANTS)):
            self._shortcut(str(i + 1), lambda index=i: self.select_variant(index))
        self._shortcut("Space", lambda: self.set_paused(not self._paused))
        self._shortcut("S", self._toggle_scanning)
        self._shortcut("T", self._toggle_theme)

    def _shortcut(self, key, action):
        shortcut = QtGui.QShortcut(QtGui.QKeySequence(key), self)
        shortcut.setAutoRepeat(False)
        shortcut.activated.connect(action)
        self._shortcuts.append(shortcut)

    @staticmethod
    def _control(text, slot, name="ctl"):
        btn = QtWidgets.QPushButton(text)
        btn.setObjectName(name)
        btn.setFont(_font(13, True))
        btn.setCursor(QtCore.Qt.PointingHandCursor)
        btn.setFixedHeight(36)
        btn.setIconSize(QtCore.QSize(17, 17))
        btn.clicked.connect(slot)
        return btn

    def _build(self):
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(26, 21, 26, 22)
        outer.setSpacing(15)
        header = QtWidgets.QHBoxLayout()
        header.setSpacing(10)
        logo = QtWidgets.QLabel()
        logo.setPixmap(_icon("logo", "#ffffff").pixmap(37, 37))
        header.addWidget(logo)
        header.addWidget(_label("按钮动效实验台", 23, True))
        header.addStretch()
        self._speeds = {}
        speeds = QtWidgets.QFrame()
        speeds.setObjectName("speeds")
        group = QtWidgets.QHBoxLayout(speeds)
        group.setContentsMargins(3, 3, 3, 3)
        group.setSpacing(1)
        for rate in (.5, 1, 2):
            b = self._control(f"{rate}×", lambda _, r=rate: self.set_speed(r), "rate")
            b.setFixedSize(48, 30)
            b.setCheckable(True)
            b.setChecked(rate == 1)
            group.addWidget(b)
            self._speeds[rate] = b
        header.addWidget(speeds)
        self._pause_btn = self._control("暂停", lambda: self.set_paused(not self._paused))
        self._pause_btn.setToolTip("空格键暂停或继续动效")
        header.addWidget(self._pause_btn)
        self._theme_btn = self._control("", self._toggle_theme)
        self._theme_btn.setToolTip("按 T 切换深浅主题")
        header.addWidget(self._theme_btn)
        outer.addLayout(header)

        nav = QtWidgets.QHBoxLayout()
        nav.setSpacing(12)
        self._tabs = []
        for index, title in enumerate(("放大预览", "工具栏对比")):
            tab = self._control(title, lambda _, i=index: self.set_view(i), "tab")
            tab.setCheckable(True)
            nav.addWidget(tab)
            self._tabs.append(tab)
        nav.addStretch()
        self._hint = _label("点击工具栏换按钮，按 1–8 切换特效", 12, muted=True)
        self._hint.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        self._hint.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        nav.addWidget(self._hint, 2)
        nav.addSpacing(6)
        nav.addWidget(_label("应用到", 13, True))
        self._target_picker = _TargetPicker()
        self._target_picker.setAccessibleName("特效应用到")
        self._target_picker.setFont(_font(13, True))
        self._target_picker.setFixedSize(123, 36)
        self._target_picker.setCursor(QtCore.Qt.PointingHandCursor)
        for target, spec in TARGETS.items():
            self._target_picker.addItem(spec.label, target)
        self._target_picker.currentIndexChanged.connect(
            lambda _: self.set_target(self._target_picker.currentData()))
        nav.addWidget(self._target_picker)
        self._scan_toggle = self._control("全部演示", self._toggle_scanning, "scan")
        self._scan_toggle.setCheckable(True)
        self._scan_toggle.setToolTip("按 S 同时演示所有特效的运行状态，不执行实际操作")
        nav.addWidget(self._scan_toggle)
        outer.addLayout(nav)

        self._pages = QtWidgets.QStackedWidget()
        outer.addWidget(self._pages, 1)
        self._gallery, gallery = self._page(14)
        self._grid = QtWidgets.QGridLayout()
        self._grid.setSpacing(14)
        gallery.addLayout(self._grid, 1)
        _, comparison = self._page(8)
        for i, (key, title, desc) in enumerate(VARIANTS):
            card = _VariantPanel(i, True)
            self._cards.append(card)
            self._panels.append(card)
            card.chosen.connect(self.select_variant)
            box = QtWidgets.QVBoxLayout(card)
            box.setContentsMargins(17, 14, 17, 16)
            box.setSpacing(6)
            heading = QtWidgets.QHBoxLayout()
            heading.setSpacing(9)
            heading.addWidget(self._badge(i))
            heading.addWidget(_label(title, 15, True))
            heading.addStretch()
            box.addLayout(heading)
            box.addStretch()
            b = _EffectButton(self._target, self._theme, large=True)
            b.set_effect(key)
            b.setToolTip("点击模拟运行 2 秒")
            b.clicked.connect(lambda _, idx=i: self._pulse_one(idx))
            self._previews.append(b)
            box.addWidget(b, 0, QtCore.Qt.AlignHCenter)
            box.addStretch()
            caption = _label(desc, 12, muted=True)
            caption.setAlignment(QtCore.Qt.AlignCenter)
            box.addWidget(caption)
            self._grid.addWidget(card, i // 4, i % 4)

            row = _VariantPanel(i, False)
            row.chosen.connect(self.select_variant)
            self._panels.append(row)
            bar = QtWidgets.QHBoxLayout(row)
            bar.setContentsMargins(18, 8, 18, 8)
            bar.setSpacing(10)
            bar.addWidget(self._badge(i))
            bar.addWidget(_label(title, 14, True))
            bar.addStretch()
            self._row_buttons.append(self._toolbar(bar, i))
            bar.addStretch()
            comparison.addWidget(row, 1)

        live = QtWidgets.QFrame()
        live.setObjectName("live")
        box = QtWidgets.QVBoxLayout(live)
        box.setContentsMargins(20, 13, 20, 16)
        box.setSpacing(10)
        info = QtWidgets.QHBoxLayout()
        info.addWidget(_label("模组清单工具栏", 14, True))
        self._selection = _label("", 13, True)
        info.addSpacing(7)
        info.addWidget(self._selection)
        info.addStretch()
        self._keep = QtWidgets.QCheckBox("保留其他特效")
        self._keep.setFont(_font(12))
        self._keep.setCursor(QtCore.Qt.PointingHandCursor)
        self._keep.setToolTip("切换按钮时保留底部工具栏的已有特效，取消勾选只保留当前按钮")
        self._keep.toggled.connect(self._toggle_keep)
        info.addWidget(self._keep)
        info.addSpacing(14)
        info.addWidget(_label("仅预览，不操作模组", 12, muted=True))
        box.addLayout(info)
        bar = QtWidgets.QHBoxLayout()
        bar.addStretch()
        self._live_buttons = self._toolbar(bar, None)
        bar.addStretch()
        box.addLayout(bar)
        gallery.addWidget(live)
        self._columns = 4
        self._gallery.viewport().installEventFilter(self)

    def _page(self, spacing):
        area = QtWidgets.QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QtWidgets.QFrame.NoFrame)
        body = QtWidgets.QWidget()
        area.setWidget(body)
        layout = QtWidgets.QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(spacing)
        self._pages.addWidget(area)
        return area, layout

    def _badge(self, index):
        badge = _label(chr(65 + index), 13, True)
        badge.setFixedSize(24, 24)
        badge.setAlignment(QtCore.Qt.AlignCenter)
        self._badges.append((badge, index))
        return badge

    def _toolbar(self, layout, index):
        layout.setSpacing(9)
        buttons = {}
        for target in TARGETS:
            button = _EffectButton(target, self._theme)
            button.setToolTip("点击切换特效目标，再次点击模拟运行 2 秒")
            button.clicked.connect(lambda _, key=target: self._toolbar_clicked(key, index))
            layout.addWidget(button)
            buttons[target] = button
        return buttons

    def _toolbar_clicked(self, target, index):
        if target == self._target:
            self._pulse_one(self._selected if index is None else index)
        else:
            self.set_target(target, index)

    def _toggle_keep(self, enabled):
        if not enabled:
            for target in self._kept:
                self._live_buttons[target].set_effect(None)
            self._kept.clear()

    def set_target(self, target, index=None):
        """更换特效所在的列。点击对比行时采用该行的方案。"""
        spec = TARGETS[target]
        old = self._target
        if old != target:
            if self._keep.isChecked():
                self._kept[old] = self._selected
            else:
                self._live_buttons[old].set_effect(None)
            for bar in self._row_buttons:
                bar[old].set_effect(None)
            # 单次操作属于旧按钮，全局演示和纹理时钟则不受切换影响。
            self._remaining = [0.] * len(VARIANTS)
        previous = self._kept.pop(target, self._selected)
        self._target = target
        self._current = self._live_buttons[target]
        self._rows = [bar[target] for bar in self._row_buttons]
        for preview, button in zip(self._previews, self._rows):
            preview.set_target(target)
            button.set_effect(preview._variant)
        with QtCore.QSignalBlocker(self._target_picker):
            self._target_picker.setCurrentIndex(self._target_picker.findData(target))
        self.setWindowTitle("按钮动效实验台 · " + spec.label)
        self.select_variant(previous if index is None else index, reveal=False)

    def eventFilter(self, obj, event):
        if event.type() == QtCore.QEvent.Resize and obj is self._gallery.viewport():
            columns = 4 if event.size().width() >= 960 else 2
            if columns != self._columns:
                self._columns = columns
                for i, card in enumerate(self._cards):
                    self._grid.addWidget(card, i // columns, i % columns)
        return super().eventFilter(obj, event)

    def resizeEvent(self, event):
        self._hint.setVisible(event.size().width() >= 880)
        super().resizeEvent(event)

    def set_view(self, index):
        changed = self._pages.currentIndex() != index
        self._pages.setCurrentIndex(index)
        for i, tab in enumerate(self._tabs):
            tab.setChecked(i == index)
            color = self._theme["accent" if i == index else "muted"]
            tab.setIcon(_icon(("grid", "rows")[i], color))
        if changed:
            self._reveal_selected()

    def _reveal_selected(self):
        area = self._pages.currentWidget()
        panel = (self._cards[self._selected] if area is self._gallery
                 else self._rows[self._selected].parentWidget())
        area.ensureWidgetVisible(panel, 5, 10)

    def select_variant(self, index, *, reveal=True):
        key, title, _ = VARIANTS[index]
        self._selected = index
        self._current.set_effect(key)
        self._selection.setText(f"{TARGETS[self._target].label}  ·  {chr(65+index)} {title}")
        self._selection.setStyleSheet("color: " + _accent(key, self._theme["is_dark"]))
        for panel in self._panels:
            panel.selected = panel.index == index
            panel.update()
        self._sync_buttons()
        if reveal:
            self._reveal_selected()

    def _pulse_one(self, index):
        if not self._scanning:
            self._remaining[index] = 2.0
        if index == self._selected:
            self._sync_buttons()
        else:
            self.select_variant(index)

    def _toggle_scanning(self):
        self._scanning = not self._scanning
        self._scan_elapsed = 0.0
        self._remaining = [0.] * len(VARIANTS)
        self._scan_toggle.setChecked(self._scanning)
        self._scan_toggle.setText("停止演示" if self._scanning else "全部演示")
        self._sync_buttons()

    def _sync_buttons(self):
        for i, (large, small) in enumerate(zip(self._previews, self._rows)):
            buttons = (large, small, self._current) if i == self._selected else (large, small)
            progress = self._scan_elapsed / 2 if self._scanning else 1 - self._remaining[i] / 2
            for b in buttons:
                b._phase = self._phases[i]
                b._progress = progress
                b.set_scanning(self._scanning or self._remaining[i] > 0)
                if b.isVisible():
                    b.update()
        for target, index in self._kept.items():
            button = self._live_buttons[target]
            button._phase = self._phases[index]
            button._progress = self._scan_elapsed / 2
            button.set_scanning(self._scanning)
            if button.isVisible():
                button.update()

    def _advance(self, seconds):
        dt = seconds * self._speed
        if self._scanning:
            self._scan_elapsed = (self._scan_elapsed + dt) % 2
        for i, remaining in enumerate(self._remaining):
            # 积分忙态额外速度，切换时未走完的光带继续沿原方向运动。
            fast = dt if self._scanning else min(dt, remaining)
            self._phases[i] += dt + 1.2 * fast
            self._remaining[i] = max(0.0, remaining - dt)
        self._sync_buttons()

    def _tick(self):
        now = time.perf_counter()
        self._advance(_clamp(now - self._last_t, 0, .1))
        self._last_t = now

    def set_speed(self, speed):
        if speed not in self._speeds:
            raise ValueError("播放速度应为 0.5、1 或 2")
        self._speed = speed
        for rate, button in self._speeds.items():
            button.setChecked(rate == speed)

    def set_paused(self, paused):
        self._paused = bool(paused)
        self._pause_btn.setText("继续" if self._paused else "暂停")
        self._pause_btn.setIcon(_icon("play" if self._paused else "pause", self._theme["fg"]))
        self._sync_clock()

    def _sync_clock(self):
        if self.isVisible() and not self.isMinimized() and not self._paused:
            if not self._clock.isActive():
                self._prec.acquire()
                self._last_t = time.perf_counter()
                self._clock.start(_frame_ms(self))
        else:
            self._clock.stop()
            self._prec.release()

    def showEvent(self, event):
        super().showEvent(event)
        self._reveal_selected()
        self._sync_clock()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._clock.stop()
        self._prec.release()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.WindowStateChange:
            self._sync_clock()

    def _toggle_theme(self):
        self._theme = dict(LIGHT if self._theme["is_dark"] else DARK)
        self._apply_theme()

    def _apply_theme(self):
        th = self._theme
        dark = th["is_dark"]
        self.setStyleSheet("""
            QWidget#showcase { background: %(bg)s; }
            QLabel, QCheckBox { color: %(fg)s; background: transparent; }
            QCheckBox { spacing: 6px; }
            QCheckBox:checked { color: %(accent)s; }
            QCheckBox::indicator { width: 14px; height: 14px; }
            QCheckBox::indicator:unchecked { border: 1px solid %(muted)s; border-radius: 4px; }
            QComboBox { color: %(accent)s; background: %(active)s; border-radius: 8px;
                border: 1px solid %(border)s; padding: 0 10px; }
            QComboBox:focus, QComboBox:hover { border-color: %(accent)s; }
            QComboBox::drop-down { width: 28px; border: none; }
            QComboBox::down-arrow { image: none; }
            QComboBox QAbstractItemView { color: %(fg)s; background: %(card)s;
                border: 1px solid %(border)s; outline: none; selection-color: %(accent)s;
                selection-background-color: %(active)s; }
            QComboBox QAbstractItemView::item { padding: 7px; }
            QLabel#muted { color: %(muted)s; }
            QScrollArea, QScrollArea > QWidget, QScrollArea > QWidget > QWidget {
                background: transparent; border: none; }
            QFrame#live, QFrame#speeds { background: %(card)s; border: 1px solid %(border)s;
                border-radius: 10px; }
            QFrame#live { border-radius: 14px; }
            QPushButton#ctl, QPushButton#scan { background: %(card)s; color: %(fg)s;
                border: 1px solid %(border)s; border-radius: 9px; padding: 0 14px; }
            QPushButton#tab, QPushButton#rate { color: %(muted)s; background: transparent;
                border: none; border-radius: 7px; padding: 0 8px; }
            QPushButton#rate { padding: 0; }
            QPushButton#ctl:hover, QPushButton#rate:hover, QPushButton#tab:hover { background: %(hover)s; }
            QPushButton#ctl:pressed, QPushButton#rate:checked, QPushButton#tab:checked {
                color: %(accent)s; background: %(active)s; }
            QPushButton#scan { color: %(button)s; background: %(accent)s; border: none; }
            QPushButton#scan:hover { border: 1px solid %(fg)s; }
            QScrollBar { background: transparent; border: none; width: 10px; height: 10px; }
            QScrollBar::handle { background: %(border)s; border-radius: 4px; min-height: 32px; }
            QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
            QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
        """ % th)
        for b in self.findChildren(GradientButton):
            b.set_theme(th)
            b.set_corner_bg("transparent")
        for panel in self._panels:
            panel.theme = th
        for badge, i in self._badges:
            ink = _accent(VARIANTS[i][0], dark)
            bg = _lerp_color(th["card"], ink, .145 if dark else .1).name()
            badge.setStyleSheet(f"color:{ink};background:{bg};border-radius:7px;")
        self._theme_btn.setText("浅色" if dark else "深色")
        self._theme_btn.setIcon(_icon("sun" if dark else "moon", th["fg"]))
        self._scan_toggle.setIcon(_icon("scan", th["button"]))
        self.set_paused(self._paused)
        self.set_view(self._pages.currentIndex())
        self.select_variant(self._selected, reveal=False)


def _load_preview_fonts():
    # Windows 的 offscreen 平台没有系统字体库，截图时显式加载中文和符号。
    if sys.platform == "win32" and QtGui.QGuiApplication.platformName() == "offscreen":
        fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
        for name in ("msyh.ttc", "msyhbd.ttc", "seguiemj.ttf", "seguisym.ttf"):
            QtGui.QFontDatabase.addApplicationFont(str(fonts / name))


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    parser = argparse.ArgumentParser(description="工具栏按钮动效实验台")
    parser.add_argument("--light", action="store_true", help="使用浅色主题")
    parser.add_argument("--shot", nargs="?", const="scan_diff_fx.png", help="离屏保存预览图")
    parser.add_argument("--toolbars", action="store_true", help="直接打开工具栏对比")
    parser.add_argument("--target", choices=TARGETS, default="scan", help="选择特效所在的工具栏按钮")
    parser.add_argument("--variant", type=str.upper, choices=list("ABCDEFGH"), default="A")
    options = parser.parse_args(argv[1:])
    if options.shot and QtWidgets.QApplication.instance() is None:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(argv[:1])
    _load_preview_fonts()
    win = ScanDiffShowcase(LIGHT if options.light else DARK, target=options.target)
    win.set_view(int(options.toolbars))
    win.select_variant(ord(options.variant) - ord("A"))
    if options.shot:
        win.set_paused(True)
        win.show()
        app.processEvents()
        ok = win.grab().save(options.shot)
        win.close()
        if not ok:
            parser.error(f"无法保存预览图 {options.shot}")
        print("saved", options.shot)
        return 0
    available = win.screen().availableGeometry().size() - QtCore.QSize(32, 64)
    win.resize(win.size().boundedTo(available))
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
