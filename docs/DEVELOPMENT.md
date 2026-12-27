# 开发者指南

这份文档面向需要运行源码、修改代码、增加测试或排查启动问题的人。项目本体位于 `Minecraft迁移工具/`，仓库根目录同时放着测试、打包脚本和文档。

## 项目定位

Minecraft Migration Tool 是一个 Windows 桌面应用。它把模组、配置、存档和用户明确加入的其它文件从一个 Minecraft 实例迁移到另一个实例。迁移逻辑集中在 `core/`，Tk 与 Qt 界面共享这套逻辑和配置。

项目目前提供两套主界面

- Tk 是默认后端，入口是 `app.py`。
- Qt 是可选后端，入口是 `ui/qt_main/app_qt.py`，由 `MCTOOL_MAIN=qt` 或配置项 `main_window_backend="qt"` 选择。
- Tk 主进程需要 Qt 大视图或差异窗口时，会用 `python app.py --qt-host <request.json>` 启动只含 Qt 的子进程。
- 一个进程内不能同时创建 Tk 和 Qt 的窗口。这个约束是启动分流和 Qt 子进程设计的基础。

## 环境准备

### 支持环境

- Windows 10 或 Windows 11
- Python 3.12
- Git
- Qt 功能需要 PySide6。仓库根目录的 `_qt/` 可以作为便携安装目录，但它不进 Git。

### 安装依赖

在仓库根目录执行

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

如果只需要默认 Tk 界面，仍建议安装 `requirements.txt` 中的必需依赖。常用可选依赖的作用如下

| 依赖 | 作用 | 缺少时的表现 |
| --- | --- | --- |
| `tkinterdnd2` | 文件拖放 | 仍可用按钮和文件对话框添加内容 |
| `pywin32` | 系统托盘 | 关闭窗口时不能挂到托盘 |
| `pywinstyles` | Windows 标题栏样式 | 使用系统默认标题栏 |
| `matplotlib` | 网络延迟曲线 | 曲线区域不可用 |
| `numpy` | 浮标粒子和边缘光带加速 | 使用较慢的 Python 路径 |
| `PySide6` | Qt 大视图、差异窗口和 Qt 主界面 | 自动回退到 Tk 窗口 |
| `nbtlib`、`lz4`、`xxhash` | `core/mca` 区域文件模块 | 不影响普通迁移，使用该模块时需安装 |

直接运行源码前先切换到产品目录

```powershell
Set-Location .\Minecraft迁移工具
python app.py
```

也可以用环境变量临时选择 Qt 主界面

```powershell
$env:MCTOOL_MAIN = "qt"
python app.py
```

Qt 不可用或初始化失败时，应用会回退到 Tk。要排查 Qt 是否真的被加载，可检查启动日志中记录的 `PySide6.__file__`，或在同一环境执行

```powershell
python -c "import PySide6; from PySide6 import QtMultimedia; print(PySide6.__file__)"
```

## 启动分流

`Minecraft迁移工具/app.py` 在导入大部分项目模块之前处理内部参数。常见入口如下

| 入口 | 用途 | 注意事项 |
| --- | --- | --- |
| `python app.py` | 启动主界面 | 默认使用配置中的后端，缺省为 Tk |
| `python app.py --qt-host <request.json>` | Tk 主进程请求 Qt 大视图或差异窗口 | 这是内部入口，不用于日常手动启动 |
| `python app.py --splash-child` | 独立 Qt 闪屏进程 | 只负责闪屏，不创建主窗口 |
| `python app.py --crash-analyse` | 崩溃分析子进程 | 由诊断窗口调用，避免分析任务阻塞界面 |
| `python -m ui.qt_main` | Qt 主界面的模块入口 | 适合单独做 Qt 启动排查 |

修改 `app.py` 的导入顺序时要特别谨慎。高 DPI 初始化、Qt 子进程分流、闪屏分流、单实例锁和 Tk 导入之间存在顺序约束。打包后的 multiprocessing 子进程还会重放入口，因此 `freeze_support()` 和参数分流不能随意后移。

## 目录职责

