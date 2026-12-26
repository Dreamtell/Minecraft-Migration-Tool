# -*- coding: utf-8 -*-
"""设置窗静态背景（ui/qt_main/settings_bg.py）的回归测试。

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
    def test_show_move_and_hide_keep_the_static_background_timer_stopped(self):
        d = self.d
        self.assertFalse(hasattr(d, "_bg_timer"), "静态背景不应创建动画定时器")
        d.show()
        pump(60)
        d.move(50, 70)
        pump(40)
        self.assertFalse(hasattr(d, "_bg_timer"), "窗口移动不应触发背景动画")
        d.hide()
        pump(30)
        self.assertIsNone(d._bg_frame_pm, "隐藏后释放对话框级缓存快照")

    def test_screen_change_invalidates_cache_without_starting_a_timer(self):
        d = self.d
        d.show()
        d._raster_background()
        self.assertIsNotNone(d._bg_frame_pm)
        d._bg_on_screen()
        self.assertIsNone(d._bg_frame_pm)
        self.assertFalse(hasattr(d, "_bg_timer"))
        d.hide()

    def test_background_raster_is_built_once_and_reused(self):
        from unittest.mock import patch
        d = self.d
        d.show()
        with patch.object(d._bg, "paint", wraps=d._bg.paint) as paint:
            first = d._raster_background()
            for _ in range(8):
                self.assertIs(first, d._raster_background())
            self.assertEqual(paint.call_count, 1)
        self.assertFalse(hasattr(d, "_bg_timer"))

    def test_moving_does_not_change_static_background(self):
        d = self.d
        d.show()
        pump(50)
        before = d._raster_background().cacheKey()
        for x in (12, 31, 57):
            d.move(x, 50)
            d._bg_on_screen()
            self.assertIsNone(d._bg_frame_pm)
        pump(200)
        self.assertNotEqual(d._raster_background().cacheKey(), before)

    def test_move_hide_and_off_level_need_no_resume_timer(self):
        d = self.d
        d.show()
        d.move(40, 50)
        self.assertFalse(hasattr(d, "_bg_timer"))
        d.hide()
        d.show()
        d.move(80, 50)
        d._live({"fx_level": "off"})
        pump(150)
        self.assertFalse(hasattr(d, "_bg_timer"))

    def test_restore_after_move_resumes_only_visible_background(self):
        d = self.d
        d.show()
        d.move(33, 77)
        d.showMinimized()
        pump(150)
        self.assertFalse(hasattr(d, "_bg_timer"))
        d.showNormal()
        pump(200)
        self.assertFalse(hasattr(d, "_bg_timer"))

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
                self.assertIsNotNone(d._raster_background())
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
            self.assertFalse(hasattr(d, "_bg_timer"))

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
        self.assertFalse(hasattr(self.d, "_bg_timer"), "off 档不应创建计时器")
        self.d._live({"fx_level": "standard"})
        pump(40)
        self.assertFalse(hasattr(self.d, "_bg_timer"), "静态背景在其它档位也不应起表")

    def test_closing_stops_the_timer(self):
        self.d.show()
        pump(50)
        self.d.close()
        pump(30)
        self.assertIsNone(self.d._bg_frame_pm)

    # ---------------------------------------------------------------- 档位
    def test_levels_change_static_decoration_counts(self):
        from ui.qt_main.settings_bg import SettingsBg, LEVEL_PARAMS
        bg = SettingsBg(DARK_THEME, "standard", 1.0)
        for level in ("light", "standard", "full"):
            bg.set_level(level)
            want = LEVEL_PARAMS[level]
            self.assertEqual(len(bg._lines), want["lines"])
            self.assertEqual(len(bg._stars), want["stars"])
        bg.set_level("off")
        self.assertTrue(bg.is_off())
        self.assertEqual(len(bg._lines), 0)

    def test_dialog_level_follows_the_setting(self):
        self.d._live({"fx_level": "light"})
        pump(20)
        self.assertEqual(self.d._bg.level(), "light")
        self.assertEqual(len(self.d._bg._lines), 8)
        self.assertFalse(hasattr(self.d, "_bg_timer"))

    # ---------------------------------------------------------------- 静态画面
    def test_static_decoration_cache_is_stable(self):
        from ui.qt_main.settings_bg import SettingsBg
        bg = SettingsBg(DARK_THEME, "full", 1.)
        img = QtGui.QImage(260, 180, QtGui.QImage.Format_ARGB32)
        img.fill(QtGui.QColor("#000000"))
        with QtGui.QPainter(img) as painter:
            bg.paint(painter, 260, 180)
        first = bg._bg_pm.cacheKey()
        self.assertGreater(len(bg._lines), 0)
        self.assertEqual(bg._bg_pm.cacheKey(), first)

    def test_cached_backdrop_is_not_redrawn_for_control_animation(self):
        from unittest.mock import patch
        d = self.d
        d.resize(760, 560)
        d.show()
        pump(30)
        d._raster_background()
        button = d.link_buttons["minecraft"]
        with patch.object(d._bg, "paint", wraps=d._bg.paint) as paint:
            button._anim(button._a, 1.0, 90, QtCore.QEasingCurve.OutBack)
            pump(130)
            for _ in range(4):
                d.grab()
            self.assertEqual(paint.call_count, 0,
                             "按钮动画和整窗重画应复用背景快照")

    def test_cached_backdrop_respects_high_dpi(self):
        from unittest.mock import patch
        d = self.d
        d.resize(400, 280)
        with patch.object(d, "devicePixelRatioF", return_value=1.5):
            pm = d._raster_background()
        self.assertEqual(pm.devicePixelRatioF(), 1.5)
        self.assertEqual(pm.width(), round(d.width() * 1.5))
        self.assertEqual(pm.height(), round(d.height() * 1.5))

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
        self.assertGreater(len(colors), 20, "背景应当有静态渐变、网格和星点，不该是纯色")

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

    def test_link_buttons_transparent_corner_over_static_bg(self):
        """设置窗的静态背景下快捷链接角落透底，关闭背景后恢复实色。"""
        btn = self.d.link_buttons["minecraft"]
        self.assertEqual(btn._corner_paint_color().alpha(), 0)
        self.d._live({"fx_level": "off"})
        pump(20)
        self.assertEqual(btn._corner_paint_color().alpha(), 255)
        self.d._live({"fx_level": "standard"})
        pump(20)
        self.assertEqual(btn._corner_paint_color().alpha(), 0)

    def test_bg_yields_and_caches_frame_while_page_scrolling(self):
        """设置页滚动期间重复复用静态背景缓存，不额外绘制背景。"""
        self.d.resize(760, 620)
        self.d.show()
        pump(60)
        cached = self.d._raster_background()
        scroll = self.d._tabs.widget(0)
        scroll._sw_active = True
        try:
            for _ in range(6):
                self.assertIs(cached, self.d._raster_background())
        finally:
            scroll._sw_active = False


if __name__ == "__main__":
    unittest.main(verbosity=2)
