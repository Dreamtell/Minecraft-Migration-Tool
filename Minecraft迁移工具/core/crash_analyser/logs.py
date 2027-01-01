# core/crash_analyser/logs.py
"""日志对象与正则检查：对应 Crash Assistant 的 Log / LogType / LogReader / RegexChecker。

只保留规则引擎真正用到的那部分（读全文、按行、按类型），
CurseForge stdout 反混淆、上传链接、树形排序等留到 UI/上传那批再补。
"""

import gzip
import re
import zlib
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from .regex_compat import compile_java


class LogType(Enum):
    """与 Java 的 LogType 逐项对应（枚举名也保持一致，方便对照）。"""

    LOG = "LOG"
    DEBUG_LOG = "DEBUG_LOG"
    STDERR_STREAM = "STDERR_STREAM"
    LAUNCHER_LOG = "LAUNCHER_LOG"
    CRASH_REPORT = "CRASH_REPORT"
    HS_ERR = "HS_ERR"
    DISCONNECT_CLIENT = "DISCONNECT_CLIENT"
    WIN_EVENT = "WIN_EVENT"
    MIXER_LOGGER = "MIXER_LOGGER"
    MOD_LIST = "MOD_LIST"
    KUBE_JS = "KUBE_JS"
    CRAFT_TWEAKER = "CRAFT_TWEAKER"
    GROOVY = "GROOVY"
    BTW = "BTW"
    REI = "REI"
    CRASH_ASSISTANT = "CRASH_ASSISTANT"
    STARTUP_SCRIPTS = "STARTUP_SCRIPTS"


# 只把明确的游戏启动行当成会话边界，不把资源重载或进服算作重启。
_GAME_START = re.compile(
    r"Loading Minecraft \S+ with (?:Fabric Loader|Quilt Loader|NeoForge) "
    r"|ModLauncher running: args \["
)


_SERVER_START = re.compile(r"Starting minecraft server version ")
_START_CLOCK = re.compile(r"\[(\d\d):(\d\d):(\d\d)")


# 明确标出最后一个未捕获异常。普通 /ERROR、/FATAL 也可能是可恢复的加载器提示。
_UNCAUGHT = (
    "Unreported exception thrown!", "Reported exception thrown!", "Exception in server tick loop",
    "Encountered an unexpected exception", 'Exception in thread "', 'Uncaught exception in thread "',
    "Game crashed!", "---- Minecraft Crash Report ----",
)
# 仅从类名边界尝试匹配，避免遇到超长参数行时从每个字符重新扫描整条路径。
_STACK_EXCEPTION = re.compile(r"(?<![\w$.])(?:[\w$]+\.)+[\w$]*(?:Error|Exception|Throwable)\b")
_STACK_FRAME = re.compile(r"(?:^|\]: )\s*at\s+\S+\(", re.M)


