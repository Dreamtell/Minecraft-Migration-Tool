# -*- coding: utf-8 -*-
# core/crash_analyser/rules/extended.py
"""本工具内置的扩展崩溃诊断规则库（纯离线、自带中英文、不依赖上游 catalog.json）。

覆盖 Crash Assistant 原始 55 条规则未覆盖、但实际游玩整合包/迁移后极高频出现的 33 类典型崩溃：
  1. FabricDependencyError        — Fabric / Quilt 依赖缺失或版本冲突（原版规则仅覆盖 Forge/NeoForge！）
  2. FabricModEntrypointError     — Fabric 入口点（main/client/server/preLaunch）加载崩溃
  3. ClientOnlyModOnServer        — 在专用服务端误装了纯客户端模组（Dist.CLIENT / Invalid dist）
  4. InvalidJvmArgument           — 无效/已废弃 JVM 启动参数（Unrecognized VM option / CMS 等）
  5. OpenGLContextCreationFailed  — OpenGL 上下文创建失败 / GLFW 65542 / 显卡驱动不支持
  6. OpenGLOutOfMemory            — 显存不足（GL_OUT_OF_MEMORY / 1285）
  7. ShaderCompileError           — Iris / Oculus / OptiFine 光影着色器编译或链接失败
  8. ConfigTomlCorrupted          — Forge/NeoForge 任意 TOML 配置文件损坏（NightConfig ParsingException）
  9. ConfigJsonCorrupted          — JSON 配置文件语法损坏（Gson JsonSyntaxException / MalformedJson）
  10. WorldDataCorrupted          — 存档 level.dat / 区块 .mca / NBT 数据损坏（ZipException / ReportedException）
  11. SessionLockConflict         — 存档被其他 Minecraft 进程占用（session.lock / LockException）
  12. ServerTickWatchdog          — 原版/服务端单刻超时看门狗崩溃（Watching Server / A single server tick took）
  13. ErroringEntityOrBlockEntity — 崩溃报告里的 Ticking entity / Ticking block entity（替代上游 Codex ErroringEntity）
  14. PacketCodecOrNetworkError   — 网络包编码/解码失败、发包过大、协议不匹配（含 disconnect-*.txt）
  15. ModRegistryMismatch         — 服务端/客户端注册表（方块/物品/模组）不匹配
  16. MixinTargetNotFound         — 通用 Mixin 注入目标缺失（即使无 modlist.txt / 未装 mods 目录也能直接点名）
  17. NoSuchMethodOrFieldError    — 模组与前置库/加载器二进制不兼容（NoSuchMethodError / NoSuchFieldError / IncompatibleClassChangeError）
  18. DatapackOrRecipeError       — 数据包 / 配方 / 标签 / 战利品表加载失败
  19. PortAlreadyInUse            — 服务端/局域网端口被占用（FAILED TO BIND TO PORT）
  20. SslOrAuthCertificateError   — SSL/TLS 证书握手失败（PKIX path building failed，常见于旧 Java 8）
  21. AccessDeniedOrAntivirus     — 文件权限不足或被杀毒软件拦截（AccessDeniedException / Access is denied）
  22. ModEventBusError            — Forge/NeoForge 模组事件总线注册或初始化异常
  23. KubeJsScriptError           — KubeJS 脚本运行/语法报错（含 logs/kubejs/*.log）
  24. CraftTweakerScriptError     — CraftTweaker ZenScript 报错（含 logs/crafttweaker.log）
  25–32. 缺失类、加载器依赖链、调用栈溢出、原生库链接和 4 类特殊内存错误
  33. MissingLaunchClass         — Java 未找到启动主类（游戏或加载器安装不完整、启动配置错误）

所有规则由 `analyser.py` 的 `build_rules()` 统一挂载，
日志摘录全部经过 `html.escape(..., quote=False)`，兼容 Qt QLabel RichText。
"""

import html
import re
from collections import Counter

from .. import module_finder
from ..logs import LogType
from ..report_parser import extract_stack_mods
from . import current_language

_ALL_TEXT_LOGS = (
    LogType.LOG,
    LogType.DEBUG_LOG,
    LogType.CRASH_REPORT,
    LogType.STDERR_STREAM,
    LogType.LAUNCHER_LOG,
)

_LOG_AND_CRASH = (
    LogType.LOG,
    LogType.DEBUG_LOG,
    LogType.CRASH_REPORT,
    LogType.STDERR_STREAM,
)


def _esc(text):
    return html.escape(str(text or ""), quote=False)


def _text(log):
    return log.reader.get_all_lines_string()


def _lines(log):
    return log.reader.get_all_lines_list()


def _zh():
    return current_language() != "en"


def _fmt_snippet(lines, max_lines=8):
    cleaned = [l.rstrip() for l in lines if l and l.strip()][:max_lines]
    if not cleaned:
        return ""
    return "<code>%s</code>" % "<br/>".join(_esc(x) for x in cleaned)


# ---------------------------------------------------------------------------
# 1. Fabric / Quilt 依赖冲突或缺失
# ---------------------------------------------------------------------------
_FABRIC_DEP_MARKERS = (
    "Incompatible mod set!",
    "Incompatible mods found!",
    "Mod resolution encountered an incompatible mod set!",
    "A potential solution has been determined, this may resolve your problem:",
    "Unmet dependency listing:",
)


def _match_fabric_dependency(rule, log, ctx):
    if not any(marker in _text(log) for marker in _FABRIC_DEP_MARKERS):
        return False
    lines = _lines(log)
    start = -1
    for i, line in enumerate(lines):
        if any(m in line for m in _FABRIC_DEP_MARKERS):
            start = i
            break
    if start < 0:
        return False
    # 如果日志其实是 Forge/NeoForge 的 MissingUnsupportedDependencies 区块，避免重复命中
    rule.mark_line(start)
    head_line = lines[start]
    if "Missing or unsupported mandatory dependencies:" in head_line:
        return False
    block = []
    for line in lines[start:start + 45]:
        s = line.strip()
        if not s and block:
            # 允许空行后紧跟 More details: / - Install / - Replace
            continue
        if s.startswith("at net.fabricmc.loader.") or s.startswith("at org.quiltmc."):
            break
        block.append(line.rstrip())
        if len(block) >= 18:
            break
    # 提取其中提到的 mod id / 操作建议
    snippet = _fmt_snippet(block, max_lines=16)
    if _zh():
        rule.message = (
            "在 <strong>$LOG_FILENAME$</strong> 中检测到 <strong>Fabric / Quilt 模组依赖缺失或版本冲突</strong>：\n\n"
            "%s\n\n"
            "<strong>排查建议：</strong>\n"
            "1) 优先按上方 <code>A potential solution</code>（Install / Replace / Remove）逐条补齐前置或调整版本；\n"
            "2) 确认所有模组的 Minecraft 版本与 Fabric API 版本一致；\n"
            "3) 如果刚迁移完整合包，核对是否漏带了前置库模组（如 Fabric API、Cloth Config、Architectury 等）。"
            % snippet
        )
    else:
        rule.message = (
            "Detected a <strong>Fabric / Quilt dependency or version conflict</strong> in <strong>$LOG_FILENAME$</strong>:\n\n"
            "%s\n\n"
            "<strong>Fix:</strong> Follow the suggested Install / Replace / Remove actions above and verify Fabric API / MC versions."
            % snippet
        )
    return True


# ---------------------------------------------------------------------------
# 2. Fabric 入口点（entrypoint）崩溃
# ---------------------------------------------------------------------------
_FABRIC_ENTRY_RE = re.compile(
    r"Could not execute entrypoint stage '([^']+)' due to errors, provided by '([^']+)'"
)


def _match_fabric_entrypoint(rule, log, ctx):
    text = _text(log)
    m = _FABRIC_ENTRY_RE.search(text)
    if not rule.mark_match(m):
        return False
    stage, mod_id = m.group(1), m.group(2)
    # 排除已被更具体规则 McdaMcdwVsClumps 覆盖的情况
    if mod_id.startswith("mcd") and "com.blamejared.clumps.api." in text:
        return False
    # 顺手抓一条 Caused by
    cause = ""
    for line in _lines(log):
        if "Caused by:" in line:
            cause = line.split("Caused by:", 1)[1].strip()
    jars = [mod.jar_name for mod in ctx.mods if (mod.mod_id or "").lower() == mod_id.lower()]
    jar_note = ("（文件：<code>%s</code>）" % _esc(", ".join(jars))) if jars else ""
    if _zh():
        cause_block = ("\n<strong>根本原因：</strong><code>%s</code>" % _esc(cause)) if cause else ""
        rule.message = (
            "在 <strong>$LOG_FILENAME$</strong> 中，模组 <strong style='color: red;'>%s</strong>%s "
            "在执行 Fabric 入口点阶段 <strong>%s</strong> 时崩溃。%s\n\n"
            "<strong>排查建议：</strong>\n"
            "1) 检查模组 <strong>%s</strong> 是否与当前 Minecraft / Fabric Loader / Fabric API 版本匹配；\n"
            "2) 查看根本原因是否提示缺类或缺少前置依赖；\n"
            "3) 临时移出该模组测试是否恢复启动。"
            % (_esc(mod_id), jar_note, _esc(stage), cause_block, _esc(mod_id))
        )
    else:
        cause_block = ("\n<strong>Root cause:</strong> <code>%s</code>" % _esc(cause)) if cause else ""
        rule.message = (
            "Mod <strong style='color: red;'>%s</strong>%s crashed during Fabric entrypoint stage <strong>%s</strong> "
            "in <strong>$LOG_FILENAME$</strong>.%s\n\n"
            "<strong>Fix:</strong> Verify mod/MC/Fabric API compatibility or test removing <strong>%s</strong>."
            % (_esc(mod_id), jar_note, _esc(stage), cause_block, _esc(mod_id))
        )
    if jars:
        rule.actions.append({"kind": "open_mods_folder", "jars": jars})
    return True


