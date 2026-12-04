# 交接单：把「线段吸引」背景特效接进 Qt 设置窗

> 这份文档是给下一个接手的人（或 agent）看的，自包含：路径、参数、坑、验收标准都在里面。
> 现在的状态是**效果已经做完并在 demo 里调定**，剩下的只是「搬进真正的设置窗」。

---

## 1. 目标

Qt 版设置窗（`Minecraft迁移工具/ui/qt_main/settings.py`）目前是纯色背景。要给它加一层
**动态背景**：星空 + 缓慢漂浮的短线段，鼠标靠近时引出几条紫色→蓝色的软线。

只要设置窗，**不要**动主窗口、历史窗、放大查看窗。

已定稿的效果在 demo 里，见下文第 3 节。

## 2. 环境

| 项 | 值 |
|---|---|
| 仓库 | `C:\Users\chenping\PycharmProjects\Minecraft-Migration-Tool` |
| 产品目录 | `Minecraft迁移工具/` |
| 分支 | `feature/qt-update-fixes`（与远端同步；`origin/main` 落后） |
| Python / Qt | 3.12.10 / PySide6 **6.12.0**（site-packages，仓库根无 `_qt/`） |
| 系统 | Windows 11，DPR 1.25，主屏 240Hz，可用区 2560×1540 |
| 代码风格 | 产品源码 **CRLF**；`docs/*.md` 用 **LF**；中文注释 |

> 仓库里另有 GPT 正在改的 12 个 `M` 文件（`ui/qt_main/` 下居多）。**动手前先 `git status --short`**，
> 不要整文件覆盖别人的改动；只加不删。

## 3. 现有资产（都是成品，可直接复用）

### 3.1 demo 文件

`Minecraft迁移工具/ui/qt_main/settings_bg_demo.py`（792 行，CRLF）

- 五种模式：`aurora` 极光 / `stars` 星点 / `glow` 边缘光晕 / `static` 静止 / **`lines` 线段吸引（本次目标）**
- 运行：

```bash
cd Minecraft迁移工具
python -m ui.qt_main.settings_bg_demo --mode lines          # 深色
python -m ui.qt_main.settings_bg_demo --mode lines --light  # 浅色
python -m ui.qt_main.settings_bg_demo --mode lines --shot out.png   # 离屏出图
```

- 顶部工具条（`强度` 滑块 / `卡片底色` 滑块 / 切主题 / 暂停）**只是 demo 用的**，搬进设置窗时不要带。

### 3.2 截图

`_probe_shots/bg_lines23.png`（深色整体）、`_probe_shots/zoom_mouse_attract8.png`（鼠标吸引放大）、
`_probe_shots/bg_lines15_light.png`（浅色）。

### 3.3 已调定的参数（**照抄，不要重调**）

| 项 | 值 | 代码位置 |
|---|---|---|
| 线段数量 | 150 | `SettingsBgDemo._build_lines` |
| 线段长度 | 14–40 设计像素 | 同上 |
| 领地半径 | 42–108 设计像素（`_u()` 换算） | 同上 |
| 自由状态速度 | ≤ 9 px/s（直接给速度，不累积加速度） | `_step_lines` |
| 吸引半径 | 120 设计像素；退出门槛 1.12 倍 | `_step_lines` |
| 连线宽限 | 0.30 s（离开后 0.3 s 内回到范围不重连） | `_step_lines` |
| 同时连线 | 最多 6 条；第 7 条要比第 6 条近 10% 才顶替 | `_step_lines` |
| 拉力 / 限速 | 340 / 190（被吸）· 300（自由） | `_step_lines` |
| 引线形状 | 二次贝塞尔，控制点侧偏 `0.18 × 距离`，单双号交替 | `_paint_lines` |
| 引线颜色 | 紫 `theme["a2"]` → 蓝 `theme["a1"]` → 透明 | `_paint_lines` |
| 抽丝动画 | 0.32 s 从线段端长到鼠标；0.14 s 淡入 | `_paint_lines` |
| 沿线光点 | 0.9 s 跑一趟 | `_paint_lines` |
| 星空 | 140 颗，90% 直径 0.4–2.0px、10% 2.2–3.0px | `_paint_stars` |
| 星云 | 复用极光，`scale` 深色 0.30 / 浅色 0.12 | `_paint_aurora` |
| 暗角 | 深色 alpha 120 / 浅色 22 | `_paint_vignette` |

### 3.4 性能现状（已优化，别退回去）

- 定时器按**屏幕刷新率**驱动：`_refresh_hz()` 取 `screen().refreshRate()`，夹 24–240，
  `_interval = max(3, round(1000/hz))`；本机 240Hz → 4ms。物理全部用真实 `dt`，刷新率不影响速度。
- **缓存只能放慢变层**：星云 + 暗角烘进 `QPixmap`（0.35 s 重烘一次）。
  **星星必须每帧现画**——缓存时星星按 10Hz 跳，看起来就是在闪。
- 未吸附线段合并成一条 `QPainterPath`，互连线同样合并。
- 实测：单帧绘制约 5ms（含 `grab()` 是 9.2ms），窗口约 100+ fps。

## 4. 要做的改动

### 4.1 画在哪

`SettingsDialog.paintEvent()` 里、**所有子控件之前**画背景：

```python
def paintEvent(self, ev):
    p = QtGui.QPainter(self)
    ... # 背景
    p.end()
    super().paintEvent(ev)   # 让 QDialog 自己画底/子控件由 Qt 负责
```

