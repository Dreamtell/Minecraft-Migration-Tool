# -*- coding: utf-8 -*-
"""配置键契约：core/config_schema.py 必须与两份 save_config / 各处赋值一致。

为什么用 ast 解析而不是 import：
    这两份 `save_config` 分别住在 Tk 主窗口和 Qt 主窗口里，import 它们会拉起
    tkinter / PySide6，还得真建窗口。这里只关心**字面量里的键名**，解析源码
    是最便宜、也最不受运行环境影响的做法。

为什么需要这组测试：
    Tk 保存时把 55 个键整份重建再覆盖写盘 —— 任何没写进那份字典的键都会从
    磁盘上消失。Qt 只管自己那 40 来个。两边一旦不同步，症状是「在 Qt 里改好
    的设置，回 Tk 改任意一项就没了」，而且不会报错。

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

TK_FILE = PKG / "ui" / "main_window.py"
QT_MAIN = PKG / "ui" / "qt_main"
QT_FILE = QT_MAIN / "window.py"

# 这些键由各自模块直接 save_raw_config 落盘，故意不进 QT_WRITE_KEYS：
# 桌面浮标的坐标在拖动结束时单独写；塞进 save_config 反而会让启动快照
# 覆盖掉磁盘上更新的位置（backdrop.py 的背景路径/偏移同理，但那些根本没
# 赋给 config，扫不到）。
DIRECT_WRITE_KEYS = frozenset({"net_float_x", "net_float_y"})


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

    def test_invariants_reject_qt_only_key_missing_from_tk(self):
        problems = config_schema.check_invariants(
            tk={"a"}, qt={"a", "b"}, droppable=set())
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("b", problems[0])

    def test_invariants_reject_droppable_overlap(self):
        problems = config_schema.check_invariants(
            tk={"a"}, qt=set(), droppable={"a"})
        self.assertEqual(len(problems), 1, problems)

    def test_tk_literal_matches_schema(self):
        funcs = _save_config_funcs(TK_FILE)
        self.assertEqual(len(funcs), 1, "ui/main_window.py 里 save_config 不止一个")
        actual = _biggest(_save_config_dicts(funcs[0]))
        self.assertEqual(
            sorted(config_schema.TK_SAVE_KEYS - actual), [],
            "core/config_schema.py 登记了 Tk 的 save_config 没写的键")
        self.assertEqual(
            sorted(actual - config_schema.TK_SAVE_KEYS), [],
            "Tk 的 save_config 写了没登记进 core/config_schema.py 的键 —— "
            "登记之前它会被当成「可删除」")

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
                   | DIRECT_WRITE_KEYS)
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
        self.assertNotIn("lock_mode", plan, "Tk 专有的键必须留给磁盘")

    def test_deleted_on_disk_key_is_not_resurrected(self):
        """回归用例：启动快照里有、用户已从磁盘删掉的 Tk 专有键不能复活。"""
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

    def test_tk_only_keys_survive_a_qt_save(self):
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
        self.assertEqual(after["lock_mode"], "all", "Tk 专有键必须保持磁盘真值")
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
