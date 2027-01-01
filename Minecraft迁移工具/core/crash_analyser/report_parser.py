# -*- coding: utf-8 -*-
# core/crash_analyser/report_parser.py
"""通用 Minecraft 崩溃报告 / 日志异常解析器（离线兜底 + 结构化摘要）。

为什么需要它：
    catalog.json 里的 55 条移植规则全部是「特定已知坑」（如 OptiFine、nvoglv64.dll、
    Create 6 + Railways、OOM 等）。真实的 crash-reports/crash-*.txt 绝大多数是模组运行期
    崩溃（例如 Rendering Block Entity、Ticking entity、Mod loading error、某个 jar 的
    NullPointerException / ConcurrentModificationException / IllegalStateException），
    它们不在那 55 条特定规则里 —— 上游原版靠在线 Codex 补这部分，离线移植后就会出现
    「明明有 5 份写得清清楚楚的崩溃报告，界面却报 0 条命中」。

本模块纯离线解析崩溃报告与日志的结构化信息，为每份真正的崩溃报告（或含未捕获异常的日志）
产出可读的中英文诊断摘要：
    * 崩溃阶段（Description:，附常见阶段中文解释）
    * 主异常 + 最深层根本异常（Caused by:）及常见异常类型说明
    * 加载失败模组（-- MOD <id> --：Mod File / Failure message / Exception）
    * 嫌疑模组（-- Head -- 的 Suspected Mod(s)，含 Mixin 注入目标；以及从堆栈 jar/包名反推的业务模组）
    * 出错实体 / 方块实体（-- Entity being ticked -- / -- Block Entity Details --）
    * 关键线索（Embeddium tainted 模组提示、Sinytra Connector 在场、已加载光影等）
    * 运行环境摘要（MC 版本 / 加载器 / Java / 显卡 / 内存）

约束：
    * 不碰 UI / 不 import Qt / 不联网；
    * 所有来自日志的原文经过 html.escape，直接兼容 QLabel RichText。
"""

import html
import re
from dataclasses import dataclass, field
from urllib.parse import unquote

from .logs import LogType

_TIME_RE = re.compile(r"^Time:\s*(.+)$")
_DESC_RE = re.compile(r"^Description:\s*(.+)$")
_EXC_LINE_RE = re.compile(
    r"^(?:Caused by:\s*)?([A-Za-z0-9_$.]+(?:Exception|Error|Throwable))(?::\s*(.*))?$"
)
# Java 9+ 的堆栈可能带模块/类加载器前缀，如 TRANSFORMER/foo@1.2/ 或 knot//。
_STACK_AT_RE = re.compile(r"^\s*at\s+(?:[^\s(]*/)?([A-Za-z0-9_$.<>]+)\(([^)]*)\)\s*(.*)$")
_JAR_TAG_RE = re.compile(r"~?\[([^:\]]+\.jar)[^\]]*\]")
_TRANSFORMER_MOD_RE = re.compile(r"TRANSFORMER/([a-z0-9_.\-]+)@([^/\s]+)/")
_MOD_SECTION_RE = re.compile(r"^--\s*MOD\s+(.+?)\s*--$")
_EMBEDDIUM_TAINT_RE = re.compile(r"Embeddium instance tainted by mods:\s*\[([^\]]+)\]")
_SHADER_RE = re.compile(r"^\s*Loaded Shaderpack:\s*(.+)$")
_SUSPECT_HEADER_RE = re.compile(
    r"^\t(.+?)\s*\(([^()]+)\)(?:,\s*Version:\s*(.+))?$"
)

# 堆栈帧归因时跳过这些引擎/标准库/常见纯基础设施，免得把原版或纯加载器当成罪魁祸首
_INFRA_JAR_PREFIXES = (
    "client-", "server-", "forge-", "neoforge-", "fmlloader-", "fmlcore-",
    "javafmllanguage-", "lowcodelanguage-", "mclanguage-", "modlauncher-",
    "bootstraplauncher-", "securejarhandler-", "guava-", "gson-", "netty-",
    "lwjgl-", "log4j-", "slf4j-", "asm-", "mixin-", "spongepowered-",
    "fabric-loader-", "intermediary-", "minecraft-",
)
_INFRA_PKG_PREFIXES = (
    "java.", "javax.", "jdk.", "sun.", "com.sun.",
    "net.minecraft.", "com.mojang.", "net.minecraftforge.", "net.neoforged.",
    "net.fabricmc.loader.", "cpw.mods.", "org.spongepowered.",
    "org.lwjgl.", "io.netty.", "com.google.", "org.apache.", "it.unimi.",
)

