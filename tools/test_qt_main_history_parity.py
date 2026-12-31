"""Qt 历史窗补齐 Tk 版的展示:概览(分档统计、结果上色)、按级别上色的完整日志、头部、放大、确认文案。

历史目录跟着配置文件走,测试把它指到临时目录;不碰用户真实的迁移档案(~/migration_history)。
"""
import ast
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_tmp = tempfile.TemporaryDirectory(prefix="mctool-qt-history-parity-")
CFG = Path(_tmp.name) / "config.json"
CFG.write_text('{"language":"zh","theme":"dark","net_float_on":false}', encoding="utf-8")
os.environ["MCTOOL_CONFIG"] = str(CFG)
os.environ["MCTOOL_LANG"] = "zh"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Minecraft迁移工具"))

from _testcfg import use_config as _use_config   # noqa: E402
from _testcfg import install_qt_autorelease  # noqa: E402
install_qt_autorelease()
_CFG_PATH = os.environ["MCTOOL_CONFIG"]


def setUpModule():                     # 全量跑时各模块各用各的临时配置
    _use_config(_CFG_PATH)

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402
from utils import config as _cfg  # noqa: E402
from utils import history_store  # noqa: E402

_cfg.CONFIG_FILE = CFG
APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def pump(ms):
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        APP.processEvents(QtCore.QEventLoop.AllEvents, 5)
        time.sleep(0.002)


def rec(**kw):
    r = {"id": "r1", "epoch": 1.0, "time": "2026-11-15 01:00:00", "mode": "dry", "result": "模拟运行",
         "source": r"C:\old", "target": r"C:\new", "world": "世界A", "duration": 1.5,
         "stats": {"mods": {"success": 374, "skipped": 3, "failed": 0},
                   "saves": {"success": 2406, "skipped": 0, "failed": 0},
                   "config": {"success": 61, "skipped": 0, "failed": 0},
                   "extra": {"success": 2, "skipped": 1, "failed": 0}},
         "lists": {"mods": ["a.jar"], "configs": [], "extras": [], "failed": []},
         "log_lines": [["INFO", "开始"], ["ERROR", "❌ 出错了"], ["SIMULATE", "[模拟] x"]]}
    r.update(kw)
    return r


class HistoryViewLogicTests(unittest.TestCase):
    """core.history_view:规则同 Tk 的 `显示` / `_日志级别标签`。"""

    def test_infer_level_follows_tk_order(self):
        from core.history_view import infer_level
        self.assertEqual(infer_level("❌ 失败"), "ERROR")
        self.assertEqual(infer_level("something ERROR here"), "ERROR")
        self.assertEqual(infer_level("⚠️ 注意"), "WARNING")
        self.assertEqual(infer_level("⏭️ 跳过"), "WARNING")
        self.assertEqual(infer_level("✅ 好"), "SUCCESS")
        self.assertEqual(infer_level("[模拟] 将复制"), "SIMULATE")
        self.assertEqual(infer_level("[SIMULATE] x"), "SIMULATE")
        self.assertEqual(infer_level("普通一行"), "INFO")
        self.assertEqual(infer_level(None), "INFO")
        # 顺序:同时出现 ❌ 和 ✅ 时错误优先
        self.assertEqual(infer_level("✅ 然后 ❌"), "ERROR")

    def test_legacy_level_precedence(self):
        from core.history_view import infer_level
        lines = ("❌ x", "ERROR x", "⚠️ x", "⏭️ x", "✅ x", "[模拟] x", "[SIMULATE] x", "plain",
                 "✅ ❌", "⚠️ ✅", "", "[模拟] ✅")
        self.assertEqual([infer_level(line) for line in lines], [
            "ERROR", "ERROR", "WARNING", "WARNING", "SUCCESS", "SIMULATE", "SIMULATE", "INFO",
            "ERROR", "WARNING", "INFO", "SUCCESS"])

    def test_new_archives_use_stored_levels(self):
        from core.history_view import log_lines
        lines, n = log_lines({"log_lines": [["INFO", "a"], ["warning", "b"], ["ERROR", "c"]]})
        self.assertEqual(lines, [("INFO", "a"), ("WARNING", "b"), ("ERROR", "c")])
        self.assertEqual(n, 3)

    def test_unknown_level_falls_back_to_info(self):
        from core.history_view import log_lines
        self.assertEqual(log_lines({"log_lines": [["WEIRD", "x"]]})[0], [("INFO", "x")])

    def test_old_archives_infer_levels_from_the_single_log_string(self):
        from core.history_view import log_lines
        lines, n = log_lines({"log": "ok\n❌ bad\n[模拟] s"})
        self.assertEqual(lines, [("INFO", "ok"), ("ERROR", "❌ bad"), ("SIMULATE", "[模拟] s")])
        self.assertEqual(n, 3)

    def test_log_lines_wins_over_log_when_both_exist(self):
        from core.history_view import log_lines
        lines, _n = log_lines({"log_lines": [["INFO", "new"]], "log": "old"})
        self.assertEqual(lines, [("INFO", "new")])

    def test_no_log_at_all(self):
        from core.history_view import log_lines
        self.assertEqual(log_lines({}), ([], 0))
        self.assertEqual(log_lines({"log_lines": [], "log": ""}), ([], 0))
        self.assertEqual(log_lines(None), ([], 0))

    def test_bad_entries_are_skipped_not_fatal(self):
        from core.history_view import log_lines
        lines, n = log_lines({"log_lines": [["INFO", "a"], "oops", [], None, ["ERROR", "b"]]})
        self.assertEqual(lines, [("INFO", "a"), ("ERROR", "b")])
        self.assertEqual(n, 5)                     # 行数显示的是档案里存了多少条,同 Tk 用 len(行们)

    def test_stat_rows_shape_and_defaults(self):
        from core.history_view import stat_rows
        rows = stat_rows(rec())
        self.assertEqual(rows, [("模组", 374, 3, 0), ("存档", 2406, None, 0),
                                ("config", 61, None, 0), ("其它", 2, 1, 0)])

    def test_old_archive_without_saves_shows_zero(self):
        from core.history_view import stat_rows
        old = {"stats": {"mods": {"success": 377, "skipped": 0, "failed": 0},
                         "config": {"success": 61, "skipped": 0, "failed": 0}}}
        self.assertEqual(stat_rows(old)[1], ("存档", 0, None, 0))
        self.assertEqual(stat_rows(old)[3], ("其它", 0, 0, 0))

    def test_garbage_stats_never_crash(self):
        from core.history_view import stat_rows
        for bad in (None, {}, {"stats": None}, {"stats": "x"}, {"stats": {"mods": "x"}},
                    {"stats": {"mods": {"success": "多", "failed": True}}}):
            rows = stat_rows(bad)
            self.assertEqual(len(rows), 4)
            self.assertTrue(all(isinstance(r[1], int) for r in rows))
        self.assertEqual(stat_rows({"stats": {"mods": {"failed": True}}})[0][3], 0)   # bool 不算数字

    def test_result_kind(self):
        from core.history_view import result_kind
        self.assertEqual(result_kind({"result": "成功"}), "ok")
        self.assertEqual(result_kind({"result": "模拟运行"}), "warn")
        self.assertEqual(result_kind({"result": "失败"}), "fail")
        self.assertEqual(result_kind({}), "fail")
        self.assertEqual(result_kind(None), "fail")

    def test_failed_count(self):
        from core.history_view import failed_count
        self.assertEqual(failed_count({"lists": {"failed": ["a", "b"]}}), 2)
        for bad in (None, {}, {"lists": None}, {"lists": {"failed": None}}, {"lists": {"failed": "x"}}):
            self.assertEqual(failed_count(bad), 0)

    def test_real_archives_all_render_without_error(self):
        """用户机器上的真实档案(只读)也要都能走完整条逻辑;没有就跳过。"""
        import glob
        files = glob.glob(os.path.expanduser("~/migration_history/*.json"))
        if not files:
            self.skipTest("没有真实档案")
        from core.history_view import log_lines, stat_rows, result_kind, failed_count
        for f in files:
            with open(f, encoding="utf-8") as fh:
                d = json.load(fh)
            lines, n = log_lines(d)
            self.assertEqual(len(stat_rows(d)), 4)
            result_kind(d), failed_count(d)
            self.assertGreaterEqual(n, len(lines))

    def test_module_does_not_import_tkinter_or_ui(self):
        src = (ROOT / "Minecraft迁移工具" / "core" / "history_view.py").read_text(encoding="utf-8")
        mods = set()
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Import):
                mods |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                mods.add(node.module.split(".")[0])
        self.assertNotIn("tkinter", mods)
        self.assertNotIn("ui", mods)


