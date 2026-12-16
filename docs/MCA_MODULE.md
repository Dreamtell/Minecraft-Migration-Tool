# core/mca —— Minecraft 区域文件与区块 NBT 读写

> 2026-12-16 更新。区块管理已接入 Qt 主窗口。删除、导入前可备份整批相关文件，手动恢复步骤见第 7 节。
> 本轮用临时生成的区域文件和 NBT 做回归，未在真实存档上写入，也未运行 Java 版做逐项对比。

## 1. 移植范围与界面入口

`Minecraft迁移工具/core/mca/` 负责 Java 版存档的区域容器、NBT、选区、过滤、地图渲染和批量读写。
移植参考为 Querz/mcaselector 的 `io/mca`、`selection`、`filter`、`version`。本轮对照本地
MCA Selector 2.9 的重定位和调色板源码。`tools/_mca_truth.py` 提供 JDK 修改版 UTF-8
与 lz4-java 测试数据，当前回归沿用仓库夹具。

Qt 主窗口顶栏「⛏ 区块管理」通过 `window.py` 的 `_open_chunk_manager` 打开
`ui/qt_main/chunk_page.py` 的非模态单例窗口。扫描、懒渲染、写入计划和执行交给后台线程。
操作前先预览计划，空计划不会进入执行阶段。显示只读来源地图时会清空旧的目标选区。
核心模块可单独导入，调用约定见第 3、4 节。

### 地图与缓存

* `scale` = 一个屏幕像素代表多少方块；`offset` = 画布左上角对应的方块坐标。初始
  `scale=1`、方块 `(0,0)` 在画布中心；窗口 resize 不重新居中；
* 每个区域固定渲染成 512×512（32×32 区块，每区块 16×16 列），渲染时逐列从最高 section
  往下取最上面的不透明方块，不再做 5 点平均，所以草地、树叶、建筑边缘不会糊成泥色；
* `terrain.unpack_indices` 同时供地图和缩略图使用。1.13–1.15 用连续位流，DataVersion 2529 起
  每个 long 存 `64 // bits` 个完整索引。DataVersion 5009 的方块和群系 `ByteArray` 按大端
  每 8 字节读成一个 long。3 位和 4 位的群系数据可能同为 4 个 long，解码时需结合调色板长度。
  地图与过滤都识别空键、`id`、`Name`，取色另兼容 `properties` 和 `Properties`。
* 水按 `terrain_h/water_h/water_rgb` 三个缓冲区记录水面、水底与深度，再按
  `TileImage.shade` 的坡度 + 海拔公式做明暗；生物群系从 1.18 的 `biomes.palette/data`
  读取，染色用整数 `>> 8`，缺群系回退平原；
* 地图上方是与 MCA Selector 对齐的 Y 控件：滑条 -64..319、数值框 -64..2047，默认 319；
  「仅此层」只画 `y = height` 那一层（`drawLayer`），「洞穴」跳过表层、画第一处空气
  下面的方块（`drawCaves`，优先于仅此层）。三项任一变化都换一套缓存键
  `v3_h<height>_<t|l|c>`。Qt 直接调用 `maprender.render_key`，旧版贴图会自动失效。
* 渲染结果在扫描线程里一次写出 `z1/z2/z4/z8` 四张 zlib 压缩缓存，界面按
  `zoom_level = max(highest_one_bit(int(scale)), 1)` 读最近邻整数 LOD，
  `SmoothPixmapTransform=False`，只放大/抽点，绝不插值；
* 缓存路径 `<配置目录>/map_cache/<sha1(维度绝对路径)[:12]>/<渲染键>/z<zoom>/r.<rx>.<rz>.<mtime>.<size>.bin`，
  区域文件一变，旧缓存自然失效；重新扫描会强制重读。0 字节区域、全空气区域和渲染后
  一个像素都没写出的区域会被跳过并清掉旧缓存，不再画成黑块；
