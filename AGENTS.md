# 本仓库的智能体说明

> ## 最高优先级 · 每次改文件前，先确认有没有其他人正在改
>
> **未经检查，禁止写入。** 每次新建、修改、删除或重命名仓库文件前，都必须先逐一核对目标路径。即使只改一行、已在开工时检查过或文件已由自己认领，也必须复查。
>
> 1. 跑 `python tools/agent_board.py status`，查看其他 agent 的认领范围、最近留言和未认领的改动。
> 2. 跑 `python tools/agent_board.py check --as <你的id> <目标路径...>` 检查冲突。重命名时同时检查新旧路径。
> 3. 跑 `git status --short`，对照上次读取或写入时的文件内容，确认期间没有其他人改动。首次检查时记下已有改动及归属。
> 4. 确认无冲突后，用 `python tools/agent_board.py claim <你的id> -t "任务" -f <目标路径...>` 认领。扩大范围时用 `add-files` 追加。已由自己认领的文件无需重复认领。
>
> **发现他人已认领、文件被他人改动，或无法确认改动归属，立即停止对该文件的操作。** 先协调或询问用户，确认后重新检查。禁止强行认领、覆盖或回退他人的改动。

> **【最高优先级 · 每次收工必做】本次任务改动的每个 Git 已跟踪文件都必须认领，并在看板留言写清改动原因和提交状态。** 按下文「收工核对与交接」逐项复查。自己的未提交改动仍在工作区或暂存区时，保留对应文件的认领，禁止直接 `done`。

> **【最高优先级 · AI 生图 / 视频生成与保密红线】**：本机已配置外部 AI 生图与视频生成接口，智能体在制作图标、插画、背景图、动态壁纸或过场动画等视觉素材时**可以调用生图与视频生成功能**，但必须严格遵守以下保密红线：
> 1. **生图**（OpenAI Images 协议）：凭据与端点在仓库外 `%USERPROFILE%\.minecraft_migrate_image_secret.json`（`GET <base_url>/models` 查模型、`POST <base_url>/images/generations` 生图，`Authorization: Bearer <api_key>`，响应取 `data[0].b64_json` 或 `data[0].url`）；
> 2. **视频生成**：凭据与端点在仓库外 `%USERPROFILE%\.minecraft_migrate_video_secret.json`（`GET <base_url>/models` 查模型、`POST <base_url>/videos/generations` 生成视频，`Authorization: Bearer <api_key>`，JSON 请求体需含 `prompt` 及 `model` 等字段；可用模型见配置文件内 `models` 字段，若遇 `upstream_error` 的 `503`/`401` 属上游渠道故障，直接回报用户即可，勿死循环重试）；
> 3. **绝对禁止泄露**：所有调用脚本只能在运行时从上述仓库外本机文件（或环境变量）读取配置，**千万不要把任何 API Key 和生图/视频网站/接口域名（URL）写入仓库内任何文件、代码、注释、文档、测试、示例配置、临时脚本或 commit 记录中**；提交前务必用 `git diff` 复核，确保零泄露。

## v6 运行入口与目录速查

产品本体在 `Minecraft迁移工具/`。**正式界面统一使用 PySide6 / Qt**。`app.py` 在导入期分流
`--crash-analyse` 和 `--splash-child`，正常启动经单实例检查进入 `ui/qt_main/app_qt.py` 的 `run()`。
放大查看和差异扫描都在主进程内打开。旧配置 `main_window_backend`、环境变量 `MCTOOL_MAIN` 和
`--qt-host` 已退出启动流程。Qt 启动失败时检查依赖和日志，没有 Tk 回退。

