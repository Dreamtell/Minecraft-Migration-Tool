"""崩溃消息的多语言接入。

约定：
    * 默认语言跟项目配置走（utils.i18n.language()，测试环境是 zh）；
    * analyse(..., language=...) / build_rules(language=...) 可显式指定；
    * 缺键回退英文，再缺就用调用方给的默认值。
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

PRODUCT = Path(__file__).resolve().parents[1] / 'Minecraft迁移工具'
sys.path.insert(0, str(PRODUCT))
os.environ['MCTOOL_LANG'] = 'zh'

from core.crash_analyser import analyse, build_rules, from_instance_dir  # noqa: E402
from core.crash_analyser.rules import (                                  # noqa: E402
    MESSAGES,
    current_language,
    message_language_scope,
    resolve_language,
)


def finding(findings, name):
    for item in findings:
        if item.reason_name == name:
            return item
    return None


class MessageCatalogTests(unittest.TestCase):
    def test_default_follows_project_language(self):
        self.assertEqual(resolve_language(), 'zh')
        self.assertEqual(current_language(), 'zh')

    def test_explicit_language_wins(self):
        self.assertEqual(resolve_language('en'), 'en')
        self.assertEqual(resolve_language('fr'), 'zh')   # 不支持的语言 → 回落到当前/项目

    def test_scope_switches_text(self):
        with message_language_scope('zh'):
            zh = MESSAGES.get('warnings.out_of_memory_error')
        with message_language_scope('en'):
            en = MESSAGES.get('warnings.out_of_memory_error')
        self.assertNotEqual(zh, en)
        self.assertIn('内存', zh)
        self.assertIn('memory', en)

    def test_missing_key_fallback(self):
        self.assertEqual(MESSAGES.get('no.such.key', 'fallback'), 'fallback')
        self.assertEqual(MESSAGES.get('no.such.key'), '')

    def test_keys_are_complete(self):
        # 107 个键都有中文；缺了会静默回退英文，不容易发现
        with message_language_scope('zh'):
            for key in MESSAGES.keys():
                self.assertTrue(MESSAGES.get(key), msg=key)


class AnalyseLanguageTests(unittest.TestCase):
    def _ctx(self):
        temp = tempfile.TemporaryDirectory(prefix='mctool-crash-i18n-')
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root / 'logs').mkdir(parents=True)
        (root / 'mods').mkdir()
        (root / 'logs' / 'latest.log').write_text(
            'Loading Minecraft 1.20.1 with Fabric Loader 0.15.11\n'
            '-Xmx8G\n'
            'java.lang.OutOfMemoryError: Java heap space\n', encoding='utf-8')
        return from_instance_dir(root)

    def test_analyse_language_switch(self):
        ctx = self._ctx()
        zh = finding(analyse(ctx.logs, ctx, language='zh'), 'OutOfMemoryError')
        en = finding(analyse(ctx.logs, ctx, language='en'), 'OutOfMemoryError')
        self.assertIsNotNone(zh)
        self.assertIsNotNone(en)
        self.assertIn('内存', zh.message)
        self.assertIn('memory', en.message)
        # 占位符（含 $LANG 嵌套模板里的）在两种语言下都填好了
        for hit in (zh, en):
            self.assertIn('-Xmx8G', hit.message)
            self.assertNotIn('$', hit.message)

    def test_build_rules_language(self):
        zh = {rule.name: rule.message for rule in build_rules(language='zh')}
        en = {rule.name: rule.message for rule in build_rules(language='en')}
        self.assertNotEqual(zh['OutOfMemoryError'], en['OutOfMemoryError'])
        self.assertIn('内存', zh['OutOfMemoryError'])

    def test_invalid_language_falls_back(self):
        ctx = self._ctx()
        hit = finding(analyse(ctx.logs, ctx, language='klingon'), 'OutOfMemoryError')
        self.assertIsNotNone(hit)
        self.assertIn('内存', hit.message)     # 回落到项目语言（zh）


if __name__ == '__main__':
    unittest.main()
