# ui/mw_settings.py
"""设置窗口：构建与所有选项回调。

拆自 ui/main_window.py（2026-10 拆分），方法原样搬移、未改逻辑；
状态仍在 MigrationGUI 实例上，这个类只提供方法。
"""
import os
import re
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from ui import button_prefs
from ui.mw_common import (
    LINK_GITHUB, LINK_MCMOD, LINK_MINECRAFT, LINK_PCL,
    _BIG_VIEW_BACKENDS, _BIG_VIEW_VIEWS, _BUTTON_GROUPS, _MAIN_BACKENDS,
    _BUTTON_LABELS, _DIFF_VIEWS, _EXTRA_PRESETS, _GROUP_COLORS, _GROUP_ICONS,
    _RENAME_MARKERS, _SECTION_STYLE, _mix,
)
from utils import i18n
from utils import secrets
from utils.dpi import px
from ui.slider_row import SliderRow
from ui.tk_scenery import pack_scene

# Treeview 里渲染不了彩色 emoji（会变成小方块），这里把图标从文字里剥掉
_图标正则 = re.compile(
    "[" + "\U0001F000-\U0001FAFF" + "\u2600-\u27BF" + "\u2B00-\u2BFF"
    + "\uFE0F" + "\u200D" + "]+")


def _去图标(文本):
    """去掉字符串里的 emoji / 变体选择符，并压掉多余空格。"""
    return _图标正则.sub("", str(文本)).strip()

from utils.helpers import (
    DataText, OptionCards, RoundedEntry, SegmentedControl, SmoothScroller, SwitchRow,
    center_window, create_gradient_button, focus_window, set_window_icon, trace_exc,
)
# 日志/文案模板：trp 按位置填值（中文模式下与原 f-string 逐字一致）
from utils.i18n import trp, trf