| 要找的功能 | 从这里开始 |
| --- | --- |
| 主窗口、设置、迁移记录、崩溃诊断、区块管理 | `ui/qt_main/` 下的 `window.py`、`settings.py`、`history.py`、`crash_page.py`、`chunk_page.py` |
| 清单、卡片、差异与平台详情 | `ui/qt_big_view.py`、`ui/qt_card_surface.py`、`ui/CardSurface.qml`、`ui/qt_diff_view.py`、`ui/qt_project.py` |
| 窗口背景与动效 | `ui/qt_main/backdrop.py`、`popup_backdrop.py`、`video_gl.py`，以及 `ui/qt_gpu.py`、`ui/qt_scroll_clock.py`、`ui/qt_frame_anim.py` |
| 迁移、自检、比对、联网搜索、存档与崩溃分析 | `core/`，含 `core/mca/` 与 `core/crash_analyser/`。保持和界面分离 |
| 配置、语言、DPI 与音效 | `core/config_schema.py`、`utils/config.py` 与 `utils/` |
| 测试、协作和打包 | 仓库根 `tools/run_all.py`、`tools/test_*.py`、`tools/_testcfg.py`、`tools/agent_board.py` 和 `打包_命令行.bat` |

接手先读[总交接](docs/HANDOFF.md)、[协作指南](docs/AGENT_COLLAB.md)和[开发者指南](docs/DEVELOPMENT.md)。
界面细节见 [Qt 分册](docs/HANDOFF-qt-main.md)，专项文档、方案与历史记录见[文档导航](docs/README.md)。

- [Tk 存档](archive/tk/README.md)保留旧界面、桥接代码与相关测试。不要让正式运行、测试或构建依赖存档，也不要在同一进程混用 Tk 与 Qt。
- [legacy](legacy/README.md) 保存 v4 之前的单文件版本，仅供查阅，**不要改它**。
- 根目录 `特效*.py` 是原型。`ui/qt_main/background_fx_demo.py` 和 `buttons_fx_demo.py` 是可独立预览的实验台，和正式设置分开。

## 换一台电脑要准备什么

1. **克隆并核对目标分支**。接手已有任务时按交接提交确认版本，尤其要分清本地分支和远端跟踪分支。

   ```powershell
   git clone https://github.com/Dreamtell/Minecraft-Migration-Tool.git
   Set-Location Minecraft-Migration-Tool
   git status -sb
   git log --oneline -5
   ```

2. **Python 3.12**。运行 `python -V` 核对开发解释器。打包脚本使用 `py -3.12`。
3. **安装依赖**。在仓库根运行 `python -m pip install -r requirements.txt`。版本与可选加速依赖见 [requirements.txt](requirements.txt)。
4. **使用完整 PySide6**。当前依赖固定为 `PySide6==6.11.2`，包含 QtMultimedia、QtQuick 和 QtQml。
   默认使用当前 Python 环境，另支持产品目录与仓库根的 `_qt/` 便携目录。需要便携安装时可在仓库根运行
   `python -m pip install "PySide6==6.11.2" --target _qt`。动态背景还需要媒体插件。
   缺组件时核对实际加载的 `PySide6.__file__` 和打包解释器，见[开发者指南](docs/DEVELOPMENT.md)。

5. **配置和密钥不随仓库走**，在新机器上要么手动拷、要么重新设置：

   - `%USERPROFILE%\.minecraft_migrate_config.json` —— 主题、语言、各种开关
   - `%USERPROFILE%\.minecraft_migrate_secret.json` —— CurseForge 个人 Key 与自定义中转地址、APP_TOKEN，**永远不要提交**
   - `%USERPROFILE%\.minecraft_migrate_image_secret.json` —— 本地 AI 生图接口配置（含 `base_url`、`api_key`、`models`），**永远不要提交**，也不要把其中的接口域名/网站或 Key 写进仓库任何文件
   - `%USERPROFILE%\.minecraft_migrate_video_secret.json` —— 本地 AI 视频生成接口配置（含 `base_url`、`api_key`、`endpoint`、`models`），**永远不要提交**，也不要把其中的接口域名/网站或 Key 写进仓库任何文件

   直接拷这些文件最省事；不拷就回到默认设置（语言会重新问一次）。

6. **不在仓库里的东西**（没有也能开发，别去找）：

   | 路径 | 说明 |
   |---|---|
   | `_qt/` | 可选的 PySide6 便携目录（见上） |
   | `_dctest/` | 本地探针脚本与验收截图 |
   | `_probe_shots/` | 渲染/截图输出 |
   | `dist/`、`build/`、`*.spec` | 打包产物 |
   | `.idea/`、`__pycache__/` | IDE 与解释器缓存 |

