# ui/qt_main/grad_button.py
"""Qt 版渐变按钮:逐条复刻 Tk `utils/helpers.create_gradient_button` 的绘制。

为什么不用 QSS:Tk 的按钮是 Canvas 自绘的,它的样子里有四件事 QSS 表达不了 ——
  · 彩色「面」比控件四周各小 3/4 物理像素(PADX/PADY = 1.5/2),浮起/沉下都在这个余量里走;
  · 悬停是「整面向白色混 28.3%」(Tk _brighten 顶层档)并浮起 1.6px、扫一道光、落三层阴影;
  · 按下**不变暗**,只是沉下去 1.4px(Tk 只有位移,没有换色);
  · 开头的 emoji 单独画、按符号上提(默认 3px,➕ 不提),和文字留 6px —— QSS 只有一整串文字。
这四件都在这里按 Tk 的同一套数值画。

尺寸约定(这一条最容易错):
  Tk 的 `height=30` 是**物理像素**(Tk 的控件尺寸不随 DPI 缩放,只有字体按磅值缩放),
  所以 Qt 这边一律用 `tk(30)` = 30 ÷ 屏幕缩放 = 24 逻辑像素;字体仍用磅值(9 磅)。
  这样同一台机器上两边的按钮高、字高、内边距逐像素一致。见 `tk()`。

宽度:Tk 的 `_btn_text_width` 有个缓存 bug —— 第一颗按钮是 15 号的 ⚙,之后**所有**按钮
都按 15 号量宽(实测 4 字按钮 153 物理像素、7 字 228)。为了和 Tk 现在的观感一致,这里
按同一条规则量:15 磅、emoji 记 28 逻辑像素、左右合计 18 物理像素。
"""
import math
import time

from PySide6 import QtCore, QtGui, QtWidgets

from ui.qt_main import backdrop, look
from ui.qt_frame_anim import FrameAnim

PADX, PADY = 1.5, 2.0        # Tk:面四周留白(物理像素)
SYM_GAP = 6                  # Tk:图标和文字之间的空隙(物理像素)
# Tk helpers._sym_dy:图标上提几像素(9 号粗体的视觉中心比汉字低);➕ 本身就居中,不提;
# 字号 > 10(「查看历史」那种)也不用提。
SYM_DY_DEFAULT = 3
SYM_DY_BY_SYM = {"➕": 0}
SYM_DY_MAX_PT = 10
SYM_MIN_W = 17               # Tk _SYM_W:回退字形在 Windows 下几乎等宽(物理像素)
MEASURE_PT = 15.0            # Tk 量宽缓存里那颗字体(见模块说明)
TEXT_PAD = 18                # Tk _BTN_TEXT_PAD(左右合计)
MIN_W = 44                   # Tk 下限(物理像素)
EMOJI_W = 28                 # Tk 量 emoji 的占宽换成逻辑像素(35 物理 ÷ 1.25)


def _dpr():
    """屏幕缩放(逻辑像素 → 物理像素)。取不到就当 1。"""
    try:
        app = QtWidgets.QApplication.instance()
        if app is not None:
            scr = app.primaryScreen()
            if scr is not None:
                return max(0.5, float(scr.devicePixelRatio()))
    except Exception:
        pass
    return 1.0


def tk(value):
    """Tk 的物理像素 → Qt 逻辑像素(见模块说明的尺寸约定)。"""
    try:
        return float(value) / _dpr()
    except Exception:
        return float(value)


def _mix(c0, c1, t):
    a, b = QtGui.QColor(c0), QtGui.QColor(c1)
    t = max(0.0, min(1.0, t))
    return QtGui.QColor(int(a.red() + (b.red() - a.red()) * t),
                        int(a.green() + (b.green() - a.green()) * t),
                        int(a.blue() + (b.blue() - a.blue()) * t))


def _bg_of(theme):
    return (theme or {}).get("bg", "#f0f0f0")


def disabled_colors(theme, bg=None):
    """禁用态:面色 tone(容器底, 0.14)、字色 tone(容器底, 0.68)(同 Tk)。"""
    bg = bg or _bg_of(theme)
    return look.tone(bg, 0.14), look.tone(bg, 0.68)


