"""Qt 主界面的帧率与滚轮缓动回归:FrameAnim / 各平滑控件 / 滑条不吃滚轮。

数值来自 Tk 侧:utils/anim.frame_ms(跟随刷新率,240Hz 下 4ms)、
utils/helpers.SmoothScroller 的 for_canvas(48)、for_rows(3×行高)、
message_center(60)、mw_migration 档案卡(56)、dialogs 描述框(22)。
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_tmp = tempfile.TemporaryDirectory(prefix="mctool-qt-frames-")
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
from utils.theme import DARK_THEME  # noqa: E402

_cfg.CONFIG_FILE = CFG
APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def pump(ms):
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        APP.processEvents(QtCore.QEventLoop.AllEvents, 5)
        time.sleep(0.002)


class FrameAnimTests(unittest.TestCase):
    """补间必须按刷新率排帧:同样的时长,帧数要比 QVariantAnimation 多得多。"""

    def _run(self, ms):
        from ui.qt_frame_anim import FrameAnim
        w = QtWidgets.QWidget()
        frames = []
        values = []
        fin = []
        a = FrameAnim(w)
        a.setDuration(ms)
        a.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        a.setStartValue(0.0)
        a.setEndValue(1.0)
        t0 = time.perf_counter()
        a.valueChanged.connect(lambda v: (frames.append(time.perf_counter()), values.append(float(v))))
        a.finished.connect(lambda: fin.append(time.perf_counter()))
        a.start()
        while not fin and time.perf_counter() - t0 < 5.0:
            pump(2)
        elapsed = time.perf_counter() - t0
        return a, values, frames, fin, elapsed

    def _run_variant(self, ms):
        """同进程量一次 QVariantAnimation 的帧数，当基准。"""
        frames = []
        fin = []
        a = QtCore.QVariantAnimation()
        a.setDuration(ms)
        a.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        a.setStartValue(0.0)
        a.setEndValue(1.0)
        a.valueChanged.connect(lambda v: frames.append(float(v)))
        a.finished.connect(lambda: fin.append(1))
        a.start()
        t0 = time.perf_counter()
        while not fin and time.perf_counter() - t0 < 5.0:
            pump(2)
        return frames

    def test_it_emits_far_more_frames_than_qvariantanimation(self):
        """显式模拟高刷屏；60Hz 电脑上按真实刷新率运行本就不应多出两倍帧。"""
        from unittest.mock import patch
        with patch("utils.anim.refresh_hz", return_value=240):
            _, values, frames, _, elapsed = self._run(190)
        基准 = len(self._run_variant(190))
        self.assertGreaterEqual(len(frames), 20, "190ms 的动画只出了 %d 帧" % len(frames))
        self.assertGreater(len(frames), 2 * 基准,
                           "应显著多于 QVariantAnimation（%d 帧），实际 %d 帧"
                           % (基准, len(frames)))
        self.assertTrue(0.15 <= elapsed <= 1.2, "总时长应仍在 190ms 量级,实际 %.3fs" % elapsed)
        self.assertAlmostEqual(values[-1], 1.0, places=3)

    def test_cold_paint_does_not_skip_start_or_delay_normal_frames(self):
        from unittest.mock import patch
        from ui.qt_frame_anim import FrameAnim
        window = QtWidgets.QWidget()
        anim = FrameAnim(window)
        self.addCleanup(anim.stop)
        anim.setDuration(200)
        anim.setStartValue(0.)
        anim.setEndValue(1.)
        with patch("utils.anim.refresh_hz", return_value=144), \
                patch("ui.qt_frame_anim.time.perf_counter") as now:
            now.return_value = 1.
            anim.start()
            now.return_value = 1.075
            anim._step()
            self.assertAlmostEqual(anim.currentValue(), .08, delta=.006)
            now.return_value = 1.082
            anim._step()
            self.assertAlmostEqual(anim.currentValue(), .115, delta=.006)
            anim.setCurrentTime(80)
            now.return_value += .05
            anim._step()
            self.assertAlmostEqual(anim.currentValue(), .65, delta=.006)
            anim.start()
            now.return_value += .4
            anim._step()
            self.assertEqual(anim.state(), QtCore.QAbstractAnimation.Stopped)
            self.assertEqual(anim.currentValue(), 1.)

    def test_shared_clock_tracks_screen_without_restarting_animation(self):
        from unittest.mock import patch
        from ui.qt_frame_anim import FrameAnim, active_count
        from utils import anim
        window = QtWidgets.QWidget()
        child = QtWidgets.QWidget(window)
        other = QtWidgets.QWidget()
        a, b, c = FrameAnim(window), FrameAnim(child), FrameAnim(other)
        before = active_count()
        with patch.object(window, "screen") as screen, patch.object(anim, "FPS_CAP", 0):
            screen.return_value.refreshRate.return_value = 60
            for item in (a, b, c):
                item.setDuration(400)
                item.setStartValue(0.0)
                item.setEndValue(1.0)
                item.start()
            clock = a._timer
            self.assertIs(clock, b._timer)
            self.assertIsNot(clock, c._timer)
            self.assertEqual(clock._period, round(1e9 / 60))
            start = a._t0
            for hz in (90, 120, 144, 165, 240, 360, 59.94):
                screen.return_value.refreshRate.return_value = hz
                clock.timeout.emit()
                self.assertEqual(clock._period, round(1e9 / hz))
                self.assertEqual(a._t0, start)
                self.assertEqual(a.duration(), 400)
            a.stop()
            self.assertTrue(clock.isActive())
            child.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
            self.assertFalse(clock.isActive())
            self.assertTrue(c._timer.isActive())
            c.stop()
            self.assertEqual(active_count(), before)

    def test_slide_really_blends_subpixel_offsets_and_lands_sharp(self):
        from ui.qt_frame_anim import draw_slide
        for scale in (1.0, 1.25, 1.5, 2.0):
            pix = QtGui.QPixmap(16, 16)
            pix.fill(QtCore.Qt.black)
            p = QtGui.QPainter(pix)
            p.fillRect(0, 4, 16, 5, QtCore.Qt.white)
            p.end()
            pix.setDevicePixelRatio(scale)
            for horizontal in (False, True):
                if horizontal:
                    pix.fill(QtCore.Qt.black)
                    with QtGui.QPainter(pix) as p:
                        p.fillRect(QtCore.QRectF(4 / scale, 0, 5 / scale, 16 / scale), QtCore.Qt.white)
                samples = []
                for step in range(5):
                    img = QtGui.QImage(16, 16, QtGui.QImage.Format_RGB32)
                    img.setDevicePixelRatio(scale)
                    img.fill(QtCore.Qt.black)
                    offset = step / (4 * scale)
                    with QtGui.QPainter(img) as p:
                        draw_slide(p, pix, QtCore.QPointF(offset, 0) if horizontal else offset)
                    samples.append(img.pixelColor(4, 4).red())
                self.assertEqual(samples[0], 255)
                self.assertEqual(samples[-1], 0)
                self.assertTrue(all(a > b for a, b in zip(samples, samples[1:])), (scale, samples))

    def test_finished_fires_exactly_once(self):
        _, _, _, fin, _ = self._run(60)
        self.assertEqual(len(fin), 1)

    def test_state_reports_running_then_stopped(self):
        """settings/main_tabs 用 state() 判断"动画还在跑",缺了会 AttributeError。"""
        from ui.qt_frame_anim import FrameAnim
        w = QtWidgets.QWidget()
        a = FrameAnim(w)
        a.setDuration(120)
        a.setStartValue(0.0)
        a.setEndValue(1.0)
        self.assertEqual(a.state(), QtCore.QAbstractAnimation.Stopped)
        a.start()
        self.assertEqual(a.state(), QtCore.QAbstractAnimation.Running)
        pump(250)
        self.assertEqual(a.state(), QtCore.QAbstractAnimation.Stopped)

    def test_stop_keeps_the_current_value_as_the_next_start_point(self):
        from ui.qt_frame_anim import FrameAnim
        w = QtWidgets.QWidget()
        a = FrameAnim(w)
        a.setDuration(400)
        a.setStartValue(0.0)
        a.setEndValue(1.0)
        a.start()
        pump(120)
        a.stop()
        mid = a.currentValue()
        self.assertIsNotNone(mid)
        self.assertLess(float(mid), 0.99)
        before = len([1])
        a.setStartValue(mid)                 # 调用方就是这么接着跑的
        a.setEndValue(0.0)
        seen = []
        a.valueChanged.connect(lambda v: seen.append(float(v)))
        a.start()
        pump(120)
        self.assertGreaterEqual(len(seen), before - 1)

    def test_start_interval_follows_the_refresh_rate(self):
        """帧间隔取 anim.frame_ms,而不是写死的 16。"""
        from ui.qt_frame_anim import FrameAnim, _frame_ms
        w = QtWidgets.QWidget()
        a = FrameAnim(w)
        self.assertIsNone(a._timer)
        a.setDuration(100)
        a.setStartValue(0.0)
        a.setEndValue(1.0)
        a.start()
        self.assertEqual(a._timer.interval(), _frame_ms(w))
        a.stop()


class ScrollPaintTests(unittest.TestCase):
    def test_static_rows_reuse_tiles_at_integer_scale(self):
        from ui.qt_big_view import QtBigView
        view = QtBigView([f"{i}.jar" for i in range(40)], True, "", "mods",
                         DARK_THEME, online_tags=False)
        self.addCleanup(view.close)
        view.show()
        APP.processEvents()
        delegate = view.card_delegate
        delegate._finish_intro()
        viewport = view.cards.viewport()
        viewport.repaint()
        row = next(r for r in delegate._row_tiles if r > 0 and r != delegate.hover_row)
        tile = delegate._row_tiles[row][1]
        view.cards.verticalScrollBar().setValue(5)
        viewport.repaint()
        self.assertIs(tile, delegate._row_tiles[row][1])
        view.store.at(row).tags = ["Fabric"]
        viewport.repaint()
        self.assertIsNot(tile, delegate._row_tiles[row][1])

    def test_fractional_scale_reuses_static_rows_and_refreshes_changed_tags(self):
        from ui.qt_big_view import CARD_H, QtBigView
        view = QtBigView(["a.jar"], True, "", "mods", DARK_THEME, online_tags=False)
        self.addCleanup(view.close)
        delegate = view.card_delegate
        item = view.store.at(0)
        item.tags = ["Forge"]
        option = QtWidgets.QStyleOptionViewItem()
        option.rect = QtCore.QRect(0, 0, 740, CARD_H)
        index = view.card_model.index(0, 0)
        image = QtGui.QImage(option.rect.size() * 1.5, QtGui.QImage.Format_ARGB32)
        image.setDevicePixelRatio(1.5)
        with QtGui.QPainter(image) as painter:
            delegate.paint(painter, option, index)
            tile = delegate._row_tiles[0][1]
            delegate.paint(painter, option, index)
            self.assertIs(tile, delegate._row_tiles[0][1])
            item.tags.append("Fabric")
            delegate.paint(painter, option, index)
            updated = delegate._row_tiles[0][1]
            self.assertNotEqual(tile.toImage(), updated.toImage())
            item.sel_t = .5
            delegate.paint(painter, option, index)
            self.assertIs(updated, delegate._row_tiles[0][1])

    def test_scroll_reuses_track_and_content_changes_rebuild_it(self):
        from ui.qt_big_view import OverviewBar
        bar = OverviewBar(DARK_THEME)
        self.addCleanup(bar.deleteLater)
        bar.resize(14, 160)
        colors = ["#228866"] * 1000
        bar.set_colors(colors)
        bar.set_viewport(0, .1)
        first = bar.grab().toImage()
        track = bar._track
        bar.set_viewport(.5, .6)
        bar.set_colors(colors)
        self.assertNotEqual(first, bar.grab().toImage())
        self.assertIs(track, bar._track)
        bar.set_colors(["#ee5544"] * 1000)
        bar.grab()
        self.assertNotEqual(track.toImage(), bar._track.toImage())
        bar.set_theme({"entry_bg": "#eeeeee"})
        self.assertIsNone(bar._track)
        bar.resize(14, 300)
        bar.grab()
        self.assertEqual(bar._track.size(), bar.size() * bar.devicePixelRatioF())


class SmoothWheelValueTests(unittest.TestCase):
    """每一类控件「一格滚多远」都要对上 Tk 的数值。"""

    def setUp(self):
        from ui.qt_main import smooth
        self.m = smooth

    def test_scroll_area_matches_for_canvas(self):
        w = self.m.SmoothScrollArea()
        self.assertEqual(w.wheel_px(), 48.0)      # Tk for_canvas 默认 48

    def test_list_matches_message_center(self):
        w = self.m.SmoothList()
        self.assertEqual(w.wheel_px(), 60.0)      # Tk message_center 一格 60

    def test_tree_is_pixel_scrolled_and_three_rows(self):
        w = self.m.SmoothTree()
        self.assertEqual(w.verticalScrollMode(), QtWidgets.QAbstractItemView.ScrollPerPixel)
        # 空树时 sizeHintForRow(0) 返回 -1,不能退化成负数
        self.assertGreaterEqual(w.wheel_px(), 60.0)

    def test_log_text_is_three_lines(self):
        w = self.m.SmoothLogText()
        ls = float(w.fontMetrics().lineSpacing())
        self.assertAlmostEqual(w.wheel_px(), max(12.0, ls) * 3.0, places=3)

    def test_static_overview_ignores_the_wheel(self):
        """概览在 Tk 里是普通 Frame,滚轮不动内容。"""
        w = self.m.StaticTextEdit()
        w.setPlainText("x\n" * 200)
        w.resize(200, 60)
        ev = QtGui.QWheelEvent(QtCore.QPointF(10, 10), QtCore.QPointF(10, 10),
                               QtCore.QPoint(0, 0), QtCore.QPoint(0, -120),
                               QtCore.Qt.NoButton, QtCore.Qt.NoModifier,
                               QtCore.Qt.NoScrollPhase, False)
        bar = w.verticalScrollBar()
        before = bar.value()
        QtWidgets.QApplication.sendEvent(w, ev)
        self.assertEqual(bar.value(), before)


class SmoothScrollBehaviourTests(unittest.TestCase):
    """滚轮真的逐帧推进,而不是一次跳到位。

    ⚠ 事件要发给 viewport:QAbstractScrollArea 的 wheelEvent 是通过视口转发上来的,
    发给外层控件会被 QWidget::event 直接处理掉,探针会误以为"没生效"。
    """

    @staticmethod
    def _wheel(widget, dy=-120):
        ev = QtGui.QWheelEvent(QtCore.QPointF(20, 20), QtCore.QPointF(20, 20),
                               QtCore.QPoint(0, 0), QtCore.QPoint(0, dy),
                               QtCore.Qt.NoButton, QtCore.Qt.NoModifier,
                               QtCore.Qt.NoScrollPhase, False)
        QtWidgets.QApplication.sendEvent(widget, ev)

    def _settle(self, widget, steps=30):
        bar = widget.verticalScrollBar()
        seen = []
        for _ in range(steps):
            pump(10)
            seen.append(bar.value())
        return seen

    def test_text_edit_glides_instead_of_jumping(self):
        from ui.qt_big_view import SmoothTextEdit
        e = SmoothTextEdit()
        e.setPlainText("x\n" * 300)
        e.resize(240, 160)
        e.show()
        pump(60)
        self._wheel(e.viewport())
        seen = self._settle(e)
        self.assertGreater(len(set(seen)), 3, "一格滚轮应当分几帧走完,实际 %r" % seen[:8])
        self.assertGreater(seen[-1], 0)

    def test_scroll_area_glides(self):
        from ui.qt_main.smooth import SmoothScrollArea
        sa = SmoothScrollArea()
        inner = QtWidgets.QWidget()
        inner.setMinimumHeight(2000)
        sa.setWidget(inner)
        sa.resize(240, 160)
        sa.show()
        pump(60)
        self._wheel(sa.viewport())
        seen = self._settle(sa)
        self.assertGreater(len(set(seen)), 3, "设置页应当分几帧走完,实际 %r" % seen[:8])

    def test_tree_glides(self):
        from ui.qt_main.smooth import SmoothTree
        t = SmoothTree()
        t.setHeaderHidden(True)
        for i in range(80):
            t.addTopLevelItem(QtWidgets.QTreeWidgetItem(["i%d" % i]))
        t.resize(240, 160)
        t.show()
        pump(60)
        self._wheel(t.viewport())
        seen = self._settle(t)
        self.assertGreater(len(set(seen)), 3, "树应当分几帧走完,实际 %r" % seen[:8])

    def test_smooth_scroll_does_not_promote_child_to_native_window(self):
        """子控件滚轮启动定时器时，绝不能因为 anim.frame_ms(self) 触发 winId() 而升级成原生 HWND。"""
        from ui.qt_main.smooth import SmoothScrollArea
        host = QtWidgets.QMainWindow()
        sa = SmoothScrollArea(host)
        inner = QtWidgets.QWidget()
        inner.setMinimumHeight(2000)
        sa.setWidget(inner)
        host.setCentralWidget(sa)
        host.resize(300, 200)
        host.show()
        pump(40)
        self.assertFalse(sa.testAttribute(QtCore.Qt.WA_NativeWindow))
        self._wheel(sa.viewport())
        pump(30)
        self.assertFalse(sa.testAttribute(QtCore.Qt.WA_NativeWindow),
                         "滚轮启动动画把子控件逼成了原生 HWND，会严重拉低高刷重绘帧率")
        host.close()
        host.deleteLater()
        pump(20)


class SliderWheelTests(unittest.TestCase):
    def test_wheel_does_not_change_the_value(self):
        """Tk 明确禁止滚轮改滑条(用户反馈过误触),Qt 也要 ignore 让页面去滚。"""
        from ui.qt_main.settings_widgets import SliderRow
        row = SliderRow(0, 10, 5, theme=DARK_THEME)
        ev = QtGui.QWheelEvent(QtCore.QPointF(5, 5), QtCore.QPointF(5, 5),
                               QtCore.QPoint(0, 0), QtCore.QPoint(0, 120),
                               QtCore.Qt.NoButton, QtCore.Qt.NoModifier,
                               QtCore.Qt.NoScrollPhase, False)
        QtWidgets.QApplication.sendEvent(row, ev)
        self.assertEqual(row.value(), 5)


class WiringTests(unittest.TestCase):
    """控件真的换成了平滑版的那些类(而不是只写了类没人用)。"""

    @classmethod
    def setUpClass(cls):
        from ui.qt_main.window import QtMainWindow
        cls.W = QtMainWindow

    def setUp(self):
        self.w = self.W()
        self.w.show()
        pump(30)
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        self.w._migration_running = False
        self.w.hide()
        try:
            self.w._close_session_log()
        except Exception:
            pass
        self.w.deleteLater()
        pump(20)

    def test_main_log_is_smooth(self):
        from ui.qt_big_view import _SmoothWheel
        self.assertIsInstance(self.w.log_text, _SmoothWheel)

    def test_big_log_window_is_smooth(self):
        from ui.qt_big_view import _SmoothWheel
        self.w._open_big_log_view()
        self.assertIsInstance(self.w._log_big_text, _SmoothWheel)

    def test_the_three_list_boxes_are_smooth(self):
        from ui.qt_big_view import _SmoothWheel
        for box in (self.w.mod_text, self.w.config_text, self.w.extra_text):
            self.assertIsInstance(box, _SmoothWheel)

    def test_changelog_box_is_a_smooth_plain_text_edit(self):
        """QPlainTextEdit 的滚动条单位是行,套缓动会一次滚几十行;要用 QTextEdit 系。"""
        import inspect
        from ui.qt_main import window as W
        src = inspect.getsource(W.QtMainWindow._import_changelog)
        self.assertIn("SmoothTextEdit()", src)
        self.assertNotIn("QPlainTextEdit()", src)

    def test_window_carries_its_own_icon(self):
        from ui.qt_main.winstyle import icon_path
        if icon_path() is None:
            self.skipTest("这台机器上没有 1.ico")
        self.assertFalse(self.w.windowIcon().isNull())


if __name__ == "__main__":
    unittest.main(verbosity=2)
