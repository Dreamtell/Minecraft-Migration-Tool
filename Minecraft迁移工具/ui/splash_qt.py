"""独立进程的 Qt 闪屏（PySide6）。

山谷背景只绘制一次，晶体和星轨在独立进程里按屏幕刷新率绘制，
主进程构建界面时不占用它的事件循环。FPS 统计实际绘制次数。

协议（父↔子都用文本行，简单到不会出错）：
    子 → 父：READY / FPS xx.x / CLOSED
    父 → 子：close
拿不到 PySide6、或者子进程 1.2 秒内没 READY，就由调用方回落到进程内的 Tk 闪屏。

冻结成 exe 之后 `sys.executable` 就是 exe 自己，所以子进程用 `--splash-child` 参数
重新拉起同一个程序（app.py 里最开头就拦这个参数）。
"""
from __future__ import annotations

import math
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

SPLASH_ARG = "--splash-child"
READY_TIMEOUT_SEC = 1.2


def _load_qt():
    """导入 PySide6（项目目录/仓库根目录下的 _qt 也认）。拿不到就返回 None。"""
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
        return QtCore, QtGui, QtWidgets
    except Exception:
        pass
    for cand in (Path(__file__).resolve().parent.parent / "_qt",
                 Path(__file__).resolve().parent.parent.parent / "_qt"):
        if (cand / "PySide6").is_dir() and str(cand) not in sys.path:
            sys.path.insert(0, str(cand))
            break
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
        return QtCore, QtGui, QtWidgets
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# 子进程：真正画闪屏的那个窗口
# --------------------------------------------------------------------------- #
def _smooth(t):
    t = min(1.0, max(0.0, t))
    return t * t * (3.0 - 2.0 * t)


