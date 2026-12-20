# Minecraft-Migration-Tool 重构进程报告

> **快照**：`HEAD = 9dd44cc`「恢复卡片底板和图标的弹性动效…」，分支 `feature/qt-update-fixes`，领先 `main` 34 个提交、领先 `origin/feature/qt-update-fixes` 6 个；工作区无已跟踪文件改动，仅 10 个未跟踪文件（5 张 `_demo_modmig/*.png`、5 个根目录 `_*.txt`）；`tools/test_*.py` 74 个、`def test` 1561 个。
> **证据约定**：行号均基于上述 HEAD。「实测」= 本次在仓库内执行 `git` / `grep` / `ls` / `python -B` 得到；「文档自述」= 仅文档声称、未复算；「未确认」= 无证据。全部只读，未修改任何文件。
> **口径警示**：这是**带时刻的横截面快照**，不是稳定事实。仓库在调研期间已推进多次（HEAD 从 `52c613f` → `9dd44cc`，ahead 从 3 → 6），§6/§8 的每条状态都会在数十分钟内过期，引用前请重新核 `git log -1`。

---

## 1. 一句话结论

**业务层（`core/`）方向干净、不是重构主战场；真正的战场是「Tk 主界面 → Qt 主界面」的第二套平行实现，以及两个 5000 行单体（`ui/qt_main/window.py` 5444 行 / `ui/qt_big_view.py` 5060 行）的拆分。前者主体已可用，后者刚开始动（`52c613f` 才抽出 `ui/qt_mod_style.py` 331 行）。**

同时必须纠正一个前提：本仓库**不是**「把 Java 的 MCA Selector 重写成 Python 工具」。git 全史无 Java 侧对照痕迹；`core/mca/` 是 2026-12-05 一次性新增 12 模块、12-16 再补 3 个（`8cd509a` / `dbf834a`，见 `docs/MCA_MODULE.md:12-16`）。产品本体是**Minecraft 整合包迁移工具**，MCA Selector 的区块能力只是被移植成内部库。

**不给「完成度百分比」**：三个方向的分母（Tk 有多少功能点、结构重构的目标态）从未定义，任何百分数都是单方向推断、零交叉验证。替代用可核验硬坐标：

| 硬坐标 | 值 | 含义 |
|---|---|---|
| `main` 与 `HEAD` 距离 | 34 提交（实测 `git rev-list --count main..HEAD`） | 主干停在 2026-11-22 |
| `main` 中 `core/mca/` 文件数 | **0**（实测 `git ls-tree -r --name-only main -- .../core/mca`） | 区块能力未进主干、未发布 |
| 未推送提交 | 6（实测） | 协作可见性滞后 |
| `dist/app/app.exe` 时间戳 | **2026-11-01 14:19:32**（实测 `stat`） | 现有产物不含 12-05 之后的任何代码 |
| 已完成的拆分动作 | `b9f6498`（main_window 8134→348，12 mixin）、`84cac4f`（Qt 主界面 + 层抽离）、`52c613f`（样式模块抽取） | 三个可点名的里程碑 |
| 未拆的 god class | `QtMainWindow` 单类 262 方法 / 5444 行 | 一处未拆 |

---

## 2. 项目是什么

**定位**：在 Minecraft 实例之间搬运 mods / config / saves / 其它文件的 Windows 桌面工具，v5.0.0 已发布（`Minecraft迁移工具/version_info.txt:20`、`README.md:293`、tag `v5.0.0`=`8669d3d` 2026-11-01）。当前正把界面从 Tk 迁到 PySide6，并把 MCA Selector 的区块能力移植成内部库 `core/mca`。

| 层 | 技术 | 依据（实测） |
|---|---|---|
| 语言 / 规模 | 主包 **157 个 .py / 92,384 行** | `find\|wc` |
| GUI | **两套并行**：Tk（`ui/main_window.py` 828 + 12 个 `mw_*.py`）+ PySide6（`ui/qt_main/` 39 文件 / 28,882 行） | `wc` / `ls` |
| 测试 | 标准库 `unittest` + 自研运行器 `tools/run_all.py`；无 pytest / 无 CI / 无覆盖率 | tests 方向 |
| 打包 | PyInstaller 6.22.3 `--onedir --windowed`，入口 `app.py`，产物 `dist/app/` | tests 方向 |
| 区块 / NBT | `nbtlib==2.0.4` + `lz4==4.4.5` + `xxhash`，字符串编解码被 `core/mca/mutf8.py` 替换为 Java MUTF-8 | tests / layout |
| 静态检查 | **零**（无 mypy / ruff / flake8 / pyproject / setup.cfg / pytest.ini） | signals |

**Python 版本**：`3.12` 只在 `打包_命令行.bat` 的 `py -3.12` 出现，仓库内无 `requires-python`、无运行时版本断言 → 「运行时要求 3.12」**未确认**（`core/__pycache__` 里同时存在 `cpython-310` 与 `-312` 字节码，说明开发机跑过 3.10/3.12 两个解释器）。

---

## 3. 目录与模块现状

### 3.1 精简目录树（行数为本次实测，来源见末列）

```
Minecraft-Migration-Tool/
├── Minecraft迁移工具/                  # 产品本体（仓库根不是包）
│   ├── app.py                 913      # 唯一正式入口                      [layout]
│   ├── core/                  15,896   # 业务层，12 个顶层 py + mca/ + crash_analyser/
│   │   ├── migrator 1124 / scanner 904 / mod_search 725 / migration_plan 259 / precheck 245
│   │   ├── mca/              4,341(15 文件)   存档区块库（移植 MCA Selector）
│   │   └── crash_analyser/   5,480(15 文件) + rules/ 2,274(4 文件) = 7,754
│   ├── ui/                  64,504(85 文件)   # GUI 层，两套完整实现
│   │   ├── main_window 828 + mw_*.py（12 mixin，mw_migration 2020 / mw_pages 1850 / mw_lists 1563 / mw_settings 1587）
│   │   ├── qt_big_view 5060 / net_float 2292 / flip_button 1724
│   │   └── qt_main/         28,882(39 文件)：window 5444 / chunk_page 3015 / backdrop 1818 / settings 1738 / qt_mod_style 331
│   └── utils/               10,811(23 文件)   # 横切层（实为混装）
├── tools/                    74 个 test_*.py，另 run_all.py / _testcfg.py / _mca_truth.py / agent_board.py   [tests/board]
├── docs/                     19 文件（HANDOFF 总册 + 分册 + 方案 + perf-notes）                          [实测 ls]
├── legacy/Minecraft存档迁移工具.py   2940 行  v4 单文件，只存档                                        [legacy]
├── _qt/                      vendored PySide6 6.11.2（gitignore，打包 --paths 依赖）                    [legacy/tests]
├── _dctest/                  手工探针场（gitignore）                                                   [legacy]
└── _demo_modmig/             独立只读 demo（模组跨版本识别）                                            [legacy]
```

分层体量：`ui/` 64,504（70%）· `core/` 15,896（17%）· `utils/` 10,811（12%）。

### 3.2 主入口与启动顺序（顺序本身是硬约束）

`Minecraft迁移工具/app.py`（`main()` 在 `:289`，`if __name__` 在 `:913`）：

1. `:12-17` `multiprocessing.freeze_support()` — 必须早于任何 Tk/Qt/锁创建，否则 PyInstaller 下区块扫描子进程会递归建窗。
2. `:18-23` + `:131` 先钉 `tempfile.tempdir`，**早于 import 任何项目模块**（import 期一次 `mkdtemp()` 就会把路径缓存进 `tempfile`）。
3. `:30` `from utils.dpi import UI_SCALE` —— **import 即改全进程 DPI 感知**（`utils/dpi.py:83-84`）。
4. 三条子进程 CLI 各自 `sys.exit`：`--crash-analyse`（`:33-38`，隔离 GIL）、`--splash-child`（`:41-46`）、`--qt-host`（`:53-57`，**必须早于 `import tkinter`**）。
5. `main()`：单实例锁 → 已存在则三级兜底唤起 → 后端分流 `_想用Qt主界面()`（实测 `:246`；调用点 `:320`/`:345`）读 `main_window_backend`，缺省 `"tk"` → Qt 走 `app_qt.run()`（实测 `def run(` 在 `ui/qt_main/app_qt.py:103`），失败且 PySide6 已进 `sys.modules` 则 `_重启为纯Tk进程()`（实测 `:263`，调用点 `:358`）另起干净进程。
6. `utils.hangwatch.start(root)`：主线程看门狗，>1s 卡顿写 `~/.minecraft_migrate_hang.log`。

