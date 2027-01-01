# ui/qt_main/precheck.py
"""迁移前自检 / 正式迁移二次确认的 Qt 自绘弹窗。

对齐 Tk 版：
  · 自检弹窗 —— ui/precheck_dialog.py 的 ask_errors / ask_warnings
  · 二次确认 —— ui/dialogs.py 的 ask_migrate_confirm

以前 Qt 这边直接用 QMessageBox：中文正文配英文 Yes/No，字体、圆角、按钮全是
Windows 原生那一套，和主界面不是一家。这里改成无边框圆角卡片：
  · 顶部级别图标 + 粗标题 + ✕，下面是灰色副标题；
  · 中间是可滚动的条目清单，每条前面一个按级别着色的圆点；
  · 正文 / 键值行（二次确认用）；
  · 底部渐变药丸按钮，主操作在最右（Windows 习惯）。

对外接口（参数顺序刻意和 Tk 的 `确认(...)` 一致）：
    确认(父窗, 主题, 标题, 正文, 主按钮, 次按钮, 图标级别) → bool
    ask_errors(父窗, 主题, 条目, 标题=None)                → bool
    ask_warnings(父窗, 主题, 条目, 标题=None)              → bool
    show_precheck(父窗, 自检结果)                          → bool（签名同 migration.show_precheck）
    ask_migrate_confirm(父窗, 主题, info)                  → bool

只 import PySide6 和本项目 utils，不碰 tkinter。
"""
import sys
from pathlib import Path

_QT_DIR = Path(__file__).resolve().parent.parent.parent / "_qt"
if _QT_DIR.is_dir() and str(_QT_DIR) not in sys.path:
    sys.path.insert(0, str(_QT_DIR))

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

from ui.qt_button_icons import IconToolButton  # noqa: E402
from ui.qt_data_colors import DataHighlighter, DataLabel  # noqa: E402
from ui.qt_frame_anim import FrameAnim  # noqa: E402
from ui.qt_main import popup_backdrop  # noqa: E402
from ui.qt_main.grad_button import GradientButton, tk  # noqa: E402
from ui.qt_main.smooth import SmoothLogText, SmoothScrollArea  # noqa: E402
from utils.dpi import px  # noqa: E402
from utils.i18n import tr, trp  # noqa: E402

# 弹出 / 收回的参数逐项照抄 Tk precheck_dialog._动画进 / _动画出：
#   弹出 —— 150ms、OutCubic（Tk 里是 e = 1-(1-k)**3）、从下方 10px 滑到位、透明度 0.02→1
#   收回 —— 110ms、InQuad（Tk 里是 e = k**2）、向下沉 6px、透明度 1→0.02
# Tk 那套是「10 步 / 8 步 + after 定时器」，这里换成按刷新率排帧的 FrameAnim，
# 步数由刷新率决定（240Hz 下约 4ms 一帧），时长和曲线保持原样。
_弹入ms = 150
_弹入位移 = 10
_收起ms = 110
_收起位移 = 6
_透明度下限 = 0.02      # Tk 用 0.02 而不是 0：整块不能在第一帧闪出来

# Tk 的尺寸都是设计像素（物理），Qt 侧折成逻辑像素才等比（同 messages.py 的 _u）
def _u(value):
    try:
        return max(1, int(round(tk(px(value)))))
    except Exception:
        return max(1, int(round(float(value))))


def _亮度(色):
    try:
        c = str(色).lstrip("#")
        if len(c) != 6:
            return 255
        r, g, b = (int(c[i:i + 2], 16) for i in (0, 2, 4))
        return 0.299 * r + 0.587 * g + 0.114 * b
    except Exception:
        return 255


