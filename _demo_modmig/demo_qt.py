# -*- coding: utf-8 -*-
"""模组跨版本迁移 · 演示（Qt 版，现代化界面）。

逻辑全部复用 demo.py：read_mod / analyse / 各状态常量。
界面：卡片式布局 + 圆角阴影 + 状态徽章 + 深浅色跟随系统。

用法：
    python demo_qt.py --scan D:\\mods --target 1.20.1 --loader forge
    python demo_qt.py --theme dark
    python demo_qt.py                     # 空窗口，手选目录
"""

import os
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
for _cand in (_HERE.parent / "_qt", _HERE.parent / "Minecraft迁移工具" / "_qt"):
    if _cand.is_dir() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))

from PySide6.QtCore import (Qt, QThread, Signal, QTimer, QPropertyAnimation,
                            QRectF, QUrl, QEasingCurve, QVariantAnimation)
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPainter
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFrame, QGraphicsDropShadowEffect,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QProgressBar,
    QPushButton, QStyledItemDelegate, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

sys.path.insert(0, str(_HERE))
import demo  # noqa: E402

TITLE = "模组跨版本迁移 · Qt 演示"
FONT_FAMILY = "Microsoft YaHei UI"

COLUMNS = ("文件", "加载器", "modid", "当前版本", "→", "目标文件", "来源", "状态")
STRETCH = {0, 5}

THEMES = {
    "light": {
        "page": "#eef1f5", "card": "#ffffff", "border": "#e3e7ec",
        "text": "#1f2328", "sub": "#6b7280", "head": "#f8fafc",
        "hover": "#f4f6f9", "sel": "#e6f0ff", "sel_text": "#1f2328",
        "accent": "#1f883d", "accent_hover": "#1a7f37",
        "accent_text": "#ffffff", "track": "#e9edf2",
        "chip": "#f1f4f8",
        "upgrade": "#1a7f37", "same": "#6b7280",
        "warn": "#b45309", "bad": "#cf222e",
    },
    "dark": {
        "page": "#0e1116", "card": "#161b22", "border": "#262d36",
        "text": "#e6edf3", "sub": "#9aa4b2", "head": "#1b2028",
        "hover": "#1d232c", "sel": "#1f3a5f", "sel_text": "#e6edf3",
        "accent": "#238636", "accent_hover": "#2ea043",
        "accent_text": "#ffffff", "track": "#212830",
        "chip": "#1b2129",
        "upgrade": "#3fb950", "same": "#9aa4b2",
        "warn": "#d29922", "bad": "#f85149",
    },
}


def build_qss(p):
    return """
    QWidget {{ color: {text}; font-family: "{font}"; font-size: 9pt; }}
    QMainWindow, #page {{ background: {page}; }}
    QFrame#card {{
        background: {card}; border: 1px solid {border};
        border-radius: 12px;
    }}
    QLabel#title {{ font-size: 15pt; font-weight: 700; }}
    QLabel#sub {{ color: {sub}; }}
    QLabel#chip {{
        background: {chip}; color: {sub}; border-radius: 9px;
        padding: 3px 10px;
    }}
    QLabel#empty {{ color: {sub}; font-size: 11pt; }}
    QLineEdit, QComboBox {{
        background: transparent; border: 1px solid {border};
        border-radius: 8px; padding: 6px 10px; min-height: 20px;
        selection-background-color: {sel}; selection-color: {sel_text};
    }}
    QLineEdit:hover, QComboBox:hover {{ border-color: {sub}; }}
    QLineEdit:focus, QComboBox:focus {{ border-color: {accent}; }}
    QComboBox::drop-down {{ border: none; width: 22px; }}
    QComboBox QAbstractItemView {{
        background: {card}; border: 1px solid {border}; outline: none;
        selection-background-color: {sel}; selection-color: {sel_text};
    }}
    QPushButton {{
        background: transparent; border: 1px solid {border};
        border-radius: 8px; padding: 7px 16px;
    }}
    QPushButton:hover {{ background: {hover}; }}
    QPushButton:pressed {{ background: {track}; }}
    QPushButton:disabled {{ color: {sub}; }}
    QPushButton#run {{
        background: {accent}; border: 1px solid {accent};
        color: {accent_text}; font-weight: 600;
    }}
    QPushButton#run:hover {{ background: {accent_hover}; border-color: {accent_hover}; }}
    QPushButton#run:disabled {{ background: {track}; border-color: {border}; color: {sub}; }}
    QTableWidget {{
        background: transparent; border: none; outline: none;
        selection-background-color: {sel}; selection-color: {sel_text};
    }}
    QTableWidget::item {{ padding: 6px 8px; border: none; }}
    QTableWidget::item:hover {{ background: {hover}; }}
    QHeaderView::section {{
        background: {head}; border: none; border-bottom: 1px solid {border};
        padding: 7px 8px; font-weight: 600; color: {sub};
    }}
    QHeaderView::section:first {{ border-top-left-radius: 10px; }}
    QHeaderView::section:last {{ border-top-right-radius: 10px; }}
    QScrollBar:vertical {{
        background: transparent; width: 10px; margin: 2px;
    }}
    QScrollBar::handle:vertical {{
        background: {border}; border-radius: 4px; min-height: 30px;
    }}
    QScrollBar::handle:vertical:hover {{ background: {sub}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
    QProgressBar {{
        background: {track}; border: none; border-radius: 4px;
        min-height: 8px; max-height: 8px;
    }}
    QProgressBar::chunk {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 {accent}, stop:1 {accent_hover});
        border-radius: 4px;
    }}
    """.format(font=FONT_FAMILY, **p)


