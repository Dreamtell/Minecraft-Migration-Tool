# utils/secrets.py
"""API Key 的存取与脱敏 —— "防 Key 暴露"这件事的全部脏活。

先说清楚能做到什么、做不到什么：**key 只要随程序发出去，就一定能被扒出来**
（Python 打包后 `.pyc` 能反编译、进程内存能 dump、抓包能看见请求头）。所以本模块
**不做**异或 / base64 之类的"加密" —— 那只会给已经从这台机器上拿到文件的人增加
五分钟工作量，却让人误以为安全（反而更糟）。

真正管用的是两条，本模块只负责把这两条落实到位：

  1. **仓库里永远没有 key**：key 有个优先级链（见 `get_key()`）——
     用户自己填的（存在用户主目录的独立文件里）> 环境变量 > **构建时注入的内置 key**。
     发布版可以带中转默认值，真正的上游 Key 只在 Worker 中。没有中转或 Key 时只查 Modrinth。
     内置直连 Key **只给维护者给自己机器打私有构建用** —— key 是发给"某个人"的，内置进
     分发给所有人的 exe 等于把同一把凭证交给每个下载者：配额被匿名用户分摊、出问题
     无法归因，最后多半被限流甚至吊销。（`打包_命令行.bat` 只在你显式设了
     `MCTOOL_CF_KEY` 时才注入；不设就完全没有内置 key，带 key 的构建不要分发。）
     临时构建模块被 .gitignore 排除，常规打包结束后清理。
  2. **不主动泄露**：不写日志、不进报错、不进崩溃记录、不进临时文件、不进子进程参数。

关于"桌面程序里 key 终究藏不住"这件事：这是**明知故为** —— 反编译 `.pyc`、dump 内存、
抓包都能拿到它。整个生态（Prism Launcher、PCL、HMCL 这些）都是这么跑的，审核真正评估的是
"这个应用的流量和行为可不可控、有没有损害作者"，而不是"你能不能藏住 key"。所以这里的取舍是：
**让它不值得被滥用**（只在用户点搜索时请求、不落盘缓存、不用 CDN 直链绕开作者收益），
同时给用户留一条"用我自己的 key"的路 —— 万一配额出问题，用户还能自救。

第 2 条靠下面的 `redact()` / `scrub_obj()` 加上几个钩子实现，每个钩子都对应一个
真实的泄露途径：

  · `ui/mw_log.py` 的 `log()`        主界面日志 / 会话日志 ~/migration_logs/*.txt
  · `helpers.trace_line` / `trace_exc`  点击轨迹 ~/.minecraft_migrate_clicks.log
  · Qt 子进程                        请求 JSON 是**落在临时目录里的明文**，所以那里必须
                                     没有 key；子进程要用 key 就自己 import 本模块读文件
                                     —— 那两个进程本来就在同一台机器、同一个用户下，
                                     不需要也不应该"传递"它
  · 请求本身                        key 走 `x-api-key` 请求头，**不放 URL**：URL 会进代理
                                     日志、浏览器历史、异常信息，请求头不会
  · 配置文件                        和 ~/.minecraft_migrate_config.json **分开存**：那份配置
                                     用户会贴进 issue 里求助（里面已经有模组清单和路径），
                                     不能再多一个 key
"""
import base64
import hashlib
import json
import os
import re
import threading
from pathlib import Path
from urllib.parse import urlsplit

from utils.file_io import atomic_json

# 密钥文件：默认在用户主目录。`MCTOOL_SECRET_FILE` 供验证脚本指到临时目录
# （和 utils/config.py 的 MCTOOL_CONFIG 一个套路），免得动到用户真实的 key。
SECRET_FILE = Path(os.environ.get("MCTOOL_SECRET_FILE")
                   or (Path.home() / ".minecraft_migrate_secret.json"))

# 开发 / 自动化用：环境变量（子进程会自动继承，跑验证脚本时不用碰真实文件）。
ENV_KEY = "MCTOOL_CURSEFORGE_KEY"
# 打包脚本用的环境变量名（只在构建那一刻读，见 打包_命令行.bat）
ENV_BUILD_KEY = "MCTOOL_CF_KEY"
FIELD = "curseforge_api_key"

