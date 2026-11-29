# core/crash_analyser/java_compat.py
"""Java 语义兼容层。

崩溃诊断这套逻辑是从 Crash Assistant（Java）逐类移植过来的，很多地方依赖的是
**Java 的**字符串/数字语义，而不是 Python 的"看起来一样"的写法：

    Java                          Python（不等价）              后果
    String.trim()                 str.strip()                    连 \\xa0 一起删
    Integer.parseInt / Long       int()                          接受 "1_0"、无位宽上限
    Character.isDigit             str.isdigit()                  接受 '²'（Java 不是数字）
    String.length()               len()                          emoji 算 1 而不是 2
    Character.isWhitespace        str.isspace()                  对 \\xa0 的判定相反

所以这里集中放"必须逐位一致"的垫片，别在别处用更自然的写法替换。
"""

import re
import unicodedata

INT_MIN = -(2 ** 31)
INT_MAX = 2 ** 31 - 1
LONG_MIN = -(2 ** 63)
LONG_MAX = 2 ** 63 - 1

# \t \n \v \f \r 与 U+001C..U+001F
_JAVA_WS_EXTRA = frozenset("\t\n\u000b\f\r\u001c\u001d\u001e\u001f")
# U+00A0、U+2007、U+202F：Character.isWhitespace 明确排除的三种不换行空格
_NON_BREAKING_SPACES = frozenset("   ")
_DECIMAL_RE = re.compile(r"[+-]?\d+", re.UNICODE)


def java_trim(value):
    """String.trim()：只去掉码点 <= U+0020 的首尾字符。"""
    start = 0
    end = len(value)
    while start < end and value[start] <= " ":
        start += 1
    while end > start and value[end - 1] <= " ":
        end -= 1
    return value[start:end]


def java_is_whitespace(ch):
    """Character.isWhitespace(char)：Zs/Zl/Zp，但不含三种不换行空格。"""
    if ch in _JAVA_WS_EXTRA:
        return True
    if ch in _NON_BREAKING_SPACES:
        return False
    return unicodedata.category(ch) in ("Zs", "Zl", "Zp")


def java_parse_int(value):
    """Integer.parseInt：允许 +/-, 前后空白非法, 超出 32 位抛 ValueError。"""
    if not _DECIMAL_RE.fullmatch(value):
        raise ValueError("For input string: %r" % (value,))
    result = int(value, 10)
    if result < INT_MIN or result > INT_MAX:
        raise ValueError('For input string: "%s"' % value)
    return result


def java_parse_long(value):
    """Long.parseLong：同上，64 位范围。"""
    if not _DECIMAL_RE.fullmatch(value):
        raise ValueError("For input string: %r" % (value,))
    result = int(value, 10)
    if result < LONG_MIN or result > LONG_MAX:
        raise ValueError('For input string: "%s"' % value)
    return result


def len_utf16(value):
    """Java String.length()：UTF-16 码元数（emoji 是 2）。"""
    return len(value.encode("utf-16-le", "surrogatepass")) // 2


def contains_control_character(value):
    """Character.isISOControl：U+0000-U+001F、U+007F-U+009F。"""
    return any(ord(c) <= 0x1F or 0x7F <= ord(c) <= 0x9F for c in value)
