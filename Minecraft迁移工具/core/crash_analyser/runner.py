"""崩溃诊断的独立进程入口与进程内回退共用同一分析流程。"""

import json
import sys


def _classify_findings(findings, primary):
    """同一异常链只在总览列一次；保留外层入口和旁证，方便追溯。"""
    wrappers = {"FabricModEntrypointError", "ModEventBusError"}
    direct = [f for f in findings if f.logs and f.priority >= 0 and f.reason_name not in wrappers]
    primary_hit = primary is not None and any(primary in f.logs for f in findings)
    direct_ids = {id(log) for f in direct for log in f.logs}

    def kind(f):
        if not f.logs:
            return "health"
        if f.priority < 0:
            return "summary"
        if primary_hit and primary not in f.logs:
            return "context"
        if f.reason_name in wrappers and any(id(log) in direct_ids for log in f.logs):
            return "context"
        return "rule"

    return [(finding, kind(finding)) for finding in findings]


def _finding_rank(item):
    # 仅有结构化报告、没有专门规则时，仍先展示报告，再给同一时间的日志旁证。
    order = {"rule": 0, "summary": 1, "context": 2, "health": 3}
    # 部分原版强特征规则的默认分值是 0，避免它们排到一般性警告之后。
    critical = {"OutOfMemoryError", "DiskSpaceEnded", "UnsupportedClassVersion", "MissingUnsupportedDependencies"}
    finding, kind = item
    score = 1000 if finding.reason_name in critical else finding.priority
    return order[kind], -score


def run_analysis_payload(instance_dir="", language=None, custom_files=None):
    """执行一次完整的崩溃日志收集、模组扫描、快照差分与规则分析，返回纯 JSON 友好字典。

    供独立子进程入口（`run_analysis_subprocess_cli`）和进程内回退路径共用。
    """
    from core.crash_analyser import (
        analyse,
        build_overview_plain,
        diff_and_update,
        explain_finding,
        from_logs,
        infer_instance_dir,
        load_mods,
        select_logs,
        skipped_rules,
    )

    from .evidence import collect_evidence

    inst = str(instance_dir or "").strip()
    custom = [str(p) for p in (custom_files or ()) if str(p or "").strip()]
    if not language:
        from utils import i18n
        language = i18n.language()
    lang = language
    selected = select_logs(inst, custom)
    # 优先使用手选文件所属的实例，避免把预填路径的模组归到另一个整合包。
    inputs = custom or ([inst] if inst else [])
    roots = {infer_instance_dir([path]) for path in inputs}
    mod_root = next(iter(roots)) if len(roots) == 1 else None
    jar_health = {}
    mods = load_mods(mod_root, jar_health=jar_health) if mod_root is not None else []
    # 同一实例只做一次模组差分。多来源不能让第一份日志的版本、规则互斥或摘要
    # 去重影响另一份日志；一份目录中的主报告和旁证则必须一起分析。
    mod_diff = diff_and_update(mod_root, mods) if mod_root is not None else None
    sources = {log.path: source for log, source in zip(selected.logs, selected.sources)}
    groups = {}
    for log in selected.failure_logs or selected.logs:
        groups.setdefault(sources[log.path]["input"], []).append(log)

    contexts, classified = [], []
    for group in groups.values() or [[]]:
        # 全部正常停止时也要逐组推断环境，不能用 A 的游戏版本搭配 B 的 Java。
        ctx = from_logs(group, instance_dir=mod_root, mods=mods, evidence_order=True)
        ctx.jar_health, ctx.mod_diff = jar_health, mod_diff
        logs = []
        for log in group:
            source = sources[log.path]
            if source["normal_stop"]:
                continue
            if source["reason"] != "manual" and log.reader.focus_failure():
                source["focused"] = True
            logs.append(log)
        findings = analyse(logs, ctx, language=lang, include_static=not contexts and len(roots) <= 1)
        primary = None
        if group and sources[group[0].path]["reason"] in ("report", "referenced"):
            primary = group[0]
        classified.extend(_classify_findings(findings, primary))
        contexts.append(ctx)

    classified.sort(key=_finding_rank)
    excerpts, references = collect_evidence(selected.logs, (f for f, _ in classified))
    items = []
    for (finding, kind), refs in zip(classified, references):
        # 卡片与复制报告仍沿用主结论。详情切换来源时不能把 A 的模组和建议套给 B。
        for log, ref in zip(finding.logs, refs):
            alternative = finding.other_messages.get(log.path)
            if alternative is not None:
                other = explain_finding(finding.reason_name, alternative, language=lang)
                ref.update(message=alternative, plain_message=other.to_rich_html(language=lang),
                           plain_title=other.title)
        evidence = [sources[log.path] for log in finding.logs]
        names = [source.get("label", source["name"]) for source in evidence]
        plain = explain_finding(finding.reason_name, finding.message, language=lang)
        items.append({
            "title": finding.reason_name,
            "message": finding.message,
            "plain_title": plain.title,
            "plain_message": plain.to_rich_html(language=lang),
            "priority": finding.priority,
            "kind": kind,
            "rule_type": finding.rule_type,
            "evidence": refs,
            "logs": names,
            "input": evidence[0]["input"] if evidence else None,
            "actions": [dict(a) for a in (finding.actions or [])],
        })
    overview_plain = build_overview_plain(items, language=lang) if items else None

    def common(field):
        # 全局环境栏只列各次运行一致的字段，避免拼出一套并不存在的配置。
        values = {getattr(ctx, field) or "" for ctx in contexts}
        return values.pop() if len(values) == 1 else ""

    env_info = {
        "mc_version": common("minecraft_version"),
        "loader": common("loader"),
        "loader_version": common("loader_version") if common("loader") else "",
        "java_version": common("java_version"),
        "renderer": common("renderer"),
        "mods_count": len(mods),
        "mod_root": str(mod_root) if mod_root is not None else "",
    }
    return {
        "logs": len(selected.logs),
        "selection": selected.payload(),
        "excerpts": excerpts,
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
