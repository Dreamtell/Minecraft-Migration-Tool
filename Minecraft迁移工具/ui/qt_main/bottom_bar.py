# ui/qt_main/bottom_bar.py
"""Qt 主界面的底栏:Tk 的 bottom_frame(ui/mw_pages._create_log_widgets 之后那一条)的对应物。

结构与 Tk 的职责一致，Qt 侧按可读性重做。
  · 底色跟随主题。主窗口有图片/视频背景时保持透明
  · 左侧是平台连接状态、延迟曲线和读数（92×18）、桌面浮标开关
  · 中间是声明「本工具完全免费,仅供个人学习交流使用。严禁倒卖或用于商业目的。」8 号字，优先整条居中，窄窗避开两侧按钮
  · 右侧是 🔔 消息中心入口，有未读时带条数
  · 整条高 30

折线数据与 Tk 共用 `ui/mw_net.rtt_history()`。显示窗口为 120 秒，Y 轴上限缓慢回落，
曲线和数字按本轮可用的最大延迟分级，左侧状态单独反映连通性。
"""
import math
import time

from PySide6 import QtCore, QtGui, QtWidgets

from ui.data_tokens import latency_kind
from ui.qt_main import backdrop
from ui.qt_button_icons import IconToolButton
from ui.qt_frame_anim import FrameAnim
from utils import fx
from utils.i18n import tr

HEIGHT = 30
SPARK_W, SPARK_H = 92, 18
WINDOW_S = 120.0
GREEN = QtGui.QColor(129, 199, 132)
RED = QtGui.QColor(198, 40, 40)


def platform_status(result):
    """底栏和浮标用同一次探测判定状态。None 是尚未探测，空字典是探测出错。"""
    if result is None:
        return "unknown", tr("正在检测模组平台…")
    if not result:
        return "fail", tr("模组平台检测失败")
    online = sum(v is not None for v in result.values())
    if online == len(result):
        return "ok", tr("模组平台已连通")
    if online:
        return "warn", tr("部分模组平台未连通")
    return "fail", tr("模组平台未连通")


