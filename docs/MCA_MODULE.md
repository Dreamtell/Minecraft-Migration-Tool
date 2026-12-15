# core/mca —— Minecraft 区域文件与区块 NBT 读写

> 2026-12-07 更新（初稿 2026-12-06）：按 `Minecraft迁移工具/core/mca/` 全部 12 个模块、5 个
> `tools/test_mca_*.py`、`tools/_mca_truth.py` 与 `requirements.txt` 核对源码写成；
> 5 个测试文件已在 2026-12-07 实跑全过（`python tools/run_all.py mca`，共 207 个用例）。
> 上游 Java 源码与 JDK 产物未在本机复现核对，涉及上游语义一致性处仍标「未验证」。

## 1. 是什么 / 移植自哪里 / 当前状态

**是什么**：纯 Python 的 Minecraft 存档区块层。读写 `r.<x>.<z>.mca` 区域文件（entities /
poi 两类同格式文件共用一套实现，外加外置的 `c.<x>.<z>.mcc`），解析区块 NBT，提供区块
选择集、过滤表达式（MCA Selector 的过滤语法），以及删除 / 导出 / 导入三种批量操作。

**移植自哪里**：包 docstring 自述移植自 `Querz/mcaselector`（MIT）的 `io/mca`、
`selection`、`filter`、`version` 里与界面无关的部分（`core/mca/__init__.py:4-16`）；
LZ4Block 的常量与合法性检查对照 lz4-java 1.9.0（`core/mca/lz4block.py:13-14`）。
测试夹具 `tools/_mca_truth.py:2-7` 自述由 JDK 的 `DataOutputStream.writeUTF` 与
`lz4-java 1.9.0` 实跑生成。**上游 Java 源码与 JDK 产物本机没有复现核对（未验证）**；
本文只能确认「代码与测试夹具一致」。

**当前状态（可核实的硬事实）**：

| 项 | 数据 | 证据 |
|---|---|---|
| 引入与后续改动 | 初版 12 个模块 + 5 个测试 + `tools/_mca_truth.py` 在 `8cd509a`（2026-12-05）一次性进仓库；`82629eb`（2026-12-06）在 `filters.py` / `versions.py` 新增 `#ProtoEntities`、`LightPopulated` 两个过滤字段及对应测试 | `git log --oneline -- Minecraft迁移工具/core/mca` |
| 规模 | 14 个模块共 3,307 行 | `filters` 636、`selection` 447、`scan` 386、`region` 341、`ops` 316、`terrain` 280、`versions` 241、`lz4block` 173、`chunkdata` 146、`mutf8` 125、`compression` 78、`__init__` 56、`nbtio` 45、`errors` 37 |
| 产品代码引用 | 界面入口：`ui/qt_main/chunk_page.py`（区块管理窗口）在函数内**延迟** `import core.mca`，主窗口 `ui/qt_main/window.py` 只在点「⛏ 区块管理」时才导入该模块，启动路径仍未加载 nbtlib / numpy / lz4 | `grep -rn "core[./]mca" --include=*.py .`；`grep -n "import core" Minecraft迁移工具/ui/qt_main/chunk_page.py` |
| 文档 | `docs/HANDOFF.md` 里「尚无界面入口」一节已过时（入口已接）；`AGENTS.md` 有条目索引；本文是细节版 | `grep -rn mca AGENTS.md docs/` |
| 测试 | 7 个文件 / 229 个 `def test_` / 2,356 行（`_mca_truth.py` 另有 83 行） | 2026-12-13 `python tools/run_all.py mca` 全过 |
| 怎么跑 | `python tools/run_all.py mca` —— 按文件名子串过滤，正好命中这 5 个 | `tools/run_all.py:89-93`（`收集()` 里 `glob("test_*.py")` + `if 关键字 and 关键字 not in p.name`） |
| 依赖声明 | `requirements.txt:33-37`，`:34` 原话「目前还没有界面入口 import 它，所以不装也不影响程序启动；用到 core.mca 时必需」 | 同左 |

现在它**已经接上界面**：主窗口顶栏「⛏ 区块管理」打开 `ui/qt_main/chunk_page.py` 的非模态
单例窗口，可以选世界 / 维度、按表达式预览选区、删除（可选备份）、导出、带偏移导入。窗口
和 ops 都靠后台 QThread 跑，操作前先干跑出计划并要求确认。界面本身没有改 `core/mca` 的
语义；已知限制见第 7 节。