# ---------------------------------------------------------------------------
# 3. 服务端误装纯客户端模组
# ---------------------------------------------------------------------------
_CLIENT_ON_SERVER_PATTERNS = (
    re.compile(r"Attempted to load class (\S+) for invalid dist DEDICATED_SERVER"),
    re.compile(r"Cannot load class (\S+) in environment type SERVER"),
    re.compile(r"java\.lang\.RuntimeException: Attempted to load class .*? for invalid dist DEDICATED_SERVER"),
    re.compile(r"InvalidSideException|DistExecutor.*DEDICATED_SERVER"),
)


def _match_client_mod_on_server(rule, log, ctx):
    text = _text(log)
    hit_cls = ""
    matched = False
    for pat in _CLIENT_ON_SERVER_PATTERNS:
        m = pat.search(text)
        if rule.mark_match(m):
            matched = True
            if m.lastindex:
                hit_cls = m.group(1)
            break
    if not matched:
        return False
    # 尝试找出堆栈里涉事的模组 jar
    jars = []
    if hit_cls:
        jars = module_finder.find_jars_in_folder(
            [hit_cls], ctx.mods, ctx.mods_folder, module_finder.CLASS_OR_PACKAGE)
    if _zh():
        cls_note = ("\n<strong>触发类：</strong><code>%s</code>" % _esc(hit_cls)) if hit_cls else ""
        jar_note = ("\n<strong>定位到的模组：</strong><strong style='color: red;'>%s</strong>"
                    % _esc(", ".join(jars))) if jars else ""
        rule.message = (
            "在 <strong>$LOG_FILENAME$</strong> 中检测到<strong>服务端误装了纯客户端模组</strong>"
            "（尝试在专用服务端加载渲染/屏幕/音效等仅客户端存在的类）。%s%s\n\n"
            "<strong>解决方案：</strong>\n"
            "1) 从服务端的 <code>mods</code> 文件夹中移除该客户端专用模组（常见如光影、皮肤、HUD、音乐、镜头、UI 美化类模组）；\n"
            "2) 如果无法直接判断是哪个模组，请同时查看下方的崩溃摘要堆栈涉及模组。"
            % (cls_note, jar_note)
        )
    else:
        cls_note = ("\n<strong>Class:</strong> <code>%s</code>" % _esc(hit_cls)) if hit_cls else ""
        jar_note = ("\n<strong>Mod jar(s):</strong> <strong style='color: red;'>%s</strong>"
                    % _esc(", ".join(jars))) if jars else ""
        rule.message = (
            "Detected a <strong>client-only mod installed on a dedicated server</strong> in <strong>$LOG_FILENAME$</strong>.%s%s\n\n"
            "<strong>Fix:</strong> Remove client-only mods (shaders, HUD, UI, camera, audio mods) from the server's mods folder."
            % (cls_note, jar_note)
        )
    return True


# ---------------------------------------------------------------------------
# 4. 无效 / 已废弃 JVM 启动参数
# ---------------------------------------------------------------------------
_INVALID_JVM_RE = re.compile(
    r"(Unrecognized (?:VM |)option\s+[^\r\n]+|"
    r"Error: Could not create the Java Virtual Machine\.|"
    r"Invalid (?:initial|maximum) heap size:\s*[^\r\n]+|"
    r"Ignoring option UseConcMarkSweepGC; support was removed|"
    r"Improperly specified VM option\s+[^\r\n]+)"
)


def _match_invalid_jvm_arg(rule, log, ctx):
    lines = _lines(log)
    hits = []
    for i, line in enumerate(lines):
        m = _INVALID_JVM_RE.search(line)
        if rule.mark_match(m, index=i):
            hits.append(m.group(1).strip())
            if len(hits) >= 4:
                break
    if not hits:
        return False
    snippet = _fmt_snippet(hits, max_lines=4)
    if _zh():
        rule.message = (
            "在 <strong>$LOG_FILENAME$</strong> 中检测到<strong>无效或不兼容的 JVM 启动参数</strong>：\n%s\n\n"
            "<strong>常见原因与解决：</strong>\n"
            "1) 将面向 Java 8 的旧参数（如 <code>-XX:+UseConcMarkSweepGC</code>、<code>-XX:PermSize</code>）用在了 Java 17/21 上；\n"
            "2) 参数拼写错误、多打了中文空格或把 <code>-Xmx</code> 数值写错（例如单位不是 M/G，或 32 位 Java 分配超过 1.5G）；\n"
            "3) 打开启动器的「高级设置 / JVM 参数」，清空自定义参数或恢复为启动器默认参数后重试。"
            % snippet
        )
    else:
        rule.message = (
            "Detected <strong>invalid or unsupported JVM arguments</strong> in <strong>$LOG_FILENAME$</strong>:\n%s\n\n"
            "<strong>Fix:</strong> Check your launcher's custom JVM flags (remove legacy Java 8 GC flags or typos) and retry."
            % snippet
        )
    return True


# ---------------------------------------------------------------------------
# 5. OpenGL 上下文创建失败 / GLFW 65542
# ---------------------------------------------------------------------------
_OPENGL_CTX_PATTERNS = (
    "GLFW error 65542",
    "WGL: The driver does not appear to support OpenGL",
    "Pixel format not accelerated",
    "GLFW error 65543",
    "Failed to create window",
    "GLX: Failed to create context",
    "Unable to initialize OpenGL",
)


def _match_opengl_context(rule, log, ctx):
    text = _text(log)
    hit = next((p for p in _OPENGL_CTX_PATTERNS if rule.mark_text(text, p)), None)
    if not hit:
        return False
    if _zh():
        rule.message = (
            "在 <strong>$LOG_FILENAME$</strong> 中检测到 <strong>OpenGL 图形上下文创建失败</strong>（<code>%s</code>）。\n\n"
            "这意味着当前显卡驱动未正确提供游戏所需的 OpenGL 版本，常见原因：\n"
            "1) 使用了 Windows 自带的「基本显示适配器」或显卡驱动损坏/过旧 → 请前往 NVIDIA / AMD / Intel 官网安装完整版显卡驱动；\n"
            "2) 笔记本双显卡把 Java 分配到了老旧核显 → 在 Windows「设置 → 系统 → 屏幕 → 图形」中为 <code>javaw.exe</code> 指定高性能独显；\n"
            "3) 通过远程桌面（RDP）或无显卡的虚拟机启动游戏 → RDP 会降级 OpenGL 版本，请在本地桌面直接运行。"
            % _esc(hit)
        )
    else:
        rule.message = (
            "Detected <strong>OpenGL context creation failure</strong> (<code>%s</code>) in <strong>$LOG_FILENAME$</strong>.\n\n"
            "<strong>Fix:</strong> Install official GPU drivers, assign <code>javaw.exe</code> to the discrete GPU, and avoid running over RDP."
            % _esc(hit)
        )
    return True


# ---------------------------------------------------------------------------
# 6. 显存不足（GL_OUT_OF_MEMORY）
# ---------------------------------------------------------------------------
_GL_OOM_NAME_RE = re.compile(r"GL_OUT_OF_MEMORY", re.IGNORECASE)
_GL_OOM_CODE_RE = re.compile(
    r"(OpenGL Error:\s*1285\b|glError:\s*1285\b|Out of memory \(1285\))",
    re.IGNORECASE,
)


def _match_opengl_oom(rule, log, ctx):
    text = _text(log)
    match = _GL_OOM_NAME_RE.search(text)
    if not match and "1285" in text:
        match = _GL_OOM_CODE_RE.search(text)
    if not rule.mark_match(match):
        return False
    if _zh():
        rule.message = (
            "在 <strong>$LOG_FILENAME$</strong> 中检测到 <strong>OpenGL 显存不足（GL_OUT_OF_MEMORY / 1285）</strong>。\n\n"
            "<strong>解决方案：</strong>\n"
            "1) 调低视距（Render Distance）、阴影分辨率或暂时关闭高分辨率光影包/材质包；\n"
            "2) 关闭浏览器/录屏等占显存的后台程序；\n"
            "3) 如果使用了 Distant Horizons / Bobby / 高倍材质，适当调小 LOD 距离或纹理压缩设置；\n"
            "4) 确认游戏运行在独立显卡而非集成核显上，并更新显卡驱动。"
        )
    else:
        rule.message = (
            "Detected <strong>OpenGL out of video memory (GL_OUT_OF_MEMORY / 1285)</strong> in <strong>$LOG_FILENAME$</strong>.\n\n"
            "<strong>Fix:</strong> Lower render distance / shadow quality, disable heavy shaderpacks or resource packs, and ensure the discrete GPU is used."
        )
    return True


