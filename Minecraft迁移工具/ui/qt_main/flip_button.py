# ui/qt_main/flip_button.py
"""Qt 主界面的「开始迁移」3D 翻转按钮（对齐 Tk 版 ui/flip_button.py 的视觉与手感）。

三面语义同 Tk 版：正面绿（🚀 开始迁移）/ 正面黄（模拟运行打开时）/ 背面红（⏳ 迁移中…）。
点下去翻红、跑完翻回；翻转用真透视（四角 3D 旋转 → 相机投影 → QTransform.quadToQuad 贴面），
90° 时收成一条 2px 的 accent 亮线。手感三档与 Tk 共用配置键 start_btn_feel。

Tk 版要 PIL 烤帧表、Tk text item 补字体回退；Qt 的 QPainter 有抗锯齿、字体回退和
透视变换，所以这里每帧现画，不需要帧表。

⚠ 本模块只 import PySide6（无 tkinter）。对外接口兼容 QPushButton 的常用部分
（clicked / setText / text / setEnabled），主窗口原来对 start_btn 的调用不用改。
"""
import math
import re
import time

from PySide6 import QtCore, QtGui, QtWidgets

from ui import qt_button_icons as icons
from ui.qt_main import backdrop
from utils import fx

# ---- 配色（与 ui/flip_button.py 同值）----
FACE_IDLE = {"face_top": "#1b2a20", "face_bot": "#0a120d",
             "face_top_hover": "#25382b", "face_bot_hover": "#0f1a13",
             "edge": "#3d5647", "edge_hot": "#7ee0a8", "accent": "#46cf8a",
             "title": "#eefaf2"}
FACE_SEARCH = {"face_top": "#2c1a1a", "face_bot": "#120a0a",
               "face_top_hover": "#3d2424", "face_bot_hover": "#1a0f0f",
               "edge": "#5c3c3c", "edge_hot": "#ff9b9b", "accent": "#ff5a5a",
               "title": "#fdeeee"}
FACE_DRY = {"face_top": "#2a2517", "face_bot": "#12100a",
            "face_top_hover": "#3a3320", "face_bot_hover": "#191510",
            "edge": "#5a5136", "edge_hot": "#ffd76e", "accent": "#f5c451",
            "title": "#fffaf0"}
FACE_DISABLED = {"face_top": "#262626", "face_bot": "#111111",
                 "face_top_hover": "#262626", "face_bot_hover": "#111111",
                 "edge": "#4a4a4a", "edge_hot": "#4a4a4a", "accent": "#6e6e6e",
                 "title": "#9a9a9a"}
FACE_IDLE_L = {"face_top": "#2fb36a", "face_bot": "#1f8f52",
               "face_top_hover": "#3cc678", "face_bot_hover": "#27a05d",
               "edge": "#1a7a45", "edge_hot": "#8ff0b8", "accent": "#c6f7da",
               "title": "#ffffff"}
FACE_SEARCH_L = {"face_top": "#e5534b", "face_bot": "#c4302b",
                 "face_top_hover": "#f0645b", "face_bot_hover": "#d33a34",
                 "edge": "#a82722", "edge_hot": "#ffb3ae", "accent": "#ffd6d3",
                 "title": "#ffffff"}
FACE_DRY_L = {"face_top": "#f6c046", "face_bot": "#e3a21f",
              "face_top_hover": "#fbcd5c", "face_bot_hover": "#eeb02e",
              "edge": "#c08413", "edge_hot": "#fff1c2", "accent": "#7a4f05",
              "title": "#3b2600"}
FACE_DISABLED_L = {"face_top": "#f2f2f2", "face_bot": "#e4e4e4",
                   "face_top_hover": "#f2f2f2", "face_bot_hover": "#e4e4e4",
                   "edge": "#cfcfcf", "edge_hot": "#cfcfcf", "accent": "#bdbdbd",
                   "title": "#8a8a8a"}

# 三档手感（与 Tk 版 PRESETS 同值；配置键也相同）
PRESETS = {
    "crisp":    {"ms": 340, "over": 1.20, "sink": 0.05},
    "standard": {"ms": 460, "over": 0.85, "sink": 0.06},
    "heavy":    {"ms": 720, "over": 0.45, "sink": 0.10},
}
FEELS = ("crisp", "standard", "heavy")
DEFAULT_FEEL = "standard"
FEEL_LABELS = {"crisp": "干脆", "standard": "标准", "heavy": "沉"}
FEEL_KEY = "start_btn_feel"

