# core/config_schema.py
"""配置键的唯一真理源。

背景
----
``~/.minecraft_migrate_config.json`` 被两套主界面同时读写：

- Tk（``ui/main_window.py::MigrationGUI.save_config``）把 55 个键**整份重建**
  后覆盖写盘 —— 没写进那份字典的键会被从磁盘上删掉。
- Qt（``ui/qt_main/window.py::QtMainWindow.save_config``）原先以启动时的
  ``self.config`` 快照为底整份回写 —— 启动之后用户在外部手改过配置（比如
  手删一个键），下一次保存就把旧快照盖回去，删掉的键「复活」。

两边的键表各自手写，谁也不知道另一侧加了什么。这个模块把它们集中一处，
并由 ``tools/test_config_schema.py`` 用 ``ast`` 直接解析两份 ``save_config``
的字典字面量来核对：漏登记、多登记都会让测试变红。

新增设置项
----------
1. 在对应的键表里登记；
2. 两侧都要能改的键，除了登记在这里，**必须**同时出现在 Tk 的
   ``save_config`` 字面量里 —— 否则用户在 Tk 里改任意设置都会把它从磁盘抹掉；
3. 跑 ``python tools/test_config_schema.py``。
"""

# Tk 的 `save_config` 写入的全部键，顺序与源码字面量一致。
# 这份是「不丢键」的基准：Tk 保存时整份重建，不在这张表里的键会从磁盘消失。
TK_SAVE_KEYS = frozenset({
    "source",
    "target",
    "world",
    "dry_run",
    "overwrite",
    "start_btn_feel",
    "fx_level",
    "ui_gpu",
    "confirm_migrate",
    "theme",
    "theme_accent",
    "language",
    "mod_list",
    "config_list",
    "extra_list",
    "extra_conflict",
    "edit_enabled",
    "blank_exit_edit",
    "msg_click_outside_close",
    "close_action",
    "splash",
    "sfx_on",
    "sfx_hover",
    "sfx_press",
    "silent_background",
    "buttons_hidden",
    "button_order",
    "rename_migrated_mods",
    "rename_marker",
    "online_tags",
    "lock_mode",
    "lock_wait_key",
    "rollback_parts",
    "rollback_parts_remember",
    "big_view_backend",
    "diff_backend",
    "main_window_backend",
    "main_bg_image",
    "main_bg_offset",
    "qt_enabled",
    "big_view_view",
    "diff_view",
    "double_click_sec",
    "double_click_auto",
    "net_float_on",
    "net_float_x",
    "net_float_y",
    "net_float_size",
    "history_limit",
    "start_countdown",
    "list_tab",
    "pack_warning_collapsed",
    "toast_on",
    "scroll_speed",
    "float_edge_fx",
    "net_float_shadow",
    "net_float_dock",
})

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
    "main_window_backend",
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

# 一次性迁移标记：合并进清单后就该消失，两侧谁都不再写它。
# 它既不属于 Tk 的常规键表，也不属于 Qt 的写盘范围 —— 各自的迁移代码用
# ``save_raw_config({"extra_defaults": []})`` 直接收尾。
DROPPABLE = frozenset({"extra_defaults"})

# 配置文件的完整键空间。
ALL_KEYS = TK_SAVE_KEYS | QT_WRITE_KEYS | DROPPABLE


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


def check_invariants(tk=None, qt=None, droppable=None):
    """检查键表契约，返回问题列表（空列表 = 契约成立）。

    三个参数只为测试注入假键表；正常调用不传。
    """
    tk = TK_SAVE_KEYS if tk is None else frozenset(tk)
    qt = QT_WRITE_KEYS if qt is None else frozenset(qt)
    droppable = DROPPABLE if droppable is None else frozenset(droppable)

    problems = []
    if not (tk | qt | droppable):
        problems.append("键表全空")
    overlap = droppable & (tk | qt)
    if overlap:
        problems.append(
            f"一次性迁移标记不该同时是常规键：{sorted(overlap)}")
    lost = qt - tk - droppable
    if lost:
        problems.append(
            f"Qt 会写、但 Tk 的 save_config 不写也不是遗留键：{sorted(lost)}"
            f" —— 用户回 Tk 改任意一项设置就会把它们抹掉")
    return problems
