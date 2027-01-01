# -*- coding: utf-8 -*-
"""Qt「崩溃诊断」窗口（ui/qt_main/crash_page.py）的回归测试。

用**真 core** 跑（不 mock）：临时实例目录里放真日志 + 一个最小 jar，
MCTOOL_CONFIG 指到临时文件，所以 mod 快照也落在临时目录里。

覆盖：
  · 卡片数量与优先级顺序（core 的 analyse 已排好序，界面必须原样渲染）
  · 正文保留 HTML 标签（QLabel RichText）与换行
  · 动作按钮：本仓库 Qt 侧没有 find_missing_class / search_mods 的落点 → 不显示
  · 三种空状态：路径无效 / 实例有效但没日志 / 没命中任何已知原因
  · 未启用规则提示（skipped_rules 目前 5 条）
  · 中英文各一条：验证 language 参数真的传给了 analyse（不是只改界面）
  · 重复点击被忽略、关窗时线程能安全收尾、快照只在点按钮时写

离屏跑（QT_QPA_PLATFORM=offscreen），不碰真实配置。
"""
import json
import os
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_tmp = tempfile.TemporaryDirectory(prefix="mctool-qt-crash-")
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


from PySide6 import QtCore, QtWidgets  # noqa: E402
from utils import config as _cfg  # noqa: E402
from utils.theme import DARK_THEME, LIGHT_THEME  # noqa: E402
from utils import i18n  # noqa: E402

_cfg.CONFIG_FILE = CFG
APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

# 条件稳定的一组样例：latest.log 命中 OutOfMemoryError（优先级 0），
# hs_err_pid*.log 命中 AlLibAlcCleanup（优先级 2000）→ 后者必须排在前面。
OOM_TEXT = ("Loading Minecraft 1.20.1 with Fabric Loader 0.15.11\n"
            "-Xmx8G -XX:+UseG1GC\n"
            "java.lang.OutOfMemoryError: Java heap space\n")
ALC_TEXT = "AL lib: (EE) alc_cleanup: 1 device not closed\n"
MIXIN_TEXT = ("Caused by: org.spongepowered.asm.mixin.throwables."
              "ClassMetadataNotFoundException: com.example.Missing\n")
QUIET_TEXT = "nothing interesting here\n"


def pump(ms):
    end = time.perf_counter() + ms / 1000.0
    while time.perf_counter() < end:
        APP.processEvents(QtCore.QEventLoop.AllEvents, 5)
        time.sleep(0.002)


def pump_until(predicate, timeout=20.0):
    """跑事件循环直到 predicate() 为真（后台线程的结果要排队回主线程）。"""
    end = time.perf_counter() + timeout
    while time.perf_counter() < end:
        APP.processEvents(QtCore.QEventLoop.AllEvents, 5)
        if predicate():
            return True
        time.sleep(0.005)
    return False


