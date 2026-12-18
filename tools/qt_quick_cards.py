"""独立模组卡片实验。python tools/qt_quick_cards.py [--mods 目录] [--light]
加 --benchmark 交替测量两种列表。只记录应用侧帧间隔，不代表屏幕实际显示帧率。
"""
import argparse
import os
from pathlib import Path
import statistics
import sys
import time

if __name__ == "__main__":
    from _testcfg import use_temp_config

    use_temp_config("mctool-quick-")
    os.environ["MCTOOL_LANG"] = "zh"

from PySide6 import QtCore as C, QtGui as G, QtQuick as Q, QtWidgets as W

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))
from ui import qt_big_view as big
from ui.qt_mod_style import cards_qss, fallback_icon
from utils.theme import DARK_THEME, LIGHT_THEME


WHEEL_STEP = 60  # 逻辑像素，两个实验窗口用同一距离。


def demo():
    names = ("群星地图", "远景优化", "暮色森林", "机械工坊", "云间小屋", "旅人背包")
    store = big.Store([f"mod-{i:04}.jar" for i in range(600)], True, "", False)
    for i, item in enumerate(store.items):
        item.apply(dict(cn=f"{names[i % len(names)]} {i:04}", version=f"1.20.{i % 7}",
                        desc="演示模组 · 用于对照连续滚动时的文字和图标表现",
                        tags=["Fabric", ("探索", "优化", "建筑")[i % 3]], status="✅ 存在"))
    return store


class Cards(C.QAbstractListModel):
    selectionChanged = C.Signal()
    Card = int(C.Qt.UserRole) + 1

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.icons = {}
        store._signals.batch.connect(self.refresh)

    def roleNames(self):
        return {self.Card: b"card"}

    def rowCount(self, parent=C.QModelIndex()):
        return 0 if parent.isValid() else len(self.store.order)

    def data(self, index, role):
        if role != self.Card or not index.isValid() or index.row() >= self.rowCount():
            return None
        it = self.store.at(index.row())
        if it.icon_path:
            icon = C.QUrl.fromLocalFile(str(it.icon_path)).toString()
        else:
            key = (it.title[:1], sum(map(ord, it.title)) % 6)
            if key not in self.icons:
                buf = C.QBuffer()
                buf.open(C.QIODevice.WriteOnly)
                fallback_icon(it.title).save(buf, "PNG")
                self.icons[key] = "data:image/png;base64," + bytes(buf.data().toBase64()).decode()
            icon = self.icons[key]
        return dict(title=it.title, file=it.name, checked=it.checked, icon=icon,
                    description=it.desc, version=str(it.version), tags=list(it.tags[:3]),
                    status=it.status, path=it.path)

    @C.Slot(object, object)
    def refresh(self, cancel, batch):
        if cancel.is_set():
            return
        self.store.take_dirty()
        for item, _, _ in batch:
            row = self.store.row_of(item)
            if row >= 0:
                self.dataChanged.emit(self.index(row), self.index(row), [self.Card])

    @C.Property(int, notify=selectionChanged)
    def selected(self):
        return len(self.store.selected_items())

    @C.Slot(int, result="QVariantMap")
    def details(self, row):
        return self.data(self.index(row), self.Card) or {}

    @C.Slot(int)
    def toggle(self, row):
        if 0 <= row < self.rowCount():
            self.store.toggle(row)
            self.dataChanged.emit(self.index(row), self.index(row), [self.Card])
            self.selectionChanged.emit()

    @C.Slot(str)
    def search(self, query):
        self.beginResetModel()
        self.store.query = query
        self.store.rebuild()
        self.endResetModel()


def quick(store, theme):
    view = Q.QQuickView()
    view.setResizeMode(Q.QQuickView.SizeRootObjectToView)
    view.setTitle("模组卡片 · Qt Quick 实验")
    view.cards = Cards(store, view)
    view.setInitialProperties(dict(cards=view.cards, colors=theme, pitch=big.CARD_H,
                                   wheelStep=WHEEL_STEP, monitor=view.screen()))
    view.setSource(C.QUrl.fromLocalFile(str(Path(__file__).with_name("QuickCards.qml"))))
    if not view.rootObject():
        raise RuntimeError(str(view.errors()))
    root = view.rootObject()
    view.screenChanged.connect(lambda screen: root.setProperty("monitor", screen))
    view.setMinimumSize(C.QSize(520, 320))
    view.resize(1000, 660)
    return view


class ComparisonCards(big.SmoothCards):
    def wheel_px(self):
        return WHEEL_STEP


