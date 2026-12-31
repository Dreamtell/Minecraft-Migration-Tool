# -*- coding: utf-8 -*-
# core/crash_analyser/plain_guide.py
"""把专业崩溃诊断结论（Finding）翻译成普通玩家一眼看懂的「大白话」解读。

设计原则：
  * 尽量不说晦涩术语（如 Mixin / Stacktrace / Heap / OpenGL Context / NightConfig），
    直白回答玩家最关心的 3 件事：
      1) 一句话说清怎么了（headline）
      2) 可能是谁惹的祸 / 为什么会这样（why）
      3) 照着做这几步就行（steps）
  * 从原始 Finding 的 message / reason_name 里动态抽取具体模组名、JAR 文件名、配置文件名、
    Java 版本等关键细节，让大白话不是空泛套话，而是精准指路；
  * 覆盖全部 79 条内置规则 + 5 项静态健康扫描 + 通用崩溃摘要 / 原生崩溃摘要，任何结论都有自然兜底；
  * 纯离线、不碰 UI / Qt、自带中英文。
"""

import html
import re
from dataclasses import dataclass, field

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_JAR_RE = re.compile(r"\b([A-Za-z0-9_\-\.\+\[\]（）\(\)\u4e00-\u9fff]+\.jar)\b")
_TOML_JSON_RE = re.compile(r"\b([A-Za-z0-9_\-./\\]+\.(?:toml|json|properties))\b")
_SUSPECT_LINE_RE = re.compile(r"•\s*([^\n\r]+)")


@dataclass
class PlainExplanation:
    """单条诊断结论的大白话版本。"""

    title: str               # 通俗标题（如「游戏内存不够用了」）
    summary: str             # 一句话直白解释
    steps: list = field(default_factory=list)   # 按顺序列出的 1~4 步操作建议
    culprits: list = field(default_factory=list)  # 顺手捞出来的嫌疑模组/文件名（可选）

    def to_rich_html(self, language="zh"):
        zh = (language != "en")
        parts = []
        parts.append("<strong>%s</strong> %s" % ("一句话看懂：" if zh else "In plain words:", _esc(self.summary)))
        if self.culprits:
            label = "重点检查对象：" if zh else "Check these first:"
            joined = "、".join(_esc(c) for c in self.culprits[:5]) if zh else ", ".join(_esc(c) for c in self.culprits[:5])
            parts.append("<strong>%s</strong><strong style='color: red;'>%s</strong>" % (label, joined))
        if self.steps:
            label = "建议照着做：" if zh else "What to do:"
            step_lines = ["<strong>%s</strong>" % label]
            for idx, step in enumerate(self.steps, 1):
                step_lines.append("%d. %s" % (idx, _esc(step)))
            parts.append("\n".join(step_lines))
        return "\n".join(parts)

    def to_plain_text(self, language="zh"):
        zh = (language != "en")
        lines = [("%s %s" % ("一句话看懂：" if zh else "In plain words:", self.summary))]
        if self.culprits:
            label = "重点检查对象：" if zh else "Check these first:"
            lines.append(label + ("、".join(self.culprits[:5]) if zh else ", ".join(self.culprits[:5])))
        if self.steps:
            lines.append("建议照着做：" if zh else "What to do:")
            for idx, step in enumerate(self.steps, 1):
                lines.append("  %d. %s" % (idx, step))
        return "\n".join(lines)


def _esc(text):
    return html.escape(str(text or ""), quote=False)


def _strip_html(text):
    s = str(text or "").replace("\r\n", "\n")
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.IGNORECASE)
    s = _HTML_TAG_RE.sub("", s)
    return html.unescape(s)


def _extract_culprits(plain_msg, limit=4):
    """从专业消息正文里捞出最明显的 .jar 或被点名的模组/配置。"""
    found = []
    seen = set()
    for m in _JAR_RE.finditer(plain_msg):
        val = m.group(1).strip()
        low = val.lower()
        if low.startswith(("forge-", "neoforge-", "minecraft-", "client-", "server-")):
            continue
        if low not in seen:
            seen.add(low)
            found.append(val)
            if len(found) >= limit:
                return found
    for m in _TOML_JSON_RE.finditer(plain_msg):
        val = m.group(1).strip()
        low = val.lower()
        if low not in seen and not low.endswith(".mixins.json"):
            seen.add(low)
            found.append(val)
            if len(found) >= limit:
                return found
    return found


