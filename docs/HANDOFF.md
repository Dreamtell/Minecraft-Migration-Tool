# 会话交接（Hand-off）

> 基线提交：**不写死**——分支和提交号常变，一律以 `git branch --show-current` 与 `git log -1` 为准
> 最近更新：2026-12-07（v5.0.0 已发布；**v5 之后的开发主线是 Qt 主界面**，见下方「先读这里」
> 与 `docs/HANDOFF-qt-main.md`；换机器上手看仓库根 `AGENTS.md`）
> 这份文件是跨会话的记忆。新会话开工前先读它，能省掉一轮"你重新熟悉环境"。
> 文中的路径与提交号都经过实测核对；与旧版记录冲突时**以本文为准**。

---

## 先读这里：Qt 主界面（v5 之后的主线）

### 2026-12-20 Qt 界面的 GPU 加速

- Qt「设置 → 外观与启动 → GPU 加速」可选自动、优先 GPU、关闭，重启生效。默认自动。
  `ui/qt_gpu.py` 在每个 Qt 进程单独选取绘制方式。Tk 主窗仍然使用 Tk，在设置读写时保留偏好。
- 范围、驱动回退、排查开关和桌面验收见 [Qt 分册](HANDOFF-qt-main.md) 开头。文件迁移、校验、
  地图数据读取等工作仍走原业务代码。

### 2026-12-20 Qt 与 Tk 窗口插画

- `ui/window_art.py` 用 Pillow 绘制并缓存 9 组昼夜像素风景。两端共用 `fit_scene`，宽度不足先裁两翼，
  宽小于 100 或高小于 26 时不画。只占工具条留白或空状态，不给日志、搜索结果、实际地图叠图。
- Qt 用 `ui/qt_scenery.py`。主窗口和子窗换肤时同步更新。主窗口的自选图片、动图或视频生效时，
  `ui/qt_main/backdrop.py` 隐藏顶栏列车，清除或加载失败后恢复。媒体每帧刷新时无需处理插画。
- Tk 用 `ui/tk_scenery.py`，同排操作控件先布局，最后调用 `pack_scene`。顶栏换序动画依赖独立按钮容器，
  场景放在它旁边。切换主题沿用 `set_corner_bg`。两端均无新增计时器、配置键或外部素材。
- 回归用 `python tools/run_all.py scenery`，让 Qt 和 Tk 分进程运行。

### 2026-12-20 主程序单实例

Windows 账户 SID 决定主窗口的单实例范围。源码版与打包版、Qt 与 Tk 使用同一个互斥量和唤起事件。
入口在 `app.py`，实现见 `utils/single_instance.py`。二次启动在选择后端之前通知原窗口。
切换语言、管理员重启和回落 Tk 时由新进程等待旧进程退出。无需在临时目录查找或删除锁文件。
升级后先退出使用旧文件锁的程序，并用更新后的代码重新打包。详见 Qt 分册 §1.4 和 §1.5。

### 2026-12-16 Qt 交互动效

- `ui/qt_main/app_qt.py` 和独立 Qt 宿主 `ui/qt_host.py` 在创建应用后调用一次
  `ui.qt_motion.install(app)`。通用反馈只覆盖普通文字按钮按下、普通输入框键盘聚焦、
  标准进度条完成和文件拖放。按 `utils.fx` 档位调整时长，反馈统一用蓝色，深色主题下提亮，不随自定义强调色变化。
  窗口、菜单、列表、页签、工具按钮及自绘控件默认使用自身样式，不再叠加扫光、波纹或行标。
  消息抽屉的两个筛选按钮单独调用 `hover_edge`，在抽屉落位后显示蓝色悬停光带。
- 设置页的滑杆、选项卡片在 `ui/qt_main/settings_widgets.py` 内用 `FrameAnim` 绘制。
  滑杆仍在松手时提交，卡片切换立即改值。不要给地图画布或 Y 切层结果做延迟过渡。
- 关闭区块窗口会暂停后续地形渲染派发，避免等待工作线程结束后定时器又启动线程。
  重开时恢复队列。回归见 `tools/test_qt_motion.py` 和 `tools/test_qt_chunk_tools.py`。

### 主界面结构

v5 之后**开发主线是 Qt 主界面**（`Minecraft迁移工具/ui/qt_main/`，38 个 `.py`：32 个正式模块
+ 3 个 `*_demo` 预览入口 + 1 个孤儿 `star_slider.py`，外加 `__init__` / `__main__`），但**运行
缺省仍是 Tk 后端**；Tk 版仍在，做修复与打磨。两套界面共用同一份 `core/` 与 `utils/`，也共用
同一份配置 JSON。

- **入口分流**由 `app.py` 的 `_运行主界面()` 调用 `ui/qt_main/app_qt.run()`。`MCTOOL_MAIN=tk|qt` 强制覆盖，
  否则看配置 `main_window_backend`（**缺省仍是 `"tk"`**）。PySide6 缺失或被关掉时静默回落 Tk。
- **进程模型**：Qt 主界面跑在**主进程**里（`app_qt.run` 起 QApplication + 托盘 + 事件循环）；
  Tk 主进程需要 Qt 时（放大查看、差异扫描）才起 `python app.py --qt-host` **子进程**。
  两个方向不能混：主进程一旦 import 过 PySide6，就绝不同进程建 `Tk()`（`app.py:238-261` 改为重启成纯 Tk 进程）。
- **细节分册**：`docs/HANDOFF-qt-main.md` —— 模块地图、主窗口结构、子窗、线程/帧契约、
  配置契约、14 条坑、测试套路、主窗口背景图实现与历次修补。
- `docs/QT_MAIN_STATUS.md` 是第一阶段开发日志，**只作历史存档**，不要当现状读。

---

## 一、项目与环境

| 项 | 值 |
|---|---|
| 仓库 | 放在哪个目录都行，产品在子目录 `Minecraft迁移工具\`（作者机器上是 `%USERPROFILE%\PycharmProjects\Minecraft-Migration-Tool`，2026-11-14 从 `Downloads\output` 搬来，**路径仅作示例**）；工作分支见 `git branch --show-current` |
| 源码根 | `Minecraft迁移工具\`（两套主界面共用 `core/` / `utils/`，进程模型见下方「架构」） |
| Python | 3.12（`python -V` 自行确认；作者机器 3.12.4） |
| 远端 | `https://github.com/Dreamtell/Minecraft-Migration-Tool.git` |
| 依赖 | `pip install -r requirements.txt`（必需 Pillow · winotify · comtypes；可选 tkinterdnd2 · matplotlib · numpy · pywin32 · pywinstyles；`core/mca` 另需 nbtlib · lz4 · xxhash；打包用 PyInstaller）；**PySide6 6.11.2 在 site-packages 或仓库根 `_qt\`（约 213 MB，不进 git）都行**，走 `_qt\` 要 `pip install "PySide6==6.11.2" --target _qt`（`requirements.txt` 注释里写的 6.12.0 没在本机验证过，按 6.11.2 装） |
| 配置 | `~/.minecraft_migrate_config.json`；测试可用环境变量 `MCTOOL_CONFIG` 指向临时文件 |
| 密钥 | `~/.minecraft_migrate_secret.json`（个人 CurseForge Key 和自定义中转地址、令牌，**永不提交**） |
| 档案目录 | **`~/migration_history`**（= `Path(CONFIG_FILE).parent / "migration_history"`，见 `utils/history_store.py:_root()`） |
| 打包 | `cmd //c 打包_命令行.bat nopause` → `dist/app`；**先 `taskkill /F /IM app.exe` 再删 `dist/app`**（否则 WinError 32） |

> ⚠ 旧版交接把档案目录写成 `~/.minecraft_migration_history/`，**是错的**。实测是
> `%USERPROFILE%\migration_history`（当前有 6 份档案）—— 它跟着配置文件所在目录走，
> 所以 `MCTOOL_CONFIG` 指向临时文件时档案也跟着搬走。

**架构**：两套主界面共用 `core/` / `utils/` 和同一份配置，由 `main_window_backend`（缺省 `"tk"`）
与 `MCTOOL_MAIN=tk|qt` 决定主进程跑哪套：

- **Tk 后端（缺省）**：主进程是 Tk；放大查看 / 差异扫描要 Qt 时走 `python app.py --qt-host`
  **子进程**，两个进程只交换 JSON 小文件，写盘前会剥掉密钥。**这个主进程绝不 import Qt。**
- **Qt 后端**：主进程**就是** Qt 应用（`ui/qt_main/app_qt.run()` 起 QApplication + 托盘 +
  事件循环），QApplication、放大查看、差异窗口全在**同一进程**内建，不加载 Tk。

一个进程里绝不同时建 Tk 与 Qt 窗口（共享主线程 = GIL 致命错误）；Qt 后端中途失败时
`app.py:238-261` 会重启成纯 Tk 进程。

**约定**：

- 源码 CRLF；
- 控制台 GBK —— 跑脚本前 `export PYTHONIOENCODING=utf-8`；
- 打印别用 ✓ 之类符号（会 `UnicodeEncodeError`）；
- 中文是安装态零成本路径：中文下翻译层根本不装；新增文案只改 `utils/i18n.py`，
  拼接串走 `trf` / `trp` 模板；
- 目录结构、换机器时怎么装依赖（含 `_qt`），见仓库根 `AGENTS.md`；
- 新增配置键**必须同时出现在 `ui/main_window.py` 的 `save_config()` 里**，
  否则用户下次改任何设置都会把它抹掉（`save_config()` 是整体重建字典）。
- **Qt 侧还要登记写入范围**。`ui/qt_main/window.py` 的 `save_config()` 使用
  `core/config_schema.py` 的 `qt_write_plan()` 筛选控件值和内存值。
  `utils/config.py` 的 `save_raw_config()` 会保留写入范围以外的磁盘键。

---

## 二、已完成的工作（按主题）