Qt 侧对称链路：`ui/qt_main/app_qt.py::run()` `:103` 起（QApplication → 字体 → 单实例 → 首启语言 → i18n → fx → 闪屏 → 主窗 → backdrop → 托盘 → exec）。

### 3.3 分层判断：core 干净，utils 混装，ui 双份

**core/ 方向是干净的**：`core/` 内零 `import tkinter` / `PySide6` / `from ui`；`crash_analyser/__init__.py` docstring 明写「不碰 UI、不碰 Qt」。

**两处边界破损**：

| 破损 | 证据（实测） |
|---|---|
| UI 直接 import core 私有成员 **8 处 / 6 文件** | `ui/main_window.py:108`（`_RESTORE_PARTS`）、`ui/mw_lists.py:11`（`_is_safe_path`）、`ui/mw_migration.py:988`（`_RESTORE_PARTS`）、`ui/mw_settings.py:1500`（`_RESTORE_PARTS`）、`ui/qt_big_view.py:42`（`_is_safe_path`）、`ui/qt_main/window.py:1192 / 2063 / 2968` |
| **core 内部也在用同一把私有名**（草稿未覆盖） | `core/list_check.py`、`core/list_ops.py` 用 `_is_safe_path`；`core/migration_plan.py` 用 `_BACKUP_DIRS`/`_BACKUP_ROOT_FILES`；`core/precheck.py` 用 `_is_safe_world_name`/`_checked_path` |
| core 反向依赖 utils **21 处** | `utils.i18n.trp`（`migrator.py:13`、`migration_plan.py:8`、`mod_search.py:27`、`extra_presets.py:9`）、`utils.history_store`（`migrator.py:347,1108`）等 → **不只是 i18n** |

私有符号本体：`core/migrator.py:28 def _is_safe_path`、`:379 _RESTORE_PARTS`。注意 `:652 def backup_parts_available` **已经是公开函数**——说明「把备份布局提升为公开 API」这条路项目自己开了一半，缺的是 `_is_safe_path` / `_RESTORE_PARTS` 的公开别名。

**utils/ 是混装层**：`config / file_io / i18n / fx / secrets` 是真工具；`helpers.py`（4374 行，含 `SmoothScroller`/`style_window`/`hover_pair`/`begin_bulk_scan`，≥4 职责）、`anim.py / dpi.py / theme.py / native_dialog.py / piltext.py` 实际是 **Tk 自绘基础设施**，却被当公共 utils 供 app 与 UI 共用。

**缺失的抽象层**：无 `service/`（12 个 core 顶层模块是函数集合，UI 按需 import 单函数）；无 `model/`（`qt_big_view.Entry/Store`、`mw_migration._ArchiveList` 散在控件文件里，唯一正确样板是 `core/history_view.py` 88 行）；无 `io/`（`utils/file_io.py` 仅 873 字节）。

---

## 4. 重构进度的阶段划分

### 4.1 git 时间线（602 提交，2026-07-28 → 12-16）

| 阶段 | 时间 | 提交/活跃天 | 主题与代表提交 |
|---|---|---|---|
| A 单文件成型 | 07-28 ~ 08-22 | 26 / 4 | 单文件 `Minecraft存档迁移工具.py`；`3.0`→`3.3` |
| B 版本迭代 | 08-23 ~ 09-12 | 20 / 5 | `2b63b4e v3.3`、`4.0.0` |
| C UI 大改 + PySide6 试点 | 09-13 ~ 09-30 | 82 / 5 | `ac38fa1` PySide6 试点；**`797e8d8` Qt 窗口搬进独立子进程根治 GIL 崩溃** |
| D 模块化 + 国际化 | 10-01 ~ 10-16 | 28 / 3 | **`b9f6498` main_window 8134→348 行，切 12 mixin**；`d1beb5f` 中英双语 |
| E 联网/动效/性能爆发 | 10-17 ~ 10-31 | **332 / 14** | 双源搜索、浮标、吐司、翻转按钮、「吃满刷新率」；10-31 单日 101 提交 |
| F v5 发布 | 11-01 | 51 / 1 | `v5.0.0` 标签、`backup-2026-11-01-packaged`、RELEASE 文档 |
| **G Qt 主界面重写（主线）** | 11-08 ~ 11-22 | 37 / 9 | **`84cac4f` Qt 主界面 + 迁移计划/日志/消息层抽离 + 回归测试**；PR #1–#3；`b227dd5` 统一行尾契约 |
| H 对齐收尾 | 11-23 ~ 12-03 | 9 / 4 | `97f55a5 _demo_modmig`；`67342ab` 崩溃诊断/闪屏共用 |
| I 背景/诊断/MCA | 12-04 ~ 12-16 | 17 / 5 | `8cd509a` core/mca 12 模块；`3929b37` 崩溃诊断扩展；`dbf834a` scan/terrain/maprender |
| **J Qt 视觉收尾（当前）** | 12-16 | 当日 6 提交 | `6093b1d` 分阶段扫描 → `0b9266e` 175ms 双击 → `52c613f` 卡片/详情/搜索 → `3291793` → `ba6c9b3` 移除双端特效强度控件 → `9dd44cc` 弹性动效 |

节奏特征：**「长静默 + 单日倾泻」**，9/10/11 月中与 12 月初各 1–2 周空档，随后单日 40–101 提交。

提交性质（602 条，两档口径）：修 bug/体验 ≈ 40–45%、加功能/UI ≈ 40–45%、**纯结构调整仅 5 个提交（0.8–1.5%）**、docs/perf/revert/merge 占其余。`-M --diff-filter=R` 全史只 3 次真 rename —— 拆文件在 git 里表现为「新建 + 删行」，看 rename 会严重低估。

### 4.2 文档侧阶段

- 第一阶段 Task #1~#7（签名核对 → 骨架 → 三清单 → 底栏 → 迁移主流程）：「**第一阶段已全部完成 ✅**」（`docs/QT_MAIN_STATUS.md:65`）。
- 第二~第十八批逐批对齐 Tk；**第十批起纪律**写进每批标题：「只动 Qt 一侧和 `core/`，没碰任何 Tk 文件」（`:302`、`:326`）。
- 该文件已于 2026-11-29 归档（`:3-9`），HEAD 里标注「历史存档，不是现状」→ **以它为进度依据是错的**，须以 `docs/HANDOFF-qt-main.md`（现已写到 §19，`:760`）+ 看板为准。

### 4.3 看板口径（实测 6 条记录）

`tools/agent_board.py` 状态枚举只有 `working / paused / blocked / done`（`:35-36`，**没有 todo**）；每条独立 `.agent_board/<id>.json`，按 `prune` 默认 120 分钟清理 → **看板不是任务登记表**，历史只能靠 docs + git 反推。当前 6 条：

| 记录 | 状态 | 时间 | 对应提交 |
|---|---|---|---|
| `codex-bigscan` | done | 01:26 → 01:43 | `6093b1d` 分阶段扫描（滚动 p95 70ms→9ms） |
| `codex-clicks` | done | 01:49 → 01:55 | `0b9266e` 卡片 175ms 双击判定 |
| `codex-modstyle` | done | 01:58 → 02:32 | `52c613f` 卡片/详情/搜索；note 称「74 个测试文件全过，交接见 §19」 |
| `codex-modfix` | done | 02:36 → 02:52 | `3291793` + `ba6c9b3` |
| `codex-motion` | done | 02:56 → 03:02 | `9dd44cc` 弹性动效 |
| `codex-card-sync` | **working** | 03:04 起（心跳 03:04） | 无提交（在途） |

