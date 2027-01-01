# ui/qt_main/settings.py
"""Qt 设置：按任务分区，宽窗侧栏、窄窗标签，搜索不索引个人设置或凭据。"""
from html import escape
import math
import sys
import threading
import webbrowser
from pathlib import Path

_QT_DIR = Path(__file__).resolve().parent.parent.parent / "_qt"
if _QT_DIR.is_dir() and str(_QT_DIR) not in sys.path:
    sys.path.insert(0, str(_QT_DIR))

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

from core.config_schema import normalize_ui_gpu
from utils import i18n  # noqa: E402
from ui.qt_win import fit_window
from ui.qt_data_colors import DataLabel, ink
from utils.i18n import tr, trp  # noqa: E402
from utils import history_store  # noqa: E402
from utils import fx  # noqa: E402
from utils import secrets  # noqa: E402
from ui.qt_main import accent, backdrop, look
from ui.qt_main.dialog_style import apply_button_styles, set_button_kind, theme_for  # noqa: E402
from ui.qt_main.rounded_edit import RoundedLineEdit  # noqa: E402
from ui.qt_main.grad_button import GradientButton  # noqa: E402
from ui.qt_main.smooth import SmoothScrollArea, SmoothTree  # noqa: E402
from ui.qt_main.settings_bg import SettingsBg  # noqa: E402
from ui.qt_frame_anim import FrameAnim, TransitionInput, draw_slide  # noqa: E402
from ui import qt_button_icons as icons  # noqa: E402
from ui.qt_main.switch_row import SwitchRow  # noqa: E402
from ui.qt_main.settings_widgets import (  # noqa: E402
    MutedLabel, OptionCards, SegmentedControl, SettingsSection, SliderRow, StepperRow, make_row,
    SettingsSwitch, ThemeChoices, section_color)

LINK_MINECRAFT = "https://www.minecraft.net/zh-hans"
LINK_GITHUB = "https://github.com/Dreamtell/Minecraft-Migration-Tool"
LINK_MCMOD = "https://www.mcmod.cn/"
LINK_PCL = "https://pcl.ruanmao.net/"
_LINKS = (
    ("minecraft", "🌐 Minecraft 官网", LINK_MINECRAFT, ("#24724f", "#23654c")),
    ("mcmod", "📚 MC百科", LINK_MCMOD, ("#386d53", "#2b5f4d")),
    ("pcl", "🚀 PCL 启动器", LINK_PCL, ("#2a69a6", "#26598d")),
    ("github", "🐙 GitHub 仓库", LINK_GITHUB, ("#505e78", "#424f67")),
)

# 按钮树使用原生选择、焦点和滚动，整行统一绘制，避免两列的背景和缩进断开。
_ROLE_HIDDEN = QtCore.Qt.UserRole + 1
_ROLE_LOCKED = QtCore.Qt.UserRole + 2