7. **验证环境**。从仓库根运行 `python Minecraft迁移工具/app.py`，验证启动后从托盘退出。
   用 `python tools/run_all.py qt --list` 确认 Qt 测试范围。需要验证整套 Qt 环境时去掉 `--list`。

## 测试范围

**本仓库日常开发中，“全量测试”默认指 Qt 版全量测试**，运行 `python tools/run_all.py qt`。脚本按文件名筛选，`qt_main` 只覆盖 Qt 主界面子集。用户明确要求全仓测试或需要验证全仓联动时，运行 `python tools/run_all.py`。

每次改动后，AI 先根据影响范围、出错后果和现有测试覆盖情况，判断全量测试能否发现针对性验证容易漏掉的问题。**低风险小改动默认跳过全量测试。**

- 纯文档、注释等改动，复核差异和相关引用即可。调整窗口尺寸、间距、颜色等局部 UI 时，优先查看实际效果，检查受影响的布局和交互。
- 局部逻辑修复，优先运行相关测试文件或用例，可用 `python tools/run_all.py <文件名关键词>` 筛选。缺少对应测试时，直接验证修改涉及的场景。
- 按改动补测 Qt 文件名筛选范围之外的相关用例。例如差异扫描见 `test_migration_regressions.py`，搜索图标见 `test_search_icons.py`，特效见 `test_fx_level.py`。配置、卡片匹配和崩溃日志选择还应分别检查 `test_config_schema.py`、`test_card_match.py`、`test_crash_selection.py`。
- 涉及共享逻辑、迁移读写、配置兼容、跨模块联动，或影响范围难以界定时，优先考虑全量测试。即使只改一行，也要评估实际风险。用户明确要求全量时按要求执行。

提交、交接、合并时沿用上述判断。同一版本已有足够验证时可复用结果。收工时简述实际验证范围和结果。

## 常用命令

在仓库根用 PowerShell 按需选择命令。

```powershell
python Minecraft迁移工具/app.py       # 正式入口
python -m compileall -q Minecraft迁移工具
python tools/run_all.py qt            # 默认全量测试（Qt 版）
python tools/run_all.py               # 全仓测试，每个测试文件独立进程
python tools/run_all.py qt_main       # 文件名带 qt_main 的子集
python tools/run_all.py qt -j 1        # Qt 版串行排障
cmd /c .\打包_命令行.bat nopause       # 产物在 dist/app
```

常用环境变量（排查、探针都要用）：

