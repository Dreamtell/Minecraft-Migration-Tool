# 接手简报：12月6日–12月13日 Antigravity 对话提炼

> 来源：`桌面/简单的问候.md`（4709 行，394 KB），由 8 个 agent 分段通读、合并，再回读原文逐项核对。
> 核对发现 2 处事实错误、5 处遗漏已在下文修正；文末「证据强度」标出哪些结论只有自述、没有测试输出。

## 一句话现状

Qt 主界面（图片/视频动态壁纸、平滑滚动、特效按钮）与崩溃诊断模块（79 条生效规则 + 5 项实例静态扫描 + 大白话解读 + 独立子进程分析）在 12月13 日均已落地并有回归测试兜底，Tk 仍是默认后端；未收口的是按钮特效接入主界面、Toast 文字像素瑕疵、外部生图/视频网关，以及工作区大量未提交改动——最后一次会话被服务器重启打断。

## 已修复项

| 日期 | 主题 | 根因 | 改动文件 | 验证 | 状态 |
|---|---|---|---|---|---|
| 12-07 | 交接与 README 按代码实况校正 | 文档数字漂移（qt_main 37→38 个 `.py`，正式模块 31→32；62 个测试文件 / 1310 个 `def test_`） | HANDOFF.md、HANDOFF-qt-main.md、MCA_MODULE.md、AGENTS.md、三份 README | run_all source_hygiene，仅文档改动 | 完成 |
| 12-07 | 多 agent 工作声明板与入口规则 | 多个 AI 客户端共用一个工作区，没有「谁在改哪些文件」的机制 | tools/agent_board.py(770 行)、test_agent_board.py、CLAUDE.md、AGENTS.md、AGENT_COLLAB.md、.gitignore | agent_board 5/5、hygiene 3/3 | 完成 |
| 12-08 | 崩溃规则静默失明、conflicting 形同虚设 | 多条 patterns 用竖线拼成一条后，非开头 `(?i)` 在 Py3.12 抛 re.error，被 `_analyse` 吞成未命中 | analyser.py、logs.py、rules/overrides.py、mixin_apply.py、window.py、5 个 test_crash_* | crash 108/108，静态审计 COMPILE_ERRS 为空 | 完成 |
| 12-08 | 支持 crash-reports 目录、自选文件与拖入 | 硬要求实例根目录、只扫 crash-*.txt、靠文件名判类型 | logs.py、context.py、crash_page.py、i18n.py、test_crash_core.py、test_qt_crash_page.py | crash 113/113 | 完成 |
| 12-08 | 「什么都分析不出来」→ 通用 report_parser | 55 条全是特定症状规则、21/55 只绑 LOG、loader 认不出 | report_parser.py(+652)、context.py、analyser.py、test_crash_rules.py | DeceasedCraft 5 份样本 5/5 命中，crash 115/115 | 完成 |
| 12-08 | 底栏在背景图下成黑带 | BottomBar/SparkLine 用不透明实色铺满 | bottom_bar.py、test_qt_main_widgets2.py | 57/57（取样点须避开居中文字） | 完成 |
| 12-08 | 崩溃诊断链接热区收窄到文字本身 | 「诊断这个实例的崩溃 ›」整行都可点；目标实例卡没有链接 | crash_page.py(+41−37)、window.py、i18n.py：`CrashLink` SizePolicy 改 `Fixed` + `adjustSize()`，左对齐挂载，新增 `target_crash_link` | test_qt_crash_page 33/33、main_parity 29/29、input_parity 113/113 | 完成 |
| 12-10 | 规则 55→79 条 + 5 项静态健康扫描 | 诊断覆盖面不足 | mod_health.py(+400)、rules/extended.py(+1163)、logs.py、context.py、report_parser.py、crash_page.py、test_crash_extended.py | crash 135/135 | 完成 |
| 12-10 | 日志采集扩展与上下文识别 | 只认少数固定文件名，gz 归档与启动器日志读不到 | logs.py：`.log.gz`/`.txt.gz` 透明解压、`debug.log`、`debug/disconnect-*.txt`、`logs/kubejs/{startup,server,client}.log`、`crafttweaker.log`、`launcher_log*.txt`/`hmcl.log`/`pcl*`；context.py 增 Quilt、GPU renderer、JRE version 识别 | 随 crash 135/135 | 完成 |
| 12-10 | 大白话解读与三态视图切换 | 非技术玩家看不懂专业结论 | plain_guide.py(+1394)、crash_page.py、i18n.py、test_crash_extended.py、test_qt_crash_page.py | crash 140/140，3.3s | 完成 |
| 12-11 | 生图/视频调用规范与密钥零提交红线 | — | AGENTS.md、仓库外两个 secret.json、删除 dbg/dbg2/crash_snapshots | git diff 复核零泄露 | 完成 |
| 12-11 | 设置窗快捷链接按钮四角露黑框 | 圆角透明判断只认 backdrop，不认 settings_bg 自绘背景 | grad_button.py、test_qt_settings_bg.py | 四组共 60/60 | 完成 |
| 12-11 | 迁移历史切换档案滑入卡顿 | QPropertyAnimation 固定约 16ms 步进；逐帧挪动装几千行富文本的 QTextEdit | history.py、test_qt_main_history_parity.py | 同步阻塞 57.6→26.2ms；9→28~38 帧；history 52/52 | 完成 |
| 12-11 | 迁移历史概览统计排版（两轮） | 4 列挤在一起；改 4 列对齐后，colspan + 固定列宽把「源/目标目录」折成三行 | history.py、test_qt_main_history_parity.py：最终改「外层满宽 2 列 + 内层定宽 3 列小表」 | history 52/52（两轮） | 完成 |
| 12-12 | 全程序平滑滚动帧率偏低 | `winId()` 把子控件升级成原生窗口；透明滚动区每帧重画背景；每帧 `new QFontMetrics`；Windows 15.6ms 时钟粒度 | qt_big_view.py、settings.py、history.py、messages.py、qt_frame_anim.py、2 个测试 | 设置窗 76.6→190.2fps，历史列表 75.9→216.8fps | 完成 |
| 12-13 | 动态壁纸接入（mp4/webm/gif/webp） | QVideoWidget 是原生子窗，会盖住主题纱层与半透明卡片 | backdrop.py、settings.py、i18n.py、test_qt_backdrop_fixes.py | 1080p60 解码 60.12fps、单帧 6.28ms；backdrop 25/25（自述） | 完成 |
| 12-13 | 视频掉帧、循环接缝、滚动抢帧、鼠标划过跳动 | 主线程 toImage 耗 6~8ms；50+ 透明控件每帧全量重绘；单播放器回绕抖动且首末帧 RGB 差 38.0；toImage 不释放 GIL；DPR1.25 下离屏缓存与直绘差约 1 像素。**接缝解法：双 QMediaPlayer 预热交叉接力——副播放器停在 0ms，主播放器距片尾 450ms 提前唤醒，320ms 内 alpha 0.11→…→0.97 淡化，接力后 120ms 复位；循环区间 p50 13.85ms** | backdrop.py、utils/anim.py、qt_big_view.py、qt_frame_anim.py、grad_button.py、多个 test_qt_* | 常规窗 32.0→60fps、最大化 26.3→60fps；2ms UI 定时器 p95 8.84→2.86ms、max 47.2→7.0ms（>5ms 冻结 62→2 次）；滚动重绘 modListEdit 109~116fps、logEdit 88~101fps；静止与悬停像素差归零 | 完成 |
| 12-13 | 特效按钮：扫描差异 D 方案、崩溃诊断 A 方案、扫光回绕、空清单禁用、启动幽灵窗 | 王牌功能与普通按钮同色；扫光行程小于半宽+边界；未挂父级的按钮被 show 成顶层小窗。**另含一次回归：11:44 的扫光修复把悬停做成跟随鼠标的光带，12:06 被用户指出后移除鼠标位置劫持，全状态统一 `[-0.75, +1.75]` 自动扫光** | grad_button.py（Holo/Radar 共 +534）、window.py、buttons_fx_demo.py、test_qt_main_look.py、test_qt_main_widgets2.py | 229/229；14 个 test_qt_main* 共 479/479；look 30/30 | 完成 |
| 12-13 | buttons_fx_demo 实验台 6 个问题 | `_Overlay` 几何与按钮不重合（burst 偏 9,5px）、glow 被自身裁切且未乘 `dt`、`setInterval(16)` 锁 60fps、`th is DARK` 恒 False、切主题丢勾选且旧定时器多跑一帧、flow 只有 26 个离散点 | buttons_fx_demo.py | 编译通过，`PYTHONPATH=Minecraft迁移工具 python -m ui.qt_main.buttons_fx_demo` 实机跑起 | 完成 |
| 12-13 | 崩溃分析卡住视频背景 | 纯 Python 扫 429 个 jar 与日志正则霸占 GIL，QThread 无法绕开 | crash_page.py、app.py(`--crash-analyse`)、test_qt_crash_page.py | 主线程 8ms 节拍 max 222.2→9.1ms，>30ms 掉帧 5→0；36/36 | 完成 |

