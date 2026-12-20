# ui/qt_main/settings.py
"""Qt 设置窗：响应式导航、分组检索与即时设置。

五条契约（和 Tk 一致，别再退回旧做法）：
  · 五个标签页：🎨 外观与启动 / 🚚 迁移与分类 / 🗂 放大查看 / 🔘 界面按钮 / 🚪 后台与退出
  · 每页分区描边卡（SettingsSection），页内独立滚动
  · 分段条 / 开关 / 滑杆 / 步进 / 选择卡全部自绘，不用 QComboBox / QCheckBox / QSpinBox
  · **没有「确定/取消」**：只有一个「✕ 关闭」，任何改动立即写配置并刷新界面
  · 「界面按钮」是设置窗的第 4 页，不是主界面上的独立对话框
"""
import sys
import threading
import time
import webbrowser
from pathlib import Path

_QT_DIR = Path(__file__).resolve().parent.parent.parent / "_qt"
if _QT_DIR.is_dir() and str(_QT_DIR) not in sys.path:
    sys.path.insert(0, str(_QT_DIR))

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

from core.config_schema import normalize_ui_gpu
from utils import i18n  # noqa: E402
from ui.qt_win import fit_window
from ui import qt_gpu
from utils.i18n import tr, trp  # noqa: E402
from utils import history_store  # noqa: E402
from utils import fx  # noqa: E402
from utils import secrets  # noqa: E402
from ui.qt_main import accent, backdrop, look
from ui.qt_main.dialog_style import apply_button_styles, set_button_kind, set_muted_label, theme_for  # noqa: E402
from ui.qt_main.grad_button import GradientButton, tk as _tk  # noqa: E402
from ui.qt_main.smooth import SmoothScrollArea, SmoothTree  # noqa: E402
from ui.qt_main.settings_bg import SettingsBg  # noqa: E402
from ui.qt_frame_anim import FrameAnim, TransitionInput, _frame_ms, draw_slide  # noqa: E402
from ui.qt_button_icons import IconButton  # noqa: E402
from ui.qt_main.switch_row import SwitchRow  # noqa: E402
from ui.qt_main.settings_widgets import (  # noqa: E402
    MutedLabel, OptionCards, SegmentedControl, SettingsSection, SliderRow, StepperRow, make_row)

LINK_MINECRAFT = "https://www.minecraft.net/zh-hans"
LINK_GITHUB = "https://github.com/Dreamtell/Minecraft-Migration-Tool"
LINK_MCMOD = "https://www.mcmod.cn/"
LINK_PCL = "https://pcl.ruanmao.net/"
_LINKS = (
    ("minecraft", "🌐 Minecraft 官网", LINK_MINECRAFT, ("#43a047", "#66bb6a")),
    ("mcmod", "📚 MC百科", LINK_MCMOD, ("#2e7d32", "#43a047")),
    ("pcl", "🚀 PCL 启动器", LINK_PCL, ("#1565c0", "#42a5f5")),
    ("github", "🐙 GitHub 仓库", LINK_GITHUB, ("#455a64", "#78909c")),
)

# 分区配色（ui/mw_common.py 的 _SECTION_STYLE 同值）
SECTION_COLORS = {
    "look": "#8e24aa", "migrate": "#7e57c2", "tags": "#00897b", "extra": "#3949ab",
    "view": "#00838f", "buttons": "#00acc1", "close": "#fb8c00", "links": "#43a047",
}

# 按钮树使用原生选择、焦点和滚动，整行统一绘制，避免两列的背景和缩进断开。
_ROLE_HIDDEN = QtCore.Qt.UserRole + 1
_ROLE_LOCKED = QtCore.Qt.UserRole + 2


class _BtnTree(SmoothTree):
    toggleRequested = QtCore.Signal()
    moveRequested = QtCore.Signal(int)

    def __init__(self):
        super().__init__()
        self.setObjectName("settingsBtnTree")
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
        self.setStyleSheet(
            "QTreeWidget#settingsBtnTree { background: transparent; border: none; padding: 0; outline: 0; }"
            "QTreeWidget#settingsBtnTree::item { height: 36px; padding: 0; border: none; }")
        self.viewport().setAutoFillBackground(False)

    def clear(self):
        self._hover = self._press = None
        self.viewport().unsetCursor()
        super().clear()

    def set_theme(self, theme):
        self.fg = QtGui.QColor(theme.get("fg") or "#26394b")
        self.accent = QtGui.QColor(theme.get("accent_fill") or theme.get("switch_on") or "#307dcc")
        self.dim = QtGui.QColor(self.fg)
        self.dim.setAlpha(160)
        self.soft = QtGui.QColor(self.fg)
        self.soft.setAlpha(17)
        self.highlight = QtGui.QColor(self.accent)
        self.highlight.setAlpha(39)
        self.viewport().update()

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
            self._hover = hover
            self.viewport().setCursor(QtCore.Qt.PointingHandCursor if hover else QtCore.Qt.ArrowCursor)
            self.viewport().update()

    def leaveEvent(self, event):
        self._hover = None
        self.viewport().unsetCursor()
        self.viewport().update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        self._press = None
        if event.button() == QtCore.Qt.LeftButton:
            self._press = self._hit(event.position().toPoint())
            if self._press:
                self.setCurrentItem(self._press[0])
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        pressed, self._press = self._press, None
        if pressed and event.button() == QtCore.Qt.LeftButton:
            if pressed == self._hit(event.position().toPoint()):
                item, action = pressed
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
        if group or current or hover:
            p.setBrush(self.highlight if current or (group and hover) else self.soft)
            p.drawRoundedRect(r, 8, 8)
        font = QtGui.QFont(self.font())
        font.setPointSizeF(9.5)
        font.setBold(group)
        p.setFont(font)
        if group:
            self._chevron(p, QtCore.QPoint(17, r.center().y()), 0 if item.isExpanded() else -90, self.dim)
            p.setPen(self.fg)
            p.drawText(r.adjusted(32, 0, -88, 0), QtCore.Qt.AlignVCenter, item.text(0))
            p.setPen(self.dim)
            p.drawText(r.adjusted(0, 0, -20, 0), QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter, item.text(1))
        else:
            self._draw_button(p, item, r)
        p.restore()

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
            if active:
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(self.highlight)
                p.drawRoundedRect(rect, 7, 7)
            p.setOpacity(1.0 if enabled else .24)
            self._chevron(p, rect.center(), 180 if direction < 0 else 0, self.fg if active else self.dim)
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
    """「默认携带的目录」那行状态（同 Tk 的 _extra_list_status）。"""
    entries = [x.strip() for x in (lines or []) if str(x).strip()]
    source = str(source or "").strip()
    if not entries:
        return tr("当前清单是空的：迁移时只带模组 / config / 存档，别的一律不动。")
    if not source:
        return i18n.trf("清单里 {n} 条；选了源整合包目录后才能显示哪些实际存在。",
                        n=len(entries))
    base = Path(source)
    found, missing = [], []
    for e in entries:
        try:
            ok = (base / e.replace("\\", "/").rstrip("/")).exists()
        except Exception:
            ok = False
        (found if ok else missing).append(e)
    text = i18n.trf("清单里 {n} 条，源目录里找得到 {m} 条", n=len(entries), m=len(found))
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
        sel = th.get("accent_fill") or th.get("card_sel_bar") or th.get("switch_on") or th.get("accent_bg") or "#2f7fd1"
        self._sel = QtGui.QColor(sel)
        c = self._sel
        lum = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue() if c.isValid() else 0
        self._sel_fg = th.get("accent_ink", "#202020" if lum > 170 else "#ffffff")
        if not self._anim.state() == QtCore.QAbstractAnimation.Running:
            self._sel_rect = self._current_pill()
        self.update()

    # ---- 几何 ----
    def _vertical(self):
        return self.shape() == QtWidgets.QTabBar.RoundedWest

    def tabSizeHint(self, index):
        if self._vertical():
            return QtCore.QSize(162, 49)
        return QtCore.QSize(self.fontMetrics().horizontalAdvance(self.tabText(index)) + 26, 44)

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
        """选中块滑过去；第一次/还没露出来就直接摆好（同 Tk 的 select(animate=False)）。"""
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
        if i != self._hover:
            self._hover = i
            self.update()
        super().mouseMoveEvent(e)

    def leaveEvent(self, e):
        if self._hover != -1:
            self._hover = -1
            self.update()
        super().leaveEvent(e)

    # ---- 绘制 ----
    def paintEvent(self, _e):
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
            p.setBrush(self._sel)
            rect = self._sel_rect if self._anim.state() == QtCore.QAbstractAnimation.Running else self._current_pill()
            p.drawRoundedRect(rect, _TAB_RADIUS, _TAB_RADIUS)
        for i in range(self.count()):
            enabled = self.isTabEnabled(i)
            ink = QtGui.QColor(self._sel_fg if i == cur and enabled else self._fg)
            if not enabled:
                ink.setAlpha(95)
            p.setPen(ink)
            r = self._pill_rect(i)
            flags = QtCore.Qt.AlignCenter
            if self._vertical():
                r.adjust(15, 0, -8, 0)
                flags = QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter
            p.drawText(r, flags, self.fontMetrics().elidedText(self.tabText(i), QtCore.Qt.ElideRight, int(r.width())))
        p.end()


