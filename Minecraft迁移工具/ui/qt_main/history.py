# ui/qt_main/history.py
"""Qt 历史与回滚窗口。

- HistoryDialog:列出迁移档案(utils.history_store),右侧看详情,底部可回滚/删除/清空。
- RollbackWorker:后台 QThread 执行 core.migrator.do_restore(回滚读写大量文件,
  绝不能在主线程跑),日志用 Signal 送回主线程 —— 与 migration.py 同一套线程模式。
- PartPickerDialog:回滚前问「还原哪些类别」,只勾这份备份里实际有的。

回滚的 core 语义完全对齐 Tk 版 mw_migration.action_rollback:
  优先用「这条记录自己的备份」(get_record_backup_path);
  do_restore(parts=...) 执行;成功后 mark_rollback(target, record_id) 标记。
"""
import sys
from pathlib import Path

_QT_DIR = Path(__file__).resolve().parent.parent.parent / "_qt"
if _QT_DIR.is_dir() and str(_QT_DIR) not in sys.path:
    sys.path.insert(0, str(_QT_DIR))

from PySide6 import QtGui, QtWidgets, QtCore  # noqa: E402

from ui.qt_win import fit_window
from utils.i18n import tr, trp  # noqa: E402
from utils import history_store  # noqa: E402
from ui.qt_frame_anim import FrameAnim  # noqa: E402
from ui.qt_main.dialog_style import apply_button_styles, set_button_kind, theme_for  # noqa: E402
from ui.qt_main.smooth import StaticTextEdit, _SmoothWheel  # noqa: E402
from ui.qt_main.grad_button import GradientButton, tk  # noqa: E402

# 回滚类别的中文标签(键见 core.migrator._RESTORE_PARTS)
_PART_LABELS = {
    "mods": tr("模组 (mods)"),
    "config": tr("配置 (config)"),
    "saves": tr("存档 (saves)"),
    "files": tr("根目录文件 (options.txt 等)"),
    "extras": tr("其它文件(你清单里加的)"),
}
_PART_ORDER = ("mods", "config", "saves", "files", "extras")


class RollbackWorker(QtCore.QObject):
    """后台回滚 worker。放进 QThread,通过信号把日志/结果送回主线程。"""

    log_signal = QtCore.Signal(str, str)        # (message, level)
    finished_signal = QtCore.Signal(bool, str)  # (success, record_id)

    def __init__(self, tgt_path, backup_dir, record_id, parts):
        super().__init__()
        self.tgt_path = tgt_path
        self.backup_dir = backup_dir
        self.record_id = record_id or ""
        self.parts = parts

    def _log(self, message, level="INFO"):
        self.log_signal.emit(str(message), str(level))

    @QtCore.Slot()
    def run(self):
        from core.migrator import do_restore
        success = False
        try:
            success = bool(do_restore(self.tgt_path, log_func=self._log,
                                      backup_dir=self.backup_dir, parts=self.parts))
        except Exception as error:
            self._log(trp("❌ 回滚过程中出现异常:{0}", error), "ERROR")
        self.finished_signal.emit(bool(success), self.record_id)


class PartPickerDialog(QtWidgets.QDialog):
    """回滚前问还原哪些类别。available = {键: 数量};0 表示这份备份里没有,置灰。"""

    def __init__(self, parent, available, default=None, remember=False):
        """default:默认勾哪些(上次「记住」的选择,与 Tk 版同键 rollback_parts);None = 有的全勾。"""
        super().__init__(parent)
        self.setWindowTitle(tr("选择回滚内容"))
        fit_window(self, 420, 240, 440, 320)
        self._checks = {}

        root = QtWidgets.QVBoxLayout(self)
        root.addWidget(QtWidgets.QLabel(tr("要把哪些内容还原到迁移前?")))

        for key in _PART_ORDER:
            cnt = int(available.get(key, 0) or 0)
            cb = QtWidgets.QCheckBox(self._label_for(key, cnt))
            if cnt == 0:
                cb.setEnabled(False)       # 这份备份里没有 → 不能选
                cb.setChecked(False)
            else:
                cb.setChecked(default is None or key in default)
            self._checks[key] = cb
            root.addWidget(cb)

        self.remember_check = QtWidgets.QCheckBox(
            tr("记住我的选择（以后回滚都按这个，可在设置里改）"))
        self.remember_check.setChecked(bool(remember))
        root.addWidget(self.remember_check)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        ok_button = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        ok_button.setText(tr("开始回滚"))
        set_button_kind(ok_button, "danger")
        set_button_kind(buttons.button(QtWidgets.QDialogButtonBox.Cancel), "neutral")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        apply_button_styles(self, theme_for(self))

    @staticmethod
    def _label_for(key, cnt):
        base = _PART_LABELS.get(key, key)
        if cnt == 0:
            return trp("{0} — 这份备份里没有", base)
        if cnt < 0:
            return trp("{0} — 迁移前为空(回滚将清除)", base)
        return trp("{0} — {1} 项", base, cnt)

    def selected_parts(self):
        """返回勾选且可用的类别集合。"""
        return {k for k, cb in self._checks.items()
                if cb.isChecked() and cb.isEnabled()}


def pick_rollback_parts(parent, window, backup_dir):
    """问用户这次还原哪些类别;返回类别集合,取消或什么都没选返回 None。

    按配置里记住的 rollback_parts 预勾,勾了「记住我的选择」就写回(Tk 设置页读同一个键)。
    单独成函数是为了不用起窗口就能测。
    """
    try:
        from core.migrator import backup_parts_available
        available = backup_parts_available(backup_dir)
    except Exception:
        available = {}
    cfg = window.config
    saved = cfg.get("rollback_parts")
    default = set(saved) if isinstance(saved, list) and saved else None
    picker = PartPickerDialog(parent, available, default,
                              bool(cfg.get("rollback_parts_remember", False)))
    if picker.exec() != QtWidgets.QDialog.Accepted:
        return None
    parts = picker.selected_parts()
    if not parts:
        QtWidgets.QMessageBox.information(
            parent, tr("回滚"), tr("没有选择任何内容,已取消。"))
        return None
    if picker.remember_check.isChecked():
        cfg["rollback_parts"] = sorted(parts)
        cfg["rollback_parts_remember"] = True
        try:
            window.save_config()
        except Exception:
            pass
    return parts


# ---- 左栏档案卡:尺寸/配色全部对着 Tk 版 ui/mw_migration.py 的 _ArchiveList ----
# Tk 那边是 CARD_H=92、GAP=8、RADIUS=10,左侧 5px 状态色条;卡片之间的 8px 间距
# 在这里交给 QListWidget.setSpacing(8)(它加在行与行**之间**,不进 sizeHint)。
CARD_H = 92
CARD_GAP = 8
CARD_RADIUS = 10
CARD_BAR_W = 5
# 四行文字的纵向中心(相对卡片顶),与 Tk `_文字DY` 的 16 / 38 / 60 / 78 一致
CARD_TEXT_DY = (16, 38, 60, 78)


def _color(value, default):
    """'#rrggbb' → QColor;空值/认不出来退回 default(别让坏配置把绘制弄崩)。"""
    color = QtGui.QColor(value) if value else QtGui.QColor()
    return color if color.isValid() else QtGui.QColor(default)


def _mix(a, b, t):
    """两色按 t 混(同 Tk `_card_img` 里 `c + (主[k] - c) * 0.10` 的算法)。"""
    return QtGui.QColor(
        int(a.red() + (b.red() - a.red()) * t),
        int(a.green() + (b.green() - a.green()) * t),
        int(a.blue() + (b.blue() - a.blue()) * t))


