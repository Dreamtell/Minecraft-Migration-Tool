"""Qt 按钮的小图标：每个窗口共用一个节拍，字和底板不参与图标运动。"""
import math
import time
import weakref

from PySide6 import QtCore, QtGui, QtWidgets
from shiboken6 import isValid

from ui.qt_scroll_clock import ScrollClock
from utils import fx


class _IconClock(QtCore.QTimer):
    """只登记悬停图标的局部脏区，移开即停表。"""

    def __init__(self, window):
        super().__init__(window)
        self.targets = weakref.WeakKeyDictionary()
        self.timeout.connect(self._tick)

    def sync(self):
        if not self.targets or fx.current() == "off":
            self.stop()
            return
        interval = 66 if fx.current() == "light" else 33
        if not self.isActive() or self.interval() != interval:
            self.start(interval)

    def eventFilter(self, button, event):
        if event.type() in (QtCore.QEvent.Leave, QtCore.QEvent.Hide,
                            QtCore.QEvent.EnabledChange, QtCore.QEvent.ParentAboutToChange):
            area = self.targets.get(button)
            if area is not None:
                forget(button)
                button.update(area)
        return False

    def _tick(self):
        window = self.parent()
        # 清单/卡片滚动时不主动提交装饰帧。
        busy = window.isMinimized() or any(
            t.isActive() and QtWidgets.QWidget.window(t.parent()) is window
            for t in window.findChildren(ScrollClock))
        for button, area in list(self.targets.items()):
            if (not isValid(button) or not button.isVisible() or not button.isEnabled()
                    or QtWidgets.QWidget.window(button) is not window):
                del self.targets[button]
            elif not busy:
                button.update(area)
        self.sync()


def sync_effects():
    """设置窗切换特效档后，已有窗口（包括独立的放大查看）也立即生效。"""
    for window in QtWidgets.QApplication.topLevelWidgets():
        clock = getattr(window, "_button_icon_clock", None)
        if clock is not None:
            clock.sync()
            window.update()


def schedule_area(button, area):
    window = QtWidgets.QWidget.window(button)
    clock = getattr(window, "_button_icon_clock", None)
    if clock is None:
        clock = window._button_icon_clock = _IconClock(window)
    if button not in clock.targets:
        button.installEventFilter(clock)
    clock.targets[button] = area
    if not clock.isActive() and fx.current() != "off":
        clock.sync()


def forget(button):
    button._icon_started = None
    clock = getattr(QtWidgets.QWidget.window(button), "_button_icon_clock", None)
    if clock is not None and button in clock.targets:
        button.removeEventFilter(clock)
        clock.targets.pop(button, None)
        if not clock.targets:
            clock.stop()


def split(text):
    """识别带空格的前缀和单图标，不把文件名、中文或快捷键当图标。"""
    if text in ("×", "‹", "›"):
        return text, ""
    head, _, body = text.partition(" ")
    head = head.removesuffix("\ufe0f")
    if len(head) == 1 and (0x2190 <= ord(head) < 0x2c00
                           or 0x1f000 <= ord(head) < 0x1fb00 or head in ("＋", "－")):
        return head, body
    return "", text


def paint_label(button, p, rect, text, *, centered=True, schedule=True, busy=False,
                hovered=None):
    """在原来前缀的宽度里画图标，不动按钮的 text、布局、助记键和点击区。"""
    glyph, body = split(text)
    if not glyph or not (button.isEnabled() or busy):
        if schedule:
            forget(button)
        p.drawText(rect, QtCore.Qt.AlignCenter if centered else
                   QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, text)
        return
    fm = p.fontMetrics()
    left = rect.center().x() - fm.horizontalAdvance(text) / 2 if centered else rect.left()
    advance = fm.horizontalAdvance(text[:len(text) - len(body)])
    space = fm.horizontalAdvance(" ") if body else 0
    size = min(fm.height() + 2, rect.height(), advance - space + 3)
    slot = QtCore.QRectF(0, 0, size, size)
    slot.moveCenter(QtCore.QPointF(left + (advance - space) / 2, rect.center().y()))
    draw(button, p, glyph, slot, p.pen().color(), schedule=schedule, hovered=hovered)
    if body:
        label = QtCore.QRectF(rect)
        label.setLeft(left + advance)
        p.drawText(label, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, body)
    return slot.toAlignedRect().adjusted(-1, -1, 1, 1)


