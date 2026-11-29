# ui/qt_main/preset_menu.py
"""Qt 版「＋ 常用目录」弹窗：分组卡片、图标、悬停高亮、「✓ 已在清单」徽章。

对齐 Tk 版 ui/preset_menu.py（那边是成品，这里只读着移植，不改它）：

  · 顶部「＋ 常用目录」+ 右侧灰字「点一下即加入「其它文件」清单」；
  · 按用途分 4 组（画面与资源 / 地图与投影 / 模组与脚本 / 其它），
    没进分组表的新预设自动落到「未分组」—— 分组逻辑全在 core.extra_presets；
  · 每行 [图标] 名称（粗体）→ 说明（次要色，放不下省略号）→ 右侧固定宽度徽章列；
  · 悬停整行高亮；点一下加进清单，弹窗**不关**、徽章当场出现，可以连着加；
  · ↑↓ 选、回车加；Esc / 点外面 / 切到别的程序收起；再点一次按钮 = 收起。

Tk 那边踩过的坑，这里逐条对应（1~6 是 Tk 的，7~8 是 Qt 侧补间的；别删，都是踩出来的）：
  1) 定位按**按钮所在显示器**的工作区：QGuiApplication.screenAt(按钮中心) 的
     availableGeometry()。用主屏 / 含任务栏的整屏，主窗口在副屏时卡片会被拽回主屏、
     或底边压在任务栏下面。
  2) 卡片比工作区高时**限高 + 内容可滚**（QScrollArea）。只夹 y 不裁高度，底部会被屏幕切掉。
  3) 「再点一次取消」：弹窗抓着鼠标时，按下那一下先关、松手又落到按钮上重开。
     PresetMenu.just_closed(0.35) 给调用方判断「刚关掉的同一次点击不重开」。
  4) 点一项**只刷新徽章**，别整张重建（重建会卡、且会清掉悬停高亮）。
  5) 「已在清单」判断与真正添加都用 core.extra_presets.norm_entry()，否则出现
     「徽章说已在、点一下又添一行」。
  6) 弹出后由 Qt 的 Popup 接管鼠标/键盘；另接 WindowDeactivate /
     applicationStateChanged，切到别的程序也收起。
  7) 弹出/收起有补间（150ms / 110ms）。收起时**立刻** _mark_closed：just_closed(0.35)
     与 alive() 必须马上给出正确结果，否则「再点一次取消」的守卫会晚一个动画才生效；
     真正 hide + 释放内容要等动画播完（同 precheck）。系统自己把窗口藏掉（点外面）时
     走 hideEvent，直接收尾，别让补间把已经看不见的窗口又摆回来。
  8) 补间用 ui/qt_frame_anim.FrameAnim（按刷新率排帧），不用 QVariantAnimation 的
     固定 16ms 节拍；时长乘 utils.fx.anim_scale()，特效关（0）时直接到终态、不建补间。

对外只暴露 show_preset_menu(host, button, theme, on_add, get_existing=None)，
window.py 只调这一个；行点击回调 on_add(条目) 由调用方负责真正写进清单。
"""
import sys
import time
from pathlib import Path

_QT_DIR = Path(__file__).resolve().parent.parent.parent / "_qt"
if _QT_DIR.is_dir() and str(_QT_DIR) not in sys.path:
    sys.path.insert(0, str(_QT_DIR))

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

from core.extra_presets import norm_entry, preset_groups  # noqa: E402
from ui.qt_frame_anim import FrameAnim  # noqa: E402
from ui.qt_main import fonts  # noqa: E402
from ui.qt_main.grad_button import tk  # noqa: E402
from utils import fx  # noqa: E402
from utils.dpi import px  # noqa: E402
from utils.i18n import tr  # noqa: E402

_W = 620          # 卡片宽（设计像素，同 Tk）
_PAD = 14         # 卡片内边距
_ROW_H = 32       # 每行高
_ICON = 20        # 图标边长
_圆角 = 10        # 卡片圆角（Tk 交给 DWM 画，约 8px；Qt 自己画，稍微圆一点）
_HEAD_PAD = 8     # 分组标题上下留白（上 6 / 下 2）
_CHIP = 96        # 徽章列宽（固定，加完出现 ✓ 时不把说明挤短、不跳）

