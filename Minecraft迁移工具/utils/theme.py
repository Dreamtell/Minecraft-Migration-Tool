"""主界面和弹窗共用的浅色、深色主题。"""

LIGHT_THEME = {
    "bg": "#f0f0f0",
    "fg": "#000000",
    "entry_bg": "#ffffff",
    "entry_fg": "#000000",
    "button_bg": "#e0e0e0",
    "button_fg": "#000000",
    "label_bg": "#f0f0f0",
    "label_fg": "#000000",
    "labelframe_bg": "#f0f0f0",
    "labelframe_fg": "#000000",
    "text_bg": "#ffffff",
    "text_fg": "#000000",
    "log_bg": "#ffffff",
    "log_fg": "#000000",
    "warning_bg": "#ffcccc",
    # 顶部红色警告条的字：原来纯红 #ff0000 压在粉底 #ffcccc 上只有 2.81，粗体 10 号也读着费劲；
    # #a31515 对粉底 5.52，仍然是明显的红
    "warning_fg": "#a31515",
    "bottom_bg": "#ffffff",
    "bottom_fg": "gray",
    "tooltip_bg": "#ffffe0",
    # ttk 样式颜色
    "ttk_bg": "#f0f0f0",
    "ttk_fg": "#000000",
    "ttk_select_bg": "#d0d0d0",
    "ttk_select_fg": "#000000",
    # 输入框/文本框里"选中文字"的底色：ttk_select_bg 是给 Treeview 那种整行选中用的，
    # 这里要的是浅底上的明显高亮（深色主题同理，不能用贴着自己的灰）
    "text_sel_bg": "#bcdcff",
    "text_sel_fg": "#0b2b45",
    "ttk_field_bg": "#ffffff",
    "ttk_progress_bg": "#4fc3f7",
    "ttk_trough_bg": "#e0e0e0",
    # 语义色（按钮/标签/徽章，跟随主题统一）
    "success_bg": "#d4edda", "success_fg": "#000000",
    "warn_bg": "#ffeaa7", "warn_fg": "#000000",
    "neutral_bg": "#f8f9fa", "neutral_fg": "#000000",
    "info_bg": "#d0f0f0", "info_fg": "#000000",
    "accent_bg": "#b3d9ff", "accent_fg": "#000000",
    "highlight_bg": "#cce5ff", "highlight_fg": "#000000",
    "lightgray_bg": "#d3d3d3",
    "danger_bg": "#ffc7c7", "danger_fg": "#8b0000",
    "edit_bg": "#ff9800", "edit_fg": "#000000",
    # warn_fg：路径"能用但建议改"那种警告（如含中文）的图标色，比 ok 重、比 fail 轻
    "ok_fg": "#2e7d32", "fail_fg": "#c62828",
    # muted_fg：说明/未选择/提示这类次要文字。原来 #808080 对 #f0f0f0 只有 3.47、对白底 3.95，
    # 够不上正文 4.5；#6b6b6b 是仍然"淡"的最浅一档（对 #f0f0f0 4.68、对白 5.33）
    "muted_fg": "#6b6b6b",
    "warn_fg": "#e65100",
    "badge_rollback_bg": "#ffdddd", "badge_normal_bg": "#ffffff",
    "sel_bg": "#66bb6a", "sel_fg": "#ffffff",
    "hover_bg": "#e9eef5", "hover_fg": "#000000",
    # 卡片/表格的"选中"样式（模仿 PCL2：浅蓝底 + 左侧蓝条 + 蓝标题）
    "card_sel_bg": "#d4e6f8", "card_sel_fg": "#0d3d63", "card_sel_bar": "#2f7fd1",
    # 开关（SwitchRow）打开时的底色：两种主题统一用这支亮蓝 ——
    # 浅色主题下原来用的是卡片选中那种深蓝 #2f7fd1，当开关看太沉了
    "switch_on": "#4da3f0",
    "hover_checked_bg": "#cde8cd", "hover_checked_fg": "#000000",
    "hover_missing_bg": "#ffd9d9", "hover_missing_fg": "#8b0000",
    "hover_new_bg": "#fff2c4", "hover_new_fg": "#000000",
    # 日志分类色（执行日志/日志放大查看，跟随主题）。
    # 重新按 WCAG AA（正文 4.5:1）核对过，原值里 INFO/WARNING/ERROR 在白底上只有
    # 3.79~3.95，勉强达到大字号的 3:1、够不上正文 4.5:1；ERROR 还要在 danger_bg
    # 的浅红底（#ffc7c7）上过关，原值只有 3.81。下面的值色相不变，只压暗，
    # 对比度：INFO 5.10 / WARNING 4.88 / ERROR 对白 6.90、对 danger_bg 4.68。
    # SUCCESS / SIMULATE 原来已经 >5，没动。
    "log_info_fg": "#6e6e6e", "log_warning_fg": "#c74600",
    "log_error_fg": "#ad2323", "log_success_fg": "#2e7d32",
    "log_simulate_fg": "#1565c0",
    # INFO 行的子类色（ui/log_kinds.py）：阶段(青) / 统计(紫) / 提示(沙) / 操作反馈(粉)。
    # 对白底的对比度：阶段 5.3 / 统计 9.4 / 提示 6.3 / 操作 7.0，都过 WCAG AA；
    # 和灰、和其它级别色的感知色差（CIE ΔE）都 ≥ 30：之前提示用青灰 #546e7a，
    # 离 INFO 灰只有 ΔE≈11，肉眼就是灰的，等于没上色。
    "log_phase_fg": "#00796b", "log_stat_fg": "#6a1b9a",
    "log_note_fg": "#7a5c00", "log_action_fg": "#ad1457",
    # "数据"文本配色：界面上一眼分得清"哪个是数据、哪个是说明"
    #   data_fg     路径、文件名、存档名这类主体数据
    #   data_num_fg 数量、条数、大小这类数字
    #   data_id_fg  Mod ID、版本、世界名这类标识符（绿色）
    "data_fg": "#1565c0", "data_num_fg": "#6a1b9a", "data_id_fg": "#2e7d32",
    # 清单页签上的条数：数字用醒目的绿；选中的药丸是深蓝底，
    # 数字换成更亮的一档绿，否则绿字压在蓝底上糊成一团
    "tab_num_fg": "#2e7d32", "tab_num_sel_fg": "#d7ffd9"
}

