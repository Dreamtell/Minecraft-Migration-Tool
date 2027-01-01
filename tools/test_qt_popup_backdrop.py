"""弹窗使用同一张模糊静帧，验证实际绘制、换图、主题与圆角。"""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["MCTOOL_LANG"] = "zh"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))
from _testcfg import install_qt_autorelease, use_temp_config

CFG = use_temp_config("mctool-popup-")
CFG.write_text('{"language":"zh","theme":"dark","net_float_on":false,"fx_level":"off"}',
               encoding="utf-8")
os.environ["MCTOOL_SECRET_FILE"] = str(CFG.with_name("secret.json"))
install_qt_autorelease()

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from ui.qt_main import backdrop, look, popup_backdrop as popup, precheck
from ui.qt_main.window import QtMainWindow
from utils.theme import DARK_THEME, LIGHT_THEME

APP = W.QApplication.instance() or W.QApplication([])


def solid(color):
    image = G.QImage(120, 80, G.QImage.Format_RGB32)
    image.fill(G.QColor(color))
    return image


def corners(image):
    return [image.pixelColor(x, y).alpha() for x in (0, image.width() - 1)
            for y in (0, image.height() - 1)]


class PopupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.probe = patch.object(QtMainWindow, "_probe_network")
        cls.probe.start()
        cls.host = QtMainWindow()
        cls.host.setAttribute(C.Qt.WA_DontShowOnScreen)
        cls.host.show()
        cls.bd = backdrop.install(cls.host, "")
        cls.source = cls.host._popup_source
        cls.path = str(CFG.with_name("split.png"))
        image = G.QImage(800, 400, G.QImage.Format_RGB32)
        image.fill(G.QColor("red"))
        with G.QPainter(image) as painter:
            painter.fillRect(400, 0, 400, 400, G.QColor("blue"))
        if not image.save(cls.path):
            raise RuntimeError("无法创建临时背景图")

    @classmethod
    def tearDownClass(cls):
        backdrop.uninstall(cls.host)
        cls.host._close_session_log()
        cls.host.hide()
        cls.host.deleteLater()
        cls.probe.stop()

    def setUp(self):
        self.bd.set_path("")
        self.bd.set_offset(0, 0)
        self.bd.set_path(self.path)
        APP.processEvents()

    def show(self, widget, size=None):
        self.addCleanup(widget.deleteLater)
        self.addCleanup(widget.close)
        widget.setAttribute(C.Qt.WA_DontShowOnScreen)
        if size:
            widget.resize(*size)
        widget.show()
        APP.processEvents()
        widget.grab()
        return widget

    def test_blur_uses_only_media_and_is_shared(self):
        src = self.bd._src.toImage()
        self.assertEqual(src.pixelColor(399, 200), G.QColor("red"))
        self.assertTrue(self.source.image.isNull())  # 未弹窗时无需模糊
        with patch.object(self.host, "grab", side_effect=AssertionError("不应截取主界面")), \
                patch.object(popup, "_blur", wraps=popup._blur) as blur:
            d = self.show(W.QDialog(self.host), (350, 230))
            box = self.show(W.QMessageBox(d))
            self.assertIs(d._popup_bg.source, box._popup_bg.source)
            image = self.source.image
            self.assertLessEqual(max(image.width(), image.height()), 512)
            middle = image.pixelColor(image.width() // 2, image.height() // 2)
            self.assertGreater(min(middle.red(), middle.blue()), 80)
            self.assertEqual(middle.green(), 0)
            self.assertEqual(src, self.bd._src.toImage())
            rendered = d.grab().toImage()
            x, y = rendered.width() // 6, rendered.height() // 2
            self.assertGreater(rendered.pixelColor(x, y).red(), rendered.pixelColor(5 * x, y).red())
            self.assertIsNotNone(box._popup_bg.pixmap)
            self.assertEqual(blur.call_count, 1)

    def test_offset_resize_cache_and_hide(self):
        d = self.show(W.QDialog(self.host), (200, 200))
        bg = d._popup_bg
        first = bg.pixmap.cacheKey()
        d.grab()
        self.assertEqual(bg.pixmap.cacheKey(), first)
        self.bd.set_offset(-100, 0)
        left = d.grab().toImage()
        self.bd.set_offset(100, 0)
        right = d.grab().toImage()
        mid = left.rect().center()
        self.assertGreater(left.pixelColor(mid).red(), right.pixelColor(mid).red() + 25)
        d.resize(393, 287)
        d.grab()
        self.assertEqual(bg.pixmap.devicePixelRatio(), d.devicePixelRatioF())
        self.assertLess(abs(bg.pixmap.width() - d.width() * d.devicePixelRatioF()), 1)
        d.hide()
        self.assertIsNone(bg.pixmap)
        d.show()
        self.assertEqual(corners(d.grab().toImage()), [255] * 4)

    def start_video(self):
        self.bd.set_path("")
        self.bd._path = "pending.mp4"
        self.bd._video_active = True
        self.source.reset()

    def test_wait_once_and_freeze_until_media_changes(self):
        self.start_video()
        d = self.show(W.QDialog(self.host))
        self.assertTrue(self.source._waiting)
        self.bd.videoFrameReady.emit()
        self.assertTrue(self.source._waiting)
        self.bd._video_img = solid("blue")
        self.bd.videoFrameReady.emit()
        self.assertFalse(self.source._waiting)
        frozen = d.grab().toImage()
        key = self.source.image.cacheKey()
        self.bd._video_img = solid("red")
        self.bd.videoFrameReady.emit()
        self.assertEqual(frozen, d.grab().toImage())
        self.assertEqual(self.source.image.cacheKey(), key)
        self.assertEqual(self.source.image.pixelColor(15, 10), G.QColor("blue"))
        self.assertEqual(self.bd._video_img.pixelColor(15, 10), G.QColor("red"))
        self.bd.set_path(self.path)
        self.assertNotEqual(frozen, d.grab().toImage())
        self.bd.set_path("")
        self.assertFalse(d._popup_bg.has_image())
        self.assertIsNone(d._popup_bg.pixmap)

    def test_video_preview_is_frozen_without_full_frame_conversion(self):
        self.start_video()
        from unittest.mock import Mock
        planes = Mock()
        planes.isNull.return_value = False
        planes.preview_image.return_value = solid("red")
        planes.toImage.return_value = solid("blue")
        self.bd._video_img = planes
        for _ in range(2):
            self.assertEqual(self.source.frame().pixelColor(0, 0), G.QColor("red"))
        planes.preview_image.assert_called_once_with(512)
        planes.toImage.assert_not_called()
        self.assertEqual(self.bd._current_anim_image().pixelColor(0, 0), G.QColor("blue"))

    def test_failed_or_replaced_video_does_not_leave_a_listener(self):
        self.start_video()
        d = self.show(W.QDialog(self.host))
        self.bd._mark_video_failed()
        self.assertFalse(self.source._waiting)
        self.assertFalse(d._popup_bg.has_image())
        self.start_video()
        d.grab()
        self.assertTrue(self.source._waiting)
        self.bd.set_path(self.path)
        shot = d.grab().toImage()
        self.bd.videoFrameReady.emit()
        self.assertFalse(self.source._waiting)
        self.assertEqual(shot, d.grab().toImage())

    def test_animated_image_keeps_one_frame(self):
        from PIL import Image
        path = str(CFG.with_name("two.gif"))
        Image.new("RGB", (60, 32), "blue").save(
            path, save_all=True, append_images=[Image.new("RGB", (60, 32), "red")], duration=1000)
        self.assertTrue(self.bd.set_path(path))
        self.assertTrue(self.bd.is_animated())
        self.bd._movie.setPaused(True)
        self.bd._movie.jumpToFrame(0)
        d = self.show(W.QDialog(self.host))
        first = d.grab().toImage()
        self.assertTrue(self.bd._movie.jumpToFrame(1))
        self.assertEqual(self.bd._current_anim_image().pixelColor(0, 0), G.QColor("red"))
        self.assertEqual(first, d.grab().toImage())

    def test_round_menus_keep_original_actions_and_theme(self):
        self.bd.set_path("")
        m = W.QMenu(self.host)
        self.addCleanup(m.deleteLater)
        m.setAttribute(C.Qt.WA_DontShowOnScreen)
        action = m.addAction("打开")
        m.addAction("设置")
        m.ensurePolished()
        self.bd.set_path(self.path)
        self.addCleanup(self.host._switch_theme, DARK_THEME)
        for theme, dark in ((LIGHT_THEME, False), (DARK_THEME, True)):
            self.host._switch_theme(theme)
            for styled in (False, True):
                if styled:
                    look.style_menu(m, theme)
                original = m.styleSheet()
                for _ in range(2):
                    m.popup(C.QPoint(30, 30))
                    APP.processEvents()
                    shot = m.grab().toImage()
                    self.assertEqual(corners(shot), [0] * 4)
                    self.assertEqual(shot.pixelColor(shot.rect().center()).alpha(), 255)
                    self.assertEqual(shot.pixelColor(8, 8).lightness() < 140, dark)
                    self.assertIs(m.actionAt(m.actionGeometry(action).center()), action)
                    m.hide()
                    self.assertEqual(m.styleSheet(), original)
                m.setStyleSheet("")

    def show_tip(self, button, text=None):
        W.QToolTip.showText(button.mapToGlobal(button.rect().center()), text or button.toolTip(), button)
        APP.processEvents()
        return next(t for t in APP.topLevelWidgets() if t.isVisible()
                    and t.windowType() == C.Qt.ToolTip and isinstance(t, W.QLabel))

    def test_tooltip_wallpaper_stays_inside_its_shadow(self):
        tip = self.show_tip(self.host.chunk_btn)
        try:
            shot = tip.grab().toImage()
            # QTipLabel 由 Qt 创建，PySide 可能换过 Python 包装对象。
            bg = tip.findChild(popup.PopupBackdrop)
            self.assertIs(bg.source, self.source)
            self.assertIsNotNone(bg.pixmap)
            self.assertIsInstance(tip.graphicsEffect(), W.QGraphicsDropShadowEffect)
            self.assertEqual(corners(shot), [0] * 4)
            rect, _ = look.tooltip_body(tip)
            self.assertTrue(rect.contains(C.QRectF(tip.contentsRect())))
            self.assertLess(shot.pixelColor((rect.topLeft() * tip.devicePixelRatioF()).toPoint()).alpha(), 128)
            self.assertGreater(shot.pixelColor(shot.rect().center()).alpha(), 240)
        finally:
            tip.close()

    def test_tooltip_reuse_keeps_text_and_wallpaper_aligned(self):
        tip = self.show_tip(self.host._btn_widgets["copy_target"])
        try:
            margins = tip.contentsMargins()
            # 模拟 Windows 11 样式重新应用时，只剩原生留白的情况。
            tip.setContentsMargins(3, 0, 4, 0)
            tip = self.show_tip(self.host.chunk_btn, "第一行\n第二行")
            self.assertEqual(tip.contentsMargins(), margins)
            body, _ = look.tooltip_body(tip)
            self.assertTrue(body.contains(C.QRectF(tip.contentsRect())))
            shot = tip.grab().toImage()
            # 换控件时 Qt 会重设提示框样式，正文左侧仍应透出红色壁纸。
            color = shot.pixelColor((C.QPointF(body.left() + 5, body.center().y())
                                     * tip.devicePixelRatioF()).toPoint())
            self.assertGreater(color.red(), color.blue() + 20)
        finally:
            tip.close()

    def test_tooltip_video_first_frame_keeps_content_rect(self):
        self.start_video()
        tip = self.show_tip(self.host._btn_widgets["copy_target"])
        try:
            original = tip.contentsRect()
            self.bd._video_img = solid("blue")
            self.bd.videoFrameReady.emit()
            self.assertEqual(tip.contentsRect(), original)
            self.bd.set_path("")
            self.assertEqual(tip.contentsRect(), original)
        finally:
            tip.close()

    def test_rounded_custom_popups(self):
        from ui.qt_main.messages import MessageDock
        from ui.qt_main.preset_menu import PresetMenu

        with patch("utils.fx.anim_scale", return_value=0):
            check = self.show(precheck._Card(self.host, precheck.配色(DARK_THEME), "检查提示"))
            dock = self.show(MessageDock(self.host, self.host._msg_store, DARK_THEME))
            menu = self.show(PresetMenu(self.host, DARK_THEME), (445, 370))
            for widget in (check, dock.panel, menu):
                with self.subTest(widget=type(widget).__name__):
                    shot = widget.grab().toImage()
                    self.assertIs(widget._popup_bg.source, self.source)
                    self.assertEqual(corners(shot), [0] * 4)
                    self.assertGreater(shot.pixelColor(shot.rect().center()).alpha(), 240)

    def test_toast_uses_solid_theme_colors_even_with_wallpaper(self):
        from ui.qt_main.toast import ToastHost, LEVELS

        toast = ToastHost(self.host, DARK_THEME)
        self.addCleanup(toast.deleteLater)
        self.addCleanup(toast.clear)
        with patch("utils.fx.anim_scale", return_value=0):
            card = toast.show("文件已添加", level="ok", sticky=True)
        for theme, bg in ((DARK_THEME, "#2e2e2e"), (LIGHT_THEME, "#ffffff")):
            toast.set_theme(theme)
            shot = card.grab().toImage()
            self.assertIsNone(getattr(card, "_popup_bg", None))
            self.assertEqual(corners(shot), [0] * 4)
            y = shot.height() // 2
            for x in (shot.width() // 2, shot.width() * 3 // 4):
                self.assertEqual(shot.pixelColor(x, y), G.QColor(bg))
            self.assertEqual(shot.pixelColor(round(4 * card.devicePixelRatioF()), y), G.QColor(LEVELS["ok"]))

    def test_settings_theme_and_fallback(self):
        from ui.qt_main.settings import SettingsDialog

        d = self.show(SettingsDialog(self.host, self.host.config))
        for theme in (LIGHT_THEME, DARK_THEME):
            d.set_theme(theme)
            d.grab()
            self.assertIs(d._bg_frame_pm, d._popup_bg.pixmap)
            self.assertEqual(d._bg_frame_pm.toImage().pixelColor(10, 10).lightness() < 140,
                             theme is DARK_THEME)
        self.bd.set_path("")
        d.grab()
        self.assertIsNone(d._popup_bg.pixmap)
        self.assertFalse(backdrop.is_active_for(d))

    def test_history_card_diff_and_detail_share_the_same_source(self):
        from ui.qt_big_view import QtBigView
        from ui.qt_diff_view import QtDiffView
        from ui.qt_main.history import HistoryDialog

        history = self.show(HistoryDialog(self.host))
        big = self.show(QtBigView(["a.jar"], True, "", "mods", DARK_THEME, online_tags=False))
        diff = self.show(QtDiffView([], DARK_THEME))
        views = [history.list_widget, big.cards, diff.cards]
        with patch("utils.fx.anim_scale", return_value=0):
            page = big.pages.open_item(0, None)
        for widget in (history, big, diff, page):
            self.assertIs(widget._popup_bg.source, self.source)
        for view in views:
            self.assertTrue(view.wallpaper)
            self.assertFalse(view.viewport().autoFillBackground())
        self.bd.set_path("")
        for view in views:
            self.assertFalse(view.wallpaper)
            self.assertTrue(view.viewport().autoFillBackground())

    def test_embedded_detail_and_search_do_not_recrop_the_wallpaper(self):
        from ui.qt_big_view import QtBigView, OnlineSearchDialog

        big = self.show(QtBigView(["a.jar"], True, "", "mods", DARK_THEME, online_tags=False))
        pages = big.pages
        with patch.object(OnlineSearchDialog, "search"), patch("utils.fx.anim_scale", return_value=1):
            detail = pages.open_item(0, None)
            layer = pages.reveal
            self.assertEqual(corners(layer.cards.toImage()), [0] * 4)
            self.assertEqual(corners(layer.detail.toImage()), [0] * 4)
            layer.anim.setCurrentTime(105)
            self.assert_corner_matches(big, layer)
            # 红蓝分界处的顶边是透明的。检查这里能发现整张壁纸跟随详情侧滑。
            bg = big._popup_bg.pixmap.toImage()
            point = C.QPoint(bg.width() // 2, 1)
            self.assertEqual(big.grab().toImage().pixelColor(point), bg.pixelColor(point))
            pages.finish()
            detail.tabs.setCurrentIndex(1)
            search = detail._search_panel
            self.assertTrue(search.cards.wallpaper)
            self.assertIs(search._popup_bg.source, big._popup_bg.source)
            for tab in (1, 0):
                detail.tabs.setCurrentIndex(tab)
                motion = detail.entrance
                self.assertIsNotNone(motion.snapshot)
                motion.anim.stop()
                motion._step(.4)
                self.assert_corner_matches(big, motion)
                motion.finish()
                if tab == 1:
                    self.assert_corner_matches(big, search)
            self.assertIsNone(search._popup_bg.pixmap)
            self.assertIsNone(detail._popup_bg.pixmap)
            pages.back()
            self.assertEqual(corners(layer.detail.toImage()), [0] * 4)
            layer.anim.setCurrentTime(105)
            self.assert_corner_matches(big, layer)
            self.assertEqual(big.grab().toImage().pixelColor(point), bg.pixelColor(point))
            pages.finish()
            self.bd.set_path("")
            self.assertTrue(pages.autoFillBackground())
            self.assertEqual(pages.palette().window().color(), G.QColor(big.theme["bg"]))

    def test_history_snapshots_leave_the_background_stationary(self):
        from ui.qt_main.history import HistoryDialog

        d = self.show(HistoryDialog(self.host), (945, 625))
        frame = d.right_host._capture_child().toImage()
        self.assertEqual(corners(frame), [0] * 4)
        zoom = d._zoom_transition
        zoom.setGeometry(d.list_widget.geometry().united(d.right_host.geometry()))
        zoom.capture()
        shot = zoom.normal.toImage()
        point = C.QPoint(zoom.inset + 1, 1) * d.devicePixelRatioF()
        self.assertEqual(shot.pixelColor(point).alpha(), 0)
        self.assertEqual(shot.pixelColor(shot.rect().center()).alpha(), 255)

    def assert_corner_matches(self, dialog, widget):
        shot = dialog.grab().toImage()
        bg = dialog._popup_bg.pixmap.toImage()
        r = C.QRect(widget.mapTo(dialog, C.QPoint()), widget.size())
        for pt in (r.topLeft(), r.topRight(), r.bottomLeft(), r.bottomRight()):
            p = pt * dialog.devicePixelRatioF()
            a, b = shot.pixelColor(p).getRgb(), bg.pixelColor(p).getRgb()
            self.assertLessEqual(max(abs(x - y) for x, y in zip(a, b)), 2, (pt, a, b))

    def test_crash_scroll_and_transition_do_not_cover_corners(self):
        from ui.qt_main.crash_page import CrashWindow

        d = self.show(CrashWindow(self.host, DARK_THEME), (818, 542))
        d._clear_cards()
        for _ in range(6):
            d._add_info("报告", "检查版本和依赖。\n" * 4)
        for _ in range(5):  # 新卡片的显示和内层布局依次投递给滚动区
            APP.processEvents()
            if d.scroll.verticalScrollBar().maximum():
                break
        self.assert_corner_matches(d, d.scroll)
        d.scroll.verticalScrollBar().setValue(30)
        self.assertGreater(d.scroll.verticalScrollBar().value(), 0)
        self.assert_corner_matches(d, d.scroll)
        with patch("utils.fx.anim_scale", return_value=1):
            d._transition.begin(preparing=True)
            self.assertTrue(d._transition.isVisible())
            self.assertTrue(d.scroll.geometry().adjusted(4, 4, -4, -4).contains(d._transition.geometry()))
            self.assert_corner_matches(d, d.scroll)
            d._transition.cancel()

    def test_crash_mode_change_continues_from_current_card_frame(self):
        from ui.qt_main.crash_page import CrashWindow

        d = self.show(CrashWindow(self.host, DARK_THEME), (837, 605))
        anim = d._transition
        with patch("utils.fx.anim_scale", return_value=1):
            d._clear_cards(preparing=True)
            for n in range(5):
                d._add_card({"title": f"版本和依赖 {n}", "message": "检查加载器与游戏版本。\n" * 2})
            for _ in range(5):
                APP.processEvents()
            anim.reveal(d.cards)
            self.assertTrue(anim.slices)
            anim.anim.stop()
            anim._step(.43)
            current = anim.grab().toImage()
            with patch.object(d, "grab", side_effect=AssertionError("不能从父窗抓取 GL 画布")):
                d.set_display_mode("tech")
            self.assertEqual(anim.before.toImage(), current)
            self.assert_corner_matches(d, d.scroll)
            anim.cancel()

    def test_chart_and_chunk_panels_keep_rounded_corners(self):
        from ui.qt_main.chunk_page import ChunkWindow, _colors
        from ui.qt_main.net_float import NetChartDialog

        net = self.show(NetChartDialog(self.host, DARK_THEME))
        self.assert_corner_matches(net, net.chart)
        data = [(t, dict.fromkeys(net.chart.names, t - 80)) for t in (96., 98.)]
        net.chart.update_samples(100., data, 30)
        self.assert_corner_matches(net, net.chart)
        chunk = self.show(ChunkWindow(self.host, DARK_THEME))
        self.assert_corner_matches(chunk, chunk.menu_bar)
        shot = chunk.preview_map.grab().toImage()
        self.assertEqual(shot.pixelColor(0, 0), G.QColor(_colors(DARK_THEME)["card"]))

    def test_native_file_dialog_is_left_alone(self):
        d = W.QFileDialog(self.host)
        self.addCleanup(d.deleteLater)
        popup.on_show(d)
        self.assertFalse(hasattr(d, "_popup_bg"))
        d.setOption(W.QFileDialog.DontUseNativeDialog)
        popup.on_show(d)
        self.assertIs(d._popup_bg.source, self.source)


if __name__ == "__main__":
    unittest.main()
