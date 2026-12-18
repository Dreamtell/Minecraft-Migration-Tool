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
from ui import qt_button_icons as icons
from ui.qt_frame_anim import FrameAnim
from ui.qt_scroll_clock import main_list_scrolling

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

    _terrain = None

    def showEvent(self, e):
        super().showEvent(e)
        # 顶栏组装完才有父窗口，按实例绑定，避免依赖翻译后的标题。
        if getattr(self.window(), "chunk_btn", None) is self:
            if self._terrain is None:
                self._terrain = _ChunkTerrain(self)
            self._terrain.sync()

    def hideEvent(self, e):
        icons.forget(self)
        if self._terrain is not None:
            self._terrain.stop()
        super().hideEvent(e)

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
        icons.forget(self)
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

    def _update_decoration(self, now):
        # 即使没有视频，三个空闲按钮也会占用滚动帧预算。相位照常推进，
        # 清单和日志滚动时仅限制装饰重绘，交互和忙态不降频。
        win = self.window()
        if (not self.underMouse() and not self.isDown()
                and not getattr(self, "_holo_scanning", False)
                and not getattr(self, "_radar_scanning", False)
                and main_list_scrolling(win)):
            if now - getattr(self, "_last_decoration", 0.0) < 1 / 30:
                return
        self._last_decoration = now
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
        icons.forget(self)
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
            icons.forget(self)
            # 同 Tk set_state("disabled"):把动画收干净,不许停在浮起/按下/扫光的样子
            for anim in (getattr(self, "_a", None), getattr(self, "_pa", None),
                         getattr(self, "_sw", None)):
                if anim is not None:
                    anim.stop()
            self._t = 0.0
            self._press = 0.0
            self._sweep = -1.0
        super().changeEvent(e)
        if self._terrain is not None and e.type() == QtCore.QEvent.EnabledChange:
            self._terrain.sync()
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
        if enabled and self._terrain is not None:
            c1 = _mix("#176958", "#259977", t)
            c2 = _mix("#102945", "#124862", t)
        elif enabled:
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
        if enabled and self._terrain is not None:
            self._terrain.paint(p, r, radius, t, press)
            return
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
            if enabled:
                return self._icon, icon_rect, fg
            _IconPainter.paint(self._icon, p, icon_rect, fg)
            return
        return self._paint_text(p, r, fg, dpr)

    def paintEvent(self, _e):
        dpr = _dpr()
        enabled = self.isEnabled()
        t = max(0.0, min(1.18, self._t)) if enabled else 0.0
        press = max(0.0, min(1.0, self._press)) if enabled else 0.0
        corner = self._corner_paint_color()
        # 静止态（无悬停/按下/扫光动画）走高分屏位图缓存，避免动态壁纸 60fps 时
        # 几十个按钮每帧都重画渐变、三层投影和文字。
        if ((self._terrain is None or not enabled) and t == 0.0 and press == 0.0 and self._sweep < 0.0
                and self.width() > 0 and self.height() > 0):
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
                self._cached_icon = self._render_face(cp, dpr, enabled, 0.0, 0.0, corner)
                cp.end()
                self._face_cache = pm
                self._face_cache_key = key
            p = QtGui.QPainter(self)
            p.drawPixmap(0, 0, pm)
            if self._cached_icon:
                icons.draw(self, p, *self._cached_icon)
            p.end()
            return
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        icon = self._render_face(p, dpr, enabled, t, press, corner)
        if icon:
            icons.draw(self, p, *icon)
        p.end()

    def _paint_text(self, p, r, fg, dpr):
        text = _clean(self._text)
        lead, rest = icons.split(text)
        p.setPen(QtGui.QColor(fg))
        p.setFont(self.font())
        fm = QtGui.QFontMetrics(self.font())
        if lead and not rest and self.isEnabled():
            size = min(r.height(), tk(24))
            slot = QtCore.QRectF(0, 0, size, size)
            slot.moveCenter(r.center())
            return lead, slot, fg
        if lead and rest:
            # 图标单独画、按符号上提(9 号粗体:默认 3,➕ 不提;字号 > 10 也不提),
            # 文字跟在 6px 之后(同 Tk draw_content)
            gap = tk(SYM_GAP)
            sym_w = max(tk(SYM_MIN_W), float(fm.horizontalAdvance(lead)))
            rest_w = fm.horizontalAdvance(rest)
            total = sym_w + gap + rest_w
            x0 = r.center().x() - total / 2.0
            p.drawText(QtCore.QRectF(x0 + sym_w + gap, r.top(), rest_w + 2, r.height()),
                       QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, rest)
            if self.isEnabled():
                size = min(r.height(), sym_w + gap, tk(26))
                slot = QtCore.QRectF(0, 0, size, size)
                slot.moveCenter(QtCore.QPointF(x0 + sym_w / 2, r.center().y()))
                return lead, slot, fg
            up = tk(_sym_dy(lead, self._font_pt))
            p.drawText(QtCore.QRectF(x0, r.top() - up, sym_w + 2, r.height()),
                       QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, lead)
            return
        p.drawText(r, QtCore.Qt.AlignCenter, text)

    def _paint_scanner_label(self, p, r, dpr):
        # 扫描按钮本身已有高刷时钟，阴影只画文字，图标只画一次。
        self._paint_text(p, r.translated(0.0, 0.8), "#00000055", dpr)
        icon = self._paint_text(p, r, "#ffffff", dpr)
        if icon:
            icons.draw(self, p, *icon, schedule=False)


