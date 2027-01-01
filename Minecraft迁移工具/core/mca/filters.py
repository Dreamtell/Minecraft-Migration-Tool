# core/mca/filters.py
"""区块过滤表达式：解析、求值、按表达式挑区块。

语法参照 MCA Selector 的 FilterParser。AND 优先于 OR，括号可改变求值顺序。
每组至少包含一个条件。

    DataVersion = 3465 AND xPos > 0
    (Status = full OR Status = features) AND !(Biome contains minecraft:plains)
    InhabitedTime > 30m AND Palette contains "minecraft:oak_log"

规则（与 Java 版逐条对应）：
  * 运算符是 AND / OR（大写），第一个条件前的运算符隐含 AND
  * 只有整组可以被 ! 取反：!(...)
  * 字段名与比较符必须精确匹配；两边要用空格分开（`DataVersion = 1` 而不是 `DataVersion=1`）
  * 值可以加双引号；不加引号时只允许 [a-zA-Z0-9,-+:]，所以带下划线的方块名要加引号
  * 组求值：遇到 AND 且当前结果已为假就跳过后续条件；遇到 OR 且当前结果为真立刻返回

支持的字段：
    DataVersion     数值
    InhabitedTime   数值；带单位时按秒换算（15s / 3h / 2d，最后乘 20 转刻度）
    xPos yPos zPos  数值
    LastUpdate      数值
    Timestamp       数值（区域文件头里的时间戳）
    #Entities       数值
    #TileEntities   数值
    #ProtoEntities  数值（仍留在区块里、还没搬进 entities 文件的实体）
    LightPopulated  数值，只接受 0 / 1（1.14+ 读 isLightOn，1.9–1.13 读 Level.LightPopulated）
    Compression     = / !=（gzip、zlib、uncompressed、lz4、none、custom）
    Status          = / !=
    Palette         contains / !contains / intersects / !intersects / = / !=
    Biome           contains / !contains / intersects（1.18+ 才按名字查，见 versions.py）
    Entities        contains / !contains / intersects

数值或状态读取结果为 None 时，所有比较都为假（包括 !=）。集合字段读不到时，
正向比较为假，否定比较为真。计数字段在没有相应列表时按 0 比较。
"""

import re

from . import versions
from .compression import name_of
from .errors import ChunkReadError, RegionFormatError
from .selection import Selection

__all__ = ["parse", "apply", "evaluate", "matches", "ParseError", "FilterError",
           "Group", "Filter", "FilterResult"]

AND = "AND"
OR = "OR"
NUMERIC = ("=", "!=", "<", ">", ">=", "<=")
TEXT = ("contains", "!contains", "intersects")
TEXT_FULL = TEXT + ("!intersects",)


class ParseError(ValueError):
    """过滤表达式写错了。"""


class FilterError(ValueError):
    """值解析失败（数字格式、时长格式等）。"""


# ----------------------------------------------------------------- 值的解析

_UNIT_SECONDS = {
    "y": 31536000, "year": 31536000, "years": 31536000,
    "month": 2592000, "months": 2592000,
    "d": 86400, "day": 86400, "days": 86400,
    "h": 3600, "hour": 3600, "hours": 3600,
    "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
    "s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
}
_DURATION_RE = re.compile(r"(?P<data>\d+)\W*(?P<unit>years?|y|months?|days?|d|hours?|h|"
                          r"minutes?|mins?|m|seconds?|secs?|s)")


def parse_duration(text):
    """'1h30m' -> 5400（秒）。写法与 Java 版 TextHelper.parseDuration 一致。"""
    total = 0
    rest = text
    found = False
    for match in _DURATION_RE.finditer(text):
        total += int(match.group("data")) * _UNIT_SECONDS[match.group("unit").lower()]
        rest = rest.replace(match.group(0), "", 1)
        found = True
    if not found:
        raise FilterError("解析不出时长：%r" % (text,))
    if rest.strip():
        raise FilterError("时长里有多余内容：%r" % (rest.strip(),))
    return total


def _split_names(raw):
    """逗号分隔的 id 列表；没写命名空间的补 minecraft:，单引号包裹的去掉引号。"""
    names = []
    for part in raw.replace(" ", "").split(","):
        if not part:
            continue
        if len(part) >= 2 and part[0] == part[-1] == "'":
            part = part[1:-1]
        if ":" not in part:
            part = "minecraft:" + part
        names.append(part)
    return tuple(names)


def _parse_int(raw):
    try:
        return int(raw.replace(" ", ""))
    except ValueError as exc:
        raise FilterError("不是整数：%r" % (raw,)) from exc


# ----------------------------------------------------------------- 字段