* 缩放/平移到还没缓存的区域时，地图只发一次 `regionNeeded`，窗口用后台线程按可见区域
  懒渲染，不动选区；Y/仅此层/洞穴切换后也只重渲染可见区域；
  串行渲染在区块间响应取消，中断的区域不写缓存，也不计入 `attempted`。
  已启动的并行批次可能继续写完旧高度的缓存，窗口会按批次忽略过期结果；
* **预览加载与 MCA Selector 对齐，不再先扫全维度**：留空表达式时只读每个区域文件的
  4 KiB header 数区块（不解析 NBT），地图由可见区域懒渲染；有表达式时扫描只产出选区
  （`render=False`），底图同样按可见区域浇出来。缓存按区域文件的 `mtime_ns + size`
  精确定位，重新打开/平移回来时只做 stat + 直接读贴图，不再重复解析区块；
* 交互切层走 `height_render.HeightCache`，按区域路径、修改时间和大小复用地形。首次读区域时解析方块、群系和水面颜色，按 16 层一段保存列掩码与压缩索引。缓存预算 256 MiB，按最近使用顺序淘汰。首次加载或淘汰后需要重新读区块。切层仅生成当前缩放的图，默认地表仍写多档磁盘缓存。
* 默认地表一次取最多 24 个可见区域，8 个及以上走 `clamp(cpu-2, 1, 4)` 个 spawn 进程并行；
  实测本机 4 个进程最快（8 个只有 1.78×，16 个反而更慢，瓶颈在磁盘/内存带宽）；
  0 字节/全空气区域会记进负缓存，不会在每次平移时反复重试；
* 滚轮以光标为锚点缩放（`1.03±jy/1000`，`scale` 范围 0.05–63.9999）；中键或
  Ctrl/Meta+左键拖动平移；WASD/方向键按 5 方块/帧移动（Shift 10 方块），`+/-` 缩放，
  Ctrl+0 只重置 `scale`;
* 左键**按下即写入**选区，拖动持续写入，松开不提交；右键同样立即取消。`scale > 1.5`
  时按整区域操作，否则按区块操作；区块网格只在 `scale <= 1.5` 时显示；
* 地形对**扫描到的每个区块**都渲染，不只算过滤命中的区块，所以过滤预览只命中几个区块时
  地图仍然显示整片世界，用户可以在被过滤掉的地方直接补选；
* 与 MCA Selector 一致，打开世界 / 留空表达式点「预览」只加载地形，**默认不选中任何
  区块**；要全选用「全选」按钮，要条件选区写表达式。清空选区只清高亮，保留底图，
  仍可继续框选；
* 颜色表里没有的模组方块按 MCA Selector 的行为渲染成纯白；这不是解码失败，而是
  “这个方块不在颜色表里”的标记。

真实存档（502 个区域、183891 个区块）上的参考耗时：header 计数 0.14 s；旧的全维度
扫描+渲染约 108 s；冷缓存渲染 9 个最大区域约 7.5 s（4 进程）；缓存命中后读 9 张 z1
贴图约 48 ms、`has_fresh_tile` 9 次约 1 ms。剩下的主要成本是 `nbtlib` 解析（约 42%）
和逐列 numpy 渲染（约 49%），只在冷缓存/换 Y 时发生。

### 选区编辑与复用

1. 选世界和目标维度，点击「预览」。空表达式只加载地形。可以切换区块和区域网格，
   「回到原点」会把方块 (0, 0) 移回中央并重置比例。地图下方标明当前选取粒度或只读状态。
2. 左键加选，右键减选，按住 Shift 涂刷。「坐标框选」使用**区块** X、Z，两个端点都包含，
   支持负数和反向输入。举例，(-1, -1) 到 (0, 0) 覆盖四个区块。「仅定位」只移动视角。
   单次矩形最多跨 16,384 个区域，矩形内部不逐块枚举。这里的单位与导入偏移使用的方块不同。