# 规则名 -> (zh_title, zh_summary, [zh_steps], en_title, en_summary, [en_steps])
_RULE_PLAIN_MAP = {
    "MissingLaunchClass": (
        "启动器找不到游戏或加载器的主类", "Java 在进入游戏前就找不到启动所需的入口。",
        ["确认启动项对应正确的游戏版本和加载器，再用启动器修复文件与依赖库。", "自定义脚本还需检查主类和 classpath。"],
        "The launcher's main class is missing", "Java could not find the entry point needed to start the game.",
        ["Check the selected game and loader, then repair their files and libraries in the launcher.",
         "If using a custom launch script, verify the main class and classpath."],
    ),
    "MissingRuntimeClass": (
        "模组找不到它要用的类", "调用方需要的代码在当前环境中不可用，可能是缺少前置或版本不匹配。",
        ["对照详情里的类名和调用位置，检查该模组的依赖清单。", "核对游戏、加载器和前置版本，先别删除调用方。"],
        "A required class is unavailable", "A dependency may be absent or incompatible with the calling mod.",
        ["Compare the class and caller with the mod's dependencies.", "Verify game, loader and library versions."],
    ),
    "ModRequirements": (
        "模组的安装要求没满足", "加载器指出了哪个模组缺少组件或版本不符合要求。",
        ["按详情中箭头右侧的要求检查实际版本。", "补齐前置或换成匹配当前游戏和加载器的版本。"],
        "Unmet mod requirements", "The loader reports a missing component or an incompatible version.",
        ["Compare the listed requirements with installed versions.", "Install a matching dependency or mod build."],
    ),
    "StackOverflow": (
        "代码反复调用，调用栈满了", "重复调用可能来自模组、脚本或数据中的循环引用，不是游戏堆内存不够。",
        ["查看反复出现的调用位置，在实例副本中逐个停用近期改动验证。"],
        "The call stack filled up", "Repeated or recursive calls can exhaust the stack regardless of heap size.",
        ["Check recurring calls and test recent mod or script changes in a copy of the instance."],
    ),
    "NativeLibraryLink": (
        "Java 没能加载系统库", "游戏依赖的原生库可能缺失、架构不匹配或版本不兼容。",
        ["核对启动器使用的 Java 架构。", "用启动器修复运行库，避免从第三方网站单独下载 DLL。"],
        "Java could not link a native library", "The library may be missing, incompatible or built for a different architecture.",
        ["Verify the selected Java architecture.", "Repair game libraries in the launcher."],
    ),
    "NativeThreadExhausted": (
        "系统没法再创建线程", "可能是线程太多或系统可用内存不足。调大游戏内存反而可能让情况变差。",
        ["关闭不必要的程序，检查是否自定义了过多工作线程。", "如果每次运行线程数都持续上升，排查近期添加的模组。"],
        "No more threads available", "Too many threads or insufficient system memory can prevent thread creation.",
        ["Check custom worker counts and free system memory.", "Check recent mods if thread counts keep increasing."],
    ),
    "DirectBufferExhausted": (
        "堆外缓冲区不够用", "游戏在 Java 堆之外申请缓冲区失败，单独调大游戏最大内存不一定有效。",
        ["检查自定义的 MaxDirectMemorySize，给系统和堆外缓冲区留出空间。"],
        "Not enough direct buffer memory", "Allocation outside the Java heap failed. A larger heap may not help.",
        ["Check MaxDirectMemorySize and leave free memory outside the game heap."],
    ),
    "MetaspaceExhausted": (
        "加载类的空间用完了", "Java 存放类信息的区域耗尽，和常规游戏堆内存不同。",
        ["先备份启动参数，检查是否限制了类元数据空间，尝试恢复启动器默认值。"],
        "Class metadata memory exhausted", "Java ran out of space for class information, not ordinary heap data.",
        ["Back up JVM flags, check class metadata limits and try the launcher defaults."],
    ),
    "HeapReservationFailed": (
        "Java 启动时无法预留内存", "游戏还没有开始加载，申请的内存就超出了限制，或初始内存大于最大内存。",
        ["检查初始内存是否超过最大值，降低过高的分配，确认选用的 Java 位数。"],
        "Java could not reserve memory at startup", "The requested heap is too large or its initial size exceeds the maximum.",
        ["Check initial and maximum RAM, reduce excessive allocation and verify Java bitness."],
    ),
    # ---- 内存 / JVM ----
    "OutOfMemoryError": (
        "游戏分到的内存不够用了",
        "Minecraft 把启动器分给它的内存用光了，撑爆之后被迫闪退。",
        [
            "打开你的启动器，找到「内存分配 / 最大内存」，适当调大（大型整合包一般建议 6GB～8GB，别超过电脑总内存的一半）。",
            "如果已经分到 8GB 以上还炸，顺手关掉浏览器、视频等占内存的程序，再检查是不是加了太多高清材质包或视距拉太高。",
            "不要把内存分得太大（比如 16GB 电脑分 14GB），否则系统自己没内存也会卡死。",
        ],
        "Minecraft ran out of allocated RAM",
        "The game used up all the memory assigned to it in the launcher and crashed.",
        [
            "Increase the max RAM setting in your launcher (typically 6-8 GB for large modpacks, never more than half of system RAM).",
            "Close heavy background apps or lower render distance / resource pack resolution if it still crashes.",
        ],
    ),
    "InsufficientMemory": (
        "电脑整机可用内存（或虚拟内存）不够了",
        "不是光游戏内存不够，而是你的 Windows 系统剩余内存已经见底，Java 申请不到新空间。",
        [
            "打开任务管理器，关掉占内存的大户（比如浏览器多标签页、录屏、后台游戏）。",
            "在启动器里把给游戏分的内存稍微调小一点（分配过高反而会把系统榨干）。",
            "检查 Windows 虚拟内存（页面文件）有没有被关掉——一定要勾选「自动管理所有驱动器的分页文件大小」，然后重启电脑。",
        ],
        "Your computer ran out of free system memory",
        "Windows did not have enough free RAM or page file space left for Java.",
        [
            "Close memory-heavy background apps in Task Manager.",
            "Lower the RAM allocated to Minecraft slightly if it is set too high.",
            "Make sure Windows virtual memory (page file) is enabled and set to automatic, then reboot.",
        ],
    ),
    "Jvm": (
        "Java 底层自己崩了（常见于硬件/内存超频或旧版 Java）",
        "游戏还没来得及报普通错误，Java 虚拟机底层就异常退出了。",
        [
            "先把 Java 换成最新的官方正式版（推荐 Adoptium Java 17 或 Java 21，避开 17.0.8 这种已知有坑的小版本）。",
            "如果你在 BIOS 里开过内存超频（XMP / EXPO）或 CPU 降压超频，先恢复默认测一次，超频不稳最容易出这个错。",
            "清掉启动器里自己乱填的 JVM 参数，只保留启动器默认参数。",
        ],
        "Java itself crashed at a low level",
        "The Java runtime crashed natively, often due to an unstable overclock or a buggy JDK build.",
        [
            "Switch to a fresh Adoptium Java 17 or Java 21 runtime.",
            "Disable RAM XMP/EXPO or CPU undervolt/overclock temporarily to test stability.",
            "Reset custom JVM arguments in your launcher to defaults.",
        ],
    ),
    "AlLibAlcCleanup": (
        "游戏声音系统偶发卡住导致退出",
        "这是音频底层库（OpenAL）的已知偶发毛病，经常莫名其妙崩一次。",
        [
            "打开启动器的 JVM 参数设置，加上一句 `-Xms2G`（注意是 Xms 不是 Xmx，已有就改掉不要重复加）。",
            "如果电脑刚插拔过耳机或音箱，重启一次游戏通常也会好。",
        ],
        "Audio driver (OpenAL) glitch caused a crash",
        "A known intermittent audio cleanup bug in OpenAL crashed the game.",
        [
            "Add `-Xms2G` to your launcher's JVM arguments (modify existing `-Xms` instead of adding a duplicate).",
        ],
    ),
    "InvalidJvmArgument": (
        "启动器里的 Java 参数写错或过时了",
        "启动器传给 Java 的启动命令里夹着它不认识的参数，游戏根本没起来就被拦下了。",
        [
            "打开启动器 → 实例设置 →「JVM 参数 / 高级启动参数」。",
            "删掉手动填过的老参数（尤其是给 Java 8 用的旧参数，或者输错的空格/内存数字），恢复默认后再启动。",
        ],
        "Invalid or outdated launcher JVM flags",
        "Java rejected one of the startup arguments configured in your launcher.",
        [
            "Open your launcher's JVM argument settings, clear custom/legacy flags, and reset to defaults.",
        ],
    ),
    "UnsupportedClassVersion": (
        "当前 Java 版本低于运行要求",
        "游戏或模组使用了比启动器当前所选 Java 更新的版本。",
        [
            "看下面专业详情里标出的「需要 Java 几」（通常是 Java 17 或 Java 21）。",
            "下载并安装对应的新版本 Java（推荐 Adoptium Temurin），在启动器里手动选中它后再启动。",
        ],
        "Your Java version is too old",
        "The game or a mod needs a newer Java runtime than the one selected.",
        [
            "Install the required Java version (usually Java 17 or Java 21) and select it in your launcher.",
        ],
    ),
    "JavaMcVersionMismatch": (
        "游戏版本和 Java 版本没配对",
        "不同版本的 Minecraft 必须配对应版本的 Java，现在这对组合明显不兼容。",
        [
            "MC 1.20.5 及以上 → 必须用 Java 21；MC 1.18～1.20.4 → 用 Java 17；MC 1.12.2/1.16.5 → 建议用 Java 8。",
            "在启动器设置里切换成对应的 Java 版本即可解决。",
        ],
        "Minecraft and Java versions don't match",
        "This Minecraft version requires a different major Java version.",
        [
            "Use Java 21 for MC 1.20.5+, Java 17 for MC 1.18-1.20.4, and Java 8 for MC 1.12.2/1.16.5.",
        ],
    ),
    "JavaTooHigh": (
        "当前用的 Java 版本太新了",
        "这个整合包里的某些组件（如 Spark 性能分析器）还不兼容你现在选的超高版本 Java。",
        [
            "把启动器里的 Java 换回该 MC 版本的推荐版本（MC 1.20.1 用 Java 17，MC 1.21+ 用 Java 21）。",
        ],
        "Your Java version is too new",
        "Some mods/profilers are incompatible with this newer Java release.",
        [
            "Switch back to the recommended Java version (Java 17 for 1.20.1, Java 21 for 1.21+).",
        ],
    ),
    "Jemalloc": (
        "底层内存分配器（jemalloc）出了兼容问题",
        "游戏图形库自带的内存分配组件在你的电脑上撞墙了。",
        [
            "在启动器的 JVM 参数里加上：`-Dorg.lwjgl.system.allocator=system`，保存后重启游戏。",
        ],
        "Native memory allocator (jemalloc) issue",
        "LWJGL's bundled jemalloc allocator crashed on your system.",
        [
            "Add `-Dorg.lwjgl.system.allocator=system` to your launcher's JVM arguments.",
        ],
    ),

    # ---- 显卡 / 光影 ----
    "Nvoglv64": (
        "NVIDIA（N 卡）显卡驱动崩了",
        "不是游戏本身坏了，是你的 NVIDIA 显卡驱动在画游戏画面时发生了闪退。",
        [
            "去 NVIDIA 官网或 GeForce Experience 下载最新版 Game Ready 驱动，安装时勾选「执行清洁安装」。",
            "装完重启电脑，再进游戏测试；如果开了光影，先关掉光影确认是不是光影触发的。",
        ],
        "NVIDIA graphics driver crashed",
        "Your NVIDIA driver crashed while rendering Minecraft.",
        [
            "Install the latest NVIDIA Game Ready driver (choose Clean Installation) and reboot.",
            "Try disabling shaders temporarily to confirm.",
        ],
    ),
    "Atio6axx": (
        "AMD（A 卡）显卡驱动崩了",
        "AMD 显卡驱动在执行 OpenGL 渲染时直接闪退了（这是部分 A 卡旧驱动的常见问题）。",
        [
            "去 AMD 官网更新最新版 Adrenalin 显卡驱动并重启电脑。",
            "如果电脑同时有独显（比如 N 卡）和 AMD 核显，一定要在 Windows 图形设置里把 `javaw.exe` 设为「高性能独显」。",
        ],
        "AMD graphics driver crashed",
        "The AMD OpenGL driver crashed during rendering.",
        [
            "Update your AMD Adrenalin graphics driver and reboot.",
            "If you have a separate discrete GPU, force `javaw.exe` to use it in Windows Graphics Settings.",
        ],
    ),
    "Ig7icd64": (
        "Intel 集成核显太老或驱动不兼容",
        "游戏跑在了老旧的 Intel 核显上，它撑不住现在这个整合包或光影。",
        [
            "如果你电脑有独立显卡，去 Windows「设置 → 系统 → 屏幕 → 图形」里把 `javaw.exe` 指定为高性能独显。",
            "如果只有核显：把光影关掉（或删掉 shaderpacks 文件夹），并去 Intel 官网更新核显驱动。",
        ],
        "Old Intel integrated GPU driver crashed",
        "Minecraft ran on an older Intel integrated GPU that cannot handle this pack/shaders.",
        [
            "Assign `javaw.exe` to your discrete GPU in Windows Graphics Settings if you have one.",
            "Otherwise disable shaders and update your Intel graphics driver.",
        ],
    ),
    "ModernIntelDriverIssue": (
        "Intel 新版显卡驱动存在已知 Bug",
        "近期部分版本的 Intel 显卡驱动在玩 Minecraft 时会直接崩掉。",
        [
            "先在 Windows 图形设置里确认是不是误用了核显（有独显请切到独显）。",
            "若确实用的是 Intel 核显或 Arc 独显，升级到最新驱动；若最新版还是崩，按专业详情里建议的稳定版本号回退驱动。",
        ],
        "Known Intel graphics driver bug",
        "A recent Intel graphics driver version has a known crash with Minecraft.",
        [
            "Use your discrete GPU if available, or update/roll back your Intel driver to the known-good build listed in details.",
        ],
    ),
    "GPUDriverIssue": (
        "显卡驱动或图形窗口初始化崩了",
        "游戏在调用显卡画窗口时被驱动拖崩了。",
        [
            "去你的显卡官网（NVIDIA / AMD / Intel）更新或重装最新显卡驱动，装完重启电脑。",
            "笔记本用户确认已在 Windows 图形设置中让 `javaw.exe` 使用独立显卡。",
        ],
        "Graphics driver crashed during rendering",
        "The GPU driver failed while initializing or rendering the game window.",
        [
            "Reinstall or update your GPU driver from the official vendor website and reboot.",
            "Make sure `javaw.exe` is assigned to your discrete GPU.",
        ],
    ),
    "nglMultiDrawElementsBaseVertex": (
        "显卡驱动渲染崩了（驱动内部出错）",
        "游戏提交画面给显卡时，显卡驱动内部发生了非法内存访问。",
        [
            "先更新显卡驱动（必要时全新安装）并重启电脑。",
            "如果装了光影或渲染加速模组（如 Oculus / Embeddium 附属），先关光影排查。",
        ],
        "GPU driver internal rendering crash",
        "The graphics driver crashed while drawing game geometry.",
        [
            "Update or clean-install your GPU driver and reboot.",
            "Temporarily disable shaders or extra rendering mods to isolate.",
        ],
    ),
    "OpenGLContextCreationFailed": (
        "显卡不支持或驱动没装好，游戏打不开窗口",
        "电脑当前没有可用的 OpenGL 加速环境，游戏连主菜单都画不出来。",
        [
            "去 NVIDIA / AMD / Intel 官网安装正式显卡驱动（不要用 Windows 自带的基础显示驱动）。",
            "如果你正用远程桌面（RDP）连着这台电脑，请切回本地直接操作——远程桌面会让 OpenGL 失效。",
            "双显卡笔记本请把 `javaw.exe` 设置为使用独立显卡。",
        ],
        "Cannot create OpenGL game window",
        "Your graphics driver could not provide the OpenGL support Minecraft needs.",
        [
            "Install official GPU drivers (not Windows Basic Display Adapter).",
            "Do not launch over Remote Desktop (RDP), and assign `javaw.exe` to your discrete GPU.",
        ],
    ),
    "OpenGLOutOfMemory": (
        "显卡显存爆了",
        "画面太吃显存（常见于光影 + 高清材质 + 超大视距），显卡装不下了。",
        [
            "把游戏里的「渲染距离（视距）」调小一点，先关掉光影包或换回默认材质包试试。",
            "关掉浏览器、壁纸引擎、录屏等也在吃显存的软件。",
            "确认游戏运行在独立显卡上，而不是显存很小的核显上。",
        ],
        "Graphics card ran out of video memory (VRAM)",
        "Your GPU ran out of VRAM due to heavy shaders, textures, or high render distance.",
        [
            "Lower render distance and temporarily disable shaderpacks or high-res resource packs.",
            "Close other GPU-heavy apps and make sure the discrete GPU is used.",
        ],
    ),
    "ShaderCompileError": (
        "当前开的光影包和游戏/显卡不兼容",
        "光影里的着色器代码编译失败，导致画面崩了。",
        [
            "先把光影关掉（进不了游戏的话，删掉 `config/iris.properties` 或 `config/oculus.properties`，或把 `shaderpacks` 移走）。",
            "换一个明确支持当前游戏版本的光影包，并把 Iris / Oculus 和显卡驱动更新到最新版。",
        ],
        "Shaderpack failed to compile",
        "The active shaderpack is incompatible with your game version, Iris/Oculus, or GPU driver.",
        [
            "Disable the shaderpack (or delete `config/iris.properties` / `oculus.properties`) and relaunch.",
            "Update Iris/Oculus, your shaderpack, and GPU drivers.",
        ],
    ),
    "SimpleCloudsShaders": (
        "Simple Clouds + 遥远地平线（DH）+ 光影三者打架了",
        "Simple Clouds 目前不支持在开了 Distant Horizons 的同时再开光影。",
        [
            "三选二：关掉光影、移除 Distant Horizons、或移除 Simple Clouds，任意去掉一个就能正常玩。",
        ],
        "Simple Clouds conflicts with Distant Horizons + shaders",
        "Simple Clouds cannot currently run together with both Distant Horizons and shaders.",
        [
            "Disable shaders, or remove either Simple Clouds or Distant Horizons.",
        ],
    ),

    # ---- 模组冲突 / 依赖 / 加载器 ----
    "MissingUnsupportedDependencies": (
        "少了必须的前置模组，或模组版本没对上",
        "你装的某个模组需要另一个前置库，但 mods 文件夹里没有，或者版本太老/太新。",
        [
            "点开专业详情，看每一行写着「Mod ID: xxx, Requested by: yyy」——意思是 yyy 模组需要 xxx。",
            "去下载补齐缺失的前置模组，或者按提示的版本范围升级/降级对应模组。",
            "如果你刚迁移完整合包，检查是不是漏迁了前置库。",
        ],
        "Missing or incompatible required mod dependencies",
        "One or more mods need a library/dependency that is missing or on the wrong version.",
        [
            "Check the listed Mod IDs in details and install/update the required dependency mods.",
        ],
    ),
    "FabricDependencyError": (
        "Fabric 模组少了前置，或版本互相打架",
        "Fabric 加载器启动前检查发现有模组缺前置、或版本要求对不上，直接拦住了启动。",
        [
            "直接照着专业详情里 `Install`（补装）、`Replace`（换版本）、`Remove`（删掉）这几条提示做，通常最准。",
            "最常漏的是 Fabric API 或版本不匹配当前 MC 版本，先核对这两项。",
        ],
        "Fabric mod dependency mismatch",
        "Fabric Loader found missing dependencies or conflicting mod versions.",
        [
            "Follow the Install / Replace / Remove suggestions shown in the details.",
            "Verify Fabric API and all mods match your Minecraft version.",
        ],
    ),
    "FabricModEntrypointError": (
        "某个 Fabric 模组在启动初始化时自己炸了",
        "游戏刚开始加载模组，下面点名的那个模组运行初始化代码就报错退出。",
        [
            "先检查被点名的模组是不是下错了 MC 版本，或者少装了它的前置依赖。",
            "把它先从 mods 文件夹移出去试试，如果移走后就能进游戏，说明就是它的问题（换个版本或放弃它）。",
        ],
        "A Fabric mod crashed while starting up",
        "The named mod threw an error during its Fabric startup entrypoint.",
        [
            "Check if the mod matches your MC / Fabric API version and has all dependencies.",
            "Temporarily move it out of mods/ to confirm.",
        ],
    ),
    "ClientOnlyModOnServer": (
        "服务端里误塞了只能在客户端装的模组",
        "这个模组是画界面、改视角、加光影或改声音的，服务端根本没有画面，装进去必崩。",
        [
            "把服务端的 mods 文件夹打开，移除下面点名的客户端专用模组（玩家自己客户端留着就行，服务端不能放）。",
        ],
        "A client-only mod was placed on a server",
        "A mod that only works on the game client (HUD, visuals, audio, etc.) was installed on a dedicated server.",
        [
            "Remove the client-only mod from the server's mods folder (keep it on clients only).",
        ],
    ),
    "DuplicatedMods": (
        "mods 文件夹里装了两份相同的模组",
        "同一个模组放了两个文件（比如旧版本没删就放进了新版本），游戏不知道该用哪一个。",
        [
            "打开 mods 文件夹，找到下面列出的重复模组。",
            "只保留一个最新且匹配版本的 `.jar` 文件，把多余的旧文件删掉。",
        ],
        "Duplicate copies of the same mod",
        "Two JAR files provide the same mod ID in your mods folder.",
        [
            "Open your mods folder and keep only one version of each duplicated mod.",
        ],
    ),
    "StaticDuplicateModIds": (
        "mods 文件夹里装重了（同一模组有多个文件）",
        "直接扫你的 mods 目录发现有几组模组同时存在多个 `.jar` 文件，启动一定会打架。",
        [
            "打开 mods 文件夹，对照下面列出的每组文件名，只留下一个需要保留的版本，其余删除。",
        ],
        "Duplicate mod JARs found in mods folder",
        "Multiple JAR files share the same mod ID in your mods folder.",
        [
            "Keep only one version per mod ID and delete the duplicate JARs.",
        ],
    ),
    "StaticCorruptedModJar": (
        "mods 里有损坏或 0KB 的模组文件",
        "有模组文件没下载完整（空文件或压缩包坏了），游戏一读到它就会启动失败。",
        [
            "打开 mods 文件夹，把下面标红的损坏 `.jar` 文件删掉。",
            "如果需要这些模组，请重新完整下载一遍再放回去。",
        ],
        "Corrupted or empty mod JAR file(s)",
        "One or more .jar files in mods/ are empty or corrupted.",
        [
            "Delete the corrupted JAR(s) listed and re-download them cleanly.",
        ],
    ),
    "CorruptedModJar": (
        "有模组文件损坏了（压缩包读不出来）",
        "某个 `.jar` 模组文件在下载或复制时坏掉了，游戏无法读取它里面的内容。",
        [
            "检查 mods 文件夹里有没有 0KB 或体积异常小的 `.jar` 文件，删掉并重新下载。",
            "如果用的是 CurseForge 启动器，也可以尝试「修复安装 / Repair Profile」。",
        ],
        "A mod JAR file is corrupted",
        "Minecraft could not read one of the mod .jar files because it is corrupted or empty.",
        [
            "Find and re-download any broken or 0 KB .jar files in your mods folder.",
        ],
    ),
    "StaticWrongLoaderMods": (
        "mods 里混进了别的加载器的模组",
        "比如你玩的是 Forge，但里面混进了 Fabric 模组（或者反过来），它们天生不通用。",
        [
            "打开 mods 文件夹，把下面标红的跨加载器模组移除。",
            "去模组下载站找明确写着对应你当前加载器（Forge / NeoForge / Fabric）的版本重新装。",
        ],
        "Mods for the wrong mod loader are installed",
        "Your mods folder contains JARs built for a different mod loader.",
        [
            "Remove the mismatched JARs and install builds made for your instance's loader.",
        ],
    ),
    "StaticIncompatibleModPair": (
        "同时装了两个天生互相打架的模组",
        "mods 里同时出现了功能重叠、水火不容的优化/光影模组（例如 OptiFine 配 Sodium/Embeddium）。",
        [
            "看下面标红的冲突组合，每一组只能留一个，把另一个从 mods 里删掉。",
            "通常建议：删 OptiFine / Rubidium，保留 Embeddium + Oculus（Forge）或 Sodium + Iris（Fabric）。",
        ],
        "Mutually incompatible mods installed together",
        "Two conflicting optimization or shader mods are installed at the same time.",
        [
            "Remove one mod from each conflicting pair listed (usually remove OptiFine or Rubidium).",
        ],
    ),
    "Optifine": (
        "装了 OptiFine（高清修复），它跟大量现代模组不兼容",
        "OptiFine 会大改游戏底层渲染，现代整合包里十有八九会因为装了它而闪退。",
        [
            "把 OptiFine 从 mods 文件夹里删掉。",
            "想提帧或开光影，Forge 请改用 Embeddium + Oculus，Fabric 请改用 Sodium + Iris，又稳又快。",
        ],
        "OptiFine is causing mod incompatibilities",
        "OptiFine breaks many modern mods and is a very frequent crash cause.",
        [
            "Remove OptiFine and use Embeddium + Oculus (Forge) or Sodium + Iris (Fabric) instead.",
        ],
    ),
    "Rubidium": (
        "还在用已停更的老版 Rubidium（铷）",
        "Rubidium 早已停止维护且已知 Bug 很多，很容易引发崩溃。",
        [
            "把 Rubidium 从 mods 里删掉，换成它的继任维护版 **Embeddium**（功能完全兼容、稳定得多）。",
        ],
        "Outdated/abandoned Rubidium mod detected",
        "Rubidium is discontinued and known to cause crashes.",
        [
            "Replace Rubidium with Embeddium.",
        ],
    ),
    "MissingEmbeddiumForOculus": (
        "装了 Oculus 光影模组，但少了必须搭配的 Embeddium",
        "Oculus 不能单跑，必须配 Embeddium 一起用。",
        [
            "下载并安装对应当前 MC 版本的 **Embeddium** 放进 mods 文件夹即可。",
        ],
        "Oculus is missing its required Embeddium mod",
        "Oculus cannot run without Embeddium installed.",
        [
            "Install Embeddium for your Minecraft version.",
        ],
    ),
    "MissingIndium": (
        "装了旧版 Sodium，需要补装 Indium 才能兼容其他模组",
        "0.6.0 之前的 Sodium 缺少对 Fabric 渲染接口的支持，很多模组一加载就崩。",
        [
            "补装一个对应版本的 **Indium** 模组（或者直接把 Sodium 升级到 0.6.0+）。",
        ],
        "Missing Indium for older Sodium",
        "Sodium versions older than 0.6.0 require Indium for mod compatibility.",
        [
            "Install Indium matching your Sodium version (or update Sodium to 0.6.0+).",
        ],
    ),
    "GeckoLibOculusCompat": (
        "装了多余的旧兼容补丁（GeckoLib Oculus Compat）",
        "新版 GeckoLib 早就自带光影兼容了，再装这个旧补丁反而会把游戏弄崩。",
        [
            "直接从 mods 文件夹里把下面标红的兼容补丁删掉就行。",
        ],
        "Obsolete GeckoLib Oculus Compat mod installed",
        "Modern GeckoLib supports Iris/Oculus natively; this old patch mod now causes crashes.",
        [
            "Remove the highlighted compatibility jar from mods/.",
        ],
    ),
    "ConnectorIncompatibleFabricMods": (
        "用 Connector 跨加载器装了不兼容的 Fabric 模组",
        "Sodium / Iris / Lithium 这几个底层优化模组不能通过 Sinytra Connector 跑在 Forge 上。",
        [
            "把下面标红的 Fabric 模组删掉，改用它们对应的原生 Forge 版本（Sodium → Embeddium，Iris → Oculus，Lithium → Radium）。",
        ],
        "Incompatible Fabric mods under Sinytra Connector",
        "Core Fabric optimization mods cannot run on Forge via Sinytra Connector.",
        [
            "Remove them and use native Forge equivalents (Embeddium, Oculus, Radium).",
        ],
    ),
    "Create6Addons": (
        "机械动力（Create）本体和它的附属模组版本没对上",
        "机械动力 6.0 改动很大：装了 Create 6 却配了旧版（Create 5）附属，或反过来，一开游戏就会缺类闪退。",
        [
            "核对所有带 Create / 机械动力 兼容的附属模组（如蒸汽与铁道 Railways 等），确保要么全用 Create 6 适配版，要么全用 Create 5 版。",
            "如果附属还没更新支持 Create 6，先把机械动力本体降回 0.5.1.j，或暂时移出未适配的附属。",
        ],
        "Create mod and its addons are mismatched (v5 vs v6)",
        "Create 6 broke compatibility with older Create 5 addons.",
        [
            "Make sure Create and all Create addons are either all for Create 6 or all for Create 5.",
        ],
    ),
    "AzureLibAddons": (
        "AzureLib 库版本和依赖它的模组不匹配",
        "AzureLib 更新改了内部接口，导致依赖它的某个模组找不到需要的类。",
        [
            "检查所有依赖 AzureLib 的模组，把 AzureLib 调整到它们要求的具体版本（往往降一个小版本或全升到最新就能好）。",
        ],
        "AzureLib version mismatch with dependent mods",
        "A mod depending on AzureLib expects a different AzureLib version.",
        [
            "Align AzureLib and all mods depending on it to matching versions.",
        ],
    ),
    "EpicFightAddons": (
        "史诗战斗（Epic Fight）本体和附属模组版本不配套",
        "Epic Fight 更新后接口变了，旧的附属或联动模组找不到原来的代码。",
        [
            "检查所有史诗战斗附属/武器模组，确认它们支持你当前装的 Epic Fight 版本，不兼容的升级或先移出。",
        ],
        "Epic Fight version mismatch with its addons",
        "An Epic Fight addon expects a different version of Epic Fight.",
        [
            "Update or downgrade Epic Fight / its addons so their versions match.",
        ],
    ),
    "MixinApply": (
        "两个模组改游戏底层代码时撞车了（Mixin 冲突）",
        "有模组试图修改游戏原本的功能，但发现目标被别的模组改掉了、或者版本不对、或者缺了前置。",
        [
            "优先看专业详情里标红的那个模组名字，它就是直接撞墙的那一方。",
            "如果同时标出了两个模组，说明它们俩互相不兼容，先移走其中一个测试。",
            "如果提示「缺少必需的类」，说明少装了前置依赖模组，按缺的类名补装对应前置。",
        ],
        "Two mods clashed while patching game code (Mixin conflict)",
        "A mod failed to apply its code patch because of a conflict, wrong MC version, or missing dependency.",
        [
            "Check the highlighted mod(s) in details—try removing or changing the version of the conflicting mod.",
            "If a missing class is mentioned, install the required dependency mod.",
        ],
    ),
    "MixinTargetNotFound": (
        "模组改写游戏代码失败（常见于版本不匹配或模组打架）",
        "有个模组在往游戏里塞功能时没找着对应位置，通常是因为下错了 MC 版本或跟别的模组冲突。",
        [
            "先检查下面点名的疑似模组是不是下错了游戏版本/加载器版本。",
            "如果版本没错，把它暂时移出 mods 文件夹测试，确认是不是它跟别的模组冲突。",
        ],
        "Mod code injection (Mixin) failed",
        "A mod failed to patch a game method—usually wrong version or a conflict with another mod.",
        [
            "Verify the suspected mod matches your MC/loader version, or temporarily remove it to confirm.",
        ],
    ),
    "NoSuchMethodOrFieldError": (
        "模组和它的前置库版本没对上",
        "一个模组去调用另一个模组里的功能，但对方版本太老或太新，那个功能已经改名或不存在了。",
        [
            "看专业详情里点名的「调用方」和「涉及的 JAR」，去下载站核对它们互相要求的版本号。",
            "把其中较旧的一方升级（或把刚升级出问题的库降回上一版）。",
        ],
        "Mod and library API version mismatch",
        "A mod called a method or field that does not exist in the installed version of its library/dependency.",
        [
            "Update or align the versions of the calling mod and the dependency JAR shown in details.",
        ],
    ),
    "ModuleFind": (
        "模组启动时找不到它要用的依赖包",
        "某个模组缺少必需的前置模组，或者两个模组各自内置了冲突的库版本。",
        [
            "看专业详情最下面列出的模组文件名，去模组页检查它还需要哪些前置依赖并补齐。",
            "实在排查不出就先把列出来的那个模组移出测试。",
        ],
        "A required Java module/dependency is missing",
        "A mod is missing a required dependency or has a jar-in-jar version conflict.",
        [
            "Check the listed mod's dependency requirements and install/update them, or test removing the mod.",
        ],
    ),
    "ModuleResolution": (
        "两个模组里塞了同一份重复组件，互相冲突了",
        "mods 里有两个不同的 `.jar` 提供了完全同名的代码包，Java 不允许重复加载。",
        [
            "看专业详情最下面列出的那几个模组文件名，通常把其中多余/冲突的那一个移除即可。",
            "如果提到 MixinExtras，按提示装上兼容版的 MixinExtras 模组即可解决。",
        ],
        "Two mods export the same conflicting package",
        "Two JAR files ship duplicate copies of the same Java package.",
        [
            "Remove one of the conflicting mods listed at the bottom of the details.",
        ],
    ),
    "LanguageProviderMismatch": (
        "模组加载器版本太旧，或模组下错了 MC 版本",
        "有模组要求更高版本的 Forge / NeoForge（或者它是给别的 MC 版本写的）。",
        [
            "看专业详情里写着 `needs language provider` 的那一行，里面会写它要哪个版本的加载器。",
            "把 Forge/NeoForge 升到最新版；如果升完还不对，说明那个模组下错了 Minecraft 版本，换掉它。",
        ],
        "Mod loader version too old or mod built for another MC version",
        "A mod requires a different Forge/NeoForge language provider version.",
        [
            "Update Forge/NeoForge, or replace the mod if it was downloaded for the wrong Minecraft version.",
        ],
    ),
    "ModEventBusError": (
        "某个模组在开机加载阶段报错崩溃",
        "下面标红的模组在初始化自己时出了问题，拖垮了整个启动过程。",
        [
            "先检查这个模组的前置依赖是不是都装齐了、版本对不对。",
            "如果它最近改过配置文件，删掉它的配置文件让它重新生成；还不行就先移出 mods 测试。",
        ],
        "A mod failed during startup initialization",
        "The highlighted mod threw an error while initializing on the mod event bus.",
        [
            "Check its dependencies/config, or temporarily remove the mod to confirm.",
        ],
    ),
    "CurseForgeCorrupted": (
        "启动器里的游戏本体安装坏了",
        "Minecraft 核心文件在下载或更新时缺了/坏了，导致连原版自己都找不到。",
        [
            "在启动器里执行「修复整合包 / 修复游戏本体（Repair Installation）」。",
            "如果还是不行，按专业详情删除 CurseForge 的 `Install` 文件夹让它重新自动下一次游戏核心。",
        ],
        "Corrupted Minecraft / CurseForge installation",
        "Core Minecraft or loader files are missing or damaged.",
        [
            "Use your launcher's Repair Installation option, or delete the CurseForge `Install` folder to reinstall cleanly.",
        ],
    ),
    "NeoForgeVersion1_20_1": (
        "1.20.1 用了过旧的 Forge 或已弃用的 NeoForge",
        "1.20.1 版本的 NeoForge 官方早已停止支持，老版本 Forge 也有一堆兼容坑。",
        [
            "如果你在 1.20.1 用的是 NeoForge，换成最新版的 **Minecraft Forge（47.3.0+）**。",
            "如果已经是 Forge，把 Forge 版本升级到最新稳定版即可。",
        ],
        "Outdated Forge or unsupported NeoForge on 1.20.1",
        "NeoForge dropped 1.20.1 support and old Forge 47.x builds have known crashes.",
        [
            "Switch to the latest Minecraft Forge 1.20.1 (47.3.0+).",
        ],
    ),
    "Version1_21": (
        "正在用已淘汰的 Minecraft 1.21（建议换成 1.21.1）",
        "1.21.0 很快就被 1.21.1 替代了，绝大多数模组只维护 1.21.1，留在 1.21 极易出兼容问题。",
        [
            "把实例版本从 1.21 升级到 **1.21.1**（存档和绝大部分模组基本通用，稳定性高很多）。",
        ],
        "Deprecated Minecraft 1.21.0 version",
        "Most mod authors moved immediately to 1.21.1; 1.21.0 is largely unsupported.",
        [
            "Upgrade the instance to Minecraft 1.21.1.",
        ],
    ),
    "CtovWithoutLithostitched": (
        "装了村庄美化（CTOV）但漏装了必需搭档 Lithostitched",
        "大型整合包里装 CTOV 必须配上 Lithostitched，不然很容易跟其他结构模组撞崩。",
        [
            "下载并安装 **Lithostitched** 模组放进 mods 文件夹即可。",
        ],
        "CTOV is missing Lithostitched",
        "ChoiceTheorem's Overhauled Village needs Lithostitched to avoid crashes with other mods.",
        [
            "Install the Lithostitched mod.",
        ],
    ),
    "IrlandaCoreBackDoor": (
        "安全警告：检测到含后门的模组（Irlanda Core）",
        "这个前置库包含允许作者在服务器里通过指令拿创造模式的后门代码。",
        [
            "如果你要开联机/多人服务器，强烈建议立即移除 Irlanda Core（以及依赖它的模组）。",
        ],
        "Security warning: Irlanda Core contains a backdoor",
        "Irlanda Core lets its author gain Creative mode on servers via a chat command.",
        [
            "Remove Irlanda Core immediately if hosting a multiplayer server.",
        ],
    ),
    "FeatureOrderCycle": (
        "多个地形/生物群系模组生成顺序互相死锁了",
        "你装了几个同时改世界地形或结构的模组，它们互相抢先后顺序，游戏没法决定先生成谁。",
        [
            "最省事的办法：安装专门修这个问题的轻量模组 **Feature Recycler**。",
            "如果不想加模组，就要排查最近新加的生物群系/结构生成类模组并移出冲突项。",
        ],
        "Worldgen mods caused a feature order cycle",
        "Two or more biome/structure mods added worldgen features in conflicting orders.",
        [
            "Install the **Feature Recycler** mod to resolve feature order cycles automatically.",
        ],
    ),
    "FerriteCoreNeighborTable": (
        "某个模组和内存优化模组 FerriteCore 起了冲突",
        "有模组直接去读游戏底层方块邻居表，碰上了 FerriteCore 的优化导致报错。",
        [
            "打开 `config/ferritecore-mixin.toml`（或 FerriteCore 配置文件），把 `populateNeighborTable` 改成 `false` 后重启游戏。",
        ],
        "A mod conflicts with FerriteCore optimization",
        "A mod tried to access the vanilla state neighbor table directly while FerriteCore optimized it.",
        [
            "Set `populateNeighborTable = false` in FerriteCore's config file.",
        ],
    ),
    "LegacyTooManyIds": (
        "老版本 MC 的方块/物品编号装满了（超过 4096 上限）",
        "1.12.2 及更老的 Minecraft 最多只认 4096 个方块 ID，模组加太多就会爆上限。",
        [
            "1.12.2 请安装 **Roughly Enough IDs (JEID/REID)**，更老版本装 **NotEnoughIDs**，就能突破上限。",
        ],
        "Legacy 4096 block/item ID limit exceeded",
        "Older Minecraft versions cap block IDs at 4096 and this modpack exceeded it.",
        [
            "Install Roughly Enough IDs (for 1.12.2) or NotEnoughIDs (for older versions).",
        ],
    ),
    "McdaMcdwVsClumps": (
        "MC Dungeons 武器/护甲模组和 Forge 版 Clumps 冲突",
        "这几个模组需要的是 Fabric 版经验球合并（Clumps），和 Forge 版不兼容。",
        [
            "最简单：把 **Clumps** 从 mods 里移掉即可（或者移除 MC Dungeons 系列模组）。",
        ],
        "MC Dungeons mods conflict with Forge Clumps",
        "MC Dungeons Weapons/Armors expect the Fabric build of Clumps instead of Forge Clumps.",
        [
            "Remove Clumps (or remove the MC Dungeons mods).",
        ],
    ),
    "MedievalOriginsVsForgeOrigins": (
        "Medieval Origins 6.7+ 不能配 Forge 版起源（Origins）",
        "新版 Medieval Origins 只支持 Fabric 版 Origins，和 Forge 版起源装在一起会直接崩。",
        [
            "把 Medieval Origins 降回 6.6.0，或者删掉 Forge 版 Origins 改走 Connector + Fabric 版 Origins。",
        ],
        "Medieval Origins 6.7+ is incompatible with Forge Origins",
        "Medieval Origins 6.7+ only supports Fabric Origins.",
        [
            "Downgrade Medieval Origins to 6.6.0, or switch Origins to the Fabric build via Connector.",
        ],
    ),
    "WaterMediaVLCMissing": (
        "WaterMedia 模组缺少播放视频用的 VLC 组件",
        "你的电脑系统里没装 VLC 播放器组件，WaterMedia 没法工作。",
        [
            "去官网安装对应你系统的 **VLC 媒体播放器**，或者如果不需要游戏里放视频，直接移除 WaterMedia 模组。",
        ],
        "WaterMedia is missing VLC binaries",
        "WaterMedia requires VLC libraries that are missing on this system.",
        [
            "Install VLC from videolan.org, or remove the WaterMedia mod.",
        ],
    ),
    "GroovyModLoaderIPv6": (
        "GML 模组联网下载映射表被 IPv6 卡住了",
        "GroovyModLoader 启动时走 IPv6 连不上 Mojang 服务器。",
        [
            "在启动器 JVM 参数里加上 `-Djava.net.preferIPv4Stack=true`。",
            "顺手删掉游戏目录下的 `mod_data/gml` 文件夹，再重新启动一次即可。",
        ],
        "GroovyModLoader failed to download mappings over IPv6",
        "GML could not reach Mojang servers via IPv6.",
        [
            "Add `-Djava.net.preferIPv4Stack=true` to JVM arguments, delete `mod_data/gml`, and relaunch.",
        ],
    ),

    # ---- 配置 / 存档 / 世界 / 运行期 ----
    "ServerConfigCorrupted": (
        "存档里的模组配置文件损坏了",
        "上次闪退或断电把存档里的某个 `.toml` 配置文件写坏了，游戏读不出来。",
        [
            "打开 `saves/你崩掉的世界名/`，直接删掉里面的 `serverconfig` 文件夹（不会丢建筑和背包！）。",
            "重新进世界，游戏会自动重新生成一份完好的默认配置。",
        ],
        "A world serverconfig file is corrupted",
        "A .toml config inside your world's serverconfig folder was corrupted.",
        [
            "Delete the `serverconfig` folder inside `saves/<YourWorld>/` (your world/items are safe) and relaunch.",
        ],
    ),
    "ConfigTomlCorrupted": (
        "有个模组的 `.toml` 配置文件损坏了",
        "通常是上次强关游戏或断电把配置文件写成了空文件或乱码。",
        [
            "在游戏目录的 `config/`（或存档的 `serverconfig/`）里找到下面点名的 `.toml` 文件，直接删掉它。",
            "重启游戏后模组会自动重新生成一份干净的配置（不会丢存档）。",
        ],
        "A mod .toml config file is corrupted",
        "A TOML config file became unreadable (usually after an abrupt shutdown).",
        [
            "Delete the named `.toml` file from `config/` or `serverconfig/` so it regenerates cleanly.",
        ],
    ),
    "ConfigJsonCorrupted": (
        "有个 `.json` 配置文件格式坏了",
        "这个 JSON 文件可能写坏了，或者手动修改时多/漏了逗号、引号。",
        [
            "找到下面提到的 `.json` 文件，先复制备份一份，再删掉原文件让游戏重新生成。",
            "如果是你自己改过的配置文件，检查有没有不小心打成中文逗号或漏掉括号。",
        ],
        "A JSON config or data file has broken syntax",
        "A JSON file could not be parsed due to corruption or syntax errors.",
        [
            "Back up and delete the named `.json` file to regenerate defaults, or fix its JSON syntax.",
        ],
    ),
    "WorldDataCorrupted": (
        "存档文件或地图区块数据损坏了",
        "世界存档的 `level.dat` 或某个区块文件写入不完整，游戏加载到那块地图时崩了。",
        [
            "动手前先把整个 `saves/` 文件夹复制备份一份！",
            "如果一进档就崩，试着把存档里的 `level.dat_old` 改名为 `level.dat` 覆盖坏文件。",
            "如果是走到某块区域才崩，用区块工具删掉日志里指出的坏区块，或恢复最近的存档备份。",
        ],
        "World save or chunk data is corrupted",
        "Part of your world save (`level.dat` or a region chunk) is damaged.",
        [
            "Back up your entire `saves/` folder first!",
            "Try renaming `level.dat_old` to `level.dat`, or reset the bad chunk / restore a backup.",
        ],
    ),
    "SessionLockConflict": (
        "存档被另一个程序锁住了，进不去",
        "后台还有没关干净的 Minecraft 进程，或者网盘同步工具正占着你的存档文件。",
        [
            "打开任务管理器，把残留的 `java.exe` / `javaw.exe` 全部结束掉。",
            "如果把游戏放在 OneDrive / 同步盘里，先暂停同步。",
            "确认游戏全关后，去存档目录里删掉 `session.lock` 这个小文件再重进。",
        ],
        "Your world save is locked by another process",
        "Another Minecraft/Java process or cloud sync tool is holding `session.lock`.",
        [
            "End any leftover `java.exe`/`javaw.exe` processes in Task Manager, pause cloud sync, and delete `session.lock`.",
        ],
    ),
    "ErroringEntityOrBlockEntity": (
        "世界里有个生物或机器方块出 Bug 了，一加载到它就崩",
        "存档本身大概率没坏，只是地图某个坐标上的特定生物或模组方块在更新/渲染时疯狂报错。",
        [
            "如果是渲染崩溃，先关掉光影测试；如果还是崩，临时装一个 **Neruina** 模组，它会自动冻住坏掉的生物/方块让你先进存档拆掉它。",
            "Forge/NeoForge 也可以按专业详情在 `forge-server.toml` / `neoforge-server.toml` 里临时把自动清理坏实体/坏方块的开关设为 `true`，进档清掉后再改回 `false`。",
        ],
        "A specific mob or block entity in your world is crashing",
        "One entity or modded machine at the listed coordinates is throwing errors every tick or frame.",
        [
            "If it's a rendering crash, try turning off shaders first.",
            "Temporarily install **Neruina** (or enable Forge/NeoForge `removeErroringEntities` / `removeErroringBlockEntities`) to enter the world and remove it.",
        ],
    ),
    "ServerTickWatchdog": (
        "游戏主逻辑卡死太久，被看门狗强制关掉了",
        "世界逻辑卡了超过 60 秒一动不动，游戏以为彻底死机就自己中止了。",
        [
            "先检查是不是给游戏分的内存太小导致疯狂卡顿，或有刷怪塔/机器/世界生成把 CPU 跑满了。",
            "看专业详情里 `Server thread` 卡在哪个模组上，那就是罪魁祸首。",
            "如果只是刚建世界生成慢，可以在 `server.properties` 里把 `max-tick-time` 调大一点。",
        ],
        "The server froze for too long and was force-stopped",
        "A single server tick exceeded the watchdog timeout (usually 60 seconds).",
        [
            "Check if RAM is too low or a mod/worldgen/farm stalled the server thread.",
            "Raise `max-tick-time` in `server.properties` if world generation is just slow.",
        ],
    ),
    "ModernFixWatchDog": (
        "本地单人世界卡死（疑似死锁），被 ModernFix 截停了",
        "单人存档后台逻辑卡住不动了，通常是两个模组互相等待谁也不让谁。",
        [
            "如果刚才没有用创世神（WorldEdit）一次改几百万个方块，重启游戏看看是否偶发。",
            "如果每次走到同一个地方必卡死，重点排查最近新增或更新的模组。",
        ],
        "Integrated server froze / deadlocked",
        "ModernFix detected that your singleplayer world stopped responding for too long.",
        [
            "Restart if it was a one-off freeze; if repeatable at one spot, suspect recently added mods.",
        ],
    ),
    "DatapackOrRecipeError": (
        "数据包、合成配方或标签加载失败",
        "常见于迁移整合包或删了某个模组后，存档里的数据包或魔改脚本还在引用已经被删掉的物品。",
        [
            "检查存档里的 `datapacks/` 文件夹和 `kubejs/`、`scripts/` 脚本，看看是不是引用了已经移走的模组。",
            "把缺失的模组补回去，或者清理掉失效的数据包/魔改脚本。",
        ],
        "Datapack, recipe, or tag failed to load",
        "A datapack or script references missing items/blocks (often after removing mods).",
        [
            "Check your world's `datapacks/` and pack scripts for references to removed mods.",
        ],
    ),
    "KubeJSDataPack": (
        "整合包的 KubeJS 魔改数据包出错了",
        "KubeJS 提供的自定义数据包没法正常读取，通常是文件损坏或删减模组导致的。",
        [
            "如果是玩现成的整合包且你没动过脚本，重新下载/修复整合包。",
            "如果自己删过模组，需要同步修改或删掉引用了那个模组的 KubeJS 脚本。",
        ],
        "KubeJS datapack failed to parse",
        "A KubeJS resource/data file failed to load (damaged pack or removed mod reference).",
        [
            "Repair/reinstall the modpack, or fix the KubeJS script referencing removed mods.",
        ],
    ),
    "KubeJsScriptError": (
        "KubeJS 魔改脚本里有报错",
        "在 KubeJS 专门的日志里发现了脚本运行错误（虽然不一定立刻闪退，但会导致配方失效或游戏异常）。",
        [
            "看下面摘出来的报错行，里面标了出错的 `.js` 文件名和行号。",
            "如果刚删改过模组，往往是脚本里写死的某个物品找不到了。",
        ],
        "KubeJS script errors detected",
        "Errors were logged in KubeJS scripts, which may break recipes or cause crashes.",
        [
            "Inspect the listed `.js` script file and line number (often caused by removed mods).",
        ],
    ),
    "CraftTweakerScriptError": (
        "CraftTweaker 魔改脚本报错了",
        "`scripts/` 里的 ZenScript 配方脚本运行出错，通常是模组变动后旧物品 ID 失效。",
        [
            "打开专业详情里提到的 `.zs` 脚本文件，修正或注释掉报错那一行。",
        ],
        "CraftTweaker script errors detected",
        "ZenScript errors were found in `crafttweaker.log`.",
        [
            "Inspect and fix the `.zs` script line shown in the details.",
        ],
    ),
    "ResourceLocationException": (
        "资源名字里有非法字符（常见于系统语言或模组拼写错）",
        "游戏加载物品/方块贴图名字时撞见了不允许的符号，在部分非英语系统上会触发字母大小写转换坑。",
        [
            "先在启动器 JVM 参数里加上：`-Duser.language=en -Duser.region=US`，绝大多数情况立刻就能好。",
            "加完还崩的话，说明就是对应模组自己把名字写错了，更新或移除那个模组。",
        ],
        "Invalid characters in a Minecraft resource name",
        "A resource ID contained illegal characters (often triggered by system locale conversion).",
        [
            "Add `-Duser.language=en -Duser.region=US` to your JVM arguments first.",
            "If it persists, update or remove the mod that registered the invalid name.",
        ],
    ),

    # ---- 网络 / 权限 / 系统 ----
    "PacketCodecOrNetworkError": (
        "联机数据包解析出错或单次发包太大，被踢下线了",
        "客户端和服务端对某个模组数据的格式理解不一致，或者你身上装了太多复杂数据物品（比如塞满东西的背包/潜影盒）。",
        [
            "先确认客户端和服务端装的模组和版本号一模一样。",
            "如果提示 NBT/数据包太大，服务端和客户端同时装上 **Packet Fixer** 或 **XL Packets** 模组一般就能解决。",
        ],
        "Network packet error or packet too large",
        "Client and server disagreed on a mod packet format, or an item/inventory NBT payload was too large.",
        [
            "Make sure client and server have identical mod versions.",
            "If the error says NBT/packet too big, install **Packet Fixer** or **XL Packets** on both sides.",
        ],
    ),
    "ModRegistryMismatch": (
        "客户端和服务端的模组或配置没对齐",
        "两边注册的方块/物品清单不一样，服务端拒绝让你进服。",
        [
            "把客户端的 `mods` 和 `config` 文件夹同步成和服务端完全一致的版本。",
            "如果刚升级完整合包，确认服务端和客户端都已经更新到了同一版。",
        ],
        "Client and server mods/configs don't match",
        "The server rejected the connection because registered blocks/items/mods differ.",
        [
            "Sync `mods/` and `config/` so client and server match exactly.",
        ],
    ),
    "PortAlreadyInUse": (
        "开服用的网络端口被占了",
        "电脑上已经有一个程序占着 25565（或你设的端口），新的服务端绑不上去。",
        [
            "去任务管理器看看是不是还有一个旧的服务端 `java.exe` 没关掉，先结束它。",
            "或者打开 `server.properties` 把 `server-port` 换个数字（比如 `25566`），且 `server-ip` 留空。",
        ],
        "Server port is already in use",
        "Another program (often an old server instance) is already using that port.",
        [
            "Close any running Java server in Task Manager, or change `server-port` in `server.properties`.",
        ],
    ),
    "SslOrAuthCertificateError": (
        "联网安全证书校验失败",
        "Java 不认对方网站的 HTTPS 证书，常见于特别老的 Java 8 或者电脑系统时间不对。",
        [
            "把 Java 8 升级到最新小版本（如 Adoptium 8u401+）。",
            "核对 Windows 右下角日期时间是否准确，并检查有没有开代理/抓包软件拦截了网络。",
        ],
        "HTTPS / SSL certificate handshake failed",
        "Java could not verify the server's SSL certificate (common on old Java 8 builds or wrong system clock).",
        [
            "Update Java (especially old Java 8), verify your system clock, and check proxy tools.",
        ],
    ),
    "DiskSpaceEnded": (
        "硬盘空间满了！",
        "游戏所在的磁盘已经写不下任何新文件了（连存档和日志都存不进去）。",
        [
            "立刻去清理游戏所在盘符（以及 C 盘）的空间，至少腾出几个 GB 再重新启动游戏。",
        ],
        "Your disk is full",
        "There is no free space left on the drive to save files or logs.",
        [
            "Free up several gigabytes of disk space and relaunch.",
        ],
    ),
    "UsedByAnotherProcess": (
        "有个游戏文件正被别的程序占着，改不了",
        "另一个进程锁住了配置文件，游戏读写时被 Windows 拦住了。",
        [
            "检查是不是不小心多开了一个游戏窗口，或者你用记事本打开了那个配置文件没关。",
            "找不到谁占着的话，直接重启一次电脑最省事。",
        ],
        "A game file is locked by another program",
        "Windows blocked access because another process is using the file.",
        [
            "Close any extra Minecraft window or text editor holding the file, or reboot Windows.",
        ],
    ),
    "AccessDeniedOrAntivirus": (
        "Windows 权限不够，或被杀毒软件误拦了",
        "系统拒绝让游戏读写某个文件，经常是因为游戏放在 `C:\\Program Files` 或被 Windows Defender 拦了。",
        [
            "把游戏/整合包挪到普通盘符（比如 `D:\\Games\\Minecraft`），别放在 C 盘系统受保护目录里。",
            "打开 Windows 安全中心或杀毒软件，看看隔离区/「受控文件夹访问」有没有拦下游戏，把游戏目录加白名单。",
        ],
        "File access denied (permissions or antivirus)",
        "Windows or antivirus software blocked Minecraft from accessing a file.",
        [
            "Move the game out of protected folders like `Program Files` and whitelist it in your antivirus.",
        ],
    ),
    "JnaPermissionIssue": (
        "启动器权限装歪了（用管理员权限装出来的坑）",
        "以前用管理员身份安装过启动器，导致普通模式下游戏拿不到运行权限。",
        [
            "卸载当前启动器，**不要**右键「以管理员身份运行」，用普通方式重新安装即可（或换个启动器）。",
        ],
        "Launcher permission issue (installed as Administrator)",
        "Running/installing the launcher as Administrator caused JNA permission failures.",
        [
            "Reinstall the launcher normally without Administrator privileges.",
        ],
    ),
    "WasClosedByWindows": (
        "加载时点了窗口导致 Windows 以为游戏无响应并强关了",
        "整合包加载很慢时窗口变白是正常的，期间狂点鼠标或点「关闭程序」会直接把游戏杀掉。",
        [
            "启动整合包时耐心等它读条，画面变白也**别乱点窗口、别按键盘、别点结束进程**，等一两分钟通常就进去了。",
        ],
        "Windows closed the game because it looked unresponsive",
        "Clicking the window while a heavy modpack is loading triggers Windows' 'Not Responding' kill dialog.",
        [
            "Let the modpack finish loading without clicking the window or clicking 'Close program'.",
        ],
    ),
    "PhysX_64": (
        "真实物理模组（Physics Mod）的底层物理引擎崩了",
        "Physics Mod 自带的 `PhysX_64.dll` 发生了原生闪退。",
        [
            "先在 Physics Mod 设置里关掉海洋/布料/粒子等吃配置的物理特效，或直接临时移除 Physics Mod。",
        ],
        "Physics Mod native engine (PhysX) crashed",
        "The Physics Mod's native `PhysX_64.dll` crashed.",
        [
            "Disable heavy physics features in Physics Mod settings, or remove the Physics Mod.",
        ],
    ),
    "LibGLFWDotSo": (
        "Linux 系统的图形窗口库（libglfw.so）出了兼容问题",
        "Linux 下自带的 GLFW 库在你的桌面环境（常见于 Wayland）里崩了。",
        [
            "安装系统官方源里最新的 GLFW 库，并按专业详情在 JVM 参数里指定 `-Dorg.lwjgl.glfw.libname=...`。",
        ],
        "Linux GLFW library crash",
        "The bundled `libglfw.so` crashed on your Linux desktop environment.",
        [
            "Install your distro's latest GLFW library and point `-Dorg.lwjgl.glfw.libname` to it.",
        ],
    ),
    "LibOpenALDotSo": (
        "Linux 系统的音频库（libopenal.so）崩了",
        "游戏自带的 Linux OpenAL 音频库和当前系统不兼容。",
        [
            "安装系统自带的最新 OpenAL 库，并在 JVM 参数里指定 `-Dorg.lwjgl.openal.libname=...`。",
        ],
        "Linux OpenAL audio library crash",
        "The bundled `libopenal.so` crashed on your Linux system.",
        [
            "Use your distro's OpenAL library via `-Dorg.lwjgl.openal.libname`.",
        ],
    ),
    "MacJDK": (
        "苹果芯片（M1/M2/M3）上的自带 Java 有已知闪退 Bug",
        "微软构建的 17.0.8+ Java 在 Apple Silicon 电脑上容易触发底层崩溃。",
        [
            "去 Azul Zulu 官网下载适配 Apple Silicon（ARM64）的 `.dmg` 版 Java，装完后在启动器里切换过去即可。",
        ],
        "Apple Silicon JDK crash",
        "The bundled Java build has a known crash on Apple Silicon (M1/M2/M3) Macs.",
        [
            "Install an Apple Silicon (ARM64) Azul Zulu JDK and select it in your launcher.",
        ],
    ),
    "MacOSIncompatibleShaderDriverIssue": (
        "这个光影包不兼容 macOS 显卡驱动",
        "苹果系统的 OpenGL 驱动本身有历史限制，跑不了部分高级光影包。",
        [
            "关掉当前光影，或换成明确标注支持 macOS 的轻量光影包。",
        ],
        "Shaderpack incompatible with macOS",
        "macOS's OpenGL driver does not support this shaderpack.",
        [
            "Disable shaders or switch to a macOS-compatible shaderpack.",
        ],
    ),
}


