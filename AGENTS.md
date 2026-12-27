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

产品本体在 `Minecraft迁移工具/`。两套主界面共用 `core/`、`utils/` 和同一份配置：

- **Tk 后端**（配置缺省 `tk`）：主进程是 Tk；放大查看 / 差异扫描的 Qt 窗口走
  `python app.py --qt-host <request.json>` 子进程。
- **Qt 后端**（`main_window_backend="qt"`，`MCTOOL_MAIN=qt|tk` 可临时覆盖）：主进程本身就是
  Qt 应用（`ui/qt_main/app_qt.run()`），不加载 Tk。

一个进程里绝不同时建 Tk 与 Qt 窗口——共享主线程会触发 GIL 致命崩溃。根目录的 `特效2.py`、
`特效测试.py`、`特效2*.py` 是原型脚本，不是产品代码。

## 目录速查

- `Minecraft迁移工具/app.py` —— 入口，`python app.py` 起主界面；`--qt-host` / `--splash-child`
  是内部子进程入口，在模块导入期就分流
- `Minecraft迁移工具/core/` —— 迁移、自检、联网搜索、存档区块读写（`core/mca/`）、
  崩溃分析（`core/crash_analyser/`）；不碰 UI
- `Minecraft迁移工具/ui/` —— Tk 界面（`mw_*.py` 按功能分模块）；`ui/qt_main/` 是 Qt 主界面
  （入口 `app_qt.py`；含设置、托盘、浮标、历史、翻转按钮、主窗口背景图 `backdrop.py`、物理像素输入框
  `rounded_edit.py`、崩溃诊断窗 `crash_page.py`、闪屏 `boot_splash.py`；`star_slider.py` 是未接线的孤儿控件），
  `ui/qt_host.py` 是 Tk 主进程叫起 Qt 窗口的子进程宿主
- `Minecraft迁移工具/utils/` —— i18n、动画、DPI、音效、国旗等基础设施
- `tools/` —— 测试与工具：`run_all.py`（每个测试文件独立进程）、`agent_board.py`（本地多 agent 工作声明板）、`test_*.py`、`_testcfg.py`
- `docs/HANDOFF.md` —— 架构、约定、踩坑（最权威，先看它）
- `docs/AGENT_COLLAB.md` —— **多个 agent 协作与接手**：分支归属、交接动作、危险命令、
  故障速查、检查表（换机器 / 多人并行的纪律，出事前先读它）
- `docs/HANDOFF-qt-main.md` —— **Qt 主界面分册**：模块地图、线程契约、14 条坑、主窗口背景图（§17）
- `docs/HANDOFF-flip-button.md` —— 「开始迁移」3D 翻转按钮的交接
- `docs/HANDOFF-settings-bg.md` —— 设置窗动态背景（设计记录 + 现状）
- `docs/CRASH_ANALYSER_INTEGRATION.md` —— 崩溃分析接入
- `docs/MCA_MODULE.md` —— `core/mca` 存档区块库（无界面入口）
- `docs/PLAN-qt-smart-log.md` / `docs/PLAN-qt-visual-polish.md` —— 未实施的设计方案（**勿当成已实现**）
- `docs/perf-notes.md` / `docs/tk-perf-notes.md` —— 性能参考与 Tk 主进程实测调优笔记
- `docs/QT_MAIN_STATUS.md` —— 第一阶段开发日志，**只作历史存档**
- `docs/RELEASE_v5.0.0_body.md` —— 发布正文模板
- `打包_命令行.bat` —— 打包入口（在仓库根，不在产品目录）
- `legacy/` —— v4 之前的**单文件版本**（`Minecraft存档迁移工具.py`，2941 行），只存档、不参与
  构建和测试，**不要改它**；看当时的写法或对外解释历史时可以读（说明见 `legacy/README.md`）

## 换一台电脑要准备什么

1. **克隆仓库**（默认分支 `main` 已含全部代码与测试）：

   ```bash
   git clone https://github.com/Dreamtell/Minecraft-Migration-Tool.git
   ```

2. **Python 3.12**（`python -V` 确认；打包产物也是 3.12 的）。
3. **装依赖**：`pip install -r requirements.txt`（必需 Pillow / tendo / winotify / comtypes；
   可选 tkinterdnd2 / matplotlib / numpy / pywin32 / pywinstyles；`core/mca` 用 nbtlib / lz4 /
   xxhash；打包用 PyInstaller）。
4. **PySide6**（只在用 Qt 大视图、Qt 主界面时需要）—— 两种放法都支持：

   - **推荐：装进 site-packages**

     ```bash
     pip install "PySide6==6.11.2"      # 本机实测 6.12.0 也能用
     ```

   - **可选：仓库根放一份便携版 `_qt/`**（约 211 MB，**不进 git**）

     ```bash
     pip install "PySide6==6.11.2" --target _qt
     ```

   Qt 主界面默认使用当前 Python 环境中的 PySide6，支持 `Minecraft迁移工具/_qt`
   和仓库根 `_qt/` 作为便携目录。动态视频背景需要完整的 QtMultimedia 和媒体插件。
   若提示缺少组件，先核对运行时的 `PySide6.__file__` 和 `from PySide6 import QtMultimedia`。
   `打包_命令行.bat` 先检查多媒体模块，必要时从便携目录加载，构建后检查 Qt 和 FFmpeg 依赖。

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