## 阻塞与未完成

- **视频生成（blocked）**：4 个模型（fal-kling-v3-pro、fal-ltx-2-5-pro、fal-minimax-h3-max、-turbo）提交后 201 入队、5 秒内转 failed；上游 Infinall 侧计价接口 503、部分账号 refresh_token 401。协议已摸清（`POST /videos/generations` + `GET /videos/generations/{id}`），网关恢复后重跑 `gen_anime_video.py` 即可；不要死循环重试，每次失败白等 56~80 秒（实测 56.6/61.9/73.9/79.2s）。
- **生图（部分可用）**：gpt-image-2.5-flare（约 24~39s）、FLUX.2-pro（约 28s）、gpt-image-2（约 51s）可用；gpt-image-1.5 自 12-13 起持续 502；sunburst 需 Pro（外层 401，body 内是上游 403 MODEL_REQUIRES_PRO）；`/v1/images/edits` 返回 404、chat 带图 400、generations 带 image 字段被静默忽略——图片加工只能走本地 Pillow 或「看图写词 + 重绘」。
- **Toast 文字像素嵌进主界面（in_progress）**：12-09 提出，只产出大量 scratch 复现脚本与截图比对，未定位根因、未改产品代码、无通过记录。已排查 toast.py、backdrop.py 的圆角/遮罩与 window.py 多处绘制时序，方向指向 toast 宿主窗口与主界面重绘的交界。
- **按钮特效未接入主界面（pending，部分 abandoned）**：液体流动被判定「不是想要的」，方案 B（双色差异棱镜）与 C（星曜极光徽章）未采用；全部只存在于 buttons_fx_demo.py 实验台，主程序未引用，设置页也还没有特效总开关。
- **崩溃分析遗留（pending）**：`ACTION_HANDLERS` 为空，find_missing_class / search_mods 动作按钮与 Connector 外链未接；crash_page.py 的 path_edit 仍是普通 QLineEdit；FerriteCoreNeighborTable(STDERR_STREAM)、PhysX_64(LAUNCHER_LOG)、WasClosedByWindows(WIN_EVENT) 三条规则在 Qt 诊断页拿不到输入（只在文档注明，未改采集，需同步放宽 `collect_logs` 白名单）；`_apply_header` 对非标准 Forge 启动器行格式仍可能落成 `loader=None`；5 条上游规则未移植（CodexAnalysis、CodexMessage、DuplicatedCrashAssistantMod、ErroringEntity、ScriptedAnalysis）。
- **工程遗留（pending）**：工作区两批改动始终未提交（12-08 两次询问用户未答）；全量测试已从 62 涨到 63 个文件但未整跑；Claude Desktop 的 PreToolUse Hook 硬拦截只提出未实现。早前记下的 `grad_button._corner_paint_color`「仍读全局 is_active()」已被 12-11 的修复闭环。

