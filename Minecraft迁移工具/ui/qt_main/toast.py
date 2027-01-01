# ui/qt_main/toast.py
"""Qt 主界面的吐司：浮在主窗口右下角的圆角卡片（对齐 Tk 版 ui/toast.py 的外观与规则）。

Tk 版为了真透明要 PIL 画图 + UpdateLayeredWindow；Qt 控件本身就有逐像素 alpha 与抗锯齿，
所以这里直接用 QPainter 画在主窗口的一个透明子控件上，没有那些坑。

规则照抄 Tk 版：
  - 圆角卡 + 贴左边的等级色条 + 矢量等级图标 + 一行文案（超宽省略）+ 右侧 × + 底部进度条
  - 右下角向上堆叠，最多 4 条，超出挤掉最旧的
  - 停留时长按字数算（3 秒起，超过 14 字每字 +70ms，最长 8 秒）；error 默认常驻
  - 同 key 的消息原地换文案、重置倒计时，不新增卡片
  - 文案开头和等级图标重复的符号（⚠️ ✅ ❌ …）剥掉
  - 鼠标停在卡片上时暂停倒计时，左键点卡片任意位置收起，不删除消息记录

关闭图标与其他 Qt 按钮共用窗口时钟，只有鼠标悬停在叉号上才播放。
"""
import time

from PySide6 import QtCore, QtGui, QtWidgets

from ui import qt_button_icons as icons
from ui.qt_data_colors import ink, qt_ranges
from utils import fx

LEVELS = {
    "info": "#4c9aff",
    "ok": "#4caf50",
    "warn": "#ffa000",
    "error": "#e53935",
}

MAX_ITEMS = 4
_UI = 1.30
_CARD_H = 34
_GAP = 10
_MARGIN = 16
_MIN_W, _MAX_W = 180, 340
_RADIUS = 10
_BAR_H = 4
_FADE_MS = 160
_SLIDE_PX = 18
_TICK_MS = 16

_阅读基准ms = 3000
_阅读起算字 = 14
_阅读每字ms = 70
_阅读上限ms = 8000

_级别符号 = ("⚠️", "⚠", "❗", "❕", "✅", "✔️", "✔", "☑️", "✓",
             "❌", "✖️", "✖", "✗", "🚫", "⛔", "ℹ️", "ℹ")


def _u(v):
    return int(round(float(v) * _UI))


def 停留时长(文本, 基准=None):
    """一条吐司该停留多久（毫秒）；调用方显式给了 ms 就用它的。"""
    if 基准 is not None:
        try:
            return max(1, int(基准))
        except Exception:
            pass
    字 = len(str(文本 or ""))
    算 = _阅读基准ms + max(0, 字 - _阅读起算字) * _阅读每字ms
    return int(min(_阅读上限ms, max(_阅读基准ms, 算)))


def 去级别符号(文本):
    """剥掉文案开头与等级图标重复的符号（整条只有符号时保留）。"""
    变 = True
    while 变 and 文本:
        变 = False
        for 符 in _级别符号:
            if 文本.startswith(符):
                剩 = 文本[len(符):].lstrip("　\t ")
                if 剩:
                    文本 = 剩
                    变 = True
                break
    return 文本


def palette(theme):
    """(卡片底, 描边, 文字色)。深色下必须和窗口底拉开，否则圆角读不出来。"""
    th = theme or {}
    dark = QtGui.QColor(th.get("bg", "#ffffff")).lightness() < 128
    if dark:
        return ("#2e2e2e", "#4d4d4d", th.get("fg", "#e8e8e8"))
    return ("#ffffff", "#d8d8d8", th.get("fg", "#222222"))


def message_formats(text, theme, visible=None):
    """消息中心和单行吐司共用。先识别完整路径，再截到省略号之前。"""
    limit = len(visible.encode("utf-16-le", "surrogatepass")) // 2 if visible is not None else None
    formats = []
    for start, size, kind in qt_ranges(text):
        if limit is not None and start >= limit:
            break
        span = QtGui.QTextLayout.FormatRange()
        span.start = start
        span.length = min(size, limit - start) if limit is not None else size
        fmt = QtGui.QTextCharFormat()
        fmt.setForeground(QtGui.QColor(ink(theme, kind)))
        span.format = fmt
        formats.append(span)
    return formats


def _ease(a, dt_ms, base_ms=16.0, k=0.28):
    """按真实 dt 的指数趋近系数（HANDOFF 第五节铁律：帧率只改排帧，速度按 dt 算）。"""
    return 1.0 - (1.0 - k) ** (max(0.0, dt_ms) / base_ms)