# Cloudflare 中转（可选）：真实 CurseForge Key 只存在 Worker 的 Secret 里，
# 程序只拿着中转地址 + APP_TOKEN 去问中转，本地可以完全不存 CF Key。
# 配置优先级：环境变量 > 本地密钥文件里同名字段 > 打包时注入的内置默认值
# （env 排前面是为了自动化/测试能临时覆盖；内置默认值让发布版开箱即用）。
ENV_PROXY_URL = "MCTOOL_CF_PROXY_URL"
ENV_PROXY_TOKEN = "MCTOOL_CF_PROXY_TOKEN"
FIELD_PROXY_URL = "curseforge_proxy_url"
FIELD_PROXY_TOKEN = "curseforge_proxy_token"

# 构建时注入的"内置 Key"：
#   · 源码仓库里**永远没有真值** —— 那是个占位文件，由打包脚本在构建那一刻从本机
#     环境变量生成，且已被 .gitignore 挡住（审核人要点的 Git URL 上干干净净）；
#   · 公开构建只能带中转默认值，不应带个人 API Key。
#   · 正常 clone 下来开发时这个文件不存在，自动当"没有内置 Key"。
#   · **进程内只读一次**（import 那一刻就定了）：换了内置 Key 必须重启程序才生效 ——
#     实际路径是"重新打包 + 用户重开"，正常用不到这条。
# 为什么要有它：Key 在桌面程序里藏不住（.pyc 可反编译、内存可 dump），所以"让
# 它不可提取"是做不到的；能做的是"让它不值得被滥用"—— 详见本模块顶部说明。
#
# 存的是 BLOB（`_包()` 编出来的），不是明文：这样 `strings exe | findstr 你的key`
# 搜不到东西。**再强调一次这不是加密** —— 仓库是开源的，_解() 就在下面，
# 谁愿意读一眼代码就能还原。它挡的是"搜一下就完事"的那一档。
try:
    from utils import _build_seed as _seed                 # noqa: F401
except Exception:
    _seed = None
_BUILTIN_BLOB = getattr(_seed, "BLOB", "") if _seed else ""
_BUILTIN_PROXY_URL_BLOB = getattr(_seed, "PROXY_URL_BLOB", "") if _seed else ""
_BUILTIN_PROXY_TOKEN_BLOB = getattr(_seed, "PROXY_TOKEN_BLOB", "") if _seed else ""

# 内置 key 的混淆用的固定盐（改它会让旧构建解不出来，别乱动）
_SEED_MASK = "MinecraftMigrateTool/builtin-seed-v1::"

MASK = "***"
# 也覆盖未加载到内存的配置片段、HTTP 头和查询串，保留字段名方便定位。
_SENSITIVE = (r"x-api-key|x-mct-app-token|(?:curseforge[-_])?api[-_]?key|"
              r"(?:mctool[-_])?(?:cf|curseforge)[-_]?key|(?:mctool[-_]cf[-_]|curseforge[-_])?"
              r"(?:proxy[-_])?(?:app[-_])?token|authorization")
_RE_FIELD = re.compile(_SENSITIVE, re.I)
# 头名以 ASCII 标识符为界，值取可打印 ASCII 到分隔符为止。
# 中文日志常在头名前紧接说明文字，或在令牌后直接加中文标点。
_RE_HEADER = re.compile(
    rf"""(?i)(?<![a-z0-9_-])((?:{_SENSITIVE})["']?\s*[:=]\s*["']?(?:(?:bearer|basic)\s+)?)"""
    r"""(?:(?![,;'"&}])[!-~])+""")
_写锁 = threading.RLock()


# 读了就缓存：log() 每行都要过 redact()，不能每次都去读盘。
# set_key / clear_key 会清掉它；子进程一直开着时换了 key 要重开窗口才生效 ——
# 这点写在文档里就够了，不值得为它加文件监视。
_缓存 = {"值": None, "来源": ""}


def clean(raw):
    """洗一遍用户粘进来的 key：去空白、去首尾引号、去 BOM。

    从网页/剪贴板复制常见这几种脏东西，留着会让请求 401，而用户完全看不出原因。
    """
    s = str(raw or "")
    for ch in ("\ufeff", "\u200b", "\u00a0"):     # BOM / 零宽空格 / 不间断空格
        s = s.replace(ch, "")
    # 顺序很重要：**先**去掉前后空白，再去引号 —— 反过来 `  "key"  ` 这种
    # （从网页上复制最常见的形态）首尾字符是空格和换行，引号根本去不掉。
    s = s.strip()
    while len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        s = s[1:-1].strip()
    return s


