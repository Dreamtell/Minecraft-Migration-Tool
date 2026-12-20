# ui/qt_main/__init__.py
"""Qt版主界面(独立进程顶层入口)。

与Tk版(ui/main_window.py + 12个mixin)平行,两套通过配置 main_window_backend: tk/qt 切换。
Tk版保持不动,Qt版从头实现所有控件但复用 core/ 业务层。

架构:
  - 独立顶层进程(不是Tk主进程的子进程)
  - 直接在进程内用 qt_big_view.QtBigView、qt_diff_view(不再需要子进程)
  - 托盘/闪屏复用现有组件;迁移进度用Qt实现

模块:
  - window.py: QMainWindow + 顶层布局组装
  - paths.py:  路径区
  - lists.py:  三个清单页
  - migration.py: 迁移执行/历史/回滚
  - log.py:    执行日志区
"""
import sys
from pathlib import Path


def _prepare_qt_path():
    """在 window 首次导入 Qt 前处理便携目录，避免精简版遮住完整安装。"""
    if getattr(sys, "frozen", False) or "PySide6" in sys.modules:
        return
    root = Path(__file__).resolve().parents[2]
    for portable in (root / "_qt", root.parent / "_qt"):
        package = portable / "PySide6"
        if not package.is_dir():
            continue
        path = str(portable)
        if path in sys.path:
            if (package / "QtMultimedia.pyd").is_file():
                continue
            sys.path.remove(path)
        sys.path.append(path)


_prepare_qt_path()
from .window import QtMainWindow  # noqa: E402

__all__ = ["QtMainWindow"]