class _Card(QtWidgets.QWidget):
    """一张吐司卡片。位置/透明度由 ToastHost 每帧推进，这里只负责画和接鼠标。"""

    def __init__(self, host, parent, text, level, ms, sticky, key):
        super().__init__(parent)
        self.host = host
        self.key = key
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WA_NoSystemBackground, True)
        self.setMouseTracking(True)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.opacity = 0.0
        self.target_opacity = 1.0
        self.y_f = None              # 当前浮点 y（动画用）
        self.x_f = None
        self.leaving = False
        self.exit_opacity = 0.0
        self.hover = False
        self.hover_x = False
        self.set_content(text, level, ms, sticky)

    # ---- 内容 ----
    def set_content(self, text, level, ms=None, sticky=None):
        self.level = level if level in LEVELS else "info"
        self.text = 去级别符号(str(text or "").strip())
        if sticky is not None:
            self.sticky = bool(sticky)
        self.ms = 停留时长(self.text, ms)
        self.elapsed = 0.0           # 已走过的毫秒（悬停期间不累加）
        f = self.font()
        f.setPixelSize(max(10, _u(9)))
        self.setFont(f)
        self._layout_text()

    def _layout_text(self):
        # 刷新计时条或移动卡片时，复用已省略、着色的单行排版。
        text = " ".join(self.text.splitlines())
        fm = self.fontMetrics()
        w = min(_u(_MAX_W), max(_u(_MIN_W), fm.horizontalAdvance(text) + _u(78)))
        self.resize(int(w), _u(_CARD_H))
        avail = self.width() - _u(42) - _u(26)
        line = fm.elidedText(text, QtCore.Qt.ElideRight, avail)
        layout = QtGui.QTextLayout(line, self.font(), self)
        layout.setFormats(message_formats(text, self.host.theme, line.removesuffix("…")))
        layout.setCacheEnabled(True)
        layout.beginLayout()
        layout.createLine()
        layout.endLayout()
        self._text_layout = layout
        self.update()

    def progress(self):
        if self.sticky:
            return 1.0
        return max(0.0, 1.0 - self.elapsed / float(max(1, self.ms)))

    def expired(self):
        return (not self.sticky) and self.elapsed >= self.ms

    # ---- 鼠标 ----
    def _close_rect(self):
        s = _u(14)
        return QtCore.QRectF(self.width() - _u(15) - s / 2.0, (self.height() - s) / 2.0, s, s)

    def enterEvent(self, e):
        self.hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.hover = False
        self.hover_x = False
        self.update()
        super().leaveEvent(e)

    def hideEvent(self, e):
        self.hover = self.hover_x = False
        super().hideEvent(e)

    def mouseMoveEvent(self, e):
        hx = self._close_rect().adjusted(-4, -4, 4, 4).contains(e.position())
        if hx != self.hover_x:
            self.hover_x = hx
            if not hx:
                icons.forget(self)
            self.update()
        super().mouseMoveEvent(e)

    def mousePressEvent(self, e):
        if e.button() == QtCore.Qt.LeftButton:
            self.host.dismiss(self)
        e.accept()                   # 点卡片本身不穿透到下面的控件

    # ---- 画 ----
    def paintEvent(self, _e):
        bg, edge, fg = palette(self.host.theme)
        bar = QtGui.QColor(LEVELS[self.level])
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.TextAntialiasing, True)
        p.setOpacity(max(0.0, min(1.0, self.opacity)))
        w, h = float(self.width()), float(self.height())
        r = float(_u(_RADIUS))
        body = QtGui.QPainterPath()
        body.addRoundedRect(QtCore.QRectF(0.5, 0.5, w - 1.0, h - 1.0), r, r)
        p.fillPath(body, QtGui.QColor(bg))

        # 左侧等级色条：裁在卡片轮廓里，左侧两个圆角和卡片重合、右边直切
        p.save()
        p.setClipPath(body)
        p.fillRect(QtCore.QRectF(0, 0, max(2, _u(6)), h), bar)
        # 底部进度条：同样裁在轮廓内，跟着卡片圆角走
        frac = self.progress()
        if frac > 0 and not self.sticky:
            p.fillRect(QtCore.QRectF(0, h - _u(_BAR_H) / 1.6, w * frac, h), bar)
        p.restore()

        pen = QtGui.QPen(QtGui.QColor(edge))
        pen.setWidthF(1.0)
        p.setPen(pen)
        p.drawPath(body)

        draw_level_icon(p, self.level, bar, float(_u(23)), h / 2, _u(6.2), max(2, _u(2.4)))

        # 文案（超宽省略）
        p.setPen(QtGui.QColor(fg))
        y = (h - self._text_layout.boundingRect().height()) / 2
        self._text_layout.draw(p, QtCore.QPointF(_u(42), y))

        # 右侧 ×（悬停时加深）
        c = QtGui.QColor(fg)
        c.setAlphaF(0.95 if self.hover_x else (0.65 if self.hover else 0.45))
        icons.draw(self, p, "×", self._close_rect(), c, hovered=self.hover_x)
        p.end()


