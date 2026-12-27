# Qt 主界面分册（Hand-off · Qt）

### 2026-12-20 Qt 界面的 GPU 加速

在「设置 → 外观与启动 → GPU 加速」选择档位，重启生效。主窗进程与 Tk 拉起的
`--qt-host` 各自首次选择渲染方式时缓存 `ui_gpu`，避免运行中切换整个窗口的合成后端。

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
- `settings.py` 移窗时保留上一帧星空，停稳 100ms 后恢复；最小化、隐藏或关闭特效会取消恢复。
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

> 总入口是 `docs/HANDOFF.md`；本册只写 Qt 主界面（`Minecraft迁移工具/ui/qt_main/`）。
> 最近更新：2026-12-07（分支 `feature/qt-update-fixes`，基于 `82629eb` + 12-07 工作区修补；
> §1–§11 的函数/控件行号基线仍沿自 `8cd509a` 核对版，会随提交漂移，定位请以符号名为准）。
> 约定：文中**裸文件名**（如 `window.py:1196`、`look.py:200`）一律指 `ui/qt_main/` 下的同名文件；
> `app.py`、`utils/anim.py`、`ui/qt_host.py`、`tools/run_all.py` 这类会带目录。
>
> `docs/QT_MAIN_STATUS.md` 是第一阶段开发日志，**只作历史存档**，不要当现状读。

---

## 0. 一句话架构

产品有两套主界面，共用同一份 `core/` 与 `utils/`，也共用同一份配置 JSON：

| 后端 | 谁的进程 | 谁不加载 | 起法 |
|---|---|---|---|
| `tk`（配置缺省） | 主进程 = Tk 主窗口 | 主进程绝不 import Qt | `app.py` 正常路径 |
| `qt` | 主进程 = Qt 主窗口（`app_qt.run`） | 不加载 Tk | `app.py:320-324` |

- **一个进程里绝不同时活着 Tk 和 Qt**（共享主线程 → `PyEval_RestoreThread ... GIL is released`
  致命崩溃，`ui/qt_host.py:10-11` 记着原文）。所以 `tk` 后端要用 Qt 时只能起
  `python app.py --qt-host` 子进程；`qt` 后端本来就没有 Tk。
- `qt` 后端里 Qt 是**主进程内的完整应用**（QApplication + 托盘 + 事件循环），不是子进程。
  `ui/qt_host.py` 那条「Qt 在子进程里」的说法只描述 `tk` 后端。

---

## 1. 启动：从 `app.py` 到窗口出现

### 1.1 后端分流

- `_想用Qt主界面()`（`Minecraft迁移工具/app.py:221-235`）：
  - `MCTOOL_MAIN=tk|qt` 环境变量**直接覆盖**配置（`app.py:226-228`），排查时最省事。
  - 否则看 `qt_enabled`（缺省 True，`app.py:233`）。
  - 再看 `main_window_backend`，**缺省是 `"tk"`**（`app.py:235`）——即老用户升级后仍是 Tk 界面，
    要主动切 Qt。
- `app.main()` 先拿单实例锁，持有者才进入 `_运行主界面(instance)`。Qt 可用时把
  `instance` 和重启回调传给 `app_qt.run()`，返回后关闭句柄。
- 若 Qt 已加载又必须回落，`_重启为纯Tk进程()` 以 `MCTOOL_MAIN=tk` 启动新进程后退出。
  避免在加载了 PySide6 的主线程创建 Tk 窗口。

### 1.2 导入期就发生的三件事（改 `app.py` 前必读）

1. `_准备干净临时目录()`（`app.py:110-166`）**在导入期执行**（`app.py:171`）。
   理由（`app.py:9-11`）：任何模块在 import 期调 `tempfile.mkdtemp` 会把结果缓存住，之后再改就晚了。
   否决逻辑在 `app.py:136-144`：`gettempdir()` 在 `%TEMP%` 不可写时会**返回当前目录**，
   于是 cwd 与 `sys.argv[0]` 目录被列为禁区；探针通过后同时改 `tempfile.tempdir` + `TMP` + `TEMP`（`app.py:152-164`）。
2. `--splash-child`：只跑 `ui.splash_qt.run_child`（`app.py:26-31`）。
3. `--qt-host`：只跑 `ui.qt_host.run_host`（`app.py:36-41`）。

### 1.3 `ui/qt_main/app_qt.py` 的 `run()`（按执行顺序）

1. `QApplication.instance() or QApplication(sys.argv[:1])`（`:109`）。
2. `fonts.install(app)`（`:111`）→ 应用图标（`:112-113`）。
3. 导入 `QtTray` 和 `watch_show_requests`。主窗口建好前的唤起请求由 Windows 事件保留。
4. 首次启动问语言（判据 = 配置里**没有** `language` 键，`:120`）：`_ask_language_qt`（`:82-102`，
   QDialog + 中文/English 两个按钮 + `dlg.exec()`）；成功后 `i18n.set_language_qt` +
   `save_raw_config({"language": lang})`（`:126-127`）；失败退 `"zh"`（`:124`）。
5. `i18n.install_qt()`（`:130`）。**不要换成 `i18n.set_language` / `i18n.install`**：
   那两个会往进程里装 Tk 控件钩子（`app_qt.py:6-7` 原文警告；`utils/i18n.py:2726` 的
   `set_language` 会 uninstall + install + 重翻全部，`:2934` 的 `install` 逐个包
   `tk.Label/Button/LabelFrame/Wm.title`）。Qt 走 `set_language_qt`（`utils/i18n.py:3056`，只改内存）
   + `install_qt`（`:3069`，只激活翻译并包 Qt 控件）。
6. `fx.from_config` + `fx.bootstrap`（`:132-136`）→ `_SmoothWheel.set_speed(cfg.get("scroll_speed", 3))`（`:137-141`）。
7. 闪屏：交给 `boot_splash.start()`（读 `splash` 开关、拉起 `ui/splash_qt` 子进程并 `wait_ready`，
   失败返回 `None` 不挡启动；`boot_splash.py:21-38`，调用在 `app_qt.py:145-146`）→ 建主窗口 →
   `boot_splash.finish(handle, t0)` 补足 `SPLASH_MIN_SEC`（`boot_splash.py:18`，`app_qt.py:29` 是别名）
   再 `close()`（`boot_splash.py:41-58`，调用在 `app_qt.py:171`）；细节见 §15。
8. `QtMainWindow()`（`:149`）+ `win.restart_app = restart_app`（`:152`，设置页按名字找这个属性）。
9. 托盘：`QtTray.available()` 为真才建，并 `attach_tray(notify_cb=lambda t, m: _send_toast(t, m) or tray.notify(t, m))`
   （`:156-162`）；有托盘 `setQuitOnLastWindowClosed(False)`，没有则 True（`:163-166`）。
10. 显示主窗口后调用 `watch_show_requests(instance, win)`，进入 `app.exec()`。
    退出事件循环时先禁用监听器、隐藏托盘，再由外层关闭事件句柄。

### 1.4 单实例与「再点一次图标」

- 正式入口的源码版与打包版共用 `utils/single_instance.py`。Windows 内核对象的名称由
  固定前缀和当前进程令牌中的账户 SID 组成，独立于程序路径、临时目录、配置文件和后端。
  闪屏、Qt 宿主和崩溃分析子进程仍在拿锁前分流。
- 只给当前账户授予互斥量的等待权限和两个事件的等待、置位和复位权限。三个对象使用低完整性标签，
  让同一账户下完整性级别不同的进程也能唤起窗口。它们不传递路径和命令，不改变文件或目录权限。
- 普通启动同时等互斥量与 `Accepting` 事件。互斥量可用或持有线程异常退出时接管，
  原进程可接收请求时发送 `Show` 事件并退出。自动复位的 `Show` 事件可以保留主窗口创建前的请求。
- Qt 的 `request_quit()` 确认退出后先发 `shutdown_started`，再保存配置和等待后台线程。
  Qt 的 `aboutToQuit` 也会处理无托盘等退出路径。Tk 在 `mainloop()` 返回时开始交接。
  `begin_shutdown()` 先重置 `Accepting`，收尾后再放锁。此时再次启动会等待交接。
  等待超时（10 秒）或系统调用失败时显示错误并停止本次启动。
- Qt 的 `QWinEventNotifier` 经 `shiboken6.VoidPtr` 接收事件句柄，通知 `show_from_tray()`。
  Tk 的 `tray_poll()` 每 80 ms 检查同一事件，缺少 pywin32 时照常运行。第二个进程无需加载 GUI 后端。
- `tools/test_qt_single_instance.py` 使用随机对象名前缀，避免测试给真实主窗口发送信号。
  临时配置只能隔离数据，无法隔离同一账户的单实例锁。

### 1.5 重启、托盘通知与闪屏

- `app.py` 的 `_启动替换进程()` 给接替进程传 `--wait-for-instance`，最多等 10 秒。
  原进程在启动成功后收尾，正常关闭时显式释放互斥量，强制退出后由系统回收。
  若取消 UAC 或新进程启动失败，原主窗口继续持锁并保留托盘。
- `_send_toast`（`app_qt.py:41-49`）：`winotify`，`app_id="迁移工坊"`、`duration="short"`、`audio.Default`；
  返回 True 表示已弹，好让 `attach_tray` 的 `or` 短路掉托盘气泡。
- 闪屏（`ui/splash_qt.py`）：冻结态 `sys.executable --splash-child`、源码态 `python app.py --splash-child`，
  stdin/stdout 走管道（`:339-358`）；协议 `READY` / `FPS xx.x` / `CLOSED`，父进程发 `close`；
  **1.2s 没等到 `READY` 就 kill 并回落进程内 Tk 闪屏**（`:10-13`、`:37`、`:361-377`）。
  `close()` 只往子进程 stdin 写一行 `close`，不阻塞（`:295-304`）；子进程播完收起动画自己 `app.quit()`（`:228-234`）。

### 1.6 预览入口 `python -m ui.qt_main`

定位：「不碰 Tk 版启动流程、不开托盘/闪屏/单实例锁，纯粹把 Qt 主窗口画出来验证布局与 core 调用」
（`ui/qt_main/__main__.py:2-10`；「不开闪屏」这句已经过期，见下）。相同：插 `_qt` 路径（`:18-22`）、
`QApplication.instance() or ...`（`:39`）、`fonts.install`（`:43`）、`QtMainWindow` + `show` + `exec`（`:49-52`）。
预览入口跳过单实例锁和唤起监听，也不安装语言层、调用 `fx.bootstrap`、设置滚动速度或挂托盘。
`setQuitOnLastWindowClosed(True)`（`:40`）、不挂 `restart_app`、不设 `app.setWindowIcon`；
**闪屏和正式入口是同一套**（`:25` 导入、`:48` `boot_splash.start()`、`:50` `finish()`、`:51` `show()`，见 §15）——
从 `python -m ui.qt_main` 起来的窗口现在也有启动动画。
PySide6 缺失时打印安装提示返回 1（`:32-34`）；正式入口则是**静默回落 Tk**——两者行为不同，别拿预览当验收。

