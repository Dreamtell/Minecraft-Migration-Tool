# ui/qt_main/rounded_edit.py
"""圆角单行输入框：描边、圆角、内边距全部按**物理像素**画（同 Tk 的 RoundedEntry）。

为什么不继续用 QSS：
    Tk 的 RoundedEntry 画在 canvas 上，canvas 的坐标就是物理像素 —— 描边 1px（失焦）/
    2px（聚焦）、圆角 12、左右内边距 9，全是**物理**像素。
    Qt 的 QSS 里 border-width / border-radius / padding 都按**逻辑**像素取整：
      · 125% 缩放下 1px 边框 = 1.25 个设备像素，四边抗锯齿的覆盖率还不一样
        （实测左/右 1.39、上/下 1.24），看起来就是「上下厚度不同」；
      · 圆角 12px 变成 15 个设备像素、内边距 9px 变成 11.25，框和文字对不上。
    改小数没用：实测 QSS 会把 0.8px 取整回 1px，渲染结果完全一样。

做法：
    背景和描边共用父窗口里的设备像素外沿。仅按本控件宽高算线宽会遗漏父控件的
    小数偏移，分数缩放时容易出现一边被裁掉、另一边混色。

    QSS 里给这类控件留了一条 [roundedEdit="true"] 规则，把背景/边框/内边距让出来
    （见 look.build_qss）。
"""
from PySide6 import QtCore, QtGui, QtWidgets

from ui.qt_main import backdrop, look


class RoundedLineEdit(QtWidgets.QLineEdit):
    """接口同 QLineEdit；多一个 theme，用来取底色和描边色（跟随深浅主题）。"""

    PAD_X = 9          # 左右内边距，物理像素（Tk RoundedEntry pad_x=9）
    RADIUS = 12        # 圆角半径，物理像素（Tk radius=12）
    BORDER = 1         # 失焦描边，物理像素（Tk bw=1）
    BORDER_FOCUS = 2   # 聚焦描边，物理像素（Tk bw=2）

    def __init__(self, text="", theme=None, parent=None, radius=None, pad_x=None):
        super().__init__(str(text or ""), parent)
        self._theme = dict(theme or {})
        self._radius_px = int(self.RADIUS if radius is None else radius)
        self._pad_px = int(self.PAD_X if pad_x is None else pad_x)
        self._corner_bg = None
        # ⚠ 必须关掉 QLineEdit 自带的 native frame：QSS 里 border:none 只去掉了
        # 样式表那层描边，QStyle 仍会退回 QLineEdit 自己的 frame 画一圈**方形**边框
        # （实测左上角 y=0 整行都是边框色，圆角被吃掉）。关掉之后描边只剩我们画的那层。
        self.setFrame(False)
        # QSS 靠这个属性把背景/边框/内边距让出来（见 look.build_qss）
        self.setProperty("roundedEdit", True)
        self._apply_metrics()

    # ---------------- 对外 ----------------
    def set_theme(self, theme):
        self._theme = dict(theme or {})
        self.update()

    def set_corner_bg(self, color):
        """圆角外露出来的底色（默认取主题 bg，同父容器）。"""
        self._corner_bg = color
        self.update()

    # ---------------- 内部 ----------------
    def _dpr(self):
        return float(self.devicePixelRatioF() or 1.0)

    def _apply_metrics(self):
        # 左右留白要的是 9 个物理像素，QLineEdit 的文本边距是逻辑像素
        pad = int(round(self._pad_px / self._dpr()))
        self.setTextMargins(pad, 0, pad, 0)

    def _edge_colors(self):
        th = self._theme
        bg = th.get("entry_bg", "#ffffff")
        corner = self._corner_bg or th.get("bg", "#f0f0f0")
        border = look.entry_border(th, self.hasFocus())
        return bg, corner, border

    # ---------------- 绘制 ----------------
    def paintEvent(self, e):
        dpr = self._dpr()
        bg, corner, border = self._edge_colors()
        radius = self._radius_px / dpr          # 逻辑半径 = 物理半径 / DPR

        with QtGui.QPainter(self) as p:
            rect = look.aligned_panel_rect(p, self.rect())
            if backdrop.is_active_for(self.window()):
                fill = backdrop.panel_color(self.window())
            else:
                p.fillRect(rect, QtGui.QColor(corner))
                fill = QtGui.QColor(bg)
            p.setRenderHint(QtGui.QPainter.Antialiasing, True)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(fill)
            p.drawRoundedRect(rect, radius, radius)

        super().paintEvent(e)                   # 文本 / 选区 / 光标

        bw = self.BORDER_FOCUS if self.hasFocus() else self.BORDER
        with QtGui.QPainter(self) as p:
            look.draw_physical_rounded_border(p, self.rect(), radius, border, bw)

    # ---------------- 事件 ----------------
    def focusInEvent(self, e):
        super().focusInEvent(e)
        self.update()                           # 聚焦要把 1px 描边换成 2px

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply_metrics()

    def changeEvent(self, e):
        # 拖到另一块不同缩放的屏幕上，DPR 会变，内边距要跟着重算
        if e.type() == QtCore.QEvent.DevicePixelRatioChange:
            self._apply_metrics()
        super().changeEvent(e)
        self.update()
