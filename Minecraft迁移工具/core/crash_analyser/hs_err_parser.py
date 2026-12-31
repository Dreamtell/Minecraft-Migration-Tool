# core/crash_analyser/hs_err_parser.py
"""hs_err_pid*.log 解析：对应 Crash Assistant 的 HsErrParser / HsErrParsingResult。

规则只需要两样东西：
    1. "Problematic frame"（出错的那一帧）—— 15 条 hs_err 规则里有 12 条只是判断它含不含某个 dll；
    2. 内存/页文件那一行 —— 判断"页文件是不是被关了"（InsufficientMemory 用）。

Java 版把结果缓存在 WeakHashMap<Log, ...> 里；这里挂到 Log 实例上，
效果一致（同一个 Log 只解析一次），也避免弱引用键要求可哈希。
"""

import re
from dataclasses import dataclass

from .logs import LogType

_INSUFFICIENT_MEMORY_LINE = "# There is insufficient memory for the Java Runtime Environment to continue."
_MEMORY_PATTERN = re.compile(
    r"(Memory:[^\n]*physical (\d+)M[^\n]*)\n(TotalPageFile size (\d+)M[^\n]*)")


@dataclass
class HsErrParsingResult:
    problematic_frame: str = None
    problematic_frame_full_string: str = None
    physical_memory: int = None
    page_file_size: int = None
    frame_index: int | None = None

    def append_full(self, text):
        if not text:
            return
        if self.problematic_frame_full_string is None:
            self.problematic_frame_full_string = text
        else:
            self.problematic_frame_full_string += text

    @property
    def is_page_file_disabled(self):
        """页文件和物理内存一样大 → 基本等于没开页文件。"""
        return (self.physical_memory is not None
                and self.physical_memory == self.page_file_size)


def parse_hs_err(log):
    """解析 hs_err；非 HS_ERR 类型返回 None（对齐 Java 的 Optional.empty()）。"""
    if log.type != LogType.HS_ERR:
        return None
    cached = getattr(log, "_hs_err_result", None)
    if cached is not None:
        return cached

    result = HsErrParsingResult()
    is_insufficient_memory = False
    lines = log.reader.get_all_lines_list()
    for i, line in enumerate(lines):
        if "# Problematic frame:" in line:
            full_string = line
            if i + 1 < len(lines):
                frame = lines[i + 1]
                full_string += "\n" + frame
                if (frame.strip() == "#" and i + 2 < len(lines)
                        and "error occurred during error reporting" in lines[i + 2]):
                    frame = lines[i + 2]
                    full_string += "\n" + frame
                result.frame_index = i + full_string.count("\n")
                result.problematic_frame = frame
                result.problematic_frame_full_string = full_string
                break
        elif _INSUFFICIENT_MEMORY_LINE in line:
            result.frame_index = i
            result.problematic_frame = line
            result.problematic_frame_full_string = line
            is_insufficient_memory = True
            break

    _parse_memory_settings(log, result, is_insufficient_memory)
    log._hs_err_result = result
    return result


def _parse_memory_settings(log, result, is_insufficient_memory):
    text = log.reader.get_all_lines_string()
    match = _MEMORY_PATTERN.search(text)
    if not match:
        return
    memory_line, physical, page_file_line, page_file = match.groups()
    if is_insufficient_memory:
        result.append_full("\n...\n" + memory_line + "\n" + page_file_line)
        # Java 这里还会追加当前内存参数；由 InsufficientMemory 规则自己补
    result.physical_memory = int(physical)
    result.page_file_size = int(page_file)


def count_matched_frames(log, *frames):
    result = parse_hs_err(log)
    if result is None or result.problematic_frame is None:
        return 0
    return sum(1 for frame in frames if frame in result.problematic_frame)


def hs_err_contains_one_of_frames(log, *frames):
    return count_matched_frames(log, *frames) > 0


def hs_err_contains_all_of_frames(log, *frames):
    return count_matched_frames(log, *frames) == len(frames)