---

## 2. 模块地图（`ui/qt_main/`，38 个 py）

38 个 .py 分四类：入口 2（`__init__` / `__main__`）、正式模块 32（产品代码有 import，含 `app_qt`）、
`*_demo` 演示入口 3（`buttons_fx_demo` / `pulse_demo` / `settings_bg_demo`，产品代码零引用）、
孤儿 1（`star_slider.py`，产品代码零 import，只有测试引用）。
**行数见 `wc -l`**——这列以前写死在表里，18 行集体漂过，别再填回来。

| 文件 | 职责（文件头自述） | Tk 对应物 |
|---|---|---|
| `window.py` | Qt 主窗口顶层框架：布局组装、配置管理、主题切换（含三清单页 + 迁移执行） | `ui/main_window.py` + 一堆 `mw_*` mixin |
| `app_qt.py` | Qt 版应用入口：QApplication、单实例、语言、闪屏、托盘、`restart_app` | `app.py` 的 Tk 分支 |
| `boot_splash.py` | 启动闪屏时序 `start` / `finish`（正式入口与预览入口共用，见 §15） | 无；闪屏子进程 `ui/splash_qt.py` 两边共用 |
| `__main__.py` | 纯预览：只画窗口 | 无 |
| `migration.py` | 迁移/准备两个 worker + `ProgressDialog`（迁移进度对话框，`:183`）+ `log_signal`/`progress_signal`/`finished_signal` | Tk 的 `after` 队列泵 |
| `main_tabs.py` | 清单页签（自绘药丸 + 位图滑动切页） | `ui/rounded_tabs.RoundedTabs` |
| `bottom_bar.py` | 底栏：网络延迟、火花线、置顶、铃铛、免责声明 | `ui/mw_pages` 里日志之后那一条 |
| `history.py` | 历史与回滚窗（`HistoryDialog` + `RollbackWorker` + `PartPickerDialog`） | `ui/mw_migration.action_rollback` |
| `crash_page.py` | 🩺 崩溃诊断独立窗（`CrashWindow` + `CrashWorker`，`QThread()` 不挂 parent）+ `make_crash_link` | 无（Tk 侧还没有这个功能） |
| `settings.py` | 设置窗（五页、即时生效），翻页复用静态壁纸或极光背景缓存 | `ui/mw_settings.py` |
| `settings_widgets.py` | 设置页自绘控件（分段/滑条/步进/选项卡 + 分区卡） | `utils/helpers.py` 那套 |
| `settings_bg.py` | 未设置壁纸时使用的静态极光背景，档位控制装饰密度和光晕 | 无，见 `docs/HANDOFF-settings-bg.md` |
| `backdrop.py` | 主窗口背景图：铺在 central widget 最底层、cover 裁切 + 暗纱，配置键 `main_bg_image`（见 §17） | 无（Tk 侧没有背景图） |
| `popup_backdrop.py` | 弹窗共享主窗口的模糊静帧，支持取景、主题与圆角（见 §17.12） | `ui/qt_host.py` 复用 |
| `messages.py` | 消息中心悬浮抽屉（`MessageDock`） | `ui/message_center.py` |
| `precheck.py` | 迁移前自检 + 二次确认（`show_precheck`/`ask_errors`/`ask_warnings`/`ask_migrate_confirm`） | `ui/precheck_dialog.py` + `ui/dialogs.ask_migrate_confirm` |
| `folder_picker.py` | 可多选文件夹（树形勾选，返回相对 base 的路径） | Tk「原生多选失败后的自绘树形多选」 |
| `preset_menu.py` | 「＋ 常用目录 ▾」分组卡片弹窗（`PresetMenu` / `show_preset_menu`） | `ui/preset_menu.py` |
| `pack_warning.py` | 整合包更新提醒（只能收起不能关） | `ui/pack_warning.py` |
| `log_overview.py` | 日志总览：14px 色条 / 宽时变缩略图列 | `ui/log_overview.py` + `ui/log_minimap.py` |
| `flip_button.py` | 「开始迁移」3D 翻转按钮 | `ui/flip_button.py` |
| `grad_button.py` | 渐变按钮（逐条复刻 Tk 自绘；`click_guard_ms` 默认 300，防连点） | `utils/helpers.create_gradient_button` |
| `look.py` | 外观层：色值 + 整份 QSS + 3D 立体边 | 无一对一文件，数值取自 Tk 实测 |
| `fonts.py` | 字体分层：`role_font`/`hint_font`/`body_font`/`label_font`/`icon_font`/`list_font`/`log_font`/`install` | Tk「逐控件显式写字号」 |
| `switch_row.py` | 一行「开关 + 标题 + 说明」 | `utils/helpers.SwitchRow` |
| `smooth.py` | 滚轮缓动控件族（组合 `qt_big_view` 的混入） | `SmoothScroller` |
| `net_float.py` | 网络浮标 + 延迟曲线窗（`NetFloat`/`NetChartDialog`） | `ui/net_float.py` |
| `toast.py` | 右下角吐司卡片（`ToastHost`） | `ui/toast.py` |
| `tray.py` | 托盘图标和主窗口唤起监听 | `ui/tray.py` |
| `winstyle.py` | 原生标题栏（DWM）+ 图标路径 | `utils/helpers.get_icon_path`（但不能 import 它） |
| `buttons.py` | 按钮显隐/顺序（键 `buttons_hidden`/`button_order`） | `ui/mw_common` |
| `dialog_style.py` | 弹窗统一样式 | `ui/dialog_style` 那套 |
| `list_progress.py` | 清单文本框下面的液态滚动进度条（`ListProgress`，每页一条，绑该框的纵向滚动条） | `utils/helpers.LiquidProgress` |
| `rounded_edit.py` | 圆角单行输入框（描边/圆角/内边距按物理像素自绘；接管三条路径框） | Tk 的 `utils/helpers.RoundedEntry` |
| `star_slider.py` | 星空滑块/渐变文字/卡片（照参考图做的可复用控件） | 无；**主界面未 import** |
| `pulse_demo.py` | 逐字波浪文字 `PulseText`（可 `python -m` 预览） | 无；仅 `flip_button.py:85` 注明「同一套曲线」 |
| `buttons_fx_demo.py` | 按钮特效实验台（`python -m ui.qt_main.buttons_fx_demo`） | 无 |
| `settings_bg_demo.py` | 设置窗背景候选 demo（`python -m ui.qt_main.settings_bg_demo`） | 无 |
| `__init__.py` | 说明两套界面平行；**其列出的 `paths.py`/`lists.py`/`log.py` 已不存在**（docstring 过期） | — |

---

## 3. 主窗口结构（`_build_ui`，`window.py:1196`）

`central = QWidget` + 顶层 `QVBoxLayout`（margins 10、spacing 8，`:1199-1204`）。以下按 `add` 顺序 = 视觉自上而下：

1. **顶栏工具条**（`HBoxLayout`，右对齐，`:1205-1236`）：**三颗**。🩺 `crash_btn = GradientButton(tr("🩺 崩溃诊断"), kind="tool", height=34)`（`:1212`，点它开崩溃诊断窗 `_open_crash_diag:1034`）→ ⚙ `settings_btn`（`:1219`）→ 🌗 `theme_btn`（`:1226`，`click_guard_ms=650` 盖住 600ms 揭示动画，`:1230-1232`）。
2. **红色免费声明条** `warning_banner = look.WarningBanner`（`:1239`；类在 `look.py:729`）。
3. **源路径卡** `SectionFrame("📤 旧版整合包（要迁移出去的源）")`（`:1245`）+ `source_edit = RoundedLineEdit`（`:1255`，自绘圆角框，见 §8）+ 浏览 `src_browse_btn`（`:1262`）+「←填充路径」`copy_btn`（`:1266`）+ `source_status`（`:1276`）。卡片第二行是小链接「诊断这个实例的崩溃 ›」`crash_link`（`make_crash_link` 建在 `:1284-1288`，只读态置灰由 `_sync_crash_link:1060`）。
4. **目标路径卡** `SectionFrame("⬇ 新版整合包（迁移目的地）")`（`:1292`）+ `target_edit`（`:1296`）+ 浏览 `tgt_browse_btn`（`:1300`）+ `target_status`（`:1310`）。
5. **存档名卡** `SectionFrame("存档文件夹名称")`（`:1319`）+ `world_edit`（宽 230，`:1323`/`:1325`）+ 示例（`:1328`）+ `world_status`（`:1332`）。
6. **清单卡** `SectionFrame("清单（三个页共用一个区，点标签切换）")`（`:1337`）：`edit_switch = SwitchRow("主界面编辑")`（`:1346`）→ `pack_warning_bar`（`:1355`）→ `tabs = MainTabs`（`:1363`）→ 三页（`:1382`/`:1401`/`:1425`）→ 页签行右端**三颗**尾部药丸：`pack_pill`(priority 2，`:1440`) / `restore_pill`(1，`↩ 还原清单`，`:1447`) / `apply_pill`(9，`:1452`)，优先级与兜底见 §16。每页文本框下面还有一条液态进度条 `ListProgress`（`_make_list_page:1690`，见 §4）。
7. **操作行** `bottom = HBoxLayout`（`:1542`）：左侧 `dry_run_check`（`:1546`）、`overwrite_check`（`:1553`）；右侧 `action_row`（`:1580`）里的 `history_btn`（`:1560`，高 44）与 `start_btn = FlipButton`（`:1567`，`setMinimumWidth(120)` 在 `:1570`）。
8. **日志卡** `SectionFrame("执行日志")`（`:1461`）：工具栏（`:1466-1485`：`big_log_btn:1466`、`open_folder_btn:1469`、`fail_btn:1471`、`log_hint_label:1480`、`clear_log:1474`）→ `log_text = LogEdit`（`:1496`）+ `log_overview = LogOverview`（`:1508`）→ 脚注（`:1526-1539`：`log_status_label:1527` + `log_full_btn:1534`）。
9. **底栏** `self.bottom_bar = BottomBar(theme, 免费声明)`（`:1593`，挂载 `:1620`）；原 `QPushButton` 置顶键换成 `GradientButton(colors=look.BTN_PIN)`（`:1603-1619`）；铃铛别名 `self.msg_bell = self.bottom_bar.bell`（`:1629`）。