class StatusDelegate(QStyledItemDelegate):
    """状态列画成圆角徽章。"""

    def __init__(self, colors, parent=None):
        super().__init__(parent)
        self.colors = colors

    def paint(self, painter, option, index):
        text = index.data() or ""
        color = QColor(self.colors.get(text, "#6b7280"))
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(option.rect).adjusted(6, 7, -6, -7)
        bg = QColor(color)
        bg.setAlpha(30)
        painter.setPen(Qt.NoPen)
        painter.setBrush(bg)
        painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        font = option.font
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(color)
        text_rect = rect.adjusted(6, 0, -6, 0)
        painter.drawText(text_rect,
                         Qt.AlignCenter | Qt.TextSingleLine,
                         option.fontMetrics.elidedText(text, Qt.ElideRight,
                                                       int(text_rect.width())))
        painter.restore()


class Worker(QThread):
    progress = Signal(int, int, str)
    row = Signal(dict)
    done = Signal(dict)
    failed = Signal(str)

    def __init__(self, paths, target, loader, parent=None):
        super().__init__(parent)
        self.paths = paths
        self.target = target
        self.loader = loader

    def run(self):
        try:
            stats = demo.analyse(
                self.paths, self.target, self.loader,
                on_progress=lambda d, t, s: self.progress.emit(d, t, s),
                on_row=lambda r: self.row.emit(r))
        except Exception as exc:
            self.failed.emit("%s: %s" % (type(exc).__name__, exc))
            return
        self.done.emit(stats)


