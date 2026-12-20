# 崩溃分析模块（core/crash_analyser）集成说明

> 来源：Crash Assistant（Java，仓库 `Crash-Assistant-app-common-config`）的业务逻辑移植，并扩展本工具内置的离线规则库与实例静态健康扫描。
> 当前状态（2026-12-10）：core 内核 + hs_err 解析 + 通用崩溃报告/原生崩溃摘要（`report_parser.py`）+ 实例静态健康扫描（`mod_health.py`）+ **24 条内置离线扩展规则（`rules/extended.py`）** + **大白话离线解读引擎（`plain_guide.py`）** + mod 快照 + 中英消息 + **Qt 诊断页**（含大白话总览卡、三态展示切换 `大白话+专业 / 仅大白话 / 仅专业详情`、纯文本报告复制、`.log.gz` 读取与多日志自动收集）均已落地；
> 规则集已扩展至 **79 条生效规则**（原版 55 条 + 内置离线扩展 24 条）+ **5 项实例静态健康检查**，全部配套中英文大白话解读。
> 更新：2026-12-10（原 2026-12-08）

## 1. 为什么这样切

原版由两部分组成：注入进游戏进程的 `common_config`，和崩溃后单独拉起的 `app`（独立 JVM + Swing）。
**Python 不做注入**，所以只移植 `app` 里"读文件 → 出结论"的那部分：

```
上游（Java，保留）                 本仓库（Python）
────────────────────            ─────────────────────────────
common_config：收集启动上下文      core/crash_analyser/
   ↓ context.json（可选）            ├─ context.py   运行上下文（无 context.json 时从实例目录推断）
                                   ├─ logs.py      日志收集 + 正则检查
app：规则匹配 + mod 差分 ────────→  ├─ modlist.py   modlist.txt 解析/写出
                                   ├─ versions.py  Maven 语义版本比较
                                   └─ regex_compat.py / java_compat.py
```

没有 `context.json` 也能跑：规则里 90% 的判定只看日志正文。反过来，将来要接薄传感器，
只需让它写一个 `context.json`，Python 侧 `resolve(context_file=...)` 直接读，规则层不用改。

## 2. 模块与 Java 对照

| 本仓库 | 上游 Java | 说明 |
| --- | --- | --- |
| `versions.py` | `maven_version_cmp/ComparableVersion`、`VersionUtils` | Maven 语义：限定词顺序、`1.0 == 1`、`1.0.0.X1 < 1.0.0-X2`、BigInteger 分支 |
| `modlist.py` | `mod_list/Mod`、`ModListTxtParser` | 表格 / 详细旧格式 / 简式旧格式；原子写出 |
| `logs.py` | `logs_analyser/Log`、`LogType`、`LogReader`、`RegexChecker` | 只保留规则匹配要用的部分 |
| `regex_compat.py` | —（新增） | Java 正则方言 → Python `re`，见第 4 节 |
| `java_compat.py` | —（新增） | `trim` / `parseInt` 位宽 / UTF-16 长度 / 控制字符 |
| `context.py` | `PlatformHelp`、`Boot`、`ControlPanel` 的一部分 | 用文件推断替代注入 |

## 3. 与现有代码的边界（重要）

- **两套版本比较并存，别合并**：`core.scanner.compare_versions` 继续服务迁移界面
  （宽松、只回答"谁更新"），`crash_analyser.versions` 服务崩溃规则（Maven 语义）。
  两者在普通版本号上一致，在 `sp` 这类限定词上**有意不同**，
  对账用例见 `tools/test_crash_core.py::VersionCrossCheckTests`。
  要统一得先拿真实 mod 语料跑一遍差异，不要在顺手改的时候动它。
- **不碰 UI / 不 import Qt**：与 `core/` 其它模块一致；文案保持英文原文，
  翻译留给 `utils/i18n.py`（和 `core/` 里 `tr`/`trp` 的用法不冲突，因为这里暂时没有面向用户的句子）。
- **不联网**：日志上传、mod 在线查询是后续独立模块。
- **新增配置键**（如果 UI 阶段需要）必须同时写进 `ui/main_window.py::save_config()`，
  否则会被下一次保存抹掉。

## 4. 必须由适配层兜住的 Java 语义

| Java | 直接照搬到 Python 的后果 | 处理 |
| --- | --- | --- |
| 正则 `\R`（规则里出现 3 处） | `re.error: bad escape \R`；Java 侧 `catch` 后返回 false → 规则**静默漏报** | `regex_compat` 展开为换行序列分组 |
| `\d \w \s` 默认 ASCII | Python 默认 Unicode，中文日志会误匹配 | `compile_java` 加 `re.ASCII` |
| `String.trim()` | `str.strip()` 连 `\xa0` 一起删 | `java_trim` |
| `Character.isDigit` | `str.isdigit()` 接受 `²` | `isdecimal()` |
| `parseInt` / `parseLong` | `int()` 接受 `1_0`、无位宽上限 | `java_parse_int/long` |
| `String.format("%-Ns")` | emoji 列宽错位 | `len_utf16` |