def widgets(store, theme):
    view = ComparisonCards()
    view.setModel(big.CardModel(store, view))
    view.setUniformItemSizes(True)
    view.setVerticalScrollMode(W.QAbstractItemView.ScrollPerPixel)
    view.setSelectionMode(W.QAbstractItemView.NoSelection)
    view.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
    view.setMouseTracking(True)
    view.setItemDelegate(big.CardDelegate(store, theme, view))
    view.setStyleSheet(cards_qss(theme, theme["card_sel_bar"]))
    view.setWindowTitle("模组卡片 · QWidget 对照")
    view.resize(976, 588)
    return view


def wait(ms):
    loop = C.QEventLoop()
    C.QTimer.singleShot(ms, loop.quit)
    loop.exec()


def wheel(target, angle=-120, pixels=0):
    point = C.QPointF(100, 120)
    C.QCoreApplication.sendEvent(target, G.QWheelEvent(
        point, target.mapToGlobal(point), C.QPoint(0, pixels), C.QPoint(0, angle),
        C.Qt.NoButton, C.Qt.NoModifier, C.Qt.NoScrollPhase, False))


class Recorder(C.QObject):
    def __init__(self, position):
        super().__init__()
        self.position = position
        self.samples = []

    @C.Slot()
    def record(self):
        now = time.perf_counter()
        pos = self.position()
        if not self.samples or self.samples[-1][1] != pos:
            self.samples.append((now, pos))

    def eventFilter(self, obj, event):
        if event.type() == C.QEvent.Paint:
            self.record()
        return False


def measure(view, count=24):
    if isinstance(view, Q.QQuickView):
        target = view
        recorder = Recorder(lambda: view.rootObject().property("offset"))
        view.frameSwapped.connect(recorder.record, C.Qt.QueuedConnection)
        name = "Quick " + view.rendererInterface().graphicsApi().name
    else:
        target = view.viewport()
        recorder = Recorder(view.verticalScrollBar().value)
        target.installEventFilter(recorder)
        name = "Widgets paint"
    wheel(target)
    wait(400)
    recorder.samples.clear()
    recorder.record()
    timers = []
    for i in range(count):
        timer = C.QTimer()
        timer.setTimerType(C.Qt.PreciseTimer)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: wheel(target))
        timer.start(70 * i)
        timers.append(timer)
    wait(70 * count + 350)
    samples = recorder.samples
    hz = view.screen().refreshRate() or 60
    distance = samples[-1][1] - samples[0][1]
    if len(samples) < 3 or abs(distance - count * WHEEL_STEP) > 1:
        raise RuntimeError(f"{name}: unexpected travel {distance}, {len(samples)} samples")
    dt = sorted((b[0] - a[0]) * 1000 for a, b in zip(samples[1:], samples[2:]))
    # 去掉起步和收尾各 150ms，统计匀速阶段可见位置的跳幅。
    middle = [pos for stamp, pos in samples if samples[0][0] + .15 < stamp < samples[-1][0] - .15]
    steps = sorted(b - a for a, b in zip(middle, middle[1:]))
    if not steps:
        raise RuntimeError("Too few samples")
    print(f"{name} {hz:g}Hz {distance:.1f}px frames={len(dt)+1} "
          f"median={statistics.median(dt):.2f} p95={dt[int(.95 * len(dt))]:.2f} "
          f"max={max(dt):.2f}ms >1.5T={sum(d > 1500 / hz for d in dt)} "
          f"step_p95={steps[int(.95 * len(steps))]:.2f}px step_sd={statistics.pstdev(steps):.2f}px",
          flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--light", action="store_true")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--mods", type=Path)
    modes.add_argument("--benchmark", action="store_true")
    args = parser.parse_args()
    if args.mods and not args.mods.is_dir():
        parser.error("请指定有效的模组目录")
    app = W.QApplication([])
    theme = LIGHT_THEME if args.light else DARK_THEME
    if args.benchmark:
        app.setQuitOnLastWindowClosed(False)
        for factory in (quick, widgets, widgets, quick, quick, widgets):
            view = factory(demo(), theme)
            view.show()
            wait(750)
            measure(view)
            view.close()
            view.deleteLater()
            wait(100)
        return 0
    if args.mods:
        files = sorted(str(p.resolve()) for p in args.mods.glob("*.jar") if p.is_file())
        store = big.Store(files, True, "", False)
    else:
        store = demo()
    view = quick(store, theme)
    view.show()
    if args.mods:
        store.scan_all()
    print("Qt Quick", view.rendererInterface().graphicsApi().name, flush=True)
    result = app.exec()
    store.cancel_scan()
    return result


if __name__ == "__main__":
    sys.exit(main())