class _BackgroundName(MutedLabel):
    """给操作按钮留空间，保留文件扩展名，悬停查看完整名称。"""

    def __init__(self, theme):
        super().__init__("", theme)
        self.setTextFormat(QtCore.Qt.PlainText)
        self.setWordWrap(False)
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)

    def show_name(self, name):
        self.setToolTip(name)
        self.setText(self.fontMetrics().elidedText(name, QtCore.Qt.ElideMiddle, self.width()))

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
        self._surface().update()
        self.anim.start()

    def _surface(self):
        canvas = self.parentWidget()._bg_canvas
        return canvas if qt_gpu.active(canvas) and canvas.isVisible() else self

    def _move(self, offset):
        self.offset = float(offset)
        self._surface().update()

    def cancel(self):
        self.anim.stop()
        if self.pix is not None:
            self._surface().update()
        self.hide()
        self.pix = None

    def paintEvent(self, event):
        dialog = self.parentWidget()
        with QtGui.QPainter(self) as p:
            if self._surface() is not self:
                # 清掉真实页面在 backing store 中的像素，露出下层已合成的快照。
                p.setCompositionMode(QtGui.QPainter.CompositionMode_Source)
                p.fillRect(self.rect(), QtCore.Qt.transparent)
                return
            if dialog._bg_frame_pm is not None:
                p.drawPixmap(-self.pos(), dialog._bg_frame_pm)
            else:
                p.fillRect(self.rect(), dialog.palette().window())
            if self.pix is not None:
                draw_slide(p, self.pix, self.offset)


