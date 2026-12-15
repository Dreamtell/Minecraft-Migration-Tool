# core/crash_analyser/rules/__init__.py
"""规则目录与消息文案（多语言）。

规则目录由上游 Java 源码生成（catalog.json），不是手抄的：

    _dctest/_build_catalog.py  ──→  catalog.json          60 条规则的元数据
                                  messages_en.json      规则消息的英文原文
                                  messages_zh.json      同一批键的中文（取自上游 zh_cn.json）

生成脚本在迁移仓库，重新生成只在规则集升级时做，平时不要手改这几个 JSON。

消息语言
    ``MESSAGES`` 不是普通 dict，而是"跟随当前语言"的只读目录：在
    ``message_language_scope("zh")`` 里 ``MESSAGES.get(key)`` 取中文，出了作用域回到默认。
    默认语言按 ``utils.i18n.language()``（项目配置里的 language），拿不到就是英文。
    这样规则实现里仍然写 ``MESSAGES.get(...)``，不用关心语言从哪来。
"""

import json
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

_DIR = Path(__file__).resolve().parent

CATALOG = json.loads((_DIR / "catalog.json").read_text(encoding="utf-8"))

_CATALOGS = {
    "en": json.loads((_DIR / "messages_en.json").read_text(encoding="utf-8")),
    "zh": json.loads((_DIR / "messages_zh.json").read_text(encoding="utf-8")),
}
SUPPORTED_LANGUAGES = tuple(_CATALOGS)

_language = ContextVar("crash_message_language", default=None)


def resolve_language(language=None):
    """显式语言 > 当前作用域 > 项目配置（utils.i18n.language）> 英文。"""
    if language in _CATALOGS:
        return language
    active = _language.get()
    if active in _CATALOGS:
        return active
    try:
        from utils.i18n import language as ui_language
        value = str(ui_language() or "").strip().lower()
        if value in _CATALOGS:
            return value
    except Exception:
        pass
    return "en"


def current_language():
    return _language.get() or resolve_language()


@contextmanager
def message_language_scope(language=None):
    """在块内按指定语言取文案；language=None 时沿用当前作用域/项目配置。"""
    token = _language.set(resolve_language(language))
    try:
        yield
    finally:
        _language.reset(token)


class _Messages:
    """语言感知的只读目录，保留 dict 的 .get 用法；缺键回退英文。"""

    def get(self, key, default=""):
        catalog = _CATALOGS.get(current_language(), {})
        value = catalog.get(key)
        if value is None:
            value = _CATALOGS["en"].get(key, default)
        return value

    def __getitem__(self, key):
        value = self.get(key, None)
        if value is None:
            raise KeyError(key)
        return value

    def __contains__(self, key):
        return key in _CATALOGS["en"] or key in _CATALOGS.get(current_language(), {})

    def __iter__(self):
        return iter(_CATALOGS["en"])

    def keys(self):
        return _CATALOGS["en"].keys()


MESSAGES = _Messages()

# 本批未移植的规则 → 原因。引擎会跳过它们，UI 可以据此提示"N 条规则未启用"。
# 注：ErroringEntity 的离线等价能力已由内置扩展规则 ErroringEntityOrBlockEntity 提供，
# 但原版 Codex 规则本身仍保留在 NOT_PORTED 清单以维持上游 catalog 60 条口径透明。
NOT_PORTED = {
    "CodexAnalysis": "Codex 在线分析集成（已由离线 report_parser + 扩展规则库补齐）",
    "CodexMessage": "Codex 在线分析集成（已由离线 report_parser + 扩展规则库补齐）",
    "ErroringEntity": "Codex 在线分析集成（已由内置离线规则 ErroringEntityOrBlockEntity 替代）",
    "ScriptedAnalysis": "依赖 JEXL 脚本引擎",
    "DuplicatedCrashAssistantMod": "需要扫描 mods 目录里重复的 Crash Assistant jar（通用重复 mod 已由 StaticDuplicateModIds 覆盖）",
}

# 消息里的 $LINK.X$ 占位符 → 可读名称（上游按语言取链接文字，这里给英文名）
LINK_LABELS = {
    "LINK.ADOPTIUM_JDK": "Adoptium JDK",
    "LINK.AMD_SUPPORT": "AMD support",
    "LINK.ATL": "ATLauncher",
    "LINK.AZUL_DOWNLOAD": "Azul Zulu",
    "LINK.CENSORED_ASM": "CensoredASM",
    "LINK.CONNECTOR": "Sinytra Connector",
    "LINK.EMBEDDIUM": "Embeddium",
    "LINK.FEATURE_RECYCLER": "Feature Recycler",
    "LINK.FERRITE_CORE": "FerriteCore",
    "LINK.FERRITE_CORE_ISSUES": "FerriteCore issue tracker",
    "LINK.GLFW_DOWNLOAD": "GLFW download",
    "LINK.HOW_FORCE_APP_USE_DISCRETE_GPU": "guide",
    "LINK.INDIUM": "Indium",
    "LINK.INTEL_DRIVERS": "Intel drivers",
    "LINK.LITHOSTITCHED": "Lithostitched",
    "LINK.MIXIN_EXTRAS_NEO": "MixinExtras",
    "LINK.MODERN_FIX": "ModernFix",
    "LINK.NVIDIA_DRIVERS": "NVIDIA drivers",
    "LINK.OPTIFINE_ALTERNATIVES": "alternatives",
    "LINK.RESULTS_OF_MEMORY_DIAGNOSTICS": "guide",
    "LINK.VINTAGE_FIX": "VintageFix",
    "LINK.VLC": "VLC",
}
