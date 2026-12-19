# -*- coding: utf-8 -*-
# core/crash_analyser/mod_health.py
"""实例 mods/ 静态健康诊断（纯离线，不依赖日志是否记录下来）。

在启动早期崩溃、或者尚未进游戏/日志被截断时，直接扫描实例的 mods/*.jar 可以精准发现：
  1. 损坏或空字节的 .jar 文件（BadZipFile / 0 字节 / ZIP 尾记录损坏）
  2. 同一 mod_id 重复安装（含多个不同版本 jar 并存）
  3. 跨加载器混装（在明确已知加载器的实例里，把纯 Fabric jar 放进 Forge/NeoForge 且无 Sinytra Connector，
     或把纯 Forge/NeoForge jar 放进 Fabric/Quilt）
  4. 已知高危/互斥模组组合（如同时装了 Sodium + Embeddium / Rubidium，或装了 Iris + Oculus，
     或装了 OptiFine + Sodium/Embeddium/Rubidium/Oculus/Iris）
  5. Java 主版本与 Minecraft 主版本明显不匹配（如 MC 1.20.5+ 却用了 Java 17，或 MC 1.18~1.20.4 用了 Java 8）

约束：
  * 不碰 UI / 不 import Qt / 不联网；
  * 宁可精准不误报：跨加载器检查会跳过多加载器/通用库 jar（同时含多种元数据或无加载器元数据），
    仅在有明确加载器且 jar 元数据单一冲突时才报。
"""

import html
import re
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .versions import is_greater_than_or_equal, is_lower


# 多加载器/基础设施常见忽略 ID（比如部分库或元数据占位名）
_DUP_IGNORE_IDS = frozenset({
    "minecraft", "forge", "neoforge", "fabricloader", "fabric", "fabric-api",
    "quilt_loader", "java", "examplemod", "unknown",
})

# 已知必然互斥的模组对：(mod_a, mod_b, zh_desc, en_desc)
_CONFLICT_PAIRS = (
    (
        "optifine", "sodium",
        "OptiFine 与 Sodium（钠）底层渲染管线完全冲突，必须二选一（推荐保留 Sodium + Iris）。",
        "OptiFine and Sodium conflict completely at the rendering pipeline level; remove OptiFine.",
    ),
    (
        "optifine", "embeddium",
        "OptiFine 与 Embeddium 底层渲染管线完全冲突，必须移除 OptiFine（光影请改用 Oculus）。",
        "OptiFine and Embeddium conflict completely; remove OptiFine and use Oculus for shaders.",
    ),
    (
        "optifine", "rubidium",
        "OptiFine 与 Rubidium 底层渲染管线完全冲突，必须移除 OptiFine（且建议将 Rubidium 换为 Embeddium）。",
        "OptiFine and Rubidium conflict completely; remove OptiFine and switch Rubidium to Embeddium.",
    ),
    (
        "optifine", "iris",
        "OptiFine 与 Iris Shaders 均接管光影管线，不能同时安装。",
        "OptiFine and Iris Shaders both replace the shader pipeline and cannot coexist.",
    ),
    (
        "optifine", "oculus",
        "OptiFine 与 Oculus 均接管光影管线，不能同时安装，请移除 OptiFine。",
        "OptiFine and Oculus both replace the shader pipeline; remove OptiFine.",
    ),
    (
        "embeddium", "rubidium",
        "Embeddium 是 Rubidium 的继任分支，两者不能同时安装，请移除 Rubidium。",
        "Embeddium is a fork/replacement of Rubidium; remove Rubidium.",
    ),
    (
        "embeddium", "sodium",
        "Embeddium 与 Sodium 功能重复且包结构重叠，不能同时安装。",
        "Embeddium and Sodium duplicate each other and cannot coexist.",
    ),
    (
        "rubidium", "sodium",
        "Rubidium 与 Sodium 功能重复且冲突，不能同时安装。",
        "Rubidium and Sodium duplicate each other and conflict.",
    ),
    (
        "oculus", "iris",
        "Oculus 是 Iris 的 Forge 移植版，不能与 Iris 同时安装。",
        "Oculus is the Forge port of Iris and cannot be installed alongside Iris.",
    ),
    (
        "lithium", "radium",
        "Radium / Canary 是 Lithium 的 Forge 移植版，与 Lithium 重复冲突。",
        "Radium is the Forge port of Lithium and conflicts with Lithium.",
    ),
    (
        "radium", "canary",
        "Radium 与 Canary 均为 Lithium 的 Forge 移植版，不能同时安装。",
        "Radium and Canary are both Forge ports of Lithium and cannot coexist.",
    ),
    (
        "lithium", "canary",
        "Canary 是 Lithium 的 Forge 移植版，不能与 Lithium 同时安装。",
        "Canary is a Forge port of Lithium and cannot coexist with Lithium.",
    ),
    (
        "phosphor", "starlight",
        "Phosphor 与 Starlight 均重写原版光照引擎，必然冲突，请二选一（1.20+ 均不再需要）。",
        "Phosphor and Starlight both replace the lighting engine and conflict; pick one (neither is needed on 1.20+).",
    ),
    (
        "chlorine", "embeddium",
        "Chlorine 与 Embeddium 同为 Sodium 移植版，不能同时安装。",
        "Chlorine and Embeddium are both Sodium ports and conflict.",
    ),
    (
        "xenon", "embeddium",
        "Xenon 与 Embeddium 同为 Sodium 移植版，不能同时安装。",
        "Xenon and Embeddium are both Sodium ports and conflict.",
    ),
)