# 开头的 emoji/符号(和 Tk helpers._split_lead_symbol 的字符表一致)
_SYM_CHARS = (set(chr(c) for c in range(0x2190, 0x2200)) |      # 箭头
              set(chr(c) for c in range(0x2300, 0x2400)) |      # 技术符号(⏳ 等)
              set(chr(c) for c in range(0x25A0, 0x27C0)) |      # 几何/杂项符号
              set(chr(c) for c in range(0x2B00, 0x2C00)) |      # 箭头补充
              set(chr(c) for c in range(0x1F000, 0x1FB00)))     # emoji


def split_lead_symbol(text):
    """'🔍 扫描差异' → ('🔍', '扫描差异');开头不是符号就返回 (None, text)。"""
    s = str(text or "")
    if len(s) >= 3 and s[0] in _SYM_CHARS and s[1] == " ":
        return s[0], s[2:]
    return None, s


def _clean(text):
    """去掉变体选择符 U+FE0F(同 Tk:它会被画成一块空白)。"""
    return str(text or "").replace("️", "")


def _sym_dy(sym, font_pt):
    """这个符号在这个字号下要上提几像素(同 Tk helpers._sym_dy,物理像素)。"""
    if float(font_pt) > SYM_DY_MAX_PT:
        return 0.0
    return float(SYM_DY_BY_SYM.get(sym, SYM_DY_DEFAULT))


def measure_width(text, dpr=None):
    """按钮宽度(逻辑像素):复刻 Tk `max(44, 量宽@15磅 + 18)` 那条规则。"""
    dpr = _dpr() if dpr is None else dpr
    s = _clean(text)
    lead, rest = split_lead_symbol(s)
    f = QtGui.QFont("Microsoft YaHei")
    f.setPointSizeF(MEASURE_PT)
    fm = QtGui.QFontMetrics(f)
    if lead and rest:
        # Tk 量的是**整串**(emoji 换成估算宽,emoji 后面的空格照常量) ——
        # 这里按 s[len(lead):] 量,把「📂 浏览...」里那个空格算进去,宽度才对得上。
        adv = EMOJI_W + fm.horizontalAdvance(s[len(lead):])
    else:
        adv = fm.horizontalAdvance(s)
    need = adv + TEXT_PAD / dpr
    return int(round(max(MIN_W / dpr, need)))


class _IconPainter:
    """太阳/月亮图标(同 Tk helpers.make_theme_icon 的几何)。"""

    @staticmethod
    def paint(kind, painter, rect, color):
        S = min(rect.width(), rect.height())
        c = QtCore.QPointF(rect.center())
        p = painter
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        col = QtGui.QColor(color)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(col)
        if kind == "sun":
            r_core = 0.22 * S
            p.drawEllipse(c, r_core, r_core)
            w = max(1.0, round(0.10 * S))
            r0, r1 = 0.32 * S, 0.48 * S
            pen = QtGui.QPen(col, w)
            pen.setCapStyle(QtCore.Qt.RoundCap)
            p.setPen(pen)
            for i in range(8):
                a = math.radians(i * 45)
                p.drawLine(QtCore.QPointF(c.x() + r0 * math.cos(a), c.y() + r0 * math.sin(a)),
                           QtCore.QPointF(c.x() + r1 * math.cos(a), c.y() + r1 * math.sin(a)))
        else:
            # 月牙 = 大圆减掉一个偏移的圆
            pad = 0.09 * S
            big = QtCore.QRectF(rect.center().x() - S / 2 + pad, rect.center().y() - S / 2 + pad,
                                S - 2 * pad, S - 2 * pad)
            path = QtGui.QPainterPath()
            path.addEllipse(big)
            cut = QtGui.QPainterPath()
            off = 0.33 * S
            cut.addEllipse(big.translated(off, -0.14 * S))
            p.fillPath(path.subtracted(cut), col)


