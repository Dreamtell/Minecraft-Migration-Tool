# -*- coding: utf-8 -*-
"""自绘圆角输入框的像素级回归：描边厚度 / 圆角半径要对标 Tk 的物理像素规格。

Tk 的 RoundedEntry（utils/helpers.py）画在 canvas 上，坐标就是物理像素：
    失焦描边 1 物理像素，聚焦描边 2 物理像素，圆角半径 12，左右内边距 9。
QSS 的 px 是逻辑像素且会取整，125% / 150% 下四边厚度会不一致 —— 这里锁住
「无论缩放到多少，四条边都是同样的整设备像素」。

离屏平台的 DPR 由 QT_SCALE_FACTOR 决定，所以本文件默认按 1.5 跑（分数缩放最容易暴露）；
也可以用 QT_SCALE_FACTOR=1.25 手动跑。
"""
import os
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_SCALE_FACTOR", "1.5")
_tmp = tempfile.TemporaryDirectory(prefix="mctool-rounded-edit-")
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
from utils.theme import LIGHT_THEME  # noqa: E402

_cfg.CONFIG_FILE = CFG
APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def pump(ms):
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        APP.processEvents()
        time.sleep(0.002)


def _coverage(px, fg, bg):
    """从混合色反推覆盖率：0=纯背景，1=纯描边色。"""
    parts = []
    for p, f, w in zip(px[:3], fg, bg):
        if f != w:
            parts.append((w - p) / float(w - f))
    return max(0.0, min(1.0, sum(parts) / max(1, len(parts))))


class RoundedEditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ui.qt_main.rounded_edit import RoundedLineEdit
        cls.R = RoundedLineEdit

    def setUp(self):
        from ui.qt_main import look
        self.host = QtWidgets.QWidget()
        self.host.setObjectName("probeHost")
        # 用真实的主窗口 QSS（含 [roundedEdit="true"] 那条），只额外给母容器上底色。
        # 注意不能直接 host.setStyleSheet("background: ...")：Qt 的样式表会向下继承到
        # 子控件，那样输入框的背景会被母容器盖掉，测的就不是它自己画的东西了。
        self.host.setStyleSheet(
            look.build_qss(LIGHT_THEME)
            + "QWidget#probeHost { background: %s; }" % LIGHT_THEME["bg"])
        lay = QtWidgets.QVBoxLayout(self.host)
        lay.setContentsMargins(10, 10, 10, 10)
        self.edit = self.R("C:\\Users\\chenping\\Downloads\\D\\.minecraft",
                           theme=LIGHT_THEME, parent=self.host)
        lay.addWidget(self.edit)
        self.host.show()
        self.edit.setFocus()
        pump(60)

    def tearDown(self):
        self.host.hide()
        self.host.deleteLater()
        pump(20)

    def _img(self):
        pump(60)
        return self.edit.grab().toImage().convertToFormat(QtGui.QImage.Format_ARGB32)

    def _edges(self, img, border_hex, bg_hex):
        fg = QtGui.QColor(border_hex).getRgb()[:3]
        bg = QtGui.QColor(bg_hex).getRgb()[:3]
        W, H = img.width(), img.height()
        midy, midx = H // 2, W // 2

        def total(pxs):
            return sum(_coverage(QtGui.QColor(img.pixel(x, y)).getRgb(), fg, bg)
                       for x, y in pxs[:4])
        return {
            "left": total([(x, midy) for x in range(4)]),
            "right": total([(W - 1 - x, midy) for x in range(4)]),
            "top": total([(midx, y) for y in range(4)]),
            "bottom": total([(midx, H - 1 - y) for y in range(4)]),
        }

    def test_focused_border_is_two_physical_pixels_on_every_edge(self):
        dpr = self.edit.devicePixelRatioF()
        self.assertGreater(dpr, 0.0)
        img = self._img()
        want = self.R.BORDER_FOCUS          # 2 物理像素，与缩放无关
        edges = self._edges(img, "#4a90d9", LIGHT_THEME["entry_bg"])
        for side, got in edges.items():
            self.assertAlmostEqual(got, want, delta=0.10,
                                   msg="dpr=%.2f 聚焦时 %s 边应正好 %d 个设备像素，实测 %.2f"
                                       % (dpr, side, want, got))

    def test_unfocused_border_is_one_physical_pixel_on_every_edge(self):
        self.edit.clearFocus()
        pump(80)
        img = self._img()
        want = self.R.BORDER               # 1 物理像素
        edges = self._edges(img, "#c8c8c8", LIGHT_THEME["entry_bg"])
        for side, got in edges.items():
            self.assertAlmostEqual(got, want, delta=0.10,
                                   msg="失焦时 %s 边应正好 %d 个设备像素，实测 %.2f"
                                       % (side, want, got))

    def test_all_four_edges_have_the_same_thickness(self):
        """用户报的核心症状：上下/左右厚度不一致。"""
        img = self._img()
        edges = self._edges(img, "#4a90d9", LIGHT_THEME["entry_bg"])
        spread = max(edges.values()) - min(edges.values())
        self.assertLess(spread, 0.10,
                        "四边厚度不一致：%s（差 %.2f 设备像素）" % (edges, spread))

    def test_corner_radius_matches_tk_physical_pixels(self):
        """圆角 12 是**物理**像素：角上要真的圆出来，直边大约从 12px 处开始。

        不直接量「直边起点的精确 x」：抗锯齿的过渡带本身就有 2~3px 宽，取样行差一行
        结论就会差几像素。这里改成两侧夹逼 —— 角的一半处必须是露出的底色（说明圆了），
        半径外一点必须已经是完整描边（说明没有圆过头）。
        """
        dpr = self.edit.devicePixelRatioF()
        img = self._img()
        bg = QtGui.QColor(LIGHT_THEME["entry_bg"]).getRgb()[:3]
        fg = QtGui.QColor("#4a90d9").getRgb()[:3]

        def cov(x):
            return _coverage(QtGui.QColor(img.pixel(x, 0)).getRgb(), fg, bg)

        r = self.R.RADIUS
        self.assertLess(cov(r // 2), 0.45,
                        "圆角没生效：距左上 %d 像素（半径的一半）处应是露出的底色，实测 %.2f"
                        % (r // 2, cov(r // 2)))
        self.assertGreater(cov(r + 6), 0.90,
                           "圆角过头：距左上 %d 像素处应已是完整描边，实测 %.2f"
                           % (r + 6, cov(r + 6)))

    def test_text_padding_is_nine_physical_pixels(self):
        """左右留白对标 Tk 的 9 物理像素。

        setTextMargins 只收**整逻辑**像素（9/DPR 会取整），所以 200% 下只能做到
        4 逻辑 = 8 物理，差 1px —— 这是 QLineEdit 文本排版的下限，肉眼不可见。
        """
        dpr = self.edit.devicePixelRatioF()
        self.assertAlmostEqual(self.edit.textMargins().left() * dpr, self.R.PAD_X,
                               delta=1.1, msg="左右内边距应对标 9 物理像素（±1）")

    def test_focus_does_not_change_geometry(self):
        before = (self.edit.geometry(), self.edit.sizeHint())
        self.edit.clearFocus()
        pump(60)
        self.edit.setFocus()
        pump(60)
        after = (self.edit.geometry(), self.edit.sizeHint())
        self.assertEqual(before[0], after[0])
        self.assertEqual(before[1], after[1])


class ListEditBorderTests(unittest.TestCase):
    """清单 QTextEdit 的聚焦框同样必须是整设备像素：失焦 1、聚焦 2。"""

    @classmethod
    def setUpClass(cls):
        from ui.qt_main.window import ListEdit
        cls.ListEdit = ListEdit

    def setUp(self):
        from ui.qt_main import look
        self.host = QtWidgets.QWidget()
        self.host.setObjectName("listProbeHost")
        self.host.theme = LIGHT_THEME
        self.host.setStyleSheet(
            look.build_qss(LIGHT_THEME)
            + "QWidget#listProbeHost { background: %s; }" % LIGHT_THEME["bg"])
        lay = QtWidgets.QVBoxLayout(self.host)
        lay.setContentsMargins(10, 10, 10, 10)
        self.edit = self.ListEdit(parent=self.host)
        self.edit.setObjectName("modListEdit")
        self.edit.setPlainText("alpha.jar\nbeta.jar")
        lay.addWidget(self.edit)
        self.host.resize(360, 180)
        self.host.show()
        self.edit.setFocus()
        pump(80)

    def tearDown(self):
        self.host.hide()
        self.host.deleteLater()
        pump(20)

    @staticmethod
    def _edges(img, border_hex, bg_hex):
        fg = QtGui.QColor(border_hex).getRgb()[:3]
        bg = QtGui.QColor(bg_hex).getRgb()[:3]

        def cov(x, y):
            return _coverage(QtGui.QColor(img.pixel(x, y)).getRgb(), fg, bg)

        W, H = img.width(), img.height()
        midx, midy = W // 2, H // 2
        return {
            "left": sum(cov(x, midy) for x in range(8)),
            "right": sum(cov(W - 1 - x, midy) for x in range(8)),
            "top": sum(cov(midx, y) for y in range(8)),
            "bottom": sum(cov(midx, H - 1 - y) for y in range(8)),
        }

    def _img(self):
        pump(80)
        return self.edit.grab().toImage().convertToFormat(QtGui.QImage.Format_ARGB32)

    def test_focused_list_edit_border_is_two_physical_pixels(self):
        img = self._img()
        edges = self._edges(img, "#4a90d9", LIGHT_THEME["text_bg"])
        for side, got in edges.items():
            self.assertAlmostEqual(got, 2, delta=0.12,
                                   msg="聚焦时 %s 边应为 2 个设备像素，实测 %.2f（%s）"
                                       % (side, got, edges))

    def test_unfocused_list_edit_border_is_one_physical_pixel(self):
        self.edit.clearFocus()
        self.host.setFocus()
        pump(80)
        img = self._img()
        edges = self._edges(img, "#c8c8c8", LIGHT_THEME["text_bg"])
        for side, got in edges.items():
            self.assertAlmostEqual(got, 1, delta=0.12,
                                   msg="失焦时 %s 边应为 1 个设备像素，实测 %.2f（%s）"
                                       % (side, got, edges))


class PanelPixelTests(unittest.TestCase):
    """从父窗口取样。单独 grab 编辑器会丢掉它在 backing store 里的小数偏移。"""

    def test_panel_fill_ends_at_the_highlight_on_all_four_sides(self):
        from ui.qt_main import backdrop
        from ui.qt_main.rounded_edit import RoundedLineEdit
        from ui.qt_main.window import ListEdit, LogEdit
        from ui.qt_main import look
        from utils.theme import DARK_THEME

        host = QtWidgets.QMainWindow()
        self.addCleanup(host.deleteLater)
        self.addCleanup(host.close)
        host.theme = DARK_THEME
        host.setStyleSheet(look.build_qss(host.theme))
        host.setCentralWidget(QtWidgets.QWidget())
        parent = host.centralWidget()
        host.resize(260, 165)
        entries = (ListEdit(parent=parent), LogEdit(parent=parent),
                   RoundedLineEdit(theme=host.theme, parent=parent))
        for edit, name in zip(entries, ("modListEdit", "logEdit", "pathEdit")):
            edit.setObjectName(name)
            edit.hide()
        picture = QtGui.QImage(32, 32, QtGui.QImage.Format_RGB32)
        picture.fill(QtGui.QColor("#efacbd"))
        path = os.path.join(_tmp.name, "panel.png")
        self.assertTrue(picture.save(path))
        backdrop.install(host, path)
        self.addCleanup(backdrop.uninstall, host)
        host.show()
        host.activateWindow()
        pump(30)
        for edit in entries:
            edit.show()
            for focused in (True, False):
                (edit if focused else host).setFocus()
                APP.processEvents()
                self.assertEqual(edit.hasFocus(), focused)
                color = look.entry_border(host.theme, focused)
                width = 2 if focused else 1
                for i in range(4):
                    edit.setGeometry(9 + i, 11 + i, 197 + i, 89 + i)
                    APP.processEvents()
                    img = host.grab().toImage()
                    scale = img.devicePixelRatio()
                    start = edit.mapTo(host, QtCore.QPoint())
                    end = start + QtCore.QPoint(edit.width(), edit.height())
                    l, t = (start * scale).toTuple()
                    r, b = (end * scale).toTuple()
                    x, y = (l + r) // 2, (t + b) // 2
                    for edge, dx, dy, ax, ay in (
                            ("top", 0, 1, x, t), ("bottom", 0, -1, x, b - 1),
                            ("left", 1, 0, l, y), ("right", -1, 0, r - 1, y)):
                        with self.subTest(edit=edit.objectName(), focus=focused,
                                          offset=i, edge=edge, dpr=scale):
                            def sample(n):
                                return img.pixelColor(ax + n * dx, ay + n * dy).name()

                            self.assertEqual(sample(-1), sample(-3))
                            self.assertEqual([sample(n) for n in range(width)], [color] * width)
                            self.assertEqual(sample(width), sample(width + 1))
                            self.assertNotIn(sample(width), (color, sample(-1)))
            edit.hide()


if __name__ == "__main__":
    unittest.main()