---

## 5. 已完成的部分

| 项 | 状态与证据 | 来源 |
|---|---|---|
| **Tk 产品线 v5.0.0** | 已发布并打包：tag `v5.0.0`（8669d3d, 11-01）+ `backup-2026-11-01-packaged` + `docs/RELEASE_v5.0.0*.md`。准确表述是**「功能冻结、已出包」**，不是 100%——`docs/HANDOFF.md:625-640` 的用户口述清单仍在滚动（「迁移锁屏」已作废） | git / docs |
| **单文件→分层包** | `2b63b4e`(v3.3) 首次出现 `Minecraft迁移工具/` 包（8 个 py）；`b9f6498` 把 `ui/main_window.py` 8134→348 行切 12 mixin（223 个方法逐字未改，用 **symtable** 校验零漏导入） | git / legacy |
| **Qt 主界面主体** | `ui/qt_main/` 39 文件 / 28,882 行（实测）；背景图/半透明面板/取景六轮（`HANDOFF-qt-main.md` §17）；`app_qt.run()` 全链路可用 | docs / 实测 |
| **Qt 迁移主流程与三清单** | `QT_MAIN_STATUS.md:47-76` Task #1~#7 全打勾；`test_qt_main_input_parity`(113)、`lists_parity`(45)、`history_parity`(52) 等对账测试在库 | docs / tests |
| **`core/mca` 存档区块库** | 15 模块 / 4,341 行（实测）：`region`（原子写）、`compression`（四种压缩）、`lz4block`（移植 lz4-java LZ4Block）、`mutf8`、`selection`（1024 位掩码）、`filters`、`ops`、`scan`(703)、`maprender`(711)、`terrain`、`versions`；`__init__.py` 有完整 `__all__` 与用法示例（包内唯一像公共 API 的门面） | 实测 / docs |
| **`core/mca` 已接界面** | 顶栏「⛏ 区块管理」→ `ui/qt_main/chunk_page.py`(3015)，非模态单例（`window.py:1075-1091`、`:1259-1260`）；地图按 MCA Selector 的 scale/offset 模型渲染 | docs / layout |
| **崩溃诊断** | `core/crash_analyser`（15 py / 5,480 行 + `rules/` 4 py / 2,274 行）+ `ui/qt_main/crash_page.py`(1400)：大白话解读 + 独立子进程分析（`app.py --crash-analyse`，`CREATE_NO_WINDOW`）。规则口径见 §7.7 | 实测 / docs |
| **配置/特效单一真理源** | `utils/fx.py` 的 `PRESETS` 是 `fx_level` 唯一真理表，派生写回 `splash`/`float_edge_fx`；`utils/anim.py` `frame_ms()/hold()/release()` 是帧率唯一入口。注：`fx_level` 界面控件已于 `ba6c9b3`（12-16）在**双端**移除，键仍兼容读取 | docs / git |
| **测试基建** | `tools/run_all.py`（每文件独立进程、4 路并发、动画敏感限 2、`test_log_minimap` 串行）+ `tools/_testcfg.py`（临时配置注入、DeferredDelete 冲刷、Tk default root 复位）+ `tools/_mca_truth.py`（JDK/lz4-java 实跑标准答案） | tests |
| **协作基建** | `tools/agent_board.py`(770 行) + 测试 + `AGENTS.md` / `CLAUDE.md` / `docs/AGENT_COLLAB.md`；`.gitattributes` 行尾契约；12-16 已实际驱动 5 个 done 任务 | 实测 board |
| **v5 主线功能** | 通知系统（吐司 + 消息中心）+ 卡顿定位 `utils/hangwatch.py`；背景视频/动图双播放器（`backdrop.py` 1818 行，mp4/webm/gif/webp 交叉接力） | docs / 实测 |

---

## 6. 进行中的部分

### 6.1 当前唯一活跃任务：`codex-card-sync`（卡片文字与底板同步浮动）

- 看板 `status=working`，`started_at=2026-12-16T03:04:05+08:00`，`notes` 为空，认领 `ui/qt_big_view.py`、`tools/test_qt_mod_style.py`、`docs/HANDOFF-qt-main.md`、`_dctest/codex_mod_style/`（实测）。
- 工作区当前**无已跟踪文件改动**——说明它在 03:04 之后尚未落盘，或改动已随 `9dd44cc` 提交。
- 收工纪律（由前几个任务的 note 反推）：提交 + 74 文件全过 + 续写 HANDOFF。`codex-modstyle` 的三项收工标准**已全部达成**（`52c613f` 入库、`tools/test_qt_mod_style.py` 245 行在库、§19 已写），此前草稿「两项未达成」的判断已过期。

### 6.2 其它 in_progress

| 事项 | 状态 | 来源 |
|---|---|---|
| Toast 文字像素嵌进主界面 | **未定位根因**，只产出 scratch 复现脚本与截图比对，未改产品代码 | board / docs（`HANDOFF-antigravity:39`） |
| 打包验证 | 去掉 `--exclude-module numpy` 后未实跑；「Qt 成为默认后端后必须重打一次」 | `HANDOFF.md:634` |
| 文档数字校正 | 建议先全量 `run_all` 再分批提交、统一规则数/测试数口径 | `HANDOFF-antigravity` |
| `HANDOFF.md` 正文 | 最新段落停在 2026-12-05（`:719`），12-14~12-16 进展只落在 `HANDOFF-qt-main.md` §18/§19 | 实测 grep |
| 用户口述清单下一条 | 「迁移锁屏」已作废（功能 10-31 整体移除），下一条待用户口述 | `HANDOFF.md:629` |

### 6.3 分支/合并位置（进度真实坐标）

`HEAD` = `feature/qt-update-fixes`（`9dd44cc`），**领先 `main` 34 个提交**（`main` 顶点 `94931d1`，11-22），领先 `origin/feature/qt-update-fixes` **6 个**（实测 `git rev-list --count`）。**`main` 里 `core/mca/` 文件数为 0** → 区块能力尚未进主干、尚未发布。另有本地/远端分支若干，`feature/qt-main-window`(11-15) 与 `feature/tk-update-fixes`(11-22) 顶点已是 `main` 祖先，疑似可删（未执行 `git branch --merged`，**未确认**）。

---

## 7. 未完成 / 明显遗留

### 7.1 legacy 里没搬过来的功能（约 101 行）

| 旧行（`legacy/Minecraft存档迁移工具.py`） | 功能 | 行数 | 现状 |
|---|---|---|---|
| 974–1003 | `import_modlist` / `export_modlist`（模组清单整本存/取 `.txt`） | 30 | **无对应**：全包 `grep asksaveasfilename` = 0，i18n 无词条 |
| 1093–1120 | `import_config_entries`（从源 `config/` 全量灌入） | 28 | **无对应**：被「📁 添加文件夹」`ui/mw_lists.py:472` + `core/extra_presets.py` 取代，但无「全量导入」 |
| 1202–1231 | `export_config_list` / `import_config_list` | 30 | **无对应** |
| 2445–2457 | `_on_double_click_delete`（清单双击删一行） | 13 | **无对应** |

### 7.2 「跑通但没并进产品」的整块能力

- **`_demo_modmig/` 的 CurseForge murmur2 指纹 + Modrinth 按哈希定版**（`demo.py:227-302`，约 75 行）：全包 `grep murmur`、`grep version_files` 均 **0 命中**；`core/mod_search.py`(725) 只做**按名字搜**，不认识「这个 jar 是哪一版」。demo README 自述识别率 **76/77（仅 demo 自述，无任何方向复算，未确认）**，README 未提如何并入迁移计划。
- **`特效测试.py`（872 行）** 整体未迁移：喷泉/流场/飘落三模式、画布衰减拖尾、按色相预渲染 64×64 精灵缓存。产品里 `ui/splash.py:76,350`（22 颗立方体）、`ui/net_float.py:302-408`（贴边光带）各写各的，**无 import、无同名符号**（已 grep）。是否借鉴其手法：**未确认**。
- `特效2.py`（652 行，3D 翻转按钮原型）→ 已落地为 `ui/flip_button.py`(1724)；原型本身死代码。
- **同类能力第二份实现**（草稿原漏）：`_demo_modmig` 里 `read_mod` / `cf_key` / `_product_theme` 与产品是「同功能两套写法、互不 import」（legacy §4.2），与上条「未迁移」是两类不同性质的问题。

