# -*- coding: utf-8 -*-
"""背景图模块的边界回归（82629eb 审查发现）。

四条都只有「真跑一遍」才看得出来：
  · 超高/超宽的原图按 cover 放大后位图会失控（1080x12000 铺 1920x1080 = 1920x21333）；
  · 分数 DPR 下 round() 让底/右露 1 个物理像素的主题底色；
  · 每轮「清除背景图 → 重选」漏一个 _GlassFitter；
  · 窗口销毁后 _INSTALLED 里还留着它，再改图就在已删除的 C++ 对象上调方法。
"""
import os
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_tmp = tempfile.TemporaryDirectory(prefix="mctool-qt-backdrop-fixes-")
CFG = Path(_tmp.name) / "config.json"
CFG.write_text('{"language":"zh","theme":"dark","net_float_on":false}', encoding="utf-8")
os.environ["MCTOOL_CONFIG"] = str(CFG)
os.environ["MCTOOL_LANG"] = "zh"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

from _testcfg import use_config as _use_config   # noqa: E402
from _testcfg import install_qt_autorelease      # noqa: E402
install_qt_autorelease()
_CFG_PATH = os.environ["MCTOOL_CONFIG"]


def setUpModule():
    _use_config(_CFG_PATH)


from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

THEME = {"bg": "#2e2e2e"}


def pump(ms):
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        APP.processEvents(QtCore.QEventLoop.AllEvents, 5)
        time.sleep(0.002)


def _flush_deletes():
    APP.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
    pump(30)


def _make_image(path, w, h, color="#3366cc"):
    img = QtGui.QImage(w, h, QtGui.QImage.Format_RGB32)
    img.fill(QtGui.QColor(color))
    assert img.save(str(path))
    return str(path)


class _DprBackdrop(object):
    """把 DPR 钉死的子类：离屏平台恒为 1，不覆盖就测不到分数缩放那条分支。"""


def _dpr_class(base, dpr):
    class _Fixed(base):
        def devicePixelRatioF(self):
            return dpr
    return _Fixed


class CoverCropTests(unittest.TestCase):
    def test_extreme_tall_image_is_cropped_before_scaling(self):
        from ui.qt_main import backdrop
        path = _make_image(Path(_tmp.name) / "tall.png", 200, 20000)
        bd = backdrop.Backdrop(theme=THEME)
        bd.set_path(path)
        bd.resize(800, 600)
        pm = bd._scaled()
        self.assertFalse(pm.isNull())
        dpr = float(pm.devicePixelRatio() or 1.0)
        # 裁到最多 2 倍窗口：高度不能是 20000/200*800 那种几十万像素
        self.assertLessEqual(pm.height() / dpr, 600 * backdrop._MAX_OVERFLOW + 2,
                             "超高图没有被裁，缓存位图高 %d" % (pm.height() / dpr))
        # 但仍然要盖住整个窗口
        self.assertGreaterEqual(pm.width() / dpr, 800)
        self.assertGreaterEqual(pm.height() / dpr, 600)
        bd.deleteLater()
        pump(10)

    def test_extreme_wide_image_is_cropped_before_scaling(self):
        from ui.qt_main import backdrop
        path = _make_image(Path(_tmp.name) / "wide.png", 20000, 200)
        bd = backdrop.Backdrop(theme=THEME)
        bd.set_path(path)
        bd.resize(600, 800)
        pm = bd._scaled()
        dpr = float(pm.devicePixelRatio() or 1.0)
        self.assertLessEqual(pm.width() / dpr, 600 * backdrop._MAX_OVERFLOW + 2)
        self.assertGreaterEqual(pm.height() / dpr, 800)
        bd.deleteLater()
        pump(10)

    def test_normal_aspect_is_not_cropped(self):
        """正常照片不能被裁：裁了取景滑块就看得到「图边没了」。"""
        from ui.qt_main import backdrop
        path = _make_image(Path(_tmp.name) / "normal.png", 1600, 1200)
        bd = backdrop.Backdrop(theme=THEME)
        bd.set_path(path)
        bd.resize(800, 600)
        pm = bd._scaled()
        dpr = float(pm.devicePixelRatio() or 1.0)
        self.assertAlmostEqual(pm.width() / pm.height(), 1600 / 1200.0, delta=0.01)
        self.assertAlmostEqual(pm.width() / dpr, 800 * dpr, delta=2)
        bd.deleteLater()
        pump(10)


