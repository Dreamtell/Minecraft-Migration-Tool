"""外观对齐 Tk 的回归测试（本批 high 项）。

覆盖：
  · 主操作行在日志**上方**（同 Tk 的 opt_frame → log_frame）
  · 「开始迁移」「查看历史」都是 Tk 的 btn_h = 44，且字号档位对齐
  · 翻转按钮浅色面用 Tk 的饱和绿/红/琥珀，不是淡彩
  · 进度条填充取 card_sel_bar（不是 accent_fg）
  · INFO 行按 log_kinds 子类上色、阶段加粗；ERROR 整行 danger_bg 红底
  · 主题切换的圆形揭示在特效关闭/无截图时安全跳过
"""
import os
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_tmp = tempfile.TemporaryDirectory(prefix="mctool-qt-visual-")
CFG = os.path.join(_tmp.name, "config.json")
with open(CFG, "w", encoding="utf-8") as fh:
    fh.write('{"language":"zh","theme":"light","net_float_on":false}')
os.environ["MCTOOL_CONFIG"] = CFG
os.environ["MCTOOL_LANG"] = "zh"
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "Minecraft迁移工具")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from _testcfg import use_config as _use_config   # noqa: E402
from _testcfg import install_qt_autorelease  # noqa: E402
install_qt_autorelease()


def setUpModule():
    _use_config(CFG)


from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402
from utils import config as _cfg  # noqa: E402
from utils.theme import DARK_THEME, LIGHT_THEME  # noqa: E402

_cfg.CONFIG_FILE = CFG
APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def pump(ms):
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        APP.processEvents(QtCore.QEventLoop.AllEvents, 5)
        time.sleep(0.002)


