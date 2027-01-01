"""从原文提取可着色的数据。位置用 Python 字符下标，不保存日志或用户输入。"""

import math
import re


def latency_kind(ms: float | None) -> str:
    """网络往返时间的显示分级，未知值保持中性。普通操作耗时没有此分级。"""
    if ms is None or not math.isfinite(ms) or ms < 0:
        return "number"
    if ms < 150:
        return "good"
    return "warn" if ms < 500 else "bad"


_STATUS = {
    "good": (r"已复制|(?:全部)?成功|已完成|通过|已连接|已连通|已启用|已开启|已恢复|存在|正常|"
             r"(?-i:\bON\b)|"
             r"(?<!\S)(?<!no )(?:精确匹配|exact match)(?=[ \t]*(?:·|$))|"
             r"(?:无|没有|未发现)(?:失败|错误|异常|缺失|重复|冲突|警告)|"
             r"\bno (?:errors?|warnings?|duplicates?|conflicts?|missing|failures?|failing entries)\b|"
             r"\b(?:ok|succeeded|success(?:ful(?:ly)?)?|passed|copied|completed|exists?|connected|reachable|enabled)\b"),
    "warn": (r"警告|提醒|已?(?:跳过|覆盖|移走)|重复|冲突|已取消|已禁用|未启用|未开启|已关闭|已忽略|未完成|"
             r"(?-i:\bOFF\b)|\bnot[ \t]+enabled\b|"
             r"\b(?:warn(?:ings?)?|skip(?:ped|ping)?|duplicates?|conflicts?|replace|move aside|"
             r"overwrite|overwritten|cancelled|disabled|ignored)\b"),
    "bad": (r"(?:部分|全部|有)?失败|错误|出错|异常|缺失|缺少|不存在|不可读|坏区域|损坏|超时|未连通|未连接|已断开|"
            r"(?:未|没有?)(?:成功|通过)|\b(?:not[ \t]+(?:found|connected|reachable|copied|successful|passed)|"
            r"did not (?:succeed|pass)|unsuccessful|does not exist|(?:some |partially )?failed|partial failure|"
            r"failures?|errors?|missing|unreadable|"
            r"corrupt(?:ed)?|timeout|offline|disconnected|unreachable)\b"),
}
_EXT = (r"jar(?:\.disabled)?|zip|rar|7z|mrpack|toml|json5?|cfg|conf|properties|ini|ya?ml|xml|"
        r"mca|mcr|dat(?:_old)?|nbt|txt|md|csv|log(?:\.gz)?|html?|png|jpe?g|webp|gif|mp4|exe|dll|class|java")
_PATH = (
    r"""(?:https?|file)://[^\s<>"'，。；、）】」]+"""
    r"""|(?:[a-z]:[\\/]|\\\\)(?:[^\s<>:"'|，。；、（）【】「」,;·]|[ ](?=\S)(?!\(\d|·|->))*"""
    r"""|(?<![\w.+-])(?:\.{1,2}|[^\W\d][\w.+-]*)?[\\/][^\s<>:"'|，。；、（）【】「」,;·]+"""
    rf"|(?<![\w.+-])[\w.+-]+\.(?:{_EXT})(?![a-z0-9_])"
)
_UNIT = (r"[%％万亿]|毫秒|分钟|小时|秒|天|字节|"
         r"(?:[kmgt]?i?b(?:/s)?|bytes?|ms|s|min|m|k|h|d|px|fps|hz|ticks?)(?![a-z_])")