3. 地图获得焦点后，Ctrl+Z 撤销，Ctrl+Y 或 Ctrl+Shift+Z 重做。一次拖动、清空或载入不同选区
   各记一步，最多保留 32 步。重新扫描成功、切换世界或维度、进入只读来源、改写当前维度后
   会清空历史。取消扫描和导出到其它目录会保留选区。**撤销只影响选区，无法恢复写入的存档。**
4. 在「当前选区」里打开或保存选区文件，用「定位首块」查看选中位置。文件只含坐标，
   不携带地形、实体、世界或维度信息。载入后替换当前选区。选中位置可能没有生成区块，
   请先核对世界和维度，再以写入计划为准。迁移实际内容请使用「导出选中」和「扫描源」。

`core.mca.selection_io.load_selection(path)` 和 `save_selection(selection, path)` 根据后缀选择格式。
JSON 为 `Selection.dump()` 的版本 1 结构。MCA Selector CSV 使用 UTF-8，无表头，以分号分隔。
整区域写 `rx;rz`，单区块写 `rx;rz;cx;cz`，例如 `-1;0;-1;3` 的区块绝对坐标为 (-1, 3)。
两种格式只接受有限选区，区域展开后的区块坐标须为有符号 32 位整数。打开失败保留原选区。
保存只替换能读回的普通选区文件，先在同目录完成临时文件写入，再复核目标状态并原子替换。

## 2. 模块地图

| 文件 | 一句话 |
|---|---|
| `__init__.py` | 包门面：re-export 26 个名字；因为导入链间接给 nbtlib 打 MUTF-8 补丁 |
| `errors.py` | 异常层次：`McaError` → `RegionFormatError` / `ChunkReadError`（→ `UnsupportedCompressionError`、`DecompressionError`）/ `OversizedChunkError` |
| `compression.py` | 压缩类型编号（1 GZip / 2 Zlib / 3 不压缩 / 4 LZ4Block / 127 自定义）、`0x80` 外置标志，以及 `decompress` / `compress` 派发 |
| `lz4block.py` | lz4-java 的 LZ4Block 流格式（**不是**标准 LZ4 帧）读写，外加纯 Python 的 XXH32 后备 |
| `mutf8.py` | Java 修改版 UTF-8 编解码，并把 `nbtlib.tag` / `nbtlib.nbt` 的 `read_string` / `write_string` 换成 MUTF-8 版本 |
| `nbtio.py` | NBT 字节 ↔ `nbtlib.File`：`parse_nbt` / `serialize_nbt` / `data_version`；导入时执行 `mutf8.install()` |
| `versions.py` | 按 DataVersion 选字段访问器：`_Modern`（≥2844，1.18+）、`_Flattened`（≥1444，1.13–1.17）、`_Legacy` |
| `chunkdata.py` | `ChunkData`（一个区块的 region/entities/poi 三份 NBT + 时间戳 + 压缩类型）与 `DimensionRegions`（维度目录 + 最近使用缓存） |
| `region.py` | `Region` / `Slot`：区域文件头解析与写出、坏块登记、外置 `.mcc`、原子保存 |
| `selection.py` | `ChunkSet`（1024 位掩码）/ `Selection`（跨区域、可反选、半径扩展、并/差、JSON 持久化） |
| `selection_io.py` | 有限选区 CSV 和 JSON 读写、格式校验、原子保存 |
| `filters.py` | 过滤表达式的扫描 / 解析 / 求值（`parse` / `matches` / `Group` / `Filter`）与整维度批量过滤（`apply`） |
| `scan.py` | 界面用的维度扫描：区域批处理 + `Selection`/`terrain` 合并；按 CPU 数自动用 `ProcessPoolExecutor`（spawn）并行，区域少于 8 个或区域文件总量小于 48MB 时走单进程；支持取消令牌，退出时在区块/区域边界停下 |
| `terrain.py` | 加载 1.20 颜色表，解包新旧调色板，按 5 列采样生成缩略图颜色 |
| `maprender.py` | 逐列渲染地表、单层和洞穴，计算水深与阴影，管理多级贴图缓存 |
| `ops.py` | 删除、导出和导入的计划与写入，共用 `OpReport` |
| `backup.py` | 备份区域文件及其全部外置引用，检查副本并分批保存 |
| `relocate.py` | 调整地形、实体、POI 的已知绝对坐标，校验高度范围 |