def _混(甲, 乙, 比):
    """两个 #rrggbb 按比混色（同 Tk precheck_dialog._配色 里的「混」）。"""
    try:
        a = str(甲).lstrip("#")
        b = str(乙).lstrip("#")
        ra, ga, ba = (int(a[i:i + 2], 16) for i in (0, 2, 4))
        rb, gb, bb = (int(b[i:i + 2], 16) for i in (0, 2, 4))
        return "#%02x%02x%02x" % (int(ra + (rb - ra) * 比),
                                  int(ga + (gb - ga) * 比),
                                  int(ba + (bb - ba) * 比))
    except Exception:
        return 甲


def 配色(主题):
    """卡片配色，取值规则和 Tk precheck_dialog._配色 一致。"""
    th = 主题 or {}
    bg = th.get("bg") or "#2e2e2e"
    fg = th.get("fg") or "#ffffff"
    深 = _亮度(bg) < 140
    return {
        "卡": th.get("card_bg") or _混(bg, fg, 0.06 if 深 else 0.02),
        "边": th.get("border") or _混(bg, fg, 0.18 if 深 else 0.14),
        "字": fg,
        "弱": th.get("muted_fg") or _混(fg, bg, 0.45),
        "条": th.get("card_bg") or _混(bg, fg, 0.04 if 深 else 0.03),
        "次": _混(bg, fg, 0.34 if 深 else 0.30),
        "错": th.get("fail_fg") or ("#ff6b6b" if 深 else "#c62828"),
        "警": th.get("warn_fg") or ("#ffb648" if 深 else "#c77700"),
        "信": th.get("muted_fg") or _混(fg, bg, 0.45),
        "主": th.get("card_sel_bar") or "#2f7fd1",
    }


def _级别色(调色, 级别):
    if 级别 == "fail":
        return 调色["错"], "❌"
    if 级别 == "warn":
        return 调色["警"], "⚠️"
    return 调色["信"], "ℹ️"


