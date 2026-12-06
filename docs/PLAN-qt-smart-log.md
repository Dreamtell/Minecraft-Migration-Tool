# Qt 智能执行日志（方案）

> 2026-11-28 · 记录人：DSH 派单会话 · **状态：方案已定，未开工**（用户明确「先不动」）
> 分支 `feature/qt-update-fixes`，HEAD 提交 `d4d8035 Qt 主界面对齐 Tk：动画帧率、平滑滚动、图标、迁移历史窗`。
> **行号取自写这份文档时的工作区**（当时有大量未提交改动），不是 `d4d8035` 那份代码；
> 代码一动就会漂移，**看代码时以函数名为锚点，行号只作定位参考**。
> （2026-12 按当时工作区把全套行号重读过一遍：`window.py` 已涨到约 5300 行，
> 原值整体偏小约 1000 行。）

---

## 1. 一句话现状

「执行日志」现在是一条**纯文本管道**：core 每复制一个文件写一行，UI 逐行追加、按级别上色。一次 5000 文件的迁移会产出 5000 行「✅ 已复制」，把阶段标题、自检结果、WARNING 全挤出 5000 行上限 —— 这不是「吵」，是**信息丢失**。

方案：**在 Qt 侧加一层日志模型**，把连续同类行折叠成一条带计数的摘要，并在日志卡上挂一条独立跳动的进度行。Tk 侧和 core 不动，磁盘日志保持逐行。

---

## 2. 已拍板的需求（用户决定，实施时不要改动）

| 项 | 结论 | 说这话的位置 |
|---|---|---|
| 改哪个界面 | **只在 Qt 做**；Tk 侧本期只做优化和修复，不加新功能 | 用户原话：「Tk 现在只优化和修复，新东西都在 Qt 做」 |
| 降噪形态 | 合并同类项 **+** 折叠可展开（不是只留一行） | 三选一里选了「折叠可展开」 |
| 进度显示 | 日志卡上要有进度行 | 选了「A + B 进度行」 |
| 磁盘日志 | `migration_logs/*.txt` **保持逐行**，不合并 | 选了「保持逐行（推荐）」 |
| core | 不改签名、不改日志文案 | 由「新东西都在 Qt 做」推出 |
| 错误行 | ERROR / WARNING **永不折叠** | 由 §6 的交互依赖推出 |

---

## 3. 现状与证据

### 3.1 刷屏的源头只有三行

`core/migrator.py`：

```python
1027:  log(trp("【复制阶段】{0}", category), "INFO")
1046:  log(trp("⏭️ 目标已存在，按设置跳过: {0}", label), "INFO")
1062:  log(trp("[模拟] 将复制: {0}", label) if dry_run
1063:      else trp("✅ 已复制: {0}", label), "SIMULATE" if dry_run else "SUCCESS")
```

即「每个文件一行」，两处（复制成功、跳过）。

### 3.2 上限 5000 → Qt 侧放宽到 6025 并按批裁剪

- 内存环形缓冲：`utils/session_log.py:21` `self.lines = deque(maxlen=limit)`
- 两侧都传 5000：`ui/mw_log.py:417`、`ui/qt_main/window.py:597`（都是 `SessionLog(limit=5000)`）
- Qt 文档块上限：`ui/qt_main/window.py:1501` `setMaximumBlockCount(_LOG_KEEP + _LOG_TRIM_BATCH)`
  = 5001 + 1024 = **6025**（常量在 `:456`、`:461`；放大日志窗同样，`:4086`），
  攒满 1024 行由 `_trim_log_head` 一次裁回 5001（`:5016`）；**不是** 5001

### 3.3 进度数据全都在，只是没接到日志区

