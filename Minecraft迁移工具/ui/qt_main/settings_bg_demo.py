# ui/qt_main/settings_bg_demo.py
"""设置窗「背景特效」候选demo —— 四种方案并排/切换看，挑一个再往真设置窗里接。

只覆盖设置窗（用户定的范围），主窗口 / 历史窗不动。

看效果：

    python -m ui.qt_main.settings_bg_demo
    python -m ui.qt_main.settings_bg_demo --light
    python -m ui.qt_main.settings_bg_demo --mode aurora --shot 输出.png

四种：

- aurora 极光渐变：三团缓慢游动的蓝/紫/青光斑（最像"氛围"，不抢内容）
- stars  星点漂浮：几十颗小星缓缓上浮、偶尔一闪（复用星光滑块那套思路）
- glow   边缘呼吸光晕：贴着窗口内缘的一圈呼吸光（最迷幻，最影响阅读）
- static 静止渐变：径向渐变 + 暗角，完全不动（最安全）

卡片按 0.86 不透明度画，模拟真实设置窗里"背景透一点出来"的样子——
文字可读性用这个判断最准。
"""
import math
import random
import sys
import time

from PySide6 import QtCore, QtGui, QtWidgets

_UI = 1.30
_TICK_MS = 33                     # 兜底：拿不到刷新率时按 30fps 跑


def _u(v):
    return int(round(v * _UI))


DARK = {"bg": "#1e1e1e", "card": "#262626", "fg": "#e8e8e8",
        "muted": "#8e8e93", "line": "#3a3a3a",
        "a1": (59, 108, 255), "a2": (139, 92, 246), "a3": (34, 211, 238)}
LIGHT = {"bg": "#f0f0f0", "card": "#ffffff", "fg": "#1b1b1b",
         "muted": "#6b6b70", "line": "#d8d8d8",
         "a1": (80, 130, 255), "a2": (150, 110, 245), "a3": (40, 190, 215)}

MODES = (("aurora", "极光渐变"), ("stars", "星点漂浮"),
         ("glow", "边缘光晕"), ("static", "静止渐变"),
         ("lines", "线段吸引"))


