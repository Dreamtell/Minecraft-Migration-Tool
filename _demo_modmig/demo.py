# -*- coding: utf-8 -*-
"""模组跨版本迁移 —— 演示程序（独立单文件，只用标准库，不依赖产品代码）

用法：
    python demo.py                                     # 图形界面
    python demo.py --scan D:\\mods --target 1.20.1 --loader fabric   # 命令行输出
    python demo.py --selftest                          # 自检（造个假 jar，不联网）

原理（全部只读，不改任何文件）：
    1. 读 jar 内的 fabric.mod.json / META-INF/mods.toml / neoforge.mods.toml，
       拿到 modid 与版本（仓库里的 core/scanner.py 已有同类实现）
    2. 算文件 sha1，POST /v2/version_files         → 这是哪个项目的哪一版
    3. POST /v2/version_files/update               → 目标版本 + 加载器下该换哪一版
    4. 比对两个返回的 version id：可升级 / 已最新 / 无目标版本 / 未识别
"""

import hashlib
import io
import json
import os
import queue
import re
import struct
import sys
import threading
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zipfile

API = "https://api.modrinth.com/v2"
UA = "mctool-modmig-demo/0.1 (local demo, read-only)"
CHUNK = 100
LOADERS = ("fabric", "forge", "neoforge", "quilt")

STATUS_UPGRADE = "可升级"
STATUS_SAME = "已最新"
STATUS_NAME = "按名字匹配"
STATUS_NONE = "无目标版本"
STATUS_UNKNOWN = "未识别"
STATUS_ERROR = "读取失败"


# ---------------------------------------------------------------- 网络

def http_json(url, body=None, timeout=30):
    """带 UA、429 退避、网络抖动重试的 JSON 请求。"""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"User-Agent": UA}
    if data is not None:
        headers["Content-Type"] = "application/json"
    last = None
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, data=data, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
            return json.loads(raw.decode("utf-8")) if raw else {}
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                time.sleep(3 + 3 * attempt)
                last = exc
                continue
            raise
        except Exception as exc:                      # 超时、断流、DNS
            last = exc
            time.sleep(1 + attempt)
    raise last


def sha1_file(path):
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ---------------------------------------------------------------- 读 jar

_NAME_VER = re.compile(r"-(\d[\w.+-]*)\.jar$", re.I)


def _version_from_name(filename):
    m = _NAME_VER.search(filename)
    return m.group(1) if m else ""


def _first_mod_from_toml(zf, entry):
    """Forge / NeoForge 的 mods.toml：只取第一个 [[mods]] 表。"""
    text = zf.read(entry).decode("utf-8-sig", "ignore")
    data = tomllib.loads(text)
    mods = data.get("mods")
    if isinstance(mods, list):
        for mod in mods:
            if isinstance(mod, dict) and str(mod.get("modId", "")).strip():
                return str(mod.get("modId", "")), str(mod.get("version", "")), \
                       str(mod.get("displayName", ""))
    return "", "", ""


def read_mod(path):
    """读一个 jar，返回 dict：modid / version / loaders / display / error。

    注意：一个 jar 里可能同时有 fabric.mod.json 和 META-INF/mods.toml
    （双加载器发布、或 Forge 包里塞了 Fabric 元数据），所以这里收集**全部**
    命中的加载器，而不是只取第一个。
    """
    info = {"file": os.path.basename(path), "path": path,
            "modid": "", "version": "", "loader": "", "loaders": [],
            "display": "", "error": ""}
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            if "fabric.mod.json" in names:
                data = json.loads(zf.read("fabric.mod.json").decode("utf-8", "ignore"))
                info["loaders"].append("fabric")
                info["modid"] = info["modid"] or str(data.get("id", ""))
                info["version"] = info["version"] or str(data.get("version", ""))
                info["display"] = info["display"] or str(data.get("name", ""))
            if "quilt.mod.json" in names:
                data = json.loads(zf.read("quilt.mod.json").decode("utf-8", "ignore"))
                ql = data.get("quilt_loader") or {}
                info["loaders"].append("quilt")
                info["modid"] = info["modid"] or str(ql.get("id", ""))
                info["version"] = info["version"] or str(ql.get("version", ""))
            if "META-INF/neoforge.mods.toml" in names:
                mid, ver, disp = _first_mod_from_toml(zf, "META-INF/neoforge.mods.toml")
                info["loaders"].append("neoforge")
                info["modid"] = info["modid"] or mid
                info["version"] = info["version"] or ver
                info["display"] = info["display"] or disp
            if "META-INF/mods.toml" in names:
                mid, ver, disp = _first_mod_from_toml(zf, "META-INF/mods.toml")
                info["loaders"].append("forge")
                info["modid"] = info["modid"] or mid
                info["version"] = info["version"] or ver
                info["display"] = info["display"] or disp
    except Exception as exc:
        info["error"] = "%s: %s" % (type(exc).__name__, exc)
    if info["loaders"]:
        info["loader"] = info["loaders"][0]

    # 版本常写成 ${file.jarVersion} 之类的占位符，退回文件名里的版本号
    if not info["version"] or info["version"].startswith("${"):
        info["version"] = _version_from_name(info["file"]) or info["version"]
    if not info["modid"]:
        info["modid"] = _version_from_name(info["file"]) and info["file"].rsplit("-", 1)[0] or info["file"]
    return info


# ---------------------------------------------------------------- 分析

