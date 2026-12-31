# core/crash_analyser/rules/overrides.py
"""每条规则的自定义匹配逻辑（对应 Java 规则里的 @Override matches）。

约定：
    * 函数签名 ``(rule, log, ctx) -> bool``；
    * 命中时要填的占位符直接改 ``rule.message``，引擎最后统一渲染；
    * 依赖 mod 列表的分支：ctx.mods 为空时一律返回 False（宁可不报，也不瞎报）；
    * 依赖 GUI 的东西（按钮、当前渲染器）在这里降级：按钮留给 UI 层，
      渲染器拿不到就填 "UNDEFINED"，与 Java 的兜底一致。

未出现在这里的规则 = 纯正则规则，由引擎用 catalog.json 里的 patterns 直接匹配。
"""

import html
import re

from . import MESSAGES, current_language
from .extended import EXTENDED_OVERRIDES, non_heap_oom
from .mixin_apply import match as mixin_apply
from .. import module_finder
from ..hs_err_parser import (
    hs_err_contains_all_of_frames,
    hs_err_contains_one_of_frames,
    parse_hs_err,
)
from ..logs import LogType
from ..regex_compat import compile_java
from ..versions import is_greater, is_lower, is_greater_than_or_equal

# WasClosedByWindows.java 里的常量：Windows 事件日志"程序已停止与 Windows 交互"各语言文案。
# 原文用 removeSpacesAndEndLines() 把空格和换行去掉后再匹配，这里保持同样的预处理。
WINDOWS_CLOSED_PATTERNS = [
    r"The program java\w*(?:\.\w+)? version \S+ stopped interacting with Windowsand was closed\.",
    r"Программа java\w*(?:\.\w+)? версии \S+ перестала взаимодействовать с Windows и была закрыта\.",
    r"Le programme java\w*(?:\.\w+)? version \S+ a cessé d'interagir avec Windows eta été fermé\.",
    r"Das Programm java\w*(?:\.\w+)? Version \S+ hat die Interaktion mit Windows beendet und wurde geschlossen\.",
    r"Das Programm java\w*(?:\.\w+)? Version \S+ hat aufgehört mit Windows zu interagieren und wurde geschlossen\.",
    r"El programa java\w*(?:\.\w+)? versión \S+ dejó de interactuar con Windowsy se cerró\.",
    r"Programmet java\w*(?:\.\w+)?, version \S+ avslutades eftersom det slutade samverka med Windows\.",
    r"Programmet java\w*(?:\.\w+)? version \S+ slutade interagera med Windows och stängdes\.",
    r"Programma java\w*(?:\.\w+)? versie \S+ communiceert niet meer met Windows en is gesloten\.",
    r"프로그램 java\w*(?:\.\w+)? 버전 \S+이\(가\) Windows와의 상호 작용을 중지하고 닫혔습니다\.",
    r"Verze \S+ programu java\w*(?:\.\w+)? ukončila interakci se systémem Windows a byla ukončena\.",
    r"O programa java\w*(?:\.\w+)? versão \S+ interagiu com o Windows e foi fechado\.",
    r"O programa java\w*(?:\.\w+)? versão \S+ parou de interagir com o Windows e foi fechado\.",
    r"Il programma java\w*(?:\.\w+)? versione \S+ interrotto l'interazione con Windows ed è stato chiuso\.",
    r"Program java\w*(?:\.\w+)? w wersji \S+ przestał współpracować z systemem Windows i został zamknięty\.",
    r"Program java\w*(?:\.\w+)? w wersji \S+ przestał korzystać z systemu Windows i został zamknięty\.",
]


# --------------------------------------------------------------------------- 工具

def _text(log):
    return log.reader.get_all_lines_string()


def _lines(log):
    return log.reader.get_all_lines_list()


def _fill(rule, token, value):
    rule.message = rule.message.replace(token, value)


def _esc(text):
    """转义日志原文里的 HTML 特殊字符（< > &），避免 Java 泛型/<init> 等破坏 QLabel RichText。"""
    return html.escape(str(text or ""), quote=False)


def _super(rule, log):
    pattern = rule.compiled_pattern()
    return bool(pattern and rule.mark_match(pattern.search(_text(log))))