def _解(blob):
    """把 `打包用_编码()` 编出来的 BLOB 还原成 key。

    ⚠ **这不是解密**：盐是常量、算法就这几行、仓库还是开源的。它只保证一件事 ——
    直接在 exe / .pyc 里搜那串 key 搜不到。别把任何"安全性"寄托在它上面，
    真正管用的是模块顶部那两条（仓库里没有 / 不主动泄露）。
    """
    try:
        raw = base64.b64decode(str(blob or "").strip())
        if not raw:
            return ""
        掩码 = hashlib.sha256(_SEED_MASK.encode("utf-8")).digest()
        return clean(bytes(b ^ 掩码[i % len(掩码)] for i, b in enumerate(raw))
                     .decode("utf-8"))
    except Exception:
        return ""


def 打包用_编码(key):
    """`_解()` 的逆运算 —— 构建时用，见仓库根的 `生成内置Key.py` 和 `打包_命令行.bat`。

    放在这里而不是构建脚本里，是为了让"编码/解码"永远只有一份实现：两边各写一份
    迟早会对不上（改了盐、改了算法，构建出来的包就再也解不出 key，而且很难查）。
    """
    原文 = clean(key).encode("utf-8")
    掩码 = hashlib.sha256(_SEED_MASK.encode("utf-8")).digest()
    return base64.b64encode(
        bytes(b ^ 掩码[i % len(掩码)] for i, b in enumerate(原文))).decode("ascii")


# 内置 key：从构建时生成的那份 BLOB 还原出来（文件不在就是空）
BUILTIN_KEY = _解(_BUILTIN_BLOB)
# 内置中转默认值（发布版开箱即用）：同样来自构建时的 _build_seed.py；
# 它不是 CurseForge Key —— 真实 Key 只在 Worker 的 Secret 里，这里只是
# Worker 地址 + APP_TOKEN。程序开源、exe 可反编译，它挡不住有心人，只挡顺手滥用。
BUILTIN_PROXY_URL = _解(_BUILTIN_PROXY_URL_BLOB)
BUILTIN_PROXY_TOKEN = _解(_BUILTIN_PROXY_TOKEN_BLOB)


def _读全部字段(*, strict=False):
    """查询时允许无配置，修改时拒绝覆盖不可读、损坏或非对象的文件。"""
    try:
        data = json.loads(SECRET_FILE.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object")
        return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError):
        if strict:
            raise
        return {}


def _代理配置():
    """只取同一来源的完整一对。文件中的两个字段来自同一次读取。"""
    url, token = (clean(os.environ.get(name)) for name in (ENV_PROXY_URL, ENV_PROXY_TOKEN))
    url = url.rstrip("/")
    if url and token:
        return url, token, "环境变量"
    fields = _读全部字段()
    url = clean(fields[FIELD_PROXY_URL]).rstrip("/") if isinstance(fields.get(FIELD_PROXY_URL), str) else ""
    token = clean(fields[FIELD_PROXY_TOKEN]) if isinstance(fields.get(FIELD_PROXY_TOKEN), str) else ""
    _缓存["文件令牌"] = token
    if url and token:
        return url, token, "用户设置"
    url = clean(BUILTIN_PROXY_URL).rstrip("/")
    token = clean(BUILTIN_PROXY_TOKEN)
    return (url, token, "内置") if url and token else ("", "", "")


def get_proxy_config():
    """返回成对的中转地址和 APP_TOKEN。"""
    return _代理配置()[:2]


def get_proxy_url():
    return get_proxy_config()[0]


def get_proxy_token():
    return get_proxy_config()[1]


def proxy_source():
    return _代理配置()[2]


def has_proxy():
    return bool(proxy_source())


def active_proxy():
    """给请求、设置状态和延迟探测使用。用户 Key 优先于构建时的默认中转。"""
    url, token, source = _代理配置()
    if source == "内置" and has_user_key():
        return "", "", ""
    return url, token, source


def proxy_url_parts(url):
    """只接受有主机名的 HTTPS 基址，禁止嵌入凭据、查询串和片段。"""
    try:
        if not url or re.search(r"[\s\x00-\x1f\x7f\\?#]", url):
            return None
        parts = urlsplit(url)
        if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                or "%" in parts.netloc or parts.netloc.endswith(":") or parts.port == 0):
            return None
        # IPv6 的方括号与端口由 urlsplit 验证，其他主机按 DNS 标签验证。
        if ":" in parts.hostname:
            if not re.fullmatch(r"\[[0-9a-fA-F:.]+\](?::[0-9]+)?", parts.netloc):
                return None
        else:
            host = parts.hostname.encode("idna").decode("ascii").removesuffix(".")
            if not host or len(host) > 253 or any(
                    not re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", name)
                    for name in host.split(".")):
                return None
        return parts
    except (TypeError, ValueError):
        return None


