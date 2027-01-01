# -*- coding: utf-8 -*-
"""主窗口背景（静态图片 / GIF 动图 / 动态视频）。

背景叠加一层主题底色的纱，视频使用较淡的纱来保留画面亮度。挂法是把 Backdrop
当成 central widget 的**第一层子控件**:所有卡片(look.SectionFrame)都只画边线、
不填底色,输入框和日志框各有自己的半透明底色,所以背景会从卡片内部透出来,
文字和日志区仍然清楚。

为什么视频不用 QVideoWidget: 原生视频子窗口会压住上层所有 Qt 半透明卡片和文字。
QMediaPlayer + QVideoSink 将视频送到窗口底层。Windows 优先让 OpenGL 合成 YUV
纹理，其他环境或不支持的视频回退到 QImage。默认不挂 QAudioOutput,确保绝对静音。

为什么不改窗口的 paintEvent: central widget 与它下面的布局都是透明控件,
只要在最底下放一个自己画图的子控件,就能拿到同样的效果,而不用碰
window.py(那是 Qt 侧改动最频繁的文件之一)。

为什么不做整窗半透明: 窗口一旦是 layered,DWM 会跳过自己的弹出/关闭/最小化动画
(见 ui/qt_main/winstyle.py 的说明),所以只能在窗口内部自绘。
"""
from __future__ import annotations

import math
import os
import sys
import threading
import time
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from ui import qt_gpu
from utils import fx
from utils.config import load_raw_config, save_raw_config

#: 纱的浓度(0-255)。0 = 原图,255 = 完全是主题底色。55% 的图 + 45% 的底色,
#: 和四版效果图里被选中的 D 版一致。
VEIL_ALPHA = 120
VIDEO_VEIL_ALPHA = 40  # 约 16% 的主题底色，视频保留约 84% 的原色。

#: 面板自己那层「半透明底」的浓度(0-255)。0 = 面板完全消失,255 = 实色。
#: 实测 QSS 的 rgba() 在控件/它的 viewport 上是**分档**的(alpha 40/90/140/190/230
#: 取样各不相同),所以面板可以做得既透又不像「没画」—— 图能看见,字也压得住。
PANEL_ALPHA = 170

# 静态图片和动图沿用原日志底色。视频改用与清单相同的透明度，另算正文对比度。
_LOG_ALPHA_DARK = 230
_LOG_ALPHA_LIGHT = 246

#: 太大原图先缩到这个宽度再缓存,避免 8K 照片一张吃掉几百 MB
_MAX_SRC_W = 3840

#: 长边最多允许是窗口的几倍。整张图留着才能拖动取景,但不设上限的话，
#: 超高/超宽的原图按 cover 放大后会长出离谱的位图(见 _cover_crop)。
_MAX_OVERFLOW = 2.0

#: 圆角控件要不要让开预铺底色(见 grad_button._corner_color):只有在真的有图时才让开,
#: 纯色窗口上保持原来的行为,免得露出按钮灰。
_ACTIVE = False

#: 有图时要透出图的控件,按类扫 —— 不是按 objectName 写死白名单。
#: 只写死四个名字时,路径输入框、存档名、别处的文本框还是一片实心色,
#: 用户看到的就是「只改了执行日志区域」。它们的底色都来自 look.build_qss(不透明)。
#: QComboBox 故意不扫:它的下拉弹窗是独立窗口却继承样式表,扫了弹窗会透出桌面。
#: 面板不是「完全透明」:那样面板和留白一模一样,看着像没画控件。给它一层 rgba
#: 主题底色(浓度 PANEL_ALPHA),图透过来但被压暗,文字仍然清楚。
_GLASS_CLASSES = (
    "QLineEdit",
    "QTextEdit",
    "QPlainTextEdit",
    "QListWidget",
    "QTreeWidget",
)


def _iter_glass(win):
    """要变透明的控件。只收这个窗口自己的,弹窗/下拉里的不算。"""
    for name in _GLASS_CLASSES:
        cls = getattr(QtWidgets, name, None)
        if cls is None:
            continue
        try:
            found = win.findChildren(cls)
        except Exception:
            continue
        for wdg in found:
            try:
                if wdg.window() is not win:
                    continue
            except Exception:
                continue
            yield wdg

#: [(window, Backdrop, _Fitter)] —— 存强引用,否则 PySide 回收掉子控件
_INSTALLED = []

#: 支持的动态视频扩展名(小写,带点)
VIDEO_EXTS = frozenset({".mp4", ".webm", ".mov", ".mkv", ".avi", ".m4v"})

#: 可能是多帧动图的图片扩展名(单帧仍走静态 QPixmap 缓存)
ANIM_IMAGE_EXTS = frozenset({".gif", ".webp"})

_IMAGE_GLOB = "*.png *.jpg *.jpeg *.webp *.bmp *.gif"
_VIDEO_GLOB = "*.mp4 *.webm *.mov *.mkv *.avi *.m4v"
_FILTERS = (
    "图片与视频 (%s %s);;"
    "图片 (%s);;"
    "视频 (%s)" % (_IMAGE_GLOB, _VIDEO_GLOB, _IMAGE_GLOB, _VIDEO_GLOB)
)

#: 延迟加载 QtMultimedia(纯静态图/未装多媒体插件时不拖慢启动)
_MM_UNSET = object()
_MM_MOD = _MM_UNSET
_MEDIA_DLL_DIR = None
_FFMPEG_SILENCED = False
_SWS_UNSET = object()
_SWS_API = _SWS_UNSET


def _swscale_api():
    """加载 PySide6 自带的 swscale DLL 做零 GIL 争用的 YUV→RGB32(BGRA) 转换。

    PySide6 的 `QVideoFrame.toImage()` 在 C++ 绑定层**没有释放 Python GIL**，
    实测在后台线程每帧会冻结 UI 主线程 6~9ms（47ms 峰值），拖垮高刷平滑滚动与视频帧节奏。
    通过 `ctypes.CDLL` 调 PySide6 同目录自带的 `swscale*.dll` 会在调用期间自动释放 GIL，
    且直接输出 Windows 原生 `QImage.Format_RGB32`（BGRA），主线程绘制再快 2 倍。
    不支持的格式或环境自动回退 `frame.toImage()`。
    """
    global _SWS_API
    if _SWS_API is not _SWS_UNSET:
        return _SWS_API
    try:
        import ctypes
        import PySide6
        ps_dir = Path(PySide6.__file__).resolve().parent
        av_paths = sorted(ps_dir.glob("avutil*.dll"))
        sw_paths = sorted(ps_dir.glob("swscale*.dll"))
        if not av_paths or not sw_paths:
            _SWS_API = None
            return None
        avutil = ctypes.CDLL(str(av_paths[0]))
        sws = ctypes.CDLL(str(sw_paths[0]))
        avutil.av_get_pix_fmt.restype = ctypes.c_int
        avutil.av_get_pix_fmt.argtypes = [ctypes.c_char_p]
        sws.sws_getContext.restype = ctypes.c_void_p
        sws.sws_getContext.argtypes = [
            ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ]
        sws.sws_scale.restype = ctypes.c_int
        sws.sws_scale.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_int),
            ctypes.c_int, ctypes.c_int,
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_int),
        ]
        sws.sws_freeContext.argtypes = [ctypes.c_void_p]
        fmt_bgra = int(avutil.av_get_pix_fmt(b"bgra"))
        if fmt_bgra < 0:
            _SWS_API = None
            return None
        pix_map = {}
        for qt_name, ff_name in (
            ("Format_NV12", b"nv12"),
            ("Format_NV21", b"nv21"),
            ("Format_YUV420P", b"yuv420p"),
            ("Format_YV12", b"yuv420p"),
            ("Format_YUYV", b"yuyv422"),
            ("Format_UYVY", b"uyvy422"),
            ("Format_P010", b"p010le"),
        ):
            v = int(avutil.av_get_pix_fmt(ff_name))
            if v >= 0:
                pix_map[qt_name] = v
        _SWS_API = (ctypes, sws, fmt_bgra, pix_map)
    except Exception:
        _SWS_API = None
    return _SWS_API