### 浮标 `ui/net_float.py`（2292 行，改动最多）

- 独立置顶窗口 → **非置顶**，靠 `lift()` 压在主窗口之上；本程序有其它窗口
  （设置/历史/图表/对话框）时**不抬升**，让对话框盖住它
- 只在**本程序前台**时显示（`GetForegroundWindow` 比 pid），被别的程序覆盖即隐藏
- 显示延迟 **150ms**（对齐 Windows 显示动画）；关闭/托盘**立即**隐藏（16ms）；最小化保留 90ms 淡出
- 拖动：**定时器驱动**（8ms，`GetCursorPos` 现取光标），不依赖 `<B1-Motion>`；
  `SetCapture` + `GetAsyncKeyState` 兜底；几何缓存
- 收纳：贴边 8px 触发，缩成 22px 小标签，悬停展开；**溶解式**换形态（淡出→换尺寸→淡入）
- 提示特效：脉冲绿环（**预渲染 6 帧**循环）+ 窗口边缘**绿色光带 + 直线粒子**（可设置关闭）
- 绿色/红色主题随网络状态切换；`_park()` 挪到 -32000 代替 `withdraw`

### 「＋ 常用目录」弹窗 `ui/preset_menu.py`（2026-11）

其它文件页签的「＋ 常用目录」原先是原生 `tk.Menu`（没有圆角/悬停/分组，深色主题下是系统色）。
现在换成自绘卡片：分组、文件夹/文件图标（复用 `utils/file_icons`）、悬停整行高亮、
右侧「✓ 已在清单」徽章；点一下加进清单，**徽章当场更新、弹窗不关**，可以连着加好几样。

- 分组的唯一来源是 `core/extra_presets.preset_groups()`，Qt 侧以后也能直接用。
- 位置：贴着按钮下方；屏幕下方放不下就翻到按钮上方，再夹回屏幕内。
- 关闭：Esc / 点卡片外（grab 后越界坐标）/ 切到别的程序（前台 PID 判定）/ 主窗口销毁。
  关闭时把焦点还给主窗口——弹窗里 `focus_force()` 过，不还的话输入框看起来"点不了"。
- Win11 用 DWM 圆角（属性 33=2，无边框窗也能吃）；失败就是方角，不影响功能。

踩过的坑：

1. **分组键要和条目逐字一致**。文件夹条目带末尾 `/`（`shaderpacks/`），分组表里写成
   `"shaderpacks"` 就永远匹配不上，大半条目会全掉进「未分组」（截图一眼就能看出来）。
2. **`Text.get("1.0", END)` 永远以换行结尾**（最后那个是控件自带的不可见换行）。
   `_add_paths_to` 用 `cur.endswith("
")` 判"要不要补分隔换行"恒为真，于是从配置读进来
   （已被 strip）的清单在快捷添加时会粘成一行：`shaderpacks/schematics/`。必须用
   `get("1.0", "end-1c")`。
3. **列宽要固定**：名称列按最长条目量、徽章列固定宽，否则加完一项出现 ✓ 时说明文字
   会被挤短、整行跳一下。说明放不下用省略号截断（Tk 的 Label 不会自己省略，会硬切）。

### 延迟图表 `ui/mw_pages.py`（1850 行）

- Modrinth / CurseForge **两条线**，共用时间基准，PCHIP 插值，独立末端缓动
- 面积填充（`antialiased=False`，否则 28fps）、顶部横排图例、悬停同时显示两边
- x 轴**先填满再滚动**（`基准 = min(跨度, 窗口)`），窗口 120s
- 60fps blitting；窗口不在前台降到 30fps；拖动浮标时让路
- 图表窗口三态点击：关→开、开着在后面→提前、已在前→关（用 `WindowFromPoint` 判断，
  **不能用前台窗口**）

### 迁移完成通知

Qt 和 Tk 共用 `ui/migration_notice.py`。任务启动时记录模拟运行和静默设置，结束时再判断窗口是否收进托盘。
`silent_background` 控制进度、结果弹窗和系统通知。开启后，前台也发通知。关闭后，只有托盘状态下才发通知。
模拟运行的通知明确说明未改动游戏文件。Tk 的 `_notify_task_done` 接收完整标题，入口直接转发，避免给失败通知加上成功标记。
回归见 `tools/test_qt_main_parity.py` 和 `tools/test_tk_regressions.py`。

### 迁移历史

- 2026-12-19 的迁移预览与回滚保护由 Tk 和 Qt 共用。差异窗口批选只影响搜索命中行，
  应用时保留隐藏的已选源项。Forge / NeoForge 的版本占位符读取 JAR 主清单。
- `core/migration_plan.py` 在去重后确定新增、覆盖、保留、冲突和移走旧模组的列表。
  异加载器等冲突会跳过并记失败，其他项目仍可执行。实迁仅移走计划内的旧 JAR。
  两种预览的窗口明细最多显示 500 行，汇总和执行保留完整清单。
- `core/restore_plan.py` 在后台扫描选中范围，确认后由 `do_restore` 再核对文件和清单。
  勾选存档时，新增的其他世界原位保留。有迁移世界名时，已修改的其他世界也原位保留。
  被还原或移出 saves 的现有世界先改名到目标根下的 `.migrate_backup_recovery-*`，
  日志记录实际位置。找回时先关游戏，将所需世界文件夹用未占用的名字放回 saves。
  这些目录不会自动清理。没有世界名的旧记录会另存再还原同名世界。
  仅勾选「其它文件」不会还原其中的 saves 条目。空选择不执行。
- 回归用例见 `tools/test_migration_regressions.py`。大存档会在预览和执行前分别读取，
  仍需关游戏再操作。各目录分别还原，遇到中途 I/O 失败时先查看日志及保留目录。
  后续如果优化耗时，保留确认后的变化检查和失败恢复用例。

- `utils/history_store.py` 按文件名识别档案，按 epoch 和编号倒序展示与保留。
  上限 1~15（默认 10），原子写，文本日志截断 200k。内部编号冲突时禁止关联备份。
- `core/migrator.py` 收尾写档案，含日志、统计、清单、失败总数和前 100 条失败明细。
  模拟运行也存（标 `dry`）。实际迁移把相同编号写入目标的 `.migration_history.json`。
  指定编号回滚时，旧实例历史缺少 `record_id` 就只标记全局档案，不猜测对应关系。
  写档失败会在执行日志中警告。临时实例回归见 `tools/test_history_integrity.py`。
- `ui/mw_migration.py`（2020 行）：卡片列表（圆角、悬停、缓动滚动、只挪坐标不重建）、
  右侧详情（数据分级配色）、日志**按级别上色**（旧档案按图标推断）、**窗口内放大**
  （列表宽度动画）、同档案点击不重渲染

### 开始迁移按钮（3D 翻转）`ui/flip_button.py`（1724 行）

详细交接（任务来源、取舍、自测步骤）：`docs/HANDOFF-flip-button.md`

- 只换了「开始迁移」这一个按钮（`mw_pages.py:897` 把 `create_gradient_button` 换成
  `create_flip_button`）；其余 93 处调用仍是 `utils/helpers.py:2086` 的老工厂
- **视觉语言照抄 `特效2.py` 原型**（用户原话「我想要原特效文件一模一样的按钮，不要模仿
  本程序」）：近黑暗面竖直渐变 + 左侧 3px 竖条（`_ACCENT_W 3.0`，内缩 4/6，做成胶囊而
  不贴边）+ 1.2px 细描边（内缩 0.8）+ 悬停白色斜
  扫光 + 红背斜纹 / 底部进度条；没有副标题（原 38px 高放不下 SOLO QUEUE 那行，用户选的；
  后来三个按钮统一放大到 44px）
- 像素级对齐证据：关掉原型 hover（`fx.hover_amt=0`，注意 `_prepare` 默认给的是 1.0，
  直接 `--shot` 截出来的原型图**是悬停态**）后同一取样点 face_top (25,39,30) /
  face_bot (12,21,15) / 左竖条 (61,86,71)=`#3d5647`；我的按钮 (25,39,29) / (12,21,15) /
  (56,79,66)
- **真透视不是压扁**：四角 3D 旋转 → 相机透视 → `PIL Image.transform(PERSPECTIVE)` 贴面。
  实测宽度几乎不变（128~132px）、高度 38→2→38（当时按钮高 38，现在统一放大到 44），
  90° 时收成一条 2px 的 accent 亮线
- 三面语义：正面绿（🚀 开始迁移）/ 正面黄（🚀 模拟运行，`dry_run` 打开时）/ 背面红
  （⏳ 迁移中...）。禁用态是暗面 + 灰竖条 + 灰细描边（不是亮灰药丸）；翻转过程不切灰
  （否则前半程闪一下）；背面永不灰（否则「迁移中」只剩一块灰）
- 点下去翻红、跑完翻回；入口 `mw_migration.py:1431 _flip_start_btn` 用 getattr 兜底，
  按钮降级回老工厂时不报错
- 手感三档（设置 → 🎨 外观与启动）：干脆 340ms / 标准 460ms / 沉 720ms，`over` 分别
  1.20 / 0.85 / 0.45（`sink` 0.05 / 0.06 / 0.10，配置键 `start_btn_feel`）。
  **手感由独立配置键 `start_btn_feel` 决定，不再随「特效强度」变化**（94d865a 起从
  `fx` 里摘出来了，见第三节）；Tk 与 Qt 的 `PRESETS` 同值
- hover 不再是 `hover_pair` 提亮，而是原型的 `lerp(edge, edge_hot, hv)` 换面 + 扫光；
  淡入 90ms / 淡出 150ms，按 25 档量化（`_HV_LEVELS`，0 / 0.04 / … / 1.0；4 档时亮度只跳
  4 下，看着就是高亮帧数太低）
