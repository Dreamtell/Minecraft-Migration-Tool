# ui/qt_main/net_float.py
"""Qt 版网络浮标 + 延迟曲线窗口。

Tk 版(ui/net_float.py,1900 行)大半篇幅在对付 Tk 没有真透明:手写 UpdateLayeredWindow、
自己算拖动、自己判断前台、贴边收纳全靠轮询。Qt 有 WA_TranslucentBackground 和
Qt.Tool(从属窗口),这些都不用再手写:
  · 圆形 + 抗锯齿边 + 阴影:QPainter 直接画,背景真透明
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
from ui.qt_main.dialog_style import set_muted_label
from ui.qt_win import fit_window
from ui.qt_scenery import Scenery
from utils.i18n import tr, trp  # noqa: E402

# 状态 → (底色, 环色, 悬停环色);取自 Tk 版 ui/net_float.py 的 _GOOD_* / _BAD_*
_COLORS = {
    "ok":      ((24, 55, 32), (67, 160, 71), (102, 187, 106)),
    "warn":    ((60, 46, 16), (255, 160, 0), (255, 183, 77)),
    "fail":    ((58, 24, 24), (229, 57, 53), (239, 83, 80)),
    "unknown": ((38, 50, 56), (120, 144, 156), (144, 164, 174)),
}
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
    """主窗口上的圆形网络浮标。clicked:单击;moved(dx, dy):拖动结束,新的相对偏移。"""

    clicked = QtCore.Signal()
    moved = QtCore.Signal(int, int)

    def __init__(self, host, size=56, rel=None, dock=True, edge_fx=True, shadow=True):
        super().__init__(host, QtCore.Qt.Tool | QtCore.Qt.FramelessWindowHint
                         | QtCore.Qt.NoDropShadowWindowHint)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
        self._host = host
        self._d = max(40, min(96, int(size or 56)))
        self.setFixedSize(self._full(), self._full())
        self._state = "unknown"
        self._ms = None
        self._hover = False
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
        self._morph_t0 = None    # 正在交叉溶解换形态(开始时间)
        self._glow = None
        self._poll = QtCore.QTimer(self)
        self._poll.timeout.connect(self._poll_hover)
        self._anim = QtCore.QTimer(self)
        self._anim.setTimerType(QtCore.Qt.PreciseTimer)
        self._anim.timeout.connect(self._anim_tick)
        if rel and all(isinstance(v, int) and v >= 0 for v in rel):
            self._rel = (int(rel[0]), int(rel[1]))
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setToolTip(tr("网络延迟浮标:单击看曲线,按住拖动换位置"))
        host.installEventFilter(self)
        if host.isVisible():
            self._restore_dock()
            self._place()
            self.show()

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
        if self._docked and not self._peek and self._morph_t0 is None:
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
        if self._docked:
            self._poll.start(_POLL_MS)

    def set_dock_enabled(self, on):
        self.dock_enabled = bool(on)
        if not self.dock_enabled and self._docked:
            self._undock()
        elif self.dock_enabled and not self._docked:
            self._restore_dock()
        self._place()
        self.update()

    def set_shadow(self, on):
        self.shadow = bool(on)
        self.update()

    def set_edge_fx(self, on):
        self.edge_fx = bool(on)
        if not self.edge_fx and self._glow is not None:
            self._glow.hide()

    def _undock(self):
        self._docked = None
        self._peek = False
        self._morph_t0 = None
        self._poll.stop()

    def _cursor_inside(self):
        return self.frameGeometry().contains(QtGui.QCursor.pos())

    def _poll_hover(self):
        """贴边时每 120ms 按真实光标判定展开/收缩(不靠 Enter/Leave)。"""
        if not self._docked or self._dragging or not self.isVisible():
            return
        inside = self._cursor_inside()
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
        """换形态:过渡期窗口先取完整尺寸,两张形态逐帧交叉溶解,结束落到目标尺寸。"""
        if on == self._peek:
            return
        self._peek = bool(on)
        self._morph_t0 = time.perf_counter()
        self._place()                    # 过渡期:_cur_wh 给完整尺寸
        self._ensure_anim()

    def _ensure_anim(self):
        if not self._anim.isActive():
            self._anim.start(8)

    def _anim_tick(self):
        busy = False
        if self._morph_t0 is not None:
            if (time.perf_counter() - self._morph_t0) * 1000.0 >= _MORPH_MS:
                self._morph_t0 = None
                self._place()            # 落到目标尺寸(贴边锚点不变,这一步看不见)
            else:
                busy = True
        if self._hint is not None:
            busy = True
        self.update()
        if not busy:
            self._anim.stop()

    def _fade_glow(self, target):
        """光带淡入淡出：直接改窗口不透明度，160ms 走完，避免"啪"地出现/消失。"""
        g = self._glow
        if g is None:
            return
        try:
            今 = float(g.windowOpacity())
        except Exception:
            return
        if abs(今 - target) < 0.01:
            return
        步 = 0.16 if target > 今 else -0.16
        新 = max(0.0, min(1.0, 今 + 步))
        try:
            g.setWindowOpacity(新)
        except Exception:
            return
        if target > 0 and 新 < 1.0:
            QtCore.QTimer.singleShot(16, lambda: self._fade_glow(target))
        elif target <= 0 and 新 > 0.0:
            QtCore.QTimer.singleShot(16, lambda: self._fade_glow(target))
        elif target <= 0:
            try:
                g.hide()
            except Exception:
                pass

    def _show_glow(self, edge):
        if not self.edge_fx or edge is None:
            if self._glow is not None:
                self._glow.hide()
            return
        if self._glow is None:
            self._glow = _EdgeGlow(self._host)
            try:
                self._glow.setWindowOpacity(0.0)
            except Exception:
                pass
        c = self.frameGeometry().center()
        self._glow.show_on(edge, c)
        self._fade_glow(1.0)
        self.raise_()                    # 光带在主窗口之上、浮标之下

    def eventFilter(self, obj, ev):
        if obj is self._host:
            t = ev.type()
            if t in (QtCore.QEvent.Move, QtCore.QEvent.Resize):
                self._place()
            elif t == QtCore.QEvent.Show:
                self._place()
                self.show()
            elif t == QtCore.QEvent.Hide:
                # 主窗口收进托盘(hide)时浮标一起藏;最小化由系统带着从属窗口隐藏
                self.hide()
                if self._glow is not None:
                    self._glow.hide()
        return False

    # ---------- 数据 ----------
    def update_state(self, result):
        """result:{平台: 耗时ms 或 None}(mw_net.probe 的返回)。"""
        result = dict(result or {})
        ok = [v for v in result.values() if v]
        if not result:
            self._state, self._ms = "unknown", None
        elif len(ok) == len(result):
            self._state, self._ms = "ok", max(ok)
        elif ok:
            self._state, self._ms = "warn", max(ok)
        else:
            self._state, self._ms = "fail", None
        self.setToolTip("\n".join(
            ["%s:%s" % (k, ("%d ms" % v) if v else tr("不通")) for k, v in result.items()]
            + [tr("单击看延迟曲线,按住拖动换位置")]))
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
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        if self._docked:
            if self._morph_t0 is not None:
                k = _ease_out((time.perf_counter() - self._morph_t0) * 1000.0 / _MORPH_MS)
                a_circle = k if self._peek else 1.0 - k
            else:
                a_circle = 1.0 if self._peek else 0.0
            if a_circle < 1.0:
                p.setOpacity(1.0 - a_circle)
                self._paint_tab(p)
            if a_circle > 0.0:
                p.setOpacity(a_circle)
                self._paint_circle(p)
        else:
            self._paint_circle(p)
        p.end()

    def _paint_tab(self, p):
        """收纳态:贴边的胶囊小标签,只留状态色条(22px 放不下数字)。"""
        tile, ring, ring_hover = _COLORS.get(self._state, _COLORS["unknown"])
        r = self._tab_rect()
        rad = min(r.width(), r.height()) / 2.0
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(*tile))
        p.drawRoundedRect(r, rad, rad)
        inner = r.adjusted(5, 5, -5, -5)
        ir = min(inner.width(), inner.height()) / 2.0
        p.setBrush(QtGui.QColor(*ring))
        p.drawRoundedRect(inner, ir, ir)

    def _paint_circle(self, p):
        tile, ring, ring_hover = _COLORS.get(self._state, _COLORS["unknown"])
        r = self._circle_rect()
        # 阴影:往下偏 2px 的半透明黑圆(设置里可关,同 Tk 版 net_float_shadow)
        p.setPen(QtCore.Qt.NoPen)
        if self.shadow:
            p.setBrush(QtGui.QColor(0, 0, 0, 70))
            p.drawEllipse(r.translated(0, 2))
        # 底 + 环
        p.setBrush(QtGui.QColor(*tile))
        pen = QtGui.QPen(QtGui.QColor(*(ring_hover if self._hover else ring)))
        pen.setWidthF(max(2.0, self._d / 18.0))
        p.setPen(pen)
        inset = pen.widthF() / 2
        p.drawEllipse(r.adjusted(inset, inset, -inset, -inset))
        # 文字:数字 + 单位
        p.setPen(QtGui.QColor("#ffffff"))
        f = p.font()
        if self._ms is not None:
            num = str(self._ms) if self._ms < 1000 else "%.1fs" % (self._ms / 1000.0)
            f.setPixelSize(int(self._d * (0.30 if len(num) <= 3 else 0.24)))
            f.setBold(True)
            p.setFont(f)
            p.drawText(r.adjusted(0, -self._d * 0.10, 0, 0), QtCore.Qt.AlignCenter, num)
            f.setPixelSize(max(8, int(self._d * 0.16)))
            f.setBold(False)
            p.setFont(f)
            p.setPen(QtGui.QColor(255, 255, 255, 180))
            p.drawText(r.adjusted(0, self._d * 0.34, 0, 0), QtCore.Qt.AlignHCenter
                       | QtCore.Qt.AlignTop, "ms")
        else:
            f.setPixelSize(int(self._d * 0.34))
            f.setBold(True)
            p.setFont(f)
            p.drawText(r, QtCore.Qt.AlignCenter, "×" if self._state == "fail" else "…")
        # 拖动中"将要吸附":外圈一道呼吸的亮绿环
        if self._hint is not None:
            ph = (time.perf_counter() - self._hint_t0) * 2.0 * math.pi / 0.9
            c = QtGui.QColor(*_HINT_RGB)
            c.setAlpha(int(110 + 110 * (0.5 + 0.5 * math.sin(ph))))
            hp = QtGui.QPen(c)
            hp.setWidthF(2.0)
            p.setPen(hp)
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawEllipse(r.adjusted(-3, -3, 3, 3))

    # ---------- 鼠标 ----------
    def enterEvent(self, _ev):
        self._hover = True
        if self._docked and not self._peek and not self._dragging:
            self._set_peek(True)          # 立刻展开;收回由 _poll_hover 按真实光标决定
        self.update()

    def leaveEvent(self, _ev):
        self._hover = False
        self.update()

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
        if not self._dragging:
            self._dragging = True
            if self._docked:
                # 从边上拖走:先变回完整的圆,按圆的尺寸重算指针偏移,免得一拖就跳
                off = self._press[1] - (self._circle_rect().topLeft().toPoint()
                                        - QtCore.QPoint(_MARGIN, _MARGIN))
                self._undock()
                self._press = (self._press[0], off)
        # 拖动公式(Tk 版第 4 条坑):指针屏幕坐标 - 主窗口客户区屏幕坐标 - 指针在浮标内的偏移
        origin = self._host.geometry().topLeft()
        tl = g - origin - self._press[1]
        self._rel = self._clamp(tl.x(), tl.y())
        self._place()
        edge = self._detect_edge() if self.dock_enabled else None
        if edge != self._hint:
            self._hint = edge
            self._hint_t0 = time.perf_counter()
            if edge is not None:
                self._ensure_anim()
        self._show_glow(edge)

    def mouseReleaseEvent(self, ev):
        if ev.button() != QtCore.Qt.LeftButton or self._press is None:
            return
        self._press = None
        if self._dragging:
            self._dragging = False
            edge, self._hint = self._hint, None
            if self._glow is not None:
                self._glow.hide()
            if edge is not None:
                # 松手吸附:光标还在上面,先停在展开态,离开后由轮询收成小标签
                self._docked, self._peek, self._out_polls = edge, True, 0
                self._place()
                self._poll.start(_POLL_MS)
            self.update()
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
        self._t_last = time.perf_counter()
        self._timer = QtCore.QTimer(self)
        self._timer.setTimerType(QtCore.Qt.PreciseTimer)
        self._timer.timeout.connect(self._tick)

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
            self.show()
        if not self._timer.isActive():
            self._t_last = time.perf_counter()
            self._timer.start(8)

    def hide(self):
        self._edge = None
        self._timer.stop()
        super().hide()

    def _tick(self):
        now = time.perf_counter()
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
        lg.setColorAt(0.0, QtGui.QColor(r, g, b, 150))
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
    from ui.qt_main.look import is_dark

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
        self.current.setMinimumHeight(34)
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
            QFrame#latencyCard QLabel#reading {{ color: {color};
                font-size: 26px; font-weight: 600; }}
            QFrame#latencyCard QLabel#reading[missing="true"] {{
                font-size: 15px; color: {colors['muted']}; }}
            QFrame#latencyCard QLabel#metric {{ color: {colors['ink']}; font-weight: 600; }}
        """)

    def set_samples(self, samples, stale):
        name = self.host_name
        values = [row.get(name) for _, row in samples]
        valid = [v for v in values if v is not None]
        latest = values[-1] if values and not stale else None
        missing = latest is None
        if self.current.property("missing") != missing:
            self.current.setProperty("missing", missing)
            self.current.style().unpolish(self.current)
            self.current.style().polish(self.current)
        self.unit.setVisible(not missing)
        if missing:
            self.current.setText(tr("等待探测") if not values or stale else tr("未连通"))
        else:
            self.current.setText(str(round(latest)))
        self.average.setText("%d ms" % round(sum(valid) / len(valid)) if valid else "—")
        self.peak.setText("%d ms" % round(max(valid)) if valid else "—")