验证方式：上游仓库里的 `python_port/harness/diff.py` 用**原始 Java 类**做过差分
（938 组版本、25 组 modlist、双向写出回读、2160 组正则，全部一致）；
本仓库的 `tools/test_crash_core.py` 是移植后不依赖 JVM 的回归网。

## 5. 当前状态

已完成：

- 版本比较、modlist 解析/写出、日志对象与正则检查、运行上下文推断
- **规则引擎**：`analyser.py`（catalog + overrides → Findings，按优先级去重排序）
- **hs_err 解析**：`hs_err_parser.py`（Problematic frame / 页文件）
- **大白话离线解读**：`plain_guide.py` 为全部 79 条规则、5 项静态健康扫描及通用崩溃报告/原生崩溃摘要提供通俗解读（通俗标题、一句话原因、重点检查的 `.jar`/`.toml` 文件、分步操作建议），支持中英文并生成顶部「💡 大白话总览（先看这里）」速览卡；Qt 诊断窗提供 `both`（大白话 + 专业，默认）/ `plain`（仅大白话）/ `tech`（仅专业详情）三态实时切换，复制报告也会同步输出大白话速览与明细。
- **Qt 诊断页**（2026-11-29 起，2026-12-10 增强）：`ui/qt_main/crash_page.py` 独立窗口
  （顶栏「🩺 崩溃诊断」+ 源路径卡里的「诊断这个实例的崩溃 ›」，非模态单例）；
  支持直接分析整合包实例目录、`crash-reports` / `crash-report` / `logs` 文件夹，以及通过「➕ 添加文件」或**拖拽文件/文件夹进窗口**自选分析目标（自动按文件名与内容推断 `LogType`，并尽量反推所属实例的 `mods/`）；
  后台 QThread 跑日志收集 + 可选 `load_mods` / `diff_and_update` + `analyse(language=界面语言)` → 结论卡片（标题 / RichText 正文 / 相关日志）；
  空状态分开提示，状态行如实写「K 条规则未启用」。
- **规则集：60 条里 55 条已移植**，5 条明确跳过（原因见 `rules/__init__.py::NOT_PORTED`）
- 测试：`tools/test_crash_core.py`、`tools/test_crash_rules.py`、
  `tools/test_crash_mixin.py`、`tools/test_crash_mods.py`、
  `tools/test_crash_i18n.py`、`tools/test_qt_crash_page.py`，
  `python tools/run_all.py crash` 全过
- 注意：`collect_logs()` 默认只收集 `latest.log` / `crash-reports/` / `hs_err_pid*.log`，
  故 55 条已移植规则里仅监听 `STDERR_STREAM` / `LAUNCHER_LOG` / `WIN_EVENT` 的 3 条
  （`FerriteCoreNeighborTable`、`PhysX_64`、`WasClosedByWindows`）需由外部传入对应 `LogType` 才会触发。

### 规则怎么组织的

规则**不是手抄的**，是从上游 Java 源码生成的：

```
_dctest/_build_catalog.py  ──→  core/crash_analyser/rules/catalog.json
 （读 crash_reasons/**.java    （类型 / 消息键 / 正则 / 优先级 / 冲突 / 不再提示键）
   和 en_us.json）           └→  core/crash_analyser/rules/messages_en.json
```

- `catalog.json`：60 条规则的元数据；`patterns` 已做过 Java 字符串转义解码。
- `messages_en.json`：规则引用的英文原文（含 `$LANG.x$` 嵌套引用，生成时一并带出）。
- `overrides.py`：**51 条**有自定义 `matches` 的规则在这里逐条翻译；键是 Java 类名。
- 引擎默认行为 = 用 `regex_compat.compile_java("|".join(patterns))` 搜全文，
  等价 Java 的 `RegexChecker`。

重新生成只在规则集升级时做（上游仓库改动后）；平时不要手改这两个 JSON。

### 覆盖率

| 分组 | 已移植 | 跳过 |
| --- | --- | --- |
| `log/` | 34 / 36 | ScriptedAnalysis（JEXL）、DuplicatedCrashAssistantMod（本工具不装成 mod） |
| `advanced/` | 4 / 4 | — |
| `hs_err/` | 15 / 15 | — |
| `win_event/` | 2 / 2 | — |
| `codex/` | 0 / 3 | 在线 Codex 分析 |

合计 **55 / 60**。`skipped_rules()` 返回 5 条未移植清单（Codex×3、JEXL、重复的 Crash Assistant jar）。

### mod 列表与快照（新增）