class FractionalDprTests(unittest.TestCase):
    def test_cache_covers_the_widget_at_125_percent(self):
        """901x701 @125%：round() 会把 876.25 变成 876（=700.8 逻辑像素），底边露 1px。"""
        from ui.qt_main import backdrop
        path = _make_image(Path(_tmp.name) / "a.png", 400, 300)
        bd = _dpr_class(backdrop.Backdrop, 1.25)(theme=THEME)
        bd.set_path(path)
        bd.resize(901, 701)
        pm = bd._scaled()
        self.assertEqual(pm.devicePixelRatio(), 1.25)
        self.assertGreaterEqual(pm.width() / 1.25, 901 - 0.01)
        self.assertGreaterEqual(pm.height() / 1.25, 701 - 0.01,
                                "底边少了 %.2f 逻辑像素，会露出主题底色"
                                % (701 - pm.height() / 1.25))
        bd.deleteLater()
        pump(10)


class GlassLeakTests(unittest.TestCase):
    def test_drop_glass_deletes_the_fitter(self):
        import shiboken6
        from ui.qt_main import backdrop
        host = QtWidgets.QWidget()
        layer = backdrop._ensure_glass(host, 10)
        fit = host._bd_glass_fit
        self.assertIsNotNone(fit)
        backdrop._drop_glass(host)
        _flush_deletes()
        self.assertFalse(shiboken6.isValid(fit), "_drop_glass 没有删掉 _GlassFitter")
        self.assertIsNone(host._bd_glass)
        self.assertIsNone(host._bd_glass_fit)
        self.assertFalse(shiboken6.isValid(layer))
        host.deleteLater()
        pump(10)

    def test_repeated_toggle_does_not_accumulate_fitters(self):
        from ui.qt_main import backdrop
        host = QtWidgets.QWidget()
        for _ in range(5):
            backdrop._ensure_glass(host, 10)
            backdrop._drop_glass(host)
        _flush_deletes()
        leftovers = [c for c in host.children()
                     if isinstance(c, backdrop._GlassFitter)]
        self.assertEqual(leftovers, [], "反复开关后还挂着 %d 个 _GlassFitter" % len(leftovers))
        host.deleteLater()
        pump(10)


class _Win(QtWidgets.QWidget):
    """install() 要的最小主窗口替身。"""

    def __init__(self):
        super().__init__()
        self.theme = dict(THEME)
        self.config = {}

    def centralWidget(self):
        return self


class InstalledPruneTests(unittest.TestCase):
    def tearDown(self):
        from ui.qt_main import backdrop
        backdrop._INSTALLED.clear()
        backdrop._refresh_active()

    def test_dead_window_is_pruned_and_apply_does_not_raise(self):
        import shiboken6
        from ui.qt_main import backdrop
        win = _Win()
        bd = backdrop.install(win, path="")
        self.assertIsNotNone(bd)
        self.assertTrue(any(w is win for w, _b, _f in backdrop._INSTALLED))
        win.deleteLater()
        _flush_deletes()
        self.assertFalse(shiboken6.isValid(win))
        # 以前这里会在已删除的对象上调 set_path/update，抛 RuntimeError
        backdrop.apply_to_all("")
        backdrop.set_offset_all(0, 0)
        backdrop.uninstall(win)                       # 也访问 centralWidget()
        self.assertFalse(any(w is win for w, _b, _f in backdrop._INSTALLED))
        self.assertFalse(backdrop.is_active_for(win))

    def test_is_active_for_ignores_another_windows_image(self):
        from ui.qt_main import backdrop
        win = _Win()
        other = _Win()
        backdrop.install(win, path=_make_image(Path(_tmp.name) / "b.png", 40, 40))
        backdrop.install(other, path="")
        self.assertTrue(backdrop.is_active_for(win))
        self.assertFalse(backdrop.is_active_for(other))
        backdrop.uninstall(win)
        backdrop.uninstall(other)


