# 开发者指南

这份文档面向需要运行源码、修改代码、增加测试或排查启动问题的人。项目本体位于 `Minecraft迁移工具/`，仓库根目录同时放着测试、打包脚本和文档。

## 项目定位

Minecraft Migration Tool 是一个 Windows 桌面应用。它把模组、配置、存档和用户明确加入的其它文件从一个 Minecraft 实例迁移到另一个实例。迁移逻辑集中在 `core/`，图形界面仅使用 PySide6 / Qt。

`app.py` 获取单实例锁后调用 `ui/qt_main/app_qt.py`。主窗口、放大查看和差异扫描共用 Qt 事件循环。
旧版的界面选择配置、环境变量以及跨界面宿主已退役，不会触发回落或另起主进程。
原 Tk 界面、桥接、旧依赖和测试保存在 [archive/tk](../archive/tk/README.md)，与正式构建和测试隔离。

## 环境准备

### 支持环境

- Windows 10 或 Windows 11
- Python 3.12
- Git
- 需要完整 PySide6。依赖以 [requirements.txt](../requirements.txt) 为准。`ui/qt_main/__init__.py` 也会查找产品目录和仓库根的 `_qt/` 便携安装，便携目录不进 Git。

### 安装依赖

以下命令从仓库根执行。先用 `python -V` 确认是 Python 3.12。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

请使用包含 Qt Quick、QML、QtMultimedia 的完整 PySide6。托盘、拖放与延迟图由 Qt 处理。
`Pillow` 用于图像处理，`numpy`、`nbtlib`、`lz4` 和 `xxhash` 用于区块功能。
`winotify` 用于 Windows 通知；没有 `murmurhash2` 时，CurseForge 指纹改由 Python 分块计算。

除启动分流与实验台一节外，下列命令都从**仓库根**执行。先检查实际加载的 Qt 组件，再启动主程序。Qt 初始化失败时排查依赖和系统错误提示。

```powershell
python -c "import PySide6; from PySide6 import QtMultimedia, QtQml, QtQuick; print(PySide6.__file__)"
python .\Minecraft迁移工具\app.py
```

## 启动分流

本节从产品目录运行。先在仓库根执行 `Push-Location .\Minecraft迁移工具`，结束后用 `Pop-Location` 返回。带 `--` 的条目是程序内部调用，排查普通启动请使用第一行。

| 入口 | 用途 | 注意事项 |
| --- | --- | --- |
| `python app.py` | 启动 Qt 主界面 | 由单实例锁协调二次启动 |
| `python app.py --wait-for-instance` | 等待旧实例退出 | 重启时内部使用 |
| `python app.py --splash-child` | 独立 Qt 闪屏进程 | 只负责闪屏，不创建主窗口 |
| `python app.py --crash-analyse` | 崩溃分析子进程 | 由诊断窗口调用，避免分析任务阻塞界面 |
| `python -m ui.qt_main` | 单独预览主窗口 | 复用字体、闪屏和背景。跳过正式入口的单实例、托盘、语言初始化和重启接线 |

`freeze_support()` 先接管打包后的多进程子进程。诊断分流在 DPI 初始化之前，闪屏分流在其后。正常路径才获取单实例锁并调用 `ui.qt_main.app_qt.run()`。源代码和发行版共用当前 Windows 账户的锁，即使指定了不同配置，第二次启动也可能唤回原窗口。验证启动或重启前请先从托盘退出已有实例。

### 独立动效实验台

在产品目录按需运行其中一条，关闭演示窗口后再运行另一条。

```powershell
python -m ui.qt_main.background_fx_demo
python -m ui.qt_main.buttons_fx_demo
```

