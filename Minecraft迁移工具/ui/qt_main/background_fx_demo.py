"""独立 Qt 鼠标互动背景实验台。直接运行本文件，或在产品目录执行

    python -m ui.qt_main.background_fx_demo
    python -m ui.qt_main.background_fx_demo --scene pond --clean --shot pond.png
    python -m ui.qt_main.background_fx_demo --zone deepseek

1–3 / 方向键切换，空格暂停，F 切换纯净预览，Esc / 右键返回，F3 显示绘制帧率。
"""
from __future__ import annotations

import argparse
from functools import lru_cache
from importlib import import_module
from math import sqrt
import os
from pathlib import Path
import sys
from time import perf_counter

HERE = Path(__file__).resolve().parent
if not __package__:  # IDE 直接运行时，也能找到项目的显示时钟和可选 GPU 画布。
    sys.path.insert(0, str(HERE.parents[1]))
    for portable in (HERE.parents[1] / "_qt", HERE.parents[2] / "_qt"):
        if portable.is_dir():
            sys.path.append(str(portable))

from PySide6 import QtCore as C, QtGui as G, QtWidgets as Q

from ui import qt_gpu
from ui.qt_scroll_clock import DisplayClock

if __package__:
    from . import background_fx as fx
else:
    import background_fx as fx

if sys.platform == "win32":
    from ctypes.wintypes import MSG


ZONES = {"gpt": ("GPT", "#8fead6"), "deepseek": ("DeepSeek", "#85b5ff"),
         "claude": ("Claude", "#ffad88")}
PROMPTS = HERE.parents[2] / "docs" / "BACKGROUND_FX_PROMPTS.md"


@lru_cache(maxsize=3)
def scenes(zone):
    """只加载三个确定的本地模块。尚未创作的分区展示其提示词。"""
    if zone not in ZONES:
        raise ValueError(zone)
    name = f"{fx.__name__}.{zone}"
    try:
        variants = import_module(name).SCENES
    except ModuleNotFoundError as exc:
        if exc.name != name or zone == "gpt":
            raise
        return ()
    if len(variants) != 3 or len({s.key for s in variants}) != 3:
        raise ValueError(f"{zone} 区应提供三个不同的场景")
    return variants


def prompt_for(zone):
    text = PROMPTS.read_text(encoding="utf-8")
    return text.split(f"## {ZONES[zone][0]}\n", 1)[1].split("\n## ", 1)[0].strip()


def _load_preview_fonts():
    # Windows 的 offscreen 平台不枚举系统字体，需为截图显式提供中文字形。
    if sys.platform == "win32" and Q.QApplication.platformName() == "offscreen":
        fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
        for name in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf", "segoeuib.ttf", "NotoSerifSC-VF.ttf"):
            G.QFontDatabase.addApplicationFont(str(fonts / name))


def _font(size, bold=False, family="Microsoft YaHei UI"):
    font = G.QFont(family)
    font.setPixelSize(size)
    font.setWeight(G.QFont.DemiBold if bold else G.QFont.Normal)
    return font


