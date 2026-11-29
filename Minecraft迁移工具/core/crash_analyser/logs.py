# core/crash_analyser/logs.py
"""日志对象与正则检查：对应 Crash Assistant 的 Log / LogType / LogReader / RegexChecker。

只保留规则引擎真正用到的那部分（读全文、按行、按类型），
CurseForge stdout 反混淆、上传链接、树形排序等留到 UI/上传那批再补。
"""

import os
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


class LogReader:
    """惰性读取日志正文并缓存。

    Java 版还有"只读前后 N 行""检测文件更新"等逻辑，那是给上传和 GUI 用的；
    规则匹配只需要全文。解码用 UTF-8 + errors="replace"，对应 Java 的
    new String(bytes, UTF_8) 对非法字节替换成 U+FFFD。
    """

    def __init__(self, log):
        self._log = log
        self._text = None
        self._lines = None

    def read_all(self):
        if self._text is None:
            data = Path(self._log.path).read_bytes()
            self._text = data.decode("utf-8", errors="replace")
        return self._text

    def get_all_lines_string(self):
        if self._lines is None:
            self._lines = self.read_all().splitlines()
        return "\n".join(self._lines)

    def get_all_lines_list(self):
        if self._lines is None:
            self._lines = self.read_all().splitlines()
        return list(self._lines)

    def get_last_n_lines(self, count):
        return self.get_all_lines_list()[-count:] if count > 0 else []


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
        return compile_java("|".join(patterns)).search(contents) is not None
    except Exception:
        # Java 侧同样 catch (Exception) { return false; }
        return False


def collect_logs(instance_dir, include=None):
    """按常见布局收集一个实例下的日志文件（不注入、纯文件发现）。

    返回 Log 列表，顺序固定：latest.log → 崩溃报告 → hs_err。
    """
    instance_dir = Path(instance_dir)
    logs_dir = instance_dir / "logs"
    if not logs_dir.is_dir() and (instance_dir / ".minecraft" / "logs").is_dir():
        logs_dir = instance_dir / ".minecraft" / "logs"

    wanted = include or {LogType.LOG, LogType.CRASH_REPORT, LogType.HS_ERR}
    found = []

    if LogType.LOG in wanted:
        latest = logs_dir / "latest.log"
        if latest.is_file():
            found.append(Log(latest, LogType.LOG))

    if LogType.CRASH_REPORT in wanted:
        crash_dir = logs_dir.parent / "crash-reports"
        if crash_dir.is_dir():
            for path in _newest_first(crash_dir.glob("crash-*.txt")):
                found.append(Log(path, LogType.CRASH_REPORT))

    if LogType.HS_ERR in wanted:
        for base in (instance_dir, logs_dir):
            if not base.is_dir():
                continue
            for path in _newest_first(base.glob("hs_err_pid*.log")):
                found.append(Log(path, LogType.HS_ERR))
    return found


def _newest_first(paths):
    items = [p for p in paths if p.is_file()]
    items.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return items