class _ChunkTerrain(QtCore.QTimer):
    """区块管理的等距地图、浮岛和选区。背景和交互跟随屏幕刷新率。"""

    def __init__(self, button):
        super().__init__(button)
        self.phase = 0.0
        self.clock = QtCore.QElapsedTimer()
        self.tile = QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in
                                    ((-6, 0), (0, -3), (6, 0), (0, 3))])
        self.setTimerType(QtCore.Qt.PreciseTimer)
        self.timeout.connect(self.tick)

    def sync(self):
        from utils import fx
        btn = self.parent()
        running = btn.isVisible() and btn.isEnabled() and fx.current() != "off"
        if running == self.isActive():
            return
        if running:
            from utils import anim
            self.clock.start()
            self.start(anim.frame_ms(btn.window()))
        else:
            self.stop()

    def tick(self):
        elapsed = self.clock.nsecsElapsed()
        self.clock.restart()
        self.phase = (self.phase + elapsed / 3_200_000_000) % 1.0
        self.parent()._update_decoration(time.perf_counter())

    def paint(self, p, r, radius, hover, press):
        btn = self.parent()
        self.sync()
        if not self.isActive():
            hover = press = 0.0
        p.save()
        clip = QtGui.QPainterPath()
        clip.addRoundedRect(r, radius, radius)
        p.setClipPath(clip)
        # 以 30 高的面板为坐标系，格子和小岛一起缩放。
        unit = r.height() / 30
        p.translate(r.left(), r.center().y())
        p.scale(unit, unit)
        width = r.width() / unit
        phase = self.phase if self.isActive() else 0.0
        sweep = btn._sweep if self.isActive() else -1
        self._paint_map(p, width, phase, sweep, hover)
        label = split_lead_symbol(_clean(btn.text()))[1]
        label_w = btn.fontMetrics().horizontalAdvance(label) / unit
        cx = (width - label_w - 26) / 2 + 10
        wave = math.sin(math.tau * icons.hover_seconds(btn) / 3.2)
        self._paint_block(p, cx, wave, hover, press)
        p.restore()
        p.setFont(btn.font())
        rect = QtCore.QRectF(r.left() + (cx + 16) * unit, r.top(), label_w * unit + 2, r.height())
        align = QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter
        p.setPen(QtGui.QColor("#0b2735"))
        p.drawText(rect.translated(0, unit), align, label)
        p.setPen(QtGui.QColor("#ffffff"))
        p.drawText(rect, align, label)

    def _paint_map(self, p, width, phase, sweep, hover):
        cursor = (width + 36) * sweep - 18
        p.setPen(QtGui.QPen(QtGui.QColor(134, 255, 210, 36), 0.6))
        for x in range(-30, int(width) + 31, 12):
            p.drawLine(QtCore.QLineF(x - 30, -15, x + 30, 15))
            p.drawLine(QtCore.QLineF(x - 30, 15, x + 30, -15))
        p.setPen(QtCore.Qt.NoPen)
        for col in range(int(width / 6) + 2):
            x = col * 6
            glow = max(0, 1 - abs(x - cursor) / 18) if sweep >= 0 else 0
            pulse = math.cos(math.tau * (phase - col / 10))
            for side in (-1, 1):
                y = side * (12 - 3 * (col % 2))
                alpha = 28 + 22 * pulse * side + 95 * glow + 25 * hover
                p.setBrush(QtGui.QColor(100, 255, 176, int(alpha)))
                p.drawPolygon(self.tile.translated(x, y))

    def _paint_block(self, p, cx, wave, hover, press):
        p.save()
        p.translate(cx, 0)
        p.setBrush(QtGui.QColor(0, 12, 28, 110))
        p.drawEllipse(QtCore.QRectF(-9, 7, 18, 5))
        p.translate(0, wave * 1.2 - hover * 2 + press * 3)
        # 两层土壤和草皮，共用菱形顶面。
        for y, left, right in ((1, "#cb854a", "#844730"), (-4, "#69cd55", "#289666")):
            for sign, color in ((-1, left), (1, right)):
                p.setBrush(QtGui.QColor(color))
                p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(x, y + dy) for x, dy in
                              ((0, 4), (sign * 9, 0), (sign * 9, 5), (0, 9))]))
        for x, y, color in ((-7, 3, "#f9bb63"), (-4, 5, "#a86437"), (3, 5, "#b36b3d"),
                            (5, 1, "#289666"), (-5, 3, "#69cd55")):
            p.fillRect(QtCore.QRectF(x, y, 2, 2), QtGui.QColor(color))
        p.scale(1.5, 4 / 3)
        p.setBrush(QtGui.QColor("#baff74"))
        p.drawPolygon(self.tile.translated(0, -3))
        p.restore()
        # 用已通过防连点守卫的点击时间驱动碎粒，快速点按也能看到完整反馈。
        burst = (time.perf_counter() - self.parent()._click_at) / 0.42
        if self.isActive() and 0 <= burst < 1:
            p.setBrush(QtGui.QColor(255, 230, 125, int(255 * (1 - burst))))
            for dx, dy in ((-15, -8), (-22, -3), (-17, 6), (12, -10), (13, 4)):
                x = cx + dx * (0.4 + burst)
                y = dy * burst - 20 * burst * (1 - burst)
                p.drawRect(QtCore.QRectF(x, y, 2, 2))
        # 悬停时四角收拢，按下时向外弹开。
        if hover > 0 or press > 0:
            p.setPen(QtGui.QPen(QtGui.QColor(255, 229, 125, int(235 * min(1, hover + press))), 1.4))
            for sx in (-1, 1):
                for sy in (-1, 1):
                    x = cx + sx * (15 - 3 * hover + 2 * press)
                    y = sy * (14 - 3 * hover + 2 * press)
                    p.drawLine(QtCore.QLineF(x, y, x - sx * 3, y))
                    p.drawLine(QtCore.QLineF(x, y, x, y - sy * 3))


