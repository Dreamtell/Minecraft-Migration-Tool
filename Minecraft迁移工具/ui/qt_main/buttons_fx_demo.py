# ui/qt_main/buttons_fx_demo.py
"""工具栏按钮动效实验台（GPT 区 + Gemini 区 + DeepSeek 区 + Claude 区）。仅模拟操作，不读取模组或写入用户配置。

    python -m ui.qt_main.buttons_fx_demo
    python -m ui.qt_main.buttons_fx_demo --light --variant I --target add
    python -m ui.qt_main.buttons_fx_demo --zone gemini --shot gemini_fx.png
    python -m ui.qt_main.buttons_fx_demo --zone deepseek --shot deepseek_fx.png
    python -m ui.qt_main.buttons_fx_demo --zone claude --shot claude_fx.png
    python -m ui.qt_main.buttons_fx_demo --toolbars --shot toolbar.png

在“应用到”或工具栏中选按钮，数字键 1–8 选 GPT 区方案，Ctrl+1–8 选 Gemini 区方案，
Alt+1–8 选 DeepSeek 区方案，Ctrl+Alt+1–8 选 Claude 区方案。勾选“保留其他特效”可在底部工具栏组合多个方案。
点击当前特效按钮模拟 2 秒操作，持续时间跟随播放速度。空格暂停或继续，
T 切换主题，S 切换全部演示。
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
from ui.qt_main.smooth import SmoothScrollArea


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

GPT_VARIANTS = (
    ("scanner", "雷达扫描", "青色光束依次点亮差异标记"),
    ("prism", "双色棱镜", "左右移动鼠标，拖动双色分界"),
    ("aurora", "星幕极光", "极光缓慢交叠，亮线沿边缘巡游"),
    ("holo", "全息附魔", "斜纹上自动扫过一道虹彩"),
    ("ember", "熔金余烬", "火星从炽热的金色边缘升起"),
    ("circuit", "脉冲电路", "蓝色脉冲沿两侧线路汇入节点"),
    ("crystal", "紫晶折光", "晶面依次折射，棱角闪烁星芒"),
    ("forest", "林间萤火", "萤火在层叠的松林间浮动"),
)

GEMINI_VARIANTS = (
    ("portal", "虚空星门", "紫晶漩涡流转，末影方粒向心汇聚"),
    ("sakura", "绯樱吹雪", "暖月照拂枝影，樱瓣随微风飘落"),
    ("ocean", "深海微澜", "水下焦散摇曳，海浪与微泡轻浮"),
    ("solar", "日冕耀斑", "鎏金日珥舒展，流光掠过炽金表面"),
    ("redstone", "红石充能", "充能脉冲沿红石总线激荡并溅起火花"),
    ("glacier", "极地冰棱", "六角霜晶在边角折射，冰尘轻舞"),
    ("starfall", "银河流星", "深空星云微闪，流星拖尾划过天际"),
    ("neon_wave", "霓虹声浪", "双色谐波随光标共振，律动起伏"),
)

DEEPSEEK_VARIANTS = (
    ("whale", "蓝鲸回响", "深海鲸尾轻摆，声呐环与气泡回荡"),
    ("beacon", "星辉信标", "信标光柱升腾，菱形光环缓缓旋转"),
    ("dripstone", "幽蓝溶洞", "钟乳石垂下，水珠滴落漾起微光"),
    ("bamboo", "翠竹清风", "翠竹随风轻摇，竹叶与气流滑过"),
    ("compass", "回声罗盘", "左右移动鼠标，罗盘指针实时摆动"),
    ("quantum", "量子脉冲", "原子轨道旋转，电子跃迁闪烁"),
    ("lantern", "海晶灯笼", "灯笼轻晃，暖青海晶辉光摇曳"),
    ("dewdrop", "晨露微光", "草叶挂露，晨光折射出淡彩虹"),
)

CLAUDE_VARIANTS = (
    ("sunburst", "暖阳星芒", "珊瑚星芒缓缓旋展，暖金粒子随身明灭"),
    ("contour", "陶土等高线", "赭红等高线层叠流动，光点沿脊线游走"),
    ("sundial", "日晷投影", "左右移动鼠标，太阳与晷针投影随光标移动"),
    ("honeycomb", "蜂巢琥珀", "琥珀六角格逐格点亮，暖光沿蜂巢漫游"),
    ("weave", "暖线织锦", "经纬暖线交错编织，金梭梭影来回穿梭"),
    ("inkflow", "墨韵流线", "奶白与暖金丝绸光带在深陶底上蜿蜒"),
    ("citrus", "柑橘光环", "两侧柑橘切片旋转，果汁涟漪轻漾"),
    ("dawn", "晨曦云海", "层云托起朝阳，暖霞沿天际缓缓铺展"),
)

VARIANTS = GPT_VARIANTS + GEMINI_VARIANTS + DEEPSEEK_VARIANTS + CLAUDE_VARIANTS


class _Zone(NamedTuple):
    key: str
    title: str
    subtitle: str
    shortcut_hint: str
    start: int
    end: int
    accent_dark: str
    accent_light: str


ZONES = (
    _Zone("gpt", "GPT 区", "原版 8 款动效方案（A–H）", "快捷键 1–8",
          0, len(GPT_VARIANTS), "#55e2ca", "#067a71"),
    _Zone("gemini", "Gemini 区", "Gemini 扩展 8 款动效方案（I–P）", "快捷键 Ctrl+1–8",
          len(GPT_VARIANTS), len(GPT_VARIANTS) + len(GEMINI_VARIANTS), "#8ea8ff", "#4f46e5"),
    _Zone("deepseek", "DeepSeek 区", "DeepSeek 扩展 8 款动效方案（Q–X）", "快捷键 Alt+1–8",
          len(GPT_VARIANTS) + len(GEMINI_VARIANTS),
          len(GPT_VARIANTS) + len(GEMINI_VARIANTS) + len(DEEPSEEK_VARIANTS), "#6f9bff", "#2a52cc"),
    _Zone("claude", "Claude 区", "Claude 扩展 8 款动效方案（Y–Z、AA–AF）", "快捷键 Ctrl+Alt+1–8",
          len(GPT_VARIANTS) + len(GEMINI_VARIANTS) + len(DEEPSEEK_VARIANTS), len(VARIANTS),
          "#ff9c78", "#b4532e"),
)


def _zone_of(index: int) -> _Zone:
    for zone in ZONES:
        if zone.start <= index < zone.end:
            return zone
    return ZONES[0]


def _variant_code(index: int) -> str:
    """方案编号统一为纯大写字母：A–Z，之后按 AA、AB… 继续，避免出现非字母字符。"""
    if index < 0:
        raise ValueError("方案编号不能为负")
    letters = []
    number = int(index)
    while True:
        letters.append(chr(ord("A") + number % 26))
        number = number // 26 - 1
        if number < 0:
            break
    return "".join(reversed(letters))


def _variant_index(code: str) -> int:
    """把 _variant_code 生成的纯字母编号还原为 0 起始的索引。"""
    text = str(code).strip().upper()
    if not text or any(ch < "A" or ch > "Z" for ch in text):
        raise ValueError(f"无效的方案编号：{code!r}")
    number = 0
    for ch in text:
        number = number * 26 + (ord(ch) - ord("A") + 1)
    return number - 1


# 预览卡的环境光、方案编号、选中描边共用同一组色相。
_ACCENTS = {
    "scanner": ("#55e2ca", "#007d70"), "prism": ("#92aaff", "#405aca"),
    "aurora": ("#77d2ff", "#036d99"), "holo": ("#c7abff", "#7352bd"),
    "ember": ("#ffae62", "#a14a13"), "circuit": ("#67bcff", "#1464be"),
    "crystal": ("#f59bed", "#a13799"), "forest": ("#a3dc76", "#41762b"),
    # Gemini 区 8 款色相
    "portal": ("#d08cff", "#7b2cbf"), "sakura": ("#ff9ec6", "#c2316a"),
    "ocean": ("#4ce3ff", "#0077a8"), "solar": ("#ffd25a", "#b06d00"),
    "redstone": ("#ff6b7a", "#c81e3a"), "glacier": ("#9be4ff", "#1f72a3"),
    "starfall": ("#8ea8ff", "#3955b8"), "neon_wave": ("#ff79c6", "#b8256a"),
    # DeepSeek 区 8 款色相
    "whale": ("#7aa8ff", "#2456c9"), "beacon": ("#ffe08a", "#a66a00"),
    "dripstone": ("#6fe3ff", "#087a99"), "bamboo": ("#8fe388", "#2f7d32"),
    "compass": ("#ffd166", "#9a6500"), "quantum": ("#b49bff", "#6d3fd1"),
    "lantern": ("#5eead4", "#0f766e"), "dewdrop": ("#a8f0d8", "#1b7a67"),
    # Claude 区 8 款色相（暖陶、珊瑚与琥珀）
    "sunburst": ("#ffb38a", "#b3542c"), "contour": ("#ff9d76", "#a8452a"),
    "sundial": ("#ffb37a", "#b4532b"), "honeycomb": ("#f6c877", "#9a6416"),
    "weave": ("#ffcf9b", "#a05a28"), "inkflow": ("#ffe0b0", "#9c5f2c"),
    "citrus": ("#ffc078", "#ad5615"), "dawn": ("#ffab8a", "#ad4d3c"),
}

# 跟随鼠标水平位置实时重绘的方案（prism / neon_wave 为原有，compass 为 DeepSeek 区，sundial 为 Claude 区）。
_MOUSE_INTERACTIVE = frozenset(("prism", "neon_wave", "compass", "sundial"))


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


# ---------------- Gemini 区 8 款纹理（同样使用 212 × 56 归一化坐标系） ----------------
def _portal(p, t):
    # 虚空星门：双侧旋涡能量弧 + 向心汇聚的末影像素方粒
    for side in range(2):
        cx = 22.0 if side == 0 else 190.0
        cy = 28.0 + 4.0 * math.sin(t * 1.3 + side * 2.1)
        _glow(p, cx, cy, 56, "#a855f7", 0.56)
        _glow(p, cx, cy, 24, "#f0abfc", 0.42)
        for ring in range(3):
            r = 11.0 + ring * 10.0 + 2.5 * math.sin(t * 2.0 + ring + side)
            start = (t * (95.0 - ring * 18.0) * (1 if side == 0 else -1) + ring * 110.0) % 360.0
            pen = QtGui.QPen(_alpha("#e879f9" if ring % 2 == 0 else "#c084fc", 0.52 - ring * 0.11), 1.45)
            pen.setCapStyle(QtCore.Qt.RoundCap)
            p.setPen(pen)
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawArc(QtCore.QRectF(cx - r, cy - r * 0.72, 2 * r, 2 * r * 0.72),
                      int(start * 16), int(155 * 16))
    wave = [(x, 28 + 11 * math.sin(x * 0.045 - t * 2.2) + 4 * math.cos(x * 0.09 + t * 1.5))
            for x in range(0, 216, 6)]
    p.setPen(QtGui.QPen(_alpha("#d8b4fe", 0.34), 1.3))
    p.drawPolyline(_polygon(wave))
    p.setPen(QtCore.Qt.NoPen)
    for i in range(26):
        age = (i * 0.381 + t * (0.28 + 0.05 * (i % 4))) % 1.0
        target_x = 18.0 if i % 2 == 0 else 194.0
        start_x = 106.0 + ((i * 53) % 150 - 75)
        x = start_x + (target_x - start_x) * (age ** 1.25)
        y = 7.0 + (i * 31 % 42) + 5.0 * math.sin(t * 2.4 + i) * (1.0 - age * 0.5)
        k = math.sin(age * math.pi) ** 0.7
        if 56 < x < 156 and 14 < y < 42:
            k *= 0.28
        sz = 1.6 + (i % 3) * 0.85
        _glow(p, x, y, 5.5, "#d946ef", 0.55 * k)
        p.fillRect(QtCore.QRectF(x - sz * 0.5, y - sz * 0.5, sz, sz),
                   _alpha("#fae8ff" if i % 3 == 0 else "#c084fc", 0.92 * k))


def _sakura(p, t):
    # 绯樱吹雪：暖月光晕 + 左右低垂花枝 + 旋转飘落的绯樱花瓣
    _glow(p, 178, 15, 48, "#ffd6e7", 0.44)
    p.setBrush(_alpha("#fff1f7", 0.82))
    p.drawEllipse(QtCore.QPointF(178, 14), 6.2, 6.2)
    p.setPen(QtGui.QPen(_alpha("#4a1936", 0.72), 2.1, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
    p.drawPolyline(_polygon([(-4, 8), (18, 13), (38, 10), (54, 15)]))
    p.drawPolyline(_polygon([(216, 48), (192, 43), (170, 46), (156, 42)]))
    p.setPen(QtCore.Qt.NoPen)
    for bx, by, r in ((14, 12, 5.0), (26, 9, 4.2), (42, 12, 3.8), (184, 44, 4.6), (198, 41, 5.2)):
        pulse = 0.82 + 0.18 * math.sin(t * 2.1 + bx)
        _glow(p, bx, by, r * 2.1, "#ff85b3", 0.42 * pulse)
        p.setBrush(_alpha("#ffc2dc", 0.76 * pulse))
        p.drawEllipse(QtCore.QPointF(bx, by), r, r * 0.82)
    for i in range(22):
        age = (i * 0.47 + t * (0.20 + 0.045 * (i % 4))) % 1.0
        x = (224.0 - age * 240.0 + (i * 37 % 212)) % 232.0 - 10.0
        y = -6.0 + age * 68.0 + 4.5 * math.sin(t * 2.6 + i * 1.3)
        k = math.sin(age * math.pi) ** 0.55
        if 54 < x < 158 and 15 < y < 41:
            k *= 0.34
        angle = (t * 95.0 * (1 if i % 2 else -1) + i * 47.0) % 360.0
        p.save()
        p.translate(x, y)
        p.rotate(angle)
        p.setBrush(_alpha("#ffe4f0" if i % 3 == 0 else "#ff94be", 0.92 * k))
        petal = QtGui.QPainterPath()
        petal.moveTo(0, -3.2)
        petal.quadTo(2.7, -0.6, 0, 3.2)
        petal.quadTo(-2.7, -0.6, 0, -3.2)
        p.drawPath(petal)
        p.restore()


def _ocean(p, t):
    # 深海微澜：水下日光焦散射线 + 三层海浪 + 轻盈上升微泡
    for i in range(5):
        rx = 18.0 + i * 46.0 + 14.0 * math.sin(t * 0.9 + i * 1.4)
        alpha = 0.14 + 0.10 * (0.5 + 0.5 * math.sin(t * 1.8 + i * 2.1))
        beam = _polygon([(rx - 7, -2), (rx + 7, -2), (rx + 25, 58), (rx + 5, 58)])
        g = QtGui.QLinearGradient(rx, 0, rx + 14, 56)
        g.setColorAt(0.0, _alpha("#9ef8ff", alpha * 1.6))
        g.setColorAt(1.0, _alpha("#38bdf8", 0.0))
        p.setBrush(g)
        p.drawPolygon(beam)
    for layer, (base_y, amp, freq, spd, col) in enumerate((
        (36, 3.6, 0.055, 1.8, "#0d7aa3"),
        (43, 3.1, 0.075, -2.3, "#095c84"),
        (49, 2.4, 0.105, 2.9, "#064063"),
    )):
        pts = [(x, base_y + amp * math.sin(x * freq + t * spd + layer * 1.6))
               for x in range(0, 218, 5)]
        p.setBrush(_alpha(col, 0.68))
        p.drawPolygon(_polygon(pts + [(218, 58), (0, 58)]))
        p.setPen(QtGui.QPen(_alpha("#a5f3fc", 0.34 - layer * 0.07), 1.0))
        p.drawPolyline(_polygon(pts))
        p.setPen(QtCore.Qt.NoPen)
    for i in range(18):
        age = (i * 0.53 + t * (0.24 + 0.05 * (i % 4))) % 1.0
        x = (i * 67 % 204) + 4 + 4.5 * math.sin(t * 2.8 + i * 1.7)
        y = 58.0 - age * 62.0
        k = math.sin(age * math.pi) ** 0.6
        if 54 < x < 158 and 14 < y < 42:
            k *= 0.35
        r = 1.3 + (i % 3) * 0.85
        p.setPen(QtGui.QPen(_alpha("#cffafe", 0.78 * k), 0.9))
        p.setBrush(_alpha("#67e8f9", 0.22 * k))
        p.drawEllipse(QtCore.QPointF(x, y), r, r)
    p.setPen(QtCore.Qt.NoPen)


def _solar(p, t):
    # 日冕耀斑：右侧灼热日冕弧 + 缓慢舒展的鎏金光浪 + 细密日冕金尘
    sx, sy = 192.0, 28.0
    _glow(p, sx, sy, 86, "#ffb703", 0.62)
    _glow(p, sx, sy, 42, "#fff3b0", 0.55)
    for i in range(10):
        ang = t * 0.45 + i * (math.pi / 5.0)
        r1 = 14.0
        r2 = 44.0 + 18.0 * (0.5 + 0.5 * math.sin(t * 2.3 + i * 1.9))
        pen = QtGui.QPen(_alpha("#ffe066", 0.26), 2.0, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap)
        p.setPen(pen)
        p.drawLine(QtCore.QPointF(sx + r1 * math.cos(ang), sy + r1 * math.sin(ang)),
                   QtCore.QPointF(sx + r2 * math.cos(ang), sy + r2 * math.sin(ang)))
    p.setPen(QtCore.Qt.NoPen)
    sweep_x = -40.0 + ((t * 0.36) % 1.0) * 300.0
    sg = QtGui.QLinearGradient(sweep_x - 36, 0, sweep_x + 36, 56)
    sg.setColorAt(0.0, _alpha("#fff3b0", 0.0))
    sg.setColorAt(0.5, _alpha("#fff8d6", 0.36))
    sg.setColorAt(1.0, _alpha("#ffb703", 0.0))
    p.setBrush(sg)
    p.drawPolygon(_polygon([(sweep_x - 24, -2), (sweep_x + 26, -2),
                            (sweep_x + 4, 58), (sweep_x - 46, 58)]))
    for i in range(20):
        age = (i * 0.41 + t * (0.30 + 0.06 * (i % 3))) % 1.0
        x = 212.0 - age * 218.0
        y = 28.0 + ((i * 29) % 44 - 22) * (0.45 + 0.65 * age) + 5.0 * math.sin(t * 3.0 + i)
        k = math.sin(age * math.pi) ** 0.7
        if 56 < x < 156 and 14 < y < 42:
            k *= 0.28
        _glow(p, x, y, 5.5, "#f59e0b", 0.65 * k)
        p.setBrush(_alpha("#fef08a", 0.9 * k))
        p.drawEllipse(QtCore.QPointF(x, y), 1.3 + (i % 3) * 0.35, 1.3 + (i % 3) * 0.35)


def _redstone(p, t):
    # 红石充能：MC 红石粉总线 + 高频信号脉冲 + 节点中继器灯 + 红石火星
    traces = (
        [(0, 9), (32, 9), (42, 19), (74, 19)],
        [(0, 47), (26, 47), (38, 37), (68, 37)],
        [(212, 11), (178, 11), (168, 21), (138, 21)],
        [(212, 46), (184, 46), (172, 36), (144, 36)],
        [(16, 28), (52, 28)],
        [(196, 28), (160, 28)],
    )
    for idx, pts in enumerate(traces):
        poly = _polygon(pts)
        p.setPen(QtGui.QPen(_alpha("#ff4d5a", 0.45), 2.2, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawPolyline(poly)
        path = QtGui.QPainterPath()
        path.addPolygon(poly)
        u = (t * 0.72 + idx * 0.29) % 1.0
        pos = path.pointAtPercent(u)
        tail = path.pointAtPercent(max(0.0, u - 0.16))
        _glow(p, pos.x(), pos.y(), 11, "#ff2e43", 0.90)
        p.setPen(QtGui.QPen(QtGui.QColor("#ffd5d9"), 2.1, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
        p.drawLine(tail, pos)
        end = poly.last()
        lit = 0.30 + 0.70 * (u ** 4)
        _glow(p, end.x(), end.y(), 8, "#ff3b4f", 0.72 * lit)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(_alpha("#ffccd2", lit))
        p.drawRect(QtCore.QRectF(end.x() - 2.3, end.y() - 2.3, 4.6, 4.6))
    for i in range(18):
        age = (i * 0.37 + t * 0.55) % 1.0
        x = (10 + (i * 23 % 54)) if i % 2 == 0 else (148 + (i * 19 % 54))
        y = 48.0 - age * 40.0 + 3.0 * math.sin(t * 4.0 + i)
        k = math.sin(age * math.pi)
        _glow(p, x, y, 4.5, "#ff3b4f", 0.7 * k)
        p.fillRect(QtCore.QRectF(x - 1.1, y - 1.1, 2.2, 2.2), _alpha("#ffe4e6", k))


def _glacier(p, t):
    # 极地冰棱：冷冽冰川切面 + 旋转六角霜晶 + 漂浮冰尘
    ridges = (
        ([(0, 56), (18, 34), (42, 46), (62, 56)], "#7dd3fc", 0.28),
        ([(148, 56), (174, 38), (194, 24), (212, 44), (212, 56)], "#bae6fd", 0.30),
        ([(0, 0), (34, 0), (14, 22), (0, 14)], "#e0f2fe", 0.22),
    )
    for pts, col, a in ridges:
        p.setBrush(_alpha(col, a))
        p.drawPolygon(_polygon(pts))
    flakes = ((22, 16, 8.5, 0.5), (190, 40, 9.5, -0.45), (36, 44, 5.5, -0.7), (178, 13, 6.0, 0.65))
    for fx, fy, rad, spd in flakes:
        tw = 0.55 + 0.45 * math.sin(t * 2.0 + fx)
        _glow(p, fx, fy, rad * 1.9, "#7dd3fc", 0.42 * tw)
        p.save()
        p.translate(fx, fy)
        p.rotate(math.degrees(t * spd))
        pen = QtGui.QPen(_alpha("#e0f7ff", 0.78 * tw), 1.1, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap)
        p.setPen(pen)
        for _ in range(6):
            p.drawLine(QtCore.QPointF(0, 0), QtCore.QPointF(0, -rad))
            p.drawLine(QtCore.QPointF(0, -rad * 0.58), QtCore.QPointF(rad * 0.26, -rad * 0.80))
            p.drawLine(QtCore.QPointF(0, -rad * 0.58), QtCore.QPointF(-rad * 0.26, -rad * 0.80))
            p.rotate(60)
        p.restore()
    p.setPen(QtCore.Qt.NoPen)
    gx = -30.0 + ((t * 0.28) % 1.0) * 280.0
    gg = QtGui.QLinearGradient(gx - 28, 0, gx + 28, 56)
    gg.setColorAt(0.0, _alpha("#e0f2fe", 0.0))
    gg.setColorAt(0.5, _alpha("#ffffff", 0.30))
    gg.setColorAt(1.0, _alpha("#7dd3fc", 0.0))
    p.setBrush(gg)
    p.drawPolygon(_polygon([(gx - 18, -2), (gx + 18, -2), (gx - 2, 58), (gx - 38, 58)]))
    for i in range(18):
        age = (i * 0.43 + t * 0.22) % 1.0
        x = (i * 73 % 212) + 5 * math.sin(t * 1.9 + i)
        y = (age * 60.0) - 2.0
        k = math.sin(age * math.pi)
        if 54 < x < 158 and 14 < y < 42:
            k *= 0.30
        p.setBrush(_alpha("#f0f9ff", 0.85 * k))
        p.drawEllipse(QtCore.QPointF(x, y), 1.15, 1.15)


def _starfall(p, t):
    # 银河流星：倾斜银河星云带 + 闪烁星点 + 周期性划过天际的流星尾迹
    _glow(p, 56 + 18 * math.sin(t * 0.6), 16, 68, "#6366f1", 0.45)
    _glow(p, 158 + 18 * math.cos(t * 0.5), 40, 72, "#38bdf8", 0.40)
    for i in range(30):
        x = (i * 61 + 13) % 208 + 2
        y = (i * 29 + 7) % 50 + 3
        tw = 0.22 + 0.78 * (0.5 + 0.5 * math.sin(t * (2.2 + (i % 4) * 0.6) + i * 1.7)) ** 3
        if 56 < x < 156 and 16 < y < 40:
            tw *= 0.35
        r = 0.9 + (i % 3) * 0.45
        p.setBrush(_alpha("#ffffff" if i % 4 else "#c7d2fe", tw))
        p.drawEllipse(QtCore.QPointF(x, y), r, r)
    for ox, oy, spd, delay in ((46, -6, 0.42, 0.0), (144, -8, 0.38, 0.37), (206, -4, 0.48, 0.71)):
        u = (t * spd + delay) % 1.0
        if u < 0.48:
            k = u / 0.48
            hx = ox - k * 92.0
            hy = oy + k * 66.0
            tx, ty = hx + 28.0, hy - 20.0
            fade = math.sin(k * math.pi) ** 0.7
            mg = QtGui.QLinearGradient(tx, ty, hx, hy)
            mg.setColorAt(0.0, _alpha("#93c5fd", 0.0))
            mg.setColorAt(0.7, _alpha("#bfdbfe", 0.55 * fade))
            mg.setColorAt(1.0, _alpha("#ffffff", 0.95 * fade))
            pen = QtGui.QPen(QtGui.QBrush(mg), 1.8)
            pen.setCapStyle(QtCore.Qt.RoundCap)
            p.setPen(pen)
            p.drawLine(QtCore.QPointF(tx, ty), QtCore.QPointF(hx, hy))
            p.setPen(QtCore.Qt.NoPen)
            _glow(p, hx, hy, 7.5, "#bae6fd", 0.85 * fade)
            p.setBrush(_alpha("#ffffff", fade))
            p.drawEllipse(QtCore.QPointF(hx, hy), 1.6, 1.6)


# ---------------- DeepSeek 区 8 款纹理（同样使用 212 × 56 归一化坐标系） ----------------
def _whale(p, t):
    # 蓝鲸回响：深海蓝紫光晕 + 两侧摆动的鲸尾 + 扩散声呐环与上浮微泡
    _glow(p, 26, 27, 44, "#3b6cff", 0.50)
    _glow(p, 186, 30, 46, "#22d3ee", 0.42)
    for side, cx in enumerate((24.0, 188.0)):
        for ring in range(3):
            u = (t * (0.34 + side * 0.03) + ring * 0.33) % 1.0
            r = 8.0 + u * 26.0
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(_alpha("#60a5fa" if side == 0 else "#67e8f9", (1.0 - u) * 0.46), 1.1))
            p.drawArc(QtCore.QRectF(cx - r, 28.0 - r, 2 * r, 2 * r),
                      int((t * 40 + ring * 55 + side * 90) * 16), int(105 * 16))
    for side, cx in enumerate((34.0, 178.0)):
        sway = math.sin(t * 1.5 + side * 1.9) * 9.0
        p.save()
        p.translate(cx, 28.0 + 1.6 * math.sin(t * 1.1 + side))
        p.rotate(sway * (1 if side == 0 else -0.8))
        if side == 1:
            p.scale(-1, 1)
        path = QtGui.QPainterPath()
        path.moveTo(-2.5, 8.0)
        path.quadTo(-3.5, 1.0, -2.0, -2.0)
        path.quadTo(-8.0, -5.0, -15.0, -11.0)
        path.quadTo(-8.5, -9.5, -1.5, -6.0)
        path.quadTo(-1.0, -9.0, 0.0, -13.0)
        path.quadTo(1.0, -9.0, 1.5, -6.0)
        path.quadTo(8.5, -9.5, 15.0, -11.0)
        path.quadTo(8.0, -5.0, 2.0, -2.0)
        path.quadTo(3.5, 1.0, 2.5, 8.0)
        path.closeSubpath()
        wg = QtGui.QLinearGradient(0, -12, 0, 8)
        wg.setColorAt(0.0, _alpha("#a5d8ff", 0.92))
        wg.setColorAt(1.0, _alpha("#3b6cff", 0.88))
        p.setPen(QtGui.QPen(_alpha("#dbeafe", 0.55), 0.9))
        p.setBrush(wg)
        p.drawPath(path)
        p.restore()
    p.setPen(QtCore.Qt.NoPen)
    for i in range(16):
        age = (i * 0.43 + t * (0.26 + 0.05 * (i % 4))) % 1.0
        x = (i * 71 % 192) + 10.0 + 2.5 * math.sin(t * 1.8 + i)
        y = 55.0 - age * 58.0 + 2.0 * math.sin(t * 2.4 + i)
        k = math.sin(age * math.pi) ** 0.65
        if 48 < x < 164 and 13 < y < 43:
            k *= 0.30
        r = 1.1 + (i % 3) * 0.7
        _glow(p, x, y, 4.5, "#67e8f9", 0.45 * k)
        p.setBrush(_alpha("#dbeafe" if i % 2 else "#7dd3fc", 0.82 * k))
        p.drawEllipse(QtCore.QPointF(x, y), r, r)


def _beacon(p, t):
    # 星辉信标：Minecraft 信标底座与上升光柱 + 旋转菱形光环 + 金蓝星尘
    _glow(p, 26, 45, 34, "#38bdf8", 0.44)
    _glow(p, 186, 45, 34, "#38bdf8", 0.44)
    for side, cx in enumerate((26.0, 186.0)):
        pulse = 0.5 + 0.5 * math.sin(t * 1.6 + side * 1.4)
        ww = 10.0 + 3.0 * pulse
        beam = QtGui.QLinearGradient(cx, 56, cx, 0)
        beam.setColorAt(0.0, _alpha("#7dd3fc", 0.52 + 0.18 * pulse))
        beam.setColorAt(0.55, _alpha("#e0f2fe", 0.24 + 0.12 * pulse))
        beam.setColorAt(1.0, _alpha("#ffffff", 0.0))
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(beam)
        p.drawPolygon(_polygon([(cx - ww, 56), (cx + ww, 56),
                                (cx + ww * 0.45, 0), (cx - ww * 0.45, 0)]))
        p.setBrush(_alpha("#0b2545", 0.85))
        p.drawPolygon(_polygon([(cx - 15, 56), (cx + 15, 56), (cx + 9, 45), (cx - 9, 45)]))
        p.setPen(QtGui.QPen(_alpha("#ffe08a", 0.62 + 0.28 * pulse), 1.0))
        p.drawLine(QtCore.QPointF(cx - 15, 55), QtCore.QPointF(cx - 9, 45))
        p.drawLine(QtCore.QPointF(cx + 15, 55), QtCore.QPointF(cx + 9, 45))
        p.setPen(QtCore.Qt.NoPen)
        p.save()
        p.translate(cx, 26.0)
        p.rotate(t * 38.0 * (1 if side == 0 else -1))
        for k, (rad, col, a) in enumerate(((14.0, "#ffe08a", 0.72), (9.5, "#7dd3fc", 0.82))):
            p.save()
            p.rotate(45.0)
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(_alpha(col, a * (0.72 + 0.28 * math.sin(t * 2.3 + k))), 1.2))
            p.drawRoundedRect(QtCore.QRectF(-rad * 0.55, -rad * 0.55, rad * 1.1, rad * 1.1), 2.2, 2.2)
            p.restore()
        p.restore()
    p.setPen(QtCore.Qt.NoPen)
    for i in range(14):
        tw = (0.5 + 0.5 * math.sin(t * (2.0 + (i % 3) * 0.7) + i * 1.9)) ** 2
        x = (i * 61 % 204) + 4.0
        y = 6.0 + (i * 29 % 44)
        if 48 < x < 164 and 13 < y < 43:
            tw *= 0.30
        _glow(p, x, y, 5.0, "#ffe08a", 0.50 * tw)
        r = 1.2 + 0.6 * tw
        p.setPen(QtGui.QPen(_alpha("#fff7d6", 0.85 * tw), 1.0))
        p.drawLine(QtCore.QPointF(x - r, y), QtCore.QPointF(x + r, y))
        p.drawLine(QtCore.QPointF(x, y - r), QtCore.QPointF(x, y + r))
        p.setPen(QtCore.Qt.NoPen)


def _dripstone(p, t):
    # 幽蓝溶洞：两侧钟乳石与石笋剪影 + 滴落水珠与涟漪 + 幽蓝矿点微光
    _glow(p, 28, 30, 38, "#22d3ee", 0.40)
    _glow(p, 184, 28, 38, "#38bdf8", 0.36)
    for i, (x, length, width) in enumerate((
        (8, 20, 7), (20, 13, 5.5), (32, 25, 8), (45, 11, 4.5),
        (184, 15, 6.5), (197, 24, 8), (207, 12, 5),
    )):
        extra = 1.0 + 0.06 * math.sin(t * 1.3 + x)
        tip = 2 + length * extra
        p.setPen(QtGui.QPen(_alpha("#67e8f9", 0.40), 0.8))
        p.setBrush(_alpha("#0a2a42" if i % 2 == 0 else "#0e3b59", 0.94))
        p.drawPolygon(_polygon([(x - width, -2), (x + width, -2), (x + 1, tip)]))
    for x, height, width in ((6, 13, 6), (21, 18, 7), (38, 9, 5), (180, 10, 5), (194, 17, 7), (208, 12, 6)):
        p.setPen(QtGui.QPen(_alpha("#7dd3fc", 0.34), 0.8))
        p.setBrush(_alpha("#0b314d", 0.94))
        p.drawPolygon(_polygon([(x - width, 58), (x + width, 58), (x, 58 - height)]))
    p.setPen(QtCore.Qt.NoPen)
    for i in range(10):
        tw = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(t * 1.9 + i * 2.3)) ** 2
        x = (i * 47 % 176) + 8.0
        if 48 < x < 164:
            x = 12.0 if i % 2 == 0 else 199.0
        y = 8.0 + (i * 31 % 40)
        if 48 < x < 164 and 13 < y < 43:
            tw *= 0.35
        _glow(p, x, y, 6.5, "#22d3ee", 0.52 * tw)
        p.setBrush(_alpha("#cffafe", 0.85 * tw))
        p.drawEllipse(QtCore.QPointF(x, y), 1.0, 1.0)
    for i, (x, top, bottom) in enumerate(((20.0, 16.0, 48.0), (197.0, 25.0, 48.0),
                                          (32.0, 27.0, 48.0), (184.0, 16.0, 48.0))):
        u = (t * (0.34 + 0.04 * (i % 2)) + i * 0.27) % 1.0
        if u < 0.78:
            k = u / 0.78
            y = top + (bottom - top) * (k ** 1.55)
            _glow(p, x, y, 6.0, "#7dd3fc", 0.62 * (0.4 + 0.6 * k))
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(_alpha("#e0f2fe", 0.92))
            drop = QtGui.QPainterPath()
            drop.moveTo(x, y - 3.4)
            drop.quadTo(x + 2.6, y + 0.6, x, y + 2.8)
            drop.quadTo(x - 2.6, y + 0.6, x, y - 3.4)
            p.drawPath(drop)
        else:
            k = (u - 0.78) / 0.22
            rx = 3.0 + 11.0 * k
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(_alpha("#a5f3fc", (1.0 - k) * 0.72), 1.1))
            p.drawEllipse(QtCore.QPointF(x, 51.0), rx, rx * 0.34)
    p.setPen(QtCore.Qt.NoPen)


def _bamboo(p, t):
    # 翠竹清风：两侧竹竿竹节 + 随风摇曳的竹叶 + 柔和风线与翠绿浮尘
    _glow(p, 22, 28, 38, "#34d399", 0.38)
    _glow(p, 190, 28, 38, "#4ade80", 0.36)
    for side, xs in enumerate(((11.0, 22.0), (190.0, 201.0))):
        for j, x in enumerate(xs):
            sway = 2.6 * math.sin(t * 1.45 + j * 1.2 + side * 1.7)
            p.save()
            p.translate(x, 28.0)
            p.rotate(sway * 0.9)
            g = QtGui.QLinearGradient(-3, 0, 3, 0)
            g.setColorAt(0.0, _alpha("#14532d", 0.88))
            g.setColorAt(0.5, _alpha("#4ade80" if side == 0 else "#34d399", 0.76))
            g.setColorAt(1.0, _alpha("#166534", 0.88))
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(g)
            p.drawRoundedRect(QtCore.QRectF(-3.0, -32.0, 6.0, 64.0), 2.4, 2.4)
            p.setPen(QtGui.QPen(_alpha("#bbf7d0", 0.68), 1.1))
            for yy in (-17.0, -2.0, 13.0):
                p.drawLine(QtCore.QPointF(-3.4, yy), QtCore.QPointF(3.4, yy))
            p.setPen(QtCore.Qt.NoPen)
            p.restore()
            for k, (dy, flip, length) in enumerate(((-14.0, 1, 12.0), (-1.0, -1, 10.0), (12.0, 1, 13.0))):
                ang = math.sin(t * 1.8 + j * 1.1 + k * 1.7 + side) * 14.0
                p.save()
                p.translate(x + sway, 28.0 + dy)
                p.rotate((24.0 if flip > 0 else 156.0) + ang)
                leaf = QtGui.QPainterPath()
                leaf.moveTo(0, 0)
                leaf.quadTo(length * 0.55, -3.2, length, 0)
                leaf.quadTo(length * 0.55, 2.5, 0, 0)
                p.setBrush(_alpha("#86efac" if k % 2 == 0 else "#4ade80", 0.80))
                p.drawPath(leaf)
                p.restore()
    p.setPen(QtGui.QPen(_alpha("#bbf7d0", 0.30), 1.0, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
    p.setBrush(QtCore.Qt.NoBrush)
    for j, (y0, amp, spd) in enumerate(((7.0, 2.2, 1.5), (49.0, 2.0, -1.2))):
        path = QtGui.QPainterPath()
        for s in range(22):
            u = s / 21.0
            x = 4.0 + u * 204.0
            y = y0 + amp * math.sin(u * 7.0 + t * spd + j * 1.6)
            if s == 0:
                path.moveTo(x, y)
            else:
                path.lineTo(x, y)
        p.drawPath(path)
    p.setPen(QtCore.Qt.NoPen)
    for i in range(12):
        tw = 0.25 + 0.75 * (0.5 + 0.5 * math.sin(t * 2.1 + i * 1.7)) ** 2
        x = (i * 53 % 180) + 16.0
        y = 8.0 + (i * 19 % 40)
        if 48 < x < 164 and 13 < y < 43:
            tw *= 0.32
        _glow(p, x, y, 5.0, "#86efac", 0.48 * tw)
        p.setBrush(_alpha("#dcfce7", 0.82 * tw))
        p.drawEllipse(QtCore.QPointF(x, y), 1.0, 1.0)


def _compass(p, t, hover, mouse_u):
    # 回声罗盘：双侧刻度罗盘，指针角度由鼠标水平位置 mouse_u 实时控制
    idle_u = 0.5 + 0.24 * math.sin(t * 0.9)
    aim_u = idle_u * (1.0 - hover) + _clamp(mouse_u, 0.06, 0.94) * hover
    aim_angle = (aim_u - 0.5) * 170.0
    for side, (cx, cy, rad) in enumerate(((27.0, 28.0, 18.0), (185.0, 28.0, 18.0))):
        _glow(p, cx, cy, rad * 1.85, "#ffd166", 0.34 + 0.22 * hover)
        p.setBrush(QtCore.Qt.NoBrush)
        p.setPen(QtGui.QPen(_alpha("#fde68a", 0.50 + 0.25 * hover), 1.15))
        p.drawEllipse(QtCore.QPointF(cx, cy), rad, rad)
        p.setPen(QtGui.QPen(_alpha("#7dd3fc", 0.36), 1.0))
        p.drawEllipse(QtCore.QPointF(cx, cy), rad * 0.72, rad * 0.72)
        spin = math.degrees(t * 0.35) * (1 if side == 0 else -1)
        for k in range(12):
            ang = math.radians(spin + k * 30.0)
            inner = rad * (0.82 if k % 3 else 0.72)
            p.setPen(QtGui.QPen(_alpha("#fef3c7" if k % 3 == 0 else "#93c5fd", 0.62), 1.0))
            p.drawLine(QtCore.QPointF(cx + inner * math.cos(ang), cy + inner * math.sin(ang)),
                       QtCore.QPointF(cx + (rad - 1.5) * math.cos(ang), cy + (rad - 1.5) * math.sin(ang)))
        ang = math.radians(aim_angle * (1 if side == 0 else -1))
        ux, uy = math.sin(ang), -math.cos(ang)
        px, py = math.cos(ang), math.sin(ang)
        tip = QtCore.QPointF(cx + ux * rad * 0.78, cy + uy * rad * 0.78)
        tail = QtCore.QPointF(cx - ux * rad * 0.42, cy - uy * rad * 0.42)
        wing = rad * 0.22
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(_alpha("#ffe08a", 0.88))
        p.drawPolygon(_polygon([(tip.x(), tip.y()),
                                (cx + px * wing, cy + py * wing),
                                (cx - px * wing, cy - py * wing)]))
        p.setBrush(_alpha("#7dd3fc", 0.82))
        p.drawPolygon(_polygon([(tail.x(), tail.y()),
                                (cx + px * wing, cy + py * wing),
                                (cx - px * wing, cy - py * wing)]))
        _glow(p, tip.x(), tip.y(), 7.5, "#ffe08a", 0.68 + 0.25 * hover)
        p.setBrush(_alpha("#fffbe6", 0.95))
        p.drawEllipse(tip, 1.8, 1.8)
        p.setBrush(_alpha("#0b1a3a", 0.95))
        p.drawEllipse(QtCore.QPointF(cx, cy), 2.3, 2.3)
    p.setPen(QtGui.QPen(_alpha("#fde68a", 0.22 + 0.20 * hover), 1.0))
    p.drawLine(QtCore.QPointF(50.0, 50.0), QtCore.QPointF(162.0, 50.0))


def _quantum(p, t):
    # 量子脉冲：双侧原子核与三条旋转电子轨道 + 跃迁电子辉光
    _glow(p, 27, 28, 40, "#6366f1", 0.46)
    _glow(p, 185, 28, 40, "#a855f7", 0.42)
    p.setPen(QtCore.Qt.NoPen)
    for side, cx in enumerate((27.0, 185.0)):
        cy = 28.0 + 1.2 * math.sin(t * 1.1 + side * 2.0)
        _glow(p, cx, cy, 9.0, "#e0e7ff", 0.38 + 0.24 * math.sin(t * 2.6 + side))
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(_alpha("#e0e7ff", 0.85))
        p.drawEllipse(QtCore.QPointF(cx, cy), 2.4, 2.4)
        for orbit, (rx, ry, rot, spd, col) in enumerate((
            (22.0, 7.4, 0.0, 1.55, "#67e8f9"),
            (22.0, 7.4, 60.0, -1.25, "#c084fc"),
            (22.0, 7.4, 120.0, 1.95, "#93c5fd"),
        )):
            p.save()
            p.translate(cx, cy)
            p.rotate(rot + 8.0 * math.sin(t * 0.7 + orbit + side))
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(_alpha(col, 0.44 + 0.16 * math.sin(t * 1.6 + orbit)), 1.1))
            p.drawEllipse(QtCore.QPointF(0, 0), rx, ry)
            u = (t * spd + orbit * 0.33 + side * 0.21) % 1.0
            ex, ey = rx * math.cos(u * math.tau), ry * math.sin(u * math.tau)
            _glow(p, ex, ey, 8.0, col, 0.72)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(_alpha("#ffffff", 0.95))
            p.drawEllipse(QtCore.QPointF(ex, ey), 2.0, 2.0)
            p.restore()
    p.setPen(QtCore.Qt.NoPen)
    for i in range(10):
        tw = (0.5 + 0.5 * math.sin(t * (2.4 + (i % 3) * 0.6) + i * 1.3)) ** 3
        x = (i * 59 % 188) + 12.0
        y = 6.0 + (i * 23 % 44)
        if 48 < x < 164 and 13 < y < 43:
            tw *= 0.30
        _glow(p, x, y, 4.5, "#c4b5fd", 0.42 * tw)
        p.setBrush(_alpha("#ede9fe", 0.85 * tw))
        p.drawEllipse(QtCore.QPointF(x, y), 1.0, 1.0)


def _lantern(p, t):
    # 海晶灯笼：两侧摆动的提灯，暖青/琥珀辉光与飘散光尘
    _glow(p, 28, 24, 40, "#2dd4bf", 0.42)
    _glow(p, 186, 24, 40, "#fbbf24", 0.34)
    for side, (x, col, halo) in enumerate(((28.0, "#5eead4", "#2dd4bf"), (186.0, "#fcd34d", "#fb923c"))):
        swing = math.sin(t * 1.35 + side * 2.1) * 7.0
        p.save()
        p.translate(x, 0.0)
        p.rotate(swing)
        p.setPen(QtGui.QPen(_alpha("#99f6e4" if side == 0 else "#fde68a", 0.55), 1.0))
        p.drawLine(QtCore.QPointF(0, -2), QtCore.QPointF(0, 11))
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(_alpha("#0f3d3a" if side == 0 else "#4a2c0a", 0.95))
        p.drawPolygon(_polygon([(-7, 11), (7, 11), (5, 15), (-5, 15)]))
        body = QtGui.QLinearGradient(-7, 15, 7, 37)
        body.setColorAt(0.0, _alpha(halo, 0.82))
        body.setColorAt(0.5, _alpha(col, 0.72))
        body.setColorAt(1.0, _alpha(halo, 0.82))
        p.setBrush(body)
        p.setPen(QtGui.QPen(_alpha("#fef3c7", 0.72), 1.0))
        p.drawRoundedRect(QtCore.QRectF(-7.5, 15.0, 15.0, 20.0), 3.2, 3.2)
        p.setPen(QtCore.Qt.NoPen)
        pulse = 0.55 + 0.45 * math.sin(t * 3.0 + side * 1.7)
        _glow(p, 0, 25, 14, "#fff7cc", 0.66 * pulse)
        p.setBrush(_alpha("#fffbeb", 0.92))
        p.drawEllipse(QtCore.QPointF(0, 25), 2.3 + pulse * 0.5, 3.2 + pulse * 0.5)
        p.setBrush(_alpha("#0f3d3a" if side == 0 else "#4a2c0a", 0.95))
        p.drawPolygon(_polygon([(-5, 35), (5, 35), (3.5, 39), (-3.5, 39)]))
        p.setPen(QtGui.QPen(_alpha(col, 0.72), 1.0))
        p.drawLine(QtCore.QPointF(0, 39), QtCore.QPointF(0, 44))
        p.restore()
    p.setPen(QtCore.Qt.NoPen)
    for i in range(14):
        age = (i * 0.37 + t * (0.22 + 0.05 * (i % 4))) % 1.0
        x = (10.0 + (i * 37 % 52)) if i % 2 == 0 else (150.0 + (i * 41 % 52))
        x += 3.5 * math.sin(t * 2.2 + i * 1.4)
        y = 46.0 - age * 44.0
        k = math.sin(age * math.pi) ** 0.7
        _glow(p, x, y, 5.0, "#5eead4" if i % 2 == 0 else "#fcd34d", 0.55 * k)
        p.setBrush(_alpha("#fefce8", 0.88 * k))
        p.drawEllipse(QtCore.QPointF(x, y), 1.1, 1.1)


def _dewdrop(p, t):
    # 晨露微光：两侧草叶轻晃、叶尖露珠折射晨光、淡彩虹与浮尘
    _glow(p, 24, 20, 38, "#fde68a", 0.34)
    _glow(p, 186, 26, 42, "#6ee7b7", 0.36)
    p.setPen(QtCore.Qt.NoPen)
    for x0, col in ((8.0, "#fef3c7"), (188.0, "#a7f3d0")):
        beam = _polygon([(x0, -2), (x0 + 23, -2), (x0 + 6, 58), (x0 - 17, 58)])
        g = QtGui.QLinearGradient(x0, 0, x0 - 4, 56)
        g.setColorAt(0.0, _alpha(col, 0.20))
        g.setColorAt(1.0, _alpha(col, 0.0))
        p.setBrush(g)
        p.drawPolygon(beam)
    for side, (bx, tips) in enumerate(((9.0, ((10.0, 18.0), (22.0, 11.0), (35.0, 15.0))),
                                      (203.0, ((202.0, 17.0), (190.0, 12.0), (178.0, 16.0))))):
        for j, (tx, ty) in enumerate(tips):
            sway = math.sin(t * 1.55 + j * 1.4 + side * 2.2) * 5.0
            tipx = tx + sway
            path = QtGui.QPainterPath()
            path.moveTo(bx + (tx - bx) * 0.25, 58.0)
            path.quadTo(bx + (tx - bx) * 0.65, 40.0 + j * 2.0, tipx, ty)
            pen = QtGui.QPen(_alpha("#34d399" if j % 2 == 0 else "#6ee7b7", 0.68), 2.0,
                             QtCore.Qt.SolidLine, QtCore.Qt.RoundCap)
            p.setPen(pen)
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPath(path)
            tw = 0.55 + 0.45 * (0.5 + 0.5 * math.sin(t * 2.3 + j * 1.7 + side))
            _glow(p, tipx, ty - 2.0, 7.5, "#fef9c3", 0.62 * tw)
            p.setPen(QtGui.QPen(_alpha("#fffbeb", 0.78 * tw), 0.9))
            p.setBrush(_alpha("#d1fae5" if j % 2 else "#fef3c7", 0.85))
            p.drawEllipse(QtCore.QPointF(tipx, ty - 2.0), 2.4, 2.9)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(_alpha("#ffffff", 0.9 * tw))
            p.drawEllipse(QtCore.QPointF(tipx - 0.7, ty - 2.9), 0.75, 0.75)
    p.setBrush(QtCore.Qt.NoBrush)
    for k, col in enumerate(("#fca5a5", "#fde68a", "#86efac", "#93c5fd")):
        p.setPen(QtGui.QPen(_alpha(col, 0.26), 1.1))
        r = 25.0 - k * 2.4
        p.drawArc(QtCore.QRectF(190.0 - r, 50.0 - r * 0.75, r * 2, r * 1.5),
                  int((64 + 2.0 * math.sin(t * 0.8)) * 16), int(62 * 16))
    p.setPen(QtCore.Qt.NoPen)
    for i in range(12):
        tw = (0.5 + 0.5 * math.sin(t * (1.9 + (i % 3) * 0.5) + i * 1.7)) ** 2
        x = (i * 67 % 188) + 12.0
        y = 8.0 + (i * 29 % 40)
        if 48 < x < 164 and 13 < y < 43:
            tw *= 0.30
        _glow(p, x, y, 5.5, "#fef9c3" if i % 2 else "#a7f3d0", 0.48 * tw)
        p.setBrush(_alpha("#ffffff", 0.82 * tw))
        p.drawEllipse(QtCore.QPointF(x, y), 1.0, 1.0)

def _sunburst(p, t):
    # 暖阳星芒：珊瑚色放射光束自中心缓缓旋展，暖金粒子随身明灭
    cx, cy = 106.0, 28.0
    _glow(p, cx, cy, 76, "#ff7a4d", .36)
    for i in range(20):
        long_ray = i % 2 == 0
        ang = t * .25 + i * math.tau / 20
        ca, sa = math.cos(ang), math.sin(ang)
        r1 = (36.0 if long_ray else 24.0) + 3.5 * math.sin(t * 1.8 + i * 1.1)
        hw = 1.4 if long_ray else .9
        flank = .55 + .45 * (.5 + .5 * math.sin(t * 2.1 + i * 1.7))
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(_alpha("#ffb48c" if long_ray else "#ffe3c4", (.50 if long_ray else .34) * flank))
        p.drawPolygon(_polygon([
            (cx + ca * 5.0 - sa * hw, cy + sa * 5.0 + ca * hw),
            (cx + ca * r1, cy + sa * r1),
            (cx + ca * 5.0 + sa * hw, cy + sa * 5.0 - ca * hw),
        ]))
        if long_ray:
            k = (.5 + .5 * math.sin(t * 2.6 + i * 1.9)) ** 3
            tx, ty = cx + ca * (r1 + 2.0), cy + sa * (r1 + 2.0)
            _glow(p, tx, ty, 6.5, "#ffd9a8", .62 * k)
            p.setBrush(_alpha("#fff4e4", .88 * k))
            p.drawEllipse(QtCore.QPointF(tx, ty), .9 + .5 * k, .9 + .5 * k)
    # 中心暖核（低对比，避免干扰文字）
    core = QtGui.QRadialGradient(QtCore.QPointF(cx, cy), 22.0)
    core.setColorAt(0.0, _alpha("#ffd0a0", .40 + .08 * math.sin(t * 1.4)))
    core.setColorAt(0.55, _alpha("#ff9a6a", .14))
    core.setColorAt(1.0, _alpha("#ff9a6a", 0.0))
    p.setPen(QtCore.Qt.NoPen)
    p.setBrush(QtGui.QBrush(core))
    p.drawEllipse(QtCore.QPointF(cx, cy), 22.0, 22.0)


def _contour(p, t):
    # 陶土等高线：层叠的赭红山脊线缓缓流动，暖金测点沿脊线游走
    for layer in range(7):
        base = 12.0 + layer * 6.4
        amp = 5.5 + layer * .7
        pts = [(float(x),
                base + amp * math.sin(x * .028 + t * (.5 + layer * .06) + layer * 1.2)
                + 2.0 * math.sin(x * .061 - t * .7 + layer))
               for x in range(0, 216, 4)]
        p.setPen(QtGui.QPen(_alpha("#ffcf9f", .18 + .04 * layer), 1.0))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawPolyline(_polygon(pts))
        if layer in (1, 3, 5):
            _glow(p, 22 + layer * 27 + 8 * math.sin(t * .9 + layer), base - 1, 16, "#ff9a6a", .20)
    p.setPen(QtCore.Qt.NoPen)
    for i in range(5):
        u = (t * .16 + i * .21) % 1.0
        x = -6 + u * 224
        layer = i % 7
        base = 12.0 + layer * 6.4
        amp = 5.5 + layer * .7
        y = base + amp * math.sin(x * .028 + t * (.5 + layer * .06) + layer * 1.2) \
            + 2.0 * math.sin(x * .061 - t * .7 + layer)
        _glow(p, x, y, 8, "#ffd9a1", .62)
        p.setBrush(_alpha("#fff1d6", .92))
        p.drawEllipse(QtCore.QPointF(x, y), 1.8, 1.8)


def _honeycomb(p, t):
    # 蜂巢琥珀：蜂窝格沿暖光波逐格点亮，金色光晕在其中漫游
    r = 5.2
    dx, dy = 9.0, 7.8
    wave = t * 1.5
    _glow(p, 106, 28, 82, "#ff9a3c", .22 + .06 * math.sin(t * 1.2))
    for row in range(-1, 9):
        for col in range(-1, 26):
            cx = col * dx + (dx * .5 if row % 2 else 0.0) - 4.0
            cy = row * dy - 1.0
            if cx < -10 or cx > 222:
                continue
            k = (.5 + .5 * math.sin(cx * .075 - wave + row * .45)) ** 2.2
            in_text = 46 < cx < 166 and 10 < cy < 46
            dim = .55 if in_text else 1.0
            pts = [(cx + r * math.cos(math.radians(60 * q)), cy + r * math.sin(math.radians(60 * q)))
                   for q in range(6)]
            p.setPen(QtGui.QPen(_alpha("#ffd08a", (.14 + .34 * k) * dim), .9))
            p.setBrush(_alpha(_lerp_color("#5c2a1c", "#ffb14e", k), (.10 + .34 * k) * dim))
            p.drawPolygon(_polygon(pts))
            if k > .72:
                _glow(p, cx, cy, 11, "#ffc35c", .30 * (k - .72) / .28 * dim)


def _weave(p, t):
    # 暖线织锦：经线暖色排列，纬线穿行其间，金梭光影横向扫过
    for row in range(8):
        y = 4.0 + row * 6.6 + 1.4 * math.sin(t * .7 + row * .6)
        p.setPen(QtGui.QPen(_alpha(("#ffb36b", "#e8794a", "#ffd6a3")[row % 3], .22), 2.2))
        p.drawLine(QtCore.QPointF(0.0, y), QtCore.QPointF(212.0, y))
    for col in range(31):
        x = 4.0 + col * 6.8
        p.setPen(QtGui.QPen(_alpha("#ffc98c", .30), 1.3))
        p.drawLine(QtCore.QPointF(x, 0.0), QtCore.QPointF(x, 56.0))
    shift = (t * .22) % 1.0
    cx = -60 + shift * 330
    p.setPen(QtCore.Qt.NoPen)
    for row in range(8):
        y = 4.0 + row * 6.6 + 1.4 * math.sin(t * .7 + row * .6)
        for col in range(31):
            x = 4.0 + col * 6.8
            d = abs(x + (row % 2) * 3.4 - cx)
            if d < 28:
                k = (1.0 - d / 28.0) ** 2
                p.setBrush(_alpha("#ffe7bd", .70 * k))
                p.drawRoundedRect(QtCore.QRectF(x - 2.6, y - 1.5, 5.2, 3.0), 1.2, 1.2)


def _inkflow(p, t):
    # 墨韵流线：暖金与奶白丝绸光带在深陶底上蜿蜒流动
    for band, (col, freq, spd, y0, amp, width, alpha) in enumerate((
        ("#ffb26b", 1.2, .9, 20.0, 8.0, 7.0, .26),
        ("#ffd9ae", 1.7, -1.25, 30.0, 9.0, 4.5, .38),
        ("#ff8f66", 2.1, 1.05, 40.0, 7.0, 5.5, .22),
    )):
        pts = []
        for s in range(41):
            u = s / 40.0
            x = -4.0 + u * 220.0
            y = y0 + amp * math.sin(u * math.tau * freq + t * spd + band * 1.7) \
                * (.55 + .45 * math.sin(u * math.pi))
            pts.append((x, y))
        poly = _polygon(pts)
        p.setBrush(QtCore.Qt.NoBrush)
        p.setPen(QtGui.QPen(_alpha(col, alpha * .55), width * 1.6,
                            QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
        p.drawPolyline(poly)
        p.setPen(QtGui.QPen(_alpha(col, alpha), width * .55,
                            QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
        p.drawPolyline(poly)
        p.setPen(QtGui.QPen(_alpha("#fff5e6", alpha * .9), max(.9, width * .16),
                            QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
        p.drawPolyline(poly)
    for i in range(9):
        u = (t * .07 + i * .113) % 1.0
        k = math.sin(u * math.pi) ** .8
        _glow(p, -4 + u * 220, 28 + 16 * math.sin(u * math.tau * 1.5 + t * .8 + i),
              6, "#ffd0a0", .45 * k)


def _citrus(p, t):
    # 柑橘光环：两侧柑橘切片缓缓旋转，中段果汁涟漪与香雾光点
    _glow(p, 30, 28, 46, "#ff9a3c", .30 + .08 * math.sin(t * 1.3))
    _glow(p, 182, 28, 46, "#ffb14e", .30 + .08 * math.cos(t * 1.1))
    for side, (cx, cy) in enumerate(((30.0, 28.0), (182.0, 28.0))):
        rad = 21.0
        rot = t * (14.0 if side == 0 else -14.0)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(_alpha("#ff9f45", .94))
        p.drawEllipse(QtCore.QPointF(cx, cy), rad, rad)
        p.setBrush(_alpha("#ffe8c2", .94))
        p.drawEllipse(QtCore.QPointF(cx, cy), rad * .87, rad * .87)
        for i in range(8):
            start = rot + i * 45.0 + 4.0
            shine = (.5 + .5 * math.sin(math.radians(start) * 2 + t * 1.3 + side)) ** 2
            p.setBrush(_alpha(_lerp_color("#ff8a3d", "#ffcd80", shine), .96))
            p.drawPie(QtCore.QRectF(cx - rad * .80, cy - rad * .80, rad * 1.60, rad * 1.60),
                      int(start * 16), int(37.0 * 16))
        p.setBrush(_alpha("#fff3d8", .96))
        p.drawEllipse(QtCore.QPointF(cx, cy), rad * .14, rad * .14)
        p.setBrush(QtCore.Qt.NoBrush)
        p.setPen(QtGui.QPen(_alpha("#ffe1b0", .55), 1.2))
        p.drawArc(QtCore.QRectF(cx - rad - 2.5, cy - rad - 2.5, (rad + 2.5) * 2, (rad + 2.5) * 2),
                  int(-t * 70 * 16), int(90 * 16))
    pts = [(52.0 + u * 108.0,
            28.0 + 5.5 * math.sin(u * math.tau * 1.4 + t * 1.8) * math.sin(u * math.pi))
           for u in (s / 30.0 for s in range(31))]
    p.setBrush(QtCore.Qt.NoBrush)
    p.setPen(QtGui.QPen(_alpha("#ffd29a", .38), 1.3, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
    p.drawPolyline(_polygon(pts))
    p.setPen(QtCore.Qt.NoPen)
    for i in range(5):
        u = (t * .18 + i * .2) % 1.0
        k = math.sin(u * math.pi)
        x = 54 + u * 104
        y = 28 + 5.5 * math.sin(u * math.tau * 1.4 + t * 1.8) * math.sin(u * math.pi)
        _glow(p, x, y, 7, "#ffe0a8", .48 * k)
        p.setBrush(_alpha("#fff3da", .8 * k))
        p.drawEllipse(QtCore.QPointF(x, y), 1.1, 1.1)


def _dawn(p, t):
    # 晨曦云海：层云托起朝阳，暖霞沿天际缓缓铺展
    sun_x = 106 + 16 * math.sin(t * .35)
    _glow(p, sun_x, 52, 74, "#ff9f55", .40 + .08 * math.sin(t * .9))
    _glow(p, sun_x, 54, 30, "#ffe2a8", .50)
    p.setPen(QtCore.Qt.NoPen)
    for li, (base, spd, col, alpha, scale) in enumerate((
        (46.0, .30, "#7a2f2a", .72, 1.0),
        (50.0, .48, "#b04a2e", .78, .82),
        (55.0, .72, "#e07a44", .82, .62),
    )):
        p.setBrush(_alpha(col, alpha))
        off = (t * spd * 12.0 * (1 if li % 2 == 0 else -1)) % 48.0
        for i in range(-1, 7):
            cx = i * 40.0 + off + li * 13
            rad = (18.0 + (i * 7 % 11)) * scale
            p.drawEllipse(QtCore.QPointF(cx, base), rad * 1.7, rad * .55)
    for i in range(3):
        u = (t * .11 + i * .34) % 1.0
        x = -20 + u * 260
        p.setPen(QtGui.QPen(_alpha("#ffe3b8", .30 * math.sin(u * math.pi)), 1.1))
        p.drawLine(QtCore.QPointF(x - 34, 18 + i * 9), QtCore.QPointF(x, 18 + i * 9))
    for i in range(3):
        bx = 30 + ((t * 6.0 + i * 71) % 190)
        by = 12 + (i * 7) % 16
        flap = 2.2 * math.sin(t * 2.4 + i * 1.2)
        p.setPen(QtGui.QPen(_alpha("#ffe9cb", .62), 1.0, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
        p.drawPolyline(_polygon([(bx - 4, by - flap), (bx, by), (bx + 4, by - flap)]))


_TEXTURES = {
    "ember": ("#551b34", "#b14320", _ember),
    "circuit": ("#1546bc", "#092463", _circuit),
    "crystal": ("#70289c", "#491c80", _crystal),
    "forest": ("#095157", "#229268", _forest),
    # Gemini 区纹理
    "portal": ("#240b44", "#5b1d8c", _portal),
    "sakura": ("#5a1d48", "#c24b7c", _sakura),
    "ocean": ("#083b5c", "#0e7490", _ocean),
    "solar": ("#7c2d12", "#d97706", _solar),
    "redstone": ("#450a16", "#991b2b", _redstone),
    "glacier": ("#0c3b61", "#1d7aa8", _glacier),
    "starfall": ("#0f1738", "#273b82", _starfall),
    # DeepSeek 区纹理（compass 在 _draw_effect_face 中单独分支，需接收 mouse_u）
    "whale": ("#0c2a66", "#081c45", _whale),
    "beacon": ("#0b3158", "#071f3c", _beacon),
    "dripstone": ("#0d3452", "#071f33", _dripstone),
    "bamboo": ("#0f4638", "#082c25", _bamboo),
    "quantum": ("#1b1b64", "#0f1040", _quantum),
    "lantern": ("#0d3d46", "#072730", _lantern),
    "dewdrop": ("#10473f", "#092f2b", _dewdrop),
    # Claude 区纹理（sundial 在 _draw_effect_face 中单独分支，需接收 mouse_u）
    "sunburst": ("#7a2b18", "#3d150e", _sunburst),
    "contour": ("#5c2418", "#2a110b", _contour),
    "honeycomb": ("#4a1f16", "#1f0d0a", _honeycomb),
    "weave": ("#4c2118", "#240e0c", _weave),
    "inkflow": ("#3b1e1c", "#1d0e10", _inkflow),
    "citrus": ("#5a2614", "#2a110a", _citrus),
    "dawn": ("#3c1c2a", "#1b0d14", _dawn),
}

# Claude 区 8 款的双色描边，暖陶与琥珀微光让每款在工具栏里也能一眼辨认。
_CLAUDE_EDGES = {
    "sunburst": ("#ffb48c", "#f6c877"), "contour": ("#ff9d76", "#ffcf9f"),
    "sundial": ("#ffb37a", "#ffe0a3"), "honeycomb": ("#f6c877", "#ff9a3c"),
    "weave": ("#ffcf9b", "#e8794a"), "inkflow": ("#ffe0b0", "#ffb26b"),
    "citrus": ("#ffc078", "#ffe8c2"), "dawn": ("#ffab8a", "#ffe2a8"),
}

# DeepSeek 区 8 款的双色描边，让每款在工具栏里也有可辨识的微光轮廓。
_DEEPSEEK_EDGES = {
    "whale": ("#60a5fa", "#c084fc"), "beacon": ("#7dd3fc", "#ffe08a"),
    "dripstone": ("#22d3ee", "#93c5fd"), "bamboo": ("#4ade80", "#bbf7d0"),
    "compass": ("#ffe08a", "#7dd3fc"), "quantum": ("#67e8f9", "#c084fc"),
    "lantern": ("#2dd4bf", "#fcd34d"), "dewdrop": ("#6ee7b7", "#fef08a"),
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

    elif variant == "neon_wave":
        # Gemini 区：霓虹声浪 —— 深靛赛博底面 + 鼠标响应的双色谐波律动 + 底部均衡器微柱
        c_top = _lerp_color("#18123a" if is_dark else "#231b54", "#ffffff", 0.12 * hv)
        c_bot = _lerp_color("#2e104d" if is_dark else "#3b1763", "#ffffff", 0.12 * hv)
        bg = QtGui.QLinearGradient(r.topLeft(), r.bottomRight())
        bg.setColorAt(0.0, c_top)
        bg.setColorAt(1.0, c_bot)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QBrush(bg))
        p.drawRect(r)

        focus_u = (0.5 + 0.25 * math.sin(phase * 0.9)) * (1.0 - hv) + _clamp(mouse_u, 0.1, 0.9) * hv
        fx = r.left() + w * focus_u
        _glow(p, fx, r.center().y(), max(h * 1.1, w * 0.36), "#ff4db8", 0.28 + 0.22 * hv)
        _glow(p, r.left() + w * (1.0 - focus_u), r.center().y(),
              max(h * 1.0, w * 0.30), "#22d3ee", 0.24 + 0.18 * hv)

        bars = 16
        bw = w / bars
        for idx in range(bars):
            bu = (idx + 0.5) / bars
            prox = max(0.0, 1.0 - abs(bu - focus_u) * 2.2)
            amp = 0.14 + 0.18 * (0.5 + 0.5 * math.sin(phase * 4.2 + idx * 0.72)) + 0.16 * prox * (0.5 + hv)
            if scanning:
                amp += 0.10 * (0.5 + 0.5 * math.cos(phase * 6.5 - idx))
            bh = h * min(0.42, amp)
            col = _lerp_color("#22d3ee", "#ff4db8", bu)
            col.setAlpha(int(65 + 75 * hv))
            p.fillRect(QtCore.QRectF(r.left() + idx * bw + bw * 0.22, r.bottom() - bh,
                                     max(1.5, bw * 0.56), bh), col)

        for wave_i, (col_hex, freq, spd, amp_k) in enumerate((
            ("#22d3ee", 2.3, 2.8, 0.26),
            ("#ff66c4", 3.1, -2.2, 0.22),
        )):
            pts = []
            steps = 36
            for s in range(steps + 1):
                u = s / steps
                env = math.sin(u * math.pi) ** 0.75 * (0.65 + 0.65 * math.exp(-((u - focus_u) * 3.8) ** 2))
                y = r.center().y() + h * amp_k * env * math.sin(u * math.tau * freq + phase * spd + wave_i * 1.4)
                pts.append(QtCore.QPointF(r.left() + w * u, y))
            poly = QtGui.QPolygonF(pts)
            p.setBrush(QtCore.Qt.NoBrush)
            p.setPen(QtGui.QPen(_alpha(col_hex, 0.26 + 0.20 * hv), 4.0, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawPolyline(poly)
            p.setPen(QtGui.QPen(_alpha(col_hex, 0.85 + 0.15 * hv), 1.35, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawPolyline(poly)

        tg = QtGui.QLinearGradient(r.topLeft(), r.topRight())
        tg.setColorAt(0.0, QtGui.QColor(34, 211, 238, int(65 + 65 * hv)))
        tg.setColorAt(1.0, QtGui.QColor(255, 102, 196, int(65 + 65 * hv)))
        p.setPen(QtGui.QPen(QtGui.QBrush(tg), 1.0))
        p.drawLine(QtCore.QPointF(r.left() + radius * 0.4, r.top() + 0.8),
                   QtCore.QPointF(r.right() - radius * 0.4, r.top() + 0.8))

    elif variant == "compass":
        # DeepSeek 区：回声罗盘 —— 深靛底面 + 双侧刻度罗盘，指针实时跟随鼠标水平位置
        c_top = _lerp_color("#162857" if is_dark else "#233b79", "#ffffff", 0.13 * hv)
        c_bot = _lerp_color("#0c1a3e" if is_dark else "#182a5c", "#ffffff", 0.13 * hv)
        bg = QtGui.QLinearGradient(r.topLeft(), r.bottomRight())
        bg.setColorAt(0.0, c_top)
        bg.setColorAt(1.0, c_bot)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QBrush(bg))
        p.drawRect(r)
        p.setPen(QtCore.Qt.NoPen)
        p.translate(r.topLeft())
        p.scale(w / 212.0, h / 56.0)
        _compass(p, phase, hv, mouse_u)

    elif variant == "sundial":
        # Claude 区：日晷投影 —— 暖陶青铜晷面，太阳与晷针投影随鼠标水平位置移动
        c_top = _lerp_color("#4a2a1e" if is_dark else "#5b3424", "#ffffff", .10 * hv)
        c_bot = _lerp_color("#1f110c" if is_dark else "#2c1911", "#ffffff", .08 * hv)
        bg = QtGui.QLinearGradient(r.topLeft(), r.bottomLeft())
        bg.setColorAt(0.0, c_top)
        bg.setColorAt(1.0, c_bot)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QBrush(bg))
        p.drawRect(r)
        p.translate(r.topLeft())
        p.scale(w / 212.0, h / 56.0)
        idle_u = .5 + .26 * math.sin(phase * .6)
        aim_u = idle_u * (1.0 - hv) + _clamp(mouse_u, .06, .94) * hv
        dial_cx, dial_cy = 106.0, 38.0
        _glow(p, dial_cx, dial_cy, 92, "#ff9a5c", .22 + .10 * hv)
        p.setPen(QtGui.QPen(_alpha("#ffcf9a", .42 + .16 * hv), 1.1))
        p.setBrush(_alpha("#2a140d", .55))
        p.drawEllipse(QtCore.QPointF(dial_cx, dial_cy), 84.0, 14.5)
        p.setPen(QtGui.QPen(_alpha("#ffb37a", .28 + .12 * hv), .9))
        p.drawEllipse(QtCore.QPointF(dial_cx, dial_cy), 74.0, 11.8)
        for k in range(1, 12):
            ang = math.radians(180 + k * 15.0)
            p.setPen(QtGui.QPen(_alpha("#ffd7a6", .44 + .14 * hv), 1.0))
            p.drawLine(QtCore.QPointF(dial_cx + math.cos(ang) * 68.0, dial_cy - math.sin(ang) * 10.6),
                       QtCore.QPointF(dial_cx + math.cos(ang) * 80.0, dial_cy - math.sin(ang) * 13.6))
        # 太阳（水平位置跟手，靠近两端时略微下沉）
        sun_x = 26.0 + aim_u * 160.0
        sun_y = 13.0 + 5.0 * (1.0 - math.sin(aim_u * math.pi))
        _glow(p, sun_x, sun_y, 22.0, "#ffb35c", .58 + .18 * hv)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(_alpha("#ffe0a3", .95))
        p.drawEllipse(QtCore.QPointF(sun_x, sun_y), 5.4, 5.4)
        for k in range(8):
            ang = math.radians(k * 45.0 + phase * 22.0)
            p.setPen(QtGui.QPen(_alpha("#ffd08a", .62 + .2 * hv), 1.1, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawLine(QtCore.QPointF(sun_x + math.cos(ang) * 7.6, sun_y + math.sin(ang) * 7.6),
                       QtCore.QPointF(sun_x + math.cos(ang) * 10.6, sun_y + math.sin(ang) * 10.6))
        # 晷针与投影（太阳在左则影偏右）
        sh_x = dial_cx - (aim_u - .5) * 124.0
        p.setPen(QtGui.QPen(_alpha("#1a0b07", .62), 2.6, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
        p.drawLine(QtCore.QPointF(dial_cx, dial_cy - 1.0), QtCore.QPointF(sh_x, dial_cy - 3.0))
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(_alpha("#ffd9a8", .92 + .08 * hv))
        p.drawPolygon(_polygon([(dial_cx - 3.0, dial_cy), (dial_cx, dial_cy - 14.0), (dial_cx + 3.0, dial_cy)]))
        _glow(p, sh_x, dial_cy - 3.0, 7.0, "#ffe0aa", .5 + .3 * hv)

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
    elif variant == "neon_wave":
        eg = QtGui.QLinearGradient(r.topLeft(), r.topRight())
        eg.setColorAt(0.0, QtGui.QColor(56, 232, 255, int(130 + 100 * hv)))
        eg.setColorAt(0.5, QtGui.QColor(192, 132, 252, int(130 + 100 * hv)))
        eg.setColorAt(1.0, QtGui.QColor(255, 110, 199, int(130 + 100 * hv)))
        p.setPen(QtGui.QPen(QtGui.QBrush(eg), 1.15))
        p.drawRoundedRect(inset_r, ir, ir)
    elif variant in _DEEPSEEK_EDGES:
        c1, c2 = _DEEPSEEK_EDGES[variant]
        eg = QtGui.QLinearGradient(r.topLeft(), r.topRight())
        eg.setColorAt(0.0, _alpha(c1, 0.70 + 0.25 * hv))
        eg.setColorAt(0.5, _alpha("#ffffff", 0.42 + 0.35 * hv))
        eg.setColorAt(1.0, _alpha(c2, 0.70 + 0.25 * hv))
        p.setPen(QtGui.QPen(QtGui.QBrush(eg), 1.15))
        p.drawRoundedRect(inset_r, ir, ir)
    elif variant in _CLAUDE_EDGES:
        c1, c2 = _CLAUDE_EDGES[variant]
        eg = QtGui.QLinearGradient(r.topLeft(), r.topRight())
        eg.setColorAt(0.0, _alpha(c1, 0.72 + 0.25 * hv))
        eg.setColorAt(0.5, _alpha("#fff4e4", 0.46 + 0.34 * hv))
        eg.setColorAt(1.0, _alpha(c2, 0.72 + 0.25 * hv))
        p.setPen(QtGui.QPen(QtGui.QBrush(eg), 1.15))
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
        if self._variant in _MOUSE_INTERACTIVE:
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


class _ZoneBanner(QtWidgets.QWidget):
    """分区声明栏（GPT 区 / Gemini 区 / DeepSeek 区 / Claude 区），带色条、徽标、说明与快捷键提示。"""

    def __init__(self, zone: _Zone):
        super().__init__()
        self.zone = zone
        self.theme = DARK
        self.setFixedHeight(42)
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(14, 0, 14, 0)
        row.setSpacing(10)
        self._pill = _label(zone.title, 13, True)
        self._pill.setAlignment(QtCore.Qt.AlignCenter)
        self._pill.setFixedHeight(24)
        base_width = {"deepseek": 112, "gemini": 86, "claude": 96}.get(zone.key, 68)
        self._pill.setMinimumWidth(max(base_width, self._pill.fontMetrics().horizontalAdvance(zone.title) + 28))
        row.addWidget(self._pill)
        self._sub = _label(zone.subtitle, 13, True)
        self._sub.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        row.addWidget(self._sub, 1)
        self._hint = _label(zone.shortcut_hint, 12, muted=True)
        row.addWidget(self._hint)

    def set_theme(self, theme):
        self.theme = theme
        dark = theme["is_dark"]
        accent = self.zone.accent_dark if dark else self.zone.accent_light
        pill_bg = _lerp_color(theme["card"], accent, .20 if dark else .13).name()
        self._pill.setStyleSheet(
            f"color:{accent};background:{pill_bg};border:1px solid {accent};"
            "border-radius:12px;padding:0 10px;"
        )
        self.update()

    def paintEvent(self, event):
        th = self.theme
        dark = th["is_dark"]
        accent = self.zone.accent_dark if dark else self.zone.accent_light
        with QtGui.QPainter(self) as p:
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            bg = QtGui.QLinearGradient(r.topLeft(), r.topRight())
            bg.setColorAt(0.0, _lerp_color(th["card"], accent, .13 if dark else .08))
            bg.setColorAt(0.55, QtGui.QColor(th["card"]))
            bg.setColorAt(1.0, QtGui.QColor(th["card"]))
            p.setPen(QtGui.QPen(_alpha(accent, .48 if dark else .35), 1.0))
            p.setBrush(QtGui.QBrush(bg))
            p.drawRoundedRect(r, 11, 11)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(accent))
            p.drawRoundedRect(QtCore.QRectF(r.left() + 4, r.top() + 8, 3.5, r.height() - 16), 1.75, 1.75)


class ScanDiffShowcase(QtWidgets.QWidget):
    """在放大预览和真实模组工具栏中切换，两个视图共享同一份动效状态。"""

    def __init__(self, theme=None, *, target="scan"):
        super().__init__()
        self._theme = dict(theme or DARK)
        self._scanning = self._paused = False
        self._speed = 1.0
        self._scan_elapsed = 0.0
        self._selected = 0
        self._phases = [
            1.1, .7, 1.7, 1.52, 1.25, .8, 1.4, .9,
            .6, 1.35, .95, 1.85, .45, 1.15, 1.65, .75,
            .85, 1.45, .55, 1.3, .95, 1.6, .7, 1.2,
            1.05, .65, 1.5, .9, 1.75, 1.2, .5, 1.4,
        ]
        self._remaining = [0.] * len(VARIANTS)
        self._target = target
        self._kept = {}  # 仅底部工具栏保留其他按钮的方案，各行对比始终只突出当前目标。
        self._cards, self._previews, self._row_buttons = [], [], []
        self._panels, self._badges = [], []
        self._zone_banners, self._zone_grids = [], []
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
        self.resize(1176, 760)
        self._shortcuts = []
        for i in range(len(GPT_VARIANTS)):
            self._shortcut(str(i + 1), lambda index=i: self.select_variant(index))
        for i in range(len(GEMINI_VARIANTS)):
            idx = len(GPT_VARIANTS) + i
            self._shortcut(f"Ctrl+{i + 1}", lambda index=idx: self.select_variant(index))
        deepseek_start = len(GPT_VARIANTS) + len(GEMINI_VARIANTS)
        for i in range(len(DEEPSEEK_VARIANTS)):
            idx = deepseek_start + i
            self._shortcut(f"Alt+{i + 1}", lambda index=idx: self.select_variant(index))
        claude_start = deepseek_start + len(DEEPSEEK_VARIANTS)
        for i in range(len(CLAUDE_VARIANTS)):
            idx = claude_start + i
            self._shortcut(f"Ctrl+Alt+{i + 1}", lambda index=idx: self.select_variant(index))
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
        self._zone_jumps = {}
        for zone in ZONES:
            jb = self._control(zone.title, lambda _, k=zone.key: self.focus_zone(k), "zone_jump")
            jb.setFixedHeight(28)
            jb.setFont(_font(12, True))
            jb.setToolTip(f"定位到 {zone.title}（{zone.subtitle}）")
            self._zone_jumps[zone.key] = jb
        nav.addStretch()
        self._hint = _label("1–8 GPT · Ctrl+1–8 Gemini · Alt+1–8 DeepSeek · Ctrl+Alt+1–8 Claude", 12, muted=True)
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
        _, comparison = self._page(8)
        self._gallery_zone_headers = {}
        self._compare_zone_headers = {}

        for zone in ZONES:
            g_banner = _ZoneBanner(zone)
            self._zone_banners.append(g_banner)
            self._gallery_zone_headers[zone.key] = g_banner
            gallery.addWidget(g_banner)

            grid = QtWidgets.QGridLayout()
            grid.setSpacing(14)
            self._zone_grids.append((zone, grid))
            gallery.addLayout(grid)

            c_banner = _ZoneBanner(zone)
            self._zone_banners.append(c_banner)
            self._compare_zone_headers[zone.key] = c_banner
            comparison.addWidget(c_banner)

            for local_idx, i in enumerate(range(zone.start, zone.end)):
                key, title, desc = VARIANTS[i]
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
                grid.addWidget(card, local_idx // 4, local_idx % 4)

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
                comparison.addWidget(row)
        self._grid = self._zone_grids[0][1]

        live = QtWidgets.QFrame()
        live.setObjectName("live")
        box = QtWidgets.QVBoxLayout(live)
        box.setContentsMargins(20, 13, 20, 16)
        box.setSpacing(10)
        info = QtWidgets.QHBoxLayout()
        info.addWidget(_label("模组清单工具栏", 14, True))
        self._selection = _label("", 13, True)
        self._selection.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        info.addSpacing(7)
        info.addWidget(self._selection, 1)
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
        zone_bar = QtWidgets.QHBoxLayout()
        zone_bar.setSpacing(8)
        zone_bar.addWidget(_label("分区快速定位", 12, muted=True))
        for zone in ZONES:
            zone_bar.addWidget(self._zone_jumps[zone.key])
        zone_summary = _label(
            "A–H · 1–8  |  I–P · Ctrl+1–8  |  Q–X · Alt+1–8  |  Y–Z、AA–AF · Ctrl+Alt+1–8",
            12, muted=True)
        zone_summary.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        zone_summary.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        zone_bar.addWidget(zone_summary, 1)
        box.addLayout(zone_bar)
        outer.addWidget(live)
        self._columns = 4
        self._gallery.viewport().installEventFilter(self)

    def _page(self, spacing):
        area = SmoothScrollArea()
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
        badge = _label(_variant_code(index), 13, True)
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
                for zone, grid in self._zone_grids:
                    for local_idx, i in enumerate(range(zone.start, zone.end)):
                        grid.addWidget(self._cards[i], local_idx // columns, local_idx % columns)
        return super().eventFilter(obj, event)

    def focus_zone(self, zone_key: str):
        """将当前视图平滑滚动到指定分区（GPT 区 / Gemini 区 / DeepSeek 区 / Claude 区）并定位其首个方案。"""
        zone = next((z for z in ZONES if z.key == zone_key), ZONES[0])
        if not (zone.start <= self._selected < zone.end):
            self.select_variant(zone.start, reveal=False)
        area = self._pages.currentWidget()
        if hasattr(area, "_sw_cancel"):
            area._sw_cancel()   # 程序定位立即到位，不拖着滚轮惯性
        headers = self._gallery_zone_headers if area is self._gallery else self._compare_zone_headers
        header = headers[zone.key]
        area.ensureWidgetVisible(header, 5, 10)
        area.verticalScrollBar().setValue(max(0, header.y() - 6))

    def resizeEvent(self, event):
        w = event.size().width()
        self._hint.setVisible(w >= 880)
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
        if hasattr(area, "_sw_cancel"):
            area._sw_cancel()
        panel = (self._cards[self._selected] if area is self._gallery
                 else self._rows[self._selected].parentWidget())
        area.ensureWidgetVisible(panel, 5, 10)

    def select_variant(self, index, *, reveal=True):
        key, title, _ = VARIANTS[index]
        zone = _zone_of(index)
        self._selected = index
        self._current.set_effect(key)
        self._selection.setText(
            f"{TARGETS[self._target].label}  ·  [{zone.title}] {_variant_code(index)} {title}"
        )
        self._selection.setStyleSheet("color: " + _accent(key, self._theme["is_dark"]))
        for panel in self._panels:
            panel.selected = panel.index == index
            panel.update()
        self._sync_zone_jump_styles()
        self._sync_buttons()
        if reveal:
            self._reveal_selected()

    def _sync_zone_jump_styles(self):
        active_zone = _zone_of(self._selected).key
        dark = self._theme["is_dark"]
        th = self._theme
        for zone in ZONES:
            btn = self._zone_jumps[zone.key]
            accent = zone.accent_dark if dark else zone.accent_light
            if zone.key == active_zone:
                bg = _lerp_color(th["card"], accent, .20 if dark else .13).name()
                btn.setStyleSheet(
                    f"QPushButton#zone_jump {{ color:{accent}; background:{bg}; "
                    f"border:1px solid {accent}; border-radius:8px; padding:0 8px; }}"
                )
            else:
                btn.setStyleSheet(
                    f"QPushButton#zone_jump {{ color:{th['muted']}; background:{th['card']}; "
                    f"border:1px solid {th['border']}; border-radius:8px; padding:0 8px; }}"
                    f"QPushButton#zone_jump:hover {{ color:{accent}; border-color:{accent}; }}"
                )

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
        for banner in self._zone_banners:
            banner.set_theme(th)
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


def _build_parser():
    parser = argparse.ArgumentParser(description="工具栏按钮动效实验台")
    parser.add_argument("--light", action="store_true", help="使用浅色主题")
    parser.add_argument("--shot", nargs="?", const="scan_diff_fx.png", help="离屏保存预览图")
    parser.add_argument("--toolbars", action="store_true", help="直接打开工具栏对比")
    parser.add_argument("--target", choices=TARGETS, default="scan", help="选择特效所在的工具栏按钮")
    parser.add_argument("--variant", type=str.upper,
                        choices=[_variant_code(i) for i in range(len(VARIANTS))], default=None,
                        help="选择方案编号（A–Z；超过 Z 自动扩展为 AA、AB…）")
    parser.add_argument("--zone", choices=[z.key for z in ZONES], default=None,
                        help="定位到指定分区（gpt / gemini / deepseek / claude）")
    return parser


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    parser = _build_parser()
    options = parser.parse_args(argv[1:])
    if options.shot and QtWidgets.QApplication.instance() is None:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(argv[:1])
    _load_preview_fonts()
    win = ScanDiffShowcase(LIGHT if options.light else DARK, target=options.target)
    win.set_view(int(options.toolbars))
    if options.variant is not None:
        win.select_variant(_variant_index(options.variant))
    elif options.zone is not None:
        win.focus_zone(options.zone)
    else:
        win.select_variant(0)
    if options.shot:
        win.set_paused(True)
        win.show()
        app.processEvents()
        if options.zone is not None and options.variant is None:
            win.focus_zone(options.zone)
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
