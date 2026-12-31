# core/crash_analyser/analyser.py
"""规则引擎：把日志喂给规则、收集命中、去重排序。

对应 Crash Assistant 的 LogAnalyser + KnownCrashReason + KnownCrashReasonMessage，
去掉 GUI/上传/线程池那部分，只保留"输入日志 → 输出结论"。

与 Java 版的区别：
    * 每条规则**每次分析都新建实例**（Java 复用单例并就地改 message，
      同一次运行里命中两次会叠加替换）。这里避免那种隐式状态；
    * 规则的默认匹配 = 把 patterns 用 java_pattern_to_python 编译后 search 全文，
      等价于 Java 的 RegexChecker（String.join("|") + Pattern.find）；
    * 文案占位符渲染放在引擎最后一步，规则只负责填自己那部分。
"""

import html
import re
from dataclasses import dataclass, field

from .hs_err_parser import parse_hs_err
from .logs import LogType
from .mod_health import scan_instance_health
from .regex_compat import compile_java
from .report_parser import (
    format_summary,
    parse_crash_report,
    parse_hs_err_summary,
    parse_log_exception,
)
from .rules import (
    CATALOG, LINK_LABELS, MESSAGES, NOT_PORTED,
    current_language, message_language_scope, resolve_language,
)
from .rules.extended import EXTENDED_OVERRIDES, EXTENDED_SPECS
from .rules.overrides import OVERRIDES

# 只在 catalog 里标了 LOG、但在真实 crash-reports 里也常出现同类报错的规则：
# 允许它们在 CRASH_REPORT 上同样尝试匹配，避免「只给 crash-reports 目录时跳过 21 条规则」。
_CRASH_REPORT_EXTRA_RULES = frozenset({
    "MixinApply",
    "MissingUnsupportedDependencies",
    "DuplicatedMods",
    "ModuleFind",
    "ModuleResolution",
    "ConnectorIncompatibleFabricMods",
    "KubeJSDataPack",
    "ModernFixWatchDog",
    "WaterMediaVLCMissing",
    "SimpleCloudsShaders",
})

_PLACEHOLDER_RE = re.compile(r"\$[A-Z0-9_.]+\$")
_LANG_RE = re.compile(r"\$LANG\.([A-Za-z0-9_.]+)\$")


def expand_lang(message, language=None):
    """把 $LANG.<key>$ 展开成对应文案；模板可能再引用模板，最多展开 5 层。

    Java 的 LanguageProvider 在取文案时就把 $LANG.x$ 换掉了，所以像
    warnings.out_of_memory_error 里的 $LANG.warnings_common.memory_args$
    必须在规则执行**之前**展开 —— 否则规则给 $CURRENT_MEMORY_ARGS$ 填值时，
    那个占位符还藏在没展开的子模板里。
    """
    with message_language_scope(language):
        for _ in range(5):
            expanded = _LANG_RE.sub(lambda m: MESSAGES.get(m.group(1), ""), message)
            if expanded == message:
                break
            message = expanded
        return message


@dataclass(frozen=True)
class MatchLocation:
    """规则真正使用的样本位置（零基）。不持有 re.Match 或额外的日志副本。"""

    index: int | None = None
    column: int = 0
    pattern: str = ""