def _explain_generic_summary(reason_name, plain_msg, zh):
    """为 report_parser 产出的「崩溃报告摘要 / 日志异常摘要 / JVM 原生崩溃摘要」生成大白话。"""
    culprits = _extract_culprits(plain_msg, limit=4)

    # 尝试识别是否来自「加载失败的模组」「嫌疑模组」「Mixin 注入」「原生崩溃」
    low_title = reason_name.lower()
    if "原生崩溃" in reason_name or "native crash" in low_title or "nativecrash" in low_title:
        if zh:
            return PlainExplanation(
                title="Java 底层直接闪退了（非普通模组报错）",
                summary="游戏还没来得及生成普通崩溃日志，底层显卡驱动、系统组件或 Java 自己先崩了。",
                steps=[
                    "先看下方专业详情里的「出错帧 (Problematic frame)」：带 `nv`/`ati`/`ig`/`gl` 字样基本是显卡驱动，去显卡官网更新驱动。",
                    "如果电脑有内存超频（XMP），先恢复默认测一次；同时建议把 Java 换成最新 Adoptium 17 或 21。",
                ],
                culprits=culprits,
            )
        return PlainExplanation(
            title="Native JVM / driver crash",
            summary="The game crashed at the native OS/driver/JVM level before Java could catch it.",
            steps=[
                "Check the Problematic frame in details (GPU DLLs mean updating graphics drivers).",
                "Try a fresh Adoptium JDK 17/21 and test with RAM overclocks disabled.",
            ],
            culprits=culprits,
        )

    if "模组加载失败" in reason_name or "mod loading" in low_title:
        if zh:
            return PlainExplanation(
                title="开机加载模组时翻车了",
                summary="游戏在启动界面加载某个具体模组时直接失败，没能进入主菜单。",
                steps=[
                    "优先看下方标红的失败模组名字：核对它是不是下错了游戏版本，或者少了它的前置库。",
                    "把那个出错的模组先从 `mods` 文件夹移出去试一次，如果能正常启动就说明是它（换个版本或放弃它）。",
                    "如果专业详情里还提到光影或渲染模组冲突，先关掉光影排查。",
                ],
                culprits=culprits,
            )
        return PlainExplanation(
            title="A mod failed to load at startup",
            summary="Minecraft stopped on the loading screen because a specific mod threw an error.",
            steps=[
                "Check the failed mod highlighted in details for missing dependencies or wrong MC version.",
                "Move that mod out of mods/ temporarily to confirm.",
            ],
            culprits=culprits,
        )

    # 按崩溃阶段关键词做大白话归类
    if any(k in low_title for k in ("rendering", "tesselating")):
        if zh:
            return PlainExplanation(
                title="画游戏画面的时候崩了（渲染故障）",
                summary="游戏在画某个方块、生物、物品或界面时出错，最常见是光影、渲染优化模组和普通模组打架。",
                steps=[
                    "先临时把光影关掉测试——渲染崩溃有一大半都是光影或 Oculus/Iris 引起的。",
                    "关光影还崩的话，重点排查下方「嫌疑模组 / 堆栈涉及模组」里排在最前面的 1～2 个模组。",
                ],
                culprits=culprits,
            )
        return PlainExplanation(
            title="Crashed while rendering graphics",
            summary="The game crashed while drawing a block, mob, item, or screen—often a shader or rendering mod conflict.",
            steps=[
                "Turn off shaders first to see if the crash stops.",
                "Otherwise inspect the top suspected mods listed in details.",
            ],
            culprits=culprits,
        )

    if any(k in low_title for k in ("ticking", "world", "chunk")):
        if zh:
            return PlainExplanation(
                title="游玩世界更新时崩了（某个生物/方块/区块出错）",
                summary="游戏在正常推进世界时间、生成新地形或更新某个生物/机器时遇到了异常。",
                steps=[
                    "优先看下方「重点检查对象」和专业详情里点名的模组，确认它们是不是最新稳定版。",
                    "如果每次一进这个存档就秒退，先备份存档，再尝试临时加 **Neruina** 模组把出错对象隔离开。",
                ],
                culprits=culprits,
            )
        return PlainExplanation(
            title="Crashed while updating the world",
            summary="Something inside your world (a mob, block entity, or chunk generator) threw an error.",
            steps=[
                "Check the suspected mods in details for updates or conflicts.",
                "Back up your save; if you crash immediately upon joining, try **Neruina** to isolate the bad entity/block.",
            ],
            culprits=culprits,
        )

    if zh:
        return PlainExplanation(
            title="发现异常调用栈，原因仍需确认",
            summary="日志记录了异常，但仅凭调用栈不能断定是某个模组引起的。",
            steps=[
                "先看专业详情中最深层的异常，再核对附近的调用位置和涉及的模组。",
                "在实例副本里逐项验证最近的改动，避免直接删除模组或存档。",
            ],
            culprits=culprits,
        )
    return PlainExplanation(
        title="An exception was recorded",
        summary="A stack trace alone does not identify a faulty mod.",
        steps=[
            "Check the deepest cause and the nearby stack frames in the details.",
            "Verify recent changes one at a time on a copy of the instance.",
        ],
        culprits=culprits,
    )