DARK_THEME = {
    "bg": "#2e2e2e",
    "fg": "#ffffff",
    "entry_bg": "#3e3e3e",
    "entry_fg": "#ffffff",
    "button_bg": "#4e4e4e",
    "button_fg": "#ffffff",
    "label_bg": "#2e2e2e",
    "label_fg": "#ffffff",
    "labelframe_bg": "#2e2e2e",
    "labelframe_fg": "#ffffff",
    "text_bg": "#3e3e3e",
    "text_fg": "#ffffff",
    "log_bg": "#1e1e1e",
    "log_fg": "#ffffff",
    "warning_bg": "#553333",
    "warning_fg": "#ff8888",
    "bottom_bg": "#2e2e2e",
    "bottom_fg": "#aaaaaa",
    "tooltip_bg": "#3e3e3e",
    # ttk 样式颜色
    "ttk_bg": "#2e2e2e",
    "ttk_fg": "#ffffff",
    "ttk_select_bg": "#3a3a3a",
    "ttk_select_fg": "#ffffff",
    "text_sel_bg": "#2f5f96",
    "text_sel_fg": "#ffffff",
    "ttk_field_bg": "#3e3e3e",
    "ttk_progress_bg": "#4fc3f7",
    "ttk_trough_bg": "#3a3a3a",
    # 语义色（按钮/标签/徽章，跟随主题统一）
    "success_bg": "#2d4a2d", "success_fg": "#ffffff",
    "warn_bg": "#4a3d2d", "warn_fg": "#ffffff",
    "neutral_bg": "#3a3a3a", "neutral_fg": "#ffffff",
    "info_bg": "#2d3d4a", "info_fg": "#ffffff",
    "accent_bg": "#3a4a5a", "accent_fg": "#ffffff",
    "highlight_bg": "#4a6a8a", "highlight_fg": "#ffffff",
    "lightgray_bg": "#4e4e4e",
    "danger_bg": "#5a2d2d", "danger_fg": "#ffb3b3",
    "edit_bg": "#ff9800", "edit_fg": "#000000",
    "ok_fg": "#7ee787", "fail_fg": "#ff6b6b", "muted_fg": "#aaaaaa",
    "warn_fg": "#ffb74d",
    "badge_rollback_bg": "#5a2d2d", "badge_normal_bg": "#3a3a3a",
    "sel_bg": "#2e7d32", "sel_fg": "#ffffff",
    "hover_bg": "#3a3e44", "hover_fg": "#ffffff",
    # 卡片/表格的"选中"样式（深色版：暗蓝底 + 亮蓝条 + 亮蓝标题）
    "card_sel_bg": "#2b3b4d", "card_sel_fg": "#cfe8ff", "card_sel_bar": "#4da3f0",
    # 开关打开时的底色（与浅色主题同一支亮蓝，见浅色主题里的说明）
    "switch_on": "#4da3f0",
    "hover_checked_bg": "#3a5a3a", "hover_checked_fg": "#ffffff",
    "hover_missing_bg": "#5a3a3a", "hover_missing_fg": "#ffb3b3",
    "hover_new_bg": "#5a4a3a", "hover_new_fg": "#ffffff",
    # 日志分类色（执行日志/日志放大查看，跟随主题，深色用更亮的前景色）
    # 同上核对：深色主题大多本来就够（INFO/WARNING/SUCCESS/SIMULATE 对深底 >6），
    # 只有 ERROR 在 danger_bg（深红 #5a2d2d）上差一点（原 4.09，不到 4.5），调亮一档。
    "log_info_fg": "#9e9e9e", "log_warning_fg": "#ffb74d",
    "log_error_fg": "#ff8a8a", "log_success_fg": "#7ee787",
    "log_simulate_fg": "#64b5f6",
    # INFO 行的子类色（同上，深色用亮一档）。对 #1e1e1e 的对比度：
    # 阶段 9.0 / 统计 8.6 / 提示 9.7 / 操作 8.4；和灰、其它级别色的 ΔE ≥ 30
    "log_phase_fg": "#5ad1c6", "log_stat_fg": "#d2a8ff",
    "log_note_fg": "#d8c48a", "log_action_fg": "#f0a1c8",
    # "数据"文本配色（深色主题用亮一档的同类色）
    "data_fg": "#79b8ff", "data_num_fg": "#d2a8ff", "data_id_fg": "#7ee787",
    # 清单页签条数（深色主题本身底就暗，选中时的亮绿不用再拔那么高）
    "tab_num_fg": "#7ee787", "tab_num_sel_fg": "#c8f7c5"
}