def _loader_of(meta, default):
    """这个 jar 按哪个加载器查：jar 声明了用户选的就用用户的，否则用它自己的。"""
    ls = meta.get("loaders") or []
    if default and default in ls:
        return default
    if ls:
        return ls[0]
    return default


def _chunks(seq, size):
    for i in range(0, len(seq), size):
        yield seq[i:i + size]


def _norm(text):
    """只留字母数字，用来宽松比较 slug / 标题 / modid。"""
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def _file_name(version):
    """版本对象里的文件名，比 version_number 更好认。"""
    files = version.get("files") or []
    if files:
        return files[0].get("filename", "")
    return version.get("version_number", "")


def _find_by_name(meta, target, loader):
    """哈希认不出时，按 modid / 显示名去 Modrinth 搜一次。

    只有 slug 或标题与 modid 完全对得上才认（避免把「Sodium」配到「Sodium Extra」），
    并且要求它确实有目标版本 + 加载器的构建。
    """
    loaders_q = urllib.parse.quote(json.dumps([loader]))
    target_q = urllib.parse.quote(json.dumps([target]))
    seen = set()
    for query in (meta["modid"], meta.get("display", "")):
        query = (query or "").strip()
        if len(query) < 3:
            continue
        try:
            found = http_json(API + "/search?" + urllib.parse.urlencode(
                {"query": query, "limit": 5}))
        except Exception:
            continue
        for hit in found.get("hits", [])[:5]:
            pid = hit.get("project_id", "")
            if not pid or pid in seen:
                continue
            seen.add(pid)
            slug_ok = _norm(hit.get("slug")) == _norm(meta["modid"])
            title_ok = _norm(hit.get("title")) == _norm(meta.get("display") or "")
            if not (slug_ok or title_ok):
                continue
            try:
                versions = http_json("%s/project/%s/version?loaders=%s&game_versions=%s"
                                     % (API, pid, loaders_q, target_q))
            except Exception:
                continue
            if versions:
                return {"project_id": pid, "version": versions[0], "query": query}
    return None


CF_API = "https://api.curseforge.com/v1"
CF_LOADER = {"forge": 1, "fabric": 4, "quilt": 5, "neoforge": 6}
WS_BYTES = b"\t\n\r "          # CurseForge 的指纹会先剥掉这些字节


def _murmur2(data, seed=1):
    """MurmurHash2 32 位。"""
    m, r = 0x5BD1E995, 24
    ln = len(data)
    h = (seed ^ ln) & 0xFFFFFFFF
    i = 0
    while ln - i >= 4:
        k = struct.unpack_from("<I", data, i)[0]
        k = (k * m) & 0xFFFFFFFF
        k ^= k >> r
        k = (k * m) & 0xFFFFFFFF
        h = (h * m) & 0xFFFFFFFF
        h ^= k
        i += 4
    rem = ln - i
    if rem == 3:
        h ^= data[i + 2] << 16
    if rem >= 2:
        h ^= data[i + 1] << 8
    if rem >= 1:
        h ^= data[i]
        h = (h * m) & 0xFFFFFFFF
    h ^= h >> 13
    h = (h * m) & 0xFFFFFFFF
    h ^= h >> 15
    return h


def cf_fingerprint(path):
    with open(path, "rb") as f:
        raw = f.read()
    return _murmur2(raw.translate(None, WS_BYTES), 1)


def cf_key():
    """Key 只在本机读，不打印、不落盘。"""
    key = os.environ.get("CURSEFORGE_API_KEY", "").strip()
    if key:
        return key
    try:
        with open(os.path.expanduser("~/.minecraft_migrate_secret.json"), encoding="utf-8") as f:
            return ((json.load(f) or {}).get("curseforge_api_key") or "").strip()
    except Exception:
        return ""


def _cf_get(url, key):
    req = urllib.request.Request(url, headers={"x-api-key": key, "Accept": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=60).read())


def cf_lookup(fingerprints, key):
    body = json.dumps({"fingerprints": fingerprints}).encode("utf-8")
    req = urllib.request.Request(CF_API + "/fingerprints", data=body, method="POST",
                                 headers={"x-api-key": key, "Content-Type": "application/json",
                                          "Accept": "application/json"})
    data = (json.loads(urllib.request.urlopen(req, timeout=60).read()) or {}).get("data") or {}
    out = {}
    for item in data.get("exactMatches") or []:
        f = item.get("file") or {}
        if f.get("fileFingerprint"):
            out[f["fileFingerprint"]] = f
    return out


def cf_target_file(mod_id, target, loader, key):
    loader_type = CF_LOADER.get(loader, 1)
    url = "%s/mods/%s/files?gameVersion=%s&modLoaderType=%d&pageSize=50" % (
        CF_API, mod_id, target, loader_type)
    files = (_cf_get(url, key) or {}).get("data") or []
    for f in files:
        if target in (f.get("gameVersions") or []):
            return f
    return files[0] if files else None


