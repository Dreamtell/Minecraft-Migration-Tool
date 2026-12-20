# -*- coding: utf-8 -*-
"""本地多 agent 工作声明板（跨客户端通用、零依赖、每人一文件）。

用途：
    当多个独立会话 / agent（Antigravity、Claude Code、Codex 等）共用同一个工作区时，
    每个 agent 在 `.agent_board/<agent_id>.json` 里声明自己正在做什么、占用了哪些文件、
    以及想转告同伴的便签。每人只写自己的文件，互不覆盖；该目录已进 `.gitignore`，不入库。

常用命令（仓库根目录）：
    python tools/agent_board.py status
    python tools/agent_board.py claim <id> -t "任务简介" -f 文件1 目录/
    python tools/agent_board.py add-files <id> 新文件1 新文件2
    python tools/agent_board.py drop-files <id> 已改完文件
    python tools/agent_board.py check --as <id> 准备改的文件
    python tools/agent_board.py note <id> "给同伴的留言" --to 对方id
    python tools/agent_board.py ping <id> -s paused --note "等用户确认"
    python tools/agent_board.py done <id> --note "已完成并跑过测试"
    python tools/agent_board.py prune
"""

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BOARD_DIR = REPO_ROOT / ".agent_board"
DEFAULT_STALE_MINUTES = 45
MAX_NOTES_PER_AGENT = 30
ACTIVE_STATUSES = ("working", "paused", "blocked")
ALL_STATUSES = ("working", "paused", "blocked", "done")


def _safe_stdio():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass


def _now() -> datetime.datetime:
    return datetime.datetime.now().astimezone()


def _iso(dt: datetime.datetime) -> str:
    return dt.replace(microsecond=0).isoformat()


def _parse_iso(raw: str):
    if not raw:
        return None
    try:
        dt = datetime.datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.astimezone()
        return dt
    except ValueError:
        return None


def _age_minutes(iso_text: str, now: datetime.datetime) -> float:
    dt = _parse_iso(iso_text)
    if dt is None:
        return 1e9
    return max(0.0, (now - dt).total_seconds() / 60.0)