class Rule:
    """一条规则的运行时实例（可修改 message，所以每次分析单独 clone）。"""

    def __init__(self, name, java_path, log_types, message, patterns,
                 priority=0, conflicting=(), dont_show_key=None, compiled=None):
        self.name = name
        self.java_path = java_path
        self.log_types = frozenset(log_types)
        self.message = message
        self.patterns = tuple(patterns)
        self.priority = priority
        self.conflicting = frozenset(conflicting)
        self.dont_show_key = dont_show_key
        self.actions = []
        self._compiled = compiled
        self.location = MatchLocation()
        self.matched_log = None

    def compiled_pattern(self):
        if not self.patterns:
            return None
        if self._compiled is None:
            # 逐条用 (?:...) 包裹再以 | 拼接，且若子式以 (?i) 等内联标志开头，
            # 改写成 scoped group (?i:...) 避免 Python 3.11+ 报 global flags not at the start。
            parts = []
            for pat in self.patterns:
                m = re.match(r"^\(\?([aiLmsux]+)\)", pat)
                if m:
                    parts.append("(?%s:%s)" % (m.group(1), pat[m.end():]))
                else:
                    parts.append("(?:%s)" % pat)
            self._compiled = compile_java("|".join(parts))
        return self._compiled

    def mark_line(self, index, *, column=0, pattern=""):
        """组合判断只标出首个有把握的依据，不拿无关 ERROR 行凑数。"""
        if self.location.index is None:
            self.location = MatchLocation(index, column, pattern)

    def mark_match(self, match, *, index=None):
        """记录全文或单行正则的真实起点；传入的 match 只在此处临时使用。"""
        if not match:
            return False
        pos = match.start()
        column = pos
        if index is None:
            text = match.string
            index = text.count("\n", 0, pos)
            column -= text.rfind("\n", 0, pos) + 1
        self.mark_line(index, column=column, pattern=match.re.pattern)
        return True

    def mark_text(self, text, marker, *, last=False):
        pos = text.rfind(marker) if last else text.find(marker)
        if pos < 0:
            return False
        self.mark_line(text.count("\n", 0, pos), column=pos - text.rfind("\n", 0, pos) - 1)
        return True

    def matches(self, log, ctx):
        override = OVERRIDES.get(self.name) or EXTENDED_OVERRIDES.get(self.name)
        if override is not None:
            hit = bool(override(self, log, ctx))
            if hit and log.type == LogType.HS_ERR and self.location.index is None:
                frame = parse_hs_err(log)
                if frame is not None:
                    self.mark_line(frame.frame_index)
            return hit
        pattern = self.compiled_pattern()
        if pattern is None:
            return False
        return self.mark_match(pattern.search(log.reader.get_all_lines_string()))

    def clone(self):
        return Rule(self.name, self.java_path, self.log_types, self.message,
                    self.patterns, self.priority, self.conflicting,
                    self.dont_show_key, compiled=self._compiled)


@dataclass
class Finding:
    """一条命中结论。logs 是同一原因命中的全部日志（Java: getUniqueMessages）。"""

    reason_name: str
    message: str
    priority: int = 0
    logs: list = field(default_factory=list)
    dont_show_key: str = None
    java_path: str = ""
    actions: list = field(default_factory=list)
    locations: list[MatchLocation] = field(default_factory=list)  # 与 logs 顺序对应
    rule_type: str = ""
    other_messages: dict = field(default_factory=dict)  # 同名规则在不同来源可能给出不同的类名和调用点

    @property
    def log(self):
        return self.logs[0] if self.logs else None


def build_rules(language=None, include_extended=True):
    """从 catalog.json（以及内置扩展规则库）构造规则列表；未移植的规则跳过。"""
    with message_language_scope(language):
        return _build_rules(include_extended=include_extended)


def _build_rules(include_extended=True):
    rules = []
    for spec in CATALOG:
        name = spec["name"]
        if name in NOT_PORTED:
            continue
        try:
            log_types = [LogType[t] for t in spec["log_types"]]
        except KeyError:
            continue
        if not log_types:
            continue
        message = expand_lang(MESSAGES.get(spec.get("message_key") or "", ""))
        has_override = name in OVERRIDES
        if not message and not has_override:
            continue
        if not spec["patterns"] and not has_override:
            # 既没有正则也没有自定义逻辑 → 这条规则在本移植里没有判定条件
            continue
        rules.append(Rule(
            name=name,
            java_path=spec.get("java_path", ""),
            log_types=log_types,
            message=message,
            patterns=spec["patterns"],
            priority=spec.get("priority", 0),
            conflicting=spec.get("conflicting", ()),
            dont_show_key=spec.get("dont_show_key"),
        ))
    if include_extended:
        existing_names = {r.name for r in rules}
        for name, log_types, priority, conflicting, _fn in EXTENDED_SPECS:
            if name in existing_names:
                continue
            rules.append(Rule(
                name=name,
                java_path="extended/%s.py" % name,
                log_types=log_types,
                message="",
                patterns=(),
                priority=priority,
                conflicting=conflicting,
                dont_show_key=None,
            ))
    return rules


