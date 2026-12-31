# app.py
import os
import sys
import ctypes
import tempfile
import time
from pathlib import Path

# PyInstaller 打包后 multiprocessing 的子进程会带着 --multiprocessing-fork 重新执行
# 本入口；必须赶在 Qt/单实例锁之前把它接住，否则区块扫描的进程池会在子进程里
# 递归建窗口。源码运行时这一行是空操作。
import multiprocessing
if __name__ == "__main__":
    multiprocessing.freeze_support()

# ---- 崩溃诊断独立子进程入口 ----
# 崩溃分析要解析几百个 mod JAR 与大量正则规则；跑在主进程 QThread 里会高频争抢
# Python GIL，拖卡主界面 60fps 动态视频背景。放在独立进程里可彻底隔离 GIL。
if "--crash-analyse" in sys.argv:
    try:
        from core.crash_analyser.runner import run_analysis_subprocess_cli
    except Exception:
        sys.exit(2)
    sys.exit(run_analysis_subprocess_cli())

# 先声明 DPI 感知，闪屏也要在创建窗口前完成这一步。
from utils import dpi  # noqa: E402,F401

if "--splash-child" in sys.argv:
    try:
        from ui.splash_qt import run_child
    except Exception:
        sys.exit(2)
    sys.exit(run_child())

_RESTART_FLAG = "--wait-for-instance"
_IS_MP_CHILD = __name__ == "__mp_main__" or multiprocessing.parent_process() is not None


def _准备干净临时目录():
    """把临时目录钉死在一个**我们自己建、确定可写**的地方。

    默认走 `%TEMP%` 就够了；但如果 `%TEMP%` 不可写（公司电脑、被清理工具锁住、
    便携盘上跑），`tempfile` 会**悄悄退回当前目录**，让临时目录散落在程序目录里。

    这里先试 `%TEMP%`，写不进去就换到 `%LOCALAPPDATA%/Minecraft迁移工具/tmp`，
    并把 `TMP`/`TEMP`/`tempfile.tempdir` 一起改过去（子进程也跟着走）。
    """
    备选 = []
    try:
        备选.append(Path(tempfile.gettempdir()))
    except Exception:
        pass
    try:
        根 = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        备选.append(Path(根) / "Minecraft迁移工具" / "tmp")
    except Exception:
        pass
    try:
        备选.append(Path.home() / "Minecraft迁移工具" / "tmp")
    except Exception:
        pass

    # ⚠ 关键：`tempfile.gettempdir()` 在 TMP/TEMP 没设、系统临时目录也不可写时，
    #   会**返回当前目录** —— 那正是"文件撒在程序目录里"的元凶。这种答案要直接否决，
    #   否则第一项永远"可写"，永远轮不到后面的兜底目录。
    禁区 = set()
    for 处 in (Path.cwd(), Path(sys.argv[0]).resolve().parent):
        try:
            禁区.add(处.resolve())
        except Exception:
            pass

    for 目录 in 备选:
        try:
            if 目录.resolve() in 禁区:
                continue
        except Exception:
            continue
        try:
            目录.mkdir(parents=True, exist_ok=True)
            探针 = 目录 / (".w%d" % os.getpid())
            探针.write_text("1", encoding="utf-8")
            探针.unlink()
        except Exception:
            continue
        try:
            tempfile.tempdir = str(目录)
            os.environ["TMP"] = str(目录)
            os.environ["TEMP"] = str(目录)
        except Exception:
            pass
        return 目录
    return None


# 在加载业务模块前钉住临时目录，防止不可写的 TEMP 让锁文件和探针落在程序目录。
if _IS_MP_CHILD:
    _启动临时目录 = None
else:
    try:
        _启动临时目录 = _准备干净临时目录()
    except Exception:
        _启动临时目录 = None


def _清理程序目录里的空临时目录():
    """删掉 exe 旁边 / 当前工作目录里**空的** `tmp*` 目录。

    起因（用户 m15432）：`tempfile.mkdtemp()` 在 `tempfile.tempdir` 还没被我们
    钉死之前（PyInstaller 启动早期、或某个依赖在 import 期就建了一次）会落进程序
    目录，留下一个个空目录。这里做两件事的兜底清理：启动时扫一遍、退出时再扫一遍。

    只删「`tmp` 开头 + 完全不空不碰 + 是目录」的，用户自己的东西一律不动。
    """
    处们 = set()
    for 处 in (Path(sys.argv[0]).resolve().parent, Path(sys.executable).resolve().parent, Path.cwd()):
        try:
            处们.add(处.resolve())
        except Exception:
            pass
    删 = 0
    for 处 in 处们:
        try:
            if not 处.is_dir():
                continue
            项们 = list(处.iterdir())
        except Exception:
            continue
        for 项 in 项们:
            try:
                if not 项.is_dir() or not 项.name.startswith("tmp"):
                    continue
                if any(项.iterdir()):      # 非空 → 不是我们建的那种空壳，别碰
                    continue
                项.rmdir()
                删 += 1
            except Exception:
                continue
    return 删