def _landscape(QtGui):
    """按半分辨率一次画好像素风山谷，湖面取山影的水平切片。"""
    rng = random.Random(137)
    scene = QtGui.QPixmap(300, 176)
    p = QtGui.QPainter(scene)
    sky = QtGui.QLinearGradient(0, 0, 0, 100)
    for y, color in [(0, "#0a1034"), (.36, "#353878"), (.65, "#9759a0"),
                     (.86, "#f48e86"), (1, "#ffca89")]:
        sky.setColorAt(y, QtGui.QColor(color))
    p.fillRect(scene.rect(), sky)
    for _ in range(145):
        p.fillRect(rng.randrange(300), rng.randrange(70), 1, 1,
                   QtGui.QColor(213, 240, 255, rng.randrange(35, 190)))
    for x, y in [(33, 42), (90, 17), (193, 32), (246, 22)]:
        p.fillRect(x - 1, y, 3, 1, QtGui.QColor("#98c7fd"))
        p.fillRect(x, y - 1, 1, 3, QtGui.QColor("#edfcff"))
    for _ in range(24):
        x, y = rng.randrange(300), rng.randrange(48, 90)
        for step in range(3):
            p.fillRect(x + rng.randrange(-10, 10), y + step * 2,
                       rng.randrange(8, 46), 2, QtGui.QColor(255, 170, 185, 43))
    # 方形落日与暖色光晕。
    sun = QtGui.QRadialGradient(211, 73, 50)
    sun.setColorAt(0, QtGui.QColor("#ffcb82"))
    sun.setColorAt(1, QtGui.QColor(255, 134, 98, 0))
    p.fillRect(161, 23, 100, 100, sun)
    p.fillRect(202, 64, 18, 18, QtGui.QColor("#fff4c0"))

    def pine(x, ground, height, ink):
        p.fillRect(x, ground - height, 1, height, ink)
        for tier in range(3):
            width = max(1, int(height * (.09 + tier * .045)))
            y = ground - height + tier * height // 5
            for i in range(1, width + 1):
                p.fillRect(x - i, y + 2 * i, i * 2 + 1, 3, ink)

    for layer, color in enumerate(("#ae6490", "#754e89", "#463e78", "#262958")):
        ink = QtGui.QColor(color)
        for x in range(0, 300, 3):
            edge = abs(x - 150) / 150
            ridge = 8 * math.sin(x * .064 + layer * 2) + 4 * math.sin(x * .15 + layer)
            y = min(101, int(91 + layer * 5 - edge * (31 - layer * 5 + ridge) + rng.uniform(-2, 2)))
            p.fillRect(x, y, 3, 102 - y, ink)
            if layer >= 2 and rng.random() < .7:
                pine(x, y + 1, rng.randrange(4, 12), ink)
    p.end()

    lake = scene.copy(0, 54, 300, 48)
    p.begin(scene)
    for i in range(48):
        drift = rng.randint(-1 - i // 6, 1 + i // 6)
        p.drawPixmap(drift, 102 + i, lake, 0, 47 - i, 300, 1)
        p.fillRect(0, 102 + i, 300, 1, QtGui.QColor(33, 31, 86, 68 + i * 3))
        for _ in range(5):
            p.fillRect(rng.randrange(300), 102 + i, rng.randrange(2, 17), 1,
                       QtGui.QColor(255, 177, 204, rng.randrange(12, 65)))
    p.fillRect(0, 150, 300, 26, QtGui.QColor("#171d44"))
    for side in (-1, 1):
        for i in range(0, 110, 5):
            x = i if side < 0 else 295 - i
            y = 80 + i // 2 + int(4 * math.sin(i / 11 + side))
            ink = QtGui.QColor("#121936")
            p.fillRect(x, y, 5, 176 - y, ink)
            if rng.random() < .67:
                pine(x + 2, y + 2, rng.randint(12, 26), ink)
        for i, height in [(8, 58), (30, 40), (49, 29), (61, 20)]:
            x = i if side < 0 else 299 - i
            pine(x, 97 + i // 3, height + side * 5, QtGui.QColor("#090f25"))
    shade = QtGui.QLinearGradient(0, 100, 0, 151)
    shade.setColorAt(0, QtGui.QColor(7, 10, 31, 0))
    shade.setColorAt(.51, QtGui.QColor(7, 10, 31, 219))
    shade.setColorAt(1, QtGui.QColor("#070a1f"))
    p.fillRect(0, 100, 300, 76, shade)
    p.end()
    return scene


def _make_window(QtCore, QtGui, QtWidgets):
    """只在闪屏进程加载 Qt；时间轴按真实秒数计算，慢帧不会拖长动效。"""
    from utils import fx
    from utils.config import load_raw_config
    from utils.i18n import install_qt, tr

    install_qt()

    fx.bootstrap(load_raw_config())
    duration = fx.anim_scale()
    point = QtCore.QPointF
    rect = QtCore.QRectF
    color = QtGui.QColor

    class SplashWindow(QtWidgets.QWidget):
        def __init__(self):
            super().__init__(None)
            self.setWindowFlags(QtCore.Qt.FramelessWindowHint
                                | QtCore.Qt.WindowStaysOnTopHint | QtCore.Qt.Tool
                                | QtCore.Qt.WindowDoesNotAcceptFocus)
            self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
            self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating, True)
            self.setFixedSize(600, 352)
            screen = self.screen().availableGeometry()
            self.move(screen.center() - self.rect().center())
            self.scene = _landscape(QtGui).scaled(self.size())
            self.lettering = self.make_lettering()
            rng = random.Random(33)
            self.motes = [(rng.uniform(-245, 245), rng.random(), rng.uniform(.3, .8))
                          for _ in range(round(34 * fx.particle_scale()))]
            self.blocks = []
            for x in range(-1, 2):
                for z in range(-1, 2):
                    for y in range(-1, 2):
                        self.blocks.append((x, z, y, rng.random()))
            self.blocks.sort(key=lambda block: sum(block[:3]))
            # 同一层的九块晶体复用一张二倍分辨率的小图，每帧只画三份。
            self.tiles = {}
            for y in (-1, 0, 1):
                tile = QtGui.QPixmap(96, 96)
                tile.setDevicePixelRatio(2)
                self.tiles[y] = tile
            self.frames = 0
            self.setWindowOpacity(.25)
            self.started = time.perf_counter()
            self.closing = None
            self.enter_seconds = max(.05, .13 * duration)
            self.exit_seconds = max(.05, .19 * duration)

        def paintEvent(self, event):
            now = time.perf_counter()
            elapsed = now - self.started
            exit_t = (now - self.closing) / self.exit_seconds if self.closing else 0
            with QtGui.QPainter(self) as p:
                self.draw_scene(p, elapsed, exit_t)
            self.frames += 1

        def draw_scene(self, p, elapsed, exit_t):
            t = elapsed / duration if duration else 1.0
            leave = _smooth(exit_t)
            enter = 1 - (1 - min(1, t / .36)) ** 3
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, enter < 1 or leave > 0)
            p.translate(300, 176 + 14 * (1 - enter))
            scale = (.9 + .1 * enter) * (1 - .12 * leave)
            p.scale(scale, scale)
            p.translate(-300, -176)
            frame = QtGui.QPainterPath()
            frame.addRoundedRect(rect(.5, .5, 599, 351), 22, 22)
            p.setClipPath(frame)
            p.drawPixmap(self.rect(), self.scene)
            self.draw_sky(p, elapsed if duration else 0)
            self.draw_crystal(p, t, leave)
            p.setClipping(False)
            p.setPen(QtGui.QPen(color(182, 209, 255, 85), 1))
            p.drawPath(frame)

            reveal = _smooth(t / .34)
            p.setOpacity(.18 + .82 * reveal)
            p.translate(0, 13 * (1 - reveal))
            p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
            p.drawPixmap(0, 232, self.lettering)

        def make_lettering(self):
            # 文本排版一次，随卡片连续缩放，避免字号取整造成的字距跳动。
            ratio = self.devicePixelRatioF()
            lettering = QtGui.QPixmap(round(600 * ratio), round(96 * ratio))
            lettering.setDevicePixelRatio(ratio)
            lettering.fill(QtCore.Qt.transparent)
            title = tr("Minecraft 整合包迁移工具")
            subtitle = tr("增强版 v5")
            heading = QtGui.QFont("Microsoft YaHei UI")
            heading.setPixelSize(26)
            heading.setBold(True)
            caption = QtGui.QFont("Microsoft YaHei UI")
            caption.setPixelSize(13)
            caption.setLetterSpacing(QtGui.QFont.AbsoluteSpacing, 2)
            with QtGui.QPainter(lettering) as p:
                p.translate(0, -232)
                p.setFont(heading)
                p.setPen(color("#fafcff"))
                p.drawText(rect(0, 240, 600, 46), QtCore.Qt.AlignCenter, title)
                p.setFont(caption)
                p.setPen(color("#a8c5de"))
                p.drawText(rect(0, 285, 600, 26), QtCore.Qt.AlignCenter, subtitle)
                for side in (-1, 1):
                    x = 300 + side * 67
                    line = QtGui.QLinearGradient(x, 0, x + side * 57, 0)
                    line.setColorAt(0, color("#71dacf"))
                    line.setColorAt(1, color(97, 193, 248, 0))
                    p.fillRect(rect(min(x, x + side * 57), 298, 57, 1), line)
            return lettering

        def draw_sky(self, p, t):
            for x, phase, speed in self.motes:
                life = (phase + t * speed) % 1
                size = 2 + speed * 2
                glow = color("#98fff9" if x < 0 else "#ffe2a3")
                glow.setAlphaF(.95 * math.sin(math.pi * life))
                p.fillRect(rect(300 + x + 9 * math.sin(t + phase * 6),
                                240 - 152 * life, size, size), glow)
            flight = (t + .12) % 2.8
            if flight < .85:
                x, y = 270 - flight * 310, 8 + flight * 120
                trail = QtGui.QLinearGradient(x, y, x + 85, y - 33)
                trail.setColorAt(0, color("#eaffff"))
                trail.setColorAt(1, color(142, 231, 255, 0))
                p.setOpacity(math.sin(math.pi * flight / .85))
                p.setPen(QtGui.QPen(trail, 1.6))
                p.drawLine(point(x, y), point(x + 85, y - 33))
                p.setOpacity(1)

        def draw_crystal(self, p, t, leave):
            p.save()
            p.translate(300, 125 + 4 * math.cos(3.7 * t))
            pulse = math.exp(-((t - .51) / .14) ** 2)
            aura = QtGui.QRadialGradient(0, 0, 121)
            aura.setColorAt(0, color("#b2ffff"))
            aura.setColorAt(.48, color(55, 255, 247, int(95 + pulse * 110)))
            aura.setColorAt(1, color(51, 181, 255, 0))
            p.fillRect(rect(-121, -121, 242, 242), aura)
            # 光轨分前后两段绘制，让星点从晶体背面绕到前面。
            if t > .26:
                self.draw_orbit(p, t, False)
            # 等轴投影。各层按深度由远到近拼合，接缝保留一点透光。
            yaw = .785 + .22 * math.sin(2.6 * t - .9)
            a, b = math.cos(yaw) * 28, math.sin(yaw) * 28
            u, v, h = point(a, b * .5), point(-b, a * .5), point(0, -24.25)
            self.draw_tiles(u, v, h, pulse)
            p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
            for x, z, y, seed in self.blocks:
                spread = 1 - _smooth((t - seed * .17) / .36)
                k = 1.08 + spread * (1.05 + seed * .65) + .32 * leave + .035 * math.sin(t * 5)
                pos = (u * x + v * z + h * y) * k
                pos += point((seed - .5) * 96, -55 + seed * 72) * spread
                p.setOpacity(1 - .78 * spread)
                radius = 24 * (1 - spread * .48)
                target = rect(pos.x() - radius, pos.y() - radius, radius * 2, radius * 2)
                p.drawPixmap(target, self.tiles[y], rect(0, 0, 96, 96))
            p.setOpacity(1)
            if t > .26:
                self.draw_orbit(p, t, True)
            p.restore()

        def draw_tiles(self, u, v, h, pulse):
            top = QtGui.QPolygonF([point(), u, u + v, v])
            left = QtGui.QPolygonF([v, v + u, v + u - h, v - h])
            right = QtGui.QPolygonF([u, u + v, u + v - h, u - h])
            for y, tile in self.tiles.items():
                tile.fill(QtCore.Qt.transparent)
                light = int(110 + 18 * y + pulse * 27)
                with QtGui.QPainter(tile) as painter:
                    painter.setRenderHint(QtGui.QPainter.Antialiasing)
                    painter.translate(point(24, 24) + (h - u - v) * .5)
                    painter.setPen(QtGui.QPen(color(199, 255, 255, 170), .85))
                    for face, tint in ((left, "#15bdae"), (right, "#1367ab"), (top, "#76ffe4")):
                        painter.setBrush(color(tint).lighter(light))
                        painter.drawConvexPolygon(face)

        def draw_orbit(self, p, t, front):
            p.save()
            p.rotate(-17)
            p.setOpacity(_smooth((t - .26) / .25))
            angle = (t * 245 - 33) % 360
            orbit = rect(-105, -28, 210, 56)
            p.setPen(QtGui.QPen(color(183, 255, 255, 95), 1))
            p.drawArc(orbit, 2880 if front else 0, 2880)
            p.setClipRect(rect(-120, 0 if front else -44, 240, 44), QtCore.Qt.IntersectClip)
            trail = QtGui.QConicalGradient(0, 0, angle)
            trail.setColorAt(0, color(255, 255, 255, 0))
            trail.setColorAt(.68, color(108, 255, 242, 0))
            trail.setColorAt(1, color("#f1ffff"))
            brush = QtGui.QBrush(trail)
            brush.setTransform(QtGui.QTransform.fromScale(1, 28 / 105))
            p.setPen(QtGui.QPen(brush, 2))
            p.drawEllipse(orbit)
            x = 105 * math.cos(math.radians(angle))
            y = -28 * math.sin(math.radians(angle))
            glow = QtGui.QRadialGradient(x, y, 10)
            glow.setColorAt(0, color("#ccffff"))
            glow.setColorAt(1, color(65, 252, 235, 0))
            p.fillRect(rect(x - 10, y - 10, 20, 20), glow)
            p.fillRect(rect(x - 2, y - 2, 4, 4), color("#ffffff"))
            p.restore()

    return SplashWindow()


