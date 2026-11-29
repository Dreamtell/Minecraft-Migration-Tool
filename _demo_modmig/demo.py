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

def run_gui(pre_scan="", pre_target="1.20.1", pre_loader="fabric"):
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title("模组跨版本迁移 · 演示")
    root.geometry("980x640")
    root.minsize(760, 480)

    font = ("Microsoft YaHei UI", 9)
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        try:
            root.option_add("*%s" % name, font)
        except tk.TclError:
            pass
    style = ttk.Style(root)
    try:
        style.theme_use("vista")
    except tk.TclError:
        pass

    top = ttk.Frame(root, padding=(12, 10, 12, 4))
    top.pack(fill="x")

    ttk.Label(top, text="mods 目录").grid(row=0, column=0, sticky="w")
    dir_var = tk.StringVar()
    guess = pre_scan or os.path.join(os.environ.get("APPDATA", ""), ".minecraft", "mods")
    if os.path.isdir(guess):
        dir_var.set(guess)
    dir_entry = ttk.Entry(top, textvariable=dir_var)
    dir_entry.grid(row=0, column=1, sticky="ew", padx=(8, 6))

    def browse():
        path = filedialog.askdirectory(title="选择 mods 目录")
        if path:
            dir_var.set(path)

    ttk.Button(top, text="浏览…", command=browse, width=8).grid(row=0, column=2)

    ttk.Label(top, text="目标版本").grid(row=1, column=0, sticky="w", pady=(8, 0))
    target_var = tk.StringVar(value=pre_target or "1.20.1")
    ttk.Entry(top, textvariable=target_var, width=12).grid(
        row=1, column=1, sticky="w", padx=(8, 6), pady=(8, 0))

    ttk.Label(top, text="加载器").grid(row=1, column=2, sticky="e", pady=(8, 0))
    loader_var = tk.StringVar(value=pre_loader or "fabric")
    loader_box = ttk.Combobox(top, textvariable=loader_var, values=LOADERS,
                              state="readonly", width=10)
    loader_box.grid(row=1, column=3, sticky="w", padx=(6, 0), pady=(8, 0))

    run_btn = ttk.Button(top, text="开始分析", width=12)
    run_btn.grid(row=0, column=3, rowspan=1, sticky="e", padx=(10, 0))
    top.columnconfigure(1, weight=1)

    table_box = ttk.Frame(root, padding=(12, 4, 12, 0))
    table_box.pack(fill="both", expand=True)
    cols = ("file", "loader", "modid", "cur", "arrow", "new", "src", "status")
    tree = ttk.Treeview(table_box, columns=cols, show="headings", selectmode="browse")
    heads = {"file": ("文件", 230), "loader": ("加载器", 70),
             "modid": ("modid", 130), "cur": ("当前版本", 120),
             "arrow": ("", 24), "new": ("目标文件", 230), "src": ("来源", 80),
             "status": ("状态", 100)}
    for key, (text, width) in heads.items():
        tree.heading(key, text=text)
        tree.column(key, width=width, anchor="w" if key != "arrow" else "center",
                    stretch=key in ("file", "new"))
    yscroll = ttk.Scrollbar(table_box, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=yscroll.set)
    tree.pack(side="left", fill="both", expand=True)
    yscroll.pack(side="right", fill="y")

    bar_box = ttk.Frame(root, padding=(12, 8, 12, 0))
    bar_box.pack(fill="x")
    bar = ttk.Progressbar(bar_box, mode="determinate", maximum=100)
    bar.pack(fill="x")
    status_var = tk.StringVar(value="选好目录，点「开始分析」。演示只读：不下载、不改文件。")
    ttk.Label(bar_box, textvariable=status_var, anchor="w").pack(fill="x", pady=(3, 0))

    tree.tag_configure("up", foreground="#1a7f37")
    tree.tag_configure("same", foreground="#57606a")
    tree.tag_configure("name", foreground="#9a6700")
    tree.tag_configure("none", foreground="#9a6700")
    tree.tag_configure("unknown", foreground="#cf222e")

    bottom = ttk.Frame(root, padding=(12, 8, 12, 10))
    bottom.pack(fill="x")
    summary_var = tk.StringVar(value="")
    ttk.Label(bottom, textvariable=summary_var, anchor="w").pack(side="left")
    rows_holder = {}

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

    ttk.Button(bottom, text="复制清单", command=copy_list, width=10).pack(side="right")
    ttk.Label(bottom, text="双击一行打开 Modrinth 项目页",
              foreground="#57606a").pack(side="right", padx=(0, 12))

    ui_queue = queue.Queue()

    def pump():
        try:
            while True:
                kind, payload = ui_queue.get_nowait()
                if kind == "progress":
                    done, total, text = payload
                    bar["value"] = (done / total * 100) if total else 0
                    status_var.set(text)
                elif kind == "row":
                    r = payload
                    tag = {STATUS_UPGRADE: "up", STATUS_SAME: "same", STATUS_NAME: "name",
                           STATUS_NONE: "none", STATUS_UNKNOWN: "unknown",
                           STATUS_ERROR: "unknown"}.get(r["status"], "")
                    tree.insert("", "end", values=(r["file"],
                                                   r.get("loader", ""),
                                                   r.get("modid", ""),
                                                   r.get("cur_name") or r.get("version", ""),
                                                   "→", r.get("new_name", ""),
                                                   r.get("source", ""), r["status"]),
                                tags=(tag,))
                    rows_holder.setdefault("rows", []).append(r)
                elif kind == "done":
                    stats = payload
                    bar["value"] = 100
                    summary_var.set("共 %d 个：" % sum(stats.values()) +
                                    "  ".join("%s %d" % (k, v) for k, v in stats.items() if v))
                    status_var.set("分析完成。演示只读——没有下载，也没有改动任何文件。")
                    run_btn.configure(state="normal")
                elif kind == "error":
                    run_btn.configure(state="normal")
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
        run_btn.configure(state="disabled")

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

    run_btn.configure(command=start)

    def open_project(_event):
        item = tree.focus()
        if not item:
            return
        idx = tree.index(item)
        rows = rows_holder.get("rows", [])
        if idx < len(rows) and rows[idx].get("project_id"):
            webbrowser.open("https://modrinth.com/project/%s" % rows[idx]["project_id"])

    tree.bind("<Double-1>", open_project)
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
    return run_gui(scan, target, loader)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