def _card_palette(theme):
    """(面板, 边框, 主色, 是否深色),同 Tk `_palette`;键缺了就用 Tk 那套兜底色。"""
    t = theme or {}
    bg = _color(t.get("bg"), "#f0f0f0")
    dark = (0.299 * bg.red() + 0.587 * bg.green() + 0.114 * bg.blue()) < 128
    panel = _color(t.get("panel_bg"), "#333333" if dark else "#fafafa")
    border = _color(t.get("border"), "#3f3f3f" if dark else "#d6d6d6")
    accent = _color(t.get("accent"), "#64b5f6" if dark else "#1e88e5")
    return panel, border, accent, dark


def _card_status_color(rec, theme):
    """左侧色条:模拟 → 警示色,成功 → 绿,其余(失败/未完成) → 红。判据同 Tk `_build`。"""
    t = theme or {}
    if rec.get("mode") == "dry":
        return _color(t.get("log_warning_fg"), "#e65100")
    if rec.get("result") == "成功":
        return _color(t.get("ok_fg"), "#2e7d32")
    return _color(t.get("fail_fg"), "#c62828")


def _card_count(rec, key):
    """档案里某一类的成功数;档案坏掉(不是 dict / 不是数字)时按 0 算,同 Tk 的宽松写法。"""
    stats = rec.get("stats")
    if not isinstance(stats, dict):
        return 0
    sub = stats.get(key)
    if not isinstance(sub, dict):
        return 0
    value = sub.get("success", 0)
    if isinstance(value, bool):
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _card_name(path):
    """源/目标的最后一段目录名(同 Tk `_名`:两种斜杠都认,空路径给 ?)。"""
    parts = [p for p in str(path or "").replace("\\", "/").rstrip("/").split("/") if p]
    return parts[-1] if parts else "?"


class HistoryCardDelegate(QtWidgets.QStyledItemDelegate):
    """迁移档案卡的绘制:圆角面板 + 左侧状态色条 + 四行文字,对齐 Tk `_ArchiveList`。

    三档状态(普通 / 悬停 / 选中)的底色与描边按 Tk `_card_img` 的混色比例来:
      选中:面板往主色混 10%,描边主色 2px
      悬停:面板往主色混 5%,描边 = 边框 60% + 主色 40%,1px
      普通:面板本色,边框 1px
    主题经 theme_getter 现取(切主题后重绘就跟着变,不用重建 delegate)。
    """

    RECORD_ROLE = QtCore.Qt.UserRole + 1

    def __init__(self, theme_getter, parent=None):
        super().__init__(parent)
        self._theme = theme_getter
        self.hover_row = -1
        # 字体与 FontMetrics 只建一次：平滑滚动时 240Hz 触发 paint，每卡 4 次 new QFontMetrics 会拖掉一半帧率
        self._f_time = QtGui.QFont("Microsoft YaHei", 10)
        self._f_time.setBold(True)
        self._f_body = QtGui.QFont("Microsoft YaHei", 9)
        self._f_mode = QtGui.QFont("Microsoft YaHei", 9)
        self._f_mode.setBold(True)
        self._f_small = QtGui.QFont("Microsoft YaHei", 8)
        self._fm_time = QtGui.QFontMetrics(self._f_time)
        self._fm_body = QtGui.QFontMetrics(self._f_body)
        self._fm_mode = QtGui.QFontMetrics(self._f_mode)
        self._fm_small = QtGui.QFontMetrics(self._f_small)

    def sizeHint(self, option, index):
        # 行高 = 卡片 92 + 卡缝 8(list.setSpacing(0),缝隙在行内,同 Tk 的 y 步进 CARD_H+GAP)
        return QtCore.QSize(240, CARD_H + CARD_GAP)

    def _draw_line(self, painter, rect, dy, text, font, color, align=QtCore.Qt.AlignLeft):
        """在卡片内第 dy 像素高处画一行字(纵向居中,同 Tk create_text 的 anchor='w')。"""
        painter.setFont(font)
        painter.setPen(color)
        line = QtCore.QRect(rect.left(), rect.top() + dy - 9, rect.width(), 18)
        painter.drawText(line, int(align | QtCore.Qt.AlignVCenter), text)

    def paint(self, painter, option, index):
        rec = index.data(self.RECORD_ROLE)
        if not isinstance(rec, dict):
            rec = {}
        theme = self._theme() or {}
        panel, border, accent, _dark = _card_palette(theme)
        muted = _color(theme.get("muted_fg"), "#888888")
        fg = _color(theme.get("fg"), "#000000")
        bar = _card_status_color(rec, theme)

        # Tk:卡片画在 x=px(4)、宽 w-px(14)(右留 10);下面 8px 是卡缝
        card = option.rect.adjusted(4, 0, -10, 0)
        card.setHeight(min(card.height(), CARD_H))
        if card.width() < 24 or card.height() < 24:
            return                      # 放大/展开动画把列表压扁时不画(圆角会算出负数)

        selected = bool(option.state & QtWidgets.QStyle.State_Selected)
        hovered = (not selected) and index.row() == self.hover_row
        if selected:
            fill = _mix(panel, accent, 0.10)
            outline, width = accent, 2
        elif hovered:
            fill = _mix(panel, accent, 0.05)
            outline, width = _mix(border, accent, 0.40), 1
        else:
            fill, outline, width = panel, border, 1

        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        path = QtGui.QPainterPath()
        # 内缩半像素/半个描边宽,否则 1px 圆角描边会被切掉一半
        body = QtCore.QRectF(card).adjusted(0.5 * width, 0.5 * width,
                                            -0.5 * width, -0.5 * width)
        path.addRoundedRect(body, CARD_RADIUS, CARD_RADIUS)
        painter.fillPath(path, fill)
        # 左侧 5px 色条:裁在圆角里,左边两角才会跟着圆
        painter.save()
        painter.setClipPath(path)
        painter.fillRect(QtCore.QRectF(body.left(), body.top(),
                                       CARD_BAR_W, body.height()), bar)
        painter.restore()
        painter.setPen(QtGui.QPen(outline, width))
        painter.setBrush(QtCore.Qt.NoBrush)
        painter.drawPath(path)

        inner = card.adjusted(16, 0, -14, 0)        # 文字区(卡内左右留白,同 Tk 20/24 的观感)
        mode_text = tr("模拟") if rec.get("mode") == "dry" else tr("实际")
        mode_w = self._fm_mode.horizontalAdvance(mode_text) + 2
        self._draw_line(painter,
                        QtCore.QRect(inner.right() - mode_w, inner.top(), mode_w, inner.height()),
                        CARD_TEXT_DY[0], mode_text, self._f_mode, bar,
                        QtCore.Qt.AlignRight)

        time_text = self._fm_time.elidedText(str(rec.get("time") or "?"), QtCore.Qt.ElideRight,
                                             max(24, inner.width() - mode_w - 12))
        self._draw_line(painter, inner, CARD_TEXT_DY[0], time_text, self._f_time, fg)

        route = "%s → %s" % (_card_name(rec.get("source")), _card_name(rec.get("target")))
        self._draw_line(painter, inner, CARD_TEXT_DY[1],
                        self._fm_body.elidedText(
                            route, QtCore.Qt.ElideRight, inner.width()),
                        self._f_body, muted)

        stats = trp("模组 {0}　·　config {1}　·　其它 {2}",
                    _card_count(rec, "mods"), _card_count(rec, "config"),
                    _card_count(rec, "extra"))
        self._draw_line(painter, inner, CARD_TEXT_DY[2],
                        self._fm_body.elidedText(
                            stats, QtCore.Qt.ElideRight, inner.width()),
                        self._f_body, muted)

        duration = rec.get("duration")
        tail = trp("耗时 {0} 秒　·　{1}",
                   "?" if duration in (None, "") else duration,
                   rec.get("result") or "—")
        self._draw_line(painter, inner, CARD_TEXT_DY[3],
                        self._fm_small.elidedText(
                            tail, QtCore.Qt.ElideRight, inner.width()),
                        self._f_small, muted)
        painter.restore()