class Field:
    """一种过滤字段：怎么解析值、怎么从区块里取值、怎么比较。"""

    name = ""
    comparators = NUMERIC

    def parse_value(self, raw):
        raise NotImplementedError

    def read(self, data):
        raise NotImplementedError

    def match(self, comparator, value, data):
        raise NotImplementedError

    def format_value(self, value):
        return str(value)


class NumberField(Field):
    comparators = NUMERIC

    def parse_value(self, raw):
        return _parse_int(raw)

    def match(self, comparator, value, data):
        actual = self.read(data)
        if actual is None:                 # 字段不存在 / 版本不支持
            return False
        if comparator == "=":
            return actual == value
        if comparator == "!=":
            return actual != value
        if comparator == "<":
            return actual < value
        if comparator == ">":
            return actual > value
        if comparator == "<=":
            return actual <= value
        if comparator == ">=":
            return actual >= value
        return False


class DataVersionField(NumberField):
    name = "DataVersion"

    def read(self, data):
        return data.data_version


class InhabitedTimeField(NumberField):
    name = "InhabitedTime"

    def parse_value(self, raw):
        try:
            return _parse_int(raw)          # 纯数字 = 刻度，和 Java 版一致
        except FilterError:
            return parse_duration(raw) * 20

    def read(self, data):
        return versions.access_for_chunk(data.region).inhabited_time(data.region)


class _PositionField(NumberField):
    method = ""

    def read(self, data):
        return getattr(versions.access_for_chunk(data.region), self.method)(data.region)


class XPosField(_PositionField):
    name = "xPos"
    method = "x_pos"


class YPosField(_PositionField):
    name = "yPos"
    method = "y_pos"


class ZPosField(_PositionField):
    name = "zPos"
    method = "z_pos"


class LastUpdateField(NumberField):
    name = "LastUpdate"

    def read(self, data):
        return versions.access_for_chunk(data.region).last_update(data.region)


class TimestampField(NumberField):
    name = "Timestamp"

    def read(self, data):
        return int(data.timestamp)


class EntityAmountField(NumberField):
    name = "#Entities"

    def read(self, data):
        return versions.access_for_chunk(data.region).entity_count(data.entities, data.region)


class TileEntityAmountField(NumberField):
    name = "#TileEntities"

    def read(self, data):
        return versions.access_for_chunk(data.region).tile_entity_count(data.region)


class ProtoEntityAmountField(NumberField):
    name = "#ProtoEntities"

    def read(self, data):
        return versions.access_for_chunk(data.region).proto_entity_count(data.region)


class LightPopulatedField(NumberField):
    name = "LightPopulated"

    def parse_value(self, raw):
        value = _parse_int(raw)
        # Java 版只接受 0 / 1，其它数字算表达式写错
        if value not in (0, 1):
            raise FilterError("LightPopulated 只能是 0 或 1：%r" % (raw,))
        return value

    def read(self, data):
        return versions.access_for_chunk(data.region).light_populated(data.region)


class CompressionField(Field):
    name = "Compression"
    comparators = ("=", "!=")

    def parse_value(self, raw):
        return raw.strip().lower()

    def read(self, data):
        return name_of(data.compression)

    def match(self, comparator, value, data):
        actual = self.read(data)
        return (actual == value) if comparator == "=" else (actual != value)


class StatusField(Field):
    name = "Status"
    comparators = ("=", "!=")

    def parse_value(self, raw):
        # 与 Java 的 StatusRegistry 一致：没写命名空间的补 minecraft:
        return raw if ":" in raw else "minecraft:" + raw

    def read(self, data):
        # 旧存档中的 Status 可能只有 full 等短名。只在比较时补齐命名空间。
        status = versions.access_for_chunk(data.region).status(data.region)
        return None if status is None else self.parse_value(status)

    def match(self, comparator, value, data):
        actual = self.read(data)
        if actual is None:
            return False
        return (actual == value) if comparator == "=" else (actual != value)


class _NameSetField(Field):
    """一组 id 与区块里的集合比较。"""

    comparators = TEXT

    def parse_value(self, raw):
        names = _split_names(raw)
        if not names:
            raise FilterError("至少要写一个 id")
        return names

    def read(self, data):
        raise NotImplementedError

    def format_value(self, value):
        return ",".join(value)

    def match(self, comparator, value, data):
        actual = self.read(data)
        wanted = set(value)
        if comparator == "contains":
            return actual is not None and wanted <= actual
        if comparator == "!contains":
            return not (actual is not None and wanted <= actual)
        if comparator == "intersects":
            return actual is not None and bool(wanted & actual)
        if comparator == "!intersects":
            return not (actual is not None and bool(wanted & actual))
        if comparator == "=":
            return actual is not None and wanted == set(actual)
        if comparator == "!=":
            return not (actual is not None and wanted == set(actual))
        return False