地图不是只读缩略图，而是按 MCA Selector 的 `scale/offset` 模型实现的 1 方块 = 1 像素画布：

* `scale` = 一个屏幕像素代表多少方块；`offset` = 画布左上角对应的方块坐标。初始
  `scale=1`、方块 `(0,0)` 在画布中心；窗口 resize 不重新居中；
* 每个区域固定渲染成 512×512（32×32 区块，每区块 16×16 列），渲染时逐列从最高 section
  往下取最上面的不透明方块，不再做 5 点平均，所以草地、树叶、建筑边缘不会糊成泥色；
* 调色板解包严格按版本走：1.16+（`DataVersion >= 2529`）每个 long 只放
  `64 // bits` 个索引、绝不跨 long；1.13–1.15 才是连续位流。5/6/7 bit 的模组区块
  如果按旧布局解，会出现周期性条纹和整片错色，这是之前的“地图乱七八糟”主因；
* 水按 `terrain_h/water_h/water_rgb` 三个缓冲区记录水面、水底与深度，再按
  `TileImage.shade` 的坡度 + 海拔公式做明暗；生物群系从 1.18 的 `biomes.palette/data`
  读取，染色用整数 `>> 8`，缺群系回退平原；
* 地图上方是与 MCA Selector 对齐的 Y 控件：滑条 -64..319、数值框 -64..2047，默认 319；
  「仅此层」只画 `y = height` 那一层（`drawLayer`），「洞穴」跳过表层、画第一处空气
  下面的方块（`drawCaves`，优先于仅此层）。三项任一变化都换一套缓存键
  `v2_h<height>_<t|l|c>`，不会拿旧模式的贴图凑合；
* 渲染结果在扫描线程里一次写出 `z1/z2/z4/z8` 四张 zlib 压缩缓存，界面按
  `zoom_level = max(highest_one_bit(int(scale)), 1)` 读最近邻整数 LOD，
  `SmoothPixmapTransform=False`，只放大/抽点，绝不插值；
* 缓存路径 `<配置目录>/map_cache/<sha1(维度绝对路径)[:12]>/<渲染键>/z<zoom>/r.<rx>.<rz>.<mtime>.<size>.bin`，
  区域文件一变，旧缓存自然失效；重新扫描会强制重读。0 字节区域、全空气区域和渲染后
  一个像素都没写出的区域会被跳过并清掉旧缓存，不再画成黑块；
* 缩放/平移到还没缓存的区域时，地图只发一次 `regionNeeded`，窗口用后台线程按可见区域
  懒渲染，不动选区；Y/仅此层/洞穴切换后也只重渲染可见区域；
* **预览加载与 MCA Selector 对齐，不再先扫全维度**：留空表达式时只读每个区域文件的
  4 KiB header 数区块（不解析 NBT），地图由可见区域懒渲染；有表达式时扫描只产出选区
  （`render=False`），底图同样按可见区域浇出来。缓存按区域文件的 `mtime_ns + size`
  精确定位，重新打开/平移回来时只做 stat + 直接读贴图，不再重复解析区块；
* 懒渲染一次取最多 24 个可见区域，父进程按 `clamp(cpu-2, 1, 4)` 个 spawn 进程并行；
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
| `filters.py` | 过滤表达式的扫描 / 解析 / 求值（`parse` / `matches` / `Group` / `Filter`）与整维度批量过滤（`apply`） |
| `scan.py` | 界面用的维度扫描：区域批处理 + `Selection`/`terrain` 合并；按 CPU 数自动用 `ProcessPoolExecutor`（spawn）并行，区域少于 8 个或区域文件总量小于 48MB 时走单进程；支持取消令牌，退出时在区块/区域边界停下 |
| `terrain.py` | 区块地表取色：1.20 颜色表（MCA Selector MIT 数据，`data/` 下）、方块状态位集、草/水/树叶染色、5 列取样平均 |
| `ops.py` | `delete_chunks` / `export_chunks` / `import_chunks` + `OpReport`，含偏移重定位和整文件备份 |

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
6. 命中 → `result.selection.add_chunk(cx, cz)`（`selection.py:193`）；读不出的块进
   `result.unreadable`，打不开的区域文件进 `result.broken_regions`（`filters.py:593-607`）。
   `bounds` 先在区域级预筛（`_region_may_contain`，`filters.py:574-579`），再逐块
   `bounds.is_chunk_selected`。