# ---------------------------------------------------------------------------
# 7. 光影着色器编译 / 链接失败
# ---------------------------------------------------------------------------
_SHADER_ERR_RE = re.compile(
    r"(net\.irisshaders\.iris\.gl\.shader\.ShaderCompileException|"
    r"net\.coderbot\.iris\.gl\.shader\.ShaderCompileException|"
    r"Failed to compile shader\b|"
    r"Error compiling shader\b|"
    r"Shader compilation failed|"
    r"Program \S+ failed to link)"
)


def _match_shader_compile(rule, log, ctx):
    lines = _lines(log)
    hits = []
    for i, line in enumerate(lines):
        if rule.mark_match(_SHADER_ERR_RE.search(line), index=i):
            hits.append(line.strip())
            if len(hits) >= 4:
                break
    if not hits:
        return False
    snippet = _fmt_snippet(hits, max_lines=4)
    if _zh():
        rule.message = (
            "在 <strong>$LOG_FILENAME$</strong> 中检测到<strong>光影着色器（Shader）编译/链接失败</strong>：\n%s\n\n"
            "<strong>解决方案：</strong>\n"
            "1) 暂时关闭当前光影包（或移出 <code>shaderpacks</code> 目录并删除 <code>config/iris.properties</code> / <code>config/oculus.properties</code>）测试能否正常进入游戏；\n"
            "2) 更新 Iris / Oculus 以及光影包到适配当前 Minecraft 版本的最新版；\n"
            "3) AMD / Intel 显卡用户对部分旧光影兼容性较差，可更新显卡驱动或更换 Complementary / BSL 等兼容性较好的光影。"
            % snippet
        )
    else:
        rule.message = (
            "Detected a <strong>shader compilation / linking error</strong> in <strong>$LOG_FILENAME$</strong>:\n%s\n\n"
            "<strong>Fix:</strong> Disable the current shaderpack, update Iris/Oculus and your GPU driver, or try another shaderpack."
            % snippet
        )
    return True


# ---------------------------------------------------------------------------
# 8. 通用 TOML 配置文件损坏（NightConfig ParsingException，不止 serverconfig）
# ---------------------------------------------------------------------------
_TOML_FILE_RE = re.compile(
    r"(?:Failed loading config file|Failed to load config file)\s+([^\s]+\.toml)(?:\s+of type\s+(\w+)\s+for modid\s+([^\s]+))?"
)
_TOML_PARSE_RE = re.compile(r"com\.electronwill\.nightconfig\.core\.io\.ParsingException:\s*(.+)")


def _match_toml_corrupted(rule, log, ctx):
    lines = _lines(log)
    cfg_file = ""
    cfg_type = ""
    mod_id = ""
    parse_err = ""
    for i, line in enumerate(lines):
        m = _TOML_FILE_RE.search(line)
        if m and not cfg_file:
            cfg_file = m.group(1)
            cfg_type = (m.group(2) or "").upper()
            mod_id = m.group(3) or ""
        pm = _TOML_PARSE_RE.search(line)
        if pm and not parse_err:
            rule.mark_match(pm, index=i)
            parse_err = pm.group(1).strip()
    if not parse_err:
        return False
    # 若是 SERVER 类型，已有专门的 ServerConfigCorrupted 规则负责，避免重复
    if cfg_type == "SERVER" and log.type == LogType.CRASH_REPORT:
        return False
    target_hint = cfg_file or "config/*.toml"
    mod_note = ("（所属模组：<strong>%s</strong>）" % _esc(mod_id)) if mod_id else ""
    if _zh():
        rule.message = (
            "在 <strong>$LOG_FILENAME$</strong> 中检测到 <strong>TOML 配置文件损坏（NightConfig ParsingException）</strong>。\n"
            "<strong>出错配置：</strong><strong style='color: red;'>%s</strong>%s\n"
            "<strong>错误详情：</strong><code>%s</code>\n\n"
            "常见于游戏异常断电/强制结束进程导致配置文件写入不完整（变成空文件或乱码）。\n"
            "<strong>解决方案：</strong>删除损坏的 <code>%s</code> 文件（在 <code>config/</code> 或存档的 <code>serverconfig/</code> 下），"
            "重启游戏会自动重新生成默认配置。"
            % (_esc(target_hint), mod_note, _esc(parse_err), _esc(target_hint))
        )
    else:
        rule.message = (
            "Detected a <strong>corrupted TOML config file (NightConfig ParsingException)</strong> in <strong>$LOG_FILENAME$</strong>.\n"
            "<strong>File:</strong> <strong style='color: red;'>%s</strong>%s\n"
            "<strong>Error:</strong> <code>%s</code>\n\n"
            "<strong>Fix:</strong> Delete the corrupted TOML file so the mod regenerates a fresh default config on next launch."
            % (_esc(target_hint), mod_note, _esc(parse_err))
        )
    return True


# ---------------------------------------------------------------------------
# 9. JSON 配置文件语法损坏
# ---------------------------------------------------------------------------
_JSON_ERR_RE = re.compile(
    r"(com\.google\.gson\.(?:JsonSyntaxException|stream\.MalformedJsonException|JsonParseException):\s*[^\r\n]+)"
)
_JSON_PATH_RE = re.compile(r"([A-Za-z0-9_.\-/\\]+\.json)")


def _match_json_corrupted(rule, log, ctx):
    lines = _lines(log)
    err_idx = -1
    err_msg = ""
    for i, line in enumerate(lines):
        m = _JSON_ERR_RE.search(line)
        if rule.mark_match(m, index=i):
            err_idx = i
            err_msg = m.group(1).strip()
            break
    if err_idx < 0:
        return False
    # 避免把网络 API 返回或无关日志误判为本地配置，检查上下文是否涉及 config/options/pack/json 文件
    window = "\n".join(lines[max(0, err_idx - 5):min(len(lines), err_idx + 8)])
    low = window.lower()
    if not any(k in low for k in (".json", "config", "loading", "parse", "read", "datapack", "recipe")):
        return False
    file_m = _JSON_PATH_RE.search(window)
    json_file = file_m.group(1) if file_m else ""
    if _zh():
        f_note = ("\n<strong>相关文件：</strong><strong style='color: red;'>%s</strong>" % _esc(json_file)) if json_file else ""
        rule.message = (
            "在 <strong>$LOG_FILENAME$</strong> 中检测到 <strong>JSON 配置文件/数据文件语法损坏</strong>。%s\n"
            "<strong>报错信息：</strong><code>%s</code>\n\n"
            "<strong>解决方案：</strong>\n"
            "1) 若涉及 <code>config/</code> 下的配置文件，将其备份后删除，让模组重启时自动重建；\n"
            "2) 若曾手动编辑过 JSON（多/漏逗号、中文引号、未闭合括号），请用 JSON 校验工具修复格式。"
            % (f_note, _esc(err_msg))
        )
    else:
        f_note = ("\n<strong>File:</strong> <strong style='color: red;'>%s</strong>" % _esc(json_file)) if json_file else ""
        rule.message = (
            "Detected a <strong>corrupted JSON config or data file</strong> in <strong>$LOG_FILENAME$</strong>.%s\n"
            "<strong>Error:</strong> <code>%s</code>\n\n"
            "<strong>Fix:</strong> Back up and delete the corrupted JSON file to regenerate defaults, or fix its JSON syntax."
            % (f_note, _esc(err_msg))
        )
    return True


# ---------------------------------------------------------------------------
# 10. 存档 level.dat / 区块 .mca / NBT 数据损坏
# ---------------------------------------------------------------------------
_WORLD_CORRUPT_PATTERNS = (
    re.compile(r"net\.minecraft\.nbt\.ReportedNbtException[^\r\n]*"),
    re.compile(r"Failed to read chunk \[[^\]\r\n]+\]"),
    re.compile(r"Chunk file at \[[^\]\r\n]+\] is in the wrong location"),
    re.compile(r"Error loading saved data:\s*\S+"),
    re.compile(r"Failed to load level data or datapacks"),
    re.compile(r"java\.util\.zip\.ZipException: Not in GZIP format"),
    re.compile(r"java\.io\.EOFException: Unexpected end of ZLIB input stream"),
)


