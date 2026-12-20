# ui/dialogs.py
import tkinter as tk
from tkinter import ttk, messagebox
import os
import re
import subprocess
import difflib
import threading
import time
import queue
import webbrowser
from utils.helpers import (set_window_icon, create_gradient_button, focus_window,
                           center_window, lighten_color, SmoothScroller, RoundedEntry,
                           LiquidProgress, SwitchRow)
from core.scanner import (get_full_mod_metadata, split_cn_name, guess_tags,
                          compare_versions, get_mod_icon)
from core.mod_search import (search_modrinth, fetch_project_latest,
                             fetch_project_latest_curseforge, format_downloads,
                             normalize_online_version)
from utils.theme import LIGHT_THEME, apply_theme_to_widget_tree  # 新增导入
# 文案模板：trp 按位置填值（中文模式下与原拼接结果逐字一致）
from utils.i18n import tr, trp
from ui.tk_scenery import pack_scene


class ProgressWindow:
    """迁移进度模态窗口"""

    def __init__(self, parent, total_files, total_size, theme=None, cancel_event=None):
        # theme 必须由调用方传进来：以前从 parent 上取，而调用方传的是 Tk 根窗口
        # （没有 .theme），于是一律退回 LIGHT_THEME —— 深色主题下这条进度条永远是浅色。
        self.parent = parent
        self.total_files = total_files
        self.total_size = total_size
        self.cancelled = False
        self.cancel_event = cancel_event

        self.win = tk.Toplevel(parent)
        self.win.withdraw()

        self.win.title("迁移进度")
        self.win.geometry("500x240")  # 稍微增高一点容纳步骤标签
        self.win.transient(parent)
        self.win.grab_set()
        self.win.protocol("WM_DELETE_WINDOW", self.on_close_request)
        set_window_icon(self.win)

        # 主题：以前这个窗整个是系统灰底 + 默认字色，深色主题下像别人家的窗口
        theme = theme or getattr(parent, "theme", None) or LIGHT_THEME
        try:
            self.win.configure(bg=theme.get("bg", "#f0f0f0"))
        except Exception:
            pass

        # 步骤标签（显示当前操作阶段）
        self.step_label = tk.Label(
            self.win,
            text="准备中...",
            anchor="w",
            font=("微软雅黑", 9, "bold"),
            bg=theme.get("bg", "#f0f0f0"),
            fg=theme.get("card_sel_bar") or theme.get("accent_fg", "#4fc3f7"),
        )
        self.step_label.pack(fill="x", padx=10, pady=(10, 0))

        self.file_label = tk.Label(self.win, text="准备中...", anchor="w",
                                   bg=theme.get("bg", "#f0f0f0"),
                                   fg=theme.get("fg", "#222"))
        self.file_label.pack(fill="x", padx=10, pady=5)

        # 进度条：和主界面/放大窗口同一套"液态"自绘控件（原来是 ttk 的实心蓝条）
        self.progress = LiquidProgress(self.win, theme, height=8)
        self.progress.pack(fill="x", padx=10, pady=6)

        self.stats_label = tk.Label(self.win, text="0 / 0 个文件  |  0.0 MB / 0.0 MB",
                                    anchor="w",
                                    bg=theme.get("bg", "#f0f0f0"),
                                    fg=theme.get("muted_fg", theme.get("fg", "#222")))
        self.stats_label.pack(fill="x", padx=10, pady=5)

        actions = tk.Frame(self.win, bg=self.win.cget("bg"))
        actions.pack(fill="x", padx=10, pady=10)
        self.cancel_btn = create_gradient_button(actions, "取消迁移", self.on_cancel,
                                                 colors=("#e53935", "#ef5350"),
                                                 width=104, height=30,
                                                 font=("微软雅黑", 9, "bold"))
        self.cancel_btn.pack(side="right")
        pack_scene(actions, "railway")

        self.hint_label = tk.Label(
            self.win,
            text="⚠️ 迁移进行中，请勿关闭主窗口！",
            bg=theme.get("bg", "#f0f0f0"),
            fg=theme.get("fail_fg", "red"),
            font=("微软雅黑", 9, "bold")
        )
        self.hint_label.pack(pady=2)

        # 居中
        # ⚠ 别每次更新都强制刷新：进度是高频回调，update_idletasks 会把所有挂起的
        # 重绘立刻跑一遍，单次能卡 1 秒以上（看门狗日志抓到的就是这里）。
        # 节流到 100ms：进度条看起来一样跟手，主线程不再被反复按着重绘。
        self.win.update_idletasks()
        win_width = self.win.winfo_width()
        win_height = self.win.winfo_height()
        screen_width = self.win.winfo_screenwidth()
        screen_height = self.win.winfo_screenheight()
        x = (screen_width - win_width) // 2
        y = (screen_height - win_height) // 2
        self.win.geometry(f"+{x}+{y}")

        self.win.deiconify()
        focus_window(self.win)

    def on_cancel(self):
        self.cancelled = True
        if self.cancel_event is not None:
            self.cancel_event.set()
        self.cancel_btn.state(tk.DISABLED)
        self.cancel_btn.set_text("正在取消...")

    def on_close_request(self):
        """点右上角 ❌：迁移跑到一半被误关代价太大，这里先确认一次。

        界面上那个「取消」按钮是明确的意图，所以它不拦；❌ 才是容易误触的那个。
        """
        if self.cancelled:
            return
        if messagebox.askyesno(
                "取消迁移",
                "迁移正在进行，关闭这个窗口会中断当前操作，可能导致数据损坏。\n\n"
                "确定要取消吗？",
                default="no", icon="warning", parent=self.win):
            self.on_cancel()

    def update_progress(self, file_index, file_name, copied_bytes, step=None):
        if step is not None:
            self.step_label.config(text=trp("📦 {0}", trp(step)))
        self.file_label.config(text=trp("正在复制: {0}", file_name))
        if self.total_size > 0:
            percent = min(100, (copied_bytes / self.total_size) * 100)
            self.progress.set_fraction(percent / 100.0)
        copied_mb = copied_bytes / (1024 * 1024)
        total_mb = self.total_size / (1024 * 1024)
        self.stats_label.config(
            text=trp("{0} / {1} 个文件  |  {2:.1f} MB / {3:.1f} MB",
                     file_index, self.total_files, copied_mb, total_mb))
        # ⚠ 别每次更新都强制刷新：进度是高频回调，update_idletasks 会把所有挂起的
        # 重绘立刻跑一遍，单次能卡 1 秒以上（看门狗日志抓到的就是这里）。
        # 节流到 100ms：进度条看起来一样跟手，主线程不再被反复按着重绘。
        现在 = time.perf_counter()
        if 现在 - getattr(self, "_刷图t", 0.0) >= 0.1:
            self._刷图t = 现在
            try:
                self.win.update_idletasks()
            except Exception:
                pass

    def close(self):
        self.win.destroy()


