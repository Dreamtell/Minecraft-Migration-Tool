# ui/qt_main/window.py
"""Qt主窗口顶层框架:布局组装、配置管理、主题切换(完整版:含三清单页+迁移执行)。"""
import sys
import os
import threading
import time
from pathlib import Path

# 确保 _qt 在路径里
_QT_DIR = Path(__file__).resolve().parent.parent.parent / "_qt"
if _QT_DIR.is_dir() and str(_QT_DIR) not in sys.path:
    sys.path.insert(0, str(_QT_DIR))

try:
    from PySide6 import QtWidgets, QtCore, QtGui
except ImportError as e:
    raise ImportError(
        "Qt主界面需要 PySide6。请运行: pip install \"PySide6==6.11.2\" --target _qt"
    ) from e

from utils.config import load_raw_config, save_raw_config, CONFIG_FILE
from core import config_schema
from utils.theme import LIGHT_THEME, DARK_THEME
from ui.qt_main.pack_warning import palette as palette_warn
from ui.qt_main import accent, look, theme_transition
from ui.qt_main.theme_transition import _LiveThemeCover  # 保留现有探针的导入路径
from ui.qt_main import fonts
from ui.qt_main.grad_button import GradientButton, HoloGradientButton, RadarGradientButton, tk
from ui.qt_data_colors import DataHighlighter, DataLabel
from ui.qt_main.log_tools import LogToolButton
from ui.qt_main.rounded_edit import RoundedLineEdit
from ui.qt_big_view import SmoothTextEdit
from ui.qt_frame_anim import FrameAnim, FrameTimer
from ui.migration_notice import migration_notice
from ui.qt_palette import apply_palette
from ui.qt_scenery import Scenery
from ui.qt_main.switch_row import SwitchRow
from ui.qt_main.settings_widgets import SegmentedControl, _c, _mix, _fg_on
from ui.qt_main.main_tabs import MainTabs, _Bar as _TabBarTypes
from ui.qt_main.bottom_bar import BottomBar, platform_status
from ui.qt_main.list_progress import ListProgress
from ui.qt_main.smooth import SmoothScrollArea
from ui.qt_main.log_motion import LogMotion
from ui.qt_big_view import _SmoothWheel
from utils import i18n
from utils import fx
from ui.qt_win import SCREEN_MARGIN, fit_window
from utils.i18n import tr, trp

# 迁移前自检弹窗换成自绘卡片(ui/qt_main/precheck.py)。migration.py 不归本文件改，
# 所以在这里替换模块属性：调用点仍然是 `from ui.qt_main.migration import show_precheck`，
# 现有测试 mock.patch("ui.qt_main.migration.show_precheck") 照样能拦住。
from ui.qt_main import migration as _migration_mod          # noqa: E402
from ui.qt_main import precheck as _precheck_mod            # noqa: E402
_migration_mod.show_precheck = _precheck_mod.show_precheck


def _btn_row_gap():
    """按钮排的横向间隔:Tk 每颗按钮 pack(padx=5),相邻两颗之间就是 10 个物理像素
    (WrapRow/_place_row 摆的时候也是 `x += 宽 + 2*padx`)。
    ⚠ 不能做成模块级常量:`tk()` 取屏幕缩放,导入时 QApplication 可能还没建。
    ⚠ 必须取整：QLayout.setSpacing 只收 int，150%/175% 下 tk(10)=6.67/5.71 会被
    直接截断成 6/5，比 Tk 的 10 物理像素窄一截（GradientButton 的 setFixedHeight
    也是 int(round(...)) 落地的）。
    """
    return int(round(tk(10)))


class _MainContent(QtWidgets.QWidget):
    """整页可滚动时，按折行后的最小高度分配空间，日志仍可收缩。"""

    def heightForWidth(self, width):
        return max(self.minimumSizeHint().height(), self.layout().minimumHeightForWidth(width))


