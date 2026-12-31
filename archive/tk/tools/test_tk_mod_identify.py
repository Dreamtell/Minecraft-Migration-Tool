"""Tk 详情搜索单独建进程验证，不在 Qt 测试中创建 Tk。"""
import os
import sys
import time
import tkinter as tk
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))
from _testcfg import use_temp_config


class TkProxySettingsTests(unittest.TestCase):
    def test_custom_proxy_editor_sets_and_clears_only_the_pair(self):
        config = use_temp_config("mctool-tk-proxy-")
        os.environ.update(MCTOOL_MAIN="tk", MCTOOL_LANG="zh")
        from ui import mw_settings
        from utils import secrets
        from utils.theme import LIGHT_THEME
        self.enterContext(patch.multiple(
            secrets, SECRET_FILE=config.with_name("credentials.json"), BUILTIN_KEY="",
            BUILTIN_PROXY_URL="", BUILTIN_PROXY_TOKEN="", _缓存={"值": None, "来源": ""}))
        self.enterContext(patch.dict(os.environ, {secrets.ENV_KEY: "", secrets.ENV_PROXY_URL: "",
                                                 secrets.ENV_PROXY_TOKEN: ""}))
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        root.withdraw()
        self.addCleanup(root.destroy)
        host = mw_settings.SettingsMixin()
        host.theme = LIGHT_THEME
        host.toast = Mock()
        host._update_cf_key_label = Mock()
        host._add_cf_proxy_editor(root)
        self.assertTrue(secrets.set_key("personal"))
        token = os.urandom(18).hex()
        host.settings_cf_url.set("https://proxy.example.test/")
        host._edit_cf_proxy()
        self.assertFalse(secrets.has_proxy())
        host.settings_cf_token.set(token)
        host._edit_cf_proxy()
        self.assertEqual(secrets.get_proxy_config(), ("https://proxy.example.test", token))
        self.assertEqual(host.settings_cf_token.get(), "")
        host._edit_cf_proxy(clear=True)
        self.assertFalse(secrets.has_proxy())
        self.assertEqual(secrets.get_key(), "personal")
        self.assertNotIn(token, repr(host.toast.call_args_list))


class TkSearchTests(unittest.TestCase):
    def setUp(self):
        config = use_temp_config("mctool-tk-identity-")
        os.environ.update(MCTOOL_MAIN="tk", MCTOOL_LANG="zh")
        from ui import dialogs
        from utils.theme import LIGHT_THEME
        self.dialogs = dialogs
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.path = str(config.parent / "renamed.jar")
        with zipfile.ZipFile(self.path, "w") as jar:
            jar.writestr("fabric.mod.json", '{"id":"example","name":"Example","version":"1.2.0"}')
        create = dialogs.create_gradient_button
        self.actions = {}

        def button(parent, label, *args, **kwargs):
            widget = create(parent, label, *args, **kwargs)
            widget.set_command = lambda fn: self.actions.update({label: fn})
            return widget

        with patch.object(dialogs, "create_gradient_button", side_effect=button), \
                patch.object(dialogs, "focus_window"), patch.object(tk.Toplevel, "deiconify"), \
                patch.object(dialogs, "_detail_icon_photo", return_value=None):
            self.win = dialogs.show_mod_detail(self.root, self.path, LIGHT_THEME,
                                               env={"mc": "1.20.1", "loader": "forge"})
        self.tree = self.win._search_tree
        self.search = self.actions["🔍 联网搜索"]
        self.query = next(w.entry for w in self.win._search_muted_hint.master.winfo_children()
                          if isinstance(w, dialogs.RoundedEntry))
        self.hit = dict(title="Example", author="Author", downloads=10, slug="example",
                        source="modrinth", project_id="pid", matched_version="1.3.0",
                        matched_file_id="vid", match_kind="exact", is_match=True)
        self.cf = dict(title="Similar", author="Other", downloads=10, slug="similar",
                       source="curseforge", project_id=75, match_kind="possible", is_match=True)

    def pump_until(self, predicate):
        timeout = time.monotonic() + 4
        while time.monotonic() < timeout:
            self.root.update()
            if predicate():
                return
            time.sleep(0.01)
        self.fail(self.win._search_status.cget("text"))

    def test_release_and_latest_are_bound_to_the_same_result(self):
        d = self.dialogs
        with patch.object(d.mod_identify, "search_projects", return_value=([self.hit, self.cf], [])) as find, \
                patch.object(d, "fetch_project_latest",
                             return_value=dict(latest_version="1.3.0", download_url="one")) as mr, \
                patch.object(d, "fetch_project_latest_curseforge",
                             return_value=dict(latest_version="8.0", download_url="two")) as cf:
            self.search()
            self.pump_until(lambda: self.tree.exists("1") and
                            all("获取中" not in self.tree.set(i, "version") for i in ("0", "1")))
        self.assertEqual(find.call_args.kwargs["jar_path"], self.path)
        mr.assert_called_once_with("pid", mc_version="1.20.1", loader="forge")
        cf.assert_called_once_with(75, mc_version="1.20.1", loader="forge", slug="similar", website="")
        self.assertIn("精确匹配", self.tree.set("0", "name"))
        self.assertEqual(self.tree.set("0", "release"), "1.3.0")
        self.assertEqual(self.tree.set("0", "version"), "1.3.0")
        self.assertEqual(self.tree.set("1", "version"), "8.0")
        self.assertEqual((self.hit["download_url"], self.cf["download_url"]), ("one", "two"))

    def test_close_cancels_search_poll(self):
        def timers():
            return self.root.tk.splitlist(self.root.tk.call("after", "info"))

        active = [key for key in timers() if "poll_queue" in str(self.root.tk.call("after", "info", key))]
        self.assertEqual(len(active), 1)
        self.win.destroy()
        self.assertNotIn(active[0], timers())

    def test_edited_query_never_reads_jar_or_drops_filters(self):
        self.query.delete(0, "end")
        self.query.insert(0, "Manual")
        with patch.object(self.dialogs.mod_identify, "search_projects", return_value=([], [])) as find:
            self.search()
            self.pump_until(lambda: "没有找到" in self.win._search_status.cget("text"))
        self.assertEqual([(c.args[0], c.kwargs["jar_path"], c.kwargs["mc_version"])
                          for c in find.call_args_list], [("Manual", "", "1.20.1")])


if __name__ == "__main__":
    unittest.main()
