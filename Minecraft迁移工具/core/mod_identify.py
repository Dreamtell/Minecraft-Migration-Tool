"""模组卡片与联网搜索共用的文件识别。只读文件，版本匹配与最新构建查询分开。"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import difflib
from functools import lru_cache
import hashlib
import io
import os
from pathlib import Path
import re
import struct
import zipfile

from core import mod_search as api
from core.scanner import compare_versions, get_full_mod_metadata
from utils.i18n import tr, trp

try:
    from murmurhash2 import murmurhash2 as _murmur2
except (ImportError, OSError):
    _murmur2 = None


@dataclass(frozen=True)
class JarIdentity:
    sha512: str
    sha1: str
    size: int
    fingerprint: int | None
    modid: str
    name: str
    version: str
    declared_versions: tuple = ()
    stamp: tuple = ()


def meta_text(value):
    text = str(value or "").strip()
    return "" if text in ("?", "未知", "…") or "$" in text else text


def filename_query(filename):
    """只用文件名猜关键词，剥掉常见的版本、加载器后缀。"""
    stem = Path(filename).stem
    base = re.sub(r"[-_ ]?v?\d[\w.\-+]*$", "", stem).strip("-_ ")
    base = re.sub(r"[-_ .]+(?:mc|fabric|forge|neoforge|quilt|beta|alpha|release)$",
                  "", base, flags=re.I)
    return base or stem


def _stamp(stat):
    # Windows 上 stat 和 fstat 的 st_ctime 语义不同，同一文件也可能不等。
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


_CHUNK = 1024 * 1024
_WS = b"\t\n\r "


def _cf_fingerprint(stream, length, cancel=None):
    """CurseForge 使用去掉四种空白后的 MurmurHash2（32 位，seed=1）。"""
    stream.seek(0)
    mask, m = 0xffffffff, 0x5bd1e995
    h = (length ^ 1) & mask
    tail = b""
    # 后台无原生加速时用小块主动让出 GIL，不让纯 Python 循环独占一帧。
    step = _CHUNK if cancel is None else 8192
    for block in iter(lambda: stream.read(step), b""):
        if cancel is not None and cancel.wait(.0002):
            raise InterruptedError
        data = tail + block.translate(None, _WS)
        end = len(data) & ~3
        for (k,) in struct.iter_unpack("<I", memoryview(data)[:end]):
            k = k * m & mask
            k = (k ^ (k >> 24)) * m & mask
            h = (h * m & mask) ^ k
        tail = data[end:]
    if tail:
        h = (h ^ int.from_bytes(tail, "little")) * m & mask
    h = (h ^ (h >> 13)) * m & mask
    return h ^ (h >> 15)


@lru_cache(maxsize=32)
def _read_jar(path, stamp, with_fingerprint):
    return read_identity(path, stamp, with_fingerprint)


def read_identity(path, stamp, with_fingerprint=False, *, metadata=True, cancel=None):
    """卡片在扫描线程中已读元数据；静默核对只需摘要，不再逐个解包。"""
    sha512, sha1 = hashlib.sha512(), hashlib.sha1()
    # 原生库需要一段连续字节。大包或缺少扩展时用两遍流式处理，限制峰值内存。
    buffer = io.BytesIO() if with_fingerprint and _murmur2 and stamp[2] <= 64 * _CHUNK else None
    length = 0
    with path.open("rb") as f:
        if _stamp(os.fstat(f.fileno())) != stamp:
            raise OSError("JAR changed")
        if metadata:
            with zipfile.ZipFile(f) as archive:
                info = get_full_mod_metadata(path, _archive=archive)
        else:
            if not zipfile.is_zipfile(f):
                raise zipfile.BadZipFile
            info = {}
        f.seek(0)
        for block in iter(lambda: f.read(_CHUNK), b""):
            if cancel is not None and cancel.is_set():
                raise InterruptedError
            sha512.update(block)
            if with_fingerprint or metadata:
                sha1.update(block)
            if with_fingerprint:
                filtered = block.translate(None, _WS)
                if buffer is not None:
                    buffer.write(filtered)
                length += len(filtered)
        fingerprint = None
        if buffer is not None:
            fingerprint = _murmur2(buffer.getvalue(), 1)
        elif with_fingerprint:
            fingerprint = _cf_fingerprint(f, length, cancel)
        if _stamp(os.fstat(f.fileno())) != stamp or _stamp(path.stat()) != stamp:
            raise OSError("JAR changed")
    return JarIdentity(sha512.hexdigest(), sha1.hexdigest(), stamp[2], fingerprint,
                       meta_text(info.get("modid")), meta_text(info.get("name")),
                       meta_text(info.get("version")), info.get("declared_versions", ()), stamp)


def identify_jar(jar_path, *, with_fingerprint=False):
    if not jar_path:
        return None
    try:
        path = Path(jar_path).absolute()
        if path.suffix.lower() == ".jar" and path.is_file():
            return _read_jar(path, _stamp(path.stat()), with_fingerprint)
    except (OSError, ValueError, zipfile.BadZipFile):
        pass
    return None


def _file_text(value):
    return value if isinstance(value, str) else ""


def _file_labels(value):
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def modrinth_release(jar, version):
    """单查与批查共用校验。不能只相信回包字典的键或版本中的第一个附件。"""
    if not isinstance(version, dict) or not isinstance(version.get("files"), list):
        return None
    pid = version.get("project_id")
    if not all(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]+", value)
               for value in (pid, version.get("id"))):
        return None
    file = next((f for f in version["files"]
                 if isinstance(f, dict) and isinstance(f.get("hashes"), dict)
                 and f["hashes"].get("sha512") == jar.sha512 and f.get("size") == jar.size), None)
    if not file:
        return None
    return dict(project_id=pid, matched_file_id=version["id"],
                matched_filename=_file_text(file.get("filename")),
                matched_version=_file_text(version.get("version_number")),
                matched_loaders=_file_labels(version.get("loaders")),
                matched_games=_file_labels(version.get("game_versions")))


def _modrinth_file(jar):
    version = api._json_get("https://api.modrinth.com/v2/version_file/" + jar.sha512
                            + "?algorithm=sha512", timeout=6)
    release = modrinth_release(jar, version)
    if not release:
        return None
    pid = release["project_id"]
    try:
        project = api.fetch_modrinth_project(pid)
    except (OSError, RuntimeError, ValueError):
        # 文件记录已经确认项目和发布版本。项目详情暂时不可用时，点详情仍可重试。
        hit = api.modrinth_hit({"id": pid, "title": jar.name or pid})
    else:
        if project.get("id") != pid or project.get("project_type", "mod") != "mod":
            return None
        hit = api.modrinth_hit(project)
        hit["project_data"] = project
    hit.update(release)
    return hit


def _matches_cf(jar, file, pid):
    # 32 位指纹本身不足以证明文件相同，必须再核对平台记录的原始文件 SHA-1。
    return (isinstance(file, dict) and type(pid) is int and pid > 0
            and type(file.get("id")) is int and file["id"] > 0 and file.get("modId") == pid
            and file.get("gameId", api.CURSEFORGE_GAME_ID) == api.CURSEFORGE_GAME_ID
            and file.get("fileLength") == jar.size
            and isinstance(file.get("hashes"), list)
            and any(isinstance(h, dict) and h.get("algo") == 1
                    and str(h.get("value")).lower() == jar.sha1
                    for h in file["hashes"]))


def _cf_matched(hit, file):
    version = api.curseforge_file_version(file)
    hit.update(matched_file_id=file["id"], matched_filename=_file_text(file.get("fileName")),
               matched_version=version, matched_games=_file_labels(file.get("gameVersions")))
    return hit


def _curseforge_file(jar, *, cancel=None):
    reply = api._cf_get(f"/fingerprints/{api.CURSEFORGE_GAME_ID}", timeout=6,
                        payload={"fingerprints": [jar.fingerprint]})
    matches = {}
    for match in (reply.get("data") or {}).get("exactMatches") or []:
        file = match.get("file") if isinstance(match, dict) else None
        if not isinstance(file, dict) or file.get("fileFingerprint") != jar.fingerprint:
            continue
        pid = file.get("modId")
        if not _matches_cf(jar, file, pid):
            continue
        matches[pid, file["id"]] = match
    if len(matches) != 1 or (cancel is not None and cancel.is_set()):
        return None
    (pid, _), match = next(iter(matches.items()))
    # 中转仅为上游命中项附带项目资料，不开放任意 /mods/{id} 请求。
    project = match.get("project")
    if project is None and not api.curseforge_uses_proxy():
        project = api._cf_get(f"/mods/{pid}", timeout=6).get("data")
    if (isinstance(project, dict) and project.get("id") == pid
            and project.get("gameId") == api.CURSEFORGE_GAME_ID
            and project.get("classId") == api.CURSEFORGE_MOD_CLASS):
        return _cf_matched(api.curseforge_hit(project), match["file"])
    return None


def _norm(text):
    value = re.sub(r"[\(\[].*?[\)\]]", " ", meta_text(text).casefold())
    return re.sub(r"[\W_]+", " ", value).strip()


def _metadata_match(hit, jar):
    # 名称必须来自包内声明。文件名、删掉括号后的近似名称均不算元数据命中。
    return bool((jar.modid and jar.modid.casefold() == str(hit.get("slug") or "").casefold())
                or (jar.name and jar.name.casefold() == str(hit.get("title") or "").strip().casefold()))


def _source_results(source, jar, query, limit, mc_version, loader):
    if jar and (source == "modrinth" or jar.fingerprint is not None):
        try:
            hit = _modrinth_file(jar) if source == "modrinth" else _curseforge_file(jar)
            if hit:
                return [hit]
        except api.CurseForgeAccessError:
            raise
        except Exception:
            # 旧中转不支持、指纹未收录或临时故障时，保留文字搜索。
            pass

    options = dict(limit=limit, mc_version=mc_version, loader=loader)
    search = api.search_modrinth if source == "modrinth" else api.search_curseforge
    if source == "curseforge" and jar:
        options["include_files"] = True
    terms = [query]
    if jar:
        terms = [t for t in (jar.name, jar.modid, query) if t]
    rows, seen = [], set()
    for term in dict.fromkeys(terms):
        try:
            hits = search(term, **options)
        except Exception:
            if rows:
                break
            raise
        for hit in hits:
            pid = hit.get("project_id")
            if pid and pid in seen:
                continue
            seen.add(pid)
            if jar:
                # 旧中转没有指纹接口，仍可用搜索返回的文件哈希验证候选。
                if source == "curseforge":
                    for file in hit.pop("_files", []):
                        if _matches_cf(jar, file, pid):
                            return [_cf_matched(hit, file)]
                hit["metadata_match"] = _metadata_match(hit, jar)
            rows.append(hit)
        if not jar or any(r["metadata_match"] for r in rows):
            break
    if source == "curseforge" and jar and api.curseforge_uses_proxy():
        # 旧中转仅支持搜索和文件列表。指纹未命中时只补查最可信的一个项目。
        candidates = (r for r in rows if r.get("metadata_match"))
        best = max(candidates, key=lambda r: match_score(r, jar.modid, jar.name), default=None)
        pid = best and best.get("project_id")
        if isinstance(pid, int) and pid > 0:
            try:
                files = api._cf_get(f"/mods/{pid}/files", {"pageSize": 50}, timeout=6)
                for file in files.get("data") or []:
                    if _matches_cf(jar, file, pid):
                        return [_cf_matched(best, file)]
            except (OSError, RuntimeError, ValueError):
                pass  # 展示已找到的候选，不提升为精确匹配。
    return rows


def match_score(hit, modid, name):
    if hit.get("matched_file_id"):
        return 200
    mid, nm = _norm(modid), _norm(name)
    slug, title = _norm(hit.get("slug")), _norm(hit.get("title"))
    if hit.get("metadata_match"):
        return 120 if mid and slug == mid else 110
    if mid and slug == mid:
        return 100
    if nm and slug == nm:
        return 90
    return int(70 * max((difflib.SequenceMatcher(None, a, b).ratio()
                         for a in (mid, nm) for b in (slug, title) if a and b), default=0))


def match_label(hit):
    return {"exact": "精确匹配", "metadata": "元数据匹配", "possible": "疑似匹配"}.get(
        hit.get("match_kind"), "")


def match_summary(rows):
    exact = sum(r.get("match_kind") == "exact" for r in rows)
    if exact:
        return trp("本地 JAR 在 {0} 个平台精确匹配。", exact)
    if any(r.get("is_match") for r in rows):
        return tr("仅按模组信息或名称匹配，请核对项目。")
    return tr("未找到相似度足够的候选。")


def has_update(hit, latest, local):
    # 不拿同一页里仅名称相似的其他项目和本地版本比大小。
    if hit.get("match_kind") not in ("exact", "metadata"):
        return False
    installed = (api.normalize_online_version(hit.get("matched_version"))
                 or api.normalize_online_version(meta_text(local)))
    remote = api.normalize_online_version(latest)
    return bool(installed and remote and compare_versions(remote, installed) == 1)


def rank_results(results, modid, name, limit=8):
    """两个界面共用同一排序。只给每个平台的首选项加标记，不替用户选中。"""
    ranked = [dict(hit, score=match_score(hit, modid, name)) for hit in results]
    counts, rows = {}, []
    for hit in sorted(ranked, key=lambda r: -r["score"]):
        source = hit.get("source", "modrinth")
        count = counts.get(source, 0)
        if limit and count >= limit:
            continue
        counts[source] = count + 1
        hit["is_match"] = count == 0 and hit["score"] >= 20
        hit["match_kind"] = ("exact" if hit.get("matched_file_id") else
                             "metadata" if hit.get("metadata_match") and hit["is_match"] else
                             "possible" if hit["is_match"] else "")
        rows.append(hit)
    return rows


def search_projects(query, *, jar_path="", mc_version="", loader="", limit=8, progress=None):
    """在搜索工作线程调用。未指定路径时为普通关键词搜索，绝不读取或上传本地文件。"""
    sources = ["modrinth"]
    if api.curseforge_available():
        sources.append("curseforge")
    jar = identify_jar(jar_path, with_fingerprint="curseforge" in sources)
    by_source, errors = {}, []
    with ThreadPoolExecutor(max_workers=len(sources), thread_name_prefix="mod-search") as pool:
        tasks = {pool.submit(_source_results, source, jar, query, limit, mc_version, loader): source
                 for source in sources}
        for task in as_completed(tasks):
            source = tasks[task]
            label = "Modrinth" if source == "modrinth" else "CurseForge"
            try:
                rows = by_source[source] = task.result()
            except Exception as exc:
                errors.append(trp("{0}：{1}", label, exc))
                continue
            if (progress and rows and rows[0].get("matched_file_id")
                    and any(not t.done() for t in tasks)):
                hit = rows[0]
                name = "  ".join(filter(None, [hit["title"], hit.get("matched_version")]))
                progress(trp("{0} 已匹配 {1}，正在查询另一平台…", label, name))
    if len(errors) == len(sources):
        raise RuntimeError("；".join(errors))
    # 网络返回顺序不应改变同分项目的排列。文件在等待中被替换时也不能沿用旧结论。
    results = [hit for source in sources for hit in by_source.get(source, [])]
    if jar and jar.stamp:
        try:
            unchanged = _stamp(Path(jar_path).stat()) == jar.stamp
        except OSError:
            unchanged = False
        if not unchanged:
            raise RuntimeError(tr("本地 JAR 已变更，请重新搜索。"))
    if jar and jar.declared_versions:
        for hit in results:
            hit["declared_versions"] = jar.declared_versions
    ranked = rank_results(results, jar.modid if jar else "", jar.name if jar and jar.name else query, limit)
    return ranked, errors