class _WinBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui.qt_main.window import QtMainWindow
        cls.W = QtMainWindow

    def setUp(self):
        self._clean()
        self.w = self.W()
        self.w.show()
        pump(30)

    def _wait_for_log(self, dialog):
        # FrameAnim 遇到长帧可平移时间轴，日志也会在最后一帧之后分批排版。
        deadline = time.perf_counter() + 1.0
        while (dialog.right_host._sliding or dialog._zoom_transition.isVisible()
               or dialog._log_timer.isActive()):
            if time.perf_counter() > deadline:
                self.fail("历史窗口动画或日志分批加载未结束")
            pump(5)
        self.assertEqual(dialog._log_offset, len(dialog._log_lines))

    def _clean(self):
        root = history_store._root()
        for p in (root.glob("*.json") if root.exists() else []):
            p.unlink()

    def tearDown(self):
        self.w._migration_running = False
        self.w.hide()
        self.w._close_session_log()
        self.w.deleteLater()
        pump(30)
        self._clean()

    def dialog(self):
        from ui.qt_main.history import HistoryDialog
        # 已关闭的对话框由 Qt 释放，仍打开的随 tearDown 里的父窗口一起销毁。
        return HistoryDialog(self.w)


class HistoryDialogViewTests(_WinBase):
    def test_apply_preview_highlights_changes_and_updates_each_list(self):
        from ui.qt_main.history import ApplyPreviewDialog
        record = rec(lists={
            "mods": [f"mod-{i}.jar" for i in range(404)],
            "configs": [f"config-{i}.toml" for i in range(15)],
            "extras": [],
            "failed": [],
        })
        dialog = ApplyPreviewDialog(self.w, record)
        self.addCleanup(dialog.close)
        dialog.show()
        pump(35)
        self.assertEqual([dialog.tabs.tabText(i) for i in range(dialog.tabs.count())],
                         ["模组", "配置", "其它文件"])
        self.assertEqual(dialog.summary_values["mods"].text(), "404")
        self.assertEqual(dialog.summary_values["configs"].text(), "15")
        self.assertEqual(dialog.summary_values["extras"].text(), "将清空")
        self.assertEqual(dialog.items.toPlainText().splitlines()[0], "mod-0.jar")
        self.assertEqual(dialog.list_count.text(), "404 项")
        dialog.tabs.setCurrentIndex(1)
        self.assertEqual(dialog.items.toPlainText().splitlines()[0], "config-0.toml")
        self.assertEqual(dialog.list_count.text(), "15 项")
        dialog.tabs.setCurrentIndex(2)
        self.assertEqual(dialog.items.toPlainText(), "")
        self.assertEqual(dialog.items.placeholderText(), "将清空此清单")
        self.assertEqual(dialog.list_count.text(), "将清空")
        self.assertTrue(dialog.confirm.isEnabled())
        self.assertIn("不会启动迁移", dialog.findChild(QtWidgets.QLabel, "previewNoticeText").text())

    def test_dialog_margin_click_preserves_main_list_focus_handler(self):
        from PySide6.QtTest import QTest

        self.w.edit_enabled = True
        self.w.blank_exit_edit = True
        d = self.dialog()
        d.show()
        pump(30)
        margin = QtCore.QPoint(5, 5)
        self.assertIsNone(d.childAt(margin))
        with mock.patch.object(self.w, "_blur_list_texts") as blur:
            QTest.mouseClick(d, QtCore.Qt.LeftButton, pos=margin)
            blur.assert_not_called()
        self.assertIs(d.window(), d)

    def test_history_uses_classic_theme_colors(self):
        history_store.save_record(rec())
        for _ in range(2):
            d = self.dialog()
            d.show()
            pump(30)
            theme = self.w.theme
            dark = QtGui.QColor(theme["bg"]).lightness() < 128
            self.assertEqual(d.colors["accent"], "#64b5f6" if dark else "#1e88e5")
            self.assertEqual(d.colors["ink"], theme["fg"])
            self.assertEqual(d.colors["soft"], theme["muted_fg"])
            self.assertEqual(d.log_view.palette().base().color().name(), theme["bg"])
            self.assertEqual(d.grab().toImage().pixelColor(4, 4).name(), theme["bg"])
            d.hide()
            self.w._toggle_theme()
            pump(40)

    def test_filter_search_and_delete_only_the_match(self):
        history_store.save_record(rec(id="a", epoch=1, source="D:/Builder", result="有失败"))
        history_store.save_record(rec(id="b", epoch=2, source="D:/Sky", result="成功"))
        d = self.dialog()
        d.search.setText("buILd")
        self.assertEqual(d._current()["id"], "a")
        self.assertIn("1 / 2", d.header.text())
        self.assertIn("374", d.list_widget.item(0).toolTip())
        self.assertFalse(d.clear_btn.isEnabled())
        with mock.patch.object(QtWidgets.QMessageBox, "question", return_value=QtWidgets.QMessageBox.Yes):
            d._clear_all()
            self.assertEqual(len(history_store.list_records()), 2)
            d._delete_current()
        self.assertIsNone(d._current())
        self.assertFalse(d.apply_btn.isEnabled())
        self.assertIn("没有匹配", d.detail.toPlainText())
        self.assertEqual(d.log_view.toPlainText(), "")
        d.search.clear()
        self.assertEqual(d._current()["id"], "b")
        self.assertTrue(d.clear_btn.isEnabled())

    def test_search_preserves_selected_record_and_avoids_rereading_the_log(self):
        history_store.save_record(rec(id="a", epoch=1, result="有失败"))
        history_store.save_record(rec(id="b", epoch=2, result="成功"))
        d = self.dialog()
        d.list_widget.setCurrentRow(1)
        with mock.patch.object(history_store, "load_record") as load:
            d.search.setText("失败")
            d.search.clear()
            d.search.setText("2026-11")
            self.assertEqual(d._current()["id"], "a")
            load.assert_not_called()

    def test_long_paths_are_preserved_and_do_not_push_out_log(self):
        target = "C:/" + "folder <abc> & test/" * 24 + "End"
        history_store.save_record(rec(target=target))
        d = self.dialog()
        d.resize(880, 520)
        d.show()
        pump(60)
        self.assertIn(target, d.detail.toPlainText())
        self.assertGreater(d.log_view.height(), 65)
        self.assertGreater(d.detail.verticalScrollBar().maximum(), 0)

    def test_cannot_reject_while_rollback_is_busy(self):
        d = self.dialog()
        d.show()
        d._rb_thread = object()
        try:
            d._set_buttons_for(None)
            self.assertFalse(d.close_btn.isEnabled())
            d.reject()
            self.assertTrue(d.isVisible())
            with mock.patch.object(QtWidgets.QMessageBox, "warning") as warning:
                self.assertFalse(d.close())
                warning.assert_called_once()
            self.assertTrue(d.isVisible())
            self.assertTrue(self.w._rollback_busy())
        finally:
            d._rb_thread = None
        d.reject()
        self.assertFalse(d.isVisible())

    def test_history_actions_have_semantic_button_kinds(self):
        d = self.dialog()
        # 「⤢ 放大」在 Tk 里是细边文字链,不是语义色按钮(见 mw_migration.py:605-608)
        self.assertIsNone(d.zoom_btn.property("kind"))
        self.assertEqual(d.rollback_btn.property("kind"), "danger")
        self.assertEqual(d.apply_btn.property("kind"), "neutral")
        self.assertEqual(d.delete_btn.property("kind"), "danger")
        self.assertEqual(d.clear_btn.property("kind"), "danger")

    def test_history_dir_is_the_temp_one(self):
        self.assertTrue(str(history_store._root()).startswith(str(Path(_tmp.name))))

    def test_header_shows_count_limit_and_folder(self):
        history_store.save_record(rec(id="a", epoch=1.0))
        history_store.save_record(rec(id="b", epoch=2.0))
        d = self.dialog()
        text = d.header.text()
        self.assertIn("共 2 份档案", text)
        self.assertIn("最多保存 %d 份" % history_store.get_limit(), text)
        self.assertIn(str(history_store._root()), text)

    def test_header_follows_delete(self):
        history_store.save_record(rec(id="a", epoch=1.0))
        history_store.save_record(rec(id="b", epoch=2.0))
        d = self.dialog()
        with mock.patch.object(QtWidgets.QMessageBox, "question", return_value=QtWidgets.QMessageBox.Yes):
            d._delete_current()
        self.assertIn("共 1 份档案", d.header.text())

    def test_empty_state(self):
        d = self.dialog()
        self.assertIn("共 0 份档案", d.header.text())
        self.assertIn("没有档案", d.detail.toPlainText())     # Tk 的空态骨架
        self.assertIn("源目录", d.detail.toPlainText())
        self.assertEqual(d.log_view.toPlainText(), "")
        self.assertEqual(d.log_count.text(), "")

    def test_overview_has_the_four_stat_rows_with_colored_numbers(self):
        history_store.save_record(rec())
        d = self.dialog()
        html = d.detail.toHtml()
        text = d.detail.toPlainText()
        for needle in ("源目录", "目标目录", "模组", "存档", "config", "其它", "耗时", "失败"):
            self.assertIn(needle, text, needle)
        self.assertIn("374", text)
        self.assertIn("2406", text)
        self.assertIn("跳过", text)
        self.assertIn(d._theme()["data_num_fg"].lower(), html.lower())          # 数字用数据色

    def span_colors(self, d):
        """概览里每一段带颜色的文字 → [(文字, 颜色小写)]。按 Qt 解析后的字符格式取,不靠字符串匹配 HTML。"""
        out = []
        blk = d.detail.document().begin()
        while blk.isValid():
            it = blk.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.text().strip():
                    out.append((frag.text().strip(), frag.charFormat().foreground().color().name().lower()))
                it += 1
            blk = blk.next()
        return out

    def color_of(self, d, text):
        for t, c in self.span_colors(d):
            if t == text:
                return c
        self.fail("概览里找不到文字 %r;实际有:%r" % (text, [t for t, _ in self.span_colors(d)]))

    def test_overview_numbers_use_the_data_color_and_skipped_uses_the_warning_color(self):
        history_store.save_record(rec())
        d = self.dialog()
        t = d._theme()
        self.assertEqual(self.color_of(d, "374"), t["data_num_fg"].lower())      # 成功数 → 数据色
        self.assertEqual(self.color_of(d, "2406"), t["data_num_fg"].lower())
        self.assertEqual(self.color_of(d, "3"), t["log_warning_fg"].lower())     # 跳过 3 → 警示色
        self.assertEqual(self.color_of(d, "1.5 秒"), t["data_num_fg"].lower())   # 耗时 → 数据色

    def test_zero_skipped_and_zero_failed_are_not_alarming(self):
        history_store.save_record(rec(stats={"mods": {"success": 5, "skipped": 0, "failed": 0}}))
        d = self.dialog()
        t = d._theme()
        colors = [c for tx, c in self.span_colors(d) if tx == "0"]
        self.assertTrue(colors)
        self.assertNotIn(t["log_warning_fg"].lower(), colors)                    # 跳过 0 → 灰,不是警示色
        self.assertNotIn(t["fail_fg"].lower(), colors)                           # 失败 0 → 绿,不是红

    def test_nonzero_failed_is_red(self):
        history_store.save_record(rec(stats={"mods": {"success": 5, "skipped": 0, "failed": 2}}))
        d = self.dialog()
        self.assertEqual(self.color_of(d, "2"), d._theme()["fail_fg"].lower())

    def test_result_text_color_matches_its_kind(self):
        t = None
        for result, key in (("成功", "ok_fg"), ("模拟运行", "log_warning_fg"), ("失败", "fail_fg")):
            self._clean()
            history_store.save_record(rec(result=result, mode="real"))
            d = self.dialog()
            t = d._theme()
            self.assertEqual(self.color_of(d, result), t[key].lower(), result)

    def test_overview_title_and_result_color(self):
        history_store.save_record(rec(result="成功", mode="real"))
        d = self.dialog()
        self.assertIn("2026-11-15 01:00:00", d.detail.toPlainText())
        self.assertIn("实际迁移", d.detail.toPlainText())

    def test_failed_row_shows_count_in_red_or_none_in_green(self):
        history_store.save_record(rec(lists={"mods": [], "configs": [], "extras": [],
                                           "failed": ["x.jar", "y.jar"]}))
        d = self.dialog()
        self.assertIn("2 条（详见日志）", d.detail.toPlainText())
        self.assertIn(d._theme()["fail_fg"].lower(), d.detail.toHtml().lower())
        history_store.save_record(rec(id="r2", epoch=2.0))
        d2 = self.dialog()                                 # 倒序:r2 在第 0 行,没有失败
        self.assertIn("无", d2.detail.toPlainText())
        self.assertNotIn("详见日志", d2.detail.toPlainText())

    def test_old_archive_without_saves_still_renders(self):
        history_store.save_record(rec(stats={"mods": {"success": 5, "skipped": 0, "failed": 0}}))
        d = self.dialog()
        self.assertIn("存档", d.detail.toPlainText())

    def test_garbage_record_does_not_break_the_dialog(self):
        history_store.save_record(rec(stats="坏的", lists=None, duration=None, log_lines=["x", None]))
        d = self.dialog()
        self.assertTrue(d.detail.toPlainText())          # 概览还是出来了

    def test_rolled_back_flag_is_shown(self):
        history_store.save_record(rec(rolled_back=True, rollback_time="2026-11-15 02:00:00"))
        d = self.dialog()
        self.assertIn("已回滚", d.detail.toPlainText())
        self.assertIn("2026-11-15 02:00:00", d.detail.toPlainText())


