"""Qt 设置窗补齐 Tk 设置窗的三块:联网分类、CurseForge Key、回滚默认还原范围。

密钥文件和主配置都指到临时目录,绝不碰用户真实的 ~/.minecraft_migrate_secret.json。
"""
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_tmp = tempfile.TemporaryDirectory(prefix="mctool-qt-settings-parity-")
CFG = Path(_tmp.name) / "config.json"
CFG.write_text('{"language":"zh","theme":"dark","net_float_on":false}', encoding="utf-8")
SECRET = Path(_tmp.name) / "secret.json"
os.environ["MCTOOL_CONFIG"] = str(CFG)
os.environ["MCTOOL_SECRET_FILE"] = str(SECRET)
os.environ["MCTOOL_LANG"] = "zh"
os.environ.pop("MCTOOL_CURSEFORGE_KEY", None)          # 开发机上可能设了,会盖住"未设置"的断言
os.environ.pop("MCTOOL_CF_PROXY_URL", None)
os.environ.pop("MCTOOL_CF_PROXY_TOKEN", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

from _testcfg import use_config as _use_config   # noqa: E402
from _testcfg import install_qt_autorelease  # noqa: E402
install_qt_autorelease()
_CFG_PATH = os.environ["MCTOOL_CONFIG"]


def setUpModule():                     # 全量跑时各模块各用各的临时配置
    _use_config(_CFG_PATH)

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402
from utils import config as _cfg  # noqa: E402
from utils import secrets  # noqa: E402

_cfg.CONFIG_FILE = CFG
secrets.SECRET_FILE = SECRET          # import 时已定,这里再钉一次,保证写的是临时文件
APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

FAKE_KEY = "TESTKEY-0123456789abcdef-WXYZ"


def pump(ms):
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        APP.processEvents(QtCore.QEventLoop.AllEvents, 5)
        time.sleep(0.002)


class _Host(QtWidgets.QWidget):
    """设置窗的 parent:只记 toast / log,免得起整个主窗口。"""

    def __init__(self):
        super().__init__()
        self.toasts = []
        self.logs = []

    def toast(self, text, level="info", ms=None, key=None):
        self.toasts.append((level, text))

    def log(self, text, level="INFO"):
        self.logs.append((level, text))


class _Base(unittest.TestCase):
    def setUp(self):
        secrets.clear_key()
        self.host = _Host()

    def tearDown(self):
        secrets.clear_key()
        self.host.deleteLater()
        pump(20)

    def dialog(self, **cfg):
        from ui.qt_main.settings import SettingsDialog
        return SettingsDialog(self.host, cfg)


class RollbackDefaultsTests(_Base):
    def test_order_matches_core(self):
        from core.migrator import _RESTORE_PARTS
        from ui.qt_main.settings import SettingsDialog
        self.assertEqual(tuple(SettingsDialog._ROLLBACK_ORDER), tuple(_RESTORE_PARTS))

    def test_unset_means_all_checked(self):
        d = self.dialog()
        self.assertEqual(d.values()["rollback_parts"],
                         ["mods", "config", "saves", "files", "extras"])

    def test_saved_subset_is_prechecked_and_roundtrips_in_core_order(self):
        d = self.dialog(rollback_parts=["extras", "mods"])          # 存的顺序乱也无所谓
        self.assertEqual(d.values()["rollback_parts"], ["mods", "extras"])
        d._rollback_switches["saves"].toggle()                      # 用户点一下开关
        self.assertEqual(d.values()["rollback_parts"], ["mods", "saves", "extras"])
        self.assertEqual(d._cfg["rollback_parts"], ["mods", "saves", "extras"])   # 立即落地

    def test_cannot_uncheck_the_last_one(self):
        d = self.dialog(rollback_parts=["config"])
        d._rollback_switches["config"].toggle()                     # 用户试图关掉唯一一项
        self.assertTrue(d._rollback_switches["config"].isChecked())  # 被挡回去
        self.assertEqual(d.values()["rollback_parts"], ["config"])

    def test_garbage_config_falls_back_to_something_checked(self):
        d = self.dialog(rollback_parts=["nope", "也不是"])
        self.assertEqual(d.values()["rollback_parts"], ["mods"])
        d2 = self.dialog(rollback_parts="mods")                       # 不是 list
        self.assertEqual(len(d2.values()["rollback_parts"]), 5)


class DialogThemeAndButtonsTests(_Base):
    def test_muted_notes_use_the_dialog_theme(self):
        """说明文字（MutedLabel）的灰色跟设置窗主题走：深色 #aaaaaa、浅色 #6b6b6b。"""
        def note_for(theme):
            d = self.dialog(theme=theme)
            note = next(label for label in d.findChildren(QtWidgets.QLabel)
                        if label.text().startswith("※ 切换主界面实现在下次启动后生效"))
            d.deleteLater()
            return note
        self.assertIn("color: #aaaaaa", note_for("dark").styleSheet())
        self.assertIn("color: #6b6b6b", note_for("light").styleSheet())

    def test_settings_actions_have_semantic_button_kinds(self):
        """动作按钮带语义色；新契约没有「确定/取消」按钮组，只有一个「✕ 关闭」。"""
        d = self.dialog()
        self.assertEqual(d.cf_save_btn.property("kind"), "add")
        self.assertEqual(d.cf_test_btn.property("kind"), "neutral")
        self.assertEqual(d.cf_clear_btn.property("kind"), "danger")
        self.assertEqual(d.sfx_test_btn.property("kind"), "neutral")
        self.assertEqual(d.close_btn.property("kind"), "danger")     # 关闭即完成（改动已落地）
        self.assertIsNone(d.findChild(QtWidgets.QDialogButtonBox))   # 没有「确定/取消」

    def test_tab_bar_does_not_paint_its_own_background(self):
        """药丸是画在窗口底色上的：页签条若自己铺一层主题底色，药丸右侧就会
        多出一条与对话框底色不同的灰带（用户反馈「药丸背景有问题」）。

        关掉动态背景再比：开着背景时这一整条本来就是星云/星空，各处像素本来
        就不一样，测不出「条自己铺了一层底色」。这里要钉的是**条不自己铺底**。
        """
        d = self.dialog(fx_level="off")
        d.resize(760, 620)
        d.show()
        pump(60)
        bar = d._tabs.tabBar()
        img = d.grab().toImage()
        y = bar.height() // 2
        origin = bar.mapTo(d, QtCore.QPoint(0, 0))
        # 最后一颗药丸右侧的空白区：必须与对话框自己的窗口底色一致
        last = bar.tabRect(bar.count() - 1)
        empty_x = origin.x() + last.x() + last.width() + 10
        empty = QtGui.QColor(img.pixel(empty_x, origin.y() + y))
        dialog_bg = QtGui.QColor(img.pixel(10, d.height() - 80))
        self.assertEqual(empty.name(), dialog_bg.name())
        # 药丸之间的间隙同理
        gap_x = origin.x() + bar.tabRect(1).x() - 2
        gap = QtGui.QColor(img.pixel(gap_x, origin.y() + y))
        self.assertEqual(gap.name(), dialog_bg.name())
        d.close()


class SettingsNavigationTests(_Base):
    def test_main_background_selection_also_updates_card_view_backgrounds(self):
        from ui import qt_card_surface
        from ui.qt_main import backdrop
        d = self.dialog()
        self.assertIn("弹窗沿用主窗口取景", d.bg_pick_btn.toolTip())
        self.assertIn("视频和动图取一帧模糊显示", d.bg_pick_btn.toolTip())
        for path in ("custom-card-backdrop.png", "custom-card-video.mp4", ""):
            with (self.subTest(path=path),
                  mock.patch.object(backdrop, "can_load", return_value=True),
                  mock.patch.object(backdrop, "save_raw_config"),
                  mock.patch.object(qt_card_surface, "set_background_for_all") as card_bg):
                d._set_background(path)
                self.assertEqual(d._cfg["main_bg_image"], path)
                card_bg.assert_called_once_with(path)

    def test_resize_keeps_page_and_long_background_name_does_not_widen_form(self):
        name = "scene" * 38 + ".mp4"
        d = self.dialog(main_bg_image=name)
        d.resize(960, 720)
        d.show()
        pump(60)
        self.assertEqual(d._tabs.tabPosition(), QtWidgets.QTabWidget.West)
        self.assertEqual(d.bg_name.toolTip(), name)
        self.assertLess(len(d.bg_name.text()), len(name))
        self.assertTrue(d.bg_name.text().endswith(".mp4"))
        d._tabs.setCurrentIndex(3)
        d.resize(760, 620)
        pump(200)
        self.assertEqual(d._tabs.tabPosition(), QtWidgets.QTabWidget.North)
        self.assertEqual(d._tabs.currentIndex(), 3)
        self.assertTrue(d.btn_tree.isVisible())

    def test_search_and_escape_restore_page_scroll_and_values(self):
        from PySide6 import QtTest
        d = self.dialog()
        d.show()
        pump(60)
        saved = d.values()
        scroll = d._tabs.widget(0).verticalScrollBar()
        scroll.setValue(180)
        self.assertEqual(scroll.value(), 180)
        d.search.setText("回滚 存档")
        pump(40)
        self.assertEqual(d._tabs.currentIndex(), 1)
        self.assertTrue(d._rollback_switches["saves"].isVisible())
        self.assertFalse(d.cf_key_edit.isVisible())
        d.search.setText("托盘")
        self.assertEqual(d._tabs.currentIndex(), 4)
        self.assertTrue(d.close_cards.isVisible())
        QtTest.QTest.keyClick(d.search, QtCore.Qt.Key_Escape)
        pump(60)
        self.assertTrue(d.isVisible())
        self.assertEqual(d._tabs.currentIndex(), 0)
        self.assertEqual(scroll.value(), 180)
        self.assertEqual(d.values(), saved)

    def test_empty_search_results_and_return_do_not_trigger_actions(self):
        from PySide6 import QtTest
        d = self.dialog()
        d.show()
        d.cf_key_edit.setText(FAKE_KEY)
        d.search.setText(FAKE_KEY)
        pump(40)
        self.assertTrue(d.empty.isVisible())
        self.assertFalse(d._tabs.isVisible())
        d.search.setText("curseforge")
        pump(40)
        self.assertTrue(d.cf_key_edit.isVisible())
        QtTest.QTest.keyClick(d.search, QtCore.Qt.Key_Return)
        self.assertTrue(d.isVisible())
        self.assertEqual(d.cf_key_edit.text(), FAKE_KEY)
        self.assertFalse(SECRET.exists())
        d.search.clear()
        self.assertTrue(all(d._tabs.isTabEnabled(i) for i in range(5)))


class ButtonsPageTreeTests(_Base):
    """设置按钮列表的分组、开关、组内排序与键盘操作。"""

    def _dialog(self, theme="dark", **cfg):
        from utils import theme as thememod
        self.host.theme = dict(thememod.DARK_THEME if theme == "dark"
                               else thememod.LIGHT_THEME)
        return self.dialog(theme=theme, **cfg)

    def test_switch_and_arrows_act_on_clicked_row_without_rebuilding(self):
        from PySide6 import QtTest
        d = self._dialog()
        d.show()
        d._tabs.setCurrentIndex(3)
        pump(200)
        tree = d.btn_tree
        tree.topLevelItem(0).setExpanded(False)
        group = tree.topLevelItem(2)
        item = group.child(1)
        pump(40)

        def click(action):
            pos = tree._actions(item)[action].center()
            QtTest.QTest.mouseClick(tree.viewport(), QtCore.Qt.LeftButton, pos=pos)
            pump(20)

        click(0)
        self.assertEqual(d.values()["buttons_hidden"], ["add_mods"])
        self.assertEqual(group.text(1), "5 / 6")
        click(-1)
        self.assertIs(group.child(0), item)
        self.assertEqual(d.values()["button_order"]["mods"][0], "add_mods")
        click(-1)
        self.assertIs(group.child(0), item)
        click(1)
        self.assertIs(group.child(1), item)
        self.assertIs(tree.currentItem(), item)
        self.assertFalse(tree.topLevelItem(0).isExpanded())
        click(0)
        self.assertEqual(d.values()["buttons_hidden"], [])
        self.assertEqual(group.text(1), "6 / 6")

    def test_first_column_stretches_and_status_column_is_fixed(self):
        d = self._dialog()
        h = d.btn_tree.header()
        self.assertEqual(h.sectionResizeMode(0), QtWidgets.QHeaderView.Stretch)
        self.assertEqual(h.sectionResizeMode(1), QtWidgets.QHeaderView.Fixed)
        self.assertEqual(h.sectionSize(1), 90)                # 同 Tk 的 width=90

    def test_group_fold_and_theme_change_keep_counts(self):
        d = self._dialog("dark", buttons_hidden=["add_mods"])
        t = d.btn_tree
        top = t.topLevelItem(2)
        self.assertTrue(t.isHeaderHidden())
        self.assertTrue(t.isFirstColumnSpanned(2, QtCore.QModelIndex()))
        self.assertEqual(top.text(1), "5 / 6")
        old = t.fg.name()
        d.btn_fold.click()
        d.set_theme("light")
        self.assertNotEqual(old, t.fg.name())
        self.assertFalse(top.isExpanded())
        self.assertEqual(top.text(1), "5 / 6")
        d.btn_fold.click()
        self.assertTrue(top.isExpanded())

    def test_keyboard_respects_locked_button_and_group_boundaries(self):
        from PySide6 import QtTest
        d = self._dialog()
        tree = d.btn_tree
        top = tree.topLevelItem(5)
        item = top.child(1)
        tree.setCurrentItem(item)
        QtTest.QTest.keyClick(tree, QtCore.Qt.Key_Space)
        self.assertNotIn("start", d.values()["buttons_hidden"])
        QtTest.QTest.keyClick(tree, QtCore.Qt.Key_Down, QtCore.Qt.AltModifier)
        self.assertIs(top.child(1), item)
        QtTest.QTest.keyClick(tree, QtCore.Qt.Key_Up, QtCore.Qt.AltModifier)
        self.assertIs(top.child(0), item)
        tree.setCurrentItem(top.child(1))
        QtTest.QTest.keyClick(tree, QtCore.Qt.Key_Space)
        self.assertEqual(d.values()["buttons_hidden"], ["history"])

    def test_reorder_and_reset_preserve_other_backend_keys(self):
        d = self._dialog(buttons_hidden=["tk_only", "add_mods"],
                         button_order={"path": ["browse_source", "tk_only", "copy_target"],
                                       "log_left": ["other"]})
        d.btn_tree.setCurrentItem(d.btn_tree.topLevelItem(0).child(1))
        d._move_btn(-1)
        self.assertEqual(d.values()["button_order"]["path"], ["copy_target", "tk_only", "browse_source"])
        d._reset_btns()
        self.assertEqual(d.values()["buttons_hidden"], ["tk_only"])
        self.assertEqual(d.values()["button_order"]["path"], ["browse_source", "tk_only", "copy_target"])
        self.assertEqual(d.values()["button_order"]["log_left"], ["other"])

    def test_reset_defaults_restores_order_and_hidden(self):
        """「恢复默认」以前 NameError（DEFAULT_ORDER 只是构建方法的局部名字）。"""
        d = self._dialog("dark", buttons_hidden=["add_mods"],
                         button_order={"path": ["copy_target", "browse_source"]})
        d._reset_btns()
        self.assertEqual(d.btn_tree.topLevelItem(0).child(0).text(0),
                         "📂 浏览…（来源路径）")
        self.assertEqual(d._cfg["buttons_hidden"], [])


class OnlineTagsTests(_Base):
    def test_default_off_and_roundtrip(self):
        d = self.dialog()
        self.assertFalse(d.values()["online_tags"])
        d.tags_switch.toggle()
        self.assertTrue(d.values()["online_tags"])
        self.assertTrue(d._cfg["online_tags"])                       # 改完立刻写进配置
        self.assertTrue(self.dialog(online_tags=True).values()["online_tags"])

    def test_cache_label_shows_count_and_path(self):
        with mock.patch("core.mod_search.tag_cache_size", return_value=42):
            d = self.dialog()
        txt = d.tag_cache_label.text()
        self.assertIn("42", txt)
        self.assertIn(".minecraft_migrate_tags.json", txt)


class ApplySettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui.qt_main.window import QtMainWindow
        cls.W = QtMainWindow

    def setUp(self):
        self.w = self.W()
        self.w.show()
        pump(30)

    def tearDown(self):
        self.w.hide()
        self.w._close_session_log()
        self.w.deleteLater()
        pump(30)

    def test_button_changes_reach_live_window_and_reopened_settings(self):
        from ui.qt_main.settings import SettingsDialog
        d = SettingsDialog(self.w, self.w.config)
        d.btn_tree.setCurrentItem(d.btn_tree.topLevelItem(0).child(1))
        d._toggle_btn_visible()
        d._move_btn(-1)
        self.assertTrue(self.w._btn_widgets["copy_target"].isHidden())
        self.assertIs(self.w._src_btns_layout.itemAt(0).widget(), self.w._btn_widgets["copy_target"])
        saved = _cfg.load_raw_config()
        self.assertIn("copy_target", saved["buttons_hidden"])
        self.assertEqual(saved["button_order"]["path"][0], "copy_target")
        reopened = SettingsDialog(self.w, saved)
        self.assertEqual(reopened.btn_tree.topLevelItem(0).text(1), "1 / 2")
        reopened._reset_btns()
        self.assertFalse(self.w._btn_widgets["copy_target"].isHidden())
        self.assertEqual(_cfg.load_raw_config()["buttons_hidden"], [])

    def test_online_tags_applied_persisted_and_announced(self):
        self.w.config["online_tags"] = False
        with mock.patch.object(self.w, "toast") as toast:
            self.w._apply_settings({"theme": "dark", "online_tags": True})
        self.assertTrue(self.w.config["online_tags"])
        self.assertTrue(_cfg.load_raw_config()["online_tags"])        # 落盘,Tk 版读同一个键
        self.assertTrue(any("联网分类已开启" in c.args[0] for c in toast.call_args_list))

    def test_online_tags_unchanged_does_not_toast(self):
        self.w.config["online_tags"] = True
        with mock.patch.object(self.w, "toast") as toast:
            self.w._apply_settings({"theme": "dark", "online_tags": True})
        self.assertFalse(any("联网分类" in c.args[0] for c in toast.call_args_list))

    def test_rollback_parts_persisted_in_core_order(self):
        self.w._apply_settings({"theme": "dark", "rollback_parts": ["extras", "config"]})
        self.assertEqual(self.w.config["rollback_parts"], ["config", "extras"])
        self.assertEqual(_cfg.load_raw_config()["rollback_parts"], ["config", "extras"])

    def test_rollback_parts_empty_or_unknown_falls_back_to_all(self):
        self.w._apply_settings({"theme": "dark", "rollback_parts": []})
        self.assertEqual(len(self.w.config["rollback_parts"]), 5)
        self.w._apply_settings({"theme": "dark", "rollback_parts": ["bogus"]})
        self.assertEqual(len(self.w.config["rollback_parts"]), 5)

    def test_rollback_picker_prechecks_what_settings_saved(self):
        """设置里存的范围,正是回滚对话框预勾的范围(两处用同一个键)。"""
        from ui.qt_main.history import PartPickerDialog
        self.w._apply_settings({"theme": "dark", "rollback_parts": ["mods", "files"]})
        saved = self.w.config["rollback_parts"]
        avail = {"mods": 3, "config": 2, "saves": 1, "files": 1, "extras": 4}
        d = PartPickerDialog(None, avail, set(saved), False)
        self.assertEqual(d.selected_parts(), {"mods", "files"})

    def test_without_the_keys_nothing_is_overwritten(self):
        self.w.config["online_tags"] = True
        self.w.config["rollback_parts"] = ["saves"]
        self.w._apply_settings({"theme": "dark"})
        self.assertTrue(self.w.config["online_tags"])
        self.assertEqual(self.w.config["rollback_parts"], ["saves"])


class CurseForgeKeyTests(_Base):
    def test_custom_proxy_editor_stores_one_pair_and_keeps_personal_key(self):
        self.addCleanup(secrets.clear_proxy)
        self.assertTrue(secrets.set_key(FAKE_KEY))
        token = os.urandom(18).hex()
        d = self.dialog()
        self.assertTrue(d.cf_proxy_token.parentWidget().isHidden())
        d.cf_proxy_toggle.click()
        self.assertFalse(d.cf_proxy_token.parentWidget().isHidden())
        self.assertEqual(d.cf_proxy_token.echoMode(), QtWidgets.QLineEdit.Password)
        d.cf_proxy_url.setText("https://proxy.example.test/")
        d._edit_cf_proxy()
        self.assertEqual(self.host.toasts[-1][0], "warn")
        self.assertFalse(secrets.has_proxy())
        d.cf_proxy_token.setText(token)
        with mock.patch("core.mod_search.test_curseforge_key") as net:
            d._test_cf_key()
            net.assert_not_called()
        self.assertNotIn(token, repr(d.values()) + repr(d._sections))
        buttons = d.cf_proxy_token.parentWidget().findChildren(QtWidgets.QPushButton)
        next(b for b in buttons if b.text() == "保存中转").click()
        self.assertEqual(secrets.get_proxy_config(), ("https://proxy.example.test", token))
        self.assertEqual(d.cf_proxy_url.text() + d.cf_proxy_token.text(), "")
        self.assertIn("用户设置", d.cf_status_label.text())
        self._run_test(d, (True, "中转可用")).assert_called_once_with(None)
        self.assertNotIn(token, repr(self.host.logs) + repr(self.host.toasts) + d.cf_status_label.text())
        next(b for b in buttons if b.text() == "清除中转").click()
        self.assertFalse(secrets.has_proxy())
        self.assertEqual(secrets.get_key(), FAKE_KEY)
        self.assertIn(FAKE_KEY[-4:], d.cf_status_label.text())

    def test_proxy_only_runs_test_and_reports_proxy(self):
        token = os.urandom(16).hex()
        with mock.patch.dict(os.environ, MCTOOL_CF_PROXY_URL="https://example.test", MCTOOL_CF_PROXY_TOKEN=token):
            d = self.dialog()
            self.assertIn("环境变量", d.cf_status_label.text())
            net = self._run_test(d, (True, "中转可用"))
            net.assert_called_once_with(None)
            self.assertTrue(d.cf_test_btn.isEnabled())
            self.assertIn("中转可用", self.host.toasts[-1][1])
            self.assertNotIn(token, repr(self.host.logs) + repr(self.host.toasts) + d.cf_status_label.text())
            d.cf_key_edit.setText(FAKE_KEY)
            self._run_test(d, (True, "ok")).assert_called_once_with(FAKE_KEY)
            self.assertEqual(self.host.toasts[-1], ("ok", "✅ CurseForge Key 可用"))

    def test_unreadable_file_does_not_report_clear_success(self):
        d = self.dialog()
        with mock.patch.object(secrets, "clear_key", return_value=False):
            d._clear_cf_key()
        self.assertEqual(self.host.toasts[-1][0], "warn")
        self.assertIn("原文件已保留", self.host.toasts[-1][1])

    def test_status_line_when_unset(self):
        d = self.dialog()
        self.assertIn("未设置", d.cf_status_label.text())

    def test_input_is_masked(self):
        d = self.dialog()
        self.assertEqual(d.cf_key_edit.echoMode(), QtWidgets.QLineEdit.Password)

    def test_save_writes_only_the_secret_file_and_clears_the_box(self):
        d = self.dialog()
        d.cf_key_edit.setText('  "%s"  ' % FAKE_KEY)                # 网页复制常见的脏形态
        d._save_cf_key()
        self.assertEqual(secrets.get_key(), FAKE_KEY)
        self.assertTrue(SECRET.exists())
        self.assertEqual(d.cf_key_edit.text(), "")                   # 存完立刻清空
        self.assertNotIn(FAKE_KEY, d.cf_status_label.text())         # 状态行只有末 4 位 + 指纹
        self.assertIn(FAKE_KEY[-4:], d.cf_status_label.text())
        self.assertNotIn("curseforge_api_key", CFG.read_text(encoding="utf-8"))   # 不进主配置
        self.assertNotIn("curseforge_api_key", repr(d.values()))     # 也不会随「确定」回传
        self.assertEqual(self.host.toasts[-1][0], "ok")

    def test_key_never_reaches_log_or_toast(self):
        d = self.dialog()
        d.cf_key_edit.setText(FAKE_KEY)
        d._save_cf_key()
        blob = repr(self.host.logs) + repr(self.host.toasts)
        self.assertNotIn(FAKE_KEY, blob)
        self.assertTrue(any("指纹" in t for _, t in self.host.logs))

    def test_empty_save_writes_nothing(self):
        d = self.dialog()
        d.cf_key_edit.setText("   ")
        d._save_cf_key()
        self.assertFalse(SECRET.exists())
        self.assertEqual(self.host.toasts[-1][0], "warn")

    def test_clear_removes_the_key(self):
        secrets.set_key(FAKE_KEY)
        d = self.dialog()
        self.assertIn(FAKE_KEY[-4:], d.cf_status_label.text())
        d.cf_key_edit.setText("typed")
        d._clear_cf_key()
        self.assertFalse(secrets.has_key())
        self.assertFalse(SECRET.exists())
        self.assertEqual(d.cf_key_edit.text(), "")
        self.assertIn("未设置", d.cf_status_label.text())

    def test_buttons_do_not_trigger_the_ok_button(self):
        d = self.dialog()
        for b in (d.cf_save_btn, d.cf_test_btn, d.cf_clear_btn):
            self.assertFalse(b.autoDefault())

    def test_test_without_any_key_does_not_hit_the_network(self):
        d = self.dialog()
        with mock.patch("core.mod_search.test_curseforge_key") as net:
            d._test_cf_key()
            pump(60)
        net.assert_not_called()
        self.assertEqual(self.host.toasts[-1][0], "warn")
        self.assertTrue(d.cf_test_btn.isEnabled())

    def _run_test(self, d, result):
        """跑「测试」:网络那层换成假的,等后台线程把结果送回主线程。"""
        with mock.patch("core.mod_search.test_curseforge_key", return_value=result) as net:
            d._test_cf_key()
            self.assertFalse(d.cf_test_btn.isEnabled())               # 测试期间按钮置灰
            self.assertTrue(d._cf_testing)
            end = time.perf_counter() + 3
            while d._cf_testing and time.perf_counter() < end:
                pump(10)
        return net

    def test_test_uses_the_typed_key_and_reports_success_without_leaking(self):
        d = self.dialog()
        d.cf_key_edit.setText(FAKE_KEY)
        net = self._run_test(d, (True, "Key 可用（指纹 abcd1234）"))
        net.assert_called_once_with(FAKE_KEY)                         # 测输入框里的,不是已保存的
        self.assertFalse(d._cf_testing)
        self.assertTrue(d.cf_test_btn.isEnabled())
        self.assertEqual(self.host.toasts[-1], ("ok", "✅ CurseForge Key 可用"))
        self.assertFalse(SECRET.exists())                             # 测试不保存
        self.assertEqual(d.cf_key_edit.text(), FAKE_KEY)              # 也不清空输入框

    def test_test_failure_is_reported_as_warn(self):
        secrets.set_key(FAKE_KEY)
        d = self.dialog()
        net = self._run_test(d, (False, "HTTP 403"))
        net.assert_called_once_with(None)                             # 输入框空 → 测已保存的
        self.assertEqual(self.host.toasts[-1][0], "warn")
        self.assertTrue(any(lv == "ERROR" and "HTTP 403" in t for lv, t in self.host.logs))

    def test_test_exception_is_redacted(self):
        d = self.dialog()
        d.cf_key_edit.setText(FAKE_KEY)
        boom = RuntimeError("request failed: x-api-key: %s" % FAKE_KEY)
        with mock.patch("core.mod_search.test_curseforge_key", side_effect=boom):
            d._test_cf_key()
            end = time.perf_counter() + 3
            while d._cf_testing and time.perf_counter() < end:
                pump(10)
        self.assertNotIn(FAKE_KEY, repr(self.host.logs) + repr(self.host.toasts))

    def test_second_click_while_testing_is_ignored(self):
        d = self.dialog()
        d.cf_key_edit.setText(FAKE_KEY)
        gate = threading.Event()

        def slow(key=None):
            gate.wait(2)
            return True, "ok"

        with mock.patch("core.mod_search.test_curseforge_key", side_effect=slow) as net:
            d._test_cf_key()
            d._test_cf_key()
            d._test_cf_key()
            gate.set()
            end = time.perf_counter() + 3
            while d._cf_testing and time.perf_counter() < end:
                pump(10)
        self.assertEqual(net.call_count, 1)

    def test_closing_the_dialog_mid_test_does_not_crash(self):
        d = self.dialog()
        d.cf_key_edit.setText(FAKE_KEY)
        gate = threading.Event()

        def slow(key=None):
            gate.wait(2)
            return True, "ok"

        with mock.patch("core.mod_search.test_curseforge_key", side_effect=slow):
            d._test_cf_key()
            d.deleteLater()
            pump(30)
            gate.set()
            pump(150)                      # 线程这时去 emit 一个已销毁的对象:不能抛到主线程


if __name__ == "__main__":
    unittest.main()
