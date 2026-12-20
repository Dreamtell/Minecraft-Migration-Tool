# -*- coding: utf-8 -*-
"""工具栏按钮实验台，离屏验证联动、共享时钟和实际绘制。"""
import os
import sys
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["MCTOOL_LANG"] = "zh"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Minecraft迁移工具"))
sys.path.insert(0, str(ROOT / "tools"))

from _testcfg import flush_deferred_deletes, use_temp_config  # noqa: E402

CFG = use_temp_config("mctool-buttons-fx-")
CFG.write_text('{"language":"zh","theme":"dark","net_float_on":false}', encoding="utf-8")

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402
from ui.qt_main import buttons_fx_demo as demo  # noqa: E402

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
demo._load_preview_fonts()


def face(button):
    """统一截取按钮面，避免仅因尺寸、外边距、设备缩放不同而判定图像不同。"""
    image = button.grab().toImage()
    if image.isNull():
        raise AssertionError("按钮未绘制")
    pixels = image.scaled(120, 36).convertToFormat(QtGui.QImage.Format_RGBA8888)
    return bytes(pixels.constBits())


class FxDemoTests(unittest.TestCase):
    def setUp(self):
        self.w = demo.ScanDiffShowcase()
        self.addCleanup(self.close_window)
        self.w.show()
        APP.processEvents()
        # 统一手动步进，不依赖 CI 的实际刷新率或线程调度。
        self.w.set_paused(True)

    def close_window(self):
        self.w.close()
        self.w.deleteLater()
        flush_deferred_deletes()

    def buttons(self):
        return [*self.w._previews, *self.w._rows, self.w._current]

    def advance(self, seconds):
        # 与常见刷新率接近的小步长，也覆盖连续多帧后的状态。
        for _ in range(round(seconds * 64)):
            self.w._advance(1 / 64)

    def test_eight_variants_and_two_views(self):
        w = self.w
        keys = [key for key, title, desc in demo.VARIANTS]
        self.assertEqual(keys[:4], ["scanner", "prism", "aurora", "holo"])
        self.assertEqual(len(keys), 8)
        self.assertEqual(len(set(keys)), 8)
        self.assertEqual(len(w._cards), 8)
        self.assertEqual([b._variant for b in w._previews], keys)
        self.assertEqual([b._variant for b in w._rows], keys)
        self.assertEqual(w._pages.count(), 2)
        self.assertEqual(w._pages.currentIndex(), 0)
        w.select_variant(6)
        self.assertEqual(w._current._variant, keys[6])
        for index in (1, 0):
            w.set_view(index)
            APP.processEvents()
            self.assertEqual(w._pages.currentIndex(), index)
            self.assertEqual(w._selected, 6)
            self.assertEqual(w._rows[6].isVisible(), index == 1)
            self.assertEqual(w._previews[6].isVisible(), index == 0)
        self.assertGreater(w._previews[6].height(), w._rows[6].height())

    def test_target_picker_moves_all_eight_effects_and_restores_other_buttons(self):
        w = self.w
        labels = {"view": "放大查看", "add": "添加模组", "clear": "清空清单",
                  "check": "检查存在", "scan": "扫描差异"}
        picker = w._target_picker
        self.assertEqual(w._target, "scan")
        self.assertEqual(picker.currentData(), "scan")
        self.assertCountEqual([picker.itemData(i) for i in range(picker.count())], labels)
        w.select_variant(6)
        for target, label in labels.items():
            with self.subTest(target=target):
                picker.setCurrentIndex(picker.findData(target))
                self.assertEqual(w._target, target)
                self.assertIs(w._current, w._live_buttons[target])
                self.assertEqual(w._current._variant, demo.VARIANTS[6][0])
                for i, (key, _, _) in enumerate(demo.VARIANTS):
                    self.assertIs(w._rows[i], w._row_buttons[i][target])
                    self.assertEqual(w._rows[i]._variant, key)
                    self.assertEqual(w._previews[i]._variant, key)
                    self.assertIn(label, w._previews[i].text())
                for bar in [w._live_buttons, *w._row_buttons]:
                    for name, title in labels.items():
                        self.assertIn(title, bar[name].text())
                        if name != target:
                            self.assertIsNone(bar[name]._variant)

    def test_toolbar_click_selects_then_pulses_the_new_target(self):
        w = self.w
        w._live_buttons["view"].click()
        self.assertEqual(w._target_picker.currentData(), "view")
        self.assertFalse(w._current._scanning)
        w.set_view(1)
        w._row_buttons[5]["add"].click()
        self.assertEqual((w._selected, w._target), (5, "add"))
        self.assertEqual(w._target_picker.currentData(), "add")
        self.assertFalse(any(b._scanning for b in self.buttons()))
        w._row_buttons[5]["add"].click()
        self.advance(1.75)
        w._toggle_theme()
        for b in (w._previews[5], w._rows[5], w._current):
            self.assertTrue(b._scanning)
            self.assertNotIn("扫描", b.text())
        self.advance(.375)
        for b in self.buttons():
            self.assertFalse(b._scanning)
            self.assertIn("添加模组", b.text())

    def test_changing_target_mid_pulse_restores_the_previous_label(self):
        w = self.w
        w._current.click()
        self.assertTrue(w._current._scanning)
        w.set_target("clear")
        w._toggle_theme()
        for bar in [w._live_buttons, *w._row_buttons]:
            self.assertIsNone(bar["scan"]._variant)
            self.assertIn("扫描差异", bar["scan"].text())
        for b in self.buttons():
            self.assertNotIn("扫描", b.text())
        self.advance(2.125)
        for b in self.buttons():
            self.assertIn("清空清单", b.text())

    def test_keep_effects_only_affects_live_toolbar_and_can_be_cleared(self):
        w = self.w
        w._keep.click()
        w.select_variant(4)
        w.set_target("check")
        w.select_variant(7)
        w.set_target("add")
        w.select_variant(1)
        w._toggle_theme()
        self.advance(.25)
        for name, index in (("scan", 4), ("check", 7), ("add", 1)):
            button = w._live_buttons[name]
            self.assertEqual(button._variant, demo.VARIANTS[index][0])
            self.assertAlmostEqual(button._phase, w._previews[index]._phase)
        for bar in w._row_buttons:
            self.assertEqual([k for k, b in bar.items() if b._variant], ["add"])
        w._live_buttons["check"].click()
        self.assertEqual((w._target, w._selected), ("check", 7))
        w._toggle_scanning()
        self.assertIn("添加中", w._live_buttons["add"].text())
        self.assertIn("检查中", w._current.text())
        w._keep.click()
        for key, button in w._live_buttons.items():
            self.assertEqual(button._variant is not None, key == "check")
            self.assertEqual(button._scanning, key == "check")
        self.assertIn("添加模组", w._live_buttons["add"].text())

    def test_narrow_views_keep_buttons_centered_and_selection_in_sight(self):
        w = self.w
        w.resize(700, 560)
        APP.processEvents()
        self.assertEqual(w.width(), 700)
        self.assertEqual(w._columns, 2)
        for card, button in zip(w._cards, w._previews):
            self.assertLessEqual(abs(card.rect().center().x() - button.geometry().center().x()), 1)
        for page, button in ((0, w._previews[-1]), (1, w._rows[-1])):
            w.select_variant(7)
            w.set_view(page)
            APP.processEvents()
            area = w._pages.currentWidget()
            self.assertEqual(area.horizontalScrollBar().maximum(), 0)
            viewport = area.viewport()
            rect = QtCore.QRect(button.mapTo(viewport, QtCore.QPoint()), button.size())
            self.assertTrue(viewport.rect().contains(rect))
        w.set_view(0)
        w.resize(1176, 710)
        APP.processEvents()
        self.assertEqual(w._columns, 4)

    def test_clock_stops_on_pause_hide_and_close(self):
        w = self.w
        self.assertIsInstance(w._clock, QtCore.QTimer)
        self.assertFalse(w._clock.isActive())
        w.set_paused(False)
        self.assertTrue(w._clock.isActive())
        # GradientButton 还拥有短时悬停动画，只排查按钮自身的常驻纹理时钟。
        for button in self.buttons():
            self.assertFalse(any(isinstance(child, QtCore.QTimer) and child.isActive()
                                 for child in button.children()))
        w.hide()
        self.assertFalse(w._clock.isActive())
        w.show()
        self.assertTrue(w._clock.isActive())
        w.set_paused(True)
        w.hide()
        w.show()
        self.assertFalse(w._clock.isActive())
        w.set_paused(False)
        w.close()
        self.assertFalse(w._clock.isActive())

    def test_speed_scales_manual_steps_without_reset(self):
        w = self.w
        button = w._previews[0]
        steps = []
        for speed in (0.5, 1.0, 2.0):
            before = button._phase
            w.set_speed(speed)
            self.assertAlmostEqual(button._phase, before)
            w._advance(1 / 64)
            steps.append(button._phase - before)
            self.assertAlmostEqual(button._phase, w._rows[0]._phase)
        self.assertGreater(steps[0], 0)
        self.assertAlmostEqual(steps[1], 2 * steps[0])
        self.assertAlmostEqual(steps[2], 2 * steps[1])

    def test_local_pulse_links_sizes_and_expires_in_animation_time(self):
        w = self.w
        w.set_speed(2.0)
        w._previews[5].click()
        self.assertEqual(w._selected, 5)
        key = demo.VARIANTS[5][0]
        self.assertEqual(w._current._variant, key)
        for button in self.buttons():
            self.assertEqual(button._scanning, button._variant == key)
        self.advance(0.875)
        w.set_view(1)
        self.assertTrue(w._rows[5]._scanning)
        self.assertAlmostEqual(w._current._phase, w._rows[5]._phase)
        self.advance(0.25)
        self.assertFalse(any(b._scanning for b in self.buttons()))
        w._rows[1].click()
        self.assertEqual(w._selected, 1)
        self.assertTrue(w._previews[1]._scanning)
        self.assertTrue(w._current._scanning)

    def test_global_scanning_survives_local_timeout(self):
        w = self.w
        w._current.click()
        self.advance(1.75)
        self.assertTrue(w._current._scanning)
        phase = w._current._phase
        w._toggle_scanning()
        self.assertTrue(all(b._scanning for b in self.buttons()))
        self.assertTrue(all(b._progress == 0 for b in self.buttons()))
        self.assertEqual(w._current._phase, phase)
        self.advance(2.25)
        self.assertTrue(all(b._scanning for b in self.buttons()))
        self.assertAlmostEqual(w._current._progress, .125)
        w._toggle_scanning()
        self.assertFalse(any(b._scanning for b in self.buttons()))
        w._toggle_scanning()
        self.assertTrue(all(b._progress == 0 for b in self.buttons()))

    def test_theme_switch_keeps_instances_selection_and_pulse(self):
        w = self.w
        w._previews[3].click()
        w.set_view(1)
        self.advance(1.25)
        original = self.buttons()
        phase = w._current._phase
        before = w.grab().toImage()
        w._toggle_theme()
        flush_deferred_deletes()
        self.assertNotEqual(w.grab().toImage(), before)
        self.assertEqual(w._pages.currentIndex(), 1)
        self.assertEqual(w._selected, 3)
        self.assertFalse(w._clock.isActive())
        self.assertEqual(original, self.buttons())
        self.assertAlmostEqual(w._current._phase, phase)
        self.assertTrue(w._current._scanning)
        self.advance(1.0)
        self.assertFalse(any(b._scanning for b in self.buttons()))

    def test_all_faces_are_distinct_and_animated(self):
        for _ in range(2):
            # 扫光有刻意留空的间隔，跨越多个相位取样，保留边框流光。
            frames = [[] for _ in self.w._previews]
            for _ in range(6):
                self.advance(0.375)
                for button, samples in zip(self.w._previews, frames):
                    samples.append(face(button))
            self.assertEqual(len(set(map(tuple, frames))), len(demo.VARIANTS))
            for button, samples in zip(self.w._previews, frames):
                with self.subTest(variant=button._variant):
                    self.assertGreater(len(set(samples)), 1)
            self.w._toggle_theme()
            APP.processEvents()


if __name__ == "__main__":
    unittest.main()