class _Win(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui.qt_main.window import QtMainWindow
        cls.W = QtMainWindow

    def setUp(self):
        self.w = self.W()
        self.w.show()
        pump(30)

    def tearDown(self):
        self.w._migration_running = False
        self.w.hide()
        self.w._close_session_log()
        self.w.deleteLater()
        pump(30)


class MainActionRowTests(_Win):
    def test_action_row_sits_above_the_log(self):
        """Tk：先 opt_frame（开关+按钮）、后 log_frame；Qt 必须同序。

        按屏幕纵坐标判断（而不是数布局项）：主操作行里还有嵌套布局，
        数 item 时会把最上面的顶栏布局也算成「行」。
        """
        pump(40)
        row_y = self.w.start_btn.mapTo(self.w, QtCore.QPoint(0, 0)).y()
        log_y = self.w.log_text.mapTo(self.w, QtCore.QPoint(0, 0)).y()
        self.assertLess(row_y, log_y)

    def test_start_and_history_buttons_are_44_high(self):
        """Tk 的 btn_h = 44；全局 QSS 的 min-height:30 不能把它压回去。"""
        pump(20)
        self.assertEqual(self.w.start_btn.height(), 44)
        self.assertEqual(self.w.start_btn.minimumHeight(), 44)
        self.assertEqual(self.w.history_btn.height(), 44)
        self.assertEqual(self.w.history_btn.y(), self.w.start_btn.y())

    def test_history_button_scales_with_the_action_row(self):
        from unittest.mock import patch
        from ui.qt_main import grad_button

        btn = self.w.history_btn
        for label in ("📋 查看历史", "📋 History"):
            for dpr in (1., 1.25, 1.5, 2.):
                with self.subTest(label=label, dpr=dpr), patch.object(grad_button, "_dpr", return_value=dpr):
                    btn.setText(label)
                    btn.grab()
                    self.assertEqual(btn.sizeHint(), btn.size())
                    self.assertEqual(btn.height(), self.w.start_btn.height())
                    # 同一逻辑尺寸下，图标和左右留白在各档缩放都应保持比例。
                    icon = btn._cached_icon[1]
                    self.assertAlmostEqual(icon.center().y(), btn.height() / 2)
                    if dpr == 1.:
                        reference = btn.size(), icon
                    else:
                        self.assertEqual((btn.size(), icon), reference)

    def test_button_font_tiers_match_tk(self):
        """主按钮 14pt（≈19px）、辅助按钮 11pt 粗体。"""
        self.assertEqual(self.w.start_btn.font().pixelSize(), 19)
        self.assertTrue(self.w.start_btn.font().bold())
        self.assertAlmostEqual(self.w.history_btn.font().pointSizeF(), 11.0, places=1)
        self.assertTrue(self.w.history_btn.font().bold())

    def test_blurring_a_list_keeps_the_scroll_position(self):
        """点别处（清单失焦）不能把已经滚走的清单拉回光标处。

        setTextCursor 会让 QTextEdit 把光标滚回可见区——光标在末尾、用户滚到顶部时，
        这就是「点一下别处，清单自己乱滚」。
        """
        ed = self.w.mod_text
        ed.setPlainText("\n".join("mod-%03d.jar" % i for i in range(300)))
        pump(40)
        cur = ed.textCursor()
        cur.movePosition(QtGui.QTextCursor.End)
        ed.setTextCursor(cur)
        pump(40)
        bar = ed.verticalScrollBar()
        bar.setValue(0)
        pump(20)
        self.assertEqual(bar.value(), 0)
        self.w._blur_list_texts()
        pump(60)
        self.assertEqual(bar.value(), 0)

    def test_blurring_a_list_must_not_make_its_progress_bar_jump(self):
        """点空白处那一瞬,清单下的进度条不能先塌再涨回来（用户报的「抖一下」）。

        `_blur_list_texts` 里 setTextCursor 会触发 ensureCursorVisible:滚动条先跳到
        光标所在的 4、再被写回 899。ListProgress 的 valueChanged 是直连的,而
        set_fraction 对「往回退」是**瞬时吸附** —— 于是填充段一帧塌成 5px,
        再花约 280ms 缓动涨回。修法是整段挡住滚动条信号,进度条收不到这次往返。
        """
        from ui.qt_main.list_progress import ListProgress
        ed = self.w.mod_text
        ed.setPlainText("\n".join("mod-%03d.jar" % i for i in range(300)))
        pump(40)
        bar = ed.verticalScrollBar()
        bar.setValue(bar.maximum() // 2)          # 滚到中段,比例约 0.5
        pump(200)                                 # 等高光流完、进度条停表
        progs = [p for p in self.w.findChildren(ListProgress) if p._content is ed]
        self.assertEqual(len(progs), 1, "清单下面应当只有一条进度条")
        prog = progs[0]
        before, frac = prog.shown_fraction(), prog.fraction()
        filled = prog.fill_width()
        self.assertGreater(before, 0.3, "前提:清单已滚到中段")

        self.w._blur_list_texts()                 # 同一次事件分发内就检查
        self.assertAlmostEqual(prog.fraction(), frac, places=4)
        # 只判「不塌」:缓动本来就会继续朝目标走,填充段可以变宽,绝不能变窄。
        # 容差按填充宽度给 2%：绝对 1px 太紧，内容多一个字/折行差一行、缓动差一拍
        # 就会假失败；这里要挡的是「闪到 0 再涨回来」，2% 足够。
        容差 = max(2.0, filled * 0.02)
        self.assertGreaterEqual(prog.fill_width(), filled - 容差)
        worst = prog.fill_width()
        for _ in range(24):                       # 再盯 120ms,不能中途塌下去
            pump(5)
            worst = min(worst, prog.fill_width())
        self.assertGreaterEqual(worst, filled - 容差, "进度条在失焦时塌过")
        self.assertAlmostEqual(prog.fraction(), frac, places=4)
        self.assertEqual(bar.value(), bar.maximum() // 2)

    def test_undo_must_not_make_the_progress_bar_jump(self):
        """撤销/重做走的是同一条坑:setPlainText 归 0、setTextCursor 跳光标,两次都会发滚动信号。

        整段要挡住信号,最后只按最终值同步一次 —— 否则撤销一下进度条先闪到 0 再涨回来。
        """
        from ui.qt_main.list_progress import ListProgress
        ed = self.w.mod_text
        ed.setPlainText("\n".join("mod-%03d.jar" % i for i in range(300)))
        pump(40)
        bar = ed.verticalScrollBar()
        bar.setValue(bar.maximum() // 2)
        pump(200)
        prog = [p for p in self.w.findChildren(ListProgress) if p._content is ed][0]
        filled = prog.fill_width()
        self.assertGreater(filled, 100.0)

        ed._restore(ed.toPlainText().replace("mod-299", "mod-299-x"))
        # 同上：换内容后总高可能微变，比例该跟着微调；只挡「塌下去」。
        self.assertGreaterEqual(prog.fill_width(), filled - max(2.0, filled * 0.02),
                                "撤销时进度条塌过")
        self.assertAlmostEqual(prog.fraction(), bar.value() / max(1, bar.maximum()), places=3)


class ColorParityTests(unittest.TestCase):
    def test_light_flip_faces_use_the_tk_colors(self):
        from ui.qt_main import flip_button as fb
        self.assertEqual(fb.FACE_IDLE_L["face_top"], "#2fb36a")
        self.assertEqual(fb.FACE_IDLE_L["face_bot"], "#1f8f52")
        self.assertEqual(fb.FACE_SEARCH_L["face_top"], "#e5534b")
        self.assertEqual(fb.FACE_DRY_L["face_top"], "#f6c046")
        self.assertEqual(fb.FACE_IDLE_L["title"], "#ffffff")

    def test_progress_chunk_is_the_selection_blue_not_accent_fg(self):
        from ui.qt_main import look
        for theme in (LIGHT_THEME, DARK_THEME):
            qss = look.build_qss(theme)
            chunk = qss.split("QProgressBar::chunk", 1)[1]
            chunk = chunk.split("}", 1)[0]
            self.assertIn(theme["card_sel_bar"].lower(), chunk.lower())
            self.assertNotIn("accent_fg", chunk)

    def test_semantic_button_hover_mixes_toward_white_28_percent(self):
        """Tk 的悬停是向白混 28.3%，不是每通道 +40（+40 会让蓝更艳、红更橙）。"""
        from ui.qt_main import look
        self.assertEqual(look.mix_white("#1e88e5"), "#5eaaec")      # 放大查看/检查存在
        self.assertEqual(look.mix_white("#43a047"), "#78bb7b")      # 添加模组/扫描差异
        self.assertEqual(look.mix_white("#e53935"), "#ec716e")      # 清空清单

    def test_semantic_button_does_not_darken_when_pressed(self):
        """Tk 按下只下沉、不变暗；QSS 的 pressed 必须与 hover 同色。"""
        from ui.qt_main import look
        qss = look.build_qss(LIGHT_THEME)
        for kind in ("neutral", "add", "danger"):
            hover = qss.split('QPushButton[tone="%s"]:hover{background:' % kind, 1)[1].split("}", 1)[0]
            pressed = qss.split('QPushButton[tone="%s"]:pressed{background:' % kind, 1)[1].split("}", 1)[0]
            self.assertEqual(pressed, hover, kind)

    def test_semantic_button_padding_matches_tk(self):
        """Tk 的 _BTN_TEXT_PAD=18 是左右合计（各 9），不是每侧 18。"""
        from ui.qt_main import look
        qss = look.build_qss(LIGHT_THEME)
        rule = qss.split('QPushButton[tone="neutral"]{', 1)[1].split("}", 1)[0]
        self.assertIn("padding:0 9px", rule)
        self.assertNotIn("0 18px", rule)


class LogColorTests(_Win):
    def last_block_format(self, editor):
        blk = editor.document().lastBlock().previous()      # 最后一行（末尾有空行）
        cur = QtGui.QTextCursor(blk)
        cur.movePosition(QtGui.QTextCursor.EndOfBlock)
        return cur.charFormat()

    def test_info_phase_line_uses_the_phase_color_and_bold(self):
        from ui import log_kinds
        info = self.w.log("【复制阶段】开始复制文件", "INFO")
        blk = self.w.log_text.document().lastBlock().previous()
        cur = QtGui.QTextCursor(blk)
        cur.movePosition(QtGui.QTextCursor.EndOfBlock)
        fmt = cur.charFormat()
        want = QtGui.QColor(log_kinds.kind_color(self.w.theme, "phase")).name().lower()
        self.assertEqual(fmt.foreground().color().name().lower(), want)
        self.assertEqual(fmt.fontWeight(), QtGui.QFont.Bold)
        self.assertGreaterEqual(self.w.log_text.document().blockCount(), 2)

    def test_plain_info_stays_grey(self):
        self.w.log("一行认不出子类的普通信息", "INFO")
        blk = self.w.log_text.document().lastBlock().previous()
        cur = QtGui.QTextCursor(blk)
        cur.movePosition(QtGui.QTextCursor.EndOfBlock)
        fmt = cur.charFormat()
        self.assertNotEqual(fmt.fontWeight(), QtGui.QFont.Bold)
        self.assertEqual(fmt.foreground().color().name().lower(),
                         QtGui.QColor(self.w.theme["log_info_fg"]).name().lower())

    def test_error_line_gets_the_danger_background(self):
        self.w.log("❌ 出错了", "ERROR")
        blk = self.w.log_text.document().lastBlock().previous()
        cur = QtGui.QTextCursor(blk)
        cur.movePosition(QtGui.QTextCursor.EndOfBlock)
        fmt = cur.charFormat()
        self.assertEqual(fmt.background().color().name().lower(),
                         QtGui.QColor(self.w.theme["danger_bg"]).name().lower())


class GradientButtonHeightTests(_Win):
    def test_qss_does_not_stretch_self_drawn_buttons(self):
        """全局 QSS 不能覆盖自绘高度。底栏保留小图钉，设置页快捷链接使用 40 逻辑像素。"""
        from ui.qt_main.grad_button import GradientButton
        pump(40)
        self.assertEqual(self.w.bottom_bar.pin_btn.height(), 20)
        self.assertEqual(self.w.start_btn.height(), 44)
        self.w._open_settings()
        pump(80)
        d = self.w._settings_dlg
        for btn in d.link_buttons.values():
            self.assertIsInstance(btn, GradientButton)
            self.assertEqual(btn.height(), 40, btn.text())
            self.assertGreaterEqual(btn.height(), btn.fontMetrics().height() + 12)
        d.close()


class SwitchPaintTests(unittest.TestCase):
    """开关是纯色填充、没有描边（同 Tk）。只设画刷不设画笔会让 QPainter 用默认画笔
    描一圈边：深色主题下看着像白框，边缘也毛糙。"""

    def render(self, on):
        from ui.qt_main.switch_row import SwitchRow
        host = QtWidgets.QWidget()
        host.setStyleSheet("background:#2e2e2e;")
        lay = QtWidgets.QHBoxLayout(host)
        lay.setContentsMargins(0, 0, 0, 0)
        sw = SwitchRow(DARK_THEME, "模拟运行", compact=True, accent="switch_on")
        sw.setChecked(on)
        lay.addWidget(sw)
        host.resize(sw.width() + 20, sw.height() + 10)
        host.show()
        self.addCleanup(host.deleteLater)
        pump(60)
        return sw.grab().toImage().convertToFormat(QtGui.QImage.Format_ARGB32)

    def assert_no_outline(self, img, x, track):
        """轨道边缘只能出现「底色 ↔ 轨道色」之间的过渡色；任何偏离都说明有描边。"""
        bg = QtGui.QColor(img.pixel(0, 0))
        tr = QtGui.QColor(track)
        for y in range(img.height()):
            c = QtGui.QColor(img.pixel(x, y))
            for ch, (lo, hi) in enumerate((
                    (min(bg.red(), tr.red()), max(bg.red(), tr.red())),
                    (min(bg.green(), tr.green()), max(bg.green(), tr.green())),
                    (min(bg.blue(), tr.blue()), max(bg.blue(), tr.blue())))):
                v = (c.red(), c.green(), c.blue())[ch]
                self.assertTrue(lo - 6 <= v <= hi + 6,
                                "x=%d y=%d %s 不在底色与轨道色之间（有描边？）" % (x, y, c.name()))

    def test_track_has_no_pen_outline(self):
        img = self.render(True)
        self.assert_no_outline(img, 5, DARK_THEME["switch_on"])

    def test_left_edge_is_not_flush(self):
        """紧凑开关的轨道左边贴着控件边界，直接画会被裁成平口；
        绘制时偏半像素后，最左一列是「底色→轨道色」之间的过渡，而不是整块轨道色。"""
        img = self.render(False)
        cy = img.height() // 2
        left = QtGui.QColor(img.pixel(0, cy))
        track = QtGui.QColor(DARK_THEME["muted_fg"])
        bg = QtGui.QColor(img.pixel(0, 0))
        self.assertLess(left.lightness(), track.lightness())      # 不是满色，已做抗锯齿
        self.assertGreater(left.lightness(), bg.lightness())      # 也不是纯底色（没被裁掉）


class SegmentedBandTests(_Win):
    """「覆盖 / 跳过」这一条：轨道是一个胶囊，高亮块是**内缩 2px 的独立药丸**——
    外侧贴着轨道弧线，内侧也收成半圆（同 Tk SegmentedControl：块高 = 高-4、
    圆角 = 块高/2、左右各缩 2）。用户反馈过三轮，最终口径是「两端都要弧线」。"""

    def render(self, value):
        seg = self.w._conflict_seg
        seg.setValue(value)
        pump(260)
        img = seg.grab().toImage()
        return seg, img

    def test_highlight_is_inset_on_both_ends(self):
        seg, img = self.render("overwrite")
        cy = img.height() // 2
        mid = img.width() // 2
        accent = seg._accent().name().lower()
        base = QtGui.QColor(self.w.theme["entry_bg"]).name().lower()
        px = lambda x: QtGui.QColor(img.pixel(x, cy)).name().lower()
        # 外侧：最外一列是轨道描边，往内 4px 已是选中色
        self.assertNotEqual(px(0), accent)
        self.assertEqual(px(4), accent)
        # 内侧：没铺到中线，中线前 2px 已经回到轨道底色（说明内端也内缩并收圆）
        self.assertEqual(px(mid - 6), accent)
        self.assertEqual(px(mid), base)

    def test_switching_to_the_right_half_keeps_the_same_geometry(self):
        seg, img = self.render("skip")
        cy = img.height() // 2
        mid = img.width() // 2
        w = img.width()
        accent = seg._accent().name().lower()
        base = QtGui.QColor(self.w.theme["entry_bg"]).name().lower()
        px = lambda x: QtGui.QColor(img.pixel(x, cy)).name().lower()
        self.assertEqual(px(mid - 1), base)
        self.assertEqual(px(mid + 6), accent)
        self.assertNotEqual(px(w - 1), accent)      # 右端也是弧线，不是方角
        self.assertEqual(px(w - 5), accent)

    def test_both_ends_are_visibly_rounded(self):
        """在靠近顶部的一行里，高亮块的水平范围要比中线处窄 —— 圆角的直接证据。"""
        seg, img = self.render("overwrite")
        accent = seg._accent().name().lower()
        def span(y):
            xs = [x for x in range(img.width())
                  if QtGui.QColor(img.pixel(x, y)).name().lower() == accent]
            return (xs[0], xs[-1]) if xs else None
        mid_span = span(img.height() // 2)
        top_span = span(4)
        self.assertIsNotNone(top_span)
        self.assertGreater(top_span[0], mid_span[0] + 2)      # 顶部左边明显内收
        self.assertLess(top_span[1], mid_span[1] - 2)         # 顶部右边也内收（内端是弧）


class MenuThemeTests(_Win):
    def test_preset_menu_follows_the_current_theme(self):
        """「＋ 常用目录」卡片必须显式跟主题：底色、描边、圆角都按当前 theme 来
        （QMenu 吃系统样式，切到浅色后就是一个白底方框，和这套圆角控件完全不搭）。"""
        self.w._open_extra_preset_menu()
        pump(30)
        menu = self.w._preset_menu
        light_card = menu.card.name().lower()
        self.assertEqual(light_card, str(self.w.theme["entry_bg"]).lower())
        self.assertTrue(menu.testAttribute(QtCore.Qt.WA_TranslucentBackground))
        # 圆角是真画出来的：四角不是卡片底色（画的是圆角路径，不是填满的方框）
        img = menu.grab().toImage()
        self.assertFalse(img.isNull())
        corner = QtGui.QColor(img.pixel(1, 1)).name().lower()
        self.assertNotEqual(corner, light_card)
        # 卡片底色占绝大多数：不要取正中心那一个点——它落在说明文字列上，
        # 换字体/语言/缩放后可能正好压在字形上，断言会随环境漂。
        total = img.width() * img.height()
        hits = 0
        for y in range(0, img.height(), 7):
            for x in range(0, img.width(), 7):
                if QtGui.QColor(img.pixel(x, y)).name().lower() == light_card:
                    hits += 1
        self.assertGreater(hits / float(max(1, (img.width() // 7) * (img.height() // 7))),
                           0.3, "卡片底色应占主体")
        menu.close()

        self.w._toggle_theme()
        pump(200)
        # 产品在关闭后 0.35s 内拒绝重开（window 侧 just_closed(0.35)，重开拿到的是旧菜单）。
        # 以前 pump(200) 在窗口泄漏时实际跑了 350ms+ 才碰巧过关，这里显式等它放行。
        deadline = time.perf_counter() + 1.5
        while menu.just_closed() and time.perf_counter() < deadline:
            pump(20)
        self.assertFalse(menu.just_closed(), "「＋ 常用目录」关闭后仍未放行重开")
        self.w._open_extra_preset_menu()
        pump(30)
        menu2 = self.w._preset_menu
        self.assertEqual(menu2.card.name().lower(), str(self.w.theme["entry_bg"]).lower())
        self.assertNotEqual(menu2.card.name().lower(), light_card)      # 两套主题确实不同
        menu2.close()


class ThemeRevealTests(_Win):
    def test_reveal_composites_live_frames_inside_and_outside_circle(self):
        from ui.qt_main import backdrop
        from ui.qt_main.window import _LiveThemeCover

        bg = backdrop.install(self.w, "")
        self.addCleanup(backdrop.uninstall, self.w)
        bg._video_active = True
        bg._video_img = QtGui.QImage(64, 36, QtGui.QImage.Format_RGB32)
        bg._video_img.fill(QtCore.Qt.red)
        old_red = bg.grab().toImage().pixelColor(3, 3)
        self.w._toggle_theme()
        cover = self.w.findChild(_LiveThemeCover)
        self.assertIsNotNone(cover)
        self.assertTrue(self.w._app_filter_on)
        self.assertFalse(bg._capturing_foreground)
        # 圆心放在左上边距，右上边距仍是旧主题，两边都应显示后续帧。
        cover._reveal.update(cx=4, cy=4, r=30)
        red = cover.grab().toImage()
        new_red = bg.grab().toImage().pixelColor(3, 3)
        self.assertNotEqual(old_red, new_red)
        self.assertEqual(red.pixelColor(3, 3), new_red)
        self.assertEqual(red.pixelColor(red.width() - 4, 3), old_red)
        bg._video_img.fill(QtCore.Qt.blue)
        blue = cover.grab().toImage()
        for x in (3, red.width() - 4):
            self.assertGreater(red.pixelColor(x, 3).red(), 210)
            self.assertGreater(blue.pixelColor(x, 3).blue(), 210)
            self.assertEqual(red.pixelColor(x, 3).green(), blue.pixelColor(x, 3).green())
        # 在揭示还未结束时从设置页修改主题色，旧前景不能继续覆盖新配色。
        self.w._apply_settings({"theme_accent": "#8056de"}, silent=True)
        self.assertFalse(any(c.isVisible() for c in self.w.findChildren(_LiveThemeCover)))
        self.assertTrue(bg.is_video())
        self.assertEqual(bg._video_img.pixelColor(0, 0), QtGui.QColor(QtCore.Qt.blue))

    def test_reveal_is_a_noop_without_a_snapshot(self):
        self.w._play_theme_reveal(None)                 # 不抛

    def test_reveal_is_skipped_when_effects_are_off(self):
        from utils import fx
        shot = self.w.grab()
        old = fx.anim_scale()
        try:
            fx.set_level("off")
            before = [c for c in self.w.findChildren(QtWidgets.QWidget)]
            self.w._play_theme_reveal(shot)
            pump(20)
            self.assertEqual(len([c for c in self.w.findChildren(QtWidgets.QWidget)]), len(before))
        finally:
            fx.set_level(old)
            APP.processEvents()

    def test_reveal_overlay_cleans_up_and_never_masks_the_window(self):
        def _overlays():
            return [c for c in self.w.findChildren(QtWidgets.QWidget)
                    if c.parent() is self.w and c is not self.w.centralWidget()
                    and type(c).__name__ == "QWidget"]

        shot = self.w.grab()
        self.w._play_theme_reveal(shot)
        pump(30)
        self.assertEqual(len(_overlays()), 1)                 # 动画期间有浮层
        self.assertTrue(self.w.mask().isEmpty())              # 但绝不能给窗口上遮罩
        # 揭示 600ms 走完后浮层才 deleteLater；轮询到它真的没了（不再盲等 900ms）
        deadline = time.perf_counter() + 1.5
        while _overlays() and time.perf_counter() < deadline:
            pump(20)
        self.assertEqual(_overlays(), [])                     # 浮层被删掉，不残留

    def test_partial_repaint_matches_a_full_repaint(self):
        """揭示浮层的任何一次局部重绘，结果都必须与整帧重绘完全一致。

        之前为了省帧，按「条带拼出的圆环」增量重绘：条带覆盖不到的窄缝就永远
        停在旧主题上，用户看到的是满屏横条。这条测试锁住「局部 == 整帧」。
        """
        shot = self.w.grab()
        self.w._play_theme_reveal(shot)
        pump(40)
        overlay = next(c for c in self.w.findChildren(QtWidgets.QWidget)
                       if getattr(c, "_reveal", None) is not None)
        # 停掉动画，固定在一个中间半径再比较（否则两次 grab 之间半径还在变）
        for a in overlay.findChildren(QtCore.QAbstractAnimation):
            try:
                a.stop()
            except Exception:
                pass
        st = overlay._reveal
        st["r"] = 140.0
        overlay.update()                       # 整帧重画
        pump(60)
        full = overlay.grab().toImage()
        # 只给一小块区域（跨在圆边缘上）发重绘，其余像素保留
        rect = QtCore.QRect(max(0, int(st["cx"]) - 30), max(0, int(st["cy"]) - 30), 60, 60)
        overlay.update(rect)
        pump(60)
        part = overlay.grab().toImage()
        for y in range(rect.top(), rect.bottom(), 3):
            for x in range(rect.left(), rect.right(), 3):
                self.assertEqual(part.pixel(x, y), full.pixel(x, y),
                                 "局部重绘与整帧重绘在 (%d,%d) 不一致（残影）" % (x, y))
        overlay.hide()
        overlay.deleteLater()

    def test_reveal_does_not_zoom_the_old_picture_at_fractional_dpr(self):
        """缩放 ≠ 100% 时，圆外的旧画面必须逐像素保持原位（不能被放大）。

        drawImage/drawPixmap 的**源矩形**按位图自身的设备像素解释、不认 DPR；
        目标矩形和画笔坐标才是逻辑像素。以前把逻辑 rect 同时当源矩形，只会取到
        整图左上的 1/DPR 再拉满浮层 —— 切主题的一瞬间"布局突然放大"。连点时
        `_toggle_theme` 开头的 `self.grab()` 会把上一次还没撤掉的浮层一起截进去
        （按代码推断，这是"越点越大"的叠加来源；本测试只锁住单次揭示不放大）。

        离屏平台的 DPR 恒为 1，所以这里自造一张带 DPR 的截图：按**逻辑**坐标画
        16px 方格、每格一个独有颜色，再冻结在小半径，检查圆外的格子颜色没挪位。
        """
        from ui.qt_frame_anim import FrameAnim

        def cell_color(ix, iy):
            return QtGui.QColor.fromHsv((ix * 37 + iy * 91) % 360, 200, 220)

        cell = 16
        for dpr in (1.25, 1.5, 2.0):
            with self.subTest(dpr=dpr):
                shot = QtGui.QPixmap(int(round(self.w.width() * dpr)),
                                     int(round(self.w.height() * dpr)))
                shot.setDevicePixelRatio(dpr)
                p = QtGui.QPainter(shot)
                for iy in range(self.w.height() // cell + 1):
                    for ix in range(self.w.width() // cell + 1):
                        p.fillRect(ix * cell, iy * cell, cell, cell, cell_color(ix, iy))
                p.end()

                # 圆心放在左上角，右下大片区域在圆外，一定是"旧画面"
                QtGui.QCursor.setPos(self.w.mapToGlobal(QtCore.QPoint(10, 10)))
                self.w._play_theme_reveal(shot)
                pump(30)
                overlay = next(c for c in self.w.findChildren(QtWidgets.QWidget)
                               if getattr(c, "_reveal", None) is not None and c.isVisible())
                for a in overlay.findChildren(FrameAnim):
                    a.stop()                       # 冻结在一个确定的半径
                overlay._reveal["r"] = 30.0
                overlay.update()
                pump(60)
                img = overlay.grab().toImage()

                bad = total = 0
                for iy in range(self.w.height() // cell):
                    for ix in range(self.w.width() // cell):
                        cx, cy = ix * cell + cell // 2, iy * cell + cell // 2
                        if cx < 120 or cy < 120:   # 离开圆心和羽化带
                            continue
                        total += 1
                        want = cell_color(ix, iy).rgb() & 0xFFFFFF
                        if (img.pixel(int(cx * img.devicePixelRatio()),
                                      int(cy * img.devicePixelRatio())) & 0xFFFFFF) != want:
                            bad += 1
                self.assertGreater(total, 100)
                self.assertEqual(bad, 0, "dpr=%s：圆外 %d/%d 个方格被挪位（画面被放大了）"
                                 % (dpr, bad, total))
                overlay.hide()
                overlay.deleteLater()
                pump(30)

    def test_switching_theme_keeps_the_quit_on_last_window_closed_policy(self):
        """主界面切换主题必须保持启动时选择的退出策略。"""
        app = QtWidgets.QApplication.instance()
        before = app.quitOnLastWindowClosed()
        try:
            app.setQuitOnLastWindowClosed(True)
            self.w._toggle_theme()
            pump(200)
            self.assertTrue(app.quitOnLastWindowClosed())
            self.w._toggle_theme()
            pump(200)
            self.assertTrue(app.quitOnLastWindowClosed())
        finally:
            app.setQuitOnLastWindowClosed(before)


class ThemeSyncTests(_Win):
    def setUp(self):
        from unittest.mock import patch
        self.probe = self.enterContext(patch.object(self.W, "_probe_network"))
        super().setUp()

    def test_open_big_view_does_not_reinitialize_the_application(self):
        from ui.qt_main import fonts
        w = self.w
        self.addCleanup(APP.setQuitOnLastWindowClosed, APP.quitOnLastWindowClosed())
        self.addCleanup(APP.setFont, APP.font())
        self.addCleanup(APP.setDoubleClickInterval, APP.doubleClickInterval())
        fonts.install(APP)
        before = APP.font()
        APP.setDoubleClickInterval(411)
        w.mod_text.setPlainText("one.jar\ntwo.jar")
        w._open_big_view("mod")
        view = w._big_views["mod"]
        try:
            view.table.selectRow(1)
            for quit_on_close, theme in ((True, DARK_THEME), (False, LIGHT_THEME)):
                APP.setQuitOnLastWindowClosed(quit_on_close)
                w._switch_theme(theme)
                self.assertEqual(APP.quitOnLastWindowClosed(), quit_on_close)
                self.assertEqual(APP.font().styleStrategy(), before.styleStrategy())
                self.assertEqual(APP.font().hintingPreference(), before.hintingPreference())
                self.assertEqual(APP.doubleClickInterval(), 411)
                self.assertEqual(APP.palette().window().color(), QtGui.QColor(theme["bg"]))
                self.assertEqual(view.theme["bg"], theme["bg"])
                self.assertEqual(view.table.currentIndex().row(), 1)
        finally:
            view.close()

    def test_log_roles_survive_switch_and_live_append(self):
        w = self.w
        w._clear_log()
        w._switch_theme(DARK_THEME)
        w.log("【复制阶段】demo", "INFO")
        w.log("first\nsecond", "SUCCESS")
        w.log("missing.jar", "ERROR")
        w._open_big_log_view()
        w.log("new-error", "ERROR")
        for theme in (LIGHT_THEME, DARK_THEME):
            w._switch_theme(theme)
            for box in (w.log_text, w._log_big_text):
                doc = box.document()
                for text, key in (("demo", "log_phase_fg"), ("first", "log_success_fg"),
                                  ("second", "log_success_fg"), ("missing.jar", "log_error_fg"),
                                  ("new-error", "log_error_fg")):
                    fmt = doc.find(text).charFormat()
                    self.assertEqual(fmt.foreground().color(), QtGui.QColor(theme[key]))
                    if key == "log_error_fg":
                        self.assertEqual(fmt.background().color(), QtGui.QColor(theme["danger_bg"]))
                self.assertEqual(doc.find("demo").charFormat().fontWeight(), QtGui.QFont.Bold)
            self.assertEqual(w.log_text.document().find("missing.jar").block().userState(), 3)
            self.assertIn(theme["muted_fg"], w._log_big_count.styleSheet())
        w._log_big_view.close()

    def test_switch_preserves_log_selection_and_scroll(self):
        w = self.w
        w._switch_theme(DARK_THEME)
        w.log("\n".join("line-%03d" % n for n in range(180)), "INFO")
        box = w.log_text
        box.setTextCursor(box.document().find("line-060"))
        pump(40)
        before = box.verticalScrollBar().value()
        self.assertGreater(before, 0)
        w._toggle_theme()
        pump(40)
        self.assertEqual(box.textCursor().selectedText(), "line-060")
        self.assertEqual(box.verticalScrollBar().value(), before)

    def test_marks_and_status_repaint_without_rescanning(self):
        from unittest.mock import patch
        w = self.w
        w._switch_theme(DARK_THEME)
        w._on_net_result('{"test":42}')
        w._world_color_key = "warn_fg"
        for box in (w.mod_text, w.config_text, w.extra_text):
            box.setPlainText("exists\nmissing\nduplicate")
            w._set_check_marks(box, enumerate(("ok", "missing", "dup")))
        with patch.object(w, "_update_world_status") as scan:
            self.probe.reset_mock()
            w._switch_theme(LIGHT_THEME)
            scan.assert_not_called()
            self.probe.assert_not_called()
        self.assertIn(LIGHT_THEME["ok_fg"], w.bottom_bar.net_dot.styleSheet())
        self.assertIn(LIGHT_THEME["warn_fg"], w.world_status.styleSheet())
        for box in (w.mod_text, w.config_text, w.extra_text):
            marks = box.extraSelections()
            self.assertEqual([m.format.foreground().color().name() for m in marks],
                             [LIGHT_THEME[k] for k in ("ok_fg", "fail_fg", "warn_fg")])
            self.assertEqual(marks[1].format.background().color().alpha(), 40)
            box.setPlainText("changed")
            self.assertFalse(box.extraSelections())

    def test_pack_warning_keeps_dialog_and_widgets(self):
        from ui.qt_main.pack_warning import palette
        bar = self.w.pack_warning_bar
        bar.open_dialog()
        dialog, link = bar._dialog, bar._copy_label
        for theme in (DARK_THEME, LIGHT_THEME):
            self.w._switch_theme(theme)
            self.assertIs(bar._dialog, dialog)
            self.assertTrue(dialog.isVisible())
            self.assertIs(bar._copy_label, link)
            self.assertIn(palette(theme is DARK_THEME)["main"], link.styleSheet())
        dialog.close()

    def test_animation_failure_and_resize_release_the_overlay(self):
        from unittest.mock import patch
        from ui.qt_frame_anim import FrameAnim
        from utils import anim, fx
        w = self.w
        shot = w.grab()
        held = anim._hr_holders
        with patch.object(fx, "anim_scale", return_value=1.0):
            with patch.object(FrameAnim, "start", side_effect=RuntimeError("test")) as start:
                self.assertFalse(w._play_theme_reveal(shot))
                start.assert_called_once()
            self.assertEqual(anim._hr_holders, held)
            self.assertFalse(any(c.isVisible() for c in w.children() if hasattr(c, "_reveal")))
            self.assertTrue(w._play_theme_reveal(shot))
            w.resize(w.width() + 10, w.height())
            self.assertFalse(any(c.isVisible() for c in w.children() if hasattr(c, "_reveal")))
            self.assertEqual(anim._hr_holders, held)

    def test_failed_save_warns_in_both_paths_and_cancels_success(self):
        from unittest.mock import patch
        w = self.w
        with patch("ui.qt_main.window.save_raw_config", return_value=False), \
                patch.object(w, "toast") as toast:
            w._log_saved_soon()
            w._toggle_theme()
            self.assertFalse(w._log_saved_timer.isActive())
            self.assertEqual(toast.call_args.args[1], "error")
            toast.reset_mock()
            w._apply_settings({"theme": "light"}, silent=False)
            self.assertEqual(toast.call_args.args[1], "error")
            self.assertFalse(w._log_saved_timer.isActive())


if __name__ == "__main__":
    unittest.main()