def run_child():                      # pragma: no cover - 在子进程里跑
    """独立显示闪屏，收到 close 后与主界面交叉淡出。"""
    mods = _load_qt()
    if mods is None:
        print("NOQT", flush=True)
        return 1
    QtCore, QtGui, QtWidgets = mods
    app = QtWidgets.QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    try:
        # 任务栏那一瞬间的图标也用应用的 1.ico（不设就是 Windows 通用占位图标）。
        # 这里故意**不 import utils.helpers**：那个 import 要 0.1s，会推迟闪屏第一帧，
        # 所以就地按同样的规则找一遍 1.ico（打包后 / 项目根目录 / 当前目录）。
        _base = getattr(sys, "_MEIPASS", None)
        _cands = ([Path(_base) / "1.ico"] if _base else []) + [
            Path(__file__).resolve().parent.parent / "1.ico",
            Path.cwd() / "1.ico"]
        for _p in _cands:
            if _p.exists():
                app.setWindowIcon(QtGui.QIcon(str(_p)))
                break
    except Exception:
        pass

    win = _make_window(QtCore, QtGui, QtWidgets)
    win.show()
    st = {"t0": win.started, "closing": False, "orphan": False}

    def tick():
        if st["orphan"]:
            app.quit()
            return
        now = time.perf_counter()
        if st["closing"]:
            if win.closing is None:
                win.closing = now
                st["exit_opacity"] = win.windowOpacity()
            progress = (now - win.closing) / win.exit_seconds
            if progress >= 1.0:
                print("CLOSED", flush=True)
                app.quit()
                return
            win.setWindowOpacity(st["exit_opacity"] * (1 - _smooth(progress)))
        elif win.windowOpacity() < 1:
            win.setWindowOpacity(.25 + .75 * _smooth((now - win.started) / win.enter_seconds))
        elif now - st["t0"] >= 1.0:
            print("FPS %.1f" % (win.frames / (now - st["t0"])), flush=True)
            win.frames = 0
            st["t0"] = now
        win.update()

    timer = QtCore.QTimer()
    timer.setTimerType(QtCore.Qt.PreciseTimer)
    hz = win.screen().refreshRate() or 60
    timer.setInterval(max(4, min(33, round(1000 / hz))))
    timer.timeout.connect(tick)
    timer.start()

    def reader():
        try:
            for line in sys.stdin:
                if line.strip() == "close":
                    st["closing"] = True
        except Exception:
            pass
        # stdin 到了 EOF：父进程没了（正常退出会先发 close；这里是异常退出/被杀）。
        # 必须自己退出，否则会留一个孤儿闪屏进程一直在那儿转。
        st["orphan"] = True

    threading.Thread(target=reader, daemon=True).start()
    print("READY", flush=True)
    app.exec()
    return 0