def draw_level_icon(p, level, color, cx, cy, r, th):
    """弹窗和消息中心共用矢量图标，不依赖字体符号。"""
    p.save()
    p.setBrush(QtCore.Qt.NoBrush)
    pen = QtGui.QPen(color)
    pen.setWidthF(th)
    pen.setCapStyle(QtCore.Qt.RoundCap)
    pen.setJoinStyle(QtCore.Qt.RoundJoin)
    p.setPen(pen)
    P = QtCore.QPointF
    if level == "ok":
        path = QtGui.QPainterPath(P(cx - r, cy + th * 0.10))
        path.lineTo(P(cx - r * 0.22, cy + r * 0.74))
        path.lineTo(P(cx + r, cy - r * 0.80))
        p.drawPath(path)
    elif level == "error":
        p.drawLine(P(cx - r, cy - r), P(cx + r, cy + r))
        p.drawLine(P(cx - r, cy + r), P(cx + r, cy - r))
    elif level == "warn":
        p.drawLine(P(cx, cy - r), P(cx, cy + r * 0.18))
        p.drawPoint(P(cx, cy + r * 0.70))
    else:
        p.drawPoint(P(cx, cy - r + th / 2.0))
        p.drawLine(P(cx, cy - r * 0.25), P(cx, cy + r))
    p.restore()


