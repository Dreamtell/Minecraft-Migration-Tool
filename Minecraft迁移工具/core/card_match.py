"""只为右键预备经过文件核验的项目。后台线程不接触 Qt、列表行号或用户选择。"""
from collections import OrderedDict
from itertools import islice
from pathlib import Path
from threading import Event, Lock, Thread
import time
import zipfile

from core import mod_identify as ident, mod_search as api


_BATCH = 32
# 只在本进程复用成功命中，不保存清单、查询历史或网络错误。
_cache = OrderedDict()
_cache_lock = Lock()


def _cached(key):
    with _cache_lock:
        value = _cache.get(key)
        if value is not None:
            _cache.move_to_end(key)
        return value


def _remember(key, hit):
    with _cache_lock:
        _cache[key] = hit
        _cache.move_to_end(key)
        if len(_cache) > 4096:
            _cache.popitem(last=False)


def _stamp(path):
    try:
        return ident._stamp(Path(path).stat())
    except (OSError, ValueError):
        return None


class CardMatches:
    """两个平台各自串行，首批未命中项无需等整个清单查完再尝试 CurseForge。"""

    def __init__(self):
        self._cancel = Event()
        self._lock = Lock()
        self._pending = {}
        self._fallback = OrderedDict()
        self._hits = {}
        self._worker = self._cf_worker = None
        self._mr_failed = self._cf_failed = False
        self._next_mr = self._next_cf = 0.

    def stop(self):
        self._cancel.set()
        with self._lock:
            self._pending.clear()
            self._fallback.clear()
            self._hits.clear()

    def submit(self, paths):
        # 扫描会分批到达。这里只收已解析出的路径，stat / 读盘 / 联网均在后台。
        paths = [str(p) for p in paths if p and str(p).lower().endswith(".jar")]
        if not paths:
            return
        with self._lock:
            if self._cancel.is_set():
                return
            self._pending.update(dict.fromkeys(paths))
            if self._worker is None:
                self._worker = Thread(target=self._run, name="card-match", daemon=True)
                self._worker.start()

    def lookup(self, path):
        """仅点击时核对一次当前文件身份。请求未完成或文件已变时立刻回到本地详情。"""
        path = str(path)
        with self._lock:
            entry = self._hits.get(path) or _cached(path)  # 重开窗口时不必再等之前的批次
        if entry is None or self._cancel.is_set():
            return None
        stamp, hit = entry
        if _stamp(path) == stamp:
            return dict(hit)
        with self._lock:
            if self._hits.get(path) is entry:
                del self._hits[path]
        with _cache_lock:
            if _cache.get(path) is entry:
                del _cache[path]
        self.submit([path])
        return None

    def _publish(self, path, stamp, hit):
        if self._cancel.is_set() or _stamp(path) != stamp:
            return
        hit = dict(hit, match_kind="exact", is_match=True)
        with self._lock:
            if not self._cancel.is_set():
                self._hits[path] = stamp, hit
                _remember(path, self._hits[path])

    def _run(self):
        # 在清单首帧后再开始读盘，也让连续的小批合并成一次请求。
        self._cancel.wait(.15)
        while True:
            with self._lock:
                if self._cancel.is_set() or not self._pending:
                    self._worker = None
                    return
                paths = list(islice(self._pending, _BATCH))
                for path in paths:
                    del self._pending[path]
            fallback = {}
            self._batch(paths, fallback)
            if fallback:
                with self._lock:
                    if self._cf_failed or self._cancel.is_set():
                        continue
                    self._fallback.update(fallback)
                    if self._cf_worker is None:
                        self._cf_worker = Thread(target=self._run_cf, name="card-match-cf", daemon=True)
                        self._cf_worker.start()

    def _run_cf(self):
        # 只为未命中文件启动。慢接口、逐个指纹的限速和补算不能挡住下一批 Modrinth。
        while True:
            with self._lock:
                if self._cf_failed or self._cancel.is_set() or not self._fallback:
                    self._fallback.clear()
                    self._cf_worker = None
                    return
                path, stamp = self._fallback.popitem(last=False)
            self._curseforge(path, stamp)

    def _batch(self, paths, fallback):
        jars = {}
        for path in paths:
            if self._cancel.is_set():
                return
            stamp = _stamp(path)
            if not stamp:
                continue
            cached = _cached(path)
            if cached and cached[0] == stamp:
                self._publish(path, stamp, cached[1])
                continue
            if self._mr_failed:
                fallback[path] = stamp
                continue
            try:
                jar = ident.read_identity(Path(path), stamp, metadata=False, cancel=self._cancel)
            except (OSError, ValueError, zipfile.BadZipFile):
                continue
            jars[path] = jar
        if not jars or self._cancel.wait(max(0., self._next_mr - time.monotonic())):
            return
        try:
            versions = api.fetch_modrinth_files([j.sha512 for j in jars.values()])
        except Exception:
            # 离线或限流后，该窗口不再重复敲同一平台。手动搜索不受影响。
            self._mr_failed = True
            versions = {}
        self._next_mr = time.monotonic() + .25
        for path, jar in jars.items():
            release = ident.modrinth_release(jar, versions.get(jar.sha512))
            if release:
                self._publish(path, jar.stamp, dict(release, source="modrinth"))
            else:
                fallback[path] = jar.stamp

    def _curseforge(self, path, stamp):
        # 沿用中转只允许单个指纹的约定。未配置、用户关闭或平台出错时不继续。
        if self._cancel.wait(max(0., self._next_cf - time.monotonic())):
            return
        try:
            if not api.curseforge_available():
                self._cf_failed = True
                return
        except Exception:
            self._cf_failed = True
            return
        try:
            jar = ident.read_identity(Path(path), stamp, with_fingerprint=True,
                                      metadata=False, cancel=self._cancel)
        except (OSError, ValueError, zipfile.BadZipFile):
            return
        if self._cancel.is_set():
            return
        try:
            hit = ident._curseforge_file(jar, cancel=self._cancel)
        except Exception:
            self._cf_failed = True
            return
        self._next_cf = time.monotonic() + 1.
        if hit:
            self._publish(path, stamp, hit)