# 先消费完整文件名和标识符，避免把路径中的版本号、错误字样拆成独立结论。
_TOKEN = re.compile(
    rf"(?P<path>{_PATH})"
    # 跳过原因和定位按钮是说明文字，保留真正的「跳过」和出错计数供后续分级。
    r"|(?P<prose>目标已存在[，,][ \t]*按设置(?=跳过)|(?<=skipping )per settings(?=:)|定位错误|\blocate errors\b)"
    r"|(?P<clock>\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?|\d{4}-\d{2}-\d{2})"
    r"|(?P<meta>(?:作者|许可证|发布版本|(?-i:\bBy|\bLicense))[ \t]+(?P<name>[\w.+-]+(?: [\w.+-]+)*))"
    r"|(?P<id>(?!(?:status|state|type|mode|name|author|license):)[a-z_][a-z0-9_.-]*:[a-z_][a-z0-9_./-]*|"
    r"(?:forge|neoforge|fabric|quilt|mc)[-+]?\d+(?:\.\d+)+(?:[-+][a-z0-9_.+-]+)?|"
    r"v?\d+(?:\.\d+){2,}(?:[-+][a-z0-9_.+-]+)?|v\d+\.\d+|"
    r"(?a:\b(?:minecraft|forge|neoforge|fabric|quilt|modrinth|curseforge|true|false|null|none)\b))"
    rf"|(?P<number>∞|[-+]?(?:\d{{1,3}}(?:,\d{{3}})+|\d+)(?:\.\d+)?(?:[ \t]*(?:{_UNIT}))?)"
    + "".join(f"|(?P<{kind}>{pattern})" for kind, pattern in _STATUS.items())
    + r"|(?P<key>(?:mod id|[a-z_][a-z0-9_.-]*|[\u3400-\u9fff]{1,12})(?=[ \t]*(?:[:：=]|[<>]=?)))"
      r"|(?P<word>[a-z_][a-z0-9_.-]*|\{[a-z_][a-z0-9_]*\})",
    re.I,
)
_ASSIGN = re.compile(r"[ \t]*(?:[:：=]|[<>]=?)[ \t]*")
_HAN_VALUE = re.compile(r"[\u3400-\u9fff]+")
_KEY_STATUS = re.compile(r"(?P<bad>失败|不存在|错误)|(?P<warn>冲突|警告)")
_LATENCY = re.compile(r"(?:延迟|响应时间|latency|ping|modrinth|curseforge)[ \t]*[:：=]?[ \t]*$", re.I)
_COUNT_GAP = re.compile(r"[ \t:=：]*(?:(?:个[ \t]*条目|[个项条处份]|in)[ \t]*)?", re.I)
_COUNT = re.compile(r"[\d,]+")


def spans(text: str) -> tuple[tuple[int, int, str], ...]:
    """按原文顺序返回不重叠的 (start, end, kind)，普通说明文字不标记。"""
    result = []
    value_start = -1
    pending = None
    pos = 0
    while match := _TOKEN.search(text, pos):
        start, pos = match.span()
        kind = match.lastgroup
        token = match[0]
        end = pos
        if kind == "prose":
            pending = None
            continue
        if kind == "path":
            end -= len(token) - len(token.rstrip(".,;)]}。"))
        elif kind == "meta":
            start, end = match.span("name")
            kind = "id"
        elif kind == "key":
            if status := _KEY_STATUS.search(token):
                kind = status.lastgroup
            value_start = _ASSIGN.match(text, end).end()
            # 中文参数可以没有空格。状态词留给下一轮单独分级。
            value = _HAN_VALUE.match(text, value_start)
            if value and not _TOKEN.match(text, value_start):
                result.append((start, end, kind))
                start, end = value.span()
                pos, kind = end, "id"
        elif kind == "word":
            if start != value_start and "_" not in token and not token.startswith("{"):
                continue
            kind = "id"
        elif kind == "clock":
            kind = "number"
        elif kind == "number":
            if token.lower().endswith(("ms", "毫秒")) and _LATENCY.search(text[max(0, start - 32):start]):
                kind = latency_kind(float(token[:-2].replace(",", "")))
        # 数量与状态一一配对，避免「0 warnings 3 errors」中间两项串色。
        # 只用原始状态词和整数计数，排除延迟、版本、大小、命中条数等中性数据。
        candidate = kind if match.lastgroup in _STATUS or (kind == "number" and _COUNT.fullmatch(token)) else None
        if (pending and candidate and (candidate == "number") != (pending == "number")
                and _COUNT_GAP.fullmatch(text, result[-1][1], start)):
            a, b, prev = result[-1]
            count, status = (token, prev) if kind == "number" else (text[a:b], kind)
            kind = status if count.strip("0,") else "good"
            result[-1] = (a, b, kind)
            candidate = None
        pending = candidate
        result.append((start, end, kind))
    return tuple(result)