## 3. 数据流：Region → DimensionRegions → filters → ops

**读（过滤一次维度）**

1. `DimensionRegions(root)`（`chunkdata.py:66`）。`root` 是维度目录：主世界是 `<world>`，
   下界 / 末地是 `<world>/DIM-1`、`<world>/DIM1`（包 docstring 举的 `world/"DIM0"` 只是
   演示路径）。三类数据分别在 `root/region`、`root/entities`、`root/poi`（`chunkdata.py:7-10`）。
2. `DimensionRegions.region_coords()`（`chunkdata.py:89-101`）只扫 `root/region/`，文件名过
   `region.parse_region_name`（`region.py:47-50`），返回升序的 `[(rx, rz)]`。只有 `entities/`
   没有 `region/` 的世界扫不到任何区块。
3. `filters.apply(regions, expr, bounds)`（`filters.py:582`）对每个区域调
   `regions.region("region", rx, rz)`（`chunkdata.py:73-87`）→ 缓存未命中则
   `Region.open(path)`（`region.py:96`）→ `_parse`（`region.py:114-150`）填两个字典：
   `slots`（有数据的块）和 `corrupt`（头里登记了但读不出的块）。外置块在这一步读同目录的
   `c.<cx>.<cz>.mcc`（`region.py:140-147`）。
4. 对 `region.indices()`（`region.py:161-163`，只含 `slots`）逐个序号 →
   `DimensionRegions.chunk_data(cx, cz)`（`chunkdata.py:114-133`）：
   `selection.chunk_to_region` → `region.chunk_index` → `Region.get_slot`（拿压缩字节）→
   `Region.get_chunk`（`region.py:171-180`）→ `compression.decompress` → `nbtio.parse_nbt`。
   entities / poi 由 `_side_chunk`（`chunkdata.py:135-146`）取，缺文件 / 缺块就是 `None`。
5. `Group.matches(ChunkData)`（`filters.py:365-374`）→ 每个 `Filter.matches` →
   `field.match` → `versions.access_for_chunk(data.region)`（`versions.py:223-224`）
   按 DataVersion 选访问器，取 `block_names` / `biome_names` / `status` / `inhabited_time` /
   `entity_ids` 等。
6. 命中 → `result.selection.add_chunk(cx, cz)`（`selection.py:196`），读不出的块进
   `result.unreadable`，打不开的区域文件进 `result.broken_regions`（`filters.py:593-607`）。
   `bounds` 先在区域级预筛（`_region_may_contain`，`filters.py:574-579`），再逐块
   `bounds.is_chunk_selected`。

**写入流程**

1. 三种操作都要求有限选区。删除按原区域分组，导入按偏移后的目标区域分组。
   导出复用零偏移、允许覆盖的导入逻辑，保留目标目录里其它位置的数据，导出本身不创建备份。
2. `_target_files` 检查本次需要读取的目标文件。发现容器坏槽或区域打不开时跳过该区域，
   错误记入 `OpReport.errors`。源地形缺失时不单独复制实体和兴趣点。
3. 默认只向空位置导入。目标同一坐标在 `region`、`entities`、`poi` 任一目录有数据，
   则整块跳过一次。允许覆盖时只替换源中存在且启用复制的部分，缺失或禁用的部分保留目标原值。