def _curve(points):
    """单调三次插值直接用贝塞尔段连接采样点，不跨断点，也不在峰值上冲。"""
    path = QtGui.QPainterPath(points[0])
    if len(points) < 3:
        if len(points) == 2:
            path.lineTo(points[1])
        return path
    spans = [max(.0001, b.x() - a.x()) for a, b in zip(points, points[1:])]
    slopes = [(b.y() - a.y()) / h for a, b, h in zip(points, points[1:], spans)]
    tangents = [slopes[0]]
    for i, (a, b) in enumerate(zip(slopes, slopes[1:])):
        w1 = 2 * spans[i + 1] + spans[i]
        w2 = spans[i + 1] + 2 * spans[i]
        tangents.append((w1 + w2) / (w1 / a + w2 / b) if a * b > 0 else 0.)
    tangents.append(slopes[-1])
    for i, h in enumerate(spans):
        dx = h / 3
        path.cubicTo(points[i] + QtCore.QPointF(dx, dx * tangents[i]),
                     points[i + 1] - QtCore.QPointF(dx, dx * tangents[i + 1]), points[i + 1])
    return path


class _Chart(QtWidgets.QWidget):
    """横轴始终以当前时刻为右端。曲线、提示和统计使用同一轮探测。"""

    def __init__(self, theme, window_s=120, parent=None):
        super().__init__(parent)
        self.window_s = window_s
        self.names = mw_net.hosts()
        self.samples = []
        self.now = time.time()
        self._hover = None
        self._cap = 0
        self.setMinimumHeight(144)
        self.setMouseTracking(True)
        self.set_theme(theme)

    def set_theme(self, theme):
        self.colors = _chart_colors(theme)
        self._bg_key = None
        self.update()

    def plot_rect(self):
        return QtCore.QRectF(self.rect()).adjusted(74, 24, -25, -36)

    def refresh_interval_ms(self):
        """按时间轴每次约移动一个逻辑像素安排刷新；空图只轮询是否有新结果。"""
        if not self._cap:
            return 500
        return max(16, min(125, int(1000 * self.window_s / max(1, self.plot_rect().width()))))

    def update_samples(self, now, samples, window_s):
        self.now = now
        if self.samples != samples or self.window_s != window_s:
            if self.window_s != window_s:
                self.window_s = window_s
                self._hover = None
                self._cap = 0
            self.samples = samples
            peak = max((row[name] for _, row in samples for name in self.names
                        if row.get(name) is not None), default=None)
            if peak is None:
                self._cap = 0
                self.update()
                return
            # 留出峰值上方空间，刻度取整。小幅波动时保留上限，避免整条线跳动。
            step = 100 if peak < 900 else 500
            target = max(100, math.ceil(peak * 1.1 / step) * step)
            if target > self._cap or target <= self._cap * .75:
                self._cap = target
        elif not self._cap:
            return
        self.update()

    def runs(self, name):
        """断线、睡眠或长时间没有探测时拆段，不能把两次成功值连成持续在线。"""
        run = []
        for stamp, row in self.samples:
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
        if pos is None or not self._cap or not plot.contains(pos):
            return None
        target = self.now - (plot.right() - pos.x()) * self.window_s / plot.width()
        near = min(self.samples, key=lambda row: abs(row[0] - target))
        if abs(near[0] - target) <= mw_net.INTERVAL_MS / 1000. * .75:
            return near
        return None

    def mouseMoveEvent(self, ev):
        self._hover = ev.position()
        self.update()

    def leaveEvent(self, ev):
        self._hover = None
        self.update()

    def hideEvent(self, ev):
        self._hover = None
        super().hideEvent(ev)

    def _x(self, plot, stamp):
        return plot.right() - (self.now - stamp) * plot.width() / self.window_s

    def _grid(self, plot):
        """缓存面板和坐标文字。悬停和时间轴滚动只需重绘数据层。"""
        dpr = self.devicePixelRatioF()
        key = (self.size(), dpr, self.window_s, self._cap, self.font())
        if self._bg_key == key:
            return self._bg
        c = self.colors
        pm = QtGui.QPixmap(self.size() * dpr)
        pm.setDevicePixelRatio(dpr)
        pm.fill(QtCore.Qt.transparent)
        with QtGui.QPainter(pm) as q:
            q.setRenderHint(QtGui.QPainter.Antialiasing)
            q.setPen(QtGui.QColor(c["edge"]))
            q.setBrush(QtGui.QColor(c["surface"]))
            q.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 14, 14)
            f = self.font()
            f.setPixelSize(12)
            q.setFont(f)
            for i in range(6):
                y = plot.bottom() - plot.height() * i / 5
                q.setPen(QtGui.QColor(c["grid"]))
                q.drawLine(QtCore.QPointF(plot.left(), y), QtCore.QPointF(plot.right(), y))
                q.setPen(QtGui.QColor(c["muted"]))
                q.drawText(QtCore.QRectF(3, y - 10, plot.left() - 14, 20),
                           QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter,
                           "%d ms" % round(self._cap * i / 5))
            count = 3 if self.window_s == 30 else 4
            for i in range(count + 1):
                x = plot.left() + plot.width() * i / count
                if 0 < i < count:
                    q.setPen(QtGui.QPen(QtGui.QColor(c["grid"]), 1, QtCore.Qt.DotLine))
                    q.drawLine(QtCore.QPointF(x, plot.top()), QtCore.QPointF(x, plot.bottom()))
                ago = round(self.window_s * (count - i) / count)
                q.setPen(QtGui.QColor(c["muted"]))
                q.drawText(QtCore.QRectF(x - 42, plot.bottom() + 6, 84, 22),
                           QtCore.Qt.AlignCenter, trp("{0} 秒前", ago) if ago else tr("现在"))
        self._bg, self._bg_key = pm, key
        return pm

    def _draw_run(self, p, plot, points, color, latest):
        if len(points) > 1:
            path = _curve(points)
            area = QtGui.QPainterPath(path)
            area.lineTo(points[-1].x(), plot.bottom())
            area.lineTo(points[0].x(), plot.bottom())
            area.closeSubpath()
            gradient = QtGui.QLinearGradient(plot.topLeft(), plot.bottomLeft())
            shade = QtGui.QColor(color)
            shade.setAlpha(62)
            gradient.setColorAt(0, shade)
            shade.setAlpha(6)
            gradient.setColorAt(1, shade)
            p.fillPath(area, gradient)
            p.setPen(QtGui.QPen(color, 2.2, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawPath(path)
        p.setPen(QtCore.Qt.NoPen)
        if latest:
            halo = QtGui.QColor(color)
            halo.setAlpha(50)
            p.setBrush(halo)
            p.drawEllipse(points[-1], 8., 8.)
        p.setBrush(color)
        for point in points:
            p.drawEllipse(point, 2.3, 2.3)
        if latest:
            p.setPen(QtGui.QPen(QtGui.QColor(self.colors["surface"]), 1.5))
            p.drawEllipse(points[-1], 4.5, 4.5)

    def _draw_hover(self, p, plot, stamp, row):
        c = self.colors
        x = self._x(plot, stamp)
        p.setPen(QtGui.QPen(QtGui.QColor(c["muted"]), 1, QtCore.Qt.DashLine))
        p.drawLine(QtCore.QPointF(x, plot.top()), QtCore.QPointF(x, plot.bottom()))
        f = self.font()
        f.setPixelSize(12)
        p.setFont(f)
        fm = p.fontMetrics()
        title = trp("{0} 秒前", round(self.now - stamp))
        values = []
        for i, name in enumerate(self.names):
            value = row.get(name)
            if value is not None:
                y = plot.bottom() - plot.height() * value / self._cap
                p.setBrush(QtGui.QColor(c["lines"][i]))
                p.setPen(QtGui.QPen(QtGui.QColor(c["surface"]), 1.5))
                p.drawEllipse(QtCore.QPointF(x, y), 5., 5.)
            values.append("%d ms" % round(value) if value is not None else tr("未连通"))
        width = max(fm.horizontalAdvance(name) for name in self.names) + 58
        width += max(fm.horizontalAdvance(text) for text in values)
        left = x + 14 if x + width + 14 <= plot.right() else x - width - 14
        top = plot.top() + 1
        box = QtCore.QRectF(max(4., left), top, width, 78)
        p.setPen(QtGui.QColor(c["edge"]))
        p.setBrush(QtGui.QColor(c["tip"]))
        p.drawRoundedRect(box, 10, 10)
        p.setPen(QtGui.QColor(c["muted"]))
        p.drawText(box.adjusted(12, 4, -12, -52), QtCore.Qt.AlignVCenter, title)
        for i, (name, text) in enumerate(zip(self.names, values)):
            y = top + 37 + 22 * i
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(c["lines"][i]))
            p.drawEllipse(QtCore.QPointF(box.left() + 15, y), 3.5, 3.5)
            line = QtCore.QRectF(box.left() + 26, y - 10, width - 38, 20)
            p.setPen(QtGui.QColor(c["ink"]))
            p.drawText(line, QtCore.Qt.AlignVCenter, name)
            p.drawText(line, QtCore.Qt.AlignVCenter | QtCore.Qt.AlignRight, text)

    def _empty(self, p):
        c = self.colors
        p.setPen(QtGui.QColor(c["edge"]))
        p.setBrush(QtGui.QColor(c["surface"]))
        p.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 14, 14)
        p.setPen(QtGui.QColor(c["muted"]))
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
            for i, name in enumerate(self.names):
                color = QtGui.QColor(self.colors["lines"][i])
                for run in self.runs(name):
                    points = [QtCore.QPointF(self._x(plot, t), plot.bottom() - plot.height() * v / self._cap)
                              for t, v in run]
                    latest = run[-1][0] == self.samples[-1][0] and self.now - run[-1][0] <= _STALE_S
                    self._draw_run(p, plot, points, color, latest)
            hover = self.probe_at(self._hover)
            if hover is not None:
                self._draw_hover(p, plot, *hover)