class HistoryDialogLogTests(_WinBase):
    def formats_by_line(self, d):
        """每一行日志的首个片段的 (文字, 前景, 背景, 字重)。"""
        doc = d.log_view.document()
        out = []
        blk = doc.begin()
        while blk.isValid():
            if blk.text():
                it = blk.begin()
                frag = None
                while not it.atEnd():
                    frag = it.fragment()
                    break
                fmt = frag.charFormat()
                out.append((blk.text(),
                            fmt.foreground().color().name().lower(),
                            fmt.background().color().name().lower(),
                            fmt.fontWeight()))
            blk = blk.next()
        return out

    def colors_by_line(self, d):
        """每一行日志的前景色(#rrggbb 小写)。"""
        return [(text, fg) for text, fg, _bg, _w in self.formats_by_line(d)]

    def test_info_subkind_colors_match_the_main_log(self):
        """历史日志的 90% 是 INFO；不叠子类色就会「所有行看起来一个颜色」。"""
        from ui import log_kinds
        history_store.save_record(rec(log_lines=[
            ["INFO", "【复制阶段】开始复制文件"],      # phase：青色 + 加粗
            ["INFO", "📦 待迁移文件 377 个"],          # stat：数据色
            ["INFO", "一行认不出子类的普通信息"],       # 保持 INFO 灰
        ]))
        d = self.dialog()
        t = d._theme()
        got = {text: (fg, bg, w) for text, fg, bg, w in self.formats_by_line(d)}
        phase = got["【复制阶段】开始复制文件"]
        self.assertEqual(phase[0], log_kinds.kind_color(t, "phase").lower())
        self.assertEqual(phase[2], QtGui.QFont.Bold)
        stat = got["📦 待迁移文件 377 个"]
        self.assertEqual(stat[0], log_kinds.kind_color(t, "stat").lower())
        plain = got["一行认不出子类的普通信息"]
        self.assertEqual(plain[0], t["log_info_fg"].lower())
        self.assertNotEqual(plain[2], QtGui.QFont.Bold)

    def test_error_line_gets_the_danger_background(self):
        """同 Tk 主日志：只有错误行铺淡红底。"""
        history_store.save_record(rec(log_lines=[
            ["INFO", "开始"],
            ["ERROR", "❌ 出错了"],
        ]))
        d = self.dialog()
        t = d._theme()
        got = {text: (fg, bg, w) for text, fg, bg, w in self.formats_by_line(d)}
        self.assertEqual(got["❌ 出错了"][1], t["danger_bg"].lower())
        self.assertNotEqual(got["开始"][1], t["danger_bg"].lower())

    def test_each_line_gets_the_color_of_its_level(self):
        history_store.save_record(rec())
        d = self.dialog()
        t = d._theme()
        got = dict(self.colors_by_line(d))
        self.assertEqual(got["开始"], t["log_info_fg"].lower())
        self.assertEqual(got["❌ 出错了"], t["log_error_fg"].lower())
        self.assertEqual(got["[模拟] x"], t["log_simulate_fg"].lower())
        self.assertEqual(d.log_count.text(), "3 行")

    def test_old_archive_levels_are_inferred(self):
        old = rec(log="普通\n✅ 好\n⚠️ 注意")
        old.pop("log_lines")
        history_store.save_record(old)
        d = self.dialog()
        t = d._theme()
        got = dict(self.colors_by_line(d))
        self.assertEqual(got["✅ 好"], t["log_success_fg"].lower())
        self.assertEqual(got["⚠️ 注意"], t["log_warning_fg"].lower())
        self.assertEqual(got["普通"], t["log_info_fg"].lower())

    def test_archive_without_log_says_so(self):
        r = rec()
        r.pop("log_lines")
        history_store.save_record(r)
        d = self.dialog()
        self.assertIn("这份档案没有日志", d.log_view.toPlainText())
        self.assertEqual(d.log_count.text(), "1 行")      # 同 Tk:占位那行也算一行

    def test_selecting_another_record_swaps_the_log(self):
        history_store.save_record(rec(id="a", epoch=1.0, log_lines=[["INFO", "甲"]]))
        history_store.save_record(rec(id="b", epoch=2.0, log_lines=[["INFO", "乙"], ["INFO", "丙"]]))
        d = self.dialog()                                  # 倒序:b 在第 0 行
        self.assertEqual(d.log_view.toPlainText().split(), ["乙", "丙"])
        d.list_widget.setCurrentRow(1)
        self.assertEqual(d.log_view.toPlainText().split(), ["甲"])
        self.assertEqual(d.log_count.text(), "1 行")

    def test_the_list_page_does_not_carry_the_log_so_it_is_read_per_selection(self):
        history_store.save_record(rec())
        d = self.dialog()
        self.assertNotIn("log", d.records[0])              # list_records 默认不带 log,避免列表页太重
        self.assertTrue(d.log_view.toPlainText())          # 但日志照样显示出来了(按 id 再读)

    def test_refresh_renders_the_log_once_per_selection(self):
        history_store.save_record(rec(id="a", epoch=1.0))
        history_store.save_record(rec(id="b", epoch=2.0))
        d = self.dialog()
        calls = []
        orig = d._show_log
        with mock.patch.object(d, "_show_log", lambda r: (calls.append(r and r["id"]), orig(r))[1]):
            d._refresh(keep_row=0)
            self.assertEqual(calls, ["b"])
            calls.clear()
            d._refresh(keep_row=1)
            self.assertEqual(calls, ["a"])                 # 换行也只渲染一遍,日志有几千行,别渲染两遍

    def test_refresh_after_delete_shows_the_next_record_not_the_deleted_one(self):
        history_store.save_record(rec(id="a", epoch=1.0, log_lines=[["INFO", "甲"]]))
        history_store.save_record(rec(id="b", epoch=2.0, log_lines=[["INFO", "乙"]]))
        d = self.dialog()
        with mock.patch.object(QtWidgets.QMessageBox, "question", return_value=QtWidgets.QMessageBox.Yes):
            d._delete_current()                            # 删掉第 0 行 b
        self.assertEqual(d.log_view.toPlainText().strip(), "甲")

    def test_large_log_loads_fast_enough(self):
        history_store.save_record(rec(log_lines=[["SIMULATE", "[模拟] 将复制: saves\\x\\%d" % i]
                                                  for i in range(2000)]))
        t0 = time.perf_counter()
        d = self.dialog()
        elapsed = time.perf_counter() - t0
        self.assertEqual(d.log_count.text(), "2000 行")
        self.assertLess(elapsed, 3.0, "2000 行日志渲染 %.2fs 太慢" % elapsed)
        d.show()
        pump(230)
        self.assertGreater(d.log_view.verticalScrollBar().maximum(), 0)
        self.assertEqual(d.log_view.verticalScrollBar().value(), 0)

    def test_log_follows_the_theme_colors(self):
        history_store.save_record(rec())
        d = self.dialog()
        dark = dict(self.colors_by_line(d))["❌ 出错了"]
        self.w._toggle_theme()
        pump(20)
        d2 = self.dialog()
        light = dict(self.colors_by_line(d2))["❌ 出错了"]
        self.assertNotEqual(dark, light)


