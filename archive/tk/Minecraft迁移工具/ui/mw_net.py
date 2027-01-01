# ui/mw_net.py
"""主界面右下角的网络状态灯。

按当前线路测连接耗时。直连测试 TCP，使用系统 HTTP 代理时建立隧道并验证目标 TLS。
不向目标发送 API 请求、Key 或中转令牌。

检测在**子线程**里跑（DNS + 连接可能要几秒），结果回到主线程只改一行字 —— 绝不阻塞界面。
"""

import collections
from functools import lru_cache
import http.client
import queue
import socket
import ssl
import threading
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
# 只记连通与否和连接耗时(ms)。放在父进程里 —— 网络灯本来就在这边跑，
# 所以迷你图不需要跨进程拿数据（流量数字在 Qt 子进程里，父进程读不到）。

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


def summary(结果):
    """把探测结果变成一句话 + 颜色档位（ok / warn / fail）。"""
    通 = [k for k, v in 结果.items() if v]
    断 = [k for k, v in 结果.items() if not v]
    if len(通) == len(结果) and 结果:
        return "🌐 网络：通畅", "ok"
    if 通:
        return "🌐 网络：%s 不通" % "、".join(断), "warn"
    return "🌐 网络：不通", "fail"


def start_polling(root, on_result, interval_ms=INTERVAL_MS):
    """开始定期探测。

    on_result(文字, 档位, 明细) 会在**主线程**被调用。
    返回一个 stop() 函数。

    ⚠ 子线程**不能直接调 root.after** —— Tk 不是线程安全的，跨线程排 after 会静默失败
    （第一版就是这么写的，界面永远停在"检测中…"）。改用队列：子线程只往队列里放结果，
    主线程用 after 轮询取（和搜索窗同一套做法）。
    """
    停止 = threading.Event()
    结果队列 = queue.Queue()

    def 循环():
        while not 停止.is_set():
            try:
                r = probe()
                record(r)
                文字, 档位 = summary(r)
            except Exception:
                r, 文字, 档位 = {}, "🌐 网络：检测失败", "warn"
            结果队列.put((文字, 档位, r))
            停止.wait(interval_ms / 1000.0)

    threading.Thread(target=循环, name="netprobe", daemon=True).start()

    def 主线程轮询():
        try:
            while True:
                文字, 档位, r = 结果队列.get_nowait()
                try:
                    on_result(文字, 档位, r)
                except Exception:
                    pass
        except queue.Empty:
            pass
        if 停止.is_set():
            return
        try:
            root.after(400, 主线程轮询)
        except Exception:
            pass

    try:
        root.after(400, 主线程轮询)
    except Exception:
        pass

    def stop():
        停止.set()

    return stop
