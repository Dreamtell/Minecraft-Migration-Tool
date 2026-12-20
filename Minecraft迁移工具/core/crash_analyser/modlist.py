# core/crash_analyser/modlist.py
"""modlist.txt 的解析与写出：对应 Crash Assistant 的 Mod / ModListTxtParser。

支持的格式（历史上都写出过，必须全部能读）：
    * 现代表格：``Mods count:`` + 竖线分列，Jar-in-Jar 行带缩进前缀
    * 旧版详细：缩进的 mixins / jarjar 段
    * 旧版简式：``xxx.jar : modid``

和 Java 版逐位对齐的点（差分测试见 tools/test_crash_core.py）：
    * String.trim() 只去 <= U+0020（用 java_trim，不用 str.strip）
    * "\\n" 分割保留末尾空行；BOM 只在第 0 个字符时剥离
    * Integer.parseInt / Long.parseLong 有 32/64 位范围
    * 表格行列宽按 UTF-16 码元算（emoji 占 2）
    * Mod 的判等只看 jar 名 → 去重保持"先出现者胜"

有意偏差：
    * Java 的 mixinConfigs 是 HashSet，迭代顺序未定义；这里用插入序 list，
      让写出结果稳定可测。依赖 HashSet 顺序的断言本来就不该写。
"""

import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .java_compat import (
    contains_control_character,
    java_is_whitespace,
    java_parse_int,
    java_parse_long,
    java_trim,
    len_utf16,
)

COUNT_PREFIX = "Mods count:"
MAX_IMPORT_BYTES = 16 * 1024 * 1024
MAX_IMPORT_CHARS = 16 * 1024 * 1024
MAX_TOP_LEVEL_MODS = 4096

_COLUMN_COUNT = 8
_MIXIN_SPLIT_RE = re.compile(r",[ \t\n\u000b\f\r]*")
_WS_RUN_RE = re.compile(r"[ \t\n\u000b\f\r]+")
_SEPARATOR_RE = re.compile(r"[-+]+$")


class ModListTxtParseException(IOError):
    """对应 Java 的同名异常；消息文案保持英文，与原文一致。"""


@dataclass(eq=False)
class Mod:
    """一个 mod 条目。字段与 Java 版一一对应（Boolean 三态用 None/True/False）。"""

    jar_name: str
    mod_id: str = None
    name: str = None
    version: str = None
    is_mcreator: bool = None
    is_loaded_by_connector: bool = None
    mixin_configs: list = field(default_factory=list)
    jar_jar_mods: list = field(default_factory=list)
    path_from_jar_jar: str = None
    curse_forge_hash: int = None
    modrinth_hash: str = None

    # Java: equals/hashCode 只比 jarName → LinkedHashSet 按 jar 名去重
    def __eq__(self, other):
        if self is other:
            return True
        if not isinstance(other, Mod):
            return False
        return self.jar_name == other.jar_name

    def __hash__(self):
        return hash(self.jar_name)

    def __str__(self):
        return ("Mod{fileName='%s', modId='%s', name='%s', version='%s', "
                "curseForgeHash='%s', modrinthHash='%s'}" % (
                    self.jar_name, self.mod_id, self.name, self.version,
                    self.curse_forge_hash, self.modrinth_hash))

    def is_mod_messed_up_with_version(self):
        """版本号是否与文件名对不上（Java 原有的启发式）。"""
        if self.version is None or self.mod_id is None:
            return True
        # Java 的 \d 只匹配 ASCII 数字；Python 的 \d 匹配全部 Nd → 用 [0-9]
        norm_version = java_trim(re.sub(
            r"[+._\-]", "", re.sub(r"fabric|neo|forge", "",
                                   re.sub(r"mc[0-9]+(\.[0-9]+)*", "", self.version.lower()))))
        norm_jar_name = java_trim(re.sub(
            r"[+._\-]", "", re.sub(r"fabric|neo|forge", "",
                                   re.sub(r"mc[0-9]+(\.[0-9]+)*", "", self.jar_name.lower()))))
        return norm_version not in norm_jar_name


