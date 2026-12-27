# -*- coding: utf-8 -*-
"""CurseForge Cloudflare 中转模式（core/mod_search._cf_get + utils/secrets）。

全部用假环境变量 + 假 HTTP 响应，不真联网：
  - 配了中转时请求发往 Worker、只带 APP_TOKEN 头、不带本地 Key；
  - 显式传入的 key（设置页测未保存内容）直连官方、不经中转；
  - 没中转时回退本地 Key 直连；两者皆无时明确报没配；
  - APP_TOKEN 进 redact 文本必须被打码；
  - set_key / clear_key 不能冲掉密钥文件里的中转字段。
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

_产品 = Path(__file__).resolve().parent.parent / "Minecraft迁移工具"
if str(_产品) not in sys.path:
    sys.path.insert(0, str(_产品))

from core import mod_search  # noqa: E402
from utils import netmeter, secrets  # noqa: E402

_PROXY_URL = "https://proxy.example.test"
_PROXY_TOKEN = "tok-" + "a" * 40
_LOCAL_KEY = "local-key-1234567890"
_EXPLICIT_KEY = "explicit-key-abcdefghij"

_ENV名单 = ("MCTOOL_CURSEFORGE_KEY", "MCTOOL_CF_PROXY_URL", "MCTOOL_CF_PROXY_TOKEN")


class _假响应(io.BytesIO):
    headers = {"Content-Type": "application/json; charset=utf-8"}

    def __init__(self, data=b'{"data": []}'):
        super().__init__(data)


class CurseforgeProxyTests(unittest.TestCase):
    def setUp(self):
        self._env旧 = {k: os.environ.get(k) for k in _ENV名单}
        for k in _ENV名单:
            os.environ.pop(k, None)
        self._tmp = tempfile.TemporaryDirectory(prefix="mctool_proxy_")
        self._secret旧 = secrets.SECRET_FILE
        self._内建旧 = secrets.BUILTIN_KEY
        self._内建中转旧 = (secrets.BUILTIN_PROXY_URL, secrets.BUILTIN_PROXY_TOKEN)
        secrets.SECRET_FILE = Path(self._tmp.name) / ".minecraft_migrate_secret.json"
        secrets.BUILTIN_KEY = ""
        secrets.BUILTIN_PROXY_URL = ""
        secrets.BUILTIN_PROXY_TOKEN = ""
        secrets._缓存.update({"值": None, "来源": ""})

        self.请求 = []
        self._异常 = None

        def 假urlopen(req, timeout=None):
            self.请求.append(req)
            if self._异常 is not None:
                raise self._异常
            return _假响应()

        self._补丁 = mock.patch.object(urllib.request.OpenerDirector, "open", side_effect=假urlopen)
        self._补丁.start()

        # 流量统计只是计数器，测试里不需要也不想让它落任何东西
        self._net旧 = {名: getattr(netmeter, 名)
                       for 名 in ("add_request", "add_sent", "add_recv", "add_event")
                       if hasattr(netmeter, 名)}
        for 名 in self._net旧:
            setattr(netmeter, 名, lambda *a, **k: None)

    def tearDown(self):
        self._补丁.stop()
        for 名, 值 in self._net旧.items():
            setattr(netmeter, 名, 值)
        secrets.SECRET_FILE = self._secret旧
        secrets.BUILTIN_KEY = self._内建旧
        secrets.BUILTIN_PROXY_URL, secrets.BUILTIN_PROXY_TOKEN = self._内建中转旧
        secrets._缓存.update({"值": None, "来源": ""})
        self._tmp.cleanup()
        for k, v in self._env旧.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _设中转(self, url=_PROXY_URL, token=_PROXY_TOKEN):
        os.environ["MCTOOL_CF_PROXY_URL"] = url
        os.environ["MCTOOL_CF_PROXY_TOKEN"] = token

    def _搜一次(self, **kw):
        return mod_search._cf_get(
            "/mods/search",
            {"gameId": 432, "classId": 6, "searchFilter": "jei", "pageSize": 1},
            **kw)

    def _头(self, req, 名):
        # urllib 把头名 capitalize 化（如 X-mct-app-token），这里直接对
        # req.headers 做大小写不敏感查找，比 get_header 靠谱。
        for k, v in req.headers.items():
            if k.lower() == 名.lower():
                return v
        return None

    # ---- 三路优先级 ----

    def test_proxy_preferred_over_local_key(self):
        os.environ["MCTOOL_CURSEFORGE_KEY"] = _LOCAL_KEY
        self._设中转()
        self._搜一次()
        self.assertEqual(len(self.请求), 1)
        req = self.请求[0]
        self.assertTrue(req.full_url.startswith(_PROXY_URL + "/mods/search?"))
        self.assertIn("searchFilter=jei", req.full_url)
        self.assertEqual(self._头(req, "X-MCT-App-Token"), _PROXY_TOKEN)
        self.assertIsNone(self._头(req, "x-api-key"))

    def test_fingerprint_get_then_post_only_to_same_proxy(self):
        os.environ["MCTOOL_CURSEFORGE_KEY"] = _LOCAL_KEY
        self._设中转()
        sent = []

        def send(req, timeout):
            sent.append(req)
            self._设中转(url="https://changed.example.test", token="other")
            return _假响应(b'{"data":{"singleFingerprint":true}}' if req.data is None
                              else b'{"data":{"exactMatches":[]}}')

        with mock.patch.object(urllib.request.OpenerDirector, "open", side_effect=send):
            reply = mod_search._cf_get("/fingerprints/432", payload={"fingerprints": [4294967295]})
        self.assertEqual(reply["data"]["exactMatches"], [])
        self.assertEqual([r.get_method() for r in sent], ["GET", "POST"])
        self.assertIsNone(sent[0].data)
        self.assertEqual(json.loads(sent[1].data), {"fingerprints": [4294967295]})
        self.assertEqual(self._头(sent[1], "Content-Type"), "application/json")
        for req in sent:
            self.assertEqual(req.full_url, _PROXY_URL + "/fingerprints/432")
            self.assertEqual(self._头(req, "X-MCT-App-Token"), _PROXY_TOKEN)
            self.assertIsNone(self._头(req, "x-api-key"))

    def test_proxy_discovery_rejects_unknown_capabilities_and_legacy_routes(self):
        self._设中转()
        for data in [None, [], {}, {"singleFingerprint": "yes"}, {"singleFingerprint": 1}]:
            with mock.patch.object(urllib.request.OpenerDirector, "open",
                                   return_value=_假响应(json.dumps({"data": data}).encode())) as send:
                mod_search._cf_get("/fingerprints/432", payload={"fingerprints": [0]})
                self.assertEqual(send.call_count, 1)
                self.assertIsNone(send.call_args.args[0].data)
        for status in (401, 403, 404, 405, 429, 500):
            self._异常 = urllib.error.HTTPError(_PROXY_URL, status, _PROXY_TOKEN, {}, None)
            with self.assertRaisesRegex(RuntimeError, str(status)) as exc:
                mod_search._cf_get("/fingerprints/432", payload={"fingerprints": [0]})
            self.assertNotIn(_PROXY_TOKEN, str(exc.exception))
        self.assertEqual([r.get_method() for r in self.请求], ["GET"] * 6)

    def test_only_one_uint32_and_no_extra_parameters(self):
        self._设中转()
        good = {"fingerprints": [42]}
        for payload in ([], {}, {"fingerprints": 0}, good | {"path": "x"},
                        *({"fingerprints": values} for values in
                          ([], [True], [1.0], [-1], [2**32], ["2"], [1, 2]))):
            with self.assertRaises(ValueError):
                mod_search._cf_get("/fingerprints/432", payload=payload)
        for path in ("/mods/search", "/mods/3/files", "/fingerprints/1", "/fingerprints/432?x"):
            with self.assertRaises(ValueError):
                mod_search._cf_get(path, payload=good)
        with self.assertRaises(ValueError):
            mod_search._cf_get("/fingerprints/432", {"x": "1"}, payload=good)
        self.assertEqual(self.请求, [])

    def test_oversized_discovery_response_and_redirects_never_forward_token(self):
        self._设中转()
        with mock.patch.object(urllib.request.OpenerDirector, "open",
                               return_value=_假响应(b" " * (1024 * 1024) + b"{}")) as send:
            with self.assertRaises(RuntimeError):
                mod_search._cf_get("/fingerprints/432", payload={"fingerprints": [1]})
            self.assertEqual(send.call_count, 1)
        with mock.patch.object(urllib.request, "build_opener", wraps=urllib.request.build_opener) as built:
            self._搜一次()
            self.assertIsInstance(built.call_args.args[0], mod_search._NoRedirect)
            self.assertIsNone(built.call_args.args[0].redirect_request(None))

    def test_retry_error_redacts_token_loaded_from_file(self):
        secrets.SECRET_FILE.write_text(json.dumps({
            secrets.FIELD_PROXY_URL: _PROXY_URL, secrets.FIELD_PROXY_TOKEN: _PROXY_TOKEN
        }), encoding="utf-8")
        self._异常 = TimeoutError("temporary: " + _PROXY_TOKEN)
        with mock.patch.object(mod_search, "_重试间隔", 0):
            with self.assertRaises(RuntimeError) as ctx:
                self._搜一次()
        self.assertNotIn(_PROXY_TOKEN, str(ctx.exception))
        self.assertEqual(len(self.请求), 2)

    def test_proxy_url_trailing_slash_normalised(self):
        self._设中转(url=_PROXY_URL + "/")
        self._搜一次()
        self.assertTrue(self.请求[0].full_url.startswith(_PROXY_URL + "/mods/search?"))

    def test_explicit_key_goes_direct(self):
        self._设中转()
        self._搜一次(key=_EXPLICIT_KEY)
        req = self.请求[0]
        self.assertTrue(req.full_url.startswith(mod_search.CURSEFORGE_API + "/mods/search?"))
        self.assertEqual(self._头(req, "x-api-key"), _EXPLICIT_KEY)
        self.assertIsNone(self._头(req, "X-MCT-App-Token"))

    def test_local_key_direct_without_proxy(self):
        self.assertTrue(secrets.set_key(_LOCAL_KEY))
        self._搜一次()
        req = self.请求[0]
        self.assertTrue(req.full_url.startswith(mod_search.CURSEFORGE_API + "/mods/search?"))
        self.assertEqual(self._头(req, "x-api-key"), _LOCAL_KEY)

    def test_proxy_requires_https(self):
        self._设中转(url="http://proxy.example.test")
        with self.assertRaises(RuntimeError) as ctx:
            self._搜一次()
        self.assertIn("https://", str(ctx.exception))
        self.assertEqual(self.请求, [])          # 地址不对就不该发请求

    def test_proxy_401_gives_token_hint(self):
        self._设中转()
        self._异常 = urllib.error.HTTPError(
            _PROXY_URL + "/mods/search", 401, "Unauthorized", {}, None)
        with self.assertRaises(RuntimeError) as ctx:
            self._搜一次()
        self.assertIn("中转拒绝了 APP_TOKEN", str(ctx.exception))
        self.assertNotIn(_PROXY_TOKEN, str(ctx.exception))

    # ---- 可用性判断与测试按钮 ----

    def test_available_only_when_both_proxy_parts_present(self):
        self.assertFalse(mod_search.curseforge_available())
        with self.assertRaises(mod_search.CurseForgeNoKey):
            self._搜一次()
        os.environ["MCTOOL_CF_PROXY_URL"] = _PROXY_URL      # 只配一半不算配好
        self.assertFalse(secrets.has_proxy())
        self.assertFalse(mod_search.curseforge_available())
        os.environ["MCTOOL_CF_PROXY_TOKEN"] = _PROXY_TOKEN
        self.assertTrue(secrets.has_proxy())
        self.assertTrue(mod_search.curseforge_available())

    def test_test_key_uses_proxy_when_configured(self):
        self._设中转()
        ok, 说明 = mod_search.test_curseforge_key()
        self.assertTrue(ok)
        self.assertIn("中转可用", 说明)
        self.assertNotIn(_PROXY_TOKEN, 说明)
        self.assertTrue(self.请求[0].full_url.startswith(_PROXY_URL + "/mods/search?"))

    def test_test_key_explicit_bypasses_proxy(self):
        self._设中转()
        ok, 说明 = mod_search.test_curseforge_key(_EXPLICIT_KEY)
        self.assertTrue(ok)
        self.assertIn("Key 可用", 说明)
        self.assertTrue(self.请求[0].full_url.startswith(
            mod_search.CURSEFORGE_API + "/mods/search?"))

    def test_test_key_without_anything(self):
        ok, 说明 = mod_search.test_curseforge_key()
        self.assertFalse(ok)
        self.assertIn("没配中转", 说明)
        self.assertEqual(self.请求, [])

    # ---- 打包内置默认值 ----

    def test_builtin_proxy_used_when_no_env_or_file(self):
        secrets.BUILTIN_PROXY_URL = "https://builtin.example.test"
        secrets.BUILTIN_PROXY_TOKEN = "builtin-token-" + "b" * 30
        self.assertTrue(secrets.has_proxy())
        self.assertTrue(mod_search.curseforge_available())
        self._搜一次()
        req = self.请求[0]
        self.assertTrue(req.full_url.startswith("https://builtin.example.test/mods/search?"))
        self.assertEqual(self._头(req, "X-MCT-App-Token"), secrets.BUILTIN_PROXY_TOKEN)

    def test_file_and_env_override_builtin_proxy(self):
        secrets.BUILTIN_PROXY_URL = "https://builtin.example.test"
        secrets.BUILTIN_PROXY_TOKEN = "builtin-token-" + "b" * 30
        secrets.SECRET_FILE.write_text(json.dumps({
            secrets.FIELD_PROXY_URL: "https://file.example.test",
            secrets.FIELD_PROXY_TOKEN: "file-token-" + "c" * 30,
        }), encoding="utf-8")
        self.assertEqual(secrets.get_proxy_url(), "https://file.example.test")
        self.assertEqual(secrets.get_proxy_token(), "file-token-" + "c" * 30)
        self._设中转(url="https://env.example.test", token="env-token-" + "d" * 30)
        self.assertEqual(secrets.get_proxy_url(), "https://env.example.test")
        self.assertEqual(secrets.get_proxy_token(), "env-token-" + "d" * 30)

    def test_user_key_overrides_builtin_proxy(self):
        secrets.BUILTIN_PROXY_URL = "https://builtin.example.test"
        secrets.BUILTIN_PROXY_TOKEN = "builtin-token-" + "b" * 30
        self.assertTrue(secrets.set_key(_LOCAL_KEY))
        self.assertEqual(secrets.proxy_source(), "内置")
        self.assertTrue(secrets.has_user_key())
        self._搜一次()
        req = self.请求[0]
        self.assertTrue(req.full_url.startswith(mod_search.CURSEFORGE_API + "/mods/search?"))
        self.assertEqual(self._头(req, "x-api-key"), _LOCAL_KEY)
        self.assertIsNone(self._头(req, "X-MCT-App-Token"))
        ok, 说明 = mod_search.test_curseforge_key()
        self.assertTrue(ok)
        self.assertIn("Key 可用", 说明)

    def test_builtin_proxy_preferred_over_builtin_key(self):
        secrets.BUILTIN_KEY = _LOCAL_KEY
        secrets.BUILTIN_PROXY_URL = "https://builtin.example.test"
        secrets.BUILTIN_PROXY_TOKEN = "builtin-token-" + "b" * 30
        self._搜一次()
        req = self.请求[0]
        self.assertTrue(req.full_url.startswith("https://builtin.example.test/mods/search?"))
        self.assertEqual(self._头(req, "X-MCT-App-Token"), secrets.BUILTIN_PROXY_TOKEN)
        self.assertIsNone(self._头(req, "x-api-key"))

    def test_builtin_proxy_partial_is_not_configured(self):
        secrets.BUILTIN_PROXY_URL = "https://builtin.example.test"
        self.assertFalse(secrets.has_proxy())

    # ---- 脱敏与密钥文件字段保留 ----

    def test_redact_masks_env_proxy_token(self):
        self._设中转()
        out = secrets.redact("请求失败 token=" + _PROXY_TOKEN + " 结束")
        self.assertNotIn(_PROXY_TOKEN, out)
        self.assertIn(secrets.MASK, out)
        out2 = secrets.redact("X-MCT-App-Token: " + _PROXY_TOKEN)
        self.assertNotIn(_PROXY_TOKEN, out2)

    def test_set_and_clear_key_preserve_proxy_fields(self):
        secrets.SECRET_FILE.write_text(json.dumps({
            secrets.FIELD_PROXY_URL: _PROXY_URL,
            secrets.FIELD_PROXY_TOKEN: _PROXY_TOKEN,
        }), encoding="utf-8")
        self.assertTrue(secrets.set_key(_LOCAL_KEY))
        数据 = json.loads(secrets.SECRET_FILE.read_text(encoding="utf-8"))
        self.assertEqual(数据[secrets.FIELD], _LOCAL_KEY)
        self.assertEqual(数据[secrets.FIELD_PROXY_URL], _PROXY_URL)
        self.assertEqual(数据[secrets.FIELD_PROXY_TOKEN], _PROXY_TOKEN)

        self.assertTrue(secrets.clear_key())
        数据 = json.loads(secrets.SECRET_FILE.read_text(encoding="utf-8"))
        self.assertNotIn(secrets.FIELD, 数据)
        self.assertEqual(数据[secrets.FIELD_PROXY_TOKEN], _PROXY_TOKEN)
        self.assertEqual(数据[secrets.FIELD_PROXY_URL], _PROXY_URL)


class BuildSeedInjectionTests(unittest.TestCase):
    """打包时 生成内置Key.py 把中转默认值写进 _build_seed.py（不落明文）。"""

    @classmethod
    def setUpClass(cls):
        import importlib.util
        路径 = Path(__file__).resolve().parent.parent / "生成内置Key.py"
        spec = importlib.util.spec_from_file_location("gen_build_seed", 路径)
        cls.gen = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.gen)

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="mctool_seed_")
        self.种子 = Path(self._tmp.name) / "_build_seed.py"
        self._旧种子 = self.gen.种子文件
        self.gen.种子文件 = self.种子
        self._旧env = {k: os.environ.get(k) for k in (
            "MCTOOL_CF_KEY", "MCTOOL_CF_PROXY_URL", "MCTOOL_CF_PROXY_TOKEN")}
        for k in self._旧env:
            os.environ.pop(k, None)

    def tearDown(self):
        self.gen.种子文件 = self._旧种子
        for k, v in self._旧env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def test_assembly_roundtrips_and_hides_plaintext(self):
        文本, 摘要 = self.gen.组装种子(
            key=_LOCAL_KEY, proxy_url=_PROXY_URL + "/", proxy_token=_PROXY_TOKEN)
        self.assertTrue(文本)
        self.assertNotIn(_LOCAL_KEY, 文本)
        self.assertNotIn(_PROXY_TOKEN, 文本)
        self.assertNotIn(_PROXY_URL, 文本)
        ns = {}
        exec(文本, ns)
        self.assertEqual(secrets._解(ns["BLOB"]), _LOCAL_KEY)
        self.assertEqual(secrets._解(ns["PROXY_URL_BLOB"]), _PROXY_URL)
        self.assertEqual(secrets._解(ns["PROXY_TOKEN_BLOB"]), _PROXY_TOKEN)
        self.assertIn("key 指纹", 摘要)
        self.assertIn("中转 token 指纹", 摘要)
        self.assertNotIn(_PROXY_TOKEN, 摘要)

    def test_assembly_proxy_only_has_no_key_blob(self):
        文本, _ = self.gen.组装种子(proxy_url=_PROXY_URL, proxy_token=_PROXY_TOKEN)
        ns = {}
        exec(文本, ns)
        self.assertNotIn("BLOB", ns)
        self.assertEqual(secrets._解(ns["PROXY_TOKEN_BLOB"]), _PROXY_TOKEN)

    def test_assembly_empty_returns_empty(self):
        self.assertEqual(self.gen.组装种子(), ("", ""))

    def test_main_injects_both_proxy_vars(self):
        os.environ["MCTOOL_CF_PROXY_URL"] = _PROXY_URL
        os.environ["MCTOOL_CF_PROXY_TOKEN"] = _PROXY_TOKEN
        self.assertEqual(self.gen.main(), 0)
        self.assertTrue(self.种子.exists())
        ns = {}
        exec(self.种子.read_text(encoding="utf-8"), ns)
        self.assertEqual(secrets._解(ns["PROXY_URL_BLOB"]), _PROXY_URL)
        self.assertEqual(secrets._解(ns["PROXY_TOKEN_BLOB"]), _PROXY_TOKEN)

    def test_partial_proxy_or_invalid_inputs_stop_the_build(self):
        for fields in ({"MCTOOL_CF_PROXY_URL": _PROXY_URL},
                       {"MCTOOL_CF_PROXY_TOKEN": _PROXY_TOKEN},
                       {"MCTOOL_CF_PROXY_URL": "http://example.test", "MCTOOL_CF_PROXY_TOKEN": _PROXY_TOKEN},
                       {"MCTOOL_CF_KEY": "invalid\nheader"}):
            with mock.patch.dict(os.environ, fields):
                self.种子.write_text("stale")
                self.assertNotEqual(self.gen.main(), 0)
                self.assertFalse(self.种子.exists())

    def test_failure_and_cleanup_remove_only_build_seed_and_its_bytecode(self):
        cache = self.种子.parent / "__pycache__"
        cache.mkdir()
        keep = cache / "_build_seed_extra.cpython-312.pyc"
        keep.write_bytes(b"keep")
        stale = [self.种子, self.种子.with_suffix(".pyc"), cache / "_build_seed.cpython-312.opt-1.pyc"]
        os.environ.update(MCTOOL_CF_PROXY_URL=_PROXY_URL, MCTOOL_CF_PROXY_TOKEN=_PROXY_TOKEN)
        for target in ("组装种子", "_写种子"):
            for path in stale:
                path.write_bytes(b"old")
            with mock.patch.object(self.gen, target, side_effect=OSError(_PROXY_TOKEN)), \
                    mock.patch("sys.stdout", new_callable=io.StringIO) as output:
                self.assertNotEqual(self.gen.main(), 0)
                self.assertNotIn(_PROXY_TOKEN, output.getvalue())
            self.assertFalse(any(path.exists() for path in stale))
        self.assertEqual(self.gen.main(), 0)
        self.assertTrue(self.种子.is_file())
        self.assertEqual(self.gen.main(cleanup=True), 0)
        self.assertFalse(self.种子.exists())
        self.assertEqual(keep.read_bytes(), b"keep")

    def test_failed_replace_leaves_no_temporary_seed(self):
        os.environ["MCTOOL_CF_KEY"] = _LOCAL_KEY
        with mock.patch("os.replace", side_effect=OSError("unavailable")):
            self.assertNotEqual(self.gen.main(), 0)
        self.assertEqual(list(self.种子.parent.iterdir()), [])

    def test_main_clears_stale_seed_when_nothing_set(self):
        self.种子.write_text('BLOB = "stale"\n', encoding="utf-8")
        self.assertEqual(self.gen.main(), 0)
        self.assertFalse(self.种子.exists())


if __name__ == "__main__":
    unittest.main()
