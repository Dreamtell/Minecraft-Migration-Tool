# core/mca —— Minecraft 区域文件与区块 NBT 读写

> 2026-12-06 · 按 `Minecraft迁移工具/core/mca/` 全部 12 个模块、5 个
> `tools/test_mca_*.py`、`tools/_mca_truth.py` 与 `requirements.txt` 逐条核对源码写成，
> 没有运行任何代码。代码里读不出结论的地方标「未验证」。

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
| 引入时间 | 12 个模块 + 5 个测试 + `tools/_mca_truth.py` 一次性进仓库，共 18 个文件、4,686 行 | `git log --diff-filter=A -- Minecraft迁移工具/core/mca/__init__.py` → `8cd509a`（2026-12-05） |
| 规模 | 12 个模块共 2,600 行 | `wc -l`：filters 612、selection 447、region 341、ops 316、versions 224、lz4block 173、chunkdata 146、mutf8 125、compression 78、`__init__` 56、nbtio 45、errors 37 |
| 产品代码引用 | **零**。全仓 `core.mca` / `core/mca` 的命中只有包自身、`tools/test_mca_*.py` 与 `requirements.txt` | `grep -rn "core[./]mca" --include=*.py .` 排除 `core/mca/` 后只剩测试 |
| 文档 | `docs/HANDOFF.md:338` 有「`core/mca`（存档区块读写，尚无界面入口）」一节摘要；`AGENTS.md:17`、`:32` 各一句；本文是细节版 | `grep -rn mca AGENTS.md docs/` |
| 测试 | 5 个文件 / 198 个 `def test_` / 2,003 行（`_mca_truth.py` 另有 83 行） | 逐文件 `grep -c "^\s*def test_"` |
| 怎么跑 | `python tools/run_all.py mca` —— 按文件名子串过滤，正好命中这 5 个 | `tools/run_all.py:89-93`（`收集()` 里 `glob("test_*.py")` + `if 关键字 and 关键字 not in p.name`） |
| 依赖声明 | `requirements.txt:33-37`，`:34` 原话「目前还没有界面入口 import 它，所以不装也不影响程序启动；用到 core.mca 时必需」 | 同左 |

所以它现在是**一个只有测试在消费的库**：能跑、有覆盖，但没有界面入口，也没有运行时
接线。别把它当「已经能用」的功能，也别因为 `grep` 不到引用就当死代码删掉——它是以后接
存档区块操作的地基。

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

共 5 个文件、198 个 `def test_`、2,003 行。`tools/run_all.py` 用
`测试目录.glob("test_*.py")` 收集（`run_all.py:89-93`），每个文件独立进程跑
（`run_all.py:234` 的 `subprocess.Popen`，单文件超时 300s）。测试文件自己把
`Minecraft迁移工具/` 与 `tools/` 插进 `sys.path`（`test_mca_codec.py:21-22`）。

