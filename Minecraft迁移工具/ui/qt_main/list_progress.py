# ui/qt_main/list_progress.py
"""清单文本框下面那条液态滚动进度条（Tk 版 `utils/helpers.py` 的 LiquidProgress 的 Qt 版）。

Tk 那边是「PIL 出一张图 + canvas 每帧贴上去」，这里换成 QPainter 每帧现画 ——
`ui/qt_main/` 这套自绘控件的老规矩：只 import PySide6，不碰 Tk 世界。数值一律照抄
Tk 的实测，不另起炉灶：

  · 高度 6（Tk `LiquidProgress(height=6)`；这里过一次 `tk()`，保证物理像素一致）
  · 圆角 = 高度的一半；填充段最短也有一整个圆头（`max(h, w*比例)`）
  · 轨道色 `entry_bg`；填充段是 `card_sel_bar` 的横向渐变（左 -22，右 +16）
  · 高光：宽 `max(40, w*0.38)` 的白色柔光带，峰值 alpha 115，三角衰减，
    从填充段左端外扫到右端外，相位 0→1 循环
  · 「比例 = 视口位置」：就是滚动条的 value/maximum；往回退（重置/取消）时立刻跟上，
    往前走时每帧朝目标缓动 —— 进度是一簇一簇送进来的，当场画就会一格一格跳

和 Tk 的两处**有意的不同**（都是本项目对 Qt 侧的硬约定）：

  1) 节拍交给 `ui/qt_frame_anim.FrameAnim`（按屏幕刷新率排帧），不用固定 16ms 的
     QVariantAnimation；静止时**停表**，不空转。Tk 版只要条处在「不满也不空」就一直
     流下去，那条老路上一个页面能白烧好几十帧/秒。
  2) 特效档位 `utils/fx.anim_scale()`：0（关闭）时直接到位、高光不动；档位越高流动越慢。

不足一屏（滚动条 range 为 0）时：Tk 的 `bind_text_scroll` 给 1.0（整条填满），空清单给
0.0（只剩轨道）。这里默认照做（`hide_when_short=False`）；想让这种短清单干脆不占地方，
构造时传 `hide_when_short=True`，它会 `setVisible(False)`。
"""
import math
import time

from PySide6 import QtCore, QtGui, QtWidgets

from ui.qt_frame_anim import FrameAnim
from ui.qt_main import look            # 只借 shade（和 Tk helpers._shade 同算法）
from utils import fx

# ---- Tk LiquidProgress 的原值，改之前先看那边的注释 ----
_DESIGN_H = 6           # Tk LiquidProgress(height=6)
_BASE_SECONDS = 0.012   # Tk 的 _BASE_SECONDS：流动/缓动的时间基准
_FLOW_PER_BASE = 0.018  # 每 12ms 前进的相位（0.667s 扫一遍）
_EASE_KEEP = 0.78       # 每 12ms 只补掉 22% 的差额
_MIN_DELTA = 0.0005     # 比例差小于这个就不重画（500px 的条上约 0.23px）
_LIGHT_ALPHA = 115      # 高光峰值不透明度
_FLOW_IDLE = 0.9        # 最后一次滚动后高光再流多久（秒）就停表，防空转


def _logic_h(height):
    """Tk 的物理像素 → Qt 逻辑像素（和渐变按钮/按钮排间隔同一套换算）。"""
    try:
        from ui.qt_main.grad_button import tk
        return max(2, int(round(tk(height))))
    except Exception:
        return max(2, int(height))


def _anim_scale():
    """当前特效档位的动画倍率；0 表示不要动画。取不到就按标准档。"""
    try:
        return float(fx.anim_scale())
    except Exception:
        return 1.0