**写（ops）**

1. `Selection.iter_chunks()`（`selection.py:391-398`）按区域、再按序号产出 `(cx, cz)`；
   三个 ops 都先按 `chunk_to_region` 归并成 `{区域: [index...]}`（`ops.py:137-140`、
   `190-193`、`247-271`）。
2. 编辑一律在 `Region` 的内存镜像上做：`delete_chunk`（`region.py:220-226`）、
   `set_chunk`（`:187-210`，`serialize_nbt` → `compress`）、`set_slot`（`:212-218`，
   不做任何检查的字节级搬运）。
3. `Region.save(dest=None, delete_if_empty=True)`（`region.py:235-301`）：
   写临时文件 → 按序号把每个 `Slot` 写成 `长度|压缩类型|数据` 并补零到扇区 → `seek(0)`
   回头写头 → `flush` + `fsync` → **逐个原子写出外置 `.mcc`** → 最后
   `os.replace(tmp, dest)`。
4. 没改过的块全程不解压：`Slot.data` 就是压缩后的原始字节，保存时原样写回
   （`region.py:264-274`）。这是「删块不损别的内容」和「搬运不重新压缩」的基础。
5. 所有块都被删空时默认删掉整个区域文件（`region.py:249-254`），因为「没有这个文件」和
   「全空的区域文件」在游戏里等价。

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

**不在 `__all__`、实际也有用的**：`ops.relocate_region_chunk` / `relocate_entities_chunk`
（`ops.py:90-124`）、`filters.matches` / `evaluate` / `FilterError` / `Group` / `Filter`、
`versions.access_for` / `data_version`、`region.MAX_INLINE_PAYLOAD` /
`OVERSIZE_MIN_DATA_VERSION`，以及 `mutf8` / `nbtio` / `lz4block` / `filters` / `selection` /
`chunkdata` / `ops` 这些子模块本身。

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

### 5.3 corrupt 块保存时静默丢弃

`Region.open` 把读不出的块登记进 `corrupt`（`region.py:114-150`），而 `save()` 只遍历
`self.slots`（`region.py:264`），corrupt 项在头里被写成 0 —— **那部分数据从文件里消失，
且不报错**。`region.py:16-17` 的 docstring 承认这一点，测试把它固化成行为
（`test_mca_region.py:343-349`：重存后 `corrupt == {}`、好块字节不变）。
要在 UI 上「不丢用户数据」，只能在保存前自己读 `region.corrupt` 并让用户确认。

### 5.4 外置 `.mcc` 的写入顺序

`save()` 的顺序是：写临时区域文件 + `fsync` → 逐个 `_atomic_write` 各 `.mcc` →
最后 `os.replace(tmp, dest)`（`region.py:281-289`）。**不能反过来**：区域文件是「目录」，
一旦换上去就必须指得到数据。有专门的测试盯着（`test_mca_region.py:495-510`，用 mock 拦
`os.replace`，检查当时 `.mcc` 是否已存在）。失败时临时区域文件会被删
（`region.py:290-295`），但已经写出的 `.mcc` 不回滚——遗留的是无人引用的垃圾文件，
不是坏数据。

`.mcc` 的命名与坐标都按**目标**文件名算（`dest_x * 32 + i % 32`，`region.py:284-286`），
所以 `save(dest)` 到别的坐标不会误动源目录的 `.mcc`（`test_mca_region.py:482`）。

### 5.5 超限块规则只在 `set_chunk` 生效

`MAX_INLINE_PAYLOAD = 255 * 4096 - 5 = 1044475`（`region.py:41`）。`set_chunk` 在
`len(payload) > MAX_INLINE_PAYLOAD and data_version(nbt) < 2203` 时抛
`OversizedChunkError`（`region.py:202-206`），2203 按注释是 1.15 起允许外置。