7. **验证环境**（两条都过就说明这台机器能干活了）：

   ```bash
   cd Minecraft迁移工具 && python app.py      # 窗口能起来
   cd .. && python tools/run_all.py qt        # Qt 版全量测试（清单由脚本现收集，别写死数字）
   ```

## 测试范围

**本仓库日常开发中，“全量测试”默认指 Qt 版全量测试**，运行 `python tools/run_all.py qt`。脚本按文件名筛选，`qt_main` 只覆盖 Qt 主界面子集。用户明确要求全仓测试或需要验证全仓联动时，运行 `python tools/run_all.py`。

每次改动后，AI 先根据影响范围、出错后果和现有测试覆盖情况，判断全量测试能否发现针对性验证容易漏掉的问题。**低风险小改动默认跳过全量测试。**

- 纯文档、注释等改动，复核差异和相关引用即可。调整窗口尺寸、间距、颜色等局部 UI 时，优先查看实际效果，检查受影响的布局和交互。
- 局部逻辑修复，优先运行相关测试文件或用例，可用 `python tools/run_all.py <文件名关键词>` 筛选。缺少对应测试时，直接验证修改涉及的场景。
- 按改动补测 Qt 文件名筛选范围之外的相关用例。例如差异扫描见 `test_migration_regressions.py`，搜索图标见 `test_search_icons.py`，特效见 `test_fx_level.py`。涉及共享层或 Tk 时也按影响范围补测。
- 涉及共享逻辑、迁移读写、配置兼容、跨模块联动，或影响范围难以界定时，优先考虑全量测试。即使只改一行，也要评估实际风险。用户明确要求全量时按要求执行。

提交、交接、合并时沿用上述判断。同一版本已有足够验证时可复用结果。收工时简述实际验证范围和结果。

## 常用命令

```bash
cd Minecraft迁移工具
python app.py                        # 跑源码
python -m compileall -q .            # 语法自检

cd ..                                # 测试与打包
python tools/run_all.py qt           # 默认全量测试（Qt 版）
python tools/run_all.py              # 全仓测试（CI）：每个测试文件独立进程跑，默认 4 路并发
python tools/run_all.py qt_main      # 只跑文件名带 qt_main 的
python tools/run_all.py qt -j 1      # Qt 版串行排障

cmd //c 打包_命令行.bat nopause       # 打包（产物在 dist/app）
```

常用环境变量（排查、探针都要用）：

| 变量 | 作用 |
|---|---|
| `MCTOOL_CONFIG` | 配置根目录；迁移档案、会话日志、消息存档一并跟到它旁边 |
| `MCTOOL_MAIN` | `tk` / `qt`，临时覆盖配置里的 `main_window_backend` |
| `MCTOOL_LANG` | `zh` / `en`，优先于配置里的语言 |
| `MCTOOL_UI_SCALE` | 强制界面缩放（测试按固定缩放断言时用） |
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
- 配置键的**权威列表**是 `ui/main_window.py` 的 `save_config()`（全量重建全部键）。
  新增键必须写在这里，否则用户下次改任何设置都会把它抹掉；且要在 `load_config()`
  之后**立刻**读，晚读会被别处的 `save_config()` 用默认值写回
- **别以为两边 save_config 对称**：Qt 侧 `ui/qt_main/window.py` 的 `save_config()`
  走 `dict(self.config)` 合并，只更新它自己编辑的那十几项，**不负责清理键**；
  而 `self.config` 是启动时的快照，所以外部手删的键会被它下一次保存复活。
  `utils/config.py` 的 `save_raw_config()` 是读-改-写（保留式）。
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

这个项目的常态是**几个 agent 各管一块**（一位管 Qt、一位管 Tk），按目录分工、前后接力；
真正"两个人同时改同一份文件"是例外。但只要改动有重叠，**文件系统没有锁**：`write` 是
整文件覆盖，`edit` 是按原文替换，谁后写谁生效，没有任何冲突检测。所以下面的规矩是纪律，
不是建议。

### 接力（最容易出事的地方）

- **交接前（上一棒）**：按「测试范围」完成验证 → 把改动**提交**（别留半成品在
  工作区）→ 在 `docs/HANDOFF.md`（总）/ `docs/HANDOFF-qt-main.md`（Qt 侧）写清
  "做到哪、下一步、已知坑"；`docs/QT_MAIN_STATUS.md` 只是历史存档，不要再往里写现状。
- **接手时（下一棒）**：`git status --short` 应当是**干净**的；`git log --oneline -5` 看
  上一棒改了什么；先读交接文档再动手。看到 `M` 文件但没人说在改 → **先问**，别猜着改。
- **写作用域按目录分**：
  - Qt 侧：`ui/qt_main/`、`ui/qt_big_view.py`、`ui/qt_diff_view.py`、`ui/qt_frame_anim.py`、
    `ui/qt_win.py`、`ui/qt_host.py`、`ui/splash_qt.py`
  - Tk 侧：`ui/mw_*.py`、`ui/main_window.py`、`ui/dialogs.py`，以及 `ui/net_float.py`、
    `ui/preset_menu.py`、`ui/message_center.py`、`ui/toast.py` 等 Tk 专属控件
  - 公共层：`core/`、`utils/`、`tools/`、`docs/` —— 两边都要碰，改之前先打招呼
- **跨界改动**（例如 Qt 侧要读 Tk 侧新增的配置键）：只加不删，改完在 HANDOFF 记一句，
  让下一个人知道这个键两边都在用。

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
