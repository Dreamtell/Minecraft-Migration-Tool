# ui/qt_main/migration.py
"""Qt版迁移执行:后台QThread worker + 进度对话框。

与Tk版(mw_migration.py)的区别:
  - Tk版用 root.after 队列泵把worker线程的日志/进度送回主线程
  - Qt版用信号唤醒主线程，分时派发日志和进度（worker 不碰控件）

调用的core业务层和Tk版完全一致:
  do_backup → prune_legacy_backup → run_migration
"""
import threading
import time
from collections import deque
from pathlib import Path

from PySide6 import QtWidgets, QtCore, QtGui
from ui.qt_data_colors import DataLabel
from ui.qt_win import fit_window
from ui.qt_scenery import Scenery
from utils.i18n import tr, trp


class _MigrationUpdates(QtCore.QObject):
    """留在主线程。只排一次唤醒，不把每个文件都变成两个 Qt 队列事件。"""

    _ready = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self._lock = threading.Lock()
        self._pending = deque()
        self._progress = None
        self._scheduled = False
        self._ready.connect(self._drain, QtCore.Qt.QueuedConnection)

    def post(self, signal, *args, progress=False):
        with self._lock:
            if progress:
                self._progress = (signal, args)  # 累计值，只需最新一条
            else:
                self._pending.append((signal, args))  # 日志和完成通知严格保序
            if self._scheduled:
                return
            self._scheduled = True
        self._ready.emit()

    @QtCore.Slot()
    def _drain(self):
        # QTextEdit 的排版/写盘耗时并不恒定。留时间给视频、按钮、取消点击，
        # 不用 processEvents 嵌套事件循环，也不持锁执行界面槽。
        deadline = time.perf_counter() + 0.003
        for _ in range(32):
            with self._lock:
                if self._progress is not None:
                    signal, args = self._progress
                    self._progress = None
                elif self._pending:
                    signal, args = self._pending.popleft()
                else:
                    self._scheduled = False
                    return
            signal.emit(*args)
            if time.perf_counter() >= deadline:
                break
        QtCore.QTimer.singleShot(1, self._drain)


class MigrationWorker(QtCore.QObject):
    """后台迁移worker。放进QThread里跑,通过信号把进度/日志/结果送回主线程。"""

    # (message, level) —— 一条日志
    log_signal = QtCore.Signal(str, str)
    # (index, filename, size_bytes, step_text) —— 一次进度更新。
    # step 用 str 而非 object:跨线程队列连接传内置类型最稳,object 在部分
    # PySide6 版本要先 qRegisterMetaType,str 则天然支持。
    progress_signal = QtCore.Signal(int, str, float, str)
    # (success, error_message) —— 跑完了
    finished_signal = QtCore.Signal(bool, str)

    def __init__(self, params):
        super().__init__()
        self.params = params
        self.cancel_event = params.get("cancel_event") or threading.Event()
        # 主窗口先构造 worker 再 moveToThread。不能把派发器设成 worker 的子对象。
        self._updates = _MigrationUpdates()

    def _log(self, message, level="INFO"):
        self._updates.post(self.log_signal, str(message), str(level))

    def _progress(self, index, filename, size, step=None):
        """给core当progress_callback。

        core 有两种调用:4参(index,label,bytes,step文案) 和 3参收尾(None,None,None)。
        step 默认值兜住3参调用;index=None 的收尾不emit(进度窗由finished_signal关)。
        """
        if index is not None:
            self._updates.post(self.progress_signal, int(index), str(filename or ""),
                               float(size or 0), str(step or ""), progress=True)

    @QtCore.Slot()
    def run(self):
        """在QThread里执行迁移(镜像Tk版 _run_migration_thread 的流程)。"""
        from core.migrator import (run_migration, do_backup, prune_legacy_backup,
                                    MigrationCancelled)
        p = self.params
        event = self.cancel_event
        success, error_message = False, None
        try:
            if not p["dry_run"]:
                # 备份:迁移会动的部分(mods/config/saves + 其它文件清单)
                do_backup(p["tgt_path"], log_func=self._log,
                          extra_entries=p["extralist"], record_id=p["record_id"],
                          check_cancel=event.is_set)
                if event.is_set():
                    raise MigrationCancelled()
                prune_legacy_backup(p["tgt_path"], log_func=self._log)
            success = run_migration(
                p["src_path"], p["tgt_path"], p["world"], p["modlist"],
                p["configlist"], p["dry_run"], p["overwrite"],
                progress_callback=self._progress, log_callback=self._log,
                check_cancel=event.is_set, record_id=p["record_id"],
                plan=p.get("plan"), rename_marker=p.get("marker"),
                extralist=p["extralist"], extra_overwrite=p["extra_overwrite"])
        except MigrationCancelled:
            self._log(tr("⚠️ 用户取消了迁移"), "WARNING")
        except Exception as error:
            error_message = str(error)
            self._log(trp("❌ 迁移任务失败:{0}", error), "ERROR")
        finally:
            self._updates.post(self.finished_signal, bool(success), error_message or "")

    def cancel(self):
        """请求取消(主线程调,worker通过check_cancel看到)。"""
        self.cancel_event.set()


