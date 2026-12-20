"""崩溃诊断的独立进程入口与进程内回退共用同一分析流程。"""

import json
import sys
from pathlib import Path


def run_analysis_payload(instance_dir="", language=None, custom_files=None):
    """执行一次完整的崩溃日志收集、模组扫描、快照差分与规则分析，返回纯 JSON 友好字典。

    供独立子进程入口（`run_analysis_subprocess_cli`）和进程内回退路径共用。
    """
    from core.crash_analyser import (
        analyse,
        build_overview_plain,
        collect_custom_logs,
        diff_and_update,
        explain_finding,
        from_instance_dir,
        from_logs,
        infer_instance_dir,
        load_mods,
        skipped_rules,
    )

    inst = str(instance_dir or "").strip()
    custom = [str(p) for p in (custom_files or ()) if str(p or "").strip()]
    if not language:
        from utils import i18n
        language = i18n.language()
    lang = language
    extra_logs = collect_custom_logs(custom) if custom else []

    # 反推实际用于加载 mods 与写快照的实例目录：
    # 若主路径本身是实例目录（含 mods/），用它；若是 crash-reports 或自选文件，
    # 向上反推父级是否存在 mods/，没有就纯按日志分析（不强行写快照）。
    mod_root = None
    if inst:
        p = Path(inst)
        if p.is_dir() and ((p / "mods").is_dir() or (p / ".minecraft" / "mods").is_dir()):
            mod_root = p / ".minecraft" if (not (p / "mods").is_dir() and (p / ".minecraft" / "mods").is_dir()) else p
        else:
            mod_root = infer_instance_dir([p])
    if mod_root is None and custom:
        mod_root = infer_instance_dir(custom)

    jar_health = {}
    mods = load_mods(mod_root, jar_health=jar_health) if mod_root is not None else []
    if inst:
        p = Path(inst)
        if p.is_dir():
            ctx = from_instance_dir(p, mods=mods, extra_logs=extra_logs)
            # 主路径直接指 crash-reports/logs 等子目录但反推出了实例根，修正 instance_dir 供规则找 mods_folder
            if mod_root is not None and ctx.instance_dir != mod_root:
                ctx.instance_dir = mod_root
        else:
            # 主路径框里直接填了单个日志文件路径
            single = collect_custom_logs([p])
            ctx = from_logs(single + extra_logs, instance_dir=mod_root, mods=mods)
    else:
        ctx = from_logs(extra_logs, instance_dir=mod_root, mods=mods)

    # 只在存在真实实例目录（有 mods/）时写快照差分，避免给临时散装日志目录写无意义快照
    if mod_root is not None:
        ctx.jar_health = jar_health
        ctx.mod_diff = diff_and_update(mod_root, mods)

    findings = analyse(ctx.logs, ctx, language=lang)
    items = []
    for finding in findings:
        names = []
        for log in finding.logs:
            name = getattr(log, "file_name", None) or Path(log.path).name
            if name not in names:
                names.append(name)
        plain = explain_finding(finding.reason_name, finding.message, language=lang)
        items.append({
            "title": finding.reason_name,
            "message": finding.message,
            "plain_title": plain.title,
            "plain_message": plain.to_rich_html(language=lang),
            "priority": finding.priority,
            "logs": names,
            "actions": [dict(a) for a in (finding.actions or [])],
        })
    overview_plain = build_overview_plain(items, language=lang) if items else None
    env_info = {
        "mc_version": ctx.minecraft_version or "",
        "loader": ctx.loader or "",
        "loader_version": ctx.loader_version or "",
        "java_version": ctx.java_version or "",
        "renderer": ctx.renderer or "",
        "mods_count": len(mods),
        "mod_root": str(mod_root) if mod_root is not None else "",
    }
    return {
        "logs": len(ctx.logs),
        "findings": items,
        "overview_plain": overview_plain,
        "skipped": len(skipped_rules()),
        "language": lang,
        "env": env_info,
    }


def run_analysis_subprocess_cli():
    """独立子进程 CLI 入口：stdin 读 JSON 参数，stdout 写 JSON 结果（零 Qt/Tk 依赖）。"""
    try:
        raw = sys.stdin.buffer.read()
        req = json.loads(raw.decode("utf-8") or "{}")
        payload = run_analysis_payload(
            instance_dir=req.get("instance_dir", ""),
            language=req.get("language") or None,
            custom_files=req.get("custom_files") or (),
        )
        out = json.dumps({"ok": True, "payload": payload}, ensure_ascii=False).encode("utf-8")
        sys.stdout.buffer.write(out)
        sys.stdout.buffer.flush()
        return 0
    except Exception as exc:
        err = json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False).encode("utf-8")
        try:
            sys.stdout.buffer.write(err)
            sys.stdout.buffer.flush()
        except Exception:
            pass
        return 1
