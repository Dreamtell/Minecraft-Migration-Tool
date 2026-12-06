# tools/test_fx_level.py
"""「特效强度」4 档（utils/fx.py）的测试。

覆盖：档位归一化、预设表、派生键、配置读写与老配置兼容、
毫秒缩放、Qt 设置窗的分段控件↔档位映射（改完即落地）、Tk 设置窗的落地逻辑、
吐司/浮标在「关闭」档的行为、闪屏在「关闭」档的 0 粒子。
"""
import os
import subprocess
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
PRODUCT = ROOT / "Minecraft迁移工具"
sys.path.insert(0, str(PRODUCT))

from _testcfg import install_qt_autorelease  # noqa: E402
install_qt_autorelease()        # 本文件建 QApplication；以后加主窗用例也不会漏窗口

from PySide6 import QtCore, QtWidgets  # noqa: E402

from utils import fx  # noqa: E402

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class FxPresetTests(unittest.TestCase):
    def tearDown(self):
        fx.set_level(fx.DEFAULT)

    def test_normalize_accepts_levels_numbers_and_garbage(self):
        self.assertEqual(fx.normalize("off"), "off")
        self.assertEqual(fx.normalize("LIGHT"), "light")
        self.assertEqual(fx.normalize(" full "), "full")
        for i, lv in enumerate(fx.LEVELS):
            self.assertEqual(fx.normalize(i), lv)
            self.assertEqual(fx.normalize(str(i)), lv)
        for bad in (None, "", "turbo", 99, object()):
            self.assertEqual(fx.normalize(bad), fx.DEFAULT)

    def test_presets_get_monotonically_stronger(self):
        anims = [fx.PRESETS[lv]["anim"] for lv in fx.LEVELS]
        parts = [fx.PRESETS[lv]["particle"] for lv in fx.LEVELS]
        self.assertEqual(anims, sorted(anims))
        self.assertEqual(parts, sorted(parts))
        self.assertEqual(anims[0], 0.0)
        self.assertEqual(parts[0], 0.0)
        self.assertLess(anims[0], anims[-1])
        self.assertLess(parts[0], parts[-1])

    def test_off_disables_every_effect(self):
        p = fx.preset("off")
        self.assertFalse(p["splash"])
        self.assertFalse(p["edge_fx"])
        self.assertEqual(p["toast"], 0)
        # 翻转手感不属于特效强度，档位里不该再有 feel
        self.assertNotIn("feel", p)
        self.assertEqual(fx.PRESETS["off"]["particle"], 0.0)

    def test_derived_keys_match_preset(self):
        for lv in fx.LEVELS:
            d = fx.derived(lv)
            p = fx.preset(lv)
            self.assertEqual(d["fx_level"], lv)
            self.assertEqual(d["splash"], p["splash"])
            self.assertEqual(d["float_edge_fx"], p["edge_fx"])
            self.assertNotIn("start_btn_feel", d)

    def test_apply_to_writes_into_config(self):
        cfg = {"theme": "dark", "start_btn_feel": "crisp"}
        fx.apply_to(cfg, "full")
        self.assertEqual(cfg["theme"], "dark")
        self.assertEqual(cfg["fx_level"], "full")
        self.assertTrue(cfg["splash"])
        # 翻面手感是独立设置，拨档位不许覆盖它
        self.assertEqual(cfg["start_btn_feel"], "crisp")

    def test_legacy_config_without_level_is_untouched(self):
        cfg = {"splash": False, "start_btn_feel": "crisp", "float_edge_fx": False}
        out = fx.from_config(cfg)
        self.assertNotIn("fx_level", out)
        self.assertFalse(out["splash"])
        self.assertEqual(out["start_btn_feel"], "crisp")

    def test_from_config_rederives_when_level_present(self):
        out = fx.from_config({"fx_level": "off", "splash": True})
        self.assertFalse(out["splash"])
        self.assertFalse(out["float_edge_fx"])

    def test_ms_scaling(self):
        fx.set_level("off")
        self.assertEqual(fx.ms(160), 1)          # 关闭档 = 立刻
        fx.set_level("standard")
        self.assertEqual(fx.ms(160), 160)
        fx.set_level("full")
        self.assertGreater(fx.ms(160), 160)
        fx.set_level("light")
        self.assertLess(fx.ms(160), 160)

    def test_bootstrap_reads_config_and_defaults(self):
        self.assertEqual(fx.bootstrap({"fx_level": "light"}), "light")
        self.assertEqual(fx.current(), "light")
        self.assertEqual(fx.bootstrap({}), fx.DEFAULT)
        self.assertEqual(fx.bootstrap(None), fx.DEFAULT)


class _RecordingHost(QtWidgets.QWidget):
    """设置窗的 parent：只记录每一次「改了就落地」的调用。"""

    def __init__(self):
        super().__init__()
        self.calls = []

    def _apply_settings(self, values, silent=False):
        self.calls.append((dict(values), silent))