class SparkLine(QtWidgets.QWidget):
    """迷你延迟折线。双击打开完整曲线图。"""

    doubleClicked = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(SPARK_W, SPARK_H)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self._y_max = None
        self.set_colors({}, False)

    def set_colors(self, theme, dark):
        self._unit = QtGui.QColor("#b3c2d7" if dark else "#53677e")
        self._ok = QtGui.QColor(theme.get("ok_fg", GREEN))
        self._warn = QtGui.QColor(theme.get("warn_fg", "#ef9b38"))
        self._fail = QtGui.QColor(theme.get("fail_fg", RED))
        if dark:
            # 浅色主题叠在壁纸上时，胶囊也会切到深色。
            for color in (self._ok, self._warn, self._fail):
                if color.lightness() < 135:
                    color.setHsl(color.hslHue(), color.hslSaturation(), 173)
        self.update()

    def mouseDoubleClickEvent(self, e):
        self.doubleClicked.emit()

    @staticmethod
    def _history():
        try:
            from ui import mw_net
            # 先做快照：探测线程会在后台 append 同一个 deque，直接遍历可能抛
            # RuntimeError: deque mutated during iteration（画一帧就整条降级）。
            return list(mw_net.rtt_history())
        except Exception:
            return []

    def _draw_reading(self, p, value, color):
        """显示最近一轮已连通平台的最大延迟。给三位数预留宽度，避免曲线左右跳。"""
        digits = str(round(value)) if value is not None else "—"
        font = self.font()
        font.setPixelSize(12)
        font.setWeight(QtGui.QFont.DemiBold)
        p.setFont(font)
        metrics = p.fontMetrics()
        width = max(metrics.horizontalAdvance("888"), metrics.horizontalAdvance(digits))
        unit = QtGui.QFont(font)
        unit.setPixelSize(10)
        unit.setWeight(QtGui.QFont.Medium)
        x = self.width() - QtGui.QFontMetrics(unit).horizontalAdvance("ms")
        baseline = (self.height() + metrics.ascent() - metrics.descent()) // 2
        p.setPen(color if value is not None else self._unit)
        p.drawText(x - 2 - metrics.horizontalAdvance(digits), baseline, digits)
        p.setFont(unit)
        p.setPen(self._unit)
        p.drawText(x, baseline, "ms")
        return x - 2 - width - 6

    def paintEvent(self, e):
        now = time.time()
        # 网络探测与 GUI 不在同一线程。曲线和读数只取一次历史快照。
        raw = []
        for item in self._history():
            try:
                ts, value = float(item[0]), float(item[1])
                online, total = int(item[2]), int(item[3])
            except (IndexError, TypeError, ValueError, OverflowError):
                continue
            if now - WINDOW_S <= ts <= now and math.isfinite(value):
                raw.append((ts, max(0.0, value), online, total))
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        value = raw[-1][1] if raw and raw[-1][2] > 0 else None
        # 部分连通时按仍可用的平台计时。全断时历史值为 0，画红线并保留中性的占位符。
        tones = {"good": self._ok, "warn": self._warn, "bad": self._fail}
        col = tones.get(latency_kind(value), self._fail)
        w, h = self._draw_reading(p, value, col), self.height()
        if len(raw) < 2:
            guide = QtGui.QColor(self._unit)
            guide.setAlpha(140)
            p.setPen(QtGui.QPen(guide, 1, QtCore.Qt.DashLine, QtCore.Qt.RoundCap))
            p.drawLine(QtCore.QLineF(3, 9.5, w - 3, 9.5))
        if not raw:
            self._y_max = None
            p.end()
            return
        vmax = max(item[1] for item in raw)
        target = max(50.0, vmax * 1.15)
        if self._y_max is None or target > self._y_max:
            top = target
        else:
            top = self._y_max * 0.9 + target * 0.1       # 上限只升不骤降,曲线不会忽大忽小
        self._y_max = top
        edge = 3.5
        aw, ah = max(1.0, w - 2 * edge), max(1.0, h - 2 * edge)
        # 起点居左，用现有样本的时间跨度铺开，启动后无需等满两分钟。
        start = raw[0][0]
        span = max(1.0, raw[-1][0] - start)
        line = QtGui.QPainterPath()
        for i, (ts, v, _, _) in enumerate(raw):
            x = edge + aw * min(1.0, max(0.0, (ts - start) / span))
            y = h - edge - ah * v / top
            if not i:
                line.moveTo(x, y)
            else:
                prev = line.currentPosition()
                dx = (x - prev.x()) * 0.36
                line.cubicTo(prev.x() + dx, prev.y(), x - dx, y, x, y)
        tip = line.currentPosition()
        area = QtGui.QPainterPath(line)
        area.lineTo(tip.x(), h - 1.0)
        area.lineTo(edge, h - 1.0)
        area.closeSubpath()
        fill_top = QtGui.QColor(col)
        fill_top.setAlpha(76)
        fill_bottom = QtGui.QColor(col)
        fill_bottom.setAlpha(0)
        gradient = QtGui.QLinearGradient(0, 0, 0, h)
        gradient.setColorAt(0.0, fill_top)
        gradient.setColorAt(1.0, fill_bottom)
        p.fillPath(area, gradient)
        p.strokePath(line, QtGui.QPen(col, 1.5, QtCore.Qt.SolidLine,
                                      QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
        p.setPen(QtCore.Qt.NoPen)
        fill_top.setAlpha(48)
        p.setBrush(fill_top)
        p.drawEllipse(tip, 3.5, 3.5)
        p.setBrush(col)
        p.drawEllipse(tip, 2.0, 2.0)
        p.end()


class _FloatPin(QtWidgets.QAbstractButton):
    """桌面浮标开关。斜置空心图钉在启用后转正，背景转为蓝色。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setFixedSize(32, 20)
        self.setCheckable(True)
        self.setFocusPolicy(QtCore.Qt.TabFocus)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.dark = False
        self._phase = QtCore.QPointF()
        self._motion = FrameAnim(self)
        self._motion.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        self._motion.valueChanged.connect(self._set_phase)
        self.toggled.connect(self._transition)

    def nextCheckState(self):
        # 由主窗在浮标实际创建或关闭后 setChecked，失败时保持原样。
        pass

    def _set_phase(self, phase):
        self._phase = phase
        self.update()

    def _transition(self):
        target = QtCore.QPointF(float(self.isChecked()), float(self.underMouse()))
        self._motion.stop()
        if not self.isVisible() or not fx.anim_scale() or self._phase == target:
            self._set_phase(target)
            return
        self._motion.setDuration(fx.ms(190 if self._phase.x() != target.x() else 140))
        self._motion.setStartValue(self._phase)
        self._motion.setEndValue(target)
        self._motion.start()

    def enterEvent(self, e):
        super().enterEvent(e)
        self._transition()

    def leaveEvent(self, e):
        super().leaveEvent(e)
        self._transition()

    def paintEvent(self, e):
        on, hover = self._phase.x(), self._phase.y()
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        blue = QtGui.QColor("#92c7ff" if self.dark else "#195da8")
        fill = QtGui.QColor("#2875d9" if self.dark else "#1863c4")
        fill.setAlphaF(on + (1 - on) * hover * 0.16)
        p.setPen(QtGui.QPen(blue, 1.4) if self.hasFocus() else QtCore.Qt.NoPen)
        p.setBrush(fill)
        p.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1), 9, 9)
        p.translate(self.width() / 2, self.height() / 2)
        p.rotate((1 - on) * (36 - 12 * hover))
        zoom = 0.88 if self.isDown() else 1.0 + 0.06 * hover
        p.scale(zoom, zoom)
        ink = BottomBar._mix(blue, "#ffffff", on)
        p.setPen(QtGui.QPen(ink, 1.5, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
        head = QtGui.QPainterPath()
        head.moveTo(-3.5, -6)
        head.lineTo(3.5, -6)
        head.lineTo(2.6, -5)
        head.lineTo(2.6, -1)
        head.lineTo(5, 1.5)
        head.lineTo(-5, 1.5)
        head.lineTo(-2.6, -1)
        head.lineTo(-2.6, -5)
        head.closeSubpath()
        ink.setAlphaF(on)
        p.setBrush(ink)
        p.drawPath(head)
        p.drawLine(QtCore.QLineF(0, 1.5, 0, 6.5))
        p.end()


class BottomBar(QtWidgets.QFrame):
    """底栏容器。声明文字不参与两端控件的布局。"""

    def __init__(self, theme, decl_text, parent=None):
        super().__init__(parent)
        self._theme = dict(theme or {})
        self.setFixedHeight(HEIGHT)
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setAutoFillBackground(False)
        self._bg_hex = "#2e2e2e"
        self._styled_backdrop_active = None
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(2, 0, 4, 0)
        lay.setSpacing(0)

        self.net_badge = QtWidgets.QFrame(self)
        self.net_badge.setObjectName("networkStatusBadge")
        self.net_badge._hover_accent = True
        badge_lay = QtWidgets.QHBoxLayout(self.net_badge)
        badge_lay.setContentsMargins(7, 1, 9, 1)
        badge_lay.setSpacing(5)
        self.net_dot = QtWidgets.QLabel("●", self.net_badge)
        self.net_dot.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        dot_font = self.net_dot.font()
        dot_font.setPointSizeF(7.5)
        self.net_dot.setFont(dot_font)
        badge_lay.addWidget(self.net_dot, 0, QtCore.Qt.AlignVCenter)

        self.net_label = QtWidgets.QLabel("", self.net_badge)
        f = self.net_label.font()
        f.setPointSizeF(9.0)
        f.setBold(True)
        self.net_label.setFont(f)
        self.net_label.setCursor(QtCore.Qt.PointingHandCursor)
        self.net_label.setTextInteractionFlags(QtCore.Qt.NoTextInteraction)
        badge_lay.addWidget(self.net_label, 0, QtCore.Qt.AlignVCenter)
        lay.addWidget(self.net_badge)
        lay.addSpacing(13)

        self.spark = SparkLine(self)
        lay.addWidget(self.spark)
        lay.addSpacing(12)

        self.pin_btn = _FloatPin(self)
        lay.addWidget(self.pin_btn)
        lay.addStretch(1)
        self._rail_bounds = QtCore.QRect()

        self.bell = IconToolButton()
        self.bell.setAutoRaise(True)
        self.bell.setCursor(QtCore.Qt.PointingHandCursor)
        lay.addWidget(self.bell)

        self.decl = QtWidgets.QLabel(decl_text, self)
        df = self.decl.font()
        df.setPointSizeF(8.0)
        self.decl.setFont(df)
        self.decl.setAlignment(QtCore.Qt.AlignCenter)
        self.decl.setWordWrap(True)
        self.decl.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self.set_theme(theme)

        # 折线每 250ms 重画一次，网络请求和曲线采样都不在绘制事件里触发。
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.spark.update)
        self._timer.start()

    def set_theme(self, theme):
        self._theme = dict(theme or {})
        bg = self._theme.get("bottom_bg", self._theme.get("bg", "#f0f0f0"))
        muted = self._theme.get("muted_fg", "#888888")
        self._bg_hex = bg
        # 底色改由 paintEvent 画（无图时实色 bottom_bg，有图时全透明直接透出背景图），
        # 不再设 QSS 不透明背景，这样动态切换背景图时不用改样式表就能立刻生效。
        self.setStyleSheet("BottomBar{background:transparent;}")
        self.decl.setStyleSheet("color:%s;background:transparent;" % muted)
        self._style_network_badge()
        self.update()

    def set_network_status(self, text, color_key="muted_fg"):
        """设置连接状态，由底栏统一维护指示点、文字对比度和胶囊底色。"""
        value = str(text or "").strip()
        if value.startswith("●"):
            value = value[1:].strip()
        self._net_color_key = color_key if color_key in ("ok_fg", "warn_fg", "fail_fg") else "muted_fg"
        self.net_label.setText(value)
        self.net_label.setAccessibleName(value)
        self._style_network_badge()

    @staticmethod
    def _rgba(color, alpha):
        c = QtGui.QColor(color)
        return "rgba(%d,%d,%d,%d)" % (c.red(), c.green(), c.blue(), alpha)

    @staticmethod
    def _mix(first, second, amount):
        a, b = QtGui.QColor(first), QtGui.QColor(second)
        t = max(0.0, min(1.0, float(amount)))
        return QtGui.QColor(round(a.red() * (1 - t) + b.red() * t),
                            round(a.green() * (1 - t) + b.green() * t),
                            round(a.blue() * (1 - t) + b.blue() * t))

    def _style_network_badge(self, active=None):
        key = getattr(self, "_net_color_key", "muted_fg")
        accent = QtGui.QColor(self._theme.get(key, self._theme.get("muted_fg", "#888888")))
        if key == "muted_fg":
            accent = QtGui.QColor(self._theme.get("muted_fg", "#888888"))
        if active is None:
            active = backdrop.is_active_for(self.window())
        active = bool(active)
        self._styled_backdrop_active = active
        dark = active or QtGui.QColor(self._bg_hex).lightness() < 128
        self.spark.set_colors(self._theme, dark)
        self.pin_btn.dark = dark
        self.pin_btn.update()
        if active:
            self._rail = QtGui.QColor(20, 27, 38, 218)
        else:
            self._rail = self._mix(self._bg_hex, "#94bfff" if dark else "#639fea", 0.09)
        self._rule = QtGui.QColor(159, 194, 238, 82) if dark else QtGui.QColor(51, 105, 173, 61)
        if active:
            # 视频/图片背景亮度会变化，使用稳定的暗色磨砂底，文字保持白色。
            if accent.lightness() < 150:
                accent = self._mix(accent, "#ffffff", 0.38)
            fill = "rgba(20,27,38,218)"
            border = self._rgba(accent, 105)
            text = "#f5f8fc"
        else:
            base = self._theme.get("bottom_bg", self._theme.get("bg", "#f0f0f0"))
            fill = self._mix(base, accent, 0.10).name()
            border = self._mix(base, accent, 0.30).name()
            text = self._theme.get("fg", "#ffffff")
        self.net_dot.setStyleSheet("color:%s;background:transparent;" % accent.name())
        self.net_label.setStyleSheet("color:%s;background:transparent;border:none;" % text)
        self.net_badge.setStyleSheet(
            "QFrame#networkStatusBadge{background:%s;border:1px solid %s;"
            "border-radius:10px;}" % (fill, border))
        self.net_badge.setToolTip(self.net_label.toolTip())

    def _rail_rect(self):
        bounds = self.spark.geometry().united(self.pin_btn.geometry())
        return QtCore.QRectF(bounds).adjusted(-6.5, -2.5, 2.5, 2.5)

    def paintEvent(self, e):
        active = backdrop.is_active_for(self.window())
        if active != self._styled_backdrop_active:
            self._style_network_badge(active)
        p = QtGui.QPainter(self)
        if not active:
            p.fillRect(self.rect(), QtGui.QColor(self._bg_hex))
        # 同一个圆角底承托曲线、数字和图钉，胶囊之外继续透出壁纸。
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(QtGui.QPen(self._rule, 1))
        p.setBrush(self._rail)
        p.drawRoundedRect(self._rail_rect(), 12.5, 12.5)
        x = self.pin_btn.x() - 5.5
        p.drawLine(QtCore.QLineF(x, 9, x, self.height() - 9))
        p.end()

    def showEvent(self, e):
        super().showEvent(e)
        # 底栏可能在构造后才挂进主窗口。等父窗确定后再选图片/视频背景配色。
        self._style_network_badge()

    def _sync_layout(self):
        # 状态文字变宽或变窄时，Qt 只刷新移动的子控件。父控件绘制的圆角和描边
        # 超出它们的区域，需要同时清掉旧位置、补齐新位置，留一像素给抗锯齿。
        bounds = self._rail_rect().toAlignedRect().adjusted(-1, -1, 1, 1)
        if bounds != self._rail_bounds:
            self.update(self._rail_bounds.united(bounds))
            self._rail_bounds = bounds

        # 连接状态、语言和未读数都会改变两侧占宽，不能只在窗口缩放时计算。
        left = self.pin_btn.geometry().right() + 9
        right = self.bell.x() - 8
        natural = self.decl.fontMetrics().horizontalAdvance(self.decl.text()) + 2
        width = min(natural, max(0, right - left))
        x = max(left, min((self.width() - width) // 2, right - width))
        self.decl.setGeometry(x, 0, width, self.height())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._sync_layout()

    def event(self, e):
        result = super().event(e)
        if e.type() == QtCore.QEvent.LayoutRequest and hasattr(self, "decl"):
            self._sync_layout()
        return result