class HistoryDialogScrollResetTests(_WinBase):
    """切档案 / 刷新列表时必须停掉滚轮缓动。

    缓动是控件自驱动的 QTimer：clear() 把滚动条归零之后，还在跑的那段动画会把
    旧目标值重新 setValue 回去 —— 新日志从上一个档案的位置开始、删档案后列表
    跳回原位。这两条都是真机上报过的症状，这里用「动画在跑 → 换档案/刷新 →
    等 80ms（足够跑十几帧）」来钉住。
    """

    def _shown_dialog(self):
        """没 show() 就没有布局：滚动条上限恒为 0，这个文件测的东西全都动不了。"""
        d = self.dialog()
        d.resize(900, 700)
        d.show()
        pump(40)
        return d

    def _scroll_to(self, view, target):
        view._sw_setup()
        view._sw_active = True
        view._sw_cur = float(view.verticalScrollBar().value())
        view._sw_target = float(target)
        view._sw_ensure_timer()

    def _pixel_wheel(self, view, dy):
        from PySide6.QtTest import QTest
        dialog = view.window()
        viewport = view.viewport()
        # QTest 向原生窗口发送物理坐标。高 DPI 下直接传逻辑坐标会命中相邻控件。
        point = viewport.mapTo(dialog, viewport.rect().center()) * dialog.devicePixelRatioF()
        QTest.wheelEvent(dialog.windowHandle(), point, QtCore.QPoint(), QtCore.QPoint(0, dy))

    def test_switching_records_stops_the_log_scroll(self):
        long = [["INFO", "第 %d 行" % i] for i in range(300)]
        history_store.save_record(rec(id="a", epoch=1.0, log_lines=long))
        history_store.save_record(rec(id="b", epoch=2.0, log_lines=long))
        d = self._shown_dialog()                           # 倒序:b 在第 0 行
        self.assertGreater(d.log_view.verticalScrollBar().maximum(), 60)
        self._scroll_to(d.log_view, 60)
        d.list_widget.setCurrentRow(1)                     # 换到 a
        pump(80)
        self.assertFalse(getattr(d.log_view, "_sw_active", False), "切档案后缓动还在跑")
        self.assertEqual(d.log_view.verticalScrollBar().value(), 0, "新日志没有回到顶部")

    def test_refresh_stops_the_list_scroll(self):
        for i in range(20):
            history_store.save_record(rec(id="r%d" % i, epoch=float(i)))
        d = self._shown_dialog()
        self.assertGreater(d.list_widget.verticalScrollBar().maximum(), 60)
        self._scroll_to(d.list_widget, 60)
        d._refresh(keep_row=0)
        pump(80)
        self.assertFalse(getattr(d.list_widget, "_sw_active", False), "刷新后缓动还在跑")
        self.assertEqual(d.list_widget.verticalScrollBar().value(), 0, "刷新后列表跳回旧位置")

    def test_card_paint_reuses_rows_without_copying_logs_through_qt(self):
        lines = [["INFO", f"row-{i}"] for i in range(2000)]
        records = [rec(id=str(i), source=f"D:/source-{i}", log_lines=lines) for i in range(12)]
        with mock.patch.object(history_store, "list_records", return_value=records):
            d = self._shown_dialog()
        view = d.list_widget
        vp = view.viewport()
        self.assertTrue(vp.autoFillBackground())
        self.assertIs(d._current(), records[0])
        self.assertIsNone(view.item(0).data(QtCore.Qt.UserRole + 1))
        delegate = d.card_delegate
        vp.grab()
        with mock.patch.object(delegate, "_draw_card", wraps=delegate._draw_card) as draw:
            # 强制整屏重画，模拟非整数缩放。只允许为新露出的行排版。
            for offset in range(1, 16):
                view.verticalScrollBar().setValue(offset)
                vp.grab()
            self.assertLessEqual(draw.call_count, 1)
            draw.reset_mock()
            d.search.setText("source-8")
            vp.grab()
            self.assertIs(d._current(), records[8])
            self.assertIs(draw.call_args.args[2], records[8])
            self.assertEqual(len(d._log_lines), 2000)
            d.search.clear()
            self.assertIs(d._current(), records[8])
            self.assertEqual(view.currentRow(), 8)

    def test_archive_wheel_interrupts_zoom_restore_on_the_first_pixel(self):
        records = [rec(id=str(i)) for i in range(12)]
        with mock.patch.object(history_store, "list_records", return_value=records):
            d = self._shown_dialog()
        zoom = d._zoom_transition
        with mock.patch("ui.qt_main.history.fx.anim_scale", return_value=1):
            d.zoom_btn.click()
            zoom.anim.setCurrentTime(zoom.anim.duration())
            d.zoom_btn.click()
        self.assertTrue(zoom.isVisible())
        self._pixel_wheel(d.list_widget, -11)
        self.assertFalse(zoom.isVisible())
        self.assertIsNone(zoom.normal)
        self.assertEqual(d.list_widget.verticalScrollBar().value(), 11)
        self.assertFalse(d.list_widget._sw_busy())

    def test_closing_modal_history_releases_cached_cards_and_busy_hook(self):
        from ui.qt_main.history import HistoryDialog
        history_store.save_record(rec())
        for method in ("close", "reject"):
            d = HistoryDialog(self.w)
            QtCore.QTimer.singleShot(0, getattr(d, method))
            d.exec()
            self.assertIsNone(self.w._rollback_busy)
            self.assertFalse(self.w.findChildren(HistoryDialog))

    def test_slide_finish_yields_and_pending_batches_follow_selection(self):
        lines = [["INFO", f"row-{i}"] for i in range(2000)]
        history_store.save_record(rec(id="a", epoch=1, log_lines=lines))
        history_store.save_record(rec(id="b", epoch=2, log_lines=[["INFO", "other"]]))
        d = self._shown_dialog()
        with mock.patch.object(history_store, "load_record") as load:
            d.list_widget.setCurrentRow(1)
            load.assert_not_called()
        first = d._log_offset
        self.assertLess(first, 2000)
        d.right_host._anim.stop()
        d.right_host._finish_slide()
        self.assertEqual(d._log_offset, first)
        self.assertTrue(d._log_timer.isActive())
        d._log_timer.stop()
        d._append_log_batch()
        self.assertEqual(d._log_offset, first + d._LOG_BATCH)
        self.assertTrue(d._log_timer.isActive())
        d.list_widget.setCurrentRow(0)
        pump(220)
        self.assertEqual(d.log_view.toPlainText().splitlines(), ["other"])
        self.assertFalse(d._log_timer.isActive())

    def test_touchpad_takes_over_history_slide_and_resumes_log_once(self):
        lines = [["INFO", f"line-{i}"] for i in range(480)]
        history_store.save_record(rec(id="a", epoch=1, log_lines=lines))
        history_store.save_record(rec(id="b", epoch=2))
        d = self._shown_dialog()
        d.list_widget.setCurrentRow(1)
        self.assertTrue(d.right_host._sliding)
        self._pixel_wheel(d.log_view, -11)
        self.assertEqual(d.log_view.verticalScrollBar().value(), 11)
        self.assertFalse(d.right_host._sliding)
        self.assertIsNone(d.right_host._snap._pix)
        self.assertEqual(d.right_host._anim.state(), QtCore.QAbstractAnimation.Stopped)
        pump(320)
        self.assertEqual(d.log_view.toPlainText().splitlines(), [line[1] for line in lines])
        self.assertEqual(d.log_view.verticalScrollBar().value(), 11)

    def test_resume_after_hiding_during_slide_preserves_full_log_and_scroll(self):
        lines = [["INFO", f"line-{i}"] for i in range(2000)]
        history_store.save_record(rec(id="a", epoch=1, log_lines=lines))
        history_store.save_record(rec(id="b", epoch=2))
        d = self._shown_dialog()
        d.list_widget.setCurrentRow(1)
        d.hide()
        self.assertFalse(d._log_timer.isActive())
        d.show()
        bar = d.log_view.verticalScrollBar()
        bar.setValue(35)
        self.assertEqual(bar.value(), 35)
        pump(550)
        self.assertEqual(d.log_view.toPlainText().splitlines(), [line[1] for line in lines])
        self.assertFalse(d._log_timer.isActive())
        self.assertEqual(bar.value(), 35)

    def test_slide_uses_frame_anim_and_defers_tail_log_until_slide_done(self):
        """长日志切档案时先铺首屏让滑入动画满帧起跑，滑入落位后再把剩余日志补全，连续切换不串台。"""
        from ui.qt_frame_anim import FrameAnim
        long_a = [["INFO", "A-行-%d" % i] for i in range(400)]
        long_b = [["INFO", "B-行-%d" % i] for i in range(400)]
        history_store.save_record(rec(id="a", epoch=1.0, log_lines=long_a))
        history_store.save_record(rec(id="b", epoch=2.0, log_lines=long_b))
        d = self._shown_dialog()
        self.assertIsInstance(d.right_host._anim, FrameAnim)
        # 切到 a（第 1 行）：动画期间已显示首屏且计数已是完整 400 行，滑完后 400 行全部补齐
        d.list_widget.setCurrentRow(1)
        self.assertEqual(d.log_count.text(), "400 行")
        self.assertIn("A-行-0", d.log_view.toPlainText())
        self.assertTrue(d.right_host._sliding)
        self.assertNotIn("A-行-399", d.log_view.toPlainText())
        self._wait_for_log(d)
        self.assertFalse(d.right_host._sliding)
        text = d.log_view.toPlainText()
        self.assertIn("A-行-399", text)
        self.assertNotIn("B-行-0", text)
        self.assertEqual(d.log_view.verticalScrollBar().value(), 0)

        # 快速连续切 b → a：不能把 b 的剩余日志误插进 a
        d.list_widget.setCurrentRow(0)
        d.list_widget.setCurrentRow(1)
        self._wait_for_log(d)
        final_text = d.log_view.toPlainText()
        self.assertIn("A-行-399", final_text)
        self.assertNotIn("B-行-", final_text)