def _icon(kind):
    pix = G.QPixmap(72, 72)
    pix.fill(C.Qt.transparent)
    with G.QPainter(pix) as p:
        p.scale(3, 3)
        p.setRenderHint(G.QPainter.Antialiasing)
        p.setPen(G.QPen(G.QColor("#e2e8f1"), 1.9, C.Qt.SolidLine, C.Qt.RoundCap, C.Qt.RoundJoin))
        if kind == "logo":
            p.setPen(C.Qt.NoPen)
            p.setBrush(G.QColor("#8fead6"))
            p.drawEllipse(C.QPointF(16.8, 5.2), 2.7, 2.7)
            for y, color in ((0, "#80ccff"), (4, "#8fead6")):
                path = G.QPainterPath(C.QPointF(1, 15 + y))
                path.cubicTo(6, 15 + y, 6, 5 + y, 12, 9 + y)
                path.cubicTo(16, 12 + y, 18, 14 + y, 23, 9 + y)
                path.cubicTo(18, 19 + y, 13, 12 + y, 10, 12 + y)
                path.cubicTo(7, 12 + y, 6, 17 + y, 1, 15 + y)
                p.fillPath(path, G.QColor(color))
        elif kind == "pause":
            p.setPen(G.QPen(G.QColor("#e2e8f1"), 3, C.Qt.SolidLine, C.Qt.RoundCap))
            for x in (8, 16):
                p.drawLine(x, 5, x, 19)
        elif kind == "play":
            p.setBrush(G.QColor("#e2e8f1"))
            p.drawPolygon(G.QPolygon([C.QPoint(6, 4), C.QPoint(19, 12), C.QPoint(6, 20)]))
        elif kind == "expand":
            p.translate(12, 12)
            for _ in range(4):
                p.drawLine(-8, -8, -3, -8)
                p.drawLine(-8, -8, -8, -3)
                p.rotate(90)
    return G.QIcon(pix)


class _Thumb(Q.QAbstractButton):
    def __init__(self, scene, number, accent, parent):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(C.Qt.PointingHandCursor)
        self.setAccessibleName(scene.title)
        self.setText(f"{number}    {scene.title}")
        self.setToolTip(f"{scene.title}（{number}）")
        self.accent = G.QColor(accent)
        self.image = fx.Surface(scene(), C.QSize(320, 180)).frame

    def paintEvent(self, event):
        active = self.isChecked()
        with G.QPainter(self) as p:
            p.setRenderHints(G.QPainter.Antialiasing | G.QPainter.SmoothPixmapTransform)
            outer = C.QRectF(1, 1, self.width() - 2, self.height() - 2)
            bounds = outer.adjusted(4, 4, -4, -4)
            path = G.QPainterPath()
            path.addRoundedRect(bounds, 7, 7)
            p.setClipPath(path)
            p.drawImage(bounds, self.image)
            shade = G.QLinearGradient(0, 0, 0, bounds.bottom())
            shade.setColorAt(0, G.QColor(4, 9, 18, 0 if active or self.underMouse() else 55))
            shade.setColorAt(.52, G.QColor(4, 9, 18, 5))
            shade.setColorAt(1, G.QColor(3, 7, 15, 228))
            p.fillRect(bounds, shade)
            p.setFont(_font(12 if self.width() < 128 else 13, True))
            p.setPen(C.Qt.white)
            p.drawText(bounds.adjusted(0, 0, 0, -6), C.Qt.AlignBottom | C.Qt.AlignHCenter, self.text())
            p.setClipping(False)
            if active or self.underMouse() or self.hasFocus():
                p.setPen(G.QPen(self.accent if active else C.Qt.white, 2 if active else 1.2))
                p.drawRoundedRect(outer, 10, 10)