def _shorten_path(p, 限=52):
    """路径太长就掐掉中间，保留头尾（同 Tk dialogs._shorten_path）。"""
    s = str(p or "")
    if len(s) <= 限:
        return s
    头 = max(8, (限 - 3) // 2)
    尾 = max(8, 限 - 3 - 头)
    return s[:头] + "…" + s[-尾:]


def _字体(磅, 粗=False):
    f = QtGui.QFont()
    f.setPointSizeF(float(磅))
    f.setBold(bool(粗))
    return f


class _Card(QtWidgets.QDialog):
    """无边框圆角卡片：图标 + 标题 + 副标题 + 正文 / 键值行 / 条目清单 + 药丸按钮。"""

    _paints_popup_background = True
    _圆角 = 12

    def __init__(self, parent, 调色, 标题, 副标题="", 正文="", 条目=(), 键值行=(),
                 按钮=(), 宽=600, 图标级别="warn", 脚注=(), 标题色=None):
        super().__init__(parent)
        self.theme = dict(getattr(parent, "theme", None) or {"bg": 调色["卡"]})
        self._pal = 调色
        self._value = None
        self._done = False
        self._closing = False        # 收回动画进行中：不再接受任何点击
        self._anim = None            # 当前的弹出 / 收回补间
        self._base_pos = None        # 卡片停稳后的位置（动画在这里加纵向偏移）
        self._dy = 0                 # 当前帧相对 _base_pos 的纵向偏移
        self._标题色 = 标题色
        self.setWindowFlags(QtCore.Qt.Dialog | QtCore.Qt.FramelessWindowHint)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, True)
        self.setModal(True)
        try:
            self.setWindowTitle(标题 or "precheck")
        except Exception:
            pass
        self._build(标题, 副标题, 正文, list(条目), list(键值行), list(按钮), 宽,
                    图标级别, list(脚注))

    # ---------- 绘制：圆角卡片 + 描边 ----------
    def paintEvent(self, _e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QtGui.QPen(QtGui.QColor(self._pal["边"]), 1))
        p.setBrush(popup_backdrop.brush(self, self._pal["卡"]))
        p.drawRoundedRect(r, self._圆角, self._圆角)

    # ---------- 布局 ----------
    def _build(self, 标题, 副标题, 正文, 条目, 键值行, 按钮, 宽, 图标级别, 脚注):
        调色 = self._pal
        self._outer = QtWidgets.QVBoxLayout(self)
        self._outer.setContentsMargins(_u(20), _u(16), _u(20), _u(16))
        self._outer.setSpacing(_u(8))

        # 头部：图标 + 标题 + ✕
        self._head = QtWidgets.QWidget(self)
        head = QtWidgets.QHBoxLayout(self._head)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(_u(8))
        色, 图标 = _级别色(调色, 图标级别)
        图 = QtWidgets.QLabel(图标, self._head)
        图.setFont(_字体(15))
        图.setStyleSheet("color: %s; background: transparent;" % 色)
        head.addWidget(图, 0, QtCore.Qt.AlignTop)
        题 = DataLabel(标题 or "", self._head)
        题.setFont(_字体(13, True))
        题.setStyleSheet("color: %s; background: transparent;"
                          % (self._标题色 or 调色["字"]))
        题.setWordWrap(True)
        head.addWidget(题, 1)
        叉 = IconToolButton(self._head)
        叉.setText("✕")
        叉.setAccessibleName(tr("关闭"))
        叉.setFixedSize(_u(24), _u(24))
        叉.setAutoRaise(True)
        叉.setFocusPolicy(QtCore.Qt.NoFocus)
        叉.setFont(_字体(12))
        叉.setCursor(QtCore.Qt.PointingHandCursor)
        叉.setStyleSheet("color: %s; background: transparent; border: none; padding: 0;" % 调色["弱"])
        叉.clicked.connect(lambda: self._pick(self._last_value()))
        head.addWidget(叉, 0, QtCore.Qt.AlignTop)
        self._outer.addWidget(self._head)

        if 副标题:
            self._outer.addWidget(self._副标题(副标题))

        if 正文:
            身 = DataLabel(trp(正文), self)
            身.setFont(_字体(10))
            身.setWordWrap(True)
            身.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            身.setStyleSheet("color: %s; background: transparent;" % 调色["字"])
            self._outer.addWidget(身)

        if 键值行:
            self._outer.addWidget(self._键值卡(键值行))

        if 条目:
            self._outer.addWidget(self._条目区(条目), 1)

        for 文本 in 脚注:
            脚 = DataLabel(trp(文本), self)
            脚.setFont(_字体(8))
            脚.setWordWrap(True)
            脚.setStyleSheet("color: %s; background: transparent;" % 调色["弱"])
            self._outer.addWidget(脚)

        # 底部按钮：声明序里的第一颗在最右（同 Tk pack(side="right")）
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(_u(8))
        row.addStretch(1)
        self._buttons = []
        for 项 in reversed(按钮):
            文字, 值, 主 = 项[0], 项[1], 项[2]
            色 = 项[3] if len(项) > 3 else None
            if 色 is None:
                色 = ((调色["主"], 调色["主"]) if 主 else (调色["次"], 调色["次"]))
            ht = 项[4] if len(项) > 4 else 32
            wd = 项[5] if len(项) > 5 else 96
            钮 = GradientButton(文字, theme=self.theme, colors=色,
                                height=ht, width=_u(wd), font_pt=10, bold=True)
            钮.set_corner_bg(调色["卡"])
            钮.clicked.connect(lambda _c=False, v=值: self._pick(v))
            row.addWidget(钮)
            self._buttons.append(钮)
        self._outer.addLayout(row)

        self.setFixedWidth(_u(宽))
        self.adjustSize()
        高 = min(_u(660), max(_u(200), self.height()))
        self.resize(_u(宽), 高)

    def _副标题(self, 文本):
        调色 = self._pal
        lbl = DataLabel(trp(文本), self)
        lbl.setFont(_字体(9))
        lbl.setWordWrap(True)
        lbl.setStyleSheet("color: %s; background: transparent;" % 调色["弱"])
        return lbl

    def _键值卡(self, 行们):
        """二次确认的若干「标签 / 值」行（同 Tk ask_migrate_confirm 的浅色卡）。"""
        调色 = self._pal
        卡 = QtWidgets.QFrame(self)
        卡.setStyleSheet("QFrame{background:%s;border-radius:6px;}" % 调色["条"])
        v = QtWidgets.QVBoxLayout(卡)
        v.setContentsMargins(_u(12), _u(6), _u(12), _u(6))
        v.setSpacing(_u(4))
        标签字体 = _字体(9)
        度量 = QtGui.QFontMetrics(标签字体, 卡)
        标签宽 = max(_u(64), max(度量.horizontalAdvance(str(项[0])) for 项 in 行们) + 2)
        for 项 in 行们:
            标签, 值 = 项[0], 项[1]
            强调 = bool(项[2]) if len(项) > 2 else False
            h = QtWidgets.QHBoxLayout()
            h.setSpacing(_u(6))
            a = DataLabel(str(标签), 卡, data_kind="bad" if 强调 else "key")
            a.setFont(标签字体)
            a.setFixedWidth(min(_u(140), 标签宽))
            a.setWordWrap(True)
            a.setStyleSheet("color: %s; background: transparent;" % 调色["弱"])
            类型 = 项[3] if len(项) > 3 else None
            b = DataLabel(str(值), 卡, data_kind=类型)
            b.setFont(_字体(9, bool(强调)))
            b.setWordWrap(True)
            b.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            b.setStyleSheet("color: %s; background: transparent;" % 调色["字"])
            h.addWidget(a, 0, QtCore.Qt.AlignTop)
            h.addWidget(b, 1)
            v.addLayout(h)
        return 卡

    def _条目区(self, 条目):
        """可滚动的自检条目清单；每条一行浅底卡片 + 级别圆点。"""
        调色 = self._pal
        区 = SmoothScrollArea(self)
        区.setWidgetResizable(True)
        区.setFrameShape(QtWidgets.QFrame.NoFrame)
        区.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        区.setStyleSheet("QScrollArea{background:transparent;border:none;}")
        区.viewport().setAutoFillBackground(False)
        内 = QtWidgets.QWidget(区)
        内.setStyleSheet("background:transparent;")
        v = QtWidgets.QVBoxLayout(内)
        v.setContentsMargins(0, 0, _u(2), 0)
        v.setSpacing(_u(6))
        for 级别, 文本 in 条目:
            色, 点 = _级别色(调色, 级别)
            行 = QtWidgets.QFrame(内)
            行.setStyleSheet("QFrame{background:%s;border-radius:6px;}" % 调色["条"])
            h = QtWidgets.QHBoxLayout(行)
            h.setContentsMargins(_u(10), _u(7), _u(10), _u(7))
            h.setSpacing(_u(6))
            d = QtWidgets.QLabel(点, 行)
            d.setFont(_字体(9))
            d.setStyleSheet("color: %s; background: transparent;" % 色)
            t = DataLabel(str(文本), 行)
            t.setFont(_字体(9))
            t.setWordWrap(True)
            t.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            t.setStyleSheet("color: %s; background: transparent;" % 调色["字"])
            h.addWidget(d, 0, QtCore.Qt.AlignTop)
            h.addWidget(t, 1)
            v.addWidget(行)
        v.addStretch(1)
        区.setWidget(内)
        区.setMaximumHeight(_u(320))
        区.setMinimumHeight(_u(48))
        return 区

    # ---------- 弹出 / 收回动画 ----------
    # Tk 版是「窗口自己 alpha + geometry 逐帧改」，Qt 这边同样改窗口不透明度 + 位置，
    # 节拍交给 FrameAnim（按刷新率排帧），不用 QVariantAnimation 的固定 16ms。
    @staticmethod
    def _特效倍率():
        """弹出/收回动画的时长倍率；恒为 1（不再受「特效强度」影响）。"""
        return 1.0

    def _播放弹出(self):
        self._base_pos = QtCore.QPoint(self.pos())
        self._dy = 0
        倍率 = self._特效倍率()
        # 先把第 0 帧摆上去再起补间：FrameAnim 的第一帧要等第一次定时器触发（~4ms），
        # 这中间窗口是「全不透明 + 错位」的，会闪一下。Tk 版同样在 deiconify 之前
        # 先压到 alpha 0.02。
        self._弹出帧(0.0)
        self._起补间(
            max(1, int(round(_弹入ms * 倍率))), QtCore.QEasingCurve.OutCubic,
            0.0, 1.0, self._弹出帧, lambda: self._应用帧(0, 1.0))

    def _弹出帧(self, t):
        # 同 Tk：e = 1-(1-k)**3 由 OutCubic 给出，位移 (1-e)*10px、透明度 e
        self._应用帧(int(round((1.0 - float(t)) * _u(_弹入位移))),
                    max(_透明度下限, float(t)))

    def _播放收回(self, 收尾):
        """先播收回动画，结束后才真正关（同 Tk：_动画出 结束才 destroy）。"""
        if self._closing:
            return
        self._closing = True
        self._done = True           # 动画一开始就锁死，避免重复点击改掉返回值
        if self._base_pos is None or not self.isVisible():
            self._立刻关(收尾)
            return
        倍率 = self._特效倍率()
        self._起补间(
            max(1, int(round(_收起ms * 倍率))), QtCore.QEasingCurve.InQuad,
            0.0, 1.0, self._收回帧, lambda: self._立刻关(收尾))

    def _收回帧(self, t):
        # 同 Tk：e = k**2 由 InQuad 给出，下沉 e*6px、透明度 1-e
        self._应用帧(int(round(float(t) * _u(_收起位移))),
                    max(_透明度下限, 1.0 - float(t)))

    def _应用帧(self, dy, 透明度):
        self._dy = int(dy)
        try:
            if self._base_pos is not None:
                self.move(self._base_pos.x(), self._base_pos.y() + self._dy)
            self.setWindowOpacity(float(透明度))
        except Exception:
            pass

    def _起补间(self, 时长ms, 缓动, 起值, 终值, 帧回调, 收尾):
        """停掉旧补间，起一个新的（valueChanged 转一道再连，见 qt_frame_anim 的说明）。"""
        旧 = self._anim
        if 旧 is not None:
            try:
                旧.stop()
                旧.deleteLater()
            except Exception:
                pass
        补间 = FrameAnim(self)
        补间.setDuration(int(时长ms))
        补间.setEasingCurve(缓动)
        补间.setStartValue(float(起值))
        补间.setEndValue(float(终值))
        补间.valueChanged.connect(lambda v: 帧回调(v))
        补间.finished.connect(收尾)
        补间.finished.connect(lambda a=补间: self._忘掉补间(a))
        self._anim = 补间
        补间.start()

    def _忘掉补间(self, 补间):
        if self._anim is 补间:
            self._anim = None
        try:
            补间.deleteLater()
        except Exception:
            pass

    def _立刻关(self, 收尾):
        """跳过（或播完）动画后的真正关闭。"""
        try:
            收尾()
        except Exception:
            pass

    # ---------- 交互 ----------
    def _last_value(self):
        return None

    def _pick(self, 值):
        if self._done:
            return
        self._value = 值
        self._播放收回(self.accept)

    def value(self):
        return self._value

    def keyPressEvent(self, e):
        if e.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter) and self._buttons:
            self._buttons[-1].click()          # 主按钮在声明序第一位，布局里排在最后
            return
        if e.key() == QtCore.Qt.Key_Escape:
            self._pick(self._last_value())
            return
        super().keyPressEvent(e)

    def closeEvent(self, e):
        if not self._done:
            self._value = self._last_value()
        if self._closing or not self.isVisible() or QtCore.QCoreApplication.closingDown():
            e.accept()
            return
        # 关窗也要走收回动画：先无视这次关闭，动画结束再 reject
        e.ignore()
        self._播放收回(self.reject)

    def showEvent(self, e):
        super().showEvent(e)
        self._center_on_parent()
        self._播放弹出()

    def _center_on_parent(self):
        par = self.parentWidget()
        try:
            if par is not None:
                geo = par.window().frameGeometry()
                self.move(geo.center() - self.rect().center())
                return
            scr = self.screen() or QtWidgets.QApplication.primaryScreen()
            if scr is not None:
                geo = scr.availableGeometry()
                self.move(geo.center() - self.rect().center())
        except Exception:
            pass

    # 无边框卡片靠标题区拖动
    def mousePressEvent(self, e):
        if e.button() == QtCore.Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            e.accept()
        else:
            super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if getattr(self, "_drag", None) is not None and e.buttons() & QtCore.Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)
            # 拖过之后收回动画的基准要跟着走，否则会弹回原位
            self._base_pos = QtCore.QPoint(self.pos())
            self._dy = 0
            e.accept()
        else:
            super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        self._drag = None
        super().mouseReleaseEvent(e)


