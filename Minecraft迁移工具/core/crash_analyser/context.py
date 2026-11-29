# core/crash_analyser/context.py
"""运行上下文：崩溃分析需要的"这次启动是什么环境"。

为什么需要它
    原版 Crash Assistant 靠**注入游戏进程**拿到这些：MC 版本、加载器、JVM 参数、
    内存、这次启动成功与否。Python 侧不做注入（详见
    docs/CRASH_ANALYSER_INTEGRATION.md），所以改成两条路：
      1. 有 `context.json`（未来由很薄的 Java 传感器写）就用它；
      2. 没有就从实例目录反推 —— 规则里 90% 的判定靠日志正文，不靠进程内状态。

这里只做**能离线验证**的推断：不联网、不猜。推断不出来的字段留 None，
规则自己决定怎么处理（和 Java 版里"字段缺失就跳过该分支"的写法一致）。
"""

import json
import platform
import re
from dataclasses import dataclass, field
from pathlib import Path

from .logs import Log, LogType, collect_logs

# 各加载器在 latest.log 里的特征行（顺序即优先级）
_FABRIC_RE = re.compile(r"Loading Minecraft (\S+) with Fabric Loader ([\w.\-+]+)")
_NEOFORGE_RE = re.compile(r"Loading Minecraft (\S+) with NeoForge ([\w.\-+]+)")
_FORGE_MODLOADING_RE = re.compile(r"Forge mod loading, version ([^,]+), for MC (\S+)")
_VANILLA_VERSION_RE = re.compile(r"^-- Version: (\S+)", re.MULTILINE)
_MC_VERSION_RE = re.compile(r"Minecraft Version:\s*(\S+)")
_MEMORY_ARGS_RE = re.compile(r"^\s*-Xm[sx]\S+", re.MULTILINE)
_JAVA_VERSION_RE = re.compile(r"Java version:\s*([\w.\-+]+)")


@dataclass
class RuntimeContext:
    """一次崩溃分析的环境快照。字段名与 Java 侧概念对齐，缺失一律 None。"""

    instance_dir: Path
    minecraft_version: str = None
    loader: str = None            # "Fabric" / "NeoForge" / "Forge" / "Vanilla"
    loader_version: str = None
    jvm_args: tuple = ()
    java_version: str = None
    started_at_ms: int = None
    launched_successfully: bool = None
    logs: list = field(default_factory=list)
    mods: list = field(default_factory=list)
    mod_diff: object = None       # snapshots.ModDiff；None = 没有上一份快照
    os_name: str = field(default_factory=lambda: platform.system())
    renderer: str = None
    source: str = "discovered"    # "discovered" | "context.json"

    @property
    def mods_folder(self):
        return self.instance_dir / "mods"

    @property
    def is_windows(self):
        return self.os_name == "Windows"

    @property
    def is_macos(self):
        return self.os_name == "Darwin"

    @property
    def is_linux(self):
        return self.os_name == "Linux"

    @property
    def is_forge_based(self):
        return self.loader in ("Forge", "NeoForge")

    @property
    def is_fabric_based(self):
        return self.loader in ("Fabric", "Quilt")

    @property
    def is_curseforge(self):
        """实例路径或日志里出现 CurseForge 就算（Java 版是 FileUtils.isCurseForgeEnv）。"""
        if "curseforge" in str(self.instance_dir).lower():
            return True
        try:
            return "curseforge" in self.logs_of(LogType.LOG)[0].reader.read_all().lower()
        except (IndexError, OSError):
            return False

    def logs_of(self, log_type):
        return [log for log in self.logs if log.type == log_type]

    def has_mod(self, mod_id):
        return any(mod.mod_id == mod_id for mod in self.mods)

    def mods_with_id(self, mod_id):
        return [mod for mod in self.mods if mod.mod_id == mod_id]