但 `save()` 只看大小：`if len(slot.data) > MAX_INLINE_PAYLOAD: externals[i] = slot.data`
（`region.py:266-268`），不查 DataVersion。因此 `set_slot`（导入 / 导出走的路径，
`region.py:212-218`）可以把超限块塞进 1.15 以前的区域文件，`save()` 会照写 `.mcc`，
产出一个游戏读不了的世界。`region.py:19-20` 说「Java 版在这种情况下拒绝保存，这里一致」
——**只对 `set_chunk` 路径成立**，`set_slot` 路径不一致。

### 5.6 没装 lz4 抛的是 `RuntimeError`，不是 `McaError`

`lz4block._require_lz4()`（`lz4block.py:94-96`）抛
`RuntimeError("读写 LZ4 压缩的区块需要 lz4 包…")`，它从 `compression.decompress`
（`compression.py:64`）和 `compression.compress`（`:77`）原样穿出。而调用方普遍只接
`ChunkReadError`（`filters.py:605`、`ops.py:281`），**接不住**。后果：缺 lz4 时不是
「这个区块读不了」，而是整次 `apply()` / 导入崩掉。

仓库里没有任何用例覆盖「没装 lz4」这个分支（`test_mca_codec.py:31-34` 只是 `import
xxhash` 的 try/except，与 lz4 无关）。`requirements.txt:36` 写「不装则读写这种区块时报错」，
`lz4block.py:26` 注释写「requirements.txt 里是必需项」——两处口径不一，代码的实际姿态是
**可选依赖**。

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
| `count()` | `ValueError` | `selection.py:374-378` |
| `iter_chunks()` / `iter()` | `ValueError` | `selection.py:391-398` |
| `add_radius()` | `ValueError` | `selection.py:265-268` |
| `delete/export/import_chunks` | `ValueError`（`_check_simple`） | `ops.py:59-61` |

可用替代：`count_in_area`（`selection.py:380-389`）、`is_chunk_selected`（`:188-191`）、
`per_region_bits`（`:292-295`）。`merged` / `subtracted` 有完整的反选分支，测试用
±40 区块窗口逐点对账四种组合（`test_mca_selection.py:278-349`）。

### 5.9 nbtlib 数组是 numpy 只读视图

nbtlib 2.0.4 的 `Array.parse` 用 `np.frombuffer(data, item_type)`（`nbtlib/tag.py:698-702`，
`frombuffer` 在 `:702`），从 `bytes` 出来的数组是只读的，`chunk["Position"][0] = x` 会抛
"assignment destination is read-only"。`ops.py:113-115` 的写法是正解：整体换一个新的
`tag.IntArray(np.array([...], dtype=np.int32))`（实体 `Pos` 同理，`ops.py:118-123` 换整个
`tag.List[tag.Double]`）。注意：自己用列表构造的数组（`np.asarray(...).view(cls)`）是可写的，
别据此以为「nbtlib 数组都能原地改」。

### 5.10 可选依赖

`requirements.txt:33-37`：nbtlib 2.0.4（纯 Python，包 metadata 依赖 numpy）、
lz4 4.4.5（「不装则读写这种区块时报错」）、xxhash（行注释写「可选」，缺了退到纯 Python
XXH32，`lz4block.py:88-91`）。requirements 自述纯 Python 后备「慢约 700 倍，1 MiB 区块
约 55 ms」——**仓库里没有计时测试，这两个数字未验证**。

**硬依赖是 nbtlib + numpy**：`ops.py:23` 是顶层 `import numpy as np`，而
`__init__.py:38` 导入 ops，`nbtio.py:10` 顶层 `import nbtlib`。所以 `import core.mca`
一定需要 nbtlib 与 numpy，二者缺一都会 `ImportError`。numpy 虽然在
`requirements.txt:19` 被归进「可选：缺了就少一块功能」（浮标粒子 / 边缘光带），但对
core.mca 不成立；实际装 nbtlib 时 numpy 会作为它的依赖被装上（nbtlib 2.0.4 的
`Requires-Dist: numpy`），所以目前不会翻车，但这个前提要写进文档。

**可选的是 lz4 与 xxhash**：两者都是 `lz4block.py:24-33` 的 try/except import。xxhash 缺了
走纯 Python 后备；lz4 缺了不降级，读写 LZ4 区块时抛 `RuntimeError`（见 5.6）。

### 5.11 另外几处读过代码才知道的行为