class SettingsMixin:
    """设置窗口：构建与所有选项回调。"""

    def open_settings(self):
        """⚙ 设置：程序级偏好按用途分成几个标签页。

        标签页：外观与启动 / 迁移与分类 / 放大查看 / 界面按钮 / 后台与退出。
        以前全塞一页，条目一多就挤成一条长条，所以改成标签页（自己画的圆角药丸标签，
        见 ui/rounded_tabs.py：选中块滑动 + 页面滑入）。
        """
        win = getattr(self, "settings_win", None)
        if win is not None and win.winfo_exists():
            focus_window(win)
            return

        win = tk.Toplevel(self.root)
        self.settings_win = win
        win.withdraw()
        win.title("⚙ 设置")
        win.configure(bg=self.theme["bg"])
        win.resizable(False, False)
        win.transient(self.root)
        set_window_icon(win)

        # ---- 标签页容器（自己画的圆角药丸标签：ttk.Notebook 的标签是方的、也没法做动画）----
        from ui.rounded_tabs import RoundedTabs
        tabs = RoundedTabs(win, self.theme)
        tabs.pack(fill="both", expand=True, padx=12, pady=(8, 0))
        self.settings_tabs = tabs
        内容 = []

        def 滚动页(page):
            """把标签页做成"装不下就自己滚"，返回可以塞内容的那层容器。

            为什么改成滚：窗口原来是按**最高那页**撑开的（迁移那页 816 高），于是
            设置窗变成 700x926 的一条窄柱（用户：设置窗口做成正常尺寸）。窗口给正常
            大小、页内容高了就滚，比"按内容撑"更经得住折腾 —— 窗口被拉小也不会把选项裁掉。

            滚轮走 `SmoothScroller.for_canvas`：和列表/文本框同一套逐帧插值，
            所以 `yscrollincrement` 要设成 1（一步 1 像素才能停在半行上）。
            """
            画布 = tk.Canvas(page, bg=self.theme["bg"], highlightthickness=0, bd=0)
            画布.configure(yscrollincrement=1)           # 1 像素一步：平滑滚动的前提
            条 = ttk.Scrollbar(page, orient="vertical", command=画布.yview)
            inner = tk.Frame(画布, bg=self.theme["bg"])
            窗 = 画布.create_window(0, 0, window=inner, anchor="nw")

            def 同步滚动条(第一, 最后):
                # 装得下就把滚动条收起来：短页不该白拖一条灰杠
                if float(第一) <= 0.0 and float(最后) >= 1.0:
                    if 条.winfo_ismapped():
                        条.pack_forget()
                elif not 条.winfo_ismapped():
                    条.pack(side="right", fill="y")
                条.set(第一, 最后)

            画布.configure(yscrollcommand=同步滚动条)
            画布.pack(side="left", fill="both", expand=True)
            画布.bind("<Configure>", lambda e: 画布.itemconfigure(窗, width=e.width))
            inner.bind("<Configure>", lambda e: 画布.configure(scrollregion=画布.bbox("all")))
            page._滚动画布 = 画布                          # 滚轮处理器按页找它
            # 只绑在画布本身上：内容（子控件）上的滚轮由顶层那个处理器按"当前页"转发，
            # 落在画布空白处的才由它自己接 —— 见 滚轮()，两边不会各滚一格
            # ease 调小 = 每帧只走更小一步、同样一格滚轮摊更多帧 —— 设置页内容
            # 元素多、每帧重排较重，慢一点反而更顺（用户 m14065「不流畅」）
            page._滚动器 = SmoothScroller.for_canvas(画布, bind_widgets=[画布],
                                                   ease=0.22)
            return inner

        def tab(label):
            page = tabs.page(label)
            inner = 滚动页(page)
            内容.append(inner)                # 窗口宽度按内容算才准
            return inner

        page_look = tab("🎨 外观与启动")
        page_mig = tab("🚚 迁移与分类")
        page_view = tab("🗂 放大查看")
        page_btn = tab("🔘 界面按钮")
        page_close = tab("🚪 后台与退出")

        def section(key, parent):
            """带主色描边 + 图标的分区：返回可以往里塞内容的容器。"""
            title, accent, icon = _SECTION_STYLE[key]
            wrapper = tk.Frame(parent, bg=self.theme["bg"])
            wrapper.pack(fill="x", padx=4, pady=(10, 0))
            head = tk.Frame(wrapper, bg=self.theme["bg"])
            head.pack(fill="x")
            # 左边一个主色小色块当"图标底"，右边是主色标题
            tk.Label(head, text="  ", bg=accent, fg=accent,
                     font=("微软雅黑", 10, "bold")).pack(side="left", padx=(0, 6))
            tk.Label(head, text=f"{icon} {title}", bg=self.theme["bg"], fg=accent,
                     font=("微软雅黑", 10, "bold")).pack(side="left")
            body = tk.Frame(wrapper, bg=self.theme["bg"],
                            highlightbackground=accent, highlightthickness=1)
            body.pack(fill="x", pady=(4, 0))
            inner = tk.Frame(body, bg=self.theme["bg"])
            inner.pack(fill="x", padx=8, pady=6)
            return inner

        # ---------- 现代化选项控件（替掉 tk.Radiobutton / tk.Checkbutton）----------
        # 系统那套小圆点/小方块是原生渲染（灰底、老式字重），跟这里自绘的 UI 明显不搭。
        # 分工：
        #   · 短标签（2~9 个字的互斥项）→ SegmentedControl：一条药丸，选中段滑过去；
        #     文案里"（……）"那一截太长，塞进分段条会撑爆，所以拆出来放到下面说明行，
        #     跟着选中项变。
        #   · 整句话那么长的互斥项 → OptionCards：一行一张卡（后面 3 个锁屏模式、
        #     3 个关闭方式就是这种）。
        #   · 是/否 → SwitchRow(compact=True)，和设置里其它开关同一个样式。
        self._settings_segs = []
        self._settings_cards = []
        self._settings_sws = []
        self._settings_sliders = []
        # 名字 → 控件：同一个选项组（比如 _BIG_VIEW_BACKENDS 被两处复用）光按"值"找
        # 会找错，所以起个名，验证脚本和自己要回头取的时候都靠它。
        self._settings_seg_map = {}
        self._settings_card_map = {}
        self._settings_sw_map = {}
        self._settings_note_map = {}        # 分段组下面那行"选中项说明"

        def _拆名(文案):
            """'📋 表格视图（打开就是列表…）' → ('📋 表格视图', '打开就是列表…')"""
            文案 = str(文案)
            if "（" in 文案:
                短, _, 余 = 文案.partition("（")
                return 短.strip(), 余.rstrip("）").strip()
            return 文案, ""

        def 分段(parent, 变量, 选项, 命令, 说明_前缀="", 名=""):
            """短标签的互斥选项：分段选择 +（文案够长时）一行"选中项说明"。"""
            条 = [""]
            行 = tk.Frame(parent, bg=self.theme["bg"])
            行.pack(fill="x", pady=(4, 0))
            段 = []
            说明表 = {}
            for 项 in 选项:
                值, 文案 = 项[0], 项[1]
                短, 长 = _拆名(文案)
                # 第 3 项是图标种类（"cn"/"us"…），原样透传给分段控件
                if len(项) > 2 and 项[2]:
                    段.append((值, 短, 项[2]))
                else:
                    段.append((值, 短))
                说明表[值] = 长
            有说明 = any(v for v in 说明表.values())
            说明标签 = None
            if 有说明:
                说明标签 = tk.Label(parent, text="", bg=self.theme["bg"],
                                    fg=self.theme.get("muted_fg", self.theme["fg"]),
                                    font=("微软雅黑", 8), justify="left", wraplength=580)
                说明标签.pack(anchor="w", pady=(3, 0))

            def 刷新说明(值=None):
                if 说明标签 is None:
                    return
                说明标签.configure(text=(说明_前缀 + 说明表.get(值 if 值 is not None
                                                          else 变量.get(), "")))

            def 选了(值):
                变量.set(值)
                刷新说明(值)
                命令(值)

            控件 = SegmentedControl(行, self.theme, 段, value=变量.get(), command=选了)
            控件.pack(side="left")
            self._settings_segs.append(控件)
            if 名:
                self._settings_seg_map[名] = 控件
                if 说明标签 is not None:
                    self._settings_note_map[名] = 说明标签
            刷新说明(变量.get())
            条[0] = 控件
            return 控件

        def 卡片(parent, 变量, 选项, 命令, 名=""):
            """一列选择卡片。

            选项两种形状都收：
              · `(值, "标题：说明")` —— 老写法，标题取"："前那截；
              · `(值, "标题", "说明")` —— 推荐写法：标题和说明分开，**各成一整条**，
                语言层能分别翻（合成一整句的话自绘卡片劈不开，英文里还得留全角冒号）。
            """
            三列 = []
            for 项 in 选项:
                if len(项) >= 3:
                    三列.append((项[0], str(项[1]), str(项[2] or "")))
                    continue
                值, 文案 = 项[0], str(项[1])
                if "：" in 文案:
                    标题, _, 说明 = 文案.partition("：")
                else:
                    标题, 说明 = 文案, ""
                三列.append((值, 标题.strip(), 说明.strip()))

            def 选了(值):
                变量.set(值)
                命令(值)

            控件 = OptionCards(parent, self.theme, 三列, value=变量.get(), command=选了)
            控件.pack(fill="x", pady=(4, 0))
            self._settings_cards.append(控件)
            if 名:
                self._settings_card_map[名] = 控件
            return 控件

        def 开关(parent, 文字, 变量, 命令, desc="", 名=""):
            """紧凑开关，替原来的 tk.Checkbutton。"""
            壳 = {}

            def 切了():
                变量.set(壳["sw"].get())
                命令()

            控件 = SwitchRow(parent, self.theme, 文字, desc=desc, command=切了,
                             compact=True, accent="switch_on")
            壳["sw"] = 控件
            控件.set(bool(变量.get()))
            self._settings_sws.append(控件)
            if 名:
                self._settings_sw_map[名] = 控件
            return 控件

        # ---------- 外观与启动 ----------
        box1 = section("look", page_look)
        self.settings_theme_var = tk.StringVar(value=self.current_theme)
        row_theme = tk.Frame(box1, bg=self.theme["bg"])
        row_theme.pack(fill="x")
        tk.Label(row_theme, text="主题：", bg=self.theme["bg"],
                 fg=self.theme["fg"], font=("微软雅黑", 9)).pack(side="left")
        分段(row_theme, self.settings_theme_var,
             (("light", "浅色"), ("dark", "深色")),
             lambda v: self.choose_theme(v), 名="theme")

        # 「开始迁移」按钮的翻转手感。
        row_feel = tk.Frame(box1, bg=self.theme["bg"])
        row_feel.pack(fill="x", pady=(10, 0))
        tk.Label(row_feel, text=trp("开始迁移按钮手感："), bg=self.theme["bg"],
                 fg=self.theme["fg"], font=("微软雅黑", 9)).pack(side="left")
        分段(row_feel, self.start_btn_feel,
             (("crisp", "干脆"), ("standard", "标准"), ("heavy", "沉")),
             lambda v: self._set_start_btn_feel(v), 名="btnfeel")

        # 点「开始迁移」后的倒计时秒数（1~10）。用滑杆：1~10 只有十档，拖到哪就是哪，
        # 比「＋/－」少点很多下；倒计时期间再点一下按钮就是取消（见 mw_migration）。
        row_count = tk.Frame(box1, bg=self.theme["bg"])
        row_count.pack(fill="x", pady=(10, 0))
        tk.Label(row_count, text=trp("开始前倒计时"), bg=self.theme["bg"],
                 fg=self.theme["fg"], font=("微软雅黑", 9)).pack(side="left")
        tk.Label(row_count, text=trp("秒（1–10，点开始后再点一下可取消）"),
                 bg=self.theme["bg"],
                 fg=self.theme.get("muted_fg", "#888888"),
                 font=("微软雅黑", 8)).pack(side="left", padx=(px(8), 0))
        self.countdown_slider = SliderRow(
            box1, self.theme, 1, 10, value=getattr(self, "start_countdown", 5),
            release=self._set_start_countdown, height=px(34))
        self.countdown_slider.pack(fill="x", pady=(px(4), 0))
        self._settings_sliders.append(self.countdown_slider)

        # 界面语言（中文 / English）。切了**当场生效**：i18n 会按新语言把整棵界面树
        # 重刷一遍（见 utils/i18n.py 的 翻树 / 翻自绘），设置窗自己也重建一次。
        self.settings_lang_var = tk.StringVar(value=i18n.language())
        row_lang = tk.Frame(box1, bg=self.theme["bg"])
        row_lang.pack(fill="x", pady=(10, 0))
        tk.Label(row_lang, text="界面语言：", bg=self.theme["bg"],
                 fg=self.theme["fg"], font=("微软雅黑", 9)).pack(side="left")
        分段(row_lang, self.settings_lang_var,
             (("zh", "中文", "cn"), ("en", "English", "us")),
             lambda v: self._set_language(v), 名="lang")

        # 按钮音效：默认关。音源是用户本机的文件（CS2 那套），不随包发布。
        # 用和其它行一样的自绘开关，别混一个系统 Checkbutton 进来（观感会断层）
        self.settings_sfx_var = tk.BooleanVar(
            value=bool(getattr(self, "sfx_enabled", False)))
        _音效行 = tk.Frame(box1, bg=self.theme["bg"])
        _音效行.pack(fill="x", pady=(6, 0))
        开关(_音效行, trp("🔊 按钮音效（悬停 / 按下）"), self.settings_sfx_var,
             self._toggle_sfx, 名="sfx").pack(side="left")
        create_gradient_button(_音效行, trp("▶ 试听"), self._试听音效,
                               colors=("#7e57c2", "#5e35b1"), height=26,
                               font=("微软雅黑", 9, "bold"),
                               sfx=False, sfx_hover=False).pack(side="left", padx=(12, 0))

        # 桌面浮标的大小：只给三档。太小数字放不下，太大挡住桌面；
        # 40~96 px 的硬限制在 _set_float_size 里还会再夹一次（防手改配置）。
        self.settings_float_size_var = tk.StringVar(
            value=str(int(getattr(self, "net_float_size", 56))))
        row_float = tk.Frame(box1, bg=self.theme["bg"])
        row_float.pack(fill="x", pady=(10, 0))
        tk.Label(row_float, text="延迟浮标大小：", bg=self.theme["bg"],
                 fg=self.theme["fg"], font=("微软雅黑", 9)).pack(side="left")
        分段(row_float, self.settings_float_size_var,
             (("44", "小"), ("56", "中"), ("72", "大")),
             lambda v: self._set_float_size(v), 名="floatsize")

        self.settings_float_shadow_var = tk.BooleanVar(
            value=bool(getattr(self, "net_float_shadow", True)))
        开关(box1, "浮标带阴影", self.settings_float_shadow_var,
             self._toggle_float_shadow, 名="floatshadow").pack(fill="x", pady=(6, 0))

        self.settings_float_dock_var = tk.BooleanVar(
            value=bool(getattr(self, "net_float_dock", True)))
        开关(box1, "贴边时收纳浮标（只露一条边，鼠标移上去展开）",
             self.settings_float_dock_var, self._toggle_float_dock,
             名="floatdock").pack(fill="x", pady=(6, 0))

        # 配置文件是这个程序唯一的"数据文件"（语言 / 主题 / 各种偏好都在里面），
        # 给个一键用系统默认程序打开；改完要重启才生效，所以顺手写在旁边。
        row_cfg = tk.Frame(box1, bg=self.theme["bg"])
        row_cfg.pack(fill="x", pady=(10, 0))
        打开配置 = create_gradient_button(
            row_cfg, "📝 打开配置文件", self.open_config_file,
            colors=("#607d8b", "#90a4ae"),
            height=30, font=("微软雅黑", 9, "bold"))
        打开配置.pack(side="left")
        tk.Label(row_cfg, text="改完要重启程序才生效", bg=self.theme["bg"],
                 fg=self.theme.get("muted_fg", self.theme["fg"]),
                 font=("微软雅黑", 8)).pack(side="left", padx=(10, 0))

        # 点窗口空白处要不要顺手退出「主界面编辑」（默认开）。
        # 开着：编辑时随手点一下背景就回只读；关掉：只能用编辑开关自己关，
        # 免得手滑点到背景就把编辑状态丢了。
        self.settings_blank_exit_sw = SwitchRow(
            box1, self.theme, trp("点空白处取消清单文本框焦点"),
            desc="关闭后只能用编辑开关自己关",
            command=self._toggle_blank_exit_edit, compact=True,
            accent="switch_on")
        self.settings_blank_exit_sw.pack(fill="x", pady=(10, 0))
        self.settings_blank_exit_sw.set(self.blank_exit_edit.get())

        # 消息中心抽屉：点主界面别处要不要顺手收回（默认关，开了一眼就想收的人才开）。
        self.settings_msg_outside_sw = SwitchRow(
            box1, self.theme, trp("点消息中心以外就收回"),
            desc=trp("关闭后只有 ✕ / Esc / 再点铃铛能收"),
            command=self._toggle_msg_outside, compact=True,
            accent="switch_on")
        self.settings_msg_outside_sw.pack(fill="x", pady=(10, 0))
        self.settings_msg_outside_sw.set(self.msg_click_outside_close.get())

        # 右下角消息提示（吐司）总开关。关掉后 self.toast() 一个字都不弹，
        # 日志照旧 —— 想安静的用户只会失去这个补充通道。
        self.settings_toast_var = tk.BooleanVar(
            value=bool(getattr(self, "toast_on", True)))
        开关(box1, "显示消息提示（右下角弹出的小卡片）",
             self.settings_toast_var, self._toggle_toast, 名="toast").pack(
            fill="x", pady=(6, 0))

        # ---------- 迁移行为 ----------
        box_m = section("migrate", page_mig)
        self.settings_rename_var = tk.BooleanVar(value=self.rename_migrated_mods)
        开关(box_m, "复制过去的模组加标记前缀（方便在目标 mods 里一眼认出）",
             self.settings_rename_var, self._toggle_rename_marker, 名="rename").pack(fill="x")
        row_mark = tk.Frame(box_m, bg=self.theme["bg"])
        row_mark.pack(fill="x", pady=(4, 0))
        tk.Label(row_mark, text="标记：", bg=self.theme["bg"], fg=self.theme["fg"],
                 font=("微软雅黑", 9)).pack(side="left")
        self.settings_marker_var = tk.StringVar(value=self.rename_marker)
        分段(row_mark, self.settings_marker_var,
             tuple((mark, mark) for mark in _RENAME_MARKERS),
             self._set_rename_marker, 名="marker")
        self.settings_marker_preview = tk.Label(
            box_m, text="", bg=self.theme["bg"],
            fg=self.theme.get("muted_fg", self.theme["fg"]), font=("微软雅黑", 8))
        self.settings_marker_preview.pack(anchor="w", pady=(4, 0))
        self._update_marker_preview()

        # ---------- 回滚默认还原哪些 ----------
        # 回滚可以只还原一部分（比如只把 mods 退回去、config 保留现状）。
        # 这里设"默认勾哪些"；回滚对话框里还有「记住我的选择」可以就地改。
        self.settings_rollback_vars = {}
        tk.Label(box_m, text="回滚时默认还原：", bg=self.theme["bg"],
                 fg=self.theme["fg"], font=("微软雅黑", 9)).pack(anchor="w", pady=(10, 0))
        _回滚项 = (("mods", "模组（mods/）"),
                   ("config", "配置（config/）"),
                   ("saves", "存档（saves/）"),
                   ("files", "根目录文件（options.txt 等）"),
                   ("extras", "「其它文件」清单里的条目"))
        当前回滚 = set(getattr(self, "rollback_parts", None) or [k for k, _ in _回滚项])
        for _键, _文字 in _回滚项:
            _v = tk.BooleanVar(value=(_键 in 当前回滚))
            self.settings_rollback_vars[_键] = _v
            开关(box_m, _文字, _v, lambda k=_键: self._toggle_rollback_part(k),
                 名="rollback_" + _键).pack(fill="x")
        tk.Label(box_m, text="注：回滚对话框里勾「记住我的选择」会用那一次的选择覆盖这里。",
                 bg=self.theme["bg"], fg=self.theme.get("muted_fg", self.theme["fg"]),
                 font=("微软雅黑", 8), justify="left").pack(anchor="w", pady=(4, 0))

        # 正式迁移前的二次确认（默认开；关掉就点了按钮直接开跑）
        self.settings_confirm_sw = SwitchRow(
            box_m, self.theme, "正式迁移前再确认一次",
            command=self._toggle_confirm_migrate, compact=True, accent="switch_on")
        self.settings_confirm_sw.pack(fill="x", pady=(10, 0))
        self.settings_confirm_sw.set(self.confirm_migrate.get())

        # ---------- 迁移历史保存上限（滑杆） ----------
        # 原来是「－ 数字 ＋」三个控件：1~15 要点十几次才到顶，还得先数清点了几下。
        # 换成一条滑杆：点轨道任意位置直接跳，拖动、滚轮、左右方向键都能改。
        row_hist = tk.Frame(box_m, bg=self.theme["bg"])
        row_hist.pack(fill="x", pady=(10, 0))
        tk.Label(row_hist, text=trp("迁移历史最多保存"), bg=self.theme["bg"],
                 fg=self.theme["fg"], font=("微软雅黑", 9)).pack(side="left")
        tk.Label(row_hist, text=trp("份（1–15，超出的删最旧）"), bg=self.theme["bg"],
                 fg=self.theme.get("muted_fg", "#888888"),
                 font=("微软雅黑", 8)).pack(side="left", padx=(px(8), 0))
        self.history_slider = SliderRow(
            box_m, self.theme, 1, 15, value=getattr(self, "history_limit", 10),
            release=self._set_history_limit, height=px(34))
        self.history_slider.pack(fill="x", pady=(px(4), 0))
        self._settings_sliders.append(self.history_slider)

        # ---------- 平滑滚动速度 ----------
        # 速度不该由帧率隐式决定（帧率提到 229 后同样一格滚轮快过 28%，实测），
        # 所以把它显式标定并交给用户。1 最慢、5 最快，3 = 原版速度。
        row_scroll = tk.Frame(box_m, bg=self.theme["bg"])
        row_scroll.pack(fill="x", pady=(10, 0))
        tk.Label(row_scroll, text="平滑滚动速度", bg=self.theme["bg"],
                 fg=self.theme["fg"], font=("微软雅黑", 9)).pack(side="left")
        self.scroll_speed_lbl = tk.Label(
            row_scroll, text=str(getattr(self, "scroll_speed", 3)),
            bg=self.theme["bg"], fg=self.theme.get("data_num_fg", "#1565c0"),
            font=("微软雅黑", 11, "bold"), width=3)
        self.scroll_speed_lbl.pack(side="left", padx=(px(8), px(2)))
        tk.Label(row_scroll, text="档（1 最慢 – 5 最快，3 = 原速）", bg=self.theme["bg"],
                 fg=self.theme.get("muted_fg", "#888888"),
                 font=("微软雅黑", 8)).pack(side="left")
        create_gradient_button(row_scroll, "＋", lambda: self._bump_scroll_speed(1),
                               width=px(46), height=px(26)).pack(side="right")
        create_gradient_button(row_scroll, "－", lambda: self._bump_scroll_speed(-1),
                               width=px(46), height=px(26)).pack(side="right", padx=(0, px(6)))

        # ---------- 模组分类标签 ----------
        box_t = section("tags", page_mig)
        self.settings_tags_var = tk.BooleanVar(value=getattr(self, "online_tags", False))
        开关(box_t, "联网获取真实分类（Modrinth；默认关闭）",
             self.settings_tags_var, self._toggle_online_tags, 名="tags").pack(fill="x")
        tk.Label(box_t,
                 text="关闭时按关键词推测（标注“推测”的就是它）。开启后扫描会在后台联网查询，"
                      "结果缓存到本地；断网或匹配不到时自动沿用推测结果。",
                 bg=self.theme["bg"], fg=self.theme.get("muted_fg", self.theme["fg"]),
                 font=("微软雅黑", 8), justify="left", wraplength=580).pack(anchor="w", pady=(4, 0))
        self.settings_tag_cache_lbl = DataText(
            box_t, self.theme, [("本地分类缓存：", "muted_fg"),
                                ("0", "data_num_fg"),
                                (" 条", "muted_fg")],
            font=("微软雅黑", 8))
        self.settings_tag_cache_lbl.pack(anchor="w", pady=(2, 0))
        self._update_tag_cache_label()

        # ---------- CurseForge 个人 Key 和自定义中转 ----------
        # 说明写这么多是有意的：用户得知道 ① 不填也能用 ② key 存在哪儿
        # ③ 程序不会把它写进日志 / 报错 / 配置文件 —— 这三点决定了他敢不敢填。
        tk.Label(box_t, text="CurseForge API Key（可选）",
                 bg=self.theme["bg"], fg=self.theme.get("accent", self.theme["fg"]),
                 font=("微软雅黑", 9, "bold")).pack(anchor="w", pady=(14, 0))
        cf_row = tk.Frame(box_t, bg=self.theme["bg"])
        cf_row.pack(fill="x", pady=(4, 0))
        self.settings_cf_key_var = tk.StringVar(value="")
        # 留个引用：验证脚本要确认它是 `show="•"`（截屏时也只会看到点，看不到 key）
        self.settings_cf_entry = RoundedEntry(cf_row, self.theme, chars=34, height=30,
                                              textvariable=self.settings_cf_key_var,
                                              show="•")
        self.settings_cf_entry.pack(side="left")
        create_gradient_button(cf_row, "保存", self._save_cf_key,
                               colors=("#00897b", "#26a69a"), width=64, height=28,
                               font=("微软雅黑", 9, "bold")).pack(side="left", padx=(8, 0))
        create_gradient_button(cf_row, "测试", self._test_cf_key,
                               colors=("#42a5f5", "#64b5f6"), width=64, height=28,
                               font=("微软雅黑", 9, "bold")).pack(side="left", padx=6)
        create_gradient_button(cf_row, "清除", self._clear_cf_key,
                               colors=("#e53935", "#c62828"), width=64, height=28,
                               font=("微软雅黑", 9, "bold")).pack(side="left", padx=6)
        self.settings_cf_lbl = DataText(box_t, self.theme, [("", "muted_fg")],
                                        font=("微软雅黑", 8))
        self.settings_cf_lbl.pack(anchor="w", pady=(4, 0))
        tk.Label(box_t,
                 text=trp("个人 Key 优先于内置中转。自定义中转优先于个人 Key。密钥和中转配置单独保存在 {0}。", secrets.where_text()),
                 bg=self.theme["bg"], fg=self.theme.get("muted_fg", self.theme["fg"]),
                 font=("微软雅黑", 8), justify="left", wraplength=580).pack(anchor="w",
                                                                          pady=(2, 0))
        self._add_cf_proxy_editor(box_t)
        self._update_cf_key_label()

        # ---------- 携带什么，全在「其它文件」清单里说了算 ----------
        # 以前这里有一组「默认携带的目录」勾选框：勾上的目录在迁移那一刻被**自动**
        # 并进临时清单。用户要求"一切都要自己选"，所以那套删了 —— 现在清单是唯一依据，
        # 常带的目录去「其它文件」页用「＋ 常用目录」加进去（看得见、删得掉、带备份策略）。
        box_extra = section("extras", page_mig)
        tk.Label(box_extra,
                 text="迁移只带「其它文件」清单里列出的东西（还有模组 / config / 存档这三个清单）。\n"
                      "清单是唯一依据：不在这里的一律不动。常用目录在「其它文件」页用"
                      "「＋ 常用目录」加，加完能看见、能改、能删。",
                 bg=self.theme["bg"], fg=self.theme.get("muted_fg", self.theme["fg"]),
                 font=("微软雅黑", 8), justify="left", wraplength=580).pack(anchor="w")
        self.settings_extra_lbl = tk.Label(
            box_extra, text="", bg=self.theme["bg"],
            fg=self.theme.get("muted_fg", self.theme["fg"]),
            font=("微软雅黑", 8), justify="left", wraplength=580)
        self.settings_extra_lbl.pack(anchor="w", pady=(6, 0))
        self._update_extra_defaults_label()

        # ---------- 放大查看窗口用什么实现 ----------
        box_view = section("view", page_view)
        # 总开关：关掉之后主进程完全不加载 Qt（出问题时先把这条打开来定位）
        self.settings_qt_sw = SwitchRow(
            box_view, self.theme, "启用 PySide6 窗口",
            desc="关掉 = 纯 Tk 模式：主进程不再加载 Qt（重启后生效）",
            command=self._on_qt_switch, accent="switch_on")
        self.settings_qt_sw.pack(fill="x", pady=(0, 8))
        self.settings_qt_sw.set(getattr(self, "qt_enabled", True))
        _qt_ok, _qt_why = self._qt_available()
        tk.Label(box_view,
                 text=i18n.trf("PySide6 当前{state}。{why}",
                               state=i18n.tr("可用" if _qt_ok else "不可用"),
                               why=_qt_why),
                 bg=self.theme["bg"], fg=self.theme.get("muted_fg", self.theme["fg"]),
                 font=("微软雅黑", 8), justify="left", wraplength=580).pack(anchor="w",
                                                                          pady=(4, 0))
        tk.Label(box_view, text="放大查看：固定使用 Qt 卡片视图", bg=self.theme["bg"],
                 fg=self.theme["fg"], font=("微软雅黑", 9)).pack(anchor="w", pady=(10, 2))

        # ---------- 主界面用哪个实现（重启后生效） ----------
        tk.Label(box_view, text="主界面用哪个实现（重启后生效）：", bg=self.theme["bg"],
                 fg=self.theme["fg"], font=("微软雅黑", 9)).pack(anchor="w", pady=(10, 2))
        self.settings_main_backend_var = tk.StringVar(
            value=getattr(self, "main_window_backend", "tk"))
        分段(box_view, self.settings_main_backend_var, _MAIN_BACKENDS,
             self._set_main_backend, 名="main_backend")

        tk.Label(box_view, text="差异扫描：固定使用 Qt 卡片视图", bg=self.theme["bg"],
                 fg=self.theme["fg"], font=("微软雅黑", 9)).pack(anchor="w", pady=(10, 2))
        tk.Label(box_view,
                 text="两个列表窗口优先使用 Qt 卡片视图，不提供表格 / 卡片切换；PySide6 不可用时才退回经典窗口。",
                 bg=self.theme["bg"], fg=self.theme.get("muted_fg", self.theme["fg"]),
                 font=("微软雅黑", 8), justify="left", wraplength=580).pack(anchor="w",
                                                                          pady=(2, 0))

        # ---------- 界面按钮 ----------
        box2 = section("buttons", page_btn)
        tree_wrap = tk.Frame(box2, bg=self.theme["bg"])
        tree_wrap.pack(fill="both", expand=True)
        self.settings_btn_tree = ttk.Treeview(
            tree_wrap, columns=("状态",), show="tree headings", height=8,
            selectmode="browse")
        self.settings_btn_tree.heading("#0", text="按钮")
        self.settings_btn_tree.heading("状态", text="状态")
        self.settings_btn_tree.column("#0", width=380, anchor="w")
        self.settings_btn_tree.column("状态", width=90, anchor="center")
        sb = ttk.Scrollbar(tree_wrap, orient="vertical",
                           command=self.settings_btn_tree.yview)
        self.settings_btn_tree.configure(yscrollcommand=sb.set)
        self.settings_btn_tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.settings_btn_tree.bind("<Double-1>", self._on_button_tree_double_click)
        self.settings_btn_tree.bind("<<TreeviewSelect>>",
                                    lambda _e: self._sync_btn_ops())
        self._smooth(self.settings_btn_tree, rows=True)

        row_btn = tk.Frame(box2, bg=self.theme["bg"])
        row_btn.pack(fill="x", pady=(6, 0))
        self._btn_op_hide = create_gradient_button(
            row_btn, "显示 / 隐藏", self._toggle_selected_button,
            colors=("#00acc1", "#26c6da"), width=110, height=28,
            font=("微软雅黑", 9, "bold"))
        self._btn_op_hide.pack(side="left", padx=(0, 6))
        self._btn_op_up = create_gradient_button(
            row_btn, "↑ 上移", lambda: self._move_selected_button(-1),
            colors=("#42a5f5", "#64b5f6"), width=80, height=28,
            font=("微软雅黑", 9, "bold"))
        self._btn_op_up.pack(side="left", padx=6)
        self._btn_op_down = create_gradient_button(
            row_btn, "↓ 下移", lambda: self._move_selected_button(1),
            colors=("#42a5f5", "#64b5f6"), width=80, height=28,
            font=("微软雅黑", 9, "bold"))
        self._btn_op_down.pack(side="left", padx=6)
        create_gradient_button(row_btn, "恢复默认", self.reset_button_layout,
                               colors=("#757575", "#9e9e9e"), width=100, height=28,
                               font=("微软雅黑", 9, "bold")).pack(side="left", padx=6)
        tk.Label(box2, text="双击一行也能切换显示/隐藏；顺序只在同一排内调整。",
                 bg=self.theme["bg"], fg=self.theme.get("muted_fg", self.theme["fg"]),
                 font=("微软雅黑", 8)).pack(anchor="w", pady=(4, 0))
        tk.Label(box2, text="主界面的按钮改完立刻生效；放大查看 / 日志放大查看这些窗口里的"
                            "按钮，是下次打开那个窗口时生效。",
                 bg=self.theme["bg"], fg=self.theme.get("muted_fg", self.theme["fg"]),
                 font=("微软雅黑", 8), justify="left", wraplength=520).pack(anchor="w",
                                                                           pady=(2, 0))

        # ---------- 关闭与后台 ----------
        box3 = section("close", page_close)
        self.settings_close_var = tk.StringVar(
            value=getattr(self, "close_action", "ask"))
        卡片(box3, self.settings_close_var,
             # 同上：三元组，标题/说明分开，免得自绘卡片劈不开或英文里留全角冒号
             (("tray", "收进系统托盘", "程序继续在后台跑"),
              ("exit", "直接退出程序", ""), ("ask", "每次问我", "")),
             self.set_close_action, 名="close")
        self.settings_silent_var = tk.BooleanVar(value=self.silent_background)
        开关(box3, "静默执行任务（隐藏进度和结果窗口，前台也发系统通知）",
             self.settings_silent_var, self._toggle_silent, 名="silent").pack(fill="x", pady=(6, 0))

        # ---------- 快捷链接（放"外观与启动"页最下面）----------
        box4 = section("links", page_look)
        row_link = tk.Frame(box4, bg=self.theme["bg"])
        row_link.pack(fill="x")
        create_gradient_button(row_link, "🌐 Minecraft 官网",
                               lambda: self.open_link(LINK_MINECRAFT),
                               colors=("#43a047", "#66bb6a"), width=150, height=28,
                               font=("微软雅黑", 9, "bold")).pack(side="left", padx=(0, 8))
        create_gradient_button(row_link, "📚 MC百科",
                               lambda: self.open_link(LINK_MCMOD),
                               colors=("#2e7d32", "#43a047"), width=150, height=28,
                               font=("微软雅黑", 9, "bold")).pack(side="left", padx=(0, 8))
        create_gradient_button(row_link, "🚀 PCL 启动器",
                               lambda: self.open_link(LINK_PCL),
                               colors=("#1565c0", "#42a5f5"), width=150, height=28,
                               font=("微软雅黑", 9, "bold")).pack(side="left", padx=(0, 8))
        create_gradient_button(row_link, "🐙 GitHub 仓库",
                               lambda: self.open_link(LINK_GITHUB),
                               colors=("#455a64", "#78909c"), width=150, height=28,
                               font=("微软雅黑", 9, "bold")).pack(side="left")
        tk.Label(box4, text=LINK_GITHUB + i18n.tr(
                     "\nMC百科：中文模组资料库　·　PCL：整合包启动器　·　欢迎反馈问题或提交建议。"),
                 bg=self.theme["bg"], fg=self.theme.get("muted_fg", self.theme["fg"]),
                 font=("微软雅黑", 8), justify="left").pack(anchor="w", pady=(4, 0))

        row = tk.Frame(win, bg=self.theme["bg"])
        row.pack(fill="x", padx=14, pady=14)
        create_gradient_button(row, "✕ 关闭", win.destroy,
                               colors=("#e53935", "#c62828"),
                               width=90, height=30,
                               font=("微软雅黑", 9, "bold")).pack(side="right")
        pack_scene(row, "workshop", px(44))

        self._refresh_button_tree()
        self._theme_settings_tree()

        win.protocol("WM_DELETE_WINDOW", win.destroy)
        win.update_idletasks()

        # 滚轮：滚当前页的内容（走 SmoothScroller 逐帧插值，和列表一个手感）。
        # 列表/文本框自己有滚动的，让给它们；落在画布空白处的由画布自己的滚动器接，
        # 这里就不要再喂一次（否则一格滚两格）。
        def 滚轮(ev):
            try:
                if ev.widget.winfo_class() in ("Treeview", "Text", "Listbox"):
                    return
            except Exception:
                pass
            page = tabs.current_page()
            if page is None:
                return
            画布 = getattr(page, "_滚动画布", None)
            if 画布 is not None and ev.widget is 画布:
                return
            滚动器 = getattr(page, "_滚动器", None)
            if 滚动器 is None:
                return
            # 内容装得下就别滚：以前是"滚一像素再被拉回顶部"，看着像抽搐。
            # 直接不接这个事件最干净（用户 m14137）。
            try:
                if 画布 is not None:
                    框 = 画布.bbox("all")
                    if 框 and 框[3] - 框[1] <= 画布.winfo_height() + 1:
                        画布.yview_moveto(0.0)      # 只在这里对齐一次
                        return
            except Exception:
                pass
            滚动器.wheel(ev)

        win.bind("<MouseWheel>", 滚轮)

        # 正常尺寸：宽度按最宽的那页内容给，高度给一个正常值（原来按"最高那页"撑成
        # 700x926 的窄柱 —— 迁移那页 816 高，比别的窗口都高）；装不下的页自己滚。
        # 同时钳到屏幕内：center_window 只居中不裁剪，太高就会顶出屏幕下沿。
        try:
            pw = max(w.winfo_reqwidth() for w in 内容) + 100       # 内容 + 边距 + 滚动条
        except Exception:
            pw = 0
        # ⚠ 页签那排是**自绘**的（画布药丸），宽度只按标签文字算 —— 英文标签更长，
        # 不算进来的话窗口会按内容定宽、把页签裁掉（用户报过"设置界面标签溢出"）
        try:
            win.update_idletasks()
            条宽 = tabs.bar.winfo_reqwidth() + 24 + 28        # 左右 padx + 余量
            pw = max(pw, 条宽)
        except Exception:
            pass
        屏宽, 屏高 = win.winfo_screenwidth(), win.winfo_screenheight()
        窗宽 = max(660, min(max(pw, 700), 屏宽 - 120))
        窗高 = max(480, min(640, 屏高 - 140))
        win.resizable(True, True)
        win.minsize(min(660, 窗宽), 460)
        center_window(win, 窗宽, 窗高)
        win.deiconify()
        focus_window(win)
        return win                                  # 调用方/测试要拿它

    # ---------- 配置文件 ----------
    def open_config_file(self):
        """用系统默认程序打开配置文件（没有就先存一份，别点了没反应）。

        和「打开日志文件夹」同一套做法；Windows 上顺带在资源管理器里**选中**它，
        因为 .json 不一定有关联程序，至少能让用户看到文件在哪。
        """
        from utils.config import CONFIG_FILE
        路径 = Path(CONFIG_FILE)
        try:
            if not 路径.exists():
                try:
                    self.save_config()          # 顺手落盘一份当前配置
                except Exception:
                    pass
            if sys.platform == "win32":
                if 路径.exists():
                    subprocess.Popen(["explorer", "/select,", str(路径)])
                else:
                    os.startfile(str(路径.parent))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(路径)])
            else:
                subprocess.Popen(["xdg-open", str(路径)])
            self.toast(trp("📝 已打开配置文件：{0}", 路径), level="ok")
        except Exception as e:
            self.log(trp("❌ 打开配置文件失败：{0}", e), level="ERROR")
            self.toast(trp("❌ 打开配置文件失败，详见日志"), level="warn")

    # ---------- 设置窗口里的按钮列表 ----------
    def _refresh_button_tree(self):
        """重建按钮列表：分组行 + 每个按钮一行（含显示状态）。"""
        tree = getattr(self, "settings_btn_tree", None)
        if tree is None:
            return
        try:
            if not tree.winfo_exists():
                return
        except Exception:
            return
        hidden = set(self.hidden_buttons or ())
        selected = None
        try:
            sel = tree.selection()
            if sel:
                selected = sel[0]
        except Exception:
            pass
        tree.delete(*tree.get_children())
        for gkey, glabel, _side in _BUTTON_GROUPS:
            # ⚠ 树行文字是**拼出来的**（缩进 + 标签 / 图标 + 组名），语言层按整串查表
            # 对不上 —— 得在拼之前把"部件"过一遍 tr（用户报过这页整棵没翻）
            # Treeview 画不了彩色 emoji（会变成小方块/豆腐块），这里只留纯文字；
            # 分组靠整行底色区分，按钮名字本身已经够清楚。
            parent = tree.insert("", "end", iid=f"grp:{gkey}",
                                 text=" " + i18n.tr(glabel),
                                 values=("",), open=True, tags=(f"grp_{gkey}",))
            for key in self._resolved_order(gkey):
                # 主界面那几排看控件登记表；窗口工具栏的按钮（放大查看/日志放大查看）
                # 不在登记表里 —— 它们是那个窗口打开时现建的，按分组认就行
                if key not in self._btn_widgets and button_prefs.group_of(key) != gkey:
                    continue
                is_hidden = key in hidden
                tree.insert(parent, "end", iid=f"btn:{key}",
                            text="   " + _去图标(i18n.tr(_BUTTON_LABELS.get(key, key))),
                            values=(i18n.tr("☐ 隐藏") if is_hidden else i18n.tr("☑ 显示"),),
                            tags=("hidden",) if is_hidden else ())
        if selected:
            try:
                tree.selection_set(selected)
                tree.see(selected)
            except Exception:
                pass
        self._sync_btn_ops()

    def _sync_btn_ops(self):
        """没选中按钮行时，上移/下移/显示隐藏 应该是灰的（点不动也不弹框）。"""
        有 = self._selected_button_key() is not None
        态 = "normal" if 有 else "disabled"
        for 名 in ("_btn_op_hide", "_btn_op_up", "_btn_op_down"):
            钮 = getattr(self, 名, None)
            try:
                # create_gradient_button 把 tk.Button 那个接口挂成 `.state(new_state)`
                钮.state(态)
            except Exception as e:
                trace_exc("settings/同步按钮可用状态", e)

    def _theme_settings_tree(self):
        """列表配色：每一排分组自己的主色，隐藏行标红。

        Treeview 的 tag 颜色不跟着主题走，所以换主题时要重算一遍。
        浅色主题往主题底色上混出淡彩，深色主题混出暗彩，同一套规则。
        """
        tree = getattr(self, "settings_btn_tree", None)
        if tree is None:
            return
        try:
            if not tree.winfo_exists():
                return
            base = self.theme.get("ttk_bg", self.theme["bg"])
            dark = (self.current_theme == "dark")
            for gkey, _glabel, _side in _BUTTON_GROUPS:
                color = _GROUP_COLORS.get(gkey, "#78909c")
                # 深色主题往后混出暗彩、前景调亮；浅色主题混出淡彩、前景压暗
                bg = _mix(color, base, 0.78 if dark else 0.80)
                fg = _mix(color, "#ffffff" if dark else "#000000",
                          0.35 if dark else 0.30)
                tree.tag_configure(f"grp_{gkey}", background=bg, foreground=fg,
                                   font=("微软雅黑", 9, "bold"))
            tree.tag_configure("hidden", foreground=self.theme["fail_fg"])
        except Exception:
            pass

    def _selected_button_key(self):
        tree = getattr(self, "settings_btn_tree", None)
        if tree is None:
            return None
        try:
            sel = tree.selection()
        except Exception:
            return None
        if not sel:
            return None
        iid = sel[0]
        if not iid.startswith("btn:"):
            return None
        return iid[4:]

    def _toggle_selected_button(self):
        key = self._selected_button_key()
        if key is None:
            return                      # 按钮本来就是灰的，点不到
        self.set_button_hidden(key, key not in set(self.hidden_buttons or ()))

    def _move_selected_button(self, delta):
        key = self._selected_button_key()
        if key is None:
            return                      # 按钮本来就是灰的，点不到
        if not self.move_button(key, delta):
            self.toast("ℹ️ 已经在所在那一排的边界了，无法继续移动", level="warn")

    def _on_button_tree_double_click(self, event):
        key = self._selected_button_key()
        if key is not None:
            self.set_button_hidden(key, key not in set(self.hidden_buttons or ()))

    def _set_language(self, 值):
        """切换界面语言：写进配置，并且**当场**换掉主界面和设置窗的文案（不用重启）。

        做法见 utils/i18n.py：造控件时把中文原文挂在控件上，切语言时按原文重新查表；
        页签/渐变按钮/开关/翻转按钮这些自绘控件各自登记了重画回调；设置窗的页签名、
        分段选项是建窗时定的，所以干脆整窗重建一次。
        """
        旧 = i18n.language()
        # 真程序里：先问一句再换（问的时候还是**当前**语言，别用新语言问）。
        # 探针直接建 MigrationGUI 时没有 重启程序，仍走"当场翻"，不受影响。
        重启 = getattr(self, "重启程序", None)
        要换 = str(值) != str(旧) and callable(重启)
        if 要换:
            名 = dict(i18n.CHOICES).get(str(值), str(值))
            要重启 = True
            try:
                from ui.precheck_dialog import 确认 as _确认
                要重启 = _确认(
                    getattr(self, "settings_win", None) or self.root,
                    self.theme,
                    trp("切换界面语言"),
                    trp("改成「{0}」后需要重启程序才会生效。现在重启吗？", 名),
                    主按钮=trp("现在重启"), 次按钮=trp("稍后再说"))
            except Exception as e:
                trace_exc("settings/切语言确认", e)
            if not 要重启:
                return                      # 什么都没动：语言、控件、配置都保持原样
            # 走重启这条路时**绝不能再当场翻**：翻完到进程真的退出之间会看到
            # 界面"哗"地变成另一种语言，很别扭（用户 m13993 反馈过）。
            # 这里只把目标语言记下来、写进配置，界面保持原样，重启后自然就是新语言。
            try:
                self._待写语言 = str(值)
                self.save_config()
            except Exception as e:
                trace_exc("settings/保存待写语言", e)
            名 = dict(i18n.CHOICES).get(str(值), str(值))
            try:
                self.toast(trp("🌐 界面语言已改成「{0}」，正在重启…", 名),
                           level="ok", key="lang")
            except Exception:
                pass

            def _重起():
                try:
                    重启()
                except Exception as e:
                    trace_exc("settings/重启程序", e)
            try:
                self.root.after(650, _重起)
            except Exception:
                _重起()
            return
        try:
            值 = i18n.set_language(值)
        except Exception:
            return
        # 只有真的变了才落盘：验证脚本会逐个点设置里的控件（包括这一段），
        # 没变也写一遍等于平白改动配置。
        if 值 != 旧:
            try:
                self.save_config()
            except Exception:
                pass
            # 真程序里优先"自动重启"：当场换文案漏项太多（自绘控件、Qt 子进程、
            # 已经拼好的状态行都容易漏），重启一遍最稳，用户也看得见在做什么。
            重启 = getattr(self, "重启程序", None)
            if callable(重启):
                名 = dict(i18n.CHOICES).get(值, 值)
                try:
                    self.toast(trp("🌐 界面语言已改成「{0}」，正在重启…", 名),
                               level="ok", key="lang")
                except Exception:
                    pass
                try:
                    self.root.after(650, 重启)
                except Exception:
                    try:
                        重启()
                    except Exception:
                        pass
                return
            重翻 = getattr(self, "重新翻译界面", None)
            if callable(重翻):
                try:
                    重翻()
                except Exception as e:
                    trace_exc("settings/重翻界面", e)
            # 设置窗自己的文案是"建界面时"定的（页签名、分段选项、开关标题…），
            # 重建一次最省事；必须延后一拍，否则会把正在响应点击的控件当场销毁。
            def _重建():
                try:
                    if getattr(self, "settings_win", None) is not None:
                        self.settings_win.destroy()
                except Exception:
                    pass
                self.settings_win = None
                try:
                    self.open_settings()
                except Exception as e:
                    trace_exc("settings/重建", e)
            try:
                self.root.after(60, _重建)
            except Exception:
                pass
        名 = dict(i18n.CHOICES).get(值, 值)
        self.toast(trp("🌐 界面语言已切换为「{0}」，立即生效", 名), level="ok")

    def _toggle_sfx(self):
        """按钮音效开关（音源路径沿用配置里的，默认指向本机那两个 CS2 音效）。"""
        self.sfx_enabled = bool(self.settings_sfx_var.get())
        try:
            from utils import sfx as _sfx
            _sfx.设置(enabled=self.sfx_enabled,
                      hover=getattr(self, "sfx_hover", ""),
                      press=getattr(self, "sfx_press", ""))
            if self.sfx_enabled:
                _sfx.预热()
                if not _sfx.可用():
                    self.toast("⚠ 音效文件不存在，换个路径或先关掉", level="warn")
        except Exception as e:
            trace_exc("settings/音效开关", e)
        self.save_config()

    def _试听音效(self):
        """先按开关状态播一下，让用户当场判断音量与音色。"""
        try:
            from utils import sfx as _sfx
            _sfx.设置(enabled=True,
                      hover=getattr(self, "sfx_hover", ""),
                      press=getattr(self, "sfx_press", ""))
            _sfx.预热()
            if not _sfx.可用():
                self.toast("⚠ 音效文件不存在", level="warn")
                return
            _sfx.play("hover")
            self.root.after(320, lambda: _sfx.play("press"))
        except Exception as e:
            trace_exc("settings/试听音效", e)

    def _refresh_net_float(self):
        """浮标参数变了：就地重建一个（位置保持不变）。"""
        try:
            flt = getattr(self, "_net_float", None)
            if flt is None or not flt.alive():
                return
            pos = flt.position()
            flt.close()                     # 触发 on_close，把开关置回 False
            if pos:
                self.net_float_x, self.net_float_y = int(pos[0]), int(pos[1])
            self.open_net_float()
        except Exception:
            pass

    def _toggle_float_shadow(self):
        self.net_float_shadow = bool(self.settings_float_shadow_var.get())
        self.save_config()
        self._refresh_net_float()
        self.toast(trp("🖼️ 浮标阴影已{0}", i18n.tr("开启" if self.net_float_shadow else "关闭")),
                   level="ok", key="float_shadow")

    def _toggle_float_dock(self):
        self.net_float_dock = bool(self.settings_float_dock_var.get())
        self.save_config()
        self._refresh_net_float()
        self.toast(trp("📌 贴边收纳已{0}", i18n.tr("开启" if self.net_float_dock else "关闭")),
                   level="ok", key="float_dock")

    def _toggle_toast(self):
        """开关：右下角的吐司消息是否显示（立即生效，顺便落盘）。"""
        try:
            开 = bool(self.settings_toast_var.get())
        except Exception:
            开 = True
        # ⚠ 顺序很重要：关掉之后就不会再有吐司了，所以**先弹再关**，
        # 否则用户点"关闭"会毫无反应（.message 系统自己关自己）。
        if not 开:
            self.toast(trp("🔔 消息提示已关闭（右下角不再弹卡片）"), level="warn", ms=2500,
                       key="toast_on")
        self.toast_on = 开
        try:
            self.save_config()
        except Exception:
            pass
        if 开:
            self.toast(trp("🔔 消息提示已开启"), level="ok", key="toast_on")

    def _bump_scroll_speed(self, 增量):
        """平滑滚动速度：1 最慢 … 5 最快。改完立刻生效，不用重启。"""
        try:
            from utils.helpers import SmoothScroller
        except Exception:
            return
        当前 = int(getattr(self, "scroll_speed", 3) or 3)
        新 = SmoothScroller.set_speed(max(1, min(5, 当前 + int(增量))))
        self.scroll_speed = 新
        try:
            self.scroll_speed_lbl.config(text=str(新))
        except Exception:
            pass
        self.toast(trp("🖱️ 平滑滚动速度已设为 {0} 档", 新), level="ok", key="scroll_speed")
        try:
            self.save_config()
        except Exception:
            pass

    def _set_start_countdown(self, 值):
        """开始前倒计时秒数：夹到 1~10、回写滑杆、当场存配置。"""
        try:
            新 = max(1, min(10, int(值)))
        except Exception:
            新 = 3
        if 新 == int(getattr(self, "start_countdown", 5)):
            return
        self.start_countdown = 新
        try:
            if self.countdown_slider.get() != 新:
                self.countdown_slider.set(新)
        except Exception:
            pass
        self.save_config()

    def _set_history_limit(self, 值):
        """滑杆落定：迁移历史保存上限 1~15，超出后删最旧的档案。"""
        try:
            from utils import history_store
        except Exception:
            return
        新 = max(1, min(15, int(值)))
        try:
            新 = history_store.set_limit(新)    # 顺手把超出的旧档案删掉
        except Exception:
            pass
        if 新 == int(getattr(self, "history_limit", 10) or 10):
            return
        self.history_limit = 新
        try:
            if self.history_slider.get() != 新:
                self.history_slider.set(新)     # set_limit 可能夹过值，回写一次
        except Exception:
            pass
        self.toast(trp("🗂️ 迁移历史最多保留 {0} 份", 新), level="ok", key="history_limit")
        try:
            self.save_config()
        except Exception:
            pass

    def _set_float_size(self, 值):
        """延迟浮标的大小（40~96 设计像素，界面里再乘 DPI）。

        浮标开着的话**就地重建**：尺寸变了必须重画位图，而位置保持不变，
        用户不会被跳走。
        """
        try:
            n = int(值)
        except Exception:
            n = 56
        n = max(40, min(96, n))
        self.net_float_size = n
        try:
            self.save_config()
        except Exception:
            pass
        self._refresh_net_float()
        self.toast(trp("🔎 延迟浮标大小已设为 {0} px", n), level="ok", key="float_size")

    # ---------- 迁移标记 ----------
    def _toggle_rename_marker(self):
        """是否给复制过去的模组加前缀标记。"""
        self.rename_migrated_mods = bool(self.settings_rename_var.get())
        self._update_marker_preview()
        self.save_config()
        # 注意这里两段是拼起来的：f-string 那一段没法机械改成 trp，
        # 而且「开启/关闭」这种**拼进模板里的词**也得自己过一遍 i18n.tr。
        self.toast(trp("🏷️ 模组迁移标记已{0}",
                       i18n.tr('开启' if self.rename_migrated_mods else '关闭'))
                   + (trf("（前缀「{marker}」）", marker=self.rename_marker)
                      if self.rename_migrated_mods else ""),
                   level="ok", key="rename_marker")

    def _set_rename_marker(self, mark):
        """换一个标记符号。"""
        self.rename_marker = mark or "★"
        self._update_marker_preview()
        self.save_config()
        self.toast(trp("🏷️ 迁移标记符号已改为「{0}」", self.rename_marker), level="ok", key="rename_marker")

    def _update_marker_preview(self):
        """给用户看一眼实际效果（关着的时候也显示，方便先挑）。"""
        lbl = getattr(self, "settings_marker_preview", None)
        if lbl is None:
            return
        try:
            state = i18n.tr("已开启" if getattr(self, "rename_migrated_mods", False)
                            else "未开启")
            # 动态文案：**模板**进词典（f-string 拼出来的串在词典里对不上，见 utils/i18n.py）
            lbl.config(text=i18n.trf("效果（{state}）：{marker} create-1.20.1-6.0.9.jar",
                                     state=state, marker=self.rename_marker))
        except Exception:
            pass

    # ---- 「默认携带的目录」（设置里勾选，迁移时自动并进清单） ----

    # ---------- 「其它文件」清单 = 唯一依据 ----------
    def _并入旧的默认携带目录(self):
        """把老配置里勾过的「默认携带的目录」并进「其它文件」清单（只做一次）。

        那套勾选机制（迁移时自动并进临时清单）已经删了，统一成"清单里有什么就带什么"。
        但用户原本会带的东西不能因为改机制就悄悄不带了 —— 所以第一次跑新版本时把它们
        写进清单，并清掉 extra_defaults；之后用户手动删掉的条目不会又被塞回来。
        """
        旧的 = self.config.get("extra_defaults") or []
        合法 = {k: 条目 for k, 条目, _ in _EXTRA_PRESETS}
        条目们 = [合法[k] for k in 旧的 if k in 合法]
        if not 条目们:
            return
        已有 = {x.strip().replace("\\", "/").rstrip("/").lower()
                for x in self.extra_text.get("1.0", "end-1c").splitlines() if x.strip()}
        要加 = [e for e in 条目们
                if e.replace("\\", "/").rstrip("/").lower() not in 已有]
        现有 = self.extra_text.get("1.0", "end-1c")
        if 要加:
            if 现有 and not 现有.endswith("\n"):
                现有 += "\n"
            self.extra_text.delete("1.0", tk.END)
            self.extra_text.insert("1.0", 现有 + "".join(e + "\n" for e in 要加))
            self.extra_text.edit_reset()
            try:
                self._update_text_states()
            except Exception:
                pass
        self.config["extra_defaults"] = []
        self.save_config()
        self.log(trp("📦 原先勾选的「默认携带目录」已并入「其它文件」清单（{0} 项：{1}）。"
                     "以后**清单就是唯一依据** —— 从清单里删掉就不会再带。",
                     len(要加),
                     "、".join(要加) if 要加 else trp("都在清单里了")),
                 level="INFO", save=False)

    # 以前这里还有一套「默认携带的目录」：勾选框里的目录会在迁移那一刻被自动并进临时
    # 清单（刻意不写回用户清单）。用户要求"之前默认带的东西现在都要自己选"，所以那套
    # 删了 —— 现在**清单里有什么就带什么**，常带的目录去清单页用「＋ 常用目录」加。
    def _extra_list_status(self, src=None):
        """清单里哪些条目在源实例里真实存在。返回 (存在, 缺失)。"""
        条目们 = [x.strip() for x in
                 self.extra_text.get("1.0", "end-1c").splitlines() if x.strip()]
        源 = src if src is not None else self.source_path.get().strip()
        if not 源:
            return [], 条目们
        base = Path(源)
        有, 缺 = [], []
        for 条目 in 条目们:
            try:
                在 = (base / 条目.replace("\\", "/").rstrip("/")).exists()
            except Exception:
                在 = False
            (有 if 在 else 缺).append(条目)
        return 有, 缺

    def _update_extra_defaults_label(self):
        """设置页那行状态：清单里现在有几条、源目录里找得到几条。"""
        lbl = getattr(self, "settings_extra_lbl", None)
        if lbl is None:
            return
        条目们 = [x.strip() for x in
                 self.extra_text.get("1.0", "end-1c").splitlines() if x.strip()]
        if not 条目们:
            文本 = i18n.tr("当前清单是空的：迁移时只带模组 / config / 存档，别的一律不动。")
        elif not self.source_path.get().strip():
            文本 = i18n.trf("清单里 {n} 条；选了源整合包目录后才能显示哪些实际存在。",
                            n=len(条目们))
        else:
            有, 缺 = self._extra_list_status()
            文本 = i18n.trf("清单里 {n} 条，源目录里找得到 {m} 条",
                            n=len(条目们), m=len(有))
            if 缺:
                文本 += i18n.trf("（找不到：{names}{more}）",
                                 names=("、".join(缺[:4])),
                                 more=i18n.tr(" 等") if len(缺) > 4 else "")
            else:
                文本 += i18n.tr("，这次都会带上 ✅")
        try:
            lbl.configure(text=文本)
        except Exception:
            pass

    def _set_qt_enabled(self, value):
        """总开关：关掉之后主进程完全不碰 Qt（放大查看/差异窗口都走 Tk 版）。

        排查用：如果关掉后那个 GIL 致命错误不再出现，问题就锁定在"Tk 与 Qt 同进程"。
        """
        self.qt_enabled = bool(value)
        self._qt_ok_cache = None
        self.save_config()
        self.toast(trp("🅆 PySide6 已启用") if self.qt_enabled
                   else trp("🅆 PySide6 已关闭（纯 Tk 模式，重启后生效）"),
                   level="ok", key="qt_enabled")

    def _on_qt_switch(self):
        """设置页那个总开关：先同步变量再应用（自绘开关只翻自己的状态）。"""
        try:
            self._set_qt_enabled(self.settings_qt_sw.get())
        except Exception:
            return

    def _set_big_view_backend(self, value):
        """兼容旧配置入口：放大查看固定使用 Qt。"""
        self.big_view_backend = "qt"
        self.save_config()
        self.toast(trp("🗂 放大查看固定使用 Qt 卡片窗口"), level="ok",
                   key="big_view_backend")
        ok, why = self._qt_available()
        if not ok:
            self.toast("⚠ " + why, level="warn", key="big_view_backend")

    def _set_main_backend(self, value):
        """主界面用哪个实现（重启后生效；Qt 起不来时 app.py 自动回落 Tk）。"""
        self.main_window_backend = value if value in ("qt", "tk") else "tk"
        self.save_config()
        self.toast(trp("🧪 下次启动使用 PySide6 主界面")
                   if self.main_window_backend == "qt" else
                   trp("🪟 下次启动使用经典 Tk 主界面"),
                   level="ok", key="main_window_backend")
        if self.main_window_backend == "qt":
            ok, why = self._qt_available()
            if not ok:
                self.toast("⚠ " + why, level="warn", key="main_window_backend")

    def _set_diff_backend(self, value):
        """兼容旧配置入口：差异窗口固定使用 Qt。"""
        self.diff_backend = "qt"
        self.save_config()
        self.toast(trp("🧩 差异窗口固定使用 Qt 卡片窗口"), level="ok",
                   key="diff_backend")
        ok, why = self._qt_available()
        if not ok:
            self.toast("⚠ " + why, level="warn", key="diff_backend")

    def _set_big_view_view(self, value):
        """兼容旧配置入口：放大查看固定使用卡片视图。"""
        self.big_view_view = "cards"
        self.save_config()
        self.toast(trp("🗂 放大查看窗口固定使用卡片视图"), level="ok",
                   key="big_view_view")

    def _set_diff_view(self, value):
        """兼容旧配置入口：差异窗口固定使用卡片视图。"""
        self.diff_view = "cards"
        self.save_config()
        self.toast(trp("🧩 模组差异窗口固定使用卡片视图"), level="ok",
                   key="diff_view")

    def _toggle_online_tags(self):
        """联网分类开关：开启后扫描会在后台去 Modrinth 取真实分类。"""
        self.online_tags = bool(self.settings_tags_var.get())
        self.save_config()
        self._update_tag_cache_label()
        if self.online_tags:
            self.toast("🌐 联网分类已开启：重开一次“放大查看”就会在后台查询真实分类"
                       "（结果会缓存到本地）", level="ok", key="online_tags")
        else:
            self.toast("🌐 联网分类已关闭：改回按关键词推测分类", level="ok", key="online_tags")

    def _update_tag_cache_label(self):
        """显示本地分类缓存条数，让用户知道「查过一次就不会再联网」。"""
        lbl = getattr(self, "settings_tag_cache_lbl", None)
        if lbl is None:
            return
        try:
            from core.mod_search import tag_cache_size, TAG_CACHE_FILE
            # 数据段单独着色：条数是数字（紫），路径是路径（蓝），说明文字压灰
            lbl.set_all([("本地分类缓存：", "muted_fg"),
                         (f"{tag_cache_size()}", "data_num_fg"),
                         (" 条（", "muted_fg"),
                         (f"{TAG_CACHE_FILE}", "data_fg"),
                         ("，删掉它会重新联网查）", "muted_fg")])
        except Exception:
            pass

    # ---------- CurseForge API Key（可选）----------
    # 存 / 取 / 脱敏全在 utils/secrets.py；这里只负责界面，不碰明文之外的东西。
    def _update_cf_key_label(self):
        """刷新那一行 Key 状态：只显示"末 4 位 + 指纹"，不显示 key 本身。"""
        lbl = getattr(self, "settings_cf_lbl", None)
        if lbl is None:
            return
        try:
            文本 = secrets.status_text()
            色 = "ok_fg" if secrets.has_key() or secrets.has_proxy() else "muted_fg"
        except Exception:
            文本, 色 = trp("读取失败"), "fail_fg"
        try:
            lbl.set_all([(trp("CurseForge："), "muted_fg"), (文本, 色)])
        except Exception:
            pass

    def _add_cf_proxy_editor(self, parent):
        bg = self.theme["bg"]
        fg = self.theme.get("muted_fg", self.theme["fg"])
        panel = tk.Frame(parent, bg=bg)

        def toggle():
            if panel.winfo_manager():
                panel.pack_forget()
            else:
                panel.pack(fill="x", pady=(4, 0))

        create_gradient_button(parent, trp("自定义中转"), toggle, width=130, height=28,
                               colors=("#2979cc", "#428fe0"), font=("微软雅黑", 9, "bold")).pack(
                                   anchor="w", pady=(5, 0))
        tk.Label(panel, text=trp(
            "仅使用可信中转。中转可看到搜索词、项目编号和单个文件指纹。保存后留空个人 Key 输入框，点上方「测试」验证当前连接。"),
            wraplength=580, bg=bg, fg=fg, font=("微软雅黑", 8), justify="left").pack(anchor="w")
        self.settings_cf_url = tk.StringVar(panel)
        self.settings_cf_token = tk.StringVar(panel)
        for label, value, mask in ((trp("中转地址（HTTPS）"), self.settings_cf_url, ""),
                                   (trp("中转令牌（APP_TOKEN）"), self.settings_cf_token, "•")):
            row = tk.Frame(panel, bg=bg)
            row.pack(fill="x", pady=(4, 0))
            tk.Label(row, text=label, bg=bg, fg=fg, anchor="w",
                     font=("微软雅黑", 9)).pack(side="left")
            RoundedEntry(row, self.theme, chars=32, height=30, textvariable=value, show=mask).pack(
                side="right", fill="x", expand=True, padx=(8, 0))
        buttons = tk.Frame(panel, bg=bg)
        buttons.pack(anchor="w", pady=(5, 0))
        for clear, label, colors in ((False, trp("保存中转"), ("#00897b", "#26a69a")),
                                     (True, trp("清除中转"), ("#e53935", "#c62828"))):
            create_gradient_button(buttons, label, lambda remove=clear: self._edit_cf_proxy(remove),
                                   colors=colors, width=120, height=28, font=("微软雅黑", 9, "bold")).pack(
                                       side="left", padx=(0, 6))

    def _edit_cf_proxy(self, clear=False):
        ok, msg = secrets.update_proxy_settings(
            self.settings_cf_url.get(), self.settings_cf_token.get(), clear=clear)
        if ok:
            self.settings_cf_url.set("")
            self.settings_cf_token.set("")
        self.toast(msg, level="ok" if ok else "warn")
        self._update_cf_key_label()

    def _save_cf_key(self):
        """把输入框里的 key 存进密钥文件（不进主配置、不进日志、不进仓库）。"""
        框 = getattr(self, "settings_cf_key_var", None)
        原始 = 框.get() if 框 is not None else ""
        if not secrets.clean(原始):
            self.toast("ℹ️ 输入框是空的：没有保存任何东西（要删掉已保存的 Key 请点「清除」）。",
                       level="warn")
            return
        if secrets.set_key(原始):
            # 存完立刻清空输入框：明文没必要一直摆在界面上，也没必要留在内存里
            框.set("")
            self.log(trp("🔑 CurseForge API Key 已保存：{0}（指纹 {1}）",
                         secrets.mask(), secrets.fingerprint()), level="INFO")
            self.toast(trp("🔑 CurseForge API Key 已保存"), level="ok")
            self._update_cf_key_label()
        else:
            self.log(trp("❌ CurseForge API Key 保存失败：写不了 {0}",
                         secrets.where_text()), level="ERROR")
            self.toast(trp("无法修改密钥文件。请检查 JSON 格式和写入权限，原文件已保留。"), level="warn")

    def _clear_cf_key(self):
        """删掉本机保存的 key。"""
        框 = getattr(self, "settings_cf_key_var", None)
        if 框 is not None:
            框.set("")
        if secrets.clear_key():
            msg = trp("🗑 已清除本机保存的 CurseForge API Key。")
            self.log(msg, level="INFO")
            self.toast(msg, level="ok")
        else:
            self.toast(trp("无法修改密钥文件。请检查 JSON 格式和写入权限，原文件已保留。"), level="warn")
        self._update_cf_key_label()

    def _test_cf_key(self):
        """测一下 Key 能不能用：后台线程发一次最小请求，别卡住设置窗口。"""
        框 = getattr(self, "settings_cf_key_var", None)
        待测 = secrets.clean(框.get()) if 框 is not None else ""
        if not 待测 and (self.settings_cf_url.get().strip() or self.settings_cf_token.get().strip()):
            self.toast(trp("请先保存中转设置，再测试当前连接。"), level="warn")
            return
        if not 待测 and not secrets.has_key() and not secrets.has_proxy():
            self.toast("ℹ️ 先在输入框里粘一个 Key，或者先「保存」一个再测。",
                       level="warn")
            return
        测中转 = not 待测 and bool(secrets.active_proxy()[2])
        self.toast(trp("🌐 正在测试 CurseForge 中转…") if 测中转 else
                   trp("🌐 正在测试 CurseForge API Key…（首次联网可能要几秒）"), level="info")

        def 跑():
            try:
                from core.mod_search import test_curseforge_key
                ok, 说明 = test_curseforge_key(待测 or None)
            except Exception as e:
                ok, 说明 = False, secrets.redact_exc(e, 待测)

            def 收尾():
                if 测中转:
                    self.log(说明, level="INFO" if ok else "ERROR")
                    self.toast(trp("✅ CurseForge 中转可用") if ok else trp("❌ CurseForge 中转不可用，详见日志"),
                               level="ok" if ok else "warn")
                else:
                    self.log(trp("✅ CurseForge Key 可用：{0}", 说明) if ok
                             else trp("❌ CurseForge Key 不可用：{0}", 说明),
                             level="INFO" if ok else "ERROR")
                    # 点了「测试」之后只弹过「正在测试…」，结果只写日志的话用户永远等不到回音
                    self.toast(trp("✅ CurseForge Key 可用") if ok
                               else trp("❌ CurseForge Key 不可用，详见日志"),
                               level="ok" if ok else "warn")
                self._update_cf_key_label()

            try:
                self._ui_post(收尾)        # 回主线程再碰界面
            except Exception:
                pass

        try:
            threading.Thread(target=跑, daemon=True).start()
        except Exception as e:
            self.log(trp("❌ 起不了测试线程：{0}", secrets.redact_exc(e)), level="ERROR")
            self.toast(trp("❌ 起不了测试线程，详见日志"), level="warn")

    def _toggle_silent(self):
        """静默执行开关。"""
        self.silent_background = bool(self.settings_silent_var.get())
        self.save_config()
        self.toast(trp("🤫 静默执行已{0}",
                       i18n.tr('开启' if self.silent_background else '关闭')),
                   level="ok", key="silent_bg")

    def _set_extra_conflict(self, value):
        """「其它文件」遇到目标已有同名文件时怎么办：overwrite（先备份）/ skip。

        分段选择控件的回调（替掉原来那对 Radiobutton）。
        """
        try:
            self.extra_conflict.set(value)
        except Exception:
            pass
        self.save_config()
        self.toast(trp("同名文件：{0}",
                       trp("覆盖（先备份）") if value == "overwrite" else trp("跳过")),
                   level="ok", key="extra_conflict")

    def _toggle_rollback_part(self, 键):
        """回滚默认还原的某一项被切换：更新 self.rollback_parts 并落盘。"""
        变量 = (getattr(self, "settings_rollback_vars", {}) or {}).get(键)
        if 变量 is None:
            return
        壳 = (getattr(self, "_settings_sw_map", {}) or {}).get("rollback_" + 键)
        try:
            开 = 壳.get() if 壳 is not None else bool(变量.get())
        except Exception:
            开 = bool(变量.get())
        变量.set(开)
        现在 = set(getattr(self, "rollback_parts", None) or [])
        if 开:
            现在.add(键)
        else:
            现在.discard(键)
        if not 现在:
            # 一个都不留就没意义了（回滚会退化成"什么都不做"），至少留 mods
            现在 = {键}
            变量.set(True)
            if 壳 is not None:
                try:
                    壳.set(True)
                except Exception:
                    pass
        from core.migrator import _RESTORE_PARTS as _RP
        self.rollback_parts = [p for p in _RP if p in 现在]
        try:
            self.save_config()
        except Exception:
            pass
        self.toast(trp("回滚默认还原已更新"), level="ok", key="rollback_parts")

    def _toggle_confirm_migrate(self):
        """设置页里那个"迁移前再确认"开关：同步变量 + 存配置（开关只翻自己的状态）。"""
        try:
            self.confirm_migrate.set(self.settings_confirm_sw.get())
        except Exception:
            return
        self.save_config()
        self.toast(trp("迁移前确认已{0}", i18n.tr("开启" if self.confirm_migrate.get() else "关闭")),
                   level="ok", key="confirm_migrate")

    def _toggle_blank_exit_edit(self):
        """设置页里"点空白处取消清单文本框焦点"开关：同步变量 + 存配置。"""
        try:
            self.blank_exit_edit.set(self.settings_blank_exit_sw.get())
        except Exception:
            return
        self.save_config()
        self.toast(trp("点空白取消焦点已{0}",
                       i18n.tr("开启" if self.blank_exit_edit.get() else "关闭")),
                   level="ok", key="blank_exit")

    def _toggle_msg_outside(self):
        """设置页里「点消息中心以外就收回」开关：同步变量 + 存配置。"""
        try:
            self.msg_click_outside_close.set(self.settings_msg_outside_sw.get())
        except Exception:
            return
        self.save_config()
        self.toast(trp("点外部收回消息中心已{0}",
                       i18n.tr("开启" if self.msg_click_outside_close.get() else "关闭")),
                   level="ok", key="msg_outside")

    def _set_start_btn_feel(self, 值):
        """「开始迁移」按钮的翻转手感：立即生效 + 立刻存盘（下次启动还是它）。"""
        值 = str(值 or "").lower()
        if 值 not in ("crisp", "standard", "heavy"):
            值 = "standard"
        self.start_btn_feel.set(值)
        btn = getattr(self, "start_btn", None)
        换 = getattr(btn, "set_feel", None)
        if 换 is not None:
            try:
                换(值)
            except Exception:
                pass
        self.save_config()

    def _on_dry_run_switch(self):
        """开关只翻了自己的状态，这里同步到业务变量再照旧保存配置。"""
        self.dry_run.set(self.dry_run_sw.get())
        # 正面配色/文案跟着 dry_run 走：绿「开始迁移」↔ 黄「模拟运行」，立即重绘
        btn = getattr(self, "start_btn", None)
        刷新 = getattr(btn, "set_dry_run", None)
        if 刷新 is not None:
            try:
                刷新(self.dry_run.get())
            except Exception:
                pass
        self.save_config()
        # 这两个开关以前是**完全静默**的（既没日志也没吐司），用户点了不知道生效没。
        开 = bool(self.dry_run.get())
        # key 固定：同一个开关反复切换时**原地更新那一条**，
        # 不再每次在右下角新冒一条（用户："本质还是新消息从底部重新弹出"）。
        if 开:
            self.toast(trp("🧪 模拟运行已开启：只显示将要执行的操作，不会修改任何文件"),
                       level="ok", key="dry_run")
        else:
            self.toast(trp("🧪 模拟运行已关闭：接下来的迁移会真正写入文件"), level="warn",
                       key="dry_run")

    def _on_overwrite_switch(self):
        self.overwrite_mods.set(self.overwrite_sw.get())
        self.save_config()
        开 = bool(self.overwrite_mods.get())
        if 开:
            self.toast(trp("🔁 覆盖已存在的模组已开启：同名文件会被覆盖"), level="ok",
                       key="overwrite_mods")
        else:
            self.toast(trp("🔁 覆盖已存在的模组已关闭：同名文件会被跳过"), level="info",
                       key="overwrite_mods")
