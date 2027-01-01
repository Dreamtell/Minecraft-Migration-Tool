# ui/qt_main/net_float.py
"""Qt 版网络浮标 + 延迟曲线窗口。

Tk 版(ui/net_float.py,1900 行)大半篇幅在对付 Tk 没有真透明:手写 UpdateLayeredWindow、
自己算拖动、自己判断前台、贴边收纳全靠轮询。Qt 有 WA_TranslucentBackground 和
Qt.Tool(从属窗口),这些都不用再手写:
  · 双平台状态弧 + 独立数字与单位区:QPainter 原生像素缓存,四角透明
  · 从属于主窗口(Qt.Tool + parent):主窗口最小化时系统自动带着隐藏,
    不会压住别的程序(不需要 -topmost)
  · 位置存「相对主窗口客户区左上角的偏移」,主窗口移动/缩放时跟着走、夹在窗口范围内
    (配置键 net_float_x / net_float_y,与 Tk 版同键;-1 = 用默认右下角)

数据来源:ui/mw_net.record() 记下的探测历史(主窗口的网络探测线程每 5 秒记一次),
本模块只读,不自己发起网络请求。
"""
import math
import sys
import time
from pathlib import Path

_QT_DIR = Path(__file__).resolve().parent.parent.parent / "_qt"
if _QT_DIR.is_dir() and str(_QT_DIR) not in sys.path:
    sys.path.insert(0, str(_QT_DIR))

from PySide6 import QtWidgets, QtCore, QtGui  # noqa: E402

from utils import fx  # noqa: E402
from ui import mw_net
from ui.data_tokens import latency_kind
from ui.qt_data_colors import DataLabel, ink
from ui.qt_frame_anim import FrameTimer, draw_slide
from ui.qt_main import popup_backdrop
from ui.qt_main.bottom_bar import platform_status
from ui.qt_main.look import is_dark
from ui.qt_main.dialog_style import set_muted_label
from ui.qt_win import fit_window
from ui.qt_scenery import Scenery
from utils.i18n import tr, trp  # noqa: E402

# 两段弧按 mw_net.hosts() 的固定顺序排列，不以耗时或探测返回顺序换边。
# 底盘不取壁纸像素，明暗视频帧切换时读数仍有固定对比度。
_LIGHT = dict(top="#ffffff", bottom="#edf3fa", rim="#bccbdc",
              ok="#007d61", warn="#ad5406", fail="#cc3b51", unknown="#75879f")
_DARK = dict(top="#29384e", bottom="#131c2b", rim="#495a71",
             ok="#53e6c0", warn="#ffbe62", fail="#ff798a", unknown="#9bacc4")
_STALE_S = 2 * mw_net.INTERVAL_MS / 1000.0
_MARGIN = 6          # 圆外留给阴影的边
_DRAG_START = 4      # 按下后移动超过这么多像素才算拖动(否则算点击)
# 贴边收纳(对齐 Tk 版 ui/net_float.py):离边 8px 内松手就吸附,缩成 22px 宽的小标签,
# 鼠标移上去展开成完整的圆。展开/收缩只按**真实光标位置**轮询判定(不信 Enter/Leave:
# 几何一变 Windows 会再判一次假 Leave,Tk 版第 7 条坑)。换形态交叉溶解,不"淡出再淡入"。
_TAB_W = 22
_SNAP = 8
_POLL_MS = 120
_COLLAPSE_POLLS = 2      # 光标连续离开这么多次轮询才收回去(240ms),免得擦边就缩
_MORPH_MS = 140
_HINT_RGB = (110, 220, 130)   # 将要吸附时的提示环 / 边缘光带(亮绿)


def _ease_out(t):
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