def _fmt_age(minutes: float) -> str:
    if minutes >= 1e8:
        return "unknown"
    if minutes < 1.0:
        return "%ds" % int(round(minutes * 60))
    if minutes < 60.0:
        return "%dm" % int(minutes)
    hours = int(minutes // 60)
    mins = int(minutes % 60)
    return "%dh%02dm" % (hours, mins)


def _sanitize_id(agent_id: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", agent_id.strip())
    if not cleaned or cleaned in (".", ".."):
        raise ValueError("无效的 agent 标识: %r" % (agent_id,))
    return cleaned


def _resolve_board_dir(cli_dir: str | None) -> Path:
    if cli_dir:
        return Path(cli_dir).resolve()
    env = os.environ.get("MCTOOL_AGENT_BOARD", "").strip()
    if env:
        return Path(env).resolve()
    return DEFAULT_BOARD_DIR


def normalize_scope(raw: str, repo_root: Path = REPO_ROOT) -> str:
    """将文件或目录声明规范化为相对仓库根的 POSIX 路径（目录保留末尾 `/`）。"""
    text = raw.strip().strip('"').strip("'")
    if not text:
        return ""
    is_dir_hint = text.endswith("/") or text.endswith("\\")
    p = Path(text)
    try:
        if p.is_absolute():
            rel = p.resolve().relative_to(repo_root.resolve())
            norm = rel.as_posix()
        else:
            norm = Path(text.replace("\\", "/")).as_posix()
    except ValueError:
        norm = text.replace("\\", "/")

    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.rstrip("/")
    if not norm or norm == ".":
        return "./"

    if is_dir_hint:
        return norm + "/"
    candidate = repo_root / norm
    if candidate.exists() and candidate.is_dir():
        return norm + "/"
    return norm


def scopes_overlap(a: str, b: str, *, case_insensitive: bool = (os.name == "nt")) -> bool:
    """判断两个声明路径/目录前缀是否重叠。"""
    if not a or not b:
        return False
    na = a.lower() if case_insensitive else a
    nb = b.lower() if case_insensitive else b
    if na == "./" or nb == "./":
        return True
    if na == nb:
        return True
    if na.endswith("/") and nb.startswith(na):
        return True
    if nb.endswith("/") and na.startswith(nb):
        return True
    # 一方没带末尾斜杠、另一方在其下级路径（例如旧记录或不存在的目录）
    if not na.endswith("/") and nb.startswith(na + "/"):
        return True
    if not nb.endswith("/") and na.startswith(nb + "/"):
        return True
    return False


def _record_path(board_dir: Path, agent_id: str) -> Path:
    return board_dir / ("%s.json" % _sanitize_id(agent_id))


def _atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def load_all_records(board_dir: Path) -> list[dict]:
    if not board_dir.exists():
        return []
    records = []
    for p in sorted(board_dir.glob("*.json")):
        if p.name.startswith(".tmp_"):
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(data, dict) and data.get("agent"):
            data["_file"] = p.name
            records.append(data)
    return records


def load_record(board_dir: Path, agent_id: str) -> dict | None:
    p = _record_path(board_dir, agent_id)
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def is_active_record(rec: dict, now: datetime.datetime, stale_min: float) -> bool:
    if rec.get("status") not in ACTIVE_STATUSES:
        return False
    return _age_minutes(rec.get("heartbeat", ""), now) <= stale_min


def find_conflicts(
    records: list[dict],
    target_scopes: list[str],
    *,
    self_agent: str | None = None,
    now: datetime.datetime | None = None,
    stale_min: float = DEFAULT_STALE_MINUTES,
) -> list[dict]:
    """查找与 target_scopes 重叠的其它活跃（未过期）agent 声明。"""
    now = now or _now()
    self_key = _sanitize_id(self_agent) if self_agent else None
    conflicts = []
    for rec in records:
        rec_id = _sanitize_id(str(rec.get("agent", "")))
        if self_key and rec_id == self_key:
            continue
        if not is_active_record(rec, now, stale_min):
            continue
        peer_files = rec.get("files") or []
        for want in target_scopes:
            for owned in peer_files:
                if scopes_overlap(want, owned):
                    conflicts.append({
                        "agent": rec.get("agent"),
                        "status": rec.get("status"),
                        "task": rec.get("task", ""),
                        "want": want,
                        "owned": owned,
                        "heartbeat": rec.get("heartbeat", ""),
                    })
    return conflicts


def _current_branch(repo_root: Path = REPO_ROOT) -> str:
    try:
        out = subprocess.check_output(
            ["git", "branch", "--show-current"],
            cwd=str(repo_root),
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        return out.decode("utf-8", errors="replace").strip()
    except Exception:
        return ""


def _git_dirty_files(repo_root: Path = REPO_ROOT) -> list[tuple[str, str]]:
    """返回 [(状态码, 规范路径), ...]，处理含中文路径的 git -z 输出。"""
    try:
        out = subprocess.check_output(
            ["git", "-c", "core.quotepath=false", "status", "--porcelain", "-z"],
            cwd=str(repo_root),
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
    except Exception:
        return []
    entries = out.decode("utf-8", errors="replace").split("\0")
    result = []
    i = 0
    while i < len(entries):
        item = entries[i]
        i += 1
        if len(item) < 4:
            continue
        code = item[:2].strip() or "?"
        path = item[3:]
        # 重命名条目在 -z 下紧跟旧路径，跳过第二项
        if "R" in item[:2] or "C" in item[:2]:
            i += 1
        norm = normalize_scope(path, repo_root=repo_root)
        if norm:
            result.append((code, norm))
    return result


def _dedup_scopes(scopes: list[str], repo_root: Path = REPO_ROOT) -> list[str]:
    out = []
    seen = set()
    for raw in scopes:
        norm = normalize_scope(raw, repo_root=repo_root)
        if not norm:
            continue
        key = norm.lower() if os.name == "nt" else norm
        if key not in seen:
            seen.add(key)
            out.append(norm)
    return out


def _append_note(rec: dict, text: str, now_iso: str, to_agent: str = "") -> None:
    notes = list(rec.get("notes") or [])
    entry = {"at": now_iso, "text": text.strip()}
    if to_agent:
        entry["to"] = to_agent.strip()
    notes.append(entry)
    rec["notes"] = notes[-MAX_NOTES_PER_AGENT:]


def _print_conflicts(conflicts: list[dict]) -> None:
    print("[CONFLICT] 发现文件/目录认领冲突，请先协调或换文件再动：")
    for c in conflicts:
        print(
            "  - 请求: %s  <->  已被 %s (%s) 认领: %s  [任务: %s]"
            % (c["want"], c["agent"], c["status"], c["owned"], c["task"])
        )


def cmd_claim(args, board_dir: Path, repo_root: Path) -> int:
    now = _now()
    now_iso = _iso(now)
    agent_id = _sanitize_id(args.agent)
    existing = load_record(board_dir, agent_id) or {}

    if args.files is not None:
        files = _dedup_scopes(args.files, repo_root=repo_root)
    else:
        files = list(existing.get("files") or [])

    records = load_all_records(board_dir)
    if files and not args.force:
        conflicts = find_conflicts(
            records, files, self_agent=agent_id, now=now, stale_min=args.stale_min
        )
        if conflicts:
            _print_conflicts(conflicts)
            return 1

    rec = {
        "agent": agent_id,
        "status": args.status,
        "branch": args.branch or _current_branch(repo_root) or existing.get("branch", ""),
        "task": args.task if args.task is not None else existing.get("task", ""),
        "files": files,
        "started_at": existing.get("started_at") or now_iso,
        "heartbeat": now_iso,
        "notes": list(existing.get("notes") or []),
    }
    if args.note:
        _append_note(rec, args.note, now_iso, to_agent=args.to or "")

    _atomic_write_json(_record_path(board_dir, agent_id), rec)
    print(
        "[OK] 已声明 %s [%s] | 任务: %s | 范围(%d): %s"
        % (
            agent_id,
            rec["status"],
            rec["task"] or "(未填)",
            len(files),
            ", ".join(files) if files else "(暂未锁定文件)",
        )
    )
    return 0


def cmd_add_files(args, board_dir: Path, repo_root: Path) -> int:
    now = _now()
    now_iso = _iso(now)
    agent_id = _sanitize_id(args.agent)
    rec = load_record(board_dir, agent_id)
    if rec is None:
        print("[ERROR] 找不到 %s 的声明，请先运行 claim" % agent_id, file=sys.stderr)
        return 1

    new_files = _dedup_scopes(args.files, repo_root=repo_root)
    if new_files and not args.force:
        conflicts = find_conflicts(
            load_all_records(board_dir),
            new_files,
            self_agent=agent_id,
            now=now,
            stale_min=args.stale_min,
        )
        if conflicts:
            _print_conflicts(conflicts)
            return 1

    merged = _dedup_scopes(list(rec.get("files") or []) + new_files, repo_root=repo_root)
    rec["files"] = merged
    if rec.get("status") == "done":
        rec["status"] = "working"
    rec["heartbeat"] = now_iso
    _atomic_write_json(_record_path(board_dir, agent_id), rec)
    print("[OK] %s 当前认领范围(%d): %s" % (agent_id, len(merged), ", ".join(merged)))
    return 0


def cmd_drop_files(args, board_dir: Path, repo_root: Path) -> int:
    now_iso = _iso(_now())
    agent_id = _sanitize_id(args.agent)
    rec = load_record(board_dir, agent_id)
    if rec is None:
        print("[ERROR] 找不到 %s 的声明" % agent_id, file=sys.stderr)
        return 1

    drop_set = {
        (normalize_scope(x, repo_root=repo_root).lower() if os.name == "nt" else normalize_scope(x, repo_root=repo_root))
        for x in args.files
    }
    kept = []
    for item in rec.get("files") or []:
        key = item.lower() if os.name == "nt" else item
        if key not in drop_set:
            kept.append(item)
    rec["files"] = kept
    rec["heartbeat"] = now_iso
    _atomic_write_json(_record_path(board_dir, agent_id), rec)
    print(
        "[OK] %s 剩余认领范围(%d): %s"
        % (agent_id, len(kept), ", ".join(kept) if kept else "(无)")
    )
    return 0


def cmd_check(args, board_dir: Path, repo_root: Path) -> int:
    now = _now()
    wanted = _dedup_scopes(args.files, repo_root=repo_root)
    conflicts = find_conflicts(
        load_all_records(board_dir),
        wanted,
        self_agent=args.as_agent,
        now=now,
        stale_min=args.stale_min,
    )
    if conflicts:
        _print_conflicts(conflicts)
        return 1
    print("[OK] 无冲突，可以编辑: %s" % ", ".join(wanted))
    return 0


def cmd_ping(args, board_dir: Path, _repo_root: Path) -> int:
    now_iso = _iso(_now())
    agent_id = _sanitize_id(args.agent)
    rec = load_record(board_dir, agent_id)
    if rec is None:
        print("[ERROR] 找不到 %s 的声明，请先运行 claim" % agent_id, file=sys.stderr)
        return 1
    if args.status:
        rec["status"] = args.status
    if args.task is not None:
        rec["task"] = args.task
    if args.note:
        _append_note(rec, args.note, now_iso, to_agent=args.to or "")
    rec["heartbeat"] = now_iso
    _atomic_write_json(_record_path(board_dir, agent_id), rec)
    print("[OK] 已更新 %s 心跳 [%s] (%s)" % (agent_id, rec["status"], now_iso))
    return 0


def cmd_note(args, board_dir: Path, _repo_root: Path) -> int:
    now_iso = _iso(_now())
    agent_id = _sanitize_id(args.agent)
    rec = load_record(board_dir, agent_id)
    if rec is None:
        rec = {
            "agent": agent_id,
            "status": "working",
            "branch": _current_branch(_repo_root),
            "task": "",
            "files": [],
            "started_at": now_iso,
            "heartbeat": now_iso,
            "notes": [],
        }
    _append_note(rec, args.message, now_iso, to_agent=args.to or "")
    rec["heartbeat"] = now_iso
    _atomic_write_json(_record_path(board_dir, agent_id), rec)
    target = (" -> @" + args.to) if args.to else ""
    print("[OK] %s 已留言%s: %s" % (agent_id, target, args.message))
    return 0


def cmd_done(args, board_dir: Path, _repo_root: Path) -> int:
    now_iso = _iso(_now())
    agent_id = _sanitize_id(args.agent)
    path = _record_path(board_dir, agent_id)
    if args.remove:
        if path.exists():
            path.unlink()
            print("[OK] 已移除 %s 的声明记录" % agent_id)
        else:
            print("[OK] %s 本来就没有声明记录" % agent_id)
        return 0

    rec = load_record(board_dir, agent_id) or {
        "agent": agent_id,
        "branch": _current_branch(_repo_root),
        "task": "",
        "started_at": now_iso,
        "notes": [],
    }
    rec["status"] = "done"
    rec["files"] = []
    rec["finished_at"] = now_iso
    rec["heartbeat"] = now_iso
    if args.note:
        _append_note(rec, args.note, now_iso, to_agent=args.to or "")
    _atomic_write_json(path, rec)
    print("[OK] %s 已标记收工并释放所有文件认领" % agent_id)
    return 0


def cmd_prune(args, board_dir: Path, _repo_root: Path) -> int:
    now = _now()
    removed = []
    for rec in load_all_records(board_dir):
        age = _age_minutes(rec.get("heartbeat", ""), now)
        status = rec.get("status", "")
        should_remove = False
        if status == "done" and age >= args.older_than_min:
            should_remove = True
        elif not args.done_only and age >= args.older_than_min:
            should_remove = True
        if should_remove:
            p = board_dir / rec["_file"]
            try:
                p.unlink()
                removed.append(rec["agent"])
            except OSError:
                pass
    print("[OK] 已清理 %d 条记录%s" % (len(removed), (": " + ", ".join(removed)) if removed else ""))
    return 0


def _build_status_payload(
    board_dir: Path,
    repo_root: Path,
    *,
    now: datetime.datetime,
    stale_min: float,
    include_git: bool,
) -> dict:
    records = load_all_records(board_dir)
    active = []
    stale = []
    done = []
    all_notes = []

    for rec in records:
        age = _age_minutes(rec.get("heartbeat", ""), now)
        item = dict(rec)
        item.pop("_file", None)
        item["age_min"] = round(age, 1)
        status = rec.get("status", "")
        if status == "done":
            done.append(item)
        elif age > stale_min:
            stale.append(item)
        else:
            active.append(item)
        for n in rec.get("notes") or []:
            all_notes.append({
                "agent": rec.get("agent"),
                "at": n.get("at", ""),
                "to": n.get("to", ""),
                "text": n.get("text", ""),
            })

    all_notes.sort(key=lambda x: x.get("at", ""))

    # 活跃声明之间的两两冲突（例如有人用了 --force）
    overlaps = []
    for i in range(len(active)):
        for j in range(i + 1, len(active)):
            a, b = active[i], active[j]
            for fa in a.get("files") or []:
                for fb in b.get("files") or []:
                    if scopes_overlap(fa, fb):
                        overlaps.append({
                            "agent_a": a["agent"],
                            "file_a": fa,
                            "agent_b": b["agent"],
                            "file_b": fb,
                        })

    unclaimed_dirty = []
    if include_git:
        active_scopes = [
            f for rec in active for f in (rec.get("files") or [])
        ]
        for code, path in _git_dirty_files(repo_root):
            if not any(scopes_overlap(path, s) for s in active_scopes):
                unclaimed_dirty.append({"code": code, "path": path})

    return {
        "board_dir": str(board_dir),
        "generated_at": _iso(now),
        "stale_min": stale_min,
        "active": active,
        "stale": stale,
        "done": done,
        "overlaps": overlaps,
        "unclaimed_dirty": unclaimed_dirty,
        "recent_notes": all_notes[-10:],
    }


def cmd_status(args, board_dir: Path, repo_root: Path) -> int:
    now = _now()
    payload = _build_status_payload(
        board_dir,
        repo_root,
        now=now,
        stale_min=args.stale_min,
        include_git=not args.no_git,
    )
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print("=== Agent Board (%s) ===" % payload["generated_at"])
    active = payload["active"]
    stale = payload["stale"]
    done = payload["done"]

    if not active and not stale:
        print("当前没有活跃的 agent 声明。")
    for rec in active:
        tag = "[%s]" % rec.get("status", "working").upper()
        files = rec.get("files") or []
        print(
            "  %s %s | 分支: %s | 心跳: %s前 | 任务: %s"
            % (
                tag,
                rec["agent"],
                rec.get("branch") or "-",
                _fmt_age(rec["age_min"]),
                rec.get("task") or "(未填)",
            )
        )
        print("      文件: %s" % (", ".join(files) if files else "(无)"))

    if stale:
        print("\n--- 心跳超时 (超过 %dm，不再阻塞认领，建议核实或 prune) ---" % int(args.stale_min))
        for rec in stale:
            files = rec.get("files") or []
            print(
                "  [STALE] %s | 心跳: %s前 | 任务: %s | 原范围: %s"
                % (
                    rec["agent"],
                    _fmt_age(rec["age_min"]),
                    rec.get("task") or "(未填)",
                    ", ".join(files) if files else "(无)",
                )
            )

    if args.all and done:
        print("\n--- 最近已收工 ---")
        for rec in done:
            print(
                "  [DONE] %s | 完成: %s前 | 任务: %s"
                % (rec["agent"], _fmt_age(rec["age_min"]), rec.get("task") or "(未填)")
            )

    if payload["overlaps"]:
        print("\n[WARN] 存在重叠认领:")
        for ov in payload["overlaps"]:
            print(
                "  - %s (%s) <-> %s (%s)"
                % (ov["agent_a"], ov["file_a"], ov["agent_b"], ov["file_b"])
            )

    if payload["recent_notes"]:
        print("\n--- 最近留言 ---")
        for n in payload["recent_notes"]:
            to_part = (" -> @" + n["to"]) if n.get("to") else ""
            print("  [%s] %s%s: %s" % (n.get("at", "")[11:19], n["agent"], to_part, n["text"]))

    if not args.no_git and payload["unclaimed_dirty"]:
        print("\n[WARN] 工作区有未认领的 git 改动（可能有未登记的会话在改，动手前先问）:")
        for item in payload["unclaimed_dirty"]:
            print("  %2s %s" % (item["code"], item["path"]))

    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="agent_board.py",
        description="本地多 agent 工作声明板（每人一文件，互不覆盖）",
    )
    p.add_argument("--board-dir", default=None, help="覆盖声明目录（默认 <repo>/.agent_board）")
    p.add_argument(
        "--stale-min",
        type=float,
        default=DEFAULT_STALE_MINUTES,
        help="心跳超时分钟数（默认 %d）" % DEFAULT_STALE_MINUTES,
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("status", help="查看所有 agent 状态、留言与未认领的 git 改动")
    sp.add_argument("--all", action="store_true", help="同时列出已收工（done）记录")
    sp.add_argument("--no-git", action="store_true", help="跳过 git status 未认领改动检查")
    sp.add_argument("--json", action="store_true", help="以 JSON 输出")
    sp.set_defaults(func=cmd_status)

    sp = sub.add_parser("claim", help="声明或更新当前 agent 的任务与占用文件")
    sp.add_argument("agent", help="agent 标识（例如 agy-docs / claude-qt / codex-mca）")
    sp.add_argument("-t", "--task", default=None, help="一句话任务描述")
    sp.add_argument("-f", "--files", nargs="*", default=None, help="认领的文件或目录前缀")
    sp.add_argument("-s", "--status", choices=ACTIVE_STATUSES, default="working", help="当前状态")
    sp.add_argument("--branch", default=None, help="分支名（默认自动读 git）")
    sp.add_argument("--note", default=None, help="顺带附一条留言")
    sp.add_argument("--to", default=None, help="留言对象（配合 --note）")
    sp.add_argument("--force", action="store_true", help="忽略冲突强行声明（慎用）")
    sp.set_defaults(func=cmd_claim)

    sp = sub.add_parser("add-files", help="向已有声明追加占用的文件或目录")
    sp.add_argument("agent")
    sp.add_argument("files", nargs="+")
    sp.add_argument("--force", action="store_true")
    sp.set_defaults(func=cmd_add_files)

    sp = sub.add_parser("drop-files", help="释放部分已改完的文件")
    sp.add_argument("agent")
    sp.add_argument("files", nargs="+")
    sp.set_defaults(func=cmd_drop_files)

    sp = sub.add_parser("check", help="动手前检查目标文件是否被其它活跃 agent 占用")
    sp.add_argument("--as", dest="as_agent", default=None, help="当前 agent 标识（排除自己）")
    sp.add_argument("files", nargs="+")
    sp.set_defaults(func=cmd_check)

    sp = sub.add_parser("ping", help="刷新心跳 / 更新状态")
    sp.add_argument("agent")
    sp.add_argument("-s", "--status", choices=ACTIVE_STATUSES, default=None)
    sp.add_argument("-t", "--task", default=None)
    sp.add_argument("--note", default=None)
    sp.add_argument("--to", default=None)
    sp.set_defaults(func=cmd_ping)

    sp = sub.add_parser("note", help="给其它 agent 留言（显示在 status 里）")
    sp.add_argument("agent")
    sp.add_argument("message")
    sp.add_argument("--to", default=None, help="指定收件 agent")
    sp.set_defaults(func=cmd_note)

    sp = sub.add_parser("done", help="标记收工并释放全部认领文件")
    sp.add_argument("agent")
    sp.add_argument("--note", default=None, help="交接说明")
    sp.add_argument("--to", default=None)
    sp.add_argument("--remove", action="store_true", help="直接删除声明文件而非保留 done 记录")
    sp.set_defaults(func=cmd_done)

    sp = sub.add_parser("prune", help="清理陈旧的声明文件")
    sp.add_argument("--older-than-min", type=float, default=120.0, help="早于多少分钟才清理（默认 120）")
    sp.add_argument("--done-only", action="store_true", help="只清理已收工记录，不删超时活跃记录")
    sp.set_defaults(func=cmd_prune)

    return p


def main(argv=None, *, repo_root: Path = REPO_ROOT) -> int:
    _safe_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    board_dir = _resolve_board_dir(args.board_dir)
    return int(args.func(args, board_dir, repo_root))


if __name__ == "__main__":
    sys.exit(main())
