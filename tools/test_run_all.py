"""测试运行器自身的筛选、输出和退出状态，不启动真实测试套件。"""
import io
import sys
import unittest
from concurrent.futures import Future
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_all as runner


class RunnerTests(unittest.TestCase):
    def run_cli(self, *args, fail=None):
        def fake(path):
            ok = path.stem != fail
            return dict(模块=path.stem, 通过=ok, 耗时=1.0, 用例="2",
                        输出="ok" if ok else "traceback-example", 失败=[])

        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output), \
                patch.object(runner, "跑一个", side_effect=fake) as start, \
                patch.object(runner, "写历史") as save:
            code = runner.main(["run_all.py", *args])
            self.assertEqual(save.called, start.called)
        return code, output.getvalue(), start.call_count

    def test_full_and_qt_scopes(self):
        files = sorted(runner.测试目录.glob("test_*.py"))
        self.assertEqual(runner.收集([]), files)
        self.assertEqual(runner.收集(["qt"]), [f for f in files if "qt" in f.name])

    def test_union_preview(self):
        code, out, count = self.run_cli("qt_mod_style", "-j2", "search_icons", "mod_style", "--list")
        self.assertEqual((code, count), (0, 0))
        self.assertEqual(out.count("test_qt_mod_style.py"), 1)
        self.assertIn("test_search_icons.py", out)

    def test_no_silent_partial_run(self):
        for args, expected in [(("qt", "no_such_suite"), 1), (("-j0",), 2),
                               (("--jobs=9",), 2), (("--misspelled",), 2), (("--help",), 0)]:
            with self.subTest(args=args):
                code, _, count = self.run_cli(*args)
                self.assertEqual((code, count), (expected, 0))

    def test_summary_and_verbose(self):
        code, out, count = self.run_cli("qt_mod_style", "search_icons", "--jobs=2")
        self.assertEqual((code, count), (0, 2))
        self.assertIn("4 项用例", out)
        self.assertNotIn("[PASS]", out)
        self.assertIn("[PASS]", self.run_cli("qt_mod_style", "-v")[1])

    def test_failure_keeps_traceback_and_exact_rerun(self):
        code, out, count = self.run_cli("qt_main_widgets", fail="test_qt_main_widgets")
        self.assertEqual((code, count), (1, 2))
        self.assertIn("[FAIL]", out)
        self.assertIn("traceback-example", out)
        args = out.split("python tools/run_all.py ")[-1].split()
        self.assertEqual(args, ["test_qt_main_widgets.py", "-j", "1"])
        self.assertEqual(self.run_cli(*args)[2], 1)

    def test_slow_file_reports_progress_without_sleep(self):
        f = Future()
        f.set_running_or_notify_cancel()
        output = io.StringIO()
        with patch.object(runner, "wait", side_effect=[(set(), {f}), ({f}, set())]), \
                patch.object(runner.time, "monotonic", side_effect=[0, 30, 30, 32]), \
                redirect_stdout(output):
            self.assertEqual(list(runner.完成顺序({f: Path("slow.py")}, 0)), [f])
        self.assertIn("0/1", output.getvalue())
        self.assertIn("slow", output.getvalue())