class _SwsFrameConverter:
    """后台解码线程专用：用三缓冲 ctypes 缓冲区 + sws_scale 把 QVideoFrame 零 GIL 转成 QImage(RGB32)。"""

    _RING = 3

    def __init__(self, mm):
        self._mm = mm
        self._ctx = None
        self._key = None
        self._bufs = []
        self._ring_i = 0

    def close(self):
        api = _swscale_api()
        if self._ctx and api is not None:
            try:
                api[1].sws_freeContext(self._ctx)
            except Exception:
                pass
        self._ctx = None
        self._key = None
        self._bufs = []

    def convert(self, frame) -> QtGui.QImage:
        api = _swscale_api()
        if api is not None:
            try:
                img = self._convert_sws(frame, api)
                if img is not None and not img.isNull():
                    return img
            except Exception:
                pass
        return frame.toImage()

    def _convert_sws(self, frame, api):
        ctypes, sws, fmt_bgra, pix_map = api
        mm = self._mm
        pf = frame.pixelFormat()
        pf_name = getattr(pf, "name", "")
        src_ff = pix_map.get(pf_name)
        if src_ff is None:
            return None
        w = int(frame.width())
        h = int(frame.height())
        if w <= 0 or h <= 0:
            return None
        if not frame.map(mm.QVideoFrame.ReadOnly):
            return None
        try:
            key = (w, h, src_ff)
            if key != self._key or not self._ctx:
                self.close()
                # SWS_FAST_BILINEAR = 1（同分辨率只做色彩空间转换，质量一致且最快）
                ctx = sws.sws_getContext(w, h, src_ff, w, h, fmt_bgra, 1, None, None, None)
                if not ctx:
                    return None
                self._ctx = ctx
                self._key = key
                nbytes = w * h * 4
                self._bufs = [bytearray(nbytes) for _ in range(self._RING)]
                self._ring_i = 0

            planes = int(frame.planeCount())
            in_ptrs = (ctypes.c_void_p * 4)(0, 0, 0, 0)
            in_strides = (ctypes.c_int * 4)(0, 0, 0, 0)
            refs = []
            # YV12 在 Qt 里是 Y/V/U，FFmpeg yuv420p 是 Y/U/V，交换第 1/2 平面
            order = (0, 2, 1) if pf_name == "Format_YV12" and planes >= 3 else range(min(planes, 4))
            for dst_i, src_i in enumerate(order):
                mv = frame.bits(src_i)
                if mv is None or len(mv) == 0:
                    return None
                c_head = (ctypes.c_ubyte * 1).from_buffer(mv)
                refs.append((mv, c_head))
                in_ptrs[dst_i] = ctypes.addressof(c_head)
                in_strides[dst_i] = int(frame.bytesPerLine(src_i))

            buf = self._bufs[self._ring_i]
            self._ring_i = (self._ring_i + 1) % self._RING
            out_head = (ctypes.c_ubyte * 1).from_buffer(buf)
            out_ptrs = (ctypes.c_void_p * 4)(ctypes.addressof(out_head), 0, 0, 0)
            out_strides = (ctypes.c_int * 4)(w * 4, 0, 0, 0)

            # ctypes.CDLL 调用期间自动释放 Python GIL，绝不阻塞 UI 线程！
            sws.sws_scale(self._ctx, in_ptrs, in_strides, 0, h, out_ptrs, out_strides)
            # 零拷贝包成 Format_RGB32 QImage，并附带对 buf 的强引用防 GC
            im = QtGui.QImage(buf, w, h, w * 4, QtGui.QImage.Format_RGB32)
            im._backing_buf = buf
            return im
        finally:
            try:
                frame.unmap()
            except Exception:
                pass


def _silence_ffmpeg_logs():
    """关闭 QtMultimedia FFmpeg 后端往 stderr 打的探测/编码器诊断日志。

    PySide6 自带的 FFmpeg 插件加载视频时会往控制台刷 Input #0 / av1_mf /
    h264_mf 等非错误诊断信息，这些只是后端探测本机硬件能力，容易让人误以为报错。
    """
    global _FFMPEG_SILENCED
    if _FFMPEG_SILENCED:
        return
    _FFMPEG_SILENCED = True
    try:
        # 1) 静音 QtMultimedia 的 qt.multimedia.ffmpeg 日志（不覆盖用户自定义规则）
        cur = os.environ.get("QT_LOGGING_RULES", "").strip()
        rule = "qt.multimedia.ffmpeg*=false"
        if rule not in cur:
            os.environ["QT_LOGGING_RULES"] = (cur + ";" + rule) if cur else rule
        try:
            QtCore.QLoggingCategory.setFilterRules(os.environ["QT_LOGGING_RULES"])
        except Exception:
            pass
        # 2) 把 PySide6 目录下的 avutil DLL 日志级别降到 AV_LOG_QUIET (-8)
        import ctypes
        import PySide6
        ps_dir = Path(PySide6.__file__).resolve().parent
        for dll_path in sorted(ps_dir.glob("avutil*.dll")):
            try:
                dll = ctypes.CDLL(str(dll_path))
                fn = getattr(dll, "av_log_set_level", None)
                if fn is not None:
                    fn.argtypes = [ctypes.c_int]
                    fn(-8)  # AV_LOG_QUIET
                break
            except Exception:
                continue
    except Exception:
        pass


def _qt_multimedia():
    """返回 PySide6.QtMultimedia 模块;环境不支持时返回 None。"""
    global _MM_MOD, _MEDIA_DLL_DIR
    if _MM_MOD is _MM_UNSET:
        try:
            if os.name == "nt" and _MEDIA_DLL_DIR is None:
                # Qt 延迟加载 plugins/multimedia 下的插件，FFmpeg DLL 在 PySide6 根目录。
                # 保留目录句柄，直到后台播放器也加载完依赖。
                try:
                    _MEDIA_DLL_DIR = os.add_dll_directory(str(Path(QtCore.__file__).resolve().parent))
                except OSError:
                    pass  # 仍可使用系统媒体后端
            _silence_ffmpeg_logs()
            from PySide6 import QtMultimedia
            _MM_MOD = QtMultimedia
        except Exception:
            _MM_MOD = None
    return _MM_MOD


def has_multimedia() -> bool:
    """当前 Qt 环境是否支持视频动态壁纸(QtMultimedia 可用)。"""
    return _qt_multimedia() is not None


def is_video_path(path) -> bool:
    """路径扩展名是否为支持的视频格式。"""
    s = str(path or "").strip()
    if not s:
        return False
    return Path(s).suffix.lower() in VIDEO_EXTS


def can_load(path) -> bool:
    """判断路径能否作为主窗口背景加载(静态图 / 动图 / 动态视频)。"""
    s = str(path or "").strip()
    if not s or not os.path.isfile(s):
        return False
    if is_video_path(s):
        try:
            return has_multimedia() and os.path.getsize(s) > 0
        except OSError:
            return False
    try:
        if not QtGui.QPixmap(s).isNull():
            return True
    except Exception:
        pass
    # 某些特殊动图 QPixmap 读不出时再试一次 QMovie
    if Path(s).suffix.lower() in ANIM_IMAGE_EXTS:
        try:
            mv = QtGui.QMovie(s)
            return mv.isValid()
        except Exception:
            pass
    return False


def _cover_draw_rects(src_w, src_h, dst_w, dst_h, off_x, off_y):
    """计算 cover + _MAX_OVERFLOW 居中裁剪 + 取景偏移的 (src_rect, dst_rect)。

    供视频帧 / QMovie 动图在 paintEvent 里直接一步 drawImage,
    避免每帧在 CPU 上先 SmoothTransformation 缩放再拷贝一次。
    """
    src_w = float(src_w)
    src_h = float(src_h)
    dst_w = float(max(1, dst_w))
    dst_h = float(max(1, dst_h))
    if src_w <= 0 or src_h <= 0:
        return QtCore.QRectF(), QtCore.QRectF()

    # 1) 先按与 _cover_crop 一致的 _MAX_OVERFLOW 上限居中裁剪极端长宽比
    want = dst_w / dst_h
    have = src_w / src_h
    sx, sy, cw, ch = 0.0, 0.0, src_w, src_h
    if have > want * _MAX_OVERFLOW:
        cw = max(1.0, min(src_w, src_h * want * _MAX_OVERFLOW))
        sx = (src_w - cw) * 0.5
    elif have * _MAX_OVERFLOW < want:
        ch = max(1.0, min(src_h, src_w / want * _MAX_OVERFLOW))
        sy = (src_h - ch) * 0.5

    # 2) 按 cover 放大到完全盖住控件,再按取景百分比平移
    scale = max(dst_w / cw, dst_h / ch)
    draw_w = max(dst_w, cw * scale)
    draw_h = max(dst_h, ch * scale)
    over_w = max(0.0, draw_w - dst_w)
    over_h = max(0.0, draw_h - dst_h)
    fx_ratio = 0.5 + 0.5 * (float(off_x) / 100.0)
    fy_ratio = 0.5 + 0.5 * (float(off_y) / 100.0)
    src_rect = QtCore.QRectF(sx, sy, cw, ch)
    dst_rect = QtCore.QRectF(-over_w * fx_ratio, -over_h * fy_ratio, draw_w, draw_h)
    return src_rect, dst_rect


def is_active() -> bool:
    """当前是否真的有背景图(供自绘控件决定铺不铺底色)。"""
    return _ACTIVE


def gpu_video_for(win) -> bool:
    """仅检查当前窗口，避免另一个窗口的壁纸影响本窗口的绘制节奏。"""
    return any(w is win and bd._video_layer is not None for w, bd, _ in _INSTALLED)


def video_playing_for(win) -> bool:
    """只有实际播放的视频才需要其他动画让路，包括硬件不可用时的普通绘制。"""
    return any(w is win and bd.is_video() and bd.is_playing() for w, bd, _ in _INSTALLED)


def update_idle_decoration(widget):
    """失焦主窗的待机动画随本窗视频重绘，避免另起一次整窗交换。"""
    win = widget.window()
    for window, bd, _ in _INSTALLED:
        if window is win and bd.is_video() and bd.is_playing():
            bd._decorations.add(widget)
            if not bd._decoration_timer.isActive():
                bd._decoration_timer.start()
            return
    widget.update()


def is_active_for(win) -> bool:
    """这个窗口自己有没有背景图。

    自绘/快照类逻辑不要读全局 `is_active()`：它表示「任意窗口有图」，
    同进程里还有别的窗口(设置窗、大视图、测试里的替身)时会误判。
    """
    popup = getattr(win, "_popup_bg", None)
    if popup is not None:
        return popup.has_image()
    _prune()
    try:
        return any(bd.has_image() for w, bd, _f in _INSTALLED if w is win)
    except Exception:
        return False