def skipped_rules():
    """返回 [(规则名, 原因)]，供 UI 提示覆盖度。"""
    return sorted(NOT_PORTED.items())


def render_message(message, log, language=None):
    """填 $LOG_FILENAME$、$LINK.X$，清掉规则没填的占位符。"""
    with message_language_scope(language):
        if log is not None:
            message = message.replace("$LOG_FILENAME$", html.escape(str(log.file_name or ""), quote=False))
        for token, label in LINK_LABELS.items():
            message = message.replace("$%s$" % token, label)
        message = expand_lang(message)
        return _PLACEHOLDER_RE.sub("", message)


def analyse(logs, ctx, rules=None, language=None, include_generic=True, include_static=True):
    """对一批日志跑规则，按优先级倒序返回去重后的结论。

    language: "zh" / "en"；None 时跟随项目配置（utils.i18n.language）。
    include_generic: 为 True 时，为每份真正的崩溃报告（CRASH_REPORT）补充结构化通用摘要，
        为未命中特定规则的 HS_ERR 补充原生崩溃摘要，并在无其他命中且普通日志含异常堆栈时补充日志异常摘要。
    include_static: 为 True 时，额外对实例的 mods/ 与 Java/MC 环境做静态健康扫描（损坏 JAR /
        跨加载器混装 / 重复 mod_id / 互斥模组组合 / Java 版本不匹配）。
    同一次分析里规则消息、$LANG 展开、结论渲染都用同一种语言。
    """
    with message_language_scope(language):
        return _analyse(logs, ctx, rules, include_generic=include_generic, include_static=include_static)


def _analyse(logs, ctx, rules=None, include_generic=True, include_static=True):
    if rules is None:
        rules = build_rules()

    findings = {}
    matched_rules = {}
    for log in logs:
        for rule in rules:
            allowed = (
                log.type in rule.log_types
                or (log.type == LogType.CRASH_REPORT and rule.name in _CRASH_REPORT_EXTRA_RULES)
                or (log.type == LogType.DEBUG_LOG and LogType.LOG in rule.log_types)
                or (log.type in (LogType.LAUNCHER_LOG, LogType.STDERR_STREAM)
                    and rule.name in {"OutOfMemoryError", "UnsupportedClassVersion", "DiskSpaceEnded"})
            )
            if not allowed:
                continue
            instance = rule.clone()
            try:
                hit = instance.matches(log, ctx)
            except Exception:
                # Java 侧 RegexChecker 把异常吞成 false；这里保持同样的"不因规则崩掉整轮分析"
                hit = False
            if not hit:
                continue
            # Mixin 规则可能优先采用同次运行的 stderr 或 crash-report。
            origin = instance.matched_log or log
            message = render_message(instance.message, origin)
            existing = findings.get(instance.name)
            if existing is None:
                findings[instance.name] = Finding(
                    reason_name=instance.name,
                    message=message,
                    priority=instance.priority,
                    logs=[origin],
                    locations=[instance.location],
                    rule_type=("extended" if instance.name in EXTENDED_OVERRIDES else
                               "custom" if instance.name in OVERRIDES else "regex"),
                    dont_show_key=instance.dont_show_key,
                    java_path=instance.java_path,
                    actions=list(instance.actions),
                )
                matched_rules[instance.name] = instance
            elif origin not in existing.logs:
                existing.logs.append(origin)
                existing.locations.append(instance.location)
                if message != existing.message:
                    existing.other_messages[origin.path] = message

    # 静态实例健康检查（损坏 jar / 跨加载器混装 / 重复 mod_id / 互斥模组对 / Java-MC 版本错配）
    if include_static and ctx is not None:
        try:
            lang = current_language()
            for issue in scan_instance_health(ctx, language=lang):
                # 避免和同类日志规则重复刷屏
                if issue.reason_name == "StaticCorruptedModJar" and "CorruptedModJar" in findings:
                    continue
                if issue.reason_name == "StaticDuplicateModIds" and "DuplicatedMods" in findings:
                    continue
                if issue.reason_name == "JavaMcVersionMismatch" and "UnsupportedClassVersion" in findings:
                    continue
                if issue.reason_name not in findings:
                    findings[issue.reason_name] = Finding(
                        reason_name=issue.reason_name,
                        message=issue.message,
                        priority=issue.priority,
                        logs=[],
                        actions=list(issue.actions),
                    )
        except Exception:
            pass

    # 互斥抑制（对应 Java KnownCrashReason.getConflictingReasons）：
    # 若某条命中规则声明与另一条已命中规则冲突（如 Jvm 声明 conflicting=['AlLibAlcCleanup']，
    # MissingUnsupportedDependencies 声明 conflicting=['CurseForgeCorrupted']），移除当前条。
    for name, rule in list(matched_rules.items()):
        if any(other in findings for other in rule.conflicting):
            findings.pop(name, None)

    ordered = sorted(findings.values(),
                     key=lambda f: (-f.priority, f.reason_name.lower()))

    if include_generic:
        specific_log_ids = {id(log) for item in ordered for log in item.logs}
        ordered.extend(_generic_findings(logs, has_specific=bool(specific_log_ids), specific_log_ids=specific_log_ids))

    return ordered


