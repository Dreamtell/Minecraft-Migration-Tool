"""Qt 主界面外观层(ui/qt_main/look.py、winstyle.py)的回归测试。

钉的是「和 Tk 对过的数值」:颜色算法、3D 边的像素、按钮/输入框尺寸、深浅标题栏色值。
这些数来自对 Tk 版实测截图(_dctest/accept/shots/tk_main.png)和 utils/helpers.py 的逐项核对,
改它们之前先想清楚是不是在偏离 Tk。
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_tmp = tempfile.TemporaryDirectory(prefix="mctool-qt-look-")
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

_cfg.CONFIG_FILE = CFG
APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def pump(ms):
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        APP.processEvents(QtCore.QEventLoop.AllEvents, 5)
        time.sleep(0.002)


def _px(img, x, y):
    return "#%06x" % (img.pixel(x, y) & 0xffffff)


class ColorMathTests(unittest.TestCase):
    """和 utils/helpers.py 同名函数逐点对账(那个模块 import tkinter,这里不 import,抄了算法)。"""

    def test_lighten_and_shade(self):
        from ui.qt_main import look
        # 0x1e+40=0x46, 0x88+40=0xb0, 0xe5+40=0x10d→夹到 0xff
        self.assertEqual(look.lighten("#1e88e5"), "#46b0ff")
        self.assertEqual(look.lighten("#ffffff"), "#ffffff")           # 越界夹住
        self.assertEqual(look.shade("#101010", -40), "#000000")

    def test_tone_goes_toward_opposite(self):
        from ui.qt_main import look
        dark = look.tone("#2e2e2e", 0.14)
        light = look.tone("#f0f0f0", 0.14)
        self.assertGreater(int(dark[1:3], 16), 0x2e)        # 深底往亮混
        self.assertLess(int(light[1:3], 16), 0xf0)          # 浅底往暗混
        self.assertEqual(look.tone("garbage", 0.14), "#c8c8c8")
        self.assertEqual(look.tone("garbage", 0.68), "#707070")

    def test_tone_matches_tk_source(self):
        """抽出 Tk 里 _tone 的源码在隔离命名空间里执行,和这边逐点比。"""
        src = (Path(__file__).resolve().parents[1] / "Minecraft迁移工具" / "utils" / "helpers.py")
        text = src.read_text(encoding="utf-8")
        a = text.index("def _tone(bg, t):")
        b = text.index("def hover_pair(colors):")
        ns = {}
        exec(text[a:b], ns)
        from ui.qt_main import look
        for bg in ("#2e2e2e", "#f0f0f0", "#3e3e3e", "#ffffff", "#000000", "#808080"):
            for t in (0.14, 0.68):
                self.assertEqual(look.tone(bg, t), ns["_tone"](bg, t), (bg, t))

    def test_three_d_shades_match_tk_pixels(self):
        """深底 #2e2e2e 的两色就是 Tk LabelFrame 实际画出来的 #979797 / #1b1b1b。"""
        from ui.qt_main import look
        self.assertEqual(look.three_d_shades("#2e2e2e"), ("#979797", "#1b1b1b"))
        # 红条(warning_bg)的 ridge:亮 #aa9999 暗 #331e1e,也是截图里的实际色
        self.assertEqual(look.three_d_shades("#553333"), ("#aa9999", "#331e1e"))

    def test_entry_border(self):
        from ui.qt_main import look
        from utils.theme import DARK_THEME, LIGHT_THEME
        self.assertEqual(look.entry_border(DARK_THEME), "#4a4a4a")
        self.assertEqual(look.entry_border(DARK_THEME, focus=True), "#64b5f6")
        self.assertEqual(look.entry_border(LIGHT_THEME, focus=True), "#4a90d9")

    def test_is_dark(self):
        from ui.qt_main import look
        from utils.theme import DARK_THEME, LIGHT_THEME
        self.assertTrue(look.is_dark(DARK_THEME))
        self.assertFalse(look.is_dark(LIGHT_THEME))


