"""单 JAR 联网识别。使用小型临时包和模拟 API，不读取用户凭据或联网。"""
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

_cfg = use_temp_config("mctool-jar-identity-")
os.environ.update(MCTOOL_LANG="zh", MCTOOL_SECRET_FILE=str(_cfg.with_name("empty.json")))
from core import mod_identify as ident, mod_search as api, scanner


class FingerprintRequestTests(unittest.TestCase):
    def test_incomplete_proxy_before_send_cannot_forward_fingerprint(self):
        with patch("utils.secrets.active_proxy", return_value=("https://example.test", "", "内置")), \
                patch("urllib.request.OpenerDirector.open") as send:
            with self.assertRaises(ValueError):
                api._cf_get("/fingerprints/432", payload={"fingerprints": [123]})
            send.assert_not_called()

    def test_request_contains_only_fingerprint_and_reports_redacted_errors(self):
        key = os.urandom(20).hex()
        response = io.BytesIO(b'{"data":{}}')
        response.headers = {"Content-Type": "application/json"}
        with patch("urllib.request.OpenerDirector.open", return_value=response) as send, \
                patch("utils.netmeter.add_event") as meter:
            api._cf_get("/fingerprints/432", payload={"fingerprints": [123]}, key=key)
            req = send.call_args.args[0]
            self.assertEqual(req.get_method(), "POST")
            self.assertEqual(req.get_header("Content-type"), "application/json")
            self.assertTrue(req.get_header("X-api-key") == key)
            self.assertEqual(json.loads(req.data), {"fingerprints": [123]})
            self.assertNotIn(key, req.full_url + str(meter.call_args_list))
            send.side_effect = ValueError("failed " + key)
            with self.assertRaises(RuntimeError) as exc:
                api._cf_get("/fingerprints/432", payload={"fingerprints": [123]}, key=key)
            self.assertTrue(key not in str(exc.exception))


class JarTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = folder / "renamed.jar"
        self.write_jar()
        self.enterContext(patch.object(api, "curseforge_available", return_value=True))
        self.enterContext(patch.object(api, "curseforge_uses_proxy", return_value=False))
        self.net = self.enterContext(patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("network")))
        self.mr = self.enterContext(patch.object(api, "_json_get", return_value={}))
        self.cf = self.enterContext(patch.object(api, "_cf_get", return_value={"data": {}}))
        self.jar = ident.identify_jar(self.path, with_fingerprint=True)
        self.release = {
            "id": "ver", "project_id": "pid", "version_number": "6.3.9",
            "loaders": ["forge"], "game_versions": ["1.20.1"],
            "files": [{"filename": "src.jar", "hashes": {"sha512": "other"}},
                      {"filename": "original.jar", "hashes": {"sha512": self.jar.sha512},
                       "size": self.jar.size}]}
        self.project = dict(id="pid", project_type="mod", title="Actual", slug="true-slug", body="Details")
        self.file = dict(id=31, modId=11, fileFingerprint=self.jar.fingerprint,
                         hashes=[dict(algo=1, value=self.jar.sha1.upper())],
                         fileName="actual-6.3.9.jar", fileLength=self.jar.size)
        self.cf_project = dict(id=11, gameId=432, classId=6, name="Actual", slug="actual")

    def tearDown(self):
        self.net.assert_not_called()
        ident._read_jar.cache_clear()

    def write_jar(self, *, other="example", manifest="6.3.9"):
        with zipfile.ZipFile(self.path, "w") as z:
            z.writestr("fabric.mod.json", json.dumps(dict(
                id="example", name="Example Name", version="6.3.8", environment="client")))
            z.writestr("META-INF/mods.toml", f'[[mods]]\nmodId="{other}"\n'
                       'displayName="Example Name"\nversion="6.3.9"\n')
            if manifest:
                z.writestr("META-INF/MANIFEST.MF", "Implementation-Version: " + manifest)

    def search(self, **kwargs):
        return ident.search_projects("Example Name", jar_path=self.path, **kwargs)

    def test_manifest_disambiguates_same_id_only_for_display(self):
        info = scanner.get_full_mod_metadata(self.path)
        self.assertEqual((info["mod_type"], info["version"], info.get("env")), ("Forge", "6.3.9", None))
        self.assertEqual(self.jar.declared_versions, (("Fabric", "6.3.8"), ("Forge", "6.3.9")))
        self.assertEqual(scanner.get_mod_metadata(self.path), ("example", "6.3.8", "Fabric"))
        self.write_jar(manifest="")
        info = scanner.get_full_mod_metadata(self.path)
        self.assertEqual((info["mod_type"], info["version"]), ("Fabric", "6.3.8"))
        self.assertEqual(info["declared_versions"], self.jar.declared_versions)
        self.write_jar(other="unrelated")
        info = scanner.get_full_mod_metadata(self.path)
        self.assertNotIn("declared_versions", info)
        self.assertEqual(info["version"], "6.3.8")

    def test_fingerprint_matches_reference_across_unaligned_chunks(self):
        with patch.object(ident, "_CHUNK", 3):
            for raw, expected in [(b"", 1540447798), (b"a ", 626045324), (b"a\tb", 1692487918),
                                  (b"key", 3759963390), (b"a b\ncd", 3376380438),
                                  (b"a\rbc d e", 3469237630), (bytes(range(256)), 2094645347)]:
                length = len(raw.translate(None, b"\t\n\r "))
                self.assertEqual(ident._cf_fingerprint(io.BytesIO(raw), length), expected)
        raw = self.path.read_bytes()
        self.assertEqual(self.jar.sha512, hashlib.sha512(raw).hexdigest())
        self.assertEqual(self.jar.sha1, hashlib.sha1(raw).hexdigest())
        self.assertIsNone(ident.identify_jar(self.path).fingerprint)
        with patch.object(ident, "_murmur2", None):
            ident._read_jar.cache_clear()
            self.assertEqual(ident.identify_jar(self.path, with_fingerprint=True), self.jar)

    def test_cache_reuse_replacement_and_invalid_files(self):
        self.assertIs(ident.identify_jar(self.path, with_fingerprint=True), self.jar)
        self.write_jar(other="different")
        self.assertNotEqual(ident.identify_jar(self.path, with_fingerprint=True).sha512, self.jar.sha512)
        self.path.write_bytes(b"bad archive")
        self.assertIsNone(ident.identify_jar(self.path))
        self.path.unlink()
        self.assertIsNone(ident.identify_jar(self.path))
        self.assertIsNone(ident.identify_jar(self.path.parent))
        self.assertEqual(ident.filename_query("AppleSkin-fabric-2.5.1.jar"), "AppleSkin")

    def test_renamed_file_both_platforms_no_text_or_path_sent(self):
        self.mr.side_effect = [self.release, self.project]
        self.cf.side_effect = [{"data": {"exactMatches": [{"file": self.file}]}},
                               {"data": self.cf_project}]
        rows, errors = self.search(loader="fabric", mc_version="1.16")
        self.assertFalse(errors)
        self.assertEqual([r["match_kind"] for r in rows], ["exact", "exact"])
        self.assertEqual([r["matched_file_id"] for r in rows], ["ver", 31])
        self.assertEqual([r["matched_version"] for r in rows], ["6.3.9", "6.3.9"])
        self.assertEqual(rows[0]["matched_filename"], "original.jar")
        self.assertIs(rows[0]["project_data"], self.project)
        self.assertEqual(rows[0]["declared_versions"], self.jar.declared_versions)
        self.assertEqual([r["project_id"] for r in rows], ["pid", 11])
        self.assertIn("/version_file/" + self.jar.sha512 + "?algorithm=sha512",
                      self.mr.call_args_list[0].args[0])
        self.cf.assert_any_call("/fingerprints/432", timeout=6, payload={"fingerprints": [self.jar.fingerprint]})
        self.assertEqual((self.mr.call_count, self.cf.call_count), (2, 2))
        self.assertNotIn("renamed", str(self.mr.call_args_list + self.cf.call_args_list))
        self.assertFalse(ident.has_update(rows[0], "6.3.9", "6.3.8"))
        self.assertTrue(ident.has_update(rows[1], "6.4.0", "6.3.8"))

    def test_invalid_hash_size_project_or_class_is_never_exact(self):
        for diff in ({"hashes": []}, {"fileFingerprint": -1}, {"fileLength": 0},
                     {"hashes": [{"algo": 1, "value": "wrong"}]}, {"gameId": 1}):
            self.cf.return_value = {"data": {"exactMatches": [{"file": self.file | diff}]}}
            self.assertIsNone(ident._curseforge_file(self.jar))
        self.cf.side_effect = [{"data": {"exactMatches": [{"file": self.file}]}},
                               {"data": self.cf_project | {"classId": 12}}]
        self.assertIsNone(ident._curseforge_file(self.jar))
        for diff in ({"size": 1}, {"hashes": {"sha512": "wrong"}}):
            self.mr.return_value = self.release | {"files": [self.release["files"][1] | diff]}
            self.assertIsNone(ident._modrinth_file(self.jar))
        self.mr.side_effect = [self.release, self.project | {"id": "other"}]
        self.assertIsNone(ident._modrinth_file(self.jar))

    def test_missing_project_details_keep_verified_release_and_allow_retry(self):
        self.mr.side_effect = [self.release, TimeoutError()]
        row = ident._modrinth_file(self.jar)
        self.assertNotIn("project_data", row)
        self.assertEqual((row["project_id"], row["matched_file_id"]), ("pid", "ver"))

    def test_proxy_resolves_renamed_file_with_project_in_one_reply(self):
        with patch.object(api, "curseforge_uses_proxy", return_value=True):
            self.cf.return_value = {"data": {"exactMatches": [
                {"file": self.file, "project": self.cf_project}]}}
            rows, errors = self.search()
        self.assertFalse(errors)
        self.assertEqual([(r["match_kind"], r["project_id"], r["matched_file_id"]) for r in rows],
                         [("exact", 11, 31)])
        self.cf.assert_called_once_with("/fingerprints/432", timeout=6,
                                        payload={"fingerprints": [self.jar.fingerprint]})

    def test_proxy_fingerprint_alone_cannot_prove_identity(self):
        with patch.object(api, "curseforge_uses_proxy", return_value=True):
            for project, file in [(None, self.file), (self.cf_project | {"id": 99}, self.file),
                                  (self.cf_project | {"gameId": 8}, self.file),
                                  (self.cf_project | {"classId": 12}, self.file),
                                  (self.cf_project, self.file | {"fileLength": 1}),
                                  (self.cf_project, self.file | {"hashes": []}),
                                  (self.cf_project, self.file | {"hashes": [dict(algo=1, value="wrong")]})]:
                self.cf.return_value = {"data": {"exactMatches": [{"file": file, "project": project}]}}
                self.assertIsNone(ident._curseforge_file(self.jar))
        self.assertTrue(all(c.args[0] == "/fingerprints/432" for c in self.cf.call_args_list))

    def test_old_proxy_falls_back_to_latest_files_and_verifies_project(self):
        with patch.object(api, "curseforge_uses_proxy", return_value=True):
            for pid, expected in [(11, "exact"), (99, "metadata")]:
                self.cf.side_effect = [RuntimeError("HTTP 404"), {"data": [self.cf_project | {
                    "slug": "example", "latestFiles": [self.file | {"modId": pid}]}]}, {"data": []}]
                rows, errors = self.search()
                self.assertFalse(errors)
                self.assertEqual(rows[0]["match_kind"], expected)
                self.assertNotIn("_files", rows[0])
        self.assertEqual([c.args[0] for c in self.cf.call_args_list], [
            "/fingerprints/432", "/mods/search", "/fingerprints/432", "/mods/search", "/mods/11/files"])

    def test_proxy_only_checks_one_release_page_if_latest_files_are_missing(self):
        projects = [self.cf_project | {"id": 22, "name": "Example Name"},
                    self.cf_project | {"slug": "example"}]
        with patch.object(api, "curseforge_uses_proxy", return_value=True):
            self.cf.side_effect = [RuntimeError("HTTP 405"), {"data": projects}, {"data": [self.file]}]
            rows, errors = self.search()
            self.assertFalse(errors)
            self.assertEqual([(r["project_id"], r["match_kind"]) for r in rows], [(11, "exact")])
            self.assertEqual([c.args[0] for c in self.cf.call_args_list],
                             ["/fingerprints/432", "/mods/search", "/mods/11/files"])
            self.cf.side_effect = [{"data": {"exactMatches": []}}, {"data": projects}, TimeoutError()]
            rows, errors = self.search()
            self.assertFalse(errors)
            self.assertEqual(rows[0]["match_kind"], "metadata")

    def test_access_failure_does_not_retry_with_name(self):
        self.cf.side_effect = api.CurseForgeAccessError("HTTP 429")
        self.mr.return_value = {"hits": []}
        rows, errors = self.search()
        self.assertEqual(rows, [])
        self.assertIn("429", errors[0])
        self.assertEqual(self.cf.call_count, 1)

    def test_missing_hash_falls_back_to_id_then_ranks_and_deduplicates(self):
        name = dict(project_id="near", title="Example Name Extra", slug="extra")
        by_id = dict(project_id="same", title="New Title", slug="example")
        with patch.object(api, "curseforge_available", return_value=False), \
                patch.object(api, "search_modrinth", side_effect=[[name], [name, by_id]]) as text:
            rows, errors = self.search()
        self.assertFalse(errors)
        self.assertEqual([call.args[0] for call in text.call_args_list], ["Example Name", "example"])
        self.assertEqual([(r["project_id"], r["match_kind"]) for r in rows],
                         [("same", "metadata"), ("near", "")])
        self.assertFalse(ident.has_update(rows[1], "9.0", "1.2.3"))
        self.assertTrue(ident.has_update(rows[0], "9.0", "1.2.3"))
        self.cf.assert_not_called()

    def test_keyword_only_skips_file_and_allows_partial_failure(self):
        self.cf.side_effect = RuntimeError("offline")
        self.mr.return_value = {"hits": [dict(project_id="same", title="Manual", slug="manual")]}
        with patch.object(ident, "_read_jar") as read:
            rows, errors = ident.search_projects("Manual")
            read.assert_not_called()
        self.assertIn("CurseForge", errors[0])
        self.assertEqual(rows[0]["match_kind"], "possible")
        self.assertFalse(ident.has_update(rows[0], "9.0", "1.0"))
        self.assertNotIn("version_file", str(self.mr.call_args_list))
        self.mr.side_effect = RuntimeError("offline")
        with self.assertRaisesRegex(RuntimeError, "Modrinth.*CurseForge|CurseForge.*Modrinth"):
            ident.search_projects("Manual")

    def test_early_result_and_replacement_during_network(self):
        ready = threading.Event()
        self.mr.side_effect = [self.release, self.project]

        def slow(*args, **kwargs):
            ready.wait(2)
            self.path.unlink()
            return None

        with patch.object(ident, "_curseforge_file", side_effect=slow), \
                patch.object(api, "search_curseforge", return_value=[]):
            with self.assertRaisesRegex(RuntimeError, "JAR"):
                self.search(progress=lambda msg: ready.set() if "6.3.9" in msg else None)
        self.assertTrue(ready.is_set())


if __name__ == "__main__":
    unittest.main()
