# ui/qt_main/buttons_fx_demo.py
"""「🔍 扫描差异」王牌按钮专属设计实验台（4 套方案并排放入真实模组工具栏）。

    python -m ui.qt_main.buttons_fx_demo              # 交互预览
    python -m ui.qt_main.buttons_fx_demo --shot a.png # 离屏出图

每一行都完整还原主界面「🧩 模组清单」工具栏的真实邻居布局：
    [📂 放大查看]  [➕ 添加模组]  ★[🔍 扫描差异]★  [🗑️ 清空清单]  [🔎 检查存在]
并在底部给出一个放大 1.35× 的近距特写台 + 扫描忙态模拟按钮，方便近距离细看纹理细节：
    A · 雷达激光扫描仪（scanner）   深青翡翠底 + 微矩阵底纹 + 青白激光束扫过并点亮差异微光点
    B · 双色差异棱镜（prism）      左翡翠青 / 右电光蓝紫双边比对渐变 + 悬停时对比滑尺跟随光标
    C · 星曜极光徽章（aurora）     深邃玻璃感极光丝绸光流 + 顶部倒角高光 + 精致边框巡游流光
    D · 全息附魔铭牌（holo）       宝石紫青底 + 倾斜全息镭射虹彩随鼠标角度实时折射变色 + 附魔细星
"""

from __future__ import annotations

import math
import sys
import time

from PySide6 import QtCore, QtGui, QtWidgets


def _u(v):
    """设计稿像素 → 屏幕像素（和 look.tk 同一套 1.30 基准）。"""
    try:
        from ui.qt_main.look import tk
        return tk(v)
    except Exception:
        return v * 1.3


DARK = {
    "is_dark": True,
    "bg": "#1e1e1e", "card": "#2b2b2b", "fg": "#ffffff", "muted": "#9aa0a6",
    "border": "#3f3f3f", "accent": "#4a90d9",
}
LIGHT = {
    "is_dark": False,
    "bg": "#f0f0f0", "card": "#ffffff", "fg": "#1b1b1b", "muted": "#5f6368",
    "border": "#cccccc", "accent": "#2f7fd1",
}

VARIANTS = (
    ("scanner", "方案 A · 雷达激光扫描仪",
     "深青翡翠渐变 + 微矩阵底纹 + 柔和青白激光束优雅扫过并短暂点亮「差异微光点」；点击体验脉冲扫描态"),
    ("prism", "方案 B · 双色差异棱镜",
     "左翡翠青（源实例）↔ 右电光蓝紫（目标实例）双边对比；鼠标左右滑动时，棱镜对比分割线实时跟手移动"),
    ("aurora", "方案 C · 星曜极光徽章",
     "类似「开始迁移」的深邃高定质感：克制的极光丝绸光流 + 1px 顶部玻璃倒角 + 精致金属流光细描边"),
    ("holo", "方案 D · 全息附魔铭牌",
     "MC 附魔闪卡灵感：深青宝石底 + 全息虹彩倾斜折射光，鼠标划过实时随角度流转变色 + 细碎附魔星点"),
)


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