# 常见崩溃阶段的中英文解读
_DESC_HINTS = {
    "Mod loading error has occurred": (
        "模组加载阶段失败（游戏启动初始化某模组时抛错）",
        "Failed during mod loading / initialization",
    ),
    "Rendering Block Entity": (
        "渲染方块实体时崩溃（常与光影、渲染优化模组如 Oculus/Embeddium/AcceleratedRendering 或特定方块模组冲突有关）",
        "Crashed while rendering a block entity (often a shader / rendering mod or block entity renderer conflict)",
    ),
    "Rendering entity in world": (
        "渲染世界中的实体时崩溃（常与实体渲染、模型/动画或光影渲染模组有关）",
        "Crashed while rendering an entity in world",
    ),
    "Rendering screen": (
        "渲染界面/GUI 时崩溃",
        "Crashed while rendering a GUI screen",
    ),
    "Rendering overlay": (
        "渲染加载界面/HUD 叠层时崩溃",
        "Crashed while rendering a loading overlay or HUD",
    ),
    "Ticking entity": (
        "实体逻辑刻（Tick）崩溃（特定生物/投射物等实体在世界更新时出错，删除/清理该实体或排查对应模组可缓解）",
        "Crashed while ticking an entity (a specific mob/projectile errored during world update)",
    ),
    "Ticking block entity": (
        "方块实体逻辑刻（Tick）崩溃（某个机器/功能方块每刻更新时报错）",
        "Crashed while ticking a block entity",
    ),
    "Ticking player": (
        "玩家实体更新（Tick）时崩溃",
        "Crashed while ticking a player",
    ),
    "Ticking memory connection": (
        "本地单人/局域网网络数据包处理时崩溃",
        "Crashed while handling an integrated server network packet",
    ),
    "Unexpected error": (
        "客户端主循环发生未预期异常",
        "Unexpected error in the client main loop",
    ),
    "Initializing game": (
        "游戏客户端初始化阶段崩溃",
        "Crashed during game initialization",
    ),
    "Exception in server tick loop": (
        "服务端主循环崩溃",
        "Exception in the server tick loop",
    ),
    "Watching Server": (
        "服务端单刻耗时过长，触发看门狗超时强制崩溃",
        "Server tick watchdog timeout (a single tick took too long)",
    ),
    "Exception generating new chunk": (
        "生成新区块/世界地形时崩溃（常与地形/生物群系/结构生成模组或世界数据包冲突有关）",
        "Crashed while generating a new chunk (usually a worldgen/biome/structure mod or datapack issue)",
    ),
    "Loading world": (
        "加载世界存档时崩溃（检查损坏的 level.dat、数据包或刚移除的模组）",
        "Crashed while loading the world save",
    ),
    "Saving world": (
        "保存世界数据时崩溃（检查磁盘空间、文件权限或损坏实体/方块实体）",
        "Crashed while saving world data",
    ),
    "Registering texture": (
        "注册纹理/图集时崩溃（常与损坏资源包、高分辨率材质或显存不足有关）",
        "Crashed while stitching/registering textures (check resource packs or VRAM)",
    ),
    "Tesselating block in world": (
        "网格化渲染世界中的方块模型时崩溃（常见于损坏的方块模型、资源包或 Sodium/Embeddium 与渲染模组冲突）",
        "Crashed while tessellating a block model in world (check block mod / resource pack / Sodium/Embeddium)",
    ),
    "Tesselating block model": (
        "渲染方块模型时崩溃（检查该方块的模组、材质包或 CTM/渲染优化模组）",
        "Crashed while tessellating a block model",
    ),
    "Rendering item": (
        "渲染物品图标/3D 模型时崩溃（常见于模组自定义物品渲染器或光影/优化冲突）",
        "Crashed while rendering an item model",
    ),
    "MouseClicked event handler": (
        "点击界面按钮或槽位处理事件时崩溃",
        "Crashed inside a GUI MouseClicked event handler",
    ),
    "KeyPressed event handler": (
        "按键事件处理时崩溃（检查对应快捷键所属模组）",
        "Crashed inside a KeyPressed event handler",
    ),
    "Updating screen events": (
        "更新界面事件时崩溃",
        "Crashed while updating GUI screen events",
    ),
    "Colliding entity with block": (
        "实体与方块碰撞检测时崩溃",
        "Crashed during entity-block collision",
    ),
    "Exception ticking world": (
        "世界刻更新（Ticking world）时崩溃",
        "Crashed while ticking a world",
    ),
}

