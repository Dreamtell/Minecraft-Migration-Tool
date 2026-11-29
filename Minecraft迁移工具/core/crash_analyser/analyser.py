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

import re
from dataclasses import dataclass, field

from .logs import LogType
from .regex_compat import compile_java
from .rules import (
    CATALOG, LINK_LABELS, MESSAGES, NOT_PORTED,
    message_language_scope, resolve_language,
)
from .rules.overrides import OVERRIDES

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

    def compiled_pattern(self):
        if not self.patterns:
            return None
        if self._compiled is None:
            self._compiled = compile_java("|".join(self.patterns))
        return self._compiled

    def matches(self, log, ctx):
        override = OVERRIDES.get(self.name)
        if override is not None:
            return bool(override(self, log, ctx))
        pattern = self.compiled_pattern()
        if pattern is None:
            return False
        return pattern.search(log.reader.get_all_lines_string()) is not None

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

    @property
    def log(self):
        return self.logs[0] if self.logs else None


def build_rules(language=None):
    """从 catalog.json 构造规则列表；未移植的规则跳过。"""
    with message_language_scope(language):
        return _build_rules()


def _build_rules():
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
    return rules


def skipped_rules():
    """返回 [(规则名, 原因)]，供 UI 提示覆盖度。"""
    return sorted(NOT_PORTED.items())


def render_message(message, log, language=None):
    """填 $LOG_FILENAME$、$LINK.X$，清掉规则没填的占位符。"""
    with message_language_scope(language):
        if log is not None:
            message = message.replace("$LOG_FILENAME$", log.file_name)
        for token, label in LINK_LABELS.items():
            message = message.replace("$%s$" % token, label)
        message = expand_lang(message)
        return _PLACEHOLDER_RE.sub("", message)


def analyse(logs, ctx, rules=None, language=None):
    """对一批日志跑规则，按优先级倒序返回去重后的结论。

    language: "zh" / "en"；None 时跟随项目配置（utils.i18n.language）。
    同一次分析里规则消息、$LANG 展开、结论渲染都用同一种语言。
    """
    with message_language_scope(language):
        return _analyse(logs, ctx, rules)


def _analyse(logs, ctx, rules=None):
    if rules is None:
        rules = build_rules()

    findings = {}
    for log in logs:
        for rule in rules:
            if log.type not in rule.log_types:
                continue
            instance = rule.clone()
            try:
                hit = instance.matches(log, ctx)
            except Exception:
                # Java 侧 RegexChecker 把异常吞成 false；这里保持同样的"不因规则崩掉整轮分析"
                hit = False
            if not hit:
                continue
            message = render_message(instance.message, log)
            existing = findings.get(instance.name)
            if existing is None:
                findings[instance.name] = Finding(
                    reason_name=instance.name,
                    message=message,
                    priority=instance.priority,
                    logs=[log],
                    dont_show_key=instance.dont_show_key,
                    java_path=instance.java_path,
                    actions=list(instance.actions),
                )
            else:
                existing.logs.append(log)

    return sorted(findings.values(),
                  key=lambda f: (-f.priority, f.reason_name.lower()))
