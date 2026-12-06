# Qt 主界面视觉打磨方案（squircle 圆角 / 弹出动画 / 静态流光）

> 状态：**只是方案，一行代码都没改**（用户 2026-11-28 选了「先写方案文档，不动代码」）。
> 来源：Woodfish Theme v8.3.0 的 12 个效果做完评估后，挑出能落进本项目的三项。
> 基线：分支 `feature/qt-update-fixes`；写文档时工作区 HEAD 是 `d4d8035`，随后上游已推进到 `1e65ae8`（别的会话提交）。
> **所有行号都按 2026-11-28 15:30 的工作区逐条核对过**，但它们会随上游提交漂；定位时按符号名搜（`CARD_RADIUS`、`_face_path`）比按行号稳。
> 相关：`docs/HANDOFF-qt-main.md`（Qt 侧架构与十三条坑）、`docs/HANDOFF.md`（总入口）。

## 1. 目标与非目标

要的：

1. 让「卡片 / 大按钮」的圆角从普通圆弧变成连续曲率的苹果式圆角——视觉档次立刻不同，且改动是纯几何。
2. 弹窗/菜单出现时有一个很短的落下淡入，不新增常驻定时器。
3. 迁移历史的选中卡有一圈克制的渐变描边。

不要的：任何**常驻逐帧重绘**的装饰（我们帧预算已经紧：`docs/HANDOFF.md` 记过档案卡每帧 4.6ms 里 Tk 重绘占 3.6~4.4ms）、任何新的配置键、任何 Tk 侧改动。

## 2. 已核实的现状

### 2.1 圆角半径散在 8 个文件里

| 常量 | 位置 | 值 |
|---|---|---|
| `CARD_RADIUS` | `ui/qt_main/history.py:161` | 10 |
| `RADIUS` | `ui/qt_main/history.py:381` | 14 |
| `_RADIUS` | `ui/qt_main/flip_button.py:65` | 8.0 |
| `RADIUS` | `ui/qt_main/main_tabs.py:30` | 12 |
| `_TAB_RADIUS` | `ui/qt_main/settings.py:234` | 12 |
| `BTN_RADIUS` | `ui/qt_main/look.py:44` | 8 |
| `ENTRY_RADIUS` | `ui/qt_main/look.py:47` | 12 |
| `AREA_RADIUS` | `ui/qt_main/look.py:48` | 8 |
| `_RADIUS` | `ui/qt_main/toast.py:36` | 10 |

实际画圆角的调用点（换形状就是换这些）：

- `ui/qt_main/history.py:293` —— `path.addRoundedRect(body, CARD_RADIUS, CARD_RADIUS)`（档案卡；:303 才是 `drawPath`）
- `ui/qt_main/flip_button.py:457` —— `_face_path()` 里的 `addRoundedRect(..., _RADIUS, _RADIUS)`
- `ui/qt_main/grad_button.py:414` —— `p.drawRoundedRect(r, radius, radius)`；:415-418 另用同一个半径做 `setClipPath` 给扫光裁边（**两处必须同源**，否则扫光会溢出圆角）
- `ui/qt_main/star_slider.py:79` —— 小工具 `addRoundedRect(rect, radius, radius)`
- `ui/qt_main/toast.py`、`ui/qt_main/messages.py:349` —— 各自 `drawPath`

### 2.2 弹窗一共 8 个，都是 `QDialog`

`PartPickerDialog`(`ui/qt_main/history.py:68`)、`HistoryDialog`(`history.py:474`)、`ButtonPrefsDialog`(`buttons.py:113`)、`_Card`(`precheck.py:127`)、`NetChartDialog`(`net_float.py:977`)、`ProgressDialog`(`migration.py:183`)、`SettingsDialog`(`settings.py:391`)、`FolderPickerDialog`(`folder_picker.py:43`)。样式统一入口在 `ui/qt_main/dialog_style.py`（`apply_button_styles` :29、`set_muted_label` :50）。

### 2.3 动画/特效档位已经有一套，必须复用

