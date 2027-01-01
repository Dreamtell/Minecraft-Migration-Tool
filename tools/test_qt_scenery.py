"""窗口插画只使用闲置空间。验证换肤、切换媒体和显示真实内容时的行为。"""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))


def setUpModule():
    global app, cfg, QtCore, QtWidgets, Scenery, DARK_THEME, LIGHT_THEME
    from _testcfg import install_qt_autorelease, use_temp_config
    cfg = use_temp_config("mctool-scenery-")
    cfg.write_text('{"language":"zh","theme":"dark","net_float_on":false,"fx_level":"off"}',
                   encoding="utf-8")
    os.environ.update(QT_QPA_PLATFORM="offscreen", MCTOOL_LANG="zh",
                      MCTOOL_SECRET_FILE=str(cfg.with_name("secret.json")))
    install_qt_autorelease()
    from PySide6 import QtCore, QtWidgets
    from ui.qt_scenery import Scenery
    from utils.theme import DARK_THEME, LIGHT_THEME
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class SceneryTests(unittest.TestCase):
    def test_artwork_has_distinct_day_and_night_and_fades_into_window(self):
        from ui.window_art import _SCENES, landscape
        seen = set()
        for name in _SCENES:
            for night in (True, False):
                with self.subTest(name=name, night=night):
                    art = landscape(name, night, 210)
                    self.assertIs(art, landscape(name, night, 210))
                    alpha = art.getchannel("A")
                    x0, _, x1, y1 = alpha.getbbox()
                    self.assertGreater(x0, 0)
                    self.assertLess(x1, art.width)
                    self.assertLess(y1, art.height)
                    self.assertEqual(alpha.getextrema(), (0, 255))
                    pixels = art.tobytes()
                    self.assertTrue(pixels not in seen, "场景与另一幅原画相同")
                    seen.add(pixels)

    def test_shrinking_keeps_subject_proportions_then_yields(self):
        from ui.window_art import WIDTH, HEIGHT, fit_scene
        for w, h in [(1300, 48), (240, 60), (100, 120), (115, 26)]:
            span, (x, y) = fit_scene(w, h)
            self.assertLessEqual(x, w)
            self.assertLessEqual(y, h)
            self.assertLessEqual(span, WIDTH)
            self.assertAlmostEqual(x * HEIGHT / span, y, delta=1)
        self.assertIsNone(fit_scene(99, 100))
        self.assertIsNone(fit_scene(500, 25))

    def test_toolbar_is_passive_and_changes_with_theme(self):
        from ui import qt_scenery
        scene = Scenery("camp", DARK_THEME)
        self.addCleanup(scene.deleteLater)
        scene.resize(240, 48)
        self.assertTrue(scene.testAttribute(QtCore.Qt.WA_TransparentForMouseEvents))
        self.assertEqual(scene.focusPolicy(), QtCore.Qt.NoFocus)
        self.assertFalse(scene.findChildren(QtCore.QTimer))
        night = scene.grab().toImage()
        with patch.object(qt_scenery, "landscape", wraps=qt_scenery.landscape) as render:
            self.assertEqual(night, scene.grab().toImage())
            render.assert_not_called()
        scene.set_theme(LIGHT_THEME)
        self.assertNotEqual(night, scene.grab().toImage())
        scene.resize(90, 48)
        with patch.object(qt_scenery, "_image") as image:
            scene.grab()
            image.assert_not_called()

    def test_media_takes_priority_only_on_main_window(self):
        from PIL import Image
        from ui.qt_main import backdrop
        from ui.qt_main.migration import ProgressDialog
        from ui.qt_main.window import QtMainWindow
        # 启动探测会注册 singleShot。保留绑定方法到窗口销毁，避免临时
        # patch 的 lambda 先于 Qt 定时器被回收。
        class OfflineWindow(QtMainWindow):
            def _probe_network(self):
                pass

        win = OfflineWindow()
        self.addCleanup(win.deleteLater)
        self.addCleanup(win._detach_app_event_filter)
        self.addCleanup(win.hide)
        self.addCleanup(win._close_session_log)
        self.addCleanup(backdrop.uninstall, win)
        win.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
        win.show()
        bd = backdrop.install(win, "")
        progress = ProgressDialog(win, 3, 1024, win.theme)
        child = progress.findChild(Scenery)
        app.processEvents()
        right = win.settings_btn.x()
        self.assertTrue(win._main_scene.isVisible())
        picture = cfg.with_name("sample.png")
        Image.new("RGB", (64, 64), "teal").save(picture)
        backdrop.apply_to_all(picture)
        app.processEvents()
        self.assertTrue(win._main_scene.isHidden())
        self.assertFalse(child.isHidden())
        self.assertEqual(right, win.settings_btn.x())
        # 模拟播放器状态，避免依赖编解码器。
        with patch.object(bd, "_start_video", lambda path: setattr(bd, "_video_active", True)):
            backdrop.apply_to_all("sample.mp4")
        self.assertTrue(bd.is_video())
        win._switch_theme(LIGHT_THEME)
        self.assertFalse(child.night)
        self.assertTrue(win._main_scene.isHidden())
        bd._mark_video_failed()
        self.assertTrue(win._main_scene.isVisible())
        self.assertFalse(win._main_scene.night)
        backdrop.apply_to_all(picture)
        backdrop.apply_to_all("")
        self.assertTrue(win._main_scene.isVisible())
        win._switch_theme(DARK_THEME)
        self.assertTrue(child.night)
        self.assertTrue(win._main_scene.night)

    def test_map_placeholder_never_paints_landscape(self):
        from ui import qt_scenery
        from ui.qt_main.chunk_page import ChunkPreview
        for theme in (DARK_THEME, LIGHT_THEME):
            view = ChunkPreview(theme)
            self.addCleanup(view.deleteLater)
            view.resize(840, 600)
            with patch.object(qt_scenery, "_image", wraps=qt_scenery._image) as render:
                empty = view.grab().toImage()
                self.assertFalse(empty.isNull())
                view.set_dimension(cfg.parent, occupancy={})
                self.assertNotEqual(empty, view.grab().toImage())
                render.assert_not_called()

    def test_compact_crash_window_keeps_instructions_in_view(self):
        from ui.qt_main.crash_page import CrashWindow
        win = CrashWindow(None, DARK_THEME)
        self.addCleanup(win.deleteLater)
        self.addCleanup(win.hide)
        win.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
        win.resize(win.minimumSize())
        win.show()
        app.processEvents()
        self.assertEqual(win.scroll.verticalScrollBar().maximum(), 0)
        scene = win.cards[0].findChild(Scenery)
        self.assertLess(scene.height(), scene.maximumHeight())

    def test_search_and_crash_reports_replace_empty_scenery(self):
        from ui.qt_big_view import OnlineSearchDialog
        from ui.qt_main.crash_page import CrashWindow
        search = OnlineSearchDialog("Sample", "Sample", "", "", DARK_THEME)
        self.addCleanup(search.deleteLater)
        self.assertTrue(search.placeholder.scene.night)
        search.set_theme(LIGHT_THEME)
        self.assertFalse(search.placeholder.scene.night)
        search._on_results([{"title": "Sample"}], "", "Sample")
        self.assertIs(search.stack.currentWidget(), search.cards)
        self.assertIsNone(search.cards.findChild(Scenery))
        crash = CrashWindow(None, DARK_THEME)
        self.addCleanup(crash.deleteLater)
        self.assertTrue(crash.cards[0].findChild(Scenery).night)
        crash.set_theme(LIGHT_THEME)
        self.assertFalse(crash.cards[0].findChild(Scenery).night)
        crash._clear_cards()
        crash._add_info("Result", "Details")
        self.assertIsNone(crash.cards[0].findChild(Scenery))


if __name__ == "__main__":
    unittest.main()