class PaletteField(_NameSetField):
    name = "Palette"
    comparators = TEXT_FULL + ("=", "!=")

    def read(self, data):
        return versions.access_for_chunk(data.region).block_names(data.region)


class BiomeField(_NameSetField):
    name = "Biome"

    def read(self, data):
        return versions.access_for_chunk(data.region).biome_names(data.region)


class EntitiesField(_NameSetField):
    name = "Entities"

    def read(self, data):
        return versions.access_for_chunk(data.region).entity_ids(data.entities, data.region)


_FIELDS = {f.name: f for f in (
    DataVersionField(), InhabitedTimeField(), XPosField(), YPosField(), ZPosField(),
    LastUpdateField(), TimestampField(), EntityAmountField(), TileEntityAmountField(),
    ProtoEntityAmountField(), LightPopulatedField(),
    CompressionField(), StatusField(), PaletteField(), BiomeField(), EntitiesField(),
)}


# ----------------------------------------------------------------- 表达式树

class Filter:
    """叶子：字段 + 比较符 + 值，前面挂着与上一个条件的 AND/OR。"""

    __slots__ = ("field", "comparator", "value", "operator")

    def __init__(self, field, comparator, value, operator=AND):
        self.field = field
        self.comparator = comparator
        self.value = value
        self.operator = operator

    def matches(self, data):
        return self.field.match(self.comparator, self.value, data)

    def to_query(self):
        value = self.field.format_value(self.value)
        if not value or not re.fullmatch(r"[A-Za-z0-9,\-+:]+", value):
            value = '"%s"' % value.replace("\\", "\\\\").replace('"', '\\"')
        return "%s %s %s" % (self.field.name, self.comparator, value)

    def __repr__(self):
        return "<Filter %s>" % self.to_query()


class Group:
    """一组条件（可取反），matches 的算法与 Java 版 GroupFilter 逐行对应。"""

    __slots__ = ("children", "operator", "negated")

    def __init__(self, children=None, operator=AND, negated=False):
        self.children = list(children or [])
        self.operator = operator
        self.negated = bool(negated)

    def add(self, child):
        self.children.append(child)
        return child

    def matches(self, data):
        current = True
        for i, child in enumerate(self.children):
            if (child.operator == AND or i == 0) and current:
                current = child.matches(data)
            elif child.operator == OR:
                if current:
                    return not self.negated
                current = child.matches(data)
        return self.negated != current

    def to_query(self, depth=0):
        parts = []
        for i, child in enumerate(self.children):
            text = child.to_query(depth + 1) if isinstance(child, Group) else child.to_query()
            if i:
                text = "%s %s" % (child.operator, text)
            parts.append(text)
        body = " ".join(parts)
        if self.negated:
            return "!(%s)" % body
        return "(%s)" % body if depth > 0 and len(self.children) > 1 else body

    def __str__(self):
        return self.to_query()

    def __repr__(self):
        return "<Group %s>" % self.to_query()


# ----------------------------------------------------------------- 解析

_ALLOWED_VALUE_CHARS = set("abcdefghijklmnopqrstuvwxyz"
                           "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
                           "0123456789,-+:")


class _Scanner:
    def __init__(self, text):
        self.text = text
        self.pos = 0

    def eof(self):
        return self.pos >= len(self.text)

    def peek(self):
        return self.text[self.pos]

    def skip_ws(self):
        while not self.eof() and self.text[self.pos].isspace():
            self.pos += 1

    def simple(self):
        """读到空白为止（和 Java 的 parseSimpleString 一致）。"""
        start = self.pos
        while not self.eof() and not self.text[self.pos].isspace():
            self.pos += 1
        return self.text[start:self.pos]

    def value(self):
        """双引号字符串，或合法字符组成的一段；其它情况返回空串。"""
        if not self.eof() and self.peek() == '"':
            return self._quoted()
        start = self.pos
        while not self.eof() and self.peek() in _ALLOWED_VALUE_CHARS:
            self.pos += 1
        return self.text[start:self.pos]

    def _quoted(self):
        self.pos += 1
        out = []
        while not self.eof():
            ch = self.peek()
            self.pos += 1
            if ch == "\\":
                if self.eof():
                    break
                nxt = self.peek()
                self.pos += 1
                if nxt not in ('\\', '"'):
                    raise ParseError("不支持的转义：\\%s" % nxt)
                out.append(nxt)
            elif ch == '"':
                return "".join(out)
            else:
                out.append(ch)
        raise ParseError("引号没有闭合")

    def error(self, message):
        return ParseError("%s（位置 %d：%r）" % (message, self.pos, self.text[self.pos:][:24]))