def _suppressed(ctx):
    """Java: if (CrashAssistantApp.gameLaunchedSuccessfully) return false;"""
    return ctx.launched_successfully is True


def _ends(rule, log, token, pattern):
    match = pattern.search(_text(log))
    if not rule.mark_match(match):
        return False
    _fill(rule, token, _esc(match.group(1)))
    return True


# --------------------------------------------------------------------------- log/

def disk_space_ended(rule, log, ctx):
    return _super(rule, log) or rule.mark_match(re.search(
        r"java\.(?:io\.IOException|nio\.file\.FileSystemException): [^\r\n]{0,512}"
        r"(?:No space left on device|磁盘空间不足|磁盘已满|There is not enough space on the disk)",
        _text(log), re.I))


def out_of_memory(rule, log, ctx):
    if not _super(rule, log) or non_heap_oom(_text(log)):
        return False
    memory = " ".join(ctx.jvm_args) if ctx.jvm_args else "UNDEFINED"
    _fill(rule, "$CURRENT_MEMORY_ARGS$", "<strong>%s</strong>" % _esc(memory))
    return True


def duplicated_mods(rule, log, ctx):
    if _suppressed(ctx) or not ctx.is_forge_based:
        return False
    lines = _lines(log)
    mods_line = None
    for i, line in enumerate(lines):
        if "Found duplicate mods:" in line and mods_line is None and i + 1 < len(lines):
            mods_line = lines[i + 1]
        if mods_line is not None and ("EarlyLoadingException: Duplicate mods found" in line
                                      or "ModLoadingException" in line):
            rule.mark_line(i)
            _fill(rule, "$LINE_FROM_LOG$", _esc(mods_line))
            return True
    return False


def legacy_too_many_ids(rule, log, ctx):
    if ctx.loader != "Forge":
        return False
    if ctx.minecraft_version is None or is_greater(ctx.minecraft_version, "1.12.2"):
        return False
    # 上游这里放的是带 href 的 <a>；core 层不拼 HTML 链接，只给名字
    _fill(rule, "$MOD_LINK$",
          "Roughly Enough IDs" if ctx.minecraft_version == "1.12.2" else "NotEnoughIDs")
    return _super(rule, log)


def unsupported_class_version(rule, log, ctx):
    if not rule.patterns:
        return False
    # 不同启动器会把全限定类名渲染成点号或斜杠，JAR 内部还可带 $。
    pattern = rule.patterns[0].replace(r"[\w/]+", r"[\w/.$]+")
    match = compile_java(pattern).search(_text(log))
    if not rule.mark_match(match):
        return False
    module_name, compiled, runtime = match[1].replace(".", "/"), match[2], match[3]
    # 游戏主类也可能由更高版本的 Java 编译；这时无需在 mods/ 中寻找原版类。
    if module_name.startswith("net/minecraft/"):
        template = (
            "游戏主类 <code>%s</code> 需要 Java <strong>%d</strong>，启动器实际使用 Java <strong>%d</strong>。"
            "请切换这个实例的 Java 运行时，无需移除模组。"
            if current_language() == "zh" else
            "Game class <code>%s</code> requires Java <strong>%d</strong>. "
            "The launcher uses Java <strong>%d</strong>. Switch this instance's Java runtime, not its mods."
        )
        rule.message = template % (_esc(module_name), int(compiled) - 44, int(runtime) - 44)
        return True
    jars = module_finder.find_jars_in_folder(
        [module_name], ctx.mods, ctx.mods_folder, module_finder.CLASS_OR_PACKAGE)
    jars_html = ("<strong style='color: red;'>%s</strong>" % "\n".join(_esc(j) for j in jars)) if jars else ""
    _fill(rule, "$CLASS_NAME$", _esc(module_name))
    _fill(rule, "$JARS$", jars_html)
    _fill(rule, "$COMPILED_VERSION$", str(int(compiled) - 44))
    _fill(rule, "$RUNTIME_VERSION$", str(int(runtime) - 44))
    return True


def used_by_another_process(rule, log, ctx):
    if not rule.patterns:
        return False
    return _ends(rule, log, "$CONFIG_FILE$", compile_java(rule.patterns[0]))


