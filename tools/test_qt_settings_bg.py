# -*- coding: utf-8 -*-
"""设置窗动态背景（ui/qt_main/settings_bg.py）的回归测试。

钉的是「接进设置窗之后」的行为，不是像素级美术：
  · 档位 off 完全不起表；开窗起表、关窗停表（设置窗是单例，最容易漏停）
  · 四档真的改变线段/星星数量
  · 鼠标靠近会牵出连线（demo 里调定的核心效果）
  · 换主题要丢掉缓存（缓存里带颜色）
  · paint() 真的画了东西，off 档则一笔不画
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# 尺寸换算走「设计像素 × 缩放」：离屏 DPR 恒为 1.0，而 UI_SCALE 读真实系统缩放，
# 不钉死会让断言在这台 125% 的机器上飘。
os.environ.setdefault("MCTOOL_UI_SCALE", "1.0")
_tmp = tempfile.TemporaryDirectory(prefix="mctool-qt-bg-")
CFG = Path(_tmp.name) / "config.json"
CFG.write_text('{"language":"zh","theme":"dark","net_float_on":false,"fx_level":"standard"}',
               encoding="utf-8")
os.environ["MCTOOL_CONFIG"] = str(CFG)
os.environ["MCTOOL_SECRET_FILE"] = str(Path(_tmp.name) / "secret.json")
os.environ["MCTOOL_LANG"] = "zh"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

from _testcfg import use_config as _use_config   # noqa: E402
from _testcfg import install_qt_autorelease  # noqa: E402
install_qt_autorelease()


def setUpModule():
    _use_config(str(CFG))


from PySide6 import QtCore, QtGui, QtWidgets   # noqa: E402
from utils import config as _cfg               # noqa: E402
from utils.theme import DARK_THEME, LIGHT_THEME  # noqa: E402

_cfg.CONFIG_FILE = CFG
APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def pump(ms=40):
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        APP.processEvents(QtCore.QEventLoop.AllEvents, 5)
        time.sleep(0.002)


class _Host(QtWidgets.QWidget):
    """设置窗要的宿主：只用到 config / theme / toast / log / _apply_settings。"""

    def __init__(self):
        super().__init__()
        self.config = {}
        self.theme = DARK_THEME
        self.toasts = []

    def toast(self, text, level="info", ms=None, key=None):
        self.toasts.append((level, text))

    def log(self, text, level="INFO"):
        pass

    def _apply_settings(self, values, silent=False):
        self.config.update(values or {})


class SettingsBgTests(unittest.TestCase):
    def setUp(self):
        self.host = _Host()
        from ui.qt_main.settings import SettingsDialog
        self.d = SettingsDialog(self.host, {"theme": "dark", "fx_level": "standard"})

    def tearDown(self):
        self.d.close()
        self.d.deleteLater()
        self.host.deleteLater()
        pump(20)

    # ---------------------------------------------------------------- 定时器
    def test_show_starts_and_hide_stops_the_timer(self):
        d = self.d
        self.assertFalse(d._bg_timer.isActive(), "还没显示就不该跑")
        d.show()
        pump(60)
        self.assertTrue(d._bg_timer.isActive(), "开着就该按刷新率跑")
        d.hide()
        pump(30)
        self.assertFalse(d._bg_timer.isActive(), "藏起来必须停表")

    def test_screen_change_updates_running_background_and_respects_hide(self):
        from unittest.mock import patch
        d = self.d
        d.show()
        with patch("utils.anim.refresh_hz", return_value=60) as hz:
            d._bg_cost_ms = 0
            d._bg_on_screen()
            self.assertEqual(d._bg_timer.interval(), 17)
            hz.return_value = 165
            d._bg_on_screen()
            self.assertEqual(d._bg_timer.interval(), 6)
            d._bg_cost_ms = 10
            d._bg_tick()
            self.assertEqual(d._bg_timer.interval(), 20)
            d.hide()
            d._bg_on_screen()
            self.assertFalse(d._bg_timer.isActive())

    def test_only_own_playing_video_splits_raster_work_across_ticks(self):
        from unittest.mock import Mock, patch
        from ui.qt_main import backdrop
        d = self.d
        d.show()
        pump(60)
        video = Mock()
        video.is_video.return_value = True
        video.is_playing.return_value = True
        installed = [(self.host, video, None)]
        with patch.object(backdrop, "_INSTALLED", installed), \
                patch("ui.qt_gpu.active", return_value=False), \
                patch.object(d._bg, "paint", wraps=d._bg.paint) as paint, \
                patch.object(d, "update") as update:
            d._bg_tick()
            self.assertTrue(d._bg_frame_ready)
            self.assertIsNotNone(d._bg_frame_pm)
            update.assert_not_called()
            d._bg_tick()
            d._raster_background()
            update.assert_called_once()
            self.assertEqual(paint.call_count, 1)
            video.is_playing.return_value = False
            d._bg_tick()
            self.assertFalse(d._bg_frame_ready)
            installed[0] = (object(), video, None)
            video.is_playing.return_value = True
            d._bg_tick()
            self.assertFalse(d._bg_frame_ready)

    def test_moving_freezes_starfield_until_last_move_settles(self):
        d = self.d
        d.show()
        pump(50)
        before = d._bg._t
        for x in (12, 31, 57):
            d.move(x, 50)
            self.assertFalse(d._bg_timer.isActive())
            self.assertTrue(d._move_settled.isActive())
            d._bg_on_screen()
            d._bg_tick()
            self.assertEqual(d._bg._t, before)
        pump(200)
        self.assertTrue(d._bg_timer.isActive())
        self.assertFalse(d._move_settled.isActive())
        self.assertGreater(d._bg._t, before)

    def test_move_resume_does_not_restart_hidden_or_disabled_background(self):
        d = self.d
        d.show()
        d.move(40, 50)
        self.assertTrue(d._move_settled.isActive())
        d.hide()
        self.assertFalse(d._move_settled.isActive())
        d.show()
        d.move(80, 50)
        self.assertTrue(d._move_settled.isActive())
        d._live({"fx_level": "off"})
        pump(150)
        self.assertFalse(d._move_settled.isActive())
        self.assertFalse(d._bg_timer.isActive())

    def test_restore_after_move_resumes_only_visible_background(self):
        d = self.d
        d.show()
        d.move(33, 77)
        d.showMinimized()
        pump(150)
        self.assertFalse(d._bg_timer.isActive())
        self.assertFalse(d._move_settled.isActive())
        d.showNormal()
        pump(200)
        self.assertTrue(d._bg_timer.isActive())

    def test_tab_slide_yields_background_and_releases_stale_snapshot(self):
        from unittest.mock import patch
        d = self.d
        d.show()
        pump(60)
        with patch("utils.fx.anim_scale", return_value=1.0):
            slide = d._page_slide
            for index in (1, 2, 1):
                d._tabs.setCurrentIndex(index)
                self.assertTrue(slide.isVisible())
                self.assertEqual(d._tabs.currentWidget().y(), 0)
                self.assertFalse(slide.pix.isNull())
                before = d._bg._t
                d._bg_tick()
                self.assertEqual(before, d._bg._t)
            d.search.setText("test")
            self.assertIsNone(slide.pix)
            d.search.clear()
            d._tabs.setCurrentIndex(3)
            d.resize(d.width() + 10, d.height())
            self.assertIsNone(slide.pix)
            d._tabs.setCurrentIndex(0)
            pump(300)
            self.assertIsNone(slide.pix)
            self.assertFalse(slide.isVisible())
            self.assertTrue(d._bg_timer.isActive())

    def test_pixel_wheel_dismisses_slide_before_background_tick(self):
        from unittest.mock import patch
        d = self.d
        d.show()
        pump(60)
        with patch("utils.fx.anim_scale", return_value=1.0):
            d._tabs.setCurrentIndex(1)
            slide = d._page_slide
            self.assertTrue(slide.isVisible())
            pos = slide.mapTo(d, QtCore.QPoint(10, 35))
            # QTest.wheelEvent 对窗口坐标又做一次 DPI 换算，150% 时会落到快照之外。
            # 直接把逻辑坐标的像素滚轮送到同一个窗口句柄，保留正常命中和分发。
            APP.sendEvent(d.windowHandle(), QtGui.QWheelEvent(
                QtCore.QPointF(pos), QtCore.QPointF(d.mapToGlobal(pos)),
                QtCore.QPoint(0, -9), QtCore.QPoint(), QtCore.Qt.NoButton,
                QtCore.Qt.NoModifier, QtCore.Qt.NoScrollPhase, False))
            self.assertFalse(slide.isVisible())
            self.assertIsNone(slide.pix)
            self.assertEqual(slide.anim.state(), QtCore.QAbstractAnimation.Stopped)

    def test_off_level_never_starts(self):
        self.d._live({"fx_level": "off"})
        self.d.show()
        pump(60)
        self.assertFalse(self.d._bg_timer.isActive(), "off 档不许空转")
        self.d._live({"fx_level": "standard"})
        pump(40)
        self.assertTrue(self.d._bg_timer.isActive(), "切回标准档要重新起表")

    def test_closing_stops_the_timer(self):
        self.d.show()
        pump(50)
        self.d.close()
        pump(30)
        self.assertFalse(self.d._bg_timer.isActive())

    # ---------------------------------------------------------------- 档位
    def test_levels_change_segment_and_star_counts(self):
        from ui.qt_main.settings_bg import SettingsBg, LEVEL_PARAMS
        bg = SettingsBg(DARK_THEME, "standard", 1.0)
        for level in ("light", "standard", "full"):
            bg.set_level(level)
            want = LEVEL_PARAMS[level]
            self.assertEqual(len(bg._segs), want["segs"])
            self.assertEqual(len(bg._stars), want["stars"])
        bg.set_level("off")
        self.assertTrue(bg.is_off())
        self.assertEqual(len(bg._segs), 0)

    def test_dialog_level_follows_the_setting(self):
        self.d._live({"fx_level": "light"})
        pump(20)
        self.assertEqual(self.d._bg.level(), "light")
        self.assertEqual(len(self.d._bg._segs), 60)

    # ---------------------------------------------------------------- 鼠标
    def test_neighbor_cells_match_pair_distance_and_retention_rules(self):
        from ui.qt_main.settings_bg import SettingsBg
        bg = SettingsBg(DARK_THEME, "full", 1.)
        # 跨格、负位置、等距及恰好到保留距离的边界。每点最多连两条。
        bg._segs = [dict(x=x / 100, y=0.) for x in (-1, 1, 3, 69, 71, 130, 200)]
        bg._pairs = {(4, 5): 50., (5, 6): 50.}
        bg._update_pairs(100, 100)
        self.assertEqual(set(bg._pairs), {(0, 1), (1, 2), (0, 2), (3, 4), (4, 5)})
        bg._pairs.clear()
        bg._update_pairs(100, 100)
        self.assertNotIn((4, 5), bg._pairs)

    def test_mouse_attracts_lines(self):
        """鼠标停在中间若干帧后，应当有几条线被牵住（demo 的核心手感）。"""
        bg = self.d._bg
        mouse = QtCore.QPointF(300, 260)
        for _ in range(240):                     # 4 秒、每帧 1/60
            bg.step(1.0 / 60.0, mouse, 720, 560)
        self.assertGreater(len(bg._mouse_links), 0, "鼠标在窗内应当牵出连线")
        self.assertLessEqual(len(bg._mouse_links), 6)

    def test_mouse_leaving_releases_the_lines(self):
        bg = self.d._bg
        mouse = QtCore.QPointF(300, 260)
        for _ in range(240):
            bg.step(1.0 / 60.0, mouse, 720, 560)
        for _ in range(120):                     # 鼠标离开 2 秒
            bg.step(1.0 / 60.0, None, 720, 560)
        self.assertEqual(len(bg._mouse_links), 0)

    # ---------------------------------------------------------------- 主题/绘制
    def test_theme_change_invalidates_the_cache(self):
        bg = self.d._bg
        # 必须留引用：直接把临时的 QImage 传给 QPainter，它会被提前回收 → 段错误
        img = QtGui.QImage(200, 120, QtGui.QImage.Format_ARGB32)
        img.fill(QtGui.QColor("#000000"))
        p = QtGui.QPainter(img)
        bg.paint(p, 200, 120)
        stamp = bg._bg_stamp
        self.assertIsNotNone(stamp)
        bg.set_theme(LIGHT_THEME)
        self.assertIsNone(bg._bg_stamp, "换主题后缓存必须作废")
        p.end()

    def test_paint_draws_something(self):
        img = QtGui.QImage(400, 300, QtGui.QImage.Format_ARGB32)
        img.fill(QtGui.QColor("#000000"))
        p = QtGui.QPainter(img)
        self.d._bg.paint(p, 400, 300)
        p.end()
        colors = {img.pixel(x, y) for x in range(0, 400, 7) for y in range(0, 300, 7)}
        self.assertGreater(len(colors), 3, "背景应当有星云/星星/线段，不该是纯色")

    def test_off_level_paints_nothing(self):
        from ui.qt_main.settings_bg import SettingsBg
        bg = SettingsBg(DARK_THEME, "off", 1.0)
        img = QtGui.QImage(200, 150, QtGui.QImage.Format_ARGB32)
        img.fill(QtGui.QColor(0, 0, 0, 255))
        p = QtGui.QPainter(img)
        bg.paint(p, 200, 150)
        p.end()
        self.assertEqual(img.pixel(10, 10), img.pixel(150, 100))
        self.assertEqual(QtGui.QColor(img.pixel(10, 10)).alpha(), 255)

    def test_link_buttons_transparent_corner_over_dynamic_bg(self):
        """设置窗开动态背景时，快捷链接渐变按钮四角必须透明，不能露出黑方块；关掉背景后退回实色角底。"""
        btn = self.d.link_buttons["minecraft"]
        self.assertEqual(btn._corner_paint_color().alpha(), 0)
        self.d._live({"fx_level": "off"})
        pump(20)
        self.assertEqual(btn._corner_paint_color().alpha(), 255)
        self.d._live({"fx_level": "standard"})
        pump(20)
        self.assertEqual(btn._corner_paint_color().alpha(), 0)

    def test_bg_yields_and_caches_frame_while_page_scrolling(self):
        """设置页平滑滚动期间，动态背景必须让路并复用缓存帧，防止每 4ms 整窗重绘把滚动拖到 60fps。"""
        self.d.resize(760, 620)
        self.d.show()
        pump(60)
        scroll = self.d._tabs.widget(0)
        scroll._sw_active = True
        try:
            self.assertTrue(self.d._is_scrolling())
            before_t = self.d._bg._t
            self.d._bg_tick()
            self.assertEqual(self.d._bg._t, before_t, "滚动期间 _bg_tick 应当让路不推物理")
        finally:
            scroll._sw_active = False
        self.assertFalse(self.d._is_scrolling())


if __name__ == "__main__":
    unittest.main(verbosity=2)
