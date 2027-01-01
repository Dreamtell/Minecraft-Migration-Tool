"""Qt chunk tools. World reads and writes run outside the GUI thread."""

import threading
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets as W

from ui.qt_data_colors import DataLabel, ink
from utils.i18n import tr, trp
from .chunk_motion import PulseLabel, ToolDialog
from .dialog_style import theme_for
from .smooth import SmoothTableWidget

# Default upper bounds in the native units stored by Minecraft.
_METRICS = {
    "bytes": ("压缩大小（字节）", 32768),
    "InhabitedTime": ("居住时间（刻）", 72000),
    "LastUpdate": ("上次更新（刻）", 2400000),
    "DataVersion": ("数据版本", 5000),
    "block_entities": ("方块实体数", 64),
    "timestamp": ("保存时间（秒）", 2000000000),
}
_PALETTES = (("蓝 → 红", "#238afa", "#ff3838"), ("绿 → 黄", "#009879", "#ffe455"))


def _form(parent, title, accept):
    dialog = ToolDialog(parent)
    dialog._theme = getattr(parent, "_theme", None) or theme_for(parent)
    dialog.setWindowTitle(tr(title))
    dialog.setMinimumWidth(420)
    layout = W.QFormLayout(dialog)
    layout.setContentsMargins(18, 16, 18, 16)
    layout.setSpacing(10)
    buttons = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
    buttons.button(W.QDialogButtonBox.Ok).setText(tr(accept))
    buttons.button(W.QDialogButtonBox.Ok).setProperty("kind", "primary")
    buttons.button(W.QDialogButtonBox.Cancel).setText(tr("取消"))
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addRow(buttons)
    dialog.finished.connect(dialog.deleteLater)
    return dialog, layout, buttons.button(W.QDialogButtonBox.Ok)


def _label(dialog, text, kind=None):
    label = DataLabel(text, dialog, data_kind=kind)
    label.setWordWrap(True)
    return label


def _color_editor(dialog, editor, kind):
    color = ink(dialog._theme, kind)
    sheet = f"QLineEdit:enabled, QComboBox:enabled, QSpinBox:enabled {{color:{color};}}"
    if editor.styleSheet() != sheet:
        editor.setStyleSheet(sheet)


def _edit_dialog(parent, point, fields):
    dialog, form, ok = _form(parent, "编辑区块", "预览修改")
    dialog.resize(720, 520)
    form.insertRow(0, _label(dialog, trp("区块 {0} · 双击值进行修改，坐标和标识受保护。", point)))
    search = W.QLineEdit()
    search.setPlaceholderText(tr("搜索 NBT 路径"))
    form.insertRow(1, search)
    table = SmoothTableWidget(len(fields), 3)
    table.setHorizontalHeaderLabels([tr("路径"), tr("类型"), tr("值")])
    table.horizontalHeader().setStretchLastSection(True)
    table.setColumnWidth(0, 300)
    table.setColumnWidth(1, 80)
    table.verticalHeader().hide()
    # NBT 标量最多五万行。按列和已知类型分色，只生成四支画刷。
    colors = {k: QtGui.QBrush(QtGui.QColor(ink(dialog._theme, k)))
              for k in ("path", "key", "id", "number")}
    for row, (path, kind, value) in enumerate(fields):
        roles = ("path", "key", "id" if kind == "String" else "number")
        for col, text in enumerate((" / ".join(map(str, path)), kind, value)):
            item = W.QTableWidgetItem(text)
            item.setForeground(colors[roles[col]])
            if col != 2:
                item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEditable)
            table.setItem(row, col, item)
    form.insertRow(2, table)
    changes = {}
    ok.setEnabled(False)

    def changed(row, col):
        path, _, old = fields[row]
        value = table.item(row, col).text()
        if value == old:
            changes.pop(path, None)
        else:
            changes[path] = value
        ok.setEnabled(bool(changes))

    def filter_rows(text):
        table._sw_cancel()
        for row in range(len(fields)):
            table.setRowHidden(row, text.casefold() not in table.item(row, 0).text().casefold())

    search.textChanged.connect(filter_rows)
    table.cellChanged.connect(changed)
    return changes if dialog.exec() else None