# 常见异常类型的简明排查建议
_EXC_HINTS = {
    "NullPointerException": (
        "空指针异常：模组代码访问了未初始化或已被其他模组改空的对象，优先排查下方嫌疑模组及其联动版本。",
        "NullPointerException: mod code accessed a missing/null object; check the suspected mods and their versions.",
    ),
    "ConcurrentModificationException": (
        "并发修改异常：多线程或嵌套回调同时修改同一集合（常与多线程加载/优化模组冲突，重启或更新出错模组排查）。",
        "ConcurrentModificationException: a collection was modified concurrently (often a threading/optimization mod conflict).",
    ),
    "IllegalStateException": (
        "非法状态异常：前置状态未准备好就被调用（渲染里的 BufferBuilder not started 常见于光影/渲染加速模组与特定模组冲突）。",
        "IllegalStateException: called in an invalid state (e.g. BufferBuilder not started often indicates a rendering/shader mod conflict).",
    ),
    "NoSuchMethodError": (
        "缺少方法（二进制不兼容）：通常是模组与前置库或加载器版本不匹配，请核对嫌疑模组及其前置依赖版本。",
        "NoSuchMethodError (binary incompatibility): usually a version mismatch between a mod and its library/loader.",
    ),
    "NoSuchFieldError": (
        "缺少字段（二进制不兼容）：通常是模组版本与 MC / 前置库版本不匹配。",
        "NoSuchFieldError (binary incompatibility): usually a version mismatch with MC or a dependency.",
    ),
    "NoClassDefFoundError": (
        "运行期找不到类：缺少必需的前置依赖模组，或前置库版本过旧/过新。",
        "NoClassDefFoundError: a required dependency mod is missing or on an incompatible version.",
    ),
    "ClassNotFoundException": (
        "类未找到：缺少前置依赖模组，或错装了不匹配加载器/MC 版本的模组。",
        "ClassNotFoundException: missing dependency or wrong loader/MC build.",
    ),
    "ClassCastException": (
        "类型转换失败：常见于两个模组混入/替换了同一个原版类导致不兼容。",
        "ClassCastException: often caused by two mods conflicting over the same vanilla class.",
    ),
    "StackOverflowError": (
        "栈溢出：出现无限递归（常见于两个模组的事件监听或 Mixin 互相循环调用）。",
        "StackOverflowError: infinite recursion (often cyclic Mixin or event hooks between two mods).",
    ),
    "IndexOutOfBoundsException": (
        "数组/列表下标越界：通常是容器槽位、注册表或数据结构被其他模组修改导致长度不一致。",
        "IndexOutOfBoundsException: mismatched array/list size, often from conflicting GUI/inventory or registry changes.",
    ),
    "ArrayIndexOutOfBoundsException": (
        "数组下标越界：常见于方块状态、调色板、纹理或槽位索引越界。",
        "ArrayIndexOutOfBoundsException: index exceeded array bounds (block states, palettes, or inventory slots).",
    ),
    "IllegalArgumentException": (
        "非法参数异常：传入了不符合约束的参数（例如无效的 ID、超出范围的数值或缺失的方块属性）。",
        "IllegalArgumentException: invalid parameter passed (e.g. missing block property, invalid ID or out-of-range value).",
    ),
    "IncompatibleClassChangeError": (
        "类结构不兼容：模组与前置库或加载器的二进制版本不匹配，请同步更新/降级对应前置库。",
        "IncompatibleClassChangeError: binary mismatch between a mod and its library/loader.",
    ),
    "AbstractMethodError": (
        "抽象方法未实现（二进制不兼容）：模组针对旧版或新版 API 编译，与当前前置库版本不一致。",
        "AbstractMethodError: mod was compiled against a different version of its library/API.",
    ),
    "VerifyError": (
        "字节码校验失败：通常是 Mixin/ASM 转换把类改坏，或两个核心模组改写同一方法造成冲突。",
        "VerifyError: bytecode verification failed, usually due to conflicting Mixin/ASM transformers.",
    ),
    "BootstrapMethodError": (
        "Lambda/动态调用引导失败：通常是缺少前置类、接口版本不匹配或 Java 版本问题。",
        "BootstrapMethodError: often caused by missing classes, API version mismatch, or wrong Java version.",
    ),
    "CompletionException": (
        "异步任务异常：并发加载/并行区块任务内部抛出错误，请重点看下方的「根本原因 (Caused by)」。",
        "CompletionException: an async worker failed; check the underlying Root cause (Caused by) below.",
    ),
}


@dataclass
class SuspectedMod:
    name: str
    mod_id: str = ""
    version: str = ""
    mixin_class: str = ""
    target: str = ""
    frame: str = ""


@dataclass
class FailedMod:
    mod_id: str
    mod_file: str = ""
    version: str = ""
    failure_message: str = ""
    exception: str = ""


@dataclass
class CrashReportSummary:
    file_name: str
    time: str = ""
    description: str = ""
    exception: str = ""
    root_cause: str = ""
    thread: str = ""
    suspected_mods: list = field(default_factory=list)
    failed_mods: list = field(default_factory=list)
    stack_mods: list = field(default_factory=list)       # [(jar_or_mod, frame_summary)]
    mixin_hints: list = field(default_factory=list)      # 从堆栈里的 handler$/redirect$/modify$ 识别的 Mixin 方法
    entity_info: list = field(default_factory=list)
    block_entity_info: list = field(default_factory=list)
    block_info: list = field(default_factory=list)
    screen_info: list = field(default_factory=list)
    embeddium_tainted: list = field(default_factory=list)
    connector_present: bool = False
    shaderpack: str = ""
    mc_version: str = ""
    loader: str = ""
    java_version: str = ""
    gpu: str = ""
    memory: str = ""
    exception_index: int | None = None

    @property
    def is_meaningful(self):
        return bool(
            self.description
            or self.failed_mods
            or self.suspected_mods
            or self.stack_mods
            or self.mixin_hints
            or self.entity_info
            or self.block_entity_info
            or self.block_info
            or self.screen_info
            or self.exception
        )

    @property
    def has_rich_structure(self):
        """是否具备具体结构化线索（而不只是单行异常名）；用于避免给已被特定规则解释的简单日志出重复卡片。"""
        return bool(
            self.description
            or self.failed_mods
            or self.suspected_mods
            or self.stack_mods
            or self.mixin_hints
            or self.entity_info
            or self.block_entity_info
            or self.block_info
            or self.screen_info
        )