def make_jar(path):
    """最小可解析 jar（load_mods 会读 fabric.mod.json）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as jar:
        jar.writestr("fabric.mod.json", json.dumps({"id": "foo", "version": "1.0"}))


def make_instance(log_text=None, hs_err_text=None, with_logs=True):
    """造一个 core.instance_check 认可的实例：mods/ + config/ + options.txt（+ logs/）。"""
    tmp = tempfile.TemporaryDirectory(prefix="mctool-crash-inst-")
    root = Path(tmp.name)
    (root / "mods").mkdir()
    (root / "config").mkdir()
    (root / "options.txt").write_text("", encoding="utf-8")
    make_jar(root / "mods" / "foo.jar")
    if with_logs:
        (root / "logs").mkdir()
        if log_text is not None:
            (root / "logs" / "latest.log").write_text(log_text, encoding="utf-8")
        if hs_err_text is not None:
            (root / "hs_err_pid123.log").write_text(hs_err_text, encoding="utf-8")
    return tmp, root


class CrashWindowTests(unittest.TestCase):
    def setUp(self):
        from ui.qt_main.crash_page import CrashWindow
        i18n.set_language_qt("zh")
        self.win = CrashWindow(None, LIGHT_THEME)
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        try:
            self.win.wait_for_worker(20000)
        except Exception:
            pass
        try:
            self.win.close()
            self.win.deleteLater()
        except RuntimeError:
            pass
        pump(20)
        i18n.set_language_qt("zh")

    def _analyse(self, root):
        self.win.set_instance_dir(str(root))
        self.win.start_analysis()
        self.assertTrue(pump_until(lambda: not self.win._busy, 30), "分析线程没有在 30s 内结束")
        return self.win.cards

    def test_compact_diagnostics_layout(self):
        w = self.win
        w.resize(660, 460)
        w.show()
        pump(50)
        self.assertFalse(w.clear_files_btn.isVisible())
        body = w.cards[0].body_label
        self.assertGreaterEqual(body.height(), body.heightForWidth(body.width()))
        self.assertLess(w.mode_btn.geometry().bottom(), w.scroll.y())
        self.assertGreater(w.scroll.height(), 120)
        tmp, root = make_instance(OOM_TEXT, ALC_TEXT)
        self.addCleanup(tmp.cleanup)
        w.add_custom_files([root / "logs" / "latest.log"])
        for theme in (DARK_THEME, LIGHT_THEME):
            w.set_theme(theme)
            pump(40)
            self.assertTrue(w.clear_files_btn.isVisible())
            self.assertTrue(w.files_list.isVisible())
            self.assertEqual(w.scroll.horizontalScrollBar().maximum(), 0)
            self.assertTrue(w.rect().contains(w.close_btn.geometry()))
        w.clear_files_btn.click()
        self.assertTrue(w.clear_files_btn.isHidden())
        self.assertTrue(w.files_list.isHidden())

    def test_详情使用原分析片段且复制报告不带原文(self):
        from ui.qt_main.crash_page import format_plain_report
        tmp, root = make_instance(OOM_TEXT + "    at demo.Boot.init(Boot.java:42)\n--accessToken hidden\n")
        self.addCleanup(tmp.cleanup)
        w = self.win
        w.show()
        cards = self._analyse(root)
        payload = w._last_payload
        report = format_plain_report(payload)
        self.assertNotIn("Boot.java:42", report)
        self.assertNotIn("hidden", report)
        (root / "logs/latest.log").unlink()
        self.assertTrue(pump_until(lambda: w.detail is not None))
        self.assertEqual(w.pages.currentIndex(), 0)
        self.assertTrue(w.detail.code.document().isEmpty())
        self.assertFalse(w.detail.payload)
        with mock.patch("ui.qt_main.crash_page._run_analysis_in_subprocess", side_effect=AssertionError):
            cards[0].detail_btn.click()
            detail = w.detail
            self.assertEqual(w.pages.currentIndex(), 1)
            self.assertIn("Boot.java:42", detail.code.toPlainText())
            self.assertNotIn("hidden", detail.code.toPlainText())
            self.assertIn("已遮蔽", detail.status.text())
            self.assertIn("命中规则", detail.analysis.toPlainText())
            self.assertIn("OutOfMemoryError", detail.analysis.toPlainText())
            self.assertIn("匹配表达式", detail.analysis.toPlainText())
            self.assertEqual(detail.code.target, 3)
            self.assertEqual(detail.code.textCursor().blockNumber(), 2)
            self.assertTrue(detail.code.isReadOnly())
            self.assertTrue(detail.analysis.isReadOnly())
            detail.back_btn.click()
            cards[0].detail_btn.click()
            self.assertIs(w.detail, detail)
            self.assertIs(w._last_payload, payload)
            self.assertEqual(format_plain_report(payload), report)
            w._show_invalid("test")
            self.assertEqual(w.pages.currentIndex(), 0)
            self.assertIsNone(w._last_payload)
            self.assertFalse(detail.payload)
            self.assertTrue(detail.code.document().isEmpty())
            self.assertTrue(detail.analysis.document().isEmpty())

    def _show_detail(self, text, width=880, height=680):
        from ui.qt_main.crash_page import run_analysis_payload
        tmp, root = make_instance(text)
        self.addCleanup(tmp.cleanup)
        w = self.win
        w.resize(width, height)
        w.show()
        w._set_busy(True)
        w._on_analysis_done(run_analysis_payload("", "zh", [root / "logs/latest.log"]))
        self.assertTrue(pump_until(lambda: not w._busy))
        w.cards[0].detail_btn.click()
        return w.detail

    def test_详情查找折行高亮和两次结论的行号(self):
        from PySide6 import QtGui
        text = ("header <init> & <img src='file'> 🚀 [main/ERROR]\n"
                "java.lang.RuntimeException: Could not execute entrypoint stage 'main' due to errors, provided by 'demo'!\n"
                "    at demo.Boot.init(Boot.java:42)\n"
                "Caused by: java.lang.NoClassDefFoundError: org/foo/api/Bridge\n"
                "    at demo.Boot.init(Boot.java:52)\n"
                "Caused by: java.lang.ClassNotFoundException: org.foo.api.Bridge\n"
                "    at demo.Load.find(Load.java:71)\n")
        d = self._show_detail(text, 660, 460)
        w, code = self.win, d.code
        w.slide.finish()
        pump(30)
        self.assertEqual(code.toPlainText(), text.rstrip())
        self.assertEqual(code.target, 4)
        self.assertEqual(d.counter.text(), "1 / 2")
        self.assertTrue(d.next.isEnabled())
        block = code.document().findBlockByNumber(3)
        self.assertEqual(block.blockFormat().background().color(), QtGui.QColor(d.colors["focus"]))
        for token, color, row in (("NoClassDefFoundError", "error", 3), ("Boot.java:52", "file", 4),
                                  ("ERROR", "error", 0)):
            b = code.document().findBlockByNumber(row)
            pos = len(b.text().split(token, 1)[0].encode("utf-16-le")) // 2
            self.assertTrue(any(f.start <= pos < f.start + f.length and
                                f.format.foreground().color() == QtGui.QColor(d.colors[color])
                                for f in b.layout().formats()))
        code_revision = code.document().revision()
        analysis_revision = d.analysis.document().revision()
        d.display(w._last_payload, 0)
        self.assertEqual(code.document().revision(), code_revision)
        self.assertEqual(d.analysis.document().revision(), analysis_revision)
        d.query.setText("boot.java")
        d.next_hit.click()
        self.assertEqual(d.status.text(), "第 5 行")
        d.next_hit.click()
        self.assertEqual(d.status.text(), "第 3 行")
        d.prev_hit.click()
        self.assertEqual(code.textCursor().selectedText(), "Boot.java")
        self.assertEqual(code.textCursor().blockNumber(), 4)
        d.query.setText("not-found")
        d.next_hit.click()
        self.assertIn("没有匹配", d.status.text())
        d.locate_btn.click()
        self.assertEqual(code.textCursor().blockNumber(), 3)
        self.assertNotIn("没有匹配", d.status.text())
        d.wrap.click()
        self.assertEqual(code.lineWrapMode(), QtWidgets.QTextEdit.NoWrap)
        d.next.click()
        self.assertEqual(code.target, 2)
        self.assertEqual(block.blockFormat().background().style(), QtCore.Qt.NoBrush)
        self.assertIn("FabricModEntrypointError", d.analysis.toPlainText())
        self.assertFalse(d.query.text())
        d.previous.click()
        self.assertEqual(code.target, 4)
        w.set_theme(DARK_THEME)
        self.assertEqual(code.target, 4)
        self.assertEqual(block.blockFormat().background().color(), QtGui.QColor(d.colors["focus"]))
        self.assertTrue(d.rect().contains(d.back_btn.geometry()))
        self.assertTrue(d.rect().contains(d.next.geometry()))
        self.assertGreater(d.query.width(), 45)
        self.assertGreater(code.viewport().height(), 80)

    def test_长行关闭换行后仍能定位到异常本身(self):
        from PySide6 import QtGui
        text = "[main/" + "x" * 3000 + "🚀]: Caused by: java.lang.NoClassDefFoundError: mod/api/Demo\n"
        d = self._show_detail(text, 660, 460)
        self.win.slide.finish()
        d.wrap.click()
        pump(30)
        d.code.horizontalScrollBar().setValue(0)
        d.locate_btn.click()
        cursor = d.code.textCursor()
        self.assertTrue(d.code.cursorRect(cursor).intersects(d.code.viewport().rect()))
        self.assertGreater(d.code.horizontalScrollBar().value(), 0)
        cursor.movePosition(QtGui.QTextCursor.EndOfBlock, QtGui.QTextCursor.KeepAnchor)
        self.assertTrue(cursor.selectedText().startswith("Caused by:"))

    def test_详情用Markdown展示总览和当前结论(self):
        from ui.qt_main.crash_detail import _rich_html_to_markdown
        converted = _rich_html_to_markdown(
            "<p><strong>原因：</strong> 缺少前置<br>先检查依赖。</p>"
            "<ul><li><code>mods</code></li><li>配置文件</li></ul>")
        self.assertEqual(converted, "**原因：** 缺少前置\n先检查依赖。\n\n- `mods`\n- 配置文件")

        d = self._show_detail(OOM_TEXT, 760, 600)
        payload = self.win._last_payload
        payload["overview_plain"] = {"title": "💡 30 秒总览", "message":
                                     "<strong>最可能原因：</strong> 模组缺少前置。"
                                     "<strong>优先检查：</strong> <span style='color: red;'>example.jar</span>"}
        d.display(payload, 0)
        self.assertTrue(d._analysis_markdown.startswith("## 总览"))
        self.assertIn("## 当前结论", d._analysis_markdown)
        self.assertIn("**example.jar**", d._analysis_markdown)
        rendered = d.analysis.toPlainText()
        self.assertIn("30 秒总览", rendered)
        self.assertIn("模组缺少前置", rendered)
        self.assertIn("example.jar", rendered)
        self.assertIn("当前结论", rendered)
        self.assertIn("OutOfMemoryError", rendered)
        self.assertEqual(d.analysis.document().firstBlock().blockFormat().headingLevel(), 2)

    def test_详情转换紧邻加粗标签时仍按Markdown显示(self):
        from PySide6 import QtGui
        from ui.qt_main.crash_detail import _rich_html_to_markdown

        converted = _rich_html_to_markdown(
            "<strong>可能原因：</strong>联网安全证书校验失败。\n"
            "<strong>另外还查出：</strong><strong style='color: red;'>server.json</strong>")
        self.assertEqual(
            converted,
            "**可能原因：** 联网安全证书校验失败。\n"
            "**另外还查出：** **server.json**",
        )

        document = QtGui.QTextDocument()
        document.setMarkdown(converted, QtGui.QTextDocument.MarkdownDialectGitHub)
        self.assertNotIn("**", document.toPlainText())
        cursor = document.find("可能原因：")
        self.assertFalse(cursor.isNull())
        self.assertTrue(cursor.charFormat().fontWeight() >= QtGui.QFont.Bold)

    def test_详情Markdown按语义分色并跟随换肤(self):
        from PySide6 import QtGui
        d = self._show_detail(OOM_TEXT)
        payload = self.win._last_payload
        payload["overview_plain"] = {"message": "💡 <strong>建议：</strong>检查 <code>mods</code> 目录。"}
        d.refs[0]["omitted"] = True
        d.display(payload, 0)
        doc = d.analysis.document()
        text = doc.toPlainText()
        for theme in (LIGHT_THEME, DARK_THEME, LIGHT_THEME):
            self.win.set_theme(theme)
            self.assertEqual(doc.toPlainText(), text)
            for token, color in (("总览", "accent"), ("命中规则", "accent"), ("建议：", "warn"),
                                 ("mods", "file"), ("优先级", "muted"), ("命中行超出", "muted")):
                match = doc.find(token)
                self.assertEqual(match.selectedText(), token)
                self.assertEqual(match.charFormat().foreground().color(), QtGui.QColor(d.colors[color]), token)
            self.assertGreaterEqual(doc.find("建议：").charFormat().fontWeight(), QtGui.QFont.Bold)
            self.assertTrue(doc.find("mods").charFormat().fontFixedPitch())

    def test_详情正则分色保留可复制的原式(self):
        from PySide6 import QtGui
        d = self._show_detail(OOM_TEXT)
        pattern = r"^(?:demo  <init>&|\d{2,4})[a-z]+$"
        d.refs[0]["pattern"] = pattern
        d.display(self.win._last_payload, 0)
        doc = d.analysis.document()
        # 切换到另一份说明后，即便正则没有变化，新文档也要着色。
        d.refs[0]["message"] = "新的说明"
        d.display(self.win._last_payload, 0)
        self.assertIn("新的说明", doc.toPlainText())
        self.assertTrue(doc.toPlainText().endswith(pattern))
        for token, color in (("(?:", "accent"), (r"\d", "file"), ("{2,4}", "warn"), ("[a-z]", "file")):
            match = doc.find(token)
            self.assertEqual(match.selectedText(), token)
            self.assertEqual(match.charFormat().foreground().color(), QtGui.QColor(d.colors[color]))

    def test_详情折返恢复滚动和禁用动效(self):
        from PySide6.QtTest import QTest
        w = self.win
        with mock.patch("utils.fx.anim_scale", return_value=1):
            d = self._show_detail(OOM_TEXT, 660, 460)
            d.back_btn.click()
            w.slide.finish()
            pump(40)
            bar = w.scroll.verticalScrollBar()
            y = bar.maximum() // 2
            self.assertGreater(y, 0)
            bar.setValue(y)
            w.cards[0].detail_btn.click()
            self.assertTrue(w.slide.isVisible())
            self.assertFalse(w._transition.isVisible())
            w.slide.anim.stop()
            w.slide._step(.42)
            before = w.slide.detail
            QTest.keyClick(d.back_btn, QtCore.Qt.Key_Escape)
            self.assertEqual(w.pages.currentIndex(), 0)
            self.assertAlmostEqual(w.slide.progress, .42, places=2)
            self.assertIs(w.slide.detail, before)
            self.assertEqual(bar.value(), y)
            w.resize(750, 530)
            pump(15)
            self.assertIsNone(w.slide.report)
            self.assertIsNone(w.slide.detail)
            w.open_detail(0)
            w.set_theme(DARK_THEME)
            self.assertFalse(w.slide.isVisible())
            QTest.mouseClick(d.code.viewport(), QtCore.Qt.BackButton)
            self.assertEqual(w.pages.currentIndex(), 0)
            w.slide.finish()
        with mock.patch("utils.fx.anim_scale", return_value=0):
            w.open_detail(0)
            self.assertTrue(d.isVisible())
            self.assertTrue(w.slide.isHidden())
            self.assertIsNone(w.slide.detail)
            w.close()
            self.assertEqual(w.pages.currentIndex(), 0)
            self.assertTrue(w.slide.isHidden())

    def test_无匹配也可打开日志而无日志不展示入口(self):
        d = self._show_detail(QUIET_TEXT)
        self.assertIsNone(d.index)
        self.assertIsNone(d.code.target)
        self.assertEqual(d.code.toPlainText(), QUIET_TEXT.rstrip())
        self.assertFalse(d.locate_btn.isVisible())
        self.assertFalse(d.previous.isVisible())
        self.assertNotIn("命中规则", d.analysis.toPlainText())
        tmp, root = make_instance(with_logs=False)
        self.addCleanup(tmp.cleanup)
        cards = self._analyse(root)
        self.assertEqual(self.win.pages.currentIndex(), 0)
        self.assertFalse(hasattr(cards[0], "detail_btn"))

    def test_同一规则的多个来源分别展示对应的类名和建议(self):
        tmp, root = make_instance(
            "Caused by: java.lang.NoClassDefFoundError: secondary/api/Demo\n"
            "    at org.demo.Init.load(Init.java:42)\nCrash report saved to: crash-extra.txt\n")
        self.addCleanup(tmp.cleanup)
        (root / "crash-reports").mkdir()
        (root / "crash-reports/crash-extra.txt").write_text(
            "---- Minecraft Crash Report ----\nDescription: Unexpected error\n"
            "Caused by: java.lang.NoClassDefFoundError: primary/api/Library\n"
            "    at org.other.Example.func(Example.java:5)\n", encoding="utf-8")
        self.win.show()
        cards = self._analyse(root)
        cards[0].detail_btn.click()
        d = self.win.detail
        self.assertEqual(d.source.count(), 2)
        for index, line, name, other in ((0, 3, "primary.api.Library", "secondary.api.Demo"),
                                         (1, 1, "secondary.api.Demo", "primary.api.Library")):
            d.source.setCurrentIndex(index)
            self.assertEqual(d.code.target, line)
            self.assertIn(name, d.analysis.toPlainText())
            current = d.analysis.toPlainText().split("当前结论", 1)[-1]
            self.assertNotIn(other, current)
            self.assertIn(name.replace(".", "/"), d.code.toPlainText())
        self.assertIn("primary.api.Library", self.win._last_payload["findings"][0]["message"])

    def test_多份同名日志切换和实例检查没有伪命中(self):
        d = self._show_detail(OOM_TEXT)
        w = self.win
        data = w._last_payload
        data["selection"]["sources"] = [{"label": "[1] latest.log"}, {"label": "[2] latest.log"}]
        data["excerpts"].append({"rows": [[101, "intro"], [113, "secondary line"]], "partial": True,
                                 "sample_numbers": True})
        data["findings"][0]["evidence"].append({"source": 1, "line": 113})
        data["findings"].append({"title": "DuplicateMod", "message": "foo.jar", "kind": "health"})
        d.display(data, 0)
        self.assertTrue(d.source.isVisible())
        self.assertEqual(d.source.currentText(), "[1] latest.log")
        d.source.setCurrentIndex(1)
        self.assertEqual(d.source.currentText(), "[2] latest.log")
        self.assertEqual(d.code.numbers, [101, None, 113])
        self.assertEqual(d.code.target, 113)
        self.assertIn("样本行号", d.status.text())
        self.assertEqual(d.locate_btn.text(), "定位样本第 113 行")
        d.query.setText("intro")
        d.next_hit.click()
        self.assertEqual(d.status.text(), "样本第 101 行")
        self.assertNotIn("Java heap space", d.code.toPlainText())
        d.next.click()
        self.assertFalse(d.log_panel.isVisible())
        self.assertIn("实例检查", d.analysis.toPlainText())
        self.assertIsNone(d.code.target)
        self.assertTrue(d.code.document().isEmpty())
        d.previous.click()
        self.assertEqual(d.code.target, 3)

    def test_诊断滚轮按视口调整步长且反向立即接管(self):
        from PySide6 import QtGui

        w = self.win
        w.resize(880, 680)
        w.show()
        w._clear_cards()
        for i in range(12):
            w._add_info(str(i), "line\n" * 10)
        pump(60)
        view = w.scroll
        bar = view.verticalScrollBar()

        def wheel(angle, pixels=0):
            point = QtCore.QPointF(20, 20)
            event = QtGui.QWheelEvent(point, point, QtCore.QPoint(0, pixels),
                                      QtCore.QPoint(0, angle), QtCore.Qt.NoButton,
                                      QtCore.Qt.NoModifier, QtCore.Qt.NoScrollPhase, False)
            APP.sendEvent(view.viewport(), event)

        step = view.wheel_px()
        self.assertGreaterEqual(step, 90)
        for _ in range(4):
            wheel(-120)
        self.assertEqual(view._sw_target, 4 * step)
        view.tick_scroll(view._sw_last + .016)
        position = bar.value()
        self.assertGreater(position, 0)
        wheel(120)
        view.tick_scroll(view._sw_last + .016)
        self.assertLess(bar.value(), position)
        position = bar.value()
        wheel(0, -7)
        self.assertEqual(bar.value(), position + 7)
        self.assertFalse(view._sw_active)
        w.resize(660, 460)
        pump(40)
        self.assertLess(view.wheel_px(), step)
        self.assertLessEqual(view.wheel_px(), view.viewport().height() / 2)

    def test_结果分批排版后首屏逐卡入场(self):
        from ui.qt_main import crash_page

        w = self.win
        w.show()
        pump(50)
        tmp, root = make_instance(OOM_TEXT, ALC_TEXT)
        self.addCleanup(tmp.cleanup)
        payload = crash_page.run_analysis_payload(str(root), "zh")
        payload["findings"] *= 6
        transition = w._transition
        with mock.patch.object(crash_page.fx, "anim_scale", return_value=1.0):
            w._set_busy(True)
            w._on_analysis_done(payload)
            self.assertTrue(w._busy)
            self.assertTrue(transition.preparing)
            self.assertTrue(pump_until(lambda: bool(transition.slices), 5))
            self.assertLess(len(w.cards), len(payload["findings"]))
            self.assertGreaterEqual(len(transition.slices), 2)
            transition.anim.setCurrentTime(transition.anim.duration() // 3)
            moving = transition.grab().toImage()
            transition.anim.setCurrentTime(transition.anim.duration() * 4 // 5)
            self.assertNotEqual(moving, transition.grab().toImage())
            w.resize(720, 520)
            self.assertTrue(pump_until(lambda: not w._busy, 5))
            self.assertTrue(transition.isHidden())
            self.assertFalse(transition.slices)
            self.assertEqual([c.title_label.text() for c in w.cards],
                             [item["title"] for item in payload["findings"]])

    def test_阅读模式截取最终布局并支持连续切换与打断(self):
        from ui.qt_main import crash_page

        tmp, root = make_instance(OOM_TEXT, ALC_TEXT)
        self.addCleanup(tmp.cleanup)
        w = self.win
        w.resize(780, 540)
        w.show()
        self._analyse(root)
        pump(30)
        tr = w._transition
        tr.cancel()
        bar = w.scroll.verticalScrollBar()
        with mock.patch.object(crash_page.fx, "anim_scale", return_value=1.0) as scale:
            for i in range(6):
                bar.setValue(0 if i < 3 else bar.maximum())
                w._cycle_display_mode()
                self.assertTrue(pump_until(lambda: bool(tr.slices), 2))
                self.assertEqual(tr.kind, "mode")
                frame = tr.slices[0][1].toImage()
                tr.cancel()
                pump(15)
                self.assertEqual(frame, w.scroll.viewport().grab().toImage(), w.display_mode)
            for _ in range(8):
                w._cycle_display_mode()
            self.assertTrue(pump_until(lambda: bool(tr.slices), 2))
            self.assertEqual(w.display_mode, "tech")
            bar.triggerAction(QtWidgets.QAbstractSlider.SliderSingleStepAdd)
            self.assertTrue(tr.isHidden())
            self.assertIsNone(tr.before)
            self.assertFalse(tr.slices)
            w._cycle_display_mode()
            w.hide()
            pump(15)
            self.assertFalse(tr.ready.isActive())
            self.assertFalse(tr.slices)
            w.show()
            pump(20)
            w._cycle_display_mode()
            self.assertTrue(pump_until(lambda: bool(tr.slices), 2))
            scale.return_value = 0.0
            tr.anim.setCurrentTime(tr.anim.duration() // 2)
            self.assertTrue(tr.isHidden())
            w._cycle_display_mode()
            self.assertFalse(tr.ready.isActive())
            self.assertFalse(tr.slices)

    def test_说明主报告和旁证且失败后清除旧报告(self):
        from ui.qt_main.crash_page import format_plain_report

        tmp, root = make_instance("Crash report saved to: crash-reports/crash-main.txt\n")
        self.addCleanup(tmp.cleanup)
        reports = root / "crash-reports"
        reports.mkdir()
        (reports / "crash-main.txt").write_text(OOM_TEXT, encoding="utf-8")
        (reports / "crash-before.txt").write_text(MIXIN_TEXT, encoding="utf-8")
        w = self.win
        self._analyse(root)
        description = w.evidence_label.accessibleDescription()
        self.assertTrue(w.evidence_label.text().startswith("crash-main.txt"))
        self.assertIn("日志明确引用", description)
        self.assertIn("同次运行", description)
        self.assertIn("已跳过 1 份", description)
        self.assertIn("latest.log", w.evidence_label.toolTip())
        report = format_plain_report(w._last_payload)
        self.assertIn(description, report)
        self.assertNotIn("crash-before.txt", report)
        self.assertNotIn(str(root), report)
        w.set_instance_dir(str(root / "gone"))
        w.start_analysis()
        self.assertIsNone(w._last_payload)
        self.assertFalse(w.copy_report_btn.isEnabled())
        self.assertFalse(w.evidence_label.text())
        self.assertFalse(w.evidence_label.toolTip())
        self.assertFalse(w.evidence_label.accessibleDescription())

    def test_正常退出与单独选择旧日志(self):
        tmp, root = make_instance("[Render thread/INFO]: Stopping!\n")
        self.addCleanup(tmp.cleanup)
        path = root / "crash-old.txt"
        path.write_text(OOM_TEXT, encoding="utf-8")
        os.utime(path, (1, 1))
        w = self.win
        self.assertIn("正常退出", self._analyse(root)[0].title_label.text())
        self.assertTrue(w.copy_report_btn.isEnabled())
        self.assertEqual(w.add_custom_files([path]), 1)
        self.assertIn("只分析自选", w.custom_hint_label.text())
        self.assertEqual(self._analyse(root)[0].title_label.text(), "OutOfMemoryError")
        self.assertEqual(w._last_payload["logs"], 1)
        self.assertIn("手动指定", w.evidence_label.text())
        self.assertNotIn("latest.log", w.evidence_label.toolTip())

    def test_致命异常范围在界面和复制报告中可见(self):
        from ui.qt_main.crash_page import format_plain_report

        tmp, root = make_instance("[main/WARN]: GLFW error 65542\n"
                                  "[Render thread/FATAL]: Unreported exception thrown!\n"
                                  "java.lang.NoClassDefFoundError: test/api/Widget\n"
                                  "    at knot//org.example.Main.go(Main.java:3) ~[sample.jar:?]\n")
        self.addCleanup(tmp.cleanup)
        cards = self._analyse(root)
        self.assertEqual([c.title_label.text() for c in cards], ["MissingRuntimeClass"])
        self.assertIn("已定位末次致命异常", self.win.evidence_label.text())
        report = format_plain_report(self.win._last_payload)
        self.assertIn("已定位末次致命异常", report)
        self.assertIn("test.api.Widget", report)
        self.assertNotIn("65542", report)

    def test_多个同名日志按自选顺序标号并保留各自结论(self):
        from ui.qt_main.crash_page import format_plain_report

        paths = []
        for name in ("first", "second"):
            tmp, root = make_instance("java.lang.NoClassDefFoundError: %s/api/Widget\n" % name)
            self.addCleanup(tmp.cleanup)
            paths.append(root / "logs" / "latest.log")
        w = self.win
        self.assertEqual(w.add_custom_files(paths), 2)
        w.start_analysis()
        self.assertTrue(pump_until(lambda: not w._busy, 30))
        self.assertEqual(len(w.cards), 2)
        text = format_plain_report(w._last_payload)
        for i, name in enumerate(("first", "second")):
            prefix = "[%d]" % (i + 1)
            self.assertTrue(w.files_list.item(i).text().startswith(prefix))
            label = prefix + " latest.log"
            self.assertIn(label, w.evidence_label.accessibleDescription())
            self.assertIn(label, w.cards[i].logs_label.text())
            self.assertIn(label, text)
            self.assertIn(name + ".api.Widget", text)
            self.assertNotIn(str(paths[i].parent), text)

    def test_卡片数量与优先级顺序(self):
        tmp, root = make_instance(OOM_TEXT, ALC_TEXT)
        self.addCleanup(tmp.cleanup)
        cards = self._analyse(root)
        titles = [c.title_label.text() for c in cards]
        self.assertEqual(titles, ["AlLibAlcCleanup", "OutOfMemoryError"])   # 2000 分在前
        self.assertEqual([c.priority for c in cards], [2000, 0])

    def test_状态行_日志数_命中数_未启用规则数(self):
        from core.crash_analyser import skipped_rules
        tmp, root = make_instance(OOM_TEXT, ALC_TEXT)
        self.addCleanup(tmp.cleanup)
        self._analyse(root)
        skipped = len(skipped_rules())
        # 别写死具体条数：规则还会继续移植，数字变了不该让界面测试变红。
        # 要锁的是「界面上不许装成全量」这层语义。
        self.assertGreaterEqual(skipped, 1)
        self.assertIn("已分析 2 个日志", self.win.status_label.text())
        self.assertIn("命中 2 条", self.win.status_label.text())
        self.assertIn("%d 条规则未启用" % skipped, self.win.status_label.text())
        self.assertEqual(self.win.skipped_count, skipped)

    def test_正文保留RichText标签与换行(self):
        tmp, root = make_instance(OOM_TEXT)
        self.addCleanup(tmp.cleanup)
        cards = self._analyse(root)
        self.assertEqual(len(cards), 1)
        text = cards[0].body_label.text()
        self.assertEqual(cards[0].body_label.textFormat(), QtCore.Qt.RichText)
        self.assertIn("<strong>", text)                 # 标签原样保留，没被剥掉
        self.assertIn("<br/>", text)                    # 原始换行转成了富文本换行
        self.assertIn("java.lang.OutOfMemoryError", text)
        self.assertNotIn("$", text)                     # 占位符都渲染掉了

    def test_相关日志名(self):
        tmp, root = make_instance(OOM_TEXT, ALC_TEXT)
        self.addCleanup(tmp.cleanup)
        cards = self._analyse(root)
        self.assertIn("hs_err_pid123.log", cards[0].logs_label.text())
        self.assertIn("latest.log", cards[1].logs_label.text())

    def test_动作按钮_没有Qt落点就不显示(self):
        """core 会产出 find_missing_class / search_mods，但两个 UI 都没有落点。

        约定：不自己实现一套，也不改 Tk —— 卡片上不显示按钮，缺什么写进报告。
        """
        from ui.qt_main import crash_page
        from core.crash_analyser import analyse, from_instance_dir, load_mods
        tmp, root = make_instance(MIXIN_TEXT)
        self.addCleanup(tmp.cleanup)

        # core 侧确实带动作
        mods = load_mods(root)
        ctx = from_instance_dir(root, mods=mods)
        findings = analyse(ctx.logs, ctx, language="zh")
        mixin = [f for f in findings if f.reason_name == "MixinApply"]
        self.assertTrue(mixin and mixin[0].actions)
        self.assertEqual(mixin[0].actions[0]["kind"], "find_missing_class")

        cards = self._analyse(root)
        card = [c for c in cards if c.title_label.text() == "MixinApply"]
        self.assertTrue(card, "MixinApply 应该出一张卡")
        self.assertEqual(card[0].action_buttons, [])
        self.assertEqual(crash_page.ACTION_HANDLERS, {})   # 没有注册任何动作处理者

    def test_空状态_路径无效(self):
        tmp = tempfile.TemporaryDirectory(prefix="mctool-crash-bad-")
        self.addCleanup(tmp.cleanup)
        self.win.set_instance_dir(tmp.name)
        self.win.start_analysis()
        pump(50)
        self.assertIsNone(self.win._thread)                 # 没起线程
        self.assertEqual(len(self.win.cards), 1)
        self.assertIn("路径无效", self.win.cards[0].title_label.text())
        self.assertIn("路径无效", self.win.status_label.text())
        self.assertIn("mods", self.win.cards[0].body_label.text())

    def test_空状态_实例有效但没日志(self):
        tmp, root = make_instance(with_logs=False)
        self.addCleanup(tmp.cleanup)
        self._analyse(root)
        self.assertEqual(len(self.win.cards), 1)
        self.assertIn("没有日志", self.win.cards[0].title_label.text())
        self.assertIn("已分析 0 个日志", self.win.status_label.text())
        self.assertIn("命中 0 条", self.win.status_label.text())
        from core.crash_analyser import skipped_rules
        self.assertIn("%d 条规则未启用" % len(skipped_rules()), self.win.status_label.text())

    def test_空状态_没有命中任何已知原因(self):
        tmp, root = make_instance(QUIET_TEXT)
        self.addCleanup(tmp.cleanup)
        self._analyse(root)
        self.assertEqual(len(self.win.cards), 1)
        self.assertIn("没有命中", self.win.cards[0].title_label.text())
        self.assertIn("已分析 1 个日志", self.win.status_label.text())
        self.assertIn("命中 0 条", self.win.status_label.text())

    def test_语言参数传给了analyse(self):
        tmp, root = make_instance(OOM_TEXT)
        self.addCleanup(tmp.cleanup)

        i18n.set_language_qt("zh")
        cards = self._analyse(root)
        zh_text = cards[0].body_label.text()
        self.assertIn("当前内存参数", zh_text)
        self.assertIn("为Minecraft分配的内存不足", zh_text)

        i18n.set_language_qt("en")
        cards = self._analyse(root)
        en_text = cards[0].body_label.text()
        self.assertIn("Current memory arguments", en_text)
        self.assertIn("not enough memory", en_text)
        self.assertNotIn("当前内存参数", en_text)

    def test_重复点击被忽略(self):
        tmp, root = make_instance(OOM_TEXT)
        self.addCleanup(tmp.cleanup)
        self.win.set_instance_dir(str(root))
        self.win.start_analysis()
        first = self.win._thread
        self.assertIsNotNone(first)
        self.win.start_analysis()                     # 忙的时候再点：直接忽略
        self.assertIs(self.win._thread, first)
        self.assertFalse(self.win.analyse_btn.isEnabled())
        self.assertEqual(self.win.analyse_btn.text(), "正在分析…")
        self.assertTrue(pump_until(lambda: not self.win._busy, 30))
        self.assertTrue(self.win.analyse_btn.isEnabled())

    def test_关窗时线程安全收尾(self):
        """分析途中关窗：窗口只是隐藏，线程照常收尾，不留野指针。"""
        tmp, root = make_instance(OOM_TEXT)
        self.addCleanup(tmp.cleanup)
        self.win.set_instance_dir(str(root))
        self.win.start_analysis()
        self.win.close()
        self.assertTrue(pump_until(
            lambda: not self.win._busy and self.win._thread is None, 30))
        self.assertFalse(self.win.isVisible())
        self.assertIsNone(self.win._thread)           # 线程引用已清掉
        self.assertEqual(len(self.win.cards), 1)      # 结果还是回来了（只是窗口没显示）

    def test_快照只在点按钮时写(self):
        from core.crash_analyser.snapshots import snapshot_path
        tmp, root = make_instance(OOM_TEXT)
        self.addCleanup(tmp.cleanup)
        self.win.set_instance_dir(str(root))
        pump(30)
        self.assertFalse(snapshot_path(root).is_file())    # 只填路径不写快照
        self._analyse(root)
        self.assertTrue(snapshot_path(root).is_file())     # 点「开始分析」才写

    def test_直接选择crash_reports目录可独立分析(self):
        """不填整合包根目录、直接给 crash-reports 或 crash-report 文件夹也能分析。"""
        tmp = tempfile.TemporaryDirectory(prefix="mctool-crash-reports-only-")
        self.addCleanup(tmp.cleanup)
        cr_dir = Path(tmp.name) / "crash-reports"
        cr_dir.mkdir()
        (cr_dir / "crash-2026-12-08_00.00.00-client.txt").write_text(OOM_TEXT, encoding="utf-8")
        cards = self._analyse(cr_dir)
        titles = [c.title_label.text() for c in cards]
        self.assertIn("OutOfMemoryError", titles)
        self.assertIn("已分析 1 个日志", self.win.status_label.text())

    def test_单数crash_report文件夹也被实例自动收集(self):
        """实例下的 crash-report（单数）与 crash-reports（复数）都应扫描。"""
        tmp, root = make_instance(with_logs=False)
        self.addCleanup(tmp.cleanup)
        cr_dir = root / "crash-report"
        cr_dir.mkdir()
        (cr_dir / "report1.txt").write_text(OOM_TEXT, encoding="utf-8")
        cards = self._analyse(root)
        titles = [c.title_label.text() for c in cards]
        self.assertIn("OutOfMemoryError", titles)

    def test_自定义选文件无需实例目录即可分析(self):
        """主路径留空，仅通过 add_custom_files 添加任意命名的崩溃报告/hs_err 文件也能分析。"""
        tmp = tempfile.TemporaryDirectory(prefix="mctool-crash-custom-")
        self.addCleanup(tmp.cleanup)
        f1 = Path(tmp.name) / "my_crash.txt"
        f1.write_text("---- Minecraft Crash Report ----\n" + OOM_TEXT, encoding="utf-8")
        f2 = Path(tmp.name) / "jvm_dump.log"
        f2.write_text("# A fatal error has been detected by the Java Runtime Environment:\n"
                      + ALC_TEXT, encoding="utf-8")
        added = self.win.add_custom_files([str(f1), str(f2), str(f1)])   # 重复应去重
        self.assertEqual(added, 2)
        self.assertFalse(self.win.files_list.isHidden())
        self.assertEqual(self.win.files_list.count(), 2)

        self.win.set_instance_dir("")
        self.win.start_analysis()
        self.assertTrue(pump_until(lambda: not self.win._busy, 30))
        titles = [c.title_label.text() for c in self.win.cards]
        self.assertEqual(titles, ["AlLibAlcCleanup", "OutOfMemoryError"])
        self.assertIn("已分析 2 个日志", self.win.status_label.text())

        # 移除单个 & 清空
        self.win.remove_custom_file(str(f1))
        self.assertEqual(self.win.files_list.count(), 1)
        self.win.clear_custom_files()
        self.assertEqual(self.win.files_list.count(), 0)
        self.assertTrue(self.win.files_list.isHidden())

    def test_拖入文件与文件夹添加到窗口(self):
        from PySide6 import QtGui
        tmp = tempfile.TemporaryDirectory(prefix="mctool-crash-drop-")
        self.addCleanup(tmp.cleanup)
        f1 = Path(tmp.name) / "latest.log"
        f1.write_text(OOM_TEXT, encoding="utf-8")
        cr_dir = Path(tmp.name) / "crash-reports"
        cr_dir.mkdir()
        (cr_dir / "crash-2026-12-08.txt").write_text(MIXIN_TEXT, encoding="utf-8")

        mime = QtCore.QMimeData()
        mime.setUrls([QtCore.QUrl.fromLocalFile(str(f1)),
                      QtCore.QUrl.fromLocalFile(str(cr_dir))])
        pos = QtCore.QPointF(10, 10)
        ev = QtGui.QDropEvent(
            pos, QtCore.Qt.CopyAction, mime,
            QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)
        self.win.dropEvent(ev)
        self.assertTrue(ev.isAccepted())
        self.assertEqual(len(self.win.custom_files), 2)
        self.win.start_analysis()
        self.assertTrue(pump_until(lambda: not self.win._busy, 30))
        titles = [c.title_label.text() for c in self.win.cards]
        self.assertIn("OutOfMemoryError", titles)
        self.assertIn("MixinApply", titles)

    def test_复制诊断报告为纯文本(self):
        from ui.qt_main.crash_page import format_plain_report
        tmp, root = make_instance(OOM_TEXT, ALC_TEXT)
        self.addCleanup(tmp.cleanup)
        self.assertFalse(self.win.copy_report_btn.isEnabled())
        self._analyse(root)
        self.assertTrue(self.win.copy_report_btn.isEnabled())
        self.win.copy_report_btn.click()
        cb_text = QtWidgets.QApplication.clipboard().text()
        self.assertIn("Minecraft 崩溃诊断报告", cb_text)
        self.assertIn("【大白话速览】", cb_text)
        self.assertIn("[大白话]", cb_text)
        self.assertIn("[专业详情]", cb_text)
        self.assertIn("OutOfMemoryError", cb_text)
        self.assertNotIn("<strong>", cb_text)
        self.assertIn("AlLibAlcCleanup", format_plain_report(self.win._last_payload))

    def test_一键复制完整报告或单独复制当前卡片(self):
        tmp, root = make_instance(OOM_TEXT, ALC_TEXT)
        self.addCleanup(tmp.cleanup)
        w = self.win
        w.resize(660, 460)
        w.show()
        cards = self._analyse(root)
        self.assertIn("一键复制", w.copy_report_btn.text())
        self.assertLess(w.copy_report_btn.geometry().bottom(), w.scroll.y())
        self.assertEqual(w.copy_report_btn.shortcut().toString(), "Ctrl+Shift+C")
        clipboard = APP.clipboard()
        status = w.status_label.text()
        w.overview_card.copy_btn.click()
        self.assertIn("大白话总览", clipboard.text())
        self.assertNotIn("[专业详情]", clipboard.text())
        second = cards[1]
        second.copy_btn.click()
        one = clipboard.text()
        self.assertIn("OutOfMemoryError", one)
        self.assertIn("latest.log", one)
        self.assertNotIn("AlLibAlcCleanup", one)
        self.assertNotIn("hs_err_pid123.log", one)
        self.assertNotIn("<strong>", one)
        self.assertNotIn(str(root), one)
        self.assertIn("[大白话]", one)
        self.assertIn("[专业详情]", one)
        self.assertIn("已复制", w.copy_feedback.text())
        self.assertEqual(w.status_label.text(), status)
        w.set_display_mode("plain")
        second.copy_btn.click()
        self.assertIn("[大白话]", clipboard.text())
        self.assertNotIn("[专业详情]", clipboard.text())
        w.set_display_mode("tech")
        second.copy_btn.click()
        self.assertNotIn("[大白话]", clipboard.text())
        self.assertIn("[专业详情]", clipboard.text())
        w.copy_report_btn.click()
        self.assertIn("AlLibAlcCleanup", clipboard.text())
        self.assertIn("[大白话]", clipboard.text())
        self.assertNotIn(str(root), clipboard.text())
        w.start_analysis()
        self.assertFalse(w.copy_report_btn.isEnabled())
        self.assertFalse(w.copy_feedback.text())
        self.assertTrue(pump_until(lambda: not w._busy, 30))

    def test_剪贴板不可用不误报成功(self):
        tmp, root = make_instance(QUIET_TEXT)
        self.addCleanup(tmp.cleanup)
        w = self.win
        self._analyse(root)
        w.copy_report_btn.click()
        self.assertIn("没有命中任何已知原因", APP.clipboard().text())
        for clipboard in (None, mock.Mock(), mock.Mock(setText=mock.Mock(side_effect=RuntimeError))):
            with mock.patch.object(QtWidgets.QApplication, "clipboard", return_value=clipboard):
                w.copy_report_btn.click()
                self.assertIn("复制失败", w.copy_feedback.text())
        w.copy_report_btn.click()
        self.assertIn("已复制", w.copy_feedback.text())

    def test_英文报告保留异常符号且不泄露路径(self):
        from ui.qt_main.crash_page import format_plain_report
        i18n.set_language_qt("en")
        self.addCleanup(i18n.uninstall)
        i18n.install_qt()
        report = format_plain_report({
            "logs": 1, "env": {"mc_version": "1.20.1", "mod_root": "/private/mods"},
            "findings": [{"title": "Failed", "message": "<strong>Mod</strong><br>Foo.<init> &amp; Bar",
                          "logs": ["latest.log"]}],
        })
        self.assertIn("Minecraft Crash Report", report)
        self.assertIn("Mod\n", report)
        self.assertIn("Foo.<init> & Bar", report)
        self.assertNotIn("/private", report)
        self.assertNotIn("<strong>", report)
        self.assertNotIn("日志", report)

    def test_大白话总览与三态视图切换(self):
        tmp, root = make_instance(OOM_TEXT, ALC_TEXT)
        self.addCleanup(tmp.cleanup)
        cards = self._analyse(root)
        self.assertEqual(len(cards), 2)
        self.assertIsNotNone(self.win.overview_card)
        self.assertFalse(self.win.overview_card.isHidden())
        self.assertIn("大白话总览", self.win.overview_card.title_label.text())

        # 默认 both：大白话区和专业详情同时可见
        first = cards[0]
        self.assertEqual(self.win.display_mode, "both")
        self.assertFalse(first.plain_box.isHidden())
        self.assertFalse(first.tech_header_label.isHidden())
        self.assertFalse(first.body_label.isHidden())
        self.assertIn("大白话", first.plain_title_label.text())

        # 点一次切到 plain（仅大白话）：隐藏专业详情，保留大白话与总览
        self.win.mode_btn.click()
        self.assertEqual(self.win.display_mode, "plain")
        self.assertFalse(self.win.overview_card.isHidden())
        self.assertFalse(first.plain_box.isHidden())
        self.assertTrue(first.tech_header_label.isHidden())
        self.assertTrue(first.body_label.isHidden())

        # 再点一次切到 tech（仅专业详情）：隐藏总览与大白话区，显示专业详情
        self.win.mode_btn.click()
        self.assertEqual(self.win.display_mode, "tech")
        self.assertTrue(self.win.overview_card.isHidden())
        self.assertTrue(first.plain_box.isHidden())
        self.assertTrue(first.tech_header_label.isHidden())
        self.assertFalse(first.body_label.isHidden())

        # 第三次回到 both
        self.win.mode_btn.click()
        self.assertEqual(self.win.display_mode, "both")
        self.assertFalse(self.win.overview_card.isHidden())
        self.assertFalse(first.plain_box.isHidden())
        self.assertFalse(first.body_label.isHidden())


class MainWindowEntryTests(unittest.TestCase):
    """主界面上的两个入口：顶栏「🩺 崩溃诊断」+ 源路径卡里的小链接。"""

    def setUp(self):
        from ui.qt_main.window import QtMainWindow
        self.w = QtMainWindow()
        self.w.show()
        pump(30)

    def tearDown(self):
        win = getattr(self.w, "_crash_win", None)
        if win is not None:
            try:
                win.wait_for_worker(20000)
                win.close()
                win.deleteLater()
            except RuntimeError:
                pass
        self.w._migration_running = False
        self.w.hide()
        self.w._close_session_log()
        self.w.deleteLater()
        pump(30)
        i18n.set_language_qt("zh")

    def test_顶栏按钮打开单例窗口(self):
        from ui.qt_main.crash_page import CrashWindow
        self.w.source_path = ""
        self.w.source_edit.setText("")
        self.w.crash_btn.click()
        pump(30)
        first = self.w._crash_win
        self.assertIsInstance(first, CrashWindow)
        self.assertTrue(first.isVisible())
        self.assertIn("崩溃诊断", first.windowTitle())
        self.assertEqual(first.path_edit.text(), "")
        # 再点一次：复用同一个窗口，并把当前源路径带进去
        # （clicked 自带的 checked=False 不能被当成 instance_dir —— 踩过）
        tmp, root = make_instance(with_logs=False)
        self.addCleanup(tmp.cleanup)
        self.w.source_edit.setText(str(root))
        pump(20)
        self.w.crash_btn.click()
        pump(30)
        self.assertIs(self.w._crash_win, first)
        self.assertEqual(first.path_edit.text(), str(root))

    def test_源路径卡里的小链接(self):
        tmp, root = make_instance(with_logs=False)
        self.addCleanup(tmp.cleanup)
        self.w.source_path = ""
        self.w.source_edit.setText("")
        pump(10)
        link = self.w.crash_link
        self.assertIsNotNone(link)
        self.assertTrue(self.w._src_card.isAncestorOf(link))   # 链接在路径卡里面
        self.assertFalse(link.isEnabled())                      # 没填路径 → 置灰
        self.assertIn("先选择旧版整合包路径", link.toolTip())
        # 只包住文字本身，不撑满整张路径卡宽度（点右边空白不应命中按钮）
        self.assertLess(link.width(), self.w._src_card.width() // 2)

        self.w.source_edit.setText(str(root))                   # 填了路径 → 可点
        pump(20)
        self.assertTrue(link.isEnabled())
        link.click()
        pump(30)
        self.assertIsNotNone(self.w._crash_win)
        self.assertEqual(self.w._crash_win.path_edit.text(), str(root))

    def test_目标路径卡也有小链接且只包文字(self):
        tmp, root = make_instance(with_logs=False)
        self.addCleanup(tmp.cleanup)
        self.w.target_path = ""
        self.w.target_edit.setText("")
        pump(10)
        link = self.w.target_crash_link
        self.assertIsNotNone(link)
        self.assertTrue(self.w._tgt_card.isAncestorOf(link))
        self.assertFalse(link.isEnabled())
        self.assertIn("先选择新版整合包路径", link.toolTip())
        self.assertLess(link.width(), self.w._tgt_card.width() // 2)

        self.w.target_edit.setText(str(root))
        pump(20)
        self.assertTrue(link.isEnabled())
        link.click()
        pump(30)
        self.assertIsNotNone(self.w._crash_win)
        self.assertEqual(self.w._crash_win.path_edit.text(), str(root))

    def test_request_quit_等待崩溃分析线程收尾(self):
        self.w.crash_btn.click()
        pump(20)
        cw = self.w._crash_win
        self.assertIsNotNone(cw)
        with mock.patch.object(cw, "wait_all_workers") as wait_all, \
                mock.patch.object(self.w, "save_config"), \
                mock.patch.object(QtWidgets.QApplication.instance(), "quit"):
            self.w.request_quit()
        wait_all.assert_called_once()


class LogFolderButtonTests(unittest.TestCase):
    """底部「📂 打开日志文件夹」+ 模块级 logs_folder。

    布局定义在 core/crash_analyser/logs.py，这里锁的是界面这一层跟它保持一致：
    <实例>/logs → <实例>/.minecraft/logs，都没有就退到实例根目录并说明原因。
    os.startfile 全程替换掉 —— 测试里绝不能真弹资源管理器。
    """

    def setUp(self):
        from ui.qt_main import crash_page
        self.page = crash_page
        i18n.set_language_qt("zh")
        self.win = crash_page.CrashWindow(None, LIGHT_THEME)
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        try:
            self.win.close()
            self.win.deleteLater()
        except RuntimeError:
            pass
        pump(20)
        i18n.set_language_qt("zh")

    def _instance(self, logs=True, dot_logs=False):
        """只要目录结构够 logs_folder 判断就行（不走 instance_check）。"""
        tmp = tempfile.TemporaryDirectory(prefix="mctool-crash-logs-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        if logs:
            (root / "logs").mkdir()
        if dot_logs:
            (root / ".minecraft" / "logs").mkdir(parents=True)
        return root

    # ---------------- logs_folder ----------------
    def test_logs_folder_优先实例下的logs(self):
        root = self._instance(logs=True, dot_logs=True)
        self.assertEqual(self.page.logs_folder(str(root)), root / "logs")

    def test_logs_folder_退到点minecraft下的logs(self):
        root = self._instance(logs=False, dot_logs=True)
        self.assertEqual(self.page.logs_folder(str(root)), root / ".minecraft" / "logs")

    def test_logs_folder_都没有返回None(self):
        root = self._instance(logs=False)
        self.assertIsNone(self.page.logs_folder(str(root)))

    def test_logs_folder_空串与不存在目录返回None(self):
        self.assertIsNone(self.page.logs_folder(""))
        self.assertIsNone(self.page.logs_folder("   "))
        self.assertIsNone(self.page.logs_folder(None))
        missing = Path(tempfile.gettempdir()) / "mctool-不存在的实例目录-xyz"
        self.assertIsNone(self.page.logs_folder(str(missing)))

    def test_logs_folder_空串不能返回当前目录(self):
        """Path("") 就是 Path(".")：先判空串，否则 cwd 里有 logs/ 时会被当成实例。"""
        tmp = tempfile.TemporaryDirectory(prefix="mctool-crash-cwd-")
        self.addCleanup(tmp.cleanup)
        (Path(tmp.name) / "logs").mkdir()
        old = os.getcwd()
        os.chdir(tmp.name)
        self.addCleanup(os.chdir, old)
        self.assertIsNone(self.page.logs_folder(""))

    # ---------------- 按钮可用性 ----------------
    def test_按钮初始置灰_填了路径后自动可点(self):
        self.assertEqual(self.win.path_edit.text(), "")
        self.assertFalse(self.win.open_logs_btn.isEnabled())
        self.assertIn("先选择", self.win.open_logs_btn.toolTip())

        root = self._instance()
        self.win.set_instance_dir(str(root))
        pump(10)
        self.assertTrue(self.win.open_logs_btn.isEnabled())
        self.assertNotIn("先选择", self.win.open_logs_btn.toolTip())
        # 和主界面「执行日志」那颗按钮区分开
        self.assertIn("执行日志", self.win.open_logs_btn.toolTip())

    def test_清空路径后又置灰(self):
        root = self._instance()
        self.win.set_instance_dir(str(root))
        self.assertTrue(self.win.open_logs_btn.isEnabled())
        self.win.path_edit.setText("")
        pump(10)
        self.assertFalse(self.win.open_logs_btn.isEnabled())

    def test_分析中按钮仍然可点(self):
        """它只读：分析时正是用户想翻日志的时候，不能跟着 analyse_btn 一起禁用。"""
        root = self._instance()
        self.win.set_instance_dir(str(root))
        self.win._set_busy(True)                 # 走真实入口，别只改标志位
        try:
            self.assertTrue(self.win.open_logs_btn.isEnabled())
            with mock.patch("os.startfile", create=True) as startfile:
                self.win.open_logs_btn.click()
            startfile.assert_called_once()
        finally:
            self.win._set_busy(False)

    # ---------------- 点击 ----------------
    def test_点按钮打开实例的logs目录(self):
        root = self._instance()
        self.win.set_instance_dir(str(root))
        with mock.patch("os.startfile", create=True) as startfile:
            self.win.open_logs_btn.click()
        startfile.assert_called_once()
        self.assertEqual(Path(startfile.call_args[0][0]), root / "logs")

    def test_没有logs时打开实例根目录并提示(self):
        root = self._instance(logs=False)
        self.win.set_instance_dir(str(root))
        with mock.patch("os.startfile", create=True) as startfile:
            self.win.open_logs_btn.click()
        startfile.assert_called_once()
        self.assertEqual(Path(startfile.call_args[0][0]), root)
        text = self.win.status_label.text()
        self.assertIn("日志文件夹还没生成", text)
        self.assertIn(str(root), text)

    def test_目录不存在时弹warning(self):
        missing = Path(tempfile.gettempdir()) / "mctool-不存在的实例-xyz"
        self.win.set_instance_dir(str(missing))
        with mock.patch("os.startfile", create=True) as startfile, \
                mock.patch.object(QtWidgets.QMessageBox, "warning") as warning:
            self.win.open_logs_btn.click()
        startfile.assert_not_called()
        warning.assert_called_once()
        self.assertIn("目录不存在", warning.call_args[0][2])
        self.assertIn(str(missing), warning.call_args[0][2])

    def test_打开失败弹critical且不往外抛(self):
        root = self._instance()
        self.win.set_instance_dir(str(root))
        with mock.patch("os.startfile", create=True,
                        side_effect=OSError("拒绝访问")) as startfile, \
                mock.patch.object(QtWidgets.QMessageBox, "critical") as critical:
            self.win.open_logs_btn.click()          # 异常不许漏到事件循环
        self.assertTrue(startfile.called)
        critical.assert_called_once()
        self.assertIn("无法打开文件夹", critical.call_args[0][2])
        self.assertIn("拒绝访问", critical.call_args[0][2])

    def test_路径为空时什么也不做(self):
        with mock.patch("os.startfile", create=True) as startfile, \
                mock.patch.object(QtWidgets.QMessageBox, "warning") as warning:
            self.win.open_logs_btn.click()          # 置灰的按钮本来就点不动
            self.win._open_logs_folder()            # 直接调也不许有动作
        startfile.assert_not_called()
        warning.assert_not_called()

    def test_独立子进程分析与进程内分析结论一致且失败可回退(self):
        """崩溃分析优先走独立子进程隔离 GIL，结果与进程内一致；子进程异常时自动回退进程内。"""
        from ui.qt_main import crash_page

        tmp, root = make_instance(with_logs=True, log_text=OOM_TEXT)
        self.addCleanup(tmp.cleanup)

        resp = crash_page._run_analysis_in_subprocess(str(root), "zh", [])
        self.assertIsNotNone(resp)
        self.assertTrue(resp["ok"], resp)
        sub_payload = resp["payload"]
        inproc_payload = crash_page.run_analysis_payload(str(root), "zh", [])
        self.assertEqual(sub_payload["logs"], inproc_payload["logs"])
        self.assertEqual(
            [f["title"] for f in sub_payload["findings"]],
            [f["title"] for f in inproc_payload["findings"]],
        )

        # 子进程拉起失败时，CrashWorker 必须自动回退到进程内并照常返回结果
        got = []
        with mock.patch.object(crash_page, "_run_analysis_in_subprocess", return_value=None):
            worker = crash_page.CrashWorker(str(root), "zh")
            worker.finished.connect(got.append)
            worker.run()
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["logs"], inproc_payload["logs"])


if __name__ == "__main__":
    unittest.main()