_RADIUS = 8.0
_ACCENT_W = 3.0
_ACCENT_INSET_X = 4.0
_ACCENT_INSET_Y = 6.0
_BORDER_W = 1.2
_BORDER_INSET = 0.8
_CAM = 900.0
_SHADE_MAX = 150 / 255.0
_SWEEP_MS = 780.0
_SWEEP_PEAK = 80
_SWEEP_HALF_RATIO = 110.0 / 420.0
_STRIPE_ALPHA = 26
_STRIPE_W = 6.0
_STRIPE_STEP = 28.0
_STRIPE_SPEED = 55.0
_PROGRESS_H = 3.0
_PROGRESS_MIN = 0.06
_TEXT_LO, _TEXT_HI = 0.15, 0.45
_HOVER_IN_MS, _HOVER_OUT_MS = 90.0, 150.0
_TICK_MS = 8
# 正面文字的呼吸（和 ui/qt_main/pulse_demo.py 同周期）
_WAVE_MS = 1400.0       # 一个完整呼吸周期（1.4 秒）
_WAVE_DARK_FLOOR = 0.72
_WAVE_LIGHT_FLOOR = 0.78
_WAVE_LIGHT_DRY_FLOOR = 0.84
_EMOJI_HEAD = re.compile(
    r"^([\U0001F000-\U0001FAFF\u2190-\u21FF\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\s]+)(.*)$",
    re.S)


def _split_emoji_prefix(label):
    """把 "🚀 开始迁移" 拆成 ("🚀 ", "开始迁移")，呼吸只作用在正文上。"""
    m = _EMOJI_HEAD.match(label or "")
    if not m:
        return "", label or ""
    return m.group(1), m.group(2)


_WAVE_FRAME = 33        # 30fps 足够，别为一行字把整个按钮按 60fps 重绘


def _clamp(v, lo=0.0, hi=1.0):
    return lo if v < lo else hi if v > hi else v


def _ease_out_back(t, s):
    """ease-out-back：末端冲过头再回弹（与 Tk 版同公式）。"""
    t = _clamp(t)
    u = t - 1.0
    return 1.0 + (s + 1.0) * u * u * u + s * u * u


def _mix(c1, c2, k):
    a, b = QtGui.QColor(c1), QtGui.QColor(c2)
    k = _clamp(k)
    return QtGui.QColor(int(a.red() + (b.red() - a.red()) * k),
                        int(a.green() + (b.green() - a.green()) * k),
                        int(a.blue() + (b.blue() - a.blue()) * k))


def project(w, h, ang, sink):
    """矩形四角绕水平中轴旋转 ang 后的透视投影（左上、右上、右下、左下）。与 Tk 版同公式。"""
    c, s = math.cos(ang), math.sin(ang)
    k0 = 1.0 - sink * abs(s)
    out = []
    for x, y in ((0.0, 0.0), (float(w), 0.0), (float(w), float(h)), (0.0, float(h))):
        dy = y - h / 2.0
        k = _CAM / (_CAM + dy * s) * k0
        out.append(QtCore.QPointF((x - w / 2.0) * k + w / 2.0, dy * c * k + h / 2.0))
    return out


def _schemes(dark):
    if dark:
        return {"idle": FACE_IDLE, "dry": FACE_DRY, "back": FACE_SEARCH, "off": FACE_DISABLED}
    return {"idle": FACE_IDLE_L, "dry": FACE_DRY_L, "back": FACE_SEARCH_L, "off": FACE_DISABLED_L}


