"""Qt 执行日志：折叠、原文、分页和迁移进度。"""
import unittest
from unittest import mock

import test_qt_update_fixes as base
from PySide6 import QtCore, QtGui
from PySide6.QtTest import QTest
from utils import i18n


def setUpModule():
    base.setUpModule()


class SmartLogTests(base._WinBase):
    def setUp(self):
        super().setUp()
        self.w._migration_running = True
        self.w._clear_log()
        self.box = self.w.log_text
        self.doc = self.box.document()

    def copies(self, start, stop):
        for n in range(start, stop):
            self.w.log(f"✅ 已复制: file-{n}.jar", "SUCCESS")

    def click(self, row, link=None):
        cursor = QtGui.QTextCursor(self.doc.findBlockByNumber(row))
        point = self.box.cursorRect(cursor).center()
        point.setX(point.x() + 6)
        if link:
            for x in range(self.box.viewport().width()):
                point.setX(x)
                if self.box.anchorAt(point) == link:
                    break
            else:
                self.fail(f"Missing {link} link")
        QTest.mouseClick(self.box.viewport(), QtCore.Qt.LeftButton, pos=point)

    def test_summary_and_expansion_preserve_parameter_paragraphs_and_originals(self):
        self.w.log("上一条")
        model = self.w._smart_log
        start = model.position
        for text in ("源: D:/mods", "目标: E:/mods", "存档: A\u2029B", "模组 4 项"):
            self.w.log(text)
        lines = self.box.toPlainText()
        self.assertIn("A\nB", lines)
        model.summarize_since(start, "实际迁移 · 模组 4 项")
        self.assertEqual(self.box.toPlainText(), "上一条\n实际迁移 · 模组 4 项\n")
        self.assertEqual([s for s, _ in model.originals(0, model.total)], lines.splitlines())
        self.click(1)
        self.assertIn("存档: A\nB", self.box.toPlainText())
        self.click(1)
        self.w._open_big_log_view()
        self.assertEqual(self.w._log_big_text.toPlainText(), lines)

    def test_summary_never_hides_warnings_and_errors(self):
        model = self.w._smart_log
        start = model.position
        self.w.log("源: D:/mods")
        self.w.log("警告 a.jar\u2029跳过 b.jar", "WARN")
        self.w.log("失败 c.jar", "ERROR")
        model.summarize_since(start, "不可见")
        self.w._open_big_log_view()
        for box in (self.box, self.w._log_big_text):
            self.assertNotIn("不可见", box.toPlainText())
            self.assertEqual([box.document().findBlockByNumber(i).userState()
                              for i in range(4)], [1, 2, 2, 3])

    def test_settings_bookkeeping_stays_on_disk(self):
        self.w._record_log("配置已保存", "OK")
        self.w._session_log.flush()
        self.assertIn("配置已保存", self.w._session_log.path.read_text(encoding="utf-8"))
        self.assertEqual(self.w._smart_log.total, 0)
        self.assertEqual(self.box.toPlainText(), "")

    def start_with_precheck(self, value):
        self.w._migration_running = False
        self.w.source_path = self.w.target_path = str(base.CFG.parent)
        self.w.world_name = "test-world"
        self.w.mod_text.setPlainText("a.jar")
        self.w.config["start_countdown"] = 0
        with mock.patch("core.precheck.run_precheck", side_effect=[value]), \
                mock.patch.object(self.w, "_begin_prepare") as prepare:
            self.w._start_migration()
            prepare.assert_called_once()

    def test_precheck_exception_does_not_report_success(self):
        self.start_with_precheck(ValueError("test-error"))
        self.assertIn("test-error", self.box.toPlainText())
        self.assertNotIn("自检通过", self.box.toPlainText())

    def test_precheck_tips_fold_when_no_warning(self):
        items = [{"level": "info", "text": f"test-info-{i}"} for i in range(3)]
        self.start_with_precheck({"items": items})
        self.assertIn("自检通过", self.box.toPlainText())
        self.assertNotIn("test-info", self.box.toPlainText())
        self.click(0)
        self.assertIn("test-info-2", self.box.toPlainText())

    def test_resize_follows_tail_without_moving_a_reader(self):
        for i in range(60):
            self.w.log(f"记录 {i}")
        base.pump(30)
        bar = self.box.verticalScrollBar()
        self.assertGreater(bar.maximum(), 20)
        for height in (1230, 950):
            self.w.resize(1100, height)
            base.pump(40)
            self.assertEqual(bar.value(), bar.maximum())
            self.assertTrue(self.w.log_jump.isHidden())
        bar.setValue(10)
        self.w.resize(1100, 1230)
        base.pump(40)
        self.assertEqual(bar.value(), 10)
        self.assertFalse(self.w.log_jump.isHidden())

    def test_threshold_live_update_and_navigation(self):
        self.w.log("warning", "WARNING")
        self.copies(0, 2)
        self.assertIn("file-0.jar", self.box.toPlainText())
        self.copies(2, 105)
        base.pump(150)
        self.assertEqual(self.doc.blockCount(), 3)
        self.assertIn("105 个", self.box.toPlainText())
        with mock.patch("ui.qt_main.smart_log.fx.anim_scale", return_value=1.0):
            self.click(1)
            self.assertTrue(self.w._smart_log.transition.active)
        self.assertEqual(self.doc.blockCount(), 103)
        self.click(1, "next")
        self.assertIn("file-100.jar", self.box.toPlainText())
        self.copies(105, 110)
        base.pump(150)
        self.assertIn("file-109.jar", self.box.toPlainText())
        self.assertEqual(self.doc.blockCount(), 13)
        self.click(1, "prev")
        self.assertIn("file-0.jar", self.box.toPlainText())
        self.click(1)
        self.assertEqual(self.doc.blockCount(), 3)
        self.assertEqual(self.doc.begin().userState(), 2)

    def test_pager_keeps_position_and_ignores_disabled_clicks(self):
        self.copies(0, 403)
        base.pump(150)
        self.click(0)
        self.click(0, "disabled-prev")
        self.assertIn("file-0.jar", self.box.toPlainText())
        y = self.box.cursorRect(QtGui.QTextCursor(self.doc.begin())).center().y()

        def button_bounds(action):
            pixels = [x for x in range(self.box.viewport().width())
                      if self.box.anchorAt(QtCore.QPoint(x, y)) == action]
            return min(pixels), max(pixels)

        left, right = button_bounds("next")
        point = QtCore.QPoint((left + right) // 2, y)
        QTest.mousePress(self.box.viewport(), QtCore.Qt.LeftButton, pos=point)
        QTest.mouseRelease(self.box.viewport(), QtCore.Qt.LeftButton, pos=QtCore.QPoint(5, y))
        self.assertIn("file-0.jar", self.doc.begin().next().text())
        for first in (100, 200, 300, 400, 400):
            QTest.mouseClick(self.box.viewport(), QtCore.Qt.LeftButton, pos=point)
            self.assertIn(f"file-{first}.jar", self.doc.begin().next().text())
            action = "next" if first < 400 else "disabled-next"
            self.assertEqual(button_bounds(action), (left, right))
        self.assertEqual(self.box.anchorAt(point), "disabled-next")
        self.click(0, "prev")
        self.assertIn("file-300.jar", self.doc.begin().next().text())

    def test_count_animation_retargets_without_editing_log_frames(self):
        self.copies(0, 99)
        model = self.w._smart_log
        model.flush()
        motion = model.numbers
        motion.anim.setCurrentTime(motion.anim.duration())
        self.copies(99, 100)
        model.flush()
        self.assertEqual(motion.cursor.selectedText(), "100")
        revision = self.doc.revision()
        motion.anim.setCurrentTime(40)
        current = motion.anim.currentValue()
        self.assertTrue(99 < current < 100)
        self.box.viewport().grab()
        self.assertEqual(revision, self.doc.revision())
        self.copies(100, 403)
        model.flush()
        self.assertAlmostEqual(motion.anim.startValue(), current)
        self.assertIn("403 个", self.doc.begin().text())
        self.click(0)
        self.assertFalse(self.box.extraSelections())
        self.click(0, "next")
        self.assertEqual(motion.cursor.selectedText(), "101–200 / 403")
        self.click(0, "prev")
        self.assertEqual(motion.old_range, "101–200 / 403")
        motion.anim.setCurrentTime(motion.anim.duration())
        self.assertFalse(self.box.extraSelections())

    def test_count_motion_respects_effects_and_clear(self):
        model = self.w._smart_log
        with mock.patch("ui.qt_main.smart_log.fx.anim_scale", return_value=0):
            self.copies(0, 12)
            model.flush()
            self.assertIsNone(model.numbers.cursor)
            self.assertIn("12 个", self.doc.begin().text())
        self.copies(12, 14)
        model.flush()
        self.assertTrue(self.box.extraSelections())
        self.w._clear_log()
        self.assertFalse(self.box.extraSelections())
        self.assertIsNone(model.numbers.cursor)

    def test_badge_click_and_reverse_keep_detail_alignment(self):
        self.copies(0, 4)
        self.w.log("next", "WARNING")
        transition = self.w._smart_log.transition
        viewport = self.box.viewport()
        for opening in (True, False, True, False):
            block = self.doc.begin()
            rect = self.box.cursorRect(QtGui.QTextCursor(block))
            self.assertGreaterEqual(rect.x(), 20)
            point = QtCore.QPoint(rect.x() - 14, rect.center().y())
            if transition.active:
                transition.anim.setCurrentTime(transition.anim.duration() // 3)
                previous = transition.fraction
            else:
                previous = 0.0
            QTest.mouseClick(viewport, QtCore.Qt.LeftButton, pos=point)
            self.assertAlmostEqual(transition.anim.startValue(), previous)
            self.assertTrue(transition.active)
            self.assertEqual(transition.opening, opening)
            self.assertGreater(transition.distance, 0)
            self.assertEqual(self.doc.begin().next().blockFormat().leftMargin(), 0)
            self.assertEqual(self.doc.lastBlock().previous().userState(), 2)
        base.pump(230)
        self.assertFalse(transition.active)
        self.assertEqual(self.doc.blockCount(), 3)

    def test_transparent_viewport_paints_only_current_animation_frame(self):
        # 为标题、展开中的明细和底部 32px 的透明采样区留足空间。
        self.w.resize(self.w.width(), 1080)
        viewport = self.box.viewport()
        viewport.setAutoFillBackground(False)
        viewport.setStyleSheet("background: transparent;")
        self.copies(0, 12)
        base.pump(100)
        transition = self.w._smart_log.transition
        self.click(0)
        transition.anim.stop()
        # 展开起点和中间帧的下半部均应透出实时背景，不能画出最终明细或黑底。
        for fraction in (0.0, 0.35, 0.5):
            transition._step(fraction)
            image = QtGui.QImage(viewport.size(), QtGui.QImage.Format_ARGB32_Premultiplied)
            image.fill(QtCore.Qt.transparent)
            viewport.render(image, QtCore.QPoint(), QtGui.QRegion(), viewport.RenderFlag(0))
            area = image.copy(0, image.height() - 32, image.width(), 32)
            self.assertFalse(any(area.constBits()))
            self.assertTrue(any(image.constBits()))
        transition.cancel()

    def test_effects_off_skips_fold_capture(self):
        self.copies(0, 4)
        transition = self.w._smart_log.transition
        with mock.patch("ui.qt_main.smart_log.fx.anim_scale", return_value=0), \
                mock.patch.object(transition, "capture") as capture:
            self.click(0)
            self.assertEqual(self.doc.blockCount(), 6)
            self.click(0)
            self.assertEqual(self.doc.blockCount(), 2)
            capture.assert_not_called()

    def test_long_run_preserves_warning_error_and_raw_pages(self):
        self.w.log("early", "WARNING")
        self.copies(0, 6500)
        self.w.log("late", "ERROR")
        self.assertEqual(self.doc.blockCount(), 4)
        self.assertEqual(self.doc.begin().text(), "early")
        self.assertEqual(self.doc.lastBlock().previous().userState(), 3)
        self.click(1)
        self.w._open_big_log_view()
        big = self.w._log_big_text
        tail = big.toPlainText()
        self.assertEqual(big.document().lastBlock().previous().userState(), 3)
        self.w._big_prev.click()
        head = big.toPlainText()
        self.w.log("later")
        self.assertEqual(big.toPlainText(), head)
        self.w._big_next.click()
        self.assertTrue(big.toPlainText().endswith("later\n"))
        self.w._session_log.flush()
        disk = self.w._session_log.path.read_text(encoding="utf-8")
        self.assertTrue(disk.endswith(head + tail + "later\n"))
        self.assertEqual((head + tail).count("✅ 已复制: "), 6500)
        self.w._log_big_view.close()
        self.w._open_big_log_view()
        self.assertNotIn("▶", big.toPlainText())
        self.assertTrue(big.toPlainText().endswith("late\nlater\n"))

    def test_mixed_simulation_keeps_counts_and_original_order(self):
        lines = []
        for n in range(1, 38):
            prefix = "[模拟] 将覆盖：" if n in (25, 31, 37) else "[模拟] 将复制: "
            lines.append(prefix + f"serverconfig/file-{n}.toml")
            self.w.log(lines[-1], "SIMULATE")
        self.w._smart_log.flush()
        self.assertEqual(self.box.toPlainText(),
                         "[模拟] 将复制 34 个，覆盖 3 个  ·  最近 serverconfig/file-37.toml\n")
        self.assertIsNone(self.w._smart_log.numbers.cursor)
        self.click(0)
        self.assertEqual(self.box.toPlainText().splitlines()[1:], lines)
        self.w._open_big_log_view()
        self.assertEqual(self.w._log_big_text.toPlainText().splitlines(), lines)
        self.w._session_log.flush()
        self.assertTrue(self.w._session_log.path.read_text(encoding="utf-8").endswith(
            "\n".join(lines) + "\n"))

    def test_replace_first_and_simulation_boundaries(self):
        with mock.patch.object(i18n, "_激活", True):
            for n in range(2):
                self.w.log(i18n.trp("[模拟] 将覆盖：{0}", n), "SIMULATE")
            self.assertEqual(self.doc.blockCount(), 3)
            self.w.log(i18n.trp("[模拟] 将覆盖：{0}", 2), "SIMULATE")
            self.assertIn("Would replace 3 files", self.doc.begin().text())
            self.w.log(i18n.trp("[模拟] 将复制: {0}", "new.jar"), "SIMULATE")
            self.w.log("other operation", "SIMULATE")
            self.w.log("warning", "WARNING")
            self.w.log(i18n.trp("[模拟] 将覆盖：{0}", "last.jar"), "SIMULATE")
            self.assertIn("Would copy 1 and replace 3", self.doc.begin().text())
            self.assertTrue(self.doc.begin().text().endswith("new.jar"))
            self.assertEqual(self.box.toPlainText().splitlines()[1:], [
                "other operation", "warning", "[Dry run] Would replace: last.jar"])

    def test_exact_templates_and_level_boundaries(self):
        for level in ("INFO", "ERROR", "WARNING"):
            for n in range(3):
                self.w.log(f"✅ 已复制: {n}", level)
        for n in range(3):
            self.w.log(f"other: {n}", "SUCCESS")
        self.assertEqual(self.doc.blockCount(), 13)
        for n in range(3):
            self.w.log(f"⏭️ 目标已存在，按设置跳过: {n}", "INFO")
        with mock.patch.object(i18n, "_激活", True):
            for n in range(3):
                self.w.log(i18n.trp("[模拟] 将复制: {0}", n), "SIMULATE")
            self.assertIn("Would copy 3", self.box.toPlainText())
        self.assertIn("已跳过 3 个", self.box.toPlainText())
        self.assertEqual(self.doc.blockCount(), 15)

    def test_theme_and_new_group_after_warning(self):
        self.copies(0, 5)
        self.w.log("boundary", "WARNING")
        self.copies(5, 8)
        self.click(0)
        self.w.theme = base.LIGHT_THEME
        self.w._refresh_log_colors(base.DARK_THEME)
        self.click(0)
        self.click(2)
        self.assertEqual(self.doc.blockCount(), 7)
        self.assertEqual(self.doc.findBlockByNumber(1).userState(), 2)
        detail = self.doc.findBlockByNumber(3)
        self.assertEqual(detail.text(), "✅ 已复制: file-5.jar")
        color = detail.begin().fragment().charFormat().foreground().color()
        self.assertEqual(color, QtGui.QColor(base.LIGHT_THEME["log_success_fg"]))

    def test_clear_stops_pending_render_and_resets_page(self):
        self.copies(0, 20)
        self.click(0)
        self.copies(20, 40)
        self.w._clear_log()
        self.copies(50, 52)
        base.pump(150)
        self.assertEqual(self.doc.blockCount(), 3)
        self.assertEqual(self.w._smart_log.total, 2)
        self.assertNotIn("file-0.jar", self.box.toPlainText())

    def test_short_viewport_keeps_pager_visible_across_theme_change(self):
        self.box.setMaximumHeight(60)
        self.copies(0, 105)
        base.pump(120)
        self.click(0)
        self.w._switch_theme(base.LIGHT_THEME)
        self.assertFalse(self.w._smart_log.transition.active)
        self.assertFalse(self.box.extraSelections())
        header = QtGui.QTextCursor(self.doc.begin())
        self.assertTrue(self.box.viewport().rect().contains(self.box.cursorRect(header).center()))
        self.click(0, "next")
        self.w._switch_theme(base.DARK_THEME)
        self.assertFalse(self.box.extraSelections())
        detail = self.doc.begin().next()
        self.assertIn("file-100.jar", detail.text())
        self.assertEqual(detail.begin().fragment().charFormat().foreground().color(),
                         QtGui.QColor(base.DARK_THEME["log_success_fg"]))

    def test_open_at_bottom_reveals_details_and_keeps_warning_locatable(self):
        self.w.resize(self.w.width(), 1080)
        for n in range(30):
            self.w.log(str(n))
        self.w.log("early-warning", "WARNING")
        self.copies(0, 30)
        base.pump(120)
        self.click(31)
        third = QtGui.QTextCursor(self.doc.findBlockByNumber(34))
        self.assertLess(self.box.cursorRect(third).top(), self.box.viewport().height())
        self.assertEqual(self.doc.findBlockByNumber(30).userState(), 2)
        self.w.log("late-error", "ERROR")
        self.assertGreater(self.w._log_unread, 0)
        self.click(31)
        self.assertEqual(self.doc.findBlockByNumber(32).userState(), 3)
        with (
            mock.patch.object(self.w, "_find_entry_in", return_value=(0, 0)),
            mock.patch.object(self.w, "_goto_list_line") as locate,
        ):
            self.w._locate_from_log_line(self.doc.findBlockByNumber(30))
            self.w._locate_from_log_line(self.doc.findBlockByNumber(31))
            self.w._locate_from_log_line(self.doc.findBlockByNumber(32))
            self.assertEqual(locate.call_count, 2)

    def test_trim_inside_folded_run_preserves_row_alignment(self):
        for n in range(1023):
            self.w.log(str(n))
        self.copies(0, 4)
        for n in range(5000):
            self.w.log(f"row {n}")
        self.assertEqual(self.doc.begin().text(), "row 0")
        self.assertEqual(self.doc.blockCount(), len(self.w._smart_log.rows) + 1)
        self.assertEqual(self.w._smart_log.total, 5000)
        self.copies(0, 3)
        self.assertIn("已复制 3 个", self.doc.lastBlock().previous().text())

    def test_progress_sweep_changes_brightness_independently_of_accent(self):
        progress = self.w._log_progress
        label = progress.label
        with mock.patch("ui.qt_main.smart_log.fx.anim_scale", return_value=1.0):
            progress.begin(100, 0, True)
            base.pump(60)
            progress._refresh()
            label.sweep.setCurrentTime(0)
            dim = label.grab().toImage()
            label.sweep.setCurrentTime(700)
            bright = label.grab().toImage()
            self.assertNotEqual(dim, bright)
            with mock.patch.dict(self.w.theme, card_sel_bar="#ff00ff"):
                self.assertEqual(label.grab().toImage(), bright)
            progress.finish()

    def test_progress_sweep_tracks_task_visibility_and_effects(self):
        progress = self.w._log_progress
        label = progress.label
        running = QtCore.QAbstractAnimation.Running
        stopped = QtCore.QAbstractAnimation.Stopped
        with mock.patch("ui.qt_main.smart_log.fx.anim_scale", return_value=1.0) as scale:
            progress.begin(100, 0, False)
            base.pump(60)
            self.assertEqual(label.sweep.state(), running)
            label.sweep.setCurrentTime(700)
            progress.report(42, "example.jar", 0)
            progress._refresh()
            self.assertEqual(label.sweep.currentValue(), 0.5)
            self.assertIn("42%", label.text())
            label.sweep.setCurrentTime(1400)
            self.assertEqual(label.sweep.state(), running)
            self.assertEqual(label.sweep.currentValue(), 0.0)
            progress.hide()
            progress._refresh()
            self.assertEqual(label.sweep.state(), stopped)
            progress.show()
            progress._refresh()
            self.assertEqual(label.sweep.state(), running)
            scale.return_value = 0
            progress._refresh()
            self.assertEqual(label.sweep.state(), stopped)
            self.assertIn("example.jar", label.toolTip())
            scale.return_value = 0.6
            progress._refresh()
            self.assertEqual(label.sweep.state(), running)
            progress.finish()
            self.assertEqual(label.sweep.state(), stopped)
            self.assertEqual(label.text(), "")

    def test_progress_speed_stale_sample_and_simulation(self):
        progress = self.w._log_progress
        with mock.patch("ui.qt_main.smart_log.time.monotonic", return_value=0) as clock:
            progress.begin(4, 4 * 1048576, False)
            clock.return_value = 0.5
            progress.report(1, "a.jar", 1048576)
            progress._refresh()
            self.assertIn("2.0 MiB/s", progress.label.toolTip())
            self.assertIn("剩约", progress.label.toolTip())
            self.assertEqual(progress.bar.fraction(), 0.25)
            clock.return_value = 4
            progress._refresh()
            self.assertNotIn("MiB/s", progress.label.toolTip())
            progress.begin(2, 0, True)
            clock.return_value = 5
            progress.report(1, "b.jar", 1048576)
            progress._refresh()
            self.assertEqual(progress.bar.fraction(), 0.5)
            self.assertNotIn("MiB/s", progress.label.toolTip())
            self.assertIn("模拟运行", progress.label.toolTip())
            progress.finish()
            self.assertTrue(progress.isHidden())
            self.assertFalse(progress.timer.isActive())


if __name__ == "__main__":
    unittest.main()