### 7.3 TODO/占位体系：为零

| 标记 | 全包次数（实测） |
|---|---|
| `TODO` / `FIXME` / `HACK` | **0 / 0 / 0** |
| `raise NotImplementedError` | 10，**全部是抽象/模板方法**（`mca/filters.py:116` 的 `parse_value/read/match`、`crash_analyser/versions.py:48/51/54`、`mca/versions.py:139/142`、`chunk_page.py:521 _ChunkWorkerBase._work`），非占位 |
| `...` 独立占位 | 0 |

**唯一结构化的待办记录**：`core/crash_analyser/rules/__init__.py:99 NOT_PORTED`（5 条未移植规则，各附原因）。**重构时无法靠注释定位未完成点**，只能靠测试 + docs。

### 7.4 没拆的大文件（实测行数）

| 文件 | 行数 | 问题 |
|---|---|---|
| `ui/qt_main/window.py` | **5444** | **Qt 版 god class：`QtMainWindow` 262 个方法单类**，承担布局/配置/主题/路径校验/清单编辑/编辑锁/音效/消息中心/浮标/托盘/迁移编排/备份回滚 UI。Tk 版同职责已拆 12 mixin，Qt 版**一处未拆**。`_build_ui` 单函数 476 行（`:1237`）。 |
| `ui/qt_big_view.py` | **5060** | 模型层混在控件里：`Entry`、`Store`(QObject)、`_ScanTask`(QRunnable)、`resolve_entry`；14 处被 import，是 Qt 侧事实上的公共控件库。**注意行数在持续漂移**（调研期 5030→5041→5060） |
| `utils/helpers.py` | 4374 | 4 职责混装：颜色数学 / `SmoothScroller` / 窗口样式 / DPI 几何 / 双击计时 / 批量扫描闸 |
| `utils/i18n.py` | 3192 | 189KB 词典数据 + Tk/Qt 双层 monkey-patch 安装器（见 §8.3） |
| `ui/qt_main/chunk_page.py` | 3015 | 窗口 + QThread worker + dry_run 计划 + 确认框 + `_LIVE_THREADS` 生命周期全在一文件 |
| `ui/net_float.py` | 2292 | Win32 ctypes 结构体写在 UI 里 |
| `ui/mw_migration.py` | 2020 | Tk 侧迁移编排/回滚，已从 988 行附近拆出仍偏大 |

函数 >200 行有 **21 个**，最坏：`ui/mw_big_view.py:319 open_big_view` 1189 行、`ui/dialogs.py:566 show_mod_detail` 763、`ui/mw_settings.py:49 open_settings` 705、`app.py:289 main` 621、`ui/diff_window.py:14` 595、`utils/helpers.py:2086 create_gradient_button` 592。

包内死代码：`ui/qt_main/settings_bg_demo.py`(792) + `buttons_fx_demo.py`(727) + `pulse_demo.py`(428) = **1947 行无人 import 却随包发布**；`buttons.py:113 ButtonPrefsDialog` 与 `window.py:1959 _open_button_prefs` 全仓无调用点（真入口在设置窗第 4 页）；`ui/mw_qt.py:118-179 _pump_qt/_flush_qt_deletes` 空转（`_qt_views` 全仓无 append，静态结论未运行验证）；`star_slider.py` / `pulse_demo.py` 主界面未 import。

### 7.5 文档承诺但未做

| 项 | 状态 | 依据 |
|---|---|---|
| `docs/PLAN-qt-smart-log.md`（272 行） | **方案已定，未开工**（用户明确「先不动」）；`ui/qt_main/window.py` 无任何折叠实现（grep `折叠\|_fold\|collapse` 仅命中 `pack_warning`）；开工第一件事是探针 `_dctest/probe_qt_log_fold.py` | `:3`、`:270-273` |
| `docs/PLAN-qt-visual-polish.md`（181 行） | **只是方案，一行代码没改**；`ui/qt_main/squircle.py` / `popup_anim.py` 不存在 | `:3` |
| 第七批「Tk 设置窗改由 Qt 渲染」 | 提案未排期；`ui/qt_host.py` 只支持 `diff` / `bigview` 两种 kind；决策点前置「`main_window_backend` 默认成 qt 则不做」，估 1.5~2 天 | `QT_MAIN_STATUS.md:681-717` |
| 崩溃诊断 `ACTION_HANDLERS = {}` 空 | 未接 | `CRASH_ANALYSER_INTEGRATION.md` §6.1、`HANDOFF.md:336` |
| 按钮特效接入主界面 | 只存在于实验台 `buttons_fx_demo.py`，未接总开关；液体流动方案被判「不是想要的」，B/C 方案 abandoned | `HANDOFF-antigravity:40` |
| 背景视频失焦暂停 / `_CardCacheEffect` 250ms 重建 / 滚动期让路 | 原文前后矛盾，**具体实现未确认** | board |

### 7.6 ⚠ 文档与仓库实况不一致（17 条，本次复核后仍成立的已标注）

| # | 文档说法 | 实际（实测） |
|---|---|---|
| 1 | `ui/qt_main/` 38 个 .py | **39**，且 §2 模块地图里没有 `chunk_page.py` |
| 2–5 | `core/mca`「尚无界面入口」（`HANDOFF.md:338`、`AGENTS.md:43`、`README.zh-CN.md:285`、`requirements.txt:33`） | **已接**：`window.py:1075-1091,1259` → `chunk_page.py`；`MCA_MODULE.md:33` 自己承认该节过时 |
| 6 | Qt 测试 29 个 `test_qt_*` | **36 个**（实测 `ls tools/test_qt_*.py`） |
| 7 | 全量 62 文件 / 1,310 例 | **74 文件 / 1,561 个 `def test`** |
| 8 | `crash_analyser` 15 py / 3,328 行 | **15 py / 5,480 行 + `rules/` 4 py / 2,274 行**（合计 19 文件 / 7,754 行） |
| 9–10 | `core/mca` 同文「12 个模块」「14 个模块 3307 行」自相矛盾 | **15 模块 / 4,341 行** |
| 11 | 崩溃规则「60 里 55 已移植」与「79 条」并存；`crash_page.py` 残留「48/55」 | **`crash_page.py` 里没有任何 `48`**（实测 grep 零命中），只有 `:11` 的「跑 55 条规则」（旧口径）。真实口径见 §7.7 |
| 12 | `README.zh-CN.md:266-317` 结构只列 core 5 项 / utils 5 项 | `core/` 实有 12 个顶层模块；`utils/` 23 个 |
| 13 | `legacy/README.md:5`「147 个 .py、约 7.9 万行」 | **157 / 92,384**（`AGENTS.md:49` 写 2941 行，`wc -l` 为 2940） |
| 14 | `ui/qt_main/__init__.py:12-17` 列 `paths.py`/`lists.py`/`log.py` | **该三文件确实不存在**（`migration.py` 存在）。实测清单在 `:12-17`：`paths.py:14` / `lists.py:15` / `migration.py:16` / `log.py:17`，与 `HANDOFF.md` 的 `:14-17` 一致 |
| 15 | `AGENTS.md:37-50` 索引漏 `HANDOFF-antigravity-2026-12-13.md`、`RELEASE_v5.0.0.md` | 两文件都在 |
| 16 | `HANDOFF-qt-main.md:4`「最近更新 2026-12-07」 | 文末已写到 **§19（`:760`）2026-12-16** |
| 17 | 纪律「交接时 `git status --short` 应干净」 | 已跟踪文件**干净**；仍有 10 个未跟踪文件（5 截图 + 5 个 `_*.txt`），ahead 6 未推 |