class SettingsBgDemo(QtWidgets.QWidget):
    def __init__(self, theme=DARK, mode="aurora"):
        super().__init__()
        self._theme = theme
        self._mode = mode
        self._t0 = time.perf_counter()
        self._paused = False
        self._intensity = 0.6
        self._card_alpha = 0.0        # 0 = 背景特效直接铺在文字下面（默认）
        self.setWindowTitle("设置窗背景特效 · 候选")
        self.resize(_u(720), _u(520))
        self.setMinimumSize(_u(560), _u(400))

        # 顶部一排切换按钮（真实设置窗不需要这一排，demo 专属）
        bar = QtWidgets.QHBoxLayout()
        bar.setContentsMargins(_u(14), _u(10), _u(14), 0)
        bar.setSpacing(_u(6))
        self._btns = {}
        for key, label in MODES:
            b = QtWidgets.QPushButton(label)
            b.setCheckable(True)
            b.setChecked(key == mode)
            b.clicked.connect(lambda _=False, k=key: self.set_mode(k))
            b.setCursor(QtCore.Qt.PointingHandCursor)
            self._btns[key] = b
            bar.addWidget(b)
        bar.addStretch(1)
        bar.addWidget(QtWidgets.QLabel("强度"))
        self._amp = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self._amp.setRange(0, 100)
        self._amp.setValue(int(self._intensity * 100))
        self._amp.setFixedWidth(_u(80))
        self._amp.valueChanged.connect(self.set_intensity)
        bar.addWidget(self._amp)
        bar.addWidget(QtWidgets.QLabel("卡片底色"))
        self._card = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self._card.setRange(0, 100)
        self._card.setValue(int(self._card_alpha * 100))
        self._card.setFixedWidth(_u(96))
        self._card.valueChanged.connect(self._on_card_alpha)
        bar.addWidget(self._card)
        self._theme_btn = QtWidgets.QPushButton("切浅色")
        self._theme_btn.clicked.connect(self._toggle_theme)
        self._pause_btn = QtWidgets.QPushButton("暂停")
        self._pause_btn.clicked.connect(self._toggle_pause)
        bar.addWidget(self._theme_btn)
        bar.addWidget(self._pause_btn)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(bar)
        lay.addStretch(1)
        self._bar = bar

        self.setMouseTracking(True)
        self._mouse = None            # 窗口内鼠标位置（离开窗口就 None）
        self._arrive = {}             # 每条线被鼠标吸引的强度 0~1（画的时候用）
        self._last_t = None

        # 线段（只在 lines 模式用）
        rnd2 = random.Random(20261130)
        self._segs = []
        for _ in range(150):
            ang = rnd2.uniform(0, math.pi)
            sp = rnd2.uniform(5.0, 15.0)       # 只是「微微飘」，不是横穿屏幕
            hx, hy = rnd2.random(), rnd2.random()
            self._segs.append({
                "x": hx, "y": hy,               # 出生点就是领地中心，否则一开局全在圈外
                "ang": ang, "len": rnd2.uniform(14.0, 40.0),
                "vx": math.cos(ang) * sp, "vy": math.sin(ang) * sp,
                "bx": math.cos(ang) * sp, "by": math.sin(ang) * sp,
                "spin": rnd2.uniform(-1.0, 1.0),
                "hx": hx, "hy": hy,                          # 锚点（领地中心）
                "range": rnd2.uniform(_u(42.0), _u(108.0)),  # 领地半径：只在这个范围内活动
                "trail": [],                                # 最近几帧的位置，画拖尾用
                "wander": rnd2.uniform(-0.35, 0.35),  # 很小的转向，轨迹只是轻微弯
            })
        self._mouse_links = set()      # 被鼠标"牵住"的线段（带迟滞，连线不会一闪一闪）
        self._dist = {}                # 本帧各线段到鼠标的距离，用于"顶替"最远的那条
        self._pairs = {}               # (i, j) -> 距离，线段之间的连线（每个最多 2 条）

        # 星星（只在 stars 模式用）
        rnd = random.Random(20261129)
        # 当背景用的星空：140 颗，大小和闪烁节奏拉开，看起来才有层次
        self._stars = [(rnd.random(), rnd.random(),
                        rnd.uniform(0.4, 2.0) if rnd.random() < 0.9 else rnd.uniform(2.2, 3.0),
                        rnd.uniform(0.0, 6.28), rnd.uniform(0.15, 0.55)) for _ in range(140)]

        self._timer = QtCore.QTimer(self)
        self._timer.setTimerType(QtCore.Qt.PreciseTimer)
        self._interval = _TICK_MS
        self._timer.timeout.connect(self._tick)
        self._apply_style()

    # ---------------- 对外 ----------------
    def set_mode(self, mode):
        self._mode = mode
        for k, b in self._btns.items():
            b.setChecked(k == mode)
        self.update()

    def mode(self):
        return self._mode

    def _on_card_alpha(self, v):
        self._card_alpha = v / 100.0
        self.update()

    def set_intensity(self, v):
        self._intensity = max(0.0, min(1.0, float(v)))
        self.update()

    # ---------------- 计时 ----------------
    def _refresh_hz(self):
        """屏幕刷新率；拿不到就退 60，再夹到 24~240 之间。"""
        hz = 0.0
        try:
            scr = self.screen() or QtGui.QGuiApplication.primaryScreen()
            if scr is not None:
                hz = float(scr.refreshRate())
        except Exception:
            hz = 0.0
        if not (hz and hz > 1.0):
            hz = 60.0
        return max(24.0, min(240.0, hz))

    def _apply_refresh(self):
        """按刷新率重算帧间隔：有 240Hz 就按 240Hz 跑，别浪费屏幕。"""
        hz = self._refresh_hz()
        self._interval = max(3, int(round(1000.0 / hz)))
        self.setWindowTitle("设置窗背景特效 · 候选 · %dHz" % round(hz))
        if self._timer.isActive():
            self._timer.start(self._interval)
        return hz

    def showEvent(self, e):
        self._apply_refresh()
        try:
            wh = self.windowHandle()
            if wh is not None and not getattr(self, "_scr_hooked", False):
                wh.screenChanged.connect(lambda *_: self._apply_refresh())
                self._scr_hooked = True
        except Exception:
            pass
        if not self._timer.isActive() and not self._paused:
            self._timer.start(self._interval)
        super().showEvent(e)

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def mouseMoveEvent(self, e):
        self._mouse = e.position()
        super().mouseMoveEvent(e)

    def leaveEvent(self, e):
        self._mouse = None
        super().leaveEvent(e)

    def _tick(self):
        if not self.isVisible():
            return
        if self._mode == "static":
            self._timer.stop()          # 静止档不需要每帧重画
            return
        now = time.perf_counter()
        dt = 0.0 if self._last_t is None else min(0.05, now - self._last_t)
        self._last_t = now
        if self._mode == "lines":
            self._step_lines(dt)
        self.update()

    # ---------------- 线段场（鼠标吸引 + 线段互连） ----------------
    def _step_lines(self, dt):
        """漂移 → 被鼠标吸引 → 贴身刹车；顺便算出线段之间的连线（每人最多 2 条）。"""
        w, h = max(1, self.width()), max(1, self.height())
        m = self._mouse
        R = _u(120.0)
        self._arrive.clear()
        self._dist.clear()

        for i, sg in enumerate(self._segs):
            # 基础速度缓慢自转：漂移轨迹变成弧线，而不是一条直线跑到底
            wd = sg["wander"] * dt * 0.5
            c, sn = math.cos(wd), math.sin(wd)
            bx, by = sg["bx"], sg["by"]
            sg["bx"], sg["by"] = bx * c - by * sn, bx * sn + by * c

            now = self._now()
            if m is not None:
                dx = m.x() - sg["x"] * w
                dy = m.y() - sg["y"] * h
                d = math.hypot(dx, dy)
                self._dist[i] = d
                linked_now = i in self._mouse_links
                # 迟滞：进来的门槛是 R，已经在圈里的要飘到 1.12R 才考虑松手；
                # 再加 0.22s 的宽限，避免在边界上每帧闪一次
                enter = R * (1.12 if linked_now else 1.0)
                near = d < enter
                if near and not linked_now:
                    # 最多 6 条；满了就只有在"明显更近"时才顶替最远的那条，
                    # 否则第 6/7 条会来回换人，线一直在闪
                    if len(self._mouse_links) < 6:
                        if now - sg.get("link_t0", -9.0) > 1.2:
                            sg["link_t0"] = now
                        self._mouse_links.add(i)
                    else:
                        worst = max(self._mouse_links, key=lambda j: self._dist.get(j, 1e9))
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
                    # 要求：引出来的线很容易断——鼠标离开就松，但给 0.22s 宽限
                    self._mouse_links.discard(i)
                if near:
                    k = 1.0 - d / R
                    self._arrive[i] = k
                    if d < _u(34.0):
                        sg["vx"] *= 0.45             # 贴到鼠标脚下就刹车
                        sg["vy"] *= 0.45
                    elif d > 1.0:
                        pull = k * k * 340.0 * self._intensity   # 有动画感地滑过去（比"黏住"快、比"弹射"慢）
                        sg["vx"] += dx / d * pull * dt
                        sg["vy"] += dy / d * pull * dt
                        want = math.atan2(dy, dx)
                        diff = (want - sg["ang"] + math.pi) % (2 * math.pi) - math.pi
                        sg["ang"] += diff * min(1.0, dt * 1.9) * k
            elif i in self._mouse_links:
                self._mouse_links.discard(i)

            if i in self._mouse_links and m is not None:
                pass                                    # 被牵着：完全听鼠标的
            else:
                # 没被牵住 → 温柔地回自己的锚点：速度直接给定、不累积，所以不会冲过头
                ex = (sg["hx"] - sg["x"]) * w
                ey = (sg["hy"] - sg["y"]) * h
                vx = sg["bx"] * 0.30 + ex * 0.8
                vy = sg["by"] * 0.30 + ey * 0.8
                cap = 9.0                        # 自由状态最多 9px/s：三秒才挪二十几像素
                sp2 = math.hypot(vx, vy)
                if sp2 > cap:
                    vx *= cap / sp2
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
                # 拖尾别拖几百像素：只保留离当前位置 120px 以内的点，否则像一道闪电
                lim = _u(70.0) / max(1, w)
                limy = _u(70.0) / max(1, h)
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

        # 兜底：任何时候都不让连线超过 6 条（正常路径已经在上面按"顶替"控制）
        if len(self._mouse_links) > 6:
            keep = sorted(self._mouse_links, key=lambda i: self._dist.get(i, 1e9))[:6]
            self._mouse_links = set(keep)

        self._pair_skip = getattr(self, "_pair_skip", 0) + 1
        if self._pair_skip % 3 == 1:
            self._update_pairs(w, h)

    def _update_pairs(self, w, h):
        """线段之间也连：距离近就连，每个点最多连 2 条（连过的允许更远，避免抖）。"""
        n = len(self._segs)
        pos = [(sg["x"] * w, sg["y"] * h) for sg in self._segs]
        R_ADD, R_KEEP = _u(52.0), _u(70.0)
        cand = []
        for i in range(n):
            xi, yi = pos[i]
            for j in range(i + 1, n):
                dx = pos[j][0] - xi
                dy = pos[j][1] - yi
                d = math.hypot(dx, dy)
                if d < R_KEEP:
                    cand.append((d, i, j))
        cand.sort(key=lambda t: t[0])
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

    # ---------------- 交互 / 计时 ----------------
    def _now(self):
        return time.perf_counter() - self._t0

    def _toggle_pause(self):
        self._paused = not self._paused
        self._pause_btn.setText("继续" if self._paused else "暂停")
        if self._paused:
            self._timer.stop()
        elif self._mode != "static":
            self._timer.start(self._interval)

    def _toggle_theme(self):
        self._theme = LIGHT if self._theme is DARK else DARK
        self._apply_style()
        self._bg_pm = None                  # 主题变了，背景缓存作废
        self.update()

    def _apply_style(self):
        th = self._theme
        self.setStyleSheet(
            "QWidget{background:%s;color:%s;}"
            "QPushButton{background:%s;border:1px solid %s;border-radius:%dpx;"
            "padding:%dpx %dpx;font-size:%dpx;color:%s;}"
            "QPushButton:hover{border-color:#4a90d9;}"
            "QPushButton:checked{background:#4a90d9;color:#fff;border-color:#4a90d9;}"
            "QLabel{color:%s;font-size:%dpx;}"
            % (th["bg"], th["fg"], th["card"], th["line"], _u(7), _u(4), _u(10),
               _u(11), th["fg"], th["muted"], _u(11)))
        self._theme_btn.setText("切深色" if self._theme is LIGHT else "切浅色")

    # ---------------- 画 ----------------
    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        th = self._theme
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QtGui.QColor(th["bg"]))

        t = self._now()
        if self._mode == "aurora":
            self._paint_aurora(p, w, h, t, th)
        elif self._mode == "stars":
            self._paint_stars(p, w, h, t, th)
        elif self._mode == "glow":
            self._paint_glow(p, w, h, t, th)
        elif self._mode == "lines":
            # 底层（星云 + 星空 + 暗角）变化很慢 → 缓存成一张图；
            # 每帧只贴图 + 画线段，才跟得上高刷新率屏幕。
            self._paint_bg_cached(p, w, h, t, th)
            self._paint_stars(p, w, h, t, th, scale=0.85)   # 星星每帧现画，别缓存
            self._paint_lines(p, w, h, t, th)
        else:
            self._paint_static(p, w, h, th)

        self._paint_mock_card(p, w, h, th)
        p.end()

    def _paint_aurora(self, p, w, h, t, th, scale=1.0):
        """三团大光斑缓慢游动；半径大、透明度低，看着是"氛围"不是"光斑"。"""
        k = self._intensity * scale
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
            g.setColorAt(0.0, QtGui.QColor(col.red(), col.green(), col.blue(), int(70 * k)))
            g.setColorAt(0.55, QtGui.QColor(col.red(), col.green(), col.blue(), int(26 * k)))
            g.setColorAt(1.0, QtGui.QColor(col.red(), col.green(), col.blue(), 0))
            p.setBrush(QtGui.QBrush(g))
            p.drawEllipse(QtCore.QPointF(cx, cy), r, r)

    def _paint_stars(self, p, w, h, t, th, scale=1.0):
        k = self._intensity * scale
        base = QtGui.QColor("#ffffff" if th is DARK else "#33415c")
        p.setPen(QtCore.Qt.NoPen)
        for nx, ny, r, ph, sp in self._stars:
            y = (ny - t * 0.006 * sp) % 1.0
            x = (nx + 0.008 * math.sin(t * 0.4 + ph)) % 1.0
            a = (0.35 + 0.65 * (0.5 + 0.5 * math.sin(t * 0.9 * sp * 4 + ph))) * k
            c = QtGui.QColor(base)
            c.setAlphaF(a * (0.55 if th is DARK else 0.35))
            p.setBrush(c)
            p.drawEllipse(QtCore.QPointF(x * w, y * h), r, r)

    def _paint_vignette(self, p, w, h, th):
        """四周压暗一圈，星空才有"深空"的纵深。"""
        g = QtGui.QRadialGradient(QtCore.QPointF(w * 0.5, h * 0.5), max(w, h) * 0.72)
        g.setColorAt(0.0, QtGui.QColor(0, 0, 0, 0))
        g.setColorAt(0.62, QtGui.QColor(0, 0, 0, 0))
        g.setColorAt(1.0, QtGui.QColor(0, 0, 0, int(120 if th is DARK else 22)))
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QBrush(g))
        p.drawRect(0, 0, w, h)

    def _paint_bg_cached(self, p, w, h, t, th):
        """只把**星云 + 暗角**烘进 QPixmap（它们变化极慢），每 0.35s 重烘一次。

        星星必须每帧现画：缓存在 10Hz 更新时，星星会一格一格"跳"，
        在 240Hz 的动画里看着就像在闪。
        """
        cache = getattr(self, "_bg_pm", None)
        stamp = (w, h, id(th), round(self._intensity, 2))
        stale = (cache is None or cache.size() != QtCore.QSize(w, h)
                 or getattr(self, "_bg_stamp", None) != stamp
                 or t - getattr(self, "_bg_t", -99.0) > 0.35)
        if stale:
            cache = QtGui.QPixmap(max(1, w), max(1, h))
            cache.fill(QtGui.QColor(th["bg"]))
            bp = QtGui.QPainter(cache)
            bp.setRenderHint(QtGui.QPainter.Antialiasing)
            self._paint_aurora(bp, w, h, t, th, scale=0.30 if th is DARK else 0.12)
            self._paint_vignette(bp, w, h, th)
            bp.end()
            self._bg_pm = cache
            self._bg_stamp = stamp
            self._bg_t = t
        p.drawPixmap(0, 0, cache)

    def _paint_glow(self, p, w, h, t, th):
        """贴着内缘的一圈呼吸光：三圈宽而淡的描边叠在一起。"""
        k = self._intensity
        col = QtGui.QColor(*th["a1"])
        breath = 0.55 + 0.45 * math.sin(t * 1.1)
        for i, (inset, width) in enumerate(((_u(4), 14.0), (_u(11), 9.0), (_u(19), 5.0))):
            a = int((46 - i * 13) * k * breath)
            if a <= 0:
                continue
            c = QtGui.QColor(col)
            c.setAlpha(a)
            rr = QtCore.QRectF(inset + width / 2, inset + width / 2,
                               w - (inset + width / 2) * 2, h - (inset + width / 2) * 2)
            pen = QtGui.QPen(c)
            pen.setWidthF(width)
            p.setPen(pen)
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawRoundedRect(rr, 16, 16)

    def _paint_static(self, p, w, h, th):
        """完全不动：径向渐变 + 暗角。"""
        g = QtGui.QRadialGradient(QtCore.QPointF(w * 0.5, h * 0.25), max(w, h) * 0.75)
        c0 = QtGui.QColor(*th["a1"])
        c0.setAlphaF(0.10 * self._intensity)
        c1 = QtGui.QColor(*th["a2"])
        c1.setAlphaF(0.0)
        g.setColorAt(0.0, c0)
        g.setColorAt(1.0, c1)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QBrush(g))
        p.drawRect(0, 0, w, h)
        self._paint_vignette(p, w, h, th)

    def _paint_lines(self, p, w, h, t, th):
        """线段 + 线段互连 + 鼠标连线（被牵住的那几条一直画，不会闪）。"""
        k = self._intensity

        def _c(v):
            return QtGui.QColor(*v) if isinstance(v, (tuple, list)) else QtGui.QColor(v)

        base = _c(th.get("a2", "#4a90d9"))
        acc = _c(th.get("a1", "#7c5cff"))
        m = self._mouse
        p.setRenderHint(QtGui.QPainter.Antialiasing)

        # 背景先铺一层极淡的径向光，鼠标位置有"磁场"的感觉
        if m is not None:
            r = _u(120.0)
            g = QtGui.QRadialGradient(m, r)
            c0 = QtGui.QColor(acc); c0.setAlphaF(0.14 * k)
            c1 = QtGui.QColor(acc); c1.setAlphaF(0.0)
            g.setColorAt(0.0, c0); g.setColorAt(0.5, c0); g.setColorAt(1.0, c1)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QBrush(g))
            p.drawEllipse(m, r, r)
            # 一圈轻微脉动的光边，鼠标停着也有"活着"的感觉
            ring = QtGui.QColor(acc)
            ring.setAlphaF(min(1.0, (0.22 + 0.10 * math.sin(t * 2.4)) * k))
            pr = QtGui.QPen(ring)
            pr.setWidthF(1.2)
            p.setPen(pr)
            p.setBrush(QtCore.Qt.NoBrush)
            rr = _u(46.0) + _u(5.0) * math.sin(t * 1.7)
            p.drawEllipse(m, rr, rr)

            # 引线的"落点"：一颗小光核，不然几条线聚在一处像无头苍蝇
            core = QtGui.QColor("#dfe7ff")
            core.setAlphaF(min(1.0, 0.85 * k))
            cg = QtGui.QRadialGradient(m, _u(9.0))
            c0 = QtGui.QColor(core); c0.setAlphaF(min(1.0, 0.55 * k))
            c1 = QtGui.QColor(core); c1.setAlphaF(0.0)
            cg.setColorAt(0.0, c0); cg.setColorAt(1.0, c1)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QBrush(cg))
            p.drawEllipse(m, _u(9.0), _u(9.0))
            p.setBrush(core)
            p.drawEllipse(m, 2.2, 2.2)

        # 线段之间：细、淡
        lc = QtGui.QColor(base)
        lc.setAlphaF(min(1.0, 0.22 * k))
        pen = QtGui.QPen(lc); pen.setWidthF(0.8)
        p.setPen(pen); p.setBrush(QtCore.Qt.NoBrush)
        max_pair = _u(80.0)
        pair_path = QtGui.QPainterPath()
        for (i, j), d in self._pairs.items():
            if d > max_pair:
                continue                      # 超过阈值的一律不画，避免出现横穿半个窗口的怪线
            pair_path.moveTo(QtCore.QPointF(self._segs[i]["x"] * w, self._segs[i]["y"] * h))
            pair_path.lineTo(QtCore.QPointF(self._segs[j]["x"] * w, self._segs[j]["y"] * h))
        p.setPen(QtGui.QPen(lc, 0.8))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawPath(pair_path)
        # 拖尾（只有被鼠标牵住的才有）
        for i, sg in enumerate(self._segs):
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

        # 线段本体：绝大多数是"没被吸住"的，用一条 QPainterPath 一次性画完；
        # 只有被牵住的那几条（≤10）才单独走三层发光，帧率才压得住。
        cold = QtGui.QPainterPath()
        hot = []
        for i, sg in enumerate(self._segs):
            x, y = sg["x"] * w, sg["y"] * h
            half = sg["len"] / 2.0
            dx, dy = math.cos(sg["ang"]) * half, math.sin(sg["ang"]) * half
            pull = self._arrive.get(i, 0.0)
            if pull > 0.02 or i in self._mouse_links:
                hot.append((i, sg, x, y, dx, dy, pull))
            else:
                cold.moveTo(x - dx, y - dy)
                cold.lineTo(x + dx, y + dy)

        pc = QtGui.QColor(base)
        pc.setAlphaF(min(1.0, 0.34 * k))
        ppen = QtGui.QPen(pc)
        ppen.setWidthF(1.0)
        ppen.setCapStyle(QtCore.Qt.RoundCap)
        p.setPen(ppen)
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawPath(cold)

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
                # 一条"软线"：从线段这头亮、到鼠标那头淡掉，中间带一点弧度，
                # 比一根等宽的硬直线更像被牵着的丝线
                p0 = QtCore.QPointF(x, y)
                dist = math.hypot(m.x() - x, m.y() - y)
                bend = 0.18 * dist * (1 if (i % 2 == 0) else -1)
                mx, my = (x + m.x()) / 2.0, (y + m.y()) / 2.0
                nx, ny = (-(m.y() - y) / max(1.0, dist), (m.x() - x) / max(1.0, dist))
                ctrl = QtCore.QPointF(mx + nx * bend, my + ny * bend)
                # 沿曲线取点：① 按 prog 只画出一部分（"抽丝"）② 顺带算流动光点的位置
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
                a0 = min(1.0, (0.55 + 0.45 * pull) * k) * min(1.0, (t - t0) / 0.14)
                c0 = QtGui.QColor(base); c0.setAlphaF(a0)          # 紫
                c1 = QtGui.QColor(acc); c1.setAlphaF(a0 * 0.85)    # 蓝
                c2 = QtGui.QColor(acc); c2.setAlphaF(0.0)
                g.setColorAt(0.0, c0); g.setColorAt(0.62, c1); g.setColorAt(1.0, c2)
                pen3 = QtGui.QPen(QtGui.QBrush(g), 1.4 + 0.8 * pull)
                pen3.setCapStyle(QtCore.Qt.RoundCap)
                p.setPen(pen3)
                p.setBrush(QtCore.Qt.NoBrush)
                p.drawPath(path)
                # 线段这一头点一颗小光点，像扣住了
                dot = QtGui.QColor(base)          # 端点用紫，跟线头一致
                dot.setAlphaF(min(1.0, (0.55 + 0.35 * pull) * k))
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(dot)
                p.drawEllipse(p0, 1.8 + 1.2 * pull, 1.8 + 1.2 * pull)

                # 沿线跑的一颗小光点：让这条丝线"活"起来（0.9 秒跑一趟）
                uu = ((t - t0) / 0.9) % 1.0
                if uu <= prog:
                    inv = 1.0 - uu
                    fx = inv * inv * p0.x() + 2 * inv * uu * ctrl.x() + uu * uu * m.x()
                    fy = inv * inv * p0.y() + 2 * inv * uu * ctrl.y() + uu * uu * m.y()
                    fp = QtCore.QPointF(fx, fy)
                    halo = QtGui.QColor(acc); halo.setAlphaF(0.55 * a0)
                    p.setBrush(halo)
                    p.drawEllipse(fp, 4.2, 4.2)
                    p.setBrush(QtGui.QColor("#eaf0ff"))
                    p.drawEllipse(fp, 1.5, 1.5)

    def _paint_mock_card(self, p, w, h, th):
        """一张假设置卡（0.86 不透明）：用来判断背景特效会不会干扰读文字。"""
        top = _u(58)
        card = QtCore.QRectF(_u(18), top, w - _u(36), h - top - _u(18))
        c = QtGui.QColor(th["card"])
        c.setAlphaF(self._card_alpha)
        p.setPen(QtGui.QPen(QtGui.QColor(th["line"]), 1.0))
        p.setBrush(c)
        p.drawRoundedRect(card, 12, 12)

        p.setPen(QtGui.QColor(th["fg"]))
        f = self.font()
        f.setPixelSize(_u(15))
        f.setBold(True)
        p.setFont(f)
        p.drawText(QtCore.QRectF(card.left() + _u(16), card.top() + _u(12),
                                 card.width() - _u(32), _u(24)),
                   QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, "⚙ 设置（假内容）")

        f2 = self.font()
        f2.setPixelSize(_u(11))
        f2.setBold(False)
        p.setFont(f2)
        y = card.top() + _u(52)
        rows = (("🎨 外观与启动", "深色 · 中文 · 特效强度：标准"),
                ("🚚 迁移与分类", "覆盖（先备份） · 历史保留 10 份"),
                ("🗂 放大查看", "平滑滚动 · 联网分类：CurseForge + Modrinth"),
                ("🔘 界面按钮", "已隐藏 2 个 · 顺序自定义"),
                ("🚪 后台与退出", "关闭窗口时：每次询问"))
        for title, sub in rows:
            p.setPen(QtGui.QColor(th["fg"]))
            f2.setPixelSize(_u(12))
            p.setFont(f2)
            p.drawText(QtCore.QPointF(card.left() + _u(16), y + _u(14)), title)
            p.setPen(QtGui.QColor(th["muted"]))
            p.drawText(QtCore.QPointF(card.left() + _u(16), y + _u(30)), sub)
            y += _u(46)
            p.setPen(QtGui.QPen(QtGui.QColor(th["line"]), 1.0))
            p.drawLine(QtCore.QPointF(card.left() + _u(16), y - _u(8)),
                       QtCore.QPointF(card.right() - _u(16), y - _u(8)))


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(argv)
    mode = "aurora"
    if "--mode" in argv:
        mode = argv[argv.index("--mode") + 1]
    win = SettingsBgDemo(LIGHT if "--light" in argv else DARK, mode)
    win.show()
    if "--shot" in argv:
        shot = argv[argv.index("--shot") + 1]

        def _grab():
            # 线段场要"跑起来"才有吸引效果：截图前手动推进 1.2 秒物理并放一个鼠标位置
            if win._mode == "lines":
                win._mouse = QtCore.QPointF(win.width() * 0.62, win.height() * 0.46)
                for _ in range(72):
                    win._step_lines(1.0 / 60.0)
            for _ in range(12):
                app.processEvents(QtCore.QEventLoop.AllEvents, 10)
            win.grab().save(shot)
            print("saved", shot)
            app.quit()

        QtCore.QTimer.singleShot(700, _grab)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
