"""项目页回归，使用内存动图和可控的乱序网络响应。"""
import io
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))


def setUpModule():
    global app, project, media, C, G, QTest, fx, DARK_THEME, LIGHT_THEME
    from _testcfg import use_temp_config, install_qt_autorelease
    use_temp_config("mctool-project-")
    os.environ.update(QT_QPA_PLATFORM="offscreen", MCTOOL_LANG="zh")
    from ui import qt_project as project, qt_project_media as media
    from utils import fx
    from utils.theme import DARK_THEME, LIGHT_THEME
    from PySide6.QtTest import QTest
    C, G = project.C, project.G
    app = project.W.QApplication.instance() or project.W.QApplication([])
    install_qt_autorelease()


def animation():
    buf = io.BytesIO()
    frames = [Image.new("RGB", (96, 36), color) for color in ("red", "blue", "green")]
    frames[0].save(buf, "GIF", save_all=True, append_images=frames[1:], duration=500, loop=0)
    return media.decode_image(buf.getvalue())


def picture(color):
    image = G.QImage(80, 40, G.QImage.Format_ARGB32)
    image.fill(G.QColor(color))
    return image


def versions(n=4):
    return [dict(id=str(i), version_number=f"1.6.{i}", date_published="2025-02-12",
                 game_versions=["1.20.1"], loaders=["neoforge"], downloads=100,
                 version_type="release", changelog=f"### Changes\n\n- Update {i}")
            for i in range(n)]