def _match_world_corrupted(rule, log, ctx):
    # 先用原规则检查全文，命中后再逐行提取上下文，避免对每行逐条调用正则。
    text = _text(log)
    if not any(pat.search(text) for pat in _WORLD_CORRUPT_PATTERNS):
        return False
    lines = _lines(log)
    hits = []
    for i, line in enumerate(lines):
        for pat in _WORLD_CORRUPT_PATTERNS:
            m = pat.search(line)
            if m:
                # 对 ZipException / EOFException 要求附近出现 level.dat / nbt / chunk / region / save 线索
                if "ZipException" in line or "EOFException" in line:
                    ctx_win = "\n".join(lines[max(0, i - 3):min(len(lines), i + 10)]).lower()
                    if not any(k in ctx_win for k in ("nbt", "level.dat", "region", "chunk", "saves", "anvil", "mca")):
                        continue
                rule.mark_match(m, index=i)
                hits.append(line.strip())
                break
        if len(hits) >= 4:
            break
    if not hits:
        return False
    snippet = _fmt_snippet(hits, max_lines=4)
    if _zh():
        rule.message = (
            "在 <strong>$LOG_FILENAME$</strong> 中检测到<strong>存档 / 区块（.mca）或 NBT 数据损坏</strong>：\n%s\n\n"
            "<strong>常见原因：</strong>强制关机/断电、磁盘空间写满或跨大版本迁移存档未备份导致写入截断。\n"
            "<strong>修复建议（操作前务必先整份备份 saves/ 目录！）：</strong>\n"
            "1) 若是 <code>level.dat</code> 损坏，尝试把存档文件夹里的 <code>level.dat_old</code> 改名为 <code>level.dat</code>；\n"
            "2) 若日志指明了坏区块坐标，可用本工具的区块管理或 MCA Selector 删除/重置该损坏区块；\n"
            "3) 若有备份，优先从最近一次完整备份恢复。"
            % snippet
        )
    else:
        rule.message = (
            "Detected <strong>corrupted world save / region (.mca) / NBT data</strong> in <strong>$LOG_FILENAME$</strong>:\n%s\n\n"
            "<strong>Fix (back up saves/ first!):</strong> Restore <code>level.dat_old</code> if level.dat is corrupted, "
            "or remove/reset the corrupted chunk with a region editor / restore from backup."
            % snippet
        )
    return True


# ---------------------------------------------------------------------------
# 11. 存档被占用（session.lock）
# ---------------------------------------------------------------------------
_SESSION_LOCK_PATTERNS = (
    "session.lock: already locked",
    "DirectoryLock$LockException",
    "Failed to check session lock",
    "The save is being accessed from another location",
)


def _match_session_lock(rule, log, ctx):
    text = _text(log)
    hit = next((p for p in _SESSION_LOCK_PATTERNS if rule.mark_text(text, p)), None)
    if not hit:
        return False
    if _zh():
        rule.message = (
            "在 <strong>$LOG_FILENAME$</strong> 中检测到<strong>存档会话锁冲突（<code>%s</code>）</strong>。\n\n"
            "说明该存档当前正被另一个 Minecraft / 服务端进程占用，或上次崩溃残留了未释放的锁。\n"
            "<strong>解决方案：</strong>\n"
            "1) 打开任务管理器，结束残留的 <code>java.exe</code> / <code>javaw.exe</code> 进程；\n"
            "2) 确认没有云盘同步工具（OneDrive / 百度网盘等）正在锁定 <code>saves/你的存档/session.lock</code>；\n"
            "3) 确认无进程占用后，可删除该存档目录下的 <code>session.lock</code> 文件并重启游戏。"
            % _esc(hit)
        )
    else:
        rule.message = (
            "Detected a <strong>world session.lock conflict (<code>%s</code>)</strong> in <strong>$LOG_FILENAME$</strong>.\n\n"
            "<strong>Fix:</strong> Close any leftover Java/Minecraft processes (or cloud sync locking the save), then delete <code>session.lock</code> and retry."
            % _esc(hit)
        )
    return True


# ---------------------------------------------------------------------------
# 12. 服务端单刻超时看门狗（Watching Server）
# ---------------------------------------------------------------------------
_WATCHDOG_PATTERNS = (
    "Description: Watching Server",
    "A single server tick took ",
    "Considering it to be crashed, server will forcibly shutdown",
)


def _match_server_watchdog(rule, log, ctx):
    text = _text(log)
    if not any(rule.mark_text(text, p) for p in _WATCHDOG_PATTERNS):
        return False
    # 若 ModernFixWatchDog 已经覆盖 IntegratedWatchdog，不重复
    if "IntegratedWatchdog" in text and ctx.has_mod("modernfix"):
        return False
    tick_line = ""
    for line in _lines(log):
        if "A single server tick took" in line:
            tick_line = line.strip()
            break
    if _zh():
        detail = ("\n<strong>触发详情：</strong><code>%s</code>" % _esc(tick_line)) if tick_line else ""
        rule.message = (
            "在 <strong>$LOG_FILENAME$</strong> 中检测到<strong>服务端看门狗超时崩溃（Watching Server）</strong>。%s\n\n"
            "这表示主逻辑线程卡死或单刻耗时超过了 <code>max-tick-time</code> 上限（默认 60 秒），常见于：\n"
            "1) 模组区块生成死锁 / 实体刷怪过多 / 大型红石或机器循环卡死主线程；\n"
            "2) JVM 内存分配过小导致持续 Full GC 卡顿；\n"
            "<strong>排查建议：</strong>\n"
            "• 重点查看日志中 <code>Server thread</code> 线程的堆栈顶部对应哪个模组；\n"
            "• 若仅是首次加载大整合包/世界生成偏慢，可在 <code>server.properties</code> 中调大 <code>max-tick-time</code>（设为 <code>-1</code> 可关闭超时强杀，仅用于排查）。"
            % detail
        )
    else:
        detail = ("\n<strong>Detail:</strong> <code>%s</code>" % _esc(tick_line)) if tick_line else ""
        rule.message = (
            "Detected a <strong>server tick watchdog crash (Watching Server)</strong> in <strong>$LOG_FILENAME$</strong>.%s\n\n"
            "<strong>Fix:</strong> Inspect the <code>Server thread</code> stacktrace to find the stalled mod/deadlock, "
            "or temporarily raise <code>max-tick-time</code> in <code>server.properties</code> if worldgen is simply slow."
            % detail
        )
    return True


# ---------------------------------------------------------------------------
# 13. 出错实体 / 方块实体（离线替代上游 Codex ErroringEntity）
# ---------------------------------------------------------------------------
def _match_erroring_entity(rule, log, ctx):
    if log.type != LogType.CRASH_REPORT:
        return False
    lines = _lines(log)
    desc = ""
    for i, line in enumerate(lines[:40]):
        s = line.strip()
        if s.startswith("Description:"):
            rule.mark_line(i)
            desc = s.split(":", 1)[1].strip()
            break
    if desc not in ("Ticking entity", "Ticking block entity", "Rendering Block Entity", "Rendering entity in world"):
        return False

    details = []
    in_sec = False
    for line in lines:
        s = line.strip()
        if s in ("-- Entity being ticked --", "-- Entity being rendered --", "-- Block Entity Details --"):
            in_sec = True
            continue
        if in_sec:
            if s.startswith("-- ") and s.endswith(" --"):
                break
            if s.startswith(("Entity Type:", "Entity Name:", "Entity's Exact location:", "Name:", "Block:", "Block location:")):
                details.append(s)
    if not details:
        return False

    is_block = "block" in desc.lower()
    is_render = "rendering" in desc.lower()
    detail_html = "\n".join("• <code>%s</code>" % _esc(d) for d in details[:4])
    if _zh():
        if is_render:
            fix = (
                "1) 属于渲染阶段崩溃：优先暂时关闭光影（Oculus/Iris）或排查 Embeddium / AcceleratedRendering 等渲染加速模组；\n"
                "2) 如移除光影仍必崩，可临时安装 <strong>Neruina</strong> 或用区块编辑器清理上方坐标处的出错对象。"
            )
        elif is_block:
            fix = (
                "1) 临时安装 <strong>Neruina</strong>（自动隔离出错方块实体，让你正常进档拆掉它）；\n"
                "2) Forge：在 <code>saves/&lt;世界名&gt;/serverconfig/forge-server.toml</code> 中开启 "
                "<code>removeErroringBlockEntities = true</code>（NeoForge 在 <code>config/neoforge-server.toml</code>），"
                "进档自动清理后记得改回 <code>false</code>。"
            )
        else:
            fix = (
                "1) 临时安装 <strong>Neruina</strong>（自动隔离出错实体，避免一进存档就秒退）；\n"
                "2) Forge：在 <code>saves/&lt;世界名&gt;/serverconfig/forge-server.toml</code> 中开启 "
                "<code>removeErroringEntities = true</code>（NeoForge 在 <code>config/neoforge-server.toml</code>），"
                "进档自动清理后记得改回 <code>false</code>。"
            )
        rule.message = (
            "在 <strong>$LOG_FILENAME$</strong> 中定位到导致崩溃的<strong>出错%s</strong>（%s）：\n%s\n\n"
            "<strong>修复方案：</strong>\n%s"
            % ("方块实体" if is_block else "实体", _esc(desc), detail_html, fix)
        )
    else:
        rule.message = (
            "Identified an <strong>erroring %s</strong> (%s) in <strong>$LOG_FILENAME$</strong>:\n%s\n\n"
            "<strong>Fix:</strong> Temporarily install <strong>Neruina</strong>, or enable "
            "<code>%s = true</code> in Forge/NeoForge server config (then set it back to <code>false</code>)."
            % (
                "block entity" if is_block else "entity",
                _esc(desc),
                detail_html,
                "removeErroringBlockEntities" if is_block else "removeErroringEntities",
            )
        )
    return True


