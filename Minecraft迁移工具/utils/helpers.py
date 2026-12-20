# utils/helpers.py
import tkinter as tk
import tkinter.font as tkfont
import math
import sys
import threading
import time
import weakref

from utils import i18n          # 界面语言（默认中文时 tr() 原样返回，行为不变）
from utils import anim          # 帧节奏（跟随显示器刷新率）—— 只用来问"多久排下一帧"
from utils.anim import FrameLoop as _FrameLoop   # create_gradient_button 里 `anim` 是局部字典，要用别名

# 活着的平滑滚动器（弱引用，不阻止回收）。用来统一管理/诊断，
# 也可以将来做"一键关掉平滑滚动"的开关。
_LIVE_SCROLLERS = weakref.WeakSet()


def live_scrollers():
    return [s for s in _LIVE_SCROLLERS]


# ---- 滚动期间把 Windows 定时器精度提到 1ms：统一走 anim.hold() / anim.release() ----
# 为什么需要（实测，真 mainloop + 本机 240Hz 屏）：Tk 空闲等下一帧时会被 Windows 默认的
# 15.6ms 定时器粒度卡住 —— 不 raise 时 after(16) 只有 50fps/p90 30ms、after(4) 只有 64fps
# /p50 15.9ms（**连线上原有的 16ms 动画都只有 50fps**），连续喂滚动的场景 71% 的帧落在
# 15.3ms（81fps）；raise 之后 after(4) = 232fps / p50 4.05ms。anim.py 里原先那句
# "timeBeginPeriod 前后完全相同"是在忙泵里量的（泵一直烧消息队列、定时器根本不用等），
# 那条结论已由 anim.py 自己改正。
# 计数和 winmm 调用现在都在 anim 里，这里只做"一次动画只 hold 一次"的薄封装（见 _hold_hr）。


def text_delta(旧, 新):
    """两串清单条目之间的"新增 / 删除"（多重集口径，重复条目也算得对）。

    用途：放大查看把清单改动写回主界面时**只写变化** —— 主界面在放大查看开着的时候
    被编辑过，整份覆盖会把那些编辑盖回去（用户报过）。只发增删、由主界面应用到
    当前文本上，用户另外敲的行就不受影响。

    返回 (新增, 删除)，两个列表都保持各自原来的顺序。
    """
    try:
        from collections import Counter
    except Exception:                                   # pragma: no cover
        return list(新), list(旧)
    旧计, 新计 = Counter(旧), Counter(新)
    新增 = []
    剩余 = dict(旧计)
    for x in 新:
        if 剩余.get(x, 0) > 0:
            剩余[x] -= 1
        else:
            新增.append(x)
    删除 = []
    剩余 = dict(新计)
    for x in 旧:
        if 剩余.get(x, 0) > 0:
            剩余[x] -= 1
        else:
            删除.append(x)
    return 新增, 删除


# ---- 批量扫描（存在性/元数据）期间，把 GIL 让出来一点 ----
_scan_gil = {"depth": 0, "old": 0.005}
_scan_gil_lock = threading.Lock()


def begin_bulk_scan():
    """开始大批量扫描：把 GIL 切换间隔调细，别让界面线程干等着。

    扫描线程做的是纯 Python 解析（zipfile + json + 正则），会一路抓着 GIL；CPython
    默认 5ms 才强制切一次，几个线程排下来，界面线程最长要等几十毫秒才轮得到 ——
    用户感受到的就是"检测存在性还没跑完的时候，窗口特别卡"。切成 1ms 之后界面线程
    最坏等待从 ~30ms 降到 ~6ms（实测 1200 条扫描时泵帧 p95 由 976ms 降到 140ms）。

    用计数配对 begin/end：列表区、config 区、放大查看可能同时各扫各的。
    """
    with _scan_gil_lock:
        if _scan_gil["depth"] == 0:
            try:
                _scan_gil["old"] = sys.getswitchinterval()
                sys.setswitchinterval(0.001)
            except Exception:
                pass
        _scan_gil["depth"] += 1


def end_bulk_scan():
    """扫描结束，恢复原来的 GIL 切换间隔（1ms 会让纯计算线程多几个百分点的切换开销）。"""
    with _scan_gil_lock:
        _scan_gil["depth"] = max(0, _scan_gil["depth"] - 1)
        if _scan_gil["depth"] == 0:
            try:
                sys.setswitchinterval(_scan_gil["old"] or 0.005)
            except Exception:
                pass


def warm_up_emoji_font():
    """提前把「第一次画 emoji」的两笔开销做掉，别让它卡在构建界面中途。

    1) 字体回退枚举：Tk 第一次遇到「微软雅黑里没有的字符」会去枚举系统字体找替代，
       实测单个字符约 267 ms。
    2) 带 emoji 的文字排版：量字体并不能预热这一条路——实测第一个带 ⚠️ 的 Label
       单独还要 30~50 ms，第二个才降到 3 ms。

    这两笔都放在启动闪屏刚画出来的时候做掉（那会儿用户刚看到卡片，卡一下看不出来）；
    留到构建中途就会看到立方体突然停住再接着转。
    """
    try:
        font = tkfont.Font(family="微软雅黑", size=9, weight="bold")
        # 界面里用到的 emoji 都列上：这里没覆盖到的字形，第一次画到时还要再查一次回退
        for ch in ("🌓", "📂", "⚠️", "←", "⚙", "☀️", "🌙"):
            font.measure(ch)
    except Exception:
        pass
    try:
        # 顺手把一个带 emoji 的 Label 建了再扔，把上面第 2 笔开销也带走
        lbl = tk.Label(text="⚠️ 预热", font=("微软雅黑", 10, "bold"))
        lbl.destroy()
    except Exception:
        pass


def lighten_color(hex_color, amount=40):
    """把颜色整体调亮，用于鼠标悬停的高亮反馈。"""
    r = min(255, int(hex_color[1:3], 16) + amount)
    g = min(255, int(hex_color[3:5], 16) + amount)
    b = min(255, int(hex_color[5:7], 16) + amount)
    return "#%02x%02x%02x" % (r, g, b)


def _shade(hex_color, amount):
    """#rrggbb 整体加减一个值（负数=变暗），越界自动夹到 0~255。"""
    try:
        parts = [max(0, min(255, int(hex_color[i:i + 2], 16) + amount))
                 for i in (1, 3, 5)]
        return "#%02x%02x%02x" % tuple(parts)
    except Exception:
        return hex_color


def _mix_color(c0, c1, t):
    """两个 #rrggbb 按 t 混合（t=0 全取 c0，t=1 全取 c1）。做过渡帧用。"""
    try:
        a = [int(c0[i:i + 2], 16) for i in (1, 3, 5)]
        b = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
        return "#%02x%02x%02x" % tuple(
            max(0, min(255, int(a[k] + (b[k] - a[k]) * t))) for k in range(3))
    except Exception:
        return c0 if t < 0.5 else c1


def _tone(bg, t):
    """往 bg 的"反色方向"混 t：深底往白、浅底往黑。禁用控件的面/字色用它。

    只看 #rrggbb；系统色名（SystemButtonFace 之类）认不出来就按浅底处理。
    """
    try:
        r, g, b = (int(str(bg)[i:i + 2], 16) for i in (1, 3, 5))
        lum = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
        tgt = 255 if lum < 0.5 else 0
        return "#%02x%02x%02x" % tuple(int(round(c + (tgt - c) * t)) for c in (r, g, b))
    except Exception:
        return "#c8c8c8" if t < 0.4 else "#707070"


def hover_pair(colors):
    """悬停时的配色 = 基色两个色标都调亮同样一档。

    以前每个调用点各自传 hover_colors，于是有的按钮悬停变亮、有的把渐变整个反过来、
    还有的变暗——手感乱七八糟。现在统一由这里算：全程序一个规则 = 变亮。
    """
    return (lighten_color(colors[0]), lighten_color(colors[1]))


class _PxAcc:
    """把"不足 1 像素"的位移攒到下一帧再滚。

    mover 只能整像素滚（yview_scroll 的 n 是整数），所以这里必须攒零头。

    ⚠ 以前不攒、而是"每帧至少凑 1 像素"（n==0 时强行取 ±1）：那条兜底是**按帧**算的
    地板，帧率 62 时等于 62px/s，只在极慢的尾巴上生效；帧率提到 229 之后同一个地板变成
    250px/s —— 实测一格滚轮的前 75% 距离耗时 47ms（和 60fps 一致），最后 25% 却只要
    24ms（60fps 时是 49ms），观感就是"滑到最后一段突然窜到终点"。攒零头没这个问题，
    而且顺带消掉了 round() 丢弃小数造成的每帧 0/1 像素顿挫。
    """

    __slots__ = ("v",)

    def __init__(self):
        self.v = 0.0

    def take(self, px):
        """吃掉这次请求，返回本帧该真正滚的整像素数（可能是 0）。"""
        self.v += px
        n = int(self.v)          # 向零截断：零头留在 v 里，下一帧接着攒
        if n:
            self.v -= n
        return n