class ArchiveListWidget(_SmoothWheel, QtWidgets.QListWidget):
    """档案卡列表:默认的列表行为(selectedRow / 键盘 / 滚轮)之外,只多记一个悬停行。

    悬停不靠 QSS(`::item:hover` 只能换整块底色,画不出圆角卡),改成把行号交给
    delegate,由它在 paint 里选「悬停」那一档底色与描边。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)          # 不跟踪就只能等按键才收到 mouseMove
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        # Tk 版是逐像素平滑滚动;按行跳在 92px 的卡片上看得出"跳格"
        self.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)

    def wheel_px(self) -> float:
        # 一格 = 一张卡(92px)+ 卡缝(8px),与 delegate 的 sizeHint 同源
        return float(CARD_H + CARD_GAP)

    def _sync_hover(self, pos):
        row = self.indexAt(pos).row() if pos.x() >= 0 else -1
        delegate = self.itemDelegate()
        if delegate is not None and getattr(delegate, "hover_row", -2) != row:
            delegate.hover_row = row
            self.viewport().update()

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        self._sync_hover(event.position().toPoint())

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._sync_hover(QtCore.QPoint(-1, -1))


class _RoundPanel(QtWidgets.QWidget):
    """右栏那圈圆角面板(Tk 是 Canvas + PIL 画的圆角矩形:半径 14、1px 描边)。

    Tk 的面板填充色就是主题底色(utils/theme 里没有 panel_bg),真正的视觉是那一圈
    1px 描边和 14px 的内缩,所以这里只画描边 + 底色,不另起一层颜色。
    """

    RADIUS = 14

    def __init__(self, parent=None):
        super().__init__(parent)
        self._theme = {}
        # 内边距 14/12 由里面那个布局出(这里再设一次会叠成双倍)
        self.setAttribute(QtCore.Qt.WA_StyledBackground, False)

    def set_theme(self, theme):
        self._theme = dict(theme or {})
        self.update()

    def _colors(self):
        t = self._theme
        bg = t.get("panel_bg", t.get("bg", "#f0f0f0"))
        dark = str(t.get("bg", "")).lower() in ("#2e2e2e", "#1e1e1e", "#252525", "#202020")
        bd = t.get("border") or ("#3a3a3a" if dark else "#d0d0d0")
        return bg, bd

    def paintEvent(self, _e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        bg, bd = self._colors()
        r = QtCore.QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        p.setBrush(QtGui.QColor(bg))
        p.setPen(QtGui.QPen(QtGui.QColor(bd), 1))
        p.drawRoundedRect(r, self.RADIUS, self.RADIUS)
        p.end()


class _SlideSnapshot(QtWidgets.QWidget):
    """右栏滑入期间盖在顶上的位图快照（不藏掉真正的 _child，而是用不透明窗口底色盖住，
    让 _child 留在原地不动、既避免每帧重绘几千行 QTextEdit，又保持子控件 isVisible() 语义不变）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pix = None
        self._bg = QtGui.QColor("#2e2e2e")
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(QtCore.Qt.WA_NoSystemBackground, True)
        self.hide()

    def set_snapshot(self, pix, bg_color, dx=0.0):
        self._pix = pix
        self._bg = QtGui.QColor(bg_color)
        self._dx = float(dx)
        self.update()

    def set_dx(self, dx):
        self._dx = float(dx)
        self.update()

    def paintEvent(self, _e):
        p = QtGui.QPainter(self)
        # 整块先铺对话框底色遮住底下静止的 _child，再在偏移 _dx 处画快照（滑出的空白边就是底色）
        p.fillRect(self.rect(), self._bg)
        if self._pix is not None and not self._pix.isNull():
            p.drawPixmap(int(round(getattr(self, "_dx", 0.0))), 0, self._pix)
        p.end()


class _SlideHost(QtWidgets.QWidget):
    """右栏的裁剪容器:面板整块横移时超出的部分被裁掉(Tk 是把详情画在 Canvas 里)。

    Tk 的「放大/还原」和「切档案」都只让详情内容滑一下(30px、OutCubic、160ms),
    左栏宽度的收/放是瞬间切换的 —— 逐帧改宽度要重渲所有卡片,150ms 排不出几帧。
    高刷屏优化：
      · 补间走 FrameAnim（按屏幕刷新率排帧，240Hz 约 4ms 一帧；原来 QPropertyAnimation 固定 16ms 只有 9 帧）；
      · 滑动期间先给 right_panel 拍一张位图快照并只挪快照，真正的 _child 保持在 (0, 0) 原位不动、
        避免 240Hz 下每帧让几千行的 QTextEdit 重算布局与重绘导致卡顿掉帧，动画结束后收起快照。
    """

    SLIDE_PX = 30.0
    SLIDE_MS = 160

    def __init__(self, child, parent=None):
        super().__init__(parent)
        self._child = child
        child.setParent(self)
        self._dx = 0.0
        self._sliding = False
        self._on_done_cb = None
        self._snap = _SlideSnapshot(self)
        self._anim = FrameAnim(self)
        self._anim.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        self._anim.finished.connect(self._finish_slide)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._sliding:
            self._finish_slide()
            return
        self._place()

    def _place(self):
        w, h = self.width(), self.height()
        if self._sliding:
            self._snap.setGeometry(0, 0, w, h)
            self._snap.set_dx(self._dx)
        else:
            self._child.setGeometry(int(round(self._dx)), 0, w, h)

    def _get_dx(self):
        return self._dx

    def _set_dx(self, value):
        self._dx = float(value)
        self._place()

    dx = QtCore.Property(float, _get_dx, _set_dx)

    def _on_anim(self, value):
        self._set_dx(float(value))

    def _capture_child(self):
        """按当前尺寸把右栏拍成透明底位图（含 DPR），拍不出返回 None 退回直接挪子控件。"""
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return None
        try:
            self._child.setGeometry(0, 0, w, h)
            lay = self._child.layout()
            if lay is not None:
                lay.activate()
            dpr = float(self.devicePixelRatioF() or 1.0)
            pix = QtGui.QPixmap(max(1, round(w * dpr)), max(1, round(h * dpr)))
            pix.setDevicePixelRatio(dpr)
            pix.fill(QtCore.Qt.transparent)
            self._child.render(pix, QtCore.QPoint(), QtGui.QRegion(),
                               QtWidgets.QWidget.RenderFlag.DrawWindowBackground
                               | QtWidgets.QWidget.RenderFlag.DrawChildren)
            return None if pix.isNull() else pix
        except Exception:
            return None

    def slide_in(self, direction=1, duration=None, on_done=None):
        """从 direction*30px 滑回原位(+1 从右、-1 从左),OutCubic 同 Tk 的 `_滑内容`。"""
        self._anim.stop()
        self._finish_slide(run_cb=False)
        self._on_done_cb = on_done
        try:
            from utils import fx
            scale = float(fx.anim_scale())
        except Exception:
            scale = 1.0
        if scale <= 0.0:
            self._finish_slide(run_cb=True)
            return
        try:
            from ui.qt_main.grad_button import tk
            offset = float(tk(self.SLIDE_PX))
        except Exception:
            offset = self.SLIDE_PX
        start_dx = offset * float(direction)
        pix = self._capture_child()
        if pix is not None:
            self._sliding = True
            self._dx = start_dx
            win = self.window()
            bg_col = (win.palette().color(QtGui.QPalette.Window)
                      if win is not None else QtGui.QColor("#2e2e2e"))
            self._snap.setGeometry(0, 0, self.width(), self.height())
            self._snap.set_snapshot(pix, bg_col, start_dx)
            self._snap.show()
            self._snap.raise_()
        else:
            self._sliding = False
            self._dx = start_dx
            self._place()
        self._anim.setDuration(max(1, int(round((duration or self.SLIDE_MS) * scale))))
        self._anim.setStartValue(start_dx)
        self._anim.setEndValue(0.0)
        self._anim.start()

    def _finish_slide(self, run_cb=True):
        was_sliding = self._sliding
        cb = self._on_done_cb
        self._on_done_cb = None
        self._sliding = False
        self._dx = 0.0
        self._snap.hide()
        self._snap.set_snapshot(None, QtGui.QColor(0, 0, 0, 0), 0.0)
        if was_sliding:
            self._child.setGeometry(0, 0, self.width(), self.height())
        else:
            self._place()
        if run_cb and callable(cb):
            cb()


