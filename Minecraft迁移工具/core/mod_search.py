# core/mod_search.py
"""联网搜索模组信息（参考 PCL2 的 扫描本地->提取身份->联网匹配 思路）。

两个来源：

  · **Modrinth**（默认）：公开 API，免费、无需密钥，一直在用；
  · **CurseForge**（可选）：个人 API Key 直连，或通过配置好的中转查询。
    凭据的存放、路由选择与脱敏由 utils/secrets.py 负责。
"""
from datetime import datetime, timezone
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
import urllib.parse
from pathlib import Path
from utils.file_io import atomic_json

# 界面语言：下载量单位（万/亿 ↔ k/M）走 trp 模板
from utils import i18n
from utils.i18n import trp

# 请求头里的 User-Agent：**必须带可联系的信息**（CurseForge / Overwolf 的 API 审核明确要求，
# 官方指南也这么建议）。以前这里是 "contact: local" —— 一看就是占位符，审核容易追问。
# 有问题能被找到人才是关键；仓库地址点进去还能看到 README 里对那三条标准的说明。
USER_AGENT = ("MinecraftMigrateTool/1.0 "
              "(+https://github.com/Dreamtell/Minecraft-Migration-Tool)")

MODRINTH_SEARCH = "https://api.modrinth.com/v2/search?query={query}&limit={limit}&index=downloads"
# 取版本列表：**必须带 limit=1**。实测 JEI 这类版本极多的项目，不带参数会一次拉回
# 6.58MB / 53.9 秒；带 limit=1 只要 8KB / 0.82 秒（65 倍），而且返回的就是同一条最新版本
# （该接口默认按 date_published 倒序，versions[0] 就是最新）。
MODRINTH_VERSIONS = "https://api.modrinth.com/v2/project/{project_id}/version?limit=1"

# 网络抖动（连接被重置 / TLS 握手超时 / DNS 抽风）在实测里是偶发的：6 次搜索会挂 1 次
# 报 "_ssl.c:983: The handshake operation timed out"。这种情况重试一次基本就好了，
# 而让用户自己再点一次"搜索"很容易被当成"这功能坏了"。
#
# 只重试**网络层**的错：HTTP 4xx/5xx 是服务端明确表态，重试只会白烧配额
# （CurseForge 还会计入每日额度），所以 HTTPError 一律直接抛，不重试。
_最大尝试 = 2          # 一共试几次（2 = 失败后再试一次）
_重试间隔 = 0.6        # 两次之间停多久（秒）
_可重试异常 = (urllib.error.URLError, TimeoutError, socket.timeout,
               ConnectionError, ssl.SSLError, http.client.HTTPException,
               OSError)


def _像是网络抖动(e):
    """HTTPError 是 URLError 的子类，必须先排掉它。"""
    if isinstance(e, urllib.error.HTTPError):
        return False
    return isinstance(e, _可重试异常)


def _带重试(动作, 说明="请求"):
    """跑一次 动作()；遇到网络抖动就隔 _重试间隔 再跑，最多 _最大尝试 次。

    全部失败时抛最后一次的异常，并在文字后面补一句「已自动重试」，让界面上的
    报错能解释为什么比平时慢了一拍。
    """
    用过重试 = False
    for 次 in range(_最大尝试):
        try:
            return 动作()
        except Exception as e:
            if isinstance(e, urllib.error.HTTPError):
                raise  # 首次超时后仍保留第二次返回的具体 HTTP 状态。
            if not _像是网络抖动(e) or 次 + 1 >= _最大尝试:
                if 用过重试:
                    # 别把 URLError 的包装再套一层（"<urlopen error <urlopen
                    # error timed out>>" 这种东西不该出现在界面上），只取原因。
                    原因 = getattr(e, "reason", None) or e
                    from utils import secrets
                    raise RuntimeError(secrets.redact(
                        trp("{0}（已自动重试 {1} 次仍然失败）",
                            原因, _最大尝试 - 1))) from e
                raise
            用过重试 = True
            time.sleep(_重试间隔)
    raise RuntimeError(trp("{0} 失败", 说明))


def _json_get(url, timeout=15):
    """带 UA 的 GET，返回解析后的 JSON。失败时抛异常。

    顺带把这趟请求/响应的字节数记到 netmeter（主界面左下角显示流量）。
    为了让"下行"是真实字节数，这里**先读全再解析**（API 响应都很小，不用担心内存）。
    """
    from utils import netmeter
    netmeter.add_request()
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    def 发():
        # 上行也放进 发() 里：重试一次就再记一次（否则重试那次的字节白丢，
        # 而 add_recv/add_event 是按次记的，三个数会对不上）。
        netmeter.add_sent(len(url) + sum(len(k) + len(v)
                                          for k, v in req.headers.items()))
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            内容 = resp.read()
        netmeter.add_recv(len(内容))
        netmeter.add_event(len(url), len(内容))
        return 内容

    原始 = _带重试(发, "搜索请求")
    return json.loads(原始.decode("utf-8", errors="replace"))


def _search_url(query, limit, mc_version="", loader=""):
    """拼搜索 URL；给了 MC 版本 / 加载器就加 facets（两组之间是 AND）。

    实测 `sodium` 不加过滤有 354 个候选，限成 1.20.1 + fabric 只剩 38 个 ——
    候选池干净了，前 8 条才可能是"你装得上"的那些。
    """
    url = MODRINTH_SEARCH.format(query=urllib.parse.quote(str(query).strip()),
                                 limit=int(limit))
    facets = []
    if mc_version:
        facets.append(["versions:%s" % mc_version])
    if loader:
        facets.append(["categories:%s" % loader])
    if facets:
        url += "&facets=" + urllib.parse.quote(json.dumps(facets))
    return url


def _versions_url(project_id, mc_version="", loader=""):
    """拼"最新版本"URL。带上版本/加载器参数，否则会拿到别的版本/别的加载器的构建。"""
    url = MODRINTH_VERSIONS.format(project_id=project_id)
    params = {}
    if mc_version:
        params["game_versions"] = json.dumps([mc_version])
    if loader:
        params["loaders"] = json.dumps([loader])
    if params:
        url += "&" + urllib.parse.urlencode(params)
    return url


