# ui/mw_net.py
"""模组平台连接探测与历史采样。

按当前线路测连接耗时。直连测试 TCP，使用系统 HTTP 代理时建立隧道并验证目标 TLS。
不向目标发送 API 请求、Key 或中转令牌。

检测在**子线程**里跑（DNS + 连接可能要几秒），结果回到主线程只改一行字 —— 绝不阻塞界面。
"""

import collections
from functools import lru_cache
import http.client
import socket
import ssl
import time
import urllib.request

# 两个数据源的主机名
_HOSTS = (("Modrinth", "api.modrinth.com"),
          ("CurseForge", "api.curseforge.com"))

_TIMEOUT = 3.0
# 检测间隔：别太勤（用户可能挂着窗口不动），也别太懒（断网了要能看出来）
# 5 秒一次：左下角那个迷你折线图要实时，30 秒一个点根本看不出在动。
# 每轮最多两个连接，不消耗 API 配额。
INTERVAL_MS = 5000


# ---------------- 探测延迟历史（给左下角迷你折线图用） ----------------
# 只留 2 分钟（5 秒一次 → 24 条）。每条形如 (时间戳, {"Modrinth": 45 或 None, ...})
# —— **按平台分开存**，曲线图才能给两个平台各画一条线。
_rtt = collections.deque(maxlen=24)


def hosts():
    """平台名列表，顺序固定（决定曲线图里线/颜色的顺序）。"""
    return tuple(名 for 名, _ in _HOSTS)


def record(结果):
    """记一次探测：{'Modrinth': 45, 'CurseForge': None, ...}（None = 这次没连上）。"""
    try:
        _rtt.append((time.time(), dict(结果)))
    except Exception:
        pass


def rtt_samples():
    """逐轮返回探测时间和各平台的结果，保留未连通的 None，不暴露队列内的字典。"""
    return [(stamp, dict(values)) for stamp, values in _rtt.copy()]


def rtt_history():
    """兼容旧接口：[(时间戳, 最慢的那个平台的耗时, 连通数, 总数), ...]。

    浮标和左下角迷你图用的就是这个"整体"口径。
    """
    出 = []
    for t, d in _rtt:
        值 = [v for v in d.values() if v is not None]
        出.append((t, max(值) if 值 else 0, len(值), len(d)))
    return 出


def rtt_series():
    """按平台分开的样本：{平台名: [(时间戳, 耗时ms), ...]}，只含连上的那些。"""
    出 = {名: [] for 名, _ in _HOSTS}
    for t, d in _rtt:
        for 名, v in d.items():
            if v is not None:
                出.setdefault(名, []).append((t, v))
    return 出


@lru_cache(maxsize=1)
def _tls_context():
    return ssl.create_default_context()


def _connect(host, port, timeout, proxy):
    if proxy:
        # 让 urllib 按搜索时的同一规则判断系统代理和 NO_PROXY。
        authority = f"[{host}]" if ":" in host else host
        if port != 443:
            authority += f":{port}"
        req = urllib.request.Request(f"https://{authority}/")
        urllib.request.ProxyHandler({}).proxy_open(req, proxy, "https")
        if req.host != authority:
            # 本机代理可在上游连通前就返回 200，完成 TLS 握手才算到达目标。
            conn = http.client.HTTPSConnection(req.host, timeout=timeout, context=_tls_context())
            auth = req.get_header("Proxy-authorization")
            try:
                conn.set_tunnel(host, port, headers={"Proxy-Authorization": auth} if auth else {})
                conn.connect()
            finally:
                conn.close()
            return
    with socket.create_connection((host, port), timeout=timeout):
        pass


def probe(timeout=_TIMEOUT):
    """返回 {平台名: 连接耗时ms 或 None}。不调用目标 API。

    **每个平台单独计时**（以前记的是两次连接的合计），这样两条线才有意义。
    """
    结果 = {}
    proxy = urllib.request.getproxies().get("https")
    for 名, 主机 in _HOSTS:
        try:
            端口 = 443
            if 名 == "CurseForge":
                from utils import secrets
                地址, _, 来源 = secrets.active_proxy()
                if 来源:
                    parts = secrets.proxy_url_parts(地址)
                    if not parts:
                        结果[名] = None
                        continue
                    主机, 端口 = parts.hostname, parts.port or 443
            t0 = time.perf_counter()
            _connect(主机, 端口, timeout, proxy)
            结果[名] = max(1, int((time.perf_counter() - t0) * 1000))
        except Exception:
            结果[名] = None
    return 结果
