"""Qt 主界面自绘控件的回归测试:SwitchRow / MainTabs / BottomBar,以及和 Tk 对齐的文案与顺序。

数值来自 Tk 的 utils/helpers.SwitchRow、ui/rounded_tabs.RoundedTabs、ui/mw_pages 底栏(逐项对过源码)。
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_tmp = tempfile.TemporaryDirectory(prefix="mctool-qt-widgets2-")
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
from utils import config as _cfg  # noqa: E402
from utils.theme import DARK_THEME, LIGHT_THEME  # noqa: E402

_cfg.CONFIG_FILE = CFG
APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def pump(ms):
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        APP.processEvents(QtCore.QEventLoop.AllEvents, 5)
        time.sleep(0.002)


def grab(widget, dpr=1.0):
    img = QtGui.QImage(int(widget.width() * dpr), int(widget.height() * dpr),
                       QtGui.QImage.Format_RGB32)
    img.setDevicePixelRatio(dpr)
    img.fill(QtGui.QColor("#000000"))
    widget.render(img)
    return img


def px(img, x, y):
    return "#%06x" % (img.pixel(x, y) & 0xffffff)


# ====================================================================
# SwitchRow
# ====================================================================
class SwitchRowTests(unittest.TestCase):
    def make(self, **kw):
        from ui.qt_main.switch_row import SwitchRow
        w = SwitchRow(DARK_THEME, kw.pop("title", "标题"), kw.pop("desc", ""), **kw)
        w.resize(w.sizeHint().width() if kw.get("compact") else 400, w._h)
        w.show()
        pump(20)
        self.addCleanup(w.deleteLater)
        return w

    def test_sizes_follow_tk(self):
        card = self.make(desc="说明")
        self.assertEqual((card._sw, card._sh, card._knob, card._h), (44, 22, 16, 46))
        self.assertEqual((card._pad_l, card._gap), (12, 12))
        small = self.make(compact=True)
        self.assertEqual((small._sw, small._sh, small._knob, small._h), (36, 18, 14, 26))
        self.assertEqual((small._pad_l, small._gap), (0, 8))

    def test_compact_width_fits_text(self):
        a = self.make(title="短", compact=True)
        b = self.make(title="一个比较长的开关标题", compact=True)
        self.assertGreater(b.width(), a.width())

    def test_toggle_emits_and_moves_knob(self):
        w = self.make(compact=True)
        seen = []
        w.toggled.connect(seen.append)
        self.assertFalse(w.isChecked())
        w.toggle()
        pump(250)
        self.assertEqual(seen, [True])
        self.assertTrue(w.isChecked())
        self.assertAlmostEqual(w._t, 1.0, places=2)
        w.toggle()
        pump(250)
        self.assertEqual(seen, [True, False])
        self.assertAlmostEqual(w._t, 0.0, places=2)

    def test_set_checked_emits_like_qcheckbox_and_jumps(self):
        """主窗口里很多路径(载入配置、锁定/解锁)靠这个信号同步状态,所以保持 QCheckBox 语义。"""
        w = self.make(compact=True)
        seen = []
        w.toggled.connect(seen.append)
        w.setChecked(True)
        self.assertEqual(seen, [True])
        self.assertEqual(w._t, 1.0)                       # 程序设值不带动画
        w.setChecked(True)
        self.assertEqual(seen, [True])                    # 值没变不重复发
        w.blockSignals(True)
        w.setChecked(False)
        w.blockSignals(False)
        self.assertEqual(seen, [True])

    def test_disabled_ignores_clicks(self):
        w = self.make(compact=True)
        w.setEnabled(False)
        seen = []
        w.toggled.connect(seen.append)
        w.toggle()
        QtCore.QMetaObject.invokeMethod(w, "update")
        self.assertEqual(seen, [])
        self.assertFalse(w.isChecked())
        self.assertEqual(w.cursor().shape(), QtCore.Qt.ArrowCursor)

    def test_click_inside_toggles_click_outside_does_not(self):
        w = self.make(compact=True)
        seen = []
        w.toggled.connect(seen.append)
        QtTest = __import__("PySide6.QtTest", fromlist=["QTest"]).QTest
        # 控件外按下:不切换
        QtTest.mouseClick(w, QtCore.Qt.LeftButton, pos=QtCore.QPoint(w.width() + 8, 5))
        self.assertEqual(seen, [])
        # 里面按下、拖到外面松手:不切换(标准按钮语义,靠 rect().contains 守卫)
        QtTest.mousePress(w, QtCore.Qt.LeftButton, pos=QtCore.QPoint(10, 10))
        QtTest.mouseRelease(w, QtCore.Qt.LeftButton, pos=QtCore.QPoint(w.width() + 8, 5))
        self.assertEqual(seen, [])
        # 按下和松手都在里面:切换
        QtTest.mouseClick(w, QtCore.Qt.LeftButton, pos=QtCore.QPoint(10, 10))
        self.assertEqual(seen, [True])

    def test_pixels_track_and_knob_match_tk(self):
        """开着:轨道是强调色 switch_on #4da3f0,圆钮白色在右;关着:轨道 muted_fg,圆钮在左。"""
        w = self.make(compact=True, accent="switch_on")
        off = grab(w)
        self.assertEqual(px(off, 18, 13), DARK_THEME["muted_fg"])            # 轨道中央(圆钮在左,避开)
        w.setChecked(True)
        on = grab(w)
        self.assertEqual(px(on, 8, 13), DARK_THEME["switch_on"])             # 轨道左半(圆钮已到右)
        self.assertEqual(px(on, 36 - 3 - 7, 13), "#ffffff")                  # 圆钮中心

    def test_keep_state_when_disabled(self):
        a = self.make(compact=True, accent="switch_on", keep_state_when_disabled=True)
        a.setChecked(True)
        a.setEnabled(False)
        self.assertEqual(px(grab(a), 8, 13), DARK_THEME["switch_on"])        # 禁用后颜色不变
        b = self.make(compact=True, accent="switch_on")
        b.setChecked(True)
        b.setEnabled(False)
        self.assertNotEqual(px(grab(b), 8, 13), DARK_THEME["switch_on"])     # 普通开关灰掉

    def test_card_warn_text_when_on(self):
        w = self.make(title="主界面编辑", desc="直接改动清单文字 · 谨慎使用", warn_desc="⚠ 已开启")
        self.assertEqual(w.description(), "直接改动清单文字 · 谨慎使用")
        # 关着是说明色,开着(t>0.5)换成警示红:取说明那块的像素颜色比
        def desc_colors(sw):
            img = grab(sw)
            seen = set()
            for x in range(190, 330):
                for y in range(14, 32):
                    seen.add(px(img, x, y))
            return seen
        self.assertNotIn("#ff6b6b", desc_colors(w))
        w.setChecked(True)
        self.assertIn("#ff6b6b", desc_colors(w))                              # 深色主题的警示色

    def test_switch_animation_ignores_fx_level(self):
        """开关滑动已从「特效强度」里摘出来：档位关闭时照样播动画。"""
        from utils import fx
        old = fx.current()
        try:
            fx.set_level("off")
            import ui.qt_main.switch_row as sr
            self.assertEqual(sr._anim_scale(), 1.0)       # 不再读 fx.anim_scale()
            w = self.make(compact=True)
            w.toggle()
            self.assertGreater(w._anim.duration(), 0)     # 时长没有被压成 0
            self.assertEqual(w._anim.state(), QtCore.QAbstractAnimation.Running)
        finally:
            fx.set_level(old)

    def test_theme_switch_repaints(self):
        w = self.make(compact=True, accent="switch_on")
        w.setChecked(True)
        before = px(grab(w), 8, 13)
        w.set_theme(dict(DARK_THEME, switch_on="#ff0000"))
        self.assertNotEqual(px(grab(w), 8, 13), before)