| 数据 | 位置 |
|---|---|
| 总文件数 / 总字节 | `plan["total_files"]` / `plan["total_size"]`，见 `ui/mw_migration.py:1860` |
| core 每文件回调 | `core/migrator.py:1064-1066` `progress_callback(file_index, label, copied_bytes, trp("复制文件 ({0}/{1})", file_index, plan["total_files"]))` |
| Qt 已转成信号 | `ui/qt_main/migration.py:28` `progress_signal = QtCore.Signal(int, str, float, str)`；`41-49` 只在 `index is not None` 时 emit（收尾的 3 参调用不发，进度窗由 `finished_signal` 关） |
| 已有的百分比/MB 算法 | `ui/dialogs.py:28-33、136-143` |

**结论：进度行只需要订阅这个已有信号，core 一行不用改。**

### 3.4 现有渲染是「纯追加 + 逐行装饰」

`ui/qt_main/window.py:4920 log()` 的实际动作序列（行号为 2026-12 读数，会继续漂，按符号名定位）：

1. 脱敏 + i18n：`4927-4930`
2. 写 `_session_log`（落盘，逐行）：`4931-4937`
3. 按 level 取色，INFO 再按 `log_kinds.classify` 叠子类色：`4939-4962`
4. `cursor.insertText(message + "\n", fmt)`：`4982`
5. 逐块 `blk.setUserState(_LOG_LEVEL_CODES[level])`：`4986`（表在 `4560`）
6. 逐块钉行高：`4987-4995`
7. 超上限时**批量**裁旧行：`4999` → `_trim_log_head`（`5016`，一次 1024 行）
8. ERROR 时触发 `_mark_failed_from_log`：`5000-5001`
9. 淡入动画：`5013` → `_fade_log_block`（`4760`）；但**不是每行都淡入**——
   `_LOG_FADE_BUDGET 3` / `_LOG_FADE_WINDOW 0.2`（`463-464`，判定在 `4724`）：
   200ms 内超过 3 行就直接显示，避免刷屏时排队
10. 同步到放大日志窗：`5014` → `_append_big_log`（`4180`）

5000 行时，第 5/6/9 步都是「每行一次」的开销，本身就是卡顿来源之一。

---

## 4. 目标（每条都可验收）

1. 连续同类 ≥ 3 行折叠为 1 行摘要，带计数与最近样例：`▶ ✅ 已复制 317 个 · 最近 xxx.jar`
2. 摘要行**单击**展开/收起；展开后与现在的逐行显示完全一致，原文不丢
3. 日志卡上有一条独立跳动的进度行：`1234/5000 · 21% · 12.4 MB/s · 剩 ~2分10秒 · 当前 xxx.jar`
4. ERROR / WARNING 永不折叠；「双击定位」「失败标红」「定位错误」按钮的行为与现在一致
5. `migration_logs/*.txt` 仍逐行，内容与现在一致（合并只发生在显示层）
6. `python tools/run_all.py` 退出码 0（新增测试也进这个脚本的收集范围）

---

## 5. 架构：三层，职责互不越界

```
core/migrator.py
  ├─ log_callback(message, level)
  │     └─ Qt MigrationWorker._log（qt_main/migration.py:37）
  │           └─ log_signal(str, str)
  │                 └─ window.log()（qt_main/window.py:4920）
  │                       ├─ _session_log.append(...)   ← 磁盘逐行，保持原样
  │                       ├─ LogModel.feed(message, level)   ← 新增：分类 + 配对
  │                       └─ 渲染：逐行 / 折叠                ← 改：按模型渲染
  └─ progress_callback(index, label, bytes, step)
        └─ Qt MigrationWorker._progress（qt_main/migration.py:41）
              └─ progress_signal(int, str, float, str)
                    └─ 进度行控件（新增，不占文档块）
```

