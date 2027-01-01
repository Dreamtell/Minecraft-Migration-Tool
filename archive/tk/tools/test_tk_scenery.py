"""Tk 插画只占工具栏余量，缩小后仍能操作按钮。独立进程运行。"""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))


class TkSceneryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from _testcfg import use_temp_config
        cfg = use_temp_config("mctool-tk-scenery-")
        cfg.write_text('{"language":"zh","theme":"dark","net_float_on":false}', encoding="utf-8")
        os.environ.update(MCTOOL_LANG="zh", MCTOOL_SECRET_FILE=str(cfg.with_name("secret.json")))
        import tkinter as tk
        from ui.main_window import MigrationGUI
        from ui.tk_scenery import Scenery
        cls.root = tk.Tk()
        cls.addClassCleanup(cls.root.destroy)
        cls.root.attributes("-alpha", 0.0)
        with patch.object(MigrationGUI, "_start_net_status", lambda self: None):
            cls.gui = MigrationGUI(cls.root)
        cls.addClassCleanup(cls.gui._session_log.close)
        cls.root.geometry("1050x1040")
        cls.root.update()
        cls.row = cls.gui.settings_btn.master
        cls.scene = next(w for w in cls.row.master.winfo_children() if isinstance(w, Scenery))

    def test_buttons_keep_their_own_layout_when_hidden_or_reordered(self):
        gui = self.gui
        key = gui._group_of("theme_btn")
        original = gui._resolved_order(key)
        self.addCleanup(gui._apply_button_layout, animate=False)
        self.addCleanup(setattr, gui, "hidden_buttons", gui.hidden_buttons)
        self.addCleanup(setattr, gui, "button_order", gui.button_order.copy())
        self.assertIs(gui._placeable_row([(k, gui._btn_widgets[k]) for k in original]), self.row)
        width = self.scene.winfo_width()
        gui.hidden_buttons = ["theme_btn"]
        gui._apply_button_layout(animate=False)
        self.root.update()
        self.assertFalse(gui.theme_btn.winfo_ismapped())
        self.assertGreater(self.scene.winfo_width(), width)
        gui.hidden_buttons = []
        gui.button_order[key] = list(reversed(original))
        gui._apply_button_layout(animate=False)
        self.root.update()
        self.assertTrue(gui.theme_btn.winfo_ismapped())
        self.assertLessEqual(self.scene.winfo_width(), self.row.winfo_x())
        first, second = (gui._btn_widgets[k] for k in reversed(original))
        self.assertLessEqual(first.winfo_x() + first.winfo_width(), second.winfo_x())

    def test_daylight_and_resizing_reuse_pixels(self):
        from utils.theme import LIGHT_THEME, apply_theme_to_widget_tree
        scene = self.scene
        self.assertTrue(scene._night)
        self.addCleanup(apply_theme_to_widget_tree, scene.master, self.gui.theme)
        night = scene._photo
        apply_theme_to_widget_tree(scene.master, LIGHT_THEME)
        self.assertFalse(scene._night)
        self.assertIsNot(night, scene._photo)
        self.assertEqual(scene["bg"], scene.master["bg"])
        day = scene._photo
        self.root.geometry("1150x1040")
        self.root.update()
        self.assertIs(day, scene._photo)
        self.assertEqual(scene.coords(scene._image)[0], scene.winfo_width() // 2)

    def test_log_buttons_take_priority_over_landscape(self):
        import tkinter as tk
        from ui.tk_scenery import Scenery
        show = tk.Toplevel.deiconify

        def transparent(window):
            window.attributes("-alpha", 0.0)
            show(window)

        with patch("ui.mw_big_view.focus_window"), patch.object(tk.Toplevel, "deiconify", transparent):
            self.gui.open_log_big_view()
        win = self.gui._log_big_view
        self.addCleanup(win.destroy)
        toolbar = self.gui._log_big_toolbar
        scene = toolbar.pack_slaves()[-1]
        self.assertIsInstance(scene, Scenery)
        self.root.update()
        self.assertEqual(scene.itemcget(scene._image, "state"), "normal")
        win.geometry("660x420")
        self.root.update()
        button = self.gui._log_big_full_button
        self.assertTrue(button.winfo_ismapped())
        self.assertEqual(button.winfo_width(), button.winfo_reqwidth())
        if scene.winfo_width() < 100:
            self.assertEqual(scene.itemcget(scene._image, "state"), "hidden")


if __name__ == "__main__":
    unittest.main()