# ---------------------------------------------------------------------------
# 14. 网络协议 / 数据包编解码失败 / 发包过大（支持 disconnect-*.txt）
# ---------------------------------------------------------------------------
_PACKET_ERR_PATTERNS = (
    re.compile(r"io\.netty\.handler\.codec\.(?:DecoderException|EncoderException):\s*([^\r\n]+)"),
    re.compile(r"Packet was larger than I expected[^\r\n]*"),
    re.compile(r"Badly compressed packet[^\r\n]*"),
    re.compile(r"---- Minecraft Network Protocol Error Report ----"),
    re.compile(r"Received invalid packet[^\r\n]*"),
    re.compile(r"Tried to read NBT tag that was too big[^\r\n]*"),
)


def _match_packet_network_error(rule, log, ctx):
    text = _text(log)
    if not any(pat.search(text) for pat in _PACKET_ERR_RE_LIST):
        return False
    lines = _lines(log)
    hits = []
    for i, line in enumerate(lines):
        for pat in _PACKET_ERR_RE_LIST:
            m = pat.search(line)
            if rule.mark_match(m, index=i):
                hits.append(line.strip())
                break
        if len(hits) >= 4:
            break
    if not hits:
        return False
    snippet = _fmt_snippet(hits, max_lines=4)
    too_big = any("too big" in h.lower() or "larger than" in h.lower() or "compressed" in h.lower() for h in hits)
    if _zh():
        extra = (
            "\n• 检测到 <strong>NBT/数据包超限</strong>：常见于背包/箱子里塞了大量嵌套 NBT 物品（如装满模组物品的潜影盒/背包），"
            "可安装 <strong>Packet Fixer</strong> 或 <strong>XL Packets</strong> 模组扩大发包上限。"
            if too_big else ""
        )
        rule.message = (
            "在 <strong>$LOG_FILENAME$</strong> 中检测到<strong>网络数据包编解码/协议异常</strong>：\n%s\n\n"
            "<strong>排查建议：</strong>\n"
            "1) 确认客户端与服务端的<strong>模组列表与版本号完全一致</strong>（尤其是联机/迁移后）；\n"
            "2) 查看下方或报告中的堆栈，定位是哪个模组的自定义数据包（Packet）出错；%s"
            % (snippet, extra)
        )
    else:
        extra = (
            "\n• Packet/NBT size limit exceeded: consider installing <strong>Packet Fixer</strong> or <strong>XL Packets</strong>."
            if too_big else ""
        )
        rule.message = (
            "Detected a <strong>network packet codec / protocol error</strong> in <strong>$LOG_FILENAME$</strong>:\n%s\n\n"
            "<strong>Fix:</strong> Ensure client and server have identical mod versions and check which mod owns the failing packet.%s"
            % (snippet, extra)
        )
    return True


_PACKET_ERR_RE_LIST = _PACKET_ERR_PATTERNS


# ---------------------------------------------------------------------------
# 15. 客户端/服务端注册表或模组列表不匹配
# ---------------------------------------------------------------------------
_REGISTRY_MISMATCH_PATTERNS = (
    "Fatally missing registry entries",
    "Failed to synchronize registry data from server",
    "Mismatched mod channel list",
    "Missing registry data for network connection",
    "Incompatible FML modded server",
)


def _match_registry_mismatch(rule, log, ctx):
    text = _text(log)
    if not any(rule.mark_text(text, pattern) for pattern in _REGISTRY_MISMATCH_PATTERNS):
        return False
    lines = _lines(log)
    hits = [l.strip() for l in lines if any(p in l for p in _REGISTRY_MISMATCH_PATTERNS)][:5]
    if not hits:
        return False
    snippet = _fmt_snippet(hits, max_lines=5)
    if _zh():
        rule.message = (
            "在 <strong>$LOG_FILENAME$</strong> 中检测到<strong>客户端与服务端模组/注册表不匹配</strong>：\n%s\n\n"
            "<strong>解决方案：</strong>\n"
            "1) 核对客户端与服务端的模组集合与版本是否完全一致；\n"
            "2) 检查 <code>config/</code> 下是否有影响物品/方块注册的开关（例如禁用某些物品的配置在两端不一致）；\n"
            "3) 如果刚更新过整合包，请确保两端已同步升级到同一版本。"
            % snippet
        )
    else:
        rule.message = (
            "Detected a <strong>client/server mod or registry mismatch</strong> in <strong>$LOG_FILENAME$</strong>:\n%s\n\n"
            "<strong>Fix:</strong> Synchronize mod versions and configs between client and server."
            % snippet
        )
    return True


# ---------------------------------------------------------------------------
# 16. 通用 Mixin 注入失败（无需 modlist.txt / 无需 mods 目录也能直接点名）
# ---------------------------------------------------------------------------
_MIXIN_GENERIC_RE = re.compile(
    r"(?:org\.spongepowered\.asm\.mixin\.(?:transformer\.throwables\.InvalidMixinException|"
    r"injection\.throwables\.InvalidInjectionException|"
    r"injection\.throwables\.InjectionError|"
    r"throwables\.MixinApplyError)):\s*([^\r\n]+)"
)
_MIXIN_FROM_MOD_RE = re.compile(r"(?:from mod\s+([A-Za-z0-9_.\-]+)|([A-Za-z0-9_.\-]+\.mixins\.json|mixins\.[A-Za-z0-9_.\-]+\.json))")


def _match_mixin_fallback(rule, log, ctx):
    lines = _lines(log)
    hit_line = ""
    for offset, line in enumerate(reversed(lines[-1200:]), 1):
        if rule.mark_match(_MIXIN_GENERIC_RE.search(line), index=len(lines) - offset):
            hit_line = line.strip()
            break
    if not hit_line:
        return False
    m = _MIXIN_GENERIC_RE.search(hit_line)
    detail = m.group(1).strip() if m else hit_line
    mod_match = _MIXIN_FROM_MOD_RE.search(hit_line)
    culprit = ""
    if mod_match:
        culprit = mod_match.group(1) or mod_match.group(2) or ""
    if _zh():
        who = ("\n<strong>疑似来源：</strong><strong style='color: red;'>%s</strong>" % _esc(culprit)) if culprit else ""
        rule.message = (
            "在 <strong>$LOG_FILENAME$</strong> 中检测到 <strong>Mixin 字节码注入失败</strong>：%s\n"
            "<code>%s</code>\n\n"
            "<strong>排查建议：</strong>\n"
            "1) 该模组可能与当前 Minecraft / 加载器版本不匹配，或与另一个修改了同一原版类的模组冲突；\n"
            "2) 如果本窗口只拖入了单个日志文件、未关联实例的 <code>mods/</code> 目录，选择完整实例目录可进一步自动定位到具体 JAR 文件。"
            % (who, _esc(detail))
        )
    else:
        who = ("\n<strong>Suspected source:</strong> <strong style='color: red;'>%s</strong>" % _esc(culprit)) if culprit else ""
        rule.message = (
            "Detected a <strong>Mixin injection failure</strong> in <strong>$LOG_FILENAME$</strong>:%s\n"
            "<code>%s</code>\n\n"
            "<strong>Fix:</strong> Check for MC/loader version mismatch or mod conflicts targeting the same class."
            % (who, _esc(detail))
        )
    return True


# ---------------------------------------------------------------------------
# 17. 二进制不兼容（NoSuchMethodError / NoSuchFieldError / IncompatibleClassChangeError）
# ---------------------------------------------------------------------------
_BINARY_INCOMPAT_RE = re.compile(
    r"(?:^|Caused by:\s*|Exception message:\s*)(java\.lang\.(?:NoSuchMethodError|NoSuchFieldError|IncompatibleClassChangeError|AbstractMethodError)):\s*([^\r\n]+)"
)
_JVM_CLASS_HINT_RE = re.compile(r"['\"]?([a-z][a-z0-9_]*(?:[./][a-zA-Z0-9_$]+){2,})")


