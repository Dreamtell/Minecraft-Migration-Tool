# -*- coding: utf-8 -*-
"""配置键契约：用 AST 检查主窗口 save_config 和各处赋值，无须创建窗口。

历史教训（这组用例的由来）：
    只对账 `save_config` 里的**字面量**是不够的。`ui/qt_main/history.py:149`
    在回滚对话框里直接写 `window.config["rollback_parts_remember"]`，落在
    `save_config` 函数体之外 —— 字面量对账全绿，那个开关照样永远存不进去。
    所以这里额外扫全包所有 `config[...] = ...` 赋值。
"""
import ast
import json
import sys
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parents[1] / "Minecraft迁移工具"
sys.path.insert(0, str(PKG))

from _testcfg import use_temp_config  # noqa: E402
from core import config_schema  # noqa: E402
from utils.config import load_raw_config, save_raw_config  # noqa: E402

QT_MAIN = PKG / "ui" / "qt_main"
QT_FILE = QT_MAIN / "window.py"

def _string_keys(node):
    return {k.value for k in node.keys
            if isinstance(k, ast.Constant) and isinstance(k.value, str)}


def _save_config_funcs(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [n for n in ast.walk(tree)
            if isinstance(n, ast.FunctionDef) and n.name == "save_config"]


def _save_config_dicts(func):
    """取出一个 save_config 函数体里的字典字面量键集合（含 .update({...})）。"""
    found = []
    for node in ast.walk(func):
        if isinstance(node, ast.Dict):
            keys = _string_keys(node)
            if keys:
                found.append(keys)
        elif (isinstance(node, ast.Call)
              and isinstance(node.func, ast.Attribute)
              and node.func.attr == "update"):
            for arg in node.args:
                if isinstance(arg, ast.Dict):
                    keys = _string_keys(arg)
                    if keys:
                        found.append(keys)
    return found


def _calls_qt_write_plan(func):
    for node in ast.walk(func):
        if (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "qt_write_plan"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "config_schema"):
            return True
    return False


def _config_assign_targets(path):
    """模块里所有 ``<x>.config[常量] = ...`` 与 ``alias[常量] = ...`` 的键名。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    aliases = set()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Assign)
                and isinstance(node.value, ast.Attribute)
                and node.value.attr == "config"):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    aliases.add(target.id)
    keys = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if not isinstance(target, ast.Subscript):
                continue
            if not (isinstance(target.slice, ast.Constant)
                    and isinstance(target.slice.value, str)):
                continue
            base = target.value
            if ((isinstance(base, ast.Attribute) and base.attr == "config")
                    or (isinstance(base, ast.Name) and base.id in aliases)):
                keys.add(target.slice.value)
    return keys


def _biggest(sets):
    return max(sets, key=len) if sets else set()


class SchemaContractTests(unittest.TestCase):
    def test_invariants_hold(self):
        self.assertEqual(config_schema.check_invariants(), [])

    def test_retired_preferences_are_preserved_not_written(self):
        old = {"main_window_backend": "tk", "qt_enabled": False, "diff_backend": "tk"}
        self.assertEqual(config_schema.unknown_keys(old), [])
        self.assertEqual(config_schema.qt_write_plan(old, old), {})

    def test_background_matching_is_owned_and_can_be_disabled(self):
        self.assertEqual(config_schema.qt_write_plan({"card_matching": False}, {}),
                         {"card_matching": False})

    def test_key_groups_must_be_disjoint(self):
        from unittest.mock import patch
        for group in ("DROPPABLE", "LEGACY_KEYS", "DIRECT_WRITE_KEYS", "QT_RENDERED_KEYS"):
            with patch.object(config_schema, group, {"card_matching"}):
                self.assertTrue(config_schema.check_invariants())

    def test_qt_literal_matches_schema(self):
        funcs = _save_config_funcs(QT_FILE)
        self.assertEqual(len(funcs), 1, "ui/qt_main/window.py 里 save_config 不止一个")
        actual = _biggest(_save_config_dicts(funcs[0]))
        self.assertEqual(
            sorted(actual - config_schema.QT_RENDERED_KEYS), [],
            "Qt 的 save_config 现读的键没登记进 QT_RENDERED_KEYS")
        self.assertEqual(
            sorted(config_schema.QT_RENDERED_KEYS - actual), [],
            "QT_RENDERED_KEYS 登记了 Qt 没现读的键")

    def test_qt_save_config_goes_through_the_plan(self):
        """防止有人把 save_config 改回「整份快照回写」而 schema 还留着。"""
        funcs = _save_config_funcs(QT_FILE)
        self.assertEqual(len(funcs), 1)
        self.assertTrue(_calls_qt_write_plan(funcs[0]),
                        "QtMainWindow.save_config 没有调用 config_schema.qt_write_plan")

    def test_every_config_assignment_is_registered(self):
        """扫全包 config[...] = ...：漏登记的键会在保存时被静默丢弃。"""
        allowed = (config_schema.QT_WRITE_KEYS
                   | config_schema.DROPPABLE
                   | config_schema.DIRECT_WRITE_KEYS)
        offenders = []
        for path in sorted(QT_MAIN.rglob("*.py")):
            unknown = _config_assign_targets(path) - allowed
            if unknown:
                offenders.append(f"{path.name}: {sorted(unknown)}")
        self.assertEqual(offenders, [],
                         "这些键在 Qt 侧被写入，但没进 core/config_schema.py")

    def test_extra_defaults_is_a_one_shot_marker(self):
        self.assertIn("extra_defaults", config_schema.DROPPABLE)
        self.assertNotIn("extra_defaults", config_schema.QT_WRITE_KEYS)


class QtWritePlanTests(unittest.TestCase):
    def test_drops_keys_qt_does_not_own(self):
        snapshot = {"mod_list": "a", "theme": "dark", "lock_mode": "all"}
        plan = config_schema.qt_write_plan(snapshot, {})
        self.assertEqual(plan.get("mod_list"), "a")
        self.assertEqual(plan.get("theme"), "dark")
        self.assertNotIn("lock_mode", plan, "已退役的键必须留给磁盘")

    def test_deleted_on_disk_key_is_not_resurrected(self):
        """回归用例：启动快照里有、用户已从磁盘删掉的 已退役键不能复活。"""
        snapshot = {k: "旧值" for k in config_schema.ALL_KEYS}
        plan = config_schema.qt_write_plan(snapshot, {})
        for key in ("lock_mode", "lock_wait_key", "double_click_sec",
                    "main_bg_image", "big_view_view", "qt_enabled"):
            self.assertNotIn(key, plan)

    def test_rendered_overrides_snapshot(self):
        plan = config_schema.qt_write_plan({"mod_list": "旧"}, {"mod_list": "新"})
        self.assertEqual(plan["mod_list"], "新")

    def test_unknown_rendered_key_ignored(self):
        self.assertEqual(config_schema.qt_write_plan({}, {"不存在的键": 1}), {})

    def test_plan_is_exactly_the_owned_keys(self):
        snapshot = {k: None for k in config_schema.ALL_KEYS}
        plan = config_schema.qt_write_plan(snapshot, {})
        self.assertEqual(set(plan), set(config_schema.QT_WRITE_KEYS))

    def test_plan_never_writes_droppable_keys(self):
        plan = config_schema.qt_write_plan({"extra_defaults": ["旧目录"]}, {})
        self.assertNotIn("extra_defaults", plan)

    def test_unknown_keys_reports_only_strangers(self):
        self.assertEqual(
            config_schema.unknown_keys({"lock_mode": 1, "瞎写的": 2}), ["瞎写的"])


class MergeKeepsDiskTruthTests(unittest.TestCase):
    """唯一真正覆盖本次改动语义的用例：写回磁盘之后，磁盘真值还在不在。"""

    def setUp(self):
        self.cfg_path = Path(use_temp_config("mctool-schema-merge-"))

    def _write(self, data):
        self.cfg_path.write_text(json.dumps(data, ensure_ascii=False),
                                 encoding="utf-8")

    def test_legacy_keys_survive_a_qt_save(self):
        self._write({
            "lock_mode": "all",
            "main_bg_image": "C:/背景.png",
            "mod_list": "旧清单",
        })
        # 模拟 Qt 启动快照：里面既有启动时的 lock_mode，也有一个用户后来
        # 从磁盘上手工删掉的键。
        snapshot = {"mod_list": "旧清单", "lock_mode": "menu", "手删的键": 2}
        save_raw_config(config_schema.qt_write_plan(snapshot, {"mod_list": "新清单"}))

        after = load_raw_config()
        self.assertEqual(after["mod_list"], "新清单")
        self.assertEqual(after["lock_mode"], "all", "已退役键必须保持磁盘真值")
        self.assertEqual(after["main_bg_image"], "C:/背景.png")
        self.assertNotIn("手删的键", after, "用户手删的键不能被启动快照复活")

    def test_qt_write_keeps_unrelated_keys(self):
        self._write({"lock_wait_key": True, "history_limit": 40})
        save_raw_config(config_schema.qt_write_plan({}, {"history_limit": 20}))
        after = load_raw_config()
        self.assertEqual(after["history_limit"], 20)
        self.assertTrue(after["lock_wait_key"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
