"""主题过渡。分离截图、圆形扩散及浮层生命周期，不改应用或业务状态。"""
import math

from PySide6 import QtCore, QtGui, QtWidgets

from ui.qt_frame_anim import FrameAnim
from ui import qt_gpu
from utils import fx

_REVEAL_FEATHER = 8.0
_REVEAL_MAX_MS = 560
THEME_CLICK_GUARD_MS = _REVEAL_MAX_MS + 60


class _RevealSurface(qt_gpu.PaintWidget):
    """重复利用主窗 GL 上下文。两张截图各上传一次，径向蒙版在显存中合成。"""

    def __init__(self, window):
        super().__init__(window)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.setAttribute(QtCore.Qt.WA_OpaquePaintEvent)
        self.hide()
        self._reveal = None

    def draw_content(self, p):
        st = self._reveal
        if not st:
            return
        if not qt_gpu.active(self.canvas):
            # 播放中丢失上下文时，直接显示已经完成换肤的新界面。
            p.drawPixmap(0, 0, st["new"])
            return
        p.setCompositionMode(QtGui.QPainter.CompositionMode_Source)
        p.drawPixmap(0, 0, st["old"])
        radius = max(1., st["r"])
        mask = QtGui.QRadialGradient(QtCore.QPointF(st["cx"], st["cy"]), radius)
        mask.setColorAt(max(.5, 1. - _REVEAL_FEATHER / radius), QtCore.Qt.black)
        mask.setColorAt(1., QtCore.Qt.transparent)
        p.setCompositionMode(QtGui.QPainter.CompositionMode_DestinationOut)
        p.fillRect(self.rect(), mask)
        p.setCompositionMode(QtGui.QPainter.CompositionMode_DestinationOver)
        p.drawPixmap(0, 0, st["new"])


class _LiveThemeCover(QtWidgets.QWidget):
    """换肤时复用透明控件层，让解码线程送来的帧能直接显示在控件下方。"""

    def __init__(self, window, background, foreground):
        super().__init__(window)
        self.background = background
        self.front = foreground
        self.video = qt_gpu.VideoOverlay(self, self._draw_front, full_window=True)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.setAttribute(QtCore.Qt.WA_OpaquePaintEvent)
        self.setGeometry(window.rect())
        background.destroyed.connect(self.deleteLater)
        if background._video_layer is None:
            self.show()
            self.raise_()

    def showEvent(self, event):
        super().showEvent(event)
        layer = self.background._video_layer
        if layer is not None:
            layer.set_foreground_veil(True)

    def hideEvent(self, event):
        if self.video.layer is not None:
            self.video.stop()
        layer = self.background._video_layer
        if layer is not None:
            layer.set_foreground_veil(False)
        super().hideEvent(event)

    def present(self):
        # 全窗 QSS 会同步重设大量控件。只取已经解码好的帧，不嵌套事件循环。
        if self.background._video_layer is None and self.background.take_pending_frame():
            self.repaint()

    def _draw_front(self, p):
        # 旧、新前景都已经包含各自的半透明主题纱。互斥裁剪，避免重叠处叠两次。
        st = self._reveal
        circle = QtGui.QPainterPath()
        circle.addEllipse(QtCore.QPointF(st["cx"], st["cy"]), st["r"], st["r"])
        outside = QtGui.QPainterPath(circle)
        outside.addRect(QtCore.QRectF(self.rect()))
        p.setClipPath(outside)
        p.drawPixmap(0, 0, self.front)
        if st["r"] > 0:
            p.setClipPath(circle)
            p.drawPixmap(0, 0, st["new"])

    def paintEvent(self, event):
        if self.video.layer is not None:
            with QtGui.QPainter(self) as p:
                p.setCompositionMode(QtGui.QPainter.CompositionMode_Source)
                p.fillRect(self.rect(), QtCore.Qt.transparent)
            return
        st = getattr(self, "_reveal", None)
        if st and st["r"] > st["drawn_radius"]:
            # 圆只扩大，Source 将旧控件连同透明度一起替换，避免双层残影。
            ip = QtGui.QPainter(self.front)
            ip.setRenderHint(QtGui.QPainter.Antialiasing)
            ip.setCompositionMode(QtGui.QPainter.CompositionMode_Source)
            circle = QtGui.QPainterPath()
            circle.addEllipse(QtCore.QPointF(st["cx"], st["cy"]), st["r"], st["r"])
            ip.setClipPath(circle)
            ip.drawPixmap(0, 0, st["new"])
            ip.end()
            st["drawn_radius"] = st["r"]
        p = QtGui.QPainter(self)
        if self.background._video_layer is not None:
            # 直接替换 backing store 中的前景（含 alpha），视频仍由底层 GL 合成。
            # 保留 WA_OpaquePaintEvent 避免把被快照覆盖的控件全部重画。
            p.setCompositionMode(QtGui.QPainter.CompositionMode_Source)
            p.drawPixmap(0, 0, self.front)
            p.end()
            return
        offset = self.background.mapTo(self.window(), QtCore.QPoint())
        p.translate(offset)
        self.background.draw_media(p, event.rect().translated(-offset))
        p.translate(-offset)
        p.drawPixmap(0, 0, self.front)
        p.end()


