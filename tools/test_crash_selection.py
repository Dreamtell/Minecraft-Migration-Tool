"""目录模式只分析一次故障；显式添加的文件绝不被时间筛掉。"""
from datetime import datetime
import gzip
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))
from _testcfg import use_temp_config
use_temp_config("mctool-selection-")

from core.crash_analyser import LogReader, select_logs
from core.crash_analyser.runner import run_analysis_payload


OOM = "java.lang.OutOfMemoryError: Java heap space\n"
START = "Loading Minecraft 1.21.1 with Fabric Loader 0.16.0\n"


class SelectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def write(self, name, data, offset=0):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        stamp = 1_760_000_000 + offset
        os.utime(path, (stamp, stamp))
        return path

    def test_history_not_opened_or_used_to_infer_environment(self):
        for i in range(60):
            self.write("crash-reports/old%d.txt" % i, "Java Version: 8\n" + OOM, -5000 - i)
        self.write("hs_err_pid123.log", "AL lib: (EE) alc_cleanup: 1 device not closed\n", -8000)
        self.write("logs/latest.log", START + "GLFW error 65542\n")
        self.write("logs/debug.log", OOM)
        self.write("logs/kubejs/startup.log", "[ERR] Error in 'startup_scripts/test.js'\n")
        self.write("crash-reports/recent.txt", "Java Version: 21.0.1\nGLFW error 65542\n", 1)
        opened = []
        original = LogReader._read_bytes

        def track(reader, *args):
            opened.append(reader._log.file_name)
            return original(reader, *args)

        with patch.object(LogReader, "_read_bytes", track):
            data = run_analysis_payload(self.root, "zh")
        self.assertCountEqual(opened, ["recent.txt", "latest.log"])
        self.assertEqual(data["logs"], 2)
        self.assertEqual(data["selection"]["ignored"], 63)
        self.assertEqual(data["env"]["java_version"], "21.0.1")
        self.assertEqual([f["title"] for f in data["findings"]], ["OpenGLContextCreationFailed"])

    def test_direct_reference_wins_and_never_follows_arbitrary_paths(self):
        self.write("crash-reports/crash-linked.txt", OOM, -5000)
        self.write("crash-reports/crash-other.txt", "unrelated")
        self.write("logs/latest.log", "Crash report saved to: ../crash-reports/crash-linked.txt\n")
        sel = select_logs(self.root)
        self.assertEqual([x.file_name for x in sel.logs], ["crash-linked.txt", "latest.log"])
        self.assertEqual(sel.sources[0]["reason"], "referenced")
        self.write("logs/latest.log", "Crash report saved to: ../elsewhere/crash-missing.txt\n")
        self.assertEqual([x.file_name for x in select_logs(self.root).logs], ["latest.log"])

    def test_report_name_not_extraction_order(self):
        self.write("crash-report/crash-2026-01-01_10.00.00-client.txt", OOM, 6000)
        recent = self.write("crash-report/crash-2026-02-01_11.00.00-client.txt", "recent\n")
        for folder in (self.root, recent.parent):
            self.assertEqual([log.path for log in select_logs(folder).logs], [recent])

    def test_previous_boot_does_not_leak_old_errors_or_references(self):
        self.write("crash-reports/crash-before.txt", OOM, -5)
        self.write("logs/latest.log", START + OOM + "crash-before.txt\n" +
                   "Loading Minecraft 1.20.1 with Fabric Loader 0.15.1\n[Render thread/INFO]: Stopping!\n")
        data = run_analysis_payload(self.root, "en")
        self.assertEqual(data["logs"], 1)
        self.assertTrue(data["selection"]["sources"][0]["session_trimmed"])
        self.assertEqual(data["env"]["mc_version"], "1.20.1")
        self.assertEqual(data["findings"], [])

    def test_rapid_restart_rejects_reports_from_before_start_and_wrong_version(self):
        clock = datetime.fromtimestamp(1_760_000_000 - 5).strftime("[%H:%M:%S] ")
        self.write("logs/latest.log", clock + START + "GLFW error 65542\n")
        self.write("crash-reports/crash-before.txt", OOM, -30)
        self.write("crash-reports/crash-wrong.txt", "Minecraft Version: 1.20.6\n" + OOM, -2)
        self.write("logs/debug.log", OOM, -20)
        result = run_analysis_payload(self.root, "zh")
        self.assertEqual([s["name"] for s in result["selection"]["sources"]], ["latest.log"])
        self.assertEqual([f["title"] for f in result["findings"]], ["OpenGLContextCreationFailed"])
        self.write("crash-reports/crash-wrong.txt", "Minecraft Version: 1.20.6\n" + OOM, -31)
        self.assertEqual(select_logs(self.root).payload()["ignored"], 3)

    def test_session_across_midnight_and_report_takes_precedence(self):
        offset = datetime(2026, 2, 8, 0, 0, 10).timestamp() - 1_760_000_000
        self.write("logs/latest.log", "[23:59:40] " + START + "Java Version: 17\n", offset)
        self.write("crash-reports/crash-2026-02-07_23.59.57-client.txt",
                   "Minecraft Version: 1.21.1\nJava Version: 21.0.2\n" + OOM, offset - 80)
        result = run_analysis_payload(self.root, "zh")
        self.assertEqual(result["logs"], 2)
        self.assertEqual(result["env"]["java_version"], "21.0.2")
        self.assertEqual(result["env"]["loader"], "Fabric")

    def test_normal_exit_with_recoverable_error_and_history_listing(self):
        self.write("crash-reports/crash-before.txt", OOM, -10)
        current = self.write("logs/latest.log", START + "[Backup/INFO]: backed up crash-before.txt\n"
                             "java.lang.RuntimeException: recovery\n    at foo.User.run(Foo.java:2)\n"
                             "[Render thread/INFO]: Stopping!\n")
        data = run_analysis_payload(self.root, "zh")
        self.assertTrue(data["selection"]["normal_stop"])
        self.assertEqual(data["logs"], 1)
        self.assertFalse(data["findings"])
        self.assertTrue(run_analysis_payload(current, "zh")["findings"])
        self.write("logs/latest.log", START + OOM + "[Render thread/INFO]: Stopping!\n")
        self.assertFalse(select_logs(self.root).payload()["normal_stop"])

    def test_clear_prelaunch_failure_on_retry_and_no_game_log(self):
        self.write("logs/latest.log", START + "[Render thread/INFO]: Stopping!\n")
        self.write("crash-reports/crash-older.txt", OOM, -20)
        self.write("hmcl.log", "Invalid maximum heap size: -Xmx0G\n", 6)
        self.assertEqual([s.file_name for s in select_logs(self.root).logs], ["hmcl.log"])
        self.write("second/.minecraft/logs/unused.log", "")
        self.write("second/launcher.log", "Could not create the Java Virtual Machine.\n")
        self.assertEqual(select_logs(self.root / "second").sources[0]["reason"], "launcher")

    def test_backup_is_not_a_jvm_reference_but_saved_as_is(self):
        self.write("hs_err_pid98.log", "# Problematic frame:\n# C [test.dll+0x01]\n", -5000)
        self.write("logs/latest.log", START + "[Backup/INFO]: saved hs_err_pid98.log to archive\n"
                   "[Render thread/INFO]: Stopping!\n[Render thread/INFO]: Sound engine stopped\n")
        data = run_analysis_payload(self.root, "zh")
        self.assertTrue(data["selection"]["normal_stop"])
        self.assertEqual(data["logs"], 1)
        self.write("logs/latest.log", START + "# An error report file with more information is saved as:\n"
                   "# C:/game/hs_err_pid98.log\n")
        self.assertEqual(select_logs(self.root).sources[0]["reason"], "referenced")

    def test_recovered_launcher_and_unreadable_game_log(self):
        self.write("logs/latest.log", START + "[Render thread/INFO]: Stopping!\n")
        self.write("launcher_log.txt", "Invalid maximum heap size: -Xmx0G\n" + START +
                   "[Render thread/INFO]: Stopping!\n", 10)
        self.assertTrue(select_logs(self.root).payload()["normal_stop"])
        self.write("logs/latest.log", "   \r\n")
        self.write("crash-reports/crash-new.txt", OOM)
        self.assertEqual([x.file_name for x in select_logs(self.root).logs], ["crash-new.txt"])

    def test_terminal_exception_beats_earlier_recovered_warnings(self):
        warnings = ("[Auth/ERROR]: SSLHandshakeException: PKIX path building failed\n"
                    "[Render thread/WARN]: GLFW error 65542 while probing; fallback OK\n"
                    "[main/WARN]: java.lang.UnsatisfiedLinkError: optional.dll\n")
        fatal = ("[Render thread/FATAL]: Unreported exception thrown!\n"
                 "java.lang.RuntimeException: outer\n"
                 "    at net.sample.Entry.run(Foo.java:6)\n"
                 "Caused by: java.lang.NoClassDefFoundError: final/lib/Bridge\n"
                 "    at knot//net.sample.View.run(View.java:4) ~[correct.jar:?]\n")
        log = self.write("logs/latest.log", START + "Java Version: 21\n" + warnings + fatal)
        data = run_analysis_payload(self.root, "zh")
        self.assertEqual(data["env"]["mc_version"], "1.21.1")
        self.assertEqual(data["env"]["java_version"], "21")
        self.assertTrue(data["selection"]["sources"][0]["focused"])
        self.assertEqual([f["title"] for f in data["findings"]], ["MissingRuntimeClass"])
        self.assertIn("correct.jar", data["overview_plain"]["message"])
        # 手选文件保留用户要求的完整样本，可以查看此前的警告。
        manual = run_analysis_payload("", "zh", [log])
        self.assertIn("NativeLibraryLink", [f["title"] for f in manual["findings"]])
        self.assertFalse(manual["selection"]["sources"][0].get("focused"))

    def test_unknown_terminal_exception_preserves_the_actual_root(self):
        for header in ("[Server thread/ERROR]: Encountered an unexpected exception",
                       '[main/ERROR]: Uncaught exception in thread "main"',
                       'Exception in thread "main"'):
            self.write("logs/latest.log", START + "[main/WARN]: GLFW error 65542 during startup\n"
                       + header + "\njava.lang.RuntimeException: stage\n"
                       "    at net.sample.Entry.run(Foo.java:3)\n"
                       "Caused by: java.lang.IllegalStateException: final clue\n"
                       "    at knot//net.sample.View.run(View.java:4) ~[correct.jar:?]\n"
                       "[Render thread/INFO]: Stopping!\n")
            data = run_analysis_payload(self.root, "en")
            self.assertEqual([f["kind"] for f in data["findings"]], ["summary"], header)
            self.assertIn("final clue", data["findings"][0]["message"])
            self.assertIn("correct.jar", data["findings"][0]["message"])

    def test_last_fatal_without_a_stack_preserves_earlier_dependency_table(self):
        self.write("logs/latest.log", START + "Mod ID: 'lib', Requested by: 'sample', "
                   "Expected range: '[2,)', Actual version: '[MISSING]'\n"
                   "[main/FATAL]: Game crashed!\n")
        data = run_analysis_payload(self.root, "zh")
        self.assertEqual([f["title"] for f in data["findings"]], ["ModRequirements"])
        self.assertFalse(data["selection"]["sources"][0].get("focused"))

    def test_optional_probe_does_not_prevent_debug_fallback(self):
        self.write("logs/latest.log", START + "[main/WARN]: optional feature inactive\n"
                   "java.lang.ClassNotFoundException: org.example.Optional\n    at example.Test.run(Test.java:3)\n")
        self.write("logs/debug.log", START + "java.lang.StackOverflowError\n")
        data = run_analysis_payload(self.root, "zh")
        self.assertEqual([x["title"] for x in data["findings"]], ["StackOverflow"])

    def test_separate_directories_do_not_mix_normal_exit_or_installed_java(self):
        self.write("a/logs/latest.log", START + "Java Version: 8\nGLFW error 65542\n[Render thread/INFO]: Stopping!\n")
        self.write("b/logs/latest.log", "Java Version: 21\n" + OOM)
        data = run_analysis_payload("", "zh", [self.root / "a", self.root / "b"])
        self.assertEqual(data["logs"], 2)
        self.assertTrue(data["selection"]["sources"][0]["normal_stop"])
        self.assertFalse(data["selection"]["normal_stop"])
        self.assertEqual(data["env"]["java_version"], "21")
        self.assertEqual([item["title"] for item in data["findings"]], ["OutOfMemoryError"])

    def test_same_name_inputs_keep_separate_causes_and_environments(self):
        first = self.write("first/logs/latest.log",
                           START + "Java Version: 21\njava.lang.NoClassDefFoundError: first/api/One\n")
        second = self.write("second/logs/latest.log",
                            "Java Version: 17\njava.lang.NoClassDefFoundError: second/api/Two\n")
        for inputs in ([first.parent, second.parent], [first, second]):
            for lang in ("zh", "en"):
                data = run_analysis_payload("", lang, inputs)
                self.assertEqual(data["env"]["java_version"], "")
                self.assertEqual(data["env"]["mc_version"], "")
                self.assertEqual([s["input"] for s in data["selection"]["sources"]], [1, 2])
                self.assertNotIn(str(self.root), str(data["selection"]))
                hits = data["findings"]
                self.assertEqual([f["logs"] for f in hits], [["[1] latest.log"], ["[2] latest.log"]])
                self.assertIn("first.api.One", hits[0]["message"])
                self.assertIn("second.api.Two", hits[1]["message"])
                self.assertIn("first.api.One", data["overview_plain"]["message"])
                self.assertIn("second.api.Two", data["overview_plain"]["message"])

    def test_different_inputs_do_not_suppress_each_others_diagnostics(self):
        first = self.write("a/latest.log", "Error: Could not find or load main class net.example.Main\n")
        second = self.write("b/latest.log", "java.lang.NoClassDefFoundError: net/lib/Widget\n")
        third = self.write("c/stderr.log", 'Exception in thread "main" java.lang.IllegalStateException: third\n'
                           "    at knot//net.example.Foo.go(Foo.java:8)\n")
        data = run_analysis_payload("", "zh", [first, second, third])
        self.assertEqual([f["kind"] for f in data["findings"]], ["rule", "rule", "summary"])
        self.assertEqual([f["title"] for f in data["findings"][:2]],
                         ["MissingLaunchClass", "MissingRuntimeClass"])
        self.assertIn("third", data["findings"][-1]["message"])

    def test_unclassified_crash_has_precedence_over_companion(self):
        self.write("logs/latest.log", START + "GLFW error 65542\n")
        self.write("crash-reports/crash-latest.txt", "---- Minecraft Crash Report ----\n"
                   "Description: Ticking world\njava.lang.NullPointerException: test\n"
                   "    at net.example.Feature.run(Test.java:3)\n")
        data = run_analysis_payload(self.root, "zh")
        self.assertEqual([item["kind"] for item in data["findings"]], ["summary", "context"])
        self.assertIn("日志线索", data["overview_plain"]["message"])

    def test_do_not_open_old_game_log_or_unrelated_script_or_archive(self):
        self.write("logs/latest.log", START + OOM, -1000)
        self.write("logs/debug.log", START, -900)
        self.write("logs/2025-01-01-1.log.gz", gzip.compress(OOM.encode()), -3000)
        self.write("logs/kubejs/startup.log", "[ERR] script failed\n")
        self.write("crash-reports/crash-new.txt", "Loaded mods:\n- kubejs 6.1\nGLFW error 65542\n")
        previous = LogReader._read_bytes
        opened = []

        def read(reader, *args):
            opened.append(reader._log.file_name)
            return previous(reader, *args)

        with patch.object(LogReader, "_read_bytes", read):
            picked = select_logs(self.root)
        self.assertEqual(opened, ["crash-new.txt"])
        self.assertEqual(picked.payload()["ignored"], 4)

    def test_debug_without_colon_and_unrelated_version(self):
        self.write("logs/latest.log", START)
        self.write("logs/debug.log", "java.lang.StackOverflowError\n", 1)
        self.assertEqual([s.file_name for s in select_logs(self.root).logs], ["latest.log", "debug.log"])
        self.write("logs/debug.log", START.replace("1.21.1", "1.19.4") + OOM, 1)
        self.assertEqual([s.file_name for s in select_logs(self.root).logs], ["latest.log"])

    def test_explicit_files_not_mixed_with_prefilled_instance(self):
        self.write("logs/latest.log", START + OOM)
        old = self.write("crash-reports/crash-old.txt", "GLFW error 65542\n", -6000)
        other = self.write("old-reports/launcher.log", "Invalid maximum heap size: -Xmx0G", -12000)
        data = run_analysis_payload(self.root, "zh", [old, other, old])
        self.assertEqual(data["logs"], 2)
        self.assertEqual(data["env"]["loader"], "")
        self.assertEqual({item["title"] for item in data["findings"]},
                         {"OpenGLContextCreationFailed", "InvalidJvmArgument"})
        self.assertEqual([s["reason"] for s in data["selection"]["sources"]], ["manual", "manual"])
        self.assertEqual(select_logs(old).logs[0].path, old)
        self.assertEqual([x.path for x in select_logs(other, [old]).logs], [old])
        self.assertEqual([log.path for log in select_logs(self.root, [old.parent]).logs], [old])

    def test_debug_and_launcher_only_when_needed(self):
        self.write(".minecraft/logs/latest.log", START)
        self.write(".minecraft/logs/debug.log", "Caused by: java.lang.StackOverflowError: test\n", 1)
        self.write(".minecraft/launcher_log.txt", "Unrecognized VM option 'TEST'\n", -600)
        self.assertEqual([x["reason"] for x in select_logs(self.root).sources], ["latest", "fallback"])
        self.write(".minecraft/launcher_log.txt", "Unrecognized VM option 'TEST'\n", 600)
        self.assertEqual([x["reason"] for x in select_logs(self.root).sources], ["launcher"])

    def test_native_crash_and_script_companion(self):
        self.write("logs/latest.log", START + "KubeJS failed\n")
        self.write("logs/kubejs/startup.log", "[ERR] Error in 'startup_scripts/test.js'\n", -3)
        self.write("logs/crafttweaker.log", "[ERROR] test.zs", -1)
        self.assertEqual([x.file_name for x in select_logs(self.root).logs], ["latest.log", "startup.log"])
        crash = self.write("hs_err_pid12.log", "# Problematic frame:\n", 600)
        self.assertEqual([x.path for x in select_logs(self.root).logs], [crash])

    def test_copied_archives_never_displace_current_reports_or_launcher_errors(self):
        archive = gzip.compress((START + OOM).encode())
        for folder, filename, content, cause in (
            ("report", "crash-reports/crash-failure.txt", "GLFW error 65542\n", "OpenGLContextCreationFailed"),
            ("launcher", "launcher_log.txt", "Invalid maximum heap size: -Xmx0G\n", "InvalidJvmArgument"),
        ):
            path = self.write(f"{folder}/{filename}", content)
            self.write(f"{folder}/logs/2024-06-01-1.log.gz", archive, 2)
            self.write(f"{folder}/logs/debug-1.log.gz", archive, 1000)
            original = Path.open
            opened = []

            def track(p, *args, **kwargs):
                if p.is_relative_to(self.root):
                    opened.append(p.name)
                return original(p, *args, **kwargs)

            with patch.object(Path, "open", track):
                data = run_analysis_payload(self.root / folder, "zh")
            self.assertEqual(opened, [path.name])
            self.assertEqual(data["selection"]["ignored"], 2)
            self.assertEqual([f["title"] for f in data["findings"]], [cause])

    def test_latest_gzip_still_pairs_with_the_report_it_references(self):
        self.write("logs/latest.log.gz", gzip.compress(b"Crash report saved to: crash-failure.txt\n"))
        self.write("crash-reports/crash-failure.txt", OOM, -1000)
        self.write("logs/2024-06-01-1.log.gz", gzip.compress(START.encode()), 200)
        selection = select_logs(self.root)
        self.assertEqual([log.file_name for log in selection.logs], ["crash-failure.txt", "latest.log.gz"])
        self.assertEqual(selection.sources[0]["reason"], "referenced")

    def test_rolled_archives_order_by_date_then_numeric_sequence(self):
        from core.crash_analyser import has_analyzable_logs

        self.write("2025-01-01-1.log.gz", gzip.compress(OOM.encode()), 900)
        self.write("2026-02-01-9.log.gz", gzip.compress(OOM.encode()), 500)
        self.write("debug-1.log.gz", gzip.compress(OOM.encode()), 2000)
        self.write("2026-02-01-10.log.gz", gzip.compress((START + "[main/INFO]: Stopping!\n").encode()))
        self.assertTrue(has_analyzable_logs(self.root))
        previous = LogReader._read_bytes
        opened = []

        def track(reader, *args):
            opened.append(reader._log.file_name)
            return previous(reader, *args)

        with patch.object(LogReader, "_read_bytes", track):
            data = run_analysis_payload(self.root, "zh")
        self.assertEqual(opened, ["2026-02-01-10.log.gz"])
        self.assertTrue(data["selection"]["normal_stop"])
        self.assertEqual(data["selection"]["ignored"], 3)
        self.assertFalse(data["findings"])

    def test_multiple_normal_directories_do_not_combine_environments(self):
        exit_line = "[Render thread/INFO]: Stopping!\n"
        self.write("one/logs/latest.log", START + exit_line)
        self.write("two/logs/latest.log", "Java Version: 17\n" + exit_line)
        data = run_analysis_payload("", "zh", [self.root / "one", self.root / "two"])
        self.assertTrue(data["selection"]["normal_stop"])
        self.assertFalse(data["findings"])
        self.assertEqual(data["env"]["java_version"], "")
        self.assertEqual(data["env"]["mc_version"], "")

    def test_gzip_archive_and_corrupt_newest(self):
        self.write("logs/2026-01-01-1.log.gz", gzip.compress(OOM.encode()), -3000)
        self.write("logs/2026-02-01-1.log.gz", gzip.compress(START.encode())[:-6])
        data = run_analysis_payload(self.root, "zh")
        self.assertEqual(data["logs"], 1)
        self.assertEqual(data["selection"]["unreadable"], 1)
        self.assertEqual(data["findings"][0]["title"], "OutOfMemoryError")

    def test_bounded_reads_keep_header_and_last_exception(self):
        text = (START + "quiet\n" * 250000 + OOM).encode()
        for path, data in (("logs/latest.log", text), ("reports/2026-02-01-1.log.gz", gzip.compress(text))):
            file = self.write(path, data)
            result = select_logs(file.parent)
            self.assertTrue(result.sources[0]["truncated"])
            sample = result.logs[0].reader.read_all()
            self.assertIn(START, sample)
            self.assertIn(OOM, sample)
            self.assertLess(len(sample), 1_050_000)
            self.assertFalse(select_logs(file).sources[0]["truncated"])

    def test_explicit_file_overrides_directory_and_wrong_instance(self):
        (self.root / "mods").mkdir()
        (self.root / "mods" / "broken.jar").write_bytes(b"")
        self.write("logs/latest.log", START + OOM)
        other = self.write("elsewhere/other/logs/latest.log", START + OOM + START + "OK\n")
        data = run_analysis_payload(self.root, "zh", [other.parent, other])
        self.assertEqual(data["logs"], 1)
        self.assertEqual(data["env"]["mod_root"], "")
        self.assertEqual(data["selection"]["sources"][0]["reason"], "manual")
        self.assertEqual([item["title"] for item in data["findings"]], ["OutOfMemoryError"])

    def test_empty_broken_and_loose_archives(self):
        self.write("logs/latest.log", "")
        self.write("logs/debug.log", "  \n", -1)
        broken = self.write("other/logs/2026-01-01-1.log.gz", b"not gzip")
        empty = self.write("empty.txt", "")
        other = self.write("loose/logs/unusual.txt", "---- Minecraft Crash Report ----\n" + OOM)
        self.assertEqual(select_logs(self.root).unreadable, 1)
        self.assertEqual(select_logs("", [broken, empty, self.root / "gone"]).unreadable, 3)
        self.assertEqual(select_logs(other.parent).sources[0]["reason"], "report")

    def test_flat_folder_and_empty_files(self):
        self.write("latest.log", START + OOM)
        self.write("crash-empty.txt", "")
        self.assertEqual([item.file_name for item in select_logs(self.root).logs], ["latest.log"])


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "logs").mkdir()

    def analyse(self, text, lang="zh", name="latest.log"):
        path = self.root / "logs" / name
        path.write_text(text, encoding="utf-8")
        return run_analysis_payload(self.root, lang)

    def test_memory_advice_is_specific_and_not_contradictory(self):
        cases = {
            "NativeThreadExhausted": "java.lang.OutOfMemoryError: unable to create new native thread",
            "DirectBufferExhausted": "java.lang.OutOfMemoryError: Cannot reserve 8192 bytes of direct buffer memory",
            "MetaspaceExhausted": "java.lang.OutOfMemoryError: Metaspace",
            "HeapReservationFailed": "Could not reserve enough space for 2097152KB object heap\n"
                                     "Error: Could not create the Java Virtual Machine.",
        }
        for name, text in cases.items():
            for lang in ("zh", "en"):
                with self.subTest(name=name, lang=lang):
                    data = self.analyse(text, lang)
                    self.assertEqual([item["title"] for item in data["findings"]], [name])
                    self.assertNotIn("$", data["findings"][0]["message"])
                    self.assertNotIn("Increase the max RAM", data["overview_plain"]["message"])

    def test_missing_class_caller_and_nested_cause(self):
        text = ("Caused by: java.lang.NoClassDefFoundError: org/foo/api/Bridge\n"
                "    at TRANSFORMER/example@1.2/com.example.Boot.init(Boot.java:8) ~[example.jar:?]\n"
                "Caused by: java.lang.ClassNotFoundException: org.foo.api.Bridge\n"
                "    at java.base/java.lang.ClassLoader.findClass(ClassLoader.java:2)\n")
        hit = self.analyse(text)["findings"][0]
        self.assertEqual(hit["title"], "MissingRuntimeClass")
        self.assertIn("example.jar", hit["message"])
        self.assertIn("org.foo.api.Bridge", hit["message"])
        self.assertIn("example.jar", hit["plain_message"])

    def test_optional_class_warning_not_a_missing_dependency(self):
        for text in ("[main/WARN]: java.lang.ClassNotFoundException: org.foo.api.Bridge\n",
                     "java.lang.NoClassDefFoundError: Could not initialize class foo.Bar\n",
                     "java.lang.ClassNotFoundException: org.foo.api.Bridge\n"):
            self.assertFalse(self.analyse(text)["findings"])

    def test_wrapped_cause_keeps_entrypoint_out_of_main_diagnosis(self):
        data = self.analyse("java.lang.RuntimeException: Could not execute entrypoint stage 'client' "
                            "due to errors, provided by 'sample'!\n"
                            "Caused by: java.lang.NoClassDefFoundError: test/missing/Dependency\n"
                            "    at knot//com.example.Mod.init(Mod.java:5) ~[sample.jar:?]\n")
        self.assertEqual([(i["title"], i["kind"]) for i in data["findings"]], [
            ("MissingRuntimeClass", "rule"), ("FabricModEntrypointError", "context")])
        self.assertIn("test.missing.Dependency", data["overview_plain"]["message"])
        self.assertNotIn("另外还查出", data["overview_plain"]["message"])

    def test_truncated_root_cause_and_recovered_class_warning(self):
        text = ("[pool/ERROR]: java.lang.RuntimeException: wrapped\n"
                "[pool/ERROR]:     at knot//net.example.Entry.go(Entry.java:2)\n"
                "Caused by: java.lang.IllegalStateException: final clue")
        hit = self.analyse(text)["findings"][0]
        self.assertIn("final clue", hit["message"])
        self.assertNotIn("大概率", hit["plain_message"])
        warning = ("[main/WARN]: optional feature not installed\n"
                   "java.lang.ClassNotFoundException: mod.optional.Bridge\n"
                   "    at net.example.Compatibility.tryLoad(Foo.java:4)\n")
        self.assertFalse(self.analyse(warning)["findings"])

    def test_forge_dependency_table_without_runtime_header(self):
        text = ("Mod ID: 'base', Requested by: 'machines', Expected range: '[3.0,)', "
                "Actual version: '[MISSING]'\n")
        for lang in ("zh", "en"):
            data = self.analyse(text, lang)
            self.assertEqual([f["title"] for f in data["findings"]], ["ModRequirements"])
            self.assertIn("machines → base [3.0,)", data["overview_plain"]["message"])
            self.assertIn("[MISSING]", data["findings"][0]["message"])
        self.assertFalse(self.analyse("[main/DEBUG]: " + text)["findings"])

    def test_raw_mod_requirement_block_escaped(self):
        text = ("Failure message: Mod example requires widget 1.2 or above <test>\n"
                "    Currently, widget is not installed\n")
        hit = self.analyse(text)["findings"][0]
        self.assertEqual(hit["title"], "ModRequirements")
        self.assertIn("example → widget", hit["message"])
        self.assertIn("not installed", hit["message"])
        self.assertIn("&lt;test&gt;", hit["message"])

    def test_stack_native_and_disk(self):
        text = "java.lang.StackOverflowError\n" + "    at example.Recursion.run(Foo.java:4)\n" * 12
        hit = self.analyse(text, "en")["findings"][0]
        self.assertEqual(hit["title"], "StackOverflow")
        self.assertIn("example.Recursion.run × 12", hit["message"])
        hit = self.analyse("java.lang.UnsatisfiedLinkError: /local/path/lwjgl.dll: Access is denied")["findings"][0]
        self.assertEqual(hit["title"], "NativeLibraryLink")
        self.assertIn("lwjgl.dll", hit["message"])
        self.assertNotIn("/local", hit["message"])
        for reason in ("磁盘空间不足。", "No space left on device"):
            self.assertEqual(self.analyse("java.io.IOException: " + reason)["findings"][0]["title"], "DiskSpaceEnded")

    def test_launch_class_is_not_a_mod_dependency(self):
        for lang, prefix in (("zh", "错误: 找不到或无法加载主类"), ("en", "Error: Could not find or load main class")):
            text = prefix + " net.minecraft.client.main.Main\nCaused by: java.lang.ClassNotFoundException: net.minecraft.client.main.Main\n"
            data = self.analyse(text, lang, "launcher_log.txt")
            self.assertEqual([s["title"] for s in data["findings"]], ["MissingLaunchClass"])
            self.assertIn("net.minecraft.client.main.Main", data["findings"][0]["message"])

    def test_game_class_version_is_not_blame_for_a_mod(self):
        text = ("java.lang.UnsupportedClassVersionError: net/minecraft/client/main/Main has been compiled "
                "by a more recent version of the Java Runtime (class file version 65.0), this version "
                "of the Java Runtime only recognizes class file versions up to 61.0")
        hit = self.analyse(text, "en", "debug.log")["findings"][0]
        self.assertEqual(hit["title"], "UnsupportedClassVersion")
        self.assertIn("Game class", hit["message"])
        self.assertIn("21", hit["message"])
        self.assertIn("17", hit["message"])
        dotted = self.analyse(text.replace("/", "."), "en", "debug.log")
        self.assertIn("requires Java 21", dotted["overview_plain"]["message"])

    def test_static_risks_do_not_hide_actual_failure_or_exception_chain(self):
        (self.root / "mods").mkdir()
        (self.root / "mods" / "broken.jar").write_bytes(b"")
        data = self.analyse(OOM)
        self.assertEqual([x["kind"] for x in data["findings"]], ["rule", "health"])
        self.assertNotIn("broken.jar", data["overview_plain"]["message"])
        data = self.analyse("java.lang.RuntimeException: stage\n"
                            "    at knot//abc.outer.Run.start(Run.java:91)\n"
                            "Caused by: java.lang.IllegalStateException: inner\n"
                            "    at TRANSFORMER/inner@1.0/net.example.Feature.run(F.java:20)\n"
                            "Caused by: java.lang.NullPointerException: pinpoint\n    ... 2 more\n")
        hit = data["findings"][0]
        self.assertEqual(hit["kind"], "summary")
        self.assertIn("pinpoint", hit["message"])
        self.assertIn("Feature.run", hit["message"])
        data = self.analyse(START)
        self.assertEqual(data["findings"][0]["kind"], "health")
        self.assertNotIn("最可能的原因", data["overview_plain"]["message"])


if __name__ == "__main__":
    unittest.main()
