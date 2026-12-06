# -*- coding: utf-8 -*-
"""主窗口背景图。

一张图铺在主界面最底层,上面压一层主题底色的纱(暗纱/亮纱)。挂法是把 Backdrop
当成 central widget 的**第一层子控件**:所有卡片(look.SectionFrame)都只画边线、
不填底色,输入框和日志框各有自己的不透明底色,所以图会从卡片内部透出来,
文字和日志区仍然清楚。

为什么不改窗口的 paintEvent: central widget 与它下面的布局都是透明控件,
只要在最底下放一个自己画图的子控件,就能拿到同样的效果,而不用碰
window.py(那是 Qt 侧改动最频繁的文件之一)。

为什么不做整窗半透明: 窗口一旦是 layered,DWM 会跳过自己的弹出/关闭/最小化动画
(见 ui/qt_main/winstyle.py 的说明),所以只能在窗口内部自绘。
"""
from __future__ import annotations

import math

from PySide6 import QtCore, QtGui, QtWidgets

from utils.config import load_raw_config, save_raw_config

#: 纱的浓度(0-255)。0 = 原图,255 = 完全是主题底色。55% 的图 + 45% 的底色,
#: 和四版效果图里被选中的 D 版一致。
VEIL_ALPHA = 120

#: 面板自己那层「半透明底」的浓度(0-255)。0 = 面板完全消失,255 = 实色。
#: 实测 QSS 的 rgba() 在控件/它的 viewport 上是**分档**的(alpha 40/90/140/190/230
#: 取样各不相同),所以面板可以做得既透又不像「没画」—— 图能看见,字也压得住。
PANEL_ALPHA = 170

#: 太大原图先缩到这个宽度再缓存,避免 8K 照片一张吃掉几百 MB
_MAX_SRC_W = 3840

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

_FILTERS = "图片 (*.png *.jpg *.jpeg *.webp *.bmp *.gif)"


def is_active() -> bool:
    """当前是否真的有背景图(供自绘控件决定铺不铺底色)。"""
    return _ACTIVE



def config_key() -> str:
    return "main_bg_image"


def current_path() -> str:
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


