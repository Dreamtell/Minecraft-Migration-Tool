"""Qt 延迟图用离线样本验收，不发起网络请求。"""
from collections import deque
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["MCTOOL_LANG"] = "zh"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))
from _testcfg import install_qt_autorelease, use_temp_config

CFG = use_temp_config("qt-net-chart-")
install_qt_autorelease()

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtTest import QTest
from ui import mw_net
from ui.qt_data_colors import ink
from ui.qt_main import fonts
from ui.qt_main.net_float import NetChartDialog
from utils.theme import DARK_THEME, LIGHT_THEME

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
# Windows 离屏插件有时没有字体，方框占位的宽度无法验证实际布局。
if sys.platform == "win32" and not QtGui.QFontDatabase.families():
    for name in ("msyh.ttc", "msyhbd.ttc"):
        QtGui.QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts" / name))
fonts.install(APP)
MOD, CURSE = mw_net.hosts()


class LatencyTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000.
        self.samples = deque([(960., {MOD: 2200, CURSE: 209}),
                              (980., {MOD: 100, CURSE: 151}),
                              (985., {MOD: None, CURSE: 190}),
                              (990., {MOD: 144, CURSE: 207}),
                              (995., {MOD: 158, CURSE: None})], maxlen=24)
        self.enterContext(patch.object(mw_net, "_rtt", self.samples))
        self.elapsed = 0.
        clock = SimpleNamespace(time=lambda: self.now, perf_counter=lambda: self.now + self.elapsed)
        self.enterContext(patch("ui.qt_main.net_float.time", clock))
        self.dialog = NetChartDialog(None, DARK_THEME)
        self.addCleanup(self.dialog.deleteLater)
        self.addCleanup(self.dialog.close)
        self.dialog.show()
        APP.processEvents()
        self.chart = self.dialog.chart

    def test_snapshot_keeps_failed_probes_and_does_not_change_legacy_series(self):
        rows = mw_net.rtt_samples()
        self.assertIsNone(rows[-1][1][CURSE])
        rows[-1][1][MOD] = 5000
        self.assertEqual(mw_net.rtt_series()[MOD][-1][1], 158)
        self.assertEqual(mw_net.rtt_series()[CURSE][-1][0], 990.)
        self.assertEqual(mw_net.rtt_history()[-1][2:], (1, 2))

    def test_stats_and_lines_use_the_same_attempts(self):
        self.assertEqual(self.dialog.cards[CURSE].current.text(), "未连通")
        self.assertEqual(self.dialog.cards[CURSE].peak.text(), "209 ms")
        self.assertEqual(self.dialog.cards[MOD].peak.text(), "2200 ms")
        bar = self.dialog.range_bar
        QTest.mouseClick(bar, QtCore.Qt.LeftButton, pos=QtCore.QPoint(bar.width() // 6, bar.height() // 2))
        self.assertEqual(self.chart.window_s, 30)
        self.assertEqual(self.dialog.cards[MOD].peak.text(), "158 ms")
        self.assertEqual(self.dialog.cards[MOD].average.text(), "134 ms")
        runs = list(self.chart.runs(MOD))
        self.assertEqual(runs, [[(980., 100)], [(990., 144), (995., 158)]])
        self.assertIsNone(self.chart.samples[-1][1][CURSE])

    def test_latency_grades_follow_displayed_values_and_theme(self):
        card = self.dialog.cards[MOD]
        for theme in (LIGHT_THEME, DARK_THEME):
            self.dialog.set_theme(theme)
            APP.processEvents()
            for field, grade in ((card.current, "warn"), (card.average, "bad"), (card.peak, "bad"),
                                 (self.dialog.cards[CURSE].current, "bad")):
                self.assertEqual(field.palette().color(QtGui.QPalette.WindowText).name(), ink(theme, grade))
        self.samples.clear()
        self.samples.extend([(999., {MOD: 149, CURSE: None}), (1000., {MOD: 150, CURSE: 499})])
        self.dialog._tick()
        self.assertEqual(card.average.text(), "150 ms")
        self.assertEqual(card.average.property("grade"), "warn")
        self.samples.append((1000., {MOD: 149, CURSE: 500}))
        self.dialog._tick()
        self.assertEqual(card.current.property("grade"), "good")
        self.assertEqual(self.dialog.cards[CURSE].current.property("grade"), "bad")
        self.now += 15
        self.dialog._tick()
        self.assertEqual(card.current.text(), "等待探测")
        self.assertEqual(card.current.property("grade"), "")

    def test_long_gaps_split_lines_and_range_changes_use_one_snapshot(self):
        self.samples.append((1100., {MOD: 5000, CURSE: 5000}))
        with patch.object(mw_net, "rtt_samples", wraps=mw_net.rtt_samples) as snapshot:
            self.dialog.range_bar.setValue(60, emit=True)
            snapshot.assert_called_once_with()
        self.assertEqual(self.chart.samples[-1][0], 995.)
        self.assertEqual(self.dialog.cards[MOD].current.text(), "158")
        self.assertEqual([len(run) for run in self.chart.runs(CURSE)], [1, 3])
        self.assertEqual([len(run) for run in self.chart.runs(MOD)], [1, 1, 2])

    def test_hover_snaps_to_one_real_probe_and_skips_empty_space(self):
        plot = self.chart.plot_rect()

        def hit(stamp):
            x = plot.left() + (stamp - 960.) * plot.width() / self.chart.window_s
            return self.chart.probe_at(QtCore.QPointF(x, plot.center().y()))

        self.assertEqual(hit(985.6), self.samples[2])
        self.assertIsNone(hit(900.))
        self.assertIsNone(hit(970.))
        self.assertIsNone(self.chart.probe_at(QtCore.QPointF(plot.center().x(), 0)))
        self.now += 30
        self.dialog._tick()
        self.assertEqual(self.dialog.cards[MOD].current.text(), "等待探测")

    def test_mouse_tracking_follows_samples_and_clears_on_leave(self):
        plot = self.chart.plot_rect()
        handle = self.dialog.windowHandle()
        for stamp, row in self.samples:
            x = plot.left() + (stamp - 960.) * plot.width() / self.chart.window_s
            point = QtCore.QPointF(x, plot.center().y()).toPoint()
            QTest.mouseMove(handle, self.chart.mapTo(self.dialog, point))
            self.assertEqual(self.chart.probe_at(self.chart._hover), (stamp, row))
            self.assertFalse(self.chart.grab().isNull())
        QTest.mouseMove(handle, self.dialog.title.geometry().center())
        self.assertIsNone(self.chart._hover)

    def test_first_probe_grows_from_zero_and_empty_future_has_no_hover(self):
        self.samples.clear()
        self.dialog._tick()
        APP.processEvents()
        empty_rect = self.chart.geometry()
        self.samples.append((self.now, {MOD: 110, CURSE: 190}))
        self.dialog._tick()
        APP.processEvents()
        self.assertEqual(self.chart.geometry(), empty_rect)
        chart = self.chart
        plot = chart.plot_rect()
        self.assertAlmostEqual(chart._front(plot), plot.left())
        self.assertIsNone(chart.probe_at(plot.center()))
        self.assertEqual(chart.probe_at(plot.topLeft()), self.samples[0])
        self.elapsed = 2
        chart._advance()
        self.assertAlmostEqual(chart._front(plot), plot.left() + plot.width() * 2 / 120)
        self.assertAlmostEqual(chart._x(plot, self.now), plot.left())
        self.assertIsNone(chart.probe_at(QtCore.QPointF(chart._front(plot) + 2, plot.center().y())))
        self.assertIsNone(chart.probe_at(plot.topRight()))

    def test_first_point_stays_put_until_full_then_scrolls_without_a_jump(self):
        self.dialog.range_bar.setValue(60, emit=True)
        chart = self.chart
        plot = chart.plot_rect()
        self.assertEqual(chart._left_time(), 960.)
        for elapsed in (0., 10., 19.999, 20., 20.001, 21.):
            self.elapsed = elapsed
            chart._advance()
            self.assertAlmostEqual(chart._x(plot, 960.),
                                   plot.left() - max(0., elapsed - 20) / 60 * plot.width())
            self.assertAlmostEqual(chart._front(plot),
                                   plot.left() + min(60., 40 + elapsed) / 60 * plot.width())
            self.assertFalse(chart.grab().isNull())
        self.now += self.elapsed
        self.elapsed = 0.
        self.dialog.range_bar.setValue(120, emit=True)
        self.assertEqual(chart._x(plot, 960.), plot.left())
        self.dialog.range_bar.setValue(30, emit=True)
        self.assertEqual(chart._front(plot), plot.right())

    def test_first_probe_after_idle_starts_left_and_wider_range_keeps_history(self):
        chart = self.chart
        plot = chart.plot_rect()
        self.now = 1035.
        self.samples.append((self.now, {MOD: 103, CURSE: 147}))
        self.dialog._tick()
        chart._advance()
        self.dialog.range_bar.setValue(30, emit=True)
        self.assertAlmostEqual(chart._front(plot), plot.left())
        self.dialog.range_bar.setValue(120, emit=True)
        self.assertAlmostEqual(chart._x(plot, 960.), plot.left())
        self.assertAlmostEqual(chart._front(plot), plot.left() + 75 * plot.width() / 120)
        self.now += 130.
        self.dialog._tick()
        self.assertFalse(chart.samples)
        self.samples.append((self.now, {MOD: 106, CURSE: 150}))
        self.dialog._tick()
        self.assertAlmostEqual(chart._front(plot), plot.left())
        self.assertIsNone(chart.probe_at(plot.center()))

    def test_hover_fades_tracks_curve_reverses_and_exits(self):
        chart = self.chart
        plot = chart.plot_rect()

        def move(stamp):
            point = QtCore.QPointF(chart._x(plot, stamp), plot.center().y()).toPoint()
            QTest.mouseMove(self.dialog.windowHandle(), chart.mapTo(self.dialog, point))

        def advance(elapsed):
            self.elapsed = elapsed
            chart._advance()
            chart.grab()

        move(990.)
        advance(.04)
        self.assertGreater(chart._opacity.value, 0.)
        self.assertLess(chart._opacity.value, 1.)
        advance(.15)
        self.assertEqual(chart._opacity.value, 1.)
        start = chart._focus.value
        self.assertAlmostEqual(start, chart._x(plot, 990.), delta=.5)
        move(995.)
        advance(.19)
        mid = chart._focus.value
        self.assertGreater(mid, start)
        self.assertLess(mid, chart._x(plot, 995.))
        self.assertEqual(chart._tip, self.samples[-1])
        t = 960. + (mid - plot.left()) * chart.window_s / plot.width()
        self.assertIsNone(chart._marker_y(CURSE, t))
        self.assertLess(chart._marker_y(MOD, t), chart._y(plot, MOD, 990., 144))
        self.assertGreater(chart._marker_y(MOD, t), chart._y(plot, MOD, 995., 158))
        move(990.)
        self.assertEqual(chart._focus.value, mid)
        advance(.23)
        self.assertLess(chart._focus.value, mid)
        self.assertGreater(chart._focus.value, start)
        APP.sendEvent(chart, QtCore.QEvent(QtCore.QEvent.Leave))
        advance(.27)
        self.assertGreater(chart._opacity.value, 0.)
        self.assertLess(chart._opacity.value, 1.)
        advance(.45)
        self.assertIsNone(chart._tip)
        self.assertEqual(chart._opacity.value, 0.)

    def test_pointer_moves_between_samples_even_with_repeated_retargeting(self):
        self.dialog.range_bar.setValue(30, emit=True)
        chart = self.chart
        plot = chart.plot_rect()
        points = []
        for i in range(25):
            self.elapsed = i / 144
            x = chart._x(plot, 990. + 2. * i / 24)
            chart._hover = QtCore.QPointF(x, plot.center().y())
            chart._advance()
            self.assertEqual(chart._tip, self.samples[-2])
            points.append(chart._focus.value)
        self.assertTrue(all(b > a for a, b in zip(points[1:], points[2:])))
        self.assertLess(points[-1], x)
        self.elapsed += .16
        chart._advance()
        self.assertAlmostEqual(chart._focus.value, x)

    def test_tooltip_moves_across_edges_and_reuses_the_same_reading(self):
        self.samples.insert(1, (972., {MOD: 105, CURSE: 120}))
        self.dialog.range_bar.setValue(30, emit=True)
        chart = self.chart
        plot = chart.plot_rect()

        def hover(stamp, elapsed):
            self.elapsed = elapsed
            chart._hover = QtCore.QPointF(chart._x(plot, stamp), plot.center().y())
            chart._advance()
            chart.grab()

        hover(972., 0.)
        hover(972., .15)
        self.assertEqual(chart._side.value, 0.)
        image, width = chart._tip_image
        hover(973., .18)
        self.assertEqual(image.cacheKey(), chart._tip_image[0].cacheKey())
        hover(995., .2)
        hover(995., .24)
        self.assertGreater(chart._side.value, 0.)
        self.assertLess(chart._side.value, 1.)
        hover(995., .36)
        self.assertEqual(chart._side.value, 1.)
        self.assertEqual(width, chart._tip_image[1])
        self.assertNotEqual(image.cacheKey(), chart._tip_image[0].cacheKey())
        hover(985., .38)
        self.assertEqual(chart._side.target, 1.)  # 回到绘图区中央时不反复翻转
        hover(972., .40)
        hover(972., .55)
        self.assertEqual(chart._side.value, 0.)
        before = chart._tip_image[0].cacheKey()
        self.dialog.set_theme(LIGHT_THEME)
        chart.grab()
        self.assertNotEqual(before, chart._tip_image[0].cacheKey())

    def test_hover_with_effects_off_and_range_change(self):
        chart = self.chart
        plot = chart.plot_rect()
        with patch("ui.qt_main.net_float.fx.anim_scale", return_value=0):
            chart._hover = QtCore.QPointF(chart._x(plot, 990.), plot.center().y())
            chart._advance()
            self.assertEqual(chart._focus.value, chart._hover.x())
            self.assertEqual(chart._opacity.value, 1.)
            chart._hover = None
            chart._advance()
            self.assertIsNone(chart._tip)
        chart._hover = QtCore.QPointF(chart._x(plot, 995.), plot.center().y())
        chart._advance()
        self.dialog.range_bar.setValue(30, emit=True)
        self.assertIsNone(chart._tip)
        self.assertIsNone(chart._hover)

    def test_frames_follow_the_display_without_rereading_history(self):
        self.dialog.range_bar.setValue(30, emit=True)  # 40 秒历史已填满 30 秒，测试滚动阶段。
        chart = self.chart
        plot = chart.plot_rect()
        start = chart._x(plot, 980.)
        before = chart.grab().toImage()
        layer = chart._layer.cacheKey()
        self.assertTrue(chart._frames.isActive())
        with patch("utils.anim.refresh_hz", return_value=144), patch.object(mw_net, "rtt_samples") as read:
            self.elapsed = 1 / 144
            chart._frames.timeout.emit()
            self.assertEqual(chart._frames.interval(), round(1000 / 144))
            step = start - chart._x(plot, 980.)
            self.assertAlmostEqual(step, plot.width() / (144 * chart.window_s))
            self.assertLess(step, 1.)
            self.assertNotEqual(chart.grab().toImage(), before)
            self.assertEqual(chart._layer.cacheKey(), layer)
            self.elapsed = .825
            chart._frames.timeout.emit()
            self.assertAlmostEqual(start - chart._x(plot, 980.), plot.width() * .825 / chart.window_s)
            read.assert_not_called()

    def test_spike_and_scale_ease_together_without_changing_probe_values(self):
        self.dialog.range_bar.setValue(30, emit=True)
        plot = self.chart.plot_rect()
        y = self.chart._y
        previous = y(plot, MOD, 995., 158)
        self.samples.append((self.now, {MOD: 1900, CURSE: 125}))
        self.dialog._tick()
        self.assertEqual(self.dialog.cards[MOD].current.text(), "1900")
        self.assertEqual(self.chart.samples[-1][1][MOD], 1900)
        self.assertAlmostEqual(y(plot, MOD, self.now, 1900), previous)
        heights = []
        for step in range(11):
            self.elapsed = self.chart._duration * step / 10
            self.chart._advance()
            heights.append(y(plot, MOD, self.now, 1900))
            self.assertFalse(self.chart.grab().isNull())
        self.assertTrue(all(a > b for a, b in zip(heights, heights[1:])))
        self.assertGreater(heights[-1], plot.top())
        self.assertAlmostEqual(heights[-1], plot.bottom() - plot.height() * 1900 / self.chart._cap)
        self.assertEqual(self.chart.samples[-1][1][MOD], 1900)

    def test_ring_buffer_eviction_clips_the_left_segment_without_counting_it(self):
        self.samples.clear()
        self.samples.extend((882.5 + i * 5, {MOD: 100 + i, CURSE: 140}) for i in range(24))
        self.dialog._tick()
        self.now = 1002.6
        self.samples.append((1002.5, {MOD: 124, CURSE: 140}))
        self.dialog._tick()
        self.chart._advance()
        self.assertEqual(self.chart.samples, list(self.samples))
        run = next(self.chart.runs(MOD, include_prefix=True))
        self.assertEqual(run[:2], [(882.5, 100), (887.5, 101)])
        plot = self.chart.plot_rect()
        self.assertLess(self.chart._x(plot, run[0][0]), plot.left())
        self.assertGreater(self.chart._x(plot, run[1][0]), plot.left())
        self.assertIsNone(self.chart.probe_at(plot.topLeft()))
        self.assertEqual(self.dialog.stats.text(), "24 次探测")

    def test_disconnected_probe_does_not_tween_from_a_stale_value(self):
        self.samples.append((self.now, {MOD: None, CURSE: 110}))
        self.dialog._tick()
        plot = self.chart.plot_rect()
        self.assertEqual(self.dialog.cards[MOD].current.text(), "未连通")
        self.assertEqual(list(self.chart.runs(CURSE))[-1], [(self.now, 110)])
        self.assertEqual(self.chart._y(plot, CURSE, self.now, 110),
                         plot.bottom() - plot.height() * (110 / self.chart._cap))

    def test_new_peak_after_a_long_gap_stays_inside_the_plot(self):
        self.dialog.range_bar.setValue(30, emit=True)
        self.now += 9
        self.samples.append((self.now, {MOD: 2600, CURSE: 85}))
        self.dialog._tick()
        plot = self.chart.plot_rect()
        for elapsed in (0., .1, .2, .4, 4.5):
            self.elapsed = elapsed
            self.chart._advance()
            y = self.chart._y(plot, MOD, self.now, 2600)
            self.assertGreater(y, plot.top())
            self.assertLess(y, plot.bottom())
            for dx in (-4, 0, 4):
                pos = QtCore.QPointF(plot.right() + dx, y)
                self.assertEqual(self.chart.probe_at(pos), self.samples[-1])
            self.assertIsNone(self.chart.probe_at(QtCore.QPointF(plot.right() + 12, y)))
        self.assertEqual(list(self.chart.runs(MOD))[-1], [(self.now, 2600)])

    def test_motion_disabled_and_theme_change_replace_the_data_layer(self):
        self.assertEqual(self.chart.grab().toImage().pixelColor(0, 0).name(), self.chart.colors["bg"])
        layer = self.chart._layer.cacheKey()
        self.dialog.set_theme(LIGHT_THEME)
        self.assertEqual(self.chart.grab().toImage().pixelColor(0, 0).name(), self.chart.colors["bg"])
        self.assertNotEqual(self.chart._layer.cacheKey(), layer)
        with patch("ui.qt_main.net_float.fx.anim_scale", return_value=0):
            self.samples.append((self.now, {MOD: 2800, CURSE: 175}))
            self.dialog._tick()
        self.assertEqual(self.chart._phase, 1.)
        self.assertEqual(self.dialog.cards[MOD].current.text(), "2800")

    def test_hidden_timer_stops_and_reopen_reloads_history(self):
        self.assertTrue(self.dialog._timer.isActive())
        self.dialog.hide()
        self.assertFalse(self.dialog._timer.isActive())
        self.assertFalse(self.chart._frames.isActive())
        self.samples.append((self.now, {MOD: 99, CURSE: 180}))
        self.dialog.set_theme(LIGHT_THEME)
        self.dialog.show()
        APP.processEvents()
        self.assertTrue(self.dialog._timer.isActive())
        self.assertTrue(self.chart._frames.isActive())
        self.assertEqual(self.chart._phase, 1.)
        self.assertEqual(self.dialog.cards[MOD].current.text(), "99")
        self.assertEqual(self.dialog.cards[CURSE].current.text(), "180")
        self.dialog.close()
        self.assertFalse(self.dialog._timer.isActive())
        self.assertFalse(self.chart._frames.isActive())

    def test_empty_disconnected_and_expired_samples(self):
        self.samples.clear()
        self.dialog._tick()
        self.assertFalse(self.chart.samples)
        self.assertFalse(self.chart._frames.isActive())
        self.assertEqual(self.dialog.cards[MOD].current.text(), "等待探测")
        self.assertEqual(self.chart.grab().toImage().pixelColor(0, 0).name(), self.chart.colors["bg"])
        self.samples.append((self.now, {MOD: None, CURSE: None}))
        self.dialog._tick()
        self.assertFalse(list(self.chart.runs(MOD)))
        self.assertFalse(self.chart._frames.isActive())
        self.assertEqual(self.dialog.cards[MOD].current.text(), "未连通")
        self.assertEqual(self.dialog.cards[MOD].average.text(), "—")
        self.assertFalse(self.dialog.grab().isNull())
        self.now += 121
        self.dialog._tick()
        self.assertFalse(self.chart.samples)

    def test_small_window_and_two_themes(self):
        self.samples.append((self.now, {MOD: 2999, CURSE: 2999}))
        self.dialog._tick()
        self.dialog.resize(520, 340)
        for theme in (DARK_THEME, LIGHT_THEME):
            self.dialog.set_theme(theme)
            APP.processEvents()
            self.assertLessEqual(self.dialog.width(), 520)
            self.assertLessEqual(self.dialog.height(), 340)
            self.assertGreater(self.chart.plot_rect().height(), 60)
            self.assertFalse(self.dialog.grab().isNull())
            for card in self.dialog.cards.values():
                for label in card.findChildren(QtWidgets.QLabel):
                    if label.isVisible():
                        self.assertGreaterEqual(label.width(), label.minimumSizeHint().width(), label.text())


if __name__ == "__main__":
    unittest.main()
