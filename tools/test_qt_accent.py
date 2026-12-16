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
                for face in (*theme["accent_gradient"], *theme["accent_hover"]):
                    self.assertGreaterEqual(accent._contrast(face, theme["accent_ink"]), 4.5)
            self.assertEqual(original, base)

    def test_settings_preview_toggle_restart_and_reset(self):
        config.save_raw_config({"theme": "dark", "theme_accent": "", "net_float_on": False})
        w = self.window()
        w._open_settings()
        dialog = w._settings_dlg
        picker = dialog.accent_picker
        w.history_btn.grab()
        original = w.history_btn.colors()
        picker.swatches["#8056de"].click()
        self.assertEqual(dialog._theme, w.theme)
        self.assertEqual(w.tabs.theme["card_sel_bar"], w.theme["card_sel_bar"])
        self.assertEqual(w.history_btn.colors(), w.theme["accent_gradient"])
        self.assertEqual(w.fail_btn.colors(), look.BTN_DANGER)
        self.assertNotEqual(w.history_btn.colors(), original)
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
