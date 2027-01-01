"""正式卡片滚动。默认离屏。MCTOOL_TEST_CARD_GPU=1 在桌面验证真实 Qt Quick 子窗口。"""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

GPU = os.getenv("MCTOOL_TEST_CARD_GPU") == "1"
if not GPU:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["MCTOOL_LANG"] = "zh"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))
from _testcfg import install_qt_autorelease, use_temp_config

CFG = use_temp_config("mctool-card-surface-")
install_qt_autorelease()
from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from PySide6.QtTest import QTest
from ui.qt_big_view import CARD_H, CARD_MARGIN, QtBigView, OnlineSearchDialog
from ui.qt_diff_view import QtDiffView
from utils.theme import DARK_THEME, LIGHT_THEME

APP = W.QApplication.instance() or W.QApplication([])


def wait(ms):
    loop = C.QEventLoop()
    C.QTimer.singleShot(ms, loop.quit)
    loop.exec()


def wheel(view, angle=-120, pixels=0):
    target = view.surface.scene if view.surface else view.viewport()
    pos = C.QPointF(80, 100)
    APP.sendEvent(target, G.QWheelEvent(pos, target.mapToGlobal(pos),
                  C.QPoint(0, pixels), C.QPoint(0, angle), C.Qt.NoButton,
                  C.Qt.NoModifier, C.Qt.NoScrollPhase, False))