class NetChartDialog(QtWidgets.QDialog):
    """只读主窗口探测结果，隐藏时暂停绘图和统计。"""

    def __init__(self, parent, theme):
        super().__init__(parent)
        from ui.qt_main.settings_widgets import SegmentedControl

        self.setWindowTitle(tr("网络延迟"))
        self.setObjectName("netChart")
        fit_window(self, 520, 340, 800, 490)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(18, 15, 18, 10)
        layout.setSpacing(12)
        header = QtWidgets.QHBoxLayout()
        self.title = QtWidgets.QLabel(tr("延迟趋势"))
        header.addWidget(self.title)
        header.addSpacing(6)
        self.stats = QtWidgets.QLabel()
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
        self.note = QtWidgets.QLabel(tr("仅测 TCP 443 连接耗时，不调用 API，不消耗配额"))
        footer.addWidget(self.note)
        self.scene = Scenery("lighthouse", theme, height=38)
        footer.addWidget(self.scene, 1)
        layout.addLayout(footer)
        self.set_theme(theme)
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._last_stats = None

    @QtCore.Slot()
    def _tick(self):
        window_s = self.range_bar.value()
        now = time.time()
        samples = [(t, row) for t, row in mw_net.rtt_samples()
                   if now - window_s <= t <= now]
        stale = bool(samples and now - samples[-1][0] > _STALE_S)
        self.chart.update_samples(now, samples, window_s)
        if self._last_stats != (samples, stale):
            self._last_stats = (samples, stale)
            self.stats.setText(tr("1 次探测") if len(samples) == 1 else trp("{0} 次探测", len(samples)))
            for card in self.cards.values():
                card.set_samples(samples, stale)
        interval = self.chart.refresh_interval_ms()
        if self._timer.interval() != interval:
            self._timer.setInterval(interval)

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
        c = self.chart.colors
        self.setStyleSheet(f"QDialog#netChart {{ background: {c['bg']}; }}")
        self.title.setStyleSheet(f"color: {c['ink']}; font-size: 18px; font-weight: 600;")
        for i, card in enumerate(self.cards.values()):
            card.set_colors(c, c["lines"][i])
        for label in (self.stats, self.note):
            set_muted_label(label, theme, font_size=12)
