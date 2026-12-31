"""本地 JAR 识别与 Qt 搜索卡片、筛选和项目详情的联动。"""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))


def setUpModule():
    global app, view, ident, fx, LIGHT_THEME, DARK_THEME, config
    from _testcfg import install_qt_autorelease, use_temp_config
    config = use_temp_config("mctool-qt-identity-")
    os.environ.update(QT_QPA_PLATFORM="offscreen", MCTOOL_LANG="zh")
    from core import mod_identify as ident
    from ui import qt_big_view as view
    from utils import fx
    from utils.theme import LIGHT_THEME, DARK_THEME
    app = view.QtWidgets.QApplication.instance() or view.QtWidgets.QApplication([])
    install_qt_autorelease()


class SearchIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(fx.set_level, fx.current())
        fx.set_level("off")
        self.pool = self.enterContext(patch.object(view.QtCore.QThreadPool, "globalInstance"))
        self.start = self.pool.return_value.start
        self.path = str(config.parent / "changed-name.jar")
        self.dialog = view.OnlineSearchDialog("Example", "Example", "6.3.8", "modid",
                                               LIGHT_THEME, jar_path=self.path,
                                               env={"mc": "1.20.1", "loader": "forge"})
        self.addCleanup(self.dialog.close)
        self.dialog._auto_searched = True
        self.dialog.show()
        app.processEvents()
        self.hit = dict(source="modrinth", title="Actual", project_id="pid",
                        matched_filename="<b>release.jar", matched_file_id="ver",
                        matched_version="6.3.9", matched_loaders=["forge"],
                        matched_games=["1.20.1"], categories=["forge", "fabric"],
                        declared_versions=(("Fabric", "6.3.8"), ("Forge", "6.3.9")),
                        project_data={"id": "pid", "body": "# Correct description"})

    def test_jar_then_manual_keyword_then_original_query(self):
        p = self.dialog
        with patch.object(ident, "search_projects", return_value=([], [])) as search:
            with view.QtCore.QSignalBlocker(p.cb_mc):
                p.cb_mc.setCurrentIndex(0)
            for query, path in (("Example", self.path), ("Another", ""), ("Example", self.path)):
                p.entry.setText(query)
                p.search()
                task = self.start.call_args.args[0]
                self.assertEqual(task.jar_path, path)
                task.run()
                self.assertEqual(search.call_args.kwargs["jar_path"], path)
                self.assertFalse(p._searching)

    def test_exact_label_declared_versions_and_later_version_are_distinct(self):
        p = self.dialog

        def identify(*args, **kwargs):
            kwargs["progress"]("Modrinth 6.3.9")
            self.assertEqual(p.placeholder.message.text(), "Modrinth 6.3.9")
            return ident.rank_results([self.hit], "", ""), ["CurseForge offline"]

        with patch.object(ident, "search_projects", side_effect=identify):
            p.search()
            task = self.start.call_args.args[0]
            task.run()
        self.assertEqual(p._sel_row, -1)
        self.assertFalse(p.btn_detail.isEnabled())
        self.assertIn("包内版本 6.3.8", p.context_label.text())
        card = p.card_store.at(0)
        self.assertEqual(card.status, "精确匹配")
        self.assertIn("发布版本 6.3.9", card.subtitle)
        self.assertIn("Forge", card.tags)
        self.assertNotIn("Fabric", card.tags)
        tip = p.card_model.index(0, 0).data(view.QtCore.Qt.ToolTipRole)
        self.assertIn("Fabric 6.3.8 · Forge 6.3.9", tip)
        self.assertIn("ver", tip)
        self.assertIn("&lt;b&gt;", tip)
        self.assertNotIn("<b>", tip)
        task = self.start.call_args.args[0]
        self.assertEqual((task.pid, task.mc_version, task.loader), ("pid", "1.20.1", "forge"))
        with patch.object(view, "fetch_project_latest",
                          return_value=dict(latest_version="6.3.9", download_url="link")):
            task.run()
        self.assertFalse(p.model.rows[0]["updatable"])
        self.assertEqual(card.version_text(), "最新 6.3.9")
        self.assertIn("CurseForge offline", p.status.text())
        self.assertIn("声明不同", p.status.text())
        p.set_theme(DARK_THEME)
        self.assertEqual(card.dot_color(DARK_THEME), DARK_THEME["ok_fg"])
        p._on_version(p._search_gen, 0, "6.4.1", "link")
        self.assertIn("↑", card.version_text())
        p._on_version(p._search_gen, 0, "", "", "no_match")
        self.assertFalse(p.model.rows[0]["updatable"])
        self.assertEqual(card.status, "精确匹配")
        self.assertIn("没有可用版本", card.version_text())

    def test_only_correct_project_metadata_is_reused(self):
        p = self.dialog
        p._on_results([self.hit], "", "")
        self.start.reset_mock()
        p.cards.doubleClicked.emit(p.card_model.index(0, 0))
        page = p._project
        self.assertEqual(page.pending, {"project"})
        app.processEvents()
        self.start.assert_not_called()
        self.assertIn("Correct description", page.body.toPlainText())
        self.assertIn("发布版本 6.3.9", page.note.text())
        page.back_button.click()
        p._on_results([self.hit | {"project_id": "different"}], "", "")
        self.start.reset_mock()
        p.cards.doubleClicked.emit(p.card_model.index(0, 0))
        self.assertEqual(self.start.call_args.args[0].fetch.args, ("different",))

    def test_new_file_check_cannot_resurrect_an_old_match(self):
        p = self.dialog
        p._on_results([self.hit], "", "")
        generation = p._search_gen
        p.search()
        p._on_error("JAR changed")
        p._on_version(generation, 0, "10", "old-url")
        self.assertFalse(p.model.rows)
        self.assertFalse(p.card_store.order)
        self.assertFalse(p.btn_dl.isEnabled())
        self.assertIn("JAR changed", p.placeholder.message.text())

    def initial(self, hits, before_reply=None):
        panel = self.dialog
        panel._auto_searched = False
        panel._initial_lookup()
        task = self.start.call_args.args[0]
        self.assertEqual(task.jar_path, self.path)
        if before_reply:
            before_reply()
        with patch.object(ident, "search_projects", return_value=(ident.rank_results(hits, "", ""), [])):
            task.run()
        app.processEvents()
        return panel

    def test_first_lookup_leaves_both_platforms_selectable_and_preserves_results(self):
        cf = dict(title="Other", source="curseforge", project_id=10, matched_file_id=24)
        p = self.initial([cf, self.hit])
        self.assertIsNone(p._project)
        self.assertEqual(p._sel_row, -1)
        self.assertEqual({r["source"] for r in p.model.rows}, {"curseforge", "modrinth"})
        row = next(i for i, r in enumerate(p.model.rows) if r["source"] == "modrinth")
        p.cards.doubleClicked.emit(p.card_model.index(row, 0))
        app.processEvents()
        page = p._project
        self.assertEqual(page.pid, "pid")
        self.assertIn("Correct description", page.body.toPlainText())
        self.assertEqual(page.filters, ("1.20.1", "forge"))
        self.assertEqual(p._current()["project_id"], "pid")
        page.back_button.click()
        p.hide()
        p.show()
        app.processEvents()
        self.assertIsNone(p._project)
        self.assertEqual(p.model.rowCount(), 2)
        self.assertEqual(p._current()["project_id"], "pid")
        self.assertTrue(p.btn_detail.isEnabled())
        self.assertEqual(sum(isinstance(c.args[0], view._SearchTask) for c in self.start.call_args_list), 1)

    def test_verified_curseforge_uses_embedded_file_without_browser_or_modrinth(self):
        cf = dict(title="Test", project_id=912, source="curseforge", author="user",
                  matched_file_id=319, matched_filename="<b>confirmed.jar", matched_version="1.2.3",
                  matched_games=["NeoForge", "1.21.1"])
        with patch.object(view.webbrowser, "open") as browser:
            p = self.initial([cf])
            self.assertIsNone(p._project)
            p.cards.doubleClicked.emit(p.card_model.index(0, 0))
            self.assertEqual(p._project.pid, 912)
            self.assertFalse(p._project.pending)
            self.assertIn("<b>confirmed.jar", p._project.body.toPlainText())
            self.assertIn("1.21.1", p._project.body.toPlainText())
            self.assertFalse(p._project.tabs.tabBar().isVisible())
            p._project.back_button.click()
            self.assertTrue(p.btn_detail.isEnabled())
            p.btn_detail.click()
            self.assertEqual(p._project.pid, 912)
            browser.assert_not_called()

    def test_non_exact_ambiguous_or_invalid_projects_stay_on_results(self):
        other = self.hit | {"project_id": "different", "project_data": None}
        for hits in ([dict(title="Example", project_id="a", metadata_match=True)],
                     [self.hit, other], [self.hit | {"project_id": "different"}],
                     [self.hit | {"matched_file_id": "invalid/file"}],
                     [dict(title="Example", source="curseforge", project_id=120, matched_file_id=-1)],
                     [dict(title="Example", project_id="a", match_kind="exact")]):
            p = self.initial(hits)
            self.assertIsNone(p._project)
            self.assertEqual(p._sel_row, -1)

    def test_user_actions_during_lookup_never_trigger_navigation(self):
        p = self.dialog
        for action in (lambda: p.entry.setText("changed"), p.hide,
                       lambda: p.cb_loader.setCurrentIndex(p.cb_loader.findData("fabric"))):
            p.entry.setText("Example")
            p.show()
            self.initial([self.hit], action)
            self.assertIsNone(p._project)
        self.assertTrue(p._searching)
        p._on_results([self.hit], "", "Example")
        self.assertIsNone(p._project)

    def test_unsent_edits_before_first_frame_do_not_start_search(self):
        p = self.dialog
        p.hide()
        p._auto_searched = False
        self.start.reset_mock()
        p.show()
        p.entry.setText("user input")
        app.processEvents()
        self.start.assert_not_called()
        p.btn.click()
        task = self.start.call_args.args[0]
        self.assertEqual((task.query, task.jar_path), ("user input", ""))
        self.assertIsNone(p._project)

    def test_late_reply_cannot_steal_focus_from_new_detail(self):
        fx.set_level("standard")
        win = view.QtBigView(["first.jar", "second.jar"], True, "", "mods", DARK_THEME, online_tags=False)
        self.addCleanup(win.close)
        win.show()
        app.processEvents()
        first = win._open_detail(0, online=True)._search_panel
        first._initial_lookup()
        old = self.start.call_args.args[0]
        win.pages.back()
        second = win._open_detail(1, online=True)._search_panel
        second._initial_lookup()
        new = self.start.call_args.args[0]
        with patch.object(ident, "search_projects", return_value=(ident.rank_results([self.hit], "", ""), [])):
            old.run()
            self.assertIsNone(first._project)
            self.assertIsNone(second._project)
            self.assertIs(win.pages.detail._search_panel, second)
            new.run()
            self.assertIsNone(second._project)
            second.cards.doubleClicked.emit(second.card_model.index(0, 0))
            self.assertEqual(second._project.pid, "pid")
        self.assertTrue(win.pages.reveal.isVisible())
        self.assertFalse(second.entrance.isVisible())
        win.pages.finish()
        app.processEvents()
        self.assertIn("Correct description", second._project.body.toPlainText())
        win.pages._escape()
        self.assertIsNone(second._project)
        self.assertEqual(second._sel_row, 0)
        win.pages._escape()
        win.pages.finish()
        self.assertEqual(win.pages.count(), 1)

    def test_cached_description_replaces_loading_snapshot_during_slide(self):
        fx.set_level("standard")
        p = self.dialog
        p._auto_searched = False
        p._initial_lookup()
        task = self.start.call_args.args[0]
        with patch.object(ident, "search_projects", return_value=(ident.rank_results([self.hit], "", ""), [])):
            task.run()
        self.assertIsNone(p._project)
        p.cards.doubleClicked.emit(p.card_model.index(0, 0))
        before = p.entrance.snapshot
        self.assertIsNotNone(before)
        app.processEvents()
        self.assertIn("Correct description", p._project.body.toPlainText())
        self.assertIsNot(p.entrance.snapshot, before)
        self.assertIsNotNone(p.entrance.snapshot)
        self.assertNotEqual(p.entrance.snapshot.toImage(), before.toImage())

    def test_online_tab_starts_once_and_local_details_do_not_use_network(self):
        item = view.Entry(self.path)
        host = view.DetailDialog(item, LIGHT_THEME, None)
        self.addCleanup(host.close)
        host.show()
        app.processEvents()
        self.start.assert_not_called()
        host.tabs.setCurrentIndex(1)
        app.processEvents()
        task = self.start.call_args.args[0]
        with patch.object(ident, "search_projects", return_value=(ident.rank_results([self.hit], "", ""), [])):
            task.run()
        p = host._search_panel
        self.assertIsNone(p._project)
        self.assertTrue(host.tabs.tabBar().isVisible())
        p.cards.doubleClicked.emit(p.card_model.index(0, 0))
        self.assertIsNotNone(p._project)
        self.assertTrue(host.tabs.tabBar().isHidden())
        p._project.close()
        self.assertTrue(host.tabs.tabBar().isVisible())
        host.tabs.setCurrentIndex(0)
        host.tabs.setCurrentIndex(1)
        app.processEvents()
        self.assertIsNone(p._project)

    def _right_click(self, win, row=0):
        from PySide6.QtTest import QTest
        point = win.cards.visualRect(win.card_model.index(row, 0)).center()
        QTest.mouseClick(win.cards.viewport(), view.QtCore.Qt.RightButton, pos=point)
        app.processEvents()
        return win.pages.detail

    def test_right_click_match_is_a_separate_tab_and_search_can_choose_curseforge(self):
        win = view.QtBigView([self.path], True, "", "mods", LIGHT_THEME, online_tags=False)
        self.addCleanup(win.close)
        win.show()
        app.processEvents()
        item = win.store.at(0)
        item.status = "✅ 存在"
        self.start.reset_mock()
        with patch.object(win._matches, "lookup", return_value=self.hit | {"match_kind": "exact"}) as get:
            detail = self._right_click(win)
        get.assert_called_once_with(self.path)
        self.assertIs(detail.tabs.currentWidget(), detail.matched_page)
        self.assertNotIn("_search_panel", detail.__dict__)
        self.assertIn("Correct description", detail.matched_page.body.toPlainText())
        self.assertFalse(item.checked)
        self.start.assert_not_called()
        detail.tabs.setCurrentIndex(0)
        self.assertEqual(detail.path_field.text(), self.path)
        self.start.assert_not_called()
        detail.tabs.setCurrentIndex(1)
        app.processEvents()
        p = detail._search_panel
        self.assertTrue(p._searching)
        task = self.start.call_args.args[0]
        cf = dict(title="Other", source="curseforge", project_id=10, matched_file_id=24,
                  project_url="https://www.curseforge.com/minecraft/mc-mods/other")
        with patch.object(ident, "search_projects", return_value=(ident.rank_results([self.hit, cf], "", ""), [])):
            task.run()
        self.assertIsNone(p._project)
        row = next(i for i, r in enumerate(p.model.rows) if r["source"] == "curseforge")
        p.cards.clicked.emit(p.card_model.index(row, 0))
        with patch.object(view.webbrowser, "open") as browse:
            p.btn_page.click()
            browse.assert_called_once_with(cf["project_url"])
        p.btn_detail.click()
        self.assertEqual(p._project.source, "curseforge")
        win.pages._escape()
        self.assertIsNone(p._project)
        detail.tabs.setCurrentIndex(2)
        self.assertEqual(detail.matched_page.pid, "pid")
        win.pages._escape()
        self.assertIsNone(win.pages.detail)
        self.assertFalse(item.checked)

    def test_late_match_does_not_change_open_page_and_disabled_matching_is_local(self):
        win = view.QtBigView([self.path], True, "", "mods", LIGHT_THEME, online_tags=False,
                             card_matching=False)
        self.addCleanup(win.close)
        win.show()
        app.processEvents()
        self.assertIsNone(win._matches)
        win.store.at(0).status = "✅ 存在"
        self.assertIsNone(self._right_click(win).matched_page)
        win.set_card_matching(True)
        matcher = win._matches
        with patch.object(matcher, "lookup", return_value=self.hit | {"match_kind": "exact"}):
            app.processEvents()
            self.assertEqual(win.pages.detail.tabs.currentIndex(), 0)
            win.pages.back()
            win._on_card_double(win.card_model.index(0, 0))
            self.assertIsNone(win.pages.detail.matched_page)
            win.pages.back()
            win.set_card_matching(False)
            self.assertTrue(matcher._cancel.is_set())
            self.assertIsNone(self._right_click(win).matched_page)

    def test_diff_uses_real_jar_for_exact_curseforge_and_config_never_matches(self):
        from ui.qt_diff_view import QtDiffView
        diff = QtDiffView([("changed.jar", "新增", "", "1", "note", "", "", "", self.path)], DARK_THEME)
        self.addCleanup(diff.close)
        diff.show()
        app.processEvents()
        hit = dict(title="CF", source="curseforge", project_id=10, matched_file_id=24, match_kind="exact")
        with patch.object(diff._matches, "lookup", return_value=hit) as get:
            detail = self._right_click(diff)
        get.assert_called_once_with(self.path)
        self.assertEqual(detail.matched_page.source, "curseforge")
        self.assertFalse(detail.matched_page.pending)
        self.assertEqual(diff.store.at(0).path, "note")
        self.assertTrue(diff.store.at(0).checked)
        matcher = diff._matches
        diff.close()
        self.assertTrue(matcher._cancel.is_set())
        cfg = view.QtBigView([self.path], False, "", "cfg", DARK_THEME)
        self.addCleanup(cfg.close)
        cfg.show()
        app.processEvents()
        self.assertIsNone(cfg._matches)

    def test_relative_entry_before_background_scan(self):
        it = view.Entry("unscanned-fabric-1.2.3.jar")
        folder = config.parent / "mods"
        dialog = view.DetailDialog(it, DARK_THEME, None, mods_dir=folder)
        self.addCleanup(dialog.close)
        self.assertEqual(dialog._search_panel._jar_path, str(folder / it.name))
        self.assertEqual(dialog._search_panel.entry.text(), "unscanned")


if __name__ == "__main__":
    unittest.main()