def _match_binary_incompat(rule, log, ctx):
    lines = _lines(log)
    hit_idx = -1
    exc_type = ""
    exc_detail = ""
    for i, line in enumerate(lines):
        if "java.lang." not in line:
            continue
        m = _BINARY_INCOMPAT_RE.search(line)
        if rule.mark_match(m, index=i):
            hit_idx = i
            exc_type, exc_detail = m.group(1), m.group(2).strip()
            break
    if hit_idx < 0:
        return False
    # 如果已经被 Create6Addons / AzureLibAddons / EpicFightAddons 覆盖则不抢话
    low_detail = exc_detail.lower()
    if any(k in low_detail for k in ("com/simibubi/create", "com.simibubi.create", "yesman.epicfight", "mod.azure.azurelib")):
        return False
    # 尝试从异常信息和紧跟的第一条非原版栈帧反查 jar
    search_terms = []
    cm = _JVM_CLASS_HINT_RE.search(exc_detail)
    if cm:
        search_terms.append(cm.group(1))
    caller_frame = ""
    for line in lines[hit_idx + 1:hit_idx + 15]:
        s = line.strip()
        if s.startswith("at ") and not s.startswith(("at java.", "at jdk.", "at net.minecraft.", "at cpw.mods.")):
            caller_frame = s[3:].strip()
            break
    jars = []
    if search_terms and ctx.mods:
        jars = module_finder.find_jars_in_folder(
            search_terms, ctx.mods, ctx.mods_folder, module_finder.CLASS_OR_PACKAGE)
    if _zh():
        caller_html = ("\n<strong>调用方栈帧：</strong><code>%s</code>" % _esc(caller_frame)) if caller_frame else ""
        jar_html = ("\n<strong>涉及的前置/目标 JAR：</strong><strong style='color: red;'>%s</strong>" % _esc(", ".join(jars))) if jars else ""
        rule.message = (
            "在 <strong>$LOG_FILENAME$</strong> 中检测到<strong>模组二进制接口不兼容（%s）</strong>：\n"
            "<code>%s</code>%s%s\n\n"
            "<strong>原因说明：</strong>某个模组调用了另一个前置库/加载器/联动模组中已经改名、删除或签名变化的方法/字段。\n"
            "<strong>解决方案：</strong>核对调用方模组与被调用前置库的版本要求，将二者升级或降级到彼此兼容的配套版本。"
            % (_esc(exc_type.rsplit(".", 1)[-1]), _esc(exc_detail), caller_html, jar_html)
        )
    else:
        caller_html = ("\n<strong>Caller frame:</strong> <code>%s</code>" % _esc(caller_frame)) if caller_frame else ""
        jar_html = ("\n<strong>Related JAR(s):</strong> <strong style='color: red;'>%s</strong>" % _esc(", ".join(jars))) if jars else ""
        rule.message = (
            "Detected <strong>binary API incompatibility (%s)</strong> in <strong>$LOG_FILENAME$</strong>:\n"
            "<code>%s</code>%s%s\n\n"
            "<strong>Fix:</strong> Align the versions of the calling mod and its dependency/library."
            % (_esc(exc_type.rsplit(".", 1)[-1]), _esc(exc_detail), caller_html, jar_html)
        )
    return True


# ---------------------------------------------------------------------------
# 18. 数据包 / 配方 / 标签加载失败
# ---------------------------------------------------------------------------
_DATAPACK_ERR_PATTERNS = (
    "Errors in currently selected datapacks prevented the world from loading",
    "Failed to load datapacks, can't proceed with server load",
    "Couldn't load tag ",
    "Parsing error loading recipe ",
)


def _match_datapack_error(rule, log, ctx):
    text = _text(log)
    if not any(rule.mark_text(text, pattern) for pattern in _DATAPACK_ERR_PATTERNS):
        return False
    lines = _lines(log)
    hits = [l.strip() for l in lines if any(p in l for p in _DATAPACK_ERR_PATTERNS)][:6]
    if not hits:
        return False
    # 仅有一条孤立的 Parsing error loading recipe 不必报高优，但命中整句世界加载阻断或 >=3 条配方/标签错时报告
    is_fatal = any("datapacks prevented" in h or "Failed to load datapacks" in h for h in hits)
    if not is_fatal and len(hits) < 3:
        return False
    snippet = _fmt_snippet(hits, max_lines=5)
    if _zh():
        rule.message = (
            "在 <strong>$LOG_FILENAME$</strong> 中检测到<strong>数据包（Datapack）/ 配方 / 标签加载失败</strong>：\n%s\n\n"
            "<strong>常见原因与解决：</strong>\n"
            "1) 迁移存档时移除了某个模组，但存档的 <code>datapacks/</code> 或 KubeJS/CraftTweaker 脚本仍引用了旧模组的物品/方块 ID；\n"
            "2) 两个世界生成或配方修改模组互相覆盖导致标签解析失败；\n"
            "3) 检查存档的 <code>datapacks</code> 目录、KubeJS 脚本，或在安全模式下核对具体缺失的命名空间。"
            % snippet
        )
    else:
        rule.message = (
            "Detected <strong>datapack / recipe / tag loading errors</strong> in <strong>$LOG_FILENAME$</strong>:\n%s\n\n"
            "<strong>Fix:</strong> Check for removed mods still referenced by datapacks/scripts or conflicting worldgen datapacks."
            % snippet
        )
    return True


# ---------------------------------------------------------------------------
# 19. 端口被占用（服务端 / 局域网）
# ---------------------------------------------------------------------------
def _match_port_in_use(rule, log, ctx):
    text = _text(log)
    if not (rule.mark_text(text, "FAILED TO BIND TO PORT")
            or rule.mark_text(text, "java.net.BindException: Address already in use")):
        return False
    if _zh():
        rule.message = (
            "在 <strong>$LOG_FILENAME$</strong> 中检测到<strong>网络端口已被占用（FAILED TO BIND TO PORT）</strong>。\n\n"
            "<strong>解决方案：</strong>\n"
            "1) 检查是否已有另一个 Minecraft 服务端仍在后台运行（可在任务管理器结束残留 <code>java.exe</code>）；\n"
            "2) 在 <code>server.properties</code> 中更换 <code>server-port</code>（如改为 25566），并确保 <code>server-ip</code> 留空。"
        )
    else:
        rule.message = (
            "Detected <strong>port already in use (FAILED TO BIND TO PORT)</strong> in <strong>$LOG_FILENAME$</strong>.\n\n"
            "<strong>Fix:</strong> Stop any existing server process or change <code>server-port</code> in <code>server.properties</code>."
        )
    return True


# ---------------------------------------------------------------------------
# 20. SSL / TLS 证书握手失败（旧 Java 8 常见）
# ---------------------------------------------------------------------------
_SSL_PATTERNS = (
    "PKIX path building failed",
    "unable to find valid certification path to requested target",
    "SSLHandshakeException",
)


def _match_ssl_error(rule, log, ctx):
    text = _text(log)
    hit = next((p for p in _SSL_PATTERNS if rule.mark_text(text, p)), None)
    if not hit:
        return False
    if _zh():
        rule.message = (
            "在 <strong>$LOG_FILENAME$</strong> 中检测到 <strong>SSL/TLS 证书校验失败（<code>%s</code>）</strong>。\n\n"
            "<strong>常见原因与解决：</strong>\n"
            "1) 使用了过旧的 Java 8（如 8u51 等早期版本），缺少现代根证书 → 请升级至最新 Java 8（8u401+，如 Adoptium Temurin）；\n"
            "2) 本机系统日期/时间不正确，或开启了代理/抓包/校园网认证劫持了 HTTPS 流量。"
            % _esc(hit)
        )
    else:
        rule.message = (
            "Detected an <strong>SSL/TLS certificate validation failure (<code>%s</code>)</strong> in <strong>$LOG_FILENAME$</strong>.\n\n"
            "<strong>Fix:</strong> Update Java (especially outdated Java 8 builds), check system clock, and inspect proxy/HTTPS interception."
            % _esc(hit)
        )
    return True


# ---------------------------------------------------------------------------
# 21. 权限不足 / 杀毒软件拦截（AccessDeniedException）
# ---------------------------------------------------------------------------
_ACCESS_DENIED_RE = re.compile(
    r"(java\.nio\.file\.AccessDeniedException:\s*[^\r\n]+|java\.io\.FileNotFoundException:[^\r\n]+\(Access is denied\))"
)


def _match_access_denied(rule, log, ctx):
    m = _ACCESS_DENIED_RE.search(_text(log))
    if not rule.mark_match(m):
        return False
    err = m.group(1).strip()
    if _zh():
        rule.message = (
            "在 <strong>$LOG_FILENAME$</strong> 中检测到<strong>文件访问权限被拒绝</strong>：\n"
            "<code>%s</code>\n\n"
            "<strong>解决方案：</strong>\n"
            "1) 避免把游戏目录放在 <code>C:\\Program Files</code> 等受系统保护的路径，或检查文件是否被设成了只读；\n"
            "2) 检查 Windows Defender / 杀毒软件的「受控文件夹访问」或隔离区是否误拦了游戏文件；\n"
            "3) 确认没有其他程序占用该文件。"
            % _esc(err)
        )
    else:
        rule.message = (
            "Detected a <strong>file permission / access denied error</strong> in <strong>$LOG_FILENAME$</strong>:\n"
            "<code>%s</code>\n\n"
            "<strong>Fix:</strong> Move the instance out of protected system directories and check antivirus / Controlled Folder Access."
            % _esc(err)
        )
    return True


# ---------------------------------------------------------------------------
# 22. Forge/NeoForge Mod 事件总线加载异常（含具体出错 modid）
# ---------------------------------------------------------------------------
_EVENT_BUS_RE = re.compile(
    r"Mod\s+([a-z0-9_.\-]+)\s+failed\s+(?:to\s+load|during\s+[\w\s]+)|"
    r"Failed to create mod instance\.\s*ModID:\s*([a-z0-9_.\-]+),\s*class\s+([^\r\n]+)"
)