class DemoWindow(QWidget):
    def __init__(self, dark=False):
        super().__init__()
        self.dark = dark
        self.pal = THEMES["dark" if dark else "light"]
        self.rows = []
        self.worker = None

        self.setWindowTitle(TITLE)
        self.resize(1140, 720)
        self.setObjectName("page")
        self.setStyleSheet(build_qss(self.pal))

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)
        root.addWidget(self._build_header())
        root.addWidget(self._build_controls())
        root.addLayout(self._build_stats())
        root.addWidget(self._build_table_card(), 1)

    # ---------------------------------------------------------------- 布局
    def _card(self):
        box = QFrame()
        box.setObjectName("card")
        shadow = QGraphicsDropShadowEffect(box)
        shadow.setBlurRadius(26)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(15, 23, 42, 26 if not self.dark else 90))
        box.setGraphicsEffect(shadow)
        return box

    def _build_header(self):
        card = self._card()
        lay = QHBoxLayout(card)
        lay.setContentsMargins(18, 14, 16, 14)
        text = QVBoxLayout()
        text.setSpacing(2)
        title = QLabel("模组跨版本迁移")
        title.setObjectName("title")
        sub = QLabel("读 mods 目录 → 认模组 → 查目标版本。演示只读：不下载、不改动任何文件。")
        sub.setObjectName("sub")
        text.addWidget(title)
        text.addWidget(sub)
        lay.addLayout(text, 1)

        self.loader_badge = QLabel("")
        self.loader_badge.setObjectName("chip")
        self.theme_btn = QPushButton()
        self.theme_btn.setObjectName("ghost")
        self.theme_btn.setCursor(Qt.PointingHandCursor)
        self.theme_btn.clicked.connect(self.toggle_theme)
        lay.addWidget(self.loader_badge)
        lay.addWidget(self.theme_btn)
        self._refresh_badges()
        return card

    def _build_controls(self):
        card = self._card()
        grid = QVBoxLayout(card)
        grid.setContentsMargins(16, 12, 16, 12)
        grid.setSpacing(10)

        line1 = QHBoxLayout()
        line1.setSpacing(8)
        line1.addWidget(QLabel("mods 目录"))
        self.scan_edit = QLineEdit()
        self.scan_edit.setPlaceholderText("选一个 mods 文件夹，例如 D:\\.minecraft\\mods")
        line1.addWidget(self.scan_edit, 1)
        browse = QPushButton("浏览…")
        self.browse_btn = browse
        browse.setCursor(Qt.PointingHandCursor)
        browse.clicked.connect(self.pick_dir)
        line1.addWidget(browse)
        grid.addLayout(line1)

        line2 = QHBoxLayout()
        line2.setSpacing(8)
        line2.addWidget(QLabel("目标版本"))
        self.target_edit = QLineEdit("1.20.1")
        self.target_edit.setFixedWidth(120)
        line2.addWidget(self.target_edit)
        line2.addSpacing(16)
        line2.addWidget(QLabel("兜底加载器"))
        self.loader_box = QComboBox()
        self.loader_box.addItems(demo.LOADERS)
        self.loader_box.setCurrentText("forge")
        self.loader_box.setFixedWidth(120)
        line2.addWidget(self.loader_box)
        line2.addStretch(1)
        self.run_btn = QPushButton("开始分析")
        self.run_btn.setObjectName("run")
        self.run_btn.setCursor(Qt.PointingHandCursor)
        self.run_btn.clicked.connect(self.start)
        line2.addWidget(self.run_btn)
        grid.addLayout(line2)
        return card

    def _build_stats(self):
        row = QHBoxLayout()
        row.setSpacing(8)
        self.chips = {}
        self.chip_labels = {}
        for key, text in (("up", "可升级"), ("same", "已最新"),
                          ("warn", "需处理"), ("bad", "未识别")):
            chip = QLabel("—  %s" % text)
            chip.setObjectName("chip")
            chip.setAlignment(Qt.AlignCenter)
            chip.setMinimumHeight(30)
            self.chips[key] = chip
            self.chip_labels[key] = text
            row.addWidget(chip)
        row.addStretch(1)
        return row

    def _build_table_card(self):
        card = self._card()
        lay = QVBoxLayout(card)
        lay.setContentsMargins(6, 6, 6, 8)
        lay.setSpacing(8)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.verticalHeader().setMinimumSectionSize(34)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideRight)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.setItemDelegateForColumn(
            len(COLUMNS) - 1, StatusDelegate(self._status_colors()))
        head = self.table.horizontalHeader()
        head.setHighlightSections(False)
        head.setFixedHeight(38)
        for i in range(len(COLUMNS)):
            if i == len(COLUMNS) - 1:
                head.setSectionResizeMode(i, QHeaderView.Fixed)
                self.table.setColumnWidth(i, 128)
                continue
            head.setSectionResizeMode(
                i, QHeaderView.Stretch if i in STRETCH else QHeaderView.Interactive)
            if i not in STRETCH:
                self.table.setColumnWidth(i, {1: 92, 2: 150, 3: 140, 4: 30,
                                              6: 96}[i])
        self.table.cellDoubleClicked.connect(self.open_row)
        lay.addWidget(self.table, 1)

        self.empty = QLabel("选好目录，点开始分析", self.table.viewport())
        self.empty.setObjectName("empty")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._place_empty()

        bar_row = QHBoxLayout()
        bar_row.setContentsMargins(10, 0, 10, 0)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        bar_row.addWidget(self.bar)
        lay.addLayout(bar_row)

        foot = QHBoxLayout()
        foot.setContentsMargins(10, 6, 10, 0)
        self.status = QLabel("选好目录，点「开始分析」。")
        self.status.setObjectName("sub")
        foot.addWidget(self.status, 1)
        copy_btn = QPushButton("复制清单")
        self.copy_btn = copy_btn
        copy_btn.setCursor(Qt.PointingHandCursor)
        copy_btn.clicked.connect(self.copy_list)
        foot.addWidget(copy_btn)
        lay.addLayout(foot)
        return card

    # ---------------------------------------------------------------- 主题
    def _status_colors(self):
        p = self.pal
        return {
            demo.STATUS_UPGRADE: p["upgrade"],
            demo.STATUS_SAME: p["same"],
            demo.STATUS_NAME: p["warn"],
            demo.STATUS_NONE: p["warn"],
            demo.STATUS_UNKNOWN: p["bad"],
            demo.STATUS_ERROR: p["bad"],
        }

    def _refresh_badges(self):
        self.loader_badge.setText("只读演示")
        self.theme_btn.setText("切换浅色" if self.dark else "切换深色")

    def _place_empty(self):
        """空状态提示跟着表格视口走，有数据时隐藏。"""
        if getattr(self, "empty", None) is None:
            return
        self.empty.setGeometry(self.table.viewport().rect())
        self.empty.setVisible(not self.rows)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_empty()

    def toggle_theme(self):
        self.dark = not self.dark
        self.pal = THEMES["dark" if self.dark else "light"]
        self.setStyleSheet(build_qss(self.pal))
        self.table.setItemDelegateForColumn(
            len(COLUMNS) - 1, StatusDelegate(self._status_colors()))
        for idx, r in enumerate(self.rows):
            for col in range(len(COLUMNS) - 1):
                item = self.table.item(idx, col)
                if item:
                    color = self.pal["sub"] if col in (1, 6) else self.pal["text"]
                    item.setForeground(QColor(color))
        self._refresh_badges()

    def _set_running(self, running):
        self.run_btn.setEnabled(not running)
        self.run_btn.setText("分析中…" if running else "开始分析")
        for widget in (self.browse_btn, self.scan_edit, self.target_edit,
                       self.loader_box, self.copy_btn):
            widget.setEnabled(not running)

    # ---------------------------------------------------------------- 动作
    def pick_dir(self):
        path = QFileDialog.getExistingDirectory(self, "选择 mods 目录", self.scan_edit.text())
        if path:
            self.scan_edit.setText(os.path.normpath(path))

    def collect_paths(self, scan):
        return sorted(os.path.join(scan, n) for n in os.listdir(scan)
                      if n.lower().endswith(".jar"))

    def start(self):
        scan = self.scan_edit.text().strip()
        if not os.path.isdir(scan):
            QMessageBox.warning(self, "目录不存在", "找不到这个文件夹：\n%s" % scan)
            return
        paths = self.collect_paths(scan)
        if not paths:
            QMessageBox.information(self, "没有 jar", "这个目录里没有 .jar 文件。")
            return
        if self.worker and self.worker.isRunning():
            return

        self.rows.clear()
        self.table.setRowCount(0)
        self._place_empty()
        anim = getattr(self, "_bar_anim", None)
        if anim is not None:
            anim.stop()
        self.bar.setValue(0)
        for key, chip in self.chips.items():
            chip.setText("—  " + self.chip_labels[key])
        self.status.setText("扫描 %d 个 jar…" % len(paths))
        self._set_running(True)

        self.worker = Worker(paths, self.target_edit.text().strip(),
                             self.loader_box.currentText(), self)
        self.worker.progress.connect(self.on_progress)
        self.worker.row.connect(self.on_row)
        self.worker.done.connect(self.on_done)
        self.worker.failed.connect(self.on_failed)
        self.worker.start()

    # ---------------------------------------------------------------- 动画
    def _bar_set(self, value):
        """进度条补间：查询是跳着报进度的，直接 setValue 会一顿一顿。"""
        anim = getattr(self, "_bar_anim", None)
        if anim is None:
            anim = QPropertyAnimation(self.bar, b"value", self)
            anim.setDuration(220)
            anim.setEasingCurve(QEasingCurve.OutCubic)
            self._bar_anim = anim
        anim.stop()
        anim.setStartValue(self.bar.value())
        anim.setEndValue(int(value))
        anim.start()

    def _chips_animate(self, values):
        """统计数字从 0 滚上去，结果出现时不是硬切。"""
        anim = QVariantAnimation(self)
        anim.setDuration(420)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)

        def on_value(k):
            for key, value in values.items():
                self.chips[key].setText("%s  %d" % (self.chip_labels[key],
                                                    round(value * k)))

        anim.valueChanged.connect(on_value)
        self._chip_anim = anim
        anim.start()

    # ---------------------------------------------------------------- 回调
    def on_progress(self, done, total, text):
        self._bar_set(int(done / total * 100) if total else 0)
        self.status.setText(text)

    def on_row(self, r):
        self.rows.append(r)
        idx = self.table.rowCount()
        self.table.insertRow(idx)
        new_name = r.get("new_name", "")
        if not new_name:
            new_name = "—"
        arrow = "→" if r.get("new_name") else ""
        values = (r.get("file", ""), r.get("loader", ""), r.get("modid", ""),
                  r.get("cur_name") or r.get("version", ""), arrow,
                  new_name, r.get("source", ""), r.get("status", ""))
        color = QColor(self.pal["text"])
        for col, text in enumerate(values):
            item = QTableWidgetItem(text)
            item.setToolTip(text)
            item.setForeground(color)
            if col == 4:
                item.setTextAlignment(Qt.AlignCenter)
            if col in (1, 6):
                item.setForeground(QColor(self.pal["sub"]))
            self.table.setItem(idx, col, item)
        self._place_empty()

    def on_done(self, stats):
        self._bar_set(100)
        self._set_running(False)
        up = stats.get(demo.STATUS_UPGRADE, 0)
        same = stats.get(demo.STATUS_SAME, 0)
        warn = stats.get(demo.STATUS_NAME, 0) + stats.get(demo.STATUS_NONE, 0)
        bad = stats.get(demo.STATUS_UNKNOWN, 0) + stats.get(demo.STATUS_ERROR, 0)
        self._chips_animate({"up": up, "same": same, "warn": warn, "bad": bad})

        by_loader = {}
        for r in self.rows:
            key = r.get("loader") or "?"
            by_loader[key] = by_loader.get(key, 0) + 1
        loaders = "  ".join("%s %d" % (k, v) for k, v in sorted(by_loader.items()))
        self.status.setText("完成，共 %d 个%s" % (sum(stats.values()),
                                               "　｜　" + loaders if loaders else ""))

    def on_failed(self, msg):
        self.bar.setValue(0)
        self._set_running(False)
        self.status.setText("出错了：%s" % msg)
        QMessageBox.critical(self, "分析失败", msg)

    # ---------------------------------------------------------------- 其它
    def open_row(self, row, _col):
        if row < 0 or row >= len(self.rows):
            return
        r = self.rows[row]
        src = r.get("source", "")
        pid = r.get("project_id", "")
        if src in ("Modrinth", "名字") and pid:
            QDesktopServices.openUrl(QUrl("https://modrinth.com/project/%s" % pid))
        elif src == "CurseForge" and pid:
            QDesktopServices.openUrl(
                QUrl("https://www.curseforge.com/projects/%s" % pid))
        else:
            self.status.setText("这一行没有可跳转的项目页。")

    def copy_list(self):
        if not self.rows:
            return
        lines = ["\t".join(COLUMNS)]
        for r in self.rows:
            lines.append("\t".join([
                r.get("file", ""), r.get("loader", ""), r.get("modid", ""),
                r.get("cur_name") or r.get("version", ""), "->",
                r.get("new_name", ""), r.get("source", ""), r.get("status", "")]))
        QApplication.clipboard().setText("\n".join(lines))
        self.status.setText("已复制 %d 行到剪贴板。" % len(self.rows))