class _HoloPrecGuard:
    """HoloGradientButton 悬停/扫描高刷时的定时器精度守卫（纯 Python 对象，destroyed 安全归还）。"""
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


class HoloGradientButton(GradientButton):
    """全息附魔铭牌按钮（方案 D）—— 用于主界面王牌功能「🔍 扫描差异」。

    视觉与交互：
      · 深青宝石 → 靛蓝底面，与普通工具栏渐变按钮同高、同圆角、同三层柔影与点击手感；
      · 倾斜全息镭射虹彩带在渐变面与文字之间持续从左到右无缝流转，悬停时整体提亮并保持
        连续自动扫光（不被鼠标位置打断）；
      · 细碎镭射微斜纹 + 5 颗缓慢呼吸的附魔小星芒 + 全息虹彩细描边；
      · 扫描忙态（set_scanning(True)）时进入高频加速态，禁用态按原规范自动降为哑光灰面；
      · 联动 utils.fx：fx=off 时自动停表定格在优雅静态全息帧；窗口隐藏/不可见时自动停表零耗电。
    """

    def __init__(self, text="", kind="add", theme=None, height=30, width=None,
                 font_pt=9.0, bold=True, parent=None, click_guard_ms=300):
        super().__init__(
            text=text, kind=kind, theme=theme, height=height, width=width,
            font_pt=font_pt, bold=bold, parent=parent, click_guard_ms=click_guard_ms,
        )
        self._holo_shift = 0.25         # 0..1 连续积分的扫光进度（出界回绕，绝无跳变）
        self._holo_star_phase = 0.0     # 连续积分的星芒相位（切换扫描态不跳相）
        self._holo_scanning = False
        self._holo_last = time.perf_counter()
        self._holo_prec = _HoloPrecGuard()
        self._holo_timer = QtCore.QTimer(self)
        self._holo_timer.setTimerType(QtCore.Qt.PreciseTimer)
        self._holo_timer.timeout.connect(self._holo_tick)
        self.destroyed.connect(lambda *_, _p=self._holo_prec: _p.release())

    # ---- 对外状态 ----
    def set_scanning(self, on: bool):
        on = bool(on)
        if on != self._holo_scanning:
            self._holo_scanning = on
            self.sync_fx()
            self.update()

    def is_scanning(self) -> bool:
        return bool(self._holo_scanning)

    def sync_fx(self):
        """按可见性、启用态、悬停/扫描状态与特效档位同步全息动画节拍。"""
        fx_off = False
        try:
            from utils import fx
            fx_off = (fx.current() == "off")
        except Exception:
            pass
        # 扫描忙态期间按钮可能被置为 disabled（防重复点），仍允许保持加速全息动画提示运行中
        want_run = (
            self.isVisible()
            and not fx_off
            and (self.isEnabled() or self._holo_scanning)
        )
        if not want_run:
            if self._holo_timer.isActive():
                self._holo_timer.stop()
            self._holo_prec.release()
            return
        # 悬停或扫描忙态时加 anim.hold() 跑满屏刷新率；待机也用平滑帧率不卡顿
        fast = bool(self._holo_scanning or self._t > 0.01 or self.underMouse())
        try:
            from utils import anim
            ms = max(1, int(anim.frame_ms(self.window())))
        except Exception:
            ms = 8
        if fast:
            self._holo_prec.acquire()
        else:
            self._holo_prec.release()
        if self._holo_timer.interval() != ms:
            self._holo_timer.setInterval(ms)
        if not self._holo_timer.isActive():
            self._holo_last = time.perf_counter()
            self._holo_timer.start()

    def _holo_tick(self):
        if not self.isVisible():
            self.sync_fx()
            return
        now = time.perf_counter()
        dt = min(0.05, max(1e-4, now - self._holo_last))
        self._holo_last = now
        # 用速度增量积分而非 phase * speed：切入/退出扫描忙态时只平滑变速、绝不跳相
        spd = 0.55 if self._holo_scanning else 0.26
        star_spd = 4.2 if self._holo_scanning else 2.2
        self._holo_shift = (self._holo_shift + dt * spd) % 1.0
        self._holo_star_phase = (self._holo_star_phase + dt * star_spd) % (math.tau * 100.0)
        self._update_decoration(now)

    # ---- 事件 ----
    def showEvent(self, e):
        super().showEvent(e)
        self.sync_fx()

    def hideEvent(self, e):
        self._holo_timer.stop()
        self._holo_prec.release()
        super().hideEvent(e)

    def closeEvent(self, e):
        self._holo_timer.stop()
        self._holo_prec.release()
        super().closeEvent(e)

    def enterEvent(self, e):
        super().enterEvent(e)
        self.sync_fx()

    def leaveEvent(self, e):
        super().leaveEvent(e)
        self.sync_fx()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QtCore.QEvent.EnabledChange:
            self.sync_fx()

    # ---- 绘制 ----
    def _is_dark_theme(self) -> bool:
        try:
            return bool(look.is_dark(self._theme))
        except Exception:
            return True

    def _render_holo(self, p, dpr, enabled, t, press, corner_color):
        if corner_color.alpha() > 0:
            p.fillRect(self.rect(), corner_color)

        scanning = self._holo_scanning
        active = enabled or scanning
        hv = max(0.0, min(1.0, t)) if enabled else 0.0
        lift = (-tk(1.6) * hv * (1.0 - press * 0.5) + tk(1.4) * press) if enabled else 0.0
        padx, pady = tk(PADX), tk(PADY)
        r = QtCore.QRectF(padx, pady + lift,
                          self.width() - 2 * padx, self.height() - 2 * pady)
        radius = tk(max(0, min(8, int(self._h) // 3)))

        # 投影：与普通 GradientButton 完全一致的三层柔影
        p.setPen(QtCore.Qt.NoPen)
        sh_lv = int(round(hv * (1.0 - 0.55 * press) * 3))
        kf = 0.4 + 0.6 * (sh_lv / 3.0)
        for dy, a in ((3.6, 20), (2.4, 30), (1.2, 42)):
            p.setBrush(QtGui.QColor(0, 0, 0, int(a * kf)))
            p.drawRoundedRect(r.translated(0.0, tk(dy)), radius, radius)

        if not active:
            # 普通禁用态（非扫描忙态）：沿用统一的哑光禁用色，不花哨
            face, fg = disabled_colors(self._theme, self._corner_color())
            p.setBrush(QtGui.QColor(face))
            p.drawRoundedRect(r, radius, radius)
            self._paint_text(p, r, fg, dpr)
            return

        w, h = r.width(), r.height()
        is_dark = self._is_dark_theme()
        shift = self._holo_shift % 1.0
        star_phase = self._holo_star_phase

        path = QtGui.QPainterPath()
        path.addRoundedRect(r, radius, radius)
        p.save()
        p.setClipPath(path)

        # 1) 宝石青 → 靛蓝底面渐变（悬停向白轻提亮）
        c_top = _mix("#1b7f79" if is_dark else "#1e968f", "#ffffff", 0.14 * hv)
        c_bot = _mix("#2e4896" if is_dark else "#3258b5", "#ffffff", 0.14 * hv)
        bg = QtGui.QLinearGradient(r.topLeft(), r.bottomRight())
        bg.setColorAt(0.0, QtGui.QColor(c_top))
        bg.setColorAt(1.0, QtGui.QColor(c_bot))
        p.setBrush(QtGui.QBrush(bg))
        p.drawRect(r)

        # 2) 全息虹彩带：完整行程 [-0.75, +1.75]（两端均完全移出按钮边缘，回绕 0 像素跳变）
        #    无论平时还是悬停高亮均保持连续自动扫光，悬停时只增强光泽亮度，不被鼠标打断。
        foil_w = w * 0.82
        a_hi = int(68 + 64 * hv + (28 if scanning else 0))
        a_mid = int(42 + 44 * hv)
        core = min(195, int(a_hi * 1.25))
        auto_u = -0.75 + shift * 2.50
        cx = r.left() + w * auto_u
        p.save()
        p.translate(cx, r.center().y())
        p.rotate(-26.0)
        fg_grad = QtGui.QLinearGradient(-foil_w * 0.5, 0.0, foil_w * 0.5, 0.0)
        fg_grad.setColorAt(0.00, QtGui.QColor(120, 255, 220, 0))
        fg_grad.setColorAt(0.22, QtGui.QColor(95, 245, 220, a_mid))
        fg_grad.setColorAt(0.40, QtGui.QColor(145, 200, 255, a_hi))
        fg_grad.setColorAt(0.52, QtGui.QColor(255, 255, 255, core))
        fg_grad.setColorAt(0.65, QtGui.QColor(220, 145, 255, a_hi))
        fg_grad.setColorAt(0.82, QtGui.QColor(255, 210, 140, a_mid))
        fg_grad.setColorAt(1.00, QtGui.QColor(255, 210, 140, 0))
        p.setBrush(QtGui.QBrush(fg_grad))
        p.drawRect(QtCore.QRectF(-foil_w * 0.5, -h * 1.5, foil_w, h * 3.0))
        p.restore()

        # 3) 细腻微斜镭射棱纹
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

        # 4) 5 颗缓慢呼吸的附魔星芒
        stars = (
            (0.14, 0.28, 0.0), (0.31, 0.76, 1.3), (0.64, 0.24, 2.5),
            (0.84, 0.72, 3.8), (0.91, 0.30, 5.1),
        )
        for su, sv, sph in stars:
            tw = (0.5 + 0.5 * math.sin(star_phase + sph)) ** 3.0
            if tw > 0.12:
                sx, sy = r.left() + w * su, r.top() + h * sv
                sr = max(1.8, h * 0.11 * (0.6 + 0.6 * tw))
                sc = QtGui.QColor(255, 255, 255, int((150 + 85 * hv) * tw))
                p.setPen(QtGui.QPen(sc, 1.0))
                p.drawLine(QtCore.QPointF(sx - sr, sy), QtCore.QPointF(sx + sr, sy))
                p.drawLine(QtCore.QPointF(sx, sy - sr), QtCore.QPointF(sx, sy + sr))

        p.restore()

        # 5) 精致全息虹彩内描边
        inset_r = r.adjusted(0.6, 0.6, -0.6, -0.6)
        ir = max(1.0, radius - 0.6)
        eg = QtGui.QLinearGradient(r.topLeft(), r.bottomRight())
        eg.setColorAt(0.0, QtGui.QColor(135, 255, 235, int(105 + 110 * hv)))
        eg.setColorAt(0.5, QtGui.QColor(235, 215, 255, int(115 + 110 * hv)))
        eg.setColorAt(1.0, QtGui.QColor(150, 185, 255, int(105 + 110 * hv)))
        p.setBrush(QtCore.Qt.NoBrush)
        p.setPen(QtGui.QPen(QtGui.QBrush(eg), 1.1))
        p.drawRoundedRect(inset_r, ir, ir)

        # 6) 文字 + 极淡 1px 阴影，保证全息高光滑过时文字依然清晰锐利
        self._paint_scanner_label(p, r, dpr)

    def paintEvent(self, _e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        enabled = self.isEnabled()
        t = max(0.0, min(1.18, self._t)) if enabled else 0.0
        press = max(0.0, min(1.0, self._press)) if enabled else 0.0
        self._render_holo(p, _dpr(), enabled, t, press, self._corner_paint_color())
        p.end()


class RadarGradientButton(GradientButton):
    """雷达激光扫描仪按钮（方案 A）—— 用于主界面顶栏「🩺 崩溃诊断」。

    视觉与交互：
      · 深海青蓝 → 翡翠青底面，与顶栏工具按钮同高、同圆角、同三层柔影与点击手感；
      · 细密雷达矩阵刻度底纹 + 细锐青白激光扫描束（带柔和青绿尾迹）从左向右无缝扫过
        并在扫过后短暂呼吸停顿，扫过处点亮青/琥珀微光检出点；
      · 无论平时还是悬停高亮均保持连续自动扫描，悬停时仅提亮光束与底面并浮起；
      · 完整出界行程确保周期回绕 0 像素跳变，禁用态自动降为哑光灰面并停表；
      · 联动 utils.fx：fx=off 时自动停表；窗口隐藏/不可见时自动停表零耗电。
    """

    def __init__(self, text="", kind="tool", theme=None, height=34, width=None,
                 font_pt=9.0, bold=True, parent=None, click_guard_ms=300):
        super().__init__(
            text=text, kind=kind, theme=theme, height=height, width=width,
            font_pt=font_pt, bold=bold, parent=parent, click_guard_ms=click_guard_ms,
        )
        self._radar_cycle = 0.0         # 0..1 连续积分的雷达扫描周期（两端完全出界，零跳变）
        self._radar_scanning = False
        self._radar_last = time.perf_counter()
        self._radar_prec = _HoloPrecGuard()
        self._radar_timer = QtCore.QTimer(self)
        self._radar_timer.setTimerType(QtCore.Qt.PreciseTimer)
        self._radar_timer.timeout.connect(self._radar_tick)
        self.destroyed.connect(lambda *_, _p=self._radar_prec: _p.release())

    # ---- 对外状态 ----
    def set_scanning(self, on: bool):
        on = bool(on)
        if on != self._radar_scanning:
            self._radar_scanning = on
            self.sync_fx()
            self.update()

    def is_scanning(self) -> bool:
        return bool(self._radar_scanning)

    def sync_fx(self):
        """按可见性、启用态、悬停/忙态与特效档位同步雷达扫描节拍。"""
        fx_off = False
        try:
            from utils import fx
            fx_off = (fx.current() == "off")
        except Exception:
            pass
        want_run = (
            self.isVisible()
            and not fx_off
            and (self.isEnabled() or self._radar_scanning)
        )
        if not want_run:
            if self._radar_timer.isActive():
                self._radar_timer.stop()
            self._radar_prec.release()
            return
        fast = bool(self._radar_scanning or self._t > 0.01 or self.underMouse())
        try:
            from utils import anim
            ms = max(1, int(anim.frame_ms(self.window())))
        except Exception:
            ms = 8
        if fast:
            self._radar_prec.acquire()
        else:
            self._radar_prec.release()
        if self._radar_timer.interval() != ms:
            self._radar_timer.setInterval(ms)
        if not self._radar_timer.isActive():
            self._radar_last = time.perf_counter()
            self._radar_timer.start()

    def _radar_tick(self):
        if not self.isVisible():
            self.sync_fx()
            return
        now = time.perf_counter()
        dt = min(0.05, max(1e-4, now - self._radar_last))
        self._radar_last = now
        spd = 0.85 if self._radar_scanning else 0.38
        self._radar_cycle = (self._radar_cycle + dt * spd) % 1.0
        self._update_decoration(now)

    # ---- 事件 ----
    def showEvent(self, e):
        super().showEvent(e)
        self.sync_fx()

    def hideEvent(self, e):
        self._radar_timer.stop()
        self._radar_prec.release()
        super().hideEvent(e)

    def closeEvent(self, e):
        self._radar_timer.stop()
        self._radar_prec.release()
        super().closeEvent(e)

    def enterEvent(self, e):
        super().enterEvent(e)
        self.sync_fx()

    def leaveEvent(self, e):
        super().leaveEvent(e)
        self.sync_fx()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QtCore.QEvent.EnabledChange:
            self.sync_fx()

    # ---- 绘制 ----
    def _is_dark_theme(self) -> bool:
        try:
            return bool(look.is_dark(self._theme))
        except Exception:
            return True

    def _render_radar(self, p, dpr, enabled, t, press, corner_color):
        if corner_color.alpha() > 0:
            p.fillRect(self.rect(), corner_color)

        scanning = self._radar_scanning
        active = enabled or scanning
        hv = max(0.0, min(1.0, t)) if enabled else 0.0
        lift = (-tk(1.6) * hv * (1.0 - press * 0.5) + tk(1.4) * press) if enabled else 0.0
        padx, pady = tk(PADX), tk(PADY)
        r = QtCore.QRectF(padx, pady + lift,
                          self.width() - 2 * padx, self.height() - 2 * pady)
        radius = tk(max(0, min(8, int(self._h) // 3)))

        # 投影：与普通 GradientButton 完全一致的三层柔影
        p.setPen(QtCore.Qt.NoPen)
        sh_lv = int(round(hv * (1.0 - 0.55 * press) * 3))
        kf = 0.4 + 0.6 * (sh_lv / 3.0)
        for dy, a in ((3.6, 20), (2.4, 30), (1.2, 42)):
            p.setBrush(QtGui.QColor(0, 0, 0, int(a * kf)))
            p.drawRoundedRect(r.translated(0.0, tk(dy)), radius, radius)

        if not active:
            face, fg = disabled_colors(self._theme, self._corner_color())
            p.setBrush(QtGui.QColor(face))
            p.drawRoundedRect(r, radius, radius)
            self._paint_text(p, r, fg, dpr)
            return

        w, h = r.width(), r.height()
        is_dark = self._is_dark_theme()
        cycle = self._radar_cycle % 1.0

        path = QtGui.QPainterPath()
        path.addRoundedRect(r, radius, radius)
        p.save()
        p.setClipPath(path)

        # 1) 方案 A 底面：深海青蓝 → 翡翠青（悬停向白轻提亮）
        top_c = _mix("#0c7c73" if is_dark else "#0e8e84", "#ffffff", 0.16 * hv)
        bot_c = _mix("#095566" if is_dark else "#0a687c", "#ffffff", 0.16 * hv)
        bg = QtGui.QLinearGradient(r.topLeft(), r.bottomLeft())
        bg.setColorAt(0.0, QtGui.QColor(top_c))
        bg.setColorAt(1.0, QtGui.QColor(bot_c))
        p.setBrush(QtGui.QBrush(bg))
        p.drawRect(r)

        # 2) 微弱雷达矩阵刻度底纹（科技感但不抢文字）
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

        # 3) 主激光扫描束（带柔和青绿拖尾）
        #    行程 [-0.15*w, +1.50*w]：起点前置辉光在左边界外，终点拖尾(0.38*w)及检出点余晖
        #    均完全离开右边界，保证跨 1.0→0.0 循环边界 0 像素跳变。
        sweep_end = 1.0 if scanning else 0.80
        if cycle < sweep_end:
            u_beam = cycle / sweep_end
            bx = r.left() - w * 0.15 + u_beam * (w * 1.65)
            tail_w = w * 0.34
            lead_w = w * 0.06
            tg = QtGui.QLinearGradient(bx - tail_w, r.top(), bx + lead_w, r.top())
            tg.setColorAt(0.00, QtGui.QColor(72, 255, 224, 0))
            tg.setColorAt(0.72, QtGui.QColor(72, 255, 224, int(52 + 34 * hv + (28 if scanning else 0))))
            tg.setColorAt(0.92, QtGui.QColor(225, 255, 250, int(115 + 45 * hv)))
            tg.setColorAt(1.00, QtGui.QColor(225, 255, 250, 0))
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QBrush(tg))
            p.drawRect(QtCore.QRectF(bx - tail_w, r.top(), tail_w + lead_w, h))

            # 细锐激光核心线
            core_pen = QtGui.QPen(QtGui.QColor(220, 255, 252, int(170 + 60 * hv)), max(1.2, h * 0.05))
            p.setPen(core_pen)
            p.drawLine(QtCore.QPointF(bx, r.top()), QtCore.QPointF(bx, r.bottom()))

            # 4) 检出微光点：激光刚扫过时短暂亮起的青/琥珀点（象征检测到崩溃线索）
            blips = (
                (0.22, 0.26, QtGui.QColor(130, 255, 215)),
                (0.46, 0.74, QtGui.QColor(255, 214, 102)),
                (0.74, 0.30, QtGui.QColor(130, 255, 215)),
                (0.86, 0.68, QtGui.QColor(255, 160, 122)),
            )
            p.setPen(QtCore.Qt.NoPen)
            fade_span = w * 0.38
            for bu, bv, bcol in blips:
                px = r.left() + w * bu
                py = r.top() + h * bv
                dist = bx - px
                if 0.0 <= dist <= fade_span:
                    k = (1.0 - dist / fade_span) ** 1.6
                    halo = QtGui.QColor(bcol)
                    halo.setAlpha(int(110 * k))
                    p.setBrush(halo)
                    rad_h = h * 0.14 * (0.7 + 0.5 * (1.0 - k))
                    p.drawEllipse(QtCore.QPointF(px, py), rad_h, rad_h)
                    core_c = QtGui.QColor(255, 255, 255, int(225 * k))
                    p.setBrush(core_c)
                    rad_c = max(1.2, h * 0.05)
                    p.drawEllipse(QtCore.QPointF(px, py), rad_c, rad_c)

        # 5) 顶边 1px 亮青高光
        p.fillRect(QtCore.QRectF(r.left(), r.top(), w, 1.0),
                   QtGui.QColor(160, 255, 245, int(75 + 60 * hv)))

        p.restore()

        # 6) 精致雷达青光内描边
        inset_r = r.adjusted(0.6, 0.6, -0.6, -0.6)
        ir = max(1.0, radius - 0.6)
        edge = QtGui.QColor(115, 255, 235, int(95 + 115 * hv + (40 if scanning else 0)))
        p.setBrush(QtCore.Qt.NoBrush)
        p.setPen(QtGui.QPen(edge, 1.0))
        p.drawRoundedRect(inset_r, ir, ir)

        # 7) 文字 + 极淡 1px 阴影，保证激光扫过时文字依然清晰锐利
        self._paint_scanner_label(p, r, dpr)

    def paintEvent(self, _e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        enabled = self.isEnabled()
        t = max(0.0, min(1.18, self._t)) if enabled else 0.0
        press = max(0.0, min(1.0, self._press)) if enabled else 0.0
        self._render_radar(p, _dpr(), enabled, t, press, self._corner_paint_color())
        p.end()
