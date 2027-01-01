# ui/qt_main/history.py
"""Qt 历史与回滚窗口。

- HistoryDialog:列出迁移档案(utils.history_store),右侧看详情,底部可回滚/删除/清空。
- RollbackWorker:后台 QThread 执行 core.migrator.do_restore(回滚读写大量文件,
  绝不能在主线程跑),日志用 Signal 送回主线程 —— 与 migration.py 同一套线程模式。
- PartPickerDialog:回滚前问「还原哪些类别」,只勾这份备份里实际有的。

回滚只使用档案原目标下的专属备份(get_record_backup_path)。
  do_restore(parts=...) 执行;成功后 mark_rollback(target, record_id) 标记。
"""
import sys
from collections import OrderedDict
from pathlib import Path

_QT_DIR = Path(__file__).resolve().parent.parent.parent / "_qt"
if _QT_DIR.is_dir() and str(_QT_DIR) not in sys.path:
    sys.path.insert(0, str(_QT_DIR))

from PySide6 import QtGui, QtWidgets, QtCore  # noqa: E402

from ui.qt_win import fit_window
from ui.qt_data_colors import DataHighlighter, DataLabel, ink as data_ink
from ui.qt_scenery import Scenery
from ui import qt_card_surface, qt_gpu
from utils.i18n import tr, trp, trf  # noqa: E402
from utils import fx, history_store  # noqa: E402
from ui.qt_frame_anim import FrameAnim, TransitionInput, draw_slide  # noqa: E402
from ui.qt_button_icons import IconButton, split as split_icon  # noqa: E402
from ui.qt_main import popup_backdrop  # noqa: E402
from ui.qt_main.dialog_style import apply_button_styles, set_button_kind, theme_for  # noqa: E402
from ui.qt_big_view import SmoothTextEdit, _SolidListView  # noqa: E402

# 回滚类别的中文标签(键见 core.migrator._RESTORE_PARTS)
_PART_LABELS = {
    "mods": "模组 (mods)",
    "config": "配置 (config)",
    "saves": "存档 (saves)",
    "files": "根目录文件 (options.txt 等)",
    "extras": "其它文件(你清单里加的)",
}
_PART_ORDER = ("mods", "config", "saves", "files", "extras")


class RollbackWorker(QtCore.QObject):
    """后台回滚 worker。放进 QThread,通过信号把日志/结果送回主线程。"""

    log_signal = QtCore.Signal(str, str)        # (message, level)
    finished_signal = QtCore.Signal(bool, str)  # (success, record_id)

    def __init__(self, tgt_path, backup_dir, record_id, parts, preview=None):
        super().__init__()
        self.tgt_path = tgt_path
        self.backup_dir = backup_dir
        self.record_id = record_id or ""
        self.parts = parts
        self.preview = preview

    def _log(self, message, level="INFO"):
        self.log_signal.emit(str(message), str(level))

    @QtCore.Slot()
    def run(self):
        from core.migrator import do_restore
        success = False
        try:
            success = bool(do_restore(self.tgt_path, log_func=self._log,
                                      backup_dir=self.backup_dir, parts=self.parts,
                                      preview=self.preview))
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
        ok_button.setText(tr("回滚影响预览"))
        set_button_kind(ok_button, "primary")
        set_button_kind(buttons.button(QtWidgets.QDialogButtonBox.Cancel), "neutral")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        apply_button_styles(self, theme_for(self))

    @staticmethod
    def _label_for(key, cnt):
        base = tr(_PART_LABELS.get(key, key))
        if cnt == 0:
            return trp("{0} — 这份备份里没有", base)
        if key == "saves":
            return base + " — " + tr("按世界还原，保留其他新增存档")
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
CARD_H = 92
CARD_GAP = 8
CARD_RADIUS = 11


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


def _palette(theme):
    """沿用旧版主题底色，卡片悬停和选中分别混入 5% 和 10% 的强调色。"""
    bg = _color(theme.get("bg"), "#f0f0f0")
    dark = bg.lightness() < 128
    panel = _color(theme.get("panel_bg"), "#333333" if dark else "#fafafa")
    edge = _color(theme.get("border"), "#3f3f3f" if dark else "#d6d6d6")
    accent = _color(theme.get("accent"), "#64b5f6" if dark else "#1e88e5")
    return dict(
        bg=bg.name(), panel=panel.name(), edge=edge.name(), log=bg.name(),
        ink=theme.get("fg", "#ffffff" if dark else "#000000"),
        soft=theme.get("muted_fg", "#aaaaaa" if dark else "#6b6b6b"),
        accent=accent.name(), tint=_mix(panel, accent, .10).name(),
        hover=_mix(panel, accent, .05).name(), tile=bg.name(),
        rail=_mix(edge, accent, .40).name(),
    )


def _result_color(rec, theme):
    from core.history_view import result_kind
    return {"ok": theme.get("ok_fg", "#2e7d32"), "warn": theme.get("log_warning_fg", "#e65100"),
            "fail": theme.get("fail_fg", "#c62828")}[result_kind(rec)]