# 弹出 / 收起：口径同 ui/qt_main/precheck.py（那边是 150ms 上滑 10px 淡入、
# 110ms 下沉 6px 淡出，OutCubic / InQuad）。差别只在于**位移方向**：precheck 是
# 屏幕正中的对话框，从下方滑上来；这张卡片是贴着按钮展开的，所以改成
# 「从按钮那一侧朝外轻移」—— 卡片在按钮下方就从上方落下来（按钮在上方就更自然），
# 翻到按钮上方（下面放不下时）则反过来向上浮。幅度 8 / 6 设计像素。
_POP_MS = 150
_POP_SHIFT = 8
_CLOSE_MS = 110
_CLOSE_SHIFT = 6
_MIN_ALPHA = 0.02      # 同 precheck：0 会让整块在第一帧闪一下


def _u(value):
    """Tk 的设计像素（物理）→ Qt 的逻辑像素（同 messages.py / precheck.py 的 _u）。"""
    try:
        return max(1, int(round(tk(px(value)))))
    except Exception:
        return max(1, int(round(float(value))))


def _dpr():
    """屏幕缩放（逻辑像素 → 物理像素）。取不到就当 1。"""
    try:
        app = QtWidgets.QApplication.instance()
        if app is not None:
            scr = app.primaryScreen()
            if scr is not None:
                return max(0.5, float(scr.devicePixelRatio()))
    except Exception:
        pass
    return 1.0


def _mix(c1, c2, t):
    """两个 #rrggbb 按 t 混色（t=0 取 c1，t=1 取 c2）。"""
    try:
        a, b = QtGui.QColor(c1), QtGui.QColor(c2)
        t = max(0.0, min(1.0, float(t)))
        return QtGui.QColor(int(a.red() + (b.red() - a.red()) * t),
                            int(a.green() + (b.green() - a.green()) * t),
                            int(a.blue() + (b.blue() - a.blue()) * t))
    except Exception:
        return QtGui.QColor(c1)


def _work_area_at(point):
    """包含全局坐标 point 的那块显示器的**可用工作区**（QRect，已扣任务栏）。

    ⚠ 不能用主屏 / 整屏：主窗口拖到副屏时按钮坐标落在主屏之外，按主屏夹取会把
    卡片整个拽回主屏；含任务栏的整屏又会让卡片底边压到任务栏下面。
    （测试里 mock 这个函数就能模拟"按钮在窄屏上"。）
    """
    try:
        scr = QtGui.QGuiApplication.screenAt(point)
        if scr is None:
            scr = QtGui.QGuiApplication.primaryScreen()
        if scr is not None:
            return scr.availableGeometry()
    except Exception:
        pass
    return None