## 关键技术结论

- **环境**：Windows 11 + PowerShell 5.1、Python 3.12.10、PySide6 6.12.0、240Hz 屏 + 125% 缩放（DPR=1.25）；跑脚本前必须设 `PYTHONIOENCODING=utf-8`，Qt 相关还要设 `PYTHONPATH=Minecraft迁移工具`。
- **测试**：`python tools/run_all.py <前缀>`，最多 4 进程并行，按文件输出 `[PASS] 名称 用例数 用时`；固定收尾顺序是 compileall → run_all → hygiene → `agent_board done`。
- **Py3.12 正则坑**：用竖线把多条 patterns 拼成一条后，任何非开头的内联 `(?i)` 直接抛 re.error，而引擎把异常吞成未命中，表现为规则「静默失明」——静态审计（逐条编译）比跑测试更容易暴露这类问题；解法是改写成 `(?i:...)` 局部作用域组。
- **QThread 不解决 GIL**：扫 jar（纯 zipfile 约 3.5s）+ 日志正则（约 0.75s）同进程会持续霸占 GIL；必须下独立子进程，QThread 只在管道上阻塞等待（自动释放 GIL）；PyInstaller 打包要专门的 `--crash-analyse` 入口，Windows 加 `CREATE_NO_WINDOW`。
- **PySide6 的 `toImage()` 不释放 GIL**：后台解码时主线程每 16ms 被冻结 6~9ms（峰值 47ms），现象像「重绘太慢」，容易误判；用 `ctypes.CDLL` 调 PySide6 同目录 `swscale*.dll` 直接转 `Format_RGB32`（ctypes 期间释放 GIL、三缓冲零拷贝）后 p95 从 8.84 降到 2.86ms。
- **背景视频**：绝不能用 QVideoWidget（原生 HWND 子窗口会压住纱层与卡片），必须 QMediaPlayer + `QVideoSink.videoFrameChanged` → QImage，在 paintEvent 里 drawImage；不挂 QAudioOutput 保证静音；`_cover_draw_rects()` 一次 `drawImage(dst,img,src)` 完成裁剪，别每帧整图缩放。循环用双播放器交叉接力，不要单播放器 seek 回绕。
- **动画**：Qt6 的 QPropertyAnimation 固定约 16ms 步进，240Hz 上 160ms 只排得出 9 帧，统一改用自研 FrameAnim（anim.py 的 `FPS_CAP=0` 不封顶、`_MS_MIN=1`），运行期成对 `anim.hold()/release()` 把系统定时器精度压到 1ms。
- **不要对子控件调 `winId()` 或 `anim.frame_ms(子控件)`**：会把控件升级成原生 HWND（`WA_NativeWindow=True`），破坏 Qt 轻量合成并掉帧；要传 `self.window()`。
- **QGraphicsEffect 离屏缓存的反噬**：非整数 DPR 下缓存与直绘有约 1 物理像素偏移 + ClearType 差异，实测 4%~16% 的像素不同，鼠标一动整窗看起来在跳；已彻底删除 `_CardCacheEffect`，全部原生直绘、渲染路径唯一。
- **Qt 富文本表格**：colspan 与固定列宽同时使用会把跨列单元格压扁、长路径折行；改用「外层满宽 2 列 + 内层定宽小表」。日志原文进富文本前必须 `html.escape(..., quote=False)`，否则 `List<Entity>`、`<init>` 会被当成标签吃掉。
- **像素级 UI 回归**要选纯背景取样点（居中文字的 #aaaaaa 会污染取样），更稳的是断言控件宽度/几何；循环类效果要断言「回绕前后两帧像素完全一致」。
- **特效按钮契约**：继承 GradientButton，提供 `set_scanning(bool)` 与 `sync_fx()`，帧间隔用 `anim.frame_ms(self.window())`，扫光行程必须完全出界再回绕（如 `[-0.75, +1.75]`），相位用 dt 增量积分而非 `phase*speed`，`fx_level=off` 定格静态、隐藏或禁用时停表。
- **多 agent 看板**：`tools/agent_board.py status / claim <id> -t 任务 -f 文件 / add-files / check --as <id> / done <id> --note`；状态存 `.agent_board/<id>.json`（已 gitignore），45 分钟无心跳转 STALE 但不阻塞；核心是「每人一文件、永不互撞」。注意 `add-files` 不认 `--files` 参数，带了会 exit 1。禁止 `git checkout -- .`、`git reset --hard`、无路径 stash、`git clean -fd`。
- **凭据**：一律放仓库外 `%USERPROFILE%/.minecraft_migrate_image_secret.json` 与 `_video_secret.json`；严禁把 Key 或接口域名写进仓库任何文件与 commit，提交前 git diff 复核。截图里出现过明文 Key，建议去网关后台重置。