class SettingsRejectsBadImageTests(unittest.TestCase):
    def _stub(self):
        calls = []
        stub = types.SimpleNamespace(
            _cfg={"main_bg_image": "old.png"},
            _parent_win=types.SimpleNamespace(toast=lambda *a: calls.append(a)),
            _sync_bg_row=lambda: None,
        )
        return stub, calls

    def test_unreadable_file_is_refused_before_writing_config(self):
        from ui.qt_main import backdrop
        from ui.qt_main.settings import SettingsDialog
        stub, calls = self._stub()
        with mock.patch.object(backdrop, "apply_to_all") as apply:
            SettingsDialog._set_background(stub, str(Path(_tmp.name) / "missing.png"))
        apply.assert_not_called()
        self.assertEqual(stub._cfg["main_bg_image"], "old.png")
        self.assertTrue(calls, "读不出来时应当给一条提示")

    def test_valid_file_is_applied(self):
        from ui.qt_main import backdrop
        from ui.qt_main.settings import SettingsDialog
        path = _make_image(Path(_tmp.name) / "ok.png", 40, 40)
        stub, calls = self._stub()
        with mock.patch.object(backdrop, "apply_to_all") as apply:
            SettingsDialog._set_background(stub, path)
        apply.assert_called_once_with(path)
        self.assertEqual(stub._cfg["main_bg_image"], path)
        self.assertEqual(calls, [])

    def test_valid_video_file_is_applied_and_empty_video_refused(self):
        from ui.qt_main import backdrop
        from ui.qt_main.settings import SettingsDialog
        empty_mp4 = Path(_tmp.name) / "empty.mp4"
        empty_mp4.write_bytes(b"")
        stub, calls = self._stub()
        with mock.patch.object(backdrop, "apply_to_all") as apply:
            SettingsDialog._set_background(stub, str(empty_mp4))
        apply.assert_not_called()
        self.assertTrue(calls, "0 字节视频应当被拒绝并提示")

        good_mp4 = Path(_tmp.name) / "fake_good.mp4"
        good_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32)
        stub2, calls2 = self._stub()
        with mock.patch.object(backdrop, "has_multimedia", return_value=True), \
             mock.patch.object(backdrop, "apply_to_all") as apply:
            SettingsDialog._set_background(stub2, str(good_mp4))
        apply.assert_called_once_with(str(good_mp4))
        self.assertEqual(stub2._cfg["main_bg_image"], str(good_mp4))
        self.assertEqual(calls2, [])

        # 缺 QtMultimedia 时必须明确拒绝视频，不能写进配置
        stub3, calls3 = self._stub()
        with mock.patch.object(backdrop, "has_multimedia", return_value=False), \
             mock.patch.object(backdrop, "apply_to_all") as apply:
            SettingsDialog._set_background(stub3, str(good_mp4))
        apply.assert_not_called()
        self.assertTrue(calls3, "缺少多媒体组件时应当提示")