class _BtnTree(SmoothTree):
    toggleRequested = QtCore.Signal()
    moveRequested = QtCore.Signal(int)

    def __init__(self):
        super().__init__()
        self.setObjectName("settingsBtnTree")
        self._search_rows = set()
        self._search_state = None
        # 小窗让树自己滚动，避免树和外层设置页同时出现滚动条。
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Ignored)
        self.setMinimumHeight(108)
        self.setColumnCount(2)
        self.setHeaderLabels([tr("按钮"), tr("状态")])
        self.setHeaderHidden(True)
        self.setIndentation(0)
        self.setRootIsDecorated(False)
        self.setExpandsOnDoubleClick(False)
        self.setUniformRowHeights(True)
        self.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.header().setSectionResizeMode(1, QtWidgets.QHeaderView.Fixed)
        self.header().resizeSection(1, 90)
        self.setMouseTracking(True)
        self._press = None
        self._hover = None
        self._rows = {}
        self.setStyleSheet(
            "QTreeWidget#settingsBtnTree { background: transparent; border: none; padding: 0; outline: 0; }"
            "QTreeWidget#settingsBtnTree::item { height: 36px; padding: 0; border: none; }")
        self.viewport().setAttribute(QtCore.Qt.WA_OpaquePaintEvent)
        self.verticalScrollBar().valueChanged.connect(self._clear_hover)

    def show_matches(self, keys):
        """搜索只标亮、定位，不过滤树节点；上下箭头仍按真实组内顺序移动。"""
        if not keys and self._search_state is None:
            return
        self._search_rows = keys
        groups = [self.topLevelItem(i) for i in range(self.topLevelItemCount())]
        if keys:
            if self._search_state is None:
                self._search_state = self.verticalScrollBar().value(), [g.isExpanded() for g in groups]
            first = None
            for group in groups:
                for row in range(group.childCount()):
                    item = group.child(row)
                    if item.data(0, QtCore.Qt.UserRole)[1] in keys:
                        group.setExpanded(True)
                        first = first or item
                        break
            if first:
                self.scrollToItem(first, QtWidgets.QAbstractItemView.PositionAtCenter)
        elif self._search_state is not None:
            offset, expanded = self._search_state
            self._search_state = None
            for group, state in zip(groups, expanded):
                group.setExpanded(state)
            self.doItemsLayout()
            self.verticalScrollBar().setValue(offset)
        self.viewport().update()

    def clear(self):
        self._rows.clear()
        self._clear_hover()
        self._press = None
        super().clear()

    def set_theme(self, theme):
        self._rows.clear()
        self._face = section_color(theme)
        self.fg = QtGui.QColor(theme.get("fg") or "#26394b")
        self.number = QtGui.QColor(ink(theme, "number"))
        self.accent = QtGui.QColor(theme.get("accent_fill") or theme.get("switch_on") or "#307dcc")
        self.dim = QtGui.QColor(self.fg)
        self.dim.setAlpha(160)
        self.soft = QtGui.QColor(self.fg)
        self.soft.setAlpha(17)
        self.highlight = QtGui.QColor(self.accent)
        self.highlight.setAlpha(39)
        self.viewport().update()

    def paintEvent(self, event):
        # 滚动树只更新自己的内容，不要让父卡片和整窗底图都重画一遍。
        with QtGui.QPainter(self.viewport()) as painter:
            painter.fillRect(event.rect(), self._face)
        super().paintEvent(event)

    def _actions(self, item):
        """绘制和点击共用同一份坐标。最后一列是开关，左边是组内移动。"""
        r = self.visualItemRect(item)
        x, y = self.viewport().width(), r.center().y()
        return {
            -1: QtCore.QRect(x - 154, y - 14, 30, 28),
            1: QtCore.QRect(x - 122, y - 14, 30, 28),
            0: QtCore.QRect(x - 80, y - 14, 72, 28),
        }

    @staticmethod
    def _enabled(item, action):
        if action == 0:
            return not item.data(0, _ROLE_LOCKED)
        group = item.parent()
        return 0 <= group.indexOfChild(item) + action < group.childCount()

    def _hit(self, pos):
        item = self.itemAt(pos)
        if item is None:
            return None
        if item.parent() is None:
            return (item, "group")
        for action, rect in self._actions(item).items():
            if rect.contains(pos) and self._enabled(item, action):
                return (item, action)
        return None

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        hover = self._hit(event.position().toPoint())
        if hover != self._hover:
            icons.forget(self.viewport())
            self._hover = hover
            self.viewport().setCursor(QtCore.Qt.PointingHandCursor if hover else QtCore.Qt.ArrowCursor)
            self.viewport().update()

    def _clear_hover(self):
        if self._hover is not None:
            icons.forget(self.viewport())
            self._hover = None
            self.viewport().unsetCursor()
            self.viewport().update()

    def leaveEvent(self, event):
        self._clear_hover()
        super().leaveEvent(event)

    def hideEvent(self, event):
        self._rows.clear()
        self._clear_hover()
        self._press = None
        super().hideEvent(event)

    def mousePressEvent(self, event):
        if self._sw_busy():
            self._sw_cancel()
        self._press = None
        if event.button() == QtCore.Qt.LeftButton:
            self._press = self._hit(event.position().toPoint())
            if self._press:
                # 选中会自动滚到完整行。等松手再选，避免边缘的半行在点击中途跳动。
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        pressed, self._press = self._press, None
        if pressed and event.button() == QtCore.Qt.LeftButton:
            if pressed == self._hit(event.position().toPoint()):
                item, action = pressed
                self.setCurrentItem(item)
                if action == "group":
                    item.setExpanded(not item.isExpanded())
                elif action == 0:
                    self.toggleRequested.emit()
                else:
                    self.moveRequested.emit(action)
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        pos = event.position().toPoint()
        item = self.itemAt(pos)
        if event.button() == QtCore.Qt.LeftButton and item:
            # 开关和折叠区已在第一次释放时响应，双击只触发一次。
            if item.parent() and pos.x() < self._actions(item)[-1].left():
                self.setCurrentItem(item)
                self.toggleRequested.emit()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        if self._sw_busy():
            self._sw_cancel()
        item = self.currentItem()
        if item and event.key() in (QtCore.Qt.Key_Space, QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
            if event.isAutoRepeat():
                return
            if item.parent():
                self.toggleRequested.emit()
            else:
                item.setExpanded(not item.isExpanded())
            return
        if (event.modifiers() == QtCore.Qt.AltModifier
                and event.key() in (QtCore.Qt.Key_Up, QtCore.Qt.Key_Down)):
            self.moveRequested.emit(-1 if event.key() == QtCore.Qt.Key_Up else 1)
            return
        super().keyPressEvent(event)

    @staticmethod
    def _chevron(p, center, direction, ink):
        p.save()
        p.translate(center)
        p.rotate(direction)
        p.setPen(QtGui.QPen(ink, 1.7, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawPolyline([QtCore.QPoint(-4, -2), QtCore.QPoint(0, 2), QtCore.QPoint(4, -2)])
        p.restore()

    def drawRow(self, p, option, index):
        item = self.itemFromIndex(index)
        r = option.rect.adjusted(1, 2, -4, -2)
        p.save()
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(QtCore.Qt.NoPen)
        current = item == self.currentItem()
        hover = bool(option.state & QtWidgets.QStyle.State_MouseOver)
        group = item.parent() is None
        match = bool(self._search_rows and not group and item.data(0, QtCore.Qt.UserRole)[1] in self._search_rows)
        if group or current or hover or match:
            p.setBrush(self.highlight if current or match or (group and hover) else self.soft)
            p.drawRoundedRect(r, 8, 8)
        # 125% 缩放时 Qt 经常整窗重画，复用行内的文字、图标和开关。
        # 选中/悬停底色独立绘制，正在悬停的箭头必须逐帧更新。
        if not group and self._hover and self._hover[0] is item:
            self._draw_content(p, item, r, group)
        else:
            scale = self.devicePixelRatioF()
            state = (item.isExpanded(), item.text(1)) if group else (
                item.data(0, _ROLE_HIDDEN), item.data(0, _ROLE_LOCKED),
                self._enabled(item, -1), self._enabled(item, 1))
            key = (r.size(), scale, item.text(0), self.font(), state)
            cached = self._rows.get(id(item))
            if cached is None or cached[0] != key:
                tile = QtGui.QPixmap(option.rect.size() * scale)
                tile.setDevicePixelRatio(scale)
                tile.fill(QtCore.Qt.transparent)
                with QtGui.QPainter(tile) as tp:
                    tp.setRenderHint(QtGui.QPainter.Antialiasing)
                    tp.translate(-option.rect.topLeft())
                    self._draw_content(tp, item, r, group)
                self._rows[id(item)] = key, tile
            else:
                tile = cached[1]
            p.drawPixmap(option.rect.topLeft(), tile)
        p.restore()

    def _draw_content(self, p, item, r, group):
        font = QtGui.QFont(self.font())
        font.setPointSizeF(9.5)
        font.setBold(group)
        p.setFont(font)
        if group:
            self._chevron(p, QtCore.QPoint(17, r.center().y()), 0 if item.isExpanded() else -90, self.dim)
            p.setPen(self.fg)
            p.drawText(r.adjusted(32, 0, -88, 0), QtCore.Qt.AlignVCenter, item.text(0))
            p.setPen(self.number)
            p.drawText(r.adjusted(0, 0, -20, 0), QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter, item.text(1))
        else:
            self._draw_button(p, item, r)

    def _draw_button(self, p, item, r):
        hidden = item.data(0, _ROLE_HIDDEN)
        rects = self._actions(item)
        label = r.adjusted(32, 0, -160, 0)
        p.setPen(self.dim if hidden else self.fg)
        p.drawText(label, QtCore.Qt.AlignVCenter,
                   p.fontMetrics().elidedText(item.text(0), QtCore.Qt.ElideRight, label.width()))
        for direction in (-1, 1):
            rect = rects[direction]
            enabled = self._enabled(item, direction)
            active = enabled and self._hover == (item, direction)
            center = QtCore.QPointF(rect.center())
            if active:
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(self.highlight)
                p.drawRoundedRect(rect, 7, 7)
                t = icons.hover_seconds(self.viewport(), hovered=True, area=rect)
                center.setY(center.y() + direction * (1 - math.cos(math.tau * t)))
            p.setOpacity(1.0 if enabled else .24)
            self._chevron(p, center, 180 if direction < 0 else 0, self.fg if active else self.dim)
        p.setOpacity(1.0)
        if item.data(0, _ROLE_LOCKED):
            p.setPen(self.dim)
            p.drawText(rects[0], QtCore.Qt.AlignCenter, tr("始终显示"))
            return
        center = rects[0].center()
        rail = QtCore.QRectF(center.x() - 18, center.y() - 9, 36, 18)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(self.dim if hidden else self.accent)
        p.drawRoundedRect(rail, 9, 9)
        p.setBrush(QtGui.QColor("#ffffff"))
        p.drawEllipse(QtCore.QPointF(center.x() + (-9 if hidden else 9), center.y()), 7, 7)


def extra_status_text(lines, source):
    """「默认携带的目录」那行状态。"""
    return _format_extra_status(*_check_extra_files(lines, source))


def _check_extra_files(lines, source):
    entries = [x.strip() for x in (lines or []) if str(x).strip()]
    source = str(source or "").strip()
    if not entries or not source:
        return len(entries), None
    base = Path(source)
    missing = []
    for e in entries:
        try:
            ok = (base / e.replace("\\", "/").rstrip("/")).exists()
        except Exception:
            ok = False
        if not ok:
            missing.append(e)
    return len(entries), missing


def _format_extra_status(total, missing):
    if not total:
        return tr("当前清单是空的。可在主窗口的「其它文件」中添加。")
    if missing is None:
        return i18n.trf("清单里 {n} 条；选了源整合包目录后才能显示哪些实际存在。", n=total)
    text = i18n.trf("清单里 {n} 条，源目录里找得到 {m} 条", n=total, m=total - len(missing))
    if missing:
        text += i18n.trf("（找不到：{names}{more}）", names="、".join(missing[:4]),
                         more=tr(" 等") if len(missing) > 4 else "")
    else:
        text += tr("，这次都会带上 ✅")
    return text


def ask_close_action(parent):
    """点 ❌ 时问一次：收进托盘 / 直接退出 / 取消。返回 (action|None, remember)。"""
    dlg = QtWidgets.QDialog(parent)
    dlg.setWindowTitle(tr("关闭窗口"))
    v = QtWidgets.QVBoxLayout(dlg)
    v.addWidget(QtWidgets.QLabel(tr("要把程序收进系统托盘继续运行,还是直接退出?")))
    remember = QtWidgets.QCheckBox(tr("记住我的选择,以后不再询问"))
    v.addWidget(remember)
    row = QtWidgets.QHBoxLayout()
    btn_tray = QtWidgets.QPushButton(tr("收进托盘继续运行"))
    btn_exit = QtWidgets.QPushButton(tr("直接退出"))
    btn_cancel = QtWidgets.QPushButton(tr("取消"))
    for b in (btn_tray, btn_exit, btn_cancel):
        row.addWidget(b)
    v.addLayout(row)
    result = {"action": None}

    def pick(action):
        result["action"] = action
        dlg.accept()

    btn_tray.clicked.connect(lambda: pick("tray"))
    btn_exit.clicked.connect(lambda: pick("exit"))
    btn_cancel.clicked.connect(dlg.reject)
    set_button_kind(btn_tray, "add")
    set_button_kind(btn_exit, "danger")
    set_button_kind(btn_cancel, "neutral")
    apply_button_styles(dlg)
    btn_tray.setDefault(True)
    dlg.exec()
    return result["action"], remember.isChecked()


_TAB_RADIUS = 10
_TAB_SLIDE_MS = 170
_PAGE_SLIDE_MS = 150
_PAGE_SLIDE_DY = 10


class _SectionCache(QtWidgets.QGraphicsEffect):
    """空闲时准备一张透明分区图，滚动期间才接管合成。"""

    def __init__(self, section):
        super().__init__(section)
        self.pix = None
        self.setEnabled(False)
        section.setGraphicsEffect(self)
        section.installEventFilter(self)

    def eventFilter(self, obj, event):
        if not self.isEnabled() and event.type() in (
                QtCore.QEvent.Paint, QtCore.QEvent.Resize, QtCore.QEvent.Hide, QtCore.QEvent.LayoutRequest):
            self.pix = None
        return False

    def prepare(self):
        section = self.parent()
        if not section.isVisible() or self.pix is not None:
            return
        scale = section.devicePixelRatioF()
        pix = QtGui.QPixmap(section.size() * scale)
        if pix.isNull():
            return
        pix.setDevicePixelRatio(scale)
        pix.fill(QtCore.Qt.transparent)
        section.render(pix, QtCore.QPoint(), QtGui.QRegion(), QtWidgets.QWidget.DrawChildren)
        self.pix = pix

    def draw(self, painter):
        section = self.parent()
        scale = section.devicePixelRatioF()
        if (self.pix is None or self.pix.devicePixelRatioF() != scale
                or self.pix.size() != section.size() * scale):
            self.pix = self.sourcePixmap(QtCore.Qt.LogicalCoordinates, None,
                                         QtWidgets.QGraphicsEffect.NoPad)
        if self.pix.isNull():
            self.drawSource(painter)
        else:
            painter.drawPixmap(0, 0, self.pix)


class _SettingsPage(SmoothScrollArea):
    """分数缩放下移动透明页面会重绘所有可见子控件。只在用户滚动时合成分区。"""

    def __init__(self):
        super().__init__()
        self._layers = []
        self._pixel_scroll = False
        self._watching = False
        self._pending = []
        self._warm = QtCore.QTimer(self)
        self._warm.setSingleShot(True)
        self._warm.timeout.connect(self._prepare_one)
        self._idle = QtCore.QTimer(self)
        self._idle.setSingleShot(True)
        self._idle.setInterval(65)
        self._idle.timeout.connect(self._release_layers)
        self.verticalScrollBar().sliderReleased.connect(self._release_layers)

    def _queue_preparation(self):
        self._pending = self.findChildren(_SectionCache)
        if self._pending and self.isVisible() and self.verticalScrollBar().maximum():
            self._warm.start(160)

    def _prepare_one(self):
        # 避开切页动画和拖动。每次只处理一张，鼠标和滚轮随时可以打断。
        if self._layers or self._sw_busy() or not self.isVisible() or not self._pending:
            return
        self._pending.pop(0).prepare()
        if self._pending:
            self._warm.start(12)

    def _watch_input(self):
        if not self._watching:
            self._warm.stop()
            handle = self.window().windowHandle()
            if handle is not None:
                handle.installEventFilter(self)
                self._watching = True

    def wheelEvent(self, event):
        self._pixel_scroll = bool(event.pixelDelta().y())
        try:
            super().wheelEvent(event)
            if self._sw_busy():
                self._watch_input()   # 第一帧尚未移动时点击也要取消惯性
        finally:
            self._pixel_scroll = False

    def scrollContentsBy(self, dx, dy):
        if dy and (self._pixel_scroll or self._sw_busy() or self.verticalScrollBar().isSliderDown()):
            if not self._layers:
                self._watch_input()
                for layer in self.findChildren(_SectionCache):
                    if layer.parent().isVisible():
                        self._layers.append(layer)
                        layer.setEnabled(True)
            # 触控板不一定发送 ScrollEnd。连续输入共用一次快照，停下即还原。
            self._idle.start()
        super().scrollContentsBy(dx, dy)

    def tick_scroll(self, now=None):
        running = super().tick_scroll(now)
        if not running:
            self._release_layers()
        return running

    def _release_layers(self):
        self._idle.stop()
        if self._watching:
            handle = self.window().windowHandle()
            if handle is not None:
                handle.removeEventFilter(self)
            self._watching = False
        if not self._layers:
            return
        for layer in self._layers:
            layer.setEnabled(False)
            layer.pix = None
        self._layers.clear()
        self._queue_preparation()

    def stop_scroll(self):
        if self._sw_busy():
            self._sw_cancel()
        self._release_layers()

    def eventFilter(self, obj, event):
        # 在 Qt 分发点击之前停住页面，避免按下和松开时控件已经错位。
        if (getattr(self, "_watching", False) and event.type() in (
                QtCore.QEvent.MouseButtonPress, QtCore.QEvent.KeyPress,
                QtCore.QEvent.TouchBegin, QtCore.QEvent.WindowDeactivate)):
            self.stop_scroll()
        return super().eventFilter(obj, event)

    def showEvent(self, event):
        super().showEvent(event)
        self._queue_preparation()

    def hideEvent(self, event):
        self._release_layers()
        self._warm.stop()
        self._pending.clear()
        super().hideEvent(event)

    def resizeEvent(self, event):
        self.stop_scroll()
        super().resizeEvent(event)
        self._queue_preparation()


def _draw_category(p, key, center, ink, lift):
    """导航图标统一用 20 像素线稿，不依赖各系统的彩色 emoji 字体。"""
    p.save()
    p.translate(center.x(), center.y() - lift)
    p.setBrush(QtCore.Qt.NoBrush)
    p.setPen(QtGui.QPen(ink, 1.7, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
    if key == "look":
        p.drawRoundedRect(QtCore.QRectF(-9, -7, 18, 12), 2, 2)
        p.drawLine(0, 5, 0, 8)
        p.drawLine(-4, 8, 4, 8)
    elif key == "input":
        for y, x in ((-6, -3), (0, 4), (6, -2)):
            p.drawLine(-8, y, x - 2, y)
            p.drawEllipse(QtCore.QPoint(x, y), 2, 2)
            p.drawLine(x + 2, y, 8, y)
    elif key == "buttons":
        for x in (-8, 2):
            for y in (-8, 2):
                p.drawRoundedRect(QtCore.QRectF(x, y, 6, 6), 1.5, 1.5)
    elif key == "migrate":
        for _ in range(2):
            p.drawLine(-8, -4, 8, -4)
            p.drawPolyline([QtCore.QPoint(4, -8), QtCore.QPoint(8, -4), QtCore.QPoint(4, 0)])
            p.rotate(180)
    elif key == "mods":
        p.drawEllipse(QtCore.QPointF(), 8.5, 8.5)
        p.drawEllipse(QtCore.QPointF(), 3.8, 8.5)
        p.drawLine(-8, 0, 8, 0)
    elif key == "alerts":
        path = QtGui.QPainterPath(QtCore.QPointF(-7.5, 5))
        path.cubicTo(-4, 2, -8, -7, 0, -7)
        path.cubicTo(8, -7, 4, 2, 7.5, 5)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(0, -9, 0, -7)
        p.drawLine(-1, 8, 1, 8)
    else:
        p.drawRoundedRect(QtCore.QRectF(-8, -4, 14, 12), 2, 2)
        p.drawLine(-1, 1, 8, -8)
        p.drawLine(2, -8, 8, -8)
        p.drawLine(8, -8, 8, -2)
    p.restore()


class _SearchField(QtWidgets.QLineEdit):
    """独立绘制搜索图标和快捷键，输入后让出右侧给清除按钮。"""

    def __init__(self):
        super().__init__()
        self.setProperty("roundedEdit", True)
        self.setFrame(False)
        self.setTextMargins(35, 0, 8, 0)
        self.setClearButtonEnabled(True)
        self.setFixedWidth(294)

    def set_theme(self, th):
        self._ink = QtGui.QColor(th["fg"])
        self._soft = QtGui.QColor(self._ink)
        self._soft.setAlpha(163)
        self._edge = QtGui.QColor(self._ink)
        self._edge.setAlpha(52)
        self._accent = QtGui.QColor(th.get("card_sel_bar", "#347cc6"))
        self._face = QtGui.QColor(section_color(th))
        self.setStyleSheet(
            'QLineEdit[roundedEdit="true"] {background:transparent; border:none; color:%s;'
            ' padding:0; min-height:36px; max-height:36px;}' % self._ink.name())
        palette = self.palette()
        palette.setColor(QtGui.QPalette.PlaceholderText, self._soft)
        self.setPalette(palette)

    def paintEvent(self, event):
        with QtGui.QPainter(self) as p:
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            focus = self.hasFocus()
            look.draw_physical_rounded_border(p, self.rect(), 11, self._accent if focus else self._edge,
                                              2 if focus else 1, fill=self._face)
            p.setPen(QtGui.QPen(self._accent if focus else self._soft, 1.6,
                                QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawEllipse(QtCore.QPointF(17, 17), 5.6, 5.6)
            p.drawLine(21, 21, 25, 25)
            if not self.text() and not focus:
                key = QtCore.QRectF(self.width() - 60, 7, 50, 22)
                look.draw_physical_rounded_border(p, key, 6, self._edge)
                f = self.font()
                f.setPointSizeF(8.0)
                p.setFont(f)
                p.setPen(self._soft)
                p.drawText(key, QtCore.Qt.AlignCenter, "Ctrl+F")
        super().paintEvent(event)


class _PillTabBar(QtWidgets.QTabBar):
    """宽窗口使用左侧导航，窄窗口保留横向页签和键盘切页。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDrawBase(False)
        self.setExpanding(False)
        self.setUsesScrollButtons(True)
        self.setMouseTracking(True)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        f = self.font()
        f.setPointSizeF(10.0)
        f.setBold(True)
        self.setFont(f)
        self._hover = -1
        self._sel_rect = QtCore.QRectF()
        self._anim = FrameAnim(self)
        self._anim.setDuration(_TAB_SLIDE_MS)
        self._anim.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        self.currentChanged.connect(self._slide_to_current)
        self.set_theme({})

    # ---- 配色 ----
    def set_theme(self, theme):
        th = dict(theme or {})
        self._theme = th
        self._fg = th.get("fg") or "#000000"
        self._hover_pill = QtGui.QColor(self._fg)
        self._hover_pill.setAlpha(18)
        self._accent = QtGui.QColor(th.get("card_sel_bar") or "#347cc6")
        self._sel = QtGui.QColor(section_color(th))
        self._sel.setAlpha(222)
        self._tint = QtGui.QColor(self._accent)
        self._tint.setAlpha(45)
        if not self._anim.state() == QtCore.QAbstractAnimation.Running:
            self._sel_rect = self._current_pill()
        self.update()

    # ---- 几何 ----
    def _vertical(self):
        return self.shape() == QtWidgets.QTabBar.RoundedWest

    def tabSizeHint(self, index):
        # 横排只用短名，660 宽的小窗口也能直接点到全部分类。
        return QtCore.QSize(184, 62) if self._vertical() else QtCore.QSize(86, 58)

    def minimumTabSizeHint(self, index):
        return self.tabSizeHint(index)

    def _pill_rect(self, i):
        return QtCore.QRectF(self.tabRect(i)).adjusted(2, 4, -2, -4)

    def tabLayoutChange(self):
        super().tabLayoutChange()
        if hasattr(self, "_anim"):
            self._anim.stop()
            self._sel_rect = self._current_pill()

    def _current_pill(self):
        i = self.currentIndex()
        if 0 <= i < self.count():
            return self._pill_rect(i)
        return QtCore.QRectF()

    def _on_anim(self, 值):
        try:
            self._sel_rect = QtCore.QRectF(值)
        except Exception:
            pass
        self.update()

    def _slide_to_current(self, index):
        """选中块滑过去；第一次/还没露出来就直接摆好。"""
        if index < 0 or index >= self.count():
            return
        目标 = self._pill_rect(index)
        if self._sel_rect.isEmpty() or not self.isVisible() or fx.anim_scale() <= 0:
            self._anim.stop()
            self._sel_rect = 目标
            self.update()
            return
        self._anim.stop()
        self._anim.setStartValue(QtCore.QRectF(self._sel_rect))
        self._anim.setEndValue(QtCore.QRectF(目标))
        self._anim.start()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if not self._anim.state() == QtCore.QAbstractAnimation.Running:
            self._sel_rect = self._current_pill()

    # ---- 事件 ----
    def mouseMoveEvent(self, e):
        i = self.tabAt(e.position().toPoint())
        if i >= 0 and not self.isTabEnabled(i):
            i = -1
        if i != self._hover:
            icons.forget(self)
            self._hover = i
            self.update()
        super().mouseMoveEvent(e)

    def leaveEvent(self, e):
        if self._hover != -1:
            icons.forget(self)
            self._hover = -1
            self.update()
        super().leaveEvent(e)

    def hideEvent(self, event):
        icons.forget(self)
        self._hover = -1
        self._anim.stop()
        super().hideEvent(event)

    # ---- 绘制 ----
    def paintEvent(self, _e):
        if self._hover >= 0 and not self.isTabEnabled(self._hover):
            icons.forget(self)
            self._hover = -1
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.TextAntialiasing, True)
        p.setFont(self.font())
        cur = self.currentIndex()
        p.setPen(QtCore.Qt.NoPen)
        if 0 <= self._hover < self.count() and self._hover != cur and self.isTabEnabled(self._hover):
            p.setBrush(self._hover_pill)
            p.drawRoundedRect(self._pill_rect(self._hover), _TAB_RADIUS, _TAB_RADIUS)
        if cur >= 0 and self.isTabEnabled(cur):
            rect = self._sel_rect if self._anim.state() == QtCore.QAbstractAnimation.Running else self._current_pill()
            p.setBrush(self._sel)
            p.drawRoundedRect(rect, _TAB_RADIUS, _TAB_RADIUS)
            p.setBrush(self._tint)
            p.drawRoundedRect(rect, _TAB_RADIUS, _TAB_RADIUS)
            p.setBrush(self._accent)
            if self._vertical():
                mark = QtCore.QRectF(rect.left(), rect.center().y() - 11, 3, 22)
            else:
                mark = QtCore.QRectF(rect.center().x() - 10, rect.bottom() - 2, 20, 2)
            p.drawRoundedRect(mark, 1.5, 1.5)
        hint_font = QtGui.QFont(self.font())
        hint_font.setPointSizeF(8.5)
        hint_font.setBold(False)
        for i in range(self.count()):
            key, short, hint = self.tabData(i) or ("", self.tabText(i), "")
            enabled = self.isTabEnabled(i)
            selected = i == cur and enabled
            ink = QtGui.QColor(self._fg)
            if not enabled:
                ink.setAlpha(80)
            r = self._pill_rect(i)
            label = self.tabText(i) if self._vertical() else short
            # 窄窗图标在上、短名在下，英文也不需要横向滚动或省略。
            t = icons.hover_seconds(self, hovered=True, area=self.tabRect(i)) if i == self._hover and enabled else 0
            center = (QtCore.QPointF(r.x() + 23, r.center().y()) if self._vertical()
                      else QtCore.QPointF(r.center().x(), r.top() + 14))
            _draw_category(p, key, center, self._accent if selected else ink, 1.1 * (1 - math.cos(math.tau * t)))
            p.setFont(self.font())
            p.setPen(ink)
            if self._vertical():
                r.setLeft(r.x() + 45)
                align = QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter
                p.drawText(r.adjusted(0, 3, -3, -22), align, label)
                ink.setAlpha(166 if enabled else 65)
                p.setFont(hint_font)
                p.setPen(ink)
                p.drawText(r.adjusted(0, 24, -4, -2), align,
                           p.fontMetrics().elidedText(hint, QtCore.Qt.ElideRight, int(r.width()) - 5))
            else:
                p.drawText(r.adjusted(0, 22, 0, -2), QtCore.Qt.AlignCenter, label)
        p.end()


class _DataHint(DataLabel):
    """设置页的辅助文字，动态值按数据类型着色。"""

    def __init__(self, theme):
        super().__init__(theme=theme)
        self.setContentsMargins(6, 0, 6, 0)
        self.setWordWrap(True)
        self.set_theme(theme)

    def set_theme(self, theme):
        super().set_theme(theme)
        self.setStyleSheet("color: %s;" % (theme.get("muted_fg") or "#888888"))


class _ConnectionStatus(MutedLabel):
    """切换主题时保留当前状态，不重新读取密钥文件。"""

    _note = _value = ""

    def set_status(self, note, value, theme):
        self._note, self._value = note, value
        self.set_theme(theme)

    def set_theme(self, theme):
        if not self._value:
            super().set_theme(theme)
            self.setTextFormat(QtCore.Qt.PlainText)
            self.setText(self._note)
            return
        green = theme.get("ok_fg") or ("#7ee787" if look.is_dark(theme) else "#2e7d32")
        self.setStyleSheet("color: %s;" % green)
        muted = theme.get("muted_fg") or "#888888"
        self.setTextFormat(QtCore.Qt.RichText)
        self.setText(f'<span style="color: {muted}">{escape(self._note)}</span>{escape(self._value)}')


class _BackgroundName(MutedLabel):
    """给操作按钮留空间，保留文件扩展名，悬停查看完整名称。"""

    def __init__(self, theme):
        super().__init__("", theme)
        self.setTextFormat(QtCore.Qt.PlainText)
        self.setWordWrap(False)
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)

    def set_theme(self, theme):
        self.setStyleSheet("color: %s;" % ink(theme, "path"))

    def show_name(self, name):
        self.setToolTip(name)
        self.setText(self.fontMetrics().elidedText(name, QtCore.Qt.ElideMiddle, self.contentsRect().width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.show_name(self.toolTip())


class _PageSlide(QtWidgets.QWidget):
    """只移动一次性透明快照，底下的真实页面始终保留布局和输入。"""

    def __init__(self, dialog):
        super().__init__(dialog)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.setAttribute(QtCore.Qt.WA_OpaquePaintEvent)
        self.hide()
        self.pix = None
        self.offset = 0.0
        self._input = TransitionInput(self, self.cancel)
        self.anim = FrameAnim(self, smooth_long_frames=True)
        self.anim.setDuration(_PAGE_SLIDE_MS)
        self.anim.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        self.anim.setStartValue(float(_PAGE_SLIDE_DY))
        self.anim.setEndValue(0.0)
        self.anim.valueChanged.connect(self._move)
        self.anim.finished.connect(self.cancel)

    def play(self, page):
        dpr = page.devicePixelRatioF()
        pix = QtGui.QPixmap(page.size() * dpr)
        if pix.isNull():
            return
        pix.setDevicePixelRatio(dpr)
        pix.fill(QtCore.Qt.transparent)
        page.render(pix, QtCore.QPoint(), QtGui.QRegion(), QtWidgets.QWidget.DrawChildren)
        self.pix = pix
        self.setGeometry(QtCore.QRect(page.mapTo(self.parentWidget(), QtCore.QPoint()), page.size()))
        self.offset = float(_PAGE_SLIDE_DY)
        self.show()
        self.raise_()
        self.update()
        self.anim.start()

    def _move(self, offset):
        self.offset = float(offset)
        self.update()

    def cancel(self):
        self.anim.stop()
        if self.pix is not None:
            self.update()
        self.hide()
        self.pix = None

    def paintEvent(self, event):
        with QtGui.QPainter(self) as p:
            dialog = self.parentWidget()
            if dialog._bg_frame_pm is not None:
                p.drawPixmap(-self.pos(), dialog._bg_frame_pm)
            else:
                p.fillRect(self.rect(), dialog.palette().window())
            if self.pix is not None:
                draw_slide(p, self.pix, self.offset)


class SettingsDialog(QtWidgets.QDialog):
    """普通设置即时生效，凭据须显式保存。"""

    _paints_popup_background = True
    _cf_test_done = QtCore.Signal(bool, str)
    _ROLLBACK_ORDER = ("mods", "config", "saves", "files", "extras")

    def __init__(self, parent, config=None):
        super().__init__(parent)
        self._text_bindings = []
        self._bind(self.setWindowTitle, "⚙ 设置")
        cfg = dict(config if config is not None else getattr(parent, "config", {}) or {})
        self._cfg = cfg
        self._parent_win = parent
        self._theme = theme_for(self, str(cfg.get("theme", "light") or "light"))
        self._building = True                 # 构建期间不要触发「改了就落地」
        self._applying = False                # 防止 _live → 控件回写 → _live 递归
        # 静态玻璃极光背景只在缓存失效时绘制。前景控件动画不再和背景共用刷新预算。
        self._bg = SettingsBg(self._theme, fx.normalize(cfg.get("fx_level")),
                              self.devicePixelRatioF())
        self._bg_frame_pm = None
        self._bg_frame_dirty = True
        fit_window(self, 660, 460, 960, 720)

        self._search_origin = None
        self._search_float = False
        self._tabs = QtWidgets.QTabWidget()
        self._tabs.setDocumentMode(True)
        self._tabs.setTabBar(_PillTabBar(self._tabs))
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)
        header = QtWidgets.QHBoxLayout()
        header.setContentsMargins(6, 0, 6, 0)
        self.heading = self._text(QtWidgets.QLabel(), "设置")
        font = self.heading.font()
        font.setPointSizeF(18)
        font.setBold(True)
        self.heading.setFont(font)
        header.addWidget(self.heading)
        self.context_label = _DataHint(self._theme)
        self.context_label.setWordWrap(False)
        self.context_label.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        header.addWidget(self.context_label, 1)
        self.search = _SearchField()
        self._bind_placeholder(self.search, "搜索设置")
        self.search_shortcut = QtGui.QShortcut(QtGui.QKeySequence.Find, self)
        self.search_shortcut.activated.connect(self.search.setFocus)
        self.search_shortcut.activated.connect(self.search.selectAll)
        header.addWidget(self.search)
        root.addLayout(header)
        root.addWidget(self._tabs, 1)
        self.empty = self._text(QtWidgets.QLabel(), "没有匹配的设置")
        self.empty.setAlignment(QtCore.Qt.AlignCenter)
        self.empty.hide()
        root.addWidget(self.empty, 1)
        bar = QtWidgets.QWidget()
        bar_lay = QtWidgets.QHBoxLayout(bar)
        bar_lay.setContentsMargins(6, 0, 6, 0)
        bar_lay.addWidget(self._text(MutedLabel(theme=self._theme), "常规设置自动保存，连接凭据需手动保存"), 1)
        self.close_btn = self._text(icons.IconButton(), "✕ 关闭")
        set_button_kind(self.close_btn, "danger")
        self.close_btn.clicked.connect(self.close)
        bar_lay.addWidget(self.close_btn)
        root.addWidget(bar)

        self._build_look_tab()
        self._build_input_tab()
        self._build_buttons_tab()
        self._build_migrate_tab()
        self._build_mods_tab()
        self._build_alerts_tab()
        self._build_links_tab()
        self._building = False
        self._sync_button_styles()
        self._tab_style()
        self._page_slide = _PageSlide(self)
        self._tabs.currentChanged.connect(self._on_tab_changed)
        self._index_sections()
        self.search.textChanged.connect(self._filter_sections)
        # 回车只处理搜索，不触发打开文件、清除或关闭。
        for button in self.findChildren(QtWidgets.QPushButton):
            button.setAutoDefault(False)
        self._layout_navigation()
        self._update_context()

    def _bind(self, setter, *sources):
        """保留静态文案的源键。换语言只重放这些赋值，不读取或改写用户输入。"""
        self._text_bindings.append((setter, sources))
        setter(*map(tr, sources))

    def _text(self, widget, *sources):
        self._bind(widget.setText, *sources)
        return widget

    def _bind_placeholder(self, edit, source):
        self._bind(edit.setPlaceholderText, source)
        self._bind(edit.setAccessibleName, source)

    def _add_page(self, page, key, title, short, hint):
        page.setObjectName(key)
        index = self._tabs.addTab(page, "")

        def set_labels(name, compact, description):
            self._tabs.setTabText(index, name)
            bar = self._tabs.tabBar()
            bar.setTabData(index, (key, compact, description))
            bar.setAccessibleTabName(index, name)

        self._bind(set_labels, title, short, hint)

    def _index_sections(self):
        self._sections = [
            [(sec, self._search_terms(sec)) for sec in self._tabs.widget(i).findChildren(SettingsSection)]
            for i in range(self._tabs.count())
        ]
        self._proxy_terms = " ".join([
            self.cf_proxy_toggle.text(), self.cf_proxy_url.placeholderText(),
            self.cf_proxy_token.placeholderText(), *(b.text() for b in self._proxy_buttons)
        ]).casefold()

    def _update_context(self):
        if self._search_origin is None:
            text = self._tabs.tabText(self._tabs.currentIndex())
        else:
            count = sum(not section.isHidden() for page in self._sections for section, _ in page)
            text = trp("匹配 {0} 个分区", count)
        self.context_label.setText(text)

    def _layout_navigation(self):
        position = QtWidgets.QTabWidget.West if self.width() >= 900 and self.height() >= 560 else QtWidgets.QTabWidget.North
        if self._tabs.tabPosition() != position:
            self._tabs.setTabPosition(position)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._bg_frame_pm = None
        self._bg_frame_dirty = True
        if hasattr(self, "_page_slide"):
            self._page_slide.cancel()
        if hasattr(self, "_tabs"):
            self._layout_navigation()

    def moveEvent(self, event):
        super().moveEvent(event)
        # 背景是缓存贴图，移动窗口时不触发任何背景计算。

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key_Escape and self.search.text():
            self.search.clear()
            return
        super().keyPressEvent(event)

    def _search_terms(self, section):
        # 只索引静态文案，不包含用户文件、密钥状态和输入内容。
        dynamic = (self.bg_name, self.cf_status_label, self.tag_cache_label, self.scroll_stepper.value_label,
                   self.marker_preview, self.extra_status_label, self.btn_summary)
        labels = []
        # 不索引输入内容、主题色值或含本机路径的提示。
        labels.extend(w.placeholderText() for w in section.findChildren(QtWidgets.QLineEdit))
        labels.extend(w.text() for w in section.findChildren(QtWidgets.QLabel) if w not in dynamic)
        labels.extend(w.text() for w in section.findChildren(QtWidgets.QAbstractButton)
                      if w not in (self.accent_picker.custom, self.rollback_toggle))
        labels.extend(w.text() + " " + w.description() for w in section.findChildren(SwitchRow))
        labels.extend(str(item[0]) for w in section.findChildren(SegmentedControl) for item in w.items())
        labels.extend(w.accessibleName() for w in section.findChildren(OptionCards))
        if section is self._rollback_section:
            labels.append(tr("默认还原"))
        if section is self._buttons_section:
            labels.append(tr("显示、隐藏、排序"))
        if section is self._float_section:
            labels.append(tr("网络延迟"))
        if section.isAncestorOf(self.accent_picker):
            labels.extend([self.accent_picker.custom.accessibleName(), tr("自定义…")])
        if section.isAncestorOf(self.bg_name):
            labels.append(tr("壁纸 动态背景 取景"))
        if section.isAncestorOf(self.tag_cache_label):
            labels.append(tr("分类缓存"))
        return " ".join(labels).casefold()

    def _stop_scrolling(self):
        page = self._tabs.currentWidget()
        if page is not None:
            page.stop_scroll()
        if self.btn_tree._sw_busy():
            self.btn_tree._sw_cancel()

    def _match_page(self, index, sections, words, button_keys):
        """按分类名、分区标题、正文、跨层组合、可配置按钮名依次定位。"""
        _, short, _ = self._tabs.tabBar().tabData(index)
        category = self._tabs.tabText(index).casefold()
        if not words or " ".join(words) in (category, short.casefold()):
            return 5, [sec for sec, _ in sections]
        headers = [sec for sec, _ in sections if all(w in sec.head.text().casefold() for w in words)]
        if headers:
            return 4, headers
        matches = [sec for sec, body in sections if all(w in body for w in words)]
        if matches:
            return 3, matches
        matches = [sec for sec, body in sections if all(w in category or w in body for w in words)]
        if matches:
            return 2, matches
        # 「历史」优先去迁移历史，而不是按钮列表里的同名动作。
        if button_keys and self._tabs.widget(index).objectName() == "buttons":
            return 1, [self._buttons_section]
        return 0, []

    def _filter_sections(self, text):
        self._stop_scrolling()
        self._page_slide.cancel()
        words = text.casefold().split()
        if self._search_origin is None:
            if not words:
                return
            self._search_origin = (
                self._tabs.currentIndex(),
                [self._tabs.widget(i).verticalScrollBar().value() for i in range(self._tabs.count())],
                self.rollback_toggle.isChecked(), self.cf_proxy_toggle.isChecked())
        original, offsets, rollback_open, proxy_open = self._search_origin
        hits = {}
        detail_hits = set()
        button_words = [w for w in words if w not in (tr("按钮").casefold(), tr("按钮布局").casefold())]
        button_keys = {key for key, label in self._btn_labels.items()
                       if button_words and all(w in tr(label).casefold() for w in button_words)}
        for i, sections in enumerate(self._sections):
            score, matches = self._match_page(i, sections, words, button_keys)
            if matches:
                hits[i] = score
                if score < 5:   # 搜分类名只切页，保留用户原有的折叠状态。
                    detail_hits.update(matches)
            for sec, _ in sections:
                sec.setVisible(sec in matches)

        # 只临时展开命中的折叠项。搜索不切换任何功能开关，也不读取用户输入或文件路径。
        self.rollback_toggle.setChecked(rollback_open or self._rollback_section in detail_hits)
        self.cf_proxy_toggle.setChecked(proxy_open or (self._cf_section in detail_hits and
                                                       any(w in self._proxy_terms for w in words)))
        self._search_float = self._float_section in detail_hits
        self._show_float_options(self.float_switch.isChecked())
        self._tabs.setVisible(bool(hits))
        self.empty.setVisible(not hits)
        if hits:
            current = self._tabs.currentIndex()
            chosen = max(hits, key=lambda i: (hits[i], i == current)) if words else original
            self._tabs.setTabEnabled(chosen, True)
            self._tabs.setCurrentIndex(chosen)
        for i in range(self._tabs.count()):
            self._tabs.setTabEnabled(i, i in hits)
            if i in hits:
                # 先按折叠后的内容重算滚动范围，否则清除搜索时旧位置会被截断到 0。
                page = self._tabs.widget(i)
                page.widget().layout().activate()
                QtCore.QCoreApplication.sendEvent(page, QtCore.QEvent(QtCore.QEvent.LayoutRequest))
                page.verticalScrollBar().setValue(0 if words else offsets[i])
        self.btn_tree.show_matches(button_keys)
        if not words:
            self._search_origin = None
        self._update_context()

    # ================= 静态背景 =================
    def _redraw_static_bg(self):
        """只在窗口打开、主题或屏幕缩放变化时重建一次背景缓存。"""
        if not self.isVisible() or self.isMinimized() or self._bg.is_off():
            return
        self._bg_frame_pm = None
        self._bg_frame_dirty = True
        self.update()

    def _bg_on_screen(self):
        """拖到另一块屏幕时按新缩放重建静态缓存。"""
        self._stop_scrolling()
        try:
            self._bg.set_scale(self.devicePixelRatioF())
        except Exception:
            pass
        self._bg_frame_pm = None
        self._bg_frame_dirty = True
        self._page_slide.cancel()
        if self.isVisible():
            self._redraw_static_bg()

    def changeEvent(self, e):
        super().changeEvent(e)
        # Windows 还原时有时只清除最小化标志，不会再发送 showEvent。
        if e.type() == QtCore.QEvent.WindowStateChange:
            self._redraw_static_bg()

    def showEvent(self, e):
        super().showEvent(e)
        if getattr(self, "_bg", None) is not None:
            self._bg.set_scale(self.devicePixelRatioF())
            self._bg.set_theme(self._theme)
            self._redraw_static_bg()
        try:
            wh = self.windowHandle()
            if wh is not None and not getattr(self, "_bg_scr_hooked", False):
                wh.screenChanged.connect(lambda *_: self._bg_on_screen())
                self._bg_scr_hooked = True
        except Exception:
            pass

    def hideEvent(self, e):
        self._page_slide.cancel()
        if getattr(self, "_bg", None) is not None:
            self._bg.invalidate()          # 下次打开按新尺寸/主题重烘
        self._bg_frame_pm = None
        super().hideEvent(e)

    def closeEvent(self, e):
        if getattr(self, "_bg", None) is not None:
            self._bg.invalidate()
        self._bg_frame_pm = None
        super().closeEvent(e)

    def _popup_background_changed(self):
        self._page_slide.cancel()
        self._bg_frame_pm = None
        self._bg_frame_dirty = True

    def _raster_background(self):
        w, h = self.width(), self.height()
        dpr = max(1.0, self.devicePixelRatioF())
        pw, ph = max(1, round(w * dpr)), max(1, round(h * dpr))
        pm = self._bg_frame_pm
        resized = pm is None or pm.width() != pw or pm.height() != ph or pm.devicePixelRatioF() != dpr
        if resized or self._bg_frame_dirty:
            if resized:
                pm = QtGui.QPixmap(pw, ph)
                pm.setDevicePixelRatio(dpr)
            pm.fill(QtGui.QColor(self._theme.get("bg") or "#2e2e2e"))
            with QtGui.QPainter(pm) as bp:
                bp.setRenderHint(QtGui.QPainter.Antialiasing)
                self._bg.paint(bp, w, h)
            self._bg_frame_pm = pm
            self._bg_frame_dirty = False
        return pm

    def paintEvent(self, e):
        """先贴静态背景缓存，再让对话框和子控件正常绘制。"""
        background = getattr(self, "_popup_bg", None)
        pm = background.render(self._theme["bg"]) if background else None
        if pm is not None:
            self._bg_frame_pm = pm  # 切页过渡与窗口底图共用同一份缓存。
        elif self._bg is not None and not self._bg.is_off():
            pm = self._raster_background()
        if pm is not None:
            with QtGui.QPainter(self) as p:
                p.drawPixmap(0, 0, pm)
        super().paintEvent(e)

    # ================= 换主题（主窗口切开着的时候） =================
    def _resolve_theme(self, theme):
        """theme 可以是主窗口的 theme 字典，也可以是 "light"/"dark" 字符串。

        字符串按名字取完整主题（**不能**回头问父窗口：主窗口正在换主题的途中
        调过来时，父窗口那本字典可能还是旧的）；字典只补缺的键。
        """
        from utils import theme as theme_mod
        if isinstance(theme, dict):
            if theme.get("bg") and theme.get("fg"):
                return dict(theme)
            name = "dark" if self._background_is_dark(theme.get("bg")) else "light"
            merged = dict(theme_mod.DARK_THEME if name == "dark" else theme_mod.LIGHT_THEME)
            merged.update(theme)
            return merged
        name = str(theme or "light")
        base = theme_mod.DARK_THEME if name == "dark" else theme_mod.LIGHT_THEME
        return dict(base)

    @staticmethod
    def _background_is_dark(bg):
        c = QtGui.QColor(bg or "")
        if not c.isValid():
            return False
        return 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue() < 140

    def _sync_button_styles(self):
        # 主窗口的样式已经覆盖子对话框。重复设置会再次刷新全部控件。
        rules = look.button_rules(self._theme)
        if self._parent_win is not None and rules in self._parent_win.styleSheet():
            if self.styleSheet():
                self.setStyleSheet("")
        elif self.styleSheet() != rules:
            apply_button_styles(self, self._theme)

    def set_theme(self, theme):
        """主窗口切了主题，设置窗还开着时跟着换。

        设置窗的配色是构造时冻结的（`self._theme` + 各控件的 QSS/自绘缓存），
        主窗口只换全局 QSS/调色板，不碰这个对话框，所以页签条、分区卡、开关、
        滑杆、分段条、说明文字、快捷链接、「界面按钮」树会整片停在旧主题
        （实测浅色窗里嵌着深色树）。这里一次性全部重刷，幂等。
        """
        th = self._resolve_theme(theme)
        if th == self._theme:
            return
        self._stop_scrolling()
        self._page_slide.cancel()
        self._theme = th
        if getattr(self, "_bg", None) is not None:
            self._bg.set_theme(th)        # 缓存里带颜色，内部会作废重烘
        self._bg_frame_pm = None
        self._bg_frame_dirty = True
        # 1) 对话框级 QSS（语义按钮 / 调色板）
        self._sync_button_styles()
        # 2) 导航、标题与搜索框
        self._tab_style()
        # 3) 各页的自绘控件（分区卡 / 开关 / 分段条 / 滑杆 / 步进 / 选择卡 / 说明文字）
        for cls in (SettingsSection, SwitchRow, SegmentedControl, SliderRow, accent.AccentPicker,
                    StepperRow, OptionCards, MutedLabel, RoundedLineEdit):
            for w in self.findChildren(cls):
                fn = getattr(w, "set_theme", None)
                if callable(fn):
                    fn(th)
        for label in self.findChildren(DataLabel):
            label.set_theme(th)
        # make_row 生成的左标签是裸 QLabel，颜色写在自己的样式表里
        fg = th.get("fg") or "#000000"
        for lab in self.findChildren(QtWidgets.QLabel):
            if lab.property("rowLabel"):
                lab.setStyleSheet("color: %s;" % fg)
        # 4) 关闭背景后，链接按钮的圆角也要跟随所在的分区底色。
        corner = section_color(th).name()
        for edit in self.findChildren(RoundedLineEdit):
            edit.set_corner_bg(corner)
        for btn in (getattr(self, "link_buttons", None) or {}).values():
            btn.set_theme(th)
            btn.set_corner_bg(corner)
        # 5) 「界面按钮」自绘分组和开关跟随主题。
        if hasattr(self, "btn_tree"):
            self.btn_tree.set_theme(th)
        # 6) 主题页的分段条跟着外部切换走（否则主窗口换成深色，这里还指着“浅色”）
        if hasattr(self, "theme_seg"):
            self.theme_seg.setValue("dark" if self._theme_is_dark() else "light")
        # 7) 滚动区 / 页面底色：Holder 是裸 QWidget，吃调色板；主窗口换主题时
        #    app palette 已经换过了，这里让它们按新调色板重铺一次（QSS 不管这些底）
        for scroll in self.findChildren(SmoothScrollArea):
            scroll.setAutoFillBackground(False)
            holder = scroll.widget()
            if holder is not None:
                holder.setAutoFillBackground(False)     # 页面透出静态背景，见 _page()
            scroll.viewport().update()
        self.update()

    # ================= 公共小工具 =================
    def _page(self):
        """一页 = 滚动区 + 竖排容器。"""
        scroll = _SettingsPage()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        holder = QtWidgets.QWidget()
        # 透明页面让分区之间露出设置窗口缓存的静态背景。
        holder.setAutoFillBackground(False)
        holder.setObjectName("settingsPage")
        holder.setStyleSheet("QWidget#settingsPage {background: transparent;}")
        scroll.viewport().setAutoFillBackground(False)
        scroll.setStyleSheet("QScrollArea{background:transparent;border:none;}")
        lay = QtWidgets.QVBoxLayout(holder)
        lay.setContentsMargins(12, 4, 8, 6)
        lay.setSpacing(12)
        lay.addStretch(1)
        scroll.setWidget(holder)
        return scroll, lay

    def _add_section(self, lay, title, *, note="", cache=True):
        sec = SettingsSection("", self._theme, note)
        self._bind(sec.head.setText, title)
        if sec.note is not None:
            self._bind(sec.note.setText, note)
        if cache:  # 按钮树有自己的行缓存，不叠加第二层快照。
            _SectionCache(sec)
        lay.insertWidget(lay.count() - 1, sec)
        return sec

    def _row(self, sec, title, widget, *, stretch=False):
        own_name = bool(widget.accessibleName())
        row, label = make_row("", widget, self._theme, stretch=stretch)

        def set_title(text):
            label.setText(text.rstrip("：:"))
            if not own_name:
                widget.setAccessibleName(label.text())

        self._bind(set_title, title)
        return sec.add(row)

    def _switch(self, sec, title, desc, key, default=False, spacing=0, after=None):
        sw = self._text(SettingsSwitch(self._theme, ""), title, desc)
        sw.setChecked(bool(self._cfg.get(key, default)))
        sec.add(sw, spacing)
        # 只在用户操作时保存，初始化或程序同步状态不触发配置写回。
        sw.toggle = self._wrap_toggle(sw, key, after)
        return sw

    def _wrap_toggle(self, sw, key, after=None):
        orig = sw.toggle

        def toggle():
            if sw.isEnabled():
                orig()
                self._live({key: sw.isChecked()})
                if after is not None:
                    after()
        return toggle

    def _live(self, values):
        """把一项改动立刻落到主窗口 + 配置。"""
        if self._building or self._applying:
            return
        self._stop_scrolling()
        self._page_slide.cancel()
        self._applying = True
        try:
            self._cfg.update(values)
            fn = getattr(self._parent_win, "_apply_settings", None)
            if callable(fn):
                fn(self._values_full(), silent=True)
            if "theme" in values or "theme_accent" in values:
                base = self._resolve_theme(self.theme_seg.value())
                self.set_theme(accent.palette(base, self.accent_picker.value()))
            if "fx_level" in values:
                from ui.qt_main import backdrop as _backdrop
                _backdrop.sync_fx_all()
                if getattr(self, "_bg", None) is not None:
                    # 四档要立刻看得出区别：off 停表，其余按新档位重建线段/星星
                    self._bg.set_level(fx.normalize(values.get("fx_level")))
                    self._bg_frame_pm = None
                    self._bg_frame_dirty = True
                    self.update()
        finally:
            self._applying = False

    # ---------- 主窗口背景图 ----------
    def _sync_bg_name(self):
        from ui.qt_main import backdrop
        selection = self._cfg.get("main_bg_image")
        if selection is None:
            selection = backdrop.current_selection()
        if selection == backdrop.BUILTIN_VIDEO:
            name = tr("示例视频")
        else:
            name = Path(str(selection)).name if selection else tr("未设置（用纯色底）")
        self.bg_name.show_name(name)
        return bool(selection)

    def _sync_bg_row(self):
        has_bg = self._sync_bg_name()
        if not has_bg and self.focusWidget() is self.bg_clear_btn:
            # 禁用前把焦点留在同一行，避免滚动区跟着焦点跳到下一张卡。
            self.bg_pick_btn.setFocus()
        self.bg_clear_btn.setEnabled(has_bg)
        if not hasattr(self, "bg_off_x"):
            return
        off = self._cfg.get("main_bg_offset") or [0, 0]
        try:
            x, y = int(off[0]), int(off[1])
        except Exception:
            x, y = 0, 0
        self.bg_off_x.setValue(x)      # SliderRow.setValue 默认不回调,不会把配置又写一遍
        self.bg_off_y.setValue(y)
        for sl in (self.bg_off_x, self.bg_off_y):
            sl.setEnabled(has_bg)
        self.bg_center_btn.setEnabled(has_bg)
        self._set_section_details(self._bg_section, has_bg, self.bg_center_btn, self.bg_clear_btn,
                                  self._x_row, self._y_row, self._bg_hint)

    def _on_bg_offset(self, _v=0):
        """滑杆松手才走到这里:写配置 + 立刻挪图,不用重启。"""
        from ui.qt_main import backdrop as _backdrop
        x = int(self.bg_off_x.value())
        y = int(self.bg_off_y.value())
        self._cfg["main_bg_offset"] = [x, y]
        _backdrop.apply_offset(x, y)

    def _center_bg(self):
        if not self._cfg.get("main_bg_image"):
            return
        self.bg_off_x.setValue(0)
        self.bg_off_y.setValue(0)
        self._on_bg_offset()

    def _pick_background(self):
        from ui.qt_main import backdrop as _backdrop
        path = _backdrop.pick_file(self)
        if path:
            self._set_background(path)

    def _set_background(self, path):
        """换背景(静态图/动图/视频):写配置 + 已装上的背景立刻换(不重启)。"""
        from ui.qt_main import backdrop as _backdrop
        selection = str(path or "")
        path = _backdrop.resolve_path(selection)
        if path and not _backdrop.can_load(path):
            # 文件选择框收图片与视频,但文件损坏、扩展名标错、或者当前 Qt 构建
            # 缺对应格式/多媒体插件时都读不出来。不拦的话配置照写、界面照显示
            # 文件名,主窗口却一点变化都没有,下次启动也还是纯色底 —— 用户只会
            # 觉得「选了没用」。这里直接拒绝,保持原来的背景。
            toast = getattr(self._parent_win, "toast", None)
            if callable(toast):
                if _backdrop.is_video_path(path) and not _backdrop.has_multimedia():
                    toast(tr("当前环境缺少视频解码组件，无法加载动态视频背景"), "warn")
                elif selection == _backdrop.BUILTIN_VIDEO:
                    toast(tr("内置示例视频无法读取，请检查程序文件。"), "warn")
                elif _backdrop.is_video_path(path):
                    toast(tr("这个视频读不出来，换一个试试"), "warn")
                else:
                    toast(tr("这张图读不出来，换一张试试"), "warn")
            return
        self._cfg["main_bg_image"] = selection
        _backdrop.apply_to_all(selection)
        self._sync_bg_row()

    def _muted(self, sec, text, spacing=0):
        lab = self._text(MutedLabel(theme=self._theme), text)
        sec.add(lab, spacing)
        return lab

    def _tab_style(self):
        th = self._theme
        self._tabs.tabBar().set_theme(th)
        fg = th.get("fg", "#23354a")
        rgb = QtGui.QColor(fg).getRgb()[:3]
        soft = "rgba(%d,%d,%d,22)" % rgb
        hover = "rgba(%d,%d,%d,40)" % rgb
        fill = QtGui.QColor(th.get("accent_fill", "#2b71b6"))
        ink = th.get("accent_ink", "#ffffff")
        self._tabs.setStyleSheet(
            "QTabWidget::pane {border:none;}"
            "QPushButton[tone=neutral], QToolButton[disclosure=true] {color:%s; background:%s;"
            " border:none; border-radius:8px; padding:0 11px; min-height:30px;}"
            "QPushButton[tone=neutral]:hover,QPushButton[tone=neutral]:focus,"
            "QToolButton[disclosure=true]:hover,QToolButton[disclosure=true]:focus {background:%s;}"
            "QPushButton[mainAction=true] {color:%s; background:%s;}"
            "QPushButton[mainAction=true]:hover,QPushButton[mainAction=true]:focus {background:%s;}"
            "QPushButton[tone=neutral]:disabled {color:%s; background:%s;}" %
            (fg, soft, hover, ink, fill.name(), fill.darker(112).name(), th.get("muted_fg", "#888888"), soft))
        self.heading.setStyleSheet("color: %s;" % fg)
        self.empty.setStyleSheet("color: %s;" % fg)
        self.search.set_theme(th)
        # 图标按 ButtonText 取色，悬停与聚焦只改变底色，避免浅色模式图标黑、文字白。
        self.close_btn.setStyleSheet(
            "QPushButton {color:%s; background:%s; padding:0 18px; border-radius:9px;}"
            "QPushButton:hover,QPushButton:focus {background:%s;}"
            "QPushButton:pressed {background:%s;}" % (
                ink, fill.name(), fill.darker(112).name(), fill.darker(125).name()))

    def _on_tab_changed(self, index):
        self._update_context()
        self._page_slide.cancel()
        if (self._building or index < 0 or not self.isVisible()
                or fx.anim_scale() <= 0 or self._search_origin is not None):
            return
        page = self._tabs.widget(index)
        if page is not None and page.isVisible():
            self._page_slide.play(page)

    def _segment(self, choices, value):
        control = SegmentedControl(choices, value, self._theme)

        def set_labels(*labels):
            control.setLabels([text[:1].upper() + text[1:] for text in labels])

        self._bind(set_labels, *(choice[0] for choice in choices))
        return control

    def _build_look_tab(self):
        page, lay = self._page()
        sec = self._add_section(lay, "主题与语言")
        self.theme_seg = ThemeChoices(self._cfg.get("theme") or "light", self._theme)
        self.theme_seg.valueChanged.connect(lambda v: self._live({"theme": v}))
        self._row(sec, "主题：", self.theme_seg)
        self.accent_picker = accent.AccentPicker(self._cfg.get("theme_accent"), self._theme)
        self.accent_picker.changed.connect(lambda color: self._live({"theme_accent": color}))
        self._row(sec, "主题色：", self.accent_picker)

        self.lang_seg = self._segment([("中文", "zh", "cn"), ("English", "en", "us")], i18n.language())
        self.lang_seg.valueChanged.connect(lambda v: self._change_language(v))
        self._row(sec, "界面语言：", self.lang_seg)

        self._bg_section = sec = self._add_section(lay, "背景与取景")
        from ui.qt_main.backdrop import BUILTIN_VIDEO
        bg_row = QtWidgets.QWidget()
        bgl = QtWidgets.QHBoxLayout(bg_row)
        bgl.setContentsMargins(0, 0, 0, 0)
        bgl.setSpacing(8)
        self.bg_pick_btn = self._text(QtWidgets.QPushButton(), "选择文件…")
        self._bind(self.bg_pick_btn.setToolTip,
                   "支持 PNG、JPG、GIF、WebP 图片和 MP4、WebM、MOV 等视频。弹窗沿用主窗口取景，图片模糊显示，视频和动图取一帧模糊显示。")
        set_button_kind(self.bg_pick_btn, "neutral")
        self.bg_pick_btn.setProperty("mainAction", True)
        self.bg_pick_btn.clicked.connect(self._pick_background)
        self.bg_sample_btn = self._text(QtWidgets.QPushButton(), "内置示例")
        self._bind(self.bg_sample_btn.setToolTip, "使用随程序提供的示例视频作为背景")
        set_button_kind(self.bg_sample_btn, "neutral")
        self.bg_sample_btn.clicked.connect(lambda: self._set_background(BUILTIN_VIDEO))
        self.bg_clear_btn = self._text(QtWidgets.QPushButton(), "清除")
        set_button_kind(self.bg_clear_btn, "neutral")
        self.bg_clear_btn.clicked.connect(lambda: self._set_background(""))
        self.bg_center_btn = self._text(QtWidgets.QPushButton(), "居中")
        set_button_kind(self.bg_center_btn, "neutral")
        self.bg_center_btn.clicked.connect(self._center_bg)
        self.bg_name = _BackgroundName(self._theme)
        bgl.addWidget(self.bg_name, 1)
        bgl.addWidget(self.bg_pick_btn)
        bgl.addWidget(self.bg_sample_btn)
        bgl.addWidget(self.bg_center_btn)
        bgl.addWidget(self.bg_clear_btn)
        self._row(sec, "图片或视频", bg_row, stretch=True)

        # 取景位置:两个滑杆(-100..100 的百分比)。图是 cover 铺满的,所以「能挪的」
        # 只在图比窗口多出来的那一截上;某一轴刚好等宽时那一轴挪不动,属正常。
        off = self._cfg.get("main_bg_offset") or [0, 0]
        try:
            off_x, off_y = int(off[0]), int(off[1])
        except Exception:
            off_x, off_y = 0, 0
        self.bg_off_x = SliderRow(-100, 100, off_x, self._theme, width_hint=300)
        self.bg_off_x.valueChanged.connect(self._on_bg_offset)
        self._x_row = self._row(sec, "水平取景：", self.bg_off_x, stretch=True)
        self.bg_off_y = SliderRow(-100, 100, off_y, self._theme, width_hint=300)
        self.bg_off_y.valueChanged.connect(self._on_bg_offset)
        self._y_row = self._row(sec, "垂直取景：", self.bg_off_y, stretch=True)
        self._bg_hint = self._muted(sec, "0 = 居中；负值取左/上，正值取右/下（松手生效）")
        self._sync_bg_row()

        sec = self._add_section(lay, "渲染性能", note="重启后生效")
        self.gpu_seg = self._segment(
            [("自动", "auto"), ("优先 GPU", "on"), ("关闭", "off")],
            normalize_ui_gpu(self._cfg.get("ui_gpu")))
        self.gpu_seg.valueChanged.connect(lambda v: self._live({"ui_gpu": v}))
        self._row(sec, "GPU 加速", self.gpu_seg)
        self._muted(sec, "自动加速地图、视频和卡片。优先 GPU 还会加速日志和切换动画。")
        self._add_page(page, "look", "外观与显示", "外观", "主题、背景、语言")

    def _build_input_tab(self):
        page, lay = self._page()
        sec = self._add_section(lay, "清单操作")
        self.scroll_stepper = StepperRow(1, 5, self._scroll_speed_value(), self._theme)
        self.scroll_stepper.valueChanged.connect(lambda v: self._live({"scroll_speed": v}))
        self._row(sec, "平滑滚动速度", self.scroll_stepper)
        self._bind(self.scroll_stepper.setToolTip, "平滑滚动速度（1 最慢，5 最快，3 为默认值）")
        self.blank_exit_switch = self._switch(
            sec, "点空白处取消清单文本框焦点", "只移开输入焦点，编辑开关保持不变。", "blank_exit_edit", True)

        sec = self._add_section(lay, "按钮反馈")
        self.feel_seg = self._segment(
            [("干脆", "crisp"), ("标准", "standard"), ("沉", "heavy")],
            str(self._cfg.get("start_btn_feel", "standard") or "standard"))
        self.feel_seg.valueChanged.connect(lambda v: self._live({"start_btn_feel": v}))
        self._row(sec, "开始迁移按钮手感：", self.feel_seg)
        # 音效：开关 + 试听同一行
        self.sfx_test_btn = self._text(icons.IconButton(), "▶ 试听")
        set_button_kind(self.sfx_test_btn, "neutral")
        self.sfx_test_btn.clicked.connect(self._test_sfx)
        self.sfx_switch = self._text(SettingsSwitch(self._theme, "", action=self.sfx_test_btn),
                                     "按钮音效", "鼠标悬停或按下按钮时播放。")
        self.sfx_switch.setChecked(bool(self._cfg.get("sfx_on", False)))
        self.sfx_switch.toggle = self._wrap_toggle(self.sfx_switch, "sfx_on")
        sec.add(self.sfx_switch)
        self._sfx_hover = str(self._cfg.get("sfx_hover") or "")
        self._sfx_press = str(self._cfg.get("sfx_press") or "")

        self._add_page(page, "input", "操作与音效", "操作", "滚动、编辑、手感")

    def _build_migrate_tab(self):
        page, lay = self._page()
        sec = self._add_section(lay, "开始迁移")
        self.confirm_switch = self._switch(
            sec, "正式迁移前再确认一次", "", "confirm_migrate", True)
        try:
            cd = max(1, min(10, int(self._cfg.get("start_countdown", 5))))
        except Exception:
            cd = 5
        self.countdown_slider = SliderRow(1, 10, cd, self._theme)
        self.countdown_slider.valueChanged.connect(lambda v: self._live({"start_countdown": v}))
        self._row(sec, "倒计时（秒）", self.countdown_slider, stretch=True)
        self._muted(sec, "倒计时期间再次点击「开始迁移」可取消。")
        # 这是只读的本次迁移范围，不再让它单独占据一张卡片。
        self.extra_status_label = DataLabel(theme=self._theme)
        self.extra_status_label.setWordWrap(True)
        self.extra_status_label.setContentsMargins(0, 0, 0, 0)
        self.extra_status_label.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        # 与主窗口的目录提示一样，切换语言时只重排文字，不再访问源目录。
        self._extra_status = self._extra_status_from_parent()
        self._update_extra_status()
        self._row(sec, "其它文件", self.extra_status_label, stretch=True)

        sec = self._add_section(lay, "模组文件名")
        self.rename_switch = self._switch(
            sec, "为迁移后的模组添加前缀", "只改目标目录中的文件名。", "rename_migrated_mods",
            False, after=self._refresh_marker_preview)
        self.marker_seg = SegmentedControl(
            [(m, m) for m in ("★", "☆", "▶", "◆", "●", "✦", "✚", "【新】", "NEW_")],
            str(self._cfg.get("rename_marker", "★") or "★"), self._theme, height=28, min_seg_w=44)
        self.marker_seg.valueChanged.connect(self._on_marker_changed)
        self._row(sec, "标记：", self.marker_seg)
        self.marker_preview = _DataHint(self._theme)
        sec.add(self.marker_preview)
        self._refresh_marker_preview()

        sec = self._add_section(lay, "迁移历史", note="超出后删除最旧记录")
        try:
            hl_val = int(history_store.get_limit())
        except Exception:
            hl_val = 10
        self.history_slider = SliderRow(history_store.MIN_LIMIT, history_store.MAX_LIMIT,
                                        hl_val, self._theme)
        self.history_slider.valueChanged.connect(lambda v: self._live({"history_limit": v}))
        self._row(sec, "保留记录（份）", self.history_slider, stretch=True)
        self._bind(self.history_slider.setToolTip, "迁移历史保留份数（1–15，超出后删除最旧记录）")

        self._rollback_section = sec = self._add_section(lay, "回滚范围")
        panel = QtWidgets.QWidget()
        checks = QtWidgets.QVBoxLayout(panel)
        checks.setContentsMargins(0, 0, 0, 0)
        checks.setSpacing(5)
        self.rollback_toggle = self._disclosure(sec, panel, "回滚范围")
        sec.header.addWidget(self.rollback_toggle)
        sec.add(panel)
        rollback_items = (("mods", "模组（mods/）"), ("config", "配置（config/）"),
                          ("saves", "存档（saves/）"), ("files", "根目录文件（options.txt 等）"),
                          ("extras", "「其它文件」清单里的条目"))
        saved = self._cfg.get("rollback_parts")
        if isinstance(saved, (list, tuple)) and saved:
            saved = {key for key in self._ROLLBACK_ORDER if key in saved} or {"mods"}
        else:
            saved = set(self._ROLLBACK_ORDER)
        self._rollback_switches = {}
        for key, text in rollback_items:
            sw = self._text(SettingsSwitch(self._theme, ""), text)
            sw.setChecked(key in saved)
            sw.toggle = self._wrap_rollback_toggle(sw, key)
            checks.addWidget(sw)
            self._rollback_switches[key] = sw
        checks.addWidget(self._text(MutedLabel(theme=self._theme), "至少保留一项。回滚时勾选「记住我的选择」可更新默认范围。"))
        self._update_rollback_count()

        self._add_page(page, "migrate", "迁移与回滚", "迁移", "确认、标记、历史")

    def _connection_input(self, placeholder, *, secret=False):
        edit = RoundedLineEdit(theme=self._theme, radius=10, pad_x=12)
        edit.set_corner_bg(section_color(self._theme).name())
        self._bind_placeholder(edit, placeholder)
        edit.setStyleSheet('QLineEdit[roundedEdit="true"] {background:transparent; border:none;'
                           ' padding:0; min-height:32px; max-height:32px;}')
        if secret:
            edit.setEchoMode(QtWidgets.QLineEdit.Password)
        return edit

    def _build_mods_tab(self):
        page, lay = self._page()
        sec = self._add_section(lay, "模组卡片", note="分类缓存")
        self.match_switch = self._switch(
            sec, "在后台匹配联网模组详情", "匹配成功后，右键打开联网详情，双击查看本地信息。",
            "card_matching", True)
        self._muted(sec,
            "打开卡片视图时向 Modrinth 发送文件摘要。未匹配时，如已配置 CurseForge，再查询文件指纹。"
            "不上传文件内容或路径。关闭后仍可手动联网搜索。")

        self.tags_switch = self._switch(
            sec, "联网获取模组分类", "从 Modrinth 获取分类并缓存，离线时按关键词推测。",
            "online_tags", False, 4)
        self.tag_cache_label = sec.note
        self._update_tag_cache_label()

        self._cf_section = tags = self._add_section(lay, "CurseForge 连接", note="可选")
        key_row = QtWidgets.QWidget()
        kl = QtWidgets.QHBoxLayout(key_row)
        kl.setContentsMargins(6, 0, 6, 0)
        self.cf_key_edit = self._connection_input("CurseForge API Key（可选）", secret=True)
        self.cf_key_edit.setClearButtonEnabled(True)
        kl.addWidget(self.cf_key_edit, 1)
        self.cf_save_btn = self._text(QtWidgets.QPushButton(), "保存")
        self.cf_test_btn = self._text(QtWidgets.QPushButton(), "测试")
        self.cf_clear_btn = self._text(QtWidgets.QPushButton(), "清除")
        set_button_kind(self.cf_save_btn, "add")
        set_button_kind(self.cf_test_btn, "neutral")
        set_button_kind(self.cf_clear_btn, "danger")
        for b in (self.cf_save_btn, self.cf_test_btn, self.cf_clear_btn):
            b.setAutoDefault(False)
            kl.addWidget(b)
        self.cf_save_btn.clicked.connect(self._save_cf_key)
        self.cf_test_btn.clicked.connect(self._test_cf_key)
        self.cf_clear_btn.clicked.connect(self._clear_cf_key)
        tags.add(key_row)
        self.cf_status_label = _ConnectionStatus("", self._theme)
        tags.add(self.cf_status_label)
        self._cf_testing = False
        self._cf_test_done.connect(self._on_cf_test_done)
        self._update_cf_status()
        self._muted(tags, "连接顺序：自定义中转、个人 Key、内置中转。")
        self._add_cf_proxy_editor(tags)

        self._float_section = sec = self._add_section(lay, "模组平台延迟浮标")
        self.float_switch = self._switch(
            sec, "显示桌面浮标", "单击查看延迟曲线，拖动调整位置。", "net_float_on",
            after=lambda: self._reveal_on_expand(self.float_dock_switch))
        try:
            fs = max(40, min(96, int(self._cfg.get("net_float_size", 56))))
        except Exception:
            fs = 56
        sizes = [("小", "44"), ("中", "56"), ("大", "72")]
        if fs not in (44, 56, 72):   # 旧版可填其它尺寸，不能把已有的值显示成“小”。
            sizes.append((f"{fs} px", str(fs)))
        self.float_size_seg = self._segment(sizes, str(fs))
        self.float_size_seg.valueChanged.connect(
            lambda v: self._live({"net_float_size": int(v)}))
        self._float_size = self._row(sec, "延迟浮标大小：", self.float_size_seg)
        self.float_shadow_switch = self._switch(sec, "浮标带阴影", "", "net_float_shadow", True)
        self.float_dock_switch = self._switch(
            sec, "贴边收起", "只露出一条边，鼠标移入时展开。", "net_float_dock", True)
        self.float_switch.toggled.connect(self._show_float_options)
        self._show_float_options(self.float_switch.isChecked())
        self._add_page(page, "mods", "模组平台", "模组", "匹配、联网、浮标")

    def _show_float_options(self, enabled):
        # 搜索期间露出命中的子选项，不需要实际开启桌面浮标。
        self._set_section_details(self._float_section, enabled or self._search_float,
                                  self._float_size, self.float_shadow_switch, self.float_dock_switch)

    def _build_links_tab(self):
        page, lay = self._page()
        cfg_row = QtWidgets.QWidget()
        cl = QtWidgets.QHBoxLayout(cfg_row)
        cl.setContentsMargins(6, 0, 6, 0)
        self.open_cfg_btn = self._text(icons.IconButton(), "📝 打开配置文件")
        set_button_kind(self.open_cfg_btn, "neutral")
        self.open_cfg_btn.clicked.connect(self.open_config_file)
        cl.addWidget(self._text(MutedLabel(theme=self._theme), "手动编辑配置文件后，请重启程序。"), 1)
        cl.addWidget(self.open_cfg_btn)

        self._add_section(lay, "本地配置").add(cfg_row)

        links = self._add_section(lay, "常用链接")
        link_row = QtWidgets.QWidget()
        ll = QtWidgets.QGridLayout(link_row)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(8)
        self.link_buttons = {}
        for index, (key, label, url, colors) in enumerate(_LINKS):
            btn = GradientButton(tr(label), theme=self._theme, height=40, width=150,
                                 font_pt=9.0, bold=True, colors=colors)
            # GradientButton 默认按物理像素定高。此处按逻辑高度布局，避免高 DPI 下压到文字。
            btn.setFixedHeight(40)
            self._bind(btn.setText, label)
            self._bind(btn.setAccessibleName, label)
            btn.set_corner_bg(section_color(self._theme).name())
            btn.setToolTip(url)
            btn.clicked.connect(lambda _=False, u=url: self.open_link(u))
            ll.addWidget(btn, index // 2, index % 2)
            self.link_buttons[key] = btn
        for btn in self.link_buttons.values():
            btn.setMinimumWidth(btn.width())
            btn.setMaximumWidth(16777215)
            btn.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        ll.setColumnStretch(0, 1)
        ll.setColumnStretch(1, 1)
        links.add(link_row)
        self._muted(links, "模组资料可查阅 MC 百科，问题和建议可在 GitHub 上反馈。")
        self._add_page(page, "links", "配置与链接", "链接", "本地文件、常用站点")

    def _set_section_details(self, section, visible, *widgets):
        for widget in widgets:
            widget.setVisible(visible)
        if self._building or not section.isVisible():
            return
        # 按钮松开时可能立即重绘。先从内到外完成布局，否则旧高度会把
        # 剩余控件撑开一帧，滚动区随后缩短时它们又跳回原处。
        page = self._tabs.currentWidget()
        page.stop_scroll()
        self._page_slide.cancel()
        section.layout().activate()
        page.widget().layout().activate()
        QtCore.QCoreApplication.sendPostedEvents(page.viewport(), QtCore.QEvent.LayoutRequest)

    def _reveal_on_expand(self, panel):
        # 只连接用户操作，不响应程序同步；等布局更新后再滚动。
        page = self._tabs.currentWidget()

        def reveal():
            if panel.isVisible() and page.isAncestorOf(panel):
                page.ensureWidgetVisible(panel, 0, 12)

        if panel.isVisible():
            QtCore.QTimer.singleShot(0, panel, reveal)

    def _disclosure(self, section, panel, title):
        toggle = QtWidgets.QToolButton()
        toggle.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self._bind(toggle.setAccessibleName, title)
        self._bind(toggle.setText, title)
        toggle.setProperty("disclosure", True)
        toggle.setCursor(QtCore.Qt.PointingHandCursor)
        toggle.setFocusPolicy(QtCore.Qt.StrongFocus)
        toggle.setCheckable(True)

        def show_panel(on):
            toggle.setArrowType(QtCore.Qt.DownArrow if on else QtCore.Qt.RightArrow)
            self._set_section_details(section, on, panel)

        toggle.toggled.connect(show_panel)
        toggle.clicked.connect(lambda on: on and self._reveal_on_expand(panel))
        show_panel(False)
        return toggle

    def _add_cf_proxy_editor(self, tags):
        panel = QtWidgets.QWidget()
        self.cf_proxy_toggle = self._disclosure(tags, panel, "自定义中转")
        head = QtWidgets.QHBoxLayout()
        head.setContentsMargins(6, 0, 6, 0)
        head.addWidget(self.cf_proxy_toggle)
        head.addStretch()
        self.cf_open_btn = self._text(icons.IconButton(), "📝 打开密钥文件")
        self.cf_open_btn.setAutoDefault(False)
        set_button_kind(self.cf_open_btn, "neutral")
        self._bind(self.cf_open_btn.setToolTip, "用系统默认应用打开。文件可能包含明文密钥，请勿分享。")
        self.cf_open_btn.clicked.connect(self._open_cf_secret_file)
        head.addWidget(self.cf_open_btn)
        tags.add_layout(head)
        layout = QtWidgets.QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._text(MutedLabel(theme=self._theme),
            "仅使用可信中转。中转可看到搜索词、项目编号和单个文件指纹。保存后留空个人 Key 输入框，点上方「测试」验证当前连接。"))
        self.cf_proxy_url = self._connection_input("中转地址（HTTPS）")
        self.cf_proxy_token = self._connection_input("中转令牌（APP_TOKEN）", secret=True)
        layout.addWidget(self.cf_proxy_url)
        layout.addWidget(self.cf_proxy_token)
        buttons = QtWidgets.QHBoxLayout()
        self._proxy_buttons = []
        for clear, label in ((False, "保存中转"), (True, "清除中转")):
            button = self._text(QtWidgets.QPushButton(), label)
            self._proxy_buttons.append(button)
            button.setAutoDefault(False)
            set_button_kind(button, "danger" if clear else "add")
            button.clicked.connect(lambda checked=False, remove=clear: self._edit_cf_proxy(remove))
            buttons.addWidget(button)
        buttons.addStretch()
        layout.addLayout(buttons)
        tags.add(panel)

    def _edit_cf_proxy(self, clear=False):
        ok, msg = secrets.update_proxy_settings(
            self.cf_proxy_url.text(), self.cf_proxy_token.text(), clear=clear)
        if ok:
            self.cf_proxy_url.clear()
            self.cf_proxy_token.clear()
        self._toast(msg, "ok" if ok else "warn")
        self._update_cf_status()

    def _scroll_speed_value(self):
        try:
            v = int(self._cfg.get("scroll_speed", 3))
        except Exception:
            v = 3
        return max(1, min(5, v))

    def _on_marker_changed(self, v):
        """换标记符号：立刻生效，并刷新下面的效果预览。"""
        self._live({"rename_marker": v})
        self._refresh_marker_preview()

    def _refresh_marker_preview(self):
        on = self.rename_switch.isChecked() if hasattr(self, "rename_switch") else False
        marker = self.marker_seg.value() if hasattr(self, "marker_seg") else "★"
        state = tr("已开启") if on else tr("未开启")
        # 关着的时候也把符号画出来，「方便先挑」
        self.marker_preview.setText(
            trp("效果（{0}）：{1} create-1.20.1-6.0.9.jar", state, marker))

    def _update_rollback_count(self):
        switches = self._rollback_switches.values()
        text = trp("默认还原 {0} / {1} 项", sum(s.isChecked() for s in switches), len(switches))
        self.rollback_toggle.setText(text)
        self.rollback_toggle.setAccessibleName(tr("回滚范围") + " · " + text)

    def _wrap_rollback_toggle(self, sw, key):
        orig = sw.toggle

        def toggle():
            if not sw.isEnabled():
                return
            if sw.isChecked() and sum(1 for s in self._rollback_switches.values() if s.isChecked()) <= 1:
                return                      # 至少留一项
            orig()
            picked = [k for k, s in self._rollback_switches.items() if s.isChecked()]
            self._update_rollback_count()
            self._live({"rollback_parts": picked or ["mods"]})
        return toggle

    def _build_buttons_tab(self):
        page, lay = self._page()
        self._buttons_section = sec = self._add_section(lay, "界面按钮", cache=False)
        try:
            from ui.qt_main.buttons import DEFAULT_ORDER, GROUPS, LABELS, LOCKED
        except Exception:
            DEFAULT_ORDER, GROUPS, LABELS, LOCKED = {}, (), {}, {"start"}
        self._btn_groups = GROUPS
        self._btn_labels = LABELS
        self._btn_locked = set(LOCKED)
        # 「恢复默认」在别的方法里用；DEFAULT_ORDER 原来只是这里的局部名字
        self._btn_default = DEFAULT_ORDER
        hidden = set(self._cfg.get("buttons_hidden") or [])
        order_cfg = self._cfg.get("button_order") or {}
        self._btn_order = {}
        for gkey, glabel in GROUPS:
            saved = list(dict.fromkeys(k for k in (order_cfg.get(gkey) or [])
                                       if k in DEFAULT_ORDER.get(gkey, [])))
            rest = [k for k in (DEFAULT_ORDER.get(gkey) or []) if k not in saved]
            self._btn_order[gkey] = saved + rest

        self.btn_tree = _BtnTree()
        help_text = "开关控制显示，箭头调整组内顺序。也可以按空格切换，Alt + ↑ / ↓ 移动。"
        self._bind(self.btn_tree.setAccessibleName, "界面按钮")
        self._bind(self.btn_tree.setAccessibleDescription, help_text)
        self.btn_tree.set_theme(self._theme)
        self.btn_tree.toggleRequested.connect(self._toggle_btn_visible)
        self.btn_tree.moveRequested.connect(self._move_btn)
        sec.add(self.btn_tree)
        lay.setStretch(0, 1)
        lay.setStretch(1, 0)
        sec.body.setStretch(0, 1)

        bar = QtWidgets.QHBoxLayout()
        self.btn_summary = DataLabel(theme=self._theme)
        self.btn_summary.setWordWrap(False)
        bar.addWidget(self.btn_summary)
        bar.addStretch()
        self.btn_fold = QtWidgets.QPushButton()
        self.btn_fold.clicked.connect(self._fold_btn_groups)
        self.btn_tree.itemExpanded.connect(self._sync_fold_button)
        self.btn_tree.itemCollapsed.connect(self._sync_fold_button)
        reset = self._text(QtWidgets.QPushButton(), "恢复默认")
        reset.clicked.connect(self._reset_btns)
        for button in (self.btn_fold, reset):
            set_button_kind(button, "neutral")
            bar.addWidget(button)
        sec.add_layout(bar)
        self._muted(sec, help_text)
        self._fill_btn_tree(hidden)
        self._add_page(page, "buttons", "按钮布局", "按钮", "显示、隐藏、排序")

    def _theme_is_dark(self):
        """主题深浅：按底色亮度判（同 _PillTabBar.set_theme 的写法，别信名字）。"""
        base = QtGui.QColor(self._theme.get("bg") or "#f0f0f0")
        if not base.isValid():
            return False
        return 0.299 * base.red() + 0.587 * base.green() + 0.114 * base.blue() < 140

    def _sync_fold_button(self):
        tree = self.btn_tree
        expanded = any(tree.topLevelItem(i).isExpanded() for i in range(tree.topLevelItemCount()))
        self.btn_fold.setText(tr("全部收起") if expanded else tr("全部展开"))

    def _fold_btn_groups(self):
        tree = self.btn_tree
        if any(tree.topLevelItem(i).isExpanded() for i in range(tree.topLevelItemCount())):
            tree.collapseAll()
        else:
            tree.expandAll()
        self._sync_fold_button()

    def _fill_btn_tree(self, hidden):
        tree = self.btn_tree
        previous = self._selected_btn()
        collapsed = {i for i in range(tree.topLevelItemCount()) if not tree.topLevelItem(i).isExpanded()}
        tree.clear()
        for i, (gkey, glabel) in enumerate(self._btn_groups):
            top = QtWidgets.QTreeWidgetItem(tree, [tr(glabel), ""])
            for key in self._btn_order.get(gkey, []):
                label = tr(self._btn_labels.get(key, key))
                item = QtWidgets.QTreeWidgetItem(top, [label, ""])
                item.setData(0, QtCore.Qt.UserRole, (gkey, key))
                item.setData(0, _ROLE_LOCKED, key in self._btn_locked)
                self._set_btn_state(item, key in hidden and key not in self._btn_locked)
                item.setToolTip(0, label)
                if previous == (gkey, key):
                    tree.setCurrentItem(item)
            tree.setFirstColumnSpanned(i, QtCore.QModelIndex(), True)
            top.setExpanded(i not in collapsed)
        self._sync_fold_button()
        self._update_btn_counts()

    @staticmethod
    def _set_btn_state(item, hidden):
        item.setData(0, _ROLE_HIDDEN, hidden)
        status = tr("始终显示") if item.data(0, _ROLE_LOCKED) else (tr("隐藏") if hidden else tr("显示"))
        item.setText(1, status)
        item.setToolTip(1, status)

    def _update_btn_counts(self):
        total = visible = 0
        for i in range(self.btn_tree.topLevelItemCount()):
            top = self.btn_tree.topLevelItem(i)
            count = top.childCount()
            shown = sum(not top.child(j).data(0, _ROLE_HIDDEN) for j in range(count))
            top.setText(1, f"{shown} / {count}")
            total += count
            visible += shown
        self.btn_summary.setText(trp("已显示 {0} / {1} 个按钮", visible, total))
        self.btn_tree.viewport().update()

    def _selected_btn(self):
        it = self.btn_tree.currentItem()
        if it is None:
            return None, None
        data = it.data(0, QtCore.Qt.UserRole)
        return data if data else (None, None)

    def _toggle_btn_visible(self):
        _, key = self._selected_btn()
        if not key or key in self._btn_locked:
            return
        hidden = [k for k in dict.fromkeys(self._cfg.get("buttons_hidden") or []) if k not in self._btn_locked]
        if key in hidden:
            hidden.remove(key)
        else:
            hidden.append(key)
        self._set_btn_state(self.btn_tree.currentItem(), key in hidden)
        self._update_btn_counts()
        self._live({"buttons_hidden": hidden})

    def _move_btn(self, delta):
        gkey, key = self._selected_btn()
        if not gkey or not key:
            return
        order = list(self._btn_order.get(gkey) or [])
        if key not in order:
            return
        i = order.index(key)
        j = i + delta
        if not (0 <= j < len(order)):
            return
        order[i], order[j] = order[j], order[i]
        self._btn_order[gkey] = order
        tree = self.btn_tree
        group = tree.currentItem().parent()
        item = group.takeChild(i)
        group.insertChild(j, item)
        tree.setCurrentItem(item)
        tree.scrollToItem(item)
        self._save_btn_preferences()

    def _save_btn_preferences(self, reset=False):
        # 重排和恢复默认只处理当前界面支持的按钮。
        from ui.qt_main.buttons import merge_into_config
        old_hidden = self._cfg.get("buttons_hidden") or []
        active_hidden = set() if reset else (set(old_hidden) & self._btn_labels.keys()) - self._btn_locked
        hidden, order = merge_into_config(old_hidden, self._cfg.get("button_order"),
                                          active_hidden, self._btn_order)
        self._live({"buttons_hidden": hidden, "button_order": order})

    def _reset_btns(self):
        default = getattr(self, "_btn_default", {})
        self._btn_order = {g: list(default.get(g) or []) for g, _ in self._btn_groups} \
            if isinstance(default, dict) else {}
        self._fill_btn_tree(set())
        self._save_btn_preferences(reset=True)

    def _build_alerts_tab(self):
        page, lay = self._page()
        sec = self._add_section(lay, "消息通知")
        self.toast_switch = self._switch(
            sec, "右下角显示通知", "关闭后仍可在消息中心查看。", "toast_on", True)
        self.msg_outside_switch = self._switch(
            sec, "点击外部收起消息中心", "也可以按 Esc 或再次点击铃铛。", "msg_click_outside_close")

        sec = self._add_section(lay, "后台任务")
        self.silent_switch = self._switch(
            sec, "静默执行任务", "隐藏进度和结果窗口，完成后发送系统通知。", "silent_background")

        sec = self._add_section(lay, "关闭窗口时")
        self.close_cards = OptionCards(
            [("tray", "最小化到托盘", "后台继续运行"),
             ("exit", "直接退出程序", "结束整个程序"),
             ("ask", "每次问我", "每次选择关闭方式")],
            str(self._cfg.get("close_action", "ask") or "ask"), self._theme)
        self.close_cards.valueChanged.connect(lambda v: self._live({"close_action": v}))
        sec.add(self.close_cards)
        self._add_page(page, "alerts", "消息与后台", "消息", "通知、托盘、退出")

    # ================= 取值（保持旧接口，测试与 _apply_settings 都靠它） =================
    def values(self):
        # 兼容历史配置，编辑其他选项时沿用已保存的特效偏好。
        level = fx.normalize(self._cfg.get("fx_level"))
        d = fx.derived(level)
        hidden = list(self._cfg.get("buttons_hidden") or [])
        order = dict(self._cfg.get("button_order") or {})
        return {
            "theme": self.theme_seg.value() if hasattr(self, "theme_seg") else self._cfg.get("theme", "light"),
            "theme_accent": self.accent_picker.value(),
            "fx_level": level,
            "ui_gpu": self.gpu_seg.value(),
            "splash": d["splash"],
            "float_edge_fx": d["float_edge_fx"],
            "start_btn_feel": (self.feel_seg.value() if hasattr(self, "feel_seg")
                               else str(self._cfg.get("start_btn_feel", "standard") or "standard")),
            "language": self.lang_seg.value() if hasattr(self, "lang_seg") else i18n.language(),
            "dry_run": bool(getattr(self._parent_win, "dry_run", self._cfg.get("dry_run", True))),
            "overwrite": bool(getattr(self._parent_win, "overwrite_mods", self._cfg.get("overwrite", False))),
            "extra_conflict": str(getattr(self._parent_win, "extra_conflict",
                                          self._cfg.get("extra_conflict", "overwrite"))),
            "confirm_migrate": self.confirm_switch.isChecked() if hasattr(self, "confirm_switch") else True,
            "start_countdown": self.countdown_slider.value() if hasattr(self, "countdown_slider") else 5,
            "rename_migrated_mods": self.rename_switch.isChecked() if hasattr(self, "rename_switch") else False,
            "rename_marker": self.marker_seg.value() if hasattr(self, "marker_seg") else "★",
            "silent_background": self.silent_switch.isChecked() if hasattr(self, "silent_switch") else False,
            "net_float_on": self.float_switch.isChecked(),
            "net_float_size": int(self.float_size_seg.value()) if hasattr(self, "float_size_seg") else 56,
            "net_float_dock": self.float_dock_switch.isChecked() if hasattr(self, "float_dock_switch") else True,
            "net_float_shadow": self.float_shadow_switch.isChecked() if hasattr(self, "float_shadow_switch") else True,
            "msg_click_outside_close": self.msg_outside_switch.isChecked()
            if hasattr(self, "msg_outside_switch") else False,
            "blank_exit_edit": self.blank_exit_switch.isChecked() if hasattr(self, "blank_exit_switch") else True,
            "scroll_speed": self.scroll_stepper.value() if hasattr(self, "scroll_stepper") else 3,
            "online_tags": self.tags_switch.isChecked() if hasattr(self, "tags_switch") else False,
            "rollback_parts": [k for k in self._ROLLBACK_ORDER
                               if hasattr(self, "_rollback_switches") and
                               self._rollback_switches[k].isChecked()] or ["mods"],
            "sfx_on": self.sfx_switch.isChecked() if hasattr(self, "sfx_switch") else False,
            "sfx_hover": self._sfx_hover,
            "sfx_press": self._sfx_press,
            "toast_on": self.toast_switch.isChecked() if hasattr(self, "toast_switch") else True,
            "close_action": self.close_cards.value() if hasattr(self, "close_cards") else "ask",
            "card_matching": self.match_switch.isChecked(),
            "buttons_hidden": hidden,
            "button_order": order,
            "history_limit": self.history_slider.value() if hasattr(self, "history_slider")
            else history_store.get_limit(),
        }

    def _values_full(self):
        return self.values()

    # ================= 语言 / 配置 / 链接 =================
    def _change_language(self, lang):
        if lang not in (i18n.ZH, i18n.EN) or lang == i18n.language():
            return
        from utils.config import save_raw_config

        self._stop_scrolling()
        self._page_slide.cancel()
        i18n.set_language_qt(lang)
        i18n.install_qt()
        self.lang_seg.setValue(lang)
        self._cfg["language"] = lang
        config = getattr(self._parent_win, "config", None)
        if isinstance(config, dict):
            config["language"] = lang
        # 仅合并语言，避免用打开设置时的快照覆盖外部修改和未保存的输入。
        saved = save_raw_config({"language": lang})
        self._refresh_language()
        refresh = getattr(self._parent_win, "_refresh_language", None)
        if callable(refresh):
            refresh()
        if not saved:
            self._toast(tr("语言已切换，但设置未能保存。下次启动可能恢复原语言。"), "warn")

    def _refresh_language(self):
        for setter, sources in self._text_bindings:
            setter(*map(tr, sources))
        self.theme_seg.setLabels([tr("浅色").capitalize(), tr("深色").capitalize()])
        self.close_cards.retranslate()
        self.scroll_stepper.retranslate()
        picker = self.accent_picker
        picker.reset.setText(tr("恢复默认"))
        picker.custom.setAccessibleName(tr("选择主题色"))
        picker.custom.setToolTip(tr("选择主题色"))
        picker.custom.setText(picker.value().upper() or tr("自定义…"))
        self._sync_bg_name()
        self._refresh_marker_preview()
        self._update_extra_status()
        self._update_rollback_count()
        self._update_tag_cache_label()
        self._update_cf_status()
        self._refresh_button_texts()
        # 保留当前搜索命中、展开状态和滚动位置。下一次输入时按新语言匹配。
        self._index_sections()
        self._update_context()
        for layer in self.findChildren(_SectionCache):
            layer.pix = None
        self.update()

    def _refresh_button_texts(self):
        tree = self.btn_tree
        tree.setHeaderLabels([tr("按钮"), tr("状态")])
        tree._rows.clear()
        for i, (_, group) in enumerate(self._btn_groups):
            top = tree.topLevelItem(i)
            top.setText(0, tr(group))
            for j in range(top.childCount()):
                item = top.child(j)
                _, key = item.data(0, QtCore.Qt.UserRole)
                text = tr(self._btn_labels.get(key, key))
                item.setText(0, text)
                item.setToolTip(0, text)
                self._set_btn_state(item, item.data(0, _ROLE_HIDDEN))
        self._sync_fold_button()
        self._update_btn_counts()

    def open_link(self, url):
        """打开外部链接：成功给提示，失败要说出来。"""
        try:
            webbrowser.open(url)
        except Exception as error:
            QtWidgets.QMessageBox.warning(self, tr("打开失败"),
                                          trp("无法打开链接：{0}", error))
            return
        toast = getattr(self._parent_win, "toast", None)
        if callable(toast):
            toast(trp("🔗 已打开链接：{0}", url), "info")

    def open_config_file(self):
        """打开配置文件所在位置。"""
        import os
        import subprocess
        try:
            from utils.config import CONFIG_FILE
            path = Path(CONFIG_FILE)
            if not path.exists():
                win = self._parent_win
                fn = getattr(win, "save_config", None)
                if callable(fn):
                    fn()
            if sys.platform == "win32" and path.exists():
                subprocess.Popen(["explorer", "/select,", str(path)])
            elif sys.platform == "win32":
                os.startfile(str(path.parent))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path.parent)])
            else:
                subprocess.Popen(["xdg-open", str(path.parent)])
            win = self._parent_win
            if hasattr(win, "toast"):
                win.toast(trp("📝 已打开配置文件：{0}", path), "ok")
        except Exception as error:
            win = self._parent_win
            if hasattr(win, "log"):
                win.log(trp("❌ 打开配置文件失败：{0}", error), "ERROR")
            if hasattr(win, "toast"):
                win.toast(tr("❌ 打开配置文件失败，详见日志"), "error")

    # ---- CurseForge Key / 缓存条数 / 试听（沿用原实现） ----
    def _update_tag_cache_label(self):
        try:
            from core import mod_search
            n = mod_search.tag_cache_size()
            where = mod_search.TAG_CACHE_FILE
        except Exception:
            n, where = 0, ""
        self.tag_cache_label.setText(trp("分类缓存 {0} 条", n))
        self.tag_cache_label.setToolTip(str(where))

    def _update_cf_status(self):
        self.cf_status_label.setToolTip(trp("密钥和中转配置单独保存在 {0}。", secrets.where_text()))
        if self._cf_testing:
            note, value = tr("正在测试…"), ""
        else:
            try:
                note, value = secrets.connection_status()
            except Exception as error:
                note, value = secrets.redact_exc(error), ""
        self.cf_status_label.set_status(note, value, self._theme)

    def _open_cf_secret_file(self):
        try:
            path = secrets.SECRET_FILE.absolute()
            if not path.is_file():
                self._toast(tr("尚无密钥文件，请先保存个人 Key 或自定义中转。"), "warn")
                return
            if QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(path))):
                return
        except (OSError, RuntimeError, ValueError):
            pass
        self._toast(tr("无法打开密钥文件，请检查文件权限和 JSON 的默认打开方式。"), "warn")

    def _toast(self, text, level="info"):
        win = self._parent_win
        if hasattr(win, "toast"):
            win.toast(text, level)

    def _cf_log(self, text, level="INFO"):
        win = self._parent_win
        if hasattr(win, "log"):
            win.log(text, level)

    def _save_cf_key(self):
        """把输入框里的 key 存进密钥文件（不进主配置、不进日志）。"""
        raw = self.cf_key_edit.text()
        if not secrets.clean(raw):
            self._toast(tr("ℹ️ 输入框是空的：没有保存任何东西（要删掉已保存的 Key 请点「清除」）。"),
                           "warn")
            return
        if secrets.set_key(raw):
            self.cf_key_edit.clear()
            self._cf_log(trp("🔑 CurseForge API Key 已保存：{0}（指纹 {1}）",
                             secrets.mask(), secrets.fingerprint()), "INFO")
            self._toast(tr("🔑 CurseForge API Key 已保存"), "ok")
        else:
            self._cf_log(trp("❌ CurseForge API Key 保存失败：写不了 {0}",
                             secrets.where_text()), "ERROR")
            self._toast(tr("无法修改密钥文件。请检查 JSON 格式和写入权限，原文件已保留。"), "warn")
        self._update_cf_status()

    def _clear_cf_key(self):
        self.cf_key_edit.clear()
        if secrets.clear_key():
            msg = tr("🗑 已清除本机保存的 CurseForge API Key。")
            self._cf_log(msg, "INFO")
            self._toast(msg, "ok")
        else:
            self._toast(tr("无法修改密钥文件。请检查 JSON 格式和写入权限，原文件已保留。"), "warn")
        self._update_cf_status()

    def _test_cf_key(self):
        """后台线程测一次最小请求，别卡住设置窗。"""
        if self._cf_testing:
            return
        pending = secrets.clean(self.cf_key_edit.text())
        if not pending and (self.cf_proxy_url.text().strip() or self.cf_proxy_token.text().strip()):
            self._toast(tr("请先保存中转设置，再测试当前连接。"), "warn")
            return
        self._cf_testing_proxy = not pending and bool(secrets.active_proxy()[2])
        if not pending and not self._cf_testing_proxy and not secrets.has_key():
            self._toast(tr("ℹ️ 先在输入框里粘一个 Key，或者先「保存」一个再测。"), "warn")
            return
        self._toast(tr("🌐 正在测试 CurseForge 中转…") if self._cf_testing_proxy else
                       tr("🌐 正在测试 CurseForge API Key…（首次联网可能要几秒）"), "info")
        self._cf_testing = True
        self.cf_test_btn.setEnabled(False)
        self._update_cf_status()

        def run():
            try:
                from core.mod_search import test_curseforge_key
                ok, note = test_curseforge_key(pending or None)
            except Exception as error:
                ok, note = False, secrets.redact_exc(error, pending)
            try:
                self._cf_test_done.emit(bool(ok), str(note))
            except RuntimeError:              # 设置窗已经关了
                pass

        threading.Thread(target=run, daemon=True).start()

    @QtCore.Slot(bool, str)
    def _on_cf_test_done(self, ok, note):
        self._cf_testing = False
        self.cf_test_btn.setEnabled(True)
        if self._cf_testing_proxy:
            self._cf_log(note, "INFO" if ok else "ERROR")
            self._toast(tr("✅ CurseForge 中转可用") if ok else tr("❌ CurseForge 中转不可用，详见日志"),
                           "ok" if ok else "warn")
        else:
            self._cf_log(trp("✅ CurseForge Key 可用：{0}", note) if ok
                         else trp("❌ CurseForge Key 不可用：{0}", note),
                         "INFO" if ok else "ERROR")
            self._toast(tr("✅ CurseForge Key 可用") if ok
                           else tr("❌ CurseForge Key 不可用，详见日志"),
                           "ok" if ok else "warn")
        self._update_cf_status()

    def _test_sfx(self):
        try:
            from utils import sfx
            sfx.设置(True, self._sfx_hover, self._sfx_press)
            sfx.预热()
            if not sfx.可用():
                QtWidgets.QMessageBox.warning(self, tr("音效"), tr("⚠ 音效文件不存在"))
                return
            sfx.play("hover")
            QtCore.QTimer.singleShot(320, lambda: sfx.play("press"))
        except Exception as error:
            QtWidgets.QMessageBox.warning(self, tr("音效"), str(error))

    # ---- 其它 ----
    def _update_extra_status(self):
        text = _format_extra_status(*self._extra_status)
        self.extra_status_label.setText(text)
        self.extra_status_label.setToolTip(text)

    def _extra_status_from_parent(self):
        parent = self._parent_win
        lines, source = [], ""
        try:
            box = getattr(parent, "extra_text", None)
            if box is not None:
                lines = box.toPlainText().splitlines()
            source = str(getattr(parent, "source_path", "") or "")
        except Exception:
            pass
        return _check_extra_files(lines, source)
