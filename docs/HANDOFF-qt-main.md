# Qt 主界面分册（Hand-off · Qt）

> 本册覆盖 v6.0.0 的 Qt 主界面。迁移与恢复见[总交接文档](HANDOFF.md#迁移差异与回滚的执行路径)，依赖、命令和配置隔离见[开发者指南](DEVELOPMENT.md)。
> 裸文件名如 `window.py` 指 `Minecraft迁移工具/ui/qt_main/` 下的文件。`ui/`、`core/`、`utils/` 相对产品目录，`tools/` 相对仓库根目录。
> 旧调试记录中的行号、截图和耗时对应各自的版本。查当前实现请按类名或函数名搜索。[Qt 第一阶段日志](QT_MAIN_STATUS.md)仅作历史参考。

- **接手代码**　[启动顺序](#11-主窗口) · [模块地图](#2-模块地图) · [主窗口结构](#3-主窗口结构) · [配置写入](#11-配置键与写入职责) · [测试](#12-测试)
- **排查交互**　[子窗与对话框](#6-子窗与对话框) · [放大与差异](#7-大视图与差异视图) · [动画与帧](#10-动画与帧) · [弹窗背景与圆角](#1712-弹窗的静态模糊背景与圆角)
- **专项功能**　[卡片、模组详情和联网搜索](#19-qt-卡片模组详情和联网搜索2026-12-16) · [区块管理与存档写入](#20-区块管理与存档写入2026-12-16) · [迁移历史](#2026-12-16-迁移历史)
- **验证启动**　[单实例](#14-单实例与再点一次图标) · [独立预览](#14-独立预览与维护边界) · [闪屏与预热](#15-启动闪屏与主窗口预热)

## 专项维护记录

### v6 设置页显示与输入

- 分类按用途固定为外观与显示、操作与音效、按钮布局、迁移与回滚、模组平台、消息与后台、配置与链接。
  定位控件请用页面 `objectName()`（`look/input/buttons/migrate/mods/alerts/links`），不要依赖页签序号。
  宽度至少 900 且高度至少 560 个逻辑像素时显示侧栏，否则改用顶部短标签。默认 960×720，常规最小尺寸 660×460。
- `Ctrl+F` 搜分类名、分区、静态说明和按钮名（不索引用户路径、密钥或输入值）。按分区查找时临时展开相关项，
  不触发配置写回；`Esc` 清除搜索并还原原页、折叠状态与滚动位置。常规选项即时保存，平台凭据必须手动保存。
  切换中英文时原地刷新设置、主窗口和托盘，单独合并保存 `language`。GPU 模式仍需重启。
  未选择背景时不占取景空间，回滚范围和自定义中转默认收起。
- `settings.py` 的 `_SettingsPage` 沿用共享滚动时钟。空闲时分批准备分区透明图，移动时由
  `_SectionCache` 复用。静止时实际控件直接绘制，重绘、尺寸变化和隐藏会让旧图失效。
  调试滚动时同时检查第一帧、连续帧和松开后的画面。窗口收到按下事件时应先停惯性再交给控件。
- 「按钮布局」页仅树内部滚动，按行缓存文字和开关。排序、显隐、折叠、主题和缩放变动都要更新对应行，
  悬停箭头继续单独绘制。带说明的开关由 `settings_widgets.py` 的 `SettingsSwitch` 呈现，
  可点击整行或聚焦后按空格。主窗口的开关保持原有布局。
- 用 `python tools/run_all.py qt_main_settings_parity qt_settings_bg qt_main_lists_parity`
  覆盖设置、切页、记录预览和提醒。实际刷新率还要在对应屏幕和视频背景下检查。

### 2026-12-20 Qt 界面的 GPU 加速

在「设置 → 外观与显示 → GPU 加速」选择档位，重启生效。主窗进程首次选择渲染方式时缓存 `ui_gpu`，避免运行中切换整个窗口的合成后端。

| 档位 | Windows 上启用的绘制层 |
|---|---|
| 自动（`auto`，默认） | Qt Quick 合成大视图、差异、搜索及迁移档案卡片。OpenGL 绘制区块地图和视频背景。 |
| 优先 GPU（`on`） | 另加主日志及放大日志的滚动和新行入场、清单和设置切页、项目详情和诊断过渡、档案切换和放大还原、主题揭示。 |
| 关闭（`off`） | 关闭以上应用可选绘制层，保留 QWidget 绘制。系统桌面合成和媒体解码仍由系统和 Qt 管理。 |

- `ui/qt_gpu.py` 集中判断是否启用。Windows 用离屏表面验证硬件桌面 OpenGL 3.3+，
  恢复此前的上下文。软件驱动、无对应模块、冲突的 Widgets RHI 或初始化失败时回退。
  `ui/qt_gl_canvas.py` 的画布只绘制，原控件仍负责输入和布局。地图读取和文本排版仍在 CPU。
- `ui/qt_card_surface.py` 复用现有 Qt Quick 场景，Windows 通常走 Direct3D 11。
  `history.py` 的档案卡片最多缓存 40 行，放大还原抓图前暂停子窗。单抓父窗口句柄可能漏掉
  原生子窗，验收需看实际桌面或 Quick 场景。卡片层故障时保留原列表和滚动条。
- 模组放大查看与差异窗口在首次显示前通过 `DetailStack.bind_cards` 创建 `PageEntrance`，预热和实际详情
  复用同一过渡层。配置清单没有详情入口，跳过创建。优先 GPU 时，若等到显示约 400 ms 后预热或首次
  查看详情才添加第一个 `QOpenGLWidget`，Qt 会隐藏并重建原生窗口。桌面回归用 `MCTOOL_TEST_UI_GPU=1`
  运行 `tools/test_qt_gpu.py`，检查窗口句柄、可见性和页签画布复用。
- `ui/qt_main/log_motion.py` 滚动时复用 128 逻辑像素高的分片，缓存预算为每个日志视口
  24 MiB。静止、选区及交互时交还原生绘制。轻量界面单独合成可能多等一次垂直同步，
  因此日志和快照过渡默认沿用原绘制方式。
- 视频上的透明内容共用 `video_gl.py` 的帧缓冲。只有新帧才上传纹理，切换主题时只画整窗
  快照以免叠字。某个前景绘制失败只撤下该前景。GIF 和软件视频继续走原透明绘制。
- `backdrop.py` 只在视频可见播放时请求 Windows 保留计时精度；最后一个视频暂停时归还。
  失焦时降低空闲按钮装饰的重绘频率，并把全息和雷达按钮计时降到约 30Hz，不暂停视频。测帧率时按视频纹理变化统计
  `frameSwapped`，不要把装饰触发的重复合成算作新帧。
- `settings.py` 移窗时复用缓存的静态背景。切屏或缩放后重新按当前屏幕的像素比绘制。
  主窗播放视频时，星空有硬件画布就单独更新，软件回退则把烘图和重画控件分两拍。滚动时暂停，
  切页时在同一画布合成页面快照，省去背景读回。`MCTOOL_ANIMATION_GPU=0` 同时禁用这层和过渡加速。
- 排查时用 `MCTOOL_UI_GPU=0` 或 `1` 临时覆盖配置。单项设
  `MCTOOL_{CARD,HISTORY,MAP,VIDEO,LOG,ANIMATION}_GPU=0` 可分别禁用对应层。
  `MCTOOL_CARD_GPU=0` 也关闭档案卡片。离屏平台和显式指定软件渲染时禁用这些可选层。
- 默认运行 `python tools/run_all.py qt_gpu` 检查策略与回退。在有硬件驱动的 Windows 桌面，
  设 `MCTOOL_TEST_UI_GPU=1` 后运行 `python tools/test_qt_gpu.py`。另测
  `tools/test_qt_card_surface.py` 和 `tools/test_qt_video_gl.py` 时设 `QT_QPA_PLATFORM=windows`、
  `MCTOOL_TEST_CARD_GPU=1` 和 `MCTOOL_UI_GPU=1`。测试使用临时配置。

### 2026-12-20 迁移档案滚动

`history.py` 的 `HistoryCardDelegate.set_records()` 与窗口共用筛选后的 `records`。
每次重建列表都要同步行序并清空行图。请勿把整份记录放进 Qt 的 item role，
否则每次绘制都会把 `log_lines` 和文件清单从 Qt 转回 Python。
`ArchiveListWidget` 使用实色视口，每格 100 逻辑像素。每行只缓存当前状态的卡片，
宽度、缩放、主题、选中或悬停变化时重画。点选和键盘导航会停止滚轮惯性。
还原日志时，左栏、概览和日志收到滚轮即可结束快照。关闭对话框会释放行图和日志文档，
单纯隐藏仍能重新显示。回归见 `tools/test_qt_main_history_parity.py` 和 `tools/test_qt_list_scrolling.py`。

### 2026-12-16 迁移历史

`ui/qt_main/history.py` 的 `HistoryDialog` 按窗口主题选择深浅色。Ctrl+F 聚焦档案搜索。
`_all_records` 保存完整列表，`records` 与当前可见行一一对应。搜索时禁用清空全部。
切换档案时，概览与日志首屏各排版一次，滑入完成后用单次定时器每批追加 96 行。
切档、筛选和隐藏会停表；放大、还原或重开后从当前进度继续。新档案直接使用列表中的
`log_lines`，只有旧版纯文本日志需要按 id 补读。
回滚只认档案原目标的 `.migrate_backup/rec_<id>`，确认窗显示实际路径，默认取消。
确认后重新读取档案并核对目标、时间和备份。旧备份可无清单，清单损坏或编号冲突时禁止回滚。
回滚期间同时拦截窗口关闭和 Esc。成功后用工作线程的目标写回标记，失败时单独提示。
回归用 `python -B tools/test_qt_main_history_parity.py`，包含两个实例同编号备份的实际还原测试。

### 2026-12-16 区块交互动效

`chunk_motion.py` 使用 `utils.fx` 的四档时长。菜单滑动高亮、按钮波纹、弹窗顶边和标签扫光只刷新各自控件。框选时选区立即更新，松手后计数标签只播放一次。不要给地图或整个窗口套透明度效果，以免拖慢 Y 切层。

### 2026-12-16 区块管理工具菜单

区块窗口的九个工具入口在 `ui/qt_main/chunk_tools.py`，沿用 `chunk_page.ToolWorker` 的后台任务与主线程确认流程。单选 Ctrl+B 编辑地形 NBT 已有标量，双选 Ctrl+M 交换地形、实体和 POI。Ctrl+N 默认只改选区，整个维度需手动指定。写入由 `core/mca/editor.py` 暂存并校验源文件，确认后强制备份，写入异常时尝试用快照恢复。操作前先退出游戏，跨文件写入不能保证断电原子性。

Ctrl+H 配置当前窗口的热图，N 切换指标或关闭，O 切换配色。求和按选区内已生成的区块统计原值，反选仅遍历已有区域。测试用 `python -B tools/run_all.py qt_chunk -j 2`，覆盖临时存档、取消、备份、交换和外置文件。

---

## 0. 一句话架构

主程序是独立 Qt 应用。主窗、放大查看、差异窗口和项目详情共用同一进程和 QApplication。
旧版界面与桥接只在 [纪念存档](../archive/tk/README.md) 中保留。本文其它章节中的 Tk 对照记录为历史背景，不是启动或依赖要求。

---

## 1. 启动：从 `app.py` 到窗口出现

### 1.1 主窗口

`app.main()` 获取单实例锁后进入 `_运行主界面(instance)`，调用 `app_qt.run()`。旧配置和环境变量不会切换界面。
Qt 不可用时显示原生提示并退出，外层 finally 释放锁。重启仅附加一次 `--wait-for-instance`，不启动其它界面。

### 1.2 导入期顺序

1. 保留 `multiprocessing.freeze_support()`。诊断子进程通过 `--crash-analyse` 分流，不加载主窗。
2. 创建窗口前声明 DPI 感知；`--splash-child` 进入 `ui.splash_qt.run_child`。
3. 常规路径在导入应用模块前固定可写的临时目录，避免退回工作目录。spawn 工作进程不应重复打开崩溃日志。

### 1.3 正式入口 `ui/qt_main/app_qt.py` 的 `run()`

1. 创建或复用 `QApplication`，设为 Fusion 风格，安装 `fonts`、`ui.qt_motion` 和应用图标，再导入托盘与唤起监听器。
2. 原始配置中缺少 `language` 键时弹出语言选择框，保存选择后调用 `i18n.install_qt()`。无人值守探针须先[预置临时配置](DEVELOPMENT.md#启动时弹语言选择或读取了错误配置)。
3. `fx.from_config()`、`fx.bootstrap()` 设置动效，`_SmoothWheel.set_speed()` 初始化滚轮档位。
4. `boot_splash.start()` 返回句柄与起始时间。接着创建 `QtMainWindow`，绑定 `win.restart_app`，调用 `backdrop.install(win)`。
5. 系统托盘可用且创建成功时调用 `win.attach_tray()`，让主窗可以收进托盘。无托盘时关闭最后一个窗口即退出。
6. `boot_splash.finish(handle, t0, window=win)` 完成预热并收起闪屏，随后显示、置前并激活主窗口。
7. 有单实例对象时通过 `watch_show_requests(instance, win)` 监听唤起请求。退出 `app.exec()` 时清理监听器和托盘，最后由 `app.py` 释放单实例资源。

### 1.4 单实例与「再点一次图标」

- 正式入口的源码版与打包版共用 `utils/single_instance.py`。Windows 内核对象的名称由
  固定前缀和当前进程令牌中的账户 SID 组成，独立于程序路径、临时目录和配置文件。
  闪屏和崩溃分析子进程在拿锁前分流。
- 只给当前账户授予互斥量的等待权限和两个事件的等待、置位和复位权限。三个对象使用低完整性标签，
  让同一账户下完整性级别不同的进程也能唤起窗口。它们不传递路径和命令，不改变文件或目录权限。
- 普通启动同时等互斥量与 `Accepting` 事件。互斥量可用或持有线程异常退出时接管，
  原进程可接收请求时发送 `Show` 事件并退出。自动复位的 `Show` 事件可以保留主窗口创建前的请求。
- Qt 的 `request_quit()` 确认退出后先发 `shutdown_started`，再保存配置和等待后台线程。
  `aboutToQuit` 也会处理无托盘等退出路径。
  `begin_shutdown()` 先重置 `Accepting`，收尾后再放锁。此时再次启动会等待交接。
  等待超时（10 秒）或系统调用失败时显示错误并停止本次启动。
- Qt 的 `QWinEventNotifier` 经 `shiboken6.VoidPtr` 接收事件句柄，通知 `show_from_tray()`。
  第二个进程发出请求后即可退出，无需创建 `QApplication`。
- `tools/test_qt_single_instance.py` 使用随机对象名前缀，避免测试给真实主窗口发送信号。
  临时配置只能隔离数据，无法隔离同一账户的单实例锁。

### 1.5 重启、托盘通知与闪屏

- `app.py` 的 `_启动替换进程()` 给接替进程传 `--wait-for-instance`，最多等 10 秒。
  原进程在启动成功后收尾，正常关闭时显式释放互斥量，强制退出后由系统回收。
  若取消 UAC 或新进程启动失败，原主窗口继续持锁并保留托盘。
- 系统通知优先由 `app_qt._send_toast()` 调用 `winotify`。发送失败时由 `tray.notify()` 接手。窗口内消息卡片由 `toast.py` 管理。
- 闪屏使用 `ui/splash_qt.py` 的独立进程。若启动失败或未及时就绪，主窗口继续加载。详见第 15 节。

### 1.6 预览入口 `python -m ui.qt_main`

从产品目录运行，入口是 `ui/qt_main/__main__.py`。它创建或复用 `QApplication`，安装字体，依次启动闪屏、创建主窗、安装背景、收起闪屏、显示主窗并进入事件循环。

预览不获取单实例锁，也不接入首次语言选择、托盘、重启回调或二次启动唤起。正式入口执行的全局动效和滚轮初始化也未在此重复。预览仍会读写配置并可执行实际迁移，调试用[临时配置](DEVELOPMENT.md#启动时弹语言选择或读取了错误配置)与实例副本。验收启动、通知和退出流程请用 `python app.py`。

---

## 2. 模块地图

| 从哪里入手 | 主要文件 | 职责 |
| --- | --- | --- |
| 启动与退出 | `app.py`、`app_qt.py`、`boot_splash.py`、`tray.py`、`utils/single_instance.py` | 进程分流、单实例、语言、闪屏、托盘、重启交接 |
| 主窗口 | `window.py`、`main_tabs.py`、`list_progress.py`、`pack_warning.py` | 布局、三份清单、页签、更新提醒、应用档案和撤销 |
| 选择路径 | `rounded_edit.py`、`folder_picker.py`、`preset_menu.py` | 路径框、多选文件夹、常用目录 |
| 迁移与回滚 | `precheck.py`、`migration.py`、`history.py` | 自检与确认、工作线程、历史列表、影响预览和回滚 |
| 执行日志 | `smart_log.py`、`log_motion.py`、`log_overview.py`、`utils/session_log.py` | 分组、进度、行入场、总览、会话日志 |
| 设置与交互 | `settings.py`、`settings_widgets.py`、`settings_bg.py`、`buttons.py`、`switch_row.py` | 设置搜索与布局、按钮排序、背景与开关 |
| 主题与控件 | `accent.py`、`look.py`、`fonts.py`、`winstyle.py`、`dialog_style.py`、`grad_button.py`、`flip_button.py` | 强调色、样式和字体、标题栏、对话框、自绘按钮 |
| 画面与切换 | `backdrop.py`、`popup_backdrop.py`、`video_gl.py`、`theme_transition.py`、`ui/qt_gpu.py` | 主窗壁纸、弹窗静帧、视频合成、主题揭示和 GPU 选择 |
| 帧与输入 | `smooth.py`、`ui/qt_frame_anim.py`、`ui/qt_scroll_clock.py`、`ui/qt_motion.py` | 滚轮、动画时钟、切页输入与控件轻反馈 |
| 消息和网络 | `bottom_bar.py`、`net_float.py`、`ui/mw_net.py`、`messages.py`、`toast.py` | 平台探测、延迟曲线、浮标、消息抽屉与通知 |
| 模组卡片 | `ui/qt_big_view.py`、`ui/qt_diff_view.py`、`ui/qt_card_surface.py`、`ui/CardSurface.qml` | 放大查看、差异选择、列表滚动与卡片绘制 |
| 联网项目 | `core/card_match.py`、`ui/qt_project.py`、`ui/qt_project_media.py`、`ui/qt_project_versions.py`、`ui/qt_project_art.py` | 文件匹配、项目描述、媒体、版本与更新日志 |
| 崩溃诊断 | `crash_page.py`、`crash_detail.py`、`core/crash_analyser/` | 选择日志、分析、查看带行号的调用栈和规则、复制报告 |
| 区块管理 | `chunk_page.py`、`chunk_tools.py`、`chunk_motion.py`、`core/mca/` | 地图预览、编辑工具、动画与存档读写 |

独立预览和动效实验台见第 14 节。如需从界面一路跟到文件读写，查[迁移、差异与回滚的执行路径](HANDOFF.md#迁移差异与回滚的执行路径)。

---

## 3. 主窗口结构

从 `QtMainWindow._build_ui()` 看控件实际加入布局的顺序。日志组先创建，稍后才加入布局。

1. **顶栏和声明**　崩溃诊断 `RadarGradientButton`、区块管理、设置、深浅主题切换。下方是 `look.WarningBanner`。
2. **实例和存档**　源目录、目标目录、存档名使用 `RoundedLineEdit`。源、目标路径卡都通过 `make_crash_link()` 诊断对应实例，英文文案见 `utils/i18n.py`。`_update_world_status()` 检查源实例的 `saves/`。
3. **清单**　`edit_switch`、`PackWarningBar`、`MainTabs` 和三页文本框。页签右侧的更新提醒、还原清单和应用记录见第 16 节。
4. **操作行**　左侧为模拟运行与覆盖选项，右侧为查看历史和 `FlipButton` 开始迁移按钮。`_register_button_row()` 登记能在设置中显隐和排序的按钮。
5. **执行日志**　工具栏、`LogEdit`、`LogOverview` 及打开完整日志的入口，见第 5 节。
6. **底栏**　`BottomBar` 提供网络状态、曲线、置顶和消息中心。单击平台状态或双击小曲线打开延迟窗口，铃铛或 `Ctrl+M` 打开消息中心。

- `_update_window_constraints()` 按三页中最宽的按钮行、路径行和日志工具栏计算最小宽度，按折行后的内容计算最小高度。路径框只计入下限，避免最大化后无法还原。
  初始尺寸和最小尺寸沿用 `ui/qt_win.py` 的屏幕可用区域 90% 上限。高度仍不足时，`_main_scroll` 允许纵向滚动 `_MainContent`，背景留在原位。
  回归见 `tools/test_qt_update_fixes.py` 的 `WindowSizingTests`。
- `BottomBar` 高 30。左侧是 `net_badge` 状态胶囊、`SparkLine` 延迟曲线和置顶按钮，右侧是消息铃铛。
  声明 `decl` 优先居中，空间不足时在两侧控件之间换行。状态、未读数或窗口宽度变化都会触发重新定位。
  `set_network_status()` 展示 Modrinth、CurseForge 的连接探测结果。配置中转时探测对应中转主机。
  直连时探测 TCP 连接，经过系统代理时还会完成 TLS 握手。结果无法代表整机网络或平台 API 的可用性。悬停可看各平台延迟，点击打开曲线。
  图片或视频背景下状态胶囊采用暗色磨砂底。状态文字宽度变化时，`_sync_layout()` 同时刷新延迟底板的新旧位置，覆盖圆角和描边。
  左侧状态显示平台连通性。底栏折线、端点和数字按本轮已连通平台的最大延迟分级，低于 150 ms 为绿，150 至 499 ms 为橙，500 ms 起为红。全部未连通时显示红线和 `— ms`。
- `NetFloat` 与底栏共用 `platform_status()`，不额外探测。左弧是 Modrinth，右弧是 CurseForge，
  收纳后分别对应上/下或左/右。连通画实线，部分不通时相应一侧画琥珀虚线，均不通为红色虚线。
  中心取本轮可用值的最大值，数字和 ms/s 按字形分区，悬停看原始毫秒值，单击查看曲线。
  每个浮标只缓存当前 DPR 的一张底图。悬停、展开/收纳和拖动光带共用按需 `FrameTimer`；
  贴边时仍用低频光标轮询纠正几何改变引发的假离开。调整尺寸不重建窗口，按完整圆保存贴边位置。
  回归见 `tools/test_qt_main_widgets.py`、`tools/test_qt_main_widgets2.py` 和 `tools/test_qt_main_pack_warning.py`。
- 延迟窗口 `NetChartDialog` 用 `ui/mw_net.rtt_samples()` 读取同轮探测的完整结果，保留失败的
  `None`。图线在失败或长期无探测处断开，当前值取最新一轮，均值和峰值只算所选时段内成功的数据。
  30/60/120 秒切换只过滤内存里的记录，不触发网络请求。隐藏时停表，重开立即刷新。
  窗口每 200ms 读一次历史。首轮探测从左缘 0 秒起笔，线头随时间向右延伸，填满所选时段后
  切换到相对时间刻度并平滑左移。两次探测相隔超过整个时段时重新起笔。大圆点表示最近读数，
  小点表示实际探测。图外最多保留两个点计算左缘裁切和切线，不计入统计和悬停读数。
  曲线和悬停共用 `FrameTimer`，按屏幕刷新率和 `perf_counter()` 的时间差更新。稳定段平移
  透明缓存，新读数和纵轴一起过渡。悬停指示线连续跟随鼠标，亮点沿已绘制的曲线移动，跨断点
  不补间。提示框只显示附近实际探测的结果和时间，复用内容未变的位图，移入、移出和换边
  按特效档位过渡。隐藏窗口或切换时段会清除悬停状态。
  `rtt_series()` 只返回成功值，无法还原曲线断点。回归见 `tools/test_qt_net_chart.py`。
- 点击铃铛或按 Ctrl+M 时，`toggle_message_center()` 按需创建并复用右下角的无边框悬浮抽屉。
  `MessageDock.showEvent()` 确定实际宽度后再排版消息，长列表首次显示时预留滚动条宽度，避免整批重复换行。
  滑动期间复用面板快照，支持中途反向。完整展开和收回的动画时长上限分别为 128 ms 和 108 ms，
  轻量档缩短时长，关闭档直接切换。

---

## 4. 清单页签 `MainTabs`

- `main_tabs.py` 的 `MainTabs` 管理三个页面。按 `window.py` 的 `_list_pages()` 顺序，模组、配置、其它文件的索引为 0、1、2。`_on_tab_changed()` 更新 `self.config["list_tab"]`。
- `_make_list_page()` 组装单页。`EmptyHint` 接管占位提示，`ListProgress.bind()` 绑定文本框和纵向滚动条，不足一屏时填满整条。详见 `tools/test_qt_list_progress.py`。
- **配置清单使用相对路径。** `window.py` 的 `_migration_lists()` 按行传递路径，`core/list_check.py` 和 `core/migration_plan.py` 都以源实例的 `config/` 为基准。中英文空清单提示和[清单填写](../README.zh-CN.md#基本流程)都用 `jei/jei.toml` 作示例。修改提示时同步更新 `utils/i18n.py`，用 `tools/test_qt_main_input_parity.py` 的 `PageHintTests` 验证三页提示，`EnglishListTests` 检查英文示例和两处诊断入口。
- 配置页显示图例。其它文件页的 `_make_conflict_row()` 选择同名文件覆盖或跳过。每页按钮由 `_register_button_row()` 登记到「设置 → 按钮布局」。
- `_ListButtonStrip` 保持单排。屏幕容不下全部按钮时，可在按钮上滚动滚轮、使用触控板或拖动横条，编辑区保持原位。`_list_page_height()` 统一取三页所需高度的最大值，给说明、操作按钮和空白提示留出空间。
- `_Bar` 绘制页签并处理右侧入口的单击或长按。`setCurrentIndex()` 通过 `_Pages.show_page()` 切页，`_SnapSlide` 负责快照过渡。时长由 `SLIDE_MS` 和 `PAGE_MS` 控制，悬停反馈另按特效档位处理。
- 修改切页逻辑时，一起验证首次显示、快速连续切换、带视频背景时的透明边缘和动画期间第一格滚轮。输入交接见第 10 节。

---

## 5. 日志卡

- `window.py` 的 `LogEdit` 组合 `_SmoothWheel` 与 `QTextEdit`，双击由 `_dispatch_double_click()` 和 `_locate_from_log_line()` 处理。
- 主日志和放大日志共用 `LogOverview`，默认宽 14px，宽度达到 48px 时绘制缩略图。
  `set_theme()` 在换肤截图前立即重画轨道。宽窄模式、视口尺寸或文档修订号变化时先补排版，
  避免快速翻到等长的另一页时沿用上页的错误标记。
  视口框优先取显式 `accent`，通常使用随主题调整的 `card_sel_bar`。
- 主日志通过 `LogEdit.set_target_height()` 和 `sizeHint()` 提供首选高度。小屏幕上日志和总览条一起缩短，给清单留出空间。固定编辑器高度会让末行落到父容器的裁剪区外。空间不足时，展开日志优先保留翻页按钮。
- `window.py` 的 `_record_log()` 用 `secrets.redact()` 脱敏并写入会话日志。配置保存、主题变化、自检和统计的开始提示只进会话日志。`log()` 再把任务消息送入 `SmartLog` 和日志视图。
- `SmartLog` 将连续的复制、模拟操作和按设置跳过的普通提示按组显示，满三条折叠。模拟复制和覆盖分别计数。
  写入迁移参数或仅含普通提示的自检结果前记下 `position`，写完调用 `summarize_since()`。有警告或错误时不合并，展开和放大窗口可按顺序查看明细。
- 工具栏使用 `log_tools.LogToolButton`。主日志和放大日志启用 `LogEdit(follow_tail_on_resize=True)`，调整窗口大小时保持跟尾或回看状态。历史记录从首行开始，沿用默认值。
- `LogProgress` 在迁移和模拟运行时用共享 `FrameAnim` 每 1.4 秒扫亮一次紫色进度文字。
  亮带只改变不透明度，轻档降低明暗变化幅度。蓝色文件名保持静态，隐藏或关闭特效时停帧，任务结束由 `finish()` 清空。
- 主日志与放大窗的新行共用一条 `FrameAnim`。跟尾时上浮淡入 180ms，同帧最多三行错开 30ms，
  200ms 内超过三行就全部立即显示。零散的迁移日志也可入场。关闭特效、回看旧页或选中文字时直接显示。
  `LogEdit._paint_arrivals` 按当前段落在重绘区内绘制，额外覆盖上下相邻行以容纳跨行字形。不要逐帧改文档前景色，
  以免换行时遗留暗字。`_switch_theme` 在截图前结束入场，再按 `_LOG_ROLE` 更新两个窗口的颜色。
  两个编辑器都使用 `logEdit` 样式。回归见 `test_qt_update_fixes.py`、`test_qt_main_overview.py` 和 `test_qt_smart_log.py`。
- `LogJumpButton` 显示「回到底部」或未读行数。主日志和放大日志分别通过 `_refresh_log_jump()`、`_refresh_big_log_jump()` 跟踪滚动位置。
- `_open_big_log_view()` 创建或复用放大窗口，`_refresh_big_log()` 负责分页刷新。`_open_full_log()` 和 `_open_log_folder()` 打开磁盘日志及所在目录。
- `_trim_log_head()` 分批裁剪视图，基准容量和裁剪批次见 `_LOG_KEEP`、`_LOG_TRIM_BATCH`。展开的分组明细会影响可见块数。排查大量文件迁移请对照完整会话日志。[早期智能日志设计](PLAN-qt-smart-log.md)仅供参考。

### 数据配色

- `ui/data_tokens.py` 的 `spans()` 按中英文原文返回互不重叠的数据范围，路径和文件名优先。只有网络延迟使用 `latency_kind()` 的 150 和 500 ms 分界，普通耗时和大小用数值色。
- `ui/qt_data_colors.py` 的 `ink()` 提供深浅主题色。`colored_html()` 接受纯文本并逐段转义。`DataLabel.text()` 保留显示原文，已知字段传 `data_kind`，混合文本可用 `only` 限定类别。路径和标识符按原值显示。
- 日志用 `DataHighlighter` 将字符位置换算成 Qt 的 UTF-16 偏移，只给显示层上色。换肤时调用 `set_theme()`。Markdown 和源码沿用各自的高亮。
- 卡片和表格按已知字段取色，避免在每帧解析整行。选中态和失败标记优先，占位符保留中性色。
- 回归见 `tools/test_data_tokens.py`、`tools/test_qt_data_colors.py`、`tools/test_qt_project_data_colors.py`、`tools/test_qt_extra_data_colors.py` 和 `tools/test_qt_smart_log.py`。

---

## 6. 子窗与对话框

| 功能 | 类 / 入口 | 要点 |
|---|---|---|
| 设置 | `settings.py` 的 `SettingsDialog`、`_open_settings()` | 七个分区，可搜索。非模态单例，快速重开时旧窗口的销毁信号不能清掉新窗口引用。 |
| 崩溃诊断 | `crash_page.py` 的 `CrashWindow`、`_open_crash_diag()` | 顶栏和源路径卡均可打开。`CrashWorker` 的线程与分析子进程见第 9 节。 |
| 区块管理 | `chunk_page.py`、`_open_chunk_manager()` | 地图和编辑工具共享任务状态。存档写入边界见第 20 节。 |
| 历史与回滚 | `history.py` 的 `HistoryDialog`、`_view_history()` | 模态窗口，支持应用档案和按类别预览回滚。`RollbackWorker` 执行恢复。 |
| 消息中心 | `messages.py` 的 `MessageDock`、`toggle_message_center()` | 悬浮工具窗贴主窗口右下角，展开与收回可中途反向。 |
| 按钮显隐排序 | `settings.py` 的 `_build_buttons_tab()`、`_BtnTree` | 从「设置 → 按钮布局」调整，主窗口通过 `_apply_button_prefs()` 重排。 |
| 预设目录菜单 | `preset_menu.py` 的 `show_preset_menu()`、`_open_extra_preset_menu()` | 「其它文件」页的常用目录入口，另有原生菜单回退。 |
| 自检和二次确认 | `precheck.py` 的 `show_precheck()`、`ask_migrate_confirm()` | 自检处理错误或提醒，正式迁移按 `confirm_migrate` 决定是否再次确认。 |
| 文件夹多选 | `folder_picker.py` 的 `pick_folders()`、`_pick_folders_into()` | 返回相对基准目录的路径，滤掉已有祖先目录覆盖的子项。 |
| 整合包更新提醒 | `pack_warning.py` 的 `PackWarningBar` | 收起后可单击页签行的「更新提醒」打开说明。 |
| 模组平台延迟 | `net_float.py` 的 `NetFloat`、`NetChartDialog` | 浮标和底栏复用同一组探测结果。 |
| 消息通知 | `toast.py` 的 `ToastHost`、`window.py` 的 `toast()` | 窗口内显示状态图标、色条和倒计时，可单击提前收回。 |

---

## 7. 大视图与差异视图

- `window.py` 的 `_open_big_view()`、`_open_diff_view()` 在主进程直接创建 `QtBigView`、`QtDiffView`。两者复用 `CardWindow`、`DetailStack` 和 `ui.qt_win.timer_hooks(owner)`。定时器生命周期跟随所属窗口。窗口打开时锁定主窗编辑，关闭时只释放自己持有的锁。快速重开时要检查旧窗口的销毁信号是否误解锁。
- **放大查看**通过 `_apply_entries_delta()` 把增删项写回对应清单。**差异扫描**通过 `DiffStore.checked_data()` 筛出可迁移项，再由 `_apply_diff_selection()` 替换模组清单。空选择保留原清单，「目标独有」不会写入源清单。
- 差异行 `path` 是备注，查本地 JAR 使用 `DiffStore.jar_of`。核对匹配与导航见第 19 节，差异应用的回归还要跑 `tools/test_migration_regressions.py`。

---

## 8. 外观层（`theme` / `look` / `fonts` / `winstyle`）

- `utils/theme.py` 的 `LIGHT_THEME` 和 `DARK_THEME` 提供基础配色。`accent.palette()` 应用强调色。顶栏的 `_toggle_theme()` 与设置页共用 `_switch_theme()`。
- `_switch_theme()` 先结束日志动画，按需通过 `theme_transition.capture()` 拍下旧画面，然后调用 `_apply_theme()` 和 `_after_theme_change()`。批量换肤时暂时移除相关事件过滤器，离开时应恢复。
- `_apply_theme()` 通过 `ui.qt_palette.apply_palette()` 和 `look.build_qss()` 更新调色板与样式表。区段框、插画、渐变按钮、清单进度条、路径框和声明条还需同步自绘颜色。新增控件要同时检查启动、换肤、隐藏后重新显示三种状态。
- 顶栏主题切换以鼠标位置为圆心。`theme_transition.play()` 按特效系数缩放 400 ms 基准时长，并以 `_REVEAL_MAX_MS` 限制上限。`THEME_CLICK_GUARD_MS` 控制防连点。特效关闭或拿不到快照时直接显示新主题。验收时分别查看纯色、图片与播放中的视频。
- `fonts.install()` 设置全局字体，具体控件按角色使用 `body_font()`、`label_font()`、`list_font()`、`log_font()` 等。三条路径输入框用 `RoundedLineEdit` 按物理像素自绘，`look.build_qss()` 给 `[roundedEdit="true"]` 让出背景与边框。尤其要检查 125% 缩放下四边是否等宽。
- 设置窗优先使用主窗口的模糊静帧。无可用壁纸时由 `SettingsBg` 绘制静态背景，按主题、尺寸和设备像素比缓存。回归见 `tools/test_qt_settings_bg.py`。

### 8.1 原生标题栏 `winstyle.py`

- `winstyle.icon_path` 复用 `utils.helpers.get_icon_path`，按打包资源目录、产品目录、当前工作目录的顺序查找 `1.ico`。
- Windows 上 `winstyle.style_window_hwnd()` 委托 `utils/helpers.py` 设置 DWM 深浅模式、标题栏底色与字色，并按需申请圆角。换回浅色时需同步覆盖标题栏颜色。
- 带标题栏的窗口保留系统边框和缩放手柄。更改透明或无边框属性时要检查系统弹出、关闭和最小化动画。非 Windows 平台跳过 DWM 调用。

---

## 9. 线程模型（worker → 主线程）

- 工作线程负责计算与文件读写。需要改界面时，通过信号连接到主线程对象的槽，避免在工作线程中直接访问控件。
- `window.py` 的 `_begin_prepare()` 将 `PrepareWorker` 移到 `QThread`，用 `finished_signal(object)` 通知 `_on_prepared_slot()`。正常结果含 `plan` 和 `disk`，取消或失败走错误分支。
- `_launch_migration()` 创建 `MigrationWorker`，把日志、进度和完成信号连到 `log()`、`_on_worker_progress()`、`_on_migration_finished()`。`migration.py` 的 `_MigrationUpdates` 留在主线程，日志与完成通知按序入队，累计进度只保留最新值。`_drain()` 每批最多处理 32 条，以约 3 ms 为时间预算，余下工作让给下一轮事件循环。
- `history.py` 的 `_preview_rollback()` 在线程池里计算影响，支持取消。确认后才由 `RollbackWorker` 执行恢复。[总交接文档](HANDOFF.md#迁移差异与回滚的执行路径)列出了核心模块和目标选择规则。
- **崩溃诊断**用 `CrashWorker` 调度独立进程和进程内回退，均先筛选日志。无 parent 的 `QThread` 登记在模块级 `_LIVE_THREADS`，只回传纯数据。诊断窗关闭时继续收尾，线程结束后由 `_forget_thread` 移除。
- `crash_page._ResultTransition` 只抓取诊断结果视口。首屏排好即按卡片依次入场（标准档 215 ms），切换阅读模式（155 ms）先交付卡片、内容区与视口的布局请求，防止滚动到底时错位。滚动、按键、换主题、隐藏均释放快照。回归见 `tools/test_qt_crash_page.py`。
- `CrashWindow` 在结果入场结束且未滚动时预建空的 `crash_detail.CrashDetail` 控件。提前点击会直接创建，日志在进入详情时才排版。结果页和详情页共用窗口与背景，`DetailSlide` 使用 `FrameAnim` 在两张前景快照之间做 210 ms 侧滑淡入，支持中途返回。缩放、隐藏、换主题和交互时结束动画并释放快照。返回保留原滚动位置与按钮焦点。新一轮分析清空上一轮片段。排查定位问题时先核对 [来源序号和样本行号](CRASH_ANALYSER_INTEGRATION.md#从结论查看日志与匹配依据)，再看 `_LogView.numbers` 对逻辑行、折行和省略标记的处理。
- `crash_detail.CrashDetail` 的右栏用 Markdown 分为整份分析总览和当前结论，排查建议、专业详情、规则信息与匹配表达式各自成节；匹配表达式仍保留语法着色。
- 主窗口的 `log()` 标记为 `@QtCore.Slot(str, str)`，支持从后台通过 `QMetaObject.invokeMethod` 排队调用。差异扫描结果走 `_scan_done = Signal(object)` 回到 `_show_diff_result()`。直接使用 `Q_ARG(object, ...)` 曾在 PySide6 报元类型错误。

---

## 10. 动画与帧

- Qt 使用 `ui/qt_frame_anim.py` 的 `FrameAnim`。同窗补间共享一个时钟，用 `QVariantAnimation` 计算插值。最后一个动画结束或控件销毁时释放时钟和计时器精度。滚动和补间的计时器精度由 `utils/anim.py` 的 `hold()` 与 `release()` 成对管理。
- `ui/qt_scroll_clock.py` 的 `DisplayClock` 按所在窗口的屏幕刷新率排帧，`utils.anim.FPS_CAP=0` 表示跟随显示器。Windows 优先用高精度等待计时器，创建或调度失败时回退到 Qt 精确定时器。测量应使用真实事件循环，区分滚动条更新、绘制和 Qt Quick 的 `frameSwapped`。
- 主界面、设置、历史详情、模组展开与项目切页的快照用 `TransitionInput`。仅在快照显示期间监听本窗口。收到快照区域内的滚轮和鼠标按下，或收到按键、触摸时，先显示真实控件，再由 Qt 正常分发同一个事件。不要另外补发一次滚轮。隐藏时清理定时器和快照。
- 回归见 `tools/test_qt_main_widgets2.py`、`tools/test_qt_settings_bg.py`、`tools/test_qt_main_history_parity.py`。第一格滚轮须从窗口派发到目标控件才能覆盖切页时的命中问题。

### 10.1 滚动缓动继承链

- `ui/qt_big_view.py` 的 `_SmoothWheel` 放在 Qt 基类前，表格和列表必须设 `ScrollPerPixel`。默认每格 48 逻辑像素，112 ms，读取 `scroll_speed` 档位。连续输入沿用速度，轻微反滚时消掉旧方向余量，缩短滚动范围时同步收回目标和速度。帧间隔抖动按屏幕周期平滑。触控板像素事件直接跟手，到边界才交给外层。
- `ui/qt_main/smooth.py` 组合设置滚动区、文件夹树、消息列表、NBT 字段表及只读日志。迁移明细和区块操作日志使用 `SmoothLogText`，按三行高度滚动。区块日志用文本光标追加纯文本，只在底部跟尾，达到 2,000 行上限时用可见字符保持阅读位置。编辑字段表筛选前先终止惯性。
- `_SolidListView` 只用于实色背景的视口，滚动时检查样式刷新是否关闭了背景填充。有视频或图片背景的主清单和执行日志继续使用透明视口。主卡片的独立滚动曲线见 §19。跨页、反向、触控板和滚动结束测试见 `tools/test_qt_scroll_regressions.py`、`tools/test_qt_list_scrolling.py` 和 `tools/test_qt_frames_and_scroll.py`。

---

## 11. 配置键与写入职责

### 11.1 主窗口按登记范围保存

- **Qt 按登记范围合并**。`window.py` 将内存配置和控件现值交给 `core/config_schema.py`
  的 `qt_write_plan()`，只写入 `QT_MEMORY_KEYS | QT_RENDERED_KEYS`，控件现值优先。
  `_persist_config()` 调用 `save_raw_config()`。
- `DIRECT_WRITE_KEYS` 由浮标和背景模块独立保存；`LEGACY_KEYS` 仅识别，不回写。
- `save_raw_config` 本身是读-改-写保留式：`merged = load_raw_config(); merged.update(dict(data))` + `atomic_json`（`utils/config.py:72-76`）。

### 11.2 后果（三个真实陷阱）

1. Qt 的 `self.config` 是启动快照加上运行期修改。只有写入范围内的键可能覆盖进程外的编辑。
2. 设置窗经 `_apply_settings()` 更新主窗配置再保存。像 `ui_gpu` 这样的内存键缺少登记时，
   当前窗口可能显示新选项，但重启后会丢失。语言切换另有 `save_raw_config({"language": lang})`。
3. 旧键 `extra_defaults` 在 `_merge_legacy_extra_defaults` 中合并进「其它文件」清单后
   单独清为 `[]`，不进入常规写入范围。

### 11.3 启动读了哪些键

- `app_qt.run()` 先检查 `language`，再从配置初始化动效与滚轮速度。`QtMainWindow` 读取 `fx.from_config(load_raw_config())` 作为内存配置。构建控件时使用主题、路径、三份清单、迁移选项和 `list_tab`。
- `_apply_settings()` 会调用 `_SmoothWheel.set_speed()`，同步更新 `self.config["scroll_speed"]`。未走正式启动初始化时，`_SmoothWheel` 在第一次使用时通过 `apply_config_speed()` 读取档位。
- `card_matching` 可立即影响已打开的卡片窗口。`online_tags` 在打开模组放大查看时传入，`confirm_migrate` 在正式迁移前检查。
- `ui.qt_gpu._startup_mode()` 缓存启动时的 GPU 选择。修改 `ui_gpu` 后重启再验证。背景路径和取景由 `backdrop.py` 在操作时保存，见第 17 节。

### 11.4 所以「加一个新配置键」要怎么做

- 在 `core/config_schema.py` 登记控件现值、内存键或独立写入键，避免多个策略重叠。
- 补充读取、设置页、`_apply_settings`、保存和重新打开测试。运行 `python tools/run_all.py config_schema qt_main_settings`。

---

## 12. 测试

从仓库根运行，测试文件分进程执行。先用 `--list` 查看匹配范围。多个关键词取并集，任一关键词未命中都会报错。

```powershell
python tools/run_all.py qt --list
python tools/run_all.py qt
python tools/run_all.py qt_main
```

`qt` 表示日常 Qt 全量测试，`qt_main` 只筛选文件名含该词的子集。全仓联动使用 `python tools/run_all.py`，串行排障加 `-j 1 -v`。下表给出可追加到 `python tools/run_all.py` 后的参数。

| 场景 | 参数 |
| --- | --- |
| 正式启动、重启与闪屏 | `test_qt_fallback.py test_qt_single_instance.py test_qt_boot_splash.py` |
| 设置与配置保存 | `test_config_schema.py qt_main_settings_parity` |
| 卡片匹配、双击与详情 | `test_card_match.py qt_big_view qt_mod_identify qt_project` |
| 迁移、差异应用、历史与回滚 | `test_migration_regressions.py test_history_integrity.py qt_main_history_parity` |
| 崩溃诊断、选取日志与详情 | `test_crash_selection.py test_crash_evidence.py qt_crash_page` |
| 主题、背景、滚动与帧 | `qt_update_fixes backdrop qt_frames_and_scroll qt_list_scrolling qt_scroll_regressions` |
| 区块工具与读写 | `qt_chunk mca` |

文件名不带 `qt` 的核心测试需要单独选中。`test_qt_fallback.py` 保留了旧文件名，覆盖缺少 Qt 时提示并退出、旧开关失效、重启交接和提权取消。单实例测试使用独立对象名前缀。

离屏测试适合验证逻辑。检查原生标题栏、多显示器刷新率、视频播放和 GPU 合成时，使用真实桌面并记录缩放比例、刷新率和渲染路径。探针隔离见[开发者指南](DEVELOPMENT.md#启动时弹语言选择或读取了错误配置)。

---

## 13. 14 条坑（会再踩）

1. **进程边界。** 正式入口只创建 Qt 界面。旧 Tk 窗口和桥接已归档，勿将存档目录加入运行路径或打包依赖。
2. **缩放初始化。** `grad_button.tk()` 是尺寸换算函数。导入模块时应用和屏幕可能尚未就绪，避免在模块级求值并缓存结果。
3. **线程归属。** 更新控件的跨线程信号应连到主线程对象的绑定槽。无接收对象的匿名函数可能在工作线程执行。
4. **传递对象。** 扫描结果可用 `Signal(object)`。`invokeMethod` 配合 `Q_ARG(object, ...)` 曾触发元类型错误。
5. **重复点击。** 应用级事件过滤器可能多次遇到同一次向上传播的点击。主窗用 `_press_origin` 去重。`GradientButton` 默认防连点 300 ms，主题按钮按 `THEME_CLICK_GUARD_MS` 处理。开始按钮先做 300 ms 防连点检查，再判断是否取消倒计时。
6. **快照透明度。** 对抓取图像做 `DestinationOut` 擦除前确认有 alpha 通道，必要时先转到 `ARGB32_Premultiplied` 画布，避免出现黑块。
7. **系统动画。** 主窗口保留原生边框。弹窗圆角、背景静帧和系统标题栏分别验证，见第 17 节。
8. **列表样式。** `::item` 样式表会影响条目绘制。按钮布局的分组行要同时检查 `BackgroundRole`、`ForegroundRole` 和自绘效果。
9. **自绘边线。** 只需要填充的轨道和圆钮先设 `NoPen`，避免默认画笔多画一圈浅色线。
10. **退出策略。** `ui.qt_big_view.ensure_app()` 会设置 `quitOnLastWindowClosed(False)`。正式入口根据托盘是否可用决定退出策略，复用该函数时要核对关闭最后一个窗口能否正常退出。
11. **窗口与定时器。** 主窗直接创建顶层 `QtDiffView`。它和 `QtBigView` 会合并 `timer_hooks(self)` 与外部回调。不要让外部回调覆盖所有者的定时器而失去关窗清理。
12. **滚动单位。** `_SmoothWheel` 写在 Qt 基类前，列表和表格设为 `ScrollPerPixel`。不要把按行滚动的控件直接当成像素滚动。空树的 `sizeHintForRow(0)` 可能返回 −1。
13. **帧时钟。** `FrameAnim` 负责插值和时钟生命周期。计算刷新率要取控件所属顶层窗口，停止、隐藏或销毁时留意计时器精度占用是否释放。
14. **聚焦边框。** `look.py` 中三个清单文本框的普通与聚焦态保持相同边宽，只改颜色。125% 缩放时更改 1 个逻辑像素会让四边取整结果不同。回归时对比文字、边框和背景图的相对位置。

---

## 14. 独立预览与维护边界

- 交互背景和按钮实验台使用 `background_fx_demo.py` 与 `buttons_fx_demo.py`。从产品目录按[独立动效实验台](DEVELOPMENT.md#独立动效实验台)运行。实验效果与主界面设置分开验证。
- `star_slider.py`、`pulse_demo.py` 和 `settings_bg_demo.py` 可用于查看单独效果。判断某个效果是否已接入，请检查主窗口的实际创建点与信号连接。
- 维护按钮布局从 `SettingsDialog._build_buttons_tab()` 和 `QtMainWindow._apply_button_prefs()` 开始，避免把旧 `ButtonPrefsDialog` 当作当前设置页入口。

---

## 15. 启动闪屏与主窗口预热

正式入口和预览入口都使用 `boot_splash.py`，执行顺序为 `start()` → 创建主窗口并安装背景 → `finish(handle, t0, window=win)` → `win.show()`。

- `start()` 在拉起子进程前记录 `t0`。关闭启动动画、启动失败或没有收到就绪信号时返回 `(None, t0)`，`finish()` 直接返回。
- 有句柄时，最短启动时间由 `boot_splash.SPLASH_MIN_SEC` 控制，当前为 1.5 秒，包含启动子进程和构建主窗的时间。剩余至少 120 ms 时尝试 `window.grab()`，之后若还剩至少 40 ms 再调用 `window.tabs.pages.prewarm_before_show()`。
- 只补足剩余时间。`handle.close()` 发出收起请求后不等待子进程退出，主窗随即显示。回归见 `tools/test_qt_boot_splash.py`。

---

## 16. 清单右侧按钮与撤销

- 单击「更新提醒」打开 `pack_warning.py` 的说明窗口，可复制提示词或展开为横幅。
  单击「应用上次记录」打开 `history.py` 的 `ApplyPreviewDialog`。两个入口使用
  `hold=False`，只在同一按钮内按下并松开时触发，移出、失焦、禁用或重排会取消。
- `window.py` 的 `_prepare_record` 复制预览用的路径、存档名、时间、模式和清单。
  取消、Esc、关闭均不写回。确认使用同一份数据，`_apply_record` 再次检查忙态。
  清单为空会清掉对应栏目，缺失路径和存档名保留原值，三份清单都为空时拒绝应用。
- `ApplyPreviewDialog` 顶部展示记录时间和运行模式，并用三张计数卡概览模组、配置和其它文件。
  路径只读，清单页签和内容区同步显示当前数量；空清单明确显示「将清空」。底部提示说明只更新主界面、可撤销且不会启动迁移。
- 应用成功后，「还原到应用前」恢复 `_apply_undo` 的完整快照。独立的「还原清单」
  仍要按住一秒，只重铺 `_applied_lists` 的三份清单，保留当前路径和存档名。
- 更新提醒和应用入口优先级均为 9，窄窗先隐藏优先级为 1 的「还原清单」。
  再收窄时先均摊留白，再按比例压缩剩余宽度，依次收掉箭头、改用 `TailHandle.compact`
  短标题（提醒 / 预览 / 撤销）、仅显示图标。完整标题和提示不随宽度变化。
- `main_tabs._Bar._draw_tail` 在视频上也使用不透明渐变与单物理像素描边。提醒为琥珀色，
  记录图标跟随主题强调色，只有打开说明和预览的入口显示右箭头。悬停与 `qt_button_icons`
  共用时钟，底色过渡结束后仅刷新图标区域，移出或禁用后停表。
- **`setTabText` 必须调 `_sync_tails()`**：清单条数一挂上去标签就变宽，可用宽度骤降。
  以前不重算，实测 858 宽的窗口里主入口只剩 1.4% 可见。加标签文字的任何新路径都要顾这条。
- 计数、字体或语言使页签过宽时，先缩小页签留白，再缩短名称，给每颗按钮保留至少 40 个逻辑像素。
- 回归测试：`tools/test_qt_main_widgets2.py`（MainTabs 几何/压缩/省略/条数重算）、
  `tools/test_qt_main_lists_parity.py` 的 `TailPillFitTests`（真窗口最小宽四种组合、1100 宽、
  条数 0→456、英文 1000）。
## 17. 主窗口背景图（2026-12-06 ~ 12-07）

设置可选择本地图片、动图或视频。主窗渲染见 `backdrop.py`，Windows 视频路径见第 17.11 节，弹窗静帧与圆角见第 17.12 节。第 17.1～17.10 节保留静态背景的实现过程。`_dctest/` 下的脚本和截图属于当时的本地记录，用 `python tools/run_all.py backdrop --list` 查看仓库中对应的回归测试。

### 17.1 为什么只要一个控件就够

`look.SectionFrame`（`look.py:679`）的 `paintEvent`（`look.py:721`）只画 3D 边框：
`draw_3d_border_physical(p, self, top, bg, "groove", 2)` —— 第 6 个参数 `fill` 是 `None`，
而 `draw_3d_border_physical`（`look.py:618`）只在 `fill is not None` 时才 `painter.fillRect`。
所以**卡片内部本来就是透的**，把图铺在 `centralWidget()` 最底层就能从所有卡片里透出来，
不需要给每个面板加透明度，也不需要动 QSS。

### 17.2 结构与画法

- `class Backdrop(QtWidgets.QWidget)`：`WA_TransparentForMouseEvents` + `WA_NoSystemBackground`，
  自己 `setAutoFillBackground(False)`。挂在 `win.centralWidget()` 上，`show()` + `lower()`。
- `paintEvent` 三步：① `fillRect(rect, theme["bg"])` 铺主题底色（缩放/换皮肤时不会先闪一帧黑）
  ② 画 cover 裁切的缓存图 ③ 盖一层 `QColor(bg)`、alpha = `VEIL_ALPHA`（120/255 ≈ 47%）的暗纱。
  等价于「0.55 图 + 0.45 主题底色」——`demo_bg_natural.py` 的 D 版就是这个配比，实测日志区可读。
- `_scaled()` 按 `devicePixelRatioF()` 放大目标尺寸，`KeepAspectRatioByExpanding` +
  `SmoothTransformation` 居中 `copy`，再 `setDevicePixelRatio(dpr)`；缓存键 `(path, tw, th, dpr)`。
  所以窗口拉伸时不重采样（走 `QPixmap.scaled` 只在尺寸变化时），也不会在 125%/150% 缩放下发糊。
- `class _Fitter(QtCore.QObject)` 替它盯两个事件：`Resize` → `setGeometry(obj.rect()); lower()`；
  `StyleChange` → `sync_from_window()`（换主题时重读 `win.theme`）。

### 17.3 自绘按钮的方角（那个「瑕疵」）

`grad_button.GradientButton.paintEvent` 原本第一句是 `p.fillRect(self.rect(), QColor(self._corner_color()))`
——**整块矩形**先铺主题底色，理由是「圆角外露出来的应该是容器底色」。纯色窗口下它与背景同色，看不见；
窗口后面一旦是照片，它就变成一圈**不跟随圆角的深色方块**（实测整屏 7767 个像素受影响）。

当前实现中，`_corner_paint_color()` 在 `backdrop.is_active_for(self.window())` 为真时返回透明色。
**禁用态不能用它**：`disabled_colors(self._theme, self._corner_color())`（`grad_button.py:395`）要的是实色。
`_corner_color()` 返回的是**字符串**（如 `"#2e2e2e"`），要 `.alpha()` 得先 `QColor(...)` 包一层。

### 17.4 接线（4 处）与配置键

| 位置 | 做什么 |
|---|---|
| `app_qt.py` | `win.restart_app = restart_app` 之后 `backdrop.install(win)` |
| `__main__.py`（预览） | `QtMainWindow()` 之后同样 `install`，预览才能看到背景图 |
| `settings.py` | 「外观与显示 → 背景与取景」中的「选择文件…」「内置示例」「居中」「清除」。`_set_background` 校验实际文件后调用 `apply_to_all` |
| `grad_button.py` | `_corner_paint_color()`（见 17.3） |

配置键 `main_bg_image` 由背景模块直接写入，`apply_to_all()` 同步更新 `win.config`。设置窗读取原选择，主窗口、卡片和弹窗使用解析后的文件位置。

| 配置值 | 行为 |
| --- | --- |
| 缺省或空字符串 | 纯色背景。打开设置不启动播放，点「清除」写入空字符串。 |
| `builtin:main.mp4` | 仅当用户点「内置示例」时写入。源码版从产品目录读取 `assets/backgrounds/main.mp4`，发行版从当前 `sys._MEIPASS` 读取同一相对路径。 |
| 自选路径 | 原样保留。即使文件名也是 `main.mp4`，也不会自动改为内置视频。 |

`backdrop.current_selection()` 返回原选择，`current_path()` 通过 `resolve_path()` 取得本次运行的实际路径。避免将安装路径或免安装缓存目录写回配置。迁移与重启由 `tools/test_qt_backdrop.py` 模拟，设置选择、即时翻译、清除和缺文件保护见 `tools/test_qt_main_settings_parity.py`。

### 17.5 主窗口与弹窗的区别

主窗口直接绘制原始图片、动图或视频。弹窗绘制单独缓存的模糊静帧（见 §17.12）。
带标题栏的窗口保留原生边框和缩放手柄，Windows 上通过 DWM 申请圆角，支持情况由系统决定。
给整窗开启半透明会影响系统弹出、关闭和最小化动画，详见 `winstyle.py`。

主窗回归见 `tools/test_qt_backdrop.py` 和 `tools/test_qt_backdrop_fixes.py`。
`python tools/run_all.py backdrop` 会同时检查主窗口和弹窗。

### 17.6 面板半透明（2026-12-06 补，当天改了两轮）

第一版只做了「图从卡片缝隙里透出来」，用户看完的反馈是**「没做到半透明」**：清单编辑器和日志框
仍是实心黑块 —— 底色来自 `look.build_qss` 的 `QTextEdit#modListEdit` / `#configListEdit` /
`#extraListEdit` / `#logEdit`，那几个是不透明的。

第二次只把这四个名字改成透明，用户又说**「你只改了执行日志区域，还有别的地方有这个问题」**。
漏的原因有两类，都得改：

1. **按名字写死必然漏。** `backdrop._GLASS_CLASSES` 现在按**类**扫：`QLineEdit` / `QTextEdit` /
   `QPlainTextEdit` / `QListWidget` / `QTreeWidget`，只收 `wdg.window() is win` 的（弹窗 / 下拉不算）。
   QComboBox 故意不扫 —— 它的下拉弹窗是独立窗口却继承样式表，扫了弹窗会透出桌面。
2. **容器自己在画底色，编辑器再透明也白搭。** 三处都要让路（有图时不铺底）：
   `main_tabs.py` 的 `_Bar.paintEvent`（:318 起，页签条）、`_SnapSlide.paintEvent`（:416 起，滑动快照）、
   `_Pages.paintEvent`（:464 起，页面容器）；还有 `rounded_edit.py` 的 `RoundedLineEdit.paintEvent`
   —— 路径框 / 存档名是自绘的（描边按物理像素画），圆角外的底色和圆角内的底色两笔都得跳过。

> ⚠ 第四轮（§17.8）把面板底从 viewport 挪到了一块独立子控件上：下面关于「半透明必须设在
> `viewport().setStyleSheet(...)` 上」的描述已过时，保留只作当时的记录。

**面板不是「完全透明」**：完全透明时面板和留白一模一样，看着像控件没画出来。现在每个面板铺一层
`rgba(主题底色, PANEL_ALPHA)`（`PANEL_ALPHA = 170`），图透过来但被压暗，字压得住。
滚动区（`QTextEdit` 等）的可见底色来自 **viewport**，半透明必须设在 `viewport().setStyleSheet(...)`
上；`QLineEdit` 没有 viewport，直接设控件本身；`RoundedLineEdit` 走自绘
（`QColor(bg).setAlpha(backdrop.PANEL_ALPHA)`）。

**改正前一版这里的错误结论**：早先记的「QSS rgba() 不分档、只有 255 才实色」是**错的** ——
在 viewport 上设 `background: rgba(46,46,46,a)`，实测 a = 40 / 90 / 140 / 190 / 230 取样各不相同
（`#2f7036` → `#2e352e`）。当时测出「一样」是因为同时把控件背景设成 `transparent`、又只量整屏计数，
量的其实是别的东西。现在普通面板的浓度由 `PANEL_ALPHA` 控制，执行日志有独立取值，见 §17.8。

还原：值都存在动态属性里 —— 控件样式表 `_bd_ss`、viewport 样式表 `_bd_vp_ss`、
viewport `autoFillBackground` 的 `_bd_vp_afb`；挂点三处：`install()`（新窗口补一次）、
`_refresh_active()`（有图 / 无图切换时）、`uninstall()`（还原）。

回归：`tools/test_qt_backdrop.py`

- `test_05_large_editors_see_through`：四个大文本区的 viewport 上有 rgba、`autoFillBackground` 为假，
  且整屏采样证明面板区域真的透出图（差 30 个采样点以上）；清图后样式表为空。
- `test_06_every_input_and_view_goes_transparent`：按类扫到的每个控件（自绘的 `roundedEdit` 除外）
  都拿到 rgba 底；清图后控件与 viewport 的样式表都空。

### 17.7 区段标题背后的那块「方板」（2026-12-06 第三轮）

用户截图（207×22 的标题行）说**「文字背景有点问题」**。量出来那张图里有 314 个 `#2e2e2e` 像素 ——
正好是深色主题的 `labelframe_bg`，也就是 `look.SectionFrame.paintEvent` 末尾那笔
`p.fillRect(QRect(TITLE_X - 3, top - 1, tw + 6, 4), QColor(bg))` 的 notch：Tk 的 LabelFrame 标题压在
上边线上，Qt 这边画完边再铺一块主题底色把那截线擦掉。纯色底看不出来，铺了照片就是一块方板。

改法（比「重画背景图盖住」简单也更稳）：

- `look.draw_3d_border_physical(...)` 新增 `top_gap=None` 参数，给一段**逻辑 x 区间**，画上边线时
  （两圈都是）跳过这段；内部按 `deviceTransform` 换成设备像素再切段，125%/150% 缩放同样成立。
- `look.SectionFrame.paintEvent`：`tw` 提到画边之前算；`backdrop.is_active()` 时传
  `top_gap=(TITLE_X - 3, TITLE_X - 3 + tw + 6)` 并且**不再铺 notch**；纯色底仍然按 Tk 的老办法盖线，
  行为零变化。
- 先试过并放弃的写法：`backdrop.paint_patch(painter, widget, rect)` —— 把原图 + 纱重画到 notch 上。
  画是能画的，但离屏探针里 Qt 给 `paintEvent` 的裁剪区是**空**的（`p.clipBoundingRect()` 打印出来
  宽高都是 0），改完看不出对错；而且它把「背景图怎么画」这件知识复制到了第二处。已删除。

验证：真窗口（**不要** `WA_DontShowOnScreen`，它的 paint 裁剪区是空的，离屏截图会骗人）→ `grab()` →
裁标题行 5 倍放大，得 `_dctest/shots/title_fix_bg.png` / `title_fix_plain.png`：有图那张标题下面只剩
断开的边线和照片，没有色块；无图那张与改前逐像素一致。

回归：`tools/test_qt_backdrop.py::test_07_section_title_line_is_skipped_not_covered` —— 钉的是契约
（monkeypatch `look.draw_3d_border_physical` 记 kwargs）：无图时 `top_gap is None`，有图时给出的是
一个 `(起, 止)` 二元组。像素层面两种做法渲染进 `QImage` 长得一样（都不画线），差别只在底下透出来
的是照片还是实色，所以不适合拿单点像素断言。

### 17.8 面板底要盖满圆角（2026-12-06 第四轮）

用户看图说**「清单和执行日志的半透明区域没有填满圆角化区域」**：圆角边框还在，但边框内侧有一圈
没有底色，直接露出背景图。

**根因是 QSS 的 `padding`**：`look.build_qss` 给 `QTextEdit` 写的是
`border: 1px solid …; border-radius: {AREA_RADIUS}px; padding: 2px 8px 8px 8px;`（`look.py:258-266`），
viewport 因此从 `(9, 3)` 才开始（实测 `modListEdit` 946×215、viewport `QRect(9, 3, 928, 203)`）。
底色只铺 viewport 时，边框与 viewport 之间那一圈就留空了。

**试过但不行**：

- 把 `background: rgba(...); border-radius: Npx;` 设在**控件**上 → Qt 对 `QAbstractScrollArea`
  这条规则不画圆角，底色变成方块，四个角漏出去。
- 在控件自己的 `paintEvent` 里 `QPainter(self)` 画 → 直接失败：
  `QPainter::begin: Paint device returned engine == 0, type: 1`（`paintEvent` 里 Qt 已经在这个控件上
  开着画笔，一个 paint device 同时只能有一个 painter），什么也画不出来。

**最终做法：垫一个自己的子控件**（`backdrop._GlassLayer`）。

- `_ensure_glass(wdg, radius)` 在 viewport 下方放置不接收鼠标事件的 `_GlassLayer`，几何范围与
  `host.rect()` 一致。viewport 设透明并关闭自动填充，面板底色延伸到边框下方。
- 清单和日志的 QSS 只用透明边框占位，`_EditBorder` 负责实际描边。路径和存档名输入框
  先画底色和文字，再画边框。`look.aligned_panel_rect` 用画笔的设备变换分别取整两端，
  让底色和描边共用同一外沿。常态 1 物理像素，聚焦 2 物理像素。分数缩放下要从父窗口
  截图检查四条边，单独截控件会丢失布局带来的小数偏移。回归见 `tools/test_qt_rounded_edit.py`。
- 圆角半径按控件类型取：文本区 8（`look.AREA_RADIUS`）、列表/树 10（`look.build_qss` 里硬写的）。
  `_radius_of` 必须按**基类** `isinstance` 判断 —— 主界面真正用的是 `SmoothList` / `SmoothTree` /
  `ListEdit` 这些子类，拿 `type(wdg).__name__` 查表会是 0。
- 尺寸跟随：`_GlassFitter`（事件过滤器）盯 `Resize` / `Show` 调 `sync()`。
- 静态图和动图下，执行日志使用 `log_bg`，深色主题的 alpha 为 230，浅色为 246。
  视频下日志与清单共用 `PANEL_ALPHA`（170）。`backdrop.video_log_colors` 按最不利的黑白帧、
  视频遮罩和面板底色估算对比度，只在进入视频模式或换肤时调整主日志分类色，避免随帧闪动。
  错误行和放大窗有实色底，保留原配色。图片与视频互换时全局 `_ACTIVE` 可能不变，
  仍需同步已有文字并结束淡入。调色后用 `tools/test_qt_backdrop.py` 的黑白帧和静态图用例复核。
- 还原：`_drop_glass(wdg)` —— 先 `hide()`，再 `setParent(None)`（不断开父子关系的话 `findChild` 还能
  找到它），最后 `deleteLater()`；图层与过滤器存在普通属性 `_bd_glass` / `_bd_glass_fit` 上
  （`setProperty` 存 Qt 对象时 Python 包装可能被回收）。没有 viewport 的 `QLineEdit` 仍走
  `background: rgba(...); border-radius: 12px;`（`look.ENTRY_RADIUS`）。

**踩坑记录**：

- `QPainter(self)` 在 `paintEvent` 里必然失败（上面那条 engine==0）；要自绘就走子控件或 `QStyleOption`。
- 探针里 `widget.grab()` 之前窗口必须 `show()` 过；`WA_DontShowOnScreen` 的 paint 裁剪区是空的（§17.7）。
- 用「整屏红像素计数」验证透明会骗人（离屏 `grab()` 会把 alpha 拍平），要按控件中心取像素比色。

验证：`_dctest/probe_corner3.py`（纯红背景图 + 40×40 裁剪逐像素打印）显示圆角内侧从 `(1,1)` 起就是
连续的面板色，padding 那圈不再是洞；`_dctest/zoom_panel_corner.py` 出 `_dctest/shots/zoom_logEdit.png` /
`zoom_modListEdit.png`（34×34 放大 10 倍）肉眼确认圆角贴合。

### 17.9 图片取景位置（2026-12-06 第五轮）

图是 cover 铺满的，用户没法决定「露画面的哪一块」。加两个滑杆（设置 →「外观与显示」→「背景与取景」→
「水平取景」/「垂直取景」），配置键 `main_bg_offset` = `[水平, 垂直]`，各 -100~100，0 = 居中。

- **为什么滑块能挪的只有一截**：cover 保证图在两个方向都 ≥ 窗口，多出来的那一段叫 overflow；
  某一轴刚好等宽时那一轴 overflow = 0，滑块怎么拖都不动，属正常（不是 bug）。
- **缓存里存整张图，不裁**：`Backdrop._scaled()` 现在返回 cover 放大后的整张位图（按 devicePixelRatio
  放大并 `setDevicePixelRatio`），不再 `copy()` 居中裁切。位置在 `_draw_pos(pm)` 里算：
  `over = pm.width()/dpr - self.width()`，`dx = -over * (0.5 + 0.5 * off_x/100)`，纵向同理。
  这样拖滑块只重绘、不重缩放 —— 一张 8K 照片重缩放要几十毫秒，跟着滑块拖会卡。
- **落盘时机。** `SliderRow` 在松手时提交取景值，因此
  不存在拖动过程中每像素写盘的问题。`backdrop.apply_offset(x, y)` 写配置 + 同步 `win.config` 快照，
  `set_offset_all(x, y)` 只改画面（探针或将来做拖动预览时用）。
- **读回来**：`install()` 装图时就 `set_offset(*current_offset())`，重启保持上次取景。
- **「居中」按钮。** `_center_bg()` 两个滑杆归零再 `_on_bg_offset()`；判据是 `_cfg['main_bg_image']`
  非空（不能用控件 `isEnabled()` —— 无图时滑杆被禁用，按钮就永远点不动）。
- 取景位置 `main_bg_offset` 和背景路径 `main_bg_image` 都属于 `DIRECT_WRITE_KEYS`，主窗口常规保存不会用启动快照覆盖它们。

验证：`_dctest/probe_offset.py`（2400×1200 左红右蓝图 + `_draw_pos` 数值）、`_dctest/probe_offset4.py`
（设置窗滑杆可用性 / 写盘 / 居中复位）、`tools/test_qt_backdrop.py::test_08` 与 `::test_09`。
出图 `_dctest/shot_framing.py` → `_dctest/shots/framing_offsets.png`（三色竖条图，-100 / 0 / 100 三态并排）。

回归（`tools/test_qt_backdrop.py`）：`test_05` 现在断言四个文本区的 viewport 样式表是
`background: transparent;` 且子控件 `_bdGlassLayer` 存在、左上角在 `(1,1)`；`test_06` 对带 viewport 的控件
断言同样的两件事（没有 viewport 的才断言 `rgba(`），清图后图层消失、样式表还原。

### 17.10 窗口级判定、面板缩放跟随与透明切页快照（2026-12-07 第六轮）

- **按窗口判定背景图**（`backdrop.is_active_for(win)`）：自绘与快照逻辑改用按窗口判定，避免同进程并存多个窗口（设置窗、大视图、测试替身）时因全局 `_ACTIVE` 误判。
- **补装 `_GlassFitter` 事件过滤器 + 绘制前几何兜底**：`_ensure_glass()` 先前只构造了 `wdg._bd_glass_fit` 却忘了调用 `wdg.installEventFilter(wdg._bd_glass_fit)`，导致窗口/列表放大后 `_GlassLayer` 停留在初始尺寸、露出半条未压暗的背景图。现已装上过滤器，并在 `_GlassLayer.paintEvent()` 开头对比 `host.rect().adjusted(1, 1, -1, -1)` 兜底。
- **切页动画透明快照**：`main_tabs.py` 的 `_Pages._snapshot()` 在 `backdrop.is_active_for(page.window())` 为真时将位图底色填成 `QtCore.Qt.transparent`（无图时仍填 `self._bg`），`_SnapSlide.paintEvent()` 同步改为按 `is_active_for(self.window())` 决定是否铺底，解决切换清单页签时背景图被死灰块遮住 150ms 的问题。
- 回归：`tools/test_qt_backdrop.py::test_10_tab_snapshot_keeps_the_image_visible`（验证有图时快照带 alpha 透明像素、清图后恢复全不透明底）。

### 17.11 Windows 视频壁纸与清单滚动（2026-12-16）

Windows 主窗口默认尝试桌面 OpenGL 3.3。后台解码线程复制 NV12 / YUV420P 平面，
`video_gl.VideoLayer` 在 GPU 上完成颜色转换、取景、主题遮罩和循环淡化。文字仍由 Qt 绘制。
平台、格式或显卡不支持时回退到 QImage。启动前设 `MCTOOL_VIDEO_GPU=0` 可强制走原路径。

- 2026-12-27 修复视频积压。解码线程发出 `videoFrameChanged` 时只做通知合并，
  每个播放器最多排一个序号，工作线程取 `sink.videoFrame()` 后再映射或转换。
  勿用带帧参数的排队连接，显卡忙时待处理事件会一直持有解码缓冲，即使界面只画最新帧也会耗尽内存。
  回归见 `tools/test_qt_video_gl.py` 的 `VideoQueueTests`，长测留意进程的专用提交量和片尾接力。
- 视频帧只请求背景角落 1×1 的更新，在 `aboutToCompose` 刷新保留的帧缓冲。直接对 GL 控件
  调用 `update()` 会在清单同时滚动时扩大前景重绘区域。换肤抓透明前景时要排除 GL 子控件。
- GPU 视频播放期间，清单平滑滚动时三个空闲按钮装饰最多每秒重绘 30 次，悬停、按下和扫描照常。
- 原生验证用 `$env:QT_QPA_PLATFORM='windows'` 后运行 `python tools/test_qt_video_gl.py -v`。
  默认离屏测试跳过依赖真实显卡的用例。

### 17.12 弹窗的静态模糊背景与圆角

- `backdrop.install()` 为每个主窗口创建一个 `popup_backdrop.Source`。首次需要时取壁纸源图或当前视频、动图帧。视频尚未就绪时等待一次有效的 `videoFrameReady`，取到后断开。只取媒体画面，避免把主界面的清单、路径和文字带入弹窗。
- Windows 视频合成层的 `VideoPlanes` 先缩小 YUV 平面再按原色域和量程转 RGB，避免首次打开抽屉时在界面线程转换整帧。所有来源都只对长边最多 512 像素的预乘 RGBA 画面做一次高斯模糊。每个弹窗沿用主窗取景，按自己的尺寸、设备像素比和明暗主题缓存合成图。平移取景只更新构图，隐藏释放窗口缓存。换文件、清除或视频失效时清掉旧帧。设置页翻页共用这张图。
- `QtMainWindow.eventFilter` 在菜单首次初始化时准备透明外沿，在显示对话框、菜单时接入背景。嵌套弹窗沿父链找来源。放大查看和差异窗口在主进程内复用背景。系统文件选择框保持原生。
- 无边框确认卡、常用目录和消息抽屉用 `popup_backdrop.brush()` 填原有圆角轮廓。右下角单条消息通知直接填充主题纯色，弹出时无需截取或模糊壁纸。菜单使用临时透明样式，悬停提示通过 `look.tooltip_body()` 留出阴影区域。历史动画快照和延迟图表用 `paint_under()` 对齐底图。诊断结果的过渡仅覆盖滚动视口，存档编辑器的菜单、区块编辑表格和地图分别在自身轮廓内绘制。
- 回归见 `tools/test_qt_popup_backdrop.py`、`tools/test_qt_card_surface.py`、`tools/test_qt_crash_page.py`。可在 Windows 使用 `QT_SCALE_FACTOR=1.25` 检查分数缩放，`MCTOOL_TEST_CARD_GPU=1` 启用桌面卡片用例。

历史窗口只截取档案和日志的前景，滑入、放大与还原时把静帧固定在原位置。右栏快照需保留透明角，渲染时只传 `DrawChildren`。长日志测试在动画结束且追加批次完成后核对内容，避免把长帧补偿误判为丢行。

Windows 上父窗口的 `grab()` 可能读到已经丢弃的 OpenGL 子画布内容。诊断结果入场途中切换模式时，从已有的卡片切片和进度合成当前帧。检查 GPU 过渡时，使用子画布的 `grabFramebuffer()` 对照实际绘制。

## 18. 放大查看的存在性检测（2026-12-16）

- `ui/qt_big_view.py` 先在后台分批返回文件状态，再由 `core/scanner.iter_mod_details` 处理详情和图标。16 个及以上现存 JAR 复用差异扫描的 spawn 进程逻辑，每批 8 个，进程不可用时在工作线程续扫。联网标签放在本地详情之后。关闭或重检会取消旧轮次，已经发出的旧信号也按取消标记丢弃。
- `app.py` 在源码模式下必须检查 `__name__`。spawn 会继承命令行，以 `__mp_main__` 重放入口，不能重复启动主窗口。卡片是 QListView，要用 `indexAt` 查视口，调用表格的 `rowAt` 会使原有异常兜底刷新整份清单。
- 回归见 `tools/test_qt_big_view_scan.py`。离屏滚动探针（400 个各含 1200 个占位文件的 JAR、4 个缺失项，8ms 定时）间隔 p95 从约 70ms 降到约 9ms。真实整合包、动态背景开启时的桌面滚动手感仍待实机验收。

### 放大查看和联网搜索的卡片双击（2026-12-27）

Qt 主界面可能沿用系统双击间隔（本机 500 ms）。`qt_big_view._CardClicks` 只把原生 DblClick 当作第二次按下。同一条目的两次按下间隔 ≤175 ms、位移 <6 个逻辑像素，且第二次仍在原卡片松手才打开详情。第一次单击立即切换选中状态，放大清单在双击成立时还原原有勾选。滚动、拖动、隐藏、刷新列表或点击操作图标会中断配对。回归见 `tools/test_qt_big_view_clicks.py` 和 `tools/test_qt_mod_style.py`。

## 19. Qt 卡片、模组详情和联网搜索（2026-12-16）

- `card_matching` 默认开启，与 `online_tags` 无关。模组放大和差异窗口显示后才启动 `core.card_match.CardMatches`；清单新条目由 `Store.jars_ready` 追加，配置清单不参与。后台工作线程不持有窗口、不按行号映射，关闭或停用会清空队列并忽略迟到响应。
- 每个窗口内，两个平台的队列各自串行、彼此可并行。Modrinth 每批最多核对 32 份文件的 SHA-512、长度、项目与发布 ID，打开详情时才取项目正文。只对未命中项尝试已配置的 CurseForge，逐个核对指纹、长度、SHA-1 和项目摘要。后台不发关键词、不取图库或版本列表。仅在进程内缓存成功结果，点击时复核文件身份。
- 右键命中打开 `DetailDialog.matched_page`，本地详情和联网搜索仍是可点击的独立页签。双击、信息图标、未完成或未命中仍进本地详情。晚到的匹配不改变当前页面。联网搜索首次显示才发起核对，所有候选由用户手动选择。回归：`test_card_match`、`test_qt_big_view_scan`、`test_qt_mod_identify`。
- 每次右键仍由 `CardMatches.lookup` 复核 JAR。`DetailStack` 仅保留最近一页，条目对象、可见字段、实例环境和核验结果都相同才复用，保留正文滚动位置。重开时回到描述页。换主题或打开其他详情时释放旧页面。已打开手动搜索的页面退出即释放。
- 右键直达的 Modrinth 详情共用本窗口的 `qt_project.CardProjectCache`。按项目 ID 保留最近 16 份成功响应，正文配图按 URL 复用。同一项目或同一配图正在请求时，新页面等候原请求。隐藏页可接收结果，暂停追加取图。命中缓存时在侧滑首帧前排好正文，失败或 ID 不符时下次重试。关窗清空缓存。独立搜索和 CurseForge 的请求流程保持原样。回归见 `tools/test_qt_mod_identify.py`。
- 头部显示包内版本，卡片的发布版本来自已核对的文件，最新版本按加载器和游戏版本筛选。包内声明冲突、平台发布文件名和 ID 可在卡片悬停提示中查看。Modrinth 项目资料仅在 ID 一致时复用。相关测试见 `tools/test_qt_mod_identify.py`、`tools/test_qt_mod_style.py`。
- 放大查看工具栏的「联网搜索」与右键详情共用 DetailStack。双击 Modrinth 卡片或点击「项目详情」在搜索面板内切换到 `ui/qt_project.py` 的 ProjectPage，临时收起宿主导航。Esc 先返回搜索并保留筛选、选中和滚动位置，再返回列表。CurseForge 精确命中使用已返回的项目摘要与匹配文件信息，普通候选双击打开主页。
- 从工具栏直达「联网搜索」时，`qt_big_view.DetailStack.open_item(online=True)` 在显示前选好目标页，避免详情侧滑和页签淡入同时绘制。返回搜索时，`OnlineSearchDialog.projectChanged` 先让宿主恢复页签和返回按钮的布局，再显示原生结果列表。
- 描述和图库共用项目数据。`qt_project._ProjectTags` 统一处理 HTML 和 Markdown 混排中的嵌入内容。支持的 YouTube 视频显示为点击后才打开的链接，过滤脚本、样式和其他嵌入框，代码示例保留原文。外部横幅无法自动加载时保留可点击的链接，图片加载范围仍按下文限制。
- 描述和更新日志走同一条 `_Body.markdown` 路径。`ins` 和 `u` 都表示下划线。纯 HTML 只发出安全标签，
  混排仍开启 `MarkdownNoHTML`，按成对标记在 Qt 文档中合并下划线，不覆盖粗体、链接或等宽字体。
  不能直接替换为下划线字符：紧邻中文或标点时可能显示原始 Markdown。行内代码、缩进代码、
  围栏及转义例子不解析成 HTML。混排中的表格逐行显示，只取 `picture` 内的 `img`，不请求
  `source` 的备选图或注释中的图片。链接里的 `&region=` 等参数不能按 HTML 实体解码。
  回归见 `tools/test_qt_project.py` 和 `tools/test_qt_mod_style.py`。
- `qt_project_versions.py` 的版本表和更新日志共用游戏版本、加载器两个筛选器。初始条件来自搜索，项目内调整不回写。请求键为 `("versions", page, (mc, loader))`，换条件清分页和阅读位置，丢弃旧条件的迟到响应。列表每页十条，往返恢复选中行和滚动位置，日志按版本顺序跨页。
- 版本表点「查看日志」、双击一行或按回车进入相应日志，正文只在打开时排版。底栏展示唯一主文件（只有一个文件或只有一个 primary），仅支持复制 Modrinth CDN 的 HTTPS 文件链接，不自动下载。行图只缓存当前页，换列宽、数据、主题或缩放后重绘。描述、版本表、时间线和日志沿用 `_SolidListView` 的实底滚动优化，样式变更后需保留视口背景填充。
- 项目描述、按需打开的更新日志和图库自动加载公网 HTTPS 图片直链。仅接受 443 端口，无用户信息，不跟随跳转。排版只检查 URL，`core/mod_search.py` 在工作线程核验所有 DNS 地址，直连和代理隧道都固定到核验过的地址，TLS 校验原域名。图床能看到请求来源 IP、User-Agent 和图片地址，收不到平台密钥或本地文件信息。
- 支持 PNG、JPEG、GIF 和 WebP，每张最多 6 MiB、1600 万像素。每篇正文或日志最多请求 64 个不同的图片地址，按解码后首帧和动图压缩数据计，每篇预算 64 MiB。超额或不支持的图片保留链接。图床不可用时，链接显示替代文字或域名，重试成功后原位恢复图片、作者指定的尺寸和外层链接。
- 项目页使用 `qt_project_art.py` 的日夜像素山谷和 `PageEntrance`。标准档往前 160 ms，返回 135 ms，日志换版本 125 ms。描述就绪后通过 `descriptionReady` 更新尚在播放的外层快照。目标完成布局后在主题底色上渲染一次，快速切换、输入、换主题、缩放和隐藏会释放快照。内嵌返回搜索时，等宿主页签和返回列表按钮恢复布局后一起过渡，滚动条按先前位置恢复。独立搜索窗口只覆盖内容页。特效关闭时直接切换。
- 版本与日志翻页在当前请求完成后再播放过渡。切走、修改条件或迟到的旧响应不再触发动画。日志时间线只缓存当前页各行的当前状态，换数据或主题时清理。版本与加载器下拉列表按像素滚动，收起时滚轮经过不改变筛选。
- `qt_frame_anim.draw_slide` 仍支持原来的纵向数值偏移，横向传 QPointF。切页和翻图共用 `translate_slide`，位移保留到物理像素内的小数。切页中滚动会立即收掉快照。图库用预乘透明层按比例混合两张图，连续折返从最后画出的帧接续，结束或隐藏后释放。回归见 `tools/test_qt_project.py`、`tools/test_qt_frames_and_scroll.py` 和 `tools/test_qt_mod_style.py`。
- `qt_project_media.py` 在工作线程读首帧，GIF 和动态 WebP 将压缩数据交给界面线程的 QMovie。图文区只播放可见的动图。图库多图时首尾双向循环，翻动方向沿用实际点击方向。首次进入时加载当前图和两侧邻图，最多两个并发。离开图库或返回卡片列表后暂停预取。正文和日志共用一组图片缓存，图库独立，每组限制 12 项、64 MiB。右键直达的正文和日志图片随卡片窗口缓存，其余图片缓存随项目页释放。测试见 `tools/test_qt_project.py`。

- 放大查看和差异扫描共用 `qt_big_view.DetailStack`。右键、双击和信息图标在原窗进入详情，返回按钮或 Esc 回到原列表，保留筛选、勾选和滚动位置。差异行的 `path` 是备注，详情定位要用 `jar_of`。
- `_CardReveal` 跟随 `tools/QuickCards.qml` 的节奏。标准档进入和返回各 210 ms，使用 `InOutCubic`。详情透明度为 `t` 时，详情向右偏移 `40 × (1 - t)` 个逻辑像素，列表原地显示，透明度为 `1 - t`。进入中途返回时沿用当前进度和两张前景快照，按剩余距离缩短时长。动画结束、换主题、调整大小或隐藏时释放快照。关闭特效时直接切页。
- `DetailStack.bind_cards()` 在顶层窗口首次显示前创建过渡画布。详情首屏的 `ModBanner` 等侧滑完成后再播放日月升起动画。联网结果或项目描述提前就绪时，只更新详情快照，保持外层进度，避免截到透明的首帧。回归见 `tools/test_qt_big_view_clicks.py` 和 `tools/test_qt_popup_backdrop.py`。
- `SmoothCards.enable_card_surface()` 在 `stack.addWidget(cards)` 之后调用。Qt Quick 子窗和列表共用父控件，按 viewport 的位置和大小对齐，避免把滚动区的祖先和其他控件升级为原生窗口。列表处理命中、滚动条和模型。原生子窗转发鼠标和滚轮，切页结束时只恢复目标页的子窗。直达搜索时，结果列表的原生子窗也要等侧滑结束后再显示。
- Windows 会立即撤走隐藏的原生子窗。`Surface.suspend()` 先让卡片视口补画，再隐藏子窗，关特效时也执行。补画和侧滑快照通过 `paint_viewport()` 复用 Quick 行图，视口原点和行顶分别对齐物理像素，避免分数缩放下文字跳动。实机回归见 `tools/test_qt_card_surface.py`。
- `ui/qt_card_surface.py` 的 `CardMotion` 每格 78 逻辑像素，默认曲线 130 ms，连续输入叠加，反向立即清除余速。跨行时才补充新纹理。`ui/CardSurface.qml` 按纹理实际像素尺寸显示，运动时保留小数偏移，停稳后将行顶对齐设备像素并关闭平滑采样。卡片常态和悬停描边 1 物理像素，选中 2 物理像素。
- 放大查看和差异窗口共用 `CardWindow`。壁纸与 `main_bg_offset` 来自 §17.12 的静帧。详情、联网搜索和迁移档案沿用该来源。内嵌详情、搜索和项目页面透出外层底图。详情侧滑、返回与页签切换用 `popup_backdrop.page_snapshot()` 只移动前景，避免重复裁剪壁纸和短暂的矩形纯色底。
- Windows 的 Direct3D 11 原生子窗调整尺寸后，Quick 抓图仍透明，桌面却可能把卡片间隙合成为黑色。启用壁纸且子窗支持 8 位 alpha 时，`Surface._sync_wallpaper` 从 `PopupBackdrop.render()` 按视口物理坐标裁出固定底图。仅底图或取景矩形变化时更新，滚动只移动卡片行。其他后端启用壁纸时由原视口绘制。实机验收需在项目页调整窗口大小后返回搜索，检查卡片间隙和列表底部。
- Quick 惯性滚动每帧更新内容偏移、滚动条值与进度。差异窗口在按下时先停住惯性，再按当前位置判断图标点击。弹窗不等待主窗口的视频帧。失焦主窗口的按钮待机装饰仍与本窗视频帧合并刷新，另有 24 ms 定时器兜底。回归见 `tools/test_qt_card_surface.py`、`tools/test_qt_scroll_regressions.py` 和 `tools/test_qt_backdrop.py`。
- 缺 Qt Quick、离屏运行或 `MCTOOL_CARD_GPU=0` 时由 QWidget 绘制。打包仍需包含 QML 文件和 Qt Quick 模块。设置 `MCTOOL_TEST_CARD_GPU=1` 后运行 `python tools/test_qt_card_surface.py` 可验证桌面路径。另见 `tools/test_qt_big_view_clicks.py`。
- Qt 模组差异窗口默认 1040×580，最小 900×480，`fit_window` 按鼠标所在屏幕的可用区域限制尺寸。搜索框随宽度伸缩，差异统计可换行。
- `qt_big_view.CardDelegate` 的静态行图在 QWidget 和 Qt Quick 间复用。放大查看首屏与搜索结果在标准档以 195 ms 短距侧滑错峰入场，每帧只改位置与透明度。滚动时结束入场动画。惯性滚动期间 Quick 只记录最新的悬停位置，停稳后重新命中一次，按下和拖动仍实时转发。悬停时底板和文字同步上移，图标放大回弹，点击区域仍在 `action_rect()`。
- 设置页已移除特效强度选项，仍兼容历史配置。工具栏渐变按钮的扫光、按压回弹使用固定时长。`ModTabBar` 选中底色滑动跟随特效档位，键盘选页直接落位。页签静止时按 `tabRect` 定位，中途反向从当前矩形接续。Qt 主界面可直接构造放大查看、详情和搜索窗，各窗显式设置 `1.ico`。
- `ui/qt_mod_style.py` 负责缺图占位、像素山景、页签指示条和搜索空态。搜索只创建卡片视图，排序和下载信息由 `SearchModel` 管理。首次切到联网搜索须先显示并排版新增的面板再截取画面。搜索进度和放大镜共用帧时钟，切走暂停。
- 关键词搜索失败时可保留旧列表。重新识别本地文件时先清空旧的核对结果，文件被替换后不得继续显示旧匹配。空结果保留 MC 版本和加载器，改条件由用户决定。来源计数按当前结果计算，图标、版本和下载链接按批次更新。取版本失败时卡片提示保留脱敏原因。
- 联网功能沿用 `utils/secrets.py` 的中转配置与优先级。设置页的「自定义中转」不回填令牌，保存或清除仅改密钥文件中的一对字段。「测试」在个人 Key 输入为空时检查当前线路。参见 [中转部署说明](DEVELOPMENT.md#部署-cloudflare-worker)。

## 20. 区块管理与存档写入（2026-12-16）

- 地图比例表示每个逻辑像素对应的方块数。普通预览在 `count_chunks` 读取文件头时保留每区域 128 字节的区块分布。比例 ≥16 时按 8×8 区域拼成总览，不再逐区域查盘。筛选或导入来源未提供分布时，工作线程只补读可见区域的文件头。总览只表示区块存在性，缩回近景后沿用原来的 Y 和模式。
- 留空表达式首次预览新维度时，若原点视野没有已生成区块，自动定位到附近有区块的区域。再次预览同一维度保留视角。蓝灰色为文件头记录的区块范围，地表图逐张覆盖。底图与大选区的总览缓存分别限 64 MiB。
- `ChunkWindow` 统一调度 z1/z2/z4/z8，`ChunkTerrainWorker` 后台解码当前档缓存，缺失或损坏时重画。默认地表走 `scan.render_regions(on_tile=...)`，命中缓存、串行渲染和多进程渲染都必须回传像素。只回传坐标曾导致近景 ≥8 个区域时一直等待。缓存不可写仍可显示，坏区块导致的残图不复用。
- 地图上方的 Y 控件只影响预览。「仅此层」与「洞穴」互斥，「地表」恢复普通模式 Y=319，视角和选区保留。切层期间淡色显示同一维度上次可见的地形。当前视野无可见方块时会提示，淡色参考图不计入新层缓存。切换维度或重新预览会丢弃参考图。
- Y 控件用 8 ms 单次计时器合并输入。拖动会取消旧地表批次，允许正在绘制的小批切层帧完成，松手时处理最新高度。切层每批最多 4 个区域，完成时统一替换，失败时保留成功部分。Qt 主线程保留最近 64 张贴图，后台核实区域文件指纹。普通模式仅在已知最高可见点到 Y=319 之间跨高度复用。
- 切换缩放档、切层、平移到与旧批次完全分离的视野、重新扫描或清除地图时取消旧批次，忽略迟到结果。窗口忙时照常排队，解除忙态后启动。独立的 `ChunkPreview` 仍支持 `regionNeeded`。回归见 `tools/test_qt_chunk_page.py` 和 `tools/test_mca_scan.py`。

- 主窗口的 `_open_chunk_manager` 在点击「⛏ 区块管理」时加载 `chunk_page.ChunkWindow`。预览、执行各自使用后台线程和独立维度缓存。扫描来源成功后显示只读来源地图，并清除旧的目标选区，防止误删或导出。
- 删除、导出、导入均先预览计划，零个可操作区块时不启动写入线程。遇到目标坏槽会跳过相关区域。默认导入只写空位置，地形、实体、POI 任一已存在就整块跳过。覆盖时源中缺少的组成部分保留目标原值。
- `chunk_page._PlannedOperation` 通过 `core/mca/plan.py` 核对预览前后和用户确认后的选区、操作参数与文件内容。Qt 预览出现任何错误会停止整批写入，修改筛选条件会作废旧来源。写入期间托盘阻止退出。回归见 `tools/test_qt_chunk_guard.py` 和 `tools/test_mca_write_safety.py`。
- 新维度首次全选、带条件预览或扫描来源时，视野内没有命中会移到首个命中区块。反选高亮独立于贴图加载状态。「清除缓存」等旧渲染任务退出后再清理当前维度的磁盘贴图，保留选区。窗口内的自动刷新只清内存并重新核对文件指纹。
- 删除和导入可选「先备份」，目录须在目标世界和来源维度之外。先保存完整旧区域及关联的 `.mcc`，再次使用目录时创建独立快照。导出会合并并覆盖同坐标，不自动备份。保存失败时可能已写入部分文件，恢复见 [MCA 模块说明第 7 节](MCA_MODULE.md#7-备份与手动恢复)。
- Qt 的偏移单位是方块，X、Y、Z 都要是 16 的倍数。垂直移动包括地形、实体、兴趣点，超出源高度范围的非空区段会导致整块跳过。注意自定义维度高度、模组坐标和同世界内复制产生的重复 UUID。
- 「地图配色」的 `ChunkPaletteWorker` 在后台调用 `core/mca/pack_palette.prepare_palette`。手动关联仅供当前世界的目标维度使用，导入来源独立识别。切换世界清空关联，不新增配置键。见[采色与独立存档用法](MCA_MODULE.md#地图配色)。
- 独立存档默认使用 `core/mca/data/mod_colors_1_20.json`。每个进程经 `color_table.bundled()` 读一次，内置表内容参与磁盘与高度缓存签名。客户端导出和本地资源优先。维护者用 [build_mca_palette.py 合并采色结果](DEVELOPMENT.md#更新内置模组色表)，回归见 `tools/test_mca_builtin_palette.py`。首批数据来自模组自带贴图，尚未采到的动态模型可用 Forge 客户端补充。
- `maprender.render_key` 的 v4 键与 `HeightCache` 都包含配色签名，保留 DataVersion 5009 和旧版连续位解码。换色时用 `invalidate_colors()` 保留区域索引、视角与选区历史。表达式扫描的占用位图可能不完整，不能用它重建区域索引。换包触发 `SourceChangedError` 时暂停渲染，刷新或重新预览后恢复。
- 复核用 `python tools/run_all.py mca qt_chunk i18n -j 2`。临时世界覆盖换表、选区、撤销、缓存及换包。另用 Forge 47.4.10 的隔离客户端环境验证事件订阅和命令注册，用成品 JAR 采样贴图并由编辑器读回。实际整合包进世界后的全量采样及群系色差仍需核对。
- 区块窗口使用局部深浅色卡片和地图工具栏。坐标框选以区块为单位，支持减选、加选和定位。撤销栈只记录当前目标地图的 32 步选区编辑，整次拖动合并为一步。快捷键只对地图生效，重新扫描成功或换维度后清空。导出不重扫源世界。
- 选区文件的 JSON / CSV 读取与原子保存走 `_SelectionFileWorker`，只交换坐标，具体格式见 [MCA 模块说明](MCA_MODULE.md#选区编辑与复用)。文件损坏不会替换原选区。扫描可取消，真实写入仍需确认且无法撤销。
- 工作线程的 `finished` 回调先等线程结束再释放 worker 和衔接后续任务，避免连续导出时与延迟析构竞争。地图的延时贴图请求跟随控件销毁。
- 回归见 `tools/test_qt_chunk_page.py`、`tools/test_qt_chunk_selection.py` 和 `tools/test_mca_*.py`，本轮采用临时世界。下一步在离线副本中核对跨维度导入、结构和村民位置，并用同一批备份演练手动恢复。
