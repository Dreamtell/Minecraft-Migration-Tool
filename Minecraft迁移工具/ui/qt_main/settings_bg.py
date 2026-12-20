# ui/qt_main/settings_bg.py
"""设置窗的动态背景：星云 + 星空 + 漂浮线段，鼠标靠近时引出紫→蓝的软线。

从 `settings_bg_demo.py` 的 `lines` 模式原样搬过来（参数已调定，不要重调），只做两件事：

1. 去掉 demo 专用的滑条 / 按钮 / 假卡片，只留「按给定参数画一帧」；
2. 把「档位」接上 `utils/fx.py`：off / light / standard / full 各自决定线段数、
   星星数、星云强度的倍率。

它**不碰 QWidget、不装定时器**：`SettingsDialog` 负责 show/hide 起停表、
每帧把 dt 和鼠标位置喂进来、再调 `paint()`。这样背景逻辑可以单独测。

原来 demo 里踩过的坑（见 docs/HANDOFF-settings-bg.md 第 5 节）全部保留：
星星每帧现画、连线用"顶替制"、进出有迟滞与宽限、缓存只烘慢变层。
"""
import math
import random

from PySide6 import QtCore, QtGui

# ---- 档位 → 参数（docs/HANDOFF-settings-bg.md 4.2 的建议值） ----
# amp 是 demo 里「强度」滑条的等价物（0.6 = demo 定稿值）。
LEVEL_PARAMS = {
    "off":      {"segs": 0,   "stars": 0,   "aurora": 0.0, "amp": 0.0},
    "light":    {"segs": 60,  "stars": 60,  "aurora": 0.6, "amp": 0.50},
    "standard": {"segs": 150, "stars": 140, "aurora": 1.0, "amp": 0.60},
    "full":     {"segs": 200, "stars": 180, "aurora": 1.4, "amp": 0.80},
}

# 引线 / 星云的三种强调色。Tk 与 utils/theme.py 的调色板里没有 a1/a2，
# 这里保留 demo 调定的值；只有底色跟真实主题走。
_DARK_ACCENT = {"a1": (59, 108, 255), "a2": (139, 92, 246), "a3": (34, 211, 238)}
_LIGHT_ACCENT = {"a1": (80, 130, 255), "a2": (150, 110, 245), "a3": (40, 190, 215)}

_SEED_SEGS = 20261130
_SEED_STARS = 20261129
_CACHE_SECONDS = 0.35          # 慢变层（星云 + 暗角）重烘间隔


def _level(name):
    return name if name in LEVEL_PARAMS else "standard"