@dataclass
class StaticIssue:
    reason_name: str
    message: str
    priority: int = 100
    actions: list = field(default_factory=list)


def _esc(text):
    return html.escape(str(text or ""), quote=False)


def _jar_loader_tags(jar_path):
    """检查单个 jar 内含哪些加载器元数据，返回 (is_valid_zip, tags_set)。"""
    try:
        with zipfile.ZipFile(jar_path, "r") as zf:
            return True, loader_tags(zf)
    except (OSError, zipfile.BadZipFile):
        return False, set()


def loader_tags(zf):
    """从已打开的 JAR 识别加载器，复用 ZIP 中央目录。"""
    names = zf.NameToInfo
    tags = set()
    if "fabric.mod.json" in names:
        tags.add("Fabric")
    if "quilt.mod.json" in names:
        tags.add("Quilt")
    if "META-INF/neoforge.mods.toml" in names:
        tags.add("NeoForge")
    if "META-INF/mods.toml" in names or "mcmod.info" in names:
        tags.add("Forge")
    # 某些早期 Forge 1.20.4+/NeoForge 兼用 META-INF/mods.toml，读取 loader 声明区分
    if "META-INF/mods.toml" in names and "NeoForge" not in tags:
        try:
            toml_txt = zf.read("META-INF/mods.toml").decode("utf-8", errors="replace")
            if re.search(r'modId\s*=\s*["\']neoforge["\']', toml_txt, re.IGNORECASE):
                tags.add("NeoForge")
        except Exception:
            pass
    return tags


def _parse_java_major(java_version):
    if not java_version:
        return None
    m = re.match(r"(\d+)(?:\.(\d+))?", str(java_version).strip())
    if not m:
        return None
    first = int(m.group(1))
    if first == 1 and m.group(2):
        return int(m.group(2))
    return first


def _check_java_mc_mismatch(ctx, zh):
    """检查 MC 版本与 Java 主版本是否严重不兼容。"""
    mc = ctx.minecraft_version
    java_ver = ctx.java_version
    if not mc or not java_ver:
        return None
    major = _parse_java_major(java_ver)
    if major is None:
        return None

    # 仅判断确定不兼容的硬边界：
    # - MC >= 1.20.5 需要 Java 21+
    # - MC 1.18 ~ 1.20.4 需要 Java 17+（用 Java 8/11 必崩）
    # - MC 1.17 需要 Java 16+
    # - MC <= 1.16.5 且 Forge 需要 Java 8~15（用 Java 17+ 常在 Forge 1.16.5/1.12.2 炸裂）
    problem = None
    if is_greater_than_or_equal(mc, "1.20.5") and major < 21:
        if zh:
            problem = (
                "Minecraft <strong>%s</strong> 需要 <strong>Java 21</strong> 或更高版本，"
                "但检测到当前使用的是 <strong>Java %s</strong>（%s）。\n\n"
                "请在启动器中将此实例的 Java 切换为 <strong>Java 21</strong> 后重启游戏。"
                % (_esc(mc), major, _esc(java_ver))
            )
        else:
            problem = (
                "Minecraft <strong>%s</strong> requires <strong>Java 21</strong> or newer, "
                "but <strong>Java %s</strong> (%s) was detected.\n\n"
                "Please switch this instance's Java runtime to <strong>Java 21</strong>."
                % (_esc(mc), major, _esc(java_ver))
            )
    elif is_greater_than_or_equal(mc, "1.18") and is_lower(mc, "1.20.5") and major < 17:
        if zh:
            problem = (
                "Minecraft <strong>%s</strong> 需要 <strong>Java 17</strong> 或更高版本，"
                "但检测到当前使用的是 <strong>Java %s</strong>（%s）。\n\n"
                "请在启动器中将 Java 切换为 <strong>Java 17</strong>。"
                % (_esc(mc), major, _esc(java_ver))
            )
        else:
            problem = (
                "Minecraft <strong>%s</strong> requires <strong>Java 17</strong> or newer, "
                "but <strong>Java %s</strong> (%s) was detected.\n\n"
                "Please switch Java to <strong>Java 17</strong>."
                % (_esc(mc), major, _esc(java_ver))
            )
    elif is_lower(mc, "1.17") and ctx.loader == "Forge" and major >= 17:
        if zh:
            problem = (
                "Minecraft <strong>%s (Forge)</strong> 与 <strong>Java %s</strong>（%s）存在严重不兼容"
                "（旧版 Forge 依赖 Java 8/11 内部 API）。\n\n"
                "建议在启动器中切换为 <strong>Java 8</strong>（1.12.2 及更早）或 <strong>Java 8 / 11</strong>（1.16.5）。"
                % (_esc(mc), major, _esc(java_ver))
            )
        else:
            problem = (
                "Minecraft <strong>%s (Forge)</strong> is incompatible with <strong>Java %s</strong> (%s).\n\n"
                "Please switch Java to <strong>Java 8</strong> (1.12.2 and earlier) or <strong>Java 8/11</strong> (1.16.5)."
                % (_esc(mc), major, _esc(java_ver))
            )

    if not problem:
        return None
    return StaticIssue(
        reason_name="JavaMcVersionMismatch",
        message=problem,
        priority=1500,
    )