两者分别演示交互背景和按钮反馈。用 `--help` 查看场景、变体和截图选项。实验台中的效果不代表正式设置已提供相应选项。对应的离屏测试见下文[按范围运行](#按范围运行)。

## 目录职责

```text
Minecraft迁移工具/
├─ app.py                  应用入口、启动分流、单实例和主窗口启动
├─ core/                   迁移、自检、扫描、联网元数据、崩溃分析、MCA 读写
├─ ui/                     大视图、差异、项目详情和共享 UI 组件
│  └─ qt_main/             Qt 主界面及其页面、背景、托盘和诊断窗口
├─ utils/                  配置、国际化、DPI、动画、音效和单实例等基础设施
└─ assets/                 图标、背景和其它运行时资源

tools/
├─ run_all.py              每个测试文件独立进程运行的测试调度器
├─ test_*.py               单元、回归和界面测试
└─ agent_board.py          多 agent 工作声明板
```

新增功能时应尽量把业务规则放在 `core/`，把平台和窗口行为放在 `ui/`，把跨界面基础设施放在 `utils/`。

## 配置、缓存和密钥

默认配置文件是用户主目录下的 `~/.minecraft_migrate_config.json`。测试和探针应通过 `MCTOOL_CONFIG` 指向临时文件，避免污染开发者的真实设置。

常用环境变量如下

| 变量 | 作用 |
| --- | --- |
| `MCTOOL_CONFIG` | 配置 JSON 文件的完整路径。迁移日志、档案、消息、图标和诊断快照跟随其父目录 |
| `MCTOOL_LANG` | 临时覆盖语言，可设为 `zh` 或 `en` |
| `MCTOOL_UI_SCALE` | 覆盖设计稿尺寸换算，实际屏幕缩放和设备像素比仍由系统与 Qt 决定 |
| `MCTOOL_SECRET_FILE` | 指定 CurseForge 密钥文件 |
| `MCTOOL_CURSEFORGE_KEY` | 运行时提供 CurseForge 密钥 |
| `MCTOOL_CF_KEY` | 打包脚本使用的开发者密钥注入变量，仅在明确设置时生效 |
| `MCTOOL_CF_PROXY_URL` | Cloudflare 中转地址（Worker 网址，如 `https://xxx.workers.dev`），与 `MCTOOL_CF_PROXY_TOKEN` 配对使用；运行时或打包注入时生效 |
| `MCTOOL_CF_PROXY_TOKEN` | 中转 APP_TOKEN，须与 Worker 上配置的 `APP_TOKEN` 一致；也可写进密钥文件的 `curseforge_proxy_url` / `curseforge_proxy_token` 字段 |
| `MCTOOL_UI_GPU` | 启动前设 `0` 关闭或 `1` 优先使用 GPU，未设置则读取 `ui_gpu`。硬件不可用时允许回退 |

### CurseForge 连接和构建

「设置 → 模组平台 → CurseForge 连接」可保存个人 Key 或展开「自定义中转」。地址必须是 HTTPS 基址，可有路径前缀和端口，不能带用户名、密码、查询串或片段。保存中转时必须同时输入地址和 APP_TOKEN。清除时只删除密钥文件中的对应字段。密钥文件损坏时原样保留，先在本机修复 JSON。请勿在日志或问题报告中附上此文件。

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

### 本地文件与配置写入

以下文件属于本机数据，不应提交到仓库

- `~/.minecraft_migrate_config.json`
- `~/.minecraft_migrate_secret.json`
- `~/.minecraft_migrate_image_secret.json`
- `~/.minecraft_migrate_video_secret.json`

图像和视频生成配置必须在运行时从用户主目录或环境变量读取。仓库内的源码、测试、文档和提交记录都不能包含 API Key 或接口域名。处理配置问题时也不要把完整密钥复制到日志或截图中。

新增设置时，先在 [config_schema.py](../Minecraft迁移工具/core/config_schema.py) 确定谁负责写入，再检查读取默认值、设置页应用和持久化。

| 写入来源 | 键组 | 例子与检查点 |
| --- | --- | --- |
| 主窗口保存时从控件取值 | `QT_RENDERED_KEYS` | `world`、`mod_list`、`dry_run`。同步更新 `window.py` 的 `save_config()` |
| 运行中更新的内存配置 | `QT_MEMORY_KEYS` | `theme`、`ui_gpu`、`card_matching`。检查设置应用时是否更新 `self.config` |
| 控件自行写盘 | `DIRECT_WRITE_KEYS` | 浮标坐标、背景路径与偏移。主窗口保存时须保留磁盘上的新值 |
| 兼容旧配置 | `LEGACY_KEYS`、`DROPPABLE` | 退役的界面选择键保留原值。`extra_defaults` 属于一次性迁移字段 |

主窗口通过 `qt_write_plan(snapshot, rendered)` 生成允许写回的字段，再用 `save_raw_config()` 合并磁盘内容。避免整份覆盖配置。运行 `python tools/run_all.py test_config_schema.py` 核对键组、写入范围和兼容性。

### 卡片后台匹配

- `card_matching` 默认开启，可在「设置 → 模组平台 → 模组卡片」关闭。分类开关 `online_tags` 默认关闭，独立控制放大查看中的分类查询。开启后，`core/mod_search.py` 的 `fetch_categories_cached()` 优先读取缓存，需要查询时向 Modrinth 提交模组 ID 或名称。
- 显示模组卡片后，`core/card_match.py` 按批次向 Modrinth 查询文件摘要。未匹配项才在已配置时尝试单个 CurseForge 指纹。这条匹配流程不发关键词、文件名、路径或文件内容，也不请求图库、下载或版本列表。
- 文件签名改变、匹配不明确、未联网或关闭窗口时不跳转。手动联网搜索始终显示候选。验证：`python tools/run_all.py card_match mod_identify qt_big_view qt_card_surface`。

## 测试

### 快速检查

纯文档改动检查差异、相对链接和命令即可。Python 改动可先检查语法并列出测试范围。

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

`run_all.py` 只枚举 `tools/` 下直接匹配 `test_*.py` 的文件。完整的 `test_*.py` 文件名精确匹配，其它关键词按文件名子串匹配。多个条件取并集并去重，任一条件没有命中都会报错。追加 `--list` 只列文件，`-v` 显示结果与耗时，`-j 1` 串行排障。无筛选参数时运行全仓测试。

**`qt` 按文件名筛选。** 共享逻辑的测试常常不含 `qt`。按改动从下表选取补测命令，先用 `--list` 检查范围。

| 改动 | 仓库根命令 |
| --- | --- |
| 配置兼容与设置页 | `python tools/run_all.py test_config_schema.py qt_main_settings_parity` |
| 迁移、备份、回滚和历史 | `python tools/run_all.py test_migration_regressions.py test_history_integrity.py qt_main_history_parity` |
| 模组匹配、图标与卡片 | `python tools/run_all.py card_match mod_identify search_icons qt_big_view qt_card_surface` |
| 崩溃日志选择 | `python tools/run_all.py test_crash_selection.py` |
| 存档区块读写与窗口 | `python tools/run_all.py mca qt_chunk` |
| 交互背景和按钮实验台 | `python tools/run_all.py qt_background_fx_demo qt_buttons_fx_demo` |

### 测试环境建议

在 PowerShell 中显式设置输出编码，避免 Windows 控制台的 GBK 造成乱码

```powershell
$env:PYTHONIOENCODING = "utf-8"
python tools/run_all.py qt
```

不要使用 `taskkill /F /IM python.exe` 排查测试。它会把其它测试进程和开发中的 Python 进程一起结束。`run_all.py` 会按测试文件记录的 PID 单独终止超时进程。

## 常见排障

### 启动时弹语言选择或读取了错误配置

正式入口检查配置中是否已有 `language`。单独设置 `MCTOOL_LANG` 可能仍会出现首次选择框。以下 PowerShell 示例在仓库根通过临时目录验证路径与语言，退出后自动清理，环境变量只在 Python 子进程内生效。

```powershell
Push-Location .\Minecraft迁移工具
@'
import json, os, subprocess, sys, tempfile
from pathlib import Path

with tempfile.TemporaryDirectory(prefix="mct-probe-") as tmp:
    cfg = Path(tmp) / "config.json"
    cfg.write_text(json.dumps({"language": "zh", "splash": False}), encoding="utf-8")
    env = dict(os.environ, MCTOOL_CONFIG=str(cfg), MCTOOL_LANG="zh",
               MCTOOL_SECRET_FILE=str(cfg.with_name("secret.json")))
    for name in ("MCTOOL_CURSEFORGE_KEY", "MCTOOL_CF_KEY",
                 "MCTOOL_CF_PROXY_URL", "MCTOOL_CF_PROXY_TOKEN"):
        env.pop(name, None)
    check = ("import os; from utils.config import CONFIG_FILE, load_raw_config; "
             "assert str(CONFIG_FILE) == os.environ['MCTOOL_CONFIG']; "
             "assert load_raw_config()['language'] == 'zh'; print('OK')")
    subprocess.run([sys.executable, "-B", "-c", check], env=env, check=True)
'@ | python -
Pop-Location
```

预期输出 `OK`。要用相同环境手动看主窗口，可将子进程参数改为 `[sys.executable, "-B", "app.py"]`，保留 `env` 和 `check=True`。退出时从托盘结束该实例。临时配置不改变单实例锁、用户主目录下的分类缓存或致命错误日志，详见[本地数据与日志](../README.zh-CN.md#本地数据与日志)。

### Qt 窗口无法打开

源码版请核对当前解释器、Qt 组件及便携包路径。缺少组件时在仓库根运行 `python -m pip install -r requirements.txt`。ZIP 版请完整解压并保留 `_internal`。免安装版先核对本机可用空间和安全软件提示，安装版可从开始菜单重新启动。切换版本前先从托盘退出。

### 测试单跑通过，合并运行失败

优先使用 `python tools/run_all.py qt -j 1` 复现。常见原因是多个测试共享 Qt 事件循环、计时器或模块级 monkeypatch。不要把 `unittest discover` 的单进程结果当成 CI 信号。

### Windows 缩放后布局异常

先固定设计稿换算，复现后清理本次设置或恢复旧值。

```powershell
$previousScale = $env:MCTOOL_UI_SCALE
try {
    $env:MCTOOL_UI_SCALE = "1.25"
    python tools/run_all.py qt_main
} finally {
    $env:MCTOOL_UI_SCALE = $previousScale
}
```

检查分数缩放的描边和圆角时，还要在目标显示器上核对实际设备像素比，保留未缩放的原始截图，同时检查主窗口和对应子窗。高 DPI 初始化必须发生在创建任何窗口之前。

### 迁移任务或扫描任务卡住

先看主界面执行日志和用户目录下的致命错误日志 `~/.minecraft_migrate_fatal.log`。不要直接删除目标实例或历史备份。迁移引擎设计为先检查空间、再备份、最后复制，排查时应保留现场并使用回滚入口。

## 更新内置模组色表

普通用户打开独立存档就能使用内置颜色。以下步骤供维护者扩充发行版的色表。

1. 将 [MCT Colors](../forge-color-collector/README.md) 装入 Forge 1.20.1 测试实例。
   建议关闭个人材质包，在平原执行 `/mctcolors`，减少特定材质和群系带来的偏色。
   等待完成提示，保留实例根目录中的 `mct-colors.json`。采集其它整合包时可保留多份结果。
2. 在仓库根运行以下命令，先预览再合并。将示例路径换成实际文件路径。

   ```powershell
   python tools/build_mca_palette.py "D:\实例甲\mct-colors.json" "D:\实例乙\mct-colors.json" --dry-run
   python tools/build_mca_palette.py "D:\实例甲\mct-colors.json" "D:\实例乙\mct-colors.json"
   python tools/run_all.py mca qt_chunk -j 2
   ```

3. 检查 [mod_colors_1_20.json](../Minecraft迁移工具/core/mca/data/mod_colors_1_20.json) 的差异。
   重启源码版即可预览。打包时 `core/mca/data` 整个目录随应用发布，导出原件、采色模组和游戏资源无需分发。

合并只收录模组方块，保留未涉及的 ID。相同 ID 以最后一份采色表的默认色和整组状态为准。
程序忽略导出文件中的无关字段，输入有误或合并结果超过 16 MiB、150,000 项时保留旧表。
用 `--output` 可以指定另一份待更新的表。

还没有客户端实测数据时，也可以直接从模组 JAR 提取贴图基色。可重复使用 `--mods`，
可选的 `--client` 提供原版模型和贴图。该模式只补缺，跳过无法取色的方块，不执行模组代码，不加载个人资源包。

```powershell
python tools/build_mca_palette.py --mods "D:\实例甲\mods" --client "D:\实例甲\1.20.1.jar"
```

## 打包

仓库根的 `打包_命令行.bat` 使用 `py -3.12`，可能和激活的虚拟环境不同。先比较两条命令输出的解释器路径。若依赖缺失，用 `py -3.12 -m pip install -r requirements.txt` 安装到打包解释器。

```powershell
python -c "import sys; print(sys.executable)"
py -3.12 -c "import sys; print(sys.executable); import PyInstaller, PySide6; from PySide6 import QtMultimedia, QtQml, QtQuick; print(PySide6.__file__)"
```

关闭运行中的发行版，确认旧的 `dist/app` 已解除占用后再清理并构建。命令行脚本使用 `--onedir`。直接分发目录版时需保留整个 `dist/app/`，也可以继续封装成单个 EXE。凭据来源与构建限制见 [CurseForge 连接和构建](#curseforge-连接和构建)。

```powershell
cmd /c .\打包_命令行.bat nopause
```

### 封装免安装版和安装版

先用上面的命令构建干净的 `dist/app`。两种 EXE 共用这批文件，封装阶段不会重新编译 Python，也不会移除之前注入的凭据。不要用含私人 Key 的目录版制作公开包。

在 64 位 Windows 上使用系统 .NET Framework 4 的 C# 编译器（`%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe`）。生成安装版还需要 NSIS 3。以下命令任选一条，在仓库根执行。

```powershell
# 仅生成免安装版
py -3.12 tools/windows/build.py --portable-only

# 同时生成两版，makensis.exe 已在 PATH 中
py -3.12 tools/windows/build.py

# 自定义输入、输出和 NSIS 路径
py -3.12 tools/windows/build.py --onedir dist/app --out dist --makensis "C:\Program Files (x86)\NSIS\makensis.exe"
```

[封装脚本](../tools/windows/build.py)默认输出到 `dist/`，会替换同名 EXE。请将输出放在输入目录之外。脚本会检查主程序、Qt 插件、示例视频、色表和诊断规则等关键文件。

| 输出 | 启动与维护 |
| --- | --- |
| `MCTool-v6-Portable.exe` | [启动器](../tools/windows/Portable.cs)首次启动校验内嵌 ZIP，解压到临时目录，完成后移入 `%LOCALAPPDATA%\MCTool\Portable\<包哈希前16位>`。后续检查完成标志、关键文件大小和主程序哈希。包内容改变时会另建缓存，旧版缓存仍保留。 |
| `MCTool-v6-Setup.exe` | [NSIS 脚本](../tools/windows/installer.nsi)在组件页后提供目录选择，默认安装到 `%LOCALAPPDATA%\Programs\MCTool`，为当前用户创建开始菜单快捷方式和卸载入口。重新安装从 `InstallLocation` 读取原位置。每个账户只有一个卸载入口，换目录前需先卸载旧版。卸载清单从本次封装的文件生成，只移除清单中的程序文件、快捷方式、卸载器及空目录。 |

### 发布前验证

命令行和图形构建配置都应包含 `assets/backgrounds/main.mp4`。目录版和免安装缓存的实际位置是 `_internal/assets/backgrounds/main.mp4`。正常打包无需复制个人背景或配置文件。

```powershell
python tools/run_all.py qt_backdrop qt_main_settings_parity qt_popup_backdrop qt_card_surface config_schema source_hygiene
```

请用[隔离配置](#常见排障)逐项验证。

- 可执行文件能启动主界面。
- 旧版配置仍进入 Qt；没有打入旧界面和 Tcl/Tk 运行库。
- 拖放、系统托盘和 Windows 通知按依赖情况正常工作。
- 新配置默认纯色，打开设置不会启动视频。点「内置示例」后主窗口播放，重启或换一个版本缓存后仍使用当前包内的视频。「清除」后重启保持纯色。
- 「选择文件…」保留本地文件路径。选中时检查失败会保留原背景。若文件随后被移动，或运行时解码失败，背景可能变为纯色。
- 免安装版再次运行时复用缓存。安装版在含中文和空格的路径下测试安装、原地升级和卸载。选择无关非空目录时应可返回重选。检查快捷方式和卸载入口使用所选路径，确认卸载后保留额外文件。静默安装通过 `/S /D=完整路径` 指定位置，`/D=` 放在最后，跳过页面时仍需校验目录。
- Qt Quick 卡片、视频背景、区块预览和本地诊断规则可用。配置、密钥和日志使用预期的用户数据路径。

## 修改和交接流程

每次修改前先检查工作声明板和文件内容。以下 PowerShell 示例从仓库根运行，先换成自己的唯一 ID 和实际路径。

```powershell
$agentId = 'agy-docs'
$targets = @('docs/README.md')
python tools/agent_board.py status
python tools/agent_board.py check --as $agentId @targets
git status --short
git diff -- @targets
git diff --cached -- @targets
```

逐一对照文件内容和改动归属。确认无冲突后，首次认领用 `python tools/agent_board.py claim $agentId -t "更新导航" -f @targets`。 已认领的文件每次写入前也要重复检查。重命名时包含新旧路径。扩大范围用 `add-files`。遇到他人认领、改动或归属不明时先停手协调。

收工时按 [AGENTS.md](../AGENTS.md#收工核对与交接) 核对看板、工作区、暂存区和本次提交。每个改动的已跟踪文件都要认领，留言列全路径、原因、提交状态和验证结果。自己的改动全部提交后才用 `done --note`。仍有未提交改动时保留对应认领，用 `ping -s paused --note` 记录下一步。详见[协作指南](AGENT_COLLAB.md)。

## 文档维护清单

- 用户可见行为变化时同步 `README.md`、`README.zh-CN.md` 和 `Minecraft迁移工具/README.md`。
- 新增命令、环境变量或测试入口时同步本文件。
- 新增 Qt 线程、进程或窗口约束时同步 `HANDOFF.md` 或 `HANDOFF-qt-main.md`。
- 方案文档中的设想落地后，更新方案状态，避免把历史计划误读为现状。
- 文档只写已经验证的行为。无法在当前环境验证的内容要明确标注限制。
