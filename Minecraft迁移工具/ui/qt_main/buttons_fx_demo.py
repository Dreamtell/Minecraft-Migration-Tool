# ui/qt_main/buttons_fx_demo.py
"""按钮特效实验台：把程序里真实的按钮搬过来，给选中的那颗加特效。

    python -m ui.qt_main.buttons_fx_demo              # 交互
    python -m ui.qt_main.buttons_fx_demo --shot a.png # 离屏出图

四种特效可以叠加，全部画在按钮**上面**的一层透明 overlay 里，
按钮本身（GradientButton / FlipButton）一行代码都不用改：
    glow    悬停光晕（外圈呼吸）
    ripple  点击波纹（从落点扩散，裁在按钮圆角里）
    burst   点击粒子（十来个亮点向外炸开）
    flow    边框流光（一小段高光沿边框跑）
另有 wave：只对「开始迁移」这类 FlipButton 生效（它自带逐字波浪）。
"""

from __future__ import annotations

import math
import random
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
    "bg": "#1e1e1e", "card": "#2e2e2e", "fg": "#ffffff", "muted": "#9aa0a6",
    "accent": "#4a90d9", "a1": (59, 108, 255), "a2": (139, 92, 246),
}
LIGHT = {
    "bg": "#f0f0f0", "card": "#ffffff", "fg": "#1b1b1b", "muted": "#5f6368",
    "accent": "#2f7fd1", "a1": (37, 99, 235), "a2": (124, 58, 237),
}

FX_ALL = ("glow", "ripple", "burst", "flow")


