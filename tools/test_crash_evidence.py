"""诊断详情使用同一次分析的样本、来源与规则位置。"""
import gzip
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))
from _testcfg import use_temp_config
use_temp_config("mctool-evidence-")

from core.crash_analyser import Log, LogReader, LogType, analyse, from_logs
from core.crash_analyser.evidence import collect_evidence
from core.crash_analyser.runner import run_analysis_payload


START = "Loading Minecraft 1.20.1 with Fabric Loader 0.15.11\n"
OOM = "java.lang.OutOfMemoryError: Java heap space"
FRAME = "    at knot//org.example.Boot.init(Boot.java:42) ~[sample.jar:?]"
MISSING = "Caused by: java.lang.NoClassDefFoundError: org/foo/api/Bridge"
MIXIN = "Caused by: org.spongepowered.asm.mixin.throwables.ClassMetadataNotFoundException: missing.Mod"


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def log(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        data = text.encode("utf-8")
        path.write_bytes(gzip.compress(data) if name.endswith(".gz") else data)
        return path

    def assert_location(self, data, title, number, expected):
        item = next(f for f in data["findings"] if f["title"] == title)
        ref, = item["evidence"]
        self.assertEqual(ref["line"], number)
        self.assertIn(expected, dict(data["excerpts"][ref["source"]]["rows"])[number])
        return ref

    def test_shared_source_distinct_rules_and_snapshot(self):
        body = "java.lang.RuntimeException: Could not execute entrypoint stage 'main' due to errors, provided by 'demo'!\n"
        log = self.log("latest.log", body + FRAME + "\n" + MISSING + "\n" + FRAME +
                       "\nCaused by: java.lang.ClassNotFoundException: org.foo.api.Bridge\n")
        with patch.object(LogReader, "_read_bytes", autospec=True, side_effect=LogReader._read_bytes) as reads:
            data = run_analysis_payload("", "zh", [log])
            self.assertEqual(reads.call_count, 1)
        log.unlink()
        self.assertEqual(len(data["excerpts"]), 1)
        self.assertEqual(json.loads(json.dumps(data)), data)
        ref = self.assert_location(data, "MissingRuntimeClass", 3, MISSING)
        self.assertIn("NoClassDefFoundError", ref["pattern"])
        self.assert_location(data, "FabricModEntrypointError", 1, "entrypoint")
        self.assertEqual(data["findings"][0]["rule_type"], "extended")

    def test_session_trim_and_focus_preserve_original_numbers(self):
        self.log("logs/latest.log", START + OOM + "\n" + START +
                 "[Audio/WARN]: driver fallback\n[main/FATAL]: Unreported exception thrown!\n" +
                 MISSING + "\n" + FRAME)
        data = run_analysis_payload(self.root, "en")
        self.assertTrue(data["selection"]["sources"][0]["focused"])
        self.assert_location(data, "MissingRuntimeClass", 6, MISSING)
        sample, = data["excerpts"]
        self.assertEqual(sample["rows"][0][0], 5)
        self.assertTrue(sample["partial"])
        self.assertFalse(sample["sample_numbers"])
        self.assertNotIn(OOM, str(sample))

    def test_same_names_are_isolated(self):
        first = self.log("a/latest.log", OOM)
        second = self.log("b/latest.log", "header\n" + OOM)
        data = run_analysis_payload("", "zh", [first, second])
        self.assertEqual([f["logs"] for f in data["findings"]], [["[1] latest.log"], ["[2] latest.log"]])
        self.assertEqual([(r["source"], r["line"]) for f in data["findings"] for r in f["evidence"]],
                         [(0, 1), (1, 2)])

    def test_merged_rule_keeps_both_locations_and_uses_actual_mixin_source(self):
        logs = [Log(self.log("crash.txt", "header\n" + MIXIN + "\n" + OOM), LogType.CRASH_REPORT),
                Log(self.log("latest.log", OOM), LogType.LOG)]
        ctx = from_logs(logs)
        findings = analyse(logs, ctx, language="en", include_generic=False)
        excerpts, refs = collect_evidence(logs, findings)
        by_rule = {f.reason_name: r for f, r in zip(findings, refs)}
        self.assertEqual([(r["source"], r["line"]) for r in by_rule["OutOfMemoryError"]], [(0, 3), (1, 1)])
        self.assertEqual([(r["source"], r["line"]) for r in by_rule["MixinApply"]], [(0, 2)])
        self.assertEqual(len(excerpts), 2)

    def test_summary_uses_actual_chain_not_an_unrelated_later_warning(self):
        cause = "Caused by: java.lang.IllegalStateException: same"
        text = "java.lang.RuntimeException: outer\n" + FRAME + "\n" + cause + "\n" + FRAME
        log = self.log("latest.log", text + "\n[main/WARN]: " + cause)
        data = run_analysis_payload("", "en", [log])
        item, = data["findings"]
        self.assertEqual(item["kind"], "summary")
        self.assertFalse(item["rule_type"])
        self.assert_location(data, item["title"], 3, cause)

    def test_crash_report_mod_section_and_native_problematic_frame(self):
        crash = self.log("crash-1.txt", "---- Minecraft Crash Report ----\nDescription: Mod loading error has occurred\n"
                         "java.lang.Exception: Mod Loading has failed\n-- MOD demo --\n"
                         "Failure message: issue\nCaused by: java.lang.IllegalStateException: state\n" + FRAME)
        native = self.log("hs_err_pid123.log", "# SIGSEGV\n# Problematic frame:\n# C  [unknown.so+0x42]\n")
        data = run_analysis_payload("", "zh", [crash, native])
        summaries = [i for i in data["findings"] if i["kind"] == "summary"]
        self.assertEqual([i["evidence"][0]["line"] for i in summaries], [6, 3])

    def test_even_large_inputs_keep_distant_hits_and_clip_long_lines(self):
        log = self.log("latest.log", "context\n" * 900 + ("x" * 9000) + OOM +
                       "\n" + "padding\n" * 1000 + " " * 3000 + MISSING + "\n" + FRAME + "\n" + "trailing\n" * 800)
        data = run_analysis_payload("", "en", [log])
        sample, = data["excerpts"]
        self.assertLessEqual(len(sample["rows"]), 320)
        self.assertTrue(sample["partial"])
        for rule, line, text in (("OutOfMemoryError", 901, OOM), ("MissingRuntimeClass", 1902, MISSING)):
            ref = self.assert_location(data, rule, line, text)
            self.assertTrue(dict(sample["rows"])[line][ref["column"]:].startswith(text))
        self.assertIn(FRAME, dict(sample["rows"])[1903])
        self.assertLessEqual(max(len(s) for _, s in sample["rows"]), 1202)

    def test_gzip_truncation_has_sample_numbers(self):
        self.log("logs/latest.log.gz", ("abcdefghij" * 100 + "\n") * 1200 + OOM + "\n")
        data = run_analysis_payload(self.root, "zh")
        self.assertTrue(data["excerpts"][0]["sample_numbers"])
        item = data["findings"][0]
        self.assert_location(data, item["title"], item["evidence"][0]["line"], OOM)

    def test_no_hit_and_private_launch_arguments(self):
        log = self.log("latest.log", "hello <init> & world\n--accessToken, HIDDEN1\n"
                       'args {"access_token": "HIDDEN2"}\nAuthorization: Bearer HIDDEN3\n'
                       "--session lock-HIDDEN5\n--token unexpected-HIDDEN6\n"
                       "--password " + "HIDDEN4" * 800 + "\n")
        data = run_analysis_payload("", "zh", [log])
        self.assertEqual(data["findings"], [])
        sample, = data["excerpts"]
        self.assertTrue(sample["redacted"])
        self.assertNotIn("HIDDEN", str(sample))
        self.assertIn("<init>", str(sample))

    def test_small_logs_keep_all_lines_and_large_logs_keep_both_ends(self):
        for size in (1, 19, 21, 46, 125, 320, 500):
            for anchor in (None, 1, size):
                with self.subTest(size=size, anchor=anchor):
                    text = "\n".join(OOM if n == anchor else f"row {n}" for n in range(1, size + 1))
                    log = self.log("latest.log", text)
                    sample, = run_analysis_payload("", "zh", [log])["excerpts"]
                    rows = dict(sample["rows"])
                    self.assertEqual(len(rows), min(320, size))
                    self.assertIn(1, rows)
                    self.assertIn(size, rows)
                    self.assertEqual(sample["partial"], size > 320)

    def test_combined_budget_and_unrelated_session_lock_text(self):
        logs = [Log(self.log(f"{n}/latest.log", "Failed to check session lock\n" +
                             ("文" * 1300 + "\n") * 360), LogType.LOG) for n in range(15)]
        samples, refs = collect_evidence(logs, [])
        self.assertEqual(refs, [])
        self.assertLessEqual(sum(len(s["rows"]) for s in samples), 4096)
        self.assertLessEqual(sum(len(t.encode()) + 16 for s in samples for _, t in s["rows"]), 768 * 1024)
        for sample in samples:
            self.assertIn("session lock", sample["rows"][0][1])
            self.assertFalse(sample["redacted"])

    def test_instance_only_rule_does_not_blame_random_errors(self):
        log = self.log("latest.log", "Loading Minecraft 1.21 with Fabric Loader 0.16.0\n[main/ERROR]: unrelated\n")
        data = run_analysis_payload("", "zh", [log])
        version = next(i for i in data["findings"] if i["title"] == "Version1_21")
        self.assertIsNone(version["evidence"][0]["line"])


if __name__ == "__main__":
    unittest.main()