def _match_mod_event_bus(rule, log, ctx):
    lines = _lines(log)
    mod_id = ""
    cls = ""
    hit_idx = -1
    for i, line in enumerate(lines):
        m = _EVENT_BUS_RE.search(line)
        if rule.mark_match(m, index=i):
            hit_idx = i
            mod_id = m.group(1) or m.group(2) or ""
            cls = (m.group(3) or "").strip()
            break
    if hit_idx < 0 or not mod_id:
        return False
    cause = ""
    for later in lines[hit_idx + 1:hit_idx + 25]:
        if "Caused by:" in later:
            cause = later.split("Caused by:", 1)[1].strip()
    jars = [m.jar_name for m in ctx.mods if (m.mod_id or "").lower() == mod_id.lower()]
    if _zh():
        jar_note = ("（<code>%s</code>）" % _esc(", ".join(jars))) if jars else ""
        cls_note = ("\n<strong>初始化类：</strong><code>%s</code>" % _esc(cls)) if cls else ""
        cause_note = ("\n<strong>根本原因：</strong><code>%s</code>" % _esc(cause)) if cause else ""
        rule.message = (
            "在 <strong>$LOG_FILENAME$</strong> 中，模组 <strong style='color: red;'>%s</strong>%s "
            "在实例化或事件总线初始化阶段抛出异常。%s%s\n\n"
            "<strong>排查建议：</strong>\n"
            "1) 优先更新或重新下载模组 <strong>%s</strong>，核对其前置依赖是否齐全；\n"
            "2) 若根本原因提示配置/文件错误，先尝试重置该模组的配置文件；\n"
            "3) 临时移出该模组验证是否可正常启动。"
            % (_esc(mod_id), jar_note, cls_note, cause_note, _esc(mod_id))
        )
    else:
        jar_note = (" (<code>%s</code>)" % _esc(", ".join(jars))) if jars else ""
        cls_note = ("\n<strong>Class:</strong> <code>%s</code>" % _esc(cls)) if cls else ""
        cause_note = ("\n<strong>Root cause:</strong> <code>%s</code>" % _esc(cause)) if cause else ""
        rule.message = (
            "Mod <strong style='color: red;'>%s</strong>%s failed during mod instantiation / event bus setup in <strong>$LOG_FILENAME$</strong>.%s%s\n\n"
            "<strong>Fix:</strong> Verify dependencies/version of <strong>%s</strong> or temporarily remove it to confirm."
            % (_esc(mod_id), jar_note, cls_note, cause_note, _esc(mod_id))
        )
    return True


# ---------------------------------------------------------------------------
# 23. KubeJS 脚本日志错误（logs/kubejs/*.log）
# ---------------------------------------------------------------------------
def _match_kubejs_script_log(rule, log, ctx):
    if log.type != LogType.KUBE_JS:
        return False
    errs = []
    for i, line in enumerate(_lines(log)):
        if "[ERR" in line or "Error in '" in line or "TypeError:" in line or "ReferenceError:" in line:
            rule.mark_line(i)
            errs.append(line.strip())
    if not errs:
        return False
    snippet = _fmt_snippet(errs[:6], max_lines=6)
    if _zh():
        rule.message = (
            "在 KubeJS 日志 <strong>$LOG_FILENAME$</strong> 中发现 <strong>%d</strong> 条脚本报错（前几条如下）：\n%s\n\n"
            "<strong>排查建议：</strong>\n"
            "1) 若您在整合包中移除/改名了某些模组，KubeJS 脚本里引用它们的配方或事件就会报错；\n"
            "2) 请核对报错中指出的脚本文件名与行号，或补回对应模组。"
            % (len(errs), snippet)
        )
    else:
        rule.message = (
            "Found <strong>%d</strong> script error(s) in KubeJS log <strong>$LOG_FILENAME$</strong>:\n%s\n\n"
            "<strong>Fix:</strong> Inspect the script file/line above (often caused by removing a mod referenced by pack scripts)."
            % (len(errs), snippet)
        )
    return True


# ---------------------------------------------------------------------------
# 24. CraftTweaker 脚本错误（logs/crafttweaker.log）
# ---------------------------------------------------------------------------
def _match_crafttweaker_log(rule, log, ctx):
    if log.type != LogType.CRAFT_TWEAKER:
        return False
    errs = []
    for i, line in enumerate(_lines(log)):
        if "[ERROR]" in line:
            rule.mark_line(i)
            errs.append(line.strip())
    if not errs:
        return False
    snippet = _fmt_snippet(errs[:6], max_lines=6)
    if _zh():
        rule.message = (
            "在 CraftTweaker 日志 <strong>$LOG_FILENAME$</strong> 中发现 <strong>%d</strong> 条脚本错误：\n%s\n\n"
            "<strong>排查建议：</strong>检查 <code>scripts/</code> 目录下对应的 <code>.zs</code> 脚本，常见于增删模组后旧配方引用失效。"
            % (len(errs), snippet)
        )
    else:
        rule.message = (
            "Found <strong>%d</strong> script error(s) in CraftTweaker log <strong>$LOG_FILENAME$</strong>:\n%s\n\n"
            "<strong>Fix:</strong> Inspect the referenced <code>.zs</code> scripts in <code>scripts/</code>."
            % (len(errs), snippet)
        )
    return True


# 强特征诊断：优先使用异常链和加载器明确列出的依赖，不从类名前缀猜模组。
def _diagnosis(rule, evidence, zh, en):
    rule.message = "<strong>$LOG_FILENAME$</strong>\n<code>%s</code>\n%s" % (
        _esc(evidence), zh if _zh() else en)
    return True


_LAUNCH_CLASS = re.compile(
    r"(?:Could not find or load main class|找不到或无法加载主类)\s+"
    r"([a-zA-Z_$][\w$]*(?:[./][\w$]+)+)(?=\s|$)")


def _match_launch_class(rule, log, ctx):
    match = _LAUNCH_CLASS.search(_text(log))
    if not rule.mark_match(match):
        return False
    return _diagnosis(rule, match[1].replace("/", "."),
        "Java 无法加载启动主类。先核对所选游戏版本和加载器，再用启动器修复对应版本的游戏文件与依赖库。"
        "使用自定义启动脚本时，请检查主类名称和 classpath。",
        "Java cannot load the main class. Verify the game and loader profile and repair its game files "
        "and libraries. For a custom launch script, check the main class and classpath.")


_MISSING_CLASS = re.compile(
    r"^(?:Caused by: |Exception message: |Exception in thread \"[^\"]+\" )?"
    r"java\.lang\.(NoClassDefFoundError|ClassNotFoundException): "
    r"([A-Za-z_$][\w$]*(?:[./][\w$]+)+)(?:\s|$)"
)


def _match_missing_class(rule, log, ctx):
    if "NoClassDefFoundError:" not in _text(log) and "ClassNotFoundException:" not in _text(log):
        return False
    lines = _lines(log)
    for i in range(len(lines) - 1, -1, -1):
        line = lines[i].strip()
        m = _MISSING_CLASS.match(line.split("]: ", 1)[-1])
        if not m:
            continue
        header = next((s for s in reversed(lines[max(i - 24, 0):i + 1]) if "]: " in s), "")
        if any(level in header for level in ("/WARN]", "/DEBUG]", "/TRACE]")):
            continue
        frames = []
        for frame in lines[i + 1:i + 25]:
            frame = frame.split("]: ", 1)[-1]
            if not frame.lstrip().startswith("at "):
                break
            frames.append(frame)
        # 可选联动常主动探测 ClassNotFoundException，单独出现不算崩溃。
        if m[1] == "ClassNotFoundException" and not frames and "Caused by:" not in line:
            continue
        name = m[2].replace("/", ".")
        if name.startswith(("java.", "javax.", "jdk.", "sun.")):
            continue
        if m[1] == "ClassNotFoundException" and any(
                "NoClassDefFoundError: " + name in s.replace("/", ".") for s in lines[max(0, i - 60):i]):
            continue  # 外层 NoClassDefFoundError 才有真正的调用方
        rule.mark_line(i, column=lines[i].find(m[0]), pattern=m.re.pattern)
        evidence = m[1] + ": " + name
        mods = extract_stack_mods(frames, limit=1)
        if mods:
            label, frame = mods[0]
            jar = next((m.jar_name for m in ctx.mods if m.mod_id == label), label)
            evidence += ("\n调用位置：" if _zh() else "\nCaller: ") + jar + " · " + frame
        return _diagnosis(rule, evidence,
            "运行时找不到这个类。先核对调用方要求的前置、游戏版本和加载器。调用位置不是缺失库的名字。",
            "Class unavailable at runtime. Check the caller's dependencies, game version and loader. "
            "The caller is not necessarily the missing library.")
    return False


_REQUIREMENT = re.compile(
    r"^(?:Failure message:\s*)?(?:-\s*)?Mod\s+(.{1,100}?)\s+(?:requires|depends on)\s+(.{1,240})$", re.I)


_DEPENDENCY_ROW = re.compile(
    r"Mod ID:\s*'([\w.-]+)',\s*Requested by:\s*'([\w.-]+)',\s*"
    r"Expected range:\s*'([^'\r\n]{1,160})',\s*Actual version:\s*'([^'\r\n]{1,160})'", re.I)


