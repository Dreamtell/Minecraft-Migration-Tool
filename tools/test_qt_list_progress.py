# -*- coding: utf-8 -*-
"""清单液态滚动进度条（ui/qt_main/list_progress.py）的离屏测试。

覆盖用户要求的那几条：
  · 比例换算：滚动条的 value/range → 0~1（含非零最小值、重新绑定）；
  · 不足一屏：默认同 Tk（整条填满、可见），`hide_when_short=True` 时 isVisible 为 False；
  · 滚动后刷新：valueChanged/rangeChanged 自己接住，不用调用方再推；往回退立刻跟上；
  · 主题切换：换主题后抓图取色跟着变；
  · 动画：滚动时排帧、静止后停表，特效档位"关闭"时直接到位不排帧；
  · 画出来的填充宽度 = 比例 × 条宽（抓图逐像素对一遍，不是只看内部变量）。

离屏跑（QT_QPA_PLATFORM=offscreen），不建主窗、不碰真实配置。
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_tmp = tempfile.TemporaryDirectory(prefix="mctool-qt-list-progress-")
os.environ["MCTOOL_CONFIG"] = str(Path(_tmp.name) / "config.json")
os.environ.setdefault("MCTOOL_LANG", "zh")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

from _testcfg import install_qt_autorelease  # noqa: E402
install_qt_autorelease()

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

from ui.qt_main.list_progress import ListProgress  # noqa: E402
from utils import fx  # noqa: E402

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

LIGHT = {"bg": "#f0f0f0", "entry_bg": "#ffffff", "card_sel_bar": "#2f7fd1"}
DARK = {"bg": "#2e2e2e", "entry_bg": "#3e3e3e", "card_sel_bar": "#4da3f0"}

BAR_W = 300
BAR_X = 10
BAR_Y = 10


def pump(ms):
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        APP.processEvents(QtCore.QEventLoop.AllEvents, 5)
        time.sleep(0.002)


def grab(widget):
    return widget.grab().toImage().convertToFormat(QtGui.QImage.Format_ARGB32)


def argb(img, x, y):
    c = QtGui.QColor(img.pixel(int(x), int(y)))
    return c.red(), c.green(), c.blue(), c.alpha()


class _Base(unittest.TestCase):
    hide_when_short = False
    flow_idle = 0.9

    def setUp(self):
        self._level = fx.current()
        fx.set_level("standard")
        self.host = QtWidgets.QWidget()
        self.host.resize(BAR_X * 2 + BAR_W, 40)
        self.bar = ListProgress(theme=LIGHT, parent=self.host,
                                hide_when_short=self.hide_when_short,
                                flow_idle=self.flow_idle)
        self.bar.setGeometry(BAR_X, BAR_Y, BAR_W, self.bar.height())
        self.host.show()
        pump(30)
        self.sb = QtWidgets.QScrollBar(QtCore.Qt.Vertical)

    def tearDown(self):
        fx.set_level(self._level)
        self.host.close()
        self.host.deleteLater()
        self.sb.deleteLater()
        pump(10)

    def settle(self, ms=400):
        """放到动画自己停下为止（最多 ms 毫秒）。"""
        pump(ms)


class FractionTests(_Base):
    """比例换算：value/range → 0~1。"""

    def test_zero_range_needs_no_binding(self):
        self.assertEqual(self.bar.fraction(), 0.0)

    def test_value_maps_to_viewport_position(self):
        self.sb.setRange(0, 100)
        self.bar.bind(self.sb)
        self.assertAlmostEqual(self.bar.fraction(), 0.0, places=6)
        self.sb.setValue(50)
        self.assertAlmostEqual(self.bar.fraction(), 0.5, places=6)
        self.sb.setValue(100)
        self.assertAlmostEqual(self.bar.fraction(), 1.0, places=6)
        self.sb.setValue(0)
        self.assertAlmostEqual(self.bar.fraction(), 0.0, places=6)

    def test_nonzero_minimum_is_subtracted(self):
        self.sb.setRange(10, 110)             # 区间长度 100，和最小值无关
        self.sb.setValue(60)
        self.bar.bind(self.sb)
        self.assertAlmostEqual(self.bar.fraction(), 0.5, places=6)
        self.sb.setValue(10)
        self.assertAlmostEqual(self.bar.fraction(), 0.0, places=6)
        self.sb.setValue(110)
        self.assertAlmostEqual(self.bar.fraction(), 1.0, places=6)

    def test_range_change_recomputes_without_touching_value(self):
        self.sb.setRange(0, 100)
        self.sb.setValue(50)
        self.bar.bind(self.sb)
        self.assertAlmostEqual(self.bar.fraction(), 0.5, places=6)
        self.sb.setRange(0, 200)              # 内容变长：同一位置只占 1/4
        self.assertEqual(self.sb.value(), 50)
        self.assertAlmostEqual(self.bar.fraction(), 0.25, places=6)

    def test_rebind_drops_previous_scrollbar(self):
        other = QtWidgets.QScrollBar(QtCore.Qt.Vertical)
        other.setRange(0, 100)
        self.sb.setRange(0, 100)
        self.bar.bind(self.sb)
        self.bar.bind(other)
        other.setValue(80)
        self.assertAlmostEqual(self.bar.fraction(), 0.8, places=6)
        self.sb.setValue(20)                  # 老滚动条已经不归它管了
        self.assertAlmostEqual(self.bar.fraction(), 0.8, places=6)
        other.deleteLater()

    def test_set_fraction_clamps(self):
        self.bar.set_fraction(2.0)
        self.assertEqual(self.bar.fraction(), 1.0)
        self.bar.set_fraction(-1.0)
        self.assertEqual(self.bar.fraction(), 0.0)


class ShortContentTests(_Base):
    """不足一屏（range == 0）。默认照 Tk：整条填满、可见。"""

    def test_short_list_fills_and_stays_visible(self):
        self.sb.setRange(0, 0)
        self.bar.bind(self.sb)
        self.assertAlmostEqual(self.bar.fraction(), 1.0, places=6)
        self.assertFalse(self.bar.isHidden())
        self.assertTrue(self.bar.isVisible())
        self.settle()
        self.assertAlmostEqual(self.bar.shown_fraction(), 1.0, places=3)
        self.assertAlmostEqual(self.bar.fill_width(), float(self.bar.width()), places=3)

    def test_empty_textbox_reports_zero_not_full(self):
        box = QtWidgets.QTextEdit()
        box.setPlainText("")
        self.sb.setRange(0, 0)
        self.bar.bind(self.sb, box)
        self.assertAlmostEqual(self.bar.fraction(), 0.0, places=6)
        box.setPlainText("a.jar")             # 有内容了但还不满一屏
        self.assertAlmostEqual(self.bar.fraction(), 1.0, places=6)
        box.deleteLater()

    def test_falls_back_to_zero_when_content_shortens(self):
        box = QtWidgets.QTextEdit()
        box.setPlainText("a.jar")
        self.sb.setRange(0, 100)
        self.sb.setValue(70)
        self.bar.bind(self.sb, box)
        self.assertAlmostEqual(self.bar.fraction(), 0.7, places=6)
        self.sb.setRange(0, 0)                # 删到不满一屏
        self.assertAlmostEqual(self.bar.fraction(), 1.0, places=6)
        box.setPlainText("")                  # 再清空
        self.assertAlmostEqual(self.bar.fraction(), 0.0, places=6)
        box.deleteLater()


class HideWhenShortTests(_Base):
    """显式要求"不足一屏就藏起来"时：isVisible 为 False，有得滚了再出现。"""

    hide_when_short = True

    def test_hidden_when_range_is_zero(self):
        self.sb.setRange(0, 0)
        self.bar.bind(self.sb)
        pump(20)
        self.assertFalse(self.bar.isVisible())
        self.assertTrue(self.bar.isHidden())
        self.assertFalse(self.bar.is_animating())

    def test_appears_once_scrollable(self):
        self.sb.setRange(0, 0)
        self.bar.bind(self.sb)
        pump(20)
        self.assertFalse(self.bar.isVisible())
        self.sb.setRange(0, 500)
        pump(20)
        self.assertTrue(self.bar.isVisible())
        self.assertFalse(self.bar.isHidden())

    def test_hides_again_when_content_shrinks(self):
        self.sb.setRange(0, 500)
        self.sb.setValue(200)
        self.bar.bind(self.sb)
        pump(20)
        self.assertTrue(self.bar.isVisible())
        self.sb.setRange(0, 0)
        pump(20)
        self.assertFalse(self.bar.isVisible())


class ScrollRefreshTests(_Base):
    """滚动后自己刷新：目标当场变、显示值缓动追上、往回退立刻跟上。"""

    def test_scrolling_drives_fraction_and_paint(self):
        self.sb.setRange(0, 1000)
        self.bar.bind(self.sb)
        self.settle()
        self.assertAlmostEqual(self.bar.fill_width(), 0.0, places=3)
        self.sb.setValue(500)
        self.assertAlmostEqual(self.bar.fraction(), 0.5, places=6)  # 目标立刻到
        self.assertTrue(self.bar.is_animating())                    # 显示值开始追
        pump(30)
        self.assertGreater(self.bar.shown_fraction(), 0.0)
        self.settle()
        self.assertAlmostEqual(self.bar.shown_fraction(), 0.5, places=3)
        self.assertAlmostEqual(self.bar.fill_width(), BAR_W * 0.5, delta=2.0)

    def test_rewind_snaps_down_immediately(self):
        self.sb.setRange(0, 1000)
        self.bar.bind(self.sb)
        self.sb.setValue(900)
        self.settle()
        self.assertGreater(self.bar.shown_fraction(), 0.7)
        self.sb.setValue(100)                 # 重置/取消：不要慢慢缩回去
        self.assertLessEqual(self.bar.shown_fraction(), self.bar.fraction() + 1e-9)
        self.assertAlmostEqual(self.bar.shown_fraction(), 0.1, places=3)

    def test_default_idle_window_then_stop(self):
        """默认的 0.9s 高光窗口过去后也一定停表（别让默认值把 CPU 占住）。"""
        self.sb.setRange(0, 1000)
        self.sb.setValue(500)
        self.bar.bind(self.sb)
        self.assertTrue(self.bar.is_animating())
        self.settle(1600)
        self.assertFalse(self.bar.is_animating())
        self.assertAlmostEqual(self.bar.shown_fraction(), 0.5, places=3)

    def test_painted_fill_matches_fraction(self):
        self.sb.setRange(0, 1000)
        self.bar.bind(self.sb)
        self.sb.setValue(400)
        self.settle()
        self.assertAlmostEqual(self.bar.shown_fraction(), 0.4, places=3)
        img = grab(self.bar)
        half = int(self.bar.shown_fraction() * BAR_W)
        track, c0, _c1 = self.bar._colors()
        # 填充段里：是蓝色渐变（蓝通道大于红），不是轨道色
        r, _g, b, a = argb(img, half - 6, self.bar.height() // 2)
        self.assertEqual(a, 255)
        self.assertGreater(b, r + 20)
        # 填充段外：就是轨道色
        tr, tg, tb, ta = argb(img, min(BAR_W - 3, half + 8), self.bar.height() // 2)
        self.assertEqual(ta, 255)
        self.assertEqual((tr, tg, tb), (track.red(), track.green(), track.blue()))


class ThemeTests(_Base):
    """主题切换：轨道和渐变都按新主题重画。"""

    def test_track_and_fill_follow_theme(self):
        self.sb.setRange(0, 0)
        self.bar.bind(self.sb)
        self.settle()
        y = self.bar.height() // 2
        img = grab(self.bar)
        light_fill = argb(img, 12, y)
        self.assertEqual(light_fill[3], 255)
        self.assertGreater(light_fill[2], light_fill[0] + 20)

        self.bar.set_theme(DARK)
        pump(20)
        img = grab(self.bar)
        dark_fill = argb(img, 12, y)
        self.assertNotEqual(light_fill[:3], dark_fill[:3])
        self.assertGreater(dark_fill[2], dark_fill[0] + 20)   # 还是蓝的，只是换了一套

    def test_gradient_runs_left_dark_to_right_light(self):
        self.sb.setRange(0, 0)
        self.bar.bind(self.sb)
        self.settle()
        y = self.bar.height() // 2
        img = grab(self.bar)
        left = argb(img, 2, y)
        right = argb(img, BAR_W - 3, y)
        self.assertLess(sum(left[:3]), sum(right[:3]))        # 左暗右亮（Tk 的 -22/+16）

    def test_highlight_brightens_the_fill(self):
        self.sb.setRange(0, 1000)
        self.sb.setValue(600)
        self.bar.bind(self.sb)
        self.settle()
        y = self.bar.height() // 2
        self.bar._flow = 0.0
        self.bar.update()
        pump(20)
        base = argb(grab(self.bar), int(BAR_W * 0.3), y)
        self.bar._flow = 0.5                   # 高光扫到当中
        self.bar.update()
        pump(20)
        lit = argb(grab(self.bar), int(BAR_W * 0.3), y)
        self.assertGreater(sum(lit[:3]), sum(base[:3]))


class AnimationTests(_Base):
    """节拍：滚动时排帧，静止后停表，特效关闭时不排帧。"""

    flow_idle = 0.05

    def test_frames_run_while_scrolling_and_stop_when_idle(self):
        self.sb.setRange(0, 1000)
        self.bar.bind(self.sb)
        self.sb.setValue(500)
        self.assertTrue(self.bar.is_animating())
        self.settle(600)
        self.assertFalse(self.bar.is_animating())        # 静止了就别空转
        self.assertAlmostEqual(self.bar.shown_fraction(), 0.5, places=3)
        before = self.bar.flow_phase()
        pump(60)
        self.assertAlmostEqual(self.bar.flow_phase(), before, places=6)  # 相位冻住

    def test_new_scroll_restarts_the_clock(self):
        self.sb.setRange(0, 1000)
        self.bar.bind(self.sb)
        self.sb.setValue(200)
        self.settle(600)
        self.assertFalse(self.bar.is_animating())
        self.sb.setValue(260)
        self.assertTrue(self.bar.is_animating())

    def test_full_bar_does_not_flow(self):
        self.sb.setRange(0, 1000)
        self.sb.setValue(1000)
        self.bar.bind(self.sb)
        self.settle(600)
        self.assertFalse(self.bar.is_animating())
        self.assertEqual(self.bar.flow_phase(), 0.0)

    def test_anim_scale_off_snaps_without_frames(self):
        fx.set_level("off")
        self.sb.setRange(0, 1000)
        self.sb.setValue(300)
        self.bar.bind(self.sb)
        self.assertEqual(self.bar.shown_fraction(), 0.3)   # 直接到位
        self.assertFalse(self.bar.is_animating())
        pole = QtWidgets.QScrollBar(QtCore.Qt.Vertical)    # 空滚动条上也不该转
        pole.setRange(0, 0)
        self.assertFalse(self.bar.is_animating())
        pole.deleteLater()

    def test_hidden_widget_stops_frames(self):
        self.sb.setRange(0, 1000)
        self.sb.setValue(500)
        self.bar.bind(self.sb)
        self.assertTrue(self.bar.is_animating())
        self.host.hide()
        pump(20)
        self.assertFalse(self.bar.is_animating())
        self.host.show()
        pump(20)


class GeometryTests(_Base):
    """尺寸、最短圆头、圆角、不吃鼠标。"""

    def test_height_and_size_policy(self):
        self.assertEqual(self.bar.height(), 6)
        self.assertEqual(self.bar.sizePolicy().verticalPolicy(),
                         QtWidgets.QSizePolicy.Fixed)
        self.assertTrue(self.bar.testAttribute(QtCore.Qt.WA_TransparentForMouseEvents))

    def test_fill_keeps_a_full_round_head(self):
        self.sb.setRange(0, 1000)
        self.sb.setValue(5)                   # 比例 0.005 → 按比例只有 1.5px
        self.bar.bind(self.sb)
        self.settle()
        self.assertGreater(self.bar.fill_width(), 0.0)
        self.assertAlmostEqual(self.bar.fill_width(), 6.0, places=3)

    def test_rounded_track_corners_fall_outside_the_capsule(self):
        box = QtWidgets.QTextEdit()           # 空清单：比例 0，只剩轨道
        box.setPlainText("")
        self.sb.setRange(0, 0)
        self.bar.bind(self.sb, box)
        self.settle()
        img = grab(self.bar)
        track, _c0, _c1 = self.bar._colors()
        corner = argb(img, 0, 0)
        edge = argb(img, 2, self.bar.height() // 2)
        self.assertNotEqual(corner[:3], (track.red(), track.green(), track.blue()))
        self.assertEqual(edge[:3], (track.red(), track.green(), track.blue()))
        self.assertEqual(edge[3], 255)
        box.deleteLater()


class RealTextEditTests(unittest.TestCase):
    """真文本框：接上 QTextEdit 自己的 verticalScrollBar()（就是接线代码那两行的样子）。"""

    def setUp(self):
        self._level = fx.current()
        fx.set_level("standard")
        self.box = QtWidgets.QTextEdit()
        self.box.resize(200, 80)
        self.bar = ListProgress(LIGHT, None, flow_idle=0.05)
        self.host = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(self.host)
        v.setContentsMargins(6, 6, 6, 6)
        v.addWidget(self.box)
        v.addWidget(self.bar)
        self.host.resize(260, 160)
        self.host.show()
        pump(30)

    def tearDown(self):
        fx.set_level(self._level)
        self.host.close()
        self.host.deleteLater()
        pump(10)

    def test_follows_the_textbox_scrollbar(self):
        self.box.setPlainText("\n".join("mod_%d.jar" % i for i in range(200)))
        pump(40)
        sb = self.box.verticalScrollBar()
        self.bar.bind(sb, self.box)
        sb.setValue(sb.minimum())
        pump(400)
        self.assertAlmostEqual(self.bar.fraction(), 0.0, places=6)
        sb.setValue(sb.maximum())
        pump(400)
        self.assertAlmostEqual(self.bar.fraction(), 1.0, places=6)
        self.assertAlmostEqual(self.bar.shown_fraction(), 1.0, places=3)
        self.assertFalse(self.bar.is_animating())

    def test_short_text_is_full_bar_and_visible(self):
        self.box.setPlainText("a.jar\nb.jar")
        pump(40)
        sb = self.box.verticalScrollBar()
        self.assertEqual(sb.maximum(), 0)
        self.bar.bind(sb, self.box)
        pump(400)
        self.assertAlmostEqual(self.bar.fraction(), 1.0, places=6)
        self.assertTrue(self.bar.isVisible())
        self.assertAlmostEqual(self.bar.fill_width(), float(self.bar.width()), places=3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