4. 零偏移直接复制压缩数据和时间戳。偏移导入逐块解码、更改坐标并重新压缩。
   任一组成部分处理失败，该坐标全部放弃，其它可用区块仍可导入。`dry_run=True`
   执行相同检查，不修改缓存中的槽位，不写数据、备份或导入暂存文件。
5. 启用备份时，在首次改动前先准备整批计划。导入使用 `SpooledTemporaryFile` 暂存已处理的数据，
   超过 8 MiB 后切到临时磁盘，内存另含当前区域、缓存和计划索引。删除只保存待删序号。
   暂存或备份失败会终止操作。没有启用备份时按目标区域逐组准备并写入。
6. `Region.save` 在目标目录写临时文件、补齐扇区、回填文件头并执行 `fsync`。
   外置文件先写，最后替换区域文件。删空的区域文件直接移除。写入失败会清除目标缓存并停止后续写入。
   单个文件可原子替换，跨文件没有自动回滚，恢复见第 7 节。

## 4. 对外 API（`__init__.py` 导出了什么）

`__all__` 共 26 个名字（`__init__.py:42-56`），分六组：

| 组 | 名字 | 说明 |
|---|---|---|
| 区域文件 | `Region`、`Slot`、`chunk_index`、`mcc_name`、`parse_region_name` | `chunk_index` 来自 `region.py`（`selection.py` 里另有一份同公式实现，见 5.11） |
| 区块数据与版本 | `ChunkData`、`DimensionRegions`、`versions`、`compression` | 后两个是模块对象 |
| 选择 | `ChunkSet`、`Selection`、`chunk_to_region` | `Selection` 自带 `dump` / `load` / `save` / `load_file` |
| 过滤 | `apply_filter`、`parse_filter`、`FilterResult`、`ParseError` | 前两个是 `filters.apply` / `filters.parse` 的别名 |
| 删除/导出/导入 | `delete_chunks`、`export_chunks`、`import_chunks`、`OpReport` | 全是函数，没有类包装 |
| 异常 | `McaError`、`RegionFormatError`、`ChunkReadError`、`UnsupportedCompressionError`、`DecompressionError`、`OversizedChunkError` | 全继承 `McaError`；`Unsupported` / `Decompression` 还继承 `ChunkReadError` |

按需从子模块导入 `backup.backup_regions`、`relocate.relocate_region_chunk`、
`relocate.relocate_entities_chunk`、`relocate.relocate_poi_chunk`、`filters.matches`、
`filters.evaluate`、`versions.access_for`、`maprender.render_key`。
`region.MAX_INLINE_PAYLOAD` 与 `region.OVERSIZE_MIN_DATA_VERSION` 定义外置文件阈值。

**注意**：`filters.FilterError` 不是包级导出。`parse()` 走 `_parse_filter` 时会把
`FilterError` 转成 `ParseError`（`filters.py:532-535`），所以走 `parse_filter` 的调用方
接 `ParseError` 就够；只有直接调 `parse_duration`（例如做 UI 的时长输入校验）才会见到
`FilterError`。

## 5. 硬约束与坑

### 5.1 一 import 就全局改 nbtlib

`nbtio.py:15` 在模块导入期调用 `mutf8.install()`；导入链是
`__init__.py:34` → `chunkdata.py:21` → `region.py:35` → `nbtio.py`。补丁改的是
`nbtlib.tag` 与 `nbtlib.nbt` 两个模块名字空间里的 `read_string` / `write_string`
（`mutf8.py:98-125`），而 nbtlib 内部按模块级名字调用（本机 nbtlib 2.0.4 的调用点：
`tag.py:746`、`:1084`；`nbt.py:228`、`:236`），所以打上就生效。重复调用返回 `False`、
无副作用（`mutf8.py:103-104`，测试 `test_mca_codec.py:86-88`）。