class _HistoryIcon(QtWidgets.QWidget):
    """用逻辑坐标画回溯时钟，避免依赖系统彩色表情字体。"""

    def __init__(self, palette):
        super().__init__()
        self.setFixedSize(42, 42)
        self.colors = palette

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(self.colors["tint"]))
        p.drawRoundedRect(self.rect(), 12, 12)
        pen = QtGui.QPen(QtGui.QColor(self.colors["accent"]), 2.2)
        pen.setCapStyle(QtCore.Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawArc(10, 10, 22, 22, 165 * 16, -307 * 16)
        p.drawLine(10, 18, 9, 12)
        p.drawLine(10, 18, 16, 17)
        p.drawLine(21, 15, 21, 21)
        p.drawLine(21, 21, 25, 24)
        p.end()



class ApplyPreviewDialog(QtWidgets.QDialog):
    """Read-only preview of a history record before it is applied to the main window."""

    _keys = ("mods", "configs", "extras")

    def __init__(self, window, record):
        super().__init__(window)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        self.setWindowTitle(tr("预览上次记录"))
        fit_window(self, 560, 475, 735, 600, window.screen())
        self.record = record
        self._names = tuple(tr(name) for name in ("模组", "配置", "其它文件"))
        theme = theme_for(window)
        colors = _palette(theme)

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        head = QtWidgets.QHBoxLayout()
        head.setSpacing(12)
        head.addWidget(_HistoryIcon(colors))
        caption = QtWidgets.QVBoxLayout()
        caption.setSpacing(3)
        title = QtWidgets.QLabel(self.windowTitle())
        title.setObjectName("previewTitle")
        title.setStyleSheet("font-size: 18px; font-weight: 700;")
        caption.addWidget(title)
        mode = {"dry": tr("模拟运行"), "real": tr("实际迁移")}.get(record.get("mode"))
        self.mode_badge = QtWidgets.QLabel(mode or tr("历史记录"))
        self.mode_badge.setObjectName("previewMode")
        meta = QtWidgets.QHBoxLayout()
        meta.setContentsMargins(0, 0, 0, 0)
        meta.setSpacing(8)
        details = DataLabel(record.get("time", ""), theme=theme)
        details.setObjectName("previewMeta")
        meta.addWidget(details)
        meta.addWidget(self.mode_badge)
        meta.addStretch(1)
        caption.addLayout(meta)
        head.addLayout(caption, 1)
        root.addLayout(head)

        summary = QtWidgets.QFrame()
        summary.setObjectName("previewSummary")
        summary_layout = QtWidgets.QHBoxLayout(summary)
        summary_layout.setContentsMargins(0, 0, 0, 0)
        summary_layout.setSpacing(8)
        self.summary_values = {}
        self.summary_cards = {}
        for key, name in zip(self._keys, self._names):
            entries = record.get("lists", {}).get(key, ())
            count = len(entries) if isinstance(entries, (list, tuple)) else 0
            card = QtWidgets.QFrame()
            card.setObjectName("previewStatCard")
            card.setProperty("empty", count == 0)
            box = QtWidgets.QVBoxLayout(card)
            box.setContentsMargins(12, 8, 12, 8)
            box.setSpacing(2)
            value = DataLabel(str(count) if count else tr("将清空"), theme=theme)
            value.setObjectName("previewStatValue")
            value.setProperty("empty", count == 0)
            label = QtWidgets.QLabel(name)
            label.setObjectName("previewStatLabel")
            box.addWidget(value)
            box.addWidget(label)
            summary_layout.addWidget(card, 1)
            self.summary_values[key] = value
            self.summary_cards[key] = card
        root.addWidget(summary)

        paths = QtWidgets.QFrame()
        paths.setObjectName("previewPaths")
        fields = QtWidgets.QGridLayout(paths)
        fields.setContentsMargins(13, 8, 13, 8)
        fields.setHorizontalSpacing(14)
        fields.setVerticalSpacing(1)
        fields.setColumnStretch(1, 1)
        self.path_values = {}
        for i, (key, name) in enumerate((("source", tr("来源")), ("target", tr("目标")),
                                         ("world", tr("存档")))):
            label = QtWidgets.QLabel(name)
            label.setObjectName("previewPathLabel")
            fields.addWidget(label, i, 0)
            value = QtWidgets.QLineEdit(record.get(key, ""))
            value.setObjectName("previewPathValue")
            value.setAccessibleName(name)
            value.setReadOnly(True)
            value.setPlaceholderText(tr("保留当前值"))
            value.setCursorPosition(0)
            value.setToolTip(value.text() or tr("保留当前值"))
            fields.addWidget(value, i, 1)
            self.path_values[key] = value
        root.addWidget(paths)

        list_heading = QtWidgets.QHBoxLayout()
        list_heading.setContentsMargins(1, 0, 1, 0)
        self.list_title = QtWidgets.QLabel(tr("清单预览"))
        self.list_title.setObjectName("previewSectionTitle")
        list_heading.addWidget(self.list_title)
        list_heading.addStretch(1)
        self.list_count = DataLabel(theme=theme)
        self.list_count.setObjectName("previewListCount")
        list_heading.addWidget(self.list_count)
        root.addLayout(list_heading)

        tab_row = QtWidgets.QHBoxLayout()
        tab_row.setContentsMargins(0, 0, 0, 0)
        self.tabs = QtWidgets.QTabBar()
        self.tabs.setDrawBase(False)
        self.tabs.setExpanding(True)
        self.tabs.setCursor(QtCore.Qt.PointingHandCursor)
        self.tabs.setObjectName("previewTabs")
        for name in self._names:
            self.tabs.addTab(name)
        tab_row.addWidget(self.tabs, 1)
        root.addLayout(tab_row)

        self.items = SmoothTextEdit()
        self.items.setObjectName("previewItems")
        self.items.setReadOnly(True)
        self.items.setUndoRedoEnabled(False)
        self.items.setMinimumHeight(120)
        self.items.setPlaceholderText(tr("将清空此清单"))
        root.addWidget(self.items, 1)
        self.tabs.setCurrentIndex(next(
            (i for i, key in enumerate(self._keys) if record.get("lists", {}).get(key)), 0))
        self.tabs.currentChanged.connect(self._show_list)
        self._show_list(self.tabs.currentIndex())

        notice = QtWidgets.QFrame()
        notice.setObjectName("previewNotice")
        notice_row = QtWidgets.QHBoxLayout(notice)
        notice_row.setContentsMargins(10, 7, 12, 7)
        notice_row.setSpacing(8)
        notice_icon = QtWidgets.QLabel("ℹ")
        notice_icon.setObjectName("previewNoticeIcon")
        notice_row.addWidget(notice_icon, 0, QtCore.Qt.AlignTop)
        hint = QtWidgets.QLabel(tr("仅更新主界面，应用后可撤销。不会启动迁移。"))
        hint.setObjectName("previewNoticeText")
        hint.setWordWrap(True)
        notice_row.addWidget(hint, 1)
        root.addWidget(notice)

        actions = QtWidgets.QHBoxLayout()
        actions.setContentsMargins(0, 2, 0, 0)
        actions.addStretch()
        self.cancel = QtWidgets.QPushButton(tr("取消"))
        self.cancel.clicked.connect(self.reject)
        self.confirm = QtWidgets.QPushButton(tr("确认应用"))
        self.confirm.clicked.connect(self.accept)
        for btn, kind in ((self.cancel, "tool"), (self.confirm, "neutral")):
            btn.setAutoDefault(False)
            btn.setMinimumWidth(100)
            btn.setMinimumHeight(34)
            set_button_kind(btn, kind)
            actions.addWidget(btn)
        root.addLayout(actions)
        self.cancel.setFocus()
        apply_button_styles(self, theme)
        self.setStyleSheet(self.styleSheet() + """
            QDialog { background: %(bg)s; }
            QLabel { color: %(ink)s; background: transparent; }
            QLabel#previewMeta { color: %(soft)s; font-size: 10px; }
            QLabel#previewMode {
                color: %(accent)s; background: %(tint)s; border: 1px solid %(edge)s;
                border-radius: 8px; padding: 2px 8px; font-size: 10px; font-weight: 600;
            }
            QFrame#previewSummary { background: transparent; }
            QFrame#previewStatCard {
                background: %(panel)s; border: 1px solid %(edge)s; border-radius: 11px;
            }
            QFrame#previewStatCard[empty="true"] {
                background: %(hover)s; border-color: %(accent)s;
            }
            QLabel#previewStatValue {
                color: %(accent)s; font-size: 20px; font-weight: 700;
            }
            QLabel#previewStatValue[empty="true"] { color: %(soft)s; font-size: 11px; }
            QLabel#previewStatLabel { color: %(soft)s; font-size: 10px; }
            QFrame#previewPaths {
                background: %(panel)s; border: 1px solid %(edge)s; border-radius: 11px;
            }
            QLabel#previewPathLabel { color: %(soft)s; font-size: 10px; }
            QLineEdit#previewPathValue {
                color: %(path)s; background: transparent; padding: 2px 3px; min-height: 24px;
                border: none; selection-background-color: %(accent)s; selection-color: white;
            }
            QLabel#previewSectionTitle { font-size: 12px; font-weight: 650; }
            QLabel#previewListCount {
                color: %(accent)s; background: %(tint)s; border-radius: 8px;
                padding: 3px 9px; font-size: 10px; font-weight: 600;
            }
            QFrame#previewNotice {
                background: %(tint)s; border: 1px solid %(edge)s;
                border-left: 3px solid %(accent)s; border-radius: 8px;
            }
            QLabel#previewNoticeIcon { color: %(accent)s; font-size: 14px; font-weight: 700; }
            QLabel#previewNoticeText { color: %(soft)s; font-size: 10px; }
            QTextEdit#previewItems {
                color: %(path)s; background: %(panel)s; border: 1px solid %(edge)s;
                border-radius: 11px; padding: 8px 10px;
                selection-background-color: %(accent)s; selection-color: white;
            }
            QTextEdit QScrollBar:vertical { background: transparent; border: none; width: 9px; }
            QTextEdit QScrollBar::handle:vertical {
                background: %(rail)s; min-height: 24px; border-radius: 4px; margin: 1px;
            }
            QTextEdit QScrollBar::handle:vertical:hover { background: %(accent)s; }
            QTextEdit QScrollBar::sub-line, QTextEdit QScrollBar::add-line { height: 0; }
            QTextEdit QScrollBar::add-page, QTextEdit QScrollBar::sub-page { background: transparent; }
            QTabBar::tab {
                background: %(panel)s; color: %(soft)s; border: 1px solid %(edge)s;
                border-radius: 8px; font-weight: 600; padding: 7px 9px; margin: 0 2px;
            }
            QTabBar::tab:hover { background: %(hover)s; color: %(ink)s; }
            QTabBar::tab:selected {
                background: %(tint)s; color: %(accent)s; border-color: %(accent)s;
            }
        """ % dict(colors, path=data_ink(theme, "path")))

    def _show_list(self, index):
        self.items._sw_cancel()
        if not 0 <= index < len(self._keys):
            return
        key = self._keys[index]
        name = self._names[index]
        entries = self.record.get("lists", {}).get(key, ())
        entries = entries if isinstance(entries, (list, tuple)) else ()
        count = len(entries)
        self.items.setAccessibleName(name)
        self.items.setPlaceholderText(tr("将清空此清单"))
        self.items.setPlainText("\n".join(str(entry) for entry in entries if entry is not None))
        self.list_count.setText(trf("{n} 项", n=count) if count else tr("将清空"))

def _card_name(path):
    """源/目标的最后一段目录名(同 Tk `_名`:两种斜杠都认,空路径给 ?)。"""
    parts = [p for p in str(path or "").replace("\\", "/").rstrip("/").split("/") if p]
    return parts[-1] if parts else "?"


class HistoryCardDelegate(QtWidgets.QStyledItemDelegate):
    """时间与模式置顶，第二行展示路径，末行展示结果和耗时。"""

    def __init__(self, theme_getter, parent=None):
        super().__init__(parent)
        self._theme = theme_getter
        self._tile_theme = {}
        self._tiles = OrderedDict()
        self._records = ()
        self.hover_row = -1
        # 字体与 FontMetrics 只建一次：平滑滚动时 240Hz 触发 paint，每卡 4 次 new QFontMetrics 会拖掉一半帧率
        self._f_time = QtGui.QFont("Microsoft YaHei", 10)
        self._f_time.setBold(True)
        self._f_body = QtGui.QFont("Microsoft YaHei", 9)
        self._f_small = QtGui.QFont("Microsoft YaHei", 8)
        self._fm_time = QtGui.QFontMetrics(self._f_time)
        self._fm_body = QtGui.QFontMetrics(self._f_body)
        self._fm_small = QtGui.QFontMetrics(self._f_small)

    def set_records(self, records):
        # 与 HistoryDialog 共用筛选后的行序。整份档案放进 Qt 的 item role 会让
        # 每次取值都把几千行 log_lines 和清单转回 Python，即使只画一条边。
        self._records = records
        self.hover_row = -1
        self._tiles.clear()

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
        tile = self.row_tile(index.row(), option.rect.width(), painter.device().devicePixelRatioF(),
                             bool(option.state & QtWidgets.QStyle.State_Selected))
        if tile is not None:
            painter.drawPixmap(option.rect.topLeft(), tile)

    def row_tile(self, row, row_width, scale, selected):
        """常规视口和 Quick 共用整行，透明边缘包含卡片间距。"""
        theme = self._theme() or {}
        if self._tile_theme != theme:
            self._tile_theme = dict(theme)
            self._tiles.clear()
        width = row_width - 7
        if width < 60:
            return
        hovered = not selected and row == self.hover_row
        # 分数缩放时 Qt 可能重画整个视口。每行只缓存当前状态，移动时复用文字和圆角。
        key = (width, scale, selected, hovered)
        cached = self._tiles.get(row)
        if cached is None or cached[0] != key:
            rec = self._records[row] if 0 <= row < len(self._records) else {}
            tile = QtGui.QPixmap(QtCore.QSize(row_width, CARD_H + CARD_GAP) * scale)
            tile.setDevicePixelRatio(scale)
            tile.fill(QtCore.Qt.transparent)
            with QtGui.QPainter(tile) as p:
                self._draw_card(p, QtCore.QRect(0, 0, width, CARD_H), rec, theme, selected, hovered)
            self._tiles[row] = key, tile
        else:
            tile = cached[1]
        self._tiles.move_to_end(row)
        if len(self._tiles) > 40:
            self._tiles.popitem(last=False)
        return tile

    def _draw_card(self, painter, card, rec, theme, selected, hovered):
        colors = _palette(theme)
        fill = colors["tint" if selected else "hover" if hovered else "panel"]
        edge = colors["accent" if selected else "rail" if hovered else "edge"]
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setBrush(QtGui.QColor(fill))
        painter.setPen(QtGui.QPen(QtGui.QColor(edge), 1.5 if selected else 1))
        painter.drawRoundedRect(QtCore.QRectF(card).adjusted(1, 1, -1, -1), CARD_RADIUS, CARD_RADIUS)
        inner = card.adjusted(15, 0, -15, 0)
        number = QtGui.QColor(data_ink(theme, "number"))
        path = QtGui.QColor(data_ink(theme, "path"))
        dry = rec.get("mode") == "dry"
        mode = tr("模拟") if dry else tr("实际")
        mode_color = QtGui.QColor(theme.get("data_fg", "#1565c0") if dry else colors["accent"])
        width = self._fm_small.horizontalAdvance(mode) + 16
        badge = QtCore.QRect(inner.right() - width, inner.top() + 11, width, 21)
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(_mix(QtGui.QColor(fill), mode_color, .14))
        painter.drawRoundedRect(badge, 6, 6)
        self._draw_line(painter, badge, 10, mode, self._f_small, mode_color, QtCore.Qt.AlignHCenter)
        time = self._fm_time.elidedText(str(rec.get("time") or "?"), QtCore.Qt.ElideRight,
                                        max(0, inner.width() - width - 8))
        self._draw_line(painter, inner, 21, time, self._f_time, number)

        names = [_card_name(rec.get(k)) for k in ("source", "target")]
        available = inner.width() - self._fm_body.horizontalAdvance("  →  ")
        widths = [self._fm_body.horizontalAdvance(n) for n in names]
        route = "  →  ".join(self._fm_body.elidedText(
            n, QtCore.Qt.ElideMiddle, max(available // 2, available - widths[1-i]))
            for i, n in enumerate(names))
        self._draw_line(painter, inner, 46, route, self._f_body, path)
        result = tr("已回滚") if rec.get("rolled_back") else tr(str(rec.get("result") or "—"))
        color = QtGui.QColor(colors["accent"] if rec.get("rolled_back") else _result_color(rec, theme))
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(inner.left(), inner.top() + 69, 7, 7)
        duration = trp("{0} 秒", rec.get("duration") if rec.get("duration") is not None else "—")
        duration = self._fm_body.elidedText(duration, QtCore.Qt.ElideRight, inner.width() // 3)
        status = self._fm_body.elidedText(result, QtCore.Qt.ElideRight,
                                          inner.width() - self._fm_body.horizontalAdvance(duration) - 24)
        self._draw_line(painter, inner.adjusted(13, 0, 0, 0), 72, status, self._f_body, color)
        self._draw_line(painter, inner, 72, duration, self._f_body, number, QtCore.Qt.AlignRight)


class _ArchiveSurface(qt_card_surface.Surface):
    """Quick 只移动已缓存的档案行，滚轮曲线、选择和索引仍由列表维护。"""

    def _background(self):
        if self.view.wallpaper:
            return QtGui.QColor(QtCore.Qt.transparent)
        return self.view.viewport().palette().base().color()

    def _display_offset(self, offset):
        if getattr(self.view, "_sw_active", False) and round(self.view._sw_cur) == offset:
            return self.view._sw_cur
        return offset

    def _rows(self, rows, delegate, width, offset, dpr):
        model, selection = self.view.model(), self.view.selectionModel()
        alive = {}
        for row in rows:
            tile = delegate.row_tile(row, width, dpr, selection.isSelected(model.index(row, 0)))
            if tile is None:
                continue
            cached = self.keys.get(row)
            if cached is None or cached[0] != tile.cacheKey():
                self.serial += 1
                cached = tile.cacheKey(), str(self.serial), tile
            alive[row] = cached
        return alive


class ArchiveListWidget(_SolidListView, QtWidgets.QListWidget):
    """档案卡列表:默认的列表行为(selectedRow / 键盘 / 滚轮)之外,只多记一个悬停行。

    悬停不靠 QSS(`::item:hover` 只能换整块底色,画不出圆角卡),改成把行号交给
    delegate,由它在 paint 里选「悬停」那一档底色与描边。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        # 卡片已有完整的圆角选中框，通用竖线会穿过卡片下方的间隙。
        self.setProperty("customRowHighlight", True)
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)          # 不跟踪就只能等按键才收到 mouseMove
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        # Tk 版是逐像素平滑滚动;按行跳在 92px 的卡片上看得出"跳格"
        self.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.surface = None

    def enable_card_surface(self):
        if qt_gpu.enabled("HISTORY"):
            self.surface = qt_card_surface.attach(self, CARD_H + CARD_GAP, surface_type=_ArchiveSurface)

    def paintEvent(self, event):
        if self.surface is not None and not self.surface.widget.isHidden():
            self.surface.sync()
        else:
            super().paintEvent(event)

    def _sw_ensure_timer(self):
        if self.surface is not None and self.surface.widget.isVisible() and self.surface.scene.isExposed():
            self.surface.root.setProperty("moving", True)
        else:
            super()._sw_ensure_timer()

    def _sw_stop_timer(self):
        if self.surface is not None:
            self.surface.root.setProperty("moving", False)
            self.surface.root.setProperty("offset", self.verticalScrollBar().value())
        super()._sw_stop_timer()

    def tick_scroll(self, now=None):
        before = self.verticalScrollBar().value()
        running = super().tick_scroll(now)
        if running and self.surface is not None and before == self.verticalScrollBar().value():
            self.surface.set_offset(before)
        return running

    def wheel_px(self) -> float:
        return CARD_H + CARD_GAP

    def wheelEvent(self, event):
        # 一格一张档案。反向时从当前画面起步，避免先走完旧方向积攒的目标。
        if getattr(self, "_sw_active", False) and event.pixelDelta().isNull():
            remaining = self._sw_target - self._sw_cur
            if remaining * event.angleDelta().y() > 0:
                self._sw_cancel()
        super().wheelEvent(event)

    def mousePressEvent(self, event):
        # 按下时就固定指针下的卡片，防止松手时惯性已把下一张滑到指针下。
        if self._sw_busy():
            self._sw_cancel()
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        # 方向键选中相邻的可见行时，Qt 不一定移动滚动条，旧目标仍会把它带出视口。
        if self._sw_busy() and event.key() in (
                QtCore.Qt.Key_Up, QtCore.Qt.Key_Down, QtCore.Qt.Key_Home, QtCore.Qt.Key_End,
                QtCore.Qt.Key_PageUp, QtCore.Qt.Key_PageDown):
            self._sw_cancel()
        super().keyPressEvent(event)

    def scrollContentsBy(self, dx, dy):
        surface = getattr(self, "surface", None)
        if surface is not None and not surface.widget.isHidden():
            surface.set_offset(self.verticalScrollBar().value())
        else:
            super().scrollContentsBy(dx, dy)
        viewport = self.viewport()
        if surface is not None and surface.pointer is not None:
            self._sync_hover(surface.pointer)
        elif viewport.underMouse():
            self._sync_hover(viewport.mapFromGlobal(QtGui.QCursor.pos()))

    def _sync_hover(self, pos):
        row = self.indexAt(pos).row() if pos.x() >= 0 else -1
        delegate = self.itemDelegate()
        previous = getattr(delegate, "hover_row", -1)
        if previous == row or delegate is None:
            return
        delegate.hover_row = row
        for changed in (previous, row):
            if 0 <= changed < self.count():
                self.update(self.model().index(changed, 0))

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        self._sync_hover(event.position().toPoint())

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._sync_hover(QtCore.QPoint(-1, -1))


class _RoundPanel(QtWidgets.QWidget):
    """承载概览和日志的圆角面板。"""

    RADIUS = 14

    def __init__(self, parent=None):
        super().__init__(parent)
        self._theme = {}
        self.setAttribute(QtCore.Qt.WA_StyledBackground, False)

    def set_theme(self, theme):
        self._theme = dict(theme or {})
        self.update()

    def _colors(self):
        colors = _palette(self._theme)
        return colors["panel"], colors["edge"]

    def paintEvent(self, _e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        bg, bd = self._colors()
        r = QtCore.QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        p.setBrush(QtGui.QColor(bg))
        p.setPen(QtGui.QPen(QtGui.QColor(bd), 1))
        p.drawRoundedRect(r, self.RADIUS, self.RADIUS)
        p.end()


class _SlideSnapshot(qt_gpu.PaintWidget):
    """右栏滑入期间盖在顶上的位图快照（不藏掉真正的 _child，而是用不透明窗口底色盖住，
    让 _child 留在原地不动、既避免每帧重绘几千行 QTextEdit，又保持子控件 isVisible() 语义不变）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pix = None
        self._bg = QtGui.QColor("#2e2e2e")
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        # 每帧都铺满底色，不再重绘快照下方的概览和日志。
        self.setAttribute(QtCore.Qt.WA_OpaquePaintEvent, True)
        self.hide()

    def set_snapshot(self, pix, bg_color, dx=0.0):
        self._pix = pix
        self._bg = QtGui.QColor(bg_color)
        self._dx = float(dx)
        self.update()

    def set_dx(self, dx):
        previous = self._dx
        self._dx = float(dx)
        if previous != self._dx:
            self.update()

    def draw_content(self, p):
        # 整块先铺对话框底色遮住底下静止的 _child，再在偏移 _dx 处画快照（滑出的空白边就是底色）
        popup_backdrop.paint_under(self, p, self._bg)
        if self._pix is not None and not self._pix.isNull():
            draw_slide(p, self._pix, QtCore.QPointF(self._dx, 0.))


class _ZoomTransition(qt_gpu.PaintWidget):
    """覆盖两栏，用首尾快照移动日志边界，避免逐帧重排长文档。"""

    def __init__(self, dialog):
        super().__init__(dialog)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.setAttribute(QtCore.Qt.WA_OpaquePaintEvent)
        self.hide()
        self.anim = FrameAnim(self)
        self.anim.setEasingCurve(QtCore.QEasingCurve.InOutSine)
        self.anim.valueChanged.connect(self._step)
        self.anim.finished.connect(self._settle)
        self.normal = self.large = None
        self.fraction = 0.0
        self.anchor = None
        self.reflow = QtCore.QTimer(self)
        self.reflow.timeout.connect(self._layout_batch)

    def prepare(self):
        """记住首行。先在顶部改宽，避免 Qt 同步排版到几千行后的滚动位置。"""
        view = self.parentWidget().log_view
        bar = view.verticalScrollBar()
        self.reflow.stop()
        if self.anchor is None and bar.value():
            self.anchor = view.cursorForPosition(QtCore.QPoint(0, 0))
            self.anchor_y = view.cursorRect(self.anchor).top()
            self.at_bottom = bar.value() == bar.maximum()
            # 先在原布局截取文本。改宽后再移动 QTextCursor 会强制排版到锚点。
            doc = view.document()
            count = self.height() // max(1, view.fontMetrics().height()) + 3
            first = min(self.anchor.blockNumber(), max(0, doc.blockCount() - count))
            self.preview_row = self.anchor.blockNumber() - first
            cursor = QtGui.QTextCursor(doc.findBlockByNumber(first))
            self.first_format = cursor.blockFormat()
            end = doc.findBlockByNumber(first + count)
            cursor.setPosition(end.position() if end.isValid() else doc.characterCount() - 1,
                               QtGui.QTextCursor.KeepAnchor)
            self.fragment = cursor.selection()
        if self.anchor is not None:
            bar.setValue(0)
            self.next_block = 0

    def _layout_batch(self):
        doc = self.anchor.document()
        moving = self.anim.state() == QtCore.QAbstractAnimation.Running
        batch = 24 if moving else 96
        self.next_block = min(self.next_block + batch, doc.blockCount() - 1)
        doc.documentLayout().blockBoundingRect(doc.findBlockByNumber(self.next_block))
        if self.next_block >= self.anchor.blockNumber() + 64 or self.next_block == doc.blockCount() - 1:
            self.reflow.stop()
            if not moving:
                self.finish()

    def _settle(self):
        if not self.reflow.isActive():
            self.finish()

    def _restore_position(self):
        self.reflow.stop()
        if self.anchor is None:
            return
        view = self.parentWidget().log_view
        bar = view.verticalScrollBar()
        offset = view.cursorRect(self.anchor).top() - self.anchor_y
        target = bar.value() + offset
        # 分批布局的 documentSizeChanged 通知可能晚于当前帧。
        if self.at_bottom or self.next_block == view.document().blockCount() - 1:
            bottom = round(view.document().size().height()) - view.viewport().height()
            target = bottom if self.at_bottom else min(target, bottom)
        if bar.maximum() < target:
            bar.setMaximum(target)
        bar.setValue(target)
        self.anchor = None
        self.fragment = None

    def _preview(self, shot, area):
        """只排当前屏的富文本，余下的真实文档在过渡期间按批追到阅读位置。"""
        view = self.parentWidget().log_view
        offset = self.anchor.positionInBlock()
        preview = QtGui.QTextDocument()
        preview.setDefaultFont(view.document().defaultFont())
        preview.setDefaultTextOption(view.document().defaultTextOption())
        preview.setDocumentMargin(0)
        preview.setTextWidth(area.width())
        QtGui.QTextCursor(preview).insertFragment(self.fragment)
        QtGui.QTextCursor(preview).setBlockFormat(self.first_format)
        # QTextDocumentFragment 不包含布局层的语法高亮，过渡快照只重算可见片段。
        colors = DataHighlighter(preview, self.parentWidget()._theme())
        colors.rehighlight()
        layout = preview.documentLayout()
        block = preview.findBlockByNumber(self.preview_row)
        y = layout.blockBoundingRect(block).top() - self.anchor_y
        line = block.layout().lineForTextPosition(offset)
        if line.isValid():
            y += line.y()
        bottom = max(0, round(preview.size().height()) - area.height())
        y = bottom if self.at_bottom else min(round(y), bottom)
        painter = QtGui.QPainter(shot)
        painter.setClipRect(area)
        painter.fillRect(area, QtGui.QColor(self.parentWidget().colors["log"]))
        painter.translate(area.left(), area.top() - y)
        preview.drawContents(painter)
        painter.end()

    def capture(self):
        dialog = self.parentWidget()

        def origin(widget):
            return widget.mapTo(dialog, QtCore.QPoint()) - self.pos()

        top = origin(dialog.log_view).y()
        self.bar_gap = top - origin(dialog.zoom_btn).y() + 4
        self.controls = self.width() - origin(dialog.issues_btn).x() + 6
        self.margins = dialog.right_panel.layout().contentsMargins()
        viewport = dialog.log_view.viewport()
        area = QtCore.QRect(origin(viewport), viewport.size())
        if dialog.list_widget.wallpaper:
            # 只移动前景。直接 grab 对话框会把壁纸也截进来，缩放时墙纸随侧栏横移。
            dpr = dialog.devicePixelRatioF()
            shot = QtGui.QPixmap(self.size() * dpr)
            shot.setDevicePixelRatio(dpr)
            shot.fill(QtCore.Qt.transparent)
            for child in (dialog.list_widget, dialog.right_panel):
                if child.isVisible():
                    child.render(shot, origin(child), QtGui.QRegion(), QtWidgets.QWidget.DrawChildren)
        else:
            shot = dialog.grab(self.geometry())
        if self.anchor is not None:
            self._preview(shot, area)
        if dialog._zoomed:
            self.large = shot
            self.large_area = area
            self.large_top = top
        else:
            self.normal = shot
            self.normal_area = area
            self.normal_top = top
            self.inset = dialog.right_host.x() - self.x()

    def _scroll_targets(self):
        # 还原时快照还盖着左栏和概览。只监听滚动控件，放大按钮仍可中途反向。
        dialog = self.parentWidget()
        for view in (dialog.list_widget, dialog.detail, dialog.log_view):
            yield view
            yield view.viewport()
            yield view.verticalScrollBar()

    def play(self, scale):
        dialog = self.parentWidget()
        start = self.fraction if self.isVisible() else float(not dialog._zoomed)
        end = float(dialog._zoomed)
        self.anim.stop()
        self.anim.setDuration(round(210 * scale * abs(end - start)))
        self.anim.setStartValue(start)
        self.anim.setEndValue(end)
        self.fraction = start
        dialog.log_view.document().documentLayout().installEventFilter(self)
        for target in self._scroll_targets():
            target.installEventFilter(self)
        self.show()
        self.raise_()
        self.anim.start()
        if self.anchor is not None:
            self.reflow.start(0)

    def _step(self, value):
        self.fraction = value
        self.update()

    def eventFilter(self, watched, event):
        if isinstance(watched, QtWidgets.QWidget):
            if event.type() in (QtCore.QEvent.Wheel, QtCore.QEvent.MouseButtonPress,
                                QtCore.QEvent.KeyPress, QtCore.QEvent.TouchBegin):
                self.finish()
            return False
        # QTextDocument 改宽后用重复定时器分批排版。首屏已截取，剩余批次等快照撤下后继续。
        return event.type() == QtCore.QEvent.Timer and self.isVisible()

    def finish(self, resume=True):
        self.anim.stop()
        if self.normal is not None:
            self.parentWidget().log_view.document().documentLayout().removeEventFilter(self)
            for target in self._scroll_targets():
                target.removeEventFilter(self)
        self._restore_position()
        self.hide()
        self.normal = self.large = None
        surface = self.parentWidget().list_widget.surface
        if surface is not None and surface.suspended:
            surface.resume()
        if resume:
            self.parentWidget()._resume_log()

    def draw_content(self, p):
        t = self.fraction
        x = round(self.inset * (1 - t))
        y = round((self.normal_top - self.large_top) * (1 - t))
        dialog = self.parentWidget()
        colors = dialog.colors
        width, height = self.width(), self.height()
        top = self.large_top + y
        bar = top - self.bar_gap
        popup_backdrop.paint_under(self, p, colors["bg"])
        p.setClipRect(0, 0, x, height)
        p.drawPixmap(x - self.inset, 0, self.normal)
        p.setClipRect(self.rect())
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setBrush(QtGui.QColor(colors["panel"]))
        p.setPen(QtGui.QColor(colors["edge"]))
        radius = dialog.right_panel.RADIUS
        p.drawRoundedRect(QtCore.QRectF(x + .5, .5, width - x - 1, height - 1), radius, radius)
        # 概览与精简标题分阶段淡入淡出，工具栏始终贴在日志上方。
        fade = abs(2 * t - 1)
        source = self.normal if t < .5 else self.large
        dx = x - self.inset if t < .5 else x
        dy = top - (self.normal_top if t < .5 else self.large_top)
        header_height = bar if t < .5 else self.large_top - self.bar_gap
        p.setClipRect(x, 0, width - x, header_height)
        p.setOpacity(fade)
        p.drawPixmap(dx, 0, source)
        p.setOpacity(1.0)
        p.setClipRect(x, bar, width - self.controls - x, top - bar)
        p.drawPixmap(x, y, self.large)
        p.setClipRect(width - self.controls, bar, self.controls, top - bar)
        p.drawPixmap(0, dy, source)
        p.setClipRect(self.rect())
        p.setBrush(QtGui.QColor(colors["log"]))
        log = QtCore.QRect(x, top, width - x, height - top)
        log.adjust(self.margins.left(), 0, -self.margins.right(), -self.margins.bottom())
        p.drawRoundedRect(QtCore.QRectF(log).adjusted(.5, .5, -.5, -.5), 9, 9)
        # 日志文字保持原字号和不透明度。按行替换重排前后的内容，避免两份文字重叠。
        large = self.large_area.translated(x, y)
        large.setRight(self.large_area.right())
        large.setBottom(self.large_area.bottom())
        normal = self.normal_area.translated(x - self.inset, top - self.normal_top)
        boundary = normal.top() + round((1 - t) * normal.height())
        normal.setBottom(boundary - 1)
        large.setTop(boundary)
        p.setClipRect(normal)
        p.drawPixmap(x - self.inset, top - self.normal_top, self.normal)
        p.setClipRect(large)
        p.drawPixmap(x, y, self.large)


class _SlideHost(QtWidgets.QWidget):
    """右栏的裁剪容器:面板整块横移时超出的部分被裁掉(Tk 是把详情画在 Canvas 里)。

    切档案时详情滑入，放大与还原则由覆盖两栏的 _ZoomTransition 处理。
    高刷屏优化：
      · 补间走 FrameAnim（按屏幕刷新率排帧，240Hz 约 4ms 一帧；原来 QPropertyAnimation 固定 16ms 只有 9 帧）；
      · 滑动期间先给 right_panel 拍一张位图快照并只挪快照，真正的 _child 保持在 (0, 0) 原位不动、
        避免 240Hz 下每帧让几千行的 QTextEdit 重算布局与重绘导致卡顿掉帧，动画结束后收起快照。
    """

    SLIDE_PX = 30.0
    SLIDE_MS = 160

    def __init__(self, child, parent=None, *, background="#2e2e2e"):
        super().__init__(parent)
        self._background = background
        self._child = child
        child.setParent(self)
        self._dx = 0.0
        self._sliding = False
        self._on_done_cb = None
        self._snap = _SlideSnapshot(self)
        self._input = TransitionInput(self._snap, self._finish_slide)
        self._anim = FrameAnim(self, smooth_long_frames=True)
        self._anim.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        self._anim.finished.connect(self._finish_slide)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._sliding:
            self._anim.stop()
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
            # DrawWindowBackground 会强制用调色板填满圆角外沿。
            self._child.render(pix, QtCore.QPoint(), QtGui.QRegion(), QtWidgets.QWidget.DrawChildren)
            return None if pix.isNull() else pix
        except Exception:
            return None

    def slide_in(self, direction=1, duration=None, on_done=None):
        """从 direction*30px 滑回原位(+1 从右、-1 从左),OutCubic 同 Tk 的 `_滑内容`。"""
        self._anim.stop()
        self._finish_slide(run_cb=False)
        self._on_done_cb = on_done
        scale = fx.anim_scale()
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
            self._snap.setGeometry(0, 0, self.width(), self.height())
            self._snap.set_snapshot(pix, self._background, start_dx)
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
        self._anim.stop()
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

    window:Qt 主窗口，负责回填和日志。回滚目标始终来自所选档案。
    """

    def __init__(self, window):
        super().__init__(window)
        # 主窗口每次打开都创建新对话框，关闭后释放档案、日志文档和卡片缓存。
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        self._main_window = window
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
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(14)
        self.colors = _palette(self._theme())
        head = QtWidgets.QHBoxLayout()
        head.setSpacing(12)
        self.head_icon = _HistoryIcon(self.colors)
        head.addWidget(self.head_icon)
        caption = QtWidgets.QVBoxLayout()
        caption.setSpacing(3)
        self.title_label = QtWidgets.QLabel(tr("迁移历史"))
        self.title_label.setObjectName("histTitle")
        caption.addWidget(self.title_label)
        self.header = DataLabel(theme=self._theme())
        self.header.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        caption.addWidget(self.header)
        head.addLayout(caption, 1)
        self.search = QtWidgets.QLineEdit()
        self.search.setObjectName("histSearch")
        self.search.setFixedSize(256, 36)
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(tr("搜索时间、路径或结果"))
        self.search.setAccessibleName(self.search.placeholderText())
        self.search.textChanged.connect(self._filter_records)
        self.search_shortcut = QtGui.QShortcut(QtGui.QKeySequence.Find, self)
        self.search_shortcut.activated.connect(self.search.setFocus)
        head.addWidget(self.search)
        root.addLayout(head)
        split = QtWidgets.QHBoxLayout()
        split.setSpacing(9)
        root.addLayout(split, 1)

        self.card_delegate = HistoryCardDelegate(self._theme, self)
        self.list_widget = ArchiveListWidget()
        self.list_widget.setItemDelegate(self.card_delegate)
        self.list_widget.setFixedWidth(322)
        self.list_widget.setSpacing(0)
        self.list_widget.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.list_widget.setStyleSheet(self._list_qss())
        self.list_widget.currentRowChanged.connect(self._on_select)
        split.addWidget(self.list_widget)
        self.list_widget.enable_card_surface()

        # 右:上面是概览(标题 / 源 / 目标 / 统计 / 耗时 / 失败),下面是按级别上色的完整日志
        self.right_panel = _RoundPanel()
        right = QtWidgets.QVBoxLayout(self.right_panel)
        right.setContentsMargins(18, 15, 18, 16)
        right.setSpacing(9)
        # 切档案时仅右栏滑入。
        self.right_host = _SlideHost(self.right_panel, background=self.colors["bg"])
        self._zoom_transition = _ZoomTransition(self)
        split.addWidget(self.right_host, 1)
        self.detail = SmoothTextEdit()
        self.detail.setReadOnly(True)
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
        self.log_count = DataLabel(theme=self._theme())
        log_bar.addWidget(self.log_count)
        log_bar.addStretch(1)
        self.issues_btn = QtWidgets.QPushButton(tr("只看警告和错误"))
        self.issues_btn.setObjectName("histIssues")
        self.issues_btn.setCheckable(True)
        self.issues_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.issues_btn.clicked.connect(self._filter_log)
        log_bar.addWidget(self.issues_btn)
        self.zoom_btn = IconButton(tr("⤢  放大"))
        self.zoom_btn.setObjectName("histZoom")
        # Tk 是无底色的平面标签:没有选中态,只切文字;放大与否自己记(别用 checkable)
        self._zoomed = False
        self.zoom_btn.setCheckable(False)
        self.zoom_btn.setCursor(QtCore.Qt.PointingHandCursor)
        self.zoom_btn.clicked.connect(self._toggle_zoom)
        log_bar.addWidget(self.zoom_btn)
        log_bar.setSpacing(8)
        right.addLayout(log_bar)
        # 日志框与主界面同一个 LogEdit(像素平滑滚动,同 Tk 的 _SmoothText);
        # 双击定位是主界面独占的功能,这里不传 on_double_click 就什么都不做。
        from ui.qt_main.window import LogEdit
        self.log_view = LogEdit()
        self._log_timer = QtCore.QTimer(self)
        self._log_timer.setSingleShot(True)
        # 零延时单次调度，每批后交回事件循环，避免 Windows 低精度计时多等一帧。
        self._log_timer.setInterval(0)
        self._log_timer.timeout.connect(self._append_log_batch)
        self._log_offset = 0
        self.log_view.setReadOnly(True)
        # 只读视图不要撤销栈:几千行的日志每行一次 insertText,记撤销要另存一份文档
        self.log_view.setUndoRedoEnabled(False)
        self.log_view.setLineWrapMode(QtWidgets.QTextEdit.WidgetWidth)
        self._log_colors = DataHighlighter(self.log_view.document(), self._theme())
        self.log_view.setObjectName("histLog")
        mono = self.log_view.font()
        mono.setFamily("Consolas")
        mono.setPointSizeF(9.0)                    # Tk: font=("Consolas", 9)
        self.log_view.setFont(mono)
        right.addWidget(self.log_view, 1)

        btn_row = QtWidgets.QHBoxLayout()
        btn_row.setSpacing(9)

        def action(label, slot, name, kind="neutral"):
            text = tr(label)
            button = IconButton(text) if split_icon(text)[0] else QtWidgets.QPushButton(text)
            button.setObjectName(name)
            button.setProperty("kind", kind)
            button.setCursor(QtCore.Qt.PointingHandCursor)
            button.clicked.connect(slot)
            btn_row.addWidget(button)
            return button

        self.delete_btn = action("删除这份档案", self._delete_current, "histDelete", "danger")
        self.clear_btn = action("清空全部", self._clear_all, "histClear", "danger")
        btn_row.addWidget(Scenery("archive", self._theme()), 1)
        self.rollback_btn = action("↩ 回滚到迁移前", self._do_rollback, "histRollback", "danger")
        self.close_btn = action("关闭窗口", self.reject, "histClose")
        self.apply_btn = action("应用到主界面", self._apply_current, "histApply")
        self.apply_btn.setToolTip(tr("把这份档案里的路径、存档名和三个清单回填到主界面（不会开始迁移）"))
        root.addLayout(btn_row)
        for button in self.findChildren(QtWidgets.QPushButton):
            button.setAutoDefault(False)
        self.setObjectName("historyDialog")
        self._apply_hist_styles()

        self._refresh()

    def _apply_hist_styles(self):
        c = self.colors
        self.setStyleSheet("""
            QDialog#historyDialog {background:%(bg)s;}
            QLabel {background:transparent; border:none; color:%(soft)s; font-size:9pt;}
            QLabel#histTitle {color:%(ink)s; font-size:16pt; font-weight:bold;}
            QLineEdit#histSearch {background:%(panel)s; border:1px solid %(edge)s;
                border-radius:10px; padding:0 12px; color:%(ink)s; font-size:10pt;}
            QLineEdit#histSearch:focus {border-color:%(accent)s;}
            QTextEdit#histOverview {background:%(panel)s; color:%(ink)s; border:none;
                padding:0; font:9pt 'Microsoft YaHei';}
            QTextEdit#histLog {background:%(log)s; color:%(ink)s; border:1px solid %(edge)s;
                border-radius:9px; padding:9px 11px; font:10pt Consolas;}
            QTextEdit QScrollBar:vertical {background:transparent; width:8px; border:none;}
            QTextEdit QScrollBar::handle:vertical {background:%(rail)s; border-radius:4px; min-height:22px;}
            QTextEdit QScrollBar::handle:vertical:hover {background:%(soft)s;}
            QTextEdit QScrollBar::add-line:vertical, QTextEdit QScrollBar::sub-line:vertical
                {height:0; border:none; background:transparent;}
            QTextEdit QScrollBar::add-page:vertical, QTextEdit QScrollBar::sub-page:vertical
                {background:transparent;}
            QPushButton#histClose, QPushButton#histDelete, QPushButton#histClear,
            QPushButton#histApply, QPushButton#histRollback, QPushButton#histIssues, QPushButton#histZoom {
                background:%(panel)s; color:%(ink)s; border:1px solid %(edge)s;
                border-radius:8px; padding:0 15px; min-height:32px; font:10pt 'Microsoft YaHei';}
            QPushButton#histDelete, QPushButton#histClear, QPushButton#histRollback,
            QPushButton#histApply, QPushButton#histClose {
                color:white; border-color:transparent; font-weight:bold;}
            QPushButton#histDelete, QPushButton#histClear {
                background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #e53935,stop:1 #b71c1c); padding:0 8px;}
            QPushButton#histRollback {
                background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #e53935,stop:1 #ff7043);}
            QPushButton#histApply {
                background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #1e88e5,stop:1 #42a5f5);}
            QPushButton#histClose {
                background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #00bcd4,stop:1 #3f51b5);}
            QPushButton#histIssues, QPushButton#histZoom {
                font-size:9pt; padding:0 10px; min-height:26px; border-radius:7px;}
            QPushButton#histZoom {color:%(accent)s;}
            QPushButton#histZoom:hover, QPushButton#histIssues:hover
                {background:%(hover)s; border-color:%(rail)s;}
            QPushButton#histClose:hover, QPushButton#histRollback:hover, QPushButton#histApply:hover,
            QPushButton#histClear:hover, QPushButton#histDelete:hover {border-color:white;}
            QPushButton#histIssues:checked {background:%(tint)s; border-color:%(accent)s; color:%(accent)s;}
            QPushButton#histRollback:disabled, QPushButton#histApply:disabled,
            QPushButton#histClear:disabled, QPushButton#histDelete:disabled, QPushButton#histIssues:disabled
                {color:%(soft)s; background:%(bg)s; border-color:%(edge)s;}
        """ % c)
        self.log_title.setStyleSheet("font-size:11pt;font-weight:bold;color:%s;" % c["ink"])
        self.log_view.document().setDocumentMargin(0)
        self.detail.document().setDocumentMargin(0)
        self.detail.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.detail.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        self.right_panel.set_theme(self._theme())
        self.detail.document().documentLayout().documentSizeChanged.connect(self._fit_overview)
        self._fit_overview()

    def _fit_overview(self):
        """保留日志阅读空间。窄窗下的超长路径可以滚动、选择和复制。"""
        need = int(self.detail.document().size().height()) + 4
        self.detail.setFixedHeight(min(max(92, need), max(174, self.height() - 310)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "detail"):
            if self._zoom_transition.isVisible():
                self._zoom_transition.finish()
            self._fit_overview()

    def _popup_background_changed(self):
        view = self.list_widget
        active = self._popup_bg.has_image()
        if view.wallpaper != active:
            view.wallpaper = active
            view.setStyleSheet(self._list_qss())
            view.viewport().setAutoFillBackground(not active)
            if view.surface is not None:
                view.surface.wallpaper_changed()
            view.viewport().update()

    def _list_qss(self):
        return """
            QListWidget {background:%(bg)s; border:none; outline:none; padding:0;}
            QListWidget::item {background:transparent; border:none;}
            QListWidget QScrollBar:vertical {background:transparent; width:5px; margin:0;}
            QListWidget QScrollBar::handle:vertical {background:%(rail)s; border-radius:2px; min-height:18px;}
            QListWidget QScrollBar::add-line, QListWidget QScrollBar::sub-line
                {height:0; border:none; background:transparent;}
            QListWidget QScrollBar::add-page, QListWidget QScrollBar::sub-page {background:transparent;}
        """ % (dict(self.colors, bg="transparent") if self.list_widget.wallpaper else self.colors)

    def _refresh(self, keep_row=0):
        try:
            self._all_records = history_store.list_records()
        except Exception:
            self._all_records = []
        self._filter_records(self.search.text(), keep_row)

    def _filter_records(self, text, keep_row=None):
        query = text.strip().casefold()
        previous = self._current() if keep_row is None else None

        def matches(record):
            values = [str(record.get(key) or "") for key in ("time", "source", "target", "world", "result")]
            values.append(tr("模拟运行") if record.get("mode") == "dry" else tr("实际迁移"))
            values.append(tr(str(record.get("result") or "")))
            if record.get("rolled_back"):
                values.append(tr("已回滚"))
            return any(query in value.casefold() for value in values)

        self.records = [r for r in self._all_records if matches(r)] if query else self._all_records
        if keep_row is None:
            keep_row = self.records.index(previous) if previous in self.records else 0

        # 先停掉滚轮缓动：否则 clear() 把 value 归零之后，还在跑的那段动画
        # 会把旧目标值重新 setValue 回去，用户点「删除」后列表自己跳回刚才的位置。
        self.list_widget._sw_cancel()
        self.list_widget.blockSignals(True)
        self.list_widget.clear()
        self.card_delegate.set_records(self.records)
        for rec in self.records:
            item = QtWidgets.QListWidgetItem(str(rec.get("time") or "?"))
            item.setData(QtCore.Qt.AccessibleDescriptionRole, self._record_hint(rec))
            item.setToolTip(item.data(QtCore.Qt.AccessibleDescriptionRole))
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
            if self.records[row] is previous:
                self._set_buttons_for(previous)
            else:
                self._on_select(row)
        else:
            self._on_select(-1)

    @staticmethod
    def _record_hint(rec):
        from core.history_view import stat_rows
        totals = "   ·   ".join(f"{tr(key)} {count}" for key, count, _, _ in stat_rows(rec))
        mode = tr("模拟运行") if rec.get("mode") == "dry" else tr("实际迁移")
        return "\n".join((mode + "   ·   " + tr(str(rec.get("result") or "—")),
                          str(rec.get("source") or "—"), str(rec.get("target") or "—"), totals))

    def _update_header(self):
        """头部一行:共 N 份档案 · 最多保存 M 份(可在设置里调整) · 档案目录。同 Tk 版。"""
        try:
            limit = history_store.get_limit()
            where = history_store._root()
        except Exception:
            limit, where = "?", ""
        self.header.setText(trp("共 {0} 份档案　·　最多保存 {1} 份（可在设置里调整）　·　{2}",
                                len(self._all_records), limit, where))
        if self.search.text().strip():
            self.header.setText(trp("匹配 {0} / {1} 份档案", len(self.records), len(self._all_records)))
        self.header.setToolTip(str(where))

    def _current(self):
        row = self.list_widget.currentRow()
        if 0 <= row < len(self.records):
            return self.records[row]
        return None

    _LOG_FIRST_CHUNK = 40
    _LOG_BATCH = 96

    def _on_select(self, row):
        self._zoom_transition.finish(resume=False)
        self._log_timer.stop()
        self.detail._sw_cancel()
        rec = self.records[row] if 0 <= row < len(self.records) else None
        # 只排版最终状态，避免清空旧文档、插入表格和日志时反复触发滚动条和高度变化。
        overview = self.detail.document()
        log = self.log_view.document()
        overview.setLayoutEnabled(False)
        log.setLayoutEnabled(False)
        try:
            self.detail.setHtml(self._detail_html(rec))
            self._show_log(rec)
        finally:
            overview.setLayoutEnabled(True)
            log.setLayoutEnabled(True)
        self.detail.verticalScrollBar().setValue(0)
        self.log_view.verticalScrollBar().setValue(0)
        if self._zoomed:
            self.zoom_head.setText(self._head_html(rec) if rec else self._empty_title())
        self._fit_overview()
        self._set_buttons_for(rec)
        if self.isVisible():
            self.right_host.slide_in(+1, on_done=self._resume_log)

    # ---------- 日志(按级别上色) ----------
    def _theme(self):
        return getattr(self._main_window, "theme", None) or {}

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
        """新档案在列表中已有 log_lines，只有旧版文本日志需要补读。"""
        from core.history_view import log_lines
        self.log_view._sw_cancel()
        self.log_view.clear()
        self._log_offset = 0
        self.issues_btn.setChecked(False)
        self.issues_btn.setEnabled(False)
        self._log_lines = self._issues = []
        if not rec:
            self.log_count.setText("")
            return
        full = rec
        if not isinstance(rec.get("log_lines"), list) or not rec["log_lines"]:
            try:
                full = history_store.load_record(str(rec.get("id") or ""))
            except Exception:
                full = None
        lines, count = log_lines(full or rec)
        if not lines:
            lines, count = [("INFO", tr("（这份档案没有日志）"))], 1
        self._log_lines = lines
        self._line_count = count
        self._issues = [line for line in lines if line[0] in ("WARNING", "ERROR")]
        self.issues_btn.setEnabled(bool(self._issues))
        self.log_count.setText(trp("{0} 行", count))

        # 切档只布局首屏。动画最后一帧也不做排版，留到后续事件循环分批追加。
        visible_rows = self.log_view.height() // max(1, self.log_view.fontMetrics().height()) + 2
        limit = max(self._LOG_FIRST_CHUNK, visible_rows) if self.isVisible() else len(lines)
        self._log_offset = min(len(lines), limit)
        self._fill_log(lines[:self._log_offset], self._theme(), self._level_colors())

    def _resume_log(self):
        if self.isVisible() and self._log_offset < len(self._log_lines):
            self._log_timer.start()

    def _append_log_batch(self):
        # 单次定时器只读取当前档案，切档、筛选和隐藏都会停表。
        if not self.isVisible() or self._log_offset >= len(self._log_lines):
            return
        start = self._log_offset
        self._log_offset = min(start + self._LOG_BATCH, len(self._log_lines))
        bar = self.log_view.verticalScrollBar()
        keep_pos = bar.value()
        self._fill_log(self._log_lines[start:self._log_offset], self._theme(),
                       self._level_colors(), append=True)
        bar.setValue(keep_pos)
        self._resume_log()

    def _filter_log(self, checked):
        self._zoom_transition.finish(resume=False)
        self._log_timer.stop()
        self.right_host._anim.stop()
        self.right_host._finish_slide(run_cb=False)
        self.log_view._sw_cancel()
        self.log_view.clear()
        lines = self._issues if checked else self._log_lines
        self._log_offset = len(self._log_lines)
        self.log_count.setText(trp("{0} 行", len(lines) if checked else self._line_count))
        self._fill_log(lines, self._theme(), self._level_colors())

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
            h = QtGui.QFontMetrics(self.log_view.font()).lineSpacing() + int(round(tk(5)))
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
            # 初次显示时 Qt 会自动滚到插入光标，单独重置滚动条会被覆盖。
            # 切档时视图已经可见，避免为定位光标再次排版整篇长日志。
            if not self.log_view.isVisible():
                cursor.setPosition(0)
                self.log_view.setTextCursor(cursor)
            self.log_view.verticalScrollBar().setValue(0)

    def _toggle_zoom(self, _checked=False):
        """一次切换布局，在两个稳定尺寸之间播放过渡。"""
        on = not self._zoomed
        self._log_timer.stop()
        self.log_view._sw_cancel()
        self.detail._sw_cancel()
        self.right_host._anim.stop()
        self.right_host._finish_slide(run_cb=False)
        zoom = self._zoom_transition
        scale = fx.anim_scale() if self.isVisible() else 0
        reverse = zoom.isVisible()
        if scale > 0 and not reverse:
            # 原生 Quick 子窗不在 QWidget.grab 中，动画期间两张快照都由原委托绘制。
            if self.list_widget.surface is not None:
                self.list_widget.surface.suspend()
            self.layout().activate()
            bounds = self.right_host.geometry()
            if on:
                bounds = bounds.united(self.list_widget.geometry())
            zoom.setGeometry(bounds)
            zoom.capture()
        if scale > 0:
            zoom.prepare()
        self._zoomed = on
        self.list_widget.setVisible(not on)
        self.detail.setVisible(not on)
        if on:
            rec = self._current()
            self.zoom_head.setText(self._head_html(rec) if rec else "")
        self.zoom_head.setVisible(bool(on))
        self.zoom_btn.setText(tr("⤡  还原") if on else tr("⤢  放大"))
        self.layout().activate()
        self.right_panel.layout().activate()
        if scale > 0:
            if not reverse:
                zoom.capture()
            zoom.play(scale)
        else:
            zoom.finish()

    def hideEvent(self, event):
        self._zoom_transition.finish(resume=False)
        self._log_timer.stop()
        self.right_host._anim.stop()
        self.right_host._finish_slide(run_cb=False)
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        # 打开窗口时详情也从右边滑进来(Tk 打开时同样走一次 `_滑内容(+1)`)
        if not getattr(self, "_did_initial_slide", False):
            self._did_initial_slide = True
            self.right_host.slide_in(+1)
        else:
            self._resume_log()
    # ---------- 详情 ----------
    def _empty_title(self):
        return tr("没有匹配的档案") if self._all_records else tr("没有档案")

    def _detail_html(self, rec):
        """可选择、可复制的路径与四列统计，按可用宽度排版。"""
        import html
        from core.history_view import stat_rows, failed_count
        t, c = self._theme(), self.colors
        muted, ink = c["soft"], c["ink"]
        num = data_ink(t, "number")
        warn = t.get("log_warning_fg", "#e65100")
        ok = t.get("ok_fg", "#2e7d32")
        bad = t.get("fail_fg", "#c62828")

        def span(color, text, extra=""):
            return f'<span style="color:{color};{extra}">{html.escape(str(text))}</span>'

        if not rec:
            hint = (tr("换个关键词，或清除搜索以查看所有档案。") if self._all_records else
                    tr("还没有迁移记录，完成一次迁移或模拟后会显示在这里。"))
            return (span(ink, self._empty_title(), "font-size:14pt;font-weight:bold") + "<br><br>"
                    + span(muted, hint) + "<br><br>" + span(muted, tr("源目录") + "  —     "
                                                           + tr("目标目录") + "  —"))

        mode = tr("模拟运行") if rec.get("mode") == "dry" else tr("实际迁移")
        title = span(num, rec.get("time") or "?", "font-size:14pt;font-weight:bold")
        status = span(_result_color(rec, t), tr(str(rec.get("result") or "—")), "font-weight:bold")
        head = (f'<table width="100%" cellspacing="0" cellpadding="0"><tr>'
                f'<td>{title} &nbsp; {span(muted, mode)}</td>'
                f'<td align="right" valign="middle">{status}</td></tr></table>')
        paths = [(tr("源目录"), rec.get("source")), (tr("目标目录"), rec.get("target"))]
        if rec.get("rolled_back"):
            paths.append((tr("已回滚"), rec.get("rollback_time") or tr("是")))
        route = '<table width="100%" cellspacing="0" cellpadding="0" style="margin-top:9px;margin-bottom:6px">'
        for label, value in paths:
            color = num if label == tr("已回滚") else data_ink(t, "path")
            route += ('<tr><td style="padding-right:14px; padding-bottom:4px; white-space:nowrap">'
                      + span(muted, label) + '</td><td width="88%">' + span(color if value else muted, value or "—") + '</td></tr>')
        route += '</table>'

        tiles = []
        for name, success, skipped, failed in stat_rows(rec):
            info = []
            if skipped is not None:
                info.append(span(muted, tr("跳过")) + " " + span(warn if skipped else muted, skipped))
            info.append(span(muted, tr("失败")) + " " + span(bad if failed else muted, failed))
            bg = _mix(QtGui.QColor(c["tile"]), QtGui.QColor(bad), .10).name() if failed else c["tile"]
            total = span(ok if success else muted, success, "font-size:15pt;font-weight:bold")
            tiles.append(f'<td width="25%" bgcolor="{bg}">{span(ink, tr(name))}<br>'
                         + total + '<br><span style="font-size:8pt">' + " &nbsp; ".join(info) + "</span></td>")
        stats = ('<table width="100%" cellspacing="4" cellpadding="8">'
                 '<tr>' + "".join(tiles) + "</tr></table>")
        duration = rec.get("duration")
        elapsed = span(num, trp("{0} 秒", duration if duration is not None else "—"))
        nfail = failed_count(rec)
        failures = span(bad, trp("{0} 条（详见日志）", nfail)) if nfail else span(ok, tr("无"))
        tail = (span(muted, tr("耗时")) + " &nbsp;" + elapsed + " &nbsp; · &nbsp; "
                + span(muted, tr("失败")) + " &nbsp;" + failures)
        return head + route + stats + '<p style="margin-top:5px">' + tail + "</p>"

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
        return (f"<div style='font-size:13pt;color:{data_ink(t, 'number')};font-weight:bold'>%s</div>"
                "<div style='font-size:9pt;color:%s'>%s</div>"
                % (html.escape(trp("{0}　·　{1}", rec.get("time", "?"), mode)),
                   color, html.escape(tr(str(result)) if result else "—")))

    def _set_buttons_for(self, rec):
        """回滚钮只有在「这条记录有自己的备份」时才可点(早期记录没有)。"""
        busy = self._rb_thread is not None
        self.close_btn.setEnabled(not busy)
        has = bool(rec) and not busy
        self.delete_btn.setEnabled(has)
        self.apply_btn.setEnabled(has)                    # 没选中 / 回滚在跑时都不能应用
        filtered = bool(self.search.text().strip())
        self.clear_btn.setEnabled(bool(self.records) and not busy and not filtered)
        self.clear_btn.setToolTip(tr("清除搜索后可清空全部档案") if filtered else "")
        self.zoom_btn.setEnabled(bool(rec) or self._zoomed)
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
        if self._main_window._apply_record(rec, source=tr("历史里选中的那份档案")):
            self.accept()

    def _record_backup_dir(self, rec):
        """只认档案原目标的专属备份，不借用主窗口当前选择的实例。"""
        tgt = rec.get("target")
        rid = str(rec.get("id") or "")
        if (rec.get("mode") == "dry" or rec.get("_id_mismatch") or not rid
                or not isinstance(tgt, str) or not Path(tgt).is_absolute()):
            return None
        try:
            from core.migrator import get_record_backup_path, valid_record_manifest
            p = get_record_backup_path(Path(tgt), rid)
            if not p.is_dir() or p.resolve() != Path(tgt).resolve() / p.parent.name / p.name:
                return None
            return p if valid_record_manifest(p, rid) else None
        except Exception:
            return None
    # ---------- 删除 / 清空 ----------
    def _delete_current(self):
        rec = self._current()
        if not rec or self._rb_thread is not None:
            return
        if QtWidgets.QMessageBox.question(
                self, tr("删除档案"),
                trp("确定删除 {0} 这份档案吗？\n（只删记录，不影响任何游戏文件）",
                    rec.get("time", ""))) != QtWidgets.QMessageBox.Yes:
            return
        if not history_store.delete_record(str(rec.get("id") or "")):
            QtWidgets.QMessageBox.warning(self, tr("删除档案"), tr("未能删除档案，请检查文件占用和目录权限。"))
        self._refresh(keep_row=self.list_widget.currentRow())

    def _clear_all(self):
        if not self.records or self.search.text().strip() or self._rb_thread is not None:
            return
        if QtWidgets.QMessageBox.question(
                self, tr("清空"), tr("确定清空全部迁移历史?此操作不可撤销。")) \
                != QtWidgets.QMessageBox.Yes:
            return
        history_store.clear_all()
        if history_store.count():
            QtWidgets.QMessageBox.warning(self, tr("清空"), tr("部分档案未能删除，请检查文件占用和目录权限。"))
        self._refresh()

    # ---------- 回滚 ----------
    def _do_rollback(self):
        rec = self._current()
        if not rec or self._rb_thread is not None:
            return
        tgt = rec.get("target")
        backup_dir = self._record_backup_dir(rec)
        if backup_dir is None:
            QtWidgets.QMessageBox.critical(
                self, tr("回滚失败"), tr("这条迁移记录没有可用的备份,回滚不了。"))
            return

        # 这份备份里实际有哪些类别 → 让用户勾(按记住的 rollback_parts 预勾)
        parts = pick_rollback_parts(self, self._main_window, backup_dir)
        if not parts:
            return

        try:
            preview = self._preview_rollback(rec, backup_dir, parts)
        except Exception as error:
            QtWidgets.QMessageBox.critical(self, tr("回滚失败"), str(error))
            return
        if preview is None or not self._confirm_rollback(dict(rec, _preview=preview), parts):
            return

        current = history_store.load_record(rec["id"])
        if (not current or current.get("target") != tgt
                or current.get("world") != rec.get("world")
                or current.get("epoch") != rec.get("epoch")
                or self._record_backup_dir(current) != backup_dir):
            QtWidgets.QMessageBox.critical(self, tr("回滚失败"), tr("这条迁移记录没有可用的备份,回滚不了。"))
            self._refresh()
            return
        self._start_rollback_worker(tgt, str(backup_dir),
                                    str(rec.get("id") or ""), parts, preview)

    def _preview_rollback(self, rec, backup_dir, parts):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from core.restore_plan import build_restore_plan

        stop = Event()
        dialog = QtWidgets.QProgressDialog(tr("正在核对备份和目标文件…"), tr("取消"), 0, 0, self)
        dialog.setWindowTitle(tr("回滚影响预览"))
        dialog.setMinimumDuration(0)
        dialog.setAutoClose(False)
        timer = QtCore.QTimer(dialog)
        pool = ThreadPoolExecutor(max_workers=1)
        try:
            future = pool.submit(build_restore_plan, rec["target"], backup_dir, parts,
                                 rec.get("world") or "", rec["id"], stop.is_set)
            timer.timeout.connect(lambda: dialog.accept() if future.done() else None)
            timer.start(40)
            if dialog.exec() != QtWidgets.QDialog.Accepted or dialog.wasCanceled():
                return None
            return future.result()
        finally:
            stop.set()
            timer.stop()
            dialog.deleteLater()
            pool.shutdown(wait=False, cancel_futures=True)

    def _confirm_rollback(self, rec, parts):
        """回滚是破坏性的:要把话说全(还原哪次、会覆盖什么、不可撤销)。文案同 Tk 版。"""
        when = str(rec.get("time") or "")
        head = (trp("要把目标实例恢复到「{0}」这次迁移之前吗？", when) if when
                else tr("要把目标实例恢复到最近一次迁移之前吗？"))
        body = (head + "\n\n" + tr("目标实例：") + str(rec.get("target") or "—") + "\n\n"
                + tr("会用备份覆盖当前内容：mods / config / saves 以及「其它文件」清单里复制过的部分"
                     "都会还原，迁移前不存在的东西会被删掉。")
                + "\n\n" + trp("本次还原：{0}", " / ".join(sorted(parts)))
                + "\n\n" + tr("此操作不可撤销。回滚过程看主界面的执行日志。"))
        box = QtWidgets.QMessageBox(self)
        box.setIcon(QtWidgets.QMessageBox.Warning)
        box.setWindowTitle(tr("↩ 回滚到迁移前"))
        box.setTextFormat(QtCore.Qt.PlainText)
        preview = rec.get("_preview")
        if preview:
            body = "\n\n".join((head, tr("目标实例：") + str(rec["target"]),
                               trp("本次还原：{0}", " / ".join(sorted(parts))),
                               tr("所选范围将按下方预览还原。请先关闭游戏。"),
                               preview["summary"],
                               tr("此操作不可撤销。回滚过程看主界面的执行日志。")))
            box.setDetailedText(preview["text"])
        box.setText(body)
        go = box.addButton(tr("回滚"), QtWidgets.QMessageBox.AcceptRole)
        cancel = box.addButton(tr("先不滚"), QtWidgets.QMessageBox.RejectRole)
        set_button_kind(go, "danger")
        set_button_kind(cancel, "neutral")
        apply_button_styles(box, theme_for(self))
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is go

    def _start_rollback_worker(self, tgt, backup_dir, record_id, parts, preview=None):
        """起后台 QThread 跑 do_restore;日志经信号回灌主窗口日志区。"""
        self._main_window.log("=" * 40, "INFO")
        self._main_window.log(tr("🔄 开始回滚..."), "INFO")
        self._rb_worker = RollbackWorker(tgt, backup_dir, record_id, parts, preview)
        self._rb_thread = QtCore.QThread()
        self._rb_worker.moveToThread(self._rb_thread)
        self._rb_worker.log_signal.connect(self._main_window.log)
        self._rb_worker.finished_signal.connect(self._on_rollback_done)
        self._rb_thread.started.connect(self._rb_worker.run)
        self._set_buttons_for(self._current())  # busy → 全灰
        self.rollback_btn.setText(tr("回滚中..."))
        self._rb_thread.start()
        self._refresh_main_busy()

    def _refresh_main_busy(self):
        """回滚开始 / 结束时让主窗口按最新忙态重新锁定 / 解锁(主窗口的 busy_task_name 会问回滚)。"""
        fn = getattr(self._main_window, "_refresh_busy_state", None)
        if callable(fn):
            try:
                fn()
            except Exception:
                pass

    @QtCore.Slot(bool, str)
    def _on_rollback_done(self, success, record_id):
        # 收尾线程
        target = self._rb_worker.tgt_path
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
                marked = mark_rollback(Path(target), record_id or None)
            except Exception:
                marked = False
            if not marked:
                self._main_window.log(tr("文件已还原，但未能更新回滚记录。"), "WARNING")
            self._main_window.log(tr("✅ 回滚完成"), "SUCCESS")
            if hasattr(self._main_window, "toast"):
                self._main_window.toast(tr("⏪ 回滚完成"), "ok")
            QtWidgets.QMessageBox.information(
                self, tr("回滚完成"), tr("已还原到这次迁移之前。") if marked
                else tr("文件已还原，但未能更新回滚记录。"))
        else:
            self._main_window.log(tr("❌ 回滚失败,目标实例可能处于不完整状态"), "ERROR")
            if hasattr(self._main_window, "toast"):
                self._main_window.toast(tr("❌ 回滚失败,请查看日志"), "error")
            QtWidgets.QMessageBox.critical(
                self, tr("回滚失败"), tr("回滚未成功,请查看主界面日志。"))
        self._refresh(keep_row=self.list_widget.currentRow())

    def reject(self):
        # Esc 和底部关闭按钮直接调用 reject，绕过 closeEvent。
        if self._rb_thread is None:
            super().reject()

    def closeEvent(self, event):
        # 回滚进行中不许关窗(避免线程还在写文件时窗口被销毁)
        if self._rb_thread is not None:
            QtWidgets.QMessageBox.warning(
                self, tr("请稍候"), tr("回滚正在进行,完成后再关闭。"))
            event.ignore()
            return
        super().closeEvent(event)