- **顺序要点**：`layout.addLayout(bottom)`（`:1587`）在 `layout.addWidget(log_group)`（`:1589`）**之前**，
  所以视觉上「开始迁移」那一排在日志卡**上面**（`:1588` 注释也这么写）。改布局别凭印象。
- `BottomBar` 由 `net_badge` 状态胶囊、`spark = SparkLine`、`pin_btn`、`bell = QToolButton` 和绝对居中的 `decl` 组成。
  整条高 30。网络探测经 `set_network_status()` 更新，图片/视频背景下状态胶囊切到暗色磨砂底。
  延迟曲线按主题状态色绘制，并以单份历史快照判定曲线和连通状态。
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
  旧的 `rtt_series()` 仍只返回成功值，供 Tk 曲线使用。回归见 `tools/test_qt_net_chart.py`。
- **消息中心不是布局成员**，是 `QMainWindow` 右侧 dock：`addDockWidget(QtCore.Qt.RightDockWidgetArea, dock)`（`:2528`），
  快捷键 Ctrl+M（`:1632`）。

---

## 4. 清单页签 `MainTabs`

- `class MainTabs(QWidget)`（`main_tabs.py:681`），docstring（`:2-17`）自述是「Tk 的 `ui/rounded_tabs.RoundedTabs`
  在 Qt 里的对应物」，并模仿 QTabWidget 的一个子集。
- 内部三件：`_Bar`（`:55`，自绘药丸条 + 长按尾部药丸）、`_Pages`（`:426`）、`_SnapSlide`（`:390`，动画用位图）。
  常量 `BAR_H=44 / PILL_H=34 / RADIUS=12 / SLIDE_MS=170 / PAGE_MS=150 / LONG_PRESS_S=1.0`（`:25-34`）。
- 公开 API：`addTab:703`、`setTabText:727`、`setCurrentIndex:747`、`set_locked:761`、`add_tail:770`、信号 `currentChanged:682`。
- `window._make_list_page`（`window.py:1656`）**只造单页控件**（提示 QLabel → 红色警告 → 可选 `top_widget` →
  文本框 → 液态进度条 → 按钮排 → 可选图例），它本身不认识页签；`MainTabs.addTab(page, label)` 把页收进去（`:1382`/`:1401`/`:1425`）。
- 每页文本框下面一条**液态进度条** `ListProgress`（`list_progress.py:63`）：`_make_list_page` 里 `prog = ListProgress(self.theme, page)`（`window.py:1690`），
  `prog.bind(text_edit.verticalScrollBar(), text_edit)` 绑该框的纵向滚动条；不足一屏时照 Tk 整条填满、不流动。
  换主题时 `_apply_theme` 会一起刷它（见 §8）。回归 `tools/test_qt_list_progress.py`。
- 空清单提示 `EmptyHint`（`window.py:328`）：每页一个，`_make_list_page:1684` 把 `placeholderText()` 挪进悬浮标签，
  避免「点了才消失」的原生占位文字盖住自绘背景。
- 页序与索引：模组 `0`（`:1382`）、config `1`（`:1401`）、其它 `2`（`:1425`），与 `_list_pages()`（`window.py:4563-4566`）一致。
- 每页按钮排由 `_register_button_row`（`window.py:1768`）登记，key 供「界面按钮」显隐/排序复用。
- 「其它文件」页多一个 `top_widget=self._make_conflict_row()`（`:1424`，工厂 `:1731`）——同名文件「覆盖/跳过」行；
  config 页多一行图例（`legend=True`，`:1400`）。
- **切页动画**：`setCurrentIndex:747` → `_Pages.show_page:515`：先 `_snapshot(page)`（`:557`）藏页拍位图，
  `_SnapSlide` 从 `y=+10` 滑到 0，`PAGE_MS=150`（`:542`/`:550`）OutCubic，动画结束才显示真页；选中块另有 `_Bar.slide_to:154` 的 170ms 滑动。
  时长乘 `fx.anim_scale()`（`main_tabs.py:39`），特效关闭时直接到位。
- `window._on_tab_changed`（`window.py:2041`）**只做一件事**：`self.config["list_tab"] = index`；动画全在 `MainTabs` 内。

---

## 5. 日志卡

- `LogEdit`（`window.py:217`，`_SmoothWheel + QTextEdit`）；双击判定 `_dispatch_double_click:230` → 回调
  `_locate_from_log_line:4614`。挂载 `:1496`，`setMaximumBlockCount(_LOG_KEEP + _LOG_TRIM_BATCH)` = **6025**
  （`_LOG_KEEP = 5001` 在 `:456`、`_LOG_TRIM_BATCH = 1024` 在 `:461`；挂载处 `:1501`，放大日志窗同样 `:4086`）。
- 主日志和放大日志共用 `LogOverview`，默认宽 14px，宽度达到 48px 时绘制缩略图。
  `set_theme()` 在换肤截图前立即重画轨道。宽窄模式、视口尺寸或文档修订号变化时先补排版，
  避免快速翻到等长的另一页时沿用上页的错误标记。
  视口框优先取显式 `accent`，通常使用随主题调整的 `card_sel_bar`，Tk 总览条取色顺序相同。
- 主日志通过 `LogEdit.set_target_height()` 和 `minimumSizeHint()` 预留空间。小屏幕上布局可以压缩编辑器，
  保持与总览条等高。固定编辑器高度会让末行落到父容器的裁剪区外。空间不足时，展开日志优先保留翻页按钮。
- `log()`（`window.py:4920`，`@QtCore.Slot(str, str)`，`:4919`）：`secrets.redact` → `session_log.append(save=True)`（`:4934`）
  → 级别配色（`color_map`，`:4939-4947`）→ INFO 子类色走 `ui/log_kinds.classify`（`:4956`）→ `cursor.insertText`（`:4982`）
  → 块 `setUserState(级别码)`（`:4986`，码表 `:4560`）→ 批量裁头（`:4999`）→ ERROR 记失败项（`:5001`）→ 滚底（`:5006-5011`）
  → `_refresh_log_jump` → `_append_big_log` → `_fade_log_block`。
- `SmartLog` 将连续的模拟复制和覆盖合并为一组，满三条折叠，摘要分别计数。
  其他操作、警告和错误会断开分组。展开、放大窗和会话日志保留原始顺序及每条操作。
- `LogProgress` 在迁移和模拟运行时用共享 `FrameAnim` 每 1.4 秒扫亮一次进度文字。
  亮带沿用正文颜色，只改变不透明度，轻档降低明暗变化幅度。文件名保持静态，
  隐藏或关闭特效时停帧，任务结束由 `finish()` 清空。
- 主日志与放大窗的新行共用一条 `FrameAnim`。跟尾时上浮淡入 180ms，同帧最多三行错开 30ms，
  200ms 内超过三行就全部立即显示。零散的迁移日志也可入场。关闭特效、回看旧页或选中文字时直接显示。
  `LogEdit._paint_arrivals` 按当前段落在重绘区内绘制，额外覆盖上下相邻行以容纳跨行字形。不要逐帧改文档前景色，
  以免换行时遗留暗字。`_switch_theme` 在截图前结束入场，再按 `_LOG_ROLE` 更新两个窗口的颜色。
  两个编辑器都使用 `logEdit` 样式。回归见 `test_qt_update_fixes.py`、`test_qt_main_overview.py` 和 `test_qt_smart_log.py`。
- **「↓ 回到底部 / 新日志 N 行」浮标** `LogJumpButton`（类 `window.py:276`，`GradientButton` 子类）：主日志挂 `:1519`、
  放大日志挂 `:4098`；跟尾/未读判定在 `_refresh_log_jump:4861` / `_refresh_big_log_jump:4875`，滚动条 `valueChanged` 走 `_on_log_scrolled`。
- **放大日志窗不另立文件**：`_open_big_log_view`（`:4060`）就地建 `QDialog(self)`（`fit_window(660,420,1000,700)` 在 `:4068`），
  内含 `LogEdit` + `row_with_overview`；单例 `self._log_big_view`，关掉只是 hide、再点复用；刷新 `_refresh_big_log`，
  计数动画 `_update_big_log_count:4129`。
- 配套入口：`_open_full_log:4028`（开会话日志文件）、`_open_log_folder:4044`、`_clear_log:4652`、`_refresh_log_status:4682`。
- 容量：内存 `deque(maxlen=5000)`（`utils/session_log.py:21`，`ui/mw_log.py:417`、`window.py:597` 传 5000）；UI 块上限放宽到
  **6025**，超了由 `_trim_log_head()`（`:5016`）攒满 1024 行才一次裁回 5001（`:5032-5034`）——为的是避开 Qt
  「每插一行裁一行」把 UI 线程占满。所以 5000 个文件的迁移会把阶段标题/自警顶出去，**这不是"吵"，是信息丢失**。
  降噪方案写在 `docs/PLAN-qt-smart-log.md`（**未批准，别当成已实现**）。

---

## 6. 子窗与对话框