URL = "https://cdn.modrinth.com/data/demo/"


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(fx.set_level, fx.current())
        fx.set_level("standard")
        self.pool = self.enterContext(patch.object(C.QThreadPool, "globalInstance")).return_value
        d = project.ProjectPage(dict(project_id="test", title="Project"), ("1.20.1", "forge"),
                                "", DARK_THEME, None)
        self.d = d
        self.addCleanup(d.deleteLater)
        self.addCleanup(d.close)
        d.resize(880, 590)
        d.show()
        app.processEvents()

    def gallery(self, count):
        self.d._received("project", dict(id="test", gallery=[dict(url=f"{URL}{i}.webp")
                                                            for i in range(count)]))
        self.d.tabs.setCurrentIndex(3)

    def test_project_faq_underlines_questions_but_not_answers_or_config(self):
        body = self.d.body
        path = ".minecraft/config/bbm/AI_Improvements.cfg"
        self.d._received("project", dict(body="### FAQ\n\n<ins>Server only?</ins>\n\nYes.\n\n"
                                              f"<ins>Where is the config?</ins>\n\n`{path}`"))
        self.assertEqual(body.toPlainText().splitlines(),
                         ["FAQ", "Server only?", "Yes.", "Where is the config?", path])
        self.d.set_theme(LIGHT_THEME)
        doc = body.document()
        for question in ("Server only?", "Where is the config?"):
            self.assertTrue(doc.find(question).charFormat().fontUnderline())
        self.assertFalse(doc.find("Yes.").charFormat().fontUnderline())
        self.assertTrue(doc.find(path).charFormat().fontFixedPitch())
        self.assertFalse(doc.find(path).charFormat().fontUnderline())

    def test_mixed_underlines_keep_styles_and_close_across_code_spans(self):
        body = self.d.body
        body.markdown('位置<INS datetime="2025-01-01">**目录** `config`</INS>在这里，'
                      '<u>查看 [Wiki](https://example.org/wiki)</u>。')
        self.assertEqual(body.toPlainText(), "位置目录 config在这里，查看 Wiki。")
        doc = body.document()
        for word in ("目录", "config", "查看"):
            self.assertTrue(doc.find(word).charFormat().fontUnderline(), word)
        self.assertEqual(doc.find("目录").charFormat().fontWeight(), G.QFont.Bold)
        self.assertTrue(doc.find("config").charFormat().fontFixedPitch())
        self.assertFalse(doc.find("在这里").charFormat().fontUnderline())
        self.assertEqual(doc.find("Wiki").charFormat().anchorHref(), "https://example.org/wiki")

    def test_changelog_html_underlines_drop_attributes_and_scripts(self):
        d = self.d
        rows = versions(1)
        rows[0]["changelog"] = ('<p><ins style="color:red">Added</ins> / <u>Changed</u></p>'
                                '<script>hidden</script><p>After</p>')
        d.tabs.setCurrentIndex(2)
        d._received(("versions", 0, d.filters), rows)
        self.assertEqual(d.log.toPlainText().splitlines(), ["Added / Changed", "After"])
        doc = d.log.document()
        for word in ("Added", "Changed"):
            self.assertTrue(doc.find(word).charFormat().fontUnderline())
        self.assertNotEqual(doc.find("Added").charFormat().foreground().color(), G.QColor("red"))
        self.assertFalse(doc.find("After").charFormat().fontUnderline())

    def test_underline_tags_in_examples_are_literal_and_unpaired_tags_do_not_spill(self):
        body = self.d.body
        sample = '<ins>demo</ins><u>text</u><img src="' + URL + 'example.png">'
        body.markdown(f'<ins>Example</ins>\n\n`{sample}`\n\n```html\n{sample}\n```\n\n'
                      f'    {sample}\n\n</ins>After<ins/>\n\n<u>Unclosed\n\nEnd')
        self.assertEqual(body.toPlainText().splitlines(),
                         ["Example", sample, sample, sample, "After", "Unclosed", "End"])
        self.assertFalse(body.urls)
        self.assertFalse(body.document().find("End").charFormat().fontUnderline())

    def test_html_heading_does_not_override_markdown_code_or_escapes(self):
        body = self.d.body
        body.markdown("<h3>FAQ</h3>\n\n<ins>Question</ins>\n\n"
                      "`<ins>literal</ins>`\n\n\\<u>escaped\\</u>\n\n"
                      "~~~html\n<ins>source</ins>\n~~~")
        self.assertEqual(body.toPlainText().splitlines(),
                         ["FAQ", "Question", "<ins>literal</ins>", "<u>escaped</u>", "<ins>source</ins>"])
        doc = body.document()
        self.assertTrue(doc.find("Question").charFormat().fontUnderline())
        self.assertTrue(doc.find("literal").charFormat().fontFixedPitch())
        self.assertFalse(doc.find("escaped").charFormat().fontUnderline())

    def test_mixed_inline_formatting_is_safe_around_headings_links_and_images(self):
        body = self.d.body
        url = URL + "badge.png"
        body.markdown(f'## FAQ\n\n<mark><ins>Press <kbd>Ctrl</kbd></ins></mark>\n\n'
                      '<strike>Old</strike> <small>New</small>\n\n'
                      f'<ins>[<img src="{url}">](https://example.org/faq)</ins>\n\n'
                      '<script><ins>hidden</ins></script>After')
        self.assertEqual(body.toPlainText().splitlines(), ["FAQ", "Press Ctrl", "Old New", "\ufffc", "After"])
        doc = body.document()
        self.assertTrue(doc.find("Ctrl").charFormat().fontFixedPitch())
        self.assertTrue(doc.find("Ctrl").charFormat().fontUnderline())
        self.assertTrue(doc.find("Old").charFormat().fontStrikeOut())
        self.assertFalse(doc.find("After").charFormat().fontUnderline())
        self.assertEqual(body.urls, (url,))
        self.assertEqual(next(body.pictures())[1].anchorHref(), "https://example.org/faq")

    def test_mixed_questions_preserve_punctuation_and_link_parameters(self):
        body = self.d.body
        url = "https://example.org/wiki?game=1&version=2"
        body.markdown(f"<h3>FAQ</h3>\r\n\r\n<ins>**Where?**</ins>\r\n\r\n[See here]({url})")
        self.assertEqual(body.toPlainText().splitlines(), ["FAQ", "Where?", "See here"])
        question = body.document().find("Where?").charFormat()
        self.assertTrue(question.fontUnderline())
        self.assertEqual(question.fontWeight(), G.QFont.Bold)
        self.assertEqual(body.document().find("See here").charFormat().anchorHref(), url)
        body.markdown("<h3>FAQ</h3>\n\n<ins>Question?</ins>\n\nAnswer.\n\n    <ins>example</ins>")
        self.assertEqual(body.toPlainText().splitlines(), ["FAQ", "Question?", "Answer.", "<ins>example</ins>"])

    def test_code_examples_with_nested_backticks_or_missing_fence_keep_source(self):
        body = self.d.body
        image = f"![example]({URL}sample.png)"
        body.markdown("## Details\n\n<ins>Example</ins>\n\n``a ` <ins>raw</ins> ` b``\n\n"
                      f"<code>{image}</code>\n\n```html\n<ins>literal</ins>\n{image}")
        self.assertEqual(body.toPlainText().splitlines(),
                         ["Details", "Example", "a ` <ins>raw</ins> ` b", image, "<ins>literal</ins>", image])
        self.assertFalse(body.urls)
        self.assertEqual([f.text() for f in body._fragments() if f.charFormat().fontUnderline()], ["Example"])

    def test_mixed_faq_strips_picture_wrappers_and_comments_but_keeps_code(self):
        body = self.d.body
        logo = URL + "logo.png"
        body.markdown("## FAQ\n\n<!-- draft `notes` ![hidden](" + URL + "draft.png) -->\n\n"
                      "<ins>What is supported?</ins>\n\n"
                      "<dl><dt>Client</dt><dd>Required</dd></dl>\n\n"
                      f'<picture><source srcset="{URL}alternate.png"><img src="{logo}"></picture>\n\n'
                      "`<!-- example -->`")
        self.assertEqual(body.toPlainText().splitlines(),
                         ["FAQ", "What is supported?", "Client", "Required", "\ufffc", "<!-- example -->"])
        self.assertEqual(body.urls, (logo,))
        self.assertTrue(body.document().find("What is supported?").charFormat().fontUnderline())
        body.markdown("## FAQ\n\n<!-- hidden -->\n\nAnswer")
        self.assertEqual(body.toPlainText().splitlines(), ["FAQ", "Answer"])

    def test_mixed_indented_table_keeps_rows_and_links_without_source(self):
        body = self.d.body
        url = "https://example.org/forge?game=mc&region=en&copy=yes"
        body.markdown("## Versions\n\n<table>\n  <thead>\n    <tr>\n"
                      "      <th>Game</th>\n      <th>Loader</th>\n    </tr>\n  </thead>\n"
                      "  <tbody>\n    <tr>\n      <td><ins>1.20.1</ins></td>\n"
                      f'      <td><a href="{url}">Forge</a></td>\n    </tr>\n  </tbody>\n</table>\nEnd')
        self.assertEqual(body.toPlainText().splitlines(), ["Versions", "Game · Loader", "1.20.1 · Forge", "End"])
        self.assertEqual(body.document().find("Forge").charFormat().anchorHref(), url)
        self.assertTrue(body.document().find("1.20.1").charFormat().fontUnderline())
        self.assertFalse(body.document().find("End").charFormat().fontUnderline())

    def test_query_names_are_not_html_entities_and_entities_are_not_markdown_syntax(self):
        body = self.d.body
        url = "https://example.org/wiki?game=mc&region=zh&copy=1&notebook=2"
        body.markdown(f"<ins>[Wiki]({url})</ins>\n\n&gt; 1.20 &amp; &lt; 1.21\n\n<code>&lt;key&gt;</code>")
        self.assertEqual(body.toPlainText().splitlines(), ["Wiki", "> 1.20 & < 1.21", "<key>"])
        self.assertEqual(body.document().find("Wiki").charFormat().anchorHref(), url)
        body.markdown(f'<p><a href="{url}&amp;loader=forge">Wiki</a> &amp; &#x4E2D;&#25991;</p>')
        self.assertEqual(body.toPlainText(), "Wiki & 中文")
        self.assertEqual(body.document().find("Wiki").charFormat().anchorHref(), url + "&loader=forge")

    def test_animated_article_scroll_pause_and_cleanup(self):
        d = self.d
        url = URL + "a.gif"
        d._received("project", dict(body=f"![demo]({url})\n\n" + "paragraph\n\n" * 60))
        gif = animation()
        self.assertIsInstance(gif, media.AnimatedImage)
        d._received(("body", url), gif)
        app.processEvents()
        movie = d.body.movies[url]
        self.assertEqual(movie.state(), G.QMovie.Running)
        self.assertTrue(movie.jumpToFrame(1))
        self.assertEqual(d.body.images[url].pixelColor(0, 0), G.QColor("blue"))
        bar = d.body.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.assertEqual(movie.state(), G.QMovie.Paused)
        bar.setValue(0)
        self.assertEqual(movie.state(), G.QMovie.Running)
        d.tabs.setCurrentIndex(1)
        self.assertEqual(movie.state(), G.QMovie.Paused)
        d.tabs.setCurrentIndex(0)
        self.assertEqual(movie.state(), G.QMovie.Running)
        d.close()
        self.assertEqual(movie.state(), G.QMovie.NotRunning)
        self.assertFalse(d.body.movies)

    def test_changelog_ignores_late_images_and_reuses_cache(self):
        d = self.d
        rows = versions()
        a, b = URL + "a.gif", URL + "b.png"
        rows[0]["changelog"] = f"![demo]({a})"
        rows[1]["changelog"] = f"![demo]({b})"
        d.tabs.setCurrentIndex(1)
        d._received(("versions", 0, d.filters), rows)
        self.assertNotIn(("body", a), d.pending)
        d.tabs.setCurrentIndex(2)
        self.assertIn(("body", a), d.pending)
        d.next.click()
        d._received(("body", a), animation())
        self.assertFalse(d.log.movies)
        d._received(("body", b), None)
        self.assertTrue(d.retry.isVisible())
        d.retry.click()
        self.assertIn(("body", b), d.pending)
        d._received(("body", b), picture("red"))
        self.pool.start.reset_mock()
        d.previous.click()
        self.pool.start.assert_not_called()
        self.assertEqual(list(d.log.movies), [a])
        d.next.click()
        self.assertEqual(list(d.log.images), [b])
        self.assertFalse(d.log.movies)

    def test_gallery_prefetch_and_no_refetch(self):
        d = self.d
        self.gallery(4)
        self.assertEqual(d.pending, {("photo", 0), ("photo", 1)})
        first, second = picture("red"), picture("green")
        d.next.click()
        d._received(("photo", 0), first)
        self.assertIsNone(d.photo.image)
        d._received(("photo", 1), second)
        self.assertIs(d.photo.image, second)
        self.assertIn(("photo", 2), d.pending)
        self.pool.start.reset_mock()
        d.previous.click()
        self.assertIs(d.photo.image, first)
        self.assertIs(d.photo._previous, second)
        d.photo.slide.setCurrentTime(d.photo.slide.duration())
        self.assertIsNone(d.photo._previous)
        d.next.click()
        self.pool.start.assert_not_called()
        d.next.click()
        self.assertIs(d.photo.image, second)
        d._received(("photo", 2), None)
        self.assertTrue(d.retry.isVisible())
        d.retry.click()
        self.assertIn(("photo", 2), d.pending)
        self.assertIs(d.photos[0], first)
        self.assertIs(d.photos[1], second)
        d.close()
        d._received(("photo", 2), picture("blue"))
        self.assertFalse(d.photos)

    def test_gallery_true_crossfade_and_interrupt(self):
        d = self.d
        self.gallery(2)
        photo = d.photo
        first = G.QImage(400, 135, G.QImage.Format_RGB32)
        first.fill(C.Qt.red)
        second = G.QImage(150, 240, G.QImage.Format_RGB32)
        second.fill(C.Qt.blue)
        d._received(("photo", 0), first)
        d._received(("photo", 1), second)
        d.next.click()
        photo.slide.setCurrentTime(round(photo.slide.duration() * .2063))
        before = photo.grab().toImage()
        center = before.pixelColor(before.rect().center())
        self.assertAlmostEqual(center.red(), 128, delta=4)
        self.assertAlmostEqual(center.blue(), 128, delta=4)
        self.assertLess(center.green(), 3)
        blend = photo._blend
        edge = blend.pixelColor(blend.width() // 5, blend.height() // 2)
        self.assertAlmostEqual(edge.alpha(), 128, delta=4)
        self.assertEqual(edge.red(), 255)
        d.previous.click()
        after = photo.grab().toImage()
        self.assertEqual(after.pixelColor(after.rect().center()), center)
        d.tabs.setCurrentIndex(0)
        self.assertIsNone(photo._blend)
        self.assertIsNone(photo._previous)

    def test_gallery_animation_and_memory_limits(self):
        d = self.d
        self.gallery(2)
        d._received(("photo", 0), animation())
        movie = d.photo.movie
        self.assertEqual(movie.state(), G.QMovie.Running)
        self.assertTrue(movie.jumpToFrame(1))
        self.assertEqual(d.photo.image.pixelColor(0, 0), G.QColor("blue"))
        d.tabs.setCurrentIndex(1)
        self.assertEqual(movie.state(), G.QMovie.Paused)
        d.tabs.setCurrentIndex(3)
        self.assertEqual(movie.state(), G.QMovie.Running)
        d._received(("photo", 1), picture("green"))
        d.next.click()
        self.assertEqual(movie.state(), G.QMovie.NotRunning)
        cache = media.ImageCache()
        cache.MAX_COUNT = 3
        for i in range(8):
            cache.store(i, picture("blue"), 0)
        self.assertEqual(set(cache), {0, 6, 7})
        cache.MAX_BYTES = picture("red").sizeInBytes() * 2
        cache.store(8, picture("red"), 0)
        self.assertEqual(set(cache), {0, 8})

    def test_static_and_animated_webp(self):
        if b"webp" not in [bytes(name) for name in G.QMovie.supportedFormats()]:
            self.skipTest("Qt WebP plugin unavailable")
        from PIL import features
        if not features.check("webp"):
            self.skipTest("Pillow WebP unavailable")
        buf = io.BytesIO()
        first = Image.new("RGB", (32, 32), "red")
        first.save(buf, "WEBP")
        self.assertIsInstance(media.decode_image(buf.getvalue()), G.QImage)
        buf = io.BytesIO()
        first.save(buf, "WEBP", save_all=True, append_images=[Image.new("RGB", (32, 32), "green")],
                   duration=300, loop=0, lossless=True)
        animated = media.decode_image(buf.getvalue())
        self.assertIsInstance(animated, media.AnimatedImage)
        self.gallery(1)
        self.d._received(("photo", 0), animated)
        self.assertTrue(self.d.photo.movie.jumpToFrame(1))
        self.assertEqual(self.d.photo.image.pixelColor(1, 1), G.QColor("green"))

    def test_animation_skips_hidden_pages_and_keyboard(self):
        d = self.d
        d._received("project", dict(body="Example"))
        bar = d.tabs.tabBar()
        QTest.keyClick(bar, C.Qt.Key_Right)
        self.assertEqual(d.tabs.currentIndex(), 1)
        self.assertFalse(d.entrance.isVisible())
        self.assertEqual(bar._slide.state(), C.QAbstractAnimation.Stopped)
        d.tabs.setCurrentIndex(2)
        self.assertTrue(d.entrance.isVisible())
        d.hide()
        self.assertIsNone(d.entrance.snapshot)
        self.assertEqual(d.entrance.anim.state(), C.QAbstractAnimation.Stopped)
        d.tabs.setCurrentIndex(0)
        self.assertIsNone(d.entrance.target)

    def test_opaque_transition_interrupt_and_theme(self):
        d = self.d
        d.tabs.setCurrentIndex(1)
        d._received(("versions", 0, d.filters), versions())
        d.versions.cellDoubleClicked.emit(2, 0)
        motion = d.entrance
        self.assertIs(motion.target, d.changes)
        self.assertFalse(d.versions.isVisible())
        self.assertIsNone(d.log.graphicsEffect())
        self.assertTrue(motion.testAttribute(C.Qt.WA_OpaquePaintEvent))
        motion.anim.setCurrentTime(0)
        cover = motion.grab().toImage()
        self.assertEqual(cover.pixelColor(10, 10), G.QColor(DARK_THEME["bg"]))
        self.assertNotEqual(cover.pixelColor(cover.rect().center()), G.QColor(DARK_THEME["bg"]))
        motion.anim.setCurrentTime(motion.anim.duration() // 2)
        self.assertNotEqual(cover, motion.grab().toImage())
        d.tabs.setCurrentIndex(1)
        self.assertIs(motion.target, d.versions)
        self.assertLess(motion.offset.x(), 0)
        before = d.landscape.grab().toImage()
        d.set_theme(LIGHT_THEME)
        self.assertNotEqual(before, d.landscape.grab().toImage())
        self.assertIsNone(motion.snapshot)
        d.tabs.setCurrentIndex(2)
        d.resize(790, 490)
        self.assertIsNone(motion.target)
        fx.set_level("off")
        d.tabs.setCurrentIndex(1)
        self.assertFalse(motion.isVisible())
        self.assertEqual(d.tabs.tabBar()._slide.state(), C.QAbstractAnimation.Stopped)

    def test_version_filters_reject_late_pages_and_retry_current_query(self):
        d = self.d
        f = d.version_filters
        self.assertFalse(f.isVisible())
        d.tabs.setCurrentIndex(1)
        first = self.pool.start.call_args.args[0]
        self.assertEqual(first.fetch.args, ("test", 0, "1.20.1", "forge"))
        d._received("project", dict(id="test", game_versions=["1.20.1", "1.21.1"],
                                    loaders=["fabric", "forge"]))
        self.assertTrue(f.isVisible())
        self.assertEqual(f.game.itemData(1), "1.21.1")
        self.assertEqual(f.values(), d.filters)
        self.assertEqual(self.pool.start.call_count, 2)
        d._received(first.key, versions(11))
        d.next.click()
        previous_page = self.pool.start.call_args.args[0]
        self.assertEqual(previous_page.fetch.args[1], 1)
        f.game.setCurrentIndex(f.game.findData("1.21.1"))
        previous_filter = self.pool.start.call_args.args[0]
        f.loader.setCurrentIndex(f.loader.findData("fabric"))
        current = self.pool.start.call_args.args[0]
        self.assertEqual(current.fetch.args, ("test", 0, "1.21.1", "fabric"))
        self.assertEqual(d.page, 0)
        self.assertTrue(d.versions.empty.isVisible())
        self.assertFalse(d.open_version.isVisible())
        d._received(current.key, versions(2))
        d._received(previous_page.key, versions(9))
        d._received(previous_filter.key, None)
        self.assertEqual(d.versions.rowCount(), 2)
        self.assertNotIn(1, d.pages)
        self.assertFalse(d.retry.isVisible())
        d.tabs.setCurrentIndex(2)
        self.assertTrue(f.isVisible())
        f.loader.setCurrentIndex(0)
        latest = self.pool.start.call_args.args[0]
        self.assertEqual(latest.fetch.args, ("test", 0, "1.21.1", ""))
        d._received(latest.key, None)
        self.assertTrue(d.retry.isVisible())
        d.retry.click()
        self.assertEqual(self.pool.start.call_args.args[0].key, latest.key)
        d._received(latest.key, [])
        d.tabs.setCurrentIndex(1)
        self.assertIn("没有符合", d.versions.empty.text())
        self.assertTrue(d.versions.horizontalHeader().isHidden())
        self.assertFalse(d.note.text())
        self.assertFalse(d.pending)
        d.tabs.setCurrentIndex(0)
        self.assertFalse(f.isVisible())
        self.assertEqual(d.filters, ("1.20.1", "forge"))

    def test_version_primary_file_and_log_actions(self):
        d = self.d
        t = d.versions
        rows = versions()
        url = URL + "versions/v/release.jar"
        rows[0]["files"] = [dict(filename="sources.jar", url=URL + "sources.jar"),
                            dict(filename="release.jar", primary=True, size=2048, url=url)]
        rows[1].update(version_number=rows[0]["version_number"], loaders=["fabric", "quilt"],
                       files=[dict(filename="other.jar", url=URL + "other.jar")])
        rows[2]["files"] = [dict(url=url), dict(url=URL + "other.jar")]
        rows[3]["files"] = [dict(url="https://example.org/a.jar", primary=True)]
        d.tabs.setCurrentIndex(1)
        with patch.object(d.log, "markdown", wraps=d.log.markdown) as render:
            d._received(("versions", 0, d.filters), rows)
            app.processEvents()
            self.assertEqual(d.note.text(), "release.jar")
            self.assertIn("2.0 KB", t.item(0, 0).toolTip())
            self.assertTrue(d.copy_link.isVisible())
            with patch.object(project.W.QApplication, "clipboard") as clipboard:
                d.copy_link.click()
                self.assertEqual(d.copy_link.text(), "已复制链接")
                t.setFocus()
                QTest.keyClick(t, C.Qt.Key_Down)
                self.assertEqual(d.note.text(), "other.jar")
                self.assertEqual(d.copy_link.text(), "复制下载链接")
                for row in (2, 3):
                    t.selectRow(row)
                    self.assertFalse(d.copy_link.isVisible())
                    d._copy_link()
                clipboard.return_value.setText.assert_called_once_with(url)
            render.assert_not_called()
            QTest.mouseClick(t.viewport(), C.Qt.LeftButton, pos=t.visualRect(t.model().index(1, 4)).center())
            self.assertEqual(d.tabs.currentIndex(), 2)
            self.assertEqual(d.changes.history.currentRow(), 1)
            self.assertIn("Update 1", d.log.toPlainText())
            render.assert_called_once()
            d.tabs.setCurrentIndex(1)
            QTest.keyClick(t, C.Qt.Key_Down)
            QTest.keyClick(t, C.Qt.Key_Return)
            self.assertIn("Update 2", d.log.toPlainText())

    def test_scroll_takes_over_transition_and_hidden_images_do_not_repaint_it(self):
        d = self.d
        url = URL + "badge.png"
        d._received("project", dict(id="test", body=f"![badge]({url})"))
        d.tabs.setCurrentIndex(1)
        d._received(("versions", 0, d.filters), versions(10))
        self.assertTrue(d.entrance.isVisible())
        snapshot = d.entrance.snapshot
        d._received(("body", url), picture("red"))
        self.assertIs(snapshot, d.entrance.snapshot)
        d.versions.verticalScrollBar().setValue(30)
        self.assertIsNone(d.entrance.snapshot)

    def test_cached_version_rows_theme_and_page_position(self):
        d = self.d
        t = d.versions
        d.tabs.setCurrentIndex(1)
        d._received(("versions", 0, d.filters), versions(11))
        app.processEvents()
        t.grab()
        first = t._tiles[0][1]
        t.grab()
        self.assertIs(first, t._tiles[0][1])
        d.set_theme(LIGHT_THEME)
        app.processEvents()
        t.grab()
        self.assertIsNot(first, t._tiles[0][1])
        self.assertTrue(t.viewport().autoFillBackground())
        t.selectRow(8)
        bar = t.verticalScrollBar()
        top = bar.value()
        self.assertGreater(top, 0)
        d.next.click()
        d._received(("versions", 1, d.filters), versions(3))
        d.previous.click()
        self.assertEqual(t.currentRow(), 8)
        self.assertEqual(bar.value(), top)
        d.version_filters.game.setCurrentIndex(0)
        d._received(self.pool.start.call_args.args[0].key, versions(11))
        self.assertEqual(t.currentRow(), 0)
        self.assertEqual(bar.value(), 0)

    def test_gallery_subpixel_motion_at_native_size(self):
        photo = project._Photo()
        self.addCleanup(photo.deleteLater)
        photo.resize(40, 40)
        src = G.QImage(16, 16, G.QImage.Format_RGB32)
        src.fill(C.Qt.black)
        with G.QPainter(src) as painter:
            painter.fillRect(4, 0, 8, 16, C.Qt.white)
        samples = []
        for step in range(5):
            out = G.QImage(40, 40, G.QImage.Format_RGB32)
            out.fill(C.Qt.black)
            with G.QPainter(out) as painter:
                photo._draw(painter, src, step / 4)
            samples.append(out.pixelColor(16, 14).red())
        self.assertTrue(all(a > b for a, b in zip(samples, samples[1:])), samples)

    def test_async_page_motion_only_for_current_destination(self):
        d = self.d
        d.tabs.setCurrentIndex(1)
        d._received(("versions", 0, d.filters), versions(11))
        d.next.click()
        self.assertIsNone(d.entrance.target)
        d._received(("versions", 1, ("other", "")), versions(4))
        self.assertIsNone(d.entrance.target)
        d._received(("versions", 1, d.filters), versions(11))
        self.assertIs(d.entrance.target, d.versions)
        self.assertGreater(d.entrance.offset.x(), 0)
        d.next.click()
        d.previous.click()
        self.assertLess(d.entrance.offset.x(), 0)
        current = d.entrance.snapshot
        d._received(("versions", 2, d.filters), versions(3))
        self.assertIs(d.entrance.snapshot, current)
        d.tabs.setCurrentIndex(0)
        QTest.keyClick(d.tabs, C.Qt.Key_Tab, C.Qt.ControlModifier)
        self.assertEqual(d.tabs.currentIndex(), 1)
        self.assertIsNone(d.entrance.target)

    def test_filter_popup_keeps_selection_while_scrolling(self):
        d = self.d
        d._received("project", dict(game_versions=[f"1.20.{i}" for i in range(100)]))
        d.tabs.setCurrentIndex(1)
        combo = d.version_filters.game
        selected = combo.currentIndex()
        combo.showPopup()
        self.addCleanup(combo.hidePopup)
        app.processEvents()
        view = combo.view()
        bar = view.verticalScrollBar()
        self.assertGreater(bar.maximum(), 100)
        bar.setValue(0)
        pt = C.QPointF(20, 20)
        def roll(widget):
            app.sendEvent(widget, G.QWheelEvent(pt, pt, C.QPoint(), C.QPoint(0, -120),
                          C.Qt.NoButton, C.Qt.NoModifier, C.Qt.NoScrollPhase, False))
        roll(view.viewport())
        view.tick_scroll(view._sw_last + .016)
        self.assertLess(0, bar.value())
        self.assertLess(bar.value(), view.wheel_px())
        combo.hidePopup()
        self.assertFalse(view._sw_busy())
        roll(combo)
        self.assertEqual(combo.currentIndex(), selected)

    def test_timeline_reuses_rows_and_restores_opaque_scroll_after_style_polish(self):
        d = self.d
        d.tabs.setCurrentIndex(2)
        d._received(("versions", 0, d.filters), versions(10))
        app.processEvents()
        history = d.changes.history
        history.grab()
        tiles = history.itemDelegate().tiles
        first = tiles[0][1]
        history.viewport().setAutoFillBackground(False)
        history.verticalScrollBar().setValue(7)
        history.grab()
        self.assertTrue(history.viewport().autoFillBackground())
        self.assertIs(tiles[0][1], first)
        d.set_theme(LIGHT_THEME)
        history.grab()
        self.assertIsNot(tiles[0][1], first)
        d.changes.fill([])
        self.assertFalse(tiles)

    def test_timeline_selection_and_page_boundaries(self):
        d = self.d
        d.tabs.setCurrentIndex(1)
        d._received(("versions", 0, d.filters), versions(11))
        d.versions.cellDoubleClicked.emit(2, 0)
        timeline = d.changes.history
        self.assertEqual(timeline.currentRow(), 2)
        self.assertIn("NeoForge", d.changes.meta.text())
        self.assertIn("1.20.1", d.changes.meta.text())
        self.assertEqual(d.changes.kind.text(), "正式版")
        QTest.mouseClick(timeline.viewport(), C.Qt.LeftButton,
                         pos=timeline.visualItemRect(timeline.item(3)).center())
        self.assertEqual(d.versions.currentRow(), 3)
        self.assertIn("Update 3", d.log.toPlainText())
        timeline.setCurrentRow(9)
        d.next.click()
        self.assertEqual(d.page, 1)
        self.assertTrue(d.changes.placeholder.isVisible())
        d._received(("versions", 1, d.filters), versions(1))
        self.assertIs(d.entrance.target, d.changes.card)
        self.assertGreater(d.entrance.offset.y(), 0)
        self.assertTrue(d.changes.rail.isHidden())
        self.assertFalse(d.next.isEnabled())
        d.previous.click()
        self.assertEqual(timeline.currentRow(), 9)
        self.assertTrue(d.changes.rail.isVisible())
        self.assertIn("Update 9", d.log.toPlainText())


if __name__ == "__main__":
    unittest.main()