- 常驻动画由 `after(33ms)` 驱动（≤30fps），`_tick_wanted` 判定：只有 hover 未到位、
  扫光、背面斜纹/进度条在跑时才起表；离开 / 翻回 / 禁用都会停表（实测 idle false →
  hover true → leave false → 背面 true → 正面 false → 禁用 false，不空转）；
  hover tick 0.31ms、背面 tick 0.49ms
- 帧表在构造后 idle 预热并缓存；单帧重绘实测 avg 0.7ms / p95 1.0ms（240Hz 预算 4.1ms），
  冷帧最大 3.56ms
- 它踩过的坑：① tkinter 保留 `self._w`（控件路径名），存宽度会被 `Canvas.__init__`
  覆盖成字符串 → 一律用 `_cw/_ch`；② PIL 里 `msyhbd.ttc` 把 🚀 画成豆腐块、
  `seguiemj.ttf` 没有 CJK → 静止帧的文字交给 Tk text item（自带字体回退），
  只有翻转中间帧才把文字烤进 PIL；③ Tk 的 `PhotoImage` 不混合半透明像素，
  每帧都必须贴到不透明底色上；④ `Image.transform(PERSPECTIVE)` 要的是「输出→输入」
  系数；⑤ ease-out-back 取整会跳过 0.5，必须把最接近 0.5 的帧钉成 0.5 才有那条亮线；
  ⑥ 扫光半宽必须按比例取 `110/420=0.2619`（照抄绝对 110px 会把 110 宽的按钮整面刷白）；
  ⑦ 圆角取 8（原型的 12 是 96px 高上的值，按钮族既定值是 8）
- 有意偏离原型的取舍：标题字号按高度自适应 `round(h*0.42)` 夹 11–24（主界面 `btn_h=44`
  → 约 18px；原型 30/96≈0.31，折算到 38px 只有 12px 太瘦）；
  圆角 8；无副标题；保留 emoji
### 其它

- **贴着窗口边的自绘特效要让出圆角**：Win11 的窗口圆角在 DWM 那层是 8 物理像素，我们自己画的发光带/描边是方的，正好铺到边上就会在圆角处戳出去一截（桌面上看是一小段亮边"飞出"窗口轮廓）。做法：沿边方向两头各缩 `圆角半径`，并做同样的淡出收口——`ui/net_float.py` 的 `_EdgeGlow._place()` / `_fade_ends()`、`ui/qt_main/net_float.py` 的 `_corner_r()` 与 `paintEvent` 里的两段渐变都是这个思路。
- **窗口尺寸一律走 `utils/dpi.window_geometry()`**：它按 Windows 的**工作区**（扣掉任务栏）夹一遍，
  不再用 `winfo_screenheight()`（含任务栏）。主窗启动后再挂一个 `ensure_on_screen()`
  （`after(150)`）兜底，防止布局撑高或用户把窗口拖到任务栏下面。窗口底边压住任务栏时，
  窗口自己那圈亮边就会"盖在任务栏上"（用户截图报过）。


