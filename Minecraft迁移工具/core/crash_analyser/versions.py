# core/crash_analyser/versions.py
"""版本比较：Apache Maven 的 ComparableVersion（从 Crash Assistant 移植）。

**为什么不用 core.scanner.compare_versions**
    scanner 里的那个是给 mod 版本排序写的，规则宽松（"1.19.2-0.14.21" 这类），
    只回答"谁更新"。崩溃分析需要的是 Maven 的语义：限定词顺序
    （alpha < beta < milestone < rc < snapshot < 空 < sp）、`1.0 == 1`、
    `1.0.0.X1 < 1.0.0-X2 < 1.0.1`、超长数字走 BigInteger 分支。
    两者结论在普通版本号上一致，在带限定词的版本上会出现差异，
    所以**先并存**，别在一次改动里把迁移界面的判定一起换掉
    （验证见 tools/test_crash_core.py 的 cross_check 用例）。

移植要点：
    * Java 用 IntItem/LongItem/BigIntegerItem 三档宽度；Python 整数是任意精度，
      这里保留分档结构只为对照原文，比较结论与数值比较一致。
    * Java String.compareTo 按 UTF-16 码元比较，Python 按码点，含 emoji 时不同，
      统一走 java_str_cmp。
    * Character.isDigit 等价 Unicode Nd，对应 str.isdecimal()，不是 isdigit()。
"""

from functools import total_ordering

MAX_INTITEM_LENGTH = 9
MAX_LONGITEM_LENGTH = 18

INT_ITEM = 3
LONG_ITEM = 4
BIGINTEGER_ITEM = 0
STRING_ITEM = 1
LIST_ITEM = 2


def java_str_cmp(a, b):
    """等价 Java a.compareTo(b)：按 UTF-16 码元逐位比较。"""
    ab = a.encode("utf-16-be", "surrogatepass")
    bb = b.encode("utf-16-be", "surrogatepass")
    if ab == bb:
        return 0
    return -1 if ab < bb else 1


def _java_is_digit(ch):
    return ch.isdecimal()


class _Item:
    def get_type(self):  # pragma: no cover - 接口声明
        raise NotImplementedError

    def compare_to(self, item):  # pragma: no cover
        raise NotImplementedError

    def is_null(self):  # pragma: no cover
        raise NotImplementedError


class _IntItem(_Item):
    ZERO = None  # 类定义之后再补，见下

    def __init__(self, value=0):
        self.value = value

    @classmethod
    def parse(cls, text):
        # Java: Integer.parseInt(str) —— 长度 <= 9 保证不溢出
        return cls(int(text, 10))

    def get_type(self):
        return INT_ITEM

    def is_null(self):
        return self.value == 0

    def compare_to(self, item):
        if item is None:
            return 0 if self.value == 0 else 1  # 1.0 == 1, 1.1 > 1
        t = item.get_type()
        if t == INT_ITEM:
            other = item.value
            return -1 if self.value < other else (0 if self.value == other else 1)
        if t in (LONG_ITEM, BIGINTEGER_ITEM):
            return -1
        if t == STRING_ITEM:
            return 1  # 1.1 > 1-sp
        if t == LIST_ITEM:
            return 1  # 1.1 > 1-1
        raise RuntimeError("invalid item: %r" % (type(item),))

    def __eq__(self, other):
        return isinstance(other, _IntItem) and self.value == other.value

    def __hash__(self):
        return hash(self.value)

    def __str__(self):
        return str(self.value)


_IntItem.ZERO = _IntItem()


class _LongItem(_Item):
    def __init__(self, value):
        self.value = value

    @classmethod
    def parse(cls, text):
        return cls(int(text, 10))

    def get_type(self):
        return LONG_ITEM

    def is_null(self):
        return self.value == 0

    def compare_to(self, item):
        if item is None:
            return 0 if self.value == 0 else 1
        t = item.get_type()
        if t == INT_ITEM:
            return 1
        if t == LONG_ITEM:
            other = item.value
            return -1 if self.value < other else (0 if self.value == other else 1)
        if t == BIGINTEGER_ITEM:
            return -1
        if t == STRING_ITEM:
            return 1
        if t == LIST_ITEM:
            return 1
        raise RuntimeError("invalid item: %r" % (type(item),))

    def __eq__(self, other):
        return isinstance(other, _LongItem) and self.value == other.value

    def __hash__(self):
        # Java: (int) (value ^ (value >>> 32))
        v = self.value & 0xFFFFFFFFFFFFFFFF
        return (v ^ (v >> 32)) & 0xFFFFFFFF

    def __str__(self):
        return str(self.value)