class QssTests(unittest.TestCase):
    def test_builds_for_both_themes_and_has_every_kind(self):
        from ui.qt_main import look
        from utils.theme import DARK_THEME, LIGHT_THEME
        for th in (DARK_THEME, LIGHT_THEME):
            q = look.build_qss(th)
            for kind in look.KIND_COLORS:
                self.assertIn('QPushButton[tone="%s"]' % kind, q)
            # 写死 Tk 的值(RoundedEntry radius=12、RoundedTextArea radius=8),不引用常量,
            # 否则改常量时断言跟着变,什么也测不到
            self.assertIn("border-radius: 12px", q)
            self.assertIn("border-radius: 8px", q)

    def test_button_colors_are_the_tk_ones(self):
        from ui.qt_main import look
        self.assertEqual(look.BTN_NEUTRAL, ("#1e88e5", "#42a5f5"))
        self.assertEqual(look.BTN_ADD, ("#43a047", "#66bb6a"))
        self.assertEqual(look.BTN_DANGER, ("#e53935", "#ff5252"))
        self.assertEqual(look.BTN_TOOL, ("#546e7a", "#78909c"))
        self.assertEqual(look.BTN_THEME, ("#8e24aa", "#ab47bc"))
        self.assertEqual((look.BTN_RADIUS, look.BTN_HEIGHT, look.ENTRY_HEIGHT), (8, 30, 30))
        self.assertEqual((look.ENTRY_RADIUS, look.AREA_RADIUS), (12, 8))

    def test_entry_height_lands_on_whole_device_pixels(self):
        """输入框高 × 缩放必须落在整设备像素上，否则描边压在半个像素上。

        30 逻辑像素在 125% 缩放下是 37.5 —— 顶边亮、底边被冲淡、圆角下半圈被裁
        （用户报的「高亮框有时候有隐藏瑕疵」，只在分数缩放的机器上出现）。
        取 Tk 的 30 物理像素 ÷ 缩放，两边就都对齐了。
        """
        from unittest import mock
        from ui.qt_main import look
        expect = {1.0: 30, 1.25: 24, 1.5: 20, 2.0: 15}
        for dpr, want in expect.items():
            with mock.patch.object(look, "_ui_dpr", lambda d=dpr: d):
                h = look.entry_h()
            self.assertEqual(h, want, "%.2f 缩放下应为 %s 逻辑像素" % (dpr, want))
            self.assertAlmostEqual(h * dpr, round(h * dpr), delta=0.01)

    def test_focus_only_changes_the_border_colour(self):
        """聚焦不许改描边宽度：改宽度会让边框盒胀 2 逻辑像素，分数缩放下重新
        落到半像素，聚焦那一刻高亮框还会变形状。Tk 也只换描边色。
        """
        import re
        from ui.qt_main import look
        from utils.theme import DARK_THEME, LIGHT_THEME
        for theme in (DARK_THEME, LIGHT_THEME):
            qss = look.build_qss(theme)
            # 只认「选择器以 QLineEdit:focus 开头」的规则：注释里提到这几个字、
            # 或别的规则的选择器列表里带上 focus 状态，都不该被当成本条测的对象。
            rules = re.findall(r"(?m)^\s*QLineEdit:focus\b[^{]*\{([^}]*)\}", qss)
            self.assertTrue(rules, "QSS 里应当有 QLineEdit:focus 规则")
            for body in rules:
                self.assertIn("1px", body)
                self.assertNotIn("2px", body)

    def test_only_editors_with_a_painted_border_reserve_a_transparent_frame(self):
        from ui.qt_main import look
        from utils.theme import DARK_THEME, LIGHT_THEME

        for theme in (DARK_THEME, LIGHT_THEME):
            host = QtWidgets.QWidget()
            self.addCleanup(host.deleteLater)
            self.addCleanup(host.close)
            host.theme = theme
            host.setStyleSheet(look.build_qss(theme))
            lay = QtWidgets.QVBoxLayout(host)
            plain = QtWidgets.QTextEdit()
            custom = QtWidgets.QTextEdit()
            look.attach_edit_border(custom)
            lay.addWidget(plain)
            lay.addWidget(custom)
            host.show()
            host.activateWindow()
            APP.processEvents()
            for edit in (plain, custom):
                edit.setFocus()
                APP.processEvents()
                self.assertTrue(edit.hasFocus())
                image = edit.grab().toImage()
                accent = look.entry_border(theme, focus=True)
                self.assertEqual(_px(image, image.width() // 2, 0), accent)
                if edit is custom:
                    self.assertEqual(_px(image, image.width() // 2, 1), accent)
                before = edit.viewport().geometry()
                edit.clearFocus()
                APP.processEvents()
                self.assertEqual(edit.viewport().geometry(), before)
                image = edit.grab().toImage()
                self.assertEqual(_px(image, image.width() // 2, 0), look.entry_border(theme))

    def test_list_scrollbar_has_a_floating_thumb_and_full_width_hit_area(self):
        from PySide6.QtTest import QTest
        from ui.qt_main import look
        from ui.qt_main.window import ListEdit
        from utils.theme import DARK_THEME, LIGHT_THEME

        host = QtWidgets.QWidget()
        self.addCleanup(host.deleteLater)
        self.addCleanup(host.close)
        edit = ListEdit()
        edit.setObjectName("modListEdit")
        edit.setPlainText("sample.jar\n" * 400)
        QtWidgets.QVBoxLayout(host).addWidget(edit)
        host.resize(380, 190)
        bar = edit.verticalScrollBar()
        host.show()
        for theme in (DARK_THEME, LIGHT_THEME):
            host.setStyleSheet(look.build_qss(theme))
            bar.setValue(0)
            QTest.mouseMove(host, QtCore.QPoint(2, 2))
            APP.processEvents()
            self.assertEqual(bar.width(), 12)
            opt = QtWidgets.QStyleOptionSlider()
            bar.initStyleOption(opt)
            style = QtWidgets.QStyle
            thumb = bar.style().subControlRect(style.CC_ScrollBar, opt, style.SC_ScrollBarSlider, bar)
            self.assertGreaterEqual(thumb.height(), 26)
            self.assertGreater(thumb.top(), 0)
            mid = thumb.center().y()
            img = bar.grab().toImage()
            dpr = img.devicePixelRatio()
            y = round(mid * dpr)
            self.assertEqual(_px(img, 0, y), _px(img, img.width() // 2, img.height() // 2))
            self.assertNotEqual(_px(img, 0, y), _px(img, img.width() // 2, y))
            # 在可见滑块之外按下仍能拖动，悬停与按下不改变内容区尺寸。
            before = edit.viewport().geometry()
            pos = QtCore.QPoint(1, mid)
            QTest.mouseMove(bar, pos)
            QTest.mousePress(bar, QtCore.Qt.LeftButton, pos=pos)
            self.assertTrue(bar.isSliderDown())
            self.assertEqual(_px(bar.grab().toImage(), img.width() // 2, y), theme["card_sel_bar"])
            end = QtCore.QPoint(1, bar.height() - 1)
            QTest.mouseMove(bar, end)
            QTest.mouseRelease(bar, QtCore.Qt.LeftButton, pos=end)
            self.assertEqual(bar.value(), bar.maximum())
            self.assertEqual(edit.viewport().geometry(), before)

    def test_physical_rounded_border_is_integer_device_pixels_at_fractional_dpr(self):
        """描边四边在 100/125/150/175/200% 下都是同样的整设备像素（1 或 2）。"""
        from ui.qt_main import look
        fg = QtGui.QColor("#4a90d9").getRgb()[:3]
        bg = QtGui.QColor("#ffffff").getRgb()[:3]

        def coverage(px):
            parts = [(w - val) / float(w - f)
                     for val, f, w in zip(px[:3], fg, bg) if f != w]
            return max(0.0, min(1.0, sum(parts) / max(1, len(parts))))

        for dpr in (1.0, 1.25, 1.5, 1.75, 2.0):
            for width in (1, 2):
                W, H = 80, 50
                img = QtGui.QImage(round(W * dpr), round(H * dpr),
                                   QtGui.QImage.Format_ARGB32)
                img.setDevicePixelRatio(dpr)
                img.fill(QtGui.QColor("#ffffff"))
                painter = QtGui.QPainter(img)
                look.draw_physical_rounded_border(
                    painter, QtCore.QRectF(0, 0, W, H), 8, "#4a90d9", width)
                painter.end()
                iw, ih = img.width(), img.height()
                midx, midy = iw // 2, ih // 2

                def total(pts):
                    return sum(coverage(QtGui.QColor(img.pixel(x, y)).getRgb())
                               for x, y in pts[:8])
                edges = {
                    "left": total([(x, midy) for x in range(8)]),
                    "right": total([(iw - 1 - x, midy) for x in range(8)]),
                    "top": total([(midx, y) for y in range(8)]),
                    "bottom": total([(midx, ih - 1 - y) for y in range(8)]),
                }
                for side, got in edges.items():
                    self.assertAlmostEqual(
                        got, width, delta=0.12,
                        msg="dpr=%.2f width=%d 时 %s 边实测 %.2f 个设备像素，%s"
                            % (dpr, width, side, got, edges))

    def test_disabled_rule_comes_after_hover(self):
        """禁用必须排在悬停后面,否则灰按钮被鼠标一碰就亮起来。"""
        from ui.qt_main import look
        from utils.theme import DARK_THEME
        q = look.button_rules(DARK_THEME)
        for kind in look.KIND_COLORS:
            self.assertLess(q.index('[tone="%s"]:hover' % kind),
                            q.index('[tone="%s"]:disabled' % kind))

    def test_disabled_face_is_tone_of_container(self):
        from ui.qt_main import look
        from utils.theme import DARK_THEME
        q = look.button_rules(DARK_THEME)
        self.assertIn(look.tone(DARK_THEME["bg"], 0.14), q)
        self.assertIn(look.tone(DARK_THEME["bg"], 0.68), q)

    def test_kind_aliases(self):
        from ui.qt_main import look
        self.assertEqual(look.kind_for("clear"), "danger")
        self.assertEqual(look.kind_for("scan"), "add")
        self.assertEqual(look.kind_for("neutral"), "neutral")
        self.assertIsNone(look.kind_for("whatever"))
        self.assertIsNone(look.kind_for(None))


class BorderPixelTests(unittest.TestCase):
    """3D 边在整数缩放和小数缩放下都必须是「暗一像素 + 亮一像素」两圈,不能糊成一圈。"""

    @staticmethod
    def _render(widget, dpr):
        w = int(round(widget.width() * dpr))
        h = int(round(widget.height() * dpr))
        img = QtGui.QImage(w, h, QtGui.QImage.Format_RGB32)
        img.setDevicePixelRatio(dpr)
        img.fill(QtGui.QColor("#2e2e2e"))
        widget.render(img)
        return img

    def _frame(self, title=""):
        from ui.qt_main import look
        th = {"bg": "#2e2e2e", "labelframe_bg": "#2e2e2e", "labelframe_fg": "#ffffff"}
        f = look.SectionFrame(title, th)
        f.resize(200, 80)
        return f

    def test_groove_has_two_rings_at_integer_scale(self):
        for dpr in (1.0, 2.0):
            f = self._frame()
            img = self._render(f, dpr)
            y = int(40 * dpr)
            row = [_px(img, x, y) for x in range(0, 4)]
            self.assertEqual(row[:2], ["#1b1b1b", "#979797"], (dpr, row))
            f.deleteLater()

    def test_groove_keeps_both_rings_when_origin_is_fractional(self):
        """控件原点落在 12.5 物理像素(125% 缩放 + 10 逻辑 px 边距)时,两圈不能并成一圈。"""
        from ui.qt_main import look
        th = {"bg": "#2e2e2e", "labelframe_bg": "#2e2e2e", "labelframe_fg": "#ffffff"}
        host = QtWidgets.QWidget()
        host.setStyleSheet("QWidget{background:#2e2e2e;}")
        lay = QtWidgets.QVBoxLayout(host)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.addWidget(look.SectionFrame("", th))
        host.resize(300, 120)
        img = QtGui.QImage(375, 150, QtGui.QImage.Format_RGB32)
        img.setDevicePixelRatio(1.25)
        img.fill(QtGui.QColor("#2e2e2e"))
        host.render(img)
        row = [_px(img, x, 75) for x in range(8, 22)]
        self.assertIn("#1b1b1b", row, row)
        self.assertIn("#979797", row, row)
        i = row.index("#1b1b1b")
        self.assertEqual(row[i + 1], "#979797", row)       # 暗圈紧挨着亮圈
        host.deleteLater()

    def test_banner_ridge_uses_light_outside(self):
        from ui.qt_main import look
        th = {"warning_bg": "#553333", "warning_fg": "#ff8888"}
        b = look.WarningBanner("x", th)
        b.resize(200, 40)
        img = self._render(b, 1.0)
        col = [_px(img, 100, y) for y in range(0, 3)]
        self.assertEqual(col[:2], ["#aa9999", "#331e1e"], col)     # 亮在外,暗在内(RIDGE)
        b.deleteLater()


class WindowLookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui.qt_main.window import QtMainWindow
        cls.W = QtMainWindow

    def make(self, theme="dark"):
        _cfg.save_raw_config({"language": "zh", "theme": theme, "net_float_on": False})
        w = self.W()
        w.resize(1180, 900)
        w.show()
        pump(60)
        self.addCleanup(self._close, w)
        return w

    @staticmethod
    def _close(w):
        w.hide()
        w._close_session_log()
        w.deleteLater()
        pump(30)

    def test_structure_matches_tk_cards(self):
        from ui.qt_main import look
        w = self.make()
        titles = [s.title() for s in w.findChildren(look.SectionFrame)]
        self.assertEqual(titles, [
            "📤 旧版整合包（要迁移出去的源）", "⬇ 新版整合包（迁移目的地）", "存档文件夹名称",
            "清单（三个页共用一个区，点标签切换）", "执行日志"])
        self.assertIn("本工具完全免费", w.warning_banner.label.text())

    def test_button_and_entry_sizes_follow_tk(self):
        from ui.qt_main import look
        w = self.make()
        d = w.devicePixelRatioF()
        for key in ("scan_diff", "clear_mods", "mod_magnify", "add_mods"):
            h = w._btn_widgets[key].geometry().height()
            self.assertEqual(h, round(look.BTN_HEIGHT / d), (key, h))
        self.assertEqual(w.source_edit.geometry().height(), round(look.ENTRY_HEIGHT / d))
        self.assertEqual(w.world_edit.geometry().height(), round(look.ENTRY_HEIGHT / d))
        # Tk 的 46×34 和 44×34 是物理像素，Qt 的 geometry 返回逻辑像素。
        self.assertEqual((w.settings_btn.width(), w.settings_btn.height()), (round(46 / d), round(34 / d)))
        self.assertEqual((w.theme_btn.width(), w.theme_btn.height()), (round(44 / d), round(34 / d)))
        self.assertGreaterEqual(d, 1.0)

    def test_path_edits_use_data_colors(self):
        w = self.make()
        self.assertEqual(w.source_edit.objectName(), "pathEdit")
        self.assertEqual(w.world_edit.objectName(), "worldEdit")
        self.assertEqual(w.log_text.objectName(), "logEdit")
        q = w.styleSheet()
        self.assertIn(w.theme["data_fg"], q)
        self.assertIn(w.theme["data_id_fg"], q)
        self.assertIn(w.theme["log_bg"], q)

    def test_buttons_carry_semantic_kind(self):
        w = self.make()
        want = {"scan_diff": "add", "add_mods": "add", "changelog": "add",
                "clear_mods": "danger", "check_mods": "neutral", "mod_magnify": "neutral",
                "browse_source": "neutral", "log_clear": "danger", "fail_locate": "danger",
                "log_big": "neutral", "history": "neutral"}
        for key, kind in want.items():
            self.assertEqual(w._btn_widgets[key].property("kind"), kind, key)

    def test_theme_toggle_restyles_everything(self):
        from ui.qt_main import look
        w = self.make("dark")
        before = w.styleSheet()
        w._toggle_theme()
        pump(40)
        self.assertNotEqual(w.styleSheet(), before)
        self.assertIn(w.theme["bg"], w.styleSheet())
        for sec in w.findChildren(look.SectionFrame):
            self.assertEqual(sec._theme["bg"], w.theme["bg"])
        self.assertEqual(w.warning_banner._theme["warning_bg"], w.theme["warning_bg"])
        # 约定同 Tk:按钮画的是「点了会变成什么」。深色 → 显示太阳(去浅色),浅色 → 显示月亮
        self.assertEqual(w.theme_btn.text(), "🌙")

    def test_chunk_tooltip_keeps_rounded_frame_and_shadow_across_themes(self):
        from utils.theme import DARK_THEME, LIGHT_THEME
        w = self.make("dark")
        button = w.chunk_btn
        for theme in (DARK_THEME, LIGHT_THEME, DARK_THEME):
            if w.theme["bg"] != theme["bg"]:
                w._switch_theme(theme)
            QtWidgets.QToolTip.showText(button.mapToGlobal(button.rect().center()),
                                        button.toolTip(), button)
            pump(30)
            tip = next(t for t in APP.topLevelWidgets() if t.isVisible()
                       and t.windowType() == QtCore.Qt.ToolTip and isinstance(t, QtWidgets.QLabel))
            try:
                self.assertEqual(tip.text(), button.toolTip())
                self.assertTrue(tip.windowFlags() & QtCore.Qt.FramelessWindowHint)
                self.assertTrue(tip.testAttribute(QtCore.Qt.WA_TranslucentBackground))
                self.assertIsInstance(tip.graphicsEffect(), QtWidgets.QGraphicsDropShadowEffect)
                img = tip.grab().toImage()
                scale = img.devicePixelRatio()

                def pixel(x, y):
                    return img.pixelColor(int(x * scale), int(y * scale))

                self.assertEqual(pixel(0, 0).alpha(), 0)
                self.assertLess(pixel(10, 8).alpha(), 128)  # 圆角
                self.assertTrue(0 < pixel(8, 23).alpha() < 128)  # 柔和阴影
                self.assertNotEqual(pixel(10, 23), pixel(14, 23))  # 描边
                self.assertEqual(pixel(14, 23), QtGui.QColor(theme["entry_bg"]))
            finally:
                tip.close()
                pump(20)

    def test_tooltip_fades_in_place_and_restores_native_effects(self):
        from unittest.mock import patch
        from ui.qt_main import look
        from ui.qt_frame_anim import FrameAnim
        from utils import fx

        app = QtWidgets.QApplication
        roll, fade = QtCore.Qt.UI_AnimateTooltip, QtCore.Qt.UI_FadeTooltip
        for scale in (1.0, 0.0):
            tip = QtWidgets.QLabel("tip", None, QtCore.Qt.ToolTip)
            self.addCleanup(tip.deleteLater)
            effects = {roll: True, fade: False}
            with patch.object(app, "isEffectEnabled", effects.get), \
                    patch.object(app, "setEffectEnabled", effects.__setitem__), \
                    patch.object(fx, "anim_scale", return_value=scale):
                look._fade_tooltip(tip)
                self.assertFalse(any(effects.values()))
                anim = tip.findChild(FrameAnim)
                if scale:
                    self.assertLess(tip.windowOpacity(), .1)
                    anim.setCurrentTime(anim.duration() // 2)
                    self.assertTrue(0 < tip.windowOpacity() < 1)
                    anim.setCurrentTime(anim.duration())
                else:
                    self.assertIsNone(anim)
                self.assertEqual(tip.windowOpacity(), 1.0)
                APP.processEvents()
                self.assertEqual(effects, {roll: True, fade: False})

    def test_crash_mode_tooltip_has_transparent_outer_margin(self):
        from ui.qt_main.crash_page import CrashWindow
        w = self.make("dark")
        dialog = CrashWindow(w, w.theme)
        dialog.show()
        pump(30)
        button = dialog.mode_btn
        QtWidgets.QToolTip.showText(button.mapToGlobal(button.rect().center()),
                                    button.toolTip(), button)
        pump(30)
        tip = next(t for t in APP.topLevelWidgets() if t.isVisible()
                   and t.windowType() == QtCore.Qt.ToolTip and isinstance(t, QtWidgets.QLabel))
        try:
            self.assertEqual(tip.text(), button.toolTip())
            self.assertIsInstance(tip.graphicsEffect(), QtWidgets.QGraphicsDropShadowEffect)
            self.assertEqual(tip.grab().toImage().pixelColor(0, 0).alpha(), 0)
        finally:
            tip.close()
            dialog.close()
            pump(20)

    def test_tray_menu_tracks_theme_while_hidden(self):
        from ui.qt_main import look
        from ui.qt_main.tray import QtTray
        from utils.theme import LIGHT_THEME
        w = self.make("dark")
        tray = QtTray(parent=w)
        menu = tray.tray.contextMenu()
        self.assertEqual(menu.styleSheet(), look.menu_qss(w.theme))
        tray.set_close_to_tray(True)
        w._switch_theme(LIGHT_THEME)
        w.hide()
        menu.popup(QtCore.QPoint(40, 40))
        try:
            pump(30)
            self.assertEqual(menu.styleSheet(), look.menu_qss(w.theme))
            self.assertTrue(menu.testAttribute(QtCore.Qt.WA_TranslucentBackground))
            self.assertTrue(tray.act_close_to_tray.isChecked())
            self.assertEqual(menu.grab().toImage().pixelColor(0, 0).alpha(), 0)
        finally:
            menu.close()

    def test_theme_button_is_icon_only_with_tooltip(self):
        w = self.make("dark")
        self.assertEqual(w.theme_btn.text(), "☀")
        self.assertTrue(w.theme_btn.toolTip())
        w2 = self.make("light")
        self.assertEqual(w2.theme_btn.text(), "🌙")

    def test_apply_theme_never_raises_on_stylesheet(self):
        """样式表里有格式化符号(%)写坏过一次:整套主题静默失败。两套主题都要能生成。"""
        from ui.qt_main import look
        from utils.theme import DARK_THEME, LIGHT_THEME
        for th in (DARK_THEME, LIGHT_THEME):
            self.assertGreater(len(look.build_qss(th)), 3000)

    def test_scan_diff_uses_holo_button_and_respects_fx_and_scanning(self):
        """「🔍 扫描差异」使用方案 D 全息附魔按钮，联动 fx_level 与扫描忙态，隐藏自动停表。"""
        from utils import fx
        from ui.qt_main.grad_button import HoloGradientButton
        fx.set_level("standard")
        w = self.make("dark")
        btn = w._btn_widgets["scan_diff"]
        self.assertIsInstance(btn, HoloGradientButton)
        self.assertEqual(btn.property("kind"), "add")
        self.assertTrue(btn._holo_timer.isActive(), "可见且 fx=standard 时全息动画应运行")

        # 扫描忙态切换：即使禁用态也保持加速全息动画
        btn.set_scanning(True)
        self.assertTrue(btn.is_scanning())
        btn.setEnabled(False)
        self.assertTrue(btn._holo_timer.isActive(), "扫描忙态期间应保持加速动画")
        btn.set_scanning(False)
        self.assertFalse(btn._holo_timer.isActive(), "普通禁用态应停表")
        btn.setEnabled(True)
        self.assertTrue(btn._holo_timer.isActive())

        # 特效关闭档立刻停表，恢复档位续播
        fx.set_level("off")
        btn.sync_fx()
        self.assertFalse(btn._holo_timer.isActive(), "fx=off 时全息动画必须暂停")
        fx.set_level("standard")
        btn.sync_fx()
        self.assertTrue(btn._holo_timer.isActive())

        # 扫光无缝回绕检查：平时与悬停态下，shift=0.9999 与 shift=0.0001 两帧像素必须完全一致（0 像素跳变）
        # 且悬停态仍走连续自动扫光（shift=0.5 与 shift=0.0001 画面应不同，不锁死在鼠标位置）
        btn._holo_star_phase = 0.0
        for hover_t in (0.0, 1.0):
            btn._t = hover_t
            btn._holo_shift = 0.9999
            im_end = QtGui.QImage(btn.size(), QtGui.QImage.Format_ARGB32)
            im_end.fill(QtCore.Qt.transparent)
            btn.render(im_end)
            btn._holo_shift = 0.0001
            im_start = QtGui.QImage(btn.size(), QtGui.QImage.Format_ARGB32)
            im_start.fill(QtCore.Qt.transparent)
            btn.render(im_start)
            self.assertEqual(im_end, im_start, f"hover={hover_t} 时跨 1.0→0.0 循环边界必须零像素跳变")
            btn._holo_shift = 0.5
            im_mid = QtGui.QImage(btn.size(), QtGui.QImage.Format_ARGB32)
            im_mid.fill(QtCore.Qt.transparent)
            btn.render(im_mid)
            self.assertNotEqual(im_mid, im_start, f"hover={hover_t} 时全息扫光应持续自动扫过按钮")

        # 隐藏自动停表并释放高精度定时器
        w.hide()
        pump(20)
        self.assertFalse(btn._holo_timer.isActive())
        self.assertFalse(btn._holo_prec.held)

    def test_chunk_terrain_animation_is_scoped_and_stops_when_inactive(self):
        from utils import fx
        self.addCleanup(fx.set_level, fx.current())
        fx.set_level("standard")
        w = self.make()
        btn = w.chunk_btn
        terrain = btn._terrain
        self.assertTrue(terrain.isActive())
        self.assertIsNone(w.settings_btn._terrain)
        self.assertIsNone(w.crash_btn._terrain)
        for hover in (0.0, 1.0):
            btn._t = hover
            terrain.phase = 0.0
            start = btn.grab().toImage()
            terrain.phase = 0.25
            self.assertNotEqual(start, btn.grab().toImage())
            terrain.phase = 1.0
            self.assertEqual(start, btn.grab().toImage())
        btn.setEnabled(False)
        self.assertFalse(terrain.isActive())
        btn.setEnabled(True)
        self.assertTrue(terrain.isActive())
        fx.set_level("off")
        btn.grab()
        self.assertFalse(terrain.isActive())
        fx.set_level("standard")
        btn.grab()
        self.assertTrue(terrain.isActive())
        w.hide()
        self.assertFalse(terrain.isActive())
        w.show()
        self.assertTrue(terrain.isActive())

    def test_crash_btn_uses_radar_button_and_respects_fx_and_seam(self):
        """顶栏「🩺 崩溃诊断」使用方案 A 雷达激光按钮，联动 fx_level、禁用态、无缝回绕且隐藏停表。"""
        from utils import fx
        from ui.qt_main.grad_button import RadarGradientButton
        fx.set_level("standard")
        w = self.make("dark")
        btn = w.crash_btn
        self.assertIsInstance(btn, RadarGradientButton)
        self.assertEqual(btn.property("kind"), "tool")
        self.assertEqual(btn.height(), round(34 / w.devicePixelRatioF()))
        self.assertTrue(btn._radar_timer.isActive(), "可见且 fx=standard 时雷达扫描动画应运行")

        # 禁用态停表，恢复续播
        btn.setEnabled(False)
        self.assertFalse(btn._radar_timer.isActive(), "禁用态应停表")
        btn.setEnabled(True)
        self.assertTrue(btn._radar_timer.isActive())

        # 特效关闭档立刻停表，恢复档位续播
        fx.set_level("off")
        btn.sync_fx()
        self.assertFalse(btn._radar_timer.isActive(), "fx=off 时雷达动画必须暂停")
        fx.set_level("standard")
        btn.sync_fx()
        self.assertTrue(btn._radar_timer.isActive())

        # 无缝回绕检查：平时与悬停态下，cycle=0.9999 与 cycle=0.0001 两帧像素完全一致，且扫描中段有激光变化
        for hover_t in (0.0, 1.0):
            btn._t = hover_t
            btn._radar_cycle = 0.9999
            im_end = QtGui.QImage(btn.size(), QtGui.QImage.Format_ARGB32)
            im_end.fill(QtCore.Qt.transparent)
            btn.render(im_end)
            btn._radar_cycle = 0.0001
            im_start = QtGui.QImage(btn.size(), QtGui.QImage.Format_ARGB32)
            im_start.fill(QtCore.Qt.transparent)
            btn.render(im_start)
            self.assertEqual(im_end, im_start, f"hover={hover_t} 时跨 1.0→0.0 周期边界必须零像素跳变")
            btn._radar_cycle = 0.40
            im_mid = QtGui.QImage(btn.size(), QtGui.QImage.Format_ARGB32)
            im_mid.fill(QtCore.Qt.transparent)
            btn.render(im_mid)
            self.assertNotEqual(im_mid, im_start, f"hover={hover_t} 时雷达激光应持续自动扫过按钮")

        # 隐藏自动停表并释放高精度定时器
        w.hide()
        pump(20)
        self.assertFalse(btn._radar_timer.isActive())
        self.assertFalse(btn._radar_prec.held)


class TitleBarTests(unittest.TestCase):
    def test_non_windows_returns_false(self):
        from unittest import mock
        from ui.qt_main import winstyle
        with mock.patch.object(winstyle.sys, "platform", "linux"):
            self.assertFalse(winstyle.style_window_hwnd(1, True))

    def test_dwm_failure_returns_false_instead_of_raising(self):
        """DWM 调用抛异常时要被吞掉并返回 False；原来是 assertIn(结果, (True, False))，恒真。"""
        import ctypes
        from unittest import mock
        from ui.qt_main import winstyle
        boom = mock.MagicMock()
        boom.dwmapi.DwmSetWindowAttribute.side_effect = OSError("dwm 不可用")
        with mock.patch.object(winstyle.sys, "platform", "win32"), \
                mock.patch.object(ctypes, "windll", boom):
            self.assertFalse(winstyle.style_window_hwnd(1234, True))

    def test_dwm_success_writes_the_four_attributes(self):
        import ctypes
        from unittest import mock
        from ui.qt_main import winstyle
        fake = mock.MagicMock()
        with mock.patch.object(winstyle.sys, "platform", "win32"), \
                mock.patch.object(ctypes, "windll", fake):
            self.assertTrue(winstyle.style_window_hwnd(1234, True, round_corners=True))
        attrs = [c.args[1] for c in fake.dwmapi.DwmSetWindowAttribute.call_args_list]
        self.assertEqual([a.value for a in attrs], [20, 35, 36, 33])

    def test_dark_and_light_colors_match_tk(self):
        """写进 DWM 的标题栏色值和 helpers.style_window_hwnd 一致:深 #202020/白字,浅 #f0f0f0/黑字。"""
        import types
        from unittest import mock
        from ui.qt_main import winstyle
        calls = []

        class _Dwm:
            @staticmethod
            def DwmSetWindowAttribute(h, attr, ref, size):
                import ctypes
                calls.append((int(attr.value), ctypes.cast(ref, ctypes.POINTER(ctypes.c_int))[0]))
                return 0

        fake = types.SimpleNamespace(windll=types.SimpleNamespace(dwmapi=_Dwm))
        import ctypes as real
        for dark, caption, text in ((True, 0x202020, 0xffffff), (False, 0xf0f0f0, 0x000000)):
            calls.clear()
            with mock.patch.object(winstyle.sys, "platform", "win32"), \
                    mock.patch.dict(sys.modules, {"ctypes": types.SimpleNamespace(
                        windll=fake.windll, c_void_p=real.c_void_p, c_uint=real.c_uint,
                        c_int=real.c_int, byref=real.byref, sizeof=real.sizeof,
                        cast=real.cast, POINTER=real.POINTER)}):
                self.assertTrue(winstyle.style_window_hwnd(123, dark))
            got = dict(calls)
            self.assertEqual(got[20], 1 if dark else 0)
            self.assertEqual(got[35], caption)
            self.assertEqual(got[36], text)
            self.assertEqual(got[33], 2)


if __name__ == "__main__":
    unittest.main()
