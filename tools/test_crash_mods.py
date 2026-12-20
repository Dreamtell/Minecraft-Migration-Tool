"""mod 列表加载、快照差分，以及依赖它们的规则。

覆盖：
    * load_mods：jar 元数据（fabric.mod.json）+ mixin 配置兜底
    * 快照差分：首次为空、新增/更新/移除
    * ModuleFind / ModuleResolution（需要扫 jar 里的包目录）
    * AzureLib / EpicFight / Create6 的"最近有 mod 变动"闸门
"""
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

PRODUCT = Path(__file__).resolve().parents[1] / 'Minecraft迁移工具'
sys.path.insert(0, str(PRODUCT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ['MCTOOL_LANG'] = 'zh'

from _testcfg import use_temp_config          # noqa: E402

use_temp_config('mctool-crash-mods-')

from core.crash_analyser import (             # noqa: E402
    LogType,
    Mod,
    ModDiff,
    RuntimeContext,
    analyse,
    diff_and_update,
    from_instance_dir,
    load_mods,
)


def finding(findings, name):
    for item in findings:
        if item.reason_name == name:
            return item
    return None


def make_jar(path, entries):
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, 'w') as jar:
        for name, content in entries.items():
            jar.writestr(name, content)


class LoadModsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='mctool-crash-mods-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'mods').mkdir()

    def test_reads_metadata_and_mixin_configs(self):
        make_jar(self.root / 'mods' / 'foo.jar', {
            'fabric.mod.json': json.dumps({'id': 'foo', 'version': '1.2.3'}),
            'foo.mixins.json': '{}',
        })
        mods = load_mods(self.root)
        self.assertEqual(len(mods), 1)
        self.assertEqual(mods[0].jar_name, 'foo.jar')
        self.assertEqual(mods[0].mod_id, 'foo')
        self.assertEqual(mods[0].version, '1.2.3')
        self.assertEqual(mods[0].mixin_configs, ['foo.mixins.json'])

    def test_modlist_txt_takes_precedence(self):
        make_jar(self.root / 'mods' / 'bar.jar', {})
        (self.root / 'modlist.txt').write_text(
            'Mods count: 1\njar name | mod id | mod version | mixin configs\n'
            'bar.jar | bar | 2.0 | bar.mixins.json\n', encoding='utf-8')
        mods = load_mods(self.root)
        self.assertEqual(mods[0].mod_id, 'bar')
        self.assertEqual(mods[0].version, '2.0')
        self.assertEqual(mods[0].mixin_configs, ['bar.mixins.json'])

    def test_analysis_opens_each_jar_once_and_refreshes_on_next_run(self):
        from core.crash_analyser.runner import run_analysis_payload

        forge = self.root / 'mods' / 'forge.jar'
        broken = self.root / 'mods' / 'broken.jar'
        make_jar(forge, {'META-INF/mods.toml': '[[mods]]\nmodId="example"\nversion="1.0"'})
        broken.write_bytes(b'')
        (self.root / 'logs').mkdir()
        (self.root / 'logs' / 'latest.log').write_text(
            'Loading Minecraft 1.20.1 with Fabric Loader 0.15.11\n', encoding='utf-8')

        with mock.patch.object(zipfile, 'ZipFile', wraps=zipfile.ZipFile) as opened:
            result = run_analysis_payload(self.root, 'zh')
        self.assertCountEqual([call.args[0] for call in opened.call_args_list], [forge, broken])
        reasons = {item['title'] for item in result['findings']}
        self.assertIn('StaticWrongLoaderMods', reasons)
        self.assertIn('StaticCorruptedModJar', reasons)

        make_jar(broken, {'fabric.mod.json': '{"id":"fixed","version":"1"}'})
        forge.unlink()
        result = run_analysis_payload(self.root, 'zh')
        reasons = {item['title'] for item in result['findings']}
        self.assertNotIn('StaticWrongLoaderMods', reasons)
        self.assertNotIn('StaticCorruptedModJar', reasons)


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='mctool-crash-snap-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_first_run_is_empty(self):
        diff = diff_and_update(self.root, [Mod('a.jar', 'a', version='1.0')])
        self.assertTrue(diff.is_empty)

    def test_added_updated_removed(self):
        diff_and_update(self.root, [Mod('a.jar', 'a', version='1.0')])
        diff = diff_and_update(self.root, [
            Mod('a.jar', 'a', version='2.0'),
            Mod('b.jar', 'b', version='1.0'),
        ])
        self.assertEqual([m.mod_id for m in diff.added], ['b'])
        self.assertEqual([m.mod_id for m in diff.updated], ['a'])
        self.assertEqual(diff.removed, [])

        diff = diff_and_update(self.root, [Mod('b.jar', 'b', version='1.0')])
        self.assertEqual([m.mod_id for m in diff.removed], ['a'])
        self.assertEqual(diff.added, [])
        self.assertEqual(diff.updated, [])


class ModuleRuleTests(unittest.TestCase):
    def _instance(self, log_text, jars=(), mods=()):
        temp = tempfile.TemporaryDirectory(prefix='mctool-crash-module-')
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / 'logs').mkdir(parents=True)
        (root / 'mods').mkdir()
        (root / 'logs' / 'latest.log').write_text(log_text, encoding='utf-8')
        for name, entries in jars:
            make_jar(root / 'mods' / name, entries)
        return from_instance_dir(root, mods=list(mods))

    def test_module_find(self):
        ctx = self._instance(
            'java.lang.module.FindException: Module com.example.mod not found, required by foo\n',
            jars=[('foo.jar', {'com/example/mod/': ''})],
            mods=[Mod('foo.jar', 'foo')])
        hit = finding(analyse(ctx.logs, ctx), 'ModuleFind')
        self.assertIsNotNone(hit)
        self.assertIn('foo.jar', hit.message)
        self.assertNotIn('$', hit.message)

    def test_module_resolution_with_mixinextras_note(self):
        ctx = self._instance(
            'Forge mod loading, version 47.1.106, for MC 1.20.1\n'
            'java.lang.module.ResolutionException: Modules m and mixinextras.neoforge '
            'export package com.example.mod to module x\n',
            jars=[('m.jar', {'com/example/mod/': ''})],
            mods=[Mod('m.jar', 'm')])
        hit = finding(analyse(ctx.logs, ctx), 'ModuleResolution')
        self.assertIsNotNone(hit)
        self.assertIn('com.example.mod', hit.message)
        self.assertIn('Mixin', hit.message)     # mixinextras 提示（$LINK 已换成可读名）
        self.assertNotIn('$', hit.message)

    def test_successful_launch_suppresses(self):
        ctx = self._instance(
            'java.lang.module.FindException: Module com.example.mod not found, required by foo\n',
            jars=[('foo.jar', {'com/example/mod/': ''})],
            mods=[Mod('foo.jar', 'foo')])
        ctx.launched_successfully = True
        self.assertIsNone(finding(analyse(ctx.logs, ctx), 'ModuleFind'))