class Backdrop(QtWidgets.QWidget):
    """铺满父控件的背景图 + 纱。不接收鼠标事件,永远压在兄弟控件最下面。"""

    def __init__(self, parent=None, theme=None):
        super().__init__(parent)
        self._theme = dict(theme or {})
        self._path = ""
        self._off = [0, 0]
        self._src = QtGui.QPixmap()
        self._cache = QtGui.QPixmap()
        self._cache_key = None
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(QtCore.Qt.WA_NoSystemBackground, True)
        self.setAutoFillBackground(False)
        self.setFocusPolicy(QtCore.Qt.NoFocus)

    # -- 对外 --
    def path(self) -> str:
        return self._path

    def set_path(self, path) -> bool:
        """换图;路径为空或读不出来就退回纯底色。返回是否真的带上了图。"""
        path = str(path or "")
        if path == self._path and (path == "" or not self._src.isNull()):
            return not self._src.isNull()
        self._path = path
        self._src = QtGui.QPixmap()
        self._cache = QtGui.QPixmap()
        self._cache_key = None
        if path:
            pm = QtGui.QPixmap(path)
            if not pm.isNull() and pm.width() > _MAX_SRC_W:
                pm = pm.scaledToWidth(_MAX_SRC_W, QtCore.Qt.SmoothTransformation)
            self._src = pm
        self.update()
        return not self._src.isNull()

    def has_image(self) -> bool:
        return not self._src.isNull()

    def offset(self):
        return self._off[0], self._off[1]

    def set_offset(self, x=0, y=0):
        """平移取景(百分比)。缓存里存的是整张 cover 图,换位置只重绘、不重缩放。"""
        off = [_clamp_off(x), _clamp_off(y)]
        if off != self._off:
            self._off = off
            self.update()

    def set_theme(self, theme):
        theme = dict(theme or {})
        if theme != self._theme:
            self._theme = theme
            self._cache_key = None
            self.update()

    def sync_from_window(self):
        win = self.window()
        self.set_theme(getattr(win, "theme", None) or self._theme)

    # -- 绘制 --
    def _bg_color(self):
        return QtGui.QColor(self._theme.get("bg", "#1e1e1e") or "#1e1e1e")

    def _scaled(self):
        """cover 放大后的**整张**缓存位图(按设备像素比放大,高分屏不糊)。

        这里刻意不裁:裁了就只剩一个取景,滑块挪不动。位置在 paintEvent 里按
        overflow 算,拖动滑块因此不用重新缩放(几 MB 的图重缩放会卡)。
        """
        pm = self._src
        if pm.isNull():
            return pm
        dpr = float(self.devicePixelRatioF() or 1.0)
        tw = max(1, int(round(self.width() * dpr)))
        th = max(1, int(round(self.height() * dpr)))
        key = (self._path, tw, th, round(dpr, 3))
        if key == self._cache_key and not self._cache.isNull():
            return self._cache
        s = max(tw / max(1, pm.width()), th / max(1, pm.height()))
        sc = pm.scaled(max(tw, int(math.ceil(pm.width() * s))),
                       max(th, int(math.ceil(pm.height() * s))),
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
        fx = 0.5 + 0.5 * (self._off[0] / 100.0)
        fy = 0.5 + 0.5 * (self._off[1] / 100.0)
        return QtCore.QPointF(-over_w * fx, -over_h * fy)

    def paintEvent(self, _e):
        p = QtGui.QPainter(self)
        bg = self._bg_color()
        p.fillRect(self.rect(), bg)
        pm = self._scaled()
        if not pm.isNull():
            p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
            p.drawPixmap(self._draw_pos(pm), pm)
            veil = QtGui.QColor(bg)
            veil.setAlpha(VEIL_ALPHA)
            p.fillRect(self.rect(), veil)
        p.end()

    def resizeEvent(self, e):
        self._cache_key = None
        super().resizeEvent(e)


class _Fitter(QtCore.QObject):
    """替背景图盯住 central widget 的尺寸和主题变化。"""

    def __init__(self, win, bd):
        super().__init__(win)
        self._win = win
        self._bd = bd

    def eventFilter(self, obj, ev):
        t = ev.type()
        if t == QtCore.QEvent.Resize:
            self._bd.setGeometry(obj.rect())
            self._bd.lower()
        elif t == QtCore.QEvent.StyleChange:
            self._bd.sync_from_window()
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
    _INSTALLED.append((win, bd, fit))
    _refresh_active()
    _set_panels(win, _ACTIVE)
    return bd


def _panel_fill(win):
    """面板那层半透明底:主题底色 + PANEL_ALPHA。"""
    try:
        th = getattr(win, "theme", None) or {}
        c = QtGui.QColor(str(th.get("bg") or "#2e2e2e"))
    except Exception:
        c = QtGui.QColor("#2e2e2e")
    if not c.isValid():
        c = QtGui.QColor("#2e2e2e")
    return "rgba(%d, %d, %d, %d)" % (c.red(), c.green(), c.blue(), PANEL_ALPHA)


def panel_color(win):
    """面板那层半透明底(颜色对象)。垫在 viewport 底下的 _GlassLayer 用它。"""
    try:
        th = getattr(win, "theme", None) or {}
        c = QtGui.QColor(str(th.get("bg") or "#2e2e2e"))
    except Exception:
        c = QtGui.QColor("#2e2e2e")
    if not c.isValid():
        c = QtGui.QColor("#2e2e2e")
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
            # 让开 1px 边框,自己再按内圆角画
            self.setGeometry(host.rect().adjusted(1, 1, -1, -1))

    def paintEvent(self, event):
        if not _ACTIVE:
            return
        p = QtGui.QPainter(self)
        try:
            p.setRenderHint(QtGui.QPainter.Antialiasing, True)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(panel_color(self.window()))
            r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            p.drawRoundedRect(r, self._radius, self._radius)
        finally:
            p.end()


class _GlassFitter(QtCore.QObject):
    """窗口一改大小/布局,面板底要跟着走。"""

    def __init__(self, host, layer):
        super().__init__(host)
        self._host = host
        self._layer = layer

    def eventFilter(self, obj, ev):
        if obj is self._host and ev.type() in (QtCore.QEvent.Resize, QtCore.QEvent.Show):
            self._layer.sync()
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
                    _ensure_glass(wdg, max(1, _radius_of(wdg) - 1))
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
    want = any(bd.has_image() for _w, bd, _f in _INSTALLED)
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
    path = str(path or "")
    try:
        save_raw_config({config_key(): path})
    except Exception:
        pass
    for win, bd, _f in _INSTALLED:
        try:
            cfg = getattr(win, "config", None)
            if isinstance(cfg, dict):
                # 主窗口的 self.config 是启动快照,任何一次 save_config 都会把它整份写回,
                # 所以这里必须同步更新,否则下一次保存会把新路径改回旧值。
                cfg[config_key()] = path
        except Exception:
            pass
        bd.set_path(path)
        bd.sync_from_window()
        bd.update()
    _refresh_active()


def set_offset_all(x, y):
    """只改画面(滑块拖动时用):不写盘,免得每动一像素就一次 JSON 读写。"""
    x, y = _clamp_off(x), _clamp_off(y)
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


def apply_offset(x, y):
    """改取景位置:写进配置 + 已装上的背景图立刻平移。"""
    x, y = _clamp_off(x), _clamp_off(y)
    try:
        save_raw_config({offset_key(): [x, y]})
    except Exception:
        pass
    set_offset_all(x, y)


def uninstall(win):
    for i, (w, bd, fit) in enumerate(list(_INSTALLED)):
        if w is win:
            host = win.centralWidget()
            if host is not None:
                host.removeEventFilter(fit)
            win.removeEventFilter(fit)
            bd.setParent(None)
            bd.deleteLater()
            _INSTALLED.pop(i)
            _set_panels(win, False)
            _refresh_active()
            return


def pick_file(parent=None) -> str:
    """弹文件选择框;取消返回空串。"""
    start = current_path()
    d = str(QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.PicturesLocation) or "")
    title = "选择背景图"
    try:
        from utils.i18n import tr as _tr
        title = _tr("选择背景图")
    except Exception:
        pass
    f, _ = QtWidgets.QFileDialog.getOpenFileName(parent, title, d or start, _FILTERS)
    return str(f or "")