class OverlayReader(QtCore.QThread):
    """Read only missing visible regions. Cancel superseded views between chunks."""

    ready = QtCore.Signal(object)
    missing = QtCore.Signal(object)

    def __init__(self, key, coords):
        super().__init__()
        self.key = key
        self.coords = coords
        self.cancel = threading.Event()

    def run(self):
        from core.mca.editor import metric_values
        dim, metric, _ = self.key
        directory = Path(dim) / "region"
        empty = []
        for coord in self.coords:
            if self.cancel.is_set():
                break
            try:
                if not (directory / ("r.%d.%d.mca" % coord)).is_file():
                    empty.append(coord)
                    continue
                data, errors = metric_values(dim, coord, metric, cancelled=self.cancel)
            except Exception:
                data, errors = {}, 1
            if not self.cancel.is_set():
                self.ready.emit((self.key, coord, data, errors))
        if empty:
            self.missing.emit((self.key, empty))


class ChunkTools:
    """Operations wired to ChunkWindow's existing menu and worker lifecycle."""

    def _build_tools(self, menu, add):
        self._metric = None
        self._palette = 0
        self._ranges = {}
        self._opacity = 65
        self._overlay_reader = None
        self._overlay_generation = 0
        self._overlay_timer = QtCore.QTimer(self)
        self._overlay_timer.setSingleShot(True)
        self._overlay_timer.setInterval(100)
        self._overlay_timer.timeout.connect(self._load_overlay)
        self.preview_map.viewChanged.connect(self._schedule_overlay)
        self.overlay_label = PulseLabel("", self.map_card)
        self.overlay_label.hide()
        self.map_card.layout().addWidget(self.overlay_label)
        add(menu, "tools_import", tr("导入区块"), self._browse_import_source, "Ctrl+Shift+I")
        add(menu, "tools_filter", tr("筛选区块"), self._filter_dialog, "Ctrl+F")
        add(menu, "tools_fields", tr("更改字段"), self._fields_dialog, "Ctrl+N")
        menu.addSeparator()
        add(menu, "tools_edit", tr("编辑区块"), self._inspect_chunk, "Ctrl+B")
        add(menu, "tools_swap", tr("交换区块"), lambda: self._preview_edit({"swap": True}), "Ctrl+M")
        menu.addSeparator()
        add(menu, "tools_overlay", tr("编辑叠加"), self._overlay_dialog, "Ctrl+H")
        add(menu, "tools_next_overlay", tr("下一个叠加"), self._next_palette, "O")
        add(menu, "tools_next_overlay_type", tr("下一个叠加类型"), self._next_metric, "N")
        add(menu, "tools_sum", tr("求和选区"), self._sum_overlay)

    def _refresh_tools(self, ready, editable, finite):
        actions = self._menu_actions
        for key in ("tools_import", "tools_filter"):
            actions[key].setEnabled(ready)
        actions["tools_fields"].setEnabled(editable and not self._selection_inverted)
        actions["tools_edit"].setEnabled(editable and finite and self._selection_count == 1)
        actions["tools_swap"].setEnabled(editable and finite and self._selection_count == 2)
        actions["tools_overlay"].setEnabled(editable)
        actions["tools_next_overlay_type"].setEnabled(editable)
        actions["tools_next_overlay"].setEnabled(editable and bool(self._metric))
        actions["tools_sum"].setEnabled(editable and bool(self._metric)
                                       and (finite or self._selection_inverted))

    def _filter_dialog(self):
        from .chunk_page import validate_expression
        dialog, form, ok = _form(self, "筛选区块", "筛选")
        entry = W.QLineEdit(self.expr_edit.text())
        _color_editor(dialog, entry, "key")
        entry.setPlaceholderText("InhabitedTime > 30m")
        form.insertRow(0, entry)
        form.insertRow(1, _label(dialog, self.expr_hint.toolTip()))
        error = _label(dialog, "", "bad")
        form.insertRow(2, error)

        def check():
            try:
                validate_expression(entry.text())
                error.clear()
                ok.setEnabled(bool(entry.text().strip()))
            except Exception as exc:
                error.setText(str(exc))
                ok.setEnabled(False)

        entry.textChanged.connect(check)
        check()
        entry.setFocus()
        if dialog.exec() and entry.text().strip():
            self.expr_edit.setText(entry.text().strip())
            self.start_scan()

    def _fields_dialog(self):
        from core.mca.editor import FIELDS
        dialog, form, ok = _form(self, "更改字段", "预览修改")
        field = W.QComboBox()
        field.addItems(list(FIELDS))
        _color_editor(dialog, field, "key")
        value = W.QLineEdit()
        scope = W.QComboBox()
        scope.addItem(trp("当前选区（{0} 个区块）", self._selection_count), False)
        scope.addItem(tr("整个维度（所有已生成区块）"), True)
        form.insertRow(0, tr("范围"), scope)
        form.insertRow(1, tr("字段"), field)
        form.insertRow(2, tr("新值"), value)
        hint = _label(dialog, "")
        form.insertRow(3, hint)

        def update_hint():
            value.clear()
            _color_editor(dialog, value, "id" if field.currentText() == "Status" else "number")
            if field.currentText() == "Status":
                hint.setText(tr("请使用与存档版本一致的状态名，例如 minecraft:full。"))
            elif field.currentText() in ("InhabitedTime", "LastUpdate"):
                hint.setText(tr("非负整数，单位为游戏刻。"))
            else:
                hint.setText(tr("输入 0 或 1。"))

        form.insertRow(4, _label(dialog, tr("缺少该字段的区块将跳过。写入前会备份并确认。")))

        def validate():
            ok.setEnabled(bool(value.text().strip()) and (self._has_selection() or scope.currentData()))

        field.currentIndexChanged.connect(update_hint)
        value.textChanged.connect(validate)
        scope.currentIndexChanged.connect(validate)
        update_hint()
        ok.setEnabled(False)
        if dialog.exec():
            self._preview_edit({"field": field.currentText(), "value": value.text().strip(),
                                "entire": scope.currentData()})

    def _inspect_chunk(self):
        from .chunk_page import ToolWorker
        if self._selection_count == 1 and self._has_target_map() and not self.is_busy():
            self._start_worker(ToolWorker("inspect", self._scan_dim, self._selection_obj), "inspect")

    def _preview_edit(self, request, expected=None):
        from .chunk_page import ToolWorker
        if not self._has_target_map() or self.is_busy():
            return
        if not self._has_selection() and not request.get("entire"):
            return
        self._start_worker(ToolWorker("edit_preview", self._scan_dim, self._selection_obj,
                                      request, expected), "edit_preview")

    def _tool_result(self, data, action):
        from .chunk_page import ToolWorker, _check_backup_root
        if (not self._has_target_map() or data["dim"] != self._scan_dim
                or data["selection"] is not self._selection_obj):
            return
        if action == "sum":
            text = trp("{0}合计 {1} · 已统计 {2} 个区块 · 不可读 {3}",
                       tr(_METRICS[data["metric"]][0]), data["total"], data["count"], data["errors"])
        elif action == "edit_apply":
            self._clear_map_cache()
            text = trp("已修改 {0} 个区块，备份保存在 {1}", data["changed"], data["snapshot"])
        elif not self.isVisible() or self._closing:
            return
        elif action == "inspect":
            changes = _edit_dialog(self, data["point"], data["fields"])
            if changes and self.isVisible() and data["selection"] is self._selection_obj:
                self._preview_edit({"changes": changes}, data["stamps"])
            else:
                self._set_status(tr("已取消"))
            return
        elif not data["changed"]:
            text = tr("没有需要修改的区块，请检查字段和选区。")
        else:
            backup = self.backup_edit.text().strip() if self.backup_check.isChecked() else ""
            if not backup:
                backup = W.QFileDialog.getExistingDirectory(self, tr("选择备份目录"))
            if not backup:
                self._set_status(tr("已取消"))
                return
            try:
                _check_backup_root(self.path_edit.text().strip(), backup)
                _check_backup_root(self._scan_dim, backup)
            except ValueError as exc:
                self._set_status(str(exc), "error")
                return
            request = data["request"]
            if request.get("swap"):
                a, b = self._selection_obj
                detail = trp("交换 {0} 与 {1}，包括地形、实体和兴趣点。", a, b)
            elif "field" in request:
                scope = tr("整个维度（所有已生成区块）") if request.get("entire") else tr("当前选区")
                detail = scope + " · " + request["field"] + " = " + request["value"]
            else:
                detail = trp("区块 {0} · 修改 {1} 个 NBT 字段",
                             next(iter(self._selection_obj)), len(request["changes"]))
                for path, value in list(request["changes"].items())[:8]:
                    detail += "\n" + " / ".join(map(str, path))[:90] + " = " + repr(value)[:80]
            text = "\n".join([self._scan_dim, detail,
                              trp("修改 {0} 个区块 · 涉及 {1} 个文件 · 跳过或未变 {2}",
                                  data["changed"], data["files"], data["skipped"]),
                              trp("备份：{0}", backup),
                              tr("请先退出游戏。此操作无法通过撤销选区恢复，是否写入？")])
            if self._session_lock_present():
                text = tr("检测到 session.lock，游戏可能正在运行，请先退出游戏。") + "\n" + text
            if (self._ask_plan(tr("确认修改区块"), text) and self.isVisible()
                    and self._has_target_map() and data["dim"] == self._scan_dim
                    and data["selection"] is self._selection_obj and not self.is_busy()):
                self._reset_terrain_requests()
                self._reset_overlay()
                self._start_worker(ToolWorker("edit_apply", self._scan_dim, self._selection_obj,
                                              request, data["stamps"], backup), "edit_apply")
            else:
                self._set_status(tr("已取消"))
            return
        self._set_status(text, "error" if data.get("errors") else "ok")
        self._log(text)

    def _overlay_dialog(self):
        dialog, form, ok = _form(self, "编辑叠加", "应用")
        metric = W.QComboBox()
        metric.addItem(tr("关闭叠加"), None)
        for key, (name, _) in _METRICS.items():
            metric.addItem(tr(name), key)
        palette = W.QComboBox()
        palette.addItems([tr(item[0]) for item in _PALETTES])
        palette.setCurrentIndex(self._palette)
        low, high = W.QLineEdit(), W.QLineEdit()
        opacity = W.QSpinBox()
        opacity.setRange(1, 100)
        opacity.setSuffix("%")
        opacity.setValue(self._opacity)
        _color_editor(dialog, opacity, "number")
        for i, (name, widget) in enumerate((("叠加类型", metric), ("颜色", palette),
                                            ("最小值", low), ("最大值", high),
                                            ("不透明度", opacity))):
            form.insertRow(i, tr(name), widget)
        hint = _label(dialog, tr("范围只影响着色，求和使用原始值。"))
        form.insertRow(5, hint)

        def validate():
            try:
                valid = 0 <= int(low.text()) < int(high.text()) <= 2**63 - 1
            except ValueError:
                valid = False
            for editor in (low, high):
                _color_editor(dialog, editor, "number" if valid else "bad")
            ok.setEnabled(not metric.currentData() or valid)

        def changed():
            key = metric.currentData()
            for widget in (palette, low, high, opacity):
                widget.setEnabled(bool(key))
            if key:
                a, b = self._ranges.get(key, (0, _METRICS[key][1]))
                low.setText(str(a))
                high.setText(str(b))
            validate()

        low.textChanged.connect(validate)
        high.textChanged.connect(validate)
        metric.currentIndexChanged.connect(changed)
        metric.setCurrentIndex(metric.findData(self._metric) if self._metric else 1)
        if dialog.exec():
            key = metric.currentData()
            if key:
                self._ranges[key] = int(low.text()), int(high.text())
            self._palette, self._opacity = palette.currentIndex(), opacity.value()
            self._set_metric(key)

    def _next_palette(self):
        self._palette = (self._palette + 1) % len(_PALETTES)
        self._set_metric(self._metric)

    def _next_metric(self):
        keys = [None, *_METRICS]
        self._set_metric(keys[(keys.index(self._metric) + 1) % len(keys)])

    def _set_metric(self, key):
        self._metric = key
        self._reset_overlay()
        self.overlay_label.pulse()
        self._refresh_actions()
        self.preview_map.setFocus()

    def _reset_overlay(self):
        self._overlay_generation += 1
        if self._overlay_reader:
            self._overlay_reader.cancel.set()
        self.preview_map.overlay_tiles.clear()
        self.preview_map.update()
        self._show_overlay_label()
        self._schedule_overlay()

    def _show_overlay_label(self):
        key = self._metric
        self.overlay_label.setVisible(bool(key and self._has_target_map()))
        if not key:
            return
        name, limit = _METRICS[key]
        lo, hi = self._ranges.get(key, (0, limit))
        text = f"{tr(name)}   {lo:,} → {hi:,}   ·   {tr(_PALETTES[self._palette][0])}   ·   {self._opacity}%"
        if self._hover_block:
            x, z = (v >> 4 for v in self._hover_block)
            tile = self.preview_map.overlay_tiles.get((x >> 5, z >> 5))
            index = (z & 31) * 32 + (x & 31)
            if tile and index in tile[1]:
                text += f"   ·   ({x}, {z}) = {tile[1][index]:,}"
        self.overlay_label.setText(text)

    def _schedule_overlay(self):
        if self._metric and not self._closing and not self._busy:
            self._overlay_timer.start()

    def _load_overlay(self):
        from .chunk_page import _LIVE_THREADS
        if not self._metric or not self._has_target_map() or self._closing or self._busy:
            return
        coords = self.preview_map.terrain_regions()
        tiles = self.preview_map.overlay_tiles
        visible = set(coords)
        for coord in set(tiles) - visible:
            del tiles[coord]
        if self._overlay_reader is not None:
            if not visible.issuperset(self._overlay_reader.coords):
                self._overlay_reader.cancel.set()
            return
        missing = [c for c in coords if c not in tiles]
        if not missing:
            return
        cx, cz = self.preview_map.region_at(self.preview_map.rect().center())
        missing.sort(key=lambda p: (p[0] - cx)**2 + (p[1] - cz)**2)
        key = (self._scan_dim, self._metric, self._overlay_generation)
        reader = self._overlay_reader = OverlayReader(key, missing)
        reader.ready.connect(self._overlay_ready)
        reader.missing.connect(self._overlay_missing)
        reader.finished.connect(self._overlay_finished)
        _LIVE_THREADS.add(reader)
        reader.start()

    @QtCore.Slot()
    def _overlay_finished(self):
        from .chunk_page import _LIVE_THREADS
        reader = self._overlay_reader
        reader.wait()
        _LIVE_THREADS.discard(reader)
        reader.deleteLater()
        self._overlay_reader = None
        self._schedule_overlay()

    @QtCore.Slot(object)
    def _overlay_missing(self, payload):
        key, coords = payload
        if key == (self._scan_dim, self._metric, self._overlay_generation):
            self.preview_map.overlay_tiles.update(dict.fromkeys(coords))

    @QtCore.Slot(object)
    def _overlay_ready(self, payload):
        key, coord, values, errors = payload
        if key != (self._scan_dim, self._metric, self._overlay_generation):
            return
        if errors:
            self._log(trp("叠加读取异常，区域 {0} · {1} 个错误", coord, errors), "WARN")
        pixmap = None
        if values:
            lo, hi = self._ranges.get(self._metric, (0, _METRICS[self._metric][1]))
            _, start, end = _PALETTES[self._palette]
            a, b = QtGui.QColor(start).getRgb()[:3], QtGui.QColor(end).getRgb()[:3]
            image = QtGui.QImage(32, 32, QtGui.QImage.Format_ARGB32)
            image.fill(0)
            for index, value in values.items():
                f = min(1, max(0, (value - lo) / (hi - lo)))
                rgb = [round(x + (y - x) * f) for x, y in zip(a, b)]
                image.setPixel(index % 32, index // 32, QtGui.qRgba(*rgb, round(self._opacity*2.55)))
            pixmap = QtGui.QPixmap.fromImage(image)
        self.preview_map.overlay_tiles[coord] = pixmap, values
        if values:
            self.preview_map.update(self.preview_map.region_rect(*coord).toAlignedRect())
            self._show_overlay_label()

    def _sum_overlay(self):
        from .chunk_page import ToolWorker
        if self._metric and self._has_target_map() and not self.is_busy():
            self._start_worker(ToolWorker("sum", self._scan_dim, self._selection_obj,
                                          self._metric), "sum")
