# ui/qt_main/look.py
"""Qt 主界面的外观层:数值全部取自 Tk 版自绘控件的实测,不另起炉灶。

对照来源(都在 Tk 侧,这里只读不改):
  · 渐变按钮   utils/helpers.create_gradient_button:圆角 8、高 30、9 号粗体、
               上下渐变 c0→c1,悬停两个色标各 +40,禁用是单色面 tone(底,0.14)/字 tone(底,0.68)
  · 圆角输入框 utils/helpers.RoundedEntry:圆角 12、高 30、内边距 9、
               描边 深 #4a4a4a / 浅 #c8c8c8,聚焦 深 #64b5f6 / 浅 #4a90d9
  · 文本区     RoundedTextArea:圆角 8
  · 区块框     tk.LabelFrame / tk.Frame(relief=RIDGE):Tk 自己算的 2px 立体边
               (亮 = max(1.4c, (255+c)/2),暗 = 0.6c,按 16 位通道算;已和截图逐像素对过)

⚠ 这里不能 import tkinter,也不能 import utils.helpers / ui.mw_common(它们顶层 import tkinter)。
纯函数(颜色、QSS)不依赖 Qt,方便单测;控件类(SectionFrame / WarningBanner)才用 PySide6。
"""
import math

from PySide6 import QtCore, QtGui, QtWidgets

from ui.qt_main import backdrop

# ---- 按钮配色(ui/mw_common.py 的 _BTN_*,以及顶栏两颗图标按钮的色) ----
BTN_NEUTRAL = ("#1e88e5", "#42a5f5")      # 查看 / 检查 / 打开 / 浏览
BTN_ADD = ("#43a047", "#66bb6a")          # 添加 / 导入 / 扫描
BTN_DANGER = ("#e53935", "#ff5252")       # 清空 / 定位错误
BTN_TOOL = ("#546e7a", "#78909c")         # 设置(齿轮)
BTN_THEME = ("#8e24aa", "#ab47bc")        # 主题切换
BTN_PIN = ("#90a4ae", "#607d8b")          # 底栏 📌(Tk: 30×20 胶囊,8 号字)
BTN_LOG = ("#607d8b", "#78909c")          # 「打开完整日志」(Tk create_log_button 的灰蓝)
KIND_COLORS = {
    "neutral": BTN_NEUTRAL,
    "add": BTN_ADD,
    "danger": BTN_DANGER,
    "tool": BTN_TOOL,
    "theme": BTN_THEME,
    "log": BTN_LOG,
    "pin": BTN_PIN,
}
# 旧的 Qt 语义名 → 新的三色 + 工具色(调用方不用一起改)
KIND_ALIASES = {
    "import": "add", "scan": "add",
    "view": "neutral", "open": "neutral", "history": "neutral",
    "clear": "danger", "warn": "danger",
}

BTN_RADIUS = 8
BTN_HEIGHT = 30          # Tk 渐变按钮统一高 30(create_gradient_button height=30)
ENTRY_HEIGHT = 30        # RoundedEntry height=30
ENTRY_RADIUS = 12
AREA_RADIUS = 8


# ======================================================================
# 颜色工具(和 utils/helpers.py 同名同算法;那边 import tkinter,这里重写一份)
# ======================================================================
def _rgb(h):
    h = str(h).lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _hex(r, g, b):
    return "#%02x%02x%02x" % (max(0, min(255, int(r))), max(0, min(255, int(g))),
                              max(0, min(255, int(b))))


def mix_white(h, k=0.283):
    """向白混 k(同 Tk create_gradient_button 的 _brighten:0.30×1.18×4/5 = 28.3%)。

    注意这**不是**每通道 +40：+40 在蓝色上会明显更艳、红色更偏橙，和 Tk 观感对不上。
    """
    r, g, b = _rgb(h)
    return _hex(*(round(c + (255 - c) * k) for c in (r, g, b)))


def lighten(h, amount=40):
    """悬停时每个色标整体提亮(同 helpers.lighten_color)。"""
    r, g, b = _rgb(h)
    return _hex(r + amount, g + amount, b + amount)


def shade(h, amount):
    """整体加减一个值,负数变暗(同 helpers._shade)。"""
    r, g, b = _rgb(h)
    return _hex(r + amount, g + amount, b + amount)


def tone(bg, t):
    """往 bg 的"反色方向"混 t:深底往白、浅底往黑(同 helpers._tone)。禁用控件的面/字色用它。"""
    try:
        r, g, b = _rgb(bg)
    except Exception:
        return "#c8c8c8" if t < 0.4 else "#707070"
    lum = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
    tgt = 255 if lum < 0.5 else 0
    return _hex(*(round(c + (tgt - c) * t) for c in (r, g, b)))


def is_dark(theme):
    try:
        r, g, b = _rgb((theme or {}).get("bg", "#f0f0f0"))
    except Exception:
        return False
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0 < 0.5


