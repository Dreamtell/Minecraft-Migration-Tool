"""Qt 配置键的写入边界，配合 tools/test_config_schema.py 逐项检查。

主窗口仅回写自己管理的键；独立保存的值、已退役开关和未知字段保留磁盘原值。
新增设置需在对应键组登记，并在窗口保存或应用设置的路径上更新。
"""

# Qt 的 `save_config` 里 `config.update({...})` 直接写下的键（从控件现读的那批）。
QT_RENDERED_KEYS = frozenset({
    "source",
    "target",
    "world",
    "dry_run",
    "overwrite",
    "extra_conflict",
    "mod_list",
    "config_list",
    "extra_list",
    "list_tab",
    "edit_enabled",
    "blank_exit_edit",
    "sfx_on",
    "sfx_hover",
    "sfx_press",
})

# Qt 通过 `self.config[key] = ...` 在运行时改动、由 `save_config` 落盘的键。
# 它们不来自控件现读，而是以内存里的值为准。
QT_MEMORY_KEYS = frozenset({
    "theme",
    "theme_accent",
    "splash",
    "confirm_migrate",
    "start_countdown",
    "start_btn_feel",
    "fx_level",
    "ui_gpu",
    "language",
    "close_action",
    "msg_click_outside_close",
    "silent_background",
    "buttons_hidden",
    "button_order",
    "rename_migrated_mods",
    "rename_marker",
    "online_tags",
    "rollback_parts",
    # 回滚对话框的「记住我的选择」：ui/qt_main/history.py:149 直接写
    # window.config，在 Qt 侧的唯一落盘时机就是 save_config。
    "rollback_parts_remember",
    "card_matching",
    "history_limit",
    "net_float_on",
    "net_float_size",
    "net_float_dock",
    "net_float_shadow",
    "float_edge_fx",
    "pack_warning_collapsed",
    "toast_on",
    "scroll_speed",
})

# Qt 这一侧允许写的键 = 控件现读 + 内存改动。
QT_WRITE_KEYS = QT_RENDERED_KEYS | QT_MEMORY_KEYS

# 浮标位置和主窗口背景在操作时独立落盘，不能被启动快照回写。
DIRECT_WRITE_KEYS = frozenset({"net_float_x", "net_float_y", "main_bg_image", "main_bg_offset"})

# 兼容历史配置。引擎选择等旧字段不再影响启动，也不主动删除。
LEGACY_KEYS = frozenset({
    "main_window_backend", "big_view_backend", "diff_backend", "qt_enabled",
    "big_view_view", "diff_view", "lock_mode", "lock_wait_key",
    "double_click_auto", "double_click_sec",
})
DROPPABLE = frozenset({"extra_defaults"})
ALL_KEYS = QT_WRITE_KEYS | DIRECT_WRITE_KEYS | LEGACY_KEYS | DROPPABLE


def normalize_ui_gpu(value):
    """仅 Qt 窗口使用。旧配置和无效值沿用自动选择。"""
    return value if value in ("auto", "on", "off") else "auto"


def unknown_keys(mapping):
    """返回 ``mapping`` 里不认识的键（排序后）。空列表表示全部已登记。"""
    return sorted(set(mapping or ()) - ALL_KEYS)


def qt_write_plan(snapshot, rendered):
    """算出 Qt 侧 ``save_config`` 该落盘的内容。

    :param snapshot: ``QtMainWindow.config`` —— 启动时的磁盘快照加上运行期改动。
    :param rendered: 从控件现读的键值。

    只取 ``QT_WRITE_KEYS`` 里的键。**不属于 Qt 的键一个都不出现在这里**，
    于是 ``save_raw_config`` 的读-改-写会保留磁盘上那一份 —— 用户在外部
    手改过的配置不会再被启动快照覆盖回去。

    历史坑：以前是 ``dict(self.config)`` 打底整份回写，``self.config`` 却是
    启动时的快照，于是「用户手工删掉的键」在下次保存时会复活。
    """
    plan = {}
    for key in QT_WRITE_KEYS:
        if key in snapshot:
            plan[key] = snapshot[key]
    for key, value in (rendered or {}).items():
        if key in QT_WRITE_KEYS:
            plan[key] = value
    return plan


def check_invariants():
    """每个键只允许一种写入策略。"""
    seen = set()
    problems = []
    for keys in (QT_RENDERED_KEYS, QT_MEMORY_KEYS, DIRECT_WRITE_KEYS, LEGACY_KEYS, DROPPABLE):
        overlap = seen.intersection(keys)
        if overlap:
            problems.append(f"配置键有多个写入策略：{sorted(overlap)}")
        seen.update(keys)
    return problems
