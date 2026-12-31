"""Qt 主界面。app.py 正式启动，python -m ui.qt_main 仅预览。"""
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
