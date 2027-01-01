"""中转配置、日志、请求和筛选。所有文件均在临时目录内，所有网络调用均模拟。"""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))
from _testcfg import use_temp_config

use_temp_config("mct-cf-safety-")
os.environ["MCTOOL_LANG"] = "zh"
from core import mod_search as api
from ui import mw_net
from utils import secrets


def response(value, mime="application/json", **headers):
    stream = io.BytesIO(json.dumps({"data": value}).encode())
    stream.headers = {"Content-Type": mime, **headers}
    return stream


class RelayTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.secret = self.folder / "secret.json"
        self.enterContext(patch.multiple(
            secrets, SECRET_FILE=self.secret, BUILTIN_KEY="", BUILTIN_PROXY_URL="",
            BUILTIN_PROXY_TOKEN="", _缓存={"值": None, "来源": ""}))
        self.enterContext(patch.dict(os.environ, {secrets.ENV_KEY: "", secrets.ENV_PROXY_URL: "",
                                                 secrets.ENV_PROXY_TOKEN: ""}))
        self.open = self.enterContext(patch("urllib.request.OpenerDirector.open"))
        self.open.return_value = response([])
        self.token = os.urandom(18).hex()
        self.url = "https://proxy.example.test"
        self.pair = {secrets.FIELD_PROXY_URL: self.url, secrets.FIELD_PROXY_TOKEN: self.token}

    def configure(self, **fields):
        self.secret.write_text(json.dumps(self.pair | fields), encoding="utf-8-sig")

    def test_half_env_never_overrides_a_file_or_built_in_pair(self):
        secrets.BUILTIN_PROXY_URL = "https://builtin.example.test"
        secrets.BUILTIN_PROXY_TOKEN = os.urandom(18).hex()
        for name, value in ((secrets.ENV_PROXY_URL, "https://different.example.test"),
                            (secrets.ENV_PROXY_TOKEN, os.urandom(12).hex())):
            with patch.dict(os.environ, {name: value}):
                self.configure()
                self.assertEqual(secrets.get_proxy_config(), (self.url, self.token))
                self.assertEqual(secrets.proxy_source(), "用户设置")
                self.secret.write_text(json.dumps({secrets.FIELD_PROXY_URL: self.url}))
                self.assertEqual(secrets.get_proxy_config(),
                                 (secrets.BUILTIN_PROXY_URL, secrets.BUILTIN_PROXY_TOKEN))
                self.assertEqual(secrets.proxy_source(), "内置")

    def test_no_pair_hides_partial_configuration(self):
        self.secret.write_text(json.dumps({secrets.FIELD_PROXY_TOKEN: self.token}))
        os.environ[secrets.ENV_PROXY_URL] = self.url
        self.assertEqual(secrets.get_proxy_config(), ("", ""))
        self.assertFalse(api.curseforge_available())
        self.assertFalse(secrets.proxy_source())

    def test_redaction_covers_headers_queries_plaintext_and_nested_keys(self):
        self.configure()
        secrets.BUILTIN_PROXY_TOKEN = os.urandom(18).hex()
        unknown = os.urandom(12).hex()
        patterns = ["X-MCT-App-Token: ", "token=", "?app_token=", "Authorization: Bearer ",
                    '"curseforge_proxy_token": "', "'x-api-key': '", "MCTOOL_CF_PROXY_TOKEN="]
        for prefix in patterns:
            self.assertNotIn(unknown, secrets.redact(prefix + unknown))
        for token in (self.token, secrets.BUILTIN_PROXY_TOKEN):
            self.assertNotIn(token, secrets.redact("test " + token))
        with patch.object(secrets, "_读全部字段", side_effect=AssertionError("reread")):
            clean = secrets.scrub_obj({self.token: [{"authorization": unknown, "msg": self.token}]})
        self.assertEqual(clean, {"***": [{"authorization": "***", "msg": "***"}]})

    def test_unloaded_credentials_next_to_chinese_text_are_masked(self):
        unknown = os.urandom(18).hex()
        for message in ("请求头X-MCT-App-Token: {}，请求失败", "Authorization: Bearer {}。",
                        "?token={}；已停止", "令牌app_token={}，x-api-key={}。"):
            self.assertEqual(secrets.redact(message.format(unknown, unknown)),
                             message.format("***", "***"))
        for text in ("token: 未配置", "next_token=page2", "tokenizer: 正常"):
            self.assertEqual(secrets.redact(text), text)

    def test_proxy_edits_keep_personal_key_and_unknown_fields(self):
        self.configure(curseforge_api_key="original", extra={"name": "keep"})
        initial = self.secret.read_bytes()
        for url, token in ((self.url, ""), ("", self.token), ("https://user@host", self.token),
                           (self.url, "invalid\nheader")):
            ok, error = secrets.update_proxy_settings(url, token)
            self.assertFalse(ok)
            self.assertNotIn(self.token, error)
            self.assertEqual(initial, self.secret.read_bytes())
        new = os.urandom(18).hex()
        self.assertTrue(secrets.set_proxy(self.url + "/", new))
        self.assertEqual(secrets.get_proxy_config(), (self.url, new))
        self.assertNotIn(new, secrets.redact("value=" + new))
        with patch("os.replace", side_effect=OSError("unavailable")):
            self.assertFalse(secrets.clear_proxy())
            self.assertEqual(secrets.get_proxy_config(), (self.url, new))
        self.assertTrue(secrets.clear_proxy())
        self.assertEqual(json.loads(self.secret.read_text("utf-8")),
                         {"curseforge_api_key": "original", "extra": {"name": "keep"}})

    def test_english_route_and_priority_after_saving_proxy(self):
        from utils import i18n
        with patch.object(i18n, "_激活", True), patch.dict(os.environ, {
                secrets.ENV_PROXY_URL: self.url, secrets.ENV_PROXY_TOKEN: self.token}):
            ok, msg = secrets.update_proxy_settings("https://other.example.test", os.urandom(16).hex())
            self.assertTrue(ok)
            self.assertIn("environment", msg)
            self.assertIn("Environment", secrets.status_text())
            self.assertNotIn(self.token, msg + secrets.status_text())
            self.assertIn("https://", secrets.proxy_error("http://host", self.token))

    def test_invalid_json_or_shape_cannot_be_rewritten_or_removed(self):
        for bad in [b"{", b"\xff", b"[]", b"null"]:
            self.secret.write_bytes(bad)
            self.assertFalse(secrets.set_key("example"))
            self.assertFalse(secrets.clear_key())
            self.assertFalse(secrets.set_proxy(self.url, self.token))
            self.assertFalse(secrets.clear_proxy())
            self.assertEqual(self.secret.read_bytes(), bad)

    def test_atomic_failure_preserves_previous_data_and_removes_temp(self):
        self.configure(curseforge_api_key="original")
        original = self.secret.read_bytes()
        for target in ("os.replace", "os.fsync"):
            with patch(target, side_effect=OSError("write failed")):
                self.assertFalse(secrets.set_key("replacement"))
                self.assertFalse(secrets.clear_key())
            self.assertEqual(self.secret.read_bytes(), original)
            self.assertEqual(list(self.folder.iterdir()), [self.secret])
        self.assertTrue(secrets.clear_key())
        self.assertEqual(json.loads(self.secret.read_text("utf-8")), self.pair)
        if os.name != "nt":
            self.assertEqual(self.secret.stat().st_mode & 0o777, 0o600)

    def test_proxy_base_rejects_embedded_credentials_and_unusable_origins(self):
        for base in ("http://host", "https:///nohost", "https://user:private@host", "https://host?private",
                     "https://host/#private", "https://host:99999", "https://host\\other",
                     "https://host:invalid", "https://host?x", "https://host:", "https://a b"):
            self.configure(curseforge_proxy_url=base)
            with self.assertRaisesRegex(RuntimeError, "https://") as exc:
                api._cf_get("/mods/search")
            self.assertNotIn("private", str(exc.exception))
            self.assertNotIn(self.token, str(exc.exception))
        self.open.assert_not_called()
        self.configure(curseforge_proxy_url="HTTPS://example.test/prefix/")
        api._cf_get("/mods/search")
        self.assertEqual(self.open.call_args.args[0].full_url, "https://example.test/prefix/mods/search")

    def test_network_probe_uses_actual_endpoint_without_credentials(self):
        self.configure(curseforge_proxy_url="https://example.test:8443/base")
        with patch("urllib.request.getproxies", return_value={}), patch("socket.create_connection") as dial:
            self.assertTrue(mw_net.probe()["CurseForge"])
            self.assertEqual(dial.call_args.args[0], ("example.test", 8443))
            self.assertNotIn(self.token, repr(dial.call_args_list))
            self.configure(curseforge_proxy_url="https://bad@host")
            self.assertIsNone(mw_net.probe()["CurseForge"])
            self.assertEqual(dial.call_count, 3)
            self.secret.unlink()
            mw_net.probe()
            self.assertEqual(dial.call_args.args[0], ("api.curseforge.com", 443))

    def test_system_http_proxy_tunnels_to_relay_without_api_or_app_token(self):
        self.configure(curseforge_proxy_url="https://example.test:8443/base")
        with patch("urllib.request.getproxies", return_value={"https": "http://localhost:8080"}), \
                patch("urllib.request.proxy_bypass", side_effect=lambda h: h == "api.modrinth.com"), \
                patch("socket.create_connection") as direct, patch.object(mw_net, "_tls_context"), \
                patch("http.client.HTTPSConnection") as tunnel:
            self.assertTrue(mw_net.probe()["CurseForge"])
            direct.assert_called_once_with(("api.modrinth.com", 443), timeout=mw_net._TIMEOUT)
            self.assertEqual(tunnel.call_args.args, ("localhost:8080",))
            conn = tunnel.return_value
            conn.set_tunnel.assert_called_once_with("example.test", 8443, headers={})
            conn.connect.assert_called_once()
            conn.close.assert_called_once()
            conn.request.assert_not_called()
            self.assertNotIn(self.token, repr(tunnel.mock_calls))
            conn.connect.side_effect = OSError("unavailable")
            self.assertIsNone(mw_net.probe()["CurseForge"])
            self.assertEqual(conn.close.call_count, 2)
            self.open.assert_not_called()

    def test_response_limit_and_mime_are_enforced_on_get(self):
        self.configure()
        for bad in [response([], mime="text/html"), response([], **{"Content-Length": str(9 * 1024**2)}),
                    response("x" * (8 * 1024**2))]:
            self.open.return_value = bad
            with self.assertRaises(RuntimeError):
                api._cf_get("/mods/search")
        self.open.return_value = response([], "application/json; charset=utf-8")
        self.assertEqual(api._cf_get("/mods/search"), {"data": []})

    def test_retry_keeps_specialized_http_error_and_upstream_auth_is_distinct(self):
        self.configure()
        for code, hint in [(401, "APP_TOKEN"), (429, "429"), (502, "维护者")]:
            content = json.dumps({"error": "upstream_auth", "details": self.token}).encode()
            self.open.side_effect = [TimeoutError(), urllib.error.HTTPError(
                self.url, code, "bad", {}, io.BytesIO(content))]
            with patch.object(api, "_重试间隔", 0):
                with self.assertRaisesRegex(api.CurseForgeAccessError, hint) as error:
                    api._cf_get("/mods/search")
            self.assertNotIn(self.token, str(error.exception))
            if code == 502:
                self.assertNotIn("APP_TOKEN", str(error.exception))

    def test_search_preserves_filters_and_sorts_by_total_downloads(self):
        self.configure()
        self.assertEqual(api.search_curseforge("ABC", loader="fabric", mc_version="1.20.1"), [])
        self.assertEqual(self.open.call_count, 1)
        query = parse_qs(urlsplit(self.open.call_args.args[0].full_url).query)
        self.assertEqual(query["sortField"], ["6"])
        self.assertEqual(query["sortOrder"], ["desc"])
        self.assertEqual(query["gameVersion"], ["1.20.1"])
        self.assertEqual(query["modLoaderType"], ["4"])

    def test_local_rate_limit_differs_from_upstream_quota_and_invalid_test_fails(self):
        self.configure()
        self.open.return_value = response({"not": "a list"})
        self.assertFalse(api.test_curseforge_key()[0])
        self.open.side_effect = urllib.error.HTTPError(
            self.url, 429, "bad", {}, io.BytesIO(b'{"error":"rate_limited"}'))
        with self.assertRaisesRegex(api.CurseForgeAccessError, "中转.*429"):
            api._cf_get("/mods/search")

    def test_mc_year_version_is_not_reported_as_a_mod_update(self):
        file = dict(id=5, modId=3, gameId=432, gameVersions=["Client", "Fabric", "26.4", "26.4.1"],
                    displayName="Sodium 0.9.4 for Fabric 26.4", fileName="sodium-fabric-0.9.4-mc26.4.jar")
        self.configure()
        self.open.return_value = response([file])
        self.assertEqual(api.fetch_project_latest_curseforge(3)["latest_version"], "0.9.4")
        self.assertEqual(api.curseforge_file_version(file | {"displayName": "Fabric 26.4"}), "0.9.4")
        self.assertEqual(api.curseforge_file_version(dict(gameVersions=["26.4"], displayName="26.4")), "")
        self.assertEqual(api.curseforge_file_version(dict(gameVersions=["1.20.1"], displayName="26.4")), "26.4")
        self.assertEqual(api.curseforge_file_version(dict(
            gameVersions=["1.20.1"], displayName="Test 1.12.5 for Forge 1.20.1")), "1.12.5")

    def test_files_with_a_conflicting_loader_or_game_cannot_be_latest(self):
        self.configure()
        base = dict(id=1, modId=4, gameId=432, displayName="1.0.0", fileDate="2025-06-01T10:00:00Z",
                    gameVersions=["Client", "Fabric", "1.20.1"])
        wrong_loader = base | dict(id=2, gameVersions=["Forge", "1.20.1"], fileDate="2026-01-01T00:00:00Z")
        wrong_game = base | dict(id=3, gameVersions=["Fabric", "1.21.1"], fileDate="2026-01-02T00:00:00Z")
        self.open.side_effect = [response([wrong_game, wrong_loader, base]), response([wrong_game, wrong_loader])]
        filters = dict(mc_version="1.20.1", loader="fabric", slug="good")
        latest = api.fetch_project_latest_curseforge(4, **filters)
        self.assertTrue(latest["download_url"].endswith("/files/1"))
        self.assertEqual(api.fetch_project_latest_curseforge(4, **filters)["status"], "no_match")

    def test_loader_only_uses_array_and_skips_mismatched_legacy_rows(self):
        self.configure()
        self.open.return_value = response([
            dict(id=n, gameId=432, classId=6, latestFilesIndexes=[{"modLoader": n}]) for n in [1, 4]])
        hits = api.search_curseforge("ABC", loader="fabric")
        self.assertEqual([h["project_id"] for h in hits], [4])
        query = parse_qs(urlsplit(self.open.call_args.args[0].full_url).query)
        self.assertEqual(query["modLoaderTypes"], ["[4]"])
        self.assertNotIn("modLoaderType", query)

    def test_only_official_project_and_icon_links(self):
        for url in ("custom:test", "file:///x", "http://www.curseforge.com/minecraft/mc-mods/x",
                    "https://curseforge.com.example.test/x", "https://example.test@curseforge.com/x"):
            hit = api.curseforge_hit(dict(id=11, slug="../bad", links=dict(websiteUrl=url), logo=dict(url=url)))
            self.assertFalse(hit["icon_url"])
            self.assertFalse(hit["project_url"])
        clean = api.curseforge_hit(dict(id=11, slug="good", links=dict(websiteUrl="file:///invalid"),
                                        logo=dict(thumbnailUrl="https://media.forgecdn.net/test.jpg")))
        self.assertEqual(clean["project_url"], "https://www.curseforge.com/minecraft/mc-mods/good")
        self.assertTrue(clean["icon_url"])
        self.assertFalse(api.modrinth_hit({"slug": "x/../bad"})["project_url"])

    def test_latest_release_selected_by_time_not_position_or_foreign_id(self):
        self.configure()
        base = dict(id=1, modId=4, gameId=432, displayName="1.0.0", fileDate="2025-06-01T10:00:00+02:00")
        latest = base | dict(id=2, displayName="2.0.0", fileDate="2025-06-01T09:00:00Z")
        self.open.return_value = response([base, latest, base | dict(fileDate="invalid"),
                                          base | dict(modId=9, fileDate="2026-01-01T00:00:00Z"),
                                          base | dict(isAvailable=False, fileDate="2026-01-01T00:00:00Z")])
        result = api.fetch_project_latest_curseforge(4, slug="good")
        self.assertEqual((result["latest_version"], result["status"]), ("2.0.0", "ok"))
        self.assertTrue(result["download_url"].endswith("/files/2"))
        self.open.side_effect = urllib.error.HTTPError(self.url, 429, "quota", {}, None)
        result = api.fetch_project_latest_curseforge(4)
        self.assertEqual(result["status"], "error")
        self.assertIn("429", result["error"])


if __name__ == "__main__":
    unittest.main()
