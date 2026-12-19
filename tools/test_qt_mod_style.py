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
        p._on_results([dict(title=str(i)) for i in range(12)], "", "")
        for row in (1, 0, 2, -1):
            p._card_hover(row)
            app.processEvents()
        self.assertIsNotNone(p.graphicsEffect())
        QTest.qWait(460)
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

    def test_hover_moves_card_and_text_together(self):
        class TextPainter(view.QtGui.QPainter):
            def drawRoundedRect(self, rect, *args):
                if rect.width() > 800:
                    positions["surface"] = self.transform().mapRect(rect)
                super().drawRoundedRect(rect, *args)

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
        with TextPainter(canvas) as painter, patch.object(view.mod_style, "draw_icon") as draw:
            delegate.paint(painter, option, p.card_model.index(0, 0))
            rest = draw.call_args.args[1]
            self.assertIn("Example", positions)
            before = positions.copy()
            delegate.hover_row = 0
            frames = []
            for progress in (.08, .5, 1.0):
                positions.clear()
                delegate._hover_frame(progress)
                delegate.paint(painter, option, p.card_model.index(0, 0))
                frames.append(draw.call_args.args[1])
                dy = positions["surface"].top() - before["surface"].top()
                self.assertLess(dy, 0)
                for key, rect in before.items():
                    self.assertEqual(positions[key], rect.translated(0, dy), key)
            peak, settled = frames[-2:]
            self.assertLess(peak.top(), settled.top())
            self.assertLess(settled.top(), rest.top())
            self.assertGreater(settled.width(), rest.width())
            delegate.hover_row = -1
            delegate._hover_frame(1.0)
            positions.clear()
            delegate.paint(painter, option, p.card_model.index(0, 0))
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

    def test_no_matches_from_worker_widens_once_and_shows_empty_state(self):
        p = self.panel
        p.entry.setText("missing")
        p.cb_mc.setEditText("1.20.4")
        with patch.object(view.QtCore.QThreadPool, "globalInstance") as pool, \
                patch.object(view, "search_modrinth", return_value=[]), \
                patch("utils.secrets.get_key", return_value=""):
            start = pool.return_value.start
            p.search()
            first = start.call_args.args[0]
            self.assertEqual(first.mc_version, "1.20.4")
            first.run()
            retry = start.call_args.args[0]
            self.assertEqual(retry.mc_version, "")
            retry.run()
            self.assertEqual(start.call_count, 2)
        self.assertIs(p.stack.currentWidget(), p.placeholder)
        self.assertIn("没有找到", p.placeholder.message.text())
        self.assertTrue(p.btn.isEnabled())
        self.assertFalse(p.search_bar.shown())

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