def _prune():
    """摘掉已经销毁的窗口条目。

    `_INSTALLED` 存强引用是为了不让 PySide 回收子控件,但窗口销毁后条目还在:
    之后 `apply_to_all` / `set_offset_all` 会在已删除的 C++ 对象上调方法抛
    `RuntimeError`,而 `is_active()` 会一直停在 True,别的窗口的自绘控件跟着误判。
    """
    if not _INSTALLED:
        return
    try:
        import shiboken6
    except Exception:
        return
    alive = []
    for item in _INSTALLED:
        try:
            if shiboken6.isValid(item[0]) and shiboken6.isValid(item[1]):
                alive.append(item)
        except Exception:
            pass
    if len(alive) != len(_INSTALLED):
        global _ACTIVE
        _INSTALLED[:] = alive
        # 别调 _refresh_active():它第一步就是 _prune(),会递归。这里只需要把全局
        # 标志跟着对一次,自绘控件读的是它。
        _ACTIVE = any(bd.has_image() for _w, bd, _f in _INSTALLED)



def config_key() -> str:
    return "main_bg_image"


# 免安装版按版本更换缓存目录，配置只保存选择，播放时再定位本次运行的资源。
BUILTIN_VIDEO = "builtin:main.mp4"


def resolve_path(selection) -> str:
    if selection == BUILTIN_VIDEO:
        root = getattr(sys, "_MEIPASS", None)
        base = Path(root) if root else Path(__file__).resolve().parents[2]
        return str(base / "assets" / "backgrounds" / "main.mp4")
    return str(selection or "")


def current_path() -> str:
    return resolve_path(current_selection())


def current_selection() -> str:
    try:
        return str(load_raw_config().get(config_key()) or "")
    except Exception:
        return ""


def offset_key() -> str:
    """取景位置,和 main_bg_image 一样是两边共用的键(Tk 侧只负责保存时不丢)。"""
    return "main_bg_offset"


def _clamp_off(v):
    try:
        v = int(round(float(v)))
    except Exception:
        return 0
    return max(-100, min(100, v))


def current_offset():
    """图的位置 (-100..100, -100..100):0,0 = 居中;-100 = 露图的左/上边,100 = 右/下边。"""
    try:
        raw = load_raw_config().get(offset_key())
    except Exception:
        raw = None
    if isinstance(raw, (list, tuple)) and len(raw) >= 2:
        return _clamp_off(raw[0]), _clamp_off(raw[1])
    return 0, 0