def _esc(text):
    return html.escape(str(text or ""), quote=False)


def _split_sections(lines):
    """分割报告并保留每段正文在样本中的起始行。"""
    sections = []
    cur_title = None
    cur_lines = []
    start = 0
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("-- ") and s.endswith(" --") and len(s) > 6:
            if cur_title is not None:
                sections.append((cur_title, cur_lines, start))
            start = i + 1
            cur_title = s[3:-3].strip()
            cur_lines = []
        elif cur_title is not None:
            cur_lines.append(line)
    if cur_title is not None:
        sections.append((cur_title, cur_lines, start))
    return sections


def _parse_suspected_mods(head_lines):
    """解析 Forge/Spark/CrashAssistant/Fabric 写入的 Suspected Mod(s) 段落。"""
    results = []
    in_suspects = False
    current = None
    for line in head_lines:
        stripped = line.strip()
        if stripped.startswith("Suspected Mod:") or stripped.startswith("Suspected Mods:"):
            in_suspects = True
            # 某些报告写在一行：Suspected Mods: None / Suspected Mod: foo
            tail = stripped.split(":", 1)[1].strip()
            if tail and tail.lower() not in ("none", "unknown"):
                results.append(SuspectedMod(name=tail))
            continue
        if not in_suspects:
            continue
        if stripped.startswith("Stacktrace:") or stripped.startswith("Details:"):
            break
        if not stripped:
            continue
        if line.startswith("\t\t"):
            if current is None:
                continue
            if stripped.startswith("Mixin class:"):
                current.mixin_class = stripped.split(":", 1)[1].strip()
            elif stripped.startswith("Target:"):
                current.target = stripped.split(":", 1)[1].strip()
            elif stripped.startswith("at ") and not current.frame:
                current.frame = stripped[3:].strip()
            continue
        if line.startswith("\t"):
            m = _SUSPECT_HEADER_RE.match(line)
            if m:
                current = SuspectedMod(
                    name=m.group(1).strip(),
                    mod_id=m.group(2).strip(),
                    version=(m.group(3) or "").strip(),
                )
                results.append(current)
            elif stripped.lower() not in ("none", "unknown"):
                current = SuspectedMod(name=stripped)
                results.append(current)
            continue
        # 顶格的新字段说明 Suspected 段落结束
        break
    return results


def _parse_failed_mod(mod_label, sec_lines):
    """解析 `-- MOD <id> --` 区段（Forge/NeoForge Mod Loading Error 报告专用）。"""
    fm = FailedMod(mod_id=mod_label)
    for i, line in enumerate(sec_lines):
        s = line.strip()
        if s.startswith("Mod File:"):
            raw = s.split(":", 1)[1].strip()
            # 只保留文件名（/C:/.../mods/embeddium-0.3.31.jar → embeddium-0.3.31.jar）
            fm.mod_file = raw.replace("\\", "/").rsplit("/", 1)[-1]
        elif s.startswith("Mod Version:"):
            fm.version = s.split(":", 1)[1].strip()
        elif s.startswith("Failure message:"):
            msg = s.split(":", 1)[1].strip()
            if i + 1 < len(sec_lines) and sec_lines[i + 1].startswith("\t\t"):
                detail = sec_lines[i + 1].strip()
                if detail and not detail.startswith("Mod "):
                    msg = (msg + " | " + detail) if msg else detail
            fm.failure_message = msg
        elif s.startswith("Exception message:"):
            fm.exception = s.split(":", 1)[1].strip()
    return fm


def _is_infra_jar(jar_name):
    low = jar_name.lower()
    return any(low.startswith(p) for p in _INFRA_JAR_PREFIXES)


def _is_infra_class(cls_method):
    return any(cls_method.startswith(p) for p in _INFRA_PKG_PREFIXES)


_MIXIN_INJECTED_METHOD_RE = re.compile(
    r"\b(?:handler|redirect|modify\w*|wrap\w*|overwrite)\$[a-z0-9]{3,6}\$([a-z0-9_.\-]+)\$([A-Za-z0-9_]+)"
)


def _extract_mixin_hints(lines, limit=4):
    """从 Sponge Mixin 改写后的方法名（如 handler$zje000$oculus$onRender）直接捞出注入模组 ID。"""
    found = []
    seen = set()
    for line in lines:
        if "$" not in line:
            continue
        m = _MIXIN_INJECTED_METHOD_RE.search(line)
        if not m:
            continue
        mod_id, method = m.group(1), m.group(2)
        key = (mod_id.lower(), method.lower())
        if key in seen:
            continue
        seen.add(key)
        found.append((mod_id, method))
        if len(found) >= limit:
            break
    return found