class HistoryDialogZoomTests(_WinBase):
    def dialog(self):
        # 离屏屏幕默认只有 800×800 物理像素，200% 下自动限宽会让右栏宽度为零。
        d = super().dialog()
        d.resize(900, 700)
        return d

    def test_zoom_survives_layout_and_reverses_from_visible_frame(self):
        history_store.save_record(rec())
        d = self.dialog()
        d.show()
        pump(200)
        self.assertGreater(d.log_view.viewport().width(), 0)
        zoom = d._zoom_transition
        with mock.patch("ui.qt_main.history.fx.anim_scale", return_value=1):
            d.zoom_btn.click()
            d.layout().activate()
            self.assertTrue(zoom.isVisible())
            self.assertEqual(zoom.geometry(), d.right_host.geometry())
            zoom.anim.setCurrentTime(zoom.anim.duration() // 2)
            progress = zoom.fraction
            self.assertAlmostEqual(progress, .5)
            middle = zoom.grab().toImage()
            self.assertNotEqual(middle, zoom.normal.toImage())
            self.assertNotEqual(middle, zoom.large.toImage())
            d.zoom_btn.click()
            self.assertAlmostEqual(zoom.anim.startValue(), progress)
            zoom.anim.setCurrentTime(zoom.anim.duration())
            self.assertFalse(zoom.isVisible())
            self.assertIsNone(zoom.large)
            self.assertTrue(d.list_widget.isVisible())
        with mock.patch("ui.qt_main.history.fx.anim_scale", return_value=0), \
                mock.patch.object(zoom, "capture") as capture:
            d.zoom_btn.click()
            capture.assert_not_called()
            self.assertFalse(d.detail.isVisible())

    def test_zoom_preserves_reading_position_and_stops_on_hide(self):
        lines = [["INFO", f"{i} " + "example-path/" * 8] for i in range(450)]
        history_store.save_record(rec(log_lines=lines))
        d = self.dialog()
        d.show()
        pump(280)
        view = d.log_view
        bar = view.verticalScrollBar()
        bar.setValue(bar.maximum() // 2)
        anchor = view.cursorForPosition(QtCore.QPoint()).blockNumber()
        d.zoom_btn.click()
        pump(350)
        self.assertEqual(view.cursorForPosition(QtCore.QPoint()).blockNumber(), anchor)
        self.assertFalse(d._zoom_transition.isVisible())
        bar.setValue(bar.maximum())
        d.zoom_btn.click()
        pump(350)
        self.assertEqual(bar.value(), bar.maximum())
        d.zoom_btn.click()
        d.hide()
        self.assertFalse(d._zoom_transition.reflow.isActive())
        self.assertIsNone(d._zoom_transition.normal)

    def test_issue_filter_during_slide_and_restore(self):
        lines = [["INFO", str(i)] for i in range(400)] + [["WARNING", "warn"], ["ERROR", "error"]]
        history_store.save_record(rec(id="a", epoch=1, log_lines=lines))
        history_store.save_record(rec(id="b", epoch=2, log_lines=[["INFO", "clean"]]))
        d = self.dialog()
        d.show()
        self.assertFalse(d.issues_btn.isEnabled())
        d.list_widget.setCurrentRow(1)
        d.issues_btn.click()
        self._wait_for_log(d)
        self.assertEqual(d.log_view.toPlainText().splitlines(), ["warn", "error"])
        self.assertEqual(d.log_count.text(), "2 行")
        d.issues_btn.click()
        self.assertEqual(len(d.log_view.toPlainText().splitlines()), 402)
        d.list_widget.setCurrentRow(0)
        d.list_widget.setCurrentRow(1)
        d.zoom_btn.click()
        self._wait_for_log(d)
        self.assertIn("399", d.log_view.toPlainText())
        d.issues_btn.click()
        d.search.setText("no-match")
        self.assertFalse(d.issues_btn.isChecked())
        self.assertIn("没有匹配", d.zoom_head.text())
        d.zoom_btn.click()
        self.assertTrue(d.list_widget.isVisible())

    def test_zoom_hides_the_list_and_overview_then_restores(self):
        history_store.save_record(rec())
        d = self.dialog()
        d.show()
        pump(20)
        self.assertTrue(d.list_widget.isVisible() and d.detail.isVisible())
        self.assertEqual(d.zoom_btn.text(), "⤢  放大")
        d.zoom_btn.click()
        self.assertFalse(d.list_widget.isVisible())
        self.assertFalse(d.detail.isVisible())
        self.assertTrue(d.log_view.isVisible())
        self.assertEqual(d.zoom_btn.text(), "⤡  还原")
        d.zoom_btn.click()
        self.assertTrue(d.list_widget.isVisible() and d.detail.isVisible())
        self.assertEqual(d.zoom_btn.text(), "⤢  放大")


class HistoryDialogConfirmTests(_WinBase):
    def make_rollbackable(self):
        from core.migrator import do_backup
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        a, b = Path(tmp.name) / "A", Path(tmp.name) / "B"
        for target in (a, b):
            (target / "config").mkdir(parents=True)
            file = target / "config/x.toml"
            file.write_bytes(b"before")
            do_backup(target, record_id="r1")
            file.write_bytes(b"after")
        self.w.target_path = str(b)
        history_store.save_record(rec(mode="real", target=str(a)))
        return self.dialog(), a, b

    def test_worker_restores_archive_target_even_if_other_instance_has_same_id(self):
        d, a, b = self.make_rollbackable()
        self.assertTrue(d.rollback_btn.isEnabled())
        with mock.patch("ui.qt_main.history.pick_rollback_parts", return_value={"config"}), \
                mock.patch.object(d, "_confirm_rollback", return_value=True), \
                mock.patch.object(QtWidgets.QMessageBox, "information") as info, \
                mock.patch.object(QtWidgets.QMessageBox, "critical") as error:
            d._do_rollback()
            deadline = time.monotonic() + 10
            while d._rb_thread is not None and time.monotonic() < deadline:
                pump(10)
            if d._rb_thread is not None:
                d._rb_thread.quit()
                d._rb_thread.wait()
                self.fail("回滚未正常结束")
            error.assert_not_called()
            info.assert_called_once()
        self.assertEqual((a / "config/x.toml").read_bytes(), b"before")
        self.assertEqual((b / "config/x.toml").read_bytes(), b"after")
        self.assertTrue(history_store.load_record("r1")["rolled_back"])

    def test_backup_identity_checked_again_after_confirmation(self):
        d, _, _ = self.make_rollbackable()
        record = d._current()
        self.assertIsNone(d._record_backup_dir(dict(record, mode="dry")))
        self.assertIsNone(d._record_backup_dir(dict(record, _id_mismatch=True)))
        manifest = d._record_backup_dir(record) / "manifest.json"

        def change_manifest(*args):
            manifest.write_text('{"record":"other"}', encoding="utf-8")
            return True

        with mock.patch("ui.qt_main.history.pick_rollback_parts", return_value={"config"}), \
                mock.patch.object(d, "_confirm_rollback", side_effect=change_manifest), \
                mock.patch.object(QtWidgets.QMessageBox, "critical") as error, \
                mock.patch.object(d, "_start_rollback_worker") as start:
            d._do_rollback()
            error.assert_called_once()
            start.assert_not_called()
        manifest.write_bytes(b"{")
        self.assertIsNone(d._record_backup_dir(record))
        manifest.write_bytes(b'{"record":"r1","dirs":{"config":null}}')
        self.assertIsNone(d._record_backup_dir(record))
        manifest.unlink()
        self.assertEqual(d._record_backup_dir(record), manifest.parent)

    def test_replaced_record_stops_rollback(self):
        d, _, b = self.make_rollbackable()

        def replace_record(*args):
            history_store.save_record(rec(mode="real", target=str(b)))
            return True

        with mock.patch("ui.qt_main.history.pick_rollback_parts", return_value={"config"}), \
                mock.patch.object(d, "_confirm_rollback", side_effect=replace_record), \
                mock.patch.object(QtWidgets.QMessageBox, "critical") as error, \
                mock.patch.object(d, "_start_rollback_worker") as start:
            d._do_rollback()
            error.assert_called_once()
            start.assert_not_called()
            self.assertEqual(d._current()["target"], str(b))

    def test_invalid_lists_do_not_break_apply_or_split_strings(self):
        history_store.save_record(rec())
        path = history_store._root() / "r1.json"
        for lists in ("bad", {"mods": "bad", "configs": [None, {}, " "]}):
            path.write_text(json.dumps(rec(lists=lists)), encoding="utf-8")
            self.assertFalse(self.w._apply_last_record())
            d = self.dialog()
            d._apply_current()
            self.assertNotEqual(d.result(), QtWidgets.QDialog.Accepted)

    def test_delete_and_clear_report_failures(self):
        history_store.save_record(rec())
        d = self.dialog()
        with mock.patch.object(QtWidgets.QMessageBox, "question", return_value=QtWidgets.QMessageBox.Yes), \
                mock.patch.object(QtWidgets.QMessageBox, "warning") as warning, \
                mock.patch.object(history_store, "delete_record", return_value=False), \
                mock.patch.object(history_store, "clear_all", return_value=0):
            d._delete_current()
            d._clear_all()
            self.assertEqual(warning.call_count, 2)
            self.assertEqual(len(d.records), 1)

    def test_delete_confirmation_names_the_record_and_says_games_are_untouched(self):
        history_store.save_record(rec())
        d = self.dialog()
        with mock.patch.object(QtWidgets.QMessageBox, "question",
                               return_value=QtWidgets.QMessageBox.No) as q:
            d._delete_current()
        text = q.call_args[0][2]
        self.assertIn("2026-11-15 01:00:00", text)
        self.assertIn("不影响任何游戏文件", text)
        self.assertEqual(len(history_store.list_records()), 1)         # 点了「否」没删

    def test_confirm_rollback_default_button_is_the_safe_one(self):
        history_store.save_record(rec())
        d = self.dialog()
        seen = {}

        def fake_exec(box):
            seen["default"] = box.defaultButton().text()
            seen["text"] = box.text()
            seen["buttons"] = [b.text() for b in box.buttons()]
            seen["kinds"] = [b.property("kind") for b in box.buttons()]
            return 0
        with mock.patch.object(QtWidgets.QMessageBox, "exec", fake_exec):
            go = d._confirm_rollback(rec(), {"mods", "config"})
        self.assertFalse(go)                                           # 没点「回滚」
        self.assertEqual(seen["default"], "先不滚")                    # 回车不会误回滚
        self.assertEqual(seen["buttons"], ["回滚", "先不滚"])
        self.assertEqual(seen["kinds"], ["danger", "neutral"])

    def test_confirm_rollback_text_is_complete(self):
        d = self.dialog()
        seen = {}
        with mock.patch.object(QtWidgets.QMessageBox, "exec",
                               lambda box: seen.update(text=box.text()) or 0):
            d._confirm_rollback(rec(), {"mods", "config"})
        t = seen["text"]
        self.assertIn(rec()["target"], t)
        self.assertIn("2026-11-15 01:00:00", t)                        # 说清是哪一次
        self.assertIn("会用备份覆盖当前内容", t)
        self.assertIn("迁移前不存在的东西会被删掉", t)
        self.assertIn("此操作不可撤销", t)
        self.assertIn("config / mods", t)                              # 本次还原哪些

    def test_confirm_rollback_without_a_time_uses_the_latest_wording(self):
        d = self.dialog()
        seen = {}
        with mock.patch.object(QtWidgets.QMessageBox, "exec",
                               lambda box: seen.update(text=box.text()) or 0):
            d._confirm_rollback({"id": "x"}, {"mods"})
        self.assertIn("恢复到最近一次迁移之前", seen["text"])

    def test_clicking_rollback_in_the_confirmation_returns_true(self):
        d = self.dialog()
        with mock.patch.object(QtWidgets.QMessageBox, "exec", return_value=0), \
                mock.patch.object(QtWidgets.QMessageBox, "clickedButton",
                                  lambda box: next(b for b in box.buttons() if b.text() == "回滚")):
            self.assertTrue(d._confirm_rollback(rec(), {"mods"}))

    def test_declining_the_confirmation_does_not_start_a_rollback(self):
        d, _, _ = self.make_rollbackable()
        started = []
        with mock.patch("ui.qt_main.history.pick_rollback_parts", return_value={"mods"}), \
                mock.patch.object(d, "_confirm_rollback", return_value=False), \
                mock.patch.object(d, "_start_rollback_worker", lambda *a: started.append(a)):
            d._do_rollback()
        self.assertEqual(started, [])

    def test_accepting_the_confirmation_starts_it_with_the_chosen_parts(self):
        d, a, _ = self.make_rollbackable()
        started = []
        with mock.patch("ui.qt_main.history.pick_rollback_parts", return_value={"mods"}), \
                mock.patch.object(d, "_confirm_rollback", return_value=True), \
                mock.patch.object(d, "_start_rollback_worker", lambda *a: started.append(a)):
            d._do_rollback()
        self.assertEqual(len(started), 1)
        self.assertEqual(started[0][0], str(a))
        self.assertEqual(started[0][3], {"mods"})


if __name__ == "__main__":
    unittest.main()