class SmoothScroller:
    """给可滚动控件加平滑滚动（滚轮逐帧动画）。

    实测前提（Tk 8.6 / Windows）：Text 的 `yview_scroll(n, "pixels")` 可用，视图
    **不是**按行对齐的（能停在半行上），每帧只重绘可见区，成本与文档长度无关——
    3000 行和 20000 行都是 1.5ms 上下，所以逐帧动画很宽裕（原来写死 12ms 一帧 = 60fps；
    改成按刷新率排帧后实测 234fps、单帧 0.10ms，滚动速度不变，见 _step 的 dt 换算）。

    两类滚动目标：
    - `for_text`：像素级，真·平滑（Text 类控件）。
    - `for_rows`：只能整行整列走（ttk.Treeview、VirtualTable 这类按行步进的），
      引擎照样每帧插值，只是把"不足一行的零头"攒到下一帧，看起来仍是动画。

    只接管鼠标滚轮：拖滚动条、键盘翻页保持原样；连续滚轮只往目标累加，不互相打断。
    """

    # 手感速度：1.0 = 原来按 12ms 标定的速度。调大 -> 每帧只走更小的一步，滑得更久更慢
    # （时间常数按比例放大，形状不变）。
    # 为什么要这个旋钮：帧率从 62 提到 229 之后，同样一格滚轮的**总耗时**从 97ms 掉到 76ms
    # （实测，39px 一格），用户反馈"有点快了"。速度不该由帧率隐式决定，所以显式标定。
    # 实测（一格 39px，4ms 排帧）：1.0 -> 76ms / 1.3 -> 约 99ms / 1.5 -> 约 114ms。
    GLIDE_SCALE = 1.0

    # 设置里的档位（1 最慢 … 5 最快）。1.0 是原版标定：一格 39px 约 73ms，
    # 与"帧率还没提上去"的版本同速。实测（4ms 排帧、一格 39px）：
    #   档 1 (1.60) -> 112ms   档 2 (1.30) -> 95ms    档 3 (1.00) -> 73ms
    #   档 4 (0.85) -> 65ms    档 5 (0.75) -> 59ms
    _SPEED_SCALES = (1.60, 1.30, 1.00, 0.85, 0.75)

    @classmethod
    def set_speed(cls, level):
        """按设置里的档位（1 最慢 … 5 最快）改手感速度，返回真正生效的档位。"""
        try:
            n = int(level)
        except Exception:
            n = 3
        n = max(1, min(5, n))
        cls.GLIDE_SCALE = cls._SPEED_SCALES[n - 1]
        return n

    @classmethod
    def apply_config_speed(cls):
        """从配置里读回档位并生效（启动时调一次）。读不到就按默认第 3 档。"""
        try:
            from utils.config import load_raw_config
            level = (load_raw_config() or {}).get("scroll_speed", 3)
        except Exception:
            level = 3
        return cls.set_speed(level)

    # 手感默认值：ease（收尾阻尼）与 accel（起步加速）。
    # 旧值 0.30 / 0.45：一格滚轮 79ms、峰值 950px/s，起步一下冲出去、最后 25% 距离只用 25ms
    # 就停住 —— 用户反馈「滑动距离/停止不自然」（纯数值仿真 _dctest/sim_scroll.py 复刻 _step）。
    # 现值 0.22 / 0.30：一格 ~112ms、峰值 ~700px/s、最后 25% 约 33ms，起步和收尾都更软。
    # 这两个值只是**默认**；message_center 显式传 ease=0.28、设置页传 0.22，不受影响。
    DEFAULT_EASE = 0.22
    DEFAULT_ACCEL = 0.30

    def __init__(self, widget, mover, px_per_notch=48, frame_ms=12, ease=None,
                 bind_widgets=None, on_user_scroll=None, on_settle=None,
                 accel=None, max_step_ratio=0.6):
        if ease is None:
            ease = self.DEFAULT_EASE
        if accel is None:
            accel = self.DEFAULT_ACCEL
        self.widget = widget
        # frame_ms 不再决定"多久排一帧"（那交给 anim.delay：240Hz 屏上是 4ms），
        # 它只是**手感标定的基准帧**：ease / accel / 单帧限幅 / 最小步长都按这个基准
        # 定义，真跑起来按 dt/frame_ms 换算（见 _step）——于是 12ms 排帧和 4ms 排帧
        # 得到同一条运动曲线，只是 4ms 切得更细。实测 240Hz 下有效帧率 60fps -> 228fps。
        self.frame_ms = frame_ms
        self.ease = ease
        # 起步别"窜"：单帧最大位移限制在一格滚动的 45% 左右，速度再用 accel
        # 渐近几帧涨上来（原来是剩余量直接 ×ease，第一帧就吃掉 30%，
        # 观感是"猛一下窜出去、然后慢慢收"）。
        self.accel = accel
        self.max_step_ratio = max_step_ratio
        self._vel = 0.0
        self._last_t = 0.0        # 上一帧开始时的 perf_counter（0.0 = 还没起过步）
        self._timer_hr = False    # 这段动画是否占着 1ms 定时器精度（见 _hold_hr）
        self._warned = False      # 异常兜底只报一次（见 _abort）
        self.px_per_notch = px_per_notch
        self._mover = mover
        self._left = 0.0          # 还没滚完的像素（正=向下）
        self._job = None
        self._on_user_scroll = on_user_scroll
        self._on_settle = on_settle
        # 用户主动发起的滚动（滚轮 / 程序性 scroll_px）：不受"窗口在后台就降到 30fps"
        # 的限制 —— 他按滚轮就说明他看得见这个窗口。程序自己触发的滚动仍然降帧。
        self._user_driven = False
        # 必须覆盖而不是 add="+"：类绑定（Tk 自带的一格跳 3 行）排在控件绑定之后，
        # 用 add 的话会先跳一次再动画，等于滚两倍。表头等也要绑，鼠标停在那儿也能滚。
        for w in (bind_widgets or [widget]):
            try:
                w.bind("<MouseWheel>", self._on_wheel)
            except Exception:
                pass
        # 控件被销毁时（关对话框、切页、重建列表都是这条路）Tk 会**悄悄取消**挂在它
        # 身上的 after，_step 再也不会跑 —— 于是 _release_hr 永远等不到，1ms 定时器
        # 精度就永久泄漏（实测：动画中途 destroy 后引用计数停在 1）。必须在这里收尾。
        try:
            widget.bind("<Destroy>", self._on_destroy, add="+")
        except Exception:
            pass
        try:
            _LIVE_SCROLLERS.add(self)
        except Exception:
            pass

    # ---------------------------------------------------------------- 构造入口
    @classmethod
    def for_text(cls, widget, bind_widgets=None, **kw):
        """Text 类：像素级平滑。一格滚轮沿用 Tk 默认的 3 行，手感速度不变。"""
        acc = _PxAcc()

        def mover(px):
            n = acc.take(px)
            if n == 0:
                return 0, False       # 还没攒够一像素：这一帧不动，也不算"滚不动"
            before = widget.yview()[0]
            try:
                widget.yview_scroll(n, "pixels")
            except Exception:
                return 0, True
            return (n, False) if abs(widget.yview()[0] - before) > 1e-9 else (0, True)

        return cls(widget, mover, px_per_notch=kw.pop("px_per_notch", None)
                   or _text_notch_px(widget), bind_widgets=bind_widgets, **kw)

    @classmethod
    def for_canvas(cls, widget, px_per_notch=48, on_render=None, bind_widgets=None, **kw):
        """Canvas 自绘的列表（ui.virtual_table.VirtualTable）：也是**像素级**平滑。

        Canvas 的 `yview_scroll` 单位是 "units"，而 unit 由 `yscrollincrement` 决定：
        设成行高就退化成"整行跳"（和 ttk.Treeview 一样一顿一顿），设成 1 就是 1 像素
        —— 于是能停在半行上，做出编辑器那种顺滑滚动。`on_render` 在每帧滚完调用，
        让表格重画新露出来的行。
        """
        acc = _PxAcc()

        def mover(px):
            n = acc.take(px)
            if n == 0:
                return 0, False       # 同上：零头攒到下一帧
            # 不要在每个像素帧调用 bbox("all")。VirtualTable 会复用槽位，
            # 但 Canvas 仍需遍历当前所有图元才能算 bbox；列表越复杂，这个检查
            # 越容易和滚动重绘争用主线程。到顶/到底由下面的 moved 判断。
            # 但内容装得下时 yview_scroll 照样会把画布挪走（实测 canvasy -3 → -8），
            # 再被各处回顶逻辑摁回来 = 抽搐（设置页短页上用户实测过）。
            # yview() 不遍历图元，内容装得下时恒为 (0.0, 1.0)，用它挡掉。
            try:
                上, 下 = widget.yview()
                if 上 <= 0.0 and 下 >= 1.0:
                    return 0, True
            except Exception:
                pass
            before = widget.canvasy(0)
            try:
                widget.yview_scroll(n, "units")
            except Exception:
                return 0, True
            moved = abs(widget.canvasy(0) - before) > 1e-9
            if moved and on_render is not None:
                try:
                    on_render()
                except Exception:
                    pass
            return (n, False) if moved else (0, True)

        return cls(widget, mover, px_per_notch=px_per_notch,
                   bind_widgets=bind_widgets, **kw)

    @classmethod
    def for_rows(cls, widget, row_px, on_render=None, bind_widgets=None,
                 ms_per_row=None, **kw):
        """按行滚动的控件（Treeview / 自绘表格）：攒够一行走一行，其余交给动画。

        一帧最多走一行（实测 Treeview 一次行滚动只要 0.03ms，便宜得很），动画才
        "看得见"；只有剩余很多（猛滚十几格）时才允许一帧多走几行，否则一次滚 20 格
        要 60 帧、拖沓得没法用。

        `ms_per_row`：**行与行之间的最小间隔（毫秒）**。Treeview 只能整行滚，帧率高的
        时候会"一帧一行"连着窜（3 行 40ms 就过去了，看着又快又硬）；给了这个值就每行
        之间留一口气，同样是整行走，观感柔和得多。None = 不限（旧行为）。
        """
        acc = {"v": 0.0}
        last = {"t": 0.0}

        def mover(px):
            acc["v"] += px
            if row_px <= 0:
                return 0, True
            if ms_per_row:
                now = time.perf_counter()
                if (now - last["t"]) * 1000.0 < ms_per_row:
                    return 0, False      # 还没到下一行的点儿：先攒着（不算"滚不动"）
            rows = int(acc["v"] // row_px)
            remain = abs(acc["v"]) / row_px
            cap = 1 if remain <= 8 else max(1, int(remain / 4))
            rows = max(-cap, min(cap, rows))
            if rows == 0:
                return 0, False           # 零头先攒着，不算"滚不动"
            acc["v"] -= rows * row_px
            before = widget.yview()[0]
            try:
                widget.yview_scroll(rows, "units")
            except Exception:
                return 0, True
            if on_render is not None:
                try:
                    on_render()
                except Exception:
                    pass
            if abs(widget.yview()[0] - before) <= 1e-9:
                acc["v"] = 0.0
                return 0, True            # 到顶/底了
            last["t"] = time.perf_counter()
            return rows * row_px, False

        return cls(widget, mover, px_per_notch=kw.pop("px_per_notch", None) or row_px * 3,
                   bind_widgets=bind_widgets, **kw)

    # ------------------------------------------------------------------- 状态
    def scrolling(self):
        return self._job is not None or abs(self._left) >= 1.0

    def wheel(self, event):
        """喂一个滚轮事件进来（设置窗把滚轮统一路由到"当前那一页"时用它）。

        和平常在控件上绑 `<MouseWheel>` 的效果完全一样：同一个 `_on_wheel`。
        """
        return self._on_wheel(event)

    def scroll_px(self, px):
        """按像素滚动（键盘/程序触发），走的是和滚轮同一套动画，手感一致。"""
        try:
            px = float(px)
        except Exception:
            return
        self._user_driven = True
        self._queue_pixels(px)

    def _queue_pixels(self, px):
        if not math.isfinite(px) or px == 0:
            return
        if px * self._left < 0:
            # Reversing the wheel must respond immediately, rather than spend
            # the first frame moving away and triggering the runaway guard.
            self._vel = 0.0
        self._left += px
        if self._job is None:
            self._kick()

    def stop(self):
        if self._job is not None:
            try:
                self.widget.after_cancel(self._job)
            except Exception:
                pass
            self._job = None
        self._left = 0.0
        self._vel = 0.0
        self._user_driven = False
        self._release_hr()

    # ------------------------------------------------------------------- 动画
    def _on_wheel(self, event):
        delta = getattr(event, "delta", 0) or 0
        # 触控板在 Windows 上会发小于 120 的细粒度 delta，按比例算，别一刀切
        pixels = (-delta / 120.0) * self.px_per_notch
        if not pixels:
            return "break"
        self._user_driven = True
        self._queue_pixels(pixels)
        if self._on_user_scroll is not None:
            try:
                self._on_user_scroll(self._left < 0)   # True = 用户往上滚
            except Exception:
                pass
        return "break"

    def _settle(self):
        if self._on_settle is not None:
            try:
                self._on_settle()
            except Exception:
                pass

    def _hold_hr(self):
        """动画开始：占住 1ms 定时器精度（anim.hold）。

        只在这里置位：一次动画从头到尾只 hold 一次，绝不能变成每帧 hold/release ——
        那样计数会来回抖到 0，timeEndPeriod/timeBeginPeriod 每 4ms 调一次，反而更贵。
        """
        if not self._timer_hr:
            self._timer_hr = True
            anim.hold()

    def _release_hr(self):
        """动画结束/停下/控件没了：还回去（anim.release）。必须和 _hold_hr 成对。"""
        if self._timer_hr:
            self._timer_hr = False
            anim.release()

    def _abort(self, where):
        """异常兜底：这段动画就地停掉并还租 —— 不要一边报错一边继续续帧。

        为什么必须收：_step / _kick 都是 Tk 的 after 回调，异常只会被 Tk 打一行
        traceback 然后吞掉 —— 三条正常出口（left<1 / blocked / 失控）一条都走不到，
        于是 _hold_hr 占着的 1ms 定时器精度就**永久**占着（实测：mover 直接 raise 时
        anim.holding() 一直是 True，进程不退就一直占，全局定时器分辨率被按在 1ms）。

        只报一次（_warned）：mover 每帧都炸的话，不设这个标记就会每 4ms 刷一屏
        traceback —— 那是"一边报错一边跑"，比安静地停下更糟；停下之后不再续帧，
        自然也就不会再有第二帧。
        不收 _settle：异常时位置停在哪并不确定，别让回调以为"滚完了"。
        """
        self._left = 0.0
        self._vel = 0.0
        self._job = None
        self._release_hr()
        if not self._warned:
            self._warned = True
            try:
                import traceback
                sys.stderr.write(i18n.trp(
                    "SmoothScroller: {0} 抛异常，这段平滑滚动已停掉并还回定时器精度\n", where))
                traceback.print_exc()
            except Exception:
                pass

    def _on_destroy(self, event=None):
        """控件销毁 = 这段动画没了：收掉状态和定时器精度（Tk 已经把 after 取消了）。"""
        try:
            if event is not None and getattr(event, "widget", None) is not self.widget:
                return
        except Exception:
            pass
        self._job = None
        self._left = 0.0
        self._vel = 0.0
        self._release_hr()

    def _帧间隔(self):
        """下一帧隔多久（毫秒）。

        用户主动滚动（滚轮 / scroll_px）时**不降帧**：`anim.delay` 在窗口失焦或在后台
        时会给 30fps（实测同一格滚轮：前台 17 帧、后台 5 帧，肉眼就是"一失去焦点就卡顿"），
        而用户按了滚轮就说明他看得见这个窗口（Windows 默认会把滚轮送给鼠标下的非前台窗口）。
        程序自己触发的滚动（日志跟随等）仍然走 anim.delay 的降帧，看不见时不烧帧。
        """
        try:
            if self._user_driven:
                return anim.frame_ms(self.widget)
            return anim.delay(self.widget)
        except Exception:
            try:
                return anim.delay(self.widget)
            except Exception:
                return float(self.frame_ms)

    def _kick(self):
        """排下一帧（滚轮刚到时也从这里起步）：间隔交给 anim.delay。

        以前是写死的 after(1) 起步 / after(frame_ms) 续帧 —— 12ms 一帧就是 60fps 封顶。
        现在跟随显示器刷新率（240Hz 屏给 4ms），窗口最小化/失焦时 anim.delay 自动降到
        30fps，看不见的时候不烧帧。
        """
        if self._job is not None:
            return
        self._hold_hr()
        self._last_t = time.perf_counter()
        间隔 = self._帧间隔()
        try:
            self._job = self.widget.after(间隔, self._step)
        except Exception:
            # 起始排帧就排不上（控件正在销毁 / after 被禁用）：同样要还租，不能只清 _job
            self._abort("after(起始排帧)")

    def _step(self):
        self._job = None
        try:
            if not self.widget.winfo_exists():
                self._release_hr()
                return
        except Exception:
            self._release_hr()
            return
        if abs(self._left) < 1.0:
            self._left = 0.0
            self._vel = 0.0
            self._user_driven = False
            self._release_hr()
            self._settle()
            return
        # ---- 真实 dt ----
        # 排帧间隔现在跟着刷新率走（本机 240Hz -> 4ms），"每帧"就不能再当常量用了：
        # 下面所有系数都按基准帧 frame_ms（12ms 手感）标定，再换算到这一帧的 dt。
        # 不换算的话 4ms 一帧的动作正好快 3 倍（实测差得就是这么多，肉眼像在甩）。
        now = time.perf_counter()
        dt = (now - self._last_t) * 1000.0 if self._last_t else float(self.frame_ms)
        self._last_t = now
        # 掉帧保护：拖窗口 / GC 时 dt 会跳到几百毫秒，照它算单帧位移就是"瞬移"。
        # 封顶 4 个基准帧（48ms）：真掉帧的那一段宁可走得比真实时间慢。
        if dt < 0.05:
            dt = float(self.frame_ms)          # 计时器精度抖动，当成一个基准帧
        elif dt > self.frame_ms * 4:
            dt = float(self.frame_ms) * 4
        ratio = dt / (float(self.frame_ms or 12) * self.GLIDE_SCALE)
        # 换算规则：系数 a' = 1 - (1 - a) ** ratio，位移 v' = v * ratio。
        # ease 走幂律这一条，4ms 一帧连做 3 次正好等于 12ms 一帧做 1 次，于是**滚动
        # 速度与收敛时间跟原来 12ms 排帧一模一样**，只是切得更细；位移量（单帧限幅、
        # 最小步长）按 ratio 线性缩放。两条都不可省：只按 ratio 线性缩放 ease 会让
        # 4ms 排帧的收敛慢 20%（实测），只缩放位移又会快 3 倍。
        ease = 1.0 - (1.0 - self.ease) ** ratio
        accel = 1.0 - (1.0 - self.accel) ** ratio
        # 速度模型：目标速度 = 剩余量 × ease（越接近目标越慢），先限幅再让实际速度
        # 向它渐近 —— 于是起步是"缓→快→缓"，而不是第一帧就窜掉三成。
        v_target = self._left * ease
        # 多格滚轮合并到一帧时，提高追赶上限，避免松手后还在慢慢消化积压。
        # 最多提到两倍；单格及其收尾仍沿用原来的限幅与速度档位。
        notches_left = abs(self._left) / max(1.0, abs(self.px_per_notch))
        burst = min(2.0, math.sqrt(max(1.0, notches_left)))
        cap = (abs(self.px_per_notch) * self.max_step_ratio or 1.0) * ratio * burst
        if v_target > cap:
            v_target = cap
        elif v_target < -cap:
            v_target = -cap
        self._vel += (v_target - self._vel) * accel
        move = self._vel
        # 每帧至少走 1 像素，否则会卡在最后一点点。这个 1 也要跟着 dt 缩放，
        # 否则 240fps 下尾巴一帧就走掉 1 像素 = 4 倍速地窜到终点。
        min_step = 1.0 * ratio
        if move * self._left <= 0 or abs(move) < min_step:
            move = math.copysign(min_step, self._left)
        move = math.copysign(min(abs(move), abs(self._left)), self._left)
        before_left = self._left
        try:
            consumed, blocked = self._mover(move)
        except Exception:
            # mover 抛异常（自绘列表的 mover 里会直接调 _set_top -> _render，那里没有 try）：
            # 就地停掉并还租，绝不冒泡给 Tk。
            self._abort("mover")
            return
        if blocked:
            self._left = 0.0
            self._vel = 0.0
            self._release_hr()
            self._settle()
            return
        self._left -= consumed
        # 兜底：mover 的消费量必须让剩余量变小。若某个 mover 返回了绝对值而不是
        # 带符号的位移，向上滚时剩余量会被越减越大 —— 表现就是"向上滚异常快"。
        # 真出现这种情况就当滚到底直接停，宁可不动也别失控。
        if abs(self._left) > abs(before_left):
            self._left = 0.0
            self._vel = 0.0
            self._release_hr()
            self._settle()
            return
        try:
            # ⚠ 续帧要**扣掉本帧已经花掉的时间**：after(ms) 从"现在"起算，直接排 delay
            # 会让周期变成"一帧的活 + delay"。设置页那种容器（画布 + 一整页控件）实测
            # 一帧要 3ms（p95 5ms），周期于是在 4~9ms 之间抖 —— 看着就是卡顿。
            # 扣时之后目标帧率才真能兑现（档案卡列表当初就是这么从 131fps 提到 214fps 的）。
            用了 = (time.perf_counter() - now) * 1000.0
            间隔 = self._帧间隔()
            self._job = self.widget.after(max(1, int(间隔 - 用了)), self._step)
        except Exception:
            self._abort("after(续帧)")


# 注：这里原来还有一份简版 `_hwnd_of`，被文件后面那份（支持 Tk/Qt/纯 HWND、
# 取最外层）静默覆盖，等于死代码，已删。两版失败返回值不同（None / 0），
# 留着容易删错。tools/test_source_hygiene.py 会挡住同类重复定义。


def mark_overlay(win):
    """把窗口标记成"浮层"（吐司 / 光带 / 悬停提示 / 自绘弹窗）。

    浮标的可见性判定（`ui/net_float._has_other_window`）要区分"用户的另一个窗口"
    和"我们自己画的浮层"：以前一律按 overrideredirect 判，于是消息中心抽屉
    （它也是无边框窗、还贴在主界面右下角）被误当成浮层，浮标就压到抽屉上面抢点击。
    改成显式标记：只有标过的才算浮层，其余（抽屉、设置、各种对话框）都算真窗口。

    新加无边框浮层时**记得调它**，否则浮标会以为用户开着另一个窗口、不再抬升。
    """
    try:
        win._mctool_overlay = True
    except Exception:
        pass


def is_dark_theme(theme):
    """判断给进来的主题是不是深色（theme 是 utils.theme 里那两个字典之一）。"""
    try:
        from utils.theme import DARK_THEME
        if theme is DARK_THEME:
            return True
        return isinstance(theme, dict) and theme.get("bg") == DARK_THEME.get("bg")
    except Exception:
        return False


def _stylable(win):
    """判断这个窗口该不该上原生标题栏样式。

    两类窗口必须跳过：
    - **overrideredirect 的无边框窗口**（启动闪屏就是）：它压根没有标题栏，
      给它写 caption/边框颜色反而会把它的分层渲染搞坏——实测闪屏卡片会变成
      "能透出桌面代码"的怪透明窗（用户看到的就是这个）。
    - **带 alpha 的 layered 窗口**：同理，DWM 标题栏属性和 layered 混用会出问题。
    """
    try:
        if win.overrideredirect():
            return False
    except Exception:
        pass
    try:
        if float(win.attributes("-alpha")) < 0.999:
            return False
    except Exception:
        pass
    return True


def style_window(win, dark=False, round_corners=True):
    """给窗口上原生外观：标题栏颜色跟随主题 + Win11 原生圆角。

    Tk 完全管不到标题栏：深色主题下窗口内容全黑、标题栏还是白的，割裂得厉害。
    这里用 pywinstyles（CC0 公共领域、纯 ctypes、无依赖 → 打包零风险）。

    关键坑一：**只把 immersive dark mode（属性 19/20）设回 0 是不会恢复浅色标题栏的**
    ——DWM 对第一次的 dark 有"粘性"，实测属性回 0 后标题栏依旧是黑的（强制
    FRAMECHANGED / RedrawWindow 都没用）。所以这里额外显式写标题栏配色
    （DWMWA_CAPTION_COLOR=35、DWMWA_TEXT_COLOR=36，Win11 22000+ 起支持）。
    关键坑二：无边框 / 半透明窗口不能刷（见 _stylable），否则会坏掉它自己的渲染。
    没装库 / 系统不支持 / 任何异常都静默跳过，界面退回原来的样子。
    """
    if not _stylable(win):
        return False
    try:
        import pywinstyles
    except Exception:
        return False
    try:
        pywinstyles.apply_style(win, "dark" if dark else "light")
    except Exception:
        pass
    # 标题栏底色 + 标题文字色：显式指定，避免 dark 粘住
    caption, title_fg = ("#202020", "#ffffff") if dark else ("#f0f0f0", "#000000")
    try:
        pywinstyles.change_header_color(win, caption)
    except Exception:
        pass
    try:
        pywinstyles.change_title_color(win, title_fg)
    except Exception:
        pass
    if round_corners:
        hwnd = _hwnd_of(win)
        if hwnd:
            try:
                import ctypes
                pywinstyles.ChangeDWMAttrib(hwnd, 33, ctypes.c_int(2))
            except Exception:
                pass
    return True


# --------------------------------------------------------------------------- #
# 双击：**直接用 Qt / Tk 自带的双击事件**，不再自己算间隔
# --------------------------------------------------------------------------- #
# 走过的弯路：手写"两次点击间隔 ≤ X 秒"这套（X 试过 0.18/0.5/0.7/0.85/1.2/1.5/2.5/3.0，
# 还做过按手速自学放宽），每种都在某个人身上失准，还引入过"程序跑着时改配置不生效"
# "保存设置又把配置写回旧值"这类坑。
#
# 现在：Qt 侧用 QAbstractItemView 的 doubleClicked、Tk 侧用 <Double-Button-1>，
# 判定完全交给框架（Windows 的"双击速度"设置就是标准）。唯一动过的参数是 Qt 的
# 双击间隔（见 qt_big_view.DOUBLE_CLICK_MS），因为 Windows 最长只能设到 0.9s。
# 单击只负责选中/取消，双击只负责开详情，两者互不干扰。


def measured_double_click_sec():
    """配置里那份"双击间隙测试"量出来的值（秒）—— 只作参考，程序判定不再读它。"""
    try:
        from utils.config import load_raw_config
        v = float(load_raw_config().get("double_click_sec", 0) or 0)
        return v if 0.10 <= v <= 5.0 else 0.0
    except Exception:
        return 0.0


def system_double_click_sec():
    """Windows 的"双击速度"（秒），默认 0.5s。Tk 的 <Double-Button-1> 就按它判。

    只能读，不能靠改它来放宽：实测 SystemParametersInfoW(SPI_SETDOUBLECLICKTIME) 把
    GetDoubleClickTime() 改成 1500ms 之后，真实鼠标事件下 0.5/0.9/1.2s 的两下仍然不算
    双击（系统那套双击判定不认这个改写）。所以 Tk 窗口的双击窗口就是 0.5s 左右；手慢的
    用户在 Tk 列表里走右键菜单「详情」，Qt 放大查看窗口另有自己的间隔（见 qt_big_view）。
    """
    try:
        import ctypes
        ms = int(ctypes.windll.user32.GetDoubleClickTime())
        return max(0.10, min(5.0, ms / 1000.0))
    except Exception:
        return 0.50


def _click_log_path():
    try:
        from utils.config import CONFIG_FILE
        return CONFIG_FILE.parent / ".minecraft_migrate_clicks.log"
    except Exception:
        return None


def trace_line(msg):
    """往日志里补一行（记录详情窗有没有真的弹出来之类）。"""
    p = _click_log_path()
    if p is None:
        return
    try:
        # 轨迹日志（~/.minecraft_migrate_clicks.log）同样是用户报障时会发过来的东西，
        # 而且异常栈经常把请求细节一起带出来 —— 先脱敏再落盘。
        from utils import secrets
        msg = secrets.redact(msg)
    except Exception:
        pass
    try:
        with open(p, "a", encoding="utf-8") as f:
            f.write("%s | %s\n" % (time.strftime("%H:%M:%S"), msg))
    except Exception:
        pass


def trace_exc(where="", exc=None):
    """把回调里吞掉的异常写进日志（PySide6 只把它打到 stderr，界面看着就是"没反应"）。

    三种调法都接得住（仓库里三种都有）：
      · trace_exc("位置", e)           —— 标准用法
      · trace_exc()                     —— 在 except 块里裸调：取当前正在处理的异常
        （以前签名是必填两参，这样调会在 except 里再抛 TypeError，把本该吞掉的异常
        变成崩溃）
      · trace_exc("位置", "说明文字")   —— 第二参不是异常：当说明拼进位置，异常仍取当前的
        （以前会因为字符串没有 __traceback__ 被静默吞掉，什么都没记）
    """
    try:
        import sys as _sys
        import traceback
        if not isinstance(exc, BaseException):
            if exc is not None:
                where = ("%s/%s" % (where, exc)) if where else str(exc)
            exc = _sys.exc_info()[1]
        if exc is None:
            trace_line(i18n.trp("!! {0} 抛异常: {1}", where or "?", "(无异常对象)"))
            return
        trace_line(i18n.trp("!! {0} 抛异常: {1}", where or "?", "".join(
            traceback.format_exception(type(exc), exc, exc.__traceback__))[-600:]))
    except Exception:
        pass


def style_window_hwnd(hwnd, dark=False, round_corners=True):
    """给任意 HWND 上原生外观：深色标题栏 + 标题栏配色 + Win11 原生圆角。

    和 style_window() 是同一套 DWM 属性，只是入口换成 HWND：PySide6 的窗口拿不到
    Tk 的 winfo_id()，只能用它自己的 winId()。

    **不用半透明、不做无边框**：窗口一旦是 layered（WS_EX_LAYERED），DWM 会跳过
    自己的弹出/关闭/最小化动画（实测就是"窗口啪一下就没了"）。所以 Qt 窗口也用
    原生框：拿回系统动画 + 原生阴影 + 边缘拖拽缩放。
    """
    try:
        import ctypes
        dwm = ctypes.windll.dwmapi
        h = ctypes.c_void_p(int(hwnd))

        def _set(attr, value):
            v = ctypes.c_int(value)
            dwm.DwmSetWindowAttribute(h, ctypes.c_uint(attr), ctypes.byref(v),
                                      ctypes.sizeof(v))

        _set(20, 1 if dark else 0)                     # DWMWA_USE_IMMERSIVE_DARK_MODE
        if dark:
            r = g = b = 0x20
            tr = tg = tb = 0xff
        else:
            r = g = b = 0xf0
            tr = tg = tb = 0x00
        # DWMWA_CAPTION_COLOR / DWMWA_TEXT_COLOR，值是 COLORREF(0x00BBGGRR)
        _set(35, r | (g << 8) | (b << 16))
        _set(36, tr | (tg << 8) | (tb << 16))
        if round_corners:
            _set(33, 2)                                # DWMWA_WINDOW_CORNER_PREFERENCE=圆角
        return True
    except Exception:
        return False


def _text_notch_px(widget):
    """一格滚轮的像素数 = 3 行（跟 Tk 默认的滚动距离一致）。"""
    try:
        import tkinter.font as tkfont
        f = tkfont.Font(font=widget.cget("font"))
        return max(9, 3 * int(f.metrics("linespace")))
    except Exception:
        return 48


def tree_row_px(widget=None, default=20):
    """取 Treeview 的行高（按行平滑滚动要用）。

    传了 widget 就按它自己的样式名查 —— 差异窗口用的是 `Diff.Treeview`（行高 24），
    和默认的 `Treeview` 不是一回事，查错了攒零头会漂。
    """
    try:
        import tkinter.ttk as ttk
        样式 = "Treeview"
        if widget is not None:
            try:
                样式 = widget.cget("style") or "Treeview"
            except Exception:
                样式 = "Treeview"
        v = ttk.Style().lookup(样式, "rowheight")
        if not v and 样式 != "Treeview":
            v = ttk.Style().lookup("Treeview", "rowheight")
        return max(8, int(v or default))
    except Exception:
        return default


try:
    from PIL import Image as _PILImage, ImageDraw as _PILDraw, ImageTk as _PILImageTk
    from PIL import ImageChops as _PILImageChops
    _PIL_OK = True
except Exception:      # 没有 Pillow 也能跑：退回原来的直角矩形画法
    _PIL_OK = False

_BTN_RADIUS = 8        # 渐变按钮圆角半径（像素）；按钮太矮时按高度收紧
                       # 8 是跟 Qt 版 AnimButton 对齐的值（那边 drawRoundedRect(r, 8, 8)）
_BTN_SS = 4            # 超采样倍数：4 倍画完再缩回来，圆角边缘才不会有锯齿
_BTN_CACHE_MAX = 512
_btn_cache = {}


# --------------------------------------------------------------------------- #
# 灵动动画的缓动 + 混亮用的白图（对齐 Qt 版 AnimButton 的 QEasingCurve）
# --------------------------------------------------------------------------- #
def _ease_out_cubic(x):
    return 1 - (1 - x) ** 3


def _ease_out_back(x):
    """末端带过冲 —— "灵动"就是从这个过冲来的（Qt 版用的 QEasingCurve.OutBack）。"""
    c1 = 1.70158
    c3 = c1 + 1
    return 1 + c3 * (x - 1) ** 3 + c1 * (x - 1) ** 2


_white_cache = {}      # (宽,高,圆角) -> 纯白图缓存（保留：以后要做别的混色可以直接用）

# 圆角输入框的底图缓存：(宽,高,圆角,填充,描边,父底色) -> PIL 图
_field_cache = {}
# 圆角形状的**掩膜**缓存：(宽,高,圆角,描边宽,超采样) -> (外框掩膜, 内填充掩膜)，都是 L 模式。
# 两张掩膜只跟几何有关、与配色无关，所以换主题时可以整批复用。
# 为什么要有这个：4 倍超采样 + LANCZOS 缩放是"按几何算一次"的活，原来却为**每种配色**
# 重做一遍 —— 实测一次主题切换里本函数被调 7 次、累计 402ms（占整个 apply_theme 的 73%）。
_field_masks = {}
_FIELD_SS = 4


def _rgb_of(color):
    """把颜色（#hex / 颜色名 / RGB(A) 元组）转成 (r, g, b)。"""
    if isinstance(color, (tuple, list)):
        return tuple(int(c) for c in list(color)[:3])
    return _PILImage.new("RGB", (1, 1), color).getpixel((0, 0))


def _rounded_field_masks(w, h, radius, bw, s):
    """圆角外框 + 内填充两张掩膜（最终尺寸）。只跟几何有关，可跨主题复用。"""
    key = (int(w), int(h), int(radius), int(bw), int(s))
    hit = _field_masks.get(key)
    if hit is not None:
        return hit
    try:
        A = _PILImage.new("L", (w * s, h * s), 0)
        _PILDraw.Draw(A).rounded_rectangle(
            [0, 0, w * s - 1, h * s - 1], radius=max(0, radius * s), fill=255)
        B = _PILImage.new("L", (w * s, h * s), 0)
        _PILDraw.Draw(B).rounded_rectangle(
            [bw * s, bw * s, (w - bw) * s - 1, (h - bw) * s - 1],
            radius=max(0, radius * s - bw * s), fill=255)
        if s != 1:
            A = A.resize((w, h), _PILImage.LANCZOS)
            B = B.resize((w, h), _PILImage.LANCZOS)
    except Exception:
        return None
    if len(_field_masks) > 64:
        _field_masks.clear()          # 拖窗口缩放会不断产生新宽度，给个上限兜住内存
    _field_masks[key] = (A, B)
    return (A, B)


def _rounded_field_image(w, h, radius, fill, border, corner_bg=None, border_w=1,
                         ss=None):
    """圆角输入框的底：描边 + 内部填充，四角透明（交给 Tk 跟父容器底色混）。

    Tk 的 Entry 没有 border-radius，圆角只能靠"背后垫一张图"来做。
    border_w 用来加粗描边（正在编辑的输入框用 2px，一眼能看出是哪个）。
    ss 是超采样倍数：4 倍最细腻但一张要 4~8ms；拖窗口缩放时先用 1 倍顶上，
    停手后再补一张精细的（见 RoundedEntry._on_configure）。
    """
    if w <= 2 or h <= 2:
        return None
    bw = max(1, min(int(border_w), max(1, min(w, h) // 2 - 1)))
    s = int(ss or _FIELD_SS)
    key = (int(w), int(h), int(radius), str(fill), str(border), str(corner_bg), bw, s)
    hit = _field_cache.get(key)
    if hit is not None:
        return hit
    掩膜 = _rounded_field_masks(w, h, radius, bw, s)
    if 掩膜 is None:
        return None
    try:
        A, B = 掩膜
        im = _PILImage.new("RGBA", (w, h), (0, 0, 0, 0))
        # 先按外框掩膜铺描边色，再按内框掩膜铺填充色 —— 等价于原来"画两个圆角矩形"，
        # 但几何（超采样+LANCZOS）只在掩膜缓存里做一次。
        im.paste(_PILImage.new("RGBA", (w, h), _rgb_of(border) + (255,)), (0, 0), A)
        im.paste(_PILImage.new("RGBA", (w, h), _rgb_of(fill) + (255,)), (0, 0), B)
    except Exception:
        return None
    if len(_field_cache) > 64:
        # 实际只需要"当前尺寸 × 聚焦与否 × 深浅主题 × 超采样"这十来个键；
        # 拖拽缩放时会不断产生新宽度，所以给个上限兜住内存（一张最大约 120KB）。
        _field_cache.clear()
    _field_cache[key] = im
    return im


class RoundedEntry(tk.Frame):
    """圆角单行输入框：Canvas 垫一张圆角底图，真正的 tk.Entry 放在上面。

    只改外观——输入、IME 中文输入、右键菜单、拖选、快捷键全都还是原生 Entry
    在处理，所以不会因为"自绘"而丢功能。
    用法跟 tk.Entry 基本一致：get/delete/insert/bind/icursor 等都会转发给内部
    Entry；pack/grid 作用于外壳（Frame）。
    """

    def __init__(self, master, theme, textvariable=None, chars=20, height=30,
                 radius=12, pad_x=9, font=("微软雅黑", 10), width=None,
                 fg_key="entry_fg", **kw):
        base_bg = "#f0f0f0"
        try:
            base_bg = master.cget("bg")
        except Exception:
            pass
        if str(base_bg).startswith("System"):
            base_bg = (theme or {}).get("bg", "#f0f0f0")
        super().__init__(master, bg=base_bg, height=height)
        self._is_rounded_entry = True
        self.theme = dict(theme or {})
        # 框里装的是"数据"（路径、存档名）时让它用数据色，别和说明文字一个颜色
        self._fg_key = fg_key
        self._radius = radius
        self._pad_x = pad_x
        self._h = height
        self._focus = False
        self._photo = None
        # ⚠ 液态描边的运行时状态**必须在这里先占位**：这个类有 `__getattr__`，
        # 会把未知属性转发给内部的 tk.Entry，于是第一帧读一个还没赋值的名字
        # 就会抛 "Entry object has no attribute ..."（真踩过：`self._liq_w`）。
        self._liq_job = None
        self._liq_img = None
        self._liq_photo = None
        self._liq_pts = None
        self._liq_sf = None
        self._liq_len = 0.0
        self._liq_t = 0.0
        self._liq_w = 0
        self._liq_h = 0
        try:
            self.pack_propagate(False)
            self.grid_propagate(False)
        except Exception:
            pass
        self._font = tkfont.Font(font=font)
        ch_w = self._font.measure("0") or 7
        self._px_w = int(width if width else ch_w * max(4, int(chars)) + pad_x * 2)

        self.canvas = tk.Canvas(self, highlightthickness=0, bd=0, bg=base_bg,
                                width=self._px_w, height=height)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.set_corner_bg = self._set_corner_bg
        self.entry = tk.Entry(self.canvas, textvariable=textvariable, bd=0,
                              highlightthickness=0, relief="flat",
                              bg=self.theme.get("entry_bg", "#ffffff"),
                              fg=self._entry_fg(),
                              insertbackground=self.theme.get("fg", "#000000"),
                              font=font, **kw)
        self._img_id = self.canvas.create_image(0, 0, anchor="nw")
        self._entry_id = self.canvas.create_window(pad_x, height // 2, anchor="w",
                                                   window=self.entry)
        self._last_w = None
        self._fine_job = None
        self.canvas.bind("<Configure>", lambda e: self._on_configure())
        # 点在圆角留白处也应该聚焦到输入框上
        self.canvas.bind("<Button-1>", lambda e: self.entry.focus_set())
        self.entry.bind("<FocusIn>", lambda e: self._set_focus(True))
        self.entry.bind("<FocusOut>", lambda e: self._set_focus(False))
        # 控件没了必须停表：否则 after 回调会打到已销毁的 canvas 上（TclError）
        self.bind("<Destroy>", lambda e: self._liquid_stop(), add="+")
        self.configure(width=self._px_w)
        self.after_idle(self._redraw)

    # -------------------------------------------------------------- 兼容 tk.Entry
    def __getattr__(self, name):
        # __init__ 期间也会走到这里（属性还没建好），必须先挡住，否则无限递归
        if name in ("entry", "canvas", "_redraw", "theme"):
            raise AttributeError(name)
        entry = self.__dict__.get("entry")
        if entry is None:
            raise AttributeError(name)
        return getattr(entry, name)

    # 下面这几个 Frame 自己也有同名方法，__getattr__ 轮不到它们 —— 必须显式转发。
    # 尤其 bind：不转发的话绑定会落在"外壳 Frame"上，而 Frame 拿不到键盘事件，
    # 搜索框里按回车就没反应了。
    def bind(self, sequence=None, func=None, add=None):
        return self.entry.bind(sequence, func, add)

    def unbind(self, sequence, funcid=None):
        return self.entry.unbind(sequence, funcid)

    def focus_set(self):
        return self.entry.focus_set()

    def focus_force(self):
        return self.entry.focus_force()

    def focus(self):
        return self.entry.focus()

    # ------------------------------------------------------------------ 外观
    def _set_corner_bg(self, color):
        """主题切换时同步外壳/画布底色（圆角是透明的，露出的就是这个色）。"""
        try:
            self.configure(bg=color)
            self.canvas.configure(bg=color)
        except Exception:
            pass

    def _base_bg(self):
        """外壳/画布该用的底色 = 父容器的真实底色。

        构造时父容器（LabelFrame 之类）可能还没被主题刷过，cget("bg") 会给出
        系统色 SystemButtonFace —— 那样圆角外面会露出一圈浅灰（深色主题下很扎眼）。
        所以系统色一律换成主题底色。
        """
        bg = None
        try:
            bg = self.master.cget("bg")
        except Exception:
            bg = None
        if not bg or str(bg).startswith("System"):
            bg = self.theme.get("bg", "#f0f0f0")
        return bg

    def _on_configure(self):
        """尺寸变化：宽度真变了就先画一张便宜的（1 倍超采样），停手后补精细的。

        4 倍超采样 + LANCZOS 一张 957×30 要 8ms；拖窗口缩放时每秒会来几十次
        <Configure>，每次重生成会明显拖慢拖拽。1 倍只要 1ms 左右，边角在拖动
        过程中略糙、停手 140ms 后自动变回精细版。
        """
        w = self.canvas.winfo_width()
        if w <= 1:
            return
        if w != self._last_w:
            self._last_w = w
            self._redraw(fast=True)
            if self._fine_job is not None:
                try:
                    self.after_cancel(self._fine_job)
                except Exception:
                    pass
            self._fine_job = self.after(140, self._fine_redraw)
        else:
            self._redraw()

    def _fine_redraw(self):
        self._fine_job = None
        self._redraw()

    def _set_focus(self, focused):
        self._focus = bool(focused)
        self._redraw()
        # 聚焦 = 液面开始流；失焦立刻停表（不烧 CPU），并让描边回到安静的灰
        if self._focus:
            self._liquid_start()
        else:
            self._liquid_stop()

    # ------------------------------------------------------------------ 液态描边
    # 聚焦时描边不再是"一条死蓝边"，而是**沿边框流动的液面高光**：
    # 把圆角矩形按周长切成 N 段，每段亮度按 sin(相位 − 段位置) 走，相位每帧推进一点。
    # 和锁屏那个"流动边框"是同一套视觉语言（那边用渐变瓦片平移，这边用分段染色，
    # 因为输入框小、段数少，直接改颜色比重建位图便宜得多）。
    _LIQ_PERIOD_S = 2.4          # 一次完整呼吸（暗→亮→暗）的秒数
    _LIQ_TICK = 16
    _LIQ_FRAMES = 16              # 保底（≥30fps）；实际按 anim.frame_ms 跟刷新率
    _LIQ_FAST = 6               # 间隔下限，别让 240Hz 屏把定时器打满
    _LIQ_SPEED_PX = 8.0         # 每帧走过的**像素**（一圈约 4.5 秒）
    #   ⚠ 锁屏那边是每帧 3.5px 左右，但它的边框是四边同时有带、窗口又大，慢得看不出来；
    #     输入框只有一条带、周长才一千像素，照那个速度一圈要 10 秒，盯着看像卡住了。
    #     所以按比例调快，保持"从容流动"而不是"呆滞"。
    _LIQ_BAND = 260.0           # 渐变带长度（像素）：锁屏瓦片是 240，这里对齐同一档
    _LIQ_BAND_MIN = 0.18        # 最多占周长的 18%（原来 30%，那会儿整圈一半都在亮、看不出'光带'）
    # 形态照搬 `ui/mw_lock.py` 的流动边框：一段"暗→亮→暗"的**渐变带**沿边跑
    # （那边是渐变瓦片整体平移，这边因为控件小，改成沿弧长给每段染色）。
    # ⚠ 别用高斯光点：那是"一个亮点"，不是锁屏那种"一条流动的光带"。

    def _liquid_trough(self):
        """波谷色 = 渐变带的**暗端**。

        ⚠ 这里**不能**取"接近输入框底色"的灰：那样暗端等于隐形，整圈只剩一段亮带在飘，
        看着不像锁屏那种"暗→亮→暗"。锁屏的暗端是**看得见的**（瓦片铺满整圈，处处能看到
        暗红/暗绿）。所以这里给一条明显的暗蓝：整圈的边都看得见，其中一段渐亮着流动。
        """
        dark = is_dark_theme(self.theme)
        # 光环压在描边上，所以暗端要**接近边框蓝**（只压暗一点点），否则整圈会出现
        # 一圈明显更暗的箍、看着像"描边画脏了"。亮度留给波峰去做对比。
        return _mix_color("#4a90d9", "#000000", 0.22 if dark else 0.06)

    def _liquid_crest(self):
        """波峰色：深色用亮蓝、浅色用主题里的选中蓝（和卡片选中共用一个色）。"""
        dark = is_dark_theme(self.theme)
        return "#cfe9ff" if dark else "#ffffff"

    def _liquid_points(self, w, h, r):
        """圆角矩形的路径点序列（首尾相接、闭合）。

        ⚠ 不能按"周长等分"切段：那样圆角只落到两三段折线上，拐点处的方头会戳到弧外，
        看起来就是"描边没描整齐、边角长毛刺"（用户报过）。这里**直边按长度切、
        圆角按角度切**（每 90° 十段），弧才够圆 —— 用户还是嫌圆角不够，所以又加密了。
        """
        r = max(0.0, min(r, w / 2.0, h / 2.0))
        直上 = max(0.0, w - 2 * r)
        直侧 = max(0.0, h - 2 * r)
        n上 = max(2, int(直上 / 9) + 1)                   # 直边约 9px 一段
        n侧 = max(2, int(直侧 / 9) + 1)
        n弧 = 14                                          # 每 90° 十四段（用户要"加强圆角化"）
        d弧 = math.pi / 2 / n弧
        点 = []
        for i in range(1, n上 + 1):                       # 上边：左→右
            点.append((r + 直上 * i / n上, 0.0))
        for i in range(1, n弧 + 1):                       # 右上圆角：-90°→0°
            a = -math.pi / 2 + d弧 * i
            点.append((w - r + r * math.cos(a), r + r * math.sin(a)))
        for i in range(1, n侧 + 1):                       # 右边：上→下
            点.append((w, r + 直侧 * i / n侧))
        for i in range(1, n弧 + 1):                       # 右下圆角：0°→90°
            a = d弧 * i
            点.append((w - r + r * math.cos(a), h - r + r * math.sin(a)))
        for i in range(1, n上 + 1):                       # 下边：右→左
            点.append((w - r - 直上 * i / n上, h))
        for i in range(1, n弧 + 1):                       # 左下圆角：90°→180°
            a = math.pi / 2 + d弧 * i
            点.append((r + r * math.cos(a), h - r + r * math.sin(a)))
        for i in range(1, n侧 + 1):                       # 左边：下→上
            点.append((0.0, h - r - 直侧 * i / n侧))
        for i in range(1, n弧 + 1):                       # 左上圆角：180°→270°
            a = math.pi + d弧 * i
            点.append((r + r * math.cos(a), r + r * math.sin(a)))
        return 点

    def _liquid_start(self):
        """准备光环（首次建 canvas image item），然后起动画。重复调是安全的。"""
        try:
            # 重复调（聚焦 + 切主题 + 重绘都会走这里）不能起第二条定时器链：
            # 两条链一起跑 = 帧率翻倍、白烧 CPU（实测 1 秒被调 256 次）
            旧_job = getattr(self, "_liq_job", None)
            if 旧_job is not None:
                try:
                    self.after_cancel(旧_job)
                except Exception:
                    pass
                self._liq_job = None
            w = self.canvas.winfo_width()
            if w <= 1:
                w = self._px_w
            h = self._h
            if w <= 8 or h <= 8:
                return
            点, sf, 总长 = self._liquid_geom(w, h)
            changed = (self._liq_w != w or self._liq_h != h
                       or getattr(self, "_liq_photo", None) is None)
            self._liq_w, self._liq_h = w, h
            self._liq_sf, self._liq_len = sf, 总长
            self._liq_pts = 点
            if changed:
                self._liq_rings = None
            if getattr(self, "_liq_t0", None) is None:
                self._liq_t0 = time.perf_counter()
            self._liq_pts = 点
            if changed:
                # 复用同一个 PhotoImage：`paste` 换内容比每帧新建 PhotoImage 省约 5ms
                self._liq_photo = _PILImageTk.PhotoImage(
                    _PILImage.new("RGBA", (w, h), (0, 0, 0, 0)))
                if getattr(self, "_liq_img", None) is None:
                    self._liq_img = self.canvas.create_image(0, 0, anchor="nw",
                                                             tags="liquid")
                self.canvas.itemconfigure(self._liq_img, image=self._liq_photo)
                self.canvas.coords(self._liq_img, 0, 0)
            self.canvas.tag_raise("liquid")
            if getattr(self, "_liq_job", None) is None:
                self._liq_t = getattr(self, "_liq_t", 0.0)
            # 建完立刻刷一帧：不然聚焦的头一帧还是"没上色"的状态，看着像没生效
            # 只在第一次进循环时 hold（重复聚焦/切主题会再走一遍 start，别把计数堆上去）
            if not getattr(self, "_liq_holding", False):
                anim.hold()
                self._liq_holding = True
            # ⚠ 必须先置 True 再进 step：step 第一行就是 `if not self._liq_on: return`
            #   （上一版漏了这一句，等于整个特效根本没跑起来 —— 用户说"没效果"）
            self._liq_on = True
            self._liquid_step()
        except Exception as e:
            trace_exc("helpers", e)

    def _liquid_geom(self, w, h):
        """光环的路径点（绝对坐标）+ 累计弧长占比。

        光环**贴在框的描边内侧**（中心线距边 2px）：框本身那条亮蓝描边照旧，
        光环是额外套上去的一圈 —— 用户要的是"套在边框上"，不是"变成边框"。
        """
        内缩 = 2.8
        # 光环中心线距边 5px、宽 3px（覆盖 3.5~6.5px）：正好让开 0~2px 那条亮蓝描边，
        # 两层不叠在一起，才看得出"框 + 套上去的一圈光环"。
        点 = self._liquid_points(max(6.0, w - 2 * 内缩), max(6.0, h - 2 * 内缩),
                                 max(2.0, self._radius - 内缩))
        点 = [(x + 内缩, y + 内缩) for x, y in 点]
        累计 = [0.0]
        for i in range(1, len(点) + 1):
            x0, y0 = 点[i - 1]
            x1, y1 = 点[i % len(点)]
            累计.append(累计[-1] + math.hypot(x1 - x0, y1 - y0))
        总长 = 累计[-1] or 1.0
        return 点, [c / 总长 for c in 累计[:-1]], 总长

    def _liquid_宽(self):
        """光环线宽（屏幕像素）。"""
        return 2.6

    def _liquid_base_img(self, w, h):
        """整圈"暗端"底图，只烤一次（按尺寸缓存）。

        ⚠ 每帧都重画整圈是这套特效原来卡在 30fps 的原因：720x30 的框，整圈 216 段
        再细分，一帧要画一千多条短线，实测 4.4ms/帧 —— 30fps 就已经吃掉 13% CPU，
        144Hz 根本带不动。改成"底图只烤一次，每帧只画那一段光带"，实测 ~1.9ms/帧。
        """
        s = 3
        键 = (w, h, self._liquid_trough())   # 主题/底色变了要重烤
        if getattr(self, "_liq_base_key", None) == 键 and                 getattr(self, "_liq_base", None) is not None:
            return self._liq_base
        暗 = self._liquid_trough()
        暗rgb = (int(暗[1:3], 16), int(暗[3:5], 16), int(暗[5:7], 16))
        im = _PILImage.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
        d = _PILDraw.Draw(im)
        点 = self._liq_pts
        n = len(点)
        宽 = max(2, int(round(self._liquid_宽() * s)))
        for i in range(n):
            x0, y0 = 点[i]
            x1, y1 = 点[(i + 1) % n]
            d.line([(x0 * s, y0 * s), (x1 * s, y1 * s)],
                   fill=(暗rgb[0], 暗rgb[1], 暗rgb[2], 255), width=宽)
        self._liq_base, self._liq_base_key = im, 键
        return im

    def _liquid_xy(self, 弧):
        """按弧长取路径上的点（分段线性插值）。

        ⚠ 一定要插值：路径点之间隔了七八个像素，直接取"落在窗口里的那几个点"
        会让每一层的端点落在不同位置，画出来是一串断续的短棒（用户看到的锯齿）。
        """
        总 = self._liq_len or 1.0
        点 = self._liq_pts or ()
        sf = self._liq_sf or ()
        n = len(点)
        if n < 2:
            return 0.0, 0.0
        a = (弧 % 总) / 总
        i = 1
        低, 高 = 1, n
        while 低 < 高:
            中 = (低 + 高) // 2
            if sf[中] < a:
                低 = 中 + 1
            else:
                高 = 中
        i = max(1, min(低, n))
        a0 = sf[i - 1]
        a1 = sf[i] if i < n else 1.0
        t = 0.0 if a1 <= a0 else min(1.0, (a - a0) / (a1 - a0))
        x0, y0 = 点[i - 1]
        x1, y1 = 点[i % n]
        return x0 + (x1 - x0) * t, y0 + (y1 - y0) * t

    def _liquid_ring(self, w, h, 颜色):
        """按给定颜色画一整圈描边（3 倍超采样 + Lanczos），缓存。

        ⚠ 为什么放弃"光带沿边流动"：PIL 没有沿路径的渐变描边，只能用很多段折线/圆点
        拼；拼出来要么有接缝毛刺（用户说的锯齿），要么端头一刀切（像荧光笔划痕）。
        现在改成"整圈颜色呼吸" —— 只在这两种颜色之间按相位混合，几何完全不动，
        所以怎么跑都不会有锯齿，成本也只是一次 Image.blend。
        """
        s = 3
        键 = (w, h, 颜色)
        缓存 = getattr(self, "_liq_ring_cache", None)
        if 缓存 is None:
            缓存 = self._liq_ring_cache = {}
        if 键 in 缓存:
            return 缓存[键]
        总长 = self._liq_len or 400.0
        半带 = 1.0
        im = _PILImage.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
        d = _PILDraw.Draw(im)
        点 = self._liq_pts
        if not 点:
            return im.resize((w, h), _PILImage.LANCZOS)
        宽 = max(2.0, self._liquid_宽() * s)
        亮rgb = (int(颜色[1:3], 16), int(颜色[3:5], 16), int(颜色[5:7], 16))
        连续 = [(x * s, y * s) for x, y in 点]
        if len(连续) >= 2:
            连续.append(连续[0])
            # 闭合折线一次画完，`joint="curve"` 负责转角处的圆接；
            # ⚠ 别在每个路径点上再补一个圆 —— 点间距 7px 而圆心半径不足时，
            #   外缘会串成一圈"珠子"（那就是新的锯齿）。
            d.line(连续, fill=亮rgb + (255,), width=int(宽), joint="curve")
        图 = im.resize((w, h), _PILImage.LANCZOS)
        if len(缓存) > 8:
            缓存.clear()
        缓存[键] = 图
        return 图

    def _liquid_frame(self, w, h, 相位):
        """一帧：暗环与亮环按相位混合（0 → 暗，0.5 → 最亮，1 → 暗）。"""
        暗 = self._liquid_ring(w, h, self._liquid_trough())
        亮 = self._liquid_ring(w, h, self._liquid_crest())
        v = (math.cos(math.pi * 2.0 * 相位) + 1.0) / 2.0     # 0..1 的余弦呼吸
        return _PILImage.blend(暗, 亮, v)


    def _liquid_ensure_rings(self, w, h):
        """准备这两圈环（暗/亮各一张），按尺寸与色缓存；之后每帧只做一次混合。"""
        键 = (w, h, self._liquid_crest(), self._liquid_trough(), int(self._liquid_宽() * 10))
        if getattr(self, "_liq_rings", None) is None or self._liq_rings_key != 键:
            self._liq_rings_key = 键
            self._liq_rings = (self._liquid_ring(w, h, self._liquid_trough()),
                               self._liquid_ring(w, h, self._liquid_crest()))
        return self._liq_rings


    def _liquid_step(self):
        if not self.winfo_exists():
            return
        self._liq_job = None
        if not self._liq_on:
            return
        try:
            w = self.canvas.winfo_width()
            if w <= 1:
                w = self._px_w
            h = self._h
            if w <= 8 or h <= 8:
                return
            if getattr(self, "_liq_photo", None) is None or self._liq_w != w or self._liq_h != h:
                self._liq_w, self._liq_h = w, h
                self._liq_photo = _PILImageTk.PhotoImage(
                    _PILImage.new("RGBA", (w, h), (0, 0, 0, 0)), master=self)
                点, sf, 总长 = self._liquid_geom(w, h)
                self._liq_pts, self._liq_sf, self._liq_len = 点, sf, 总长
                self._liq_rings = None
            暗, 亮 = self._liquid_ensure_rings(w, h)
            现在 = time.perf_counter()
            # ⚠ 用**固定周期**算相位，不要拿"每帧多少像素"去乘时间：
            #   `_LIQ_SPEED_PX` 是当年按 30fps 定的（8px/帧），直接当 px/s 用，
            #   一圈要 180 秒 —— 呼吸慢到肉眼以为"没有效果"（用户就是这么报的）。
            相位 = ((现在 - self._liq_t0) / self._LIQ_PERIOD_S) % 1.0
            v = (math.cos(math.pi * 2.0 * 相位) + 1.0) / 2.0
            self._liq_photo.paste(_PILImage.blend(暗, 亮, v))
            self.canvas.itemconfigure(self._liq_img, image=self._liq_photo)
        except Exception as e:
            trace_exc("helpers/光带帧刷新", e)
        # 间隔封顶 16ms（60fps）：换图本身很便宜，但没必要超过屏幕刷新率造成白烧
        间隔 = max(16, min(self._LIQ_TICK, anim.frame_ms(self) or 16))
        self._liq_job = self.after(间隔, self._liquid_step)

    def _liquid_stop(self):
        """停表 + 清掉高光段（失焦、切主题、销毁都要走这里）。"""
        if getattr(self, "_liq_holding", False):
            self._liq_holding = False
            try:
                anim.release()
            except Exception:
                pass
        job = getattr(self, "_liq_job", None)
        if job is not None:
            try:
                self.after_cancel(job)
            except Exception:
                pass
            self._liq_job = None
        img = getattr(self, "_liq_img", None)
        if img is not None:
            try:
                self.canvas.delete(img)
            except Exception:
                pass
            self._liq_img = None
        self._liq_photo = None
        self._liq_pts = None
        self._liq_w = self._liq_h = 0

    def _entry_fg(self):
        """输入框文字色：优先 fg_key 指定的数据色，取不到再退回 entry_fg。"""
        try:
            return (self.theme.get(self._fg_key)
                    or self.theme.get("entry_fg", "#000000"))
        except Exception:
            return "#000000"

    def set_theme(self, theme):
        """主题切换：更新填充/描边/文字色并重画。"""
        self.theme = dict(theme or {})
        try:
            self.entry.configure(bg=self.theme.get("entry_bg", "#ffffff"),
                                 fg=self._entry_fg(),
                                 insertbackground=self.theme.get("fg", "#000000"))
        except Exception:
            pass
        self._set_corner_bg(self._base_bg())
        self._redraw()

    def _redraw(self, fast=False):
        w = self.canvas.winfo_width()
        if w <= 1:
            w = self._px_w
        h = self._h
        fill = self.theme.get("entry_bg", "#ffffff")
        dark = is_dark_theme(self.theme)
        if self._focus:
            # 框**还是原来那个框**：聚焦就用原来的亮蓝 2px 描边。
            # 液态光环是**另外套上去的一圈**（见 _liquid_frame，画在描边内侧），
            # 不是拿它取代描边 —— 用户明确要的是"套在边框上，而不是变成原本的边框"。
            border = "#64b5f6" if dark else "#4a90d9"
            bw = 2
        else:
            # 没在编辑的保持低调：深色主题的 border 是 #bebebe，在暗底上太抢眼
            border = "#4a4a4a" if dark else self.theme.get("border", "#c8c8c8")
            bw = 1
        img = _rounded_field_image(w, h, self._radius, fill, border,
                                   self.canvas.cget("bg"), bw,
                                   ss=1 if fast else None)
        if img is not None and _PIL_OK:
            try:
                self._photo = _PILImageTk.PhotoImage(img)
                self.canvas.itemconfigure(self._img_id, image=self._photo)
            except Exception:
                pass
        else:
            # 没有 Pillow：退回直角框，功能不受影响
            try:
                self.canvas.itemconfigure(self._img_id, image="")
                self.canvas.delete("fallback")
                self.canvas.create_rectangle(0, 0, w - 1, h - 1, outline=border,
                                             tags="fallback")
                self.canvas.tag_lower("fallback")
            except Exception:
                pass
        try:
            self.canvas.coords(self._img_id, 0, 0)
            self.canvas.coords(self._entry_id, self._pad_x, h // 2)
            self.canvas.itemconfigure(self._entry_id,
                                      width=max(10, w - self._pad_x * 2),
                                      height=max(10, h - 8))
        except Exception:
            pass
        # 液态描边压在底图之上：尺寸/主题变了要重排分段（跑着的动画不用重启）
        if self._focus and not fast:
            self._liquid_start()


_LOG_FONT_CACHE = {}


def log_font(size=10):
    """执行日志用的字体：优先「微软雅黑 UI」，柔和、中英混排不打架。

    Tk 的 Text 默认字体是 `TkTextFont`，在装了美化字体的机器上会变成
    装饰性中文字体（实测这台机器是"海派腔调森系圆-闪"）—— 日志读起来很累。
    这里固定成系统自带的无衬线体，并且正文字号给到 10（9 号太小、发虚）。
    """
    key = int(size)
    hit = _LOG_FONT_CACHE.get(key)
    if hit is not None:
        return hit
    候选 = ["Microsoft YaHei UI", "微软雅黑", "Microsoft YaHei",
            "Noto Sans SC", "思源黑体", "DengXian", "等线", "Segoe UI"]
    选 = None
    try:
        import tkinter.font as _tkfont
        有 = set(_tkfont.families())
        for 名 in 候选:
            if 名 in 有:
                选 = 名
                break
    except Exception:
        选 = None
    if 选 is None:
        选 = "Microsoft YaHei UI"
    值 = (选, key)
    _LOG_FONT_CACHE[key] = 值
    return 值


class RoundedTextArea(tk.Frame):
    """圆角外框的文本框（模组清单 / config 清单 / 执行日志那种大文本框）。

    Tk 的 Text 是方的、也不支持透明背景，所以做法是"垫一张圆角底图 + 把 Text 往里缩几像素"：
    四个角露出底图的圆角，效果和圆角输入框（RoundedEntry）同一套。底图同样有
    "拖动时用 1 倍超采样、停手后补精细版"的处理，拖窗口不会卡。
    注意 pad 要 ≥ radius：Text 是方的、盖在底图上，只留出 pad 这一圈，留窄了就只能
    看到圆角弧的最外面一点点、看着还是直角（radius=8 / pad=9 和输入框一致）。

    用法：
        box = RoundedTextArea(parent, theme, height=8, wrap=tk.NONE)
        box.pack(fill="both", expand=True)
        text = box.text          # 就是原来的 ScrolledText，照旧用
    """

    def __init__(self, parent, theme, radius=8, pad=9, **text_kw):
        base_bg = None
        try:
            base_bg = parent.cget("bg")
        except Exception:
            base_bg = None
        if not base_bg or str(base_bg).startswith("System"):
            base_bg = theme.get("bg", "#f0f0f0")
        super().__init__(parent, bg=base_bg)
        self.theme = dict(theme)
        self._radius = int(radius)
        self._pad = int(pad)
        self.canvas = tk.Canvas(self, highlightthickness=0, bd=0, bg=base_bg)
        self.canvas.place(x=0, y=0, relwidth=1, relheight=1)
        # 和渐变按钮同一个协议：主题遍历（apply_theme_to_widget_tree）看到这个属性，
        # 会把"父容器的真实底色"喂进来，圆角外面露出的颜色才不会跟周围差一档
        self.canvas.set_corner_bg = self._set_corner_bg
        import tkinter.scrolledtext as scrolledtext
        # 底色必须在建的时候就给：Tk 的默认值是系统色 SystemWindow，PIL 认不出来，
        # 那样圆角图会生成失败、退回直角框（主题生效前正好会踩到）
        text_kw.setdefault("bg", theme.get("text_bg", "#ffffff"))
        text_kw.setdefault("fg", theme.get("text_fg", "#000000"))
        text_kw.setdefault("insertbackground", theme.get("fg", "#000000"))
        text_kw.setdefault("selectbackground",
                           theme.get("text_sel_bg", theme.get("ttk_select_bg", "#d0d0d0")))
        text_kw.setdefault("selectforeground",
                           theme.get("text_sel_fg", theme.get("ttk_select_fg", "#000000")))
        text_kw.setdefault("relief", "flat")
        text_kw.setdefault("bd", 0)
        text_kw.setdefault("highlightthickness", 0)
        self.text = scrolledtext.ScrolledText(self, **text_kw)
        self.text.place(x=self._pad, y=self._pad, relwidth=1, relheight=1,
                        width=-2 * self._pad, height=-2 * self._pad)
        self._img_id = self.canvas.create_image(0, 0, anchor="nw")
        self._photo = None
        self._last_size = None
        self._fine_job = None
        self._focus = False
        self.canvas.bind("<Configure>", lambda e: self._on_configure())
        # 正在编辑那个框要有明显反馈：描边变亮蓝并加粗到 2px（和圆角输入框一个观感）
        self.text.bind("<FocusIn>", lambda e: self._set_focus(True), add="+")
        self.text.bind("<FocusOut>", lambda e: self._set_focus(False), add="+")
        self.after_idle(self._redraw)

    # ---------------------------------------------------------------- 外观
    def refresh(self):
        """主题切换后重画（填充/描边跟着主题走）。"""
        try:
            self.configure(bg=self._base_bg())
            self.canvas.configure(bg=self._base_bg())
        except Exception:
            pass
        self._last_size = None
        self._redraw()

    def _base_bg(self):
        """圆角外面露出的底色 = 父容器的真实底色（系统色一律换成主题底色）。"""
        bg = None
        try:
            bg = self.master.cget("bg")
        except Exception:
            bg = None
        if not bg or str(bg).startswith("System"):
            bg = self.theme.get("bg", "#f0f0f0")
        return bg

    def _set_corner_bg(self, color):
        """主题遍历喂进来的圆角外底色（协议同渐变按钮）。"""
        try:
            self.configure(bg=color)
            self.canvas.configure(bg=color)
        except Exception:
            pass
        self._last_size = None
        self._redraw()

    def _set_focus(self, focused):
        """获得/失去焦点：描边高亮（就是"编辑中"的提示）。"""
        focused = bool(focused)
        if focused == self._focus:
            return
        self._focus = focused
        self._redraw()

    def _on_configure(self):
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        if w <= 2 or h <= 2:
            return
        if (w, h) != self._last_size:
            self._last_size = (w, h)
            self._redraw(fast=True)
            if self._fine_job is not None:
                try:
                    self.after_cancel(self._fine_job)
                except Exception:
                    pass
            self._fine_job = self.after(160, self._fine_redraw)
        else:
            self._redraw()

    def _fine_redraw(self):
        self._fine_job = None
        self._redraw()

    def _redraw(self, fast=False):
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        if w <= 2 or h <= 2:
            try:
                w, h = self.winfo_width(), self.winfo_height()
            except Exception:
                return
        if w <= 2 or h <= 2:
            return
        try:
            fill = self.text.cget("bg")
        except Exception:
            fill = self.theme.get("text_bg", "#ffffff")
        dark = is_dark_theme(self.theme)
        if self._focus:
            # 正在编辑：亮蓝 + 2px（深色主题用更亮的蓝，浅色主题用中蓝）
            border = "#64b5f6" if dark else "#4a90d9"
            bw = 2
        else:
            # 没在编辑的保持低调（深色主题的 #bebebe 在暗底上太抢眼）
            border = "#4a4a4a" if dark else self.theme.get("border", "#c8c8c8")
            bw = 1
        corner = self.canvas.cget("bg")
        img = _rounded_field_image(w, h, self._radius, fill, border, corner, bw,
                                   ss=1 if fast else None)
        try:
            if img is not None and _PIL_OK:
                self._photo = _PILImageTk.PhotoImage(img)
                self.canvas.itemconfigure(self._img_id, image=self._photo)
            else:
                self.canvas.itemconfigure(self._img_id, image="")
                self.canvas.delete("fallback")
                self.canvas.create_rectangle(0, 0, w - 1, h - 1, outline=border,
                                             tags="fallback")
                self.canvas.tag_lower("fallback")
            self.canvas.coords(self._img_id, 0, 0)
        except Exception:
            pass

    def set_theme(self, theme):
        self.theme = dict(theme or {})
        self.refresh()

    # 让外层 Frame 也能像 Text 一样被调用（少改调用方）
    def __getattr__(self, name):
        if name in ("text", "canvas", "theme", "_redraw"):
            raise AttributeError(name)
        text = self.__dict__.get("text")
        if text is None:
            raise AttributeError(name)
        return getattr(text, name)


def _tk_rgb(widget, color):
    """Tk 颜色（#rrggbb 或系统色名）→ PIL 用的 0~255 三元组。"""
    if isinstance(color, (tuple, list)) and len(color) == 3:
        return tuple(max(0, min(255, int(c))) for c in color)
    try:
        r, g, b = widget.winfo_rgb(color)
        return (r // 256, g // 256, b // 256)
    except Exception:
        return (240, 240, 240)


def _rounded_gradient(width, height, colors, hover, radius, widget):
    """按尺寸+配色缓存地生成「圆角渐变图」（RGBA，四角透明）。

    四角为什么用透明而不是涂成父容器底色：涂底色的话，一换主题所有按钮都得重新
    出图；透明角交给 Tk 自己跟画布底色混合，换主题只要改画布底色就行。
    """
    c0 = _tk_rgb(widget, colors[0])
    c1 = _tk_rgb(widget, colors[1])
    h0 = _tk_rgb(widget, hover[0])
    h1 = _tk_rgb(widget, hover[1])
    key = (width, height, c0, c1, h0, h1, radius)
    hit = _btn_cache.get(key)
    if hit is not None:
        return hit

    W, H = width * _BTN_SS, height * _BTN_SS
    r = max(0, min(int(radius) * _BTN_SS, min(W, H) // 2))

    def band(a, b):
        # 竖直渐变：先画 1 像素宽的一列再横向拉满，比逐像素填整张图快得多
        col = _PILImage.new("RGB", (1, H))
        px = col.load()
        for y in range(H):
            t = y / (H - 1) if H > 1 else 0.0
            px[0, y] = (int(a[0] + (b[0] - a[0]) * t),
                        int(a[1] + (b[1] - a[1]) * t),
                        int(a[2] + (b[2] - a[2]) * t))
        return col.resize((W, H))

    def rounded(base):
        img = base.convert("RGBA")
        if r > 0:
            mask = _PILImage.new("L", (W, H), 0)
            _PILDraw.Draw(mask).rounded_rectangle([0, 0, W - 1, H - 1],
                                                  radius=r, fill=255)
            img.putalpha(mask)
        return img.resize((width, height), _PILImage.LANCZOS)

    imgs = {"normal": rounded(band(c0, c1)), "hover": rounded(band(h0, h1))}
    if len(_btn_cache) >= _BTN_CACHE_MAX:
        _btn_cache.clear()
    _btn_cache[key] = imgs
    return imgs


_icon_cache = {}


def make_theme_icon(kind, size=20, color="#ffffff"):
    """手绘的月亮/太阳图标（RGBA、纯白）。

    为什么不用 emoji：15pt 的 ☀️ 在 Tk 里就是一坨圆点加花边，用户根本不认。
    自己画的话圆心半径、光芒长度粗细全由自己定，配 4 倍超采样也够锐。
    """
    key = (kind, size, color)
    hit = _icon_cache.get(key)
    if hit is not None:
        return hit
    if not _PIL_OK:
        return None

    S = size * _BTN_SS
    img = _PILImage.new("RGBA", (S, S), (0, 0, 0, 0))
    d = _PILDraw.Draw(img)
    c = S / 2.0

    if kind == "sun":
        # 参数是比出来的：核心太大+光芒太细像蒲公英，光芒太粗又像隔壁那个齿轮，
        # 这组（核心 r=0.22S，光芒 0.32S→0.48S，粗 0.10S）在 22px 下最像太阳。
        r_core = 0.22 * S
        d.ellipse([c - r_core, c - r_core, c + r_core, c + r_core], fill=color)
        w = max(2, int(round(0.10 * S)))
        r0, r1 = 0.32 * S, 0.48 * S
        for i in range(8):
            a = math.radians(i * 45)
            x0, y0 = c + r0 * math.cos(a), c + r0 * math.sin(a)
            x1, y1 = c + r1 * math.cos(a), c + r1 * math.sin(a)
            d.line([x0, y0, x1, y1], fill=color, width=w)
            # line 是方头，两端各补一个小圆，光芒才不是一截一截的方块
            for px_, py_ in ((x0, y0), (x1, y1)):
                d.ellipse([px_ - w / 2.0, py_ - w / 2.0,
                           px_ + w / 2.0, py_ + w / 2.0], fill=color)
    else:
        # 月牙 = 大圆减掉一个偏移的圆
        pad = 0.09 * S
        d.ellipse([pad, pad, S - pad, S - pad], fill=color)
        cut = _PILImage.new("L", (S, S), 0)
        off = 0.33 * S
        _PILDraw.Draw(cut).ellipse([pad + off, pad - 0.14 * S,
                                    S - pad + off, S - pad - 0.14 * S], fill=255)
        img.putalpha(_PILImage.composite(_PILImage.new("L", (S, S), 0),
                                         img.getchannel("A"), cut))

    img = img.resize((size, size), _PILImage.LANCZOS)
    if len(_icon_cache) > 64:
        _icon_cache.clear()
    _icon_cache[key] = img
    return img


def _font_alive(f):
    """Font 对象是不是还绑在一个活着的 Tk 解释器上。

    tkinter.font.Font 在创建时就绑定到当时的 default root；那个 root 一旦
    destroy（测试里每个用例各建各的、或者窗口重建），缓存的 Font 再 measure
    就会抛 `TclError: can't invoke "font" command: application has been destroyed`。
    """
    if f is None:
        return False
    try:
        f.measure("")
        return True
    except Exception:
        return False


def emoji_and_text_width(font, text):
    """量一段可能含 emoji 的文字宽度 —— **不让 Tk 去量 emoji**。

    为什么要绕：粗体 Font 第一次 measure 一个含 emoji 的串要 270~380 ms（Tk 现初始化
    字体回退），之后才 0.13 ms。表头标题、按钮文字全以 emoji 开头，一次开窗光量字
    就上百毫秒。emoji 的占宽很稳定（≈ 字号 × 1.88，8~14 号实测 1.78~1.91，
    这里取 1.88 偏大，截断时只会多留余量），而普通文字量起来只要 0.1 ms。
    "emoji + 空格 + 中文" 的拆分估算与直接实量逐个字号验过，完全相等。
    """
    s = str(text or "")
    if not s:
        return 0
    # 有 emoji 才走拆分；纯普通文字直接量（这条路径最常用）
    if not _EMOJI_RE.search(s):
        try:
            return font.measure(s)
        except Exception:
            return len(s) * 7
    try:
        size = abs(int(_font_size(font)))
    except Exception:
        size = 10
    # 磅值 → 像素要乘 Tk 的 scaling（app.py 把它设成 4/3 * UI_SCALE）。原来固定按
    # 「字号×1.88」算：100% 下偏大一点（安全），150%（4K）下会估小约四成，图标压字。
    # 1.41 = 1.88 / (4/3)，换算后 100% 下的结果与改动前完全一致。
    emoji_w = int(round(size * 1.41 * _tk_scaling(font)))
    width = 0
    plain = []
    for ch in s:
        if _emoji_re_char(ch):
            if plain:
                buf = "".join(plain)
                try:
                    width += font.measure(buf)
                except Exception:
                    width += len(buf) * 7
                plain = []
            width += emoji_w
        elif ch in "\ufe0f\u200d":          # 变体选择符 / 零宽连接符：不占宽
            continue
        else:
            plain.append(ch)
    if plain:
        buf = "".join(plain)
        try:
            width += font.measure(buf)
        except Exception:
            width += len(buf) * 7
    return width


def _tk_scaling(font=None):
    """当前 Tk 的 scaling（1 磅等于多少像素）。拿不到就按 Windows 100% 的 4/3 算。

    app.py 里 `tk scaling` 被设成 4/3 * UI_SCALE：100% 是 1.333，150% 是 2.0。
    纯估算函数（emoji 宽度）必须乘上它，否则高 DPI 下所有 emoji 都会被量窄。
    """
    try:
        root = getattr(font, "_root", None)
        if root is not None:
            return max(1.0, float(root.tk.call("tk", "scaling")))
    except Exception:
        pass
    return 4.0 / 3.0


def _font_size(font):
    """取 Font 对象的字号；取不到就给个常见的 10。"""
    try:
        sz = font.cget("size")
        return sz
    except Exception:
        pass
    try:
        return font.actual("size")
    except Exception:
        return 10


# emoji / 符号：和 utils 里 _split_lead_symbol 那套码段一致，外加常见装饰符号
_EMOJI_RE = __import__("re").compile(
    r"[\u2190-\u21ff\u2300-\u27bf\u2b00-\u2bff\u3030\u303d\ufe0f\U0001f000-\U0001faff]")


def _emoji_re_char(ch):
    return bool(_EMOJI_RE.match(ch))


def _btn_text_width(text, font=None):
    """量一段文字用渐变按钮字体画出来有多宽（Font 对象缓存，别每次 new）。

    给 create_gradient_button 撑宽度用：英文文案比中文长，按中文调好的固定宽度会溢出。
    """
    global _BTN_FONT_CACHE
    f = _BTN_FONT_CACHE
    if not _font_alive(f):
        f = None
        try:
            f = tkfont.Font(font=font) if font else tkfont.Font(family="微软雅黑", size=10,
                                                                weight="bold")
        except Exception:
            f = tkfont.Font(family="微软雅黑", size=10, weight="bold")
        _BTN_FONT_CACHE = f
    return emoji_and_text_width(f, str(text or ""))


_BTN_FONT_CACHE = None      # 量按钮文字用的 Font（tkinter 里 new Font 很慢，缓存）
_BTN_TEXT_PAD = 18          # 按钮左右内边距（和 _grad_width 里那句对齐）

# ---- 按钮开头的 emoji/符号：单独成项，才能和汉字在纵向对齐 ----
_SYM_W = 17         # 回退字形在 Windows 下几乎等宽（见 ui/mw_common._GRAD_SYM_W）
_SYM_GAP = 6        # 图标和文字之间的空隙
# 图标上提的像素。回退字形的视觉中心比汉字低多少，随符号和字号而变（主界面实测）：
#   9 号粗体：🔍/🗑/🔎 约 3.5，📂 约 4.5，其余 emoji 约 3；➕ 本身就居中（约 0.5）
#   11 号及以上（如「查看历史」）：基本居中，不用提
_SYM_DY_DEFAULT = 3
_SYM_DY_BY_SYM = {"➕": 0}
_SYM_DY_MAX_SIZE = 10       # 字号 > 这个值就不提


def _sym_dy(sym, font):
    """这个符号在这个字体下要上提几像素。"""
    try:
        size = abs(int(font[1])) if isinstance(font, (tuple, list)) and len(font) > 1 else 9
    except Exception:
        size = 9
    if size > _SYM_DY_MAX_SIZE:
        return 0
    return _SYM_DY_BY_SYM.get(sym, _SYM_DY_DEFAULT)
_LEAD_SYM_RE = None


def _split_lead_symbol(text):
    """"🔍 扫描差异" -> ("🔍", "扫描差异")；开头不是 emoji/符号就返回 (None, text)。"""
    global _LEAD_SYM_RE
    if _LEAD_SYM_RE is None:
        import re
        _LEAD_SYM_RE = re.compile(
            r"^([←-⇿⌀-⏿■-➿⬀-⯿"
            r"🀀-🫿])\s+(\S.*)$", re.S)
    m = _LEAD_SYM_RE.match(str(text or ""))
    return (m.group(1), m.group(2)) if m else (None, text)


_BTN_FONT_OBJ = {}


def _btn_font_obj(font):
    """按 font 元组缓存 Font 对象（tkinter 里 new Font 很慢）。"""
    key = tuple(font) if isinstance(font, (tuple, list)) else str(font)
    f = _BTN_FONT_OBJ.get(key)
    if not _font_alive(f):
        f = _BTN_FONT_OBJ[key] = tkfont.Font(font=font)
    return f


def create_gradient_button(parent, text, command, colors=("#00bcd4", "#3f51b5"),
                           width=None, height=32, font=("微软雅黑", 10, "bold"),
                           click_guard_ms=300, sfx=True, sfx_hover=False):
    # 文案在**函数本体**里过 tr()，不能靠在别处包一层：调用方早把原函数 import 走了。
    # 中文（默认）时 tr() 原样返回，行为不变。见 utils/i18n.py。
    原文 = text                      # 留一份中文：切语言时用它重翻
    # 去掉变体选择符 U+FE0F：Tk 把它画成一块 17px 的空白，「🗑️ 清空清单」的图标和文字
    # 之间就比别的按钮宽 20px 左右（实测 30px 对 9px）。没有它 emoji 照样是彩色图标。
    text = i18n.tr(text).replace("️", "")
    # 宽度：**不传就按实际译文量**（默认行为，按钮紧贴文字，左右各半个内边距）；
    # 传了就取"传的值"与"文字需要"的较大者，免得英文比中文长时把字挤出去。
    # ⚠ 这里的默认值原来是 180 —— 于是所有"不传 width"的按钮都变成 180px 宽，
    #   看着像"统一了大小"，而不是按文字自适应（用户点出来的就是这个）。
    try:
        需要 = max(44, _btn_text_width(text, font) + _BTN_TEXT_PAD)
        width = max(int(width or 0), 需要)
    except Exception:
        width = int(width or 180)
    state = {"colors": colors, "hover": hover_pair(colors), "text": text, "icon": None,
             "fg": "white"}
    radius = max(0, min(_BTN_RADIUS, height // 3))
    use_img = bool(_PIL_OK and radius > 0)
    canvas = tk.Canvas(parent, width=width, height=height, highlightthickness=0,
                       bg=parent.cget("bg"))
    canvas.pack_propagate(False)
    canvas._icon_photo = None
    canvas._btn_disabled = False        # 只读标记：测试/排查时看按钮禁用状态
    canvas._btn_colors = tuple(colors)  # 只读标记：按钮当前的主色（测试/排查用）
    bg_id = {"id": None}

    def _photos():
        """旧的"整图换图"方案用（只在没有 Pillow 的退路里用得上）。"""
        got = _rounded_gradient(width, height, state["colors"], state["hover"],
                               radius, parent)
        return {k: _PILImageTk.PhotoImage(v) for k, v in got.items()}

    # PhotoImage 必须留引用，否则会被回收成空白；灵动动画那条路直接用 PIL 帧图，
    # 不需要这张整图（少渲染一次）
    canvas._btn_photos = {} if use_img else {}

    def draw_bg(hover=False):
        if use_img:
            key = "hover" if hover else "normal"
            if bg_id["id"] is None:
                bg_id["id"] = canvas.create_image(0, 0, anchor="nw",
                                                  image=canvas._btn_photos[key],
                                                  tags="bg")
            else:
                # 换图比重画几十行矩形便宜，悬停手感更稳
                canvas.itemconfigure(bg_id["id"], image=canvas._btn_photos[key])
            return
        canvas.delete("bg")
        bg_id["id"] = None
        c0, c1 = state["hover"] if hover else state["colors"]
        for i in range(height):
            ratio = i / height
            r = int(int(c0[1:3], 16) + (int(c1[1:3], 16) - int(c0[1:3], 16)) * ratio)
            g = int(int(c0[3:5], 16) + (int(c1[3:5], 16) - int(c0[3:5], 16)) * ratio)
            b = int(int(c0[5:7], 16) + (int(c1[5:7], 16) - int(c0[5:7], 16)) * ratio)
            color = f"#{r:02x}{g:02x}{b:02x}"
            canvas.create_rectangle(0, i, width, i+1, fill=color, outline="", tags="bg")

    def draw_content():
        """画按钮内容：有图标就贴图标，否则写文字。悬停/换色后都要重画一次。"""
        canvas.delete("text")
        canvas.delete("icon")
        canvas._icon_photo = None
        icon = state.get("icon")
        if icon is not None and _PIL_OK:
            canvas._icon_photo = _PILImageTk.PhotoImage(icon)   # 必须留引用
            canvas.icon_id = canvas.create_image(width // 2, height // 2,
                                                 image=canvas._icon_photo, tags="icon")
        else:
            fill = state.get("fg") or "white"
            lead, rest = _split_lead_symbol(state["text"])
            canvas.sym_id = None
            if lead and rest:
                # 开头的 emoji/符号单独成一项：Tk 用回退字体画它，字形的基线比汉字低 3~4px，
                # 和文字挤在一个 create_text 里就没法单独上移（实测图标比文字低 3.5~4.5px）。
                # 拆开后图标按 _sym_dy() 上提，两项各自 anchor="w"，合起来仍整体居中。
                f = _btn_font_obj(font)
                # emoji 单独按比例估宽（让 Tk 量它会触发几百 ms 的字体回退初始化）
                w_sym = max(_SYM_W, emoji_and_text_width(f, lead))
                w_rest = emoji_and_text_width(f, rest)
                x0 = (width - (w_sym + _SYM_GAP + w_rest)) / 2.0
                canvas._sym_dy = _sym_dy(lead, font)
                canvas.sym_id = canvas.create_text(x0, height // 2 - canvas._sym_dy, text=lead,
                                                   fill=fill, font=font, anchor="w", tags="text")
                canvas.text_id = canvas.create_text(x0 + w_sym + _SYM_GAP, height // 2, text=rest,
                                                    fill=fill, font=font, anchor="w", tags="text")
            else:
                canvas.text_id = canvas.create_text(width//2, height//2, text=state["text"],
                                                    fill=fill, font=font, tags="text")
        # 内容永远盖在动画帧（阴影/面/扫光）上面
        try:
            canvas.tag_raise("text")
            canvas.tag_raise("icon")
        except Exception:
            pass
        if use_img:
            _render()                 # 重画后按当前浮起/按下量重新摆一次

    # ---- 灵动动画：悬停浮起 + 扫光、按下沉下去再弹回（对齐 Qt 版 AnimButton） ----
    # 参数和 Qt 版一模一样：浮起 1.6px / 按下 1.4px / 悬停 190ms OutBack（带过冲）/
    # 离开 150ms OutCubic / 扫光 340ms 一次 / 按下 90ms、松手 200ms OutBack。
    # 帧图按"档位"懒生成并缓存（面 6 档亮度、阴影 4 档、扫光 6 帧），动画里只改坐标和
    # itemconfigure，实测单帧 ~0.2ms —— 只有鼠标底下那一个按钮在动。
    FACE_LV, SHADOW_LV, SWEEP_LV = 6, 4, 6
    PADX, PADY = 1.5, 2.0            # 按钮面四周留白：浮起/沉下去都在这个范围内，不会被裁
    frames = {}
    items = {"shadow": None, "face": None, "sweep": None}
    anim = {"job": None, "sweep_on": False}
    tw = {
        "hover": {"cur": 0.0, "a": 0.0, "b": 0.0, "t0": 0.0, "dur": 0.19,
                  "ease": _ease_out_back, "done": True},
        "press": {"cur": 0.0, "a": 0.0, "b": 0.0, "t0": 0.0, "dur": 0.09,
                  "ease": None, "done": True},
        "sweep": {"cur": 0.0, "a": 0.0, "b": 0.0, "t0": 0.0, "dur": 0.34,
                  "ease": _ease_out_cubic, "done": True},
    }
    face_size = (max(1, width - int(PADX * 2)), max(1, height - int(PADY * 2)))

    def _container_bg():
        """按钮所在容器的真实底色（取不到就退回画布自己的 bg）。"""
        try:
            return str(canvas.cget("bg"))
        except Exception:
            return "#f0f0f0"

    def _disabled_face():
        """禁用时的面色（单色，不渐变）：往容器底色里混一点"反色"。

        以前是写死的 #9e9e9e→#bdbdbd 亮灰，白字压在上面对比度只有 1.9~2.7。深色主题里它是
        整屏最亮的几块之一，浅色主题里又几乎和底一样，一排按钮里它"断成了两截"。
        现在按容器底色的明暗来定：深底往亮混、浅底往暗混，混得很少，只是"比底略有层次"，
        不再抢彩色按钮的视觉重量；字色见 _disabled_fg()（混 0.68：字对面 ≥ 4.5，深浅主题都过）。
        """
        c = _tone(_container_bg(), 0.14)
        return (c, c)               # 单色：渐变的两个色标取同一个值

    def _disabled_fg():
        return _tone(_container_bg(), 0.68)

    def _face_base():
        """按钮面的底图：**按面自己的尺寸**渲染圆角渐变（不是从整图裁）。

        为什么不能裁：圆角弧长只有 8px，裁掉四周 1.5/2px 之后弧的外半段没了，
        剩下的角看着就是直角 —— 鼠标一碰（面浮起来）轮廓还会挪，角就更"不统一"。
        按面尺寸渲染只多一次渲染，但和整图那张二选一，总次数不变。
        """
        colors = _disabled_face() if flags.get("disabled") else state["colors"]
        return _rounded_gradient(face_size[0], face_size[1], colors, colors,
                                 radius, parent)["normal"]

    def _band(level):
        """扫光带：一张 L 图（值=透明度，已按圆角裁形），直接当 paste 的 mask 用。

        为什么不做成单独的 canvas 图片盖上去：Tk 的 canvas 图片**不混合半透明像素**
        （实测 alpha=44 的亮带会被画成纯白），所以只能把光带烤进"面"里。
        """
        key = ("band", level)
        hit = frames.get(key)
        if hit is not None:
            return hit
        u = level / max(1, SWEEP_LV - 1)
        band = _PILImage.new("L", face_size, 0)
        db = _PILDraw.Draw(band)
        bw = max(8, int(face_size[0] * 0.55))
        x0 = int(-face_size[0] * 1.1 + u * face_size[0] * 2.2)
        for i in range(bw):
            f = i / max(1, bw - 1)
            a = int(44 * max(0.0, 1 - abs(f - 0.5) * 2))
            if a > 0:
                # 竖直一条，中间最亮、两侧渐隐（斜着画会被"面"裁掉大半，看不出光）
                db.line([(x0 + i, 0), (x0 + i, face_size[1])], fill=a, width=1)
        mask = _PILImage.new("L", face_size, 0)
        _PILDraw.Draw(mask).rounded_rectangle(
            [0, 0, face_size[0] - 1, face_size[1] - 1], radius=radius, fill=255)
        hit = _PILImageChops.multiply(band, mask)
        frames[key] = hit
        return hit

    def _brighten(base, k):
        """把按钮面往白色混 k（0~1），**只动颜色、不动 alpha**。

        不能直接 `Image.blend(base, 白圆角图, k)`：两张图的圆角轮廓差一点点（面是从
        整图裁出来的），混完在四角会多出一圈半透明白边 —— 表现就是"鼠标一碰，圆角就
        不一样了"。所以这里只混 RGB，alpha 原样保留，轮廓永远和常态一模一样。
        """
        if k <= 0.02:
            return base
        r, g, b, a = base.split()
        rgb = _PILImage.blend(_PILImage.merge("RGB", (r, g, b)),
                              _PILImage.new("RGB", base.size, (255, 255, 255)),
                              min(0.36, k))
        return _PILImage.merge("RGBA", (rgb.split() + (a,)))

    def _frame(kind, level, sweep=None):
        key = (kind, level, sweep)
        if key in frames:
            return frames[key]
        photo = None
        try:
            if kind == "face":
                base = _face_base()
                img = _brighten(base, 0.30 * (1.18 * level / max(1, FACE_LV - 1)))
                if sweep is not None:
                    img = img.copy()
                    img.paste((255, 255, 255), (0, 0), _band(sweep))
            elif kind == "shadow":
                kf = 0.4 + 0.6 * (level / max(1, SHADOW_LV - 1))
                img = _PILImage.new("RGBA", (width, height), (0, 0, 0, 0))
                d = _PILDraw.Draw(img)
                for dy, a in ((3.6, 20), (2.4, 30), (1.2, 42)):
                    d.rounded_rectangle(
                        [PADX, PADY + dy, width - PADX, height - PADY + dy],
                        radius=radius, fill=(0, 0, 0, int(a * kf)))
            else:
                img = _PILImage.new("RGBA", face_size, (0, 0, 0, 0))
            photo = _PILImageTk.PhotoImage(img)
        except Exception as _exc:
            photo = None
            trace_exc("button_frame", _exc)     # 生成失败要留痕，别静默变成"没反应"
        if len(frames) > 64:                 # 兜底：别让某个按钮缓存无限涨
            _drop_frames()
        frames[key] = photo
        return photo

    def _ensure_items():
        if items["face"] is not None or not use_img:
            return
        items["shadow"] = canvas.create_image(0, 0, anchor="nw", tags="btnshadow")
        items["face"] = canvas.create_image(PADX, PADY, anchor="nw", tags="btnface")

    def _drop_frames():
        """丢掉帧图缓存前先把它们从 canvas 上摘下来。

        否则 item 还引用着被回收的 PhotoImage，下一句 itemconfigure 就报
        "image pyimageN doesn't exist"。
        """
        try:
            for it in items.values():
                if it is not None:
                    canvas.itemconfigure(it, image="")
        except Exception:
            pass
        frames.clear()

    def _render():
        if not use_img or items["face"] is None:
            return
        hov = max(0.0, tw["hover"]["cur"])
        pr = min(1.0, max(0.0, tw["press"]["cur"]))
        # 浮起：悬停抬 1.6px；按下时抬的量收掉一半、再往下沉 1.4px（像真被按下去）
        lift = -1.6 * min(1.0, hov) * (1.0 - pr * 0.5) + 1.4 * pr
        face_lv = int(round(min(1.0, hov / 1.18) * (FACE_LV - 1)))
        sh_lv = int(round(min(1.0, hov) * (1 - 0.55 * pr) * (SHADOW_LV - 1)))
        sw_lv = (int(round(min(1.0, max(0.0, tw["sweep"]["cur"])) * (SWEEP_LV - 1)))
                 if anim["sweep_on"] else None)
        f = _frame("face", face_lv, sw_lv)
        sh = _frame("shadow", sh_lv)
        if f is not None:
            canvas.itemconfigure(items["face"], image=f)
        if sh is not None:
            canvas.itemconfigure(items["shadow"], image=sh)
        canvas.coords(items["face"], PADX, PADY + lift)
        tid = getattr(canvas, "text_id", None)
        if tid is not None:
            if getattr(canvas, "sym_id", None):
                # 拆成了「图标 + 文字」两项：横坐标保持 draw_content 排好的，只改纵坐标
                for _i, _dy in ((canvas.sym_id, -getattr(canvas, "_sym_dy", 0)), (tid, 0)):
                    _x = canvas.coords(_i)[0]
                    canvas.coords(_i, _x, height // 2 + lift + _dy)
            else:
                canvas.coords(tid, width // 2, height // 2 + lift)
        if getattr(canvas, "icon_id", None):
            canvas.coords(canvas.icon_id, width // 2, height // 2 + lift)

    def _start(name, dst, dur, ease=None):
        t = tw[name]
        t["a"] = t["cur"]
        t["b"] = float(dst)
        t["t0"] = time.perf_counter()
        t["dur"] = max(0.001, float(dur))
        t["ease"] = ease
        t["done"] = False
        if name == "sweep":
            anim["sweep_on"] = True      # 必须在这里置位：_tick 里"扫光结束"会把它清掉
        _tick()                          # 立刻出第一帧（不等下一个定时器）
        _ensure_loop()

    def _ensure_loop():
        """还有没跑完的补间就确保 FrameLoop 在跑；一条循环管全部补间，不会叠出多条自链。

        用 FrameLoop 而不是 after(15)：Windows 上 after 被 15.6ms 粒度卡在约 64fps，
        240Hz 屏上悬停动画只有 66 次/秒（实测）；FrameLoop 跟随刷新率排帧，并在动画
        期间 hold() 定时器精度，结束时自动 release()。
        """
        if any(not t["done"] for t in tw.values()):
            loop = anim.get("loop")
            if loop is None:
                loop = anim["loop"] = _FrameLoop(canvas, _loop_step)
            if not loop.running():
                loop.start()

    def _loop_step():
        """FrameLoop 每帧回调：推进补间并重画；全部补间做完返回 False 让循环停下。"""
        return _tick()

    def _tick():
        now = time.perf_counter()
        busy = False
        for t in tw.values():
            if t["done"]:
                continue
            k = min(1.0, (now - t["t0"]) / t["dur"])
            t["cur"] = t["a"] + (t["b"] - t["a"]) * (t["ease"] or (lambda x: x))(k)
            if k >= 1.0:
                t["done"] = True
                t["cur"] = t["b"]
            else:
                busy = True
        if tw["sweep"]["done"]:
            anim["sweep_on"] = False
        _render()
        return busy

    # ---- 没有 Pillow 时的退路：整块换图（旧行为） ----
    tween = {"seq": [], "i": 0, "job": None}

    def _tween_seq():
        if tween["seq"] or not use_img:
            return tween["seq"]
        try:
            c0, c1 = state["colors"]
            h0, h1 = state["hover"]
            steps = 4
            seq = []
            for k in range(steps + 1):
                t = k / steps
                pair = (_mix_color(c0, h0, t), _mix_color(c1, h1, t))
                got = _rounded_gradient(width, height, pair, hover_pair(pair),
                                        radius, parent)
                seq.append(_PILImageTk.PhotoImage(got["normal"]))
            tween["seq"] = seq
        except Exception:
            tween["seq"] = []
        return tween["seq"]

    def _show_frame(i):
        seq = tween["seq"]
        if not seq or bg_id["id"] is None:
            return
        try:
            canvas.itemconfigure(bg_id["id"],
                                 image=seq[max(0, min(len(seq) - 1, i))])
        except Exception:
            pass

    def animate_bg(hover):
        if use_img:
            return                       # 有 Pillow：走上面的灵动动画（浮起+扫光）
        draw_bg(bool(hover))             # 没有 Pillow：退回整块换图
        return
        seq = _tween_seq()
        if not seq:
            draw_bg(bool(hover))             # 没有 Pillow 或生成失败：退回瞬时切换
            return
        if tween["job"] is not None:
            try:
                canvas.after_cancel(tween["job"])
            except Exception:
                pass
            tween["job"] = None
        if bg_id["id"] is None:
            draw_bg(False)
        target = len(seq) - 1 if hover else 0

        def step():
            cur = tween["i"]
            if cur == target:
                tween["job"] = None
                return
            tween["i"] = cur + (1 if target > cur else -1)
            _show_frame(tween["i"])
            try:
                tween["job"] = canvas.after(16, step)
            except Exception:
                tween["job"] = None
        try:
            tween["job"] = canvas.after(1, step)
        except Exception:
            tween["job"] = None

    def set_gradient(c0, c1, h0=None, h1=None):
        """热切换渐变配色（用于溢出提示等）。没给悬停色就按新基色重算高亮。"""
        state["colors"] = (c0, c1)
        state["hover"] = (h0, h1) if (h0 and h1) else hover_pair((c0, c1))
        if use_img:
            _drop_frames()                   # 配色变了，帧图（含禁用色）作废重出
            _render()
        else:
            canvas._btn_photos = _photos()
            tween["seq"] = []                # 没有 Pillow：过渡帧作废（下次悬停重新生成）
            tween["i"] = 0
            draw_bg(False)
        draw_content()

    canvas.set_gradient = set_gradient

    def set_corner_bg(new_bg):
        """主题切换时同步画布底色：圆角是透明的，由 Tk 拿画布底色去混。

        必须用「父容器的真实底色」而不是主题里的 bg —— 按钮可能坐在 LabelFrame
        这类底色不同的容器上，用错了四角会露出一点别的颜色。
        """
        try:
            canvas.configure(bg=new_bg)
        except Exception:
            pass
        if flags.get("disabled"):          # 禁用面/字色取决于容器底色，换主题要重出
            state["fg"] = _disabled_fg()
            if use_img:
                _drop_frames()
                _render()
            draw_content()
    canvas.set_corner_bg = set_corner_bg

    # 支持像普通 Button 一样动态改 command / state
    cmd = {"fn": command}
    def set_command(fn):
        cmd["fn"] = fn
    canvas.set_command = set_command

    def set_text(new_text):
        """动态改按钮文字（替代 tk.Button 的 config(text=...)）。"""
        nonlocal width, face_size
        # 动态改文字也要过 tr()：按钮文字经常带状态（「正在扫描…」之类）
        new_text = i18n.tr(new_text).replace("️", "")     # 同上：去掉 U+FE0F
        state["text"] = new_text
        state["icon"] = None      # 回到文字模式
        # 宽度跟着文字重算：切语言后英文比中文长（或短），不重算就会出现
        # 「按钮还是中文时的长度、字被挤掉/两边留一大截」。
        try:
            需要 = max(44, _btn_text_width(new_text, font) + _BTN_TEXT_PAD)
            if int(需要) != int(width):
                width = int(需要)
                canvas.configure(width=width)
                face_size = (max(1, width - int(PADX * 2)), max(1, height - int(PADY * 2)))
                _drop_frames()  # Dynamic counters must resize the rounded face too.
        except Exception:
            pass
        draw_content()
    canvas.set_text = set_text

    def set_label(new_text):
        """只换按钮上的字（不重算宽度、不碰动画）。给"忙碌态"这类临时文案用，
        如 scan_btn 的「⏳ 扫描中…」「⏳ 解析中 (3/9)」。

        以前外部直接 `itemconfig(btn.text_id, text=...)`：图标拆成独立画布项之后，
        那样只改得到文字项，旧图标会留在原地，按钮上就有两个图标。统一走这里。
        """
        new_text = i18n.tr(new_text).replace("️", "")
        state["text"] = new_text
        if state.get("icon") is None:
            draw_content()
    canvas.set_label = set_label

    def get_text():
        """读当前按钮文字（`set_text` 的读回，方便状态切换后确认画的是什么）。"""
        return state["text"]
    # 切语言时按新语言重画（set_text 自己会过 tr，所以传原文即可）。
    # 只挂"有文字"的按钮：图标按钮（主题/设置那两颗）没有文字可翻，
    # 而 set_text 会把 icon 清成 None —— 一挂上去，切语言图标就没了。
    if (原文 or "").strip():
        i18n.注册自绘(canvas, lambda: canvas.set_text(原文))
    canvas.get_text = get_text

    def set_icon(pil_img):
        """把按钮内容换成一张居中的图标图（PIL Image）；传 None 回到文字。"""
        state["icon"] = pil_img
        draw_content()
    canvas.set_icon = set_icon

    flags = {"disabled": False}
    def state_get(key):
        return flags.get(key, False)
    canvas._base_colors = tuple(colors)
    canvas._base_hover = tuple(state["hover"])

    def set_state(new_state=None):
        """像 tk.Button 一样切 normal/disabled；禁用时整颗按钮变灰（对齐 Qt 版）。"""
        if new_state is None:
            return
        want = str(new_state).lower() == "disabled"
        if want == flags.get("disabled"):
            return
        flags["disabled"] = want
        canvas._btn_disabled = want          # 给测试/排查看的只读标记
        state["fg"] = _disabled_fg() if want else "#ffffff"
        if want:                          # 禁用时把动画收干净：不许停在"浮起/按下"的样子
            for name in ("hover", "press"):
                tw[name]["cur"] = 0.0
                tw[name]["done"] = True
            anim["sweep_on"] = False
        if use_img:
            _drop_frames()               # 灰面/彩色面都要重出
            _render()
        draw_content()
    canvas.state = set_state

    def on_enter(e):
        if not state_get("disabled"):
            if use_img:
                _start("hover", 1.0, 0.19, _ease_out_back)
                _start("sweep", 1.0, 0.34, _ease_out_cubic)   # 扫光每次进来重来一遍
            else:
                animate_bg(True)
            draw_content()
    def on_leave(e):
        if not state_get("disabled"):
            if use_img:
                _start("hover", 0.0, 0.15, _ease_out_cubic)
            else:
                animate_bg(False)
            draw_content()
    click_at = {"t": 0.0}

    def on_press(e):
        """按下：沉下去（Qt 版 90ms）。"""
        if not state_get("disabled"):
            if use_img:
                _start("press", 1.0, 0.09)
            else:
                try:
                    canvas.move("text", 0, 1)
                    canvas.move("icon", 0, 1)
                except Exception:
                    pass

    def on_release(e):
        """松手：200ms OutBack 弹回来（过冲就是这个"弹"）。"""
        if not state_get("disabled"):
            if use_img:
                _start("press", 0.0, 0.20, _ease_out_back)
            else:
                try:
                    canvas.move("text", 0, -1)
                    canvas.move("icon", 0, -1)
                except Exception:
                    pass

    def on_click(e):
        if state_get("disabled") or cmd["fn"] is None:
            return
        # 防连点/误双击：冷却期内忽略重复点击，避免一个按钮被连点触发多次重活
        now = time.time()
        if click_guard_ms and (now - click_at["t"]) * 1000 < click_guard_ms:
            return
        click_at["t"] = now
        if sfx:
            try:
                from utils import sfx as _sfx
                _sfx.play("press")
            except Exception:
                pass
        on_press(e)                      # 注意：<Button-1> 和 <ButtonPress-1> 是同一个
        cmd["fn"]()                      # 事件，绑两个会互相覆盖，所以下沉放这里

    if sfx_hover:
        def _悬停(_e=None):
            try:
                from utils import sfx as _sfx
                _sfx.play("hover")
            except Exception:
                pass
        try:
            canvas.bind("<Enter>", _悬停, add="+")
        except Exception:
            pass

    _ensure_items()
    if use_img:
        _render()
    else:
        draw_bg(False)
    draw_content()
    canvas.bind("<Enter>", on_enter)
    canvas.bind("<Leave>", on_leave)
    canvas.bind("<Button-1>", on_click)
    canvas.bind("<ButtonRelease-1>", on_release)
    return canvas

def center_window(win, w=None, h=None):
    """把窗口居中到屏幕。

    关键：必须在窗口仍然 withdraw 的时候调用，然后再 deiconify —— 否则会看到
    「先闪现在某个角落、再跳到屏幕中间」的瞬移。
    w/h 省略或无效时按窗口自身尺寸计算。
    """
    try:
        win.update_idletasks()
        if not w or w <= 1:
            w = win.winfo_width()
        if not h or h <= 1:
            h = win.winfo_height()
        if w <= 1:
            w = win.winfo_reqwidth()
        if h <= 1:
            h = win.winfo_reqheight()
        x = max(0, (win.winfo_screenwidth() - w) // 2)
        y = max(0, (win.winfo_screenheight() - h) // 2)
        win.geometry(f"{w}x{h}+{x}+{y}")
    except Exception:
        pass


def circular_reveal(win, cx, cy, on_switch=None, steps=30, interval=13, on_done=None,
                    duration_ms=None):
    """真·圆形揭示过渡：圆内是「新界面」，圆外是「旧界面」。

    Tk 既不能给窗口做圆形裁剪，画布也没有 alpha 合成，所以分成四步：
      1. 用 Pillow 把窗口当前画面截下来（这就是「旧界面」）
      2. 用一个无边框覆盖窗原样盖住 —— 此时用户察觉不到任何变化
      3. 在覆盖层底下真正切换主题
      4. 用 Windows 的 SetWindowRgn 在截图上挖一个不断扩大的「圆洞」，
         把下面的新界面一点点露出来
    cx/cy 是屏幕坐标。任何一步失败都会立刻执行切换，功能不受影响。
    """
    state = {"switched": False, "done": False, "ov": None}

    def do_switch():
        if not state["switched"]:
            state["switched"] = True
            if on_switch:
                try:
                    on_switch()
                except Exception:
                    pass

    def finish():
        if not state["done"]:
            state["done"] = True
            do_switch()          # 兜底：无论走哪条路径，主题都必须切过去
            if on_done:
                try:
                    on_done()
                except Exception:
                    pass

    try:
        import ctypes
        from PIL import ImageGrab, ImageTk

        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        # 64 位下句柄必须声明成指针，否则会被截断成 32 位
        user32.GetParent.restype = ctypes.c_void_p
        user32.GetParent.argtypes = [ctypes.c_void_p]
        user32.SetWindowRgn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool]
        gdi32.CreateRectRgn.restype = ctypes.c_void_p
        gdi32.CreateRectRgn.argtypes = [ctypes.c_int] * 4
        gdi32.CreateEllipticRgn.restype = ctypes.c_void_p
        gdi32.CreateEllipticRgn.argtypes = [ctypes.c_int] * 4
        gdi32.CombineRgn.restype = ctypes.c_int
        gdi32.CombineRgn.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                     ctypes.c_void_p, ctypes.c_int]
        gdi32.DeleteObject.argtypes = [ctypes.c_void_p]

        # 覆盖范围必须把已打开的子窗口也算进去：否则它们不会被截图遮住，
        # 主窗口还在做圆形揭示时它们就已经变成新主题了，看起来会不同步。
        wins = [win]
        try:
            for ch in win.winfo_children():
                if isinstance(ch, tk.Toplevel) and ch.winfo_ismapped():
                    wins.append(ch)
        except Exception:
            pass
        x0 = min(x.winfo_rootx() for x in wins)
        y0 = min(x.winfo_rooty() for x in wins)
        x1 = max(x.winfo_rootx() + x.winfo_width() for x in wins)
        y1 = max(x.winfo_rooty() + x.winfo_height() for x in wins)
        w, h = x1 - x0, y1 - y0
        if w <= 1 or h <= 1:
            finish()
            return None

        # 1) 截下旧界面
        shot = ImageGrab.grab(bbox=(x0, y0, x0 + w, y0 + h))
        photo = ImageTk.PhotoImage(shot)

        # 2) 覆盖层原样显示旧界面，所以下面的切换是「偷偷」发生的
        ov = tk.Toplevel(win)
        ov._is_theme_overlay = True      # 主题刷新时要跳过它（内容是一张截图）
        mark_overlay(ov)                 # 也是浮层：不标的话浮标在揭示期间停止抬升
        state["ov"] = ov
        ov.overrideredirect(True)
        ov.geometry(f"{w}x{h}+{x0}+{y0}")
        cv = tk.Canvas(ov, width=w, height=h, highlightthickness=0, bd=0)
        cv.pack()
        cv.create_image(0, 0, anchor="nw", image=photo)
        cv.image = photo              # 保住引用，否则图片被回收会变成空白
        try:
            ov.attributes("-topmost", True)
        except Exception:
            pass
        ov.update_idletasks()
        ov.deiconify()
        ov.update()

        # 3) 在覆盖层底下真正切换主题
        do_switch()
        ov.update()

        target = user32.GetParent(ctypes.c_void_p(ov.winfo_id())) or ov.winfo_id()
        px = min(max(0, cx - x0), w)
        py = min(max(0, cy - y0), h)
        # 半径要够大到让圆能盖住离圆心最远的那个角
        full_r = int(((max(px, w - px)) ** 2 + (max(py, h - py)) ** 2) ** 0.5) + 2

        def set_hole(r):
            """把覆盖层裁成「矩形 - 圆」，圆的位置就是露出来的新界面。"""
            box = gdi32.CreateRectRgn(0, 0, w, h)
            circ = gdi32.CreateEllipticRgn(int(px - r), int(py - r),
                                           int(px + r), int(py + r))
            if circ:
                gdi32.CombineRgn(ctypes.c_void_p(box), ctypes.c_void_p(box),
                                 ctypes.c_void_p(circ), 4)      # RGN_DIFF
                gdi32.DeleteObject(ctypes.c_void_p(circ))       # 未被系统接管，自己删
            if box:
                # box 交给系统后不能再删
                user32.SetWindowRgn(ctypes.c_void_p(target), ctypes.c_void_p(box), True)

        set_hole(0)
        # ⚠ 必须按**真实时间**推进，不能按帧数。实测每帧的活（set_hole 里 3 次 GDI 区域运算
        # + SetWindowRgn 强制重绘整块新露出的界面）要 5~20ms，越到后面面积越大越慢；
        # 老的"30 次 after(13)"在真机上被拖成 **600ms 且间隔从 17ms 抖到 30ms** —— 又慢又不匀。
        # 现在总时长固定（默认沿用 steps×interval=390ms），帧多帧少都不影响观感。
        总时长 = float(duration_ms if duration_ms else max(120, steps * interval))
        t0 = time.perf_counter()

        def tick():
            k = min(1.0, (time.perf_counter() - t0) * 1000.0 / 总时长)
            eased = 1 - (1 - k) ** 3        # ease-out：先快后慢，收尾更自然
            set_hole(int(full_r * eased))
            if k < 1.0:
                余 = 总时长 * (1.0 - k)
                ov.after(max(1, int(min(interval, 余))), tick)
            else:
                try:
                    ov.destroy()
                except Exception:
                    pass
                finish()

        # 兜底：动画链万一断掉（after 排不上、异常吞在别处），这块覆盖层就会**永远**盖着
        # 旧主题的截图 —— 用户看到的正是"整个窗口灰/暗了一层，怎么点都不恢复"。
        # 所以到点无条件销毁一次（幂等）。
        def _兜底销毁():
            try:
                ov.destroy()
            except Exception:
                pass
            finish()

        try:
            ov.after(int(总时长) + 1500, _兜底销毁)
        except Exception:
            pass

        ov.after(interval, tick)
        return ov
    except Exception:
        ov = state.get("ov")
        if ov is not None:
            try:
                ov.destroy()
            except Exception:
                pass
        finish()
        return None


def clear_layered_style(win):
    """摘掉窗口的 WS_EX_LAYERED 样式。

    Tk 只要用过一次 -alpha，这个样式就一直留在窗口上；而 **Windows 对 layered
    窗口会跳过系统的隐藏/显示过渡动画**——实测 withdraw() 之后窗口直接消失，
    连同为普通窗口时那段约 190ms 的淡出都没有。
    等淡入结束、窗口已经完全不透明时把它摘掉，窗口就恢复成普通窗口的行为，
    关闭时系统那段动画才会回来。摘掉时窗口是 alpha=1.0，所以视觉上没有变化。
    """
    try:
        import ctypes
        user32 = ctypes.windll.user32
        user32.GetParent.restype = ctypes.c_void_p
        user32.GetParent.argtypes = [ctypes.c_void_p]
        user32.GetWindowLongW.restype = ctypes.c_long
        user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.SetWindowLongW.restype = ctypes.c_long
        user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                          ctypes.c_long]
        hwnd = user32.GetParent(ctypes.c_void_p(win.winfo_id())) or win.winfo_id()
        GWL_EXSTYLE, WS_EX_LAYERED = -20, 0x00080000
        ex = user32.GetWindowLongW(ctypes.c_void_p(hwnd), GWL_EXSTYLE)
        if ex & WS_EX_LAYERED:
            user32.SetWindowLongW(ctypes.c_void_p(hwnd), GWL_EXSTYLE,
                                  ex & ~WS_EX_LAYERED)
        return True
    except Exception:
        return False


def _hwnd_of(win):
    """从 Tk 窗口 / Qt 窗口 / 纯 HWND 里取出**最外层** HWND。取不到返回 0。

    坑：Tk 的 `wm frame` 拿到的还是 Tk 自己包的一层窗口，`SetForegroundWindow`
    给它会"调用成功但前台窗口不变"（实测）。必须再往上取 `GetAncestor(GA_ROOT)`；
    Qt 的 `winId()` 本身就是顶层，多这一步也无害。
    """
    if not win:
        return 0
    hwnd = 0
    if isinstance(win, int):
        hwnd = win
    else:
        win_id = getattr(win, "winId", None)      # Qt：QWidget.winId() 就是顶层 HWND
        if callable(win_id):
            try:
                hwnd = int(win_id())
            except Exception:
                hwnd = 0
        if not hwnd:
            try:
                # 注意：`wm frame` 返回的是十六进制字符串（0x2020922），int() 要带 base
                hwnd = int(str(win.tk.call("wm", "frame", win._w)), 0)
            except Exception:
                hwnd = 0
        if not hwnd:
            try:
                hwnd = int(win.winfo_id())
            except Exception:
                return 0
    try:
        import ctypes
        顶 = int(ctypes.windll.user32.GetAncestor(int(hwnd), 2) or 0)   # GA_ROOT
        return 顶 or hwnd
    except Exception:
        return hwnd


def force_foreground(win_or_hwnd):
    """把窗口**真正**提到最前（Win32 级），不只是 Tk/Qt 那一层。

    为什么需要它：Windows 有"前台锁" —— 不是当前前台进程的窗口，系统会**忽略**
    `SetForegroundWindow`。Tk 的 `lift()+focus_force()`、Qt 的 `raise_()+activateWindow()`
    在这时候的表现就是"任务栏图标闪一下、窗口还压在别的窗口后面"（用户：重复打开窗口
    要能直接置顶；从托盘/第二个实例把主界面叫回来也是同一个问题）。

    三板斧（社区通行做法）：
      1) 最小化了先 `SW_RESTORE`（对最小化窗口 SetForegroundWindow 是无效的）；
      2) `SetForegroundWindow`；
      3) 临时 `HWND_TOPMOST` 再摘掉 —— 这一步能绕开前台锁。

    参数可以是 Tk 窗口、Qt 窗口，或者直接给 HWND。
    """
    try:
        import ctypes
        hwnd = _hwnd_of(win_or_hwnd)
        if not hwnd:
            return False
        u32 = ctypes.windll.user32
        SW_RESTORE, SW_SHOW = 9, 5
        HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
        SWP_NOSIZE, SWP_NOMOVE, SWP_SHOWWINDOW = 0x0001, 0x0002, 0x0040
        u32.ShowWindow(hwnd, SW_RESTORE if u32.IsIconic(hwnd) else SW_SHOW)
        u32.SetForegroundWindow(hwnd)
        u32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                         SWP_NOSIZE | SWP_NOMOVE | SWP_SHOWWINDOW)
        u32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE)
        return True
    except Exception:
        return False


def focus_window(win):
    """把焦点交给刚弹出的窗口，并把它提到最前。

    必须在 deiconify() 之后调用 —— 窗口还隐藏时抢焦点是无效的。
    """
    try:
        win.lift()
    except Exception:
        pass
    try:
        win.focus_force()
    except Exception:
        pass
    force_foreground(win)      # 上面两下在 Windows 前台锁下经常不够，见 force_foreground


def get_icon_path():
    """获取图标文件路径（支持开发环境和打包环境）"""
    import sys
    import os
    from pathlib import Path

    # 1. 打包后路径（sys._MEIPASS）
    if getattr(sys, 'frozen', False):
        base_path = sys._MEIPASS
        # 在打包后的临时目录根目录查找
        icon_path = os.path.join(base_path, "1.ico")
        if os.path.exists(icon_path):
            return icon_path

    # 2. 开发环境：从当前文件（utils/helpers.py）向上找两级
    current_dir = Path(__file__).parent  # utils/
    project_root = current_dir.parent     # 项目根目录
    icon_path = project_root / "1.ico"
    if icon_path.exists():
        return str(icon_path)

    # 3. 尝试当前工作目录
    icon_path = Path.cwd() / "1.ico"
    if icon_path.exists():
        return str(icon_path)

    # 4. 都没找到，返回 None
    return None

def show_window(win):
    """把「先藏起来构建」的窗口放出来：update_idletasks → deiconify → lift。

    Tk 的 Toplevel 一创建就是可见的。如果建完内容、算完位置再改 geometry，
    用户会先看到它出现在默认位置（左上/层叠），然后**跳到**中间 —— 这就是
    「窗口弹出居中有过渡异常」。正确顺序是：withdraw → 建内容 → 算位置 → show。
    窗口本身要自己先 withdraw()，这里只负责显示那一步。
    """
    try:
        win.update_idletasks()
    except Exception:
        pass
    try:
        win.deiconify()
    except Exception:
        pass
    try:
        win.lift()
    except Exception:
        pass


def set_window_icon(window, icon_path=None):
    """给窗口套上程序图标。

    第二个参数是**可选**的：以前只收 window，`ui/lang_picker.py` 按两个参数调，
    TypeError 被包在 try/except 里 → 语言选择框一直顶着 Tk 默认的羽毛图标。
    """
    icon_path = icon_path or get_icon_path()
    if icon_path:
        try:
            window.iconbitmap(icon_path)
            return True
        except Exception:
            pass
    # .ico 读不了时退一步：用 PNG 走 iconphoto（任务栏/标题栏都能吃到）
    try:
        from PIL import Image, ImageTk
        # 有 globals() 守卫:这个函数不存在时走下面的 PNG 回退,不会 NameError
        图 = get_icon_image() if "get_icon_image" in globals() else None  # noqa: F821
        if 图 is None:
            png = str(get_icon_path() or "").replace(".ico", ".png")
            from pathlib import Path as _P
            if _P(png).exists():
                图 = Image.open(png)
        if 图 is not None:
            window.iconphoto(True, ImageTk.PhotoImage(图))
            return True
    except Exception:
        pass
    return False


_圆角缓存 = {}
_圆角遮罩缓存 = {}


def _超采样选(宽, 高, 超采样):
    """大面积自动降到 2 倍。

    ⚠ 这是一处**真实的卡顿源**：设置窗口那些选项卡每张要画两次圆角矩形
    （底 + 描边），4 倍超采样下一张 900x46 的卡要 6.7ms，一组 4 张卡清缓存重画
    就是 95ms，换主题/首次布局会把所有组都重画一遍 —— 看门狗在现场抓到主线程
    卡在 _圆角矩形 里 1.36 秒。900px 宽、半径 10 的圆角，2 倍与 4 倍肉眼无差。
    """
    if 超采样 is not None:
        return int(超采样)
    # 小图（按钮/圆点/角标）保留 4 倍；卡片这种 900x46 的用 2 倍足够 ——
    # 半径 10px 的弧在 2 倍下是 20px，缩回来照样平滑，成本只有 1/4。
    return 4 if 宽 * 高 <= 20000 else 2


def _圆角矩形(尺寸, 半径, 填充色, 超采样=None):
    """出一张抗锯齿的圆角矩形图（带缓存；返回值是副本，调用方可以随便改）。

    PIL 的 rounded_rectangle 是硬边的（圆角处一格一格的），所以按超采样画完再用
    LANCZOS 缩回来 —— 渐变按钮那套自绘也是这么做的。
    """
    宽, 高 = max(1, int(尺寸[0])), max(1, int(尺寸[1]))
    S = _超采样选(宽, 高, 超采样)
    try:
        键 = (宽, 高, round(float(半径), 2),
             tuple(填充色) if isinstance(填充色, (tuple, list)) else str(填充色), S)
    except Exception:
        键 = None
    if 键 is not None:
        命中 = _圆角缓存.get(键)
        if 命中 is not None:
            return 命中.copy()
    大 = _PILImage.new("RGBA", (宽 * S, 高 * S), (0, 0, 0, 0))
    _PILDraw.Draw(大).rounded_rectangle(
        [0, 0, 宽 * S - 1, 高 * S - 1], radius=max(0.5, 半径 * S), fill=填充色)
    图 = 大.resize((宽, 高), _PILImage.LANCZOS)
    if 键 is not None:
        if len(_圆角缓存) > 120:
            _圆角缓存.clear()
        _圆角缓存[键] = 图
    return 图.copy()


def _圆角遮罩(尺寸, 半径, 超采样=None):
    """同上的抗锯齿圆角，但出一张 L 通道遮罩（给 putalpha 用），同样带缓存。"""
    宽, 高 = max(1, int(尺寸[0])), max(1, int(尺寸[1]))
    S = _超采样选(宽, 高, 超采样)
    键 = (宽, 高, round(float(半径), 2), S)
    命中 = _圆角遮罩缓存.get(键)
    if 命中 is not None:
        return 命中.copy()
    大 = _PILImage.new("L", (宽 * S, 高 * S), 0)
    _PILDraw.Draw(大).rounded_rectangle(
        [0, 0, 宽 * S - 1, 高 * S - 1], radius=max(0.5, 半径 * S), fill=255)
    图 = 大.resize((宽, 高), _PILImage.LANCZOS)
    if len(_圆角遮罩缓存) > 120:
        _圆角遮罩缓存.clear()
    _圆角遮罩缓存[键] = 图
    return 图.copy()


def _圆角描边(尺寸, 半径, 边色, 粗=1):
    """一张只有圆角描边的抗锯齿图（中间是透明的）。

    ⚠ 别用「实心圆角矩形 + paste 一张透明内孔」的写法掏中间：内孔那张图的
    **框外也是透明的**，不带遮罩的 paste 会把描边的四段圆弧一起写成透明，
    描边就在圆角处断开、直边和弧还错开几像素（用户报的「高亮边框异常」）。
    这里把内孔的 alpha 当遮罩去填透明：遮罩里 255 的地方才擦掉。
    """
    宽, 高 = max(1, int(尺寸[0])), max(1, int(尺寸[1]))
    粗 = max(1, int(粗))
    半径 = max(1, int(半径))
    图 = _圆角矩形((宽, 高), 半径, tuple(边色) + (255,))
    内 = _圆角矩形((max(1, 宽 - 2 * 粗), max(1, 高 - 2 * 粗)),
                  max(1, 半径 - 粗), (0, 0, 0, 255))
    图.paste((0, 0, 0, 0), (粗, 粗), 内.split()[3])
    return 图


class LiquidProgress(tk.Canvas):
    """一条"液态"进度条：从左往右填充，填充段上有一道柔光循环流过。

    和锁屏遮罩那条流动红边是同一个做法（PIL 出图 + canvas 贴图 + 每帧平移），只是这里
    还要按比例裁长度。内容不满一屏时整条填满、并且不再流动。
    """

    _BASE_SECONDS = 0.012   # Motion reference; refresh rate only controls sampling

    def __init__(self, parent, theme, height=6, **kw):
        try:
            bg = parent.cget("bg")
        except Exception:
            bg = theme.get("bg", "#f0f0f0")
        super().__init__(parent, height=height, highlightthickness=0, bd=0, bg=bg, **kw)
        self.theme = dict(theme)
        self._h = int(height)
        self._cw = 0
        self._fraction = 0.0        # 目标值（由调用方 set_fraction 决定）
        self._shown = 0.0           # 当前显示值：每帧朝目标缓动，条才不会一格一格跳
        self._flow = 0.0
        self._loop = anim.FrameLoop(self, self._tick)
        self._last_tick = 0.0
        self._photo = None
        self._track = None          # 底图（轨道）
        self._fill = None           # 填充段（渐变 + 圆角），按宽度缓存
        self._fill_w = 0
        self._light = None          # 柔光带
        self._mask = None           # 圆角遮罩（按填充宽度缓存）
        self._mask_w = 0
        # 先塞一张 1x1 的透明占位图：Tk 的 create_image 不带 image= 会报错
        self._photo = _PILImageTk.PhotoImage(_PILImage.new("RGBA", (1, 1), (0, 0, 0, 0)))
        self._img = self.create_image(0, 0, anchor="nw", image=self._photo)
        self.bind("<Configure>", lambda _e: self._rebuild())
        self.bind("<Map>", lambda _e: self._ensure_tick(), add="+")
        self.bind("<Unmap>", lambda _e: self.stop(), add="+")

    # ---------------------------------------------------------------- 对外
    def set_fraction(self, 比例):
        比例 = max(0.0, min(1.0, float(比例)))
        # 0.05% 才 ~0.23px（500px 的条）：阈值比这粗，条就会一格一格地跳
        if abs(比例 - self._fraction) < 0.0005:
            return
        self._fraction = 比例
        # 不要在这里直接 _render：进度是一簇一簇送进来的（扫描/迁移都是），
        # 当场画就是"一顿一跳"。留给 _tick 每帧朝目标缓动。
        if 比例 < self._shown:
            self._shown = 比例            # 往回退（重置/取消）时立刻跟上
        self._ensure_tick()

    def set_theme(self, theme):
        self.theme = dict(theme)
        try:
            self.configure(bg=theme.get("bg", "#f0f0f0"))
        except Exception:
            pass
        self._track = None
        self._fill = None
        self._light = None
        self._render()

    def stop(self):
        self._loop.stop()
        self._last_tick = 0.0

    # ---------------------------------------------------------------- 内部
    def _rgb(self, key, fallback):
        色 = self.theme.get(key, fallback)
        try:
            return tuple(int(色[i:i + 2], 16) for i in (1, 3, 5))
        except Exception:
            return (120, 120, 120)

    def _rebuild(self):
        宽 = max(2, int(self.winfo_width()))
        if 宽 == self._cw and self._track is not None:
            return
        self._cw = 宽
        self._track = None
        self._fill = None
        self._light = None
        self._render()

    def _track_img(self):
        if self._track is not None:
            return self._track
        self._track = _圆角矩形((self._cw, self._h), self._h / 2.0,
                                self._rgb("entry_bg", "#e8e8e8"))
        return self._track

    def _round_mask(self, 宽):
        """填充段的圆角遮罩（超采样 + LANCZOS 缩回来，边缘才不会有台阶）。"""
        if self._mask is not None and self._mask_w == 宽:
            return self._mask
        self._mask = _圆角遮罩((宽, self._h), self._h / 2.0)
        self._mask_w = 宽
        return self._mask

    def _fill_img(self, 宽):
        """填充段的底：横向渐变（左暗右亮）。**先不裁圆角** —— 高光要一起裁。"""
        if self._fill is not None and self._fill_w == 宽:
            return self._fill
        高 = self._h
        基色 = self.theme.get("card_sel_bar", "#2f7fd1")
        左色 = _shade(基色, -22)
        右色 = _shade(基色, 16)
        c0 = tuple(int(左色[i:i + 2], 16) for i in (1, 3, 5))
        c1 = tuple(int(右色[i:i + 2], 16) for i in (1, 3, 5))
        # Pillow resamples the two endpoints in C; do not loop over every
        # column in Python while progress is changing during a scroll.
        渐变 = _PILImage.new("RGB", (2, 1))
        渐变.putdata([c0, c1])
        self._fill = 渐变.resize((宽, 高), _PILImage.Resampling.BILINEAR,
                               box=(0.5, 0, 1.5, 1)).convert("RGBA")
        self._fill_w = 宽
        return self._fill

    def _light_img(self):
        if self._light is not None:
            return self._light
        高 = self._h
        光宽 = max(40, int(self._cw * 0.38))
        图 = _PILImage.new("RGBA", (光宽, 高), (255, 255, 255, 0))
        px = 图.load()
        for x in range(光宽):
            透明度 = int(115 * (1.0 - abs(x / max(1, 光宽 - 1) * 2.0 - 1.0)))
            for y in range(高):
                px[x, y] = (255, 255, 255, 透明度)
        self._light = 图
        return 图

    def _render(self):
        if self._cw <= 2 or self._h <= 0:
            return
        帧 = self._track_img().copy()
        if self._shown > 0.002:
            宽 = max(self._h, int(self._cw * self._shown))
            条 = self._fill_img(宽).copy()
            光 = self._light_img()
            光宽 = 光.width
            x = int(-光宽 + (宽 + 光宽) * self._flow)
            左, 右 = max(0, x), min(宽, x + 光宽)
            if 右 > 左:                 # 高光先贴，再和填充一起裁圆角（这样两端不会露方角）
                条.alpha_composite(光.crop((左 - x, 0, 右 - x, self._h)), (左, 0))
            条.putalpha(self._round_mask(宽))
            帧.alpha_composite(条, (0, 0))
        try:
            self._photo = _PILImageTk.PhotoImage(帧)
            self.itemconfig(self._img, image=self._photo)
        except Exception:
            pass

    def _ensure_tick(self):
        if not self.winfo_ismapped():
            return
        if not self._loop.running():
            self._last_tick = time.perf_counter()
            self._loop.start()

    def _advance(self, elapsed):
        elapsed = max(0.0, min(0.1, elapsed))
        self._flow = (self._flow + 0.018 * elapsed / self._BASE_SECONDS) % 1.0
        difference = self._fraction - self._shown
        if abs(difference) > 0.0005:
            factor = 1.0 - 0.78 ** (elapsed / self._BASE_SECONDS)
            self._shown += difference * factor
        if abs(self._fraction - self._shown) <= 0.0005:
            self._shown = self._fraction

    def _tick(self):
        if not self.winfo_exists() or not self.winfo_ismapped():
            return False
        now = time.perf_counter()
        self._advance(now - self._last_tick)
        self._last_tick = now
        self._render()
        # Tk paints at idle. Calling update_idletasks here re-enters unrelated
        # layout/paint callbacks and interrupts other animations on the window.
        return (0.0 < self._shown < 0.999
                or abs(self._fraction - self._shown) > 0.0005)


def bind_text_scroll(text_widget, on_view):
    """让文本框的内容/滚动变化都通知外面 —— on_view(比例) 收到 0..1。

    原来是把 Tk 的 first/last 直接转出去、由进度条自己算，但那样在**控件还没映射**
    时（比如另外两个清单还在别的页签里）yview 会给出一串没意义的值，
    算出来就是"空"。所以这里自己算好比例：

      · 一条内容都没有   → 0.0（空清单的进度条就该是空的）
      · 内容不满一屏     → 1.0（屏幕上摆着的就是全部）—— 按 `-height` 配置行数判断，
                            不依赖窗口是否已经布局
      · 真能滚           → 按 yview 位置算

    另外挂三个触发点：`yscrollcommand`（滚了）、`<<Modified>>`（内容变了 —— 空框里
    粘进几行时 yview 一直是 (0,1)，Tk 不会调 yscrollcommand）、`<Map>`（切到这一页时
    重新算一次，隐藏期间算出来的比例不作数）。
    """
    try:
        原 = text_widget.cget("yscrollcommand")
    except Exception:
        原 = ""

    def 是空的():
        try:
            return text_widget.index("end-1c") == "1.0"
        except Exception:
            return False

    def 总行数():
        try:
            return int(str(text_widget.index("end-1c")).split(".")[0])
        except Exception:
            return 1

    def 能显示的行数():
        try:
            return max(1, int(float(text_widget.cget("height"))))
        except Exception:
            return 1

    def 比例():
        if 是空的():
            return 0.0
        if 总行数() <= 能显示的行数():
            return 1.0
        try:
            first, last = text_widget.yview()
        except Exception:
            return 1.0
        区间 = float(last) - float(first)
        if 区间 >= 0.999:
            return 1.0
        return float(first) / max(1e-6, 1.0 - 区间)

    def 同步(*_a):
        try:
            on_view(比例())
        except Exception:
            pass

    def 包装(first, last):
        if 原:
            try:
                text_widget.tk.call(原, first, last)
            except Exception:
                pass
        同步()

    def 内容变了(_e=None):
        try:
            text_widget.edit_modified(False)
        except Exception:
            pass
        同步()

    try:
        text_widget.configure(yscrollcommand=包装)
        text_widget.bind("<<Modified>>", 内容变了, add="+")
        text_widget.bind("<Map>", 内容变了, add="+")
        同步()                          # 先按当前内容同步一次，别停在初始状态
    except Exception as e:
        trace_exc("helpers", e)


def _parent_bg(widget, theme):
    """取父容器的真实底色（拿不到就用主题底色）—— 数据文字要坐在正确的底上。"""
    try:
        bg = widget.master.cget("bg")
        if bg and not str(bg).startswith("System"):
            return bg
    except Exception:
        pass
    return (theme or {}).get("bg", "#f0f0f0")


def data_color(theme, key="data_fg"):
    """数据文本的颜色：主题里没定义就退回正文色。"""
    theme = theme or {}
    return theme.get(key) or theme.get("fg", "#000000")


def data_label(parent, theme, text="", key="data_fg", font=None, **kw):
    """显示"数据"的标签（路径 / 数字 / 标识符）。

    颜色由 key 决定、跟着主题走（`apply_theme_to_widget_tree` 认 `_data_key`），
    所以不需要在窗口的 apply_theme 里单独刷一遍。
    """
    lb = tk.Label(parent, text=text, bg=_parent_bg(parent, theme),
                  fg=data_color(theme, key), font=font, **kw)
    lb._data_key = key
    return lb


class DataText(tk.Frame):
    """一行文本，按「说明 / 数据」分段着色：说明用弱色，数据用数据色。

    用法（片段 = (文字, 主题色键)）：

        d = DataText(parent, theme, [("本地分类缓存：", "muted_fg"),
                                     ("12", "data_num_fg"),
                                     (" 条", "muted_fg")])
        d.pack(anchor="w")
        d.set(1, "37")          # 数字变了只改这一段

    主题切换不用管：每个片段标签带 `_data_key`，切主题时会被统一刷新。
    """

    def __init__(self, parent, theme, parts=(), font=None, **kw):
        bg = kw.pop("bg", None) or _parent_bg(parent, theme)
        super().__init__(parent, bg=bg, **kw)
        self._theme = dict(theme or {})
        self._font = font
        self._labels = []
        for text, key in parts:
            lb = data_label(self, self._theme, text, key, font=font)
            lb.pack(side="left")
            self._labels.append(lb)

    def set(self, index, text):
        """改第 index 段文字（越界/控件已销毁都安静忽略）。"""
        try:
            self._labels[index].config(text=text)
        except Exception:
            pass

    def part(self, index):
        """拿到某一段的 Label（需要交给 `_roll_counter` 这类只改单个 Label 的逻辑时）。"""
        try:
            return self._labels[index]
        except Exception:
            return None

    def set_all(self, parts):
        """整行重写：parts 长度可以和原来不同。"""
        try:
            while len(self._labels) < len(parts):
                text, key = parts[len(self._labels)]
                lb = data_label(self, self._theme, text, key, font=self._font)
                lb.pack(side="left")
                self._labels.append(lb)
            for i, (text, key) in enumerate(parts):
                self._labels[i]._data_key = key
                self._labels[i].config(text=text,
                                       fg=data_color(self._theme, key))
            for lb in self._labels[len(parts):]:
                lb.destroy()
            del self._labels[len(parts):]
        except Exception:
            pass

    def text(self):
        return "".join(lb.cget("text") for lb in self._labels)


class SwitchRow(tk.Canvas):
    """一行「开关 + 标题 + 说明」的开关控件，整条都能点。

    两种形态：
      · 整条卡片（默认）：圆角底 + 大开关 + 标题 + 副标题，适合独占一行的设置项；
      · 紧凑（compact=True）：只有小开关 + 一行文字，宽度自适应文字，用来替复选框。

    自绘（PIL 出图 + canvas 贴图）。要点：
    - 滑动约 130ms，**按真实时间插值**（Tk 的 after 说 10ms 实际常是 12~15ms，按帧数会飘）；
    - 静态图（卡片底、轨道、滑块）全部缓存，动画每帧只做合成 + 贴图；
    - 圆角与圆形一律 4 倍超采样（直接画圆的话边上是锯齿的）；
    - 可点性靠手型光标提示，不做悬停高亮。

    用法：
        row = SwitchRow(parent, theme, "主界面编辑", "直接改动清单文字 · 谨慎使用",
                        command=on_toggle)
        row.set(True)
    """

    _SW, _SH = 44, 22           # 开关轨道（卡片形态）
    _KNOB = 16
    _PAD_L = 12                 # 左边距
    _GAP = 12                   # 开关与文字之间
    _DURATION = 0.13            # 动画时长（秒）
    _WARN_LIGHT = "#e53935"     # 浅色主题下的警示红（比主题的 fail_fg 更艳）
    _WARN_DARK = "#ff6b6b"

    def __init__(self, parent, theme, title, desc="", command=None, height=None,
                 compact=False, accent=None, warn_desc=None, keep_state_when_disabled=False,
                 **kw):
        self._is_switch_row = True          # 给"点空白退出编辑"这类兜底逻辑认的标志
        try:
            bg = parent.cget("bg")
        except Exception:
            bg = theme.get("bg", "#f0f0f0")
        self._compact = bool(compact)
        # 禁用时仍显示开/关状态：开着就保持强调色、字也保持正常字色，只是点不动（鼠标不再是手型）。
        # 用在"迁移期间被锁住、但用户仍要看清当前是不是模拟运行/覆盖"的那种开关。
        # 默认 False：别的禁用开关（比如被镜像窗口锁住的"主界面编辑"）还是整条灰掉，
        # 那种灰是在告诉用户"这项现在不让你动、看说明里的原因"
        self._keep_state = bool(keep_state_when_disabled)
        if self._compact:                   # 紧凑形态：开关小一号、没有卡片底
            self._SW, self._SH, self._KNOB = 36, 18, 14
            self._PAD_L, self._GAP = 0, 8
            self._h = int(height or 26)
            self._font = ("微软雅黑", 10)
        else:
            self._h = int(height or 46)
            self._font = ("微软雅黑", 10, "bold")
        super().__init__(parent, height=self._h, highlightthickness=0, bd=0, bg=bg, **kw)
        self.theme = dict(theme)
        self._title = title
        self._desc = desc
        self._原标题, self._原说明 = str(title or ""), str(desc or "")

        def _重按语言():
            self._title = i18n.tr(self._原标题)
            self._desc = i18n.tr(self._原说明)
            # 文字是画布 item，_redraw 只管底图；必须再调 _layout_text 才会换字
            for 步 in ("_fit_width", "_redraw", "_layout_text"):
                方 = getattr(self, 步, None)
                if callable(方):
                    try:
                        方()
                    except Exception:
                        pass
        i18n.注册自绘(self, _重按语言)
        self._warn_desc = warn_desc or i18n.tr("⚠ 已开启")
        # 开着时的底色：紧凑形态（替代复选框的那些）统一用亮蓝 switch_on；
        # 卡片形态留给调用方按语义指定（主界面那个"编辑"开关是警示橙 edit_bg）
        self._accent = accent or ("switch_on" if self._compact else "edit_bg")
        self._command = command
        self._on = False
        self._enabled = True        # 禁用 = 灰掉 + 点不动（"现在不让改"）
        self._t = 0.0
        self._loop = anim.FrameLoop(self, lambda: False)
        self._cw = 0
        self._photo = None
        self._img = self.create_image(0, 0, anchor="nw")
        self._title_id = self.create_text(0, 0, anchor="w", tags="txt", font=self._font)
        self._desc_id = self.create_text(0, 0, anchor="w", tags="txt",
                                         font=("微软雅黑", 9))
        self._cache_clear()
        try:
            self.configure(cursor="hand2")      # 可点：手型提示，不做悬停高亮
        except Exception:
            pass
        self.bind("<Configure>", lambda _e: self._on_resize())
        self.bind("<Button-1>", lambda _e: self.toggle())
        if self._compact:
            self._fit_width()
        self._layout_text()

    # ---------------------------------------------------------------- 对外
    def get(self):
        return bool(self._on)

    def set(self, on, animate=False):
        on = bool(on)
        if on == self._on and self._t == (1.0 if on else 0.0):
            return
        self._on = on
        if animate:
            self._animate()
        else:
            self._loop.stop()
            self._t = 1.0 if on else 0.0
            self._redraw()
            self._layout_text()

    def toggle(self):
        if not self._enabled:
            return                      # 禁用期间点不动（比如"清单窗口开着时不让编辑"）
        self.set(not self._on, animate=True)
        if self._command is not None:
            try:
                self._command()
            except Exception as e:
                trace_exc("helpers", e)

    def get_enabled(self):
        return bool(self._enabled)

    def set_enabled(self, on):
        """可用 / 禁用。禁用时整条灰掉、鼠标不再是手型、点了没反应。

        用来表达"这项现在不让改"（主界面编辑在放大查看/模组差异开着时就是这样），
        说明文字由调用方通过 `set_text(desc=...)` 写清楚原因。
        构造时传了 `keep_state_when_disabled=True` 的开关例外：禁用后颜色不变（开着仍是强调色），
        只是点不动，用来让用户在锁定期间仍看得清当前状态。
        """
        on = bool(on)
        if on == self._enabled:
            return
        self._enabled = on
        self._cache_clear()             # 灰底/灰轨道要重新出图
        try:
            self.configure(cursor="hand2" if on else "")
        except Exception:
            pass
        self._redraw()
        self._layout_text()

    def set_theme(self, theme):
        self.theme = dict(theme)
        try:
            self.configure(bg=theme.get("bg", "#f0f0f0"))
        except Exception:
            pass
        self._cache_clear()
        self._redraw()
        self._layout_text()

    def set_text(self, title=None, desc=None):
        if title is not None:
            self._title = title
        if desc is not None:
            self._desc = desc
        if self._compact:
            self._fit_width()
        self._layout_text()

    # ---------------------------------------------------------------- 内部
    def _cache_clear(self):
        """主题/宽度变了就把出好的图丢掉重来。"""
        self._card_off = self._card_on = None
        self._track_off = self._track_on = None
        self._knob = None

    def _on_resize(self):
        self._cache_clear()
        self._redraw()
        self._layout_text()

    def _accent_rgb(self):
        return self._rgb(self.theme.get(self._accent, "#2f7fd1"))

    def _fit_width(self):
        """紧凑形态：宽度 = 开关 + 间距 + 文字宽，多一点余量。"""
        try:
            宽 = (self._PAD_L + self._SW + self._GAP
                  + tkfont.Font(font=self._font).measure(self._title) + 4)
            self.configure(width=宽)
            self._cache_clear()
        except Exception:
            pass

    def _warn_color(self):
        """警示语颜色：浅色主题用鲜红，深色主题用亮红 —— 都要够扎眼。"""
        try:
            if is_dark_theme(self.theme):
                return self._WARN_DARK
        except Exception:
            pass
        return self._WARN_LIGHT

    def _layout_text(self):
        """文字用画布文字（字体渲染比 PIL 好）；紧凑形态只有标题。"""
        灰 = self.theme.get("muted_fg", "#888")
        x = self._PAD_L + self._SW + self._GAP
        y = self._h / 2.0
        self.coords(self._title_id, x, y)
        self.itemconfig(self._title_id, text=self._title,
                        fill=self.theme.get("fg", "#222") if (self._enabled or self._keep_state) else 灰)
        self.coords(self._desc_id, x + self._text_width() + 14, y)
        开 = self._t > 0.5 and (self._enabled or self._keep_state)   # keep_state 的开关
        # 禁用时仍按"开着"画说明（不然锁定期间警示语会退回普通说明，和轨道颜色自相矛盾）
        self.itemconfig(
            self._desc_id,
            text=self._desc if not 开 else self._warn_desc,
            fill=(self._warn_color() if 开
                  else self.theme.get("muted_fg", "#888")))
        if self._compact:
            self.itemconfig(self._desc_id, text="")
        self.tag_raise("txt")

    def _text_width(self):
        try:
            b = self.bbox(self._title_id)
            return max(1, b[2] - b[0])
        except Exception:
            return tkfont.Font(font=self._font).measure(self._title)

    def _animate(self):
        self._loop.stop()
        target = 1.0 if self._on else 0.0
        origin = self._t
        started = time.perf_counter()

        def step():
            progress = min(1.0, (time.perf_counter() - started) / self._DURATION)
            self._t = origin + (target - origin) * (1.0 - (1.0 - progress) ** 3)
            self._redraw()
            if progress >= 1.0:
                self._t = target
                self._layout_text()
                return False
            return True

        self._loop.step = step
        self._loop.start()

    # ---- 出图（缓存） ----
    def _card_imgs(self):
        if self._card_off is None:
            高 = max(8, self._h - 6)
            底 = self._rgb(self.theme.get("entry_bg", "#efefef"))
            if not self._enabled:
                # 禁用：底色往中性灰压一点，也不再染强调色（"现在不让你改"）
                底 = tuple(int(c * 0.94 + 128 * 0.06) for c in 底)
            self._card_off = _圆角矩形((self._cw, 高), 10, 底)
            self._card_on = _圆角矩形((self._cw, 高), 10,
                                      self._accent_rgb() if self._enabled else 底)
        return self._card_off, self._card_on

    def _track_imgs(self):
        if self._track_off is None:
            灰 = self._rgb(self.theme.get("muted_fg", "#9e9e9e"))
            self._track_off = _圆角矩形((self._SW, self._SH), self._SH / 2.0, 灰)
            self._track_on = _圆角矩形((self._SW, self._SH), self._SH / 2.0,
                                       self._accent_rgb() if (self._enabled or self._keep_state) else 灰)
        return self._track_off, self._track_on

    def _knob_img(self):
        if self._knob is None:
            # 圆形也走 _圆角矩形（半径=半边）—— 4 倍超采样，圆边才不会有锯齿
            self._knob = _圆角矩形((self._KNOB, self._KNOB), self._KNOB / 2.0,
                                   (255, 255, 255, 255))
        return self._knob

    def _redraw(self):
        self._cw = max(self._SW + 4, int(self.winfo_width()))
        高 = self._h
        帧 = _PILImage.new("RGBA", (self._cw, 高), (0, 0, 0, 0))
        if not self._compact:                  # 只有卡片形态才铺底
            off, on = self._card_imgs()
            卡片 = _PILImage.blend(off, on, max(0.0, min(1.0, 0.18 * self._t)))
            帧.alpha_composite(卡片, (0, 3))
        toff, ton = self._track_imgs()
        轨道 = _PILImage.blend(toff, ton, max(0.0, min(1.0, self._t)))
        ox, oy = self._PAD_L, int((高 - self._SH) / 2)
        帧.alpha_composite(轨道, (ox, oy))
        knob = self._knob_img()
        行 = ox + 3 + int((self._SW - 6 - self._KNOB) * self._t)
        ky = oy + (self._SH - self._KNOB) // 2
        帧.alpha_composite(knob, (行, ky))
        try:
            self._photo = _PILImageTk.PhotoImage(帧)
            self.itemconfig(self._img, image=self._photo)
        except Exception:
            pass
        self.tag_raise("txt")

    def _rgb(self, 色, 缺省="#888888"):
        try:
            return tuple(int(str(色)[i:i + 2], 16) for i in (1, 3, 5))
        except Exception:
            return tuple(int(缺省[i:i + 2], 16) for i in (1, 3, 5))


def _译分段(文本):
    """分段控件的文字：有词条就翻，没有就原样返回。"""
    try:
        from utils import i18n
        return i18n.tr(文本)
    except Exception:
        return 文本


class SegmentedControl(tk.Canvas):
    """分段选择：几个互斥选项排成一条，选中的那段用**滑动的高亮块**浮起来。

    用来替 `tk.Radiobutton`：那种小圆点 + 系统默认渲染（灰底、老式字重）跟这套 UI
    明显不是一路（用户看到"覆盖 / 跳过"那对单选，说"换个更现代化的"）。

    做法和 `SwitchRow` 完全一套：
    - PIL 出图（4 倍超采样，圆角是抗锯齿的）+ 静态图全缓存，动画每帧只挪位置；
    - 滑动按**真实时间**插值（130ms，OutCubic），Tk 的 after 说 10ms 实际常 12~15ms；
    - 文字用画布文字（字体渲染比 PIL 好），选中的那段换对比色；
    - 整条可点：鼠标落在哪段就选哪段；未选中的段悬停时给一层淡底，提示"这里能点"。

    用法：
        seg = SegmentedControl(parent, theme,
                               [("overwrite", "覆盖（先备份）"),
                                ("skip", "跳过（目标保持不动）")],
                               command=lambda v: ...)
        seg.set("skip")      # 不带动画地摆到某段
        seg.get()            # -> "skip"
    """

    _DURATION = 0.13            # 滑动时长（秒）
    PAD_X = 15                  # 每段左右内边距
    INSET = 2                   # 高亮块离轨道边的距离

    def __init__(self, parent, theme, options, command=None, value=None,
                 font=("微软雅黑", 9), height=28, **kw):
        self._is_segmented = True           # 给"点空白"这类兜底逻辑认（同 SwitchRow）
        try:
            bg = parent.cget("bg")
        except Exception:
            bg = theme.get("bg", "#f0f0f0")
        super().__init__(parent, highlightthickness=0, bd=0, bg=bg,
                         height=int(height), **kw)
        self.theme = dict(theme)
        原始 = list(options or [])
        self._opts = [(str(o[0]), str(o[1])) for o in 原始]
        # 第三项是可选的图标种类（"cn"/"us"/"gb"）：Windows 上没法用 emoji 旗
        # （Segoe UI Emoji 会退化成 CN/US 两个字母），所以自己画（见 utils/flags.py）
        self._图标 = [str(o[2]) if len(o) > 2 and o[2] else "" for o in 原始]
        self._图标图 = []
        self._图标宽 = (20 if any(self._图标) else 0)
        self._command = command
        self._font = tkfont.Font(family=font[0], size=font[1],
                                 weight=(font[2] if len(font) > 2 else "normal"))
        self._h = int(height)
        self._enabled = True
        self._hover = -1
        self._loop = anim.FrameLoop(self, lambda: False)
        self._value = self._opts[0][0] if self._opts else None
        if value is not None and value in [v for v, _ in self._opts]:
            self._value = value
        self._t = float(self._index())      # 高亮块的"段位置"（滑动时是小数）
        # 每段等宽：取最长的那条文字 + 左右内边距（等宽比分宽看着整齐）
        段宽 = (max(self._font.measure(t) for _, t in self._opts) if self._opts
               else self._font.measure("选项"))
        self._seg_w = int(段宽 + self._图标宽 + self.PAD_X * 2)
        self._total_w = self._seg_w * len(self._opts) + self.INSET * 2
        try:
            self.configure(width=self._total_w)
        except Exception:
            pass
        self._cache_clear()
        self._img = self.create_image(0, 0, anchor="nw")            # 轨道
        self._hover_id = self.create_image(0, 0, anchor="nw", state="hidden")
        self._pill_id = self.create_image(0, 0, anchor="nw")        # 选中高亮
        # 存中文原文、画的时候现翻：切语言时 refresh_language() 能重算文字与段宽
        self._原文 = [文本 for _, 文本 in self._opts]
        self._texts = [
            self.create_text(0, 0, text=_译分段(原文), font=self._font, anchor="center")
            for 原文 in self._原文]
        self._图标项 = []
        if self._图标宽:
            try:
                from PIL import ImageTk as _ImageTk
                from utils.flags import 国旗图
                for 种 in self._图标:
                    if not 种:
                        self._图标项.append(None)
                        self._图标图.append(None)
                        continue
                    photo = _ImageTk.PhotoImage(国旗图(种))
                    self._图标图.append(photo)
                    self._图标项.append(
                        self.create_image(0, 0, image=photo, anchor="center"))
            except Exception:
                self._图标项 = [None] * len(self._原文)
        try:
            from utils import i18n as _i18n
            _i18n.注册自绘(self, self.refresh_language)
        except Exception:
            pass
        self.bind("<Button-1>", self._on_click)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        try:
            self.configure(cursor="hand2")
        except Exception:
            pass
        self._redraw()

    # ---------------------------------------------------------------- 对外
    def get(self):
        return self._value

    def values(self):
        return [v for v, _ in self._opts]

    def labels(self):
        return [t for _, t in self._opts]

    def refresh_language(self):
        """切语言后重算文字与段宽（英文比中文长，宽度得跟着变）。"""
        段宽 = (max(self._font.measure(_译分段(t)) for t in self._原文) if self._原文
               else self._font.measure("选项"))
        self._seg_w = int(段宽 + self._图标宽 + self.PAD_X * 2)
        self._total_w = self._seg_w * len(self._原文) + self.INSET * 2
        for i, 原文 in enumerate(self._原文):
            try:
                self.itemconfigure(self._texts[i], text=_译分段(原文))
            except Exception:
                pass
        try:
            self.configure(width=self._total_w)
        except Exception:
            pass
        self._cache_clear()
        self._redraw()

    def set(self, value, animate=True):
        """选中某一段（animate=False 直接摆过去，用于初始化/换主题）。"""
        if value not in [v for v, _ in self._opts]:
            return
        if value == self._value and abs(self._t - self._index()) < 0.001:
            return                      # 已经是它、而且已经停稳了
        self._value = value
        if animate and self.winfo_ismapped():
            self._animate()
        else:
            self._cancel()
            self._t = float(self._index())
            self._redraw()

    def get_enabled(self):
        return bool(self._enabled)

    def set_enabled(self, on):
        on = bool(on)
        if on == self._enabled:
            return
        self._enabled = on
        self._cache_clear()
        try:
            self.configure(cursor="hand2" if on else "")
        except Exception:
            pass
        self._redraw()

    def set_theme(self, theme):
        self.theme = dict(theme)
        try:
            self.configure(bg=theme.get("bg", "#f0f0f0"))
        except Exception:
            pass
        self._cache_clear()
        self._redraw()

    # ---------------------------------------------------------------- 绘制
    @staticmethod
    def _rgb(色, 缺省="#888888"):
        try:
            return tuple(int(str(色)[i:i + 2], 16) for i in (1, 3, 5))
        except Exception:
            return tuple(int(缺省[i:i + 2], 16) for i in (1, 3, 5))

    def _accent(self):
        th = self.theme
        return (th.get("card_sel_bar") or th.get("switch_on") or th.get("accent_bg")
                or "#2f7fd1")

    def _accent_fg(self):
        """选中段的文字色：底色亮就用深色字，暗就用白字（和药丸标签一个规则）。"""
        r, g, b = self._rgb(self._accent())
        return "#202020" if (0.299 * r + 0.587 * g + 0.114 * b) > 170 else "#ffffff"

    def _cache_clear(self):
        self._track_img = None
        self._pill_img = None
        self._hover_img = None

    def _geoms(self):
        """(轨道图, 高亮块图, 悬停底图)：都是圆角图，缓存住。"""
        高 = self._h
        if self._track_img is None:
            # 轨道不再用「灰药丸」：底色向 entry_bg 轻混，几乎是背景色的一层淡底，
            # 只把这一组圈出来，不抢选中块的注意力（用户反馈原来的灰块太扎眼）。
            边 = _mix_color(self.theme.get("bg", "#f0f0f0"),
                            self.theme.get("entry_bg", "#ffffff"), 0.60)
            self._track_img = _PILImageTk.PhotoImage(
                _圆角矩形((self._total_w, 高), 高 / 2.0, self._rgb(边)))
        if self._pill_img is None:
            块宽 = max(8, self._seg_w - self.INSET * 2)
            块高 = max(8, 高 - self.INSET * 2)
            填 = (self._rgb(self._accent()) if self._enabled
                  else self._rgb(self.theme.get("muted_fg", "#9e9e9e")))
            self._pill_img = _PILImageTk.PhotoImage(
                _圆角矩形((块宽, 块高), 块高 / 2.0, 填))
        if self._hover_img is None:
            块宽 = max(8, self._seg_w - self.INSET * 2)
            块高 = max(8, 高 - self.INSET * 2)
            底 = _mix_color(self.theme.get("entry_bg", "#ffffff"), self._accent(), 0.16)
            self._hover_img = _PILImageTk.PhotoImage(
                _圆角矩形((块宽, 块高), 块高 / 2.0, self._rgb(底)))
        return self._track_img, self._pill_img, self._hover_img

    def _seg_x(self, 位置):
        """第 `位置` 段（可以是小数）的高亮块左上角 x。"""
        return self.INSET + 位置 * self._seg_w + self.INSET

    def _redraw(self):
        if not self._opts:
            return
        轨道, 高亮, 悬停 = self._geoms()
        try:
            self.itemconfig(self._img, image=轨道)
        except Exception:
            return
        高亮y = (self._h - max(8, self._h - self.INSET * 2)) / 2.0
        self.coords(self._pill_id, int(round(self._seg_x(self._t))), 高亮y)
        self.itemconfig(self._pill_id, image=高亮)
        # 悬停层：只在"悬停的不是当前选中那段"时露出来
        if self._enabled and 0 <= self._hover < len(self._opts) \
                and self._hover != round(self._t):
            self.coords(self._hover_id, int(round(self._seg_x(self._hover))), 高亮y)
            self.itemconfig(self._hover_id, image=悬停, state="normal")
        else:
            self.itemconfig(self._hover_id, state="hidden")
        选中 = self._index()
        内宽 = max(8, self._seg_w - self.INSET * 2)
        for i, item in enumerate(self._texts):
            左 = self._seg_x(i) + self.PAD_X - self.INSET
            if self._图标宽:
                项 = self._图标项[i] if i < len(self._图标项) else None
                if 项 is not None:
                    self.coords(项, int(round(左 + 9)), self._h // 2)
                    self.tag_raise(项)
                # 文字改成左对齐、紧贴图标右侧：居中会和图标压在一起
                self.itemconfigure(item, anchor="w")
                self.coords(item, int(round(左 + self._图标宽)), self._h // 2)
            else:
                self.coords(item, int(round(self._seg_x(i) + 内宽 / 2.0)),
                            self._h // 2)
            if not self._enabled:
                色 = self.theme.get("muted_fg", "#888888")
            elif i == 选中:
                色 = self._accent_fg()
            else:
                色 = self.theme.get("fg", "#222222")
            self.itemconfig(item, fill=色)
        # 高亮块压在底图上面、文字最上面
        self.tag_raise(self._hover_id)
        self.tag_raise(self._pill_id)
        for 项 in getattr(self, "_图标项", []) or []:
            if 项 is not None:
                self.tag_raise(项)
        for item in self._texts:
            self.tag_raise(item)

    # ---------------------------------------------------------------- 内部
    def _index(self):
        for i, (v, _) in enumerate(self._opts):
            if v == self._value:
                return i
        return 0

    def _cancel(self):
        self._loop.stop()

    def _animate(self):
        self._loop.stop()
        target = float(self._index())
        origin = self._t
        started = time.perf_counter()

        def step():
            progress = min(1.0, (time.perf_counter() - started) / self._DURATION)
            self._t = origin + (target - origin) * (1.0 - (1.0 - progress) ** 3)
            self._redraw()
            if progress >= 1.0:
                self._t = target
                return False
            return True

        self._loop.step = step
        self._loop.start()

    def _hit(self, x):
        i = int((x - self.INSET) // max(1, self._seg_w))
        return i if 0 <= i < len(self._opts) else -1

    def _on_click(self, event):
        if not self._enabled:
            return
        i = self._hit(event.x)
        if i < 0:
            return
        新 = self._opts[i][0]
        if 新 == self._value:
            return
        self.set(新, animate=True)
        if self._command is not None:
            try:
                self._command(新)
            except Exception as e:
                trace_exc("helpers", e)

    def _on_motion(self, event):
        if not self._enabled:
            return
        i = self._hit(event.x)
        if i != self._hover:
            self._hover = i
            self._redraw()

    def _on_leave(self, _event):
        if self._hover != -1:
            self._hover = -1
            self._redraw()


class OptionCards(tk.Canvas):
    """一列「选择卡片」：一句话那么长的互斥选项用它（分段条塞不下整句话）。

    形态：一行一张卡，左边一个圆点 + 标题（可选副标题）。
    选中的那张：主色描边 + 实心主色圆点 + 主色标题；没选中的悬停给一层淡底。
    整卡可点。和 `SegmentedControl` / `SwitchRow` 是一套自绘语言（PIL 4 倍
    超采样 + 主题色 + 静态图缓存）。

    用法：
        cards = OptionCards(parent, theme, [("all", "迁移时锁定界面", "盖一层遮罩"),
                                           ("off", "不锁屏", "只禁用按钮")],
                            command=on_pick, value="all")
        cards.pack(fill="x")
    """

    PAD = 6                 # 卡片之间的竖直间距
    INSET = 2               # 圆点离卡片左边的距离
    DOT = 10                # 圆点直径（选中时里面填实心）
    GAP = 12                # 圆点与文字之间

    def __init__(self, parent, theme, options, command=None, value=None,
                 font=("微软雅黑", 9), note_font=("微软雅黑", 8), height=None,
                 **kw):
        self.theme = dict(theme)
        self._opts = []                     # [(值, 标题, 副标题)]
        for o in options:
            if len(o) >= 3:
                self._opts.append((o[0], str(o[1]), str(o[2] or "")))
            else:
                self._opts.append((o[0], str(o[1]), ""))
        self._command = command
        self._value = value if value is not None else (self._opts[0][0] if self._opts else None)
        self._font = font
        self._note_font = note_font
        try:
            bg = parent.cget("bg")
        except Exception:
            bg = self.theme.get("bg", "#f0f0f0")
        # 高度按内容算：每张卡 = 标题一行（有副标题再多一行）+ 内边距
        self._row_h = []
        for _值, 标题, 副 in self._opts:
            self._row_h.append(30 + (16 if 副 else 0))
        总高 = sum(self._row_h) + self.PAD * max(0, len(self._opts) - 1)
        self._cw = 0
        self._enabled = True
        self._hover = -1
        self._img = None
        self._texts = []
        self._cache = {}
        super().__init__(parent, bg=bg, highlightthickness=0, bd=0,
                         height=height or max(1, 总高), **kw)
        self._img = self.create_image(0, 0, anchor="nw")
        self._photo = None
        self._is_option_cards = True
        self.bind("<Configure>", self._on_configure)
        self.bind("<Button-1>", self._on_click)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self._redraw()

    # ---------------------------------------------------------------- 对外
    def get(self):
        return self._value

    def values(self):
        return [v for v, _t, _d in self._opts]

    def titles(self):
        return [t for _v, t, _d in self._opts]

    def set(self, value, animate=False):
        if value not in self.values() or value == self._value:
            return
        self._value = value
        self._redraw()

    def get_enabled(self):
        return self._enabled

    def set_enabled(self, on):
        self._enabled = bool(on)
        try:
            self.configure(cursor="hand2" if self._enabled else "")
        except Exception:
            pass
        self._cache_clear()
        self._redraw()

    def set_theme(self, theme):
        self.theme = dict(theme)
        try:
            self.configure(bg=theme.get("bg", "#f0f0f0"))
        except Exception:
            pass
        self._cache_clear()
        self._redraw()

    # ---------------------------------------------------------------- 内部
    @staticmethod
    def _rgb(色, 缺省="#888888"):
        try:
            return tuple(int(str(色)[i:i + 2], 16) for i in (1, 3, 5))
        except Exception:
            return tuple(int(缺省[i:i + 2], 16) for i in (1, 3, 5))

    def _accent(self):
        th = self.theme
        return (th.get("card_sel_bar") or th.get("switch_on") or th.get("accent_bg")
                or "#2f7fd1")

    def _cache_clear(self):
        self._cache = {}

    def _on_configure(self, event):
        if int(event.width) != self._cw:
            self._cw = int(event.width)
            self._cache_clear()
            self._redraw()

    def _hit(self, y):
        """y 命中第几张卡；-1 = 空白。"""
        上 = 0
        for i, 高 in enumerate(self._row_h):
            if 上 <= y < 上 + 高:
                return i
            上 += 高 + self.PAD
        return -1

    def _卡图(self, 索引, 选中):
        """一张卡片的底图（选中：主色描边 + 主色淡底；未选中：淡描边 + 悬浮淡底）。"""
        键 = (索引, bool(选中), self._cw, self._enabled)
        if 键 in self._cache:
            return self._cache[键]
        高 = self._row_h[索引]
        宽 = max(1, self._cw)
        底 = self._rgb(self.theme.get("entry_bg", "#ffffff"))
        画布底 = self._rgb(self.theme.get("bg", "#f0f0f0"))
        if 选中 and self._enabled:
            强调 = self._rgb(self._accent())
            底 = tuple(int(c * 0.86 + a * 0.14) for c, a in zip(底, 强调))
            边色 = 强调
        else:
            if 索引 == self._hover and self._enabled:
                底 = tuple(int(c * 0.95 + 128 * 0.05) for c in 底)
            # 未选中的卡也要看得出是"一张卡"：描边取"底色与画布底之间"的灰
            边色 = tuple(int((c + b) / 2.0) for c, b in zip(底, 画布底))
        # 圆角半径按行高取（原来是写死的 9）：卡片宽 800+ 而高只有 30 时，9px 的弧在
        # 整条长边旁边几乎看不出来，观感就是"方角"（用户报"高亮边框圆角化缺失"）。
        # 选中态再给 2px 描边，让"这是一张圆角卡片"一眼可读。
        半径 = max(10, min(16, int(round(高 * 0.45))))
        粗 = 2 if (选中 and self._enabled) else 1
        图 = _圆角矩形((宽, 高), 半径, 底)
        if 边色 != 底:
            图.alpha_composite(_圆角描边((宽, 高), 半径, 边色, 粗))
        self._cache[键] = 图
        return 图

    def _redraw(self):
        if self._cw <= 0:
            return
        try:
            底 = _PILImage.new("RGBA", (self._cw, max(1, self.winfo_height() or 1)),
                               self._rgb(self.theme.get("bg", "#f0f0f0")) + (255,))
        except Exception:
            return
        self.delete("all")
        # 注意：delete("all") 会把上一次那张图也删掉，所以这里必须**重建**图片条目
        # （拿旧 id 调 itemconfig 是静默无效的 —— 踩过：文字在、卡片底图全不见）。
        self._img = self.create_image(0, 0, anchor="nw")
        self._texts = []
        上 = 0
        强调 = self._accent()
        标题色 = self.theme.get("fg", "#000000")
        副色 = self.theme.get("muted_fg", "#888888")
        for i, (值, 标题, 副) in enumerate(self._opts):
            高 = self._row_h[i]
            选中 = (值 == self._value)
            底.alpha_composite(self._卡图(i, 选中), (0, 上))
            # 圆点：选中 = 实心主色；未选中 = 空心圈
            cx = self.INSET + 14
            cy = 上 + 15
            r = self.DOT / 2.0
            if 选中:
                底.alpha_composite(_圆角矩形((self.DOT, self.DOT), r, self._rgb(强调)), (int(cx - r), int(cy - r)))
            else:
                环 = _圆角描边((self.DOT, self.DOT), r,
                                self._rgb(self.theme.get("muted_fg", "#9e9e9e")), 2)
                底.alpha_composite(环, (int(cx - r), int(cy - r)))
            tx = self.INSET + self.GAP + 14
            self.create_text(tx, cy, anchor="w", text=标题,
                             fill=强调 if 选中 else 标题色, font=self._font)
            if 副:
                self.create_text(tx, cy + 15, anchor="w", text=副, fill=副色,
                                 font=self._note_font)
            上 += 高 + self.PAD
        self._photo = _PILImageTk.PhotoImage(底.convert("RGB"))
        self.itemconfig(self._img, image=self._photo)

    def _on_click(self, event):
        if not self._enabled:
            return
        i = self._hit(event.y)
        if i < 0:
            return
        新 = self._opts[i][0]
        if 新 == self._value:
            return
        self._value = 新
        self._redraw()
        if self._command:
            try:
                self._command(新)
            except Exception:
                pass

    def _on_motion(self, event):
        if not self._enabled:
            return
        i = self._hit(event.y)
        if i != self._hover:
            self._hover = i
            self._cache_clear()
            self._redraw()

    def _on_leave(self, _event):
        if self._hover != -1:
            self._hover = -1
            self._cache_clear()
            self._redraw()