def extract_stack_mods(lines, limit=5):
    """从异常堆栈里捞出最靠前的非原版/非框架模组 jar 与调用帧。"""
    found = []
    seen = set()
    for line in lines:
        if not line.lstrip().startswith("at "):
            continue
        m = _STACK_AT_RE.match(line)
        if not m:
            continue
        method_fqn, source_loc, tail = m.group(1), m.group(2), m.group(3)
        if _is_infra_class(method_fqn):
            continue
        jar_hit = _JAR_TAG_RE.search(tail)
        jar_name = unquote(jar_hit.group(1)) if jar_hit else ""
        if jar_name and _is_infra_jar(jar_name):
            continue
        mod_hit = _TRANSFORMER_MOD_RE.search(line)
        label = jar_name or (mod_hit.group(1) if mod_hit else method_fqn.rsplit(".", 2)[0])
        key = label.lower()
        if key in seen:
            continue
        seen.add(key)
        short_method = ".".join(method_fqn.split(".")[-2:])
        frame = "%s(%s)" % (short_method, source_loc)
        found.append((label, frame))
        if len(found) >= limit:
            break
    return found


def _extract_exceptions(lines):
    """从崩溃报告头部（或整段堆栈）提取主异常与最深层 Caused by。"""
    primary = ""
    root_cause = ""
    index = None
    for i, line in enumerate(lines):
        s = line.strip()
        if not s:
            continue
        if s.startswith("A detailed walkthrough"):
            break
        if s.startswith("Caused by:"):
            root_cause = s[len("Caused by:"):].strip()
            index = i
            continue
        if not primary and _EXC_LINE_RE.match(s):
            primary = s
            if not root_cause:
                index = i
    return primary, root_cause, index


def _parse_system_details(sec_lines, summary):
    gpus = []
    for line in sec_lines:
        s = line.strip()
        if s.startswith("Minecraft Version:") and not summary.mc_version:
            summary.mc_version = s.split(":", 1)[1].strip()
        elif s.startswith("Java Version:") and not summary.java_version:
            summary.java_version = s.split(":", 1)[1].strip()
        elif s.startswith("Memory:") and not summary.memory:
            summary.memory = s.split(":", 1)[1].strip()
        elif s.startswith("Loaded Shaderpack:") and not summary.shaderpack:
            pack = s.split(":", 1)[1].strip()
            if pack.lower() not in ("(off)", "off", "none", ""):
                summary.shaderpack = pack
        elif s.startswith("Graphics card #") and " name:" in s:
            gpu_name = s.split(" name:", 1)[1].strip()
            if gpu_name and "virtual" not in gpu_name.lower():
                gpus.append(gpu_name)
        elif s.startswith("Sinytra Connector:"):
            summary.connector_present = True
        elif not summary.loader:
            if s.startswith("ModLauncher:") or "minecraftforge" in s.lower() or "forge-" in s.lower():
                summary.loader = "Forge"
            elif "neoforge" in s.lower():
                summary.loader = "NeoForge"
            elif "fabricloader" in s.lower() or "fabric loader" in s.lower():
                summary.loader = "Fabric"
    if gpus:
        summary.gpu = gpus[0]