def hover_seconds(button, hovered=None, area=None):
    """独立按钮按鼠标位置判断，标签栏和卡片则由调用方命中到具体子按钮。"""
    if hovered is False or button is None:
        return 0.
    if ((hovered is None and not button.underMouse())
            or not button.isEnabled() or not button.isVisible()):
        if area is not None and getattr(button, "_icon_started", None) is not None:
            forget(button)
        else:
            button._icon_started = None
        return 0.
    if area is not None:
        schedule_area(button, area)
    if fx.current() == "off":
        button._icon_started = None
        return 0.
    now = time.perf_counter()
    if getattr(button, "_icon_started", None) is None:
        button._icon_started = now
    return now - button._icon_started


def _frame(button, area, hovered=None):
    return int(hover_seconds(button, hovered, area) * 30) % 72


def draw(button, p, glyph, rect, color, *, schedule=True, hovered=None):
    if rect.isEmpty():
        return
    area = rect.toAlignedRect().adjusted(-1, -1, 1, 1) if schedule else None
    dpr = p.device().devicePixelRatioF()
    side = max(1, round(min(rect.width(), rect.height()) * dpr))
    sprite = _sprite(glyph, side, color, _frame(button, area, hovered))
    box = QtCore.QRectF(0, 0, side / dpr, side / dpr)
    box.moveCenter(rect.center())
    p.drawPixmap(box, sprite, QtCore.QRectF(sprite.rect()))


def _sprite(glyph, side, color, frame=0):
    # 视频背景等触发的被动重绘也复用静止帧，不靠停表来冻结画面。
    ink = QtGui.QColor(color)
    key = f"mct-icon:{glyph}:{side}:{ink.rgba()}:{frame}"
    sprite = QtGui.QPixmapCache.find(key)
    if sprite is None:
        sprite = QtGui.QPixmap(side, side)
        sprite.fill(QtCore.Qt.transparent)
        with QtGui.QPainter(sprite) as local:
            local.setRenderHint(QtGui.QPainter.Antialiasing)
            local.scale(side / 24, side / 24)
            _paint(local, glyph, frame / 72, ink)
        QtGui.QPixmapCache.insert(key, sprite)
    return sprite


def _style_icon(button, option):
    """只调整本次绘制的样式选项，保留 Qt 的尺寸、焦点、按压反馈和无障碍文字。"""
    glyph, body = split(option.text)
    if not glyph or not button.isEnabled():
        forget(button)
        return
    size = min(button.height() - 2, button.fontMetrics().height() + 1)
    if size < 1:
        return
    dpr = button.devicePixelRatioF()
    img = _sprite(glyph, round(size * dpr), option.palette.buttonText().color(),
                  _frame(button, button.rect()))
    img.setDevicePixelRatio(dpr)
    option.icon = QtGui.QIcon(img)
    option.iconSize = QtCore.QSize(size, size)
    option.text = body


class IconButton(QtWidgets.QPushButton):
    def paintEvent(self, event):
        option = QtWidgets.QStyleOptionButton()
        self.initStyleOption(option)
        _style_icon(self, option)
        with QtWidgets.QStylePainter(self) as p:
            p.drawControl(QtWidgets.QStyle.CE_PushButton, option)


class IconToolButton(QtWidgets.QToolButton):
    def paintEvent(self, event):
        option = QtWidgets.QStyleOptionToolButton()
        self.initStyleOption(option)
        _style_icon(self, option)
        if not option.icon.isNull():
            option.toolButtonStyle = (QtCore.Qt.ToolButtonTextBesideIcon if option.text
                                      else QtCore.Qt.ToolButtonIconOnly)
        with QtWidgets.QStylePainter(self) as p:
            p.drawComplexControl(QtWidgets.QStyle.CC_ToolButton, option)


