# ui/qt_main/bottom_bar.py
"""Qt 主界面的底栏:Tk 的 bottom_frame(ui/mw_pages._create_log_widgets 之后那一条)的对应物。

结构与 Tk 的职责一致，Qt 侧按可读性重做。
  · 底色跟随主题。主窗口有图片/视频背景时保持透明
  · 左侧是模组平台连接状态胶囊、主题色延迟折线（92×18）和 📌 按钮
  · 中间是声明「本工具完全免费,仅供个人学习交流使用。严禁倒卖或用于商业目的。」8 号字，优先整条居中，窄窗避开两侧按钮
  · 右侧是 🔔 消息中心入口，有未读时带条数
  · 整条高 30

折线数据与 Tk 共用 `ui/mw_net.rtt_history()`。显示窗口为 120 秒，Y 轴上限缓慢回落，
曲线和连通状态使用同一份历史快照。
"""
import time

from PySide6 import QtCore, QtGui, QtWidgets

from ui.qt_main import backdrop
from ui.qt_button_icons import IconToolButton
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
        self._bg = QtGui.QColor("#ffffff")
        self._ok_color = QtGui.QColor(GREEN)
        self._bad_color = QtGui.QColor(RED)

    def set_bg(self, color):
        self._bg = QtGui.QColor(color)
        self.update()

    def set_state_colors(self, ok, bad):
        self._ok_color = QtGui.QColor(ok)
        self._bad_color = QtGui.QColor(bad)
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

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        # 有背景图时不铺实心底色：底栏自己画半透明圆角底，折线直接叠上去，
        # 否则会压出一块实心色块。无图时照旧铺 bottom_bg。
        if not backdrop.is_active_for(self.window()):
            p.fillRect(self.rect(), self._bg)
        now = time.time()
        # 网络探测与 GUI 不在同一线程。只取一次快照，避免画图和连通状态
        # 分别读取到两份不一致的数据，尤其是最后一条刚被替换/清空时。
        history = self._history()
        raw = []
        for item in history:
            try:
                ts, value = float(item[0]), float(item[1])
            except (IndexError, TypeError, ValueError):
                continue
            if now - ts <= WINDOW_S:
                raw.append((ts, max(0.0, value)))
        w, h = self.width(), self.height()
        if len(raw) < 2:
            p.setPen(QtGui.QPen(QtGui.QColor(self._bg).darker(145), 1.0))
            p.drawLine(2, h - 2, w - 2, h - 2)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor("#888888"))
            p.drawEllipse(QtCore.QPointF(w / 2.0, h - 2.5), 1.4, 1.4)
            p.end()
            return
        vmax = max(1, max(v for _, v in raw))
        target = max(50.0, vmax * 1.15)
        if self._y_max is None or target > self._y_max:
            top = target
        else:
            top = self._y_max * 0.9 + target * 0.1       # 上限只升不骤降,曲线不会忽大忽小
        self._y_max = top
        edge = 2.5
        aw, ah = max(1.0, w - 2 * edge), max(1.0, h - 2 * edge)
        span = max(0.0, now - raw[0][0])
        base = min(span, WINDOW_S)
        pts = []
        for ts, v in raw:
            pos = (base - (now - ts)) / WINDOW_S
            x = edge + aw * min(1.0, max(0.0, pos))
            y = h - edge - ah * min(1.0, v / top)
            pts.append(QtCore.QPointF(x, y))
        try:
            ok = bool(history and int(history[-1][2]) > 0)
        except (IndexError, TypeError, ValueError):
            ok = False
        col = self._ok_color if ok else self._bad_color
        # 低矮柔和的面积高光增加曲线辨识度，同时保留底图可见度。
        area = QtGui.QPainterPath(pts[0])
        for pt in pts[1:]:
            area.lineTo(pt)
        area.lineTo(pts[-1].x(), h - 1.0)
        area.lineTo(pts[0].x(), h - 1.0)
        area.closeSubpath()
        fill_top = QtGui.QColor(col)
        fill_top.setAlpha(38)
        fill_bottom = QtGui.QColor(col)
        fill_bottom.setAlpha(0)
        gradient = QtGui.QLinearGradient(0, 0, 0, h)
        gradient.setColorAt(0.0, fill_top)
        gradient.setColorAt(1.0, fill_bottom)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(gradient)
        p.drawPath(area)
        pen = QtGui.QPen(col, 1.4)
        pen.setJoinStyle(QtCore.Qt.RoundJoin)
        pen.setCapStyle(QtCore.Qt.RoundCap)
        p.setPen(pen)
        p.drawPolyline(QtGui.QPolygonF(pts))
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(col)
        p.drawEllipse(pts[-1], 1.9, 1.9)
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
        lay.addSpacing(6)

        self.spark = SparkLine()
        lay.addWidget(self.spark)
        lay.addSpacing(8)

        # 📌:Tk 里是 30×20 的灰蓝胶囊渐变按钮(#90a4ae→#607d8b,8 号字)
        self.pin_btn = QtWidgets.QPushButton("📌")
        self.pin_btn.setFixedSize(30, 20)
        self.pin_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.pin_btn.setToolTip("")
        lay.addWidget(self.pin_btn)
        lay.addStretch(1)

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
        self.spark.set_bg(bg)
        self.spark.set_state_colors(self._theme.get("ok_fg", GREEN.name()),
                                    self._theme.get("fail_fg", RED.name()))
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

    def paintEvent(self, e):
        active = backdrop.is_active_for(self.window())
        if active != self._styled_backdrop_active:
            self._style_network_badge(active)
        if active:
            return
        p = QtGui.QPainter(self)
        try:
            p.fillRect(self.rect(), QtGui.QColor(self._bg_hex))
        finally:
            p.end()

    def showEvent(self, e):
        super().showEvent(e)
        # 底栏可能在构造后才挂进主窗口。等父窗确定后再选图片/视频背景配色。
        self._style_network_badge()

    def _place_declaration(self):
        # 连接状态、语言和未读数都会改变两侧占宽，不能只在窗口缩放时计算。
        left = self.pin_btn.geometry().right() + 9
        right = self.bell.x() - 8
        natural = self.decl.fontMetrics().horizontalAdvance(self.decl.text()) + 2
        width = min(natural, max(0, right - left))
        x = max(left, min((self.width() - width) // 2, right - width))
        self.decl.setGeometry(x, 0, width, self.height())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place_declaration()

    def event(self, e):
        result = super().event(e)
        if e.type() == QtCore.QEvent.LayoutRequest and hasattr(self, "decl"):
            self._place_declaration()
        return result
