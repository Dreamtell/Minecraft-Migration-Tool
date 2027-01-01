"""模组卡片、详情和搜索之间的状态与动画回归。"""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))


def setUpModule():
    global app, view, fx, LIGHT_THEME, DARK_THEME, QTest
    from _testcfg import use_temp_config, install_qt_autorelease
    use_temp_config("mctool-mod-style-")
    os.environ.update(QT_QPA_PLATFORM="offscreen", MCTOOL_LANG="zh")
    from ui import qt_big_view as view
    from utils import fx
    from utils.theme import LIGHT_THEME, DARK_THEME
    from PySide6.QtTest import QTest
    app = view.QtWidgets.QApplication.instance() or view.QtWidgets.QApplication([])
    install_qt_autorelease()


class ModStyleTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(fx.set_level, fx.current())
        fx.set_level("standard")
        item = view.Entry("my-mod.jar")
        item.apply(dict(disp="Test " * 100, version="1.2.0", modid="my-mod",
                        status="✅ 存在", tags=["Fabric", "客户端"],
                        path="D:/" + "long folder/" * 100 + "my-mod.jar"))
        self.item = item
        self.reveal = Mock()
        self.dialog = view.DetailDialog(item, LIGHT_THEME, self.reveal)
        self.addCleanup(self.dialog.close)
        self.panel = self.dialog._search_panel
        self.panel._auto_searched = True
        self.dialog.resize(720, 520)
        self.dialog.show()
        app.processEvents()

    def test_small_detail_and_theme(self):
        d = self.dialog
        self.assertEqual(d.width(), 720)
        d.path_field.selectAll()
        self.assertEqual(d.path_field.selectedText(), self.item.path)
        d.reveal.click()
        self.reveal.assert_called_once_with(self.item.path)
        before = d.banner.grab().toImage()
        d.set_theme(DARK_THEME)
        self.assertNotEqual(before, d.banner.grab().toImage())
        self.assertEqual(self.panel.card_delegate.theme, DARK_THEME)
        self.assertEqual(self.panel.btn.theme, DARK_THEME)
        self.assertGreater(d._desc.height(), 50)

    def test_interrupt_tab_and_hover(self):
        tabs, p = self.dialog.tabs, self.panel
        for index in (1, 0, 1):
            tabs.setCurrentIndex(index)
            app.processEvents()
        self.assertIs(p.entrance.target, p)
        p._on_results([dict(title=str(i)) for i in range(12)], "", "")
        for row in (1, 0, 2, -1):
            p._card_hover(row)
            app.processEvents()
        self.assertIsNone(p.graphicsEffect())
        self.assertIsNone(p.entrance.target)
        QTest.qWait(460)
        self.assertIsNone(p.entrance.snapshot)
        self.assertIsNone(p.graphicsEffect())
        self.assertIsNone(tabs.widget(0).graphicsEffect())
        self.assertEqual(p.card_delegate._intro_t, 1)
        self.assertEqual(p.card_delegate._hover_t, 1)
        self.assertEqual(p.card_delegate.hover_row, -1)
        self.assertEqual(p.cards.verticalScrollBar().value(), 0)

    def test_tab_indicator_moves_and_reverses_from_current_position(self):
        bar = self.dialog.tabs.tabBar()
        left, right = bar.tabRect(0), bar.tabRect(1)
        self.assertEqual(bar.indicator_rect().left(), left.left())
        QTest.mouseClick(bar, view.QtCore.Qt.LeftButton, pos=right.center())
        self.assertEqual(self.dialog.tabs.currentIndex(), 1)
        # 固定在时间线中点，避免并发测试时依赖系统定时器精度。
        bar._slide._calc.setCurrentTime(bar._slide.duration() // 2)
        mid = bar.indicator_rect()
        self.assertLess(left.left(), mid.left())
        self.assertLess(mid.left(), right.left())
        QTest.mouseClick(bar, view.QtCore.Qt.LeftButton, pos=left.center())
        self.assertAlmostEqual(bar.indicator_rect().left(), mid.left(), delta=1)
        QTest.qWait(360)
        self.assertEqual(bar.indicator_rect().left(), left.left())
        self.assertEqual(bar.tabRect(1), right)

    def test_new_results_in_same_frame_restart_intro_and_reset_actions(self):
        p = self.panel
        self.dialog.tabs.setCurrentIndex(1)
        self.assertEqual(p.stack.count(), 2)
        with patch.object(view.QtCore.QThreadPool, "globalInstance"):
            p._on_results([dict(title="A", project_id="a")], "", "")
            p._on_card_click(p.card_model.index(0, 0))
            self.assertTrue(p.btn_detail.isEnabled())
            p._on_results([dict(title="B", project_id="b")], "", "")
            self.assertEqual(p.card_delegate._intro_t, 0.)
            self.assertFalse(p._current())
            self.assertFalse(p.btn_detail.isEnabled())
            idx = p.card_model.index(0, 0)
            p._on_card_click(idx)
            self.assertEqual(p._current()["project_id"], "b")
            p._on_card_click(idx)
            self.assertFalse(p._current())
            self.assertFalse(p.btn_dl.isEnabled())

    def test_hover_moves_card_and_text_together(self):
        class TextPainter(view.QtGui.QPainter):
            def drawText(self, rect, alignment, text):
                positions[text] = self.transform().mapRect(rect)
                super().drawText(rect, alignment, text)

        p = self.panel
        p._on_results([dict(title="Example", description="Details",
                            latest_version="1.0", categories=["forge"])], "", "")
        delegate = p.card_delegate
        delegate._finish_intro()
        option = view.QtWidgets.QStyleOptionViewItem()
        option.rect = view.QtCore.QRect(0, 0, 920, view.CARD_H)
        canvas = view.QtGui.QPixmap(option.rect.size())
        positions = {}
        def paint_card():
            positions.clear()
            canvas.fill(view.QtCore.Qt.transparent)
            with TextPainter(canvas) as painter:
                delegate.paint(painter, option, p.card_model.index(0, 0))
            # 在中线取实际卡片的不透明像素，避免把向下扩展的阴影当成卡片。
            image = canvas.toImage()
            x = image.width() // 2
            rows = [y for y in range(image.height()) if image.pixelColor(x, y).alpha() == 255]
            self.assertTrue(rows)
            self.assertEqual(len(rows), view.CARD_H - 8)
            return rows[0]

        with patch.object(view.mod_style, "draw_icon") as draw:
            top = paint_card()
            rest = draw.call_args.args[1]
            self.assertIn("Example", positions)
            before = positions.copy()
            delegate.hover_row = 0
            frames = []
            for progress in (.08, .5, 1.0):
                delegate._hover_frame(progress)
                dy = paint_card() - top
                frames.append(draw.call_args.args[1])
                self.assertLess(dy, 0)
                for key, rect in before.items():
                    self.assertEqual(positions[key], rect.translated(0, dy), key)
            peak, settled = frames[-2:]
            self.assertLess(peak.top(), settled.top())
            self.assertLess(settled.top(), rest.top())
            self.assertGreater(settled.width(), rest.width())
            delegate.hover_row = -1
            delegate._hover_frame(1.0)
            self.assertEqual(paint_card(), top)
            self.assertEqual(positions, before)

    def test_reverse_hover_continues_both_rows(self):
        p = self.panel
        p._on_results([dict(title="A"), dict(title="B")], "", "")
        delegate = p.card_delegate
        delegate.hover_row = 0
        delegate._hover_frame(.5)
        delegate.hover_row = 1
        delegate._hover_frame(.2)
        before = [delegate._hover_amount(i) for i in (0, 1)]
        self.assertTrue(all(value > 0 for value in before))
        delegate.hover_row = 0
        for row, value in enumerate(before):
            self.assertAlmostEqual(delegate._hover_amount(row), value, delta=.03)
        delegate._hover_frame(1)
        self.assertAlmostEqual(delegate._hover_amount(0), 1)
        self.assertEqual(delegate._hover_amount(1), 0)

    def test_window_icons_and_toolbar_feedback(self):
        self.addCleanup(app.setWindowIcon, app.windowIcon())
        app.setWindowIcon(view.QtGui.QIcon())
        win = view.QtBigView([], True, "", "mods", DARK_THEME, online_tags=False)
        self.addCleanup(win.close)
        standalone = view.OnlineSearchDialog("test", "test", "", "", DARK_THEME, win)
        self.addCleanup(standalone.close)
        for dialog in (win, self.dialog, standalone):
            self.assertFalse(dialog.windowIcon().pixmap(16).isNull())
        for button in (win.btn_del, win.btn_add, win.btn_all, win.btn_inv, win.btn_none):
            self.assertTrue(button.c1)
            self.assertNotEqual(button.c1, button.c2)
        fx.set_level("off")
        button = win.btn_all
        point = view.QtCore.QPointF(6, 6)
        app.sendEvent(button, view.QtGui.QEnterEvent(point, point, point))
        self.assertEqual(button._sw.state(), view.QtCore.QAbstractAnimation.Running)
        button._sw._calc.setCurrentTime(80)
        self.assertGreater(button._sweep, 0)
        self.assertLess(button._sweep, 1)
        button._a._calc.setCurrentTime(60)
        height = button._t
        app.sendEvent(button, view.QtCore.QEvent(view.QtCore.QEvent.Leave))
        self.assertAlmostEqual(button._t, height, delta=.03)

    def test_initial_lazy_search_tab_includes_controls_in_first_frame(self):
        win = view.QtBigView(["demo.jar"], True, "", "mods", DARK_THEME, online_tags=False)
        self.addCleanup(win.close)
        win.show()
        app.processEvents()
        win._open_detail(0)
        win.pages.finish()
        host = win.pages.detail
        self.assertFalse(hasattr(host, "_search_panel"))
        with patch.object(view.OnlineSearchDialog, "_auto_searched", True, create=True):
            host.tabs.setCurrentIndex(1)
        p = host._search_panel
        self.assertTrue(p.isVisible())
        self.assertEqual(p.geometry(), host._search_tab.rect())
        self.assertIs(host.entrance.target, host._search_tab)
        self.assertIsNone(p.graphicsEffect())
        shot = host.entrance.snapshot.toImage()
        pos = p.btn.mapTo(host._search_tab, view.QtCore.QPoint(15, p.btn.height() // 2))
        pos = pos * shot.devicePixelRatio()
        self.assertNotEqual(shot.pixelColor(pos), view.QtGui.QColor(DARK_THEME["bg"]))

    def test_project_inline_roundtrip(self):
        win = view.QtBigView([f"{i}.jar" for i in range(25)], True, "", "mods",
                             DARK_THEME, online_tags=False)
        self.addCleanup(win.close)
        win.show()
        app.processEvents()
        win.cards.verticalScrollBar().setValue(320)
        with patch.object(view.OnlineSearchDialog, "_auto_searched", True, create=True), \
                patch.object(view.QtCore.QThreadPool, "globalInstance"):
            win.btn_online.click()
            pages = win.pages
            tabs = pages.detail.tabs
            self.assertEqual(tabs.currentIndex(), 1)
            self.assertIsNone(tabs.currentWidget().graphicsEffect())
            self.assertEqual(tabs.tabBar()._slide.state(), view.QtCore.QAbstractAnimation.Stopped)
            pages.reveal.anim.setCurrentTime(pages.reveal.anim.duration())
            host = pages.detail
            p = host._search_panel
            p.entry.setText("plaques")
            p.model.filters = ("1.20.1", "fabric")
            p._on_results([dict(title=str(i), project_id=str(i)) for i in range(30)], "", "")
            app.processEvents()
            bar = p.cards.verticalScrollBar()
            bar.setValue(bar.maximum() // 2)
            pos = bar.value()
            self.assertGreater(pos, 0)
            results_rect = p.geometry()
            p.cards.doubleClicked.emit(p.card_model.index(15, 0))
            self.assertIs(p._project.window(), win)
            self.assertIs(p.entrance.target, tabs)
            self.assertGreater(p.entrance.offset.x(), 0)
            self.assertFalse(host.tabs.tabBar().isVisible())
            self.assertFalse(host.close_btn.isVisible())
            QTest.keyClick(p._project.body, view.QtCore.Qt.Key_Escape)
            app.processEvents()
            self.assertIsNone(p._project)
            self.assertIs(p.entrance.target, tabs)
            self.assertLess(p.entrance.offset.x(), 0)
            self.assertTrue(p.entrance.isVisible())
            self.assertTrue(host.tabs.tabBar().isVisible())
            self.assertTrue(host.close_btn.isVisible())
            self.assertEqual((bar.value(), p._sel_row, p.entry.text()), (pos, 15, "plaques"))
            bar.setValue(bar.maximum())
            bottom = bar.value()
            p.btn_detail.click()
            self.assertGreater(p.height(), results_rect.height())
            self.assertEqual(p._project.filters, ("1.20.1", "fabric"))
            p._project.back_button.click()
            self.assertEqual(p.geometry(), results_rect)
            self.assertEqual(bar.value(), bottom)
            self.assertIs(p.entrance.target, tabs)
            self.assertLess(p.entrance.offset.x(), 0)
            p.entrance.anim.setCurrentTime(0)
            first = p.entrance.grab().toImage()
            p.entrance.anim.setCurrentTime(85)
            self.assertNotEqual(first, p.entrance.grab().toImage())
            QTest.keyClick(p.cards, view.QtCore.Qt.Key_Escape)
            pages.reveal.anim.setCurrentTime(pages.reveal.anim.duration())
            self.assertIsNone(pages.detail)
            self.assertEqual(win.cards.verticalScrollBar().value(), 320)

    def test_project_return_in_standalone_search_allows_scroll_and_interruption(self):
        p = view.OnlineSearchDialog("test", "demo", "", "", LIGHT_THEME)
        self.addCleanup(p.close)
        p._auto_searched = True
        p.show()
        c = view.QtCore
        with patch.object(c.QThreadPool, "globalInstance"):
            p._on_results([dict(title=str(i), project_id=str(i)) for i in range(32)], "", "")
            app.processEvents()
            idx = p.card_model.index(2, 0)
            p._on_card_click(idx)
            self.assertTrue(p._card_sel_anims)
            p._open_detail(idx)
            self.assertFalse(p._card_sel_anims)
            self.assertEqual(p.card_store.at(2).sel_t, 1.)
            self.assertIs(p.entrance.target, p._project)
            self.assertEqual(p.card_delegate._intro_t, 1.)
            p._project.back_button.click()
            self.assertIs(p.entrance.target, p.results_page)
            self.assertTrue(p.entrance.testAttribute(c.Qt.WA_TransparentForMouseEvents))
            point = c.QPointF(50, 40)
            app.sendEvent(p.cards.viewport(), view.QtGui.QWheelEvent(
                point, point, c.QPoint(0, -11), c.QPoint(), c.Qt.NoButton,
                c.Qt.NoModifier, c.Qt.NoScrollPhase, False))
            self.assertEqual(p.cards.verticalScrollBar().value(), 11)
            self.assertIsNone(p.entrance.snapshot)
            p.btn_detail.click()
            p.set_theme(DARK_THEME)
            self.assertIsNone(p.entrance.target)
            fx.set_level("off")
            p._project.back_button.click()
            self.assertIsNone(p.entrance.target)
            self.assertTrue(p.cards.isVisible())
            self.assertEqual(p.cards.verticalScrollBar().value(), 11)

    def test_switch_tabs_during_selection_and_search(self):
        p, tabs = self.panel, self.dialog.tabs
        tabs.setCurrentIndex(1)
        with patch.object(view.QtCore.QThreadPool, "globalInstance"):
            p._on_results([dict(title="Alpha"), dict(title="Beta")], "", "")
            p._on_card_click(p.card_model.index(1, 0))
            p._card_hover(1)
            tabs.setCurrentIndex(0)
            self.assertFalse(p._card_sel_anims)
            self.assertEqual(p.card_store.at(1).sel_t, 1.)
            self.assertEqual(p.card_delegate._intro_t, 1.)
            self.assertEqual(p.card_delegate.hover_row, -1)
            p._on_results([dict(title="Gamma")], "", "")
            self.assertEqual(p.card_delegate._intro_t, 1.)
            tabs.setCurrentIndex(1)
            p.entry.setText("Gamma")
            p.search()
            self.assertTrue(p.search_bar.shown())
            self.assertIs(p.search_bar._flow._timer, p.placeholder.icon._scan._timer)
            tabs.setCurrentIndex(0)
            self.assertFalse(p.search_bar.shown())
            tabs.setCurrentIndex(1)
            self.assertTrue(p.search_bar.shown())
            p._on_results([], "", "")
            self.assertFalse(p.search_bar.shown())
            self.dialog.hide()
            self.assertIsNone(p.entrance.snapshot)

    def test_return_restores_navigation_before_showing_search_cards(self):
        p, tabs = self.panel, self.dialog.tabs
        tabs.setCurrentIndex(1)
        c = view.QtCore
        shown = []

        class Observer(c.QObject):
            def eventFilter(self, obj, event):
                if event.type() == c.QEvent.Show:
                    shown.append((tabs.tabBar().isVisible(), p.geometry()))
                return False

        watch = Observer(p.cards)
        with patch.object(c.QThreadPool, "globalInstance"):
            p._on_results([dict(title="Mod", project_id="a")], "", "")
            app.processEvents()
            expected = p.geometry()
            p.cards.viewport().installEventFilter(watch)
            p._open_detail(p.card_model.index(0, 0))
            self.assertFalse(tabs.tabBar().isVisible())
            p._project.back_button.click()
            self.assertEqual(shown, [(True, expected)])
            self.assertEqual(p.geometry(), expected)

    def test_search_double_click_requires_two_fast_complete_clicks_on_same_result(self):
        p = self.panel
        self.dialog.tabs.setCurrentIndex(1)
        c, g = view.QtCore, view.QtGui
        self.addCleanup(app.setDoubleClickInterval, app.doubleClickInterval())
        app.setDoubleClickInterval(500)
        rows = [dict(title=f"Mod {i}", project_id=str(i)) for i in range(25)]
        left = c.Qt.LeftButton

        def send(kind, stamp, point):
            buttons = c.Qt.NoButton if kind == c.QEvent.MouseButtonRelease else left
            event = g.QMouseEvent(kind, c.QPointF(point), c.QPointF(vp.mapToGlobal(point)),
                                  left, buttons, c.Qt.NoModifier)
            event.setTimestamp(stamp)
            app.sendEvent(vp, event)

        def click(stamp, point, native=False):
            send(c.QEvent.MouseButtonDblClick if native else c.QEvent.MouseButtonPress, stamp, point)
            send(c.QEvent.MouseButtonRelease, stamp + 20, point)

        with patch.object(c.QThreadPool, "globalInstance"), patch.object(view.webbrowser, "open") as browse:
            p._on_results(rows, "", "")
            app.processEvents()
            vp = p.cards.viewport()
            pos = p.cards.visualRect(p.card_model.index(0, 0)).center()
            click(1000, pos)
            self.assertEqual(p._sel_row, 0)
            self.assertEqual(p.cards.currentIndex().row(), 0)
            click(1260, pos, native=True)
            self.assertIsNone(p._project)
            self.assertEqual(p._sel_row, -1)
            click(2000, pos)
            click(2110, pos + c.QPoint(9, 0), native=True)
            click(2210, pos + c.QPoint(0, view.CARD_H))
            self.assertIsNone(p._project)
            click(3000, pos)
            p.cards.verticalScrollBar().setValue(3)
            click(3100, pos, native=True)
            self.assertIsNone(p._project)
            click(4000, pos)
            send(c.QEvent.MouseButtonDblClick, 4110, pos)
            self.assertIsNone(p._project)
            send(c.QEvent.MouseButtonRelease, 4130, pos + c.QPoint(0, view.CARD_H))
            self.assertIsNone(p._project)
            click(5000, pos)
            send(c.QEvent.MouseButtonDblClick, 5130, pos)
            self.assertIsNone(p._project)
            send(c.QEvent.MouseButtonRelease, 5150, pos)
            self.assertEqual(p._project.pid, p.model.item(0)["project_id"])
            p._project.back_button.click()
            click(6000, pos)
            cf = dict(title="cf", project_id="2", source="curseforge", project_url="https://example.org/cf")
            p._on_results([cf], "", "")
            click(6100, pos, native=True)
            browse.assert_not_called()
            click(6220, pos)
            browse.assert_called_once_with(cf["project_url"])
            self.assertEqual(app.doubleClickInterval(), 500)

    def test_project_description_embeds_links_and_code(self):
        from ui import qt_project as project
        body = project._Body()
        self.addCleanup(body.deleteLater)
        frame = ('<iframe width="560" height="315" src="https://www.youtube.com/embed/AbC_123-xyZ" '
                 'allow="autoplay; encrypted-media" allowfullscreen></iframe>')
        badge = 'https://i.imgur.com/Example.png'
        with patch.object(project.webbrowser, "open") as browser:
            body.markdown(frame + '\n\n**Requires [Core](https://example.org/core)**\n\n'
                          'Text after video.\n\n[<img src="https://example.org/banner.png " width="250">\n]'
                          '(https://example.org/support)\n\n'
                          f'[<img src="{badge}" width="250">](https://example.org/badge)')
            content = body.toPlainText()
            self.assertNotIn("iframe", content)
            self.assertNotIn("allowfullscreen", content)
            self.assertIn("Text after video.", content)
            links = {f.charFormat().anchorHref(): f.text() for f in body._fragments()
                     if f.charFormat().anchorHref() and f.text().strip()}
            video = "https://www.youtube.com/watch?v=AbC_123-xyZ"
            self.assertIn("YouTube", links[video])
            self.assertEqual(links["https://example.org/core"], "Core")
            self.assertEqual(body.urls, ("https://example.org/banner.png", badge))
            self.assertEqual([fmt.anchorHref() for _, fmt in body.pictures()],
                             ["https://example.org/support", "https://example.org/badge"])
            browser.assert_not_called()
            body._open(view.QtCore.QUrl(video))
            browser.assert_called_once_with(video)

        body.markdown("<p>Intro</p>" + frame + "<p>After</p>")
        self.assertIn("YouTube", body.toPlainText())
        self.assertIn("After", body.toPlainText())
        body.markdown('**Before**\n\n<iframe src="file:///ignored"><img src="' + badge + '"></iframe>'
                      '<script>ignored</script><style>ignored</style>\n\nAfter')
        self.assertEqual(body.toPlainText().strip().splitlines(), ["Before", "After"])
        self.assertFalse(body.urls)
        body.markdown('**Example**\n\n`' + frame + '`\n\n```html\n' + frame + '\n```')
        self.assertEqual(body.toPlainText().count("<iframe"), 2)
        self.assertFalse(any(f.charFormat().anchorHref() for f in body._fragments()))

    def test_markdown_preserves_code_and_ignores_embedded_markup(self):
        from ui.qt_project import _Body
        body = _Body()
        self.addCleanup(body.deleteLater)
        tag = '<iframe src="https://www.youtube-nocookie.com/embed/AbC_123-xyZ?autoplay=1"></iframe>'
        body.markdown(tag + "\n\n**After**")
        self.assertIn("YouTube", body.toPlainText())
        self.assertIn("After", body.toPlainText())
        self.assertNotIn("autoplay", body.document().toHtml())
        body.markdown("    " + tag)
        self.assertIn(tag, body.toPlainText())
        body.markdown('Text\n\n<iframe src="https://example.org/embed/x">`hidden` ignored</iframe>'
                      '<script>ignored `hidden`</script>\n\nMore')
        self.assertEqual(body.toPlainText().splitlines(), ["Text", "More"])
        body.markdown('<iframe src="https://www.youtube.com/embed/AbC_123-xyZ">\n\n**After**')
        self.assertIn("After", body.toPlainText())
        body.markdown(tag + "<ul><li>Second</li></ul>")
        self.assertNotIn("<ul>", body.toPlainText())
        self.assertIn("Second", body.toPlainText())
        body.markdown(tag + '\n\n<iframe src="https://example.org/embed">\n\nAfter\n\n`</iframe>`')
        self.assertEqual(body.toPlainText().splitlines()[-2:], ["After", "</iframe>"])

    def test_unsupported_banners_keep_label_and_link_without_network_images(self):
        from ui.qt_project import _Body
        body = _Body()
        self.addCleanup(body.deleteLater)
        img = "https://images.example.org/banner.svg"
        link = "https://example.org/support"
        for text in (f'[![]({img})]({link})\n\n![Badge]({img})',
                     f'<p><a href="{link}"><img src="{img}"></a></p><p><img src="{img}" alt="Badge"></p>'):
            with self.subTest(text=text):
                body.markdown(text)
                self.assertEqual(body.toPlainText().splitlines(), ["example.org", "Badge"])
                self.assertEqual([f.charFormat().anchorHref() for f in body._fragments()], [link, img])
                self.assertFalse(list(body.pictures()))
                self.assertFalse(body.urls)

    def test_project_html_article_and_log(self):
        from ui import qt_project as project
        body = project._Body()
        self.addCleanup(body.deleteLater)
        body.markdown('<p><b>R</b>eplace</p><p>&nbsp;</p><h4><img src="https://example.org/a.svg"></h4>'
                      '<h4>Client / Server</h4><h5>Forge</h5><script>hidden</script>'
                      '<style>hidden</style><p><a href="https://modrinth.com/mod/iceberg">here</a></p>')
        self.assertEqual(body.toPlainText().splitlines(),
                         ["Replace", "查看外部图片 ↗", "Client / Server", "Forge", "here"])
        self.assertFalse(list(body.pictures()))
        self.assertEqual(body.document().find("Forge").blockFormat().headingLevel(), 5)
        formats = {f.text(): f.charFormat() for f in body._fragments()}
        self.assertEqual(formats["R"].fontWeight(), view.QtGui.QFont.Bold)
        self.assertEqual(formats["here"].anchorHref(), "https://modrinth.com/mod/iceberg")
        body.markdown("<p><strong>Changes</strong></p><ul><li>Fixed</li></ul>", heading="1.2.3")
        self.assertEqual(body.toPlainText().splitlines(), ["1.2.3", "Changes", "Fixed"])
        body.markdown("<p>**Hello**</p>\n\n## World")
        self.assertEqual(body.toPlainText().strip().splitlines(), ["Hello", "World"])
        body.markdown("<b>Example</b>\n\n```html\n<b>code</b>\n```\n\n`<em>tag</em>`")
        self.assertEqual(body.toPlainText().splitlines(), ["Example", "<b>code</b>", "<em>tag</em>"])

    def test_project_wheel_and_touchpad(self):
        self.dialog.tabs.setCurrentIndex(1)
        p = self.panel
        with patch.object(view.QtCore.QThreadPool, "globalInstance"):
            p._on_results([dict(title="Test", project_id="a")], "", "")
            p._open_detail(p.card_model.index(0, 0))
            d = p._project
            content = "Paragraph\n\n" * 100
            d._received("project", dict(id="a", body=content))
            c = view.QtCore
            point = c.QPointF(20, 20)
            for tab, widget in enumerate((d.body, d.versions, d.log)):
                d.tabs.setCurrentIndex(tab)
                if tab == 1:
                    d._received(("versions", 0, d.filters), [dict(id=str(i), changelog=content) for i in range(10)])
                app.processEvents()
                bar = widget.verticalScrollBar()
                self.assertGreater(bar.maximum(), 30)
                bar.setValue(0)
                for pixels in (0, -7):
                    event = view.QtGui.QWheelEvent(point, point, c.QPoint(0, pixels), c.QPoint(0, -120),
                                                   c.Qt.NoButton, c.Qt.NoModifier, c.Qt.NoScrollPhase, False)
                    app.sendEvent(widget.viewport(), event)
                    if not pixels:
                        self.assertEqual(bar.value(), 0)
                        widget.tick_scroll(widget._sw_last + .016)
                        midway = bar.value()
                        self.assertGreater(midway, 0)
                        self.assertLess(midway, min(widget.wheel_px(), bar.maximum()))
                self.assertEqual(bar.value(), midway + 7)
                self.assertFalse(widget._sw_busy())
            d.close()

    def test_project_page_lazy_tabs_navigation_and_retry(self):
        p = self.panel
        self.dialog.tabs.setCurrentIndex(1)
        p.model.filters = ("1.20.1", "fabric")
        hit = dict(title="Example", project_id="test", source="modrinth", description="Summary")
        with patch.object(view.QtCore.QThreadPool, "globalInstance") as pool:
            p._on_results([hit], "", "Example")
            p.cards.doubleClicked.emit(p.card_model.index(0, 0))
            d = p._project
            self.assertFalse(d.isWindow())
            self.assertIs(d.window(), self.dialog)
            self.assertEqual(d.pending, {"project"})
            d._received("project", None)
            self.assertFalse(d.retry.isHidden())
            self.assertEqual(d.body.toPlainText(), "Summary")
            d.retry.click()
            self.assertEqual(d.pending, {"project"})
            url = "https://cdn.modrinth.com/data/test/a.png"
            d._received("project", dict(id="test", body=f"# Hello\n\n![pic]({url})",
                                        gallery=[dict(url=url), dict(url=url + "2")]))
            self.assertIn("Hello", d.body.toPlainText())
            img = view.QtGui.QImage(1200, 300, view.QtGui.QImage.Format_RGB32)
            img.fill(view.QtCore.Qt.green)
            d._received(("body", url), img)
            self.assertLess(next(d.body.pictures())[1].width(), 1200)
            d.tabs.setCurrentIndex(1)
            task = pool.return_value.start.call_args.args[0]
            self.assertEqual(task.fetch.args, ("test", 0, "1.20.1", "fabric"))
            rows = [dict(id=str(i), version_number=str(i), changelog=f"log-{i}") for i in range(11)]
            d._received(("versions", 0, d.filters), rows)
            self.assertEqual(d.versions.rowCount(), 10)
            d.versions.cellDoubleClicked.emit(9, 0)
            self.assertIn("log-9", d.log.toPlainText())
            d.next.click()
            d._received(("versions", 1, d.filters), rows[10:])
            self.assertIn("log-10", d.log.toPlainText())
            self.assertFalse(d.next.isEnabled())
            d.previous.click()
            self.assertIn("log-9", d.log.toPlainText())
            d.tabs.setCurrentIndex(3)
            d.next.click()
            d._received(("photo", 0), img)
            self.assertIsNone(d.photo.image)
            d._received(("photo", 1), img)
            self.assertIs(d.photo.image, img)
            self.assertEqual(d.counter.text(), "2 / 2")
            p.set_theme(DARK_THEME)
            self.assertIn(DARK_THEME["bg"], d.styleSheet())
            d.close()
            self.assertIsNone(p._project)

    def test_project_linked_badge_click_and_retry(self):
        from ui import qt_project as project
        url = "https://i.imgur.com/Example.png"
        href = "https://discord.gg/test"
        tag = f'<a href="{href}"><img src="{url}" width="200" height="68" /></a>'
        p = self.panel
        self.dialog.tabs.setCurrentIndex(1)
        with patch.object(view.QtCore.QThreadPool, "globalInstance"), patch.object(project.webbrowser, "open") as browse:
            p._on_results([dict(title="Test", project_id="a")], "", "")
            p._open_detail(p.card_model.index(0, 0))
            d = p._project
            d._received("project", dict(id="a", body=f"<p>{tag}</p><p>Join us!</p>"))
            self.assertEqual(d.pending, {("body", url)})
            d._received(("body", url), None)
            self.assertIn("discord.gg", d.body.toPlainText())
            self.assertEqual(d.body.document().find("discord.gg").charFormat().anchorHref(), href)
            d.set_theme(DARK_THEME)
            d.retry.click()
            self.assertEqual(d.pending, {("body", url)})
            img = view.QtGui.QImage(800, 272, view.QtGui.QImage.Format_RGB32)
            img.fill(view.QtCore.Qt.blue)
            d._received(("body", url), img)
            app.processEvents()
            self.assertNotIn("discord.gg", d.body.toPlainText())
            self.assertIn("Join us!", d.body.toPlainText())
            pos, fmt = next(d.body.pictures())
            self.assertEqual((fmt.name(), fmt.width(), fmt.height(), fmt.anchorHref()), (url, 200, 68, href))
            c = view.QtGui.QTextCursor(d.body.document())
            c.setPosition(pos)
            point = d.body.cursorRect(c).center() + view.QtCore.QPoint(75, 0)
            browse.assert_not_called()
            QTest.mouseClick(d.body.viewport(), view.QtCore.Qt.LeftButton, pos=point)
            browse.assert_called_once_with(href)
            d.close()

    def test_project_inline_badge_formats_and_widths(self):
        from ui import qt_project as project
        body = project._Body()
        self.addCleanup(body.close)
        url = "https://i.imgur.com/Example.png"
        img = view.QtGui.QImage(800, 272, view.QtGui.QImage.Format_RGB32)
        img.fill(view.QtCore.Qt.blue)
        body.resize(450, 360)
        body.show()
        body.markdown(f'## Links\n\n<a href="https://example.org/1"><img src="{url}" width="200"></a>\n\n'
                      f'<a href="https://example.org/2"><img src="{url}" height="34"></a>\n\n'
                      f'[![badge]({url})](https://example.org/3)\n\n'
                      f'`![example]({url})`')
        body.put_image(url, img)
        app.processEvents()
        pics = [fmt for _, fmt in body.pictures()]
        self.assertEqual([fmt.anchorHref() for fmt in pics], [f"https://example.org/{i}" for i in (1, 2, 3)])
        self.assertEqual([fmt.width() for fmt in pics[:2]], [200, 100])
        self.assertIn(f"![example]({url})", body.toPlainText())
        body.resize(145, 360)
        app.processEvents()
        narrow = next(body.pictures())[1]
        self.assertLess(narrow.width(), 145)
        self.assertAlmostEqual(narrow.height() / narrow.width(), 68 / 200)
        body.resize(460, 360)
        app.processEvents()
        self.assertEqual(next(body.pictures())[1].width(), 200)
        body.markdown(f'![a]({url})![a]({url})\n\n    ![sample]({url})\n\n\\![escaped]({url})')
        self.assertEqual(len(list(body.pictures())), 2)
        self.assertIn(f"![sample]({url})", body.toPlainText())
        body.image_failed(url)
        body.put_image(url, img)
        self.assertEqual(len(list(body.pictures())), 2)

    def test_project_mixed_markdown_images_and_gallery_fallback(self):
        from ui import qt_project as project
        url = "https://cdn.modrinth.com/data/id/test.png"
        body = project._Body()
        self.addCleanup(body.deleteLater)
        body.markdown(f'<center><img src="{url}"></center>\n\n![]({url}2)\n\n'
                      '<h2>Heading</h2>\n\n<img src="file:///local.png">')
        self.assertIn("Heading", body.toPlainText())
        self.assertEqual([fmt.name() for _, fmt in body.pictures()], [url, url + "2"])
        with patch.object(project, "_image", side_effect=[OSError(), "preview"]) as fetch:
            self.assertEqual(project._gallery_image(dict(raw_url=url, url=url+"2")), "preview")
            self.assertEqual(fetch.call_count, 2)

    def test_project_retry_failed_images_only_and_close_during_download(self):
        p = self.panel
        self.dialog.tabs.setCurrentIndex(1)
        urls = [f"https://cdn.modrinth.com/data/test/{n}.png" for n in range(8)]
        with patch.object(view.QtCore.QThreadPool, "globalInstance"):
            p._on_results([dict(title="Test", project_id="a")], "", "Test")
            p._open_detail(p.card_model.index(0, 0))
            d = p._project
            d._received("project", dict(id="a", body="\n\n".join(f"![]({url})" for url in urls)))
            self.assertEqual(len(d.pending), 2)
            image = view.QtGui.QImage(8, 8, view.QtGui.QImage.Format_RGB32)
            image.fill(view.QtCore.Qt.red)
            for n, url in enumerate(urls):
                self.assertIn(("body", url), d.pending)
                d._received(("body", url), image if n else None)
            self.assertFalse(d.retry.isHidden())
            d.retry.click()
            self.assertEqual(d.pending, {("body", urls[0])})
            d.close()
            d._received(("body", urls[0]), image)
            self.assertNotIn(urls[0], d.body.images)

    def test_project_links_follow_theme_and_show_metadata(self):
        p = self.panel
        self.dialog.tabs.setCurrentIndex(1)
        with patch.object(view.QtCore.QThreadPool, "globalInstance"):
            p._on_results([dict(title="Example", project_id="test", author="mezz")], "", "")
            p._on_card_click(p.card_model.index(0, 0))
            p.btn_detail.click()
            d = p._project
            self.addCleanup(d.close)
            d._received("project", dict(id="test", updated="2026-10-03T10:20:00Z", license={"id": "MIT"},
                                        body='<p>See <a href="https://modrinth.com">details</a></p>'))
            self.assertIn("mezz", d.note.text())
            self.assertIn("2026-10-03", d.note.text())
            self.assertIn("MIT", d.note.text())
            self.assertEqual(d.body.toPlainText(), "See details")
            d.tabs.setCurrentIndex(2)
            d._received(("versions", 0, d.filters), [dict(id="abc", changelog="[link](https://modrinth.com)")])
            for theme in (LIGHT_THEME, DARK_THEME, LIGHT_THEME):
                p.set_theme(theme)
                for doc in (d.body, d.log):
                    link = next(f.charFormat() for f in doc._fragments() if f.charFormat().anchorHref())
                    self.assertEqual(link.foreground().color().name(), theme["data_fg"])
                    self.assertEqual(link.anchorHref(), "https://modrinth.com")
            d.tabs.setCurrentIndex(3)
            self.assertIn("暂未提供图库", d.note.text())
            self.assertTrue(d.next.isHidden())
            p.btn_detail.click()
            self.assertIs(d, p._project)

    def test_project_filters_in_flight_and_curseforge_route(self):
        p = self.panel
        self.dialog.tabs.setCurrentIndex(1)
        p.entry.setText("test")
        with patch.object(view.QtCore.QThreadPool, "globalInstance") as pool, \
                patch.object(view.webbrowser, "open") as browse:
            p.search()
            initial = p.model.filters
            p.cb_loader.setCurrentIndex(p.cb_loader.findData("forge"))
            p.cb_loader.setCurrentIndex(p.cb_loader.findData("fabric"))
            self.assertEqual(initial, p.model.filters)
            p._on_results([dict(title="stale")], "", "")
            self.assertTrue(p._searching)
            self.assertEqual(pool.return_value.start.call_count, 2)
            self.assertEqual(p.model.filters[1], "fabric")
            p._on_results([dict(title="test", project_id="abc")], "", "")
            p.cb_loader.setCurrentIndex(p.cb_loader.findData("forge"))
            p._on_error("offline")
            p.cards.doubleClicked.emit(p.card_model.index(0, 0))
            self.assertEqual(p._project.filters[1], "fabric")
            p._project.close()
            cf = dict(title="cf", source="curseforge", project_id="123", project_url="https://example.org/cf")
            p._on_results([cf], "", "")
            p.cards.doubleClicked.emit(p.card_model.index(0, 0))
            browse.assert_called_once_with(cf["project_url"])
            self.assertFalse(p.btn_detail.isEnabled())
            self.assertIsNone(p._project)

    def test_project_urls_and_filter_paging(self):
        from urllib.parse import urlsplit, parse_qs
        from core import mod_search as api
        self.assertTrue(api.project_image_url("https://i.imgur.com/Example.png"))
        self.assertTrue(api.project_image_url("https://i.imgur.com/Ab123.gif"))
        self.assertTrue(api.project_image_url("https://i.imgur.com/Example.png?width=320"))
        for url in ("file:///local.png", "https://cdn.modrinth.com.example/data/a", None,
                    "https://i.imgur.com.example/Example.png", "http://i.imgur.com/Example.png",
                    "https://i.imgur.com/Example.svg", "https://imgur.com/Example",
                    "https://cdn.example.org:8080/p.png", "https://i.imgur.com/../Example.png"):
            self.assertFalse(api.project_image_url(url))
            with self.assertRaises(ValueError):
                api.fetch_project_image(url)
        with patch.object(api, "_json_get", return_value=[]) as get:
            api.fetch_modrinth_versions("test", 2, "1.20.1", "fabric")
            query = parse_qs(urlsplit(get.call_args.args[0]).query)
            self.assertEqual(query, dict(limit=["11"], offset=["20"],
                                         game_versions=['["1.20.1"]'], loaders=['["fabric"]']))
            with self.assertRaises(ValueError):
                api.fetch_modrinth_project("../bad")

    def test_search_lens_loops_and_restarts_on_repeat(self):
        p = self.panel
        self.dialog.tabs.setCurrentIndex(1)
        lens = p.placeholder.icon
        anim = lens._scan
        state = view.QtCore.QAbstractAnimation
        with patch.object(view.QtCore.QThreadPool, "globalInstance"):
            for query in ("Alpha", "Beta"):
                p.entry.setText(query)
                p.btn.click()
                self.assertTrue(lens.isVisible())
                self.assertEqual(anim.state(), state.Running)
                self.assertFalse(p.btn_page.isEnabled())
                anim.setCurrentTime(0)
                start = lens.grab().toImage()
                anim.setCurrentTime(anim.duration() // 4)
                self.assertNotEqual(start, lens.grab().toImage())
                anim.setCurrentTime(anim.duration())
                self.assertEqual(anim.state(), state.Running)
                if query == "Alpha":
                    p._on_results([dict(title=query)], "", query)
                    p._on_card_click(p.card_model.index(0, 0))
                else:
                    self.dialog.tabs.setCurrentIndex(0)
                    self.assertEqual(anim.state(), state.Stopped)
                    self.dialog.tabs.setCurrentIndex(1)
                    self.assertEqual(anim.state(), state.Running)
                    p._on_error("offline")
                self.assertEqual(anim.state(), state.Stopped)
                self.assertIs(p.stack.currentWidget(), p.cards)
                self.assertTrue(p.btn_page.isEnabled())
                self.assertEqual(p._current()["title"], "Alpha")

    def test_search_in_progress_keeps_emphasis_when_theme_changes(self):
        panel = self.panel
        panel.entry.setText("Alpha")
        with patch.object(view.QtCore.QThreadPool, "globalInstance"):
            panel.search()
            self.dialog.set_theme(DARK_THEME)
            self.assertIn(DARK_THEME["fg"], panel.status.styleSheet())
            self.assertIn("font-weight:bold", panel.status.styleSheet())
            self.assertEqual(panel.search_bar._color.name(), DARK_THEME["card_sel_bar"])
            panel._on_error("offline")
            self.assertIn(DARK_THEME["muted_fg"], panel.status.styleSheet())

    def test_off_and_repeated_search(self):
        fx.set_level("off")
        self.dialog.tabs.setCurrentIndex(1)
        p = self.panel
        self.assertIsNone(p.graphicsEffect())
        self.assertIs(p.stack.currentWidget(), p.placeholder)
        p._on_results([dict(title="Alpha"), dict(title="Beta", source="curseforge")],
                      "alpha", "Alpha")
        self.assertIs(p.stack.currentWidget(), p.cards)
        self.assertEqual(p.card_delegate._intro_t, 1)
        self.assertTrue(p.sources["CurseForge"].text().endswith("1"))
        p._on_card_click(p.card_model.index(0, 0))
        self.assertEqual(p.card_store.at(0).sel_t, 1)
        self.assertTrue(p.btn_page.isEnabled())
        with patch.object(view.QtCore.QThreadPool, "globalInstance") as pool:
            p.entry.setText("Gamma")
            p.search()
            pool.return_value.start.assert_called_once()
            self.assertFalse(p.search_bar.shown())
            self.assertIs(p.stack.currentWidget(), p.placeholder)
            self.assertEqual(p.placeholder.icon._scan.state(), view.QtCore.QAbstractAnimation.Stopped)
            p._on_results([], "", "Gamma")
        self.assertIs(p.stack.currentWidget(), p.placeholder)
        self.assertFalse(p.btn_page.isEnabled())
        self.assertFalse(p._current())
        p._on_error("offline")
        self.assertIn("offline", p.placeholder.message.text())

    def test_no_matches_from_worker_preserves_version_and_shows_empty_state(self):
        p = self.panel
        p.entry.setText("missing")
        p.cb_mc.setEditText("1.20.4")
        with patch.object(view.QtCore.QThreadPool, "globalInstance") as pool, \
                patch("core.mod_search.search_modrinth", return_value=[]), \
                patch("core.mod_search.curseforge_available", return_value=False):
            start = pool.return_value.start
            p.search()
            first = start.call_args.args[0]
            self.assertEqual(first.mc_version, "1.20.4")
            first.run()
            self.assertEqual(start.call_count, 1)
            self.assertEqual(p.cb_mc.currentText(), "1.20.4")
            self.assertIn("1.20.4", p.placeholder.message.text())
        self.assertIs(p.stack.currentWidget(), p.placeholder)
        self.assertIn("没有找到", p.placeholder.message.text())
        self.assertTrue(p.btn.isEnabled())
        self.assertFalse(p.search_bar.shown())

    def test_version_error_is_explained_only_for_current_search(self):
        p = self.panel
        with patch.object(view.QtCore.QThreadPool, "globalInstance") as pool:
            p._on_results([dict(title="Alpha", project_id=3, source="curseforge")], "", "Alpha")
            task = pool.return_value.start.call_args.args[0]
            with patch.object(view, "fetch_project_latest_curseforge",
                              return_value=dict(status="error", error="HTTP 429")):
                task.run()
        self.assertIn("HTTP 429", p.status.text())
        self.assertIn("HTTP 429", p.model.data(p.model.index(0, 0), view.QtCore.Qt.ToolTipRole))
        p._on_results([], "", "Beta")
        p._on_version(p._search_gen - 1, 0, "", "", "error", "HTTP 429")
        self.assertNotIn("HTTP 429", p.status.text())

    def test_version_updates_only_own_results(self):
        p = self.panel
        with patch.object(view.QtCore.QThreadPool, "globalInstance") as pool:
            p._on_results([dict(title="Alpha", project_id="a")], "", "Alpha")
            old = pool.return_value.start.call_args.args[0]
            p._on_results([dict(title="Beta", project_id="b")], "", "Beta")
            current = pool.return_value.start.call_args.args[0]
        with patch.object(view, "fetch_project_latest",
                          return_value=dict(latest_version="1.3.0", download_url="link")):
            old.run()
            self.assertEqual(p.card_store.at(0).version, "")
            self.assertEqual(p._versions_done, 0)
            current.run()
        self.assertEqual(p._versions_done, 1)
        self.assertEqual(p.card_store.at(0).version, "1.3.0")
        self.assertEqual(p.model.rows[0]["download_url"], "link")

    def test_diff_actions_and_status(self):
        from ui.qt_diff_view import DiffStore
        store = DiffStore([("example.jar", "新增", "", "10", "", "m", "1", "Fabric")],
                          LIGHT_THEME)
        cards = view.SmoothCards()
        cards.setModel(view.CardModel(store, cards))
        delegate = view.CardDelegate(store, DARK_THEME, cards)
        cards.setItemDelegate(delegate)
        self.assertEqual([name for name, _ in delegate.actions], ["info", "reveal"])
        self.assertEqual(delegate._status_chip(store.at(0))[0], "新增")
        self.assertFalse(cards.grab().isNull())


if __name__ == "__main__":
    unittest.main()
