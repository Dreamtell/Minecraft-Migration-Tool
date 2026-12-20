"""Qt 任务与动态背景争用的回归：冷解析隔离，日志积压时仍能画出新帧。"""
import json
import os
import queue
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))


def setUpModule():
    global app
    from _testcfg import use_temp_config, install_qt_autorelease
    cfg = use_temp_config("mctool-task-video-")
    cfg.write_text('{"language":"zh","net_float_on":false}', encoding="utf-8")
    os.environ.update(MCTOOL_LANG="zh", MCTOOL_SECRET_FILE=str(cfg.with_name("secret.json")))
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    install_qt_autorelease()


class TaskResponsivenessTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.src, self.dst = Path(temp.name) / "src", Path(temp.name) / "dst"
        for root in (self.src, self.dst):
            (root / "mods").mkdir(parents=True)

    def _make_mods(self, root):
        names = [f"demo{i}.jar" for i in range(40)]
        for name in names:
            with zipfile.ZipFile(root / "mods" / name, "w") as jar:
                jar.writestr("fabric.mod.json", json.dumps({"id": name[:-4], "version": "1.0"}))
        return names

    def test_cold_diff_parses_outside_ui_process_and_warm_scan_reuses_cache(self):
        from core import scanner
        names = self._make_mods(self.src)
        progress = queue.Queue()
        # 与主窗一样由后台线程发起。只记录本进程的解析，子进程仍读真正的 JAR。
        with ThreadPoolExecutor(1) as worker, mock.patch.object(
                scanner, "get_mod_metadata", wraps=scanner.get_mod_metadata) as local:
            rows = worker.submit(scanner.scan_mod_differences, self.src, self.dst,
                                 progress, len(names)).result(timeout=30)
            self.assertEqual({r[5] for r in rows}, {n[:-4] for n in names})
            self.assertEqual([progress.get_nowait()[0] for _ in names], list(range(1, len(names) + 1)))
            self.assertIsNone(progress.get_nowait())
            self.assertEqual(local.call_count, 0, "JAR 解析仍在和视频线程抢 GIL")
            with mock.patch("concurrent.futures.ProcessPoolExecutor") as pool:
                warm = worker.submit(scanner.scan_mod_differences, self.src, self.dst).result(10)
                self.assertEqual(rows, warm)
                local.assert_not_called()
                # 只让第一项失效，不能为单个文件开进程，也不能让它跳到列表末尾。
                first = Path(rows[0][-1])
                mtime = first.stat().st_mtime_ns + 1_000_000_000
                os.utime(first, ns=(mtime, mtime))
                mixed = worker.submit(scanner.scan_mod_differences, self.src, self.dst).result(10)
                self.assertEqual(rows, mixed)
                pool.assert_not_called()
                local.assert_called_once_with(first)

    def test_process_failure_retries_only_undelivered_jars(self):
        from core import scanner
        names = self._make_mods(self.src)
        paths = [self.src / "mods" / name for name in names]
        first = Future()
        first.set_result([(path.stem, "1.0", "Fabric") for path in paths[:scanner._PARSE_BATCH]])
        with ThreadPoolExecutor(1) as worker, mock.patch("concurrent.futures.ProcessPoolExecutor") as pool, \
                mock.patch.object(scanner, "get_mod_metadata", wraps=scanner.get_mod_metadata) as local:
            pool.return_value.__enter__.return_value.submit.side_effect = [first, OSError("unavailable")]
            parsed = worker.submit(list, scanner.iter_mod_metadata(paths)).result(10)
            self.assertEqual([row[0] for row in parsed], [path.stem for path in paths])
            self.assertEqual([call.args[0] for call in local.call_args_list], paths[scanner._PARSE_BATCH:])

    def test_target_index_stops_when_cancelled_during_parsing(self):
        from core import scanner, migrator
        self._make_mods(self.dst)
        cancel = threading.Event()

        def cancel_after_one(path):
            cancel.set()
            return path.stem, "1.0", "Fabric"

        with mock.patch.object(scanner, "get_mod_metadata", side_effect=cancel_after_one) as parse:
            with self.assertRaises(migrator.MigrationCancelled):
                migrator.index_modids(self.dst / "mods", cancel.is_set)
            self.assertEqual(parse.call_count, 1)

    def test_prepare_and_target_index_share_isolated_parsing(self):
        from core import scanner, migrator, migration_plan
        names = self._make_mods(self.src)
        self._make_mods(self.dst)
        with ThreadPoolExecutor(1) as worker, mock.patch.object(
                scanner, "get_mod_metadata", wraps=scanner.get_mod_metadata) as local:
            plan = worker.submit(migration_plan.build_migration_plan,
                                 self.src, self.dst, "", names, []).result(30)
            index = worker.submit(migrator.index_modids, self.dst / "mods").result(30)
            self.assertEqual([item["src"].name for item in plan["files"]], names)
            self.assertEqual(set(index), {n[:-4] for n in names})
            for item in plan["files"]:
                self.assertEqual(migrator._modid_of(item["src"]), item["src"].stem)
            self.assertEqual(local.call_count, 0)

    def test_video_paints_before_burst_finishes_without_losing_logs(self):
        from PySide6 import QtCore, QtGui
        from ui.qt_main import backdrop
        from ui.qt_main.window import QtMainWindow
        if not hasattr(backdrop, "_VideoWorker"):
            self.skipTest("此版本主窗只支持静态背景")
        with mock.patch.object(QtMainWindow, "_probe_network"):
            win = QtMainWindow()
        win.setAttribute(QtCore.Qt.WA_DontShowOnScreen)
        win.show()
        bd = backdrop.install(win, path="")
        app.processEvents()
        # 使用真正的最新帧投递、绘制和主窗日志槽，不依赖本机视频文件/解码器。
        video = backdrop._VideoWorker(None)
        bd._video_worker, bd._video_active = video, True
        video.frameReady.connect(bd._on_worker_frame, QtCore.Qt.QueuedConnection)
        painted = []

        class Watch(QtCore.QObject):
            def eventFilter(self, obj, ev):
                if ev.type() == QtCore.QEvent.Paint and not bd._video_img.isNull() and not painted:
                    painted.append(win.log_text.toPlainText().count("file-"))
                return False

        watch = Watch()
        bd.installEventFilter(watch)
        sent = threading.Event()
        lines = [f"file-{n:04}" for n in range(180)]
        progress = []

        class Receiver(QtCore.QObject):
            @QtCore.Slot(int, str, float, str)
            def update_progress(self, index, name, size, step):
                progress.append((index, name, size))

        receiver = Receiver()

        def burst(*args, log_callback, progress_callback, **kwargs):
            for i, name in enumerate(lines, 1):
                log_callback(name, "SUCCESS")
                progress_callback(i, name, i, "step")
            progress_callback(None, None, None)
            frame = QtGui.QImage(32, 18, QtGui.QImage.Format_RGB32)
            frame.fill(QtCore.Qt.green)
            video._emit_latest(frame)
            sent.set()
            return True

        params = dict(src_path=self.src, tgt_path=self.dst, world="", modlist=[], configlist=[],
                      extralist=[], dry_run=True, overwrite=False, extra_overwrite=True,
                      cancel_event=threading.Event(), record_id="video-test")
        try:
            with mock.patch("core.migrator.run_migration", burst):
                win._launch_migration(params, len(lines), len(lines))
                # 先让所有消息积压，再泵事件；断言事件顺序而非机器相关的绝对耗时。
                win._worker.progress_signal.connect(receiver.update_progress)
                self.assertTrue(sent.wait(5))
                deadline = time.monotonic() + 10
                while (win._migration_running or not painted) and time.monotonic() < deadline:
                    app.processEvents(QtCore.QEventLoop.AllEvents, 10)
                    time.sleep(.001)
            self.assertFalse(win._migration_running)
            self.assertTrue(painted)
            self.assertEqual(progress, [(len(lines), lines[-1], len(lines))])
            self.assertLess(painted[0], len(lines), "日志一次刷到底才允许背景重绘")
            text = win.log_text.toPlainText().splitlines()
            self.assertEqual([s for s in text if s.startswith("file-")], lines)
            tail = text[text.index(lines[-1]) + 1:]
            self.assertIn("模拟运行完成", "\n".join(tail))
            self.assertNotIn("✅ 迁移完成", tail)
        finally:
            if win._worker_thread is not None:
                win._worker_thread.quit()
                win._worker_thread.wait(5000)
            bd._video_worker, bd._video_active = None, False
            backdrop.uninstall(win)
            win._close_session_log()
            win.hide()
            win.deleteLater()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