| 文件 | 方法 | 测试类（方法数） | 覆盖内容 |
|---|---|---|---|
| `test_mca_codec.py` | 37 | `Mutf8Tests`(11)、`Xxh32Tests`(3)、`Lz4BlockTests`(15)、`CompressionTests`(8) | MUTF-8 与 JDK 常量逐字对比、随机 Unicode 往返、NUL / emoji 经 nbtlib 实写实读、根名也走 MUTF-8、65535 字节上限、截断字符串与非 Compound 根都包成 `ChunkReadError`、XXH32 与 `xxhash` 逐长度对拍、LZ4Block 解 JDK 产出、RAW / 结束块的字节确定性、块结构、缺结束块被接受、10 个损坏用例（魔数、截断头、截断载荷、翻转载荷、翻转校验、未知方式、声明长度超块、负长度、解压炸弹、结束块校验）、四种压缩往返、类型 0 按不压缩读、写不支持类型的报错、gzip 输出确定性、`0x80` 外置位独立 |
| `test_mca_region.py` | 48 | `NamingTests`(3)、`OpenTests`(6)、`SaveLoadTests`(16)、`CorruptionTests`(10)、`ExternalMccTests`(11)、`AtomicSaveTests`(2) | 文件名解析 / 负坐标序号 / `.mcc` 命名；缺失、0 字节、只有头、短文件、坏文件名；布局（首块紧跟 2 个头扇区、块间无空洞、文件按扇区对齐）、`get_chunk_at`、未改块逐字节不变、四种可写压缩往返、默认 zlib 与替换保留类型、不可写类型回退 zlib、时间戳沿用 / 取当前 / 32 位全用、NUL+emoji 落盘、删块只影响该块、空区域删文件 / 保留、存到别处不动源、坏目标名报错、不留临时文件；5 类头损坏 + 截断文件 + 扇区数为 0 仍能读 + 重存丢 corrupt 且好块不变 + 垃圾负载是 `ChunkReadError` + 自定义压缩可原样搬运；`MAX_INLINE_PAYLOAD` 恰好 255 扇区的边界（差 1 字节就外置）、外置往返、负坐标 `.mcc` 名、缩回后删 `.mcc`、删块后删 `.mcc`、删空后连 `.mcc` 一起清、DataVersion 2202 拒绝且状态不变 / 2203 允许、`.mcc` 丢失记为 corrupt、存到别处按目标命名且不动源；`os.replace` 失败原文件不变、写一半失败不留临时文件 |
| `test_mca_filters.py` | 45 | `NumberFieldTests`(11)、`TextFieldTests`(16)、`ParserTests`(6)、`GroupSemanticsTests`(3)、`ApplyTests`(9) | 各数值字段（DataVersion 默认 100、InhabitedTime 刻度 / 时长、两种布局的坐标、LastUpdate、Timestamp 来自文件头、实体 / 方块实体计数、缺字段永不为真）；Status 补命名空间 / 旧布局 / legacy 未知、Compression、Palette 的 contains / intersects / 等值 / 补命名空间 / 旧布局 / legacy 未知、Biome 1.18+ 与 1.17- 未知、Entities 与无实体文件；合法表达式往返、AND/OR 链、引号转义、15 类语法错误的报错文本（`test_mca_filters.py:286-308`）、不带引号下划线的已知怪癖、时长解析；`AND`/`OR` 从左到右无优先级的一组反例、组与取反、嵌套取反；在真实区域文件上跑 Palette / Entities / Compression / Timestamp 过滤、`bounds` 限制与跨区域、坏块只进 `unreadable`、空表达式报错、头被截断的区域文件只进 `broken_regions`、没有 `region/` 目录返回 0、`region_coords` 只认合法文件名 |
| `test_mca_ops.py` | 24 | `DeleteTests`(7)、`ExportTests`(5)、`ImportTests`(12) | 删除同时清 region/entities/poi、未选中块字节不变、dry-run 文件不变、备份整文件、删不存在的块不算错、反选被拒、删空后文件消失；导出只写选中块、字节一致、可跳过 entities/poi、dry-run 不写、导出进已有世界是合并；无偏移字节级搬运（含时间戳）、目标已有块默认跳过、`overwrite` 替换、方块偏移改写 xPos/zPos、偏移跨区域、实体 `Position`/`Pos` 改写、负偏移按 `>>4` 向下取整、dry-run、备份目标文件、poi 不重定位、偏移形状错误、反选被拒 |
| `test_mca_selection.py` | 44 | `ChunkSetTests`(8)、`CoordinateTests`(2)、`SelectionBasicsTests`(7)、`SelectionAreaTests`(5)、`SelectionDiscTests`(8)、`SelectionAlgebraTests`(7)、`SelectionPersistenceTests`(7) | 位操作 / 越界 / 升序迭代 / fill / 集合运算与就地版本 / 128 字节与 hex 往返 / 相等与哈希；负坐标序号与区域坐标；增删、`set_selected` 尊重反选、toggle、迭代顺序与计数、反选拒绝 count/iter、clear；矩形含端点 / 反向 / 跨区域 / 负坐标 / 反选语义 / `count_in_area`；半径 0/1/2 的形状与计数、`bounds` 限制、负半径、`add_radius` 增长与反选拒绝；四种反选组合的并 / 差用逐点模型对账、merge/subtract 就地、invert 与 copy 独立；dump/load、跳过空区域、反选往返、文件往返、拒绝未知版本、`from_chunks`、copy 独立 |

**覆盖缺口（读代码可确认，未被任何用例覆盖）**：没装 lz4 的 `RuntimeError` 分支；
DataVersion 只在 `Level` 里的布局（与 5.11 的 `nbtio` 分歧直接相关）；同一
`DimensionRegions` 上「干跑后真跑」的串扰；`set_slot` 把超限块塞进旧 DataVersion 的情况；
实体 / POI 文件头被截断（`RegionFormatError` 逃逸）；多线程共用缓存；权限不足导致的
`OSError`；`Selection.save` 的非原子写入。

## 7. 接入 UI 前必须先做什么

按「不做就会出事故」排序：

1. **决定依赖是不是硬的**。现在 `requirements.txt:34` 明确写「不装也不影响启动」，而一旦
   UI 入口 `import core.mca`，`nbtlib` + `numpy`（`ops.py:23`）+ `lz4`（用到 LZ4 区块时）
   就变成启动路径的一部分。两条路选一条：把导入延迟到真正用到区块功能的分支里（推荐，
   保持启动不变重），或把 `requirements.txt:33-37` 整块挪进「必需」并同步 `AGENTS.md`
   的换机说明。顺带把 `lz4` 写成「可选」还是「必需」统一掉（5.6）。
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