if not _IS_MP_CHILD:
    try:
        _清理程序目录里的空临时目录()
        import atexit as _atexit

        _atexit.register(_清理程序目录里的空临时目录)
    except Exception:
        pass


from utils import i18n  # noqa: E402
from utils.helpers import get_icon_path, trace_exc  # noqa: E402
from utils.single_instance import SingleInstance  # noqa: E402


def _enable_fatal_log():
    """把致命错误（段错误 / GIL 致命错误 / 崩溃）的栈落一份到文件里。

    这些东西默认只写 stderr；GUI 启动方式下常常一闪而过、抓不到。写文件之后
    用户直接把文件发过来就能看到**所有线程**的栈和当时的调用链。
    """
    try:
        import faulthandler
        log = Path.home() / ".minecraft_migrate_fatal.log"
        fh = open(log, "a", encoding="utf-8", buffering=1)
        faulthandler.enable(fh, all_threads=True)
        try:
            fh.write(i18n.trp("\n===== 启动 {0} =====\n", time.strftime("%Y-%m-%d %H:%M:%S")))
        except Exception:
            pass
        return fh
    except Exception:
        return None


# spawn 子进程只做计算，不重复打开主进程的崩溃日志。
_FATAL_LOG = None if _IS_MP_CHILD else _enable_fatal_log()


def _启动替换进程(*, as_admin=False):
    """先启动接班进程。它会等待本进程退出，取消提权或启动失败时原窗口仍持锁。"""
    import subprocess
    args = [a for a in sys.argv[1:] if a != _RESTART_FLAG]
    if not getattr(sys, "frozen", False):
        args.insert(0, os.path.abspath(sys.argv[0]))
    args.append(_RESTART_FLAG)
    if as_admin:
        execute = ctypes.windll.shell32.ShellExecuteW
        execute.restype = ctypes.c_void_p  # HINSTANCE 在 64 位 Python 中和指针等宽
        result = execute(None, "runas", sys.executable, subprocess.list2cmdline(args), None, 1)
        return (result or 0) > 32
    subprocess.Popen([sys.executable, *args], close_fds=True)
    return True


def _重启Qt进程():
    _启动替换进程()
    os._exit(0)


def _启动报错(message):
    """Qt 自身无法加载时也要让无控制台的打包版给出提示。"""
    try:
        ctypes.windll.user32.MessageBoxW(None, message, "Minecraft Migration Tool", 0x10)
    except (AttributeError, OSError):
        if sys.stderr is not None:
            print(message, file=sys.stderr)


def main():
    if _启动临时目录 is None:
        _准备干净临时目录()
    # 再清一遍：有些依赖是在我们导入期之后才第一次建临时目录的
    try:
        _清理程序目录里的空临时目录()
    except Exception:
        pass

    # 重启时旧进程还在撤托盘和关子窗口，给它时间收尾。普通双击立即唤起。
    restarting = _RESTART_FLAG in sys.argv[1:]
    if restarting:
        sys.argv.remove(_RESTART_FLAG)
    try:
        instance = SingleInstance.acquire(restarting=restarting)
    except OSError as e:
        trace_exc("app/单实例检查", e)
        _启动报错(i18n.单实例错误(e))
        sys.exit(1)
    if instance is None:
        sys.exit(0)
    try:
        _运行主界面(instance)
    finally:
        instance.close()


def _运行主界面(instance):
    # 获得单实例锁后才加载 Qt；任何旧版界面偏好都不再影响启动。
    try:
        from ui.qt_main.app_qt import run
        code = run(icon_path=get_icon_path(), instance=instance, restart_app=_重启Qt进程)
    except Exception as exc:
        trace_exc("app/Qt主界面启动失败", exc)
        _启动报错(i18n.主界面启动错误(exc, frozen=getattr(sys, "frozen", False)))
        sys.exit(1)
    sys.exit(code)


if __name__ == "__main__":
    main()