def dispose(overlay):
    anim = overlay.findChild(FrameAnim)
    if anim is not None:
        anim.stop()
        if isinstance(overlay, _RevealSurface):
            anim.setParent(None)
            anim.deleteLater()
    overlay.hide()
    if isinstance(overlay, _RevealSurface):
        overlay._reveal = None
    else:
        overlay.deleteLater()


def cancel(window):
    """只处理直属浮层，避免遍历整棵控件树或误删子窗的同名动画。"""
    for child in window.children():
        if isinstance(getattr(child, "_reveal", None), dict) and not child.isHidden():
            dispose(child)


def capture(window, reveal):
    cancel(window)
    try:
        from ui.qt_main.backdrop import Backdrop
        if fx.anim_scale() <= 0 or not window.isVisible():
            return None, None
        bg = window.findChild(Backdrop)
        if bg is not None and bg.isVisible() and bg.is_animated() and (
                reveal or bg._video_layer is None):
            shot = bg.grab_foreground()
            if not shot.isNull():
                return shot, _LiveThemeCover(window, bg, shot)
        elif reveal:
            return window.grab(), None
    except Exception:
        # 截图失败时继续应用新主题，跳过动画。
        pass
    return None, None


def play(window, shot, cover=None):
    """从鼠标位置向外揭示新主题。静态背景只重画圆形包围盒，视频保持实时合成。"""
    overlay = None
    try:
        scale = float(fx.anim_scale())
        if shot is None or shot.isNull() or scale <= 0:
            return False
        origin = window.mapFromGlobal(QtGui.QCursor.pos())
        # 末帧半径 = 到最远角的距离 + 羽化宽度(不再像以前那样留 20% 余量)。
        # 以前羽化带是半径的 10%,半径越大带越宽,只能多跑一截才能把最远角
        # 擦干净;现在羽化固定 8px,半径走满时内径正好 = far,最远角落在
        # 渐变实心区里(alpha=1),一定擦得掉。少掉的余量还让圆在动画期间
        # 一直在动 —— 以前跑到 85% 进度整窗就没变化了,后面 15% 白等。
        far = ((max(origin.x(), window.width() - origin.x()) ** 2
                + max(origin.y(), window.height() - origin.y()) ** 2) ** 0.5)
        feather = _REVEAL_FEATHER
        radius_max = far + feather
        cancel(window)
        # 新画面也截一张：浮层随即声明为「不透明」，自己负责把洞里的新界面
        # 画出来。否则 Qt 认为浮层是半透明的，每帧都要把它底下那几十个
        # 自绘控件重画一遍 —— 实测那才是掉帧的大头（每帧 20+ 个控件、
        # 800 万像素），按环重绘只能省掉浮层自己那点活。
        try:
            new_shot = cover.background.grab_foreground() if cover else window.grab()
        except Exception:
            new_shot = None
        surface = getattr(window, "_theme_surface", None)
        if cover:
            if new_shot is None or new_shot.isNull():
                return
            overlay = cover
            overlay._reveal = {"new": new_shot, "cx": origin.x(), "cy": origin.y(),
                               "r": 0.0, "drawn_radius": 0.0}
            layer = cover.background._video_layer
            if (qt_gpu.enabled("ANIMATION") and qt_gpu.active(layer)
                    and layer.size() == window.size()):
                cover.video.start(layer)
        elif (surface is not None and qt_gpu.active(surface.canvas)
              and new_shot is not None and not new_shot.isNull()):
            overlay = surface
            overlay.setGeometry(window.rect())
            overlay._reveal = {"old": shot, "new": new_shot, "cx": origin.x(),
                               "cy": origin.y(), "r": 0.0}
        else:
            # 栅格后备需要带 alpha 的工作副本，否则 DestinationOut 会擦出黑色。
            base = shot.toImage().convertToFormat(QtGui.QImage.Format_ARGB32_Premultiplied)
            if base.isNull():
                return False
            work = base.copy()
            overlay = QtWidgets.QWidget(window)
            overlay.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
            if new_shot is not None and not new_shot.isNull():
                overlay.setAttribute(QtCore.Qt.WA_OpaquePaintEvent, True)
            else:
                new_shot = None
                overlay.setAttribute(QtCore.Qt.WA_NoSystemBackground, True)
            overlay.setGeometry(window.rect())
            overlay._reveal = {
                "base": base, "work": work, "new": new_shot,
                "cx": float(origin.x()), "cy": float(origin.y()), "r": 0.0,
                # 圆心/半径是逻辑像素，只有位图源矩形需要换算设备像素。
                "dpr": float(base.devicePixelRatio() or 1.0),
            }

        def paint(_e, ov=overlay):
            st = getattr(ov, "_reveal", None)
            if not st:
                return
            p = QtGui.QPainter(ov)
            r = st["r"]
            # 刷新区 = 本次 paint 的区域（step() 给的是当前圆的整个包围盒）。
            # ⚠ 一定要**整块重画**，不能只画"环"：早期版本按半径只刷新一圈，
            # 条带近似覆盖不到的窄缝就永远停在旧主题上（表现为满屏横条）。
            # 每次刷新区都从底图重新恢复 + 重新挖洞，是幂等的。
            rect = _e.rect().intersected(ov.rect())
            if rect.isEmpty():
                p.end()
                return
            # ⚠ 坐标系有两套，别混：
            #   · 任何 QPainter（画在控件上，或画在带 DPR 的 QImage 上）的坐标都是
            #     **逻辑**像素 —— 画笔自己会乘 DPR。paint 的事件 rect、圆心、半径
            #     都是逻辑的，直接给 work 的画笔用，不能再乘 DPR（乘了就是
            #     双重缩放：圆外的旧画面被放大 DPR 倍）。
            #   · 只有 drawImage/drawPixmap 的**源矩形**按位图自身的设备像素解释、
            #     不认 DPR。直接拿逻辑 rect 当源矩形，只会取到整图左上的 1/DPR 再
            #     拉满：切主题的一瞬间画面像"布局突然变大"。
            # 所以只有源矩形（dev）换算成设备像素，其余一律保持逻辑像素。
            dpr = st.get("dpr", 1.0) or 1.0
            dev = QtCore.QRectF(rect.x() * dpr, rect.y() * dpr,
                                rect.width() * dpr, rect.height() * dpr)
            logical = QtCore.QRectF(rect)
            ip = QtGui.QPainter(st["work"])
            ip.setRenderHint(QtGui.QPainter.Antialiasing, True)
            ip.setCompositionMode(QtGui.QPainter.CompositionMode_Source)
            ip.drawImage(logical, st["base"], dev)     # 恢复底图（只这一块）
            ip.setCompositionMode(QtGui.QPainter.CompositionMode_DestinationOut)
            r_log = max(1.0, r)
            grad = QtGui.QRadialGradient(QtCore.QPointF(st["cx"], st["cy"]), r_log)
            # 羽化宽度固定(不随半径变宽):半径越小羽化越窄,末帧 r 走满时
            # 整块画面的 alpha 都归零,不会在最远角留旧主题的淡影。
            fill = min(_REVEAL_FEATHER, max(0.5, r_log * 0.5))
            solid = max(0.0, 1.0 - fill / max(1.0, r_log))
            grad.setColorAt(0.0, QtGui.QColor(0, 0, 0, 255))
            grad.setColorAt(solid, QtGui.QColor(0, 0, 0, 255))
            grad.setColorAt(1.0, QtGui.QColor(0, 0, 0, 0))
            ip.setPen(QtCore.Qt.NoPen)
            ip.setBrush(QtGui.QBrush(grad))
            ip.drawEllipse(QtCore.QPointF(st["cx"], st["cy"]), r_log, r_log)
            ip.end()
            # 不透明浮层要先把洞里的新界面铺上（只在本区域，成本随刷新面积）；
            # 万一没截到新画面就退回半透明浮层，直接叠在实时界面上。
            if st.get("new") is not None:
                # PySide 的 drawPixmap 不做 QRect/QRectF 混搭重载，目标和源统一用 QRectF。
                # new 的 DPR 单独取：理论上和 base 同源，但测试里可能是自造位图。
                nd = float(st["new"].devicePixelRatio() or 1.0)
                dev_new = QtCore.QRectF(rect.x() * nd, rect.y() * nd,
                                        rect.width() * nd, rect.height() * nd)
                p.setCompositionMode(QtGui.QPainter.CompositionMode_Source)
                p.drawPixmap(QtCore.QRectF(rect), st["new"], dev_new)
                p.setCompositionMode(QtGui.QPainter.CompositionMode_SourceOver)
            p.drawImage(QtCore.QRectF(rect), st["work"], dev)
            p.end()

        if cover is None and overlay is not surface:
            overlay.paintEvent = paint
        overlay.show()
        overlay.raise_()
        if cover:
            cover.present()

        anim = FrameAnim(overlay)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setDuration(max(1, min(_REVEAL_MAX_MS, round(400 * scale))))
        anim.setEasingCurve(QtCore.QEasingCurve.OutCubic)

        def step(value):
            try:
                st = overlay._reveal
                new_r = max(1.0, radius_max * float(value))
                st["r"] = new_r
                if cover and cover.video.layer is not None:
                    cover.video.layer.request_frame()
                    return
                if cover and cover.background._video_layer is None:
                    overlay.update()
                    return
                # 圆只变大，所以「本帧圆形包围盒」就覆盖了所有需要更新的像素：
                # 盒内整块重画（见 paint），盒外沿用上一帧的结果必然正确。
                half = int(math.ceil(new_r)) + 2
                rect = QtCore.QRect(int(st["cx"]) - half, int(st["cy"]) - half,
                                    half * 2, half * 2)
                overlay.update(rect)
            except RuntimeError:
                pass

        # FrameAnim 自己管理高精度计时器，停止、销毁时均会释放。
        anim.valueChanged.connect(step)
        anim.finished.connect(lambda: dispose(overlay))
        anim.start()
        return True
    except Exception:
        # 实时浮层交还给调用方清理。静态浮层在这里创建，失败时不能挡住新界面。
        if overlay is not None and overlay is not cover:
            dispose(overlay)
        return False
