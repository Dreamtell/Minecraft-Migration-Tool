# -*- coding: utf-8 -*-
"""离屏检查结果表并保存预览：python _demo_modmig/check_ui.py --theme dark"""

import argparse
import os
import tempfile
import time
from collections import Counter
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import demo_qt as ui  # 同一入口查找便携版 Qt
from PySide6.QtGui import QFont, QFontMetrics, QImage
from PySide6.QtWidgets import QApplication


class DummySignal:
    def connect(self, _callback):
        pass


class DummyWorker:
    progress = DummySignal()
    row = DummySignal()
    done = DummySignal()
    failed = DummySignal()

    def __init__(self, *_args):
        pass

    def isRunning(self):
        return False

    def start(self):
        pass


def pump(ms=700):
    """让补间动画跑完再断言（进度条/统计数字都是动画到位的）。"""
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--theme", choices=("light", "dark"), required=True)
    theme = parser.parse_args().theme
    app = QApplication([])
    app.setStyle("Fusion")
    app.setFont(QFont(ui.FONT_FAMILY, 9))
    window = ui.DemoWindow(dark=(theme == "dark"))
    window.show()
    app.processEvents()
    assert window.empty.isVisible()
    assert window.empty.text() == "选好目录，点开始分析"

    demo = ui.demo
    samples = (
        ("sodium", "fabric", "Modrinth", demo.STATUS_UPGRADE, "1.1"),
        ("iris", "fabric", "Modrinth", demo.STATUS_SAME, "1.0"),
        ("jade", "forge", "名字", demo.STATUS_NAME, "1.1"),
        ("appleskin", "forge", "CurseForge", demo.STATUS_NONE, ""),
        ("mapnotes", "forge", "", demo.STATUS_UNKNOWN, ""),
        ("old-addon", "forge", "", demo.STATUS_ERROR, ""),
    )
    stats = Counter({status: 1 for *_fields, status, _target in samples})
    for modid, loader, source, status, target in samples:
        window.on_row(dict(file=f"{modid}-1.0.jar", loader=loader, modid=modid,
                           version="1.0", new_name=f"{modid}-{target}.jar" if target else "",
                           source=source, status=status))
    window.on_done(stats)
    assert not window.empty.isVisible()

    original_worker = ui.Worker
    try:
        ui.Worker = DummyWorker
        with tempfile.TemporaryDirectory(prefix="mctool-ui-check-") as folder:
            scan_dir = Path(folder)
            (scan_dir / "dummy.jar").touch()
            window.scan_edit.setText(str(scan_dir))
            window.start()

            assert window.rows == [] and window.table.rowCount() == 0
            assert window.empty.isVisible()
            assert window.bar.value() == 0
            assert window.run_btn.text() == "分析中…" and not window.run_btn.isEnabled()
            for control in (window.scan_edit, window.browse_btn, window.target_edit,
                            window.loader_box, window.copy_btn):
                assert not control.isEnabled(), f"分析期间控件仍可用：{control}"
            for key, chip in window.chips.items():
                assert chip.text() == "—  " + window.chip_labels[key], chip.text()

            completed_stats = Counter({status: 0 for *_fields, status, _target in samples})
            completed_stats[demo.STATUS_UPGRADE] = 1
            window.on_done(completed_stats)
            pump(700)
            assert window.run_btn.text() == "开始分析" and window.run_btn.isEnabled()
            for control in (window.scan_edit, window.browse_btn, window.target_edit,
                            window.loader_box, window.copy_btn):
                assert control.isEnabled(), f"分析完成后控件未恢复：{control}"
            assert window.bar.value() == 100
            assert window.chips["up"].text() == "可升级  1"
            assert window.status.text().startswith("完成，共 1 个")
    finally:
        ui.Worker = original_worker

    stats = Counter()
    for batch in range(5):  # 足够多的行，让纵向滚动条实际占位
        for modid, loader, source, status, target in samples:
            name = modid if batch == 0 else f"{modid}-{batch}"
            window.on_row(dict(file=f"{name}-1.0.jar", loader=loader, modid=name,
                               version="1.0", new_name=f"{name}-{target}.jar" if target else "",
                               source=source, status=status))
            stats[status] += 1
    window.on_done(stats)
    table = window.table
    table.selectRow(2)
    app.processEvents()

    assert table.verticalScrollBar().isVisible(), "样本未触发纵向滚动条"
    assert table.horizontalScrollBar().maximum() == 0, "默认窗口需要横向滚动"
    font = QFont(table.font())
    font.setBold(True)
    metrics = QFontMetrics(font)
    for row in range(len(samples)):
        item = table.item(row, table.columnCount() - 1)
        cell = table.visualItemRect(item)
        assert table.viewport().rect().contains(cell), f"状态列超出可见区：{cell}"
        assert cell.width() >= metrics.horizontalAdvance(item.text()) + 16, item.text()
        assert table.rowHeight(row) == 34, f"行高 {table.rowHeight(row)}"

    path = Path(__file__).with_name(f"preview_{theme}.png")
    shot = window.grab()
    assert not shot.isNull() and shot.deviceIndependentSize().toSize() == window.size()
    assert shot.save(str(path)), path
    saved = QImage(str(path))
    assert not saved.isNull() and saved.size() == shot.size(), "PNG 无法解码"
    print(f"{theme}: {saved.width()}x{saved.height()}, {path.stat().st_size} bytes, "
          f"{table.rowCount()} rows, row={table.rowHeight(0)}, status={cell.width()}, "
          f"viewport={table.viewport().width()}, {path.name}")
    window.close()


if __name__ == "__main__":
    main()