class PrepareWorker(QtCore.QObject):
    """后台准备:建迁移计划 + 磁盘空间检查(对齐 Tk 版 _prepare_migration)。

    建计划要遍历源目录、stat 每个文件,大整合包要几秒,不能在主线程跑。
    结果通过 finished_signal(object) 送回主线程:
      {"plan": dict, "disk": (够不够, 剩余字节, 需要字节)} 或 {"error": str}
    """

    finished_signal = QtCore.Signal(object)

    def __init__(self, params):
        super().__init__()
        self.params = params

    @QtCore.Slot()
    def run(self):
        import shutil
        from core.migration_plan import build_migration_plan, backup_size
        from core.migrator import MigrationCancelled
        p = self.params
        cancel = p["cancel_event"].is_set
        try:
            plan = build_migration_plan(
                p["src_path"], p["tgt_path"], p["world"], p["modlist"],
                p["configlist"], p["extralist"], p["overwrite"],
                p["extra_overwrite"], p.get("marker"), cancel)
            if p["dry_run"]:
                disk = (True, -1, -1)
            else:
                try:
                    free = shutil.disk_usage(str(p["tgt_path"])).free
                    need = int((plan["total_size"] + backup_size(
                        p["tgt_path"], p["extralist"], cancel)) * 1.2) + 100 * 1024 * 1024
                    disk = (free >= need, free, need)
                except OSError:
                    disk = (True, -1, -1)
            self.finished_signal.emit({"plan": plan, "disk": disk})
        except MigrationCancelled:
            self.finished_signal.emit({"error": tr("用户取消了迁移"), "cancelled": True})
        except Exception as e:
            self.finished_signal.emit({"error": str(e)})


def ask_confirm(parent, info):
    """正式迁移前的二次确认(对齐 Tk 版 ask_migrate_confirm 展示的内容)。返回 bool。"""
    mb = 1024 * 1024
    lines = [
        trp("源:{0}", info["src"]),
        trp("目标:{0}", info["tgt"]),
        trp("存档:{0}", info["world"] or tr("(不迁移存档)")),
        "",
        trp("模组 {0} 个 · config {1} 条 · 其它文件 {2} 条",
            info["mods"], info["configs"], info["extras"]),
        trp("共 {0} 个文件,约 {1:.1f} MB", info["files"], info["size"] / mb),
        "",
        trp("同名模组:{0}", tr("覆盖") if info["overwrite"] else tr("跳过")),
        trp("其它文件同名:{0}",
            tr("覆盖(先备份)") if info["extra_overwrite"] else tr("跳过")),
        "",
        tr("迁移前会先自动备份目标实例,出问题可以在「查看历史」里回滚。"),
    ]
    box = QtWidgets.QMessageBox(parent)
    box.setWindowTitle(tr("确认开始迁移"))
    box.setIcon(QtWidgets.QMessageBox.Question)
    box.setText(tr("即将对目标实例执行真实迁移:"))
    box.setInformativeText("\n".join(lines))
    go = box.addButton(tr("开始迁移"), QtWidgets.QMessageBox.AcceptRole)
    box.addButton(tr("先不开始"), QtWidgets.QMessageBox.RejectRole)
    box.setDefaultButton(go)
    box.exec()
    return box.clickedButton() is go


