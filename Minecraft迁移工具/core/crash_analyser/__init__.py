# core/crash_analyser/__init__.py
"""崩溃分析（Crash Assistant 业务逻辑的 Python 移植）。

目录职责
    versions.py        Maven 语义的版本比较（MC 版本、加载器版本、依赖区间）
    modlist.py         modlist.txt 的解析/写出 + Mod 模型
    regex_compat.py    Java 正则方言 → Python re
    java_compat.py     Java 字符串/数字语义垫片
    logs.py            Log / LogType / RegexChecker / 实例日志收集
    context.py         运行上下文（context.json 或从实例目录推断）
    hs_err_parser.py   hs_err_pid*.log 解析（Problematic frame / 页文件）
    analyser.py        规则引擎（catalog + overrides → Findings）
    rules/             catalog.json（由上游 Java 生成）、messages_en.json、overrides.py

约束
    * **不碰 UI、不碰 Qt**（与 core/ 其它模块一致），也不联网；
    * 判定文案保持英文原样，翻译留给 UI 层（utils/i18n.py）；
    * 所有"从 Java 抄来的语义"都走 java_compat / regex_compat，别就地重写；
    * 未移植的规则在 rules/__init__.py::NOT_PORTED 里列明原因，引擎会跳过。

已知未覆盖
    MixinApply、ModuleFind / ModuleResolution（需扫描 jar 内模块）、
    ConnectorIncompatibleFabricMods、Codex 在线分析、JEXL 脚本规则、
    依赖 ModListDiff 的三条 mod 组合规则、DuplicatedCrashAssistantMod。
"""

from .analyser import Finding, Rule, analyse, build_rules, render_message, skipped_rules
from .context import RuntimeContext, from_instance_dir, load_context_file, resolve
from .hs_err_parser import HsErrParsingResult, parse_hs_err
from .logs import (
    Log,
    LogReader,
    LogType,
    collect_logs,
    log_contains_one_of_patterns,
)
from .mods import load_mods
from .snapshots import ModDiff, diff_and_update, diff_mods, load_snapshot
from .modlist import (
    Mod,
    ModListTxtParseException,
    ModPathError,
    parse_modlist_file,
    parse_modlist_text,
    resolve_direct_mod_file,
    write_modlist,
)
from .regex_compat import (
    JavaRegexUnsupportedError,
    compile_java,
    java_pattern_to_python,
)
from .versions import (
    ComparableVersion,
    in_range,
    is_equal,
    is_greater,
    is_greater_than_or_equal,
    is_lower,
    is_lower_than_or_equal,
)

__all__ = [
    "ComparableVersion",
    "in_range", "is_equal", "is_greater", "is_greater_than_or_equal",
    "is_lower", "is_lower_than_or_equal",
    "Mod", "ModListTxtParseException", "ModPathError",
    "parse_modlist_file", "parse_modlist_text", "resolve_direct_mod_file", "write_modlist",
    "compile_java", "java_pattern_to_python", "JavaRegexUnsupportedError",
    "Log", "LogReader", "LogType", "collect_logs", "log_contains_one_of_patterns",
    "RuntimeContext", "from_instance_dir", "load_context_file", "resolve",
    "HsErrParsingResult", "parse_hs_err",
    "load_mods", "ModDiff", "diff_and_update", "diff_mods", "load_snapshot",
    "Rule", "Finding", "analyse", "build_rules", "render_message", "skipped_rules",
]