- **两个 `data_version` 的默认值互相打架**：`nbtio.data_version` 缺字段返回 **0** 且自称
  「与 Java 版一致」（`nbtio.py:37-45`）；`versions.data_version` 返回 **100** 也自称
  「与 Java 版一致」，并且会回退到 `Level.DataVersion`（`versions.py:26-38`）。
  `Region.set_chunk` 的超限判定用前者（`region.py:35`、`:202`），过滤器的 `DataVersion`
  字段走 `ChunkData.data_version` → 后者（`chunkdata.py:43-49`、`filters.py:159-162`）。
  后果：若某区块的 DataVersion 只写在 `Level` 里，`nbtio` 读成 0 → 超限时被当成 1.15
  以前而拒绝外置。哪边才真的对得上 Java，**未验证**。测试里所有「旧布局」区块的
  DataVersion 都在根上（`test_mca_filters.py:73`、`:87`），这条分支没覆盖。
- **`chunkdata` 对「坏文件」的容忍度没有 docstring 说的那么大**：`chunkdata.py:12-13`
  说「实体/兴趣点文件缺失或损坏时按'没有数据'处理」。实际 `_side_chunk`（`:135-146`）只捕获
  `ChunkReadError`；而「文件存在但不足 8192 字节」是 `Region.open` 抛的 `RegionFormatError`
  （`region.py:108-110`），发生在 `self.region(kind, ...)`（`chunkdata.py:140`）那一步，
  `_side_chunk` 接不住，`filters.apply` 的 `except ChunkReadError`（`filters.py:603-607`）
  也接不住 → **整次扫描中断**。读文件时的 `OSError` 同理。`filters.py:596` 的注释
  「一个区域文件坏了不该让整次扫描中断」只对 `region/` 那个文件成立。
- **dry-run 会改内存**：`delete_chunks` 在 `dry_run=True` 时照样
  `region.delete_chunk(index)`（`ops.py:150-153`），`import_chunks` 照样
  `target_region.set_slot(...)`（`ops.py:287`），只是不 `save()`。而 `DimensionRegions`
  缓存着同一个 `Region` 对象（`chunkdata.py:77-87`），所以同一实例上「先干跑、再真跑」
  会把干跑那次的改动一起写盘。`ops.py:11` 的「只统计、不落盘」就磁盘而言成立，就内存而言
  不成立。测试里的 dry-run 用例每次都新建 `DimensionRegions`（`test_mca_ops.py:125-133`、
  `307-314`），没覆盖这条。
- **`filters.apply` 看不见打开时就坏掉的块**：它遍历 `region.indices()`（`filters.py:599`），
  而 `indices()` 只返回 `slots`（`region.py:161-163`），corrupt 项根本不进循环，也就不会
  出现在 `FilterResult.unreadable` 里。`unreadable` 只含「Slot 存在但解压 / NBT 失败」
  （`filters.py:603-607`）。想给用户报「跳过了 N 个坏块」，必须另外读 `Region.corrupt`。
- **计数只算 region**：`report.deleted` / `exported` / `imported` / `skipped` 都只在
  `kind == "region"` 时自增（`ops.py:155-156`、`211-212`、`268-269`、`289-290`），
  entities / poi 的块数不在统计里。
- **备份命名会撞名**：`_backup` 的目标是 `<backup_root>/<父目录名>/<文件名>`（`ops.py:72`）。
  主世界和下界的父目录都叫 `region`，同一个 `backup_root` 下 `region/r.0.0.mca`
  会互相覆盖。
- **`Region.save()` 不建父目录**：`tempfile.mkstemp(dir=str(dest.parent))`（`region.py:258`、
  `:329`），父目录不存在直接 `FileNotFoundError`；ops 的导入路径自己建了（`ops.py:293`），
  直接调 `save` 的调用方要自己保证。
- **`Selection.save` 不是原子的**：直接 `Path.write_text`（`selection.py:430-432`），
  与 `Region.save` 的「临时文件 + `os.replace`」不是一个标准。
- **`chunk_index` 有两份实现**：`region.py:53-55` 与 `selection.py:25-27`，公式相同；
  `__init__` 导出的是 `region` 那份（`__init__.py:39`）。
- **无并发 / 运行检测**：`grep -rni "progress|cancel|session\.lock|threading"` 在
  `core/mca/` 零命中——没有进度回调、没有取消、没有「游戏正在运行」检测。
