"""MixinApply 规则的回归测试。

用合成日志覆盖五种结局：缺类、Java 版本不够、mixin 配置损坏、两个配置冲突、
以及需要扫描 jar 才能定位的 "merged by <包>"。jar 用 zipfile 现做。
"""
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Minecraft迁移工具'))
os.environ['MCTOOL_LANG'] = 'zh'

from core.crash_analyser import analyse, build_rules, from_instance_dir  # noqa: E402
from core.crash_analyser.modlist import Mod                             # noqa: E402

MODS = [
    Mod('foo.jar', mod_id='foo', version='1.0', mixin_configs=['foo.mixins.json']),
    Mod('bar.jar', mod_id='bar', version='1.0', mixin_configs=['bar.mixins.json']),
]


def finding(findings, name):
    for item in findings:
        if item.reason_name == name:
            return item
    return None


class MixinApplyTests(unittest.TestCase):
    def _ctx(self, text, jars=()):
        temp = tempfile.TemporaryDirectory(prefix='mctool-mixin-')
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / 'logs').mkdir(parents=True)
        (root / 'mods').mkdir()
        (root / 'logs' / 'latest.log').write_text(text, encoding='utf-8')
        for name, entries in jars:
            with zipfile.ZipFile(root / 'mods' / name, 'w') as jar:
                for entry in entries:
                    jar.writestr(entry, '')
        return from_instance_dir(root, mods=list(MODS))

    def _hit(self, text, jars=()):
        ctx = self._ctx(text, jars=jars)
        return finding(analyse(ctx.logs, ctx), 'MixinApply')

    def test_rule_is_registered(self):
        self.assertIn('MixinApply', {rule.name for rule in build_rules()})

    def test_missing_class(self):
        hit = self._hit(
            'Caused by: org.spongepowered.asm.mixin.throwables.ClassMetadataNotFoundException: '
            'com.example.Missing\n')
        self.assertIsNotNone(hit)
        self.assertIn('com.example.Missing', hit.message)
        self.assertEqual(hit.actions[0]['kind'], 'find_missing_class')
        self.assertNotIn('$', hit.message)

    def test_missing_class_escapes_html_in_message_not_action(self):
        hit = self._hit(
            'Caused by: org.spongepowered.asm.mixin.throwables.ClassMetadataNotFoundException: '
            'com.example.<Init>&Foo\n')
        self.assertIsNotNone(hit)
        self.assertIn('com.example.&lt;Init&gt;&amp;Foo', hit.message)
        self.assertEqual(hit.actions[0]['missing_class'], 'com.example.<Init>&Foo')

    def test_required_java_version(self):
        hit = self._hit(
            'Loading Minecraft 1.20.1 with Fabric Loader 0.15.11\n'
            'Java version: 17.0.8, vendor: Eclipse Adoptium\n'
            'org.spongepowered.asm.launch.MixinInitialisationError: '
            'Error initialising mixin config foo.mixins.json\n'
            'Caused by: java.lang.IllegalArgumentException: The requested compatibility level '
            'JAVA_21 could not be set. Level is not supported by the active JRE or ASM version 9.0\n')
        self.assertIsNotNone(hit)
        self.assertIn('JAVA_21', hit.message)
        self.assertIn('JAVA_17', hit.message)     # 当前运行游戏的 Java 大版本
        self.assertNotIn('$', hit.message)

    def test_missing_or_corrupted_config(self):
        hit = self._hit(
            'org.spongepowered.asm.launch.MixinInitialisationError: '
            'Error initialising mixin config unknown.mixins.json\n'
            "Caused by: java.lang.IllegalArgumentException: The specified resource "
            "'unknown.mixins.json' was invalid or could not be read\n")
        self.assertIsNotNone(hit)
        self.assertIn('unknown.mixins.json', hit.message)
        self.assertEqual(hit.actions[0]['kind'], 'search_mods')
        self.assertEqual(hit.actions[0]['query'], 'unknown.mixins.json')

    def test_conflicting_mixins(self):
        hit = self._hit(
            'Caused by: org.spongepowered.asm.mixin.injection.throwables.InvalidInjectionException: '
            '[foo.mixins.json] conflicting handler\n'
            '[foo.mixins.json] bar.mixins.json conflict. Skipping foo.mixins.json\n')
        self.assertIsNotNone(hit)
        self.assertIn('bar.mixins.json', hit.message)
        self.assertIn('bar.jar', hit.message)

    def test_conflicting_jar_resolved_by_scanning(self):
        # 冲突包只在 bar.jar 里，配置属于 foo.jar —— 扫描应当把 $MOD_2$ 指到 bar.jar
        hit = self._hit(
            'Caused by: org.spongepowered.asm.mixin.injection.throwables.InvalidInjectionException: '
            '[foo.mixins.json] handler merged by com.example.mixin \n',
            jars=[('bar.jar', ['com/example/mixin/', 'com/example/mixin/X.class'])])
        self.assertIsNotNone(hit)
        self.assertIn('bar.jar', hit.message)
        self.assertNotIn('Unknown', hit.message)
        self.assertNotIn('$', hit.message)

    def test_no_match_returns_none(self):
        self.assertIsNone(self._hit('nothing interesting here\n'))


if __name__ == '__main__':
    unittest.main()