| 功能 | 类 / 入口 | 要点 |
|---|---|---|
| 设置 | `SettingsDialog`（`settings.py:391`），入口 `window.py:1004 _open_settings` | 五个页签、改完即生效、只有「✕ 关闭」；单例非模态（`:1025-1029`） |
| 崩溃诊断 | `CrashWindow`（`crash_page.py:378`）+ `CrashWorker`（`:323`），入口 `window.py:1034 _open_crash_diag` | Qt 独有。顶栏 🩺（`window.py:1212`）和源路径卡「诊断这个实例的崩溃 ›」（`:1285`）两个入口；分析在 `QThread` 里跑 `core.crash_analyser`，线程登记在模块级 `_LIVE_THREADS`（见 §9） |
| 历史与回滚 | `HistoryDialog`（`history.py:474`），入口 `window.py:4018 _view_history` | 左列档案、右详情、底部回滚/删除；回滚在 `RollbackWorker`（`:40`）后台跑 `core.migrator.do_restore`；先经 `PartPickerDialog`（`:68`）选类别；`:4026` 用 `exec()` 模态 |
| 消息中心 | `MessageDock`（`messages.py:356`），入口 `window.py:2517 toggle_message_center` | 是 QDockWidget，但 show 时改成浮动无边框 Tool 窗贴右下；`addDockWidget` 在 `:2528` |
| 按钮显隐排序 | 实际入口在**设置窗第 4 页**（`settings.py:1120` 的「🔘 界面按钮」页，表 `_BtnTree:140`，建在 `:1071`） | `window.py:1959 _open_button_prefs` 与 `buttons.py:113 ButtonPrefsDialog` 还在，但**全仓无调用点** |
| 预设目录菜单 | `PresetMenu`（`preset_menu.py:216`）/ `show_preset_menu:764`，入口 `window.py:3022 _open_extra_preset_menu` | 「＋ 常用目录 ▾」自绘分组卡片；原生菜单兜底在 `:3061`；按钮登记在「其它文件」页 `window.py:1417` |
| 自检 / 二次确认 | `precheck.py`：`show_precheck:527`、`ask_errors:503`、`ask_warnings:515`、`ask_migrate_confirm:557` | 被 `window.py:44` 替换进 `migration` 模块属性；调用点 `:3545`（有错误，纯展示）、`:3556`（有提醒，返回 bool）、`:3776-3780`（正式迁移二次确认） |
| 文件夹多选 | `pick_folders`（`folder_picker.py:165`）→ `FolderPickerDialog:43` | 树形勾选，返回**相对 base** 的路径并去掉被祖先覆盖的项；入口 `window.py:2946 _pick_folders_into`，供 `_add_config_dir:2966`/`_add_extra_dir:2975` |
| 整合包更新警告 | `PackWarningBar`（`pack_warning.py:96`，弹窗 `open_dialog:191`） | 只能收起不能关；挂载 `window.py:1355`，收起后入口是页签行 ⚠ 药丸（`:1440`） |
| 网络浮标 / 曲线 | `NetFloat`（`net_float.py:57`）/ `NetChartDialog:977` | 入口 `window.py:2561 _sync_net_float`、`:2604 _toggle_net_float`、`:2625 _open_net_chart` |
| 吐司 | `ToastHost`（`toast.py:253`） | 入口 `window.py:2473 toast()` |

---

## 7. 大视图与差异视图（Qt 与 Tk 用的是同一套类）

- 大视图：`_open_big_view`（`window.py:4213`）→ `from ui.qt_big_view import QtBigView`（`:4230`，类在
  `ui/qt_big_view.py:3607`），构造 `:4246`；同清单单例（`:4215-4225`），打开期间 `_lock_edit("bigview")`（`:4265`）。
- 差异：`_open_diff_view`（`window.py:4519`）→ `from ui import qt_diff_view`（`:4522`）+ `available()` 守卫
  （`:4523`，函数在 `ui/qt_diff_view.py:1175`），类 `QtDiffView:302`，构造 `window.py:4542`。
- **同一套，不是两套**：Qt 主界面与 Tk 主进程用同样这两个类。Tk 侧装窗在 `ui/qt_host.py:176/189`（bigview）、
  `:199/204`（diff），调用方 `ui/mw_qt.py:204/231`。
- **进程差异**：Qt 主界面**进程内直建**（`window.py:4520` docstring 明写「进程内，不需要子进程/pump」）；
  Tk 主进程走 `ui/qt_host.py` **子进程**（`qt_host.py:2-18` 解释：避免 Tk/Qt 共享主线程触发
  `PyEval_RestoreThread` 致命崩溃）。两侧共用 `_make_hooks`（`qt_host.py:59`），Qt 侧在 `window.py:4237`/`:4535` 取用。
- `QtDiffView` 与 `QtBigView` 共享组件（`qt_diff_view.py:20-21` 从 `qt_big_view` 借 `AnimButton/CardDelegate/CardModel/DetailDialog`）。

### 7.1 `--qt-host` 子进程（Tk 后端才用）

- 请求 JSON：`kind=diff|bigview` + `theme` + `result`/`command` 路径（`qt_host.py:20-34`）。
- 结果 JSONL 行：`apply` / `write_back` / `theme_ok` / `close`（`:36-42`），写前过 `utils.secrets.scrub_obj`（`:110-120`、`:139-147`）。
- 子进程内用 QTimer **伪造主进程的** `hooks.after`/`after_cancel`（`:59-92`）。
- **必须** `setQuitOnLastWindowClosed(True)`（`:219-231`）：主进程靠"这个进程还在不在"判断窗口是否开着。
- 父进程看门狗 1.5s 一次，用 `GetExitCodeProcess == 259` + 父进程创建时间防 pid 复用（`:233-295`）；
  命令轮询 300ms 处理 `raise`/`entries`/`language`/`theme`（`:305-374`）。
- 拉起方 `ui/mw_qt.py:320-328`（冻结态 `sys.executable --qt-host`、源码态 `python app.py --qt-host`、
  `CREATE_NO_WINDOW`、stdout 落 `.log`）；退出 `stop_qt_host()`（`:461`，被 `app.py:659`/`:708`/`:858` 调用）；
  临时目录 `tempfile.gettempdir()/mctool_qt_<pid>` + `atexit` 清理（`:278-300`）。
- ⚠ 遗留：`ui/mw_qt.py:118-179` 的 `_pump_qt`/`_flush_qt_deletes` 是「Tk 内 processEvents 驱动 Qt」时代产物，
  `_flush_qt_deletes` 会在主进程 import PySide6（`:173`）；全仓 `_qt_views` 只有过滤/赋值（`:130/143/155`、
  `ui/mw_theme.py:203-210`）**没有任何 append**，所以这段是空转（静态结论，未运行验证）。

---

## 8. 外观层（`theme` / `look` / `fonts` / `winstyle`）

- **主题色唯一来源**：`from utils.theme import LIGHT_THEME, DARK_THEME`（`window.py:23`），
  `self.theme = DARK_THEME if theme_name == "dark" else LIGHT_THEME`（`:550-552`）。`look`/`fonts` 都不自带调色板。
- `_apply_theme`（`window.py:624`）是**唯一总开关**，一次刷**五类**：`setStyleSheet(look.build_qss(self.theme))`（`:627`）
  → 标题栏 `_style_titlebar`（`:646`，调用在 `:631`）→ 逐 `look.SectionFrame`（`:632`）→ `GradientButton` 圆角/禁用面色（`:635`）
  → `ListProgress`（`:638`）→ `RoundedLineEdit`（`:641`）→ `warning_banner`（`:643-644`）。
  新增自绘控件只要颜色取自 `self.theme`，都要在这里补一段 `findChildren(...).set_theme(...)`，否则换主题后停在旧配色。
- `look.build_qss`（`look.py:198`）是**纯函数**：theme dict → 整份 QSS。辅助 `button_rules:163`、`menu_qss:507`、
  `entry_border:148`、`three_d_shades:104`（docstring `:2-14` 声明数值取自 Tk 自绘控件实测）。
- `fonts.py` 只管字号字族：`role_font:38`、`hint_font:45`、`body_font:50`、`label_font:55`、`icon_font:60`、
  `list_font:65`、`log_font:70`、`install(app):75`；基准雅黑 9pt（`:17`、`:21-24`）。
- **自绘圆角输入框** `RoundedLineEdit`（`rounded_edit.py:26`）接管三条路径输入：`window.py:1255`（source）、`:1296`（target）、
  `:1323`（world）。理由（`rounded_edit.py:3-19`）：QSS 的 `border-width`/`border-radius`/`padding` 都按**逻辑**像素取整，
  125% 缩放下描边四边厚度不等（实测左右 1.39、上下 1.24 设备像素），所以描边/圆角/内边距全在 `paintEvent` 里按物理像素画，
  `setFrame(False)` 在 `:43`；QSS 里留了 `[roundedEdit="true"]` 规则让出背景/边框（见 `look.build_qss`）。
- **设置窗静态背景** 优先使用主窗口的模糊壁纸。没有可用壁纸时回退到 `SettingsBg`（`settings_bg.py`）。
  主题、尺寸和设备像素比变化时重建缓存，页签翻页复用整窗底图。
  `fx_level` 控制静态装饰密度。设计记录与性能回归见 `docs/HANDOFF-settings-bg.md` 和 `tools/test_qt_settings_bg.py`。
- `_toggle_theme`（`window.py:666`）：换 theme → `_apply_theme` → `_after_theme_change:895` → 600ms 圆形揭示
  `_play_theme_reveal:693` → `save_raw_config({"theme": ...})`（`:686`）→ toast。

### 8.1 原生标题栏 `winstyle.py`

- `icon_path()`（`:15-32`）：`sys._MEIPASS/1.ico` → 产品目录 `1.ico` → cwd `1.ico`。
  为什么不复用 `utils.helpers.get_icon_path`：原文「那个模块顶层 import tkinter,Qt 进程不能碰（会把 `_tkinter`
  拉进来,还会多花 0.26s 启动）」（`:19-20`）。
- `style_window_hwnd(hwnd, dark=False, round_corners=True)`（`:36-64`）只做四件 DWM 事：
  `DWMWA_USE_IMMERSIVE_DARK_MODE(20)`（`:51`）、`DWMWA_CAPTION_COLOR(35)` 深 `0x202020`/浅 `0xF0F0F0` 按 BGR 拼（`:52-58`）、
  `DWMWA_TEXT_COLOR(36)` 深 `0xffffff`/浅 `0x000000`（`:59`）、`DWMWA_WINDOW_CORNER_PREFERENCE(33)=2` 圆角（`:60-61`）。
- 为什么要显式写底色字色：「只把 immersive dark 设回 0 不会恢复浅色标题栏(DWM 对第一次的 dark 有粘性)」（`:49-50`）。
- ⚠ 原文：「不要给窗口加半透明 / 无边框:窗口一旦是 layered,DWM 会跳过自己的弹出 / 关闭 / 最小化动画
  (实测"窗口啪一下就没了")。所以保持原生框,只改标题栏配色。」（`:7-8`）。
- 异常一律静默返回 False（`:9`、`:63-64`），界面退回系统默认外观。

---

## 9. 线程模型（worker → 主线程）

- 口径在 `ui/qt_main/migration.py:4-7`：Tk 用 `root.after` 队列泵，Qt 用 **Signal**（worker 子线程 `emit`，
  AutoConnection 自动排队回主线程）。**绝不能在 worker 线程里碰控件。**
- `MigrationWorker(QObject)`（`migration.py:20`）：`log_signal(str,str)`（`:24`）、`progress_signal(int,str,float,str)`（`:28`）、
  `finished_signal(bool,str)`（`:30`）、`@QtCore.Slot()` `run`（`:52`）。
  为什么信号参数用 `str` 不用 `object`（`:26-27`）：`object` 在部分 PySide6 版本要先 `qRegisterMetaType`。
