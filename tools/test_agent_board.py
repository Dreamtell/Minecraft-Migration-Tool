# -*- coding: utf-8 -*-
"""tools/agent_board.py 的回归测试（临时目录隔离，不碰真实 .agent_board）。"""

import datetime
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import agent_board as board


class AgentBoardTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.board_dir = self.root / ".agent_board"
        # 造几个目录和文件供 normalize_scope 识别目录
        (self.root / "docs").mkdir()
        (self.root / "docs" / "HANDOFF.md").write_text("hi", encoding="utf-8")
        (self.root / "Minecraft迁移工具" / "ui" / "qt_main").mkdir(parents=True)
        (self.root / "Minecraft迁移工具" / "ui" / "qt_main" / "history.py").write_text("", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, *argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = board.main(["--board-dir", str(self.board_dir), *argv], repo_root=self.root)
        return rc, buf.getvalue()

    def test_claim_conflict_and_directory_overlap(self):
        rc, _ = self._run(
            "claim", "claude-qt", "-t", "改历史窗",
            "-f", "Minecraft迁移工具/ui/qt_main/history.py",
        )
        self.assertEqual(rc, 0)

        # 另一个 agent 试图认领同一文件 → 被拦截
        rc, out = self._run(
            "claim", "agy-1", "-t", "也想改历史窗",
            "-f", "Minecraft迁移工具\\ui\\qt_main\\history.py",
        )
        self.assertEqual(rc, 1)
        self.assertIn("CONFLICT", out)
        self.assertIn("claude-qt", out)

        # 试图认领其父目录 → 同样被拦截
        rc, out = self._run(
            "claim", "agy-1", "-t", "整目录重构",
            "-f", "Minecraft迁移工具/ui/qt_main/",
        )
        self.assertEqual(rc, 1)
        self.assertIn("CONFLICT", out)

        # 认领不相交的目录 → 允许
        rc, _ = self._run("claim", "agy-docs", "-t", "更新文档", "-f", "docs/")
        self.assertEqual(rc, 0)

        # check 排除自己不报错，检查别人占的文件报错
        rc, _ = self._run("check", "--as", "agy-docs", "docs/HANDOFF.md")
        self.assertEqual(rc, 0)
        rc, _ = self._run("check", "--as", "agy-docs", "Minecraft迁移工具/ui/qt_main/history.py")
        self.assertEqual(rc, 1)

    def test_add_drop_done_releases_claim(self):
        rc, _ = self._run("claim", "a1", "-t", "t1", "-f", "docs/HANDOFF.md")
        self.assertEqual(rc, 0)
        rc, _ = self._run("add-files", "a1", "README.md")
        self.assertEqual(rc, 0)

        rec = board.load_record(self.board_dir, "a1")
        self.assertEqual(rec["files"], ["docs/HANDOFF.md", "README.md"])

        rc, _ = self._run("drop-files", "a1", "docs/HANDOFF.md")
        self.assertEqual(rc, 0)
        rc, _ = self._run("check", "--as", "a2", "docs/HANDOFF.md")
        self.assertEqual(rc, 0)

        # 收工后释放剩余文件
        rc, _ = self._run("done", "a1", "--note", "已提交")
        self.assertEqual(rc, 0)
        rc, _ = self._run("check", "--as", "a2", "README.md")
        self.assertEqual(rc, 0)
        rec = board.load_record(self.board_dir, "a1")
        self.assertEqual(rec["status"], "done")
        self.assertEqual(rec["files"], [])

    def test_stale_heartbeat_does_not_block(self):
        rc, _ = self._run("claim", "ghost", "-t", "断联任务", "-f", "docs/HANDOFF.md")
        self.assertEqual(rc, 0)

        # 把心跳改成 2 小时前
        path = self.board_dir / "ghost.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        old = (datetime.datetime.now().astimezone() - datetime.timedelta(hours=2)).replace(microsecond=0)
        data["heartbeat"] = old.isoformat()
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

        # 默认 45 分钟超时，不再阻塞新 agent
        rc, _ = self._run("claim", "new-agent", "-t", "接手文档", "-f", "docs/HANDOFF.md")
        self.assertEqual(rc, 0)

        # status json 里 ghost 应归入 stale
        rc, out = self._run("status", "--no-git", "--json")
        self.assertEqual(rc, 0)
        payload = json.loads(out)
        self.assertEqual([r["agent"] for r in payload["active"]], ["new-agent"])
        self.assertEqual([r["agent"] for r in payload["stale"]], ["ghost"])

        # prune 清掉超时的旧记录，不误删活跃记录
        rc, _ = self._run("prune", "--older-than-min", "60")
        self.assertEqual(rc, 0)
        self.assertFalse((self.board_dir / "ghost.json").exists())
        self.assertTrue((self.board_dir / "new-agent.json").exists())

    def test_notes_and_ping_show_in_status(self):
        self._run("claim", "a1", "-t", "修历史窗", "-f", "Minecraft迁移工具/ui/qt_main/history.py")
        rc, _ = self._run("note", "a1", "改完请帮我跑全量测试", "--to", "a2")
        self.assertEqual(rc, 0)
        rc, _ = self._run("ping", "a1", "-s", "paused", "--note", "等用户确认")
        self.assertEqual(rc, 0)

        rc, out = self._run("status", "--no-git", "--json")
        self.assertEqual(rc, 0)
        payload = json.loads(out)
        self.assertEqual(payload["active"][0]["status"], "paused")
        texts = [n["text"] for n in payload["recent_notes"]]
        self.assertIn("改完请帮我跑全量测试", texts)
        self.assertIn("等用户确认", texts)

    def test_normalize_scope_handles_absolute_and_dir(self):
        abs_file = str(self.root / "docs" / "HANDOFF.md")
        self.assertEqual(board.normalize_scope(abs_file, self.root), "docs/HANDOFF.md")
        self.assertEqual(board.normalize_scope("docs", self.root), "docs/")
        self.assertTrue(board.scopes_overlap("docs/", "docs/HANDOFF.md"))
        self.assertFalse(board.scopes_overlap("docs/HANDOFF.md", "docs/HANDOFF-qt-main.md"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
