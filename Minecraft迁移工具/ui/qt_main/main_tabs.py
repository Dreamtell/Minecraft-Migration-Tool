# ui/qt_main/main_tabs.py
"""主界面的清单页签:Tk 的 ui/rounded_tabs.RoundedTabs 在 Qt 里的对应物。

和 Tk 一致的地方(逐项对过 rounded_tabs.py):
  · 药丸高 34、半径 12、左右内边距 22、间隙 4、条高 44、第一块左边距 6、选中块 170ms OutCubic 滑动
  · 标签「名字 + 条数」两段画:数字用数据色(tab_num_fg;选中块上换亮一档 tab_num_sel_fg)
  · 选中块的字色:块底亮用深字 #202020,暗用白字
  · 条右端挂尾部药丸(⚠ 更新提醒 / 🔁 应用上次记录):**按住 1 秒才触发**(防误点),
    按住期间药丸从左往右填满,松手/移出作废
  · 锁定:迁移 / 扫描期间不让切页(set_locked)
  · 页面切入:新页从下方 10px 滑到位,150ms OutCubic。滑的是一张快照,页本身在动画期间
    不动也不重排(见 _SnapSlide),动画结束才显示 —— 否则每帧重画整页,144Hz 下药丸会掉帧
  · 时长固定，不再受「特效强度」影响（用户要求把页签切换从特效强度里摘出来）

对外模仿 QTabWidget 的一个子集(addTab / widget / count / setTabText / tabText / setCurrentIndex /
currentIndex / currentChanged / tabBar),主窗口里原来按 QTabWidget 写的代码基本不用改。
"""
import re
import time

from PySide6 import QtCore, QtGui, QtWidgets

from ui.qt_frame_anim import FrameAnim, FrameTimer, TransitionInput, draw_slide
from ui import qt_button_icons as icons
from ui.qt_main import backdrop
from ui import qt_gpu

BAR_H = 44
PILL_H = 34
PILL_Y = 5
PAD_X = 22
GAP = 4
RADIUS = 12
SLIDE_MS = 170
PAGE_MS = 150
LEFT = 6
LONG_PRESS_S = 1.0

_TAIL_NUM = re.compile(r"^(.*?)(\d+)$", re.S)


def _anim_scale():
    # 页签切换不再受「特效强度」影响（用户明确要求摘出来），恒定为 1。
    return 1.0


def _lighten(h, amount=40):
    c = QtGui.QColor(h)
    return QtGui.QColor(min(255, c.red() + amount), min(255, c.green() + amount),
                        min(255, c.blue() + amount))


def _is_dark(theme):
    c = QtGui.QColor((theme or {}).get("bg", "#f0f0f0"))
    return c.lightness() < 128