class ProductionCards(unittest.TestCase):
    def show(self, win):
        self.addCleanup(win.deleteLater)
        self.addCleanup(win.close)
        if GPU:
            # 实机像素取样期间隔离外部输入，合成事件仍通过实际的 Quick 子窗转发。
            win.setWindowFlag(C.Qt.WindowTransparentForInput)
            win.setAttribute(C.Qt.WA_ShowWithoutActivating)
        win.show()
        wait(350 if GPU else 30)
        return win.cards

    def setUp(self):
        self.win = QtBigView([f"mod-{n:04}.jar" for n in range(100)], True,
                             "", "mods", DARK_THEME, online_tags=False)
        self.view = self.show(self.win)
        self.view.set_speed(3)
        self.addCleanup(self.view.set_speed, 3)
        self.bar = self.view.verticalScrollBar()
        if GPU:
            self.assertIsNotNone(self.view.surface)
        else:
            self.assertIsNone(self.view.surface)

    def test_hz_and_speed(self):
        v = self.view
        for hz in (60, 120, 144, 240):
            frames = []
            for level in (1, 3, 5):
                with self.subTest(hz=hz, level=level), patch("ui.qt_card_surface.anim.refresh_hz",
                                                           return_value=hz):
                    v.set_speed(level)
                    self.bar.setValue(0)
                    wheel(v)
                    self.assertIn(self.bar.value(), range(1, 6))
                    start = v._sw_last
                    for i in range(1, hz):
                        before = self.bar.value()
                        v.tick_scroll(start + i / hz)
                        self.assertGreaterEqual(self.bar.value(), before)
                        if not v._sw_busy():
                            break
                    self.assertEqual(self.bar.value(), 78)
                    self.assertFalse(v._sw_busy())
                    frames.append(i)
            self.assertGreater(frames[0], frames[1])
            self.assertGreater(frames[1], frames[2])

    def assert_wallpaper_surface(self, cards):
        surface = cards.surface
        scene = surface.scene
        transparent = (scene.rendererInterface().graphicsApi().name == "Direct3D11"
                       and scene.format().alphaBufferSize() >= 8)
        self.assertEqual(surface.widget.isHidden(), not transparent)
        if transparent:
            self.assertTrue(surface.widget.isVisible())
            self.assertTrue(scene.isExposed())
            self.assertEqual(scene.color().alpha(), 0)
        return transparent

    def assert_wallpaper_pixel(self, cards, image, x, y):
        win = cards.window()
        origin = cards.viewport().mapTo(win, C.QPoint()) * cards.devicePixelRatioF()
        expected = win._popup_bg.render().toImage().pixelColor(origin + C.QPoint(x, y))
        self.assertEqual(image.pixelColor(x, y), expected)

    def assert_selected_card_edges(self):
        # 从合成后的子窗取样。只测行纹理看不出分数缩放时的二次采样。
        scene = self.view.surface.scene
        dpr = scene.devicePixelRatio()
        image = scene.grabWindow()
        self.assertFalse(image.isNull())
        accent = G.QColor(DARK_THEME["card_sel_bar"])
        width = self.view.viewport().width()
        start = C.QPoint(CARD_MARGIN, 4) * dpr
        end = C.QPoint(width - CARD_MARGIN, CARD_H - 4) * dpr
        x = image.width() // 2
        for row in (0, 1):
            top = (C.QPoint(0, row * CARD_H) * dpr).y()
            y = top + (start.y() + end.y()) // 2
            self.assert_wallpaper_pixel(self.view, image, x, top)
            tile = self.view.surface.keys[self.bar.value() // CARD_H + row][2].toImage()
            self.assertEqual(tile.pixelColor(x, 0).alpha(), 0)
            self.assertIn(tile.pixelColor(x, start.y() + 4).alpha(), range(1, 255))
            for edge, ax, ay, dx, dy in (
                    ("top", x, top + start.y(), 0, 1),
                    ("bottom", x, top + end.y() - 1, 0, -1),
                    ("left", start.x(), y, 1, 0),
                    ("right", end.x() - 1, y, -1, 0)):
                with self.subTest(edge=edge, row=row, dpr=dpr):
                    samples = [image.pixelColor(ax + dx * i, ay + dy * i) for i in (-1, 0, 1, 2)]
                    self.assertEqual(samples[1:3], [accent, accent])
                    self.assertNotIn(accent, (samples[0], samples[3]))

    def assert_gliding_card_edges(self):
        # 固定在第二行内的小数偏移上，从实际呈现的帧检查两条相邻边及间隙中的壁纸。
        s = self.view.surface
        wheel(self.view)
        offset = CARD_H + 12.375
        self.view.motion.advance(offset - self.view.motion.position)
        self.assertTrue(s.root.property("moving"))
        self.assertAlmostEqual(s.root.property("offset"), offset)
        with patch.object(self.view.motion, "tick", return_value=True):
            frame = s.scene.grabWindow()
        dpr = s.scene.devicePixelRatio()
        gap = round((2 * CARD_H - offset) * dpr)
        x = frame.width() // 2
        accent = G.QColor(DARK_THEME["card_sel_bar"])
        self.assert_wallpaper_pixel(self.view, frame, x, gap)
        for edge in (gap - round(4 * dpr) - 1, gap + round(4 * dpr)):
            self.assertIn(accent, [frame.pixelColor(x, edge + i) for i in (-1, 0, 1)])
        self.view._sw_cancel()
        self.assertFalse(s.root.property("moving"))
        self.assertEqual(s.root.property("offset"), round(offset))

    @unittest.skipUnless(GPU, "需要桌面渲染")
    def test_custom_video_background_covers_card_window(self):
        from ui.qt_card_surface import set_background_for_all
        video = Path(__file__).resolve().parents[1] / "Minecraft迁移工具" / "assets" / "backgrounds" / "main.mp4"
        if not video.is_file():
            self.skipTest("仓库未提供默认视频背景")
        set_background_for_all(str(video))
        self.addCleanup(set_background_for_all, "")
        from ui.qt_main.backdrop import set_offset_all
        surface = self.view.surface
        bg = self.win._popup_bg
        for _ in range(100):
            if bg.has_image():
                break
            wait(50)
        self.assertTrue(bg.has_image())
        self.assertIsNone(bg.source._player)
        self.assertFalse(self.bar.video)
        self.assertEqual(bg.source.path, str(video))
        frame = bg.source.image.cacheKey()
        set_offset_all(-35, 50)
        self.assertEqual(bg.source.offset, (-35, 50))
        set_offset_all(0, 0)
        self.assertEqual(bg.source.offset, (0, 0))
        self.assertEqual(frame, bg.source.image.cacheKey())
        if self.assert_wallpaper_surface(self.view):
            for row in range(3):
                item = self.win.store.at(row)
                item.sel_t, item.checked = 1., True
            self.win.card_delegate.settle()
            surface.sync()
            self.assert_selected_card_edges()
            background_key = surface.images.wallpaper.cacheKey()
            positions, progress = [], []
            self.bar.valueChanged.connect(positions.append)
            self.bar.progressChanged.connect(lambda: progress.append(self.bar.value()))
            wheel(self.view)
            self.assertTrue(self.bar.quick_glide)
            self.assertTrue(positions)
            # 静态背景的进度和滚动条同步刷新，无须等待主窗口下一帧。
            self.assertEqual(progress, positions)
            self.assertEqual(round(surface.root.property("offset")), self.bar.value())
            wait(300)
            self.assertFalse(self.bar.quick_glide)
            self.assertEqual(self.bar.value(), CARD_H)
            self.assertEqual(progress[-1], CARD_H)
            self.assertAlmostEqual(self.win.scroll_progress._fill, CARD_H / self.bar.maximum())
            self.win.card_delegate.settle()
            surface.sync()
            self.assert_selected_card_edges()
            self.assert_gliding_card_edges()
            self.assertEqual(surface.images.wallpaper.cacheKey(), background_key)
        self.win.resize(self.win.width() + 40, self.win.height() + 40)
        wait(100)
        self.assertEqual(self.win.grab().size(), bg.pixmap.size())
        self.assertEqual(frame, bg.source.image.cacheKey())
        surface.suspend()
        surface.resume()
        wait(60)
        self.assert_wallpaper_surface(self.view)
        self.bar.setValue(90)
        self.assertFalse(self.view.viewport().autoFillBackground())

    def test_initial_window_background_and_missing_file(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "initial.png"
            image = G.QImage(32, 32, G.QImage.Format_RGB32)
            image.fill(G.QColor("#ff0000"))
            self.assertTrue(image.save(str(path)))
            with patch("ui.qt_main.backdrop.current_path", return_value=str(path)):
                win = QtBigView(["demo.jar"], True, "", "mods", DARK_THEME, online_tags=False)
            cards = self.show(win)
            win.set_theme(LIGHT_THEME)
            self.assertTrue(cards.wallpaper)
            self.assertFalse(cards.viewport().autoFillBackground())
            if GPU:
                self.assert_wallpaper_surface(cards)
            shot = win.grab()
            point = cards.viewport().mapTo(win, cards.viewport().rect().center())
            color = shot.toImage().pixelColor(point * shot.devicePixelRatio())
            self.assertGreater(color.red(), color.green() + 50)
            win.set_card_background(str(path.with_name("missing.png")))
            self.assertFalse(cards.wallpaper)
            self.assertTrue(cards.viewport().autoFillBackground())

    def test_custom_background_updates_open_card_surfaces(self):
        from ui.qt_card_surface import set_background_for_all
        with tempfile.TemporaryDirectory(prefix="mctool-card-bg-live-") as temp:
            path = Path(temp) / "backdrop.png"
            image = G.QImage(320, 180, G.QImage.Format_ARGB32_Premultiplied)
            image.fill(G.QColor("#d02040"))
            self.assertTrue(image.save(str(path)))
            set_background_for_all("")
            wait(120)
            before = self.win.grab()
            set_background_for_all(str(path))
            backdrop = self.win._popup_bg
            self.assertEqual(backdrop.source.path, str(path))
            self.assertFalse(backdrop.source.image.isNull())
            from ui.qt_main.backdrop import set_offset_all
            set_offset_all(130, -45)
            self.assertEqual(backdrop.source.offset, (100, -45))
            set_offset_all(0, 0)
            self.assertEqual(self.win.grab().size(), backdrop.pixmap.size())
            self.assertTrue(self.view.wallpaper)
            wait(120)
            after = self.win.grab()
            self.assertFalse(before.isNull())
            self.assertFalse(after.isNull())
            self.assertNotEqual(before.toImage(), after.toImage())
            set_background_for_all("")
            self.assertFalse(backdrop.has_image())
            self.assertFalse(self.view.wallpaper)
            self.assertTrue(self.view.viewport().autoFillBackground())
            if GPU:
                self.assertTrue(self.view.surface.widget.isVisible())

    def test_pointer_movement_during_glide_only_lights_the_final_target(self):
        view, delegate = self.view, self.win.card_delegate
        vp = view.viewport()
        target = view.surface.scene if view.surface else vp
        pos = delegate.action_rect(view.visualRect(view.model().index(0, 0)), 0).center()
        delegate.hover_at(pos)
        self.assertEqual(delegate.hover_action, delegate.actions[0][0])
        vp.setAttribute(C.Qt.WA_UnderMouse)
        wheel(view)
        with (patch.object(delegate, "target_at", wraps=delegate.target_at) as hit,
              patch.object(delegate, "hover_at", wraps=delegate.hover_at) as moved):
            for dy in (0, CARD_H, 2 * CARD_H):
                pt = C.QPointF(pos + C.QPoint(0, dy))
                APP.sendEvent(target, G.QMouseEvent(C.QEvent.MouseMove, pt, target.mapToGlobal(pt),
                              C.Qt.NoButton, C.Qt.NoButton, C.Qt.NoModifier))
            if view.surface:
                moved.assert_not_called()
                self.assertEqual(view.surface.pointer, pt.toPoint())
                APP.sendEvent(target, G.QMouseEvent(C.QEvent.MouseMove, pt, target.mapToGlobal(pt),
                              C.Qt.NoButton, C.Qt.LeftButton, C.Qt.NoModifier))
                moved.assert_called_once()
            self.assertEqual(delegate.hover_row, -1)
            self.assertIsNone(delegate.hover_action)
            hit.assert_not_called()
            with patch.object(G.QCursor, "pos", return_value=vp.mapToGlobal(pt.toPoint())):
                wait(320)
            self.assertEqual(self.bar.value(), CARD_H)
            self.assertEqual(delegate.hover_row, 3)
            self.assertEqual(delegate.hover_action, delegate.actions[0][0])
            hit.assert_called_once_with(pt.toPoint())

    def test_glide_decelerates_and_press_stops_it(self):
        v = self.view
        with patch("ui.qt_card_surface.anim.refresh_hz", return_value=100):
            wheel(v)
            start = v._sw_last
            positions = []
            for i in range(1, 13):
                v.tick_scroll(start + i / 100)
                positions.append(self.bar.value())
            self.assertEqual(positions[-1], 78)
            self.assertFalse(v._sw_busy())
            steps = [positions[i] - positions[i-3] for i in (3, 6, 9)]
            self.assertGreater(steps[0], steps[1])
            self.assertGreater(steps[1], steps[2])
            self.assertGreater(steps[2], 0)
            wheel(v)
            wheel(v)
            start = v._sw_last
            for i in range(1, 8):
                v.tick_scroll(start + i / 100)
            before = self.bar.value()
            target = v.surface.scene if v.surface else v.viewport()
            pos = C.QPoint(85, 105)
            QTest.mousePress(target, C.Qt.LeftButton, pos=pos)
            self.assertFalse(v._sw_busy())
            self.assertFalse(v.tick_scroll(start + .2))
            self.assertEqual(self.bar.value(), before)
            QTest.mouseRelease(target, C.Qt.LeftButton, pos=pos)

    def test_interrupt_and_reset(self):
        v = self.view
        wheel(v)
        first = self.bar.value()
        wheel(v)
        self.assertEqual(first, self.bar.value())
        wait(280)
        self.assertEqual(self.bar.value(), 156)
        wheel(v, -60)
        wait(250)
        self.assertEqual(self.bar.value(), 195)
        wheel(v)
        wheel(v, 120)
        self.assertEqual(self.bar.value(), 195)
        wheel(v, 0, 11)
        self.assertFalse(v._sw_busy())
        self.assertEqual(self.bar.value(), 184)
        wheel(v)
        self.win._jump_to_overview(.6)
        self.assertFalse(v._sw_busy())
        wheel(v)
        self.win._on_search("0001")
        wait(150)
        self.assertFalse(v._sw_busy())
        self.assertEqual(self.bar.value(), 0)
        self.assertEqual(v.model().rowCount(), 1)
        if GPU:
            self.assertEqual(v.surface.root.property("rowsCount"), 1)

    def test_diff_action_clicked_during_glide_does_not_toggle_the_row(self):
        diff = QtDiffView([(f"{i}.jar", "新增", "", "1", "note", "", "", "", "")
                           for i in range(50)], DARK_THEME)
        cards = self.show(diff)
        wheel(cards)
        self.assertTrue(cards._sw_busy())
        rect = cards.visualRect(cards.model().index(1, 0))
        pos = diff.card_delegate.action_rect(rect, 0).center()
        target = cards.surface.scene if cards.surface else cards.viewport()
        before = diff.store.at(1).checked
        with patch.object(diff, "_card_action") as action:
            QTest.mouseClick(target, C.Qt.LeftButton, pos=pos)
            self.assertFalse(cards._sw_busy())
            action.assert_called_once_with(1, "info")
        self.assertEqual(diff.store.at(1).checked, before)

    def test_other_windows(self):
        diff = QtDiffView([(f"{i}.jar", "新增", "", "1", "note", "", "", "", "")
                           for i in range(50)], DARK_THEME)
        search = OnlineSearchDialog("test", "", "", "", DARK_THEME)
        search._auto_searched = True
        search.model.rows = [dict(title=str(i), slug="test") for i in range(50)]
        search.card_store.rebuild()
        search.stack.setCurrentWidget(search.cards)
        for win in (diff, search):
            cards = self.show(win)
            wheel(cards)
            for _ in range(60):
                if not cards._sw_busy():
                    break
                wait(10)
            self.assertFalse(cards._sw_busy())
            self.assertEqual(cards.verticalScrollBar().value(), 78)
            if GPU:
                self.assertEqual(cards.surface.root.property("offset"), 78)
                self.assertTrue(cards.surface.keys)
            wheel(cards)
            win.hide()
            self.assertFalse(cards._sw_busy())

    @unittest.skipUnless(GPU, "需要桌面渲染")
    def test_intro_and_subpixel_offsets_reuse_card_textures(self):
        view, delegate = self.view, self.win.card_delegate
        s = view.surface
        delegate.settle()
        s.sync()
        self.assertIs(s.keys[0][2], delegate._row_tiles[0][1])
        if s.scene.rendererInterface().graphicsApi().name == "Direct3D11":
            self.assertGreaterEqual(s.scene.requestedFormat().alphaBufferSize(), 8)
        before = s.serial
        for progress in (.07, .21, .62, 1.):
            delegate._intro_frame(progress)
            s.sync()
            self.assertAlmostEqual(s.root.property("intro"), progress)
            self.assertEqual(s.serial, before)
        with patch("ui.qt_card_surface.anim.refresh_hz", return_value=144):
            wheel(view)
        self.assertAlmostEqual(s.root.property("offset"), view.motion.position)
        self.assertNotEqual(s.root.property("offset"), self.bar.value())
        view._sw_cancel()
        self.assertEqual(s.root.property("offset"), self.bar.value())
        self.assertFalse(s.root.property("moving"))

    @unittest.skipUnless(GPU, "需要桌面渲染")
    def test_exact_project_during_reveal_and_quick_return(self):
        from core import mod_identify
        from ui.qt_big_view import _SearchTask

        win = self.win
        self.bar.setValue(420)
        hits = [dict(title="Test", project_id="test", source="modrinth", matched_file_id="ver",
                     project_data=dict(id="test", body="# Example description"))]
        with patch.object(C.QThreadPool, "globalInstance") as pool, patch.object(
                mod_identify, "search_projects", return_value=(mod_identify.rank_results(hits, "", ""), [])):
            panel = win._open_detail(7, online=True)._search_panel
            panel._initial_lookup()
            task = pool.return_value.start.call_args.args[0]
            self.assertIsInstance(task, _SearchTask)
            task.run()
            self.assertIsNone(panel._project)
            panel.cards.doubleClicked.emit(panel.card_model.index(0, 0))
            self.assertEqual(panel._project.pid, "test")
            self.assertTrue(win.pages.reveal.isVisible())
            self.assertTrue(panel.cards.surface.suspended)
            self.assertFalse(panel.entrance.isVisible())
            win.pages.finish()
            wait(100)
            self.assertFalse(panel.cards.surface.scene.isExposed())
            self.assertFalse(win.cards.surface.scene.isExposed())
            self.assertIn("Example description", panel._project.body.toPlainText())
            panel._project.back_button.click()
            panel.entrance.finish()
            wait(100)
            self.assertEqual(panel._sel_row, 0)
            self.assertTrue(panel.cards.surface.scene.isExposed())
            self.assertFalse(panel.cards.surface.suspended)
            win.pages.back()
            win.pages.finish()
            wait(100)
            self.assertTrue(win.cards.surface.scene.isExposed())
            self.assertFalse(win.cards.surface.suspended)
            self.assertEqual(self.bar.value(), 420)

    @unittest.skipUnless(GPU, "需要桌面渲染")
    def test_search_wallpaper_after_project_return_and_resize(self):
        win = self.win
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(OnlineSearchDialog, "_auto_searched", True, create=True), \
                patch.object(C.QThreadPool, "globalInstance"):
            path = Path(temp) / "wallpaper.png"
            pic = G.QImage(300, 240, G.QImage.Format_RGB32)
            with G.QPainter(pic) as painter:
                gradient = G.QLinearGradient(0, 0, pic.width(), pic.height())
                gradient.setColorAt(0, G.QColor("#4060f0"))
                gradient.setColorAt(1, G.QColor("#ffe010"))
                painter.fillRect(pic.rect(), gradient)
            self.assertTrue(pic.save(str(path)))
            win.set_card_background(str(path))
            win.btn_online.click()
            win.pages.finish()
            p = win.pages.detail._search_panel
            p._on_results([dict(title="Mod", project_id="mod"), dict(title="Other")], "", "")
            p.card_delegate.settle()
            wait(120)
            view, surface = p.cards, p.cards.surface
            if not self.assert_wallpaper_surface(view):
                return

            def check_background():
                self.assertTrue(surface.scene.isExposed())
                frame = surface.scene.grabWindow()
                self.assertFalse(frame.isNull())
                x = frame.width() // 2
                self.assert_wallpaper_pixel(view, frame, x, round(CARD_H * view.devicePixelRatioF()))
                self.assert_wallpaper_pixel(view, frame, x, frame.height() - 3)

            check_background()
            p._open_detail(p.card_model.index(0, 0))
            win.resize(win.width() + 7, win.height() + 21)
            win.set_theme(LIGHT_THEME)
            p._project.back_button.click()
            p.entrance.finish()
            wait(130)
            check_background()
            win.set_card_background("")
            wait(80)
            self.assertTrue(surface.images.wallpaper.isNull())
            self.assertEqual(surface.root.property("wallpaper"), "")
            win.set_card_background(str(path))
            wait(130)
            check_background()

    @unittest.skipUnless(GPU, "需要桌面渲染")
    def test_inline_search_geometry_interrupted_return_and_surface_ownership(self):
        win = self.win
        with patch.object(OnlineSearchDialog, "_auto_searched", True, create=True), \
                patch.object(C.QThreadPool, "globalInstance"):
            win.btn_online.click()
            p = win.pages.detail._search_panel
            self.assertTrue(win.pages.detail.mask().isEmpty())
            layer = win.pages.reveal
            layer.anim.setCurrentTime(layer.anim.duration() // 2)
            before = layer.detail
            p._on_results([dict(title=str(i), project_id=str(i)) for i in range(40)], "", "")
            self.assertIsNotNone(layer.cards)
            self.assertIsNot(layer.detail, before)
            self.assertAlmostEqual(layer.progress, .5)
            self.assertTrue(win.cards.surface.suspended)
            self.assertTrue(win.pages.reveal.isVisible())
            self.assertTrue(p.cards.surface.suspended)
            self.assertFalse(p.cards.surface.widget.isVisible())
            win.pages.reveal.anim.setCurrentTime(win.pages.reveal.anim.duration())
            self.assertTrue(win.pages.detail.mask().isEmpty())
            wait(180)
            view, surface = p.cards, p.cards.surface
            self.assertIsNotNone(surface)
            self.assertFalse(view.testAttribute(C.Qt.WA_NativeWindow))
            self.assertTrue(surface.scene.isExposed())
            self.assertFalse(win.cards.surface.scene.isExposed())
            bar = view.verticalScrollBar()
            bar.setValue(bar.maximum())
            pos = bar.value()
            idx = view.indexAt(C.QPoint(80, 60))
            p._open_detail(idx)
            p._project.back_button.click()
            self.assertTrue(surface.suspended)
            self.assertFalse(surface.widget.isVisible())
            self.assertEqual(bar.value(), pos)
            pt = C.QPointF(40, 80)
            APP.sendEvent(view.viewport(), G.QWheelEvent(pt, pt, C.QPoint(), C.QPoint(0, 120),
                          C.Qt.NoButton, C.Qt.NoModifier, C.Qt.NoScrollPhase, False))
            for _ in range(60):
                if not view._sw_busy():
                    break
                wait(10)
            self.assertFalse(view._sw_busy())
            self.assertEqual(bar.value(), pos - 78)
            self.assertIsNone(p.entrance.snapshot)
            self.assertTrue(surface.scene.isExposed())
            self.assertFalse(surface.suspended)
            win.resize(win.width() + 15, win.height() + 22)
            wait(100)
            vp = view.viewport()
            self.assertEqual(surface.scene.size(), vp.size())
            # 分数缩放下，两个全局逻辑坐标各自取整可能相差 1。统一到客户区物理像素再比较。
            origin = win.windowHandle().mapToGlobal(C.QPointF())
            scene_pos = surface.scene.mapToGlobal(C.QPointF()) - origin
            view_pos = vp.mapTo(win, C.QPointF())
            dpr = win.devicePixelRatioF()
            self.assertEqual((scene_pos * dpr).toPoint(), (view_pos * dpr).toPoint())
            p._open_detail(idx)
            p._project.back_button.click()
            # 从原生窗口分发首个像素事件。直接发给 viewport 会绕过 Qt 的命中过程。
            handle = win.windowHandle()
            point = C.QPointF(vp.mapTo(win, vp.rect().center()))
            start = bar.value()
            self.assertIsNotNone(p.entrance.snapshot)
            APP.sendEvent(handle, G.QWheelEvent(point, handle.mapToGlobal(point), C.QPoint(0, 11),
                          C.QPoint(), C.Qt.NoButton, C.Qt.NoModifier, C.Qt.NoScrollPhase, False))
            self.assertIsNone(p.entrance.snapshot)
            self.assertEqual(bar.value(), start - 11)
            p._open_detail(idx)
            p._project.back_button.click()
            win.pages.back()
            wait(360)
            self.assertTrue(win.cards.surface.scene.isExposed())
            self.assertFalse(win.cards.surface.suspended)

    @unittest.skipUnless(GPU, "需要桌面渲染")
    def test_offset_reuses_rows_until_boundary(self):
        s = self.view.surface
        with patch.object(s, "sync", wraps=s.sync) as sync:
            for pos in (1, 27, 77):
                self.bar.setValue(pos)
                self.assertEqual(s.root.property("offset"), pos)
            sync.assert_not_called()
            self.bar.setValue(78)
            sync.assert_called_once()
            self.assertEqual(min(s.keys), 1)
            self.bar.setValue(77)
            self.assertEqual(min(s.keys), 0)

    @unittest.skipUnless(GPU, "需要桌面渲染")
    def test_hover_after_wheel(self):
        v = self.view
        pos = C.QPoint(80, 100)
        QTest.mouseMove(v.surface.scene, pos)
        wheel(v)
        wait(320)
        self.assertEqual(self.win.card_delegate.hover_row, v.indexAt(pos).row())
        APP.sendEvent(v.surface.scene, C.QEvent(C.QEvent.Leave))
        self.assertIsNone(v.surface.pointer)
        self.assertEqual(self.win.card_delegate.hover_row, -1)

    def test_verified_right_click_keeps_search_separate_and_restores_scrolled_cards(self):
        win, v = self.win, self.view
        self.bar.setValue(530)
        wait(100)
        pos = C.QPoint(90, 100)
        item = win.store.at(v.indexAt(pos).row())
        item.status = "✅ 存在"
        item.path = "matched.jar"
        project = dict(source="modrinth", match_kind="exact", project_id="verified",
                       matched_file_id="v1", project_data=dict(id="verified", body="Verified project"))
        target = v.surface.scene if v.surface else v.viewport()
        with patch.object(win._matches, "lookup", return_value=project) as lookup, \
                patch.object(C.QThreadPool, "globalInstance") as pool:
            QTest.mouseClick(target, C.Qt.RightButton, pos=pos)
            win.pages.finish()
            detail = win.pages.detail
            lookup.assert_called_once_with(item.path)
            self.assertIs(detail.tabs.currentWidget(), detail.matched_page)
            self.assertEqual(detail.matched_page.pid, "verified")
            self.assertFalse(hasattr(detail, "_search_panel"))
            self.assertFalse(item.checked)
            detail.tabs.setCurrentIndex(1)
            detail.entrance.finish()
            panel = detail._search_panel
            panel._initial_lookup()
            self.assertTrue(pool.return_value.start.called)
            self.assertTrue(panel._searching)
            self.assertIsNone(panel._project)
            detail.tabs.setCurrentWidget(detail.matched_page)
            detail.entrance.finish()
            self.assertIs(detail.tabs.currentWidget(), detail.matched_page)
            win.pages.back()
            win.pages.finish()
            wait(100)
        self.assertEqual(self.bar.value(), 530)
        self.assertFalse(item.checked)
        if GPU:
            self.assertTrue(v.surface.scene.isExposed())
            self.assertFalse(v.surface.suspended)

    @unittest.skipUnless(GPU, "需要桌面渲染")
    def test_card_frame_is_painted_before_quick_hides_and_matches_the_slide(self):
        from utils import fx
        self.addCleanup(fx.set_level, fx.current())
        win, v = self.win, self.view
        win.set_card_background("")
        s = v.surface
        pos = C.QPoint(90, 40)
        dpr = v.devicePixelRatioF()
        hit = dict(source="modrinth", match_kind="exact", project_id="pid", matched_file_id="v1",
                   project_data=dict(id="pid", body="Already loaded"))
        events = []

        class Watch(C.QObject):
            def eventFilter(self, obj, event):
                if obj is v.viewport() and event.type() == C.QEvent.Paint and s.suspended:
                    events.append("paint")
                if obj is s.widget and event.type() == C.QEvent.Hide:
                    events.append("hide")
                return False

        watch = Watch()
        v.viewport().installEventFilter(watch)
        s.widget.installEventFilter(watch)
        for level, scroll in (("standard", 0), ("standard", 53), ("off", 530)):
            with self.subTest(level=level, scroll=scroll), patch.object(win, "_matched_project",
                                                                       return_value=hit):
                fx.set_level(level)
                self.bar.setValue(scroll)
                QTest.mouseMove(s.scene, pos)
                # 只比较交接本身，不能把仍在回弹的悬停图标当作错位。
                hover = win.card_delegate._hover_anim
                if hover.state() == C.QAbstractAnimation.Running:
                    hover.setCurrentTime(hover.duration())
                wait(90)
                before = s.scene.grabWindow()
                self.assertFalse(before.isNull())
                origin = v.viewport().mapTo(win.pages, C.QPoint()) * dpr
                events.clear()
                QTest.mouseClick(s.scene, C.Qt.RightButton, pos=pos)
                first_frame = win.pages.reveal.cards
                description = win.pages.detail.matched_page.body.toPlainText()
                opening = events.copy()
                win.pages.finish()
                win.pages.back()
                win.pages.finish()
                wait(80)
                self.assertIn("hide", opening)
                self.assertIn("paint", opening[:opening.index("hide")])
                self.assertEqual(description, "Already loaded")
                if level == "off":
                    self.assertIsNone(first_frame)
                else:
                    # 对照两行的图标和文字，覆盖分数缩放下偶数行、奇数行分别取整。
                    area = C.QRect(C.QPoint(16, 9) * dpr, C.QSize(300, 2 * CARD_H - 16) * dpr)
                    first = first_frame.toImage().copy(area.translated(origin))
                    self.assertEqual(before.copy(area).convertToFormat(G.QImage.Format_RGB32),
                                     first.convertToFormat(G.QImage.Format_RGB32))
                self.assertTrue(s.scene.isExposed())
                self.assertFalse(s.suspended)
                self.assertEqual(self.bar.value(), scroll)

    @unittest.skipUnless(GPU, "需要桌面渲染")
    def test_native_detail_and_fallback(self):
        v = self.view
        surface = v.surface
        self.assertTrue(surface.scene.isExposed())
        self.assertFalse(surface.scene.grabWindow().isNull())
        self.bar.setValue(530)
        wait(120)
        pos = C.QPoint(90, 100)
        item = self.win.store.at(v.indexAt(pos).row())
        QTest.mouseClick(surface.scene, C.Qt.LeftButton, pos=pos)
        self.assertTrue(item.checked)
        QTest.mouseClick(surface.scene, C.Qt.RightButton, pos=pos)
        self.assertIs(self.win.pages.item, item)
        self.assertFalse(surface.widget.isVisible())
        self.win.set_theme(LIGHT_THEME)
        self.win.pages.back()
        wait(480)
        self.assertTrue(surface.scene.isExposed())
        self.assertEqual(self.bar.value(), 530)
        self.assertTrue(item.checked)
        self.assertEqual(surface.root.property("background"), G.QColor(LIGHT_THEME["bg"]))
        self.assertLessEqual(len(surface.keys), v.viewport().height() // 78 + 2)
        surface.failed()
        self.assertIsNone(v.surface)
        wheel(v)
        wait(250)
        self.assertEqual(self.bar.value(), 608)


if __name__ == "__main__":
    unittest.main()