class AnimatedBackdropTests(unittest.TestCase):
    """动态壁纸（GIF 动图 + MP4 视频）加载、渲染、自动暂停与资源释放回归。"""

    def tearDown(self):
        from utils import fx
        from ui.qt_main import backdrop
        fx.set_level("standard")
        for w, _b, _f in list(backdrop._INSTALLED):
            try:
                backdrop.uninstall(w)
            except Exception:
                pass
        backdrop._INSTALLED.clear()
        backdrop._refresh_active()

    def test_video_mode_loads_draws_pauses_and_releases(self):
        from utils import fx
        from ui.qt_main import backdrop

        class _Sig:
            def __init__(self):
                self._slots = []
            def connect(self, fn):
                self._slots.append(fn)
            def disconnect(self, fn=None):
                if fn is None:
                    self._slots.clear()
                elif fn in self._slots:
                    self._slots.remove(fn)
            def emit(self, *a):
                for fn in list(self._slots):
                    fn(*a)

        class _FakeSink:
            def __init__(self, _parent=None):
                self.videoFrameChanged = _Sig()
                self.deleted = False
            def blockSignals(self, _b):
                pass
            def deleteLater(self):
                self.deleted = True

        class _FakePlayer:
            Infinite = -1
            PlayingState = 1
            PausedState = 2
            StoppedState = 0
            InvalidMedia = 6
            EndOfMedia = 5
            instances = []

            def __init__(self, _parent=None):
                self.errorOccurred = _Sig()
                self.mediaStatusChanged = _Sig()
                self.sink = None
                self.source = None
                self.loops = None
                self.audio_called = False
                self.state = self.StoppedState
                self.deleted = False
                _FakePlayer.instances.append(self)
            def setAudioOutput(self, _a):
                self.audio_called = True
            def setVideoSink(self, s):
                self.sink = s
            def setLoops(self, n):
                self.loops = n
            def setSource(self, url):
                self.source = url
            def play(self):
                self.state = self.PlayingState
            def pause(self):
                self.state = self.PausedState
            def stop(self):
                self.state = self.StoppedState
            def playbackState(self):
                return self.state
            def blockSignals(self, _b):
                pass
            def deleteLater(self):
                self.deleted = True

        class _FakeFrame:
            def __init__(self, color):
                self._img = QtGui.QImage(160, 90, QtGui.QImage.Format_RGB32)
                self._img.fill(QtGui.QColor(color))
            def isValid(self):
                return True
            def toImage(self):
                return self._img

        fake_mm = types.SimpleNamespace(QMediaPlayer=_FakePlayer, QVideoSink=_FakeSink)
        mp4 = Path(_tmp.name) / "demo.mp4"
        mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)

        win = _Win()
        win.resize(320, 200)
        win.show()
        win.activateWindow()
        pump(30)
        self.addCleanup(win.deleteLater)

        with mock.patch.object(backdrop, "_qt_multimedia", return_value=fake_mm):
            bd = backdrop.install(win, path=str(mp4))
            self.assertIsNotNone(bd)
            self.assertTrue(bd.is_video())
            self.assertTrue(bd.is_animated())
            self.assertTrue(bd.has_image())
            self.assertTrue(backdrop.is_active_for(win))

            player = _FakePlayer.instances[-1]
            self.assertFalse(player.audio_called, "动态壁纸必须默认静音，不能挂 QAudioOutput")
            self.assertEqual(player.loops, _FakePlayer.Infinite)

            # 中灰视频在深色下略暗、浅色下略亮，避免恢复成图片的重遮罩。
            frame = _FakeFrame("#808080")
            player.sink.videoFrameChanged.emit(frame)
            img = QtGui.QImage(bd.size(), QtGui.QImage.Format_ARGB32)
            for bg, expected in (("#2e2e2e", 115), ("#f0f0f0", 146)):
                bd.set_theme({"bg": bg})
                bd.render(img)
                for channel in img.pixelColor(bd.rect().center()).getRgb()[:3]:
                    self.assertAlmostEqual(channel, expected, delta=1)

            # fx="off" 立即暂停；切回 standard 续播（在激活窗口状态下）
            fx.set_level("off")
            backdrop.sync_fx_all()
            self.assertEqual(player.state, _FakePlayer.PausedState)
            self.assertFalse(bd.is_playing())

            # 切回 standard：即使主窗口失焦（例如打开设置窗或切到其它窗口），只要未隐藏就继续播放
            fx.set_level("standard")
            with mock.patch.object(win, "isActiveWindow", return_value=False):
                backdrop.sync_fx_all()
                self.assertEqual(player.state, _FakePlayer.PlayingState, "窗口可见但失焦时不应暂停背景视频")
                self.assertTrue(bd.is_playing())

            # 最小化 / 隐藏时才自动暂停
            with mock.patch.object(win, "isMinimized", return_value=True):
                bd.sync_playback()
                self.assertEqual(player.state, _FakePlayer.PausedState)
            bd.sync_playback()
            self.assertEqual(player.state, _FakePlayer.PlayingState)
            win.hide()
            pump(20)
            self.assertEqual(player.state, _FakePlayer.PausedState)

            # 清空背景时彻底停播并释放 player / sink
            sink = player.sink
            backdrop.apply_to_all("")
            self.assertFalse(bd.is_video())
            self.assertFalse(bd.has_image())
            self.assertEqual(player.state, _FakePlayer.StoppedState)
            self.assertIsNone(player.sink)
            self.assertTrue(player.deleted)
            self.assertTrue(sink.deleted)

    def test_video_mode_does_not_attach_graphics_effects_to_sibling_cards(self):
        """不能给兄弟卡片挂 QGraphicsEffect：1.25x/1.5x 分数缩放下离屏缓存与直绘切换会引发文字像素跳动。"""
        from ui.qt_main import backdrop
        win = _Win()
        win.resize(320, 200)
        card = QtWidgets.QWidget(win.centralWidget())
        card.setGeometry(10, 10, 200, 80)
        lbl = QtWidgets.QLabel("hello", card)
        lbl.setGeometry(4, 4, 120, 24)
        win.show()
        pump(20)
        self.addCleanup(win.deleteLater)

        bd = backdrop.install(win, path="")
        self.assertIsNotNone(bd)
        self.assertIsNone(card.graphicsEffect(), "兄弟卡片必须直绘，不能挂离屏 QGraphicsEffect 导致缩放跳动")
        backdrop.uninstall(win)

    def test_anim_fps_uncapped_and_scroll_keeps_full_window_video_in_sync(self):
        from utils import anim
        from ui import qt_big_view
        from ui.qt_main import backdrop

        # 1) 不再把高刷显示器封顶在 240Hz
        self.assertEqual(anim.FPS_CAP, 0)
        with mock.patch.object(anim, "refresh_hz", return_value=360):
            self.assertEqual(anim.frame_ms(), 3)
        with mock.patch.object(anim, "refresh_hz", return_value=480):
            self.assertEqual(anim.frame_ms(), 2)

        # 2) 平滑滚动期间，视频帧必须照常触发整窗 update()，绝不能只更新内存导致
        #    “列表框内视频在动、外部区域定格”的画面分裂。
        win = _Win()
        win.resize(320, 200)
        win.show()
        pump(20)
        self.addCleanup(win.deleteLater)
        bd = backdrop.install(win, path="")
        bd._video_active = True
        bd._video_failed = False

        class _StubWorker:
            def take_latest(self):
                im = QtGui.QImage(64, 36, QtGui.QImage.Format_RGB32)
                im.fill(QtGui.QColor("#11aa22"))
                return im, QtGui.QImage(), 0.0

        bd._video_worker = _StubWorker()
        updates = []
        bd.update = lambda *a, **kw: updates.append(1)

        with mock.patch.object(qt_big_view, "active_scroll_count", return_value=1):
            bd._on_worker_frame()
        self.assertEqual(len(updates), 1, "滚动期间也必须同步刷新整窗视频，避免内外分裂")
        self.assertFalse(bd._video_img.isNull())

        bd._video_worker = None
        bd._video_active = False
        backdrop.uninstall(win)

    def test_multiframe_gif_uses_qmovie_and_pauses_on_fx_off(self):
        from PIL import Image
        from utils import fx
        from ui.qt_main import backdrop

        gif = Path(_tmp.name) / "anim.gif"
        f1 = Image.new("RGB", (80, 60), (255, 0, 0))
        f2 = Image.new("RGB", (80, 60), (0, 0, 255))
        f1.save(str(gif), save_all=True, append_images=[f2], duration=40, loop=0)

        win = _Win()
        win.resize(240, 160)
        win.show()
        pump(20)
        self.addCleanup(win.deleteLater)

        with mock.patch.object(win, "isActiveWindow", return_value=True):
            bd = backdrop.install(win, path=str(gif))
            self.assertIsNotNone(bd)
            self.assertTrue(bd.has_image())
            self.assertTrue(bd.is_animated())
            self.assertFalse(bd.is_video())
            self.assertTrue(bd.is_playing())

            # 渲染一帧应看到动图色块（首帧红或次帧蓝）透出，明显异于灰底
            img = QtGui.QImage(bd.size(), QtGui.QImage.Format_ARGB32)
            bd.render(img)
            c = QtGui.QColor(img.pixel(bd.width() // 2, bd.height() // 2))
            self.assertGreater(abs(c.red() - c.blue()), 40, "GIF 动图帧应当透出红或蓝")

            fx.set_level("off")
            backdrop.sync_fx_all()
            self.assertFalse(bd.is_playing(), "fx=off 时动图应当定格暂停")

            backdrop.uninstall(win)
            self.assertFalse(backdrop.is_active_for(win))

    def test_cover_draw_rects_respects_overflow_and_offset(self):
        from ui.qt_main import backdrop
        # 极端宽图 4000x400 在 400x400 窗口：源图应先按 _MAX_OVERFLOW=2.0 裁剪到 800x400
        src_r, dst_r = backdrop._cover_draw_rects(4000, 400, 400, 400, 0, 0)
        self.assertAlmostEqual(src_r.width(), 800.0, 1)
        self.assertAlmostEqual(dst_r.width(), 800.0, 1)
        self.assertAlmostEqual(dst_r.x(), -200.0, 1)
        # -100 取最左，+100 取最右
        _, left_r = backdrop._cover_draw_rects(4000, 400, 400, 400, -100, 0)
        _, right_r = backdrop._cover_draw_rects(4000, 400, 400, 400, 100, 0)
        self.assertAlmostEqual(left_r.x(), 0.0, 1)
        self.assertAlmostEqual(right_r.x(), -400.0, 1)


class EventFilterReattachTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui.qt_main.window import QtMainWindow
        cls.W = QtMainWindow

    def test_showing_again_reattaches_the_app_filter(self):
        w = self.W()
        self.addCleanup(self._close, w)
        w.show()
        pump(30)
        self.assertTrue(getattr(w, "_app_filter_on", False))
        w.hide()
        w._detach_app_event_filter()
        self.assertFalse(w._app_filter_on)
        w.show()
        pump(30)
        self.assertTrue(w._app_filter_on, "窗口再次显示后没有把事件过滤器装回去")

    @staticmethod
    def _close(w):
        w.hide()
        w._close_session_log()
        w.deleteLater()
        pump(20)


if __name__ == "__main__":
    unittest.main()