def resource_location_exception(rule, log, ctx):
    lines = _lines(log)
    prev_bad = False
    for i, line in enumerate(lines):
        marker = "net.minecraft.ResourceLocationException: Non [a-z0-9/._-] character in path of location: "
        if ("Caused by: " + marker) in line or (prev_bad and marker in line):
            rule.mark_line(i)
            if not prev_bad:
                error_line = line.split("ResourceLocationException: ")[1]
            else:
                error_line = lines[i - 1] + "\n" + line
            _fill(rule, "$LINE_FROM_LOG$", _esc(error_line))
            return True
        prev_bad = ("Failure message: " in line or "encountered an error while dispatching" in line
                    or "Failed to create mod instance" in line)
    return False


def server_config_corrupted(rule, log, ctx):
    lines = _lines(log)
    for i, line in enumerate(lines):
        if ("ConfigLoadingException: Failed loading config file " in line
                and ".toml of type SERVER for modid " in line):
            mod_id = line.split(".toml of type SERVER for modid ")[1]
            config = line.split(": Failed loading config file ")[1].split(
                " of type SERVER for modid ")[0]
            for later in lines[i + 1:]:
                if "Caused by: com.electronwill.nightconfig.core.io.ParsingException: " in later:
                    rule.mark_line(i)
                    _fill(rule, "$MOD_ID$", _esc(mod_id))
                    _fill(rule, "$CONFIG_FILE$", _esc(config))
                    return True
            return False
    return False


def _is_message_line(line):
    """MissingUnsupportedDependencies.isMessageLine"""
    if not line:
        return False
    if line.strip() in ("More details:",
                        "A potential solution has been determined, this may resolve your problem:"):
        return True
    if line[0] not in (" ", "\t"):
        return False
    return "Issues may arise. Continue at your own risk." not in line


def _mod_ids_from_line(line):
    """MissingUnsupportedDependencies.getModIdsFromLine"""
    ids = []
    parts = line.split("'")
    for i, current in enumerate(parts):
        if current.endswith(("Mod ID: ", "Requested by: ", "Mod ", "discourages ")) and i + 1 < len(parts):
            ids.append(parts[i + 1])
    return ids


def missing_unsupported_dependencies(rule, log, ctx):
    if _suppressed(ctx) or not ctx.is_forge_based:
        return False
    lines = _lines(log)
    problem_lines = []
    mod_ids = set()
    for i, line in enumerate(lines):
        if not any(marker in line for marker in (
                "Missing or unsupported mandatory dependencies:",
                "Conflicts between mods:",
                "Unsupported installed optional dependencies:",
                "Error during pre-loading phase: Some of your mods are incompatible with the game or each other!",
                "Incompatibilities between mods:")):
            continue
        if "]: " not in line or i + 1 >= len(lines) or not _is_message_line(lines[i + 1]):
            continue
        rule.mark_line(i)
        problem_lines.append(_esc(line.split("]: ")[1]))
        for later in lines[i + 1:]:
            if not _is_message_line(later):
                break
            problem_lines.append(re.sub(r"^[ \t]+", "&nbsp;&nbsp;&nbsp;&nbsp;", _esc(later)))
            mod_ids.update(_mod_ids_from_line(later))
    if not problem_lines:
        return False
    _fill(rule, "$LINE_FROM_LOG$", "\n".join(problem_lines))
    pairs = ["%s -> %s" % (_esc(mod.mod_id), _esc(mod.jar_name)) for mod in ctx.mods if mod.mod_id in mod_ids]
    _fill(rule, "$MOD_IDS_TO_JAR_NAMES$", "\n".join(pairs))
    return True


def groovy_mod_loader_ipv6(rule, log, ctx):
    prefixes = (
        "at org.groovymc.gml.mappings.MappingsProvider.downloadFile(MappingsProvider.groovy:",
        "at org.groovymc.gml.mappings.MappingsProvider.loadLayeredMappings(MappingsProvider.groovy:",
        "at com.matyrobbrt.gml.mappings.MappingMetaClassCreationHandle.applyCreationHandle("
        "MappingMetaClassCreationHandle.groovy:",
    )
    for i, line in enumerate(_lines(log)):
        line = line.strip()
        if not line.startswith("at ") or ".gml.mappings.Mapping" not in line:
            continue
        if line.startswith(prefixes):
            rule.mark_line(i)
            return True
    return False


