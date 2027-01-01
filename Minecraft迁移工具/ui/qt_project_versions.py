"""Modrinth 版本列表，按列对齐兼容信息，保留原生表格的选择和键盘导航。"""
from html import escape

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W

from core import mod_search as api
from ui.qt_big_view import FilterList, _SolidListView, _combo_qss
from ui.qt_data_colors import DataLabel, ink
from ui.qt_mod_style import FilterCombo
from utils.i18n import tr
from utils.netmeter import format_bytes

Qt = C.Qt
_VERSION, _GAME, _LOADER, _DOWNLOADS, _LOG = range(5)


def loader_names(values):
    names = {"neoforge": "NeoForge", "liteloader": "LiteLoader"}
    return ", ".join(names.get(x, x.capitalize()) for x in values or [])


def channel_name(kind):
    return {"release": tr("正式版"), "beta": tr("测试版"), "alpha": tr("预览版")}.get(kind, "")


def channel_color(theme, kind):
    return ink(theme, {"release": "good", "alpha": "warn"}.get(kind, "path"))


def primary_file(version):
    """多文件但未标主文件时，不猜测应当下载哪一个。"""
    files = [f for f in version.get("files") or [] if isinstance(f, dict)]
    if len(files) == 1:
        return files[0]
    marked = [f for f in files if f.get("primary")]
    return marked[0] if len(marked) == 1 else {}


def download_link(version):
    url = primary_file(version).get("url")
    if isinstance(url, str) and url.startswith("https://cdn.modrinth.com/data/") and not any(
            ch.isspace() for ch in url):
        return url
    return ""


def _tint(color, alpha):
    result = G.QColor(color)
    result.setAlpha(alpha)
    return result


class VersionFilters(W.QWidget):
    changed = C.Signal()

    def __init__(self, initial):
        super().__init__()
        layout = W.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(7)
        self.game = FilterCombo()
        self.loader = FilterCombo()
        for combo, title, label in ((self.game, "Minecraft", tr("不限版本")),
                                    (self.loader, tr("加载器"), tr("不限加载器"))):
            combo.setAccessibleName(title)
            combo.setToolTip(title)
            combo.setCursor(Qt.PointingHandCursor)
            combo.setView(FilterList())
            combo.setMaxVisibleItems(12)
            combo.setFixedHeight(30)
            combo.setFixedWidth(max(124, combo.fontMetrics().horizontalAdvance(label) + 44))
            combo.addItem(label, "")
            layout.addWidget(combo)
        self.populate({}, initial)
        self.game.currentIndexChanged.connect(self.changed)
        self.loader.currentIndexChanged.connect(self.changed)

    def populate(self, project, selection):
        # 搜索结果比项目元数据先到。补齐可选项时保留用户刚选的条件。
        games = list(reversed(project.get("game_versions") or []))
        loaders = project.get("loaders") or []
        for combo, current, values in ((self.game, selection[0], games),
                                       (self.loader, selection[1], loaders)):
            with C.QSignalBlocker(combo):
                options = [x for x in values if isinstance(x, str) and x]
                if current and current not in options:
                    options.insert(0, current)
                # 继承的搜索条件也回到项目元数据中的原有顺序。
                label = combo.itemText(0)
                combo.clear()
                combo.addItem(label, "")
                for value in dict.fromkeys(options):
                    combo.addItem(value if combo is self.game else loader_names([value]), value)
                combo.setCurrentIndex(max(0, combo.findData(current)))
                combo.setEnabled(combo.count() > 1)
                combo.view().setMinimumWidth(min(320, max(combo.width(), combo.view().sizeHintForColumn(0) + 30)))

    def values(self):
        return self.game.currentData() or "", self.loader.currentData() or ""

    def set_theme(self, theme):
        color = ink(theme, "id")
        for combo in (self.game, self.loader):
            combo.setStyleSheet(_combo_qss(theme) + f"""
                QComboBox:enabled, QComboBox QAbstractItemView {{color:{color}}}
                QComboBox QAbstractItemView {{selection-color:{color}}}
                QComboBox::down-arrow {{image:none}}
                QComboBox QAbstractItemView::item {{padding:5px 8px}}
            """)


