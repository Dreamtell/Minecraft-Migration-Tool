"""只把最近一次运行的证据交给诊断器；原始 collect_* 接口仍可枚举历史文件。"""

import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from .logs import (
    Log, LogType, _ARCHIVE, _CRASH_REPORT_DIR_NAMES, _LOG_FILE_SUFFIXES, _resolve_instance_base, infer_log_type,
)


_REPORTS = (LogType.CRASH_REPORT, LogType.HS_ERR, LogType.DISCONNECT_CLIENT)
_REPORT_DATE = re.compile(r"^(?:crash|disconnect)-(\d{4}-\d\d-\d\d_\d\d\.\d\d\.\d\d)", re.I)
_REFERENCE = re.compile(r"\b(crash-[\w.-]+\.(?:txt|log)|hs_err_pid\d+\.log|disconnect-[\w.-]+\.txt)\b", re.I)
_PRELAUNCH = re.compile(
    r"Could not create the Java Virtual Machine|Error occurred during initialization of VM"
    r"|Unrecognized VM option|Invalid (?:maximum|initial) heap size|Could not reserve enough space for "
    r"|Initial heap size set to a larger value|Could not find or load main class|找不到或无法加载主类"
)
_FAILURE = re.compile(
    r"Caused by:|/FATAL\]|(?:Exception|Error): |Incompatible mods? (?:found|set)!"
    r"|Missing or unsupported mandatory dependencies|GLFW error |java\.lang\.\w+(?:Error|Exception)\b|"
    + _PRELAUNCH.pattern
)
_FATAL = re.compile(
    r"/FATAL\]|(?:Unreported |Reported )?exception (?:thrown!|in server tick loop)"
    r"|Game crashed!|Exception in thread |Encountered an unexpected exception|java\.lang\.(?:OutOfMemory|StackOverflow)Error"
    r"|A fatal error has been detected|---- Minecraft Crash Report ----", re.I
)
_STOPPED = re.compile(
    r"/INFO\][^\r\n]*: Stopping!?\s*$|(?:exit(?:ed)?(?: with)? (?:exit )?code[: ]+0)\s*$", re.I | re.M)
_SHUTDOWN = re.compile(
    r"/INFO\].*?(?:stopp(?:ed|ing)|shut(?:ting)? down|closed?|unload(?:ed|ing)|saving|saved)\b", re.I)
# 最新日志收尾、JVM 转储和报告落盘通常只相差数秒。超过此窗口须有文件名引用。
_NEAR = 120


@dataclass
class LogSelection:
    logs: list = field(default_factory=list)
    sources: list = field(default_factory=list)
    candidates: set = field(default_factory=set, repr=False)
    unreadable: int = 0

    def add(self, log, reason, input_index, *, normal_stop=False):
        source = {
            "name": log.file_name, "input": input_index, "reason": reason, "normal_stop": normal_stop,
            "truncated": log.reader.truncated, "session_trimmed": log.reader.session_trimmed,
        }
        for index, item in enumerate(self.logs):
            if item.path == log.path:
                if reason == "manual":  # 同时拖入目录和其中的文件，以手选的读取范围为准。
                    self.logs[index], self.sources[index] = log, source
                return
        self.logs.append(log)
        self.sources.append(source)

    @property
    def failure_logs(self):
        return [log for log, src in zip(self.logs, self.sources) if not src["normal_stop"]]

    def payload(self):
        ignored = len(self.candidates.difference(item.path for item in self.logs))
        normal_stop = bool(self.logs) and not self.failure_logs
        return {"sources": self.sources, "ignored": ignored, "unreadable": self.unreadable,
                "normal_stop": normal_stop}


def _report_reference(tail):
    # 旧报告也会出现在备份清单或聊天中，只认落盘提示或 JVM 错误报告行。
    lower = tail.lower()
    if not any(mark in lower for mark in ("crash-", "hs_err_pid", "disconnect-")):
        return ""
    lines = tail.splitlines()
    for i in range(len(lines) - 1, -1, -1):
        match = _REFERENCE.search(lines[i])
        if not match:
            continue
        line = lines[i].lower()
        # HotSpot 将 hs_err 文件名单列在 “saved as:” 后面，备份路径本身不算证据。
        if any(mark in line for mark in (
                "report saved", "game crashed", "report has been saved", "error report file",
                "disconnect report", "崩溃报告已保存", "错误报告已保存")) or (
                i and match[1].lower().startswith("hs_err_pid")
                and "error report file" in lines[i - 1].lower() and "saved" in lines[i - 1].lower()):
            return match[1].lower()
    return ""