def modernfix_watchdog(rule, log, ctx):
    if ctx.launched_successfully is not True or not ctx.has_mod("modernfix"):
        return False
    for i, line in enumerate(_lines(log)):
        if "IntegratedWatchdog" in line and "A single server tick has taken" in line:
            rule.mark_line(i)
            if "[ModernFix integrated server watchdog/ERROR] " in line:
                line = line.split("[org.embeddedt.modernfix.world.IntegratedWatchdog/]: ")[-1]
            _fill(rule, "$LINE_FROM_LOG$", _esc(line))
            return True
    return False


def ferrite_core_neighbor_table(rule, log, ctx):
    if _suppressed(ctx):
        return False
    marker = ("Caused by: java.lang.UnsupportedOperationException: A mod tried to access the "
              "state neighbor table directly.")
    lines = log.reader.get_last_n_lines(300)
    for i, line in enumerate(lines, log.reader.line_count - len(lines)):
        if marker in line and "FerriteCore" in line:
            rule.mark_line(i)
            error_line = line.split("Caused by: java.lang.UnsupportedOperationException: ")[1]
            error_line = error_line.replace(". As a temporary", ".\nAs a temporary")
            _fill(rule, "$ERROR_LINE$", _esc(error_line))
            return True
    return False


def kubejs_datapack(rule, log, ctx):
    if not ctx.has_mod("kubejs"):
        return False
    for i, line in enumerate(_lines(log)):
        if ("IllegalStateException: Failed to parse " in line
                and " from pack KubeJS Resource Pack [data]" in line):
            rule.mark_line(i)
            _fill(rule, "$LINE_FROM_LOG$", _esc(line[line.index(": ") + 2:]))
            return True
    return False


def language_provider_mismatch(rule, log, ctx):
    if _suppressed(ctx) or not ctx.is_forge_based:
        return False
    lines = _lines(log)
    for i, line in enumerate(lines):
        if "Mod File " in line and " needs language provider" in line:
            rule.mark_line(i)
            error_line = line
            if i + 1 < len(lines) and "We have found" in lines[i + 1]:
                error_line += "\n" + lines[i + 1]
            _fill(rule, "$LINE_FROM_LOG$", _esc(error_line))
            return True
    return False


def corrupted_mod_jar(rule, log, ctx):
    if _suppressed(ctx) or not ctx.is_forge_based:
        return False
    lines = _lines(log)
    markers = ("UnionFileSystem$UncheckedIOException", "Error during early discovery",
               "Failed to create secure jar for")
    for i, line in enumerate(lines):
        if "zip" not in line:
            continue
        if "zip END header not found" not in line and "zip file is empty" not in line:
            continue
        window = lines[max(0, i - 1):min(len(lines), i + 2)]
        found = any(marker in candidate for candidate in window for marker in markers)
        found = found or any("File " in c and " is not a jar file" in c for c in window)
        if found:
            rule.mark_line(i)
            if ctx.is_curseforge:
                rule.message = MESSAGES.get("warnings.curseforge_corrupted", rule.message)
            return True
    return False


def mcda_mcdw_vs_clumps(rule, log, ctx):
    if _suppressed(ctx) or ctx.loader != "Forge":
        return False
    text = _text(log)
    return ("Could not execute entrypoint stage 'main' due to errors, provided by 'mcd" in text
            and rule.mark_text(text, "Caused by: java.lang.ClassNotFoundException: com.blamejared.clumps.api."))


def simple_clouds_shaders(rule, log, ctx):
    if not ctx.is_forge_based or not ctx.has_mod("simpleclouds"):
        return False
    return rule.mark_text(_text(log), "Simple Clouds does not currently support shaders with Distant Horizons.")


def watermedia_vlc_missing(rule, log, ctx):
    if not ctx.has_mod("watermedia"):
        return False
    return rule.mark_text(_text(log),
                          "doesn't contains VLC binaries for your OS and ARCH, you had to download it manually "
                          "from 'https://www.videolan.org/vlc/'")