def _arg(argv, key, default=""):
    try:
        i = argv.index(key)
    except ValueError:
        return default
    return argv[i + 1] if i + 1 < len(argv) else default


def _system_dark(app):
    try:
        return app.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except Exception:
        return False


def main(argv):
    app = QApplication([argv[0] if argv else "demo_qt"])
    app.setApplicationName(TITLE)
    app.setStyle("Fusion")
    app.setFont(QFont(FONT_FAMILY, 9))

    theme = _arg(argv, "--theme", "auto")
    dark = _system_dark(app) if theme == "auto" else (theme == "dark")

    win = DemoWindow(dark=dark)
    scan = _arg(argv, "--scan")
    target = _arg(argv, "--target")
    loader = _arg(argv, "--loader")
    if scan:
        win.scan_edit.setText(os.path.normpath(scan))
    if target:
        win.target_edit.setText(target)
    if loader:
        win.loader_box.setCurrentText(loader)

    win.setWindowOpacity(0.0)
    win.show()
    fade = QPropertyAnimation(win, b"windowOpacity", win)
    fade.setStartValue(0.0)
    fade.setEndValue(1.0)
    fade.setDuration(220)
    fade.start()
    win._fade = fade                                  # 防止被 GC

    if scan:
        QTimer.singleShot(400, win.start)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