def _弹(父窗, 主题, 标题, 副标题, 条目, 按钮, 宽=600, 图标级别="warn", 正文="", 键值行=()):
    """返回被点的按钮值（默认 = 最后一个按钮的值，同 Tk 的 ✕ / Esc）。"""
    调色 = 配色(主题)
    dlg = _Card(父窗, 调色, trp(标题), 副标题, 正文, 条目, 键值行, 按钮,
                宽=宽, 图标级别=图标级别)
    dlg._last_value = lambda: (按钮[-1][1] if 按钮 else None)
    dlg.exec()
    return dlg.value()


def 确认(父窗, 主题, 标题, 正文, 主按钮="确定", 次按钮="取消", 图标级别="warn"):
    """自绘确认框：一段正文 + 两颗按钮，返回是否点了主按钮（接口同 Tk precheck_dialog.确认）。"""
    try:
        return bool(_弹(父窗, 主题, 标题, "", [],
                        [(trp(主按钮), True, True), (trp(次按钮), False, False)],
                        宽=520, 图标级别=图标级别, 正文=正文))
    except Exception:
        return False


# 英文名别名，方便 Qt 侧代码按惯例调用
confirm = 确认


def ask_errors(父窗, 主题, 条目, 标题=None):
    """有错误：只有一个「知道了」，点完返回 False（调用方据此拦下迁移）。"""
    try:
        _弹(父窗, 主题, 标题 or "迁移前自检没通过",
            "下面这些不解决，迁移跑不起来：",
            [("fail", x) for x in list(条目)[:12]],
            [(trp("知道了"), True, True)], 图标级别="fail")
    except Exception:
        return False
    return False