## 涉及文件清单

- **ui/qt_main**：window.py、look.py、backdrop.py、bottom_bar.py、grad_button.py、crash_page.py、history.py、settings.py、settings_bg.py、messages.py、toast.py、main_tabs.py、switch_row.py、settings_widgets.py、chunk_page.py、rounded_edit.py、app_qt.py、boot_splash.py、flip_button.py、dialog_style.py、tray.py、net_float.py、migration.py、buttons_fx_demo.py（实验台，主程序未引用）
- **ui（其它）**：qt_big_view.py、qt_frame_anim.py、qt_diff_view.py、splash_qt.py、splash.py
- **core/crash_analyser**：analyser.py、context.py、logs.py、mods.py、mod_health.py、report_parser.py、plain_guide.py、hs_err_parser.py、module_finder.py、snapshots.py、regex_compat.py、java_compat.py、__init__.py、rules/{__init__, catalog.json, overrides, mixin_apply, extended, messages_zh.json}
- **core（其它）**：core/mca/*（12 模块、2513 行，产品代码暂零引用）、core/scanner.py、core/instance_check.py、core/migration_plan.py、core/migrator.py
- **utils**：i18n.py、anim.py、fx.py、file_io.py、dpi.py、helpers.py
- **tools**：run_all.py、agent_board.py、test_agent_board.py、test_source_hygiene.py、test_crash_{core,rules,mods,i18n,mixin,extended}.py、test_qt_crash_page.py、test_qt_main_*（14 个文件）、test_qt_backdrop.py、test_qt_backdrop_fixes.py、test_qt_scroll_regressions.py、test_qt_frames_and_scroll.py、test_animation_regressions.py、test_mca_filters.py、test_log_minimap.py、_testcfg.py
- **docs**：HANDOFF.md、HANDOFF-qt-main.md、HANDOFF-flip-button.md、HANDOFF-settings-bg.md、AGENT_COLLAB.md、CRASH_ANALYSER_INTEGRATION.md、MCA_MODULE.md、QT_MAIN_STATUS.md、PLAN-qt-smart-log.md、PLAN-qt-visual-polish.md、perf-notes.md、tk-perf-notes.md
- **根目录**：AGENTS.md、CLAUDE.md、README.md、README.zh-CN.md、Minecraft迁移工具/README.md、app.py、打包_命令行.bat、.gitignore、.gitattributes

## 建议下一步

1. 先跑一次全量 `python tools/run_all.py`（63 个文件）确认全绿，再把工作区改动分批提交并释放看板认领——这是所有后续工作的前提。
2. 追 Toast 像素问题：用「截图 diff + 4 倍放大」定位 toast 宿主窗口的圆角/遮罩与主界面重绘交界，别再继续堆 scratch 复现脚本。
3. 给已接入的 Holo/Radar 按钮在设置页补一个特效总开关，并把 buttons_fx_demo.py 里剩余方案归档或删除。
4. 补完崩溃分析遗留：ACTION_HANDLERS 的动作按钮与 Connector 外链、path_edit 换 RoundedLineEdit、三条非默认日志类型的采集打通。
5. 生图/视频网关恢复后先做最小验证（FLUX.2-pro 出图 + 一个视频模型出片），确认返回形态是直链还是异步任务，再写进 AGENTS.md。
6. 统一本文档与 docs/HANDOFF*.md 里规则数、测试数的口径，注明「定位以符号名为准」，避免下一次接手被旧数字误导。

## 存疑点（原文自相矛盾，未擅自取舍）

1. **测试文件总数 62 还是 63**：HANDOFF.md 写「62 个测试文件 / 1310 个 test」，同一会话里又提议「先跑一次 63 个文件的全量测试」。差额来自新增的 `tools/test_agent_board.py`，说明 HANDOFF 的数字至少落后一版。
2. **背景视频失焦是否暂停**：12-13 00:56 的实现说明写「隐藏/最小化/失焦/特效关闭自动暂停」；12-13 10:09 又记录「移除 `not win.isActiveWindow()` 判断，只在隐藏、最小化、fx 关闭时暂停」。当前代码以后者为准，但前一种说法仍留在早前的设计与说明里。
3. **_CardCacheEffect 的 250ms 重建**：一处写成「满 250ms 兜底重建」的正常设计，另一处把「每 250ms 强制全卡重建」列为周期性掉帧尖峰的直接根因。该效果之后已整体删除，讨论时注意时间点。
4. **滚动期视频「让路」策略**：先被当作解决滚动抢帧的办法（滚动活跃的 150~300ms 内视频不 update），后被判定造成「框内播、框外冻」的画面分裂并移除。引用旧结论前需确认当前实现。
5. **崩溃规则条数口径**：早期为「catalog 60 = 55 已构建 + 5 NOT_PORTED」，后期为「79 条生效 + 5 项静态扫描」；crash 用例数逐轮上涨（102→108→113→115→135→140）。属版本演进而非错误，但 crash_page.py 等处仍残留「48 条」「55 条」旧数字。

## 证据强度

- 有 `[PASS]` 输出块佐证：crash 108/113/115/135/140、test_qt_crash_page 36、hygiene 3、229/229、479/479、look 30。
- **只有自述、没有贴输出的**：`backdrop 25/25`（12-13 动态壁纸）、`27/27`（12-13 10:09 那次暂停策略改动）。这两项与上面那批不是一个证据等级，引用时别混为一谈。