- `PrepareWorker(QObject)`（`:88`）：`finished_signal(object)`（`:96`）回 `{"plan","disk"}` 或 `{"error"}`（`run:103` 起）。
- 装配（`window.py:3712-3719`）：`PrepareWorker` → `moveToThread` + `started.connect(worker.run)` + 结果连到**绑定方法** `self._on_prepared_slot`（`:3723`）；
  迁移那套同形（`MigrationWorker` 装配在 `:3803-3808`）。
- `RollbackWorker` 同一套（`history.py:40-65`）；`history.py:6` 明说与 `migration.py` 同一线程模式。
- **第四种后台任务：`CrashWorker`（`crash_page.py:323`）**，崩溃诊断窗专用。它和上面三套有一处关键差异：
  `QThread()` **不挂 parent**，线程对象登记在模块级 `_LIVE_THREADS`（`:60`，加入在 `:704`，`thread.finished` 时 `_forget_thread` 移除），
  窗口销毁**不能**带走还在跑的线程——Qt 删 running QThread 会 abort 进程（`crash_page.py:16-18` 记着这条）。
  只回传纯数据 dict/list，不把 `Log`/`Finding` 对象带过线程边界（`:324-327`）。回归 `tools/test_qt_crash_page.py`。
- `window.log` 为什么标 `@QtCore.Slot(str, str)`（`window.py:4919-4920`）：为被 `QMetaObject.invokeMethod`
  从后台线程跨线程调用（扫描线程报错走这条路），理由在 docstring `:4922-4925`；worker 日志走 `log_signal` → `log` 正常信号连接。
- **反面证据 1**：`Q_ARG(object, ...)` 在 PySide6 报 `Unable to find a QMetaType for object` →
  扫描结果改用 `Signal(object)` `_scan_done`（`window.py:514-515`，连接 `:530`、`emit` 在 `:4345`）。
- **反面证据 2**：网络探测**能把结果序列化成 str** 才敢用 `invokeMethod`（`window.py:2536`、`:2553-2555`）。

---

## 10. 动画与帧

- Qt 使用 `ui/qt_frame_anim.py` 的 `FrameAnim`。同窗补间共享一个时钟，用 `QVariantAnimation` 计算插值。最后一个动画结束或控件销毁时释放时钟和计时器精度。Tk 的 `FrameLoop` 使用 Tk 事件循环，两者不能在同一进程中创建窗口。
- `ui/qt_scroll_clock.py` 的 `DisplayClock` 按所在窗口的屏幕刷新率排帧，`utils.anim.FPS_CAP=0` 表示跟随显示器。Windows 优先用高精度等待计时器，创建或调度失败时回退到 Qt 精确定时器。测量应使用真实事件循环，区分滚动条更新、绘制和 Qt Quick 的 `frameSwapped`。
- 主界面、设置、历史详情、模组展开与项目切页的快照用 `TransitionInput`。仅在快照显示期间监听本窗口。收到快照区域内的滚轮和鼠标按下，或收到按键、触摸时，先显示真实控件，再由 Qt 正常分发同一个事件。不要另外补发一次滚轮。隐藏时清理定时器和快照。
- 回归见 `tools/test_qt_main_widgets2.py`、`tools/test_qt_settings_bg.py`、`tools/test_qt_main_history_parity.py`。第一格滚轮须从窗口派发到目标控件才能覆盖切页时的命中问题。

### 10.1 滚动缓动继承链

- `ui/qt_big_view.py` 的 `_SmoothWheel` 放在 Qt 基类前，表格和列表必须设 `ScrollPerPixel`。默认每格 48 逻辑像素，112 ms，读取 `scroll_speed` 档位。连续输入沿用速度，轻微反滚时消掉旧方向余量，缩短滚动范围时同步收回目标和速度。帧间隔抖动按屏幕周期平滑。触控板像素事件直接跟手，到边界才交给外层。
- `ui/qt_main/smooth.py` 组合设置滚动区、文件夹树、消息列表、NBT 字段表及只读日志。迁移明细和区块操作日志使用 `SmoothLogText`，按三行高度滚动。区块日志用文本光标追加纯文本，只在底部跟尾，达到 2,000 行上限时用可见字符保持阅读位置。编辑字段表筛选前先终止惯性。
- `_SolidListView` 只用于实色背景的视口，滚动时检查样式刷新是否关闭了背景填充。有视频或图片背景的主清单和执行日志继续使用透明视口。主卡片的独立滚动曲线见 §19。跨页、反向、触控板和滚动结束测试见 `tools/test_qt_scroll_regressions.py`、`tools/test_qt_list_scrolling.py` 和 `tools/test_qt_frames_and_scroll.py`。

---

## 11. 配置契约（最容易踩死的地方）

### 11.1 两边的 `save_config()` 不对称

- **Qt 按登记范围合并**。`window.py` 将内存配置和控件现值交给 `core/config_schema.py`
  的 `qt_write_plan()`，只写入 `QT_MEMORY_KEYS | QT_RENDERED_KEYS`，控件现值优先。
  `_persist_config()` 调用 `save_raw_config()`。
- **Tk 是全量重建** 40+ 键、没有 `dict(self.config)` 底（`ui/main_window.py:744-815`），写盘
  `atomic_json(CONFIG_FILE, config, indent=4)`（`:819-820`）。**配置键的权威列表就在这里**（注释 `:804-805`、`utils/config.py:65-69`）。
- `save_raw_config` 本身是读-改-写保留式：`merged = load_raw_config(); merged.update(dict(data))` + `atomic_json`（`utils/config.py:72-76`）。

### 11.2 后果（三个真实陷阱）

1. Qt 的 `self.config` 是启动快照加上运行期修改。只有写入范围内的键可能覆盖进程外的编辑。
2. 设置窗经 `_apply_settings()` 更新主窗配置再保存。像 `ui_gpu` 这样的内存键缺少登记时，
   当前窗口可能显示新选项，但重启后会丢失。语言切换另有 `save_raw_config({"language": lang})`。
3. 旧键 `extra_defaults` 在 `_merge_legacy_extra_defaults` 中合并进「其它文件」清单后
   单独清为 `[]`，不进入常规写入范围。

### 11.3 启动读了哪些键

`self.config = fx.from_config(load_raw_config())`（`window.py:540`），`__init__` 里紧随其后读：
`language`（`:545`）、`theme`（`:550-552`）、路径与开关 `source`/`target`/`world`/`dry_run`/`overwrite`/`extra_conflict`（`:555-563`）、
`close_action`（`:564`）、`edit_enabled`/`blank_exit_edit`（`:589-590`）、`pack_warning_collapsed`（`:1358`）、
`list_tab`（`:1429`）、`start_btn_feel`（`:1568`）、`buttons_hidden`/`button_order`（`:1801-1802`，`_register_button_row` 时用）、
`toast_on`（`:2494`）、`msg_click_outside_close`（`:2526`）、`net_float_on`（`:2563`）、`silent_background`（`:3584`）、
`start_countdown`（`:3591`）。另有 `net_float_size/shadow/dock`（`:2565`/`:2583`）、`online_tags`/`big_view_view`（`:4247`/`:4249`）、
`diff_view`（`:4544`）等在**建子窗口时才读**，`confirm_migrate` 在迁移前读（`:3775`）。
滚轮档位和 GPU 偏好分别在 `apply_config_speed()` 与 `ui.qt_gpu._startup_mode()` 首次使用时读盘。
`window.py` 里**没有** `scroll_speed` 覆盖逻辑（`:853` 现在是主题揭示动画）；这个键只在设置页落地时写（`:1155-1157`）。

### 11.4 所以「加一个新配置键」要怎么做

- 键必须进 Tk 的 `ui/main_window.py save_config()` 全量列表，否则用户下次在任何地方改设置就会把它抹掉
  （这条是仓库硬约束，见根 `AGENTS.md`）。
- 同步更新 `core/config_schema.py` 的 `TK_SAVE_KEYS`。Qt 主窗经 `save_config()` 写的键还需
  加入 `QT_MEMORY_KEYS` 或 `QT_RENDERED_KEYS`。独立落盘可用 `save_raw_config({...})` 单键写。
- 启动后要立刻读（`load_config()` 之后马上），晚读会被别处的 `save_config()` 用默认值写回。

---

## 12. 测试

- 跑法：`python tools/run_all.py`（全量）/ `python tools/run_all.py qt_main`（只跑文件名带 `qt_main` 的）
  （`tools/run_all.py:11-14`）。筛选是**文件名子串**（`测试目录.glob("test_*.py")` + `if 关键字 and 关键字 not in p.name: continue`，`:28-34`、`:71`）。
- **每个测试文件独立进程**：含 `TestCase` 走 `python -m unittest <module>`，老式冒烟脚本直接当脚本跑（`:42-44`）；
  `cwd=tools`、`PYTHONIOENCODING=utf-8`、`MCTOOL_LANG=zh`（`:40-41`、`:49`）；单文件超时 300s（`:25`）；全过退出码 0（`:95-102`）。
  理由（`run_all.py:4-9`）：Qt 测试各建 QApplication/主窗并 monkeypatch 全局，同进程会「单跑通过、全量随机挂」。
  **不要拿 `unittest discover` 当 CI 信号。**
- Qt 测试硬要求：`offscreen` 必须在 import PySide6 **之前**设 —— **28 个**文件设了
  `QT_QPA_PLATFORM=offscreen`（绝大多数用 `os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")`，
  `tools/test_qt_scroll_regressions.py` 直接赋值），所以不需要真实显示器/可见窗口。
  （`tools/test_qt_*.py` 共 **29 个**：28 个设了 `QT_QPA_PLATFORM`，只有 `test_qt_fallback.py` 不建 Qt 窗口；
  注：`test_qt_boot_splash.py` 也设了 `setdefault` 以防路径里碰 Qt。）
  `QApplication` 单例统一 `QtWidgets.QApplication.instance() or QtWidgets.QApplication([])`（如 `tools/test_qt_frames_and_scroll.py:35`、`tools/test_qt_win.py:27`）。
- 配置必须隔离：`MCTOOL_CONFIG` 指向临时目录 + `_testcfg.use_config`（`tools/test_qt_fallback.py:9-21`），历史目录也指临时目录。

### 12.1 `test_qt_*` 按用途分组

- **平台 / 宿主契约**含 `test_qt_single_instance`（多进程竞争、异常退出和唤起）、
  `test_qt_fallback`（Qt 回落、启动失败、提权取消、重启交接、强制 Tk）、
  `test_qt_win`（`fit_window` 尺寸钳制，离屏跑）、`test_qt_scroll_regressions`（Qt 必须绝不被 import 进 Tk 应用进程）。
