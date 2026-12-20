"""崩溃分析移植件（core/crash_analyser）的回归测试。

覆盖：
    * 版本比较（Maven 语义）以及与 core.scanner.compare_versions 的对账
    * modlist.txt 的解析 / 写出 / 错误路径
    * Java 正则方言适配（\\R、ASCII 字符类、\\Q..\\E）
    * 日志收集与运行上下文推断

这些用例不依赖 Java、不联网、不建窗口，所以能进 run_all 的常规流水线。
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Minecraft迁移工具'))
os.environ['MCTOOL_LANG'] = 'zh'

from core import scanner
from core.crash_analyser import (          # noqa: E402
    ComparableVersion,
    Log,
    LogType,
    Mod,
    ModListTxtParseException,
    collect_logs,
    compile_java,
    from_instance_dir,
    is_greater,
    is_equal,
    is_lower,
    log_contains_one_of_patterns,
    parse_modlist_text,
    write_modlist,
)


def sign(value):
    return -1 if value < 0 else (1 if value > 0 else 0)


class VersionSemanticsTests(unittest.TestCase):
    def test_canonical_forms(self):
        self.assertEqual(ComparableVersion("1.0").get_canonical(), "1")
        self.assertEqual(ComparableVersion("1.0.0").get_canonical(), "1")
        self.assertEqual(ComparableVersion("1.0.0-RC1").get_canonical(), "1-rc-1")
        self.assertEqual(ComparableVersion("1.0.0.X1").get_canonical(), "1-x-1")
        self.assertEqual(ComparableVersion("1.0-ga").get_canonical(), "1")

    def test_classic_ordering(self):
        self.assertTrue(is_equal("1.0", "1"))
        self.assertTrue(is_lower("1.0-alpha1", "1.0"))
        self.assertTrue(is_lower("1.0-rc1", "1.0"))
        self.assertFalse(is_lower("1.0-sp", "1.0"))     # sp 在正式版之后
        self.assertTrue(is_greater("1.20.10", "1.20.2"))

    def test_qualifier_aliases(self):
        self.assertTrue(is_equal("1.0-cr1", "1.0-rc1"))
        self.assertTrue(is_equal("1.0-final", "1.0"))
        self.assertTrue(is_equal("1.0a1", "1.0-alpha1"))

    def test_big_numbers(self):
        # 超过 int / long 宽度后走 BigInteger 分支，仍按数值比
        self.assertTrue(is_greater("1.1234567890123456789", "1.123456789012345678"))
        self.assertTrue(is_lower("1.999999999999999999999999999999",
                                 "1.1000000000000000000000000000000"))
        self.assertTrue(is_equal("1.000", "1.0"))

    def test_hyphen_vs_dot_documented_order(self):
        # 1.0.0.X1 < 1.0.0-X2 < 1.0.1
        self.assertTrue(is_lower("1.0.0.X1", "1.0.0-X2"))
        self.assertTrue(is_lower("1.0.0-X2", "1.0.1"))


class VersionCrossCheckTests(unittest.TestCase):
    """和迁移工具现有的 compare_versions 对账。

    两者定位不同：scanner 那个只回答"谁更新"，给迁移界面排序用；
    Maven 这个要处理限定词和区间。普通版本号必须一致，否则说明有一边错了。
    """

    CORPUS = [
        ("1.0", "1.0.0"), ("1.20.10", "1.20.2"), ("1.19.2", "1.20.1"),
        ("0.5.8", "0.5.11"), ("2.0.0-beta.1", "2.0.0"), ("1.19.2-0.14.21", "1.19.2-0.14.3"),
    ]

    def test_plain_versions_agree(self):
        for a, b in self.CORPUS:
            self.assertEqual(sign(ComparableVersion(a).compare_to(ComparableVersion(b))),
                             scanner.compare_versions(a, b),
                             msg="%s vs %s" % (a, b))

    def test_known_divergence_is_documented(self):
        # `sp` 是 Maven 的"在正式版之后"限定词；scanner 把它当普通后缀，判为更旧。
        # 这个差异是有意的：迁移界面沿用旧判定，崩溃规则用 Maven 语义。
        self.assertEqual(scanner.compare_versions("1.0-sp", "1.0"), -1)
        self.assertEqual(sign(ComparableVersion("1.0-sp").compare_to(ComparableVersion("1.0"))), 1)


MODERN_TABLE = (
    "Mods count: 3\n"
    " \n"
    "jar name | notes | mod id | mod name | mod version | mixin configs | modrinth hash | curseforge hash\n"
    "---------+-------+--------+----------+-------------+---------------+----------------+-----------------\n"
    "sodium.jar |  | sodium | Sodium | 0.5.8 | sodium.mixins.json | abc123 | 123456789\n"
    "  META-INF/jars/foo.jar |  | foo | Foo | 1.0 |  |  |  \n"
    "mcreator_mod.jar | MCreator mod | mymod (MCreator mod) | My Mod | 1.2.3 |  |  | -42\n"
    "connector.jar | via Connector | arch | Arch | 2.0 | a.json, b.json |  | \n"
)


class ModListTests(unittest.TestCase):
    def test_modern_table(self):
        mods = parse_modlist_text(MODERN_TABLE)
        self.assertEqual([m.jar_name for m in mods],
                         ["sodium.jar", "mcreator_mod.jar", "connector.jar"])
        sodium = mods[0]
        self.assertEqual((sodium.mod_id, sodium.name, sodium.version),
                         ("sodium", "Sodium", "0.5.8"))
        self.assertEqual(sodium.curse_forge_hash, 123456789)
        self.assertEqual(sodium.mixin_configs, ["sodium.mixins.json"])
        self.assertIs(mods[1].is_mcreator, True)
        self.assertEqual(mods[1].mod_id, "mymod")
        self.assertIs(mods[2].is_loaded_by_connector, True)

    def test_legacy_detailed(self):
        text = ("Mods count: 2\n\n"
                "alpha.jar : alpha\n"
                "    mixins:\n"
                "        alpha.mixins.json\n"
                "beta.jar : beta\n")
        mods = parse_modlist_text(text)
        self.assertEqual([(m.jar_name, m.mod_id) for m in mods],
                         [("alpha.jar", "alpha"), ("beta.jar", "beta")])

    def test_legacy_simple(self):
        mods = parse_modlist_text("alpha.jar : alpha\nbeta.jar\n")
        self.assertEqual(mods[0].mod_id, "alpha")
        self.assertIsNone(mods[1].mod_id)

    def test_error_messages(self):
        cases = [
            ("  \n \n", "The modlist.txt is empty."),
            ("Mods count: 5\njar name | mod id\nx.jar | a\n",
             "The declared mod count is 5, but 1 mod rows were parsed."),
            ("Mods count: -1\njar name | mod id\nx.jar | a\n", "Invalid mod count: -1"),
            ("Mods count: 1\njar name | curseforge hash\nx.jar | 9223372036854775808\n",
             "Invalid CurseForge hash at line 3."),
        ]
        for text, expected in cases:
            with self.assertRaises(ModListTxtParseException) as ctx:
                parse_modlist_text(text)
            self.assertEqual(str(ctx.exception), expected)

    def test_invalid_jar_name(self):
        with self.assertRaises(ModListTxtParseException) as ctx:
            parse_modlist_text("Mods count: 1\njar name | mod id\nsub/x.jar | a\n")
        self.assertIn("Invalid jar name at line 3", str(ctx.exception))

    def test_duplicate_jar_names_keep_first(self):
        mods = parse_modlist_text("jar name | mod id\nx.jar | a\nx.jar | b\n")
        self.assertEqual(len(mods), 1)
        self.assertEqual(mods[0].mod_id, "a")

    def test_equality_uses_jar_name_only(self):
        self.assertEqual(Mod("x.jar", mod_id="a"), Mod("x.jar", mod_id="b"))
        self.assertEqual(len({Mod("x.jar", mod_id="a"), Mod("x.jar", mod_id="b")}), 1)

    def test_roundtrip_with_unicode_and_wide_columns(self):
        mods = [
            Mod("sodium.jar", "sodium", "Sodium", "0.5.8", None, None,
                ["sodium.mixins.json"], [], None, 42, "hash"),
            Mod("中文.jar", "zh", "中文名字", "1.0"),
            Mod("emoji.jar", "e", "😀🎉", "1.0"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "modlist.txt"
            write_modlist(path, mods)
            raw = path.read_bytes().decode("utf-8")
            self.assertTrue(raw.startswith("Mods count: 3"))
            parsed = parse_modlist_text(raw)
        self.assertEqual([m.jar_name for m in parsed],
                         ["sodium.jar", "中文.jar", "emoji.jar"])
        self.assertEqual(parsed[0].curse_forge_hash, 42)


class RegexCompatTests(unittest.TestCase):
    def test_linebreak_escape(self):
        # 规则原文里有 3 处 \R；照搬到 Python 会 bad escape，且规则静默不匹配
        pattern = compile_java(r"Java frames:.*\R.*org\.lwjgl\..*")
        self.assertTrue(pattern.search("Java frames: x\r\n  org.lwjgl.Foo"))
        self.assertTrue(pattern.search("Java frames: x\n  org.lwjgl.Foo"))
        self.assertFalse(pattern.search("Java frames: x  org.lwjgl.Foo"))

    def test_ascii_character_classes(self):
        self.assertIsNone(compile_java(r"\w+").search("中文"))
        self.assertIsNotNone(compile_java(r"\w+").search("abc"))

    def test_quote_escape(self):
        pattern = compile_java(r"\Qa.b\E+")
        self.assertTrue(pattern.search("a.b+"))
        self.assertFalse(pattern.search("axb"))

    def test_named_group(self):
        match = compile_java(r"(?<version>\d+)").search("v12")
        self.assertEqual(match.group("version"), "12")


class LogsTests(unittest.TestCase):
    def test_parent_name(self):
        self.assertEqual(Log(Path("x.log"), LogType.LOG, name="a: b.log").parent_name, "a: ")
        self.assertEqual(Log(Path("x.log"), LogType.LOG, name="plain.log").parent_name, "")

    def test_pattern_checker(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "latest.log"
            path.write_text("hello\njava.lang.OutOfMemoryError: Java heap space\n",
                            encoding="utf-8")
            log = Log(path, LogType.LOG)
            self.assertTrue(log_contains_one_of_patterns(log, ["java\\.lang\\.OutOfMemoryError"]))
            self.assertFalse(log_contains_one_of_patterns(log, ["nothing-here"]))
            # 多条带 (?i) 前缀的 pattern 拼接不报 global flags 错误
            self.assertTrue(log_contains_one_of_patterns(
                log, ["(?i)no_match_here", "(?i)OUTOFMEMORYERROR"]))

    def test_missing_file_returns_false(self):
        log = Log(Path("no-such-file.log"), LogType.LOG)
        self.assertFalse(log_contains_one_of_patterns(log, ["x"]))

    def test_collect_crash_report_dir_and_infer_types(self):
        from core.crash_analyser import collect_custom_logs, infer_log_type
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 直接指向 crash-report（单数）文件夹也能收集，包括非 crash-* 命名的 .txt
            cr = root / "crash-report"
            cr.mkdir()
            (cr / "crash-2026-01-01.txt").write_text("---- Minecraft Crash Report ----\n", encoding="utf-8")
            (cr / "custom_report.txt").write_text("boom\n", encoding="utf-8")
            collected = collect_logs(cr)
            self.assertEqual(len(collected), 2)
            self.assertTrue(all(x.type == LogType.CRASH_REPORT for x in collected))

            # 重命名的 hs_err / crash report 按内容兜底识别
            renamed_hs = root / "my_dump.txt"
            renamed_hs.write_text("# Problematic frame:\n# C [nvoglv64.dll+0x1]\n", encoding="utf-8")
            self.assertEqual(infer_log_type(renamed_hs), LogType.HS_ERR)

            renamed_cr = root / "report.log"
            renamed_cr.write_text("---- Minecraft Crash Report ----\nhello\n", encoding="utf-8")
            self.assertEqual(infer_log_type(renamed_cr), LogType.CRASH_REPORT)

            custom = collect_custom_logs([cr, renamed_hs, renamed_cr])
            self.assertEqual(len(custom), 4)


class ContextTests(unittest.TestCase):
    def _make_instance(self, log_text, crash_text=None):
        temp = tempfile.TemporaryDirectory(prefix="mctool-crash-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / "logs").mkdir(parents=True)
        (root / "mods").mkdir()
        (root / "logs" / "latest.log").write_text(log_text, encoding="utf-8")
        if crash_text is not None:
            (root / "crash-reports").mkdir()
            (root / "crash-reports" / "crash-2026-01-01_12.00.00-client.txt").write_text(
                crash_text, encoding="utf-8")
        return root

    def test_fabric_instance(self):
        root = self._make_instance(
            "Loading Minecraft 1.20.1 with Fabric Loader 0.15.11\n"
            "-Xmx8G -XX:+UseG1GC\n")
        ctx = from_instance_dir(root)
        self.assertEqual((ctx.minecraft_version, ctx.loader, ctx.loader_version),
                         ("1.20.1", "Fabric", "0.15.11"))
        self.assertIn("-Xmx8G", ctx.jvm_args)
        self.assertIsNone(ctx.launched_successfully)

    def test_neoforge_instance_with_crash_report(self):
        root = self._make_instance(
            "Loading Minecraft 1.21.1 with NeoForge 21.1.9\n",
            crash_text="---- Minecraft Crash Report ----\n")
        ctx = from_instance_dir(root)
        self.assertEqual((ctx.minecraft_version, ctx.loader),
                         ("1.21.1", "NeoForge"))
        self.assertIs(ctx.launched_successfully, False)
        self.assertEqual(len(ctx.logs_of(LogType.CRASH_REPORT)), 1)

    def test_forge_modloading_line(self):
        root = self._make_instance("Forge mod loading, version 47.1.106, for MC 1.20.1\n")
        ctx = from_instance_dir(root)
        self.assertEqual((ctx.loader, ctx.loader_version, ctx.minecraft_version),
                         ("Forge", "47.1.106", "1.20.1"))

    def test_vanilla_instance(self):
        root = self._make_instance("-- Version: 1.21.4\n")
        ctx = from_instance_dir(root)
        self.assertEqual((ctx.minecraft_version, ctx.loader), ("1.21.4", "Vanilla"))

    def test_successful_shutdown(self):
        root = self._make_instance("[Server thread/INFO]: Stopping server\n")
        ctx = from_instance_dir(root)
        self.assertIs(ctx.launched_successfully, True)

    def test_empty_instance(self):
        temp = tempfile.TemporaryDirectory(prefix="mctool-crash-")
        self.addCleanup(temp.cleanup)
        ctx = from_instance_dir(Path(temp.name))
        self.assertIsNone(ctx.minecraft_version)
        self.assertEqual(ctx.logs, [])


if __name__ == "__main__":
    unittest.main()