class GradientButton(QtWidgets.QPushButton):
    """自绘渐变按钮。接口仍按 QPushButton 用(text/clicked/setEnabled/setFixedSize)。"""

    def __init__(self, text="", kind=None, theme=None, height=30, width=None,
                 font_pt=9.0, bold=True, icon_only=False, icon=None, parent=None,
                 colors=None, click_guard_ms=300):
        super().__init__("", parent)
        # 防连点/误双击（同 Tk create_gradient_button 的 click_guard_ms，默认 300）：
        # 一次点击生效后的这段时间里，新的按下直接忽略，免得「打开日志文件夹」
        # 连开两个资源管理器、📌 连着建/拆浮标。传 0 关掉守卫。
        self._click_guard_ms = max(0, int(click_guard_ms or 0))
        self._click_at = -1e9
        self.clicked.connect(self._mark_click)   # 在构造里第一个连：先记时间，再轮到别人的槽
        self._colors = tuple(colors) if colors else None   # 不传就按 kind 取
        self._text = str(text or "")
        self._kind = look.kind_for(kind) if kind else ""
        self.setProperty("kind", self._kind)      # 外部的按钮键映射仍按这个属性读
        self.setProperty("grad", True)            # 告诉 QSS：高度由我自己的 setFixedHeight 决定
        self._theme = dict(theme or {})
        self._h = float(height)
        self._icon = icon                 # "sun" / "moon" / None
        self._icon_only = bool(icon_only)
        self._font_pt = float(font_pt)
        self._bold = bool(bold)
        self._explicit_w = width
        self._corner_bg = None            # 容器底色(同 Tk canvas bg);None = 用主题 bg
        self._t = 0.0                     # 悬停进度(OutBack 会过冲到 1 出头)
        self._press = 0.0
        self._sweep = -1.0
        # 静态外观位图缓存：动态视频壁纸 60fps 刷整窗时，静止态的十几个按钮不再每帧
        # 重算 QLinearGradient / 3 层投影 / QFontMetrics / drawText，单帧绘制可快 10 倍。
        self._face_cache = None
        self._face_cache_key = None
        f = QtGui.QFont(self.font())
        f.setPointSizeF(self._font_pt)
        f.setBold(self._bold)
        self.setFont(f)
        self.setFixedHeight(int(round(tk(self._h))))
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setFocusPolicy(QtCore.Qt.NoFocus)      # Tk 的 Canvas 按钮键盘焦点不可达
        self._apply_width()
        self._a = FrameAnim(self)
        self._a.setDuration(190)
        self._a.setEasingCurve(QtCore.QEasingCurve.OutBack)
        self._a.valueChanged.connect(self._on_hover)
        self._sw = FrameAnim(self)
        self._sw.setDuration(340)
        self._sw.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        self._sw.valueChanged.connect(self._on_sweep)
        self._sw.finished.connect(self._sweep_done)
        self._pa = FrameAnim(self)
        self._pa.setDuration(90)
        self._pa.valueChanged.connect(self._on_press)

    # ---- 对外 ----
    def text(self):
        return self._text

    def setText(self, text):
        self._text = str(text or "")
        if self._explicit_w is None:
            self._apply_width()
        self.update()

    def set_kind(self, kind):
        self._kind = look.kind_for(kind) if kind else ""
        self.setProperty("kind", self._kind)
        self.update()

    def kind(self):
        return self._kind

    def colors(self):
        if self._colors:
            return self._colors
        return look.KIND_COLORS.get(self._kind or "", look.BTN_NEUTRAL)

    def set_theme(self, theme):
        self._theme = dict(theme or {})
        self.update()

    def set_corner_bg(self, color):
        """四角露出的容器底色(同 Tk create_gradient_button 的 set_corner_bg)。

        按钮坐在底色和主题 bg 不同的容器上时(如底栏的 📌)必须显式给,否则圆角外
        会露出一圈主题底色。传 None 回到主题 bg。
        """
        self._corner_bg = color or None
        self.update()

    def _corner_color(self):
        return self._corner_bg or _bg_of(self._theme)

    def _corner_paint_color(self):
        """四角那块预铺底色怎么画。

        所在窗口有图片背景或动态背景（如设置窗的星空线段背景，或者显式传了 transparent）时给全透明：
        铺实色底的话，圆角外会露出一圈不跟随圆角的矩形方块（纯色窗口上看不出来，后面是照片或星空时很明显）。
        禁用态的面色仍按 _corner_color() 算，不受这里影响 —— 那边要的是一个实色。
        """
        if self._corner_bg == "transparent":
            return QtGui.QColor(0, 0, 0, 0)
        win = self.window()
        if backdrop.is_active_for(win):
            return QtGui.QColor(0, 0, 0, 0)
        bg_fx = getattr(win, "_bg", None)
        if bg_fx is not None and hasattr(bg_fx, "is_off") and not bg_fx.is_off():
            return QtGui.QColor(0, 0, 0, 0)
        return QtGui.QColor(self._corner_color())

    def set_icon(self, icon):
        self._icon = icon
        if self._explicit_w is None:
            self._apply_width()
        self.update()

    def sizeHint(self):
        w = self._explicit_w if self._explicit_w is not None else self._width_now()
        return QtCore.QSize(int(w), int(round(tk(self._h))))

    def minimumSizeHint(self):
        return self.sizeHint()

    # ---- 尺寸 ----
    def _width_now(self):
        if self._icon_only:
            # Tk 实测:⚙(有字形,15 磅)46 物理像素;纯图标按钮(主题 ☀/🌙)44
            # 有像素图标的是 44(主题按钮);只有字形(⚙)的按量宽算成 46
            return int(round(tk(44 if self._icon is not None else 46)))
        return measure_width(self._text)

    def _apply_width(self):
        if self._explicit_w is not None:
            w = max(int(round(self._explicit_w)), self._width_now())
        else:
            w = self._width_now()
        self.setFixedWidth(int(w))

    # ---- 动画 ----
    def _anim(self, anim, target, duration=None, curve=None):
        if duration is not None:
            anim.setDuration(duration)
        if curve is not None:
            anim.setEasingCurve(curve)
        cur = anim.currentValue()
        anim.stop()
        anim.setStartValue(0.0 if cur is None else float(cur))
        anim.setEndValue(float(target))
        anim.start()

    def _on_hover(self, v):
        self._t = float(v)
        self.update()

    def _on_sweep(self, v):
        self._sweep = float(v)
        self.update()

    def _sweep_done(self):
        self._sweep = -1.0
        self.update()

    def _on_press(self, v):
        self._press = float(v)
        self.update()

    def enterEvent(self, e):
        if self.isEnabled():
            # 悬停浮起 190ms OutBack(带回弹);扫光每次进来都从左边重新扫一遍(340ms OutCubic)
            self._anim(self._a, 1.0, 190, QtCore.QEasingCurve.OutBack)
            self._sweep = 0.0
            self._sw.stop()
            self._sw.setStartValue(0.0)
            self._sw.setEndValue(1.0)
            self._sw.start()
        super().enterEvent(e)

    def leaveEvent(self, e):
        # 离开 150ms OutCubic 落回静止(同 Tk);扫光不打断,自己走完
        self._anim(self._a, 0.0, 150, QtCore.QEasingCurve.OutCubic)
        super().leaveEvent(e)

    def _mark_click(self, _checked=False):
        self._click_at = time.perf_counter()

    def _in_click_guard(self):
        ms = self._click_guard_ms
        return bool(ms) and (time.perf_counter() - self._click_at) * 1000.0 < ms

    def mousePressEvent(self, e):
        # 守卫期内的按下整个吞掉：按钮不会进入 down 状态，松手也就不会再发 clicked；
        # 也不播下沉动画（同 Tk：守卫在 on_press 之前就 return）。
        # 只拦真实的鼠标按下；代码里直接 .click() 不走这里，不受影响。
        if e.button() == QtCore.Qt.LeftButton and self._in_click_guard():
            self._swallowed = True
            e.accept()
            return
        self._swallowed = False
        # 按下 90ms 线性沉下去(同 Tk;不变暗)
        self._anim(self._pa, 1.0, 90, QtCore.QEasingCurve.Linear)
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        if getattr(self, "_swallowed", False):
            # 对应的按下被守卫吞了：按钮没沉下去，也就没有"弹回"可播
            self._swallowed = False
            e.accept()
            return
        # 松手 200ms OutBack 弹回静止
        self._anim(self._pa, 0.0, 200, QtCore.QEasingCurve.OutBack)
        super().mouseReleaseEvent(e)

    def changeEvent(self, e):
        if e.type() == QtCore.QEvent.EnabledChange and not self.isEnabled():
            # 同 Tk set_state("disabled"):把动画收干净,不许停在浮起/按下/扫光的样子
            for anim in (getattr(self, "_a", None), getattr(self, "_pa", None),
                         getattr(self, "_sw", None)):
                if anim is not None:
                    anim.stop()
            self._t = 0.0
            self._press = 0.0
            self._sweep = -1.0
        super().changeEvent(e)
        self.update()

    # ---- 绘制 ----
    def _render_face(self, p, dpr, enabled, t, press, corner_color):
        # 四角:同 Tk 的 canvas bg —— 整块先铺容器底色,圆角外露出来的就是它。
        # 不铺的话露出的是 QSS QPushButton 的按钮灰(#e0e0e0),和卡片底色对不上。
        if corner_color.alpha() > 0:
            p.fillRect(self.rect(), corner_color)
        # 浮起 1.6px、按下沉 1.4px(按下时浮起量收掉一半,像真被按下去)
        lift = (-tk(1.6) * min(1.0, t) * (1.0 - press * 0.5) + tk(1.4) * press)
        padx, pady = tk(PADX), tk(PADY)
        r = QtCore.QRectF(padx, pady + lift,
                          self.width() - 2 * padx, self.height() - 2 * pady)
        # Tk:radius = min(8, height // 3)(整除;20 高的 📌 是 6,不是 6.67)
        radius = tk(max(0, min(8, int(self._h) // 3)))
        if enabled:
            c1, c2 = self.colors()
            # 悬停:整面向白混(同 Tk _brighten 的 6 档:顶层 4 档 = 0.30×1.18×4/5 = 28.3%,
            # OutBack 过冲到 5 档时到 35.4%;上限 0.36)
            level = int(round(min(1.0, t / 1.18) * 5))
            k = min(0.36, 0.30 * (1.18 * level / 5.0))
            c1, c2 = _mix(c1, "#ffffff", k), _mix(c2, "#ffffff", k)
            fg = "#ffffff"
        else:
            face, fg = disabled_colors(self._theme, self._corner_color())
            c1 = c2 = face
        p.setPen(QtCore.Qt.NoPen)
        # 投影:三层 (dy, alpha) 常驻(禁用态也有),静止 ×0.4、悬停涨到 1、按下收窄;
        # Tk 把它分成 4 档(round),这里照做。矩形与面同宽同高,只是整体下移 dy。
        sh_lv = int(round(min(1.0, t) * (1.0 - 0.55 * press) * 3))
        kf = 0.4 + 0.6 * (sh_lv / 3.0)
        for dy, a in ((3.6, 20), (2.4, 30), (1.2, 42)):
            p.setBrush(QtGui.QColor(0, 0, 0, int(a * kf)))
            p.drawRoundedRect(r.translated(0.0, tk(dy)), radius, radius)
        # 面:严格竖直渐变(Tk 的 band 是同一列同色;AnimButton 当年画成了斜的)
        g = QtGui.QLinearGradient(r.topLeft(), r.bottomLeft())
        g.setColorAt(0.0, QtGui.QColor(c1))
        g.setColorAt(1.0, QtGui.QColor(c2))
        p.setBrush(QtGui.QBrush(g))
        p.drawRoundedRect(r, radius, radius)
        # 扫光:一条竖直亮带从左扫到右(alpha 上限 44、宽 55%)
        if enabled and self._sweep >= 0.0:
            path = QtGui.QPainterPath()
            path.addRoundedRect(r, radius, radius)
            p.setClipPath(path)
            band_w = r.width() * 0.55
            x = r.left() - r.width() * 1.1 + self._sweep * (r.width() * 2.2)
            band = QtGui.QLinearGradient(x, r.top(), x + band_w, r.top())
            band.setColorAt(0.0, QtGui.QColor(255, 255, 255, 0))
            band.setColorAt(0.5, QtGui.QColor(255, 255, 255, 44))
            band.setColorAt(1.0, QtGui.QColor(255, 255, 255, 0))
            p.setBrush(QtGui.QBrush(band))
            p.drawRect(r)
            p.setClipping(False)
        # 内容(图标 / 文字)
        if self._icon is not None:
            size = tk(22) if not self._icon_only else tk(22)
            icon_rect = QtCore.QRectF(r.center().x() - size / 2, r.center().y() - size / 2,
                                      size, size)
            _IconPainter.paint(self._icon, p, icon_rect, fg)
            return
        self._paint_text(p, r, fg, dpr)

    def paintEvent(self, _e):
        dpr = _dpr()
        enabled = self.isEnabled()
        t = max(0.0, min(1.18, self._t)) if enabled else 0.0
        press = max(0.0, min(1.0, self._press)) if enabled else 0.0
        corner = self._corner_paint_color()
        # 静止态（无悬停/按下/扫光动画）走高分屏位图缓存，避免动态壁纸 60fps 时
        # 几十个按钮每帧都重画渐变、三层投影和文字。
        if t == 0.0 and press == 0.0 and self._sweep < 0.0 and self.width() > 0 and self.height() > 0:
            wdpr = float(self.devicePixelRatioF() or 1.0)
            key = (
                self.width(), self.height(), round(wdpr, 3), round(dpr, 3),
                enabled, self._text, self._kind, self._colors, self._icon,
                self._icon_only, self._h, self._font_pt, self._bold,
                corner.rgba(), self._corner_color(),
                self._theme.get("bg"), self._theme.get("fg"),
                self._theme.get("is_dark"),
            )
            pm = self._face_cache
            if pm is None or key != self._face_cache_key:
                pw = max(1, int(math.ceil(self.width() * wdpr)))
                ph = max(1, int(math.ceil(self.height() * wdpr)))
                pm = QtGui.QPixmap(pw, ph)
                pm.setDevicePixelRatio(wdpr)
                pm.fill(QtCore.Qt.transparent)
                cp = QtGui.QPainter(pm)
                cp.setRenderHint(QtGui.QPainter.Antialiasing, True)
                self._render_face(cp, dpr, enabled, 0.0, 0.0, corner)
                cp.end()
                self._face_cache = pm
                self._face_cache_key = key
            p = QtGui.QPainter(self)
            p.drawPixmap(0, 0, pm)
            p.end()
            return
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        self._render_face(p, dpr, enabled, t, press, corner)
        p.end()

    def _paint_text(self, p, r, fg, dpr):
        text = _clean(self._text)
        lead, rest = split_lead_symbol(text)
        p.setPen(QtGui.QColor(fg))
        p.setFont(self.font())
        fm = QtGui.QFontMetrics(self.font())
        if lead and rest:
            # 图标单独画、按符号上提(9 号粗体:默认 3,➕ 不提;字号 > 10 也不提),
            # 文字跟在 6px 之后(同 Tk draw_content)
            gap = tk(SYM_GAP)
            sym_w = max(tk(SYM_MIN_W), float(fm.horizontalAdvance(lead)))
            rest_w = fm.horizontalAdvance(rest)
            total = sym_w + gap + rest_w
            x0 = r.center().x() - total / 2.0
            up = tk(_sym_dy(lead, self._font_pt))
            p.drawText(QtCore.QRectF(x0, r.top() - up, sym_w + 2, r.height()),
                       QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, lead)
            p.drawText(QtCore.QRectF(x0 + sym_w + gap, r.top(), rest_w + 2, r.height()),
                       QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, rest)
            return
        p.drawText(r, QtCore.Qt.AlignCenter, text)