- `utils/fx.py:37-48` `PRESETS`：off / light / standard / full，字段 `anim` / `particle` / `splash` / `edge_fx` / `toast`。**`feel` 已移除**（94d865a「特效强度只管纯装饰」）：按钮翻面手感走独立配置键 `start_btn_feel`，不再参与 fx 档位 —— 所以方案 B 说「并入 fx 档位」时，只能并进 `anim`。
- `utils/fx.py:106` `ms(base_ms, floor=1.0)`：**按 anim 倍率缩放毫秒数，off 档直接给 floor**。所有新动画时长都该走它。
- `utils/anim.py:200` `frame_ms(win)`：一帧隔多久，跟随刷新率并封顶 `FPS_CAP`。凡是自己跑定时器的地方必须用它，不能写死 16。
- `ui/qt_frame_anim.py` `FrameAnim`：QVariantAnimation 子集，**全仓 22 处实例化**（含定义共 24 个 `FrameAnim(` 命中），例如 `grad_button.py:201`、`main_tabs.py:74`、`messages.py:491`、`window.py:4159`。

### 2.4 两条已经踩过的雷，本方案不得碰

- `ui/qt_main/winstyle.py:7-8`：窗口一旦 layered（半透明/无边框），DWM 会跳过自己的弹出/关闭/最小化动画。所以方案里**不许**用 `WA_TranslucentBackground` 做整窗玻璃。
- `ui/qt_main/window.py:4760` `_fade_log_block`：日志卡已有淡入（`window.py:4699` `_set_log_block_alpha`），且 `_LOG_FADE_BUDGET` / `_LOG_FADE_WINDOW` 会节流，所以「新字淡入」类效果对本项目没有新增价值。

## 3. 方案 A：苹果圆角（squircle）

### 3.1 形状

连续曲率圆角 = 超椭圆的一段：`|x/a|^n + |y/b|^n = 1`。`n = 2` 是正圆，`n` 越大越接近方角。

Woodfish 用 `scale` + `shape` 两个参数（`packages/effects/builtin/squircle-corners/effect.json`：`scale` 默认 1.78，`shape` 四档 squircle / 1.6 / 2.4 / 3.0）。**「指数怎么映射到它们那四个名字」我没读它们的实现源码，不要凭名字猜** —— 落地时先跑探针截图比对（见 §8 步骤 0）。

对我们自己的取舍建议：**默认 `scale = 1.0`**（只换形状，不放大半径）。理由是 Woodfish 的 1.78 是在它自己的卡片尺寸上做视觉补偿；我们 `CARD_RADIUS = 10` 的卡片只有 92px 高（`history.py:157` 注释），乘 1.78 变成 17.8 会明显挤文字。

### 3.2 API

新文件 `ui/qt_main/squircle.py`（纯 `QtGui` + `QtCore`，不 import tkinter，符合 Qt 进程的导入纪律）：

```python
def squircle_path(rect, radius, *, scale=1.0, exponent=2.0) -> QtGui.QPainterPath
def squircle_rect(rect, radius, *, scale=1.0, exponent=2.0)  # 便捷：直接给 QRectF
```

规则：

- `radius` 先 `min(radius, min(w, h) / 2)`，再 `* scale`，再 clamp 一次。
- 每角 8 段折线 `cubicTo`，误差在 1px 内即可；不追求解析解。
- `exponent <= 2.02` 时直接退化成 `addRoundedRect`（省得为「标准圆」多走一遍曲线）。

### 3.3 性能

- 路径只在尺寸/半径/形状变化时构造，缓存 key = `(w, h, radius, scale, exponent, devicePixelRatio)`；`QPainterPath` 不可变，缓存安全。
- 每个卡片每次 `paintEvent` 只多一次 dict 查找，不新增定时器、不新增离屏渲染。

### 3.4 接入点