class _Overlay(QtWidgets.QWidget):
    """盖在按钮上的透明层，所有特效都在这儿画。"""

    def __init__(self, host, btn, theme):
        super().__init__(host)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(QtCore.Qt.WA_NoSystemBackground, True)
        self._btn = btn
        self._theme = theme
        self._fx = set()
        self._ripples = []          # [(x, y, t0)]
        self._parts = []            # [(x, y, vx, vy, t0, 颜色)]
        self._flow_phase = 0.0
        self._glow = 0.0
        self._last = time.perf_counter()
        self._timer = QtCore.QTimer(self)
        self._timer.setTimerType(QtCore.Qt.PreciseTimer)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    # ---- 对外 ----
    def fx(self):
        return set(self._fx)

    def set_fx(self, names):
        self._fx = set(n for n in names if n in FX_ALL)
        self._ensure()

    def burst_at(self, pos):
        now = self._now()
        if "ripple" in self._fx:
            self._ripples.append((pos.x(), pos.y(), now))
        if "burst" in self._fx:
            rnd = random.Random(int(now * 1000) & 0xFFFF)
            for _ in range(14):
                ang = rnd.uniform(0.0, math.pi * 2)
                spd = rnd.uniform(_u(90), _u(240))
                self._parts.append((pos.x(), pos.y(),
                                    math.cos(ang) * spd, math.sin(ang) * spd - _u(40),
                                    now, rnd.choice(("#ffffff", "#9ecbff", "#c7b3ff"))))
        self._ensure()

    # ---- 内部 ----
    def _now(self):
        return time.perf_counter()

    def _ensure(self):
        busy = bool(self._ripples or self._parts or "flow" in self._fx or "glow" in self._fx)
        if busy and not self._timer.isActive():
            self._last = self._now()
            self._timer.start()
        elif not busy and self._timer.isActive():
            self._timer.stop()
        self.update()

    def _tick(self):
        now = self._now()
        dt = max(1e-4, now - self._last)
        self._last = now
        self._flow_phase = (self._flow_phase + dt / 1.6) % 1.0
        # 波纹 0.45s、粒子 0.55s 后清掉
        self._ripples = [r for r in self._ripples if now - r[2] < 0.45]
        self._parts = [p for p in self._parts if now - p[4] < 0.55]
        self.update()
        self._ensure()

    def _path(self):
        # 用**自己的**矩形：本控件就是按钮同尺寸的覆盖层，
        # 用 self._btn.geometry() 会带上按钮在父容器里的偏移，裁剪区整体错位。
        rect = QtCore.QRectF(self.rect())
        r = max(_u(6), min(_u(14), rect.height() / 2.0))
        path = QtGui.QPainterPath()
        path.addRoundedRect(rect, r, r)
        return path, rect

    def paintEvent(self, ev):
        if not self._fx:
            return
        now = self._now()
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)

        # 翻面期间按钮会被透视压扁，而波纹/粒子还是按原矩形画的，会有"环比按钮宽"
        # 的错位感。翻面那 320ms 里把特效整体淡出，翻完再回来。
        f = float(getattr(self._btn, "_f", 0.0) or 0.0)
        if 0.0 < f < 1.0:
            if f < 0.15:
                p.setOpacity(1.0 - f / 0.15)
            elif f > 0.85:
                p.setOpacity((f - 0.85) / 0.15)
            else:
                p.setOpacity(0.0)
        path, rect = self._path()
        # 产品里传进来的是 utils.theme 的字典，没有 accent 键，这里兜一个默认蓝
        accent = QtGui.QColor(self._theme.get("accent") or "#4a90d9")

        # 1) 悬停光晕：按钮外面的几圈柔光
        if "glow" in self._fx:
            want = 1.0 if self._btn.underMouse() else 0.0
            rate = 9.0 if want > self._glow else 4.0
            self._glow += (want - self._glow) * min(1.0, 0.12 * rate)
            if self._glow > 0.01:
                breath = 0.72 + 0.28 * math.sin(now * 3.4)
                p.setBrush(QtCore.Qt.NoBrush)
                for i, (pad, alpha, width) in enumerate(((2.0, 46, 8.0), (5.0, 30, 6.0), (9.0, 16, 4.0))):
                    c = QtGui.QColor(accent)
                    c.setAlpha(int(alpha * self._glow * breath))
                    pen = QtGui.QPen(c)
                    pen.setWidthF(width)
                    p.setPen(pen)
                    rr = rect.adjusted(-pad, -pad, pad, pad)
                    p.drawRoundedRect(rr, rr.height() / 2.0, rr.height() / 2.0)

        # 2) 裁到按钮内部：波纹 / 粒子 / 流光都只画在按钮上
        p.save()
        p.setClipPath(path)

        if "flow" in self._fx:
            # 沿边框跑的一小段高光：路径上取 24 个采样点，越靠中间越亮
            length = 0.16
            start = self._flow_phase * (1.0 + length) - length
            p.setBrush(QtCore.Qt.NoBrush)
            for i in range(26):
                frac = start + length * (i / 25.0)
                if frac < 0.0 or frac > 1.0:
                    continue
                pt = path.pointAtPercent(frac)
                k = math.sin(math.pi * (i / 25.0))
                c = QtGui.QColor("#ffffff")
                c.setAlpha(int(150 * k))
                pen = QtGui.QPen(c)
                pen.setWidthF(_u(1.6))
                p.setPen(pen)
                p.drawPoint(pt)

        for x, y, t0 in self._ripples:
            t = min(1.0, (now - t0) / 0.45)
            c = QtGui.QColor("#ffffff")
            c.setAlpha(int(120 * (1.0 - t)))
            pen = QtGui.QPen(c)
            pen.setWidthF(_u(2.0) * (1.0 - 0.5 * t))
            p.setPen(pen)
            p.setBrush(QtCore.Qt.NoBrush)
            rad = _u(6) + t * max(rect.width(), rect.height()) * 0.75
            p.drawEllipse(QtCore.QPointF(x, y), rad, rad)

        p.setPen(QtCore.Qt.NoPen)
        for x, y, vx, vy, t0, col in self._parts:
            t = (now - t0) / 0.55
            c = QtGui.QColor(col)
            c.setAlpha(int(200 * max(0.0, 1.0 - t)))
            p.setBrush(c)
            px = x + vx * t * 0.55
            py = y + vy * t * 0.55 + 0.5 * _u(240) * (t * 0.55) ** 2
            p.drawEllipse(QtCore.QPointF(px, py), _u(1.9), _u(1.9))

        p.restore()
        p.end()


class _Host(QtWidgets.QWidget):
    """按钮 + 覆盖层 + 选中框。"""

    def __init__(self, btn, theme, parent=None):
        super().__init__(parent)
        self._btn = btn
        self._theme = theme
        self._selected = False
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(_u(9), _u(5), _u(9), _u(5))
        lay.addWidget(btn)
        self.setSizePolicy(QtWidgets.QSizePolicy.Fixed, QtWidgets.QSizePolicy.Fixed)
        self._ov = _Overlay(self, btn, theme)
        self._ov.setGeometry(self.rect())
        btn.installEventFilter(self)

    def button(self):
        return self._btn

    def overlay(self):
        return self._ov

    def set_selected(self, on):
        self._selected = bool(on)
        self.update()

    def resizeEvent(self, ev):
        self._ov.setGeometry(self.rect())
        super().resizeEvent(ev)

    def eventFilter(self, obj, ev):
        if obj is self._btn and ev.type() == QtCore.QEvent.MouseButtonPress:
            if ev.button() == QtCore.Qt.LeftButton:
                self._ov.burst_at(ev.position())
        return False

    def paintEvent(self, ev):
        if not self._selected:
            return
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)

        # 翻面期间按钮会被透视压扁，而波纹/粒子还是按原矩形画的，会有"环比按钮宽"
        # 的错位感。翻面那 320ms 里把特效整体淡出，翻完再回来。
        f = float(getattr(self._btn, "_f", 0.0) or 0.0)
        if 0.0 < f < 1.0:
            if f < 0.15:
                p.setOpacity(1.0 - f / 0.15)
            elif f > 0.85:
                p.setOpacity((f - 0.85) / 0.15)
            else:
                p.setOpacity(0.0)
        c = QtGui.QColor(self._theme.get("accent") or "#4a90d9")
        c.setAlpha(170)
        pen = QtGui.QPen(c)
        pen.setStyle(QtCore.Qt.DashLine)
        pen.setWidthF(_u(1.2))
        p.setPen(pen)
        p.setBrush(QtCore.Qt.NoBrush)
        rr = QtCore.QRectF(self.rect()).adjusted(_u(1), _u(1), -_u(1), -_u(1))
        p.drawRoundedRect(rr, _u(10), _u(10))
        p.end()