# ====================================================================
# MainTabs
# ====================================================================
class MainTabsTests(unittest.TestCase):
    def make(self, labels=("🧩 模组清单 3", "⚙️ config 清单", "📦 其它文件 12")):
        from ui.qt_main.main_tabs import MainTabs
        t = MainTabs(DARK_THEME)
        for i, lb in enumerate(labels):
            page = QtWidgets.QLabel("page%d" % i)
            t.addTab(page, lb)
        t.resize(900, 300)
        t.show()
        pump(30)
        self.addCleanup(t.deleteLater)
        return t

    def test_geometry_constants_for_main_tabs(self):
        from ui.qt_main import main_tabs as m
        self.assertEqual((m.BAR_H, m.PILL_H, m.PILL_Y, m.PAD_X, m.GAP, m.RADIUS),
                         (44, 34, 5, 22, 4, 12))
        self.assertEqual((m.SLIDE_MS, m.PAGE_MS, m.LEFT, m.LONG_PRESS_S), (170, 150, 6, 1.0))

    # ---- 尾部药丸:放不下时按 priority 省 / 压缩,绝不越界 ----
    PACK, RESTORE, APPLY = "⚠ 更新提醒", "↩ 还原清单", "🔁 应用上次记录"

    def _add_three(self, t):
        # 通用长按入口使用三档优先级。主窗两颗单击按钮同级，另有窄窗测试。
        t.add_tail("pack", "warn", self.PACK, lambda: None, priority=2)
        t.add_tail("restore", "apply", self.RESTORE, lambda: None, priority=1)
        t.add_tail("apply", "apply", self.APPLY, lambda: None, priority=9)
        pump(30)

    def _pill_w(self, t, txt):
        from ui.qt_main import main_tabs as m
        return QtGui.QFontMetrics(t.bar.font_()).horizontalAdvance(txt) + m.PAD_X * 2

    def _fit_width(self, t, avail):
        """挑一个让「药丸区可用宽度」恰好是 avail 的控件宽度。

        标签占掉的那段是固定的:拿当前宽度反推,不写死像素(换台机器字体不同,
        写死就成了假绿)。
        """
        return int((t.bar.width() - t.bar.tail_available()) + avail)

    def _keys(self, t):
        return [x["handle"].key for x in t._tails]

    def test_narrow_bar_drops_pills_by_priority_instead_of_clipping_the_main_one(self):
        """尾部药丸放不下时，按 priority 先省掉次要的那几颗，别把主入口裁掉。

        以前是三颗一起往右排、超出控件宽度的部分直接被裁——被裁的正是最右边的
        「应用上次记录 / 还原到应用前」，文字看不见、点也点不到（实测只剩 20% 宽）。
        """
        from ui.qt_main import main_tabs as m
        t = self.make()
        self._add_three(t)
        three = (self._pill_w(t, self.PACK) + self._pill_w(t, self.RESTORE)
                 + self._pill_w(t, self.APPLY) + m.GAP * 2)
        two = self._pill_w(t, self.PACK) + self._pill_w(t, self.APPLY) + m.GAP

        t.resize(self._fit_width(t, three + 2), 300)
        pump(30)
        self.assertEqual(self._keys(t), ["pack", "restore", "apply"])      # 放得下：三颗都在

        t.resize(self._fit_width(t, two + 2), 300)
        pump(30)
        self.assertEqual(self._keys(t), ["pack", "apply"])                 # 先省 restore
        _, tails = t.bar.layout_items()
        self.assertLessEqual(tails[-1][0] + tails[-1][1], t.bar.width() + 0.5)  # 主入口没被裁
        self.assertAlmostEqual(tails[-1][1], self._pill_w(t, self.APPLY), places=0)  # 也没被压缩

        t.resize(self._fit_width(t, self._pill_w(t, self.APPLY) + 2), 300)
        pump(30)
        self.assertEqual(self._keys(t), ["apply"])                         # 再省 pack,只剩主入口
        _, tails = t.bar.layout_items()
        x, w = tails[0]
        self.assertAlmostEqual(w, self._pill_w(t, self.APPLY), places=0)
        self.assertLessEqual(x + w, t.bar.width() + 0.5)
        self.assertEqual(t.bar._hit_tail(int(x + w / 2)), 0)               # 点得到

    def test_large_tab_counters_never_cover_click_actions(self):
        t = self.make(labels=("🧩 Mods 800", "⚙️ Config 800", "📦 Other files 800"))
        t.add_tail("pack", "warn", self.PACK, None, priority=9, hold=False)
        t.add_tail("apply", "apply", self.APPLY, None, priority=9, hold=False)
        t.setCurrentIndex(2, animate=False)
        for width in (850, 440, 318, 720):
            t.resize(width, 300)
            pump(20)
            tabs, tails = t.bar.layout_items()
            self.assertEqual(len(tails), 2)
            self.assertLessEqual(sum(tabs[-1]) + 4, tails[0][0])
            self.assertAlmostEqual(t.bar._sel_x, tabs[2][0])
            self.assertAlmostEqual(t.bar._sel_w, tabs[2][1])
            for idx, (x, w) in enumerate(tails):
                self.assertGreaterEqual(w, 40)
                self.assertEqual(t.bar._hit(x + w / 2), -1)
                self.assertEqual(t.bar._hit_tail(x + w / 2, 22), idx)
                self.assertEqual(t.bar._hit_tail(x + 1, 6), -1)

    def test_only_one_pill_left_still_never_overflows(self):
        """只剩一颗也不能画出控件外:按可用宽度压窄,压到下限 40 就贴着右端收。

        旧写法只把起点往左夹、宽度不动 —— 于是那颗药丸的一半跑到窗口外面,
        看得见的那点文字也点不中。
        """
        t = self.make()
        t.add_tail("apply", "apply", self.APPLY, lambda: None, priority=9)
        pump(30)
        nat = self._pill_w(t, self.APPLY)

        t.resize(self._fit_width(t, int(nat / 2)), 300)          # 只有半颗的宽度
        pump(30)
        self.assertEqual(self._keys(t), ["apply"])
        _, tails = t.bar.layout_items()
        x, w = tails[0]
        self.assertLess(w, nat)                                  # 真的压了
        self.assertLessEqual(x + w, t.bar.width() + 0.5)
        self.assertGreaterEqual(w, 39.5)

        t.resize(self._fit_width(t, 12), 300)                    # 比下限还窄:取 40,靠右端收
        pump(30)
        _, tails = t.bar.layout_items()
        x, w = tails[0]
        self.assertAlmostEqual(w, 40.0)
        self.assertGreaterEqual(x, 0.0)
        self.assertLessEqual(x + w, t.bar.width() + 0.5)

    def test_wide_window_shows_all_three_uncut(self):
        """宽窗:三颗完整显示,位置和以前一样(右端贴 width-6,不压缩、不省略)。"""
        from ui.qt_main import main_tabs as m
        t = self.make()
        self._add_three(t)
        three = (self._pill_w(t, self.PACK) + self._pill_w(t, self.RESTORE)
                 + self._pill_w(t, self.APPLY) + m.GAP * 2)
        t.resize(self._fit_width(t, three + 200), 300)
        pump(30)
        self.assertEqual(self._keys(t), ["pack", "restore", "apply"])
        _, tails = t.bar.layout_items()
        fm = QtGui.QFontMetrics(t.bar.font_())
        total = sum(w for _x, w in tails) + m.GAP * 2
        self.assertAlmostEqual(tails[0][0], t.bar.width() - 6 - total, places=0)   # 整排贴右端
        for (x, w), txt in zip(tails, (self.PACK, self.RESTORE, self.APPLY)):
            self.assertAlmostEqual(w, self._pill_w(t, txt), places=0)              # 没压缩
            # 没压缩 → elidedText 原样返回 → 画出来和改之前逐像素一致
            self.assertEqual(fm.elidedText(txt, QtCore.Qt.ElideRight, int(w - 12)), txt)

    def test_count_change_recomputes_pills_without_resizing(self):
        """清单条数一变标签就变宽,药丸可用宽度骤降:不用等用户再动一下窗口就该重算。

        以前 setTabText 只重排标签,药丸还停在旧集合上(858 宽的窗口里主入口只剩 1.4% 可见)。
        """
        t = self.make(labels=("🧩 模组清单", "⚙️ config 清单", "📦 其它文件"))
        self._add_three(t)
        three = (self._pill_w(t, self.PACK) + self._pill_w(t, self.RESTORE)
                 + self._pill_w(t, self.APPLY) + 8)
        delta = QtGui.QFontMetrics(t.bar.font_()).horizontalAdvance(" 456")
        self.assertLess(delta, 60)                     # 下面按 avail 反推,字体变了也成立
        # 刚好放得下三颗;把标签加宽 delta 后则只放得下两颗
        t.resize(self._fit_width(t, three + delta / 2), 300)
        pump(30)
        self.assertEqual(self._keys(t), ["pack", "restore", "apply"])

        t.setTabText(0, "🧩 模组清单 456")              # 只改文字,不 resize
        pump(20)
        self.assertEqual(self._keys(t), ["pack", "apply"])
        _, tails = t.bar.layout_items()
        self.assertLessEqual(tails[-1][0] + tails[-1][1], t.bar.width() + 0.5)

        t.setTabText(0, "🧩 模组清单")                  # 条列清空:集合跟着回来
        pump(20)
        self.assertEqual(self._keys(t), ["pack", "restore", "apply"])

    def test_resize_wide_narrow_wide_round_trip(self):
        """从宽拉到窄再拉回来:集合正确增减,窄时被省掉的那颗回来状态正常。"""
        t = self.make(labels=("🧩 模组清单 456", "⚙️ config 清单 12", "📦 其它文件 3"))
        self._add_three(t)
        three = (self._pill_w(t, self.PACK) + self._pill_w(t, self.RESTORE)
                 + self._pill_w(t, self.APPLY) + 8)
        wide = self._fit_width(t, three + 200)
        t.resize(wide, 300)
        pump(30)
        self.assertEqual(self._keys(t), ["pack", "restore", "apply"])
        t.bar._tail_hover = 1                       # 悬停在 restore 上
        t.resize(200, 300)                          # 极窄:只剩主入口
        pump(30)
        self.assertEqual(self._keys(t), ["apply"])
        self.assertEqual(t.bar._tail_hover, -1)      # 下标指着别人了,要清掉
        t.resize(wide, 300)
        pump(30)
        self.assertEqual(self._keys(t), ["pack", "restore", "apply"])
        self.assertIs(t._tails[1]["handle"], t._handles[1])
        self.assertAlmostEqual(t.bar.layout_items()[1][-1][1], self._pill_w(t, self.APPLY),
                               places=0)            # 回来时是自然宽,没留着压缩过的尺寸

    # 长按阈值是产品写死的 1.0s；在用例里 patch 到 0.15s 免得每个用例干等一秒，
    # press_progress()/_tick_press 都在调用时读这个全局，所以触发与进度一起缩。
    @mock.patch("ui.qt_main.main_tabs.LONG_PRESS_S", 0.15)
    def test_long_press_still_fires_when_pill_is_compressed(self):
        """压缩过的药丸照样点得中、按满阈值照样触发。"""
        t = self.make()
        fired = []
        t.add_tail("apply", "apply", self.APPLY, lambda: fired.append(1), priority=9)
        pump(30)
        t.resize(self._fit_width(t, 80), 300)
        pump(30)
        _, tails = t.bar.layout_items()
        x, w = tails[0]
        self.assertLess(w, self._pill_w(t, self.APPLY))          # 确实是压缩状态
        pos = QtCore.QPoint(int(x + w / 2), 20)
        self.assertEqual(t.bar._hit_tail(pos.x()), 0)
        QtTest = __import__("PySide6.QtTest", fromlist=["QTest"]).QTest
        QtTest.mousePress(t.bar, QtCore.Qt.LeftButton, pos=pos)
        while t.bar.press_progress() < 0.3:   # 按进度取消；固定 pump 在 0.15s 阈值下只剩 90ms 余量
            pump(5)
        self.assertEqual(fired, [])
        pump(250)
        self.assertEqual(fired, [1])
        QtTest.mouseRelease(t.bar, QtCore.Qt.LeftButton, pos=pos)
        pump(40)
        self.assertEqual(fired, [1])

    def test_compressed_pill_text_is_elided_not_cut_off(self):
        """压缩后画的是「右端省略」的文字,不是把原文硬裁半截;放宽回来又一个字不少。

        绘制和几何共用 layout_items 的 (x, w),这里量的是真正交给 drawText 的字符串。
        """
        t = self.make()
        # 同优先级 → 一颗都不省,两颗一起压(省不省是 _sync_tails 的事,这里只验绘制)
        t.add_tail("a", "warn", self.PACK, None)
        t.add_tail("b", "apply", self.APPLY, None)
        pump(30)
        t.resize(self._fit_width(t, 110), 300)
        pump(30)
        _, tails = t.bar.layout_items()
        self.assertEqual(len(tails), 2)
        j = len(tails) - 1
        x, w = tails[j]
        self.assertLess(w, self._pill_w(t, self.APPLY))         # 确实是压缩状态
        txt = t.bar._tail_text(j, w)
        self.assertNotEqual(txt, self.APPLY)                    # 原文放不下,省略了
        self.assertTrue(txt.endswith("…"))
        self.assertGreater(len(txt), 1)                         # 不是只剩一个点

        # 放宽:elidedText 放得下时原样返回 → 画出来和压缩功能之前逐像素一致
        t.resize(self._fit_width(t, 400), 300)
        pump(30)
        _, tails = t.bar.layout_items()
        j = len(tails) - 1
        self.assertEqual(t.bar._tail_text(j, tails[j][1]), self.APPLY)

    def test_qtabwidget_like_interface(self):
        t = self.make()
        self.assertEqual(t.count(), 3)
        self.assertEqual(t.currentIndex(), 0)
        self.assertEqual(t.tabText(2), "📦 其它文件 12")
        self.assertIsNotNone(t.widget(1))
        self.assertIs(t.tabBar(), t.bar)
        seen = []
        t.currentChanged.connect(seen.append)
        t.setCurrentIndex(2)
        self.assertEqual(seen, [2])
        t.setCurrentIndex(2)
        self.assertEqual(seen, [2])                       # 同一页不重复发
        # 目标页在切页动画期间先收着(动的是一张快照),动画结束才显示 —— 见 _Pages.show_page
        self.assertFalse(t.widget(2).isVisible())
        self.assertFalse(t.widget(0).isVisible())
        pump(260)
        self.assertTrue(t.widget(2).isVisible())
        self.assertEqual(t.widget(2).y(), 0)

    def test_selected_slides_and_snaps_when_text_changes(self):
        t = self.make()
        t.setCurrentIndex(2, animate=False)
        tabs, _ = t.bar.layout_items()
        self.assertAlmostEqual(t.bar._sel_x, tabs[2][0], places=1)
        t.setTabText(2, "📦 其它文件 1234567")
        pump(20)
        tabs, _ = t.bar.layout_items()
        self.assertAlmostEqual(t.bar._sel_x, tabs[2][0], places=1)    # 改文字后选中块立刻贴回,不做动画
        self.assertAlmostEqual(t.bar._sel_w, tabs[2][1], places=1)

    def test_slide_goes_through_intermediate_positions(self):
        t = self.make()
        xs = []
        t.bar._anim.valueChanged.connect(lambda v: xs.append(v.x()))
        t.setCurrentIndex(2)
        pump(250)
        self.assertGreater(len(xs), 2)                    # 真的在动,不是瞬移
        tabs, _ = t.bar.layout_items()
        self.assertAlmostEqual(t.bar._sel_x, tabs[2][0], places=1)

    def test_page_swap_ignores_fx_level(self):
        """页签切换同样已从「特效强度」里摘出来：档位关闭时照样滑。"""
        from utils import fx
        old = fx.current()
        try:
            fx.set_level("off")
            import ui.qt_main.main_tabs as mt
            self.assertEqual(mt._anim_scale(), 1.0)
            t = self.make()
            t.setCurrentIndex(1)
            tabs, _ = t.bar.layout_items()
            self.assertNotAlmostEqual(t.bar._sel_x, tabs[1][0], places=1)  # 起点，不是瞬移
            pump(300)
            self.assertAlmostEqual(t.bar._sel_x, tabs[1][0], places=1)     # 落位
        finally:
            fx.set_level(old)

    def test_page_slides_in_from_below(self):
        """滑的是快照,不是页本身:页固定按最终尺寸排好版,动画期间不挪、不重排。"""
        t = self.make()
        pg = t.pages
        t.setCurrentIndex(1)
        self.assertEqual(pg._dy, 10)
        self.assertTrue(pg._sliding)
        self.assertTrue(pg._slide.isVisible())                 # 动的是位图
        self.assertFalse(t.widget(1).isVisible())              # 真页先收着
        self.assertEqual(t.widget(1).y(), 0)                   # 已经是最终位置,动画期间不再改它
        pix = pg._slide._pix
        self.assertIsNotNone(pix)
        self.assertFalse(pix.isNull())
        self.assertEqual((pix.width(), pix.height()),
                         (t.pages.width(), t.pages.height()))
        pump(60)
        self.assertEqual(pg._slide.y(), 0)
        self.assertTrue(0 < pg._slide.offset < 10)             # 控件固定，位图上滑
        self.assertFalse(t.widget(1).isVisible())
        self.assertEqual(t.widget(1).y(), 0)
        pump(220)
        self.assertEqual(pg._dy, 0)
        self.assertFalse(pg._sliding)
        self.assertFalse(pg._slide.isVisible())
        self.assertTrue(t.widget(1).isVisible())
        self.assertEqual(t.widget(1).y(), 0)

    def test_page_content_is_not_relaid_out_during_the_slide(self):
        """卡顿的根源:动画期间页里的文本框/按钮跟着每帧重排重画。快照方案下这些必须是 0。"""
        t = self.make()
        seen = []

        class Watch(QtCore.QObject):
            def eventFilter(self, obj, ev):
                if ev.type() in (QtCore.QEvent.LayoutRequest, QtCore.QEvent.Resize,
                                 QtCore.QEvent.Paint):
                    seen.append((type(obj).__name__, ev.type()))
                return False

        watch = Watch()
        page = t.widget(1)
        page.installEventFilter(watch)
        for child in page.findChildren(QtWidgets.QWidget):
            child.installEventFilter(watch)
        t.setCurrentIndex(1)
        seen.clear()                                            # 切页那一下(拍照)之后
        pump(120)                                               # 动画进行中
        self.assertTrue(t.pages._sliding)
        self.assertEqual(seen, [], "动画期间页内容不该收到布局/重绘")
        pump(150)
        self.assertFalse(t.pages._sliding)
        self.assertTrue(seen, "动画结束后页要真正显示出来")

    def test_first_wheel_during_slide_reaches_target_page_once(self):
        from PySide6.QtTest import QTest
        from ui.qt_main.smooth import SmoothLogText
        t = self.make(labels=("List",))
        editor = SmoothLogText()
        editor.setPlainText("entry\n" * 180)
        t.addTab(editor, "Log")
        t.setCurrentIndex(1)
        self.assertTrue(t.pages._sliding)
        pos = t.pages.mapTo(t, t.pages.rect().center())
        QTest.wheelEvent(t.windowHandle(), pos, QtCore.QPoint(0, -120))
        self.assertTrue(editor.isVisible())
        self.assertFalse(t.pages._sliding)
        self.assertIsNone(t.pages._slide._pix)
        self.assertFalse(t.pages._activate_timer.isActive())
        self.assertTrue(editor._sw_busy())
        for _ in range(15):
            editor.tick_scroll(editor._sw_last + .016)
        self.assertEqual(editor.verticalScrollBar().value(), editor.wheel_px())
        t.setCurrentIndex(0)
        t.hide()
        self.assertIsNone(t.pages._slide._pix)
        self.assertEqual(t.pages._anim.state(), QtCore.QAbstractAnimation.Stopped)
        self.assertEqual(t.bar._anim.state(), QtCore.QAbstractAnimation.Stopped)
        t.setCurrentIndex(1)
        t.show()
        self.assertTrue(editor.isVisible())
        self.assertFalse(t.pages._sliding)

    def test_switching_again_mid_slide_drops_the_old_snapshot(self):
        """连点两个药丸:旧快照必须收起,不能和新页叠在一起。"""
        t = self.make()
        t.setCurrentIndex(1)
        pump(30)
        self.assertTrue(t.pages._slide.isVisible())
        t.setCurrentIndex(2)
        pump(30)
        self.assertTrue(t.pages._sliding)
        self.assertTrue(t.pages._slide.isVisible())
        self.assertFalse(t.widget(1).isVisible())               # 上一张的页不该露出来
        pump(300)
        self.assertFalse(t.pages._sliding)
        self.assertFalse(t.pages._slide.isVisible())
        self.assertTrue(t.widget(2).isVisible())
        self.assertFalse(t.widget(1).isVisible())

    def test_resizing_mid_slide_finishes_it_on_the_spot(self):
        t = self.make()
        t.setCurrentIndex(1)
        pump(30)
        t.resize(700, 260)                                      # 动画中窗口变了
        pump(20)
        self.assertFalse(t.pages._sliding)
        self.assertFalse(t.pages._slide.isVisible())
        self.assertTrue(t.widget(1).isVisible())
        self.assertEqual((t.widget(1).width(), t.widget(1).height()),
                         (t.pages.width(), t.pages.height()))

    def test_locked_ignores_clicks(self):
        t = self.make()
        t.set_locked(True)
        t.bar.clicked.emit(2)
        self.assertEqual(t.currentIndex(), 0)
        QtTest = __import__("PySide6.QtTest", fromlist=["QTest"]).QTest
        tabs, _ = t.bar.layout_items()
        QtTest.mouseClick(t.bar, QtCore.Qt.LeftButton, pos=QtCore.QPoint(int(tabs[1][0] + 20), 20))
        self.assertEqual(t.currentIndex(), 0)
        t.set_locked(False)
        QtTest.mouseClick(t.bar, QtCore.Qt.LeftButton, pos=QtCore.QPoint(int(tabs[1][0] + 20), 20))
        self.assertEqual(t.currentIndex(), 1)

    def test_tail_buttons_sit_at_right_end(self):
        t = self.make()
        h1 = t.add_tail("a", "warn", "⚠ 更新提醒", lambda: None)
        h2 = t.add_tail("b", "apply", "🔁 应用上次记录", lambda: None)
        _, tails = t.bar.layout_items()
        self.assertEqual(len(tails), 2)
        self.assertLess(tails[0][0], tails[1][0])
        self.assertEqual(round(tails[1][0] + tails[1][1]), t.bar.width() - 6)   # 贴右端留 6
        h1.setVisible(False)
        _, tails = t.bar.layout_items()
        self.assertEqual(len(tails), 1)
        self.assertEqual(h2.text(), "🔁 应用上次记录")

    def test_tail_needs_a_full_second_of_holding(self):
        """防误点:短按不触发,按满 1 秒才触发(同 Tk)。"""
        t = self.make()
        fired = []
        t.add_tail("b", "apply", "🔁 应用", lambda: fired.append(1))
        QtTest = __import__("PySide6.QtTest", fromlist=["QTest"]).QTest
        _, tails = t.bar.layout_items()
        pos = QtCore.QPoint(int(tails[0][0] + 10), 20)
        QtTest.mouseClick(t.bar, QtCore.Qt.LeftButton, pos=pos)       # 立刻松手
        pump(60)
        self.assertEqual(fired, [])
        QtTest.mousePress(t.bar, QtCore.Qt.LeftButton, pos=pos)
        pump(300)
        self.assertEqual(fired, [])
        self.assertGreater(t.bar.press_progress(), 0.1)
        pump(900)                                                      # 不松手,过 1 秒
        self.assertEqual(fired, [1])
        QtTest.mouseRelease(t.bar, QtCore.Qt.LeftButton, pos=pos)
        pump(40)
        self.assertEqual(fired, [1])                                   # 松手不会再触发一次

    @mock.patch("ui.qt_main.main_tabs.LONG_PRESS_S", 0.15)
    def test_leaving_the_bar_cancels_long_press(self):
        t = self.make()
        fired = []
        t.add_tail("b", "apply", "🔁 应用", lambda: fired.append(1))
        QtTest = __import__("PySide6.QtTest", fromlist=["QTest"]).QTest
        _, tails = t.bar.layout_items()
        pos = QtCore.QPoint(int(tails[0][0] + 10), 20)
        QtTest.mousePress(t.bar, QtCore.Qt.LeftButton, pos=pos)
        while t.bar.press_progress() < 0.2:   # 按住到「确实在计时」再移出，别卡时间窗
            pump(5)
        QtCore.QCoreApplication.sendEvent(t.bar, QtCore.QEvent(QtCore.QEvent.Leave))
        pump(300)
        self.assertEqual(fired, [])

    @mock.patch("ui.qt_main.main_tabs.LONG_PRESS_S", 0.15)
    def test_releasing_halfway_cancels_long_press(self):
        """按到一半松手:进度清零、之后不会自己数满阈值触发(上一条是移出,这一条是松手)。"""
        t = self.make()
        fired = []
        t.add_tail("b", "apply", "🔁 应用", lambda: fired.append(1))
        QtTest = __import__("PySide6.QtTest", fromlist=["QTest"]).QTest
        _, tails = t.bar.layout_items()
        pos = QtCore.QPoint(int(tails[0][0] + 10), 20)
        QtTest.mousePress(t.bar, QtCore.Qt.LeftButton, pos=pos)
        while t.bar.press_progress() < 0.2:   # 按到一半就松手：按进度取中间态
            pump(5)
        self.assertGreater(t.bar.press_progress(), 0.2)
        QtTest.mouseRelease(t.bar, QtCore.Qt.LeftButton, pos=pos)
        self.assertEqual(t.bar.press_progress(), 0.0)
        self.assertFalse(t.bar._press_timer.isActive())
        pump(300)
        self.assertEqual(fired, [])

    @mock.patch("ui.qt_main.main_tabs.LONG_PRESS_S", 0.15)
    def test_disabled_tail_does_not_fire(self):
        t = self.make()
        fired = []
        h = t.add_tail("b", "apply", "🔁 应用", lambda: fired.append(1))
        h.setEnabled(False)
        QtTest = __import__("PySide6.QtTest", fromlist=["QTest"]).QTest
        _, tails = t.bar.layout_items()
        pos = QtCore.QPoint(int(tails[0][0] + 10), 20)
        # 第二道保险:就算按下被放过(状态在按住期间才变成禁用),走满阈值也不能触发
        h.setEnabled(True)
        QtTest.mousePress(t.bar, QtCore.Qt.LeftButton, pos=pos)
        while t.bar.press_progress() < 0.2:   # 按住中再禁用：按进度取中间态
            pump(5)
        h.setEnabled(False)
        pump(250)
        QtTest.mouseRelease(t.bar, QtCore.Qt.LeftButton, pos=pos)
        self.assertEqual(fired, [])
        QtTest.mousePress(t.bar, QtCore.Qt.LeftButton, pos=pos)
        pump(250)
        QtTest.mouseRelease(t.bar, QtCore.Qt.LeftButton, pos=pos)
        self.assertEqual(fired, [])
        h.click()
        self.assertEqual(fired, [])                                    # 句柄的 click 也尊重禁用
        h.setEnabled(True)
        h.click()
        self.assertEqual(fired, [1])

    def test_tail_theme_has_legible_text_and_distinct_notice_and_record_accents(self):
        from ui.qt_main import accent
        t = self.make()
        t.add_tail("pack", "warn", self.PACK, None, hold=False)
        t.add_tail("apply", "apply", self.APPLY, None, hold=False)
        bar = t.bar
        for theme in (DARK_THEME, LIGHT_THEME):
            t.set_theme(theme)
            notice = bar._tail_colors("warn", True)
            record = bar._tail_colors("apply", True)
            self.assertEqual(notice[:2], record[:2])
            self.assertNotEqual(notice[2], record[2])
            self.assertEqual(bar._tail_colors("warn", False), bar._tail_colors("apply", False))
            for value in ("", "#8056de", "#000000", "#ffffff"):
                t.set_theme(accent.palette(theme, value))
                self.assertEqual(bar._tail_colors("warn", True), notice)
                if value:
                    self.assertNotEqual(bar._tail_colors("apply", True)[2], record[2])
                for j, (x, width) in enumerate(bar.layout_items()[1]):
                    _, ink, _ = bar._tail_colors(t._tails[j]["kind"], True)
                    bar._press = j
                    image = grab(bar)
                    bar._reset_pointer()
                    for dx in (12, width / 2, width - 12):
                        self.assertGreaterEqual(accent._contrast(ink, px(image, int(x + dx), 10)), 4.5)

    def test_tail_hover_settles_to_icon_only_and_cancels_when_locked(self):
        from utils import fx
        self.addCleanup(fx.set_level, fx.current())
        fx.set_level("standard")
        t = self.make()
        t.add_tail("pack", "warn", self.PACK, None, hold=False)
        t.add_tail("apply", "apply", self.APPLY, None, hold=False)
        bar = t.bar
        geometry = bar.layout_items()
        for j, (x, width) in enumerate(geometry[1]):
            bar._reset_pointer()
            still = grab(bar)
            bar._tail_hover = j
            grab(bar)
            clock = t._button_icon_clock
            self.assertGreaterEqual(clock.targets[bar].width(), width)
            bar._icon_started -= .6
            hot = grab(bar)
            self.assertNotEqual(hot, still)
            self.assertLessEqual(clock.targets[bar].width(), 20)
            self.assertEqual(bar.layout_items(), geometry)
            other, size = geometry[1][1 - j]
            region = QtCore.QRect(int(other), 5, int(size), 34)
            self.assertEqual(still.copy(region), hot.copy(region))
            t.set_locked(True)
            self.assertFalse(clock.isActive())
            self.assertEqual(bar._tail_hover, -1)
            t.set_locked(False)
            self.assertEqual(grab(bar), still)
        fx.set_level("off")
        bar._tail_hover = 0
        self.assertEqual(grab(bar), grab(bar))
        self.assertFalse(clock.isActive())

    def test_tail_buttons_trim_decoration_before_a_long_caption(self):
        t = self.make()
        t.add_tail("pack", "warn", self.PACK, None, hold=False)
        t.add_tail("apply", "apply", self.APPLY, None, hold=False)
        natural = self._pill_w(t, self.PACK) + self._pill_w(t, self.APPLY) + 4
        # 原先直接等分可用空间，短按钮留白过多，右边的长标题先被截断。
        t.resize(self._fit_width(t, natural - 22), 300)
        pump(20)
        _, tails = t.bar.layout_items()
        for j, (x, width) in enumerate(tails):
            self.assertAlmostEqual(width, self._pill_w(t, t._tails[j]["text"]) - 11)
            self.assertEqual(t.bar._tail_text(j, width), t._tails[j]["text"])
            self.assertEqual(t.bar._hit_tail(x + 12), j)

    def test_selected_pill_and_number_colors(self):
        t = self.make()
        img = grab(t.bar)
        tabs, _ = t.bar.layout_items()
        sel = QtGui.QColor(DARK_THEME["card_sel_bar"]).name()
        x, w = tabs[0]
        self.assertEqual(px(img, int(x + 6), 22), sel)                # 选中药丸的底
        x2, w2 = tabs[1]
        self.assertEqual(px(img, int(x2 + 6), 22), DARK_THEME["button_bg"])   # 未选中的底

    def test_number_gets_data_color(self):
        """条数那段字用 tab_num_fg，**名字那段不能**也用它（否则整块同色，看不出哪个是数字）。"""
        t = self.make(labels=("名字 7", "名字 8"))
        img = grab(t.bar)
        tabs, _ = t.bar.layout_items()
        want_num = QtGui.QColor(DARK_THEME["tab_num_fg"]).name()
        want_name = QtGui.QColor(DARK_THEME["fg"]).name()
        fm = QtGui.QFontMetrics(t.bar.font_())
        x, w = tabs[1]
        main, num = "名字", "8"
        total = max(fm.horizontalAdvance(main) + fm.horizontalAdvance(num),
                    fm.horizontalAdvance("名字 8"))
        x0 = int(x + max(0, (w - total) // 2))
        name_end = x0 + fm.horizontalAdvance(main)
        num_start = name_end + 2
        name_zone = {px(img, xx, yy) for xx in range(x0, name_end) for yy in range(18, 30)}
        num_zone = {px(img, xx, yy)
                    for xx in range(num_start, num_start + fm.horizontalAdvance(num) + 2)
                    for yy in range(18, 30)}
        self.assertIn(want_num, num_zone)                  # 数字是数据色
        self.assertNotIn(want_num, name_zone)              # 名字不是数据色
        self.assertIn(want_name, name_zone)                # 名字用的是正文色


# ====================================================================
# BottomBar
# ====================================================================
class BottomBarTests(unittest.TestCase):
    def make(self, theme=DARK_THEME):
        from ui.qt_main.bottom_bar import BottomBar
        b = BottomBar(theme, "本工具完全免费，仅供个人学习交流使用。严禁倒卖或用于商业目的。")
        b.resize(1000, b.height())
        b.show()
        pump(30)
        self.addCleanup(b.deleteLater)
        return b

    def test_height_and_background_follow_tk(self):
        b = self.make()
        self.assertEqual(b.height(), 30)
        self.assertEqual(px(grab(b), 500, 1), DARK_THEME["bottom_bg"])
        b.set_theme(LIGHT_THEME)
        self.assertEqual(px(grab(b), 500, 1), LIGHT_THEME["bottom_bg"])

    def test_network_badge_has_theme_aware_status_and_readable_backdrop_style(self):
        from ui.qt_main import backdrop
        b = self.make(LIGHT_THEME)
        b.set_network_status("● 模组平台已连通", "ok_fg")
        self.assertEqual(b.net_label.text(), "模组平台已连通")
        self.assertEqual(b.net_label.accessibleName(), "模组平台已连通")
        self.assertIn(LIGHT_THEME["ok_fg"], b.net_dot.styleSheet())
        self.assertIn(LIGHT_THEME["fg"], b.net_label.styleSheet())
        self.assertIn("border-radius:10px", b.net_badge.styleSheet())

        b.set_network_status("部分模组平台未连通", "warn_fg")
        self.assertIn(LIGHT_THEME["warn_fg"], b.net_dot.styleSheet())
        b.set_network_status("模组平台未连通", "fail_fg")
        self.assertIn(LIGHT_THEME["fail_fg"], b.net_dot.styleSheet())

        with mock.patch.object(backdrop, "is_active_for", return_value=True):
            # paintEvent 会在图片背景启用后检测状态变化并切到磨砂高对比样式。
            grab(b)
            self.assertIn("rgba(20,27,38,218)", b.net_badge.styleSheet())
            self.assertIn("#f5f8fc", b.net_label.styleSheet())
            active_dot = QtGui.QColor(b.net_dot.styleSheet().split("color:", 1)[1].split(";", 1)[0])
            self.assertGreaterEqual(active_dot.lightness(), 150)

    def test_declaration_is_centered_on_the_whole_bar(self):
        """声明要在整条底栏居中,不是「左边控件之后的剩余空间」里居中(那样会偏右)。"""
        b = self.make()
        c = b.decl.geometry().center().x()
        self.assertLessEqual(abs(c - b.width() / 2), 2)
        b.resize(1400, b.height())
        pump(20)
        self.assertLessEqual(abs(b.decl.geometry().center().x() - b.width() / 2), 2)

    def test_declaration_avoids_badge_and_bell_after_status_changes(self):
        b = self.make()
        b.resize(820, b.height())
        for label in ("模组平台已连通", "Some mod platforms unreachable", "模组平台未连通"):
            b.set_network_status(label)
            pump(20)
            self.assertGreater(b.decl.width(), 0)
            self.assertGreater(b.decl.x(), b.pin_btn.geometry().right())
            self.assertLess(b.decl.geometry().right(), b.bell.x())

    def test_status_change_repaints_old_and_new_latency_capsules(self):
        # grab()/render() 会主动重画整个底栏，掩盖子控件移动时圆角底板的残影。
        class Paints(QtCore.QObject):
            def eventFilter(self, obj, event):
                if event.type() == QtCore.QEvent.Paint:
                    self.region = self.region.united(event.region())
                return False

        b = self.make()
        b.set_network_status("正在检测模组平台…")
        pump(30)
        paints = Paints(b)
        b.installEventFilter(paints)

        def bounds():
            return b.spark.geometry().united(b.pin_btn.geometry()).adjusted(-7, -3, 3, 3)

        for status in ("模组平台已连通", "Some mod platforms unreachable", "模组平台未连通"):
            before = bounds()
            paints.region = QtGui.QRegion()
            b.set_network_status(status)
            pump(30)
            after = bounds()
            self.assertNotEqual(before.x(), after.x())
            for rect in (before, after):
                missing = QtGui.QRegion(rect).subtracted(paints.region)
                self.assertTrue(missing.isEmpty(), (status, missing.boundingRect()))
        b.removeEventFilter(paints)

    def test_pin_is_a_compact_checkable_button_without_emoji(self):
        pin = self.make().pin_btn
        self.assertIsInstance(pin, QtWidgets.QAbstractButton)
        self.assertTrue(pin.isCheckable())
        self.assertEqual(pin.text(), "")
        self.assertEqual(pin.height(), 20)
        before = grab(pin)
        with mock.patch("utils.fx.anim_scale", return_value=0):
            pin.setChecked(True)
        self.assertNotEqual(grab(pin), before)

    def test_spark_size_and_placeholder(self):
        b = self.make()
        self.assertEqual((b.spark.width(), b.spark.height()), (92, 18))
        for theme in (DARK_THEME, LIGHT_THEME):
            b.set_theme(theme)
            with mock.patch.object(b.spark, "_history", return_value=[]):
                img = grab(b)
            # 无数据时仍显示占位线，图表底色与主题底栏只应有轻微差别。
            origin = b.spark.mapTo(b, QtCore.QPoint())
            bg = QtGui.QColor(theme["bottom_bg"])
            fill = img.pixelColor(origin + QtCore.QPoint(4, 2))
            self.assertNotEqual(fill, bg)
            self.assertLess(abs(fill.lightness() - bg.lightness()), 45)
            self.assertTrue(any(img.pixelColor(origin + QtCore.QPoint(x, y)) != fill
                                for x in range(8, 36) for y in range(2, 17)))

    def test_spark_reading_distinguishes_zero_latency_from_offline(self):
        spark = self.make().spark
        now = time.time()

        def reading(history):
            with mock.patch.object(spark, "_history", return_value=history):
                img = grab(spark)
            return img.copy(52, 0, img.width() - 52, img.height())

        empty = reading([])
        good = [(now - 4, 237, 1, 2)]
        zero = reading(good + [(now - 2, 0, 2, 2)])
        self.assertNotEqual(zero, empty)
        self.assertNotEqual(zero, reading(good))
        self.assertEqual(reading(good + [(now - 2, 0, 0, 2)]), empty)
        self.assertEqual(reading([(now - 121, 237, 2, 2)]), empty)

    def test_spark_curve_and_reading_share_latency_grade(self):
        b = self.make()
        now = time.time()
        for theme in (DARK_THEME, LIGHT_THEME):
            b.set_theme(theme)
            for online, ms, key in ((2, 40, "ok_fg"), (1, 149, "ok_fg"),
                                    (2, 150, "warn_fg"), (1, 499, "warn_fg"),
                                    (2, 500, "fail_fg"), (2, 1168, "fail_fg"), (0, 0, "fail_fg")):
                samples = [(now - 20 + i * 2, ms, online, 2) for i in range(10)]
                for history in (samples, samples[-1:]):
                    with self.subTest(color=theme[key], count=len(history)), \
                            mock.patch.object(b.spark, "_history", return_value=history):
                        img = grab(b.spark)
                        self.assertTrue(any(px(img, x, y) == theme[key].lower()
                                            for x in range(img.width()) for y in range(img.height())))
                        # 2 倍采样可区分小圆点/细线的实色部分和抗锯齿边缘。
                        img = grab(b.spark, dpr=2)
                        xs = [x for x in range(42 * 2) for y in range(img.height())
                              if px(img, x, y) == theme[key].lower()]
                        self.assertTrue(xs, "第一条采样也要有对应颜色的实色点")
                        self.assertLess(min(xs), 8 * 2)
                        if len(history) > 1:
                            self.assertGreater(max(xs) - min(xs), 8 * 2)
                        if online:
                            self.assertTrue(any(px(img, x, y) == theme[key].lower()
                                                for x in range(52 * 2, img.width()) for y in range(img.height())),
                                            (online, ms, key))

    def test_spark_uses_one_history_snapshot_per_paint(self):
        b = self.make()
        now = time.time()
        samples = [(now - 10 + i, 30 + i, 2, 2) for i in range(8)]
        with mock.patch.object(b.spark, "_history", return_value=samples) as history:
            grab(b.spark)
        self.assertEqual(history.call_count, 1)

    def test_spark_y_max_only_rises_quickly(self):
        """上限只升不骤降:新目标比旧上限小时只往下走 10%,曲线不会忽大忽小。"""
        b = self.make()
        now = time.time()
        big = [(now - 20 + i * 2, 400, 2, 2) for i in range(10)]
        small = [(now - 20 + i * 2, 20, 2, 2) for i in range(10)]
        with mock.patch.object(b.spark, "_history", return_value=big):
            grab(b.spark)
        hi = b.spark._y_max
        with mock.patch.object(b.spark, "_history", return_value=small):
            grab(b.spark)
        self.assertLess(b.spark._y_max, hi)
        self.assertGreater(b.spark._y_max, hi * 0.85)

    def test_double_click_on_spark_emits(self):
        b = self.make()
        seen = []
        b.spark.doubleClicked.connect(lambda: seen.append(1))
        QtTest = __import__("PySide6.QtTest", fromlist=["QTest"]).QTest
        QtTest.mouseDClick(b.spark, QtCore.Qt.LeftButton, pos=QtCore.QPoint(10, 8))
        self.assertEqual(seen, [1])

    def test_bottom_bar_and_spark_let_backdrop_show_through(self):
        """壁纸只在延迟胶囊内有深色半透明底，曲线不应压出不透明矩形。"""
        from ui.qt_main import backdrop
        host = QtWidgets.QWidget()
        host.resize(600, 60)
        host.setObjectName("wallpaperHost")
        host.setStyleSheet("#wallpaperHost {background: #ff0000;}")
        lay = QtWidgets.QVBoxLayout(host)
        lay.setContentsMargins(0, 10, 0, 10)
        from ui.qt_main.bottom_bar import BottomBar
        b = BottomBar(DARK_THEME, "声明", host)
        lay.addWidget(b)
        host.show()
        pump(30)
        self.addCleanup(host.deleteLater)

        # 胶囊和声明之外的底栏，普通主题铺底，启用背景图时完全透出壁纸。
        plain = grab(host)
        bar_y = b.geometry().y() + b.height() // 2
        self.assertEqual(px(plain, 450, bar_y), DARK_THEME["bottom_bg"])
        with mock.patch.object(backdrop, "is_active_for", lambda w: w is host), \
                mock.patch.object(b.spark, "_history", return_value=[]):
            b.update()
            b.spark.update()
            pump(20)
            red = grab(host)
            host.setStyleSheet("#wallpaperHost {background: #0000ff;}")
            pump(20)
            blue = grab(host)
        self.assertEqual(px(red, 450, bar_y), "#ff0000")
        self.assertEqual(px(blue, 450, bar_y), "#0000ff")
        corner = b.spark.mapTo(host, QtCore.QPoint(-5, -3))
        self.assertEqual(red.pixelColor(corner).name(), "#ff0000")
        # 曲线、读数、间隙、图钉的空白处都应透出壁纸，亮度和透光量比外侧低。
        for widget, x, y in ((b.spark, 4, 2), (b.spark, b.spark.width() - 5, 2),
                             (b.pin_btn, -2, 9), (b.pin_btn, 3, 9)):
            pt = widget.mapTo(host, QtCore.QPoint(x, y))
            over_red, over_blue = red.pixelColor(pt), blue.pixelColor(pt)
            self.assertTrue(0 < over_red.red() - over_blue.red() < 128)
            self.assertTrue(0 < over_blue.blue() - over_red.blue() < 128)
            self.assertLess(max(over_red.lightness(), over_blue.lightness()), 128)


# ====================================================================
# 主窗口接线:文案 / 顺序 / 底栏 / 开关 / 页签
# ====================================================================
class WindowWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui.qt_main.window import QtMainWindow
        cls.W = QtMainWindow

    def make(self, **cfg):
        base = {"language": "zh", "theme": "dark", "net_float_on": False}
        base.update(cfg)
        _cfg.save_raw_config(base)
        w = self.W()
        w.resize(1180, 900)
        w.show()
        pump(80)
        self.addCleanup(self._close, w)
        return w

    @staticmethod
    def _close(w):
        w.hide()
        w._migration_running = False
        w._close_session_log()
        w.deleteLater()
        pump(30)

    def test_button_order_and_labels_cover_all_main_actions(self):
        from ui.qt_main.buttons import DEFAULT_ORDER, LABELS
        expected = {
            "path": ["browse_source", "copy_target"],
            "path_target": ["browse_target"],
            "mods": ["mod_magnify", "add_mods", "scan_diff", "clear_mods", "check_mods", "changelog"],
            "config": ["cfg_magnify", "add_cfg_dir", "add_cfg_file", "clear_cfg", "check_cfg"],
            "extra": ["add_extra_dir", "add_extra_file", "add_extra_options", "add_extra_preset",
                      "clear_extra", "check_extra"],
            "action": ["history", "start"],
            "log": ["log_big", "fail_locate", "log_open", "log_clear"],
        }
        self.assertEqual(DEFAULT_ORDER, expected)
        for group in expected.values():
            for key in group:
                self.assertTrue(LABELS[key].strip(), key)
        self.assertEqual(LABELS["history"], "📦 迁移历史")
        self.assertEqual(LABELS["scan_diff"], "🔍 扫描模组差异")

    def test_qt_only_buttons_are_last(self):
        from ui.qt_main.buttons import DEFAULT_ORDER
        self.assertEqual(DEFAULT_ORDER["mods"][-1], "changelog")

    def test_page_button_texts_match_tk(self):
        w = self.make()
        want = {"mod_magnify": "📂 放大查看", "add_mods": "➕ 添加模组", "scan_diff": "🔍 扫描差异",
                "clear_mods": "🗑️ 清空清单", "check_mods": "🔎 检查存在",
                "cfg_magnify": "📂 放大查看", "add_cfg_dir": "📁 添加文件夹",
                "add_cfg_file": "📄 添加文件", "clear_cfg": "🗑️ 清空 config 清单",
                "check_cfg": "🔎 检查存在", "add_extra_dir": "📁 添加文件夹",
                "add_extra_file": "📄 添加文件", "add_extra_options": "＋ options.txt",
                "add_extra_preset": "＋ 常用目录 ▾", "clear_extra": "🗑️ 清空清单",
                "check_extra": "🔎 检查存在", "log_big": "📂 放大查看",
                "log_open": "📂 打开日志文件夹", "fail_locate": "📍 定位错误",
                "log_clear": "🗑️ 清空日志", "history": "📋 查看历史"}
        for key, text in want.items():
            self.assertEqual(w._btn_widgets[key].text(), text, key)

    def test_tab_labels_and_badges_follow_tk(self):
        w = self.make(mod_list="a.jar\nb.jar", config_list="# 注释\nx", extra_list="")
        self.assertEqual(w.tabs.tabText(w._mod_tab_index), "🧩 模组清单 2")
        self.assertEqual(w.tabs.tabText(w._config_tab_index), "⚙️ config 清单 1")     # 注释行不计
        self.assertEqual(w.tabs.tabText(w._extra_tab_index), "📦 其它文件")           # 0 条不带数字
        w2 = self.make(mod_list="", config_list="", extra_list="")                     # 全空:三页都是初始文案
        self.assertEqual([w2.tabs.tabText(i) for i in range(3)],
                         ["🧩 模组清单", "⚙️ config 清单", "📦 其它文件"])

    def test_bottom_bar_is_wired(self):
        w = self.make()
        self.assertIs(w.net_label, w.bottom_bar.net_label)
        self.assertIs(w.msg_bell, w.bottom_bar.bell)
        self.assertEqual(w.bottom_bar.decl.text(), "本工具完全免费，仅供个人学习交流使用。严禁倒卖或用于商业目的。")
        self.assertEqual(w.bottom_bar.height(), 30)
        self.assertFalse(w.statusBar().isVisible())               # 不再另造一条状态栏
        self.assertEqual(w.net_label.text(), "正在检测模组平台…")
        self.assertIn("模组平台", w.bottom_bar.spark.toolTip())
        self.assertIn("模组平台", w.bottom_bar.pin_btn.toolTip())
        self.assertIn("模组平台", w.bottom_bar.net_badge.toolTip())
        for payload, text, key in (
                ('{"Modrinth":42,"CurseForge":23}', "模组平台已连通", "ok_fg"),
                ('{"Modrinth":null,"CurseForge":null}', "模组平台未连通", "fail_fg"),
                ('{}', "模组平台检测失败", "fail_fg"),
                ('{"Modrinth":42,"CurseForge":null}', "部分模组平台未连通", "warn_fg")):
            w._on_net_result(payload)
            self.assertEqual(w.net_label.text(), text)
            self.assertEqual(w.net_label.accessibleName(), text)
            self.assertEqual(w.bottom_bar._net_color_key, key)
            self.assertIn("点击查看模组平台连接延迟", w.net_label.toolTip())
            self.assertEqual(w.bottom_bar.net_badge.toolTip(), w.net_label.toolTip())
        self.assertIn("Modrinth:42 ms", w.bottom_bar.net_badge.toolTip())
        self.assertIn("CurseForge:不通", w.bottom_bar.net_badge.toolTip())

    def test_network_badge_click_opens_latency_chart(self):
        w = self.make()
        QtTest = __import__("PySide6.QtTest", fromlist=["QTest"]).QTest
        for target in (w.bottom_bar.net_badge, w.net_label):
            with mock.patch.object(w, "_open_net_chart") as open_chart:
                QtTest.mouseClick(target, QtCore.Qt.LeftButton,
                                  pos=QtCore.QPoint(target.width() // 2, target.height() // 2))
                self.assertEqual(open_chart.call_count, 1)

    def test_float_resizes_in_place_and_keeps_dock_theme_and_reading(self):
        from PySide6.QtTest import QTest
        from utils.theme import LIGHT_THEME
        with mock.patch.object(self.W, "_probe_network"), mock.patch.object(self.W, "_open_net_chart") as chart:
            w = self.make(net_float_on=True, net_float_size=72, net_float_dock=True,
                          net_float_x=10000, net_float_y=150)
            f = w._net_float
            f._cursor_inside = lambda: False
            w._on_net_result('{"Modrinth":629,"CurseForge":null}')
            self.assertEqual(f._docked, "right")
            w.config["net_float_size"] = 44
            w._sync_net_float()
            self.assertIs(w._net_float, f)
            self.assertEqual(f._d, 44)
            self.assertEqual(f._docked, "right")
            self.assertEqual(w.config["net_float_x"], w.width() - f._full())
            self.assertEqual(f.geometry().right(), w.geometry().right())
            self.assertEqual(f._ms, 629)
            before = f.grab().toImage()
            w._switch_theme(LIGHT_THEME)
            self.assertNotEqual(before, f.grab().toImage())
            QTest.mouseClick(f, QtCore.Qt.LeftButton)
            chart.assert_called_once()
            w._on_net_result('{"Modrinth":0,"CurseForge":0}')
            self.assertEqual(w.net_label.text(), "模组平台已连通")
            self.assertEqual(f._ms, 0)
            self.assertIn("0 ms", f.toolTip())

    def test_pin_toggles_the_float_and_persists(self):
        w = self.make()
        pin = w.bottom_bar.pin_btn
        self.assertFalse(pin.isChecked())
        with mock.patch.object(w, "toast") as toast:
            pin.click()
        self.assertTrue(pin.isChecked())
        self.assertTrue(w.config["net_float_on"])
        self.assertTrue(_cfg.load_raw_config()["net_float_on"])
        self.assertIsNotNone(w._net_float)
        self.assertIn("桌面浮标已显示", toast.call_args.args[0])
        self.assertIn("单击看曲线", toast.call_args.args[0])
        with mock.patch.object(w, "toast") as toast:
            pin.click()
        self.assertFalse(pin.isChecked())
        self.assertFalse(w.config["net_float_on"])
        self.assertFalse(_cfg.load_raw_config()["net_float_on"])
        self.assertIsNone(w._net_float)
        self.assertIn("桌面浮标已关闭", toast.call_args.args[0])

    def test_pin_tracks_startup_settings_and_failed_float_creation(self):
        with mock.patch.object(self.W, "_probe_network"), \
                mock.patch("utils.secrets.SECRET_FILE", CFG.with_name("secret.json")):
            w = self.make(net_float_on=True)
            pin = w.bottom_bar.pin_btn
            self.assertTrue(pin.isChecked())
            w._open_settings()
            dlg = w._settings_dlg
            self.addCleanup(dlg.close)

            def check(enabled):
                self.assertEqual(pin.isChecked(), enabled)
                self.assertEqual(dlg.float_switch.isChecked(), enabled)
                self.assertEqual(w._net_float is not None, enabled)
                self.assertEqual(w.config["net_float_on"], enabled)
                self.assertEqual(_cfg.load_raw_config()["net_float_on"], enabled)

            check(True)
            dlg.float_switch.toggle()
            check(False)
            dlg.float_switch.toggle()
            check(True)
            pin.click()
            check(False)
            with mock.patch("ui.qt_main.net_float.NetFloat", side_effect=RuntimeError("test")), \
                    mock.patch.object(w, "toast") as toast:
                for toggle in (pin.click, dlg.float_switch.toggle):
                    toast.reset_mock()
                    toggle()
                    check(False)
                    self.assertIn("浮标打不开", toast.call_args.args[0])

    def test_switches_are_switchrows_and_keep_state_when_locked(self):
        from ui.qt_main.switch_row import SwitchRow
        w = self.make(dry_run=True, overwrite=True)
        for name in ("edit_switch", "dry_run_check", "overwrite_check"):
            self.assertIsInstance(getattr(w, name), SwitchRow, name)
        self.assertFalse(w.edit_switch._compact)
        self.assertTrue(w.dry_run_check._compact and w.overwrite_check._compact)
        self.assertEqual(w.dry_run_check.text(), "模拟运行（仅显示操作）")
        self.assertEqual(w.overwrite_check.text(), "覆盖已存在的模组")
        # 真正要守的是「禁用后还看得清」：_keep_state 决定禁用时要不要灰掉。
        # 断言它驱动的那条行为，而不是断言构造期就定死的值。
        sw = w.dry_run_check
        self.assertTrue(sw.isChecked())
        sw.setEnabled(False)
        self.assertFalse(sw._gray_on_disabled())          # 锁住 ≠ 灰掉
        self.assertTrue(sw.isChecked())                   # 状态仍读得出来
        sw._keep_state = False
        self.assertTrue(sw._gray_on_disabled())           # 关掉这个开关才会灰
        sw._keep_state = True
        sw.setEnabled(True)
        self.assertTrue(sw.isChecked())

    def test_tabs_locked_while_busy(self):
        w = self.make()
        w._scanning = True
        w._refresh_busy_state()
        self.assertTrue(w.tabs.locked)
        w._scanning = False
        w._refresh_busy_state()
        self.assertFalse(w.tabs.locked)

    def test_apply_pill_is_a_tail_handle(self):
        from ui.qt_main.main_tabs import TailHandle
        w = self.make()
        self.assertIsInstance(w.apply_pill, TailHandle)
        self.assertIsInstance(w.pack_pill, TailHandle)
        self.assertEqual(w.apply_pill.kind, "apply")
        self.assertEqual(w.pack_pill.kind, "warn")

    def test_theme_toggle_reaches_new_widgets(self):
        w = self.make()
        w._toggle_theme()
        pump(40)
        self.assertEqual(w.tabs.theme["bg"], w.theme["bg"])
        self.assertEqual(w.bottom_bar._theme["bottom_bg"], w.theme["bottom_bg"])
        self.assertEqual(w.edit_switch._theme["bg"], w.theme["bg"])
        self.assertEqual(w.dry_run_check._theme["bg"], w.theme["bg"])

    def test_no_instance_env_row(self):
        """Tk 主界面没有「实例环境」那一行(环境只给联网搜索用),Qt 也不画。"""
        w = self.make()
        self.assertFalse(hasattr(w, "env_label"))
        texts = [lab.text() for lab in w.findChildren(QtWidgets.QLabel)]
        self.assertNotIn("实例环境:", texts)

    def test_log_card_structure_follows_tk(self):
        """工具栏在上、日志在中、脚注行在下(右边常驻「打开完整日志」)。"""
        from ui.qt_main import look
        w = self.make()
        card = [s for s in w.findChildren(look.SectionFrame) if s.title() == "执行日志"][0]
        lay = card.layout()
        kinds = [lay.itemAt(i).layout() is not None for i in range(lay.count())]
        self.assertEqual(lay.itemAt(0).layout().count() > 0, True)        # 工具栏
        log_row = lay.itemAt(1).widget()
        self.assertIs(log_row.findChild(QtWidgets.QTextEdit), w.log_text) # 日志 + 总览条
        self.assertIs(w.log_overview.parentWidget(), log_row)
        self.assertTrue(kinds[2])                                         # 脚注行
        self.assertEqual(w.log_full_btn.text(), "打开完整日志")
        self.assertEqual(w.log_hint_label.text(), "双击警告或错误可定位清单项")
        # 工具栏里的顺序:放大查看 | 💡提示 | 定位错误 …弹簧… 打开日志文件夹 | 清空日志
        tools = lay.itemAt(0).layout()
        order = []
        for i in range(tools.count()):
            it = tools.itemAt(i)
            if it.widget() is not None:
                order.append(it.widget())
            else:
                order.append(None)                                        # 弹簧
        names = {w._btn_widgets["log_big"]: "big", w.log_hint_label: "hint",
                 w._btn_widgets["fail_locate"]: "fail", w._btn_widgets["log_open"]: "open",
                 w._btn_widgets["log_clear"]: "clear", None: "spring"}
        self.assertEqual([names[x] for x in order],
                         ["big", "hint", "fail", "spring", "open", "clear"])

    def test_open_full_log_without_file_says_so(self):
        w = self.make()
        saved = w._session_log.path
        w._session_log.path = None                       # 还没写过任何日志文件
        try:
            with mock.patch.object(w._session_log, "flush"), \
                    mock.patch.object(QtWidgets.QMessageBox, "information") as info:
                w._open_full_log()
        finally:
            w._session_log.path = saved
        info.assert_called_once()
        self.assertEqual(info.call_args.args[1], "提示")

    def test_open_full_log_opens_the_file(self):
        w = self.make()
        w.log("hello", "INFO")
        w._session_log.flush()
        p = w._session_log.path
        self.assertTrue(p is not None and Path(p).is_file())
        with mock.patch("os.startfile", create=True) as start:
            w._open_full_log()
        start.assert_called_once_with(str(p))

    def test_magnify_buttons_disabled_when_list_is_empty(self):
        """模组清单 / config 清单为空时对应的「放大查看」不可用，填入条目启用，忙态解锁后仍保持空清单禁用。"""
        w = self.make()
        mod_btn = w._btn_widgets["mod_magnify"]
        cfg_btn = w._btn_widgets["cfg_magnify"]
        scan_btn = w._btn_widgets["scan_diff"]

        # 初始两个清单均为空：对应放大查看禁用；扫描差异不受空清单限制
        self.assertFalse(mod_btn.isEnabled())
        self.assertFalse(cfg_btn.isEnabled())
        self.assertTrue(scan_btn.isEnabled())

        # 只有空白和注释行仍算空
        w.mod_text.setPlainText("   \n# 注释\n")
        w.config_text.setPlainText("# only comment\n  ")
        self.assertFalse(mod_btn.isEnabled())
        self.assertFalse(cfg_btn.isEnabled())

        # 填入有效条目后独立启用
        w.mod_text.setPlainText("sodium.jar")
        self.assertTrue(mod_btn.isEnabled())
        self.assertFalse(cfg_btn.isEnabled())

        w.config_text.setPlainText("jei/jei.toml")
        self.assertTrue(mod_btn.isEnabled())
        self.assertTrue(cfg_btn.isEnabled())

        # 清空 mod 后仅 mod 放大查看变灰，且经历一次忙态锁定/解锁后不会误恢复为可用
        w.mod_text.setPlainText("")
        self.assertFalse(mod_btn.isEnabled())
        self.assertTrue(cfg_btn.isEnabled())
        w._scanning = True
        w._refresh_busy_state()
        self.assertFalse(mod_btn.isEnabled())
        self.assertFalse(cfg_btn.isEnabled())
        w._scanning = False
        w._refresh_busy_state()
        self.assertFalse(mod_btn.isEnabled(), "空模组清单在忙态结束后不应把放大查看误启用")
        self.assertTrue(cfg_btn.isEnabled())

    def test_init_never_flashes_orphan_toplevel_windows(self):
        """构造 QtMainWindow（show 之前）绝不能把无 parent 按钮短暂弹成独立顶层小窗。"""
        shown = []

        class _Watch(QtCore.QObject):
            def eventFilter(self, obj, ev):
                if (ev.type() == QtCore.QEvent.Show
                        and isinstance(obj, QtWidgets.QWidget)
                        and obj.isWindow()):
                    shown.append(type(obj).__name__)
                return False

        qapp = QtWidgets.QApplication.instance()
        watcher = _Watch()
        qapp.installEventFilter(watcher)
        try:
            w = self.W()
            pump(20)
            w.close()
            w._close_session_log()
            w.deleteLater()
            pump(20)
        finally:
            qapp.removeEventFilter(watcher)
        self.assertEqual(shown, [], f"show() 之前不应弹出任何顶层窗口，实际弹出: {shown}")


if __name__ == "__main__":
    unittest.main()