def _normal_stop(text):
    tail = text[-65536:]
    stopped = _STOPPED.search(tail)
    if not stopped or _FATAL.search(tail) or _report_reference(tail):
        return False
    # 允许渲染线程退出后还有资源释放记录，后面出现新的启动或异常则保留诊断。
    return all(_SHUTDOWN.search(line) for line in tail[stopped.end():].splitlines() if line.strip())


def _has_failure(text):
    """忽略可选联动的探测警告，避免错过 debug.log 中真正的异常。"""
    for hit in _FAILURE.finditer(text):
        line = text[max(0, hit.start() - 512):hit.start()].rsplit("\n", 1)[-1]
        if "/WARN]" in line or "/DEBUG]" in line or "/TRACE]" in line:
            continue
        if "ClassNotFoundException" in hit[0] and "Caused by:" not in line:
            continue
        return True
    return False


def _timestamp(log, mtime):
    # 复制/解压会刷新 mtime，Minecraft 报告名里的本地时间更接近故障发生时刻。
    match = _REPORT_DATE.match(log.file_name)
    if match:
        try:
            return datetime.strptime(match[1], "%Y-%m-%d_%H.%M.%S").timestamp()
        except (ValueError, OSError, OverflowError):
            pass
    return mtime


def _started_at(latest):
    """把运行日志的启动时钟与落盘日期对齐，兼容跨午夜；明显不可信时不猜。"""
    if not latest or not latest[1].reader.start_clock:
        return None
    stamp, log = latest
    try:
        hour, minute, second = log.reader.start_clock
        start = datetime.fromtimestamp(stamp).replace(hour=hour, minute=minute, second=second, microsecond=0)
        if start.timestamp() > stamp + 2:
            start -= timedelta(days=1)
        if stamp - start.timestamp() < 12 * 3600:
            return start.timestamp()
    except (ValueError, OSError, OverflowError):
        pass
    return None


def _game_version(text):
    match = re.search(r"(?:Minecraft Version: |Loading Minecraft |--fml\.mcVersion[, ]+)([\w.+-]+)", text)
    return match[1] if match else ""


def _discover(folder, result, loose):
    """只取已知位置的目录项及元数据。不要为每个旧报告 resolve、打开或推断正文。"""
    base = _resolve_instance_base(folder)
    report_only = folder.name.lower() in _CRASH_REPORT_DIR_NAMES
    logs_dir = folder if folder.name.lower() == "logs" else base / "logs"
    locations = {folder}
    if not report_only:
        locations.update((logs_dir, logs_dir / "kubejs"))
        if folder != logs_dir:
            locations.update((base, base / "debug", *(base / d for d in _CRASH_REPORT_DIR_NAMES)))
    suffixes = tuple(_LOG_FILE_SUFFIXES)
    current, compressed, archives, other = {}, {}, {}, {}
    for location in locations:
        try:
            with os.scandir(location) as entries:
                for entry in entries:
                    name = entry.name.lower()
                    if not name.endswith(suffixes):
                        continue
                    path = Path(entry.path)
                    kind = infer_log_type(path, read_header=False)
                    if _ARCHIVE.match(name):
                        target = archives
                    elif name in ("latest.log.gz", "debug.log.gz"):
                        target = compressed
                    elif name in ("latest.log", "debug.log") or kind in (
                            *_REPORTS, LogType.KUBE_JS, LogType.CRAFT_TWEAKER, LogType.LAUNCHER_LOG,
                            LogType.STDERR_STREAM):
                        target = current
                    elif (loose and location == folder) or location == logs_dir:
                        target = other
                    else:
                        continue
                    try:
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        info = entry.stat(follow_symlinks=False)
                    except OSError:
                        result.unreadable += 1
                        continue
                    if info.st_size:
                        log = Log(path, kind)
                        target[path] = (_timestamp(log, info.st_mtime), log)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            result.unreadable += 1

    # 压缩的 latest/debug 仍可能是本次运行的日志，同名未压缩版本优先。
    result.candidates.update(compressed)
    kinds = {log.type for _, log in current.values()}
    current.update((path, item) for path, item in compressed.items() if item[1].type not in kinds)
    # 轮换归档的修改时间可能只是复制时间。已有报告、启动器或运行日志就不读历史归档。
    result.candidates.update(archives)
    if all(log.type in (LogType.KUBE_JS, LogType.CRAFT_TWEAKER) for _, log in current.values()):
        current.update(archives)
    return current or other