class ButtonsFxDemo(QtWidgets.QWidget):
    def __init__(self, theme=None):
        super().__init__()
        self._theme = dict(theme or DARK)
        self.setWindowTitle("按钮特效实验台")
        self.resize(_u(720), _u(430))
        self._rows = []
        self._build()

    # ---------------- UI ----------------
    def _build(self):
        from ui.qt_main.flip_button import FlipButton
        from ui.qt_main.grad_button import GradientButton

        th = self._theme
        border = "#3a3a3a" if th is DARK else "#c4c4c4"
        _acc = th.get("accent") or "#4a90d9"
        card = th["card"]
        self.setStyleSheet(
            "QWidget{background:%s;color:%s;}"
            "QRadioButton,QCheckBox{spacing:%dpx;background:transparent;}"
            "QRadioButton::indicator,QCheckBox::indicator{width:%dpx;height:%dpx;"
            "border:1px solid %s;background:%s;}"
            "QRadioButton::indicator{border-radius:%dpx;}"
            "QCheckBox::indicator{border-radius:%dpx;}"
            "QRadioButton::indicator:checked,QCheckBox::indicator:checked{"
            "background:%s;border-color:%s;}"
            "QPushButton{border:1px solid %s;border-radius:%dpx;padding:%dpx %dpx;"
            "background:%s;color:%s;}"
            "QPushButton:hover{border-color:%s;}"
            % (th["bg"], th["fg"], _u(6), _u(13), _u(13), border, card,
               _u(7), _u(4), th["accent"], th["accent"],
               border, _u(6), _u(4), _u(12), card, th["fg"], th["accent"]))

        root = QtWidgets.QHBoxLayout(self)
        root.setContentsMargins(_u(16), _u(14), _u(16), _u(14))
        root.setSpacing(_u(16))

        # 左：按钮清单（每行一个单选 + 真实按钮）
        left = QtWidgets.QVBoxLayout()
        left.setSpacing(_u(2))
        title = QtWidgets.QLabel("程序里真实的按钮")
        f = title.font(); f.setBold(True); f.setPixelSize(15)
        title.setFont(f)
        left.addWidget(title)

        specs = [
            ("开始迁移（FlipButton）", lambda: FlipButton("🚀 开始迁移", dark=(th is DARK))),
            ("添加模组（GradientButton/add）", lambda: GradientButton("添加模组", kind="add", theme=th, height=30)),
            ("清空清单（danger）", lambda: GradientButton("清空清单", kind="danger", theme=th, height=30)),
            ("检查是否存在（neutral）", lambda: GradientButton("检查是否存在", kind="neutral", theme=th, height=30)),
            ("⚙ 设置（tool）", lambda: GradientButton("⚙ 设置", kind="tool", theme=th, height=30)),
        ]
        self._group = QtWidgets.QButtonGroup(self)
        self._group.setExclusive(True)
        for i, (desc, make) in enumerate(specs):
            row = QtWidgets.QHBoxLayout()
            row.setSpacing(_u(8))
            row.setContentsMargins(0, 0, 0, 0)
            radio = QtWidgets.QRadioButton()
            radio.setFixedWidth(_u(18))
            self._group.addButton(radio, i)
            row.addWidget(radio)
            btn = make()
            host = _Host(btn, th)
            host.setFixedWidth(_u(190))
            row.addWidget(host, 0, QtCore.Qt.AlignLeft)
            lab = QtWidgets.QLabel(desc)
            lab.setStyleSheet("color:%s;" % th["muted"])
            row.addWidget(lab, 1)
            wrap = QtWidgets.QWidget()
            wrap.setLayout(row)
            # 行高固定，否则 VBox 会把多余的纵向空间摊到每行之间（看着像没对齐）
            wrap.setSizePolicy(QtWidgets.QSizePolicy.Preferred,
                               QtWidgets.QSizePolicy.Fixed)
            left.addWidget(wrap)
            self._rows.append((radio, host, btn))
            if i == 0:
                self._flip = btn
                btn.clicked.connect(self._preview_flip)
                radio.setChecked(True)
                host.set_selected(True)
        left.addStretch(1)
        root.addLayout(left, 1)

        # 右：特效开关
        right = QtWidgets.QVBoxLayout()
        right.setSpacing(_u(8))
        h = QtWidgets.QLabel("给选中的按钮加")
        f2 = h.font(); f2.setBold(True); f2.setPixelSize(15)
        h.setFont(f2)
        right.addWidget(h)

        self._checks = {}
        for key, label in (("glow", "悬停光晕"), ("ripple", "点击波纹"),
                           ("burst", "点击粒子"), ("flow", "边框流光")):
            cb = QtWidgets.QCheckBox(label)
            cb.stateChanged.connect(self._apply_fx)
            right.addWidget(cb)
            self._checks[key] = cb

        self._wave = QtWidgets.QCheckBox("文字波浪（仅开始迁移）")
        self._wave.setChecked(True)
        self._wave.stateChanged.connect(self._apply_wave)
        right.addWidget(self._wave)

        right.addSpacing(_u(8))
        note = QtWidgets.QLabel("点「开始迁移」本体可以预览翻面；\n"
                                "特效画在按钮上面的一层透明 overlay 里，按钮类本身不改。")
        note.setWordWrap(True)
        note.setStyleSheet("color:%s;" % th["muted"])
        right.addWidget(note)

        right.addStretch(1)
        theme_btn = QtWidgets.QPushButton("切浅色")
        theme_btn.setFixedWidth(_u(96))
        theme_btn.clicked.connect(self._toggle_theme)
        right.addWidget(theme_btn, 0, QtCore.Qt.AlignLeft)
        root.addLayout(right, 0)

        self._group.buttonClicked.connect(self._on_pick)
        self._apply_fx()
        self._apply_wave()

    # ---------------- 逻辑 ----------------
    def _fx_set(self):
        return {k for k, cb in self._checks.items() if cb.isChecked()}

    def _on_pick(self, *_):
        idx = self._group.checkedId()
        for i, (_r, host, _b) in enumerate(self._rows):
            host.set_selected(i == idx)
        self._apply_fx()

    def _apply_fx(self, *_):
        idx = self._group.checkedId()
        names = self._fx_set()
        for i, (_r, host, _b) in enumerate(self._rows):
            host.overlay().set_fx(names if i == idx else set())

    def _preview_flip(self, *_):
        """点「开始迁移」本体 → 翻到红色背面，1.5 秒后翻回正面。"""
        b = getattr(self, "_flip", None)
        if b is None or b.is_back():
            return
        b.flip_to_back("⏳ 迁移中...")
        QtCore.QTimer.singleShot(1500, lambda: b.flip_to_front("🚀 开始迁移"))

    def _apply_wave(self, *_):
        from ui.qt_main.flip_button import FlipButton
        for _r, _host, btn in self._rows:
            if isinstance(btn, FlipButton):
                btn.set_wave(self._wave.isChecked())

    def _toggle_theme(self):
        # 重建比逐个改颜色省事，也顺便验证"换主题后特效还正常"
        self._theme = LIGHT if self._theme is DARK else DARK
        for w in self.findChildren(QtWidgets.QWidget):
            w.deleteLater()
        lay = self.layout()
        if lay is not None:
            QtWidgets.QWidget().setLayout(lay)     # 摘掉旧布局
        self._rows = []
        self._build()


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(argv)
    win = ButtonsFxDemo(LIGHT if "--light" in argv else DARK)
    win.show()
    win.raise_()
    if "--shot" in argv:
        path = argv[argv.index("--shot") + 1] if len(argv) > argv.index("--shot") + 1 else "buttons_fx.png"
        # 勾上全部特效，截一张"全部生效"的图
        for cb in win._checks.values():
            cb.setChecked(True)
        def _paint():
            host = win._rows[0][1]
            ov = host.overlay()
            ov._glow = 1.0
            c = ov._btn.rect().center()
            ov.burst_at(QtCore.QPointF(c.x() - _u(28), c.y()))
        def _grab():
            win.grab().save(path)
            print("saved", path)
            app.quit()
        QtCore.QTimer.singleShot(60, _paint)
        QtCore.QTimer.singleShot(200, _grab)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