# ---------------------------------------------------------------------------
# 路径校验（Java: ModListUtils.resolveDirectModFile）
# ---------------------------------------------------------------------------

class ModPathError(ValueError):
    """对应 IllegalArgumentException。"""


def resolve_direct_mod_file(file_name, mods_folder="mods"):
    """只允许 mods 目录下的直接文件名，挡住 ../ 和绝对路径。"""
    if (file_name is None or file_name == ""
            or file_name in (".", "..")
            or "/" in file_name or "\\" in file_name or ":" in file_name
            or file_name.endswith(".") or file_name.endswith(" ")
            or contains_control_character(file_name)):
        raise ModPathError("Mod jar name must be a direct file name: %s" % file_name)

    # Windows 上 Paths.get() 对 < > " | ? * 会抛 InvalidPathException；
    # 其他平台没有这条限制，行为差异已记录在 docs/CRASH_ANALYSER_INTEGRATION.md
    if os.name == "nt" and any(ch in '<>"|?*' for ch in file_name):
        raise ModPathError("Invalid mod jar name: %s" % file_name)

    from pathlib import PurePath
    pure = PurePath(file_name)
    if pure.is_absolute() or len(pure.parts) != 1 or pure.name != file_name:
        raise ModPathError("Mod jar name must be a direct file name: %s" % file_name)

    mods = Path(os.path.normpath(Path(mods_folder).absolute()))
    resolved = Path(os.path.normpath(os.path.join(mods, pure.name)))
    if resolved.parent != mods:
        raise ModPathError("Mod file is outside the configured mods directory: %s" % file_name)
    return resolved


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------

def parse_modlist_file(path, mods_folder="mods"):
    if path is None:
        raise ModListTxtParseException("No modlist.txt file was selected.")
    path = Path(path)
    if path.stat().st_size > MAX_IMPORT_BYTES:
        raise ModListTxtParseException("The modlist.txt is too large (maximum 16 MiB).")
    data = path.read_bytes()
    # Java: new String(bytes, UTF_8) —— 非法序列替换为 U+FFFD
    return parse_modlist_text(data.decode("utf-8", errors="replace"), mods_folder=mods_folder)


def parse_modlist_text(text, mods_folder="mods"):
    if text is None:
        raise ModListTxtParseException("The modlist.txt contents are missing.")
    if len(text) > MAX_IMPORT_CHARS:
        raise ModListTxtParseException("The modlist.txt is too large (maximum 16 MiB).")

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if normalized.startswith("﻿"):
        normalized = normalized[1:]

    lines = normalized.split("\n")   # Java split("\n", -1)：保留末尾空行
    first = _first_content_line(lines, 0)
    if first < 0:
        raise ModListTxtParseException("The modlist.txt is empty.")

    expected_count = None
    if java_trim(lines[first]).startswith(COUNT_PREFIX):
        expected_count = _parse_count(java_trim(lines[first]))
        if expected_count > MAX_TOP_LEVEL_MODS:
            raise _too_many_top_level_mods()
        first = _first_content_line(lines, first + 1)
        if first < 0:
            if expected_count == 0:
                return []
            raise ModListTxtParseException("The modlist.txt does not contain any mod rows.")

    if _looks_like_table_header(lines[first]):
        result = _parse_table(lines, first, mods_folder)
    elif expected_count is not None:
        result = _parse_detailed_legacy(lines, first, mods_folder)
    else:
        result = _parse_simple_legacy(lines, first, mods_folder)

    if expected_count is not None and expected_count != len(result):
        raise ModListTxtParseException(
            "The declared mod count is %d, but %d mod rows were parsed."
            % (expected_count, len(result)))
    return result


def _parse_count(line):
    value = java_trim(line[len(COUNT_PREFIX):])
    try:
        count = java_parse_int(value)
        if count < 0:
            raise ValueError("negative")
        return count
    except ValueError as exc:
        raise ModListTxtParseException("Invalid mod count: %s" % value) from exc


