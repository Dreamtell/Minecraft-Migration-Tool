# Minecraft迁移工具 接手简报（覆盖 12-14 ~ 12-21，12-22 核对）

> 前情见 [HANDOFF-antigravity-2026-12-13.md](HANDOFF-antigravity-2026-12-13.md)。本文由 9 个 agent 通读 12-13 之后全部 136 个提交（含合并、PR）+ 当前工作区后合并；独立核对环节因额度失败未跑完，12-22 已由主 agent 对关键结论逐项回查代码与 git（见第 8 节末「核对记录」），并实跑 `test_mca_filters` + `test_source_hygiene` 复核。

## 1. 一句话现状

当前分支是 `feature/qt-update-fixes`，HEAD 为 52ff19f。本地比 origin 多 2 个纯文档提交（ff2cd04、52ff19f），都没推送。origin/main 在 3cb9609 合并到 73a5138 为止，所以 a2f9057、ff2cd04、52ff19f 这 3 个提交还没进 main。main 上另有 30f804c（tk-update-fixes），本分支没有，两边已分叉，不能快进。本地 `main` 停在 94931d1，落后 155 个提交。

认领方面只剩 **codex-settings-bg**，且已转 STALE（12-22 22:31 实查：22 小时无心跳，任务名「Qt 设置窗静态背景重设计与性能验证」）。`git diff --name-only` 实查有 13 个实质改动文件，与它看板认领范围完全一致（含 bottom_bar.py、window.py、test_qt_main_widgets2.py、test_qt_visual_parity.py）。它 12-21 23:41 留话称验证通过（`run_all qt` 51 文件 1195 项、settings_bg+gpu 32 项、i18n_hints 2 项），但改动至今未提交。其余 18 个 M 文件经查只有 CRLF 换行差异、没有实质 diff、没人认领；8 个 `??` 文件是临时产物（`_bench_preview.py`、`_chunk_window.png`、`_hb.txt`、`_qt_out.txt`、`_real_map_montage.png`、`_runall.txt`、`_test_out.txt`、`_test_v.txt`）。

## 2. 12-13 遗留事项的去向

| 编号 | 事项 | 现状 | 证据 |
|---|---|---|---|
| A | AI 视频生成网关阻塞（503/401） | 不明 | 12-13 之后没有相关提交，`gen_anime_video.py` 不在仓库 |
| B | 生图 `/images/edits` 404 | 不明 | HANDOFF-antigravity-2026-12-13.md:38 仍是最后记录 |
| C | Toast 文字像素渗进主界面 | 仍未解决 | 12-14 后 qt_main/toast.py 只有 64b56d1、cee7c07 两次提交，都没涉及像素问题；test_toast.py:19、diag_toast.py 测的是 Tk 版 `ui/toast.py`，与 Qt 版无关 |
| D | 按钮特效接入/总开关 | 部分 | Holo/Radar 已由 d33c75c 接入 window.py；8 款方案仍只在 buttons_fx_demo；ba6c9b3 删掉 fx_seg 后，界面上已没有办法关闭 Holo/Radar |
| E | 崩溃诊断遗留（ACTION_HANDLERS、外链、path_edit、三条规则输入、loader=None、5 条未移植） | 部分 | PhysX_64 的采集侧已打通（3929b37 把 LAUNCHER_LOG 纳入 collect_logs，logs.py:312-318），命中仍取决于日志里是否出现规则要找的文本；`ACTION_HANDLERS = {}`（crash_page.py:65）；path_edit 仍是 QLineEdit（:855）；STDERR/WIN_EVENT 只有手动拖入才有输入 |
| F | 积压未提交、全量测试、PreToolUse Hook | 部分 | 当时的积压已提交（3929b37/d33c75c/a931c01）；12-16 `_runall.txt` 记录 71 个文件全过，12-21 codex-settings-bg 留话称 `run_all qt` 51 文件 1195 项通过（自述，基于其未提交工作区）；测试文件现有 97 个（glob 实查），此后无全量记录；Hook 没有实现 |
| G | 失焦时视频是否暂停 | 已解决 | 失焦不暂停，只在隐藏、最小化、fx=off 时暂停（backdrop.py `_should_play`；a2f9057；test_qt_backdrop_fixes.py:408-412） |
| H | test_mca_filters 变红 | 已解决 | 12-22 实跑确认：test_mca_filters 55 项 + test_source_hygiene 3 项 = 58 项全过；原因是测试本身写错，`_parse_filter` 不要动 |
| I | 规则数旧口径残留 | 仍未解决 | crash_page.py:11 写「55 条」；test_crash_rules.py:4 写「48/12」；运行口径是 79 条 |
| J | core/mca「零引用、无界面入口」 | 被取代 | d33c75c 接入区块管理窗口，chunk_page.py 在函数内延迟 import |

