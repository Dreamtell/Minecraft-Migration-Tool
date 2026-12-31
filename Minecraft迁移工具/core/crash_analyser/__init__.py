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
    rules/             catalog.json（由上游 Java 生成）、messages_en/zh.json、overrides.py、mixin_apply.py
    mods.py            实例 mod 列表收集（modlist.txt / mods/*.jar 元数据与 mixin 配置）
    snapshots.py       mod 列表快照与差分（ModDiff）
    module_finder.py   按包名/类名扫 jar 定位冲突模组

约束
    * **不碰 UI、不碰 Qt**（与 core/ 其它模块一致），也不联网；
    * 规则消息自带中英文数据（messages_en.json / messages_zh.json），与 UI 词典隔离；
    * 所有"从 Java 抄来的语义"都走 java_compat / regex_compat，别就地重写；
    * 未移植的规则在 rules/__init__.py::NOT_PORTED 里列明原因，引擎会跳过。

已知未覆盖（5 条，见 rules/__init__.py::NOT_PORTED）
    Codex 在线分析（CodexAnalysis / CodexMessage / ErroringEntity）、
    JEXL 脚本规则（ScriptedAnalysis）、DuplicatedCrashAssistantMod。
"""

from .analyser import Finding, Rule, analyse, build_rules, render_message, skipped_rules
from .context import (
    RuntimeContext,
    from_instance_dir,
    from_logs,
    infer_instance_dir,
    load_context_file,
    resolve,
)
from .hs_err_parser import HsErrParsingResult, parse_hs_err
from .mod_health import StaticIssue, scan_instance_health
from .plain_guide import PlainExplanation, build_overview_plain, explain_finding
from .report_parser import (
    CrashReportSummary,
    FailedMod,
    SuspectedMod,
    format_summary,
    parse_crash_report,
    parse_hs_err_summary,
    parse_log_exception,
)
from .logs import (
    Log,
    LogReader,
    LogType,
    collect_custom_logs,
    collect_logs,
    has_analyzable_logs,
    infer_log_type,
    log_contains_one_of_patterns,
)
from .mods import load_mods
from .selection import LogSelection, select_logs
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
    "LogSelection", "select_logs",
    "Log", "LogReader", "LogType", "collect_logs", "collect_custom_logs",
    "has_analyzable_logs", "infer_log_type", "log_contains_one_of_patterns",
    "RuntimeContext", "from_instance_dir", "from_logs", "infer_instance_dir",
    "load_context_file", "resolve",
    "HsErrParsingResult", "parse_hs_err",
    "StaticIssue", "scan_instance_health",
    "PlainExplanation", "explain_finding", "build_overview_plain",
    "CrashReportSummary", "FailedMod", "SuspectedMod",
    "parse_crash_report", "parse_hs_err_summary", "parse_log_exception", "format_summary",
    "load_mods", "ModDiff", "diff_and_update", "diff_mods", "load_snapshot",
    "Rule", "Finding", "analyse", "build_rules", "render_message", "skipped_rules",
]