def parse_crash_report(log):
    """解析一份 CRASH_REPORT（或含 Crash Report 头的文本），返回 CrashReportSummary。"""
    lines = log.reader.get_all_lines_list()
    summary = CrashReportSummary(file_name=log.file_name)

    # 扫描头部（到 -- Head -- 或前 120 行）
    head_slice = lines[:120]
    for line in head_slice:
        s = line.strip()
        if not summary.time:
            m = _TIME_RE.match(s)
            if m:
                summary.time = m.group(1).strip()
        if not summary.description:
            m = _DESC_RE.match(s)
            if m:
                summary.description = m.group(1).strip()
        if "SINYTRA CONNECTOR IS PRESENT" in s:
            summary.connector_present = True
        tm = _EMBEDDIUM_TAINT_RE.search(s)
        if tm and not summary.embeddium_tainted:
            summary.embeddium_tainted = [x.strip() for x in tm.group(1).split(",") if x.strip()]

    primary, root_cause, summary.exception_index = _extract_exceptions(lines[:200])
    summary.exception = primary
    summary.root_cause = root_cause

    sections = _split_sections(lines)
    head_section_lines = []
    for title, sec_lines, start in sections:
        if title == "Head":
            head_section_lines = sec_lines
            for sl in sec_lines:
                st = sl.strip()
                if st.startswith("Thread:") and not summary.thread:
                    summary.thread = st.split(":", 1)[1].strip()
            summary.suspected_mods = _parse_suspected_mods(sec_lines)
        elif _MOD_SECTION_RE.match("-- %s --" % title):
            mod_label = title[4:].strip() if title.upper().startswith("MOD ") else title
            fm = _parse_failed_mod(mod_label, sec_lines)
            summary.failed_mods.append(fm)
            # MOD 节里往往有真正的 Caused by 堆栈
            sub_p, sub_r, index = _extract_exceptions(sec_lines)
            if sub_r and not summary.root_cause:
                summary.root_cause = sub_r
                summary.exception_index = start + index
            elif sub_p and not summary.root_cause and summary.exception.startswith("java.lang.Exception: Mod Loading has failed"):
                summary.root_cause = sub_p
                summary.exception_index = start + index
        elif title in ("Entity being ticked", "Entity being rendered"):
            for sl in sec_lines:
                st = sl.strip()
                if st.startswith(("Entity Type:", "Entity Name:", "Entity's Exact location:")):
                    summary.entity_info.append(st)
        elif title == "Block Entity Details":
            for sl in sec_lines:
                st = sl.strip()
                if st.startswith(("Name:", "Block:", "Block location:")):
                    summary.block_entity_info.append(st)
        elif title in ("Block being tesselated", "Block being ticked", "Block being rendered"):
            for sl in sec_lines:
                st = sl.strip()
                if st.startswith(("Block:", "Block location:")):
                    summary.block_info.append(st)
        elif title in ("Affected screen", "Affected level"):
            for sl in sec_lines:
                st = sl.strip()
                if st.startswith(("Screen name:", "Level name:", "All players:")):
                    summary.screen_info.append(st)
        elif title == "System Details":
            _parse_system_details(sec_lines, summary)

    # 堆栈归因：先扫顶层异常堆栈，再补 Head 堆栈；同步抽取 Mixin 注入方法线索
    stack_region = lines[:140] + head_section_lines[:100]
    summary.stack_mods = extract_stack_mods(stack_region)
    summary.mixin_hints = _extract_mixin_hints(stack_region)

    # 如果 System Details 没标出 loader，但堆栈里有 forge-x.y.z jar，顺手识别
    if not summary.loader:
        for line in lines[:80]:
            if "forge-" in line.lower() and "neoforge" not in line.lower():
                summary.loader = "Forge"
                break
            if "neoforge-" in line.lower():
                summary.loader = "NeoForge"
                break
            if "fabric-loader" in line.lower():
                summary.loader = "Fabric"
                break

    return summary


def parse_log_exception(log):
    """兜底解析普通 latest.log：若找不到崩溃报告，至少捞出最后一条未捕获异常/FATAL/ERROR 堆栈。"""
    lines = log.reader.get_all_lines_list()
    # 先看它是不是其实是一份崩溃报告正文
    if any("---- Minecraft Crash Report ----" in l for l in lines[:20]):
        return parse_crash_report(log)

    summary = CrashReportSummary(file_name=log.file_name)
    tail = lines[-800:]
    # 按堆栈组装异常链。日志里可能先有一次可恢复的错误，不能把后一次的
    # Caused by 拼到它上面。最深层原因的模组优先于外层调度/包装调用。
    chain = []
    last = []
    warning = False
    for i, line in enumerate(tail):
        if "]: " in line:
            warning = any(level in line for level in ("/WARN]", "/DEBUG]", "/TRACE]"))
        if warning:
            chain = []
            continue
        candidate = line.strip().split("]: ", 1)[-1].strip()
        if candidate.startswith('Exception in thread "'):
            candidate = candidate.partition('" ')[2]
        if _EXC_LINE_RE.match(candidate):
            caused = candidate.startswith("Caused by:")
            if not caused:
                chain = []
            chain.append((i, candidate.removeprefix("Caused by:").strip()))
            if caused and last and chain[0] == last[0]:
                # 最深的 Caused by 可能恰好是终行，外层已有堆栈证据。
                last = chain[:]
        elif chain and candidate.startswith(("at ", "... ")):
            last = chain[:]
        elif candidate and not candidate.startswith(("Suppressed:", "Wrapped by:")):
            chain = []
    if last:
        summary.exception = last[0][1]
        summary.exception_index = len(lines) - len(tail) + last[-1][0]
        if len(last) > 1:
            summary.root_cause = last[-1][1]
        frames = []
        for start, _ in reversed(last):
            for line in tail[start + 1:start + 81]:
                line = line.split("]: ", 1)[-1]
                if not line.lstrip().startswith("at "):
                    break
                frames.append(line)
        summary.stack_mods = extract_stack_mods(frames)
        summary.mixin_hints = _extract_mixin_hints(frames)
    return summary