- 整合包更新警告条（复制 AI 提示词 / ⚠ 按钮关闭）
- 快捷链接加 MC百科、PCL
- 空清单时「扫描差异 / 放大查看」置灰（`btn.state("normal"/"disabled")`）
- 点空白只失焦，不再关「主界面编辑」开关
- 删除整机流量统计（psutil），打包脚本去掉 `--hidden-import psutil`
- CPU：迷你图 20fps→4fps，空闲 7.8%→4.3%
- 从模组详情发起联网搜索时，Tk 和 Qt 都在后台调用 `core/mod_identify.search_projects`。
  默认搜索词对应一个本地 JAR。Modrinth 用 SHA-512 核对发布文件，CurseForge 直连用单个
  MurmurHash2 指纹。中转通过 GET 探测 `/fingerprints/432`，仅在声明支持时发送一个指纹。
  还须在本地核对大小、项目归属和原始 SHA-1，单靠指纹不标为精确匹配。旧中转通过文字候选的
  `latestFiles` 或最可信项目的一页文件列表核对。凭据或限流错误会停止该平台的补查。
  不上传 JAR 和路径。手动改词后只查关键词。无结果时保留用户筛选，已核实的本地文件身份独立于最新构建筛选。
  本地摘要按路径、设备、文件标识、大小、修改时间与是否计算指纹保留最近 32 个结果。
  中转部署、配置优先级和构建清理见 [开发说明](DEVELOPMENT.md#curseforge-连接和构建)。
  可选扩展 `murmurhash2` 加速不超过 64 MiB 的文件。缺少扩展或更大的文件使用分块实现。
- `core/scanner.get_full_mod_metadata` 用于展示。同一 ID 的 Fabric 与 Forge 声明版本不一致时，
  保留两份声明。仅当主清单的 Implementation-Version 佐证 Forge 版本时优先展示它。
  迁移和差异比对仍使用 `get_mod_metadata`。离线回归用 `python tools/run_all.py mod_identify`。
- 联网搜索卡片图标：Modrinth 用命中里的 `icon_url`、CurseForge 用 `logo.thumbnailUrl`，
  结果落地后每条各起一个 `QThreadPool` 任务下载（一屏最多 24 个），按 URL 的 sha1
  缓存在 `~/.minecraft_migrate_icons/`（和配置同目录，删掉即清缓存），第二次搜索 0 请求。
  失败/没地址就退回卡片上那个字母方块；图标带批次号 `_search_gen`，换关键词后旧批次
  回来也不会贴到新结果上
- 执行日志右侧总览条（`ui/log_overview.py`）：把整份日志压成 12px 竖条，ERROR/WARNING/
  SUCCESS/SIMULATE 各留一个色点，中间实色框是当前可见段。INFO 不画（占绝大多数，画满
  就是一条灰带，反而看不出异常）。主题切换调 `set_theme()`。几条容易再踩的约定：
  - **色点按像素定位，不按行号**：`Text.count(..., "ypixels")` 取每行的像素位置、除以
    整份日志的总像素高，和滚动条、可见区框是同一个标尺。日志里有折行的长行，按行号摆
    的话色点和跳过去看到的内容对不上（量过：7 个红点点下去 0 个能看到那条错误）
  - **点色点用 `yview("行号.0")` 跳，不用 `yview_moveto(比例)`**：折行高度是 Tk 后台慢慢
    量的，比例在头一两秒里是估的，按比例跳会落偏；点在空白处才用比例并让可见区居中
  - **点在可见区框上只"抓住"不跳**，随后拖动框跟着走；例外是点的是色点、而那行当前
    看不见（框被撑成最小 12px 时会盖住旁边的色点）
  - **`_total_px()` 不加 `update`**：加了会同步算完全部折行，窗口改宽度时要卡几百毫秒
    到两秒。不加的话数字在一两秒内收敛，签名里带着它，变了自然重画
  - **重绘签名含四种 tag 的首尾范围**：日志满 5000 行后头部被截、尾部追加，行数和总高
    都不变，但每个标记的行号整体前移，只看行数的签名会让色点停在旧位置
  - 创建时必须传 `height=1`（见 `mw_pages.py`）：Canvas 默认请求 7cm，会把并排的日志框
    撑高、把清单挤小。别改类里的默认值，`tools/test_log_overview.py` 先 pack 文本框
  - **滑块靠滚动回调同步，不靠轮询追**：`LiveLogView._scrolled`（Tk 的 yscrollcommand）会
    通知 `add_scroll_listener` 登记的订阅者，总览条 `sync_box()`、缩略图 `sync_slider()` 当场挪滑块。
    以前只有 250 ms（总览条）/ 50 ms（缩略图）一次的轮询，而平滑滚动一帧 ~7 ms，滑块一次滚动只
    更新 1~3 次、滞后 120~190 ms，肉眼就是"一顿一顿"。现在文本每变一次滑块同帧跟着变（延迟 0）。
    订阅者抛异常会被吞掉，不能拖垮日志滚动。轮询留着当兜底（内容变了、窗口改尺寸）
  - **全量重绘与只挪滑块要分开**：总览条签名拆成 `_body_sig`（行数/总高/tag 范围/尺寸）和 yview。
    body 没变 = 只可能是滚动 → `_move_box` 只改 3 个 canvas 项（矩形 + 上下两条线）的坐标，
    不 `delete("all")`。全量约 2.25 ms（占滚动一帧三成），只挪滑块约 0.01 ms
  - **`tag_ranges` 会把相邻的同 tag 文字合并成一对**：连着 12 行 ERROR 只返回 1 对
    （`61.0 → 73.0`），只取起点的话一整段连续报错在条上只剩 1 个点。`marks_of()` 按
    起止行号展开（终点在行首 `x.0` 表示那行不在范围里）。这个函数缩略图也在用
  - 探针：`_dctest/probe_overview_click.py`（点每个红点能不能看到）、
    `probe_overview_stale.py`（满额后色点是否更新）、`probe_scroll_sync.py main|big`（滚轮平滑滚动时
    滑块比文本滞后多少）、`probe_redraw_cost.py`（单次重绘各步耗时）
- **emoji 的字体回退要在空闲时预热**（`ui/virtual_table.py: prewarm_emoji_font`，`ui/main_window.py`
  启动后调用）：Tk 第一次用某个字体**量或画**某个 emoji 时要现场初始化回退 —— 粗体 12 号实测
  **第一个 emoji 273 ms，之后每个不同字符还要 5~16 ms**，同一字符量第二次只要 0.13 ms。
  放大查看的表头 7 个标题各带一个 emoji，主界面按钮也全是 emoji 开头，"首次点开窗口"因此要
  多等两三百毫秒。做法：每批 8 个字符、间隔 120 ms 在空闲时跑，约 1~2 秒摊完。
- **含 emoji 的文字不要交给 Tk 量**：`utils/helpers.emoji_and_text_width` 把 emoji 按
  **字号 × 1.88** 估（8~14 号实测 1.78~1.91，估大是安全侧：截断只会多留余量），只让 Tk 量
  普通文字。"emoji + 空格 + 中文"拆分估算与直接实量逐字号验过、完全相等。
  `_btn_text_width`、按钮 `draw_content`、表格 `_fit` 都已切过去 —— `_fit` 的二分查找会对每个
  候选串量一遍，切之前一次开窗光量字就 107 ms。
  效果：首次打开放大查看 340 → 179 ms，关掉再开 89 → 70 ms。
  探针：`_dctest/probe_bigview_after.py`（模拟真实启动后首次打开）、`probe_bigview_cprofile.py`
- **卡片视图的图标在后台线程解码**（`ui/card_list.py`）：`icon_provider` 会 `Image.open()`
  + `convert()` + `thumbnail()`，真实尺寸图标实测中位 3.5 ms、最坏 10 ms，滚进一屏 12 张就是
  41 ms ≈ 6 帧 —— 以前全在 `_paint_row` 里同步做，每滚进一行就卡一下。现在 `_icon_photo`
  只把解码排进 `_icon_jobs`、当场返回兜底图（**必须给图不能给 None**：图标宽度决定文字起点，
  给 None 会让文字左移、图标回填时整行再跳一下），后台线程产出 PIL 图，主线程 16 ms 的
  `_icon_poll` 转成 `PhotoImage`（`ImageTk.PhotoImage` 只能在主线程建）并回填仍可见的那几行。
  `destroy()` 会置 `_icon_stop`、取消轮询。`_icon_state()` 按需补全这些容器，所以
  `object.__new__(ModCardList)` 造出来的壳对象也能调 `_icon_photo`（老测试就是这么用的）。
  探针：`_dctest/probe_icon_real.py`（单张图标加载成本）、`probe_icon_backfill.py`（回填）、
  `probe_cards_final.py`（真实滚轮下的帧间隔）
- **锁定时仍要看得清状态的开关**（`SwitchRow(..., keep_state_when_disabled=True)`）：底部的
  「模拟运行」「覆盖已存在的模组」在迁移 / 倒计时期间会被锁住，以前整条变灰 —— 两个开关连同
  它们的开/关位置一起变灰，用户就看不出"这次到底是不是模拟运行、覆盖开没开"。现在这两个开关
  禁用后颜色不变（开着仍是 `switch_on` 蓝、关着仍是灰、标题也不再转 muted），只是点不动。
  ⚠ **别把这个开关开成默认**：别的禁用开关（比如被放大查看/差异窗口锁住的「主界面编辑」）
  那种灰本身就是在说"这项现在不让你改、原因看说明文字"，改成不变色反而失去提示。
- 主界面细节四条（`tools/test_tk_polish.py`）：
  - **存档名默认值**：`新的世界`（Minecraft 自己新建世界的默认名，和输入框旁的示例一致），
    走 `i18n.tr`，英文是 `New World`。只在配置里没有 `world` 键时才用，老用户填过的名字不受影响。
    Qt 版 `qt_main/window.py` 里还是旧的「老子的世界」，归 Qt 重构处理，这里没动
  - **底栏网络状态**：字号 9 → 10 加粗；颜色不再写死 `#81c784 / #e65100 / #c62828`
    （浅色下绿字对白底只有 2.0、深色下红字对 #2e2e2e 只有 2.4），改取主题的
    `log_success_fg / log_warning_fg / log_error_fg`。它 `_keep_fg`，通用主题遍历不替它换色，
    所以 `mw_theme.py` 里切主题时要显式调一次 `_刷新网络状态文字()`
  - **禁用的渐变按钮**（`utils/helpers.py` 的 `_tone / _disabled_face / _disabled_fg`）：
    原来是写死的亮灰渐变 `#9e9e9e→#bdbdbd` + 白字，深色下是整屏最亮的块之一、字对面只有 1.9~2.7，
    和一排彩色按钮"断成两截"。现在按**按钮所在容器的底色**算：深底往白混、浅底往黑混
    （面 0.14、字 0.68，字对面 ≥ 4.5，面对底 ≤ 1.6），单色不渐变。`set_corner_bg` 里会在禁用
    状态下重出，所以切主题能跟着变。测试读的是按钮**实际渲染的面像素**（`image get`），不是
    只验公式——只验公式时撤掉修复测试也照过
  - **浅色主题对比度**：`muted_fg #808080 → #6b6b6b`（对 #f0f0f0 3.47→4.68，对白 3.95→5.33），
    `warning_fg #ff0000 → #a31515`（顶部红色警告条，对粉底 2.81→5.52）。巡检脚本
    `_dctest/probe_audit.py [light|dark]` 会遍历可见控件量对比度；渐变按钮的白字（蓝 2.65 /
    绿 2.36 / 开始迁移 1.67）仍不达标，那是配色本身的问题，见下一条
- 执行日志里**普通信息（INFO）行的细分上色**（`ui/log_kinds.py`）：一次迁移要写几百行 INFO，
  以前全是同一种灰，分不出"到哪一步了""是在报数还是在说明"。现在显示时给 INFO 行再叠一个
  子类标签：阶段（`【复制阶段】`/开始自检/倒计时/迁移结束，青色加粗）、统计（📦📊，紫）、
  提示（ℹ️/重复模组处理说明，沙黄）、操作反馈（📍🔗🗂…，粉）、通过（✅☑，成功绿）。约定：
  - **级别不动，只叠标签**：INFO 标签原样保留（红底、定位错误、总览条/缩略图、历史记录、
    日志文件都只认级别），子类标签 `INFO_PHASE/STAT/NOTE/ACTION/OK` 叠在后面；标签表里排在
    INFO 之后，Tk 里后定义的优先，前景色盖过灰。分类在 `LiveLogView.refresh` 里一次插入时做
  - **只看行内容，中英文两套都认**：日志进 `log()` 时已过 `i18n.tr`，英文模式看到的是英文。
    认不出来就保持灰（漏判 = 没上色，不会染错）；`[模拟]` 行本来是 SIMULATE 级别，不归这里。
    `log()` 的多行消息会被 `SessionLog` 拆成多行，**续行没有图标，认不出来，保持灰**，这是已知取舍
  - **颜色在 `utils/theme.py` 的 `log_phase_fg / log_stat_fg / log_note_fg / log_action_fg`**，
    深浅各一套。选色用的是感知色差 ΔE（CIE Lab），不是肉眼：第一版提示色用青灰 `#9fb4bd`，
    离 INFO 灰只有 ΔE≈11，截图里看就是灰的；换成沙黄后 ≥ 35。**新加颜色要同时过两关：
    对比度 ≥ 4.5（WCAG AA），和灰/其它级别色的 ΔE ≥ 20**，`test_log_kinds.py` 里有断言
  - 主题切换走 `_configure_log_colors`（主日志、放大窗口都会调到），已在真实切换入口验证
  - 加新规则改 `log_kinds.py` 的 `_ICON / _PHASE / _STAT / _NOTE`，再往
    `tools/test_log_kinds.py` 的 `CASES`（该染的）或 `PLAIN`（不该染的，比如文件名里带
    Starting / scanning 的）加一行。探针 `_dctest/probe_kinds.py [dark|light] 出图名`
- 日志放大查看右侧缩略图（`ui/log_minimap.py`，VS Code minimap 那种）：把日志**按原样
  缩小**画出来，每行一排小色块（一个词一块，宽度 = 字符格数，宽字符算 2 格），
  ERROR/WARNING/SUCCESS/SIMULATE 行按日志配色上色、ERROR 行再垫淡红底，INFO 压成灰。
  和主界面那根窄总览条分工不同：窄条看"哪儿有错"，缩略图看"这一段长什么样"。约定：
  - **PIL 画一张图再整张贴到 Canvas**，不用几千个 Canvas 矩形：一屏几百行、两三千个色块，
    强制重绘 1.5 ms，没变化时轮询 0.02 ms/次（50 ms 一次）。底图按"行数/偏移/尺寸/首末行/
    tag 签名/主题代数"缓存，滑块只在底图副本上叠半透明层，滚动时不重画底图
  - **一页放不下时缩略图自己跟着滚**（和 VS Code 一样）：每行 3px，5000 行 = 15000px，
    缩略图只显示其中一段；偏移 = `(视口首行-1)/(总行数-视口行数) × (内容高-控件高)`，
    这样滑块始终在可见范围内、拖到头刚好是第 1 行/末行。**取视口用 `index("@0,0")` 和
    `index("@0,高")` 的行号**，不用 yview 比例（折行高度没量完时比例是估的）
  - **点一下 = 把那一行放到视口中间**（`goto_line`，和总览条共用，走 `yview("行.0")`）；
    按在滑块上只抓不跳、拖动时滑块跟着走；**滚轮转给 `LiveLogView._wheel_event`**，
    走它自己的平滑滚动和"回到底部"逻辑；改视口前先调 `on_before`（= `scroller.stop`），
    否则平滑滚动的余量会把刚跳过去的位置又拖走
  - **滑块是单独一个图像项**（`_sl_id`，一张和滑块等大的半透明小图盖在底图上，已验证 Tk canvas
    会混合 RGBA）：滚动时只改它的 y 坐标（0.19 ms/次），高度/悬停状态/主题没变就复用同一张小图。
    以前每次滚动都把整张底图 `copy()`、叠上滑块、再整张 `paste` 回去。底图（逐行色块）只在缩略图
    自己的偏移变了才重画——视口首行每变一行偏移就变，所以滚动跨行时底图仍会重画（约 1.2 ms，已够快）
  - **同样要传 `height=1`**（Canvas 默认请求 7cm）；放大日志窗口里是缩略图先 `pack(side=right)`、
    文本框再占剩下的，建不出缩略图（缺 Pillow）就把那一列让出来，日志照常用
  - 主题切换：`mw_theme.py` 里"同步执行日志放大查看窗口"那段会调 `set_theme()`；
    颜色全部来自主题的 `log_bg / log_fg / log_*_fg`，深浅两套都看过
  - 探针：`_dctest/probe_minimap.py [dark|light] 出图名 行数`（截图）、
    `probe_minimap_act.py`（5000 行满额日志上的点击/拖动/滚轮/追加）。`ImageGrab` 抓的是
    屏幕像素，探针里要先把窗口 `-topmost` 再等一会儿，否则抓到别的窗口的内容

### 崩溃诊断（Qt 独有，2026-11 接进界面）

内核在 `core/crash_analyser/`（15 个 `.py`、3,328 行）：读实例的 `logs/`、`crash-reports/`、
`hs_err_pid*.log` 和 `mods/` 元数据，按版本兼容层解析，再跑规则引擎得出 findings；
`snapshots.py` 每次诊断往 `Path(CONFIG_FILE).parent / "crash_snapshots"` 写一份 mod 快照
（第一次没有旧快照 → 差分为空，这是设计，不是 bug）。

界面在 `ui/qt_main/crash_page.py`（805 行）：`CrashWindow`（非模态、单例）+ `CrashWorker`
（`QObject` 放进 `QThread`，线程**不挂窗口**、登记在模块级 `_LIVE_THREADS`，所以分析途中
关窗不会 abort 进程）+ `make_crash_link`。

- 两个入口：顶栏 🩺 崩溃诊断（`window.py:1212` → `_open_crash_diag`，定义在 `window.py:1034`）；
  源路径卡第二行「诊断这个实例的崩溃 ›」（`window.py:1284-1287`，工厂 `crash_page.py:187`）。
- 规则命中后的动作按钮还没有落点：`ACTION_HANDLERS = {}`（`crash_page.py:57`）。
- Tk 版**没有**这个入口。
- 细节见 `docs/CRASH_ANALYSER_INTEGRATION.md`；回归 `tools/test_crash_*.py` 与
  `tools/test_qt_crash_page.py`。

### `core/mca` 与 Qt 区块管理（2026-12-16）

- Qt 主窗口顶栏「⛏ 区块管理」打开 `ui/qt_main/chunk_page.py`。核心层负责读写、选区、过滤、
  地图、删除、导出和偏移导入。使用时需要 `nbtlib`、`numpy`，LZ4Block 编解码需要 `lz4`。
- `ops.py` 按目标区域准备写入。默认导入时目标任一同坐标数据已存在就整块跳过。
  允许覆盖时源中缺少的实体或 POI 沿用目标数据。预览不改缓存，遇到目标容器坏槽时跳过相应区域。
- `backup.py` 在开启备份后复制将被改写的旧区域文件和全部外置引用，回读检查后才开始写盘。
  保存中途失败会停止后续写入，跨文件没有自动回滚。手动恢复见 [MCA 模块说明第 7 节](MCA_MODULE.md#7-备份与手动恢复)。
- `relocate.py` 处理常见原版坐标与整节 Y 偏移。实体 UUID 保留，高度范围按源数据推算。
  新旧调色板和地图缓存变更见 [Qt 交接第 20 节](HANDOFF-qt-main.md#20-区块管理与存档写入2026-12-16)。
- 回归运行 `python tools/run_all.py mca` 与 `python tools/run_all.py qt_chunk_page`。
  下一步在离线世界副本检查跨维度高度、重复实体标识和恢复后的游戏载入。

### Qt 主界面 2026-11~12 新增的模块

| 模块 | 行数 | 做什么 |
|---|---|---|
| `backdrop.py` | 587 | 主窗口背景图：cover 铺满 + 暗纱 + 取景偏移（`main_bg_image` / `main_bg_offset`）+ `_GlassLayer` 圆角半透明底，详见 `HANDOFF-qt-main.md` §17 |
| `boot_splash.py` | 58 | 启动闪屏时序 `start` / `finish`；正式入口 `app_qt.run` 与预览入口 `python -m ui.qt_main` 共用，真正的闪屏进程是 `ui/splash_qt.py` |
| `list_progress.py` | 401 | 清单文本框下面的液态滚动进度条（Tk `LiquidProgress` 的 Qt 版） |
| `preset_menu.py` | 779 | Qt 版「＋ 常用目录 ▾」分组卡片弹窗，对齐 `ui/preset_menu.py` |
| `rounded_edit.py` | 140 | 按物理像素自绘的圆角单行输入框 `RoundedLineEdit`（见文末 2026-12-05 交接） |
| `settings_bg.py` | 265 | 设置窗静态玻璃极光背景（缓存渐变、细网格与固定装饰线） |

---

## 三、新增配置键

`history_limit` · `pack_warning_collapsed` · `float_edge_fx` · `start_btn_feel` ·
`scroll_speed` · `start_countdown` · `list_tab` · `toast_on` ·
`net_float_on` / `_x` / `_y` / `_size` / `_shadow` / `_dock` · `fx_level` · `ui_gpu` · `main_bg_image` · `main_bg_offset`

`ui_gpu` 可取 `auto`、`on`、`off`，缺失或无效时按 `auto` 处理。它同时属于
`TK_SAVE_KEYS` 和 `QT_MEMORY_KEYS`，不影响 `fx_level` 或主界面后端选择。

其中四个是 2026-11 之后加的：`scroll_speed` 是滚轮五档（1~5，默认 3 = 原速）、
`start_countdown` 是开始前倒计时秒数（1~10）、`list_tab` 是上次停在三份清单的哪一页
（0/1/2）、`toast_on` 是右下角吐司总开关（缺省开）。

`fx_level`（off / light / standard / full）是历史特效偏好。2026-12-16 已从 Tk 和 Qt 设置页移除「特效强度」控件。
启动动画、浮标贴边粒子、消息卡片（吐司）动画继续读取原偏好。派生值仍然写回
`splash` / `float_edge_fx` 两个老键，所以**老配置不动、老代码不用改**；
**按钮翻面手感不在其中**（94d865a 起独立成 `start_btn_feel`，见第二节）。
`utils/fx.py` 是唯一真理表（`PRESETS`），Qt 与 Tk 共用。注意读配置要走
`fx.from_config(cfg)`（没有 `fx_level` 时原样返回），否则手改过的档位不会生效

`main_bg_image` 是 Qt 主窗口的图片、动图或视频路径。留空时使用主题底色和顶栏风景。
**Tk 侧只画内置风景**，在 `ui/main_window.py` 的 `save_config()` 里原样带走这个路径。它若不在那份全量列表里，
用户下一次在 Tk 界面改任何设置都会把这个键抹掉。Qt 侧写它时要同时改 `win.config` 快照（合并保存，见
`docs/HANDOFF-qt-main.md` §11.1 / §17）。
`main_bg_offset` 是背景图的取景位置 `[水平, 垂直]`，各 -100~100 的百分比，0 = 居中；
同样由 Tk 侧原样带走，Qt 侧同样要同步 `win.config`。

---

## 四、踩坑记录（务必保留）

### 浮标的八条命

1. **创建时 `withdraw()` 会让 `UpdateLayeredWindow` 永久失败** → 窗口只剩方块底色。
   隐藏必须用 `_park()`（挪到 -32000）。
2. `transient()` 会把窗口变成子窗口（被裁剪、坐标变客户区相对）。
3. 拖动期间 **Enter/Leave 与提示变化绝不能重画图标**（6 倍超采样一次 20~30ms，就是"掉帧"）。
4. `wm_frame()` 在窗口隐藏时返回子窗口 → 用 `_real_hwnd()` 向上找。
5. `-topmost` 会压住别的程序 → 已去掉。
6. **贴边悬停的展开/收缩不能用 `<Enter>`/`<Leave>` 判断**，只能用 `GetCursorPos` 轮询。
   展开会让窗口变大（右贴边时向左长），Windows 在几何变化时会**再判一次 `<Leave>`** —— 假离开。
   两头都会出事：信它 → 展开/收缩来回抖（光标**完全静止**时 2.2 秒里换了 5 次形态、发起 2 次
   收缩，看着就是不停闪）；丢它 → 假事件被吃掉后，真的移开也不再有新事件，展开态永远收不回去。
   原来靠 180ms 延迟只是把循环拖慢，没根治。现在的做法：`_hover_update()` 只按真实光标位置
   判定（`_cursor_inside()` = `GetCursorPos` + 窗口矩形；`_on_leave` 里光标还在就忽略，
   `_collapse_now` 里再确认一次），再加 `_poll_hover()` 每 120ms 自驱巡一次（实测人造卡死态
   600ms 内自愈）。修完：静止 2.2 秒 0 次换形态；真实进出每次只换 1 次（进/出/进 = 3 次）。
7. **`_blit` 里 ULW 的 `SourceConstantAlpha` 必须用 `self._alpha`**。曾经写死 255，
   于是 `_fade_to()` 只改 `_alpha` 却合成不出任何变化 —— 实测同一窗口
   alpha=255 / 0 / 128 的截屏像素**完全一致**，也就是说"溶解式换形态"一直是硬切，
   贴边收纳时看着就是闪一下。判断这类问题别读代码猜，**截屏比对**一次就定案。
   同文件的 `_EdgeGlow._blit` 不能当参照：它的 `_alpha` 是 0~1，写 `int(self._alpha)`
   再当 0~255 用，整条光带只剩 1/255 的不透明度 —— 实测开关提词前后屏幕像素差最大 1，
   肉眼完全看不见（2026-11 修：常量固定 255，淡入淡出只走逐像素 alpha）。
   另外淡入淡出必须按真实时间 + 跟随刷新率排帧（`after(16)` + 固定帧数在真 mainloop 里
   一半的帧会滑到 31ms，45ms 的淡出只剩 2~3 帧还不均匀）。
8. **换形态必须交叉溶解，不能"淡出→换尺寸→淡入"**。后者会让浮标先彻底透明 45ms 再淡回来，
   就是"闪一下"。现在 `_redraw_faded()` 把两边的图按贴边锚点对到同一画布、逐帧 `Image.blend`，
   过渡期临时用较大窗口，结束落到目标尺寸（实测上传帧的最小内容不透明度 79，无空帧）。
   ⚠ 入口时 `_peek` 已经是**新**值，渲染旧图要临时翻回去；落定那一步**别**再翻一次（翻了会停在原地）。

### 浮标 2026-11 这一轮修了什么（`ui/net_float.py`）

1. **退出程序会把 `net_float_on` 写成 False** —— `close()` 一律 `on_close(self, True)`，
   而 `app.py` 退出时会显式 `浮.close()`，于是每次正常退出开关都被落盘成关，
   下次启动浮标不出现（用户报"开关记不住"）。现在 `close(退出=True)` 传 `closed=False`：
   位置照记，开关不动。**以后再加关闭入口，先想清楚是"用户关的"还是"程序要退"。**
2. **贴边光带几乎不可见**（ULW 常量 alpha 见上一条）。
3. **延迟数字一变就整张重画**：6 倍超采样 + 阴影高斯模糊 + LANCZOS，实测 70px 10ms、
   120px 26~30ms，每 5 秒卡一下主线程。现在拆成"底图（按状态缓存）+ 叠数字"，约 1ms。
   底图的缓存键要带：尺寸、悬停、阴影、`bg`、通断、提示态 —— 少一个就会画旧图。
4. **`_hide()` 之后没人重启 `_poll_hover`**：副窗（主窗口失焦/最小化）藏一次再出来，
   贴边浮标会卡在展开的 70px 圆上，鼠标也唤不醒。`_show()` 里现在补一次
   `_hover_update()` + `_ensure_hover_poll()`。
5. **`close()` 漏收定时器/句柄**：`_morph_job`、`_hover_job`、拖动计时器、`_warm_job`
   都没取消；`anim.hold()` 占的 1ms 定时器精度没还；`timeBeginPeriod(1)` 没还；
   GDI 位图（DIB）没释放；主窗口上的 6 个事件没解绑（`<Destroy>` 还被绑了两次）。
6. **`_EdgeGlow.destroy()` 在淡出途中只是"请求隐藏"**：随后的 `win.destroy()` 之后，
   16ms 的 `_tick` 链还在死窗口上画约 160ms。现在直接停链并释放 DIB。
7. **`_state()` 里的"新鲜"阈值是 0.15 秒**，以前写成 `<= 150`（150 秒）—— 探针停了以后
   浮标会继续显示旧值。

第二批（同一轮独立审查发现的，都已修）：

8. **主窗口最大化时浮标永久消失** —— Tk 在 Windows 上最大化 `state()` 返回 `"zoomed"`，
   而 `_root_should_show()` 只认 `"normal"`。现在按"不是 iconic/withdrawn"判定。
   **凡是拿 `root.state()` 做显示判断的地方都要想到这条**（Win11 贴靠同理）。
9. **关掉"贴边收纳"后仍会吸附** —— `_detect_edge()` 不看 `dock_enabled`，拖到边上松手
   照样吸附并钉住 `_docked`，之后浮标既不刷新数字也不响应悬停。现在直接返回 None。
10. **点击被判成拖动，曲线图打不开** —— 原来按 8ms 轮询的**单帧**位移（>1px）判"动过"，
    手抖 2px 就成拖动。现在记下按下点，按累计距离 >4 设计像素才算拖。
11. **收纳成小标签后不刷新** —— `_tick` 里整体跳过了 `_tick_redraw`，断网了胶囊还是绿的。
    底图有缓存，状态没变时只比一下键，不用怕费时。
12. **吐司 / 边缘光带被当成"别的窗口"** —— `_has_other_window()` 把每个 Toplevel 都算进去，
    光带一亮或弹一个吐司，浮标就整段时间不再抬升（看起来"时有时无"）。
    overrideredirect 的浮层一律跳过。
13. **Qt 大视图在前台时浮标藏起来** —— `_app_is_foreground()` 只比 PID，而 Qt 窗口跑在
    `ui/qt_host.py` 的子进程里。现在父进程是本进程的子进程也算"我们的窗口"。
14. **事件解绑是死代码** —— Tk 的 `unbind(seq, funcid)` 只认 `bind()` 返回的 funcid，
    传绑定方法在 3.12 直接 TypeError（被 except 吞掉）。`_bind()` 现在把 funcid 记进
    `_root_binds`，`close()` 按 id 解绑。
15. **1ms 定时器精度两条动画共用一份** —— `_fade_to` 先结束会把交叉溶解还占着的精度一起
    还掉，剩下半段溶解掉回 15.6ms 粒度。现在按 `"fade"` / `"morph"` 各占一份（`_hold_hr`）。
16. **形态图缓存键不含通断** —— 绿/红是烤进图里的，断网后再换形态会拿旧颜色的图。
17. **提示脉冲帧别一次全渲染** —— 6 张 × 3 倍超采样同步渲染要 11~18ms，正好在拖动链
    （after(8)）中间。现在先给 2 帧，提示期间每 60ms 补一张。
18. **复位位置要清 `_peek` / `_hint`** —— 否则展开态下复位，下次贴边的溶解方向会反着播。
19. 吐司文案改「单击看曲线，按住拖动换位置」（原来写"双击"，照做会打开又立刻关掉）。
    `utils/i18n.py` 里旧键**保留**着：Qt 侧还在用旧文案，删了它的英文模式会退回中文。

### 迁移锁屏 —— **已整体移除（2026-10-31）**

`ui/mw_lock.py` 现在只有 182 行，文件头（`ui/mw_lock.py:2-13`）原文写明：锁屏遮罩已经整体删掉了，
用户当时的原话是「锁屏这个选择不要了，这样好得很」；遮罩在真复制时反而把主线程压出卡顿，
所以确认"按钮全禁用 + 进度窗口 + 执行日志"就够了。现在**没有开关、没有遮罩代码**。

- 留下的三个入口是空壳：`_lock_main_window`（:25）/ `_finish_migration_lock`（:29）/
  `_unlock_main_window`（:37）；`class LockMixin`（:21）仍被 `ui/main_window.py:28` import。
- 真正还在干活的只有两个：`_refresh_busy_state`（:110，按钮置灰/恢复，含标签栏锁与「开始迁移」inert）
  与 `_set_edit_lock`（:58，路径框/存档名/开关/清单只读）。
- 下面这几条是**已删除实现的存档记录**，只用来解释历史，别照着改现在的代码。

### （存档）流动边框那套实现

- 流动边框用**定长渐变瓦片首尾相接 + 每帧整体平移**（十几次 `canvas.move`），
  不要逐帧改每个格子的颜色（上百次 `itemconfigure`）。瓦片定长 240px，
  窗口缩放只增减瓦片、不重渲图。
- **入场动画试过 8 版全部翻车，结论是别做**：逐字浮现依赖 `after` 准时，而真实迁移时
  主线程忙于刷日志，`after` 被大幅延后（标题一直停在"正"）；盖层类（半透明描边/扫光）
  更糟 —— Tk 画布不支持真透明，直接盖住内容。现在锁屏**直接完整出现**，动感交给流动边
  （入场先快后慢，见 `_flow_boost`），它不依赖 `after` 准时，也从不遮内容。
- **完成态的按键绑定必须延迟注册**（`after(260, ...)`）：迁移期间用户在遮罩上敲的键
  没有绑定去处理，会积压在 tkinter 事件队列里；绑定一注册，旧按键立刻被投递，锁屏在完成的
  瞬间就被收掉（用户报过"还没完成时按键 → 完成时立即退出"）。
- **键鼠是两套语义**（用户明确要求）：鼠标/滚轮**任何时候都不响应**（迁移中吃掉；完成态也吃掉 ——
  不让它选中、滚动，更不会凭一次点击收掉锁屏）；键盘只在迁移期间吃掉，完成态放行给
  root 上的"按任意键关闭"。所以完成态 `root.bind` 只挂 `<Key>`，解绑时也只摘它。
  `_吞鼠标` 恒返回 break，`_吞键` 看 `_lock_done` 决定放行还是吃掉。
- **流动边的速度必须按 dt 算**（原来"每帧固定 3px"）。帧率从 33 提到 111 之后，如果还按帧走
  会快 3 倍多；现在是 `速度(px/ms) × dt` + 零头累积，实测稳态仍是 94px/s（= 原设计 3px/32ms）。
  排帧走 `anim.frame_ms`（8ms 地板，125fps 左右）、动画期间 `anim.hold()`，解锁时 `_flow_release_hr()`。
- **红→绿过渡只换图元 image，不重建几何**：原来每帧 `_build_flow_border`（delete + 重建 18 块 +
  新渲瓦片），10 帧 482ms 且会和"迁移总结写进日志"抢主线程；现在 `_flow_set_tiles()` 只发
  itemconfigure，实测 479ms / 整圈重建 0 次，流动动画也不会被打断（它握着 item id，重建就错位）。

---

## 五、动画帧节奏（2026-10 重做，务必先读）

### 契约：`utils/anim.py` 是唯一入口

| 接口 | 语义 |
|---|---|
| `anim.frame_ms(win)` | 一帧毫秒。**跟随窗口所在那块屏的刷新率**，上限 240Hz（作者机器 240Hz → 4ms；60/144Hz 屏会按屏缩放，属正常） |
| `anim.slow_ms()` | 降帧档 33ms（30fps） |
| `anim.is_slow(win)` | 窗口最小化 / 失去焦点 |
| `anim.delay(win, slow=False)` | 本帧该排多久；`slow` 或 `is_slow` 时给 33 |
| `anim.hold()` / `anim.release()` / `anim.holding()` | **引用计数**管 `timeBeginPeriod(1)`，只在动画期间占用 |

**铁律：帧率只改"多久排下一帧"，动画速度必须按真实 dt 算。** 所有插值系数都要写成
`a' = 1 - (1 - a) ** (dt / 基准帧)`，位移量按 `dt / 基准帧` 线性缩放。只缩放其中一边会快/慢数倍。

### 坑 1：Tk 的 `after()` 被 15.6ms 定时器粒度卡住（不 raise 就快不了）

真 mainloop（阻塞在 `GetMessage`）下自链定时器实测：

| | 无 `timeBeginPeriod` | 有 `timeBeginPeriod(1)` |
|---|---|---|
| `after(16)` | 50.0fps，p90 **30.45ms** | 61.4fps，p90 16.98ms |
| `after(8)` | 63.4fps / p50 15.87 | 120.3fps / p50 8.06 |
| `after(4)` | 64.3fps / p50 15.89 | 232.5fps / p50 4.05 |

也就是说**改之前线上那些 16ms 动画其实只有 50fps，一半帧滑到 30ms**。
⚠ **千万不要在"忙泵"里量定时器**（一边 `root.update()` 一边轮询）：泵一直烧消息队列，
定时器不用等，会量出 `after(4)=228fps` 的假象——第一版就是这么错的。

### 坑 2：`time.monotonic()` 在 Windows 上只有 15.6ms 粒度

`time.get_clock_info("monotonic").resolution == 0.015625`（GetTickCount64）。4ms 排帧时
**4 帧里有 3 帧 dt 算成 0**。算 dt 一律用 `time.perf_counter()`（分辨率 1e-7）。
仓库里还剩 `utils/hangwatch.py`（100ms 看门狗）、`core/mod_search.py`（联网重试冷却时间戳）
和 `ui/qt_big_view.py` 的帧计时在用 monotonic，它们的量级远大于 15.6ms，**不需要改**。

### 坑 3：`self._w` 是 tkinter 的控件路径名，不能拿去存东西

`_ArchiveList._build` 曾写 `self._w, self._h = w, h`，覆盖了 tkinter 内部的控件路径名。
后果是连锁的：`winfo_exists()` 返回 0、`winfo_width()/winfo_toplevel()` 抛
`TclError: bad window path name 420`、`<Destroy>` 绑定不响、`anim.is_slow()` 永远 False。
已改名 `_卡宽/_卡高`。**任何 Tk 控件上都别再定义 `_w` / `_h` 这类名字。**

### 坑 4：PySide 的 `destroyed` 信号只投递给 lambda / 模块级函数

绑定方法（`self.method`）**0 次命中**（Python 3.12 + PySide6 6.12 实测）。
所以 Qt 那边"控件销毁就还定时器精度"不能挂在绑定方法上，要挂
`lambda *_, _st=对象: _st.release()`，而那个对象必须是纯 Python 小对象，不能碰 PySide 实例。

### 坑 5：Qt 的 QTimer **不**吃 15.6ms 粒度（和 Tk 不同）

裸 `QTimer(4)` 自链在真 `app.exec()` 下，**不 raise 定时器精度**也有 249.6fps / p50 4.00ms；
CoarseTimer 与 PreciseTimer 都能排到 4ms（p50 4.00 / 4.01）。选 Precise 只为避开 Coarse 的
5% 容差。所以"Qt 侧必须 hold"是错的，但 Qt 侧照样 hold —— 让所有滚动面共用一套策略。

### 坑 6：视图被 see() 硬拽时，平滑滚动必须让位

日志这类会"自动跟到底"的控件，跟底和平滑滚动是**两个驱动**：动画链的目标按像素算，
视图被硬拽之后那条链还会按旧目标继续往底部顶（顶到"滚不动"才退出），表现就是
"被拽一下又自己往前拱"。所以拽之前先 `sc.stop()`。（以前跟底用 `see(tk.END)`，现在改成
每个刷新周期一次 `yview_moveto(1.0)`，但"两个驱动"这条没变。）

自动跟底现在在 `ui/live_log.py` 的 `LiveLogView.refresh` / `_finish_update`：每个刷新周期一次
`yview_moveto(1.0)`（`ui/live_log.py:223`、`:234`），`refresh` 由 `ui/mw_log.py` 的
`_tick_log_views`（33ms）驱动 —— 已经不经过 `see()`，早先那个「`see()` 没有 80ms 节流」的
问题随搬迁一起消失。`ui/mw_log.py` 里只剩一处无关的 `see()`（`:206`，点色点跳行用）。
**注释承诺的行为一定要去代码里核对**，这个仓库已经出现过两次这种偏差。

### 实测成绩（作者机器，240Hz 屏；不同刷新率按比例变化属正常）

| 目标 | 改前 | 改后 |
|---|---|---|
| 文本类平滑滚动（`SmoothScroller`） | 60fps（实际 50fps，p90 30ms） | 205~235fps，p50 4.2ms，p90 4.9ms |
| 迁移历史档案卡（`_ArchiveList`） | 32fps / p50 31ms | 205fps / p50 4.57ms（约 73% 单核，只在滚动那几百毫秒） |
| 迁移历史日志框（`_SmoothText`） | 每帧 1 行 | 按真实时间推进，16ms 与 4ms 排帧速度差 0.02% |
| Qt 大视图（`_SmoothWheel`） | 73fps / p50 12.13ms | 242fps / p50 4.00ms |

**速度不变性**是单独验过的：同样 600px，4 / 16 / 33ms 三档排帧的收敛时间是
400.8 / 400.0 / 400.2ms。验收任何帧率改动时这两条要一起看：fps 上去了、收敛时间没变。

**滚动速度用 `SmoothScroller.GLIDE_SCALE` 显式标定**（默认 1.0）。帧率从 62 提到
229 之后，同样一格滚轮的总耗时从 97ms 掉到 76ms —— 速度不该由帧率隐式决定。设置里的
`scroll_speed` 五档对应 `_SPEED_SCALES = (1.60, 1.30, 1.00, 0.85, 0.75)`（**默认第 3 档 =
1.0**）。实测（一格 39px、4ms 排帧）：1.60 → 112ms、1.30 → 95ms、1.00 → 73ms、
0.85 → 65ms、0.75 → 59ms。觉得快/慢就调档位（或这一个数），
别去改 ease/accel。注意 Qt 大视图（WHEEL_FRAME_S）和迁移历史的 _SmoothText（_REST）各有
自己的等价常量。

### 排帧的一个技巧

`after(anim.delay(...))` 是"从现在起算"，帧周期会变成"一帧的活 + 延迟"（实测只有 131fps）。
要真的排到目标帧率，必须扣掉本帧已花的时间：`after(max(1, anim.delay(self) - 用了))`。
慢档（33ms）语义不变。副作用：当一帧的活本身就超过延迟时，会以 `after(1)` 连跑 = 吃满一个核，
这是"跑满刷新率"的固有代价，不是 bug。

---

### 设置窗静态背景（2026-12-21，`ui/qt_main/settings_bg.py`）

为避免背景动画与设置控件共享 GUI 线程、造成开关和分段控件动画掉帧，设置窗改用
**静态玻璃极光**：主题底色的低对比渐变、稀疏光晕、细网格和固定星点/线条。背景不跟随
鼠标或时间变化，视觉密度由已有 `fx_level` 档位决定。

- `SettingsBg.paint()` 第一次绘制后缓存整层 `QPixmap`。设置窗另持有按设备像素比建立的背景快照，
  后续控件动画、窗口重绘和页签快照都复用它。仅尺寸、主题、跨屏缩放或档位变化时失效。
- 不创建背景 `QTimer` 或 OpenGL 子画布。窗口移动不会触发背景重绘。控件动画仅重绘前景，
  与设置窗背景没有逐帧同步关系。
- 档位 `off` 不绘装饰层；`light`、`standard`、`full` 逐级增加静态线条/星点密度与光晕强度。
- 透出方式保持不变：页容器和 viewport 透明，分区卡仅描边、不铺实底色。
- 回归：`tools/test_qt_settings_bg.py` 20 项覆盖缓存复用、控件动画、DPI、主题/档位、翻页和窗口生命周期；
  `tools/test_qt_gpu.py` 12 项验证设置背景不再需要 GPU 画布。

## 六、待办

| 优先级 | 事项 |
|---|---|
| 已完成 | ~~全量测试是红的~~（2026-12-07 修复）：`82629eb` 之后 `test_mca_filters` 的 4 个 error 是**测试自身写错**，`core/mca` 产品代码没问题 —— 3 处 `modern_chunk().root` / `flattened_chunk().root` / `legacy_chunk().root` 去取 `.root`（nbtlib 2.0.4 的 `File` 直接继承 `Compound`，本身就是 dict，没有这个属性），1 处非法值用例期望 `FilterError`，而 `parse()` 按本文件既有约定把字段错误包成 `ParseError`（带字段名与位置）。已改测试，54/54 通过。**`_parse_filter` 的值校验不要动** |
| **进行中** | 用户口述清单：已过「浮标」「迁移历史」。原定的下一条「迁移锁屏」**已作废**——功能 2026-10-31 整体移除（见第四节），下一条等用户口述 |
| 中 | 打包验证（`--exclude-module numpy` 去掉后 matplotlib/TkAgg 未实跑）；**Qt 主界面成为默认后端后要重打一次**，确认 `_qt`/PySide6 只带一份、体积与启动时间可接受 |
| 中 | MC百科接入（跳转链接零风险 → API 需申请） |
| 低 | 浮标：Qt 版在 `ui/qt_main/net_float.py`（见分册）；Tk 版 `ui/net_float.py`（2292 行）2026-11 已跟进 19 条修复（见第四节），后续两边同步维护 |
| 低 | 档案卡列表每帧 4.6ms 里 Tk 重绘占 3.6~4.4ms；要再降只能改画法（Tk 原生绘制/减图元） |
| 低 | 未改动的动画仍是老节奏：曲线图 4fps、进度条 30fps、标签页滑动 12ms（本轮只做滚动）；流动边已随迁移锁屏在 2026-10-31 整体移除 |
| 低 | 翻转按钮只接了「开始迁移」一颗；其余按钮要不要跟进（以及 hover 浮起/扫光）未定 |
| 低 | Qt 侧遗留：`ui/mw_qt.py:118-179` 的 `_pump_qt`/`_flush_qt_deletes` 是「Tk 内 processEvents 驱动 Qt」时代产物，`_qt_views` 全仓无 append → 空转（静态结论，未运行验证）；`ui/qt_main/__init__.py:14-17` 列的 `paths.py`/`lists.py`/`log.py` 已不存在；`ui/qt_main/window.py:1959` 的 `_open_button_prefs` 全仓无调用点、也没有信号连过来，它内部的 `ButtonPrefsDialog`（`ui/qt_main/buttons.py:113`）因此永远不会弹出 ——「界面按钮」真正的入口在设置窗第 4 页 |

---

## 七、测试套路（可直接复用）

启动 app 并接管 mainloop：

```python
import ui.main_window as MW
_orig = MW.MigrationGUI
class Rec(_orig):
    def __init__(self, *a, **k):
        _orig.__init__(self, *a, **k)
        box["me"] = self
MW.MigrationGUI = Rec
tk.Misc.mainloop = lambda self, n=0: (self.after(18000, step) or _ml(self, n))
import app
app.main()
```

- 截图：`u.SetProcessDpiAwarenessContext(-4)` + `GetWindowRect` + `BitBlt` + `GetDIBits`
- 模拟点击：**窗口必须可见**（`withdraw` 的窗口收不到 `event_generate`）
- 模拟拖动：`GetAsyncKeyState` 打桩返回 `0x8000`，鼠标用 `SendInput`
- **注意**：`taskkill //F //IM python.exe` 会连带杀掉测试进程
- **探针必须先预置配置**：app.py 用「配置里没有 language 键」判断首次运行，会弹语言选择框
  并**等用户点击**（ask_language 内部 wait_window）。用 MCTOOL_CONFIG 指向临时文件的探针，
  如果只 unlink() 不写入，就会卡在那个框上等人工点击 —— 表现是探针挂到超时，还以为是性能
  问题。正确写法：先 json.dump({language: zh}) 写进临时配置再启动。
- **性能探针要用真实数据形态**：吐司卡片宽度随文案变化，上限 340px。只用短文案（225px）
  测出来的「每帧 1ms、很顺」是假象；真实长文案是 4 倍像素量，9.6ms/帧的合成开销就是这样
  漏掉的。压测至少用满宽度 + 栈满 4 条。

日常小改按影响范围挑测试。例如联网搜索可用 `python tools/run_all.py qt_mod_style search_icons`，
多个文件名关键词取并集并去重。加 `--list` 只预览，任一关键词未命中都报错。要精准重跑某个文件，
传完整文件名（如 `test_qt_main_widgets.py`）。默认只报进度、汇总和失败详情，失败时附单独重跑命令，
用 `-v` 查看逐文件耗时。未报告用例数的冒烟脚本按文件统计。

Qt 全量用 `python tools/run_all.py qt`，全仓用 `python tools/run_all.py`，文件数以当次收集为准。
同一版本已有足够验证时可复用，串行 `-j 1` 留给排障。Qt 分进程和配置隔离见 `docs/HANDOFF-qt-main.md` §12。

## 八、浮层与真透明（吐司踩过的四个坑）

Tk 控件**没有真透明**：圆角只能靠"四角填父容器底色"假装。这套做法对坐在固定底色上的
控件够用，但**浮层**（吐司、浮标这类）会盖在任意内容上，四角必然露出底色方块。
### 结论：浮层必须用**逐像素 alpha**（UpdateLayeredWindow）

两条路都走不通，别再试：

| 做法 | 结果 |
|---|---|
| 四角填父容器底色 | 盖在别的内容上时四角露出一块底色方块 |
| attributes("-transparentcolor", 键色) | **只有 1 位透明**：抗锯齿的半透明边缘不变透明，而是和键色（近黑）混成脏灰边；把 alpha 二值化消掉脏边，圆角又变成像素台阶 |

最终做法（见 utils/layered.py + ui/toast.py、ui/net_float.py）：内容全部用 **PIL 画**
（PIL 有真抗锯齿），再用 UpdateLayeredWindow 贴到无边框窗口上 —— 8 位 alpha，
既真透明又平滑。代价是 Tk 不能在里面画东西，文字/图标/进度条都得自己在 PIL 里画
（图标用矢量描，别指望字体里有 ✓）。

⚠ **ULW 移窗口后 Tk 不知道新位置**：winfo_rootx/rooty 是旧值，凡是按屏幕坐标做的事
（截图、点击换算）都要用自己记的坐标。

踩过的四个坑（换了 ULW 之后前两个不再出现，但排查思路值得留着）：

1. **主题遍历会把底色刷掉**。apply_theme_to_widget_tree 会把所有 Toplevel/Canvas 的
   底色设成主题色 —— 用键色方案时这会把键色刷没，变成**一块主题色实心方块**（用户报
   "底部一直有一个背景方形"）。浮层窗口现在仍挂 _skip_theme_walk = True。
2. **抗锯齿边会糊出暗边**。半透明像素在透明键色下不变透明，而是和近黑的键色混合 →
   圆角边缘一圈脏灰（用户报"圆角化不彻底"）。这条路走不通，见上面结论。
   ⚠ 还有一条：withdraw→deiconify 之间 Tk 可能**重建窗口**，缓存的 HWND 会让 ULW
   静默失败（窗口在那儿，但一片空白）—— 每次上传前重取 HWND。
3. **动画会被自己的画布裁掉**。整叠共用一张 Canvas 时，画布高度=内容高度，往下滑就超出
   边界被切（用户报"下半截没了"）。画布底部要留出滑动余量（_PADB），定位时再扣掉。
4. **定位别读 winfo_width/height**。geometry("WxH") 异步生效，紧接着读拿到的是旧值
   （实测 325 vs 86），位置会算歪几百像素。自己记住目标尺寸，并且**尺寸+位置一次给全**。

### 小尺寸圆角的坑（不限于浮层）

- rounded_rectangle 的圆角半径会被**夹到宽度的一半**：4px 宽的色条最多只能 2px 圆角，
  看着就是方头。想要贴合别的轮廓就用掩膜求交（ImageChops.multiply），但那样端头会被削
  成月牙。小元素最好让它**自己是一个完整形状**（吐司左侧色条最终做成内缩胶囊）。
- **圆角看不见 ≠ 没画**。深色下卡片底 #262626 贴在窗口底 #1e1e1e 上只差 8/255，圆角的
  过渡肉眼读成直角。先查对比度，再怀疑几何。
- 行宽 800+ 而圆角半径写死 9px 时，弧相对长边太微弱，也读成方角。半径按行高取。


## 2026-12-05 交接：输入框描边 / 主题揭示 / 防连点

### 圆角输入框改为按物理像素自绘
- 新增 `ui/qt_main/rounded_edit.py` 的 `RoundedLineEdit`：背景、圆角、内边距、描边都在
  `paintEvent` 里按**物理像素**画。QSS 的 px 是逻辑像素且会取整 —— 125% 下 1px 描边变成
  1.25 个设备像素（四边抗锯齿覆盖率不同，看着上下厚薄不一），圆角 12→15、内边距 9→11.25。
  实测 QSS 写 `0.8px` 会被取整回 `1px`，渲染结果与 `1px` 完全一样，所以只能自绘。
- 规格对齐 Tk `RoundedEntry`：失焦 1 物理像素、聚焦 2 物理像素、圆角 12、左右内边距 9。
- 两个坑：
  1. `border: none` 之后 QLineEdit 会退回原生 frame 画一圈**方形**边框，必须 `setFrame(False)`；
  2. QSS 的 `QLineEdit:focus` 规则会压过普通的 `[roundedEdit="true"]` 选择器，状态必须一起列上。
- 已接：主界面「源路径 / 目标路径 / 存档名」三个框，`_apply_theme` 里跟着换主题。
  未接：设置窗 CurseForge 密钥框、崩溃诊断窗路径框（仍是旧 QSS 画法，分数缩放下有同样问题）。
- 测试：`tools/test_qt_rounded_edit.py`，在 100 / 125 / 150 / 200% 下量四边厚度、圆角、内边距。

### 主题切换揭示动画（分数缩放）
- `_play_theme_reveal` 里 `drawImage` 的**源矩形**按位图自身设备像素解释，目标矩形和画笔
  是逻辑像素。以前把逻辑 rect 同时当源矩形，非 100% 缩放下只取到左上 1/DPR 再拉满 →
  切主题瞬间画面放大；连点时下一次 `grab()` 把未撤掉的浮层一起截进去，于是越点越大。
- 现在只换算源矩形，圆心 / 半径 / 画笔保持逻辑像素。回归测试在
  `tools/test_qt_visual_parity.py::test_reveal_does_not_zoom_the_old_picture_at_fractional_dpr`。

### 防连点
- `GradientButton` 加 `click_guard_ms=300`（同 Tk `create_gradient_button`）：守卫期内鼠标
  按下整个吞掉，不进入 down 态；系统双击也只算一次。代码里直接 `.click()` 不受影响。
  主题按钮设 650ms（揭示动画 600ms）。
- 测试：`tools/test_qt_click_guard.py`。

### 悬停位移（未复现）
- 五个方向（区块框 / QSS 悬停态 / 页签条 / 日志区 / 约束重算链）排查 + 离屏逐控件
  Enter/Leave 实测：geometry、sizeHint 零变化。唯一真实位移是 `GradientButton` 面片在
  **自身矩形内**上抬 1.6 物理像素（对齐 Tk，设计行为），不移动模块框。
- 若仍报「整块模块位移」，优先怀疑真实 Windows 会话的 DWM / 分数缩放渲染，需要录屏定位。