# --------------------------------------------------------------------------- #
# 父进程侧：句柄
# --------------------------------------------------------------------------- #
class QtSplashHandle:
    """子进程闪屏的父进程句柄：ok / fps / close() / kill()。"""

    def __init__(self, proc):
        self.proc = proc
        self.fps = []
        self.ready = False
        self.closed_line = False
        self._closed = False
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _read(self):
        try:
            for line in self.proc.stdout:
                line = line.strip()
                if line == "READY":
                    self.ready = True
                elif line == "CLOSED":
                    self.closed_line = True
                elif line.startswith("FPS"):
                    try:
                        self.fps.append(float(line.split()[1]))
                    except Exception:
                        pass
        except Exception:
            pass

    def close(self):
        """让子进程播"收起"动画后自己退出（不阻塞、不等待）。"""
        if self._closed:
            return
        self._closed = True
        try:
            self.proc.stdin.write("close\n")
            self.proc.stdin.flush()
        except Exception:
            self.kill()

    def wait(self, timeout=3.0):
        try:
            self.proc.wait(timeout=timeout)
        except Exception:
            self.kill()

    def kill(self):
        self._closed = True
        try:
            self.proc.kill()
        except Exception:
            pass


def _has_qt() -> bool:
    """有没有 PySide6 —— 只用 find_spec 探一下，**不 import**。

    父进程为了"查一下库在不在"去 import PySide6 要花 ~150ms，还会把整包加载进内存，
    对只想赶紧建主界面的父进程来说纯属浪费；真正的导入放在子进程里做。
    """
    try:
        import importlib.util
        if importlib.util.find_spec("PySide6") is not None:
            return True
    except Exception:
        pass
    for cand in (Path(__file__).resolve().parent.parent / "_qt",
                 Path(__file__).resolve().parent.parent.parent / "_qt"):
        if (cand / "PySide6").is_dir():
            return True
    return False