| 位置 | 改法 | 风险 |
|---|---|---|
| `history.py:293` | 换成 `squircle_path(body, CARD_RADIUS)` | 低：卡片是整块填充 + 裁剪色条（:297 `setClipPath`），形状换掉后色条自动跟随 |
| `flip_button.py:457` | `_face_path` 返回 squircle 路径 | 中：翻转按钮有 3D 变换与描边，圆角变化会在翻转过程中被看见，需要动图复核 |
| `grad_button.py:414` + `:415-418` | 两处用同一个 path（`fillPath` / `setClipPath`） | 中：`drawRoundedRect` 要改成 `fillPath`，笔刷/渐变不变 |
| `star_slider.py:79` | 走同一个 helper | 低：独立预览控件 |
| `rounded_edit.py`（`RoundedLineEdit`，圆角 12，按物理像素自绘） | 换成 squircle 路径 | 低：单控件、独立自绘；注意它按 DPR 手算描边，换 path 后要复核物理像素对齐 |
| `list_progress.py`、`preset_menu.py` | 各自的圆角卡 / 轨道走同一 helper | 低：独立控件 |
| `toast.py` / `messages.py:349` | 可选 | 低 |

> 2026-11~12 新落地的一批自绘控件同样是候选落点：`rounded_edit.py`、`list_progress.py`、
> `preset_menu.py`、`boot_splash.py`、`pulse_demo.py`。它们都是 `paintEvent` 自绘，
> 接新形状不需要动 QSS。

**不接入**：`look.py:44-48` 的按钮/输入框圆角（8-12px 的小控件上曲率差看不出，白白多一次路径构造）、任何「正圆」和「胶囊」形态、以及 ≤4px 的细角 —— 与 Woodfish 自己的规则一致（正圆/胶囊/1-4px 保持原样）。

### 3.5 验收

1. 新增 `tools/test_qt_squircle.py`（离屏、不建主窗）：同一矩形下 `squircle_path` 的 `boundingRect` 等于入参矩形；`n = 2` 时点集与 `addRoundedRect` 的差异 < 1.5px；四角对称（旋转 90° 后点集重合）。
2. 视觉：`_dctest/` 里已有对照基准（`tools/test_qt_main_look.py` 用的 `_dctest/accept/shots/tk_main.png`），改动前后各截一张卡片区域，人工确认「文字没被挤」。
3. `python tools/run_all.py qt_main` 全绿。

## 4. 方案 B：弹窗落下淡入

### 4.1 API

新文件 `ui/qt_main/popup_anim.py`：

```python
def pop_in(widget, *, dy=8, base_ms=160)   # 位置下移 dy 淡入到原位
```

实现：`QPropertyAnimation(widget, b"pos")` + 一个 `QGraphicsOpacityEffect` 做内容淡入；时长 `fx.ms(base_ms)`（`utils/fx.py:106`，off 档返回 1ms，等于不动画）。**不用** `windowOpacity`：它是窗口级属性，遇到无边框/透明窗口会静默失效（§2.4 第一条），而 `QDialog` 在我们这边既有原生框也有自绘卡。

### 4.2 接入点

8 个 `QDialog`（§2.2）在 `exec_()` 之前调用 `pop_in(self)`；`QMenu` 走 `aboutToShow` 之后启动同样的动画（`QMenu` 是 `QWidget`，pos 动画同样适用）。

### 4.3 风险（都要先探针验证）

1. `QGraphicsOpacityEffect` 与自绘控件（`paintEvent` 里直接画）叠加时，会不会把阴影/描边一起糊掉 —— 未验证。
2. 动画期间窗口位置变化会不会触发我们自己写的 `moveEvent` / `resizeEvent` 逻辑（`net_float.py`、`window.py` 都有这类钩子）—— 未验证，探针里要观察有没有副作用。
3. 弹窗在 `exec_()` 里是模态阻塞的，动画必须在 `show()` 之后、事件循环转起来时才跑；提前 start 会「跳一下」。

### 4.4 验收

档位 off 时，所有弹窗行为与现在**逐帧一致**（`fx.ms` 给 1ms，等于没有）；standard 下肉眼确认是「轻轻落下」。

## 5. 方案 C：静态流光描边（只做静态）

