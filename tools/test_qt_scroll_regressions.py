"""Run separately: Qt must never be imported into the Tk application process."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Minecraft迁移工具'))
_temp=tempfile.TemporaryDirectory(prefix='mctool-qt-scroll-')
os.environ['MCTOOL_CONFIG']=str(Path(_temp.name)/'config.json')

from _testcfg import use_config as _use_config   # noqa: E402
from _testcfg import install_qt_autorelease  # noqa: E402
install_qt_autorelease()
_CFG_PATH = os.environ["MCTOOL_CONFIG"]


def setUpModule():                     # 全量跑时各模块各用各的临时配置
    _use_config(_CFG_PATH)
os.environ['MCTOOL_LANG']='zh'
os.environ['QT_QPA_PLATFORM']='offscreen'
Path(os.environ['MCTOOL_CONFIG']).write_text('{"language":"zh"}',encoding='utf-8')
from ui.qt_big_view import SmoothTextEdit, QtCore, QtGui, QtWidgets
from utils import anim


class QtScrollTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.holds=anim._hr_holders
        self.view=SmoothTextEdit()
        self.view.resize(500,300)
        self.view.setPlainText('\n'.join(str(n) for n in range(1000)))
        self.view.show()
        self.app.processEvents()
        self.view._sw_setup()
        self.view.verticalScrollBar().setValue(500)

    def tearDown(self):
        self.view.close()
        self.view.deleteLater()
        self.app.processEvents()
        self.assertEqual(anim._hr_holders,self.holds)

    def event(self,pixels=0,angle=0):
        return SimpleNamespace(pixelDelta=lambda:QtCore.QPoint(0,pixels),
                               angleDelta=lambda:QtCore.QPoint(0,angle),
                               accept=lambda:None,ignore=lambda:None)

    def test_video_compositor_yields_only_to_local_widget_scroll(self):
        from ui.qt_main.video_gl import VideoLayer

        def request(win, delay=None):
            flush = mock.Mock()
            flush.isActive.return_value = False
            compose = mock.Mock()
            layer = SimpleNamespace(isVisible=lambda: True, isValid=lambda: True,
                                    pending=False, window=lambda: win,
                                    _flush=flush, _request_composition=compose)
            VideoLayer.request_frame(layer)
            self.assertTrue(layer.pending)
            if delay is None:
                flush.start.assert_not_called()
                compose.assert_called_once_with()
            else:
                flush.start.assert_called_once_with(delay)
                compose.assert_not_called()

        # 原生子窗自己合成卡片，两个窗口都不应等候下一次 QWidget 绘制。
        widget = SimpleNamespace(isHidden=lambda: False)
        cards = SimpleNamespace(_sw_active=True, surface=SimpleNamespace(widget=widget))
        request(SimpleNamespace(cards=cards))
        request(SimpleNamespace())
        widget.isHidden = lambda: True
        request(SimpleNamespace(cards=cards), 6)
        for name in ("cards", "table", "mod_text", "config_text", "extra_text", "log_text"):
            with self.subTest(name=name):
                view = SimpleNamespace(_sw_active=True)
                win = SimpleNamespace(**{name: view})
                request(win, 6)
                view._sw_active = False
                request(win)

    def test_video_scroll_batches_only_indicator_paint_and_flushes_on_cancel(self):
        from ui.qt_big_view import SmoothCards, _CardScrollBar
        cards = SmoothCards()
        self.addCleanup(cards.deleteLater)
        bar = _CardScrollBar(cards)
        cards.setVerticalScrollBar(bar)
        bar.setRange(0, 1000)
        positions, drawn = [], []
        bar.valueChanged.connect(positions.append)
        bar.progressChanged.connect(lambda: drawn.append(bar.value()))
        bar.video = bar.quick_glide = True
        for n in (3, 8, 17):
            bar.setValue(n)
        self.assertEqual(positions, [3, 8, 17])
        self.assertEqual(drawn, [])
        bar.flush()
        bar.flush()
        self.assertEqual(drawn, [17])
        bar.setValue(25)
        cards._sw_cancel()
        self.assertEqual(drawn, [17, 25])
        self.assertFalse(bar.quick_glide)
        bar.setValue(30)
        self.assertEqual(drawn[-1], 30)

    def test_video_scroll_flushes_without_new_frames_and_drag_is_immediate(self):
        from ui.qt_big_view import _CardScrollBar
        bar = _CardScrollBar(self.view)
        drawn = []
        bar.progressChanged.connect(lambda: drawn.append(bar.value()))
        bar.video = bar.quick_glide = True
        bar.setValue(10)
        self.assertFalse(drawn)
        loop = QtCore.QEventLoop()
        bar.progressChanged.connect(loop.quit)
        QtCore.QTimer.singleShot(250, loop, loop.quit)
        loop.exec()
        self.assertEqual(drawn, [10])
        bar.setSliderDown(True)
        bar.setValue(15)
        self.assertEqual(drawn, [10, 15])
        bar.setSliderDown(False)
        bar.video = False
        bar.setValue(30)
        self.assertEqual(drawn, [10, 15, 30])

    def test_touchpad_direction_matches_wheel(self):
        self.view.wheelEvent(self.event(pixels=20))
        self.assertEqual(self.view.verticalScrollBar().value(),480)
        self.view.wheelEvent(self.event(angle=120))
        self.assertLess(self.view._sw_target,480)

    def test_frequent_wheel_events_do_not_restart_clock_or_timer(self):
        self.view.wheelEvent(self.event(angle=-120))
        old=self.view._sw_last
        timer_id=self.view._sw_timer.timerId()
        self.view.wheelEvent(self.event(angle=-15))
        self.assertEqual(self.view._sw_last,old)
        self.assertEqual(self.view._sw_timer.timerId(),timer_id)

    def test_card_hover_reuses_action_glyphs_at_the_same_scale_and_color(self):
        from ui.qt_big_view import CardDelegate
        from ui import qt_button_icons as icons
        with mock.patch.object(icons.time, 'perf_counter', return_value=1.0):
            for _, glyph in CardDelegate.ACTIONS:
                glyph = glyph.rstrip('\ufe0f')
                icon = icons._sprite(glyph, 25, '#222222')
                self.assertFalse(icon.isNull())
                key = icon.cacheKey()
                self.assertEqual(key, icons._sprite(glyph, 25, '#222222').cacheKey())
                self.assertNotEqual(key, icons._sprite(glyph, 25, '#ffffff').cacheKey())
                self.assertNotEqual(key, icons._sprite(glyph, 30, '#222222').cacheKey())

    def test_scroll_uses_current_screen_period_and_respects_cap_on_restart(self):
        with mock.patch.object(anim, 'refresh_hz', return_value=144) as refresh, \
                mock.patch.object(anim, 'FPS_CAP', 0):
            self.view.wheelEvent(self.event(angle=-120))
            timer = self.view._sw_timer
            refresh.assert_called_once_with(self.view)
            self.assertEqual(timer._period, round(1e9 / 144))
            target = self.view._sw_target
            refresh.return_value = 59.94
            self.view._sw_step()
            self.assertEqual(timer._period, round(1e9 / 59.94))
            self.assertEqual(self.view._sw_target, target)
            self.view._sw_cancel()
            refresh.return_value = 240
            anim.FPS_CAP = 165
            self.view.wheelEvent(self.event(angle=-120))
            self.assertEqual(timer._period, round(1e9 / 165))
            self.assertTrue(timer.isActive())

    def test_native_clock_keeps_fractional_deadlines_and_skips_missed_frames(self):
        from ui import qt_scroll_clock as clock
        notifier, kernel = mock.Mock(), mock.Mock()
        native = notifier, kernel, None
        with mock.patch.object(clock, '_waitable_timer', return_value=native), \
                mock.patch.object(clock.time, 'perf_counter_ns', return_value=1000000000) as now:
            timer = clock.ScrollClock(self.view)
            fired = []
            timer.timeout.connect(lambda: fired.append(now.return_value))
            timer.start(240)
            period = round(1e9 / 240)
            self.assertEqual(timer._deadline, 1000000000 + period)
            now.return_value += period + 500000
            timer._wake()
            self.assertEqual(timer._deadline, 1000000000 + period * 2)
            now.return_value += period * 8
            timer._wake()
            self.assertGreater(timer._deadline, now.return_value)
            self.assertEqual(len(fired), 2)
            timer.stop()
            timer._wake()
            self.assertEqual(len(fired), 2)
            notifier.setEnabled.assert_called_with(False)
            kernel.CancelWaitableTimer.assert_called_once()
            timer.start(240)
            deadline = timer._deadline
            timer._wake()  # 上一轮迟到的通知
            self.assertEqual(timer._deadline, deadline)
            self.assertEqual(len(fired), 2)
            timer.stop()

    def test_qt_fallback_when_high_resolution_clock_is_unavailable_or_arm_fails(self):
        from ui import qt_scroll_clock as clock
        notifier, kernel = mock.Mock(), mock.Mock()
        kernel.SetWaitableTimer.return_value = 0
        for native in (None, (notifier, kernel, None)):
            with mock.patch.object(clock, '_waitable_timer', return_value=native):
                timer = clock.ScrollClock(self.view)
                timer.start(240)
                self.assertTrue(timer._qt.isActive())
                self.assertEqual(timer.interval(), 4)
                self.assertEqual(timer._qt.timerType(), QtCore.Qt.PreciseTimer)
                timer.stop()
                self.assertFalse(timer.isActive())

    def test_same_timestamp_does_not_snap_to_target(self):
        self.view.wheelEvent(self.event(angle=-120))
        cur=self.view._sw_cur
        self.assertTrue(self.view.tick_scroll(self.view._sw_last))
        self.assertEqual(self.view._sw_cur,cur)
        self.assertTrue(self.view._sw_active)

    def test_dense_events_advance_in_real_event_loop(self):
        events=[]
        self.view.verticalScrollBar().valueChanged.connect(events.append)
        feed=QtCore.QTimer()
        feed.setTimerType(QtCore.Qt.PreciseTimer)
        feed.setInterval(1)
        feed.timeout.connect(lambda:self.view.wheelEvent(self.event(angle=-5)))
        loop=QtCore.QEventLoop()
        feed.start()
        QtCore.QTimer.singleShot(120,loop.quit)
        loop.exec()
        feed.stop()
        self.assertGreater(len(events),3)
        self.assertGreater(self.view.verticalScrollBar().value(),500)
        self.view.hide()
        self.assertFalse(self.view._sw_timer.isActive())
        self.assertFalse(self.view._sw_busy())

    def test_scroll_trajectory_matches_across_frame_intervals(self):
        positions=[]
        for dt in (.004,.008,.016):
            self.view._sw_cancel()
            self.view.verticalScrollBar().setValue(0)
            self.view.wheelEvent(self.event(angle=-1200))
            start = self.view._sw_last
            for n in range(1, round(.096/dt)+1):
                self.view.tick_scroll(start + n*dt)
            self.assertTrue(0 < self.view._sw_cur < 10 * self.view.wheel_px())
            positions.append(self.view._sw_cur)
        for position in positions[1:]:
            self.assertAlmostEqual(position,positions[0],places=8)

    def test_wheel_burst_settles_quickly_at_all_frame_intervals(self):
        for frame in (4, 8, 16):
            for notches in (-10, -1, 1, 10):
                with self.subTest(frame=frame, notches=notches):
                    self.view._sw_cancel()
                    self.view.verticalScrollBar().setValue(2000)
                    with mock.patch('ui.qt_big_view.time.perf_counter', return_value=100.0):
                        self.view.wheelEvent(self.event(angle=-120 * notches))
                    target = 2000 + notches * self.view.wheel_px()
                    positions = [2000]
                    for elapsed in range(frame, 401, frame):
                        active = self.view.tick_scroll(100.0 + elapsed / 1000.0)
                        positions.append(self.view.verticalScrollBar().value())
                        if not active:
                            break
                    self.assertFalse(active)
                    self.assertLessEqual(elapsed, 150 + frame)
                    self.assertEqual(positions[-1], round(target))
                    self.assertTrue(all((b-a) * notches >= 0
                                        for a, b in zip(positions, positions[1:])))
                    self.view._sw_step()
                    self.assertFalse(self.view._sw_timer.isActive())
                    self.assertEqual(anim._hr_holders, self.holds)

    def test_small_reverse_brakes_a_burst_without_restarting_the_clock(self):
        v = self.view
        for sign in (-1, 1):
            v._sw_cancel()
            v.verticalScrollBar().setValue(500)
            v.wheelEvent(self.event(angle=-sign * 600))
            v.tick_scroll(v._sw_last + .022)
            before, last = v._sw_cur, v._sw_last
            v.wheelEvent(self.event(angle=sign * 120))
            self.assertEqual(v._sw_last, last)
            self.assertEqual(v._sw_velocity, 0)
            self.assertAlmostEqual(v._sw_target, before - sign * v.wheel_px())
            v.tick_scroll(last + .016)
            self.assertLess((v._sw_cur - before) * sign, 0)
            v.wheelEvent(self.event(pixels=sign * 9))
            self.assertFalse(v._sw_busy())
            self.assertFalse(v._sw_timer.isActive())

    def test_shrinking_range_clips_the_target_and_velocity(self):
        v = self.view
        bar = v.verticalScrollBar()
        v.wheelEvent(self.event(angle=-1200))
        v.tick_scroll(v._sw_last + .022)
        limit = bar.value() + 15
        bar.setMaximum(limit)
        for _ in range(12):
            v.tick_scroll(v._sw_last + .01)
            self.assertLessEqual(v._sw_cur, limit)
        self.assertEqual(v._sw_target, limit)
        self.assertFalse(v._sw_busy())
        v.wheelEvent(self.event(angle=120))
        self.assertLess(v._sw_target, limit)

    def test_stalled_text_frame_does_not_catch_up_all_at_once(self):
        v = self.view
        with mock.patch.object(anim, "refresh_hz", return_value=144):
            v.wheelEvent(self.event(angle=-120))
            v.tick_scroll(v._sw_last + .022)
            before = v._sw_cur
            with mock.patch("ui.qt_big_view.time.perf_counter", return_value=v._sw_last + .04):
                v.tick_scroll()
            self.assertGreater(v._sw_cur, before)
            self.assertLess(v._sw_cur - before, v.wheel_px() * .13)

    def test_reverse_wheel_reaches_signed_total(self):
        self.view.wheelEvent(self.event(angle=-1200))
        self.view.tick_scroll(self.view._sw_last + .032)
        before = self.view.verticalScrollBar().value()
        self.view.wheelEvent(self.event(angle=1440))
        now = self.view._sw_last
        positions = [before]
        for n in range(1, 51):
            active = self.view.tick_scroll(now + n * .004)
            positions.append(self.view.verticalScrollBar().value())
            if not active:
                break
        self.assertFalse(active)
        self.assertEqual(positions[-1], round(500 - 2 * self.view.wheel_px()))
        self.assertTrue(all(b <= a for a, b in zip(positions, positions[1:])))

    def test_continuous_wheel_stops_and_releases_timer_in_real_loop(self):
        loop = QtCore.QEventLoop()
        pending = list(range(10))
        last_input = [None]
        settled = []
        feed = QtCore.QTimer()
        feed.setTimerType(QtCore.Qt.PreciseTimer)
        feed.setInterval(8)

        def send():
            pending.pop()
            self.view.wheelEvent(self.event(angle=-120))
            last_input[0] = time.perf_counter()
            if not pending:
                feed.stop()

        def check():
            if not pending and not self.view._sw_busy():
                settled.append(time.perf_counter() - last_input[0])
                loop.quit()

        poll = QtCore.QTimer()
        poll.setInterval(2)
        poll.timeout.connect(check)
        watchdog = QtCore.QTimer()
        watchdog.setSingleShot(True)
        watchdog.timeout.connect(loop.quit)
        feed.timeout.connect(send)
        feed.start()
        poll.start()
        watchdog.start(1000)
        try:
            loop.exec()
        finally:
            feed.stop()
            poll.stop()
            watchdog.stop()
        self.assertTrue(settled, "scroll did not settle in the real event loop")
        self.assertLess(settled[0], .30)
        self.assertEqual(self.view.verticalScrollBar().value(),
                         round(500 + 10 * self.view.wheel_px()))
        self.assertFalse(self.view._sw_timer.isActive())
        self.assertEqual(anim._hr_holders, self.holds)


if __name__=='__main__':
    try:
        unittest.main(verbosity=2)
    finally:
        _temp.cleanup()