class ToastHost(QtCore.QObject):
    """管一叠吐司：一个共享定时器推进所有卡片（倒计时、淡入淡出、让位滑动）。

    卡片是 parent（主窗口）的直接子控件，叠在内容上方；只有卡片本身接鼠标，
    卡片之间和外面的区域照常点得到下面的控件。
    """

    def __init__(self, parent, theme=None, max_items=MAX_ITEMS):
        super().__init__(parent)
        self._parent = parent
        self.theme = dict(theme or {})
        self.max_items = int(max_items)
        self._items = []             # 从下往上：_items[-1] 是最新、在最底下
        self._t_last = None
        self._timer = QtCore.QTimer(self)
        self._timer.setTimerType(QtCore.Qt.PreciseTimer)
        self._timer.timeout.connect(self._tick)
        # 关闭动效时仍要计时，不能依赖淡入动画启动帧定时器。
        self._expiry = QtCore.QTimer(self)
        self._expiry.setInterval(50)
        self._expiry.timeout.connect(self._tick)
        parent.installEventFilter(self)

    # ---- 对外 ----
    def show(self, text, level="info", ms=None, sticky=None, key=None):
        text = str(text or "").strip()
        if not text:
            return None
        if level not in LEVELS:
            level = "info"
        if sticky is None:
            sticky = (level == "error")
        # 同一 key = 同一条消息的状态变化：原地换文案、重置倒计时，不新增卡片
        snap = fx.anim_scale() <= 0.0      # 特效强度=关闭：不播动画，直接出现
        if key is not None:
            for it in self._items:
                if not it.leaving and it.key == key:
                    it.set_content(text, level, ms, sticky)
                    it.target_opacity = 1.0
                    if snap:
                        it.opacity = 1.0
                    self._layout(snap=snap)
                    self._ensure_tick()
                    return it
        card = _Card(self, self._parent, text, level, ms, sticky, key)
        self._items.append(card)
        live = [c for c in self._items if not c.leaving]
        while len(live) > self.max_items:
            oldest = live.pop(0)
            if oldest.opacity == 0.0:
                # 同帧批量到达，超限卡还没绘制过，不必让它们占据离场位置。
                self._items.remove(oldest)
                oldest.hide()
                oldest.deleteLater()
            else:
                self.dismiss(oldest)
        self._layout(snap=snap, new=card)
        card.show()
        card.raise_()
        if snap:
            card.opacity = 1.0
            card.move(int(round(card.x_f)), int(round(card.y_f)))
            card.update()
        self._ensure_tick()
        return card

    def dismiss(self, card):
        if card in self._items and not card.leaving:
            card.leaving = True
            card.exit_opacity = card.opacity
            card.target_opacity = 0.0
            if fx.anim_scale() <= 0.0:      # 特效强度=关闭：直接消失，不做淡出
                self._items.remove(card)
                card.hide()
                card.deleteLater()
                self._layout(snap=True)
                if not self._items:
                    self._expiry.stop()
                    self._timer.stop()
                return
            # 淡出期间保留这一格，完全消失后才让上方卡片补位。
            self._ensure_tick()

    def clear(self):
        for c in list(self._items):
            self.dismiss(c)

    def set_theme(self, theme):
        self.theme = dict(theme or {})
        for c in self._items:
            c._layout_text()

    def count(self):
        return sum(1 for c in self._items if not c.leaving)
    # ---- 布局 ----
    def _anchor(self):
        """卡片栈的右下角（主窗口坐标，避开状态栏）。"""
        par = self._parent
        bottom = par.height()
        # 不能调 par.statusBar()：QMainWindow 的这个方法是「调用即创建」，
        # 每弹一次吐司就会凭空长出一条空状态栏（底部那条 22px 灰条 + 尺寸手柄）。
        # 用 findChild 探测已存在的状态栏。
        try:
            bar = par.findChild(QtWidgets.QStatusBar) if hasattr(par, "findChild") else None
            if bar is not None and bar.isVisible():
                bottom -= bar.height()
        except Exception:
            pass
        return par.width() - _MARGIN, bottom - _MARGIN

    def _layout(self, snap=False, new=None):
        """算每张卡的目标位置；snap=True 直接落位（窗口缩放时）。"""
        right, y = self._anchor()
        for c in reversed(self._items):
            c.target_x = right - c.width()
            c.target_y = y - c.height()
            y = c.target_y - _GAP

        previous = None
        for c in self._items:
            if snap:
                c.x_f, c.y_f = c.target_x, c.target_y
            elif new is not None and c.opacity == 0.0 and not c.leaving:
                # 同帧尚未显示的卡片作为一组入场，只移一小段。已有卡片
                # 使用同一缓动系数，起点和终点都留足间距，途中也不会重叠。
                c.x_f = c.target_x
                c.y_f = c.target_y + _SLIDE_PX
                if previous is not None:
                    c.y_f = max(c.y_f, previous.y_f + previous.height() + _GAP)
            previous = c
            if snap or c.opacity == 0.0:
                c.move(round(c.x_f), round(c.y_f))

    def eventFilter(self, obj, ev):
        if obj is self._parent and ev.type() in (QtCore.QEvent.Resize, QtCore.QEvent.Show):
            self._layout(snap=True)
        return False

    # ---- 动画 ----
    def _ensure_tick(self):
        if fx.anim_scale() <= 0:
            if not self._expiry.isActive():
                self._timer.stop()
                self._t_last = time.perf_counter()
                self._expiry.start()
            return
        self._expiry.stop()
        if not self._timer.isActive():
            self._t_last = time.perf_counter()
            # 跟随刷新率(同 Tk 的 anim.frame_ms):240Hz 下 4ms,160ms 淡入约 40 帧。
            # 定时器在 _tick 里"没有东西在动"时自己停,所以这里不必再分档。
            try:
                from utils import anim
                self._timer.start(max(4, int(anim.frame_ms(self._parent))))
            except Exception:
                self._timer.start(_TICK_MS)

    def _tick(self):
        now = time.perf_counter()
        dt = (now - (self._t_last or now)) * 1000.0
        self._t_last = now
        scale = fx.anim_scale()
        k = _ease(0, dt / scale) if scale > 0 else 1.0
        fade_step = dt / float(max(1, fx.ms(_FADE_MS)))
        busy = False
        relayout = False
        for c in list(self._items):
            if not c.leaving and not c.hover:
                c.elapsed += dt
                if c.expired():
                    self.dismiss(c)
                    if c not in self._items:
                        continue
            # 透明度线性走，位置按 dt 指数趋近
            if c.opacity < c.target_opacity:
                c.opacity = min(c.target_opacity, c.opacity + fade_step)
            elif c.opacity > c.target_opacity:
                c.opacity = max(c.target_opacity, c.opacity - fade_step)
            tx, ty = c.target_x, c.target_y
            c.y_f += (ty - c.y_f) * k
            c.x_f += (tx - c.x_f) * k
            if abs(ty - c.y_f) < 0.5:
                c.y_f = ty
            if abs(tx - c.x_f) < 0.5:
                c.x_f = tx
            # 沿水平方向轻退，避免向下滑到下一张卡上。
            retreat = _SLIDE_PX * (c.exit_opacity - c.opacity) if c.leaving else 0.0
            c.move(round(c.x_f + retreat), round(c.y_f))
            if c.leaving and c.opacity <= 0.0:
                self._items.remove(c)
                c.hide()
                c.deleteLater()
                relayout = True
                continue
            c.update()
            if (not c.sticky) or c.opacity != c.target_opacity or c.y_f != ty or c.x_f != tx:
                busy = True
        if relayout:
            self._layout(snap=False)
            busy = busy or bool(self._items)
        if not busy:
            self._timer.stop()
            self._expiry.stop()