- **偏移导入只处理一部分特殊坐标**：`ops.py:16-17` 自述 Java 版还处理了海豚、乌龟、
  末影水晶等实体的特殊坐标字段，这里没有做；偏移导入这些实体会留下旧坐标。Java 版具体
  处理了哪些字段**未验证**（只按注释转述）。

## 6. 测试覆盖

共 8 个核心文件、251 个 `def test_`。`tools/run_all.py` 用
`测试目录.glob("test_*.py")` 收集（`run_all.py:89-93`），每个文件独立进程跑
（`run_all.py:234` 的 `subprocess.Popen`，单文件超时 300s）。测试文件自己把
`Minecraft迁移工具/` 与 `tools/` 插进 `sys.path`（`test_mca_codec.py:21-22`）。

| 文件 | 方法 | 测试类（方法数） | 覆盖内容 |
|---|---|---|---|
| `test_mca_codec.py` | 37 | `Mutf8Tests`(11)、`Xxh32Tests`(3)、`Lz4BlockTests`(15)、`CompressionTests`(8) | MUTF-8 与 JDK 常量逐字对比、随机 Unicode 往返、NUL / emoji 经 nbtlib 实写实读、根名也走 MUTF-8、65535 字节上限、截断字符串与非 Compound 根都包成 `ChunkReadError`、XXH32 与 `xxhash` 逐长度对拍、LZ4Block 解 JDK 产出、RAW / 结束块的字节确定性、块结构、缺结束块被接受、10 个损坏用例（魔数、截断头、截断载荷、翻转载荷、翻转校验、未知方式、声明长度超块、负长度、解压炸弹、结束块校验）、四种压缩往返、类型 0 按不压缩读、写不支持类型的报错、gzip 输出确定性、`0x80` 外置位独立 |
| `test_mca_region.py` | 48 | `NamingTests`(3)、`OpenTests`(6)、`SaveLoadTests`(16)、`CorruptionTests`(10)、`ExternalMccTests`(11)、`AtomicSaveTests`(2) | 文件名解析 / 负坐标序号 / `.mcc` 命名；缺失、0 字节、只有头、短文件、坏文件名；布局（首块紧跟 2 个头扇区、块间无空洞、文件按扇区对齐）、`get_chunk_at`、未改块逐字节不变、四种可写压缩往返、默认 zlib 与替换保留类型、不可写类型回退 zlib、时间戳沿用 / 取当前 / 32 位全用、NUL+emoji 落盘、删块只影响该块、空区域删文件 / 保留、存到别处不动源、坏目标名报错、不留临时文件；5 类头损坏 + 截断文件 + 扇区数为 0 仍能读 + 重存丢 corrupt 且好块不变 + 垃圾负载是 `ChunkReadError` + 自定义压缩可原样搬运；`MAX_INLINE_PAYLOAD` 恰好 255 扇区的边界（差 1 字节就外置）、外置往返、负坐标 `.mcc` 名、缩回后删 `.mcc`、删块后删 `.mcc`、删空后连 `.mcc` 一起清、DataVersion 2202 拒绝且状态不变 / 2203 允许、`.mcc` 丢失记为 corrupt、存到别处按目标命名且不动源；`os.replace` 失败原文件不变、写一半失败不留临时文件 |
| `test_mca_filters.py` | 54 | `NumberFieldTests`(11)、`ExtraFieldTests`(9)、`TextFieldTests`(16)、`ParserTests`(6)、`GroupSemanticsTests`(3)、`ApplyTests`(9) | 各数值字段（DataVersion 默认 100、InhabitedTime 刻度 / 时长、两种布局的坐标、LastUpdate、Timestamp 来自文件头、实体 / 方块实体计数、缺字段永不为真）；`#ProtoEntities`（只认根 `entities`，忽略 1.12- `Level.Entities`）与 `LightPopulated`（`isLightOn` / `Level.LightPopulated`，非法值经 `parse()` 包成 `ParseError`）；Status 补命名空间 / 旧布局 / legacy 未知、Compression、Palette 的 contains / intersects / 等值 / 补命名空间 / 旧布局 / legacy 未知、Biome 1.18+ 与 1.17- 未知、Entities 与无实体文件；合法表达式往返、AND/OR 链、引号转义、15 类语法错误的报错文本、不带引号下划线的已知怪癖、时长解析；`AND`/`OR` 从左到右无优先级的一组反例、组与取反、嵌套取反；在真实区域文件上跑 Palette / Entities / Compression / Timestamp 过滤、`bounds` 限制与跨区域、坏块只进 `unreadable`、空表达式报错、头被截断的区域文件只进 `broken_regions`、没有 `region/` 目录返回 0、`region_coords` 只认合法文件名 |
| `test_mca_ops.py` | 24 | `DeleteTests`(7)、`ExportTests`(5)、`ImportTests`(12) | 删除同时清 region/entities/poi、未选中块字节不变、dry-run 文件不变、备份整文件、删不存在的块不算错、反选被拒、删空后文件消失；导出只写选中块、字节一致、可跳过 entities/poi、dry-run 不写、导出进已有世界是合并；无偏移字节级搬运（含时间戳）、目标已有块默认跳过、`overwrite` 替换、方块偏移改写 xPos/zPos、偏移跨区域、实体 `Position`/`Pos` 改写、负偏移按 `>>4` 向下取整、dry-run、备份目标文件、poi 不重定位、偏移形状错误、反选被拒 |
| `test_mca_selection.py` | 44 | `ChunkSetTests`(8)、`CoordinateTests`(2)、`SelectionBasicsTests`(7)、`SelectionAreaTests`(5)、`SelectionDiscTests`(8)、`SelectionAlgebraTests`(7)、`SelectionPersistenceTests`(7) | 位操作 / 越界 / 升序迭代 / fill / 集合运算与就地版本 / 128 字节与 hex 往返 / 相等与哈希；负坐标序号与区域坐标；增删、`set_selected` 尊重反选、toggle、迭代顺序与计数、反选拒绝 count/iter、clear；矩形含端点 / 反向 / 跨区域 / 负坐标 / 反选语义 / `count_in_area`；半径 0/1/2 的形状与计数、`bounds` 限制、负半径、`add_radius` 增长与反选拒绝；四种反选组合的并 / 差用逐点模型对账、merge/subtract 就地、invert 与 copy 独立；dump/load、跳过空区域、反选往返、文件往返、拒绝未知版本、`from_chunks`、copy 独立 |
| `test_mca_terrain.py` | 12 | `PaletteTests`(7)、`ChunkColorTests`(5) | 颜色表随包存在、纯色方块、草/水染色、透明无颜色、未知方块回退白、状态位集 base64 与 Java 一致；顶部不透明方块优先、整节同方块快捷路径、空气节跳过、1.17- `Level.Sections`、无分区返回 None、区域颜色字节是小端 ARGB |
| `test_mca_maprender.py` | 32 | `ColorTests`(10)、`ShadeTests`(3)、`LodTests`(2)、`CacheTests`(4)、`UnpackTests`(6)、`RenderModeTests`(7) | 1 方块=1 像素与区域/区块坐标、草/树叶的平原·沼泽·丛林染色、表外方块纯白、顶层方块优先、水体水面/水底/深度、水浸方块、空区块不写、1.17- `Level.Sections`；海拔 ±24 明暗、10 格水深混色、平地不产生假坡度；zoom=2 左上角采样与自身高度网格重新 shade；z1/z2/z4/z8/z16 缓存往返、header-only 32×32、缺失/非法 zoom；4bit 快速解包、5/6/7bit 的 per-long 布局（含跨 long 对照）、1.13–1.15 连续位流、1.18 biomes 的 long 位宽与 Java 索引；Y 高度封顶、仅此层、洞穴跳过表层、洞穴优先于仅此层、渲染键随三项变化、缓存按渲染键隔离 |
| `test_mca_scan.py` | 14 | `WorkerCountTests`(5)、`ParallelScanTests`(5)、`RenderModeScanTests`(4) | 区域太少保持单进程、显式 worker 数按区域数/上限封顶、小区域不自动并行、环境变量覆盖；并行与单进程的 selection/terrain 完全一致、重复区域文件名去重、坏区域只计数不中断、并行进度最后到达 total、预置取消信号返回空结果；懒渲染写入指定渲染键、仅此层用独立缓存、0 字节区域清掉旧黑块缓存、全空气区域清掉旧黑块缓存 |

