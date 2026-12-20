"""迁移档案与目标实例历史的一致性。仅使用临时目录。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))
from _testcfg import use_temp_config

from core import history_view, migrator
from utils import history_store as store


class HistoryIntegrityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        use_temp_config(path=self.root / "settings.json")
        self.assertEqual(store._root().parent, self.root)
        self.target = self.root / "target"
        self.target.mkdir()
        self.logs = []

    def migrate(self, rid=None):
        source = self.root / (rid or "source")
        (source / "config").mkdir(parents=True)
        (source / "config/x.toml").write_text(source.name, encoding="utf-8")
        self.assertTrue(migrator.run_migration(
            source, self.target, "", [], ["x.toml"], False, True, record_id=rid,
            log_callback=lambda line, level: self.logs.append((level, line))))

    def test_rollback_older_record_only(self):
        for rid in ("A", "B"):
            migrator.do_backup(self.target, record_id=rid)
            self.migrate(rid)
        backup = migrator.get_record_backup_path(self.target, "A")
        self.assertTrue(migrator.do_restore(self.target, backup_dir=backup, parts={"config"}))
        self.assertFalse((self.target / "config/x.toml").exists())
        self.assertTrue(migrator.mark_rollback(self.target, "A"))
        self.assertTrue(store.load_record("A")["rolled_back"])
        self.assertFalse(store.load_record("B").get("rolled_back"))
        self.assertEqual([(r["record_id"], r["rolled_back"]) for r in
                          migrator.load_history(self.target)], [("A", True), ("B", False)])

    def test_generated_id_is_shared_and_wrong_target_rejected(self):
        self.migrate()
        rid = store.list_records()[0]["id"]
        self.assertEqual(migrator.load_history(self.target)[0]["record_id"], rid)
        self.assertFalse(migrator.mark_rollback(self.root, rid))
        self.assertFalse(store.load_record(rid).get("rolled_back"))

    def test_legacy_entry_is_not_guessed(self):
        self.migrate("A")
        history = migrator.load_history(self.target)
        del history[0]["record_id"]
        migrator.save_history(self.target, history)
        self.assertTrue(migrator.mark_rollback(self.target, "A"))
        self.assertEqual(migrator.load_history(self.target), history)
        self.assertTrue(migrator.mark_rollback(self.target))
        self.assertTrue(migrator.load_history(self.target)[0]["rolled_back"])

    def test_corrupt_target_history_is_preserved(self):
        path = migrator.get_history_path(self.target)
        path.write_bytes(b"{")
        self.migrate("A")
        self.assertEqual(path.read_bytes(), b"{")
        self.assertTrue(store.load_record("A"))
        self.assertIn("WARNING", [level for level, _ in self.logs])

    def test_archive_write_failure_does_not_hide_copy_result(self):
        with patch.object(store, "atomic_json", side_effect=OSError("full")):
            self.migrate("A")
        self.assertIsNone(store.load_record("A"))
        self.assertEqual((self.target / "config/x.toml").read_bytes(), b"A")
        self.assertIn("WARNING", [level for level, _ in self.logs])

    def test_marking_preserves_original_lists_and_reports_write_failure(self):
        store.save_record({"id": "A"})
        path = store._root() / "A.json"
        data = {"id": "A", "lists": {"mods": ["x"] * (store.LIST_MAX + 1)}}
        path.write_text(json.dumps(data), encoding="utf-8")
        with patch.object(store, "atomic_json", side_effect=OSError("full")):
            self.assertFalse(store.mark_rolled_back("A"))
        self.assertEqual(store.load_record("A"), data)
        self.assertTrue(store.mark_rolled_back("A"))
        self.assertEqual(store.load_record("A")["lists"], data["lists"])

    def test_mismatch_uses_file_identity_for_deletion_only(self):
        for name in ("a", "b"):
            store.save_record({"id": name})
        (store._root() / "a.json").write_text('{"id":"b"}', encoding="utf-8")
        record = store.load_record("a")
        self.assertTrue(record["_id_mismatch"])
        self.assertFalse(store.mark_rolled_back("a"))
        self.assertTrue(store.delete_record(record["id"]))
        self.assertEqual([r["id"] for r in store.list_records()], ["b"])

    def test_prune_matches_display_even_with_invalid_times(self):
        for rid, epoch in (("Zold", 100), ("Anew", "200"), ("X", "nan"),
                           ("Y", {}), ("W", "Infinity")):
            store.save_record({"id": rid, "epoch": epoch})
        self.assertEqual([r["id"] for r in store.list_records()][:2], ["Anew", "Zold"])
        self.assertEqual(store.prune(1), 4)
        self.assertIsNone(store.save_record({"id": "older", "epoch": 1}, limit=1))
        self.assertEqual([r["id"] for r in store.list_records()], ["Anew"])

    def test_failure_total_survives_detail_limit(self):
        plan = dict(source=self.root.resolve(), target=self.target.resolve(), files=[], dirs=[],
                    errors=[("mods", str(i), "test") for i in range(125)], warnings=[])
        self.assertFalse(migrator.run_migration(
            self.root, self.target, "", [], [], True, True, record_id="F", plan=plan))
        record = store.load_record("F")
        self.assertEqual(len(record["lists"]["failed"]), 100)
        self.assertEqual(history_view.failed_count(record), 125)
        del record["failed_count"]
        self.assertEqual(history_view.failed_count(record), 125)
        self.assertFalse(store.mark_rolled_back("F"))


if __name__ == "__main__":
    unittest.main()