def ask_warnings(父窗, 主题, 条目, 标题=None):
    """只有提醒：问一句，返回 True 表示照样开始。"""
    try:
        值 = _弹(父窗, 主题, 标题 or "迁移前自检有提醒",
                 "这些不影响运行，但结果可能不是你要的：",
                 [("warn", x) for x in list(条目)[:12]],
                 [(trp("开始迁移"), True, True), (trp("先不开始"), False, False)])
    except Exception:
        return False
    return bool(值)


def show_precheck(parent, result):
    """展示自检结果（签名同 ui.qt_main.migration.show_precheck）。

    有 fail → 弹错误卡并返回 False；只有 warn → 问继续与否；没有条目 → 直接 True
    （不弹窗，调用方自己记一条「自检通过」）。
    """
    items = result.get("items") or []
    fails = [c.get("text", "") for c in items if c.get("level") == "fail"]
    warns = [c.get("text", "") for c in items if c.get("level") == "warn"]
    if fails:
        ask_errors(parent, _主题(parent), fails)
        return False
    if warns:
        return ask_warnings(parent, _主题(parent), warns)
    return True


def _主题(parent):
    try:
        from ui.qt_main.dialog_style import theme_for
        return theme_for(parent)
    except Exception:
        return dict(getattr(parent, "theme", None) or {})