| 变量 | 作用 |
|---|---|
| `MCTOOL_CONFIG` | 配置 JSON **文件路径**，迁移档案、会话日志和消息存档跟随其父目录。密钥另设 |
| `MCTOOL_UI_GPU` | `0` 关闭或 `1` 优先使用 GPU，启动前设置。不可用时允许软件回退 |
| `MCTOOL_LANG` | `zh` / `en`，优先于配置里的语言 |
| `MCTOOL_UI_SCALE` | 覆盖设计稿尺寸换算，屏幕的实际设备像素比仍由 Qt 和系统决定 |
| `MCTOOL_SECRET_FILE` / `MCTOOL_CURSEFORGE_KEY` | 密钥文件路径 / 运行时直连 Key |
| `MCTOOL_CF_PROXY_URL` / `MCTOOL_CF_PROXY_TOKEN` | 同一来源的 HTTPS 中转地址与令牌。运行时半对跳过，打包时半对报错退出。中转部署及隐私见 [开发说明](docs/DEVELOPMENT.md#curseforge-连接和构建) |
| `MCTOOL_CF_KEY` | 仅限维护者的私有构建，带直连 Key 的包禁止分发 |

> `python -m unittest discover -s tools` 仍可用，但**不要拿它当 CI 信号**：
> 所有测试挤在一个进程里时，Qt 窗口/定时器/全局补丁会互相漏，偶发随机失败。
> 配置路径已改成跟随 `MCTOOL_CONFIG` 的代理（`utils/config.py`），跨文件的
> 配置污染没了；剩下的偶发项是 Qt 事件循环状态，靠分进程解决。

## 硬约束（违反过，会出事）

- **行尾不要手改**：仓库内一律存 LF、Windows 上检出为 CRLF，由根目录 `.gitattributes`
  保证（`* text=auto eol=crlf`）。没有它时 git 会把 1,296 行真实改动显示成 16,925 行，
  而且换台机器可能给出完全不同的结论（实测一台报 17 个文件、另一台报 143 个）
- `打包_命令行.bat` 必须 UTF-8 无 BOM，否则 cmd 会把中文目录名弄坏
- 控制台是 GBK：跑脚本前设 `PYTHONIOENCODING=utf-8`，别打印 ✓ 之类符号
- 配置键的**权威列表**在 `core/config_schema.py`。新增键先确定写入者，控件值归 `QT_RENDERED_KEYS`，
  由内存配置保存的值归 `QT_MEMORY_KEYS`。加载后及时初始化，避免首次保存覆盖用户值。
- `ui/qt_main/window.py` 的 `save_config()` 通过 `qt_write_plan()` 筛选主窗口负责的键，
  再由 `utils/config.py` 的 `save_raw_config()` 合并当前磁盘内容。浮标位置、主背景等 `DIRECT_WRITE_KEYS`
  由各自的写入者更新，禁止用启动快照整体覆盖。保留 `LEGACY_KEYS` 兼容旧配置。改动时核对 `tools/test_config_schema.py`。
- 中文是安装态零成本路径：新增文案只改 `utils/i18n.py`，拼接串走 `trf`/`trp`
- 探针必须先预置配置（`MCTOOL_CONFIG` 指向写好的临时配置），
  否则会弹语言选择框等人工点击而挂到超时
- `taskkill //F //IM python.exe` 会连测试进程一起杀掉
- 打包前必须先 `taskkill /F /IM app.exe` 再删 `dist/app`，
  否则删不掉 `base_library.zip`（WinError 32）
- `app.py` 在**模块导入期**就把临时目录钉死（`_准备干净临时目录()`）：
  `tempfile` 在 `%TEMP%` 不可用时会悄悄退回当前目录，锁和 `tmp*` 目录就会撒进程序目录。
  改这段务必保证 `Path` 等名字都已导入——上一版就是漏了 `from pathlib import Path`，
  `NameError` 被外层 `try/except` 吞掉，加固等于没做
- **AI 生图 / 视频生成密钥与接口域名零泄露**：见文首「【最高优先级 · AI 生图 / 视频生成与保密红线】」，任何 API Key 与接口域名严禁写入仓库内任何文件或 commit 记录

## 多个 agent 协作改代码（分工 + 接力）

这个项目的常态是**几个 agent 各管一块**（例如分别维护界面和迁移逻辑），按目录分工、前后接力；
真正"两个人同时改同一份文件"是例外。但只要改动有重叠，**文件系统没有锁**：`write` 是
整文件覆盖，`edit` 是按原文替换，谁后写谁生效，没有任何冲突检测。所以下面的规矩是纪律，
不是建议。

### 接力（最容易出事的地方）

- **交接前（上一棒）**：按「测试范围」完成验证 → 把改动**提交**（别留半成品在
  工作区）→ 在 `docs/HANDOFF.md`（总）/ `docs/HANDOFF-qt-main.md`（Qt 侧）写清
  "做到哪、下一步、已知坑"；`docs/QT_MAIN_STATUS.md` 只是历史存档，不要再往里写现状。
- **接手时（下一棒）**：`git status --short` 应当是**干净**的；`git log --oneline -5` 看
  上一棒改了什么；先读交接文档再动手。看到 `M` 文件但没人说在改 → **先问**，别猜着改。
- **写作用域按目录和功能分**。主窗口及各功能页在 `ui/qt_main/`，大视图、差异、详情与共用渲染在 `ui/`。
  公共层 `core/`、`utils/`、`tools/`、`docs/` 和跨模块入口改之前先打招呼，逐一检查目标路径。
- **跨界改动**（如界面读取核心层新增的配置键）只加不删，改完在 HANDOFF 记下使用者、兼容方式与验证范围。

### 三种结局

1. **改了不同区域 → 两个人都"活下来"**（最常见）：看着像合并成功，但可能有语义冲突
   （A 把函数改成返回 `None`，B 的新代码还在用返回值）。两边各自测试都过，合起来是坏的。
2. **改了同一段 → 后写的静默覆盖前者**（最危险）：没有报错，测试没覆盖到就没人发现，
   过几天才发现"我明明改过"。
3. **锚点文字已经不存在 → `edit` 直接报错**：这反而是好事，至少你知道撞了；
   别用 `write` 整文件重写去"绕过冲突"，那会把结局 3 变成结局 2。

### git 能挡什么、挡不住什么

- 挡得住：`merge` / `rebase` / `cherry-pick` 时的行级冲突。
- 挡不住：两个 agent 在**同一个分支**各自 commit——不会冲突，只是历史里一前一后。
- **危险的是回滚类命令**：`git checkout -- .`、`git reset --hard`、`git stash` 会把
  **别人未提交的改动一起清掉**。要回退就逐文件还原，或 `git stash push -- <自己的文件>`。

### 规矩

1. **每次改文件前，优先执行文首的冲突检查**。开工时的检查和已有认领都不能替代本次复查。认领记录保存在 `.agent_board/<id>.json`，跨客户端共享，已进 `.gitignore`。
2. **一个文件一个写者**。DSH 的 task `write_scopes` 只是声明，**不是锁**；`agent_board.py` 的认领同样依赖自觉，但能在开工/加文件前自动提醒撞车。
3. 非改同一个文件不可：一个人写，另一个人给 diff/patch 由写者应用，或用 `agent_board.py note <id> "留言" --to 对方id` 协调。
4. 优先小范围 `edit` + **唯一锚点**，改完立刻 `git diff <file>` 复查；避免 `write` 全量覆盖。
5. 提交时 `git add -p` 只挑自己那几段，别把别人未完成的改动一起提交。
6. **小步、勤提交**，缩短"未提交窗口"。收工时按下节核对文件归属。合并后按「测试范围」评估改动之间的相互影响，按需补测。
7. 发现别人动了自己正在改的文件：**先停、先问**，不要硬写；把冲突点记进交接说明或看板留言。

### 收工核对与交接

1. **逐文件核对**。每次任务结束前重跑 `python tools/agent_board.py status` 和 `git status --short --untracked-files=no`，对照开工记录、`git diff`、`git diff --cached` 和本次自己的提交（`git show --name-status <提交号>`）。涵盖已提交、已暂存及未暂存的改动，包括新增已暂存文件、删除和重命名（列出新旧路径）。
2. **只认领自己的改动**。漏领的用 `python tools/agent_board.py add-files <你的id> <文件...>` 补齐，再查 `status` 确认。不要照抄整个工作区的变更列表。遇到冲突或归属不清，先停下协调，禁止用 `--force` 抢占。
3. **在看板留下可按路径查找的交接说明**。写明仓库相对路径、改了什么、为什么改、提交号或未提交原因、验证结果。同一原因的文件可以合写，但要列全路径。看板自动记录 agent ID。
   - **自己的改动已全部提交**，用 `python tools/agent_board.py done <你的id> --note "交接说明"` 留言并释放认领。`done` 会清空文件列表，不能只写“已完成”或用 `--remove` 删除记录。
   - **仍有自己的改动未提交**，只保留这些文件的认领，用 `python tools/agent_board.py drop-files <你的id> <可释放的文件...>` 释放其余文件。用 `python tools/agent_board.py ping <你的id> -s paused --note "交接说明，后续由谁处理、下一步做什么"` 留言。提交后再 `done --note`。如需转交，先与接手方约好，逐项释放并确认对方已认领，再留言收工。
4. **接手时查归属**。最近留言里找不到目标路径时，用 `python tools/agent_board.py status --json` 查各 agent 的 `notes`。默认 45 分钟无心跳后认领会过期，看到 `STALE` 或未认领的改动，先核实归属再动手。

### 真实案例（本仓库）

- `ui/qt_main/window.py` 在我准备改它的时候被别人占了——我放弃那处改写、把功能做进别的文件，
  没有强写。
- 并行期（不是接力期）某次 `git status` 同时有 12 个 `M` 文件是另一个 agent 的产物；
  `test_qt_main_edit_sfx`
  单跑 26 全过、全量跑挂，最后靠 `tools/run_all.py` 分进程隔离才稳定。
- 用户要求"回退到某次修复之前"时，我是**逐文件手工还原**的，没有用 `git reset --hard`，
  否则另一个 agent 未提交的改动会被一起清掉。