class NetFloat(QtWidgets.QWidget):
    """主窗口上的模组平台延迟浮标。clicked:单击;moved(dx, dy):拖动结束,新的相对偏移。"""

    clicked = QtCore.Signal()
    moved = QtCore.Signal(int, int)

    def __init__(self, host, size=56, rel=None, dock=True, edge_fx=True, shadow=True):
        super().__init__(host, QtCore.Qt.Tool | QtCore.Qt.FramelessWindowHint
                         | QtCore.Qt.NoDropShadowWindowHint | QtCore.Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
        self._host = host
        self._d = max(40, min(96, int(size or 56)))
        self.setFixedSize(self._full(), self._full())
        self._colors = _DARK if is_dark(getattr(host, "theme", None)) else _LIGHT
        self._face_key = None
        self._state, self._ms, self._links = "unknown", None, ()
        self._hover = False
        self._hot = _HoverTween(0.)
        self._reveal = _HoverTween(1.)
        self._placed = False
        self._press = None       # (按下时的全局坐标, 指针在浮标内的偏移)
        self._dragging = False
        self._rel = None
        self.dock_enabled = bool(dock)
        self.edge_fx = bool(edge_fx)
        self.shadow = bool(shadow)
        self._docked = None      # 吸附在哪条边(left/right/top/bottom),None = 没贴边
        self._peek = False       # 贴边时是否展开成完整的圆
        self._out_polls = 0
        self._hint = None        # 拖动中"将要吸附"的那条边
        self._hint_t0 = 0.0
        self._glow = None
        self._poll = QtCore.QTimer(self)
        self._poll.timeout.connect(self._poll_hover)
        self._anim = FrameTimer(self)
        self._anim.timeout.connect(self._anim_tick)
        if rel and all(isinstance(v, int) and v >= 0 for v in rel):
            self._rel = (int(rel[0]), int(rel[1]))
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.update_state(None)
        host.installEventFilter(self)
        if host.isVisible():
            self._show_at_host()

    # ---------- 位置 ----------
    def _full(self):
        return self._d + 2 * _MARGIN

    def _default_rel(self):
        g = self._host.geometry()
        F = self._full()
        return (max(0, g.width() - F - 16), max(0, g.height() - F - 56))

    def _clamp(self, dx, dy):
        """夹在主窗口客户区内(按完整圆的尺寸算,收纳成小标签时位置不跟着变)。"""
        g = self._host.geometry()
        F = self._full()
        return (max(0, min(int(dx), g.width() - F)),
                max(0, min(int(dy), g.height() - F)))

    def _cur_wh(self):
        F = self._full()
        if self._docked and not self._peek and not self._reveal.value:
            return (_TAB_W, F) if self._docked in ("left", "right") else (F, _TAB_W)
        return (F, F)

    def _rect_for(self, wh):
        """窗口矩形(屏幕坐标)。贴边时按那条边对齐:小标签和展开的圆都紧贴同一条边。"""
        g = self._host.geometry()
        dx, dy = self._clamp(*(self._rel or self._default_rel()))
        w, h = wh
        e = self._docked
        if e == "right":
            dx = g.width() - w
        elif e == "left":
            dx = 0
        elif e == "bottom":
            dy = g.height() - h
        elif e == "top":
            dy = 0
        return QtCore.QRect(g.x() + dx, g.y() + dy, w, h)

    def _place(self):
        r = self._rect_for(self._cur_wh())
        if r.size() != self.size():
            self.setFixedSize(r.size())
        self.move(r.topLeft())

    def _anchored_rel(self):
        """持久化完整圆的真实位置，不记录小标签或吸附前的光标位置。"""
        full = self._full()
        pos = self._rect_for((full, full)).topLeft() - self._host.geometry().topLeft()
        return self._clamp(pos.x(), pos.y())

    def set_size(self, size):
        """原窗原地改尺寸，保持圆心或停靠边；返回需要和设置一起保存的新偏移。"""
        size = max(40, min(96, int(size or 56)))
        if size == self._d:
            return None
        shift = (self._d - 1) // 2 - (size - 1) // 2  # 与 QRect.center 一致，奇偶切换可逆
        self._d = size
        if self._rel is not None:
            x, y = self._rel
            self._rel = (x + shift, y + shift)
            self._rel = self._anchored_rel()
        self._place()
        self.update()
        return self._rel

    # ---------- 贴边收纳 ----------
    def _detect_edge(self, rel=None):
        """离哪条边够近（**带迟滞**，别在阈值上闪）。

        同 Tk 版：还没提示时要进 `_SNAP` 才算；已经亮着时要退到 `_SNAP + 18` 才灭；
        当前那条边还够近就不换（除非别的边近 10px 以上），避免角落里左右互抢。
        """
        g = self._host.geometry()
        F = self._full()
        x, y = self._clamp(*(rel or self._rel or self._default_rel()))
        近 = _SNAP + (18 if self._hint else 0)
        候选 = []
        if x <= 近:
            候选.append(("left", x))
        if (g.width() - F - x) <= 近:
            候选.append(("right", g.width() - F - x))
        if y <= 近:
            候选.append(("top", y))
        if (g.height() - F - y) <= 近:
            候选.append(("bottom", g.height() - F - y))
        if not 候选:
            return None
        if len(候选) == 1:
            return 候选[0][0]
        for edge, d in 候选:
            if edge == self._hint:
                其他 = [dd for e2, dd in 候选 if e2 != edge]
                if 其他 and d - min(其他) <= 10:
                    return edge
        return min(候选, key=lambda kv: kv[1])[0]

    def _restore_dock(self):
        """启动时:存的位置本来就贴着边,就直接收成小标签。"""
        self._docked = self._detect_edge() if self.dock_enabled else None
        self._peek = False
        self._reveal = _HoverTween(float(not self._docked))
        if self._docked and self.isVisible():
            self._poll.start(_POLL_MS)

    def set_dock_enabled(self, on):
        if self.dock_enabled == bool(on):
            return
        self.dock_enabled = bool(on)
        if not self.dock_enabled and self._docked:
            self._rel = self._anchored_rel()
            self._undock()
        elif not self.dock_enabled and self._hint:
            self._hint = None
            self._anim_tick()
        elif self.dock_enabled and not self._docked:
            self._restore_dock()
        self._place()
        self.update()

    def set_shadow(self, on):
        if self.shadow != bool(on):
            self.shadow = bool(on)
            self.update()

    def set_edge_fx(self, on):
        self.edge_fx = bool(on)
        if not self.edge_fx and self._glow is not None:
            self._glow.hide()

    def _undock(self):
        self._docked = None
        self._peek = False
        self._reveal = _HoverTween(1.)
        self._poll.stop()

    def _cursor_inside(self):
        return self.frameGeometry().contains(QtGui.QCursor.pos())

    def _poll_hover(self):
        """贴边时每 120ms 按真实光标判定展开/收缩(不靠 Enter/Leave)。"""
        if not self._docked or self._press is not None or not self.isVisible():
            return
        inside = self._cursor_inside()
        self._set_hover(inside)
        if inside:
            self._out_polls = 0
            if not self._peek:
                self._set_peek(True)
        elif self._peek:
            self._out_polls += 1
            if self._out_polls >= _COLLAPSE_POLLS:
                self._out_polls = 0
                self._set_peek(False)

    def _set_peek(self, on):
        """同时保留两种形态，反向时从当前透明度接续，不经过全透明帧。"""
        if on == self._peek:
            return
        self._peek = bool(on)
        self._anim_tick()
        self._place()

    def _set_hover(self, on):
        if self._hover != on:
            self._hover = on
            self._anim_tick()

    def _anim_tick(self):
        now = time.perf_counter()
        scale = fx.anim_scale()
        self._hot.follow(float(self._hover or self._dragging), now, .135 * scale)
        was_open = self._reveal.value > 0
        self._reveal.follow(float(not self._docked or self._peek), now, _MORPH_MS * scale / 1000)
        if was_open and not self._reveal.value:
            self._place()  # 溶解结束后才缩小命中区域，边缘锚点不动。
        glow = self._hint and self.edge_fx and scale
        if self._glow is not None and self._glow.isVisible():
            if glow:
                self._glow.advance(now)
            else:
                self._glow.hide()
        self.update()
        if self.isVisible() and (glow or self._hot.value != self._hot.target
                                 or self._reveal.value != self._reveal.target):
            if not self._anim.isActive():
                self._anim.start()
        else:
            self._anim.stop()

    def _show_glow(self, edge):
        if not edge or not self.edge_fx or not fx.particle_scale():
            if self._glow is not None and self._glow.isVisible():
                self._glow.hide()
            return
        if self._glow is None:
            self._glow = _EdgeGlow(self._host)
            self.destroyed.connect(self._glow.deleteLater)
        first = not self._glow.isVisible()
        self._glow.show_on(edge, self.frameGeometry().center())
        if first:
            self.raise_()                 # 光带在主窗口之上、浮标之下

    def _show_at_host(self):
        if not self._placed:
            self._placed = True
            self._restore_dock()
        self._place()
        self.show()

    def showEvent(self, ev):
        super().showEvent(ev)
        if self._docked:
            self._place()
            self._poll.start(_POLL_MS)

    def hideEvent(self, ev):
        self._poll.stop()
        self._anim.stop()
        if self._glow is not None:
            self._glow.hide()
        self._press = self._hint = None
        self._hover = self._peek = self._dragging = False
        self._hot = _HoverTween(0.)
        self._reveal = _HoverTween(float(not self._docked))
        self.setCursor(QtCore.Qt.PointingHandCursor)
        super().hideEvent(ev)

    def eventFilter(self, obj, ev):
        if obj is self._host:
            t = ev.type()
            if t in (QtCore.QEvent.Move, QtCore.QEvent.Resize):
                self._place()
            elif t == QtCore.QEvent.Show:
                self._show_at_host()
            elif t == QtCore.QEvent.Hide:
                self.hide()
        return False

    # ---------- 数据 ----------
    def set_theme(self, theme):
        colors = _DARK if is_dark(theme) else _LIGHT
        if colors is not self._colors:
            self._colors = colors
            self.update()

    def update_state(self, result):
        """只消费主窗口的探测结果；最高值用作读数，分段和提示则按平台保留。"""
        state, summary = platform_status(result)
        result = result or {}
        ms = max((v for v in result.values() if v is not None), default=None)
        links, lines = [], [summary]
        for name, label in zip(mw_net.hosts(), ("左环 · {0}：{1}", "右环 · {0}：{1}")):
            if name not in result:
                links.append("unknown")
                continue
            value = result[name]
            links.append("ok" if value is not None else state)
            lines.append(trp(label, name, "%d ms" % value if value is not None else tr("不通")))
        if state == "ok":
            lines[0] = trp("{0} · 显示较高延迟", summary)
        lines.append(tr("单击查看曲线，按住拖动"))
        tip = "\n".join(lines)
        if tip != self.toolTip():
            self.setToolTip(tip)
            self.setAccessibleName(tr("模组平台延迟浮标"))
            self.setAccessibleDescription(tip)
        # 收纳标签不显示数字；只有较快一侧耗时变化时，展开的表盘也无需重绘。
        links = tuple(links)
        changed = (state, links) != (self._state, self._links)
        number_changed = ms != self._ms
        self._state, self._ms, self._links = state, ms, links
        if changed or (number_changed and self._reveal.value):
            self.update()

    # ---------- 绘制 ----------
    def _circle_rect(self):
        """完整圆在本窗口里的位置:贴边时圆按那条边对齐(和小标签同一条边)。"""
        F = self._full()
        x = self.width() - F if self._docked == "right" else 0
        y = self.height() - F if self._docked == "bottom" else 0
        return QtCore.QRectF(x + _MARGIN, y + _MARGIN, self._d, self._d)

    def _tab_rect(self):
        F = self._full()
        W, H = self.width(), self.height()
        e = self._docked
        if e == "right":
            return QtCore.QRectF(W - _TAB_W, H - F + _MARGIN, _TAB_W, self._d)
        if e == "left":
            return QtCore.QRectF(0, H - F + _MARGIN, _TAB_W, self._d)
        if e == "bottom":
            return QtCore.QRectF(W - F + _MARGIN, H - _TAB_W, self._d, _TAB_W)
        return QtCore.QRectF(W - F + _MARGIN, 0, self._d, _TAB_W)

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        try:
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            level = self._reveal.value
            if level < 1.:
                p.setOpacity(1. - level)
                self._paint_tab(p)
            if level > 0.:
                p.setOpacity(level)
                self._paint_circle(p)
        finally:
            p.end()

    def _paint_tab(self, p):
        """收纳也保留两段状态。纵向从上到下，横向从左到右。"""
        r = self._tab_rect()
        rad = _TAB_W / 2
        p.setPen(QtGui.QPen(QtGui.QColor(self._colors["rim"]), 1.))
        p.setBrush(QtGui.QColor(self._colors["top"]))
        p.drawRoundedRect(r.adjusted(.5, .5, -.5, -.5), rad, rad)
        vertical = r.height() > r.width()
        axis = QtCore.QPointF(0, 1) if vertical else QtCore.QPointF(1, 0)
        for direction, key in zip((-1, 1), self._links):
            color = self._colors["fail" if self._state == "fail" else key]
            p.setPen(QtGui.QPen(QtGui.QColor(color), 3.5, QtCore.Qt.SolidLine,
                                QtCore.Qt.RoundCap))
            start = r.center() + axis * (direction * 4)
            end = r.center() + axis * (direction * (self._d / 2 - 8))
            if key in ("warn", "fail"):
                mid = (start + end) / 2
                p.drawLine(start, mid - axis * (direction * 3))
                p.drawLine(mid + axis * (direction * 3), end)
            else:
                p.drawLine(start, end)

    @staticmethod
    def _latency_label(ms):
        if ms < 1000:
            return str(ms), "ms"
        return "%.1f" % (ms / 1000.), "s"

    @staticmethod
    def _text_path(text, box, weight):
        """按实际字形而非整行行高等比适配。数字和单位各有独立的可见边界。"""
        font = QtGui.QFont("Segoe UI")
        font.setPixelSize(100)
        font.setWeight(weight)
        path = QtGui.QPainterPath()
        path.addText(0., 0., font, text)
        ink = path.boundingRect()
        if ink.isEmpty():
            return path
        scale = min(box.width() / ink.width(), box.height() / ink.height())
        t = QtGui.QTransform()
        t.translate(box.center().x(), box.center().y())
        t.scale(scale, scale)
        t.translate(-ink.center().x(), -ink.center().y())
        return t.map(path)

    def _paint_reading(self, p, r):
        """在 100 × 100 的表盘坐标中排字；单位与数值间至少留出 8% 直径。"""
        p.save()
        p.translate(r.topLeft())
        p.scale(self._d / 100., self._d / 100.)
        # 数值与单位按延迟分级，两个外环仍表示各平台是否连通。
        accent = QtGui.QColor(self._colors[self._state] if self._ms is None else
                              ink({"bg": self._colors["top"]}, latency_kind(self._ms)))
        if self._ms is not None:
            number, unit = self._latency_label(self._ms)
            value = self._text_path(number, QtCore.QRectF(16, 28, 68, 26), QtGui.QFont.Bold)
            p.fillPath(value, accent)
            label = self._text_path(unit, QtCore.QRectF(44, 63, 31, 11), QtGui.QFont.DemiBold)
            # 折线只出现在单位左侧，绝不穿过读数。
            wave = QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in (
                (0, 69), (4, 69), (7, 62), (11, 75), (14, 69), (18, 69))])
            p.translate((100 - 22 - label.boundingRect().width()) / 2, 0)
            p.setPen(QtGui.QPen(accent, 2.6, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap,
                                QtCore.Qt.RoundJoin))
            p.drawPolyline(wave)
            p.translate(22 - label.boundingRect().left(), 0)
            p.fillPath(label, accent)
        elif self._state == "unknown":
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(accent)
            for x in (35, 50, 65):
                p.drawEllipse(QtCore.QPointF(x, 50), 4., 4.)
        elif "fail" in self._links:
            p.setPen(QtGui.QPen(accent, 6., QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawLine(39, 39, 61, 61)
            p.drawLine(39, 61, 61, 39)
        else:
            p.fillPath(self._text_path("!", QtCore.QRectF(42, 32, 16, 36), QtGui.QFont.Bold), accent)
        p.restore()

    def _face(self, dpr):
        """只留一份原生像素底图。悬停和贴边期间不重复排字、做阴影。"""
        key = dpr, self._d, self.shadow, self._colors, self._state, self._ms, self._links
        if key == self._face_key:
            return self._disk
        side = round(self._full() * dpr)
        disk = QtGui.QPixmap(side, side)
        disk.setDevicePixelRatio(dpr)
        disk.fill(QtCore.Qt.transparent)
        p = QtGui.QPainter(disk)
        try:
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            r = QtCore.QRectF(_MARGIN, _MARGIN, self._d, self._d)
            if self.shadow:
                radius = self._d / 2 + 4
                shadow = QtGui.QRadialGradient(r.center() + QtCore.QPointF(0, 1.5), radius)
                shadow.setColorAt(1 - 5 / radius, QtGui.QColor(5, 12, 25, 78))
                shadow.setColorAt(1 - 2 / radius, QtGui.QColor(5, 12, 25, 29))
                shadow.setColorAt(1., QtCore.Qt.transparent)
                p.fillRect(QtCore.QRectF(0, 0, self._full(), self._full()), shadow)
            fill = QtGui.QLinearGradient(r.topLeft(), r.bottomRight())
            fill.setColorAt(0, QtGui.QColor(self._colors["top"]))
            fill.setColorAt(1, QtGui.QColor(self._colors["bottom"]))
            p.setBrush(fill)
            pen = QtGui.QPen(QtGui.QColor(self._colors["rim"]), 1 / dpr)
            p.setPen(pen)
            half = pen.widthF() / 2
            p.drawEllipse(r.adjusted(half, half, -half, -half))
            self._paint_reading(p, r)
        finally:
            p.end()
        self._face_key, self._disk = key, disk
        return disk

    def _paint_circle(self, p):
        p.drawPixmap(0, 0, self._face(p.device().devicePixelRatioF()))
        r = self._circle_rect()
        hot = self._hot.value
        inset = self._d * (.075 - .012 * hot)
        track = r.adjusted(inset, inset, -inset, -inset)
        p.setBrush(QtCore.Qt.NoBrush)
        # 上下留白。连通是整段，未连通是短划，颜色之外还有轮廓可辨。
        width = max(2., self._d * (.045 + .009 * hot))
        span = 152 + 15 * hot
        for center, key in zip((180, 0), self._links):
            pen = QtGui.QPen(QtGui.QColor(self._colors[key]), width, QtCore.Qt.SolidLine,
                             QtCore.Qt.RoundCap)
            p.setPen(pen)
            count = 5 if key in ("warn", "fail") else 1
            length = (span - (count - 1) * 14) / count
            for i in range(count):
                angle = center - span / 2 + i * (length + 14)
                p.drawArc(track, round(angle * 16), round(length * 16))
        if self._hint is not None:
            c = QtGui.QColor(*_HINT_RGB)
            if self.edge_fx and fx.anim_scale():
                phase = (time.perf_counter() - self._hint_t0) * 2.0 * math.pi / .9
                c.setAlpha(round(168 + 54 * math.sin(phase)))
            p.setPen(QtGui.QPen(c, 2.))
            p.drawEllipse(r.adjusted(-3, -3, 3, 3))

    # ---------- 鼠标 ----------
    def enterEvent(self, _ev):
        if self._docked and not self._cursor_inside():
            return
        self._set_hover(True)
        if self._docked and not self._dragging:
            self._out_polls = 0
            self._set_peek(True)

    def leaveEvent(self, _ev):
        if not self._docked or not self._cursor_inside():
            self._set_hover(False)

    def mousePressEvent(self, ev):
        if ev.button() == QtCore.Qt.LeftButton:
            g = ev.globalPosition().toPoint()
            self._press = (g, g - self.frameGeometry().topLeft())
            self._dragging = False

    def mouseMoveEvent(self, ev):
        if self._press is None:
            return
        g = ev.globalPosition().toPoint()
        if not self._dragging and (g - self._press[0]).manhattanLength() < _DRAG_START:
            return
        starting = not self._dragging
        if starting:
            self._dragging = True
            self.setCursor(QtCore.Qt.ClosedHandCursor)
            if self._docked:
                # 从边上拖走:先变回完整的圆,按圆的尺寸重算指针偏移,免得一拖就跳
                off = self._press[1] - (self._circle_rect().topLeft().toPoint()
                                        - QtCore.QPoint(_MARGIN, _MARGIN))
                self._undock()
                self._press = (self._press[0], off)
        # 拖动公式(Tk 版第 4 条坑):指针屏幕坐标 - 主窗口客户区屏幕坐标 - 指针在浮标内的偏移
        origin = self._host.geometry().topLeft()
        tl = g - origin - self._press[1]
        rel = self._clamp(tl.x(), tl.y())
        if not starting and rel == self._rel:
            return
        self._rel = rel
        self._place()
        edge = self._detect_edge() if self.dock_enabled else None
        self._show_glow(edge)
        if starting or edge != self._hint:
            self._hint = edge
            self._hint_t0 = time.perf_counter()
            self._anim_tick()

    def mouseReleaseEvent(self, ev):
        if ev.button() != QtCore.Qt.LeftButton or self._press is None:
            return
        self._press = None
        if self._dragging:
            self._dragging = False
            self.setCursor(QtCore.Qt.PointingHandCursor)
            edge, self._hint = self._hint, None
            if self._glow is not None:
                self._glow.hide()
            if edge is not None:
                # 松手吸附:光标还在上面,先停在展开态,离开后由轮询收成小标签
                self._docked, self._peek, self._out_polls = edge, True, 0
                self._rel = self._anchored_rel()
                self._place()
                self._poll.start(_POLL_MS)
            self._anim_tick()
            self.moved.emit(*self._rel)
        else:
            self.clicked.emit()


class _EdgeGlow(QtWidgets.QWidget):
    """拖动浮标靠近主窗口某条边时,贴着那条边内侧的绿色光带 + 往里飘的颗粒(对齐 Tk 版)。

    点击穿透(WindowTransparentForInput),不拦鼠标、不抢焦点;只在拖动中显示。
    粒子用「边缘空间」描述:v = 离边深度(0 在边上,1 到最内侧),u = 沿边位置。
    """

    THICK = 22
    LIFE = 2.2

    def __init__(self, host):
        super().__init__(host, QtCore.Qt.Tool | QtCore.Qt.FramelessWindowHint
                         | QtCore.Qt.NoDropShadowWindowHint
                         | QtCore.Qt.WindowTransparentForInput)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self._host = host
        self._edge = None
        self._focus = 0.5
        self._parts = []
        self._seed = 1
        self._t_last = self._since = self._fade = 0.

    def _rand(self):
        # 不用 random 模块的全局状态:小 LCG 足够撒点
        self._seed = (self._seed * 1103515245 + 12345) & 0x7FFFFFFF
        return self._seed / float(0x7FFFFFFF)

    def _corner_r(self):
        """Win11 系统圆角在**逻辑像素**下的半径（DWM 用的是 8 物理像素）。

        光带两头要让出这么多，否则它的方角会戳到窗口圆角外面（桌面上看是
        一小截亮边飞出窗口轮廓）。取不到 DPI 时按 8 算。
        """
        try:
            dpr = float(self.devicePixelRatioF() or 1.0)
            return max(4, int(round(8.0 / max(1.0, dpr))))
        except Exception:
            return 8

    def show_on(self, edge, center):
        g = self._host.geometry()
        t = self.THICK
        r = self._corner_r()
        if edge in ("left", "right"):
            x = g.x() if edge == "left" else g.right() - t + 1
            rect = QtCore.QRect(x, g.y() + r, t, max(2, g.height() - 2 * r))
            self._focus = (center.y() - g.y()) / float(max(1, g.height()))
        else:
            y = g.y() if edge == "top" else g.bottom() - t + 1
            rect = QtCore.QRect(g.x() + r, y, max(2, g.width() - 2 * r), t)
            self._focus = (center.x() - g.x()) / float(max(1, g.width()))
        # 特效强度：粒子数量按档位缩放，关闭档干脆不显示光带
        scale = fx.particle_scale()
        if scale <= 0.0:
            self.hide()
            self._edge = None
            return
        if edge != self._edge or not self._parts:
            n = max(4, int(round(max(18, min(64, int(max(g.width(), g.height()) / 26)))
                                 * scale)))
            self._parts = [[self._rand(), self._rand(), self._rand() * self.LIFE,
                            1.2 + 1.4 * self._rand()] for _ in range(n)]
        self._edge = edge
        if self.geometry() != rect:
            self.setGeometry(rect)
        if not self.isVisible():
            self._since = self._t_last = time.perf_counter()
            self._fade = 0.
            self.show()

    def hide(self):
        self._edge = None
        super().hide()

    def advance(self, now):
        # 和浮标共用帧时钟，不再为每条鼠标移动消息启动一串 singleShot。
        self._fade = _ease_out((now - self._since) / .16)
        dt = now - self._t_last
        self._t_last = now
        for pt in self._parts:
            pt[2] += dt
            pt[0] = (pt[2] % self.LIFE) / self.LIFE
        self.update()

    def paintEvent(self, _ev):
        if self._edge is None:
            return
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        W, H = self.width(), self.height()
        vertical = self._edge in ("left", "right")
        length = H if vertical else W
        r, g, b = _HINT_RGB
        # 光带:边上最亮,往内侧渐隐;沿边方向在浮标附近更亮
        if vertical:
            x0, x1 = (0, W) if self._edge == "left" else (W, 0)
            lg = QtGui.QLinearGradient(x0, 0, x1, 0)
        else:
            y0, y1 = (0, H) if self._edge == "top" else (H, 0)
            lg = QtGui.QLinearGradient(0, y0, 0, y1)
        lg.setColorAt(0.0, QtGui.QColor(r, g, b, round(150 * self._fade)))
        lg.setColorAt(1.0, QtGui.QColor(r, g, b, 0))
        p.fillRect(self.rect(), QtGui.QBrush(lg))
        if vertical:
            sg = QtGui.QLinearGradient(0, 0, 0, H)
        else:
            sg = QtGui.QLinearGradient(0, 0, W, 0)
        f = max(0.0, min(1.0, self._focus))
        sg.setColorAt(0.0, QtGui.QColor(0, 0, 0, 120))
        sg.setColorAt(max(0.0, f - 0.25), QtGui.QColor(0, 0, 0, 120))
        sg.setColorAt(f, QtGui.QColor(0, 0, 0, 0))
        sg.setColorAt(min(1.0, f + 0.25), QtGui.QColor(0, 0, 0, 120))
        sg.setColorAt(1.0, QtGui.QColor(0, 0, 0, 120))
        p.setCompositionMode(QtGui.QPainter.CompositionMode_DestinationOut)
        p.fillRect(self.rect(), QtGui.QBrush(sg))
        # 两头跟着窗口圆角淡出：沿边方向前/后 R 像素渐隐
        rr = min(self._corner_r(), max(4, length // 3))
        if vertical:
            g1 = QtGui.QLinearGradient(0, 0, 0, rr)
            g2 = QtGui.QLinearGradient(0, H, 0, H - rr)
        else:
            g1 = QtGui.QLinearGradient(0, 0, rr, 0)
            g2 = QtGui.QLinearGradient(W, 0, W - rr, 0)
        g1.setColorAt(0.0, QtGui.QColor(0, 0, 0, 255))
        g1.setColorAt(1.0, QtGui.QColor(0, 0, 0, 0))
        g2.setColorAt(0.0, QtGui.QColor(0, 0, 0, 255))
        g2.setColorAt(1.0, QtGui.QColor(0, 0, 0, 0))
        if vertical:
            p.fillRect(QtCore.QRect(0, 0, W, rr), QtGui.QBrush(g1))
            p.fillRect(QtCore.QRect(0, H - rr, W, rr), QtGui.QBrush(g2))
        else:
            p.fillRect(QtCore.QRect(0, 0, rr, H), QtGui.QBrush(g1))
            p.fillRect(QtCore.QRect(W - rr, 0, rr, H), QtGui.QBrush(g2))
        p.setCompositionMode(QtGui.QPainter.CompositionMode_SourceOver)
        # 颗粒:从边上生成,往内侧飘、逐渐淡出
        p.setPen(QtCore.Qt.NoPen)
        p.setOpacity(self._fade)
        for v, u, _age, rad in self._parts:
            depth = v * self.THICK
            along = u * length
            if self._edge == "left":
                x, y = depth, along
            elif self._edge == "right":
                x, y = W - depth, along
            elif self._edge == "top":
                x, y = along, depth
            else:
                x, y = along, H - depth
            p.setBrush(QtGui.QColor(r, g, b, int(220 * (1.0 - v))))
            p.drawEllipse(QtCore.QPointF(x, y), rad, rad)
        p.end()


# ---------------- 网络延迟曲线窗 ----------------
def _chart_colors(theme):
    if is_dark(theme):
        return dict(bg="#202328", surface="#292d34", edge="#3c424c", ink="#f2f5fa",
                    muted="#b6c0ce", grid="#414852", tip="#181c23",
                    lines=("#56d6a0", "#ffb469"))
    return dict(bg="#f2f5f9", surface="#ffffff", edge="#d9e1ec", ink="#192a42",
                muted="#54667d", grid="#e1e7ef", tip="#ffffff",
                lines=("#087953", "#bd5514"))


class _PlatformCard(QtWidgets.QFrame):
    """图例兼统计区。保留原生文字控件，数值变化不挤压曲线。"""

    def __init__(self, name):
        super().__init__()
        self.setObjectName("latencyCard")
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        grid = QtWidgets.QGridLayout(self)
        grid.setContentsMargins(15, 10, 15, 10)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(3)
        label = QtWidgets.QHBoxLayout()
        label.setSpacing(7)
        mark = QtWidgets.QFrame()
        mark.setObjectName("mark")
        mark.setFixedSize(10, 10)
        label.addWidget(mark)
        self.host_name = name
        title = QtWidgets.QLabel(name)
        title.setObjectName("platform")
        label.addWidget(title)
        label.addStretch()
        grid.addLayout(label, 0, 0, 1, 2)
        value = QtWidgets.QHBoxLayout()
        value.setSpacing(5)
        self.current = QtWidgets.QLabel()
        self.current.setMinimumHeight(36)  # 覆盖 26px 读数字高，等待、断线时曲线位置也不变
        self.current.setObjectName("reading")
        self.unit = QtWidgets.QLabel("ms")
        value.addWidget(self.current)
        self.unit.setContentsMargins(0, 9, 0, 0)
        value.addWidget(self.unit)
        value.addStretch()
        grid.addLayout(value, 1, 0, 1, 2)
        grid.setColumnStretch(1, 1)
        self.average = QtWidgets.QLabel()
        self.peak = QtWidgets.QLabel()
        for i, (text, field) in enumerate(((tr("平均"), self.average), (tr("峰值"), self.peak))):
            field.setObjectName("metric")
            grid.addWidget(QtWidgets.QLabel(text), i, 2)
            grid.addWidget(field, i, 3, QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)

    def set_colors(self, colors, color):
        self.setStyleSheet(f"""
            QFrame#latencyCard {{ background: {colors['surface']};
                border: 1px solid {colors['edge']}; border-radius: 13px; }}
            QFrame#latencyCard QLabel {{ color: {colors['muted']}; font-size: 12px;
                border: none; background: transparent; }}
            QFrame#latencyCard QLabel#platform {{ color: {colors['ink']};
                font-size: 14px; font-weight: 600; }}
            QFrame#latencyCard QFrame#mark {{ background: {color}; border-radius: 5px; }}
            QFrame#latencyCard QLabel#reading {{ font-size: 26px; font-weight: 600; }}
            QFrame#latencyCard QLabel#reading[missing="true"] {{
                font-size: 15px; }}
            QFrame#latencyCard QLabel#metric {{ font-weight: 600; }}
            QFrame#latencyCard QLabel[grade="good"] {{ color: {ink(colors, 'good')}; }}
            QFrame#latencyCard QLabel[grade="warn"] {{ color: {ink(colors, 'warn')}; }}
            QFrame#latencyCard QLabel[grade="bad"] {{ color: {ink(colors, 'bad')}; }}
        """)

    def _reading(self, label, value, *, offline=False):
        # 以显示的整数为准，避免平均值四舍五入到阈值后仍显示前一级颜色。
        current = label is self.current
        if value is None:
            text = tr("未连通") if offline else tr("等待探测") if current else "—"
            grade = "bad" if offline else ""
        else:
            value = round(value)
            text = str(value) if current else f"{value} ms"
            grade = latency_kind(value)
        missing = value is None
        if label.property("grade") != grade or label.property("missing") != missing:
            label.setProperty("missing", missing)
            label.setProperty("grade", grade)
            label.style().unpolish(label)
            label.style().polish(label)
        label.setText(text)

    def set_samples(self, samples, stale):
        name = self.host_name
        values = [row.get(name) for _, row in samples]
        valid = [v for v in values if v is not None]
        latest = values[-1] if values and not stale else None
        self.unit.setVisible(latest is not None)
        self._reading(self.current, latest, offline=bool(values) and not stale and latest is None)
        self._reading(self.average, sum(valid) / len(valid) if valid else None)
        self._reading(self.peak, max(valid, default=None))


def _curve(points):
    """单调三次插值直接用贝塞尔段连接采样点，不跨断点，也不在峰值上冲。"""
    path = QtGui.QPainterPath(points[0])
    if len(points) == 1:
        return path
    spans = [max(.0001, b.x() - a.x()) for a, b in zip(points, points[1:])]
    slopes = [(b.y() - a.y()) / h for a, b, h in zip(points, points[1:], spans)]
    tangents = [slopes[0]]
    for i, (a, b) in enumerate(zip(slopes, slopes[1:])):
        w1 = 2 * spans[i + 1] + spans[i]
        w2 = spans[i + 1] + 2 * spans[i]
        tangents.append((w1 + w2) / (w1 / a + w2 / b) if a * b > 0 else 0.)
    tangents.append(0.)  # 末端水平衔接当前值引线，下一次采样到达时不会突然折弯
    for i, h in enumerate(spans):
        dx = h / 3
        path.cubicTo(points[i] + QtCore.QPointF(dx, dx * tangents[i]),
                     points[i + 1] - QtCore.QPointF(dx, dx * tangents[i + 1]), points[i + 1])
    return path


class _HoverTween:
    """由浮标或图表的帧时钟推进。悬停目标中途折返时从当前值接续。"""

    def __init__(self, value=None):
        self.value = self.target = value

    def follow(self, target, tick, duration):
        # 先走完上一目标到当前时刻的位移。高频鼠标事件不能反复把首帧重置成零。
        if self.value != self.target and duration:
            progress = (tick - self.since) / duration
            self.value = (self.target if progress >= 1 else
                          self.start + (self.target - self.start) * _ease_out(progress))
        if self.target != target:
            self.start, self.target, self.since = self.value, target, tick
        if self.value is None or not duration:
            self.value = target
        return self.value


class _Chart(QtWidgets.QWidget):
    """从首轮探测向右生长，填满时间窗后连续滚动。曲线、提示和统计共用实测数据。"""

    def __init__(self, theme, window_s=120, parent=None):
        super().__init__(parent)
        self.window_s = window_s
        self.names = mw_net.hosts()
        self.samples = []
        self._prefix = []
        self._origin = None
        self.now = time.time()
        self._epoch = self.now - time.perf_counter()
        self._frames = FrameTimer(self)
        self._frames.timeout.connect(self._advance)
        self._phase = 1.
        self._clear_hover()
        self._cap = 0
        # 网格缓存连同四角的窗口底色一起覆盖，滚动时无需父窗口先擦一遍背景。
        self.setAttribute(QtCore.Qt.WA_OpaquePaintEvent)
        self.setMinimumHeight(144)
        self.setMouseTracking(True)
        self.set_theme(theme)

    def set_theme(self, theme):
        self.colors = _chart_colors(theme)
        self._bg_key = self._layer_key = self._tip_key = None
        self.update()

    def plot_rect(self):
        return QtCore.QRectF(self.rect()).adjusted(74, 24, -25, -36)

    def update_samples(self, now, history, window_s):
        """慢速读历史，逐帧只更新时钟和画面。切换范围、重开或校时后直接呈现新状态。"""
        tick = time.perf_counter()
        reset = (not self._frames.isActive() or self.window_s != window_s
                 or abs(now - (self._epoch + tick)) > .25)
        if reset:
            self._epoch = now - tick
            self.now = now
            self._clear_hover()
        samples = [r for r in history if now - window_s <= r[0] <= now]
        if self.samples == samples and self.window_s == window_s and (not reset or not self._cap):
            return

        # 只有间隔超过整个时间窗才从左边重新开始。扩大范围时可以重新纳入更早的记录，
        # 环形队列正常淘汰旧点时则保留原来的时间基准。
        prefix = [r for r in history if r[0] < now - window_s][-2:]
        if not samples:
            self._origin = None
        elif prefix and samples[0][0] - prefix[-1][0] > window_s:
            self._origin = samples[0][0]
        elif (self._origin is None or samples[0][0] < self._origin
              or not self.samples or self.samples[-1] not in history):
            self._origin = history[0][0]

        # 左缘留一段跨界曲线和一个计算切线用的点。24 条环形队列刚好滚满时，
        # 从上次画面补回刚出队的点。它们只用于裁切，不进入统计和悬停。
        if not reset and samples and samples[0] in self.samples:
            old = [r for r in self._prefix + self.samples if r[0] < samples[0][0]]
            if len(old) > len(prefix):
                prefix = old[-2:]
        self._prefix = prefix if samples else []
        self.window_s = window_s
        before = self.samples
        self.samples = samples
        self._layer_key = None
        old_cap = self._cap
        self._cap = self._scale_limit(0 if reset else old_cap)
        if not self._cap:
            self._phase = 1.
            self._clear_hover()
            self._frames.stop()
            self.update()
            return

        appended = not reset and samples[-1] != before[-1]
        if not reset and not appended and self._cap == old_cap:
            # 只有左缘旧点过期时，不打断右端正在进行的补间。
            self.update()
            return
        self._phase = 1.
        self._from_cap = old_cap
        self._from_values = None
        if not reset and old_cap:
            if appended:
                # 中断后重新连通的点没有起始值，不能用旧纵轴把它画到图框外。
                continuous = (len(samples) >= 2 and samples[-2] == before[-1]
                              and 0 < samples[-1][0] - samples[-2][0] <= _STALE_S)
                self._from_values = before[-1][1] if continuous else {}
            if self._from_values or old_cap != self._cap:
                self._duration = fx.ms(360, floor=0) / 1000.
                if self._duration:
                    self._started = tick
                    self._phase = 0.
        if self.isVisible() and not self._frames.isActive():
            self._frames.start()
        self.update()

    def _scale_limit(self, old_cap):
        peak = max((row[name] for _, row in self.samples for name in self.names
                    if row.get(name) is not None), default=None)
        if peak is None:
            return 0
        # 峰值刚滑出时，其下坡可能仍在左缘。等线段滑完再缩小上限。
        if self._prefix and self.samples[0][0] - self._prefix[-1][0] <= _STALE_S:
            for name in self.names:
                if self.samples[0][1].get(name) is not None:
                    peak = max(peak, self._prefix[-1][1].get(name) or 0)
        step = 100 if peak < 900 else 500
        target = max(100, math.ceil(peak * 1.1 / step) * step)
        return target if target > old_cap or target <= old_cap * .75 else old_cap

    @QtCore.Slot()
    def _advance(self):
        tick = time.perf_counter()
        self.now = self._epoch + tick
        if self._phase < 1:
            u = min(1., max(0., (tick - self._started) / self._duration))
            self._phase = u * u * (3. - 2. * u)
        self._track_hover(tick)
        self.update()

    def _y(self, plot, name, stamp, value):
        # 在屏幕空间插值。遇到尖峰，旧曲线缩放和新点升起同步，避免先冲出图框。
        height = value / self._cap
        if self._phase < 1:
            old = value
            if stamp == self.samples[-1][0] and self._from_values is not None:
                old = self._from_values.get(name)
            if old is not None:
                height = (1 - self._phase) * old / self._from_cap + self._phase * height
        return plot.bottom() - plot.height() * height

    def runs(self, name, *, include_prefix=False):
        """断线、睡眠或长时间没有探测时拆段，不能把两次成功值连成持续在线。"""
        run = []
        rows = self._prefix + self.samples if include_prefix else self.samples
        for stamp, row in rows:
            value = row.get(name)
            if run and (value is None or stamp - run[-1][0] > _STALE_S):
                yield run
                run = []
            if value is not None:
                run.append((stamp, value))
        if run:
            yield run

    def probe_at(self, pos):
        plot = self.plot_rect()
        if pos is None or not self._cap:
            return None
        # 指向线头圆点时，提示最近一次的实际值和时间。
        last, row = self.samples[-1]
        dx = self._front(plot) - pos.x()
        if self.now - last <= _STALE_S and abs(dx) <= 8:
            for name in self.names:
                if row.get(name) is None:
                    continue
                if math.hypot(dx, pos.y() - self._y(plot, name, last, row[name])) <= 8:
                    return self.samples[-1]
        if not plot.contains(pos) or dx < 0:
            return None
        target = self.now - dx * self.window_s / plot.width()
        if last <= target and self.now - last <= _STALE_S and any(row.get(n) is not None for n in self.names):
            return self.samples[-1]
        near = min(self.samples, key=lambda row: abs(row[0] - target))
        if abs(near[0] - target) <= mw_net.INTERVAL_MS / 1000. * .75:
            return near
        return None

    def _clear_hover(self):
        self._hover = self._tip = None
        self._focus = _HoverTween()
        self._opacity = _HoverTween(0.)
        self._side = _HoverTween()

    def _track_hover(self, tick):
        if self._hover is None and self._tip is None:
            return
        probe = self.probe_at(self._hover)
        duration = fx.ms(125, floor=0) / 1000.
        self._opacity.follow(1. if probe else 0., tick, duration)
        if probe is not None:
            self._tip = probe
            plot = self.plot_rect()
            x = max(plot.left(), min(self._front(plot), self._hover.x()))
            self._focus.follow(x, tick, duration)
        elif self._tip is not None and not self._opacity.value:
            self._tip = None
            self._focus = _HoverTween()
            self._side = _HoverTween()

    def mouseMoveEvent(self, ev):
        if ev.source() == QtCore.Qt.MouseEventSynthesizedByQt:
            return
        # 每秒数百次鼠标事件只改变目标位置，统一在下一次屏幕刷新时绘制。
        self._hover = ev.position()
        self._track_hover(time.perf_counter())

    def leaveEvent(self, ev):
        self._hover = None
        self._track_hover(time.perf_counter())
        super().leaveEvent(ev)

    def hideEvent(self, ev):
        self._frames.stop()
        self._clear_hover()
        super().hideEvent(ev)

    def _left_time(self):
        cutoff = self.now - self.window_s
        return max(self._origin, cutoff) if self._origin is not None else cutoff

    def _x(self, plot, stamp):
        return plot.left() + (stamp - self._left_time()) * plot.width() / self.window_s

    def _front(self, plot):
        return max(plot.left(), min(plot.right(), self._x(plot, self.now)))

    def _grid(self, plot):
        """缓存面板和坐标文字。悬停和时间轴滚动只需重绘数据层。"""
        dpr = self.devicePixelRatioF()
        cap = self._from_cap if self._phase < .5 else self._cap
        filling = self._origin is not None and self.now - self._origin < self.window_s
        key = (self.size(), self.pos(), dpr, self.window_s, cap, self.font(), filling)
        if self._bg_key == key:
            return self._bg
        c = self.colors
        pm = QtGui.QPixmap(math.ceil(self.width() * dpr), math.ceil(self.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        with QtGui.QPainter(pm) as q:
            popup_backdrop.paint_under(self, q, c["bg"])
            q.setRenderHint(QtGui.QPainter.Antialiasing)
            q.setPen(QtGui.QColor(c["edge"]))
            q.setBrush(QtGui.QColor(c["surface"]))
            q.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 14, 14)
            f = self.font()
            f.setPixelSize(12)
            q.setFont(f)
            scale_ink = QtGui.QColor(ink(c, "number"))
            for i in range(6):
                y = plot.bottom() - plot.height() * i / 5
                q.setPen(QtGui.QColor(c["grid"]))
                q.drawLine(QtCore.QPointF(plot.left(), y), QtCore.QPointF(plot.right(), y))
                q.setPen(scale_ink)
                q.drawText(QtCore.QRectF(3, y - 10, plot.left() - 14, 20),
                           QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter,
                           "%d ms" % round(cap * i / 5))
            count = 3 if self.window_s == 30 else 4
            for i in range(count + 1):
                x = plot.left() + plot.width() * i / count
                if 0 < i < count:
                    q.setPen(QtGui.QPen(QtGui.QColor(c["grid"]), 1, QtCore.Qt.DotLine))
                    q.drawLine(QtCore.QPointF(x, plot.top()), QtCore.QPointF(x, plot.bottom()))
                elapsed = round(self.window_s * i / count)
                if filling:
                    label = trp("{0} 秒", elapsed)
                else:
                    label = tr("现在") if i == count else trp("{0} 秒前", self.window_s - elapsed)
                q.setPen(scale_ink)
                q.drawText(QtCore.QRectF(x - 42, plot.bottom() + 6, 84, 22),
                           QtCore.Qt.AlignCenter, label)
        self._bg, self._bg_key = pm, key
        return pm

    def _draw_series(self, p, plot, live):
        self._hover_paths = {name: [] for name in self.names}
        last = self.samples[-1][0]
        # 把引线和渐变铺到下次探测可能到达的位置，统一裁到「现在」。
        # 这样滚动时不必重画，新增实测段时填色也不会突然多出一块。
        edge = plot.right() + plot.width() * _STALE_S / self.window_s + 2
        for i, name in enumerate(self.names):
            color = QtGui.QColor(self.colors["lines"][i])
            gradient = QtGui.QLinearGradient(plot.topLeft(), plot.bottomLeft())
            shade = QtGui.QColor(color)
            shade.setAlpha(62)
            gradient.setColorAt(0, shade)
            shade.setAlpha(6)
            gradient.setColorAt(1, shade)
            for run in self.runs(name, include_prefix=True):
                if run[-1][0] < self.samples[0][0]:
                    continue
                points = [QtCore.QPointF(self._x(plot, t), self._y(plot, name, t, v)) for t, v in run]
                path = _curve(points)
                self._hover_paths[name].append((run, path))
                tail = live and run[-1][0] == last
                if len(points) > 1 or tail:
                    area = QtGui.QPainterPath(path)
                    end = edge if tail else points[-1].x()
                    if tail:
                        area.lineTo(edge, points[-1].y())
                    area.lineTo(end, plot.bottom())
                    area.lineTo(points[0].x(), plot.bottom())
                    p.fillPath(area, gradient)
                p.setBrush(QtCore.Qt.NoBrush)
                p.setPen(QtGui.QPen(color, 2.2, QtCore.Qt.SolidLine,
                                    QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
                p.drawPath(path)
                if tail:
                    guide = QtGui.QColor(color)
                    guide.setAlpha(160)
                    p.setPen(QtGui.QPen(guide, 1.8))
                    p.drawLine(points[-1], QtCore.QPointF(edge, points[-1].y()))
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(color)
                for point in points:
                    p.drawEllipse(point, 2.3, 2.3)

    def _draw_history(self, p, plot):
        last, row = self.samples[-1]
        live = self.now - last <= _STALE_S
        p.save()
        front = self._front(plot)
        p.setClipRect(QtCore.QRectF(plot.left() - 3, plot.top() - 6,
                                   front - plot.left() + 3, plot.height() + 12))
        if self._phase < 1:
            self._draw_series(p, plot, live)
        else:
            # 稳定期间缓存透明的数据层。以建缓存时的时间为基准，避免逐帧取整累积误差。
            dpr = self.devicePixelRatioF()
            key = (self.size(), dpr, live)
            if self._layer_key != key:
                extra = math.ceil(plot.width() * _STALE_S / self.window_s)
                layer = QtGui.QPixmap(QtCore.QSize(self.width() + extra, self.height()) * dpr)
                layer.setDevicePixelRatio(dpr)
                layer.fill(QtCore.Qt.transparent)
                with QtGui.QPainter(layer) as q:
                    q.setRenderHint(QtGui.QPainter.Antialiasing)
                    self._draw_series(q, plot, live)
                self._layer, self._layer_key, self._layer_time = layer, key, self._left_time()
            shift = (self._layer_time - self._left_time()) * plot.width() / self.window_s
            draw_slide(p, self._layer, QtCore.QPointF(shift, 0.))
        p.restore()
        if live:
            # 线头大圆点指示当前读数，沿线的小点是实际探测。
            for i, name in enumerate(self.names):
                if row.get(name) is None:
                    continue
                head = QtCore.QPointF(front, self._y(plot, name, last, row[name]))
                color = QtGui.QColor(self.colors["lines"][i])
                halo = QtGui.QColor(color)
                halo.setAlpha(50)
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(halo)
                p.drawEllipse(head, 8., 8.)
                p.setPen(QtGui.QPen(QtGui.QColor(self.colors["surface"]), 1.5))
                p.setBrush(color)
                p.drawEllipse(head, 4.5, 4.5)

    def _marker_y(self, name, stamp):
        """只让亮点沿已画出的贝塞尔段滑动。断线处不插点，读数也不参与插值。"""
        plot = self.plot_rect()
        # 坐标换算到时间戳时允许半个逻辑像素的舍入误差，孤立的实测点也能命中。
        tolerance = .5 * self.window_s / plot.width()
        if self.now - self.samples[-1][0] <= _STALE_S:
            stamp = min(stamp, self.samples[-1][0])
        for run, path in self._hover_paths[name]:
            if not run[0][0] - tolerance <= stamp <= run[-1][0] + tolerance:
                continue
            stamp = max(run[0][0], min(stamp, run[-1][0]))
            for i, (t, value) in enumerate(run):
                if t == stamp:
                    return self._y(plot, name, t, value)
                if t > stamp:
                    t0 = run[i - 1][0]
                    # _curve 的两个横向控制点在 1/3 和 2/3，参数正好是时间比例。
                    u = (stamp - t0) / (t - t0)
                    v = 1. - u
                    a, b, c, d = (path.elementAt(3 * (i - 1) + j).y for j in range(4))
                    return a * v**3 + 3 * b * u * v**2 + 3 * c * u**2 * v + d * u**3
        return None

    def _draw_hover(self, p, plot):
        if self._tip is None or not self._opacity.value:
            return
        c = self.colors
        x = max(plot.left(), min(self._front(plot), self._focus.value))
        focus_time = self._left_time() + (x - plot.left()) * self.window_s / plot.width()
        stamp, row = self.probe_at(QtCore.QPointF(x, plot.center().y())) or self._tip
        p.save()
        p.setOpacity(self._opacity.value)
        p.setPen(QtGui.QPen(QtGui.QColor(c["muted"]), 1, QtCore.Qt.DashLine))
        p.drawLine(QtCore.QPointF(x, plot.top()), QtCore.QPointF(x, plot.bottom()))
        for i, name in enumerate(self.names):
            y = self._marker_y(name, focus_time)
            if y is not None:
                p.setBrush(QtGui.QColor(c["lines"][i]))
                p.setPen(QtGui.QPen(QtGui.QColor(c["surface"]), 1.5))
                p.drawEllipse(QtCore.QPointF(x, y), 5., 5.)

        pm, width = self._tooltip(stamp, row)
        # 能放下就留在原侧，避免边界附近反复翻转。换边也使用同一个帧时钟。
        side = self._side.target or 0.
        target_x = self._focus.target
        # 小屏上两侧都放不下时选空间较大的一侧，中心留出防抖区。
        middle = self.width() / 2
        if target_x > max(middle + 8, self.width() - width - 20):
            side = 1.
        elif target_x < min(middle - 8, plot.left() + width + 14):
            side = 0.
        mix = self._side.follow(side, time.perf_counter(), fx.ms(125, floor=0) / 1000.)
        left = min(self.width() - width - 6, max(6., x + 14 - mix * (width + 28)))
        top = plot.top() + 1 + (1 - self._opacity.value) * 4
        p.drawPixmap(QtCore.QPointF(left - 1, top - 1), pm)
        p.restore()

    def _tooltip(self, stamp, row):
        """读数和秒数不变时复用已排版的提示框，移动和淡入淡出只合成一次。"""
        age = max(0, round(self.now - stamp))
        dpr = self.devicePixelRatioF()
        f = self.font()
        f.setPixelSize(12)
        key = (age, row, dpr, f)
        if self._tip_key == key:
            return self._tip_image
        c = self.colors
        fm = QtGui.QFontMetrics(f, self)
        title = trp("{0} 秒前", age)
        values = ["%d ms" % round(row[name]) if row.get(name) is not None else tr("未连通")
                  for name in self.names]
        width = max(fm.horizontalAdvance(name) for name in self.names) + 58
        width += max(fm.horizontalAdvance(text) for text in (*values, "88888 ms", tr("未连通")))
        pm = QtGui.QPixmap(math.ceil((width + 2) * dpr), math.ceil(80 * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(QtCore.Qt.transparent)
        with QtGui.QPainter(pm) as p:
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            p.setFont(f)
            box = QtCore.QRectF(1, 1, width, 78)
            p.setPen(QtGui.QColor(c["edge"]))
            p.setBrush(QtGui.QColor(c["tip"]))
            p.drawRoundedRect(box, 10, 10)
            p.setPen(QtGui.QColor(ink(c, "number")))
            p.drawText(box.adjusted(12, 4, -12, -52), QtCore.Qt.AlignVCenter, title)
            for i, (name, text) in enumerate(zip(self.names, values)):
                y = box.top() + 37 + 22 * i
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(QtGui.QColor(c["lines"][i]))
                p.drawEllipse(QtCore.QPointF(box.left() + 15, y), 3.5, 3.5)
                line = QtCore.QRectF(box.left() + 26, y - 10, width - 38, 20)
                p.setPen(QtGui.QColor(c["ink"]))
                p.drawText(line, QtCore.Qt.AlignVCenter, name)
                ms = row.get(name)
                p.setPen(QtGui.QColor(ink(c, latency_kind(ms) if ms is not None else "bad")))
                p.drawText(line, QtCore.Qt.AlignVCenter | QtCore.Qt.AlignRight, text)
        self._tip_image, self._tip_key = (pm, width), key
        return self._tip_image

    def _empty(self, p):
        c = self.colors
        popup_backdrop.paint_under(self, p, c["bg"])
        p.setPen(QtGui.QColor(c["edge"]))
        p.setBrush(QtGui.QColor(c["surface"]))
        p.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 14, 14)
        p.setPen(QtGui.QColor(ink(c, "bad") if self.samples else c["muted"]))
        p.drawText(self.rect(), QtCore.Qt.AlignCenter, tr("所选时段内未连通") if self.samples
                   else tr("还没有探测数据（等几秒）"))

    def paintEvent(self, _ev):
        plot = self.plot_rect()
        with QtGui.QPainter(self) as p:
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            if not self._cap:
                self._empty(p)
                return
            p.drawPixmap(0, 0, self._grid(plot))
            if self._phase < 1 and self._from_cap != self._cap:
                # 刻度换挡时淡出再淡入，避免短时间连续换数字。
                cover = QtGui.QColor(self.colors["surface"])
                cover.setAlphaF(1 - abs(2 * self._phase - 1))
                p.fillRect(QtCore.QRectF(3, plot.top() - 10, plot.left() - 8,
                                         plot.height() + 20), cover)
            self._draw_history(p, plot)
            self._draw_hover(p, plot)


class NetChartDialog(QtWidgets.QDialog):
    """只读主窗口探测结果，隐藏时暂停绘图和统计。"""

    def __init__(self, parent, theme):
        super().__init__(parent)
        from ui.qt_main.settings_widgets import SegmentedControl

        self.setWindowTitle(tr("模组平台连接延迟"))
        self.setObjectName("netChart")
        fit_window(self, 520, 340, 800, 490)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(18, 15, 18, 10)
        layout.setSpacing(12)
        header = QtWidgets.QHBoxLayout()
        self.title = QtWidgets.QLabel(tr("延迟趋势"))
        header.addWidget(self.title)
        header.addSpacing(6)
        self.stats = DataLabel(theme=theme)
        header.addWidget(self.stats, 1)
        self.range_bar = SegmentedControl(
            [(tr("30 秒"), 30), (tr("1 分钟"), 60), (tr("2 分钟"), 120)],
            value=120, theme=theme, height=30)
        self.range_bar.valueChanged.connect(self._tick)
        header.addWidget(self.range_bar)
        layout.addLayout(header)
        summaries = QtWidgets.QHBoxLayout()
        summaries.setSpacing(12)
        self.cards = {name: _PlatformCard(name) for name in mw_net.hosts()}
        for card in self.cards.values():
            summaries.addWidget(card, 1)
        layout.addLayout(summaries)
        self.chart = _Chart(theme, parent=self)
        layout.addWidget(self.chart, 1)
        footer = QtWidgets.QHBoxLayout()
        self.note = QtWidgets.QLabel(tr("按当前线路测连接耗时，不调用 API，不消耗配额"))
        footer.addWidget(self.note)
        self.scene = Scenery("lighthouse", theme, height=38)
        footer.addWidget(self.scene, 1)
        layout.addLayout(footer)
        self.set_theme(theme)
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(200)  # 只查内存里的历史，不决定画面帧率
        self._timer.timeout.connect(self._tick)
        self._last_stats = None

    def _popup_background_changed(self):
        self.chart._bg_key = None
        self.chart.update()

    @QtCore.Slot()
    def _tick(self):
        now = time.time()
        self.chart.update_samples(now, mw_net.rtt_samples(), self.range_bar.value())
        samples = self.chart.samples
        stale = bool(samples and now - samples[-1][0] > _STALE_S)
        if self._last_stats != (samples, stale):
            self._last_stats = (samples, stale)
            self.stats.setText(tr("1 次探测") if len(samples) == 1 else trp("{0} 次探测", len(samples)))
            for card in self.cards.values():
                card.set_samples(samples, stale)

    def showEvent(self, event):
        super().showEvent(event)
        self._tick()
        self._timer.start()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def set_theme(self, theme):
        self.chart.set_theme(theme)
        self.scene.set_theme(theme)
        self.range_bar.set_theme(theme)
        self.stats.set_theme(theme)
        c = self.chart.colors
        self.setStyleSheet(f"QDialog#netChart {{ background: {c['bg']}; }}")
        self.title.setStyleSheet(f"color: {c['ink']}; font-size: 18px; font-weight: 600;")
        for i, card in enumerate(self.cards.values()):
            card.set_colors(c, c["lines"][i])
        for label in (self.stats, self.note):
            set_muted_label(label, theme, font_size=12)