- **主界面 parity**：`test_qt_main_parity`、`test_qt_main_lists_parity`、`test_qt_main_input_parity`、`test_qt_main_links_buttons`、
  `test_qt_main_settings_parity`、`test_qt_main_history_parity`、`test_qt_main_completion`、`test_qt_main_pack_warning`、
  `test_qt_main_edit_sfx`、`test_qt_main_message_center`。
- **外观与自绘控件数值**：`test_qt_main_look`（含常态/聚焦同宽断言；基准图 `_dctest/accept/shots/tk_main.png`）、`test_qt_visual_parity`、
  `test_qt_main_widgets`（toast + flip 按钮离屏渲染）、`test_qt_main_widgets2`（SwitchRow/MainTabs/BottomBar 文案与顺序）、
  `test_qt_star_slider`、`test_qt_frames_and_scroll`、`test_qt_update_fixes`、`test_qt_main_overview`。
- **新功能专项（2026-11~12 新增的 8 个）**：`test_qt_backdrop`（主窗口背景图 / 半透明 `_GlassLayer` / 取景偏移 / 透明切页快照）、
  `test_qt_boot_splash`（闪屏时序/最短时长/开关关闭时不碰 Qt/预览入口顺序）、
  `test_qt_crash_page`（崩溃诊断窗与 `CrashWorker`）、`test_qt_list_progress`（清单液态进度条）、
  `test_qt_preset_menu`（「＋ 常用目录」）、`test_qt_rounded_edit`（圆角输入框，100/125/150/200% 下的描边厚度）、
  `test_qt_settings_bg`（静态缓存复用、控件动画、DPI、主题、档位与翻页）、`test_qt_click_guard`（`GradientButton` 连点守卫 300/650ms）。

---

## 13. 14 条坑（会再踩）

1. **Qt 进程不能 import tkinter**，也不能 import 顶层 import tkinter 的模块（`ui.mw_common`、`utils.helpers`）：
   `ui/qt_main/buttons.py:11`、`look.py:13`、`settings.py:56`、`winstyle.py:4-5`、`app_qt.py:12-13`。
   共享主线程 → GIL 致命崩溃，是这套结构存在的**唯一原因**。
2. **`tk()` 不能做成模块级常量**：它取屏幕缩放（`_dpr()` 在 `grad_button.py:42`，`tk()` 在 `:55`），
   导入时 `QApplication` 可能还没建。
3. **信号必须连到 `self` 的 Slot 方法，不能连 lambda**：lambda 没有接收对象，Qt 判不出排到哪个线程，
   会直接在 worker 线程执行 → 越线程碰界面（`window.py:3808-3811` 全连绑定方法，`:3719` 同理）。
4. **`list`/`None` 不能用 `invokeMethod` + `Q_ARG(object)`** 回主线程（PySide6 报 `Unable to find a QMetaType for object`），
   改走 `Signal(object)`（`window.py:514-515`）。
5. **一次物理点击会依次送给被点控件和它的每一层祖先**，应用级 `eventFilter` 会看到同一次点击好几遍 →
   必须记 origin 并在事件循环转一圈前跳过（`window.py:2362-2366`、`_clear_press_origin:2379`；`messages.py:660` 的
   `eventFilter` 同理要排除主窗口自己，见 `:703` 的注释）。
   第二道闸是按钮自己的防连点：`GradientButton(click_guard_ms=300)`（默认值 `grad_button.py:169`，判定 `_in_click_guard:328-331`，
   守卫期内的按下整个吞掉），主题按钮单独放宽到 650ms（`window.py:1232`），开始迁移按钮另有 300ms 守卫（`window.py:3462-3466`）。
6. **`grab()` 的位图通常没有 alpha 通道**，直接 `DestinationOut` 擦出来是黑的；必须先铺 `ARGB32_Premultiplied` 画布（`window.py:727-728`）。
7. **窗口不要加半透明/无边框**（`winstyle.py:7-8`）：一旦 layered，DWM 会跳过弹出/关闭/最小化动画。
8. **控件级 `::item` 样式表会让 `QStyleSheetStyle` 接管 item 绘制**，`Qt::BackgroundRole`/`ForegroundRole` 失效，
   分组行必须自绘（`settings.py:90`）。
9. **`QPainter` 必须先显式 `NoPen`**：只设画刷时，默认画笔会给轨道和圆钮描 1px 浅色边（`switch_row.py:173-176`）。
10. **复用 `ensure_app` 会连带把 `quitOnLastWindowClosed` 改成 False**，主界面调完必须恢复，
    否则「切一次主题后关窗退不出程序」（`window.py:899-910`）。
11. **`QtDiffView` 不能传 `parent=self`**（普通 QWidget 会被画进主窗口而不是弹出来）；**`hooks` 不能给 None**
    （图标懒加载/动画都走 `hooks["after"]`，给空就静默失效）（`window.py:4529-4535`）。
12. **滚轮缓动混入必须写在前面**（反过来 Qt 自带 `wheelEvent` 先命中）、`QAbstractItemView` 必须 `ScrollPerPixel`、
    `QPlainTextEdit` 不能套这个混入（单位是行，按像素会一次滚几十行）（`smooth.py:16-20`）；
    `SmoothTree` 空树时 `sizeHintForRow(0)` 返回 `-1`，不能写 `or 20`（`-1` 是真值）（`smooth.py:44-49`）。
13. **`valueChanged` 不能做信号对信号连接**（PySide6 6.12 直接 `RuntimeError`），且 `frame_ms` 必须传**顶层窗口**，
    否则子控件被强制原生化（`ui/qt_frame_anim.py:22,25-26`）；动画期间不 `hold()` 就被 15.6ms 粒度卡回约 64fps
    （`utils/anim.py:238`，项目里已踩三次 `:248-250`）。
14. **描边宽度不能只在一个状态上改**：`QTextEdit#modListEdit/#configListEdit/#extraListEdit` 的聚焦描边
    从 1px 变 2px，会把内沿让出 1 *逻辑*像素；125% 缩放下 1 逻辑像素 = 1.25 设备像素、四边取整不一致，
    看起来像整个文本框（连同半透明面板里的背景图）向右挪了一截（2026-12-06 用录屏逐帧量出来的：
    卡片/壁纸零位移，只有描边那一列从 34 变 34–35）。正确做法：**常态与聚焦同宽**（都 2px），
    用「border + padding」凑出与通用 1px 规则相同的内容盒，聚焦只换颜色；
    `look.py` 的 `#modListEdit, #configListEdit, #extraListEdit` 常态规则与 `:focus` 规则就是照这个写的。
    注意别用 `padding: 1px` 直接改——那会真的把文字推 1px。


---

## 14. 已知遗留 / 待验证

- `ui/qt_main/__init__.py` 的模块清单（docstring `:12-17`）已过期：`paths.py`（`:14`）、`lists.py`（`:15`）、
  `log.py`（`:17`）三个文件**目录里不存在**（这三块都在 `window.py` 里），照抄会写出死路径。
- `buttons.py:113 ButtonPrefsDialog` 与 `window.py:1959 _open_button_prefs` 全仓无调用点（真入口在设置窗第 4 页）。
- `star_slider.py` / `pulse_demo.py` 是独立可预览控件，**主界面未 import**（`pulse_demo` 只被 `flip_button.py:85` 注明同曲线），用途待定。
- `ui/mw_qt.py:118-179` 的 `_pump_qt`/`_flush_qt_deletes` 空转（见 §7）。
- `grad_button.py` 的 `_corner_paint_color` 按 `backdrop.is_active_for(self.window())` 判断当前窗口。主窗和弹窗的壁纸都需要让出按钮圆角。
- 未亲读、只按结构推断的项：`star_slider` 的预期用途、`pulse_demo` 是否会挂到「开始迁移」按钮。

---

## 15. 启动闪屏：两个入口共用一份（2026-11-29）

- `ui/qt_main/boot_splash.py` 是**唯一**的启动闪屏时序：`start()` 拉起独立进程并返回
  `(句柄, t0)`，`finish()` 补足 1.5s 最短时长再 `close()`。正式入口 `app_qt.run` 和
  预览入口 `python -m ui.qt_main` 都必掉用这两个函数（`start` → 建窗口 → `finish` → `show`）。
- 踩过的坑：预览入口 `__main__.py` 以前**整段没有闪屏**，从 `python -m ui.qt_main` 起来的
  Qt 窗口永远看不到启动动画——用户报的「Qt版启动动画没了」就是它（配置里
  `main_window_backend` 还是 `tk`，说明用户走的是预览入口，不是 `app.py`）。
- `SPLASH_MIN_SEC` 现在定义在 `boot_splash`，`app_qt.SPLASH_MIN_SEC` 只是别名。
- 回归测试：`tools/test_qt_boot_splash.py`（时序、最短时长、关掉开关时不碰 Qt、预览入口顺序）。

---

## 16. 尾部药丸溢出 &「↩ 还原清单」（2026-11-29）

- **「↩ 还原清单」**（`window.py:3196 _restore_archive_lists`，药丸在 `:1447` 登记）：应用过档案后
  （`_applied_lists` 有值）才显示。它把**档案里那份**三清单重铺回主界面，**路径一个字不动**；
  和「↩ 还原到应用前」不同——那颗退的是应用前的界面快照（连路径/存档名一起退）。
  别把两者合掉，语义不一样。
- **药丸优先级**（`main_tabs.py` `TailHandle.priority`）：窗口放不下时按数字从小到大省掉，
  同优先级从右往左。当前 pack=2 / restore=1 / apply=9。主入口的优先级必须最大。
- **两条兜底**：省到只剩一颗还放不下时，按可用宽度等分压缩（下限 40px，见
  `layout_items`），文字走 `_tail_text` 的右端省略。所以最小窗口下主入口是「被压窄 +
  可能带 …」，不是「被裁掉/点不到」。
- **`setTabText` 必须调 `_sync_tails()`**：清单条数一挂上去标签就变宽，可用宽度骤降。
  以前不重算，实测 858 宽的窗口里主入口只剩 1.4% 可见。加标签文字的任何新路径都要顾这条。
- **已知下限**：药丸区窄到 46px 以下时 40px 的压缩下限兜不住（右边缘越界）。主窗口最小 720
  ⇒ 药丸区约 240，走不到；只有把 MainTabs 嵌进更窄的宿主时才会。见 `layout_items` 的注释。
