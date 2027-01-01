"""Qt 设置窗：分类导航、搜索、流畅滚动、即时应用和独立保存的连接凭据。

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


def page(dialog, key):
    tabs = dialog._tabs
    return next(tabs.widget(i) for i in range(tabs.count()) if tabs.widget(i).objectName() == key)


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


class LanguageSwitchTests(_Base):
    def setUp(self):
        super().setUp()
        from utils import i18n
        self.addCleanup(CFG.write_bytes, CFG.read_bytes())
        self.addCleanup(i18n.install_qt)
        self.addCleanup(i18n.set_language_qt, i18n.language())

    def test_builtin_video_is_opt_in_clearable_and_translated(self):
        from ui import qt_card_surface
        from ui.qt_main import backdrop
        with (mock.patch.object(backdrop, "has_multimedia", return_value=True),
              mock.patch.object(qt_card_surface, "set_background_for_all") as cards):
            d = self.dialog()
            d.resize(660, 460)
            d.show()
            self.assertEqual(backdrop.current_path(), "")
            self.assertFalse(d.bg_clear_btn.isVisible())
            self.assertTrue(d.bg_sample_btn.isVisible())
            cards.assert_not_called()
            d.bg_sample_btn.click()
            self.assertEqual(backdrop.current_selection(), backdrop.BUILTIN_VIDEO)
            self.assertEqual(d.bg_name.toolTip(), "示例视频")
            self.assertTrue(d.bg_off_x.isVisible())
            cards.assert_called_once_with(str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"
                                              / "assets" / "backgrounds" / "main.mp4"))
            d.lang_seg.setValue("en", emit=True)
            pump(60)
            self.assertEqual(d.bg_sample_btn.text(), "Sample")
            self.assertEqual(d.bg_name.toolTip(), "Sample video")
            # 无字体的 offscreen 平台可能由主题色控件撑宽。核对展开取景区不额外增宽。
            expanded = page(d, "look").horizontalScrollBar().maximum()
            d.bg_clear_btn.click()
            pump(60)
            self.assertEqual(expanded, page(d, "look").horizontalScrollBar().maximum())
            self.assertEqual(backdrop.current_selection(), "")
            self.assertFalse(d.bg_off_x.isVisible())
            self.assertTrue(d.bg_sample_btn.isVisible())
            cards.assert_called_with("")

    def test_missing_builtin_video_preserves_custom_background(self):
        from ui.qt_main import backdrop
        d = self.dialog(main_bg_image="local.png")
        with (mock.patch.object(sys, "_MEIPASS", _tmp.name, create=True),
              mock.patch.object(backdrop, "has_multimedia", return_value=True),
              mock.patch.object(backdrop, "apply_to_all") as apply):
            d.bg_sample_btn.click()
            apply.assert_not_called()
        self.assertEqual(d._cfg["main_bg_image"], "local.png")
        self.assertEqual(d.bg_name.toolTip(), "local.png")
        self.assertIn("内置示例", self.host.toasts[-1][1])

    def test_translation_keeps_folds_search_and_custom_controls(self):
        from utils import i18n
        from core.extra_presets import describe
        from ui.qt_main.history import PartPickerDialog

        d = self.dialog(net_float_size=60, rename_marker="【新】")
        d.cf_proxy_toggle.setChecked(True)
        d.cf_proxy_token.setText("设置")
        group = d.btn_tree.topLevelItem(0)
        group.setExpanded(False)
        d.search.setText("语言")
        d.lang_seg.setValue("en", emit=True)
        self.assertTrue(i18n.active())
        self.assertEqual(d.search.text(), "语言")
        self.assertIs(d._tabs.currentWidget(), page(d, "look"))
        self.assertFalse(d._tabs.isHidden())
        self.assertTrue(d._tabs.isTabEnabled(d._tabs.currentIndex()))
        self.assertEqual(d.close_cards.value(), "ask")
        self.assertIn("Minimize", d.close_cards.accessibleName())
        self.assertEqual(d.scroll_stepper.plus_btn.toolTip(), "Increase scroll speed")
        self.assertEqual(d.float_size_seg.items()[-1][:2], ("60 px", "60"))
        self.assertEqual(d.marker_seg.value(), "【新】")
        self.assertIn("Path", group.text(0))
        self.assertFalse(group.isExpanded())
        self.assertIn("Shaders", describe("shaderpacks/"))
        self.assertIn("Mods", PartPickerDialog._label_for("mods", 1))
        d.search.setText("custom proxy")
        self.assertIs(d._tabs.currentWidget(), page(d, "mods"))
        d.search.clear()
        self.assertTrue(d.cf_proxy_toggle.isChecked())
        self.assertEqual(d.cf_proxy_token.text(), "设置")
        self.assertFalse(SECRET.exists())
        d.lang_seg.setValue("zh", emit=True)
        self.assertFalse(i18n.active())
        self.assertIn("路径区", group.text(0))
        self.assertIn("光影包", describe("shaderpacks/"))
        self.assertIn("模组", PartPickerDialog._label_for("mods", 1))
        self.assertEqual(QtWidgets.QLabel("设置").text(), "设置")

    def test_switch_reuses_extra_file_check(self):
        self.host.source_path = str(CFG.parent)
        self.host.extra_text = QtWidgets.QPlainTextEdit(self.host)
        self.host.extra_text.setPlainText(f"{CFG.name}\nmissing.txt")
        d = self.dialog()
        before = d.extra_status_label.text()
        self.assertIn("找得到 1 条", before)
        with mock.patch("ui.qt_main.settings._check_extra_files") as check:
            d.lang_seg.setValue("en", emit=True)
            self.assertIn("2 entries, 1 of them found", d.extra_status_label.text())
            self.assertIn("missing.txt", d.extra_status_label.toolTip())
            d.lang_seg.setValue("zh", emit=True)
            self.assertEqual(d.extra_status_label.text(), before)
            check.assert_not_called()

    def test_switch_from_english_saves_only_language_and_reports_save_failure(self):
        from utils import i18n
        i18n.set_language_qt("en")
        i18n.install_qt()
        d = self.dialog(theme="light")
        _cfg.save_raw_config({"theme": "dark", "external_value": 42})
        before = _cfg.load_raw_config()
        d.lang_seg.setValue("zh", emit=True)
        self.assertEqual(d.heading.text(), "设置")
        self.assertEqual(_cfg.load_raw_config(), dict(before, language="zh"))
        with mock.patch.object(_cfg, "save_raw_config", return_value=False) as save:
            d.lang_seg.setValue("en", emit=True)
            save.assert_called_once_with({"language": "en"})
        self.assertEqual(d.heading.text(), "Settings")
        self.assertEqual(self.host.toasts[-1][0], "warn")
        self.assertIn("could not be saved", self.host.toasts[-1][1])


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
        self.assertTrue(d._rollback_switches["mods"].isChecked())
        self.assertIn("1 / 5", d.rollback_toggle.text())
        d2 = self.dialog(rollback_parts="mods")                       # 不是 list
        self.assertEqual(len(d2.values()["rollback_parts"]), 5)


class DialogThemeAndButtonsTests(_Base):
    def test_muted_notes_use_the_dialog_theme(self):
        """说明文字（MutedLabel）的灰色跟设置窗主题走：深色 #aaaaaa、浅色 #6b6b6b。"""
        def note_for(theme):
            d = self.dialog(theme=theme)
            note = next(label for label in d.findChildren(QtWidgets.QLabel)
                        if label.text().startswith("打开卡片视图时向 Modrinth"))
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

        def pixel(x, y):
            scale = img.devicePixelRatio()
            return img.pixelColor(round(x * scale), round(y * scale))

        empty = pixel(empty_x, origin.y() + y)
        dialog_bg = pixel(10, d.height() - 80)
        self.assertEqual(empty.name(), dialog_bg.name())
        # 药丸之间的间隙同理
        gap_x = origin.x() + bar.tabRect(1).x() - 2
        gap = pixel(gap_x, origin.y() + y)
        self.assertEqual(gap.name(), dialog_bg.name())
        d.close()


