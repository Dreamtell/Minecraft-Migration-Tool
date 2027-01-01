# core/crash_analyser/rules/mixin_apply.py
"""MixinApply 规则：对应 Crash Assistant 的 advanced/MixinApply.java。

这是最容易命中的一条规则（Mixin 注入失败），逻辑分五种结局：

    1. ClassMetadataNotFoundException —— 缺类（消息里点名类名，UI 提供"找依赖"按钮）
    2. MixinInitialisationError + 兼容级别不足 —— 需要更高 Java 版本
    3. MixinInitialisationError + 配置读不出来 —— mixin 配置缺失/损坏
    4. 两个 mixin 配置冲突 —— 指出对方 mod
    5. 其他 mixin 注入错误 —— 通用提示

上游在这条规则里还做了两件和 UI/整合包状态强相关的事，这里**不做**：
    * ModpackStatusChecker 判断"是不是整合包原有 mod"从而静默；没有崩溃前后快照，
      这里一律照报（宁可多报一条可解释的结论）。
    * autoFixButtons 的 Swing 回调；这里改成 rule.actions 描述，由 UI 绑定行为。
"""

import html
import re

from .. import module_finder
from ..logs import LogType
from ..rules import MESSAGES

# Java: \b(?![\w.\-]*refmap)[\w.\-]+\.json\b
_JSON_CONFIG_PATTERN = re.compile(r"\b(?![\w.\-]*refmap)[\w.\-]+\.json\b", re.ASCII)

_CONFLICT_MARKERS = (" merged by ", " was not located in the target class ", " previously written by ")


class MixinParsingResult:
    def __init__(self, mixin_config, conflicting_jar_name=None, *, index=None):
        self.index = index
        self.mixin_config = mixin_config
        self.conflicting_jar_name = conflicting_jar_name
        self.required_java_version = None
        self.missing_or_corrupted_mixin_config = False
        self.missing_class = None

    @property
    def is_missing_class(self):
        return self.missing_class is not None


def get_config_to_jar_mapping(mods):
    """mixin 配置文件名 → jar 名；递归 jar-in-jar（Java 同款）。"""
    result = {}
    stack = [(mod, mod.jar_name) for mod in mods]
    while stack:
        mod, jar_path = stack.pop()
        for config in mod.mixin_configs:
            result.setdefault(config, jar_path)
        for nested in mod.jar_jar_mods:
            full = "%s!%s%s" % (jar_path, nested.path_from_jar_jar or "", nested.jar_name)
            stack.append((nested, full))
    return result


def extract_from_line_mixin_configs(line, config_to_jar_map):
    configs = {match.group() for match in _JSON_CONFIG_PATTERN.finditer(line)}
    return {config for config in configs if config in config_to_jar_map}


def is_internal_class(class_name):
    return module_finder.normalize_module_name(class_name).startswith("net/minecraft/")


def get_major_java_version(ctx):
    spec = ctx.java_version or ""
    if not spec:
        return ""
    parts = spec.split(".")
    try:
        return str(int(parts[1])) if parts[0] == "1" and len(parts) > 1 else str(int(parts[0]))
    except ValueError:
        return ""


def parse_latest_mixin_error(log, config_to_jar_map, ctx):
    lines = (log.reader.get_all_lines_list() if log.type == LogType.CRASH_REPORT
             else log.reader.get_last_n_lines(1000))
    offset = log.reader.line_count - len(lines)
    for i in range(len(lines) - 1, -1, -1):
        line = lines[i]
        if "org.spongepowered.asm." not in line:
            continue

        # ---- 分支 2/3：MixinInitialisationError ----
        if ("Caused by:" not in line
                and "org.spongepowered.asm.launch.MixinInitialisationError: "
                     "Error initialising mixin config " in line):
            config = line.split("Error initialising mixin config ")[1].strip()
            for next_line in lines[i + 1:]:
                if "Caused by: " not in next_line and "at " not in next_line:
                    break
                if "Caused by: " not in next_line:
                    continue
                required_java = ("java.lang.IllegalArgumentException: The requested compatibility level " in next_line
                                 and " could not be set. Level is not supported by the active JRE or ASM version " in next_line)
                corrupted = ("java.lang.IllegalArgumentException: The specified resource '" in next_line
                             and "' was invalid or could not be read" in next_line)
                if not required_java and not corrupted:
                    break
                result = MixinParsingResult(config, index=offset + i)
                if required_java:
                    result.required_java_version = next_line.split(
                        "Caused by: java.lang.IllegalArgumentException: The requested compatibility level ")[1].split(" ")[0]
                else:
                    result.missing_or_corrupted_mixin_config = True
                return result
            continue

        # ---- 分支 1/4/5：真正的 mixin 异常 ----
        if "org.spongepowered.asm.mixin." not in line:
            continue
        if ("Caused by: org.spongepowered.asm.mixin." not in line
                and "Exception message: org.spongepowered.asm.mixin." not in line
                and " from mod " not in line):
            continue

        if "org.spongepowered.asm.mixin.throwables.ClassMetadataNotFoundException: " in line:
            missing = line.split("org.spongepowered.asm.mixin.throwables.ClassMetadataNotFoundException: ")[1].strip()
            result = MixinParsingResult(None, index=offset + i)
            result.missing_class = missing
            return result

        configs = extract_from_line_mixin_configs(line, config_to_jar_map)
        if len(configs) != 1:
            continue
        for marker in _CONFLICT_MARKERS:
            if marker in line:
                package_name = line.split(marker)[1].split(" ")[0]
                if is_internal_class(package_name):
                    continue
                jars = module_finder.find_jars_in_folder(
                    [package_name], ctx.mods, ctx.mods_folder, module_finder.CLASS_OR_PACKAGE)
                if not jars:
                    continue
                return MixinParsingResult(next(iter(configs)), jars[0], index=offset + i)
        return MixinParsingResult(next(iter(configs)), index=offset + i)
    return None