| 层 | 文件 | 职责 | 允许依赖 |
|---|---|---|---|
| 数据层 | `ui/qt_main/log_model.py`（新） | `(message, level)` → `LogRecord`/`LogGroup`；决定谁和谁合并 | 只用标准库 + `ui/log_kinds.py`（纯正则，无 tkinter） |
| 渲染层 | `ui/qt_main/window.py` | 把模型状态落到 `QTextEdit` 的块；处理点击 | Qt |
| 进度层 | `ui/qt_main/window.py`（或独立小文件） | 一条会自己改字的控件 | Qt |

**不允许**：`core/` 里出现任何新参数；`utils/session_log.py` 的行为改变（它两个界面共用）；`ui/live_log.py`、`ui/mw_log.py` 的任何改动。

---

## 6. 四个关键设计决定

### ① 合并键 = 「冒号前的模板前缀」

两条刷屏行的形状都是 `固定前缀: {变量}`：

```
✅ 已复制: xxx.jar
⏭️ 目标已存在，按设置跳过: yyy.jar
[Simulate] Would copy: zzz.jar
```

Windows 文件名不允许含 `:`，路径里 `C:\` 后面也一定是 `\` 而不是空格，所以**按第一个 `": "` 切开**得到的 key 是稳的；英文模板同理。切不出 `: ` 的行（阶段标题、统计、自检提示）key = 整行，天然不参与合并。

**好处**：不解析业务语义、不改 core 签名、不新增 i18n 模板。中英文两套模板都自动成立。

**约束**：key 相同但中间夹了别的等级行（例如一条 WARNING）就**断开成两组** —— 顺序必须真实，不能跨行乱并。

### ② 折叠原语：优先 `QTextBlock.setVisible(False)`

Qt ≥ 5.4 提供 `QTextBlock::setVisible(bool)`，PySide6 暴露。选它的三个理由：

1. **块号不变** → `ui/qt_main/log_overview.py:300、307` 的 `findBlockByNumber` 映射不失效
2. `_LOG_LEVEL_CODES`（`window.py:4560`）写在 `blk.setUserState()` 里的级别码不用重建 → 双击定位照旧
3. `_refresh_big_log`（`window.py:4113` `box.setHtml(self.log_text.document().toHtml())`）仍能拿到全量文本

**这一条是「待验证」而不是「已知」（见 §8.1）**。退路是重建文档段，代价是要自己维护上面三处映射，工作量和回归风险都上一个台阶。

### ③ 摘要写在组首行原地

组首块文本改为 `▶ ✅ 已复制 317 个 · 最近 xxx.jar`，组内其余块 `setVisible(False)`。

- 块总数不变 → 驱逐不会在两次裁剪之间主动发生，组首在裁剪前一直是组首
- **但驱逐模型已经变了**：Qt 侧现在是 `_LOG_KEEP + _LOG_TRIM_BATCH` 的**批量裁剪**
  （`setMaximumBlockCount(6025)`，`_trim_log_head` 一次删 1024 块，`window.py:4999`、`:5016`）。
  裁剪瞬间整篇块号会**整体前移**，所以「驱逐天然跟着组首走」只在两次裁剪之间成立；
  模型不能只按块号对账，要配合 `blockNumber()` 单调递增的起点或自建序号（见 §8.3）
- 展开时用模型里的原文还原组首、恢复其余块的可见性
- **不采用**「插入一条新摘要块」：那会让后续块号整体位移，overview 与 userState 的映射全要维护

### ④ 进度行不进文档

Qt 的 `QTextEdit` 每改一次文档都会重排受影响的块；33 ms 改一次等于持续抖动。所以进度行是**独立控件**（`QLabel` 或自绘条），放在日志卡上方，只 `setText`，零文档操作。

内容：`index/total · 百分比 · 速率 · ETA · 当前文件名`。速率与 ETA 用 1 秒滑窗在本地算（`(bytes_now - bytes_1s_ago) / dt`，ETA = 剩余字节 / 速率）。总字节来自 `plan["total_size"]`，不需要 core 新增任何东西。

---

## 7. 分步实施

每一步都能单独验收、单独回退。

| 步 | 内容 | 验收标准 |
|---|---|---|
| **0** | 探针 `_dctest/probe_qt_log_fold.py`：造 2000 块，实测 `setVisible(False)` 对文档高度、滚动条范围、`blockCount()`、`toHtml()`、复制粘贴的影响；顺带量一次 5000 块逐行插入的耗时 | 输出实测数字与结论，**不改产品代码** |
| **1** | `ui/qt_main/log_model.py` + `tools/test_qt_log_model.py` | 单测覆盖：相邻同类 ≥3 折叠、<3 不折叠、ERROR/WARNING 不入组、中间夹异类断组、驱逐时计数同步、中英文模板都能切出 key |
| **2** | `window.log()` 改为「先喂模型，再逐行渲染」（模型就位但不用） | 纯重构：`run_all.py` 全过，界面行为零变化 |
| **3** | 折叠 UI：摘要行文本、单击展开/收起、组首标记 | 视觉取证（Before/After 同场景）；展开后文本与未折叠时逐字一致 |
| **4** | 进度行控件 + 速率/ETA，订阅 `progress_signal` | 视觉取证；大迁移实测（≥1000 文件）不卡、ETA 不跳变 |
| **5** | `log_overview.py` 跳过不可见块（`block.isVisible()`），否则刻度和真实行对不上 | 缩略图位置与实际行一致 |
| **6** | `python tools/run_all.py qt_main` → `python tools/run_all.py` | 退出码 0；无新增 flaky |

**实施纪律**（对应 AGENTS.md）：
- 不加新的配置键。第一版用模块常量控制「折叠阈值 = 3」「折叠开关默认开」，**不写进 `save_config()`** —— 一旦加键就要同时改 `ui/main_window.py` 的全量列表和 Qt 侧的合并保存，容易踩「外部删键被复活」那个坑。
- 只跑 `python tools/run_all.py`，不用 `unittest discover` 当信号。

---

## 8. 风险与待验证

### 8.1 `setVisible` 的真实行为（步 0 就是为了它）

需要实测的四件事：

1. 隐藏块后，`document().documentLayout().documentSize().height()` 是否缩短（决定滚动条是否跟着变短）
2. `verticalScrollBar().maximum()` 与实际可见行数是否一致
3. `toHtml()` / `toPlainText()` 是否**包含**隐藏块（我预期包含）
4. 用户全选复制时，隐藏块是否被一起复制

如果 1、2 不成立（例如只隐藏绘制但保留高度），这个原语就不能用，退回「重建文档段」方案 —— 那时工作量要重新估。

### 8.2 单击展开 vs 双击定位

`LogEdit(on_double_click=self._locate_from_log_line)`（`window.py:217` 类定义、`:1496` 实例化）已经吃掉了双击；`ui/mw_log.py:134 _locate_from_log` 的逻辑里「只有 ERROR/WARNING 行才响应双击」（`147` 行注释）。

→ 折叠摘要行只用**单击**，且只在「该块是组首且组已折叠」时吃掉事件，其余情况必须放行，否则会抢掉现有交互。

### 8.3 驱逐 / 批量裁剪时的对账

现在的驱逐不是「每插一行逐出最老块」，而是攒满 1024 行由 `_trim_log_head` 一次裁掉一批
（`window.py:4999`、`:5016-5034`）。裁剪那一刻文档里所有块的块号**整体前移**，一次少掉的可能
横跨好几个组，包括某个组的组首。

模型必须同步丢记录，且不能只按块号对账 —— 用 `blockNumber()` 单调递增的起点，或干脆自建序号。
否则计数会越滚越假（显示「已复制 317 个」但实际上文档里只剩 12 个）。

### 8.4 放大日志窗的语义（**需要你点头**）

`_refresh_big_log` 走 `toHtml()`（`4113`），会带上被隐藏的行。两个选择：

- **A（建议）**：大窗显示全量 —— 大窗是「完整证据」，主卡是「降噪视图」，分工清楚
- **B**：大窗也折叠 —— 需要在大窗里复制同一套模型，成本翻倍

### 8.5 性能没有数字前不要下结论

现在每行有 `insertText` + `setLineHeight` + 淡入（`4982、4987-4995、5013`；淡入已受
`_LOG_FADE_BUDGET 3` / `_LOG_FADE_WINDOW 0.2` 节流，200ms 内超过 3 行就直接显示）。
折叠后隐藏块不参与布局，理论上能减轻，但没有基准数字。步 0 一起量：5000 块逐行插入的耗时、折叠后同规模的耗时。

---

## 9. 本期边界（不做什么）

- **不动 Tk**：`ui/live_log.py`、`ui/mw_log.py`、`ui/log_overview.py`、`ui/log_minimap.py` 一行不改。Tk 的 `LiveLogView.refresh` 其实已有整屏重建路径（`ui/live_log.py:196-218` `rebuild → text.delete("1.0","end")`），将来真要同步，成本比 Qt 低 —— 留到下一轮。
- **不动 core**：`core/migrator.py` 的 `log()` / `progress_callback` 签名与文案不变。
- **不动磁盘格式**：`utils/session_log.py:58-61` 的逐行写入保持原样（连 `level` 不落盘这件事也不在本期处理）。
- **不做日志搜索/过滤/按级别筛选**：这是另一个功能，别顺手加。
- **不重构 `ui/log_kinds.py`**：它现在靠「事后正则猜子类」，新模型复用它即可，不在本期改成结构化字段。

---

## 10. 附录：代码位置索引

| 关注点 | 位置 |
|---|---|
| 每文件一行（复制成功 / 跳过） | `core/migrator.py:1046、1062-1063` |
| 分类标题 | `core/migrator.py:1027` |
| core 的日志与进度回调 | `core/migrator.py:993-996、1064-1066` |
| 内存环形缓冲与落盘 | `utils/session_log.py:17-28、46-67` |
| Tk 日志入口 | `ui/mw_log.py:466-480 log()` |
| Qt 日志入口 | `ui/qt_main/window.py:4920 log()` |
| Qt 日志控件 | `window.py:217 LogEdit`、`1496-1509`（含 `setMaximumBlockCount(_LOG_KEEP + _LOG_TRIM_BATCH)` = 6025、`LogOverview` 挂载） |
| Qt 放大日志窗 | `window.py:4060 _open_big_log_view`、`4113 _refresh_big_log`、`4180 _append_big_log` |
| Qt 级别码 | `window.py:4560 _LOG_LEVEL_CODES` |
| Qt 淡入与批量裁剪 | `window.py:4760 _fade_log_block`、`4699 _set_log_block_alpha`、`463-464 _LOG_FADE_BUDGET / _LOG_FADE_WINDOW`、`5016 _trim_log_head` |
| 子类分类（共用） | `ui/log_kinds.py:30-37 LINE_KINDS`、`64-79 classify` |
| 双击定位 / 失败标红 | `ui/mw_log.py:126-147 _bind_log_locate/_locate_from_log`、`42-67 _mark_failed_from_log`（`476` 仅 ERROR 触发） |
| Qt 缩略图 | `ui/qt_main/log_overview.py:300、307`（按块号取块） |
| 进度信号 | `ui/qt_main/migration.py:28 progress_signal`、`41-49 _progress` |
| 进度窗已有的百分比算法 | `ui/dialogs.py:28-33、136-143` |
| 计划里的总数 | `ui/mw_migration.py:1860` |

---

## 11. 下一步

未开工。开工第一件事是**步 0 的探针**（`_dctest/probe_qt_log_fold.py`），因为它决定 §6② 能不能成立，进而决定整份方案的形状。探针结论写回本文档 §8.1 之后再动产品代码。