def _parse_table(lines, header_index, mods_folder):
    header_cells = _split_table_line(lines[header_index])
    columns = {}
    for i, cell in enumerate(header_cells):
        columns[_normalize_header(cell)] = i

    jar_index = _first_column(columns, "jar name", "jarname")
    if jar_index is None:
        raise ModListTxtParseException("The table has no jar name column.")

    result = {}
    top_level_rows = 0
    for i in range(header_index + 1, len(lines)):
        line = lines[i]
        if java_trim(line) == "" or _is_separator(line):
            continue
        if "|" not in line:
            raise ModListTxtParseException("Invalid table row at line %d." % (i + 1))

        cells = _split_table_line(line)
        if jar_index >= len(cells):
            raise ModListTxtParseException("Missing jar name at line %d." % (i + 1))

        raw_jar_cell = cells[jar_index]
        if raw_jar_cell and java_is_whitespace(raw_jar_cell[0]):
            # 写出端给 Jar-in-Jar 行加了缩进和前缀路径，它们不是顶层 mod
            continue

        jar_name = java_trim(raw_jar_cell)
        if jar_name == "":
            raise ModListTxtParseException("Empty jar name at line %d." % (i + 1))
        _validate_jar_name(jar_name, i + 1, mods_folder)
        top_level_rows = _count_top_level_row(top_level_rows)

        notes = _cell(cells, columns, "notes")
        mcreator_cell = _cell(cells, columns, "ismcreator")
        connector_cell = _cell(cells, columns, "isloadedbyconnector")
        mod_id = _first_cell(cells, columns, "mod id", "mod id (ismcreator)")
        is_mcreator = (_contains_ignore_case(notes, "mcreator")
                       or _contains_ignore_case(mcreator_cell, "mcreator")
                       or _contains_ignore_case(mod_id, "mcreator mod"))
        connector = (_contains_ignore_case(notes, "connector")
                     or _contains_ignore_case(connector_cell, "connector"))
        mod_id = _remove_marker(mod_id, "(MCreator mod)")

        name = _cell(cells, columns, "mod name")
        version = _cell(cells, columns, "mod version")
        mixins_cell = _cell(cells, columns, "mixin configs")
        modrinth_hash = _empty_to_null(_cell(cells, columns, "modrinth hash"))
        curse_forge_hash = _parse_long_or_null(_cell(cells, columns, "curseforge hash"), i + 1)

        mixins = []
        if mixins_cell != "":
            for mixin in _MIXIN_SPLIT_RE.split(mixins_cell):
                trimmed = java_trim(mixin)
                if trimmed != "" and trimmed not in mixins:
                    mixins.append(trimmed)

        mod = Mod(
            jar_name=jar_name,
            mod_id=_empty_to_null(mod_id),
            name=_empty_to_null(name),
            version=_empty_to_null(version),
            is_mcreator=True if is_mcreator else None,
            is_loaded_by_connector=True if connector else None,
            mixin_configs=mixins,
            curse_forge_hash=curse_forge_hash,
            modrinth_hash=modrinth_hash,
        )
        result.setdefault(mod.jar_name, mod)   # 先出现者胜，等价 LinkedHashSet
    return list(result.values())


def _parse_detailed_legacy(lines, first, mods_folder):
    result = {}
    top_level_rows = 0
    for i in range(first, len(lines)):
        raw = lines[i]
        trimmed = java_trim(raw)
        if trimmed == "" or len(raw) != len(trimmed):
            # 旧格式用缩进表示 mixins / 标题 / jar-in-jar
            continue
        if trimmed.lower() in ("mixins:", "jarjar:"):
            continue
        top_level_rows = _count_top_level_row(top_level_rows)
        mod = _parse_legacy_mod_line(trimmed, i + 1, mods_folder)
        result.setdefault(mod.jar_name, mod)
    return list(result.values())


def _parse_simple_legacy(lines, first, mods_folder):
    result = {}
    top_level_rows = 0
    for i in range(first, len(lines)):
        line = java_trim(lines[i])
        if line == "":
            continue
        top_level_rows = _count_top_level_row(top_level_rows)
        mod = _parse_legacy_mod_line(line, i + 1, mods_folder)
        if not _looks_like_top_level_entry(mod.jar_name):
            raise ModListTxtParseException("Unrecognized legacy modlist row at line %d." % (i + 1))
        result.setdefault(mod.jar_name, mod)
    if not result:
        raise ModListTxtParseException("The modlist.txt does not contain any mod rows.")
    return list(result.values())


