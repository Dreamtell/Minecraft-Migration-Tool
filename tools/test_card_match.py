"""文件匹配队列：只用临时 JAR 和内存回包。不访问网络或个人配置。"""
import hashlib
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))
from _testcfg import use_temp_config

config = use_temp_config("mctool-card-match-")
os.environ.update(MCTOOL_LANG="zh", MCTOOL_SECRET_FILE=str(config.parent / "empty.json"))
from core import card_match as cards, mod_identify as ident, mod_search as api


class CardMatchTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.addCleanup(cards._cache.clear)
        self.send = self.enterContext(patch("urllib.request.OpenerDirector.open", side_effect=AssertionError))
        self.cf = self.enterContext(patch.object(api, "curseforge_available", return_value=False))
        self.single = self.enterContext(patch.object(ident, "search_projects", side_effect=AssertionError))
        self.queue = cards.CardMatches()
        self.addCleanup(self.queue.stop)
        self.path = self.jar("changed-name.jar")
        self.sha = hashlib.sha512(self.path.read_bytes()).hexdigest()
        self.file = {"size": self.path.stat().st_size, "hashes": {"sha512": self.sha}}
        self.release = {"id": "ver", "project_id": "actual", "files": [self.file]}

    def jar(self, name):
        path = self.folder / name
        with zipfile.ZipFile(path, "w") as jar:
            jar.writestr("fabric.mod.json", json.dumps({"id": name, "version": "1.2"}))
        return path

    def tearDown(self):
        self.single.assert_not_called()

    def wait(self):
        for attr in ("_worker", "_cf_worker"):
            thread = getattr(self.queue, attr)
            if thread is not None:
                thread.join(5)
                self.assertFalse(thread.is_alive())
            self.assertIsNone(getattr(self.queue, attr))

    def test_only_unique_hashes_leave_machine_and_exact_hit_is_reusable(self):
        duplicate = self.folder / "other-name.JAR"
        duplicate.write_bytes(self.path.read_bytes())
        broken = self.folder / "broken.jar"
        broken.write_bytes(b"not a zip")
        self.send.side_effect = None
        self.send.return_value = io.BytesIO(json.dumps({self.sha: self.release}).encode())
        with patch.object(ident, "get_full_mod_metadata", side_effect=AssertionError) as unpack:
            self.queue.submit([self.path, self.path, duplicate, broken, self.folder / "missing.jar",
                               self.folder / "unrelated.cfg"])
            self.wait()
            self.assertEqual(self.queue.lookup(self.path)["match_kind"], "exact")
            self.assertEqual(self.queue.lookup(duplicate)["project_id"], "actual")
            self.assertIsNone(self.queue.lookup(broken))
            self.queue.stop()
            self.queue = cards.CardMatches()
            self.addCleanup(self.queue.stop)
            self.assertEqual(self.queue.lookup(self.path)["matched_file_id"], "ver")
            self.queue.submit([self.path])
            self.wait()
            self.assertEqual(self.queue.lookup(self.path)["matched_file_id"], "ver")
            unpack.assert_not_called()
        self.send.assert_called_once()
        req = self.send.call_args.args[0]
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(req.full_url, "https://api.modrinth.com/v2/version_files")
        self.assertEqual(json.loads(req.data), {"algorithm": "sha512", "hashes": [self.sha]})
        self.assertEqual(req.get_header("Content-type"), "application/json")
        self.assertIn("Minecraft", req.get_header("User-agent"))

    def test_large_list_is_batched_not_one_keyword_search_per_jar(self):
        paths = [self.jar(str(i) + ".jar") for i in range(cards._BATCH + 3)]
        with patch.object(api, "fetch_modrinth_files", return_value={}) as fetch:
            self.queue.submit(paths)
            self.wait()
            self.assertEqual([len(c.args[0]) for c in fetch.call_args_list], [cards._BATCH, 3])
        self.send.assert_not_called()

    def test_file_replaced_before_click_or_during_request_does_not_match(self):
        with patch.object(api, "fetch_modrinth_files", return_value={self.sha: self.release}) as fetch:
            self.queue.submit([self.path])
            self.wait()
            self.assertIsNotNone(self.queue.lookup(self.path))
            self.path.write_bytes(self.path.read_bytes() + b"v2")
            self.assertIsNone(self.queue.lookup(self.path))
            self.wait()
            self.assertIsNone(self.queue.lookup(self.path))
            self.assertEqual(fetch.call_count, 2)
        def replace(hashes):
            self.path.unlink()
            return {hashes[0]: self.release | {"files": [{"size": self.file["size"] + 2,
                                                         "hashes": {"sha512": hashes[0]}}]}}
        with patch.object(api, "fetch_modrinth_files", side_effect=replace):
            self.queue.submit([self.path])
            self.wait()
            self.assertIsNone(self.queue.lookup(self.path))

    def test_bad_hash_size_id_or_unknown_file_cannot_open_a_project(self):
        jar = ident.identify_jar(self.path)
        for change in ({"files": [None]}, {"files": [dict(self.file, size=1)]},
                       {"files": [dict(self.file, hashes={"sha512": "other"})]},
                       {"files": [dict(self.file, hashes="oops")]}, {"project_id": "../wrong"},
                       {"id": None}, {"id": "invalid/file"}):
            self.assertIsNone(ident.modrinth_release(jar, self.release | change))
        release = ident.modrinth_release(jar, self.release | {
            "game_versions": 1, "version_number": None, "loaders": ["fabric", None, {}]})
        self.assertEqual(release["matched_games"], [])
        self.assertEqual(release["matched_version"], "")
        self.assertEqual(release["matched_loaders"], ["fabric"])
        with self.assertRaises(ValueError):
            api.fetch_modrinth_files([str(self.path)])
        self.send.assert_not_called()

    def test_only_misses_use_configured_curseforge_and_recheck_sha1(self):
        self.cf.return_value = True
        second = self.jar("cf.jar")
        jar = ident.identify_jar(second, with_fingerprint=True)
        file = dict(id=4, modId=3, gameId=432, fileFingerprint=jar.fingerprint, fileLength=jar.size,
                    hashes=[{"algo": 1, "value": jar.sha1}])
        project = dict(id=3, classId=6, gameId=432, name="Correct")
        reply = {"data": {"exactMatches": [{"project": project, "file": file}]}}
        with patch.object(api, "fetch_modrinth_files", return_value={self.sha: self.release}), \
                patch.object(api, "_cf_get", return_value=reply) as fetch:
            self.queue.submit([self.path, second])
            self.wait()
            self.assertEqual(self.queue.lookup(self.path)["source"], "modrinth")
            self.assertEqual(self.queue.lookup(second)["source"], "curseforge")
            fetch.assert_called_once_with("/fingerprints/432", timeout=6,
                                          payload={"fingerprints": [jar.fingerprint]})
            reply["data"]["exactMatches"].append({"file": file | {"id": 8}})
            self.assertIsNone(ident._curseforge_file(jar))
        self.send.assert_not_called()

    def test_close_during_request_drops_late_reply_and_stops_other_platform(self):
        started = threading.Event()
        release = threading.Event()
        def slow(hashes):
            started.set()
            release.wait(3)
            return {self.sha: self.release}
        with patch.object(api, "fetch_modrinth_files", side_effect=slow):
            self.queue.submit([self.path, self.jar("two.jar")])
            self.assertTrue(started.wait(2))
            self.assertIsNone(self.queue.lookup(self.path))
            thread = self.queue._worker
            self.queue.stop()
            release.set()
            thread.join(3)
            self.assertFalse(thread.is_alive())
            self.assertIsNone(self.queue.lookup(self.path))
            self.assertFalse(cards._cache)
            self.cf.assert_not_called()

    def test_first_cf_fallback_and_next_modrinth_batch_do_not_block_each_other(self):
        self.cf.return_value = True
        other = self.jar("other.jar")
        raw = other.read_bytes()
        digest = hashlib.sha512(raw).hexdigest()
        next_batch = threading.Event()
        cf_started = threading.Event()
        release = threading.Event()

        def fetch(hashes):
            if self.sha in hashes:
                return {}
            next_batch.set()
            release.wait(4)
            return {digest: self.release | {"files": [{"size": len(raw), "hashes": {"sha512": digest}}]}}

        def fallback(jar, **kwargs):
            cf_started.set()
            release.wait(4)
            return dict(source="curseforge", project_id=3, matched_file_id=4)

        with patch.object(cards, "_BATCH", 1), patch.object(api, "fetch_modrinth_files", side_effect=fetch), \
                patch.object(ident, "_curseforge_file", side_effect=fallback) as cf:
            try:
                self.queue.submit([self.path, other])
                self.assertTrue(cf_started.wait(2))
                self.assertTrue(next_batch.wait(2))
            finally:
                release.set()
                self.wait()
            cf.assert_called_once()
            self.assertEqual(self.queue.lookup(self.path)["source"], "curseforge")
            self.assertEqual(self.queue.lookup(other)["source"], "modrinth")

    def test_stopping_during_curseforge_discards_reply_and_remaining_queue(self):
        self.cf.return_value = True
        started = threading.Event()
        release = threading.Event()

        def slow(jar, **kwargs):
            started.set()
            release.wait(4)
            return dict(source="curseforge", project_id=3, matched_file_id=4)

        with patch.object(api, "fetch_modrinth_files", return_value={}), \
                patch.object(ident, "_curseforge_file", side_effect=slow) as cf:
            try:
                self.queue.submit([self.path, self.jar("other.jar")])
                self.assertTrue(started.wait(2))
                self.queue.stop()
            finally:
                release.set()
                self.wait()
            cf.assert_called_once()
            self.assertFalse(cards._cache)
            self.assertFalse(self.queue._fallback)

    def test_offline_does_not_retry_every_jar(self):
        with patch.object(api, "fetch_modrinth_files", side_effect=TimeoutError) as fetch:
            self.queue.submit([self.jar(str(i) + ".jar") for i in range(cards._BATCH * 3)])
            self.wait()
            fetch.assert_called_once()
            self.assertFalse(self.queue._hits)
        self.send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