class QtSettingsFxTests(unittest.TestCase):
    """设置窗：特效强度分段控件 4 档 ↔ 派生键；改动立即落地。"""

    def setUp(self):
        self._old = fx.current()
        from ui.qt_main.settings import SettingsDialog
        self.Dialog = SettingsDialog

    def tearDown(self):
        fx.set_level(self._old)

    def _dialog(self, parent=None, **cfg):
        dlg = self.Dialog(parent, dict({"theme": "dark"}, **cfg))
        dlg.show()
        APP.processEvents()
        return dlg

    def test_dialog_has_four_stop_slider_starting_at_level(self):
        """原意：档位控件正好有 len(LEVELS) 个停靠点，且按配置的档位开始。"""
        dlg = self._dialog(fx_level="light")
        levels = [item[1] for item in dlg.fx_seg.items()]
        self.assertEqual(len(levels), len(fx.LEVELS))
        self.assertEqual(levels, list(fx.LEVELS))       # 没有多出来的中间档
        self.assertEqual(dlg.fx_seg.value(), "light")   # 从配置里那一档开始
        dlg.close()

    def test_values_map_each_level_to_derived_keys(self):
        """原意：拨到每一档，values() 都给该档派生出的三个键。"""
        dlg = self._dialog(fx_level="standard")
        for lv in fx.LEVELS:
            dlg.fx_seg.setValue(lv, emit=True)
            APP.processEvents()
            vals = dlg.values()
            p = fx.preset(lv)
            self.assertEqual(vals["fx_level"], lv)
            self.assertEqual(vals["splash"], p["splash"])
            self.assertEqual(vals["float_edge_fx"], p["edge_fx"])
            self.assertEqual(vals["start_btn_feel"], "standard")   # 不随档位变
        dlg.close()

    def test_slider_snaps_between_levels(self):
        """原意：中间位置不会得到「半档」，总会落到某一个确定档位。

        分段控件没有连续值，等价契约是：任意点击位置（包括两段交界处）
        都解析成恰好四个档位之一，且落在哪一段就选中哪一档。
        """
        from PySide6.QtTest import QTest

        dlg = self._dialog(fx_level="full")
        seg = dlg.fx_seg
        seg_w = seg._seg_w()
        for idx, lv in enumerate(fx.LEVELS):
            for frac in (0.04, 0.5, 0.96):              # 段内与交界附近的 x
                x = int(2 + seg_w * (idx + frac))
                QTest.mouseClick(seg, QtCore.Qt.LeftButton,
                                 QtCore.Qt.NoModifier,
                                 QtCore.QPoint(x, seg.height() // 2))
                APP.processEvents()
                got = dlg.values()["fx_level"]
                self.assertIn(got, fx.LEVELS)            # 永远不是中间值
                self.assertEqual(got, lv)                # 点在哪段就是哪档
        dlg.close()

    def test_dialog_does_not_touch_cache_until_applied(self):
        """原意：「没点应用之前什么都不变」。

        新契约没有确定/取消：改一下就立即按 silent=True 交给主窗口落地。
        等价断言：仅打开设置窗不落地、不碰缓存；一次改动恰好落地一次；
        关掉窗口不会补落一次（不存在「取消」这回事）。
        """
        fx.set_level("standard")
        host = _RecordingHost()
        host.show()
        dlg = self._dialog(host, fx_level="off")
        self.assertEqual(host.calls, [])                 # 打开窗口本身不改设置
        self.assertEqual(fx.current(), "standard")       # 缓存也没被动

        dlg.fx_seg.setValue("full", emit=True)
        APP.processEvents()
        self.assertEqual(len(host.calls), 1)             # 一次改动 = 一次落地
        vals, silent = host.calls[0]
        self.assertTrue(silent)
        self.assertEqual(vals["fx_level"], "full")
        self.assertEqual(vals["splash"], fx.preset("full")["splash"])
        self.assertEqual(vals["start_btn_feel"], "standard")

        texts = {b.text() for b in dlg.findChildren(QtWidgets.QPushButton)}
        self.assertFalse(texts & {"确定", "取消", "OK", "Cancel"})

        dlg.close()
        APP.processEvents()
        self.assertEqual(len(host.calls), 1)             # 关闭时不再补落地
        host.close()


class TkSettingsFxTests(unittest.TestCase):
    """Tk 设置窗：选档位后派生值落到实例上并立即存盘。"""

    def setUp(self):
        self._old = fx.current()
        from ui.mw_settings import SettingsMixin

        class _Var:
            def __init__(self, v=""):
                self.v = v

            def set(self, v):
                self.v = v

            def get(self):
                return self.v

        class _Stub(SettingsMixin):
            def __init__(self):
                self.settings_fx_var = _Var()
                self.start_btn_feel = _Var("standard")
                self.splash_enabled = True
                self.float_edge_fx = True
                self.fx_level = fx.DEFAULT
                self.saved = 0
                self.toasts = []

            def save_config(self):
                self.saved += 1

            def toast(self, text, level="info", **kw):
                self.toasts.append(text)

            def set_float_edge_fx(self, on):
                self.float_edge_fx = bool(on)

        self._Stub = _Stub

    def tearDown(self):
        fx.set_level(self._old)

    def test_each_level_updates_instance_and_saves(self):
        for lv in fx.LEVELS:
            stub = self._Stub()
            stub.start_btn_feel.set("standard")
            stub._set_fx_level(lv)
            p = fx.preset(lv)
            self.assertEqual(stub.fx_level, lv)
            self.assertEqual(stub.splash_enabled, p["splash"])
            self.assertEqual(stub.float_edge_fx, p["edge_fx"])
            self.assertEqual(stub.start_btn_feel.get(), "standard")   # 翻面手感不被档位改动
            self.assertEqual(stub.settings_fx_var.get(), lv)
            self.assertEqual(stub.saved, 1)
            self.assertEqual(fx.current(), lv)

    def test_bad_level_falls_back_to_default(self):
        stub = self._Stub()
        stub._set_fx_level("nonsense")
        self.assertEqual(stub.fx_level, fx.DEFAULT)


class EffectBehaviourTests(unittest.TestCase):
    """关闭档：吐司直接出现、浮标光带不画、闪屏 0 粒子。"""

    def setUp(self):
        self._old = fx.current()

    def tearDown(self):
        fx.set_level(self._old)

    def test_toast_appears_without_animation_when_off(self):
        from ui.qt_main.toast import ToastHost

        host_parent = QtWidgets.QWidget()
        host_parent.resize(500, 400)
        host_parent.show()
        host = ToastHost(host_parent)
        fx.set_level("off")
        card = host.show("直接出现", level="ok")
        APP.processEvents()
        self.assertIsNotNone(card)
        self.assertEqual(card.opacity, 1.0)
        self.assertFalse(host._timer.isActive())
        host.clear()
        host_parent.close()

    def test_toast_animates_when_standard(self):
        from ui.qt_main.toast import ToastHost

        host_parent = QtWidgets.QWidget()
        host_parent.resize(500, 400)
        host_parent.show()
        host = ToastHost(host_parent)
        fx.set_level("standard")
        card = host.show("淡入", level="ok")
        APP.processEvents()
        self.assertLess(card.opacity, 1.0)
        host.clear()
        host_parent.close()

    def test_float_glow_skipped_when_off(self):
        from ui.qt_main.net_float import _EdgeGlow

        host = QtWidgets.QWidget()
        host.resize(400, 300)
        host.show()
        glow = _EdgeGlow(host)
        fx.set_level("off")
        glow.show_on("right", QtCore.QPoint(200, 150))
        self.assertFalse(glow.isVisible())
        fx.set_level("standard")
        glow.show_on("right", QtCore.QPoint(200, 150))
        self.assertTrue(glow.isVisible())
        self.assertGreater(len(glow._parts), 0)
        glow.hide()
        host.close()

    def test_splash_has_no_particles_and_short_pop_when_off(self):
        cfg = Path(__file__).resolve().parents[1] / "_dctest" / "fx_off_config.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text('{"fx_level": "off"}', encoding="utf-8")
        code = (
            "import sys; sys.path.insert(0, r'%s');"
            "import ui.splash as s;"
            "print(s._PARTICLES, round(s._POP_SEC, 3), round(s._OUT_SEC, 3))"
            % str(PRODUCT)
        )
        env = dict(os.environ, MCTOOL_CONFIG=str(cfg), PYTHONIOENCODING="utf-8")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True,
                             text=True, env=env, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        parts, pop, out_sec = out.stdout.split()
        self.assertEqual(int(parts), 0)
        self.assertLessEqual(float(pop), 0.1)
        self.assertLessEqual(float(out_sec), 0.1)

    def test_splash_full_is_slower_than_standard(self):
        cfg = Path(__file__).resolve().parents[1] / "_dctest" / "fx_full_config.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text('{"fx_level": "full"}', encoding="utf-8")
        code = (
            "import sys; sys.path.insert(0, r'%s');"
            "import ui.splash as s;"
            "print(s._PARTICLES, round(s._POP_SEC, 3))"
            % str(PRODUCT)
        )
        env = dict(os.environ, MCTOOL_CONFIG=str(cfg), PYTHONIOENCODING="utf-8")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True,
                             text=True, env=env, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        parts, pop = out.stdout.split()
        self.assertGreater(int(parts), 22)      # 全开档粒子更多
        self.assertGreater(float(pop), 0.30)    # 弹出更慢


if __name__ == "__main__":
    unittest.main(verbosity=2)
