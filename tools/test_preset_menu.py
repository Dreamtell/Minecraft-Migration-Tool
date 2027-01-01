# -*- coding: utf-8 -*-
"""常用目录的分组顺序、唯一性、勾选和未分组条目。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

_产品 = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "Minecraft迁移工具")
if _产品 not in sys.path:
    sys.path.insert(0, _产品)

os.environ.setdefault("MCTOOL_CONFIG",
                      str(Path(tempfile.mkdtemp(prefix="mct_cfg_")) / "config.json"))

from core.extra_presets import EXTRA_PRESETS, preset_groups, preset_rows   # noqa: E402


class GroupTests(unittest.TestCase):
    def test_每个预设恰好出现一次(self):
        groups = preset_groups([])
        flat = [r[0] for _t, rows in groups for r in rows]
        self.assertEqual(len(flat), len(EXTRA_PRESETS))
        self.assertEqual(len(set(flat)), len(flat))
        self.assertEqual(set(flat), {rel for _k, rel, _d in EXTRA_PRESETS})

    def test_分组键要带文件夹的斜杠(self):
        """_GROUPS 里写 "shaderpacks" 就永远匹配不到 "shaderpacks/"（掉进未分组）。"""
        groups = dict(preset_groups([]))
        names = [r[0] for r in groups.get("画面与资源", [])]
        self.assertIn("shaderpacks/", names)
        self.assertIn("resourcepacks/", names)
        self.assertNotIn("未分组", groups)

    def test_已在清单(self):
        groups = dict(preset_groups(["shaderpacks/", "options.txt"]))
        row = next(r for r in groups["画面与资源"] if r[0] == "shaderpacks/")
        self.assertTrue(row[2])
        row2 = next(r for r in groups["画面与资源"] if r[0] == "resourcepacks/")
        self.assertFalse(row2[2])

    def test_反斜杠和大小写也算已在清单(self):
        groups = dict(preset_groups(["ShaderPacks\\"]))
        row = next(r for r in groups["画面与资源"] if r[0] == "shaderpacks/")
        self.assertTrue(row[2])

    def test_新增预设落到未分组(self):
        """以后加了新预设、忘了写进分组表：它要出现在「未分组」里，不能消失。"""
        import core.extra_presets as ep
        old = ep.EXTRA_PRESETS
        try:
            ep.EXTRA_PRESETS = old + (("zzz_new", "zzz_new/", "新目录"),)
            groups = dict(preset_groups([]))
            self.assertIn("未分组", groups)
            self.assertEqual([r[0] for r in groups["未分组"]], ["zzz_new/"])
        finally:
            ep.EXTRA_PRESETS = old

    def test_行顺序与分组顺序一致(self):
        groups = preset_groups([])
        self.assertEqual([t for t, _r in groups],
                         ["画面与资源", "地图与投影", "模组与脚本", "其它"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
