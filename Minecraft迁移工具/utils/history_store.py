# utils/history_store.py
"""迁移历史档案（Archive）存储。

设计目标：
  · **一次迁移一份档案**，文件名就是时间戳（`20261022-233015-482.json`），
    用户随时可以翻，不依赖目标实例还在不在；
  · 真实迁移和**模拟运行都存**（模拟的标成 "dry"，用不同颜色区分），
    因为"我刚才模拟过什么"本身也是有用的信息；
  · 保存份数有上限（默认 10，最少 1、最多 15），超出后删最旧的；
  · 全部是原子写：崩在写一半不会留下坏档案。

档案内容（JSON）大致是：
    时间 / 模式 / 源目录 / 目标目录 / 耗时 / 结果
    统计：模组 / config / 其它文件 的 复制成功 / 跳过 / 失败
    清单：本次的 mods、config 条目、其它文件、失败明细
    日志：整段执行日志（截断到 200k 字符）
"""

import json
import math
import os
import time
from pathlib import Path

from utils.config import CONFIG_FILE, load_raw_config, save_raw_config
from utils.file_io import atomic_json

DIR_NAME = "migration_history"
DEFAULT_LIMIT = 10
MIN_LIMIT = 1
MAX_LIMIT = 15
LOG_MAX_CHARS = 200_000
LIST_MAX = 800          # 单个清单最多记这么多条，防止档案膨胀


def _root():
    """档案目录：和配置文件放同一层（MCTOOL_CONFIG 指到别处时也跟着走）。"""
    return Path(CONFIG_FILE).parent / DIR_NAME


def _ensure():
    try:
        d = _root()
        d.mkdir(parents=True, exist_ok=True)
        return d
    except Exception:
        return None


# ---------------- 上限 ----------------
def get_limit():
    try:
        n = int((load_raw_config() or {}).get("history_limit", DEFAULT_LIMIT))
    except Exception:
        n = DEFAULT_LIMIT
    return max(MIN_LIMIT, min(MAX_LIMIT, n))


def set_limit(n):
    try:
        n = int(n)
    except Exception:
        n = DEFAULT_LIMIT
    n = max(MIN_LIMIT, min(MAX_LIMIT, n))
    save_raw_config({"history_limit": n})
    prune(n)
    return n


# ---------------- 写 ----------------
def new_id():
    return time.strftime("%Y%m%d-%H%M%S") + "-%03d" % (int(time.time() * 1000) % 1000)


def _record_path(rec_id):
    """档案 ID 只表示本目录中的一个文件名。"""
    name = str(rec_id or "")
    if (not name or name != name.strip() or name in (".", "..")
            or any(c in name for c in ("/", "\\", ":", "\0"))):
        raise ValueError("invalid archive id")
    return _root() / (name + ".json")


