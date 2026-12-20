"""独立 Qt Quick 原型的交互测试。用软件后端验证行为，GPU 性能另跑 --benchmark。"""
import json
import os
from pathlib import Path
import unittest
import zipfile

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_QUICK_BACKEND"] = "software"
os.environ["MCTOOL_LANG"] = "zh"

from _testcfg import use_temp_config

CFG = use_temp_config("mctool-quick-")
from PySide6.QtTest import QTest
from PySide6.QtCore import QPoint, Qt
import qt_quick_cards as proto

APP = proto.W.QApplication.instance() or proto.W.QApplication([])


class QuickTests(unittest.TestCase):
    def setUp(self):
        self.view = proto.quick(proto.demo(), proto.DARK_THEME)
        self.addCleanup(self.view.deleteLater)
        self.addCleanup(self.view.close)
        self.view.show()
        proto.wait(80)
        self.root = self.view.rootObject()
        self.point = QPoint(80, 108)

    def offset(self):
        return self.root.property("offset")

    def test_wheel_response(self):
        # 按动画时间检查起步和收尾，避免把测试机的调度抖动当成回归。
        def position(ms):
            return self.root.wheelProgress(ms / 1000) * proto.WHEEL_STEP

        self.assertEqual(position(0), 0)
        self.assertGreater(position(14), 6)
        self.assertAlmostEqual(position(42), 35)
        self.assertAlmostEqual(position(84), 70)
        self.assertAlmostEqual(position(160), 70)
        for ms in range(14):
            step = position(ms + 1) - position(ms)
            tail = position(ms + 71) - position(ms + 70)
            self.assertGreaterEqual(min(step, tail), 0)
            self.assertAlmostEqual(step + tail, proto.WHEEL_STEP / 70)

    def test_wheel(self):
        proto.wheel(self.view)
        proto.wait(320)
        self.assertAlmostEqual(self.offset(), 70)
        proto.wheel(self.view, -60)
        proto.wheel(self.view, -120)
        proto.wait(320)
        self.assertAlmostEqual(self.offset(), 175)
        proto.wheel(self.view, 0, 21)
        self.assertAlmostEqual(self.offset(), 154)
        proto.wheel(self.view, 0, 999)
        self.assertEqual(self.offset(), 0)
        proto.wheel(self.view, 0, -100000)
        proto.wait(100)
        self.assertAlmostEqual(self.offset(), 600 * 78 - 588)

    def test_immediate_start_once(self):
        proto.wheel(self.view)
        first = self.offset()
        self.assertGreater(first, 0)
        self.assertLessEqual(first, 5)
        proto.wheel(self.view)
        self.assertAlmostEqual(self.offset(), first)
        proto.wait(320)
        self.assertAlmostEqual(self.offset(), 140)
        proto.wheel(self.view, -240)
        self.assertAlmostEqual(self.offset(), 140 + first)
        proto.wait(320)
        self.assertAlmostEqual(self.offset(), 280)

    def test_interrupt_and_reverse(self):
        self.assertAlmostEqual(self.root.property("refreshHz"), self.view.screen().refreshRate())
        proto.wheel(self.view, 0, -260)
        proto.wheel(self.view)
        lead = self.offset() - 260
        proto.wheel(self.view, 120)
        self.assertAlmostEqual(self.offset(), 260)
        proto.wait(320)
        self.assertAlmostEqual(self.offset(), 190 + lead)
        proto.wheel(self.view)
        interrupted = self.offset()
        proto.wheel(self.view, 0, -7)
        proto.wait(320)
        self.assertAlmostEqual(self.offset(), interrupted + 7)

    def test_detail(self):
        proto.wheel(self.view, 0, -780)
        proto.wait(100)
        QTest.mouseClick(self.view, Qt.LeftButton, Qt.NoModifier, self.point)
        self.assertTrue(self.view.cards.store.at(10).checked)
        QTest.mouseClick(self.view, Qt.RightButton, Qt.NoModifier, self.point)
        proto.wait(300)
        self.assertTrue(self.root.property("expanded"))
        model = self.view.cards
        model.store.at(10).version = "2.0"
        model.dataChanged.emit(model.index(10), model.index(10), [model.Card])
        self.assertEqual(self.root.property("detail")["version"], "2.0")
        QTest.keyClick(self.view, Qt.Key_Escape)
        proto.wait(300)
        self.assertFalse(self.root.property("expanded"))
        self.assertAlmostEqual(self.offset(), 780)
        QTest.mouseDClick(self.view, Qt.LeftButton, Qt.NoModifier, self.point)
        self.assertTrue(self.root.property("expanded"))
        self.assertTrue(self.view.cards.store.at(10).checked)

    def test_search(self):
        model = self.view.cards
        model.toggle(501)
        proto.wheel(self.view, 0, -2000)
        field = self.root.findChild(proto.C.QObject, "search")
        field.setProperty("text", "0501")
        proto.wait(80)
        self.assertEqual(self.offset(), 0)
        self.assertEqual(model.rowCount(), 1)
        self.assertTrue(model.data(model.index(0), model.Card)["checked"])
        field.setProperty("text", "nothing")
        self.assertEqual(model.rowCount(), 0)
        field.setProperty("text", "")
        self.assertEqual(model.selected, 1)
        self.assertEqual(model.rowCount(), 600)

    def test_local_jar(self):
        jar = Path(CFG).parent / "sample.jar"
        with zipfile.ZipFile(jar, "w") as archive:
            archive.writestr("fabric.mod.json", json.dumps(dict(
                schemaVersion=1, id="sample", name="Sample", version="1.2.3")))
        before = jar.read_bytes()
        store = proto.big.Store([str(jar)], True, "", False)
        model = proto.Cards(store)
        changes = []
        model.dataChanged.connect(lambda *args: changes.append(args[0].row()))
        store.scan_all()
        for _ in range(100):
            if not store.scanning:
                break
            proto.wait(20)
        self.assertFalse(store.scanning)
        self.assertIn(0, changes)
        self.assertEqual(model.data(model.index(0), model.Card)["version"], "1.2.3")
        self.assertEqual(before, jar.read_bytes())


if __name__ == "__main__":
    unittest.main()