## 3. 12-14 ~ 12-21 变更

同一功能反复微调的，只写最终状态。

### 3.1 Qt 主界面与视频背景
| 日期 | 主题 | 做了什么（含根因） | 关键文件 | 数字或测试 |
|---|---|---|---|---|
| 12-16 | 视频/动图背景入库 | 用 QMediaPlayer + QVideoSink + `_VideoWorker` 解码。没用 QVideoWidget，因为它是原生 HWND，会盖住纱层。YUV 转 RGB 用 ctypes 调 swscale（期间释放 GIL）。两个播放器交叉接力循环，不挂音频 | backdrop.py | 常规窗口 32.0→60fps，最大化 26.3→60fps |
| 12-16 | 多媒体依赖 | 根因：便携 `_qt` 精简版 PySide6 会遮住完整安装，FFmpeg DLL 也找不到。修法：`add_dll_directory` 并一直持有句柄；打包去掉 `--paths _qt`，构建后校验 DLL | qt_main/__init__.py、打包_命令行.bat | — |
| 12-16 | 视频遮罩 | 先去掉，后恢复。最终 `VIDEO_VEIL_ALPHA=40`，图片仍用 120；输入框底色统一为 `panel_color` | backdrop.py、rounded_edit.py | PANEL_ALPHA=170 |
| 12-18 | 换肤扩散 | 有 GL 视频层时，用 CompositionMode_Source 写前景，并把纱层置 0；启动即设 Fusion；拆出 theme_transition.py；`qt_palette.apply_palette` 只做增量重着色 | theme_transition.py、qt_palette.py | 标准 400ms / 全开 560ms，防连点 620ms |
| 12-19 | 日志面板与视频 | 视频下日志底色与清单同为 170 alpha；`video_log_colors` 按纯黑和纯白两种极端帧估算，把分类色修到 4.7:1；图片背景仍用 230/246 | backdrop.py、window.py | 新增 1 个测试 |
| 12-20 | 失焦掉帧 | 根因：Win11 进程失焦后可能忽略 timeBeginPeriod。改为视频播放期间通过 `SetProcessInformation` 设 IGNORE_TIMER_RESOLUTION；失焦时空闲装饰降到约 30Hz | backdrop.py、grad_button.py | a2f9057 提交时自述最后一次降频未复跑；12-21 后续工作区自述 `run_all qt` 1195 项通过（未由本文作者复跑） |
| 12-20 | 昼夜像素风景 | 新增 window_art.py，Qt 和 Tk 共用，只画在空白处；启用自选背景时隐藏列车 | window_art.py、qt_scenery.py、tk_scenery.py | 9 组风景，最小 100×26 |

### 3.2 GPU 加速
| 日期 | 主题 | 做了什么 | 关键文件 | 数字或测试 |
|---|---|---|---|---|
| 12-16 | 视频 OpenGL 合成 | `video_gl.VideoLayer` 在 GPU 上做颜色转换和遮罩；视频帧只请求 1×1 的背景角落更新 | video_gl.py | OpenGL 3.3；`MCTOOL_VIDEO_GPU=0` 回退 |
| 12-18~20 | 卡片 Qt Quick 合成 | QListView 仍负责模型和命中，可见行做成纹理交给 CardSurface.qml。最终状态：每格 78px，CardMotion 是 130ms 梯形曲线；同行滚动只改 offset（real）；D3D11 改走 DirectComposition 合成；容器父控件改为 `view.parentWidget()` | qt_card_surface.py、CardSurface.qml | 14+10+106ms，等效 70ms 匀速 |
| 12-20 | `ui_gpu` 分档 | auto 档：卡片、档案、地图、视频；on 档再加日志、切页和揭示动画。软件驱动或初始化失败时回退 QWidget 绘制 | qt_gpu.py、qt_gl_canvas.py、log_motion.py | 日志分片 128px，每视口 24MiB；档案缓存 40 行 |