class _Caption(Q.QWidget):
    """标题和底部渐变放在前景，画布更新时无需逐帧重排文字。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(C.Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        stage = self.parentWidget()
        if stage.scene is None:
            return
        with G.QPainter(self) as p:
            w, h = stage.width(), stage.height()
            p.translate(0, self.height() - h)
            margin = max(20, min(44, w // 27))
            small = w < 900 or h < 500
            fade = G.QLinearGradient(0, h, 0, h - (183 if small else 233))
            fade.setColorAt(0, G.QColor(4, 9, 20, 238))
            fade.setColorAt(.57, G.QColor(4, 9, 20, 112))
            fade.setColorAt(1, G.QColor(4, 9, 20, 0))
            p.fillRect(0, max(0, h - 234), w, 234, fade)
            baseline = h - margin - 4
            font = _font(11 if small else 12, True, "Segoe UI")
            font.setLetterSpacing(G.QFont.AbsoluteSpacing, 2.4)
            p.setFont(font)
            p.setPen(G.QColor(ZONES[stage.zone][1]))
            p.drawText(margin + 1, baseline - (75 if small else 94),
                       f"{stage.index + 1:02d}  ──  {stage.scene.subtitle}")
            p.setFont(_font(34 if small else 44, True, "Noto Serif SC"))
            p.setPen(C.Qt.white)
            p.drawText(margin, baseline - (30 if small else 34), stage.scene.title)
            p.setFont(_font(13 if small else 14))
            p.setPen(G.QColor("#e2e9f0"))
            p.drawText(margin + 1, baseline, f"{stage.scene.move_hint}    ·    {stage.scene.click_hint}")


class _Stage(Q.QWidget):
    """鼠标事件只记位置。仅当前场景在可见且非移窗时使用一只帧时钟。"""

    def __init__(self):
        super().__init__()
        self.setAttribute(C.Qt.WA_OpaquePaintEvent)
        self.setMouseTracking(True)
        self.scene = self.surface = self.pointer = None
        self.index = 0
        self.zone = ""
        self.thumbs = []
        self.paused = self.clean = self.native_drag = False
        self.timer = DisplayClock(self)
        self.timer.timeout.connect(self._tick)
        self.pending = False
        self._fresh = False
        self._snapshot = None
        self.canvas = qt_gpu.attach(self, self._paint_gl, "BACKGROUND_FX", allow_auto=True)
        if self.canvas is not None:
            self.canvas.setUpdateBehavior(self.canvas.UpdateBehavior.PartialUpdate)
            self.canvas.setAutoFillBackground(False)
        self.caption = _Caption(self)
        self.meter = Q.QLabel(self)
        self.meter.setAttribute(C.Qt.WA_TransparentForMouseEvents)
        self.meter.setStyleSheet("background: rgba(9,17,28,192); color: #b7ffe6; border-radius: 9px;")
        self.meter.setAlignment(C.Qt.AlignCenter)
        self.meter.setFont(_font(13, True, "Segoe UI"))
        self.meter.setFixedSize(130, 32)
        self.meter.hide()
        # 非原生移窗、键盘移动和连续 resize 只在安静下来后调整视口。
        self.settle = C.QTimer(self, singleShot=True, interval=90)
        self.settle.timeout.connect(self.sync)
        self.hint = Q.QLabel("Esc 或右键返回    ·    F11 切换全屏", self)
        self.hint.setAttribute(C.Qt.WA_TransparentForMouseEvents)
        self.hint.setStyleSheet("background: rgba(9, 17, 28, 202); color: white;"
                                "border-radius: 16px; padding: 7px 17px;")
        self.hint.hide()
        self.hint_timer = C.QTimer(self, singleShot=True, interval=2100)
        self.hint_timer.timeout.connect(self.hint.hide)

    def select(self, zone, index):
        group = scenes(zone)
        if zone != self.zone:
            self.zone = zone
            for thumb in self.thumbs:
                thumb.hide()
                thumb.deleteLater()
            self.thumbs = []
            for i, scene in enumerate(group):
                button = _Thumb(scene, i + 1, ZONES[zone][1], self)
                button.clicked.connect(lambda checked=False, n=i: self.select(self.zone, n))
                self.thumbs.append(button)
            self._arrange()
        if self.scene is None or type(self.scene) is not group[index]:
            self.index = index
            self.scene = group[index]()
            # 缩放途中切换时，先保留最后一帧，等新视口稳定后一起替换。
            self.pointer = None
        for i, thumb in enumerate(self.thumbs):
            thumb.setChecked(i == index)
        self.caption.update()
        self.sync()

    def _arrange(self):
        self.caption.setGeometry(0, self.height() - 234, self.width(), 234)
        self.caption.setVisible(not self.clean)
        self.meter.move(self.width() - self.meter.width() - 18, 18)
        if self.clean:
            self.hint.adjustSize()
            self.hint.move((self.width() - self.hint.width()) // 2, 22)
        w = max(102, min(146, self.width() // 8))
        h, gap = round(.62 * w), 8
        margin = max(20, min(44, self.width() // 27))
        for i, thumb in enumerate(self.thumbs):
            x = self.width() - margin - w - (len(self.thumbs) - i - 1) * (w + gap)
            thumb.setGeometry(x, self.height() - margin - h, w, h)
            thumb.setVisible(not self.clean)

    def _target_size(self):
        # 兼顾高分屏和超大窗口，帧缓冲上限约 230 万像素。文字与按钮始终按屏幕 DPR 绘制。
        factor = min(self.devicePixelRatioF(), sqrt(2_304_000 / max(1, self.width() * self.height())))
        return C.QSize(max(1, round(self.width() * factor)), max(1, round(self.height() * factor)))

    def sync(self):
        if (not self.isVisible() or self.window().isMinimized() or self.scene is None
                or self.settle.isActive() or self.native_drag):
            self._stop()
            return
        size = self._target_size()
        if self.surface is None or self.surface.scene is not self.scene or self.surface.size != size:
            self.surface = fx.Surface(self.scene, size)
            self._fresh = True
            self.pending = False
            self.update()
        if qt_gpu.active(self.canvas):
            if self.canvas.isHidden() or self.canvas.size() != self.size():
                self._fresh = True
                self.canvas.setGeometry(self.rect())
                self.canvas.show()
            if self._fresh:
                self.canvas.update()
        self._snapshot = None
        if self.paused:
            self._stop()
        else:
            if not self.timer.isActive():
                self.last_tick = perf_counter()
                self._meter_start, self._frames = self.last_tick, 0
            self.timer.follow(self.window())

    def _stop(self):
        self.timer.stop()
        self.pending = False
        if self.meter.isVisible():
            self.meter.setText("已暂停" if self.paused else "－ FPS")

    def toggle_meter(self):
        self._meter_start, self._frames = perf_counter(), 0
        self.meter.setText("已暂停" if self.paused else "测量中")
        self.meter.setVisible(self.meter.isHidden())

    def _tick(self):
        # 只请求一次更新。Qt 合并多次唤醒时，不计算无法呈现的中间帧。
        if not self.timer.isActive() or self.pending:
            return
        self.pending = True
        if qt_gpu.active(self.canvas) and not self.canvas.isHidden():
            self.canvas.update()
        else:
            self.update()

    def _advance(self, backend):
        now = perf_counter()
        self.scene.advance(now - self.last_tick, self.pointer)
        self.last_tick = now
        self.pending = False
        if self.meter.isVisible():
            self._frames += 1
            elapsed = now - self._meter_start
            if elapsed >= .5:
                self.meter.setText(f"{backend}   {self._frames / elapsed:.0f} FPS")
                self._meter_start, self._frames = now, 0
        self.timer.follow(self.window())

    def _paint_gl(self, painter):
        # PartialUpdate 保留上次的画面。曝光、抓图和系统移窗不会额外推进场景。
        if self.surface is None or self.native_drag or self.settle.isActive():
            return
        if self.pending:
            self._advance("GPU")
        elif not self._fresh:
            return
        self.surface.paint(painter, self.size())
        self._fresh = False

    def changing(self):
        if not self.isVisible() or self.surface is None:
            return
        self._stop()
        self.pointer = None
        if not self.native_drag:
            self.settle.start()

    def system_drag(self, on):
        self.native_drag = on
        self.settle.stop()
        if on:
            self.changing()
        else:
            self.sync()

    def showEvent(self, event):
        self._fresh = True
        self.sync()

    def hideEvent(self, event):
        self.native_drag = False
        self._stop()
        self.settle.stop()
        self.hint_timer.stop()
        self.hint.hide()
        self.pointer = None

    def resizeEvent(self, event):
        self._arrange()
        self.changing()
        if qt_gpu.active(self.canvas):
            if self.surface is None:
                self.canvas.setGeometry(self.rect())
            elif not self.canvas.isHidden():
                # 只在第一次改变尺寸时取一张原帧，拖边框时不反复分配 GL 帧缓冲。
                if self.canvas.isValid():
                    self._snapshot = self.canvas.grabFramebuffer()
                self.canvas.hide()

    def _position(self, event):
        size = self.surface.size
        return self.surface.inverse.map(C.QPointF(event.position().x() * size.width() / self.width(),
                                                 event.position().y() * size.height() / self.height()))

    def mouseMoveEvent(self, event):
        if self.timer.isActive():
            self.pointer = self._position(event)

    def leaveEvent(self, event):
        self.pointer = None

    def mousePressEvent(self, event):
        if event.button() == C.Qt.LeftButton and self.timer.isActive():
            self.pointer = self._position(event)
            self.scene.click(self.pointer.x(), self.pointer.y())
        else:
            super().mousePressEvent(event)

    def paintEvent(self, event):
        if qt_gpu.active(self.canvas) and not self.canvas.isHidden():
            return
        with G.QPainter(self) as p:
            if self.surface is None:
                p.fillRect(self.rect(), G.QColor("#101723"))
                return
            if self.pending:
                self._advance("CPU")
                self.surface.render()
            if self._snapshot is not None and not self._snapshot.isNull():
                p.drawImage(self.rect(), self._snapshot)
            else:
                p.drawImage(self.rect(), self.surface.frame)


class _Brief(Q.QWidget):
    """分区尚无作品时，提供完整的可复制创作任务，不运行场景。"""

    def __init__(self):
        super().__init__()
        self.name = Q.QLabel()
        self.name.setFont(_font(28, True))
        self.label = Q.QLabel("创作提示词")
        self.label.setFont(_font(15))
        self.label.setStyleSheet("color: #a4b2c4")
        self.copy = Q.QPushButton("复制完整提示词")
        self.copy.setCursor(C.Qt.PointingHandCursor)
        self.copy.clicked.connect(self._copy)
        self.body = Q.QPlainTextEdit(readOnly=True)
        self.body.setFont(_font(15))
        self.body.setStyleSheet("""
            QPlainTextEdit { color: #dce6f3; background: #111c2a; border: 1px solid #293746;
                             border-radius: 12px; padding: 17px; selection-background-color: #385a86; }
            QScrollBar:vertical { width: 10px; background: #111c2a; }
            QScrollBar::handle:vertical { background: #40546b; border-radius: 4px; min-height: 36px; }
            QScrollBar::handle:vertical:hover { background: #6483a4; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
        """)
        top = Q.QHBoxLayout()
        top.setSpacing(18)
        top.addWidget(self.name)
        top.addWidget(self.label)
        top.addStretch()
        top.addWidget(self.copy)
        layout = Q.QVBoxLayout(self)
        layout.setContentsMargins(40, 28, 40, 38)
        layout.setSpacing(22)
        layout.addLayout(top)
        layout.addWidget(self.body)

    def show_zone(self, zone):
        name, accent = ZONES[zone]
        self.name.setText(f"{name} 区")
        self.name.setStyleSheet(f"color: {accent}")
        self.body.setPlainText(prompt_for(zone))
        self.copy.setText("复制完整提示词")
        self.copy.setStyleSheet(f"""
            QPushButton {{ background: {accent}; color: #0b1220; border-radius: 9px;
                padding: 10px 18px; font-weight: bold; }}
            QPushButton:hover {{ background: #f2f5ff; }}
        """)

    def _copy(self):
        Q.QApplication.clipboard().setText(self.body.toPlainText())
        self.copy.setText("已复制")


class BackgroundLab(Q.QWidget):
    def __init__(self, zone="gpt", index=0):
        super().__init__()
        self._was_max = False
        self.setWindowTitle("互动背景实验台")
        self.setWindowIcon(_icon("logo"))
        self.setMinimumSize(720, 460)
        self.resize(1180, 746)
        self.setFont(_font(14))
        self.setObjectName("lab")
        self.setStyleSheet("""
            #lab, #bar { background: #0d1520; }
            QLabel { color: #f3f7fb; }
            QPushButton { color: #b7c2d2; border: 1px solid transparent;
                border-radius: 9px; padding: 8px 13px; }
            QPushButton:hover { background: #223142; color: white; }
            QPushButton:focus { border-color: #82b7cb; }
            QPushButton#tool { color: #edf3f8; border-color: #2b3949; }
            QPushButton#tool:focus { border-color: #82b7cb; }
        """)
        self.bar = Q.QFrame(objectName="bar")
        self.bar.setFixedHeight(66)
        header = Q.QHBoxLayout(self.bar)
        header.setContentsMargins(22, 0, 22, 0)
        header.setSpacing(8)
        logo = Q.QLabel()
        logo.setPixmap(_icon("logo").pixmap(C.QSize(34, 34), self.devicePixelRatioF()))
        header.addWidget(logo)
        self.title = Q.QLabel("互动背景实验台")
        self.title.setFont(_font(17, True))
        header.addWidget(self.title)
        header.addStretch(1)
        self.tabs = {}
        for key, (name, accent) in ZONES.items():
            tab = Q.QPushButton(f"{name} 区", checkable=True)
            tab.setCursor(C.Qt.PointingHandCursor)
            tab.setFont(_font(14, True))
            tab.setStyleSheet(f"QPushButton:checked {{ color: {accent}; background: "
                              f"{G.QColor(accent).darker(500).name()}; }}")
            tab.clicked.connect(lambda checked=False, k=key: self.focus_zone(k))
            self.tabs[key] = tab
            header.addWidget(tab)
        header.addStretch(1)
        self.pause = Q.QPushButton(_icon("pause"), " 暂停", objectName="tool")
        self.view = Q.QPushButton(_icon("expand"), " 纯净预览", objectName="tool")
        for button in (self.pause, self.view):
            button.setCursor(C.Qt.PointingHandCursor)
            policy = button.sizePolicy()
            policy.setRetainSizeWhenHidden(True)
            button.setSizePolicy(policy)
            header.addWidget(button)
        self.pause.setToolTip("空格键暂停或继续")
        self.view.setToolTip("F 隐藏控件，Esc 或右键返回，F3 显示帧率，F11 切换全屏")
        self.pause.clicked.connect(self.toggle_pause)
        self.view.clicked.connect(self.toggle_clean)
        self.stage, self.brief = _Stage(), _Brief()
        self.pages = Q.QStackedLayout()
        self.pages.addWidget(self.stage)
        self.pages.addWidget(self.brief)
        column = Q.QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self.bar)
        column.addLayout(self.pages, 1)
        for key, action in (("Space", self.toggle_pause), ("F", self.toggle_clean),
                            ("Esc", self._escape), ("F3", self.stage.toggle_meter),
                            ("F11", self.toggle_fullscreen),
                            ("Left", lambda: self.select(self.stage.index - 1)),
                            ("Right", lambda: self.select(self.stage.index + 1))):
            G.QShortcut(G.QKeySequence(key), self, activated=action)
        for i in range(3):
            G.QShortcut(G.QKeySequence(str(i + 1)), self, activated=lambda n=i: self.select(n))
        self.focus_zone(zone, index)

    def focus_zone(self, zone, index=None):
        self.zone = zone
        for key, tab in self.tabs.items():
            tab.setChecked(key == zone)
        self.tabs[zone].setFocus()
        playable = bool(scenes(zone))
        self.pause.setVisible(playable)
        self.view.setVisible(playable)
        if playable:
            if index is None:
                index = self.stage.index if self.stage.zone == zone else 0
            self.stage.select(zone, index)
            self.pages.setCurrentWidget(self.stage)
        else:
            self.pages.setCurrentWidget(self.brief)
            self.brief.show_zone(zone)

    def select(self, index):
        if scenes(self.zone):
            self.stage.select(self.zone, index % len(scenes(self.zone)))

    def toggle_pause(self):
        if not scenes(self.zone):
            return
        self.stage.paused = not self.stage.paused
        self.pause.setText(" 继续" if self.stage.paused else " 暂停")
        self.pause.setIcon(_icon("play" if self.stage.paused else "pause"))
        self.stage.sync()

    def toggle_clean(self):
        if not scenes(self.zone):
            return
        self.stage.clean = not self.stage.clean
        self.bar.setVisible(not self.stage.clean)
        self.stage._arrange()
        if self.stage.clean and self.isVisible():
            self.stage.hint.show()
            self.stage.hint_timer.start()
        else:
            self.stage.hint_timer.stop()
            self.stage.hint.hide()
        self.stage.update()

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.showMaximized() if self._was_max else self.showNormal()
        else:
            self._was_max = self.isMaximized()
            self.showFullScreen()

    def _escape(self):
        if self.stage.clean:
            self.toggle_clean()
        elif self.isFullScreen():
            self.toggle_fullscreen()

    def mousePressEvent(self, event):
        if event.button() == C.Qt.RightButton and self.stage.clean:
            self.toggle_clean()
        else:
            super().mousePressEvent(event)

    def resizeEvent(self, event):
        self.title.setVisible(self.width() >= 836)
        super().resizeEvent(event)

    def moveEvent(self, event):
        if self.isVisible():
            self.stage.changing()
        super().moveEvent(event)

    def changeEvent(self, event):
        if (event.type() in (C.QEvent.WindowStateChange, C.QEvent.DevicePixelRatioChange)
                and hasattr(self, "stage")):
            if event.type() == C.QEvent.DevicePixelRatioChange:
                self.stage._fresh = True
            self.stage.sync()
        super().changeEvent(event)

    if sys.platform == "win32":
        def nativeEvent(self, event_type, message):
            # Windows 标题栏和边框进入系统移动/缩放循环。即使按住不动也不重启时钟。
            if event_type == b"windows_generic_MSG" and hasattr(self, "stage"):
                kind = MSG.from_address(int(message)).message
                if kind in (0x0231, 0x0232):  # WM_ENTERSIZEMOVE / WM_EXITSIZEMOVE
                    self.stage.system_drag(kind == 0x0231)
            return super().nativeEvent(event_type, message)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zone", default="gpt", choices=ZONES)
    parser.add_argument("--scene", "--variant", help="当前分区内的场景名或序号 1–3")
    parser.add_argument("--clean", action="store_true", help="隐藏工具栏和底部控件")
    parser.add_argument("--shot", type=Path, help="离屏保存预览图后退出")
    args = parser.parse_args(argv)
    if args.shot and Q.QApplication.instance() is None:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = Q.QApplication.instance() or Q.QApplication([])
    _load_preview_fonts()
    group = scenes(args.zone)
    index = 0
    if args.scene:
        choices = {s.key: i for i, s in enumerate(group)}
        choices.update({str(i + 1): i for i in range(len(group))})
        if args.scene not in choices:
            parser.error(f"该分区没有场景 {args.scene}")
        index = choices[args.scene]
    window = BackgroundLab(args.zone, index)
    if args.clean:
        window.toggle_clean()
    if args.shot:
        window.stage.paused = True
        window.show()
        app.processEvents()
        if not window.grab().save(str(args.shot)):
            parser.error("无法保存预览图，请检查路径和文件格式")
        window.close()
        return 0
    available = window.screen().availableGeometry().size() - C.QSize(32, 64)
    window.resize(window.size().boundedTo(available))
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