def parse_hs_err_summary(log, language="zh"):
    """为未被 15 条特定 hs_err 规则命中的未知原生崩溃生成可读摘要（信号 / Problematic frame / Java / 内存）。"""
    zh = (language != "en")
    lines = log.reader.get_all_lines_list()
    signal_line = ""
    frame_line = ""
    jre_line = ""
    mem_line = ""
    java_frames = []
    in_java_frames = False
    for i, line in enumerate(lines[:400]):
        s = line.strip()
        if not signal_line and s.startswith("#") and any(
            sig in s for sig in ("EXCEPTION_ACCESS_VIOLATION", "SIGSEGV", "SIGABRT", "SIGBUS", "EXCEPTION_STACK_OVERFLOW", "EXCEPTION_ILLEGAL_INSTRUCTION")
        ):
            signal_line = s.lstrip("#").strip()
        elif not frame_line and s.startswith("# Problematic frame:"):
            if i + 1 < len(lines):
                frame_line = lines[i + 1].lstrip("#").strip()
        elif not jre_line and s.startswith("# JRE version:"):
            jre_line = s.split(":", 1)[1].strip()
        elif not mem_line and s.startswith("Memory:"):
            mem_line = s
        elif s.startswith("Java frames:"):
            in_java_frames = True
            continue
        elif in_java_frames:
            if s.startswith("j ") or s.startswith("J "):
                java_frames.append(s)
                if len(java_frames) >= 4:
                    in_java_frames = False
            elif s.startswith("v ") or not s:
                continue
            else:
                in_java_frames = False

    if not (signal_line or frame_line):
        return None

    parts = []
    if signal_line:
        parts.append("<strong>%s：</strong><code>%s</code>" % ("原生崩溃信号" if zh else "Native signal", _esc(signal_line)))
    if frame_line:
        parts.append("<strong>%s：</strong><strong style='color: red;'>%s</strong>" % ("出错帧 (Problematic frame)" if zh else "Problematic frame", _esc(frame_line)))
    if java_frames:
        header = "原生崩溃前最近的 Java 调用帧" if zh else "Top Java frames before native crash"
        parts.append("<strong>%s：</strong>\n%s" % (header, "\n".join("• <code>%s</code>" % _esc(f) for f in java_frames)))
    if jre_line:
        parts.append("<strong>%s：</strong>%s" % ("Java 运行时" if zh else "JRE", _esc(jre_line)))
    if mem_line:
        parts.append("<strong>%s：</strong>%s" % ("系统内存" if zh else "System memory", _esc(mem_line)))

    if zh:
        parts.append(
            "<strong>排查建议：</strong>原生层（JVM/DLL/驱动）崩溃通常与显卡驱动、本地音频/物理库（LWJGL/OpenAL/PhysX）、"
            "内存超频或特定 Java 构建有关；可优先核对上方出错帧所属 DLL/库，并尝试更换显卡驱动或切换 Adoptium Java 17/21。"
        )
        title = "JVM 原生崩溃摘要（%s）" % (frame_line.split()[1] if len(frame_line.split()) >= 2 else log.file_name)
    else:
        parts.append(
            "<strong>Hint:</strong> Native JVM crashes are typically caused by GPU/audio/native libraries, unstable RAM overclocks, or a buggy JDK build."
        )
        title = "JVM Native Crash Summary (%s)" % log.file_name
    return title, "\n".join(parts)


def _short_exc_name(exc_line):
    head = exc_line.split(":", 1)[0].strip()
    return head.rsplit(".", 1)[-1]


