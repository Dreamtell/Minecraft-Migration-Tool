"""正式卡片滚动。默认离屏。MCTOOL_TEST_CARD_GPU=1 在桌面验证真实 Qt Quick 子窗口。"""
import os
from pathlib import Path
import sys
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
from ui.qt_big_view import QtBigView, OnlineSearchDialog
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
            wait(300)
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
    def test_inline_search_geometry_interrupted_return_and_surface_ownership(self):
        win = self.win
        with patch.object(OnlineSearchDialog, "_auto_searched", True, create=True), \
                patch.object(C.QThreadPool, "globalInstance"):
            win.btn_online.click()
            p = win.pages.detail._search_panel
            self.assertFalse(win.pages.detail.mask().isEmpty())
            p._on_results([dict(title=str(i), project_id=str(i)) for i in range(40)], "", "")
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
            wait(300)
            self.assertEqual(bar.value(), pos - 78)
            self.assertIsNone(p.entrance.snapshot)
            self.assertTrue(surface.scene.isExposed())
            self.assertFalse(surface.suspended)
            win.resize(win.width() + 15, win.height() + 22)
            wait(100)
            self.assertEqual(surface.scene.size(), view.viewport().size())
            self.assertEqual(surface.scene.mapToGlobal(C.QPoint()), view.viewport().mapToGlobal(C.QPoint()))
            p._open_detail(idx)
            p._project.back_button.click()
            # 从原生窗口分发首个像素事件。直接发给 viewport 会绕过 Qt 的命中过程。
            vp = view.viewport()
            point = vp.mapTo(win, vp.rect().center())
            start = bar.value()
            self.assertIsNotNone(p.entrance.snapshot)
            QTest.wheelEvent(win.windowHandle(), point, C.QPoint(), C.QPoint(0, 11))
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
