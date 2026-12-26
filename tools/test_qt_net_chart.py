"""Qt 延迟图用离线样本验收，不发起网络请求。"""
from collections import deque
import os
from pathlib import Path
import sys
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
        self.enterContext(patch("ui.qt_main.net_float.time.time", side_effect=lambda: self.now))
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
            x = plot.right() - (self.now - stamp) * plot.width() / self.chart.window_s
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
            x = plot.right() - (self.now - stamp) * plot.width() / self.chart.window_s
            point = QtCore.QPointF(x, plot.center().y()).toPoint()
            QTest.mouseMove(handle, self.chart.mapTo(self.dialog, point))
            self.assertEqual(self.chart.probe_at(self.chart._hover), (stamp, row))
            self.assertFalse(self.chart.grab().isNull())
        QTest.mouseMove(handle, self.dialog.title.geometry().center())
        self.assertIsNone(self.chart._hover)

    def test_hidden_timer_stops_and_reopen_reloads_history(self):
        self.assertTrue(self.dialog._timer.isActive())
        self.dialog.hide()
        self.assertFalse(self.dialog._timer.isActive())
        self.samples.append((self.now, {MOD: 99, CURSE: 180}))
        self.dialog.set_theme(LIGHT_THEME)
        self.dialog.show()
        APP.processEvents()
        self.assertTrue(self.dialog._timer.isActive())
        self.assertEqual(self.dialog.cards[MOD].current.text(), "99")
        self.assertEqual(self.dialog.cards[CURSE].current.text(), "180")
        self.dialog.close()
        self.assertFalse(self.dialog._timer.isActive())

    def test_empty_disconnected_and_expired_samples(self):
        self.samples.clear()
        self.dialog._tick()
        self.assertFalse(self.chart.samples)
        self.assertEqual(self.dialog.cards[MOD].current.text(), "等待探测")
        self.samples.append((self.now, {MOD: None, CURSE: None}))
        self.dialog._tick()
        self.assertFalse(list(self.chart.runs(MOD)))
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
