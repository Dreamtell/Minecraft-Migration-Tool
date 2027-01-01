"""中英文数据分段与分级的回归，独立于 Qt 和主题。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))
from ui.data_tokens import latency_kind, spans  # noqa: E402


def tokens(text):
    return [(text[a:b], kind) for a, b, kind in spans(text)]


class DataTokenTests(unittest.TestCase):
    def test_paths_preserve_data(self):
        for path in (r"D:\我的游戏\Forge 1.20.1\mods\missing-2.4.jar", r"\\host\共享\新世界",
                     "mods/a-1.20.1.jar", "serverconfig/file-37.toml", "r.-1.2.mca",
                     "../logs/latest.log", "我的模组-2.0.jar", "https://example.org/mod?id=3&v=4"):
            with self.subTest(path=path):
                self.assertEqual(tokens(f"打开「{path}」。"), [(path, "path")])

    def test_keys_and_values(self):
        self.assertEqual(tokens("Mod ID: appleskin · 类型：Forge · 存档: 新的世界"), [
            ("Mod ID", "key"), ("appleskin", "id"), ("类型", "key"), ("Forge", "id"),
            ("存档", "key"), ("新的世界", "id")])
        self.assertEqual(tokens("Y=-64, InhabitedTime > 30m · show_all=true"), [
            ("Y", "key"), ("-64", "number"), ("InhabitedTime", "key"), ("30m", "number"),
            ("show_all", "key"), ("true", "id")])
        self.assertEqual(tokens("{mod_id} minecraft:stone 1.20.1"), [
            ("{mod_id}", "id"), ("minecraft:stone", "id"), ("1.20.1", "id")])

    def test_numbers_and_units(self):
        self.assertEqual(tokens("1,024 个，12.5 MiB/s · 42% · 3/8 · 15:13:05"), [
            (s, "number") for s in ("1,024", "12.5 MiB/s", "42%", "3", "8", "15:13:05")])
        self.assertIn(("2959.7 MB", "number"), tokens("复制失败 2959.7 MB"))
        self.assertEqual(tokens(r"C:\Game Files\mods\a.jar (12.5 MiB)"),
                         [(r"C:\Game Files\mods\a.jar", "path"), ("12.5 MiB", "number")])

    def test_project_metadata(self):
        for text in ("作者 某人 · 许可证 MIT · 下载 2.3亿 · 关注 175.2万",
                     "By Team Name · License MIT · 2.3M downloads · 175.2k followers"):
            self.assertEqual([kind for _, kind in tokens(text)], ["id", "id", "number", "number"])
        for part in ("2.3亿", "175.2万", "2.3M", "175.2k"):
            self.assertEqual(tokens(part), [(part, "number")])
        for part in ("Forge", "Fabric", "Quilt", "NeoForge", "Forge-1.20.1-47.4.22"):
            self.assertEqual(tokens(part), [(part, "id")])
        for part in ("精确匹配", "Exact match"):
            self.assertEqual(tokens("Modrinth  ·  " + part)[-1], (part, "good"))
        self.assertEqual(tokens("No exact match"), [])

    def test_inverted_selection_and_setting_state(self):
        for text in ("已选 ∞（反选，主世界）", "Inverted selection (∞) · Overworld"):
            self.assertEqual(tokens(text), [("∞", "number")])
        for state, kind in (("已开启", "good"), ("未开启", "warn"), ("ON", "good"), ("OFF", "warn")):
            with self.subTest(state=state):
                self.assertEqual(tokens(f"效果（{state}）：★ create-1.20.1-6.0.9.jar"),
                                 [(state, kind), ("create-1.20.1-6.0.9.jar", "path")])
        self.assertEqual(tokens("Click on the icon to turn it off."), [])

    def test_negated_status_and_paths(self):
        for state in ("未成功", "未通过", "没有通过", "没成功", "not successful", "not passed",
                      "did not succeed", "did not pass", "unsuccessful", "not reachable"):
            with self.subTest(state=state):
                self.assertEqual(tokens("状态：" + state), [("状态", "key"), (state, "bad")])
        for state in ("not enabled", "Not Enabled", "未启用", "已关闭"):
            self.assertEqual(tokens(state), [(state, "warn")])
        for path in ("mods/未成功.jar", r"D:\已开启\not enabled\未通过.json", "未开启.toml", "mods/ON.jar"):
            self.assertEqual(tokens(path), [(path, "path")])

    def test_status_counts(self):
        for text, kind in (("缺失 0", "good"), ("不可读 0 个", "good"), ("0 个错误", "good"),
                           ("errors: 0", "good"), ("0 warnings", "good"), ("成功 15", "good"),
                           ("2 duplicates", "warn"), ("3 项提醒", "warn"), ("坏区域 2 个", "bad"),
                           ("3 errors", "bad"), ("missing: 7", "bad"), ("失败 1,034", "bad")):
            with self.subTest(text=text):
                self.assertEqual([k for _, k in tokens(text)], [kind, kind])

    def test_neighboring_counts_and_negations(self):
        for text in ("0 warnings 3 errors 4 skipped", "缺失 0 失败 3 跳过 4"):
            self.assertEqual([k for _, k in tokens(text)], ["good"] * 2 + ["bad"] * 2 + ["warn"] * 2)
        for text in ("not connected", "does not exist", "未连通", "备份失败：", "status:failed"):
            self.assertEqual(tokens(text)[-1][1], "bad")
        for text in ("no errors", "未发现异常", "无重复", "正常退出"):
            self.assertEqual(tokens(text)[-1][1], "good")
        self.assertEqual(tokens("命中 2 条 · 3 hits"), [("2", "number"), ("3", "number")])

    def test_migration_outcome(self):
        for result in ("有失败", "部分失败", "全部失败", "Some failed", "Partial failure"):
            self.assertEqual(tokens("迁移结束：" + result)[-1], (result, "bad"))
        for result in ("成功", "全部成功", "没有失败", "Succeeded"):
            self.assertEqual(tokens("Migration finished: " + result)[-1], (result, "good"))

    def test_migration_log_actions(self):
        for prefix, action in (("⏭️ 目标已存在，按设置跳过: ", "跳过"),
                               ("⏭️ Already in the target, skipping per settings: ", "skipping")):
            for path in ("config/mode.json", "config/定位错误.json", "mods/errors.jar"):
                self.assertEqual(tokens(prefix + path), [(action, "warn"), (path, "path")])
        self.assertEqual(tokens("存在 15"), [("存在", "good"), ("15", "good")])
        for line in ("⚠️ 迁移完成但有 1 个条目出错(点「📍 定位错误」查看)",
                     '⚠️ Migration finished with 1 failed entries (click "📍 Locate errors")',
                     "⚠️ 模拟运行有 1 个条目出错，未改动游戏文件",
                     "⚠️ Dry run found errors in 1 entries. No game files were changed."):
            with self.subTest(line=line):
                self.assertEqual([k for _, k in tokens(line)], ["bad", "bad"])
                self.assertIn(("1", "bad"), tokens(line))
                self.assertIn(("0", "good"), tokens(line.replace("1", "0")))

    def test_migration_confirmation(self):
        for text in ("新增 4 · 覆盖 1 · 移走 2 · 已跳过 3 · 冲突 4",
                     "Add 4 · Replace 1 · Move aside 2 · Skip 3 · Conflicts 4"):
            self.assertEqual([k for _, k in tokens(text)], ["number"] + ["warn"] * 8)
        self.assertEqual(tokens("已跳过"), [("已跳过", "warn")])
        self.assertEqual(tokens("Overwrite"), [("Overwrite", "warn")])

    def test_latency_only(self):
        self.assertEqual([latency_kind(n) for n in (None, -1, float("nan"), float("inf"), 0, 149, 150, 499, 500)],
                         ["number"] * 4 + ["good"] * 2 + ["warn"] * 2 + ["bad"])
        for text, value, kind in (("耗时 500 ms", "500 ms", "number"), ("Modrinth: 210 ms", "210 ms", "warn"),
                                  ("延迟 500 毫秒", "500 毫秒", "bad"), ("Ping: 30ms", "30ms", "good")):
            self.assertIn((value, kind), tokens(text))

    def test_python_offsets_and_order(self):
        text = "🔎 存在 15 · 缺失 0 · 重复 2\n📦 已复制: mods/🐟.jar"
        ranges = spans(text)
        self.assertIsInstance(ranges, tuple)
        self.assertEqual(ranges[0], (2, 4, "good"))
        self.assertEqual(tokens(text)[-1], ("mods/🐟.jar", "path"))
        self.assertTrue(all(a < b <= len(text) for a, b, _ in ranges))
        self.assertTrue(all(a[1] <= b[0] for a, b in zip(ranges, ranges[1:])))

    def test_prose_and_long_non_matches(self):
        for text in ("", "请先选择一个存档。", "Pick a folder to continue.", "a" * 100_000):
            self.assertEqual(spans(text), ())


if __name__ == "__main__":
    unittest.main()