class FlipButton(QtWidgets.QPushButton):
    """三面翻转按钮。f：0 = 正面朝外，1 = 背面朝外（翻转途中带过冲，可略超出 0~1）。"""

    def __init__(self, text="", parent=None, dark=True, feel=DEFAULT_FEEL, dry_run=False):
        super().__init__(text, parent)
        self._labels = {"front": str(text), "back": ""}
        self._dark = bool(dark)
        self._feel = feel if feel in PRESETS else DEFAULT_FEEL
        self._dry = bool(dry_run)
        self._f = 0.0                 # 当前翻面进度
        self._target = "front"        # 目的地（动画开始时写，不是当前面）
        self._shown_side = "front"    # 当前真正朝外的那一面（动画结束才变）
        self._anim_t0 = None
        self._anim_from = 0.0
        self._done_cb = None
        self._knife_once = False
        self._hv = 0.0                # hover 量
        self._hv_target = 0.0
        self._sweep_t0 = None
        self._back_t0 = time.perf_counter()
        self._progress = None         # None = 不定进度（脉冲），float = 0~1
        self._inert = False           # 迁移期间锁定点击，背面仍有悬停反馈
        self._wave = True             # 正面整句呼吸
        self._wave_phase = 0.0
        self._t_last = time.perf_counter()
        self._timer = QtCore.QTimer(self)
        self._timer.setTimerType(QtCore.Qt.PreciseTimer)
        self._timer.timeout.connect(self._tick)
        self.setAttribute(QtCore.Qt.WA_Hover, True)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        self.setMinimumHeight(44)
        f = self.font()
        f.setBold(True)
        f.setPixelSize(19)          # Tk：14pt bold（96dpi ≈ 18.7px）
        self.setFont(f)

    # ---------------- 对外 ----------------
    def setText(self, text):
        """只写**正面**文案（同 Tk 的 set_text）；背面走 set_back_text。"""
        self._labels["front"] = str(text)
        super().setText(str(text))
        self.updateGeometry()
        self.update()

    def text(self):
        """当前**真正显示**的那一面的文案（动画结束才切，不是目的地）。"""
        return self._labels.get(self._shown_side, "")

    def is_back(self):
        """当前真正朝外的是不是背面（动画结束才为 True）。"""
        return self._shown_side == "back"

    def flip_to_back(self, text=None):
        if text is not None:
            self._labels["back"] = str(text)
        if self._target == "back":      # 重复更新文案不重启翻面
            self.update()
            return
        self._back_t0 = time.perf_counter()
        self._done_cb = None            # 反向打断时，原来等着的回调作废
        self._start_flip("back")

    def set_back_text(self, text=None):
        """Update the reverse-side label without changing the front label."""
        value = "" if text is None else str(text)
        self._labels["back"] = value
        if self._shown_side == "back":
            super().setText(value)
        self.updateGeometry()
        self.update()

    def flip_to_front(self, text=None, done=None):
        if text is not None:
            self._labels["front"] = str(text)
        if self._target == "front":
            if self._anim_t0 is None:
                self._done_cb = done
                self._finish_cb()
            self.update()
            return
        self._done_cb = done
        self._start_flip("front")

    def set_progress(self, frac):
        """背面底部进度条：None = 不定进度（来回脉冲），0~1 = 实际进度。

        0.0 表示隐藏进度条（窗口还没收到第一条进度），不是"画一条最短的"。
        """
        self._progress = None if frac is None else _clamp(float(frac))
        self.update()

    def set_inert(self, flag):
        """迁移期间锁住点击，保留背面斜纹、进度条和悬停提亮。"""
        self._inert = bool(flag)
        if self._inert:
            self.setDown(False)  # 倒计时结束时可能还按着，锁定后收不到正常的释放事件
        self.update()

    def set_dry_run(self, flag):
        self._dry = bool(flag)
        self.update()

    def set_feel(self, feel):
        if feel in PRESETS:
            self._feel = feel

    def get_feel(self):
        return self._feel

    def set_wave(self, flag):
        """正面文字呼吸开关（默认开）。"""
        self._wave = bool(flag)
        self._ensure_tick()
        self.update()

    def wave(self):
        return self._wave

    def set_dark(self, dark):
        self._dark = bool(dark)
        self.update()

    def _widest_label(self):
        """Tk 版撑宽度用的是「四张面 + 倒计时文案」里最宽的那条
        (ui/flip_button.py:`_btn_text_width` 取 max,倒计时是运行时才换上去的
        第五种文案,不预先算进去会被裁掉半个字)。"""
        fm = QtGui.QFontMetrics(self.font())
        texts = [self._labels.get("front", ""), self._labels.get("back", "")]
        try:
            from utils.i18n import trp
            texts.append(trp("⏳ {0} 秒后开始", 10))
        except Exception:
            pass
        return max([fm.horizontalAdvance(t) for t in texts] or [0])

    def sizeHint(self):
        # 宽度算式对齐 Tk:`最宽文案 + _BTN_TEXT_PAD(18) + extra_w(14)`,最小 44。
        # 原来只量正面两张面、内边距写 2*18+8 = 44,结果比 Tk 短一截。
        return QtCore.QSize(max(44, self._widest_label() + 18 + 14), 44)

    def minimumSizeHint(self):
        return self.sizeHint()

    # ---------------- 事件 ----------------
    def _hover_ok(self):
        """现在要不要响应 hover：正面同 Tk —— 禁用就不亮；背面同 Tk —— 一直亮
        （迁移中按钮是 disabled 状态，但背面红面必须照样能提亮）。"""
        return self.isEnabled() or self._target == "back"

    def enterEvent(self, e):
        if self._hover_ok():
            self._hv_target = 1.0
            self._sweep_t0 = time.perf_counter() if (
                self._target == "back" or fx.anim_scale() > 0) else None
            self._ensure_tick()
        super().enterEvent(e)

    def leaveEvent(self, e):
        icons.forget(self)
        self._hv_target = 0.0
        if self._target == "back" or not self._hv:
            self._sweep_t0 = None
        self._ensure_tick()
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        # inert（迁移中锁按钮）：像 Tk 的 _on_click 一样什么都不做，但特效不受影响
        if self._inert:
            e.ignore()
            return
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        if self._inert:
            e.ignore()
            return
        super().mouseReleaseEvent(e)

    def keyPressEvent(self, e):
        if self._inert and e.key() in (QtCore.Qt.Key_Space, QtCore.Qt.Key_Return,
                                       QtCore.Qt.Key_Enter):
            e.ignore()
            return
        super().keyPressEvent(e)

    def changeEvent(self, e):
        if e.type() == QtCore.QEvent.EnabledChange:
            self.setCursor(QtCore.Qt.PointingHandCursor if self.isEnabled()
                           else QtCore.Qt.ArrowCursor)
            # 背面同 Tk：禁用只影响点击，不该把悬停亮度抹掉（迁移中指针还压在按钮上）
            if not self._hover_ok():
                self._clear_hover()
            self._ensure_tick()  # 扫描完成重新启用时，指针不动也要恢复呼吸
            self.update()
        super().changeEvent(e)

    # ---------------- 动画 ----------------
    def _start_flip(self, target):
        self._target = target
        self._anim_from = self._f
        self._knife_once = False
        self._anim_t0 = time.perf_counter()
        super().setText(self._labels[target])
        if target == "front":
            self._sweep_t0 = None
        # 同一轮事件中校验就失败时还没离开正面，直接收尾，避免凭空闪出背面。
        if self._anim_from == float(target == "back"):
            self._finish_flip()
            self._ensure_tick()
            self.update()
            return
        # 正面反光结束后指针可能还在，翻到背面时恢复原有循环扫光。
        if target == "back" and self._hv_target and self._sweep_t0 is None:
            self._sweep_t0 = self._anim_t0
        # 翻面用的是常色帧，悬停亮度必须先归零（Tk _animate 同）：否则
        # 「点开始 → 取消 → 翻回正面」第一帧就是最亮的悬停色。
        self._hv = 0.0
        self._ensure_tick()

    def _finish_flip(self):
        self._f = float(self._target == "back")
        self._anim_t0 = None
        self._knife_once = False
        self._shown_side = self._target
        if self._target == "front":
            self._finish_cb()

    def _finish_cb(self):
        cb, self._done_cb = self._done_cb, None
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

    def _clear_hover(self):
        self._hv = self._hv_target = 0.0
        self._sweep_t0 = None
        icons.forget(self)

    def showEvent(self, e):
        self._ensure_tick()
        super().showEvent(e)

    def hideEvent(self, e):
        self._clear_hover()
        self._timer.stop()          # 藏起来就别烧 CPU 了，显示时会重新起表
        super().hideEvent(e)

    def _ensure_tick(self):
        want = self._wanted_interval()
        if want is None:
            self._timer.stop()
            return
        if not self._timer.isActive():
            self._t_last = time.perf_counter()
        if self._timer.interval() != want or not self._timer.isActive():
            self._timer.start(want)

    def _frame_ms(self):
        """这一帧隔多久：跟随刷新率（同 Tk 的 anim.frame_ms），240Hz 下 4ms。"""
        try:
            from utils import anim
            return max(4, min(33, int(anim.frame_ms(self.window()))))
        except Exception:
            return _TICK_MS

    def _wanted_interval(self):
        """只在真有东西在动时起表：翻转 / hover 渐变 / 扫光 / 背面斜纹，否则停表。"""
        if self._anim_t0 is not None or abs(self._hv - self._hv_target) > 1e-3:
            return self._frame_ms()
        if self._sweep_t0 is not None and self._hv > 0:
            return self._frame_ms()     # 正面只掠过一次，背面循环扫光
        if (self._shown_side == "front" and self._wave and self.isVisible()
                and self.isEnabled() and fx.anim_scale() > 0):
            return _WAVE_FRAME
        if self._shown_side == "back" and self.isVisible():
            # 背面斜纹：Qt 每帧都要重绘（不像 Tk 换预烤图），按 Tk 的相位密度
            # （180 相位 / 2.417s ≈ 13.4ms）压到不低于 13ms，别白烧 CPU
            return max(self._frame_ms(), 13)
        return None

    def _tick(self):
        now = time.perf_counter()
        dt = max(0.0, (now - self._t_last) * 1000.0)
        self._t_last = now
        # 停表恢复时 _ensure_tick 会重置 _t_last，跳过暂停的时间。
        if self._wave:
            self._wave_phase = (self._wave_phase + dt / _WAVE_MS) % 1.0
        # 翻面帧不画悬停，落稳后才开始淡入，避免边框突然亮到满格。
        if self._anim_t0 is None:
            if self._hv < self._hv_target:
                self._hv = min(self._hv_target, self._hv + dt / _HOVER_IN_MS)
            elif self._hv > self._hv_target:
                self._hv = max(self._hv_target, self._hv - dt / _HOVER_OUT_MS)
        if (self._target == "front" and self._sweep_t0 is not None
                and (not self._hv and not self._hv_target
                     or (now - self._sweep_t0) * 1000 >= _SWEEP_MS * fx.anim_scale())):
            self._sweep_t0 = None
        if self._anim_t0 is not None:
            p = PRESETS[self._feel]
            # 反向时从上一帧角度接续，按剩余距离缩短时长。
            delta = float(self._target == "back") - self._anim_from
            t = (now - self._anim_t0) * 1000.0 / max(1.0, p["ms"] * abs(delta))
            if t >= 1.0:
                self._finish_flip()  # 长帧直接落位，不能把最后一帧画成 2px 亮线
            else:
                f = self._anim_from + delta * _ease_out_back(t, p["over"])
                if (self._f < 0.5) != (f < 0.5):
                    self._knife_once = True
                self._f = f
        # 仅待机文字呼吸可随失焦窗口的视频一起重画，翻转和交互仍逐帧响应。
        if (self._wave and self._shown_side == "front" and self._anim_t0 is None
                and not self._hv and not self._hv_target and not self.isDown()
                and not self.window().isActiveWindow()):
            backdrop.update_idle_decoration(self)
        else:
            self.update()
        want = self._wanted_interval()
        if want is None:
            self._timer.stop()
        elif want != self._timer.interval():
            self._timer.start(want)

    # ---------------- 画 ----------------
    def _palette(self, side, animating):
        sc = _schemes(self._dark)
        if side == "back":
            return sc["back"]               # 背面永不灰（否则「迁移中」只剩一块灰）
        if not self.isEnabled() and not animating:
            return sc["off"]                # 翻转过程不切灰（否则前半程闪一下）
        return sc["dry"] if self._dry else sc["idle"]

    def _face_path(self, w, h):
        path = QtGui.QPainterPath()
        path.addRoundedRect(QtCore.QRectF(_BORDER_INSET, _BORDER_INSET,
                                          w - 2 * _BORDER_INSET, h - 2 * _BORDER_INSET),
                            _RADIUS, _RADIUS)
        return path

    def _draw_face(self, p, w, h, side, pal, hv, text_alpha, shade=0.0, now=None,
                   show_bar=True):
        now = time.perf_counter() if now is None else now
        path = self._face_path(w, h)
        grad = QtGui.QLinearGradient(0, 0, 0, h)
        grad.setColorAt(0.0, _mix(pal["face_top"], pal["face_top_hover"], hv))
        grad.setColorAt(1.0, _mix(pal["face_bot"], pal["face_bot_hover"], hv))
        p.fillPath(path, QtGui.QBrush(grad))

        p.save()
        p.setClipPath(path)
        if side == "back":
            # 斜纹按真实时间流动：颜色取这一面配色的 accent（暗 #ff5a5a / 浅 #ffd6d3）。
            # 白/黑斜纹压在暗红面上反差太大（实测亮度抬 +23，Tk 只 +7）。
            off = ((now - self._back_t0) * _STRIPE_SPEED) % _STRIPE_STEP
            sc = QtGui.QColor(pal["accent"])
            sc.setAlpha(_STRIPE_ALPHA)
            sp = QtGui.QPen(sc)
            sp.setWidthF(_STRIPE_W)
            p.setPen(sp)
            x = -h - _STRIPE_STEP
            while x < w + h:
                x0 = x + off
                p.drawLine(QtCore.QPointF(x0, h), QtCore.QPointF(x0 + h, 0))
                x += _STRIPE_STEP
            # 底部 3px 进度条，同 Tk：颜色 pal["accent"]、贴底（y = h-3）。
            # 翻转中不画（Tk 在动画开始 _apply_bar(None)）；progress 为 0 时也不画
            # （不再用 _PROGRESS_MIN 强留一截）。
            if show_bar:
                if self._progress is None:
                    ph = (now - self._back_t0) * (2.0 * math.pi / 2.417)
                    frac = max(_PROGRESS_MIN, 0.5 - 0.5 * math.cos(ph))
                else:
                    frac = self._progress
                if frac > 1e-4:
                    p.fillRect(QtCore.QRectF(0, h - _PROGRESS_H, w * frac, _PROGRESS_H),
                               QtGui.QBrush(QtGui.QColor(pal["accent"])))
        glint = None
        if side == "front" and show_bar and self.isEnabled() and not self._inert:
            if self.isDown():
                shadow = QtGui.QLinearGradient(0, 0, 0, h)
                shadow.setColorAt(0, QtGui.QColor(0, 0, 0, 95))
                shadow.setColorAt(.24, QtGui.QColor(0, 0, 0, 36))
                shadow.setColorAt(1, QtGui.QColor(0, 0, 0, 12))
                p.fillPath(path, shadow)
            elif hv > 0 and fx.anim_scale() > 0:
                glint = self._draw_glint(p, w, h, pal, hv, now)
        elif side == "back" and hv > 0:
            self._draw_sweep(p, w, h, hv, now)
        if shade > 0:
            p.fillRect(QtCore.QRectF(0, 0, w, h), QtGui.QColor(0, 0, 0, int(255 * shade)))
        p.restore()

        # 左侧竖条（内缩胶囊）
        # 颜色同 Tk：lerp(edge, accent, hv) —— 静止时等于描边色（几乎看不见），
        # 悬停才点亮。写死 accent 的话正常态就挂着一条亮绿杠，很扎眼。
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(_mix(pal["edge"], pal["accent"], hv))
        p.drawRoundedRect(QtCore.QRectF(_ACCENT_INSET_X, _ACCENT_INSET_Y, _ACCENT_W,
                                        max(2.0, h - 2 * _ACCENT_INSET_Y)),
                          _ACCENT_W / 2.0, _ACCENT_W / 2.0)
        # 细描边：hover 时 lerp(edge, edge_hot)
        pen = QtGui.QPen(_mix(pal["edge"], pal["edge_hot"], hv))
        pen.setWidthF(_BORDER_W)
        p.setPen(pen)
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawPath(path)

        if text_alpha > 0.02:
            label = self._labels.get(side, "")
            f = self.font()
            p.setFont(f)
            rect = QtCore.QRectF(_ACCENT_INSET_X + _ACCENT_W, 0,
                                 w - _ACCENT_INSET_X - _ACCENT_W, h)
            if side == "front" and label and self.isEnabled():
                self._draw_front_label(p, rect, label, pal, text_alpha, hv, glint)
            else:
                c = QtGui.QColor(pal["title"])
                c.setAlphaF(_clamp(text_alpha))
                p.setPen(c)
                if side == "back":
                    p.save()
                    p.setOpacity(_clamp(text_alpha))
                    p.setPen(QtGui.QColor(pal["title"]))
                    # 复用背面斜纹时钟，只有悬停时图标才换帧。
                    icons.paint_label(self, p, rect, label, schedule=False, busy=True)
                    p.restore()
                else:
                    p.drawText(rect, QtCore.Qt.AlignCenter, label)

    def _draw_glint(self, p, w, h, pal, hv, now):
        """点亮左侧竖条周围，上沿的反光只走一遍，避开图标和文字。"""
        tint = QtGui.QColor(pal["edge_hot"])
        halo = QtGui.QRadialGradient(_ACCENT_INSET_X, h / 2, h * .78)
        tint.setAlpha(round(55 * hv))
        halo.setColorAt(0, tint)
        tint.setAlpha(0)
        halo.setColorAt(1, tint)
        p.fillRect(QtCore.QRectF(0, 0, h, h), halo)
        if self._sweep_t0 is None:
            return
        t = _clamp((now - self._sweep_t0) * 1000 / fx.ms(_SWEEP_MS))
        radius = min(42.0, w * .22)
        x = -radius + (w + 2 * radius) * t
        shine = QtGui.QRadialGradient(0, 0, 1)
        shine.setColorAt(0, QtGui.QColor(255, 255, 240, round(205 * hv)))
        tint.setAlpha(round(75 * hv))
        shine.setColorAt(.35, tint)
        tint.setAlpha(0)
        shine.setColorAt(1, tint)
        p.save()
        p.translate(x, 1.5)
        p.scale(radius, min(9.0, h * .2))
        p.fillRect(QtCore.QRectF(-1, -1, 2, 2), shine)
        p.restore()
        return t

    def _draw_exhaust(self, p, slot, pal, hv, t):
        """复用上沿反光的进度，在火箭左下方点亮一次尾焰。"""
        if not 0 < t < 1:
            return
        size = min(slot.width(), slot.height())
        nozzle = slot.center() + QtCore.QPointF(-.20 * size, .25 * size)
        p.save()
        # 英文长标签的左侧留白较少，避开竖条、圆角和文字。
        p.setClipRect(QtCore.QRectF(10, 3, max(0., slot.right() - 10), slot.height() - 6))
        p.translate(nozzle)
        glow = QtGui.QRadialGradient(0, 0, 13)
        tint = QtGui.QColor(pal["edge_hot"])
        tint.setAlpha(round(142 * hv * math.sin(math.pi * t)))
        glow.setColorAt(0, tint)
        tint.setAlpha(0)
        glow.setColorAt(1, tint)
        p.fillRect(QtCore.QRectF(-13, -13, 26, 26), glow)
        # 三道错开的短火花，沿喷口向外散开，各自淡出。
        pen = QtGui.QPen()
        pen.setCapStyle(QtCore.Qt.RoundCap)
        spark = QtGui.QColor(pal["edge_hot"] if self._dark else "#fffbee")
        for delay, dx, dy, width in ((0., -18, 4, 1.4), (.10, -15, 10, 2.), (.23, -7, 11, 1.3)):
            u = (t - delay) / .75
            if 0 < u < 1:
                fade = math.sin(math.pi * u)
                spark.setAlpha(round(240 * hv * fade))
                pen.setColor(spark)
                pen.setWidthF(width)
                p.setPen(pen)
                ray = QtCore.QPointF(dx, dy)
                tip = 1 - (1 - u) ** 2
                p.drawLine(ray * (tip - .36 * fade), ray * tip)
        p.restore()

    def _draw_sweep(self, p, w, h, hv, now=None):
        """悬停白色斜扫光（对齐 Tk 的 _sweep_layer）：

        · 行程 -0.35w → +1.35w（Tk 的 x 范围）；
        · 带子向右下倾斜：Tk 按行位移，带心越往下越靠左，所以渐变轴取
          左上 → 右下（旧版取的是反方向，镜像了）；
        · 悬停期间每 780ms 循环一趟（不是只扫一次就走完收工）。
        """
        if self._sweep_t0 is None:
            return
        now = time.perf_counter() if now is None else now
        t = ((now - self._sweep_t0) * 1000.0 / _SWEEP_MS) % 1.0
        # 半宽按比例取（照抄绝对 110px 会把窄按钮整面刷白），下限同 Tk 的 24px
        half = max(24.0, w * _SWEEP_HALF_RATIO)
        cx = -0.35 * w + 1.7 * w * t
        sg = QtGui.QLinearGradient(cx - half, 0.0, cx + half, h)
        peak = QtGui.QColor(255, 255, 255, int(_SWEEP_PEAK * hv))
        clear = QtGui.QColor(255, 255, 255, 0)
        sg.setColorAt(0.0, clear)
        sg.setColorAt(0.5, peak)
        sg.setColorAt(1.0, clear)
        p.fillRect(QtCore.QRectF(0, 0, w, h), QtGui.QBrush(sg))

    def _wave_source(self, label, color):
        """按文字、颜色、字体和缩放缓存底图，呼吸时只调整绘制透明度。"""
        cache = getattr(self, "_wave_cache", None)
        if cache is None:
            cache = self._wave_cache = {}
        key = (label, color.name(), self.font().key(), self.devicePixelRatioF())
        pm = cache.get(key)
        if pm is not None:
            return pm
        fm = QtGui.QFontMetricsF(self.font())
        dpr = max(1.0, float(self.devicePixelRatioF()))   # 按屏幕 DPR 渲染，别让系统再放大
        w = int(math.ceil(fm.horizontalAdvance(label))) + 6
        h = int(math.ceil(fm.height())) + 6
        pm = QtGui.QPixmap(max(1, int(w * dpr)), max(1, int(h * dpr)))
        pm.setDevicePixelRatio(dpr)
        pm.fill(QtCore.Qt.transparent)
        pp = QtGui.QPainter(pm)
        pp.setRenderHint(QtGui.QPainter.TextAntialiasing)
        pp.setFont(self.font())
        pp.setPen(color)
        pp.drawText(QtCore.QPointF(3.0, 3.0 + fm.ascent()), label)
        pp.end()
        if len(cache) > 8:
            cache.clear()
        cache[key] = pm
        return pm

    def _draw_front_label(self, p, rect, label, pal, text_alpha, hv, glint):
        """整行文字轻轻呼吸，图标、字形和边缘始终保持清晰。"""
        color = QtGui.QColor(pal["title"])
        # 表情/符号前缀（🚀 之类）不参与呼吸。
        pref, body = _split_emoji_prefix(label)
        if not body:
            p.setOpacity(_clamp(text_alpha))
            p.setPen(color)
            p.drawText(rect, QtCore.Qt.AlignCenter, label)
            p.setOpacity(1.0)
            return
        fm = QtGui.QFontMetricsF(self.font())
        pref_w = fm.horizontalAdvance(pref) if pref else 0.0
        body_w = fm.horizontalAdvance(body)
        x0 = rect.center().x() - (pref_w + body_w) / 2.0
        glyph = pref.strip().removesuffix("\ufe0f")
        if glyph:
            p.setOpacity(_clamp(text_alpha))
            slot = QtCore.QRectF(x0, rect.top(), pref_w, rect.height())
            if glyph == "🚀" and glint is not None:
                self._draw_exhaust(p, slot, pal, hv, glint)
            icons.draw(self, p, glyph, slot, color, schedule=False,
                       hovered=bool(self._hv_target and not self._inert and self._wave))
            p.setOpacity(1.0)
        src = self._wave_source(body, color)
        oh = src.height() / (src.devicePixelRatio() or 1.0)
        # 悬停时收小呼吸幅度，避免高亮边框衬得文字发灰。
        opacity = self._wave_opacity() if self._wave and fx.anim_scale() > 0 else 1.0
        p.setOpacity(_clamp(text_alpha) * (opacity + (1.0 - opacity) * .8 * hv))
        p.drawPixmap(int(round(x0 + pref_w - 3.0)),
                     int(round(rect.center().y() - oh / 2.0)), src)
        p.setOpacity(1.0)

    def _wave_opacity(self):
        """整句的余弦呼吸，浅色模拟运行保留最高文字对比度。"""
        if self._dark:
            floor = _WAVE_DARK_FLOOR
        else:
            floor = _WAVE_LIGHT_DRY_FLOOR if self._dry else _WAVE_LIGHT_FLOOR
        breath = 0.5 - 0.5 * math.cos(2.0 * math.pi * self._wave_phase)
        return floor + (1.0 - floor) * breath

    def _draw_knife(self, p, w, h, ang, side):
        pal = self._palette(side, True)
        q = project(w, h, ang, PRESETS[self._feel]["sink"])
        xs = [pt.x() for pt in q]
        x0, x1 = min(xs), max(xs)
        if x1 - x0 < 2:
            x0, x1 = w / 2.0 - 1, w / 2.0 + 1
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(pal["accent"]))
        p.drawRoundedRect(QtCore.QRectF(x0, h / 2.0 - 1.0, x1 - x0, 2.0), 1.0, 1.0)

    def paintEvent(self, _e):
        w, h = float(self.width()), float(self.height())
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.TextAntialiasing, True)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        f = self._f
        side = "front" if f < 0.5 else "back"
        ang = (f * math.pi) if side == "front" else ((f - 1.0) * math.pi)
        ang = max(-math.pi, min(math.pi, ang))
        animating = self._anim_t0 is not None
        pal = self._palette(side, animating)
        now = time.perf_counter()
        if self._knife_once or (animating and abs(math.cos(ang)) < 0.02):
            self._knife_once = False
            self._draw_knife(p, w, h, math.pi / 2.0, self._target)
            p.end()
            return
        if abs(ang) < 1e-4:
            # 静止：直接画（字最清楚，hover / 扫光只在这里出现）
            # 背面同 Tk：hv 照常生效（迁移中按钮 disabled，红面也要能提亮）
            hv = self._hv if (side == "back" or self.isEnabled()) else 0.0
            self._draw_face(p, w, h, side, pal, hv, 1.0, now=now,
                            show_bar=not animating)
            p.end()
            return
        # 翻转中：整面先画进图，再按透视四边形贴上去（真透视，不是压扁）
        dpr = max(1.0, self.devicePixelRatioF())
        img = QtGui.QImage(int(math.ceil(w * dpr)), int(math.ceil(h * dpr)),
                           QtGui.QImage.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(dpr)
        img.fill(QtCore.Qt.transparent)
        ip = QtGui.QPainter(img)
        ip.setRenderHint(QtGui.QPainter.Antialiasing, True)
        ip.setRenderHint(QtGui.QPainter.TextAntialiasing, True)
        c = abs(math.cos(ang))
        text_alpha = _clamp((c - _TEXT_LO) / (_TEXT_HI - _TEXT_LO))
        self._draw_face(ip, w, h, side, pal, 0.0, text_alpha,
                        shade=abs(math.sin(ang)) * _SHADE_MAX, now=now,
                        show_bar=False)
        ip.end()
        src = QtGui.QPolygonF([QtCore.QPointF(0, 0), QtCore.QPointF(w, 0),
                               QtCore.QPointF(w, h), QtCore.QPointF(0, h)])
        dst = QtGui.QPolygonF(project(w, h, ang, PRESETS[self._feel]["sink"]))
        tr = QtGui.QTransform()
        if QtGui.QTransform.quadToQuad(src, dst, tr):
            p.setTransform(tr)
            p.drawImage(QtCore.QRectF(0, 0, w, h), img)
        else:
            self._draw_knife(p, w, h, math.pi / 2.0, side)
        p.end()