class DiffGatedRuleTests(unittest.TestCase):
    def _ctx(self, log_text, mods):
        temp = tempfile.TemporaryDirectory(prefix='mctool-crash-diff-')
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / 'logs').mkdir(parents=True)
        (root / 'mods').mkdir()
        (root / 'logs' / 'latest.log').write_text(log_text, encoding='utf-8')
        return from_instance_dir(root, mods=list(mods))

    def test_azurelib_requires_mod_change(self):
        text = 'java.lang.ClassNotFoundException: mod.azure.azurelib.Foo\n'
        ctx = self._ctx(text, [Mod('azurelib.jar', 'azurelib', version='1.0')])
        # 没有快照信息 → 放行（宁可多报）
        self.assertIsNotNone(finding(analyse(ctx.logs, ctx), 'AzureLibAddons'))
        # 有快照但没有任何变动 → 抑制
        ctx.mod_diff = ModDiff()
        self.assertIsNone(finding(analyse(ctx.logs, ctx), 'AzureLibAddons'))
        ctx.mod_diff = ModDiff(added=[Mod('azurelib.jar', 'azurelib', version='1.0')])
        self.assertIsNotNone(finding(analyse(ctx.logs, ctx), 'AzureLibAddons'))

    def test_create6_railways_version_logic(self):
        # 故意用不命中 Create6Addons 正则的日志，单独验证 railways 版本配对分支
        text = 'Loading Minecraft 1.20.1 with Forge 47.2.0\n'
        ctx = self._ctx(text, [
            Mod('create.jar', 'create', version='6.0.0'),
            Mod('railways.jar', 'railways', version='1.6.9'),
        ])
        ctx.minecraft_version = '1.20.1'
        ctx.mod_diff = ModDiff(added=[Mod('create.jar', 'create', version='6.0.0')])
        self.assertIsNotNone(finding(analyse(ctx.logs, ctx), 'Create6Addons'))

        # railways 版本够了 → 不报
        ctx2 = self._ctx(text, [
            Mod('create.jar', 'create', version='6.0.0'),
            Mod('railways.jar', 'railways', version='1.6.10'),
        ])
        ctx2.minecraft_version = '1.20.1'
        ctx2.mod_diff = ModDiff(added=[Mod('create.jar', 'create', version='6.0.0')])
        self.assertIsNone(finding(analyse(ctx2.logs, ctx2), 'Create6Addons'))

    def test_create6_regex_branch_hits_on_missing_create_class(self):
        """Create6Addons 含多条 (?i) 正则，拼接后必须能正常编译并命中。"""
        text = 'java.lang.NoClassDefFoundError: com/simibubi/create/content/kinetics/Block\n'
        ctx = self._ctx(text, [Mod('create.jar', 'create', version='6.0.0')])
        ctx.minecraft_version = '1.20.1'
        ctx.mod_diff = ModDiff(added=[Mod('create.jar', 'create', version='6.0.0')])
        self.assertIsNotNone(finding(analyse(ctx.logs, ctx), 'Create6Addons'))

        # 大小写不敏感同样命中（验证 (?i:...) 局部标志生效）
        text_ci = 'JAVA.LANG.CLASSNOTFOUNDEXCEPTION: net/createmod/catnip/Foo\n'
        ctx_ci = self._ctx(text_ci, [Mod('create.jar', 'create', version='6.0.0')])
        ctx_ci.minecraft_version = '1.20.1'
        ctx_ci.mod_diff = ModDiff(added=[Mod('create.jar', 'create', version='6.0.0')])
        self.assertIsNotNone(finding(analyse(ctx_ci.logs, ctx_ci), 'Create6Addons'))

    def test_epicfight_requires_mod_change(self):
        text = 'java.lang.ClassNotFoundException: yesman.epicfight.Foo\n'
        ctx = self._ctx(text, [Mod('epicfight.jar', 'epicfight', version='1.0')])
        ctx.mod_diff = ModDiff()
        self.assertIsNone(finding(analyse(ctx.logs, ctx), 'EpicFightAddons'))
        ctx.mod_diff = ModDiff(updated=[Mod('epicfight.jar', 'epicfight', version='2.0')])
        self.assertIsNotNone(finding(analyse(ctx.logs, ctx), 'EpicFightAddons'))


