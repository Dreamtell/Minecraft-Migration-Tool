"""平台详情的分级配色、文本保真与换肤。使用内存数据，禁止发起网络请求。"""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))


def setUpModule():
    global app, p, ink, DARK_THEME, LIGHT_THEME
    from _testcfg import use_temp_config, install_qt_autorelease
    use_temp_config("mctool-project-colors-")
    os.environ.update(QT_QPA_PLATFORM="offscreen", MCTOOL_LANG="zh")
    from ui import qt_project as p
    from ui.qt_data_colors import ink
    from utils.theme import DARK_THEME, LIGHT_THEME
    app = p.W.QApplication.instance() or p.W.QApplication([])
    install_qt_autorelease()


class ProjectColorTests(unittest.TestCase):
    def page(self, **hit):
        self.enterContext(patch.object(p.C.QThreadPool, "globalInstance"))
        page = p.ProjectPage(dict(project_id="7152", title="Demo", **hit), ("", ""), "", LIGHT_THEME, None)
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.close)
        page.resize(970, 560)
        page.show()
        app.processEvents()
        return page

    def test_file_summary_retains_selection_and_escapes_external_text(self):
        filename = "demo <a>& 1.2.3.jar"
        page = self.page(source="curseforge", matched_filename=filename, matched_file_id=815,
                         matched_games=["1.20.1"], description="<b>demo</b>\n" * 50)
        body = page.body
        self.assertIn("<b>demo</b>", body.toPlainText())
        body.setTextCursor(body.document().find(filename))
        body.verticalScrollBar().setValue(130)
        for theme in (DARK_THEME, LIGHT_THEME):
            page.set_theme(theme)
            app.processEvents()
            self.assertEqual(body.textCursor().selectedText(), filename)
            self.assertEqual(body.verticalScrollBar().value(), 130)
            for text, role in (("项目 ID", "key"), ("7152", "id"), (filename, "path"),
                               ("815", "id"), ("1.20.1", "id")):
                fmt = body.document().find(text).charFormat()
                self.assertEqual(fmt.foreground().color().name(), ink(theme, role))
                self.assertFalse(fmt.isAnchor())

    def test_elision_preserves_filename_color_after_emoji_and_full_tooltip(self):
        text = "📦 " + "demo-" * 30 + "1.0.0.jar <b>"
        label = p.SingleLineLabel(text)
        self.addCleanup(label.deleteLater)
        label.resize(label.fontMetrics().horizontalAdvance("📦 demo-demo-demo"), 40)
        label.setAlignment(p.Qt.AlignRight | p.Qt.AlignVCenter)
        for theme in (LIGHT_THEME, DARK_THEME):
            label.set_theme(theme)
            label.grab()
            _, line, layout = label._line_cache
            self.assertNotIn(".jar", line)
            self.assertEqual(label.text(), text)
            self.assertIn(".jar &lt;b&gt;", label.toolTip())
            span, = layout.formats()
            self.assertEqual(span.start, 3)  # emoji 占两个 UTF-16 位置
            self.assertEqual(span.format.foreground().color().name(), ink(theme, "path"))
            label.grab()
            self.assertIs(layout, label._line_cache[2])

    def test_version_data_and_channel_keep_color_when_selected(self):
        page = self.page(downloads=324000, followers=12015)
        page.tabs.setCurrentIndex(1)
        rows = [dict(id=str(i), version_number=f"3.4.{i}", game_versions=["1.20.1"],
                     loaders=["neoforge"], downloads=314, version_type=channel,
                     files=[dict(filename="test 1.0.jar")])
                for i, channel in enumerate(("release", "beta", "alpha"))]
        page._received(("versions", 0, page.filters), rows)
        self.assertEqual(page.note.text(), "test 1.0.jar")
        self.assertEqual(page.stats.text(), "下载 32.4万  ·  关注 1.2万")
        self.assertEqual(page.counter.text(), "第 1 页")
        app.processEvents()
        colors = {}

        class TracePainter(p.G.QPainter):
            def drawText(self, rect, alignment, text):
                colors[text] = self.pen().color().name()

        for theme in (DARK_THEME, LIGHT_THEME):
            page.set_theme(theme)
            self.assertIn(ink(theme, "number"), p.W.QLabel.text(page.stats))
            self.assertIn(ink(theme, "number"), p.W.QLabel.text(page.counter))
            image = p.G.QImage(970, 70, p.G.QImage.Format_RGB32)
            with TracePainter(image) as painter:
                for i, role in enumerate(("good", "path", "warn")):
                    colors.clear()
                    page.versions.itemDelegate()._draw_row(painter, i, 970, 70, True, False)
                    self.assertEqual(colors["1.20.1"], ink(theme, "id"))
                    self.assertEqual(colors["NeoForge"], ink(theme, "id"))
                    self.assertEqual(colors["314"], ink(theme, "number"))
                    self.assertEqual(colors[p.channel_name(rows[i]["version_type"])], ink(theme, role))

    def test_version_failure_and_empty_list_are_distinct(self):
        page = self.page()
        page.tabs.setCurrentIndex(1)
        key = ("versions", 0, page.filters)
        page._received(key, None)
        for theme in (DARK_THEME, LIGHT_THEME):
            page.set_theme(theme)
            self.assertIn(ink(theme, "bad"), p.W.QLabel.text(page.versions.empty))
        page.retry.click()
        page._received(key, [])
        self.assertNotIn(ink(LIGHT_THEME, "bad"), p.W.QLabel.text(page.versions.empty))
        self.assertIn("没有符合", page.versions.empty.text())


if __name__ == "__main__":
    unittest.main()
