# -*- coding: utf-8 -*-
"""源码卫生：同一文件里不能有重复的顶层定义，不能留合并冲突标记。

为什么：Python 里后一个同名 `def` 会**静默覆盖**前一个，没有警告、没有报错。
`utils/helpers.py` 的 `_hwnd_of` 就重复过两份，而且两份失败返回值不同
（`None` / `0`）—— 删错一份，调用点的语义就悄悄变了。这个测试把这类问题挡住。
"""
import ast
import json
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "Minecraft迁移工具"


def _py_files():
    for p in SOURCE.rglob("*.py"):
        if not {"__pycache__", "_qt"}.intersection(p.parts) and p.name != "_build_seed.py":
            yield p


class SourceHygieneTests(unittest.TestCase):
    def test_no_duplicate_top_level_definitions(self):
        重复 = []
        for p in _py_files():
            try:
                tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
            except SyntaxError as exc:                 # pragma: no cover
                重复.append("%s: 语法错误 %s" % (p.relative_to(SOURCE), exc))
                continue
            seen = set()
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                                     ast.ClassDef)):
                    if node.name in seen:
                        重复.append("%s:%d %s" % (p.relative_to(SOURCE),
                                                  node.lineno, node.name))
                    seen.add(node.name)
                # 类里也要查：`ui/net_float.py` 的 _on_root_destroy 就定义过两次，
                # 后一个静默覆盖前一个，两份行为还略有差别。
                if isinstance(node, ast.ClassDef):
                    类内 = set()
                    for sub in node.body:
                        if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            if sub.name in 类内:
                                重复.append("%s:%d %s.%s" % (p.relative_to(SOURCE),
                                                           sub.lineno, node.name,
                                                           sub.name))
                            类内.add(sub.name)
        self.assertEqual(重复, [], "重复的顶层定义会被后一个静默覆盖")

    def test_product_does_not_load_retired_ui(self):
        forbidden = ("tkinter", "_tkinter", "tkinterdnd2", "pywinstyles", "PIL.ImageTk",
                     "ui.main_window", "ui.qt_host", "archive")
        found = []
        for path in _py_files():
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    names = [item.name for item in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module, *(node.module + "." + item.name for item in node.names)]
                else:
                    continue
                for name in names:
                    if any(name == old or name.startswith(old + ".") for old in forbidden):
                        found.append((str(path.relative_to(SOURCE)), node.lineno, name))
        self.assertEqual(found, [])

    def test_setup_validates_the_chosen_directory_before_writing(self):
        script = (SOURCE.parent / "tools/windows/installer.nsi").read_text(encoding="utf-8")
        self.assertIn('InstallDirRegKey HKCU "${KEY}" "InstallLocation"', script)
        pages = script.split("!insertmacro MUI_PAGE_INSTFILES", 1)[0]
        self.assertIn("!define MUI_PAGE_CUSTOMFUNCTION_LEAVE CheckInstallDir\n"
                      "!insertmacro MUI_PAGE_DIRECTORY", pages)
        # 静默安装不走向导页面，也要检查最终目录。
        main = script.split('" MainApp\n', 1)[1].split("SectionEnd", 1)[0]
        self.assertLess(main.index("Call CheckInstallDir"), main.index('SetOutPath "$INSTDIR"'))

    def test_both_build_profiles_include_the_sample_video(self):
        command = (SOURCE.parent / "打包_命令行.bat").read_text(encoding="utf-8").replace("\\", "/")
        options = json.loads((SOURCE / "1.json").read_text(encoding="utf-8"))["pyinstallerOptions"]
        video = "assets/backgrounds/main.mp4"
        data = f"{video};assets/backgrounds"
        self.assertGreater((SOURCE / video).stat().st_size, 0)
        self.assertIn(f'--add-data "%PROJ%/{data}"', command)
        self.assertIn({"optionDest": "datas", "value": data}, options)
        self.assertIn(f'if not exist "%ROOT%dist/app/_internal/{video}"', command)

    def test_both_build_profiles_bundle_diagnostic_rules_and_exclude_tk(self):
        command = (SOURCE.parent / "打包_命令行.bat").read_text(encoding="utf-8").replace("\\", "/")
        options = json.loads((SOURCE / "1.json").read_text(encoding="utf-8"))["pyinstallerOptions"]
        rules = "core/crash_analyser/rules"
        data = f"{rules}/*.json;{rules}"
        self.assertIn(f'--add-data "%PROJ%/{data}"', command)
        self.assertIn({"optionDest": "datas", "value": data}, options)
        for filename in ("catalog.json", "messages_zh.json", "messages_en.json"):
            self.assertTrue((SOURCE / rules / filename).is_file())
            self.assertIn(filename, command)
        for name in ("tkinter", "_tkinter", "tkinterdnd2", "PIL.ImageTk"):
            self.assertIn(f"--exclude-module {name}", command)
            self.assertIn({"optionDest": "excludes", "value": name}, options)
            self.assertNotIn(f"--hidden-import {name}", command)
            self.assertNotIn({"optionDest": "hiddenimports", "value": name}, options)

    def test_no_merge_conflict_markers(self):
        # 只看行首的完整标记；单独的 ======= 在注释分隔线里很常见，不算
        标记 = ("<<<<<<< ", ">>>>>>> ")
        命中 = []
        for p in _py_files():
            for i, line in enumerate(
                    p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if line.startswith(标记):
                    命中.append("%s:%d" % (p.relative_to(SOURCE), i))
        self.assertEqual(命中, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
