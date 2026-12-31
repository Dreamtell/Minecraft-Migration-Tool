"""Qt 主题色的实际设置入口、配置往返和控件配色。"""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["MCTOOL_LANG"] = "zh"
from _testcfg import install_qt_autorelease, use_temp_config

use_temp_config("mctool-accent-")
install_qt_autorelease()
from PySide6 import QtGui, QtWidgets
from ui.qt_main import accent, look
from ui.qt_main.grad_button import GradientButton
from ui.qt_main.window import QtMainWindow
from utils import config
from utils.theme import DARK_THEME, LIGHT_THEME

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class AccentTests(unittest.TestCase):
    def window(self):
        window = QtMainWindow()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window._close_session_log)
        self.addCleanup(window.hide)
        window.show()
        APP.processEvents()
        return window

    def test_palette_preserves_defaults_and_handles_extremes(self):
        for base in (DARK_THEME, LIGHT_THEME):
            original = dict(base)
            for invalid in (None, "", "#ffgghh", "red", [], 123):
                self.assertIs(accent.palette(base, invalid), base)
            for color in (*accent.AccentPicker.COLORS, "#FFFFFF", "#000000", "#808080"):
                theme = accent.palette(base, color)
                self.assertEqual(theme["theme_accent"], color.lower())
                self.assertGreaterEqual(accent._contrast(theme["card_sel_bar"], base["entry_bg"]), 3)
                self.assertEqual(theme["accent_ink"], "#ffffff")
                self.assertEqual(theme["tab_num_sel_fg"], "#ffffff")
                self.assertGreaterEqual(accent._contrast(theme["accent_fill"], theme["accent_ink"]), 4.5)
            self.assertEqual(original, base)

    def test_accent_preserves_button_states(self):
        for base in (DARK_THEME, LIGHT_THEME):
            custom = accent.palette(base, "#da941b")
            self.assertEqual(look.button_rules(base), look.button_rules(custom))
            for kind in ("neutral", "theme"):
                button = GradientButton("测试", kind=kind, theme=base)
                self.addCleanup(button.deleteLater)
                for enabled, hover, press in ((True, 0, 0), (True, 1, 0), (True, 1, 1), (False, 0, 0)):
                    with self.subTest(kind=kind, dark=look.is_dark(base), enabled=enabled, hover=hover, press=press):
                        button.setEnabled(enabled)
                        button._on_hover(hover)
                        button._on_press(press)
                        button.set_theme(base)
                        original = button.grab().toImage()
                        button.set_theme(custom)
                        self.assertEqual(button.grab().toImage(), original)

    def test_settings_preview_toggle_restart_and_reset(self):
        config.save_raw_config({"theme": "dark", "theme_accent": "", "net_float_on": False})
        w = self.window()
        w._open_settings()
        dialog = w._settings_dlg
        picker = dialog.accent_picker
        original_tab = w.tabs.theme["card_sel_bar"]
        original_style = picker.custom.styleSheet()
        original = w.history_btn.colors()
        picker.swatches["#8056de"].click()
        self.assertEqual(dialog._theme, w.theme)
        self.assertEqual(w.tabs.theme["card_sel_bar"], w.theme["card_sel_bar"])
        self.assertNotEqual(w.tabs.theme["card_sel_bar"], original_tab)
        _, _, fill, ink = w.tabs.bar._tab_colors()
        self.assertEqual(ink.name(), "#ffffff")
        self.assertEqual(fill.name(), w.theme["accent_fill"])
        # 设置分类使用浅着色底和原色指示条，分别验证侧栏和窄窗顶栏的实际绘制。
        bar = dialog._tabs.tabBar()
        for width, vertical in ((960, True), (700, False)):
            dialog.resize(width, 720)
            APP.processEvents()
            self.assertEqual(bar._vertical(), vertical)
            image = bar.grab().toImage()
            rect = bar._pill_rect(bar.currentIndex())
            scale = image.devicePixelRatio()
            x = rect.left() + 1 if vertical else rect.center().x()
            y = rect.center().y() if vertical else rect.bottom() - 1
            stripe = image.pixelColor(round(x * scale), round(y * scale))
            self.assertEqual(stripe.name(), w.theme["card_sel_bar"])
            face = image.pixelColor(round((rect.left() + 8) * scale), round(rect.center().y() * scale))
            self.assertGreaterEqual(accent._contrast(bar._fg, face.name()), 4.5)
            self.assertEqual(bar._tint.name(), stripe.name())
        self.assertEqual(picker.custom.styleSheet(), original_style)
        self.assertFalse(picker.custom.icon().isNull())
        self.assertEqual(w.history_btn.colors(), original)
        self.assertEqual(w.theme_btn.colors(), look.BTN_THEME)
        self.assertEqual(w.fail_btn.colors(), look.BTN_DANGER)
        self.assertEqual(config.load_raw_config()["theme_accent"], "#8056de")
        with patch.object(w, "_play_theme_reveal"):
            w._toggle_theme()
        self.assertFalse(look.is_dark(w.theme))
        self.assertEqual(dialog.theme_seg.value(), "light")
        self.assertEqual(w.theme["theme_accent"], picker.value())
        dialog.theme_seg.setValue("dark", emit=True)
        self.assertTrue(look.is_dark(w.theme))
        self.assertEqual(dialog._theme, w.theme)
        dialog.close()
        w.hide()
        restarted = self.window()
        self.assertEqual(restarted.theme, w.theme)
        restarted._open_settings()
        picker = restarted._settings_dlg.accent_picker
        self.assertEqual(picker.value(), "#8056de")
        picker.reset.click()
        self.assertTrue(picker.custom.icon().isNull())
        self.assertIs(restarted.theme, DARK_THEME)
        self.assertEqual(restarted.history_btn.colors(), original)
        self.assertEqual(config.load_raw_config()["theme_accent"], "")
        restarted._settings_dlg.close()

    def test_custom_color_cancel_and_accept(self):
        picker = accent.AccentPicker("#367be8", LIGHT_THEME)
        self.addCleanup(picker.deleteLater)
        changes = []
        picker.changed.connect(changes.append)
        for accept in (False, True):
            picker.custom.click()
            APP.processEvents()
            dialog = next(d for d in picker.findChildren(QtWidgets.QColorDialog) if d.isVisible())
            dialog.setCurrentColor(QtGui.QColor("#2e614e"))
            if accept:
                dialog.accept()
            else:
                dialog.reject()
                self.assertEqual(picker.value(), "#367be8")
                self.assertEqual(changes, [])
        self.assertEqual(changes, ["#2e614e"])
        self.assertEqual(picker.value(), "#2e614e")


if __name__ == "__main__":
    unittest.main()
