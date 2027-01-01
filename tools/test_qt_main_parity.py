"""Qt main window parity with Tk-side settings: marker, silent run, rollback scope, finish, foreground."""
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_tmp = tempfile.TemporaryDirectory(prefix="mctool-qt-parity-")
CFG = Path(_tmp.name) / "config.json"
CFG.write_text('{"language":"zh","theme":"dark","net_float_on":false}', encoding="utf-8")
os.environ["MCTOOL_CONFIG"] = str(CFG)
os.environ["MCTOOL_LANG"] = "zh"
os.environ["MCTOOL_SECRET_FILE"] = str(Path(_tmp.name) / "secret.json")
os.environ.pop("MCTOOL_CURSEFORGE_KEY", None)
os.environ.pop("MCTOOL_CF_PROXY_URL", None)
os.environ.pop("MCTOOL_CF_PROXY_TOKEN", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

from _testcfg import use_config as _use_config   # noqa: E402
from _testcfg import install_qt_autorelease  # noqa: E402
install_qt_autorelease()
_CFG_PATH = os.environ["MCTOOL_CONFIG"]


def setUpModule():                     # 全量跑时各模块各用各的临时配置
    _use_config(_CFG_PATH)

from PySide6 import QtCore, QtWidgets  # noqa: E402
from utils import config as _cfg  # noqa: E402

_cfg.CONFIG_FILE = CFG
APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def pump(ms):
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        APP.processEvents(QtCore.QEventLoop.AllEvents, 5)
        time.sleep(0.002)


class ProgressFinishTests(unittest.TestCase):
    def test_finish_pushes_to_100_before_closing(self):
        from ui.qt_main.migration import ProgressDialog
        dlg = ProgressDialog(None, 6, 600, {})
        dlg.update_progress(4, "a.jar", 10.0, "copy")
        self.assertEqual(dlg.bar.value(), 66)
        closed = []
        t0 = time.perf_counter()
        dlg.finish(on_done=lambda: closed.append(time.perf_counter() - t0))
        self.assertEqual(dlg.bar.value(), 100)               # 立刻满
        self.assertIn("6 / 6", dlg.stats_label.text())
        self.assertFalse(dlg.cancel_btn.isEnabled())
        self.assertEqual(closed, [])                          # 还没关
        pump(ProgressDialog.FINISH_HOLD_MS + 120)
        self.assertEqual(len(closed), 1)
        self.assertGreaterEqual(closed[0], ProgressDialog.FINISH_HOLD_MS / 1000.0 - 0.02)


class RollbackScopeTests(unittest.TestCase):
    def test_picker_uses_saved_default_and_remember_flag(self):
        from ui.qt_main.history import PartPickerDialog
        avail = {"mods": 3, "config": 2, "saves": 0, "files": 1, "extras": 4}
        d = PartPickerDialog(None, avail, {"mods", "files"}, True)
        self.assertEqual(d.selected_parts(), {"mods", "files"})
        self.assertTrue(d.remember_check.isChecked())
        d2 = PartPickerDialog(None, avail)
        self.assertEqual(d2.selected_parts(), {"mods", "config", "files", "extras"})   # 无默认 = 有的全勾
        self.assertFalse(d2.remember_check.isChecked())
        d3 = PartPickerDialog(None, avail, {"saves"})            # 默认里有但备份里没有 → 不勾
        self.assertEqual(d3.selected_parts(), set())


class MainWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui.qt_main.window import QtMainWindow
        cls.W = QtMainWindow

    def setUp(self):
        self.w = self.W()
        self.w.show()
        pump(30)

    def tearDown(self):
        self.w._migration_running = False
        self.w.hide()
        self.w._close_session_log()      # 同真实退出路径:关掉会话日志文件
        self.w.deleteLater()
        pump(30)

    def _finish(self, success=True, err="", silent=False):
        info, crit, notify, _log = self._finish_direct(success, err, silent=silent)
        return info, crit, notify

    def _finish_direct(self, success=True, err="", silent=False, dry_run=True,
                       elapsed=None, total_files=0, target=""):
        """只驱动收尾 `_on_migration_finished`,不真跑迁移(worker/线程/进度窗全置空)。

        `dry_run=False` 才算「真跑过一次」——只有这条路会弹自绘完成卡片
        (见 window._on_migration_finished 的 _mig_dry_run 分支);给 `elapsed` 就把起点
        拨回去,卡片上的「耗时」才有确定值。日志也一并 mock 掉,测试不去碰会话日志文件。
        """
        w = self.w
        w._silent_run = silent
        w._worker_thread = None
        w._progress_dialog = None
        w._mig_dry_run = dry_run
        w._mig_total_files = total_files
        w._mig_started_at = (None if elapsed is None
                             else time.perf_counter() - float(elapsed))
        w._failed_items = []
        w.target_path = target
        with mock.patch.object(QtWidgets.QMessageBox, "information") as info, \
                mock.patch.object(QtWidgets.QMessageBox, "critical") as crit, \
                mock.patch.object(w, "_notify") as notify, \
                mock.patch.object(w, "log") as log:
            w._on_migration_finished(success, err)
        return info, crit, notify, log

    def test_silent_run_skips_message_boxes_but_notifies(self):
        info, crit, notify = self._finish(True, silent=True)
        info.assert_not_called()
        crit.assert_not_called()
        self.assertEqual(notify.call_count, 1)
        info, crit, notify = self._finish(False, "boom", silent=True)
        crit.assert_not_called()
        self.assertEqual(notify.call_count, 1)

    def test_notice_matches_task_and_current_tray_state(self):
        for dry in (True, False):
            for silent, tray in ((True, False), (True, True), (False, True)):
                for success in (False, True):
                    with self.subTest(dry=dry, silent=silent, tray=tray, success=success):
                        self.w._hidden_in_tray = tray
                        _, _, notify, _ = self._finish_direct(success, silent=silent, dry_run=dry)
                        notify.assert_called_once()
                        title, body = notify.call_args.args
                        self.assertIn("模拟运行" if dry else "迁移", title)
                        self.assertIn("✅" if success else "⚠", title)
                        self.assertEqual("未改动游戏文件" in body, dry)
                        self.assertEqual("托盘" in body, tray)
                        self.assertNotIn("后台", body)
                        self.assertIn("执行日志", body)
                        self.assertFalse(self.w._silent_run)
        self.w._hidden_in_tray = False
        self._finish_direct(False, silent=False, dry_run=True)[2].assert_not_called()

    def test_dry_run_completion_logs_and_shows_no_card(self):
        """模拟运行跑完:不弹任何窗口,只有日志里那行「模拟运行完成」。"""
        info, crit, notify, log = self._finish_direct(True, dry_run=True, total_files=7)
        info.assert_not_called()
        crit.assert_not_called()
        # 卡片引用是懒建的(只有 _show_migration_done 里才赋值),没有 = 没弹过
        self.assertIsNone(getattr(self.w, "_done_card", None), "模拟运行不该弹卡片")
        消息 = [str(c.args[0]) for c in log.call_args_list if c.args]
        self.assertTrue(any("模拟运行完成" in m for m in 消息), 消息)
        self.assertNotIn("✅ 迁移完成", 消息)

    def test_completion_shows_a_card_instead_of_message_box(self):
        """真跑完不再弹原生 QMessageBox.information,改成自绘完成卡片。

        原用例的意思是「完成时用户要看得到反馈」,只是反馈换了载体 —— 这里逐项核对
        卡片上该有的东西(文件数 / 耗时 / 失败数 / 目标 + 两颗按钮)。
        """
        info, crit, notify, log = self._finish_direct(
            True, dry_run=False, elapsed=1.0, total_files=42,
            target=str(Path(_tmp.name) / "tgt-done"))
        info.assert_not_called()                                # 原生框已经换成卡片
        crit.assert_not_called()
        notify.assert_not_called()                              # 窗口没在托盘 → 不发通知
        self.assertTrue(any("迁移完成" in str(c.args[0])
                            for c in log.call_args_list if c.args))
        card = getattr(self.w, "_done_card", None)
        self.assertIsNotNone(card, "真跑完却没弹完成卡片")
        try:
            self.assertTrue(card.isVisible())                    # 可见的反馈,不是只写日志
            文字 = "\n".join(l.text() for l in card.findChildren(QtWidgets.QLabel))
            for 片段 in ("迁移文件", "42 个", "耗时", "1.0 秒", "失败", "0 个",
                        "目标", "tgt-done"):
                self.assertIn(片段, 文字)
            按钮 = [b.text() for b in card._buttons]
            self.assertIn("📂 打开目标文件夹", 按钮)
            self.assertIn("关闭", 按钮)
        finally:
            card.hide()
            self.w._done_card = None
            card.deleteLater()
            pump(20)

    def test_failure_still_uses_message_box(self):
        """失败路径没改:仍然走 QMessageBox.critical,不弹完成卡片。"""
        info, crit, notify, _log = self._finish_direct(False, "boom", dry_run=False)
        crit.assert_called_once()
        info.assert_not_called()
        self.assertIsNone(getattr(self.w, "_done_card", None))

    def test_progress_dialog_closes_after_hold_on_success(self):
        from ui.qt_main.migration import ProgressDialog
        dlg = ProgressDialog(self.w, 6, 600, {})
        dlg.show()
        self.w._progress_dialog = dlg
        self.w._silent_run = False
        self.w._worker_thread = None
        with mock.patch.object(QtWidgets.QMessageBox, "information"):
            self.w._on_migration_finished(True, "")
        self.assertEqual(dlg.bar.value(), 100)
        self.assertTrue(dlg.isVisible())                         # 150ms 内还在
        pump(ProgressDialog.FINISH_HOLD_MS + 150)
        self.assertFalse(dlg.isVisible())

    def _real_start(self, cfg_over):
        """用真实临时目录跑真实的 _start_migration,截住它交给倒计时/准备阶段的 params。"""
        w = self.w
        base = Path(_tmp.name) / ("inst-%d" % id(cfg_over))
        for side in ("src", "tgt"):
            (base / side / "mods").mkdir(parents=True, exist_ok=True)
        (base / "src" / "mods" / "a.jar").write_bytes(b"x")
        w.source_path, w.target_path, w.world_name = str(base / "src"), str(base / "tgt"), "world"
        w.mod_text.setPlainText("a.jar")
        w.config.update(cfg_over)
        w.config["start_countdown"] = 1
        got = {}
        with mock.patch("ui.qt_main.migration.show_precheck", return_value=True), \
                mock.patch.object(w, "_begin_countdown",
                                  side_effect=lambda secs, p: got.setdefault("p", p)), \
                mock.patch.object(w, "_begin_prepare",
                                  side_effect=lambda p: got.setdefault("p", p)):
            w._start_migration()
        self.assertIn("p", got, "没走到组参数这一步")
        return got["p"]

    def test_real_start_carries_marker_and_silent_when_enabled(self):
        p = self._real_start({"rename_migrated_mods": True, "rename_marker": "◆",
                              "silent_background": True})
        self.assertEqual(p["marker"], "◆")
        self.assertTrue(p["silent"])

    def test_real_start_has_no_marker_when_disabled(self):
        p = self._real_start({"rename_migrated_mods": False, "rename_marker": "◆",
                              "silent_background": False})
        self.assertIsNone(p["marker"])
        self.assertFalse(p["silent"])

    def test_apply_settings_writes_shared_keys_and_persists(self):
        vals = {"theme": "dark", "rename_migrated_mods": True, "rename_marker": "NEW_",
                "silent_background": True}
        self.w._apply_settings(vals)
        self.assertEqual(self.w.config["rename_marker"], "NEW_")
        saved = _cfg.load_raw_config()
        self.assertTrue(saved["rename_migrated_mods"])
        self.assertEqual(saved["rename_marker"], "NEW_")
        self.assertTrue(saved["silent_background"])

    def test_settings_dialog_exposes_the_new_switches(self):
        from ui.qt_main.settings import SettingsDialog
        self.w.config.update({"rename_migrated_mods": True, "rename_marker": "✦",
                              "silent_background": True})
        d = SettingsDialog(self.w, self.w.config)
        v = d.values()
        self.assertTrue(v["rename_migrated_mods"])
        self.assertEqual(v["rename_marker"], "✦")
        self.assertTrue(v["silent_background"])
        # 新契约：没有「确定/取消」，开关一按就立刻落到主窗口并写进配置
        self.assertTrue(d.rename_switch.isChecked())
        d.rename_switch.toggle()
        self.assertFalse(d.values()["rename_migrated_mods"])
        self.assertFalse(self.w.config["rename_migrated_mods"])
        self.assertFalse(_cfg.load_raw_config()["rename_migrated_mods"])
        # 预览行同 Tk：关着也把符号画出来，方便先挑
        self.w.config["rename_migrated_mods"] = False
        d2 = SettingsDialog(self.w, self.w.config)
        self.assertIn("✦", d2.marker_preview.text())
        self.assertIn("create-1.20.1-6.0.9.jar", d2.marker_preview.text())
        # 按开关 / 换符号都要当场刷新预览（Tk 的 _toggle_rename_marker / _set_rename_marker）
        d2.rename_switch.toggle()
        self.assertIn("已开启", d2.marker_preview.text())
        d2.marker_seg.setValue("NEW_", emit=True)
        self.assertIn("NEW_", d2.marker_preview.text())

    def test_open_link_reports_success_and_failure(self):
        """Tk 的 open_link 成功给提示、失败弹错误框；Qt 不能默默吞掉。"""
        from ui.qt_main.settings import SettingsDialog
        d = SettingsDialog(self.w, self.w.config)
        toasts = []
        with mock.patch.object(self.w, "toast", lambda *a, **k: toasts.append(a[0])), \
                mock.patch("webbrowser.open", return_value=True):
            d.open_link("https://example.com")
        self.assertTrue(any("example.com" in t for t in toasts))
        with mock.patch("webbrowser.open", side_effect=OSError("没默认浏览器")), \
                mock.patch.object(QtWidgets.QMessageBox, "warning") as warn:
            d.open_link("https://example.com")
        self.assertEqual(warn.call_count, 1)
        self.assertIn("没默认浏览器", warn.call_args[0][2])

    def test_settings_window_is_a_non_modal_singleton(self):
        """同 Tk 的 open_settings：已经开着就聚焦，不重复开；设置开着也能操作主窗口。"""
        self.w._open_settings()
        d1 = self.w._settings_dlg
        self.assertIsNotNone(d1)
        self.assertFalse(d1.isModal())
        self.w._open_settings()
        self.assertIs(self.w._settings_dlg, d1)              # 没有开第二个
        d1.close()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        pump(20)
        self.assertIsNone(self.w._settings_dlg)              # 关掉后引用被清空
        self.w._open_settings()
        self.assertIsNot(self.w._settings_dlg, d1)           # 下次能重开

    def test_language_switch_updates_open_windows_and_preserves_edits(self):
        from PySide6.QtTest import QTest
        from core import instance_check
        from utils import i18n
        self.addCleanup(CFG.write_bytes, CFG.read_bytes())
        self.addCleanup(i18n.set_language_qt, i18n.language())
        self.addCleanup(i18n.uninstall)
        self.w.restart_app = mock.Mock()
        source = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (source / "config").mkdir()
        (source / "mods").mkdir()
        (source / "mods" / "example.jar").touch()
        (source / "mods" / "other.jar").touch()
        (source / "options.txt").touch()
        self.w.source_edit.setText(str(source))
        self.assertIn("· 模组 2 个", self.w.source_status.toolTip())
        self.w.world_edit.setText("设置")  # 用户输入恰好匹配词典也不能被翻译。
        self.w.mod_text.setPlainText("example.jar")
        self.w.tabs.setCurrentIndex(self.w._config_tab_index)
        self.w._open_settings()
        d = self.w._settings_dlg
        d.cf_key_edit.setText("unsaved")
        with mock.patch.object(QtWidgets, "QMessageBox") as prompt, \
                mock.patch.object(instance_check, "is_valid_instance", wraps=instance_check.is_valid_instance) as scan:
            for key, lang, title, heading, badge, crash, chunk, tip in (
                    (QtCore.Qt.Key_Right, "en", "Minecraft Modpack Migration Tool", "Settings", "Mods 1",
                     "🩺 Crash diagnostics", "⛏ Chunk manager", "· Mods: 2"),
                    (QtCore.Qt.Key_Left, "zh", "Minecraft 整合包迁移工具", "设置", "模组清单 1",
                     "🩺 崩溃诊断", "⛏ 区块管理", "· 模组 2 个")):
                with self.subTest(lang=lang):
                    QTest.keyClick(d.lang_seg, key)
                    pump(30)
                    self.assertEqual(i18n.language(), lang)
                    self.assertEqual(_cfg.load_raw_config()["language"], lang)
                    self.assertIn(title, self.w.windowTitle())
                    self.assertEqual(self.w.settings_btn.toolTip(), heading)
                    self.assertEqual(self.w.crash_btn.text(), crash)
                    self.assertEqual(self.w.chunk_btn.text(), chunk)
                    self.assertIn(str(source), self.w.source_status.toolTip())
                    self.assertIn(tip, self.w.source_status.toolTip())
                    scan.assert_not_called()
                    self.assertIn(badge, self.w.tabs.tabText(self.w._mod_tab_index))
                    self.assertIs(self.w._settings_dlg, d)
                    self.assertTrue(d.isVisible())
                    self.assertEqual(d.heading.text(), heading)
                    self.assertEqual(d.values()["language"], lang)
                    self.assertEqual(d.cf_key_edit.text(), "unsaved")
                    self.assertEqual(self.w.world_edit.text(), "设置")
                    self.assertEqual(self.w.mod_text.toPlainText(), "example.jar")
                    self.assertEqual(self.w.tabs.currentIndex(), self.w._config_tab_index)
                    self.w.save_config()
                    self.assertEqual(_cfg.load_raw_config()["language"], lang)
            prompt.assert_not_called()
        pump(750)  # 旧版在 650ms 后重启。
        self.w.restart_app.assert_not_called()

    def test_language_switch_keeps_window_width_and_list_buttons_reachable(self):
        from PySide6.QtTest import QTest
        from utils import i18n
        self.addCleanup(CFG.write_bytes, CFG.read_bytes())
        self.addCleanup(i18n.set_language_qt, i18n.language())
        self.addCleanup(i18n.uninstall)
        w = self.w
        w._open_settings()

        def switch(lang, width):
            previous_height = w.height()
            key = QtCore.Qt.Key_Right if lang == "en" else QtCore.Qt.Key_Left
            QTest.keyClick(w._settings_dlg.lang_seg, key)
            pump(60)  # 等待语言、滚动条和窗口最小尺寸的延迟重排。
            self.assertEqual(i18n.language(), lang)
            self.assertEqual(w.width(), width)
            self.assertEqual(w.height(), previous_height)

        # 离屏默认只有 800×800，两种语言都会碰到屏幕上限，掩盖英文撑宽窗口的问题。
        screen = mock.Mock()
        with mock.patch.object(w, "screen", return_value=screen):
            screen.availableGeometry.return_value = QtCore.QRect(0, 0, 2048, 1300)
            w._update_window_constraints()
            w.resize(w.minimumSize())
            w.tabs.setCurrentIndex(w._mod_tab_index, animate=False)
            pump(60)
            initial = w.width()
            strip = w._list_strips[w._mod_tab_index]
            view, bar = strip.viewport(), strip.horizontalScrollBar()
            self.assertFalse(bar.isVisible())
            height = view.height()
            # 窗口同宽时，横条首次出现不能挤掉按钮底部，消失后也不能多留一行。
            with mock.patch.dict(i18n.表, {"📥 从变更日志导入": "📥 Import selected mods from changelog",
                                           "🔍 扫描差异": "🔍 Compare source and target mod folders"}):
                switch("en", initial)
                self.assertTrue(bar.isVisible())
                self.assertEqual(view.height(), height)
                self.assertGreaterEqual(view.height(), strip.row.minimumSize().height())
                switch("zh", initial)
                self.assertFalse(bar.isVisible())
                self.assertEqual(strip.height(), height)
            switch("en", initial)
            w.resize(initial + 160, w.height())
            pump(60)
            switch("zh", initial + 160)  # 用户调过宽度，不能恢复到首次切换前的尺寸。

            screen.availableGeometry.return_value = QtCore.QRect(0, 0, 680, 800)
            w._update_window_constraints()
            w.resize(400, 400)
            pump(60)
            narrow = w.width()
            switch("en", narrow)
            self.assertEqual(w._main_scroll.horizontalScrollBar().maximum(), 0)
            for i, strip in enumerate(w._list_strips):
                with self.subTest(page=i):
                    w.tabs.setCurrentIndex(i, animate=False)
                    pump(20)
                    row, view, bar = strip.row, strip.viewport(), strip.horizontalScrollBar()
                    buttons = [row.itemAt(j).widget() for j in range(row.count()) if row.itemAt(j).widget()]
                    for left, right in zip(buttons, buttons[1:]):
                        self.assertEqual(left.y(), right.y())
                        self.assertGreater(right.x(), left.geometry().right())
                    self.assertEqual(bar.isVisible(), row.minimumSize().width() > view.width())
                    for position, button in ((0, buttons[0]), (bar.maximum(), buttons[-1])):
                        bar.setValue(position)
                        origin = button.mapTo(view, QtCore.QPoint())
                        self.assertTrue(view.rect().contains(QtCore.QRect(origin, button.size())))
            switch("zh", narrow)

    def test_top_bar_matches_tk(self):
        """Tk 顶栏只有 ⚙ 和主题按钮；「界面按钮」只在设置窗（第 4 页）。"""
        self.assertFalse(hasattr(self.w, "buttons_btn"))

    def test_force_foreground_never_raises_and_is_called_on_show(self):
        with mock.patch.object(self.w, "_force_foreground") as ff:
            self.w.show_from_tray()
        ff.assert_called_once()
        self.w._force_foreground()                               # 真跑一遍:不能抛

    # ---------- 补齐的四个按钮 ----------
    def test_three_buttons_exist_and_rollback_lives_only_in_history(self):
        from ui.qt_main.buttons import DEFAULT_ORDER, LABELS
        self.assertIn("copy_target", self.w._path_btns)
        for key in ("log_big", "log_open"):
            self.assertIn(key, self.w._btn_widgets)
            self.assertIn(key, LABELS)
            self.assertTrue(any(key in v for v in DEFAULT_ORDER.values()))
        # Tk 的 cafd9e8 把回滚并进了历史窗口:主界面不该再有这颗按钮
        self.assertFalse(hasattr(self.w, "rollback_btn"))
        self.assertNotIn("rollback", self.w._btn_widgets)
        self.assertNotIn("rollback", LABELS)
        self.assertEqual(DEFAULT_ORDER["action"], ["history", "start"])

    def test_copy_target_to_source(self):
        self.w.target_edit.setText(r"C:\pack\new")
        self.w._path_btns["copy_target"].click()
        self.assertEqual(self.w.source_edit.text(), r"C:\pack\new")
        self.w.target_edit.setText("")
        self.w.source_edit.setText("keep")
        self.w._path_btns["copy_target"].click()
        self.assertEqual(self.w.source_edit.text(), "keep")    # 目标为空:不动源路径

    def test_open_log_folder_opens_session_dir(self):
        self.w.log("一行日志", "INFO")
        with mock.patch("os.startfile", create=True) as sf:
            self.w._btn_widgets["log_open"].click()
        sf.assert_called_once_with(str(self.w._session_log.directory))

    def test_log_writes_session_file_and_redacts(self):
        from utils import secrets
        with mock.patch.object(secrets, "redact", side_effect=lambda s: s.replace("SECRET", "***")):
            self.w.log("token=SECRET", "WARNING")
        self.w._session_log.flush()
        text = self.w._session_log.path.read_text(encoding="utf-8")
        self.assertIn("token=***", text)
        self.assertNotIn("SECRET", text)
        self.assertNotIn("SECRET", self.w.log_text.toPlainText())

    def test_big_log_view_copies_and_follows(self):
        self.w._clear_log()
        self.w.log("第一行", "INFO")
        self.w.log("出错了", "ERROR")
        self.w._btn_widgets["log_big"].click()
        pump(30)
        win = self.w._log_big_view
        self.assertTrue(win.isVisible())
        self.assertIn("出错了", self.w._log_big_text.toPlainText())
        self.assertIn("2", self.w._log_big_count.text())
        self.w.log("新来的", "INFO")                               # 开着时实时追加
        self.assertIn("新来的", self.w._log_big_text.toPlainText())
        self.assertIn("3", self.w._log_big_count.text())
        self.w._btn_widgets["log_big"].click()                    # 再点复用同一个窗口
        self.assertIs(self.w._log_big_view, win)
        win.close()

    def test_quit_paths_close_session_log(self):
        self.w.log("落盘一行", "INFO")
        self.assertIsNotNone(self.w._session_log._file)
        with mock.patch.object(QtWidgets.QApplication, "quit"):
            self.w.request_quit()
        self.assertIsNone(self.w._session_log._file)
        self.w._quitting = False


class ScrollSpeedTests(unittest.TestCase):
    """scroll_speed(1~5 档)与 Tk 版同键:设置窗读写、_apply_settings 立刻生效并落盘、真的改变缓动曲线。"""

    @classmethod
    def setUpClass(cls):
        from ui.qt_big_view import _SmoothWheel
        cls.SW = _SmoothWheel

    def tearDown(self):
        self.SW.set_speed(3)

    def test_levels_map_to_tk_scales_and_clamp(self):
        for lvl, scale in zip(range(1, 6), (1.60, 1.30, 1.00, 0.85, 0.75)):
            self.assertEqual(self.SW.set_speed(lvl), lvl)
            self.assertEqual(self.SW.GLIDE_SCALE, scale)
        self.assertEqual(self.SW.set_speed(0), 1)
        self.assertEqual(self.SW.set_speed(99), 5)
        self.assertEqual(self.SW.set_speed("abc"), 3)
        self.assertEqual(self.SW.set_speed(None), 3)

    def test_apply_config_speed_reads_the_shared_config(self):
        CFG.write_text('{"language":"zh","scroll_speed":5}', encoding="utf-8")
        try:
            self.assertEqual(self.SW.apply_config_speed(), 5)
        finally:
            CFG.write_text('{"language":"zh","theme":"dark","net_float_on":false}', encoding="utf-8")

    def _travel(self, level, steps=6):
        """一格滚轮后推进固定时长，返回走完的百分比（不依赖字体行高）。"""
        from PySide6.QtTest import QTest
        from ui.qt_big_view import SmoothTextEdit
        self.SW.set_speed(level)
        v = SmoothTextEdit()
        v.resize(400, 200)
        v.setPlainText(chr(10).join(str(n) for n in range(2000)))
        v.show()
        APP.processEvents()
        v.verticalScrollBar().setValue(1000)
        QTest.wheelEvent(v.windowHandle(), QtCore.QPoint(20, 20), QtCore.QPoint(0, -120))
        start = v._sw_last
        for n in range(1, steps + 1):
            v.tick_scroll(start + n * 0.008)
        moved = 100 * (v._sw_cur - 1000.0) / v.wheel_px()
        v._sw_cancel()
        v.close()
        v.deleteLater()
        return moved

    def test_faster_level_travels_farther_in_the_same_time(self):
        moved = [self._travel(n) for n in range(1, 6)]
        self.assertEqual(moved, sorted(moved), moved)           # 档位越大走得越远
        self.assertLess(moved[0], moved[2])
        self.assertLess(moved[2], moved[4])

    def test_default_level_glides_over_the_full_duration(self):
        """第 3 档：起步不跳，56ms 走一半，112ms 精确到位。"""
        self.assertTrue(0 < self._travel(3, steps=1) < 5)
        self.assertAlmostEqual(self._travel(3, steps=7), 50.0, places=6)
        self.assertEqual(self._travel(3, steps=14), 100.0)


class ScrollSpeedSettingsTests(unittest.TestCase):
    def setUp(self):
        from ui.qt_main.window import QtMainWindow
        self.w = QtMainWindow()
        self.w.show()
        pump(30)

    def tearDown(self):
        from ui.qt_big_view import _SmoothWheel
        _SmoothWheel.set_speed(3)
        self.w.hide()
        self.w._close_session_log()
        self.w.deleteLater()
        pump(30)

    def test_settings_dialog_reads_and_returns_scroll_speed(self):
        from ui.qt_main.settings import SettingsDialog
        self.w.config["scroll_speed"] = 5
        d = SettingsDialog(self.w, self.w.config)
        self.assertEqual(d.scroll_stepper.value(), 5)
        self.assertEqual(d.values()["scroll_speed"], 5)
        d.scroll_stepper.setValue(2)
        self.assertEqual(d.values()["scroll_speed"], 2)
        # 范围 1–5：步进器自己夹住越界值
        d.scroll_stepper.setValue(9)
        self.assertEqual(d.scroll_stepper.value(), 5)
        d.scroll_stepper.setValue(0)
        self.assertEqual(d.scroll_stepper.value(), 1)
        self.w.config["scroll_speed"] = "坏值"                  # 配置里是脏数据 → 回默认 3,不抛
        self.assertEqual(SettingsDialog(self.w, self.w.config).scroll_stepper.value(), 3)

    def test_apply_settings_takes_effect_immediately_and_persists(self):
        from ui.qt_big_view import _SmoothWheel
        self.w._apply_settings({"theme": "dark", "scroll_speed": 4})
        self.assertEqual(_SmoothWheel.GLIDE_SCALE, 0.85)
        self.assertEqual(self.w.config["scroll_speed"], 4)
        self.assertEqual(_cfg.load_raw_config()["scroll_speed"], 4)     # 写进了共用配置,Tk 版读得到

    def test_apply_settings_without_the_key_keeps_the_current_speed(self):
        from ui.qt_big_view import _SmoothWheel
        _SmoothWheel.set_speed(5)
        self.w.config["scroll_speed"] = 5
        self.w._apply_settings({"theme": "dark"})
        self.assertEqual(self.w.config["scroll_speed"], 5)
        self.assertEqual(_SmoothWheel.GLIDE_SCALE, 0.75)


if __name__ == "__main__":
    unittest.main()