def _epoch(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else 0.0
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _lists(data):
    # 清单来自 JSON。字符串不能按字符拆开回填，混入对象也不能变成文件名。
    if not isinstance(data, dict):
        return {}
    result = {key: items for key, items in data.items() if isinstance(items, list)}
    for key in ("mods", "configs", "extras"):
        if key in result:
            result[key] = [item for item in result[key] if isinstance(item, str) and item.strip()]
    return result


def save_record(record, limit=None):
    """写一份档案并裁剪到上限。返回档案 id（失败返回 None）。"""
    d = _ensure()
    if d is None:
        return None
    rec = dict(record or {})
    # 注意用 get 而不是 setdefault：调用方常常会塞一个 "id": None 进来
    # （模拟运行没有 record_id），setdefault 见到"键已存在"就什么都不做，
    # 结果文件名变成 "None.json"，每次模拟运行都把同一份档案覆盖掉。
    rec["id"] = str(rec.get("id") or new_id())
    rec.setdefault("time", time.strftime("%Y-%m-%d %H:%M:%S"))
    rec.setdefault("epoch", time.time())
    if "lists" in rec:
        rec["lists"] = {k: v[:LIST_MAX] for k, v in _lists(rec["lists"]).items()}
    lg = rec.get("log")
    if isinstance(lg, str) and len(lg) > LOG_MAX_CHARS:
        rec["log"] = lg[-LOG_MAX_CHARS:]

    try:
        path = _record_path(rec["id"])
        atomic_json(path, rec, indent=1)
    except Exception:
        return None

    prune(get_limit() if limit is None else int(limit))
    return rec["id"] if path.is_file() else None


# ---------------- 读 ----------------
def repair_ids():
    """把旧版本写坏的档案名改回来（`None.json` / `null.json` 这种）。

    旧代码在"模拟运行"时把 record_id 传成 None，而 save_record 用的是
    `setdefault("id", …)` —— 键存在（值是 None）就不动，于是文件名成了
    `None.json`，每次模拟都覆盖同一份档案。现在写盘已兜底，这里把历史里的
    坏名按档案自带的 epoch 重命名成正常 id。返回改了几个。
    """
    d = _root()
    if not d or not d.exists():
        return 0
    改了 = 0
    for p in list(d.glob("*.json")):
        try:
            rec = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(rec, dict):
            continue
        rid = str(rec.get("id") or "").strip()
        坏 = p.stem.strip().lower() in ("none", "null", "") or rid.strip().lower() in ("none", "null")
        if not 坏 and rid == p.stem:
            continue
        try:
            ep = float(rec.get("epoch") or 0) or p.stat().st_mtime
        except Exception:
            ep = p.stat().st_mtime
        新id = time.strftime("%Y%m%d-%H%M%S", time.localtime(ep)) + "-%03d" % (int(ep * 1000) % 1000)
        目标 = d / ("%s.json" % 新id)
        序号 = 1
        while 目标.exists():
            新id = ("%s-r%d" % (新id[:19], 序号))
            目标 = d / ("%s.json" % 新id)
            序号 += 1
        rec["id"] = 新id
        try:
            p.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(p, 目标)
            改了 += 1
        except Exception:
            continue
    return 改了


def _read(path, *, normalize=True):
    """以实际文件名为准，内部编号冲突的档案允许查看和删除，禁止关联备份。"""
    with path.open("r", encoding="utf-8") as f:
        rec = json.load(f)
    if not isinstance(rec, dict):
        return None
    if rec.get("id") is not None and str(rec["id"]) != path.stem:
        rec["_id_mismatch"] = True
    rec["id"] = path.stem
    if normalize and "lists" in rec:
        rec["lists"] = _lists(rec["lists"])
    return rec


def list_records(include_log=False):
    """展示与自动清理共用同一排序，时间相同时按文件名倒序。"""
    out = []
    try:
        files = list(_root().glob("*.json"))
    except Exception:
        return out
    for p in files:
        try:
            rec = _read(p)
            if rec is None:
                continue
            if not include_log:
                rec.pop("log", None)
            out.append(rec)
        except Exception:
            continue
    out.sort(key=lambda r: (_epoch(r.get("epoch")), r["id"]), reverse=True)
    return out


def load_record(rec_id):
    """读一份完整档案（含 log）。"""
    try:
        return _read(_record_path(rec_id))
    except Exception:
        pass
    return None


def mark_rolled_back(rec_id, target_path=None):
    """把某份档案标成"已回滚过"。返回是否改到了。"""
    try:
        path = _record_path(rec_id)
        rec = _read(path, normalize=False)
        if not rec or rec.get("_id_mismatch") or rec.get("mode") == "dry":
            return False
        if target_path is not None and rec.get("target"):
            if Path(rec["target"]).resolve() != Path(target_path).resolve():
                return False
        rec["rolled_back"] = True
        rec["rollback_time"] = time.strftime("%Y-%m-%d %H:%M:%S")
        # 只更新标记。不要重新截断旧清单、日志或触发保留份数清理。
        atomic_json(path, rec, indent=1)
        return True
    except (OSError, ValueError, TypeError, RuntimeError):
        return False


def delete_record(rec_id):
    try:
        _record_path(rec_id).unlink()
        return True
    except Exception:
        return False


def clear_all():
    d = _root()
    n = 0
    try:
        for p in d.glob("*.json"):
            try:
                p.unlink()
                n += 1
            except Exception:
                pass
    except Exception:
        pass
    return n


def count():
    try:
        return len(list(_root().glob("*.json")))
    except Exception:
        return 0


def prune(limit=None):
    """只保留最近 limit 份，返回删掉的份数。"""
    limit = get_limit() if limit is None else max(MIN_LIMIT, int(limit))
    if count() <= limit:
        return 0
    删 = 0
    for rec in list_records()[limit:]:
        if delete_record(rec["id"]):
            删 += 1
    return 删


def format_size(n):
    try:
        n = float(n)
    except Exception:
        return "0 B"
    if n < 1024:
        return "%d B" % int(n)
    if n < 1024 * 1024:
        return "%.1f KB" % (n / 1024.0)
    return "%.1f MB" % (n / (1024.0 * 1024))
