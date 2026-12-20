"""Qt 和 Tk 共用的迁移结果通知。"""

from utils.i18n import tr


def migration_notice(*, dry_run, success, in_tray):
    """任务模式由启动时决定，查看日志的入口取决于结束时的窗口状态。"""
    if dry_run:
        title = tr("✅ 模拟运行完成") if success else tr("⚠️ 模拟运行未通过")
        detail = (tr("未改动游戏文件。点托盘图标查看执行日志。") if in_tray else
                  tr("未改动游戏文件。详情见主窗口的执行日志。"))
    else:
        title = tr("✅ 迁移完成") if success else tr("⚠️ 迁移结束")
        detail = tr("点托盘图标查看执行日志。") if in_tray else tr("详情见主窗口的执行日志。")
    return title, detail
