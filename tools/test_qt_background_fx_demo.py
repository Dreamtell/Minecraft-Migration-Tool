"""独立互动背景实验台。离屏复查渲染、分区、鼠标输入与拖窗时钟。"""
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["MCTOOL_LANG"] = "zh"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Minecraft迁移工具"))
sys.path.insert(0, str(ROOT / "tools"))

from _testcfg import flush_deferred_deletes, use_temp_config  # noqa: E402

CFG = use_temp_config("mctool-background-fx-")

from PySide6 import QtCore as C, QtGui as G, QtWidgets as Q  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from ui.qt_main import background_fx_demo as demo  # noqa: E402
from ui.qt_main.background_fx import Surface, gpt  # noqa: E402

APP = Q.QApplication.instance() or Q.QApplication([])
demo._load_preview_fonts()


def advance(scene, ticks, pointer=None):
    for _ in range(ticks):
        scene.advance(1 / 60, pointer)


class SceneTests(unittest.TestCase):
    def test_three_scenes_have_independent_idle_hover_and_click_frames(self):
        self.assertEqual(demo.scenes("gpt"), gpt.SCENES)
        self.assertEqual([s.key for s in gpt.SCENES], ["aurora", "pond", "meadow"])
        images = set()
        for cls in gpt.SCENES:
            with self.subTest(scene=cls.key):
                frames = []
                for action in ("idle", "hover", "click"):
                    scene = cls()
                    layer = Surface(scene, C.QSize(640, 360))
                    start = layer.frame.copy()
                    base = layer.base.cacheKey()
                    if action == "click":
                        scene.click(580, 340)
                    advance(scene, 28, None if action == "idle" else C.QPointF(580, 340))
                    layer.render()
                    self.assertNotEqual(layer.frame, start)
                    frames.append(bytes(layer.frame.constBits()))
                    layer.render()
                    self.assertEqual(bytes(layer.frame.constBits()), frames[-1])
                    self.assertEqual(layer.base.cacheKey(), base)
                self.assertEqual(len(set(frames)), 3)
                images.add(frames[0])
        self.assertEqual(len(images), 3)

    def test_bounded_click_effects_and_mouse_leave(self):
        for cls, name, cap in ((gpt.Aurora, "showers", 4), (gpt.Pond, "rings", 5),
                               (gpt.Meadow, "gusts", 4)):
            scene = cls()
            advance(scene, 45, C.QPointF(600, 370))
            self.assertGreater(scene.hover, .99)
            for x in range(200):
                scene.click(x, 360)
            queue = getattr(scene, name)
            self.assertEqual(len(queue), cap)
            self.assertEqual(queue[-1][1:], (199, 360))
            scene.advance(20, None)
            self.assertAlmostEqual(scene.time, .8)
            advance(scene, 180)
            self.assertFalse(queue)
            self.assertLess(scene.hover, .001)

    def test_school_and_wind_follow_pointer(self):
        pond = gpt.Pond()
        self.assertEqual(len(pond.school), 7)
        x0 = sum(fish.x for fish in pond.school) / 7
        advance(pond, 150, C.QPointF(970, 365))
        self.assertGreater(sum(fish.x for fish in pond.school) / 7, x0 + 100)
        left, right = gpt.Meadow(), gpt.Meadow()
        advance(left, 60, C.QPointF(20, 320))
        advance(right, 60, C.QPointF(1250, 320))
        self.assertGreater(right.speed, left.speed * 3)

    def test_koi_pursuit_turns_and_slows_at_different_refresh_rates(self):
        # 同一路径按秒采样。用场景坐标衡量跟随距离，以免依赖测试机的绘制性能。
        for hz in (30, 60, 120, 240):
            with self.subTest(hz=hz):
                pond = gpt.Pond()
                distances = []
                bend = 0.
                for i in range(7 * hz):
                    t = i / hz
                    point = C.QPointF(640 + 269 * math.cos(1.38 * t), 366 + 144 * math.sin(1.38 * t))
                    previous = [(f.heading, f.turn) for f in pond.school]
                    pond.advance(1 / hz, point)
                    for fish, (heading, turn) in zip(pond.school, previous):
                        self.assertLess(abs(fish.heading - heading) * hz, 9)
                        self.assertLess(abs(fish.turn - turn) * hz, 55)
                        bend = max(bend, abs(fish.spine[0] - fish.spine[-1]))
                    if t >= 2:
                        distances.append(min(math.hypot(f.x - point.x(), f.y - point.y())
                                             for f in pond.school))
                self.assertLess(sum(distances) / len(distances), 90)
                self.assertGreater(bend, .25)  # 鱼尾有滞后，转向时整条鱼不会一起旋转。
                self.assertLess(bend, 1.6)
                moving = sum(f.speed for f in pond.school)
                for _ in range(4 * hz):
                    pond.advance(1 / hz, point)
                self.assertLess(sum(f.speed for f in pond.school), moving * .4)

    def test_koi_follow_reversals_and_leave_food_before_ripples_fade(self):
        pond = gpt.Pond()
        distances = []
        for i in range(120 * 10):
            point = C.QPointF(640 - 440 * math.cos(1.74 * i / 120), 352)
            pond.advance(1 / 120, point)
            if i >= 240:
                distances.append(min(math.hypot(f.x - point.x(), f.y - point.y()) for f in pond.school))
        self.assertLess(sum(distances) / len(distances), 115)

        pond = gpt.Pond()
        advance(pond, 240, C.QPointF(351, 360))
        pond.click(351, 360)
        advance(pond, 114, C.QPointF(960, 360))
        self.assertTrue(pond.rings)
        self.assertGreater(sum(f.x for f in pond.school) / len(pond.school), 720)

    def test_hover_leaves_room_for_the_school_to_close_in_on_food(self):
        pond = gpt.Pond()
        point = C.QPointF(600, 375)

        def distance():
            total = sum((C.QPointF(f.x, f.y) - point).manhattanLength() for f in pond.school)
            return total / len(pond.school)

        advance(pond, 540, point)
        patrol = distance()
        pond.click(point.x(), point.y())
        advance(pond, 120, point)
        feeding = distance()
        self.assertLess(feeding, patrol * .85)
        advance(pond, 240, point)
        self.assertGreater(distance(), feeding)

    def test_framing_keeps_main_subject_and_inverse_mapping(self):
        for cls, point in ((gpt.Aurora, C.QPointF(906, 120)), (gpt.Pond, C.QPointF(620, 360)),
                           (gpt.Meadow, C.QPointF(919, 275))):
            for size in (C.QSize(720, 1034), C.QSize(1850, 394)):
                layer = Surface(cls(), size)
                mapped = layer.camera.map(point)
                self.assertTrue(layer.frame.rect().contains(mapped.toPoint()), cls.key)
                self.assertLess((layer.inverse.map(mapped) - point).manhattanLength(), .001)

    def test_cli_clean_capture_standalone_from_another_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "预览.png"
            result = subprocess.run(
                [sys.executable, demo.__file__, "--scene", "pond", "--clean", "--shot", str(path)],
                cwd=tmp, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            image = G.QImage(str(path))
            self.assertFalse(image.isNull())
            self.assertGreater(image.pixelColor(image.width() // 2, 5).green(), 50)


class BackgroundLabTests(unittest.TestCase):
    def setUp(self):
        self.w = demo.BackgroundLab()
        self.addCleanup(self.close_window)
        self.s = self.w.stage
        self.w.resize(920, 590)
        self.w.show()
        APP.processEvents()
        self.settle()

    def close_window(self):
        self.w.close()
        self.w.deleteLater()
        flush_deferred_deletes()

    def settle(self):
        # 主动结束连续移动的等待期，不依赖测试机调度或显示器刷新率。
        self.s.settle.stop()
        self.s.settle.timeout.emit()

    def test_mouse_uses_cropped_image_space_and_does_not_force_rendering(self):
        s = self.s
        self.w.resize(733, 884)
        self.settle()
        for index in range(3):
            self.w.select(index)
            xy = C.QPoint(341, 264)
            event = G.QMouseEvent(C.QEvent.MouseMove, C.QPointF(xy), C.QPointF(s.mapToGlobal(xy)),
                                  C.Qt.NoButton, C.Qt.NoButton, C.Qt.NoModifier)
            with patch.object(s.surface, "render") as render, patch.object(s.scene, "click") as click:
                for _ in range(50):
                    APP.sendEvent(s, event)
                self.assertIsNotNone(s.pointer)
                mapped = s.surface.camera.map(s.pointer)
                self.assertAlmostEqual(mapped.x(), xy.x() * s.surface.size.width() / s.width())
                self.assertAlmostEqual(mapped.y(), xy.y() * s.surface.size.height() / s.height())
                QTest.mouseClick(s, C.Qt.LeftButton, pos=xy)
                click.assert_called_once_with(s.pointer.x(), s.pointer.y())
                APP.sendEvent(s, C.QEvent(C.QEvent.Leave))
                self.assertIsNone(s.pointer)
                render.assert_not_called()

    def test_high_refresh_clock_and_meter_count_painted_frames_only(self):
        w, s = self.w, self.s
        w.select(1)
        self.assertFalse(s.meter.isVisible())
        with patch("ui.qt_scroll_clock.anim.refresh_hz", return_value=240) as hz, \
                patch("ui.qt_scroll_clock.anim.FPS_CAP", 0), patch.object(demo, "perf_counter") as now:
            now.return_value = 100.
            s.system_drag(True)
            s.system_drag(False)
            hz.assert_called_with(w)
            self.assertEqual(s.timer.interval(), 4)
            QTest.keyClick(w, C.Qt.Key_F3)
            self.assertTrue(s.meter.isVisible())
            # 0.5 秒内收到 120 次唤醒，实际只呈现 10 帧。
            for i in range(1, 11):
                now.return_value = 100 + i / 20
                for _ in range(12):
                    s._tick()
                s.grab()
            self.assertEqual(s.meter.text().split(), ["CPU", "20", "FPS"])
            hz.return_value = 60
            s._tick()
            s.grab()
            self.assertEqual(s.timer.interval(), 17)
            QTest.keyClick(w, C.Qt.Key_Space)
            self.assertEqual(s.meter.text(), "已暂停")
            QTest.keyClick(w, C.Qt.Key_F3)
            self.assertFalse(s.meter.isVisible())

    def test_native_drag_reuses_last_frame_and_resets_clock(self):
        s = self.s
        for index in range(3):
            self.w.select(index)
            surface, t = s.surface, s.scene.time
            frame = surface.frame.cacheKey()
            s.system_drag(True)
            self.assertFalse(s.timer.isActive())
            with patch.object(s.scene, "click") as click, patch.object(surface, "render") as render:
                for i in range(20):
                    self.w.move(10 + i, 20 + i)
                    s._tick()
                s.grab()
                QTest.mouseClick(s, C.Qt.LeftButton, pos=C.QPoint(320, 260))
                click.assert_not_called()
                render.assert_not_called()
                self.assertFalse(s.settle.isActive())
                self.assertEqual(s.scene.time, t)
                self.assertEqual(surface.frame.cacheKey(), frame)
                with patch.object(demo, "perf_counter", side_effect=[100., 100.016]):
                    s.system_drag(False)
                    self.assertTrue(s.timer.isActive())
                    for _ in range(10):
                        s._tick()
                    render.assert_not_called()
                    s.grab()  # 实际重绘时才推进一次，不积压十帧工作。
                render.assert_called_once_with()
                self.assertAlmostEqual(s.scene.time, t + .016)
                self.assertIs(s.surface, surface)

    def test_resize_then_select_keeps_frame_and_rebuilds_once(self):
        s = self.s
        old = s.surface
        with patch.object(demo.fx, "Surface", wraps=Surface) as build:
            for i in range(40):
                self.w.resize(800 + i, 530 + i)
            self.assertTrue(s.settle.isActive())
            self.w.select(2)
            self.assertFalse(s.timer.isActive())
            self.assertIs(s.surface, old)
            build.assert_not_called()
            self.settle()
            self.assertTrue(s.timer.isActive())
            build.assert_called_once_with(s.scene, s._target_size())
            self.assertIs(s.surface.scene, s.scene)
            self.assertEqual(s.scene.key, "meadow")

    def test_pause_shortcuts_and_clean_view(self):
        w, s = self.w, self.s
        QTest.keyClick(w, C.Qt.Key_Space)
        self.assertTrue(s.paused)
        QTest.keyClick(w, C.Qt.Key_Left)
        self.assertEqual(s.index, 2)
        QTest.keyClick(w, C.Qt.Key_2)
        self.assertEqual(s.index, 1)
        QTest.mouseClick(s.thumbs[0], C.Qt.LeftButton)
        self.assertEqual([b.isChecked() for b in s.thumbs], [True, False, False])
        QTest.keyClick(w, C.Qt.Key_F)
        self.assertTrue(s.clean and s.hint.isVisible())
        self.assertFalse(w.bar.isVisible() or any(b.isVisible() for b in s.thumbs))
        QTest.mouseClick(s, C.Qt.RightButton, pos=C.QPoint(440, 300))
        self.assertTrue(w.bar.isVisible())
        self.assertFalse(s.clean or s.hint.isVisible())
        w.view.click()
        QTest.keyClick(w, C.Qt.Key_Escape)
        self.assertFalse(s.clean)
        self.settle()
        s.system_drag(True)
        s.system_drag(False)
        self.assertFalse(s.timer.isActive())
        w.pause.click()
        self.assertTrue(s.timer.isActive())

    def test_prompt_copy_and_idle_zone_suspend(self):
        w, s = self.w, self.s
        w.select(1)
        # 未来接入其他 AI 作品后，仍可单独验证未接入时的提示词页面。
        with patch.object(demo, "scenes", side_effect=lambda z: gpt.SCENES if z == "gpt" else ()):
            for zone in ("deepseek", "claude"):
                w.tabs[zone].click()
                self.assertTrue(w.brief.isVisible())
                self.assertFalse(s.timer.isActive() or s.settle.isActive())
                prompt = demo.prompt_for(zone)
                self.assertIn(f"background_fx/{zone}.py", prompt)
                self.assertIn(f"--zone {zone}", prompt)
                self.assertNotIn("## ", prompt)
                with patch.object(Q.QApplication, "clipboard") as clipboard:
                    w.brief.copy.click()
                    clipboard.return_value.setText.assert_called_once_with(prompt)
            w.tabs["gpt"].click()
            self.assertTrue(s.timer.isActive())
            self.assertEqual(s.index, 1)

    def test_discovered_zone_replaces_brief_and_owns_its_thumbnails(self):
        # 只临时注册模块，避免在产品目录创建示例分区或覆盖未来的作品。
        from types import ModuleType

        modules = {}
        for zone in ("deepseek", "claude"):
            name = f"{demo.fx.__name__}.{zone}"
            module = ModuleType(name)
            module.SCENES = tuple(type(zone + cls.key, (cls,), {"title": f"{zone}{i}"})
                                  for i, cls in enumerate(gpt.SCENES))
            modules[name] = module
        demo.scenes.cache_clear()
        self.addCleanup(demo.scenes.cache_clear)
        with patch.dict(sys.modules, modules):
            for zone in ("deepseek", "claude", "gpt"):
                self.w.tabs[zone].click()
                self.assertEqual(self.s.zone, zone)
                self.assertTrue(self.s.timer.isActive())
                self.assertFalse(self.w.brief.isVisible())
                self.assertEqual(len(self.s.thumbs), 3)
                for thumb, cls in zip(self.s.thumbs, demo.scenes(zone)):
                    thumb.click()
                    self.assertIs(type(self.s.scene), cls)
                    self.assertEqual(thumb.accessibleName(), cls.title)

    def test_minimize_hide_and_dpr_cap(self):
        s = self.s
        with patch.object(s, "devicePixelRatioF", return_value=4.):
            size = s._target_size()
            self.assertLessEqual(size.width() * size.height(), 2_306_000)
            self.assertAlmostEqual(size.width() / size.height(), s.width() / s.height(), places=2)
        self.w.showMinimized()
        APP.processEvents()
        self.assertFalse(s.timer.isActive())
        self.w.showNormal()
        APP.processEvents()
        self.settle()
        self.assertTrue(s.timer.isActive())
        self.w.hide()
        self.assertFalse(s.timer.isActive() or s.settle.isActive())


if __name__ == "__main__":
    unittest.main()