def _specific_summary(name, message, summary, zh):
    """大白话模式看不到专业详情，保留最有用的一条具体线索。"""
    if name == "MissingRuntimeClass":
        match = re.search(r"(?:NoClassDefFoundError|ClassNotFoundException): ([\w.$]+)", message)
        if match:
            return (("找不到类 %s。" if zh else "Missing class: %s. ") % match[1][:160]) + summary
    elif name == "ModRequirements":
        row = next((line.strip() for line in message.splitlines() if " → " in line), "")
        if row:
            return summary + " " + row[:200]
    elif name == "FabricDependencyError":
        row = next((line.strip() for line in message.splitlines()
                    if line.strip().startswith(("- Install ", "- Replace ", "- Remove ", "- Mod "))), "")
        if row:
            return summary + " " + row[2:202]
    elif name == "UnsupportedClassVersion":
        versions = re.findall(r"Java\s+(\d+)\b", message)
        if len(versions) >= 2 and ("游戏主类" in message or "Game class" in message):
            return (("游戏需要 Java %s，但启动器实际使用 Java %s。" if zh else
                     "The game requires Java %s, but the launcher is using Java %s.") % tuple(versions[:2]))
    return summary


def explain_finding(reason_name, message, language="zh"):
    """把任意一条 Finding（标题 + 原始 RichText 消息）转成大白话 PlainExplanation。"""
    zh = (language != "en")
    plain_msg = _strip_html(message)
    culprits = _extract_culprits(plain_msg, limit=4)

    entry = _RULE_PLAIN_MAP.get(str(reason_name or ""))
    if entry is not None:
        zh_title, zh_sum, zh_steps, en_title, en_sum, en_steps = entry
        return PlainExplanation(
            title=zh_title if zh else en_title,
            summary=_specific_summary(reason_name, plain_msg, zh_sum if zh else en_sum, zh),
            steps=list(zh_steps if zh else en_steps),
            culprits=culprits,
        )
    return _explain_generic_summary(str(reason_name or ""), plain_msg, zh)