### 3.3 滚动与动画基础设施
| 日期 | 主题 | 做了什么 | 关键文件 | 数字或测试 |
|---|---|---|---|---|
| 12-16 | `_SmoothWheel` | 指数缓动换成 Hermite 曲线；用 `_sw_sync` 修复日志追加时滚动位置被抢 | qt_big_view.py | 0.112s / dt 上限 24ms |
| 12-18 | DisplayClock | 用 CreateWaitableTimerExW 高精度计时，每个顶层窗口共用一个 `_FrameClock`；刷新率取 `screen().refreshRate()`；`draw_slide` 处理亚像素平移 | qt_scroll_clock.py、qt_frame_anim.py | 24–1000Hz |
| 12-19 | 首帧与长帧 | 利用闪屏等待时间做离屏 grab 预热；FrameAnim 前 32ms 遇到长帧会限步 | boot_splash.py、qt_frame_anim.py | 预热门槛 0.12/0.04s；累计延长 ≤90ms |
| 12-20 | TransitionInput | 根因：快照还在显示时第一格滚轮被吞。现在收到输入就先结束快照，再正常分发同一个事件 | qt_frame_anim.py | — |

### 3.4 放大查看 / 模组卡片 / 差异窗口
| 日期 | 主题 | 做了什么 | 关键文件 | 数字或测试 |
|---|---|---|---|---|
| 12-16 | 放大查看扫描 | 先返回文件存在性；JAR≥16 个时用子进程解析；查视口用 `indexAt` | qt_big_view.py、scanner.py | p95 约 70→约 9ms |
| 12-16 | 双击判定 | 系统双击间隔是 500ms，连续勾选会误开详情。改为自己按时间戳判定 | qt_big_view.py | 175ms，位移 <6px |
| 12-16 | 卡片悬停 | 改过四版，最终：底板和文字一起上移约 2px，图标单独回弹 | qt_mod_style.py | 行高 78 |
| 12-18~19 | DetailStack 原窗详情 | 只快照离开的页面；卡片标题升到横幅位置，越位 6px 后回弹；动画期间关闭外层布局 | qt_big_view.py | 打开 230 / 收回 170ms |
| 12-19 | 差异窗口 | 按 (modid, 加载器) 配对；批量选择只作用于搜索结果；图标改到后台线程解码 | qt_diff_view.py、diff_window.py | 旧方案 413 个图标约 50s；新方案 32ms 轮询 |