含义：**同一进程里任何别处用 nbtlib 读写 Minecraft 数据，字符串都会变成 MUTF-8**。
这是有意的（`nbtio.py:4-5` 明说），但也意味着「只是想 import `core.mca.compression`」
同样会连带改全局——包的 `__init__` 先于任何子模块执行。

### 5.2 `Region` / `DimensionRegions` 非线程安全

`region.py:22-23` 明说单个 `Region` 不线程安全；`DimensionRegions._cache` 是普通
`OrderedDict`，`region()` 里 `move_to_end`（`chunkdata.py:80`）和 `popitem`（`:86`）
都是无锁读改写。两个线程共用一个 `DimensionRegions` 会互相挤缓存，甚至把对方刚拿到的
`Region` 踢掉；`Region.slots` 也是普通 dict，`save()` 遍历时另一线程改会抛
`RuntimeError`。结论：并行时每个线程一个 `DimensionRegions`（或每线程一个 `Region`），
不同文件之间互不影响。

### 5.3 目标文件坏槽

`Region.open` 把读不了的槽登记在 `corrupt`。直接调用 `Region.save` 只会写回
`slots`，因此可能丢掉未选中的坏块。`ops` 在删除、导出、导入时检查相关目标文件，
遇到这种情况会跳过相同区域坐标的整组修改并记录错误。该检查针对容器和外置引用，
零偏移复制仍然原样搬运压缩字节，无法检出所有压缩流或 NBT 损坏。

### 5.4 外置文件写入顺序

外置区块文件按目标区域文件名和槽序号计算坐标。`Region.save` 先写 `.mcc`，
最后替换 `.mca`，保证新的区域文件能找到外置数据。如果替换区域文件失败，
已写出的同名 `.mcc` 可能已经改变原区域所引用的内容。检查操作记录时需要同时核对两类文件。

### 5.5 超限区块

`MAX_INLINE_PAYLOAD = 255 * 4096 - 5 = 1044475`。`Region.set_chunk` 和偏移导入
重新压缩时检查这个阈值，根标签 DataVersion 小于 2203 且超限的区块会被拒绝。
直接使用 `set_slot` 或零偏移搬运时不解析 NBT，不验证原始外置区块与目标游戏的版本兼容性。

### 5.6 LZ4

缺少 `lz4` 且需要编解码 LZ4Block 数据时，`lz4block._require_lz4` 抛出 `RuntimeError`。
偏移导入会记录该坐标的错误并跳过整块，零偏移可以直接复制压缩数据。
直接调用 `filters.apply` 仍可能抛出该异常。Qt 会在地图日志显示后台返回的渲染错误。

### 5.7 过滤表达式是 Java 原样语义（不是 Python 那套）

- 没有优先级，从左到右求值，只有括号能改变顺序（`filters.py:4-5`、`365-374`；
  `test_mca_filters.py:336-345` 用 `A AND B OR C = (A∧B)∨C` 这类例子逐条锁死）。
- 字段名与比较符**必须用空格分开**：`DataVersion=1` 会被当成一个字段名 →
  `ParseError("没有这个过滤字段")`（`test_mca_filters.py:286-308`，该用例在 `:292`）。
- `!` 只能作用于整组：`!DataVersion = 1` 报错，必须写 `!(DataVersion = 1)`
  （`filters.py:500-501`）。
- 运算符只认大写 `AND` / `OR`（`filters.py:508-512`）。
- 不加引号的值只允许 `[a-zA-Z0-9,-+:]`（`filters.py:397-399`），所以
  `minecraft:oak_log` 必须加引号，不带引号会在 `_` 处截断并报错——这是「已知怪癖」，
  有专门测试（`test_mca_filters.py:310-314`）。代码注释自述 Java 版行为相同。
- 值里没写命名空间的会补 `minecraft:`：`Status`（`filters.py:247-249`）、
  `Palette` / `Biome` / `Entities` 的 id 列表（`:91-102`）。