其它：`哈希计算.bat:1` 校验 `Minecraft存档迁移工具.exe`，而现产物是 `dist/app/app.exe` → **已失效**；`tools/diag_pack_warning.py:3` `PROJ` 硬编码 `C:\Users\chenping\...`；`build/app.spec:5-11` pathex 指向 `C:/Users/28278/Downloads/output/...`。

### 7.7 口径收敛结果（原 6 条冲突，本次复核后只剩 2 条真冲突）

| 项 | 结论 |
|---|---|
| **崩溃规则条数** | **已裁定：79**。实测 `build_rules()` = 79 条，`skipped_rules()` = 5 条（`NOT_PORTED`）。构成：`catalog.json` 60 条上游规则中 **55 条已实现** + `extended.py` `EXTENDED_SPECS` **24 条扩展规则** = 79。`plain_guide.py:13` 的「79 条内置规则」与之一致。`crash_page.py:11` 的「55 条规则」是 catalog 口径残留、不是运行口径 |
| **`core/crash_analyser` 规模** | **非冲突**：15 文件 5,480 行 + `rules/` 4 文件 2,274 行 = 7,754 行。此前把它写成「7754+2274 矛盾」是误读 |
| **`test_mca_filters` 是否仍红** | **已修复，不是冲突**。`docs/HANDOFF.md:628`（「六、待办」已完成行）原文：`~~全量测试是红的~~（2026-12-07 修复）`，原因是**测试自身写错**（4 处 `modern_chunk().root` 等取 nbtlib 不存在的属性、1 处期望 `FilterError` 而实际按约定抛 `ParseError`），已改测试，54/54 通过。本次**未实跑**，属文档自述 |
| **测试文件数 73 vs 74** | **已收敛为 74**：`ls tools/test_*.py` = 74、`git ls-files tools/test_*.py` = 74（`test_qt_mod_style.py` 已随 `52c613f` 入库）。历史 73 的成因确为当时未入库文件，现已不存在该分歧。**但「74 文件 / 1561 例」仍是 grep 计数，≡ 不等于 `run_all.py` 实跑结果**（无 CI，见 §8.1） |
| **行数漂移** | `ui/qt_big_view.py` 5030 / 5041 / 5060 三个数都曾真实：活跃写入导致。本报告统一取**快照时实测**，并声明会漂 |
| **Qt 模块 38 vs 39** | **39**（实测）。「demo 算不算正式」无定论，属定义问题 |

### 7.8 其它未确认清单

- 「79 条规则全部生效」已由本次 `build_rules()` 复核为 79；但「每条都有中文文案/都能命中」仍只有自述。`backdrop 25/25`、`27/27` 只有自述没有 `[PASS]` 输出。
- 打包是否把 PySide6 打进两份：`AGENTS.md:88-90` 自写「**尚未验证**」；`--hidden-import` 未覆盖 nbtlib/lz4/xxhash，PyInstaller 能否静态抓到函数内 `import core.mca` 未实测。
- 74 文件 / 1561 个 `def test` 与 `run_all.py` 实际收集/通过数不等价（无运行输出）。
- 动态壁纸/滚动在真实整合包 + 动态背景下的手感「仍待实机验收」（`HANDOFF-qt-main.md:756`）。
- `feature/qt-main-window` / `feature/tk-update-fixes` 是否可删（未跑 `git branch --merged`）。
- `core/mca` 与 Java 版 MCA Selector 是否逐算法 1:1（无 Java 源、无 port 提交信息）。
- 远端 CI / PR check 状态（仓库本身无 CI 配置，见 §8.1）。

---

## 8. 风险与薄弱环节（按严重度）

### 8.1 【最高】没有任何机器守门：无 CI、无 git 钩子、无覆盖率

- 全仓无 `.github/`、`.gitlab-ci.yml`、`Jenkinsfile`、`azure-pipelines.yml`；`.git/hooks` 只有 `*.sample` → 提交前跑测试在代码层面零强制。
- `AGENTS.md:121` 写的「CI 用这个」指**本地** `python tools/run_all.py`；「CI」在本项目是「作者记得手跑」的同义词。
- 后果：**「哪些用例当前是绿的」无法从仓库确认**；「74 文件 / 1561 例」这个数字仓库里任何文档都没写，且它是 grep 计数。
- 当前缓解：`tools/agent_board.py` 让每个 agent 在 note 里写「74 个测试文件全过」——这是**口头断言**，不是产物。

### 8.2 【高】2086 处 `except Exception`、1181 处紧跟 `pass`

实测：`except Exception` **2086** 处（≈每 44 行一个），**1181 处紧跟 `pass`**（56.6%）；裸 `except:` 5 处（`app.py:380`、`core/migrator.py:303`、`core/scanner.py:358`、`ui/mw_paths.py:38`、`ui/mw_theme.py:33`）；`except BaseException` 2 处（`core/mca/region.py:290,336`，会连 `KeyboardInterrupt` 一起吞）；`contextlib.suppress` **0 处**。热点：`helpers.py`、`ui/net_float.py`、`qt_main/window.py`、`backdrop.py`、`qt_big_view.py`、`app.py`。

这是 Tk/Qt 自绘代码能跑起来的支柱，**直接换 `logger.exception` 会立刻暴露大量既有 bug** → 只能分区渐进。

### 8.3 【高】`utils/i18n.py` 的运行期 monkeypatch + 9 模块大环

- `i18n.py:2886 _包构造器` / `:2927 _包方法` / `:3069 _包Qt方法` / `:3104 _包Qt控件` 在运行期**改写自家控件 `__init__`** 做翻译；靠 `:41-42 _已装/_已装Qt` 幂等，装两次/顺序错会**静默失效**；7 处 `global`。3192 行里同时是「词表」和「类改写器」。
- 全量 import 图 **3 个强连通分量**，最大一个 **9 模块**（i18n ↔ helpers ↔ secrets ↔ rounded_tabs ↔ qt_big_view ↔ scanner ↔ migrator ↔ migration_plan ↔ mod_search），全靠 **522 处函数内 import** 化解。顶层环 0 个。
- fan-in 最高：`utils/i18n` 58、`utils/helpers` 30 —— 事实上的公共底层，也是大环核心。
- 最危险点：`ui/qt_big_view.py:38-57` 在**顶层** import `core.scanner/migrator/mod_search/utils.helpers`，而 `i18n.py:3142` 反向 import 它 → 目前不炸只因 i18n 侧是延迟的。

### 8.4 【中高】Tk / Qt 双实现并行，靠人工对齐（≈1.5 万行重复）

| 组 | Tk 侧 | Qt 侧 |
|---|---|---|
| `net_float` | 2292 | 1022 |
| `toast` | 1231 | 425 |
| `flip_button` | 1724 | 699 |
| `settings` | 1623 | 1738 |
| `big_view` | 1507 | 5060 |
| `preset_menu` | 498 | 780 |
| `log_overview` / `pack_warning` / `tray` / `splash` | 423 / 268 / 247 / 613 | 398 / 240 / 150 / 58 |

翻转按钮最典型：三份数学（投影/缓动/三档手感）靠人工对齐（`HANDOFF-flip-button.md:39-40` 自写「参数同值、**实现完全不同**」），且**零回归测试**（`:52`）；`特效2.py` 原型是死的，改一处要改三处。逻辑层有对账测试兜底（`test_qt_main_input_parity` / `lists_parity` 防 `core/list_ops.py`、`core/list_check.py`、`core/instance_check.py` 与 Tk 规则分叉），**界面层没有**。

反例（说明非一刀切）：`ui/mw_net.py` 不 import tkinter，被 Qt 侧直接复用（`qt_main/bottom_bar.py:50`、`qt_main/net_float.py:821`、`window.py:1650`）。

### 8.5 【中高】全局可变状态 / 隐式单例

模块级可变容器约 46（扣 `__all__`）、`global` 语句 32（`i18n.py` 7、`backdrop.py` 6、`app.py` 4、`anim.py` 3…）、模块级 Qt/Tk 控件实例 0、显式单例 0。需裁剪的：