class ScanProgressWindow:
    """扫描模组差异进度窗口"""

    def __init__(self, parent, total_files, theme):
        self.parent = parent
        self.total_files = total_files
        self.closed = False
        self.theme = theme

        self.win = tk.Toplevel(parent)
        self.win.withdraw()

        self.win.geometry("420x100")
        self.win.resizable(False, False)
        self.win.title("扫描模组差异进度")
        self.win.transient(parent)
        # 不要 grab_set：这是纯展示的进度窗，抓住输入之后主界面就滚不动、点不动，
        # 用户以为卡死了（他要边看进度边翻清单）。取消按钮照样能点。
        self.win.protocol("WM_DELETE_WINDOW", self.on_cancel)
        self.win.configure(bg=self.theme["bg"])
        set_window_icon(self.win)

        self.file_label = tk.Label(self.win, text="准备扫描...", anchor="w",
                                   bg=self.theme["bg"], fg=self.theme["fg"])
        self.file_label.pack(fill="x", padx=10, pady=5)

        # 进度条：同上的液态自绘控件
        self.progress = LiquidProgress(self.win, theme, height=8)
        self.progress.pack(fill="x", padx=10, pady=6)

        self.stats_label = tk.Label(self.win, text="0 / 0 个文件", anchor="w",
                                    bg=self.theme["bg"], fg=self.theme["fg"])
        self.stats_label.pack(fill="x", padx=10, pady=5)

        # ⚠ 别每次更新都强制刷新：进度是高频回调，update_idletasks 会把所有挂起的
        # 重绘立刻跑一遍，单次能卡 1 秒以上（看门狗日志抓到的就是这里）。
        # 节流到 100ms：进度条看起来一样跟手，主线程不再被反复按着重绘。
        self.win.update_idletasks()
        self.win.tk.eval('tk::PlaceWindow %s center' % self.win.winfo_pathname(self.win.winfo_id()))
        self.win.deiconify()
        focus_window(self.win)

    def update_progress(self, current, filename):
        self.file_label.config(text=trp("正在解析: {0}", filename))
        if self.total_files > 0:
            percent = (current / self.total_files) * 100
            self.progress.set_fraction(percent / 100.0)
        self.stats_label.config(text=trp("{0} / {1} 个文件", current, self.total_files))
        # ⚠ 别每次更新都强制刷新：进度是高频回调，update_idletasks 会把所有挂起的
        # 重绘立刻跑一遍，单次能卡 1 秒以上（看门狗日志抓到的就是这里）。
        # 节流到 100ms：进度条看起来一样跟手，主线程不再被反复按着重绘。
        现在 = time.perf_counter()
        if 现在 - getattr(self, "_刷图t", 0.0) >= 0.1:
            self._刷图t = 现在
            try:
                self.win.update_idletasks()
            except Exception:
                pass

    def close(self):
        if not self.closed:
            self.closed = True
            self.win.destroy()

    def on_cancel(self):
        messagebox.showwarning("提示", "扫描正在进行，请等待完成。")


def ask_close_action(parent, theme):
    """点 ❌ 时问一句：挂到后台继续跑，还是直接退出。

    返回 (action, remember)：
        action   —— "tray"（收进托盘）/ "exit"（直接退出）/ None（取消）
        remember —— 用户有没有勾"记住我的选择"
    这是个模态窗口，wait_window() 会一直等到用户选完；期间 Tk 主循环照常转，
    后台的迁移/扫描不受影响。
    """
    result = {"action": None, "remember": False}

    win = tk.Toplevel(parent)
    win.withdraw()
    win.title("关闭窗口")
    set_window_icon(win)
    win.configure(bg=theme["bg"])
    win.transient(parent)
    win.resizable(False, False)

    tk.Label(win, text="要让程序继续在后台运行，还是直接退出？",
             bg=theme["bg"], fg=theme["fg"],
             font=("微软雅黑", 11, "bold")).pack(padx=26, pady=(20, 6))
    tk.Label(win,
             text="收进托盘 —— 程序留在后台继续跑，点托盘图标可以再打开；\n"
                  "直接退出 —— 关掉程序（下次要重新启动）。",
             bg=theme["bg"], fg=theme.get("muted_fg", theme["fg"]),
             font=("微软雅黑", 9), justify="left").pack(padx=26, anchor="w")

    remember = tk.BooleanVar(value=False)
    # 自绘小开关（原来是原生 tk.Checkbutton：系统灰底方块，跟这套 UI 不搭）
    _记住开关 = SwitchRow(win, theme, "记住我的选择，以后不再询问",
                          command=lambda: remember.set(_记住开关.get()),
                          compact=True, accent="switch_on")
    _记住开关.pack(padx=22, pady=(12, 0), anchor="w")
    _记住开关.set(False)
    tk.Label(win, text="（以后想改：右键任务栏托盘图标，勾选/取消"
                       "「关闭窗口时收进托盘」）",
             bg=theme["bg"], fg=theme.get("muted_fg", theme["fg"]),
             font=("微软雅黑", 8)).pack(padx=26, anchor="w")

    def choose(action):
        result["action"] = action
        result["remember"] = bool(remember.get())
        try:
            win.destroy()
        except Exception:
            pass

    row = tk.Frame(win, bg=theme["bg"])
    row.pack(padx=20, pady=18)
    for text, action, colors, hover, width in (
            (trp("收进托盘继续运行"), "tray", ("#00c853", "#00e676"),
             ("#00e676", "#00c853"), 168),
            (trp("直接退出"), "exit", ("#e53935", "#ff7043"),
             ("#ef5350", "#ff7043"), 110),
            ("取消", None, ("#757575", "#9e9e9e"),
             ("#8d8d8d", "#bdbdbd"), 90)):
        btn = create_gradient_button(row, text, lambda a=action: choose(a),
                                     colors=colors,
                                     width=width, height=32,
                                     font=("微软雅黑", 9, "bold"))
        btn.pack(side="left", padx=6)

    win.protocol("WM_DELETE_WINDOW", lambda: choose(None))
    set_window_icon(win)
    win.update_idletasks()
    center_window(win, win.winfo_reqwidth(), win.winfo_reqheight())
    win.deiconify()
    focus_window(win)
    try:
        win.grab_set()
    except Exception:
        pass
    win.wait_window()
    return result["action"], result["remember"]