class _Bar(QtWidgets.QWidget):
    """药丸那一条:自己画,自己处理悬停/点击/长按。"""

    clicked = QtCore.Signal(int)

    def __init__(self, tabs):
        super().__init__(tabs)
        self._tabs = tabs
        self.setFixedHeight(BAR_H)
        self.setMouseTracking(True)
        self._hover = -1
        self._tail_hover = -1
        self._press = -1                 # 正被按住的尾按钮
        self._press_t0 = 0.0
        self._press_timer = FrameTimer(self)
        self._press_timer.timeout.connect(self._tick_press)
        self._sel_x = 0.0
        self._sel_w = 0.0
        self._anim = FrameAnim(self)
        self._anim.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        # 结束时按当前几何校准:滑动期间标签文字可能改过(条数变了),不然会停在旧尺寸上
        self._anim.finished.connect(self._on_anim_done)

    # ---- 几何 ----
    def font_(self):
        f = QtGui.QFont(self.font())
        f.setPointSizeF(9.0)
        f.setBold(True)
        return f

    def _tail_span(self, label_end):
        """尾部药丸区:(起点, 右端)。

        起点 = 最后一个标签后留一个 GAP,压到标签右边 GAP 那条线为止;右端 = 右内边距
        (width-6)。宽度为 0(还没布局)时退回标签末尾,免得按 0 宽算出一串负坐标。
        """
        if self.width() <= 0:
            return float(label_end), float(label_end)
        return float(label_end), float(self.width()) - 6.0

    def tail_available(self):
        """尾部药丸区真正能用的宽度。宽度为 0(还没布局)时返回 0,调用方据此跳过判断。

        和 layout_items 取同一段区间(见 _tail_span):差一个 GAP 就会出现「这里判定放得下、
        实际画出来过界」。
        """
        if self.width() <= 0:
            return 0.0
        fm = QtGui.QFontMetrics(self.font_())
        x = LEFT
        for t in self._tabs._labels:
            x += fm.horizontalAdvance(t) + PAD_X * 2 + GAP
        first, right = self._tail_span(x)
        return max(0.0, right - first)

    def layout_items(self):
        """返回 ([(x, w)...标签], [(x, w)...尾按钮])。

        尾按钮贴右端;药丸区放不下时**压缩每颗的宽度**(而不是把起点夹回标签后面就完事——
        那样宽度没变,右边缘照样冲出控件,最右边那颗连点都点不到)。
        返回的 (x, w) 是绘制和命中测试的唯一来源,别在别处另算一套。
        """
        fm = QtGui.QFontMetrics(self.font_())
        x = LEFT
        tabs = []
        for t in self._tabs._labels:
            w = fm.horizontalAdvance(t) + PAD_X * 2
            tabs.append((x, w))
            x += w + GAP
        tails = []
        if self._tabs._tails:
            ws = [float(fm.horizontalAdvance(t["text"]) + PAD_X * 2) for t in self._tabs._tails]
            n = len(ws)
            gaps = GAP * (n - 1)
            first, right = self._tail_span(x)
            avail = max(0.0, right - first)
            if sum(ws) + gaps > avail:
                # 均分可用宽度:下限 40 是「还看得出是个药丸、手指点得中」的底线。
                # 文字放不下由 _tail_text 的右端省略收尾,这里只管几何。
                # ⚠ 药丸区窄到 46px 以下时这个下限就兜不住了(右边缘会越界 40-avail)。
                # 主窗口最小 720 ⇒ 药丸区最少也有 240 左右,走不到;嵌进更窄的宿主时才会。
                cap = max(40.0, (avail - gaps) / n) if n else 0.0
                ws = [min(w, cap) for w in ws]
            # 从右端倒推起点:哪怕压到下限也顶多贴着标签,绝不会越过右内边距
            start = max(0.0, right - (sum(ws) + gaps))
            for w in ws:
                tails.append((start, w))
                start += w + GAP
        return tabs, tails

    def snap_selection(self):
        tabs, _ = self.layout_items()
        i = self._tabs._cur
        if 0 <= i < len(tabs):
            self._sel_x, self._sel_w = float(tabs[i][0]), float(tabs[i][1])
        self.update()

    def slide_to(self, idx, animate):
        tabs, _ = self.layout_items()
        if not (0 <= idx < len(tabs)):
            return
        x, w = tabs[idx]
        scale = _anim_scale()
        self._anim.stop()
        if animate and scale > 0 and self._sel_w > 0:
            self._anim.setDuration(max(1, int(SLIDE_MS * scale)))
            self._anim.setStartValue(QtCore.QPointF(self._sel_x, self._sel_w))
            self._anim.setEndValue(QtCore.QPointF(float(x), float(w)))
            self._anim.start()
        else:
            self._sel_x, self._sel_w = float(x), float(w)
            self.update()

    def _on_anim(self, v):
        self._sel_x, self._sel_w = float(v.x()), float(v.y())
        self.update()

    def _on_anim_done(self):
        """动画跑完:按当前标签宽度重新贴一次,别停在启动时算出的旧几何上。"""
        self._sel_x = float(self._sel_x)
        self.snap_selection()

    def _hit(self, x):
        tabs, _ = self.layout_items()
        for i, (px, pw) in enumerate(tabs):
            if px <= x < px + pw:
                return i
        return -1

    def _hit_tail(self, x):
        _, tails = self.layout_items()
        for i, (px, pw) in enumerate(tails):
            if px <= x < px + pw:
                return i
        return -1

    # ---- 事件 ----
    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._anim.stop()
        self.snap_selection()

    def hideEvent(self, e):
        self._cancel_press()
        self._anim.stop()
        self.snap_selection()
        super().hideEvent(e)

    def mouseMoveEvent(self, e):
        x = int(e.position().x())
        if self._tabs.locked:
            self.setCursor(QtCore.Qt.ArrowCursor)
            return
        i, tail = self._hit(x), self._hit_tail(x)
        if tail >= 0 and not self._tabs._tails[tail].get("enabled", True):
            tail = -1                           # 禁用的药丸:不给悬停、不给手型
            i = -1 if self._hit(x) < 0 else i
        if self._press >= 0 and tail != self._press:
            self._cancel_press()
        self.setCursor(QtCore.Qt.PointingHandCursor if (i >= 0 or tail >= 0)
                       else QtCore.Qt.ArrowCursor)
        new_h = i if tail < 0 else -1
        if new_h != self._hover or tail != self._tail_hover:
            icons.forget(self)
            self._hover, self._tail_hover = new_h, tail
            self.update()

    def leaveEvent(self, e):
        self._cancel_press()
        if self._hover != -1 or self._tail_hover != -1:
            self._hover = self._tail_hover = -1
            self.update()
        super().leaveEvent(e)

    def event(self, e):
        """抓取被收回 / 窗口失活时也取消长按 —— 这两种情况都收不到 mouseReleaseEvent。"""
        if e.type() in (QtCore.QEvent.UngrabMouse, QtCore.QEvent.WindowDeactivate):
            self._cancel_press()
        return super().event(e)

    def mousePressEvent(self, e):
        if e.button() != QtCore.Qt.LeftButton or self._tabs.locked:
            return
        x = int(e.position().x())
        tail = self._hit_tail(x)
        if tail >= 0:
            if not self._tabs._tails[tail].get("enabled", True):
                return
            self._press, self._press_t0 = tail, time.perf_counter()
            self._press_timer.start()
            self.update()
            return
        i = self._hit(x)
        if i >= 0:
            self.clicked.emit(i)

    def mouseReleaseEvent(self, e):
        self._cancel_press()
        super().mouseReleaseEvent(e)

    # ---- 长按尾按钮 ----
    def press_progress(self):
        if self._press < 0:
            return 0.0
        return min(1.0, (time.perf_counter() - self._press_t0) / LONG_PRESS_S)

    def _cancel_press(self):
        if self._press >= 0:
            self._press = -1
            self._press_timer.stop()
            self.update()

    def _tick_press(self):
        if self._press < 0:
            self._press_timer.stop()
            return
        # 鼠标抓取可能被系统收回(弹出菜单 / 切窗口 / 别的窗口抢走 capture):这时收不到
        # mouseReleaseEvent,只靠进度判断就会在松手之后照样触发。左键已经不按着就取消。
        if not (QtGui.QGuiApplication.mouseButtons() & QtCore.Qt.LeftButton):
            self._cancel_press()
            return
        if self.press_progress() >= 1.0:
            idx = self._press
            self._cancel_press()
            tails = self._tabs._tails
            cmd = tails[idx].get("command") if 0 <= idx < len(tails) else None
            if cmd:
                cmd()
            return
        self.update()

    # ---- 配色 ----
    def _tab_colors(self):
        th = self._tabs.theme
        base = QtGui.QColor(th.get("button_bg", "#e0e0e0"))
        hover = _lighten(th.get("button_bg", "#e0e0e0"))
        sel = QtGui.QColor(th.get("accent_fill") or th.get("card_sel_bar") or th.get("accent_bg", "#2f7fd1"))
        lum = 0.299 * sel.red() + 0.587 * sel.green() + 0.114 * sel.blue()
        sel_fg = QtGui.QColor(th.get("accent_ink", "#202020" if lum > 170 else "#ffffff"))
        return base, hover, sel, sel_fg

    def _tail_color(self, kind, slot):
        dark = _is_dark(self._tabs.theme)
        if slot == "apply":
            if kind == "hover":
                return "#155a86" if dark else "#bfe0f7"
            return "#12496e" if dark else "#d6ecfb"
        if kind == "hover":
            return "#5f1b1e" if dark else "#f8cfc9"
        return "#4d1517" if dark else "#fde5e1"

    def _tail_fg(self, slot):
        dark = _is_dark(self._tabs.theme)
        if slot == "apply":
            return "#66c6ff" if dark else "#1565a8"
        return "#ff6b70" if dark else "#c5221f"

    # ---- 绘制 ----
    def _tail_text(self, j, w):
        """药丸上真正要画的字。

        宽度可能被 layout_items 压缩过:原文照画只会被裁掉半截字,看着像坏了。
        留 12px 给两端的内边距做右端省略;放得下时 elidedText 原样返回 ——
        和压缩功能加进来之前逐像素一致。
        """
        fm = QtGui.QFontMetrics(self.font_())
        return fm.elidedText(self._tabs._tails[j]["text"], QtCore.Qt.ElideRight,
                             int(max(0, w - 12)))

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        th = self._tabs.theme
        # 有背景图时不上底色:铺了就把图盖住,用户看到的是「只有卡片缝隙透光」。
        # 只看**本窗口**有没有图:全局 is_active() 在别的窗口装了图时会误判。
        if not backdrop.is_active_for(self.window()):
            p.fillRect(self.rect(), QtGui.QColor(th.get("bg", "#f0f0f0")))
        base, hover, sel, sel_fg = self._tab_colors()
        tabs, tails = self.layout_items()
        font = self.font_()
        p.setFont(font)
        fm = QtGui.QFontMetrics(font)
        p.setPen(QtCore.Qt.NoPen)
        # 先铺所有药丸、最后才写字(滑动中的选中块不能盖住邻居的字)
        for i, (x, w) in enumerate(tabs):
            if i == self._tabs._cur:
                continue
            p.setBrush(hover if (i == self._hover and not self._tabs.locked) else base)
            p.drawRoundedRect(QtCore.QRectF(x, PILL_Y, w, PILL_H), RADIUS, RADIUS)
        if self._tabs._cur >= 0 and self._sel_w > 0:
            p.setBrush(sel)
            p.drawRoundedRect(QtCore.QRectF(self._sel_x, PILL_Y, self._sel_w, PILL_H),
                              RADIUS, RADIUS)
        for j, (x, w) in enumerate(tails):
            t = self._tabs._tails[j]
            col = QtGui.QColor(self._tail_color("hover" if j == self._tail_hover else "normal",
                                                t["kind"]))
            if not t.get("enabled", True):          # 禁用:往窗口底色靠 65%,看着是「点不动」
                bgc = QtGui.QColor(th.get("bg", "#f0f0f0"))
                col = QtGui.QColor(int(col.red() * 0.35 + bgc.red() * 0.65),
                                   int(col.green() * 0.35 + bgc.green() * 0.65),
                                   int(col.blue() * 0.35 + bgc.blue() * 0.65))
            p.setBrush(col)
            p.drawRoundedRect(QtCore.QRectF(x, PILL_Y, w, PILL_H), RADIUS, RADIUS)
            if j == self._press:                   # 长按进度:从左往右填满(提亮 46)
                filled = w * self.press_progress()
                p.save()
                clip = QtGui.QPainterPath()
                clip.addRoundedRect(QtCore.QRectF(x, PILL_Y, w, PILL_H), RADIUS, RADIUS)
                p.setClipPath(clip)
                p.fillRect(QtCore.QRectF(x, PILL_Y, filled, PILL_H),
                           _lighten(self._tail_color("normal", t["kind"]), 46))
                p.restore()
        # 字
        cy = PILL_Y + PILL_H / 2.0
        animated = None
        for i, (x, w) in enumerate(tabs):
            label = self._tabs._labels[i]
            m = _TAIL_NUM.match(label)
            main, num = (m.group(1), m.group(2)) if m else (label, "")
            is_sel = (i == self._tabs._cur)
            total = max(fm.horizontalAdvance(main) + (fm.horizontalAdvance(num) if num else 0),
                        fm.horizontalAdvance(label))
            x0 = x + max(0, (w - total) // 2)
            p.setPen(sel_fg if is_sel else QtGui.QColor(th.get("fg", "#000000")))
            rect = QtCore.QRectF(x0, cy - 20, fm.horizontalAdvance(main) + 4, 40)
            active = i == self._hover and not self._tabs.locked
            area = icons.paint_label(self, p, rect, main, centered=False, schedule=False,
                                     hovered=active)
            if active and area:
                animated = area
            if num:
                key = "tab_num_sel_fg" if is_sel else "tab_num_fg"
                p.setPen(QtGui.QColor(th.get(key) or th.get("data_num_fg") or th.get("fg", "#000")))
                p.drawText(QtCore.QRectF(x0 + fm.horizontalAdvance(main), cy - 20,
                                         fm.horizontalAdvance(num) + 4, 40),
                           QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, num)
        for j, (x, w) in enumerate(tails):
            t = self._tabs._tails[j]
            p.setPen(QtGui.QColor(self._tail_fg(t["kind"]) if t.get("enabled", True)
                                  else th.get("muted_fg", "#888888")))
            # 宽度被压缩过就右端省略(见 _tail_text),别让文字压在邻居身上
            txt = self._tail_text(j, w)
            rect = QtCore.QRectF(x, PILL_Y, w, PILL_H)
            if t.get("enabled", True):
                active = j == self._tail_hover and not self._tabs.locked
                area = icons.paint_label(self, p, rect, txt, schedule=False, hovered=active)
                if active and area:
                    animated = area
            else:
                p.drawText(rect, QtCore.Qt.AlignCenter, txt)
        p.end()
        if animated is not None and self.isVisible() and self.isEnabled():
            icons.schedule_area(self, animated)
        else:
            icons.forget(self)


class _SnapSlide(qt_gpu.PaintWidget):
    """切页动画期间盖在页面上的那张位图。

    为什么不让页本身滑动:Qt 里每挪一像素,露出来的区域都要重画,页里装着 QTextEdit
    和一整排自绘按钮时,144Hz 下一帧的预算(7ms)很容易被吃掉,药丸的补间就掉帧 ——
    用户看到的就是"药丸卡顿"(Tk 那边是原生控件,移动便宜,所以同样的写法不显)。
    这里在切页前把目标页按**最终尺寸**排一次版、拍成位图;动画只挪这张图,
    页本身固定不动、保持隐藏,动画结束再显示 —— 动画期间页里的布局/文档一次都不用重算。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pix = None
        self._backdrop = None
        self._video = qt_gpu.VideoOverlay(self, self._draw_page)
        self.offset = 0.0
        self._bg = QtGui.QColor("#f0f0f0")
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(QtCore.Qt.WA_NoSystemBackground, True)
        self.hide()

    def set_bg(self, color):
        self._bg = QtGui.QColor(color)
        self.update()

    def set_pixmap(self, pix):
        self._pix = pix
        self._backdrop = None
        if pix is not None and qt_gpu.active(self.canvas):
            if backdrop.is_active_for(self.window()):
                self._backdrop = self.window().findChild(backdrop.Backdrop)
            animated = self._backdrop is not None and self._backdrop.is_animated()
            self.canvas.setVisible(not animated)
            if animated:
                self._video.start(self._backdrop._video_layer)
        self.update()

    def hideEvent(self, event):
        if self._video.layer is not None:
            self._video.stop()
        super().hideEvent(event)

    def update(self, *args):
        if self._video.layer is not None:
            self._video.layer.request_frame()
        else:
            super().update(*args)

    def draw_content(self, p):
        if self._video.layer is not None and not self._backdrop._capturing_foreground:
            return
        if self._backdrop is not None and qt_gpu.active(self.canvas) and not self.canvas.isHidden():
            self._backdrop.draw_static(p, self)
        elif not backdrop.is_active_for(self.window()):
            p.fillRect(self.rect().adjusted(0, 0, 1, 1), self._bg)
        self._draw_page(p)

    def _draw_page(self, p):
        if self._pix is not None and not self._pix.isNull():
            draw_slide(p, self._pix, self.offset)


class _LegendCache(QtWidgets.QGraphicsEffect):
    """仅缓存图例自身的透明小图，不把下面的视频或上面的编辑器一起定格。"""

    def __init__(self, label):
        super().__init__(label)
        self._key = None
        self._pix = None

    def draw(self, painter):
        # QLabel 的文字、QSS 和调色板都可能在页隐藏时更新，不能只在首次显示时拍。
        label = self.parent()
        key = (label.text(), label.size(), label.devicePixelRatioF(), label.font(),
               label.palette().cacheKey(), label.styleSheet(), label.isEnabled())
        if key != self._key:
            pix = self.sourcePixmap(QtCore.Qt.LogicalCoordinates, None,
                                    QtWidgets.QGraphicsEffect.NoPad)
            if pix.isNull():
                self.drawSource(painter)
                return
            self._pix, self._key = pix, key
        painter.drawPixmap(0, 0, self._pix)


class _Pages(QtWidgets.QWidget):
    """页面容器:只显示当前页,切换时新页从下方 10px 滑到位。

    滑动期间真正显示的是一张快照(见 _SnapSlide),目标页在动画结束后才显示。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pages = []
        self._bg = QtGui.QColor("#f0f0f0")
        self._anim = FrameAnim(self)
        self._anim.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        self._anim.finished.connect(self._on_anim_done)
        self._cur_page = None
        self._dy = 0
        self._sliding = False
        self._slide = _SnapSlide(self)
        self._input = TransitionInput(self._slide, self._interrupt)
        self._activate_timer = QtCore.QTimer(self)
        self._activate_timer.setSingleShot(True)
        self._activate_timer.timeout.connect(self._end_slide)
        # 预热:一页一拍,每拍之间让出一次事件循环(见 prewarm)
        self._prewarm_timer = QtCore.QTimer(self)
        self._prewarm_timer.setInterval(0)
        self._prewarm_timer.timeout.connect(self._prewarm_step)
        self._prewarm_idx = 0
        self._first_show = True

    def showEvent(self, event):
        super().showEvent(event)
        if self._first_show:
            # 不等第一次点 config 才排版、栅格化图例；从托盘恢复时不重复预热。
            self._first_show = False
            self.prewarm()

    def _interrupt(self):
        self._anim.stop()
        self._dy = 0
        self._end_slide()

    def hideEvent(self, event):
        self._prewarm_timer.stop()
        self._interrupt()
        super().hideEvent(event)

    def add(self, page):
        page.setParent(self)
        page.hide()
        page.setGeometry(0, 0, self.width(), self.height())
        # config 页底部的单行图例含粗体 emoji，Windows 下随视频逐帧排字会拖慢整窗。
        # 只缓存这个页面直属的单行标签，跳过换行说明、编辑器内的提示和已有特效的控件。
        direct = QtCore.Qt.FindDirectChildrenOnly
        if page.findChild(QtWidgets.QTextEdit, "configListEdit", direct) is not None:
            for label in page.findChildren(QtWidgets.QLabel, options=direct):
                if label.text() and not label.wordWrap() and label.graphicsEffect() is None:
                    label.setGraphicsEffect(_LegendCache(label))
        self._pages.append(page)

    def set_bg(self, color):
        self._bg = QtGui.QColor(color)
        self._slide.set_bg(color)
        if self._sliding:
            # 换肤截图前撤掉旧主题的整页位图，包含落位后等待激活的那几帧。
            self._anim.stop()
            self._dy = 0
            self._end_slide()
        self.update()

    def paintEvent(self, e):
        # 快照滑动时位图下移 10px,顶上露出的那一条就是这里;页本身是透明的裸
        # QWidget,不铺底就透出未绘制的黑底。
        p = QtGui.QPainter(self)
        # 有背景图时留空,让图从页面上透出来(页本身是透明裸 QWidget)。
        # 同 _Bar.paintEvent:只认本窗口的图。
        if not backdrop.is_active_for(self.window()):
            p.fillRect(self.rect(), self._bg)
        p.end()

    def _fit_all(self):
        """把每一页都摆成容器大小(包括藏着的)。

        藏着的页如果不摆,切过去时要当场重排一遍(877 行的文本框重排文本,真窗口里
        实测能到 20ms+),正好卡在切页动画起步那一帧上。这里提前摆好,切页时只差拍照。
        """
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return
        for pg in self._pages:
            if pg.geometry().getRect() != (0, 0, w, h):
                pg.setGeometry(0, 0, w, h)

    # ---- 快照预热 ----
    def prewarm_before_show(self):
        """闪屏期间主窗已经离屏绘制过当前页，补齐隐藏页。"""
        if not self._first_show or self.size().isEmpty():
            return
        self._fit_all()
        for page in self._pages:
            if page is not self._cur_page and self._snapshot(page) is None:
                return
        self._first_show = False

    def prewarm(self, delay_ms=180):
        """空闲时按顺序拍一遍隐藏页(位图直接丢掉)，当前页已经随窗口绘制过。

        第一次 `_snapshot` 要现做这页的布局和字体栅格:真窗口 1000x1080 实测
        冷 10~14ms、再拍 2~3ms。这 10ms 正好落在「点击 → 药丸第一帧」之间,
        用户看到的就是切页先顿一下。预热之后那次点击同步部分只剩 2~3ms。

        一页一拍、每拍之间让出一次事件循环:三页连着拍会自己凑成一次 ~30ms 的卡顿。
        """
        self._prewarm_idx = 0
        if self._pages:
            self._prewarm_timer.start(max(0, int(delay_ms)))

    def _prewarm_step(self):
        if not self.isVisible() or self._prewarm_idx >= len(self._pages):
            self._prewarm_timer.stop()
            return
        clock = getattr(self.window(), "_frame_anim_clock", None)
        if self._sliding or (clock is not None and clock.isActive()):
            # 关掉闪屏时仍分批预热，避开同窗的悬停、按下和切页动画。
            # delay_ms 可以是 0，改为隔 200ms 重试，避免空转。
            self._prewarm_timer.stop()
            self._prewarm_timer.start(200)
            return
        page = self._pages[self._prewarm_idx]
        self._prewarm_idx += 1
        if page is not self._cur_page and page.width() > 0 and page.height() > 0:
            self._snapshot(page)              # 结果不要:要的是它把布局/字体栅格做热
        if self._prewarm_idx >= len(self._pages):
            self._prewarm_timer.stop()

    def show_page(self, idx, animate):
        self._anim.stop()
        self._end_slide(show_page=False)       # 上一次滑动没收尾:位图收起,页交给下面的循环处理
        target = self._pages[idx] if 0 <= idx < len(self._pages) else None
        for pg in self._pages:
            pg.hide()
        self._cur_page = target
        if target is None:
            return
        w, h = self.width(), self.height()
        # 先把页摆到最终位置:动画期间不用再改它的几何,显示时也不用再重排一次
        if w > 0 and h > 0:
            target.setGeometry(0, 0, w, h)
        scale = _anim_scale()
        if animate and scale > 0 and w > 0 and h > 0:
            # 页藏着拍:让它先 show 再拍会触发一次性的 polish/首帧,真窗口里实测偶发 18ms
            pix = self._snapshot(target)
            if pix is not None:
                # 页继续藏,动画只挪位图;结束(或窗口尺寸变了)再把它显示出来
                self._sliding = True
                self._dy = 10
                self._slide.setGeometry(0, 0, w, h)
                self._slide.offset = 10.0
                self._slide.set_pixmap(pix)
                self._slide.show()
                self._slide.raise_()
                self._anim.setStartValue(10.0)
                self._anim.setEndValue(0.0)
                self._anim.setDuration(max(1, int(PAGE_MS * scale)))
                self._anim.start()
                return
            # 拍不出位图(极少见):退回老办法,直接挪真页
            target.show()
            self._dy = 10
            self._anim.setStartValue(10.0)
            self._anim.setEndValue(0.0)
            self._anim.setDuration(max(1, int(PAGE_MS * scale)))
            self._anim.start()
        else:
            target.show()
            self._dy = 0
        self._place()

    def _snapshot(self, page):
        """把页(可以是藏着的)按当前尺寸拍成位图。

        藏着的页不会自己跑布局,先把布局压实;实测藏着的页拍出来和显示着的完全一样
        (逐像素比对过),但不会像 show 一下再拍那样偶发一次几十毫秒的尖峰。

        不能直接用 page.grab():页是没有自绘背景的裸 QWidget,圆角外边距这类透明处
        拿到的是一块未初始化的内存,真实平台上就是纯黑(截图里卡片上方/右侧的黑边)。
        先填一层主题底色再 render,透明处露出来的就是窗口底色。
        """
        try:
            lay = page.layout()
            if lay is not None:
                lay.activate()
            dpr = page.devicePixelRatioF() or 1.0
            pix = QtGui.QPixmap(max(1, round(page.width() * dpr)),
                                max(1, round(page.height() * dpr)))
            pix.setDevicePixelRatio(dpr)
            # 有背景图时必须拍成**透明底**:这张图在滑动期间盖住整块页区域,
            # 填主题底色就等于把背景图糊掉 150ms(用户看到的就是「切页时图变成一块死灰」)。
            # _SnapSlide 那边已经配合成「有图时不再铺底色」,两边要一致。
            pix.fill(QtCore.Qt.transparent
                     if backdrop.is_active_for(page.window()) else self._bg)
            # 不带 DrawWindowBackground:否则 Qt 会拿页自己的 palette 窗口色把刚填好的
            # 主题底整个盖掉(裸 QWidget 的 palette 是系统默认浅色,深色主题下会亮一圈)。
            page.render(pix, QtCore.QPoint(), QtGui.QRegion(),
                        QtWidgets.QWidget.RenderFlag.DrawChildren)
        except Exception:
            return None
        return None if pix.isNull() else pix

    def _on_anim(self, v):
        if self._sliding:
            self._slide.offset = float(v)
            self._slide.update()
        else:
            self._dy = round(float(v))
            self._place()

    def _on_anim_done(self):
        self._dy = 0
        if self._sliding:
            # 页动画(150ms)比药丸(170ms)短:现在就显示页的话,页的首帧会挤在药丸最后
            # 几帧里(实测药丸最后一帧被拖到 17-23ms)。等药丸落位再激活 —— 位图这时
            # 已经停在最终位置,画面上看不出这几十毫秒。
            delay = int(max(0.0, (SLIDE_MS - PAGE_MS) * _anim_scale())) + 8
            self._activate_timer.start(delay)
            return
        self._end_slide()
        self._place()

    def _end_slide(self, show_page=True):
        """结束快照滑动:收起位图。默认把真正的页显示出来(滚动区在这时才激活);
        切到别的页时由调用方传 False —— 那一页马上要被藏起来,不用先亮一下。"""
        self._activate_timer.stop()
        if not self._sliding:
            self._slide.hide()
            return
        self._sliding = False
        self._slide.hide()
        self._slide.set_pixmap(None)
        self._place()
        if show_page and self._cur_page is not None:
            self._cur_page.show()

    def _place(self):
        if self._cur_page is not None:
            self._cur_page.setGeometry(0, self._dy, self.width(), self.height())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit_all()
        if self._sliding:                      # 动画中窗口变了:直接到位,别让快照和页对不上
            self._anim.stop()
            self._dy = 0
            self._end_slide()
        else:
            self._place()


class TailHandle:
    """尾部药丸的句柄:一个自绘药丸没有自己的 QWidget,这里模仿 QPushButton 的最小接口,
    让主窗口和测试可以按「按钮」的方式读写它(文字 / 可用 / 可见 / 点击)。

    click() 直接触发命令——给键盘和程序用;真人鼠标走长按 1 秒(防误点,同 Tk)。
    """

    def __init__(self, tabs, key, kind, text="", command=None, visible=True,
                 priority=5):
        self._tabs = tabs
        self.key = key
        self.kind = kind
        self._text = str(text)
        self.command = command
        self._enabled = True
        self._visible = bool(visible)
        # 放不下时先去掉谁:数字小的先走。主入口(应用上次记录)给大值,
        # 单纯提示类的给小值。都一样时一颗也不丢,全部等分压缩 + 右端省略文字
        # (丢谁都是丢一个入口,压窄至少还点得中)。
        self.priority = int(priority)

    def text(self):
        return self._text

    def setText(self, text):
        self._text = str(text)
        self._tabs._sync_tails()

    def isEnabled(self):
        return self._enabled

    def setEnabled(self, on):
        self._enabled = bool(on)
        self._tabs._sync_tails()

    def isVisible(self):
        return self._visible

    def setVisible(self, on):
        self._visible = bool(on)
        self._tabs._sync_tails()

    def click(self):
        if self._enabled and self._visible and self.command:
            self.command()

    def parentWidget(self):
        return self._tabs


class MainTabs(QtWidgets.QWidget):
    currentChanged = QtCore.Signal(int)

    def __init__(self, theme, parent=None):
        super().__init__(parent)
        self.theme = dict(theme or {})
        self._labels = []
        self._tails = []                 # 真正画出来的(只含可见的)
        self._handles = []               # 全部句柄(含隐藏的),顺序固定
        self._cur = -1
        self.locked = False
        self.bar = _Bar(self)
        self.bar.clicked.connect(self._on_bar_click)
        self.pages = _Pages(self)
        self.pages.set_bg(self._bg_color())
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.bar)
        lay.addWidget(self.pages, 1)

    # ---- QTabWidget 风格的接口 ----
    def addTab(self, page, label):
        self._labels.append(str(label))
        self.pages.add(page)
        idx = len(self._labels) - 1
        if self._cur < 0:
            self._cur = 0
            self.pages.show_page(0, animate=False)
            self.bar.snap_selection()
        self.bar.snap_selection()
        self.bar.update()
        return idx

    def widget(self, idx):
        return self.pages._pages[idx] if 0 <= idx < len(self.pages._pages) else None

    def count(self):
        return len(self._labels)

    def tabBar(self):
        return self.bar

    def tabText(self, idx):
        return self._labels[idx] if 0 <= idx < len(self._labels) else ""

    def setTabText(self, idx, text):
        """只改文字(主界面拿它挂条数)。文字变了宽度就变:整条重排,选中块立刻贴回当前页,不做动画。

        如果此刻正在滑动(启动恢复上次页签后就紧接着写条数),先把动画停掉 —— 否则下一次
        tick 会用旧尺寸的插值把刚贴好的几何覆盖回去,结束时停在旧位置。
        """
        if not (0 <= idx < len(self._labels)) or self._labels[idx] == str(text):
            return
        self._labels[idx] = str(text)
        anim = getattr(self.bar, "_anim", None)
        if anim is not None and anim.state() == QtCore.QAbstractAnimation.Running:
            anim.stop()
        self.bar.snap_selection()
        # 标签一宽一窄,药丸区的可用宽度跟着变(清单条数 0→456 时实测只差几个像素就能
        # 把主入口挤到 1.4%):重算一遍集合,别等用户再动一下窗口。文字没变时上面已早退。
        self._sync_tails()

    def currentIndex(self):
        return self._cur

    def setCurrentIndex(self, idx, animate=True):
        if not (0 <= idx < len(self._labels)) or idx == self._cur:
            return
        old = self._cur
        self._cur = idx
        animate = animate and old >= 0 and self.isVisible()
        self.pages.show_page(idx, animate=animate)
        self.bar.slide_to(idx, animate=animate)
        self.currentChanged.emit(idx)

    def _on_bar_click(self, idx):
        if not self.locked:
            self.setCurrentIndex(idx)

    # ---- Tk RoundedTabs 的额外接口 ----
    def set_locked(self, locked):
        """锁定 / 解锁切页(迁移、扫描期间锁上)。锁上时不给悬停高亮和手型光标。"""
        self.locked = bool(locked)
        self.bar.setCursor(QtCore.Qt.ArrowCursor)
        if self.locked:
            self.bar._hover = self.bar._tail_hover = -1
            self.bar._cancel_press()
        self.bar.update()

    def add_tail(self, key, kind, text, command, visible=True, priority=5):
        """加一颗尾部药丸,返回它的句柄。kind: "warn"(红)/"apply"(蓝)。

        priority 决定窗口放不下时谁先被省掉(小的先走)。主入口别用默认值。
        """
        h = TailHandle(self, key, kind, text, command, visible, priority)
        self._handles.append(h)
        self._sync_tails()
        return h

    def _sync_tails(self):
        """按句柄状态重生成要画的尾按钮:隐藏的不画;禁用的照画但点不动、不给悬停。

        还要看宽度:药丸区放不下时按 priority 从小到大省掉——不然被裁的是最右边那颗
        (「应用上次记录」),文字没了还是次要的,点都点不到。省到只剩一颗就不省了,
        交给 layout_items 压缩宽度 + 省略文字。
        """
        tails = [{"text": h._text, "command": (h.command if h._enabled else None),
                  "kind": h.kind, "enabled": h._enabled, "handle": h,
                  "priority": h.priority}
                 for h in self._handles if h._visible]
        if tails and self.bar.width() > 0:
            fm = QtGui.QFontMetrics(self.bar.font_())
            avail = self.bar.tail_available()
            while len(tails) > 1:
                widths = [fm.horizontalAdvance(t["text"]) + PAD_X * 2 for t in tails]
                if sum(widths) + GAP * (len(widths) - 1) <= avail:
                    break
                lowest = min(t["priority"] for t in tails)
                if lowest >= max(t["priority"] for t in tails):
                    break                     # 一样重要:一颗都不丢,全部压缩 + 省略文字
                # 同优先级从右往左丢(右边的通常更次要)
                idx = max(i for i, t in enumerate(tails) if t["priority"] == lowest)
                tails.pop(idx)
        if [t["handle"].key for t in tails] != [t["handle"].key for t in self._tails]:
            self.bar._tail_hover = -1         # 列表换了,旧下标指着别人了
        self._tails = tails
        self.bar._cancel_press()
        self.bar.update()

    def resizeEvent(self, event):
        """宽度变了要重算「放得下几颗药丸」——不重算的话缩窗口时药丸还停在旧布局上。"""
        super().resizeEvent(event)
        self._sync_tails()

    def set_theme(self, theme):
        self.theme = dict(theme or {})
        self.pages.set_bg(self._bg_color())
        self.bar.update()
        self.pages.update()

    def prewarm_snapshots(self, delay_ms=180):
        """预热隐藏页的快照(见 _Pages.prewarm)。迁移开始和结束时可再调。"""
        self.pages.prewarm(delay_ms)

    def _bg_color(self):
        return self.theme.get("bg", "#f0f0f0")
