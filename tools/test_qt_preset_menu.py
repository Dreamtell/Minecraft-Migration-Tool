# -*- coding: utf-8 -*-
"""Qt 版「＋ 常用目录」弹窗（ui/qt_main/preset_menu.py）。

覆盖（对应用户要求的那几条）：
  · 四个分组 + 未分组兜底（直接读 core.extra_presets.preset_groups 验证）；
  · norm_entry 一致性：清单里已有大小写 / 斜杠不同的写法时，行徽章显示已在，
    点它不会再加一行；
  · 点一行：on_add 被调用、弹窗仍在、徽章当场出现；
  · 再点按钮：关闭；关闭后 0.35s 内的同一次点击不重开；
  · Esc 关闭；点外面关闭；
  · 卡片高度不超过按钮所在屏幕的可用高度，超出的内容可滚动。

离屏跑（QT_QPA_PLATFORM=offscreen），配置指到临时目录，不碰真实配置和迁移档案。
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_tmp = tempfile.TemporaryDirectory(prefix="mctool-qt-preset-menu-")
CFG = Path(_tmp.name) / "config.json"
CFG.write_text('{"language":"zh","theme":"dark","net_float_on":false}', encoding="utf-8")
os.environ["MCTOOL_CONFIG"] = str(CFG)
os.environ["MCTOOL_LANG"] = "zh"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

from _testcfg import use_config as _use_config   # noqa: E402
from _testcfg import install_qt_autorelease  # noqa: E402
install_qt_autorelease()

_CFG_PATH = os.environ["MCTOOL_CONFIG"]


def setUpModule():
    _use_config(_CFG_PATH)


from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402
from core.extra_presets import EXTRA_PRESETS  # noqa: E402
from utils import config as _cfg  # noqa: E402

_cfg.CONFIG_FILE = CFG
APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def pump(ms):
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        APP.processEvents(QtCore.QEventLoop.AllEvents, 5)
        time.sleep(0.002)


def click(widget, x=4, y=4):
    """在控件里点一下（左键按下 + 松开；行是按 mouseReleaseEvent 判定的）。"""
    pos = QtCore.QPointF(x, y)
    gpos = QtCore.QPointF(widget.mapToGlobal(QtCore.QPoint(int(x), int(y))))
    for kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease):
        ev = QtGui.QMouseEvent(kind, pos, gpos, QtCore.Qt.LeftButton,
                               QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
        QtWidgets.QApplication.sendEvent(widget, ev)


class GroupTests(unittest.TestCase):
    """分组表本身（不建窗口）。"""

    def test_四个分组且每个预设恰好一次(self):
        from core.extra_presets import EXTRA_PRESETS, preset_groups
        groups = preset_groups([])
        self.assertEqual([t for t, _r in groups],
                         ["画面与资源", "地图与投影", "模组与脚本", "其它"])
        flat = [r[0] for _t, rows in groups for r in rows]
        self.assertEqual(len(flat), len(EXTRA_PRESETS))
        self.assertEqual(len(set(flat)), len(flat))
        self.assertEqual(set(flat), {r for _k, r, _d in EXTRA_PRESETS})

    def test_没进分组表的新预设落到未分组(self):
        import core.extra_presets as ep
        old = ep.EXTRA_PRESETS
        try:
            ep.EXTRA_PRESETS = old + (("zzz_new", "zzz_new/", "新目录"),)
            groups = dict(ep.preset_groups([]))
            self.assertIn("未分组", groups)
            self.assertEqual([r[0] for r in groups["未分组"]], ["zzz_new/"])
        finally:
            ep.EXTRA_PRESETS = old

    def test_norm_entry忽略大小写反斜杠和末尾斜杠(self):
        from core.extra_presets import norm_entry
        self.assertEqual(norm_entry("  ShaderPacks\\  "), "shaderpacks")
        self.assertEqual(norm_entry("Options.txt"), norm_entry("options.txt"))
        # 不是前缀匹配：Options.txt 不该被当成 optionsof.txt
        self.assertNotEqual(norm_entry("Options.txt"), norm_entry("optionsof.txt"))


class _WinBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui.qt_main.window import QtMainWindow
        cls.W = QtMainWindow

    def setUp(self):
        self.pack = tempfile.TemporaryDirectory(prefix="mctool-pack-")
        self.addCleanup(self.pack.cleanup)
        self.src = Path(self.pack.name) / "src"
        self.src.mkdir()
        self.w = self.W()
        self.w.show()
        pump(30)
        self.addCleanup(self._teardown)

    def _teardown(self):
        try:
            m = getattr(self.w, "_preset_menu", None)
            if m is not None:
                m.close()
        except Exception:
            pass
        self.w._migration_running = False
        self.w.hide()
        try:
            self.w._close_session_log()
        except Exception:
            pass
        self.w.deleteLater()
        pump(20)

    def set_source(self, path):
        self.w.source_edit.setText(str(path))
        self.assertEqual(self.w.source_path, str(path))

    def open_menu(self):
        self.w._open_extra_preset_menu()
        pump(40)
        menu = self.w._preset_menu
        self.assertIsNotNone(menu)
        return menu

    def lines(self):
        return [x for x in self.w.extra_text.toPlainText().splitlines() if x.strip()]


class CardTests(_WinBase):
    """卡片长什么样：标题 / 分组 / 14 行 / 徽章。"""

    def test_标题分组和行数(self):
        menu = self.open_menu()
        self.assertTrue(menu.alive())
        self.assertEqual(menu.title_label.text(), "＋ 常用目录")
        self.assertIn("其它文件", menu.hint_label.text())
        self.assertEqual([t for t, _e in menu.groups],
                         ["画面与资源", "地图与投影", "模组与脚本", "其它"])
        self.assertEqual(len(menu.rows), 14)
        self.assertEqual({r.entry for r in menu.rows},
                         {r for _k, r, _d in EXTRA_PRESETS})

    def test_每行都有图标或文字兜底(self):
        menu = self.open_menu()
        # 深色主题下图标由 PIL 现画；至少不能抛、行里要么有 pixmap 要么退回符号绘制
        for row in menu.rows:
            self.assertTrue(row._pix is None or not row._pix.isNull())

    def test_跟随主题(self):
        menu = self.open_menu()
        dark_card = menu.card.name().lower()
        self.assertEqual(dark_card, str(self.w.theme["entry_bg"]).lower())
        menu.close()
        self.w._toggle_theme()
        pump(250)
        # 关闭后 0.35s 内产品拒绝重开（just_closed(0.35)，重开拿到的是旧菜单）。
        # 以前只是「toggle + pump(250) 碰巧跑够了 0.35s」，窗口泄漏修掉后就不够了。
        deadline = time.perf_counter() + 1.5
        while menu.just_closed() and time.perf_counter() < deadline:
            pump(20)
        self.assertFalse(menu.just_closed(), "弹窗关闭后仍未放行重开")
        menu2 = self.open_menu()
        self.assertNotEqual(menu2.card.name().lower(), dark_card)


class BadgeTests(_WinBase):
    """「已在清单」徽章：判断口径必须和真正添加时一致（都走 norm_entry）。"""

    def test_清单里的写法不完全一样也算已在(self):
        (self.src / "optionsof.txt").write_text("a", encoding="utf-8")
        self.set_source(self.src)
        self.w._replace_text(self.w.extra_text, "OptionsOf.TXT")
        menu = self.open_menu()
        row = next(r for r in menu.rows if r.entry == "optionsof.txt")
        self.assertTrue(row.in_list, "大小写不同的写法也应显示「✓ 已在清单」")

    def test_点已在清单的项不会再加一行(self):
        (self.src / "optionsof.txt").write_text("a", encoding="utf-8")
        self.set_source(self.src)
        self.w._replace_text(self.w.extra_text, "optionsof.txt")
        menu = self.open_menu()
        row = next(r for r in menu.rows if r.entry == "optionsof.txt")
        click(row)
        pump(20)
        self.assertEqual(self.lines(), ["optionsof.txt"], "不能出现第二行")
        self.assertTrue(row.in_list)
        self.assertTrue(menu.alive(), "点已在清单的项也不该关卡片")

    def test_Options_txt不算optionsof_txt(self):
        """norm_entry 是整串比较：清单里写 Options.txt 不会把 optionsof.txt 标成已在。"""
        self.w._replace_text(self.w.extra_text, "Options.txt")
        menu = self.open_menu()
        row = next(r for r in menu.rows if r.entry == "optionsof.txt")
        self.assertFalse(row.in_list)


class ClickTests(_WinBase):
    def test_点一行_add_被调用_弹窗不关_徽章当场出现(self):
        (self.src / "kubejs").mkdir()
        self.set_source(self.src)
        menu = self.open_menu()
        row = next(r for r in menu.rows if r.entry == "kubejs/")
        self.assertFalse(row.in_list)
        click(row)
        pump(30)
        self.assertEqual(self.lines(), ["kubejs/"])
        self.assertTrue(menu.alive(), "点一项后弹窗不能关（要能连着加）")
        self.assertTrue(row.in_list, "徽章要当场出现")
        self.assertEqual(self.w._preset_menu, menu)

    def test_可以连着加好几样(self):
        for name in ("kubejs", "screenshots", "servers.dat"):
            p = self.src / name
            if name.endswith(".dat"):
                p.write_text("x", encoding="utf-8")
            else:
                p.mkdir()
        self.set_source(self.src)
        menu = self.open_menu()
        for entry in ("kubejs/", "screenshots/", "servers.dat"):
            click(next(r for r in menu.rows if r.entry == entry))
            pump(20)
        self.assertEqual(self.lines(), ["kubejs/", "screenshots/", "servers.dat"])
        self.assertTrue(menu.alive())
        self.assertTrue(all(r.in_list for r in menu.rows
                            if r.entry in ("kubejs/", "screenshots/", "servers.dat")))

    def test_源里没有的项不加但也不关(self):
        self.set_source(self.src)                    # 空源目录
        menu = self.open_menu()
        row = next(r for r in menu.rows if r.entry == "shaderpacks/")
        click(row)
        pump(20)
        self.assertEqual(self.lines(), [])
        self.assertTrue(menu.alive())
        self.assertFalse(row.in_list)

    def test_回调本身只看条目(self):
        """PresetMenu 只管回调 + 徽章，写不写清单是调用方的事。"""
        got = []
        lines = []
        from ui.qt_main.preset_menu import PresetMenu

        def on_add(entry):
            got.append(entry)
            lines.append(entry)

        menu = PresetMenu(self.w, self.w.theme, [], on_add=on_add,
                          get_existing=lambda: list(lines))
        menu.show_at(None)
        pump(20)
        row = next(r for r in menu.rows if r.entry == "servers.dat")
        click(row)
        pump(10)
        self.assertEqual(got, ["servers.dat"])
        self.assertTrue(row.in_list)
        self.assertTrue(menu.alive())
        menu.close()


class ToggleTests(_WinBase):
    def test_再点一次按钮是收起(self):
        menu = self.open_menu()
        self.assertTrue(menu.alive())
        self.w._open_extra_preset_menu()             # 再点一下按钮
        self.assertFalse(menu.alive(), "再点一次按钮应当收起")

    def test_刚关掉的同一次点击不重开(self):
        menu = self.open_menu()
        self.w._open_extra_preset_menu()             # 按下那一下：关掉
        self.assertFalse(menu.alive())
        self.assertTrue(menu.just_closed())
        self.w._open_extra_preset_menu()             # 松手落到按钮：不该重开
        self.assertIs(self.w._preset_menu, menu, "0.35s 内不该建新卡片")
        self.assertFalse(menu.alive())

    def test_过一会儿再点就正常打开(self):
        menu = self.open_menu()
        self.w._open_extra_preset_menu()
        self.assertFalse(menu.alive())
        # 产品在关闭后 0.35s 内拒绝重开（just_closed(0.35)）：等它放行，别盲睡 0.4s
        deadline = time.perf_counter() + 1.5
        while menu.just_closed() and time.perf_counter() < deadline:
            pump(20)
        self.assertFalse(menu.just_closed(), "弹窗关闭后仍未放行重开")
        menu2 = self.open_menu()
        self.assertIsNot(menu2, menu)
        self.assertTrue(menu2.alive())

    def test_Esc_关闭(self):
        menu = self.open_menu()
        ev = QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape,
                             QtCore.Qt.NoModifier)
        QtWidgets.QApplication.sendEvent(menu, ev)
        pump(10)
        self.assertFalse(menu.alive())
        self.assertTrue(menu.just_closed())

    def test_点外面关闭(self):
        menu = self.open_menu()
        ev = QtGui.QMouseEvent(QtCore.QEvent.MouseButtonPress, QtCore.QPointF(-5, -5),
                               QtCore.QPointF(1, 1), QtCore.Qt.LeftButton,
                               QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
        QtWidgets.QApplication.sendEvent(menu, ev)
        pump(10)
        self.assertFalse(menu.alive())

    def test_切到别的程序关闭(self):
        """QEvent.WindowDeactivate 是 Qt 给"窗口失活"的事件（点别的程序就是它）。"""
        menu = self.open_menu()
        ev = QtCore.QEvent(QtCore.QEvent.WindowDeactivate)
        QtWidgets.QApplication.sendEvent(menu, ev)
        pump(10)
        self.assertFalse(menu.alive())

    def test_应用失活也关闭(self):
        """另一条链路：整个应用切到后台（Alt+Tab、任务切换），有些平台只发这个不发
        WindowDeactivate。"""
        menu = self.open_menu()
        app = QtWidgets.QApplication.instance()
        app.applicationStateChanged.emit(QtCore.Qt.ApplicationInactive)
        pump(10)
        self.assertFalse(menu.alive())

    def test_close_幂等(self):
        menu = self.open_menu()
        menu.close()
        menu.close()
        self.assertFalse(menu.alive())

    def test_上下键选中_回车加(self):
        from core.extra_presets import describe
        # ↓ 一下选中第一组第一行（shaderpacks/），回车加进清单
        (self.src / "shaderpacks").mkdir()
        self.set_source(self.src)
        menu = self.open_menu()
        QtWidgets.QApplication.sendEvent(
            menu, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Down,
                                  QtCore.Qt.NoModifier))
        self.assertIsNotNone(menu.sel_row)
        self.assertEqual(menu.sel_row.entry, "shaderpacks/")
        QtWidgets.QApplication.sendEvent(
            menu, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Return,
                                  QtCore.Qt.NoModifier))
        pump(20)
        self.assertEqual(self.lines(), ["shaderpacks/"])
        self.assertTrue(menu.sel_row.in_list)
        self.assertTrue(menu.alive())
        self.assertTrue(describe("shaderpacks/"))

        # ↑ 从第一行往上绕到最后一行
        QtWidgets.QApplication.sendEvent(
            menu, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Up,
                                  QtCore.Qt.NoModifier))
        self.assertEqual(menu.sel_row.entry, menu.rows[-1].entry)


class GeometryTests(_WinBase):
    def test_卡片默认在按钮附近且不出工作区(self):
        menu = self.open_menu()
        area = QtGui.QGuiApplication.screenAt(menu.geometry().center())
        area = (area or QtGui.QGuiApplication.primaryScreen()).availableGeometry()
        g = menu.geometry()
        self.assertGreaterEqual(g.left(), area.left())
        self.assertGreaterEqual(g.top(), area.top())
        self.assertLessEqual(g.right(), area.right())
        self.assertLessEqual(g.bottom(), area.bottom())

    def test_工作区高不够时限高并可滚(self):
        menu = self.open_menu()
        narrow = QtCore.QRect(0, 0, 1280, 400)
        with mock.patch("ui.qt_main.preset_menu._work_area_at", return_value=narrow):
            menu._place(self.w._btn_widgets.get("add_extra_preset"))
            pump(60)
        self.assertLessEqual(menu.height(), 400, "卡片高度必须落在工作区内")
        self.assertGreaterEqual(menu.height(), 160)
        bar = menu.scroll.verticalScrollBar()
        pump(30)
        self.assertGreater(bar.maximum(), 0, "被限高时内容应当可以滚动")
        # 滚到底能看到最后一组
        bar.setValue(bar.maximum())
        pump(10)
        self.assertEqual(bar.value(), bar.maximum())

    def test_工作区够高时不出现滚动条(self):
        menu = self.open_menu()
        tall = QtCore.QRect(0, 0, 1280, 2000)
        with mock.patch("ui.qt_main.preset_menu._work_area_at", return_value=tall):
            menu._place(self.w._btn_widgets.get("add_extra_preset"))
            pump(60)
        self.assertEqual(menu.scroll.verticalScrollBar().maximum(), 0)
        self.assertEqual(menu.height(), menu._natural_h)

    def test_一定是按钮所在屏而不是主屏(self):
        """切到"按钮在副屏"的坐标：卡片要跟着去副屏，不能被拽回主屏。"""
        menu = self.open_menu()
        second = QtCore.QRect(1900, 0, 1280, 900)
        with mock.patch("ui.qt_main.preset_menu._work_area_at", return_value=second) as w:
            menu._place(self.w._btn_widgets.get("add_extra_preset"))
            pump(20)
        self.assertTrue(w.called, "定位必须走按钮所在显示器的可用工作区")
        self.assertGreaterEqual(menu.geometry().left(), second.left())
        self.assertLessEqual(menu.geometry().right(), second.right())


if __name__ == "__main__":
    unittest.main(verbosity=2)