def get_key(默认=""):
    """取当前可用的 key，优先级：

        用户自己填的（密钥文件） > 环境变量 > 构建时注入的内置 Key > 空

    用户自己填的排最前：那是他在这台机器上的**显式选择**，不能被别的渠道悄悄盖掉
    —— 否则"我明明在设置里填了 key，却总说无效"这种问题根本没法排查。
    环境变量排在内置之前，是为了开发/自动化时能拿自己的 key 跑发布版构建，
    不用为了试一下重新打包。
    """
    if _缓存["值"] is not None:
        return _缓存["值"] or 默认
    fields = _读全部字段()
    _缓存["文件令牌"] = clean(fields.get(FIELD_PROXY_TOKEN))
    值, 来源 = clean(fields.get(FIELD)), "用户设置"
    if not 值:
        值, 来源 = clean(os.environ.get(ENV_KEY) or ""), "环境变量"
    if not 值:
        值, 来源 = clean(BUILTIN_KEY), "内置"
    if not 值:
        来源 = ""
    _缓存.update({"值": 值, "来源": 来源})
    return 值 or 默认


def key_source():
    """这个 key 是从哪儿来的：用户设置 / 环境变量 / 内置 / 空字符串。

    设置页那行状态会显示它 —— 用户得能一眼看出"现在用的是我填的，还是程序内置的"。
    """
    get_key()                     # 触发一次解析（结果就在缓存里）
    return _缓存.get("来源") or ""


def has_key():
    """有没有配 key（没配时联网搜索照旧走 Modrinth，功能不受影响）。"""
    return bool(get_key())


def has_user_key():
    """用户自己配的 key（密钥文件或环境变量），不含构建时内置的那把。"""
    return key_source() in ("用户设置", "环境变量")


def _更新字段(更新):
    """在锁内读改写。一次替换整个文件，保留其他凭据和不认识的字段。"""
    with _写锁:
        try:
            数据 = _读全部字段(strict=True)
            新数据 = dict(数据)
            for 字段, 值 in 更新.items():
                if 值:
                    新数据[字段] = 值
                else:
                    新数据.pop(字段, None)
            if 新数据 and 新数据 != 数据:
                atomic_json(SECRET_FILE, 新数据)
            elif 数据 and not 新数据:
                SECRET_FILE.unlink()
            _缓存["值"] = None
            return True
        except (OSError, ValueError, TypeError, RecursionError):
            return False


def set_key(raw):
    """空值仅清除用户 Key。"""
    return _更新字段({FIELD: clean(raw)})


def clear_key():
    """只移除独立文件中保存的 API Key，保留中转和其他配置。"""
    return set_key("")


def proxy_error(url, token):
    """返回不含输入内容的错误说明。设置页、构建和发请求使用同一校验。"""
    from utils.i18n import tr
    if not url or not token:
        return tr("请同时填写中转地址和 APP_TOKEN。")
    if not proxy_url_parts(url):
        return tr("中转地址必须是有效的 https:// 地址，不能包含凭据、查询串或片段。")
    if not token.isascii() or not token.isprintable():
        return tr("中转令牌格式无效，请检查 APP_TOKEN。")
    return ""


def set_proxy(url, token):
    """只写入用户明确提供的完整配置，不从现有来源补全或回填令牌。"""
    url, token = clean(url).rstrip("/"), clean(token)
    if proxy_error(url, token):
        return False
    return _更新字段({FIELD_PROXY_URL: url, FIELD_PROXY_TOKEN: token})


def clear_proxy():
    """仅清除用户文件中的中转。环境变量和内置默认值不受影响。"""
    return _更新字段({FIELD_PROXY_URL: "", FIELD_PROXY_TOKEN: ""})