class ListProgress(QtWidgets.QWidget):
    """一条液态滚动进度条：`prog.bind(box.verticalScrollBar(), box)` 之后自己跟滚动走。"""

    def __init__(self, theme=None, parent=None, height=_DESIGN_H,
                 hide_when_short=False, flow_idle=_FLOW_IDLE):
        super().__init__(parent)
        self._theme = dict(theme or {})
        self._h = int(height)                 # Tk 口径的高度（物理像素）
        # 控件逻辑高与绘制高都随屏幕缩放现算（见 _refresh_metrics）：
        # 设备上恒画 _h 个整行，分数缩放时多留一行给亚像素偏移，否则厚度会在 5~6 之间晃
        self._dpr = 1.0
        self._px = _logic_h(self._h)          # 兜底值，show 时会被 _refresh_metrics 覆盖
        self._refresh_metrics()
        self._hide_when_short = bool(hide_when_short)
        self._flow_idle = max(0.0, float(flow_idle))

        self._slider = None                   # QAbstractSlider（QTextEdit.verticalScrollBar()）
        self._content = None                  # 可选的文框，只用来分「空清单 / 短清单」
        self._fraction = 0.0                  # 目标比例（滚动条给的）
        self._shown = 0.0                     # 当前显示比例（每帧朝目标缓动）
        self._flow = 0.0                      # 高光相位 0~1
        self._flow_left = 0.0                 # 高光还能流多久（秒）
        self._last_tick = 0.0

        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                           QtWidgets.QSizePolicy.Fixed)
        # 只是一条指示器：不吃鼠标、不抢焦点
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(QtCore.Qt.NoFocus)

        # 补间本身只是"节拍器"：一腿 1s，跑满就接下一腿（见 _on_loop_end）。
        # 每一帧都按真实经过时间推进，帧率变了节奏也不变。
        self._anim = FrameAnim(self)
        self._anim.setDuration(1000)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.valueChanged.connect(self._on_frame)
        self._anim.finished.connect(self._on_loop_end)

    # ------------------------------------------------------------------ 对外
    def bind(self, scrollbar, content=None):
        """接上滚动条。重复调用会先解掉上一条。

        scrollbar —— 任意 QAbstractSlider（清单文本框的 verticalScrollBar()）。
        content   —— 可选，那个文本框本身。只做两件事：
                     · 分清「空清单」（比例 0，剩轨道）和「有内容但不满一屏」（比例 1）；
                     · 内容变了但 range 没变时（在短清单里加行）跟着刷新。
        """
        self._detach()
        self._slider = scrollbar
        self._content = content
        if scrollbar is not None:
            try:
                scrollbar.valueChanged.connect(self._sync_from_slider)
                scrollbar.rangeChanged.connect(self._sync_from_slider)
            except Exception:
                pass
        if content is not None and hasattr(content, "textChanged"):
            try:
                content.textChanged.connect(self.refresh)
            except Exception:
                pass
        self.refresh()

    def refresh(self):
        """按滚动条现状重算一次（内容变长/变短但 range 没变时也要调）。"""
        self._sync_from_slider()

    def set_fraction(self, fraction):
        """直接给 0~1；等价于「视口位置」。"""
        try:
            v = float(fraction)
        except Exception:
            return
        v = 0.0 if v < 0.0 else 1.0 if v > 1.0 else v
        if abs(v - self._fraction) < _MIN_DELTA:
            return
        self._fraction = v
        # 往回退（重置/取消/删行）立刻跟上，同 Tk；往前走交给每帧缓动
        if v < self._shown:
            self._shown = v
        self._flow_left = self._flow_idle     # 刚滚过：高光再流一小段
        if _anim_scale() <= 0.0:              # 特效关闭：不要动画，直接到位
            self._shown = v
            self._flow = 0.0
        self.update()
        self._ensure_tick()

    def set_theme(self, theme):
        """换主题：轨道/渐变都按新主题重画（颜色每帧现取，不用清缓存）。"""
        self._theme = dict(theme or {})
        self.update()

    def set_hide_when_short(self, on):
        """不足一屏时是否整条藏起来（默认 False = 同 Tk，整条填满）。"""
        on = bool(on)
        if on == self._hide_when_short:
            return
        self._hide_when_short = on
        self._sync_from_slider()

    def fraction(self):
        """目标比例（滚动条算出来的那个）。"""
        return self._fraction

    def shown_fraction(self):
        """当前显示比例（缓动中的值）。"""
        return self._shown

    def flow_phase(self):
        """高光相位 0~1（测试和探针用）。"""
        return self._flow

    def fill_width(self):
        """当前填充段宽度（像素），最短一整个圆头，和画出来的一致。"""
        w = float(self.width())
        if self._shown <= 0.002 or w <= 2:
            return 0.0
        return max(self._bar_h(), w * self._shown)

    def _bar_h(self):
        """绘制高（逻辑像素）：设备上恒为设计高度的整数行（6 ÷ 缩放）。"""
        dpr = float(getattr(self, "_dpr", 1.0) or 1.0)
        return max(2.0, float(self._h)) / dpr

    def _refresh_metrics(self):
        """按所在屏幕的缩放算控件高。

        设计高 6 是**物理**像素：控件逻辑高取 ceil(6/dpr)，分数缩放（125%/150%/175%）
        时再多留 1 逻辑像素给亚像素偏移 —— 否则控件只能画 ceil 个设备行，厚度会在
        5~6 之间来回变（用户在不同显示器上看到的"小问题"就是这个）。
        """
        try:
            dpr = float(self.devicePixelRatioF()) or 1.0
        except Exception:
            dpr = 1.0
        self._dpr = dpr
        need = float(self._h) / dpr
        extra = 0 if abs(need - round(need)) < 1e-6 else 1
        self._px = max(2, int(math.ceil(need)) + extra)
        self.setFixedHeight(self._px)

    def event(self, e):
        # 窗口拖到缩放不同的副屏：控件逻辑高要重算，否则物理厚度会变成 10px 那种
        if e.type() == getattr(QtCore.QEvent, "ScreenChangeInternal", object()):
            self._refresh_metrics()
        return super().event(e)

    def is_animating(self):
        """节拍器在不在跑（静止时必须是 False）。"""
        return self._anim.state() == QtCore.QAbstractAnimation.Running

    def sizeHint(self):
        return QtCore.QSize(240, self._px)

    def minimumSizeHint(self):
        return QtCore.QSize(40, self._px)

    # ------------------------------------------------------------------ 内部
    def _detach(self):
        bar, content = self._slider, self._content
        self._slider = None
        if bar is not None:
            for sig in ("valueChanged", "rangeChanged"):
                try:
                    getattr(bar, sig).disconnect(self._sync_from_slider)
                except Exception:
                    pass
        if content is not None:
            try:
                content.textChanged.disconnect(self.refresh)
            except Exception:
                pass

    def _is_empty(self):
        """清单一条内容都没有（同 Tk：`index("end-1c") == "1.0"`）。"""
        c = self._content
        if c is None:
            return False
        try:
            return not str(c.toPlainText())
        except Exception:
            return False

    def _sync_from_slider(self, *_args):
        bar = self._slider
        if bar is None:
            return
        try:
            lo, hi, value = int(bar.minimum()), int(bar.maximum()), int(bar.value())
        except Exception:
            return
        span = hi - lo
        short = span <= 0
        # 不足一屏：默认同 Tk（整条填满、可见）；只在显式要求时才藏起来
        self._apply_short_visibility(short and self._hide_when_short)
        if short:
            self.set_fraction(0.0 if self._is_empty() else 1.0)
            return
        self.set_fraction((value - lo) / float(span))

    def _apply_short_visibility(self, hide):
        hide = bool(hide and self._hide_when_short)
        if hide == self.isHidden():
            return
        self.setVisible(not hide)             # 隐藏时会走 hideEvent，顺带停表

    def _want_frames(self):
        """现在还要不要排帧。静止（追上了目标、也没刚滚过）就别占 CPU。"""
        if not self.isVisible() or _anim_scale() <= 0.0:
            return False
        if abs(self._fraction - self._shown) > _MIN_DELTA:
            return True                       # 还在朝目标缓动
        if not (0.0 < self._shown < 0.999):
            return False                      # 空 / 满：Tk 这时也不流动
        return self._flow_left > 0.0          # 刚滚过：再流一小段就停

    def _ensure_tick(self):
        running = self.is_animating()
        if self._want_frames():
            if not running:
                self._last_tick = time.perf_counter()
                self._anim.start()
        elif running:
            self._anim.stop()
            self._last_tick = 0.0

    def _advance(self, dt):
        """按真实经过时间推一帧（单位秒）。"""
        dt = 0.0 if dt < 0.0 else 0.1 if dt > 0.1 else float(dt)
        scale = _anim_scale()
        if scale <= 0.0:                      # 特效关闭档：不流动、直接到位
            self._shown = self._fraction
            self._flow = 0.0
            return
        # 一格 = Tk 的 12ms × 档位倍率（倍率越大走得越慢）
        step = dt / (_BASE_SECONDS * scale)
        diff = self._fraction - self._shown
        if abs(diff) > _MIN_DELTA:
            self._shown += diff * (1.0 - _EASE_KEEP ** step)
            self._flow_left = self._flow_idle
        if abs(self._fraction - self._shown) <= _MIN_DELTA:
            self._shown = self._fraction
        # 高光：只在「不满也不空」时流（同 Tk 的 _tick 返回值），且只在刚滚过之后
        if 0.0 < self._shown < 0.999 and self._flow_left > 0.0:
            self._flow = (self._flow + _FLOW_PER_BASE * step) % 1.0
            self._flow_left = max(0.0, self._flow_left - dt)
        elif not (0.0 < self._shown < 0.999):
            self._flow = 0.0                  # 空/满时高光归零，停在起点外

    def _on_frame(self, _v):
        now = time.perf_counter()
        dt = now - self._last_tick if self._last_tick > 0.0 else 0.0
        self._last_tick = now
        self._advance(dt)
        self.update()
        if not self._want_frames():
            self._anim.stop()
            self._last_tick = 0.0

    def _on_loop_end(self):
        """FrameAnim 走完一腿。这不是补间，要接着排下一腿。"""
        if self._want_frames():
            self._last_tick = time.perf_counter()
            self._anim.start()
        else:
            self._last_tick = 0.0

    def showEvent(self, e):
        super().showEvent(e)
        self._refresh_metrics()               # 这时才知道真实屏幕缩放
        self._ensure_tick()                   # 切回这一页时接着流

    def hideEvent(self, e):
        self._anim.stop()                     # 看不见就别排帧
        self._last_tick = 0.0
        super().hideEvent(e)

    # ------------------------------------------------------------------ 画
    def _colors(self):
        """(轨道, 渐变左, 渐变右)，全按当前主题现算。"""
        th = self._theme
        track = QtGui.QColor(str(th.get("entry_bg") or "#e8e8e8"))
        base = str(th.get("card_sel_bar") or th.get("accent_bg") or "#2f7fd1")
        try:
            c0 = QtGui.QColor(look.shade(base, -22))
            c1 = QtGui.QColor(look.shade(base, 16))
        except Exception:
            c0, c1 = QtGui.QColor("#2a6fb8"), QtGui.QColor("#3f8cd8")
        if not track.isValid():
            track = QtGui.QColor("#e8e8e8")
        if not c0.isValid():
            c0 = QtGui.QColor("#2a6fb8")
        if not c1.isValid():
            c1 = QtGui.QColor("#3f8cd8")
        return track, c0, c1

    def paintEvent(self, _e):
        w = float(self.width())
        if w <= 2.0:
            return
        # 画在「设计高度 ÷ 缩放」的整设备行上：控件逻辑高可能多出 1 像素（见 _refresh_metrics），
        # 这里再按窗口坐标的小数偏移对齐一次，厚度才不会在 5~6 物理像素之间来回变
        dpr = float(getattr(self, "_dpr", 1.0) or 1.0)
        hh = self._bar_h()
        try:
            top = float(self.mapTo(self.window(), QtCore.QPoint(0, 0)).y())
        except Exception:
            top = 0.0
        y0 = (top * dpr - math.floor(top * dpr)) / dpr
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setPen(QtCore.Qt.NoPen)
        radius = hh / 2.0                     # 胶囊
        track, c0, c1 = self._colors()
        # 轨道：整条
        p.setBrush(track)
        p.drawRoundedRect(QtCore.QRectF(0.0, y0, w, hh), radius, radius)
        fill_w = self.fill_width()
        if fill_w <= 0.0:
            return
        path = QtGui.QPainterPath()
        path.addRoundedRect(QtCore.QRectF(0.0, y0, fill_w, hh), radius, radius)
        p.save()
        p.setClipPath(path)                   # 高光和填充一起裁圆角（两端不会露方角）
        grad = QtGui.QLinearGradient(0.0, 0.0, fill_w, 0.0)
        grad.setColorAt(0.0, c0)              # 左暗右亮，同 Tk 的 _fill_img
        grad.setColorAt(1.0, c1)
        p.fillRect(QtCore.QRectF(0.0, y0, fill_w, hh), grad)
        # 流动高光：宽 max(40, w*0.38)，从填充段左端外扫到右端外，三角衰减
        light_w = max(40.0, w * 0.38)
        x = -light_w + (fill_w + light_w) * self._flow
        lg = QtGui.QLinearGradient(x, 0.0, x + light_w, 0.0)
        lg.setColorAt(0.0, QtGui.QColor(255, 255, 255, 0))
        lg.setColorAt(0.5, QtGui.QColor(255, 255, 255, _LIGHT_ALPHA))
        lg.setColorAt(1.0, QtGui.QColor(255, 255, 255, 0))
        p.fillRect(QtCore.QRectF(x, y0, light_w, hh), lg)
        p.restore()
        p.end()