class _PresetRow(QtWidgets.QWidget):
    """一行：图标 → 名称（粗体）→ 说明（次要色，省略号）→ 右侧固定宽度徽章列。

    整行自绘（不是一堆子控件）：一行只有 1 个控件，14 行也才 14 个；悬停高亮就是
    一个 fillRect，刷新徽章只 update 自己 —— 不会像 Tk 那样"重建 98 个控件"。
    """

    def __init__(self, menu, entry, desc, in_list=False):
        super().__init__(menu._body)
        self.menu = menu
        self.entry = entry
        self.desc = str(desc or "")
        self.in_list = bool(in_list)
        self.hover = False
        self._pix = menu._icon_for(entry)
        self.setFixedHeight(menu.row_h)
        self.setCursor(QtCore.Qt.PointingHandCursor)
        # 同 Tk：悬停只把整行染色，不弹提示框（说明文字已经在行内，弹出来会盖住相邻行）

    def set_in_list(self, flag):
        """只改徽章状态并重画这一行（不重建卡片）。"""
        flag = bool(flag)
        if flag != self.in_list:
            self.in_list = flag
            self.update()

    # ---------------- 绘制 ----------------
    def paintEvent(self, _event):
        m = self.menu
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        r = self.rect()
        y, h = r.top(), r.height()
        if self.hover or m.sel_row is self:
            p.fillRect(r, m.hover)

        # 图标（PIL 画的文件夹 / 带扩展名角标；画不出来退回文字符号）
        x = m.icon_x
        if self._pix is not None and not self._pix.isNull():
            p.drawPixmap(QtCore.QRect(x, y + (h - m.icon_h) // 2, m.icon_h, m.icon_h),
                         self._pix)
        else:
            p.setFont(m.f_hint)
            p.setPen(QtGui.QColor(m.muted))
            p.drawText(QtCore.QRect(x, y, m.icon_h, h), QtCore.Qt.AlignCenter,
                       "📁" if str(self.entry).endswith("/") else "📄")

        # 名称：名称列宽由最长条目决定，放不下才省略号
        chip_x = r.width() - m.chip_w
        name_w = max(1, min(m.name_w, chip_x - m.name_x))
        p.setFont(m.f_name)
        p.setPen(QtGui.QColor(m.fg))
        p.drawText(QtCore.QRect(m.name_x, y, name_w, h),
                   QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                   m.elide_name(self.entry, name_w))

        # 说明：吃剩下的宽度，放不下省略号（Tk 是二分量宽，Qt 有 elidedText）
        desc_x = m.name_x + name_w
        desc_w = max(1, chip_x - desc_x)
        p.setFont(m.f_hint)
        p.setPen(QtGui.QColor(m.muted))
        p.drawText(QtCore.QRect(desc_x, y, desc_w, h),
                   QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                   QtGui.QFontMetrics(m.f_hint).elidedText(
                       self.desc, QtCore.Qt.ElideRight, desc_w))

        # 徽章：固定宽度列，右对齐（加完出现 ✓ 时不挤说明、不跳）
        if self.in_list:
            p.setFont(m.f_hint)
            p.setPen(QtGui.QColor(m.ok))
            p.drawText(QtCore.QRect(chip_x, y, max(1, m.chip_w - m.chip_pad), h),
                       QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter,
                       "✓ " + tr("已在清单"))

    # ---------------- 交互 ----------------
    def enterEvent(self, event):
        self.hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hover = False
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        if (event.button() == QtCore.Qt.LeftButton
                and self.rect().contains(event.position().toPoint())):
            self.menu._pick(self.entry)
            return
        super().mouseReleaseEvent(event)


class PresetMenu(QtWidgets.QWidget):
    """一张弹出的卡片。`on_add(条目)` 负责真正把条目加进清单；徽章由这里自己刷。"""

    def __init__(self, host, theme, existing_lines=None, on_add=None, get_existing=None):
        # Qt.Popup：Qt 自己接管鼠标/键盘（同 Tk 的 grab_set），点外面自动收起；
        # 无边框 + 半透明底，圆角由 paintEvent 画，四角不会漏出黑底。
        super().__init__(host, QtCore.Qt.Popup | QtCore.Qt.FramelessWindowHint
                         | QtCore.Qt.NoDropShadowWindowHint)
        self.host = host
        self.theme = dict(theme or {})
        self._on_add = on_add
        self.get_existing = get_existing
        self._closed = False
        self._closed_at = 0.0
        self._app = None
        self.rows = []                 # [_PresetRow]，按显示顺序（↑↓ 也按这个走）
        self.groups = []               # [(组标题, [条目, ...])]，测试和自检都读它
        self.sel_row = None
        self._icon_cache = {}
        self._name_w_max = _u(60)
        # ---- 弹出 / 收起补间（见文件头第 7、8 条）----
        self._anim = None              # 当前补间（FrameAnim）
        self._base_pos = None          # 卡片停稳后的位置；动画只在 y 上加偏移
        self._dy = 0                   # 当前帧相对 _base_pos 的纵向偏移
        self._pop_dir = -1             # 位移方向：-1 = 从上方（按钮那侧）落下来
        self._closing = False          # 收起动画进行中
        self._close_from_dy = 0        # 收起动画从当前帧接着走，不跳回去
        self._close_from_op = 1.0

        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setMouseTracking(True)

        # ---- 配色（和 Tk 版同一个取法）----
        self.card = QtGui.QColor(self.theme.get("entry_bg", "#ffffff"))
        self.line = _mix(self.card, self.theme.get("fg", "#000000"), 0.14)
        self.hover = QtGui.QColor(self.theme.get("hover_bg", "#e9eef5"))
        self.fg = self.theme.get("fg", "#000000")
        self.muted = self.theme.get("muted_fg", "#6b6b6b")
        self.ok = self.theme.get("ok_fg", "#2e7d32")
        self.dark = self._is_dark()

        # ---- 字体 / 尺寸（点数和 Tk 版一致：标题 11 粗、名称 10 粗、说明 9、分组 8 粗）----
        self.f_title = fonts.role_font(11, True)
        self.f_name = fonts.role_font(10, True)
        self.f_hint = fonts.role_font(9)
        self.f_section = fonts.role_font(8, True)
        self.row_h = _u(_ROW_H)
        self.icon_h = _u(_ICON)
        self.icon_x = _u(4)
        self.name_x = self.icon_x + self.icon_h + _u(8)
        self.chip_w = _u(_CHIP)
        self.chip_pad = _u(8)
        self.name_w = self._name_w_max
        self.head_h = max(QtGui.QFontMetrics(self.f_title).height(),
                          QtGui.QFontMetrics(self.f_hint).height())
        self._header_h = QtGui.QFontMetrics(self.f_section).height() + _u(_HEAD_PAD)

        self._build_card()
        self._build(existing_lines or [])
        self._natural_h = self._compute_natural_h()
        self._fit_height(self._natural_h)
        self._watch_app()

    # ---------------- 构造 ----------------
    def _is_dark(self):
        """深色主题？（说明文字和图标按它选色，同 look.is_dark）"""
        try:
            c = QtGui.QColor(self.theme.get("bg", "#f0f0f0"))
            return (0.2126 * c.red() + 0.7152 * c.green() + 0.0722 * c.blue()) / 255.0 < 0.5
        except Exception:
            return False

    def _build_card(self):
        """外壳：标题行 + 可滚动的分组列表（卡片本体在 paintEvent 里画）。"""
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(_u(_PAD), _u(10), _u(_PAD), _u(10))
        outer.setSpacing(_u(6))
        # ⚠ 顶层窗口的布局会把自己的 minimumSize 塞给窗口，之后 setGeometry 想缩到
        # 「限高后的高度」会被夹回去（实测 384 被弹回 567，卡片照样超出工作区）。
        # 限高靠 _fit_height 改滚动区高度，这里不要让布局再插手窗口大小。
        outer.setSizeConstraint(QtWidgets.QLayout.SetNoConstraint)

        head = QtWidgets.QWidget(self)
        h = QtWidgets.QHBoxLayout(head)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(_u(8))
        self.title_label = QtWidgets.QLabel(tr("＋ 常用目录"), head)
        self.title_label.setFont(self.f_title)
        self.title_label.setStyleSheet("color: %s; background: transparent;" % self.fg)
        h.addWidget(self.title_label)
        h.addStretch(1)
        self.hint_label = QtWidgets.QLabel(tr("点一下即加入「其它文件」清单"), head)
        self.hint_label.setFont(self.f_hint)
        self.hint_label.setStyleSheet("color: %s; background: transparent;" % self.muted)
        h.addWidget(self.hint_label)
        head.setFixedHeight(self.head_h)
        outer.addWidget(head)

        self.scroll = QtWidgets.QScrollArea(self)
        self.scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.scroll.setWidgetResizable(True)             # 内容按视口宽度撑满
        self.scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        # ⚠ 不拿焦点：QScrollArea 默认是 StrongFocus，一旦焦点走进去（Tab、点分组标题），
        # ↑↓ 会被它当成滚动吃掉、回车也不再添加，而点行（NoFocus）抢不回来。
        # Tk 把按键绑在顶层窗口上、任何子控件有焦点都照样生效 —— 这里让焦点永远
        # 留在卡片自己身上。
        self.scroll.setFocusPolicy(QtCore.Qt.NoFocus)
        self.scroll.viewport().setFocusPolicy(QtCore.Qt.NoFocus)
        self.scroll.setStyleSheet(_scroll_qss(self.line))
        self.scroll.viewport().setStyleSheet("background: transparent;")
        self._body = QtWidgets.QWidget(self.scroll)
        self._body.setFocusPolicy(QtCore.Qt.NoFocus)
        self._body.setStyleSheet("background: transparent;")
        self._body_layout = QtWidgets.QVBoxLayout(self._body)
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body_layout.setSpacing(0)
        self.scroll.setWidget(self._body)
        outer.addWidget(self.scroll, 1)
        self._content_h = 0

    def _build(self, existing_lines):
        """按分组建行。徽章状态来自 preset_groups（它内部用 norm_entry 归一）。"""
        have = {norm_entry(x) for x in existing_lines if str(x).strip()}
        self.rows = []
        self.groups = []
        groups = preset_groups(existing_lines)
        names = [r[0] for _t, rows in groups for r in rows] or [""]
        fm = QtGui.QFontMetrics(self.f_name)
        self._name_w_max = max(fm.horizontalAdvance(n) for n in names) + _u(10)
        self.name_w = self._name_w_max

        content_h = 0
        for title, rows in groups:
            lbl = QtWidgets.QLabel(title, self._body)
            lbl.setFont(self.f_section)
            lbl.setStyleSheet("color: %s; background: transparent;" % self.muted)
            lbl.setFixedHeight(self._header_h)
            lbl.setContentsMargins(0, _u(6), 0, 0)
            self._body_layout.addWidget(lbl)
            content_h += self._header_h
            made = []
            for entry, desc, _already in rows:
                row = _PresetRow(self, entry, desc, norm_entry(entry) in have)
                self._body_layout.addWidget(row)
                self.rows.append(row)
                made.append(entry)
                content_h += self.row_h
            self.groups.append((title, made))
        self._body_layout.addStretch(1)
        self._content_h = content_h + _u(2)

    def _compute_natural_h(self):
        """完整内容需要的高度（同 Tk _内容高：描边 + 标题上边距 + 标题 + 间距 + 内容 + 下边距）。"""
        return 2 + _u(10) + self.head_h + _u(6) + self._content_h + _u(10)

    def _fit_height(self, h):
        """把卡片高度定在 h 以内：不够就裁滚动区，内容靠滚轮看。"""
        body = max(_u(80), int(h) - _u(10) - self.head_h - _u(6) - _u(10) - 2)
        self.scroll.setFixedHeight(int(body))

    # ---------------- 内容 ----------------
    def _icon_for(self, entry):
        """图标复用 utils/file_icons（Tk 卡片和 Qt 放大查看也用同一份）。"""
        key = (entry, self.dark)
        if key in self._icon_cache:
            return self._icon_cache[key]
        pm = None
        try:
            from utils.file_icons import config_entry_icon
            dpr = _dpr()
            im = config_entry_icon(entry, "", size=int(round(self.icon_h * dpr)),
                                   dark=self.dark)
            if im is not None:
                im = im.convert("RGBA")
                qi = QtGui.QImage(im.tobytes("raw", "RGBA"), im.width, im.height,
                                  im.width * 4, QtGui.QImage.Format_RGBA8888).copy()
                pm = QtGui.QPixmap.fromImage(qi)
                pm.setDevicePixelRatio(dpr)
        except Exception:
            pm = None
        self._icon_cache[key] = pm
        return pm

    def elide_name(self, text, max_px):
        try:
            return QtGui.QFontMetrics(self.f_name).elidedText(
                str(text), QtCore.Qt.ElideRight, max(1, int(max_px)))
        except Exception:
            return text

    def _refresh_badges(self):
        """只改每一行的徽章状态，**不重建卡片**（重建会卡，也会清掉悬停高亮）。"""
        if not self.get_existing or self._closed:
            return
        try:
            have = {norm_entry(x) for x in self.get_existing() if str(x).strip()}
        except Exception:
            return
        for row in self.rows:
            row.set_in_list(norm_entry(row.entry) in have)

    def update_existing(self, existing_lines):
        """清单变了：只刷徽章（弹窗保持打开、位置不变）。"""
        if existing_lines is None or self._closed:
            return
        have = {norm_entry(x) for x in existing_lines if str(x).strip()}
        for row in self.rows:
            row.set_in_list(norm_entry(row.entry) in have)

    # ---------------- 交互 ----------------
    def _pick(self, entry):
        try:
            if self._on_add:
                self._on_add(entry)
        finally:
            self._refresh_badges()

    def _move(self, d):
        if not self.rows:
            return
        old = self.sel_row
        try:
            i = self.rows.index(old)
        except (ValueError, TypeError):
            i = -1
        self.sel_row = self.rows[(i + d) % len(self.rows)]
        for r in {old, self.sel_row}:
            if r is not None:
                r.update()
        try:
            self.scroll.ensureWidgetVisible(self.sel_row, 0, _u(4))
        except Exception:
            pass

    def keyPressEvent(self, event):
        key = event.key()
        if key == QtCore.Qt.Key_Escape:
            self.close()
            return
        if key in (QtCore.Qt.Key_Down, QtCore.Qt.Key_Up):
            self._move(1 if key == QtCore.Qt.Key_Down else -1)
            return
        if key in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
            if self.sel_row is not None:
                self._pick(self.sel_row.entry)
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        """点卡片外面就收起（grab 生效时外面的点击也会送到这里，坐标是越界的）。"""
        if not self.rect().contains(event.position().toPoint()):
            self.close()
            return
        super().mousePressEvent(event)

    def event(self, e):
        # 切到别的程序就收起：弹窗不是置顶窗，留着会"卡"在屏幕上一段时间
        if e.type() in (QtCore.QEvent.WindowDeactivate, QtCore.QEvent.ApplicationDeactivate):
            self.close()
        return super().event(e)

    # ---------------- 定位 ----------------
    def _anchor_rect(self, button):
        """按钮在全局坐标里的矩形；拿不到就退回主窗口（至少不出屏）。"""
        if button is not None:
            try:
                tl = button.mapToGlobal(QtCore.QPoint(0, 0))
                return QtCore.QRect(tl, button.size())
            except Exception:
                pass
        try:
            tl = self.host.mapToGlobal(QtCore.QPoint(0, 0))
            return QtCore.QRect(tl + QtCore.QPoint(0, self.host.height()),
                                QtCore.QSize(_u(80), _u(30)))
        except Exception:
            return QtCore.QRect(QtCore.QPoint(200, 200), QtCore.QSize(_u(80), _u(30)))

    def _place(self, button=None):
        """贴着按钮下方展开；下面放不下就翻到按钮上方，再夹回**按钮所在显示器的工作区**。"""
        w = _u(_W)
        h = self._natural_h
        anchor = self._anchor_rect(button)
        x = anchor.x()
        y = anchor.bottom() + _u(6)
        area = _work_area_at(anchor.center())
        if area is not None:
            # 卡片比工作区高时先限高（内容改滚动）：只夹 y 的话底部会被屏幕切掉
            w = min(w, max(_u(200), area.width() - 2 * _u(8)))
            h = min(h, max(_u(160), area.height() - 2 * _u(8)))
            self._fit_height(h)
            if y + h > area.bottom() - _u(8):
                y = anchor.y() - h - _u(6)
            y = max(area.y() + _u(8), min(y, area.bottom() - h - _u(8)))
            x = max(area.x() + _u(8), min(x, area.right() - w - _u(8)))
        else:
            self._fit_height(h)
        # 动画从这里进/出：停稳位置 + 方向（卡片在按钮下方 → 从上方落下来；
        # 翻到按钮上方 → 从下方浮上去。两种都是「从按钮那侧朝外轻移」）。
        self._pop_dir = -1 if y >= anchor.bottom() else 1
        self._base_pos = QtCore.QPoint(int(round(x)), int(round(y)))
        self.setGeometry(int(round(x)), int(round(y)), int(round(w)), int(round(h)))

    # ---------------- 弹出 / 收起动画 ----------------
    # 同 precheck：改窗口不透明度 + 纵向偏移，节拍交给 FrameAnim（按刷新率排帧）。
    # 整窗淡（而不是逐个控件）才能让标题、行、滚动区一起淡，也不碰圆角 ——
    # 圆角是 paintEvent 里画的 path，窗口不透明度只乘在最后合成上。
    @staticmethod
    def _fx_scale():
        """特效强度对动画时长的倍率；0 表示不要动画（直接到终态）。"""
        try:
            return float(fx.anim_scale())
        except Exception:
            return 1.0

    def _pop_frame(self, t):
        """t: 0→1。从按钮那侧朝外轻移到位，透明度 0.02→1。"""
        t = float(t)
        self._apply_frame(int(round(self._pop_dir * (1.0 - t) * _u(_POP_SHIFT))),
                          max(_MIN_ALPHA, t))

    def _close_frame(self, t):
        """t: 0→1。反向播放：重新朝按钮那侧轻移，透明度 →0.02。

        起点取**当前帧**（可能是展开中途就被关掉），所以不会先跳回不透明再淡出。
        """
        t = float(t)
        target_dy = self._pop_dir * _u(_CLOSE_SHIFT)
        dy = self._close_from_dy + (target_dy - self._close_from_dy) * t
        alpha = self._close_from_op + (_MIN_ALPHA - self._close_from_op) * t
        self._apply_frame(int(round(dy)), max(_MIN_ALPHA, alpha))

    def _apply_frame(self, dy, alpha):
        """一帧：纵向偏移 + 整窗不透明度（圆角/内容都不动，只乘在合成上）。"""
        self._dy = int(dy)
        try:
            if self._base_pos is not None:
                self.move(self._base_pos.x(), self._base_pos.y() + self._dy)
            self.setWindowOpacity(float(alpha))
        except Exception:
            pass

    def _start_tween(self, duration_ms, curve, v0, v1, on_frame, on_done):
        """停掉旧补间，起一个新的（valueChanged 转一道再连，见 qt_frame_anim 的说明）。"""
        old = self._anim
        self._anim = None
        if old is not None:
            try:
                old.stop()
            except Exception:
                pass
            try:
                old.deleteLater()
            except Exception:
                pass
        anim = FrameAnim(self)
        anim.setDuration(int(duration_ms))
        anim.setEasingCurve(curve)
        anim.setStartValue(float(v0))
        anim.setEndValue(float(v1))
        anim.valueChanged.connect(lambda v: on_frame(v))
        anim.finished.connect(on_done)
        anim.finished.connect(lambda a=anim: self._forget_tween(a))
        self._anim = anim
        anim.start()

    def _forget_tween(self, anim):
        if self._anim is anim:
            self._anim = None
        try:
            anim.deleteLater()
        except Exception:
            pass

    def _stop_tween(self):
        # 先摘引用再置空：finished 里会回调 _finish_close → _stop_tween（重入）
        anim = self._anim
        self._anim = None
        if anim is None:
            return
        try:
            anim.stop()
        except Exception:
            pass
        try:
            anim.deleteLater()
        except Exception:
            pass

    def show_at(self, button=None):
        """算好位置再显示（先显示再挪会闪一下）。"""
        self._place(button)
        self._closing = False
        scale = self._fx_scale()
        # 先把第 0 帧摆上去再 show：FrameAnim 的第一帧要等第一次定时器（~4ms），
        # 这中间窗口是「全不透明 + 错位」的，会闪一下（precheck 同样先压好再显示）。
        if scale > 0.0:
            self._pop_frame(0.0)
        else:
            self._apply_frame(0, 1.0)
        self.show()
        try:
            self.raise_()
        except Exception:
            pass
        try:
            self.activateWindow()
        except Exception:
            pass
        self.setFocus(QtCore.Qt.PopupFocusReason)
        if scale > 0.0:
            self._start_tween(max(1, int(round(_POP_MS * scale))),
                              QtCore.QEasingCurve.OutCubic, 0.0, 1.0,
                              self._pop_frame, lambda: self._apply_frame(0, 1.0))

    # ---------------- 状态 ----------------
    def _watch_app(self):
        app = QtWidgets.QApplication.instance()
        if app is None:
            return
        self._app = app
        try:
            app.applicationStateChanged.connect(self._on_app_state)
        except Exception:
            pass

    def _on_app_state(self, state):
        if state == QtCore.Qt.ApplicationInactive:
            self.close()

    def _mark_closed(self):
        if self._closed:
            return
        self._closed = True
        self._closed_at = time.time()
        if self._app is not None:
            try:
                self._app.applicationStateChanged.disconnect(self._on_app_state)
            except Exception:
                pass
            self._app = None
        try:
            self.releaseMouse()
        except Exception:
            pass

    def hideEvent(self, event):
        # Qt 的 Popup 点外面时是自己 hide 的（不走 close()），这里兜住"已关掉"的状态。
        # 收起动画还没播完就被系统藏掉了：直接到终态，别让还在跑的补间去 move 一个
        # 已经不可见的窗口。
        self._mark_closed()
        self._stop_tween()
        self._release_content()
        super().hideEvent(event)

    def close(self):
        if self._closed:
            return
        # ⚠ 立刻记「已关」：just_closed(0.35) / alive() 要马上给出正确结果，
        # 否则「再点一次取消」的守卫会晚一整个动画才生效，按钮会变成关了又开。
        # 但窗口与内容先留着 —— 收回动画还要画它们，播完才真正 hide + 释放。
        self._mark_closed()
        if self._closing or not self.isVisible() or self._base_pos is None:
            self._finish_close()
            return
        scale = self._fx_scale()
        if scale <= 0.0:
            self._finish_close()
            return
        self._closing = True
        # 从当前帧接着往回收（正常情况就是 0 偏移 / 不透明度 1）
        self._close_from_dy = int(self._dy)
        try:
            self._close_from_op = float(self.windowOpacity())
        except Exception:
            self._close_from_op = 1.0
        self._start_tween(max(1, int(round(_CLOSE_MS * scale))),
                          QtCore.QEasingCurve.InQuad, 0.0, 1.0,
                          self._close_frame, self._finish_close)

    def _finish_close(self):
        """收起动画播完（或因特效关闭 / 已被系统隐藏而跳过）后才真正关。"""
        self._closing = True
        self._stop_tween()
        try:
            self.setWindowOpacity(1.0)
        except Exception:
            pass
        try:
            if self.isVisible():
                self.hide()          # 触发 hideEvent：里面会再 _mark_closed + 释放内容
        except Exception:
            pass
        self._release_content()

    def _release_content(self):
        """关掉后释放行控件与图标缓存（Tk 的 close 会 destroy 整棵控件树）。

        外壳本身留着：`just_closed()` 的 0.35 秒守卫挂在实例上，调用方要能在
        它被回收前问一句「是不是刚关掉」；下一次打开时 window 会把旧外壳删掉。
        """
        for row in list(getattr(self, "rows", [])):
            try:
                row.setParent(None)
                row.deleteLater()
            except RuntimeError:
                pass
        self.rows = []
        self.sel_row = None
        self.groups = []
        try:
            self._icon_cache.clear()
        except Exception:
            pass

    def alive(self):
        try:
            return (not self._closed) and self.isVisible()
        except Exception:
            return False

    def just_closed(self, within=0.35):
        """刚刚才被关掉？（用于「再点一次取消」：同一次点击里别立刻又开一次）"""
        if self.alive():
            return False
        try:
            return (time.time() - self._closed_at) < within
        except Exception:
            return False

    # ---------------- 绘制 ----------------
    def paintEvent(self, _event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QtGui.QPainterPath()
        radius = float(_u(_圆角))
        path.addRoundedRect(r, radius, radius)
        p.fillPath(path, self.card)
        p.setPen(QtGui.QPen(self.line, 1))
        p.drawPath(path)


def _scroll_qss(edge):
    """滚动条按主题染细（默认那条灰白滚动条和这张卡片完全不是一个体系）。"""
    handle = edge.name()
    return f"""
        QScrollArea {{ background: transparent; border: none; }}
        QScrollBar:vertical {{
            background: transparent; width: 8px; margin: 0; border: none;
        }}
        QScrollBar::handle:vertical {{
            background: {handle}; border-radius: 4px; min-height: 24px;
        }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
    """


def show_preset_menu(host, button, theme, on_add=None, get_existing=None):
    """打开「＋ 常用目录」卡片，返回 PresetMenu（调用方留引用，也防被 GC）。

    host: 主窗口（给卡片当 transient parent）；button: 贴哪颗按钮；
    theme: 主窗口的 theme 字典；on_add(条目): 点一行时回调；
    get_existing(): 返回清单现有的行，用于「✓ 已在清单」徽章。
    """
    lines = []
    if get_existing is not None:
        try:
            lines = list(get_existing() or [])
        except Exception:
            lines = []
    menu = PresetMenu(host, theme, lines, on_add=on_add, get_existing=get_existing)
    menu.show_at(button)
    return menu