def _count_top_level_row(current):
    if current >= MAX_TOP_LEVEL_MODS:
        raise _too_many_top_level_mods()
    return current + 1


def _too_many_top_level_mods():
    return ModListTxtParseException(
        "The modlist.txt contains too many top-level mods (maximum %d)." % MAX_TOP_LEVEL_MODS)


def _parse_legacy_mod_line(line, line_number, mods_folder):
    delimiter = line.find(" : ")
    jar_part = java_trim(line[:delimiter]) if delimiter >= 0 else java_trim(line)
    mod_id = java_trim(line[delimiter + 3:]) if delimiter >= 0 else None
    is_mcreator = _contains_ignore_case(jar_part, "(mcreator mod)")
    jar_part = _remove_marker(jar_part, "(MCreator mod)")
    if jar_part == "":
        raise ModListTxtParseException("Empty jar name at line %d." % line_number)
    _validate_jar_name(jar_part, line_number, mods_folder)
    return Mod(jar_name=jar_part, mod_id=_empty_to_null(mod_id),
               is_mcreator=True if is_mcreator else None)


def _looks_like_table_header(line):
    if "|" not in line:
        return False
    cells = _split_table_line(line)
    return len(cells) > 0 and java_trim(cells[0]).lower() == "jar name"


def _split_table_line(line):
    return line.split("|")   # Java split("\\|", -1)：保留全部尾随空串


def _normalize_header(value):
    return _WS_RUN_RE.sub(" ", java_trim(value).lower())


def _first_column(columns, *names):
    for name in names:
        index = columns.get(name)
        if index is not None:
            return index
    return None


def _first_cell(cells, columns, *names):
    for name in names:
        value = _cell(cells, columns, name)
        if value != "":
            return value
    return ""


def _cell(cells, columns, name):
    index = columns.get(name)
    if index is None or index >= len(cells):
        return ""
    return java_trim(cells[index])


def _parse_long_or_null(value, line_number):
    if value is None or java_trim(value) == "":
        return None
    try:
        return java_parse_long(java_trim(value))
    except ValueError as exc:
        raise ModListTxtParseException(
            "Invalid CurseForge hash at line %d." % line_number) from exc


def _first_content_line(lines, start):
    for i in range(start, len(lines)):
        if java_trim(lines[i]) != "":
            return i
    return -1


def _is_separator(line):
    compact = line.replace(" ", "")
    return compact != "" and _SEPARATOR_RE.fullmatch(compact) is not None


def _remove_marker(value, marker):
    if value is None:
        return None
    return java_trim(value.replace(marker, "").replace(marker.lower(), ""))


def _contains_ignore_case(value, expected):
    return value is not None and expected.lower() in value.lower()


def _empty_to_null(value):
    return None if value is None or java_trim(value) == "" else java_trim(value)


def _looks_like_top_level_entry(name):
    lower = name.lower()
    return (lower.endswith(".jar") or lower.endswith(".jar.disabled")
            or lower.endswith("(modloader)") or lower.endswith("(resourcepack)")
            or lower.endswith("(datapack)"))


def _validate_jar_name(jar_name, line_number, mods_folder):
    try:
        resolve_direct_mod_file(jar_name, mods_folder)
    except ModPathError as exc:
        raise ModListTxtParseException(
            "Invalid jar name at line %d: only a file directly inside the configured "
            "mods folder is allowed." % line_number) from exc


# ---------------------------------------------------------------------------
# 写出（Java: Mod.writeModlistTxt）
# ---------------------------------------------------------------------------