def ctov_without_lithostitched(rule, log, ctx):
    if _suppressed(ctx):
        return False
    return ctx.has_mod("ctov") and not ctx.has_mod("lithostitched")


def irlanda_core_backdoor(rule, log, ctx):
    return ctx.is_forge_based and ctx.has_mod("irlandacore")


def optifine(rule, log, ctx):
    if (ctx.loader == "Forge" and ctx.minecraft_version
            and is_greater_than_or_equal(ctx.minecraft_version, "1.20.2")):
        return False
    return ctx.has_mod("optifine")


def rubidium(rule, log, ctx):
    return ctx.is_forge_based and ctx.has_mod("rubidium")


def missing_embeddium_for_oculus(rule, log, ctx):
    if ctx.loader != "Forge" or not ctx.has_mod("oculus"):
        return False
    if any(ctx.has_mod(mod_id) for mod_id in ("embeddium", "xenon", "rubidium")):
        return False
    return _super(rule, log)


def missing_indium(rule, log, ctx):
    if not ctx.is_fabric_based or ctx.has_mod("indium"):
        return False
    sodium = [mod for mod in ctx.mods_with_id("sodium") if mod.version]
    if not sodium:
        return False
    max_version = sodium[0].version
    for mod in sodium:
        if is_greater_than_or_equal(mod.version, max_version):
            max_version = mod.version
    if is_greater_than_or_equal(max_version, "0.6.0"):
        return False
    return _super(rule, log)


def geckolib_oculus_compat(rule, log, ctx):
    if ctx.minecraft_version is None or is_lower(ctx.minecraft_version, "1.20.1"):
        return False
    detected = ctx.mods_with_id("geckoanimfix")
    if not detected:
        return False
    _fill(rule, "$JAR_NAME$", "<strong style='color: red;'>%s</strong>" % _esc(detected[0].jar_name))
    return True


def version_1_21(rule, log, ctx):
    return ctx.minecraft_version == "1.21"


def neo_forge_version_1_20_1(rule, log, ctx):
    if ctx.minecraft_version != "1.20.1" or not ctx.is_forge_based:
        return False
    version = ctx.loader_version
    if not version:
        return False
    if version.endswith(".jar"):
        version = version[:-4]
    if version.startswith("fmlloader-1.20.1-"):
        version = version[len("fmlloader-1.20.1-"):]
    if version.startswith("loader-"):
        version = version[len("loader-"):]
    if not re.fullmatch(r"47\.\d+(?:\.\d+){0,2}", version):
        return False
    return is_lower(version, "47.3.0")


def medieval_origins_vs_forge_origins(rule, log, ctx):
    if _suppressed(ctx) or ctx.loader != "Forge":
        return False
    return _super(rule, log)


def curseforge_corrupted(rule, log, ctx):
    return ctx.is_curseforge and _super(rule, log)


# --------------------------------------------------------------------------- hs_err/

def insufficient_memory(rule, log, ctx):
    if not hs_err_contains_one_of_frames(
            log, "# There is insufficient memory for the Java Runtime Environment to continue."):
        return False
    additional = ""
    parsed = parse_hs_err(log)
    if parsed is not None and parsed.is_page_file_disabled:
        additional = MESSAGES.get("warnings.insufficient_memory.page_file_disabled", "")
    if additional:
        additional = "<span style=\"color:green\">%s</span>\n" % additional
    _fill(rule, "$FIRST_PRIORITY_WARNINGS$", additional)
    _fill(rule, "$END_RECOMMENDATIONS$", _end_recommendations(ctx))
    return True


def _end_recommendations(ctx):
    version = ctx.minecraft_version
    if version == "1.12.2":
        return MESSAGES.get("warnings.insufficient_memory_indv_1_12_2", "")
    if version and is_greater(version, "1.12.2"):
        return MESSAGES.get("warnings.insufficient_memory_indv", "")
    return MESSAGES.get("warnings.insufficient_memory_modpacks", "")


def jvm(rule, log, ctx):
    if not ctx.is_windows or not hs_err_contains_one_of_frames(log, "jvm.dll"):
        return False
    additional = ""
    if ctx.java_version and "17.0.7" <= ctx.java_version <= "17.0.9":
        additional = MESSAGES.get("warnings.jvm.17_0_8", "")
    if additional:
        additional = "<span style=\"color:green\">%s</span>\n" % additional
    _fill(rule, "$FIRST_PRIORITY_WARNINGS$", additional)
    return True


