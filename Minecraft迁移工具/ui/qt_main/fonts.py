# ui/qt_main/fonts.py
"""Qt 侧的字体分层：对齐 Tk「逐控件显式写字号」的写法。

Tk 参考（ui/mw_common.py / ui/mw_pages.py / utils/helpers.py）：
  · 提示、说明、底栏、页签：9pt（_FS_HINT）；
  · 正文、路径状态：10pt（_FS_BODY）；
  · 状态、标题：10pt 粗体；
  · 图标按钮：15pt（("微软雅黑", 15)）；
  · 清单文本框：「微软雅黑 Light」10pt；
  · 日志：log_font()，候选首位 "Microsoft YaHei UI"，10pt。

Qt 的 QApplication.setFont 只是**没显式设过字体**的控件的兜底，
所以 install() 设全局基准（雅黑 9pt），具体控件再用下面的角色函数覆写。
"""
from PySide6 import QtGui

BASE_FAMILY = "Microsoft YaHei"
LIGHT_FAMILY = "Microsoft YaHei Light"
LOG_FAMILY = "Microsoft YaHei UI"

HINT_PT = 9      # 提示、说明、脚注
BODY_PT = 10     # 正文、路径状态
LABEL_PT = 10    # 状态 / 标题（配粗体）
ICON_PT = 15     # 图标按钮


def _resolve(family):
    """系统没装这个字体族时回退 Microsoft YaHei（QFontInfo 给的是实际落到的族）。"""
    try:
        used = QtGui.QFontInfo(QtGui.QFont(family)).family()
        if used and used.lower() == family.lower():
            return family
    except Exception:
        pass
    return BASE_FAMILY


def role_font(size, bold=False, family=BASE_FAMILY):
    """按角色造字体：字号 + 是否粗体 + 字体族（族缺失自动回退雅黑）。"""
    f = QtGui.QFont(_resolve(family), int(size))
    f.setBold(bool(bold))
    return f


def hint_font():
    """提示 / 说明（Tk _FS_HINT 9）。"""
    return role_font(HINT_PT)


def body_font():
    """正文 / 路径状态（Tk _FS_BODY 10）。"""
    return role_font(BODY_PT)


def label_font():
    """状态 / 标题（Tk 10 号粗体）。"""
    return role_font(LABEL_PT, True)


def icon_font():
    """图标按钮（Tk ("微软雅黑", 15)）。"""
    return role_font(ICON_PT)


def list_font():
    """清单文本框：微软雅黑 Light 10pt（Tk ui/mw_pages.py），缺失回退雅黑。"""
    return role_font(BODY_PT, family=LIGHT_FAMILY)


def log_font():
    """执行日志：微软雅黑 UI 10pt（Tk utils/helpers.log_font）。"""
    return role_font(BODY_PT, family=LOG_FAMILY)


def install(app):
    """给 QApplication 设全局基准字体：雅黑 9pt + 统一 hinting。"""
    f = QtGui.QFont(BASE_FAMILY, HINT_PT)
    try:
        f.setHintingPreference(QtGui.QFont.PreferFullHinting)
        f.setStyleStrategy(QtGui.QFont.PreferAntialias)
    except Exception:
        pass
    app.setFont(f)
    return f