def write_modlist(path, mods):
    """原子写出：先写同目录临时文件，再 os.replace。"""
    target = Path(path).absolute()
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".modlist-", suffix=".tmp", dir=str(parent))
    os.close(fd)
    temporary = Path(tmp_name)
    try:
        _write_modlist_direct(temporary, mods)
        os.replace(str(temporary), str(target))
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _write_modlist_direct(path, mods):
    nl = os.linesep   # Java BufferedWriter.newLine() 跟随平台
    lines = ["Mods count: %d" % len(mods), " "]

    header = Mod(jar_name="jar name", mod_id="mod id", name="mod name",
                 version="mod version", mixin_configs=["mixin configs"],
                 path_from_jar_jar="", modrinth_hash="modrinth hash")
    final_mods = [header] + list(mods)
    max_lens = _compute_max_lengths(final_mods, 0)

    for i, mod in enumerate(final_mods):
        lines.append(_format_mod_row(mod, 0, max_lens))
        if i == 0:
            lines.append(_separator(max_lens))

    with open(path, "w", encoding="utf-8", newline="") as writer:
        writer.write(nl.join(lines) + nl)


def _separator(max_lens):
    return "-+-".join("-" * width for width in max_lens)


def _compute_max_lengths(mods, indent_level):
    max_lens = [0] * _COLUMN_COUNT
    for mod in mods:
        jar_name = mod.jar_name if mod.jar_name is not None else ""
        path_from_jar_jar = mod.path_from_jar_jar if mod.path_from_jar_jar is not None else ""
        mod_id = mod.mod_id if mod.mod_id is not None else ""
        name = mod.name if mod.name is not None else ""
        version = mod.version if mod.version is not None else ""
        mixins = ", ".join(mod.mixin_configs or [])
        modrinth_hash = mod.modrinth_hash if mod.modrinth_hash is not None else ""
        curse_forge_hash = str(mod.curse_forge_hash) if mod.curse_forge_hash is not None else ""

        if jar_name == "jar name":
            curse_forge_hash = "curseforge hash"
            notes = "notes"
        else:
            notes_list = []
            if mod.is_mcreator is True:
                notes_list.append("MCreator mod")
            if mod.is_loaded_by_connector is True:
                notes_list.append("via Connector")
            notes = ", ".join(notes_list)

        values = [
            indent_level * 4 + len_utf16(jar_name) + len_utf16(path_from_jar_jar),
            len_utf16(notes),
            len_utf16(mod_id),
            len_utf16(name),
            len_utf16(version),
            len_utf16(mixins),
            len_utf16(modrinth_hash),
            len_utf16(curse_forge_hash),
        ]
        max_lens = [max(a, b) for a, b in zip(max_lens, values)]

        if mod.jar_jar_mods:
            child_lens = _compute_max_lengths(mod.jar_jar_mods, indent_level + 1)
            max_lens = [max(a, b) for a, b in zip(max_lens, child_lens)]
    return max_lens


def _format_mod_row(mod, indent_level, max_lens):
    indent = "    " * indent_level
    jar_name = mod.jar_name if mod.jar_name is not None else ""
    curse_forge_hash = str(mod.curse_forge_hash) if mod.curse_forge_hash is not None else ""
    if jar_name == "jar name":
        curse_forge_hash = "curseforge hash"

    is_header = jar_name == "jar name"
    if is_header:
        notes = "notes"
    else:
        notes_list = []
        if mod.is_mcreator is True:
            notes_list.append("MCreator mod")
        if mod.is_loaded_by_connector is True:
            notes_list.append("via Connector")
        notes = ", ".join(notes_list)

    cells = [
        indent + (mod.path_from_jar_jar or "") + jar_name,
        notes,
        mod.mod_id or "",
        mod.name or "",
        mod.version or "",
        ", ".join(mod.mixin_configs or []),
        mod.modrinth_hash or "",
        curse_forge_hash,
    ]
    return " | ".join(_format_cell(cell, max_lens[i], is_header)
                      for i, cell in enumerate(cells))


def _format_cell(text, width, center):
    if not center:
        return text + " " * max(0, width - len_utf16(text))
    length = len_utf16(text)
    if length >= width:
        return text
    left_padding = (width - length) // 2
    right_padding = width - length - left_padding
    return " " * left_padding + text + " " * right_padding