- 查不到的字段（版本不支持、区块缺标签）一律让条件为假；`!=` / `!contains` 自然为真
  （`filters.py:32-33`、`139-155`、`278-293`）。

### 5.8 `Selection` 反选态的限制

反选（`inverted=True`）表示「除了存下来的这些，其它全选」，世界无限，所以：

| 操作 | 行为 | 证据 |
|---|---|---|
| `count()` | `ValueError` | `selection.py:390-394` |
| `iter_chunks()` / `iter()` | `ValueError` | `selection.py:407-414` |
| `add_radius()` | `ValueError` | `selection.py:281-284` |
| `delete/export/import_chunks` | `ValueError` | `ops._check_simple` |

反选时可用 `count_in_area`、`is_chunk_selected` 和 `per_region_bits`。`merged` / `subtracted`
有完整的反选分支，`test_mca_selection.py` 的 `SelectionAlgebraTests` 用 ±40 区块窗口逐点对账四种组合。

### 5.9 NBT 数组与坐标

通过 `nbtlib` 从字节解析得到的数组可能是只读视图。`relocate._vector` 重建原类型的数组
或列表，保留整数、浮点标签的宽度。结构引用的 X 和 Z 分别按有符号 32 位处理，
避免加减负坐标时发生跨字段进位。整数溢出会让该坐标的准备失败。

### 5.10 依赖

打开区块管理需要 `nbtlib` 和 `numpy`，主窗口在打开此工具时才加载相关模块。
`lz4` 用于 LZ4Block 编解码，缺少 `xxhash` 时采用纯 Python 的 XXH32。
打包后仍需用离线副本验证依赖、颜色表、后台渲染进程和 LZ4 读写。

### 5.11 计数与调用约定

- `deleted` 按三个目录中实际涉及的坐标去重，包含只有实体或兴趣点的孤立位置。
  `imported` 和 `exported` 以地形区块为单位。`skipped` 只计目标占用触发的整块跳过，
  异常另列入 `errors`。区域中途写入失败时，本组不计入完成数，部分文件可能已经变化。
- 删除预览的 `files` 列出预计影响的区域文件。实际执行时 `files` 记录已完成写入的
  区域文件路径，包含已删空移除的路径。`backups` 包含本批备份的 `.mca` 和 `.mcc`。
- 预览不改槽位，可以复用缓存。Qt 的预览和执行各自打开维度，仍需避免外部并发写入。
  目标世界存在 `session.lock` 时确认框会提示，工具没有取得游戏的写锁。
- `nbtio.data_version` 只读根标签，缺字段返回 0。`versions.data_version` 还尝试
  `Level.DataVersion`，缺字段返回 100。前者用于超限判断，后者用于版本字段访问。
- `filters.apply` 只遍历可读槽，打开时已损坏的槽需另查 `Region.corrupt`。
  `DimensionRegions._side_chunk` 允许缺失实体或兴趣点，也能处理解码失败。
  区域文件头被截断或文件读取失败仍可能中断直接调用的过滤任务。
- `Region.save` 要求父目录存在，`ops` 会在写入前创建目录。`Selection.save` 直接写入 JSON。
  `region.chunk_index` 和 `selection.chunk_index` 使用相同公式，包级导出来自前者。

## 6. 回归验证

在仓库根执行 `python tools/run_all.py mca`、`python tools/run_all.py qt_chunk` 和
`python tools/run_all.py i18n`。测试清单由运行器收集，各文件在独立进程中执行。
涉及存档写入和跨模块变更时可运行 `python tools/run_all.py` 复核全仓。