class LogReader:
    """惰性读取日志正文并缓存。

    select_logs 调用 prepare() 固定有界的分析样本，环境推断和所有规则共用该样本。
    未调用 prepare() 时沿用原有的全文读取行为。非 UTF-8 字节替换为 U+FFFD。
    """

    def __init__(self, log):
        self._log = log
        self._text = None
        self._lines = None
        self._normalized = None
        self.truncated = self.session_trimmed = False
        self.first_line = 1
        self.start_clock = None

    def read_all(self):
        if self._text is None:
            self._text = self._read_bytes().decode("utf-8", errors="replace")
        return self._text

    def _read_bytes(self, limit=None, front=None):
        """大日志只保留首尾。普通文件直接跳过中段，gzip 流式读取并限制解压量。"""
        path = self._log.path
        self.truncated = False
        with path.open("rb") as fh:
            if fh.peek(2)[:2] != b"\x1f\x8b":
                if limit and path.suffix.lower() == ".gz":
                    raise OSError("Unreadable gzip log")
                if limit is None or fh.seek(0, 2) <= limit:
                    fh.seek(0)
                    return fh.read()
                fh.seek(0)
                head = fh.read(front)
                fh.seek(front - limit, 2)
                tail = fh.read(limit - front)
            else:
                try:
                    with gzip.GzipFile(fileobj=fh) as stream:
                        if limit is None:
                            return stream.read()
                        data = stream.read(limit + 1)
                        if len(data) <= limit:
                            return data
                        head = data[:front]
                        # 每块只拷贝一次，不把整个尾窗随每次读取反复拼接。
                        keep = limit - front
                        tail = bytearray(data[front + 1:])
                        while chunk := stream.read(256 * 1024):
                            if stream.tell() > 64 * 1024 * 1024:
                                raise OSError("gzip size limit exceeded")
                            tail.extend(chunk)
                            if len(tail) >= 2 * keep:
                                del tail[:-keep]
                        tail = bytes(tail[-keep:])
                except (EOFError, zlib.error) as exc:
                    raise OSError("Unreadable gzip log") from exc
        self.truncated = True
        # 断点两侧不拼接半行，避免捏造一个并不存在的异常。
        return head.rsplit(b"\n", 1)[0] + b"\n\n" + tail.split(b"\n", 1)[-1]

    def prepare(self, *, manual=False):
        """在运行环境推断和规则匹配之前固定本次分析所见的文本。"""
        report = self._log.type in (LogType.CRASH_REPORT, LogType.HS_ERR, LogType.DISCONNECT_CLIENT)
        limit = (8 if manual else 1) * 1024 * 1024
        data = self._read_bytes(limit, limit * 3 // 4 if report else limit // 8)
        text = data.decode("utf-8-sig", errors="replace")
        self.session_trimmed = False
        self.first_line = 1
        self.start_clock = None
        if not manual and not report:
            # 同一次服务端启动可能同时出现加载器、Starting minecraft server 两行。
            starts = list(_GAME_START.finditer(text)) or list(_SERVER_START.finditer(text))
            if starts:
                pos = text.rfind("\n", 0, starts[-1].start()) + 1
                clock = _START_CLOCK.search(text, pos, starts[-1].start())
                if clock:
                    self.start_clock = tuple(map(int, clock.groups()))
                if len(starts) > 1 or (pos and self._log.type == LogType.LAUNCHER_LOG) or any(
                        mark in text[:pos] for mark in ("Stopping!", "Crash report saved to:")):
                    self.first_line += text.count("\n", 0, pos)
                    text = text[pos:]
                    self.session_trimmed = True
        self._text = text
        self._lines = self._normalized = None
        return text

    def focus_failure(self):
        """环境已从原样本提取后，仅在异常和调用栈都明确时聚焦最后一次致命错误。"""
        if self._log.type not in (LogType.LOG, LogType.DEBUG_LOG, LogType.LAUNCHER_LOG, LogType.STDERR_STREAM):
            return False
        body = self.read_all()
        marker = max(body.rfind(token) for token in _UNCAUGHT)
        if marker < 0:
            return False
        start = body.rfind("\n", 0, marker) + 1
        if not start or any(tag in body[start:marker] for tag in ("/WARN]", "/DEBUG]", "/TRACE]", "[CHAT]")):
            return False
        # 只有结束提示或截断的异常时保留前文，那里可能还有依赖表、脚本路径和 JVM 参数。
        block = body[start:start + 16384]
        error = _STACK_EXCEPTION.search(block)
        if not error or not _STACK_FRAME.search(block, error.end()):
            return False
        self.first_line += body.count("\n", 0, start)
        self._text = body[start:]
        self._lines = self._normalized = None
        return True

    def _cached_lines(self):
        if self._lines is None:
            self._lines = self.read_all().splitlines()
        return self._lines

    def get_all_lines_string(self):
        if self._normalized is None:
            self._normalized = "\n".join(self._cached_lines())
        return self._normalized

    def get_all_lines_list(self):
        return list(self._cached_lines())

    def get_last_n_lines(self, count):
        return self._cached_lines()[-count:] if count > 0 else []

    @property
    def line_count(self):
        return len(self._cached_lines())

    def line_at(self, index):
        """按样本的零基行索引取证，不为小片段拷贝整张行表。"""
        return self._cached_lines()[index]


@dataclass
class Log:
    """一个待分析的文件。字段与 Java 版对齐，去掉上传链接等 GUI 专用状态。"""

    path: Path
    type: LogType = LogType.LOG
    name: str = None
    is_analysed: bool = False
    reader: LogReader = field(default=None, repr=False)

    def __post_init__(self):
        self.path = Path(self.path)
        if self.name is None:
            self.name = self.path.name
        if self.reader is None:
            self.reader = LogReader(self)

    @classmethod
    def for_file(cls, type_, path):
        """对应 Java 的 Log(LogType, Path)。"""
        return cls(path=Path(path), type=type_)

    @property
    def file_name(self):
        return self.path.name

    @property
    def parent_name(self):
        """Java getParentName()：名字里恰好一个冒号时返回 "前缀: "。"""
        parts = self.name.split(":")
        return parts[0] + ": " if len(parts) == 2 else ""

    def exists(self):
        return self.path.is_file()


_CRASH_REPORT_DIR_NAMES = frozenset({"crash-reports", "crash-report"})
_LOG_FILE_SUFFIXES = frozenset({".log", ".txt", ".gz"})
_ARCHIVE = re.compile(r"^(?:\d{4}-\d\d-\d\d-\d+|debug-\d+)\.log\.gz$", re.I)
_KUBEJS_LOG_NAMES = frozenset({"client.log", "server.log", "startup.log"})
_DISCONNECT_REPORT_RE = "disconnect-"


def _read_head_text(path, size=2048):
    try:
        with path.open("rb") as fh:
            raw = fh.read(size)
        if path.suffix.lower() == ".gz" or raw[:2] == b"\x1f\x8b":
            try:
                with gzip.open(path, "rb") as gfh:
                    raw = gfh.read(size)
            except (OSError, EOFError, zlib.error):
                return ""
        return raw.decode("utf-8", errors="replace")
    except OSError:
        return ""


def infer_log_type(path, *, read_header=True):
    """按文件名、父目录与头部内容推断日志类型，供自定义选文件/拖入使用。"""
    p = Path(path)
    name = p.name.lower()
    # 剥去 .gz 后缀再按原名判断（如 2026-08-01-1.log.gz / debug-1.log.gz）
    stem_name = name[:-3] if name.endswith(".gz") else name
    parent = p.parent.name.lower()
    grandparent = p.parent.parent.name.lower() if p.parent.parent else ""

    if stem_name.startswith("hs_err") or "hs_err_pid" in stem_name:
        return LogType.HS_ERR
    if stem_name.startswith(_DISCONNECT_REPORT_RE) and Path(stem_name).suffix in (".log", ".txt"):
        return LogType.DISCONNECT_CLIENT
    if stem_name.startswith("crash-") and Path(stem_name).suffix in (".log", ".txt"):
        return LogType.CRASH_REPORT
    if parent in _CRASH_REPORT_DIR_NAMES and Path(stem_name).suffix in (".log", ".txt"):
        return LogType.CRASH_REPORT
    if stem_name == "debug.log" or stem_name.startswith("debug-"):
        return LogType.DEBUG_LOG
    if stem_name.startswith(("launcher_log", "launcher-", "pcl")) or stem_name in ("hmcl.log", "launcher.log"):
        return LogType.LAUNCHER_LOG
    if "stderr" in stem_name:
        return LogType.STDERR_STREAM
    if "win_event" in stem_name or "winevent" in stem_name:
        return LogType.WIN_EVENT
    if (parent == "kubejs" or grandparent == "kubejs") and stem_name in _KUBEJS_LOG_NAMES:
        return LogType.KUBE_JS
    if stem_name == "crafttweaker.log" or stem_name.startswith("crafttweaker"):
        return LogType.CRAFT_TWEAKER

    if not read_header:
        return LogType.LOG
    # 文件名看不出来（例如用户重命名的崩溃报告/hs_err/断连报告）时，读前 2KB 特征行兜底
    head = _read_head_text(p, 2048)
    if ("# A fatal error has been detected by the Java Runtime Environment" in head
            or "# Problematic frame:" in head
            or "# There is insufficient memory for the Java Runtime Environment" in head):
        return LogType.HS_ERR
    if "---- Minecraft Network Protocol Error Report ----" in head:
        return LogType.DISCONNECT_CLIENT
    if "---- Minecraft Crash Report ----" in head:
        return LogType.CRASH_REPORT
    return LogType.LOG


def _iter_crash_report_files(crash_dir):
    """扫描 crash-reports / crash-report 目录下的崩溃报告文件（最新优先）。"""
    if not crash_dir.is_dir():
        return []
    candidates = [
        p for p in crash_dir.iterdir()
        if p.is_file() and p.suffix.lower() in _LOG_FILE_SUFFIXES
    ]
    return _newest_first(candidates)


def _add_unique(found, seen, path, log_type):
    try:
        key = str(path.resolve()).lower()
    except OSError:
        key = str(path.absolute()).lower()
    if key in seen:
        return
    seen.add(key)
    found.append(Log(path, log_type))


def _resolve_instance_base(instance_dir):
    """兼容 <实例>/logs 与 <实例>/.minecraft/logs（即使只有 crash-reports 目录）。"""
    if ((instance_dir / "logs").is_dir()
            or (instance_dir / "crash-reports").is_dir()
            or (instance_dir / "crash-report").is_dir()):
        return instance_dir
    dot_mc = instance_dir / ".minecraft"
    if ((dot_mc / "logs").is_dir()
            or (dot_mc / "crash-reports").is_dir()
            or (dot_mc / "crash-report").is_dir()):
        return dot_mc
    return instance_dir


def log_contains_one_of_patterns(log, patterns):
    """对应 RegexChecker.logContainsOneOfPatterns。

    Java 的行为是 String.join("|", patterns) 后整体编译再 find()，
    这里保持一致（包括"任一 pattern 语法错误 → 整体不匹配"这一点）。
    """
    if not patterns:
        return False
    if not log.exists():
        return False
    try:
        contents = log.reader.get_all_lines_string()
    except OSError:
        return False
    try:
        parts = []
        for pat in patterns:
            if pat.startswith("(?") and ")" in pat:
                # 若子式以 (?i) 等标志开头，改写成局部 (?i:...) 以兼容 Python 3.11+ 多项拼接
                end = pat.index(")")
                flags = pat[2:end]
                if flags and all(ch in "aiLmsux" for ch in flags):
                    parts.append("(?%s:%s)" % (flags, pat[end + 1:]))
                    continue
            parts.append("(?:%s)" % pat)
        return compile_java("|".join(parts)).search(contents) is not None
    except Exception:
        # Java 侧同样 catch (Exception) { return false; }
        return False


def collect_logs(instance_dir, include=None):
    """按常见布局收集一个实例或日志/崩溃报告目录下的日志文件（不注入、纯文件发现）。

    支持：
      * 标准整合包实例根目录（<实例>/logs、debug.log、crash-reports、crash-report、
        hs_err_pid*.log、logs/kubejs/*.log、logs/crafttweaker.log、debug/disconnect-*.txt，
        以及 <实例>/.minecraft/ 下的同结构）；
      * 直接传入 crash-reports / crash-report 文件夹；
      * 直接传入 logs 文件夹。
    返回 Log 列表，顺序固定：latest.log → debug.log → 崩溃报告 → hs_err → 扩展日志（去重，同组最新优先）。
    """
    instance_dir = Path(instance_dir)
    wanted = include or {
        LogType.LOG,
        LogType.DEBUG_LOG,
        LogType.CRASH_REPORT,
        LogType.HS_ERR,
        LogType.DISCONNECT_CLIENT,
        LogType.KUBE_JS,
        LogType.CRAFT_TWEAKER,
        LogType.LAUNCHER_LOG,
    }
    found = []
    seen = set()

    if not instance_dir.is_dir():
        if instance_dir.is_file():
            ltype = infer_log_type(instance_dir)
            if include is None or ltype in wanted:
                _add_unique(found, seen, instance_dir, ltype)
        return found

    dir_name = instance_dir.name.lower()

    # 情况 1：直接指向 crash-reports / crash-report 文件夹
    if dir_name in _CRASH_REPORT_DIR_NAMES:
        if LogType.CRASH_REPORT in wanted:
            for path in _iter_crash_report_files(instance_dir):
                _add_unique(found, seen, path, LogType.CRASH_REPORT)
        return found

    # 情况 2：直接指向 logs 文件夹
    if dir_name == "logs" and not (instance_dir / "logs").is_dir():
        _collect_from_logs_dir(instance_dir, wanted, found, seen)
        return found

    # 情况 3：标准实例根目录（含 .minecraft 布局）
    base = _resolve_instance_base(instance_dir)
    logs_dir = base / "logs"

    _collect_from_logs_dir(logs_dir, wanted, found, seen)

    if LogType.CRASH_REPORT in wanted:
        for sub_name in ("crash-reports", "crash-report"):
            for path in _iter_crash_report_files(base / sub_name):
                _add_unique(found, seen, path, LogType.CRASH_REPORT)

    if LogType.DISCONNECT_CLIENT in wanted:
        debug_dir = base / "debug"
        if debug_dir.is_dir():
            for path in _newest_first(debug_dir.glob("disconnect-*.txt"))[:5]:
                _add_unique(found, seen, path, LogType.DISCONNECT_CLIENT)

    if LogType.LAUNCHER_LOG in wanted:
        for folder in (instance_dir, base):
            if not folder.is_dir():
                continue
            for pat in ("launcher_log*.txt", "launcher*.log"):
                for path in _newest_first(folder.glob(pat))[:2]:
                    _add_unique(found, seen, path, LogType.LAUNCHER_LOG)

    if LogType.HS_ERR in wanted:
        for folder in (instance_dir, base, logs_dir):
            if not folder.is_dir():
                continue
            for path in _newest_first(folder.glob("hs_err_pid*.log")):
                _add_unique(found, seen, path, LogType.HS_ERR)
    return found


def _collect_from_logs_dir(logs_dir, wanted, found, seen):
    """从 logs/ 目录收集 latest.log、debug.log、kubejs、crafttweaker、hs_err 等。"""
    if not logs_dir.is_dir():
        return
    if LogType.LOG in wanted:
        latest = logs_dir / "latest.log"
        if latest.is_file():
            _add_unique(found, seen, latest, LogType.LOG)
    if LogType.DEBUG_LOG in wanted:
        dbg = logs_dir / "debug.log"
        if dbg.is_file():
            _add_unique(found, seen, dbg, LogType.DEBUG_LOG)
    if LogType.KUBE_JS in wanted:
        kjs_dir = logs_dir / "kubejs"
        if kjs_dir.is_dir():
            for name in ("startup.log", "server.log", "client.log"):
                f = kjs_dir / name
                if f.is_file():
                    _add_unique(found, seen, f, LogType.KUBE_JS)
    if LogType.CRAFT_TWEAKER in wanted:
        ct = logs_dir / "crafttweaker.log"
        if ct.is_file():
            _add_unique(found, seen, ct, LogType.CRAFT_TWEAKER)
    if LogType.HS_ERR in wanted:
        for path in _newest_first(logs_dir.glob("hs_err_pid*.log")):
            _add_unique(found, seen, path, LogType.HS_ERR)


def collect_custom_logs(paths):
    """把用户自选或拖入的文件/目录解析成去重后的 Log 列表。

    * 单个文件：自动按文件名/内容推断 LogType（支持任意命名日志或崩溃报告）；
    * 文件夹：优先按实例 / crash-reports / logs 结构收集；若是普通散装日志文件夹，
      则扫描其顶层所有 .log / .txt 文件。
    """
    found = []
    seen = set()
    for raw in paths or ():
        if not raw:
            continue
        p = Path(raw)
        if p.is_file():
            _add_unique(found, seen, p, infer_log_type(p))
            continue
        if not p.is_dir():
            continue
        structured = collect_logs(p)
        if structured:
            for item in structured:
                _add_unique(found, seen, item.path, item.type)
            continue
        # 普通自定义文件夹：收集顶层可分析的 .log / .txt 文件（最新优先）
        loose = [
            child for child in p.iterdir()
            if child.is_file() and child.suffix.lower() in _LOG_FILE_SUFFIXES
        ]
        for child in _newest_first(loose):
            _add_unique(found, seen, child, infer_log_type(child))
    return found


def has_analyzable_logs(path):
    """判断路径是否直接指向日志/崩溃报告文件或包含可分析日志的目录。"""
    p = Path(path)
    if p.is_file():
        return True
    if not p.is_dir():
        return False
    name = p.name.lower()
    if name in _CRASH_REPORT_DIR_NAMES or name == "logs":
        return True
    if ((p / "logs").is_dir()
            or (p / "crash-reports").is_dir()
            or (p / "crash-report").is_dir()):
        return True
    dot_mc = p / ".minecraft"
    if ((dot_mc / "logs").is_dir()
            or (dot_mc / "crash-reports").is_dir()
            or (dot_mc / "crash-report").is_dir()):
        return True
    # 根目录直接放着常见崩溃文件（如用户把几个日志拷贝到一个独立文件夹）
    for child in p.iterdir():
        if not child.is_file():
            continue
        cname = child.name.lower()
        if child.suffix.lower() in _LOG_FILE_SUFFIXES and (
                _ARCHIVE.match(cname) or cname.removesuffix(".gz") in ("latest.log", "debug.log")
                or infer_log_type(child, read_header=False) in (
                    LogType.HS_ERR, LogType.LAUNCHER_LOG, LogType.CRASH_REPORT, LogType.DISCONNECT_CLIENT,
                    LogType.STDERR_STREAM, LogType.CRAFT_TWEAKER, LogType.KUBE_JS)):
            return True
    return False


def _newest_first(paths):
    items = []
    for path in paths:
        try:
            if path.is_file():
                items.append((path.stat().st_mtime_ns, path))
        except OSError:
            continue  # 枚举期间被启动器轮换
    return [path for _, path in sorted(items, reverse=True)]
