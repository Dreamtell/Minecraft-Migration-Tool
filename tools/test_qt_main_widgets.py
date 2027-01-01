"""Qt main window widgets (toast overlay, flip start button), rendered offscreen."""
import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

from _testcfg import install_qt_autorelease  # noqa: E402
install_qt_autorelease()
from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

from ui.qt_main import flip_button as fb  # noqa: E402
from ui.qt_main import toast as qt_toast  # noqa: E402

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def grab(widget):
    img = widget.grab().toImage()
    return img.convertToFormat(QtGui.QImage.Format_ARGB32)


def pump(ms):
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        APP.processEvents(QtCore.QEventLoop.AllEvents, 5)
        time.sleep(0.002)


class FlipButtonTests(unittest.TestCase):
    def setUp(self):
        self.host = QtWidgets.QWidget()
        self.host.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
        self.host.setStyleSheet("background: #1e1e1e;")
        self.btn = fb.FlipButton("🚀 开始迁移", self.host, dark=True)
        self.btn.resize(160, 38)
        self.host.resize(200, 60)
        self.host.show()
        pump(20)

    def tearDown(self):
        self.host.close()
        self.host.deleteLater()

    def idle(self):
        """把 hover/扫光清干净：这几个断言要的是「静止态」的像素。

        离屏平台会把指针默认放在控件上，触发上沿反光。
        """
        self.btn._hv = 0.0
        self.btn._hv_target = 0.0
        self.btn._sweep_t0 = None
        pump(30)

    @staticmethod
    def pixel(img, x, y):
        """测试坐标按按钮的逻辑像素给出，截图按设备像素采样。"""
        dpr = img.devicePixelRatio()
        return img.pixelColor(round(x * dpr), round(y * dpr))

    def test_front_face_matches_tk_colors(self):
        self.idle()
        img = grab(self.btn)
        # 竖直渐变：上面比下面亮，取色接近 Tk 版 face_top / face_bot
        top = self.pixel(img, 80, 3)
        bot = self.pixel(img, 80, 34)
        self.assertGreater(top.green(), bot.green())
        self.assertLess(abs(top.green() - 0x2a), 12)
        # 左侧 accent 竖条：静止时 = 描边色 lerp(edge, accent, 0)（同 Tk，几乎看不见）
        acc = self.pixel(img, 5, 19)
        edge = QtGui.QColor(fb._schemes(True)["idle"]["edge"])
        self.assertLessEqual(abs(acc.green() - edge.green()), 8)
        # 悬停才点亮
        self.btn._hv = self.btn._hv_target = 1.0
        self.btn._sweep_t0 = None
        pump(30)
        lit = self.pixel(grab(self.btn), 5, 19)
        self.assertGreater(lit.green(), acc.green() + 40)

    def test_front_glint_exhaust_and_pressed_shadow(self):
        self.btn.set_wave(False)
        self.idle()
        self.btn._hv = self.btn._hv_target = 1.0
        for dark in (True, False):
            self.btn.set_dark(dark)
            for dry in (True, False):
                self.btn.set_dry_run(dry)
                self.btn.setText("🚀 模拟运行" if dry else "🚀 开始迁移")
                with patch.object(fb.fx, "anim_scale", return_value=1.0), \
                        patch.object(fb.time, "perf_counter", return_value=10.0):
                    self.btn._sweep_t0 = None
                    base = grab(self.btn)
                    self.btn._sweep_t0 = 10 - fb._SWEEP_MS / 2000
                    lit = grab(self.btn)
                    x = lit.width() // 2
                    y = round(2 * lit.devicePixelRatio())
                    self.assertGreater(lit.pixelColor(x, y).blue(), base.pixelColor(x, y).blue())
                    # 尾焰点亮左下角，文字区域不受尾焰和扫光影响。
                    w, h = lit.width(), lit.height()
                    trail = QtCore.QRect(0, h // 2, w // 4, h // 2)
                    body = QtCore.QRect(2 * w // 5, h // 4, 3 * w // 5, h // 2)
                    self.assertNotEqual(lit.copy(trail), base.copy(trail))
                    self.assertEqual(lit.copy(body), base.copy(body))
                    self.btn.setDown(True)
                    self.assertLess(grab(self.btn).pixelColor(x, y).green(),
                                    base.pixelColor(x, y).green())
                    self.btn.setDown(False)
                    self.btn._sweep_t0 = 8
                    self.btn._tick()
                    self.assertIsNone(self.btn._sweep_t0)
                    self.assertIsNone(self.btn._wanted_interval())
                    self.assertEqual(grab(self.btn), base)

    def test_hover_fades_and_scan_restarts_breath_without_mouse_motion(self):
        self.idle()
        pos = QtCore.QPointF(10, 10)
        with patch.object(fb.time, "perf_counter", return_value=time.perf_counter()) as now:
            APP.sendEvent(self.btn, QtGui.QEnterEvent(pos, pos, pos))
            now.return_value += .12
            self.btn._tick()
            self.assertIsNotNone(self.btn._sweep_t0)
            APP.sendEvent(self.btn, QtCore.QEvent(QtCore.QEvent.Leave))
            now.return_value += .05
            self.btn._tick()
            self.assertTrue(0 < self.btn._hv < 1)
            now.return_value += .15
            self.btn._tick()
            self.assertEqual(self.btn._hv, 0)
            self.assertIsNone(self.btn._sweep_t0)
            APP.sendEvent(self.btn, QtGui.QEnterEvent(pos, pos, pos))
            self.btn.setEnabled(False)
            self.assertFalse(self.btn._timer.isActive())
            self.assertIsNone(self.btn._sweep_t0)
            phase = self.btn._wave_phase
            now.return_value += 5
            self.btn.setEnabled(True)
            self.assertTrue(self.btn._timer.isActive())
            now.return_value += .033
            self.btn._tick()
            self.assertAlmostEqual(self.btn._wave_phase, (phase + 33 / fb._WAVE_MS) % 1)
            self.btn.hide()
            self.assertFalse(self.btn._timer.isActive())

    def test_fast_leave_clears_sweep_and_flip_lands_before_hover_fades_in(self):
        self.btn.set_wave(False)
        self.idle()
        pos = QtCore.QPointF(10, 10)
        with patch.object(fb.time, "perf_counter", return_value=time.perf_counter()) as now:
            APP.sendEvent(self.btn, QtGui.QEnterEvent(pos, pos, pos))
            APP.sendEvent(self.btn, QtCore.QEvent(QtCore.QEvent.Leave))
            self.assertIsNone(self.btn._sweep_t0)
            self.assertFalse(self.btn._timer.isActive())
            APP.sendEvent(self.btn, QtGui.QEnterEvent(pos, pos, pos))
            now.return_value += .12
            self.btn._tick()
            self.assertEqual(self.btn._hv, 1.)
            for flip in (self.btn.flip_to_back, self.btn.flip_to_front):
                flip()
                now.return_value += .5
                self.btn._tick()
                self.assertIsNone(self.btn._anim_t0)
                self.assertEqual(self.btn._hv, 0.)
                now.return_value += .03
                self.btn._tick()
                self.assertTrue(0 < self.btn._hv < 1)

    def test_hover_across_flip_keeps_back_sweep(self):
        self.idle()
        with patch.object(fb.fx, "current", return_value="off"):
            pos = QtCore.QPointF(10, 10)
            APP.sendEvent(self.btn, QtGui.QEnterEvent(pos, pos, pos))
            self.assertIsNone(self.btn._sweep_t0)
            self.btn._hv = 1.0
            self.assertIsNone(self.btn._wanted_interval())
            self.btn.flip_to_back()
            self.btn._tick()
            self.assertIsNotNone(self.btn._sweep_t0)
            self.btn.flip_to_front()
            self.assertIsNone(self.btn._sweep_t0)

    def test_knife_frame_at_half(self):
        self.btn._anim_t0 = time.perf_counter()
        self.btn._f = 0.5
        img = grab(self.btn)
        mid = img.pixelColor(img.width() // 2, img.height() // 2)
        off = self.pixel(img, 80, 5)
        self.assertGreater(mid.green(), 150)          # 2px accent 亮线
        self.assertLess(off.green(), 60)               # 其余透出底色
        self.btn._anim_t0 = None
        self.btn._f = 0.0

    def test_immediate_and_partial_cancel_never_jump_to_back(self):
        done = []
        with patch.object(fb.time, "perf_counter", return_value=time.perf_counter()) as now:
            self.btn.flip_to_back("⏳ 准备中...")
            self.btn.flip_to_front(done=lambda: done.append("instant"))
            self.assertEqual(done, ["instant"])
            self.assertIsNone(self.btn._anim_t0)
            self.assertFalse(self.btn._knife_once)
            self.btn.flip_to_back()
            now.return_value += .025
            self.btn._tick()
            before = self.btn._f
            self.assertTrue(0 < before < .5)
            self.btn.flip_to_front(done=lambda: done.append("cancel"))
            now.return_value += .008
            self.btn._tick()
            self.assertTrue(0 < self.btn._f < before)
            self.assertFalse(self.btn._knife_once)
            now.return_value += .15
            self.btn._tick()
            self.assertEqual(self.btn._f, 0.)
            self.assertEqual(done, ["instant", "cancel"])

    def test_late_frame_finishes_without_stale_knife_or_cancelled_callback(self):
        done = []
        with patch.object(fb.time, "perf_counter", return_value=time.perf_counter()) as now:
            self.btn.flip_to_back("⏳ 模拟中...")
            now.return_value += 1.
            self.btn._tick()
            self.assertTrue(self.btn.is_back())
            self.assertFalse(self.btn._knife_once)
            self.btn.flip_to_front(done=lambda: done.append(1))
            now.return_value += .10
            self.btn._tick()
            self.assertTrue(self.btn._knife_once)
            self.btn.flip_to_back()
            self.assertFalse(self.btn._knife_once)
            now.return_value += 1.
            self.btn._tick()
            self.assertTrue(self.btn.is_back())
            self.assertFalse(self.btn._knife_once)
            self.assertEqual(done, [])

    def test_lock_during_press_clears_down_state_without_click(self):
        from PySide6.QtTest import QTest
        hits = []
        self.btn.clicked.connect(lambda: hits.append(1))
        QTest.mousePress(self.btn, QtCore.Qt.LeftButton)
        self.assertTrue(self.btn.isDown())
        self.btn.set_inert(True)
        QTest.mouseRelease(self.btn, QtCore.Qt.LeftButton)
        self.assertFalse(self.btn.isDown())
        self.assertFalse(hits)
        self.btn.set_inert(False)
        QTest.mouseClick(self.btn, QtCore.Qt.LeftButton)
        self.assertEqual(hits, [1])

    def test_flip_round_trip_runs_on_real_time_and_calls_done(self):
        self.btn.set_feel("crisp")
        self.btn.flip_to_back("⏳ 迁移中...")
        # 新契约（同 Tk）：翻面途中 is_back()/text() 仍指向**当前显示**的一面，
        # 动画结束才切换。
        self.assertFalse(self.btn.is_back())
        self.assertEqual(self.btn.text(), "🚀 开始迁移")
        pump(PRESETS_MS("crisp") + 120)
        self.assertTrue(self.btn.is_back())
        self.assertEqual(self.btn.text(), "⏳ 迁移中...")
        self.assertEqual(self.btn._f, 1.0)
        self.assertIsNone(self.btn._anim_t0)
        # 不依赖 Windows 或离屏插件的默认指针位置，分别校验静止和悬停。
        self.idle()
        for hv, key in ((0., "edge"), (1., "accent")):
            self.btn._hv = self.btn._hv_target = hv
            back = self.pixel(grab(self.btn), 5, 19)
            self.assertEqual(back, QtGui.QColor(fb.FACE_SEARCH[key]))
        done = []
        self.btn.flip_to_front("🚀 开始迁移", done=lambda: done.append(1))
        self.assertTrue(self.btn.is_back())            # 仍在背面，直到翻完
        pump(PRESETS_MS("crisp") + 120)
        self.assertEqual(done, [1])
        self.assertEqual(self.btn._f, 0.0)
        self.assertFalse(self.btn.is_back())
        # 关掉呼吸、清掉悬停与扫光后才该停表
        self.assertTrue(self.btn._timer.isActive())
        self.btn.set_wave(False)
        self.idle()
        pump(120)
        self.assertFalse(self.btn._timer.isActive())

    def test_front_text_wave_animates_and_can_be_turned_off(self):
        self.assertTrue(self.btn.wave())
        pump(200)
        def row(img):
            y = img.height() // 2
            return [img.pixelColor(x, y).rgb() for x in range(0, img.width(), 3)]

        first = row(grab(self.btn))
        pump(600)
        self.assertNotEqual(first, row(grab(self.btn)))    # 整句亮度在变
        self.btn.set_wave(False)
        self.idle()                                        # 悬停扫光也是"在动"，一并清掉
        still = row(grab(self.btn))
        pump(400)
        self.assertEqual(still, row(grab(self.btn)))       # 关掉后完全静止

    def test_text_breath_preserves_contrast_in_both_themes(self):
        self.btn.set_wave(True)
        self.btn._timer.stop()
        for dark, dry, floor in ((True, False, fb._WAVE_DARK_FLOOR),
                                 (True, True, fb._WAVE_DARK_FLOOR),
                                 (False, False, fb._WAVE_LIGHT_FLOOR),
                                 (False, True, fb._WAVE_LIGHT_DRY_FLOOR)):
            with self.subTest(dark=dark, dry=dry):
                self.btn.set_dark(dark)
                self.btn.set_dry_run(dry)
                self.btn._wave_phase = 0.0
                low = self.btn._wave_opacity()
                low_image = grab(self.btn)
                self.btn._wave_phase = 0.5
                high = self.btn._wave_opacity()
                high_image = grab(self.btn)
                self.assertAlmostEqual(low, floor, places=5)
                self.assertAlmostEqual(high, 1.0, places=5)
                self.assertGreaterEqual(low, 0.72)
                self.assertLessEqual(high - low, 0.28)
                self.assertNotEqual(low_image, high_image)

    def test_dry_run_turns_front_yellow(self):
        """模拟运行的正面是琥珀色系：静止竖条（= 描边色）从绿偏变成红偏。"""
        self.idle()
        idle_edge = self.pixel(grab(self.btn), 5, 19)
        self.assertGreater(idle_edge.green(), idle_edge.red())
        self.btn.set_dry_run(True)
        self.idle()
        dry_edge = self.pixel(grab(self.btn), 5, 19)
        self.assertGreater(dry_edge.red(), dry_edge.green())
        self.assertGreater(dry_edge.red(), idle_edge.red() + 15)

    def test_disabled_front_is_grey_but_back_stays_red(self):
        self.btn.setEnabled(False)
        self.idle()
        edge = self.pixel(grab(self.btn), 5, 19)
        self.assertLess(abs(edge.red() - edge.green()), 10)     # 禁用是中性灰
        self.btn._shown_side, self.btn._target, self.btn._f = "back", "back", 1.0
        # 背面竖条静止时同样是描边色（lerp 到 0），但那是红族（r 明显大于 g）
        back = self.pixel(grab(self.btn), 5, 19)
        self.assertGreater(back.red() - back.green(), 20)

    def test_clicked_signal_still_works(self):
        hits = []
        self.btn.clicked.connect(lambda: hits.append(1))
        self.btn.click()
        self.assertEqual(hits, [1])


def PRESETS_MS(feel):
    return fb.PRESETS[feel]["ms"]


class ToastTests(unittest.TestCase):
    def setUp(self):
        self.win = QtWidgets.QMainWindow()
        self.win.setCentralWidget(QtWidgets.QWidget())
        self.win.resize(800, 600)
        self.win.show()
        self.host = qt_toast.ToastHost(self.win, {"bg": "#1e1e1e", "fg": "#e8e8e8"})
        pump(20)

    def tearDown(self):
        self.win.close()
        self.win.deleteLater()

    def test_stack_caps_at_four_and_sits_bottom_right(self):
        for i in range(6):
            self.host.show("消息 %d" % i, "info")
        self.assertEqual(self.host.count(), 4)
        pump(300)
        live = [c for c in self.host._items if not c.leaving]
        newest = live[-1]
        self.assertEqual(newest.text, "消息 5")
        self.assertLessEqual(newest.geometry().right(), self.win.width() - qt_toast._MARGIN)
        ys = [c.y() for c in live]
        self.assertEqual(ys, sorted(ys))               # 最新的在最下面

    def test_same_key_updates_in_place(self):
        a = self.host.show("模拟运行 开", "info", key="dry")
        b = self.host.show("模拟运行 关", "info", key="dry")
        self.assertIs(a, b)
        self.assertEqual(self.host.count(), 1)
        self.assertEqual(b.text, "模拟运行 关")

    def test_leading_level_symbol_is_stripped(self):
        c = self.host.show("⚠️ 磁盘快满了", "warn")
        self.assertEqual(c.text, "磁盘快满了")

    def test_error_is_sticky_and_info_expires(self):
        e = self.host.show("出错了", "error")
        i = self.host.show("好了", "ok", ms=60)
        pump(450)
        self.assertNotIn(i, self.host._items)
        self.assertIn(e, self.host._items)
        self.host.dismiss(e)
        pump(300)
        self.assertEqual(self.host.count(), 0)
        self.assertFalse(self.host._timer.isActive())

    def test_hover_pauses_countdown(self):
        c = self.host.show("悬停暂停", "info", ms=80)
        c.hover = True
        pump(250)
        self.assertIn(c, self.host._items)
        self.assertFalse(c.leaving)

    def test_duration_scales_with_length(self):
        self.assertEqual(qt_toast.停留时长("短"), 3000)
        self.assertEqual(qt_toast.停留时长("字" * 200), 8000)
        self.assertEqual(qt_toast.停留时长("x", 1200), 1200)


class NetFloatDockTests(unittest.TestCase):
    def setUp(self):
        from ui.qt_main import net_float as nf
        self.nf = nf
        self.win = QtWidgets.QMainWindow()
        self.win.setCentralWidget(QtWidgets.QWidget())
        self.win.resize(800, 600)
        self.win.move(100, 100)
        self.win.show()
        pump(30)
        self.inside = True
        self.f = nf.NetFloat(self.win, size=56, rel=(200, 200))
        self.f._cursor_inside = lambda: self.inside
        pump(20)

    def tearDown(self):
        self.f.close()
        self.win.close()
        self.win.deleteLater()

    def _drop_at_right_edge(self):
        g = self.win.geometry()
        F = self.f._full()
        self.f._rel = (g.width() - F - 3, 200)
        self.assertEqual(self.f._detect_edge(), "right")
        self.f._hint = "right"
        self.f._dragging = True
        self.f._press = (QtCore.QPoint(0, 0), QtCore.QPoint(5, 5))
        ev = QtGui.QMouseEvent(QtCore.QEvent.MouseButtonRelease, QtCore.QPointF(5, 5),
                               QtCore.QPointF(5, 5), QtCore.Qt.LeftButton,
                               QtCore.Qt.NoButton, QtCore.Qt.NoModifier)
        self.f.mouseReleaseEvent(ev)

    def test_reading_separates_units_and_follows_platform_not_dict_order(self):
        f = self.f
        self.assertIn("正在检测", f.toolTip())
        for raw, label in ((0, ("0", "ms")), (629, ("629", "ms")), (999, ("999", "ms")),
                           (1000, ("1.0", "s")), (1234, ("1.2", "s")), (12100, ("12.1", "s"))):
            self.assertEqual(f._latency_label(raw), label)
        for mod, curse, state, value, links in (
                (0, 0, "ok", 0, ("ok", "ok")),
                (60, 1240, "ok", 1240, ("ok", "ok")),
                (629, None, "warn", 629, ("ok", "warn")),
                (None, 629, "warn", 629, ("warn", "ok")),
                (None, None, "fail", None, ("fail", "fail"))):
            f.update_state({"CurseForge": curse, "Modrinth": mod})
            self.assertEqual((f._state, f._ms, f._links), (state, value, links))
            self.assertIn("左环 · Modrinth", f.toolTip())
            self.assertIn("右环 · CurseForge", f.toolTip())
            self.assertEqual(f.accessibleDescription(), f.toolTip())
            self.assertIn("单击", f.toolTip())
        f.update_state({})
        self.assertIn("检测失败", f.toolTip())
        self.assertIsNone(f._ms)

    def test_digits_and_unit_have_separate_ink_at_fractional_dpi(self):
        # Windows 离屏插件不一定会枚举系统字体。
        fonts = QtGui.QFontDatabase
        if sys.platform == "win32" and not fonts.families():
            for name in ("segoeuib.ttf", "seguisb.ttf"):
                key = fonts.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts" / name))
                self.addCleanup(fonts.removeApplicationFont, key)
        f = self.f
        f.set_theme({"bg": "#ffffff"})
        for size in (40, 44, 56, 72, 96):
            f.set_size(size)
            for ms in (629, 1210, 10500):
                f.update_state({"Modrinth": ms, "CurseForge": None})
                for scale in (1., 1.25, 1.5, 1.75, 2.):
                    with self.subTest(size=size, ms=ms, scale=scale):
                        img = f._face(scale).toImage()
                        self.assertEqual(img.width(), round(f._full() * scale))
                        # 取去掉边缘的实际像素，含右半边的单位字形，不只测摆放矩形。
                        edge = round(self.nf._MARGIN * scale)
                        d = size * scale
                        rows = [y for y in range(round(.20*d), round(.80*d))
                                if any(img.pixelColor(edge + x, edge + y).lightness() < 180
                                       for x in range(round(.25*d), round(.75*d)))]
                        self.assertTrue(any(y < .47*d for y in rows))
                        self.assertFalse(any(.56*d <= y < .59*d for y in rows))
                        self.assertTrue(any(y >= .63*d for y in rows))
                        self.assertTrue(any(
                            img.pixelColor(edge + x, edge + y).lightness() < 180
                            for y in range(round(.62*d), round(.76*d))
                            for x in range(round(.52*d), round(.75*d))))

    def test_size_changes_keep_center_and_collapsed_updates_keep_latest_value(self):
        f = self.f
        before = f.frameGeometry().center()
        for size in (55, 72, 44, 57, 56):
            f.set_size(size)
            self.assertEqual(f.frameGeometry().center(), before)
        self._drop_at_right_edge()
        with patch.object(self.nf.fx, "anim_scale", return_value=0.):
            f._set_peek(False)
            f.update_state({"Modrinth": 47, "CurseForge": 123})
            with patch.object(f, "update") as update:
                f.update_state({"Modrinth": 47, "CurseForge": 250})
                update.assert_not_called()
            f._set_peek(True)
            self.assertEqual(f._ms, 250)
            self.assertIn("250 ms", f.toolTip())

    def test_hover_reuses_face_and_does_not_run_at_rest(self):
        f = self.f
        f.update_state({"Modrinth": 46, "CurseForge": 629})
        first = grab(f)
        disk = f._disk.cacheKey()
        with patch.object(f, "update") as update:
            f.update_state({"Modrinth": 47, "CurseForge": 629})
            update.assert_not_called()
        self.assertIn("47 ms", f.toolTip())
        with patch.object(self.nf, "time") as clock, patch.object(self.nf.fx, "anim_scale", return_value=1.):
            clock.perf_counter.return_value = 10.
            f.enterEvent(None)
            self.assertTrue(f._anim.isActive())
            clock.perf_counter.return_value += .2
            f._anim_tick()
            self.assertFalse(f._anim.isActive())
            self.assertNotEqual(first, grab(f))
            self.assertEqual(f._disk.cacheKey(), disk)
            f.leaveEvent(None)
            clock.perf_counter.return_value += .2
            f._anim_tick()
            self.assertEqual(first, grab(f))
            self.assertFalse(f._anim.isActive())
        f.set_theme({"bg": "#111111"})
        self.assertNotEqual(first, grab(f))

    def test_reverse_morph_preserves_progress_and_hide_stops_all_timers(self):
        f = self.f
        self._drop_at_right_edge()
        with patch.object(self.nf, "time") as clock, patch.object(self.nf.fx, "anim_scale", return_value=1.):
            clock.perf_counter.return_value = 50.
            f._set_peek(False)
            clock.perf_counter.return_value += .05
            f._anim_tick()
            middle = f._reveal.value
            self.assertTrue(0 < middle < 1)
            f._set_peek(True)
            self.assertAlmostEqual(f._reveal.value, middle)
            self.win.hide()
            self.assertFalse(f._anim.isActive() or f._poll.isActive())
        self.inside = False
        self.win.show()
        self.assertTrue(f._poll.isActive())
        self.assertEqual(f.width(), self.nf._TAB_W)
        with patch.object(self.nf.fx, "anim_scale", return_value=0.):
            self.inside = True
            f._poll_hover()
            self.assertEqual(f._reveal.value, 1.)
            self.assertFalse(f._anim.isActive())
            self.assertEqual(f.width(), f._full())

    def test_drag_snap_saves_the_real_edge_even_inside_hysteresis(self):
        f = self.f
        moved, clicks = [], []
        f.moved.connect(lambda x, y: moved.append((x, y)))
        f.clicked.connect(lambda: clicks.append(True))

        def send(kind, pos):
            button = QtCore.Qt.NoButton if kind == QtCore.QEvent.MouseMove else QtCore.Qt.LeftButton
            held = QtCore.Qt.NoButton if kind == QtCore.QEvent.MouseButtonRelease else QtCore.Qt.LeftButton
            ev = QtGui.QMouseEvent(kind, QtCore.QPointF(f.mapFromGlobal(pos)), QtCore.QPointF(pos),
                                   button, held, QtCore.Qt.NoModifier)
            QtWidgets.QApplication.sendEvent(f, ev)

        g = self.win.geometry()
        start = f.frameGeometry().center()
        end = QtCore.QPoint(g.right() - f._full() // 2, start.y())
        with patch.object(self.nf.fx, "anim_scale", return_value=1.), \
                patch.object(self.nf.fx, "particle_scale", return_value=1.):
            send(QtCore.QEvent.MouseButtonPress, start)
            send(QtCore.QEvent.MouseMove, end)
            self.assertTrue(f._glow.isVisible())
            self.assertEqual(f.cursor().shape(), QtCore.Qt.ClosedHandCursor)
            end -= QtCore.QPoint(16, 0)  # 仍在吸附范围，已超出下次冷启动的判定阈值
            send(QtCore.QEvent.MouseMove, end)
            send(QtCore.QEvent.MouseButtonRelease, end)
        self.assertFalse(f._glow.isVisible())
        self.assertFalse(clicks)
        self.assertEqual(len(moved), 1)
        self.assertEqual(moved[0][0], g.width() - f._full())
        self.assertEqual(f._detect_edge(moved[0]), "right")
        self.assertEqual(f.cursor().shape(), QtCore.Qt.PointingHandCursor)

    def test_edge_detection_matches_tk(self):
        self.assertEqual(self.f._detect_edge((0, 0)), "left")      # Tk: 左右优先
        self.assertEqual(self.f._detect_edge((0, 200)), "left")
        self.assertEqual(self.f._detect_edge((200, 0)), "top")
        self.assertIsNone(self.f._detect_edge((200, 200)))

    def test_drop_near_edge_docks_then_collapses_to_tab(self):
        self._drop_at_right_edge()
        self.assertEqual(self.f._docked, "right")
        self.assertTrue(self.f._peek)               # 光标还在上面:先停在展开态
        self.inside = False
        self.f._poll_hover()
        self.assertTrue(self.f._peek)               # 一次离开不收(防擦边)
        self.f._poll_hover()
        self.assertFalse(self.f._peek)
        pump(self.nf._MORPH_MS + 80)
        self.assertEqual(self.f.width(), self.nf._TAB_W)
        g = self.win.geometry()
        self.assertEqual(self.f.geometry().right(), g.right())   # 小标签紧贴右边

    def test_hover_expands_and_drag_away_undocks(self):
        self._drop_at_right_edge()
        self.inside = False
        self.f._poll_hover()
        self.f._poll_hover()
        pump(self.nf._MORPH_MS + 80)
        self.inside = True
        self.f._poll_hover()
        self.assertTrue(self.f._peek)
        pump(self.nf._MORPH_MS + 80)
        self.assertEqual(self.f.width(), self.f._full())
        self.f._undock()
        self.f._place()
        self.assertIsNone(self.f._docked)
        self.assertFalse(self.f._poll.isActive())

    def test_saved_edge_position_restores_docked(self):
        g = self.win.geometry()
        F = self.f._full()
        g2 = self.nf.NetFloat(self.win, size=56, rel=(g.width() - F, 300))
        try:
            pump(20)
            self.assertEqual(g2._docked, "right")
            self.assertEqual(g2.width(), self.nf._TAB_W)
            off = self.nf.NetFloat(self.win, size=56, rel=(g.width() - F, 300), dock=False)
            pump(20)
            self.assertIsNone(off._docked)
            off.close()
        finally:
            g2.close()


class ListUndoTests(unittest.TestCase):
    def setUp(self):
        from ui.qt_main.window import ListEdit
        self.box = ListEdit()
        self.box.setPlainText("a.jar\nb.jar\nc.jar")
        self.box.reset_undo()

    def _delete_last_line(self):
        cur = self.box.textCursor()
        cur.movePosition(QtGui.QTextCursor.End)
        cur.select(QtGui.QTextCursor.BlockUnderCursor)
        cur.removeSelectedText()

    def test_each_delete_is_its_own_undo_step(self):
        self._delete_last_line()
        self._delete_last_line()
        self.assertEqual(self.box.toPlainText(), "a.jar")
        self.box.undo()
        self.assertEqual(self.box.toPlainText(), "a.jar\nb.jar")      # 一次只还原一步
        self.box.undo()
        self.assertEqual(self.box.toPlainText(), "a.jar\nb.jar\nc.jar")
        self.box.undo()                                               # 载入的内容是起点
        self.assertEqual(self.box.toPlainText(), "a.jar\nb.jar\nc.jar")
        self.box.redo()
        self.assertEqual(self.box.toPlainText(), "a.jar\nb.jar")

    def test_ctrl_z_and_ctrl_y_keys(self):
        self._delete_last_line()
        z = QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier)
        y = QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Y, QtCore.Qt.ControlModifier)
        self.box.keyPressEvent(z)
        self.assertEqual(self.box.toPlainText(), "a.jar\nb.jar\nc.jar")
        self.box.keyPressEvent(y)
        self.assertEqual(self.box.toPlainText(), "a.jar\nb.jar")

    def test_program_replace_is_one_undoable_step(self):
        cur = QtGui.QTextCursor(self.box.document())
        cur.beginEditBlock()
        cur.select(QtGui.QTextCursor.Document)
        cur.insertText("")
        cur.endEditBlock()
        self.box.undo()
        self.assertEqual(self.box.toPlainText(), "a.jar\nb.jar\nc.jar")


class MainWindowSmokeTests(unittest.TestCase):
    """整窗起一次:翻转按钮/吐司接进去之后,原来的主流程入口还对得上。"""

    @classmethod
    def setUpClass(cls):
        import tempfile
        cls._tmp = tempfile.TemporaryDirectory(prefix="mctool-qtmain-")
        cfg = Path(cls._tmp.name) / "config.json"
        cfg.write_text('{"language":"zh","theme":"dark","net_float_on":false}', encoding="utf-8")
        os.environ["MCTOOL_CONFIG"] = str(cfg)
        from utils import config as _c
        _c.CONFIG_FILE = cfg
        from ui.qt_main.window import QtMainWindow
        cls.W = QtMainWindow

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_start_button_lifecycle_and_toast(self):
        w = self.W()
        try:
            w.show()
            pump(30)
            self.assertIsInstance(w.start_btn, fb.FlipButton)
            w.dry_run_check.setChecked(not w.dry_run_check.isChecked())
            self.assertEqual(w.start_btn._dry, w.dry_run_check.isChecked())
            self.assertEqual(w._toast_host.count(), 1)          # 开关提示走浮层卡片
            w.dry_run_check.setChecked(not w.dry_run_check.isChecked())
            self.assertEqual(w._toast_host.count(), 1)          # 同 key 原地更新
            w.start_btn.set_feel("crisp")
            w._migration_running = True
            w.start_btn.setEnabled(False)
            w.start_btn.flip_to_back("⏳ 准备中...")
            pump(fb.PRESETS["crisp"]["ms"] + 100)
            self.assertTrue(w.start_btn.is_back())
            w._unlock_after_prepare()
            pump(fb.PRESETS["crisp"]["ms"] + 100)
            self.assertFalse(w.start_btn.is_back())
            # 同 Tk：正面文案随「模拟运行」状态变（默认开着模拟运行）
            want = "🚀 模拟运行" if w.dry_run_check.isChecked() else "🚀 开始迁移"
            self.assertEqual(w.start_btn.text(), want)
            self.assertTrue(w.start_btn.isEnabled())
            w.config["toast_on"] = False
            w.toast("关掉之后不弹", "info")
            self.assertEqual(w._toast_host.count(), 1)
        finally:
            w._migration_running = False
            w.hide()
            w._close_session_log()      # 同真实退出路径:关掉会话日志文件
            w.deleteLater()
            pump(30)


if __name__ == "__main__":
    unittest.main()
