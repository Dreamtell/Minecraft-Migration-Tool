"""数据配色跨窗口回归。验证显示颜色和原始文本、编辑事件可以独立变化。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["MCTOOL_LANG"] = "zh"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

from _testcfg import install_qt_autorelease, use_temp_config

CFG = use_temp_config("mctool-data-windows-")
install_qt_autorelease()

from PySide6 import QtWidgets as W
from ui.qt_data_colors import DataLabel, ink
from ui.qt_main import chunk_tools, crash_page, folder_picker, messages, migration, precheck, toast
from utils.theme import DARK_THEME, LIGHT_THEME

APP = W.QApplication.instance() or W.QApplication([])


def colors(layout):
    return {span.format.foreground().color().name() for span in layout.formats()}


class ExtraDataColorTests(unittest.TestCase):
    def setUp(self):
        self.host = W.QWidget()
        self.host.theme = DARK_THEME
        self.addCleanup(self.host.deleteLater)

    def test_progress_and_confirmation_preserve_plain_text(self):
        dialog = migration.ProgressDialog(self.host, 12, 1024, DARK_THEME)
        filename = "mods/测试 & 目录/<b>file.jar"
        dialog.update_progress(3, filename, 64, "32 MB")
        self.assertEqual(dialog.file_label.text(), filename)
        self.assertIn("&lt;b&gt;", W.QLabel.text(dialog.file_label))
        self.assertIn(ink(DARK_THEME, "path"), W.QLabel.text(dialog.file_label))
        self.assertIn(ink(DARK_THEME, "number"), W.QLabel.text(dialog.stats_label))
        dialog.mark_done()

        def inspect(card):
            labels = {label.text(): label for label in card.findChildren(DataLabel)}
            for text, kind in (("Source", "path"), ("My World", "id"), ("影响范围", "bad")):
                self.assertIn(ink(DARK_THEME, kind), W.QLabel.text(labels[text]))
            summary = W.QLabel.text(labels[impact["summary"]])
            for kind in ("number", "good", "warn"):
                self.assertIn(ink(DARK_THEME, kind), summary)
            labels["My World"].setSelection(0, 8)
            self.assertEqual(labels["My World"].selectedText(), "My World")
            details = card.findChild(W.QTextEdit)
            self.assertEqual(details.toPlainText(), filename)
            layout = details.document().firstBlock().layout()
            self.assertIn(ink(DARK_THEME, "path"), colors(layout))

        impact = dict(text=filename, summary="新增 4 · 覆盖 1 · 移走 0 · 跳过 3 · 冲突 1",
                      counts=dict(conflict=1))
        with mock.patch.object(precheck._Card, "exec", inspect):
            precheck.ask_migrate_confirm(self.host, DARK_THEME,
                                         dict(src="Source", world="My World", impact=impact))

    def test_progress_rethemes_while_running_and_on_next_file(self):
        dialog = migration.ProgressDialog(self.host, 12, 1024, DARK_THEME)
        dialog.show()
        dialog.update_progress(3, "mods/first.jar", 64, "32 MB")
        self.assertFalse(dialog.close())
        for theme, night in ((LIGHT_THEME, False), (DARK_THEME, True)):
            progress = dialog.bar.value()
            dialog.set_theme(theme)
            self.assertEqual(dialog.bar.value(), progress)
            self.assertTrue(dialog.hint_label.isVisible())
            self.assertIn(theme["fail_fg"], dialog.hint_label.styleSheet())
            self.assertEqual(dialog.scene.night, night)
            self.assertIn(ink(theme, "path"), W.QLabel.text(dialog.file_label))
            for label in (dialog.step_label, dialog.stats_label):
                self.assertIn(ink(theme, "number"), W.QLabel.text(label))
            dialog.update_progress(4, "mods/next.jar", 128, "48 MB")
            self.assertIn(ink(theme, "path"), W.QLabel.text(dialog.file_label))
            self.assertIn(ink(theme, "number"), W.QLabel.text(dialog.stats_label))
        dialog.mark_done()
        self.assertTrue(dialog.close())

    def test_folder_rows_keep_plain_relative_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "config" / "options").mkdir(parents=True)
            dialog = folder_picker.FolderPickerDialog(self.host, folder)
            item = dialog.tree.topLevelItem(0)
            item.setExpanded(True)
            child = item.child(0)
            self.assertEqual(child.text(1), "config/options")
            self.assertEqual(child.foreground(1).color().name(), ink(DARK_THEME, "path"))
            self.assertIn(ink(DARK_THEME, "number"), W.QLabel.text(dialog.count_label))

    def test_nbt_colors_preserve_typed_values_and_editing(self):
        def inspect(dialog):
            table = dialog.findChild(W.QTableWidget)
            for row, col, kind in ((0, 0, "path"), (0, 1, "key"), (0, 2, "number"), (1, 2, "id")):
                self.assertEqual(table.item(row, col).foreground().color().name(), ink(DARK_THEME, kind))
            table.item(0, 2).setText("17")
            return W.QDialog.Accepted

        fields = [(("Light",), "Long", "3"), (("Status",), "String", "minecraft:full")]
        with mock.patch.object(chunk_tools.ToolDialog, "exec", inspect):
            changes = chunk_tools._edit_dialog(self.host, (2, -4), fields)
        self.assertEqual(changes, {("Light",): "17"})

    def test_invalid_overlay_range_warns_then_recovers(self):
        self.host._metric, self.host._ranges = None, {}
        self.host._palette, self.host._opacity = 0, 65

        def inspect(dialog):
            low = dialog.layout().itemAt(2, W.QFormLayout.FieldRole).widget()
            ok = dialog.findChild(W.QDialogButtonBox).button(W.QDialogButtonBox.Ok)
            for value, kind in (("-1", "bad"), ("0", "number")):
                low.setText(value)
                self.assertIn(ink(DARK_THEME, kind), low.styleSheet())
                self.assertEqual(ok.isEnabled(), kind == "number")

        with mock.patch.object(chunk_tools.ToolDialog, "exec", inspect):
            chunk_tools.ChunkTools._overlay_dialog(self.host)

    def test_crash_report_colors_preserve_evidence_and_emphasis(self):
        body = ("<strong>Current memory arguments:</strong> 64 MB\n"
                "<strong style='color: red;'>critical.jar</strong> "
                "<code>foo.&lt;init&gt;</code> <a href='log.txt'>source.log</a>")
        item = dict(title="Test", logs=["latest.log"], message=body)
        card = crash_page.FindingCard(item, DARK_THEME, self.host)
        for theme in (DARK_THEME, LIGHT_THEME):
            card.set_theme(theme)
            html = card.body_label.text()
            self.assertIn(ink(theme, "key"), html)
            self.assertIn(ink(theme, "number"), html)
            self.assertIn(ink(theme, "path"), W.QLabel.text(card.logs_label))
            self.assertIn("<a href='log.txt'>source.log</a>", html)
            self.assertIn(crash_page.card_colors(theme)["fail"] + ";'>critical.jar", html)
            self.assertEqual(crash_page.strip_html(html), crash_page.strip_html(body))
        self.assertEqual(item["message"], body)

    def test_crash_detail_metadata_follows_theme_and_source(self):
        win = crash_page.CrashWindow(self.host, DARK_THEME)
        win._prepare_detail()
        detail = win.detail
        payload = dict(
            selection=dict(sources=[dict(name="latest.log"), dict(name="debug.log")]),
            excerpts=[dict(rows=[(1, "sample")]), dict(rows=[(8, "trace"), (9, "detail")])],
            findings=[dict(title="Single", evidence=[dict(source=0)]),
                      dict(title="Multiple", evidence=[dict(source=0), dict(source=1)])])
        detail.display(payload, 0)
        for theme in (DARK_THEME, LIGHT_THEME):
            if theme is LIGHT_THEME:
                win.set_theme(theme)
            self.assertEqual(detail.filename.text(), "latest.log")
            self.assertEqual(detail.counter.text(), "1 / 2")
            self.assertIn(ink(theme, "path"), detail.filename.styleSheet())
            self.assertIn(ink(theme, "number"), detail.counter.styleSheet())
            self.assertIn(ink(theme, "number"), colors(detail.status._colored_line(detail.status.text())))
        detail.display(payload, 1)
        detail.source.setCurrentIndex(1)
        self.assertIn(ink(LIGHT_THEME, "path"), detail.source.styleSheet())
        self.assertEqual(detail.source.currentText(), "debug.log")
        self.assertEqual(detail.counter.text(), "2 / 2")
        self.assertEqual(detail.status.text(), "2 行")
        self.assertEqual(detail.code.toPlainText(), "trace\ndetail")

    def test_message_layout_cache_and_utf16(self):
        text = "📦 example.jar  27 MB"
        dock = SimpleNamespace(_rows=[dict(text=text, identity=1)], _expanded=None, theme=DARK_THEME)
        view = W.QListWidget(self.host)
        view.addItem(text)
        index = view.model().index(0, 0)
        delegate = messages._MessageDelegate(view, dock)
        layout, _, _ = delegate._body(index, 320)
        self.assertIs(delegate._body(index, 320)[0], layout)
        self.assertEqual(layout.formats()[0].start, 3)
        self.assertIn(ink(DARK_THEME, "path"), colors(layout))
        dock.theme = LIGHT_THEME
        delegate.clear_cache()
        self.assertIn(ink(LIGHT_THEME, "number"), colors(delegate._body(index, 320)[0]))

    def test_toast_theme_keeps_timer_and_elided_path(self):
        host = toast.ToastHost(self.host, LIGHT_THEME)
        text = "📦 " + "file" * 40 + ".jar"
        card = host.show(text, key="test")
        card.elapsed = 620
        self.assertTrue(card._text_layout.text().endswith("…"))
        self.assertIn(ink(LIGHT_THEME, "path"), colors(card._text_layout))
        host.set_theme(DARK_THEME)
        self.assertEqual(card.elapsed, 620)
        self.assertEqual(card.text, text)
        self.assertIn(ink(DARK_THEME, "path"), colors(card._text_layout))
        self.assertIs(host.show("File\n8 MB", key="test"), card)
        self.assertEqual(card._text_layout.text(), "File 8 MB")
        self.assertIn(ink(DARK_THEME, "number"), colors(card._text_layout))


if __name__ == "__main__":
    unittest.main()