def analyse(paths, target, loader, on_progress=None, on_row=None, use_cf=True):
    """核心流程。on_progress(done, total, text) / on_row(result)。返回统计 dict。"""
    total = len(paths)
    metas = []
    for idx, path in enumerate(paths, 1):
        meta = read_mod(path)
        meta["sha1"] = ""
        if not meta["error"]:
            try:
                meta["sha1"] = sha1_file(path)
            except Exception as exc:
                meta["error"] = "hash: %s" % exc
        metas.append(meta)
        if on_progress:
            on_progress(idx, total, "读取 jar：%s" % meta["file"])

    known = {}                                        # sha1 -> 原始版本对象
    target_map = {}                                   # sha1 -> 目标版本对象
    by_hash = {m["sha1"]: m for m in metas if m["sha1"]}

    # 一个 mods 目录里可能同时有 Fabric 和 Forge 的模组（共用文件夹很常见），
    # 所以按每个 jar 自己声明的加载器分组查询，而不是整目录用同一个。
    groups = {}
    for meta in metas:
        if meta["sha1"]:
            groups.setdefault(_loader_of(meta, loader), []).append(meta["sha1"])

    for grp in sorted(groups):
        for chunk in _chunks(groups[grp], CHUNK):
            if on_progress:
                on_progress(total, total, "查询 Modrinth：%d 个 / %s" % (len(chunk), grp))
            known.update(http_json(API + "/version_files",
                                   {"hashes": chunk, "algorithm": "sha1"}))
            target_map.update(http_json(API + "/version_files/update",
                                        {"hashes": chunk, "algorithm": "sha1",
                                         "loaders": [grp], "game_versions": [target]}))

    # 哈希没认出来的，再按 modid / 名字找一次
    named = {}
    missing = [m for m in metas if not m["error"] and m["sha1"] not in known]
    for idx, meta in enumerate(missing, 1):
        if on_progress:
            on_progress(total, total, "按名字再找：%s（%d/%d）" % (meta["modid"], idx, len(missing)))
        try:
            hit = _find_by_name(meta, target, _loader_of(meta, loader))
        except Exception:
            hit = None
        if hit:
            named[meta["sha1"]] = hit

    # 还是认不出的，最后试 CurseForge 指纹
    cf_hit = {}
    key = cf_key() if use_cf else ""
    rest = [m for m in metas if not m["error"] and m["sha1"] not in known
            and m["sha1"] not in named]
    if key and rest:
        if on_progress:
            on_progress(total, total, "CurseForge 指纹比对：%d 个" % len(rest))
        try:
            fps = {m["sha1"]: cf_fingerprint(m["path"]) for m in rest}
            found = cf_lookup(list(fps.values()), key)
            for m in rest:
                f = found.get(fps[m["sha1"]])
                if not f:
                    continue
                tgt = cf_target_file(f.get("modId"), target,
                                     _loader_of(m, loader), key)
                cf_hit[m["sha1"]] = {"file": f, "target": tgt}
        except Exception as exc:
            if on_progress:
                on_progress(total, total, "CurseForge 请求失败：%s" % exc)

    stats = {STATUS_UPGRADE: 0, STATUS_SAME: 0, STATUS_NAME: 0,
             STATUS_NONE: 0, STATUS_UNKNOWN: 0, STATUS_ERROR: 0}
    for meta in metas:
        result = dict(meta)
        result["loader"] = _loader_of(meta, loader)
        h = meta["sha1"]
        if meta["error"]:
            result["status"] = STATUS_ERROR
        elif h not in known:
            hit = named.get(h)
            cf = cf_hit.get(h)
            if hit:
                ver = hit["version"]
                result["project_id"] = hit["project_id"]
                result["source"] = "名字"
                result["new_id"] = ver.get("id", "")
                result["new_name"] = _file_name(ver)
                result["download"] = (ver.get("files") or [{}])[0].get("url", "")
                result["status"] = STATUS_NAME
            elif cf:
                f = cf["file"]
                tgt = cf["target"]
                result["project_id"] = str(f.get("modId", ""))
                result["source"] = "CurseForge"
                if not tgt:
                    result["status"] = STATUS_NONE
                else:
                    result["new_id"] = str(tgt.get("id", ""))
                    result["new_name"] = tgt.get("fileName", "")
                    result["download"] = tgt.get("downloadUrl") or ""
                    result["status"] = (STATUS_SAME if tgt.get("id") == f.get("id")
                                        else STATUS_UPGRADE)
            else:
                result["status"] = STATUS_UNKNOWN
                result["project_id"] = ""
        else:
            cur = known[h]
            result["project_id"] = cur.get("project_id", "")
            result["source"] = "Modrinth"
            result["slug"] = ""
            result["cur_name"] = cur.get("version_number", "")
            if h not in target_map:
                result["status"] = STATUS_NONE
            else:
                new = target_map[h]
                result["new_id"] = new.get("id", "")
                result["new_name"] = _file_name(new)
                result["download"] = (new.get("files") or [{}])[0].get("url", "")
                result["status"] = (STATUS_SAME if new.get("id") == cur.get("id")
                                    else STATUS_UPGRADE)
        stats[result["status"]] = stats.get(result["status"], 0) + 1
        if on_row:
            on_row(result)
    return stats


# ---------------------------------------------------------------- 命令行

def _print_table(rows):
    width = max([len(r["file"]) for r in rows] + [10])
    fmt = "%-*s  %-8s  %-22s  %-14s  %-42s  %-10s  %s"
    print(fmt % (width, "文件", "加载器", "modid", "当前版本", "目标文件", "来源", "状态"))
    print("-" * (width + 110))
    for r in rows:
        print(fmt % (
            width, r["file"][:width], (r.get("loader") or "")[:8],
            (r.get("modid") or "")[:22],
            (r.get("version") or "")[:14], (r.get("new_name") or "")[:42],
            (r.get("source") or "")[:10], r["status"]))