def _shorten_path(p, 限=52):
    """路径太长就掐掉中间，保留头尾 —— 确认框里宽度有限，但头尾都想知道。"""
    s = str(p or "")
    if len(s) <= 限:
        return s
    头 = max(8, (限 - 3) // 2)
    尾 = max(8, 限 - 3 - 头)
    return s[:头] + "…" + s[-尾:]


def ask_migrate_confirm(parent, theme, info):
    """正式开始迁移前的二次确认（设置里可以关掉这次确认）。

    迁移会覆盖目标整合包里的同名文件（覆盖前会整体备份），误点一次的代价太大，
    所以把"要动什么"摊开给用户看一眼再走。返回 True 表示用户点了开始迁移。

    这是个模态窗口：wait_window() 等用户选完，期间 Tk 主循环照常转。
    """
    result = {"ok": False}

    win = tk.Toplevel(parent)
    win.withdraw()
    win.title("确认开始迁移")
    set_window_icon(win)
    win.configure(bg=theme["bg"])
    win.transient(parent)
    win.resizable(False, False)

    tk.Label(win, text="⚠ " + trp("开始迁移前，请核对目标实例和文件变动"),
             bg=theme["bg"], fg=theme.get("fail_fg", "#c62828"),
             font=("微软雅黑", 11, "bold")).pack(padx=26, pady=(18, 10))

    卡 = tk.Frame(win, bg=theme.get("entry_bg", theme["bg"]))
    卡.pack(fill="x", padx=22)

    def 一行(标签, 值, 强调=False):
        框 = tk.Frame(卡, bg=卡["bg"])
        框.pack(fill="x", padx=12, pady=3)
        tk.Label(框, text=标签, width=9, anchor="w", bg=卡["bg"],
                 fg=theme.get("muted_fg", theme["fg"]),
                 font=("微软雅黑", 9)).pack(side="left")
        tk.Label(框, text=值, anchor="w", bg=卡["bg"],
                 fg=theme.get("fail_fg", "#c62828") if 强调 else theme.get("fg"),
                 font=("微软雅黑", 9, "bold" if 强调 else "normal")).pack(side="left")

    一行(trp("源"), _shorten_path(info.get("源")))
    一行(trp("目标"), _shorten_path(info.get("目标")))
    一行(trp("存档"), str(info.get("存档") or trp("（未填）")))
    一行(trp("要复制"), trp("模组 {0} · config {1} · 其它 {2} ｜ 共 {3} 个文件 / {4:.1f} MB",
                   info.get("模组", 0), info.get("config", 0), info.get("其它文件", 0),
                   info.get("文件数", 0), info.get("大小MB", 0.0)))
    覆盖 = bool(info.get("覆盖模组"))
    一行(trp("同名文件"), trp("模组：{0} ｜ 其它文件：{1}",
                   trp("覆盖（先备份）" if 覆盖 else "跳过（目标保持不动）"),
                   trp("覆盖（先备份）" if info.get("其它文件冲突") == "overwrite"
                       else "跳过（目标保持不动）")),
       强调=覆盖)

    impact = info.get("impact")
    if impact:
        一行(trp("影响范围"), impact["summary"], 强调=bool(impact["counts"]["conflict"]))
        if impact["text"]:
            from tkinter.scrolledtext import ScrolledText
            details = ScrolledText(win, width=56, height=6, wrap="char", relief="flat",
                                   bg=卡["bg"], fg=theme["fg"], padx=8, pady=5)
            details.insert("1.0", impact["text"])
            details.configure(state="disabled")
            details.pack(fill="x", padx=24, pady=(5, 0))

    tk.Label(win, text="迁移前会自动备份目标实例的 mods / config / saves，出问题可一键回滚。",
             bg=theme["bg"], fg=theme.get("muted_fg", theme["fg"]),
             font=("微软雅黑", 8), justify="left").pack(padx=26, pady=(10, 0), anchor="w")
    tk.Label(win, text="不想每次都问：设置 → 🚚 迁移与分类 → 关掉「正式迁移前再确认一次」。",
             bg=theme["bg"], fg=theme.get("muted_fg", theme["fg"]),
             font=("微软雅黑", 8), justify="left").pack(padx=26, anchor="w")

    def 选(ok):
        result["ok"] = bool(ok)
        try:
            win.destroy()
        except Exception:
            pass

    行 = tk.Frame(win, bg=theme["bg"])
    行.pack(padx=20, pady=16)
    create_gradient_button(行, "开始迁移", lambda: 选(True),
                           colors=("#00c853", "#00e676"),
                           width=150, height=34,
                           font=("微软雅黑", 10, "bold")).pack(side="left", padx=6)
    create_gradient_button(行, "取消", lambda: 选(False),
                           colors=("#757575", "#9e9e9e"),
                           width=104, height=34,
                           font=("微软雅黑", 10, "bold")).pack(side="left", padx=6)

    win.protocol("WM_DELETE_WINDOW", lambda: 选(False))
    set_window_icon(win)
    win.update_idletasks()
    center_window(win, max(560, win.winfo_reqwidth()), win.winfo_reqheight())
    win.deiconify()
    focus_window(win)
    try:
        win.grab_set()
    except Exception:
        pass
    win.wait_window()
    return result["ok"]


def ask_restore_confirm(parent, theme, plan, when=None):
    from tkinter.scrolledtext import ScrolledText
    win = tk.Toplevel(parent, bg=theme["bg"])
    win.withdraw()
    win.title(trp("回滚影响预览"))
    win.transient(parent)
    set_window_icon(win)
    accepted = False

    def accept():
        nonlocal accepted
        accepted = True
        win.destroy()

    heading = (trp("要把目标实例恢复到「{0}」这次迁移之前吗？", when) if when
               else trp("要把目标实例恢复到最近一次迁移之前吗？"))
    text = "\n".join((heading, trp("目标实例：") + str(plan["target"]),
                      trp("本次还原：{0}", " / ".join(sorted(plan["parts"]))),
                      trp("所选范围将按下方预览还原。请先关闭游戏。"), plan["summary"]))
    tk.Label(win, text=text, justify="left", wraplength=540, bg=theme["bg"],
             fg=theme["fg"]).pack(anchor="w", padx=18, pady=12)
    buttons = tk.Frame(win, bg=theme["bg"])
    buttons.pack(side="bottom", pady=14)
    cancel = ttk.Button(buttons, text=trp("先不滚"), command=win.destroy)
    cancel.pack(side="left", padx=8)
    ttk.Button(buttons, text=trp("回滚"), command=accept).pack(side="left", padx=8)
    tk.Label(win, text=trp("此操作不可撤销。回滚过程看主界面的执行日志。"),
             bg=theme["bg"], fg=theme.get("fail_fg", theme["fg"])).pack(side="bottom")
    detail = ScrolledText(win, height=12, width=60, wrap="char", relief="flat",
                          bg=theme.get("entry_bg", theme["bg"]), fg=theme["fg"])
    detail.insert("1.0", plan["text"])
    detail.configure(state="disabled")
    detail.pack(fill="both", expand=True, padx=18, pady=(0, 10))
    win.bind("<Escape>", lambda _: win.destroy())
    win.update_idletasks()
    center_window(win, max(580, win.winfo_reqwidth()), win.winfo_reqheight())
    win.deiconify()
    win.grab_set()
    cancel.focus_set()
    win.wait_window()
    return accepted


def _configure_mod_detail_styles(theme):
    """配置模组详情窗口使用的 ttk 样式（Treeview/滚动条），跟随主题。"""
    style = ttk.Style()
    try:
        if style.theme_use() != 'clam':
            style.theme_use('clam')
    except Exception:
        pass
    style.configure(
        "Detail.Treeview",
        background=theme["ttk_bg"], fieldbackground=theme["ttk_bg"],
        foreground=theme["ttk_fg"],
        selectbackground=theme.get("sel_bg", "#a5d6a7"),
        selectforeground=theme.get("sel_fg", "#000000"),
        borderwidth=0, rowheight=22
    )
    style.configure(
        "Detail.Treeview.Heading",
        background=theme["button_bg"], foreground=theme["fg"],
        relief="flat", borderwidth=0
    )
    style.map(
        "Detail.Treeview.Heading",
        background=[("active", lighten_color(theme["button_bg"]))]
    )
    style.configure(
        "Detail.Vertical.TScrollbar",
        background=theme["button_bg"], troughcolor=theme["bg"],
        arrowcolor=theme["fg"], bordercolor=theme["bg"],
        lightcolor=theme["button_bg"], darkcolor=theme["button_bg"],
        relief="flat", borderwidth=0
    )
    # 联网搜索那一行的"版本 / 加载器"下拉框（ttk 控件不在 apply_theme_to_widget_tree
    # 的覆盖范围里，得单独配色，否则深色主题下是一块白）
    style.configure(
        "Detail.TCombobox",
        fieldbackground=theme["entry_bg"], background=theme["button_bg"],
        foreground=theme["fg"], arrowcolor=theme["fg"],
        bordercolor=theme["muted_fg"], lightcolor=theme["entry_bg"],
        darkcolor=theme["entry_bg"], selectbackground=theme.get("card_sel_bg", "#d4e6f8"),
        selectforeground=theme.get("card_sel_fg", "#0d3d63"), padding=2
    )
    style.map(
        "Detail.TCombobox",
        fieldbackground=[("readonly", theme["entry_bg"])],
        foreground=[("readonly", theme["fg"])]
    )


def _detail_icon_photo(jar_path, px=56):
    """模组图标 → PhotoImage（取不到就现画一个兜底图标）。"""
    try:
        from PIL import Image, ImageTk
    except Exception:
        return None
    img = None
    try:
        p = get_mod_icon(jar_path)
        if p:
            img = Image.open(p).convert("RGBA")
    except Exception:
        img = None
    if img is None:
        try:
            from ui.card_list import default_fallback_icon
            img = default_fallback_icon(px)
        except Exception:
            return None
    try:
        return ImageTk.PhotoImage(img.resize((px, px), Image.LANCZOS))
    except Exception:
        return None


def _chip_colors(kind, text, theme):
    """徽章配色：版本/类型/环境走主题语义色，分类标签走卡片视图那套色。"""
    if kind == "version":
        return theme.get("accent_bg", "#b3d9ff"), theme.get("accent_fg", "#000000")
    if kind == "type":
        # 加载器用自己的品牌色（Fabric 那块布料的米黄就是 #dbb69b）
        try:
            from ui.card_list import TAG_COLORS
            hit = TAG_COLORS.get(str(text))
            if hit:
                return hit
        except Exception:
            pass
        return theme.get("info_bg", "#d0f0f0"), theme.get("info_fg", "#000000")
    if kind == "env":
        return theme.get("neutral_bg", "#f8f9fa"), theme.get("neutral_fg", "#000000")
    try:
        from ui.card_list import TAG_COLORS
    except Exception:
        TAG_COLORS = {}
    return TAG_COLORS.get(text, ("#546e7a", "#ffffff"))


def _restyle_detail(win, theme):
    """详情窗口里"自己管颜色"的控件，主题切换后重新上色。

    apply_theme_to_widget_tree 会把所有 Label 刷成 label_fg/label_bg，
    徽章的底色和中性的说明文字都会丢，所以这里补回来。
    """
    for lbl in getattr(win, "_detail_muted", []):
        try:
            lbl.config(fg=theme.get("muted_fg", "gray"))
        except Exception:
            pass
    for lbl, kind, text in getattr(win, "_detail_chips", []):
        try:
            bg, fg = _chip_colors(kind, text, theme)
            lbl.config(bg=bg, fg=fg)
        except Exception:
            pass
    box = getattr(win, "_detail_desc", None)
    if box is not None:
        try:
            box.config(bg=theme.get("log_bg", theme.get("text_bg", "#ffffff")),
                       fg=theme.get("text_fg", "#000000"))
        except Exception:
            pass


def _wrap_label(label, container, pad=96, minimum=180):
    """让 Label 的自动换行宽度跟着容器走（否则窗口缩放后文字不折行）。"""
    def _on_cfg(event):
        try:
            label.config(wraplength=max(minimum, event.width - pad))
        except Exception:
            pass
    try:
        container.bind("<Configure>", _on_cfg, add="+")
    except Exception:
        pass


def update_mod_detail_theme(win, theme):
    """更新已打开的模组详情窗口的主题颜色（递归应用到所有子控件）"""
    try:
        win.configure(bg=theme["bg"])
        apply_theme_to_widget_tree(win, theme)
        _restyle_detail(win, theme)
        _configure_mod_detail_styles(theme)
        if hasattr(win, '_search_tree'):
            st = win._search_tree
            st.tag_configure("match", background=theme.get("highlight_bg", "#cce5ff"),
                             foreground=theme.get("highlight_fg", "#000000"))
            st.tag_configure("update", background=theme.get("warn_bg", "#ffeaa7"),
                             foreground=theme.get("warn_fg", "#000000"))
            st.tag_configure("odd", background=theme.get("neutral_bg", "#f8f9fa"),
                             foreground=theme.get("neutral_fg", "#000000"))
            # 选中态和搜索结果表保持同一套：亮绿 + 白字 + 加粗（必须压过蓝/黄底色）
            st.tag_configure("sel", background="#43a047", foreground="#ffffff",
                             font=("微软雅黑", 9, "bold"))
        # 恢复在线搜索区里"特意设置了颜色"的提示标签（apply_theme_to_widget_tree 会把它们改成 label_fg）
        if hasattr(win, '_search_muted_hint'):
            win._search_muted_hint.config(fg=theme.get("muted_fg", "gray"))
        if hasattr(win, '_search_status'):
            win._search_status.config(fg=getattr(win._search_status, '_last_fg', theme.get("ok_fg", "green")))

        win.update_idletasks()
    except Exception:
        pass


def show_mod_detail(parent, jar_path, theme, tags_hint=None, tags_online=False, env=None):
    """显示模组详细信息窗口（独立函数），带联网搜索模组/download链接功能。

    tags_hint / tags_online：放大查看窗口把扫描时拿到的分类传进来
    （tags_online=True 表示是 Modrinth 的真实分类，不是关键词推测）。
    env：源实例的环境探测结果（{"mc","loader","src"}，见 core.scanner），
    联网搜索拿它过滤候选池；没有就不过滤。
    """
    env = dict(env or {})
    info = get_full_mod_metadata(jar_path)
    # 单实例：同一模组的详情窗口已打开则聚焦，避免双击连点重复弹窗
    win_title = trp("模组详情 - {0}", os.path.basename(jar_path))
    for w in getattr(parent, '_mod_detail_windows', []):
        try:
            if w.winfo_exists() and w.title() == win_title:
                focus_window(w)        # 已有就置顶（lift 在前台锁下常常只是闪一下）
                return
        except Exception:
            pass
    win = tk.Toplevel(parent)
    win.title(win_title)
    win.minsize(700, 540)
    win.transient(parent)
    win.withdraw()  # 先隐藏，等构建完再居中显示，避免"闪现-居中"闪动
    set_window_icon(win)
    _configure_mod_detail_styles(theme)
    fail = theme.get("fail_fg", "red")
    ok = theme.get("ok_fg", "green")

    muted = theme.get("muted_fg", "gray")
    win._detail_muted = []
    win._detail_chips = []

    # ---- 头部：图标 + 名称 + 徽章（以前是整块等宽文本，看着像日志） ----
    head = tk.Frame(win)
    head.pack(fill="x", padx=16, pady=(14, 2))

    cn, en = split_cn_name(os.path.basename(jar_path))
    title = cn or info["name"] or info["modid"] or "未知"

    icon_lbl = tk.Label(head)
    icon_lbl.pack(side="left", padx=(0, 14), anchor="n")
    _icon_photo = _detail_icon_photo(jar_path)
    if _icon_photo is not None:
        icon_lbl.config(image=_icon_photo)
        icon_lbl._photo_ref = _icon_photo          # 留引用，否则被回收成空白

    box = tk.Frame(head)
    box.pack(side="left", fill="both", expand=True)
    tk.Label(box, text=title, font=("微软雅黑", 14, "bold"),
             anchor="w", justify="left").pack(fill="x")
    sub_txt = os.path.basename(jar_path)
    if info["name"] and info["name"] != title and info["name"] not in sub_txt:
        sub_txt = f"{info['name']}  ·  {sub_txt}"
    sub_lbl = tk.Label(box, text=sub_txt, font=("微软雅黑", 9), anchor="w",
                       justify="left", fg=theme.get("data_fg") or muted)
    # 副标题是"文件名"这种数据，用数据色；它自带 _data_key，切主题会自动重刷，
    # 所以不能放进 _detail_muted（那里统一刷成灰的）
    sub_lbl._data_key = "data_fg"
    sub_lbl.pack(fill="x", pady=(3, 6))
    _wrap_label(sub_lbl, box, pad=24)

    # 徽章行：版本 / 类型 / 运行环境 / 分类（分类是关键词猜的，必须写明）
    chips_row = tk.Frame(box)
    chips_row.pack(fill="x")
    chip_specs = []
    if info["version"] and info["version"] != "未知":
        chip_specs.append(("version", info["version"]))
    if info["mod_type"] and info["mod_type"] != "未知":
        chip_specs.append(("type", info["mod_type"]))
    if info.get("env"):
        chip_specs.append(("env", info["env"]))
    tags = []
    tags_from_web = False
    if tags_online and tags_hint:
        # 加载器/运行环境已经在上面当徽章了，别在这里重复一遍
        skip = {str(info.get("mod_type") or ""), str(info.get("env") or "")}
        tags = [t for t in tags_hint if t and t not in skip][:4]
        tags_from_web = bool(tags)
    if not tags:
        try:
            tags = guess_tags(info["description"], info["name"], info["modid"])
        except Exception:
            tags = []
    for t in tags:
        chip_specs.append(("tag", t))
    for kind, text_c in chip_specs:
        bg_c, fg_c = _chip_colors(kind, text_c, theme)
        chip = tk.Label(chips_row, text=text_c, bg=bg_c, fg=fg_c, padx=8, pady=1,
                        font=("微软雅黑", 9, "bold"), bd=0)
        chip._keep_colors = True
        chip.pack(side="left", padx=(0, 5))
        win._detail_chips.append((chip, kind, text_c))
    if tags:
        note = tk.Label(chips_row,
                        text=(trp("（分类来自 Modrinth）") if tags_from_web
                              else trp("（分类为关键词推测）")),
                        fg=muted, font=("微软雅黑", 8))
        note._keep_fg = True
        note.pack(side="left", padx=(4, 0))
        win._detail_muted.append(note)

    # ---- 字段区：标签右对齐、值左对齐（比"冒号拼一行"好扫读） ----
    # 值是"数据"，各按类型上色：作者/Mod ID/依赖都是标识符，用 data_id_fg；
    # 空值显示"无"时压成灰，免得看着像有内容。
    grid = tk.Frame(win)
    grid.pack(fill="x", padx=22, pady=(10, 4))
    grid.columnconfigure(1, weight=1)
    fields = ((trp("作者"), info["authors"]), (trp("依赖"), info["dependencies"]),
              ("Mod ID", info["modid"]))
    for r, (k, v) in enumerate(fields):
        kl = tk.Label(grid, text=k, font=("微软雅黑", 9), anchor="ne", fg=muted)
        kl._keep_fg = True
        kl.grid(row=r, column=0, sticky="ne", padx=(0, 12), pady=2)
        has_val = bool(str(v or "").strip()) and str(v).strip() not in ("无", "未知")
        vl = tk.Label(grid, text=(v or "无"), font=("微软雅黑", 9), anchor="w",
                      justify="left",
                      fg=(theme.get("data_id_fg") if has_val else muted))
        vl._data_key = "data_id_fg" if has_val else "muted_fg"
        vl.grid(row=r, column=1, sticky="w", pady=2)
        win._detail_muted.append(kl)
        _wrap_label(vl, grid, pad=110)

    # ---- 描述：单独一块面板，可平滑滚动（不是整个窗口一大坨文本） ----
    desc_box = tk.Frame(win)
    desc_box.pack(fill="x", padx=22, pady=(10, 2))
    dl = tk.Label(desc_box, text="📝 描述", font=("微软雅黑", 9, "bold"), anchor="w")
    dl.pack(fill="x", pady=(0, 4))
    desc = str(info["description"] or "无").strip() or "无"
    height = max(3, min(6, 1 + len(desc) // 68))
    desc_txt = tk.Text(desc_box, height=height, wrap="word", relief="flat", bd=0,
                       padx=10, pady=8, font=("微软雅黑", 9),
                       highlightthickness=0, cursor="arrow")
    desc_txt.pack(fill="x")
    # 描述面板一般就几行，滚一格 3 行会"一滑到底"；这里一格只走约一行
    SmoothScroller.for_text(desc_txt, px_per_notch=22)
    desc_txt.insert(tk.END, desc)
    desc_txt.config(state=tk.DISABLED)

    def _fit_desc(event=None):
        """按真实换行行数调高度：估的字符数（中文/英文宽度差一倍）经常差一行。"""
        try:
            n = desc_txt.count("1.0", "end", "displaylines")
            n = n[0] if isinstance(n, (tuple, list)) else n
            if n:
                want = max(2, min(8, int(n)))
                if int(desc_txt.cget("height")) != want:
                    desc_txt.config(height=want)
        except Exception:
            pass
    desc_txt.bind("<Configure>", _fit_desc, add="+")
    win._detail_desc = desc_txt

    # ---- 文件操作行：定位 / 复制（详情窗口最常见的三个后续动作） ----
    ops = tk.Frame(win)
    ops.pack(fill="x", padx=22, pady=(6, 0))
    ops_hint = tk.Label(ops, text="", font=("微软雅黑", 8), anchor="w", fg=muted)
    ops_hint._keep_fg = True
    win._detail_muted.append(ops_hint)

    def _flash(msg, color=None):
        try:
            ops_hint.config(text=msg, fg=color or muted)
        except Exception:
            pass

    def reveal_file():
        # 优先 explorer /select,（会把文件本身高亮出来），失败再退回直接打开目录
        try:
            subprocess.Popen(['explorer', '/select,', str(jar_path)])
        except Exception:
            try:
                os.startfile(os.path.dirname(jar_path))
            except Exception as e:
                _flash(trp("打开失败：{0}", e), fail)
                return
        _flash(trp("已在资源管理器中定位该文件。"), ok)

    def copy_text(value, what):
        value = str(value or "").strip()
        if not value or value in ("未知", "无"):
            _flash(trp("没有可复制的{0}。", trp(what)), fail)
            return
        try:
            win.clipboard_clear()
            win.clipboard_append(value)
            _flash(trp("已复制{0}：{1}", trp(what), value), ok)
        except Exception as e:
            _flash(trp("复制失败：{0}", e), fail)

    create_gradient_button(ops, "📂 打开所在文件夹", reveal_file,
                           colors=("#607d8b", "#90a4ae"), width=150, height=28,
                           font=("微软雅黑", 9, "bold")).pack(side="left", padx=(0, 6))
    create_gradient_button(ops, "📋 复制 Mod ID", lambda: copy_text(info["modid"], "Mod ID"),
                           colors=("#607d8b", "#90a4ae"), width=132, height=28,
                           font=("微软雅黑", 9, "bold")).pack(side="left", padx=6)
    create_gradient_button(ops, "📋 复制文件名",
                           lambda: copy_text(os.path.basename(jar_path), "文件名"),
                           colors=("#607d8b", "#90a4ae"), width=132, height=28,
                           font=("微软雅黑", 9, "bold")).pack(side="left", padx=6)
    ops_hint.pack(side="left", padx=(10, 0))

    # ---- 联网搜索区 ----
    search_frame = tk.LabelFrame(win, text="🔍 联网搜索模组（Modrinth + CurseForge）",
                                 padx=5, pady=5)
    search_frame.pack(fill="both", expand=True, padx=10, pady=5)

    top = tk.Frame(search_frame)
    top.pack(fill="x", pady=(2, 4))
    tk.Label(top, text="搜索词:").pack(side="left")
    search_var = tk.StringVar(value=info["name"] or info["modid"] or "")
    search_entry = RoundedEntry(top, theme, textvariable=search_var, chars=44,
                                height=28)
    search_entry.pack(side="left", padx=5)
    search_btn = create_gradient_button(top, "🔍 联网搜索", None,
                                        colors=("#00bcd4", "#26c6da"),
                                        width=104, height=28,
                                        font=("微软雅黑", 9, "bold"))
    search_btn.pack(side="left", padx=5)
    muted_hint = tk.Label(top, text="（自动置顶最匹配项）",
                          fg=theme.get("muted_fg", "gray"))
    muted_hint.pack(side="left", padx=8)
    win._search_muted_hint = muted_hint

    status_lbl = tk.Label(search_frame, text="可修改搜索词后回车或点击“联网搜索”。", anchor="w", fg=ok)
    status_lbl._last_fg = ok  # 记录当前状态色，主题刷新时按此恢复（避免被重点名地改成黑色）
    status_lbl.pack(fill="x", pady=(0, 2))
    win._search_status = status_lbl

    # ---- 只看：版本 / 加载器（默认填探测到的，可改可清空） ----
    filt = tk.Frame(search_frame)
    filt.pack(fill="x", pady=(0, 3))
    tk.Label(filt, text="只看:").pack(side="left")
    mc_var = tk.StringVar(value=str(env.get("mc") or ""))
    loader_var = tk.StringVar(value=str(env.get("loader") or ""))
    mc_box = ttk.Combobox(filt, textvariable=mc_var, width=11, style="Detail.TCombobox",
                          values=("", "1.21.4", "1.21.1", "1.20.6", "1.20.1",
                                  "1.19.2", "1.18.2", "1.16.5"))
    mc_box.pack(side="left", padx=(3, 6))
    loader_box = ttk.Combobox(filt, textvariable=loader_var, width=10, state="readonly",
                              style="Detail.TCombobox",
                              values=("", "fabric", "forge", "neoforge", "quilt"))
    loader_box.pack(side="left", padx=(0, 6))
    if env.get("mc") or env.get("loader"):
        _env_hint = trp("自动识别自 {0}", (env.get("src") or trp("实例")))
    else:
        _env_hint = trp("没认出你的实例版本，可手动选")
    tk.Label(filt, text=_env_hint, fg=muted).pack(side="left")
    win._search_filter_widgets = (mc_box, loader_box)

    def _filters():
        """当前过滤条件 (MC 版本, 加载器)；空串 = 不过滤。"""
        mc = mc_var.get().strip()
        return ("" if mc in ("", "不限") else mc), loader_var.get().strip()

    columns = ("name", "source", "author", "downloads", "version", "slug")
    # 结果表格放进独立子框并撑满，避免下方"操作行"被横向挤掉
    tree_frame = tk.Frame(search_frame)
    tree_frame.pack(fill="both", expand=True, pady=2)
    tree = ttk.Treeview(tree_frame, columns=columns, show="headings", height=7,
                        style="Detail.Treeview")
    tree.configure(selectmode="none")  # 用自定义绿色选中标签，避免 ttk 灰色选中盖掉颜色
    for col, txt, wd, anc in (("name", "📄 名称", 215, "w"),
                              ("source", "🏷️ 来源", 95, "w"),
                              ("author", "👤 作者", 100, "w"),
                              ("downloads", "⬇️ 下载量", 80, "e"),
                              ("version", "🔖 最新版本", 145, "w"),
                              ("slug", "🆔 项目ID", 105, "w")):
        tree.heading(col, text=txt)
        tree.column(col, width=wd, anchor=anc)
    # 选中态要**最显眼**：用户点中的那行必须压过"最相似（蓝）/可更新（黄）"的底色。
    # 深色主题下主题给的 sel_bg 偏暗，蓝色反而更抢眼（用户反馈"第一列最显眼"），
    # 所以这里用固定亮绿 + 深色字 + **加粗**，三重区分。
    tree.tag_configure("sel", background="#43a047", foreground="#ffffff",
                       font=("微软雅黑", 9, "bold"))
    tree.tag_configure("match", background=theme.get("highlight_bg", "#cce5ff"),
                       foreground=theme.get("highlight_fg", "#000000"))
    tree.tag_configure("update", background=theme.get("warn_bg", "#ffeaa7"),
                       foreground=theme.get("warn_fg", "#000000"))
    tree.tag_configure("odd", background=theme.get("neutral_bg", "#f8f9fa"),
                       foreground=theme.get("neutral_fg", "#000000"))
    # 鼠标划过的行：给个浅底，让人知道"这行是能点的"
    tree.tag_configure("hover", background=theme.get("hover_bg", "#e9eef5"),
                       foreground=theme.get("hover_fg", "#000000"))
    vsb = ttk.Scrollbar(tree_frame, orient="vertical", command=tree.yview,
                        style="Detail.Vertical.TScrollbar")
    tree.configure(yscrollcommand=vsb.set)
    SmoothScroller.for_rows(tree, max(8, int(ttk.Style().lookup("Treeview", "rowheight") or 20)))
    tree.pack(side="left", fill="both", expand=True, padx=5)
    vsb.pack(side="right", fill="y")

    def on_double_click(event):
        """双击某行 -> 打开该项目主页；双击落在空白处/表头则忽略，避免误开上一选中行。"""
        try:
            row = tree.identify_row(event.y)
            if not row:
                return
            # 确保被双击的目标行已选中（两次单击通常已选中，这里兜底）
            current_sel[0] = row
            for iid in tree.get_children():
                if iid == row:
                    tree.item(iid, tags=("sel",))
                else:
                    bt = base_tag.get(iid, "")
                    tree.item(iid, tags=(bt,) if bt else ())
        except Exception:
            return
        open_project_page()

    tree.bind("<Double-1>", on_double_click)
    tree.bind("<ButtonRelease-1>", lambda e: on_row_click(e))
    tree.bind("<Motion>", lambda e: on_row_motion(e))
    tree.bind("<Leave>", lambda e: on_row_leave(e))
    win._search_tree = tree

    act = tk.Frame(search_frame)
    act.pack(fill="x", pady=3)
    # 本地版本用徽章样式（和顶部那排一致），比一行灰字好认
    _vbg, _vfg = _chip_colors("version", info["version"], theme)
    local_lbl = tk.Label(act, text=trp("本地版本 {0}", info['version']), bg=_vbg, fg=_vfg,
                         padx=8, pady=1, font=("微软雅黑", 9, "bold"), bd=0)
    local_lbl._keep_colors = True
    local_lbl.pack(side="left", padx=5)
    win._detail_chips.append((local_lbl, "version", info["version"]))
    copy_proj_btn = create_gradient_button(act, "🔗 复制项目链接", None,
                                           colors=("#607d8b", "#90a4ae"),
                                           width=120, height=28,
                                           font=("微软雅黑", 9, "bold"))
    copy_link_btn = create_gradient_button(act, "📋 复制下载链接", None,
                                           colors=("#607d8b", "#90a4ae"),
                                           width=120, height=28,
                                           font=("微软雅黑", 9, "bold"))
    open_btn = create_gradient_button(act, "🌐 打开下载页", None,
                                      colors=("#607d8b", "#90a4ae"),
                                      width=112, height=28,
                                      font=("微软雅黑", 9, "bold"))
    open_btn.pack(side="right", padx=4)
    copy_link_btn.pack(side="right", padx=4)
    copy_proj_btn.pack(side="right", padx=4)
    pack_scene(act, "observatory")

    create_gradient_button(win, "✕ 关闭", win.destroy,
                           colors=("#e53935", "#c62828"),
                           width=72, height=30, font=("微软雅黑", 9, "bold")).pack(pady=8)

    # ---- 状态与线程安全更新（队列 + 轮询） ----
    msg_queue = queue.Queue()
    search_state = {"running": False}
    widen_state = {"tried": False, "note": ""}   # 自动放宽过滤：一次搜索只放宽一次
    result_items = {}
    base_tag = {}  # iid -> 基础标签（match/update/odd/''），供取消选中时恢复

    def set_status(msg, color=ok):
        status_lbl._last_fg = color
        status_lbl.config(text=msg, fg=color)

    def _set_search_btn(running):
        """联网搜索中：按钮变灰禁用并显示状态提示；完成后恢复原样。"""
        if running:
            # 用醒目的橙色 + ⟳，不要灰 —— 灰色看着像"不可用"，反而注意不到"正在搜"
            search_btn.set_text("⟳ 搜索中…")
            search_btn.set_gradient("#ff9800", "#ffc107")
            search_btn.state(tk.DISABLED)
        else:
            search_btn.set_text("🔍 联网搜索")
            search_btn.set_gradient(*search_btn._base_colors, *search_btn._base_hover)
            search_btn.state(tk.NORMAL)

    def selected():
        # 用自己维护的当前选中行，避免 ttk 灰色选中态盖掉颜色
        iid = current_sel[0]
        return result_items.get(iid) if iid else None

    def on_row_click(event):
        """点击结果行 -> 该行单独标绿色选中标签；**再点一次同一行 = 取消选中**。"""
        try:
            row = tree.identify_row(event.y)
            if not row:
                return
            if current_sel[0] == row:
                # 第二次点同一行：取消选中，所有行恢复本来颜色
                current_sel[0] = None
                for iid in tree.get_children():
                    bt = base_tag.get(iid, "")
                    tree.item(iid, tags=(bt,) if bt else ())
                return
            current_sel[0] = row
            for iid in tree.get_children():
                if iid == row:
                    tree.item(iid, tags=("sel",))
                else:
                    bt = base_tag.get(iid, "")
                    tree.item(iid, tags=(bt,) if bt else ())
        except Exception:
            pass

    current_sel = [None]
    hover_iid = [None]

    def _row_base(iid):
        """这一行"本来的"标签：选中态优先，否则是它的基础标签（最相似/可更新/斑马纹）。"""
        if current_sel[0] == iid:
            return "sel"
        return base_tag.get(iid, "")

    def _restore_row(iid):
        bt = _row_base(iid)
        tree.item(iid, tags=(bt,) if bt else ())

    def on_row_motion(event):
        """鼠标划过哪一行就亮哪一行（选中行保持绿色选中，不被悬停色盖掉）。"""
        try:
            iid = tree.identify_row(event.y)
        except Exception:
            return
        if iid == hover_iid[0]:
            return
        old = hover_iid[0]
        hover_iid[0] = iid
        if old and tree.exists(old):
            _restore_row(old)
        if iid and current_sel[0] != iid:
            tree.item(iid, tags=("hover",))

    def on_row_leave(_event):
        old = hover_iid[0]
        hover_iid[0] = None
        if old and tree.exists(old):
            _restore_row(old)

    def _norm(s):
        """归一化：小写、去括号内容、非字母数字合并为空格，便于相似度比较。"""
        s = (str(s) or "").lower().strip()
        s = re.sub(r"[\(\[].*?[\)\]]", " ", s)
        s = re.sub(r"[^a-z0-9]+", " ", s)
        return s.strip()

    def match_score(r):
        """给候选打分：精确 slug==本地 modid/名称 最高；否则用文本相似度衡量"最相似"。"""
        modid = _norm(info.get("modid"))
        name = _norm(info.get("name"))
        slug = _norm(r.get("slug"))
        title = _norm(r.get("title"))
        if modid and slug == modid:
            return 100
        if name and slug == name:
            return 90

        def ratio(a, b):
            if not a or not b:
                return 0.0
            return difflib.SequenceMatcher(None, a, b).ratio()

        best = 0.0
        if modid:
            best = max(best, ratio(slug, modid), ratio(title, modid))
        if name:
            best = max(best, ratio(slug, name), ratio(title, name))
        # 相似度(0~1)映射为 0~70 分；分数最高者即"最相似"
        return int(best * 70)

    def show_results(results):
        search_state["running"] = False
        _set_search_btn(False)
        mc_now, _loader_now = _filters()
        # 带着版本过滤一条都没搜到：自动放宽版本再搜一次（和 Qt 版同一套行为）。
        # 探测出来的版本偶尔会错 —— 整合包自己的版本号就可能长得像 MC 版本。
        if not results and mc_now and not widen_state["tried"]:
            widen_state["tried"] = True
            widen_state["note"] = trp("按 {0} 没搜到东西 —— 可能是版本认错了，"
                                      "已自动放宽版本再搜一次。", mc_now)
            mc_var.set("")
            do_search()
            return
        备注 = widen_state["note"]
        widen_state["note"] = ""
        for iid in tree.get_children():
            tree.delete(iid)
        result_items.clear()
        if not results:
            set_status(("%s " % 备注 if 备注 else "")
                       + trp("没有找到相关模组，换个关键词试试。"), fail)
            return
        # 按相似度打分排序，分数最高者置顶并标绿（"最相似"）
        scored = [(match_score(r), i, r) for i, r in enumerate(results)]
        scored.sort(key=lambda t: (-t[0], t[1]))
        best = scored[0][0] if scored else 0
        MIN = 20  # 相似度阈值：达到才标记为"最相似"
        # 每个来源各标一条：Modrinth 命中的同时，CurseForge 里同名那个也能拿到 ★。
        # 只标全局第一名的话，另一平台的同款项目永远是普通行。
        各源最优 = {}
        for pos, (score, _i, r) in enumerate(scored):
            if score >= MIN:
                各源最优.setdefault(str(r.get("source") or "modrinth"), pos)
        标记位 = set(各源最优.values())
        for pos, (score, orig_i, r) in enumerate(scored):
            iid = str(pos)
            is_match = pos in 标记位
            tag = "match" if is_match else ("odd" if pos % 2 else "")
            title = ("★ " + r["title"]) if is_match else r["title"]
            # 来源列：Tk 的 Treeview **没法给单格上色**（tag 是整行生效），
            # 所以用品牌色方块 emoji 打头，一眼能分辨，又不干扰"最相似/可更新"的行底色。
            来源 = "🟧 CurseForge" if r.get("source") == "curseforge" else "🟩 Modrinth"
            tree.insert("", "end", iid=iid, values=(
                title, 来源, r["author"], format_downloads(r["downloads"]),
                "获取中…", r.get("slug", "")), tags=(tag,) if tag else ())
            base_tag[iid] = tag
            result_items[iid] = r
        # 过滤条件**在主线程读好**再传进线程：mc_var/loader_var 是 Tk 变量，
        # 子线程里 .get() 会抛 "main thread is not in main loop"（迁移那边早就踩过，
        # 见 main_window._run_migration_thread 的注释）。
        过滤 = _filters()
        # 后台并发拉取各候选最新版本（使用排序后位置，与 iid 一致）
        for pos, (score, orig_i, r) in enumerate(scored):
            pid = r.get("project_id")
            threading.Thread(target=lambda pid=pid, i=pos, f=过滤,
                             src=r.get("source"), sl=r.get("slug", ""), wu=r.get("project_url", ""):
                             _fetch_version_for(pid, i, f, src, sl, wu), daemon=True).start()
        extra = (trp("★为各平台各自最相似的那条。") if best >= MIN
                 else trp("未找到相似度足够的候选。"))
        # 按来源计数：这样"看不到 CurseForge"时能立刻分清是**没查**还是**查了 0 条**
        # （前者会伴随"部分来源没查成"的提示，后者这里就是 0 条）。
        _计数 = {"curseforge": 0, "modrinth": 0}
        for _r in results:
            _k = _r.get("source") or "modrinth"
            if _k in _计数:
                _计数[_k] += 1
        _分源 = trp("🟧 CurseForge {0} 条 · 🟩 Modrinth {1} 条 ｜ ",
                    _计数["curseforge"], _计数["modrinth"])
        set_status(("%s " % 备注 if 备注 else "")
                   + _分源
                   + trp("找到 {0} 个结果。{1} 版本/下载链接加载中…（🔵蓝=最相似, 🟡黄=可更新）",
                         len(results), extra), ok)
        # 后台并发拉取各候选的最新版本，逐行填充
        for i, r in enumerate(results):
            pid = r.get("project_id")
            threading.Thread(target=lambda pid=pid, i=i, f=过滤,
                             src=r.get("source"), sl=r.get("slug", ""), wu=r.get("project_url", ""):
                             _fetch_version_for(pid, i, f, src, sl, wu), daemon=True).start()

    def _fetch_version_for(pid, i, 过滤=None, 来源=None, slug="", website=""):
        mc, loader = 过滤 if 过滤 is not None else ("", "")
        # **按来源分发**：CurseForge 的 project_id 只能用它自己的 /mods/{id}/files 取，
        # 拿 Modrinth 的接口去查必然 404 → 结果就是"最新版本全部获取失败"（真踩过）。
        try:
            if 来源 == "curseforge":
                d = fetch_project_latest_curseforge(pid, mc_version=mc, loader=loader,
                                                    slug=slug, website=website)
            else:
                d = fetch_project_latest(pid, mc_version=mc, loader=loader)
        except Exception:
            d = {"latest_version": "", "download_url": "", "status": "error"}
        msg_queue.put(("version", (i, d["latest_version"], d["download_url"],
                                   d.get("status", "ok"))))

    def _apply_version(i, vnum, url, status="ok"):
        iid = str(i)
        if iid not in result_items:
            return
        result_items[iid]["latest_version"] = vnum
        result_items[iid]["download_url"] = url
        # 从 base_tag 反推是不是"最相似"，**不能看当前标签**：鼠标正停在这一行时
        # 它的标签是 "hover"，照当前标签判断会把 ★ 最相似那行的蓝底判丢。
        is_match = base_tag.get(iid, "") == "match"
        local_ver = str(info.get("version") or "")
        if status == "no_match":
            mc, loader = _filters()
            只看 = " · ".join(x for x in (mc, loader) if x)
            disp = trp("无 {0} 的版本", 只看) if 只看 else trp("没有可用版本")
            updatable = False
        elif status == "error":
            disp, updatable = "获取失败", False
        else:
            # 线上版本号带 MC 前缀/加载器后缀，先归一化再比大小
            # （直接比字符串的话永远不相等，每行都会标"可更新"）
            a = normalize_online_version(vnum)
            b = normalize_online_version(local_ver)
            cmp = compare_versions(a, b) if (a and b) else None
            updatable = (cmp == 1) if cmp is not None else (
                bool(vnum) and bool(local_ver) and a != b)
            disp = (vnum + " ⬆") if updatable else (vnum or "未知")
        tree.set(iid, "version", disp)
        # 若该行正被选中，保持绿色选中标签；否则按 最相似/可更新/斑马纹 恢复
        if current_sel[0] == iid:
            tree.item(iid, tags=("sel",))
        elif is_match:
            base_tag[iid] = "match"
            tree.item(iid, tags=("match",))
        elif updatable:
            base_tag[iid] = "update"
            tree.item(iid, tags=("update",))
        else:
            base_tag[iid] = "odd" if (i % 2) else ""
            bt = base_tag[iid]
            tree.item(iid, tags=(bt,) if bt else ())

    def show_error(msg):
        search_state["running"] = False
        _set_search_btn(False)
        set_status(f"❌ {msg}", fail)

    def show_warn(msg):
        """某个源没查到（没 Key / 限流）：只在状态行提示一句，结果照常展示。"""
        try:
            set_status(tr("⚠ 部分来源没查成：") + str(msg), fail)
        except Exception:
            pass

    def poll_queue():
        try:
            while True:
                kind, payload = msg_queue.get_nowait()
                if kind == "results":
                    show_results(payload)
                elif kind == "warn":
                    # 某个源失败了（没 Key / 限流 / 网络），但另一个源有结果 —— 只提示，
                    # 不打断结果展示（否则用户会以为整个搜索都失败了）
                    show_warn(payload)
                elif kind == "error":
                    show_error(payload)
                elif kind == "version":
                    i, vnum, url, status = payload
                    _apply_version(i, vnum, url, status)
        except queue.Empty:
            pass
        except Exception:
            pass
        win.after(120, poll_queue)

    def do_search():
        q = search_var.get().strip()
        if not q:
            set_status("请输入搜索词。", fail)
            return
        if search_state["running"]:
            return
        search_state["running"] = True
        widen_state["tried"] = False        # 这次搜索允许自动放宽一次
        _set_search_btn(True)
        # **立刻**给反馈：两个源是串行查的（Modrinth → CurseForge），慢的时候要几秒，
        # 而"搜索中"这句话原来只在结果回来时才出现 —— 用户会以为程序卡了。
        set_status("🔍 正在搜索…（Modrinth + CurseForge）", ok)
        try:
            win.update_idletasks()          # 把状态刷到屏幕上再开线程
        except Exception:
            pass

        # 过滤条件**在主线程读好**再传进线程：mc_var/loader_var 是 Tk 变量，
        # 子线程里 .get() 会抛 "main thread is not in main loop"。
        搜索过滤 = _filters()

        def worker():
            mc, loader = 搜索过滤
            results = []
            错误 = []
            # 先搜 Modrinth（不需要 Key，永远可用）
            try:
                results.extend(search_modrinth(q, limit=8, mc_version=mc, loader=loader))
            except Exception as e:
                错误.append(trp("Modrinth：{0}", e))
            # 再搜 CurseForge（只有配了 Key 才搜；没 Key 就静默跳过，不打扰用户）
            try:
                from utils import secrets
                if secrets.get_key():
                    from core.mod_search import search_curseforge
                    results.extend(search_curseforge(q, limit=8, mc_version=mc,
                                                     loader=loader))
                else:
                    错误.append(trp("CurseForge：没配置 API Key（可在设置里填）"))
            except Exception as e:
                错误.append(trp("CurseForge：{0}", e))
            if not results:
                msg_queue.put(("error", "；".join(错误) or trp("没搜到结果")))
                return
            # 两个源都有结果时，把两边的提示一起给出去（比如 CurseForge 因限流失败）
            if 错误:
                msg_queue.put(("warn", "；".join(错误)))
            msg_queue.put(("results", results))

        threading.Thread(target=worker, daemon=True).start()

    search_btn.set_command(do_search)

    def _on_filter_changed(_event=None):
        """改了只看条件就重搜（候选池不一样了）。"""
        if search_var.get().strip():
            do_search()

    mc_box.bind("<<ComboboxSelected>>", _on_filter_changed)
    mc_box.bind("<Return>", _on_filter_changed)
    loader_box.bind("<<ComboboxSelected>>", _on_filter_changed)

    def open_download():
        r = selected()
        if r and r.get("download_url"):
            webbrowser.open(r["download_url"])
        else:
            set_status(trp("请先选中一条结果（需要它带下载链接）。"), fail)

    def copy_download():
        r = selected()
        if r and r.get("download_url"):
            win.clipboard_clear()
            win.clipboard_append(r["download_url"])
            set_status(trp("已复制下载链接到剪贴板。"), ok)
        else:
            set_status(trp("请先选中一条结果（需要它带下载链接）。"), fail)

    def copy_project():
        r = selected()
        if r:
            win.clipboard_clear()
            win.clipboard_append(r["project_url"])
            set_status(trp("已复制项目链接到剪贴板。"), ok)
        else:
            set_status(trp("请先选中一条结果。"), fail)

    def open_project_page():
        r = selected()
        if r and r.get("project_url"):
            webbrowser.open(r["project_url"])
        else:
            set_status(trp("请先选中一条结果。"), fail)

    open_btn.set_command(open_download)
    copy_link_btn.set_command(copy_download)
    copy_proj_btn.set_command(copy_project)
    search_entry.bind("<Return>", lambda e: do_search())

    poll_queue()

    # 应用当前主题
    update_mod_detail_theme(win, theme)

    # 登记到父窗口，便于主题切换时实时同步
    if not hasattr(parent, '_mod_detail_windows'):
        parent._mod_detail_windows = []
    if win not in parent._mod_detail_windows:
        parent._mod_detail_windows.append(win)

    def _unregister(event):
        try:
            if win in parent._mod_detail_windows:
                parent._mod_detail_windows.remove(win)
        except Exception:
            pass

    win.bind("<Destroy>", _unregister)

    # 按内容自适应大小并居中显示
    try:
        win.withdraw()
        win.update_idletasks()
        w = min(win.winfo_reqwidth(), 940)
        h = min(win.winfo_reqheight(), 780)
        x = max(0, (win.winfo_screenwidth() // 2) - (w // 2))
        y = max(0, (win.winfo_screenheight() // 2) - (h // 2))
        win.geometry(f"{w}x{h}+{x}+{y}")
        win.deiconify()
        focus_window(win)
    except Exception:
        pass

    return win