def _fetch_latest_version(project_id, timeout=12, mc_version="", loader=""):
    """取单个项目的最新版本号与下载链接。返回 (版本号, 下载链接, 状态)。

    状态：
      ok       拿到了
      no_match 项目存在，但没有"这个版本 + 这个加载器"的构建（过滤后为空）
      error    接口/网络失败
    以前只返回 ("", "")，界面上分不清"没有匹配版本"和"请求失败"，会一直显示"获取中…"。
    """
    try:
        versions = _json_get(_versions_url(project_id, mc_version, loader),
                             timeout=timeout)
    except Exception:
        return "", "", "error"
    if not versions:
        return "", "", "no_match"
    v0 = versions[0]
    files = v0.get("files") or []
    url = files[0].get("url", "") if files else ""
    if not isinstance(url, str) or not url.startswith("https://cdn.modrinth.com/data/"):
        url = ""
    # **源头就归一化**：界面上直接显示这个值，给原始长串（"mc1.20.1-0.5.13-fabric"）
    # 既难看也没法比。归一化是幂等的，下面 _is_updatable 再归一次也没事。
    return (normalize_online_version(v0.get("version_number", "")), url, "ok")


def search_modrinth(query, limit=8, mc_version="", loader=""):
    """快速搜索 Modrinth，按下载量排序，只返回搜索元数据（不含版本细节），速度快。

    mc_version / loader 可选：给了就只搜"这个版本 + 这个加载器"的项目。
    返回每个项目：title/slug/project_id/author/description/downloads/project_url，
    以及空的 latest_version/download_url（需用 fetch_project_latest 再取）。
    """
    if not query or not query.strip():
        return []

    try:
        data = _json_get(_search_url(query, limit, mc_version, loader))
    except Exception as e:
        raise RuntimeError(f"搜索请求失败: {e}")

    return [modrinth_hit(hit) for hit in data.get("hits", [])]


def modrinth_hit(hit):
    """搜索命中和按 ID 获取的项目共用一份展示字段。"""
    pid = hit.get("project_id") or hit.get("id")
    slug = hit.get("slug") or pid
    kind = hit.get("project_type") or "mod"
    safe_path = re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_-]+", f"{kind}/{slug}")
    return {
        "title": hit.get("title", ""),
        "project_type": kind,
        "followers": hit.get("follows", hit.get("followers")),
        "slug": slug,
        "project_id": pid,
        "author": hit.get("author", ""),
        "description": (hit.get("description") or "")[:120],
        "downloads": hit.get("downloads", 0),
        "project_url": "https://modrinth.com/%s/%s" % (kind, slug) if safe_path else "",
        # 卡片视图要拿它做标签 chip（列表视图不用，但顺手带上不额外花请求）
        "categories": list(hit.get("categories") or []),
        "latest_version": "",
        "download_url": "",
        # 来源：界面上要标出来，用户才能分清这条来自 Modrinth 还是 CurseForge
        "source": "modrinth",
        # 卡片视图要画项目图标：Modrinth 的搜索命中里直接带 icon_url，
        # 不额外花请求。取不到就是空串，界面退回字母兜底。
        "icon_url": hit.get("icon_url") or "",
    }


PROJECT_PAGE = 10


def _project_url(project_id):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", project_id):
        raise ValueError("Invalid project ID")
    return "https://api.modrinth.com/v2/project/" + project_id


def fetch_modrinth_project(project_id):
    project = _json_get(_project_url(project_id), timeout=10)
    if not isinstance(project, dict) or not project.get("id"):
        raise ValueError("Invalid project")
    if any(not isinstance(item, dict) for item in project.get("gallery") or []):
        raise ValueError("Invalid gallery")
    return project


def fetch_modrinth_versions(project_id, page, mc_version="", loader=""):
    # 多取一条判断是否还有下一页，避免大项目一次返回数千个版本。
    params = {"limit": PROJECT_PAGE + 1, "offset": page * PROJECT_PAGE}
    if mc_version:
        params["game_versions"] = json.dumps([mc_version])
    if loader:
        params["loaders"] = json.dumps([loader])
    url = _project_url(project_id) + "/version?" + urllib.parse.urlencode(params)
    rows = _json_get(url, timeout=10)
    if not isinstance(rows, list) or not all(
            isinstance(row, dict) and isinstance(row.get("id"), str) for row in rows):
        raise ValueError("Invalid versions")
    return rows


def _public_ip(address):
    ip = ipaddress.ip_address(address)
    return (ip.is_global and not ip.is_multicast and not ip.is_reserved
            and not getattr(ip, "is_site_local", False))


def _project_image_target(url):
    """只做字符串校验。排版时不能在界面线程查询 DNS。"""
    if (not isinstance(url, str) or len(url) > 4096 or not url.startswith("https://")
            or re.search(r'[\x00-\x20\x7f\\<>"]', url)):
        return ""
    try:
        parts = urllib.parse.urlsplit(url)
        if (not parts.hostname or parts.username is not None or parts.port not in (None, 443)
                or "%" in parts.netloc or parts.netloc.endswith(":")):
            return ""
        host = parts.hostname.encode("idna").decode("ascii").lower()
        if ":" in host or re.fullmatch(r"[0-9.]+", host):
            if not _public_ip(host):
                return ""
            if ":" in host:
                host = f"[{host}]"
        elif (len(host) > 253 or not re.fullmatch(
                r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,62}", host)
              or host.endswith((".localhost", ".local", ".lan", ".internal", ".arpa", ".onion",
                                ".invalid", ".test", ".example"))
              or host in ("imgur.com", "www.imgur.com")):
            return ""
        # 支持带签名的 CDN 路径及没有扩展名的图片服务。实际格式以响应和解码为准。
        path = urllib.parse.unquote(parts.path)
        if (".." in path.split("/") or path.lower().endswith(
                (".svg", ".svgz", ".html", ".htm", ".jar", ".zip", ".exe", ".mp4", ".webm"))):
            return ""
        target = urllib.parse.quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~")
        query = urllib.parse.quote(parts.query, safe="/%?:@!$&'()*+,;=-._~")
        return urllib.parse.urlunsplit(("https", host, target, query, ""))
    except ValueError:
        return ""