**覆盖缺口（读代码可确认，未被任何用例覆盖）**：没装 lz4 的 `RuntimeError` 分支；
DataVersion 只在 `Level` 里的布局（与 5.11 的 `nbtio` 分歧直接相关）；同一
`DimensionRegions` 上「干跑后真跑」的串扰；`set_slot` 把超限块塞进旧 DataVersion 的情况；
实体 / POI 文件头被截断（`RegionFormatError` 逃逸）；多线程共用缓存；权限不足导致的
`OSError`；`Selection.save` 的非原子写入。

## 7. 接入 UI 的取舍与剩余限制

第 1 条已在接入时按推荐路线解决；其余仍是现状，按「不做就会出事故」排序：

1. **依赖仍是软的（已解决）**。`ui/qt_main/chunk_page.py` 只在函数内
   `import core.mca`，`window.py` 也只在点「⛏ 区块管理」时导入该模块，所以启动路径
   不加载 `nbtlib` + `numpy` + `lz4`，`requirements.txt:34` 的说法继续成立。打包时
   仍需按下面第 354 行的说明把这三个包收进 `--hidden-import`。
2. **搞清楚临时文件写在哪**。`Region.save` / `_atomic_write` 的临时文件是
   `mkstemp(..., dir=dest.parent)`（`region.py:258`、`:329`），**不落 `%TEMP%`**，所以
   `app.py:110` 那套「启动时钉死临时目录」的加固在这里不适用；代价是断电 / 被杀时
   `.tmp` 会留在存档目录里，而代码里没有任何启动清理。UI 侧要么在进入操作前清理
   `r.*.mca.*.tmp`，要么在界面上允许用户看到并删掉它们；同时要处理「存档目录只读 /
   被游戏占用」导致的 `FileNotFoundError` / `PermissionError`。