class ConnectorRuleTests(unittest.TestCase):
    def _ctx(self, log_text, mods):
        temp = tempfile.TemporaryDirectory(prefix='mctool-crash-connector-')
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / 'logs').mkdir(parents=True)
        (root / 'mods').mkdir()
        (root / 'logs' / 'latest.log').write_text(log_text, encoding='utf-8')
        return from_instance_dir(root, mods=list(mods))

    def test_reports_incompatible_fabric_mods(self):
        ctx = self._ctx(
            'Forge mod loading, version 47.1.106, for MC 1.20.1\n',
            [Mod('connector.jar', 'connectormod'),
             Mod('sodium.jar', 'sodium', version='0.5.8'),
             Mod('iris.jar', 'iris', version='1.6.5')])
        hit = finding(analyse(ctx.logs, ctx), 'ConnectorIncompatibleFabricMods')
        self.assertIsNotNone(hit)
        self.assertIn('Embeddium', hit.message)
        self.assertIn('Oculus', hit.message)
        self.assertIn('sodium', hit.message)
        self.assertNotIn('$', hit.message)

    def test_connector_detected_by_jar_name(self):
        ctx = self._ctx(
            'Forge mod loading, version 47.1.106, for MC 1.20.1\n',
            [Mod('sinytra-connector-1.0.0.jar'),
             Mod('lithium.jar', 'lithium', version='0.12')])
        hit = finding(analyse(ctx.logs, ctx), 'ConnectorIncompatibleFabricMods')
        self.assertIsNotNone(hit)
        self.assertIn('Radium', hit.message)

    def test_neoforge_is_not_applicable(self):
        ctx = self._ctx(
            'Loading Minecraft 1.21.1 with NeoForge 21.1.9\n',
            [Mod('connector.jar', 'connectormod'),
             Mod('sodium.jar', 'sodium', version='0.5.8')])
        self.assertIsNone(finding(analyse(ctx.logs, ctx), 'ConnectorIncompatibleFabricMods'))

    def test_without_connector(self):
        ctx = self._ctx(
            'Forge mod loading, version 47.1.106, for MC 1.20.1\n',
            [Mod('sodium.jar', 'sodium', version='0.5.8')])
        self.assertIsNone(finding(analyse(ctx.logs, ctx), 'ConnectorIncompatibleFabricMods'))

    def test_connector_without_incompatible_mods(self):
        ctx = self._ctx(
            'Forge mod loading, version 47.1.106, for MC 1.20.1\n',
            [Mod('connector.jar', 'connectormod'),
             Mod('other.jar', 'other', version='1.0')])
        self.assertIsNone(finding(analyse(ctx.logs, ctx), 'ConnectorIncompatibleFabricMods'))


if __name__ == '__main__':
    unittest.main()