def launch():
    """只把闪屏子进程拉起来，**不等它 READY**（返回句柄；起不来返回 None）。

    给调用方一个"并行"的机会：子进程自己启动要 ~0.4s，这段时间主线程正好可以
    去干别的（app.py 里的 emoji 预热约 0.3s），两边重叠，启动总时长就省下这一截。
    """
    if not _has_qt():
        return None
    try:
        if getattr(sys, "frozen", False):       # PyInstaller：重新拉起自己
            cmd = [sys.executable, SPLASH_ARG]
        else:
            cmd = [sys.executable, str(Path(__file__).resolve().parents[1] / "app.py"),
                   SPLASH_ARG]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                                errors="replace", cwd=str(Path(__file__).resolve().parents[1]))
    except Exception:
        return None
    return QtSplashHandle(proc)


def wait_ready(handle, timeout=READY_TIMEOUT_SEC):
    """等子进程 READY；超时或它自己退了就 kill 掉并返回 None（调用方回落 Tk 闪屏）。

    只有拿到 READY 才算成功：PySide6 没装、导入失败、或者启动太慢，都会走回落，
    不会让程序卡在"没有闪屏也没主界面"的中间态。
    """
    if handle is None:
        return None
    deadline = time.time() + timeout
    while time.time() < deadline:
        if handle.ready:
            return handle
        if handle.proc.poll() is not None:      # 子进程自己退了（比如没装 Qt）
            break
        time.sleep(0.02)
    handle.kill()
    return None


def spawn(timeout=READY_TIMEOUT_SEC):
    """老接口：拉起子进程并等它就绪（等价于 launch + wait_ready）。"""
    return wait_ready(launch(), timeout)