```text
Minecraft迁移工具/
├─ app.py                  应用入口、启动分流、单实例和主窗口选择
├─ core/                   迁移、自检、扫描、联网元数据、崩溃分析、MCA 读写
├─ ui/                     Tk 界面、Qt 宿主、大视图和共享 UI 组件
│  └─ qt_main/             Qt 主界面及其页面、背景、托盘和诊断窗口
├─ utils/                  配置、国际化、DPI、动画、音效和单实例等基础设施
└─ assets/                 图标、背景和其它运行时资源

tools/
├─ run_all.py              每个测试文件独立进程运行的测试调度器
├─ test_*.py               单元、回归和界面测试
└─ agent_board.py          多 agent 工作声明板
```

新增功能时应尽量把业务规则放在 `core/`，把平台和窗口行为放在 `ui/`，把跨界面基础设施放在 `utils/`。Tk 和 Qt 需要共享同一行为时，优先修改共享层，再分别补界面测试。

## 配置、缓存和密钥

默认配置文件是用户主目录下的 `~/.minecraft_migrate_config.json`。测试和探针应通过 `MCTOOL_CONFIG` 指向临时文件，避免污染开发者的真实设置。

常用环境变量如下

| 变量 | 作用 |
| --- | --- |
| `MCTOOL_CONFIG` | 指定配置文件路径 |
| `MCTOOL_MAIN` | 临时覆盖主界面后端，可设为 `tk` 或 `qt` |
| `MCTOOL_LANG` | 临时覆盖语言，可设为 `zh` 或 `en` |
| `MCTOOL_UI_SCALE` | 固定界面缩放，适合测试布局 |
| `MCTOOL_SECRET_FILE` | 指定 CurseForge 密钥文件 |
| `MCTOOL_CURSEFORGE_KEY` | 运行时提供 CurseForge 密钥 |
| `MCTOOL_CF_KEY` | 打包脚本使用的开发者密钥注入变量，仅在明确设置时生效 |
| `MCTOOL_CF_PROXY_URL` | Cloudflare 中转地址（Worker 网址，如 `https://xxx.workers.dev`），与 `MCTOOL_CF_PROXY_TOKEN` 配对使用；运行时或打包注入时生效 |
| `MCTOOL_CF_PROXY_TOKEN` | 中转 APP_TOKEN，须与 Worker 上配置的 `APP_TOKEN` 一致；也可写进密钥文件的 `curseforge_proxy_url` / `curseforge_proxy_token` 字段 |
| `DSH_NO_QT_SPLASH=1` | 禁用独立 Qt 闪屏，改用进程内闪屏 |

### CurseForge 连接和构建

Qt 和 Tk 的「设置 → 迁移与分类 → 模组分类标签」都能保存个人 Key 或展开「自定义中转」。地址必须是 HTTPS 基址，可有路径前缀和端口，不能带用户名、密码、查询串或片段。保存中转时必须同时输入地址和 APP_TOKEN。清除时只删除密钥文件中的对应字段。密钥文件损坏时原样保留，先在本机修复 JSON。请勿在日志或问题报告中附上此文件。

- 「测试」优先用输入框里尚未保存的个人 Key 直连。输入框留空可测当前线路。中转输入尚未保存时会提示先保存。
- 正常查询依次选取环境变量中转、密钥文件中转、密钥文件个人 Key、`MCTOOL_CURSEFORGE_KEY`、内置中转、私有构建的内置 Key。中转按来源取完整一对，半对跳过，地址或令牌无效时提示修正。没有凭据时只查 Modrinth。
- 使用中转时，运营方能看到来源 IP、User-Agent、搜索词、筛选参数和项目 ID。支持识别的中转还会收到单个 32 位文件指纹。文件长度和 SHA-1 在客户端核对，不上传 JAR 内容或本地路径。Modrinth 独立接收 SHA-512。
- 网络状态灯跟随当前线路。直连探测目标 TCP 端口，经系统 HTTP 代理时建立 CONNECT 隧道并验证目标 TLS。探测不调用目标 API，也不发送个人 Key 或中转令牌。连接成功仅表示网络可达，凭据另用「测试」按钮验证。
- 公开构建可同时设置 `MCTOOL_CF_PROXY_URL` 和 `MCTOOL_CF_PROXY_TOKEN`。只要缺一项就停止打包。`MCTOOL_CF_KEY` 只用于维护者私有构建，禁止分发含直连 Key 的产物。三个变量都不设，构建就没有默认凭据。桌面程序中的混淆内容可以还原，公开中转令牌要按可提取处理。
- `打包_命令行.bat` 与 `打包.bat` 共用 `生成内置Key.py`。打包前清除旧的 `Minecraft迁移工具/utils/_build_seed.py` 和对应字节码。写入、校验或清理失败时返回非零。常规构建结束后再次清理。`keyonly` 专供手工生成，使用后执行 `py -3.12 -B 生成内置Key.py --clean` 清理。分发时只取构建产物，不附带构建缓存。

