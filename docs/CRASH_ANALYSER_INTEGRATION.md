# 崩溃分析模块（core/crash_analyser）集成说明

> 来源：Crash Assistant（Java，仓库 `Crash-Assistant-app-common-config`）的业务逻辑移植，并扩展本工具内置的离线规则库与实例静态健康扫描。
> Qt 诊断窗按最近一次运行筛选证据，支持手选历史文件、三种阅读模式与复制纯文本报告。
> 现有 **88 条生效规则**（55 条移植规则和 33 条离线扩展）及 **5 项实例静态检查**。结论和大白话解读均支持中英文。

## 1. 为什么这样切

原版由两部分组成：注入进游戏进程的 `common_config`，和崩溃后单独拉起的 `app`（独立 JVM + Swing）。
**Python 不做注入**，所以只移植 `app` 里"读文件 → 出结论"的那部分：

```
上游（Java，保留）                 本仓库（Python）
────────────────────            ─────────────────────────────
common_config：收集启动上下文      core/crash_analyser/
   ↓ context.json（可选）            ├─ context.py   运行上下文（无 context.json 时从实例目录推断）
                                   ├─ logs.py      文件识别、首尾读取和正则检查
                                   ├─ selection.py 按一次运行筛选诊断证据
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
- 核心层不依赖 Qt，也不联网。规则与大白话解读各自维护中英文。界面文案由 `utils/i18n.py` 维护。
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

结果栏「一键复制」或 `Ctrl+Shift+C` 复制完整纯文本报告（环境、实际采用的日志、总览和各条解读），不附上原始日志全文。总览和单条卡片可只复制当前阅读模式的内容。分析期间清空旧报告并禁用整份复制，写入结果由独立提示反馈。回归：`python tools/run_all.py qt_crash_page`。

### 从目录定位到一次运行

`ui/qt_main/crash_page.py` 的 `CrashWorker` 优先启动独立进程，不能启动时在后台线程回退。两条路径共用 `runner.run_analysis_payload()`。它先调用 `selection.select_logs()`，再把选中的日志交给 `from_logs()` 推断环境。直接调用 `collect_logs()`、`collect_custom_logs()` 或 `from_instance_dir()` 仍能枚举历史文件。

- 一个目录取一组证据。识别实例及其 `.minecraft` 布局、直接提供的 `logs`、`crash-reports` 或 `crash-report`，以及散放常见日志的目录。先读取目录项和时间，历史报告无须逐份打开。
- 优先使用运行日志明确记录的报告名，只配对已发现的文件。其余按报告名时间或修改时间判断。常规关联窗口为 120 秒，启动时钟、游戏版本和正常退出标记用于排除前一次启动。日期和时钟都可能因复制或系统设置而失真，需要精确指定时可手选文件。
- 每个目录至多选一份主报告（游戏崩溃、JVM 原生错误或断连报告），按需补充同次运行日志。已有明确故障时跳过重复的 debug.log。结合启动器错误识别游戏日志生成前的失败。仅在存在相关脚本线索或缺少主日志时补一份脚本日志。压缩的 latest.log.gz / debug.log.gz 可作为同名当前日志使用，优先未压缩版本。仅当缺少运行日志、报告和启动器日志时才回退至轮换归档。按文件名中的日期和数字序号选择最近的可读归档，不与单独轮换的 debug 归档混用。
- 有自选项时，路径框不再额外提供日志或模组。每个手选目录独立筛选，手选文件按路径去重，不按时间过滤或拆分启动。多个自选项按列表序号标识并分别推断环境、执行规则、去重和生成摘要，避免同名文件互相覆盖。自动识别到正常退出时，跳过本次运行的可恢复错误。选入不同实例时不共用模组快照。
- 自动模式每份日志最多取约 1 MiB，手选文件约 8 MiB。超过上限保留首尾，报告偏重头部，运行日志偏重尾部。普通文件跳过中段，gzip 流式解压，超过 64 MiB 或损坏会记为不可读。若关键异常只在中段，可单独截取相关片段后手选。
- 返回值 `selection.sources` 记录文件名、输入序号、选择原因、是否截取、是否仅用最后一次启动及停止标记。`ignored` 记录未入选候选数，`unreadable` 记录读取失败数。Qt 在结果标题旁显示摘要，悬停或复制报告可看完整列表。

### 诊断结论

- 目录自动选出的运行日志先提取游戏、Java 和加载器信息。出现明确的未捕获异常提示且紧随异常与堆栈时，规则只分析最后一次致命异常之后的片段，避免启动阶段已恢复的错误盖过根因。缺少完整调用栈、手选文件、独立报告都保留原样本。
- `analyser.py` 执行规则并去重。`runner.py` 区分直接命中、报告摘要、补充线索和静态风险。总览避免把外层入口异常与同一日志里的具体原因重复列出。当前实例的损坏 JAR、加载器混装等检查单独标明。
- `rules/extended.py` 增补主类缺失、运行时缺类、依赖版本表、调用栈溢出、原生库加载、原生线程不足、堆外缓冲区不足、元空间不足与 JVM 堆预留失败。内存建议按类型区分。
- `report_parser.py` 支持现代 Java 堆栈中的模块与类加载器前缀。日志异常摘要沿同一条调用链找最深原因。`plain_guide.py` 为规则、静态检查和摘要提供中英文解释。
- Qt 结果卡支持大白话、专业详情或两者并列。执行 `python tools/run_all.py crash` 可覆盖筛选、规则、快照、语言和界面。筛选边界见 `tools/test_crash_selection.py`，视口与复制回归见 `tools/test_qt_crash_page.py`。

### 从结论查看日志与匹配依据

在 Qt 诊断结果卡片上点「查看详情」。左侧是只读的日志与 Java 调用栈，红色标出命中行，右侧列出排查建议、专业详情、规则名、优先级和实际用于匹配的表达式（如有）。堆栈里的 `Boot.java:42` 指向 Java 源文件，左边栏的数字是日志行号。工具不反编译 JAR。

右侧按 Markdown 层级阅读，先显示整份分析的「总览」，再显示当前选中来源的「当前结论」。排查建议和专业详情各自成节，代码与匹配表达式使用等宽字体，匹配表达式保留语法着色。切换来源时总览保持整份分析的上下文，当前结论随选中项更新。

- 在页内切换结论。同一规则命中多个来源时，可从文件名下拉框切换，定位和解读随之更新。`Ctrl+F` 聚焦查找，回车或 `F3` 找下一处，`Shift+F3` 找上一处。点定位按钮回到命中行，`Esc` 或 `Alt+←` 返回原卡片。
- 没有命中但有可读片段时可直接「查看日志片段」。摘要只列异常链信息，综合多项信息的规则可能没有唯一位置。实例静态检查只展示分析结果。工具不会为这些情况虚构匹配行或表达式。
- 行号从 1 开始。只保留最近启动或致命异常时保留原始行号偏移。读入时已跳过文件中段的超大日志显示「样本行号」。片段中不连续的行用省略号分隔，查找仅覆盖当前可见来源保留的文本。
- `evidence.py` 从分析样本中优先保留命中行、上下文和首尾。每份最多 320 行，每行取至多 1,200 个字符及省略标记。片段文本连同行开销的预算为每份 96 KiB、合计 768 KiB，合计最多 4,096 行。打开详情不重新读取文件。会遮蔽常见的令牌、口令等启动参数，仍可能含用户名、路径等隐私。整份报告的复制不附带片段，手动复制日志发给别人前请检查内容。

`runner.run_analysis_payload()` 将每份样本只传一次。`excerpts` 与 `selection.sources` 顺序相同，`rows` 的元素是 `[行号, 文本]`。`findings[].evidence` 用从 0 开始的 `source` 指向两者，`line` 为可空行号，`column` 是从 0 开始的片段内命中列（按 Unicode 码点，计入左侧省略号），`pattern` 记录实际匹配式，`omitted` 表示该命中行超出片段容量。新增规则时在真正命中的分支调用 `Rule.mark_match`、`mark_text` 或 `mark_line`。回归见 `tools/test_crash_evidence.py` 和 `tools/test_qt_crash_page.py`。

### 规则怎么组织的

上游规则目录由 Java 源码生成。内置扩展独立注册在 `rules/extended.py`。

```
_dctest/_build_catalog.py  ──→  core/crash_analyser/rules/catalog.json
 （读 crash_reasons/**.java    （类型 / 消息键 / 正则 / 优先级 / 冲突 / 不再提示键）
   和 en_us.json）           └→  core/crash_analyser/rules/messages_en.json
```

- `catalog.json`：60 条规则的元数据；`patterns` 已做过 Java 字符串转义解码。
- `messages_en.json`：规则引用的英文原文（含 `$LANG.x$` 嵌套引用，生成时一并带出）。
- `overrides.py` 包含移植规则的自定义 `matches` 和本地兼容处理，键是 Java 类名。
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
- `snapshots.py` 在能确定所属实例且存在 `mods/` 时留一份 mod 快照到 `Path(CONFIG_FILE).parent / "crash_snapshots"`，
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
复制时只移除展示格式，保留换行和 `<init>` 等堆栈内容。

## 6. 下一步

1. **动作按钮**：`Finding.actions` 的 `find_missing_class` / `search_mods`
   接到现有"依赖分析""在 mods 里搜索"能力上。
   ⚠ 目前 **诊断窗口尚未注册处理器**：`crash_page.ACTION_HANDLERS` 为空时卡片
   不画按钮（不造假的按钮）。缺的能力是「按类名找 jar」和「按 mod 名搜索」；
   Qt 诊断页已留注册点 `kind -> handler(窗口, action_dict)`，接上哪个就长哪个按钮。
2. **脚本规则**：`ScriptedAnalysis` 依赖 JEXL，单独决策（内嵌 JVM / 受限 AST / 不支持）。
3. **Connector 替代品链接**：规则里现在只给替代品名字；后续接上 `LinksProvider` 的 URL
   再变成可点击链接。占位符本身已经能读：`rules/__init__.py::LINK_LABELS` 把
   `$LINK.X$` 换成可读名字（Adoptium JDK / Sinytra Connector …），**但仍不可点**。
4. **Tk 兼容（如果将来要做）**：加一个 `strip_html()` 供纯文本控件使用。