def three_d_shades(bg):
    """Tk 画 3D 边用的(亮, 暗)两色,算法照 tk3d.c(16 位通道,最后右移 8 位)。

    亮 = max(1.4c, (65535+c)/2);暗 = 0.6c。深底 #2e2e2e → (#979797, #1b1b1b),
    和 Tk 实际画出来的像素一致;浅底 #f0f0f0 → (#ffffff, #909090)。
    """
    light, dark = [], []
    for c8 in _rgb(bg):
        c = c8 * 257
        hi = max(min(65535, 14 * c // 10), (65535 + c) // 2)
        light.append(hi >> 8)
        dark.append((60 * c // 100) >> 8)
    return _hex(*light), _hex(*dark)


def _ui_dpr():
    """屏幕缩放。look 不能 import grad_button（那边反过来 import look），这里自己取一份。"""
    try:
        app = QtWidgets.QApplication.instance()
        if app is not None:
            scr = app.primaryScreen()
            if scr is not None:
                return max(0.5, float(scr.devicePixelRatio()))
    except Exception:
        pass
    return 1.0


def entry_h():
    """输入框的**逻辑**高度：Tk 的 RoundedEntry 是 30 物理像素，换算后要让
    高 × 缩放 尽量落在整设备像素上。

    Qt 按逻辑像素排版、按设备像素绘制。30 逻辑在 125% 缩放下是 37.5 个设备像素，
    边框于是落在半像素上：顶边亮、底边被冲淡，圆角下半圈还会被裁掉一块
    （用户看到的「高亮框有时候有隐藏瑕疵」，只在 125% / 175% 这类分数缩放出现）。
    取 30/缩放 就同时解决对齐和 Tk 尺寸一致两件事。
    """
    try:
        h = int(round(float(ENTRY_HEIGHT) / _ui_dpr()))
    except Exception:
        h = int(ENTRY_HEIGHT)
    return max(12, h)


def entry_border(theme, focus=False):
    """圆角输入框 / 文本区的描边色(同 RoundedEntry._render)。"""
    dark = is_dark(theme)
    if focus:
        if (theme or {}).get("theme_accent"):
            return theme["card_sel_bar"]
        return "#64b5f6" if dark else "#4a90d9"
    return "#4a4a4a" if dark else (theme or {}).get("border", "#c8c8c8")


def aligned_panel_rect(painter, rect):
    """让底色与描边共用 QWidget 裁剪边界，包括父控件的分数像素偏移。"""
    xf = painter.deviceTransform()
    bounds = xf.mapRect(QtCore.QRectF(rect))
    # Qt 分别取整起点和终点。向内取整会在下沿或右沿留下半透明的余色，
    # 只舍入宽高也会在原点落在半像素时差一行。
    start = bounds.topLeft().toPoint()
    end = bounds.bottomRight().toPoint()
    device = painter.device()
    if isinstance(device, (QtGui.QImage, QtGui.QPixmap)):
        # 离屏画布常按 round(逻辑尺寸 * DPR) 分配，恰好半像素时可能比 Qt 少一列或行。
        if 0 < bounds.right() - device.width() <= .5:
            end.setX(device.width())
        if 0 < bounds.bottom() - device.height() <= .5:
            end.setY(device.height())
    inverse, ok = xf.inverted()
    if not ok:
        return QtCore.QRectF()
    return inverse.mapRect(QtCore.QRectF(QtCore.QPointF(start), QtCore.QPointF(end)))


def draw_physical_rounded_border(painter, rect, radius, color, width=1, *, fill=None):
    """在对齐的外沿内画整设备像素的描边，可同时填充卡片底色。"""
    bounds = aligned_panel_rect(painter, rect)
    if bounds.isEmpty():
        return
    xf = painter.deviceTransform()
    stroke = max(1, round(width)) / math.hypot(xf.m11(), xf.m12())
    inner = bounds.adjusted(stroke, stroke, -stroke, -stroke)
    # 用内外两圈相减，避开细画笔的半像素中心线在分数缩放下产生的混色。
    ring = QtGui.QPainterPath()
    ring.addRoundedRect(bounds, radius, radius)
    painter.save()
    try:
        painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
        if fill is not None:
            painter.fillPath(ring, fill)
        if not inner.isEmpty():
            r = max(0.0, radius - stroke)
            ring.addRoundedRect(inner, r, r)
        painter.fillPath(ring, QtGui.QColor(color))
    finally:
        painter.restore()


class _EditBorder(QtWidgets.QWidget):
    """QTextEdit 的描边覆盖层：QAbstractScrollArea 自己的 paintEvent 画不到边框区，
    所以单独垫一层子控件放在 viewport 下面。"""

    def __init__(self, host):
        super().__init__(host)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(QtCore.Qt.WA_NoSystemBackground, True)
        self.setAutoFillBackground(False)
        host.installEventFilter(self)
        vp = host.viewport() if hasattr(host, "viewport") else None
        if vp is not None:
            vp.installEventFilter(self)
        self.sync()
        self.show()
        self.lower()

    def sync(self):
        host = self.parentWidget()
        if host is not None and self.geometry() != host.rect():
            self.setGeometry(host.rect())

    def eventFilter(self, obj, event):
        t = event.type()
        if t in (QtCore.QEvent.Resize, QtCore.QEvent.Show):
            self.sync()
            self.update()
        elif t in (QtCore.QEvent.FocusIn, QtCore.QEvent.FocusOut,
                   QtCore.QEvent.StyleChange, QtCore.QEvent.PaletteChange,
                   QtCore.QEvent.DevicePixelRatioChange):
            self.update()
        return False

    def paintEvent(self, event):
        host = self.parentWidget()
        if host is None:
            return
        th = getattr(host.window(), "theme", None)
        focus = host.hasFocus()
        p = QtGui.QPainter(self)
        try:
            draw_physical_rounded_border(p, QtCore.QRectF(self.rect()), AREA_RADIUS,
                                         entry_border(th, focus=focus), 2 if focus else 1)
        finally:
            p.end()


def attach_edit_border(widget):
    """给 QTextEdit 挂上物理像素描边覆盖层（失焦 1px、聚焦 2px）。幂等。"""
    layer = getattr(widget, "_bd_border", None)
    if layer is not None:
        return layer
    widget.setProperty("physicalBorder", True)
    layer = _EditBorder(widget)
    widget._bd_border = layer
    return layer


# ======================================================================
# QSS
# ======================================================================
def _grad(c0, c1):
    return ("qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 %s,stop:1 %s)" % (c0, c1))


def button_rules(theme):
    """各语义渐变按钮的 QSS(用 [kind="…"] 属性选择器,切主题只要重设一次全局 QSS)。"""
    bg = (theme or {}).get("bg", "#f0f0f0")
    dis_face, dis_fg = tone(bg, 0.14), tone(bg, 0.68)
    out = []
    for kind, (c0, c1) in KIND_COLORS.items():
        out.append(
            'QPushButton[tone="%(k)s"]{background:%(n)s;color:#ffffff;font-weight:bold;'
            'font-family:"Microsoft YaHei";font-size:9pt;'
            'border:none;border-radius:%(r)dpx;padding:0 9px;min-height:%(ht)dpx;max-height:%(ht)dpx;}'
            'QPushButton[tone="%(k)s"]:hover{background:%(h)s;}'
            # 按下不变暗(Tk 只下沉不改面色);这里保持悬停亮面
            'QPushButton[tone="%(k)s"]:pressed{background:%(h)s;}'
            # 禁用:单色面 + 暗字(同 Tk _disabled_face/_disabled_fg),必须排在 hover 之后
            'QPushButton[tone="%(k)s"]:disabled{background:%(df)s;color:%(dg)s;}'
            % {"k": kind, "r": BTN_RADIUS, "ht": BTN_HEIGHT, "n": _grad(c0, c1),
               "h": _grad(mix_white(c0), mix_white(c1)),
               "df": dis_face, "dg": dis_fg})
    # 只有普通 QPushButton 走这里;自绘按钮见 grad_button.py
    out.append('QPushButton[kind="log"]{min-height:28px;max-height:28px;}')
    out.append('QPushButton[kind="pin"]{min-height:20px;max-height:20px;min-width:30px;max-width:30px;'
               'padding:0;font-size:8pt;}')
    out.append('QPushButton[iconOnly="true"]{padding:0;min-height:34px;max-height:34px;'
               'min-width:34px;max-width:34px;font-size:15pt;}')
    # 主操作行的高按钮（同 Tk 的 btn_h = 44）:必须排在 kind 规则之后,
    # 否则 kind 规则里的 min/max-height:30 会把 setFixedHeight 压回去。
    out.append('QPushButton[tall="true"]{min-height:44px;max-height:44px;}')
    # 自绘渐变按钮（GradientButton）的高度完全由它自己的 setFixedHeight 决定，
    # 不能被上面 kind 规则的 30px 下限撑高——否则 28 高的快捷链接、20 高的 📌
    # 全会被撑到 30，圆角与内部留白也跟着错位。
    out.append('QPushButton[grad="true"]{min-height:0px;max-height:16777215px;'
               'background:transparent;border:none;}')
    return "".join(out)


_TIP_BLUR = 10
_TIP_OFFSET = 2


def _fade_tooltip(tip):
    """原地淡入透明提示框，避免 Qt 用不透明的临时窗口展开截图。"""
    from ui.qt_frame_anim import FrameAnim
    from utils import fx

    app = QtWidgets.QApplication
    animate, fade = QtCore.Qt.UI_AnimateTooltip, QtCore.Qt.UI_FadeTooltip
    roll_on, fade_on = app.isEffectEnabled(animate), app.isEffectEnabled(fade)
    if not (roll_on or fade_on):
        return

    # Qt 在绑定来源样式之后才选过渡方式。只在本次 showText 内绕过它，
    # 下一轮事件立即恢复，避免影响其他窗口的原生提示。
    app.setEffectEnabled(fade, False)
    app.setEffectEnabled(animate, False)

    def restore():
        app.setEffectEnabled(animate, roll_on)
        app.setEffectEnabled(fade, fade_on)

    QtCore.QTimer.singleShot(0, restore)
    if fx.anim_scale() <= 0:
        return
    anim = FrameAnim(tip)
    anim.setDuration(fx.ms(120))
    anim.setEasingCurve(QtCore.QEasingCurve.OutCubic)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.valueChanged.connect(tip.setWindowOpacity)
    tip.setWindowOpacity(0.0)
    anim.start()


def decorate_tooltip(tip, window):
    """Qt 将来源控件的样式表绑定到提示框时，先启用透明外沿。"""
    if tip.testAttribute(QtCore.Qt.WA_WState_Created) or tip.graphicsEffect() is not None:
        return
    # Windows 的提示框没有 parentWidget，Qt 通过此属性关联 QSS 来源。
    # 若平台未提供它，首次 Resize 时按实际留出的阴影空间判断。
    source = tip.property("_q_stylesheet_parent") or tip.parentWidget()
    if isinstance(source, QtWidgets.QWidget):
        # 子对话框继承主窗的 QSS，但 window() 只会返回最近的顶层窗口。
        owner = source.window()
        while owner is not None and owner is not window:
            owner = owner.parentWidget()
        if owner is None:
            return
    elif tip.contentsMargins().left() < _TIP_BLUR:
        return
    # Windows 需要无边框和透明背景同时生效，否则圆角外仍会露出矩形底。
    tip.setWindowFlags(tip.windowFlags() | QtCore.Qt.FramelessWindowHint
                       | QtCore.Qt.NoDropShadowWindowHint)
    tip.setAttribute(QtCore.Qt.WA_TranslucentBackground)
    shadow = QtWidgets.QGraphicsDropShadowEffect(tip)
    shadow.setBlurRadius(_TIP_BLUR)
    shadow.setOffset(0, _TIP_OFFSET)
    shadow.setColor(QtGui.QColor(0, 0, 0, 95))
    tip.setGraphicsEffect(shadow)
    if QtWidgets.QApplication.platformName() == "windows":
        _fade_tooltip(tip)


def build_qss(theme):
    """主窗口的全局样式表。键名全部来自 utils/theme.py,缺键用浅色主题的值兜底。"""
    t = theme or {}
    g = t.get
    bd = entry_border(t)
    bd_focus = entry_border(t, focus=True)
    sel_bg = g("text_sel_bg", g("ttk_select_bg", "#d0d0d0"))
    sel_fg = g("text_sel_fg", g("ttk_select_fg", "#000000"))
    accent_fill = g("accent_fill", g("card_sel_bar", "#2f7fd1"))
    return f"""
        QMainWindow {{
            background: {g("bg", "#f0f0f0")};
            color: {g("fg", "#000")};
        }}
        QLabel {{
            color: {g("fg", "#000")};
        }}
        QLineEdit {{
            background: {g("entry_bg", "#fff")};
            color: {g("entry_fg", "#000")};
            border: 1px solid {bd};
            border-radius: {ENTRY_RADIUS}px;
            padding: 0 9px;
            font-size: 10pt;              /* 同 Tk RoundedEntry 默认 10 号 */
            min-height: {entry_h() - 2}px;
            max-height: {entry_h() - 2}px;
            selection-background-color: {sel_bg};
            selection-color: {sel_fg};
        }}
        QLineEdit:focus {{
            /* 只换颜色、不改宽度：改宽度会让边框盒胀 2 逻辑像素，
               分数缩放下重新落到半像素，聚焦的一瞬间框还会变形状。Tk 也只换描边色。 */
            border: 1px solid {bd_focus};
        }}
        /* 自绘圆角输入框（ui/qt_main/rounded_edit.py）：背景、圆角、内边距和描边都由
           控件自己按**物理像素**画，这里只留字号/文字色/选区色和总高。
           高度不含边框（border 已让出去），所以直接用 entry_h() 而不是 entry_h()-2。
           放这条是为了让 125% / 150% 缩放下描边正好是 1 / 2 个设备像素（Tk 的规格），
           而 QSS 的 px 是逻辑像素、还会取整，做不到。
           ⚠ 必须把聚焦等状态一起列上：Qt 会把带状态的选择器优先算，
              只写普通属性选择器压不住上面那条聚焦规则，聚焦时仍会画一圈方形描边
              （实测左上角整行都是边框色）。 */
        QLineEdit[roundedEdit="true"],
        QLineEdit[roundedEdit="true"]:focus,
        QLineEdit[roundedEdit="true"]:hover,
        QLineEdit[roundedEdit="true"]:disabled,
        QLineEdit[roundedEdit="true"]:read-only {{
            background: transparent;
            border: none;
            padding: 0;
            min-height: {entry_h()}px;
            max-height: {entry_h()}px;
        }}
        QLineEdit#pathEdit {{
            color: {g("data_fg", g("entry_fg", "#000"))};
        }}
        QLineEdit#worldEdit {{
            color: {g("data_id_fg", g("entry_fg", "#000"))};
        }}
        QTextEdit {{
            background: {g("text_bg", "#fff")};
            color: {g("text_fg", "#000")};
            border: 1px solid {bd};
            border-radius: {AREA_RADIUS}px;
            /* 上内边距单独压到 2px:QSS 的 padding 之外还叠着文档边距(4px)和首行
               字形自带的行顶留空(10pt 下约 6px),四边都给 8px 时实测"上 24 / 左 17"
               设备像素,框看起来没把文字框正。压掉这段后 上 16 / 左 17,四边观感一致。 */
            padding: 2px {AREA_RADIUS}px {AREA_RADIUS}px {AREA_RADIUS}px;
            font-size: 10pt;
            selection-background-color: {sel_bg};
            selection-color: {sel_fg};
        }}
        QTextEdit#modListEdit, QTextEdit#configListEdit, QTextEdit#extraListEdit {{
            font-family: "Microsoft YaHei Light";   /* Tk: ("微软雅黑 Light", 10) */
        }}
        QTextEdit#logEdit {{
            background: {g("log_bg", g("text_bg", "#fff"))};
            color: {g("log_fg", g("text_fg", "#000"))};
            font-family: "Microsoft YaHei UI";      /* Tk log_font(): YaHei UI 10 */
        }}
        QTextEdit#modListEdit QScrollBar:vertical,
        QTextEdit#configListEdit QScrollBar:vertical,
        QTextEdit#extraListEdit QScrollBar:vertical,
        QTextEdit#logEdit QScrollBar:vertical {{
            background: {g("bg", "#f0f0f0")};
            width: 12px;
            margin: 0;
            border: none;
        }}
        QTextEdit#modListEdit QScrollBar:horizontal,
        QTextEdit#configListEdit QScrollBar:horizontal,
        QTextEdit#extraListEdit QScrollBar:horizontal,
        QTextEdit#logEdit QScrollBar:horizontal {{
            background: {g("bg", "#f0f0f0")};
            height: 12px;
            margin: 0;
            border: none;
        }}
        QTextEdit#modListEdit QScrollBar::handle:vertical,
        QTextEdit#configListEdit QScrollBar::handle:vertical,
        QTextEdit#extraListEdit QScrollBar::handle:vertical,
        QTextEdit#logEdit QScrollBar::handle:vertical,
        QTextEdit#modListEdit QScrollBar::handle:horizontal,
        QTextEdit#configListEdit QScrollBar::handle:horizontal,
        QTextEdit#extraListEdit QScrollBar::handle:horizontal,
        QTextEdit#logEdit QScrollBar::handle:horizontal {{
            background: {g("button_bg", "#e0e0e0")};
            border-radius: 5px;
            min-height: 22px;
            min-width: 22px;
        }}
        QTextEdit#modListEdit QScrollBar::handle:hover,
        QTextEdit#configListEdit QScrollBar::handle:hover,
        QTextEdit#extraListEdit QScrollBar::handle:hover,
        QTextEdit#logEdit QScrollBar::handle:hover {{
            background: {g("hover_bg", "#e9eef5")};
        }}
        QTextEdit#modListEdit QScrollBar::add-line,
        QTextEdit#modListEdit QScrollBar::sub-line,
        QTextEdit#configListEdit QScrollBar::add-line,
        QTextEdit#configListEdit QScrollBar::sub-line,
        QTextEdit#extraListEdit QScrollBar::add-line,
        QTextEdit#extraListEdit QScrollBar::sub-line,
        QTextEdit#logEdit QScrollBar::add-line,
        QTextEdit#logEdit QScrollBar::sub-line {{
            width: 0;
            height: 0;
            border: none;
            background: transparent;
        }}
        QTextEdit#modListEdit QScrollBar::add-page,
        QTextEdit#modListEdit QScrollBar::sub-page,
        QTextEdit#configListEdit QScrollBar::add-page,
        QTextEdit#configListEdit QScrollBar::sub-page,
        QTextEdit#extraListEdit QScrollBar::add-page,
        QTextEdit#extraListEdit QScrollBar::sub-page,
        QTextEdit#logEdit QScrollBar::add-page,
        QTextEdit#logEdit QScrollBar::sub-page {{
            background: transparent;
        }}
        QPushButton {{
            background: {g("button_bg", "#e0e0e0")};
            color: {g("button_fg", "#000")};
            border: none;
            border-radius: {BTN_RADIUS}px;
            padding: 0 14px;
            min-height: {BTN_HEIGHT}px;
        }}
        QPushButton:hover {{
            background: {g("hover_bg", "#e9eef5")};
        }}
        {button_rules(t)}
        QGroupBox {{
            border: 1px solid {g("muted_fg", "#888")};
            border-radius: 6px;
            margin-top: 10px;
            padding-top: 8px;
            font-weight: bold;
        }}
        QGroupBox::title {{
            subcontrol-origin: margin;
            subcontrol-position: top left;
            left: 10px;
            padding: 0 4px;
            color: {g("accent_fg", g("fg", "#000"))};
        }}
        QTabWidget::pane {{
            border: 1px solid {g("muted_fg", "#888")};
            border-radius: 4px;
            top: -1px;
        }}
        QTabBar::tab {{
            background: {g("button_bg", "#e0e0e0")};
            color: {g("fg", "#000")};
            padding: 6px 14px;
            border: 1px solid {g("muted_fg", "#888")};
            border-bottom: none;
            border-top-left-radius: 4px;
            border-top-right-radius: 4px;
        }}
        QTabBar::tab:selected {{
            background: {g("text_bg", "#fff")};
            color: {g("accent_fg", g("fg", "#000"))};
        }}
        QProgressBar {{
            border: 1px solid {g("muted_fg", "#888")};
            border-radius: 4px;
            text-align: center;
            background: {g("text_bg", "#fff")};
            color: {g("fg", "#000")};
        }}
        QProgressBar::chunk {{
            background: {g("card_sel_bar", "#2f7fd1")};
            border-radius: 3px;
        }}
        QCheckBox {{
            color: {g("fg", "#000")};
            spacing: 6px;
        }}
        /* ---- 现代材质：只改 Qt 自有控件的观感，不动版式与尺寸 ---- */
        QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus {{
            /* 宽度与失焦态保持一致（1px），只换颜色 —— 理由同上一条。 */
            border: 1px solid {bd_focus};
        }}
        /* 仅挂了 _EditBorder 的清单和日志使用透明占位，普通文本框保留焦点提示。 */
        QTextEdit[physicalBorder="true"], QTextEdit[physicalBorder="true"]:focus {{
            border: 1px solid transparent;
        }}
        /* 顶层窗口外的阴影会被裁掉，在透明外沿给 decorate_tooltip 留出空间。 */
        QToolTip {{
            background: {g("entry_bg", "#fff")};
            color: {g("entry_fg", "#000")};
            border: 1px solid {lighten(bd, 10)};
            border-radius: 9px;
            margin: {_TIP_BLUR - _TIP_OFFSET}px {_TIP_BLUR}px {_TIP_BLUR + _TIP_OFFSET}px;
            padding: 5px 9px;
        }}
        QListWidget, QTreeWidget {{
            background: {g("entry_bg", "#fff")};
            color: {g("entry_fg", "#000")};
            border: 1px solid {tone(g("entry_bg", "#fff"), 0.10)};
            border-radius: 10px;
            outline: 0;
            padding: 4px;
        }}
        QListWidget::item, QTreeWidget::item {{
            border-radius: 6px;
            padding: 4px 6px;
        }}
        QListWidget::item:hover, QTreeWidget::item:hover {{
            background: {g("hover_bg", "#e9eef5")};
        }}
        QListWidget::item:selected, QTreeWidget::item:selected {{
            background: {accent_fill};
            color: {g("accent_ink", "#ffffff")};
        }}
        QListWidget QScrollBar:vertical, QTreeWidget QScrollBar:vertical,
        QScrollArea QScrollBar:vertical {{
            background: transparent;
            width: 10px;
            margin: 2px;
        }}
        QListWidget QScrollBar::handle:vertical, QTreeWidget QScrollBar::handle:vertical,
        QScrollArea QScrollBar::handle:vertical {{
            background: {tone(g("bg", "#f0f0f0"), 0.18)};
            border-radius: 5px;
            min-height: 28px;
        }}
        QListWidget QScrollBar::handle:vertical:hover, QTreeWidget QScrollBar::handle:vertical:hover,
        QScrollArea QScrollBar::handle:vertical:hover {{
            background: {tone(g("bg", "#f0f0f0"), 0.30)};
        }}
        QListWidget QScrollBar::add-line, QListWidget QScrollBar::sub-line,
        QTreeWidget QScrollBar::add-line, QTreeWidget QScrollBar::sub-line,
        QScrollArea QScrollBar::add-line, QScrollArea QScrollBar::sub-line {{
            height: 0;
            border: none;
            background: transparent;
        }}
        QHeaderView::section {{
            background: {g("ttk_bg", "#f0f0f0")};
            color: {g("ttk_fg", g("fg", "#000"))};
            border: none;
            border-right: 1px solid {tone(g("entry_bg", "#fff"), 0.10)};
            padding: 4px 6px;
            font-weight: 600;
        }}
        QProgressBar {{
            border-radius: 8px;
        }}
        QProgressBar::chunk {{
            background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                stop:0 {lighten(g("card_sel_bar", "#2f7fd1"), 18)},
                stop:1 {shade(g("card_sel_bar", "#2f7fd1"), -12)});
            border-radius: 7px;
        }}
        QTabBar::tab {{
            border: none;
            border-radius: 10px;
            margin-right: 4px;
            padding: 6px 14px;
        }}
        QTabBar::tab:hover {{
            background: {lighten(g("button_bg", "#e0e0e0"), 40)};
        }}
        QTabBar::tab:selected {{
            background: {accent_fill};
            color: {g("accent_ink", "#ffffff")};
        }}
        QComboBox, QSpinBox, QDoubleSpinBox {{
            background: {g("entry_bg", "#fff")};
            color: {g("entry_fg", "#000")};
            border: 1px solid {bd};
            border-radius: 8px;
            padding: 2px 8px;
            min-height: 24px;
        }}
        QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{
            border-color: {bd_focus};
        }}
        QComboBox QAbstractItemView {{
            background: {g("entry_bg", "#fff")};
            color: {g("entry_fg", "#000")};
            border: 1px solid {bd};
            border-radius: 8px;
            selection-background-color: {accent_fill};
            selection-color: {g("accent_ink", "#ffffff")};
        }}
    """


def menu_qss(theme):
    """弹出菜单的样式（「＋ 常用目录 ▾」这类主界面下拉）。

    QMenu 默认吃系统/调色板，主界面自己的 QSS 管不到它：深色主题下看着还算像样，
    切到浅色就退回一个白底方框，和这套自绘控件的圆角/间距完全不搭。
    这里显式给一套跟随主题的卡片样式；配合 WA_TranslucentBackground + 无边框，
    圆角才是真圆角（否则四角会漏出黑底）。
    """
    t = theme or {}
    g = t.get
    edge = tone(g("entry_bg", "#ffffff"), 0.16)
    return f"""
        QMenu {{
            background: {g("entry_bg", "#ffffff")};
            color: {g("fg", "#000000")};
            border: 1px solid {edge};
            border-radius: 10px;
            padding: 6px;
        }}
        QMenu::item {{
            padding: 6px 18px 6px 12px;
            border-radius: 6px;
            background: transparent;
        }}
        QMenu::item:selected {{
            background: {g("accent_fill", g("card_sel_bar", "#2f7fd1"))};
            color: {g("accent_ink", "#ffffff")};
        }}
        QMenu::item:disabled {{
            color: {g("muted_fg", "#888888")};
            background: transparent;
        }}
        QMenu::separator {{
            height: 1px;
            background: {edge};
            margin: 4px 8px;
        }}
    """


def style_menu(menu, theme):
    """把弹出菜单按当前主题打扮好（调用方应在每次弹出前调一次，主题切换后自然跟上）。"""
    menu.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
    menu.setWindowFlags(menu.windowFlags() | QtCore.Qt.FramelessWindowHint
                        | QtCore.Qt.NoDropShadowWindowHint)
    menu.setStyleSheet(menu_qss(theme))
    return menu


def kind_for(name):
    """把任意语义名收成 KIND_COLORS 里的键;认不出来返回 None(= 用通用按钮样式)。"""
    name = KIND_ALIASES.get(name, name)
    return name if name in KIND_COLORS else None


def style_button(btn, kind, icon_only=False):
    """给按钮挂语义色。样式本身在全局 QSS 里,这里只设属性并重新套样式。"""
    kind = kind_for(kind)
    btn.setProperty("kind", kind or "")
    # QSS 用 [tone=…] 选:自绘按钮只设 kind、不设 tone,于是不会被这套几何覆盖
    btn.setProperty("tone", kind or "")
    btn.setProperty("iconOnly", bool(icon_only))
    if kind:
        btn.setCursor(QtCore.Qt.PointingHandCursor)
    st = btn.style()
    st.unpolish(btn)
    st.polish(btn)
    btn.update()


# ======================================================================
# Tk 风格的 2px 立体边(groove / ridge)
# ======================================================================
def draw_3d_border(painter, rect, bg, relief="groove", width=2):
    """沿 rect 画 Tk 的 groove / ridge 边(width 为偶数,外半圈 + 内半圈各 width/2)。

    groove:外半圈 左上暗 / 右下亮;内半圈反过来。ridge 整个反过来。
    """
    light, dark = three_d_shades(bg)
    half = max(1, int(width) // 2)
    if relief == "ridge":
        outer_tl, outer_br = light, dark
    else:
        outer_tl, outer_br = dark, light
    inner_tl, inner_br = outer_br, outer_tl
    painter.save()
    painter.setRenderHint(QtGui.QPainter.Antialiasing, False)
    for ring in range(half * 2):
        tl, br = (outer_tl, outer_br) if ring < half else (inner_tl, inner_br)
        x0, y0 = rect.left() + ring, rect.top() + ring
        x1, y1 = rect.right() - ring, rect.bottom() - ring
        if x1 <= x0 or y1 <= y0:
            break
        painter.setPen(QtGui.QPen(QtGui.QColor(tl), 1))
        painter.drawLine(x0, y0, x1, y0)           # 上
        painter.drawLine(x0, y0, x0, y1)           # 左
        painter.setPen(QtGui.QPen(QtGui.QColor(br), 1))
        painter.drawLine(x0 + 1, y1, x1, y1)       # 下
        painter.drawLine(x1, y0 + 1, x1, y1)       # 右
    painter.restore()


def draw_3d_border_physical(painter, widget, top_logical, bg, relief="groove", width=2,
                            fill=None, top_gap=None):
    """在控件上画 3D 边,每一圈都是**整数个物理像素**。

    Tk 的 2px 边在 125% / 150% 缩放下仍然是 2 个物理像素(一暗一亮)。Qt 6 在 125% 下
    控件原点的设备坐标是 12.5 这种小数,按逻辑像素画 1px 线时,两圈会被取整并到同一个
    像素,凹槽就只剩一条亮线。做法:仍在逻辑坐标里画,但
      · 起点用 deviceTransform 求出设备坐标后取整,再除回逻辑坐标;
      · 每一圈的线宽取 1/缩放 个逻辑像素,恰好是 1 个物理像素。
    (试过 resetTransform 改成设备坐标:Qt 并不会把之后的坐标当设备像素,边会画到屏外。)
    top_logical 是边框顶线的逻辑 y(标题压在线上,所以不是 0)。
    起点向内取整(ceil / floor):控件的裁剪区从 12.5 这种小数开始,向外取整的那一像素会被
    裁掉(实测:最外圈暗线消失,只剩亮线)。fill 给了就先把边框内侧整块填上这个颜色。
    top_gap 给了一段逻辑 x 区间(起, 止):上边线跳过这段不画。区段标题压在线上时用它
    —— 比「铺一块底色把线盖住」安全,有背景图时也不会显出一块方板。
    """
    xf = painter.deviceTransform()
    sx = xf.m11() or 1.0
    sy = xf.m22() or 1.0
    p0 = xf.map(QtCore.QPointF(0, top_logical))
    p1 = xf.map(QtCore.QPointF(widget.width(), widget.height()))
    eps = 1e-6
    x0, y0 = math.ceil(p0.x() - eps), math.ceil(p0.y() - eps)       # 设备像素,整数,在控件内
    x1, y1 = math.floor(p1.x() + eps), math.floor(p1.y() + eps)
    # 设备 → 当前 painter 的逻辑坐标(去掉平移后再除缩放)
    ox, oy = xf.dx(), xf.dy()

    def lx(dev):
        return (dev - ox) / sx

    def ly(dev):
        return (dev - oy) / sy

    light, dark = three_d_shades(bg)
    half = max(1, int(width) // 2)
    if relief == "ridge":
        outer_tl, outer_br = light, dark
    else:
        outer_tl, outer_br = dark, light
    inner_tl, inner_br = outer_br, outer_tl

    painter.save()
    painter.setRenderHint(QtGui.QPainter.Antialiasing, False)
    painter.setPen(QtCore.Qt.NoPen)
    if fill is not None:
        painter.fillRect(QtCore.QRectF(lx(x0), ly(y0), lx(x1) - lx(x0), ly(y1) - ly(y0)),
                         QtGui.QColor(fill))
    fill_rect = painter.fillRect
    gap_dev = None
    if top_gap is not None:
        g0 = xf.map(QtCore.QPointF(top_gap[0], top_logical)).x()
        g1 = xf.map(QtCore.QPointF(top_gap[1], top_logical)).x()
        gap_dev = (int(round(g0)), int(round(g1)))
    for ring in range(half * 2):
        tl, br = (outer_tl, outer_br) if ring < half else (inner_tl, inner_br)
        dl, dt_ = x0 + ring, y0 + ring               # 这一圈左 / 上线所在的设备像素
        dr, db = x1 - ring - 1, y1 - ring - 1        # 右 / 下线所在的设备像素(含)
        if dr <= dl or db <= dt_:
            break
        ctl, cbr = QtGui.QColor(tl), QtGui.QColor(br)
        wpx, hpx = 1.0 / sx, 1.0 / sy
        segs = [(dl, dr + 1)]
        if gap_dev is not None:
            ga, gb = max(dl, gap_dev[0]), min(dr + 1, gap_dev[1])
            segs = [(dl, ga), (gb, dr + 1)] if gb > ga else [(dl, dr + 1)]
        for sa, sb in segs:                                                     # 上(可断开)
            if sb > sa:
                fill_rect(QtCore.QRectF(lx(sa), ly(dt_), lx(sb) - lx(sa), hpx), ctl)
        fill_rect(QtCore.QRectF(lx(dl), ly(dt_), wpx, ly(db + 1) - ly(dt_)), ctl)      # 左
        fill_rect(QtCore.QRectF(lx(dl + 1), ly(db), lx(dr + 1) - lx(dl + 1), hpx), cbr)  # 下
        fill_rect(QtCore.QRectF(lx(dr), ly(dt_ + 1), wpx, ly(db + 1) - ly(dt_ + 1)), cbr)  # 右
    painter.restore()


class SectionFrame(QtWidgets.QFrame):
    """Tk 的 tk.LabelFrame:方角凹槽边,标题压在上边线上。

    用法同 QGroupBox:往里放布局即可。标题字体沿用控件字体(Tk 是 9 号,不加粗、不上色)。
    """

    TITLE_X = 8          # 标题离左边的距离(Tk 实测 ≈ 9)

    def __init__(self, title="", theme=None, parent=None):
        super().__init__(parent)
        self._title = str(title or "")
        self._theme = dict(theme or {})
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self._fit_margins()

    # -- 对外 --
    def title(self):
        return self._title

    def setTitle(self, title):
        self._title = str(title or "")
        self._fit_margins()
        self.update()

    def set_theme(self, theme):
        self._theme = dict(theme or {})
        self.update()

    # -- 内部 --
    def _title_h(self):
        return self.fontMetrics().height() if self._title else 0

    def _fit_margins(self):
        th = self._title_h()
        # 左右/下 = 2px 边 + Tk 的 padx/pady 5 再加控件自己的 5;上 = 标题高度 + 同样的间距
        self.setContentsMargins(11, th + 6, 11, 8)

    def changeEvent(self, e):
        if e.type() == QtCore.QEvent.FontChange:
            self._fit_margins()
        super().changeEvent(e)

    def paintEvent(self, e):
        # 半透明列表滚动也会通知父框重画。框内没有底色，脏区完全落在
        # 标题和两圈边线以内时，不必重新量字、计算描边的物理像素坐标。
        th = self._title_h()
        if self.rect().adjusted(4, th + 4, -4, -4).contains(e.rect()):
            return
        p = QtGui.QPainter(self)
        bg = self._theme.get("labelframe_bg", self._theme.get("bg", "#f0f0f0"))
        fg = self._theme.get("labelframe_fg", self._theme.get("fg", "#000000"))
        top = th // 2
        tw = p.fontMetrics().horizontalAdvance(self._title) if self._title else 0
        # 标题压在上边线上(Tk 的 LabelFrame 就是这规矩)。纯色底:画完边再铺一块底色把线擦掉。
        # 有背景图时不能铺实色 —— 那块主题底色会在照片上显成一块方板
        # (用户原话「文字背景有点问题」),所以改成画边时直接跳过这段。
        gap = None
        # 按本窗口判断:全局 is_active() 表示「任意窗口有图」,设置窗等别的窗口会误判。
        if self._title and backdrop.is_active_for(self.window()):
            gap = (self.TITLE_X - 3, self.TITLE_X - 3 + tw + 6)
        draw_3d_border_physical(p, self, top, bg, "groove", 2, top_gap=gap)
        if self._title:
            if gap is None:
                p.fillRect(QtCore.QRect(self.TITLE_X - 3, top - 1, tw + 6, 4), QtGui.QColor(bg))
            p.setPen(QtGui.QColor(fg))
            p.drawText(QtCore.QRect(self.TITLE_X, 0, tw + 2, th),
                       QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, self._title)
        p.end()


class WarningBanner(QtWidgets.QFrame):
    """窗口顶部的红色免费声明条:Tk 是 tk.Frame(relief=RIDGE, bd=2) + 居中粗体 10 号字。"""

    def __init__(self, text="", theme=None, parent=None):
        super().__init__(parent)
        self._theme = dict(theme or {})
        self.label = QtWidgets.QLabel(str(text or ""))
        self.label.setAlignment(QtCore.Qt.AlignCenter)
        f = self.label.font()
        f.setPointSizeF(10.0)
        f.setBold(True)
        self.label.setFont(f)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(2, 8, 2, 8)
        lay.addWidget(self.label)
        self._restyle()

    def set_theme(self, theme):
        self._theme = dict(theme or {})
        self._restyle()
        self.update()

    def _restyle(self):
        fg = self._theme.get("warning_fg", "#a31515")
        self.label.setStyleSheet("color:%s;background:transparent;" % fg)

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        bg = self._theme.get("warning_bg", "#ffcccc")
        draw_3d_border_physical(p, self, 0, bg, "ridge", 2, fill=bg)
        p.end()