def find_conflicting_mixin(mixin_config, log, config_to_jar_map):
    for line in reversed(log.reader.get_last_n_lines(1000)):
        if mixin_config not in line:
            continue
        configs = extract_from_line_mixin_configs(line, config_to_jar_map)
        if len(configs) != 2:
            continue
        if " conflict. Skipping " in line:
            configs.discard(mixin_config)
            return next(iter(configs))
    return None


def _esc(text):
    return html.escape(str(text or ""), quote=False)


def _append(rule, key):
    rule.message += MESSAGES.get(key, "")


def match(rule, log, ctx):
    config_to_jar_map = get_config_to_jar_mapping(ctx.mods)

    # Java 的扫描顺序：stderr → crash report → 当前 latest.log
    candidates = [item for item in ctx.logs if item.type == LogType.STDERR_STREAM]
    candidates += [item for item in ctx.logs if item.type == LogType.CRASH_REPORT]
    candidates.append(log)

    for candidate in candidates:
        result = parse_latest_mixin_error(candidate, config_to_jar_map, ctx)
        if result is None:
            continue

        rule.matched_log = candidate
        rule.mark_line(result.index)
        if result.is_missing_class:
            _append(rule, "warnings.mixin_apply_missing_class")
            rule.message = rule.message.replace(
                "$MISSING_CLASS$", "<strong style='color: red;'>%s</strong>" % _esc(result.missing_class))
            rule.actions.append({"kind": "find_missing_class", "missing_class": result.missing_class})
            rule.message = rule.message.replace("$LOG_FILENAME$", _esc(candidate.name))
            return True

        mixin_config = result.mixin_config
        jar_name = config_to_jar_map.get(mixin_config)
        jar_unknown = jar_name is None
        if jar_unknown:
            jar_name = "Unknown"

        conflicting_jar_name = None
        conflicting_mixin = None

        if result.required_java_version is not None:
            _append(rule, "warnings.mixin_apply_java_version")
            rule.message = rule.message.replace(
                "$REQUIRED_JAVA_VERSION$", "<strong style='color: red;'>%s</strong>" % _esc(result.required_java_version))
            rule.message = rule.message.replace(
                "$CURRENT_JAVA_VERSION$", "<strong style='color: red;'>JAVA_%s</strong>" % _esc(get_major_java_version(ctx)))
        elif result.missing_or_corrupted_mixin_config:
            _append(rule, "warnings.mixin_config_missing_or_corrupted")
            if jar_unknown:
                rule.actions.append({"kind": "search_mods", "query": mixin_config})
        else:
            if result.conflicting_jar_name is not None:
                conflicting_jar_name = result.conflicting_jar_name
                _append(rule, "warnings.mixin_apply_conflicting_with_jar")
            else:
                conflicting_mixin = find_conflicting_mixin(mixin_config, log, config_to_jar_map)
                if conflicting_mixin is not None:
                    conflicting_jar_name = config_to_jar_map.get(conflicting_mixin)
                    _append(rule, "warnings.mixin_apply_conflicting")
                else:
                    _append(rule, "warnings.mixin_apply")
            _append(rule, "warnings.mixin_apply_common_end")

        rule.message = rule.message.replace("$MOD$", "<strong style='color: red;'>%s</strong>" % _esc(jar_name))
        rule.message = rule.message.replace("$CONFIG$", "<strong>%s</strong>" % _esc(mixin_config))
        if conflicting_mixin is not None:
            rule.message = rule.message.replace("$CONFIG_2$", "<strong>%s</strong>" % _esc(conflicting_mixin))
        if conflicting_jar_name is not None:
            rule.message = rule.message.replace(
                "$MOD_2$", "<strong style='color: red;'>%s</strong>" % _esc(conflicting_jar_name))
        rule.message = rule.message.replace("$LOG_FILENAME$", _esc(candidate.name))
        return True
    return False