def _cover_crop(pm, tw, th):
    """把源图按窗口比例裁到最多 `_MAX_OVERFLOW` 倍,再交给 cover 放大。

    不裁的话 cover 的长边没有上限:1080x12000 的手机长截图铺 1920x1080 会生成
    1920x21333(约 164MB);更瘦的竖条能到 GB 级,构造那一档时进程直接卡死。
    裁是**居中**裁的,取景滑块到不了原图最边缘 —— 极端长宽比下这个取舍值得。
    """
    w, h = pm.width(), pm.height()
    if w <= 0 or h <= 0:
        return pm
    want = tw / float(max(1, th))
    have = w / float(h)
    if have > want * _MAX_OVERFLOW:                  # 太宽:裁左右
        cw = max(1, min(w, int(round(h * want * _MAX_OVERFLOW))))
        return pm.copy((w - cw) // 2, 0, cw, h)
    if have * _MAX_OVERFLOW < want:                  # 太高:裁上下
        ch = max(1, min(h, int(round(w / want * _MAX_OVERFLOW))))
        return pm.copy(0, (h - ch) // 2, w, ch)
    return pm


# 只在 GUI 线程上由正在播放的壁纸持有。Windows 的定时器策略是进程级的。
_precise_videos = 0
_owns_timer_policy = False


def _respect_timer_resolution(enable: bool) -> bool:
    """让 Windows 11 在窗口失去前台时仍遵守已有的 timeBeginPeriod 请求。"""
    if os.name != "nt":
        return False
    import ctypes
    try:
        kernel = ctypes.WinDLL("kernel32")
        process = ctypes.c_void_p(-1)  # GetCurrentProcess() 伪句柄
        power_throttling = 4  # ProcessPowerThrottling
        ignore_timers = 0x4  # PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION
        # PROCESS_POWER_THROTTLING_STATE: Version, ControlMask, StateMask。
        state = (ctypes.c_uint32 * 3)(1, 0, 0)
        args = (process, power_throttling, ctypes.byref(state), ctypes.sizeof(state))
        if not kernel.GetProcessInformation(*args):
            return False
        # IGNORE 位在 ControlMask 中置位、StateMask 中清零才是“遵守精度请求”。
        # 不接管已有的显式策略，也不改执行速度等其他电源设置。
        if state[2] & ignore_timers or bool(state[1] & ignore_timers) == enable:
            return False
        if enable:
            state[1] |= ignore_timers
        else:
            state[1] &= ~ignore_timers
        return bool(kernel.SetProcessInformation(*args))
    except (AttributeError, OSError):
        return False  # 旧版 Windows 仍使用普通的 1ms 定时器请求。


class _VideoWorker(QtCore.QObject):
    """独立后台 QThread 里的双播放器无缝循环视频解码器。

    1) 后台映射视频平面交给 GPU，普通绘制路径在这里完成 RGB 转换；
    2) 双 QMediaPlayer 预热交叉接力循环：主播放器距片尾还剩 450ms 时提前唤醒已停在 0ms
       的副播放器解码首帧，并在最后 320ms 内与主播放器平滑交叉淡化（crossfade），
       彻底消除单播放器 seek 回 0 时的停顿和片尾→片头硬切不连贯感。
    """

    #: 提前唤醒副播放器预热的余量（ms）与交叉淡化时长（s）
    _PREHEAT_MS = 450
    _FADE_SEC = 0.32
    #: 短于这个时长的极短视频直接走单播放器 Infinite 循环
    _MIN_RELAY_MS = 1200

    frameReady = QtCore.Signal()
    failed = QtCore.Signal()
    _frameAvailable = QtCore.Signal(int)

    def __init__(self, mm):
        super().__init__()
        self._mm = mm
        self._players = []
        self._sinks = []
        self._active = 0
        self._preheating = False
        self._blend_t0 = 0.0
        self._lock = threading.Lock()
        self._latest = QtGui.QImage()
        self._last_base = QtGui.QImage()
        self._last_blend = QtGui.QImage()
        self._blend_img = QtGui.QImage()
        self._blend_alpha = 0.0
        self._pending_notify = False
        self._frame_pending = [False, False]
        self._frameAvailable.connect(self._take_frame, QtCore.Qt.QueuedConnection)
        self._playing = False
        self._stopped = False
        self._primed = [False, False]
        self._conv = _SwsFrameConverter(mm)
        self.plane_reader = None

    def _read_frame(self, frame):
        reader = self.plane_reader
        if reader is not None:
            try:
                planes = reader(frame, self._mm)
                if planes is not None:
                    return planes
            except Exception:
                pass
            self.plane_reader = None
        return self._conv.convert(frame)

    def take_latest(self):
        """主线程取走最新主帧、副帧（VideoPlanes 或 QImage）和叠加透明度。"""
        with self._lock:
            img = self._latest
            b_img = self._blend_img
            b_alpha = self._blend_alpha
            self._latest = QtGui.QImage()
            self._blend_img = QtGui.QImage()
            self._blend_alpha = 0.0
            self._pending_notify = False
        return img, b_img, b_alpha

    def _queue_frame(self, idx):
        # 解码线程只发一次无帧数据的通知。若将 videoFrameChanged 逐帧排队，
        # 转换稍慢就会让每个待处理事件都持有一个硬件解码缓冲。
        with self._lock:
            if self._stopped or self._frame_pending[idx]:
                return
            self._frame_pending[idx] = True
        self._frameAvailable.emit(idx)

    @QtCore.Slot(int)
    def _take_frame(self, idx):
        # 先放行下一次通知。转换期间到达的帧由 sink 保存最新的一张。
        with self._lock:
            self._frame_pending[idx] = False
        if self._stopped or idx >= len(self._sinks):
            return
        self._on_frame(idx, self._sinks[idx].videoFrame())

    def _make_pair(self, idx, url):
        mm = self._mm
        sink = mm.QVideoSink(self)
        player = mm.QMediaPlayer(self)
        # 故意不调 setAudioOutput(): 确保动态壁纸绝对静音,不干扰系统/游戏声音
        player.setVideoSink(sink)
        try:
            player.setLoops(mm.QMediaPlayer.Infinite)
        except Exception:
            try:
                player.setLoops(-1)
            except Exception:
                pass
        sink.videoFrameChanged.connect(lambda: self._queue_frame(idx), QtCore.Qt.DirectConnection)
        if hasattr(player, "errorOccurred"):
            player.errorOccurred.connect(lambda *a, i=idx: self._on_error(i, *a))
        if hasattr(player, "mediaStatusChanged"):
            player.mediaStatusChanged.connect(lambda st, i=idx: self._on_status(i, st))
        player.setSource(url)
        return player, sink

    @QtCore.Slot(str)
    def open_file(self, path):
        if self._stopped:
            return
        try:
            url = QtCore.QUrl.fromLocalFile(os.path.abspath(path))
            p0, s0 = self._make_pair(0, url)
            p1, s1 = self._make_pair(1, url)
            self._players = [p0, p1]
            self._sinks = [s0, s1]
            self._active = 0
            self._preheating = False
            self._blend_t0 = 0.0
            self._primed = [True, False]
            if self._playing:
                p0.play()
            # 立刻预热 p1 的首帧并停在 0ms，避免片尾首次调用 p1.play() 时冷启动解码产生 70ms 尖峰
            p1.play()
        except Exception:
            self.failed.emit()

    @QtCore.Slot(bool)
    def set_playing(self, on):
        self._playing = bool(on)
        if not self._players or self._stopped:
            return
        try:
            active_p = self._players[self._active]
            other_p = self._players[1 - self._active]
            if self._playing:
                active_p.play()
                if self._preheating:
                    other_p.play()
            else:
                active_p.pause()
                if self._preheating:
                    other_p.pause()
        except Exception:
            pass

    @QtCore.Slot()
    def shutdown(self):
        with self._lock:
            self._stopped = True
            self._frame_pending = [False, False]
        self._playing = False
        self._preheating = False
        sinks = self._sinks
        players = self._players
        self._sinks = []
        self._players = []
        for sink in sinks:
            try:
                sink.blockSignals(True)
                sink.videoFrameChanged.disconnect()
            except Exception:
                pass
        for player in players:
            try:
                player.blockSignals(True)
            except Exception:
                pass
            for sig_name in ("errorOccurred", "mediaStatusChanged"):
                sig = getattr(player, sig_name, None)
                if sig is not None:
                    try:
                        sig.disconnect()
                    except Exception:
                        pass
            try:
                player.stop()
                player.setVideoSink(None)
                player.setSource(QtCore.QUrl())
                player.deleteLater()
            except Exception:
                pass
        for sink in sinks:
            try:
                sink.deleteLater()
            except Exception:
                pass
        with self._lock:
            self._latest = self._blend_img = QtGui.QImage()
            self._last_base = self._last_blend = QtGui.QImage()
            self._blend_alpha = 0.0
            self._pending_notify = False
        try:
            self._conv.close()
        except Exception:
            pass

    def _emit_latest(self, base_img, blend_img=None, blend_alpha=0.0):
        emit_now = False
        with self._lock:
            if base_img is not None and not base_img.isNull():
                self._latest = base_img
            if blend_img is not None and not blend_img.isNull() and blend_alpha > 0.0:
                self._blend_img = blend_img
                self._blend_alpha = float(blend_alpha)
            else:
                self._blend_img = QtGui.QImage()
                self._blend_alpha = 0.0
            if not self._pending_notify:
                self._pending_notify = True
                emit_now = True
        if emit_now:
            self.frameReady.emit()

    def _on_frame(self, idx, frame):
        if self._stopped or frame is None or not frame.isValid() or not self._players:
            return
        try:
            # 1) 主播放器来帧
            if idx == self._active:
                img = self._read_frame(frame)
                if img.isNull():
                    return
                p = self._players[idx]
                dur = int(p.duration() or 0)
                pos = int(p.position() or 0)
                # 临近片尾：提前唤醒已预热的副播放器续播，避免冷启动解码尖峰
                if (
                    self._playing
                    and len(self._players) == 2
                    and dur >= self._MIN_RELAY_MS
                    and not self._preheating
                    and pos >= dur - self._PREHEAT_MS
                ):
                    self._preheating = True
                    self._blend_t0 = 0.0
                    other = self._players[1 - idx]
                    try:
                        other.play()
                    except Exception:
                        self._preheating = False
                # 若正在交叉淡化阶段，同时保留最新副帧继续推进 alpha，保证 60fps 全程平滑淡化
                self._last_base = img
                if self._preheating and self._blend_t0 > 0.0 and not self._last_blend.isNull():
                    alpha = min(1.0, max(0.0, (time.perf_counter() - self._blend_t0) / self._FADE_SEC))
                    self._emit_latest(img, self._last_blend, alpha)
                else:
                    self._emit_latest(img)
                return

            # 2) 副播放器来帧：
            #    a) 启动初期尚未 primed 时，拿到首帧立刻 pause 停在 0ms 待命
            if not self._primed[idx]:
                self._primed[idx] = True
                try:
                    self._players[idx].pause()
                    self._players[idx].setPosition(0)
                except Exception:
                    pass
                return
            #    b) 非预热接力期间丢弃，不转图
            if not self._preheating:
                return
            img = self._read_frame(frame)
            if img.isNull():
                return
            self._last_blend = img
            now = time.perf_counter()
            if self._blend_t0 <= 0.0:
                self._blend_t0 = now
            alpha = min(1.0, max(0.0, (now - self._blend_t0) / self._FADE_SEC))
            if alpha >= 1.0:
                # 接力完成：副变主；把旧主延后 120ms 再复位到 0ms，避免在切帧瞬间抢占解复用/CPU
                old_idx = self._active
                old = self._players[old_idx]
                self._active = idx
                self._preheating = False
                self._blend_t0 = 0.0
                self._last_base = img
                self._last_blend = QtGui.QImage()
                self._emit_latest(img)
                try:
                    old.pause()
                except Exception:
                    pass
                QtCore.QTimer.singleShot(120, lambda p=old: self._reset_standby(p))
            else:
                # 交叉淡化中：用 _last_base（绝不会被 take_latest 清空）打底 + 副帧按 alpha 叠加
                base = self._last_base
                if base.isNull():
                    self._emit_latest(img)
                else:
                    self._emit_latest(base, img, alpha)
        except Exception:
            pass

    def _reset_standby(self, player):
        if self._stopped or player is None or not self._players:
            return
        try:
            if player is not self._players[self._active]:
                player.setPosition(0)
        except Exception:
            pass

    def _on_status(self, idx, status):
        if self._stopped or not self._players:
            return
        try:
            if status == self._mm.QMediaPlayer.InvalidMedia and idx == self._active:
                self.failed.emit()
            elif status == self._mm.QMediaPlayer.EndOfMedia and idx == self._active:
                # 兜底：若双播放器尚未完成切换就到了 EndOfMedia，立刻切到已预热的副播放器或回 0
                if self._playing:
                    if self._preheating and len(self._players) == 2:
                        old = self._players[idx]
                        self._active = 1 - idx
                        self._preheating = False
                        self._blend_t0 = 0.0
                        try:
                            old.pause()
                            old.setPosition(0)
                        except Exception:
                            pass
                    else:
                        p = self._players[idx]
                        p.setPosition(0)
                        p.play()
        except Exception:
            pass

    def _on_error(self, idx, *_args):
        if not self._stopped and idx == self._active:
            self.failed.emit()


class Backdrop(QtWidgets.QWidget):
    """铺满父控件的背景（静态图 / 动图 / 视频）+ 纱。不接收鼠标事件,永远压在兄弟控件最下面。"""

    # GUI 线程准备提交一帧，允许同窗口的小控件把待绘内容并入这次合成。
    videoFrameReady = QtCore.Signal()

    def __init__(self, parent=None, theme=None):
        super().__init__(parent)
        self._theme = dict(theme or {})
        self._decorations = set()
        self._decoration_timer = QtCore.QTimer(self)
        self._decoration_timer.setSingleShot(True)
        self._decoration_timer.setInterval(24)  # 暂停或低帧率视频仍要刷新装饰
        self._decoration_timer.timeout.connect(self._flush_decorations)
        self.videoFrameReady.connect(self._flush_decorations)
        self._path = ""
        self._off = [0, 0]
        # 静态图缓存（保留 _src / _cache / _scaled 供现有逻辑与测试使用）
        self._src = QtGui.QPixmap()
        self._cache = QtGui.QPixmap()
        self._cache_key = None
        # 动图（GIF / 动态 WebP）
        self._movie = None
        self._movie_img = QtGui.QImage()
        # 视频（真环境走独立 _VideoWorker 后台线程；mock/单测对象回退主线程）
        self._player = None
        self._sink = None
        self._video_thread = None
        self._video_worker = None
        self._video_layer = None  # 仅真实视频使用，其他类型保持 QWidget 的绘制路径
        self._video_img = QtGui.QImage()
        self._video_blend_img = QtGui.QImage()
        self._video_blend_alpha = 0.0
        self._video_active = False
        self._video_failed = False
        self._capturing_foreground = False
        self._want_first_frame = False
        self._playing = False
        self._prec_held = False
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(QtCore.Qt.WA_NoSystemBackground, True)
        self.setAutoFillBackground(False)
        self.setFocusPolicy(QtCore.Qt.NoFocus)

    def _flush_decorations(self):
        if not self._decorations:
            return
        from shiboken6 import isValid
        self._decoration_timer.stop()
        for widget in self._decorations:
            if isValid(widget):
                widget.update()
        self._decorations.clear()

    # -- 对外 --
    def path(self) -> str:
        return self._path

    def is_video(self) -> bool:
        return bool(self._video_active and not self._video_failed)

    def is_animated(self) -> bool:
        return self.is_video() or (self._movie is not None)

    def is_playing(self) -> bool:
        """当前动态壁纸是否正在播（静态图或暂停态返回 False）。"""
        if self._movie is not None:
            try:
                return self._movie.state() == QtGui.QMovie.Running
            except Exception:
                return False
        if self._video_worker is not None and self.is_video():
            return bool(self._playing)
        if self._player is not None and self.is_video():
            try:
                mm = _qt_multimedia()
                if mm is not None:
                    return self._player.playbackState() == mm.QMediaPlayer.PlayingState
            except Exception:
                pass
            return bool(self._playing)
        return False

    def _hold_timer_prec(self, on: bool):
        """动态壁纸正在播放时抬高系统定时器精度到 1ms，避免 Windows 15.6ms 调度抖动。"""
        global _precise_videos, _owns_timer_policy
        if on == self._prec_held:
            return
        from utils import anim
        if on:
            if not _precise_videos:
                _owns_timer_policy = _respect_timer_resolution(True)
            _precise_videos += 1
            anim.hold()
        else:
            anim.release()
            _precise_videos -= 1
            if not _precise_videos and _owns_timer_policy:
                _respect_timer_resolution(False)
                _owns_timer_policy = False
        self._prec_held = on

    def _start_video_layer(self, worker):
        if not qt_gpu.enabled("VIDEO"):
            return
        try:
            from ui.qt_main.video_gl import VideoLayer, VideoPlanes
            # 不支持桌面 OpenGL 时不要让 Qt 把整个主窗切换到不可用的合成后端。
            if not qt_gpu._supported():
                return
            self._video_layer = VideoLayer(self)
            self._video_layer.show()
            worker.plane_reader = VideoPlanes.copy_from
        except Exception:
            self._drop_video_layer()

    def _drop_video_layer(self):
        layer = self._video_layer
        if layer is None:
            return
        self._video_layer = None
        layer.clear_overlays()
        if self._video_worker is not None:
            self._video_worker.plane_reader = None
        layer.hide()
        layer.release_resources()
        layer.deleteLater()

    def stop_media(self):
        """停播并彻底释放动图/视频解码器，防止关窗或换图后后台线程残留。"""
        self._hold_timer_prec(False)
        self._playing = False
        self._want_first_frame = False
        self._video_active = False
        self._drop_video_layer()
        self._video_failed = False
        self._video_img = QtGui.QImage()
        self._video_blend_img = QtGui.QImage()
        self._video_blend_alpha = 0.0
        self._movie_img = QtGui.QImage()
        mv = self._movie
        self._movie = None
        if mv is not None:
            try:
                mv.frameChanged.disconnect(self._on_movie_frame)
            except Exception:
                pass
            try:
                mv.stop()
            except Exception:
                pass
            try:
                mv.setFileName("")
                mv.deleteLater()
            except Exception:
                pass
        worker = self._video_worker
        thread = self._video_thread
        self._video_worker = None
        self._video_thread = None
        if worker is not None:
            try:
                worker.frameReady.disconnect()
            except Exception:
                pass
            try:
                worker.failed.disconnect()
            except Exception:
                pass
            if thread is not None and thread.isRunning():
                try:
                    QtCore.QMetaObject.invokeMethod(
                        worker, "shutdown", QtCore.Qt.BlockingQueuedConnection
                    )
                except Exception:
                    try:
                        worker.shutdown()
                    except Exception:
                        pass
                try:
                    thread.quit()
                    thread.wait(1500)
                except Exception:
                    pass
            else:
                try:
                    worker.shutdown()
                    worker.deleteLater()
                except Exception:
                    pass
        if thread is not None:
            try:
                thread.deleteLater()
            except Exception:
                pass
        player = self._player
        sink = self._sink
        self._player = None
        self._sink = None
        if sink is not None:
            try:
                sink.blockSignals(True)
            except Exception:
                pass
            try:
                sink.videoFrameChanged.disconnect()
            except Exception:
                pass
        if player is not None:
            try:
                player.blockSignals(True)
            except Exception:
                pass
            for sig_name in ("errorOccurred", "mediaStatusChanged"):
                sig = getattr(player, sig_name, None)
                if sig is not None:
                    try:
                        sig.disconnect()
                    except Exception:
                        pass
            try:
                player.stop()
            except Exception:
                pass
            try:
                player.setVideoSink(None)
            except Exception:
                pass
            try:
                player.setSource(QtCore.QUrl())
            except Exception:
                pass
            try:
                player.deleteLater()
            except Exception:
                pass
        if sink is not None:
            try:
                sink.deleteLater()
            except Exception:
                pass

    def _start_movie(self, path) -> bool:
        """若路径是多帧动图（GIF / 动态 WebP），启用 QMovie；单帧则回退静态图。"""
        if Path(path).suffix.lower() not in ANIM_IMAGE_EXTS:
            return False
        try:
            mv = QtGui.QMovie(path)
            if not mv.isValid():
                return False
            # frameCount() == 1 表示静态图（如普通 .webp），走静态缓存更省 CPU；
            # 0 或 -1 表示流式动图未预扫描帧数，> 1 表示明确多帧，都按动图处理。
            if mv.frameCount() == 1:
                return False
            mv.setParent(self)
            mv.setCacheMode(QtGui.QMovie.CacheNone)
            mv.frameChanged.connect(self._on_movie_frame)
            self._movie = mv
            # 先拿到首帧，哪怕 fx=off 也能立刻定格显示首帧
            mv.jumpToFrame(0)
            img = mv.currentImage()
            if not img.isNull():
                self._movie_img = img
            self.sync_playback()
            return True
        except Exception:
            self.stop_media()
            return False

    def _start_video(self, path) -> bool:
        """用 QMediaPlayer + QVideoSink 解码视频帧（绝对静音、无限循环、跟随原片帧率）。

        真实 QtMultimedia 环境下把 player/sink/toImage 放进独立后台 QThread，
        避免每帧 6~8ms 的 NV12→RGB 转换占用主线程导致 1080p60 掉帧。
        单元测试传入非 QObject 的 mock 时自动走主线程同步路径。
        """
        if not os.path.isfile(path):
            return False
        try:
            if os.path.getsize(path) <= 0:
                return False
        except OSError:
            return False
        mm = _qt_multimedia()
        if mm is None:
            return False
        use_thread = False
        try:
            use_thread = isinstance(mm.QMediaPlayer, type) and issubclass(mm.QMediaPlayer, QtCore.QObject)
        except Exception:
            use_thread = False
        if use_thread:
            try:
                thread = QtCore.QThread(self)
                worker = _VideoWorker(mm)
                self._start_video_layer(worker)
                worker.moveToThread(thread)
                thread.finished.connect(worker.deleteLater)
                worker.frameReady.connect(self._on_worker_frame, QtCore.Qt.QueuedConnection)
                worker.failed.connect(self._on_video_error, QtCore.Qt.QueuedConnection)
                thread.start()
                self._video_thread = thread
                self._video_worker = worker
                self._video_active = True
                self._video_failed = False
                self._want_first_frame = True
                QtCore.QMetaObject.invokeMethod(
                    worker, "open_file", QtCore.Qt.QueuedConnection,
                    QtCore.Q_ARG(str, os.path.abspath(path)),
                )
                self.sync_playback()
                return True
            except Exception:
                self.stop_media()
                return False
        try:
            sink = mm.QVideoSink(self)
            player = mm.QMediaPlayer(self)
            # 故意不调 setAudioOutput(): 确保动态壁纸绝对静音,不干扰系统/游戏声音
            player.setVideoSink(sink)
            try:
                player.setLoops(mm.QMediaPlayer.Infinite)
            except Exception:
                try:
                    player.setLoops(-1)
                except Exception:
                    pass
            sink.videoFrameChanged.connect(self._on_video_frame)
            if hasattr(player, "errorOccurred"):
                player.errorOccurred.connect(self._on_video_error)
            if hasattr(player, "mediaStatusChanged"):
                player.mediaStatusChanged.connect(self._on_media_status)
            self._sink = sink
            self._player = player
            self._video_active = True
            self._video_failed = False
            self._want_first_frame = True
            player.setSource(QtCore.QUrl.fromLocalFile(os.path.abspath(path)))
            self.sync_playback()
            return True
        except Exception:
            self.stop_media()
            return False

    def _on_worker_frame(self):
        if self.take_pending_frame() and self._video_layer is None:
            # 普通绘制需要同步刷新整窗，GPU 合成时只更新一张共享的背景纹理。
            self.update()

    def take_pending_frame(self):
        """仅在 GUI 线程取走后台解码的最新帧，允许换肤期间同步合成。"""
        worker = self._video_worker
        if worker is None or not self._video_active or self._video_failed:
            return False
        img, b_img, b_alpha = worker.take_latest()
        if img.isNull():
            return False
        self._video_img = img
        self._video_blend_img = b_img
        self._video_blend_alpha = float(b_alpha)
        if self._video_layer is not None:
            if isinstance(img, QtGui.QImage) or (isinstance(b_img, QtGui.QImage) and not b_img.isNull()):
                self._drop_video_layer()
            else:
                self._video_layer.request_frame()
        self.videoFrameReady.emit()
        if self._want_first_frame:
            self._want_first_frame = False
            if not self._should_play():
                self._pause_media()
        return True

    def _on_movie_frame(self, _frame_no=0):
        mv = self._movie
        if mv is None:
            return
        try:
            img = mv.currentImage()
            if not img.isNull():
                self._movie_img = img
                self.update()
        except Exception:
            pass

    def _on_video_frame(self, frame):
        if not self._video_active or self._video_failed:
            return
        try:
            if frame is None or not frame.isValid():
                return
            img = frame.toImage()
            if img.isNull():
                return
            self._video_img = img
            self.videoFrameReady.emit()
            if self._want_first_frame:
                self._want_first_frame = False
                # 如果窗口此刻正处于暂停/fx=off 状态，拿到首帧后立刻定格暂停
                if not self._should_play():
                    self._pause_media()
            self.update()
        except Exception:
            pass

    def _on_media_status(self, status):
        if not self._video_active:
            return
        mm = _qt_multimedia()
        if mm is None:
            return
        try:
            if status == mm.QMediaPlayer.InvalidMedia:
                self._mark_video_failed()
            elif status == mm.QMediaPlayer.EndOfMedia:
                # 极少数后端忽略 Infinite 循环时手动兜底续播
                if self._should_play() and self._player is not None:
                    self._player.setPosition(0)
                    self._player.play()
        except Exception:
            pass

    def _on_video_error(self, *_args):
        self._mark_video_failed()

    def _mark_video_failed(self):
        if not self._video_active:
            return
        self.stop_media()
        self._video_failed = True
        self.update()
        if hasattr(self, "_popup_source"):
            self._popup_source.reset()
        _refresh_active()

    def _should_play(self) -> bool:
        """动态壁纸现在该不该继续播放（仅在隐藏/最小化或 fx=off 时暂停，失焦不暂停）。"""
        if not self.is_animated():
            return False
        try:
            if fx.current() == "off":
                return False
        except Exception:
            pass
        if not self.isVisible():
            return False
        win = self.window()
        if win is not None:
            try:
                if not win.isVisible() or win.isMinimized():
                    return False
            except Exception:
                pass
        return True

    def _pause_media(self):
        self._playing = False
        self._hold_timer_prec(False)
        if self._movie is not None:
            try:
                if self._movie.state() == QtGui.QMovie.Running:
                    self._movie.setPaused(True)
            except Exception:
                pass
        if self._video_worker is not None and self.is_video():
            try:
                QtCore.QMetaObject.invokeMethod(
                    self._video_worker, "set_playing", QtCore.Qt.QueuedConnection,
                    QtCore.Q_ARG(bool, False),
                )
            except Exception:
                pass
            return
        if self._player is not None and self.is_video():
            try:
                self._player.pause()
            except Exception:
                pass

    def sync_playback(self):
        """按窗口可见性与特效档位同步播放/暂停，失焦不降视频帧率。"""
        if not self.is_animated():
            return
        want = self._should_play()
        if self._movie is not None:
            try:
                if want:
                    if self._movie.state() == QtGui.QMovie.Paused:
                        self._movie.setPaused(False)
                    elif self._movie.state() != QtGui.QMovie.Running:
                        self._movie.start()
                    self._playing = True
                else:
                    self._pause_media()
            except Exception:
                pass
            return
        if self._video_worker is not None and self.is_video():
            try:
                if want or (self._want_first_frame and self._video_img.isNull()):
                    self._playing = True
                    self._hold_timer_prec(bool(want))
                    QtCore.QMetaObject.invokeMethod(
                        self._video_worker, "set_playing", QtCore.Qt.QueuedConnection,
                        QtCore.Q_ARG(bool, True),
                    )
                else:
                    self._pause_media()
            except Exception:
                pass
            return
        if self._player is not None and self.is_video():
            try:
                if want:
                    self._player.play()
                    self._hold_timer_prec(True)
                    self._playing = True
                elif self._want_first_frame and self._video_img.isNull():
                    # 刚切视频时窗口可能未激活或 fx=off：先解码出一帧静态首帧再立刻暂停
                    self._player.play()
                    self._playing = True
                else:
                    self._pause_media()
            except Exception:
                pass

    def set_path(self, path) -> bool:
        """换背景(静态图/动图/视频);路径为空或读不出来就退回纯底色。返回是否真的带上了背景。"""
        path = str(path or "")
        if path == self._path and (path == "" or self.has_image()):
            return self.has_image()
        self.stop_media()
        self._path = path
        self._src = QtGui.QPixmap()
        self._cache = QtGui.QPixmap()
        self._cache_key = None
        if path:
            if is_video_path(path):
                self._start_video(path)
            elif not self._start_movie(path):
                pm = QtGui.QPixmap(path)
                if not pm.isNull() and pm.width() > _MAX_SRC_W:
                    pm = pm.scaledToWidth(_MAX_SRC_W, QtCore.Qt.SmoothTransformation)
                self._src = pm
        if hasattr(self, "_popup_source"):
            self._popup_source.reset()
        self.update()
        return self.has_image()

    def has_image(self) -> bool:
        return (
            not self._src.isNull()
            or self._movie is not None
            or self.is_video()
        )

    def offset(self):
        return self._off[0], self._off[1]

    def set_offset(self, x=0, y=0):
        """平移取景(百分比)。缓存里存的是整张 cover 图,换位置只重绘、不重缩放。"""
        off = [_clamp_off(x), _clamp_off(y)]
        if off != self._off:
            self._off = off
            if hasattr(self, "_popup_source"):
                self._popup_source.set_offset(*off)
            if self._video_layer is not None:
                self._video_layer.request_frame()
            self.update()

    def set_theme(self, theme):
        theme = dict(theme or {})
        if theme != self._theme:
            self._theme = theme
            self._cache_key = None
            if self._video_layer is not None:
                self._video_layer.request_frame()
            self.update()

    def sync_from_window(self):
        win = self.window()
        self.set_theme(getattr(win, "theme", None) or self._theme)

    # -- 绘制 --
    def _bg_color(self):
        return QtGui.QColor(self._theme.get("bg", "#1e1e1e") or "#1e1e1e")

    def _scaled(self):
        """cover 放大后的缓存位图(按设备像素比放大,高分屏不糊)。

        整张图留着才能拖动取景,但长边有上限(见 `_cover_crop`)。位置在 paintEvent
        里按 overflow 算,拖动滑块因此不用重新缩放(几 MB 的图重缩放会卡)。
        """
        pm = self._src
        if pm.isNull():
            return pm
        dpr = float(self.devicePixelRatioF() or 1.0)
        # 用 ceil 不用 round:round 会把 700.8 变成 700,底边/右边露出 1 个物理
        # 像素的主题底色(125% / 150% 缩放下看得见一条暗线)。
        tw = max(1, int(math.ceil(self.width() * dpr)))
        th = max(1, int(math.ceil(self.height() * dpr)))
        key = (self._path, tw, th, round(dpr, 3))
        if key == self._cache_key and not self._cache.isNull():
            return self._cache
        src = _cover_crop(pm, tw, th)
        s = max(tw / max(1, src.width()), th / max(1, src.height()))
        sc = src.scaled(max(tw, int(math.ceil(src.width() * s))),
                        max(th, int(math.ceil(src.height() * s))),
                        QtCore.Qt.KeepAspectRatioByExpanding,
                        QtCore.Qt.SmoothTransformation)
        sc.setDevicePixelRatio(dpr)
        self._cache, self._cache_key = sc, key
        return sc

    def _draw_pos(self, pm):
        """按取景百分比算画图原点:overflow 是图比控件多出来的那一截。"""
        dpr = float(pm.devicePixelRatio() or 1.0)
        over_w = max(0.0, pm.width() / dpr - self.width())
        over_h = max(0.0, pm.height() / dpr - self.height())
        fx_ratio = 0.5 + 0.5 * (self._off[0] / 100.0)
        fy_ratio = 0.5 + 0.5 * (self._off[1] / 100.0)
        return QtCore.QPointF(-over_w * fx_ratio, -over_h * fy_ratio)

    def _current_anim_image(self, *, preview_side=None):
        """取当前帧。弹窗可指定预览尺寸，普通绘制和换肤仍取原图。"""
        if self.is_video() and not self._video_img.isNull():
            if preview_side and hasattr(self._video_img, "preview_image"):
                return self._video_img.preview_image(preview_side)
            return _as_image(self._video_img)
        if self._movie is not None and not self._movie_img.isNull():
            return self._movie_img
        return None

    def grab_foreground(self):
        """截取透明前景，让揭示动画能在下方持续合成新视频帧。"""
        win = self.window()
        dpr = win.devicePixelRatioF()
        shot = QtGui.QPixmap(win.size() * dpr)
        shot.setDevicePixelRatio(dpr)
        shot.fill(QtCore.Qt.transparent)
        self._capturing_foreground = True
        layer = self._video_layer
        if layer is not None:
            layer.hide()  # QWidget.render 也会抓取 GL 子控件，透明前景不能带上视频。
        try:
            win.render(shot)
        finally:
            self._capturing_foreground = False
            if layer is not None:
                layer.show()
        return shot

    def draw_static(self, painter, widget):
        """用与原窗口相同的取景、主题纱绘制局部背景，供不透明 GL 画布使用。"""
        delta = self.mapTo(self.window(), QtCore.QPoint()) - widget.mapTo(self.window(), QtCore.QPoint())
        painter.save()
        painter.translate(delta)
        rect = widget.rect().adjusted(0, 0, 1, 1).translated(-delta)
        if self.draw_media(painter, rect):
            veil = self._bg_color()
            veil.setAlpha(VEIL_ALPHA)
            painter.fillRect(rect, veil)
        painter.restore()

    def paintEvent(self, ev):
        if self._video_layer is not None and not self._capturing_foreground:
            return
        dirty = ev.rect() if ev is not None else self.rect()
        p = QtGui.QPainter(self)
        if self._capturing_foreground:
            # 用半透明主题纱替换父窗口底色，圆内外各自只叠加一次。
            p.setCompositionMode(QtGui.QPainter.CompositionMode_Source)
            drawn = True
        else:
            drawn = self.draw_media(p, dirty)
        if drawn:
            veil = self._bg_color()
            veil.setAlpha(VIDEO_VEIL_ALPHA if self.is_video() else VEIL_ALPHA)
            p.fillRect(dirty, veil)
        p.end()

    def draw_media(self, p, dirty):
        """在背景控件的逻辑坐标内绘制最新帧（含循环交叉淡化），主题纱由调用方处理。"""
        bg = self._bg_color()
        drawn = False
        img = self._current_anim_image()
        if img is not None:
            src_r, dst_r = _cover_draw_rects(
                img.width(), img.height(),
                self.width(), self.height(),
                self._off[0], self._off[1],
            )
            sub_dst = dst_r.intersected(QtCore.QRectF(dirty))
            if not sub_dst.isEmpty() and dst_r.width() > 0 and dst_r.height() > 0:
                rx = src_r.width() / dst_r.width()
                ry = src_r.height() / dst_r.height()
                sub_src = QtCore.QRectF(
                    src_r.x() + (sub_dst.x() - dst_r.x()) * rx,
                    src_r.y() + (sub_dst.y() - dst_r.y()) * ry,
                    sub_dst.width() * rx,
                    sub_dst.height() * ry,
                )
                # 动态视频帧 cover 100% 铺满 dirty 区域：跳过底色填充，只采样 dirty 子块，
                # 先用 Source 模式直接写入（零背景 alpha 混合），再按需交叉淡化。
                p.setCompositionMode(QtGui.QPainter.CompositionMode_Source)
                if not self.is_video():
                    p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
                p.drawImage(sub_dst, img, sub_src)
                p.setCompositionMode(QtGui.QPainter.CompositionMode_SourceOver)
                if (
                    self.is_video()
                    and self._video_blend_alpha > 0.0
                    and not self._video_blend_img.isNull()
                ):
                    b_img = _as_image(self._video_blend_img)
                    b_src, b_dst = _cover_draw_rects(
                        b_img.width(), b_img.height(),
                        self.width(), self.height(),
                        self._off[0], self._off[1],
                    )
                    b_sub_dst = b_dst.intersected(QtCore.QRectF(dirty))
                    if not b_sub_dst.isEmpty() and b_dst.width() > 0 and b_dst.height() > 0:
                        brx = b_src.width() / b_dst.width()
                        bry = b_src.height() / b_dst.height()
                        b_sub_src = QtCore.QRectF(
                            b_src.x() + (b_sub_dst.x() - b_dst.x()) * brx,
                            b_src.y() + (b_sub_dst.y() - b_dst.y()) * bry,
                            b_sub_dst.width() * brx,
                            b_sub_dst.height() * bry,
                        )
                        p.setOpacity(min(1.0, max(0.0, self._video_blend_alpha)))
                        p.drawImage(b_sub_dst, b_img, b_sub_src)
                        p.setOpacity(1.0)
                drawn = True
            else:
                p.fillRect(dirty, bg)
        else:
            p.fillRect(dirty, bg)
            pm = self._scaled()
            if not pm.isNull():
                p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
                p.drawPixmap(self._draw_pos(pm), pm)
                drawn = True
        return drawn

    def resizeEvent(self, e):
        self._cache_key = None
        if self._video_layer is not None:
            self._video_layer.setGeometry(self.rect())
        super().resizeEvent(e)

    def showEvent(self, e):
        super().showEvent(e)
        self.sync_playback()

    def hideEvent(self, e):
        super().hideEvent(e)
        self._pause_media()

    def closeEvent(self, e):
        self.stop_media()
        super().closeEvent(e)


def _as_image(frame):
    return frame if isinstance(frame, QtGui.QImage) else frame.toImage()


class _Fitter(QtCore.QObject):
    """替背景图盯住 central widget 的尺寸、主题变化，以及窗口隐藏/最小化自动暂停。"""

    def __init__(self, win, bd):
        super().__init__(win)
        self._win = win
        self._bd = bd

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t == QtCore.QEvent.Resize:
            if obj is not self._win:
                self._bd.setGeometry(obj.rect())
                self._bd.lower()
        elif t == QtCore.QEvent.StyleChange:
            self._bd.sync_from_window()
        elif obj is self._win and t in (
            QtCore.QEvent.Show,
            QtCore.QEvent.Hide,
            QtCore.QEvent.WindowStateChange,
        ):
            self._bd.sync_playback()
        elif obj is self._win and t == QtCore.QEvent.Close:
            self._bd.stop_media()
        return False


def install(win, path=None) -> "Backdrop | None":
    """给主窗口挂上背景图(幂等)。path 为 None 时读配置。

    背景图是装饰:win 不是真的主窗口(测试里的替身、半成品窗口)时安静地不挂,
    不能让它有本事把启动流程弄挂。
    """
    global _ACTIVE
    get_host = getattr(win, "centralWidget", None)
    host = get_host() if callable(get_host) else None
    if host is None:
        return None
    for w, bd, _f in _INSTALLED:
        if w is win:
            bd.set_path(current_path() if path is None else path)
            bd.set_offset(*current_offset())
            bd.sync_from_window()
            _refresh_active()
            return bd
    bd = Backdrop(host, getattr(win, "theme", None))
    bd.set_path(current_path() if path is None else path)
    bd.set_offset(*current_offset())
    bd.setGeometry(host.rect())
    bd.show()
    bd.lower()
    fit = _Fitter(win, bd)
    host.installEventFilter(fit)
    win.installEventFilter(fit)
    from ui.qt_main.popup_backdrop import Source
    win._popup_source = bd._popup_source = Source(bd, bd)
    _INSTALLED.append((win, bd, fit))
    _refresh_active()
    _set_panels(win, _ACTIVE)
    return bd


def _panel_fill(win):
    return "rgba(%d, %d, %d, %d)" % panel_color(win).getRgb()


def _video_log_fill(theme):
    # 深色用更深的中性色压住高光，让画面透出时不必把分类色都提成白色。
    dark = QtGui.QColor(theme["log_bg"]).lightness() < 128
    fill = QtGui.QColor("#0c0c0c" if dark else "#ffffff")
    fill.setAlpha(PANEL_ALPHA)
    return fill


def video_log_colors(theme):
    """只在换肤或进入视频模式时计算一次，避免文字随每帧明暗闪烁。"""
    from ui.qt_main.accent import _contrast, _mix

    fill = _video_log_fill(theme)
    ink = "#ffffff" if fill.lightness() < 128 else "#000000"
    # 用最不利的纯白/纯黑帧，依次叠加视频纱和面板。为合成取整留一点余量。
    veil = _mix(ink, theme["bg"], VIDEO_VEIL_ALPHA / 255)
    base = _mix(veil, fill, fill.alphaF())
    colors = {}
    for key, color in theme.items():
        if not (key.startswith("log_") and key.endswith("_fg")) or key == "log_error_fg":
            continue  # 错误行自带实色底
        if _contrast(color, base) >= 4.7:
            continue
        for step in range(1, 21):
            candidate = _mix(color, ink, step / 20)
            if _contrast(candidate, base) >= 4.7:
                colors[key] = candidate
                break
    return colors


def panel_color(win, *, log=False):
    """执行日志用自己的底色和透明度，其他面板沿用输入框底色。"""
    try:
        th = getattr(win, "theme", None) or {}
        if log and th.get("log_bg"):
            if getattr(win, "_video_log_colors", None) is not None:
                return _video_log_fill(th)
            c = QtGui.QColor(th["log_bg"])
            if c.isValid():
                c.setAlpha(_LOG_ALPHA_DARK if c.lightness() < 128 else _LOG_ALPHA_LIGHT)
                return c
        c = QtGui.QColor(str(th.get("entry_bg") or th.get("bg") or "#3e3e3e"))
    except Exception:
        c = QtGui.QColor("#3e3e3e")
    if not c.isValid():
        c = QtGui.QColor("#3e3e3e")
    # 提亮深色底，保留遮盖强度，避免视频高光冲淡白字。
    if c.lightness() < 128:
        c = c.lighter(130)
    c.setAlpha(PANEL_ALPHA)
    return c


class _GlassLayer(QtWidgets.QWidget):
    """面板底:垫在 scroll area 的 viewport 底下,圆角并盖住 QSS padding 那一圈。

    为什么不直接在自己的 paintEvent 里画:QAbstractScrollArea 的 paintEvent 里 Qt
    已经在这个控件上开了画笔,再 QPainter(self) 会报「Paint device returned engine == 0」
    什么也画不出来。放一个自己的子控件就没有这个问题(它有自己的绘图引擎)。
    为什么不只铺 viewport:look.build_qss 给 QTextEdit 写了 `padding: 2px 8px 8px 8px`,
    viewport 要到 (9,3) 才开始,边框与 viewport 之间那圈就露底图了 —— 用户看到的是
    「半透明区域没有填满圆角化区域」。
    """

    def __init__(self, host, radius):
        super().__init__(host)
        self._radius = float(radius)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(QtCore.Qt.WA_NoSystemBackground, True)
        self.setAutoFillBackground(False)

    def set_radius(self, radius):
        radius = float(radius)
        if radius != self._radius:
            self._radius = radius
            self.update()

    def sync(self):
        host = self.parentWidget()
        if host is not None:
            # 与 _EditBorder 共用完整边框盒，绘制时再对齐设备像素。
            self.setGeometry(host.rect())

    def paintEvent(self, event):
        if not _ACTIVE:
            return
        # 兜底:事件过滤器偶尔漏(宿主在隐藏状态下改尺寸、样式表重建掉过滤器等),
        # 画之前对一次几何比事后修便宜得多。
        host = self.parentWidget()
        if host is not None:
            want = host.rect()
            if want != self.rect():
                self.setGeometry(want)
        from ui.qt_main import look
        is_log = host is not None and host.objectName() == "logEdit"
        fill = panel_color(self.window(), log=is_log)
        with QtGui.QPainter(self) as p:
            if host is not None and getattr(host, "_bd_border", None) is None:
                th = getattr(self.window(), "theme", None)
                focus = isinstance(host, (QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit)) and host.hasFocus()
                look.draw_physical_rounded_border(p, self.rect(), self._radius,
                                                  look.entry_border(th, focus), 2 if focus else 1, fill=fill)
                return
            p.setRenderHint(QtGui.QPainter.Antialiasing, True)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(fill)
            p.drawRoundedRect(look.aligned_panel_rect(p, self.rect()), self._radius, self._radius)


class _GlassFitter(QtCore.QObject):
    """窗口一改大小/布局,面板底要跟着走。"""

    def __init__(self, host, layer):
        super().__init__(host)
        self._layer = layer

    def eventFilter(self, obj, ev):
        # 过滤器只装在宿主和它的 viewport 上。析构时不能再查询宿主的 viewport。
        t = ev.type()
        if t in (QtCore.QEvent.Resize, QtCore.QEvent.Show):
            self._layer.sync()
            self._layer.update()
        elif t in (QtCore.QEvent.FocusIn, QtCore.QEvent.FocusOut, QtCore.QEvent.StyleChange,
                   QtCore.QEvent.PaletteChange, QtCore.QEvent.DevicePixelRatioChange):
            self._layer.update()
        return False


def _ensure_glass(wdg, radius):
    """给一个带 viewport 的控件垫上面板底(幂等)。"""
    layer = getattr(wdg, "_bd_glass", None)
    if layer is None:
        layer = _GlassLayer(wdg, radius)
        layer.setObjectName("_bdGlassLayer")
        # 用普通属性而不是 setProperty:QVariant 存 Qt 对象时 Python 包装可能被回收
        wdg._bd_glass = layer
        wdg._bd_glass_fit = _GlassFitter(wdg, layer)
        vp = wdg.viewport() if hasattr(wdg, "viewport") else None
        if vp is not None:
            vp.installEventFilter(wdg._bd_glass_fit)
        # 必须真的装上：只建不装的话面板底只在创建那一刻 sync 一次，
        # 之后窗口/列表变宽变高就露着半条没压暗的图（用户看到的就是
        # 「灰色背景没覆盖全」——2026-12-06 报的清单+执行日志都这样）。
        wdg.installEventFilter(wdg._bd_glass_fit)
    layer.set_radius(radius)
    layer.sync()
    layer.show()
    layer.lower()
    return layer


def _drop_glass(wdg):
    fit = getattr(wdg, "_bd_glass_fit", None)
    if fit is not None:
        try:
            wdg.removeEventFilter(fit)
            vp = wdg.viewport() if hasattr(wdg, "viewport") else None
            if vp is not None:
                vp.removeEventFilter(fit)
        except Exception:
            pass
        # fit 的父对象就是这个控件,不删就永远挂在原地:设置里每来一轮
        # 「清除背景图 → 重新选图」就漏一个,而且它手里攥着已经删掉的图层。
        try:
            fit.setParent(None)
            fit.deleteLater()
        except Exception:
            pass
    layer = getattr(wdg, "_bd_glass", None)
    if layer is not None:
        layer.hide()
        # 断开父子关系:否则 findChild 还能找到它,窗口销毁前一直挂着
        layer.setParent(None)
        layer.deleteLater()
    wdg._bd_glass = None
    wdg._bd_glass_fit = None



#: 各类控件的圆角半径,必须和 look.build_qss 里的一致 —— 对不上就又会漏角。
#: QTextEdit / QPlainTextEdit 用 AREA_RADIUS(8);QListWidget / QTreeWidget 是硬写的 10。
_RADIUS = (
    ("QTextEdit", 8),
    ("QPlainTextEdit", 8),
    ("QListWidget", 10),
    ("QTreeWidget", 10),
)
#: look.ENTRY_RADIUS:输入框是 12。
_ENTRY_RADIUS = 12


def _radius_of(wdg):
    """按 Qt 基类判断:主界面实际用的是 SmoothList / SmoothTree / ListEdit 这些子类,
    拿 type(wdg).__name__ 查表查不到。"""
    for name, radius in _RADIUS:
        cls = getattr(QtWidgets, name, None)
        if cls is not None and isinstance(wdg, cls):
            return radius
    return 0


def _set_panels(win, on):
    """让输入框 / 文本框 / 列表半透明(只在有图时开,关了要还原)。"""
    fill = _panel_fill(win)
    for wdg in _iter_glass(win):
        try:
            cls = type(wdg).__name__
            vp = wdg.viewport() if hasattr(wdg, "viewport") else None
            if on:
                if wdg.property("_bd_ss") is None:
                    wdg.setProperty("_bd_ss", wdg.styleSheet())
                if vp is not None:
                    if wdg.property("_bd_vp_afb") is None:
                        wdg.setProperty("_bd_vp_afb", bool(vp.autoFillBackground()))
                    if wdg.property("_bd_vp_ss") is None:
                        wdg.setProperty("_bd_vp_ss", vp.styleSheet())
                # 自绘控件(RoundedLineEdit)自己在 paintEvent 里按 is_active() 铺半透明底:
                # 这里再给它一条背景规则,会盖成方角。
                if bool(wdg.property("roundedEdit")):
                    pass
                elif vp is not None:
                    # 带 viewport 的控件:底色画在一块垫在 viewport 底下的子控件上
                    # (见 _GlassLayer)—— 自带圆角,连 QSS padding 那圈也一起盖住;
                    # viewport 只留透明。
                    wdg.setStyleSheet("%s { background: transparent; }" % cls)
                    vp.setAutoFillBackground(False)
                    vp.setStyleSheet("background: transparent;")
                    _ensure_glass(wdg, max(1, _radius_of(wdg)))
                else:
                    wdg.setStyleSheet("%s { background: %s; border-radius: %dpx; }"
                                      % (cls, fill, _ENTRY_RADIUS))
            else:
                _drop_glass(wdg)
                old = wdg.property("_bd_ss")
                if old is not None:
                    wdg.setStyleSheet(str(old))
                    wdg.setProperty("_bd_ss", None)
                vss = wdg.property("_bd_vp_ss")
                if vss is not None:
                    wdg.setProperty("_bd_vp_ss", None)
                if vp is not None:
                    if vss is not None:
                        vp.setStyleSheet(str(vss))
                    was = wdg.property("_bd_vp_afb")
                    if was is not None:
                        vp.setAutoFillBackground(bool(was))
                        wdg.setProperty("_bd_vp_afb", None)
            wdg.update()
        except Exception:
            pass


def _refresh_active():
    """有没有图决定自绘控件铺不铺底色,变了就整窗重绘一次。"""
    global _ACTIVE
    _prune()
    want = any(bd.has_image() for _w, bd, _f in _INSTALLED)
    # 图片和视频互换时 want 不变，日志仍须按各自窗口的媒体类型刷新。
    for win, bd, _f in _INSTALLED:
        # 自选图片或视频生效时隐藏主窗插图。只在媒体状态变化时处理，不跟帧。
        scene = getattr(win, "_main_scene", None)
        if scene is not None:
            scene.setHidden(bd.has_image())
        if hasattr(win, "_set_log_video"):
            win._set_log_video(bd.is_video())
    if want != _ACTIVE:
        _ACTIVE = want
        for w, _bd, _f in _INSTALLED:
            _set_panels(w, want)
            try:
                w.update()
            except Exception:
                pass


def apply_to_all(path):
    """改图:写进配置 + 已装上的背景图立刻换图(不用重启)。"""
    selection = str(path or "")
    path = resolve_path(selection)
    _prune()
    try:
        save_raw_config({config_key(): selection})
    except Exception:
        pass
    for win, bd, _f in _INSTALLED:
        try:
            cfg = getattr(win, "config", None)
            if isinstance(cfg, dict):
                # 再次打开设置时用原选择，避免把示例误显示为自选文件。
                cfg[config_key()] = selection
        except Exception:
            pass
        bd.set_path(path)
        bd.sync_from_window()
        bd.update()
    _refresh_active()
    # 放大查看有独立的卡片合成层，不在主窗的 _INSTALLED 里。
    from ui.qt_card_surface import set_background_for_all
    set_background_for_all(path)


def set_offset_all(x, y):
    """只改画面(滑块拖动时用):不写盘,免得每动一像素就一次 JSON 读写。"""
    x, y = _clamp_off(x), _clamp_off(y)
    _prune()
    for win, bd, _f in _INSTALLED:
        try:
            cfg = getattr(win, "config", None)
            if isinstance(cfg, dict):
                # 同 apply_to_all:self.config 是启动快照,不同步就会被下次保存写回旧值
                cfg[offset_key()] = [x, y]
        except Exception:
            pass
        bd.set_offset(x, y)
        bd.update()
    from ui.qt_card_surface import set_offset_for_all
    set_offset_for_all(x, y)


def apply_offset(x, y):
    """改取景位置:写进配置 + 已装上的背景图立刻平移。"""
    x, y = _clamp_off(x), _clamp_off(y)
    try:
        save_raw_config({offset_key(): [x, y]})
    except Exception:
        pass
    set_offset_all(x, y)


def sync_fx_all():
    """特效档位切换后，立刻通知所有已挂载的动态壁纸暂停或续播。"""
    _prune()
    for _w, bd, _f in _INSTALLED:
        try:
            bd.sync_playback()
        except Exception:
            pass


def uninstall(win):
    _prune()
    for i, (w, bd, fit) in enumerate(list(_INSTALLED)):
        if w is win:
            host = win.centralWidget()
            if host is not None:
                host.removeEventFilter(fit)
            win.removeEventFilter(fit)
            try:
                bd.stop_media()
            except Exception:
                pass
            bd.set_path("")
            win._popup_source = None
            bd.setParent(None)
            bd.deleteLater()
            _INSTALLED.pop(i)
            scene = getattr(win, "_main_scene", None)
            if scene is not None:
                scene.setHidden(False)
            if hasattr(win, "_set_log_video"):
                win._set_log_video(False)
            _set_panels(win, False)
            _refresh_active()
            return


def pick_file(parent=None) -> str:
    """弹文件选择框(支持图片与动态视频);取消返回空串。"""
    start = current_path()
    d = str(QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.PicturesLocation) or "")
    title = "选择背景图片或视频"
    filt = _FILTERS
    try:
        from utils.i18n import tr as _tr
        title = _tr("选择背景图片或视频")
        filt = (
            "%s (%s %s);;%s (%s);;%s (%s)"
            % (
                _tr("图片与视频"), _IMAGE_GLOB, _VIDEO_GLOB,
                _tr("图片"), _IMAGE_GLOB,
                _tr("视频"), _VIDEO_GLOB,
            )
        )
    except Exception:
        pass
    f, _ = QtWidgets.QFileDialog.getOpenFileName(parent, title, d or start, filt)
    return str(f or "")