1. **`ui/qt_main/backdrop.py:88 _INSTALLED = []`** —— 模块级 list 存 `(window, backdrop, frame)` 强引用 + `:52 _ACTIVE` + 4 处 `global _ACTIVE`；代码自己在 `:417` 承认「窗口销毁后条目还在」，于是在 `:421-434` 手写清扫。典型全局注册表该改成 per-window 生命周期。
2. **`utils/hangwatch.py:42-45`** —— `_state["root"]` 跨模块挂着**活的 Tk root**。
3. **`app.py:90 _LOCK_HOLDER` / `:19 _启动临时目录`** —— 启动流程全部状态挂在模块上。
4. `ui/button_prefs.py:48 _state = {"hidden": set(), "order": {}}` —— 无封装访问器。

模块级真实副作用 **3 处 + 1 项补充**：

| 位置 | 副作用 |
|---|---|
| `utils/dpi.py:83-84` | import 即改全进程 DPI 感知，任何早于它建窗的路径静默降级 |
| `core/mca/nbtio.py:15` | `mutf8.install()` monkeypatch 第三方 `nbtlib` |
| `app.py:114-117` | import 时 open fatal log + `faulthandler` |
| （补充）`app.py:34/43` | **模块层 `if "--crash-analyse" in sys.argv: sys.exit()`，import 即可能退出进程** |

### 8.6 【中】测试自身的脆弱面

1. **静默 skip 让绿灯含水分**：至少 8 处 `skipTest`（无 `1.ico`、无真实档案、无 xxhash 等）+ 4 处仅 win32。
2. **计时断言天然脆弱**：靠「动画敏感 13 个文件只放 2 个、`test_log_minimap` 串行」压住；`test_log_minimap` 有「`_place_slider` 平均 <1ms」绝对耗时断言 → 换机器/CI 必花，且无法区分真回归与机器忙。
3. **覆盖缺口**（`grep -rlw` 零命中）：`core/list_check.py`、`ui/mw_edit.py`、`ui/mw_lock.py`、`ui/qt_tabs.py`、`ui/tray.py`。
4. **测试写进仓库内 gitignored 目录**：`tools/test_fx_level.py` 写 `_dctest/fx_off_config.json`。
5. `docs/MCA_MODULE.md:6` 自列 8 项缺口：无 lz4 的 `RuntimeError` 分支、DataVersion 只在 `Level` 的布局、dry-run 后 `DimensionRegions` 串扰、`set_slot` 绕过 2203、实体/POI 头截断、多线程共用缓存、权限 `OSError`、`Selection.save` 非原子写。

### 8.7 【中】端到端与产物不可验证

- 无任何测试 build 或 smoke-run 产物；`dist/app` 时间戳 **2026-11-01 14:19:32**（实测），而 `core/mca` 是 12-05 才入库 → **现有产物不含区块模块、也不含 12-16 的全部卡片改动**；「打出来的 exe 能不能用」只能手工双击。
- GUI 测试断言的是「Qt 像素/几何 == 从 Tk 抄来的数」，**不是**「用户点开始迁移后存档真的变了」；真实迁移只在 `migrator.run_migration` 层用临时目录+假 jar 测过。
- `main` 落后 34 提交、`core/mca` 未进主干 → 当前 trunk 与产品实况不同源。

### 8.8 【低-中】硬编码路径与字体

同一批 Windows 字体路径被 **4 个模块各抄一遍**且写死 `C:`（系统装 D 盘即失效）：`ui/flip_button.py:194-196`、`ui/net_float.py:2166-2168`、`ui/splash.py:103-104`、`utils/piltext.py:27-31`。共 12 处字面量盘符路径 / 4 文件；指向开发机数据的路径 **0 处**（其余全走 `Path(__file__).resolve()` / `Path.home()`），这点是干净的。

### 8.9 【低】日志四套互不相通、静态检查为零

`print(` 实测 17 命中，扣除 `secrets.fingerprint(` 的 4 处误报与 `core/mca/__init__.py:23` 的 docstring 示例，实际 12 处：4 处 `ui/splash_qt.py:66/232/239/259` 的父进程握手协议（`NOQT/CLOSED/FPS/READY`）、2 处 `qt_main/__main__.py:32-33`（缺 PySide6 提示）、3 处 demo、**真残留 2 处**：`ui/main_window.py:340`、`ui/qt_main/window.py:630`。

但只有 2 个文件 `import logging`（`core/mca/scan.py:16`、`qt_main/chunk_page.py:20`），实际有四套自研通道：`utils/session_log.py`、`utils/hangwatch.py`、`utils/message_store.py`、`app.py:93 _enable_fatal_log()` + `helpers.py:829` 附近点击轨迹日志。

零静态检查：无 mypy/ruff/pyright/pyproject/setup.cfg/pytest.ini；`import typing` 0；`# noqa` 98（**91 处 E402**，正好对应 15 个 `sys.path.insert(_qt)` 之后才 import 的文件 —— 架构决定的系统性豁免）；注解覆盖率 1.4%/2.4%。

### 8.10 【信息】`441b2c4` 之后 Tk 端丢了「从变更日志导入」

原草稿把归因写成 `97f55a5`，是张冠李戴。实测：

- **`441b2c4`（2026-11-14，「特效强度四档 + 日志总览条 + 联网搜索卡片增强 + 窗口尺寸统一」）** 中 `ui/mw_lists.py` **−79 行**，删掉 `import_from_changelog` / `extract_mods_from_changelog`；删除处留有注释「规则搬到 core/changelog.py(Qt 主界面也用),这里保留方法名给老调用方/打桩」。
- 规则本体现在在 `core/changelog.py:19 def extract_mods`；**只有 Qt 侧接上**（`ui/qt_main/window.py:2758` 函数内 import，`:2778` 调用）。
- Tk 按钮排已无入口，`utils/i18n.py` 相关词条成为孤立。
- **判定**：这是**有意的能力下沉**（core 化，供 Qt 复用），但 Tk 侧没有再挂回入口 → 结果上 Tk 端能力缺失。是否有意为「Tk 不再跟进」：**未确认**，但注释说明不是误删。

---

## 9. 其他需要注意的（草稿缺失、审稿指出的硬缺口）

### 9.1 配置键契约：两套界面共用一份 JSON 的单点故障（最大空洞）

| 端 | 位置（实测） | 语义 |
|---|---|---|
| Tk | `ui/main_window.py:743 def save_config` | **全量重建** 55 个键的字面量 dict（`:747-819`），`utils.file_io.atomic_json` 整体覆盖写盘。**不读盘、无 `dict()` 底** → 任何不在表里的键会被删掉 |
| Qt | `ui/qt_main/window.py:5149 def save_config` | `config = dict(self.config)` 起手，只 `update` **15 个键**（`:5153-5168`），走 `utils/config.py:64 save_raw_config` |
| 快照 | `ui/qt_main/window.py:540 self.config = fx.from_config(load_raw_config())` | 全文**唯一**一次 `load_raw_config`，之后无整量刷新 → `self.config` 是启动快照 |
| 写盘 | `utils/config.py:64-77 save_raw_config` | 读-改-写（`merged.update`），保留未知键；docstring 自己写「主界面自己保存时是整体重建字典的，所以新加的键也必须出现在 save_config() 里」 |

**实测结论**：