class _ListButtonStrip(QtWidgets.QScrollArea):
    """按钮按原尺寸排成一行，只有实际宽度不够时才为横向滚动条留位置。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        self.setWidgetResizable(True)
        self.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        host = QtWidgets.QWidget()
        self.row = QtWidgets.QHBoxLayout(host)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(_btn_row_gap())
        self.setWidget(host)
        host.setAutoFillBackground(False)
        self.viewport().setAutoFillBackground(False)
        self.horizontalScrollBar().setSingleStep(24)
        self.horizontalScrollBar().setStyleSheet("""
            QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px 0; }
            QScrollBar::handle:horizontal { background: rgba(112, 137, 164, 150); min-width: 32px;
                                           border-radius: 3px; }
            QScrollBar::handle:horizontal:hover { background: palette(highlight); }
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
            QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }
        """)

    def page_width(self):
        margins = self.parentWidget().layout().contentsMargins()
        return self.row.minimumSize().width() + margins.left() + margins.right()

    def minimumSizeHint(self):
        return QtCore.QSize(0, max(self.row.minimumSize().height(), int(round(tk(30)))))

    def sizeHint(self):
        return self.minimumSizeHint()

    def heightForWidth(self, width):
        """横条单独占一行，不能挤掉按钮。"""
        height = self.minimumSizeHint().height()
        if width < self.row.minimumSize().width():
            height += self.horizontalScrollBar().sizeHint().height()
        return height

    def hasHeightForWidth(self):
        return True

    def wheelEvent(self, event):
        bar = self.horizontalScrollBar()
        if not bar.maximum():
            event.ignore()
            return
        pixels = event.pixelDelta()
        if pixels.isNull():
            # 交给 Qt 处理滚轮步长、高分辨率角度累积和滚动边界。
            bar.event(event)
            return
        before = bar.value()
        bar.setValue(before - (pixels.x() or pixels.y()))
        event.setAccepted(bar.value() != before)


class ListEdit(_SmoothWheel, QtWidgets.QTextEdit):
    """清单文本框:拖进文件/文件夹时不插入文字,而是交给 on_files(paths) 处理。

    HANDOFF 里记的「Qt 窗口一拖就崩」是 Tk+Qt 同进程时的病(OLE 回调绕过 Tk 的
    after 泵);这里是纯 Qt 进程,走 Qt 自己的拖放没有那个问题。
    """

    def __init__(self, on_files=None, parent=None):
        super().__init__(parent)
        self._on_files = on_files
        self.setAcceptRichText(False)
        self.setAcceptDrops(True)
        # 逐步撤销(对齐 Tk 版 mw_lists._setup_custom_undo):Qt 原生撤销会把连续输入/删除
        # 合并成一块,删了三行只能一次全还原。这里每次内容变化记一份快照,Ctrl+Z 逐个恢复,
        # 恢复时保住滚动位置和光标(不然撤销后视图"置顶")。上限 200 步。
        self.setUndoRedoEnabled(False)
        self._undo_stack = []
        self._redo_stack = []
        self._last = ""
        self._restoring = False
        self.textChanged.connect(self._snapshot)
        look.attach_edit_border(self)

    def wheel_px(self) -> float:
        try:
            return max(16.0, float(self.fontMetrics().lineSpacing())) * 3.0
        except Exception:
            return 48.0

    UNDO_LIMIT = 200

    def _snapshot(self):
        if self._restoring:
            return
        cur = self.toPlainText()
        if cur != self._last:
            self._undo_stack.append(self._last)
            if len(self._undo_stack) > self.UNDO_LIMIT:
                self._undo_stack.pop(0)
            self._last = cur
            self._redo_stack.clear()

    def reset_undo(self):
        """载入配置后调:把当前内容当起点,不让"空 → 载入的清单"成为第一步撤销。"""
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._last = self.toPlainText()

    def _restore(self, text):
        """撤销/重做:换内容 + 把光标和滚动位置放回去。

        和 `_blur_list_texts` 同一条坑:setPlainText 会把视图归 0、setTextCursor 会
        把视图滚到光标处,两次都会发 valueChanged。进度条对"往回退"是瞬时吸附,
        先画 0、再画回到原比例 —— 撤销一下清单下面的条就闪一下。所以整段挡住信号,
        最后只让进度条按**最终**值同步一次(内容变短时最终比例本来就该变)。
        """
        bar = self.verticalScrollBar()
        hbar = self.horizontalScrollBar()
        pos, caret = bar.value(), self.textCursor().position()
        # 三条信号都要挡:两条滚动条(setPlainText 归 0 / setTextCursor 跳光标都会发值),
        # 还有文本框自己的 textChanged —— ListProgress 也挂在它上面,setPlainText 会先
        # 发一次「内容空了」,进度条据此把显示比例按到 0
        guards = (QtCore.QSignalBlocker(bar), QtCore.QSignalBlocker(hbar),
                  QtCore.QSignalBlocker(self))
        self._restoring = True
        try:
            self.setPlainText(text)
            self._last = text
            cur = self.textCursor()
            cur.setPosition(min(caret, len(text)))
            self.setTextCursor(cur)
            bar.setValue(min(pos, bar.maximum()))
        finally:
            self._restoring = False
            del guards                       # 解除屏蔽后进度条按最终值算一次
        bar.valueChanged.emit(bar.value())   # 通知一次:比例该变就变,但不经过"归 0"

    def undo(self):
        if not self._undo_stack:
            return
        self._redo_stack.append(self.toPlainText())
        self._restore(self._undo_stack.pop())

    def redo(self):
        if not self._redo_stack:
            return
        self._undo_stack.append(self.toPlainText())
        self._restore(self._redo_stack.pop())

    def keyPressEvent(self, e):
        if e.matches(QtGui.QKeySequence.Undo):
            self.undo()
            e.accept()
            return
        if e.matches(QtGui.QKeySequence.Redo) or (
                e.key() == QtCore.Qt.Key_Y and e.modifiers() == QtCore.Qt.ControlModifier):
            self.redo()
            e.accept()
            return
        super().keyPressEvent(e)

    def contextMenuEvent(self, e):
        # 右键菜单里的「撤销/重做」接到自己的栈上(原生撤销已关,否则那两项永远是灰的)
        menu = self.createStandardContextMenu()
        for act in menu.actions():
            name = act.objectName()
            if name == "edit-undo":
                act.setEnabled(bool(self._undo_stack))
                act.triggered.connect(self.undo)
            elif name == "edit-redo":
                act.setEnabled(bool(self._redo_stack))
                act.triggered.connect(self.redo)
        menu.exec(e.globalPos())
        menu.deleteLater()

    def _paths(self, mime):
        if not mime.hasUrls():
            return []
        return [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]

    def dragEnterEvent(self, e):
        if self._on_files and self._paths(e.mimeData()):
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dragMoveEvent(self, e):
        if self._on_files and self._paths(e.mimeData()):
            e.acceptProposedAction()
        else:
            super().dragMoveEvent(e)

    def dropEvent(self, e):
        paths = self._paths(e.mimeData()) if self._on_files else []
        if paths:
            e.acceptProposedAction()
            try:
                self._on_files(paths)
            except Exception:
                pass
        else:
            super().dropEvent(e)

    def insertFromMimeData(self, source):
        # 粘贴文件(资源管理器 Ctrl+C → 这里 Ctrl+V)和拖放走同一条路
        paths = self._paths(source) if self._on_files else []
        if paths:
            self._on_files(paths)
            return
        super().insertFromMimeData(source)


class LogEdit(_SmoothWheel, QtWidgets.QTextEdit):
    """执行日志框:双击某一行时把那一行的块(QTextBlock)交给 on_double_click。"""

    def __init__(self, on_double_click=None, parent=None, *, follow_tail_on_resize=False):
        super().__init__(parent)
        self._follow_tail_on_resize = follow_tail_on_resize
        self._on_dbl = on_double_click
        self.paint_toggles = None
        self.motion_allowed = None
        self.arrivals = {}  # FrameAnim → 已按最终颜色、行高写入文档的文本块
        self.motion = LogMotion(self)
        self.selectionChanged.connect(self.finish_arrivals)
        self._target_height = None
        look.attach_edit_border(self)

    def resizeEvent(self, event):
        # 布局一轮可能多次改视口高度。Qt 在 resizeEvent 里才更新滚动范围，
        # 中间一帧的最大值不能让日志误以为用户正在回看。
        # 历史档案也使用此控件，首次打开时滚动范围尚为零，应从第一行开始阅读。
        bar = self.verticalScrollBar()
        follow = (self._follow_tail_on_resize and bar.maximum() - bar.value() <= 2 and not bar.isSliderDown()
                  and not self.textCursor().hasSelection())
        super().resizeEvent(event)
        if follow:
            bar.setValue(bar.maximum())

    def set_target_height(self, height):
        if self._target_height != height:
            self._target_height = height
            self.setMaximumHeight(height)
            self.resize(self.width(), height)
            self.updateGeometry()

    def sizeHint(self):
        # 目标高度是首选值。空间紧张时允许日志和总览一起缩到编辑器的自然下限。
        size = super().sizeHint()
        if self._target_height is not None:
            size.setHeight(self._target_height)
        return size

    def finish_arrivals(self):
        self.motion.stop()
        if self.arrivals:
            self.arrivals.clear()
            self.viewport().update()

    def update_arrival(self, anim):
        block = self.arrivals.get(anim)
        if block is None or not block.isValid():
            return
        if self.motion.canvas is not None and self.motion.refresh():
            return
        # 固定行高、字体回退和分数缩放都可能让字形越过段落边界。
        # 上下各多刷新一行，覆盖上浮距离和错误行底色。
        rect = self.document().documentLayout().blockBoundingRect(block).toAlignedRect()
        pad = self.fontMetrics().lineSpacing()
        self.viewport().update(0, rect.y() - self.verticalScrollBar().value() - pad,
                               self.viewport().width(), rect.height() + 2 * pad)

    def _paint_arrivals(self, event):
        # 选择、折叠计数等临时高亮优先，交还原生绘制。
        if self.extraSelections() or self.textCursor().hasSelection():
            self.finish_arrivals()
            return False
        progress = {block.blockNumber(): anim.currentValue()
                    for anim, block in self.arrivals.items() if block.isValid()}
        # 用 Qt 原有的排版绘制脏区（含两侧可能跨行的字形），不修改文档和滚动位置。
        first = self.cursorForPosition(event.rect().topLeft()).blockNumber()
        last = self.cursorForPosition(event.rect().bottomLeft()).blockNumber()
        if not any(first - 1 <= i <= last + 1 for i in progress):
            return False
        block = self.document().findBlockByNumber(max(0, first - 1))
        offset = QtCore.QPointF(-self.horizontalScrollBar().value(), -self.verticalScrollBar().value())
        dpr = self.devicePixelRatioF()
        distance = self.fontMetrics().lineSpacing() * .35
        painter = QtGui.QPainter(self.viewport())
        try:
            while block.isValid() and block.blockNumber() <= last + 1:
                t = progress.get(block.blockNumber(), 1.0)
                if t > 0:
                    remaining = (1 - t) ** 2  # OutQuad
                    painter.setOpacity(min(1.0, (1 - remaining) / .9))
                    dy = round(distance * remaining * dpr) / dpr
                    block.layout().draw(painter, offset + QtCore.QPointF(0, dy))
                block = block.next()
        finally:
            painter.end()
        return True

    def paintEvent(self, event):
        if self.motion.paint_event():
            return
        if not self.arrivals or not self._paint_arrivals(event):
            super().paintEvent(event)
        if self.paint_toggles:
            self.paint_toggles()

    def tick_scroll(self, now=None):
        running = super().tick_scroll(now)
        if running and self.motion.canvas is not None:
            self.motion.refresh()
        return running

    def _sw_stop(self):
        super()._sw_stop()
        self.motion.stop()

    def scrollContentsBy(self, dx, dy):
        # QTextEdit 的位置来自滚动条。运动时避免 viewport.scroll 同时搬动浮动按钮和画布。
        if getattr(self, "motion", None) is not None and self.motion.active():
            self.motion.refresh()
        else:
            super().scrollContentsBy(dx, dy)

    def wheel_px(self) -> float:
        try:
            return max(16.0, float(self.fontMetrics().lineSpacing())) * 3.0
        except Exception:
            return 48.0

    def _dispatch_double_click(self, point):
        """Dispatch viewport double-clicks to the log locator."""
        if self._on_dbl is None:
            return False
        try:
            block = self.cursorForPosition(point).block()
            self._on_dbl(block)
            return True
        except Exception:
            return False

    def event(self, event):
        # QTest (and some platform styles) deliver the double-click to the
        # scroll-area widget itself instead of its viewport child.
        if event.type() == QtCore.QEvent.MouseButtonDblClick and \
                event.button() == QtCore.Qt.LeftButton:
            point = self.viewport().mapFrom(self, event.position().toPoint())
            if self._dispatch_double_click(point):
                event.accept()
                return True
        return super().event(event)

    def viewportEvent(self, event):
        # QTextEdit receives mouse events through its viewport child.  Handling
        # this here keeps QTest and real clicks on the same path.
        if event.type() in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick,
                            QtCore.QEvent.Hide, QtCore.QEvent.Resize, QtCore.QEvent.PaletteChange,
                            QtCore.QEvent.StyleChange, QtCore.QEvent.FontChange,
                            QtCore.QEvent.DevicePixelRatioChange) and getattr(self, "motion", None) is not None:
            self.motion.stop()
        if event.type() == QtCore.QEvent.MouseButtonDblClick and \
                event.button() == QtCore.Qt.LeftButton and \
                self._dispatch_double_click(event.position().toPoint()):
            event.accept()
            return True
        return super().viewportEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton and \
                self._dispatch_double_click(event.position().toPoint()):
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


def _log_bg(theme):
    """日志视口的底色(浮动按钮圆角外露出的那一圈要和它一致,同 Tk 的 backdrop=text)。"""
    th = theme or {}
    return th.get("log_bg") or th.get("text_bg") or th.get("bg") or "#ffffff"


class LogJumpButton(GradientButton):
    """执行日志右下角的「↓ 回到底部」浮动按钮(对齐 Tk ui/live_log.LiveLogView.button)。

    Tk 是 place(in_=text, relx=1.0, rely=1.0, x=-10, y=-10, anchor="se"):贴在**视口**
    右下角、各留 10 物理像素,浮在文字上面、不挤占布局。这里挂在 QTextEdit 的
    viewport 上(不是 QTextEdit 本身)—— 视口不含它自带的滚动条,位置才和 Tk 对得上。

    配色照抄 Tk create_log_button(primary=True):渐变 #2688d7 → #2466b4、高 32、9 号粗体;
    宽度也按 Tk create_gradient_button 的规则按文字量(GradientButton 用的同一套)。

    显不显示、显示哪种文案由主窗口决定(见 QtMainWindow._refresh_log_jump),
    这里只管「怎么画、贴在哪」。
    """

    GAP = 10                      # Tk: x=-10, y=-10(物理像素)

    def __init__(self, viewport, theme, on_click, on_resize=None):
        super().__init__(tr("↓ 回到底部"), theme=theme,
                         colors=("#2688d7", "#2466b4"), height=32, font_pt=9.0,
                         bold=True, parent=viewport)
        self._vp = viewport
        self._on_resize = on_resize
        # 同 Tk 的 takefocus=True:Tab 走得到、空格/回车能触发;鼠标点不给焦点
        self.setFocusPolicy(QtCore.Qt.TabFocus)
        self.set_corner_bg(_log_bg(theme))
        self.clicked.connect(lambda _checked=False: on_click())
        viewport.installEventFilter(self)
        self.hide()

    def set_theme(self, theme):
        super().set_theme(theme)
        self.set_corner_bg(_log_bg(theme))

    def place_at_corner(self):
        """贴住视口右下角(同 Tk 的 relx=1.0 rely=1.0 x=-10 y=-10 anchor=se)。"""
        gap = int(round(tk(self.GAP)))
        vp = self._vp
        self.move(max(0, vp.width() - self.width() - gap),
                  max(0, vp.height() - self.height() - gap))

    def eventFilter(self, obj, e):
        if obj is self._vp and e.type() == QtCore.QEvent.Resize:
            self.place_at_corner()
            # 视口变高后原来的位置可能已经露全了:让主窗口重判一次「跟不跟尾」
            if self._on_resize is not None:
                try:
                    self._on_resize()
                except (RuntimeError, AttributeError):     # 主窗口正在销毁
                    pass
        return super().eventFilter(obj, e)


class EmptyHint(QtWidgets.QLabel):
    """Tk-style in-place hint that disappears as soon as a list has content."""

    def __init__(self, editor, text, theme):
        super().__init__(text, editor.viewport())
        self.editor = editor
        self.setWordWrap(True)
        self.setAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignTop)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self._editor_viewport = editor.viewport()
        self._editor_viewport.installEventFilter(self)
        editor.textChanged.connect(self.refresh)
        self.set_theme(theme)
        self._position()
        self.refresh()

    def set_theme(self, theme):
        self.setStyleSheet("color: %s; background: transparent; font-size: 9pt;" %
                           theme.get("muted_fg", "#888"))

    def _position(self):
        try:
            self.setGeometry(self._editor_viewport.rect().adjusted(10, 8, -10, -8))
        except RuntimeError:
            pass

    def refresh(self):
        self.setVisible(not bool(self.editor.toPlainText().strip()))

    def eventFilter(self, watched, event):
        if watched is self._editor_viewport and event.type() == QtCore.QEvent.Resize:
            self._position()
        return super().eventFilter(watched, event)

# 动作按钮的语义色:渐变按钮的色值、圆角、悬停/禁用规则都在 look.py(取自 Tk 的
# create_gradient_button)。这里只负责把「按钮 key」映射到语义色。
def _action_kind(key):
    """按钮 key → 语义色(ui/qt_main/buttons.py 那套 key)。认不出来返回 None。"""
    if key.startswith("add_"):
        return "add"
    if key.startswith("clear_"):
        return "danger"
    if key.startswith("check_"):
        return "neutral"                 # Tk:检查存在是蓝色(_BTN_NEUTRAL)
    if key.startswith("scan"):
        return "add"
    if "magnify" in key:
        return "neutral"
    if key == "changelog":
        return "add"
    if key in ("browse_source", "browse_target", "copy_target"):
        return "neutral"
    if key in ("log_big", "log_open", "history"):
        return "neutral"
    if key in ("log_clear", "fail_locate"):
        return "danger"
    return None


class _CapsuleSegmented(SegmentedControl):
    """主窗口「同名文件」分段选择:整条是一个胶囊,选中段铺满自己那一半。

    settings_widgets.SegmentedControl 是 Tk 版「浮起药丸」的直译(高亮块四周留
    2px、左侧再缩 2px),在其它文件页看起来像一颗悬空的小胶囊,左边总有一截空档
    (截图里高亮药丸左侧没填满)。这里保留它的滑动缓动、命中判定和 value API,
    只换画法:轨道整块实心,选中段从轨道左(右)边一直铺到中线,外侧两角靠轨道
    裁剪成圆角 —— 就是 Tk 文档里「轨道整块、选中段铺满所属段」的意思。
    """

    def paintEvent(self, _e):
        # 带国旗的语言行(设置窗)仍走原画法;那段图标排布只在那里用得上
        if any(it[2] for it in self._items):
            return super().paintEvent(_e)
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        th = self._theme
        w, h = float(self.width()), float(self.height())
        r = h / 2.0
        bg = _c(th, "entry_bg", "#ffffff")
        edge = _mix(bg, _c(th, "muted_fg", "#9e9e9e"), 0.45)
        capsule = QtGui.QPainterPath()
        capsule.addRoundedRect(QtCore.QRectF(0.5, 0.5, w - 1, h - 1), r, r)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(bg)
        p.drawPath(capsule)

        n = max(1, len(self._items))
        cur = self._index() if self._items else -1
        half = w / n
        # 高亮块是**内缩 2px 的独立药丸**（同 Tk SegmentedControl：块高 = 高-4、
        # 圆角 = 块高/2、左右各缩 2）。所以它两端都是弧线 —— 外侧贴着轨道弧线，
        # 内侧也留 2px 再收成半圆，而不是铺到中线变成直角。
        pad = 2.0
        pill_h = max(2.0, h - 2 * pad)

        def pill(x0, x1):
            r2 = pill_h / 2.0
            rect = QtCore.QRectF(x0 + pad, pad, max(1.0, (x1 - x0) - 2 * pad), pill_h)
            path = QtGui.QPainterPath()
            path.addRoundedRect(rect, r2, r2)
            return path

        accent = self._accent()
        if 0 <= self._hover < n and self._hover != cur:
            p.setBrush(_mix(bg, accent, 0.16))
            p.drawPath(pill(self._hover * half, (self._hover + 1) * half))
        if cur >= 0:
            # _t 是滑动进度（0..n-1，指向当前选中的段）
            t = max(0.0, min(float(n), float(self._t)))
            p.setBrush(accent)
            p.drawPath(pill(t * half, (t + 1) * half))
        # 描边最后画：色块填满到外缘后，胶囊轮廓仍然完整压在它上面
        p.setPen(QtGui.QPen(edge, 1))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawPath(capsule)

        p.setFont(self._font())
        on_fg = _fg_on(accent)
        for i, (label, _v, _icon) in enumerate(self._items):
            p.setPen(QtGui.QColor(on_fg if i == cur else _c(th, "fg", "#222222")))
            p.drawText(QtCore.QRectF(i * half, 0.0, half, h),
                       QtCore.Qt.AlignCenter, label)
        p.end()


# ---------------- 执行日志:行数上限 + 淡入节流(对齐 Tk ui/mw_log.py) ----------------
# 界面上最多保留的块数(= 5000 行 + 末尾那个空块)。日志行是「行」级别的东西,
# 这里的数字只决定看得见多远;完整日志一直在磁盘上。
_LOG_KEEP = 5001
# 超过 _LOG_KEEP 后一次裁掉的行数。Qt 的 maximumBlockCount 是**每插一行裁一行**,
# 在 5000 行档案下单次 3.5ms(不裁只要 0.9ms);迁移时每秒几百行,时间全花在裁剪
# 上,UI 线程会被占满。把硬上限放宽这么多,攒一批再删,摊到每行 0.004ms。
# 详见 _trim_log_head()。
_LOG_TRIM_BATCH = 1024
# 淡入节流:最近 200ms 内超过这么多行就直接显示(同 Tk _fade_log_line)。
_LOG_FADE_BUDGET = 3
_LOG_FADE_WINDOW = 0.2
# 同时最多几个淡入动画;再多就把最早的直接置满 —— 慢机器上不堆积。
_LOG_FADE_MAX_ANIMS = 8


class _完成卡片(_precheck_mod._Card):
    """迁移结束的自绘结果卡(取代原来的原生 QMessageBox)。

    Tk 版跑完其实**不弹任何窗口**(只写日志 + 收在托盘时发系统通知),Qt 这边保留
    一个「结果提醒」,但换成和主界面同款的圆角卡片(复用 ui/qt_main/precheck.py 的
    _Card:同一个头部图标 + 粗标题 + 键值卡 + 渐变药丸),而不是 Windows 原生那个
    「中文正文配英文按钮」的框。

    precheck 的级别表只有 fail / warn / info 三档,而完成态要 ✅ + 成功色,所以
    卡片建好后把头部那颗图标单独换掉(头部第一个 QLabel 就是它,见 _Card._build)。
    """

    def __init__(self, parent, 调色, 行们):
        # 标题借既有的「✅ 迁移完成」译文(去掉 ✅ —— 头部图标本来就是 ✅):
        # 这样不用往 i18n 词表里加新条目也能跟着语言切。
        标题 = tr("✅ 迁移完成").replace("✅", "").strip() or tr("完成")
        super().__init__(parent, 调色, 标题,
                         副标题="文件已经复制到目标实例,可以直接启动游戏。",
                         正文="", 条目=(), 键值行=行们,
                         按钮=[(tr("📂 打开目标文件夹"), True, True),
                               (tr("关闭"), False, False)],
                         宽=560, 图标级别="info")
        # 关窗 / ✕ / Esc = 不打开文件夹
        self._last_value = lambda: False
        成功色 = self.theme.get("ok_fg") or 调色["主"]
        for 标 in self._head.findChildren(QtWidgets.QLabel):
            if 标.text() in ("ℹ️", "✅", "⚠️", "❌"):
                标.setText("✅")
                标.setStyleSheet("color: %s; background: transparent;" % 成功色)
                break


class QtMainWindow(QtWidgets.QMainWindow):
    """Qt版主界面(第一阶段:主流程骨架)。

    职责:
      - 顶层布局组装(路径区 + 清单页 + 底栏 + 日志)
      - 配置读写(继承Tk版的配置键名,无缝切换)
      - 主题管理(LIGHT_THEME/DARK_THEME)
      - 托盘/闪屏的宿主(复用现有组件)

    不含业务逻辑:迁移/扫描/回滚都调用 core/,和Tk版共享同一套实现。
    """

    # 后台扫描线程 → 主线程。Signal(object) 可以传任意 Python 对象(list / None),
    # invokeMethod 的 Q_ARG(object, ...) 在 PySide6 里不行(没有 QMetaType)。
    _scan_done = QtCore.Signal(object)
    _scan_failed = QtCore.Signal(str)
    shutdown_started = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        # 自己带图标(子窗口会继承):不再只依赖 app_qt 那一段设过没设过
        try:
            from ui.qt_main.winstyle import icon_path as _icon_path
            _ico = _icon_path()
            if _ico:
                self.setWindowIcon(QtGui.QIcon(_ico))
        except Exception:
            pass
        # 信号的接收者是 self(主线程的 QObject),所以默认 AutoConnection 会排队到主线程
        self._scan_done.connect(self._show_diff_result)
        self._scan_failed.connect(self._on_scan_failed)

        # 加载配置
        # 老配置没有 fx_level，from_config() 原样返回；有的话按档位派生三个旧键
        self.config = fx.from_config(load_raw_config())

        # 独立预览也要在构建主窗口之前激活语言层。
        lang = self.config.get("language", "zh")
        i18n.set_language_qt(lang)
        i18n.install_qt()
        self._language_bindings = []
        self._language_size_limit = None
        self._bind_language(self.setWindowTitle, "Minecraft 整合包迁移工具 - 增强版 v6")

        # 主题
        theme_name = self.config.get("theme", "light")
        self.theme = accent.palette(DARK_THEME if theme_name == "dark" else LIGHT_THEME,
                                    self.config.get("theme_accent"))
        self._apply_theme()

        # 配置变量(QVariantMap的Qt惯用法;Tk版用StringVar/BooleanVar)
        self.source_path = self.config.get("source", "")
        self.target_path = self.config.get("target", "")
        self.world_name = self.config.get("world", tr("老子的世界"))
        self.dry_run = self.config.get("dry_run", True)
        self.overwrite_mods = self.config.get("overwrite", False)
        self.extra_conflict = self.config.get("extra_conflict", "overwrite")
        if self.extra_conflict not in ("overwrite", "skip"):
            self.extra_conflict = "overwrite"
        # 关闭行为:ask / tray / exit(与 Tk 版同一个配置键)
        self.close_action = self.config.get("close_action", "ask")
        if self.close_action not in ("ask", "tray", "exit"):
            self.close_action = "ask"
        # 托盘由 app.py 注入(attach_tray);独立预览模式下没有托盘
        self._tray = None
        self._notify_cb = None
        self._hidden_in_tray = False
        self._video_log_colors = None  # None 表示无视频，字典只覆盖主窗口对比度不足的分类色
        self._quitting = False
        self._scanning = False

        # 迁移运行时状态
        self._migration_running = False
        # 本轮迁移是不是模拟运行 / 什么时候真正开跑(结果卡片要用)。
        # 默认 True:没真跑过(直接调 _on_migration_finished 的测试/异常路径)一律按
        # 预览处理 —— 不弹结果卡片。
        self._mig_dry_run = True
        self._mig_started_at = None
        self._worker = None
        self._worker_thread = None
        self._progress_dialog = None
        self._diff_view = None        # 持有差异窗口引用,防止被GC
        self._diff_view_token = None
        self._diff_view_paths = None
        # 回滚在「查看历史」窗口里跑;窗口打开期间它会把这个钩子挂上,busy_task_name() 据此拦退出
        self._rollback_busy = None
        # 主界面编辑:清单默认只读,开关打开才能直接改字(与 Tk 同键 edit_enabled / blank_exit_edit)
        self.edit_enabled = bool(self.config.get("edit_enabled", False))
        self.blank_exit_edit = bool(self.config.get("blank_exit_edit", True))
        self._edit_locks = {}              # {"bigview"/"diff": True}:镜像窗口开着时锁住编辑
        self._edit_before_lock = None
        self._press_origin = None
        self._init_sfx()
        # 会话日志(与 Tk mw_log 版的 SessionLog 同一个接口)
        from utils.session_log import SessionLog
        self._session_log = SessionLog(limit=5000)

        # UI构建
        self._build_ui()
        # 首次居中时就计入按钮和文字的实际尺寸，之后调整窗口不重新定位。
        fit_window(self, self.minimumWidth(), self.minimumHeight(), 1000, 1080, self.screen())
        self._theme_surface = theme_transition._RevealSurface(self)

        # 从配置载入清单
        self._load_lists_from_config()
        # 清单默认只读(「主界面编辑」没开);点空白处失焦靠应用级事件过滤器
        self._update_text_states()
        QtWidgets.QApplication.instance().installEventFilter(self)
        self._app_filter_on = True

        # 启动时主动检测一次实例环境(构造函数setText不触发textChanged,
        # 所以从配置载入的源路径不会自动触发检测,这里补一次)
        self._update_world_status()
        # 同理:路径状态图标、config 里文件夹条目补末尾 /(内容载入后的安全时机)
        self._validate_paths()
        self._mark_config_folders()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # 快照尺寸已失效，立即露出按新尺寸排版的实时界面。
        theme_transition.cancel(self)
        if hasattr(self, "log_text"):
            self._resize_log_area()
            self._update_log_hint()
        # 宽高约束随宽度变化，resize 后要重算（合并自后面那份重复定义：
        # 以前类里定义了两次 resizeEvent，后一份把上面这几行整个盖掉了）
        self._schedule_constraints_recalc()

    def _apply_theme(self):
        """应用主题:全局样式表(look.build_qss)+ 标题栏深浅色。"""
        app = QtWidgets.QApplication.instance()
        # 这里只同步更新已有控件，不创建窗口。暂停仅监听 Show 的全局动效过滤器，
        # 避免整棵控件树的 PaletteChange / StyleChange 都回调 Python。
        motion = getattr(app, "_interaction_motion", None)
        if motion is not None:
            app.removeEventFilter(motion)
        try:
            apply_palette(app, self.theme)
            self.setStyleSheet(look.build_qss(self.theme))
        except Exception as e:
            print(f"[Qt主窗口] 应用主题失败: {e}")
        finally:
            if motion is not None:
                app.installEventFilter(motion)
        if self.isVisible():
            self._style_titlebar()
        for sec in self.findChildren(look.SectionFrame):
            sec.set_theme(self.theme)
        for scene in self.findChildren(Scenery):
            scene.set_theme(self.theme)
        # 自绘渐变按钮的圆角底色/禁用面色都取自创建时的主题,换主题要一起刷新
        for _gb in self.findChildren(GradientButton):
            _gb.set_theme(self.theme)
        if hasattr(self, "_log_big_count"):
            self._log_big_count.set_theme(self.theme)
        if hasattr(self, "log_status_label"):
            self.log_status_label.set_theme(self.theme)
            self.log_status_label.setStyleSheet(f"color: {self.theme['fail_fg']};")
        # 清单滚动进度条的轨道/渐变取自主题，换主题要一起刷新
        for _lp in self.findChildren(ListProgress):
            _lp.set_theme(self.theme)
        # 自绘圆角输入框：底色/描边色取自构造时的主题，换主题要跟着刷（同上面几类）
        for _re in self.findChildren(RoundedLineEdit):
            _re.set_theme(self.theme)
        if getattr(self, "warning_banner", None) is not None:
            self.warning_banner.set_theme(self.theme)

    def _style_titlebar(self):
        """Win11 标题栏跟随主题(同 Tk 的 style_window_hwnd)。窗口还没建好 winId 时静默跳过。"""
        try:
            from ui.qt_main.winstyle import style_window_hwnd
            style_window_hwnd(int(self.winId()), look.is_dark(self.theme))
        except Exception:
            pass

    def showEvent(self, e):
        super().showEvent(e)
        # 退出时摘掉的应用级过滤器,窗口若被叫回来(托盘、二次启动)要装回去,
        # 否则按音和「点空白处让清单失焦」会静默失效。
        self._attach_app_event_filter()
        if not getattr(self, "_titlebar_done", False):
            self._titlebar_done = True          # 第一次显示时 HWND 才稳定;之后切主题再刷
            self._style_titlebar()
            if self.windowHandle() is not None:
                self.windowHandle().screenChanged.connect(self._reset_window_constraints)
        self._schedule_constraints_recalc()

    def _theme_btn_label(self):
        """主题按钮文案:显示“点击会切到哪个主题”。"""
        is_dark = look.is_dark(self.theme)
        return "☀" if is_dark else "🌙"          # 图标即可,提示文字在 tooltip 里(同 Tk)

    def _toggle_theme(self):
        """浅/深主题切换:换 theme → 重套样式表 → 刷新手动上色的控件 → 存配置。

        切换时从鼠标点扩散，圆内是新界面。
        这里先截下旧画面盖一层，再把圆形区域逐步「擦掉」露出新界面；
        任一步失败就直接切，功能不受影响。
        """
        is_dark = look.is_dark(self.theme)
        new_name = "light" if is_dark else "dark"
        self.config["theme"] = new_name
        self._switch_theme(accent.palette(LIGHT_THEME if is_dark else DARK_THEME,
                                         self.config.get("theme_accent")), reveal=True)
        if not self._persist_config({"theme": new_name}):
            return
        self._record_log(trp("主题已切换为: {0}", new_name), "INFO")
        self.toast(tr("🌙 已切换到深色主题") if new_name == "dark" else tr("☀️ 已切换到浅色主题"),
                   "ok", key="theme")

    def _switch_theme(self, theme, reveal=False):
        """顶栏和设置页共用换肤流程。动态背景在同步换肤期间也能显示最新帧。"""
        self._flush_log_fades()
        self.log_text.motion.stop()
        old_shot, cover = theme_transition.capture(self, reveal)
        previous = self.theme
        self.theme = theme
        # 批量套用 QSS 时暂停应用级过滤器，避免为每个控件的样式变化回调 Python。
        suspend_filter = self._app_filter_on
        animating = False
        if suspend_filter:
            self._detach_app_event_filter()
        try:
            if cover:
                cover.present()
            self._apply_theme()
            if cover:
                cover.present()
            self._after_theme_change(previous, cover)
            if cover:
                cover.present()
                cover.hide()
            if reveal:
                animating = self._play_theme_reveal(old_shot, cover)
        finally:
            if suspend_filter:
                self._attach_app_event_filter()
            if cover and not animating:
                theme_transition.dispose(cover)

    def _play_theme_reveal(self, shot, cover=None):
        return theme_transition.play(self, shot, cover)

    def _repaint_list_labels(self):
        """清单页顶上的灰色说明 / 红色警告是手动上的色(不走全局 QSS),切主题要重新上色。"""
        muted = self.theme.get("muted_fg", "#888")
        fail = self.theme.get("fail_fg", "#c62828")
        for lab in self.findChildren(QtWidgets.QLabel):
            role = lab.property("_role")
            if role == "list_hint":
                lab.setStyleSheet(f"color: {muted};")
            elif role == "list_warning":
                lab.setStyleSheet(f"color: {fail}; font-weight: bold;")
            elif role == "log_status":
                lab.setStyleSheet(f"color: {fail};")
        self._repaint_check_legend()

    def _sync_theme_target(self, target):
        update = getattr(target, "set_theme", None)
        if not callable(update):
            return
        try:
            update(self.theme)
        except Exception as exc:
            # 子窗关闭时 C++ 对象可能已销毁，不能中断其余窗口的更新。
            print(f"[Qt] {type(target).__name__}: {exc}", file=sys.stderr)

    def _after_theme_change(self, previous, cover=None):
        """换主题后:刷新那些按状态手动上色、不走全局 QSS 的控件(都是幂等的)。"""
        # 非模态窗口由主窗统一派发，同一轮只更新一次全局调色板。
        for view in list(getattr(self, "_big_views", {}).values()):
            self._sync_theme_target(view)
        for name in ("_diff_view", "_settings_dlg", "_crash_win", "_chunk_win",
                     "_net_float", "_net_chart", "_msg_dock", "_toast_host", "_progress_dialog"):
            target = getattr(self, name, None)
            if target is not None:
                if cover:
                    cover.present()
                self._sync_theme_target(target)
        for name in ("crash_link", "target_crash_link", "tabs", "log_overview",
                     "_log_big_overview", "bottom_bar", "edit_switch", "dry_run_check",
                     "overwrite_check"):
            self._sync_theme_target(getattr(self, name, None))
        for hint in self._empty_hints:
            hint.set_theme(self.theme)
        self._refresh_log_colors(previous)
        if any(previous.get(key) != self.theme.get(key) for key in ("ok_fg", "fail_fg", "warn_fg")):
            self._refresh_check_colors()
        for fn in (self._repaint_world_status, self._refresh_msg_badge,
                   self._repaint_path_status, self._repaint_list_labels,
                   self._repaint_conflict_row):
            try:
                fn()
            except Exception:
                pass
        if hasattr(self, "theme_btn"):
            self.theme_btn.setText(self._theme_btn_label())
            self.theme_btn.set_icon("sun" if look.is_dark(self.theme) else "moon")
        if hasattr(self, "start_btn") and hasattr(self.start_btn, "set_dark"):
            self.start_btn.set_dark(look.is_dark(self.theme))
        bar = getattr(self, "pack_warning_bar", None)
        if bar is not None:
            bar.set_dark(look.is_dark(self.theme))
            self._layout_pack_warning()
        # BottomBar 在 set_theme() 中按上次状态重建状态胶囊和对比度。

    def _open_settings(self):
        """打开非模态设置窗。已打开时只激活现有窗口。"""
        dlg = getattr(self, "_settings_dlg", None)
        if dlg is not None:
            try:
                if dlg.isVisible():
                    dlg.raise_()
                    dlg.activateWindow()
                    return
            except RuntimeError:            # 底层 C++ 对象已经销毁
                self._settings_dlg = None
        try:
            from ui.qt_main.settings import SettingsDialog
        except Exception as e:
            QtWidgets.QMessageBox.critical(
                self, tr("设置"), trp("无法打开设置: {0}", str(e)))
            return
        dlg = SettingsDialog(self, self.config)
        dlg.setModal(False)
        dlg.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)

        def forget_dialog(*_):
            # DeleteOnClose 是异步的，旧窗销毁时用户可能已重新打开设置。
            if self._settings_dlg is dlg:
                self._settings_dlg = None

        dlg.destroyed.connect(forget_dialog)
        self._settings_dlg = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _open_crash_diag(self, instance_dir=None):
        """打开「🩺 崩溃诊断」窗口。

        非模态、单例（同 `_open_settings`）：已经开着就 raise + activate，不重复开。
        instance_dir 给了就带进窗口（源路径卡里的小链接走这条），没给就带上当前源路径。
        """
        path = instance_dir
        if path is not None and not isinstance(path, str):
            path = None                      # 防 clicked(bool) 之类把它当成路径
        if path is None:
            path = str(getattr(self, "source_path", "") or "").strip() or None
        elif not str(path).strip():
            path = None
        try:
            from ui.qt_main import crash_page
        except Exception as error:
            QtWidgets.QMessageBox.critical(
                self, tr("崩溃诊断"), trp("无法打开崩溃诊断：{0}", error))
            return None
        try:
            return crash_page.open_crash_window(self, self.theme, path)
        except Exception as error:
            QtWidgets.QMessageBox.critical(
                self, tr("崩溃诊断"), trp("无法打开崩溃诊断：{0}", error))
            return None

    def _open_chunk_manager(self, world_dir=None):
        """打开「⛏ 区块管理」窗口（非模态、单例）。

        world_dir 给了就带进窗口；没给（None）就不改窗口里已填的路径。
        """
        if world_dir is not None and not isinstance(world_dir, str):
            world_dir = None                     # 防 clicked(bool) 之类把它当成路径
        try:
            from ui.qt_main import chunk_page
        except Exception as error:
            QtWidgets.QMessageBox.critical(
                self, tr("区块管理"), trp("无法打开区块管理：{0}", error))
            return None
        try:
            return chunk_page.open_chunk_window(self, self.theme, world_dir)
        except Exception as error:
            QtWidgets.QMessageBox.critical(
                self, tr("区块管理"), trp("无法打开区块管理：{0}", error))
            return None

    def _sync_crash_link(self):
        """源/目标路径卡里的小链接：只有填了对应路径才能点（是否有效交给诊断窗口判断）。"""
        for link_attr, path_attr, empty_tip in (
            ("crash_link", "source_path", "先选择旧版整合包路径"),
            ("target_crash_link", "target_path", "先选择新版整合包路径"),
        ):
            link = getattr(self, link_attr, None)
            if link is None:
                continue
            path = str(getattr(self, path_attr, "") or "").strip()
            setter = getattr(link, "set_path_available", None)
            if callable(setter):
                setter(path)
            else:                            # 兜底：辅助类换了实现也别把主界面带崩
                link.setEnabled(bool(path))
                link.setToolTip("" if path else tr(empty_tip))

    def _apply_settings(self, vals, silent=False):
        """把设置选择落地:更新内存属性/界面/主题/历史份数,再持久化。

        silent=True 用于设置窗的「改完即生效」——它每改一项就调一次，不该每次都弹
        「设置已保存」的吐司。
        """
        # 1) 主题(仅在变化时重套,避免无谓刷新)
        new_theme_name = vals.get("theme", self.config.get("theme", "light"))
        color = accent.normalize(vals.get("theme_accent", self.config.get("theme_accent")))
        base = DARK_THEME if new_theme_name == "dark" else LIGHT_THEME
        self.config["theme"] = new_theme_name
        self.config["theme_accent"] = color
        if (look.is_dark(self.theme) != (new_theme_name == "dark")
                or color != self.theme.get("theme_accent", "")):
            self._switch_theme(accent.palette(base, color))

        # 2) 默认迁移选项 → 内存属性 + 同步底栏勾选框
        self.dry_run = bool(vals.get("dry_run", True))
        self.overwrite_mods = bool(vals.get("overwrite", False))
        self.extra_conflict = vals.get("extra_conflict", "overwrite")
        if self.extra_conflict not in ("overwrite", "skip"):
            self.extra_conflict = "overwrite"
        if hasattr(self, "dry_run_check"):
            self.dry_run_check.setChecked(self.dry_run)
        if hasattr(self, "overwrite_check"):
            self.overwrite_check.setChecked(self.overwrite_mods)
        self.config["dry_run"] = self.dry_run
        self.config["overwrite"] = self.overwrite_mods
        self.config["extra_conflict"] = self.extra_conflict
        self._sync_conflict_row()           # 其它文件页里那个分段选择跟着设置窗走

        # 3) 启动动画(仅存配置,app.py 启动时读)
        self.config["splash"] = bool(vals.get("splash", True))
        self.config["confirm_migrate"] = bool(vals.get("confirm_migrate", True))
        try:
            self.config["start_countdown"] = max(1, min(10, int(vals.get("start_countdown", 5))))
        except Exception:
            self.config["start_countdown"] = 5

        # 3a) 网络浮标:开关 + 大小 + 贴边收纳 + 边缘特效,立即生效
        self.config["net_float_on"] = bool(vals.get("net_float_on", False))
        try:
            self.config["net_float_size"] = max(40, min(96, int(vals.get("net_float_size", 56))))
        except Exception:
            self.config["net_float_size"] = 56
        self.config["net_float_dock"] = bool(vals.get("net_float_dock", True))
        self.config["float_edge_fx"] = bool(vals.get("float_edge_fx", True))
        self.config["net_float_shadow"] = bool(vals.get("net_float_shadow", True))
        self.config["msg_click_outside_close"] = bool(vals.get("msg_click_outside_close", False))
        dock = getattr(self, "_msg_dock", None)
        if dock is not None:
            dock.set_close_on_outside_click(self.config["msg_click_outside_close"])
        self._sync_net_float()

        # 3d) 特效强度:存档位 + 立刻刷新缓存(吐司动画/浮标粒子/全息与雷达按钮读它)
        level = fx.normalize(vals.get("fx_level", self.config.get("fx_level")))
        fx.set_level(level)
        if level == "off":
            self._flush_log_fades()
        from ui.qt_button_icons import sync_effects
        sync_effects()
        self.config["fx_level"] = level
        if "ui_gpu" in vals:
            self.config["ui_gpu"] = config_schema.normalize_ui_gpu(vals["ui_gpu"])
        for fx_btn in (self._scan_button(), getattr(self, "crash_btn", None)):
            if fx_btn is not None and hasattr(fx_btn, "sync_fx"):
                fx_btn.sync_fx()

        # 3c) 开始按钮手感 + 右下角消息卡片(与 Tk 版同键,立即生效)
        feel = vals.get("start_btn_feel", "standard")
        if feel in ("crisp", "standard", "heavy"):
            self.config["start_btn_feel"] = feel
            if hasattr(self.start_btn, "set_feel"):
                self.start_btn.set_feel(feel)
        if "sfx_on" in vals and bool(vals["sfx_on"]) != bool(self.config.get("sfx_on", False)):
            self._apply_sfx_setting(vals["sfx_on"])
        if "blank_exit_edit" in vals:
            self.blank_exit_edit = bool(vals["blank_exit_edit"])
            self.config["blank_exit_edit"] = self.blank_exit_edit
        if "card_matching" in vals:
            enabled = bool(vals["card_matching"])
            if enabled != self.config.get("card_matching", True):
                views = [*getattr(self, "_big_views", {}).values(), getattr(self, "_diff_view", None)]
                for view in views:
                    if view is not None and getattr(view, "_alive", False):
                        view.set_card_matching(enabled)
            self.config["card_matching"] = enabled
        if "online_tags" in vals:                  # 联网分类:下次打开放大查看时生效
            new_tags = bool(vals["online_tags"])
            if new_tags != bool(self.config.get("online_tags", False)):
                self.toast(tr("🌐 联网分类已开启：重开一次“放大查看”就会在后台查询真实分类"
                              "（结果会缓存到本地）") if new_tags
                           else tr("🌐 联网分类已关闭：改回按关键词推测分类"),
                           "ok", key="online_tags")
            self.config["online_tags"] = new_tags
        if "rollback_parts" in vals:               # 回滚默认还原范围:回滚选择框按它预勾
            from core.migrator import _RESTORE_PARTS
            picked = set(vals.get("rollback_parts") or [])
            self.config["rollback_parts"] = ([p for p in _RESTORE_PARTS if p in picked]
                                             or list(_RESTORE_PARTS))
        if "scroll_speed" in vals:                 # 平滑滚动速度:立刻生效,与 Tk 版同键
            from ui.qt_big_view import _SmoothWheel
            self.config["scroll_speed"] = _SmoothWheel.set_speed(vals["scroll_speed"])
        self.config["rename_migrated_mods"] = bool(vals.get("rename_migrated_mods", False))
        self.config["rename_marker"] = str(vals.get("rename_marker", "★") or "★")
        self.config["silent_background"] = bool(vals.get("silent_background", False))
        self.config["toast_on"] = bool(vals.get("toast_on", True))
        if not self.config["toast_on"] and getattr(self, "_toast_host", None):
            self._toast_host.clear()

        # 3b) 关闭行为
        self.set_close_action(vals.get("close_action", "ask"), save=False)

        # 4) 历史份数:走 history_store.set_limit(它自己写配置并夹紧范围)
        try:
            from utils import history_store
            self.config["history_limit"] = history_store.set_limit(
                int(vals.get("history_limit", history_store.DEFAULT_LIMIT)))
        except Exception:
            pass

        # 5) 设置窗直接切换时已经刷新过，只有单独应用设置快照才需补做。
        new_lang = vals.get("language", i18n.language())
        if new_lang != i18n.language():
            self.config["language"] = i18n.set_language_qt(new_lang)
            i18n.install_qt()
            self._refresh_language()
        else:
            self.config["language"] = new_lang

        # 设置页传的是完整快照。只有按钮布局变动时才重排，避免无关设置触发布局抖动。
        changed = False
        for key, empty in (("buttons_hidden", []), ("button_order", {})):
            if key in vals and vals[key] != self.config.get(key, empty):
                self.config[key] = vals[key]
                changed = True
        if changed:
            self._apply_button_prefs()

        # 6) 持久化(save_config 以 self.config 为底重建回写)
        if self.save_config() and not silent:
            self.toast(tr("⚙️ 设置已保存"), "ok", key="settings")

    def _bind_language(self, setter, source):
        """仅登记界面固定文案，切换时不读取或改写用户输入、日志等内容。"""
        self._language_bindings.append((setter, source))
        setter(tr(source))

    def _localized(self, cls, source, *args, **kwargs):
        widget = cls(tr(source), *args, **kwargs)
        setter = widget.setTitle if isinstance(widget, look.SectionFrame) else widget.setText
        self._language_bindings.append((setter, source))
        return widget

    def _refresh_language(self):
        """原地更新主窗口和托盘，保留编辑器、撤销栈以及后台任务状态。"""
        # Qt 提高最小尺寸会撑大窗口，降低时却不会还原。按切换前的普通窗口尺寸
        # 限制下限（包括最大化后的还原尺寸），长按钮行横滚，提示换行时整页可纵滚。
        self._language_size_limit = self.normalGeometry().size()
        if self._language_size_limit.isEmpty():
            self._language_size_limit = self.size()
        for setter, source in self._language_bindings:
            setter(tr(source))
        # 外层宽度没变，但按钮总宽已变，清掉旧的高度缓存，让横条只占需要的高度。
        for strip in self._list_strips:
            strip.updateGeometry()

        # 只用现有检查结果，不为切换语言重新扫描实例目录或探测网络。
        busy = self._is_busy()
        for link, path in ((self.crash_link, self.source_path),
                           (self.target_crash_link, self.target_path)):
            link.setText(tr("诊断这个实例的崩溃 ›"))
            link.set_path_available("" if busy else path)
        self._refresh_path_labels()
        self._refresh_world_label()
        self._refresh_network_label()

        self.edit_switch._warn_desc = tr("⚠ 已开启")
        self.edit_switch.setText(title=tr("主界面编辑"))
        self._sync_edit_lock()
        self.dry_run_check.setText(title=tr("模拟运行（仅显示操作）"))
        self.overwrite_check.setText(title=tr("覆盖已存在的模组"))
        self._conflict_seg.setLabels([tr("覆盖（先备份）"), tr("跳过（目标保持不变）")])
        if not busy:
            self._sync_start_texts()
        self._refresh_badges()
        self._refresh_apply_pill()
        self.pack_pill.compact = tr("提醒")
        self.pack_pill.tip = tr("查看整合包更新提醒")
        self.pack_pill.setText(tr("⚠ 更新提醒"))
        self.restore_pill.tip = tr("按住 1 秒，按档案还原清单，保留当前路径")
        self.restore_pill.setText(tr("↩ 还原清单"))
        from ui.qt_main.pack_warning import BANNER_TEXT
        bar = self.pack_warning_bar
        bar._text.setText(tr(BANNER_TEXT))
        bar._fold.setText(tr("收起 ▴"))
        bar._set_copied(bar._copied)

        self._refresh_fail_button()
        self._refresh_log_status()
        self._refresh_log_jump()
        self.log_text.setPlaceholderText(tr("迁移进度和结果会显示在这里"))
        self._update_log_hint()
        self._schedule_constraints_recalc()
        refresh = getattr(self._tray, "refresh_language", None)
        if refresh:
            refresh(self._hidden_in_tray)

    def _build_ui(self):
        """构建主窗口，保留独立的背景层，内容在小屏幕上可纵向滚动。"""
        self._empty_hints = []
        self._list_strips = []
        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        outer = QtWidgets.QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        self._main_scroll = SmoothScrollArea()
        self._main_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self._main_scroll.setFocusPolicy(QtCore.Qt.NoFocus)
        self._main_scroll.setWidgetResizable(True)
        self._main_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        outer.addWidget(self._main_scroll)

        content = self._main_content = _MainContent()
        # 路径框由 _sync_path_widths 定宽。收窄时先跟随视口，避免旧宽度撑住整页。
        content.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        layout = QtWidgets.QVBoxLayout(content)
        self._main_scroll.setWidget(content)
        content.setAutoFillBackground(False)
        self._main_scroll.viewport().setAutoFillBackground(False)
        scroll_bar = self._main_scroll.verticalScrollBar()
        scroll_bar.setStyleSheet("QScrollBar:vertical { margin: 8px 2px; }")
        scroll_bar.rangeChanged.connect(self._schedule_constraints_recalc)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        # === 顶部工具条:设置⚙ + 主题☀/🌙(右对齐,同 Tk 顶栏) ===
        # 主窗口按钮的显隐和排序在「设置 → 按钮布局」统一管理。
        topbar = QtWidgets.QHBoxLayout()
        topbar.setContentsMargins(0, 0, 0, 0)
        topbar.setSpacing(6)
        topbar.addStretch()  # 自选背景隐藏插图时，按钮仍靠右
        self._main_scene = Scenery("railway", self.theme, 64)
        topbar.addWidget(self._main_scene, 1)
        # 🩺 崩溃诊断：独立窗口（非模态、单例），挨着 ⚙ / 🌗（采用方案 A 雷达激光扫描仪按钮）
        self.crash_btn = self._localized(RadarGradientButton, "🩺 崩溃诊断", kind="tool",
                                         theme=self.theme, height=34)
        self._bind_language(self.crash_btn.setToolTip, "分析这个实例的崩溃日志")
        # 用 lambda 吞掉 clicked 自带的 checked=False：否则它会被当成 instance_dir 传进去
        self.crash_btn.clicked.connect(lambda _=False: self._open_crash_diag())
        topbar.addWidget(self.crash_btn)
        # ⛏ 区块管理：独立窗口（非模态、单例），挨着 🩺（同一套窗口体系）
        self.chunk_btn = self._localized(GradientButton, "⛏ 区块管理", kind="tool",
                                         theme=self.theme, height=34)
        self._bind_language(self.chunk_btn.setToolTip, "按过滤表达式删除 / 导出 / 导入存档区块")
        self.chunk_btn.clicked.connect(lambda _=False: self._open_chunk_manager())
        topbar.addWidget(self.chunk_btn)
        # ⚙:Tk 实测 46×34 物理像素、15 磅**常规**(不传 weight),自绘(见 grad_button)
        self.settings_btn = GradientButton("⚙", kind="tool", theme=self.theme,
                                           height=34, font_pt=15.0, bold=False,
                                           icon_only=True)
        self._bind_language(self.settings_btn.setToolTip, "设置")
        self.settings_btn.clicked.connect(self._open_settings)
        topbar.addWidget(self.settings_btn)
        # 主题按钮只放图标(同 Tk 的 make_theme_icon:手绘太阳/月亮,不用 emoji)
        self.theme_btn = GradientButton(self._theme_btn_label(), kind="theme",
                                        theme=self.theme, height=34,
                                        font_pt=15.0, bold=False, icon_only=True,
                                        icon=("sun" if look.is_dark(self.theme) else "moon"),
                                        click_guard_ms=theme_transition.THEME_CLICK_GUARD_MS)
        self._bind_language(self.theme_btn.setToolTip, "切换浅色 / 深色主题")
        self.theme_btn.clicked.connect(self._toggle_theme)
        topbar.addWidget(self.theme_btn)
        layout.addLayout(topbar)

        # === 红色免费声明条(Tk 顶部那条,RIDGE 凸边) ===
        self.warning_banner = look.WarningBanner(theme=self.theme)
        self._bind_language(self.warning_banner.label.setText,
                            "⚠️ 本工具完全免费，请勿上当受骗！如遇收费行为，请立即举报。⚠️")
        layout.addWidget(self.warning_banner)

        # === 路径区:三张卡片(旧版 / 新版 / 存档名),和 Tk 的三个 LabelFrame 一一对应 ===
        # 源路径
        src_card = self._localized(look.SectionFrame, "📤 旧版整合包（要迁移出去的源）", self.theme)
        # 卡片里两行：路径行 + 「诊断这个实例的崩溃 ›」小链接（用户要求的入口，
        # 不内嵌在卡片下方、也不进药丸页签）。外层放 QVBox，内层照旧是原来那一排。
        src_box = QtWidgets.QVBoxLayout(src_card)
        src_box.setContentsMargins(0, 0, 0, 0)
        src_box.setSpacing(2)
        src_row = QtWidgets.QHBoxLayout()
        src_row.setContentsMargins(0, 0, 0, 0)
        src_row.setSpacing(8)
        src_box.addLayout(src_row)
        self.source_edit = RoundedLineEdit(self.source_path, theme=self.theme, parent=self)
        self.source_edit.setObjectName("pathEdit")
        self.source_edit.textChanged.connect(self._on_source_changed)
        # 宽度不参与 stretch：两行控件数不同（源目录这行多一个「填充路径」），
        # 各自拉伸就会一长一短、浏览按钮错开；统一由 _sync_path_widths 定宽。
        src_row.addWidget(self.source_edit)
        # 纯图标（用户要求）：只有文件夹符号，文案交给悬停提示
        self.src_browse_btn = GradientButton("📂", kind="neutral",
                                             theme=self.theme)
        self._bind_language(self.src_browse_btn.setToolTip, "浏览…（选择旧版整合包目录）")
        self.src_browse_btn.clicked.connect(self._browse_source)
        copy_btn = self._localized(GradientButton, "← 填充路径", kind="neutral", theme=self.theme)
        self._bind_language(copy_btn.setToolTip, "把目标路径复制到源路径")
        copy_btn.clicked.connect(self._copy_target_to_source)
        # 两颗按钮单独一个子布局:「界面按钮」重排时只动这一排,不会把输入框和状态图标摘掉
        src_btns = QtWidgets.QHBoxLayout()
        src_btns.setContentsMargins(0, 0, 0, 0)
        src_btns.setSpacing(_btn_row_gap())
        src_row.addLayout(src_btns)
        self._register_button_row("path", src_btns, [
            ("browse_source", self.src_browse_btn), ("copy_target", copy_btn)])
        self.source_status = self._make_path_status()
        src_row.addStretch(1)                 # 多余的空间留在状态图标之前（同 Tk）
        src_row.addWidget(self.source_status)
        self._source_row_layout = src_row
        self._src_card = src_card
        self._src_btns_layout = src_btns
        self._path_btns = {"browse_source": self.src_browse_btn, "copy_target": copy_btn}
        # 路径卡里的第二行：小链接，带着当前源路径直接打开诊断窗口；只包文字，不撑满整行
        from ui.qt_main.crash_page import make_crash_link
        self.crash_link = make_crash_link(
            self, self.theme, lambda: self._open_crash_diag(self.source_path),
            empty_tip="先选择旧版整合包路径")
        src_box.addWidget(self.crash_link, 0, QtCore.Qt.AlignLeft)
        layout.addWidget(src_card)

        # 目标路径
        tgt_card = self._localized(look.SectionFrame, "⬇ 新版整合包（迁移目的地）", self.theme)
        tgt_box = QtWidgets.QVBoxLayout(tgt_card)
        tgt_box.setContentsMargins(0, 0, 0, 0)
        tgt_box.setSpacing(2)
        tgt_row = QtWidgets.QHBoxLayout()
        tgt_row.setContentsMargins(0, 0, 0, 0)
        tgt_row.setSpacing(8)
        tgt_box.addLayout(tgt_row)
        self.target_edit = RoundedLineEdit(self.target_path, theme=self.theme, parent=self)
        self.target_edit.setObjectName("pathEdit")
        self.target_edit.textChanged.connect(self._on_target_changed)
        tgt_row.addWidget(self.target_edit)          # 定宽见 _sync_path_widths
        self.tgt_browse_btn = GradientButton("📂", kind="neutral",
                                             theme=self.theme)
        self._bind_language(self.tgt_browse_btn.setToolTip, "浏览…（选择新版整合包目录）")
        self.tgt_browse_btn.clicked.connect(self._browse_target)
        tgt_btns = QtWidgets.QHBoxLayout()
        tgt_btns.setContentsMargins(0, 0, 0, 0)
        tgt_btns.setSpacing(_btn_row_gap())
        tgt_row.addLayout(tgt_btns)
        self._register_button_row("path_target", tgt_btns, [
            ("browse_target", self.tgt_browse_btn)])
        self.target_status = self._make_path_status()
        tgt_row.addStretch(1)
        tgt_row.addWidget(self.target_status)
        self._target_row_layout = tgt_row
        self._tgt_card = tgt_card
        self._tgt_btns_layout = tgt_btns
        self.target_crash_link = make_crash_link(
            self, self.theme, lambda: self._open_crash_diag(self.target_path),
            empty_tip="先选择新版整合包路径")
        tgt_box.addWidget(self.target_crash_link, 0, QtCore.Qt.AlignLeft)
        self._sync_crash_link()
        layout.addWidget(tgt_card)

        # 存档名 + 实时"存在/不存在"状态(同 Tk:短输入框 + 例子 + 状态,贴着左边)
        world_card = self._localized(look.SectionFrame, "存档文件夹名称", self.theme)
        world_row = QtWidgets.QHBoxLayout(world_card)
        world_row.setContentsMargins(0, 0, 0, 0)
        world_row.setSpacing(8)
        self.world_edit = RoundedLineEdit(self.world_name, theme=self.theme, parent=self)
        self.world_edit.setObjectName("worldEdit")
        self.world_edit.setFixedWidth(230)
        self.world_edit.textChanged.connect(self._on_world_changed)
        world_row.addWidget(self.world_edit)
        world_row.addWidget(self._localized(QtWidgets.QLabel, "（例如：新的世界）"))
        self.world_status = QtWidgets.QLabel("")
        self.world_status.setMinimumWidth(140)
        world_row.addSpacing(4)
        world_row.addWidget(self.world_status)
        world_row.addStretch(1)
        layout.addWidget(world_card)

        # === 清单区卡片:编辑开关 + 更新提醒 + 三个页签都在这一张卡片里(同 Tk 的 LabelFrame) ===
        self.list_area = self._localized(look.SectionFrame, "清单（三个页共用一个区，点标签切换）", self.theme)
        area_lay = QtWidgets.QVBoxLayout(self.list_area)
        area_lay.setContentsMargins(0, 0, 0, 0)
        area_lay.setSpacing(4)
        _page_layout = layout
        layout = area_lay

        # === 主界面编辑开关(对三个清单都生效,所以放在页外) ===
        # 卡片形态开关(同 Tk 的 SwitchRow):标题 + 副标题,开着时整条往强调色染并换成警示语
        self.edit_switch = SwitchRow(self.theme, tr("主界面编辑"),
                                     tr("直接改动清单文字 · 谨慎使用"),
                                     warn_desc=tr("⚠ 已开启"))
        self.edit_switch.setChecked(self.edit_enabled)
        layout.addWidget(self.edit_switch)
        self.edit_switch.toggled.connect(self._on_edit_switch)

        # === 整合包更新提醒(只能收起,不能关;收起后入口是页签行右端的 ⚠ 药丸) ===
        from ui.qt_main.pack_warning import PackWarningBar
        self.pack_warning_bar = PackWarningBar(
            dark=look.is_dark(self.theme),
            get_paths=lambda: (self.source_path, self.target_path),
            collapsed=bool(self.config.get("pack_warning_collapsed", True)))
        self.pack_warning_bar.collapsed_changed.connect(self._on_pack_warning_collapsed)
        layout.addWidget(self.pack_warning_bar)

        # === 三个清单页(模组 / config / 其它文件) ===
        self.tabs = MainTabs(self.theme)

        # 模组清单
        self.mod_text = ListEdit(on_files=self._drop_mods)
        self.mod_text.setObjectName("modListEdit")
        self.mod_text.textChanged.connect(self._refresh_badges)
        mod_page = self._make_list_page(
            self.mod_text,
            [("mod_magnify", "📂 放大查看", lambda: self._open_big_view("mod")),
             ("add_mods", "➕ 添加模组", self._add_mods),
             ("scan_diff", "🔍 扫描差异", self._scan_diff),
             ("clear_mods", "🗑️ 清空清单", lambda: self._clear_list(self.mod_text)),
             ("check_mods", "🔎 检查存在", lambda: self._check_list("mods")),
             ("changelog", "📥 从变更日志导入", self._import_changelog)],
            group="mods",
            empty_text="每行一个 .jar 文件名（点「添加模组」或直接拖进来）",
            hint=("每行一个 .jar 文件名（可从变更日志导入、点「添加模组」选，"
                  "或直接把 jar / mods 文件夹拖进来）。同名匹配不区分大小写，改过名的也能对上。"))
        self._mod_tab_index = self.tabs.addTab(mod_page, tr("🧩 模组清单"))

        # config清单
        self.config_text = ListEdit(on_files=lambda ps: self._add_paths_to("config", ps))
        self.config_text.setObjectName("configListEdit")
        self.config_text.textChanged.connect(self._refresh_badges)
        config_page = self._make_list_page(
            self.config_text,
            [("cfg_magnify", "📂 放大查看", lambda: self._open_big_view("config")),
             ("add_cfg_dir", "📁 添加文件夹", self._add_config_dir),
             ("add_cfg_file", "📄 添加文件", self._add_config_files),
             ("clear_cfg", "🗑️ 清空 config 清单", lambda: self._clear_list(self.config_text)),
             ("check_cfg", "🔎 检查存在", lambda: self._check_list("config"))],
            group="config",
            empty_text="每行一个相对路径，例如 jei/jei.toml。省略最外层的 config 目录。",
            hint="每行一个相对路径，「相对源实例的 config 目录」（例：jei/jei.toml、sodium-options.json）。",
            warning="⚠️ 注意：复制将直接覆盖目标 config 中的同名文件/文件夹，请谨慎操作！",
            legend=True)
        self._config_tab_index = self.tabs.addTab(config_page, tr("⚙️ config 清单"))

        # 其它文件清单
        self.extra_text = ListEdit(on_files=lambda ps: self._add_paths_to("extra", ps))
        self.extra_text.setObjectName("extraListEdit")
        self.extra_text.textChanged.connect(self._refresh_badges)
        # 三个清单文本框：Tk 是「微软雅黑 Light」10pt，别跟着全局 9pt 走
        for _box in (self.mod_text, self.config_text, self.extra_text):
            _box.setFont(fonts.list_font())
        extra_page = self._make_list_page(
            self.extra_text,
            [("add_extra_dir", "📁 添加文件夹", self._add_extra_dir),
             ("add_extra_file", "📄 添加文件", self._add_extra_files),
             ("add_extra_options", "＋ options.txt", lambda: self._add_extra_rel("options.txt")),
             ("add_extra_preset", "＋ 常用目录 ▾", self._open_extra_preset_menu),
             ("clear_extra", "🗑️ 清空清单", lambda: self._clear_list(self.extra_text)),
             ("check_extra", "🔎 检查存在", lambda: self._check_list("extra"))],
            group="extra",
            empty_text="每行一个相对路径，如 options.txt（可从整合包复制，或点「添加文件」）",
            hint=("每行一个路径，「相对整合包根目录」（文件或文件夹；文件夹会递归复制）。"
                  "不会自动带任何东西 —— 想要的自己加。"
                  "例：options.txt   servers.dat   shaderpacks/   resourcepacks/   kubejs/"),
            top_widget=self._make_conflict_row())
        self._extra_tab_index = self.tabs.addTab(extra_page, tr("📦 其它文件"))

        for key, tip in (("check_mods", "检查清单里的模组在“源目录”里是否存在"),
                         ("check_cfg", "检查 config 清单里的条目在“源目录”里是否存在"),
                         ("check_extra", "检查其它文件清单里的条目在“源目录”里是否存在")):
            self._bind_language(self._btn_widgets[key].setToolTip, tip)

        # 恢复上次停留的页签
        try:
            self.tabs.setCurrentIndex(int(self.config.get("list_tab", 0) or 0))
        except Exception:
            pass
        self.tabs.currentChanged.connect(self._on_tab_changed)

        layout.addWidget(self.tabs, stretch=3)
        layout = _page_layout
        layout.addWidget(self.list_area, stretch=3)

        # 两个常用入口同优先级，窄窗压缩文字也保留入口。直接覆盖清单仍需长按。
        self.pack_pill = self.tabs.add_tail("pack", "warn", tr("⚠ 更新提醒"),
                                            self.pack_warning_bar.open_dialog, visible=False,
                                            priority=9, hold=False, tip=tr("查看整合包更新提醒"))
        self.pack_pill.compact = tr("提醒")
        self.restore_pill = self.tabs.add_tail("restore", "apply", tr("↩ 还原清单"),
                                               self._restore_archive_lists, visible=False,
                                               priority=1, tip=tr("按住 1 秒，按档案还原清单，保留当前路径"))
        self.apply_pill = self.tabs.add_tail("apply", "apply", tr("🔁 应用上次记录"),
                                             self._on_apply_pill, priority=9, hold=False)
        self._apply_preview = None
        self._apply_undo = None               # 「应用记录」前的界面快照;有值时药丸变成「还原到应用前」
        self._applied_lists = None            # 档案里的三份清单内容;和 _apply_undo 的界面快照不是一回事
        self._layout_pack_warning()
        self._refresh_apply_pill()
        self._refresh_restore_pill()

        # 日志工具栏、可折叠正文和任务进度共用一张卡片。
        log_group = self._localized(look.SectionFrame, "执行日志", self.theme)
        log_layout = QtWidgets.QVBoxLayout(log_group)
        log_layout.setContentsMargins(0, 0, 0, 0)
        log_layout.setSpacing(5)

        big_log_btn = self._localized(LogToolButton, "📂 放大查看", glyph="expand", kind="neutral", theme=self.theme)
        big_log_btn.clicked.connect(self._open_big_log_view)
        open_folder_btn = self._localized(LogToolButton, "📂 打开日志文件夹", glyph="folder", kind="neutral",
                                          theme=self.theme)
        open_folder_btn.clicked.connect(self._open_log_folder)
        self.fail_btn = LogToolButton(tr("📍 定位错误"), glyph="locate", kind="danger", theme=self.theme)
        self.fail_btn.setEnabled(False)          # 没有出错条目时置灰(同 Tk 版)
        self.fail_btn.clicked.connect(self._goto_next_fail)
        clear_log = self._localized(LogToolButton, "🗑️ 清空日志", glyph="clear", kind="danger", theme=self.theme)
        clear_log.clicked.connect(self._clear_log)
        # 按钮顺序继续由设置中的工具栏配置决定。
        log_tools = QtWidgets.QHBoxLayout()
        log_tools.setContentsMargins(0, 0, 0, 0)
        log_tools.setSpacing(_btn_row_gap())
        self.log_hint_label = QtWidgets.QLabel(tr("双击警告或错误可定位清单项"))
        self.log_hint_label.setProperty("_role", "list_hint")
        self.log_hint_label.setStyleSheet(f"color: {self.theme.get('muted_fg', '#888')};")
        log_layout.addLayout(log_tools)
        self._register_button_row("log", log_tools,
                                  [("log_big", big_log_btn),
                                   ("fail_locate", self.fail_btn),
                                   ("log_open", open_folder_btn),
                                   ("log_clear", clear_log)],
                                  after={"log_big": self.log_hint_label},
                                  spring_before="log_open")
        self._failed_items = []     # [(页索引, 条目名)]
        self._fail_cursor = 0

        self.log_text = LogEdit(on_double_click=self._locate_from_log_line, follow_tail_on_resize=True)
        self.log_text.setObjectName("logEdit")
        self.log_text.setReadOnly(True)
        self.log_text.setFont(fonts.log_font())      # Tk log_font():雅黑 UI 10pt
        # 硬上限比界面上保留的行数多一批:Qt 的自动裁剪是逐行的,见 _trim_log_head()
        self.log_text.document().setMaximumBlockCount(_LOG_KEEP + _LOG_TRIM_BATCH)
        from ui.qt_main.smart_log import LogProgress, SmartLog
        self._smart_log = SmartLog(self.log_text, self._refresh_log_jump, self._flush_log_fades)
        self.log_text.colors = DataHighlighter(self.log_text.document(), self.theme)
        self.log_text.setPlaceholderText(tr("迁移进度和结果会显示在这里"))
        log_row = QtWidgets.QWidget()
        log_row_layout = QtWidgets.QHBoxLayout(log_row)
        log_row_layout.setContentsMargins(0, 0, 0, 0)
        log_row_layout.setSpacing(4)
        log_row_layout.addWidget(self.log_text, 1)
        from ui.qt_main.log_overview import LogOverview
        self.log_overview = LogOverview(self.log_text, self.theme, log_row)
        log_row_layout.addWidget(self.log_overview)
        log_layout.addWidget(log_row, 1)

        # 「↓ 回到底部」浮动按钮(同 Tk ui/live_log.LiveLogView):贴在日志视口右下角,
        # 只有「没跟到底部」时才出现 —— 往上翻打断跟尾时写「↓ 回到底部」,之后又有新
        # 日志写进来就变成「↓ 新日志 N 行」;点一下滚回底部并恢复跟尾。它浮在日志控件
        # 之上(viewport 的子控件),不占布局、不挤文字。
        self._log_following = True
        self._log_unread = 0
        self._log_scroll_guard = False      # 程序自己挪滚动条期间别把「跟尾」判丢
        self.log_jump = LogJumpButton(self.log_text.viewport(), self.theme,
                                      self._log_jump_to_bottom,
                                      on_resize=self._refresh_log_jump)
        self.log_text.verticalScrollBar().valueChanged.connect(self._on_log_scrolled)

        # 脚注行(Tk 的 status_row):平时是空的,完整日志写盘失败时才写红字;右边常驻「打开完整日志」
        foot = QtWidgets.QHBoxLayout()
        foot.setContentsMargins(8, 0, 8, 0)
        self.log_status_label = DataLabel(theme=self.theme)
        self.log_status_label.setWordWrap(True)
        self.log_status_label.setProperty("_role", "log_status")
        self.log_status_label.setStyleSheet(f"color: {self.theme.get('fail_fg', '#c62828')};")
        self.log_status_label.setVisible(False)
        foot.addWidget(self.log_status_label, 1)
        self._log_progress = LogProgress(self.theme)
        foot.addWidget(self._log_progress, 2)
        foot.addStretch(0)
        self.log_full_btn = self._localized(LogToolButton, "打开完整日志", glyph="file",
                                            kind="log", theme=self.theme)
        self.log_full_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.log_full_btn.clicked.connect(self._open_full_log)
        foot.addWidget(self.log_full_btn)
        log_layout.addLayout(foot)

        # === 底栏(开关+按钮) ===
        bottom = QtWidgets.QHBoxLayout()

        # 紧凑形态开关(同 Tk 的 dry_run_sw / overwrite_sw):只有小开关 + 一行字,强调色用 switch_on;
        # 迁移 / 倒计时期间被锁住也不变灰,好让用户仍看得清「现在是不是模拟运行」
        self.dry_run_check = SwitchRow(self.theme, tr("模拟运行（仅显示操作）"), compact=True,
                                       accent="switch_on", keep_state_when_disabled=True)
        self.dry_run_check.setChecked(self.dry_run)
        self.dry_run_check.toggled.connect(self._on_dry_run_toggled)
        bottom.addWidget(self.dry_run_check)
        bottom.addSpacing(20)

        self.overwrite_check = SwitchRow(self.theme, tr("覆盖已存在的模组"), compact=True,
                                         accent="switch_on", keep_state_when_disabled=True)
        self.overwrite_check.setChecked(self.overwrite_mods)
        self.overwrite_check.toggled.connect(self._on_overwrite_toggled)
        bottom.addWidget(self.overwrite_check)

        # 与「开始迁移」同高 44 逻辑像素，图标和留白也随系统缩放。
        self.history_btn = self._localized(GradientButton, "📋 查看历史", kind="neutral", theme=self.theme,
                                          height=44, font_pt=11.0, logical_size=True)
        self.history_btn.setProperty("tall", True)
        self.history_btn.clicked.connect(self._view_history)

        # 开始迁移按钮:3D 翻转(正面绿/模拟运行黄,迁移中翻到背面红;手感与 Tk 共用 start_btn_feel)
        from ui.qt_main.flip_button import FlipButton
        self.start_btn = FlipButton(tr("🚀 开始迁移"), dark=look.is_dark(self.theme),
                                    feel=str(self.config.get("start_btn_feel", "standard")),
                                    dry_run=self.dry_run)
        self.start_btn.setMinimumWidth(120)
        self.start_btn.clicked.connect(self._start_migration)
        # 背面默认文案(「⏳ 迁移中...」/「⏳ 模拟中...」)和模拟运行的正面文案:
        # 构造时先同步一次,点击翻面就不会闪过空背面
        self._sync_start_texts()
        # 主操作行同 Tk 的 btn_h=44：全局 QSS 的 min-height:30 会压掉 setMinimumHeight，
        # 所以要挂 tall 属性让 QSS 放行（look.build_qss 里那条规则排在 kind 规则之后）。
        self.start_btn.setProperty("tall", True)

        # 两个开关固定在左边;右边这一排可在「界面按钮」里调顺序/隐藏
        # ⚠ 先把 bottom 挂进主布局，再注册按钮排：否则 action_row 还没有宿主 QWidget，
        #   _layout_button_row 里对无 parent 的按钮调 setVisible(True) 会把按钮短暂弹成
        #   独立顶层小窗（启动闪屏旁边一闪而过的幽灵窗口）。
        action_row = QtWidgets.QHBoxLayout()
        action_row.setSpacing(_btn_row_gap())
        bottom.addLayout(action_row, 1)
        layout.addLayout(bottom)
        self._register_button_row("action", action_row,
                                  [("history", self.history_btn), ("start", self.start_btn)],
                                  stretch_start=True)
        # 日志在主操作行**下面**（同 Tk：先 opt_frame、后 log_frame）
        layout.addWidget(log_group)

        # === 底栏(同 Tk 的 bottom_frame):网络灯 + 迷你延迟折线 + 📌 + 居中声明 + 🔔 ===
        # 网络连通性复用 ui/mw_net 的纯函数探测,不消耗 API 配额
        self.bottom_bar = BottomBar(self.theme, "")
        self._bind_language(self.bottom_bar.decl.setText,
                            "本工具完全免费，仅供个人学习交流使用。严禁倒卖或用于商业目的。")
        self.net_label = self.bottom_bar.net_label
        self._net_last = None
        self._refresh_network_label()
        self._bind_language(self.bottom_bar.spark.setToolTip, "模组平台连接延迟（双击查看曲线）")
        self.bottom_bar.spark.doubleClicked.connect(self._open_net_chart)
        pin = self.bottom_bar.pin_btn
        self._bind_language(pin.setToolTip, "显示或隐藏模组平台延迟浮标")
        self._bind_language(pin.setAccessibleName, "显示或隐藏模组平台延迟浮标")
        pin.clicked.connect(self._toggle_net_float)
        layout.addWidget(self.bottom_bar)

        # === 消息中心:铃铛 + 右侧停靠面板(和 Tk 版共用 utils.message_store 的存档) ===
        try:
            from utils.message_store import MessageStore
            self._msg_store = MessageStore()
        except Exception:
            self._msg_store = None
        self._msg_dock = None
        self.msg_bell = self.bottom_bar.bell
        self._bind_language(self.msg_bell.setToolTip, "消息中心：最近的提示消息（Ctrl+M）")
        self.msg_bell.clicked.connect(self.toggle_message_center)
        QtGui.QShortcut(QtGui.QKeySequence("Ctrl+M"), self,
                        activated=self.toggle_message_center)
        self._refresh_msg_badge()
        self._net_probe_running = False
        self._net_timer = QtCore.QTimer(self)
        self._net_timer.timeout.connect(self._probe_network)
        self._net_timer.start(5000)
        QtCore.QTimer.singleShot(300, self._probe_network)
        # 状态栏的网络灯可点:打开延迟曲线(浮标关着的时候也能看)
        self.net_label.setCursor(QtCore.Qt.PointingHandCursor)
        self.bottom_bar.net_badge.setCursor(QtCore.Qt.PointingHandCursor)

        def open_network_chart(event):
            if event.button() == QtCore.Qt.LeftButton:
                event.accept()
                self._open_net_chart()

        # 整个状态胶囊都可点，不必精准点中小字。
        self.net_label.mousePressEvent = open_network_chart
        self.bottom_bar.net_badge.mousePressEvent = open_network_chart
        self._net_float = None
        self._net_chart = None
        # 浮标要等主窗口有位置以后再建(它跟着主窗口的客户区定位)
        QtCore.QTimer.singleShot(0, self._sync_net_float)

        self.log(tr("准备就绪，等待开始迁移"), "INFO")
        self._record_log(trp("主题: {0}", self.config.get("theme", "light")), "INFO")
        self._refresh_badges()
        self._update_window_constraints()
        self._resize_log_area()

    def _make_list_page(self, text_edit, buttons, *, group, empty_text, hint=None, warning=None,
                        top_widget=None, legend=False):
        """造一个清单页:文本框 + 一排操作按钮。

        buttons = [(key, 原文, 回调), ...];key 对应 ui/qt_main/buttons.py 的登记表,
        用于「界面按钮」设置里的显示/隐藏和排序。
        hint / warning:文本框上方的灰色说明 / 红色粗体警告(同 Tk 三个页);
        top_widget:再往上放一个现成控件(其它文件页的「同名文件」选择);
        legend:按钮排下面再放一行「✅ 存在 / ❌ 缺失 / ⚠️ 重复」图例(同 Tk config 页)。
        """
        page = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(page)
        v.setContentsMargins(6, 6, 6, 6)
        if hint:
            lab = self._localized(QtWidgets.QLabel, hint)
            lab.setWordWrap(True)
            lab.setProperty("_role", "list_hint")
            lab.setStyleSheet(f"color: {self.theme.get('muted_fg', '#888')};")
            v.addWidget(lab)
        if warning:
            lab = self._localized(QtWidgets.QLabel, warning)
            lab.setWordWrap(True)
            lab.setProperty("_role", "list_warning")
            lab.setStyleSheet(f"color: {self.theme.get('fail_fg', '#c62828')}; font-weight: bold;")
            v.addWidget(lab)
        empty = EmptyHint(text_edit, "", self.theme)
        self._bind_language(empty.setText, empty_text)
        self._empty_hints.append(empty)
        if top_widget is not None:
            v.addWidget(top_widget)
        v.addWidget(text_edit, 1)
        # 文本框下面一条液态滚动进度条（同 Tk mw_pages:fill="x", padx=5, pady=(0,4)）。
        # 绑的是文本框自己的纵向滚动条；不足一屏时照 Tk 整条填满、不流动。
        prog = ListProgress(self.theme, page)
        prog.bind(text_edit.verticalScrollBar(), text_edit)
        v.addWidget(prog)
        strip = _ListButtonStrip(page)
        v.addWidget(strip)
        self._register_button_row(group, strip.row, buttons, stretch_end=True)
        self._list_strips.append(strip)
        if legend:
            # 独立一行,不和按钮混排(「界面按钮」重排只动按钮那一排)
            leg = QtWidgets.QHBoxLayout()
            leg.setSpacing(4)
            self._check_legend = {}
            for st, text in (("ok", "✅ 存在"), ("missing", "❌ 缺失"), ("dup", "⚠️ 重复")):
                chip = self._localized(QtWidgets.QLabel, text)
                self._check_legend[st] = chip
                leg.addWidget(chip)
            leg.addStretch(1)
            v.addLayout(leg)
            self._repaint_check_legend()
        return page

    def _check_mark_colors(self):
        """「检查是否存在」逐行上色用的三种颜色;图例和上色共用这一份,保证对得上。"""
        return {"ok": self.theme.get("ok_fg", "#2e7d32"),
                "missing": self.theme.get("fail_fg", "#c62828"),
                "dup": self.theme.get("warn_fg", "#e65100")}

    def _repaint_check_legend(self):
        colors = self._check_mark_colors()
        for st, chip in getattr(self, "_check_legend", {}).items():
            c = QtGui.QColor(colors[st])
            chip.setStyleSheet(
                "QLabel{color:%s;background:rgba(%d,%d,%d,40);font-weight:bold;"
                "padding:1px 4px;border-radius:3px;}" % (c.name(), c.red(), c.green(), c.blue()))

    def _repaint_conflict_row(self):
        seg = getattr(self, "_conflict_seg", None)
        if seg is not None:
            seg.set_theme(self.theme)

    def _make_conflict_row(self):
        """「目标已有同名文件时:覆盖(先备份) / 跳过」分段选择(同 Tk 其它文件页)。

        只是设置里「其它文件冲突」的页面内入口,同一个键 extra_conflict,点了立刻存。
        """
        box = QtWidgets.QWidget()
        h = QtWidgets.QHBoxLayout(box)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(self._localized(QtWidgets.QLabel, "目标已有同名文件时："))
        self._conflict_seg = _CapsuleSegmented(
            [(tr("覆盖（先备份）"), "overwrite"), (tr("跳过（目标保持不变）"), "skip")],
            value=self.extra_conflict, theme=self.theme)
        self._conflict_seg.valueChanged.connect(self._set_extra_conflict)
        h.addWidget(self._conflict_seg)
        h.addStretch(1)
        return box

    def _set_extra_conflict(self, value):
        """其它文件遇到目标已有同名文件时怎么办;和设置窗共用 extra_conflict,点了就存。"""
        if value not in ("overwrite", "skip"):
            return
        changed = value != self.extra_conflict
        self.extra_conflict = value
        self.config["extra_conflict"] = value
        self._sync_conflict_row()
        if changed:
            self.save_config()
            self.toast(trp("同名文件：{0}", tr("覆盖（先备份）") if value == "overwrite" else tr("跳过")),
                       "ok", key="extra_conflict")

    def _sync_conflict_row(self):
        """把页面里的分段选择对到当前值(设置窗改了之后也要调,两处才不会各说各话)。"""
        seg = getattr(self, "_conflict_seg", None)
        if seg is not None:
            seg.setValue(self.extra_conflict)

    # ---------------- 可自定义的按钮排(显示/隐藏 + 顺序) ----------------
    def _register_button_row(self, group, row, buttons, stretch_end=False, stretch_start=False,
                             after=None, spring_before=None):
        """建一排按钮并登记;之后 _apply_button_prefs() 会按配置重排这一排。"""
        rows = self.__dict__.setdefault("_btn_rows", {})
        widgets = self.__dict__.setdefault("_btn_widgets", {})
        keys = []
        for item in buttons:
            if len(item) == 3:
                key, label, cb = item
                # 「🔍 扫描差异」为主界面王牌功能，采用方案 D 全息附魔铭牌按钮
                cls = HoloGradientButton if key == "scan_diff" else GradientButton
                b = self._localized(cls, label, kind=_action_kind(key), theme=self.theme)
                b.clicked.connect(cb)
            else:                         # (key, 现成控件)
                key, b = item
                if isinstance(b, QtWidgets.QPushButton) and not b.property("kind"):
                    look.style_button(b, _action_kind(key))
            widgets[key] = b
            keys.append(key)
        rows[group] = {"layout": row, "keys": keys,
                       "stretch_end": stretch_end, "stretch_start": stretch_start,
                       # after: {按钮 key: 控件} —— 固定跟在某个按钮后面、不参与显示/隐藏/排序的控件
                       # (日志工具栏里那句「💡 双击日志行可定位」)。spring_before: 排到这个 key 时先放一个弹簧
                       "after": dict(after or {}), "spring_before": spring_before}
        self._layout_button_row(group)

    def _layout_button_row(self, group):
        info = self._btn_rows.get(group)
        if not info:
            return
        from ui.qt_main.buttons import LOCKED, order_for
        row = info["layout"]
        # 先全部摘下来(不删控件),再按配置顺序放回
        while row.count():
            row.takeAt(0)
        hidden = set(self.config.get("buttons_hidden", []) or []) - LOCKED
        saved = self.config.get("button_order", {}) or {}
        ordered = [k for k in order_for(group, saved) if k in info["keys"]]
        ordered += [k for k in info["keys"] if k not in ordered]   # 登记表里没有的兜底
        if info["stretch_start"]:
            row.addStretch()
        sprung = False
        for k in ordered:
            if info.get("spring_before") == k and not sprung:
                row.addStretch()
                sprung = True
            w = self._btn_widgets[k]
            row.addWidget(w)
            want_vis = k not in hidden
            # ⚠ 绝不对尚未挂父控件（isWindow()）的子按钮调 setVisible(True)：
            #   Qt 会把无 parent 的 QWidget 当成独立顶层窗口弹出，造成启动时屏幕旁一闪而过的小窗。
            #   有 parent 时正常切换显隐；无 parent 时只在需要隐藏时写 setHidden(True)，
            #   等到布局挂进主窗口后 Qt 会自动随父窗口显示。
            if w.parentWidget() is not None or not want_vis:
                w.setVisible(want_vis)
            extra = info.get("after", {}).get(k)
            if extra is not None:
                row.addWidget(extra)
        if info["stretch_end"] and not sprung:
            row.addStretch()

    def _apply_button_prefs(self):
        self._language_size_limit = None
        for g in list(getattr(self, "_btn_rows", {})):
            self._layout_button_row(g)
        for strip in self._list_strips:
            strip.updateGeometry()
        self._update_window_constraints()
        self._update_log_hint()

    def _sync_path_widths(self):
        """两行路径框等长、两个「浏览…」上下平齐（同 Tk 的 _fit_path_entries）。

        两行的控件数不同（源目录那行多一个「填充路径」按钮），各自 stretch 的话
        输入框就会一长一短、两个浏览按钮也会错开。这里按**更挤的那一行**算同一个
        宽度，多出来的空间留在状态图标之前（和 Tk 一样）。
        """
        try:
            rows = (self._source_row_layout, self._target_row_layout)
            btns = (self._src_btns_layout, self._tgt_btns_layout)
            statuses = (self.source_status, self.target_status)
        except AttributeError:
            return
        inner = min(r.geometry().width() for r in rows)
        if inner < 320:
            # 首次显示时布局还没算完（几何是 0/很小），过一会儿再试；
            # 上限几次，避免窗口隐藏时无限重排。
            tries = int(getattr(self, "_path_width_tries", 0)) + 1
            self._path_width_tries = tries
            if tries <= 5:
                QtCore.QTimer.singleShot(40, self._sync_path_widths)
            return
        self._path_width_tries = 0
        need = 0
        for row, btn_row, status in zip(rows, btns, statuses):
            m = row.contentsMargins()
            gaps = row.spacing() * 2         # 输入框-按钮、按钮-stretch(可视作0)-状态
            need = max(need, m.left() + m.right() + gaps
                       + btn_row.sizeHint().width() + status.sizeHint().width())
        width = max(160, inner - need)
        for edit, card in ((self.source_edit, self._src_card), (self.target_edit, self._tgt_card)):
            if edit.minimumWidth() != width:
                edit.setFixedWidth(width)
                # 输入框立即变宽，同帧排好相邻按钮，避免首显或切换语言时重叠。
                card.layout().activate()

    def _list_page_height(self, width):
        """MainTabs 手动摆放页面，外层布局看不到各页的最低高度。"""
        height = 0
        for strip in self._list_strips:
            layout = strip.parentWidget().layout()
            height = max(height, layout.minimumSize().height(), layout.minimumHeightForWidth(width))
        return height

    def _update_window_constraints(self):
        """按三页的内容设置窗口下限，小屏幕上最多占可用区域的 90%。"""
        if not hasattr(self, "_btn_rows") or "log" not in self._btn_rows:
            return
        screen = self.screen() or QtWidgets.QApplication.primaryScreen()
        available = screen.availableGeometry() if screen else QtCore.QRect()
        cap_w = cap_h = float("inf")
        if available.isValid():
            cap_w = max(240, int(available.width() * SCREEN_MARGIN))
            cap_h = max(160, int(available.height() * SCREEN_MARGIN))
        if self._language_size_limit is not None:
            cap_w = min(cap_w, self._language_size_limit.width())
            cap_h = min(cap_h, self._language_size_limit.height())

        content = self._main_content
        margins = content.layout().contentsMargins() + self.list_area.contentsMargins()
        padding = margins.left() + margins.right()
        list_width = max(strip.page_width() for strip in self._list_strips) + padding
        # 路径框由 _sync_path_widths 按窗口定宽。扣除现宽，避免最大化后无法还原。
        widths = [720, self._log_buttons_width() + 90, list_width]
        for row, edit in ((self._source_row_layout, self.source_edit),
                          (self._target_row_layout, self.target_edit)):
            fixed = row.minimumSize().width() - edit.minimumWidth()
            widths.append(max(0, fixed) + 160 + 60)

        # 先假设页面能完整显示。展开提醒时短暂出现的竖条不能反过来触发横条。
        need_w = min(cap_w, max(widths))
        width = max(need_w, self.width())
        pages = self.tabs.pages
        page_h = self._list_page_height(width - padding)
        # 外层布局已经计入旧页高，换成刚量出的三页最大值。
        other_h = content.heightForWidth(width) - pages.minimumHeight()
        need_h = max(700, other_h + page_h)
        if need_h > cap_h:
            scrollbar = self._main_scroll.verticalScrollBar().sizeHint().width()
            need_w = min(cap_w, max(widths) + scrollbar)
            if max(self.height(), cap_h) < need_h:
                page_h = self._list_page_height(max(need_w, self.width()) - padding - scrollbar)
            need_h = cap_h
        if pages.minimumHeight() != page_h:
            pages.setMinimumHeight(page_h)
            # 立即传播给外层，下轮测量时不能再算到旧页高。
            self.tabs.layout().activate()
            self.list_area.layout().activate()
        self.setMinimumSize(need_w, need_h)
        self._sync_path_widths()

    def _reset_window_constraints(self):
        """换屏或主动改变内容布局后，重新按屏幕和内容确定窗口下限。"""
        self._language_size_limit = None
        self._schedule_constraints_recalc()

    def _schedule_constraints_recalc(self):
        """合并连续缩放与滚动条显隐引起的宽度变化，避免在 resizeEvent 里直接改尺寸。"""
        if getattr(self, "_constraints_timer", None) is None:
            t = QtCore.QTimer(self)
            t.setSingleShot(True)
            t.setInterval(0)
            t.timeout.connect(self._update_window_constraints)
            self._constraints_timer = t
        self._constraints_timer.start()

    def _log_buttons_width(self):
        # 日志提示会随可用宽度缩短或隐藏，不参与最小宽度计算。
        info = self._btn_rows["log"]
        buttons = [self._btn_widgets[key] for key in info["keys"]
                   if not self._btn_widgets[key].isHidden()]
        gaps = max(0, len(buttons) - 1) * info["layout"].spacing()
        return sum(button.sizeHint().width() for button in buttons) + gaps

    def _update_log_hint(self):
        hint = getattr(self, "log_hint_label", None)
        row = self._btn_rows.get("log", {}).get("layout") if hasattr(self, "_btn_rows") else None
        if hint is None or row is None:
            return
        try:
            available = self.width() - self._log_buttons_width() - 150
            long_text = tr("双击警告或错误可定位清单项")
            short_text = tr("双击定位问题项")
            long_w = hint.fontMetrics().horizontalAdvance(long_text)
            short_w = hint.fontMetrics().horizontalAdvance(short_text)
            hint.setText(long_text if available >= long_w else short_text)
            hint.setVisible(available >= min(short_w, long_w))
        except Exception:
            pass

    def _resize_log_area(self):
        """日志首选 160px，高窗再分得 45% 的增量，矮窗可让出空间给清单。"""
        log = getattr(self, "log_text", None)
        if log is None:
            return
        extra = max(0, self.height() - 1080)
        height = 160 + min(180, round(extra * 0.45))
        log.set_target_height(height)

    def _open_button_prefs(self):
        from ui.qt_main.buttons import ButtonPrefsDialog, merge_into_config
        dlg = ButtonPrefsDialog(self, self.config.get("buttons_hidden", []),
                                self.config.get("button_order", {}))
        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return
        qt_hidden, qt_order = dlg.values()
        hidden, order = merge_into_config(self.config.get("buttons_hidden", []),
                                          self.config.get("button_order", {}),
                                          qt_hidden, qt_order)
        self.config["buttons_hidden"] = hidden
        self.config["button_order"] = order
        self._apply_button_prefs()
        self.save_config()
        self.toast(tr("🔘 界面按钮已更新"), "ok", key="buttons")

    def _list_lines(self, text_edit):
        """取清单里的有效行(去空行/注释)。"""
        return [x.strip() for x in text_edit.toPlainText().splitlines()
                if x.strip() and not x.strip().startswith("#")]

    def _migration_lists(self):
        """开始迁移时读 config / 其它文件清单（对齐 Tk 的 _start_migration_locked）。

        Tk 会逐行做 _is_safe_path 检查：含 ".." 的 config 路径跳过并弹一句警告，
        其它文件路径只记日志。Qt 之前直接把清单原样交给迁移，等于少了这道闸。
        """
        from core.migrator import _is_safe_path
        configlist, extralist = [], []
        for line in self._list_lines(self.config_text):
            if _is_safe_path(line):
                configlist.append(line)
            else:
                self.log(trp("⚠️ 跳过不安全 config 路径: {0}", line), "WARNING")
                QtWidgets.QMessageBox.warning(
                    self, tr("不安全路径"),
                    trp("Config 清单中的 '{0}' 包含 '..'，已自动跳过。", line))
        for line in self._list_lines(self.extra_text):
            line = line.replace("\\", "/").rstrip("/")
            if not line:
                continue
            if _is_safe_path(line):
                extralist.append(line)
            else:
                self.log(trp("⚠️ 跳过不安全的其它文件路径: {0}", line), "WARNING")
        return configlist, extralist

    def _precheck_pending(self, on):
        """弹自检 / 确认框期间把「开始迁移」正面文案换成「⏳ 等你确认…」（同 Tk）。"""
        try:
            self.start_btn.setText(trp("⏳ 等你确认…") if on else self._start_front_text())
            self.start_btn.update()
        except Exception:
            pass

    def _refresh_badges(self):
        """在页签标题上显示每个清单的条数(同 Tk 的 _refresh_list_badges):
        「🧩 模组清单 52」,数字另画成数据色(见 main_tabs)。

        计数口径也和 Tk 一致:模组清单数所有非空行,config / 其它文件清单跳过 # 注释行。
        """
        try:
            def count(box, skip_comments):
                n = 0
                for ln in box.toPlainText().splitlines():
                    t = ln.strip()
                    if not t or (skip_comments and t.startswith("#")):
                        continue
                    n += 1
                return n
            n_mod = count(self.mod_text, False)
            n_cfg = count(self.config_text, True)
            n_extra = count(self.extra_text, True)
            self.tabs.setTabText(self._mod_tab_index, i18n.trf("🧩 模组清单 {n}", n=n_mod)
                                 if n_mod else tr("🧩 模组清单"))
            self.tabs.setTabText(self._config_tab_index, i18n.trf("⚙️ config 清单 {n}", n=n_cfg)
                                 if n_cfg else tr("⚙️ config 清单"))
            self.tabs.setTabText(self._extra_tab_index, i18n.trf("📦 其它文件 {n}", n=n_extra)
                                 if n_extra else tr("📦 其它文件"))
            self._sync_magnify_buttons()
        except Exception:
            pass

    def _sync_magnify_buttons(self):
        """对应清单为空（不含有效条目，或正在忙态锁定）时禁用「📂 放大查看」按钮。"""
        widgets = getattr(self, "_btn_widgets", {})
        busy = self._is_busy()
        for key, box in (("mod_magnify", self.mod_text), ("cfg_magnify", self.config_text)):
            w = widgets.get(key)
            if w is not None:
                w.setEnabled((not busy) and bool(self._list_lines(box)))

    def _on_tab_changed(self, index):
        """记住当前页签(保存到配置时写回 list_tab)。"""
        self.config["list_tab"] = index

    def _update_world_status(self):
        """实时检测存档是否已存在于源实例的 saves 下。"""
        try:
            if not hasattr(self, "world_status"):
                return
            src = self.source_path
            world = self.world_name
            if not src or not world:
                self._world_color_key = None
                self.world_status.setText("")
                return
            saves = Path(src) / "saves" / world
            exists = saves.is_dir()
            self._world_color_key = "ok_fg" if exists else "warn_fg"
            self._refresh_world_label()
            self._repaint_world_status()
        except Exception:
            pass

    def _refresh_world_label(self):
        key = getattr(self, "_world_color_key", None)
        if key:
            self.world_status.setText(tr("✅ 存档存在") if key == "ok_fg" else tr("⚠️ 源中无此存档"))

    def _repaint_world_status(self):
        key = getattr(self, "_world_color_key", None)
        if key:
            self.world_status.setStyleSheet(f"color: {self.theme[key]};")

    def _browse_source(self):
        """浏览源路径。"""
        path = QtWidgets.QFileDialog.getExistingDirectory(
            self, tr("选择源实例目录"), self.source_path
        )
        if path:
            self.source_edit.setText(path)

    def _copy_target_to_source(self):
        """把目标路径填进源路径(同 Tk 版 copy_target_to_source)。"""
        tgt = self.target_edit.text().strip()
        if not tgt:
            QtWidgets.QApplication.beep()
            self.toast(tr("⚠️ 目标路径为空，无法复制"), "warn")
            return
        self.source_edit.setText(tgt)
        self.toast(tr("已将目标路径复制到源路径"), "ok")

    def _browse_target(self):
        """浏览目标路径。"""
        path = QtWidgets.QFileDialog.getExistingDirectory(
            self, tr("选择目标实例目录"), self.target_path
        )
        if path:
            self.target_edit.setText(path)

    # 状态标签的语义色:颜色由「状态」决定,主题一换就按记住的状态立刻换成新主题的色
    _PATH_STATUS_FG = {"ok": "ok_fg", "fail": "fail_fg", "warn": "warn_fg", "muted": "muted_fg"}

    def _make_path_status(self):
        """路径行右侧的状态图标(✅ / ⚠️ / ❌),详细结论放悬停说明里。"""
        lab = QtWidgets.QLabel("")
        lab.setMinimumWidth(28)
        lab.setAlignment(QtCore.Qt.AlignCenter)
        lab.setFont(fonts.body_font())               # Tk: ("微软雅黑", _FS_BODY) = 10pt
        lab.setProperty("_semantic", "muted")
        return lab

    def _set_path_status(self, label, kind, text, tip):
        label.setProperty("_semantic", kind)
        label.setText(text)
        label.setToolTip(tip)
        self._paint_path_status(label)

    def _paint_path_status(self, label):
        key = self._PATH_STATUS_FG.get(label.property("_semantic"), "muted_fg")
        label.setStyleSheet(f"color: {self.theme.get(key, '#888')};")

    def _repaint_path_status(self):
        """切主题:只按记住的状态换色,不重新扫实例目录(那要几百毫秒)。"""
        for name in ("source_status", "target_status"):
            lab = getattr(self, name, None)
            if lab is not None:
                self._paint_path_status(lab)

    def _validate_paths(self):
        """校验源/目标路径是不是有效的整合包实例,结果挂到两个状态图标上。

        要扫实例目录(模组多的实例要几百毫秒),所以只在路径真的变了时才调,
        切主题只重新上色、不重新校验。
        """
        from core.instance_check import is_valid_instance
        self._path_checks = []
        for label, path, which in ((self.source_status, self.source_path, "源"),
                                   (self.target_status, self.target_path, "目标")):
            try:
                result = is_valid_instance(path) if path else None
            except Exception as e:                      # 校验本身出错不能拖垮输入框
                self._set_path_status(label, "fail", "❌", str(e))
                continue
            self._path_checks.append((label, path, which, result))
        self._refresh_path_labels()

    def _refresh_path_labels(self):
        """缓存只保留本轮两个路径的检查结论，语言切换时重新生成提示。"""
        from core.instance_check import format_status
        for label, path, which, result in self._path_checks:
            self._set_path_status(label, *format_status(path, tr(which), result))

    def _on_source_changed(self, text):
        """源路径变化:更新变量并检测环境+存档状态。"""
        self.source_path = text.strip()
        self._sync_crash_link()
        self._validate_paths()
        self._update_world_status()
        self._mark_config_folders()

    def _on_target_changed(self, text):
        """目标路径变化:更新变量。"""
        self.target_path = text.strip()
        self._sync_crash_link()
        self._validate_paths()

    def _on_world_changed(self, text):
        """存档名变化:更新变量并刷新存档状态。"""
        self.world_name = text.strip()
        self._update_world_status()

    # ---------------- 整合包更新提醒 ----------------
    def _layout_pack_warning(self):
        """展开 = 红条显示、药丸隐藏;收起 = 红条隐藏、药丸显示(同 Tk 版 _pack_warning_layout)。
        收起时的提醒入口由 main_tabs.py 自绘，这里只管显隐。"""
        collapsed = self.pack_warning_bar.is_collapsed()
        self.pack_warning_bar.setVisible(not collapsed)
        self.pack_pill.setVisible(collapsed)

    @QtCore.Slot(bool)
    def _on_pack_warning_collapsed(self, collapsed):
        """收起 / 展开:换摆位,并把形态记进共用的 pack_warning_collapsed。"""
        self._layout_pack_warning()
        self._reset_window_constraints()
        self.config["pack_warning_collapsed"] = bool(collapsed)
        try:
            save_raw_config({"pack_warning_collapsed": bool(collapsed)})
        except Exception:
            pass

    # ---------------- 主界面编辑(对齐 Tk 版 mw_edit.EditMixin) ----------------
    _MIRROR_EDIT_NAMES = {"bigview": "放大查看", "diff": "模组差异"}

    def _edit_locked(self):
        return bool(self._edit_locks)

    def _edit_enabled_for_config(self):
        """写进配置的是「用户的意图」:放大查看 / 模组差异开着时开关被强制关掉,
        这时存盘写的是锁之前的选择,否则下次启动编辑莫名其妙是关的。"""
        if self._edit_locked():
            return bool(self._edit_before_lock)
        return bool(self.edit_enabled)

    def _lists_editable(self):
        """三个清单此刻能不能打字:开关开着,且没有镜像窗口拦着,且不在忙。
        三个原因彼此独立,谁都能让它只读,所以只在这一处算。"""
        return self.edit_enabled and not self._edit_locked() and not self._is_busy()

    def _update_text_states(self):
        ro = not self._lists_editable()
        for name in ("mod_text", "config_text", "extra_text"):
            w = getattr(self, name, None)
            if w is not None:
                w.setReadOnly(ro)

    def _sync_edit_lock(self):
        """把「锁着」画到开关上:灰掉 + 说明写清是哪个窗口拦着;解锁还原。"""
        locks = self._edit_locks
        self.edit_switch.blockSignals(True)
        self.edit_switch.setChecked(self.edit_enabled)
        self.edit_switch.blockSignals(False)
        if locks:
            names = "、".join(tr(self._MIRROR_EDIT_NAMES.get(k, k)) for k in locks)
            self.edit_switch.setText(desc=trp("{0} 开着时不能编辑 · 关掉那个窗口即可恢复", names))
            self.edit_switch.setEnabled(False)
        else:
            self.edit_switch.setText(desc=tr("直接改动清单文字 · 谨慎使用"))
            self.edit_switch.setEnabled(not self._is_busy())

    @QtCore.Slot(bool)
    def _on_edit_switch(self, on):
        self.edit_enabled = bool(on)
        self._update_text_states()
        if self.edit_enabled:
            msg = tr("⚠️ 警告：已启用主界面编辑模式，直接修改清单可能导致数据错误，请谨慎操作！")
            self.log(msg, "WARNING")
            self.toast(msg, "warn", key="edit_mode")
        else:
            self._blur_list_texts()
            self.toast(tr("ℹ️ 主界面编辑模式已关闭，清单恢复只读。"), "info", key="edit_mode")
        self._save_edit_prefs()

    def _lock_edit(self, kind):
        """放大查看 / 模组差异打开:它们手里是打开那一刻的清单快照,还会往回写。
        主界面同时在编辑就是两边改同一份清单、互相盖,所以把编辑关掉并锁住。"""
        if kind not in self._MIRROR_EDIT_NAMES or kind in self._edit_locks:
            return
        if not self._edit_locks:                    # 第一次锁:记住用户原来的选择
            self._edit_before_lock = bool(self.edit_enabled)
        self._edit_locks[kind] = True
        if self.edit_enabled:
            self.edit_enabled = False
            self.toast(trp("ℹ️ {0} 打开期间，主界面编辑已关闭（清单两边同时改会互相盖）。",
                           tr(self._MIRROR_EDIT_NAMES[kind])), "info")
        self._sync_edit_lock()
        self._update_text_states()

    def _unlock_edit(self, kind):
        """窗口关了:解锁;最后一个也关了,把编辑状态还回用户原来的选择。幂等。"""
        if kind not in self._edit_locks:
            return
        del self._edit_locks[kind]
        if not self._edit_locks:
            before, self._edit_before_lock = bool(self._edit_before_lock), None
            if before and not self.edit_enabled:
                self.edit_enabled = True
                self.toast(tr("ℹ️ 清单窗口都关了，主界面编辑恢复成「开」。"), "info")
        self._sync_edit_lock()
        self._update_text_states()
        self._save_edit_prefs()

    def _blur_list_texts(self):
        """三个清单失焦:清掉选区、焦点收回主窗口(描边跟着灭)。

        注意别让视图跟着光标跑:setTextCursor 会让 QTextEdit 把光标滚回可见区,
        用户已经滚到别处时,看起来就是「点一下别处,清单自己乱滚」。

        光把位置写回去还不够:valueChanged 是直连 ListProgress 的,先发「跳到 4」
        再发「回到 899」,进度条按前者**瞬时吸附**到底(只画 5px),再花约 280ms
        缓动涨回来 —— 用户看到的就是「点空白处,清单下的进度条抖一下」。
        所以这整段要挡住滚动条信号,让进度条根本收不到这次往返。
        """
        for name in ("mod_text", "config_text", "extra_text"):
            w = getattr(self, name, None)
            if w is None:
                continue
            vb = w.verticalScrollBar()
            hb = w.horizontalScrollBar()
            vy, hx = vb.value(), hb.value()
            # 屏蔽必须留引用:只写 QtCore.QSignalBlocker(vb) 会被立刻回收、等于没屏
            guards = (QtCore.QSignalBlocker(vb), QtCore.QSignalBlocker(hb))
            try:
                cur = w.textCursor()
                cur.clearSelection()
                w.setTextCursor(cur)
                vb.setValue(vy)      # 还原滚动位置,别让视图跳到光标处
                hb.setValue(hx)
            finally:
                del guards           # 出作用域即解除屏蔽
            w.clearFocus()           # 焦点与信号无关,放屏蔽外
        self.setFocus()

    def _save_edit_prefs(self):
        self.config["edit_enabled"] = self._edit_enabled_for_config()
        self.config["blank_exit_edit"] = bool(self.blank_exit_edit)
        try:
            save_raw_config({"edit_enabled": self.config["edit_enabled"],
                             "blank_exit_edit": self.config["blank_exit_edit"]})
        except Exception:
            pass

    # 「有意图的交互」控件:点它们不算点空白(按钮 / 输入框 / 勾选框 / 下拉框 / 滚动条 / 页签 / 表格…)
    _INTERACTIVE = (QtWidgets.QAbstractButton, QtWidgets.QLineEdit, QtWidgets.QComboBox,
                    QtWidgets.QAbstractSpinBox, QtWidgets.QAbstractSlider,
                    QtWidgets.QTabBar, QtWidgets.QAbstractItemView, QtWidgets.QMenu,
                    SwitchRow, _TabBarTypes)

    def _is_blank_click_target(self, w):
        """点到的控件算不算「空白」:三个清单本身、交互控件、日志框都不算。"""
        node = w
        while node is not None:
            if node in (self.mod_text, self.config_text, self.extra_text):
                return False                     # 正是要继续编辑的地方
            if isinstance(node, self._INTERACTIVE):
                return False
            node = node.parentWidget()
        return True

    # ---------------- 按钮音效(utils.sfx 是纯 ctypes + 线程,不碰 tkinter,Qt 进程可直接用) ----------------
    def _init_sfx(self):
        """读 sfx_on / sfx_hover / sfx_press(与 Tk 同键);窗口起来后再预热,别抢启动。"""
        try:
            from utils import sfx
            sfx.设置(enabled=bool(self.config.get("sfx_on", False)),
                     hover=str(self.config.get("sfx_hover") or ""),
                     press=str(self.config.get("sfx_press") or ""))
            if self.config.get("sfx_on", False):
                QtCore.QTimer.singleShot(400, sfx.预热)
        except Exception:
            pass

    def _apply_sfx_setting(self, on):
        """设置里开关音效:立即生效;开着但文件找不到就提醒一句(同 Tk _toggle_sfx)。"""
        self.config["sfx_on"] = bool(on)
        try:
            from utils import sfx
            sfx.设置(enabled=bool(on),
                     hover=str(self.config.get("sfx_hover") or ""),
                     press=str(self.config.get("sfx_press") or ""))
            if on:
                sfx.预热()
                if not sfx.可用():
                    self.toast(tr("⚠ 音效文件不存在，换个路径或先关掉"), "warn")
        except Exception:
            pass

    def _play_press_if_button(self, obj):
        """点中任何按钮(含「开始迁移」那颗翻转按钮)播一声 press;被禁用的按钮不响。
        sfx.play 只入队、立刻返回,在主线程调用是安全的。"""
        w = obj
        while w is not None and not isinstance(w, QtWidgets.QAbstractButton):
            w = w.parentWidget()
        if w is None or not w.isEnabled():
            return
        if isinstance(w, QtWidgets.QCheckBox) or isinstance(w, QtWidgets.QRadioButton):
            return                          # Tk 里开关 / 勾选不响,只有渐变按钮响
        try:
            from utils import sfx
            sfx.play("press")
        except Exception:
            pass

    def eventFilter(self, obj, ev):
        # ⚠ 一次物理点击会被 Qt 依次送给「被点的控件」和它的每一层祖先(没人接受的鼠标事件
        # 沿父链上冒,每一层收到的是一份拷贝),应用级过滤器因此会看到同一次点击好几遍。
        # 点到清单里的字,祖先们(页签容器、中央控件、主窗口)单独看都是「空白」,逐个判定
        # 就会把清单失焦。冒泡是在同一次分发里同步完成的,而且只会送给被点控件的祖先,
        # 所以:记住第一个收到的控件,事件循环转一圈之前,送给它祖先的都是重复投递,跳过。
        kind = ev.type()
        if kind == QtCore.QEvent.MouseButtonPress and isinstance(obj, QtWidgets.QWidget):
            origin = self._press_origin
            if origin is not None and self._is_ancestor(obj, origin):
                return super().eventFilter(obj, ev)
            self._press_origin = obj
            QtCore.QTimer.singleShot(0, self._clear_press_origin)
            self._on_real_press(obj)
        elif kind == QtCore.QEvent.LayoutRequest and obj is self._main_content:
            # 页高、提醒条等的变化要等布局更新后才反映在内容的最小高度里。
            self._schedule_constraints_recalc()
        elif kind == QtCore.QEvent.Polish and isinstance(obj, QtWidgets.QMenu):
            from ui.qt_main.popup_backdrop import prepare_menu
            prepare_menu(obj)
        elif kind == QtCore.QEvent.Show and isinstance(obj, (QtWidgets.QDialog, QtWidgets.QMenu)):
            # 复用应用现有过滤器，兼顾临时创建的消息框及嵌套对话框。
            from ui.qt_main.popup_backdrop import on_show
            on_show(obj)
        elif (kind in (QtCore.QEvent.StyleChange, QtCore.QEvent.Resize)
              and isinstance(obj, QtWidgets.QLabel) and obj.windowType() == QtCore.Qt.ToolTip):
            look.decorate_tooltip(obj, self)
        return super().eventFilter(obj, ev)

    @staticmethod
    def _is_ancestor(maybe_ancestor, widget):
        w = widget.parentWidget()
        while w is not None:
            if w is maybe_ancestor:
                return True
            w = w.parentWidget()
        return False

    def _clear_press_origin(self):
        self._press_origin = None

    def _on_real_press(self, obj):
        self._play_press_if_button(obj)
        # 点窗口空白处 = 清单文本框失焦(只失焦,不去翻「主界面编辑」那个总开关——
        # 那个开关是用户的意图,点一下背景就被顺手关掉是错的;同 Tk 版 _on_blank_click)
        if (self.edit_enabled and self.blank_exit_edit and obj.window() is self
                and self._is_blank_click_target(obj)):
            self._blur_list_texts()

    # ---------------- 忙态锁定(对齐 Tk 版 mw_lock._refresh_busy_state / _set_edit_lock) ----------------
    # 这些「操作类」按钮在忙的时候一律置灰;「开始迁移」不在其中(单独处理)
    _BUSY_LOCKED_KEYS = (
        "history", "add_mods", "changelog", "scan_diff", "mod_magnify", "clear_mods",
        "check_mods", "add_cfg_dir", "add_cfg_file", "cfg_magnify", "clear_cfg",
        "check_cfg", "add_extra_options", "add_extra_preset", "add_extra_dir", "add_extra_file",
        "clear_extra", "check_extra", "log_clear",
    )

    def _is_busy(self):
        """迁移 / 扫描 / 开始前倒计时 / 历史窗口里的回滚,任何一个在跑都算忙。"""
        return bool(self.busy_task_name())

    def _refresh_busy_state(self):
        """忙的时候:操作按钮全灰、路径框 / 存档名 / 清单只读、设置和主题按钮也灰;
        闲下来原样恢复。可以重复调,幂等。

        「开始迁移」单独处理:倒计时期间保持可点(再点一下 = 取消),
        迁移 / 准备期间由迁移流程自己管它(背面红 + 不可点),这里不碰。
        迁移跑完后日志框里的双击定位、放大查看(只读窗口)不受影响。
        """
        busy = self._is_busy()
        widgets = getattr(self, "_btn_widgets", {})
        for key in self._BUSY_LOCKED_KEYS:
            w = widgets.get(key)
            if w is not None:
                w.setEnabled(not busy)
        self._sync_magnify_buttons()
        self.tabs.set_locked(busy and not self._migration_running)
        # ↑ 迁移期间**页签可以切**(用户要求:迁移时想翻到别的清单看)。注意这只是
        # 「切页」放开了:清单本身仍然只读、操作类按钮仍然禁用,那是下面几段各自在管的
        # 另一件事,别一起放开。Tk 锁页签的唯一理由是「切到还没建过的页要现建整页
        # (377 个卡片会卡好几秒)」,而 Qt 这三页启动时就全建好了,没有那条理由;
        # 快照的冷启动成本在迁移一开始就预热掉了(见 _begin_prepare)。
        # 扫描 / 历史窗回滚 / 倒计时不在这条豁免里,照旧锁住。

        for name in ("settings_btn", "theme_btn", "apply_pill", "restore_pill", "crash_btn",
                     "chunk_btn"):
            w = getattr(self, name, None)
            if w is not None:
                w.setEnabled(not busy)
        # 源/目标路径卡里的「诊断这个实例的崩溃 ›」在忙态要和顶栏那颗一起灰掉，
        # 否则几个入口行为不一致（顶栏点不动、链接还能点）。
        for link_attr, path_attr in (("crash_link", "source_path"),
                                     ("target_crash_link", "target_path")):
            _clink = getattr(self, link_attr, None)
            if _clink is not None and hasattr(_clink, "set_path_available"):
                _clink.set_path_available("" if busy else getattr(self, path_attr, ""))
        for name in ("source_edit", "target_edit", "world_edit"):
            w = getattr(self, name, None)
            if w is not None:
                w.setReadOnly(busy)
        self._update_text_states()
        self._sync_edit_lock()
        for name in ("src_browse_btn", "tgt_browse_btn"):
            w = getattr(self, name, None)
            if w is not None:
                w.setEnabled(not busy)
        for w in getattr(self, "_path_btns", {}).values():
            w.setEnabled(not busy)
        if getattr(self, "_conflict_seg", None) is not None:
            self._conflict_seg.setEnabled(not busy)   # 同下:迁移中改策略会和正在跑的那次对不上
        # 倒计时期间开始按钮要能点(取消),其余忙态由迁移流程管;空闲时一定是可点的
        if getattr(self, "_countdown_timer", None) is not None:
            self.start_btn.setEnabled(True)
        elif not self._migration_running:
            self.start_btn.setEnabled(not (self._scanning or busy))
        self._refresh_fail_button()
    def _on_dry_run_toggled(self, checked):
        """模拟运行开关。"""
        self.dry_run = checked
        btn = getattr(self, "start_btn", None)
        if btn is not None and hasattr(btn, "set_dry_run"):
            btn.set_dry_run(checked)        # 正面换黄 / 换回绿
        # 模拟运行的正/背面文案同 Tk:「🚀 模拟运行」/「⏳ 模拟中...」
        self._sync_start_texts()
        self.toast(tr("🧪 模拟运行已开启:只预览,不改动任何文件") if checked
                   else tr("⚠️ 模拟运行已关闭:下次迁移会真正复制文件"),
                   "info" if checked else "warn", key="dry_run")

    def _on_overwrite_toggled(self, checked):
        """覆盖模组开关。"""
        self.overwrite_mods = checked
        self.toast(tr("覆盖同名模组:开") if checked else tr("覆盖同名模组:关"),
                   "info", key="overwrite")

    # ---------------- 消息(吐司) / 消息中心 ----------------
    def toast(self, text, level="info", ms=None, key=None):
        """统一的操作反馈入口(对齐 Tk 版 MigrationGUI.toast 的签名)。

        右下角浮层卡片(ui/qt_main/toast.py,规则同 Tk 版),同时记进消息中心。
        level: ok / info / warn / error;key 相同的消息原地更新,不新增卡片。
        配置键 toast_on 关掉后只记进消息中心,不弹卡片。
        """
        msg = str(text or "").strip()
        if not msg:
            return
        level = {"warning": "warn", "err": "error"}.get(level, level)
        store = getattr(self, "_msg_store", None)
        if store is not None:
            try:
                store.add(msg, level, key=key)
            except Exception:
                pass
            dock = getattr(self, "_msg_dock", None)
            if dock is not None and dock.isVisible() and not dock.closing:
                dock.refresh(keep_position=True)
                store.标记已读()
            self._refresh_msg_badge()
        if not bool(self.config.get("toast_on", True)):
            return
        host = getattr(self, "_toast_host", None)
        if host is None:
            try:
                from ui.qt_main.toast import ToastHost
                host = self._toast_host = ToastHost(self, self.theme)
            except Exception:
                host = self._toast_host = False
        if host:
            host.show(msg, level, ms=ms, key=key)
        # 吐司建不出来就只留在消息中心:Tk 没有状态栏,Qt 也不再造一条(底栏是自己的 BottomBar)

    def _refresh_msg_badge(self):
        bell = getattr(self, "msg_bell", None)
        if bell is None:
            return
        store = getattr(self, "_msg_store", None)
        n = int(getattr(store, "未读", 0) or 0)
        if n > 1:
            from ui.qt_main.messages import _分组
            n = sum(row["未读"] for row in _分组(store.全部()))
        bell.setText(("🔔 %d" % n) if n else "🔔")
        color = self.theme.get("warn_fg", "#ffa000") if n else self.theme.get("muted_fg", "#888")
        bell.setStyleSheet(f"color: {color}; border: none; padding: 0 6px;")

    def toggle_message_center(self):
        store = getattr(self, "_msg_store", None)
        if store is None:
            return
        dock = getattr(self, "_msg_dock", None)
        if dock is None:
            from ui.qt_main.messages import MessageDock
            dock = MessageDock(self, store, self.theme,
                               close_on_outside_click=bool(
                                   self.config.get("msg_click_outside_close", False)))
            dock.set_bell(getattr(self, "msg_bell", None))
            self._msg_dock = dock
        dock.toggle()

    # ---------------- 网络状态 ----------------
    def _probe_network(self):
        """子线程跑 TCP 探测(DNS+连接可能要几秒),结果用 invokeMethod 排回主线程。"""
        if self._net_probe_running:
            return
        self._net_probe_running = True

        def task():
            import json as _json
            try:
                from ui import mw_net
                res = mw_net.probe()
                try:
                    mw_net.record(res)
                except Exception:
                    pass
            except Exception:
                res = {}
            try:
                QtCore.QMetaObject.invokeMethod(
                    self, "_on_net_result", QtCore.Qt.QueuedConnection,
                    QtCore.Q_ARG(str, _json.dumps(res)))
            except RuntimeError:
                pass            # 窗口已经销毁（关窗时探测还没回来），结果没地方投递
        threading.Thread(target=task, daemon=True).start()

    # ---------------- 网络浮标 + 延迟曲线 ----------------
    def _sync_net_float(self):
        """启动、设置页和图钉共用同一条路径，开关始终反映实际浮标状态。"""
        want = bool(self.config.get("net_float_on", False))
        try:
            self._apply_net_float(want)
        except Exception as e:
            self.log(trp("❌ 切换浮标失败：{0}", e), "ERROR")
        enabled = self._net_float is not None
        self.config["net_float_on"] = enabled
        self.bottom_bar.pin_btn.setChecked(enabled)
        switch = getattr(getattr(self, "_settings_dlg", None), "float_switch", None)
        if switch is not None and switch.isChecked() != enabled:
            switch.setChecked(enabled)
        if enabled != want:
            self.toast(tr("⚠️ 浮标打不开，详见日志"), "warn")
        return enabled == want

    def _apply_net_float(self, want):
        """按配置开关或原位调整浮标，换尺寸不重建从属窗口。"""
        try:
            size = max(40, min(96, int(self.config.get("net_float_size", 56))))
        except Exception:
            size = 56
        cur = getattr(self, "_net_float", None)
        if cur is not None and not want:
            cur.close()
            cur.deleteLater()
            self._net_float = cur = None
        if want and cur is None:
            from ui.qt_main.net_float import NetFloat
            rel = (self.config.get("net_float_x", -1), self.config.get("net_float_y", -1))
            try:
                rel = (int(rel[0]), int(rel[1]))
            except Exception:
                rel = None
            f = NetFloat(self, size=size, rel=rel,
                         dock=bool(self.config.get("net_float_dock", True)),
                         edge_fx=bool(self.config.get("float_edge_fx", True)),
                         shadow=bool(self.config.get("net_float_shadow", True)))
            f.clicked.connect(self._open_net_chart)
            f.moved.connect(self._on_float_moved)
            last = getattr(self, "_net_last", None)
            if last is not None:
                f.update_state(last)
            self._net_float = f
        elif cur is not None:
            rel = cur.set_size(size)
            if rel is not None:
                self.config["net_float_x"], self.config["net_float_y"] = rel
            cur.set_dock_enabled(bool(self.config.get("net_float_dock", True)))
            cur.set_edge_fx(bool(self.config.get("float_edge_fx", True)))
            cur.set_shadow(bool(self.config.get("net_float_shadow", True)))

    @QtCore.Slot(int, int)
    def _on_float_moved(self, dx, dy):
        self.config["net_float_x"] = int(dx)
        self.config["net_float_y"] = int(dy)
        try:
            save_raw_config({"net_float_x": int(dx), "net_float_y": int(dy)})
        except Exception:
            pass

    def _toggle_net_float(self):
        """只有浮标切换成功才写入配置。"""
        want = self._net_float is None
        self.config["net_float_on"] = want
        if not self._sync_net_float():
            return
        try:
            save_raw_config({"net_float_on": want})
        except Exception:
            pass
        self.toast(tr("📌 桌面浮标已显示（单击看曲线，按住拖动换位置）") if want
                   else tr("📌 桌面浮标已关闭"), "ok", key="net_float")

    def _open_net_chart(self):
        dlg = getattr(self, "_net_chart", None)
        if dlg is not None:
            if dlg.isVisible():
                dlg.hide()            # 再点一次 = 关(同 Tk 版的"三态点击"简化版)
                return
            dlg.show()
            dlg.raise_()
            dlg.activateWindow()
            return
        from ui.qt_main.net_float import NetChartDialog
        dlg = NetChartDialog(self, self.theme)
        self._net_chart = dlg
        dlg.show()

    @QtCore.Slot(str)
    def _on_net_result(self, payload):
        import json as _json
        self._net_probe_running = False
        try:
            res = _json.loads(payload) or {}
        except Exception:
            res = {}
        self._net_last = res
        f = getattr(self, "_net_float", None)
        if f is not None:
            f.update_state(res)
        self._refresh_network_label()

    def _refresh_network_label(self):
        res = self._net_last
        state, text = platform_status(res)
        key = "muted_fg" if res is None else state + "_fg"
        self._net_color_key = key
        hint = tr("点击查看模组平台连接延迟")
        if res is not None:
            details = "\n".join(
                "%s:%s" % (k, ("%d ms" % v) if v is not None else tr("不通")) for k, v in res.items())
            hint = "\n".join((details or text, hint))
        self.net_label.setToolTip(hint)
        self.bottom_bar.set_network_status(text, key)

    def _import_changelog(self):
        """粘贴整合包变更日志 → 提取 Added/Updated 模组 → 替换模组清单(同 Tk 版)。"""
        from core.changelog import extract_mods
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(tr("从变更日志提取模组清单"))
        fit_window(dlg, 560, 420, 800, 600)
        v = QtWidgets.QVBoxLayout(dlg)
        v.addWidget(QtWidgets.QLabel(
            tr("请粘贴完整的变更日志文本(包含 'Added mods:' 和 'Updated mods:' 部分):")))
        box = SmoothTextEdit()
        box.setAcceptRichText(False)   # 只收纯文本;下面用的是 toPlainText()
        v.addWidget(box, 1)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(Scenery("camp", self.theme), 1)
        go = QtWidgets.QPushButton(tr("提取并应用"))
        cancel = QtWidgets.QPushButton(tr("取消"))
        row.addWidget(go)
        row.addWidget(cancel)
        v.addLayout(row)
        cancel.clicked.connect(dlg.reject)

        def apply():
            added, updated = extract_mods(box.toPlainText())
            if not added and not updated:
                QtWidgets.QMessageBox.warning(dlg, tr("无结果"), tr("未能提取到模组文件名"))
                return
            mods = added
            if updated:
                r = QtWidgets.QMessageBox.question(
                    dlg, tr("发现 Updated mods"),
                    trp("已提取到 {0} 个 Added 模组,{1} 个 Updated 模组。\n"
                        "是否将 Updated 模组也添加到复制清单中?\n\n"
                        "「是」→ 全部添加\n「否」→ 只添加 Added 模组\n「取消」→ 不添加",
                        len(added), len(updated)),
                    QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No
                    | QtWidgets.QMessageBox.Cancel)
                if r == QtWidgets.QMessageBox.Cancel:
                    return
                if r == QtWidgets.QMessageBox.Yes:
                    mods = added + updated
            if not mods:
                QtWidgets.QMessageBox.information(dlg, tr("提示"), tr("未添加任何模组"))
                return
            self._replace_text(self.mod_text, "\n".join(mods))
            self._refresh_badges()
            self.save_config()
            self.log(trp("从变更日志中提取了 {0} 个模组(Added: {1}, Updated: {2})",
                         len(mods), len(added), len(updated)), "OK")
            dlg.accept()

        go.clicked.connect(apply)
        dlg.exec()

    # ---------------- 清空 / 检查是否存在 ----------------
    def _clear_list(self, box):
        """清空走 _replace_text,所以 Ctrl+Z 能撤回来(Qt 的 clear() 会清掉撤销栈)。"""
        if not box.toPlainText().strip():
            return
        self._replace_text(box, "")
        self.toast(tr("🗑️ 已清空(Ctrl+Z 可撤销)"), "info")

    def _replace_text(self, box, text):
        """整段替换文本但**保留撤销栈**:setPlainText 会清空撤销历史,
        用光标 select-all + insertText 则是一次可撤销的编辑。"""
        cur = QtGui.QTextCursor(box.document())
        cur.beginEditBlock()
        cur.select(QtGui.QTextCursor.Document)
        cur.insertText(text)
        cur.endEditBlock()
        box.setExtraSelections([])
        self._refresh_badges()

    _MARK_ROLE = QtGui.QTextFormat.UserProperty + 1

    def _mark_formats(self):
        formats = {}
        for state, color in self._check_mark_colors().items():
            fmt = QtGui.QTextCharFormat()
            fmt.setProperty(self._MARK_ROLE, state)
            fmt.setForeground(QtGui.QColor(color))
            if state != "ok":
                bg = QtGui.QColor(color)
                bg.setAlpha(40)
                fmt.setBackground(bg)
            formats[state] = fmt
        return formats

    def _refresh_check_colors(self):
        formats = self._mark_formats()
        for box in (self.mod_text, self.config_text, self.extra_text):
            if not box.property("_check_marks_hooked"):
                continue
            selections = box.extraSelections()
            for sel in selections:
                state = sel.format.property(self._MARK_ROLE)
                if state in formats:
                    sel.format = formats[state]
            box.setExtraSelections(selections)

    def _set_check_marks(self, box, rows):
        formats = self._mark_formats()
        sels = []
        doc = box.document()
        for line_no, state in rows:
            block = doc.findBlockByNumber(line_no)
            if block.isValid():
                sel = QtWidgets.QTextEdit.ExtraSelection()
                cur = QtGui.QTextCursor(block)
                cur.select(QtGui.QTextCursor.LineUnderCursor)
                sel.cursor = cur
                sel.format = formats[state]
                sels.append(sel)
        box.setExtraSelections(sels)
        if not box.property("_check_marks_hooked"):
            box.textChanged.connect(self._clear_check_marks)
            box.setProperty("_check_marks_hooked", True)

    def _check_list(self, kind):
        """检查清单条目在源实例里是否存在:逐行上色(存在=绿,缺失=红,重复=黄)。"""
        from core.list_check import check
        if kind == "config":
            self._mark_config_folders()         # 先把文件夹条目补上 /,高亮和重复判定才一致
        box = {"mods": self.mod_text, "config": self.config_text,
               "extra": self.extra_text}[kind]
        label = {"mods": tr("模组"), "config": tr("config"), "extra": tr("其它文件")}[kind]
        r = check(kind, self.source_path, box.toPlainText())
        err = r.get("error")
        if err == "no_source":
            self.toast(tr("⚠️ 请先选择源整合包实例根目录"), "warn")
            return
        if err == "no_dir":
            self.log(trp("❌ 源目录不存在:{0}", r.get("dir", "")), "ERROR")
            self.toast(trp("❌ 源目录不存在:{0}", r.get("dir", "")), "warn")
            return
        if err == "empty":
            self.toast(trp("⚠️ 当前{0}清单为空", label), "warn")
            return

        self._set_check_marks(box, r["rows"].items())

        self.log(trp("🔎 {0}清单检查:存在 {1} · 缺失 {2} · 重复 {3}",
                     label, r["ok"], r["missing"], r["dup"]),
                 "WARNING" if (r["missing"] or r["dup"]) else "OK")
        for name in r["missing_names"][:30]:
            self.log("  - " + name, "ERROR")
        if len(r["missing_names"]) > 30:
            self.log(trp("  … 另有 {0} 条缺失未列出", len(r["missing_names"]) - 30), "WARNING")
        self.toast(trp("🔎 存在 {0} · 缺失 {1} · 重复 {2}", r["ok"], r["missing"], r["dup"]),
                   "warn" if r["missing"] else "ok")

    @QtCore.Slot()
    def _clear_check_marks(self):
        box = self.sender()
        if isinstance(box, QtWidgets.QTextEdit) and box.property("_check_marks_hooked"):
            box.setExtraSelections([])
            box.textChanged.disconnect(self._clear_check_marks)
            box.setProperty("_check_marks_hooked", False)

    def _expand_dropped_jars(self, paths):
        """把拖进来的东西摊平成 jar 列表。返回 (jar 路径列表, 文件夹数, 被忽略的文件数)。

        拖一整个文件夹(最常见:直接把 mods 目录拖过来)只摊平它里面那一层的 *.jar。
        """
        jars, dirs, ignored = [], 0, 0
        for raw in paths:
            p = Path(raw)
            try:
                if p.is_dir():
                    dirs += 1
                    jars.extend(sorted(q for q in p.glob("*.jar") if q.is_file()))
                elif p.suffix.lower() == ".jar":
                    jars.append(p)
                else:
                    ignored += 1
            except OSError:
                ignored += 1
        return jars, dirs, ignored

    def _append_mods(self, paths):
        """把若干 .jar 追加进模组清单(按文件名不分大小写去重),并顺手把旧的
        「整条路径」行收成文件名。返回实际新增了几个。走 _replace_text,Ctrl+Z 能撤回。"""
        from core.list_ops import merge_mods
        text, added, tidied = merge_mods(self.mod_text.toPlainText(), paths)
        if text != self.mod_text.toPlainText():
            self._replace_text(self.mod_text, text)
        if tidied:
            self.toast(trp("🧹 顺手整理了 {0} 行重复/带路径的旧条目", tidied), "ok")
        if added:
            self.log(trp("{0}:已添加 {1} 条", tr("模组清单"), len(added)), "INFO")
            self.toast(trp("✅ 已添加 {0} 个模组", len(added)), "ok")
        return len(added)

    def _drop_mods(self, paths):
        """拖进模组清单:jar 取文件名;文件夹(比如整个 mods)展开里面的 jar。
        一个都没加成时要说明为什么,不能悄悄没反应。"""
        jars, dirs, ignored = self._expand_dropped_jars(paths)
        added = self._append_mods(jars)
        if added:
            if dirs:
                self.toast(trp("📂 从文件夹里加了 {0} 个模组", added), "ok")
            return
        if not jars and ignored:
            self.toast(trp("⚠️ 只认 .jar 文件（收到 {0} 个其它文件）", ignored), "warn")
        elif jars:
            self.toast(trp("⚠️ 这几个模组已经在清单里了（{0} 个）", len(jars)), "warn")
        elif dirs:
            self.toast(trp("⚠️ 文件夹里没找到 .jar（{0} 个文件夹）", dirs), "warn")
        else:
            self.log(tr("⚠️ 拖入的内容里没有 .jar 文件"), "WARNING")

    def _add_mods(self):
        """添加模组:打开文件对话框选 jar,默认定位到源实例的 mods 目录。"""
        start = self.source_path
        if start:
            mods_dir = Path(start) / "mods"
            start = str(mods_dir if mods_dir.is_dir() else start)
        files, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, tr("选择模组文件"), start, tr("Jar文件 (*.jar)"))
        if not files:
            return
        added = self._append_mods(files)
        if not added:
            self.toast(tr("所选模组已在清单中，未新增。"), "warn")

    # ---------------- config / 其它文件清单的添加(路径转成相对路径) ----------------
    def _rel_under(self, base, path):
        """path 相对 base 的路径(正斜杠);不在 base 下返回 None。"""
        try:
            rel = Path(path).resolve().relative_to(Path(base).resolve())
        except Exception:
            return None
        s = rel.as_posix().strip("/")
        if not s or s == ".":
            return None
        try:
            from core.migrator import _is_safe_path
            if not _is_safe_path(s):
                return None
        except Exception:
            pass
        return s

    def _append_lines(self, text_edit, items, label):
        """往清单末尾追加(去重),返回实际加了几条。"""
        cur = self._list_lines(text_edit)
        have = set(cur)
        new = [x for x in items if x and x not in have]
        if not new:
            return 0
        text = text_edit.toPlainText().rstrip()
        self._replace_text(text_edit, (text + "\n" if text else "") + "\n".join(new))
        self._refresh_badges()
        self.log(trp("{0}:已添加 {1} 条", label, len(new)), "INFO")
        self.toast(trp("➕ {0}:已添加 {1} 条", label, len(new)), "ok")
        return len(new)

    def _add_paths_to(self, which, paths):
        """which: "config" / "extra"。paths 是绝对路径;转相对路径后加进清单。

        文件夹条目末尾带 `/` 与文件区分;去重按去掉末尾 `/`、不分大小写比,所以 `jei` 和 `jei/` 算同一条。
        返回实际加了几条。
        """
        if not self.source_path:
            QtWidgets.QMessageBox.warning(self, tr("提示"), tr("请先选择源实例目录"))
            return 0
        base = Path(self.source_path) / "config" if which == "config" else Path(self.source_path)
        text_edit = self.config_text if which == "config" else self.extra_text
        label = tr("config 清单") if which == "config" else tr("其它文件")
        ok, bad = [], []
        for p in paths:
            rel = self._rel_under(base, p)
            if rel and (base / rel).is_dir():
                rel += "/"
            (ok if rel else bad).append(rel or str(p))
        if bad:
            self.log(trp("⚠️ 有 {0} 项不在 {1} 下,已跳过:{2}", len(bad), str(base),
                         "、".join(Path(b).name for b in bad[:5])), "WARNING")
        from core.list_ops import entry_key
        have = {entry_key(x) for x in self._list_lines(text_edit)}
        fresh = []
        for x in ok:
            if entry_key(x) not in have:
                have.add(entry_key(x))
                fresh.append(x)
        added = self._append_lines(text_edit, fresh, label)
        if not added and ok and not bad:
            self.toast(tr("ℹ️ 所选内容均已在清单中，未重复添加"), "info")
        return added

    def _mark_config_folders(self):
        """config 清单里指向文件夹的条目补上末尾 `/`(便于和文件区分,也让存在性高亮/重复判定一致)。

        只在内容载入、源路径变化、检查之前这些安全时机调,不逐键改写,免得和用户输入、撤销打架。
        放大查看 / 模组差异开着时清单是镜像,不动它。
        """
        if getattr(self, "_edit_locks", None):
            return
        if not self.source_path:
            return
        from core.list_ops import mark_config_folders
        cur = self.config_text.toPlainText()
        new, changed = mark_config_folders(Path(self.source_path) / "config", cur)
        if changed and new != cur:
            self._replace_text(self.config_text, new)

    def _pick_folders_into(self, which):
        """「📁 添加文件夹」:树形多选,一次勾多个。"""
        if not self.source_path:
            self.toast(tr("⚠️ 请先选择源整合包实例根目录"), "warn")
            return
        base = Path(self.source_path) / "config" if which == "config" else Path(self.source_path)
        if not base.is_dir():
            msg = (trp("❌ 源 config 目录不存在：{0}", base) if which == "config"
                   else trp("❌ 源整合包目录不存在：{0}", base))
            self.log(msg, "ERROR")
            self.toast(msg, "warn")
            return
        from ui.qt_main.folder_picker import pick_folders
        title = (tr("选择 config 下的文件夹（可多选）") if which == "config"
                 else tr("请选择要一起带走的文件夹（相对整合包根目录，可多选）"))
        rels = pick_folders(self, base, title)
        if not rels:
            return
        self._add_paths_to(which, [str(base / r) for r in rels])

    def _add_config_dir(self):
        self._pick_folders_into("config")

    def _add_config_files(self):
        start = str(Path(self.source_path) / "config") if self.source_path else ""
        files, _ = QtWidgets.QFileDialog.getOpenFileNames(self, tr("选择 config 下的文件"), start)
        if files:
            self._add_paths_to("config", files)

    def _add_extra_dir(self):
        self._pick_folders_into("extra")

    def _add_extra_files(self):
        files, _ = QtWidgets.QFileDialog.getOpenFileNames(self, tr("选择要带走的文件"),
                                                          self.source_path)
        if files:
            self._add_paths_to("extra", files)

    def _add_extra_rel(self, rel):
        """一键加一个相对整合包根目录的条目(源里没有就拒绝,和 Tk 版一致)。"""
        if not self.source_path:
            QtWidgets.QMessageBox.warning(self, tr("提示"), tr("请先选择源实例目录"))
            return
        if not (Path(self.source_path) / rel).exists():
            QtWidgets.QMessageBox.warning(self, tr("提示"),
                                          trp("源实例里没有 {0},没有加入清单", rel))
            return
        self._append_lines(self.extra_text, [rel], tr("其它文件"))

    def _quick_add_preset(self, entry):
        """「＋ 常用目录」菜单里的一项 → 加进「其它文件」清单(同 Tk 版 _quick_add_extra)。

        先看源实例里到底有没有:没有就别往清单里塞(塞了迁移时也会被跳过,
        只会让人以为「我明明加了」)。已经在清单里的只提示,不重复加。
        返回实际加了几条(0 或 1)。
        """
        from core.extra_presets import describe, norm_entry
        if not self.source_path:
            self.toast(tr("⚠️ 请先选择源整合包目录，再往清单里加东西"), "warn")
            return 0
        if not (Path(self.source_path) / entry.replace("\\", "/").rstrip("/")).exists():
            self.toast(trp("⚠️ 源目录里没有 {0}，没加进清单", entry), "warn")
            return 0
        # ⚠ 去重必须和弹窗上的「✓ 已在清单」用同一个 norm_entry，否则会
        # 「徽章说已在、点一下又添一行」（大小写 / 反斜杠 / 末尾斜杠的差异)
        if norm_entry(entry) in {norm_entry(x) for x in self._list_lines(self.extra_text)}:
            self.toast(trp("ℹ️ {0} 已经在清单里了", entry), "info")
            return 0
        added = self._append_lines(self.extra_text, [entry], tr("其它文件"))
        if added:
            note = describe(entry)
            self.toast(trp("✅ 已把 {0} 加入「其它文件」清单，迁移时会一起带过去（{1}）", entry, note)
                       if note else
                       trp("✅ 已把 {0} 加入「其它文件」清单，迁移时会一起带过去", entry), "ok")
        return added

    def _open_extra_preset_menu(self):
        """「＋ 常用目录 ▾」:自绘分组卡片(同 Tk ui/preset_menu.py),点一项就写进清单。

        卡片自己负责「✓ 已在清单」徽章:点一项后只刷新徽章、卡片不关,可以连着加。
        再点一次按钮 = 收起。
        """
        from ui.qt_main.preset_menu import PresetMenu, show_preset_menu
        old = self.__dict__.get("_preset_menu")
        if isinstance(old, PresetMenu):
            if old.alive():
                old.close()                     # 再点一次 = 收起
                return
            # ⚠ 同 Tk:弹窗抓着鼠标时,按下那一下先关、松手又落到按钮上。
            # 刚关掉 0.35s 内的这次点击不再重开,否则"点一下开→再点一下"会变成关了又开。
            if old.just_closed(0.35):
                return
            # 守卫已过:旧外壳连同内容一起回收，别让每次开关都多挂一棵控件树
            try:
                old.deleteLater()
            except RuntimeError:
                pass
            self._preset_menu = None
        btn = self.__dict__.get("_btn_widgets", {}).get("add_extra_preset")
        try:
            self._preset_menu = show_preset_menu(
                self, btn, self.theme,
                lambda entry: self._quick_add_preset(entry),
                get_existing=lambda: self._list_lines(self.extra_text))
        except Exception as e:
            # 同 Tk：自绘卡片建不起来（缺图标库、字体异常…）不能让按钮点了没反应，
            # 记一笔再退回系统菜单，功能不至于丢。
            try:
                self.log(trp("⚠️ 常用目录卡片打不开({0})，已退回系统菜单", e), "WARNING")
            except Exception:
                pass
            self._open_extra_preset_menu_native(btn)

    def _open_extra_preset_menu_native(self, btn=None):
        """自绘卡片的兜底：系统 QMenu，一行一项（加进清单的行为不变）。"""
        from core.extra_presets import preset_rows
        menu = QtWidgets.QMenu(self)
        look.style_menu(menu, self.theme)
        for rel, note, already in preset_rows(self._list_lines(self.extra_text)):
            act = menu.addAction("%s   %s%s" % (rel, note, tr("　✅ 已在清单") if already else ""))
            act.triggered.connect(lambda _checked=False, e=rel: self._quick_add_preset(e))
        self._preset_menu = menu
        if btn is not None:
            menu.popup(btn.mapToGlobal(QtCore.QPoint(0, btn.height())))
        else:
            menu.popup(QtGui.QCursor.pos())

    # ---------------- 应用迁移记录(对齐 Tk 版 mw_lists._apply_record / _undo_apply_record) ----------------
    def _snapshot_ui(self):
        """记下当前主界面的可回填状态(路径 / 存档名 / 三个清单原文),给「还原到应用前」用。"""
        return {
            "source": self.source_edit.text(),
            "target": self.target_edit.text(),
            "world": self.world_edit.text(),
            "mods": self.mod_text.toPlainText(),
            "configs": self.config_text.toPlainText(),
            "extras": self.extra_text.toPlainText(),
        }

    def _restore_ui(self, snap):
        """把 `_snapshot_ui()` 存下的状态放回去。清单走 `_replace_text`,所以 Ctrl+Z 还能再退一步。"""
        if not isinstance(snap, dict):
            return False
        try:
            self.source_edit.setText(snap.get("source") or "")
            self.target_edit.setText(snap.get("target") or "")
            self.world_edit.setText(snap.get("world") or "")
            self._replace_text(self.mod_text, snap.get("mods") or "")
            self._replace_text(self.config_text, snap.get("configs") or "")
            self._replace_text(self.extra_text, snap.get("extras") or "")
        except Exception as e:
            self.log(trp("还原应用前状态失败: {0}", str(e)), "ERROR")
            return False
        self._refresh_badges()
        return True

    def _prepare_record(self, rec):
        """预览和回填只使用同一份纯文本数据，和档案对象的可变列表分离。"""
        if not isinstance(rec, dict) or not isinstance(rec.get("lists"), dict):
            self.toast(tr("⚠ 这份档案读不出来"), "warn")
            return None
        record = {k: v for k in ("source", "target", "world", "time", "mode")
                  if isinstance(v := rec.get(k), str) and v.strip()}
        lists = {}
        for key in ("mods", "configs", "extras"):
            items = rec["lists"].get(key, [])
            if not isinstance(items, list):
                self.toast(tr("⚠ 这份档案读不出来"), "warn")
                return None
            lists[key] = [x for x in items if isinstance(x, str) and x.strip()]
        if not any(lists.values()):
            self.toast(tr("⚠ 这份记录里没有清单内容"), "warn")
            return None
        record["lists"] = lists
        return record

    def _apply_record(self, rec, source=None):
        """把某份迁移档案的路径、存档名、三个清单**全部回填**到主界面。

        只回填、不启动迁移 —— 回填完由用户自己确认再点【开始迁移】。
        迁移 / 扫描 / 倒计时期间不让应用(清单这时是只读的,硬塞进去会和忙态锁打架)。
        """
        source = source or tr("上一次的迁移记录")
        if self._is_busy():
            self.toast(tr("迁移进行中，暂不能应用记录"), "warn")
            return False
        rec = self._prepare_record(rec)
        if rec is None:
            return False
        lists = rec["lists"]
        mods, configs, extras = lists["mods"], lists["configs"], lists["extras"]
        snap = self._snapshot_ui()                  # 反悔用:应用失败就不算数
        try:
            if rec.get("source"):
                self.source_edit.setText(str(rec["source"]))
            if rec.get("target"):
                self.target_edit.setText(str(rec["target"]))
            if rec.get("world"):
                self.world_edit.setText(str(rec["world"]))
            self._replace_text(self.mod_text, "\n".join(mods))
            self._replace_text(self.config_text, "\n".join(configs))
            self._replace_text(self.extra_text, "\n".join(extras))
        except Exception as e:
            self._restore_ui(snap)
            self.toast(trp("⚠ 回填记录失败：{0}", str(e)), "warn")
            return False
        self._refresh_badges()
        self.log(trp("🔁 已应用{0}（模组 {1} / config {2} / 其它 {3}）",
                     source, len(mods), len(configs), len(extras)), "INFO")
        self._apply_undo = snap                     # 药丸随即变成「↩ 还原到应用前」
        self._applied_lists = {"mods": mods, "configs": configs, "extras": extras}
        self._refresh_apply_pill()
        self._refresh_restore_pill()
        self.toast(trp("🔁 已回填{0}", source), "ok")
        return True

    def _apply_last_record(self):
        """预览最新记录。只有明确确认才回填，关闭或 Esc 不改变主界面。"""
        if self._is_busy():
            self.toast(tr("迁移进行中，暂不能应用记录"), "warn")
            return False
        if self._apply_preview is not None:
            self._apply_preview.raise_()
            self._apply_preview.activateWindow()
            return True
        try:
            from utils import history_store
            records = history_store.list_records()
        except Exception as e:
            self.log(trp("读迁移档案失败: {0}", str(e)), "ERROR")
            records = []
        if not records:
            self.toast(tr("🗂 还没有迁移记录，先跑一次迁移"), "warn")
            return False
        rec = self._prepare_record(records[0])
        if rec is None:
            return False
        from ui.qt_main.history import ApplyPreviewDialog
        self._apply_preview = ApplyPreviewDialog(self, rec)
        self._apply_preview.finished.connect(self._finish_apply_preview)
        self._apply_preview.open()
        return True

    def _finish_apply_preview(self, result):
        dialog = self._apply_preview
        if dialog is None or self.sender() is not dialog:
            return
        self._apply_preview = None
        if result == QtWidgets.QDialog.Accepted:
            # 确认时走和历史窗相同的忙态检查、回填、失败恢复、撤销快照。
            self._apply_record(dialog.record)

    def _undo_apply_record(self):
        """撤销上一次「应用记录」:把界面还原成应用之前的样子。"""
        snap = getattr(self, "_apply_undo", None)
        if not snap:
            self.toast(tr("没有可以还原的状态"), "warn")
            return False
        if self._is_busy():
            self.toast(tr("迁移进行中，暂不能应用记录"), "warn")
            return False
        ok = self._restore_ui(snap)
        if ok:
            self._apply_undo = None
            self.log(tr("↩ 已还原到应用记录之前的状态"), "INFO")
            self.toast(tr("↩ 已还原"), "ok")
        else:
            self.toast(tr("⚠ 还原失败"), "warn")
        self._refresh_apply_pill()
        return ok

    def _on_apply_pill(self):
        """药丸只有一颗:没应用过 = 应用上次记录;应用过 = 还原到应用前。"""
        if getattr(self, "_apply_undo", None):
            self._undo_apply_record()
        else:
            self._apply_last_record()

    def _refresh_apply_pill(self):
        """按状态换药丸的字(应用上次记录 / 还原到应用前)。"""
        pill = getattr(self, "apply_pill", None)
        if pill is None:
            return
        undo = bool(getattr(self, "_apply_undo", None))
        pill.compact = tr("撤销") if undo else tr("预览")
        pill.tip = tr("撤销应用，恢复之前的路径、存档名和清单") if undo else tr("预览上次记录，确认后回填")
        pill.setText(tr("↩ 还原到应用前") if undo else tr("🔁 应用上次记录"))

    def _restore_archive_lists(self):
        """把「档案里那份」三清单重新铺回主界面,路径一个字都不动。

        和 `_undo_apply_record` 的区别:那个退的是应用**之前**的界面快照(连路径、存档名一起退),
        这里只按档案内容重铺清单 —— 应用之后用户又把清单改乱了,要的是这一份回来。
        """
        lists = getattr(self, "_applied_lists", None)
        if not lists:
            self.toast(tr("还没有应用过任何档案"), "warn")
            return False
        if self._is_busy():
            self.toast(tr("迁移进行中，暂不能应用记录"), "warn")
            return False
        mods = lists.get("mods") or []
        configs = lists.get("configs") or []
        extras = lists.get("extras") or []
        # 走 _replace_text:保留撤销栈,改乱之后还能 Ctrl+Z 退回去
        self._replace_text(self.mod_text, "\n".join(mods))
        self._replace_text(self.config_text, "\n".join(configs))
        self._replace_text(self.extra_text, "\n".join(extras))
        self._refresh_badges()
        self.log(trp("↩ 已按档案还原清单（模组 {0} / config {1} / 其它 {2}）",
                     len(mods), len(configs), len(extras)), "INFO")
        self.toast(tr("↩ 清单已还原"), "ok")
        return True

    def _refresh_restore_pill(self):
        """没应用过档案就不让这颗药丸占页签行的位置(窄窗下第三颗会被裁)。"""
        pill = getattr(self, "restore_pill", None)
        if pill is not None:
            pill.setVisible(bool(getattr(self, "_applied_lists", None)))

    def _load_lists_from_config(self):
        """从配置加载三份清单内容。"""
        mod_list = self.config.get("mod_list", "").strip()
        if mod_list:
            self.mod_text.setPlainText(mod_list)
        config_list = self.config.get("config_list", "").strip()
        if config_list:
            self.config_text.setPlainText(config_list)
        extra_list = self.config.get("extra_list", "").strip()
        if extra_list:
            self.extra_text.setPlainText(extra_list)
        for box in (self.mod_text, self.config_text, self.extra_text):
            box.reset_undo()            # 载入的清单是撤销的起点,不是第一步
        self._merge_legacy_extra_defaults()
        self._refresh_badges()

    def _merge_legacy_extra_defaults(self):
        """老配置里勾过的「默认携带的目录」(extra_defaults)一次性并进「其它文件」清单。

        同 Tk 版 mw_settings._并入旧的默认携带目录:那套"迁移时自动并进临时清单"的机制
        已删,清单是唯一依据;第一次跑新版本时把原本会带的条目写进清单并清掉 extra_defaults,
        之后用户手动删掉的条目不会又被塞回来。不认识的键忽略;一个都不认识就什么都不动。
        """
        from core.extra_presets import EXTRA_PRESETS
        old = self.config.get("extra_defaults") or []
        if not isinstance(old, (list, tuple)):
            return
        valid = {k: entry for k, entry, _ in EXTRA_PRESETS}
        entries = [valid[k] for k in old if isinstance(k, str) and k in valid]
        if not entries:
            return

        def norm(x):
            return x.strip().replace("\\", "/").rstrip("/").lower()

        current = self.extra_text.toPlainText()
        have = {norm(x) for x in current.splitlines() if x.strip()}
        to_add = []
        for e in entries:
            if norm(e) not in have:
                have.add(norm(e))
                to_add.append(e)
        if to_add:
            if current and not current.endswith("\n"):
                current += "\n"
            self.extra_text.setPlainText(current + "".join(e + "\n" for e in to_add))
            self.extra_text.reset_undo()        # 并入是载入的一部分,不进撤销栈
        self.config["extra_defaults"] = []
        # 这个键是一次性迁移标记，不在 QT_WRITE_KEYS 里（见
        # core.config_schema.DROPPABLE），所以 save_config 不会替我们清盘上的值。
        # 必须显式写一次，否则下次启动还读得到旧值、再走一遍合并。
        save_raw_config({"extra_defaults": []})
        self.save_config()
        self.log(trp("📦 原先勾选的「默认携带目录」已并入「其它文件」清单（{0} 项：{1}）。"
                     "以后**清单就是唯一依据** —— 从清单里删掉就不会再带。",
                     len(to_add),
                     "、".join(to_add) if to_add else trp("都在清单里了")), "INFO")

    # ---------------- 开始迁移按钮:文案 / 锁定 / 进度(对齐 Tk flip_button 契约) ----------------
    def _start_front_text(self):
        """正面默认文案(模拟运行时是「🚀 模拟运行」,同 Tk 的 front_dry)。"""
        return tr("🚀 模拟运行") if self.dry_run else tr("🚀 开始迁移")

    def _start_back_text(self):
        """背面默认文案(倒计时取消后恢复的就是它,不是空串,同 Tk set_back_text(None))。"""
        return tr("⏳ 模拟中...") if self.dry_run else tr("⏳ 迁移中...")

    def _sync_start_texts(self):
        """把正/背面默认文案同步给翻转按钮(构造时、切换模拟运行时用)。

        Tk 的 FlipButton 自己按 dry_run 选四张面的文案;Qt 组件的 set_dry_run 只管
        配色,文案在这里按同一组字符串补上。
        """
        btn = getattr(self, "start_btn", None)
        if btn is None:
            return
        try:
            btn.setText(self._start_front_text())
            btn.set_back_text(self._start_back_text())
        except Exception:
            pass

    def _set_start_inert(self, flag):
        """迁移期间锁住开始按钮:不响应点击/hover,但背面特效照常(同 Tk set_inert)。

        set_inert 是翻转组件的新接口;对方还没落地时退回 setEnabled,保证能编译运行。
        """
        btn = getattr(self, "start_btn", None)
        if btn is None:
            return
        fn = getattr(btn, "set_inert", None)
        if callable(fn):
            try:
                fn(bool(flag))
                return
            except Exception:
                pass
        try:
            btn.setEnabled(not flag)
        except Exception:
            pass

    def _flip_start_front(self, done=None):
        """把开始迁移按钮翻回正面;组件缺席(旧按钮降级)时直接跑收尾回调。"""
        btn = getattr(self, "start_btn", None)
        fn = getattr(btn, "flip_to_front", None) if btn is not None else None
        if callable(fn):
            try:
                fn(self._start_front_text(), done)
                return
            except Exception:
                pass
        if btn is not None:
            try:
                btn.setText(self._start_front_text())
            except Exception:
                pass
        if done is not None:
            try:
                done()
            except Exception:
                pass

    # 缓动追随的时间常数(秒):同 Tk FlipButton._ui_tick 里的 dt / 0.12
    _PROG_TAU = 0.12

    def _flip_prog_now(self, frac):
        """立刻设定背面进度条(不缓动):倒计时、开始准备、收尾清空用它。"""
        self._prog_target = None if frac is None else float(frac)
        self._prog_shown = None if frac is None else float(frac)
        self._stop_prog_timer()
        try:
            self.start_btn.set_progress(frac)
        except Exception:
            pass

    def _flip_prog(self, frac):
        """设置背面进度条目标值,界面侧逐帧缓动追随(同 Tk 的 _prog_show)。

        worker 的进度是按文件跳着来的,直接 set_progress 会让条一格一格蹦;
        Tk 版在组件 tick 里向目标逼近,Qt 组件契约只收最终值,缓动放在这里做。
        """
        try:
            target = max(0.0, min(1.0, float(frac)))
        except (TypeError, ValueError):
            return
        self._prog_target = target
        if getattr(self, "_prog_shown", None) is None:
            self._prog_shown = target
        try:
            self.start_btn.set_progress(self._prog_shown)
        except Exception:
            return
        timer = getattr(self, "_prog_timer", None)
        if timer is None:
            timer = FrameTimer(self)
            timer.timeout.connect(self._prog_tick)
            self._prog_timer = timer
        if not timer.isActive():
            self._prog_t_last = time.perf_counter()
            timer.start()

    def _stop_prog_timer(self):
        timer = getattr(self, "_prog_timer", None)
        if timer is not None:
            timer.stop()

    def _prog_tick(self):
        """背面进度条的缓动步:每帧向目标靠近一点,到齐就停表。"""
        target = getattr(self, "_prog_target", None)
        shown = getattr(self, "_prog_shown", None)
        if target is None or shown is None:
            self._stop_prog_timer()
            return
        now = time.perf_counter()
        dt = max(0.0, now - getattr(self, "_prog_t_last", now))
        self._prog_t_last = now
        diff = target - shown
        if abs(diff) <= 0.002:
            shown = target
        else:
            shown += diff * min(1.0, dt / self._PROG_TAU)
        self._prog_shown = shown
        try:
            self.start_btn.set_progress(shown)
        except Exception:
            pass
        if shown == target:
            self._stop_prog_timer()

    def _schedule_finish_flip(self):
        """迁移结束后等日志刷到底再翻回正面(同 Tk when_log_bottom)。

        Qt 的日志插入是同步的,但视图排版/滚动收尾要等一拍;50ms 后翻面,
        动画结束后由 done 回调把进度条清掉(同 Tk 结束后 _flip_progress(None))。
        """
        timer = getattr(self, "_finish_flip_timer", None)
        if timer is None:
            timer = QtCore.QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._finish_flip_after_log)
            self._finish_flip_timer = timer
        timer.start(50)

    def _finish_flip_after_log(self):
        # 这 50ms 里用户可能又重新点了开始(守卫只挡 300ms 内的连点):
        # 新一轮倒计时/准备已经接管按钮,旧收尾不能再把它翻回正面
        if getattr(self, "_countdown_timer", None) is not None or self._migration_running:
            return

        def done():
            self._flip_prog_now(None)
        try:
            self._flip_start_front(done)
        except RuntimeError:            # 窗口已经销毁(测试里 deleteLater 后定时器才到)
            pass

    def _prewarm_tab_snapshots(self, delay_ms=180):
        """迁移结束后,趁界面空下来把三页的快照各拍一遍(结果丢掉)。

        切页只挪一张快照,而第一张快照是现拍的:现做布局 + 字体栅格,实测
        冷 10~14ms、热 2~3ms。这点时间正好落在「点击 → 药丸第一帧」之间,
        用户会觉得切页先顿一下再滑。迁移刚结束时没人在操作,放在这时候热最划算;
        每页分一次事件循环,不会自己变成一次 30ms 的卡顿(见 main_tabs._Pages.prewarm)。
        """
        try:
            self.tabs.prewarm_snapshots(delay_ms)
        except Exception:
            pass

    def _start_migration(self):
        """开始迁移(主线程):点击即翻面→校验→自检→倒计时→后台准备→确认→执行。

        对齐 Tk flip_button._on_click:点下去先把按钮翻到背面,业务侧任何一条
        提前拦下的路径(校验失败/自检有错/用户取消)都要翻回正面。
        倒计时期间再点一下 = 取消(对齐 Tk 版:误点有后悔窗口)。
        """
        # 300ms 点击守卫(同 Tk _click_guard_ms):连点只认第一下。必须放在
        # 「取消倒计时」判断之前 —— 否则第二次点击会先取消倒计时,卡片来回翻。
        now = time.perf_counter()
        if now - getattr(self, "_start_click_at", 0.0) < 0.3:
            return
        self._start_click_at = now

        if getattr(self, "_countdown_timer", None) is not None:
            self._cancel_countdown()
            return
        if self._migration_running:
            QtWidgets.QMessageBox.warning(self, tr("提示"),
                                          tr("迁移正在进行中,请勿重复启动"))
            return

        # 点击即翻:先给出「已经开始了」的视觉反馈(同 Tk),拦下时再翻回来
        try:
            self.start_btn.flip_to_back(self._start_back_text())
        except Exception:
            pass

        src, tgt = self.source_path, self.target_path
        world = self.world_name
        if not src or not tgt:
            self._flip_start_front()
            QtWidgets.QMessageBox.critical(self, tr("错误"),
                                           tr("请选择源和目标实例根目录"))
            return
        if not world:
            self._flip_start_front()
            QtWidgets.QMessageBox.critical(self, tr("错误"), tr("请输入存档名称"))
            return
        src_path, tgt_path = Path(src), Path(tgt)
        if not src_path.exists():
            self._flip_start_front()
            QtWidgets.QMessageBox.critical(self, tr("错误"),
                                           trp("源路径不存在: {0}", src))
            return
        if not tgt_path.exists():
            self._flip_start_front()
            QtWidgets.QMessageBox.critical(self, tr("错误"),
                                           trp("目标路径不存在: {0}", tgt))
            return
        modlist = self._list_lines(self.mod_text)
        configlist, extralist = self._migration_lists()
        if not modlist and not configlist and not extralist:
            self._flip_start_front()
            QtWidgets.QMessageBox.warning(self, tr("提示"),
                                          tr("三个清单都是空的,没有可迁移的内容"))
            return

        if self._scanning:
            self._flip_start_front()
            QtWidgets.QMessageBox.warning(self, tr("提示"),
                                          tr("扫描模组差异还在进行,等它结束再开始迁移"))
            return

        # ① 迁移前自检(只列目录/stat,便宜,主线程跑)。
        # 顺序同 Tk mw_migration.start_migration:自检 → 倒计时,先拦下再让用户等。
        from ui.qt_main.migration import show_precheck
        self._record_log(tr("🔎 开始迁移前自检…"), "INFO")
        checked = True
        try:
            from core import precheck
            result = precheck.run_precheck(
                src, tgt, world, modlist, configlist, extralist,
                self.overwrite_mods, self.extra_conflict != "skip")
        except Exception as e:
            self.log(trp("⚠️ 自检没跑完({0}),已跳过自检继续", e), "WARNING")
            result = {"items": []}
            checked = False
        items = result.get("items") or []
        info_start = self._smart_log.position
        for c in items:
            icon = {"fail": "❌ ", "warn": "⚠️ ", "info": "ℹ️ "}.get(c.get("level"), "")
            lvl = {"fail": "ERROR", "warn": "WARNING"}.get(c.get("level"), "INFO")
            self.log(icon + str(c.get("text", "")), lvl)
        fails = [c.get("text", "") for c in items if c.get("level") == "fail"]
        warns = [c.get("text", "") for c in items if c.get("level") == "warn"]
        infos = [c.get("text", "") for c in items if c.get("level") == "info"]
        if fails:
            # 同 Tk:错误项直接拦下,日志写清「N 项错误」;弹窗只列前 12 条
            self.log(trp("⛔ 自检没通过（{0} 项错误），已拦下，没有动任何文件", len(fails)),
                     "ERROR")
            self._precheck_pending(True)
            try:
                show_precheck(self, result)
            finally:
                self._precheck_pending(False)
            self._flip_start_front()
            self._refresh_busy_state()
            return
        if warns:
            # 同 Tk:只有提醒时问一句,用户点「先不开始」要还按钮、写日志
            self.log(trp("⚠️ 自检有 {0} 项提醒，等用户确认", len(warns)), "WARNING")
            self._precheck_pending(True)
            try:
                继续 = bool(show_precheck(self, result))
            finally:
                self._precheck_pending(False)
            if not 继续:
                self.log(tr("ℹ️ 你选择了「先不开始」，这次没有迁移任何文件"), "INFO")
                self._flip_start_front()
                self._refresh_busy_state()
                return
        elif checked:
            result_line = trp("✅ 自检通过（{0} 项提示）", len(infos))
            self.log(result_line, "INFO")
            if len(infos) >= 2:
                self._smart_log.summarize_since(info_start, result_line)

        # 搭建 worker 参数
        from utils import history_store
        cancel_event = threading.Event()
        params = {
            "src_path": src_path,
            "tgt_path": tgt_path,
            "world": world,
            "modlist": modlist,
            "configlist": configlist,
            "extralist": extralist,
            "dry_run": self.dry_run,
            "overwrite": self.overwrite_mods,
            "extra_overwrite": self.extra_conflict != "skip",
            # 与 Tk 版同键:Tk 里开了「复制过去的模组加标记前缀」,Qt 里迁移也要照做
            "marker": (str(self.config.get("rename_marker", "★") or "★")
                       if bool(self.config.get("rename_migrated_mods", False)) else None),
            "silent": bool(self.config.get("silent_background", False)),
            "record_id": history_store.new_id(),
            "cancel_event": cancel_event,
        }

        # ② 倒计时(配置键 start_countdown,1~10 秒,默认 5;和 Tk 版同一个键)
        try:
            secs = max(0, min(10, int(self.config.get("start_countdown", 5))))
        except Exception:
            secs = 5
        if secs > 0:
            self._begin_countdown(secs, params)
            return
        self._begin_prepare(params)

    # ---------------- 开始前倒计时 ----------------
    def _begin_countdown(self, secs, params):
        self._countdown_total = float(secs)
        self._countdown_end = time.perf_counter() + self._countdown_total
        self._countdown_zero_at = None
        self._countdown_text = None
        self._countdown_params = params
        self._close_child_windows()          # 同 Tk:倒计时一开始,差异窗 / 放大查看 / 历史窗…全关
        # 其它控件先灰掉;开始按钮保持可点(点它 = 取消)
        self.dry_run_check.setEnabled(False)
        self.overwrite_check.setEnabled(False)
        self._flip_prog_now(1.0)
        try:
            self.start_btn.flip_to_back(self._start_back_text())
        except Exception:
            pass
        self._countdown_timer = FrameTimer(self)
        self._countdown_timer.timeout.connect(self._countdown_tick)
        self._countdown_timer.start()
        self._countdown_tick()
        self.log(trp("⏳ 开始前倒计时 {0} 秒:期间再点一下「开始迁移」可取消", secs), "INFO")
        self._refresh_busy_state()

    def _close_child_windows(self):
        """关掉主窗口以外所有带标题栏的窗口(差异 / 放大查看 / 历史 / 延迟曲线…)。

        同 Tk mw_migration._close_child_windows:无边框的不算(网络浮标、边缘特效、吐司),
        浮标迁移期间也得挂着;菜单 / 提示框这类弹出层、停靠的消息中心也不动。
        """
        app = QtWidgets.QApplication.instance()
        skip_types = (QtCore.Qt.Popup, QtCore.Qt.ToolTip, QtCore.Qt.SplashScreen)
        for w in list(app.topLevelWidgets()):
            try:
                if (w is self or not w.isVisible() or not w.isWindow()
                        or isinstance(w, QtWidgets.QDockWidget)
                        or w.windowType() in skip_types
                        or w.windowFlags() & QtCore.Qt.FramelessWindowHint):
                    continue
                w.close()
            except RuntimeError:                 # 底层对象已没了
                pass

    def _show_countdown(self):
        remaining = self._countdown_end - time.perf_counter()
        seconds = 0 if remaining <= 0 else max(1, int(remaining + 0.9999))
        text = trp("⏳ {0} 秒后开始", seconds)
        if text != self._countdown_text:
            self._countdown_text = text
            self.start_btn.set_back_text(text)
        total = max(1.0, self._countdown_total)
        self._flip_prog_now(max(0.0, min(1.0, remaining / total)))

    def _countdown_tick(self):
        now = time.perf_counter()
        remaining = self._countdown_end - now
        if remaining <= 0:
            if self._countdown_zero_at is None:
                self._countdown_zero_at = now
                self._show_countdown()
            elif now - self._countdown_zero_at >= 0.9:
                self._stop_countdown_timer()
                params, self._countdown_params = self._countdown_params, None
                self._flip_prog_now(None if params and params.get("dry_run") else 0.0)
                self._begin_prepare(params)
                return
        else:
            self._show_countdown()

    def _stop_countdown_timer(self):
        t = getattr(self, "_countdown_timer", None)
        if t is not None:
            t.stop()
            t.deleteLater()
        self._countdown_timer = None

    def _cancel_countdown(self):
        self._stop_countdown_timer()
        self._countdown_params = None
        self._countdown_text = None
        # 背面文案恢复默认「⏳ 迁移中...」/「⏳ 模拟中...」,不是空串(同 Tk set_back_text(None))
        try:
            self.start_btn.set_back_text(self._start_back_text())
        except Exception:
            pass
        self._flip_prog_now(None)
        self._flip_start_front()
        self.dry_run_check.setEnabled(True)
        self.overwrite_check.setEnabled(True)
        self.log(tr("ℹ️ 已取消:倒计时期间又点了一下「开始迁移」,没有动任何文件"), "INFO")
        self._refresh_busy_state()

    def _begin_prepare(self, params):
        """后台准备:建计划 + 磁盘空间检查。期间锁住界面,防止重复点击。"""
        self._migration_running = True
        self._refresh_busy_state()
        # 迁移期间页签可以切(见 _refresh_busy_state):趁日志还没开始刷,先把三页的
        # 快照各热一遍。不然用户第一次切页要现做布局 + 字体栅格(真窗口冷 10~14ms),
        # 正好叠在每秒几百行的日志输出上,药丸补间那几帧就会掉。
        self._prewarm_tab_snapshots()
        # 迁移期间用 inert 而不是 setEnabled(False):背面悬停提亮 / 光标 / 斜纹都保留(同 Tk)
        self._set_start_inert(True)
        self.dry_run_check.setEnabled(False)
        self.overwrite_check.setEnabled(False)
        try:
            self.start_btn.setText(self._start_front_text())   # 正面文字复位
            self._flip_prog_now(None)
            self.start_btn.flip_to_back(self._start_back_text())
        except Exception:
            pass
        self._clear_fail_marks()        # 新一轮迁移:清掉上一轮的出错条目
        self._record_log(tr("📋 正在统计要迁移的文件..."), "INFO")
        from ui.qt_main.migration import PrepareWorker
        self._prep_worker = PrepareWorker(params)
        self._prep_thread = QtCore.QThread()
        self._prep_worker.moveToThread(self._prep_thread)
        self._prep_thread.started.connect(self._prep_worker.run)
        # ⚠ 必须连到 self 的 Slot 方法,不能连 lambda:lambda 没有接收对象,
        # Qt 判不出该排到哪个线程,会直接在 worker 线程里执行 —— 那里碰界面就是越线程
        self._prep_params = params
        self._prep_worker.finished_signal.connect(self._on_prepared_slot)
        self._prep_thread.start()

    @QtCore.Slot(object)
    def _on_prepared_slot(self, res):
        params = getattr(self, "_prep_params", None)
        self._prep_params = None
        if params is not None:
            self._on_prepared(params, res)

    def _unlock_after_prepare(self):
        self._migration_running = False
        self._refresh_busy_state()
        self._set_start_inert(False)
        self.start_btn.setEnabled(True)
        self.dry_run_check.setEnabled(True)
        self.overwrite_check.setEnabled(True)
        self._flip_prog_now(None)
        self._flip_start_front()

    def _on_prepared(self, params, res):
        """主线程:准备完成 → 磁盘检查 → 二次确认 → 真正开跑。"""
        th = getattr(self, "_prep_thread", None)
        if th is not None:
            th.quit()
            th.wait(2000)
        self._prep_thread = None
        self._prep_worker = None

        if res.get("error"):
            self._unlock_after_prepare()
            level = "WARNING" if res.get("cancelled") else "ERROR"
            self.log(trp("❌ 准备迁移失败:{0}", res["error"]), level)
            if not res.get("cancelled"):
                QtWidgets.QMessageBox.critical(self, tr("迁移错误"), res["error"])
            return
        plan, disk = res["plan"], res["disk"]
        if not plan["files"] and not plan["dirs"]:
            self._unlock_after_prepare()
            details = "\n".join("%s: %s" % (lab, err) for _, lab, err in plan.get("errors", []))
            QtWidgets.QMessageBox.warning(self, tr("提示"),
                                          tr("没有找到需要复制的文件") + ("\n" + details if details else ""))
            return
        mb = 1024 * 1024
        self.log(trp("📦 待迁移文件 {0} 个,总大小 {1:.1f} MB",
                     plan["total_files"], plan["total_size"] / mb), "INFO")
        if not disk[0]:
            self._unlock_after_prepare()
            QtWidgets.QMessageBox.critical(
                self, tr("磁盘空间不足"),
                trp("目标磁盘剩余空间 {0:.1f} MB,本次迁移约需 {1:.1f} MB(含备份余量)。",
                    disk[1] / mb, disk[2] / mb))
            return

        # ③ 正式迁移前二次确认(设置键 confirm_migrate,默认开;模拟运行不问)
        # 自绘卡片(ui/qt_main/precheck.ask_migrate_confirm),与 Tk ask_migrate_confirm 同内容
        if not params["dry_run"] and bool(self.config.get("confirm_migrate", True)):
            from ui.qt_main.precheck import ask_migrate_confirm
            mods_n = sum(1 for it in plan["files"]
                         if it["dst"].parent == plan["target"] / "mods"
                         and it.get("action") not in ("keep", "conflict")
                         and it["dst"].suffix.lower() == ".jar")
            ok = ask_migrate_confirm(self, self.theme, {
                "impact": plan.get("impact"),
                "src": str(params["src_path"]), "tgt": str(params["tgt_path"]),
                "world": params["world"], "mods": mods_n,
                "configs": len(params["configlist"]), "extras": len(params["extralist"]),
                "files": plan["total_files"], "size": plan["total_size"],
                "overwrite": params["overwrite"], "extra_overwrite": params["extra_overwrite"]})
            if not ok:
                self._unlock_after_prepare()
                self.log(tr("ℹ️ 你选择了「先不开始」,这次没有迁移任何文件"), "INFO")
                return

        params["plan"] = plan
        self._launch_migration(params, plan["total_files"], plan["total_size"])

    def _launch_migration(self, params, total_files, total_size):
        """真正起迁移 worker(界面在准备阶段已锁住)。"""
        src, tgt, world = str(params["src_path"]), str(params["tgt_path"]), params["world"]
        modlist, configlist, extralist = (params["modlist"], params["configlist"],
                                          params["extralist"])
        cancel_event = params["cancel_event"]

        # 建 worker + 线程
        from ui.qt_main.migration import MigrationWorker, ProgressDialog
        self._worker = MigrationWorker(params)
        self._worker_thread = QtCore.QThread()
        self._worker.moveToThread(self._worker_thread)

        # 连信号
        self._worker_thread.started.connect(self._worker.run)
        self._worker.log_signal.connect(self.log)
        self._worker.progress_signal.connect(self._on_worker_progress)
        self._worker.finished_signal.connect(self._on_migration_finished)

        # 迁移中:锁住界面(准备阶段已经锁过,这里再确认一次);按钮停在背面红。
        # 用 inert 而不是 setEnabled(False):背面悬停提亮 / 光标 / 斜纹都保留(同 Tk)
        self._migration_running = True
        self._refresh_busy_state()
        self._set_start_inert(True)
        self.dry_run_check.setEnabled(False)
        self.overwrite_check.setEnabled(False)
        self._mig_total_files = max(1, int(total_files))
        # 结果卡片要显示的「耗时」从这里起算(只算真正开跑的这一段,不含准备/倒计时)
        self._mig_started_at = time.perf_counter()
        self._mig_dry_run = bool(params.get("dry_run"))
        # 进度条按字节算(同 Tk:_poll_progress 用 0.85 * 已复制字节 / 总字节);
        # 计划里没有大小信息时退回文件数比例
        self._mig_total_size = max(0.0, float(total_size or 0))
        self._log_progress.begin(total_files, self._mig_total_size, self._mig_dry_run)
        self._flip_prog_now(None if params["dry_run"] else 0.0)
        try:
            self.start_btn.flip_to_back(self._start_back_text())
        except Exception:
            pass

        # 进度对话框(模拟运行、后台静默执行都不显示)。总数来自准备阶段的计划,进度条才走得准
        self._silent_run = bool(params.get("silent"))
        if not params["dry_run"] and not self._silent_run:
            self._progress_dialog = ProgressDialog(self, max(1, int(total_files)),
                                                   max(1, int(total_size)), self.theme)
            self._progress_dialog.set_cancel_callback(lambda: cancel_event.set())
            self._progress_dialog.show()
        else:
            self._progress_dialog = None

        params_start = self._smart_log.position
        self.log(tr("🚀 开始迁移..."), "INFO")
        self.log(trp("源: {0}", src), "INFO")
        self.log(trp("目标: {0}", tgt), "INFO")
        self.log(trp("存档: {0}", world), "INFO")
        self.log(trp("模拟运行: {0}", tr("是") if params["dry_run"] else tr("否")), "INFO")
        counts = trp("模组 {0} 项 / config {1} 项 / 其它文件 {2} 项",
                     len(modlist), len(configlist), len(extralist))
        self.log(counts, "INFO")
        mode = tr("模拟运行") if params["dry_run"] else tr("实际迁移")
        self._smart_log.summarize_since(params_start, f"{mode}  ·  {counts}")

        # 启动后台线程
        self._worker_thread.start()

    @QtCore.Slot(int, str, float, str)
    def _on_worker_progress(self, index, filename, size, step):
        """收到worker的进度信号(已在主线程)。

        同 Tk _poll_progress:背面条走到 0.85 * 已复制字节 / 总字节,最后 15% 留给
        收尾(等日志刷到底再补满);计划里没有字节信息时退回文件数比例。
        """
        if self._progress_dialog:
            self._progress_dialog.update_progress(index, filename, size, step)
        self._log_progress.report(index, filename, size)
        total_bytes = float(getattr(self, "_mig_total_size", 0) or 0)
        total_files = float(getattr(self, "_mig_total_files", 0) or 0)
        try:
            if total_bytes > 0 and float(size or 0) > 0:
                frac = float(size) / total_bytes
            elif total_files > 0:
                frac = float(index) / total_files
            else:
                return
            self._flip_prog(0.85 * max(0.0, min(1.0, frac)))
        except Exception:
            pass

    @QtCore.Slot(bool, str)
    def _on_migration_finished(self, success, error_message):
        """迁移跑完(不论成功/失败/取消)。"""
        self._log_progress.finish()
        self._smart_log.flush()
        self._migration_running = False
        self._refresh_busy_state()
        # 结果行单独入场，不延续任务启动时的动画。
        self._flush_log_fades()
        self._log_fade_recent = []
        self._prewarm_tab_snapshots()
        if self._progress_dialog:
            # 先摘掉取消回调:close() 会触发 closeEvent,否则又 set 一次 cancel_event
            # (迁移已结束,无害,但保持干净)
            dlg, self._progress_dialog = self._progress_dialog, None
            dlg.set_cancel_callback(None)
            # 进度窗非模态了,closeEvent 会把「迁移还在跑时点 ✕」拦下来(那不算取消);
            # 这里是收尾关窗,先明确告诉它已经结束,否则下面两句 close 不生效
            dlg.mark_done()
            if success:
                # 收尾那一跳(最后一批文件 → 100%)和关窗挨得太近,用户看到的是条走到
                # 2/3 就消失了。先把条推满,停 150ms 让这一帧真画出来,再关。
                dlg.finish(on_done=dlg.close)
            else:
                dlg.close()
        if self._worker_thread:
            self._worker_thread.quit()
            self._worker_thread.wait(1000)
            self._worker_thread = None
        self._worker = None

        # 恢复界面:按钮解锁(视觉特效照常),进度先缓动推到 100%;
        # 等日志刷到底再翻回正面,动画结束后清掉进度条(同 Tk when_log_bottom + 结束后)
        self._set_start_inert(False)
        self.start_btn.setEnabled(True)
        self.dry_run_check.setEnabled(True)
        self.overwrite_check.setEnabled(True)
        self._flip_prog(1.0)
        self._schedule_finish_flip()

        # 静默模式下前台也发通知。只有窗口确实收进托盘时才提示点托盘图标。
        silent, self._silent_run = bool(getattr(self, "_silent_run", False)), False
        in_tray = self._in_tray()
        if silent or in_tray:
            self._notify(*migration_notice(dry_run=self._mig_dry_run, success=success,
                                           in_tray=in_tray))

        # 结果(静默模式只写日志 + 吐司,不弹模态框)
        if error_message:
            if silent:
                self.log(trp("❌ 迁移任务失败:{0}", error_message), "ERROR")
                self.toast(trp("❌ 迁移任务失败:{0}", error_message), "error")
            else:
                QtWidgets.QMessageBox.critical(self, tr("迁移错误"), error_message)
        elif success:
            耗时 = self._migration_elapsed()
            if self._mig_dry_run:
                self.log(trp("🧪 模拟运行完成:{0} 个文件只是演练,没有改动任何文件",
                             int(getattr(self, "_mig_total_files", 0) or 0)), "OK")
                return
            self.log(tr("✅ 迁移完成"), "OK")
            self.toast(tr("✅ 迁移完成"), "ok")
            if not silent and not in_tray:
                self._show_migration_done(耗时)
        else:
            # run_migration 返回 False 有两种:有条目复制失败 / 被取消。
            # 有出错条目就说出错,别笼统写"可能被取消"(用户看着像是自己点错了)
            n_fail = len(getattr(self, "_failed_items", []) or [])
            if self._mig_dry_run:
                msg = (trp("⚠️ 模拟运行有 {0} 个条目出错，未改动游戏文件", n_fail)
                       if n_fail else tr("⚠️ 模拟运行未完成，未改动游戏文件"))
            elif n_fail:
                msg = trp("⚠️ 迁移完成但有 {0} 个条目出错(点「📍 定位错误」查看)", n_fail)
            else:
                msg = tr("⚠️ 迁移未完成(被取消或有失败,详见日志)")
            self.log(msg, "WARNING")
            self.toast(msg, "warn")

    def _migration_elapsed(self):
        """本次迁移真正跑了多久(秒)。没记到起点(测试里直接调 _on_migration_finished)返回 0。"""
        t0 = getattr(self, "_mig_started_at", None)
        self._mig_started_at = None
        if not t0:
            return 0.0
        return max(0.0, time.perf_counter() - float(t0))

    def _show_migration_done(self, 耗时):
        """真实迁移结束:自绘圆角结果卡(迁移文件 / 耗时 / 失败数 / 目标目录 + 两颗按钮)。

        只在「真跑完了、窗口在眼前」时才弹;模拟运行、后台静默、收在托盘里都不弹,
        由调用点分工(见 _on_migration_finished)。卡片是**非阻塞**的:show() 而不是
        exec(),不然收尾那几帧翻面/进度条动画会被嵌套事件循环拖住。
        """
        try:
            from ui.qt_main import precheck as _pc
        except Exception:
            return
        失败 = len(getattr(self, "_failed_items", []) or [])
        行们 = [
            (tr("迁移文件"), trp("{0} 个", int(getattr(self, "_mig_total_files", 0) or 0))),
            (tr("耗时"), trp("{0:.1f} 秒", float(耗时))),
            (tr("失败"), trp("{0} 个", 失败), 失败 > 0),
            (tr("目标"), _pc._shorten_path(str(getattr(self, "target_path", "") or ""))),
        ]
        try:
            dlg = _完成卡片(self, _pc.配色(self.theme), 行们)
        except Exception:
            return
        self._done_card = dlg            # 留个引用:非阻塞弹窗被回收就自己消失了

        def 收尾(_result=0):
            if getattr(self, "_done_card", None) is dlg:
                self._done_card = None
            if dlg.value():              # 点的是「打开目标文件夹」
                self._open_target_folder()
            dlg.deleteLater()

        dlg.finished.connect(收尾)
        dlg.show()
        dlg.raise_()

    def _open_target_folder(self):
        """打开目标实例根目录(结果卡片的主按钮;做法同日志区的「打开日志文件夹」)。"""
        tgt = str(getattr(self, "target_path", "") or "")
        try:
            if not tgt or not Path(tgt).is_dir():
                self.toast(trp("⚠ 目标目录不存在:{0}", tgt), "warn")
                return
            if sys.platform == "win32":
                os.startfile(tgt)
            else:
                import subprocess
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", tgt])
        except Exception as error:
            self.toast(trp("⚠ 打不开目标文件夹:{0}", error), "warn")

    def _view_history(self):
        """打开历史与回滚窗口。"""
        try:
            from ui.qt_main.history import HistoryDialog
        except Exception as e:
            QtWidgets.QMessageBox.critical(
                self, tr("历史"), trp("无法打开历史窗口: {0}", str(e)))
            return
        HistoryDialog(self).exec()

    def _open_full_log(self):
        """打开本次会话的完整日志文件(同 Tk 版 open_full_log)。"""
        try:
            self._session_log.flush()
            path = self._session_log.path
            if path is None or not Path(path).is_file():
                QtWidgets.QMessageBox.information(self, tr("提示"), tr("暂无已保存的日志。"))
                return
            if sys.platform == "win32":
                os.startfile(str(path))
            else:
                import subprocess
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
        except Exception as error:
            QtWidgets.QMessageBox.critical(self, tr("错误"), trp("无法打开日志：{0}", error))

    def _open_log_folder(self):
        """打开日志文件夹(同 Tk 版 open_log_folder)。"""
        try:
            self._session_log.flush()
            folder = self._session_log.directory
            folder.mkdir(parents=True, exist_ok=True)
            if sys.platform == "win32":
                os.startfile(str(folder))
            else:
                import subprocess
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open",
                                  str(folder)])
        except Exception as error:
            QtWidgets.QMessageBox.critical(
                self, tr("错误"), trp("无法打开文件夹：{0}", error))

    def _open_big_log_view(self):
        """执行日志的放大查看(同 Tk mw_big_view.open_log_big_view):只读、保留级别配色,
        打开期间新日志实时追加进来。关掉只是隐藏,再点直接复用同一个窗口。"""
        win = getattr(self, "_log_big_view", None)
        if win is None:
            win = QtWidgets.QDialog(self)
            win.setWindowTitle(tr("执行日志 - 放大查看"))
            fit_window(win, 660, 420, 1000, 700)
            v = QtWidgets.QVBoxLayout(win)
            toolbar = QtWidgets.QHBoxLayout()
            self._log_big_count = DataLabel(theme=self.theme)
            self._log_big_count.setProperty("_role", "list_hint")
            self._log_big_count.setStyleSheet(
                f"color: {self.theme.get('muted_fg', '#888')};")
            toolbar.addWidget(self._log_big_count)
            self._big_prev = LogToolButton(tr("上一页"), glyph="prev", kind="neutral", theme=self.theme)
            self._big_next = LogToolButton(tr("下一页"), glyph="next", kind="neutral", theme=self.theme)
            self._big_prev.clicked.connect(lambda: self._page_big_log(-1))
            self._big_next.clicked.connect(lambda: self._page_big_log(1))
            toolbar.addWidget(self._big_prev)
            toolbar.addWidget(self._big_next)
            toolbar.addWidget(Scenery("camp", self.theme), 1)
            refresh_btn = LogToolButton(tr("🔄 刷新"), glyph="refresh", kind="theme", theme=self.theme)
            refresh_btn.clicked.connect(self._refresh_big_log)
            toolbar.addWidget(refresh_btn)
            close_btn = LogToolButton(tr("❌ 关闭"), glyph="close", kind="danger", theme=self.theme)
            close_btn.clicked.connect(win.close)
            toolbar.addWidget(close_btn)
            v.addLayout(toolbar)
            self._log_big_text = LogEdit(follow_tail_on_resize=True)
            self._log_big_text.setObjectName("logEdit")
            self._log_big_text.setReadOnly(True)
            self._log_big_text.colors = DataHighlighter(self._log_big_text.document(), self.theme)
            # 单页保留与主日志相同的块数上限，较早的原文可向前翻页。
            # 同样多留一批给 _trim_log_head() 批量裁(它会跟着一起裁)
            self._log_big_text.document().setMaximumBlockCount(_LOG_KEEP + _LOG_TRIM_BATCH)
            # 右侧总览列(同 Tk 放大日志窗的缩略图列):编辑器 + 缩略图并排
            from ui.qt_main.log_overview import row_with_overview
            self._log_big_row, self._log_big_overview = row_with_overview(
                self._log_big_text, self.theme)
            v.addWidget(self._log_big_row, 1)
            # 「↓ 回到底部」浮动按钮:Tk 的 LiveLogView 两个窗共用同一个控件,主日志有
            # 的这里也得有 —— 放大窗行数更多,往回翻更容易丢掉跟尾。显示判定和文案
            # 与主日志共用 _refresh_jump_button,跟尾状态各算各的。
            self._log_big_following = True
            self._log_big_unread = 0
            self._log_big_scroll_guard = False      # 程序自己挪滚动条期间别把跟尾判丢
            self.log_big_jump = LogJumpButton(self._log_big_text.viewport(), self.theme,
                                              self._log_big_jump_to_bottom,
                                              on_resize=self._refresh_big_log_jump)
            self._log_big_text.verticalScrollBar().valueChanged.connect(
                self._on_big_log_scrolled)
            self._log_big_view = win
        self._refresh_big_log()
        win.show()
        win.raise_()
        win.activateWindow()
        # 复用同一个窗口时,上次可能停在「往回翻」的状态:重开后按钮要跟着重判一次。
        # 排到下一轮事件里做 —— 刚 show() 的窗口还没算过布局,maximum() 这时还是 0,
        # 立刻钉底部等于钉在 top,窗口一露出来就会浮出一颗没必要的「↓ 回到底部」。
        QtCore.QTimer.singleShot(0, self._scroll_big_log_to_bottom)

    def _page_big_log(self, direction):
        model = self._smart_log
        last = model.discarded + model.total
        if direction < 0:
            end = (self._big_start if self._big_start is not None else
                   last - self._log_big_text.document().blockCount() + 1)
            start = max(model.discarded, end - (_LOG_KEEP - 1))
        else:
            start = max(model.discarded, self._big_end)
            end = start + _LOG_KEEP - 1
            if last - start < self._log_big_text.document().maximumBlockCount() - 1:
                self._show_big_page(start, None)
                return
        self._show_big_page(start, end)

    def _update_big_pages(self):
        model = self._smart_log
        count = self._log_big_text.document().blockCount() - 1
        live = self._big_start is None
        start = model.total - count if live else self._big_start - model.discarded
        self._big_prev.setVisible(start > 0)
        self._big_next.setVisible(not live)
        if start > 0 or not live:
            self._log_big_count.setText(trp("第 {0}–{1} 行，共 {2} 行",
                                            start + 1, start + count, model.total))

    def _refresh_big_log(self):
        self._show_big_page(None, None)

    def _show_big_page(self, start, end):
        """从已脱敏的原始记录重建一页，避免复制摘要和已展开的重复行。"""
        box = getattr(self, "_log_big_text", None)
        if box is None:
            return
        box.colors.set_theme(self.theme)
        model = self._smart_log
        self._big_start = start if end is not None else None
        self._big_end = end
        box.finish_arrivals()
        if end is None:
            end = model.discarded + model.total
        if start is None:
            start = max(model.discarded, end - (_LOG_KEEP - 1))
        box.clear()
        cursor = box.textCursor()
        cursor.beginEditBlock()
        formats = {}
        for line, level in model.originals(start - model.discarded, end - model.discarded):
            # INFO 的颜色取决于内容，其它级别整页共享格式。
            if level == "INFO":
                fmt = self._log_format(line, level)
            else:
                if level not in formats:
                    formats[level] = self._log_format(line, level)
                fmt = formats[level]
            cursor.insertText(line + "\n", fmt)
            cursor.block().previous().setUserState(self._LOG_LEVEL_CODES.get(level, 0))
        cursor.endEditBlock()
        if self._big_start is None:
            self._scroll_big_log_to_bottom()
        else:
            box.verticalScrollBar().setValue(0)
        self._update_big_log_count(immediate=start > model.discarded or self._big_start is not None)
        self._update_big_pages()

    def _update_big_log_count(self, immediate=False):
        lbl = getattr(self, "_log_big_count", None)
        if lbl is None:
            return
        # 末尾总有一个空块(每行都带换行),不算。
        target = max(0, self._log_big_text.document().blockCount() - 1)
        current = getattr(self, "_log_big_count_display", None)
        old_anim = getattr(self, "_log_big_count_anim", None)
        if old_anim is not None:
            try:
                current = int(old_anim.currentValue())
                old_anim.stop()
            except Exception:
                pass
            # stop() 不发 finished,而 deleteLater 只挂在 finished 上 —— 不补这一句就每轮漏一个动画
            try:
                old_anim.deleteLater()
            except Exception:
                pass
            self._log_big_count_anim = None

        try:
            scale = float(fx.anim_scale())
        except Exception:
            scale = 1.0
        if immediate or current is None or current == target or scale <= 0.0:
            self._log_big_count_display = target
            lbl.setText(trp("共 {0} 行", target))
            return

        anim = FrameAnim(self)
        anim.setStartValue(int(current))
        anim.setEndValue(int(target))
        anim.setDuration(max(1, round(180 * scale)))
        anim.valueChanged.connect(self._set_big_log_count)
        self._log_big_count_anim = anim
        anim.finished.connect(lambda a=anim, n=target: self._finish_big_log_count(a, n))
        anim.start()

    def _set_big_log_count(self, value):
        self._log_big_count_display = int(value)
        lbl = getattr(self, "_log_big_count", None)
        if lbl is not None:
            lbl.setText(trp("共 {0} 行", self._log_big_count_display))

    def _finish_big_log_count(self, anim, target):
        self._set_big_log_count(target)
        if getattr(self, "_log_big_count_anim", None) is anim:
            self._log_big_count_anim = None
        anim.deleteLater()

    def _append_big_log(self, message, fmt, level):
        """放大窗口开着时,把新的一行跟着追加进去(实时跟随)。"""
        win = getattr(self, "_log_big_view", None)
        box = getattr(self, "_log_big_text", None)
        if win is None or box is None or not win.isVisible():
            return
        if self._big_start is not None:
            if self._big_start < self._smart_log.discarded:
                self._refresh_big_log()
            else:
                self._update_big_pages()
            return
        bar = box.verticalScrollBar()
        at_bottom = self._editor_at_bottom(box, 4)
        old_scroll = bar.value()
        # 跟尾被用户打断时,新追加的行算「未读」(同主日志)
        self._log_big_following = at_bottom
        if not at_bottom:
            self._log_big_unread = int(getattr(self, "_log_big_unread", 0) or 0) + 1
        cur = QtGui.QTextCursor(box.document())
        cur.movePosition(QtGui.QTextCursor.End)
        cur.insertText(message + "\n", fmt)
        self._mark_log_blocks(cur, message, level)
        # 同上:上限到了就批量裁,别让 Qt 逐行裁(迁移时这里是同一个瓶颈)
        trimmed_px = self._trim_log_head(box)
        # 程序自己挪滚动条会触发 valueChanged:挡住那次重判,按钮别闪
        self._log_big_scroll_guard = True
        try:
            if at_bottom:                 # 用户在往回翻就别把他拽到底
                bar.setValue(bar.maximum())
            elif trimmed_px:
                bar.setValue(max(0, old_scroll - trimmed_px))
        finally:
            self._log_big_scroll_guard = False
        self._refresh_big_log_jump()
        self._update_big_log_count(immediate=True)
        self._update_big_pages()
        return box if at_bottom else None

    # ---------------- 放大查看(进程内直接用 QtBigView) ----------------
    def _open_big_view(self, which):
        """which: "mod" / "config"。同一个清单已开着就叫到前面,不重复开窗。"""
        views = self.__dict__.setdefault("_big_views", {})
        old = views.get(which)
        if old is not None:
            try:
                old.show()
                old.raise_()
                old.activateWindow()
                return
            except Exception:
                views.pop(which, None)

        text_edit = self.mod_text if which == "mod" else self.config_text
        title = tr("模组清单") if which == "mod" else tr("config 清单")
        entries = self._list_lines(text_edit)
        if not entries:
            return
        try:
            from ui.qt_big_view import QtBigView
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, tr("错误"),
                                           trp("放大查看不可用: {0}", str(e)))
            return

        def write_back(entries_now, added=None, removed=None):
            # 只应用增删到**当前**文本上(主界面同时可能被编辑过,整份覆盖会盖掉)
            self._apply_entries_delta(text_edit, list(added or []), list(removed or []))

        hooks = {"write_back": write_back, "failed": lambda: []}
        try:
            view = QtBigView(entries, which == "mod", self.source_path, title,
                             self.theme, online_tags=bool(self.config.get("online_tags", False)),
                             hooks=hooks, card_matching=bool(self.config.get("card_matching", True)))
        except Exception as e:
            self.log(trp("打开放大查看失败: {0}", str(e)), "ERROR")
            return
        view.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
        views[which] = view

        def _gone(*_, k=which, v=view):
            # destroyed 在下一轮事件循环才发:关掉后立刻重开时,旧窗口的信号会晚于新窗口登记。
            # 只有登记表里的仍是「这一个」才算它走了,否则会把刚开的新窗口一并移除、误解锁
            if views.get(k) is not v:
                return
            views.pop(k, None)
            if not views:                   # 两个放大查看都关了才解锁
                self._unlock_edit("bigview")
        view.destroyed.connect(_gone)
        self._lock_edit("bigview")
        view.show_centered()

    def _apply_entries_delta(self, text_edit, added, removed):
        """把放大查看的增删应用到清单文本:删掉 removed(每条删一次)、末尾追加 added。"""
        lines = text_edit.toPlainText().splitlines()
        for name in removed:
            for i, ln in enumerate(lines):
                if ln.strip() == name:
                    del lines[i]
                    break
        have = {ln.strip() for ln in lines}
        for name in added:
            if name and name not in have:
                lines.append(name)
                have.add(name)
        new_text = "\n".join(ln for ln in lines if ln.strip() or ln == "")
        if new_text.strip() != text_edit.toPlainText().strip():
            self._replace_text(text_edit, new_text.strip())
            self._refresh_badges()
            if added or removed:
                self.log(trp("放大查看写回:新增 {0} / 移除 {1}", len(added), len(removed)),
                         "INFO")

    def _scan_diff(self):
        """同一对实例优先唤回差异窗口，关闭后再点才重新扫描。"""
        src, tgt = self.source_path, self.target_path
        if not src or not tgt:
            QtWidgets.QMessageBox.warning(self, tr("提示"),
                                          tr("请先选择源和目标实例路径"))
            return
        src_p, tgt_p = Path(src), Path(tgt)
        # closeEvent 会先停掉图标线程池，destroyed 要到下一轮事件才到。
        view = self._diff_view
        if view is not None and view._alive and self._diff_view_paths == (src_p, tgt_p):
            if view.isMinimized():
                view.setWindowState(view.windowState() & ~QtCore.Qt.WindowMinimized)
            if not view.isVisible():
                view.show()
            view.raise_()
            view.activateWindow()
            return
        if not src_p.is_dir() or not tgt_p.is_dir():
            QtWidgets.QMessageBox.critical(self, tr("错误"),
                                           tr("源或目标路径不存在"))
            return
        try:
            same = src_p.resolve() == tgt_p.resolve()
        except OSError:
            same = False
        if same:                                   # 同一个目录比不出差异,别白扫一遍
            QtWidgets.QMessageBox.information(self, tr("提示"),
                                              tr("源目录和目标目录相同，无需比较。"))
            return

        if self._scanning:
            self.log(tr("⚠️ 已有扫描在进行中"), "WARNING")
            return

        # 换了实例，即使新扫描没有差异，也不能让旧结果继续写回清单。
        if view is not None and view._alive:
            view.close()

        # 扫描之前先把「清单里这些文件到底在不在源 mods 里」查一遍:不在的标红、记日志
        # (这些条目不会参与比较;和 Tk 的 _mark_missing_before_scan 同一套规则)
        missing = self._mark_missing_before_scan(src)
        if missing:
            self.log(trp("⚠️ 清单里有 {0} 项在源 mods 里找不到，已标成「不存在」并跳过比较",
                         len(missing)), "WARNING")

        self._scanning = True
        self._refresh_busy_state()
        self.log(tr("🔍 开始扫描模组差异..."), "INFO")
        total = sum(1 for d in (src_p, tgt_p) if (d / "mods").is_dir()
                    for _ in (d / "mods").glob("*.jar"))
        self._scan_total = total
        btn = self._scan_button()
        if btn is not None and hasattr(btn, "set_scanning"):
            btn.set_scanning(True)
        self._set_scan_label(tr("⏳ 扫描中…"))

        # 在后台线程扫描(避免阻塞主界面)。进度走 queue.Queue:扫描线程只往队列里放,
        # 主线程用 QTimer 取(不碰 Qt 控件的跨线程调用,也不依赖 invokeMethod)。
        # ⚠ 结果是 list/None,不能用 invokeMethod + Q_ARG(object, ...) 送回主线程:
        #   PySide6 报 "Unable to find a QMetaType for object"(用户实测)。
        #   改走 Signal(object):worker 线程 emit,Qt 自动排队到主线程的槽。
        import queue
        progress = queue.Queue()
        self._scan_progress = progress

        def scan_task():
            from core.scanner import scan_mod_differences
            try:
                result = scan_mod_differences(src_p, tgt_p, progress, total)
            except Exception as e:
                self._scan_failed.emit(str(e))
                return
            self._scan_done.emit(result)
        threading.Thread(target=scan_task, daemon=True).start()
        self._start_scan_poll()

    # ---- 扫描进度:按钮文字 ----
    def _scan_button(self):
        return getattr(self, "_btn_widgets", {}).get("scan_diff")

    def _set_scan_label(self, text):
        btn = self._scan_button()
        if btn is not None:
            btn.setText(text)

    def _start_scan_poll(self):
        """16ms 一轮取队列里最新的进度;队列里同一轮的多条只留最后一条,免得一帧画几十次。"""
        t = getattr(self, "_scan_poll_timer", None)
        if t is None:
            t = QtCore.QTimer(self)
            t.setInterval(16)
            t.timeout.connect(self._poll_scan_progress)
            self._scan_poll_timer = t
        t.start()

    @QtCore.Slot()
    def _poll_scan_progress(self):
        import queue
        q = getattr(self, "_scan_progress", None)
        if q is None or not self._scanning:
            self._stop_scan_poll()
            return
        latest = None
        try:
            while True:
                msg = q.get_nowait()
                if msg is None:               # 扫描器报「进度到头了」;结果还在后头,不能停轮询
                    break
                latest = msg
        except queue.Empty:
            pass
        if latest is not None:
            current = latest[0]
            total = getattr(self, "_scan_total", 0)
            self._set_scan_label(trp("⏳ 解析中 ({0}/{1})", current, total) if total > 0
                                 else tr("⏳ 解析中..."))

    def _stop_scan_poll(self):
        t = getattr(self, "_scan_poll_timer", None)
        if t is not None:
            t.stop()
        self._scan_progress = None
        btn = self._scan_button()
        if btn is not None and hasattr(btn, "set_scanning"):
            btn.set_scanning(False)
        self._set_scan_label(tr("🔍 扫描差异"))

    # ---- 扫描前:清单里源 mods 找不到的行标红 ----
    def _mark_missing_before_scan(self, src):
        """返回缺失条目名列表,并把对应行标红(文字一改就清掉,和「检查是否存在」同一个机制)。"""
        from core.list_ops import missing_mod_rows
        try:
            rows, names = missing_mod_rows(src, self.mod_text.toPlainText())
        except Exception:
            return []
        if rows:
            self._set_check_marks(self.mod_text, ((line, "missing") for line in rows))
        return names

    @QtCore.Slot()
    def _on_diff_view_destroyed(self, token=None):
        # 窗口关了(WA_DeleteOnClose)就放掉引用,下次扫描新建。
        # destroyed 是在下一轮事件循环才发的:重新扫描时旧窗口的 destroyed 会晚于新窗口的创建,
        # 这时 _diff_view 已经是新的了——只有「当前这一个」销毁才放引用、才解锁,
        # 否则旧窗口迟到的信号会把新窗口的编辑锁解掉。
        if token is not None and token is not self._diff_view_token:
            return
        self._diff_view = None
        self._diff_view_paths = None
        self._unlock_edit("diff")

    @QtCore.Slot(str)
    def _on_scan_failed(self, msg):
        self._scanning = False
        self._stop_scan_poll()
        self._refresh_busy_state()
        self.log(trp("❌ 扫描出错: {0}", msg), "ERROR")
        # 窗口收在托盘里就发系统通知,别突然弹模态框;在前台就弹出来(同 Tk 的 _finish_scan)
        if self._in_tray():
            self._notify(tr("扫描模组差异"), trp("扫描出错：{0}", msg))
        else:
            QtWidgets.QMessageBox.critical(
                self, tr("扫描错误"), trp("扫描过程中发生异常：{0}", msg))

    @QtCore.Slot()
    def _scan_ended(self):
        """扫描失败时复位忙态(成功路径在 _show_diff_result 里复位)。"""
        self._scanning = False
        self._stop_scan_poll()
        self._refresh_busy_state()

    def _in_tray(self):
        """窗口现在是不是收在系统托盘里(托盘里时别弹模态框、别突然开新窗口)。"""
        return bool(getattr(self, "_hidden_in_tray", False))

    @QtCore.Slot(object)
    def _show_diff_result(self, result):
        """主线程:扫描完成,打开差异窗口。"""
        self._scanning = False
        self._stop_scan_poll()
        self._refresh_busy_state()
        # scan_mod_differences 约定:None=路径/mods目录不存在,[]=无差异,list=有差异
        if result is None:
            self.log(tr("⚠️ 扫描失败:源或目标缺少 mods 目录"), "WARNING")
            QtWidgets.QMessageBox.warning(
                self, tr("提示"), tr("源或目标实例下找不到 mods 目录,无法扫描差异"))
            return
        if not result:
            self.log(tr("📊 扫描完成：无差异"), "INFO")
            if self._in_tray():
                self._notify(tr("扫描模组差异"), tr("两个 mods 目录完全一致，没有差异"))
            else:
                QtWidgets.QMessageBox.information(self, tr("提示"),
                                                  tr("源和目标的模组列表一致,没有差异"))
            return
        self.log(trp("📊 扫描完成，发现 {0} 项差异", len(result)), "OK")
        if self._in_tray():
            # 窗口挂在托盘里:别突然弹出差异窗口,先压着,等叫回主界面再开
            self._pending_diff = result
            self._notify(tr("扫描模组差异"), trp("发现 {0} 项差异，点托盘图标查看", len(result)))
            return
        self._open_diff_view(result)

    def _flush_pending_diff(self):
        """窗口从托盘叫回来时,把之前压着的差异窗口补开出来。"""
        result, self._pending_diff = getattr(self, "_pending_diff", None), None
        if result:
            self._open_diff_view(result)

    def _apply_diff_selection(self, selected):
        """差异窗口点「应用所选」:把选中的模组**替换**进清单。

        ⚠ 是替换不是追加 —— 同 Tk mw_migration 的 apply_callback（先 delete 再 insert）。
        之前这里把新选的拼到旧清单后面，扫一次差异再点应用，清单就从 377 条涨到两千多条。

        清单为空时不动：用户取消勾选后点应用，不该把整份清单清空。
        """
        names = [str(x) for x in (selected or []) if x]
        if not names:
            return 0
        self._replace_text(self.mod_text, "\n".join(names))
        self.log(trp("✅ 从差异扫描中导入了 {0} 个模组", len(names)), "SUCCESS")
        try:
            self.save_config()
        except Exception:
            pass
        self._refresh_badges()
        return len(names)

    def _open_diff_view(self, result):
        """开差异窗口(进程内,不需要子进程/pump)。"""
        try:
            from ui import qt_diff_view
            if not qt_diff_view.available():
                raise ImportError("qt_diff_view not available")

            def apply_cb(selected):
                self._apply_diff_selection(selected)

            # QtDiffView 是独立的顶层 QWidget，不作为主窗口子控件嵌入。
            old = getattr(self, "_diff_view", None)
            if old is not None:
                try:
                    old.close()
                except Exception:
                    pass
            view = qt_diff_view.QtDiffView(
                result, self.theme, apply_callback=apply_cb,
                card_matching=bool(self.config.get("card_matching", True)),
                source_path=self.source_path)
            view.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
            token = object()
            self._diff_view_token = token
            view.destroyed.connect(lambda *_, t=token: self._on_diff_view_destroyed(t))
            self._diff_view = view
            self._diff_view_paths = (Path(self.source_path), Path(self.target_path))
            self._lock_edit("diff")
            view.show_centered()
        except Exception as e:
            self.log(trp("打开差异窗口失败: {0}", str(e)), "ERROR")
            QtWidgets.QMessageBox.critical(self, tr("错误"),
                                           trp("差异窗口不可用: {0}", str(e)))

    # ---------------- 出错条目:标记 / 定位(规则同 Tk 版 mw_log) ----------------
    # 日志行级别 → QTextBlock.userState。0 = 普通;只有 2/3 的行响应双击定位
    _LOG_LEVEL_CODES = {"INFO": 1, "WARNING": 2, "ERROR": 3, "OK": 4, "SUCCESS": 4,
                        "SIMULATE": 5, "PLAIN": 6}

    def _list_pages(self):
        return ((0, self.mod_text, tr("模组清单")),
                (1, self.config_text, tr("config 清单")),
                (2, self.extra_text, tr("其它文件")))

    def _find_entry_in(self, text):
        """不解析日志格式:拿三个清单的条目名去这段文字里找,第一个被提到的就是它。

        返回 (页索引, 行号0起, 条目名) 或 None。
        """
        if not text:
            return None
        for idx, box, _ in self._list_pages():
            for i, line in enumerate(box.toPlainText().splitlines()):
                name = Path(line.strip()).name
                if name and name in text:
                    return idx, i, name
        return None

    def _mark_failed_from_log(self, text):
        hit = self._find_entry_in(text)
        if hit is None:
            return
        idx, _, name = hit
        if all(name != n for _, n in self._failed_items):
            self._failed_items.append((idx, name))
            self._refresh_fail_button()

    def _clear_fail_marks(self):
        self._failed_items = []
        self._fail_cursor = 0
        self._refresh_fail_button()

    def _refresh_fail_button(self):
        n = len(self._failed_items)
        if hasattr(self, "fail_btn"):
            self.fail_btn.setText(tr("📍 定位错误") + ((" (%d)" % n) if n else ""))
            self.fail_btn.setEnabled(bool(n))

    def _goto_next_fail(self):
        if not self._failed_items:
            return
        idx, name = self._failed_items[self._fail_cursor % len(self._failed_items)]
        self._fail_cursor = (self._fail_cursor + 1) % len(self._failed_items)
        box = self._list_pages()[idx][1]
        for i, line in enumerate(box.toPlainText().splitlines()):
            if Path(line.strip()).name == name:
                self._goto_list_line(idx, box, i)
                return
        self.log(trp("ℹ️ 「{0}」已经不在清单里了", name), "INFO")

    def _locate_from_log_line(self, block):
        """双击日志行:只有错误/警告行才定位(普通行双击没反应,同 Tk 版)。"""
        try:
            if block.userState() not in (2, 3):
                return
            text = block.text().strip()
        except Exception:
            return
        hit = self._find_entry_in(text)
        if hit is None:
            self.toast(tr("这一行没提到清单中的条目,无法定位"), "info", ms=2500, key="locate")
            return
        self._goto_list_line(hit[0], self._list_pages()[hit[0]][1], hit[1])

    def _goto_list_line(self, idx, box, line_no):
        """切到对应页签 → 选中那一行 → 滚到可见 → 闪三下(240ms 一次)。"""
        self.tabs.setCurrentIndex(idx)
        blk = box.document().findBlockByNumber(line_no)
        if not blk.isValid():
            return
        cur = QtGui.QTextCursor(blk)
        cur.select(QtGui.QTextCursor.LineUnderCursor)
        box.setTextCursor(cur)
        box.ensureCursorVisible()
        box.setFocus()
        color = QtGui.QColor(self.theme.get("fail_fg", "#e53935"))
        color.setAlpha(90)

        def flash(i):
            sel = QtWidgets.QTextEdit.ExtraSelection()
            sel.cursor = QtGui.QTextCursor(blk)
            sel.format.setBackground(color)
            sel.format.setProperty(QtGui.QTextFormat.FullWidthSelection, True)
            box.setExtraSelections([sel] if i % 2 == 0 else [])
            if i < 5:
                QtCore.QTimer.singleShot(240, lambda: flash(i + 1))
        flash(0)

    def _clear_log(self):
        """清空显示(完整日志仍留在文件里)。

        「定位错误」的条目来自三个清单,和日志文字无关 —— 清日志不该把它一起清掉:
        迁移部分失败时界面会提示「点「📍 定位错误」查看」,清一次日志就把这个入口废了。
        """
        self._flush_log_fades()
        self._log_fade_recent = []
        self.log_text.clear()
        self._smart_log.clear()
        # 清空后视口必然在底部:未读归零、浮动按钮收起
        self._log_following, self._log_unread = True, 0
        self._refresh_log_jump()
        big = getattr(self, "_log_big_text", None)
        if big is not None:
            big.clear()
            self._big_start = None
            self._update_big_pages()
            lbl = getattr(self, "_log_big_count", None)
            if lbl is not None:
                lbl.setText(trp("共 {0} 行", 0))
            self._log_big_count_display = 0
            # 清空后放大窗视口也在底部:未读归零、浮动按钮收起
            self._log_big_following, self._log_big_unread = True, 0
            self._refresh_big_log_jump()
        if hasattr(self, "_session_log"):
            try:
                self._session_log.clear()
            except Exception:
                pass

    def _refresh_log_status(self):
        """完整日志写盘失败时,在日志区下方常驻一行红字;正常时留空(同 Tk 的 `_冲写日志`)。

        界面上只显示最近几千行,完整日志在磁盘文件里。写盘失败(磁盘满 / 没权限)时用户
        以为日志都存着,其实没有 —— 不提示的话要到想翻旧日志时才发现。
        """
        label = getattr(self, "log_status_label", None)
        store = getattr(self, "_session_log", None)
        if label is None or store is None:
            return
        error = getattr(store, "error", None)
        text = trp("完整日志保存失败：{0}", error) if error else ""
        if label.text() != text:
            label.setText(text)
            label.setVisible(bool(text))


    def _fade_rate_ok(self):
        """最近 200ms 内写进来的行数是否还够少(同 Tk _fade_log_line 的滑动窗口)。

        每写一行都要记一次账,不管这一行最后淡不淡 —— 窗口是按**写入节奏**算的,
        跳过记账会让节流永远认为"很闲"。
        """
        now = time.perf_counter()
        recent = self.__dict__.setdefault("_log_fade_recent", [])
        recent.append(now)
        del recent[:-10]
        return sum(1 for t in recent if now - t <= _LOG_FADE_WINDOW) <= _LOG_FADE_BUDGET

    def _discard_fade(self, anim):
        anim.stop()
        for box in anim.editors:
            box.update_arrival(anim)
            box.arrivals.pop(anim, None)
            if not box.arrivals and not getattr(box, "_sw_active", False):
                box.motion.stop()
        self._log_fade_anims.remove(anim)
        anim.deleteLater()

    def _flush_log_fades(self):
        for anim in list(getattr(self, "_log_fade_anims", ())):
            self._discard_fade(anim)

    def _fade_log_block(self, main, big):
        """同一条新日志在两个跟尾视口共用时间轴，按实际输出速度节流。"""
        if not self._fade_rate_ok():
            # 突然开始刷屏时，前几行也立即落定，避免后写入的行反而先出现。
            if getattr(self, "_log_fade_anims", None):
                self._flush_log_fades()
            return
        scale = fx.anim_scale()
        if scale <= 0:
            return
        editors = [box for box in (main, big) if box is not None and box.isVisible()
                   and not box.textCursor().hasSelection() and not box.extraSelections()]
        if not editors:
            return
        animations = self.__dict__.setdefault("_log_fade_anims", [])
        while len(animations) >= _LOG_FADE_MAX_ANIMS:
            self._discard_fade(animations[0])
        anim = FrameAnim(self)
        anim.editors = editors
        # 同帧写入的几行稍微错开，不排队等上一行动画结束。
        delay = min(2, sum(a.currentValue() <= 0 for a in animations)) * 30
        anim.setDuration(max(1, round((180 + delay) * scale)))
        anim.setStartValue(-delay / 180)
        anim.setEndValue(1.0)
        for box in editors:
            box.arrivals[anim] = box.document().lastBlock().previous()
            anim.valueChanged.connect(lambda _, ed=box: ed.update_arrival(anim))
        anim.finished.connect(lambda: self._discard_fade(anim))
        animations.append(anim)
        anim.start()

    # ---------------- 执行日志「回到底部」浮动按钮(同 Tk ui/live_log.LiveLogView) ----------------
    @staticmethod
    def _editor_at_bottom(editor, tol=2):
        """滚动条是不是已经停在最后一行(同 Tk LiveLogView.at_bottom,给一点像素容差)。

        主日志和执行日志放大窗共用 LogEdit。
        """
        try:
            bar = editor.verticalScrollBar()
            return bar.value() >= bar.maximum() - tol
        except (AttributeError, RuntimeError):      # 窗口销毁途中被 resize 事件叫到
            return True

    def _refresh_jump_button(self, btn, editor, unread):
        """按「还跟不跟尾」显示/收起一颗 LogJumpButton,并换文案(同 Tk LiveLogView._show_button)。

        跟到底部 → 清未读、收起;没跟到底部 → 浮出来:有未读写「↓ 新日志 N 行」,
        没有就写「↓ 回到底部」。主日志和放大日志共用一个实现,免得两套判定慢慢跑偏。
        返回 (是否仍在跟尾, 未读数) —— 调用方据此更新自己的状态。
        """
        if btn is None:
            return True, 0
        following = self._editor_at_bottom(editor)
        if following:
            unread = 0
        try:
            if following:
                btn.hide()
                return True, 0
            caption = (trp("↓ 新日志 {0} 行", unread) if unread
                       else tr("↓ 回到底部"))
            if btn.text() != caption:
                btn.setText(caption)        # 宽度按文字量:改完要再贴一次角
            btn.place_at_corner()
            if btn.isHidden():              # isHidden 只认「自己是否被 hide」,不看父窗口
                # 只在首次浮出来时抬一次层级:迁移时这函数每写一行都要进一次,
                # 每条 raise_ 都要重排窗口的 Z 序,白白吃掉日志刷新的预算
                btn.show()
                btn.raise_()
        except RuntimeError:                # 窗口销毁途中(定时器/信号还没断干净)
            pass
        return following, unread

    def _log_at_bottom(self):
        """视口是不是已经停在最后一行(同 Tk LiveLogView.at_bottom)。"""
        return self._editor_at_bottom(self.log_text)

    def _on_log_scrolled(self, _value=None):
        """滚动条一动就重判一次(滚轮、拖滑块、键盘、总览条跳转都会走到这里)。"""
        if getattr(self, "_log_scroll_guard", False):
            return
        if self.log_text.arrivals and not self._log_at_bottom():
            self.log_text.finish_arrivals()
        self._refresh_log_jump()

    def _refresh_log_jump(self):
        """按「还跟不跟尾」显示/收起主日志的浮动按钮,并换文案。"""
        btn = getattr(self, "log_jump", None)
        if btn is None:
            return
        self._log_following, self._log_unread = self._refresh_jump_button(
            btn, self.log_text, int(getattr(self, "_log_unread", 0) or 0))

    # ---- 放大日志窗的那一颗(同一套判定,状态独立) ----
    def _on_big_log_scrolled(self, _value=None):
        if getattr(self, "_log_big_scroll_guard", False):
            return
        if self._log_big_text.arrivals and not self._editor_at_bottom(self._log_big_text, 4):
            self._log_big_text.finish_arrivals()
        self._refresh_big_log_jump()

    def _refresh_big_log_jump(self):
        """按「还跟不跟尾」显示/收起放大日志窗的浮动按钮。"""
        btn = getattr(self, "log_big_jump", None)
        box = getattr(self, "_log_big_text", None)
        if btn is None or box is None:
            return
        self._log_big_following, self._log_big_unread = self._refresh_jump_button(
            btn, box, int(getattr(self, "_log_big_unread", 0) or 0))

    def _scroll_big_log_to_bottom(self):
        """放大窗整份重建 / 刚打开:把视口钉到底部并恢复跟尾。

        刚 show() 的窗口还没算布局,滚动条 maximum() 是 0;这种时候调用方要么等
        下一轮事件循环再调,要么就当「暂时还在底部」处理 —— 这里两者都兜住。
        """
        box = getattr(self, "_log_big_text", None)
        if box is None:
            return
        bar = box.verticalScrollBar()
        self._log_big_scroll_guard = True
        try:
            bar.setValue(bar.maximum())
        finally:
            self._log_big_scroll_guard = False
        self._log_big_following, self._log_big_unread = True, 0
        self._refresh_big_log_jump()

    def _log_big_jump_to_bottom(self):
        """放大日志窗:滚到最后一行并恢复跟尾(同 Tk LiveLogView.jump_to_bottom)。"""
        self._scroll_big_log_to_bottom()

    def _log_jump_to_bottom(self):
        """滚到最后一行并恢复跟尾(同 Tk LiveLogView.jump_to_bottom)。"""
        bar = self.log_text.verticalScrollBar()
        # 这一句 setValue 会触发 valueChanged:挡住那次重判,否则「跟尾」会先被
        # 判成丢失、再被翻转回来,按钮闪一下
        self._log_scroll_guard = True
        try:
            bar.setValue(bar.maximum())
        finally:
            self._log_scroll_guard = False
        self._log_following, self._log_unread = True, 0
        self._refresh_log_jump()

    # 颜色角色跟随文字，换肤无需重跑分类，也不覆盖块级别、链接、粗体或选区。
    _LOG_ROLE = QtGui.QTextFormat.UserProperty + 2
    _LOG_KEYS = {"INFO": "log_info_fg", "WARNING": "log_warning_fg",
                 "ERROR": "log_error_fg", "PLAIN": "log_error_fg",
                 "OK": "log_success_fg", "SUCCESS": "log_success_fg",
                 "SIMULATE": "log_simulate_fg"}

    def _set_log_video(self, enabled):
        if enabled == (self._video_log_colors is not None):
            return
        self._flush_log_fades()
        self._video_log_colors = {} if enabled else None
        self._refresh_log_colors({}, main_only=True)
        self.log_text.update()

    def _refresh_log_colors(self, previous, *, main_only=False):
        # 只换强调色时跳过整份文档，日志正文或错误底色单独改变时仍须重刷。
        if all(previous.get(key) == value for key, value in self.theme.items()
               if key.startswith("log_") or key in ("fg", "bg", "danger_bg")):
            return
        if self._video_log_colors is not None:
            from ui.qt_main.backdrop import video_log_colors
            self._video_log_colors = video_log_colors(self.theme)
        boxes = (self.log_text,) if main_only else (self.log_text, getattr(self, "_log_big_text", None))
        for box in boxes:
            if box is None or (box is not self.log_text and not box.isVisible()):
                continue  # 放大窗重开时会按当前主题从原始记录重建
            formats = {}
            colors = self.theme
            box.colors.set_theme(self.theme)
            if box is self.log_text and self._video_log_colors:
                colors = {**colors, **self._video_log_colors}
            doc = box.document()
            revision = doc.revision()
            cur = QtGui.QTextCursor(doc)
            # 每行由一次 insertText 写入。缓存格式索引，连续同色的整段只合并一次。
            roles = {i: fmt.property(self._LOG_ROLE) for i, fmt in enumerate(doc.allFormats())}
            block = doc.begin()
            cur.beginEditBlock()
            try:
                while block.isValid():
                    if block.length() <= 1:
                        block = block.next()
                        continue
                    role = roles.get(block.begin().fragment().charFormatIndex())
                    if not role or role not in self.theme:
                        block = block.next()
                        continue
                    if role not in formats:
                        fmt = QtGui.QTextCharFormat()
                        fmt.setForeground(QtGui.QColor(colors[role]))
                        if role == "log_error_fg":
                            fmt.setBackground(QtGui.QColor(self.theme["danger_bg"]))
                        formats[role] = fmt
                    cur.setPosition(block.position())
                    block = block.next()
                    while (block.isValid() and block.length() > 1
                           and roles.get(block.begin().fragment().charFormatIndex()) == role):
                        block = block.next()
                    end = block.position() if block.isValid() else doc.characterCount()
                    cur.setPosition(end - 1, QtGui.QTextCursor.KeepAnchor)
                    cur.mergeCharFormat(formats[role])
            finally:
                cur.endEditBlock()
            overview = self.log_overview if box is self.log_text else self._log_big_overview
            overview.text_recolored(revision)

    def _log_format(self, message, level):
        role = self._LOG_KEYS.get(level, "fg")

        # INFO 行再按内容叠一个子类颜色（阶段/统计/提示/操作/通过），与 Tk 共用
        # ui/log_kinds.py 的同一张表：级别不变，红底、定位错误、总览条照旧只认级别。
        kind = None
        kind_bold = False
        if level == "INFO":
            try:
                from ui import log_kinds as _lk
                kind = _lk.classify(str(message))
                if kind is not None:
                    kind_bold = bool(_lk.LINE_KINDS[kind][3])
                    role = _lk.LINE_KINDS[kind][1]
            except Exception:
                kind = None
        color = self.theme.get(role, self.theme.get("fg", "#000"))

        fmt = QtGui.QTextCharFormat()
        fmt.setProperty(self._LOG_ROLE, role)
        fmt.setForeground(QtGui.QColor(color))
        if kind_bold:
            fmt.setFontWeight(QtGui.QFont.Bold)
        if level in ("ERROR", "PLAIN"):
            # 同 Tk：ERROR 整行铺淡红底（theme["danger_bg"]）
            fmt.setBackground(QtGui.QColor(self.theme.get("danger_bg", "#ffc7c7")))
        return fmt

    def _record_log(self, message, level):
        """完整日志保留配置变动等记录，主视图只展示任务相关内容。"""
        from utils import secrets
        from utils.textsafe import 可见 as _可见文本
        message = tr(_可见文本(secrets.redact(message)))
        # 先写进 session_log,它落盘带时间戳;主界面日志区只留最近几千行
        if hasattr(self, "_session_log"):
            try:
                self._session_log.append(message, level, save=True)
            except Exception:
                pass
            self._refresh_log_status()
        return message

    def _mark_log_blocks(self, cursor, message, level):
        block = cursor.block().previous()
        for _ in range(message.count("\n") + message.count("\u2029") + 1):
            if not block.isValid():
                break
            block.setUserState(self._LOG_LEVEL_CODES.get(level, 0))
            block = block.previous()

    @QtCore.Slot(str, str)
    def log(self, message, level="INFO"):
        """写日志到执行日志区(支持级别配色)。

        加 @Slot 是为了能被 QMetaObject.invokeMethod 从后台线程跨线程调用
        (扫描线程报错时走这条路)。worker的日志走 log_signal→log,属正常信号连接。
        与 Tk 版同一套流程:redact → session_log.append → mark_failed_from_log。
        """
        if level == "WARN":
            level = "WARNING"
        message = self._record_log(message, level)

        folded = self._smart_log.append(message, level)
        if folded:
            if not self._log_following:
                self._log_unread += 1
            if getattr(self, "_log_big_view", None) and self._log_big_view.isVisible():
                big = self._append_big_log(message, self._log_format(message, level), level)
                self._fade_log_block(None, big)
            return
        # QTextCursor 也会把 Unicode 段落分隔符当成新块，先给这批行留足空间。
        extra = message.count("\n") + message.count("\u2029")
        if extra:
            doc = self.log_text.document()
            doc.setMaximumBlockCount(doc.maximumBlockCount() + extra)
        fmt = self._log_format(message, level)
        # 放大窗有实色底，仍用原格式。只在它打开时才需要保留一份副本。
        big_fmt = fmt
        if self._video_log_colors:
            override = self._video_log_colors.get(fmt.property(self._LOG_ROLE))
            if override:
                if getattr(self, "_log_big_view", None) and self._log_big_view.isVisible():
                    big_fmt = QtGui.QTextCharFormat(fmt)
                fmt.setForeground(QtGui.QColor(override))
        bar = self.log_text.verticalScrollBar()
        follow_tail = bar.value() >= bar.maximum() - 4
        old_scroll = bar.value()
        # 跟尾被用户打断时,新写进来的一行算「未读」(同 Tk:unread = 序号差)
        self._log_following = follow_tail
        if not follow_tail:
            self._log_unread = int(getattr(self, "_log_unread", 0)) + 1
        # 使用独立的写入光标。换肤反馈和延迟保存日志都不应取消用户正在复制的选区。
        cursor = QtGui.QTextCursor(self.log_text.document())
        cursor.movePosition(QtGui.QTextCursor.End)

        # 插入带颜色的文本;块级别记进 userState,双击定位时据此只认错误/警告行
        cursor.insertText(str(message) + "\n", fmt)
        blk = None
        try:
            blk = cursor.block().previous()      # 刚插完的那一行(光标已到下一空行)
            self._mark_log_blocks(cursor, message, level)
            # 行距:Tk 的日志框是 spacing1=1 + spacing3=1;QSS 没有 line-height,
            # 只能逐块钉成「行高 + 2(物理)」,否则中英文行高会随字形忽高忽低。
            from ui.qt_main.grad_button import tk
            bf = blk.blockFormat()
            bf.setLineHeight(float(QtGui.QFontMetrics(self.log_text.font()).lineSpacing()
                                   + int(round(tk(2)))),
                             QtGui.QTextBlockFormat.FixedHeight.value)
            cur2 = QtGui.QTextCursor(blk)
            cur2.setBlockFormat(bf)
        except Exception:
            pass
        # 超上限时**批量**裁旧行(别让 Qt 逐行裁,见 _trim_log_head)
        trimmed_px = self._trim_log_head(self.log_text)
        if level == "ERROR":
            self._mark_failed_from_log(str(message))

        # 自动滚到底部。用户正往回翻时,删掉的开头几行会把内容整体上移,
        # 滚动位置减去同样的高度,看着才是"内容没动"(滚动值是像素)
        # 这两句会触发滚动条的 valueChanged:程序自己挪的时候别让「跟尾」被误判
        self._log_scroll_guard = True
        try:
            if not self.log_text.textCursor().hasSelection():
                self.log_text.setTextCursor(cursor)
            bar.setValue(bar.maximum() if follow_tail else max(0, old_scroll - trimmed_px))
        finally:
            self._log_scroll_guard = False
        self._refresh_log_jump()
        big = self._append_big_log(str(message), big_fmt, level)
        self._fade_log_block(self.log_text if follow_tail else None, big)

    def _trim_log_head(self, box):
        """超出行数上限时,一次从开头裁掉一批,返回裁掉的高度(像素)。

        为什么不用 document.setMaximumBlockCount 直接兜住:它是"每插一行裁一行",
        每裁一次都要把整篇文档的块号往前挪 —— 5000 行档案下单次 3.5ms,而完全不裁
        只要 0.9ms。迁移时每秒几百行,时间全挤在裁剪上,UI 线程被占满:总览条还在
        动,日志文字却刷不出来,整个程序发卡。这里把硬上限放宽 _LOG_TRIM_BATCH 行,
        攒够一批再删:同样 ~3.5ms 摊到 1024 行,每行 0.004ms。

        返回值给调用方补滚动位置用(QTextEdit 的滚动值是**像素**,不是行号):
        用户正往回翻时,删掉的开头几行会让内容整体上移,把滚动值减去同样的高度,
        看着才是"内容没动"。日志行是逐块钉死的固定行高,乘一下就是准的。
        """
        doc = box.document()
        # 攒够一批才动手:文档先长到硬上限,再一次性删回 _LOG_KEEP。
        # 分批太小就等于退化成逐行裁,正是要避免的那种。
        limit = _LOG_KEEP + _LOG_TRIM_BATCH
        if box is self.log_text:
            limit += self._smart_log.detail_count
        if doc.blockCount() < limit:
            if doc.maximumBlockCount() != limit:
                doc.setMaximumBlockCount(limit)
            return 0
        n = doc.blockCount() - limit + _LOG_TRIM_BATCH
        if box is self.log_text:
            n = self._smart_log.trim(n)
        try:
            line_h = float(doc.firstBlock().blockFormat().lineHeight())
        except Exception:
            line_h = 0.0
        try:
            cur = QtGui.QTextCursor(doc)
            cur.setPosition(0)
            cur.movePosition(QtGui.QTextCursor.NextBlock,
                             QtGui.QTextCursor.KeepAnchor, n)
            cur.removeSelectedText()
            if box is self.log_text:
                doc.setMaximumBlockCount(self._smart_log.limit + self._smart_log.detail_count)
        except Exception:
            return 0
        return int(round(max(0.0, line_h) * n))

    def save_config(self):
        """保存配置(继承Tk版的键名,无缝切换)。

        ⚠ 只写 Qt 这一侧拥有的键（core.config_schema.QT_WRITE_KEYS）。
        以前以 `dict(self.config)` 打底整份回写，而 `self.config` 是**启动时的
        磁盘快照**：启动后用户在外部手改过配置文件（比如手删一个键），下一次
        保存就把整份旧快照盖回去，删掉的键会「复活」。不属于 Qt 的键交给
        `save_raw_config` 的读-改-写保留，那才是磁盘上的真值。
        """
        try:
            rendered = {
                "source": self.source_path,
                "target": self.target_path,
                "world": self.world_name,
                "dry_run": self.dry_run,
                "overwrite": self.overwrite_mods,
                "extra_conflict": self.extra_conflict,
                "mod_list": self.mod_text.toPlainText().strip(),
                "config_list": self.config_text.toPlainText().strip(),
                "extra_list": self.extra_text.toPlainText().strip(),
                "list_tab": self.tabs.currentIndex(),
                "edit_enabled": self._edit_enabled_for_config(),
                "blank_exit_edit": bool(self.blank_exit_edit),
                "sfx_on": bool(self.config.get("sfx_on", False)),
                "sfx_hover": str(self.config.get("sfx_hover") or ""),
                "sfx_press": str(self.config.get("sfx_press") or ""),
            }
            if not self._persist_config(config_schema.qt_write_plan(self.config, rendered)):
                return False
            self._log_saved_soon()
            return True
        except Exception as e:
            self.log(trp("保存配置失败: {0}", str(e)), "ERROR")
            return False

    def _persist_config(self, values):
        try:
            if save_raw_config(values):
                return True
        except Exception as exc:
            print(f"[Qt] save_raw_config: {exc}", file=sys.stderr)
        timer = getattr(self, "_log_saved_timer", None)
        if timer is not None:
            timer.stop()
        message = tr("配置未能保存，当前更改可能在重启后丢失。")
        self.log(message, "ERROR")
        self.toast(message, "error", key="settings_save_failed")
        return False

    def _log_saved_soon(self):
        """合并短时间内的成功保存记录，只写入完整日志。"""
        timer = getattr(self, "_log_saved_timer", None)
        if timer is None:
            timer = QtCore.QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._log_saved_now)
            self._log_saved_timer = timer
        timer.start(220)

    def _log_saved_now(self):
        """计时到了才写。窗口正好在这一拍被销毁时静默收手,不让异常冒进 Qt 的事件循环。"""
        try:
            self._record_log(tr("配置已保存"), "OK")
        except RuntimeError:
            pass

    # ---------------- 托盘 / 关闭行为(对齐 Tk 版 app.py 的 on_closing) ----------------
    def attach_tray(self, tray, notify_cb=None):
        """由 app.py 注入托盘(QtTray);没有托盘时不调,关窗即退出。"""
        self._tray = tray
        self._notify_cb = notify_cb
        tray.open_requested.connect(self.show_from_tray)
        tray.exit_requested.connect(self._tray_exit)
        tray.close_to_tray_toggled.connect(
            lambda on: self.set_close_action("tray" if on else "exit"))
        tray.set_close_to_tray(self.close_action != "exit")

    def set_close_action(self, action, save=True):
        if action not in ("ask", "tray", "exit"):
            return
        self.close_action = action
        self.config["close_action"] = action
        tray = getattr(self, "_tray", None)
        if tray is not None:
            tray.set_close_to_tray(action != "exit")
        if save:
            self.save_config()

    def busy_task_name(self):
        """当前在跑的文件任务名;没有返回 None。关窗/托盘退出都问这一句。"""
        if self._migration_running:
            return tr("迁移")
        if getattr(self, "_scanning", False):
            return tr("扫描模组差异")
        if getattr(self, "_countdown_timer", None) is not None:
            return tr("开始前倒计时")
        rb = getattr(self, "_rollback_busy", None)
        if callable(rb) and rb():
            return tr("回滚")
        # 崩溃诊断的后台分析也算：它的 QThread 不挂在窗口下面，进程直接退出会
        # fail-fast（实测 0xC0000409）。算进忙态，关窗就会走「等它结束」那条路。
        cw = getattr(self, "_crash_win", None)
        if cw is not None and getattr(cw, "is_analysing", lambda: False)():
            return tr("崩溃诊断")
        # 区块管理的扫描/删除/导出/导入同样是后台 QThread，算进忙态
        kw = getattr(self, "_chunk_win", None)
        if kw is not None and getattr(kw, "is_analysing", lambda: False)():
            return tr("区块管理")
        return None

    def show_from_tray(self):
        self._hidden_in_tray = False
        tray = getattr(self, "_tray", None)
        if tray is not None:
            tray.set_tooltip(tr("Minecraft 整合包迁移工具"))
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()
        self._force_foreground()
        self._flush_pending_diff()

    def _force_foreground(self):
        """二次启动时唤起主窗口。

        Windows 的前台锁会让「不是前台进程」的 SetForegroundWindow 被忽略,
        Qt 的 raise_()+activateWindow() 在二次启动叫回主窗口时就是任务栏闪一下、窗口还压在后面。
        做法:最小化先还原 → SetForegroundWindow → 临时 HWND_TOPMOST 再摘掉(能绕开前台锁)。
        """
        if sys.platform != "win32":
            return
        try:
            import ctypes
            u32 = ctypes.windll.user32
            hwnd = int(self.winId())
            SW_RESTORE, SW_SHOW = 9, 5
            HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
            SWP_NOSIZE, SWP_NOMOVE, SWP_SHOWWINDOW = 0x0001, 0x0002, 0x0040
            u32.ShowWindow(hwnd, SW_RESTORE if u32.IsIconic(hwnd) else SW_SHOW)
            u32.SetForegroundWindow(hwnd)
            u32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                             SWP_NOSIZE | SWP_NOMOVE | SWP_SHOWWINDOW)
            u32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE)
        except Exception:
            pass

    def hide_to_tray(self):
        self._hidden_in_tray = True
        tray = getattr(self, "_tray", None)
        if tray is not None:
            tray.set_tooltip(tr("Minecraft 整合包迁移工具(后台运行中,点这里打开)"))
        self.hide()
        if not getattr(self, "_tray_tip_shown", False):
            self._tray_tip_shown = True
            self._notify(tr("已收进系统托盘"),
                         tr("程序仍在后台运行。点托盘图标可重新打开,右键可退出。"))

    def _notify(self, title, msg):
        cb = getattr(self, "_notify_cb", None)
        if cb is not None:
            try:
                cb(title, msg)
                return
            except Exception:
                pass
        tray = getattr(self, "_tray", None)
        if tray is not None:
            tray.notify(title, msg)

    def _chunk_write_in_progress(self):
        window = getattr(self, "_chunk_win", None)
        if getattr(window, "is_writing", lambda: False)():
            QtWidgets.QMessageBox.warning(
                self, tr("区块管理"), tr("正在写入存档，请等写入完成后再退出。"))
            return True
        return False

    def _tray_exit(self):
        if self._chunk_write_in_progress():
            return
        busy = self.busy_task_name()
        if busy:
            r = QtWidgets.QMessageBox.warning(
                self, trp("⚠️ {0}进行中", busy),
                trp("{0}任务还在执行,现在退出会中断它,可能导致数据损坏。\n\n确定要退出吗?", busy),
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.No)
            if r != QtWidgets.QMessageBox.Yes:
                return
        self.request_quit()

    def request_quit(self):
        """真正退出:存盘 → 收崩溃分析线程 → 撤托盘 → 关会话日志 → 退出事件循环。"""
        if self._chunk_write_in_progress():
            return
        self._quitting = True
        # 等待后台线程可能耗时数秒，在此之前就要让下次启动改为等待交接。
        self.shutdown_started.emit()
        stopped = True
        try:
            self.save_config()
            cw = getattr(self, "_crash_win", None)
            if cw is not None:
                try:
                    cw.wait_all_workers(3000)
                except Exception:
                    pass
            kw = getattr(self, "_chunk_win", None)
            if kw is not None:
                try:
                    # 先让扫描在下一个区块/区域边界停下；进程池的剩余任务会在
                    # 父线程退出时被取消，不能刚点退出就卡在队列收尾上。
                    cancel = getattr(kw, "cancel_scan", None)
                    if cancel is not None:
                        cancel()
                    stopped = kw.wait_all_workers(3000)
                except Exception:
                    stopped = True
            tray = getattr(self, "_tray", None)
            if tray is not None:
                try:
                    tray.hide()
                except Exception:
                    pass
            self._close_session_log()
        finally:
            # 放在这里而不是 closeEvent 的 exit 分支：托盘菜单退出（_tray_exit）不经过
            # closeEvent；_quitting 已置位，窗口不再需要全进程事件。重复摘除是安全的。
            self._detach_app_event_filter()
            QtWidgets.QApplication.instance().quit()
            if not stopped:
                # 扫描线程 3 秒还没停（正在解压大区块 / 进程池收尾）：直接结束进程，
                # 否则 Windows 上托盘已撤、单实例锁还活着，用户再双击会“没反应”。
                os._exit(0)

    def _close_session_log(self):
        """同 Tk 版 _close_execution_log:退出前把会话日志文件关掉(Windows 下开着的文件删不掉)。"""
        store = getattr(self, "_session_log", None)
        if store is not None:
            try:
                store.close()
            except Exception:
                pass

    def _attach_app_event_filter(self):
        """把应用级事件过滤器装回 QApplication（showEvent 用）。

        摘除是单向的：request_quit 之后如果事件循环没结束、窗口又被叫回来
        （托盘、二次启动叫回），不装回去的话按音和「点空白处让清单失焦」就静默失效。
        重复调用是安全的，用 _app_filter_on 挡住。
        """
        if getattr(self, "_app_filter_on", False):
            return
        try:
            app = QtWidgets.QApplication.instance()
            if app is not None:
                app.installEventFilter(self)
                self._app_filter_on = True
        except Exception:
            pass

    def _detach_app_event_filter(self):
        """把构造时装到 QApplication 上的应用级事件过滤器摘掉(见 __init__ 里的 installEventFilter)。

        那个过滤器让本窗口收到进程内的**每一个**事件;窗口已经关闭/退出却还挂着它,
        Qt 就继续把事件分发给一个本该销毁的对象 —— 多开、反复开关窗口时是真实的泄漏
        (测试里每个用例都会漏一个窗口,几十个存活窗口叠起来就明显变慢)。
        重复摘除是安全的,仍然兜一层异常,别让关闭流程因为这里失败。
        """
        try:
            app = QtWidgets.QApplication.instance()
            if app is not None:
                app.removeEventFilter(self)
        except Exception:
            pass
        self._app_filter_on = False

    def closeEvent(self, event):
        """点 ❌:任务进行中只能收进托盘或取消;否则按 close_action 处理。"""
        if getattr(self, "_quitting", False):
            self._detach_app_event_filter()
            event.accept()
            return
        tray = getattr(self, "_tray", None)
        busy = self.busy_task_name()
        if busy:
            event.ignore()
            if tray is None:
                QtWidgets.QMessageBox.warning(
                    self, trp("⚠️ {0}进行中", busy),
                    trp("{0}任务正在执行,现在关闭会中断操作。\n\n请等任务结束后再关闭窗口。", busy))
                return
            r = QtWidgets.QMessageBox.question(
                self, trp("⚠️ {0}进行中", busy),
                trp("{0}任务正在执行,窗口不能直接关闭。\n\n「是」→ 收进系统托盘继续跑\n「否」→ 返回程序", busy),
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.No)
            if r == QtWidgets.QMessageBox.Yes:
                self.hide_to_tray()
            return

        if tray is None:
            self.save_config()
            self._close_session_log()
            self._detach_app_event_filter()
            event.accept()
            return

        action = self.close_action
        if action == "ask":
            from ui.qt_main.settings import ask_close_action
            action, remember = ask_close_action(self)
            if action is None:
                event.ignore()
                return
            if remember:
                self.set_close_action(action)
        event.ignore()
        if action == "tray":
            self.hide_to_tray()
        else:
            self.request_quit()          # 摘过滤器在 request_quit 里，托盘退出也走同一条