def _generic_findings(logs, has_specific=False, specific_log_ids=()):
    """为 CRASH_REPORT（以及无特定命中且含异常堆栈的 LOG）产出离线结构化崩溃摘要。

    策略：
      * CRASH_REPORT：如果该报告具备结构化线索（Description / 失败模组 / 嫌疑模组 / 堆栈模组 /
        实体或方块详情），始终产出一张摘要卡片（priority = -10）；如果只是单行无结构异常且已被
        特定规则命中过，则不再重复生成；
      * 普通 LOG：仅在既没有特定规则命中、也没有任何 CRASH_REPORT 摘要时，才尝试从末尾捞异常，
        防止把普通正常日志或已有明确规则解释的日志刷出多余卡片。
    """
    lang = current_language()
    out = []
    for log in logs:
        if log.type == LogType.CRASH_REPORT:
            try:
                summary = parse_crash_report(log)
            except Exception:
                continue
            if not summary.is_meaningful:
                continue
            if id(log) in specific_log_ids and not summary.has_rich_structure:
                continue
            title, body = format_summary(summary, language=lang)
            out.append(Finding(
                reason_name=title,
                message=body,
                priority=-10,
                logs=[log],
                locations=[MatchLocation(summary.exception_index)],
            ))
        elif log.type == LogType.HS_ERR and id(log) not in specific_log_ids:
            try:
                hs_pair = parse_hs_err_summary(log, language=lang)
            except Exception:
                hs_pair = None
            if hs_pair:
                title, body = hs_pair
                out.append(Finding(
                    reason_name=title,
                    message=body,
                    priority=-15,
                    logs=[log],
                    locations=[MatchLocation(parse_hs_err(log).frame_index)],
                ))

    if out or has_specific:
        return out

    for log in logs:
        if log.type not in (LogType.LOG, LogType.DEBUG_LOG, LogType.LAUNCHER_LOG, LogType.STDERR_STREAM):
            continue
        try:
            summary = parse_log_exception(log)
        except Exception:
            continue
        if not summary.is_meaningful:
            continue
        title, body = format_summary(summary, language=lang)
        out.append(Finding(
            reason_name=title,
            message=body,
            priority=-20,
            logs=[log],
            locations=[MatchLocation(summary.exception_index)],
        ))
        break  # 同一异常常同时出现在 latest / debug / 启动器中。
    return out
