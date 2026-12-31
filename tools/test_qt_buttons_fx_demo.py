# -*- coding: utf-8 -*-
"""工具栏按钮实验台，离屏验证联动、共享时钟和实际绘制。"""
import contextlib
import io
import os
import sys
import tempfile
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

    def test_thirty_two_variants_across_four_zones(self):
        w = self.w
        keys = [key for key, title, desc in demo.VARIANTS]
        self.assertEqual(keys[:4], ["scanner", "prism", "aurora", "holo"])
        self.assertEqual(len(demo.GPT_VARIANTS), 8)
        self.assertEqual(len(demo.GEMINI_VARIANTS), 8)
        self.assertEqual(len(demo.DEEPSEEK_VARIANTS), 8)
        self.assertEqual(len(demo.CLAUDE_VARIANTS), 8)
        self.assertEqual(len(keys), 32)
        self.assertEqual(len(set(keys)), 32)
        self.assertEqual([z.key for z in demo.ZONES], ["gpt", "gemini", "deepseek", "claude"])
        self.assertEqual([z.title for z in demo.ZONES], ["GPT 区", "Gemini 区", "DeepSeek 区", "Claude 区"])
        self.assertEqual(len(w._cards), 32)
        self.assertEqual(len(w._phases), 32)
        self.assertEqual([b._variant for b in w._previews], keys)
        self.assertEqual([b._variant for b in w._rows], keys)
        self.assertEqual(w._pages.count(), 2)
        self.assertEqual(w._pages.currentIndex(), 0)
        self.assertEqual(len(w._gallery_zone_headers), 4)
        self.assertEqual(len(w._compare_zone_headers), 4)
        self.assertEqual(len(w._zone_banners), 8)
        for headers in (w._gallery_zone_headers, w._compare_zone_headers):
            for key in ("gpt", "gemini", "deepseek", "claude"):
                self.assertIn(key, headers)
                self.assertIsInstance(headers[key], demo._ZoneBanner)
        w.focus_zone("gemini")
        APP.processEvents()
        self.assertEqual(w._selected, 8)
        self.assertIn("Gemini 区", w._selection.text())
        w.focus_zone("deepseek")
        APP.processEvents()
        self.assertTrue(16 <= w._selected < 24)
        self.assertIn("DeepSeek 区", w._selection.text())
        w.focus_zone("claude")
        APP.processEvents()
        self.assertEqual(w._selected, 24)
        self.assertIn("[Claude 区] Y ", w._selection.text())
        self.assertAlmostEqual(w._previews[w._selected]._phase, w._phases[w._selected])
        self.assertAlmostEqual(w._rows[w._selected]._phase, w._phases[w._selected])
        w.select_variant(20)
        self.assertEqual(w._current._variant, keys[20])
        self.assertAlmostEqual(w._current._phase, w._phases[20])
        for index in (1, 0):
            w.set_view(index)
            APP.processEvents()
            self.assertEqual(w._pages.currentIndex(), index)
            self.assertEqual(w._selected, 20)
            self.assertEqual(w._rows[20].isVisible(), index == 1)
            self.assertEqual(w._previews[20].isVisible(), index == 0)
        self.assertGreater(w._previews[20].height(), w._rows[20].height())

    def test_deepseek_zone_banner_jump_and_selection_badge(self):
        w = self.w
        zone = next(z for z in demo.ZONES if z.key == "deepseek")
        self.assertEqual((zone.start, zone.end), (16, 24))
        self.assertNotEqual(zone.accent_dark, demo.ZONES[1].accent_dark)
        self.assertNotEqual(zone.accent_light, demo.ZONES[1].accent_light)
        for headers in (w._gallery_zone_headers, w._compare_zone_headers):
            banner = headers["deepseek"]
            self.assertEqual(banner.zone, zone)
            self.assertIn(zone.accent_dark, banner._pill.styleSheet())
        self.assertEqual(len(w._zone_jumps), 4)
        self.assertIn("DeepSeek 区", w._zone_jumps["deepseek"].text())
        w._zone_jumps["deepseek"].click()
        APP.processEvents()
        self.assertEqual(w._selected, zone.start)
        self.assertIn("[DeepSeek 区]", w._selection.text())
        self.assertIn("Q", w._selection.text())
        self.assertIn(zone.accent_dark, w._zone_jumps["deepseek"].styleSheet())
        w.select_variant(zone.end - 1)
        self.assertIn("[DeepSeek 区] X ", w._selection.text())
        w._toggle_theme()
        APP.processEvents()
        self.assertIn(zone.accent_light, w._gallery_zone_headers["deepseek"]._pill.styleSheet())
        self.assertIn(zone.accent_light, w._zone_jumps["deepseek"].styleSheet())
        self.assertTrue(zone.start <= w._selected < zone.end)

    def test_claude_zone_banner_jump_and_selection_badge(self):
        w = self.w
        zone = next(z for z in demo.ZONES if z.key == "claude")
        self.assertEqual((zone.start, zone.end), (24, 32))
        for other in demo.ZONES[:3]:
            self.assertNotEqual(zone.accent_dark, other.accent_dark)
            self.assertNotEqual(zone.accent_light, other.accent_light)
        for headers in (w._gallery_zone_headers, w._compare_zone_headers):
            banner = headers["claude"]
            self.assertEqual(banner.zone, zone)
            self.assertIn(zone.accent_dark, banner._pill.styleSheet())
            self.assertIn(zone.subtitle, banner._sub.text())
        self.assertEqual(len(w._zone_jumps), 4)
        self.assertIn("Claude 区", w._zone_jumps["claude"].text())
        w._zone_jumps["claude"].click()
        APP.processEvents()
        self.assertEqual(w._selected, 24)
        self.assertIn("[Claude 区] Y 暖阳星芒", w._selection.text())
        self.assertIn(zone.accent_dark, w._zone_jumps["claude"].styleSheet())
        self.assertEqual([demo._variant_code(i) for i in range(24, 32)],
                         ["Y", "Z", "AA", "AB", "AC", "AD", "AE", "AF"])
        w.select_variant(31)
        self.assertIn("[Claude 区] AF 晨曦云海", w._selection.text())
        w.select_variant(25)
        self.assertIn("[Claude 区] Z 陶土等高线", w._selection.text())
        w._toggle_theme()
        APP.processEvents()
        self.assertIn(zone.accent_light, w._gallery_zone_headers["claude"]._pill.styleSheet())
        self.assertIn(zone.accent_light, w._zone_jumps["claude"].styleSheet())
        self.assertTrue(zone.start <= w._selected < zone.end)

    def test_claude_sundial_tracks_mouse_u(self):
        w = self.w
        index = next(i for i, (key, _, _) in enumerate(demo.VARIANTS) if key == "sundial")
        self.assertTrue(24 <= index < 32)
        w.select_variant(index)
        button = w._previews[index]
        self.assertEqual(w._current._variant, "sundial")
        self.assertIn("sundial", demo._MOUSE_INTERACTIVE)
        for fraction in (0.15, 0.85):
            x = fraction * button.width()
            event = QtGui.QMouseEvent(
                QtCore.QEvent.Type.MouseMove,
                QtCore.QPointF(x, button.height() / 2),
                QtCore.QPointF(button.mapToGlobal(QtCore.QPoint(x, int(button.height() // 2)))),
                QtCore.Qt.MouseButton.NoButton,
                QtCore.Qt.MouseButton.NoButton,
                QtCore.Qt.KeyboardModifier.NoModifier,
            )
            QtWidgets.QApplication.sendEvent(button, event)
            self.assertAlmostEqual(button._mouse_u, fraction, delta=0.03)
        button._t = 1.0
        button._mouse_u = 0.15
        button.update()
        APP.processEvents()
        left = face(button)
        button._mouse_u = 0.85
        button.update()
        APP.processEvents()
        right = face(button)
        self.assertNotEqual(left, right)

    def test_deepseek_compass_tracks_mouse_u(self):
        w = self.w
        index = next(i for i, (key, _, _) in enumerate(demo.VARIANTS) if key == "compass")
        self.assertGreaterEqual(index, 16)
        w.select_variant(index)
        button = w._previews[index]
        self.assertEqual(w._current._variant, "compass")
        self.assertIn("compass", demo._MOUSE_INTERACTIVE)
        for fraction in (0.15, 0.85):
            x = fraction * button.width()
            event = QtGui.QMouseEvent(
                QtCore.QEvent.Type.MouseMove,
                QtCore.QPointF(x, button.height() / 2),
                QtCore.QPointF(button.mapToGlobal(QtCore.QPoint(x, int(button.height() // 2)))),
                QtCore.Qt.MouseButton.NoButton,
                QtCore.Qt.MouseButton.NoButton,
                QtCore.Qt.KeyboardModifier.NoModifier,
            )
            QtWidgets.QApplication.sendEvent(button, event)
            self.assertAlmostEqual(button._mouse_u, fraction, delta=0.03)
        button._t = 1.0
        button._mouse_u = 0.15
        button.update()
        APP.processEvents()
        left = face(button)
        button._mouse_u = 0.85
        button.update()
        APP.processEvents()
        right = face(button)
        self.assertNotEqual(left, right)

    def test_variant_codes_extend_beyond_z_and_cli_parses_deepseek(self):
        codes = [demo._variant_code(i) for i in range(60)]
        self.assertTrue(all(code.isalpha() and code.isupper() for code in codes))
        self.assertEqual(codes[:3], ["A", "B", "C"])
        self.assertEqual((codes[25], codes[26], codes[27], codes[51], codes[52]),
                         ("Z", "AA", "AB", "AZ", "BA"))
        for index, code in enumerate(codes):
            self.assertEqual(demo._variant_index(code), index)
        current = [demo._variant_code(i) for i in range(len(demo.VARIANTS))]
        self.assertEqual(current[:26], [chr(65 + i) for i in range(26)])
        self.assertEqual(current[26:], ["AA", "AB", "AC", "AD", "AE", "AF"])
        self.assertTrue(all(code.isalpha() and code.isupper() for code in current))
        parser = demo._build_parser()
        options = parser.parse_args(["--zone", "claude", "--variant", "af", "--target", "add"])
        self.assertEqual(options.zone, "claude")
        self.assertEqual(options.variant, "AF")
        self.assertEqual(options.target, "add")
        self.assertEqual(demo._variant_index(options.variant), len(demo.VARIANTS) - 1)
        self.assertEqual(demo._variant_index("x"), 23)
        deepseek = parser.parse_args(["--zone", "deepseek", "--variant", "x"])
        self.assertEqual(deepseek.zone, "deepseek")
        self.assertEqual(demo._variant_index(deepseek.variant), 23)
        self.assertEqual(demo._zone_of(24).key, "claude")
        with self.assertRaises(ValueError):
            demo._variant_index("A1")
        with self.assertRaises(ValueError):
            demo._variant_code(-1)
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                parser.parse_args(["--zone", "unknown"])

    def test_cli_claude_zone_renders_shot(self):
        with tempfile.TemporaryDirectory(prefix="mctool-fx-shot-") as tmp:
            target = Path(tmp) / "claude_fx.png"
            rc = demo.main(["buttons_fx_demo.py", "--zone", "claude", "--variant", "AA",
                            "--target", "scan", "--shot", str(target)])
            self.assertEqual(rc, 0)
            self.assertTrue(target.is_file())
            self.assertGreater(target.stat().st_size, 1000)
        flush_deferred_deletes()

    def test_cli_deepseek_zone_renders_shot(self):
        with tempfile.TemporaryDirectory(prefix="mctool-fx-shot-") as tmp:
            target = Path(tmp) / "deepseek_fx.png"
            rc = demo.main(["buttons_fx_demo.py", "--zone", "deepseek", "--variant", "X",
                            "--light", "--target", "add", "--shot", str(target)])
            self.assertEqual(rc, 0)
            self.assertTrue(target.is_file())
            self.assertGreater(target.stat().st_size, 1000)
        flush_deferred_deletes()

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
            w.select_variant(len(demo.VARIANTS) - 1)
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

    def test_pages_glide_smoothly_and_programmatic_jumps_cancel_glide(self):
        from ui.qt_main.smooth import SmoothScrollArea
        w = self.w
        w.resize(700, 560)
        APP.processEvents()
        for index in (0, 1):
            with self.subTest(view=index):
                page = w._pages.widget(index)
                self.assertIsInstance(page, SmoothScrollArea)
                w.set_view(index)
                w.select_variant(0)
                APP.processEvents()
                self.assertIs(w._pages.currentWidget(), page)
                bar = page.verticalScrollBar()
                self.assertGreater(bar.maximum(), 0)
                bar.setValue(0)

                def wheel():
                    event = QtGui.QWheelEvent(
                        QtCore.QPointF(20, 20), QtCore.QPointF(20, 20),
                        QtCore.QPoint(), QtCore.QPoint(0, -120),
                        QtCore.Qt.MouseButton.NoButton,
                        QtCore.Qt.KeyboardModifier.NoModifier,
                        QtCore.Qt.ScrollPhase.NoScrollPhase, False,
                    )
                    page.wheelEvent(event)

                wheel()
                self.assertTrue(page._sw_active)
                self.assertAlmostEqual(page._sw_target, page.wheel_px())
                # 缓动过程是逐帧逼近，不是一次跳到目标。
                page.tick_scroll(page._sw_last + .016)
                self.assertTrue(0 < bar.value() < round(page.wheel_px()))
                for _ in range(40):
                    if not page.tick_scroll(page._sw_last + .016):
                        break
                self.assertFalse(page._sw_busy())
                self.assertEqual(bar.value(), round(page.wheel_px()))

                # 滚动中定位分区：旧的滚轮惯性立即取消，不会把视图拖回去。
                bar.setValue(0)
                wheel()
                self.assertTrue(page._sw_active)
                w.focus_zone("claude")
                APP.processEvents()
                self.assertFalse(page._sw_busy())
                self.assertGreaterEqual(bar.value(), 0)
                # 滚动中切换方案同样取消惯性。
                bar.setValue(0)
                wheel()
                self.assertTrue(page._sw_active)
                w.select_variant(24)
                APP.processEvents()
                self.assertFalse(page._sw_busy())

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
