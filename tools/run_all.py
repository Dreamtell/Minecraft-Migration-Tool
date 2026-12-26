# -*- coding: utf-8 -*-
"""全量测试跑法：**每个测试文件开一个独立进程**，最多 N 个文件同时跑。

为什么不用 `python -m unittest discover` 一把梭：
    好几个 Qt 测试文件各自建 `QApplication`、各建主窗，还 monkeypatch 全局模块
    （`utils.sfx`、`utils.config`、`ui.qt_main.window` 的类属性）。同进程里跑，
    前一个文件留下的窗口/timer/补丁会漏到后面，表现是"单跑通过、全量随机挂"，
    而且每次挂的用例都不太一样。这类问题逐个修要改测试架构，收益不大；
    分进程跑既隔离又简单。

    并行只发生在**进程之间**：一个测试文件 = 一个 subprocess，绝不把两个模块塞进
    同一个解释器。`-j` 开的线程池只是同时挂几个子进程，进程内部的隔离不受影响。

用法（仓库根目录）：
    python tools/run_all.py              # 跑全部，默认 4 路并发
    python tools/run_all.py qt_main      # 只跑文件名里带 qt_main 的
    python tools/run_all.py qt_mod_style search_icons  # 合并多个关键词，重复文件只跑一次
    python tools/run_all.py qt --list    # 预览范围，不执行
    python tools/run_all.py qt -v        # 显示每个文件的结果和耗时
    python tools/run_all.py -j 1         # 串行（顺序仍按历史耗时，与旧版的字母序不同）
    python tools/run_all.py mca -j2      # 参数顺序随意；-j4 / --jobs=8 也认
退出码：全过 0，有失败 1，没匹配到文件 1，参数错误 2，Ctrl-C 中断 130。

调度：
    提交顺序按**历史耗时从长到短**，历史来自 `%TEMP%\\mct_run_all_times.json`
    （不进仓库，缺失/新文件回落到字母序）。每次跑完把本次实测耗时写回，越用越准。
    最慢的 test_qt_main_input_parity 因此最先开跑；本机有缓存时约省 2s，
    全新 CI（无缓存）退化成字母序，只影响先后、不影响结果。

    "按墙上时间断言动画进度"的那批文件另有一道 `threading.Semaphore(2)` 门控：
    它们看的是真实时钟（timer 有没有按时到、帧有没有按点出），机器一忙就会误判
    成失败。名单见 `动画敏感`。

超时：
    单个文件 300s，超时只 kill 那一个 PID（`Popen.kill()`），
    **绝不按镜像名杀进程**（`taskkill /IM python.exe` 会连测试进程一起杀掉）。
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

根 = Path(__file__).resolve().parent.parent
测试目录 = 根 / "tools"
超时 = 300          # 单个文件最多跑这么久（秒）
默认并发 = 4
最大并发 = 8

# "按墙上时间断言动画/滚动进度"的测试：它们盯的是真实时钟（QTimer 有没有按时到、
# 帧有没有按点出），并行度一高 CPU 就被别的子进程抢走，定时器晚到直接被判成回归。
# 所以这些文件即使总并发开到 8，也只允许**同时 2 个**在跑（更小的门控更稳，
# 但 2 是"串行太慢、再高就不稳"的经验折中）。
动画敏感 = frozenset({
    "test_animation_regressions",
    "test_log_minimap",
    "test_log_overview",
    "test_qt_frames_and_scroll",
    "test_qt_list_progress",
    "test_qt_main_widgets",
    "test_qt_main_widgets2",
    "test_qt_scroll_regressions",     # 真的进 QEventLoop.exec() 数定时器，靠墙上时钟
    "test_qt_star_slider",
    "test_qt_update_fixes",
    "test_qt_visual_parity",
    "test_tk_polish",
})
动画门控 = threading.Semaphore(2)

# 除了「动画敏感」，还有一条**绝对耗时**断言：test_log_minimap 要求单次
# `_place_slider` 平均 < 1ms（实测约 0.014ms）。它看的是本进程拿到的时间片，
# 旁边多跑一个测试进程就可能把均值顶过线，所以这个文件单独串行。
串行敏感 = frozenset({"test_log_minimap"})
串行门控 = threading.Semaphore(1)

_停止 = threading.Event()        # Ctrl-C 后置位，拦住还在排队/刚起来的子进程

耗时缓存 = Path(tempfile.gettempdir()) / "mct_run_all_times.json"

_锁 = threading.Lock()
_在跑 = set()           # 本次运行的 Popen 对象，Ctrl-C 时只杀这些
_临时根 = None          # 本次运行的临时目录根（每进程一份子目录放配置）


def 收集(关键字=None):
    """关键词取并集，完整测试文件名精确匹配，任一项未命中都报错。"""
    文件 = sorted(测试目录.glob("test_*.py"))
    if not 关键字:
        return 文件
    if isinstance(关键字, str):
        关键字 = [关键字]
    命中 = set()
    for 词 in 关键字:
        if 词.startswith("test_") and 词.endswith(".py"):
            匹配 = [p for p in 文件 if p.name == 词]
        else:
            匹配 = [p for p in 文件 if 词 and 词 in p.name]
        if not 匹配:
            raise ValueError(f"没找到匹配的测试文件：{词!r}")
        命中.update(匹配)
    return sorted(命中)


def 解析参数(argv):
    parser = argparse.ArgumentParser(
        prog="python tools/run_all.py", allow_abbrev=False,
        description="不指定关键词跑全仓，qt 跑 Qt 全量。多个关键词合并去重。",
        epilog="例：python tools/run_all.py qt_mod_style search_icons")
    parser.add_argument("关键词", nargs="*", help="测试文件名或关键词")
    parser.add_argument("-j", "--jobs", type=int, default=默认并发, metavar="N",
                        choices=range(1, 最大并发 + 1), help="并发数，默认 4，串行排障用 1")
    parser.add_argument("-v", "--verbose", action="store_true", help="显示每个文件的结果及耗时")
    parser.add_argument("--list", action="store_true", help="仅预览匹配文件，不执行")
    return parser.parse_intermixed_args(argv[1:])


def 读历史():
    try:
        数据 = json.loads(耗时缓存.read_text(encoding="utf-8"))
        return {str(k): float(v) for k, v in 数据.items()}
    except Exception:                 # 文件不存在 / 半截 / 被手动改坏，都不影响跑
        return {}


def 写历史(结果, 历史):
    # 先重读：另一个 run_all 实例可能刚写过，拿启动时的快照合并会把它的新值抹掉。
    新 = dict(读历史())
    for r in 结果:
        新[r["模块"]] = round(r["耗时"], 3)
    try:
        耗时缓存.parent.mkdir(parents=True, exist_ok=True)
        # write_text 是「先截断再写」，两个实例同时收尾会留下半截 JSON，下次静默清零。
        # 同卷 os.replace 是原子的。
        临时 = 耗时缓存.with_name(耗时缓存.name + ".tmp")
        临时.write_text(
            json.dumps(新, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        os.replace(临时, 耗时缓存)
    except Exception as e:
        print(f"（耗时缓存写入失败：{e}）", flush=True)


def 按历史排序(文件, 历史):
    """耗时长（历史）的在前；没历史的排最后、按字母序。"""
    def 键(p):
        t = 历史.get(p.stem)
        if t is not None and t > 0:
            return (0, -t, p.name)
        return (1, 0.0, p.name)
    return sorted(文件, key=键)


def 建环境(模块):
    """每个子进程自己一份环境：不吃开发者本机的配置和密钥。"""
    环境 = dict(os.environ)
    环境["PYTHONIOENCODING"] = "utf-8"
    # 显式 zh，不用 setdefault：i18n 里环境变量优先于配置文件，开发机若设了
    # MCTOOL_LANG=en 会把下面预置的 {"language":"zh"} 悄悄盖掉。要 en 的测试自己设。
    环境["MCTOOL_LANG"] = "zh"
    # 不给 QT_QPA_PLATFORM：各测试自己设（有的要 offscreen，有的要真窗口）。
    # 不给 MCTOOL_UI_SCALE：继承来的就继承，没设就按测试自己的逻辑。
    目录 = _临时根 / 模块
    目录.mkdir(parents=True, exist_ok=True)
    配置 = 目录 / "config.json"
    配置.write_text('{"language": "zh"}', encoding="utf-8")
    环境["MCTOOL_CONFIG"] = str(配置)
    环境["MCTOOL_SECRET_FILE"] = str(目录 / "secret.json")   # 不创建，读不到即空
    环境.pop("MCTOOL_MAIN", None)              # 别把开发者的 Qt/Tk 选择带进去
    环境.pop("MCTOOL_CURSEFORGE_KEY", None)    # 密钥绝不外泄给子进程
    环境.pop("MCTOOL_CF_KEY", None)            # 打包脚本用的同性质 key，一并清掉
    环境.pop("MCTOOL_CF_PROXY_URL", None)      # 中转默认值也别带进测试子进程
    环境.pop("MCTOOL_CF_PROXY_TOKEN", None)
    return 环境


def 跑一个(路径):
    模块 = 路径.stem
    # 老式冒烟脚本（比如 test_toast.py）没有 unittest.TestCase，直接当脚本跑
    是脚本 = "TestCase" not in 路径.read_text(encoding="utf-8", errors="replace")
    命令 = [sys.executable, str(路径)] if 是脚本 else [sys.executable, "-m", "unittest", 模块]
    环境 = 建环境(模块)
    需要动画 = 模块 in 动画敏感
    需要串行 = 模块 in 串行敏感
    # 门控用带超时的方式等：Ctrl-C 后 _停止 置位，排队的 worker 要能立刻放手，
    # 而不是等持有者跑完再起一个新子进程（那会让 shutdown 继续等满 300s）。
    while True:
        if 需要动画 and not 动画门控.acquire(timeout=0.1):
            if _停止.is_set():
                return _中断结果(模块)
            continue
        if 需要串行 and not 串行门控.acquire(timeout=0.1):
            if 需要动画:
                动画门控.release()
            if _停止.is_set():
                return _中断结果(模块)
            continue
        break
    try:
        t0 = time.time()
        输出 = ""
        通过 = False
        try:
            # 判停与登记放进同一把锁：否则 Ctrl-C 的「一次性快照」会漏掉刚起、还没登记的进程。
            with _锁:
                if _停止.is_set():
                    return _中断结果(模块)
                proc = subprocess.Popen(
                    命令,
                    cwd=str(测试目录), env=环境,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding="utf-8", errors="replace",
                )
                _在跑.add(proc)
        except OSError as e:                     # 起不来也算这个文件失败
            return {"模块": 模块, "通过": False, "耗时": time.time() - t0,
                    "输出": f"启动失败：{e}", "失败": [str(e)], "用例": ""}
        try:
            try:
                输出 = proc.communicate(timeout=超时)[0] or ""
                通过 = proc.returncode == 0
            except subprocess.TimeoutExpired:
                # 只杀这一个 PID；按镜像名杀会把别的测试进程一起带走
                proc.kill()
                # 不能再无参 communicate()：孙子进程若还持有 stdout 管道就永远不返回，
                # 「防挂死」的超时路径本身会挂死。
                try:
                    残留 = proc.communicate(timeout=15)[0] or ""
                except subprocess.TimeoutExpired:
                    if proc.stdout:
                        proc.stdout.close()
                    残留 = "（输出管道被遗留子进程占用，已放弃读取）\n"
                输出 = 残留 + f"\n超时（>{超时}s）"
                通过 = False
        finally:
            with _锁:
                _在跑.discard(proc)
        耗时 = time.time() - t0
    finally:
        if 需要串行:
            串行门控.release()
        if 需要动画:
            动画门控.release()
    # 摘出用例数：只认 `Ran 126 tests in ...`，别把 "in 126.123s" 粘进来
    m = re.search(r"^Ran (\d+) tests? in", 输出, re.M)
    用例 = m.group(1) if m else ""               # 冒烟脚本没有这行，留空
    失败 = [l.strip() for l in 输出.splitlines()
            if l.startswith(("FAIL:", "ERROR:"))]
    return {"模块": 模块, "通过": 通过, "耗时": 耗时, "输出": 输出, "失败": 失败, "用例": 用例}


def _中断结果(模块):
    """已经按了 Ctrl-C：还没开跑的文件直接返回，别再起子进程。"""
    return {"模块": 模块, "通过": False, "耗时": 0.0,
            "输出": "已中断", "失败": [], "用例": ""}


def 杀掉本次子进程():
    """只杀本进程启动的那些 Popen；不是 taskkill /IM，不碰别人的解释器。"""
    with _锁:
        快照 = list(_在跑)
    for proc in 快照:
        try:
            proc.kill()
        except Exception:
            pass


def 完成顺序(待办, 起点):
    """短测试不刷屏，长测试每 30 秒报告一次进度，即使子进程卡住也有反馈。"""
    剩余 = set(待办)
    下次 = 起点 + 30
    while 剩余:
        完成, 剩余 = wait(剩余, timeout=max(0, 下次 - time.monotonic()), return_when=FIRST_COMPLETED)
        for fut in 完成:
            yield fut
        现在 = time.monotonic()
        if 剩余 and 现在 >= 下次:
            运行中 = sorted(待办[f].stem for f in 剩余 if f.running())
            尾部 = " | " + ", ".join(运行中) if 运行中 else ""
            print(f"已完成 {len(待办) - len(剩余)}/{len(待办)}，用时 {现在 - 起点:.0f}s{尾部}",
                  flush=True)
            下次 = 现在 + 30


def main(argv):
    global _临时根
    try:
        参数 = 解析参数(argv)
    except SystemExit as e:
        return e.code
    并发 = 参数.jobs
    try:
        文件 = 收集(参数.关键词)
    except ValueError as e:
        print(e, flush=True)
        return 1
    if not 文件:
        print("没找到匹配的测试文件", flush=True)
        return 1

    历史 = 读历史()
    文件 = 按历史排序(文件, 历史)
    if 参数.list:
        print(*(p.name for p in 文件), sep="\n")
        print(f"共 {len(文件)} 个测试文件，未执行")
        return 0
    _停止.clear()
    _临时根 = Path(tempfile.mkdtemp(prefix="mct-run-all-"))
    结果 = []
    t0 = time.monotonic()
    范围 = " + ".join(参数.关键词) or "全仓"
    print(f"{范围} | {len(文件)} 个测试文件，最多 {min(并发, len(文件))} 路并行", flush=True)
    池 = ThreadPoolExecutor(max_workers=并发)
    try:
        try:
            待办 = {池.submit(跑一个, p): p for p in 文件}
            for fut in 完成顺序(待办, t0):
                try:
                    r = fut.result()
                except Exception as e:       # 运行器自身出错也算这个文件失败，别让整轮崩
                    p = 待办[fut]
                    r = {"模块": p.stem, "通过": False, "耗时": 0.0,
                         "输出": f"运行器异常：{e!r}", "失败": [repr(e)], "用例": ""}
                结果.append(r)
                if 参数.verbose or not r["通过"]:
                    标记 = "PASS" if r["通过"] else "FAIL"
                    print(f"  [{标记}] {r['模块']:<34} {r['用例']:>8}  {r['耗时']:.1f}s",
                          flush=True)
                if not r["通过"]:
                    for 行 in r["失败"][:6]:
                        print(f"         {行}", flush=True)
                    if len(r["失败"]) > 6:
                        print(f"         …… 还有 {len(r['失败']) - 6} 条", flush=True)
        except KeyboardInterrupt:
            _停止.set()                 # 先拦住排队/等门控的 worker，别再起子进程
            杀掉本次子进程()
            池.shutdown(wait=True, cancel_futures=True)
            print("\n已中断（只杀了本次启动的子进程）", flush=True)
            return 130
        池.shutdown(wait=True)
    finally:
        shutil.rmtree(_临时根, ignore_errors=True)
        _临时根 = None

    总耗时 = time.monotonic() - t0
    写历史(结果, 历史)
    失败数 = sum(1 for r in 结果 if not r["通过"])
    计数 = [int(r["用例"]) for r in 结果 if r["用例"]]
    说明 = f"，{sum(计数)} 项用例" if 计数 else ""
    if 计数 and len(计数) < len(结果):
        说明 += f"（另有 {len(结果) - len(计数)} 个文件未报告用例数）"
    print(f"合计 {len(结果)} 个文件，{len(结果) - 失败数} 通过，{失败数} 失败"
          f"{说明}，用时 {总耗时:.1f}s", flush=True)

    if 失败数:
        print("\n失败详情（只打印失败文件的最后 40 行）：", flush=True)
        for r in 结果:
            if not r["通过"]:
                print(f"\n===== {r['模块']} =====", flush=True)
                print("\n".join(r["输出"].splitlines()[-40:]), flush=True)
        重跑 = " ".join(r["模块"] + ".py" for r in 结果 if not r["通过"])
        print(f"只重跑失败文件：python tools/run_all.py {重跑} -j 1", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
