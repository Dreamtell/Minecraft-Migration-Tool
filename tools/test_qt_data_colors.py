"""数据配色只作用于展示层。覆盖转义、选区、换肤和语义优先级。"""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import test_qt_update_fixes as base
from PySide6 import QtCore, QtGui, QtWidgets
from ui.qt_data_colors import DataHighlighter, DataLabel, colored_html, ink, qt_ranges


def setUpModule():
    base.setUpModule()


class ColorTests(unittest.TestCase):
    def test_label_escapes_markup_keeps_raw_text_and_changes_theme(self):
        text = '📁  D:/mods/a.jar\n<img src="x"> & 42 MB'
        label = DataLabel(text, theme=base.LIGHT_THEME)
        label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        label.setSelection(0, len(text.encode("utf-16-le")) // 2)
        for theme in (base.LIGHT_THEME, base.DARK_THEME):
            label.set_theme(theme)
            html = QtWidgets.QLabel.text(label)
            self.assertNotIn("<img", html)
            self.assertIn("&lt;", html)
            self.assertIn(ink(theme, "path"), html)
            self.assertIn(ink(theme, "number"), html)
            self.assertEqual(label.text(), text)
            self.assertEqual(label.selectedText().replace("\u2028", "\n"), text)
        label.clear()
        label.set_theme(base.LIGHT_THEME)
        self.assertEqual(QtWidgets.QLabel.text(label), "")

    def test_user_data_that_looks_like_a_translation_key_is_preserved(self):
        with patch("utils.i18n._激活", True):
            for kind in ("path", "id"):
                label = DataLabel("设置", data_kind=kind)
                self.assertEqual(label.text(), "设置")

    def test_brand_retains_its_foreground_and_only_counts_are_colored(self):
        theme = base.LIGHT_THEME
        html = colored_html("CurseForge 12", theme, only=("number",))
        self.assertIn(ink(theme, "number"), html)
        self.assertNotIn(ink(theme, "id"), html)
        self.assertEqual(colored_html("Modrinth", theme, only=("number",)), "Modrinth")

    def test_highlighter_preserves_state_selection_and_offsets_after_emoji(self):
        text = "📦 a.jar · 32 MB"
        self.assertEqual(list(qt_ranges(text)), [(3, 5, "path"), (11, 5, "number")])
        edit = QtWidgets.QTextEdit()
        edit.setPlainText(text)
        block = edit.document().begin()
        block.setUserState(3)
        edit.selectAll()
        highlight = DataHighlighter(edit.document(), base.LIGHT_THEME)
        highlight.rehighlight()
        for theme in (base.LIGHT_THEME, base.DARK_THEME):
            highlight.set_theme(theme)
            self.assertEqual(block.userState(), 3)
            self.assertEqual(edit.textCursor().selectedText(), text)
            self.assertEqual(edit.toPlainText(), text)
            self.assertEqual([(r.start, r.length, r.format.foreground().color().name())
                              for r in block.layout().formats()],
                             [(3, 5, ink(theme, "path")), (11, 5, ink(theme, "number"))])

    def test_diff_status_and_unknown_placeholders(self):
        from ui.qt_big_view import _file_kind
        for status, kind in (("新增", "good"), ("更新", "warn"), ("降级", "bad"),
                             ("✅ 存在", "good"), ("❌ 缺失", "bad"), ("未知", None)):
            self.assertEqual(_file_kind(SimpleNamespace(status=status), "status"), kind)
        for placeholder in ("未知", "Unknown", "?", "…", "—", "", None):
            self.assertIsNone(_file_kind(SimpleNamespace(version=placeholder), "version"))
        self.assertEqual(_file_kind(SimpleNamespace(size=0), "size"), "number")

    def test_search_version_status_does_not_override_solid_rows(self):
        from ui.qt_big_view import SearchModel
        model = SearchModel(base.DARK_THEME)
        result = {"latest_version": "1.20.1", "source": "modrinth"}
        model.rows = [result]

        def color(column):
            return model.data(model.index(0, column), QtCore.Qt.ForegroundRole)

        self.assertEqual(color(1).name(), "#ffffff")
        self.assertEqual(color(4).name(), ink(model.theme, "id"))
        result["latest_version"] = "…"
        self.assertIsNone(color(4))
        result["ver_status"] = "no_match"
        self.assertEqual(color(4).name(), ink(model.theme, "warn"))
        result["ver_status"] = "error"
        self.assertEqual(color(4).name(), ink(model.theme, "bad"))
        result["is_match"] = True
        self.assertEqual(color(4).name(), "#ffffff")


if __name__ == "__main__":
    unittest.main()