def run_cli(scan, target, loader):
    if not os.path.isdir(scan):
        print("目录不存在：%s" % scan)
        return 2
    paths = sorted(os.path.join(scan, n) for n in os.listdir(scan)
                   if n.lower().endswith(".jar"))
    if not paths:
        print("这个目录里没有 .jar：%s" % scan)
        return 2
    print("扫描 %d 个 jar，目标 %s（每个 jar 按自己声明的加载器查，读不出的兜底 %s）\n"
          % (len(paths), target, loader))
    rows = []
    stats = analyse(paths, target, loader, on_row=rows.append)
    _print_table(rows)
    print("\n汇总：" + "  ".join("%s %d" % (k, v) for k, v in stats.items() if v))
    by_loader = {}
    for r in rows:
        key = r.get("loader") or "?"
        by_loader[key] = by_loader.get(key, 0) + 1
    if by_loader:
        print("加载器：" + "  ".join("%s %d" % (k, v) for k, v in sorted(by_loader.items())))
    return 0


# ---------------------------------------------------------------- 自检

def selftest():
    import tempfile
    tmp = tempfile.mkdtemp(prefix="modmig_selftest_")
    good = os.path.join(tmp, "somemod-1.19.2-4.1.jar")
    with zipfile.ZipFile(good, "w") as zf:
        zf.writestr("fabric.mod.json", json.dumps(
            {"id": "somemod", "version": "4.1", "name": "Some Mod"}, ensure_ascii=False))
    forge = os.path.join(tmp, "forgemod-1.19.2-2.0.jar")
    with zipfile.ZipFile(forge, "w") as zf:
        zf.writestr("META-INF/mods.toml",
                    'modLoader="javafml"\n[[mods]]\nmodId="forgemod"\nversion="2.0"\n'
                    'displayName="Forge Mod"\n')
    nope = os.path.join(tmp, "broken.jar")
    with open(nope, "wb") as fh:
        fh.write(b"not a zip")
    ok = True
    for path, want_id, want_loader in ((good, "somemod", "fabric"),
                                       (forge, "forgemod", "forge")):
        got = read_mod(path)
        print("%-28s modid=%-10s ver=%-6s loader=%s sha1=%s" % (
            got["file"], got["modid"], got["version"], got["loader"], sha1_file(path)[:8]))
        ok = ok and got["modid"] == want_id and got["loader"] == want_loader
    bad = read_mod(nope)
    print("%-28s error=%s" % (bad["file"], bad["error"] or "(无)"))
    ok = ok and bool(bad["error"])
    print("\n自检：%s" % ("通过" if ok else "失败"))
    return 0 if ok else 1


# ---------------------------------------------------------------- 图形界面

def _product_theme():
    """读产品配置里的主题；读不到就问 Windows。"""
    try:
        path = os.path.join(os.path.expanduser("~"), ".minecraft_migrate_config.json")
        with open(path, "r", encoding="utf-8") as fh:
            value = str(json.load(fh).get("theme", "")).lower()
        if "dark" in value or "深" in value:
            return "dark"
        if "light" in value or "浅" in value:
            return "light"
    except Exception:
        pass
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        light = winreg.QueryValueEx(key, "AppsUseLightTheme")[0]
        return "light" if light else "dark"
    except Exception:
        return "light"


TK_PALETTES = {
    "light": {
        "page": "#f4f6fa", "card": "#ffffff", "border": "#e2e7ef",
        "text": "#1a2029", "sub": "#6b7280", "accent": "#2f7fd1",
        "accent_fg": "#ffffff", "chip": "#f1f4f9", "track": "#e6ebf2",
        "sel": "#d7e7f8", "up": "#1a7f37", "same": "#5b6472",
        "warn": "#9a6700", "bad": "#cf222e", "hover": "#f6f9fd",
        "field": "#f8fafc",
    },
    "dark": {
        "page": "#12161c", "card": "#1a1f27", "border": "#2a3240",
        "text": "#e7ecf3", "sub": "#9aa5b4", "accent": "#4a9eff",
        "accent_fg": "#08131f", "chip": "#222a35", "track": "#242c38",
        "sel": "#24405e", "up": "#4ade80", "same": "#94a3b8",
        "warn": "#fbbf24", "bad": "#f87171", "hover": "#202733",
        "field": "#151a21",
    },
}