class SettingsBg:
    """设置窗背景：一次构造，之后由窗口每帧喂 dt / 鼠标，再调 paint()。"""

    def __init__(self, theme=None, level="standard", scale=1.0):
        self._theme = dict(theme or {})
        self._level = _level(level)
        self._scale = max(0.5, float(scale or 1.0))
        self._t = 0.0                       # 动画时间（秒），由 step() 累加
        self._mouse = None                  # 窗口内鼠标位置（QPointF），离开就 None
        self._arrive = {}                   # 每条线被吸引的强度 0~1
        self._dist = {}                     # 本帧各线段到鼠标的距离
        self._pairs = {}                    # (i, j) -> 距离
        self._mouse_links = set()           # 被牵住的线段下标
        self._segs = []
        self._stars = []
        self._bg_pm = None                  # 慢变层缓存
        self._bg_stamp = None
        self._bg_t = -99.0
        self._rebuild()

    # ------------------------------------------------------------------ 配置
    def set_theme(self, theme):
        """换主题。缓存里带颜色，必须作废。"""
        new = dict(theme or {})
        if new == self._theme:
            return
        self._theme = new
        self.invalidate()

    def set_level(self, level):
        """换特效档位：线段/星星数量与强度都跟着变，需要重建。"""
        level = _level(level)
        if level == self._level:
            return
        self._level = level
        self._rebuild()
        self.invalidate()

    def set_scale(self, scale):
        """屏幕缩放变了（跨屏拖动）。所有设计像素按它换算。"""
        scale = max(0.5, float(scale or 1.0))
        if abs(scale - self._scale) < 1e-3:
            return
        self._scale = scale
        self._rebuild()                     # 领地半径等按新缩放重算
        self.invalidate()

    def invalidate(self):
        """丢掉慢变层缓存（主题/尺寸/档位变了都要调）。"""
        self._bg_pm = None
        self._bg_stamp = None
        self._bg_t = -99.0

    # ------------------------------------------------------------------ 状态
    def level(self):
        return self._level

    def is_off(self):
        return self._level == "off"

    def _u(self, v):
        """设计像素 → 逻辑像素。"""
        return int(round(float(v) * self._scale))

    def _dark(self):
        try:
            from ui.qt_main.look import is_dark
            return bool(is_dark(self._theme))
        except Exception:
            return str(self._theme.get("bg", "#f0f0f0")).lower() in (
                "#2e2e2e", "#1e1e1e", "#252525", "#202020", "#2e2e2e")

    def _palette(self):
        t = self._theme
        dark = self._dark()
        acc = _DARK_ACCENT if dark else _LIGHT_ACCENT
        bg = str(t.get("bg") or ("#2e2e2e" if dark else "#f0f0f0"))
        return {
            "bg": bg,
            "card": str(t.get("entry_bg") or ("#262626" if dark else "#ffffff")),
            "fg": str(t.get("fg") or ("#e8e8e8" if dark else "#1b1b1b")),
            "muted": str(t.get("muted_fg") or ("#8e8e93" if dark else "#6b6b70")),
            "line": str(t.get("border") or ("#3a3a3a" if dark else "#d8d8d8")),
            "dark": dark,
            "a1": acc["a1"], "a2": acc["a2"], "a3": acc["a3"],
        }

    def _params(self):
        return LEVEL_PARAMS[self._level]

    # ------------------------------------------------------------------ 重建
    def _rebuild(self):
        pr = self._params()
        self._segs = self._build_segs(pr["segs"])
        self._stars = self._build_stars(pr["stars"])
        self._mouse_links.clear()
        self._arrive.clear()
        self._dist.clear()
        self._pairs.clear()

    def _build_segs(self, count):
        """线段场。出生点就是领地中心，否则开局一帧全被夹回圈边（坑 5）。"""
        rnd = random.Random(_SEED_SEGS)
        segs = []
        for _ in range(int(count)):
            ang = rnd.uniform(0, math.pi)
            sp = rnd.uniform(5.0, 15.0)      # 只是「微微飘」，不是横穿屏幕
            hx, hy = rnd.random(), rnd.random()
            segs.append({
                "x": hx, "y": hy,
                "ang": ang, "len": rnd.uniform(14.0, 40.0),
                "vx": math.cos(ang) * sp, "vy": math.sin(ang) * sp,
                "bx": math.cos(ang) * sp, "by": math.sin(ang) * sp,
                "spin": rnd.uniform(-1.0, 1.0),
                "hx": hx, "hy": hy,
                "range": rnd.uniform(self._u(42.0), self._u(108.0)),
                "trail": [],
                "wander": rnd.uniform(-0.35, 0.35),
            })
        return segs

    def _build_stars(self, count):
        rnd = random.Random(_SEED_STARS)
        # 90% 细碎、10% 稍大，大小和闪烁节奏拉开才有层次
        return [(rnd.random(), rnd.random(),
                 rnd.uniform(0.4, 2.0) if rnd.random() < 0.9 else rnd.uniform(2.2, 3.0),
                 rnd.uniform(0.0, 6.28), rnd.uniform(0.15, 0.55))
                for _ in range(int(count))]

    # ------------------------------------------------------------------ 每帧
    def step(self, dt, mouse=None, width=0, height=0):
        """推进一帧。dt 是真实经过时间（秒），mouse 是窗口内坐标或 None。"""
        self._t += max(0.0, float(dt or 0.0))
        self._mouse = mouse
        if self.is_off():
            return
        if self._segs:
            self._step_lines(dt, width, height)
        elif mouse is not None:
            # 线段为 0（light 档的下限）时也要清掉残留的连线集合
            self._mouse_links.clear()

    def _step_lines(self, dt, w, h):
        """漂移 → 被鼠标吸引 → 贴身刹车；顺便算出线段之间的连线（每人最多 2 条）。"""
        w, h = max(1, w), max(1, h)
        m = self._mouse
        R = self._u(120.0)
        amp = self._params()["amp"]
        self._arrive.clear()
        self._dist.clear()

        for i, sg in enumerate(self._segs):
            # 基础速度缓慢自转：漂移轨迹变成弧线，而不是一条直线跑到底
            wd = sg["wander"] * dt * 0.5
            c, sn = math.cos(wd), math.sin(wd)
            bx, by = sg["bx"], sg["by"]
            sg["bx"], sg["by"] = bx * c - by * sn, bx * sn + by * c

            now = self._t
            if m is not None:
                dx = m.x() - sg["x"] * w
                dy = m.y() - sg["y"] * h
                d = math.hypot(dx, dy)
                self._dist[i] = d
                linked_now = i in self._mouse_links
                # 迟滞：进来的门槛是 R，已在圈里的要飘到 1.12R 才考虑松手（坑 3）
                enter = R * (1.12 if linked_now else 1.0)
                near = d < enter
                if near and not linked_now:
                    # 最多 6 条；满了就只有在"明显更近"时才顶替最远的那条（坑 2）
                    if len(self._mouse_links) < 6:
                        if now - sg.get("link_t0", -9.0) > 1.2:
                            sg["link_t0"] = now
                        self._mouse_links.add(i)
                    else:
                        worst = max(self._mouse_links,
                                    key=lambda j: self._dist.get(j, 1e9))
                        if d < self._dist.get(worst, 1e9) * 0.90:
                            self._mouse_links.discard(worst)
                            if now - sg.get("link_t0", -9.0) > 1.2:
                                sg["link_t0"] = now
                            self._mouse_links.add(i)
                            near = True
                        else:
                            near = False
                if near:
                    sg["link_t"] = now
                elif linked_now and now - sg.get("link_t", now) > 0.30:
                    self._mouse_links.discard(i)
                if near:
                    k = 1.0 - d / R
                    self._arrive[i] = k
                    if d < self._u(34.0):
                        sg["vx"] *= 0.45             # 贴到鼠标脚下就刹车
                        sg["vy"] *= 0.45
                    elif d > 1.0:
                        pull = k * k * 340.0 * amp   # 有动画感地滑过去
                        sg["vx"] += dx / d * pull * dt
                        sg["vy"] += dy / d * pull * dt
                        want = math.atan2(dy, dx)
                        diff = (want - sg["ang"] + math.pi) % (2 * math.pi) - math.pi
                        sg["ang"] += diff * min(1.0, dt * 1.9) * k
            elif i in self._mouse_links:
                self._mouse_links.discard(i)

            if not (i in self._mouse_links and m is not None):
                # 没被牵住 → 温柔地回自己的锚点：速度直接给定、不累积
                ex = (sg["hx"] - sg["x"]) * w
                ey = (sg["hy"] - sg["y"]) * h
                vx = sg["bx"] * 0.30 + ex * 0.8
                vy = sg["by"] * 0.30 + ey * 0.8
                cap = 9.0                        # 自由状态最多 9px/s
                sp2 = math.hypot(vx, vy)
                if sp2 > cap:
                    vx *= cap / sp2              # 坑 4：除而不是乘
                    vy *= cap / sp2
                sg["vx"], sg["vy"] = vx, vy
            # 锚点自己也缓慢漂（占比很小，看起来是"原地微飘"）
            sg["hx"] += sg["bx"] * dt / w * 0.22
            sg["hy"] += sg["by"] * dt / h * 0.22
            if sg["hx"] < 0.02:
                sg["hx"] += 0.96
            elif sg["hx"] > 0.98:
                sg["hx"] -= 0.96
            if sg["hy"] < 0.02:
                sg["hy"] += 0.96
            elif sg["hy"] > 0.98:
                sg["hy"] -= 0.96
            sp = math.hypot(sg["vx"], sg["vy"])
            cap_sp = 190.0 if i in self._mouse_links else 300.0
            if sp > cap_sp:
                sg["vx"] *= cap_sp / sp
                sg["vy"] *= cap_sp / sp
            sg["x"] += sg["vx"] * dt / w
            sg["y"] += sg["vy"] * dt / h
            # 领地约束：只在自己的圈里活动；被鼠标拽出圈就松开引线
            ddx = (sg["x"] - sg["hx"]) * w
            ddy = (sg["y"] - sg["hy"]) * h
            rr = math.hypot(ddx, ddy)
            if rr > sg["range"]:
                k2 = sg["range"] / max(1.0, rr)
                sg["x"] = sg["hx"] + ddx * k2 / w
                sg["y"] = sg["hy"] + ddy * k2 / h
                self._mouse_links.discard(i)
                self._arrive.pop(i, None)
                sg["vx"] *= 0.2
                sg["vy"] *= 0.2

            if i in self._mouse_links and sp > 60.0:
                tr = sg["trail"]
                tr.append((sg["x"], sg["y"]))
                if len(tr) > 6:
                    tr.pop(0)
                # 拖尾别拖几百像素
                lim = self._u(70.0) / max(1, w)
                limy = self._u(70.0) / max(1, h)
                while len(tr) > 1 and (abs(tr[0][0] - sg["x"]) > lim
                                       or abs(tr[0][1] - sg["y"]) > limy):
                    tr.pop(0)
            elif sg["trail"]:
                sg["trail"].pop(0)
            sg["ang"] += sg["spin"] * dt
            if sg["x"] < -0.02:
                sg["x"] += 1.04
            elif sg["x"] > 1.02:
                sg["x"] -= 1.04
            if sg["y"] < -0.02:
                sg["y"] += 1.04
            elif sg["y"] > 1.02:
                sg["y"] -= 1.04

        # 兜底：任何时候都不让连线超过 6 条
        if len(self._mouse_links) > 6:
            keep = sorted(self._mouse_links, key=lambda i: self._dist.get(i, 1e9))[:6]
            self._mouse_links = set(keep)

        self._pair_skip = getattr(self, "_pair_skip", 0) + 1
        if self._pair_skip % 3 == 1:
            self._update_pairs(w, h)

    def _update_pairs(self, w, h):
        """线段之间也连：距离近就连，每个点最多连 2 条。"""
        n = len(self._segs)
        if n < 2:
            self._pairs = {}
            return
        pos = [(sg["x"] * w, sg["y"] * h) for sg in self._segs]
        R_ADD, R_KEEP = self._u(52.0), self._u(70.0)
        cand = []
        # 格宽取最大保留半径，跨两格的点一定不会连线。满档不再每次算近两万对距离。
        cells = {}
        for j, (x, y) in enumerate(pos):
            cx, cy = math.floor(x / R_KEEP), math.floor(y / R_KEEP)
            for col in (cx - 1, cx, cx + 1):
                for row in (cy - 1, cy, cy + 1):
                    for i in cells.get((col, row), ()):
                        d = math.hypot(x - pos[i][0], y - pos[i][1])
                        if d < R_KEEP:
                            cand.append((d, i, j))
            cells.setdefault((cx, cy), []).append(j)
        cand.sort()  # 等距仍按原来的 (i, j) 顺序挑选，避免连接对象闪变
        deg = [0] * n
        pairs = {}
        for d, i, j in cand:
            if deg[i] >= 2 or deg[j] >= 2:
                continue
            if d < R_ADD or (i, j) in self._pairs:
                pairs[(i, j)] = d
                deg[i] += 1
                deg[j] += 1
        self._pairs = pairs

    # ------------------------------------------------------------------ 画
    def paint(self, p, w, h):
        """把整层背景画到 p 上（坐标从窗口左上角起）。"""
        if self.is_off() or w <= 1 or h <= 1:
            return
        th = self._palette()
        self._paint_bg_cached(p, w, h, self._t, th)
        self._paint_stars(p, w, h, self._t, th, scale=0.85)   # 星星每帧现画（坑 1）
        if self._segs:
            self._paint_lines(p, w, h, self._t, th)

    def _paint_aurora(self, p, w, h, t, th, scale=1.0):
        """三团大光斑缓慢游动；半径大、透明度低，看着是"氛围"不是"光斑"。"""
        k = self._params()["amp"] * scale
        if k <= 0:
            return
        p.setPen(QtCore.Qt.NoPen)
        for i, (key, speed, radius, bx, by) in enumerate((
                ("a1", 0.21, 1.15, 0.26, 0.62),
                ("a2", -0.17, 1.25, 0.72, 0.38),
                ("a3", 0.13, 1.00, 0.52, 0.84))):
            cx = w * (bx + 0.12 * math.sin(t * speed + i * 2.1))
            cy = h * (by + 0.10 * math.cos(t * speed * 0.8 + i * 1.7))
            r = max(w, h) * radius * 0.5
            col = QtGui.QColor(*th[key])
            g = QtGui.QRadialGradient(QtCore.QPointF(cx, cy), r)
            g.setColorAt(0.0, QtGui.QColor(col.red(), col.green(), col.blue(),
                                           int(70 * k)))
            g.setColorAt(0.55, QtGui.QColor(col.red(), col.green(), col.blue(),
                                            int(26 * k)))
            g.setColorAt(1.0, QtGui.QColor(col.red(), col.green(), col.blue(), 0))
            p.setBrush(QtGui.QBrush(g))
            p.drawEllipse(QtCore.QPointF(cx, cy), r, r)

    def _paint_stars(self, p, w, h, t, th, scale=1.0):
        if not self._stars:
            return
        k = self._params()["amp"] * scale
        base = QtGui.QColor("#ffffff" if th["dark"] else "#33415c")
        p.setPen(QtCore.Qt.NoPen)
        for nx, ny, r, ph, sp in self._stars:
            y = (ny - t * 0.006 * sp) % 1.0
            x = (nx + 0.008 * math.sin(t * 0.4 + ph)) % 1.0
            a = (0.35 + 0.65 * (0.5 + 0.5 * math.sin(t * 0.9 * sp * 4 + ph))) * k
            c = QtGui.QColor(base)
            c.setAlphaF(a * (0.80 if th["dark"] else 0.40))
            p.setBrush(c)
            p.drawEllipse(QtCore.QPointF(x * w, y * h), r, r)

    def _paint_vignette(self, p, w, h, th):
        """四周压暗一圈，星空才有"深空"的纵深。"""
        g = QtGui.QRadialGradient(QtCore.QPointF(w * 0.5, h * 0.5), max(w, h) * 0.72)
        g.setColorAt(0.0, QtGui.QColor(0, 0, 0, 0))
        g.setColorAt(0.62, QtGui.QColor(0, 0, 0, 0))
        g.setColorAt(1.0, QtGui.QColor(0, 0, 0, int(64 if th["dark"] else 14)))
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QBrush(g))
        p.drawRect(0, 0, w, h)

    def _paint_bg_cached(self, p, w, h, t, th):
        """只把**星云 + 暗角**烘进 QPixmap（变化极慢），每 0.35s 重烘一次。"""
        cache = self._bg_pm
        stamp = (w, h, th["dark"], round(self._params()["aurora"], 2))
        stale = (cache is None or cache.size() != QtCore.QSize(w, h)
                 or self._bg_stamp != stamp
                 or t - self._bg_t > _CACHE_SECONDS)
        if stale:
            cache = QtGui.QPixmap(max(1, w), max(1, h))
            cache.fill(QtGui.QColor(th["bg"]))
            bp = QtGui.QPainter(cache)
            bp.setRenderHint(QtGui.QPainter.Antialiasing)
            # 星云强度：原来 0.30 几乎看不见，整窗看着像一块死灰（用户反馈）。
            # 调亮后是「深色底上能看出蓝紫渐变」，文字对比度仍够。
            base_scale = 1.05 if th["dark"] else 0.30
            self._paint_aurora(bp, w, h, t, th,
                               scale=base_scale * self._params()["aurora"])
            self._paint_vignette(bp, w, h, th)
            bp.end()
            cache.setDevicePixelRatio(1.0)      # 坑 6：缓存按逻辑像素建，DPR 由窗口负责
            self._bg_pm = cache
            self._bg_stamp = stamp
            self._bg_t = t
        p.drawPixmap(0, 0, cache)

    def _paint_lines(self, p, w, h, t, th):
        """线段 + 线段互连 + 鼠标连线（被牵住的那几条一直画，不会闪）。"""
        k = self._params()["amp"]

        def _c(v):
            return QtGui.QColor(*v) if isinstance(v, (tuple, list)) else QtGui.QColor(v)

        base = _c(th.get("a2", "#4a90d9"))
        acc = _c(th.get("a1", "#7c5cff"))
        m = self._mouse
        p.setRenderHint(QtGui.QPainter.Antialiasing)

        # 背景先铺一层极淡的径向光，鼠标位置有"磁场"的感觉
        if m is not None:
            r = self._u(120.0)
            g = QtGui.QRadialGradient(m, r)
            c0 = QtGui.QColor(acc); c0.setAlphaF(0.14 * k)
            c1 = QtGui.QColor(acc); c1.setAlphaF(0.0)
            g.setColorAt(0.0, c0); g.setColorAt(0.5, c0); g.setColorAt(1.0, c1)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QBrush(g))
            p.drawEllipse(m, r, r)
            # 一圈轻微脉动的光边
            ring = QtGui.QColor(acc)
            ring.setAlphaF(min(1.0, (0.22 + 0.10 * math.sin(t * 2.4)) * k))
            pr = QtGui.QPen(ring)
            pr.setWidthF(1.2)
            p.setPen(pr)
            p.setBrush(QtCore.Qt.NoBrush)
            rr = self._u(46.0) + self._u(5.0) * math.sin(t * 1.7)
            p.drawEllipse(m, rr, rr)

            # 引线的"落点"：一颗小光核
            core = QtGui.QColor("#dfe7ff")
            core.setAlphaF(min(1.0, 0.85 * k))
            cg = QtGui.QRadialGradient(m, self._u(9.0))
            c0 = QtGui.QColor(core); c0.setAlphaF(min(1.0, 0.55 * k))
            c1 = QtGui.QColor(core); c1.setAlphaF(0.0)
            cg.setColorAt(0.0, c0); cg.setColorAt(1.0, c1)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QBrush(cg))
            p.drawEllipse(m, self._u(9.0), self._u(9.0))
            p.setBrush(core)
            p.drawEllipse(m, 2.2, 2.2)

        # 线段之间：细、淡
        lc = QtGui.QColor(base)
        lc.setAlphaF(min(1.0, 0.22 * k))
        max_pair = self._u(80.0)
        # 用批量直线而不是跨全窗的描边路径，避免软件绘制为大量离散短线做路径求交。
        links = []
        for (i, j), d in self._pairs.items():
            if d > max_pair:
                continue          # 超过阈值一律不画，避免横穿半个窗口的怪线
            a, b = self._segs[i], self._segs[j]
            links.append(QtCore.QLineF(a["x"] * w, a["y"] * h, b["x"] * w, b["y"] * h))
        p.setPen(QtGui.QPen(lc, 0.8))
        p.setBrush(QtCore.Qt.NoBrush)
        if links:
            p.drawLines(links)

        # 拖尾（只有被鼠标牵住的才有）
        for sg in self._segs:
            tr = sg["trail"]
            if len(tr) < 2:
                continue
            for j in range(1, len(tr)):
                a = 0.30 * (j / float(len(tr))) ** 1.6 * k
                if a <= 0.004:
                    continue
                tc = QtGui.QColor(acc)
                tc.setAlphaF(a)
                tp = QtGui.QPen(tc)
                tp.setWidthF(1.0 + 1.6 * (j / float(len(tr))))
                tp.setCapStyle(QtCore.Qt.RoundCap)
                p.setPen(tp)
                p.drawLine(QtCore.QPointF(tr[j - 1][0] * w, tr[j - 1][1] * h),
                           QtCore.QPointF(tr[j][0] * w, tr[j][1] * h))

        # 线段本体：没被吸住的一次画完
        cold = []
        hot = []
        for i, sg in enumerate(self._segs):
            x, y = sg["x"] * w, sg["y"] * h
            half = sg["len"] / 2.0
            dx, dy = math.cos(sg["ang"]) * half, math.sin(sg["ang"]) * half
            pull = self._arrive.get(i, 0.0)
            if pull > 0.02 or i in self._mouse_links:
                hot.append((i, sg, x, y, dx, dy, pull))
            else:
                cold.append(QtCore.QLineF(x - dx, y - dy, x + dx, y + dy))

        pc = QtGui.QColor(base)
        pc.setAlphaF(min(1.0, 0.34 * k))
        ppen = QtGui.QPen(pc)
        ppen.setWidthF(1.0)
        ppen.setCapStyle(QtCore.Qt.RoundCap)
        p.setPen(ppen)
        p.setBrush(QtCore.Qt.NoBrush)
        if cold:
            p.drawLines(cold)

        for i, sg, x, y, dx, dy, pull in hot:
            linked = i in self._mouse_links
            a0, a1 = QtCore.QPointF(x - dx, y - dy), QtCore.QPointF(x + dx, y + dy)
            halo = QtGui.QColor(base)
            halo.setAlphaF(min(1.0, (0.055 + 0.20 * pull) * k))
            ph = QtGui.QPen(halo)
            ph.setWidthF(5.0 + 5.0 * pull)
            ph.setCapStyle(QtCore.Qt.RoundCap)
            p.setPen(ph)
            p.drawLine(a0, a1)
            c = QtGui.QColor(base)
            c.setAlphaF(min(1.0, (0.34 + 0.55 * pull) * k))
            pen2 = QtGui.QPen(c)
            pen2.setWidthF(1.0 + 1.1 * pull)
            pen2.setCapStyle(QtCore.Qt.RoundCap)
            p.setPen(pen2)
            p.drawLine(a0, a1)
            if linked and m is not None:
                # 一条"软线"：线段这头亮、到鼠标那头淡掉，中间带一点弧度
                p0 = QtCore.QPointF(x, y)
                dist = math.hypot(m.x() - x, m.y() - y)
                bend = 0.18 * dist * (1 if (i % 2 == 0) else -1)
                mx, my = (x + m.x()) / 2.0, (y + m.y()) / 2.0
                nx, ny = (-(m.y() - y) / max(1.0, dist), (m.x() - x) / max(1.0, dist))
                ctrl = QtCore.QPointF(mx + nx * bend, my + ny * bend)
                # 沿曲线取点：① 按 prog 只画一部分（"抽丝"）② 顺带算流动光点
                t0 = sg.get("link_t0", t)
                prog = max(0.0, min(1.0, (t - t0) / 0.32))
                n = 22
                pts = []
                for si in range(n + 1):
                    u = si / float(n)
                    inv = 1.0 - u
                    pts.append(QtCore.QPointF(
                        inv * inv * p0.x() + 2 * inv * u * ctrl.x() + u * u * m.x(),
                        inv * inv * p0.y() + 2 * inv * u * ctrl.y() + u * u * m.y()))
                cut = max(1, int(round(prog * n)))
                path = QtGui.QPainterPath(pts[0])
                for q in pts[1:cut + 1]:
                    path.lineTo(q)
                # 颜色沿线走：线段一端是紫（a2），靠近鼠标渐变到蓝（a1）
                g = QtGui.QLinearGradient(p0, m)
                aa = min(1.0, (0.55 + 0.45 * pull) * k) * min(1.0, (t - t0) / 0.14)
                c0 = QtGui.QColor(base); c0.setAlphaF(aa)          # 紫
                c1 = QtGui.QColor(acc); c1.setAlphaF(aa * 0.85)    # 蓝
                c2 = QtGui.QColor(acc); c2.setAlphaF(0.0)
                g.setColorAt(0.0, c0); g.setColorAt(0.62, c1); g.setColorAt(1.0, c2)
                pen3 = QtGui.QPen(QtGui.QBrush(g), 1.4 + 0.8 * pull)
                pen3.setCapStyle(QtCore.Qt.RoundCap)
                p.setPen(pen3)
                p.setBrush(QtCore.Qt.NoBrush)
                p.drawPath(path)
                # 线段这一头点一颗小光点，像扣住了
                dot = QtGui.QColor(base)
                dot.setAlphaF(min(1.0, (0.55 + 0.35 * pull) * k))
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(dot)
                p.drawEllipse(p0, 1.8 + 1.2 * pull, 1.8 + 1.2 * pull)

                # 沿线跑的一颗小光点（0.9 秒跑一趟）
                uu = ((t - t0) / 0.9) % 1.0
                if uu <= prog:
                    inv = 1.0 - uu
                    fxp = inv * inv * p0.x() + 2 * inv * uu * ctrl.x() + uu * uu * m.x()
                    fyp = inv * inv * p0.y() + 2 * inv * uu * ctrl.y() + uu * uu * m.y()
                    fp = QtCore.QPointF(fxp, fyp)
                    halo2 = QtGui.QColor(acc); halo2.setAlphaF(0.55 * aa)
                    p.setBrush(halo2)
                    p.drawEllipse(fp, 4.2, 4.2)
                    p.setBrush(QtGui.QColor("#eaf0ff"))
                    p.drawEllipse(fp, 1.5, 1.5)
