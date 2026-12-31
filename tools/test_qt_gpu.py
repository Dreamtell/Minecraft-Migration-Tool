"""默认用离屏平台验证回退。MCTOOL_TEST_UI_GPU=1 时验收 Windows 实际合成与输入。"""
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

DESKTOP = os.getenv("MCTOOL_TEST_UI_GPU") == "1"
os.environ["QT_QPA_PLATFORM"] = "windows" if DESKTOP else "offscreen"
os.environ["MCTOOL_LANG"] = "zh"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))
from _testcfg import install_qt_autorelease, use_temp_config

CFG = use_temp_config("mctool-ui-gpu-")
os.environ["MCTOOL_SECRET_FILE"] = str(CFG.with_name("secret.json"))
install_qt_autorelease()

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from PySide6.QtTest import QTest
from core import config_schema
from ui import qt_gpu as gpu
from ui.qt_main import chunk_page, history, settings, theme_transition, window
from utils.theme import DARK_THEME

APP = W.QApplication.instance() or W.QApplication([])
FEATURES = ("CARD", "HISTORY", "VIDEO", "MAP", "ANIMATION", "LOG")


def pump(ms=60):
    loop = C.QEventLoop()
    C.QTimer.singleShot(ms, loop.quit)
    loop.exec()


def wheel(target, angle):
    pos = C.QPointF(50, 85)
    APP.sendEvent(target, G.QWheelEvent(pos, target.mapToGlobal(pos), C.QPoint(), C.QPoint(0, angle),
                                       C.Qt.NoButton, C.Qt.NoModifier, C.Qt.NoScrollPhase, False))


class GpuTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        for name in (*FEATURES, "UI"):
            os.environ.pop(f"MCTOOL_{name}_GPU", None)
        for name in ("QT_OPENGL", "QT_QUICK_BACKEND", "QT_WIDGETS_RHI", "QT_WIDGETS_RHI_BACKEND"):
            os.environ.pop(name, None)
        CFG.write_text(json.dumps(dict(language="zh", theme="dark", fx_level="full", ui_gpu="on",
                                       net_float_on=False, sfx_on=False, toast_on=False)), encoding="utf-8")
        gpu._startup_mode.cache_clear()
        self.addCleanup(gpu._startup_mode.cache_clear)

    def own(self, widget):
        self.addCleanup(widget.deleteLater)
        if isinstance(widget, window.QtMainWindow):
            self.addCleanup(widget._close_session_log)
        self.addCleanup(widget.hide)
        widget.setAttribute(C.Qt.WA_ShowWithoutActivating)
        return widget

    def test_defaults_and_overrides(self):
        with patch.object(G.QGuiApplication, "platformName", return_value="windows"):
            for invalid in (None, [], {}, "enabled", False):
                self.assertEqual(config_schema.normalize_ui_gpu(invalid), "auto")
            CFG.write_text("{}", encoding="utf-8")
            self.assertEqual({k for k in FEATURES if gpu.enabled(k)}, set(FEATURES[:4]))
            self.assertTrue(gpu.enabled("ANIMATION", allow_auto=True))
            with patch.dict(os.environ, MCTOOL_ANIMATION_GPU="0"):
                self.assertFalse(gpu.enabled("ANIMATION", allow_auto=True))
            os.environ["MCTOOL_UI_GPU"] = "0"
            self.assertFalse(any(map(gpu.enabled, FEATURES)))
            self.assertFalse(gpu.enabled("ANIMATION", allow_auto=True))
            os.environ["MCTOOL_UI_GPU"] = "1"
            self.assertTrue(all(map(gpu.enabled, FEATURES)))
            for key in FEATURES:
                with patch.dict(os.environ, {f"MCTOOL_{key}_GPU": "0"}):
                    self.assertFalse(gpu.enabled(key))
            with patch.dict(os.environ, QT_WIDGETS_RHI="1", QT_WIDGETS_RHI_BACKEND="d3d11"):
                self.assertFalse(gpu.enabled("MAP"))
                self.assertTrue(gpu.enabled("CARD"))
            for backend in ("QT_OPENGL", "QT_QUICK_BACKEND"):
                with patch.dict(os.environ, {backend: "software"}):
                    self.assertFalse(any(map(gpu.enabled, FEATURES)))
        for platform in ("offscreen", "minimal"):
            with patch.object(G.QGuiApplication, "platformName", return_value=platform):
                self.assertFalse(any(map(gpu.enabled, FEATURES)))

    def test_settings_persist_on_restart(self):
        self.assertEqual(gpu._startup_mode(), "on")
        win = self.own(window.QtMainWindow())
        dialog = self.own(settings.SettingsDialog(win, win.config))
        self.assertFalse(hasattr(dialog, "pyside_switch"))
        self.assertFalse(hasattr(dialog, "backend_seg"))
        self.assertTrue(dialog.match_switch.isChecked())
        dialog.match_switch.toggle()
        self.assertFalse(win.config["card_matching"])
        self.assertEqual(dialog.gpu_seg.value(), "on")
        dialog.gpu_seg.setValue("off", emit=True)
        self.assertEqual(dialog.values()["ui_gpu"], "off")
        saved = json.loads(CFG.read_text(encoding="utf-8"))
        self.assertEqual(saved["ui_gpu"], "off")
        self.assertFalse(saved["card_matching"])
        self.assertNotIn("main_window_backend", saved)
        self.assertNotIn("qt_enabled", saved)
        self.assertEqual(gpu._startup_mode(), "on")
        gpu._startup_mode.cache_clear()
        self.assertEqual(gpu._startup_mode(), "off")
        with patch.object(gpu, "_supported") as probe:
            self.assertIsNone(self.own(chunk_page.ChunkPreview()).canvas)
            self.assertIsNone(win.log_text.motion.video.layer)
            probe.assert_not_called()

    def test_rejects_software_gles_and_old_versions(self):
        context = Mock()
        context.isOpenGLES.return_value = False
        context.format.return_value.version.return_value = (3, 3)
        for renderer in ("", "llvmpipe", "SoftPipe", "GDI Generic", "SwiftShader", "Software"):
            self.assertFalse(gpu._hardware(context, renderer))
        self.assertTrue(gpu._hardware(context, "Desktop GL"))
        context.isOpenGLES.return_value = True
        self.assertFalse(gpu._hardware(context, "Desktop GL"))
        context.isOpenGLES.return_value = False
        context.format.return_value.version.return_value = (3, 2)
        self.assertFalse(gpu._hardware(context, "Desktop GL"))

    def test_probe_or_import_failure_keeps_map_and_input(self):
        with patch.object(gpu, "enabled", return_value=True), patch.object(gpu, "trace_exc") as report:
            with patch.object(gpu, "_supported", return_value=False):
                self.assertIsNone(self.own(chunk_page.ChunkPreview()).canvas)
            with patch.object(gpu, "_supported", side_effect=RuntimeError("no context")):
                self.assertIsNone(self.own(chunk_page.ChunkPreview()).canvas)
            with patch.object(gpu, "_supported", return_value=True), patch.dict(sys.modules, {"ui.qt_gl_canvas": None}):
                view = self.own(chunk_page.ChunkPreview())
                self.assertIsNone(view.canvas)
            self.assertEqual(report.call_count, 2)
        view.resize(340, 250)
        view.show()
        self.assertFalse(view.grab().isNull())
        old = view._scale
        wheel(view, 120)
        self.assertLess(view._scale, old)

    def test_history_tiles_bounded_and_invalidated(self):
        delegate = history.HistoryCardDelegate(lambda: DARK_THEME)
        delegate.set_records([{"time": str(i)} for i in range(60)])
        for row in range(60):
            delegate.row_tile(row, 300, 1.25, False)
        self.assertLessEqual(len(delegate._tiles), 40)
        last = delegate.row_tile(59, 300, 1.25, False)
        self.assertEqual(last.cacheKey(), delegate.row_tile(59, 300, 1.25, False).cacheKey())
        self.assertNotEqual(last.cacheKey(), delegate.row_tile(59, 300, 1.25, True).cacheKey())
        delegate.set_records([])
        self.assertFalse(delegate._tiles)

    def test_card_window_survives_warmup_and_first_detail(self):
        from PySide6.QtTest import QSignalSpy
        from ui import qt_big_view as big
        from ui.qt_diff_view import QtDiffView

        self.enterContext(patch.object(big.fx, "anim_scale", return_value=1.))
        self.enterContext(patch.object(big.DetailStack, "_detail_warmed", False))
        self.enterContext(patch.object(big.OnlineSearchDialog, "_auto_searched", True, create=True))
        entries = [("one.jar", "新增", "one.jar", "1", "", "", "", "", "")]
        for cls in (big.QtBigView, QtDiffView):
            with self.subTest(window=cls.__name__):
                if cls is big.QtBigView:
                    win = self.own(cls(["one.jar"], True, "", "mods", DARK_THEME, online_tags=False))
                else:
                    win = self.own(cls(entries, DARK_THEME))
                win.show()
                handle = win.winId()
                visibility = QSignalSpy(win.windowHandle().visibleChanged)
                pages = win.pages
                original = win.findChild(big.PageEntrance)
                self.assertIsNotNone(original)
                # 首个窗口预热，之后的窗口不预热，直接创建第一个真实详情。
                if cls is big.QtBigView:
                    pages._warm_detail()
                    self.assertTrue(pages._detail_warmed)
                    self.assertEqual(win.winId(), handle)
                self.assertIsNone(pages.detail)
                for _ in range(2):
                    page = pages.open_item(0, None)
                    pages.finish()
                    self.assertEqual(win.winId(), handle)
                    self.assertIs(page.entrance, original)
                    page.tabs.setCurrentIndex(1)
                    self.assertIs(original.target, page._search_tab)
                    if DESKTOP:
                        self.assertTrue(gpu.active(original.canvas))
                        self.assertTrue(original.canvas.isValid())
                    pages.back()
                    pages.finish()
                    C.QCoreApplication.sendPostedEvents(None, C.QEvent.DeferredDelete)
                    self.assertTrue(original.isHidden())
                    self.assertIsNone(original.target)
                    self.assertIsNone(original.snapshot)
                    self.assertTrue(win.cards.isVisible())
                    self.assertEqual(win.winId(), handle)
                    self.assertEqual(visibility.count(), 0)
                # 正在切页时直接关闭窗口，同样要释放快照和对页内控件的引用。
                pages.open_item(0, None)
                pages.finish()
                pages.detail.tabs.setCurrentIndex(1)
                self.assertIsNotNone(original.snapshot)
                win.close()
                self.assertIsNone(original.target)
                self.assertIsNone(original.snapshot)

        config = self.own(big.QtBigView(["a.cfg"], False, "", "config", DARK_THEME, online_tags=False))
        self.assertIsNone(config.findChild(big.PageEntrance))

    def test_settings_background_is_static_and_does_not_need_canvas(self):
        win = self.own(window.QtMainWindow())
        dialog = self.own(settings.SettingsDialog(win, win.config))
        dialog.show()
        pump(60)
        self.assertFalse(hasattr(dialog, "_bg_canvas"))
        self.assertFalse(hasattr(dialog, "_bg_timer"))
        self.assertFalse(dialog._raster_background().isNull())
        dialog._live({"fx_level": "off"})
        self.assertFalse(hasattr(dialog, "_bg_timer"))
        dialog._live({"fx_level": "standard"})
        self.assertFalse(hasattr(dialog, "_bg_timer"))

    def test_settings_page_slide_remains_widget_backed(self):
        win = self.own(window.QtMainWindow())
        dialog = self.own(settings.SettingsDialog(win, win.config))
        dialog.show()
        pump(60)
        with patch.object(settings.fx, "anim_scale", return_value=1):
            dialog._tabs.setCurrentIndex(1)
            slide = dialog._page_slide
            self.assertTrue(slide.isVisible())
            self.assertIs(slide.parentWidget(), dialog)
            self.assertIsNotNone(slide.pix)
            self.assertFalse(hasattr(dialog, "_bg_timer"))

    @unittest.skipUnless(DESKTOP, "需要 Windows 桌面 OpenGL")
    def test_map_hardware_resize_and_failure(self):
        view = self.own(chunk_page.ChunkPreview())
        view.resize(410, 280)
        view.show()
        pump()
        canvas = view.canvas
        self.assertTrue(gpu.active(canvas))
        self.assertTrue(canvas.isValid())
        self.assertTrue(canvas.testAttribute(C.Qt.WA_TransparentForMouseEvents))
        view.resize(520, 300)
        pump()
        self.assertEqual(canvas.geometry(), view.rect())
        self.assertFalse(canvas.grabFramebuffer().isNull())
        old = view._scale
        wheel(view, 120)
        self.assertLess(view._scale, old)
        canvas.fail()
        pump()
        self.assertTrue(canvas.isHidden())
        self.assertFalse(gpu.active(canvas))
        with patch.object(view, "draw_content", wraps=view.draw_content) as draw:
            self.assertFalse(view.grab().isNull())
            draw.assert_called()
        QTest.keyClick(view, C.Qt.Key_Minus)
        self.assertGreater(view._scale, old / 1.07)

    @unittest.skipUnless(DESKTOP, "需要 Windows 桌面 OpenGL")
    def test_log_reuses_tiles_and_releases_on_selection_or_stop(self):
        win = self.own(window.QtMainWindow())
        win.show()
        pump()
        win._clear_log()
        with patch.object(window.fx, "anim_scale", return_value=0):
            for i in range(90):
                win.log(f"正文 {i}")
        log = win.log_text
        bar, motion = log.verticalScrollBar(), log.motion
        bar.setValue(328)
        pump()
        revision = log.document().revision()
        log._sw_active = True
        log._sw_cur = 328.0
        self.assertTrue(motion.refresh())
        pump()
        keys = {top: tile.cacheKey() for top, tile in motion.tiles.items()}
        self.assertTrue(keys)
        log._sw_cur = 332.5
        bar.setValue(round(log._sw_cur))
        pump()
        self.assertTrue(motion.active())
        self.assertTrue(all(motion.tiles[top].cacheKey() == key for top, key in keys.items()))
        self.assertEqual(log.document().revision(), revision)
        # 连滚改变落点。中途复用旧分片，临停时按最终落点对齐字形。
        log._sw_remaining = .08
        log._sw_target = 349.
        log._sw_cur = 334.
        bar.setValue(334)
        pump()
        self.assertTrue(all(motion.tiles[top].cacheKey() == key for top, key in keys.items()))
        log._sw_cur = 348.5
        bar.setValue(round(log._sw_cur))
        pump()
        self.assertEqual(motion.phase, 349 * log.viewport().devicePixelRatioF() % 1)
        log.setTextCursor(log.document().find("正文 24"))
        self.assertFalse(motion.active())
        self.assertFalse(motion.refresh())
        self.assertFalse(motion.tiles)
        log._sw_cancel()
        log.moveCursor(G.QTextCursor.End)
        win._log_fade_recent = []
        with patch.object(window.fx, "anim_scale", return_value=1):
            win.log("彩色文字", "ERROR")
        anim, = win._log_fade_anims
        anim.setCurrentTime(45)
        self.assertTrue(motion.active())
        anim.setCurrentTime(anim.duration())
        self.assertFalse(motion.active())
        self.assertIn("彩色文字", log.toPlainText())

    @unittest.skipUnless(DESKTOP, "需要 Windows 桌面 OpenGL")
    def test_theme_mask_draws_both_colors_and_feathers_the_edge(self):
        win = self.own(W.QWidget())
        win.resize(240, 160)
        surface = theme_transition._RevealSurface(win)
        surface.setGeometry(win.rect())
        win.show()
        dpr = win.devicePixelRatioF()
        old, new = G.QPixmap(win.size() * dpr), G.QPixmap(win.size() * dpr)
        for image, color in ((old, C.Qt.red), (new, C.Qt.blue)):
            image.setDevicePixelRatio(dpr)
            image.fill(color)
        surface._reveal = dict(old=old, new=new, cx=80, cy=80, r=60)
        surface.show()
        pump()
        frame = surface.canvas.grabFramebuffer()
        self.assertEqual(frame.pixelColor(round(80 * dpr), round(80 * dpr)), G.QColor(C.Qt.blue))
        self.assertEqual(frame.pixelColor(0, 0), G.QColor(C.Qt.red))
        edge = frame.pixelColor(round(136 * dpr), round(80 * dpr))
        self.assertGreater(min(edge.red(), edge.blue()), 30)
        self.assertEqual(edge.alpha(), 255)

    @unittest.skipUnless(DESKTOP, "需要 Windows 桌面 OpenGL")
    def test_theme_surface_reuses_canvas_and_releases_shots(self):
        win = self.own(window.QtMainWindow())
        win.show()
        pump()
        surface = win._theme_surface
        with patch.object(theme_transition.fx, "anim_scale", return_value=1):
            for _ in range(2):
                self.assertTrue(theme_transition.play(win, win.grab()))
                self.assertTrue(surface.isVisible())
                self.assertTrue(gpu.active(surface.canvas))
                theme_transition.cancel(win)
                self.assertTrue(surface.isHidden())
                self.assertIsNone(surface._reveal)

    @unittest.skipUnless(DESKTOP, "需要 Windows 桌面 Qt Quick")
    def test_history_hit_test_zoom_filter_and_fallback(self):
        parent = self.own(W.QMainWindow())
        parent.theme = DARK_THEME
        rows = [dict(id=str(i), source=f"example-{i}", target="new", time=str(i)) for i in range(70)]
        with patch.object(history.history_store, "list_records", return_value=rows):
            dlg = self.own(history.HistoryDialog(parent))
        dlg.show()
        pump(350)
        view = dlg.list_widget
        surface = view.surface
        self.assertTrue(surface.widget.isVisible())
        self.assertTrue(surface.keys)
        wheel(surface.scene, -120)
        pump(350)
        self.assertFalse(view._sw_busy())
        self.assertEqual(view.verticalScrollBar().value(), view.wheel_px())
        view.verticalScrollBar().setValue(700)
        point = C.QPoint(30, 133)
        row = view.indexAt(point).row()
        QTest.mouseClick(surface.scene, C.Qt.LeftButton, pos=point)
        self.assertEqual(view.currentRow(), row)
        dlg._toggle_zoom()
        dlg._zoom_transition.finish()
        self.assertFalse(surface.widget.isVisible())
        dlg._toggle_zoom()
        dlg._zoom_transition.finish()
        self.assertTrue(surface.widget.isVisible())
        dlg.search.setText("example-65")
        pump()
        self.assertEqual(surface.root.property("rowsCount"), 1)
        self.assertEqual(set(surface.keys), {0})
        dlg.search.setText("unknown")
        pump()
        self.assertFalse(surface.keys)
        surface.failed()
        self.assertIsNone(view.surface)
        dlg.search.clear()
        pump()
        QTest.keyClick(view, C.Qt.Key_Down)
        self.assertEqual(view.currentRow(), 1)


if __name__ == "__main__":
    unittest.main()