def project_image_url(url):
    return bool(_project_image_target(url))


class _ImageConnection(http.client.HTTPSConnection):
    """将直连或代理 CONNECT 固定在已检查的公网地址，TLS 仍校验原域名。"""

    def connect(self):
        host = self._tunnel_host or self.host
        records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        addresses = list(dict.fromkeys(info[4][0] for info in records))
        if not addresses or not all(map(_public_ip, addresses)):
            raise ValueError("Non-public image host")
        deadline = time.monotonic() + self.timeout
        for address in addresses:
            self.timeout = deadline - time.monotonic()
            if self.timeout <= 0:
                raise TimeoutError("Image connection timed out")
            if self._tunnel_host:
                headers = self._tunnel_headers.copy()
                headers.pop("Host", None)
                self.set_tunnel(address, 443, headers)
            else:
                self.host = address
            try:
                http.client.HTTPConnection.connect(self)
                break
            except OSError:
                self.close()
                if address == addresses[-1]:
                    raise
        self.sock = self._context.wrap_socket(self.sock, server_hostname=host)


class _ImageHTTPS(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_ImageConnection, req, context=self._context)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch_modrinth_files(hashes, timeout=6):
    """后台一次核对一小批 SHA-512。无关键字、文件名、路径或重试。"""
    from utils import netmeter
    hashes = list(dict.fromkeys(hashes))
    if not hashes:
        return {}
    if len(hashes) > 64 or any(not re.fullmatch(r"[0-9a-f]{128}", h) for h in hashes):
        raise ValueError("Expected a batch of SHA-512 hashes")
    body = json.dumps({"algorithm": "sha512", "hashes": hashes}).encode("ascii")
    url = "https://api.modrinth.com/v2/version_files"
    req = urllib.request.Request(url, data=body,
                                 headers={"User-Agent": USER_AGENT, "Content-Type": "application/json"})
    sent = len(url) + len(body) + sum(len(k) + len(v) for k, v in req.headers.items())
    netmeter.add_request()
    netmeter.add_sent(sent)
    limit = 8 * 1024 * 1024
    with urllib.request.build_opener(_NoRedirect).open(req, timeout=timeout) as resp:
        raw = resp.read(limit + 1)
    netmeter.add_recv(len(raw))
    netmeter.add_event(sent, len(raw))
    if len(raw) > limit:
        raise ValueError("Oversized version response")
    versions = json.loads(raw)
    if not isinstance(versions, dict):
        raise ValueError("Invalid version response")
    return versions


