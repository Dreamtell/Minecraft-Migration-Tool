"""崩溃规则引擎的回归测试。

覆盖：
    * 目录加载（48 条已移植 / 12 条明确跳过）
    * 纯正则规则、带上下文守卫的规则、消息占位符渲染
    * hs_err 解析（Problematic frame / 页文件）与 15 条 hs_err 规则
    * 去重与优先级排序

样例日志都是合成的，不依赖真实崩溃文件。
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Minecraft迁移工具'))
os.environ['MCTOOL_LANG'] = 'zh'

from core.crash_analyser import (          # noqa: E402
    Log,
    LogType,
    RuntimeContext,
    analyse,
    build_rules,
    from_instance_dir,
    parse_hs_err,
    skipped_rules,
)
from core.crash_analyser.modlist import Mod  # noqa: E402


def reasons(findings):
    return [f.reason_name for f in findings]


def finding(findings, name):
    for item in findings:
        if item.reason_name == name:
            return item
    return None


class EngineTests(unittest.TestCase):
    def test_catalog_builds(self):
        rules = build_rules()
        self.assertGreaterEqual(len(rules), 45)
        names = {r.name for r in rules}
        self.assertIn("OutOfMemoryError", names)
        self.assertIn("InsufficientMemory", names)
        self.assertIn("PhysX_64", names)

    def test_not_ported_listed_with_reason(self):
        skipped = dict(skipped_rules())
        self.assertNotIn("MixinApply", skipped)      # 已移植，见 test_crash_mixin
        self.assertIn("ScriptedAnalysis", skipped)
        for name, reason in skipped.items():
            self.assertTrue(reason, msg=name)

    def test_every_rule_has_a_way_to_match(self):
        from core.crash_analyser.rules.overrides import OVERRIDES
        for rule in build_rules():
            self.assertTrue(rule.patterns or rule.name in OVERRIDES, msg=rule.name)
            self.assertTrue(rule.log_types, msg=rule.name)


class LogRuleTests(unittest.TestCase):
    def _instance(self, log_text, prefix="mctool-crash-", hs_err=None, mods=()):
        temp = tempfile.TemporaryDirectory(prefix=prefix)
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / "logs").mkdir(parents=True)
        (root / "mods").mkdir()
        (root / "logs" / "latest.log").write_text(log_text, encoding="utf-8")
        if hs_err is not None:
            (root / "hs_err_pid123.log").write_text(hs_err, encoding="utf-8")
        return from_instance_dir(root, mods=list(mods))

    def test_out_of_memory_fills_memory_args(self):
        ctx = self._instance(
            "Loading Minecraft 1.20.1 with Fabric Loader 0.15.11\n"
            "-Xmx8G -XX:+UseG1GC\n"
            "java.lang.OutOfMemoryError: Java heap space\n")
        findings = analyse(ctx.logs, ctx)
        hit = finding(findings, "OutOfMemoryError")
        self.assertIsNotNone(hit)
        self.assertIn("-Xmx8G", hit.message)
        self.assertNotIn("$", hit.message)

    def test_duplicated_mods(self):
        ctx = self._instance(
            "Forge mod loading, version 47.1.106, for MC 1.20.1\n"
            "Found duplicate mods: [a-1.jar, a-2.jar]\n"
            "[a, b]\n"
            "EarlyLoadingException: Duplicate mods found\n")
        hits = analyse(ctx.logs, ctx)
        hit = finding(hits, "DuplicatedMods")
        self.assertIsNotNone(hit)
        self.assertIn("[a, b]", hit.message)

    def test_legacy_too_many_ids_version_gate(self):
        text = ("Forge mod loading, version 14.23.5.2860, for MC 1.12.2\n"
                "java.lang.RuntimeException: Invalid id 4096 - maximum id range exceeded.\n")
        ctx = self._instance(text)
        hit = finding(analyse(ctx.logs, ctx), "LegacyTooManyIds")
        self.assertIsNotNone(hit)
        self.assertIn("Roughly Enough IDs", hit.message)

        newer = self._instance(
            "Forge mod loading, version 36.2.34, for MC 1.16.5\n"
            "java.lang.RuntimeException: Invalid id 4096 - maximum id range exceeded.\n")
        self.assertIsNone(finding(analyse(newer.logs, newer), "LegacyTooManyIds"))

    def test_unsupported_class_version_numbers(self):
        ctx = self._instance(
            "Loading Minecraft 1.20.1 with Fabric Loader 0.15.11\n"
            "java.lang.UnsupportedClassVersionError: com/example/Foo has been compiled by a more "
            "recent version of the Java Runtime (class file version 65.0), this version of the "
            "Java Runtime only recognizes class file versions up to 61.0\n")
        hit = finding(analyse(ctx.logs, ctx), "UnsupportedClassVersion")
        self.assertIsNotNone(hit)
        self.assertIn("21", hit.message)   # 65 - 44
        self.assertIn("17", hit.message)   # 61 - 44

    def test_pure_regex_rule(self):
        ctx = self._instance("java.io.IOException: There is not enough space on the disk\n")
        self.assertIsNotNone(finding(analyse(ctx.logs, ctx), "DiskSpaceEnded"))

    def test_mod_guarded_rule_needs_mods(self):
        text = "Loading Minecraft 1.20.1 with Fabric Loader 0.15.11\n"
        ctx = self._instance(text)
        self.assertIsNone(finding(analyse(ctx.logs, ctx), "Version1_21"))

        ctx_121 = self._instance("Loading Minecraft 1.21 with Fabric Loader 0.15.11\n")
        self.assertIsNotNone(finding(analyse(ctx_121.logs, ctx_121), "Version1_21"))

    def test_optifine_by_mod_list(self):
        text = "Forge mod loading, version 47.1.106, for MC 1.20.1\n"
        ctx = self._instance(text, mods=[Mod("optifine.jar", mod_id="optifine", version="1.0")])
        self.assertIsNotNone(finding(analyse(ctx.logs, ctx), "Optifine"))


class HsErrTests(unittest.TestCase):
    HS_ERR = (
        "# A fatal error has been detected by the Java Runtime Environment:\n"
        "#\n"
        "#  SIGSEGV (0xb) at pc=0x00007ff8, pid=1234\n"
        "# Problematic frame:\n"
        "# C  [nvoglv64.dll+0x1234]\n"
        "#\n"
        "# Memory: 4k page, physical 16384M(8000M free), swap 2048M\n"
        "TotalPageFile size 16384M(12000M free)\n"
    )

    def _instance(self, hs_err_text, prefix="mctool-crash-"):
        temp = tempfile.TemporaryDirectory(prefix=prefix)
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / "logs").mkdir(parents=True)
        (root / "hs_err_pid999.log").write_text(hs_err_text, encoding="utf-8")
        return from_instance_dir(root)

    def test_problematic_frame(self):
        ctx = self._instance(self.HS_ERR)
        hs = [log for log in ctx.logs if log.type == LogType.HS_ERR][0]
        parsed = parse_hs_err(hs)
        self.assertIn("nvoglv64.dll", parsed.problematic_frame)
        self.assertEqual(parsed.physical_memory, 16384)
        self.assertEqual(parsed.page_file_size, 16384)
        self.assertTrue(parsed.is_page_file_disabled)

    def test_nvidia_frame_rule(self):
        ctx = self._instance(self.HS_ERR)
        ctx.os_name = "Windows"
        self.assertIsNotNone(finding(analyse(ctx.logs, ctx), "Nvoglv64"))

    def test_windows_only_rules_skip_on_linux(self):
        ctx = self._instance(self.HS_ERR)
        ctx.os_name = "Linux"
        self.assertIsNone(finding(analyse(ctx.logs, ctx), "Nvoglv64"))

    def test_insufficient_memory_page_file_note(self):
        text = (
            "# There is insufficient memory for the Java Runtime Environment to continue.\n"
            "# Memory: 4k page, physical 16384M(100M free), swap 2048M\n"
            "TotalPageFile size 16384M(100M free)\n"
        )
        ctx = self._instance(text)
        ctx.minecraft_version = "1.20.1"
        hit = finding(analyse(ctx.logs, ctx), "InsufficientMemory")
        self.assertIsNotNone(hit)
        self.assertNotIn("$", hit.message)

    def test_java_too_high(self):
        text = (
            "# Problematic frame:\n"
            "# C  [spark-abc.so+0x1] libasyncProfiler.so.tmp\n"
        )
        ctx = self._instance(text)
        ctx.os_name = "Linux"
        ctx.java_version = "22.0.1"
        hit = finding(analyse(ctx.logs, ctx), "JavaTooHigh")
        self.assertIsNotNone(hit)
        self.assertIn("22.0.1", hit.message)


class WinEventTests(unittest.TestCase):
    def test_was_closed_by_windows(self):
        temp = tempfile.TemporaryDirectory(prefix="mctool-crash-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / "logs").mkdir(parents=True)
        (root / "logs" / "win_event.txt").write_text(
            "The program java.exe version 17.0.8 stopped interacting with Windows\n"
            "and was closed.\n", encoding="utf-8")
        log = Log(root / "logs" / "win_event.txt", LogType.WIN_EVENT)
        ctx = RuntimeContext(instance_dir=root, logs=[log])
        self.assertIsNotNone(finding(analyse(ctx.logs, ctx), "WasClosedByWindows"))


class OrderingTests(unittest.TestCase):
    def test_priority_sorting_and_dedup(self):
        temp = tempfile.TemporaryDirectory(prefix="curseforge-instance-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / "logs").mkdir(parents=True)
        text = (
            "java.lang.OutOfMemoryError\n"
            "Missing or unsupported mandatory dependencies:\n"
            "Mod ID: 'minecraft', Requested by: modx, Actual version: '[MISSING]'\n"
        )
        (root / "logs" / "latest.log").write_text(text, encoding="utf-8")
        # 第二个日志也命中 OOM，用于验证按原因去重
        (root / "logs" / "crash.log").write_text("java.lang.OutOfMemoryError\n", encoding="utf-8")
        crash_dir = root / "crash-reports"
        crash_dir.mkdir()
        (crash_dir / "crash-2026-01-01_00.00.00-client.txt").write_text(
            "java.lang.OutOfMemoryError\n", encoding="utf-8")

        ctx = from_instance_dir(root)
        hits = analyse(ctx.logs, ctx)
        names = reasons(hits)
        self.assertIn("OutOfMemoryError", names)
        self.assertEqual(hits[0].reason_name, "CurseForgeCorrupted")   # priority 2000
        oom = finding(hits, "OutOfMemoryError")
        self.assertEqual(len(oom.logs), 2)


if __name__ == "__main__":
    unittest.main()