def _draw_scan_diff_face(
    p: QtGui.QPainter,
    r: QtCore.QRectF,
    radius: float,
    variant: str,
    phase: float,
    hover: float,
    press: float,
    mouse_u: float,
    mouse_v: float,
    scanning: bool,
    is_dark: bool,
):
    """绘制「🔍 扫描差异」4 套专属方案的按钮本体底面与纹理（位于文字下方）。"""
    path = QtGui.QPainterPath()
    path.addRoundedRect(r, radius, radius)

    w, h = r.width(), r.height()
    hv = _clamp(hover)
    spd_mul = 2.3 if scanning else (1.35 if hv > 0.2 else 1.0)
    t_eff = phase * spd_mul

    # 1) 按方案画基础彩色底面 + 专属纹理（裁在圆角按钮面内部）
    p.save()
    p.setClipPath(path)

    if variant == "scanner":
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

        # 主激光扫描束（左右往返或单向带拖尾扫过）
        cycle = (phase * (0.95 if scanning else 0.42)) % 1.0
        # 扫过 0..0.72，停顿呼吸 0.72..1.0（扫描态则连续不歇）
        u_beam = cycle if scanning else min(1.0, cycle / 0.78)
        beam_active = 1.0 if scanning else (1.0 if cycle < 0.78 else 0.0)
        bx = r.left() - w * 0.20 + u_beam * (w * 1.40)

        if beam_active > 0.0:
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
            if 0.0 <= dist <= w * 0.38 and beam_active > 0.0:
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
        idle_u = 0.50 + 0.18 * math.sin(phase * (2.6 if scanning else 1.15))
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
            (0.25 + 0.35 * math.sin(t_eff * 0.85), 0.35 + 0.25 * math.cos(t_eff * 0.70),
             QtGui.QColor(56, 232, 185, int(92 + 52 * hv)), 0.58),
            (0.75 + 0.32 * math.cos(t_eff * 0.75 + 1.2), 0.65 + 0.25 * math.sin(t_eff * 0.90),
             QtGui.QColor(82, 168, 255, int(88 + 48 * hv)), 0.55),
            (0.50 + 0.38 * math.sin(t_eff * 0.60 + 2.8), 0.50 + 0.20 * math.cos(t_eff * 1.05),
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
        # 方案 D：全息附魔铭牌 —— 宝石绿青底 + 随鼠标角度流转变色的全息镭射闪卡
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
        shift = (phase * (0.55 if scanning else 0.26)) % 1.0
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
            tw = (0.5 + 0.5 * math.sin(phase * (4.2 if scanning else 2.2) + sph)) ** 3.0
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
        flow_ph = (phase * (0.68 if scanning else 0.34)) % 1.0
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


def _make_scan_diff_button(variant: str, theme: dict, height: int = 30,
                           font_pt: float = 9.0, width=None):
    """基于真实 GradientButton 派生的「🔍 扫描差异」王牌按钮原型（尺寸/字体/点击手感与邻居完全齐平）。"""
    from ui.qt_main.grad_button import GradientButton, PADX, PADY, _dpr, tk as _gb_tk

    class _ScanDiffBtn(GradientButton):
        def __init__(self):
            super().__init__(
                text="🔍 扫描差异", kind="add", theme=theme,
                height=height, width=width, font_pt=font_pt, bold=True,
            )
            self._variant = variant
            self._phase = 0.0
            self._mouse_u = 0.5
            self._mouse_v = 0.5
            self._scanning = False
            self._last_t = time.perf_counter()
            self._prec = _PrecGuard()
            self._timer = QtCore.QTimer(self)
            self._timer.setTimerType(QtCore.Qt.PreciseTimer)
            self._timer.timeout.connect(self._tick)
            self.setMouseTracking(True)
            self.destroyed.connect(lambda *_, _p=self._prec: _p.release())

        def set_scanning(self, on: bool):
            self._scanning = bool(on)
            self.setText("⏳ 扫描中…" if self._scanning else "🔍 扫描差异")
            self.update()

        def stop_anim(self):
            self._timer.stop()
            self._prec.release()

        def _sync_timer(self):
            if self.isVisible():
                ms = _frame_ms(self)
                if self._timer.interval() != ms:
                    self._timer.setInterval(ms)
                self._prec.acquire()
                if not self._timer.isActive():
                    self._last_t = time.perf_counter()
                    self._timer.start()
            else:
                self.stop_anim()

        def _tick(self):
            now = time.perf_counter()
            dt = min(0.05, max(1e-4, now - self._last_t))
            self._last_t = now
            self._phase = (self._phase + dt) % 1000.0
            self.update()

        def showEvent(self, e):
            super().showEvent(e)
            self._sync_timer()

        def hideEvent(self, e):
            self.stop_anim()
            super().hideEvent(e)

        def mouseMoveEvent(self, e):
            if self.width() > 0 and self.height() > 0:
                self._mouse_u = _clamp(e.position().x() / float(self.width()))
                self._mouse_v = _clamp(e.position().y() / float(self.height()))
            super().mouseMoveEvent(e)

        def paintEvent(self, _e):
            p = QtGui.QPainter(self)
            p.setRenderHint(QtGui.QPainter.Antialiasing, True)
            dpr = _dpr()
            enabled = self.isEnabled()
            t = max(0.0, min(1.18, self._t)) if enabled else 0.0
            press = max(0.0, min(1.0, self._press)) if enabled else 0.0
            corner = self._corner_paint_color()
            if corner.alpha() > 0:
                p.fillRect(self.rect(), corner)

            lift = (-_gb_tk(1.6) * min(1.0, t) * (1.0 - press * 0.5) + _gb_tk(1.4) * press)
            padx, pady = _gb_tk(PADX), _gb_tk(PADY)
            r = QtCore.QRectF(padx, pady + lift,
                              self.width() - 2 * padx, self.height() - 2 * pady)
            radius = _gb_tk(max(0, min(8, int(self._h) // 3)))

            # 投影（和邻居 GradientButton 保持一致的 3 层柔影）
            p.setPen(QtCore.Qt.NoPen)
            sh_lv = int(round(min(1.0, t) * (1.0 - 0.55 * press) * 3))
            kf = 0.4 + 0.6 * (sh_lv / 3.0)
            for dy, a in ((3.6, 20), (2.4, 30), (1.2, 42)):
                p.setBrush(QtGui.QColor(0, 0, 0, int(a * kf)))
                p.drawRoundedRect(r.translated(0.0, _gb_tk(dy)), radius, radius)

            # 方案专属本体底面 + 纹理
            _draw_scan_diff_face(
                p, r, radius, self._variant, self._phase,
                min(1.0, t), press, self._mouse_u, self._mouse_v,
                self._scanning, bool(self._theme.get("is_dark", True)),
            )

            # 文字 + 极淡 1px 阴影，保证任何光束扫过时文字依然清晰锐利
            self._paint_text(p, r.translated(0.0, 0.8), "#00000055", dpr)
            self._paint_text(p, r, "#ffffff", dpr)
            p.end()

    return _ScanDiffBtn()


class ScanDiffShowcase(QtWidgets.QWidget):
    """把 4 套「🔍 扫描差异」方案并排放入真实模组清单工具栏的对比实验台。"""

    def __init__(self, theme=None):
        super().__init__()
        self._theme = dict(theme or DARK)
        self._scanning = False
        self._scan_btns = []
        self.setWindowTitle("「🔍 扫描差异」王牌按钮 · 4 方案工具栏实景对比")
        self.resize(int(round(_u(900))), int(round(_u(640))))
        self._build()

    def _is_dark(self) -> bool:
        return bool(self._theme.get("is_dark", True))

    def _build(self):
        from ui.qt_main.grad_button import GradientButton

        th = self._theme
        is_dark = self._is_dark()
        bg, card, fg, muted, border, acc = (
            th["bg"], th["card"], th["fg"], th["muted"], th["border"], th["accent"]
        )
        self.setStyleSheet(
            "QWidget{background:%s;color:%s;}"
            "QFrame#rowCard{background:%s;border:1px solid %s;border-radius:%dpx;}"
            "QPushButton{border:1px solid %s;border-radius:%dpx;padding:%dpx %dpx;"
            "background:%s;color:%s;}"
            "QPushButton:hover{border-color:%s;}"
            % (bg, fg, card, border, int(round(_u(10))),
               border, int(round(_u(6))), int(round(_u(4))), int(round(_u(12))),
               card, fg, acc)
        )

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(int(round(_u(16))), int(round(_u(14))),
                                 int(round(_u(16))), int(round(_u(14))))
        outer.setSpacing(int(round(_u(10))))

        # 顶栏标题 + 控制按钮
        top = QtWidgets.QHBoxLayout()
        top.setSpacing(int(round(_u(10))))
        t_col = QtWidgets.QVBoxLayout()
        t_col.setSpacing(int(round(_u(2))))
        title = QtWidgets.QLabel("「🔍 扫描差异」王牌按钮 · 真实模组工具栏实景对比")
        tf = title.font(); tf.setBold(True); tf.setPixelSize(16)
        title.setFont(tf)
        sub = QtWidgets.QLabel("每行都还原真实工具栏邻居，直接滑过 / 点击每行的「🔍 扫描差异」感受手感与辨识度")
        sub.setStyleSheet("color:%s;" % muted)
        t_col.addWidget(title)
        t_col.addWidget(sub)
        top.addLayout(t_col, 1)

        self._scan_toggle = QtWidgets.QPushButton("模拟扫描忙态：关" if not self._scanning else "模拟扫描忙态：开")
        self._scan_toggle.clicked.connect(self._toggle_scanning)
        top.addWidget(self._scan_toggle)

        theme_btn = QtWidgets.QPushButton("切浅色" if is_dark else "切深色")
        theme_btn.clicked.connect(self._toggle_theme)
        top.addWidget(theme_btn)
        outer.addLayout(top)

        self._scan_btns = []

        # 4 行真实模组工具栏（A / B / C / D）
        for vkey, vtitle, vdesc in VARIANTS:
            box = QtWidgets.QFrame()
            box.setObjectName("rowCard")
            bl = QtWidgets.QVBoxLayout(box)
            bl.setContentsMargins(int(round(_u(12))), int(round(_u(9))),
                                  int(round(_u(12))), int(round(_u(9))))
            bl.setSpacing(int(round(_u(6))))

            head = QtWidgets.QHBoxLayout()
            head.setSpacing(int(round(_u(10))))
            h_lbl = QtWidgets.QLabel(vtitle)
            hf = h_lbl.font(); hf.setBold(True); hf.setPixelSize(13)
            h_lbl.setFont(hf)
            h_lbl.setStyleSheet("background:transparent;")
            d_lbl = QtWidgets.QLabel(vdesc)
            d_lbl.setStyleSheet("color:%s;background:transparent;font-size:12px;" % muted)
            head.addWidget(h_lbl)
            head.addWidget(d_lbl, 1)
            bl.addLayout(head)

            # 真实模组工具栏一排 5 颗按钮（左右都是真实 GradientButton）
            bar = QtWidgets.QHBoxLayout()
            bar.setSpacing(int(round(_u(6))))
            bar.setContentsMargins(0, 0, 0, 0)

            b_mag = GradientButton("📂 放大查看", kind="neutral", theme=th, height=30)
            b_add = GradientButton("➕ 添加模组", kind="add", theme=th, height=30)
            b_scan = _make_scan_diff_button(vkey, th, height=30, font_pt=9.0)
            b_clr = GradientButton("🗑️ 清空清单", kind="danger", theme=th, height=30)
            b_chk = GradientButton("🔎 检查存在", kind="neutral", theme=th, height=30)

            for b in (b_mag, b_add, b_scan, b_clr, b_chk):
                b.set_corner_bg(card)
                bar.addWidget(b)
            bar.addStretch(1)

            b_scan.clicked.connect(lambda _c=False, btn=b_scan: self._pulse_one(btn))
            b_scan.set_scanning(self._scanning)
            self._scan_btns.append(b_scan)
            bl.addLayout(bar)
            outer.addWidget(box)

        # 底部：4 套方案 1.35× 放大特写并排细看（无邻居干扰，看清每一条激光/棱镜/星芒细节）
        zoom_box = QtWidgets.QFrame()
        zoom_box.setObjectName("rowCard")
        zl = QtWidgets.QVBoxLayout(zoom_box)
        zl.setContentsMargins(int(round(_u(12))), int(round(_u(9))),
                              int(round(_u(12))), int(round(_u(10))))
        zl.setSpacing(int(round(_u(6))))
        z_head = QtWidgets.QLabel("细节放大特写（鼠标慢慢划过 B 棱镜 / D 全息，看实时跟随与折射效果；点任意一颗试 2 秒扫描态）")
        z_head.setStyleSheet("color:%s;background:transparent;font-size:12px;" % muted)
        zl.addWidget(z_head)

        z_row = QtWidgets.QHBoxLayout()
        z_row.setSpacing(int(round(_u(18))))
        for vkey, vtitle, _vdesc in VARIANTS:
            col = QtWidgets.QVBoxLayout()
            col.setSpacing(int(round(_u(4))))
            zb = _make_scan_diff_button(vkey, th, height=40, font_pt=10.5, width=int(round(_u(148))))
            zb.set_corner_bg(card)
            zb.clicked.connect(lambda _c=False, btn=zb: self._pulse_one(btn))
            zb.set_scanning(self._scanning)
            self._scan_btns.append(zb)
            col.addWidget(zb, 0, QtCore.Qt.AlignHCenter)
            short = QtWidgets.QLabel(vtitle.split("·")[0].strip() + " " + vtitle.split("·")[1].strip())
            short.setStyleSheet("color:%s;background:transparent;font-size:11px;" % muted)
            col.addWidget(short, 0, QtCore.Qt.AlignHCenter)
            z_row.addLayout(col)
        z_row.addStretch(1)
        zl.addLayout(z_row)
        outer.addWidget(zoom_box)

    def _pulse_one(self, btn):
        """点单颗按钮临时演练 2 秒「扫描中…」高频态，再自动还原。"""
        if btn._scanning:
            return
        btn.set_scanning(True)
        QtCore.QTimer.singleShot(2000, lambda b=btn: b.set_scanning(False) if not self._scanning else None)

    def _toggle_scanning(self):
        self._scanning = not self._scanning
        self._scan_toggle.setText("模拟扫描忙态：开" if self._scanning else "模拟扫描忙态：关")
        for b in self._scan_btns:
            b.set_scanning(self._scanning)

    def _stop_all(self):
        for b in self._scan_btns:
            try:
                b.stop_anim()
            except Exception:
                pass

    def _toggle_theme(self):
        self._stop_all()
        self._theme = dict(LIGHT if self._is_dark() else DARK)
        for w in self.findChildren(QtWidgets.QWidget):
            w.deleteLater()
        lay = self.layout()
        if lay is not None:
            QtWidgets.QWidget().setLayout(lay)
        self._scan_btns = []
        self._build()

    def closeEvent(self, ev):
        self._stop_all()
        super().closeEvent(ev)


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(argv)
    win = ScanDiffShowcase(LIGHT if "--light" in argv else DARK)
    win.show()
    win.raise_()
    if "--shot" in argv:
        path = argv[argv.index("--shot") + 1] if len(argv) > argv.index("--shot") + 1 else "scan_diff_fx.png"
        def _pose():
            # 把每个方案调到最具代表性的相位帧，方便截图一眼看清差异
            for b in win._scan_btns:
                b._phase = 1.25
                b.update()
        def _grab():
            win.grab().save(path)
            print("saved", path)
            app.quit()
        QtCore.QTimer.singleShot(80, _pose)
        QtCore.QTimer.singleShot(180, _grab)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