class _BigIntegerItem(_Item):
    def __init__(self, value):
        self.value = value

    @classmethod
    def parse(cls, text):
        return cls(int(text, 10))

    def get_type(self):
        return BIGINTEGER_ITEM

    def is_null(self):
        return self.value == 0

    def compare_to(self, item):
        if item is None:
            return 0 if self.value == 0 else 1
        t = item.get_type()
        if t in (INT_ITEM, LONG_ITEM):
            return 1
        if t == BIGINTEGER_ITEM:
            other = item.value
            return -1 if self.value < other else (0 if self.value == other else 1)
        if t == STRING_ITEM:
            return 1
        if t == LIST_ITEM:
            return 1
        raise RuntimeError("invalid item: %r" % (type(item),))

    def __eq__(self, other):
        return isinstance(other, _BigIntegerItem) and self.value == other.value

    def __hash__(self):
        return hash(self.value)

    def __str__(self):
        return str(self.value)


class _StringItem(_Item):
    QUALIFIERS = ["alpha", "beta", "milestone", "rc", "snapshot", "", "sp"]
    ALIASES = {"ga": "", "final": "", "release": "", "cr": "rc"}
    RELEASE_VERSION_INDEX = str(QUALIFIERS.index(""))

    def __init__(self, value, followed_by_digit=False):
        if followed_by_digit and len(value) == 1:
            # a1 = alpha-1, b1 = beta-1, m1 = milestone-1
            value = {"a": "alpha", "b": "beta", "m": "milestone"}.get(value, value)
        self.value = self.ALIASES.get(value, value)

    def get_type(self):
        return STRING_ITEM

    def is_null(self):
        return java_str_cmp(self.comparable_qualifier(self.value),
                            self.RELEASE_VERSION_INDEX) == 0

    @classmethod
    def comparable_qualifier(cls, qualifier):
        try:
            i = cls.QUALIFIERS.index(qualifier)
        except ValueError:
            i = -1
        return "%d-%s" % (len(cls.QUALIFIERS), qualifier) if i == -1 else str(i)

    def compare_to(self, item):
        if item is None:
            # 1-rc < 1, 1-ga > 1
            return java_str_cmp(self.comparable_qualifier(self.value),
                                self.RELEASE_VERSION_INDEX)
        t = item.get_type()
        if t in (INT_ITEM, LONG_ITEM, BIGINTEGER_ITEM):
            return -1  # 1.any < 1.1 ?
        if t == STRING_ITEM:
            return java_str_cmp(self.comparable_qualifier(self.value),
                                self.comparable_qualifier(item.value))
        if t == LIST_ITEM:
            return -1  # 1.any < 1-1
        raise RuntimeError("invalid item: %r" % (type(item),))

    def __eq__(self, other):
        return isinstance(other, _StringItem) and self.value == other.value

    def __hash__(self):
        return hash(self.value)

    def __str__(self):
        return self.value


class _ListItem(_Item, list):
    def __init__(self):
        list.__init__(self)

    def get_type(self):
        return LIST_ITEM

    def is_null(self):
        return len(self) == 0

    def normalize(self):
        i = len(self) - 1
        while i >= 0:
            last_item = self[i]
            if last_item.is_null():
                # 去掉末尾的 null 项：0、""、空列表
                del self[i]
            elif not isinstance(last_item, _ListItem):
                break
            i -= 1

    def compare_to(self, item):
        if item is None:
            if len(self) == 0:
                return 0  # 1-0 = 1- (normalize) = 1
            # 与 null 比较时遍历整个列表（MNG-6964）
            for it in self:
                result = it.compare_to(None)
                if result != 0:
                    return result
            return 0
        t = item.get_type()
        if t in (INT_ITEM, LONG_ITEM, BIGINTEGER_ITEM):
            return -1  # 1-1 < 1.0.x
        if t == STRING_ITEM:
            return 1  # 1-1 > 1-sp
        if t == LIST_ITEM:
            left_items = list(self)
            right_items = list(item)
            n = max(len(left_items), len(right_items))
            for i in range(n):
                left = left_items[i] if i < len(left_items) else None
                right = right_items[i] if i < len(right_items) else None
                # 若左侧更短，则取反比较结果
                if left is None:
                    result = 0 if right is None else -1 * right.compare_to(left)
                else:
                    result = left.compare_to(right)
                if result != 0:
                    return result
            return 0
        raise RuntimeError("invalid item: %r" % (type(item),))

    def __str__(self):
        buffer = []
        for item in self:
            if buffer:
                buffer.append("-" if isinstance(item, _ListItem) else ".")
            buffer.append(str(item))
        return "".join(buffer)

    def to_list_string(self):
        parts = []
        for item in self:
            if isinstance(item, _ListItem):
                parts.append(item.to_list_string())
            else:
                parts.append(str(item))
        return "[" + ", ".join(parts) + "]"