3. **定备份语义，并补上现在缺的部分**。ops 的备份只是「改前整文件复制到
   `<backup_root>/<父目录名>/<文件名>`」（`ops.py:64-75`），没有保留策略、没有恢复入口，
   而且多维度同名目录会撞名（5.11）。接入前要定：备份放哪（别放存档目录里）、按维度
   分目录、保留几份、失败时是否回滚（**现在没有回滚**，`Region.save` 的原子性只保证
   「不会写坏半个文件」，不保证「能退回去」）；同时注意只有走 ops 才有备份，直接调
   `Region.save()` 的路径没有。
4. **把「坏块」变成用户可见的确认项**。保存会静默丢 corrupt 块（5.3），过滤器又看不见
   打开时就坏的块（5.11）。UI 必须在执行前把 `Region.corrupt` 和 `FilterResult.unreadable`
   一起报出来并要求确认，否则用户会以为工具「无损」。
5. **线程模型**。扫描 / 导入要在后台跑，但 `DimensionRegions` 不能跨线程共用（5.2）；
   而且 ops 没有进度回调与取消入口。要么每次操作新建实例、在 UI 侧按区域推进进度，
   要么先给 ops 加 `progress` / `cancel` 参数再接入。
6. **干跑不能复用实例**。如果 UI 实现「先干跑给用户看计划，再真跑」，必须用新的
   `DimensionRegions`（5.11），否则干跑的结果会被真跑一起落盘。
7. **堵住 `set_slot` 绕过 2203 的洞**。导入路径可以把 > 1044475 字节的块写进 1.15 以前
   的世界（5.5）。接入前要么在 `_prepare_slot` 补同样的检查，要么在 UI 里对旧版本存档
   直接禁用「导入」。
8. **加「游戏是否正在运行」检测**。代码里完全没有 `session.lock` 相关处理，而写存档目录
   时游戏正在运行是典型事故场景。这需要在 UI 层新写，不是 core/mca 现有能力。

另外两件打包相关的事（都**未验证**）：`打包_命令行.bat` 的 `--hidden-import` 只有
`tkinterdnd2` 与 `matplotlib.backends.backend_tkagg`（`:82-83`）、`--exclude-module` 只有
`cv2`（`:84`），没有碰 nbtlib / lz4 / xxhash；一旦 UI 真的 import 它，要跑一次打包确认
lz4 的二进制扩展被收进去。以及 `lz4` / `xxhash` 都写在 `requirements.txt:33-37` 这一块
（不在「可选：缺了就少一块功能」那段），其中只有 `xxhash` 的行注释写「可选」——接 UI 时
这块注释要跟着改。