def java_too_high(rule, log, ctx):
    if ctx.is_windows:
        return False
    if not ctx.java_version or is_lower(ctx.java_version, "22.0.0"):
        return False
    if not hs_err_contains_all_of_frames(log, "spark-", "libasyncProfiler.so.tmp"):
        return False
    _fill(rule, "$JAVA_VERSION$", _esc(ctx.java_version))
    return True


def gpu_driver_issue(rule, log, ctx):
    if not ctx.is_windows:
        return False
    if not hs_err_contains_one_of_frames(log, "glfw.dll"):
        return False
    _fill(rule, "$PROBLEMATIC_FRAME$", "glfw.dll")
    _fill(rule, "$CURRENT_GPU$", _esc(ctx.renderer or "UNDEFINED"))
    return True


def modern_intel_driver_issue(rule, log, ctx):
    if not ctx.is_windows:
        return False
    for frame in ("igxelpicd64.dll", "igxe2hpgicd64.dll"):
        if hs_err_contains_one_of_frames(log, frame):
            _fill(rule, "$PROBLEMATIC_FRAME$", frame)
            return True
    return False


def ngl_multi_draw(rule, log, ctx):
    if not ctx.is_windows or not hs_err_contains_one_of_frames(log, "# C  0x0000"):
        return False
    return _super(rule, log)


def _windows_frame(*frames):
    def matcher(rule, log, ctx):
        return ctx.is_windows and hs_err_contains_one_of_frames(log, *frames)
    return matcher


def _linux_frame(*frames):
    def matcher(rule, log, ctx):
        return ctx.is_linux and hs_err_contains_one_of_frames(log, *frames)
    return matcher


def _macos_frame(*frames):
    def matcher(rule, log, ctx):
        return ctx.is_macos and hs_err_contains_one_of_frames(log, *frames)
    return matcher


def macos_shader_driver(rule, log, ctx):
    if not ctx.is_macos:
        return False
    return hs_err_contains_all_of_frames(log, "libGLProgrammability.dylib", "glpLLVMGetFunctionGlobalVariableUse")


# --------------------------------------------------------------------------- win_event/

# --------------------------------------------------------------------------- advanced/

# Connector 在 Forge 上跑 Fabric mod，这三个有原生替代品。
# 上游只把它们判为 FORGE（不含 NeoForge）适用。
_CONNECTOR_INCOMPATIBLE = (
    ("sodium", "Embeddium"),
    ("iris", "Oculus"),
    ("lithium", "Radium"),
)


def _has_connector(ctx, log):
    """Sinytra Connector 是否在场。

    上游只看 jar-in-jar 里的 connectormod/connector；这里多给两条兜底：
    顶层 mod id，以及 jar 文件名里的 connector（用户手动解包/重打包时常见）。
    """
    for mod in ctx.mods:
        if mod.mod_id in ("connectormod", "connector"):
            return True
        if any(nested.mod_id in ("connectormod", "connector") for nested in mod.jar_jar_mods):
            return True
        if "connector" in (mod.jar_name or "").lower():
            return True
    try:
        text = _text(log)
    except OSError:
        return False
    return "connectormod" in text or "Sinytra Connector" in text


def connector_incompatible_fabric_mods(rule, log, ctx):
    if ctx.loader != "Forge" or not _has_connector(ctx, log):
        return False

    triggered = False
    for mod_id, analogue in _CONNECTOR_INCOMPATIBLE:
        found = next((mod for mod in ctx.mods if mod.mod_id == mod_id), None)
        if found is None:
            continue
        if not triggered:
            rule.message += "\n\n"
        triggered = True
        if analogue:
            line = MESSAGES.get("warnings.connector_incompatible_fabric_mods_with_alternative", "")
            # core 不拼外链；替代品名字加粗，URL 留给 UI/后续 LinksProvider
            line = line.replace("$ALTERNATIVE$", "<strong>%s</strong>" % analogue)
        else:
            line = MESSAGES.get("warnings.connector_incompatible_fabric_mods_no_alternative", "")
        line = line.replace("$MOD_ID$", "<strong style='color: red;'>%s</strong> (%s)"
                            % (_esc(found.mod_id), _esc(found.jar_name)))
        rule.message += line + "\n"

    if triggered:
        rule.message += "\n" + MESSAGES.get("warnings.connector_incompatible_fabric_mods_end", "")
    return triggered