def run_gui(pre_scan="", pre_target="1.20.1", pre_loader="fabric", theme="auto"):
    import tkinter as tk
    from tkinter import filedialog, font as tkfont, messagebox, ttk

    palette = theme if theme in TK_PALETTES else _product_theme()
    pal = TK_PALETTES[palette]

    root = tk.Tk()
    root.title("模组跨版本迁移 · 演示")
    root.geometry("1120x700")
    root.minsize(900, 560)
    root.configure(bg=pal["page"])

    font = ("Microsoft YaHei UI", 9)
    bold = ("Microsoft YaHei UI", 9, "bold")
    title_font = ("Microsoft YaHei UI", 15, "bold")

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    style.configure("TProgressbar", troughcolor=pal["track"], background=pal["accent"],
                    bordercolor=pal["track"], lightcolor=pal["accent"],
                    darkcolor=pal["accent"], thickness=8)
    style.configure("Vertical.TScrollbar", background=pal["chip"], troughcolor=pal["page"],
                    bordercolor=pal["page"], arrowcolor=pal["sub"], width=10)
    style.configure("Treeview", background=pal["card"], fieldbackground=pal["card"],
                    foreground=pal["text"], borderwidth=0, rowheight=30, font=font,
                    bordercolor=pal["card"], lightcolor=pal["card"],
                    darkcolor=pal["card"])
    style.configure("Treeview.Heading", background=pal["chip"], foreground=pal["sub"],
                    relief="flat", borderwidth=0, font=bold, padding=(8, 7),
                    lightcolor=pal["chip"], darkcolor=pal["chip"])
    style.map("Treeview.Heading",
              background=[("active", pal["chip"]), ("!active", pal["chip"])],
              foreground=[("active", pal["sub"])],
              relief=[("active", "flat")])
    style.map("Treeview", background=[("selected", pal["sel"])],
              foreground=[("selected", pal["text"])])

    try:
        from PIL import Image, ImageDraw, ImageTk
    except Exception:                                  # 没装 Pillow 就退回方角
        Image = None

    def _round_image(w, h, radius, fill, outline, bg):
        """4 倍超采样再缩回去，圆角边缘才不会有锯齿。"""
        scale = 4
        im = Image.new("RGB", (w * scale, h * scale), bg)
        draw = ImageDraw.Draw(im)
        draw.rounded_rectangle([0, 0, w * scale - 1, h * scale - 1],
                               radius=radius * scale, fill=fill,
                               outline=outline, width=scale)
        im = im.resize((w, h), Image.LANCZOS)
        return ImageTk.PhotoImage(im)

    def card(parent, pad=14, radius=12, **pack):
        box = tk.Frame(parent, bg=pal["page"])
        if Image is None:
            inner = tk.Frame(box, bg=pal["card"])
            inner.pack(fill="both", expand=True, padx=pad, pady=pad)
            box.pack(**pack)
            return inner

        backdrop = tk.Label(box, bd=0, highlightthickness=0, bg=pal["page"])
        backdrop.place(x=0, y=0, relwidth=1, relheight=1)
        inner = tk.Frame(box, bg=pal["card"])
        inner.pack(fill="both", expand=True, padx=pad, pady=pad)
        state = {"job": None, "img": None}

        def redraw():
            w, h = box.winfo_width(), box.winfo_height()
            if w < 8 or h < 8:
                return
            state["img"] = _round_image(w, h, radius, pal["card"],
                                        pal["border"], pal["page"])
            backdrop.configure(image=state["img"])

        def schedule(_event=None):
            if state["job"]:
                box.after_cancel(state["job"])
            state["job"] = box.after(30, redraw)

        box.bind("<Configure>", schedule)
        box.pack(**pack)
        return inner

    def ease_out(k):
        return 1 - (1 - k) ** 3

    def _rgb(color):
        color = color.lstrip("#")
        return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))

    def _mix(a, b, k):
        ra, ga, ba = _rgb(a)
        rb, gb, bb = _rgb(b)
        return "#%02x%02x%02x" % (round(ra + (rb - ra) * k),
                                  round(ga + (gb - ga) * k),
                                  round(ba + (bb - ba) * k))

    def animate(ms, on_frame, step=16):
        """按真实时间推进的补间；on_frame 收 0..1（已缓动）。"""
        t0 = time.perf_counter()

        def tick():
            k = min(1.0, (time.perf_counter() - t0) * 1000.0 / max(1, ms))
            on_frame(ease_out(k))
            if k < 1.0:
                root.after(step, tick)

        tick()

    def _round_points(x1, y1, x2, y2, r):
        return [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
                x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
                x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]

    def pill(parent, text, bg=None, command=None, primary=False,
             padx=14, pady=5, fill=None, fg=None, radius=8):
        """画在 Canvas 上的圆角小按钮/标签：Tk 原生控件没有圆角。"""
        bg = bg or pal["card"]
        fill = fill or (pal["accent"] if primary else pal["card"])
        fg = fg or (pal["accent_fg"] if primary else pal["text"])
        font_use = bold if primary else font
        canvas = tk.Canvas(parent, bg=bg, highlightthickness=0, bd=0,
                           cursor="hand2" if command else "")
        state = {"text": text, "enabled": True, "k": 0.0, "job": None}
        hover_color = _mix(pal["accent"], "#ffffff", 0.10) if primary else pal["hover"]

        def draw():
            f = tkfont.Font(font=font_use)
            w = f.measure(state["text"]) + padx * 2
            h = f.metrics("linespace") + pady * 2
            canvas.configure(width=w, height=h)
            canvas.delete("all")
            base, ink = fill, fg
            if not state["enabled"]:
                base, ink = pal["chip"], pal["sub"]
            elif state["k"]:
                base = _mix(fill, hover_color, state["k"])
            canvas.create_polygon(
                _round_points(1, 1, w - 1, h - 1, radius), smooth=True,
                fill=base, outline=pal["border"] if not primary else base)
            canvas.create_text(w / 2 + 0.5, h / 2 + 0.5, text=state["text"],
                               fill=ink, font=font_use)

        def hover_to(target):
            if not command or not state["enabled"]:
                return
            start, t0 = state["k"], time.perf_counter()

            def tick():
                span = 120.0
                k = min(1.0, (time.perf_counter() - t0) * 1000.0 / span)
                state["k"] = start + (target - start) * (1 - (1 - k) ** 3)
                draw()
                if k < 1.0:
                    state["job"] = canvas.after(16, tick)
                else:
                    state["job"] = None

            if state["job"]:
                canvas.after_cancel(state["job"])
            tick()

        def on_enter(_e):
            hover_to(1.0)

        def on_leave(_e):
            hover_to(0.0)

        def on_click(_e):
            if command and state["enabled"]:
                command()

        def set_text(value):
            state["text"] = value
            draw()

        def set_enabled(value):
            state["enabled"] = bool(value)
            state["k"] = 0.0
            draw()

        canvas.set_text = set_text
        canvas.set_enabled = set_enabled
        canvas.bind("<Enter>", on_enter)
        canvas.bind("<Leave>", on_leave)
        canvas.bind("<Button-1>", on_click)
        draw()
        return canvas

    def label(parent, text, **kw):
        kw.setdefault("bg", pal["card"])
        kw.setdefault("fg", pal["text"])
        kw.setdefault("font", font)
        return tk.Label(parent, text=text, **kw)

    def round_entry(parent, textvar, chars=12, padx=10, pady=5):
        """圆角输入框：Canvas 画圆角底 + Entry 嵌在上面（Entry 自己不透明）。"""
        f = tkfont.Font(font=font)
        line = f.metrics("linespace")
        h = line + pady * 2
        canvas = tk.Canvas(parent, bg=pal["card"], highlightthickness=0, bd=0,
                           height=h, width=(f.measure("0") * chars + padx * 2
                                            if chars else 200))
        box = tk.Entry(canvas, textvariable=textvar, bg=pal["field"], fg=pal["text"],
                       insertbackground=pal["text"], relief="flat", bd=0,
                       highlightthickness=0, font=font)
        item = canvas.create_window(padx, pady, anchor="nw", window=box,
                                    width=max(40, f.measure("0") * chars),
                                    height=line)
        state = {"border": pal["border"]}

        def redraw(_event=None):
            w, hh = canvas.winfo_width(), canvas.winfo_height()
            canvas.delete("bg")
            canvas.create_polygon(
                _round_points(1, 1, w - 1, hh - 1, 8), smooth=True,
                fill=pal["field"], outline=state["border"], tags="bg")
            canvas.tag_lower("bg")
            canvas.itemconfigure(item, width=max(20, w - padx * 2))

        canvas.bind("<Configure>", redraw)
        box.bind("<FocusIn>", lambda _e: (state.update(border=pal["accent"]), redraw()))
        box.bind("<FocusOut>", lambda _e: (state.update(border=pal["border"]), redraw()))
        canvas.entry = box
        return canvas

    def entry(parent, textvar, **kw):
        return tk.Entry(parent, textvariable=textvar, bg=pal["card"], fg=pal["text"],
                        insertbackground=pal["text"], relief="flat", bd=0,
                        highlightthickness=1, highlightbackground=pal["border"],
                        highlightcolor=pal["accent"], font=font, **kw)

    def button(parent, text, command, primary=False):
        bg = pal["accent"] if primary else pal["card"]
        fg = pal["accent_fg"] if primary else pal["text"]
        active = pal["accent"] if primary else pal["hover"]
        btn = tk.Button(parent, text=text, command=command, bg=bg, fg=fg,
                        activebackground=active, activeforeground=fg,
                        relief="flat", bd=0, highlightthickness=1,
                        highlightbackground=pal["accent"] if primary else pal["border"],
                        font=bold if primary else font, cursor="hand2",
                        padx=14, pady=5 if not primary else 6)
        return btn

    # ---- 头部
    head = card(root, pad=16, fill="x", padx=16, pady=(14, 0))
    left = tk.Frame(head, bg=pal["card"])
    left.pack(side="left", anchor="w")
    label(left, "模组跨版本迁移", bg=pal["card"], fg=pal["text"],
          font=title_font).pack(anchor="w")
    label(left, "读 mods 目录 → 认模组 → 查目标版本。演示只读：不下载、不改动任何文件。",
          bg=pal["card"], fg=pal["sub"]).pack(anchor="w", pady=(3, 0))
    right = tk.Frame(head, bg=pal["card"])
    right.pack(side="right")
    chip = pill(right, "只读演示", bg=pal["card"], fill=pal["chip"],
                fg=pal["sub"], padx=12, pady=4)
    chip.pack(side="left", padx=(0, 8))

    # ---- 控制
    ctl = card(root, pad=14, fill="x", padx=16, pady=10)
    ctl.columnconfigure(1, weight=1)
    label(ctl, "mods 目录").grid(row=0, column=0, sticky="w")
    dir_var = tk.StringVar()
    guess = pre_scan or os.path.join(os.environ.get("APPDATA", ""), ".minecraft", "mods")
    if os.path.isdir(guess):
        dir_var.set(guess)
    dir_entry = round_entry(ctl, dir_var, chars=0)
    dir_entry.grid(row=0, column=1, sticky="ew", padx=(10, 8))

    def browse():
        path = filedialog.askdirectory(title="选择 mods 目录")
        if path:
            dir_var.set(os.path.normpath(path))

    pill(ctl, "浏览…", command=browse).grid(row=0, column=2, sticky="e")

    label(ctl, "目标版本").grid(row=1, column=0, sticky="w", pady=(10, 0))
    target_var = tk.StringVar(value=pre_target or "1.20.1")
    target_entry = round_entry(ctl, target_var, chars=12)
    target_entry.grid(row=1, column=1, sticky="w", padx=(10, 8), pady=(10, 0))

    label(ctl, "兜底加载器").grid(row=1, column=2, sticky="e", pady=(10, 0), padx=(0, 8))
    loader_var = tk.StringVar(value=pre_loader or "fabric")
    loader_box = tk.OptionMenu(ctl, loader_var, *LOADERS)
    loader_box.configure(bg=pal["card"], fg=pal["text"], activebackground=pal["hover"],
                         relief="flat", bd=0, highlightthickness=1,
                         highlightbackground=pal["border"], font=font, width=8)
    loader_box["menu"].configure(bg=pal["card"], fg=pal["text"], font=font,
                                 activebackground=pal["hover"])
    loader_box.grid(row=1, column=3, sticky="e", pady=(10, 0))
    ctl.columnconfigure(3, weight=0)

    run_cmd = {"fn": lambda: None}
    run_btn = pill(ctl, "开始分析", command=lambda: run_cmd["fn"](),
                   primary=True, padx=18, pady=6)
    run_btn.grid(row=1, column=4, sticky="e", padx=(12, 0), pady=(10, 0))

    # ---- 统计
    stats_row = tk.Frame(root, bg=pal["page"])
    stats_row.pack(fill="x", padx=16, pady=(2, 8))
    chips = {}
    for key, text in (("up", "可升级"), ("same", "已最新"),
                      ("warn", "需处理"), ("bad", "未识别")):
        box = pill(stats_row, "—  " + text, bg=pal["page"], fill=pal["chip"],
                   fg=pal["sub"], padx=10, pady=4)
        box.pack(side="left", padx=(0, 8))
        chips[key] = (box, text)

    def set_chip(key, value, animate_it=True):
        box, text = chips[key]
        if not animate_it:
            box.set_text("%s  %d" % (text, value))
            return
        animate(420, lambda k: box.set_text("%s  %d" % (text, int(round(value * k)))))

    # ---- 表格
    holder = card(root, pad=14, fill="both", expand=True,
                  padx=16, pady=(0, 10))
    cols = ("file", "loader", "modid", "cur", "arrow", "new", "src", "status")
    tree = ttk.Treeview(holder, columns=cols, show="headings", selectmode="browse")
    heads = {"file": ("文件", 230), "loader": ("加载器", 74),
             "modid": ("modid", 140), "cur": ("当前版本", 120),
             "arrow": ("→", 26), "new": ("目标文件", 240), "src": ("来源", 86),
             "status": ("状态", 110)}
    for key, (text, width) in heads.items():
        tree.heading(key, text=text)
        tree.column(key, width=width, anchor="w" if key != "arrow" else "center",
                    stretch=key in ("file", "new"))
    yscroll = ttk.Scrollbar(holder, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=yscroll.set)
    tree.pack(side="left", fill="both", expand=True)
    yscroll.pack(side="right", fill="y")

    for tag, color in (("up", pal["up"]), ("same", pal["same"]),
                       ("name", pal["warn"]), ("none", pal["warn"]),
                       ("unknown", pal["bad"])):
        tree.tag_configure(tag, foreground=color)

    empty = tk.Label(holder, text="选好 mods 目录，点「开始分析」", bg=pal["card"],
                     fg=pal["sub"], font=("Microsoft YaHei UI", 11))
    empty.place(relx=0.5, rely=0.45, anchor="center")

    # ---- 底栏
    foot = tk.Frame(root, bg=pal["page"])
    foot.pack(fill="x", padx=16, pady=(0, 12))
    bar = ttk.Progressbar(foot, mode="determinate", maximum=100)
    bar.pack(fill="x")
    bar_state = {"v": 0.0, "target": 0.0, "job": None}

    def bar_pump():
        cur, want = bar_state["v"], bar_state["target"]
        if abs(want - cur) < 0.2:
            bar_state["v"] = want
            bar["value"] = want
            bar_state["job"] = None
            return
        bar_state["v"] = cur + (want - cur) * 0.32
        bar["value"] = bar_state["v"]
        bar_state["job"] = root.after(16, bar_pump)

    def bar_set(target):
        bar_state["target"] = float(target)
        if not bar_state["job"]:
            bar_pump()
    status_row = tk.Frame(foot, bg=pal["page"])
    status_row.pack(fill="x", pady=(6, 0))
    status_var = tk.StringVar(value="选好目录，点「开始分析」。")
    tk.Label(status_row, textvariable=status_var, bg=pal["page"], fg=pal["sub"],
             font=font, anchor="w").pack(side="left")
    summary_var = tk.StringVar(value="")
    tk.Label(status_row, textvariable=summary_var, bg=pal["page"], fg=pal["sub"],
             font=font, anchor="e").pack(side="right")
    copy_fn = {"fn": lambda: None}
    copy_btn = pill(status_row, "复制清单", bg=pal["page"],
                    command=lambda: copy_fn["fn"]())
    copy_btn.pack(side="right", padx=(0, 10))

    rows_holder = {}
    ui_queue = queue.Queue()

    def copy_list():
        rows = rows_holder.get("rows", [])
        if not rows:
            return
        lines = ["文件\tmodid\t当前版本\t目标版本\t状态"]
        for r in rows:
            lines.append("\t".join([r["file"], r.get("modid", ""), r.get("version", ""),
                                    r.get("new_name", ""), r["status"]]))
        root.clipboard_clear()
        root.clipboard_append("\n".join(lines))
        status_var.set("清单已复制到剪贴板（可直接贴进表格）")

    copy_fn["fn"] = copy_list

    def pump():
        try:
            while True:
                kind, payload = ui_queue.get_nowait()
                if kind == "progress":
                    done, total, text = payload
                    bar_set((done / total * 100) if total else 0)
                    status_var.set(text)
                elif kind == "row":
                    r = payload
                    if empty.winfo_exists() and empty.winfo_ismapped():
                        empty.place_forget()
                    tag = {STATUS_UPGRADE: "up", STATUS_SAME: "same",
                           STATUS_NAME: "name", STATUS_NONE: "none",
                           STATUS_UNKNOWN: "unknown",
                           STATUS_ERROR: "unknown"}.get(r["status"], "")
                    tree.insert("", "end", values=(
                        r["file"], r.get("loader", ""), r.get("modid", ""),
                        r.get("cur_name") or r.get("version", ""), "→",
                        r.get("new_name", "") or "—", r.get("source", ""),
                        r["status"]), tags=(tag,))
                    rows_holder.setdefault("rows", []).append(r)
                elif kind == "done":
                    stats = payload
                    bar_set(100)
                    up = stats.get(STATUS_UPGRADE, 0)
                    same = stats.get(STATUS_SAME, 0)
                    warn = stats.get(STATUS_NAME, 0) + stats.get(STATUS_NONE, 0)
                    bad = stats.get(STATUS_UNKNOWN, 0) + stats.get(STATUS_ERROR, 0)
                    for key, value in (("up", up), ("same", same),
                                       ("warn", warn), ("bad", bad)):
                        set_chip(key, value)
                    loaders = {}
                    for r in rows_holder.get("rows", []):
                        loaders[r.get("loader") or "?"] = loaders.get(r.get("loader") or "?", 0) + 1
                    parts = "  ".join("%s %d" % (k, v) for k, v in sorted(loaders.items()))
                    summary_var.set("共 %d 个　｜　%s" % (sum(stats.values()), parts))
                    status_var.set("分析完成。演示只读——没有下载，也没有改动任何文件。")
                    run_btn.set_enabled(True)
                    run_btn.set_text("开始分析")
                elif kind == "error":
                    run_btn.set_enabled(True)
                    run_btn.set_text("开始分析")
                    status_var.set("出错了：%s" % payload)
                    messagebox.showerror("分析失败", payload)
        except queue.Empty:
            pass
        root.after(60, pump)

    def start():
        scan = dir_var.get().strip().strip('"')
        target = target_var.get().strip()
        loader = loader_var.get()
        if not os.path.isdir(scan):
            messagebox.showwarning("路径不对", "找不到这个目录：\n%s" % (scan or "(空)"))
            return
        if not re.fullmatch(r"\d+\.\d+(\.\d+)?", target):
            messagebox.showwarning("版本号", "目标版本写成 1.20.1 这样。")
            return
        paths = sorted(os.path.join(scan, n) for n in os.listdir(scan)
                       if n.lower().endswith(".jar"))
        if not paths:
            messagebox.showinfo("没有模组", "这个目录里没有 .jar 文件。")
            return

        tree.delete(*tree.get_children())
        rows_holder["rows"] = []
        summary_var.set("")
        status_var.set("扫描 %d 个 jar…" % len(paths))
        bar_state["v"] = bar_state["target"] = 0.0
        bar["value"] = 0
        for key, (_box, text) in chips.items():
            _box.set_text("—  " + text)
        empty.configure(text="正在分析，请稍候…")
        empty.place(relx=0.5, rely=0.45, anchor="center")
        run_btn.set_enabled(False)
        run_btn.set_text("分析中…")

        def worker():
            try:
                stats = analyse(
                    paths, target, loader,
                    on_progress=lambda d, t, s: ui_queue.put(("progress", (d, t, s))),
                    on_row=lambda r: ui_queue.put(("row", r)))
                ui_queue.put(("done", stats))
            except Exception as exc:
                ui_queue.put(("error", "%s: %s" % (type(exc).__name__, exc)))

        threading.Thread(target=worker, daemon=True).start()

    run_cmd["fn"] = start

    def open_project(_event):
        item = tree.focus()
        if not item:
            return
        idx = tree.index(item)
        rows = rows_holder.get("rows", [])
        if idx < len(rows) and rows[idx].get("project_id"):
            webbrowser.open("https://modrinth.com/project/%s" % rows[idx]["project_id"])

    tree.bind("<Double-1>", open_project)
    # 开窗淡入：Tk 只能整窗 alpha，但 220ms 足够把"啪一下出现"抹掉
    try:
        root.attributes("-alpha", 0.0)

        def _fade(_k):
            try:
                root.attributes("-alpha", 0.06 + 0.94 * _k)
            except tk.TclError:
                pass

        root.after(30, lambda: animate(220, _fade))
    except tk.TclError:
        pass
    if pre_scan:
        root.after(400, start)
    root.after(60, pump)
    root.mainloop()
    return 0


# ---------------------------------------------------------------- 入口

def _arg(argv, name, default=""):
    return argv[argv.index(name) + 1] if name in argv else default


def main(argv):
    if "--selftest" in argv:
        return selftest()
    scan = _arg(argv, "--scan")
    target = _arg(argv, "--target", "1.20.1")
    loader = _arg(argv, "--loader", "fabric")
    if scan and "--gui" not in argv:
        return run_cli(scan, target, loader)
    theme = _arg(argv, "--theme", "auto")
    return run_gui(scan, target, loader, theme)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