def from_instance_dir(instance_dir, mods=None):
    """从实例目录推断上下文（不注入、不联网）。

    mods 可以由调用方注入（例如用 core/scanner 扫 mods 目录得到的列表）；
    不注入时规则里依赖 mod id 的分支会安全地返回 False。
    """
    instance_dir = Path(instance_dir)
    logs = collect_logs(instance_dir)
    ctx = RuntimeContext(instance_dir=instance_dir, logs=logs, mods=list(mods or ()))

    text = _read_first_available(ctx.logs_of(LogType.LOG), ctx.logs_of(LogType.CRASH_REPORT))

    if text:
        _apply_header(ctx, text)
        ctx.jvm_args = tuple(_MEMORY_ARGS_RE.findall(text))
        java = _JAVA_VERSION_RE.search(text)
        if java:
            ctx.java_version = java.group(1)

    has_crash_report = bool(ctx.logs_of(LogType.CRASH_REPORT))
    ctx.launched_successfully = _infer_launch_success(text, has_crash_report)
    return ctx


def load_context_file(path):
    """读取传感器写出的 context.json（可选路径）。字段缺失按 None 处理。"""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    instance_dir = Path(data.get("instanceDir") or data.get("gameDir") or ".")
    ctx = RuntimeContext(
        instance_dir=instance_dir,
        minecraft_version=data.get("minecraftVersion"),
        loader=data.get("loader"),
        loader_version=data.get("loaderVersion"),
        jvm_args=tuple(data.get("jvmArgs") or ()),
        java_version=data.get("javaVersion"),
        started_at_ms=data.get("startedAt"),
        launched_successfully=data.get("launchedSuccessfully"),
        renderer=data.get("renderer"),
        source="context.json",
    )
    latest = (data.get("logFiles") or {}).get("latest")
    if isinstance(latest, str):
        latest = [latest]
    ctx.logs = collect_logs(instance_dir) or [
        Log(Path(p), LogType.LOG) for p in (latest or [])
    ]
    return ctx


def resolve(mods_folder=None, instance_dir=None, context_file=None):
    """统一入口：优先 context.json，其次实例目录推断。

    用法：
        ctx = resolve(instance_dir=r"C:\\...\\Instances\\MyPack")
    """
    if context_file:
        return load_context_file(context_file)
    if instance_dir is None:
        if mods_folder is None:
            raise ValueError("instance_dir 或 mods_folder 至少给一个")
        instance_dir = Path(mods_folder).parent
    return from_instance_dir(instance_dir)


def _read_first_available(*groups):
    for group in groups:
        for log in group:
            try:
                return log.reader.read_all()
            except OSError:
                continue
    return ""


def _apply_header(ctx, text):
    m = _FABRIC_RE.search(text)
    if m:
        ctx.minecraft_version, ctx.loader = m.group(1), "Fabric"
        ctx.loader_version = m.group(2)
        return
    m = _NEOFORGE_RE.search(text)
    if m:
        ctx.minecraft_version, ctx.loader = m.group(1), "NeoForge"
        ctx.loader_version = m.group(2)
        return
    m = _FORGE_MODLOADING_RE.search(text)
    if m:
        ctx.loader, ctx.loader_version = "Forge", m.group(1).strip()
        ctx.minecraft_version = m.group(2)
        return
    m = _MC_VERSION_RE.search(text)
    if m:
        # 崩溃报告里只有版本号，加载器信息缺失；不猜，留给规则自己判断
        ctx.minecraft_version = m.group(1)
        return
    m = _VANILLA_VERSION_RE.search(text)
    if m:
        ctx.minecraft_version, ctx.loader = m.group(1), "Vanilla"


def _infer_launch_success(text, has_crash_report):
    """崩溃报告存在 → 失败；日志尾部有正常停止标记 → 成功；否则未知。"""
    if has_crash_report:
        return False
    if not text:
        return None
    tail = text[-4000:]
    if "[Server thread/INFO]: Stopping" in tail or "Saving worlds" in tail:
        return True
    return None