def format_summary(summary, language="zh"):
    """把 CrashReportSummary 渲染成面向用户的 RichText 摘要与卡片标题。"""
    zh = (language != "en")
    parts = []

    if summary.description:
        desc_label = "崩溃阶段" if zh else "Crash stage"
        hint_pair = _DESC_HINTS.get(summary.description)
        line = "<strong>%s：</strong>%s" % (desc_label, _esc(summary.description))
        if hint_pair:
            line += "（%s）" % _esc(hint_pair[0] if zh else hint_pair[1])
        parts.append(line)

    if summary.time:
        parts.append("<strong>%s：</strong>%s" % ("时间" if zh else "Time", _esc(summary.time)))

    # 1. 加载失败的明确模组（最高可信度）
    if summary.failed_mods:
        header = "加载失败的模组" if zh else "Failed to load mod(s)"
        lines = ["<strong>%s：</strong>" % header]
        for fm in summary.failed_mods[:6]:
            piece = "• <strong style='color: red;'>%s</strong>" % _esc(fm.mod_id)
            if fm.version:
                piece += " (%s)" % _esc(fm.version)
            if fm.mod_file:
                piece += " — %s" % _esc(fm.mod_file)
            if fm.exception:
                piece += "<br/>&nbsp;&nbsp;%s" % _esc(fm.exception)
            elif fm.failure_message:
                piece += "<br/>&nbsp;&nbsp;%s" % _esc(fm.failure_message)
            lines.append(piece)
        parts.append("\n".join(lines))

    # 2. 主异常 & 根本原因
    if summary.exception:
        parts.append("<strong>%s：</strong>%s" % (
            "异常类型" if zh else "Exception", _esc(summary.exception)))
    if summary.root_cause and summary.root_cause != summary.exception:
        parts.append("<strong>%s：</strong>%s" % (
            "根本原因 (Caused by)" if zh else "Root cause (Caused by)", _esc(summary.root_cause)))

    key_exc = _short_exc_name(summary.root_cause or summary.exception)
    if key_exc in _EXC_HINTS:
        parts.append("<strong>%s：</strong>%s" % (
            "排查提示" if zh else "Hint",
            _esc(_EXC_HINTS[key_exc][0] if zh else _EXC_HINTS[key_exc][1]),
        ))

    # 3. 报告直接点名的嫌疑模组
    if summary.suspected_mods:
        header = "嫌疑模组（报告点名）" if zh else "Suspected mod(s)"
        lines = ["<strong>%s：</strong>" % header]
        for sm in summary.suspected_mods[:6]:
            tag = "%s (%s)" % (sm.name, sm.mod_id) if sm.mod_id else sm.name
            piece = "• <strong style='color: red;'>%s</strong>" % _esc(tag)
            if sm.version:
                piece += " v%s" % _esc(sm.version)
            if sm.mixin_class:
                piece += " · Mixin: %s" % _esc(sm.mixin_class.rsplit(".", 1)[-1])
            lines.append(piece)
        parts.append("\n".join(lines))

    # 4. 堆栈里直接出现的业务模组帧 & Mixin 注入点线索
    if summary.mixin_hints:
        header = "堆栈 Mixin 注入线索" if zh else "Mixin injection frames"
        lines = ["<strong>%s：</strong>" % header]
        for mod_id, method in summary.mixin_hints[:4]:
            lines.append("• <strong style='color: red;'>%s</strong> — Mixin <code>%s</code>" % (_esc(mod_id), _esc(method)))
        parts.append("\n".join(lines))

    if summary.stack_mods:
        header = "堆栈涉及模组" if zh else "Mods in stacktrace"
        lines = ["<strong>%s：</strong>" % header]
        for mod_label, frame in summary.stack_mods[:5]:
            lines.append("• <strong>%s</strong> — %s" % (_esc(mod_label), _esc(frame)))
        parts.append("\n".join(lines))

    # 5. 出错实体 / 方块实体 / 方块 / 界面上下文
    if summary.entity_info:
        header = "出错实体" if zh else "Entity involved"
        parts.append("<strong>%s：</strong>\n%s" % (
            header, "\n".join("• " + _esc(x) for x in summary.entity_info[:3])))
    if summary.block_entity_info:
        header = "出错方块实体" if zh else "Block entity involved"
        parts.append("<strong>%s：</strong>\n%s" % (
            header, "\n".join("• " + _esc(x) for x in summary.block_entity_info[:3])))
    if summary.block_info:
        header = "出错方块" if zh else "Block involved"
        parts.append("<strong>%s：</strong>\n%s" % (
            header, "\n".join("• " + _esc(x) for x in summary.block_info[:3])))
    if summary.screen_info:
        header = "出错界面 / 世界" if zh else "Screen / Level context"
        parts.append("<strong>%s：</strong>\n%s" % (
            header, "\n".join("• " + _esc(x) for x in summary.screen_info[:3])))

    # 6. 额外高价值风险提示（Connector / Embeddium tainted / 光影）
    notes = []
    if summary.embeddium_tainted:
        tainted_str = ", ".join(summary.embeddium_tainted)
        notes.append(
            ("Embeddium 被额外渲染模组修改/混入：%s" % tainted_str)
            if zh else ("Embeddium tainted by mods: %s" % tainted_str)
        )
    if summary.shaderpack:
        notes.append(
            ("已加载光影：%s（渲染类崩溃可先临时关闭光影排查）" % summary.shaderpack)
            if zh else ("Loaded shaderpack: %s (try disabling shaders for rendering crashes)" % summary.shaderpack)
        )
    if summary.connector_present:
        notes.append(
            "检测到 Sinytra Connector（在 Forge 上运行 Fabric 模组的兼容层，跨加载器冲突较常见）"
            if zh else "Sinytra Connector is present (Fabric-on-Forge compatibility layer)"
        )
    if notes:
        parts.append("<strong>%s：</strong>\n%s" % (
            "环境风险提示" if zh else "Environment notes",
            "\n".join("• " + _esc(n) for n in notes),
        ))

    # 7. 环境摘要
    env_bits = []
    if summary.mc_version:
        env_bits.append("MC %s" % summary.mc_version)
    if summary.loader:
        env_bits.append(summary.loader)
    if summary.java_version:
        env_bits.append("Java %s" % summary.java_version.split(",")[0].strip())
    if summary.gpu:
        env_bits.append(summary.gpu)
    if env_bits:
        parts.append("<strong>%s：</strong>%s" % (
            "运行环境" if zh else "Environment", _esc(" · ".join(env_bits))))

    # 卡片标题：直观说出「这份报告是什么崩溃」
    if summary.failed_mods:
        first_mod = summary.failed_mods[0].mod_id
        title = (
            "崩溃报告摘要：模组加载失败（%s）" % first_mod
            if zh else "Crash Summary: Mod loading failed (%s)" % first_mod
        )
    elif summary.description:
        title = (
            "崩溃报告摘要：%s" % summary.description
            if zh else "Crash Summary: %s" % summary.description
        )
    else:
        short_e = _short_exc_name(summary.exception)
        title = (
            "日志异常摘要：%s" % short_e
            if zh else "Log Exception Summary: %s" % short_e
        )
    return title, "\n".join(parts)