def scan_instance_health(ctx, language="zh"):
    """对实例目录与上下文做纯离线静态健康检查，返回 StaticIssue 列表。"""
    zh = (language != "en")
    issues = []

    # 1. Java 与 MC 版本不匹配检查（即使没有 mods 目录也能做）
    jv_issue = _check_java_mc_mismatch(ctx, zh)
    if jv_issue is not None:
        issues.append(jv_issue)

    mods_dir = Path(ctx.mods_folder) if getattr(ctx, "mods_folder", None) else None
    mods = list(getattr(ctx, "mods", None) or ())

    # 2. 损坏 / 0 字节 JAR 检查 + 跨加载器混装检查
    corrupted = []
    wrong_loader = []
    has_connector = any(
        (m.mod_id or "").lower() in ("connector", "connectormod")
        or "connector" in (m.jar_name or "").lower()
        for m in mods
    )
    if mods_dir is not None and mods_dir.is_dir():
        jar_health = getattr(ctx, "jar_health", {})
        for jar in sorted(mods_dir.glob("*.jar")):
            valid, tags = jar_health.get(jar) or _jar_loader_tags(jar)
            if not valid:
                corrupted.append(jar.name)
                continue
            if not tags or not ctx.loader:
                continue
            if ctx.loader == "Forge" and not has_connector:
                if "Forge" not in tags and "NeoForge" not in tags and ("Fabric" in tags or "Quilt" in tags):
                    wrong_loader.append((jar.name, "/".join(sorted(tags))))
            elif ctx.loader == "NeoForge" and not has_connector:
                if "NeoForge" not in tags and "Forge" not in tags and ("Fabric" in tags or "Quilt" in tags):
                    wrong_loader.append((jar.name, "/".join(sorted(tags))))
            elif ctx.loader in ("Fabric", "Quilt"):
                if "Fabric" not in tags and "Quilt" not in tags and ("Forge" in tags or "NeoForge" in tags):
                    wrong_loader.append((jar.name, "/".join(sorted(tags))))

    if corrupted:
        shown = "\n".join("• <strong style='color: red;'>%s</strong>" % _esc(n) for n in corrupted[:15])
        if zh:
            msg = (
                "在 <strong>mods</strong> 文件夹中检测到 <strong>%d</strong> 个已损坏或空字节的 JAR 文件：\n%s\n\n"
                "这通常是因为下载中断、磁盘写入异常或文件不完整，会导致游戏启动阶段直接失败。\n"
                "<strong>建议：</strong>删除上述损坏文件并重新下载对应的模组。"
                % (len(corrupted), shown)
            )
        else:
            msg = (
                "Detected <strong>%d</strong> corrupted or empty JAR file(s) in <strong>mods</strong>:\n%s\n\n"
                "This usually happens due to incomplete downloads and breaks startup.\n"
                "<strong>Fix:</strong> Remove and re-download the corrupted jar(s)."
                % (len(corrupted), shown)
            )
        issues.append(StaticIssue(
            reason_name="StaticCorruptedModJar",
            message=msg,
            priority=1800,
            actions=[{"kind": "open_mods_folder", "jars": list(corrupted[:15])}],
        ))

    if wrong_loader:
        shown = "\n".join(
            "• <strong style='color: red;'>%s</strong> (%s)" % (_esc(n), _esc(t))
            for n, t in wrong_loader[:15]
        )
        if zh:
            msg = (
                "检测到当前实例加载器为 <strong>%s</strong>，但 <strong>mods</strong> 文件夹中混入了 "
                "<strong>%d</strong> 个其他加载器的模组：\n%s\n\n"
                "不同模组加载器的模组不能直接混装（Forge 上运行 Fabric 模组需要 Sinytra Connector，且并非全部兼容）。\n"
                "<strong>建议：</strong>移除这些不匹配加载器的模组，并换装对应的 <strong>%s</strong> 版本。"
                % (_esc(ctx.loader), len(wrong_loader), shown, _esc(ctx.loader))
            )
        else:
            msg = (
                "Instance loader is <strong>%s</strong>, but <strong>%d</strong> mod(s) for another loader were found:\n%s\n\n"
                "<strong>Fix:</strong> Remove the mismatched mod(s) and install the <strong>%s</strong> builds."
                % (_esc(ctx.loader), len(wrong_loader), shown, _esc(ctx.loader))
            )
        issues.append(StaticIssue(
            reason_name="StaticWrongLoaderMods",
            message=msg,
            priority=1600,
            actions=[{"kind": "open_mods_folder", "jars": [n for n, _ in wrong_loader[:15]]}],
        ))

    # 3. 同一 mod_id 重复安装（含多个版本 jar）
    by_id = defaultdict(list)
    for m in mods:
        mid = (m.mod_id or "").strip().lower()
        if not mid or mid in _DUP_IGNORE_IDS:
            continue
        by_id[mid].append(m.jar_name)
    dups = {mid: sorted(set(jars)) for mid, jars in by_id.items() if len(set(jars)) > 1}
    if dups:
        lines = []
        all_dup_jars = []
        for mid in sorted(dups)[:12]:
            jars = dups[mid]
            all_dup_jars.extend(jars)
            lines.append("• <strong>%s</strong>：%s" % (_esc(mid), ", ".join(_esc(j) for j in jars)))
        if zh:
            msg = (
                "在 <strong>mods</strong> 文件夹中发现 <strong>%d</strong> 组重复安装的模组（同一 Mod ID 对应多个 JAR）：\n%s\n\n"
                "同时保留同一模组的多个版本会导致加载器拒绝启动或 Mixin 冲突。\n"
                "<strong>建议：</strong>每组仅保留一个最新兼容版本，删除旧版本或重复副本。"
                % (len(dups), "\n".join(lines))
            )
        else:
            msg = (
                "Found <strong>%d</strong> duplicate mod ID(s) across multiple JARs in <strong>mods</strong>:\n%s\n\n"
                "<strong>Fix:</strong> Keep only one version per mod ID and delete duplicates."
                % (len(dups), "\n".join(lines))
            )
        issues.append(StaticIssue(
            reason_name="StaticDuplicateModIds",
            message=msg,
            priority=1400,
            actions=[{"kind": "open_mods_folder", "jars": all_dup_jars[:15]}],
        ))

    # 4. 已知必然互斥的模组组合
    present_ids = {(m.mod_id or "").strip().lower(): m.jar_name for m in mods if m.mod_id}
    # 兼容按文件名识别 OptiFine（OptiFine 通常没有标准 mods.toml mod_id）
    if "optifine" not in present_ids:
        for m in mods:
            if "optifine" in (m.jar_name or "").lower():
                present_ids["optifine"] = m.jar_name
                break
    hit_conflicts = []
    for a, b, zh_note, en_note in _CONFLICT_PAIRS:
        if a in present_ids and b in present_ids:
            hit_conflicts.append((a, present_ids[a], b, present_ids[b], zh_note if zh else en_note))
    if hit_conflicts:
        lines = []
        for a, ja, b, jb, note in hit_conflicts:
            lines.append(
                "• <strong style='color: red;'>%s</strong> (%s) ⇄ <strong style='color: red;'>%s</strong> (%s)<br/>"
                "&nbsp;&nbsp;%s" % (_esc(a), _esc(ja), _esc(b), _esc(jb), _esc(note))
            )
        if zh:
            msg = (
                "检测到 <strong>%d</strong> 组已知必然冲突的模组同时安装在 <strong>mods</strong> 目录中：\n%s"
                % (len(hit_conflicts), "\n".join(lines))
            )
        else:
            msg = (
                "Detected <strong>%d</strong> known incompatible mod pair(s) installed together:\n%s"
                % (len(hit_conflicts), "\n".join(lines))
            )
        issues.append(StaticIssue(
            reason_name="StaticIncompatibleModPair",
            message=msg,
            priority=1700,
            actions=[{"kind": "open_mods_folder"}],
        ))

    return issues
