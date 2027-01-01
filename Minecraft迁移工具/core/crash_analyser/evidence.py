"""供诊断详情使用的只读、限量日志快照。只消费分析器已经选好的样本。"""

import re


_MAX_ROWS = 320
_MAX_LINE = 1200
_MAX_BYTES = 96 * 1024
_TOTAL_ROWS = 4096
_TOTAL_BYTES = 768 * 1024

# 启动器会把凭据写成启动参数、键值对、JSON 或带逗号的参数列表。
# 一旦看到敏感参数就隐藏该行的剩余部分，避免截断长值时又露出它的后半段。
_PRIVATE = re.compile(
    r"""(?ix)
    (?<!\w)(?:--?|(?!session\s+lock\b|token\s+(?:unexpected|at\s+line)\b))
    (?:access[_-]?token|refresh[_-]?token|id[_-]?token|auth[_-]?token|token|
       api[_-]?key|authorization|password|passwd|client[_-]?secret|session(?:id)?|
       userproperties|proxyPass|xuid|uuid|username)
    ["']?\s*(?:[=,:]|\s) | \bBearer\s+
    """
)


def _preview(text, column, width):
    """按命中列保留超长行的中段，遮蔽发生在裁剪前。"""
    secret = _PRIVATE.search(text)
    if secret:
        text = text[:secret.start()] + "[…]"
    clipped = len(text) > width
    pos, end = 0, len(text)
    if clipped:
        pos = max(0, min(column - width // 4, len(text) - width))
        end = pos + width
        text = ("…" if pos else "") + text[pos:end] + ("…" if end < len(text) else "")
    # 位置按原始码点计算。被遮蔽或截掉的内容不再提供列定位。
    return text.replace("\x00", "�"), clipped, bool(secret), pos, min(end, secret.start()) if secret else end


def _candidates(size, anchors, limit):
    """先保留每条结论的定位点，再交替取调用栈与前文，余量留给首尾。"""
    if not size or not limit:
        return
    seen = set()
    # 前 20 行距离内专注异常，随后从首尾各自的第 0 行开始取，避免跳过文件头。
    for distance in range(limit + 20):
        candidates = [i for center in anchors for i in (center + distance, center - distance)]
        edge = distance - 20 if anchors else distance
        if edge >= 0:
            candidates.extend((size - 1 - edge, edge))
        for i in candidates:
            if 0 <= i < size and i not in seen:
                yield i
                seen.add(i)
                if len(seen) >= min(size, limit):
                    return


def _excerpt(log, anchors, row_limit, byte_limit):
    reader = log.reader
    rows = []
    clipped = redacted = False
    remaining = byte_limit
    for index in _candidates(reader.line_count, anchors, row_limit):
        if remaining < 32:
            break
        # 多个命中分散在超长行时，给后续定位点预留空间。
        reserve = max(1, len(anchors) - len(rows))
        width = min(_MAX_LINE, max(1, (remaining // reserve - 22) // 4))
        hits = anchors.get(index, ())
        column = hits[0][0] if hits else 0
        text, cut, masked, start, end = _preview(reader.line_at(index), column, width)
        for col, ref in hits:
            if start <= col < end:
                # 起始列相对当前展示的片段，计入左侧省略号。
                ref["column"] = col - start + int(start > 0)
        remaining -= len(text.encode("utf-8")) + 16
        clipped |= cut
        redacted |= masked
        rows.append([reader.first_line + index, text])
    rows.sort()
    return {
        "rows": rows,
        "partial": clipped or len(rows) < reader.line_count or reader.truncated
                   or reader.session_trimmed or reader.first_line != 1,
        "sample_numbers": reader.truncated,
        "redacted": redacted,
        "type": log.type.name,
    }


def collect_evidence(logs, findings):
    """每份日志只传一次，结论只引用来源序号、行号与实际使用的匹配表达式。"""
    indices = {log.path: i for i, log in enumerate(logs)}
    anchors = [{} for _ in logs]
    references = []
    for finding in findings:
        refs = []
        for log, location in zip(finding.logs, finding.locations):
            source = indices[log.path]
            ref = {"source": source, "line": None, "pattern": location.pattern}
            if location.index is not None and 0 <= location.index < log.reader.line_count:
                anchors[source].setdefault(location.index, []).append((location.column, ref))
                ref["line"] = log.reader.first_line + location.index
            refs.append(ref)
        references.append(refs)
    # 极端多选也不超出总预算。把无法保留的定位标为不可用，不赋予虚假的行号。
    count = max(1, len(logs))
    excerpts = []
    for i, (log, centers) in enumerate(zip(logs, anchors)):
        rows = min(_MAX_ROWS, _TOTAL_ROWS // count + (i < _TOTAL_ROWS % count))
        excerpts.append(_excerpt(log, centers, rows, min(_MAX_BYTES, _TOTAL_BYTES // count)))
    available = [{n for n, _ in sample["rows"]} for sample in excerpts]
    for refs in references:
        for ref in refs:
            if ref["line"] is not None and ref["line"] not in available[ref["source"]]:
                ref["omitted"] = True
    return excerpts, references