- 位置：`ui/qt_main/history.py:293-303` 那段卡片绘制，在选中态多画 1 条 `QConicalGradient` 描边 + 2 层半透明粗描边当光晕。
- 只在 `paintEvent` 里画，**不新增定时器**：旋转版（Woodfish 那个 3.2 秒一圈的光谱环）明确不做，理由见 §1（常驻逐帧重绘）。
- 如果以后想做「迁移进行中」的呼吸感：只在那段时间用 `FrameAnim` + `anim.frame_ms()`（`utils/anim.py:200`），迁移结束立刻停 —— 列为阶段二，不在本方案实施范围。
- 验收：选中态截图 before/after（视觉类改动必须有前后对照）。

## 6. 明确不做

| 效果 | 为什么不做 |
|---|---|
| 输入框光标 / 光标拖尾 / 吐字光标 / 打字粒子 / 新字淡入 / 回复正文彩虹 | 全是聊天编辑器上下文（由「AI 流式吐字」驱动）。我们的文本面只有路径框、存档名、日志卡；日志卡已有淡入（`window.py:4760`） |
| 浮层毛玻璃 | Qt 只有两条路：`QGraphicsBlurEffect` 整块模糊（多卡片界面太贵），或 DWM layered（`winstyle.py:7-8` 明确记过后果：系统动画全被跳过） |
| 代码渐变 | Diff 视图靠红/绿承载语义，再叠 OKLCH 渐变会糊掉语义 |
| 整窗背景图 | 需要所有面板半透明，我们 **18 个文件**在写 `setStyleSheet`，改动面太大；真要做不如把现成的 `star_slider.py:112` 星空轨道做成独立背景层 |
| effect.json 式参数化 schema | 我们是 4 档 PRESETS（`utils/fx.py:37-48`），给参数会让设置页爆炸；AGENTS.md 的 YAGNI |

## 7. 与既有契约的关系

- **只做 Qt 侧**。Tk 的 `ui/mw_*.py`、`ui/main_window.py` 一行不改（用户既定方向：Tk 只优化和修复）。
- **不新增配置键** —— 避开「`ui/main_window.py` `save_config()` 全量重建 + Qt 侧合并保存复活旧值」那个坑（见 `docs/HANDOFF-qt-main.md` §11）。
- 所有时长走 `utils/fx.py:106` `fx.ms()`，所有自驱定时器走 `utils/anim.py:200` `frame_ms()`。
- Qt 进程不 import tkinter，也不 import 顶层 import tkinter 的模块（`docs/HANDOFF-qt-main.md` §13 第 1 条）。

## 8. 实施顺序（每步可独立发布）

0. **探针** `_dctest/probe_squircle.py`（不进产品代码）：画 5 种指数的圆角矩形 + 一张卡片，离屏截图看曲率；同一次跑测「构造 1000 个 92px 卡片路径」的耗时，确认缓存前/后差别。
1. `ui/qt_main/squircle.py` + `tools/test_qt_squircle.py`（纯几何，不接线）。
2. 接 `history.py:293` 一处，跑 `python tools/run_all.py qt_main`，截图对照。
3. 接 `flip_button.py:457`、`grad_button.py:414/415`，重点看翻转与扫光。
4. `ui/qt_main/popup_anim.py` + 两个弹窗试水，确认 §4.3 的三条风险。
5. 静态流光（`history.py` 选中态）。
6. 全量 `python tools/run_all.py`。

## 9. 回退

每一项都是独立文件或独立函数：`squircle.py` 删掉、调用点改回 `addRoundedRect` 即回到现状；`popup_anim.py` 同理。三份改动互不依赖，可以只留 A 不留 B/C。

## 10. 待你拍板

1. **squircle 的 scale 用 1.0 还是 1.78**？（我倾向 1.0：卡片本来就矮，1.78 会挤文字）
2. **弹窗动画是否并入 `fx` 档位**？即 off 档完全不动画（我倾向并进去，符合既有「一个开关管全部特效」的设计）
3. **静态流光做在哪**：只做迁移历史选中卡，还是也给「开始迁移」按钮？（那个按钮已经有 3D 翻转，再叠流光可能太吵；我倾向只做历史卡）