- 15 键是 Tk 55 键的真子集，**字面量差集为空**；Tk 有而 Qt 不写的 40 键靠快照补回，不会丢。
- **缺陷 1（成立）**：手删的键仍在快照里，Qt 保存时会被写回 → 「用户手改 JSON 删掉的键被复活」。`extra_defaults` 被置 `[]` 后还主动 `save_config()`（`window.py:3367`）。
- **缺陷 2（结构成立、当前无实弹）**：Qt 若写入一个 Tk 55 键表里没有的新键，用户之后在 Tk 里改任何设置都会把它抹掉。当前 Qt 写过的键里只有 `extra_defaults` 不在 Tk 表内，且设计上就是 `[]`；本机 `~/.minecraft_migrate_config.json` 实测 55 键与 Tk 列表完全一致。
- 仓库**无键一致性测试**，只有 `tools/test_qt_main_edit_sfx.py:94`、`tools/test_qt_main_pack_warning.py:73` 各自断言单键不被抹 —— 这是下一个 Qt-only 键的雷。
- 六处原始写路径仍在（行号较 HANDOFF 已漂）：`qt_main/settings.py:1542`、`window.py:690`(theme)、`:2257`、`:2377`、`:2692`、`:2708`；另有 `app_qt.py:127` 写语言；`extra_defaults` 合并在 `:3336-3367`。修补方向不是「补 55 个键」，而是**把键表抽成 `core/config_schema.py` 单一真理源**，两端都从它生成。

### 9.2 用户数据 / 相邻版本兼容：迁移工具自己的状态没人迁移

1. **旧历史 `.migration_history.json` 只写不读**：`core/migrator.py:294 get_history_path` 仍返回旧路径，`run_migration` 非模拟运行会 `add_history_entry`（`:1094`），`mark_rollback` 也写一条（`:339-357`）。但界面四个读取入口（`qt_main/history.py:831`、`mw_migration.py:420`、`mw_lists.py:157`、`qt_main/window.py:3245`）全部只调 `history_store.list_records` → **新界面里老历史直接不可见，无升级入口**。`history_store.repair_ids():109` 只修新目录里的坏文件名。
2. **旧单一 `.migrate_backup` 会被下次迁移销毁**：`do_restore(backup_dir=None)` 仍回退到 `get_backup_path()`（`migrator:715`），无 manifest 时只覆盖恢复、不清理迁移新建部分。但 `prune_legacy_backup`（`migrator:435-476`）在新备份成功后删除全部顶层项，被 `qt_main/migration.py:114`、`mw_migration.py:1968` 调用 → **下次迁移即销毁这份旧备份**，同时删掉 `removed_mods/_removed.json`（`migrator:941`）。
3. **manifest 是回滚删除功能的唯一依据**：`_write_manifest`（`migrator:478-500`）记 version=4、record、time、dirs/files 各项「迁移前是否存在」、extras、created_parents，写失败直接抛错。无清单的老备份只能覆盖恢复；`_prune_record_backups:429` 只在 `read_manifest` 非 None 时删 → **无清单的 `rec_` 目录永不回收**。
4. **`_backup/` 与 `legacy/` 不是第二套运行状态**：`_backup` 只有一个 zip（`Minecraft迁移工具_源码_20261101.zip`，88 文件 / 61 个 .py），`legacy/` 只有 v4 单文件 + README；无任何运行时代码读取它们。真正的「第二套状态」是仍在继续写的旧历史与 `removed_mods`。
5. **术语纠正**：档案文件名是 `<时间戳id>.json`（`history_store.new_id:69`），**不是** `rec_<id>.json`；`rec_` 前缀只出现在备份目录名里。

### 9.3 密钥与构建期注入：可逆编码，不是加密

1. `utils/secrets.py:80 _SEED_MASK` 是硬编码常量；`打包用_编码`（`:134-143`）与 `_解`（`:116-131`）互为逆运算（SHA-256 盐流逐字节 XOR + base64）→ 拿到源码即可还原，只防 `strings`。`fingerprint`（`:243-252`）取 SHA-256 前 8 hex，单向摘要、不泄 key，同样无保密含义。
2. `.gitignore` 能挡 `_build_seed.py`（`git check-ignore` 命中 `Minecraft迁移工具/.gitignore:35`），文件当前不存在，`git ls-files` 只有 `secrets.py`。**但 `AGENTS.md:12/90-92/167` 的红线只写了「AI 生图/视频 Key 与域名零泄露」，没有明文禁止 `MCTOOL_CF_KEY` 入库** —— 机械防线只有 .gitignore 一条。
3. **两处 `_qt` 不是重复统计**：仓库 `_qt` 213M，site-packages 的 PySide6 另有 641M；`ui/qt_host.py:99-107`、`ui/qt_big_view.py:31` 用 `sys.path.insert(0)` 让 `_qt` 优先，`打包_命令行.bat:86` 把 `--paths _qt` 硬编码 → **clone 下来不改脚本就构建不出**。
4. **无 lockfile**：`requirements.txt` 只有范围约束（`matplotlib>=3.9,<4`、`numpy>=2.0,<3`、`pywin32>=306`），`pyinstaller==6.22.3` 固定但整体不可复现。
5. `打包_命令行.bat:94` 的 `del /q` 在 PyInstaller 之后无条件执行（无 errorlevel 检查），失败也删种子文件。

### 9.4 进程/线程契约：拆 `qt_main/window.py` 时最先踩死的东西

`docs/HANDOFF-qt-main.md` §13 的 14 条，重构时按「硬约束」而非「坑」对待。最不可协商的：

| # | 约束 | 位置 |
|---|---|---|
| 1 | **Qt 进程不能 import tkinter，也不能 import 顶层 import tkinter 的模块**（`ui.mw_common`、`utils.helpers`） | `qt_main/buttons.py:11`、`look.py:13`、`settings.py:56`、`winstyle.py:4-5`、`app_qt.py:12-13` |
| 2 | `tk()` 不能做成模块级常量（导入时 QApplication 可能还没建） | `grad_button.py:42,55` |
| 3 | 信号必须连 `self` 的 Slot 方法，不能连 lambda（判不出线程 → 在 worker 线程碰界面） | `window.py:3808-3811,3719` |
| 4 | `list`/`None` 不能用 `Q_ARG(object)` 回主线程，必须 `Signal(object)` | `window.py:514-515` |
| 5 | 一次物理点击会送到每一层祖先，`eventFilter` 会重复收到 → 记 origin 跳过 | `window.py:2362-2379`、`messages.py:660,703` |
| 10 | 复用 `ensure_app` 会把 `quitOnLastWindowClosed` 改成 False，必须恢复 | `window.py:899-910` |
| 13 | `valueChanged` 不能信号对信号；`frame_ms` 必须传**顶层窗口**；动画期必须 `hold()` | `ui/qt_frame_anim.py:22,25-26`、`utils/anim.py:238` |
| 14 | 描边宽度常态与聚焦必须同宽（125% 缩放下 1 逻辑像素会让整块文本区位移） | `look.py` 的 `#modListEdit` 规则 |

结论：`window.py` 的抽取**不能按「行块」切，要按「同一进程/同一线程 + 同一事件循环阶段」切**；任何把 `utils.helpers` 拖进 Qt 侧的拆法都会直接复现 GIL 崩溃。

### 9.5 性能基线（有，但不成体系）

- `6093b1d` 分阶段扫描：滚动 p95 **70ms → 9ms**（`codex-bigscan` note，文档自述）。
- 档案卡列表**每帧 4.6ms，其中 Tk 重绘占 3.6~4.4ms**；要再降只能改画法（`HANDOFF.md` 待办行）。
- 未改动动画仍是老节奏：曲线图 **4fps**、进度条 **30fps**、标签页滑动 **12ms**。
- `docs/perf-notes.md` 是**通用速查表**（文件头自己声明「不是本项目的优化指南」），`docs/tk-perf-notes.md` 才是项目口径。
- **缺失**：启动时间基线、内存基线、包体积基线（`AGENTS.md` 只说「体积与启动时间可接受」，无数字）。

### 9.6 国际化是产品能力，不只是架构债

`d1beb5f`（10 月）引入中英双语；`utils/i18n.py` 3192 行同时是词表与类改写器；纪律是「只改 i18n.py」「拼接串走 `trf`/`trp`」；`tools/test_i18n_hints.py` 在库；首启语言框必须早于 `i18n.install_qt()`（否则已建控件不翻译）。当前孤立词条实际条数**未统计**。重构 i18n 的收益不在「代码更干净」，而在「新增语言成本」——但代价是 §8.3 的 9 模块环，风险/收益最差，不建议先动。