def module_find(rule, log, ctx):
    if _suppressed(ctx):
        return False
    for offset, line in enumerate(reversed(log.reader.get_last_n_lines(1000)), 1):
        if ("java.lang.module.FindException: Module " in line
                and " not found, required by " in line):
            rule.mark_line(log.reader.line_count - offset)
            error_line = line.split("java.lang.module.FindException: ")[1].strip()
            module = line.split("java.lang.module.FindException: Module ")[1].split(
                " not found, required by ")[0].strip()
            jars = module_finder.find_jars_in_folder(
                [module], ctx.mods, ctx.mods_folder, module_finder.PACKAGE)
            _fill(rule, "$LINE_FROM_LOG$", _esc(error_line))
            _fill(rule, "$JARS$", "<strong style='color: red;'>%s</strong>" % "\n".join(_esc(j) for j in jars))
            return True
    return False


def module_resolution(rule, log, ctx):
    if _suppressed(ctx):
        return False
    for offset, line in enumerate(reversed(log.reader.get_last_n_lines(1000)), 1):
        if "java.lang.module.ResolutionException" not in line:
            continue
        if " exports package " not in line and " export package " not in line:
            continue
        rule.mark_line(log.reader.line_count - offset)
        error_line = line.split("java.lang.module.ResolutionException: ")[1]
        marker = " exports package " if " exports package " in line else " export package "
        package = line.split(marker)[1].split(" ")[0]
        jars = module_finder.find_jars_in_folder(
            [package], ctx.mods, ctx.mods_folder, module_finder.PACKAGE)
        additional = ""
        if ctx.loader == "Forge" and (
                "and mixinextras.neoforge export package" in line
                or "Modules mixinextras.neoforge and" in line
                or "Module mixinextras.neoforge contains package" in line):
            additional = ('<strong style="color:green">%s</strong>\n\n'
                          % MESSAGES.get("warnings.module_resolution_mixin_extras_neo", ""))
        _fill(rule, "$LINE_FROM_LOG$", _esc(error_line))
        _fill(rule, "$JARS$", "<strong style='color: red;'>%s</strong>" % "\n".join(_esc(j) for j in jars))
        _fill(rule, "$PACKAGE$", "<strong>%s</strong>" % _esc(package))
        _fill(rule, "$FIRST_PRIORITY_WARNINGS$", additional)
        return True
    return False


def physx(rule, log, ctx):
    return rule.mark_text(_text(log), "ModuleName: PhysX_64.dll")


_WINDOWS_CLOSED_NORMALIZED = [
    re.sub(r"[ ]|\s*\n\s*", "", pattern) for pattern in WINDOWS_CLOSED_PATTERNS
]


def was_closed_by_windows(rule, log, ctx):
    # Java 的 removeSpacesAndEndLines 同时作用在 pattern 和日志文本上
    normalized = re.sub(r"[ ]|\s*\n\s*", "", _text(log))
    for pattern in _WINDOWS_CLOSED_NORMALIZED:
        try:
            if compile_java(pattern).search(normalized):
                return True
        except re.error:
            continue
    return False


# --------------------------------------------------------------------------- 依赖 mod 快照的规则

def _diff_gate(ctx):
    """Java: !isLinkDefault() && added.isEmpty() && updated.isEmpty() → 跳过。

    没有快照信息（ctx.mod_diff is None）时放行：不能因为"不知道"就把结论吞掉。
    """
    diff = getattr(ctx, "mod_diff", None)
    return True if diff is None else not diff.is_empty


def azure_lib_addons(rule, log, ctx):
    if _suppressed(ctx) or not ctx.has_mod("azurelib") or not _diff_gate(ctx):
        return False
    return _super(rule, log)


def epic_fight_addons(rule, log, ctx):
    if _suppressed(ctx) or not ctx.has_mod("epicfight") or not _diff_gate(ctx):
        return False
    return _super(rule, log)