### 3.5 区块 / 地图（core/mca 与 chunk_page）
| 日期 | 主题 | 做了什么 | 关键文件 | 数字或测试 |
|---|---|---|---|---|
| 12-16 | 扫描、取色、渲染入库 | scan/terrain/maprender，用 spawn 多进程 | core/mca/* | 502 区域：header 计数 0.14s；冷渲染 9 区约 7.5s |
| 12-16 | 区块管理窗口 | chunk_page 4112 行（12-22 实查），非模态单例，延迟 import core.mca | chunk_page.py | 懒渲染每次 ≤24 区 |
| 12-16 | 写入安全 | 新增 backup.py、relocate.py；默认整块跳过已占用位置；先写 .mcc 再替换 .mca；缓存键升到 v3 | backup.py、relocate.py、ops.py | 暂存 8MiB 后落盘 |
| 12-16 | 选区读写与 Y 切层 | selection_io 支持 JSON 和 CSV；HeightCache 每 16 层一段；同一批区域的结果整批提交 | selection_io.py、height_render.py | 撤销 32 步；HeightCache 256MiB |
| 12-16 | 菜单与九个工具 | 编辑、交换、字段编辑、热图、求和，写入前强制备份 | chunk_tools.py、editor.py | +1302/-53 |
| 12-16 | 关窗与总览 | 关窗后不再派发渲染；比例≥16 时用 header 位图拼出总览 | chunk_page.py、scan.py | 每区域 128 字节位图 |

### 3.6 迁移核心与回滚
| 日期 | 主题 | 做了什么 | 关键文件 | 数字或测试 |
|---|---|---|---|---|
| 12-14 | GIL 卡顿 | 根因有两个：zipfile 解析占住 GIL；worker 逐条 emit 导致事件积压。改为子进程解析，日志由 `_MigrationUpdates` 分批派发 | scanner.py、migration.py | 16 个起用子进程 / 每批 8 个；每轮 ≤32 条 / ≤3ms |
| 12-16 | 配置单一真理源 | 根因：以启动快照整份回写，用户手删的键会复活。改为 `qt_write_plan()` 只写自己拥有的键 | core/config_schema.py | test_config_schema 17 项 |
| 12-19 | 迁移计划与影响预览 | `_plan_actions` 定出 add/replace/keep/conflict，只移走计划内的 retire；`verify_plan`/`verify_item` 复查指纹 | migration_plan.py | sha256 按 1MB 分块读 |
| 12-19 | Forge 版本占位符 | 遇到 `${file.jarVersion}` 改读 MANIFEST | scanner.py | 缓存版本 2→3 |
| 12-16/19 | 回滚 | 只认 `.migrate_backup/rec_<id>`；新增 restore_plan 预览；被替换的世界先另存到 `.migrate_backup_recovery-*` | restore_plan.py、migrator.py | 预览 ≤500 行 |

### 3.7 崩溃诊断
| 日期 | 主题 | 做了什么 | 关键文件 | 数字或测试 |
|---|---|---|---|---|
| 12-16 | 规则扩展 | 新增 5 项静态检查、通俗解读和 `--crash-analyse` 独立进程；修复 `(?i)` 拼接后的静默失明 | extended.py、mod_health.py | 规则 55→79；140/140 |
| 12-19 | 提速 | 新增 runner.py，子进程用 `python -c` 导入；每个 JAR 只打开一次 | runner.py、mods.py | 启动约快 250ms |
| 12-18~19 | 界面 | 窗口改为蓝色主题；揭示过渡、分帧排版和错峰上浮；滚轮步长随可见高度变化 | crash_page.py | 揭示 240ms / 入场 410ms；步长 72~128px |

### 3.8 Modrinth 联网搜索
| 日期 | 主题 | 做了什么 | 关键文件 | 数字或测试 |
|---|---|---|---|---|
| 12-19 | 搜索动画 | 像素放大镜 `_SearchLens`；搜索失败时恢复原选中项 | qt_mod_style.py | 1560ms 周期 |
| 12-19~20 | 项目详情 | 最终是嵌入搜索面板的 ProjectPage；版本页和日志共用筛选；图片白名单含 cdn.modrinth.com/data/ 和 i.imgur.com | qt_project*.py、mod_search.py | 每页 10 条；图片 ≤6MiB / 1600 万像素；缓存 12 项 / 64MiB |

### 3.9 迁移历史与执行日志
| 日期 | 主题 | 做了什么 | 关键文件 | 数字或测试 |
|---|---|---|---|---|
| 12-16~18 | 历史窗重设计 | 搜索、筛选、分批追加日志；配色改回从主题推导的灰蓝 | history.py | 每批 96 行 |
| 12-19~20 | 档案滚动与缩放 | `_ZoomTransition` 分批排版；修复 `self.window` 遮蔽 `QWidget.window()`；`set_records()` 不再把记录塞进 item role | history.py | 210ms；每格 100px |
| 12-19 | SmartLog | 连续文件记录折叠、分页、LogProgress；模拟复制和覆盖合并计数；进度文字呼吸，最终只改不透明度 | smart_log.py | 3 行起折叠；每页 100 行；周期 1400ms |
| 12-19 | 新行入场 | 不再改文档颜色，改用 `_paint_arrivals` 绘制 | window.py | 180ms，最多 3 行 |
| 12-19 | 迁移通知 | Qt 和 Tk 共用 migration_notice，区分模拟运行与正式迁移 | migration_notice.py | — |

### 3.10 主题 / 设置 / 按钮 / 提示
| 日期 | 主题 | 做了什么 | 关键文件 | 数字或测试 |
|---|---|---|---|---|
| 12-16 | 删除特效强度 | fx_level 只作为历史偏好被读取 | settings.py、mw_settings.py | — |
| 12-16 | 自定义强调色 | 按钮保留独立配色；选中项固定白字，底色混黑 | accent.py | 对比度 ≥4.5 |
| 12-18 | 设置页重设计 | 自适应导航、分组搜索、半透明卡片、`_BtnTree` | settings.py | 新增 8 个测试 |
| 12-18 | qt_motion | 收窄为按钮按下、输入框聚焦、进度完成、拖放四类，颜色固定为蓝 | qt_motion.py | #60a5fa / #2563eb |
| 12-18 | 提示框与消息中心 | 圆角 9px + 透明外沿；归属沿 parentWidget 链判断；抽屉改为 Tool 窗滑动 | look.py、messages.py | 淡入 120ms |
| 12-18 | 按钮重绘 | FlipButton 正面加光晕和内阴影；崩溃诊断按钮改为蓝面板加波形图标 | flip_button.py、grad_button.py | — |

### 3.11 启动与单例
| 日期 | 主题 | 做了什么 | 关键文件 | 数字或测试 |
|---|---|---|---|---|
| 12-16 | spawn 子进程 | `freeze_support`、`_IS_MP_CHILD`；`--qt-host` 只在 `__main__` 时处理 | app.py | — |
| 12-19 | 闪屏 | 像素山谷，帧率跟随刷新率 | splash_qt.py | 600×352，4~33ms |
| 12-20 | 单实例 | 用 `Global\Dreamtell.MinecraftMigrationTool.<SID>` 互斥量加 Accepting/Show 事件，取代 tendo 和 QLocalServer | utils/single_instance.py | 交接超时 10s；Tk 每 80ms 轮询 |

### 3.12 测试、协作与文档
| 日期 | 主题 | 做了什么 | 关键文件 | 数字或测试 |
|---|---|---|---|---|
| 12-16 | agent_board | 看板与 CLAUDE.md；写文件前必须查看板，收工逐文件核对 | agent_board.py、AGENTS.md | 45 分钟无心跳为 STALE |
| 12-16 | 测试范围 | 按风险选择；日常全量指 `run_all.py qt` | AGENTS.md | — |
| 12-19 | run_all | 多关键词取并集，支持 `--list`、`-j`、`-v` | run_all.py | 默认并发 4 |
| 12-18 | Quick 原型 | 独立的 QuickCards 原型和测速 | tools/qt_quick_cards.py | 600 个模组 |
| 12-18 | 资源 | 视频 main.mp4 入库，`*.mp4 binary` | assets/backgrounds | 28,991,015 字节 |
| 12-21 | 开发者指南 | DEVELOPMENT.md 和文档导航；REFACTOR-AUDIT 为 12-16 快照 | docs/DEVELOPMENT.md、docs/README.md | 244 行 |

## 4. 被推翻的做法（以下以「现在」为准）

- **JAR 解析**：以前用 3 个线程；现在 ≥16 个 JAR 且从非主线程发起时，用 spawn 的单 worker 进程，每批 8 个。
- **卡片滚动**：一整张 → 1/2 张 → 2/3 张 → 70px/84ms → **78px/130ms 梯形曲线**。ArchiveListWidget 现在是每格 100px。
- **视频失焦**：失焦**不暂停**；降频的对象是装饰按钮（约 30Hz）。
- **视频遮罩**：先去掉 → 恢复为 40。日志面板在视频下改用 170 alpha 并修正分类色。
- **qt_motion**：全覆盖、青绿色 → 只保留四类反馈，固定蓝色。
- **强调色**：按钮跟随强调色被撤回，选中项固定白字。
- **详情页**：独立 DetailDialog → 原窗 DetailStack；Modrinth 的 ProjectDialog → 嵌入式 ProjectPage。
- **单实例**：tendo + QLocalServer → 按账户 SID 命名的内核对象。
- **配置保存**：整份快照回写 → `qt_write_plan`。**AGENTS.md 仍写「权威列表在 main_window.save_config()」，与此冲突。**
- **日志入场**：逐帧改 alpha → 用 `layout.draw` 绘制。
- **设置窗背景**：a2f9057 是动态星空加 GPU 画布；**工作区未提交改动正在改成静态玻璃极光**，HANDOFF-settings-bg.md 已降为历史记录。合入前两种说法并存。
- **REFACTOR-AUDIT 的「main 无 core/mca」「领先 34 提交」**：已过时，origin/main 已有 core/mca。

## 5. 关键技术结论（12-14 后新增）

- 从 GUI 进程起子进程一律用 spawn。源码模式下子进程以 `__mp_main__` 身份重放入口，所以 `--qt-host` 要判断 `__name__`。崩溃分析、闪屏、`--qt-host` 都要在拿单例锁之前分流。
- QThread 解决不了 GIL：纯 Python 的重活放到进程里。`core/scanner.py` 必须在函数内导入 i18n，避免子进程加载 tkinter。
- 子控件不能调 `winId()`。`createWindowContainer` 不要挂在 viewport 下；`enable_card_surface()` 要在 `addWidget` 之后调用。`QWidget.grab()` 截不到 Quick 子窗，快照前先 `suspend()`。
- Windows 精确定时器可能退化到约 15.6ms，所以 DisplayClock 用 `CreateWaitableTimerExW(0x2)` 加 QWinEventNotifier，destroyed 之后再 CloseHandle。
- 栅格后端对纯平移的 drawPixmap 会取整，亚像素平移要加 `scale(1, 1.00000001)`。动画中途换端点时，要在 QSignalBlocker 内操作。
- 不要用 `self.window` 存主窗口。`ensure_app` 会设 `setQuitOnLastWindowClosed(False)`，主界面不能用。
- 新配置键要同时登记 `TK_SAVE_KEYS` 和 `QT_MEMORY_KEYS`/`QT_RENDERED_KEYS`。一次性迁移标记要显式写盘清除。
- `ui_gpu` 改了要重启才生效。排障用 `MCTOOL_UI_GPU`、`MCTOOL_{CARD,HISTORY,MAP,VIDEO,LOG,ANIMATION}_GPU=0`。桌面验收设 `QT_QPA_PLATFORM=windows`、`MCTOOL_TEST_CARD_GPU=1`、`MCTOOL_UI_GPU=1`。
- 迁移指纹 `_stamp=(size, mtime_ns, ino, ctime_ns)`，覆盖或移走时再附 sha256。执行阶段不能扩大批准时的移走集合。
- 区块 NBT 编辑只改类型化的叶子，不整块回写 SNBT。区块存在的判定：偏移高 24 位 ≥256 且长度低 8 位非零。偏移导入会保留实体 UUID，同一世界内复制会产生重复。
- 单例按账户 SID 隔离。`MCTOOL_CONFIG` 隔离不了锁，测试要用随机对象名前缀。
- QTextCursor 的位置按 UTF-16 计算；LogOverview 的缓存键要包含 `document().revision()`。
- 用 `@property` 加 setter 的同名 def 会被重复定义检查误报，统一改用显式 `property(get, set)`。

## 6. 当前未完成与风险

- **未提交改动（codex-settings-bg 认领，已转 STALE）**：共 13 个实质文件——settings_bg.py（+180/-527，现 265 行，静态玻璃极光）、settings.py（+24/-168，移除背景逐帧动画与 GPU 子画布）、bottom_bar.py（+139/-24，底栏重做为高 30）、window.py（+14/-8）、grad_button.py（+1/-2，失焦悬停限频修正）、i18n.py（+3/-2）、HANDOFF.md（+15/-19）、HANDOFF-qt-main.md（+11/-10）、HANDOFF-settings-bg.md（+11/-16）、test_qt_settings_bg.py（+82/-112）、test_qt_gpu.py（+17/-50）、test_qt_main_widgets2.py（+45/-6）、test_qt_visual_parity.py（+1/-1）。该 agent 12-21 23:41 留话称验证通过（`run_all qt` 51 文件 1195 项、settings_bg+gpu 32 项、i18n_hints 2 项、`git diff --check` 通过），本文作者未复跑这批，仅复核了 diff 范围与 lz4 行尾提示。
- **未认领改动**：`git status` 共 39 条（31 个 M + 8 个 `??`）。其中 13 个 M 有实质 diff（即上方 codex-settings-bg 那批），另 18 个 M 经 `git diff --numstat` 实查为空、只有 CRLF 换行差异（core/mca 8 个、winstyle.py、RELEASE_v5.0.0.md、tools 6 个、两个特效脚本），没人认领；8 个 `??` 是临时产物。
- **未复跑的测试**：a2f9057 最后一次降频在提交时未复跑，之后仅有 12-21 的自述 `run_all qt` 1195 项（基于未提交工作区）；12-16 之后没有覆盖全部 97 个测试文件的全量记录。本文作者 12-22 只实跑了 `test_mca_filters` + `test_source_hygiene`（58 项通过）。GPU、卡片、视频的桌面用例离屏默认跳过；打包后的 QtQuick/QtMultimedia/nbtlib/numpy/lz4 都没实跑。
- **明确待办**：区块写入需在离线副本上核对跨维度导入、UUID、恢复后游戏能否载入；剪贴板和导出图片两个菜单项仍是置灰占位；`.migrate_backup_recovery-*` 不会自动清理；回滚没有整体事务回退；CurseForge 没有详情页；HANDOFF-qt-main 的 GPU 小节有待清理；真实整合包的滚动手感没实机验收。
- **仍开放的旧问题**：Toast 文字渗透；ACTION_HANDLERS 为空；外链和 path_edit；Holo/Radar 没有关闭入口；规则数旧口径；没有 CI 和钩子；PreToolUse Hook 没实现；i18n monkeypatch；window.py 和 qt_big_view.py 都太大、没拆。

## 7. 建议下一步

1. 先处置 codex-settings-bg 的 13 个未提交文件：复核 diff、跑 `python tools/run_all.py settings_bg gpu video_gl button` 复核其自述结论，并修掉 HANDOFF-qt-main GPU 小节里的星空画布描述，再提交、推送（它已 STALE，接手前先在其看板留言确认无人继续写）。
2. 由集成者把 a2f9057 及后续提交合入 main，同时处理 main 上的 30f804c（Tk 线），合并后跑一次 `run_all.py qt` 加迁移回归，记下真实基线。
3. 统一行尾噪声：确认 18 个 M 文件 hash 一致后，用 `git add --renormalize <路径>` 刷新；同时把 8 个临时文件加进 .gitignore 或删除（先问用户）。
4. 在真实 Windows 桌面验收 GPU 各层和打包产物，重点是 QtQuick 和 FFmpeg DLL。
5. 修正文档口径：AGENTS.md 的配置权威来源、crash_page.py:11 和 test_crash_rules.py:4 的规则数、HANDOFF.md 文件头日期。
6. 决定 Holo/Radar 是否要恢复用户可见的关闭开关。

## 8. 存疑点

- **看板几度变化，以实查为准**：记录期间 codex-settings-bg 的认领从 7 个文件扩到 9 个、再扩到 13 个，任务名也换了两次；12-22 22:31 实查为 13 个文件且已 STALE（22 小时无心跳）。本文所有未提交改动数字均以该时刻 `git diff --name-only` / `--numstat` 为准，之后若再变以实时状态为准。
- **settings_bg.py 行数**：HANDOFF 写 266 行，实际是 265 行（12-22 实查工作区版本）。
- **档案滚动步长**：4fd299e 是「每格一张档案（CARD_H+CARD_GAP）」，c0a6a0b 是「每格 100 逻辑像素」，两者是否等价不明。批次 4 说档案「未接 GPU」，但 73a5138 说 auto 档下档案卡片用 Qt Quick。
- **`_recent_tiles`**：注释写 64MiB，实际按 64 条截断；0b7b578 又说「底图与总览各限 64MiB」，三者关系不明。
- **CardMotion 注释**：仍写「与 QuickCards.qml 相同」，但 75a899f 之后曲线已经不同，原型是否同步不明。
- **测试数字口径不一**：12-07 是 62 文件/1310；12-16 `_runall.txt` 是 71 文件；审计是 74 文件/1561；12-21 `run_all qt` 子集是 51 文件/1195 项；现在 `tools/test_*.py` 共 97 个文件。test_mca_filters 的 54 为旧记录，55 为 12-22 实跑值，以 55 为准。
- **PySide6 版本**：requirements.txt 实际锁定 6.11.2（第 25/27/30 行，12-22 实查），而 12-13 旧简报与部分文档写 6.12.0，属过期口径。
- **AGENTS.md 配置权威来源过期**：仍写「权威列表在 ui/main_window.py save_config()」，但 89336dc 后单一真理源已是 core/config_schema.py 的 `qt_write_plan()`（AGENTS.md:167）。
- 网关和生图端点的现状（A/B）仓库里没有记录。
- **12-22 核对记录（主 agent 回查，独立 verify agent 因额度失败未跑）**：`backdrop.py:_should_play` 源码证实失焦不暂停（只在隐藏/最小化/fx=off 暂停）；`crash_page.py:65 ACTION_HANDLERS = {}`、`:855 path_edit` 仍是 QLineEdit、`:11` 仍写「55 条」；`test_crash_rules.py:4` 仍写「48 条已移植 / 12 条跳过」；`window.py` 确有 Holo/Radar 接入（导入于 :28、使用于 :1157/:1761）；settings.py/mw_settings.py 已无 fx_seg；`chunk_page.py` 4112 行且函数内延迟 import core.mca；`tools/test_*.py` 共 97 个；`git diff --name-only` 只有 13 个实质文件。实跑复核：`python tools/run_all.py test_mca_filters test_source_hygiene` → 2 文件 58 项全过。第 3 节未被逐行复核的数字仍属材料转述，引用前请抽查。