# 开始迁移按钮的绿（同 Tk dialogs.ask_migrate_confirm 的 create_gradient_button 色值）
_开始绿 = ("#00c853", "#00e676")
_取消灰 = ("#757575", "#9e9e9e")


def ask_migrate_confirm(parent, 主题, info):
    """正式迁移前的二次确认（对齐 Tk dialogs.ask_migrate_confirm）。

    info 用 Qt 侧的键名：src / tgt / world / mods / configs / extras / files /
    size（字节）/ overwrite / extra_overwrite。返回 True 表示用户点了开始迁移。
    """
    主题 = 主题 or {}
    深 = _亮度(主题.get("bg") or "#f0f0f0") < 140
    错色 = 主题.get("fail_fg") or ("#ff6b6b" if 深 else "#c62828")
    mb = 1024.0 * 1024.0
    覆盖 = bool(info.get("overwrite"))
    其它覆盖 = bool(info.get("extra_overwrite"))
    行们 = [
        (trp("源"), _shorten_path(info.get("src")), False, "path"),
        (trp("目标"), _shorten_path(info.get("tgt")), False, "path"),
        (trp("存档"), str(info.get("world") or trp("（未填）")), False,
         "id" if info.get("world") else None),
        (trp("要复制"), trp("模组 {0} · config {1} · 其它 {2} ｜ 共 {3} 个文件 / {4:.1f} MB",
                            info.get("mods", 0), info.get("configs", 0),
                            info.get("extras", 0), info.get("files", 0),
                            float(info.get("size", 0)) / mb)),
        (trp("同名文件"), trp("模组：{0} ｜ 其它文件：{1}",
                             trp("覆盖（先备份）" if 覆盖 else "跳过（目标保持不动）"),
                             trp("覆盖（先备份）" if 其它覆盖 else "跳过（目标保持不动）")),
         覆盖 or 其它覆盖, "bad" if 覆盖 or 其它覆盖 else None),
    ]
    调色 = 配色(主题)
    impact = info.get("impact")
    if impact:
        行们.append((trp("影响范围"), impact["summary"], bool(impact["counts"]["conflict"])))
    dlg = _Card(parent, 调色, trp("开始迁移前，请核对目标实例和文件变动"),
                "", "", [], 行们,
                [(trp("开始迁移"), True, True, _开始绿, 34, 150),
                 (trp("取消"), False, False, _取消灰, 34, 104)],
                宽=560, 图标级别="warn", 标题色=错色,
                脚注=("迁移前会自动备份目标实例的 mods / config / saves，出问题可一键回滚。",
                     "不想每次都问：设置 → 🚚 迁移与分类 → 关掉「正式迁移前再确认一次」。"))
    if impact and impact["text"]:
        details = SmoothLogText(dlg)
        details.setReadOnly(True)
        details.setWordWrapMode(QtGui.QTextOption.WrapAtWordBoundaryOrAnywhere)
        details.setAccessibleName(trp("迁移明细"))
        details.setStyleSheet("QTextEdit {color:%s;background:%s;border:1px solid %s;"
                              "border-radius:6px;padding:5px;}" %
                              (调色["字"], 调色["条"], 调色["边"]))
        details._data_colors = DataHighlighter(details.document(), dlg.theme)
        details.setPlainText(impact["text"])
        details.setFixedHeight(_u(118))
        dlg._outer.insertWidget(2, details)
        dlg.adjustSize()
    dlg._last_value = lambda: False
    dlg.exec()
    return bool(dlg.value())
