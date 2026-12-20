# core/crash_analyser/regex_compat.py
"""Java java.util.regex → Python re 适配层。

崩溃规则里的 pattern 是按 Java 方言写的。直接照搬会踩两个坑：

1. **编译期就炸**：`\\R`（任意换行序列）在 Python 里是非法转义，`re.compile`
   抛 `error: bad escape \\R`。而 Java 侧的 RegexChecker 是
   `catch (Exception) { return false; }`，移植后这些规则会**永远静默不匹配** ——
   不报错、不崩溃，最难查的一类 bug。
2. **能编译但语义不同**：Java 默认 `\\d \\w \\s` 只匹配 ASCII
   （没开 UNICODE_CHARACTER_CLASS），Python 默认是 Unicode 语义。

差分测试（tools/test_crash_core.py::RegexCompatTests）覆盖了这两点。

=============  =========================================  =====================================
构造           Java 语义                                  Python 处理
=============  =========================================  =====================================
\\R            任意换行序列（CRLF/LF/VT/FF/NEL…）          展开成非捕获分组
\\h            水平空白                                   展开成字符类
\\v            垂直空白                                   展开成字符类
\\Q..\\E       字面量引用                                 re.escape
(?<name>)     命名捕获组                                 (?P<name>)
\\z / \\Z       绝对结尾 / 结尾或末尾换行之前                 \\Z / (?=\\n?\\Z)
\\d \\w \\s     仅 ASCII                                  编译时加 re.ASCII
=============  =========================================  =====================================
"""

import re

# Java Pattern 的 \R
_LINEBREAK = r"(?:\r\n|[\n\u000b\f\r\u0085\u2028\u2029])"
_HORIZONTAL_WS = r"[ \t\u00a0\u1680\u180e\u2000-\u200a\u202f\u205f\u3000]"
_VERTICAL_WS = r"[\n\u000b\f\r\u0085\u2028\u2029]"

_UNSUPPORTED = re.compile(r"\\[pP]\{")


class JavaRegexUnsupportedError(ValueError):
    """pattern 用了本适配层尚未覆盖的 Java 专有构造。"""


def java_pattern_to_python(pattern):
    """把 Java 正则字面量翻译成 Python 可编译的等价形式。"""
    if _UNSUPPORTED.search(pattern):
        raise JavaRegexUnsupportedError("\\p{...} / \\P{...} 暂不支持: %s" % pattern)

    out = []
    i = 0
    n = len(pattern)
    while i < n:
        ch = pattern[i]
        if ch == "\\" and i + 1 < n:
            nxt = pattern[i + 1]
            if nxt == "Q":
                end = pattern.find("\\E", i + 2)
                literal = pattern[i + 2:] if end < 0 else pattern[i + 2:end]
                out.append(re.escape(literal))
                i = n if end < 0 else end + 2
                continue
            if nxt == "R":
                out.append(_LINEBREAK)
                i += 2
                continue
            if nxt == "h":
                out.append(_HORIZONTAL_WS)
                i += 2
                continue
            if nxt == "v":
                out.append(_VERTICAL_WS)
                i += 2
                continue
            if nxt == "z":
                out.append(r"\Z")
                i += 2
                continue
            if nxt == "Z":
                out.append(r"(?=\n?\Z)")
                i += 2
                continue
            out.append(pattern[i:i + 2])
            i += 2
            continue
        if ch == "(" and pattern.startswith("(?<", i):
            after = pattern[i + 3:i + 4]
            if after not in ("=", "!"):
                # 命名捕获组 (?<name>...) → (?P<name>...)
                out.append("(?P<")
                i += 3
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def compile_java(pattern, flags=0):
    """编译 Java 方言的 pattern，并保持 Java 默认的 ASCII 类语义。"""
    return re.compile(java_pattern_to_python(pattern), flags | re.ASCII)