@total_ordering
class ComparableVersion:
    """Maven 版本号，可与其它 ComparableVersion 比较。"""

    def __init__(self, version):
        self.value = ""
        self.canonical = None
        self.items = _ListItem()
        self.parse_version(version)

    def parse_version(self, version):
        self.value = version

        items = _ListItem()
        self.items = items

        version = version.lower()  # Java: toLowerCase(Locale.ENGLISH)

        current = items
        stack = [current]

        is_digit = False
        start_index = 0

        for i, c in enumerate(version):
            if c == ".":
                if i == start_index:
                    current.append(_IntItem.ZERO)
                else:
                    current.append(_parse_item(is_digit, version[start_index:i]))
                start_index = i + 1
            elif c == "-":
                if i == start_index:
                    current.append(_IntItem.ZERO)
                else:
                    current.append(_parse_item(is_digit, version[start_index:i]))
                start_index = i + 1
                current = _ListItem()
                items.append(current)
                stack.append(current)
            elif _java_is_digit(c):
                if not is_digit and i > start_index:
                    # 1.0.0.X1 < 1.0.0-X2：把 .X 当作 -X
                    if len(current) > 0:
                        current = _ListItem()
                        items.append(current)
                        stack.append(current)
                    current.append(_StringItem(version[start_index:i], True))
                    start_index = i
                    current = _ListItem()
                    items.append(current)
                    stack.append(current)
                is_digit = True
            else:
                if is_digit and i > start_index:
                    current.append(_parse_item(True, version[start_index:i]))
                    start_index = i
                    current = _ListItem()
                    items.append(current)
                    stack.append(current)
                is_digit = False

        if len(version) > start_index:
            # 1.0.0.X1 < 1.0.0-X2
            if not is_digit and len(current) > 0:
                current = _ListItem()
                items.append(current)
                stack.append(current)
            current.append(_parse_item(is_digit, version[start_index:]))

        while stack:
            current = stack.pop()
            current.normalize()

    def get_canonical(self):
        if self.canonical is None:
            self.canonical = str(self.items)
        return self.canonical

    def compare_to(self, o):
        return self.items.compare_to(o.items)

    def __eq__(self, other):
        return isinstance(other, ComparableVersion) and list(self.items) == list(other.items)

    def __hash__(self):
        return hash(tuple(str(i) for i in self.items))

    def __lt__(self, other):
        return self.compare_to(other) < 0

    def __str__(self):
        return self.value

    def __repr__(self):
        return "ComparableVersion(%r)" % self.value


def _parse_item(is_digit, buf):
    if is_digit:
        buf = _strip_leading_zeroes(buf)
        if len(buf) <= MAX_INTITEM_LENGTH:
            return _IntItem.parse(buf)
        if len(buf) <= MAX_LONGITEM_LENGTH:
            return _LongItem.parse(buf)
        return _BigIntegerItem.parse(buf)
    return _StringItem(buf, False)


def _strip_leading_zeroes(buf):
    if not buf:
        return "0"
    for i, c in enumerate(buf):
        if c != "0":
            return buf[i:]
    return buf


# ---------------------------------------------------------------------------
# 对应 Java 的 VersionUtils
# ---------------------------------------------------------------------------

def is_greater_than_or_equal(version1, version2):
    return ComparableVersion(version1).compare_to(ComparableVersion(version2)) >= 0


def is_lower_than_or_equal(version1, version2):
    return ComparableVersion(version1).compare_to(ComparableVersion(version2)) <= 0


def is_lower(version1, version2):
    return ComparableVersion(version1).compare_to(ComparableVersion(version2)) < 0


def is_greater(version1, version2):
    return ComparableVersion(version1).compare_to(ComparableVersion(version2)) > 0


def is_equal(version1, version2):
    return ComparableVersion(version1).compare_to(ComparableVersion(version2)) == 0


def in_range(version, min_version, max_version):
    """区间判断（含端点）；对某些畸形版本格式可能退化为开区间。"""
    v = ComparableVersion(version)
    low = ComparableVersion(min_version)
    high = ComparableVersion(max_version)
    return v.compare_to(low) >= 0 and v.compare_to(high) <= 0
