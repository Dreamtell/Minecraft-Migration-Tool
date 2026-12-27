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

    def test_relative_entry_before_background_scan(self):
        it = view.Entry("unscanned-fabric-1.2.3.jar")
        folder = config.parent / "mods"
        dialog = view.DetailDialog(it, DARK_THEME, None, mods_dir=folder)
        self.addCleanup(dialog.close)
        self.assertEqual(dialog._search_panel._jar_path, str(folder / it.name))
        self.assertEqual(dialog._search_panel.entry.text(), "unscanned")


if __name__ == "__main__":
    unittest.main()