| 测试文件（均在 `tools/` 下） | 主要覆盖 |
|---|---|
| `test_mca_codec.py`、`test_mca_region.py` | MUTF-8、LZ4Block、容器损坏、超限、外置文件、原子替换 |
| `test_mca_selection.py`、`test_mca_filters.py` | 负坐标、反选、集合运算、表达式、跨版本字段和调色板名称 |
| `test_mca_scan.py`、`test_mca_terrain.py`、`test_mca_maprender.py` | 并行扫描、缓存、缩略图、连续与对齐布局、新版大端字节数组、群系位宽 |
| `test_mca_height_render.py` | 普通、切片与洞穴逐列对照，缩放、区域缓存失效与取消 |
| `test_mca_backup.py` | 跨维度同名快照、外置引用、缺失文件、复制失败、备份回读 |
| `test_mca_ops.py` | 三类数据整块跳过、损坏目标保护、预览隔离、跨区域导入、临时盘不足和写入失败 |
| `test_mca_relocate.py` | 结构引用、实体和乘客、POI、整节移动、高度图、越界保护 |
| `test_qt_chunk_page.py` | 临时世界、离屏窗口、来源地图与目标选区隔离、计划确认、空计划、错误提示 |
| `test_mca_selection_io.py` | 选区文件往返、错误坐标、无关文件保护、写入失败与目标变更 |
| `test_qt_chunk_selection.py` | 拖动与撤销、快捷键、坐标框选、导出后保留选区、后台读写与只读保护 |

## 7. 备份与手动恢复

1. 退出游戏和服务端。先保留完整世界副本，尤其是跨版本、跨维度或含模组的世界。
   删除和导入可勾选「先备份」，目录应在源和目标存档之外。导出到已有目录会合并并覆盖同坐标，
   没有自动备份，建议选择空目录。
2. 备份只包含本批要改写的**既有区域文件**及其引用的全部外置区块，包括未选中的外置区块。
   工具在备份目录暂存副本，核对文件状态并逐个重新打开区域文件检查槽数和引用。
   该检查不逐块解码 NBT。全部跳过或只新建文件时没有旧文件可备份。
3. 首批文件位于 `<备份目录>/<region|entities|poi>/`。已有这些子目录时，
   新批次写入 `<备份目录>/snapshot-<唯一编号>/` 下的相同结构。用操作日志中的路径确认批次，
   并记下对应的目标维度。保留历史批次，不自动清理。
4. 如需恢复，保持游戏关闭，另存当前状态。先在目标副本中将同一批次的 `.mcc` 和 `.mca`
   按相对路径复制回对应维度。只替换本批文件，保留其它区域。新建的区域及外置文件没有旧副本，
   需对照操作前的完整世界副本核实并单独移出。无法确认归属时，优先恢复完整世界副本。
5. 重新打开副本并检查区域、箱子、实体和村民工作站，再决定是否使用恢复结果。
   目前没有自动恢复入口，也没有跨文件事务回滚。

## 8. 偏移导入边界与后续验收

- Qt 的 X、Y、Z 以方块计，三轴都要求 16 的倍数。核心 API 的 X/Z 保留向下取整到整区块的约定，
  例如 -1 会按 -16 移动所有已知坐标。Y 必须整节移动。
- 移动范围包括地形区段、方块实体、计划刻、结构及其引用、部分区段索引列表、高度图、
  内嵌与独立实体、乘客、部分实体目标和村民记忆、常规 POI。垂直移动时拒绝裁去非空区段，
  拒绝越界的方块记录和 POI。无法识别的非空 POI 记录会阻止该区块的偏移导入。
- 高度范围按源区块的 `yPos`、`PostProcessing` 或常见维度高度推算。未读取目标维度的自定义
  高度配置。模组私有坐标不做猜测，实体 UUID 保留，同一世界内重复导入可能造成冲突。
  同时要检查源中缺失的实体或 POI 在覆盖后是否应继续保留。
- 下一轮应用不同版本的离线世界副本测试跨维度高度、结构引用和实体标识，确认游戏能正常载入。
  颜色表仍以 1.20 为基准，新方块可能显示白色。扫描支持取消，实际写入尚无逐区域进度与取消入口。