def show_precheck(parent, result):
    """展示自检结果。有 fail → 拦下返回 False;只有 warn → 问继续与否;否则 True。"""
    items = result.get("items") or []
    fails = [c["text"] for c in items if c.get("level") == "fail"]
    warns = [c["text"] for c in items if c.get("level") == "warn"]
    if fails:
        QtWidgets.QMessageBox.critical(
            parent, tr("迁移前自检没通过"),
            tr("下面这些不解决,迁移跑不起来:") + "\n\n"
            + "\n".join("· " + x for x in fails[:12]))
        return False
    if warns:
        r = QtWidgets.QMessageBox.warning(
            parent, tr("迁移前自检有提醒"),
            tr("这些不影响运行,但结果可能不是你要的:") + "\n\n"
            + "\n".join("· " + x for x in warns[:12]) + "\n\n" + tr("还是要现在开始吗?"),
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.Yes)
        return r == QtWidgets.QMessageBox.Yes
    return True


class ProgressDialog(QtWidgets.QDialog):
    """迁移进度对话框(非模拟运行时显示)。

    对应Tk版的 ui/dialogs.ProgressWindow,但用Qt原生控件。

    和 Tk 版的两点区别都是为了让「迁移期间还能切页」成立(用户要求):

    1. **非模态**。以前这里是 setModal(True):复制文件期间整个主窗口收不到鼠标事件,
       用户连页签都切不了,想看一眼别的清单只剩「关掉进度窗」这一条路。
    2. **跟着主窗口浮**(Qt.Tool)。所属关系交给窗口管理器,它天然盖在主窗口之上、
       跟着主窗口一起最小化;但**不设** WindowStaysOnTopHint —— 那个是
       WS_EX_TOPMOST,会让它跑到别的程序(浏览器、微信)上面去,并不是想要的效果。
    """

    def __init__(self, parent, total_files, total_size, theme=None):
        # Qt.Tool:主窗口的附属窗(不进任务栏、不抢焦点、永远在主窗口之上);
        # 只留标题栏 + 关闭按钮,和 Tk 的 Toplevel 一致
        super().__init__(parent, QtCore.Qt.Tool
                         | QtCore.Qt.WindowTitleHint
                         | QtCore.Qt.WindowCloseButtonHint)
        self.theme = theme or {}
        self.total_files = total_files
        self.total_size = max(1, total_size)
        self._cancel_cb = None
        # 迁移还在跑时关窗不算取消(见 closeEvent);结束时由调用方 mark_done()
        self._running = True
        self.setWindowTitle(tr("迁移进度"))
        fit_window(self, 480, 200, 560, 260)
        self.setModal(False)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        self.step_label = DataLabel(tr("准备中..."), self)
        f = self.step_label.font()
        f.setBold(True)
        self.step_label.setFont(f)
        layout.addWidget(self.step_label)

        self.file_label = DataLabel(self, data_kind="path")
        self.file_label.setWordWrap(True)
        layout.addWidget(self.file_label)

        self.bar = QtWidgets.QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        layout.addWidget(self.bar)

        self.stats_label = DataLabel(trp("0 / {0} 个文件", total_files), self)
        layout.addWidget(self.stats_label)

        # 点 ✕ 时的就地提示(默认不占位)。文案复用 i18n 里已有的那条 ——
        # utils/i18n.py 是公共层,新串得走那边的翻译表,这里不擅自加键。
        self.hint_label = QtWidgets.QLabel("")
        hint_font = self.hint_label.font()
        hint_font.setBold(True)
        self.hint_label.setFont(hint_font)
        self.hint_label.setWordWrap(True)
        self.hint_label.setVisible(False)
        layout.addWidget(self.hint_label)

        btn_row = QtWidgets.QHBoxLayout()
        self.scene = Scenery("railway", self.theme, 60)
        btn_row.addWidget(self.scene, 1)
        self.cancel_btn = QtWidgets.QPushButton(tr("取消迁移"))
        self.cancel_btn.clicked.connect(self._on_cancel)
        btn_row.addWidget(self.cancel_btn)
        layout.addLayout(btn_row)
        self.set_theme(self.theme)

    def set_theme(self, theme):
        """迁移期间允许切换主题，当前与后续进度使用同一套颜色。"""
        self.theme = theme or {}
        for label in (self.step_label, self.file_label, self.stats_label):
            label.set_theme(self.theme)
        self.hint_label.setStyleSheet(f"color: {self.theme.get('fail_fg', '#c62828')};")
        self.scene.set_theme(self.theme)

    def set_cancel_callback(self, cb):
        self._cancel_cb = cb

    def mark_done(self):
        """迁移真的结束了(成功/失败/取消都算):之后 close() 才关得掉。

        必须在 close() 之前调 —— closeEvent 靠它区分「用户误点 ✕」和「收尾关窗」。
        """
        self._running = False

    def _on_cancel(self):
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.setText(tr("正在取消..."))
        if self._cancel_cb:
            self._cancel_cb()

    @QtCore.Slot(int, str, float, str)
    def update_progress(self, index, filename, size, step):
        """收到worker的进度信号(已在主线程)。"""
        pct = int(min(100, index * 100 / max(1, self.total_files)))
        self.bar.setValue(pct)
        if step:
            self.step_label.setText(str(step))
        self.file_label.setText(filename)
        self.stats_label.setText(trp("{0} / {1} 个文件", index, self.total_files))

    FINISH_HOLD_MS = 150

    def finish(self, on_done=None):
        """成功收尾:把条推到 100%、文件数写满,停一小会儿让这一帧真画出来再回调。

        最后几次进度信号和 finished 信号挨得很近,直接关窗用户只看到条走到 2/3 就没了。
        """
        self._running = False          # 收尾阶段允许关窗(见 closeEvent)
        self.bar.setValue(100)
        self.stats_label.setText(trp("{0} / {1} 个文件", self.total_files, self.total_files))
        self.cancel_btn.setEnabled(False)
        self._hide_hint()
        self.repaint()
        if on_done is not None:
            QtCore.QTimer.singleShot(self.FINISH_HOLD_MS, on_done)

    def _hide_hint(self):
        try:
            if self.hint_label.isVisible():
                self.hint_label.setVisible(False)
        except RuntimeError:            # 底层 C++ 对象已销毁
            pass

    def closeEvent(self, event):
        """点 ✕ **不再等于取消迁移**(模态时代的老语义)。

        Tk 版(ui/dialogs.ProgressWindow.on_close_request)是弹一次 askyesno 再决定要不要
        取消;这里改成更硬的「直接不关」+ 就地提示:非模态窗随时可能被误点,再弹一个
        确认框只会把用户正在做的别的事打断两次。真正的取消只认「取消迁移」按钮。

        迁移已经结束(mark_done / finish 之后)就照常关 —— _on_migration_finished
        收尾时正是走这条路。
        """
        if self._running:
            # 文案由 i18n 里已有的两条拼出来(公共层的键不在这个文件的改动范围内):
            # 中文「迁移进行中，暂不能关闭。」/ 英文「A migration is running, so you
            # cannot Close yet.」
            self.hint_label.setText(trp("迁移进行中，暂不能{0}。", tr("关闭")))
            self.hint_label.setVisible(True)
            # 语言无关的引导:焦点落到「取消迁移」上,用户一眼看到该点哪个
            self.cancel_btn.setFocus()
            event.ignore()
            return
        event.accept()

