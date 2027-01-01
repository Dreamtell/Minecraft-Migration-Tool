"""视频层回归。默认离屏，设置 QT_QPA_PLATFORM=windows 可实测 GPU 和合成。"""
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_tmp = tempfile.TemporaryDirectory(prefix="mctool-video-gl-")
_cfg = Path(_tmp.name) / "config.json"
_cfg.write_text('{"language":"zh","theme":"dark","net_float_on":false}', encoding="utf-8")
os.environ.update(MCTOOL_CONFIG=str(_cfg), MCTOOL_LANG="zh")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

from _testcfg import install_qt_autorelease, use_config
install_qt_autorelease()

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from ui.qt_main import backdrop


def setUpModule():
    use_config(str(_cfg))


app = W.QApplication.instance() or W.QApplication([])
try:
    from PySide6 import QtMultimedia as mm
    from ui.qt_main.video_gl import VideoPlanes
except ImportError:
    mm = None


def _frame(y, u=128, v=128, planar=False, full=False):
    # 非 16 对齐的宽度刻意覆盖行尾 padding，避免下行内容向右漂。
    fmt = mm.QVideoFrameFormat
    pf = fmt.PixelFormat.Format_YUV420P if planar else fmt.PixelFormat.Format_NV12
    desc = fmt(C.QSize(126, 64), pf)
    desc.setColorSpace(fmt.ColorSpace_BT709)
    desc.setColorRange(fmt.ColorRange_Full if full else fmt.ColorRange_Video)
    frame = mm.QVideoFrame(desc)
    assert frame.map(mm.QVideoFrame.WriteOnly)
    try:
        for i in range(frame.planeCount()):
            entry = bytes(([y], [u], [v])[i] if planar or i == 0 else [u, v])
            buf = frame.bits(i)
            buf[:] = entry * (len(buf) // len(entry))
    finally:
        frame.unmap()
    return frame


def _pump(ms=50):
    loop = C.QEventLoop()
    C.QTimer.singleShot(ms, loop.quit)
    loop.exec()


@unittest.skipUnless(mm, "未安装 QtMultimedia 或 QtOpenGL")
class VideoTimingTests(unittest.TestCase):
    def test_windows_policy_only_claims_an_unmanaged_timer_bit(self):
        import ctypes
        kernel = mock.Mock()
        masks = [1, 1]  # 已有执行速度策略

        def read(_proc, _kind, state, _size):
            state._obj[1:] = masks
            return 1

        def write(_proc, _kind, state, _size):
            masks[:] = state._obj[1:]
            return 1

        kernel.GetProcessInformation.side_effect = read
        kernel.SetProcessInformation.side_effect = write
        with mock.patch.object(backdrop, "os") as system, \
                mock.patch.object(ctypes, "WinDLL", return_value=kernel, create=True):
            system.name = "nt"
            self.assertTrue(backdrop._respect_timer_resolution(True))
            self.assertEqual(masks, [5, 1])  # 控制 IGNORE，但不启用 IGNORE
            self.assertFalse(backdrop._respect_timer_resolution(True))
            self.assertTrue(backdrop._respect_timer_resolution(False))
            self.assertEqual(masks, [1, 1])
            masks[:] = [4, 4]
            self.assertFalse(backdrop._respect_timer_resolution(True))
            kernel.GetProcessInformation.side_effect = OSError()
            self.assertFalse(backdrop._respect_timer_resolution(True))
            self.assertEqual(kernel.SetProcessInformation.call_count, 2)

    def test_visible_videos_share_policy_until_last_pause(self):
        from utils import anim
        a, b = backdrop.Backdrop(), backdrop.Backdrop()
        for bg in (a, b):
            self.addCleanup(bg.deleteLater)
        with mock.patch.object(backdrop, "_respect_timer_resolution", return_value=True) as policy, \
                mock.patch.object(anim, "hold") as hold, mock.patch.object(anim, "release") as release:
            try:
                for bg in (a, b):
                    bg._video_active = True
                    bg._player = mock.Mock()
                    with mock.patch.object(bg, "_should_play", return_value=True):
                        bg.sync_playback()
                        bg.sync_playback()
                a._pause_media()
                a.stop_media()
                policy.assert_called_once_with(True)
                b.stop_media()
                self.assertEqual(policy.call_args_list, [mock.call(True), mock.call(False)])
                self.assertEqual(hold.call_count, 2)
                self.assertEqual(release.call_count, 2)
            finally:
                a.stop_media()
                b.stop_media()

    def test_inactive_decorations_yield_but_hover_and_focus_still_respond(self):
        from ui.qt_main.grad_button import GradientButton
        win = W.QWidget()
        self.addCleanup(win.deleteLater)
        btn = GradientButton(parent=win)
        with mock.patch.object(win, "isVisible", return_value=True), \
                mock.patch.object(win, "isActiveWindow", return_value=False) as active, \
                mock.patch.object(btn, "underMouse", return_value=False) as hover, \
                mock.patch.object(btn, "update") as update:
            btn._update_decoration(1.)
            btn._update_decoration(1.004)
            self.assertEqual(update.call_count, 1)
            hover.return_value = True
            btn._update_decoration(1.008)
            active.return_value = True
            hover.return_value = False
            btn._update_decoration(1.012)
            self.assertEqual(update.call_count, 3)


@unittest.skipUnless(mm, "未安装 QtMultimedia 或 QtOpenGL")
class VideoQueueTests(unittest.TestCase):
    def setUp(self):
        self.worker = backdrop._VideoWorker(mm)
        self.addCleanup(self.worker.deleteLater)
        self.addCleanup(self.worker.shutdown)
        self.worker._on_frame = mock.Mock()
        for i in range(2):
            player, sink = self.worker._make_pair(i, C.QUrl())
            self.worker._players.append(player)
            self.worker._sinks.append(sink)

    def test_slow_consumer_queues_only_one_notification_per_sink(self):
        worker = self.worker
        notifications = []
        worker._frameAvailable.connect(notifications.append, C.Qt.DirectConnection)

        def decode():
            for n in range(120):
                for i, sink in enumerate(worker._sinks):
                    frame = _frame(64)
                    frame.setStartTime(n * 1000 + i)
                    sink.setVideoFrame(frame)

        # 模拟工作线程忙于读回纹理，解码器连续送帧。未处理的事件绝不能持有 240 张图。
        thread = threading.Thread(target=decode)
        thread.start()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        worker._on_frame.assert_not_called()
        self.assertEqual(notifications, [0, 1])
        _pump(10)
        self.assertEqual([(i, f.startTime()) for (i, f), _ in worker._on_frame.call_args_list],
                         [(0, 119000), (1, 119001)])
        self.assertFalse(any(worker._frame_pending))

    def test_frame_arriving_during_conversion_is_delivered_and_shutdown_drops_pending(self):
        worker = self.worker
        sink = worker._sinks[0]
        values = []

        def consume(idx, frame):
            values.append(frame.startTime())
            if len(values) == 1:
                for n in (2, 3):
                    newer = _frame(100)
                    newer.setStartTime(n)
                    sink.setVideoFrame(newer)

        worker._on_frame.side_effect = consume
        first = _frame(50)
        first.setStartTime(1)
        sink.setVideoFrame(first)
        _pump(15)
        self.assertEqual(values, [1, 3])
        worker._emit_latest(first.toImage())
        sink.setVideoFrame(_frame(200))
        self.assertTrue(worker._frame_pending[0])
        worker.shutdown()
        _pump(10)
        self.assertEqual(values, [1, 3])
        self.assertTrue(worker.take_latest()[0].isNull())
        self.assertFalse(any(worker._frame_pending))


class PlaneTests(unittest.TestCase):
    def test_copy_unmaps_and_preserves_stride_and_chroma(self):
        for planar in (False, True):
            frame = _frame(50, 100, 170, planar, full=True)
            data = VideoPlanes.copy_from(frame, mm)
            self.assertFalse(frame.isMapped())
            self.assertTrue(data.bt709 and data.full)
            self.assertEqual(len(data.planes), 3 if planar else 2)
            for w, h, channels, stride, buf in data.planes:
                self.assertGreaterEqual(stride, w)
                self.assertEqual(len(buf), ((h - 1)*stride + w)*channels)
            self.assertEqual(data.planes[0][-1][-1], 50)
            self.assertEqual(data.planes[1][-1][0], 100)
            self.assertEqual(data.planes[-1][-1][-1], 170)
            self.assertEqual(data.toImage().size(), C.QSize(126, 64))

    @unittest.skipUnless(mm, "需要 QtMultimedia")
    def test_popup_preview_scales_planes_and_matches_shader_color_ranges(self):
        for planar in (False, True):
            for bt709, full, expected in (
                    (False, False, (165, 79, 21)), (False, True, (159, 83, 33)),
                    (True, False, (173, 84, 18)), (True, True, (166, 87, 29))):
                with self.subTest(planar=planar, bt709=bt709, full=full):
                    data = VideoPlanes.copy_from(_frame(100, 90, 170, planar, full), mm)
                    data.bt709 = bt709
                    image = data.preview_image(42)
                    self.assertEqual(image.size(), C.QSize(42, 21))
                    for x, y in ((0, 0), (41, 20)):
                        got = image.pixelColor(x, y).getRgb()[:3]
                        for actual, target in zip(got, expected):
                            self.assertAlmostEqual(actual, target, delta=1)

    def test_unsupported_frame_uses_existing_converter(self):
        worker = backdrop._VideoWorker(mm)
        worker.plane_reader = VideoPlanes.copy_from
        image = G.QImage(80, 60, G.QImage.Format_RGB32)
        image.fill(C.Qt.red)
        result = worker._read_frame(mm.QVideoFrame(image))
        self.assertIsNone(worker.plane_reader)
        self.assertEqual(result.pixelColor(0, 0), G.QColor(C.Qt.red))

    def test_opt_out_never_creates_a_gl_child(self):
        bg = backdrop.Backdrop()
        worker = backdrop._VideoWorker(mm)
        with mock.patch.dict(os.environ, MCTOOL_VIDEO_GPU="0"):
            bg._start_video_layer(worker)
        self.assertIsNone(bg._video_layer)
        self.assertIsNone(worker.plane_reader)
        bg.deleteLater()

    def test_failed_layer_start_leaves_worker_on_image_path(self):
        bg = backdrop.Backdrop()
        self.addCleanup(bg.deleteLater)
        worker = backdrop._VideoWorker(mm)
        with mock.patch.dict(os.environ, MCTOOL_VIDEO_GPU="1"), \
                mock.patch.object(G.QGuiApplication, "platformName", return_value="windows"), \
                mock.patch.object(backdrop.qt_gpu, "_supported", return_value=True), \
                mock.patch("ui.qt_main.video_gl.VideoLayer") as layer:
            layer.return_value.show.side_effect = RuntimeError("GL startup failed")
            bg._start_video_layer(worker)
            layer.return_value.deleteLater.assert_called_once()
        self.assertIsNone(bg._video_layer)
        self.assertIsNone(worker.plane_reader)
        self.assertIsInstance(worker._read_frame(_frame(100)), G.QImage)

    def test_latest_frame_and_overlap_remain_paired(self):
        worker = backdrop._VideoWorker(mm)
        worker.plane_reader = VideoPlanes.copy_from
        a, b = [worker._read_frame(_frame(y)) for y in (40, 200)]
        worker._emit_latest(a)
        worker._emit_latest(a, b, 0.5)
        self.assertEqual(worker.take_latest(), (a, b, 0.5))
        worker._emit_latest(b)
        base, blend, opacity = worker.take_latest()
        self.assertIs(base, b)
        self.assertTrue(blend.isNull())
        self.assertEqual(opacity, 0.0)

    def test_only_idle_decorations_yield_for_lists_and_log_with_or_without_video(self):
        from ui.qt_main.grad_button import GradientButton
        win = W.QWidget()
        self.addCleanup(win.deleteLater)
        btn = GradientButton(parent=win)
        win.config_text = mock.Mock(_sw_active=True)
        with mock.patch.object(btn, "underMouse", return_value=False) as hover, \
                mock.patch.object(btn, "update") as update:
            btn._update_decoration(1.0)
            btn._update_decoration(1.007)
            self.assertEqual(update.call_count, 1)
            btn._update_decoration(1.04)
            hover.return_value = True
            btn._update_decoration(1.045)
            hover.return_value = False
            btn._holo_scanning = True
            btn._update_decoration(1.05)
            btn._holo_scanning = False
            win.config_text._sw_active = False
            win.log_text = mock.Mock(_sw_active=True)
            btn._update_decoration(1.055)
            self.assertEqual(update.call_count, 4)
            win.log_text._sw_active = False
            btn._update_decoration(1.06)
            self.assertEqual(update.call_count, 5)


@unittest.skipUnless(mm and app.platformName() == "windows", "需要 Windows 桌面 OpenGL")
class NativeTests(unittest.TestCase):
    def setUp(self):
        self.win = w = W.QMainWindow()
        w.setAttribute(C.Qt.WA_ShowWithoutActivating)
        w.setWindowFlags(C.Qt.Tool | C.Qt.FramelessWindowHint |
                         C.Qt.WindowDoesNotAcceptFocus | C.Qt.WindowTransparentForInput)
        screen = w.screen().availableGeometry()
        w.move(screen.right() - 2, screen.bottom() - 2)
        w.resize(160, 100)
        w.setCentralWidget(W.QWidget())
        self.bg = bg = backdrop.install(w, "")
        self.addCleanup(self._dispose)
        self.worker = backdrop._VideoWorker(mm)
        bg._start_video_layer(self.worker)
        w.show()
        _pump(100)
        self.assertIsNotNone(bg._video_layer)
        self.assertTrue(bg._video_layer.isValid())
        bg._video_worker = self.worker
        bg._video_active = True

    def _dispose(self):
        self.bg._video_worker = None
        backdrop.uninstall(self.win)
        self.win.hide()
        self.win.deleteLater()
        _pump(20)

    def _send(self, a, b=None, opacity=0.0):
        self.worker._emit_latest(self.worker._read_frame(a),
                                 self.worker._read_frame(b) if b is not None else None, opacity)
        self.bg._on_worker_frame()
        _pump()

    def _pixel(self):
        return self.bg._video_layer.grabFramebuffer().pixelColor(5, 5)

    def test_blend_color_and_transparent_capture(self):
        self._send(_frame(16))
        black = self._pixel()
        self._send(_frame(235, planar=True))
        white = self._pixel()
        self.assertGreater(white.red() - black.red(), 210)
        self._send(_frame(16), _frame(235), 0.5)
        mid = self._pixel()
        self.assertAlmostEqual(mid.red(), (white.red() + black.red()) / 2, delta=2)
        self.assertEqual(mid.alpha(), 255)
        self.bg.set_theme({"bg": "#ffffff"})
        _pump()
        self.assertGreater(self._pixel().red(), mid.red())
        shot = self.bg.grab_foreground().toImage()
        self.assertEqual(shot.pixelColor(4, 4).alpha(), backdrop.VIDEO_VEIL_ALPHA)
        self._send(_frame(88, 90, 210))
        self.assertGreater(self._pixel().red(), self._pixel().blue() + 120)

    def test_crossfade_keeps_both_frames_until_blend_ends(self):
        layer = self.bg._video_layer
        with mock.patch.object(layer, "_upload", wraps=layer._upload) as upload:
            self._send(_frame(16), _frame(235, planar=True), .25)
            first = self._pixel()
            self.assertEqual(upload.call_count, 5)
            # 只变混合比例或刷新图层时，两组纹理都应复用。
            upload.reset_mock()
            self.bg._video_blend_alpha = .75
            layer.request_frame()
            _pump()
            self.assertGreater(self._pixel().red(), first.red() + 90)
            upload.assert_not_called()
            self.bg._video_blend_alpha = 0.
            self.assertLess(self._pixel().red(), first.red())
            upload.assert_not_called()
            self.assertIsNone(layer._uploaded[1])
            self.assertEqual(len(layer._textures), 2)
            self.assertEqual(len(layer._sizes), 2)
            self._send(_frame(235))
            self.assertGreater(self._pixel().red(), first.red() + 120)

    def test_reveal_keeps_video_on_gpu_and_applies_veil_once(self):
        from ui.qt_main.window import _LiveThemeCover

        self._send(_frame(16))
        self.bg.set_theme({"bg": "#000000"})
        old = self.bg.grab_foreground()
        self.bg.set_theme({"bg": "#ffffff"})
        new = self.bg.grab_foreground()
        cover = _LiveThemeCover(self.win, self.bg, old)
        cover._reveal = dict(new=new, cx=5, cy=5, r=25, drawn_radius=0)
        with mock.patch.object(self.bg, "draw_media") as raster:
            cover.show()
            cover.present()
            _pump()
            self.assertLessEqual(self._pixel().red(), 1)
            self._send(_frame(235))
            self.assertGreaterEqual(self._pixel().red(), 254)
            self._send(_frame(16))
            cover.update()
            _pump()
            raster.assert_not_called()
            front = cover.front.toImage()
            self.assertEqual(front.pixelColor(5, 5).alpha(), backdrop.VIDEO_VEIL_ALPHA)
            self.assertEqual(front.pixelColor(5, 5).red(), 255)
            self.assertEqual(front.pixelColor(front.width() - 5, 5).red(), 0)
            cover.hide()
            cover.deleteLater()
            _pump()
            self.assertFalse(self.bg._video_layer.pending)
            self.assertAlmostEqual(self._pixel().red(), backdrop.VIDEO_VEIL_ALPHA, delta=1)

    def test_video_does_not_repaint_foreground(self):
        class Counter(W.QWidget):
            count = 0

            def paintEvent(self, event):
                self.count += 1

        front = Counter(self.win.centralWidget())
        front.setGeometry(30, 16, 70, 50)
        front.show()
        self._send(_frame(50))
        self.assertGreater(front.count, 0)
        start = front.count
        for y in (90, 160, 190):
            self._send(_frame(y))
            self.assertFalse(self.bg._video_layer.pending)
        self.assertEqual(front.count, start)
        self.win.resize(182, 125)
        _pump()
        self.assertEqual(self.bg._video_layer.geometry(), self.bg.rect())

    def test_scroll_shares_composition_and_last_video_frame_cannot_stall(self):
        layer = self.bg._video_layer
        self.win.config_text = mock.Mock(_sw_active=True)
        with mock.patch.object(self.bg, "update", wraps=self.bg.update) as update:
            layer.request_frame()
            layer.request_frame()
            self.assertTrue(layer._flush.isActive())
            update.assert_not_called()
            layer._compose()
            self.assertFalse(layer._flush.isActive())
            self.assertFalse(layer.pending)
            # 位置未变，没有前景绘制；末帧也必须在兜底定时器到时送去合成。
            layer.request_frame()
            self.win.config_text._sw_active = False
            _pump(80)
            self.assertFalse(layer.pending)
            self.assertFalse(layer._flush.isActive())

    def test_gpu_failure_preserves_frame_and_returns_to_raster(self):
        self._send(_frame(120))
        self.bg._video_layer._fail()
        _pump()
        self.assertIsNone(self.bg._video_layer)
        self.assertIsNone(self.worker.plane_reader)
        self.assertFalse(self.bg._current_anim_image().isNull())
        self.assertTrue(self.bg.is_video())
        self._send(_frame(160))
        self.assertIsInstance(self.bg._video_img, G.QImage)

    def test_foreground_reuses_frame_and_fails_independently(self):
        from ui import qt_gpu

        class Front(W.QWidget):
            broken = False

            def draw(self, painter):
                if self.broken:
                    raise RuntimeError("overlay")
                painter.fillRect(self.rect(), C.Qt.red)

        self._send(_frame(16))
        layer = self.bg._video_layer
        front = Front(self.win)
        front.setGeometry(0, 0, 40, 40)
        front.show()
        overlay = qt_gpu.VideoOverlay(front, front.draw)
        with mock.patch.object(layer, "_upload", wraps=layer._upload) as upload:
            self.assertTrue(overlay.start(layer))
            self.assertTrue(overlay.start(layer))
            self.assertEqual(layer.overlays, [overlay])
            _pump()
            self.assertEqual(self._pixel(), G.QColor(C.Qt.red))
            upload.assert_not_called()
            # 换肤快照绘制时，普通前景不能从它下方透出。
            layer.set_foreground_veil(True)
            _pump()
            self.assertLessEqual(self._pixel().red(), 1)
            layer.set_foreground_veil(False)
            front.broken = True
            with mock.patch.object(qt_gpu, "trace_exc") as report:
                _pump()
                report.assert_called_once()
            self.assertFalse(overlay.start(layer))
            self.assertEqual(layer.overlays, [])
            self.assertFalse(layer.failed)
            self._send(_frame(235))
            self.assertEqual(upload.call_count, 2)
            self.assertGreater(self._pixel().red(), 210)


if __name__ == "__main__":
    unittest.main()