class SettingsNavigationTests(_Base):
    def test_seven_categories_have_distinct_responsibilities_and_fit_both_layouts(self):
        d = self.dialog(main_bg_image="scene.mp4")
        groups = {
            "look": (d.theme_seg, d.lang_seg, d.accent_picker, d.bg_pick_btn, d.bg_off_y, d.gpu_seg),
            "input": (d.scroll_stepper, d.blank_exit_switch, d.sfx_switch, d.feel_seg),
            "buttons": (d.btn_tree, d.btn_fold),
            "migrate": (d.confirm_switch, d.countdown_slider, d.rename_switch, d.history_slider,
                        d.rollback_toggle, d.extra_status_label),
            "mods": (d.match_switch, d.tags_switch, d.cf_key_edit, d.cf_proxy_token, d.float_switch),
            "alerts": (d.toast_switch, d.msg_outside_switch, d.silent_switch, d.close_cards),
            "links": (d.open_cfg_btn, *d.link_buttons.values()),
        }
        tabs = d._tabs
        self.assertEqual([tabs.widget(i).objectName() for i in range(tabs.count())], list(groups))
        d.resize(960, 720)
        d.show()
        pump(60)
        self.assertEqual(page(d, "look").verticalScrollBar().maximum(), 0)
        for key, controls in groups.items():
            with self.subTest(category=key):
                self.assertTrue(all(page(d, key).isAncestorOf(widget) for widget in controls))
        d.resize(660, 460)
        d.rollback_toggle.setChecked(True)
        d.cf_proxy_toggle.setChecked(True)
        d.float_switch.setChecked(True)
        pump(40)
        bar = tabs.tabBar()
        for index in range(tabs.count()):
            with self.subTest(narrow=tabs.tabText(index)):
                self.assertEqual(bar.tabToolTip(index), "")
                self.assertEqual(bar.accessibleTabName(index), tabs.tabText(index))
                tabs.setCurrentIndex(index)
                pump(30)
                self.assertTrue(bar.rect().contains(bar.tabRect(index)))
                self.assertEqual(tabs.currentWidget().horizontalScrollBar().maximum(), 0)
                self.assertEqual(d.context_label.text(), tabs.tabText(index))
        self.assertEqual(page(d, "buttons").verticalScrollBar().maximum(), 0)
        self.assertGreater(d.btn_tree.verticalScrollBar().maximum(), 0)

    def test_very_long_missing_folder_stays_inside_the_migration_page(self):
        self.host.extra_text = QtWidgets.QPlainTextEdit("missing-folder-" * 12, self.host)
        self.host.source_path = _tmp.name
        d = self.dialog()
        p = page(d, "migrate")
        d._tabs.setCurrentWidget(p)
        d.resize(660, 460)
        d.show()
        pump(60)
        self.assertEqual(p.horizontalScrollBar().maximum(), 0)
        self.assertIn("missing-folder-" * 12, d.extra_status_label.toolTip())
        d.search.setText("missing-folder")
        self.assertTrue(d.empty.isVisible())

    def test_search_prefers_categories_and_titles_and_only_reveals_relevant_options(self):
        self.host._apply_settings = mock.Mock()
        d = self.dialog(main_bg_image="private-scene-447.mp4")
        d.show()
        d.cf_proxy_token.setText(FAKE_KEY)
        d._tabs.setCurrentWidget(page(d, "buttons"))
        for words, key, widget in (
                ("历史", "migrate", d.history_slider),
                ("配置", "links", d.open_cfg_btn),
                ("模组", "mods", d.match_switch),
                ("按钮", "buttons", d.btn_tree),
                ("按钮音效", "input", d.sfx_switch),
                ("按钮 排序", "buttons", d.btn_tree),
                ("选择主题色", "look", d.accent_picker),
                ("网络延迟", "mods", d.float_switch),
                ("回滚 存档", "migrate", d._rollback_switches["saves"]),
                ("中转令牌", "mods", d.cf_proxy_token),
                ("浮标 阴影", "mods", d.float_shadow_switch),
                ("gPu", "look", d.gpu_seg)):
            with self.subTest(words=words):
                d.search.setText(words)
                self.assertIs(d._tabs.currentWidget(), page(d, key))
                self.assertTrue(widget.isVisible())
                self.assertFalse(d.float_switch.isChecked())
        self.assertEqual(d.context_label.text(), "匹配 1 个分区")
        d.search.setText("迁移")
        self.assertFalse(d.rollback_toggle.isChecked())
        d.search.setText("模组平台")
        self.assertFalse(d.cf_proxy_toggle.isChecked())
        self.assertTrue(d.float_shadow_switch.isHidden())
        for private in ("private-scene-447", FAKE_KEY):
            d.search.setText(private)
            self.assertTrue(d.empty.isVisible())
        d.search.clear()
        self.assertIs(d._tabs.currentWidget(), page(d, "buttons"))
        self.assertEqual(d.cf_proxy_token.text(), FAKE_KEY)
        self.host._apply_settings.assert_not_called()

    def test_search_locates_collapsed_button_and_restores_group_and_inner_scroll(self):
        self.host._apply_settings = mock.Mock()
        d = self.dialog()
        d.resize(760, 520)
        d._tabs.setCurrentWidget(page(d, "buttons"))
        d.show()
        pump(70)
        tree = d.btn_tree
        group = tree.topLevelItem(tree.topLevelItemCount() - 1)
        group.setExpanded(False)
        tree.verticalScrollBar().setValue(80)
        d.search.setText("按钮 清空日志")
        pump(50)
        item = group.child(group.childCount() - 1)
        self.assertTrue(group.isExpanded())
        self.assertTrue(tree.viewport().rect().contains(tree.visualItemRect(item).center()))
        self.assertIn("log_clear", tree._search_rows)
        d.search.clear()
        pump(30)
        self.assertFalse(group.isExpanded())
        self.assertEqual(tree.verticalScrollBar().value(), 80)
        self.assertFalse(tree._search_rows)
        self.host._apply_settings.assert_not_called()

    def test_rollback_disclosure_reveals_options_and_updates_count_without_saving_on_open(self):
        self.host._apply_settings = mock.Mock()
        d = self.dialog(rollback_parts=["mods", "config"])
        d.resize(660, 460)
        p = page(d, "migrate")
        d._tabs.setCurrentWidget(p)
        d.show()
        pump(40)
        self.assertIn("2 / 5", d.rollback_toggle.text())
        self.assertFalse(d._rollback_switches["saves"].isVisible())
        p.ensureWidgetVisible(d.rollback_toggle, 0, 2)
        d.rollback_toggle.click()
        pump(60)
        self.host._apply_settings.assert_not_called()
        last = d._rollback_switches["extras"]
        self.assertTrue(last.isVisible())
        self.assertTrue(p.viewport().rect().contains(last.mapTo(p.viewport(), last.rect().center())))
        last.toggle()
        self.assertIn("3 / 5", d.rollback_toggle.accessibleName())
        self.assertEqual(d.values()["rollback_parts"], ["mods", "config", "extras"])
        self.host._apply_settings.assert_called_once()

    def test_collapsing_details_never_paints_controls_in_an_oversized_section(self):
        from PySide6.QtTest import QTest

        class PaintTrace(QtCore.QObject):
            def eventFilter(self, obj, event):
                if event.type() == QtCore.QEvent.Paint and not detail.isVisible():
                    frames.append(geometry())
                return False

        def geometry():
            return section.height(), toggle.mapTo(p.viewport(), QtCore.QPoint()).y()

        d = self.dialog(net_float_on=False)
        d.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
        trace = PaintTrace()
        for key, size, section, toggle, detail in (
                ("mods", (960, 720), d._cf_section, d.cf_proxy_toggle, d.cf_proxy_url),
                ("migrate", (660, 460), d._rollback_section, d.rollback_toggle, d._rollback_switches["mods"]),
                ("mods", (660, 460), d._float_section, d.float_switch, d.float_dock_switch)):
            with self.subTest(section=section.head.text()):
                p = page(d, key)
                d._tabs.setCurrentWidget(p)
                d.resize(*size)
                d.show()
                pump(40)
                p.ensureWidgetVisible(toggle, 0, 6)
                QTest.mouseClick(toggle, QtCore.Qt.LeftButton)
                pump(40)
                self.assertTrue(detail.isVisible())
                expanded = section.height()
                frames = []
                section.installEventFilter(trace)
                try:
                    QTest.mouseClick(toggle, QtCore.Qt.LeftButton)
                    pump(50)
                finally:
                    section.removeEventFilter(trace)
                self.assertFalse(detail.isVisible())
                self.assertLess(section.height(), expanded)
                # 允许滚动条随内容缩短而退回，但不能先画一帧旧高度再跳回去。
                self.assertEqual(set(frames), {geometry()})
                d.hide()

    def test_clearing_background_does_not_scroll_to_next_section(self):
        from PySide6.QtTest import QTest
        from ui.qt_main import backdrop
        d = self.dialog(main_bg_image="scene.png")
        d.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
        d.resize(660, 460)
        d.show()
        pump(40)
        p = page(d, "look")
        p.ensureWidgetVisible(d.bg_clear_btn, 0, 12)
        d.bg_clear_btn.setFocus()
        before = p.verticalScrollBar().value()
        with (mock.patch.object(backdrop, "current_path", return_value=""),
              mock.patch.object(backdrop, "apply_to_all")):
            QTest.mouseClick(d.bg_clear_btn, QtCore.Qt.LeftButton)
            pump(40)
        self.assertFalse(d.bg_off_x.isVisible())
        self.assertIs(d.focusWidget(), d.bg_pick_btn)
        self.assertEqual(p.verticalScrollBar().value(), before)

    def test_card_selection_has_one_flush_border_and_an_inactive_gap(self):
        from utils.theme import LIGHT_THEME
        d = self.dialog(theme="light", close_action="tray")
        d.close_cards.setFixedWidth(503)  # 扣除两道间隔后不能被三整除
        accent = QtGui.QColor(LIGHT_THEME["card_sel_bar"])
        for widget, values in ((d.theme_seg, ("light", "dark")),
                               (d.close_cards, ("tray", "exit", "ask"))):
            widget.set_theme(LIGHT_THEME)
            n = len(values)
            self.assertEqual(widget._index_at(0), 0)
            self.assertEqual(widget._index_at(widget.width() - 1), n - 1)
            for i in range(1, n):
                self.assertEqual(widget._index_at(i * widget.width() / n), -1)
            for i, value in enumerate(values):
                widget.setValue(value)
                for focused in (False, True):
                    with (self.subTest(value=value, focused=focused),
                          mock.patch.object(widget, "hasFocus", return_value=focused)):
                        img = widget.grab().toImage()
                        w, h = img.width(), img.height()
                        x = round((i + .5) * w / n)
                        # 焦点只加粗原描边，顶底边之间及卡间不应多画一圈。
                        line = [img.pixelColor(x, y) == accent for y in range(6)]
                        self.assertEqual(line, [True, True, focused, False, False, False])
                        self.assertEqual(img.pixelColor(x, h - 1), accent)
                        self.assertNotEqual(img.pixelColor(w // n, 0), accent)
                        if i in (0, n - 1):
                            self.assertEqual(img.pixelColor(0 if i == 0 else w - 1, h // 2), accent)

    def test_segment_fill_and_hit_area_reach_track_edges(self):
        from utils.theme import LIGHT_THEME
        d = self.dialog()
        for widget in (d.lang_seg, d.gpu_seg):
            widget.set_theme(LIGHT_THEME)
            items = widget.items()
            self.assertEqual(widget._index_at(widget.width()), -1)
            for i in (0, len(items) - 1):
                widget.setValue(items[i][1])
                self.assertEqual(widget._index_at(0 if i == 0 else widget.width() - 1), i)
                with mock.patch.object(widget, "hasFocus", return_value=False):
                    img = widget.grab().toImage()
                w, h = img.width(), img.height()
                x = round((i + .5) * w / len(items))
                for point in ((x, 0), (x, h - 1), (0 if i == 0 else w - 1, h // 2)):
                    self.assertEqual(img.pixelColor(*point), widget._accent())

    def test_keyboard_switches_theme_and_close_action(self):
        from PySide6.QtTest import QTest
        self.host._apply_settings = mock.Mock()
        d = self.dialog(theme="light", close_action="ask")
        d.show()
        d.theme_seg.setFocus()
        QTest.keyClick(d.theme_seg, QtCore.Qt.Key_Right)
        self.assertEqual(d.values()["theme"], "dark")
        d._tabs.setCurrentWidget(page(d, "alerts"))
        d.close_cards.setFocus()
        QTest.keyClick(d.close_cards, QtCore.Qt.Key_Left)
        self.assertEqual(d.values()["close_action"], "exit")
        self.assertEqual(self.host._apply_settings.call_count, 2)

    def test_main_background_selection_also_updates_card_view_backgrounds(self):
        from ui import qt_card_surface
        from ui.qt_main import backdrop
        d = self.dialog()
        d.show()
        self.assertFalse(d.bg_off_x.isVisible())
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
                for widget in (d.bg_off_x, d.bg_off_y, d.bg_center_btn, d.bg_clear_btn):
                    self.assertEqual(widget.isVisible(), bool(path))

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
        d._tabs.setCurrentWidget(page(d, "buttons"))
        d.resize(760, 620)
        pump(200)
        self.assertEqual(d._tabs.tabPosition(), QtWidgets.QTabWidget.North)
        self.assertIs(d._tabs.currentWidget(), page(d, "buttons"))
        self.assertTrue(d.btn_tree.isVisible())

    def test_search_and_escape_restore_page_scroll_and_values(self):
        from PySide6 import QtTest
        self.host._apply_settings = mock.Mock()
        d = self.dialog()
        d.resize(760, 520)
        d._tabs.setCurrentWidget(page(d, "mods"))
        d.cf_proxy_toggle.setChecked(True)
        d.show()
        pump(60)
        saved = d.values()
        scroll = page(d, "mods").verticalScrollBar()
        scroll.setValue(180)
        self.assertEqual(scroll.value(), 180)
        d.search.setText("回滚 存档")
        pump(40)
        self.assertIs(d._tabs.currentWidget(), page(d, "migrate"))
        self.assertTrue(d._rollback_switches["saves"].isVisible())
        self.assertFalse(d.cf_key_edit.isVisible())
        d.search.setText("托盘")
        self.assertIs(d._tabs.currentWidget(), page(d, "alerts"))
        self.assertTrue(d.close_cards.isVisible())
        QtTest.QTest.keyClick(d.search, QtCore.Qt.Key_Escape)
        pump(60)
        self.assertTrue(d.isVisible())
        self.assertIs(d._tabs.currentWidget(), page(d, "mods"))
        self.assertTrue(d.cf_proxy_toggle.isChecked())
        self.assertFalse(d.rollback_toggle.isChecked())
        self.assertEqual(scroll.value(), 180)
        self.assertEqual(d.values(), saved)
        self.host._apply_settings.assert_not_called()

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
        self.assertTrue(all(d._tabs.isTabEnabled(i) for i in range(d._tabs.count())))


class SettingsScrollTests(_Base):
    def setUp(self):
        super().setUp()
        self.d = self.dialog(theme="dark")
        self.d.resize(900, 580)
        # 在确实有长内容的页验证惯性和快照。默认外观页不应为测试人为撑长。
        self.d._tabs.setCurrentWidget(page(self.d, "migrate"))
        self.d.rollback_toggle.setChecked(True)
        self.d.show()
        pump(60)
        self.page = self.d._tabs.currentWidget()
        self.bar = self.page.verticalScrollBar()
        self.assertGreater(self.bar.maximum(), 200)

    def wheel(self, angle=-120, pixel=0):
        vp = self.page.viewport()
        pos = vp.rect().center()
        event = QtGui.QWheelEvent(QtCore.QPointF(pos), QtCore.QPointF(vp.mapToGlobal(pos)),
                                  QtCore.QPoint(0, pixel), QtCore.QPoint(0, angle),
                                  QtCore.Qt.NoButton, QtCore.Qt.NoModifier, QtCore.Qt.NoScrollPhase, False)
        APP.sendEvent(vp, event)
        self.assertTrue(event.isAccepted())

    def assert_still(self):
        self.assertFalse(self.page._layers)
        self.assertFalse(self.page._sw_busy())
        self.assertFalse(self.page._watching)
        self.assertFalse(self.page._idle.isActive())

    def test_pixel_gesture_reuses_one_snapshot_and_restores_children(self):
        from ui.qt_main.settings import _SectionCache
        layer = self.page.findChildren(_SectionCache)[0]
        self.assertFalse(layer.isEnabled())
        layer.prepare()
        self.assertIsNotNone(layer.pix)
        key = layer.pix.cacheKey()
        for n in (1, 2, 3):
            self.wheel(0, -12)
            self.page.viewport().grab()
            self.assertEqual(self.bar.value(), n * 12)
            self.assertTrue(layer.isEnabled())
            self.assertEqual(layer.pix.cacheKey(), key)
        pump(120)
        self.assert_still()
        self.assertFalse(layer.isEnabled())
        self.assertIsNone(layer.pix)

    def test_drag_and_key_press_cancel_cached_scroll(self):
        from PySide6.QtTest import QTest
        self.bar.setSliderDown(True)
        self.bar.setValue(124)
        self.assertTrue(self.page._layers)
        self.bar.setSliderDown(False)
        self.assert_still()
        self.wheel()
        self.page.tick_scroll(self.page._sw_last + .025)
        self.assertTrue(self.page._layers)
        QTest.keyClick(self.d.windowHandle(), QtCore.Qt.Key_F12)
        self.assert_still()
        stopped = self.bar.value()
        pump(100)
        self.assertEqual(self.bar.value(), stopped)

    def test_first_press_before_and_during_motion_cancels_inertia(self):
        from PySide6.QtTest import QTest
        for before_first_frame in (True, False):
            self.wheel()
            if not before_first_frame:
                self.page.tick_scroll(self.page._sw_last + .025)
                self.assertTrue(self.page._layers)
            self.assertTrue(self.page._sw_busy())
            QTest.mouseClick(self.d.windowHandle(), QtCore.Qt.LeftButton,
                             QtCore.Qt.NoModifier, QtCore.QPoint(4, 4))
            self.assert_still()

    def test_search_theme_resize_and_page_changes_discard_old_layers(self):
        for action in ("search", "theme", "resize", "tab"):
            self.wheel(0, -15)
            layers = list(self.page._layers)
            self.assertTrue(layers)
            self.page.viewport().grab()
            if action == "search":
                self.d.search.setText("回滚")
                self.d.search.clear()
            elif action == "theme":
                self.d.set_theme("light")
            elif action == "resize":
                self.d.resize(820, 540)
            else:
                self.d._tabs.setCurrentWidget(page(self.d, "input"))
            self.assert_still()
            self.assertTrue(all(not layer.isEnabled() and layer.pix is None for layer in layers))
            pump(30)

    def test_preparation_invalidates_when_a_child_repaints_or_page_hides(self):
        from ui.qt_main.settings import _SectionCache
        layer = self.page.findChildren(_SectionCache)[0]
        layer.prepare()
        self.assertIsNotNone(layer.pix)
        self.d.confirm_switch.repaint()
        self.assertIsNone(layer.pix)
        layer.prepare()
        self.d.hide()
        self.assertIsNone(layer.pix)
        self.assertFalse(self.page._warm.isActive())

    def test_settings_switch_keeps_description_and_supports_space(self):
        from PySide6.QtTest import QTest
        self.d._tabs.setCurrentWidget(page(self.d, "mods"))
        sw = self.d.match_switch
        self.assertTrue(sw.isChecked())
        self.assertNotIn("main_window_backend", self.d.values())
        self.assertNotIn("qt_enabled", self.d.values())
        self.assertTrue(sw.description())
        self.assertEqual(sw.accessibleDescription(), sw.description())
        self.assertGreater(sw.width(), 300)
        before = sw.isChecked()
        QTest.keyClick(sw, QtCore.Qt.Key_Space)
        self.assertNotEqual(sw.isChecked(), before)
        self.assertFalse(self.d.values()["card_matching"])
        QTest.mouseClick(sw, QtCore.Qt.LeftButton, pos=QtCore.QPoint(sw.width() - 20, 14))
        self.assertEqual(sw.isChecked(), before)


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
        d._tabs.setCurrentWidget(page(d, "buttons"))
        pump(200)
        tree = d.btn_tree
        tree.topLevelItem(0).setExpanded(False)
        group = tree.topLevelItem(2)
        item = group.child(1)
        tree.scrollToItem(item, QtWidgets.QAbstractItemView.PositionAtCenter)
        pump(40)

        def click(action):
            pos = tree._actions(item)[action].center()
            self.assertTrue(tree.viewport().rect().contains(pos))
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

    def test_press_on_partially_visible_switch_keeps_the_row_under_the_mouse(self):
        from PySide6.QtTest import QTest
        d = self._dialog()
        d.resize(660, 460)
        d._tabs.setCurrentWidget(page(d, "buttons"))
        d.show()
        pump(60)
        tree = d.btn_tree
        item = tree.topLevelItem(2).child(1)
        tree.verticalScrollBar().setValue(tree.visualItemRect(item).top() + 19)
        before = tree.visualItemRect(item)
        self.assertLess(before.top(), 0)
        pos = QtCore.QPoint(tree._actions(item)[0].center().x(), 6)
        self.assertEqual(tree._hit(pos), (item, 0))
        QTest.mousePress(tree.viewport(), QtCore.Qt.LeftButton, pos=pos)
        self.assertEqual(tree.visualItemRect(item), before)
        QTest.mouseRelease(tree.viewport(), QtCore.Qt.LeftButton, pos=pos)
        self.assertEqual(d.values()["buttons_hidden"], ["add_mods"])

    def test_row_cache_tracks_hidden_state_and_reuses_unmodified_rows(self):
        d = self._dialog()
        d.show()
        d._tabs.setCurrentWidget(page(d, "buttons"))
        pump(220)
        t = d.btn_tree
        group = t.topLevelItem(2)
        item = group.child(1)
        t.scrollToItem(item)
        t.setCurrentItem(item)
        t.viewport().grab()
        key = t._rows[id(item)][1].cacheKey()
        t.viewport().grab()
        self.assertEqual(t._rows[id(item)][1].cacheKey(), key)
        d._toggle_btn_visible()
        t.viewport().grab()
        self.assertNotEqual(t._rows[id(item)][1].cacheKey(), key)
        t.clear()
        self.assertFalse(t._rows)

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

    def test_cache_label_shows_count_and_keeps_path_in_tooltip(self):
        with mock.patch("core.mod_search.tag_cache_size", return_value=42):
            d = self.dialog()
        txt = d.tag_cache_label.text()
        self.assertIn("42", txt)
        self.assertNotIn(".minecraft_migrate_tags.json", txt)
        self.assertIn(".minecraft_migrate_tags.json", d.tag_cache_label.toolTip())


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

    def test_fast_reopen_cannot_lose_the_new_settings_window(self):
        self.w._open_settings()
        old = self.w._settings_dlg
        old.close()
        self.w._open_settings()
        current = self.w._settings_dlg
        self.assertIsNot(current, old)
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        self.assertIs(self.w._settings_dlg, current)
        self.w._open_settings()
        self.assertIs(self.w._settings_dlg, current)
        current.close()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        self.assertIsNone(self.w._settings_dlg)

    def test_custom_badge_size_is_preserved_instead_of_appearing_as_small(self):
        from ui.qt_main.settings import SettingsDialog
        d = SettingsDialog(self.w, dict(net_float_size=64, net_float_on=True))
        self.assertEqual(d.values()["net_float_size"], 64)
        self.assertIn(("64 px", "64", None), d.float_size_seg.items())
        d.close()

    def test_desktop_badge_stays_in_sync_with_main_window_without_recursive_saves(self):
        self.w.config["net_float_on"] = False
        self.w._sync_net_float()
        self.w._open_settings()
        d = self.w._settings_dlg
        d._tabs.setCurrentWidget(page(d, "mods"))
        self.assertFalse(d.float_shadow_switch.isVisible())
        with mock.patch.object(self.w, "_apply_settings", wraps=self.w._apply_settings) as apply:
            d.float_switch.toggle()
            self.assertTrue(d.float_dock_switch.isVisible())
            self.assertIsNotNone(self.w._net_float)
            self.assertTrue(_cfg.load_raw_config()["net_float_on"])
            apply.assert_called_once()
            self.w._toggle_net_float()
            self.assertIsNone(self.w._net_float)
            self.assertFalse(d.float_switch.isChecked())
            self.assertFalse(d.float_dock_switch.isVisible())
            self.assertFalse(_cfg.load_raw_config()["net_float_on"])
            apply.assert_called_once()
        d.close()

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
            self.assertIn("#2e7d32", d.cf_status_label.styleSheet())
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

    def test_status_color_follows_configuration_testing_and_theme(self):
        d = self.dialog(theme="dark")
        label = d.cf_status_label
        self.assertIn("#aaaaaa", label.styleSheet())
        d.cf_key_edit.setText(FAKE_KEY)
        d.cf_save_btn.click()
        self.assertIn("#7ee787", label.styleSheet())
        self.assertIn('color: #aaaaaa">你自己填的：</span>', label.text())
        with mock.patch.object(secrets, "connection_status") as read:
            d.set_theme("light")
            read.assert_not_called()
        self.assertIn("#2e7d32", label.styleSheet())
        self.assertIn('color: #6b6b6b">你自己填的：</span>', label.text())
        self.assertEqual(QtGui.QTextDocumentFragment.fromHtml(label.text()).toPlainText(), secrets.status_text())
        with mock.patch("core.mod_search.test_curseforge_key", return_value=(True, "ok")):
            d.cf_test_btn.click()
            self.assertIn("#6b6b6b", label.styleSheet())
            d.set_theme("dark")
            self.assertIn("#aaaaaa", label.styleSheet())
            self.assertEqual(label.text(), "正在测试…")
            end = time.perf_counter() + 3
            while d._cf_testing and time.perf_counter() < end:
                pump(10)
        self.assertIn("#7ee787", label.styleSheet())
        d.cf_clear_btn.click()
        self.assertIn("#aaaaaa", label.styleSheet())

    def test_personal_key_suffix_is_literal_text_in_both_languages(self):
        from utils import i18n
        secrets.set_key(FAKE_KEY[:-4] + "<b>&")
        for english, prefix in ((False, "你自己填的："), (True, "set by you: ")):
            with mock.patch.object(i18n, "_激活", english):
                label = self.dialog().cf_status_label
                self.assertEqual(label.textFormat(), QtCore.Qt.RichText)
                plain = QtGui.QTextDocumentFragment.fromHtml(label.text()).toPlainText()
                self.assertTrue(plain.startswith(prefix + secrets.mask()))
                self.assertEqual(plain, secrets.status_text())

    def test_open_credentials_uses_only_the_saved_file(self):
        d = self.dialog()
        d.cf_key_edit.setText(FAKE_KEY)
        with mock.patch.object(QtGui.QDesktopServices, "openUrl", return_value=True) as launch:
            d.cf_open_btn.click()
            launch.assert_not_called()
            self.assertFalse(SECRET.exists())
            self.assertIn("尚无密钥文件", self.host.toasts[-1][1])
            d.cf_save_btn.click()
            before = SECRET.read_bytes()
            d.cf_open_btn.click()
            launch.assert_called_once_with(QtCore.QUrl.fromLocalFile(str(SECRET.absolute())))
            self.assertEqual(SECRET.read_bytes(), before)
        self.assertNotIn(FAKE_KEY, repr(self.host.logs) + repr(self.host.toasts))

    def test_open_credentials_handles_rejection_without_logging_details(self):
        secrets.set_key(FAKE_KEY)
        d = self.dialog()
        for error in (None, OSError(FAKE_KEY)):
            with mock.patch.object(QtGui.QDesktopServices, "openUrl", return_value=False, side_effect=error):
                d.cf_open_btn.click()
                self.assertEqual(self.host.toasts[-1][0], "warn")
                self.assertIn("无法打开密钥文件", self.host.toasts[-1][1])
        self.assertEqual(len(self.host.toasts), 2)
        self.assertNotIn(FAKE_KEY, repr(self.host.logs) + repr(self.host.toasts))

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
        for b in (d.cf_save_btn, d.cf_test_btn, d.cf_clear_btn, d.cf_open_btn):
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