def build_overview_plain(findings, language="zh"):
    """把全部命中结论汇总成顶部一段「30 秒看懂结论」大白话总览（供顶置总览卡与复制报告用）。"""
    zh = (language != "en")
    if not findings:
        return None
    # 不同自选项可能来自完全不同的整合包。每组只列首要结论，不给它们推断共同原因。
    by_input = {}
    for item in findings:
        if isinstance(item, dict) and item.get("input"):
            by_input.setdefault(item["input"], item)
    if len(by_input) > 1:
        lines = []
        for number in sorted(by_input)[:4]:
            item = by_input[number]
            exp = explain_finding(item["title"], item["message"], language=language)
            lines.append("<strong>[%d] %s</strong> — %s" % (number, _esc(exp.title), _esc(exp.summary)))
        if len(by_input) > 4:
            lines.append("其余来源请查看下方卡片。" if zh else "See the cards below for the other sources.")
        return {"title": "按来源查看诊断结果" if zh else "Findings by source", "message": "\n".join(lines)}

    # 日志摘要是佐证，静态检查是潜在风险。都不应算成另一条崩溃原因。
    if isinstance(findings[0], dict) and findings[0].get("kind"):
        findings = [item for item in findings if item.get("kind") == findings[0]["kind"]]
        kind = findings[0]["kind"]
    else:
        kind = "rule"
    explanations = []
    for item in findings:
        if isinstance(item, dict):
            name = item.get("title") or item.get("reason_name") or ""
            msg = item.get("message") or ""
        else:
            name = getattr(item, "reason_name", "")
            msg = getattr(item, "message", "")
        explanations.append(explain_finding(name, msg, language=language))

    top = explanations[0]
    all_culprits = []
    seen = set()
    for exp in explanations:
        for c in exp.culprits:
            low = c.lower()
            if low not in seen:
                seen.add(low)
                all_culprits.append(c)

    if zh:
        label = {"health": "实例检查（不一定与本次崩溃有关）", "summary": "日志线索"}.get(kind, "最可能的原因")
        lines = ["<strong>%s：</strong>%s —— %s" % (label, _esc(top.title), _esc(top.summary))]
        if len(explanations) > 1:
            others = "、".join(e.title for e in explanations[1:4])
            more = " 等共 %d 个问题" % len(explanations) if len(explanations) > 4 else ""
            lines.append("<strong>另外还查出：</strong>%s%s" % (_esc(others), _esc(more)))
        if all_culprits:
            lines.append("<strong>优先检查这些文件：</strong><strong style='color: red;'>%s</strong>"
                         % _esc("、".join(all_culprits[:5])))
        if top.steps:
            lines.append("<strong>第一步建议先做：</strong>%s" % _esc(top.steps[0]))
        return {
            "title": "💡 大白话总览（先看这里）",
            "message": "\n".join(lines),
        }

    label = {"health": "Instance check (not necessarily related)", "summary": "Log evidence"}.get(kind, "Most likely cause")
    lines = ["<strong>%s:</strong> %s — %s" % (label, _esc(top.title), _esc(top.summary))]
    if len(explanations) > 1:
        others = ", ".join(e.title for e in explanations[1:4])
        lines.append("<strong>Also detected:</strong> %s" % _esc(others))
    if all_culprits:
        lines.append("<strong>Check these files first:</strong> <strong style='color: red;'>%s</strong>"
                     % _esc(", ".join(all_culprits[:5])))
    if top.steps:
        lines.append("<strong>First step to try:</strong> %s" % _esc(top.steps[0]))
    return {
        "title": "💡 Quick Plain-English Overview",
        "message": "\n".join(lines),
    }