def _archive_order(item):
    # 同一天第 10 次启动晚于第 9 次。mtime 在复制、解压后可能完全颠倒。
    stamp, log = item
    day, _, number = log.file_name.lower().removesuffix(".log.gz").rpartition("-")
    try:
        date = datetime.strptime(day, "%Y-%m-%d").date()
        return date.toordinal(), int(number), stamp
    except ValueError:
        return 0, 0, stamp


def _select_folder(folder, result, input_index, *, loose=False):
    candidates = _discover(folder, result, loose)
    result.candidates.update(candidates)
    if not candidates:
        return
    ordered = sorted(candidates.values(), key=lambda x: (x[0], x[1].file_name), reverse=True)
    by_type = {}
    for stamp, log in ordered:
        by_type.setdefault(log.type, []).append((stamp, log))

    # 归档之间不能只凭修改时间配对。优先有日期的运行日志，独立的 debug
    # 归档只能在运行日志缺失或不可读时兜底，不成为另一次运行的旁证。
    regular_logs = by_type.get(LogType.LOG, [])
    if regular_logs and _ARCHIVE.match(regular_logs[0][1].file_name):
        regular_logs.sort(key=_archive_order, reverse=True)
    prepared = {}

    def read(item):
        _, log = item
        if log.path not in prepared:
            try:
                if (log.type == LogType.LOG and log.file_name.lower() not in ("latest.log", "latest.log.gz")
                        and not _ARCHIVE.match(log.file_name)):
                    log.type = infer_log_type(log.path)
                text = log.reader.prepare()
                if not text.strip():
                    raise OSError("Empty log")
                prepared[log.path] = text
            except OSError:
                result.unreadable += 1
                result.candidates.discard(log.path)
                prepared[log.path] = ""
        return prepared[log.path]

    def first(kind):
        return next((item for item in by_type.get(kind, ())[:3] if read(item)), None)

    reports = [item for item in ordered if item[1].type in _REPORTS]
    debug = by_type.get(LogType.DEBUG_LOG, [None])[0]
    if debug and _ARCHIVE.match(debug[1].file_name):
        debug = None
    launcher = next((item for item in ordered if item[1].type in (
        LogType.LAUNCHER_LOG, LogType.STDERR_STREAM)), None)
    # 明显更早的一次启动连正文都不必读。只有最新报告损坏才允许回退。
    runtime = next((item for item in ordered if item[1].type in (LogType.LOG, LogType.DEBUG_LOG)), None)
    report = None
    if reports and (not runtime or reports[0][0] > runtime[0] + _NEAR):
        report = next((item for item in reports[:3] if (not runtime or item[0] > runtime[0] + _NEAR)
                       and read(item)), None)
    latest = None
    if not report:
        regular = regular_logs[0] if regular_logs else None
        prefer_debug = debug and (not regular or debug[0] - regular[0] > _NEAR)
        if prefer_debug:
            latest = first(LogType.DEBUG_LOG) or first(LogType.LOG)
        else:
            latest = first(LogType.LOG) or first(LogType.DEBUG_LOG)
    body = read(latest) if latest else ""
    ref = _report_reference(body[-65536:])
    stopped = _normal_stop(body)
    started = _started_at(latest)
    game = _game_version(body)

    def related(stamp):
        return (latest and abs(stamp - latest[0]) <= _NEAR
                and (started is None or stamp >= started - 2))

    if not latest and not report:
        # 枚举后轮换或损坏的游戏日志，不应挡住同期报告，也不应激活很久前的故障。
        report = next((item for item in reports[:3] if (not runtime or item[0] >= runtime[0] - _NEAR)
                       and read(item)), None)
    if ref:
        # 只在已发现的文件里对文件名，绝不按日志中的路径打开外部文件。
        report = next((item for item in reports if item[1].file_name.lower().removesuffix(".gz") == ref), None)
        if report and not read(report):
            report = None
    elif not report and latest:
        for item in reports[:3]:
            stamp = item[0]
            if stamp > latest[0] + _NEAR:
                continue
            if not related(stamp) or (stopped and stamp <= latest[0]):
                break  # 其余报告只会更早
            if not read(item):
                continue
            other = _game_version(read(item))
            if stopped or (game and other and game != other):
                if stamp > latest[0]:
                    report, latest, body = item, None, ""
                break
            report = item
            break

    # JVM 甚至可能在创建游戏日志前就失败。短时间重试时，需有明确的启动失败证据。
    anchor = max(filter(None, (report, latest)), key=lambda item: item[0], default=None)
    if launcher and (not anchor or launcher[0] > anchor[0] + 2):
        tail = read(launcher)[-65536:]
        if tail and (not anchor or _PRELAUNCH.search(tail) or
                     (launcher[0] > anchor[0] + _NEAR and _has_failure(tail))):
            result.add(launcher[1], "launcher", input_index, normal_stop=_normal_stop(tail))
            return

    if report:
        result.add(report[1], "referenced" if ref else "report", input_index)
    if latest:
        reason = "archive" if _ARCHIVE.match(latest[1].file_name) else "latest"
        if latest[1].type in _REPORTS:
            reason = "report"
        result.add(latest[1], "companion" if report else reason, input_index,
                   normal_stop=stopped and report is None)
        if stopped:
            return
    # debug.log 常是 latest.log 的超集。已有明确故障时不再把它整份跑一遍。
    if latest and not report and not ref and not _has_failure(body):
        for extra in (debug, launcher):
            if not extra or extra == latest or not related(extra[0]):
                continue
            extra_text = read(extra)
            if (_has_failure(extra_text) and not _normal_stop(extra_text)
                    and (not game or _game_version(extra_text) in ("", game))):
                result.add(extra[1], "fallback", input_index)
                break

    # 只有本次运行明确出现相关脚本线索时再找旁证；最多补一份。
    if not (LogType.KUBE_JS in by_type or LogType.CRAFT_TWEAKER in by_type):
        return
    evidence = (body + "\n" + (read(report) if report else "")).lower()
    # 已加载模组清单里出现脚本引擎的名字不是脚本故障；还要有错误、调用栈或脚本路径。
    script_hints = {
        name for name in ("kubejs", "crafttweaker") if name in evidence and re.search(
            r"(?:error|failed|exception|at )[^\r\n]{0,200}" + name
            + r"|" + name + r"[^\r\n]{0,200}(?:error|failed|exception|scripts[/\\]|\.js\b|\.zs\b)", evidence)
    }
    for item in ordered:
        stamp, log = item
        if log.type not in (LogType.KUBE_JS, LogType.CRAFT_TWEAKER):
            continue
        marker = "kubejs" if log.type == LogType.KUBE_JS else "crafttweaker"
        if anchor and (abs(stamp - anchor[0]) > _NEAR or marker not in script_hints
                       or (started is not None and stamp < started - 2)):
            continue
        if read(item) and (not anchor or re.search(r"\[ERR|/ERROR\]|Error in '|(?:Type|Reference)Error:", read(item))):
            result.add(log, "script", input_index)
            break


def select_logs(instance_dir="", custom_files=None):
    """手选文件逐个保留。手选目录各取一组；不再混入路径框预填实例的当前日志。"""
    result = LogSelection()
    paths = [Path(p) for p in custom_files or () if p]
    if instance_dir and not paths:
        paths.insert(0, Path(instance_dir))
    seen = set()
    for input_index, path in enumerate(paths, 1):
        try:
            path = path.resolve()
            if path in seen:
                continue
            seen.add(path)
            if path.is_file():
                log = Log(path, infer_log_type(path))
                if log.reader.prepare(manual=True).strip():
                    result.add(log, "manual", input_index)
                else:
                    result.unreadable += 1
            elif path.is_dir():
                _select_folder(path, result, input_index, loose=bool(custom_files))
            else:
                result.unreadable += 1
        except OSError:
            result.unreadable += 1
    if len(paths) > 1:
        for source in result.sources:
            source["label"] = "[%d] %s" % (source["input"], source["name"])
    return result