- `mods.py::load_mods(instance_dir)`：优先读实例根的 `modlist.txt`（含 mixin 配置 / jar-in-jar），
  缺失时扫 `mods/*.jar` 元数据（复用 `core/scanner.get_mod_metadata`），mixin 配置用
  jar 顶层 `*.mixins.json` 兜底。
- `snapshots.py`：每次诊断留一份 mod 快照到 `Path(CONFIG_FILE).parent / "crash_snapshots"`，
  下次对比得到 `ModDiff(added / removed / updated)`。首次运行没有上一份快照 → 差分为空
  （否则第一次点诊断会把三条组合规则全炸出来）。
- 依赖差分的规则（AzureLib / EpicFight / Create6）在没有快照信息时**放行**、
  有快照但无变动时**抑制**；语义写死并有测试，别改成"一律放行"。
  Create6 还带一段 create/railways 版本配对判断（railways < 1.6.10 配 create 6 才报）。

### MixinApply（最常命中的规则）

`rules/mixin_apply.py` 覆盖上游的五个分支：

1. `ClassMetadataNotFoundException` → 点名缺失的类，产出 `Finding.actions = [{"kind": "find_missing_class", ...}]`
2. 兼容级别不足 → 填 `$REQUIRED_JAVA_VERSION$` 与当前 `JAVA_<major>`
3. mixin 配置缺失/损坏 → 配置不在 mod 列表里时产出 `{"kind": "search_mods", "query": <配置名>}`
4. 两个 mixin 配置冲突 → 指出对方配置与对方 jar
5. 其他 mixin 注入错误 → 通用提示

"merged by / was not located in the target class / previously written by" 这三种行需要**扫 jar** 才能定位冲突方：
`module_finder.py` 是 `ModuleFinder` 的 Python 版（按包/类名扫 jar 条目，带 `$` 内部类拆分）。
差异：只扫顶层 jar、报告顶层 jar 名；Java 会递归 jar-in-jar 并报 `outer.jar!nested.jar`。

上游还有两件与 UI/整合包状态强绑定的事，这里**不做**并已记录：
`ModpackStatusChecker` 的"原有整合包 mod 静默"（没有崩溃前后快照，一律照报），
以及 Swing 的 `autoFixButtons`（改为 `Finding.actions` 描述，由 UI 绑定行为）。

### 消息语言（i18n）

规则消息是**数据**，不进 `utils/i18n.py` 的词典（那是给界面文案用的，键是中文原句）。
这里单独一套按 key 组织的目录：

- `rules/messages_en.json`：上游 `en_us.json` 的 107 个键，英文原文；
- `rules/messages_zh.json`：同一批键的中文，直接取自上游 `zh_cn.json`（107/107 全覆盖，
  跟界面语言无关，不靠机翻）。

用法：

```python
from core.crash_analyser import analyse
findings = analyse(ctx.logs, ctx)                 # 跟随项目语言
findings = analyse(ctx.logs, ctx, language="en")  # 显式指定
```

- 默认语言 = `utils.i18n.language()`（配置里的 `language`）；拿不到时用英文。
- `rules.MESSAGES` 是"跟随当前语言"的只读目录，规则实现里照常写 `MESSAGES.get(key)`；
  `analyse` 内部用 `contextvars` 设置语言作用域，`$LANG.x$` 嵌套模板也取同一种语言。
- 缺键回退英文，再缺回退调用方给的默认值；`tools/test_crash_i18n.py` 会逐键检查中文是否齐全。

⚠ 消息里仍是 HTML（`<strong>`、`<span style=color>`）。Qt 的 `QLabel` 富文本可以直接吃；
Tk 侧将来要用的话需要先剥标签（core 里暂不提供，避免把展示格式写死）。

## 6. 下一步

1. **动作按钮**：`Finding.actions` 的 `find_missing_class` / `search_mods`
   接到现有"依赖分析""在 mods 里搜索"能力上。
   ⚠ 目前 **Tk / Qt 两个界面都没有落点**：`crash_page.ACTION_HANDLERS` 为空时卡片
   不画按钮（不造假的按钮）。缺的能力是「按类名找 jar」和「按 mod 名搜索」；
   Qt 诊断页已留注册点 `kind -> handler(窗口, action_dict)`，接上哪个就长哪个按钮。
2. **脚本规则**：`ScriptedAnalysis` 依赖 JEXL，单独决策（内嵌 JVM / 受限 AST / 不支持）。
3. **Connector 替代品链接**：规则里现在只给替代品名字；后续接上 `LinksProvider` 的 URL
   再变成可点击链接。占位符本身已经能读：`rules/__init__.py::LINK_LABELS` 把
   `$LINK.X$` 换成可读名字（Adoptium JDK / Sinytra Connector …），**但仍不可点**。
4. **Tk 兼容（如果将来要做）**：加一个 `strip_html()` 供纯文本控件使用。