class SettingsDialog(QtWidgets.QDialog):
    """五页设置窗。改任何一项都立刻经主窗口落地（同 Tk），没有确定/取消。"""

    _cf_test_done = QtCore.Signal(bool, str)
    _ROLLBACK_ORDER = ("mods", "config", "saves", "files", "extras")

    def __init__(self, parent, config=None):
        super().__init__(parent)
        self.setWindowTitle(tr("⚙ 设置"))
        cfg = dict(config if config is not None else getattr(parent, "config", {}) or {})
        self._cfg = cfg
        self._parent_win = parent
        self._theme = theme_for(self, str(cfg.get("theme", "light") or "light"))
        self._building = True                 # 构建期间不要触发「改了就落地」
        self._applying = False                # 防止 _live → 控件回写 → _live 递归
        # 动态背景（星云 + 星空 + 线段吸引）。只负责持有状态，定时器在 show/hide 里起停。
        self._bg = SettingsBg(self._theme, fx.normalize(cfg.get("fx_level")),
                              self.devicePixelRatioF())
        self._bg_last = 0.0
        self._bg_interval = 33
        self._bg_cost_ms = 0.0
        self._bg_frame_pm = None
        self._bg_frame_dirty = True
        self._bg_frame_ready = False
        # 主窗已在用硬件播放视频时，避免每帧星空都带着设置页全部控件重画。
        self._bg_canvas = qt_gpu.attach(self, self._paint_gl_background, "ANIMATION",
                                        allow_auto=backdrop.gpu_video_for(parent))
        if self._bg_canvas is not None:
            fmt = self._bg_canvas.format()
            fmt.setSamples(4)
            self._bg_canvas.setFormat(fmt)
            self._bg_canvas.lower()
            self._bg_canvas.setHidden(self._bg.is_off())
        self._bg_timer = QtCore.QTimer(self)
        self._bg_timer.setTimerType(QtCore.Qt.PreciseTimer)
        self._bg_timer.timeout.connect(self._bg_tick)
        self._move_settled = QtCore.QTimer(self)
        self._move_settled.setSingleShot(True)
        self._move_settled.setInterval(100)
        self._move_settled.timeout.connect(self._bg_start)
        fit_window(self, 660, 460, 960, 720)

        self._search_origin = None
        self._tabs = QtWidgets.QTabWidget()
        self._tabs.setDocumentMode(True)
        self._tabs.setTabBar(_PillTabBar(self._tabs))
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(16, 15, 16, 12)
        root.setSpacing(10)
        header = QtWidgets.QHBoxLayout()
        header.setContentsMargins(6, 0, 6, 0)
        self.heading = QtWidgets.QLabel(tr("设置"))
        font = self.heading.font()
        font.setPointSizeF(18)
        font.setBold(True)
        self.heading.setFont(font)
        header.addWidget(self.heading)
        header.addStretch()
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText(tr("搜索设置") + "    Ctrl+F")
        self.search.setAccessibleName(tr("搜索设置"))
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(276)
        self.search.setMinimumHeight(36)
        self.search_shortcut = QtGui.QShortcut(QtGui.QKeySequence.Find, self)
        self.search_shortcut.activated.connect(self.search.setFocus)
        self.search_shortcut.activated.connect(self.search.selectAll)
        header.addWidget(self.search)
        root.addLayout(header)
        root.addWidget(self._tabs, 1)
        self.empty = QtWidgets.QLabel(tr("没有匹配的设置"))
        self.empty.setAlignment(QtCore.Qt.AlignCenter)
        self.empty.hide()
        root.addWidget(self.empty, 1)
        bar = QtWidgets.QWidget()
        bar_lay = QtWidgets.QHBoxLayout(bar)
        bar_lay.setContentsMargins(6, 0, 6, 0)
        bar_lay.addWidget(MutedLabel(tr("更改自动保存，部分选项重启后生效"), self._theme), 1)
        self.close_btn = IconButton(tr("✕ 关闭"))
        set_button_kind(self.close_btn, "danger")
        self.close_btn.clicked.connect(self.close)
        bar_lay.addWidget(self.close_btn)
        root.addWidget(bar)

        self._build_look_tab()
        self._build_migrate_tab()
        self._build_view_tab()
        self._build_buttons_tab()
        self._build_close_tab()
        self._building = False
        self._sync_button_styles()
        self._tabs.setStyleSheet("QTabWidget::pane { border: none; }")
        self._tab_style()
        self._page_slide = _PageSlide(self)
        self._tabs.currentChanged.connect(self._on_tab_changed)
        self._sections = [
            [(sec, self._search_terms(i, sec)) for sec in self._tabs.widget(i).findChildren(SettingsSection)]
            for i in range(self._tabs.count())
        ]
        self.search.textChanged.connect(self._filter_sections)
        # 回车只处理搜索，不触发打开文件、清除或关闭。
        for button in self.findChildren(QtWidgets.QPushButton):
            button.setAutoDefault(False)
        self._layout_navigation()

    def _layout_navigation(self):
        position = QtWidgets.QTabWidget.West if self.width() >= 900 else QtWidgets.QTabWidget.North
        if self._tabs.tabPosition() != position:
            self._tabs.setTabPosition(position)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if qt_gpu.active(getattr(self, "_bg_canvas", None)):
            self._bg_canvas.setGeometry(self.rect())
        if hasattr(self, "_page_slide"):
            self._page_slide.cancel()
        if hasattr(self, "_tabs"):
            self._layout_navigation()

    def moveEvent(self, event):
        super().moveEvent(event)
        # 让系统直接平移已有画面；连续移动只延后一次恢复，不积压背景帧。
        if self.isVisible() and (self._bg_timer.isActive() or self._move_settled.isActive()):
            if self._bg_timer.isActive():
                self._bg_stop()
            self._move_settled.start()

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key_Escape and self.search.text():
            self.search.clear()
            return
        super().keyPressEvent(event)

    def _search_terms(self, index, section):
        # 只索引静态文案，不包含用户文件、密钥状态和输入内容。
        dynamic = (self.bg_name, self.cf_status_label, self.tag_cache_label,
                   self.marker_preview, self.extra_status_label)
        labels = [self._tabs.tabText(index)]
        labels.extend(w.text() for w in section.findChildren(QtWidgets.QLabel) if w not in dynamic)
        labels.extend(w.text() for w in section.findChildren(QtWidgets.QAbstractButton))
        labels.extend(w.text() + " " + w.description() for w in section.findChildren(SwitchRow))
        labels.extend(str(item[0]) for w in section.findChildren(SegmentedControl) for item in w.items())
        labels.extend(w.accessibleName() for w in section.findChildren(OptionCards))
        return " ".join(labels).casefold()

    def _filter_sections(self, text):
        self._page_slide.cancel()
        # 只检索显示文本，绝不读取密码输入框、配置值或持久化搜索词。
        words = text.casefold().split()
        if words and self._search_origin is None:
            self._search_origin = (self._tabs.currentIndex(), [
                self._tabs.widget(i).verticalScrollBar().value() for i in range(self._tabs.count())])
        hits = []
        for i, sections in enumerate(self._sections):
            for section, haystack in sections:
                match = all(word in haystack for word in words)
                section.setVisible(match)
                if match and i not in hits:
                    hits.append(i)
            page = self._tabs.widget(i)
            page.widget().layout().activate()
            # 滚动范围原本等下一轮事件循环才更新，提前同步以便恢复筛选前的位置。
            QtCore.QCoreApplication.sendEvent(page, QtCore.QEvent(QtCore.QEvent.LayoutRequest))
        current = self._tabs.currentIndex()
        self._tabs.setVisible(bool(hits))
        self.empty.setVisible(not hits)
        for i in range(self._tabs.count()):
            self._tabs.setTabEnabled(i, i in hits)
        if words:
            if hits:
                self._tabs.setCurrentIndex(current if current in hits else hits[0])
            for i in hits:
                self._tabs.widget(i).verticalScrollBar().setValue(0)
        elif self._search_origin is not None:
            index, offsets = self._search_origin
            self._search_origin = None
            self._tabs.setCurrentIndex(index)
            for i, offset in enumerate(offsets):
                self._tabs.widget(i).verticalScrollBar().setValue(offset)

    # ================= 动态背景 =================
    def _bg_refresh_interval(self):
        # 背景绘制昂贵时给前景留时间。只限制装饰帧，低负载时跟随屏幕。
        interval = max(_frame_ms(self), min(50, round(self._bg_cost_ms * 2)))
        if backdrop.video_playing_for(self._parent_win):
            # 两个窗口共享 GUI 线程。硬件只提交纹理，软件分两拍绘制，见 _bg_tick。
            # 只调整星空的节奏，不限制前景滚动和切页。
            return max(8 if qt_gpu.active(self._bg_canvas) else 20, interval)
        return interval

    def _sync_bg_interval(self):
        self._bg_interval = self._bg_refresh_interval()
        if self._bg_timer.interval() != self._bg_interval:
            self._bg_timer.setInterval(self._bg_interval)

    def _bg_start(self):
        """起表。off 档不起；已经在跑就不重起（重起会让 dt 断档、动画顿一下）。"""
        if qt_gpu.active(self._bg_canvas):
            self._bg_canvas.setHidden(self._bg.is_off())
        if not self.isVisible() or self.isMinimized() or self._bg.is_off():
            self._bg_stop()
            return
        if self._move_settled.isActive():
            return
        self._sync_bg_interval()
        if not self._bg_timer.isActive():
            self._bg_last = 0.0
            self._bg_timer.start(self._bg_interval)

    def _bg_stop(self):
        self._move_settled.stop()
        self._bg_timer.stop()
        self._bg_last = 0.0
        self._bg_frame_ready = False

    def _is_scrolling(self):
        """当前页的平滑滚动区（或页内平滑列表/树）是否正在滚轮缓动。"""
        try:
            page = self._tabs.currentWidget()
        except Exception:
            page = None
        if page is not None and getattr(page, "_sw_active", False):
            return True
        if getattr(self, "btn_tree", None) is not None and getattr(self.btn_tree, "_sw_active", False):
            return True
        return False

    def _bg_tick(self):
        """一帧：推进物理并请求重绘。不可见时立刻停表。"""
        if not self.isVisible() or self.isMinimized() or self._bg.is_off():
            self._bg_stop()
            return
        if self._move_settled.isActive():
            return
        # 滚动和切页期间复用上一帧背景，避免整窗重绘挤占前景动画。
        self._sync_bg_interval()
        if self._is_scrolling():
            if self._page_slide.isVisible():
                self._page_slide.cancel()
            self._bg_last = 0.0
            return
        if (self._page_slide.isVisible()
                or self._tabs.tabBar()._anim.state() == QtCore.QAbstractAnimation.Running):
            self._bg_last = 0.0
            return
        if self._bg_frame_ready:
            self._bg_frame_ready = False
            self.update()
            return
        now = time.perf_counter()
        dt = 0.0 if not self._bg_last else min(0.05, now - self._bg_last)
        self._bg_last = now
        self._bg.step(dt, self._bg_mouse(), self.width(), self.height())
        self._bg_frame_dirty = True
        if qt_gpu.active(self._bg_canvas):
            # 只刷新背景纹理，不触发前景文字、分区卡和按钮整窗重绘。
            self._bg_canvas.update()
        elif backdrop.video_playing_for(self._parent_win):
            # 软件回退时先烘星空，下一拍只贴图和画控件，避免两份耗时连起来
            # 超过视频帧间隔。仍只有一个定时器，不排队积压旧帧。
            self._raster_background()
            self._bg_frame_ready = True
        else:
            self.update()

    def _paint_gl_background(self, painter):
        start = time.perf_counter()
        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        self._bg.paint(painter, self.width(), self.height())
        painter.restore()
        # 翻页时冻结星空时间，直接在同一画布合成透明页面，避免读回整窗纹理。
        slide = self._page_slide
        if slide.isVisible() and slide.pix is not None:
            painter.translate(slide.pos())
            painter.setClipRect(slide.rect())
            draw_slide(painter, slide.pix, slide.offset)
        cost = (time.perf_counter() - start) * 1000
        self._bg_cost_ms += .15 * (cost - self._bg_cost_ms)

    def _bg_mouse(self):
        """鼠标位置：设置窗里全是子控件，mouseMoveEvent 收不到，每帧问一次全局坐标。"""
        try:
            pt = self.mapFromGlobal(QtGui.QCursor.pos())
        except Exception:
            return None
        if not self.rect().contains(pt):
            return None
        return QtCore.QPointF(pt)

    def _bg_on_screen(self):
        """拖到另一块屏幕：缩放可能变了，线段的领地半径要按新缩放重算。"""
        try:
            self._bg.set_scale(self.devicePixelRatioF())
        except Exception:
            pass
        self._bg_frame_dirty = True
        self._page_slide.cancel()
        if self.isVisible():
            self._bg_start()

    def changeEvent(self, e):
        super().changeEvent(e)
        # Windows 还原时有时只清除最小化标志，不会再发送 showEvent。
        if e.type() == QtCore.QEvent.WindowStateChange and hasattr(self, "_bg_timer"):
            self._bg_start()

    def showEvent(self, e):
        super().showEvent(e)
        if getattr(self, "_bg", None) is not None:
            self._bg.set_scale(self.devicePixelRatioF())
            self._bg.set_theme(self._theme)
            self._bg_start()
        try:
            wh = self.windowHandle()
            if wh is not None and not getattr(self, "_bg_scr_hooked", False):
                wh.screenChanged.connect(lambda *_: self._bg_on_screen())
                self._bg_scr_hooked = True
        except Exception:
            pass

    def hideEvent(self, e):
        self._page_slide.cancel()
        self._bg_stop()
        if getattr(self, "_bg", None) is not None:
            self._bg.invalidate()          # 下次打开按新尺寸/主题重烘
        self._bg_frame_pm = None
        super().hideEvent(e)

    def closeEvent(self, e):
        self._bg_stop()
        if getattr(self, "_bg", None) is not None:
            self._bg.invalidate()
        self._bg_frame_pm = None
        super().closeEvent(e)

    def _raster_background(self):
        w, h = self.width(), self.height()
        dpr = max(1.0, self.devicePixelRatioF())
        pw, ph = max(1, round(w * dpr)), max(1, round(h * dpr))
        pm = self._bg_frame_pm
        resized = pm is None or pm.width() != pw or pm.height() != ph or pm.devicePixelRatioF() != dpr
        if resized or (self._bg_frame_dirty and not self._is_scrolling()):
            start = time.perf_counter()
            if resized:
                pm = QtGui.QPixmap(pw, ph)
                pm.setDevicePixelRatio(dpr)
            pm.fill(QtGui.QColor(self._theme.get("bg") or "#2e2e2e"))
            with QtGui.QPainter(pm) as bp:
                bp.setRenderHint(QtGui.QPainter.Antialiasing)
                self._bg.paint(bp, w, h)
            self._bg_frame_pm = pm
            self._bg_frame_dirty = False
            cost = (time.perf_counter() - start) * 1000
            self._bg_cost_ms += 0.15 * (cost - self._bg_cost_ms)
        return pm

    def paintEvent(self, e):
        """先画动态背景，再让对话框/子控件照常画 —— 只有页签圆角与卡片缝隙会透出它。"""
        bg = getattr(self, "_bg", None)
        if bg is not None and not bg.is_off() and not qt_gpu.active(self._bg_canvas):
            pm = self._raster_background()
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
        # 主窗口的样式已经覆盖子对话框。重复设置会再次刷新五页控件。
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
                    StepperRow, OptionCards, MutedLabel):
            for w in self.findChildren(cls):
                fn = getattr(w, "set_theme", None)
                if callable(fn):
                    fn(th)
        # make_row 生成的左标签是裸 QLabel，颜色写在自己的样式表里
        fg = th.get("fg") or "#000000"
        for lab in self.findChildren(QtWidgets.QLabel):
            if lab.property("rowLabel"):
                lab.setStyleSheet("color: %s;" % fg)
        # 4) 快捷链接：自绘渐变按钮 + 四角露出的容器底色（吃对话框调色板）
        corner = self.palette().color(QtGui.QPalette.Window).name()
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
                holder.setAutoFillBackground(False)     # 页面透出动态背景，见 _page()
            scroll.viewport().update()
        self.update()

    # ================= 公共小工具 =================
    def _page(self):
        """一页 = 滚动区 + 竖排容器。"""
        scroll = SmoothScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        holder = QtWidgets.QWidget()
        # 透明：页面的底色交给设置窗 paintEvent 画的动态背景，这里不能再盖一层
        holder.setAutoFillBackground(False)
        holder.setObjectName("settingsPage")
        holder.setStyleSheet("QWidget#settingsPage {background: transparent;}")
        scroll.viewport().setAutoFillBackground(False)
        scroll.setStyleSheet("QScrollArea{background:transparent;border:none;}")
        lay = QtWidgets.QVBoxLayout(holder)
        lay.setContentsMargins(12, 4, 10, 8)
        lay.setSpacing(12)
        lay.addStretch(1)
        scroll.setWidget(holder)
        return scroll, lay

    def _add_section(self, lay, key, icon, title):
        sec = SettingsSection(icon, title, SECTION_COLORS.get(key, "#607d8b"), self._theme)
        lay.insertWidget(lay.count() - 1, sec)
        return sec

    def _switch(self, sec, title, desc, key, default=False, spacing=0, after=None):
        sw = SwitchRow(self._theme, tr(title), tr(desc) if desc else "", compact=True,
                       accent="switch_on")
        sw.setChecked(bool(self._cfg.get(key, default)))
        sw.toggled = getattr(sw, "toggled", None)
        sec.add(sw, spacing)
        # SwitchRow 没有 toggled 信号：包一层。after 用于「按完还要顺手刷新别处」的开关
        # （比如改名开关要更新下面的效果预览行，同 Tk 的 _toggle_rename_marker）。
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
        """把一项改动立刻落到主窗口 + 配置（Tk 的「改完即生效」）。"""
        if self._building or self._applying:
            return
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
                    if self.isVisible():
                        self._bg_start()
                    else:
                        self._bg_stop()
                    self.update()
        finally:
            self._applying = False

    # ---------- 主窗口背景图 ----------
    def _sync_bg_row(self):
        from ui.qt_main import backdrop as _backdrop
        # 配置里有就用配置的;没有就问一下 backdrop(图可能是别处/上次装的)
        path = str(self._cfg.get("main_bg_image") or _backdrop.current_path() or "")
        self.bg_name.show_name(Path(path).name if path else tr("未设置（用纯色底）"))
        self.bg_clear_btn.setEnabled(bool(path))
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
            sl.setEnabled(bool(path))
        self.bg_center_btn.setEnabled(bool(path))

    def _on_bg_offset(self, _v=0):
        """滑杆松手才走到这里(SliderRow 同 Tk):写配置 + 立刻挪图,不用重启。"""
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
        path = str(path or "")
        if path and not _backdrop.can_load(path):
            # 文件选择框收图片与视频,但文件损坏、扩展名标错、或者当前 Qt 构建
            # 缺对应格式/多媒体插件时都读不出来。不拦的话配置照写、界面照显示
            # 文件名,主窗口却一点变化都没有,下次启动也还是纯色底 —— 用户只会
            # 觉得「选了没用」。这里直接拒绝,保持原来的背景。
            toast = getattr(self._parent_win, "toast", None)
            if callable(toast):
                if _backdrop.is_video_path(path) and not _backdrop.has_multimedia():
                    toast(tr("当前环境缺少视频解码组件，无法加载动态视频背景"), "warn")
                elif _backdrop.is_video_path(path):
                    toast(tr("这个视频读不出来，换一个试试"), "warn")
                else:
                    toast(tr("这张图读不出来，换一张试试"), "warn")
            return
        self._cfg["main_bg_image"] = path          # 本窗 OK 时会整份写回,这里要同步
        _backdrop.apply_to_all(path)
        self._sync_bg_row()

    def _muted(self, sec, text, spacing=0):
        lab = MutedLabel(text, self._theme)
        sec.add(lab, spacing)
        return lab

    def _tab_style(self):
        th = self._theme
        self._tabs.tabBar().set_theme(th)
        fg = th.get("fg", "#23354a")
        bg = th.get("entry_bg", "#ffffff")
        accent_color = th.get("accent_fill") or th.get("card_sel_bar", "#347cc6")
        edge = QtGui.QColor(fg)
        edge.setAlpha(45)
        self.heading.setStyleSheet("color: %s;" % fg)
        self.empty.setStyleSheet("color: %s;" % fg)
        self.search.setStyleSheet(
            "QLineEdit {color:%s; background:%s; border:1px solid %s; border-radius:10px; padding:0 12px;}"
            "QLineEdit:focus {border-color:%s;}" % (fg, bg, edge.name(QtGui.QColor.HexArgb), accent_color))

    def _on_tab_changed(self, index):
        self._page_slide.cancel()
        if (self._building or index < 0 or not self.isVisible()
                or fx.anim_scale() <= 0 or self._search_origin is not None):
            return
        page = self._tabs.widget(index)
        if page is not None and page.isVisible():
            self._page_slide.play(page)

    # ================= 页 1：外观与启动 =================
    def _build_look_tab(self):
        page, lay = self._page()
        sec = self._add_section(lay, "look", "🎨", tr("主题与语言"))

        self.theme_seg = SegmentedControl(
            [(tr("浅色"), "light"), (tr("深色"), "dark")],
            str(self._cfg.get("theme", "light") or "light"), self._theme)
        self.theme_seg.valueChanged.connect(lambda v: self._live({"theme": v}))
        row, _ = make_row(tr("主题："), self.theme_seg, self._theme)
        sec.add(row)

        self.accent_picker = accent.AccentPicker(self._cfg.get("theme_accent"), self._theme)
        self.accent_picker.changed.connect(lambda color: self._live({"theme_accent": color}))
        row, _ = make_row(tr("主题色："), self.accent_picker, self._theme)
        sec.add(row)

        self.lang_seg = SegmentedControl(
            [(tr("中文"), "zh", "cn"), ("English", "en", "us")],
            i18n.language(), self._theme)
        self.lang_seg.valueChanged.connect(lambda v: self._change_language(v))
        row, _ = make_row(tr("界面语言："), self.lang_seg, self._theme)
        sec.add(row, spacing=6)

        self.gpu_seg = SegmentedControl(
            [(tr("自动"), "auto"), (tr("优先 GPU"), "on"), (tr("关闭").capitalize(), "off")],
            normalize_ui_gpu(self._cfg.get("ui_gpu")), self._theme)
        self.gpu_seg.setAccessibleName(tr("GPU 加速"))
        self.gpu_seg.valueChanged.connect(lambda v: self._live({"ui_gpu": v}))
        row, _ = make_row(tr("GPU 加速"), self.gpu_seg, self._theme)
        sec.add(row, spacing=6)
        self._muted(sec, tr("重启后生效。自动加速地图、视频背景和卡片，优先 GPU 还会加速日志、切换动画和设置窗背景。"))

        sec = self._add_section(lay, "look", "", tr("背景与取景"))
        # 主窗口背景图:键 main_bg_image,和 Tk 侧共用(那边只负责保存时不丢)。
        # 选完立刻换图,不用重启。
        bg_row = QtWidgets.QWidget()
        bgl = QtWidgets.QHBoxLayout(bg_row)
        bgl.setContentsMargins(0, 0, 0, 0)
        bgl.setSpacing(8)
        self.bg_pick_btn = QtWidgets.QPushButton(tr("选择文件…"))
        self.bg_pick_btn.setToolTip(tr("支持 PNG / JPG / GIF / WebP 与 MP4 / WebM / MOV 等动态视频"))
        set_button_kind(self.bg_pick_btn, "neutral")
        self.bg_pick_btn.clicked.connect(self._pick_background)
        self.bg_clear_btn = QtWidgets.QPushButton(tr("清除"))
        set_button_kind(self.bg_clear_btn, "neutral")
        self.bg_clear_btn.clicked.connect(lambda: self._set_background(""))
        self.bg_center_btn = QtWidgets.QPushButton(tr("居中"))
        set_button_kind(self.bg_center_btn, "neutral")
        self.bg_center_btn.clicked.connect(self._center_bg)
        bgl.addWidget(self.bg_pick_btn)
        bgl.addWidget(self.bg_clear_btn)
        bgl.addWidget(self.bg_center_btn)
        self.bg_name = _BackgroundName(self._theme)
        bgl.addWidget(self.bg_name, 1)
        row, _ = make_row(tr("主窗口背景图："), bg_row, self._theme, stretch=True)
        sec.add(row, spacing=6)

        # 取景位置:两个滑杆(-100..100 的百分比)。图是 cover 铺满的,所以「能挪的」
        # 只在图比窗口多出来的那一截上;某一轴刚好等宽时那一轴挪不动,属正常。
        off = self._cfg.get("main_bg_offset") or [0, 0]
        try:
            off_x, off_y = int(off[0]), int(off[1])
        except Exception:
            off_x, off_y = 0, 0
        self.bg_off_x = SliderRow(-100, 100, off_x, self._theme, width_hint=300)
        self.bg_off_x.valueChanged.connect(self._on_bg_offset)
        row, _ = make_row(tr("水平取景："), self.bg_off_x, self._theme, stretch=True)
        sec.add(row, spacing=2)
        self.bg_off_y = SliderRow(-100, 100, off_y, self._theme, width_hint=300)
        self.bg_off_y.valueChanged.connect(self._on_bg_offset)
        row, _ = make_row(tr("垂直取景："), self.bg_off_y, self._theme, stretch=True)
        sec.add(row, spacing=2)
        self._muted(sec, tr("0 = 居中；负值取左/上，正值取右/下（松手生效）"))
        self._sync_bg_row()

        sec = self._add_section(lay, "look", "", tr("启动与音效"))
        self.feel_seg = SegmentedControl(
            [(tr("干脆"), "crisp"), (tr("标准"), "standard"), (tr("沉"), "heavy")],
            str(self._cfg.get("start_btn_feel", "standard") or "standard"), self._theme)
        self.feel_seg.valueChanged.connect(lambda v: self._live({"start_btn_feel": v}))
        row, _ = make_row(tr("开始迁移按钮手感："), self.feel_seg, self._theme)
        sec.add(row)

        # 开始前倒计时：标题行 + 说明 + 整宽滑杆（同 Tk 的三段结构）
        head = QtWidgets.QWidget()
        hl = QtWidgets.QHBoxLayout(head)
        hl.setContentsMargins(0, 0, 0, 0)
        hsl = QtWidgets.QLabel(tr("开始前倒计时"))
        f = hsl.font()
        f.setPointSizeF(9.0)
        hsl.setFont(f)
        hsl.setProperty("rowLabel", True)
        hsl.setStyleSheet("color: %s;" % self._theme["fg"])
        hl.addWidget(hsl)
        hsl.setFixedWidth(124)
        hl.addWidget(MutedLabel(tr("秒（1–10，点开始后再点一下可取消）"), self._theme), 1)
        sec.add(head, spacing=6)
        try:
            cd = max(1, min(10, int(self._cfg.get("start_countdown", 5))))
        except Exception:
            cd = 5
        self.countdown_slider = SliderRow(1, 10, cd, self._theme)
        self.countdown_slider.valueChanged.connect(lambda v: self._live({"start_countdown": v}))
        sec.add(self.countdown_slider)

        # 音效：开关 + 试听同一行
        sfx_row = QtWidgets.QWidget()
        sl = QtWidgets.QHBoxLayout(sfx_row)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(12)
        self.sfx_switch = SwitchRow(self._theme, tr("🔊 按钮音效（悬停 / 按下）"), "",
                                    compact=True, accent="switch_on")
        self.sfx_switch.setChecked(bool(self._cfg.get("sfx_on", False)))
        self.sfx_switch.toggle = self._wrap_toggle(self.sfx_switch, "sfx_on")
        sl.addWidget(self.sfx_switch)
        self.sfx_test_btn = IconButton(tr("▶ 试听"))
        set_button_kind(self.sfx_test_btn, "neutral")
        self.sfx_test_btn.clicked.connect(self._test_sfx)
        sl.addWidget(self.sfx_test_btn)
        sl.addStretch(1)
        sec.add(sfx_row, spacing=6)
        self._sfx_hover = str(self._cfg.get("sfx_hover") or "")
        self._sfx_press = str(self._cfg.get("sfx_press") or "")

        sec = self._add_section(lay, "look", "", tr("网络浮标"))
        try:
            fs = max(40, min(96, int(self._cfg.get("net_float_size", 56))))
        except Exception:
            fs = 56
        self.float_size_seg = SegmentedControl(
            [(tr("小"), "44"), (tr("中"), "56"), (tr("大"), "72")], str(fs), self._theme)
        self.float_size_seg.valueChanged.connect(
            lambda v: self._live({"net_float_size": int(v)}))
        row, _ = make_row(tr("延迟浮标大小："), self.float_size_seg, self._theme)
        sec.add(row, spacing=6)

        self.float_shadow_switch = self._switch(sec, "浮标带阴影", "", "net_float_shadow", True, 6)
        self.float_dock_switch = self._switch(
            sec, "贴边时收纳浮标（只露一条边，鼠标移上去展开）", "", "net_float_dock", True, 6)

        sec = self._add_section(lay, "look", "", tr("编辑与消息"))
        cfg_row = QtWidgets.QWidget()
        cl = QtWidgets.QHBoxLayout(cfg_row)
        cl.setContentsMargins(0, 0, 0, 0)
        self.open_cfg_btn = IconButton(tr("📝 打开配置文件"))
        set_button_kind(self.open_cfg_btn, "neutral")
        self.open_cfg_btn.clicked.connect(self.open_config_file)
        cl.addWidget(self.open_cfg_btn)
        cl.addWidget(MutedLabel(tr("改完要重启程序才生效"), self._theme), 1)

        self.blank_exit_switch = self._switch(
            sec, "点空白处取消清单文本框焦点", "关闭后只能用编辑开关自己关", "blank_exit_edit", True, 10)
        self.msg_outside_switch = self._switch(
            sec, "点消息中心以外就收回", "关闭后只有 ✕ / Esc / 再点铃铛能收",
            "msg_click_outside_close", False, 10)
        self.toast_switch = self._switch(
            sec, "显示消息提示（右下角弹出的小卡片）", "", "toast_on", True, 6)

        links = self._add_section(lay, "links", "🔗", tr("配置文件与链接"))
        links.add(cfg_row)
        link_row = QtWidgets.QWidget()
        ll = QtWidgets.QGridLayout(link_row)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(8)                       # Tk: pack(side="left", padx=(0, 8))
        self.link_buttons = {}
        # Tk 这四颗是 create_gradient_button(colors=..., width=150, height=28,
        # 微软雅黑 9 粗体)；原来用原生 QPushButton 吃全局 QSS，深灰底白字，和 Tk
        # 的彩色渐变完全不是一路（用户反馈「快捷链接的按钮很奇怪」）。
        # 圆角外露的是**对话框调色板**的窗口底色（深色系统下是 #1e1e1e，不是主题
        # bg 的 #2e2e2e），不显式给 corner bg 四角会露出方块。
        角落底色 = self.palette().color(QtGui.QPalette.Window).name()
        for index, (key, label, url, colors) in enumerate(_LINKS):
            btn = GradientButton(tr(label), theme=self._theme, height=28,
                                 width=int(round(_tk(150))),   # Tk 的 150 是物理像素
                                 font_pt=9.0, bold=True, colors=colors)
            btn.set_corner_bg(角落底色)
            btn.setToolTip(url)
            btn.clicked.connect(lambda _=False, u=url: self.open_link(u))
            ll.addWidget(btn, index // 2, index % 2)
            self.link_buttons[key] = btn
        ll.setColumnStretch(2, 1)
        links.add(link_row)
        links.add(MutedLabel(LINK_GITHUB + tr(
            "\nMC百科：中文模组资料库　·　PCL：整合包启动器　·　欢迎反馈问题或提交建议。"),
            self._theme))
        self._tabs.addTab(page, tr("🎨 外观与启动"))

    # ================= 页 2：迁移与分类 =================
    def _build_migrate_tab(self):
        page, lay = self._page()
        sec = self._add_section(lay, "migrate", "🏷️", tr("迁移行为"))

        self.rename_switch = self._switch(
            sec, "复制过去的模组加标记前缀（方便在目标 mods 里一眼认出）", "",
            "rename_migrated_mods", False, after=self._refresh_marker_preview)
        self.marker_seg = SegmentedControl(
            [(m, m) for m in ("★", "☆", "▶", "◆", "●", "✦", "✚", "【新】", "NEW_")],
            str(self._cfg.get("rename_marker", "★") or "★"), self._theme, height=28, min_seg_w=44)
        self.marker_seg.valueChanged.connect(self._on_marker_changed)
        row, _ = make_row(tr("标记："), self.marker_seg, self._theme)
        sec.add(row, spacing=6)
        self.marker_preview = MutedLabel("", self._theme)
        sec.add(self.marker_preview)
        self._refresh_marker_preview()

        sec = self._add_section(lay, "migrate", "", tr("回滚范围"))
        sec.add(MutedLabel(tr("回滚时默认还原："), self._theme))
        rollback_items = (("mods", tr("模组（mods/）")), ("config", tr("配置（config/）")),
                          ("saves", tr("存档（saves/）")), ("files", tr("根目录文件（options.txt 等）")),
                          ("extras", tr("「其它文件」清单里的条目")))
        saved = self._cfg.get("rollback_parts")
        saved = set(saved) if isinstance(saved, (list, tuple)) and saved else {k for k, _ in rollback_items}
        if not saved:
            saved = {"mods"}
        self._rollback_switches = {}
        for key, text in rollback_items:
            sw = SwitchRow(self._theme, text, "", compact=True, accent="switch_on")
            sw.setChecked(key in saved)
            sw.toggle = self._wrap_rollback_toggle(sw, key)
            sec.add(sw)
            self._rollback_switches[key] = sw
        sec.add(MutedLabel(tr("注：回滚对话框里勾「记住我的选择」会用那一次的选择覆盖这里。"),
                           self._theme), spacing=2)

        sec = self._add_section(lay, "migrate", "", tr("迁移确认与历史"))
        self.confirm_switch = self._switch(
            sec, "正式迁移前再确认一次", "", "confirm_migrate", True, 8)
        sec.add(MutedLabel(tr("迁移历史保留份数（1–15，超出后删除最旧记录）"), self._theme), spacing=8)
        try:
            hl_val = int(history_store.get_limit())
        except Exception:
            hl_val = 10
        self.history_slider = SliderRow(history_store.MIN_LIMIT, history_store.MAX_LIMIT,
                                        hl_val, self._theme)
        self.history_slider.valueChanged.connect(lambda v: self._live({"history_limit": v}))
        sec.add(self.history_slider)

        sec = self._add_section(lay, "migrate", "", tr("列表滚动"))
        step_head = QtWidgets.QWidget()
        shl = QtWidgets.QHBoxLayout(step_head)
        shl.setContentsMargins(0, 0, 0, 0)
        shl.addWidget(MutedLabel(tr("平滑滚动速度（1 最慢，5 最快，3 为默认值）"), self._theme), 1)
        sec.add(step_head, spacing=8)
        self.scroll_stepper = StepperRow(1, 5, self._scroll_speed_value(), self._theme)
        self.scroll_stepper.valueChanged.connect(lambda v: self._live({"scroll_speed": v}))
        sec.add(self.scroll_stepper)

        # ---- 模组分类标签 ----
        tags = self._add_section(lay, "tags", "🌐", tr("模组分类标签"))
        self.tags_switch = self._switch(
            tags, "联网获取真实分类（Modrinth；默认关闭）", "", "online_tags", False)
        tags.add(MutedLabel(tr(
            "关闭时按关键词推测（标注“推测”的就是它）。开启后扫描会在后台联网查询，结果缓存到本地；"
            "断网或匹配不到时自动沿用推测结果。"), self._theme), spacing=2)
        self.tag_cache_label = MutedLabel("", self._theme)
        tags.add(self.tag_cache_label)
        self._update_tag_cache_label()

        tags.add(MutedLabel(tr("CurseForge API Key（可选）"), self._theme), spacing=8)
        key_row = QtWidgets.QWidget()
        kl = QtWidgets.QHBoxLayout(key_row)
        kl.setContentsMargins(0, 0, 0, 0)
        self.cf_key_edit = QtWidgets.QLineEdit()
        self.cf_key_edit.setEchoMode(QtWidgets.QLineEdit.Password)
        kl.addWidget(self.cf_key_edit, 1)
        self.cf_save_btn = QtWidgets.QPushButton(tr("保存"))
        self.cf_test_btn = QtWidgets.QPushButton(tr("测试"))
        self.cf_clear_btn = QtWidgets.QPushButton(tr("清除"))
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
        self.cf_status_label = MutedLabel("", self._theme)
        tags.add(self.cf_status_label)
        self._cf_testing = False
        self._cf_test_done.connect(self._on_cf_test_done)
        self._update_cf_status()
        tags.add(MutedLabel(trp(
            "填写个人 Key 可使用自己的配额。Key 单独保存在 {0}，不会写入主配置或日志。"
            "状态栏仅显示末 4 位和指纹。", secrets.where_text()), self._theme), spacing=4)

        # ---- 默认携带的目录 ----
        extra = self._add_section(lay, "extra", "📦", tr("默认携带的目录"))
        extra.add(MutedLabel(tr(
            "迁移只带「其它文件」清单里列出的东西（还有模组 / config / 存档这三个清单）。"
            "清单是唯一依据：不在这里的一律不动。常用目录在「其它文件」页用「＋ 常用目录」加。"),
            self._theme))
        self.extra_status_label = MutedLabel(self._extra_status_from_parent(), self._theme)
        extra.add(self.extra_status_label)
        self._tabs.addTab(page, tr("🚚 迁移与分类"))

    def _scroll_speed_value(self):
        try:
            v = int(self._cfg.get("scroll_speed", 3))
        except Exception:
            v = 3
        return max(1, min(5, v))

    def _on_marker_changed(self, v):
        """换标记符号：立刻生效，并刷新下面的效果预览（同 Tk 的 _set_rename_marker）。"""
        self._live({"rename_marker": v})
        self._refresh_marker_preview()

    def _refresh_marker_preview(self):
        on = self.rename_switch.isChecked() if hasattr(self, "rename_switch") else False
        marker = self.marker_seg.value() if hasattr(self, "marker_seg") else "★"
        state = tr("已开启") if on else tr("未开启")
        # 关着的时候也把符号画出来 —— 同 Tk：「方便先挑」
        self.marker_preview.setText(
            trp("效果（{0}）：{1} create-1.20.1-6.0.9.jar", state, marker))

    def _wrap_rollback_toggle(self, sw, key):
        orig = sw.toggle

        def toggle():
            if not sw.isEnabled():
                return
            if sw.isChecked() and sum(1 for s in self._rollback_switches.values() if s.isChecked()) <= 1:
                return                      # 至少留一项
            orig()
            picked = [k for k, s in self._rollback_switches.items() if s.isChecked()]
            self._live({"rollback_parts": picked or ["mods"]})
        return toggle

    # ================= 页 3：放大查看 =================
    def _build_view_tab(self):
        page, lay = self._page()
        sec = self._add_section(lay, "view", "🗂", tr("放大查看窗口"))

        self.pyside_switch = SwitchRow(
            self._theme, tr("启用 PySide6 窗口"),
            tr("关掉 = 纯 Tk 模式：主进程不再加载 Qt（重启后生效）"),
            compact=True, accent="switch_on")
        self.pyside_switch.setChecked(bool(self._cfg.get("qt_enabled", True)))
        self.pyside_switch.toggle = self._wrap_toggle(self.pyside_switch, "qt_enabled")
        sec.add(self.pyside_switch)
        sec.add(MutedLabel(self._pyside_state_text(), self._theme))

        sec = self._add_section(lay, "view", "", tr("主界面引擎"))
        sec.add(MutedLabel(tr("主界面用哪个实现（重启后生效）："), self._theme))
        self.backend_seg = SegmentedControl(
            [(tr("PySide6 主界面(当前)"), "qt"), (tr("经典 Tk 主界面"), "tk")],
            str(self._cfg.get("main_window_backend", "qt") or "qt"), self._theme, min_seg_w=140)
        self.backend_seg.valueChanged.connect(lambda v: self._live({"main_window_backend": v}))
        sec.add(self.backend_seg)
        sec.add(MutedLabel(tr("※ 切换主界面实现在下次启动后生效"), self._theme))

        # 两个列表窗口固定用 Qt 卡片视图（Tk 版同文案）
        sec.add(MutedLabel(tr("放大查看：固定使用 Qt 卡片视图"), self._theme), spacing=8)
        sec.add(MutedLabel(tr("差异扫描：固定使用 Qt 卡片视图"), self._theme))
        sec.add(MutedLabel(tr(
            "两个列表窗口优先使用 Qt 卡片视图，不提供表格 / 卡片切换；PySide6 不可用时才退回经典窗口。"),
            self._theme))
        self._tabs.addTab(page, tr("🗂 放大查看"))

    def _pyside_state_text(self):
        """PySide6 可用性（不能 import ui.mw_qt：那个模块顶层 import tkinter，Qt 进程里不能碰）。"""
        import importlib.util
        ok = importlib.util.find_spec("PySide6") is not None
        state = tr("可用") if ok else tr("不可用")
        why = "" if ok else tr("装好 PySide6 后可切到 Qt 版窗口：pip install PySide6")
        return i18n.trf("PySide6 当前{state}。{why}", state=state, why=why).rstrip()

    # ================= 页 4：界面按钮 =================
    def _build_buttons_tab(self):
        page, lay = self._page()
        sec = self._add_section(lay, "buttons", "🧩", tr("界面按钮"))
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
        self.btn_tree.setAccessibleName(tr("界面按钮"))
        self.btn_tree.setAccessibleDescription(tr("开关控制显示，箭头调整组内顺序。也可以按空格切换，Alt + ↑ / ↓ 移动。"))
        self.btn_tree.set_theme(self._theme)
        self.btn_tree.toggleRequested.connect(self._toggle_btn_visible)
        self.btn_tree.moveRequested.connect(self._move_btn)
        sec.add(self.btn_tree)
        lay.setStretch(0, 1)
        lay.setStretch(1, 0)
        sec.body.setStretch(0, 1)

        bar = QtWidgets.QHBoxLayout()
        self.btn_summary = MutedLabel("", self._theme)
        self.btn_summary.setWordWrap(False)
        bar.addWidget(self.btn_summary)
        bar.addStretch()
        self.btn_fold = QtWidgets.QPushButton()
        self.btn_fold.clicked.connect(self._fold_btn_groups)
        self.btn_tree.itemExpanded.connect(self._sync_fold_button)
        self.btn_tree.itemCollapsed.connect(self._sync_fold_button)
        reset = QtWidgets.QPushButton(tr("恢复默认"))
        reset.clicked.connect(self._reset_btns)
        for button in (self.btn_fold, reset):
            set_button_kind(button, "neutral")
            bar.addWidget(button)
        sec.add_layout(bar)
        sec.add(MutedLabel(self.btn_tree.accessibleDescription(), self._theme))
        self._fill_btn_tree(hidden)
        self._tabs.addTab(page, tr("🔘 界面按钮"))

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
            top = QtWidgets.QTreeWidgetItem(tree, [glabel, ""])
            for key in self._btn_order.get(gkey, []):
                label = self._btn_labels.get(key, key)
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
        # 配置与 Tk 共用，重排和恢复默认只处理当前界面支持的按钮。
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

    # ================= 页 5：后台与退出 =================
    def _build_close_tab(self):
        page, lay = self._page()
        sec = self._add_section(lay, "close", "🚪", tr("关闭与后台"))
        sec.add(MutedLabel(tr("关闭窗口时："), self._theme))
        self.close_cards = OptionCards(
            [("tray", tr("最小化到托盘"), tr("后台继续运行")),
             ("exit", tr("直接退出程序"), tr("结束整个程序")),
             ("ask", tr("每次问我"), tr("关闭时弹一次询问"))],
            str(self._cfg.get("close_action", "ask") or "ask"), self._theme)
        self.close_cards.valueChanged.connect(lambda v: self._live({"close_action": v}))
        sec.add(self.close_cards)
        self.silent_switch = self._switch(
            sec, "静默执行任务", "", "silent_background", False, 8)
        sec.add(MutedLabel(tr("不弹出进度和结果窗口。即使主窗口在前台，任务结束时也会发送系统通知。"), self._theme))
        self._tabs.addTab(page, tr("🚪 后台与退出"))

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
            "net_float_on": bool(getattr(self._parent_win, "config", {}).get("net_float_on", False)),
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
            "main_window_backend": self.backend_seg.value() if hasattr(self, "backend_seg") else "qt",
            "qt_enabled": self.pyside_switch.isChecked() if hasattr(self, "pyside_switch") else True,
            "buttons_hidden": hidden,
            "button_order": order,
            "history_limit": self.history_slider.value() if hasattr(self, "history_slider")
            else history_store.get_limit(),
        }

    def _values_full(self):
        return self.values()

    # ================= 语言 / 配置 / 链接（业务逻辑沿用原实现） =================
    def _change_language(self, lang):
        if lang == i18n.language():
            return
        name = tr("中文") if lang == "zh" else "English"
        box = QtWidgets.QMessageBox(self)
        box.setIcon(QtWidgets.QMessageBox.Question)
        box.setWindowTitle(tr("切换界面语言"))
        box.setText(trp("改成「{0}」后需要重启程序才会生效。现在重启吗？", name))
        restart = box.addButton(tr("现在重启"), QtWidgets.QMessageBox.AcceptRole)
        later = box.addButton(tr("稍后再说"), QtWidgets.QMessageBox.RejectRole)
        box.setDefaultButton(later)
        box.exec()
        if box.clickedButton() is not restart:
            # 还原分段条,什么都不写
            if hasattr(self, "lang_seg"):
                self.lang_seg.setValue(i18n.language())
            return
        try:
            # 只写 language 这一个键。原先写的是 `dict(self._cfg)` 整份回写，
            # 而 _cfg 是设置窗打开时从主窗口 config（启动时的磁盘快照）拷来的
            # 副本 —— 用户在程序运行期间手改过的配置会被整份盖回去，
            # 正是主窗口 save_config 已经修掉的那个坑。
            self._cfg["language"] = lang
            from utils.config import save_raw_config
            save_raw_config({"language": lang})
        except Exception:
            pass
        # 同 Tk：记下目标语言、写进配置，**界面保持原样**（当场翻会看到"哗"地变色），
        # 提示一句再重启。没有重启入口时别谎称"正在重启"。
        if self._restart_callable() is None:
            self._restart_app()
            return
        toast = getattr(self._parent_win, "toast", None)
        if callable(toast):
            toast(trp("🌐 界面语言已改成「{0}」，正在重启…", name), "ok")
        QtCore.QTimer.singleShot(650, self._restart_app)

    def _restart_callable(self):
        win = self._parent_win
        for name in ("_restart_for_language", "restart_app", "_restart"):
            fn = getattr(win, name, None)
            if callable(fn):
                return fn
        return None

    def _restart_app(self):
        fn = self._restart_callable()
        if fn is not None:
            try:
                fn()
                return
            except Exception:
                pass
        QtWidgets.QMessageBox.information(
            self, tr("设置"), tr("请关闭程序后重新打开，新设置才会生效。"))

    def open_link(self, url):
        """打开外部链接（同 Tk 的 PagesMixin.open_link）：成功给提示，失败要说出来。"""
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
        """打开配置文件所在位置(同 Tk 的 open_config_file)。"""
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
        self.tag_cache_label.setText(trp("本地分类缓存：{0} 条（{1}）", n, where))

    def _update_cf_status(self):
        try:
            text = secrets.status_text()
        except Exception as error:
            text = str(error)
        self.cf_status_label.setText(text)

    def _cf_toast(self, text, level="info"):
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
            self._cf_toast(tr("ℹ️ 输入框是空的：没有保存任何东西（要删掉已保存的 Key 请点「清除」）。"),
                           "warn")
            return
        if secrets.set_key(raw):
            self.cf_key_edit.clear()
            self._cf_log(trp("🔑 CurseForge API Key 已保存：{0}（指纹 {1}）",
                             secrets.mask(), secrets.fingerprint()), "INFO")
            self._cf_toast(tr("🔑 CurseForge API Key 已保存"), "ok")
        else:
            self._cf_log(trp("❌ CurseForge API Key 保存失败：写不了 {0}",
                             secrets.where_text()), "ERROR")
            self._cf_toast(tr("❌ CurseForge API Key 保存失败，详见日志"), "warn")
        self._update_cf_status()

    def _clear_cf_key(self):
        self.cf_key_edit.clear()
        if secrets.clear_key():
            msg = tr("🗑 已删除本机保存的 CurseForge API Key（联网搜索仍走 Modrinth）。")
            self._cf_log(msg, "INFO")
            self._cf_toast(msg, "ok")
        self._update_cf_status()

    def _test_cf_key(self):
        """后台线程测一次最小请求，别卡住设置窗。"""
        if self._cf_testing:
            return
        pending = secrets.clean(self.cf_key_edit.text())
        if not pending and not secrets.has_key():
            self._cf_toast(tr("ℹ️ 先在输入框里粘一个 Key，或者先「保存」一个再测。"), "warn")
            return
        self._cf_toast(tr("🌐 正在测试 CurseForge API Key…（首次联网可能要几秒）"), "info")
        self._cf_testing = True
        self.cf_test_btn.setEnabled(False)
        self.cf_status_label.setText(tr("正在测试…"))

        def run():
            try:
                from core.mod_search import test_curseforge_key
                ok, note = test_curseforge_key(pending or None)
            except Exception as error:
                ok, note = False, secrets.redact_exc(error)
            try:
                self._cf_test_done.emit(bool(ok), str(note))
            except RuntimeError:              # 设置窗已经关了
                pass

        threading.Thread(target=run, daemon=True).start()

    @QtCore.Slot(bool, str)
    def _on_cf_test_done(self, ok, note):
        self._cf_testing = False
        self.cf_test_btn.setEnabled(True)
        self._cf_log(trp("✅ CurseForge Key 可用：{0}", note) if ok
                     else trp("❌ CurseForge Key 不可用：{0}", note),
                     "INFO" if ok else "ERROR")
        self._cf_toast(tr("✅ CurseForge Key 可用") if ok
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
        return extra_status_text(lines, source)