def create6_addons(rule, log, ctx):
    if ctx.minecraft_version is None or is_lower(ctx.minecraft_version, "1.20"):
        return False
    if ctx.launched_successfully is True and log.type != LogType.CRASH_REPORT:
        return False
    create_mods = ctx.mods_with_id("create")
    if not create_mods or not _diff_gate(ctx):
        return False
    if len(create_mods) == 1 and create_mods[0].version:
        railways = ctx.mods_with_id("railways")
        if railways and railways[0].version:
            railways_version = railways[0].version.split("-")[0]
            if create_mods[0].version.startswith("6"):
                if is_lower(railways_version, "1.6.10"):
                    return True
            elif is_greater_than_or_equal(railways_version, "1.6.10"):
                return True
    return _super(rule, log)


OVERRIDES = {
    # advanced/
    "MixinApply": mixin_apply,
    "ConnectorIncompatibleFabricMods": connector_incompatible_fabric_mods,
    "ModuleFind": module_find,
    "ModuleResolution": module_resolution,
    # log/
    "AzureLibAddons": azure_lib_addons,
    "EpicFightAddons": epic_fight_addons,
    "Create6Addons": create6_addons,
    "DiskSpaceEnded": disk_space_ended,
    "OutOfMemoryError": out_of_memory,
    "DuplicatedMods": duplicated_mods,
    "LegacyTooManyIds": legacy_too_many_ids,
    "UnsupportedClassVersion": unsupported_class_version,
    "UsedByAnotherProcess": used_by_another_process,
    "ResourceLocationException": resource_location_exception,
    "ServerConfigCorrupted": server_config_corrupted,
    "MissingUnsupportedDependencies": missing_unsupported_dependencies,
    "GroovyModLoaderIPv6": groovy_mod_loader_ipv6,
    "ModernFixWatchDog": modernfix_watchdog,
    "FerriteCoreNeighborTable": ferrite_core_neighbor_table,
    "KubeJSDataPack": kubejs_datapack,
    "LanguageProviderMismatch": language_provider_mismatch,
    "CorruptedModJar": corrupted_mod_jar,
    "McdaMcdwVsClumps": mcda_mcdw_vs_clumps,
    "SimpleCloudsShaders": simple_clouds_shaders,
    "WaterMediaVLCMissing": watermedia_vlc_missing,
    "CtovWithoutLithostitched": ctov_without_lithostitched,
    "IrlandaCoreBackDoor": irlanda_core_backdoor,
    "Optifine": optifine,
    "Rubidium": rubidium,
    "MissingEmbeddiumForOculus": missing_embeddium_for_oculus,
    "MissingIndium": missing_indium,
    "GeckoLibOculusCompat": geckolib_oculus_compat,
    "Version1_21": version_1_21,
    "NeoForgeVersion1_20_1": neo_forge_version_1_20_1,
    "MedievalOriginsVsForgeOrigins": medieval_origins_vs_forge_origins,
    "CurseForgeCorrupted": curseforge_corrupted,
    # hs_err/
    "InsufficientMemory": insufficient_memory,
    "Jvm": jvm,
    "JavaTooHigh": java_too_high,
    "GPUDriverIssue": gpu_driver_issue,
    "ModernIntelDriverIssue": modern_intel_driver_issue,
    "nglMultiDrawElementsBaseVertex": ngl_multi_draw,
    "Atio6axx": _windows_frame("atio6axx.dll"),
    "Ig7icd64": _windows_frame("ig7icd64.dll", "ig75icd64.dll"),
    "Jemalloc": _windows_frame("jemalloc.dll"),
    "Nvoglv64": _windows_frame("nvoglv64.dll"),
    "LibGLFWDotSo": _linux_frame("libglfw.so"),
    "LibOpenALDotSo": _linux_frame("libopenal.so"),
    "MacJDK": _macos_frame("~StubRoutines::SafeFetch32"),
    "MacOSIncompatibleShaderDriverIssue": macos_shader_driver,
    # win_event/
    "PhysX_64": physx,
    "WasClosedByWindows": was_closed_by_windows,
}
OVERRIDES.update(EXTENDED_OVERRIDES)
