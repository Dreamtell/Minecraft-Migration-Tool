# -*- coding: utf-8 -*-
"""主窗口背景图（ui/qt_main/backdrop.py）的回归测试。

钉的是「接进主窗口之后」的行为，不是美术效果：
  · 挂上真的图 → is_active() 为真，图从卡片内部透出来（卡片不填底色）
  · 清掉图 → 回到纯色底，is_active() 为假
  · 有图时自绘按钮的四角不再铺主题底色（铺了就是圆角外的深色方块）；
    禁用态的面色仍按实色算，不能被这条改动带坏
  · 换图会写进配置，并同步主窗口的 self.config 快照
    （主窗口 save_config 是「快照合并」，不同步的话下一次保存会把旧值写回去）
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MCTOOL_UI_SCALE", "1.0")
_tmp = tempfile.TemporaryDirectory(prefix="mctool-qt-backdrop-")
CFG = Path(_tmp.name) / "config.json"
CFG.write_text('{"language":"zh","theme":"dark","net_float_on":false,"fx_level":"off"}',
               encoding="utf-8")
os.environ["MCTOOL_CONFIG"] = str(CFG)
os.environ["MCTOOL_SECRET_FILE"] = str(Path(_tmp.name) / "secret.json")
os.environ["MCTOOL_LANG"] = "zh"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

from _testcfg import use_config as _use_config   # noqa: E402
from _testcfg import install_qt_autorelease      # noqa: E402
install_qt_autorelease()


def setUpModule():
    _use_config(str(CFG))


from PySide6 import QtCore, QtGui, QtWidgets   # noqa: E402
from utils import config as _cfg               # noqa: E402
from utils.theme import DARK_THEME             # noqa: E402

_cfg.CONFIG_FILE = CFG
APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def pump(ms=40):
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        APP.processEvents(QtCore.QEventLoop.AllEvents, 5)
        time.sleep(0.002)


def _red_image(path):
    im = QtGui.QImage(240, 180, QtGui.QImage.Format_RGB32)
    im.fill(QtGui.QColor("#ff0000"))
    im.save(str(path))
    return str(path)


def _grid(img, step=17):
    """整屏稀疏采样：布局随字体/离屏平台变，钉死坐标不可靠。"""
    out = []
    for y in range(5, img.height() - 5, step):
        for x in range(5, img.width() - 5, step):
            out.append(img.pixelColor(x, y))
    return out


def _reddish(colors):
    return sum(1 for c in colors if c.red() > c.blue() + 12)


class BackdropTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui.qt_main import backdrop
        cls.bd = backdrop
        cls.win = cls._make_window()

    def setUp(self):
        # 单个用例单独跑时 test_01 不会先执行；先幂等装上一次，后面的用例才找得到面板层。
        self.bd.install(self.win, "")
        self.bd.apply_to_all("")      # 每个用例从「没有图」开始
        pump(60)
        self.plain = self.win.grab().toImage()

    @classmethod
    def tearDownClass(cls):
        cls.bd.uninstall(cls.win)
        try:
            cls.win._close_session_log()
        except Exception:
            pass
        cls.win.hide()
        cls.win.deleteLater()
        pump(60)

    @staticmethod
    def _make_window():
        from ui.qt_main.window import QtMainWindow
        w = QtMainWindow()
        w.setAttribute(QtCore.Qt.WA_DontShowOnScreen, True)
        w.show()
        pump(120)
        return w

    def test_01_shows_through_cards(self):
        pw = Path(_tmp.name) / "red.png"
        bd = self.bd.install(self.win, _red_image(pw))
        pump(80)
        self.assertIsNotNone(bd)
        self.assertTrue(bd.has_image())
        self.assertTrue(self.bd.is_active())
        # central widget 的第一层子控件，铺满、且压在兄弟控件最下面
        self.assertIs(bd.parent(), self.win.centralWidget())
        self.assertEqual(bd.geometry(), self.win.centralWidget().rect())
        # 图是纯红的：挂上之后应该有相当一片像素偏红，纯色底时几乎没有
        img = self.win.grab().toImage()
        after, before = _reddish(_grid(img)), _reddish(_grid(self.plain))
        self.assertGreater(after, before + 50, "背景图没有透出来（before=%d after=%d）" % (before, after))

    def test_10_tab_snapshot_keeps_the_image_visible(self):
        """切页动画盖在页上的那张位图必须是透明底。

        它铺满整块页区域、停留一整段动画；填主题底色就等于把背景图糊成一块死灰
        （2026-12-06 用户报的「切清单时整张背景图有大瑕疵」）。
        """
        pw = Path(_tmp.name) / "red_snap.png"
        self.assertIsNotNone(self.bd.install(self.win, _red_image(pw)))
        pump(120)
        pages = self.win.tabs.pages
        page = pages._cur_page if pages._cur_page is not None else pages._pages[0]
        pix = pages._snapshot(page)
        self.assertIsNotNone(pix, "页拍不出位图，切页动画会退回挪真页")
        self.assertTrue(pix.hasAlphaChannel(), "有背景图时快照必须带 alpha 通道")
        img = pix.toImage()
        alpha = [img.pixelColor(x, y).alpha()
                 for x in range(0, max(1, img.width()), max(1, img.width() // 40))
                 for y in range(0, max(1, img.height()), max(1, img.height() // 40))]
        clear = sum(1 for a in alpha if a == 0)
        self.assertGreater(clear, len(alpha) // 5,
                           "快照里几乎没有透明像素（%d/%d）：背景图会被整块盖住" % (clear, len(alpha)))
        # 没有图时必须回到不透明底（否则纯色窗口上滑动会露出窗口后面的一层）
        self.bd.install(self.win, "")
        pump(120)
        pix2 = pages._snapshot(page)
        self.assertIsNotNone(pix2)
        img2 = pix2.toImage()
        alpha2 = [img2.pixelColor(x, y).alpha()
                  for x in range(0, max(1, img2.width()), max(1, img2.width() // 40))
                  for y in range(0, max(1, img2.height()), max(1, img2.height() // 40))]
        self.assertEqual(sum(1 for a in alpha2 if a < 255), 0,
                         "无背景图时快照应铺满主题底色（不该留透明洞）")

    def test_02_corner_transparent_only_with_image(self):
        from ui.qt_main.grad_button import GradientButton
        pw = Path(_tmp.name) / "red_b.png"
        self.bd.apply_to_all(_red_image(pw))
        pump(60)
        # 必须挂在装了图的那个窗口里：_corner_paint_color 现在只认**本窗口**有没有图
        # （全局 is_active() 会让没有图的窗口跟着透），无父窗口时 window() 是按钮自己。
        btn = GradientButton("测试", theme=DARK_THEME, parent=self.win.centralWidget())
        self.assertEqual(btn._corner_paint_color().alpha(), 0)      # 有图 → 不铺
        self.assertEqual(QtGui.QColor(btn._corner_color()).alpha(), 255)   # 禁用态仍要实色
        self.bd.apply_to_all("")
        pump(60)
        self.assertFalse(self.bd.is_active())
        self.assertEqual(btn._corner_paint_color().alpha(), 255)    # 无图 → 照旧铺
        btn.deleteLater()

    def test_03_clear_restores_plain_background(self):
        self.assertFalse(self.bd.is_active())
        img = self.win.grab().toImage()
        same = sum(1 for a, b in zip(_grid(img), _grid(self.plain)) if a.name() == b.name())
        self.assertGreater(same, len(_grid(img)) * 0.97, "清掉图后没有回到纯色底")

    def test_05_large_editors_see_through(self):
        """清单编辑器与日志框要透出图 —— 不透的话用户看到的就是「没做到半透明」。"""
        eds = {n: self.win.findChild(QtWidgets.QTextEdit, n) for n in
               ("modListEdit", "configListEdit", "extraListEdit", "logEdit")}
        self.assertTrue(all(eds.values()), "主窗口里没找齐四个大文本区")
        pw = Path(_tmp.name) / "red_c.png"
        self.bd.apply_to_all(_red_image(pw))
        pump(80)
        for name, ed in eds.items():
            # 面板底色画在一块垫在 viewport 底下的子控件上(_GlassLayer):viewport 只留透明,
            # 底色带圆角、连 QSS padding 那一圈一起盖住。
            self.assertEqual(ed.viewport().styleSheet(), "background: transparent;", name)
            self.assertFalse(ed.viewport().autoFillBackground(), name)
            layer = ed.findChild(QtWidgets.QWidget, "_bdGlassLayer")
            self.assertIsNotNone(layer, "%s 没有面板底子控件" % name)
            # 同一层画底色和描边，覆盖整个边框盒，包括 viewport 外的 padding。
            self.assertEqual(layer.geometry(), ed.rect(), name)
        on = _reddish(_grid(self.win.grab().toImage()))
        self.bd._set_panels(self.win, False)      # 临时还原成不透明
        pump(80)
        off = _reddish(_grid(self.win.grab().toImage()))
        self.assertGreater(on, off + 30, "面板透明之后屏幕上看不出差别（on=%d off=%d）" % (on, off))
        self.bd.apply_to_all("")
        pump(60)
        for name, ed in eds.items():
            self.assertEqual(ed.styleSheet(), "", name)

    def _prepare_log_viewport(self):
        # 高缩放下主窗口可纵向滚动，取色前把日志面板完整移入截图范围。
        w = self.win
        self.addCleanup(w.resize, w.size())
        w.resize(w.size().expandedTo(QtCore.QSize(1024, 820)))
        pump(60)
        bar = w._main_scroll.verticalScrollBar()
        self.addCleanup(bar.setValue, bar.value())
        # ensureWidgetVisible 对文本框只保证光标可见，采样需要完整的日志区域。
        bar.setValue(bar.maximum())
        pump(40)
        vp = w.log_text.viewport()
        self.assertGreater(vp.height(), 20)
        self.assertTrue(w.rect().contains(QtCore.QRect(vp.mapTo(w, QtCore.QPoint()), vp.size())))

    def test_log_contrast_survives_switching_over_bright_and_dark_images(self):
        from ui.qt_main.accent import _contrast
        from utils.theme import LIGHT_THEME
        self._prepare_log_viewport()
        w = self.win
        self.addCleanup(w._switch_theme, w.theme)
        self.bd.install(w, "")
        w._clear_log()
        for theme, background in ((LIGHT_THEME, "#000000"), (DARK_THEME, "#ffffff")):
            path = Path(_tmp.name) / ("contrast-" + background[1:] + ".png")
            image = QtGui.QImage(240, 180, QtGui.QImage.Format_RGB32)
            image.fill(QtGui.QColor(background))
            self.assertTrue(image.save(str(path)))
            self.bd.apply_to_all(str(path))
            w._switch_theme(theme)
            pump(60)
            vp = w.log_text.viewport()
            center = vp.mapTo(w, vp.rect().center())
            shot = w.grab()
            bg = shot.toImage().pixelColor(center * shot.devicePixelRatioF()).name()
            self.assertNotEqual(bg, theme["log_bg"], "日志区仍应透出少量背景")
            for key, color in theme.items():
                if key.startswith("log_") and key.endswith("_fg"):
                    base = theme["danger_bg"] if key == "log_error_fg" else bg
                    self.assertGreaterEqual(_contrast(color, base), 4.5, (key, base))

    def test_idle_updates_share_only_their_own_video_frame(self):
        from unittest.mock import patch
        bd = self.bd.install(self.win, "")
        button = QtWidgets.QWidget(self.win)
        other = QtWidgets.QWidget()
        self.addCleanup(button.deleteLater)
        self.addCleanup(other.deleteLater)
        idle = self.bd.update_idle_decoration
        with (patch.object(bd, "is_video", return_value=True),
              patch.object(bd, "is_playing", return_value=True) as playing,
              patch.object(button, "update") as redraw,
              patch.object(other, "update") as separate):
            idle(button)
            idle(button)
            idle(other)
            separate.assert_called_once_with()
            redraw.assert_not_called()
            bd.videoFrameReady.emit()
            bd.videoFrameReady.emit()
            redraw.assert_called_once_with()
            self.assertFalse(bd._decoration_timer.isActive())

            # 末帧后暂停也要补画，已经销毁的控件不能再访问。
            removed = QtWidgets.QWidget(self.win)
            idle(removed)
            idle(button)
            removed.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(removed, QtCore.QEvent.DeferredDelete)
            playing.return_value = False
            pump(70)
            self.assertEqual(redraw.call_count, 2)
            self.assertFalse(bd._decorations)
            idle(button)
            self.assertEqual(redraw.call_count, 3)

    def test_log_video_shows_motion_and_keeps_text_legible(self):
        from unittest.mock import patch
        from ui.qt_main.accent import _contrast
        from utils.theme import LIGHT_THEME

        self._prepare_log_viewport()
        w = self.win
        bd = self.bd.install(w, "")
        self.addCleanup(w._switch_theme, w.theme)
        self.addCleanup(self.bd.apply_to_all, "")
        w._clear_log()
        w.log("已有日志", "INFO")
        path = _red_image(Path(_tmp.name) / "before-video.png")
        self.bd.apply_to_all(path)

        def start_video(_path):
            bd._video_active = True
            bd._video_img = QtGui.QImage(160, 90, QtGui.QImage.Format_RGB32)
            bd._video_img.fill(QtCore.Qt.black)

        # 图片切到视频时，面板本来就已经启用。旧日志也要同步更新。
        with patch.object(bd, "_start_video", start_video):
            self.bd.apply_to_all("test.mp4")
        w._open_big_log_view()
        self.addCleanup(w._log_big_view.hide)
        lines = [("新增日志", "INFO"), ("注意", "WARNING"), ("演练", "SIMULATE"),
                 ("完成", "SUCCESS"), ("失败", "ERROR"), ("开始迁移", "INFO"),
                 ("检查结果", "INFO"), ("目标里已有", "INFO"), ("📍 定位", "INFO")]
        for message, level in lines:
            w.log(message, level)
        w._flush_log_fades()
        doc = w.log_text.document()
        big = w._log_big_text.document()
        self.assertEqual(big.find("新增日志").charFormat().foreground().color().name(),
                         w.theme["log_info_fg"])
        for theme in (DARK_THEME, LIGHT_THEME, DARK_THEME):
            w._switch_theme(theme)
            pump(60)
            vp = w.log_text.viewport()
            self.assertGreater(vp.height(), 20)
            point = vp.mapTo(w, QtCore.QPoint(vp.width() * 3 // 4, vp.height() // 2))
            colors = []
            for frame in (QtCore.Qt.black, QtCore.Qt.white):
                bd._video_img.fill(frame)
                shot = w.grab()
                colors.append(shot.toImage().pixelColor(point * shot.devicePixelRatioF()))
            self.assertGreaterEqual(colors[1].red() - colors[0].red(), 60)
            for message, _ in [("已有日志", "INFO"), *lines]:
                fmt = doc.find(message).charFormat()
                role = fmt.property(w._LOG_ROLE)
                fg = fmt.foreground().color()
                self.assertEqual(fg.alpha(), 255)
                self.assertEqual(big.find(message).charFormat().foreground().color().name(), theme[role])
                bases = [fmt.background().color()] if role == "log_error_fg" else colors
                for bg in bases:
                    self.assertGreaterEqual(_contrast(fg, bg), 4.5, (role, fg.name(), bg.name()))
        self.bd.apply_to_all(path)
        self.assertEqual(doc.begin().begin().fragment().charFormat().foreground().color().name(),
                         DARK_THEME["log_info_fg"])

    def test_06_every_input_and_view_goes_transparent(self):
        """按类扫：路径框 / 存档名 / 三个清单 / 日志都要透。

        只写死四个 objectName 的时候，用户看到的还是「只改了执行日志区域」——
        所以这里断言的是「窗口里所有 QLineEdit/QTextEdit/... 都被处理过」。
        """
        kinds = (QtWidgets.QLineEdit, QtWidgets.QTextEdit,
                 QtWidgets.QPlainTextEdit, QtWidgets.QListWidget, QtWidgets.QTreeWidget)
        found = []
        for cls in kinds:
            found.extend(w for w in self.win.findChildren(cls) if w.window() is self.win)
        self.assertTrue(found, "主窗口里没扫到任何输入框/列表")
        pw = Path(_tmp.name) / "red_g.png"
        self.bd.apply_to_all(_red_image(pw))
        pump(80)
        for wdg in found:
            if bool(wdg.property("roundedEdit")):
                # 自绘输入框(RoundedLineEdit)不走样式表,透明度在 paintEvent 里画
                self.assertEqual(wdg.styleSheet(), "", type(wdg).__name__)
                continue
            if hasattr(wdg, "viewport"):
                self.assertEqual(wdg.viewport().styleSheet(), "background: transparent;",
                                 type(wdg).__name__)
                self.assertIsNotNone(wdg.findChild(QtWidgets.QWidget, "_bdGlassLayer"),
                                     type(wdg).__name__)
            else:
                # 没有 viewport 的(输入框):底色带圆角直接设在控件样式表上
                self.assertIn("rgba(", wdg.styleSheet(), type(wdg).__name__)
        self.bd.apply_to_all("")
        pump(60)
        for wdg in found:
            self.assertEqual(wdg.styleSheet(), "", type(wdg).__name__)
            if hasattr(wdg, "viewport"):
                self.assertEqual(wdg.viewport().styleSheet(), "", type(wdg).__name__)
                self.assertIsNone(wdg.findChild(QtWidgets.QWidget, "_bdGlassLayer"),
                                  type(wdg).__name__)

    def test_07_section_title_line_is_skipped_not_covered(self):
        """区段标题压着的那截上边线：有图时「不画」，而不是铺一块主题底色盖住。

        铺色的版本在照片上就是一块方板（用户原话「文字背景有点问题」）。像素层面两种做法
        渲染进 QImage 长得一样（都不画线），差别只在底下透出来的是照片还是实色，所以这里钉
        契约：有图时 SectionFrame 把 top_gap 交给 draw_3d_border_physical（少画那截线），
        没图时不传（维持 Tk 那种「底色盖线」）。
        """
        from ui.qt_main import look
        calls = []
        real = look.draw_3d_border_physical

        def spy(*a, **kw):
            calls.append(kw.get("top_gap", "missing"))
            return real(*a, **kw)

        box = look.SectionFrame("标题行", DARK_THEME)
        box.resize(320, 90)
        img = QtGui.QImage(box.size(), QtGui.QImage.Format_ARGB32)
        img.fill(QtGui.QColor(DARK_THEME.get("bg")))
        look.draw_3d_border_physical = spy
        try:
            box.render(img)
            self.assertEqual(calls, [None], "纯色底不该给 top_gap")
            calls.clear()
            self.bd.apply_to_all(_red_image(Path(_tmp.name) / "red3.png"))
            pump(60)
            box.render(img)
        finally:
            look.draw_3d_border_physical = real
        self.assertTrue(calls and calls[0], "有背景图时必须给 top_gap")
        gaps = [c for c in calls if isinstance(c, tuple)]
        self.assertTrue(gaps, "有背景图时必须给出 top_gap: %r" % (calls,))
        self.assertEqual(len(gaps[0]), 2)
        self.assertLess(gaps[0][0], gaps[0][1])
        self.bd.apply_to_all("")
        pump(60)

    def test_sample_uses_current_bundle_after_moving_or_updating(self):
        from unittest import mock
        sample = self.bd.BUILTIN_VIDEO
        layer = self.bd.install(self.win)
        with (mock.patch.object(layer, "set_path") as load,
              mock.patch.object(sys, "_MEIPASS", str(Path(_tmp.name) / "v1"), create=True)):
            self.bd.apply_to_all(sample)
            load.assert_called_once_with(str(Path(sys._MEIPASS) / "assets" / "backgrounds" / "main.mp4"))
            self.assertEqual(self.win.config["main_bg_image"], sample)
            self.assertEqual(_cfg.load_raw_config()["main_bg_image"], sample)
            sys._MEIPASS = str(Path(_tmp.name) / "v2")
            self.bd.install(self.win)
            load.assert_called_with(str(Path(sys._MEIPASS) / "assets" / "backgrounds" / "main.mp4"))
            self.assertEqual(self.bd.resolve_path("D:/other/main.mp4"), "D:/other/main.mp4")
        self.bd.apply_to_all("")

    def test_04_writes_config_and_keeps_snapshot_in_sync(self):
        pw = Path(_tmp.name) / "red2.png"
        path = _red_image(pw)
        self.bd.apply_to_all(path)
        pump(60)
        self.assertEqual(str(_cfg.load_raw_config().get("main_bg_image") or ""), path)
        self.assertEqual(str(self.win.config.get("main_bg_image") or ""), path)
        self.bd.apply_to_all("")
        pump(60)
        self.assertEqual(str(_cfg.load_raw_config().get("main_bg_image") or ""), "")
        self.assertEqual(str(self.win.config.get("main_bg_image") or ""), "")

    def _half_image(self, path, w=2400, h=1200, a="#ff0000", b="#0000ff"):
        im = QtGui.QImage(w, h, QtGui.QImage.Format_RGB32)
        im.fill(QtGui.QColor(a))
        p = QtGui.QPainter(im)
        p.fillRect(w // 2, 0, w // 2, h, QtGui.QColor(b))
        p.end()
        im.save(str(path))
        return str(path)

    def test_08_framing_offset_pans_the_image(self):
        """取景位置：-100 = 露图的左/上边，0 = 居中，100 = 右/下边。"""
        path = self._half_image(Path(_tmp.name) / "half.png")
        bd = self.bd.install(self.win, path)
        pump(80)
        self.assertIsNotNone(bd)
        bd.sync_from_window()
        pm = bd._scaled()
        self.assertFalse(pm.isNull())
        dpr = float(pm.devicePixelRatio() or 1.0)
        over_w = pm.width() / dpr - bd.width()
        over_h = pm.height() / dpr - bd.height()
        self.assertGreater(over_w, 0, "2400x1200 的图在 1000 宽的窗口上应该横向有富余")

        bd.set_offset(-100, 0)
        self.assertAlmostEqual(bd._draw_pos(pm).x(), 0.0, 2)
        bd.set_offset(0, 0)
        self.assertAlmostEqual(bd._draw_pos(pm).x(), -over_w / 2.0, 2)
        bd.set_offset(100, 0)
        self.assertAlmostEqual(bd._draw_pos(pm).x(), -over_w, 2)
        bd.set_offset(0, -100)
        self.assertAlmostEqual(bd._draw_pos(pm).y(), 0.0, 2)

        # 写配置 + 同步快照（主窗口 merge 保存，不同步就会被写回旧值）
        self.bd.apply_offset(30, -40)
        pump(60)
        self.assertEqual(bd.offset(), (30, -40))
        self.assertEqual(list(_cfg.load_raw_config().get("main_bg_offset") or []), [30, -40])
        self.assertEqual(list(self.win.config.get("main_bg_offset") or []), [30, -40])
        # 超范围要夹住，不能画出负数/越界的取景
        self.bd.set_offset_all(999, -999)
        self.assertEqual(bd.offset(), (100, -100))

        self.bd.apply_offset(0, 0)
        self.bd.apply_to_all("")
        pump(60)

    def test_09_settings_sliders_move_the_backdrop(self):
        """设置页的两个滑杆：有图才可用，松手写配置，居中按钮复位。"""
        from ui.qt_main.settings import SettingsDialog
        path = self._half_image(Path(_tmp.name) / "half2.png")
        self.bd.apply_to_all(path)
        self.win.config["main_bg_image"] = path
        pump(60)
        bd = self.bd.install(self.win, path)
        pump(60)

        dlg = SettingsDialog(self.win, dict(self.win.config))
        try:
            dlg.show()
            pump(80)
            self.assertTrue(dlg.bg_off_x.isEnabled(), "有图时水平滑杆要可用")
            self.assertTrue(dlg.bg_center_btn.isEnabled())
            dlg.bg_off_x.setValue(-60)
            dlg.bg_off_y.setValue(35)
            dlg._on_bg_offset()
            pump(60)
            self.assertEqual(bd.offset(), (-60, 35))
            self.assertEqual(list(_cfg.load_raw_config().get("main_bg_offset") or []), [-60, 35])
            dlg._center_bg()
            pump(60)
            self.assertEqual((dlg.bg_off_x.value(), dlg.bg_off_y.value()), (0, 0))
            self.assertEqual(bd.offset(), (0, 0))
            self.assertEqual(list(_cfg.load_raw_config().get("main_bg_offset") or []), [0, 0])
        finally:
            dlg.close()
            dlg.deleteLater()
        self.bd.apply_offset(0, 0)
        self.bd.apply_to_all("")
        pump(60)


if __name__ == "__main__":
    unittest.main()