- 回归测试：`tools/test_qt_main_widgets2.py`（MainTabs 几何/压缩/省略/条数重算）、
  `tools/test_qt_main_lists_parity.py` 的 `TailPillFitTests`（真窗口最小宽四种组合、1100 宽、
  条数 0→456、英文 1000）。
## 17. 主窗口背景图（2026-12-06 ~ 12-07）

设置里选一张本地图，整窗铺在面板后面。核心实现在新建的 `backdrop.py`（初版不改 `look.py`/`main_tabs.py`，后续面板半透明、区段标题去方板、圆角底与透明切页快照同步改了 `look.py` / `main_tabs.py` / `rounded_edit.py` / `grad_button.py` / `settings.py` / `app_qt.py` / `__main__.py`，**没有改 `window.py` 布局结构**）。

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
| `settings.py` | 外观页「主窗口背景图：」+ 选择/清除 + 文件名；`_set_background` 写配置并 `apply_to_all` |
| `grad_button.py` | `_corner_paint_color()`（见 17.3） |

配置键 `main_bg_image`（空串 = 纯色底）。**`apply_to_all` 里除了 `save_raw_config` 还要同步 `win.config`**：
主窗口和下次打开的设置窗都要读到新值。背景路径单独落盘，不在主窗口的 `QT_WRITE_KEYS` 中。
Tk 侧只在 `ui/main_window.py` 的 `save_config()` 里加了这个键（`self.main_bg_image`），不认也不画——
它的作用是**别让 Tk 保存时把它抹掉**。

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

图是 cover 铺满的，用户没法决定「露画面的哪一块」。加两个滑杆（设置 →「🎨 外观与启动」→
「水平取景：」/「垂直取景：」），配置键 `main_bg_offset` = `[水平, 垂直]`，各 -100~100，0 = 居中。

- **为什么滑块能挪的只有一截**：cover 保证图在两个方向都 ≥ 窗口，多出来的那一段叫 overflow；
  某一轴刚好等宽时那一轴 overflow = 0，滑块怎么拖都不动，属正常（不是 bug）。
- **缓存里存整张图，不裁**：`Backdrop._scaled()` 现在返回 cover 放大后的整张位图（按 devicePixelRatio
  放大并 `setDevicePixelRatio`），不再 `copy()` 居中裁切。位置在 `_draw_pos(pm)` 里算：
  `over = pm.width()/dpr - self.width()`，`dx = -over * (0.5 + 0.5 * off_x/100)`，纵向同理。
  这样拖滑块只重绘、不重缩放 —— 一张 8K 照片重缩放要几十毫秒，跟着滑块拖会卡。
- **落盘时机**：`SliderRow` 是 Tk 同款的「松手才回调」（`settings_widgets.py:348-351`），所以
  不存在拖动过程中每像素写盘的问题。`backdrop.apply_offset(x, y)` 写配置 + 同步 `win.config` 快照，
  `set_offset_all(x, y)` 只改画面（探针或将来做拖动预览时用）。
- **读回来**：`install()` 装图时就 `set_offset(*current_offset())`，重启保持上次取景。
- **」居中」按钮**：`_center_bg()` 两个滑杆归零再 `_on_bg_offset()`；判据是 `_cfg['main_bg_image']`
  非空（不能用控件 `isEnabled()` —— 无图时滑杆被禁用，按钮就永远点不动）。
- **Tk 侧**：`ui/main_window.py` 读 `main_bg_offset` 并放进 `save_config()` 的全量列表，只负责保存时不丢。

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
- 长边最多 512 像素的预乘 RGBA 画面做一次高斯模糊。每个弹窗沿用主窗取景，按自己的尺寸、设备像素比和明暗主题缓存合成图。平移取景只更新构图，隐藏释放窗口缓存。换文件、清除或视频失效时清掉旧帧。设置页翻页共用这张图。
- `QtMainWindow.eventFilter` 在菜单首次初始化时准备透明外沿，在显示对话框、菜单时接入背景。嵌套弹窗沿父链找来源。独立 `qt_host` 的卡片窗从本地文件读取图片或静音解码一帧视频，成功、失败、超时或关窗即释放播放器，`HostFilter` 负责附属对话框与菜单。系统文件选择框保持原生。
- 无边框确认卡、常用目录、消息抽屉和提示消息用 `popup_backdrop.brush()` 填原有圆角轮廓。菜单使用临时透明样式，悬停提示通过 `look.tooltip_body()` 留出阴影区域。历史动画快照和延迟图表用 `paint_under()` 对齐底图。诊断结果的过渡仅覆盖滚动视口，存档编辑器的菜单、区块编辑表格和地图分别在自身轮廓内绘制。
- 回归见 `tools/test_qt_popup_backdrop.py`、`tools/test_qt_card_surface.py`、`tools/test_qt_crash_page.py`。可在 Windows 使用 `QT_SCALE_FACTOR=1.25` 检查分数缩放，`MCTOOL_TEST_CARD_GPU=1` 启用桌面卡片用例。

历史窗口只截取档案和日志的前景，滑入、放大与还原时把静帧固定在原位置。右栏快照需保留透明角，渲染时只传 `DrawChildren`。长日志测试在动画结束且追加批次完成后核对内容，避免把长帧补偿误判为丢行。

Windows 上父窗口的 `grab()` 可能读到已经丢弃的 OpenGL 子画布内容。诊断结果入场途中切换模式时，从已有的卡片切片和进度合成当前帧。检查 GPU 过渡时，使用子画布的 `grabFramebuffer()` 对照实际绘制。

## 18. 放大查看的存在性检测（2026-12-16）

- `ui/qt_big_view.py` 先在后台分批返回文件状态，再由 `core/scanner.iter_mod_details` 处理详情和图标。16 个及以上现存 JAR 复用差异扫描的 spawn 进程逻辑，每批 8 个，进程不可用时在工作线程续扫。联网标签放在本地详情之后。关闭或重检会取消旧轮次，已经发出的旧信号也按取消标记丢弃。
- `app.py --qt-host` 在源码模式下必须检查 `__name__`。spawn 会继承命令行，以 `__mp_main__` 重放入口，不能重复启动宿主。卡片是 QListView，要用 `indexAt` 查视口，调用表格的 `rowAt` 会使原有异常兜底刷新整份清单。
- 回归见 `tools/test_qt_big_view_scan.py`。离屏滚动探针（400 个各含 1200 个占位文件的 JAR、4 个缺失项，8ms 定时）间隔 p95 从约 70ms 降到约 9ms。真实整合包、动态背景开启时的桌面滚动手感仍待实机验收。

### 放大查看和联网搜索的卡片双击（2026-12-27）

Qt 主界面可能沿用系统双击间隔（本机 500 ms）。`qt_big_view._CardClicks` 只把原生 DblClick 当作第二次按下。同一条目的两次按下间隔 ≤175 ms、位移 <6 个逻辑像素，且第二次仍在原卡片松手才打开详情。第一次单击立即切换选中状态，放大清单在双击成立时还原原有勾选。滚动、拖动、隐藏、刷新列表或点击操作图标会中断配对。回归见 `tools/test_qt_big_view_clicks.py` 和 `tools/test_qt_mod_style.py`。

## 19. Qt 卡片、模组详情和联网搜索（2026-12-16）

- 2026-12-27 联网搜索按本地 JAR 识别。默认搜索带上条目路径，清单未完成扫描时相对路径按实例的 mods 目录解析。修改搜索词后仅按关键词查。每个平台先核对文件，再回退到文字候选，先匹配的平台会显示在等待页。卡片按精确、元数据、疑似分级，默认不选中。
- 头部显示包内版本，卡片的发布版本来自已核对的文件，最新版本按加载器和游戏版本筛选。包内声明冲突、平台发布文件名和 ID 可在卡片悬停提示中查看。Modrinth 项目资料仅在 ID 一致时复用。相关测试见 `tools/test_qt_mod_identify.py`、`tools/test_qt_mod_style.py`。
- 放大查看工具栏的「联网搜索」与右键详情共用 DetailStack。双击 Modrinth 卡片或点击「项目详情」在搜索面板内切换到 `ui/qt_project.py` 的 ProjectPage，临时收起宿主导航。Esc 先返回搜索并保留筛选、选中和滚动位置，再返回列表。CurseForge 双击仍打开主页。
- 从工具栏直达「联网搜索」时，`qt_big_view.DetailStack.open_item(online=True)` 在显示前选好目标页，避免卡片展开和内层淡入同时绘制。返回搜索时，`OnlineSearchDialog.projectChanged` 先让宿主恢复页签和返回按钮的布局，再显示原生结果列表。
- 描述和图库共用项目数据。`qt_project._ProjectTags` 统一处理 HTML 和 Markdown 混排中的嵌入内容。支持的 YouTube 视频显示为点击后才打开的链接，过滤脚本、样式和其他嵌入框，代码示例保留原文。外部横幅无法自动加载时保留可点击的链接，图片加载范围仍按下文限制。
- `qt_project_versions.py` 的版本表和更新日志共用游戏版本、加载器两个筛选器。初始条件来自搜索，项目内调整不回写。请求键为 `("versions", page, (mc, loader))`，换条件清分页和阅读位置，丢弃旧条件的迟到响应。列表每页十条，往返恢复选中行和滚动位置，日志按版本顺序跨页。
- 版本表点「查看日志」、双击一行或按回车进入相应日志，正文只在打开时排版。底栏展示唯一主文件（只有一个文件或只有一个 primary），仅支持复制 Modrinth CDN 的 HTTPS 文件链接，不自动下载。行图只缓存当前页，换列宽、数据、主题或缩放后重绘。描述、版本表、时间线和日志沿用 `_SolidListView` 的实底滚动优化，样式变更后需保留视口背景填充。
- 项目图片只自动加载 Modrinth CDN 的 `/data/` 路径和 `i.imgur.com` 的 HTTPS 图片直链，禁止跳转，仍限制下载大小和解码像素。正文保留徽标外层的链接和作者指定的显示尺寸。图床不可用时显示可点击链接，重试成功后原位恢复。
- 项目页使用 `qt_project_art.py` 的日夜像素山谷和 `PageEntrance`。标准档往前 210 ms，返回 180 ms，日志换版本 165 ms。目标完成布局后在主题底色上渲染一次，快速切换、输入、换主题、缩放和隐藏会释放快照。内嵌返回搜索时，等宿主页签和返回列表按钮恢复布局后一起过渡，滚动条按先前位置恢复。独立搜索窗口只覆盖内容页。特效关闭时直接切换。
- 版本与日志翻页在当前请求完成后再播放过渡。切走、修改条件或迟到的旧响应不再触发动画。日志时间线只缓存当前页各行的当前状态，换数据或主题时清理。版本与加载器下拉列表按像素滚动，收起时滚轮经过不改变筛选。
- `qt_frame_anim.draw_slide` 仍支持原来的纵向数值偏移，横向传 QPointF。切页和翻图共用 `translate_slide`，位移保留到物理像素内的小数。切页中滚动会立即收掉快照。图库用预乘透明层按比例混合两张图，连续折返从最后画出的帧接续，结束或隐藏后释放。回归见 `tools/test_qt_project.py`、`tools/test_qt_frames_and_scroll.py` 和 `tools/test_qt_mod_style.py`。
- `qt_project_media.py` 在工作线程读首帧，GIF 和动态 WebP 将压缩数据交给界面线程的 QMovie。图文区只播放可见的动图。图库首次进入时加载当前和相邻图片，离开后停止预取。正文和日志共用一组缓存，图库独立，分别限制 12 项、64 MiB，随项目关闭释放。测试见 `tools/test_qt_project.py`。