注意：设置窗布局是 `QVBoxLayout(_tabs, bar)`，`_tabs` 是 `QTabWidget` + 自绘 `_PillTabBar`。
页签内容本身**不建议做成半透明**（改起来牵连大），可以：
- 方案 A（推荐）：背景只透过**页签圆角与卡片缝隙**露出来 + 四周留白，内容区卡片保持不透明；
- 方案 B：把每页的 `QWidget` 背景设成 `rgba(bg, 0.86)`，让背景更深地透出来。

先按 A 做，效果不够再考虑 B。

### 4.2 受「特效强度」四档控制

`Minecraft迁移工具/utils/fx.py`：

```python
LEVELS = ("off", "light", "standard", "full")
fx.current()        # 当前档位
fx.anim_scale()     # anim 倍率：0 / 0.6 / 1.0 / 1.4
fx.particle_scale() # particle 倍率：0 / 0.5 / 1.0 / 1.8
```

建议映射（**不要新增配置键**，跟随现有档位）：

| 档位 | 背景表现 |
|---|---|
| `off` | 不画动态层，只留静止暗角（或干脆纯色） |
| `light` | 线段 60 条、星星 60 颗、星云 scale × 0.6 |
| `standard` | 上表全量 |
| `full` | 线段 200、星星 180、星云 × 1.4、引线更亮 |

档位在设置窗里改完会立刻写回配置（`_apply_settings`），所以背景要**立刻跟着变**：
在 `SettingsDialog` 里响应 `fx.set_level()` 之后重读 `fx.current()` 并重建参数。

### 4.3 生命周期

- `showEvent`：起定时器（按刷新率）+ `_apply_refresh()`
- `hideEvent` / `closeEvent`：`timer.stop()`，并清掉 `QPixmap` 缓存（下次重建）
- 不可见时**绝对不能**继续 tick（设置窗是单例、`WA_DeleteOnClose`，很容易漏停表）

### 4.4 鼠标位置

设置窗有大量子控件，`QWidget.mouseMoveEvent` 在子控件上收不到。两种做法：

- **推荐**：每帧 `QCursor.pos()` → `self.mapFromGlobal()`，再用 `self.rect().contains()` 判断是否在窗内。
  不依赖事件，天然不受子控件遮挡影响。
- 备选：对 `_tabs.viewport()` / 各页装 `eventFilter`，累加维护坐标——代码更多、易漏。

### 4.5 主题切换

设置窗内部已有 `self._theme`（`theme_for(self, cfg["theme"])`）。切主题时重新取
`theme_for(...)` 并**清空 `QPixmap` 缓存**（缓存里有颜色），再 `update()`。

## 5. 已经踩过的坑（照做，别重踩）

1. **星星缓存 → 闪**：把星星放进 100ms 的缓存里，会出现 10Hz 的跳帧；必须每帧画。
2. **连线集合每帧重排 → 闪**：按距离排序取前 6 时，第 6/7 条会来回换人。改成「顶替制」（近 10% 才换）。
3. **硬阈值 → 闪**：进出都用 120px 时，边界抖动会反复牵上/松开。要有 1.12 倍迟滞 + 0.3s 宽限。
4. **限速写反**：`if sp > cap: vx *= 420/sp` 在超速时反而放大。要 `vx *= cap/sp`。
5. **出生点不在领地中心**：线段和领地半径分别随机，开局一帧全被夹回圈边，看起来像"抖一下"。
6. **QPixmap 要按 DPR 建**：`pix.setDevicePixelRatio(self.devicePixelRatioF())`，否则高分屏发虚。
7. **`paintEvent` 里别 new 几百个 QColor/QPen**：每帧 GC 抖动。颜色常量提到模块级或实例上。
8. **别整文件覆盖**：`ui/qt_main/settings.py` 最近被大改过（新增 `settings_widgets.py` 593 行），只做增量修改。

## 6. 验收标准

打开设置窗（Qt 主界面 → ⚙ 设置）逐条过：

- [ ] 设置窗里能看到星空 + 漂浮线段；鼠标移动时引出 3–6 条紫→蓝软线
- [ ] 切换「特效强度」四档，背景立刻变化（`off` 时完全停）
- [ ] 深色 / 浅色主题都正常，切主题不残留旧颜色
- [ ] 文字可读性：与 `_probe_shots/bg_lines23.png` 观感相当，卡片上的文字不发灰
- [ ] 关掉设置窗后 CPU 占用回落（`QTimer.isActive()` 为 False）
- [ ] 反复开关设置窗 20 次，进程内存不持续增长（定时器/缓存没泄漏）
- [ ] 窗口最大化 / 最小化 / 跨屏拖动后背景不错位（DPR 变化要重建缓存）
- [ ] `python tools/run_all.py` 全过（逐文件独立进程，退出码可信；**不要**用 `unittest discover` 当 CI 信号）

## 7. 交付物

- 改 `Minecraft迁移工具/ui/qt_main/settings.py`（增量）
- 如需抽公共代码，新建 `Minecraft迁移工具/ui/qt_main/settings_bg.py`，把 `SettingsBg` 做成一个
  「按给定参数画一帧」的纯类（不吃 QWidget），`SettingsDialog` 只负责定时器与鼠标坐标
- `docs/HANDOFF.md` 补一段「设置窗背景：受 fx 档位控制、不可见时停表」
- 截图存 `_probe_shots/settings_bg_dark.png` / `settings_bg_light.png`

## 8. 参考

- 效果原型：`Minecraft迁移工具/ui/qt_main/settings_bg_demo.py`（`_paint_lines` / `_step_lines` / `_paint_stars` / `_paint_bg_cached`）
- 档位：`Minecraft迁移工具/utils/fx.py`
- 窗口尺寸：`Minecraft迁移工具/ui/qt_win.py` 的 `fit_window`
- 主题：`Minecraft迁移工具/ui/qt_big_view.py` 的 `theme_for` / `ensure_app`