### 部署 Cloudflare Worker

1. 在 Cloudflare Workers 中新建或选择项目，使用模块模式部署 [worker.mjs](../tools/curseforge_proxy/worker.mjs)。在 Worker 的 Secrets 中配置 `CURSEFORGE_API_KEY` 和 `APP_TOKEN`。仅在受信的部署环境中填写真实值。不要将上游 Key 写入客户端或仓库。
2. 在客户端配好同一对 Worker 基址和 APP_TOKEN，点击「测试」。Worker 在请求头中检查 `X-MCT-App-Token`，向上游仅使用服务端的 `x-api-key`。401/403 表示中转令牌被拒绝，502 且错误码为 `upstream_auth` 表示上游鉴权失败。429 可能来自中转或上游，先暂停查询。
3. GET `/mods/search` 固定 Minecraft 游戏与模组类别，GET `/mods/{id}/files` 查询发布文件，两者每页最多 50 条。GET `/fingerprints/432` 返回能力标记，只有明确支持时客户端才向同一路径 POST 单个无符号 32 位指纹。仅对上游命中的项目由 Worker 内部补查 `/mods/{id}`，每次最多 3 个。旧中转可通过文字搜索与文件列表回退。
4. 默认防护在每个 Worker 实例内按来源 IP 和自然分钟计数，每分钟允许 240 次通过鉴权的请求，最多保留 2048 个地址。实例重建、分流或记录淘汰都会影响计数。生产环境可配置名为 `RATE_LIMITER` 的 Cloudflare 限流绑定，启用后采用绑定的策略。轮换 APP_TOKEN 时须同步客户端和含内置中转的构建。
5. 离线验证使用 `node --test tools/curseforge_proxy/worker.test.mjs` 和 `python tools/run_all.py curseforge identify settings_parity qt_mod_style search_icons`。搜索按 [官方枚举](https://docs.curseforge.com/rest-api/) 的 `TotalDownloads=6` 降序请求。仅筛选加载器时用 `modLoaderTypes`，同时指定游戏版本时用 `modLoaderType`。

以下文件属于本机数据，不应提交到仓库

- `~/.minecraft_migrate_config.json`
- `~/.minecraft_migrate_secret.json`
- `~/.minecraft_migrate_image_secret.json`
- `~/.minecraft_migrate_video_secret.json`

图像和视频生成配置必须在运行时从用户主目录或环境变量读取。仓库内的源码、测试、文档和提交记录都不能包含 API Key 或接口域名。处理配置问题时也不要把完整密钥复制到日志或截图中。

配置键的权威列表在 `ui/main_window.py` 的 `save_config()`。新增配置键时要同时确认 `load_config()` 的读取时机和保存逻辑。Qt 主界面使用保留式合并保存，Tk 主界面会按自己的完整键集合重建配置，不能假设两边的保存行为相同。

## 测试

### 快速检查

文档或低风险 Python 改动可以先执行

```powershell
python -m compileall -q .\Minecraft迁移工具
python tools/run_all.py qt --list
```

### 默认全量测试

日常开发中的全量测试指 Qt 测试集合

```powershell
python tools/run_all.py qt
```

测试调度器会为每个测试文件创建独立进程，并为每个进程准备临时配置和空的密钥路径。这样可以隔离 `QApplication`、定时器和 monkeypatch 的全局状态。

### 按范围运行

```powershell
python tools/run_all.py qt_main
python tools/run_all.py qt_gpu qt_video_gl
python tools/run_all.py test_migration_regressions
python tools/run_all.py qt -j 1
python tools/run_all.py qt -v
```

- 关键词会按文件名匹配，多个关键词取并集。
- `-j 1` 适合复现动画和定时器相关问题。
- `-v` 输出每个测试文件的结果和耗时。
- 不指定关键词会运行仓库中的全部 `test_*.py` 文件。只有用户明确要求全仓验证或改动涉及共享层、配置兼容、迁移读写时才优先跑这一组。

### 测试环境建议

在 PowerShell 中显式设置输出编码，避免 Windows 控制台的 GBK 造成乱码

```powershell
$env:PYTHONIOENCODING = "utf-8"
python tools/run_all.py qt
```

不要使用 `taskkill /F /IM python.exe` 排查测试。它会把其它测试进程和开发中的 Python 进程一起结束。`run_all.py` 会按测试文件记录的 PID 单独终止超时进程。

## 常见排障

### 启动时弹语言选择或读取了错误配置

检查 `MCTOOL_CONFIG` 是否指向一个已存在且包含至少 `language` 的 JSON 文件。测试时可使用

```powershell
$env:MCTOOL_CONFIG = "$pwd\\_dctest\\config.json"
$env:MCTOOL_LANG = "zh"
```

### Qt 窗口无法打开

先确认当前 Python 和应用实际使用的是同一份 PySide6。再检查 `QtMultimedia` 是否能导入。若只需要继续使用迁移功能，可清除 `MCTOOL_MAIN` 或把配置中的主界面后端改回 `tk`。Qt 大视图失败时，应用会尝试使用 Tk 回退窗口。

### 测试单跑通过，合并运行失败

优先使用 `python tools/run_all.py qt -j 1` 复现。常见原因是多个测试共享 Qt 事件循环、计时器或模块级 monkeypatch。不要把 `unittest discover` 的单进程结果当成 CI 信号。

### Windows 缩放后布局异常

先用固定缩放复现

```powershell
$env:MCTOOL_UI_SCALE = "1.25"
python tools/run_all.py qt_main
```

涉及物理像素输入框、圆角绘制、背景图或窗口几何时，同时检查 Qt 主界面和 Tk 主界面。高 DPI 初始化必须发生在创建任何窗口之前。

### 迁移任务或扫描任务卡住

先看主界面执行日志和用户目录下的致命错误日志 `~/.minecraft_migrate_fatal.log`。不要直接删除目标实例或历史备份。迁移引擎设计为先检查空间、再备份、最后复制，排查时应保留现场并使用回滚入口。

## 打包

打包入口是仓库根目录的 `打包_命令行.bat`。修改打包相关内容前先关闭正在运行的 `app.exe`，再清理旧的 `dist/app`。Qt 打包需要可用的 PySide6 和多媒体插件。

```powershell
cmd /c .\\打包_命令行.bat nopause
```

打包后至少检查以下内容

- 可执行文件能启动主界面。
- Tk 与 Qt 后端都能按配置选择。
- 拖放、系统托盘和 Windows 通知按依赖情况正常工作。
- Qt 多媒体插件能加载，视频背景失败时能回退到静态背景。
- 用户配置、密钥和日志仍然位于用户目录，而不是程序目录。

## 修改和交接流程

仓库启用了工作声明板。每次修改文件前执行以下检查

```powershell
python tools/agent_board.py status
python tools/agent_board.py check --as <你的id> <目标路径...>
git status --short
python tools/agent_board.py claim <你的id> -t "任务说明" -f <目标路径...>
```

收工时逐文件核对 `git diff`、`git diff --cached` 和 `git status`。已提交的文件用 `agent_board.py done` 留下路径、原因、提交号和验证结果。仍未提交的文件保留认领并标记为 paused，不要用 `git checkout -- .`、`git reset --hard`、`git stash` 或 `git clean -fd` 清理工作区，因为这些命令可能删除其它人的未提交内容。更完整的协作规则见 [AGENT_COLLAB.md](AGENT_COLLAB.md)。

## 文档维护清单

- 用户可见行为变化时同步 `README.md` 和 `README.zh-CN.md`。
- 新增命令、环境变量或测试入口时同步本文件。
- 新增 Qt/Tk 线程、进程或窗口约束时同步 `HANDOFF.md` 或 `HANDOFF-qt-main.md`。
- 方案文档中的设想落地后，更新方案状态，避免把历史计划误读为现状。
- 文档只写已经验证的行为。无法在当前环境验证的内容要明确标注限制。