- 放大查看和差异扫描共用 `qt_big_view.DetailStack`。右键、双击和信息图标在原窗展开，返回按钮或 Esc 收回。保留列表实例、筛选、勾选和滚动位置。标准档展开 230 ms，收回 170 ms。只截取离开的页面，目标页实时绘制。展开时通过遮罩减少不可见区域重绘，中途返回前必须先清掉遮罩。差异行的 `path` 是备注，详情定位要用 `jar_of`。
- `SmoothCards.enable_card_surface()` 在 `stack.addWidget(cards)` 之后调用。Qt Quick 子窗和列表共用父控件，按 viewport 的位置和大小对齐，避免把滚动区的祖先和其他控件升级为原生窗口。列表处理命中、滚动条和模型。原生子窗转发鼠标和滚轮，快照期间由原委托绘制，结束时只恢复当前过渡暂停的子窗。直达搜索时要兼顾结果比展开动画先到的情况。
- `ui/qt_card_surface.py` 的 `CardMotion` 每格 78 逻辑像素，默认曲线 130 ms，连续输入叠加，反向立即清除余速。跨行时才补充新纹理。`ui/CardSurface.qml` 按纹理实际像素尺寸显示，运动时保留小数偏移，停稳后将行顶对齐设备像素并关闭平滑采样。卡片常态和悬停描边 1 物理像素，选中 2 物理像素。
- 放大查看和差异窗口共用 `CardWindow`。壁纸与 `main_bg_offset` 来自 §17.12 的静帧。详情、联网搜索和迁移档案沿用该来源。内嵌详情、搜索和项目页面透出外层底图。卡片展开、返回与页签切换用 `popup_backdrop.page_snapshot()` 只移动前景，避免重复裁剪壁纸和短暂的矩形纯色底。
- Windows 的 Direct3D 11 原生子窗调整尺寸后，Quick 抓图仍透明，桌面却可能把卡片间隙合成为黑色。启用壁纸且子窗支持 8 位 alpha 时，`Surface._sync_wallpaper` 从 `PopupBackdrop.render()` 按视口物理坐标裁出固定底图。仅底图或取景矩形变化时更新，滚动只移动卡片行。其他后端启用壁纸时由原视口绘制。实机验收需在项目页调整窗口大小后返回搜索，检查卡片间隙和列表底部。
- Quick 惯性滚动每帧更新内容偏移、滚动条值与进度。差异窗口在按下时先停住惯性，再按当前位置判断图标点击。弹窗不等待主窗口的视频帧。失焦主窗口的按钮待机装饰仍与本窗视频帧合并刷新，另有 24 ms 定时器兜底。回归见 `tools/test_qt_card_surface.py`、`tools/test_qt_scroll_regressions.py` 和 `tools/test_qt_backdrop.py`。
- 缺 Qt Quick、离屏运行或 `MCTOOL_CARD_GPU=0` 时由 QWidget 绘制。打包仍需包含 QML 文件和 Qt Quick 模块。设置 `MCTOOL_TEST_CARD_GPU=1` 后运行 `python tools/test_qt_card_surface.py` 可验证桌面路径。另见 `tools/test_qt_big_view_clicks.py`。
- Qt 模组差异窗口默认 1040×580，最小 900×480，`fit_window` 按鼠标所在屏幕的可用区域限制尺寸。搜索框随宽度伸缩，差异统计可换行。
- `qt_big_view.CardDelegate` 的静态行图在 QWidget 和 Qt Quick 间复用。放大查看首屏与搜索结果整行错峰上移淡入，每帧只改位置与透明度。滚动时结束入场动画。惯性滚动期间 Quick 只记录最新的悬停位置，停稳后重新命中一次，按下和拖动仍实时转发。悬停时底板和文字同步上移，图标放大回弹，点击区域仍在 `action_rect()`。
- Qt 和 Tk 设置页已移除特效强度选项，仍兼容历史配置。工具栏渐变按钮的扫光、按压回弹使用固定时长。`ModTabBar` 选中底色滑动跟随特效档位，键盘选页直接落位。页签静止时按 `tabRect` 定位，中途反向从当前矩形接续。Qt 主界面可直接构造放大查看、详情和搜索窗，各窗显式设置 `1.ico`。
- `ui/qt_mod_style.py` 负责缺图占位、像素山景、页签指示条和搜索空态。搜索只创建卡片视图，排序和下载信息由 `SearchModel` 管理。首次切到联网搜索须先显示并排版新增的面板再截取画面。搜索进度和放大镜共用帧时钟，切走暂停。Tk 叫起的 `--qt-host` 仍需在子进程初始化 `utils.fx` 档位。
- 关键词搜索失败时可保留旧列表。重新识别本地文件时先清空旧的核对结果，文件被替换后不得继续显示旧匹配。空结果保留 MC 版本和加载器，改条件由用户决定。来源计数按当前结果计算，图标、版本和下载链接按批次更新。取版本失败时卡片提示保留脱敏原因。
- Qt 和 Tk 共用 `utils/secrets.py` 的中转配置与优先级。设置页的「自定义中转」不回填令牌，保存或清除仅改密钥文件中的一对字段。「测试」在个人 Key 输入为空时检查当前线路。参见 [中转部署说明](DEVELOPMENT.md#部署-cloudflare-worker)。

## 20. 区块管理与存档写入（2026-12-16）

- 地图比例表示每个逻辑像素对应的方块数。普通预览在 `count_chunks` 读取文件头时保留每区域 128 字节的区块分布。比例 ≥16 时按 8×8 区域拼成总览，不再逐区域查盘。筛选或导入来源未提供分布时，工作线程只补读可见区域的文件头。总览只表示区块存在性，缩回近景后沿用原来的 Y 和模式。
- 中景 z2/z4/z8 的缓存读取和解压在 `ChunkTerrainWorker` 内，地图平移时移除离开视野的任务。底图与大选区的总览分别限 64 MiB，刷新、换维度时作废。重新预览可发现外部新增的区域文件。回归用 `python -B tools/run_all.py qt_chunk` 与 `python -B tools/run_all.py mca_scan`。

- 地图上方的 Y 控件只影响预览。「仅此层」与「洞穴」互斥，「地表」恢复普通模式 Y=319，视角和选区保留。切层期间淡色显示同一维度上次可见的地形。当前视野无可见方块时会提示，淡色参考图不计入新层缓存。切换维度或重新预览会丢弃参考图。
- Y 控件用 8 ms 单次计时器合并输入。拖动时允许正在绘制的一批完成，随后直接处理最新高度。切层以视野中心优先，每批最多 4 个区域，按区域通过 `progress` 回传当前缩放的像素。Qt 主线程保留最近 64 张贴图，键包含缩放和文件指纹，换维度或重新预览时清空。普通模式高于区域最高方块时可复用顶视图。
- `regionNeeded` 在等待期间去重，收到像素后允许换缩放时再次请求。交互切层的一批区域结果先在窗口暂存，整批完成后一次性提交，避免跨区域选区线分段更新。窗口忙时照常排队，解除忙态后启动。切层、重新扫描或清除当前地图时取消旧批次，并忽略其迟到的结果。

- 主窗口的 `_open_chunk_manager` 在点击「⛏ 区块管理」时加载 `chunk_page.ChunkWindow`。预览、执行各自使用后台线程和独立维度缓存。扫描来源成功后显示只读来源地图，并清除旧的目标选区，防止误删或导出。
- 删除、导出、导入均先预览计划，零个可操作区块时不启动写入线程。遇到目标坏槽会跳过相关区域。默认导入只写空位置，地形、实体、POI 任一已存在就整块跳过。覆盖时源中缺少的组成部分保留目标原值。
- 删除和导入可选「先备份」，目录须在目标世界和来源维度之外。先保存完整旧区域及关联的 `.mcc`，再次使用目录时创建独立快照。导出会合并并覆盖同坐标，不自动备份。保存失败时可能已写入部分文件，恢复见 [MCA 模块说明第 7 节](MCA_MODULE.md#7-备份与手动恢复)。
- Qt 的偏移单位是方块，X、Y、Z 都要是 16 的倍数。垂直移动包括地形、实体、兴趣点，超出源高度范围的非空区段会导致整块跳过。注意自定义维度高度、模组坐标和同世界内复制产生的重复 UUID。
- `maprender.render_key` 统一管理地图缓存版本。v3 兼容 DataVersion 5009 的大端字节数组，地图和缩略图共用旧版连续位解码。旧缓存自动失效，空白区域可记入缓存，后台渲染错误写入日志。
- 区块窗口使用局部深浅色卡片和地图工具栏。坐标框选以区块为单位，支持减选、加选和定位。撤销栈只记录当前目标地图的 32 步选区编辑，整次拖动合并为一步。快捷键只对地图生效，重新扫描成功或换维度后清空。导出不重扫源世界。
- 选区文件的 JSON / CSV 读取与原子保存走 `_SelectionFileWorker`，只交换坐标，具体格式见 [MCA 模块说明](MCA_MODULE.md#选区编辑与复用)。文件损坏不会替换原选区。扫描可取消，真实写入仍需确认且无法撤销。
- 工作线程的 `finished` 回调先等线程结束再释放 worker 和衔接后续任务，避免连续导出时与延迟析构竞争。地图的延时贴图请求跟随控件销毁。
- 回归见 `tools/test_qt_chunk_page.py`、`tools/test_qt_chunk_selection.py` 和 `tools/test_mca_*.py`，本轮采用临时世界。下一步在离线副本中核对跨维度导入、结构和村民位置，并用同一批备份演练手动恢复。
