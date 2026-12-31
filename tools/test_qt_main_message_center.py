# -*- coding: utf-8 -*-
"""Qt 消息中心(右下抽屉)的回归测试:呈现层对齐 Tk ui/message_center.py。

只测"看得见的东西":贴右下、尺寸、标题/底栏文案、空态、卡片分组与 ×N、
级别色、长文本省略、主题跟随。消息存储与 API 不变,所以这里直接往
MessageStore 里灌数据,再让抽屉重画。
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_tmp = tempfile.TemporaryDirectory(prefix="mctool-qt-msg-")
CFG = Path(_tmp.name) / "config.json"
CFG.write_text('{"language":"zh","theme":"light","net_float_on":false}', encoding="utf-8")
os.environ["MCTOOL_CONFIG"] = str(CFG)
os.environ["MCTOOL_LANG"] = "zh"
# 抽屉尺寸按「Tk 设计像素 × UI_SCALE ÷ DPR」换算。这个文件跑在离屏平台,离屏的 DPR 恒为
# 1.0,而 UI_SCALE 读的是真实系统缩放(125% 的机器上是 1.25),不钉死就会把 372 算成 465。
os.environ.setdefault("MCTOOL_UI_SCALE", "1.0")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

from _testcfg import use_config as _use_config   # noqa: E402
from _testcfg import install_qt_autorelease  # noqa: E402
install_qt_autorelease()


def setUpModule():
    _use_config(str(CFG))


from PySide6 import QtCore, QtGui, QtWidgets   # noqa: E402
from utils import config as _cfg               # noqa: E402

_cfg.CONFIG_FILE = CFG
APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

# Tk 抽屉的设计尺寸(ui/message_center.py):宽 372、离右/下边 10、最高 560。
_W = 372
_MARGIN = 10
_H_MAX = 560


def pump(ms=60):
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        APP.processEvents(QtCore.QEventLoop.AllEvents, 5)
        time.sleep(0.002)


def _find_color(image, hexcolor, tol=6):
    """图里有没有接近这个颜色的像素(卡片色条/等级图标是纯色填充)。"""
    want = QtGui.QColor(hexcolor)
    for y in range(image.height()):
        for x in range(image.width()):
            c = image.pixelColor(x, y)
            if (abs(c.red() - want.red()) <= tol
                    and abs(c.green() - want.green()) <= tol
                    and abs(c.blue() - want.blue()) <= tol):
                return True
    return False


class MessageDockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui.qt_main.window import QtMainWindow
        cls.W = QtMainWindow

    def setUp(self):
        self.w = self.W()
        self.w.resize(1000, 760)
        self.w.show()
        pump(40)
        store = getattr(self.w, "_msg_store", None)
        if store is not None:
            store.clear()

    def tearDown(self):
        dock = getattr(self.w, "_msg_dock", None)
        if dock is not None:
            dock.set_close_on_outside_click(False)
            dock.hide()
            dock.deleteLater()
        self.w.hide()
        self.w._close_session_log()
        self.w.deleteLater()
        pump(40)

    def open_dock(self):
        self.w.toggle_message_center()
        pump(50)
        return self.w._msg_dock

    def edges(self, widget):
        g = widget.geometry()
        return g.left(), g.top(), g.left() + g.width(), g.top() + g.height()

    # ---------------------------------------------------------------- 尺寸/位置
    def test_drawer_is_a_floating_card_at_bottom_right(self):
        """Tk 是贴主界面右下的抽屉,不是占满右侧一整条停靠面板。"""
        dock = self.open_dock()
        self.assertTrue(dock.isVisible())
        self.assertTrue(dock.isFloating())
        l, t, r, b = self.edges(dock)
        ml, mt, mr, mb = self.edges(self.w)
        self.assertAlmostEqual(dock.width(), _W, delta=2)
        self.assertLessEqual(dock.height(), _H_MAX)
        self.assertAlmostEqual(mr - r, _MARGIN, delta=3)
        self.assertAlmostEqual(mb - b, _MARGIN, delta=3)
        self.assertGreater(dock.height(), 160)       # 不是被压成一条

    def test_drawer_follows_the_main_window(self):
        dock = self.open_dock()
        self.w.move(self.w.x() + 40, self.w.y() + 24)
        pump(60)
        l, t, r, b = self.edges(dock)
        ml, mt, mr, mb = self.edges(self.w)
        self.assertAlmostEqual(mr - r, _MARGIN, delta=3)
        self.assertAlmostEqual(mb - b, _MARGIN, delta=3)
        self.w.resize(820, 620)
        pump(80)
        l, t, r, b = self.edges(dock)
        ml, mt, mr, mb = self.edges(self.w)
        self.assertAlmostEqual(mr - r, _MARGIN, delta=3)
        self.assertAlmostEqual(mb - b, _MARGIN, delta=3)
        self.assertAlmostEqual(dock.width(), _W, delta=2)

    # ---------------------------------------------------------------- 文案
    def test_drawer_actions(self):
        dock = self.open_dock()
        self.assertEqual(dock.title_label.text(), "消息中心")
        self.assertEqual(dock.badge_label.text(), "")
        self.assertEqual(dock.clear_btn.text(), "清空")
        self.assertEqual(dock.header_close.text(), "×")
        self.assertEqual(dock.search.placeholderText(), "搜索消息")
        self.assertTrue(dock.all_tab.isChecked())
        self.assertFalse(dock.clear_btn.isEnabled())

    def test_empty_state_matches_tk(self):
        dock = self.open_dock()
        self.assertIs(dock.stack.currentWidget(), dock.empty_page)
        self.assertEqual(dock.empty_title.text(), "还没有消息")
        self.assertEqual(dock.empty_hint.text(),
                         "操作提示会记在这里，吐司消失后也能回看")

    # ---------------------------------------------------------------- 卡片
    def test_repeats_fold_into_one_row_with_count(self):
        store = self.w._msg_store
        store.add("同一个开关打开了", "warn", key="sw")
        store.add("同一个开关关闭了", "warn", key="sw")
        store.add("普通提示", "info")
        dock = self.open_dock()
        dock.refresh()
        pump(20)
        self.assertEqual(len(dock._rows), 2)
        self.assertEqual(dock._rows[0]["n"], 2)
        self.assertIn("关闭", dock._rows[0]["text"])     # 用最后一条的文案
        self.assertEqual(dock.badge_label.text(), "2 条")
        self.assertIs(dock.stack.currentWidget(), dock.list_holder)

    def test_latest_message_is_at_the_bottom(self):
        store = self.w._msg_store
        for i in range(24):
            store.add("消息 %02d" % i, "info")
        dock = self.open_dock()
        dock.refresh()
        pump(60)
        self.assertEqual(dock._rows[0]["text"], "消息 00")
        self.assertEqual(dock._rows[-1]["text"], "消息 23")
        bar = dock.list.verticalScrollBar()
        self.assertEqual(bar.value(), bar.maximum())     # 打开就停在最新一条

    def test_unread_card_keeps_its_level_color(self):
        """未读卡片左侧色条/图标用级别色(用户报的就是"看不出级别")。"""
        store = self.w._msg_store
        store.add("出错了", "error")
        dock = self.open_dock()
        dock.refresh()
        pump(40)
        self.assertTrue(dock._rows[0]["未读"])
        img = dock.list.viewport().grab().toImage()
        self.assertTrue(_find_color(img, "#e53935"), "卡片上找不到错误色")

    def test_long_text_is_elided_instead_of_growing_forever(self):
        store = self.w._msg_store
        store.add("很长的消息 " * 300, "info")
        dock = self.open_dock()
        dock.refresh()
        pump(60)
        option = QtWidgets.QStyleOptionViewItem()
        option.rect = QtCore.QRect(0, 0, dock.list.viewport().width(), 0)
        height = dock.list.itemDelegate().sizeHint(
            option, dock.list.model().index(0, 0)).height()
        self.assertGreater(height, 30)
        self.assertLess(height, 130)                # 正文最多几行 + 标题

    def test_hover_highlights_the_card_under_the_cursor(self):
        store = self.w._msg_store
        store.add("第一条", "info")
        dock = self.open_dock()
        dock.refresh()
        pump(40)
        before = dock.list.viewport().grab().toImage()
        dock.set_hover_row(0)
        pump(20)
        after = dock.list.viewport().grab().toImage()
        self.assertEqual(dock.hover_row(), 0)
        self.assertNotEqual(before.pixelColor(8, 8), after.pixelColor(8, 8))

    # ---------------------------------------------------------------- 主题
    def test_theme_switch_repaints_with_theme_colors(self):
        dock = self.open_dock()
        light_bg = dock.card_bg()
        from ui.qt_main.window import DARK_THEME
        dock.set_theme(DARK_THEME)
        pump(20)
        self.assertNotEqual(light_bg, dock.card_bg())
        self.assertEqual(dock.card_bg(), "#262626")      # 同 Tk 深色卡底
        self.assertEqual(dock.title_label.palette().color(
            QtGui.QPalette.WindowText).name(), DARK_THEME["fg"])

    # ---------------------------------------------------------------- 关闭
    def test_close_button_hides_the_drawer(self):
        dock = self.open_dock()
        dock._slide_anim.setCurrentTime(dock._slide_anim.duration())
        dock.header_close.click()
        self.assertTrue(dock.closing)
        dock._slide_anim.setCurrentTime(dock._slide_anim.duration())
        self.assertFalse(dock.isVisible())
        self.w.toggle_message_center()
        pump(30)
        self.assertTrue(dock.isVisible())
        self.assertTrue(dock.isFloating())


    def test_drawer_moves_as_one_and_reverses_without_jumping(self):
        self.w.toggle_message_center()
        dock = self.w._msg_dock
        anim = dock._slide_anim
        anim.setCurrentTime(anim.duration() // 4)
        x = dock.panel.x()
        self.assertGreater(x, 0)
        self.assertLess(x, dock.widget().width())
        inset = dock._content.x()
        self.w.toggle_message_center()
        self.assertTrue(dock.closing)
        self.assertEqual(dock.panel.x(), x)
        anim.setCurrentTime(anim.duration() // 2)
        self.assertGreater(dock.panel.x(), x)
        self.assertEqual(dock._content.x(), inset)
        mid = dock.panel.x()
        self.w.toggle_message_center()
        self.assertEqual(dock.panel.x(), mid)
        anim.setCurrentTime(anim.duration())
        self.assertEqual(dock.panel.x(), 0)
        self.assertTrue(dock.isVisible())
        self.assertEqual(dock._content.x(), inset)
        dock._escape()
        anim.setCurrentTime(anim.duration())
        self.assertFalse(dock.isVisible())

    def test_drawer_reuses_snapshot_until_content_changes(self):
        self.w._msg_store.add("测试消息", "info")
        self.w.toggle_message_center()
        dock = self.w._msg_dock
        anim = dock._slide_anim
        cache = dock._slide_cache
        anim.setCurrentTime(anim.duration() // 3)
        dock.widget().grab()
        self.assertTrue(cache.isEnabled())
        self.assertFalse(cache.pix.isNull())
        key = cache.pix.cacheKey()
        anim.setCurrentTime(anim.duration() // 2)
        dock.widget().grab()
        self.assertEqual(cache.pix.cacheKey(), key)
        dock.search.setText("不存在")
        self.assertIsNone(cache.pix)
        dock.widget().grab()
        self.assertNotEqual(cache.pix.cacheKey(), key)
        anim.setCurrentTime(anim.duration())
        self.assertFalse(cache.isEnabled())
        self.assertIsNone(cache.pix)
        dock.dismiss()
        self.assertTrue(cache.isEnabled())
        dock.hide()
        self.assertFalse(cache.isEnabled())
        self.assertIsNone(cache.pix)

    def test_first_open_lays_out_long_history_once_and_follows_latest(self):
        from unittest.mock import patch
        from ui.qt_main import messages
        for i in range(80):
            self.w._msg_store.add(str(i) + " 很长的消息正文" * 16)
        with patch.object(messages, "_分组", wraps=messages._分组) as group:
            dock = self.open_dock()
            self.assertEqual(group.call_count, 1)
        bar = dock.list.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        self.assertEqual(bar.value(), bar.maximum())
        self.assertEqual(dock.list.verticalScrollBarPolicy(), QtCore.Qt.ScrollBarAsNeeded)
        self.assertEqual(len(dock.delegate._wrap_cache), dock.list.count())
        dock.search.setText("79 很长")
        pump(20)
        self.assertEqual(dock.list.count(), 1)
        self.assertFalse(bar.isVisible())

    def test_drawer_opens_promptly_and_limits_long_frame_jump(self):
        from unittest.mock import patch
        with patch("utils.anim.refresh_hz", return_value=144), patch("utils.fx.anim_scale", return_value=1.4):
            self.w.toggle_message_center()
            dock = self.w._msg_dock
            anim = dock._slide_anim
            for closing in (False, True):
                if closing:
                    dock.dismiss()
                width = dock.widget().width()
                anim.setCurrentTime(anim.duration() // 10)
                origin = 0 if closing else width
                self.assertLessEqual(anim.duration(), 115 if closing else 135)
                if closing:
                    self.assertLess(dock.panel.x(), width * 0.05)
                else:
                    self.assertGreater(width - dock.panel.x(), width * 0.15)
                    self.assertLess(width - dock.panel.x(), width * 0.3)
                anim.setCurrentTime(anim.duration() // 2)
                if not closing:
                    self.assertLess(dock.panel.x(), width * 0.30)
                before = dock.panel.x()
                anim._t0 -= 0.095
                anim._step()
                self.assertLess(abs(dock.panel.x() - before), width * 0.25)
                self.assertGreater(abs(dock.panel.x() - before), 0)
                anim.setCurrentTime(anim.duration() * 9 // 10)
                self.assertLess(abs(dock.panel.x() - (width - origin)), width * 0.05)
                anim.setCurrentTime(anim.duration())
            self.assertFalse(dock.isVisible())

    def test_closing_does_not_mark_incoming_messages_read(self):
        dock = self.open_dock()
        anim = dock._slide_anim
        anim.setCurrentTime(anim.duration())
        dock.dismiss()
        self.w.toast("收回期间收到的消息")
        self.assertEqual(self.w._msg_store.未读, 1)
        self.w.toggle_message_center()
        self.assertEqual(self.w._msg_store.未读, 0)
        self.assertEqual(dock._rows[-1]["text"], "收回期间收到的消息")
        self.w.hide()
        self.assertFalse(dock.isVisible())
        self.assertEqual(anim.state(), QtCore.QAbstractAnimation.Stopped)

    def test_no_effects_drawer_snaps_in_both_directions(self):
        from unittest.mock import patch
        with patch("ui.qt_main.messages.fx.anim_scale", return_value=0):
            dock = self.open_dock()
            self.assertEqual(dock.panel.x(), 0)
            dock.header_close.click()
            self.assertFalse(dock.isVisible())
            self.assertEqual(dock._slide_anim.state(), QtCore.QAbstractAnimation.Stopped)

    def test_toasts_stay_separate_through_entry_and_removal(self):
        from ui.qt_main.toast import ToastHost
        host = ToastHost(self.w)
        first = host.show("第一条", sticky=True)
        second = host.show("第二条", sticky=True)
        for _ in range(35):
            host._t_last = time.perf_counter() - .016
            host._tick()
            self.assertLess(first.geometry().bottom(), second.y())
        bottom = second.y()
        host.dismiss(second)
        host._t_last = time.perf_counter() - .05
        host._tick()
        self.assertGreater(second.opacity, 0)
        self.assertLess(first.geometry().bottom(), second.y())
        self.assertGreater(second.x(), first.x())
        for _ in range(50):
            host._t_last = time.perf_counter() - .016
            host._tick()
        self.assertEqual(host._items, [first])
        self.assertEqual(first.y(), bottom)
        self.assertFalse(host._timer.isActive())

    def test_same_frame_toast_burst_has_bounded_entry_distance(self):
        from ui.qt_main.toast import ToastHost, _SLIDE_PX
        host = ToastHost(self.w)
        for i in range(30):
            host.show(str(i), sticky=True)
        self.assertEqual(len(host._items), host.max_items)
        self.assertEqual(host._items[-1].text, "29")
        for card in host._items:
            self.assertEqual(card.y_f - card.target_y, _SLIDE_PX)
        host.clear()

    def test_whole_toast_click_keeps_archive_and_other_cards(self):
        from PySide6.QtTest import QTest
        self.w.toast("普通", "info")
        self.w.toast("警告", "err")
        host = self.w._toast_host
        a, b = host._items[-2:]
        QTest.mouseClick(b, QtCore.Qt.RightButton)
        self.assertEqual(host.count(), 2)
        QTest.mouseClick(b, QtCore.Qt.LeftButton)
        self.assertTrue(b.leaving)
        self.assertFalse(a.leaving)
        self.assertEqual(host.count(), 1)
        self.assertEqual(self.w._msg_store.全部()[-1]["level"], "error")
        self.assertEqual(len(self.open_dock()._rows), 2)

    def test_no_effects_keeps_timeout_and_sticky_dismissal(self):
        from PySide6.QtTest import QTest
        from unittest.mock import patch
        with patch("ui.qt_main.toast.fx.anim_scale", return_value=0):
            self.w.toast("短提示", ms=40)
            self.w.toast("错误", "error")
            host = self.w._toast_host
            host._items[0].hover = False
            pump(180)
            self.assertEqual(host.count(), 1)
            self.assertTrue(host._items[0].sticky)
            QTest.mouseClick(host._items[0], QtCore.Qt.LeftButton)
            self.assertEqual(host.count(), 0)

    def test_search_issues_and_clear_confirmation(self):
        for level in ("info", "warning", "err", "ok"):
            self.w.toast("Fabric " + level, level)
        dock = self.open_dock()
        dock.issues_tab.click()
        self.assertEqual([r["level"] for r in dock._rows], ["warn", "error"])
        dock.search.setText("FABRIC err")
        self.assertEqual(len(dock._rows), 1)
        dock.clear_btn.click()
        self.assertEqual(len(self.w._msg_store.全部()), 4)
        dock.search.setText("no match")
        self.assertFalse(dock._confirm_timer.isActive())
        self.assertIs(dock.stack.currentWidget(), dock.empty_page)
        dock.clear_btn.click()
        dock.clear_btn.click()
        self.assertFalse(self.w._msg_store.全部())
        self.assertTrue(dock.all_tab.isChecked())
        self.assertFalse(dock.search.text())

    def test_long_message_expands_and_copies_original(self):
        from unittest.mock import patch
        from PySide6.QtTest import QTest
        text = "长路径\n" + "test/mod.jar " * 55 + "末尾"
        self.w._msg_store.add(text)
        dock = self.open_dock()
        item = dock.list.item(0)
        rect = dock.list.visualItemRect(item)
        QTest.mouseClick(dock.list.viewport(), QtCore.Qt.LeftButton, pos=rect.center())
        pump(30)
        self.assertGreater(dock.list.visualItemRect(item).height(), rect.height())
        with patch.object(QtWidgets.QApplication, "clipboard") as clip:
            dock._copy_at(QtCore.QPoint(15, 15))
            clip.return_value.setText.assert_called_once_with(text)
        dock._toggle_body(item)
        self.assertEqual(dock.list.visualItemRect(item).height(), rect.height())

    def test_same_timestamp_at_capacity_preserves_visible_message(self):
        store = self.w._msg_store
        for i in range(store.上限):
            store.add(str(i))
            store.items[-1]["t"] = 123.0
        dock = self.open_dock()
        dock.list.verticalScrollBar().setValue(260)
        def top():
            index = dock.list.indexAt(QtCore.QPoint(5, 1))
            return dock._rows[index.row()]["text"], dock.list.visualRect(index).top()
        before = top()
        self.w.toast("新消息")
        pump(50)
        self.assertEqual(top(), before)

    def test_new_messages_preserve_reading_position_and_grouped_badge(self):
        self.w.config["toast_on"] = False
        self.w.toast("重复")
        self.w.toast("重复")
        self.assertTrue(self.w.msg_bell.text().endswith("1"))
        for i in range(30):
            self.w.toast(str(i))
        dock = self.open_dock()
        self.assertEqual(self.w._msg_store.未读, 0)
        bar = dock.list.verticalScrollBar()
        bar.setValue(95)
        self.w.toast("新消息")
        pump(50)
        self.assertEqual(bar.value(), 95)
        self.assertEqual(self.w._msg_store.未读, 0)
        bar.setValue(bar.maximum())
        self.w.toast("更新")
        pump(40)
        self.assertEqual(bar.value(), bar.maximum())


if __name__ == "__main__":
    unittest.main()