def _match_mod_requirements(rule, log, ctx):
    text = _text(log)
    if not any(m in text for m in ("Failure message:", "ModLoadingException", "Requested by:")):
        return False
    rows = []
    lines = _lines(log)
    for i, line in enumerate(lines):
        if "/DEBUG]" in line or "/TRACE]" in line:
            continue
        dependency = _DEPENDENCY_ROW.search(line)
        if dependency:
            # Forge 依赖表在用户粘贴的局部日志中经常缺失启动器和版本头。
            name, owner, required, actual = dependency.groups()
            row = "%s → %s %s" % (owner, name, required)
            row += ("\n实际版本：" if _zh() else "\nInstalled: ") + actual
        else:
            candidate = line.split("]: ", 1)[-1].split("ModLoadingException: ", 1)[-1].strip()
            match = _REQUIREMENT.match(candidate)
            if not match or not ("Failure message:" in line or "ModLoadingException" in text):
                continue
            row = match[1] + " → " + match[2]
            if i + 1 < len(lines) and lines[i + 1].strip().startswith("Currently,"):
                row += "\n" + lines[i + 1].strip()[:240]
        if row not in rows:
            hit = dependency or match
            rule.mark_line(i, column=lines[i].find(hit[0]), pattern=hit.re.pattern)
            rows.append(row)
        if len(rows) == 6:
            break
    if not rows:
        return False
    return _diagnosis(rule, "\n".join(rows),
        "左侧是提出要求的模组，右侧是所需组件及版本。[MISSING] 表示未安装。先补齐缺失项，再核对版本范围。",
        "Left: requesting mod. Right: required component and version. Check the installed version "
        "and install the matching build.")


def _match_stack_overflow(rule, log, ctx):
    text = _text(log)
    marker = "java.lang.StackOverflowError"
    if not rule.mark_text(text, marker, last=True):
        return False
    calls = Counter()
    for line in text.rsplit(marker, 1)[1][:128 * 1024].splitlines()[1:]:
        if not line.lstrip().startswith("at "):
            break
        method = line.strip()[3:].partition("(")[0]
        calls[method[:180]] += 1
    evidence = [marker]
    for call, count in calls.most_common(3):
        if count >= 3:
            evidence.append("%s × %d" % (call, count))
    return _diagnosis(rule, "\n".join(evidence),
        "调用栈耗尽，不是 Java 堆内存不足。查看反复出现的方法，检查对应模组、脚本或循环引用。",
        "The call stack was exhausted, not the Java heap. Check repeated methods, scripts and circular references.")


def _match_native_link(rule, log, ctx):
    text = _text(log)
    marker = "java.lang.UnsatisfiedLinkError:"
    if not rule.mark_text(text, marker, last=True):
        return False
    detail = text.rsplit(marker, 1)[1].split("\n", 1)[0][:500]
    lib = re.search(r"[\w.-]+\.(?:dll|dylib|so(?:\.\d+)*)\b|no [\w.-]+ in java.library.path", detail, re.I)
    return _diagnosis(rule, marker.rstrip(":") + (" " + lib[0] if lib else ""),
        "系统原生库加载或链接失败。检查 Java 与系统的架构是否一致，再用启动器校验运行库和 natives，"
        "不要单独下载来历不明的 DLL。",
        "Native library link failed. Verify the Java/OS architecture and repair libraries and natives "
        "through the launcher rather than downloading individual binaries.")


# 下列 OOM 不能套用「加大 -Xmx」。只返回命中的诊断短语，不回显启动器命令行。
_MEMORY_ERRORS = {
    "NativeThreadExhausted": (
        r"java\.lang\.OutOfMemoryError: unable to create (?:new )?native thread",
        "系统无法创建线程。检查模组线程池、进程资源限制及系统剩余内存。",
        "The OS could not start another thread. Check thread pools, process limits and available memory."),
    "DirectBufferExhausted": (
        r"java\.lang\.OutOfMemoryError: (?:Direct buffer memory|Cannot reserve \d+ bytes of direct buffer memory)",
        "堆外缓冲区分配失败。检查 MaxDirectMemorySize 和系统可用内存，保留堆外余量。",
        "Direct buffer allocation failed. Check MaxDirectMemorySize and leave memory outside the heap."),
    "MetaspaceExhausted": (
        r"java\.lang\.OutOfMemoryError: (?:Metaspace|Compressed class space)",
        "类元数据空间耗尽。检查是否限制了 MaxMetaspaceSize 或 CompressedClassSpaceSize。",
        "Class metadata space ran out. Check MaxMetaspaceSize and CompressedClassSpaceSize."),
    "HeapReservationFailed": (
        r"Could not reserve enough space for (?:\d+\w* )?object heap|"
        r"Initial heap size set to a larger value than the maximum heap size",
        "JVM 在启动前就无法预留堆空间。检查 -Xms 不高于 -Xmx，核对 Java 位数并降低过高的分配。",
        "The JVM could not reserve the heap at startup. Check -Xms ≤ -Xmx, Java bitness and the heap limit."),
}


def non_heap_oom(text):
    return any(re.search(pattern, text, re.I) for name, (pattern, _, _) in _MEMORY_ERRORS.items()
               if name != "HeapReservationFailed")


def _match_memory_limit(rule, log, ctx):
    pattern, zh, en = _MEMORY_ERRORS[rule.name]
    match = re.search(pattern, _text(log), re.I)
    return rule.mark_match(match) and _diagnosis(rule, match[0], zh, en)


# 扩展规则注册表：[(name, log_types, priority, conflicting, matcher), ...]
EXTENDED_SPECS = (
    ("FabricDependencyError", _LOG_AND_CRASH, 900, (), _match_fabric_dependency),
    ("FabricModEntrypointError", _LOG_AND_CRASH, 650, ("McdaMcdwVsClumps",), _match_fabric_entrypoint),
    ("ClientOnlyModOnServer", _LOG_AND_CRASH, 800, (), _match_client_mod_on_server),
    ("InvalidJvmArgument", _ALL_TEXT_LOGS, 1200, ("HeapReservationFailed",), _match_invalid_jvm_arg),
    ("OpenGLContextCreationFailed", _ALL_TEXT_LOGS, 900, (), _match_opengl_context),
    ("OpenGLOutOfMemory", _LOG_AND_CRASH, 700, (), _match_opengl_oom),
    ("ShaderCompileError", _LOG_AND_CRASH, 600, (), _match_shader_compile),
    ("ConfigTomlCorrupted", _LOG_AND_CRASH, 500, ("ServerConfigCorrupted",), _match_toml_corrupted),
    ("ConfigJsonCorrupted", _LOG_AND_CRASH, 450, (), _match_json_corrupted),
    ("WorldDataCorrupted", _LOG_AND_CRASH, 750, (), _match_world_corrupted),
    ("SessionLockConflict", _LOG_AND_CRASH, 850, (), _match_session_lock),
    ("ServerTickWatchdog", _LOG_AND_CRASH, 550, ("ModernFixWatchDog",), _match_server_watchdog),
    ("ErroringEntityOrBlockEntity", (LogType.CRASH_REPORT,), 400, (), _match_erroring_entity),
    ("PacketCodecOrNetworkError", _LOG_AND_CRASH + (LogType.DISCONNECT_CLIENT,), 500, (), _match_packet_network_error),
    ("ModRegistryMismatch", _LOG_AND_CRASH + (LogType.DISCONNECT_CLIENT,), 600, (), _match_registry_mismatch),
    ("MixinTargetNotFound", _LOG_AND_CRASH, 100, ("MixinApply",), _match_mixin_fallback),
    ("NoSuchMethodOrFieldError", _LOG_AND_CRASH, 350, ("Create6Addons", "AzureLibAddons", "EpicFightAddons"), _match_binary_incompat),
    ("DatapackOrRecipeError", _LOG_AND_CRASH, 300, ("KubeJSDataPack",), _match_datapack_error),
    ("PortAlreadyInUse", _ALL_TEXT_LOGS, 950, (), _match_port_in_use),
    ("SslOrAuthCertificateError", _ALL_TEXT_LOGS, 500, (), _match_ssl_error),
    ("AccessDeniedOrAntivirus", _ALL_TEXT_LOGS, 550, ("UsedByAnotherProcess",), _match_access_denied),
    ("ModEventBusError", _LOG_AND_CRASH, 250, ("FabricModEntrypointError", "MissingUnsupportedDependencies", "FabricDependencyError"), _match_mod_event_bus),
    ("KubeJsScriptError", (LogType.KUBE_JS,), 200, (), _match_kubejs_script_log),
    ("CraftTweakerScriptError", (LogType.CRAFT_TWEAKER,), 200, (), _match_crafttweaker_log),
    ("MissingLaunchClass", _ALL_TEXT_LOGS, 1100, ("UnsupportedClassVersion",), _match_launch_class),
    ("MissingRuntimeClass", _ALL_TEXT_LOGS, 850, (
        "MissingLaunchClass", "UnsupportedClassVersion",
        "MixinApply", "FabricDependencyError", "MissingUnsupportedDependencies", "ModRequirements",
        "ClientOnlyModOnServer", "Create6Addons", "AzureLibAddons", "EpicFightAddons",
    ), _match_missing_class),
    ("ModRequirements", _LOG_AND_CRASH, 950, ("MissingUnsupportedDependencies", "FabricDependencyError"), _match_mod_requirements),
    ("StackOverflow", _ALL_TEXT_LOGS, 850, (), _match_stack_overflow),
    ("NativeLibraryLink", _ALL_TEXT_LOGS, 900, ("JnaPermissionIssue",), _match_native_link),
    *((name, _ALL_TEXT_LOGS, 1100, (), _match_memory_limit) for name in _MEMORY_ERRORS),
)

EXTENDED_OVERRIDES = {name: fn for name, _lt, _p, _c, fn in EXTENDED_SPECS}