def parse(text):
    """把过滤表达式解析成 Group。语法错抛 ParseError。"""
    scanner = _Scanner(text)
    scanner.skip_ws()
    if scanner.eof():
        raise ParseError("过滤表达式是空的")
    group = _parse_group(scanner)
    scanner.skip_ws()
    if not scanner.eof():
        raise scanner.error("表达式后面还有多余内容")
    return group


def _parse_group(scanner):
    group = Group()
    first = True
    scanner.skip_ws()
    while not scanner.eof() and scanner.peek() != ")":
        if first:
            operator = AND
            first = False
        else:
            operator = _parse_operator(scanner)
        scanner.skip_ws()

        negated = False
        if not scanner.eof() and scanner.peek() == "!":
            negated = True
            scanner.pos += 1
            scanner.skip_ws()

        if not scanner.eof() and scanner.peek() == "(":
            scanner.pos += 1
            child = _parse_group(scanner)
            child.operator = operator
            child.negated = negated
            group.add(child)
            scanner.skip_ws()
            if scanner.eof() or scanner.peek() != ")":
                raise scanner.error("缺少右括号")
            scanner.pos += 1
            scanner.skip_ws()
            continue
        if negated:
            raise scanner.error("只有整组可以取反，单个条件请用 != / !contains")

        group.add(_parse_filter(scanner, operator))
        scanner.skip_ws()
    if not group.children:
        raise scanner.error("条件组不能为空")
    return group


def _parse_operator(scanner):
    token = scanner.simple()
    if token not in (AND, OR):
        raise scanner.error("只认 AND / OR，收到 %r" % (token,))
    return token


def _parse_filter(scanner, operator):
    name = scanner.simple()
    field = _FIELDS.get(name)
    if field is None:
        raise scanner.error("没有这个过滤字段：%r" % (name,))
    scanner.skip_ws()

    comparator = scanner.simple()
    if comparator not in COMPARATORS_ALL:
        raise scanner.error("没有这个比较符：%r" % (comparator,))
    if comparator not in field.comparators:
        raise scanner.error("字段 %s 不支持比较符 %r" % (name, comparator))
    scanner.skip_ws()

    raw = scanner.value()
    if not raw:
        raise scanner.error("字段 %s 缺少值" % name)
    try:
        value = field.parse_value(raw)
    except FilterError as exc:
        raise scanner.error("字段 %s 的值有问题：%s" % (name, exc)) from exc
    return Filter(field, comparator, value, operator)


COMPARATORS_ALL = NUMERIC + TEXT_FULL


# ----------------------------------------------------------------- 求值

def matches(expression, chunk_data):
    """单个区块是否满足表达式。expression 可以是字符串或已解析的 Group。"""
    group = parse(expression) if isinstance(expression, str) else expression
    return group.matches(chunk_data)


def evaluate(expression, chunk_data):
    """matches 的别名，语义更直白。"""
    return matches(expression, chunk_data)


class FilterResult:
    """apply() 的结果：选中的区块、读不出来的区块、打不开的区域文件。"""

    __slots__ = ("selection", "unreadable", "broken_regions")

    def __init__(self):
        self.selection = Selection()
        self.unreadable = []
        self.broken_regions = []

    @property
    def count(self):
        return self.selection.count()

    def __repr__(self):
        return "<FilterResult %d 个区块，%d 个坏区块，%d 个坏区域文件>" % (
            self.count, len(self.unreadable), len(self.broken_regions))


def _region_may_contain(bounds, region_x, region_z):
    if bounds is None:
        return True
    if bounds.inverted:
        return True
    return bool(bounds.regions.get((region_x, region_z)))


def apply(regions, expression, bounds=None):
    """在 DimensionRegions 上求值，返回 FilterResult。

    只遍历区域文件里登记过的区块；bounds 给定时只看它选中的区块。
    单个区块读不出来不算错，记进 result.unreadable。
    """
    group = parse(expression) if isinstance(expression, str) else expression
    result = FilterResult()
    for region_x, region_z in regions.region_coords():
        if not _region_may_contain(bounds, region_x, region_z):
            continue
        try:
            region = regions.region("region", region_x, region_z)
        except (RegionFormatError, OSError) as exc:
            # 一个区域文件坏了不该让整次扫描中断
            result.broken_regions.append((region_x, region_z, str(exc)))
            continue
        for index in region.indices():
            chunk_x, chunk_z = region.chunk_coords(index)
            if bounds is not None and not bounds.is_chunk_selected(chunk_x, chunk_z):
                continue
            try:
                data = regions.chunk_data(chunk_x, chunk_z)
            except ChunkReadError as exc:
                result.unreadable.append((chunk_x, chunk_z, str(exc)))
                continue
            if data is None:
                continue
            if group.matches(data):
                result.selection.add_chunk(chunk_x, chunk_z)
    return result