def _paint(p, glyph, phase, ink):
    """24 单位的小画布，运动范围留在图标内部。"""
    angle = math.tau * phase
    wave = math.sin(angle)
    pulse = (1 - math.cos(angle)) / 2
    dark = "#183b59"
    gold = "#ffca48"
    paper = "#f6fbff"
    aqua = "#70f0eb"
    p.setPen(QtCore.Qt.NoPen)

    def box(x, y, w, h, color, radius=1):
        p.setBrush(QtGui.QColor(color))
        p.drawRoundedRect(QtCore.QRectF(x, y, w, h), radius, radius)

    def dot(x, y, r, color):
        p.setBrush(QtGui.QColor(color))
        p.drawEllipse(QtCore.QPointF(x, y), r, r)

    def turn(deg, x=12, y=12):
        p.translate(x, y)
        p.rotate(deg)
        p.translate(-x, -y)

    if glyph in ("📂", "📁"):
        box(1, 5, 10, 7, "#e68929", 2)
        box(1, 7, 21, 14, "#d77423", 2)
        box(4, 8 - 5 * pulse, 15, 11, paper)
        box(6, 10 - 5 * pulse, 9, 1.5, "#4d91bd")
        box(1, 9 + 3 * pulse, 22, 12 - 3 * pulse, gold, 2)
        box(3, 10 + 3 * pulse, 18, 1.4, "#fff398")
    elif glyph in ("🔍", "🔎"):
        p.translate(1.8 * wave, .9 * math.sin(2 * angle))
        turn(-8 * wave)
        if glyph == "🔎":
            p.translate(24, 0)
            p.scale(-1, 1)
        p.save()
        turn(-45, 15, 15)
        box(13, 13, 4, 11, dark, 2)
        box(14, 15, 2, 7, gold)
        p.restore()
        dot(10, 10, 7.6, dark)
        dot(10, 10, 6.6, paper)
        dot(10, 10, 5, "#48cce1")
        dot(8, 8, 1.7, paper)
    elif glyph == "🗑":
        box(5, 8, 14, 14, dark, 2)
        box(6, 8, 12, 13, "#c9e3ef", 2)
        for x in (8, 11, 14):
            box(x, 10, 1.6, 9, "#527694")
        turn(-13 * pulse, 4, 7)
        box(9, 3, 6, 3, dark)
        box(3, 5, 18, 3, paper)
    elif glyph in ("📄", "📋", "📝"):
        if glyph == "📋":
            box(3, 3, 18, 20, "#b6682c", 2)
        box(5, 3, 14, 18, paper)
        box(8, 1, 8, 4, gold if glyph == "📋" else aqua)
        for i in range(3):
            width = min(1., max(0., 3.6 * (1 - pulse) - i))
            box(7, 8 + 4 * i, 10, 2, "#cedeef")
            if width:
                box(7, 8 + 4 * i, 10 * width, 2, "#2678ad")
    elif glyph == "📥":
        box(2, 13, 20, 9, "#cb6821", 2)
        box(4, 14, 16, 4, dark)
        box(2, 18, 20, 3, gold)
        p.translate(0, 5 * pulse)
        box(10, 1, 4, 10, paper)
        turn(45, 12, 12)
        box(5, 9, 10, 3, paper)
        box(12, 2, 3, 10, paper)
    elif glyph in ("＋", "➕", "－"):
        turn(10 * wave)
        dot(12, 12, 9 + pulse, "#15654f")
        dot(12, 11, 9 + pulse, "#62ebb2")
        box(5, 9, 14, 4, dark, 2)
        if glyph != "－":
            box(10, 4, 4, 14, dark, 2)
    elif glyph in ("⤢", "⤡"):
        if glyph == "⤡":
            turn(90)
        for _ in range(2):
            edge = 5 - 2 * pulse
            box(16 - edge, edge, 8, 3, ink)
            box(21 - edge, edge, 3, 8, ink)
            turn(180)
        turn(45)
        box(10.5, 4, 3, 16, ink)
    elif glyph == "⏳":
        turn(180 * min(1., max(0., (phase - .7) / .3)))
        box(4, 1, 16, 3, ink)
        box(4, 20, 16, 3, ink)
        for _ in range(2):
            p.setBrush(QtGui.QColor("#acdbec"))
            p.drawPolygon([QtCore.QPointF(6, 4), QtCore.QPointF(18, 4),
                           QtCore.QPointF(12, 13)])
            turn(180)
        amount = min(1., phase / .7)
        for i in range(5):
            y = 19 - i if i < 5 * amount else 5 + i
            box(7 + i, y, 10 - 2 * i, 1, gold, 0)
    elif glyph == "⚙":
        turn(90 * phase)
        for _ in range(8):
            box(9.8, 1, 4.4, 6, ink)
            turn(45)
        p.setPen(QtGui.QPen(ink, 4))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawEllipse(QtCore.QPointF(12, 12), 6, 6)
    elif glyph == "sun":
        turn(90 * phase)
        dot(12, 12, 5 + .5 * wave, ink)
        for _ in range(8):
            box(11, 1, 2, 4, ink)
            turn(45)
    elif glyph == "moon":
        turn(12 * wave)
        moon = QtGui.QPainterPath()
        moon.addEllipse(QtCore.QRectF(2, 3, 18, 18))
        cut = QtGui.QPainterPath()
        cut.addEllipse(QtCore.QRectF(8, 0, 18, 18))
        p.fillPath(moon.subtracted(cut), ink)
        dot(17, 8, 1 + pulse, ink)
    elif glyph == "🚀":
        p.translate(wave, -wave)
        turn(38 + 5 * wave)
        box(10, 15, 4, 4 + 3 * abs(math.sin(3 * angle)), gold, 2)
        box(5, 10, 14, 7, "#ff735e", 3)
        box(8, 2, 8, 14, paper, 4)
        dot(12, 8, 2.5, "#227cb7")
    elif glyph == "🔔":
        turn(17 * math.sin(3 * angle) * pulse, 12, 5)
        dot(12, 4, 2, "#e88c1b")
        dot(12 - 1.5 * wave, 18, 3, "#e88c1b")
        box(5, 4, 14, 14, gold, 7)
        box(4, 12, 16, 6, gold, 2)
        box(3, 16, 18, 2, "#c87713")
        dot(9, 8, 1.6, paper)
    elif glyph == "ℹ":
        dot(12, 12, 9 + pulse, "#2569b7")
        dot(12, 7, 1.6, paper)
        box(10.5, 10, 3, 8, paper)
        box(9, 16, 6, 2, paper)
    elif glyph == "🩺":
        # 监测屏的波形向左滚动，两个周期正好接回静止帧。
        box(8, 20, 8, 2, paper)
        box(10, 17, 4, 4, paper)
        box(1, 2, 22, 17, paper, 3.5)
        box(2.8, 3.8, 18.4, 13.4, "#092c56", 2)
        p.save()
        p.setClipRect(QtCore.QRectF(3.5, 4, 17, 13))
        trace = QtGui.QPainterPath()
        for i in range(-1, 3):
            x = 12 + 18 * (i - 2 * phase)
            trace.moveTo(x - 9, 11)
            for dx, y in ((-5, 11), (-3, 8.5), (-1, 14.5), (1, 6), (3.5, 11), (9, 11)):
                trace.lineTo(x + dx, y)
        p.setBrush(QtCore.Qt.NoBrush)
        p.setPen(QtGui.QPen(QtGui.QColor(aqua), 1.9, QtCore.Qt.SolidLine,
                            QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
        p.drawPath(trace)
        p.restore()
    elif glyph == "⚠":
        turn(9 * wave, 12, 16)
        p.setBrush(ink)
        p.setPen(QtGui.QPen(ink, 2.4, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
        p.drawPolygon([QtCore.QPointF(12, 3), QtCore.QPointF(22, 20), QtCore.QPointF(2, 20)])
        p.setPen(QtCore.Qt.NoPen)
        mark = dark if ink.lightness() > 135 else paper
        box(10.8, 9 - pulse, 2.4, 6, mark, 1.2)
        dot(12, 17.5, 1.35, mark)
    elif glyph in ("🔁", "↩"):
        # 最近记录和撤销共用向左的箭头，钟面与折返线区分动作。
        p.setPen(QtGui.QPen(ink, 2.2, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
        if glyph == "🔁":
            p.drawArc(QtCore.QRectF(3, 3, 18, 18), 154 * 16, -308 * 16)
            p.drawPolyline([QtCore.QPointF(2, 4), QtCore.QPointF(3, 9), QtCore.QPointF(8, 8)])
            turn(-90 * pulse)
            p.drawPolyline([QtCore.QPointF(12, 7), QtCore.QPointF(12, 12), QtCore.QPointF(16, 14)])
        else:
            p.translate(-1.5 * pulse, 0)
            p.drawPolyline([QtCore.QPointF(9, 4), QtCore.QPointF(4, 9), QtCore.QPointF(9, 14)])
            arc = QtGui.QPainterPath(QtCore.QPointF(4, 9))
            arc.lineTo(15, 9)
            arc.cubicTo(22, 9, 22, 19, 15, 19)
            arc.lineTo(10, 19)
            p.drawPath(arc)
    elif glyph == "📌":
        turn(30 + 12 * wave)
        box(11, 12, 2, 10, paper)
        box(8, 4, 8, 10, "#c12b52")
        box(6, 3, 12, 4, "#ff7988")
        box(5, 12, 14, 4, "#ff5671")
    elif glyph in ("×", "✕"):
        turn(45 + 18 * wave)
        box(3, 10.7, 18, 2.6, ink, 1.3)
        box(10.7, 3, 2.6, 18, ink, 1.3)
    elif glyph in ("‹", "›"):
        if glyph == "›":
            turn(180)
        p.translate(-2 * pulse, 0)
        p.setPen(QtGui.QPen(ink, 2.6, QtCore.Qt.SolidLine,
                            QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
        p.drawPolyline([QtCore.QPointF(15, 5), QtCore.QPointF(8, 12), QtCore.QPointF(15, 19)])
    elif glyph in ("←", "↑", "↓", "⬇"):
        turn({"←": 0, "↑": 90, "↓": -90, "⬇": -90}[glyph])
        p.translate(1.8 * wave, 0)
        box(4, 10.5, 17, 3, ink)
        turn(45, 4, 12)
        box(2.5, 2.5, 3, 11, ink)
        box(2.5, 10.5, 11, 3, ink)
    elif glyph == "📍":
        box(6 + 2 * pulse, 20, 12 - 4 * pulse, 2, "#953846")
        p.translate(0, -4 * pulse)
        box(11, 10, 2, 10, paper)
        dot(12, 10, 6, "#9b3647")
        dot(12, 9, 5, "#ff977c")
        dot(10, 8, 2, paper)
    else:
        # 字形只栅格化一次。直接在旋转的画布上 drawText 会反复触发彩色字体回退。
        if glyph == "→":
            p.translate(2 * wave, 0)
        elif glyph in ("▲", "▼", "▾"):
            p.translate(0, 2 * wave)
        elif glyph in ("🔄", "⟳"):
            turn(360 * phase)
        else:
            turn(10 * wave)
            p.translate(0, -1.5 * pulse)
        key = f"mct-glyph:{glyph}:{ink.rgba()}"
        pm = QtGui.QPixmapCache.find(key)
        if pm is None:
            pm = QtGui.QPixmap(48, 48)
            pm.fill(QtCore.Qt.transparent)
            with QtGui.QPainter(pm) as local:
                font = QtGui.QFont()
                font.setPixelSize(32)
                font.setBold(True)
                local.setFont(font)
                local.setPen(ink)
                local.drawText(pm.rect(), QtCore.Qt.AlignCenter, glyph)
            QtGui.QPixmapCache.insert(key, pm)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        p.drawPixmap(QtCore.QRectF(0, 0, 24, 24), pm, QtCore.QRectF(pm.rect()))