class _VersionDelegate(W.QStyledItemDelegate):
    def paint(self, painter, option, index):
        table = self.parent()
        selected = bool(option.state & W.QStyle.State_Selected)
        row = index.row()
        hovered = not selected and table.hover_row == row
        width = table.viewport().width()
        height = option.rect.height()
        scale = painter.device().devicePixelRatioF()
        # 非整数缩放下，即使视口有实底，Qt 滚动也可能重画所有可见单元格。
        # 每行只保留当前状态的一张图，整页最多十张，换列宽或换肤即作废。
        key = (width, height, scale, option.font.key(), selected, hovered)
        cached = table._tiles.get(row)
        if cached is None or cached[0] != key:
            tile = G.QPixmap(C.QSize(width, height) * scale)
            tile.setDevicePixelRatio(scale)
            tile.fill(G.QColor(table.theme["entry_bg"]))
            with G.QPainter(tile) as p:
                p.setFont(option.font)
                self._draw_row(p, row, width, height, selected, hovered)
            table._tiles[row] = (key, tile)
        else:
            tile = cached[1]
        painter.save()
        painter.setClipRect(option.rect, Qt.IntersectClip)
        if scale != 1:
            painter.setRenderHint(G.QPainter.SmoothPixmapTransform)
        painter.drawPixmap(0, option.rect.y(), tile)
        painter.restore()

    def _draw_row(self, painter, index, width, height, selected, hovered):
        table = self.parent()
        th = table.theme
        painter.setRenderHint(G.QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        row = C.QRectF(2, 2, width - 4, height - 4)
        if selected or hovered:
            painter.setBrush(_tint(th["card_sel_bg"], 255 if selected else 125))
            painter.drawRoundedRect(row, 10, 10)
            if selected:
                painter.setBrush(G.QColor(th["card_sel_bar"]))
                painter.drawRoundedRect(row.left() + 1, row.top() + 10, 3, row.height() - 20, 1.5, 1.5)
        elif index + 1 < table.rowCount():
            painter.fillRect(16, height - 1, width - 32, 1, _tint(th["fg"], 18))
        for col in range(table.columnCount()):
            if not table.isColumnHidden(col):
                rect = C.QRect(table.columnViewportPosition(col), 0, table.columnWidth(col), height)
                self._cell(painter, rect, table.model().index(index, col), th, selected, hovered)

    def _cell(self, painter, rect, index, th, selected, hovered):
        col = index.column()
        text = index.data()
        if col == _VERSION:
            self._version(painter, rect, index, th)
        elif col == _LOG:
            accent = G.QColor(th.get("data_fg", th["card_sel_fg"]))
            active = hovered or selected
            painter.setPen(accent if active else G.QColor(th["muted_fg"]))
            painter.drawText(rect.adjusted(0, 0, -14, 0), Qt.AlignCenter, text)
            x, y = rect.center().x() + painter.fontMetrics().horizontalAdvance(text) / 2 + 1, rect.center().y()
            painter.setPen(G.QPen(accent if active else G.QColor(th["muted_fg"]), 1.6,
                                  Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawPolyline([C.QPointF(x, y - 4), C.QPointF(x + 4, y), C.QPointF(x, y + 4)])
        else:
            fm = painter.fontMetrics()
            if col in (_GAME, _LOADER) and fm.horizontalAdvance(text) > rect.width() - 16:
                values = text.split(", ")
                if len(values) > 1:
                    text = f"{values[0]}  +{len(values) - 1}"
            kind = "number" if col == _DOWNLOADS else "id"
            painter.setPen(G.QColor(th["muted_fg"] if text == "—" else ink(th, kind)))
            painter.drawText(rect, Qt.AlignCenter, fm.elidedText(text, Qt.ElideRight, rect.width() - 10))

    @staticmethod
    def _version(painter, rect, index, th):
        kind, meta = index.data(Qt.UserRole)
        channel = channel_name(kind)
        color = G.QColor(channel_color(th, kind))
        mid = rect.center().y()
        left = rect.left() + 17
        # 用简洁的等距方块指代模组文件，标记配色与更新日志一致。
        if rect.width() >= 245:
            painter.setBrush(_tint(color, 25))
            painter.drawRoundedRect(left, mid - 17, 34, 34, 9, 9)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(G.QPen(color, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            x = left + 17
            outline = [C.QPointF(x + dx, mid + dy) for dx, dy in
                       ((0, -10), (9, -5), (9, 5), (0, 10), (-9, 5), (-9, -5))]
            painter.drawPolygon(outline)
            painter.drawPolyline([outline[5], C.QPointF(x, mid), outline[1]])
            painter.drawLine(C.QPointF(x, mid), outline[3])
            left += 46
        font = painter.font()
        fm = painter.fontMetrics()
        label_width = fm.horizontalAdvance(channel) + 15 if channel else 0
        height = fm.height() + 6
        font.setBold(True)
        painter.setFont(font)
        bold = painter.fontMetrics()
        available = rect.right() - left - 6
        title = bold.elidedText(index.data(), Qt.ElideMiddle, max(1, available - label_width - 9))
        painter.setPen(G.QColor(th["muted_fg"] if title == "—" else ink(th, "id")))
        painter.drawText(C.QRect(left, mid - height, available, height), Qt.AlignVCenter, title)
        font.setBold(False)
        painter.setFont(font)
        if channel:
            badge = C.QRect(left + bold.horizontalAdvance(title) + 9, mid - height, label_width, height)
            painter.setPen(Qt.NoPen)
            painter.setBrush(_tint(color, 32))
            painter.drawRoundedRect(badge, 6, 6)
            painter.setPen(color)
            painter.drawText(badge, Qt.AlignCenter, channel)
        painter.setPen(G.QColor(ink(th, "number")))
        painter.drawText(C.QRect(left, mid + 2, available, height), Qt.AlignVCenter,
                         fm.elidedText(meta, Qt.ElideRight, available))


class VersionTable(_SolidListView, W.QTableWidget):
    logRequested = C.Signal(int)

    def __init__(self, theme):
        super().__init__(0, 5)
        self.theme = theme
        self.hover_row = -1
        self._tiles = {}
        self.setItemDelegate(_VersionDelegate(self))
        self.setVerticalScrollMode(W.QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalHeaderLabels([tr("版本"), "Minecraft", tr("加载器"), tr("下载量"), ""])
        self.horizontalHeaderItem(_VERSION).setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header = self.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionsClickable(False)
        header.setSectionResizeMode(W.QHeaderView.Fixed)
        header.setSectionResizeMode(_VERSION, W.QHeaderView.Stretch)
        header.sectionResized.connect(self._tiles.clear)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(max(62, self.fontMetrics().height() * 2 + 24))
        self.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.setSelectionMode(W.QAbstractItemView.SingleSelection)
        self.setShowGrid(False)
        self.setMouseTracking(True)
        self.cellDoubleClicked.connect(self._open)
        self.cellClicked.connect(self._click)
        self.empty = DataLabel(parent=self.viewport(), theme=theme)
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setObjectName("muted")
        self.empty.setWordWrap(True)
        self.empty.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.horizontalHeader().hide()

    def wheel_px(self):
        return self.verticalHeader().defaultSectionSize() * 2

    def set_theme(self, theme):
        self.theme = theme
        self.empty.set_theme(theme)
        self._tiles.clear()
        self.viewport().update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = self.viewport().width()
        self.empty.setGeometry(self.viewport().rect().adjusted(20, 0, -20, 0))
        action = max(92, self.fontMetrics().horizontalAdvance(tr("查看日志")) + 34)
        self.setColumnWidth(_LOG, action)
        self.setColumnHidden(_DOWNLOADS, width < 555 + action)
        self.setColumnWidth(_DOWNLOADS, min(136, max(94, width // 8)))
        self.setColumnWidth(_GAME, min(218, max(108, width // 5)))
        self.setColumnWidth(_LOADER, min(186, max(110, width // 6)))

    def mouseMoveEvent(self, event):
        index = self.indexAt(event.position().toPoint())
        self._hover(index.row(), index.column())
        super().mouseMoveEvent(event)

    def _hover(self, row, col):
        if row != self.hover_row:
            old = self.hover_row
            self.hover_row = row
            for i in (old, row):
                if i >= 0:
                    self.viewport().update(0, self.rowViewportPosition(i), self.viewport().width(), self.rowHeight(i))
        self.viewport().setCursor(Qt.PointingHandCursor if col == _LOG else Qt.ArrowCursor)

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        if self.viewport().underMouse():
            pos = self.viewport().mapFromGlobal(G.QCursor.pos())
            self._hover(self.rowAt(pos.y()), self.columnAt(pos.x()))

    def leaveEvent(self, event):
        self._hover(-1, -1)
        super().leaveEvent(event)

    def _click(self, row, column):
        if column == _LOG:
            self._open(row, column)

    def _open(self, row, column):
        if 0 <= row < self.rowCount():
            self.logRequested.emit(row)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Enter, Qt.Key_Return) and self.currentRow() >= 0:
            self.logRequested.emit(self.currentRow())
            event.accept()
            return
        super().keyPressEvent(event)

    def fill(self, rows, selected):
        self._sw_cancel()
        self._hover(-1, -1)
        self._tiles.clear()
        with C.QSignalBlocker(self):
            self.setRowCount(0)
            self.setRowCount(len(rows))
            for row, version in enumerate(rows):
                file = primary_file(version)
                size = format_bytes(file["size"]) if file.get("size") else ""
                date = (version.get("date_published") or "")[:10]
                meta = "  ·  ".join(filter(None, (date, size)))
                number = version.get("version_number") or version.get("name") or "—"
                games = ", ".join(version.get("game_versions") or [])
                loaders = loader_names(version.get("loaders"))
                count = version.get("downloads")
                downloads = api.format_downloads(count) if count is not None else "—"
                kind = version.get("version_type") or ""
                info = list(dict.fromkeys(filter(None, (version.get("name"), number, channel_name(kind),
                                                       meta, file.get("filename")))))
                fields = (number, games, loaders, downloads, tr("查看日志"))
                for col, value in enumerate(fields):
                    item = W.QTableWidgetItem(value or "—")
                    tip = value
                    if col == _VERSION:
                        item.setData(Qt.UserRole, (kind, meta))
                        item.setData(Qt.AccessibleTextRole, " · ".join(info))
                        tip = "\n".join(info)
                    elif col == _DOWNLOADS and count is not None:
                        tip = str(count)
                    item.setToolTip("<p>" + escape(tip).replace("\n", "<br>") + "</p>")
                    self.setItem(row, col, item)
            if rows:
                self.selectRow(min(selected, len(rows) - 1))
            self.scrollToTop()
        self.horizontalHeader().setVisible(bool(rows))
        self.empty.setVisible(not rows)