def fetch_project_image(url):
    """项目图片只使用公网 HTTPS 直链，不携带任何平台凭据。"""
    url = _project_image_target(url)
    if not url:
        raise ValueError("Invalid image location")
    from utils import netmeter
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    limit = 6 * 1024 * 1024
    netmeter.add_request()
    netmeter.add_sent(len(url) + len(USER_AGENT))
    with urllib.request.build_opener(_NoRedirect(), _ImageHTTPS()).open(request, timeout=8) as response:
        mime = response.headers.get_content_type()
        if response.status != 200 or mime not in (
                "image/png", "image/jpeg", "image/jpg", "image/webp", "image/gif", "application/octet-stream"):
            raise ValueError("Invalid image response")
        if int(response.headers.get("Content-Length", 0)) > limit:
            raise ValueError("Image too large")
        data = response.read(limit + 1)
    netmeter.add_recv(len(data))
    netmeter.add_event(len(url), len(data))
    if len(data) > limit:
        raise ValueError("Image too large")
    # 不把伪装成位图的文档交给 Qt 自动探测其他格式的插件。
    if not (data.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a"))
            or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")):
        raise ValueError("Unsupported image format")
    return data


def categories_cn(slugs):
    """Modrinth 的分类 slug → 中文标签（认不出来的丢掉，别在界面上摆英文）。"""
    out = []
    for s in (slugs or []):
        cn = _CATEGORY_CN.get(str(s).lower())
        if cn and cn not in out:
            out.append(cn)
    return out


def fetch_project_latest(project_id, timeout=12, mc_version="", loader=""):
    """取单个项目的最新版本号与下载链接（供点击/复制时按需获取）。

    给了 mc_version / loader 就只取适配这一组的最新构建 —— 否则会拿到
    "别的 MC 版本、别的加载器"的构建（实测 Sodium 会给出 mc26.3 的 neoforge alpha）。
    """
    vnum, url, status = _fetch_latest_version(project_id, timeout=timeout,
                                              mc_version=mc_version, loader=loader)
    return {"latest_version": vnum, "download_url": url, "status": status}


_MC_PREFIX_RE = re.compile(r"^mc[-\s]?\d+(?:\.\d+){0,2}[-_+ ]?", re.I)
# ⚠ 这里**不能带 `.*$`**：原来写成 `[-_+ ](?:fabric|forge)\b.*$`，于是
# "sodium-fabric-0.5.8+mc1.20.1" 会被从 "-fabric" 一路切到末尾 —— 把版本号一起切掉了，
# 归一化结果只剩 "sodium"，版本比较永远是 None（等于"可更新"标记失效）。
# 现在只切掉加载器这个词本身，剩下的交给下面的版本号提取。
_LOADER_TAIL_RE = re.compile(r"[-_+ ](?:fabric|forge|neoforge|quilt)\b", re.I)
# 方括号/圆括号里的通常是 MC 版本或发布标记（"[1.20.1] AppleSkin 2.5.1"）
_BRACKET_RE = re.compile(r"[\[(][^\])]*[\])]")
# 通用版本号片段：CurseForge 的 displayName/fileName 长得像
#   "AppleSkin 2.5.1+mc1.20.1" / "AppleSkin-2.5.1-forge-1.20.1.jar"
# 而 Modrinth 是 "mc1.20.1-0.5.13-fabric"。前面那几条正则只认 Modrinth 的写法，
# 对 CurseForge 的长串提不出干净版本号 —— 归化失败后就永远"可更新"（误报）。
# 这里兜底：取出第一个像版本号的片段（"2.5.1"）。
_VER_TOKEN_RE = re.compile(r"\d+(?:\.\d+)+(?:[-_]?(?:pre|beta|alpha|rc|snapshot)[-_.]?\d*)?",
                           re.I)
# "1.20" / "1.20.1" 这种几乎一定是 **Minecraft 版本**，不是模组版本。
# 所以挑版本号时要把它排除掉（"AdvancementPlaques-1.20.1-2.2.8.jar" 里第一个匹配是 1.20.1）。
# 小版本只认 7~21：MC 从 1.7 到 1.21（含 1.7.10 / 1.12.2 这种补丁号）。
# 放开成 \d{1,2} 会把模组版本 1.4.12（"applestat-1.4.12bfabric1.20.1.jar"）
# 也当成 MC 版本排除掉，最后反而把 MC 版本 1.20.1 当成了模组版本。
_MC_VER_ONLY = re.compile(r"^1\.(?:[7-9]|1\d|2[01])(?:\.\d{1,2})?$")


def _pick_version(s):
    """从长串里挑出"最像模组版本"的那一段。

    规则：候选里**从后往前**找第一个不像 MC 版本的。
      "AdvancementPlaques-1.20.1-2.2.8.jar" → 候选 [1.20.1, 2.2.8] → 2.2.8 ✓
      "AppleSkin-2.5.1-forge-1.20.1.jar"   → 候选 [2.5.1, 1.20.1] → 2.5.1 ✓
      "AppleSkin 2.5.1"                    → 2.5.1 ✓
    """
    候选 = _VER_TOKEN_RE.findall(str(s or ""))
    if not 候选:
        return ""
    for c in reversed(候选):
        if not _MC_VER_ONLY.match(c):
            return c
    # 全都被判成"像 MC 版本"了。两种真实情况要分开：
    #   · 只有一段（"AppleStats … 1.20.1" 这种 displayName）→ 那一段其实就是 MC 版本，
    #     认不出模组版本，返回空让界面留白（以前退化成 候选[-1]，界面上就把
    #     "1.20.1" 当成这个模组的最新版本，比空着更误导人）；
    #   · 有两段以上（"FTBQuestPlaques-1.20.1-1.0.2.jar"）→ 规矩还是取最后一段，
    #     因为模组版本本来就可能长成 1.0.2 这种和 MC 版本撞脸的样子。
    if len(候选) >= 2:
        return 候选[-1]
    return ""


def normalize_online_version(v):
    """把 Modrinth 的版本号压成"能和本地版本比大小"的形式。

    Modrinth 的 version_number 常带 MC 版本和加载器，本地 jar 里只有裸版本号：
      "mc1.20.1-0.5.13-fabric" → "0.5.13"
      "1.7.6+1.20.1"           → "1.7.6"
      "0.5.8"                  → "0.5.8"
    不归一化的话，"本地 0.5.13 / 线上 mc1.20.1-0.5.13-fabric" 字符串永远不相等，
    每一行都会被标成"可更新"（等于这个标记没用了）。
    """
    s = str(v or "").strip()
    s = _BRACKET_RE.sub(" ", s)           # "[1.20.1] AppleSkin 2.5.1" → " AppleSkin 2.5.1"
    s = _MC_PREFIX_RE.sub("", s)          # 去掉开头的 mc1.20.1-
    s = s.split("+", 1)[0]                # 去掉 +1.20.1 这种 MC 标记
    s = _LOADER_TAIL_RE.sub(" ", s)       # 去掉 -fabric / -neoforge 这个词
    s = s.strip()
    if not s:
        return str(v or "").strip()
    # 兜底：CurseForge 那种长串（"AppleSkin 2.5.1" / "AppleSkin-2.5.1-forge-1.20.1.jar"）
    # 上面几步都提不干净 —— 直接取第一个像版本号的片段。已经干净的就原样返回
    # （"0.5.13" 本身就匹配，取到的还是它，不会改坏 Modrinth 那条路）。
    if not _VER_TOKEN_RE.fullmatch(s):
        m = _pick_version(s)
        if m:
            return m
        # 认不出模组版本：返回空，让界面那一格留白。绝不能把整串长名字
        # （"AppleStats :timmer+ AppleSkin+ …"）当版本号显示出去。
        return ""
    return s


def format_downloads(n):
    """把下载量格式化成 2.1亿 / 9000万 之类的可读形式。

    界面语言：中文用「亿 / 万」，英文用 M / k —— **阈值也不一样**（英文是 1e6 / 1e3，
    否则会出现"9000.0k"这种别扭写法）。中文模式下与原来一字不差。
    """
    try:
        n = int(n)
    except (TypeError, ValueError):
        return "0"
    if i18n.active() and i18n.language() == i18n.EN:
        if n >= 1000000:
            return trp("{0:.1f}M", n / 1000000)
        if n >= 1000:
            return trp("{0:.1f}k", n / 1000)
        return str(n)
    if n >= 100000000:
        return trp("{0:.1f}亿", n / 100000000)
    if n >= 10000:
        return trp("{0:.1f}万", n / 10000)
    return str(n)


# ------------------------------------------------------------------ 在线分类
# Modrinth 的分类是英文 slug，映射成界面里的中文标签；没映射到的直接忽略，
# 免得出现一屏看不懂的英文。键和 ui/card_list.TAG_COLORS 对齐，颜色就能复用。
_CATEGORY_CN = {
    "technology": "科技", "magic": "魔法", "adventure": "冒险", "decoration": "建筑",
    "optimization": "优化", "storage": "存储", "food": "农业", "mobs": "生物",
    "equipment": "装备", "library": "前置库", "utility": "辅助", "worldgen": "世界生成",
    "game-mechanics": "机制", "management": "管理", "minigame": "小游戏",
    "social": "社交", "transportation": "运输", "economy": "经济",
    "challenge": "挑战", "combat": "装备", "cursed": "整活", "shaders": "画面",
}

_TAG_CACHE = None
_TAG_CACHE_LOCK = threading.Lock()
TAG_CACHE_FILE = Path.home() / ".minecraft_migrate_tags.json"

# 熔断：断网时别让几百个模组各等一次超时（6 个扫描线程会被一起拖住）。
# 连续失败 3 次后暂停 30 秒，再允许恢复探测；成功一次即清零。
_NET_FAILS = [0]
_NET_DEAD = [False]
_NET_FAIL_LIMIT = 3
_NET_RETRY_AT = [0.0]
_NET_COOLDOWN = 30.0


def _tag_cache():
    """分类查询的磁盘缓存（一次查询永久生效，省得每次扫描都联网）。"""
    global _TAG_CACHE
    if _TAG_CACHE is None:
        try:
            with open(TAG_CACHE_FILE, "r", encoding="utf-8") as f:
                _TAG_CACHE = json.load(f)
            if not isinstance(_TAG_CACHE, dict):
                _TAG_CACHE = {}
        except Exception:
            _TAG_CACHE = {}
    return _TAG_CACHE


def _save_tag_cache():
    try:
        cache = _tag_cache()
        atomic_json(TAG_CACHE_FILE, cache, indent=None)
    except Exception:
        pass


def fetch_categories(modid="", name="", timeout=10):
    """联网取某个模组在 Modrinth 上的分类，返回中文标签列表；取不到返回 None。

    先用 modid 精确匹配（Modrinth 的 slug 通常就是 modid），没中就再用名字精确匹配。
    只认"slug 或标题完全一致"，绝不拿搜索结果的第一条凑数——那样会把不相干模组的
    分类贴到本地模组上。断网、超时、查不到都返回 None，调用方继续用"关键词推测"。
    """
    if _NET_DEAD[0]:
        if time.monotonic() < _NET_RETRY_AT[0]:
            return None
        _NET_DEAD[0] = False
        _NET_FAILS[0] = 0
    for query in (modid, name):
        q = str(query or "").strip()
        if not q:
            continue
        try:
            data = _json_get(MODRINTH_SEARCH.format(
                query=urllib.parse.quote(q), limit=5), timeout=timeout)
            _NET_FAILS[0] = 0
        except Exception:
            _NET_FAILS[0] += 1
            if _NET_FAILS[0] >= _NET_FAIL_LIMIT:
                _NET_DEAD[0] = True
                _NET_RETRY_AT[0] = time.monotonic() + _NET_COOLDOWN
            return None
        hits = data.get("hits") or []
        if not hits:
            continue
        low = q.lower()
        best = None
        for h in hits:
            if (h.get("slug") or "").lower() == low or (h.get("title") or "").lower() == low:
                best = h
                break
        if best is None:
            # 只认精确匹配（slug 或标题和我们对得上）。以前这里会退化成"取第一条搜索结果"，
            # 结果是把不相干模组的分类贴到本地模组上 —— 宁可没有分类，也别标错。
            continue
        out = []
        for c in (best.get("categories") or []):
            cn = _CATEGORY_CN.get(str(c).lower())
            if cn and cn not in out:
                out.append(cn)
        return out or None
    return None


def fetch_categories_cached(key, modid="", name="", timeout=10):
    """带磁盘缓存的分类查询；key 用 Mod ID（没有就用文件名的去扩展名形式）。

    只保存成功的非空分类；超时和无结果允许下次重试。
    """
    key = str(key or "").strip().lower()
    if not key:
        return None
    with _TAG_CACHE_LOCK:
        cache = _tag_cache()
        hit = cache.get(key)
        if isinstance(hit, list) and hit and all(isinstance(v, str) for v in hit):
            return list(hit)
        cache.pop(key, None)  # Recover legacy negative entries, including offline failures.
    cats = fetch_categories(modid=modid, name=name, timeout=timeout)
    if cats:
        with _TAG_CACHE_LOCK:
            _tag_cache()[key] = list(cats)
            _save_tag_cache()
    return cats


def tag_cache_size():
    """缓存条数（设置窗口里显示用）。"""
    with _TAG_CACHE_LOCK:
        return len(_tag_cache())


# ------------------------------------------------------------------ CurseForge
# 需要 API Key（申请见 https://support.curseforge.com/en/support/solutions/
# articles/9000208346-about-the-curseforge-api-and-how-to-apply-for-a-key ）。
# 直连可用个人 Key。使用中转时上游 Key 留在服务端，客户端只发送中转令牌。
#
# 三条刻意的设计，正好对着 Overwolf 审核关心的三件事（作者收入 / 服务器压力 / 作者同意）：
#   1. key 只走 `x-api-key` 请求头，**不进 URL**（URL 会进代理日志、浏览器历史、异常信息）；
#   2. **本工具不下载任何模组文件**，只给官网页面链接，下载由用户在自己的启动器里完成。
#      版本号从发布名称、文件名和适用游戏版本推断，不使用返回的下载直链。
#      · 补充（2026-07 起的新政策，别被老资料带偏）：CurseForge 现在的做法是"从 CDN 下载要带
#        API key 做**作者归因**"（见官方博客 blog.curseforge.com 那篇 API key authentication），
#        也就是说带 key 走 CDN 不再是"绕开作者分成"，反而是被鼓励的。我们不做下载，所以不受影响。
#   3. **不落盘缓存**：ToS 3.1 明确禁止 save or cache API 数据，所以这里一次请求一次结果。
#      （Modrinth 那套本地分类缓存保持原样，那是另一家的公开接口，不受这条约束。）
# 另外：所有请求都是"用户点了搜索/详情"才发，没有后台轮询、没有批量爬。
# 中转模式（可选）：配了 ``MCTOOL_CF_PROXY_URL`` + ``MCTOOL_CF_PROXY_TOKEN``
# （或密钥文件里的 ``curseforge_proxy_url`` / ``curseforge_proxy_token`` 字段）时，
# 请求改发往自建 Cloudflare Worker，真实 Key 只存在 Worker 的 Secret 里、
# 程序只带 APP_TOKEN（``X-MCT-App-Token`` 请求头）。优先级：显式传入的 key
# （设置页测未保存的 Key）> 用户中转 > 用户 Key > 内置中转 > 内置 Key。
# Worker 仅提供搜索、项目文件列表和单个 Minecraft 指纹查询。
CURSEFORGE_API = "https://api.curseforge.com/v1"
CURSEFORGE_GAME_ID = 432          # 432 = Minecraft
CURSEFORGE_MOD_CLASS = 6          # classId 6 = Mods
_CURSEFORGE_SITE = "https://www.curseforge.com/minecraft/mc-mods/%s"
_CF_LOADER_ID = {"forge": 1, "fabric": 4, "quilt": 5, "neoforge": 6}
_CF_SORT_DOWNLOADS = 6            # ModsSearchSortField.TotalDownloads


class CurseForgeNoKey(RuntimeError):
    """没配 key —— 调用方应当安静地退回 Modrinth，而不是弹红框。"""


class CurseForgeAccessError(RuntimeError):
    """凭据或额度问题，继续尝试其他查询也无效。"""


def curseforge_available():
    """配了 key 或中转没有（界面据此决定显不显示 CurseForge 那一栏）。"""
    from utils import secrets
    return secrets.has_key() or secrets.has_proxy()


def curseforge_uses_proxy():
    """用户配置的中转优先于本地 Key，内置中转让位给用户 Key。"""
    from utils import secrets
    return bool(secrets.active_proxy()[2])


def _cf_exchange(url, 凭据头, 凭据值, timeout, body=None, *, bounded=False):
    """只把凭据交给所选站点，禁止重定向带走请求头或指纹。"""
    from utils import netmeter
    req = urllib.request.Request(url, data=body, headers={
        凭据头: 凭据值,
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    })
    if body is not None:
        req.add_header("Content-Type", "application/json")
    opener = urllib.request.build_opener(_NoRedirect())
    netmeter.add_request()
    上行 = len(url) + len(body or b"") + sum(
        len(k) + len(str(v)) for k, v in req.headers.items()
        if k.lower() not in ("x-api-key", "x-mct-app-token"))

    def 发():
        netmeter.add_sent(上行)
        with opener.open(req, timeout=timeout) as resp:
            headers = getattr(resp, "headers", {})
            mime = headers.get("Content-Type", "").partition(";")[0].strip().lower()
            if mime != "application/json" and not (mime.startswith("application/") and mime.endswith("+json")):
                raise ValueError(trp("CurseForge 响应格式不正确。"))
            limit = (1 if bounded else 8) * 1024 * 1024
            if int(headers.get("Content-Length", 0)) > limit:
                raise ValueError(trp("CurseForge 响应过大。"))
            内容 = resp.read(limit + 1)
        netmeter.add_recv(len(内容))
        netmeter.add_event(上行, len(内容))
        if len(内容) > limit:
            raise ValueError(trp("CurseForge 响应过大。"))
        return 内容

    result = json.loads(_带重试(发, "CurseForge 请求").decode("utf-8-sig"))
    if not isinstance(result, dict) or "data" not in result:
        raise ValueError(trp("CurseForge 响应格式不正确。"))
    return result


def _cf_get(路径, 参数=None, timeout=15, key=None, *, payload=None):
    """发一次 CurseForge 查询。中转只在同一路径的 GET 明确支持后才接收单个指纹。"""
    from utils import secrets
    if payload is not None:
        values = payload.get("fingerprints") if isinstance(payload, dict) else None
        if (路径 != f"/fingerprints/{CURSEFORGE_GAME_ID}" or 参数
                or not isinstance(values, list) or len(values) != 1 or len(payload) != 1
                or type(values[0]) is not int or not 0 <= values[0] <= 0xffffffff):
            raise ValueError("Expected a single Minecraft fingerprint")
        body = json.dumps({"fingerprints": [values[0]]}).encode("utf-8")
    else:
        body = None
    显式 = secrets.clean(key) if key is not None else ""
    代理地址, 代理令牌, 来源 = ("", "", "") if 显式 else secrets.active_proxy()
    走代理 = bool(来源)
    if 走代理:
        error = secrets.proxy_error(代理地址, 代理令牌)
        if error:
            if not 代理地址 or not 代理令牌:
                raise ValueError(error)
            raise RuntimeError(error)
        凭据头, 凭据值, 基址 = "X-MCT-App-Token", 代理令牌, urllib.parse.urlsplit(代理地址).geturl()
    else:
        凭据值 = 显式 or secrets.get_key()
        if not 凭据值:
            raise CurseForgeNoKey(trp("未设置 CurseForge API Key"))
        凭据头, 基址 = "x-api-key", CURSEFORGE_API
    url = 基址 + 路径
    if 参数:
        url += "?" + urllib.parse.urlencode(参数)
    try:
        if 走代理 and body is not None:
            # 两次请求使用同一份配置快照。旧版 404 或没有能力标记时不发 POST。
            probe = _cf_exchange(url, 凭据头, 凭据值, timeout, bounded=True)
            capabilities = probe.get("data") if isinstance(probe, dict) else None
            if not isinstance(capabilities, dict) or capabilities.get("singleFingerprint") is not True:
                return {"data": {"exactMatches": []}}
        return _cf_exchange(url, 凭据头, 凭据值, timeout, body, bounded=body is not None)
    except urllib.error.HTTPError as e:
        # 错误体只识别中转约定的错误码，绝不展示其中的文字或 URL。
        code = e.code
        reason = ""
        try:
            if 走代理 and code in (429, 502):
                reason = json.loads(e.read(1024)).get("error")
        except (ValueError, OSError, AttributeError, RecursionError, http.client.HTTPException):
            pass
        finally:
            e.close()
        if code == 502 and reason == "upstream_auth":
            raise CurseForgeAccessError(trp("中转连接 CurseForge 时鉴权失败，请由中转维护者检查 API Key。")) from None
        if code == 429 and reason == "rate_limited":
            raise CurseForgeAccessError(trp("中转请求过于频繁（HTTP 429），请稍后再试。")) from None
        if code in (401, 403) and 走代理:
            raise CurseForgeAccessError(trp(
                "中转拒绝了 APP_TOKEN（HTTP {0}），请核对当前中转的地址和令牌。", code)) from None
        if code in (401, 403):
            raise CurseForgeAccessError(trp("CurseForge 拒绝了这个 API Key（HTTP {0}）", code)) from None
        if code == 404:
            raise RuntimeError(trp("CurseForge 上没有这个项目（HTTP 404）")) from None
        if code == 429:
            raise CurseForgeAccessError(trp(
                "CurseForge 限流了（HTTP 429）：请求太频繁或今日额度用完了，过一会儿再试；批量搜索时把间隔拉长一点")) from None
        if 500 <= code < 600:
            raise RuntimeError(trp("CurseForge 服务端出错（HTTP {0}），稍后重试", code)) from None
        raise RuntimeError(trp("CurseForge 请求失败（HTTP {0}）", code)) from None
    except RuntimeError as e:
        # 重试失败时也要覆盖显式 Key、文件或内置中转令牌。
        raise RuntimeError(secrets.redact(str(e), 凭据值)) from None
    except Exception as e:
        raise RuntimeError(secrets.redact_exc(e, 凭据值)) from None


def test_curseforge_key(key=None, timeout=12):
    """用一个最小的搜索请求测试当前路由。有未保存的 Key 时只测试这个 Key。"""
    from utils import secrets
    显式 = secrets.clean(key)
    _, token, source = ("", "", "") if 显式 else secrets.active_proxy()
    credential = token if source else (显式 or secrets.get_key())
    if not credential:
        return False, trp("还没填 Key，也没配中转")
    try:
        response = _cf_get("/mods/search",
                           {"gameId": CURSEFORGE_GAME_ID, "classId": CURSEFORGE_MOD_CLASS,
                            "searchFilter": "jei", "pageSize": 1}, timeout=timeout, key=显式 or None)
        if not isinstance(response.get("data"), list):
            return False, trp("CurseForge 响应格式不正确。")
    except Exception as e:
        return False, secrets.redact_exc(e, credential)
    fp = secrets.fingerprint(credential)
    return True, (trp("中转可用（指纹 {0}）", fp) if source else trp("Key 可用（指纹 {0}）", fp))


def _cf_site(website, slug):
    """只给界面提供 HTTPS 的 Minecraft 模组页，其他链接退回可验证的 slug。"""
    if isinstance(website, str) and re.fullmatch(
            r"https://(?:www\.)?curseforge\.com/minecraft/mc-mods/[A-Za-z0-9_-]+/?", website, re.I | re.ASCII):
        return website.rstrip("/")
    if isinstance(slug, str) and re.fullmatch(r"[A-Za-z0-9_-]+", slug) and not slug.isdecimal():
        return _CURSEFORGE_SITE % slug
    return ""


def _icon_endpoint(url):
    return isinstance(url, str) and bool(re.fullmatch(
        r"https://(?:cdn\.modrinth\.com|[a-z0-9-]+\.forgecdn\.net)/[^\s\\]+", url, re.I | re.ASCII))


def curseforge_hit(m, *, include_files=False):
    # slug 是接口返回的**顶层字段**；links 里那个只有少数项目才带。以前只看
    # links，结果几乎全是空、退化成一串数字 id —— 界面上文件名那列显示
    # "248787" 这种号码，拼出来的项目页 .../mc-mods/248787 还会 404。
    links = m.get("links") if isinstance(m.get("links"), dict) else {}
    slug = str(m.get("slug") or links.get("slug") or "").strip()
    authors = m.get("authors")
    first = authors[0] if isinstance(authors, list) and authors else None
    作者 = first.get("name") if isinstance(first, dict) else None
    categories = m.get("categories")
    logo = m.get("logo") if isinstance(m.get("logo"), dict) else {}
    icon = logo.get("thumbnailUrl") or logo.get("url") or ""
    result = {
        "title": m["name"] if isinstance(m.get("name"), str) else "",
        "slug": slug or str(m.get("id", "")),
        "project_id": m.get("id"),
        "author": 作者 if isinstance(作者, str) else "",
        "description": m["summary"][:120] if isinstance(m.get("summary"), str) else "",
        "downloads": m["downloadCount"] if type(m.get("downloadCount")) is int else 0,
        # 只用官网提供的地址或 slug，数字 ID 不能拼成项目页面。
        "project_url": _cf_site(links.get("websiteUrl"), slug),
        "categories": [c["name"] for c in categories if isinstance(c, dict) and isinstance(c.get("name"), str)]
                      if isinstance(categories, list) else [],
        "latest_version": "",
        "download_url": "",
        "source": "curseforge",
        # logo.thumbnailUrl 是 64px 小图，够卡片用；取不到再试 logo.url
        "icon_url": icon if _icon_endpoint(icon) else "",
    }
    if include_files:
        result["_files"] = m["latestFiles"] if isinstance(m.get("latestFiles"), list) else []
    return result


def search_curseforge(query, limit=8, mc_version="", loader="", timeout=15, *, include_files=False):
    """搜 CurseForge 模组（只读元数据）。

    返回结构和 search_modrinth 一致（title / slug / project_id / author /
    description / downloads / project_url / categories / latest_version /
    download_url），界面那套渲染逻辑两边共用，不用再写一份。
    """
    q = str(query or "").strip()
    if not q:
        return []
    参数 = {"gameId": CURSEFORGE_GAME_ID, "classId": CURSEFORGE_MOD_CLASS,
            "searchFilter": q, "pageSize": max(1, min(int(limit), 50)),
            "sortField": _CF_SORT_DOWNLOADS, "sortOrder": "desc"}
    if mc_version:
        参数["gameVersion"] = str(mc_version)
    lid = _CF_LOADER_ID.get(str(loader or "").lower())
    if lid:
        # 搜索接口规定单值 modLoaderType 需配合 gameVersion。仅限定加载器时用数组。
        if mc_version:
            参数["modLoaderType"] = lid
        else:
            参数["modLoaderTypes"] = json.dumps([lid])

    # 用户选择的筛选条件始终生效。查不到时不再丢掉条件重搜。
    rows = _cf_get("/mods/search", 参数, timeout=timeout).get("data")
    if not isinstance(rows, list):
        raise ValueError(trp("CurseForge 响应格式不正确。"))
    results = []
    for m in rows:
        if (not isinstance(m, dict) or type(m.get("id")) is not int or m["id"] <= 0
                or m.get("gameId") != CURSEFORGE_GAME_ID or m.get("classId") != CURSEFORGE_MOD_CLASS):
            continue
        # 老中转会忽略数组参数，有明确的加载器列表时再核对一次。
        if lid and not mc_version and isinstance(m.get("latestFilesIndexes"), list):
            loaders = {f["modLoader"] for f in m["latestFilesIndexes"]
                       if isinstance(f, dict) and type(f.get("modLoader")) is int and f["modLoader"] > 0}
            if loaders and lid not in loaders:
                continue
        results.append(curseforge_hit(m, include_files=include_files))
        if len(results) >= 参数["pageSize"]:
            break
    return results


_ICON_DIR = None


def icon_cache_dir():
    """图标缓存目录（跟配置放一起，换机器/清缓存就是删这个目录）。"""
    global _ICON_DIR
    if _ICON_DIR is None:
        try:
            from utils.config import CONFIG_FILE
            根 = CONFIG_FILE.parent
        except Exception:
            根 = None
        if 根 is None:
            import tempfile
            根 = Path(tempfile.gettempdir())
        _ICON_DIR = Path(根) / ".minecraft_migrate_icons"
        try:
            _ICON_DIR.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
    return _ICON_DIR


def fetch_icon(url, timeout=8):
    """把图标下载到本地缓存，返回文件路径；失败/没地址返回 ""。

    缓存按 URL 的 sha1 命名：同一个项目第二次搜索是 0 请求（纯读文件）。
    下载走临时文件再 rename，中途断网不会留下半张坏图。
    """
    u = str(url or "").strip()
    if not u:
        return ""
    import hashlib
    名 = hashlib.sha1(u.encode("utf-8")).hexdigest()[:20] + ".img"
    目标 = Path(icon_cache_dir()) / 名
    if 目标.is_file() and 目标.stat().st_size > 0:
        return str(目标)
    if not _icon_endpoint(u):
        return ""
    临时 = 目标.with_suffix(".part")
    try:
        请求 = urllib.request.Request(u, headers={
            "User-Agent": "Mozilla/5.0 (Minecraft-Modpack-Migration-Tool)",
            "Accept": "image/*,*/*;q=0.8",
        })
        with urllib.request.build_opener(_NoRedirect()).open(请求, timeout=timeout) as 响应:
            数据 = 响应.read(3 * 1024 * 1024 + 1)      # 3MB 上限：图标不可能这么大
        if not 数据 or len(数据) > 3 * 1024 * 1024:
            return ""
        临时.write_bytes(数据)
        临时.replace(目标)
        return str(目标)
    except Exception:
        try:
            if 临时.exists():
                临时.unlink()
        except Exception:
            pass
        return ""


def curseforge_file_version(file):
    """排除发布记录明确列出的游戏版本，避免把 Fabric 26.4 当成 Sodium 的版本。"""
    versions = file.get("gameVersions")
    games = {v for v in versions if isinstance(v, str) and _VER_TOKEN_RE.fullmatch(v)} if isinstance(versions, list) else set()
    for field in ("displayName", "fileName"):
        text = file.get(field)
        if not isinstance(text, str):
            continue
        if games:
            text = _VER_TOKEN_RE.sub(lambda m: " " if m[0] in games else m[0], text)
        version = normalize_online_version(text)
        if version and version not in games:
            return version
        # 部分模组本身的版本号也像 MC 版本，已知游戏版本时可保留剩下的唯一版本。
        if games:
            candidates = _VER_TOKEN_RE.findall(text)
            if len(candidates) == 1:
                return candidates[0]
    return ""


def _cf_file_compatible(file, mc_version, loader_id):
    """兼容未返回标签的旧接口，仅在文件明确标为其他版本或加载器时排除。"""
    tags = file.get("gameVersions")
    if not isinstance(tags, list):
        return True
    tags = {tag.lower() for tag in tags if isinstance(tag, str)}
    if mc_version and str(mc_version).lower() not in tags and any(_VER_TOKEN_RE.fullmatch(v) for v in tags):
        return False
    loaders = {_CF_LOADER_ID[tag] for tag in tags if tag in _CF_LOADER_ID}
    return not loader_id or not loaders or loader_id in loaders


def fetch_project_latest_curseforge(project_id, timeout=12, mc_version="", loader="",
                                    slug="", website=""):
    """取 CurseForge 项目的最新文件，返回和 fetch_project_latest 同一个形状
    （latest_version / download_url / status，状态同样叫 ok / no_match / error）。

    走 /mods/{id}/files 而不是搜索接口里的 latestFiles —— 搜索返回的那个经常是空的。
    `download_url` **刻意指向官网文件页**（不是 API 给的 CDN 直链）：直链绕开作者的
    下载页和广告分成，而那正是 CurseForge 审核最关心的一条。
    """
    empty = {"latest_version": "", "download_url": ""}
    if not re.fullmatch(r"[1-9][0-9]{0,18}", str(project_id)):
        return {**empty, "status": "error", "error": trp("CurseForge 项目编号无效。")}
    参数 = {"pageSize": 50}
    if mc_version:
        参数["gameVersion"] = str(mc_version)
    lid = _CF_LOADER_ID.get(str(loader or "").lower())
    if lid:
        参数["modLoaderType"] = lid
    try:
        data = _cf_get("/mods/%s/files" % project_id, 参数, timeout=timeout)
        files = data.get("data")
        if not isinstance(files, list):
            raise ValueError(trp("CurseForge 响应格式不正确。"))
    except Exception as error:
        from utils import secrets
        return {**empty, "status": "error", "error": secrets.redact(str(error))[:220]}

    def release_date(file):
        try:
            date = datetime.fromisoformat(file.get("fileDate") or "")
            return (date if date.tzinfo else date.replace(tzinfo=timezone.utc)).timestamp()
        except (OSError, TypeError, ValueError, OverflowError):
            return float("-inf")

    # 只在服务器返回的这一页中选择最新可用构建，不由数组顺序或文件名猜测。
    valid = (f for f in files if isinstance(f, dict) and type(f.get("id")) is int and f["id"] > 0
             and f.get("modId") == int(project_id) and f.get("gameId", CURSEFORGE_GAME_ID) == CURSEFORGE_GAME_ID
             and f.get("isAvailable", True) and not f.get("isServerPack") and not f.get("exposeAsAlternative")
             and _cf_file_compatible(f, mc_version, lid))
    newest = max(valid, key=lambda f: (release_date(f), f["id"]), default=None)
    if newest is None:
        return {**empty, "status": "no_match"}
    site = _cf_site(website, slug)
    version = curseforge_file_version(newest)
    return {"latest_version": version, "status": "ok",
            "download_url": "%s/files/%s" % (site, newest["id"]) if site else ""}