### 9.7 仓库卫生与孤儿资产（草稿只覆盖了 3 个 demo）

| 资产 | 状态 |
|---|---|
| `_backup/Minecraft迁移工具_源码_20261101.zip` | 61 个 .py 快照，无运行时代码读取 |
| `_qt/pf/pyflakes` | vendored 但 `tools/` 与主包 0 引用 |
| `_qt_demo.py`、`双击间隙测试.py`(236)、`特效测试.py`(872)、`特效2.py`(652)、`生成内置Key.py` | 根目录散落脚本 |
| `ui/qt_main/{settings_bg_demo,buttons_fx_demo,pulse_demo}.py` | 1947 行，无人 import 却随包发布 |
| 根目录 5 个 `_*.txt` + `_demo_modmig/*.png` | 当前未跟踪文件（本次快照） |

### 9.8 文档治理机制与发布流程

- 17 条不一致的根因是**「手写数字 + 无生成脚本」**：行数、模块数、测试数全靠人记。可行修法是把 `python -c` 统计脚本固化到 `tools/doc_stats.py`，由 `run_all` 顺带刷新。
- 三份协作规范的优先级与重叠没有任何文档写清：`AGENTS.md`（229 行，最全）/ `CLAUDE.md`（18 行）/ `docs/AGENT_COLLAB.md`。冲突时以谁为准：**未确认**。
- 发布流程散落各处：`version_info.txt` 5.0.0.0 / `README.md` 5.0.0 / tag `v5.0.0` / `dist` 时间戳 / `哈希计算.bat`（已失效）/ 两条打包入口（`打包.bat` 1 行 GUI 版 vs `打包_命令行.bat` 全参数版）。没有「发布检查单」这个文件。

---

## 10. 给新一轮重构的落点建议

按优先级，每条都是「具体文件 + 为什么现在做 + 完成判据」。

**P0 — 先把工程地基补上（1–2 天，收益最高、风险最低）**

1. **给 `tools/run_all.py` 接一个真触发器**：仓库无 CI、无钩子（§8.1）。最小方案是 `.git/hooks/pre-push`（或 `.githooks/` + `core.hooksPath`，避开行尾坑）跑 `python -m compileall -q . && python tools/run_all.py`，并把**当前真实基线**（74 文件 / 1561 `def test` / 具体哪些 skip / 实跑通过数）写进 `docs/HANDOFF.md`。判据：文档里出现一个有人跑过、带输出摘要的数字，且 grep 计数与实跑计数的差额被解释。

**P0 — 收尾在途任务，别叠新战场**

2. **`codex-card-sync` 收口**（`ui/qt_big_view.py`，03:04 起）：补/跑 `tools/test_qt_mod_style.py` → `run_all` → `agent_board done --note` → 续写 `docs/HANDOFF-qt-main.md` §20。判据：`git status --short` 只剩已知未跟踪截图、ahead 归零或明确记录。
   - 顺带清理：`_demo_modmig/*.png` 与根目录 5 个 `_*.txt` 要么入库要么进 `.gitignore`，别长期悬着。
   - **额外价值**：`52c613f` 已经把 `qt_mod_style.py`（331 行）从 `qt_big_view.py` 里抽出来，模型层（`Entry`/`Store`/`_ScanTask`）是下一刀，顺着势头继续。

**P1 — 主战场：拆 `ui/qt_main/window.py`（5444 行 / 262 方法）**

3. 按 Tk 侧已验证的切法（`b9f6498` 的 12 mixin）**但不要用 mixin**，用 Qt 的组合：`qt_main/config_store.py`（`:540` 快照 + `:5149` 合并式 `save_config`）、`theme_ctl.py`、`paths_ctl.py`、`lists_ctl.py`、`migrate_ctl.py`。第一批只搬**无信号交互的纯函数簇**（路径校验、配置读写、编辑锁状态），这几块已有 parity 测试兜底（`test_qt_main_input_parity` 113 例）。判据：`window.py` 降到 3000 行以内且 `python tools/run_all.py qt_main` 全绿。
   - **顺手修配置契约不对称（§9.1）**——这是本项目「两套界面共用一份 JSON」目标的单点故障，且是**唯一一处已经明确定位、可以立刻写测试**的缺陷。

**P1 — 封死 core 的边界**

4. 把「备份分片布局」提升为 core 公开 API：`core/migrator.py` 里已有 `backup_parts_available`（`:652`）作为样板，补 `is_safe_path()` / `restore_parts()` 公开名，私有名保留别名。改掉 **8 处 / 6 个 UI 文件**（`main_window.py:108`、`mw_lists.py:11`、`mw_migration.py:988`、`mw_settings.py:1500`、`qt_big_view.py:42`、`qt_main/window.py:1192/2063/2968`）**以及 core 内部 4 个文件**（`list_check.py`、`list_ops.py`、`migration_plan.py`、`precheck.py`）。判据：`grep -rn "core.migrator import _" Minecraft迁移工具/` 为 0 且全量测试绿。
   - `utils.i18n.trp` 的剥离是另一件事：core 反向依赖 utils **共 21 处**（含 `history_store`、`file_io`、`config`、`secrets`、`netmeter`），不是只剥 i18n。建议先把**文本与持久化**两类别下沉到 core，再谈依赖倒置。

**P2 — 消灭「隐式全局单例」**

5. `ui/qt_main/backdrop.py:88 _INSTALLED` + `:52 _ACTIVE` + 4 处 `global`：改成 `Backdrop` 实例挂 `QWindow`，用 `destroyed` 信号自清（替掉 `:421-434` 的手写清扫）。同批处理 `utils/hangwatch.py:42-45 _state["root"]` 与 `app.py:90 _LOCK_HOLDER`。**不要动** `utils/i18n.py` 的 monkeypatch（§8.3），除非先写了覆盖 `install()`/`install_qt()` 幂等与顺序的测试。

**P2 — 收敛重复，但只收敛「无视觉」的部分**

6. 字体路径：新建 `utils/fonts.py`，替换 `ui/flip_button.py:194-196`、`ui/net_float.py:2166-2168`、`ui/splash.py:103-104`、`utils/piltext.py:27-31`，改用 `Path(os.environ['WINDIR'])/"Fonts"`。**不要**为消重去合并 Tk/Qt 的 `flip_button` / `net_float` / `toast`（§8.4）——那三组「参数同值、实现完全不同」且动效仍在活跃验收；真要收敛，先补 `tools/test_flip_button_parity.py`（当前零回归测试）。

**P3 — 明确放弃或明确排期（避免继续漂）**

- 归档死代码：`ui/qt_main/{settings_bg_demo,buttons_fx_demo,pulse_demo}.py`（1947 行）+ `ui/qt_main/__init__.py:12-17` 那三个不存在的文件名。
- `legacy/` 的 4 项未搬功能（§7.1，约 101 行）与 `_demo_modmig` 的 murmur2/`version_files`（§7.2，75 行）：要么排进 `docs/HANDOFF.md:625-640` 的用户口述清单，要么在文档里写死「不做」。
- 用户数据兼容（§9.2）：旧历史 `.migration_history.json` 与旧 `.migrate_backup` 现在是**会被静默丢弃**的状态。要么写一次性迁移（读旧记录 → 生成 `rec_` 目录 + manifest），要么在 `prune_legacy_backup` 前明确告警。这是「迁移工具不迁移自己的状态」的结构性尴尬，优先级应高于任何视觉工作。
- `main` 落后 34 提交、`core/mca` 不在主干（§6.3）：先决定 `main_window_backend` 默认值（至今仍是 `"tk"`），再按 `QT_MAIN_STATUS.md:681-717` 的前置决策决定「第七批 Tk 设置窗改 Qt 渲染」做不做——这两个决策卡着 1.5~2 天工作量和一次重打包。
- 打包：`_qt` 双份（213M + 641M）+ 无 lockfile（§9.3）意味着当前产物不可从他机复现；`dist` 已落后 45 天（2026-11-01 vs 12-16），而 `哈希计算.bat` 校验的文件名早已不存在。