class HistoryDialog(QtWidgets.QDialog):
    """历史记录窗口:左列表 + 右详情 + 底部回滚/删除/清空。

    window:Qt 主窗口,用它拿 target_path 和 log()(回滚日志回灌到主界面日志区)。
    """

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.records = []
        self._rb_thread = None
        self._rb_worker = None
        # 让主窗口的 busy_task_name() 知道"回滚还在跑"(托盘退出时要拦)
        window._rollback_busy = lambda: self._rb_thread is not None
        self.finished.connect(lambda *_: setattr(window, "_rollback_busy", None))
        self.setWindowTitle(tr("迁移历史"))
        # 同 Tk:最小 880×520、打开时 1040×660(mw_migration.py:428/431)
        fit_window(self, 880, 520, 1040, 660)

        root = QtWidgets.QVBoxLayout(self)
        # 头/主体/底栏三处边距不同(Tk: 头 18/14、主体 16/4、底 18/12),不能用一个 root margin
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        head_box = QtWidgets.QVBoxLayout()
        head_box.setContentsMargins(18, 14, 18, 6)
        # 头部:🗂️ 图标 + 「迁移历史」大标题 + 副标题(共几份 / 最多保存几份 / 档案目录)
        # 同 Tk mw_migration.py:449-460:20 号图标、15 号粗标题、9 号弱色副标题
        head_row = QtWidgets.QHBoxLayout()
        head_row.setSpacing(12)
        self.head_icon = QtWidgets.QLabel("🗂️")
        self.head_icon.setStyleSheet("font-size:20pt;background:transparent;border:none;")
        self.head_icon.setFixedWidth(71)            # Tk: 图标 Label 实测宽 71 逻辑
        self.head_icon.setAlignment(QtCore.Qt.AlignCenter)
        head_row.addWidget(self.head_icon, 0, QtCore.Qt.AlignTop)
        head_text = QtWidgets.QVBoxLayout()
        head_text.setSpacing(3)
        self.title_label = QtWidgets.QLabel(tr("迁移历史"))
        self.title_label.setStyleSheet("font-size:15pt;font-weight:bold;"
                                       "background:transparent;border:none;")
        head_text.addWidget(self.title_label)
        self.header = QtWidgets.QLabel("")
        self.header.setWordWrap(True)
        head_text.addWidget(self.header)
        head_row.addLayout(head_text, 1)
        head_box.addLayout(head_row)
        root.addLayout(head_box)
        split = QtWidgets.QHBoxLayout()
        split.setContentsMargins(16, 4, 16, 12)     # Tk 主体 padx px(16)、pady (4,12)
        split.setSpacing(12)
        root.addLayout(split, 1)

        # 左:记录列表 —— 92px 高的圆角档案卡(Tk: 左栏固定 380 宽,mw_migration.py:466)
        self.card_delegate = HistoryCardDelegate(self._theme, self)
        self.list_widget = ArchiveListWidget()
        self.list_widget.setItemDelegate(self.card_delegate)
        self.list_widget.setFixedWidth(380)
        self.list_widget.setSpacing(0)     # 缝隙由 delegate 的 sizeHint 留(Tk 的 GAP)
        self.list_widget.setStyleSheet(self._list_qss())
        self.list_widget.currentRowChanged.connect(self._on_select)
        split.addWidget(self.list_widget)

        # 右:上面是概览(标题 / 源 / 目标 / 统计 / 耗时 / 失败),下面是按级别上色的完整日志
        self.right_panel = _RoundPanel()
        right = QtWidgets.QVBoxLayout(self.right_panel)
        right.setContentsMargins(14, 12, 14, 12)
        # 右栏放进裁剪容器:放大/还原与切档案时整块滑入(同 Tk,见 _SlideHost)
        self.right_host = _SlideHost(self.right_panel)
        split.addWidget(self.right_host, 1)
        self.detail = StaticTextEdit()               # 概览(只读,富文本;滚轮不动内容)
        self.detail.setReadOnly(True)
        self.detail.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.detail.setObjectName("histOverview")
        right.addWidget(self.detail)
        # 放大时 Tk 仍留着「时间 · 模式 / 结果」这一条,只把概览藏起来;
        # 所以单独放一个默认隐藏的标题行,放大时显示、还原时收起。
        self.zoom_head = QtWidgets.QLabel("")
        self.zoom_head.setWordWrap(True)
        self.zoom_head.setVisible(False)
        right.addWidget(self.zoom_head)
        log_bar = QtWidgets.QHBoxLayout()
        self.log_title = QtWidgets.QLabel(tr("执行日志"))
        log_bar.addWidget(self.log_title)
        log_bar.addStretch(1)
        # Tk 的顺序(从右往左 pack):计数在最右,「⤢ 放大」在它左边
        self.zoom_btn = QtWidgets.QPushButton(tr("⤢  放大"))
        self.zoom_btn.setObjectName("histZoom")
        # Tk 是无底色的平面标签:没有选中态,只切文字;放大与否自己记(别用 checkable)
        self._zoomed = False
        self.zoom_btn.setCheckable(False)
        self.zoom_btn.setFocusPolicy(QtCore.Qt.NoFocus)
        self.zoom_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.zoom_btn.clicked.connect(self._toggle_zoom)
        log_bar.addWidget(self.zoom_btn)
        log_bar.setSpacing(10)                     # Tk: 放大钮与计数之间 px(10)
        self.log_count = QtWidgets.QLabel("")
        log_bar.addWidget(self.log_count)
        right.addLayout(log_bar)
        # 日志框与主界面同一个 LogEdit(像素平滑滚动,同 Tk 的 _SmoothText);
        # 双击定位是主界面独占的功能,这里不传 on_double_click 就什么都不做。
        from ui.qt_main.window import LogEdit
        self.log_view = LogEdit()
        self.log_view.setReadOnly(True)
        # 只读视图不要撤销栈:几千行的日志每行一次 insertText,记撤销要另存一份文档
        self.log_view.setUndoRedoEnabled(False)
        self.log_view.setLineWrapMode(QtWidgets.QTextEdit.WidgetWidth)
        self.log_view.setObjectName("histLog")
        mono = self.log_view.font()
        mono.setFamily("Consolas")
        mono.setPointSizeF(9.0)                    # Tk: font=("Consolas", 9)
        self.log_view.setFont(mono)
        right.addWidget(self.log_view, 1)

        # 底部按钮
        btn_row = QtWidgets.QHBoxLayout()
        btn_row.setContentsMargins(18, 0, 18, 12)      # Tk: 底栏 px(18) / 底部 px(12)
        btn_row.setSpacing(8)                          # Tk: padx=(0,px(8))
        _t0 = self._theme()

        def _gb(text, kind, colors):
            # Tk: create_gradient_button(height=32, 微软雅黑 10 bold),颜色各自写死
            return GradientButton(tr(text), kind, _t0, height=32, font_pt=10,
                                  bold=True, colors=colors)
        self.rollback_btn = _gb("↩ 回滚到迁移前", "danger", ("#e53935", "#ff7043"))
        self.rollback_btn.clicked.connect(self._do_rollback)
        btn_row.addWidget(self.rollback_btn)
        self.apply_btn = _gb("🔁 应用到主界面", "neutral", ("#1e88e5", "#42a5f5"))
        self.apply_btn.setToolTip(tr("把这份档案里的路径、存档名和三个清单回填到主界面（不会开始迁移）"))
        self.apply_btn.clicked.connect(self._apply_current)
        btn_row.addWidget(self.apply_btn)
        self.delete_btn = _gb("删除这份档案", "danger", ("#e53935", "#b71c1c"))
        self.delete_btn.clicked.connect(self._delete_current)
        btn_row.addWidget(self.delete_btn)
        # Qt 独有(Tk 没有这颗);保留功能,配色跟删除钮一致
        self.clear_btn = _gb("清空全部", "danger", ("#e53935", "#b71c1c"))
        self.clear_btn.clicked.connect(self._clear_all)
        btn_row.addWidget(self.clear_btn)
        btn_row.addStretch()
        close_btn = _gb("✕ 关闭", "neutral", ("#00bcd4", "#3f51b5"))
        self.close_btn = close_btn
        close_btn.clicked.connect(self.reject)
        btn_row.addWidget(close_btn)
        root.addLayout(btn_row)
        apply_button_styles(self, theme_for(self))
        self._apply_hist_styles()

        self._refresh()

    def _apply_hist_styles(self):
        """历史窗里走 Tk 那套配色的控件(日志框 / 概览 / 标题栏)。

        这几个 QTextEdit 会**继承主窗口的样式表**(HistoryDialog 的父窗口是主窗口,
        实测 QSS 会级联进子对话框),于是日志框拿到的是主界面「输入框」的纯白底、圆角 8、
        内缩 13px 与 10 磅字。Tk 的历史日志是「和窗口同色、直角、1px 细边、Consolas 9 磅」,
        所以这里按 objectName 单独覆盖。
        """
        t = self._theme()
        muted = t.get("muted_fg", "#6b6b6b")
        fg = t.get("fg", "#000000")
        hover = t.get("hover_bg", "#e9eef5")
        accent = t.get("accent", "#1e88e5")
        bg = t.get("panel_bg", t.get("bg", "#f0f0f0"))
        dark = str(t.get("bg", "")).lower() in ("#2e2e2e", "#1e1e1e", "#252525", "#202020")
        bd = t.get("border") or ("#3a3a3a" if dark else "#d0d0d0")
        btn = t.get("button_bg", "#e0e0e0")
        self.setStyleSheet(
            # QDialog 的底色不吃主窗口的 QMainWindow 规则;不写这一条时取的是进程调色板,
            # 深色主题下会变成浅灰底 + 白字(标题几乎看不见)
            "QDialog{background:%(bg)s;color:%(fg)s;}"
            "QLabel{background:transparent;}"
            "QLabel#histTitle{font-size:15pt;font-weight:bold;}"
            "QTextEdit#histOverview{background:%(bg)s;color:%(fg)s;border:none;"
            "border-radius:0;padding:0;font-size:9pt;font-family:'Microsoft YaHei';}"
            "QTextEdit#histLog{background:%(bg)s;color:%(fg)s;border:1px solid %(bd)s;"
            "border-radius:0;padding:6px 8px;font-size:9pt;font-family:Consolas;}"
            # 日志框的滚动条:12px、无箭头,同主界面 #logEdit(Tk 那根是 10px 细条)
            "QTextEdit#histLog QScrollBar:vertical{background:%(bg)s;width:12px;"
            "margin:0;border:none;}"
            "QTextEdit#histLog QScrollBar::handle:vertical{background:%(btn)s;"
            "border-radius:5px;min-height:22px;}"
            "QTextEdit#histLog QScrollBar::handle:vertical:hover{background:%(hover)s;}"
            "QTextEdit#histLog QScrollBar::add-line:vertical,"
            "QTextEdit#histLog QScrollBar::sub-line:vertical{height:0;border:none;"
            "background:transparent;}"
            "QTextEdit#histLog QScrollBar::add-page:vertical,"
            "QTextEdit#histLog QScrollBar::sub-page:vertical{background:transparent;}"
            # 只作用于「⤢ 放大」那颗(Tk 是细边文字链);底部那排仍是渐变按钮
            "QPushButton#histZoom{color:%(accent)s;background:transparent;"
            "border:1px solid %(bd)s;border-radius:0;padding:1px 9px;"
            "font-size:9pt;font-weight:normal;min-height:0;max-height:15px;}"
            "QPushButton#histZoom:hover{background:%(hover)s;}"
            % {"bg": bg, "fg": fg, "bd": bd, "accent": accent, "hover": hover, "btn": btn})
        self.title_label.setObjectName("histTitle")
        self.title_label.setStyleSheet("font-size:15pt;font-weight:bold;"
                                       "background:transparent;border:none;")
        self.log_title.setStyleSheet("font-size:9pt;font-weight:bold;color:%s;" % fg)
        self.log_count.setStyleSheet("font-size:8pt;color:%s;" % muted)
        self.header.setStyleSheet("font-size:9pt;color:%s;" % muted)
        self.head_icon.setStyleSheet("font-size:20pt;color:%s;" % accent)
        # 日志框:文档边距 0(内容自己留 padding),外面套一圈 Tk 那种细边
        self.log_view.document().setDocumentMargin(0)
        self.detail.document().setDocumentMargin(0)
        of = self.detail.font()
        of.setFamily("Microsoft YaHei")
        of.setPointSizeF(9.0)
        if hasattr(self, "zoom_head"):
            self.zoom_head.setFont(of)
        self.zoom_btn.setFixedHeight(int(round(tk(21))))
        if hasattr(self, "right_panel"):
            self.right_panel.set_theme(t)
        for _b in (getattr(self, n, None) for n in
                   ("rollback_btn", "apply_btn", "delete_btn", "clear_btn", "close_btn")):
            if isinstance(_b, GradientButton):
                _b.set_theme(t)
        self._fit_overview()

    def _fit_overview(self):
        """按内容给概览定高:整块一眼看全(同 Tk 的普通 Frame 竖排,不会自己出滚动条)。"""
        d = self.detail
        w = d.viewport().width()
        if w > 0:
            d.document().setTextWidth(w)
        try:
            need = int(d.document().size().height()) + 4
        except Exception:
            return
        d.setFixedHeight(max(110, min(need, 340)))

    def _list_qss(self):
        """列表自己的底色与滚动条。

        卡片之间的缝里露出来的是窗口底色(和 Tk 的 Canvas bg 一样);滚动条按 Tk 那根
        细灰条来(6px、圆角、无箭头),别用 Qt 默认那条宽的。
        """
        t = self._theme()
        return (
            # look.py 给所有 QListWidget 写了 padding:4px,那会把卡片整体推进去 4px;
            # Tk 的卡片是贴着列表左缘再 +4 画的,所以这里清掉
            "QListWidget{background:%(bg)s;border:none;outline:none;padding:0;}"
            "QListWidget::item{background:transparent;border:none;}"
            "QListWidget QScrollBar:vertical{background:transparent;width:3px;margin:0;}"
            "QListWidget QScrollBar::handle:vertical{background:%(bar)s;"
            "border-radius:2px;min-height:18px;}"
            "QListWidget QScrollBar::add-line,QListWidget QScrollBar::sub-line"
            "{height:0;border:none;background:transparent;}"
            "QListWidget QScrollBar::add-page,QListWidget QScrollBar::sub-page"
            "{background:transparent;}"
            % {"bg": t.get("bg", "#f0f0f0"), "bar": t.get("muted_fg", "#888888")})

    # ---------- 列表 ----------
    def _refresh(self, keep_row=0):
        """重新从磁盘读档案并填列表(每行是一张 92px 的档案卡,内容由 delegate 画)。"""
        try:
            self.records = history_store.list_records()
        except Exception:
            self.records = []
        self.card_delegate.hover_row = -1        # 重建后旧行号已经没意义
        # 先停掉滚轮缓动：否则 clear() 把 value 归零之后，还在跑的那段动画
        # 会把旧目标值重新 setValue 回去，用户点「删除」后列表自己跳回刚才的位置。
        self.list_widget._sw_cancel()
        self.list_widget.blockSignals(True)
        self.list_widget.clear()
        for rec in self.records:
            # 卡片上的字全在 delegate 里画;这里只放一份时间给无障碍/调试读
            item = QtWidgets.QListWidgetItem(str(rec.get("time") or "?"))
            item.setData(self.card_delegate.RECORD_ROLE, rec)
            self.list_widget.addItem(item)
        self.list_widget.blockSignals(False)
        self._update_header()
        if self.records:
            row = min(max(0, keep_row), len(self.records) - 1)
            # 先把信号关着选行,再手动刷一次:不管这一行是不是原来那行,都只渲染一遍
            # (行没变时 currentRowChanged 不发信号,不手动刷就会停在旧内容上;
            #  行变了信号又会再发一次,开着信号选行就会渲染两遍 —— 日志有几千行,别浪费)
            self.list_widget.blockSignals(True)
            self.list_widget.setCurrentRow(row)
            self.list_widget.blockSignals(False)
            self._on_select(row)
        else:
            self.detail.setHtml(self._detail_html(None))
            self._fit_overview()
            self.log_view.clear()
            self.log_count.setText("")
            self._set_buttons_for(None)

    def _update_header(self):
        """头部一行:共 N 份档案 · 最多保存 M 份(可在设置里调整) · 档案目录。同 Tk 版。"""
        try:
            limit = history_store.get_limit()
            where = history_store._root()
        except Exception:
            limit, where = "?", ""
        self.header.setText(trp("共 {0} 份档案　·　最多保存 {1} 份（可在设置里调整）　·　{2}",
                                len(self.records), limit, where))

    def _current(self):
        row = self.list_widget.currentRow()
        if 0 <= row < len(self.records):
            return self.records[row]
        return None

    # 首屏快速渲染上限：先铺够满屏可见行让滑入动画 0 阻塞起跑，剩余长日志在动画落位后再续填
    _LOG_FIRST_CHUNK = 120

    def _on_select(self, row):
        self._log_gen = getattr(self, "_log_gen", 0) + 1
        self._pending_log_rest = None
        self._defer_log_rest = bool(self.isVisible())
        rec = self.records[row] if 0 <= row < len(self.records) else None
        self.detail.setHtml(self._detail_html(rec))
        self._fit_overview()
        try:
            self._show_log(rec)
        finally:
            self._defer_log_rest = False
        rest_task = self._pending_log_rest
        self._pending_log_rest = None
        self._set_buttons_for(rec)
        if self.isVisible():
            # 切档案时详情从右边滑进来(同 Tk 的 _滑入,160ms OutCubic);窗口还没显示时
            # (构造 / 刷新)不跑动画,免得白起一堆定时器
            self.right_host.slide_in(+1, on_done=rest_task)
        elif callable(rest_task):
            rest_task()

    # ---------- 日志(按级别上色) ----------
    def _theme(self):
        return getattr(self.window, "theme", None) or {}

    def _level_colors(self):
        t = self._theme()
        return {
            "INFO": t.get("log_info_fg", "#808080"),
            "WARNING": t.get("log_warning_fg", "#e65100"),
            "ERROR": t.get("log_error_fg", "#c62828"),
            "SUCCESS": t.get("log_success_fg", "#2e7d32"),
            "SIMULATE": t.get("log_simulate_fg", "#1565c0"),
        }

    def _show_log(self, rec):
        """右下角完整日志:新档案按存下来的级别上色,旧档案按行里的图标 / 关键字推断。

        列表页拿到的记录不带 log(太大),所以这里按 id 再读一次完整档案。
        上色规则与主界面 window.log 同一套:级别给底色,INFO 行再按内容叠子类色
        (阶段/统计/提示/操作/通过,见 ui/log_kinds.py),ERROR 行铺 danger_bg 淡红底。
        长日志（> _LOG_FIRST_CHUNK 行）且正在播切档动画时，先填首屏让动画立刻满帧起跑，
        剩余行通过 self._pending_log_rest 在动画落位后补全（期间如果又切了别的档案则按 gen 自动作废）。
        """
        from core.history_view import log_lines
        # 同上：切换档案前停掉日志框的滚轮缓动，否则新日志会被旧动画带到
        # 上一个档案的滚动位置（末尾那句 setValue(0) 顶不过下一次 tick）。
        self.log_view._sw_cancel()
        self.log_view.clear()
        self._pending_log_rest = None
        if not rec:
            self.log_count.setText("")
            return
        full = None
        try:
            full = history_store.load_record(str(rec.get("id") or ""))
        except Exception:
            full = None
        lines, count = log_lines(full or rec)
        if not lines:
            # 同 Tk:占位那行也按 INFO 灰插入,计数是「1 行」
            lines, count = [("INFO", tr("（这份档案没有日志）"))], 1
        theme = self._theme()
        colors = self._level_colors()
        self.log_count.setText(trp("{0} 行", count))

        defer_rest = bool(getattr(self, "_defer_log_rest", False))
        gen = getattr(self, "_log_gen", 0)
        if defer_rest and len(lines) > self._LOG_FIRST_CHUNK:
            first = lines[:self._LOG_FIRST_CHUNK]
            rest = lines[self._LOG_FIRST_CHUNK:]
            self.log_view.setUpdatesEnabled(False)
            try:
                self._fill_log(first, theme, colors, append=False)
            finally:
                self.log_view.setUpdatesEnabled(True)

            def _fill_rest():
                if getattr(self, "_log_gen", None) != gen:
                    return
                if not self.isVisible():
                    return
                bar = self.log_view.verticalScrollBar()
                keep_pos = bar.value()
                self.log_view.setUpdatesEnabled(False)
                try:
                    self._fill_log(rest, theme, colors, append=True)
                    bar.setValue(keep_pos)
                finally:
                    self.log_view.setUpdatesEnabled(True)

            self._pending_log_rest = _fill_rest
            return

        # 几千行的档案一次灌完:插入期间关掉重绘,否则每行都可能触发滚动条/视口刷新
        self.log_view.setUpdatesEnabled(False)
        try:
            self._fill_log(lines, theme, colors, append=False)
        finally:
            self.log_view.setUpdatesEnabled(True)

    def _fill_log(self, lines, theme, colors, append=False):
        """按级别 / INFO 子类上色,把 lines 灌进 log_view,再钉行高、光标归位。"""
        from PySide6 import QtGui
        from ui import log_kinds as _lk
        from ui.qt_main.grad_button import tk
        danger_bg = theme.get("danger_bg", "#ffc7c7")
        cursor = self.log_view.textCursor()
        if append:
            cursor.movePosition(QtGui.QTextCursor.End)
        else:
            # 行高:Tk 是 linespace + spacing1 + spacing3(=1+1)。QSS 没有 line-height,
            # 只能钉成固定块高,否则中英文行高会随字形忽高忽低。
            # 只给首个空块设一次:insertText("\n") 新开的块继承块格式,省掉「插完再整篇
            # setBlockFormat」——那一步会让几千个块整体重排(实测 5000 行 74ms)。
            h = QtGui.QFontMetrics(self.log_view.font()).lineSpacing() + int(round(tk(2)))
            bf = QtGui.QTextBlockFormat()
            bf.setLineHeight(float(h), QtGui.QTextBlockFormat.FixedHeight.value)
            cursor.setBlockFormat(bf)
        # 几千行逐行 insertText,不并成一个编辑块的话每行都要重新排版一次文档
        cursor.beginEditBlock()
        fmts = {}
        for level, text in lines:
            # INFO 的子类只看行内容(图标 + 中英文关键词);认不出来就保持 INFO 灰
            kind = None
            if level == "INFO":
                try:
                    kind = _lk.classify(text)
                except Exception:
                    kind = None
            key = (level, kind)
            fmt = fmts.get(key)
            if fmt is None:
                fmt = QtGui.QTextCharFormat()
                color = colors.get(level, colors["INFO"])
                if kind is not None:
                    color = _lk.kind_color(theme, kind) or color
                    if _lk.LINE_KINDS[kind][3]:
                        fmt.setFontWeight(QtGui.QFont.Bold)     # 阶段行加粗(同 Tk)
                fmt.setForeground(QtGui.QColor(color))
                if level == "ERROR":
                    # 同 Tk 主日志:只有错误行铺淡红底,警告/模拟不铺
                    fmt.setBackground(QtGui.QColor(danger_bg))
                fmts[key] = fmt
            cursor.insertText(text + "\n", fmt)
        cursor.endEditBlock()
        if not append:
            # 回到顶部:不用 moveCursor(Start) —— 它会让 QTextEdit 为「光标可见」把整篇
            # 再排一遍(实测 5000 行 42ms);只读视图不需要光标位置,滚到 0 即可。
            self.log_view.verticalScrollBar().setValue(0)

    def _toggle_zoom(self, _checked=False):
        """放大 / 还原日志:放大时藏起左边的列表和上面的概览,让日志占满窗口(同 Tk,不另开窗口)。

        布局瞬间切换,动感交给右栏整块滑一下(同 Tk 的 `_滑内容`:160ms OutCubic、30px)。
        """
        on = not self._zoomed
        self._zoomed = on
        self.list_widget.setVisible(not on)
        self.detail.setVisible(not on)
        if on:
            rec = self._current()
            self.zoom_head.setText(self._head_html(rec) if rec else "")
        self.zoom_head.setVisible(bool(on))
        self.zoom_btn.setText(tr("⤡  还原") if on else tr("⤢  放大"))
        self.right_host.slide_in(+1 if on else -1)

    def showEvent(self, event):
        super().showEvent(event)
        # 打开窗口时详情也从右边滑进来(Tk 打开时同样走一次 `_滑内容(+1)`)
        if not getattr(self, "_did_initial_slide", False):
            self._did_initial_slide = True
            self.right_host.slide_in(+1)
    # ---------- 详情 ----------
    def _detail_html(self, rec):
        """概览:标题(时间 · 类型)、结果、源 / 目标、四行统计(数字上色)、耗时、失败条数。"""
        import html
        from core.history_view import stat_rows, result_kind, failed_count
        t = self._theme()
        muted = t.get("muted_fg", "#888")
        num = t.get("data_num_fg", "#6a1b9a")
        warn = t.get("log_warning_fg", "#e65100")
        ok = t.get("ok_fg", "#2e7d32")
        bad = t.get("fail_fg", "#c62828")

        def esc(v):
            return html.escape(str(v))

        def span(color, text):
            return "<span style='color:%s'>%s</span>" % (color, esc(text))

        # 外层统一为 2 列满宽表（标签列定宽 + 内容列占满剩余宽度），确保源目录/目标目录长路径
        # 绝不会被统计列挤成多行；统计行在内容列内用固定列宽的 3 列小表，既舒展排开又四行垂直对齐。
        unit_text = tr(" 个").strip()
        skip_label = tr("跳过")
        fail_label = tr("失败")

        rows = []

        def add(label, value_html):
            # Tk 每行 Label 自带 2px 边距 + 行间 pady 3 → 行距约 24 逻辑(文字只有 16)
            rows.append(
                "<tr>"
                "<td width='74' style='color:%s;padding-right:16px;padding-bottom:8px;"
                "vertical-align:top;white-space:nowrap'>%s</td>"
                "<td style='padding-bottom:8px'>%s</td>"
                "</tr>"
                % (muted, esc(label), value_html)
            )

        def add_stat(label, success, skipped, failed, *, empty_mode=False):
            c_skip = muted if empty_mode else (warn if skipped else muted)
            c_fail = muted if empty_mode else (bad if failed else ok)
            c1 = "%s&nbsp;%s" % (span(num, success), span(muted, unit_text))
            c2 = ("%s&nbsp;&nbsp;%s" % (span(muted, skip_label), span(c_skip, skipped))
                  if skipped is not None else "")
            c3 = "%s&nbsp;&nbsp;%s" % (span(muted, fail_label), span(c_fail, failed))
            inner = (
                "<table style='border-collapse:collapse'><tr>"
                "<td width='105' style='padding-right:16px;white-space:nowrap'>%s</td>"
                "<td width='105' style='padding-right:16px;white-space:nowrap'>%s</td>"
                "<td style='white-space:nowrap'>%s</td>"
                "</tr></table>"
                % (c1, c2, c3)
            )
            add(label, inner)

        if not rec:
            # Tk mw_migration.py:747-756 的「没有档案」骨架:标题 + 源/目标/统计/耗时/失败全是 — 或 0
            data = t.get("data_fg", "#1565c0")
            head = ("<div style='font-size:13pt;font-weight:bold;margin-bottom:4px'>%s</div>"
                    "<div style='font-size:9pt;margin-bottom:6px'>&nbsp;</div>" % esc(tr("没有档案")))
            add(tr("源目录"), span(data, "—"))
            add(tr("目标目录"), span(data, "—"))
            for name, success, skipped, failed in stat_rows({}):
                add_stat(tr(name), success, skipped, failed, empty_mode=True)
            add(tr("耗时"), span(num, "—"))
            add(tr("失败"), span(muted, "—"))
            table = "<table width='100%%' style='border-collapse:collapse'>%s</table>" % "".join(rows)
            return "<div style='font-size:9pt'>%s%s</div>" % (head, table)

        mode = tr("模拟运行") if rec.get("mode") == "dry" else tr("实际迁移")
        result = rec.get("result") or ""
        kind_color = {"ok": ok, "warn": warn, "fail": bad}[result_kind(rec)]
        title = trp("{0}　·　{1}", rec.get("time", "?"), mode)
        head = ("<div style='font-size:13pt;font-weight:bold;margin-bottom:4px'>%s</div>"
                "<div style='font-size:9pt;color:%s;margin-bottom:6px'>%s</div>"
                % (esc(title), kind_color, esc(tr(result) if result else "—")))
        if rec.get("rolled_back"):
            add(tr("已回滚"), esc(rec.get("rollback_time") or tr("是")))
        data = t.get("data_fg", "#1565c0")
        add(tr("源目录"), span(data, rec.get("source") or "—"))
        add(tr("目标目录"), span(data, rec.get("target") or "—"))
        for name, success, skipped, failed in stat_rows(rec):
            add_stat(tr(name), success, skipped, failed, empty_mode=False)
        duration = rec.get("duration")
        add(tr("耗时"), span(num, trp("{0} 秒", duration if duration is not None else "—")))
        nfail = failed_count(rec)
        add(tr("失败"), span(bad, trp("{0} 条（详见日志）", nfail)) if nfail else span(ok, tr("无")))

        table = "<table width='100%%' style='border-collapse:collapse'>%s</table>" % "".join(rows)
        return "<div style='font-size:9pt'>%s%s</div>" % (head, table)

    def _head_html(self, rec):
        """放大时留在顶上那一条:时间 · 模式 + 结果(同 Tk 的顶条,不随概览一起藏)。"""
        import html
        from core.history_view import result_kind
        t = self._theme()
        ok = t.get("ok_fg", "#2e7d32")
        warn = t.get("log_warning_fg", "#e65100")
        bad = t.get("fail_fg", "#c62828")
        mode = tr("模拟运行") if rec.get("mode") == "dry" else tr("实际迁移")
        result = rec.get("result") or ""
        color = {"ok": ok, "warn": warn, "fail": bad}[result_kind(rec)]
        return ("<div style='font-size:13pt;font-weight:bold'>%s</div>"
                "<div style='font-size:9pt;color:%s'>%s</div>"
                % (html.escape(trp("{0}　·　{1}", rec.get("time", "?"), mode)),
                   color, html.escape(tr(result) if result else "—")))

    def _set_buttons_for(self, rec):
        """回滚钮只有在「这条记录有自己的备份」时才可点(早期记录没有)。"""
        busy = self._rb_thread is not None
        has = bool(rec) and not busy
        self.delete_btn.setEnabled(has)
        self.apply_btn.setEnabled(has)                    # 没选中 / 回滚在跑时都不能应用
        self.clear_btn.setEnabled(bool(self.records) and not busy)
        can_rb = False
        if rec and not busy:
            can_rb = self._record_backup_dir(rec) is not None
        self.rollback_btn.setEnabled(can_rb)
        if rec and not can_rb and not busy:
            self.rollback_btn.setToolTip(tr("这条记录没有自己的备份,无法回滚"))
        else:
            self.rollback_btn.setToolTip("")

    def _apply_current(self):
        """把选中的那份档案回填到主界面,成功了就关掉历史窗(同 Tk 版:应用完窗口就收)。

        只回填、不启动迁移。回填失败(档案读不出来 / 没清单 / 主界面在忙)时窗口留着,
        主窗口已经弹了原因,用户可以换一份再试。
        """
        rec = self._current()
        if rec is None or self._rb_thread is not None:
            return
        if self.window._apply_record(rec, source=tr("历史里选中的那份档案")):
            self.accept()

    def _record_backup_dir(self, rec):
        """返回这条记录可用的备份目录(Path),没有则 None。

        对齐 Tk 版:优先按记录分的 rec_<id>/,其存在才算「可回滚到这一次」。
        """
        tgt = (self.window.target_path or "").strip()
        rid = str(rec.get("id") or "")
        if not tgt or not rid:
            return None
        try:
            from core.migrator import get_record_backup_path
            p = get_record_backup_path(Path(tgt), rid)
            return p if p and p.exists() else None
        except Exception:
            return None
    # ---------- 删除 / 清空 ----------
    def _delete_current(self):
        rec = self._current()
        if not rec:
            return
        if QtWidgets.QMessageBox.question(
                self, tr("删除档案"),
                trp("确定删除 {0} 这份档案吗？\n（只删记录，不影响任何游戏文件）",
                    rec.get("time", ""))) != QtWidgets.QMessageBox.Yes:
            return
        try:
            history_store.delete_record(str(rec.get("id") or ""))
        except Exception:
            pass
        self._refresh(keep_row=self.list_widget.currentRow())

    def _clear_all(self):
        if not self.records:
            return
        if QtWidgets.QMessageBox.question(
                self, tr("清空"), tr("确定清空全部迁移历史?此操作不可撤销。")) \
                != QtWidgets.QMessageBox.Yes:
            return
        try:
            history_store.clear_all()
        except Exception:
            pass
        self._refresh()

    # ---------- 回滚 ----------
    def _do_rollback(self):
        rec = self._current()
        if not rec:
            return
        tgt = (self.window.target_path or "").strip()
        if not tgt or not Path(tgt).exists():
            QtWidgets.QMessageBox.critical(
                self, tr("回滚失败"), tr("请先在主界面选择一个存在的目标实例目录。"))
            return
        backup_dir = self._record_backup_dir(rec)
        if backup_dir is None:
            QtWidgets.QMessageBox.critical(
                self, tr("回滚失败"), tr("这条迁移记录没有可用的备份,回滚不了。"))
            return

        # 这份备份里实际有哪些类别 → 让用户勾(按记住的 rollback_parts 预勾)
        parts = pick_rollback_parts(self, self.window, backup_dir)
        if not parts:
            return

        if not self._confirm_rollback(rec, parts):
            return

        self._start_rollback_worker(tgt, str(backup_dir),
                                    str(rec.get("id") or ""), parts)

    def _confirm_rollback(self, rec, parts):
        """回滚是破坏性的:要把话说全(还原哪次、会覆盖什么、不可撤销)。文案同 Tk 版。"""
        when = str(rec.get("time") or "")
        head = (trp("要把目标实例恢复到「{0}」这次迁移之前吗？", when) if when
                else tr("要把目标实例恢复到最近一次迁移之前吗？"))
        body = (head + "\n\n"
                + tr("会用备份覆盖当前内容：mods / config / saves 以及「其它文件」清单里复制过的部分"
                     "都会还原，迁移前不存在的东西会被删掉。")
                + "\n\n" + trp("本次还原：{0}", " / ".join(sorted(parts)))
                + "\n\n" + tr("此操作不可撤销。回滚过程看主界面的执行日志。"))
        box = QtWidgets.QMessageBox(self)
        box.setIcon(QtWidgets.QMessageBox.Warning)
        box.setWindowTitle(tr("↩ 回滚到迁移前"))
        box.setText(body)
        go = box.addButton(tr("回滚"), QtWidgets.QMessageBox.AcceptRole)
        cancel = box.addButton(tr("先不滚"), QtWidgets.QMessageBox.RejectRole)
        set_button_kind(go, "danger")
        set_button_kind(cancel, "neutral")
        apply_button_styles(box, theme_for(self))
        box.setDefaultButton(box.buttons()[-1])          # 默认落在「先不滚」,回车不会误回滚
        box.exec()
        return box.clickedButton() is go

    def _start_rollback_worker(self, tgt, backup_dir, record_id, parts):
        """起后台 QThread 跑 do_restore;日志经信号回灌主窗口日志区。"""
        self.window.log("=" * 40, "INFO")
        self.window.log(tr("🔄 开始回滚..."), "INFO")
        self._rb_worker = RollbackWorker(tgt, backup_dir, record_id, parts)
        self._rb_thread = QtCore.QThread()
        self._rb_worker.moveToThread(self._rb_thread)
        self._rb_worker.log_signal.connect(self.window.log)
        self._rb_worker.finished_signal.connect(self._on_rollback_done)
        self._rb_thread.started.connect(self._rb_worker.run)
        self._set_buttons_for(self._current())  # busy → 全灰
        self.rollback_btn.setText(tr("回滚中..."))
        self._rb_thread.start()
        self._refresh_main_busy()

    def _refresh_main_busy(self):
        """回滚开始 / 结束时让主窗口按最新忙态重新锁定 / 解锁(主窗口的 busy_task_name 会问回滚)。"""
        fn = getattr(self.window, "_refresh_busy_state", None)
        if callable(fn):
            try:
                fn()
            except Exception:
                pass

    @QtCore.Slot(bool, str)
    def _on_rollback_done(self, success, record_id):
        # 收尾线程
        if self._rb_thread:
            self._rb_thread.quit()
            self._rb_thread.wait()
        self._rb_thread = None
        self._rb_worker = None
        self.rollback_btn.setText(tr("↩ 回滚到迁移前"))
        self._refresh_main_busy()

        if success:
            try:
                from core.migrator import mark_rollback
                mark_rollback(Path(self.window.target_path.strip()),
                              record_id or None)
            except Exception:
                pass
            self.window.log(tr("✅ 回滚完成"), "SUCCESS")
            if hasattr(self.window, "toast"):
                self.window.toast(tr("⏪ 回滚完成"), "ok")
            QtWidgets.QMessageBox.information(
                self, tr("回滚完成"), tr("已还原到这次迁移之前。"))
        else:
            self.window.log(tr("❌ 回滚失败,目标实例可能处于不完整状态"), "ERROR")
            if hasattr(self.window, "toast"):
                self.window.toast(tr("❌ 回滚失败,请查看日志"), "error")
            QtWidgets.QMessageBox.critical(
                self, tr("回滚失败"), tr("回滚未成功,请查看主界面日志。"))
        self._refresh(keep_row=self.list_widget.currentRow())

    def closeEvent(self, event):
        # 回滚进行中不许关窗(避免线程还在写文件时窗口被销毁)
        if self._rb_thread is not None:
            QtWidgets.QMessageBox.warning(
                self, tr("请稍候"), tr("回滚正在进行,完成后再关闭。"))
            event.ignore()
            return
        event.accept()