def update_proxy_settings(url, token, *, clear=False):
    """两端设置页共用验证和提示。空输入不能意外清除已保存的中转。"""
    from utils.i18n import tr
    if clear:
        ok = clear_proxy()
    else:
        error = proxy_error(clean(url).rstrip("/"), clean(token))
        if error:
            return False, error
        ok = set_proxy(url, token)
    if not ok:
        return False, tr("无法修改密钥文件。请检查 JSON 格式和写入权限，原文件已保留。")
    msg = tr("已清除本机保存的中转。") if clear else tr("已保存自定义中转。")
    if proxy_source() == "环境变量":
        msg += " " + tr("当前仍使用环境变量中的中转。")
    return True, msg


def mask(key=None):
    """给界面/日志看的形态：只留末 4 位（不够长就全遮掉）。"""
    值 = clean(key) if key is not None else get_key()
    if not 值:
        return "未设置"
    if len(值) <= 8:
        return "•" * 8
    return "•" * 8 + 值[-4:]


def fingerprint(key=None):
    """key 的短指纹（sha256 前 8 位）：排查"到底在用哪一个 key"时写进日志用。

    它反推不出 key 本身，所以可以放心落盘 —— 比"末 4 位"更适合排查
    （末 4 位可能撞车，指纹不会）。
    """
    值 = clean(key) if key is not None else get_key()
    if not 值:
        return ""
    return hashlib.sha256(值.encode("utf-8")).hexdigest()[:8]


def redact(text, *额外):
    """把文本里出现的 key 换成 ***。所有要上屏 / 落盘的文本都该过它。"""
    try:
        s = text if isinstance(text, str) else str(text)
    except Exception:
        return "<无法显示的文本>"
    if not s:
        return s
    # get_key 在首次加载时同时缓存文件令牌，写日志时不重复访问磁盘。
    候选 = [get_key(), _缓存.get("文件令牌"), BUILTIN_KEY, BUILTIN_PROXY_TOKEN,
          os.environ.get(ENV_KEY), os.environ.get(ENV_PROXY_TOKEN), *额外]
    for k in sorted({clean(x) for x in 候选 if x}, key=len, reverse=True):
        if len(k) >= 6 and k in s:
            s = s.replace(k, MASK)
    lower = s.lower()
    if "key" in lower or "token" in lower or "authorization" in lower:
        s = _RE_HEADER.sub(r"\g<1>" + MASK, s)
    return s


def redact_exc(exc, *额外):
    """异常 → 脱敏后的单行说明（异常里最可能夹着 URL / 请求头）。

    ``额外`` 用来把调用点手里的凭据也纳入打码（比如还没落进缓存的中转 TOKEN）。
    """
    try:
        return redact("%s: %s" % (type(exc).__name__, exc), *额外)
    except Exception:
        from utils import i18n
        return i18n.trp("请求失败（细节已省略）")


def scrub_obj(值):
    """递归脱敏一个 JSON 可序列化的对象（Qt 子进程的请求/命令就是这个形状）。

    防的是"以后有人顺手把 key 塞进载荷里"：请求文件是落在临时目录的明文，
    一旦写进去就等于落盘了。这里兜住它。
    """
    if isinstance(值, str):
        return redact(值)
    if isinstance(值, dict):
        return {(redact(k) if isinstance(k, str) else k):
                (MASK if isinstance(k, str) and _RE_FIELD.fullmatch(k) else scrub_obj(v))
                for k, v in 值.items()}
    if isinstance(值, (list, tuple)):
        return [scrub_obj(v) for v in 值]
    return 值


def connection_status() -> tuple[str, str]:
    """分开返回普通说明与高亮的脱敏信息，配置状态不代表联网测试结果。"""
    from utils import i18n
    _, token, source = active_proxy()
    if source:
        return "", i18n.trf("Cloudflare 中转 · {source}（指纹 {fp}）", source=i18n.tr(source),
                            fp=fingerprint(token))
    if not has_key():
        return i18n.tr("未设置 —— 联网搜索仍然走 Modrinth，功能不受影响"), ""
    source = key_source()
    value = i18n.trf("{masked}（指纹 {fp}）", masked=mask(), fp=fingerprint())
    if source == "用户设置":
        return i18n.tr("你自己填的："), value
    prefix = {"环境变量": "来自环境变量",
              "内置": "程序内置的（想用自己的配额就在上面填一个）"}.get(source, "已保存")
    return "", i18n.trf("{prefix}：{value}", prefix=i18n.tr(prefix), value=value)


def status_text():
    return "".join(connection_status())


def where_text():
    """密钥文件的路径，给设置页显示用（用户能自己去看/删）。"""
    return str(SECRET_FILE)
