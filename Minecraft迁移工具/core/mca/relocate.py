# core/mca/relocate.py
"""偏移导入时重定位已经解码的 NBT，参照 MCA Selector 的 ChunkFilter 各版本实现。

偏移单位是方块。只改已知的绝对坐标，不扫描同名的任意模组字段，也不改 UUID、
相对坐标或速度。调用者使用独立解码的副本，失败时丢弃该区块的全部副本。
"""

from nbtlib import tag

from .versions import MODERN_ROOT, data_version


def _fields(obj, names, delta):
    """保留原有标签宽度，溢出时让 nbtlib 报错，避免数值回绕。"""
    for key, amount in zip(names, delta):
        if amount and key in obj:
            old = obj[key]
            obj[key] = type(old)(old + amount)


def _vector(obj, key, delta):
    # nbtlib 从 bytes 解析出的 IntArray / LongArray 是只读视图，要重建整个数组。
    if key not in obj:
        return
    pos = obj[key]
    if not isinstance(pos, (tag.IntArray, tag.List)) or len(pos) != len(delta):
        raise ValueError(f"{key} 坐标格式不正确")
    obj[key] = type(pos)([type(v)(v + d) for v, d in zip(pos, delta)])


def _position(obj, key, delta):
    """同一个坐标在旧版为 {X,Y,Z}，新版可能改用 [I;x,y,z]。"""
    if isinstance(obj.get(key), dict):
        _fields(obj[key], "XYZ", delta)
    else:
        _vector(obj, key, delta)


def _items(obj, delta):
    for key in ("Item", "item"):
        if isinstance(obj.get(key), dict):
            _item(obj[key], delta)
    for key in ("Items", "HandItems", "ArmorItems", "Inventory"):
        for item in obj.get(key, ()):
            _item(item, delta)
    for item in obj.get("equipment", {}).values():
        if isinstance(item, dict):
            _item(item, delta)


def _item(item, delta):
    legacy = item.get("tag", {})
    components = item.get("components", {})
    if item.get("id") == "minecraft:compass":
        _position(legacy, "LodestonePos", delta)
        _vector(components.get("minecraft:lodestone_target", {}), "pos", delta)
        tracker = components.get("minecraft:lodestone_tracker", {})
        _vector(tracker.get("target", {}), "pos", delta)
    for nested in legacy.get("BlockEntityTag", {}).get("Items", ()):
        _item(nested, delta)
    for slot in components.get("minecraft:container", ()):
        _item(slot.get("item", {}), delta)
    for nested in components.get("minecraft:bundle_contents", ()):
        _item(nested, delta)


_ENTITY_PREFIXES = {
    "dolphin": ("TreasurePos",), "phantom": ("A",), "shulker": ("AP",),
    "turtle": ("HomePos", "TravelPos"), "vex": ("Bound",),
    "item_frame": ("Tile",), "glow_item_frame": ("Tile",), "painting": ("Tile",),
}


def _entity(entity, delta):
    _vector(entity, "Pos", delta)
    _fields(entity, ("xTile", "yTile", "zTile"), delta)
    _fields(entity, ("SleepingX", "SleepingY", "SleepingZ"), delta)
    kind = str(entity.get("id", "")).removeprefix("minecraft:")
    for prefix in _ENTITY_PREFIXES.get(kind, ()):
        _fields(entity, (prefix + axis for axis in "XYZ"), delta)
    for key in ("Leash", "WanderTarget", "PatrolTarget", "BeamTarget", "HivePos",
                "FlowerPos", "home_pos", "block_pos", "sleeping_pos", "beam_target"):
        _position(entity, key, delta)
    leash = entity.get("leash")
    if isinstance(leash, tag.IntArray) and len(leash) == 3:
        _vector(entity, "leash", delta)  # 长度 4 是被拴实体的 UUID
    if kind == "shulker_bullet":
        for key in ("Owner", "Target"):
            if isinstance(entity.get(key), dict):  # 新版 Owner 可能是 UUID
                _fields(entity[key], "XYZ", delta)
    memories = entity.get("Brain", {}).get("memories", {})
    for key in ("home", "job_site", "potential_job_site", "meeting_point"):
        memory = memories.get("minecraft:" + key, {})
        _vector(memory.get("value", memory), "pos", delta)
    for entry in memories.get("minecraft:sniffer_explored_positions", {}).get("value", ()):
        _vector(entry, "pos", delta)
    if "TileEntityData" in entity:
        _block_entity(entity["TileEntityData"], delta)
    for passenger in entity.get("Passengers", ()):
        _entity(passenger, delta)
    if "Riding" in entity:
        _entity(entity["Riding"], delta)
    _items(entity, delta)


def _block_entity(block, delta):
    _fields(block, "xyz", delta)
    for key in ("ExitPortal", "exit_portal", "FlowerPos", "flower_pos"):
        _position(block, key, delta)
    for key, nested in (("Bees", "EntityData"), ("bees", "entity_data")):
        for bee in block.get(key, ()):
            if nested in bee:
                _entity(bee[nested], delta)
    if "SpawnData" in block:
        spawn = block["SpawnData"]
        _entity(spawn.get("entity", spawn), delta)
    for potential in block.get("SpawnPotentials", ()):
        entity = potential.get("Entity", potential.get("data", {}).get("entity"))
        if entity is not None:
            _entity(entity, delta)
    _items(block, delta)


def _references(refs, dx, dz):
    # long 的低 32 位是 x，高 32 位是 z，必须分开加，负坐标不能向高位借位。
    moved = []
    for value in refs:
        word = int(value)
        x = ((word & 0xffffffff) ^ 0x80000000) - 0x80000000
        z = word >> 32
        moved.append((tag.Int(z + dz) << 32) | (tag.Int(x + dx) & 0xffffffff))
    return tag.LongArray(moved)


def _structures(structures, delta, chunks):
    references = structures.get("References", {})
    for key, refs in references.items():
        if isinstance(refs, tag.LongArray):
            references[key] = _references(refs, *chunks)
    starts = structures.get("starts", structures.get("Starts", {}))
    for start in starts.values():
        if start.get("id") == "INVALID":
            continue
        _fields(start, ("ChunkX", "ChunkZ"), chunks)
        _vector(start, "BB", delta * 2)
        for processed in start.get("Processed", ()):
            _fields(processed, "XZ", chunks)
        for piece in start.get("Children", ()):
            _fields(piece, ("TPX", "TPY", "TPZ"), delta)
            _fields(piece, ("PosX", "PosY", "PosZ"), delta)
            _vector(piece, "BB", delta * 2)
            entrances = piece.get("Entrances", ())
            for i, box in enumerate(entrances):
                if len(box) != 6:
                    raise ValueError("结构入口包围盒格式不正确")
                entrances[i] = type(box)([tag.Int(v + d) for v, d in zip(box, delta * 2)])
            for junction in piece.get("junctions", ()):
                _fields(junction, ("source_x", "source_y", "source_z"), delta)
                _fields(junction, ("source_ground_y",), (delta[1],))


def _vertical_offset(delta):
    if delta[1] % 16:
        raise ValueError("Y 偏移必须是 16 的倍数")
    return delta[1] // 16


def section_range(root):
    """yPos 是维度下界，不跟着方块移动。稀疏区块不能以现存最高区段推测上界。"""
    level = root.get("Level", root)
    modern = data_version(root) >= MODERN_ROOT or "sections" in level
    low = int(level.get("yPos", -4 if modern else 0))
    count = len(level.get("PostProcessing", ()))
    if count < 16:
        count = 24 if low == -4 else 16
    if not -128 <= low < low + count <= 128:
        raise ValueError("区段高度范围无效")
    return range(low, low + count)


def _air_only(section):
    # 含未识别的模组数据时宁可拒绝偏移，不能将其当作空区段裁掉。
    if not section.keys() <= {"Y", "SkyLight", "BlockLight", "biomes",
                              "block_states", "Palette", "BlockStates"}:
        return False
    if not section.keys() & {"block_states", "Palette", "BlockStates"}:
        return True
    states = section.get("block_states", {})
    palette = states.get("palette", section.get("Palette", ()))
    if not palette or not states.keys() <= {"palette", "data"}:
        return False
    for block in palette:
        if isinstance(block, dict):
            block = block.get("Name", block.get("id", block.get("")))
        if block not in ("minecraft:air", "minecraft:cave_air", "minecraft:void_air"):
            return False
    return True


def _shift_heights(level, dy, height):
    """整节平移且不能截掉非空气方块，因此每列非零高度只需加同一个偏移。"""
    def move(value):
        if not value:  # 空列
            return 0
        if not 0 < value + dy <= height:
            raise ValueError("偏移后高度图超出范围")
        return value + dy

    if isinstance(level.get("HeightMap"), tag.IntArray):
        level["HeightMap"] = tag.IntArray([move(int(v)) for v in level["HeightMap"]])
    maps = level.get("Heightmaps", {})
    bits = height.bit_length()
    per = 64 // bits
    mask = (1 << bits) - 1
    for key, words in maps.items():
        if not isinstance(words, tag.LongArray):
            raise ValueError(f"无法偏移高度图 {key}")
        # 1.13–1.15 每列 9 bit 跨 long 存储；1.16+ 每个 long 末尾留空。
        continuous = bits == 9 and len(words) == 36
        if not continuous and len(words) != (256 + per - 1) // per:
            raise ValueError(f"高度图 {key} 的长度与维度高度不匹配")
        packed = int.from_bytes(words.astype("<i8").tobytes(), "little")
        result = 0
        for index in range(256):
            offset = index * bits if continuous else index // per * 64 + index % per * bits
            result |= move((packed >> offset) & mask) << offset
        data = result.to_bytes(len(words) * 8, "little")
        maps[key] = tag.LongArray([int.from_bytes(data[i:i+8], "little", signed=True)
                                  for i in range(0, len(data), 8)])


def _shift_sections(root, level, step):
    bounds = section_range(root)
    key = "sections" if "sections" in level else "Sections"
    sections = level.get(key, ())
    moved = []
    # Y 移动后新露出的区段沿用最近边界的生物群系，不能给它复制地形。
    biomes_by_y = {int(s["Y"]): s["biomes"] for s in sections
                   if "biomes" in s and int(s["Y"]) in bounds}
    for section in sections:
        old_y = int(section["Y"])
        if old_y not in bounds:
            # 最上、最下方可能各有一个专存光照的外层区段，不能把它移入地形。
            if section.keys() <= {"Y", "SkyLight", "BlockLight"}:
                continue
            raise ValueError(f"原区段 Y={old_y} 超出高度范围")
        y = old_y + step
        if y not in bounds:
            # 边界外的光照缓存可重新计算，不能裁掉方块或其它未知数据。
            if _air_only(section):
                continue
            raise ValueError(f"偏移后区段 Y={y} 超出高度范围，已拒绝截断")
        _fields(section, "Y", (step,))
        moved.append(section)
    if biomes_by_y:
        edge = min(biomes_by_y) if step > 0 else max(biomes_by_y)
        for y in bounds:
            if y - step not in bounds:
                moved.append(tag.Compound({"Y": tag.Byte(y), "biomes": biomes_by_y[edge]}))
        moved.sort(key=lambda s: int(s["Y"]))
    if key in level:
        level[key] = type(sections)(moved)

    # 这些列表的下标对应区段，内部是区段内的相对位置。
    for key in ("PostProcessing", "Lights", "ToBeTicked", "LiquidsToBeTicked"):
        rows = level.get(key)
        if not rows:
            continue
        shifted = type(rows)([type(row)() for row in rows])
        for i, row in enumerate(rows):
            if 0 <= i + step < len(rows):
                shifted[i + step] = row
            elif row:
                raise ValueError(f"偏移后 {key} 超出高度范围")
        level[key] = shifted

    biomes = level.get("Biomes")
    if isinstance(biomes, tag.IntArray) and len(biomes) == len(bounds) * 64:
        shifted = tag.IntArray([0] * len(biomes))
        for dest in range(len(bounds)):
            i = max(0, min(dest - step, len(bounds) - 1))
            shifted[dest * 64:dest * 64 + 64] = biomes[i * 64:i * 64 + 64]
        level["Biomes"] = shifted
    _shift_heights(level, step * 16, len(bounds) * 16)
    for key in ("LightPopulated", "isLightOn"):
        if key in level:
            level[key] = tag.Byte(0)
    return bounds


def relocate_region_chunk(nbt, offset_blocks):
    """移动地形、区块内记录和旧版内嵌实体。缺少区块坐标时返回 False。"""
    delta = tuple(offset_blocks)
    if not any(delta):
        return True
    level = nbt.get("Level", nbt)
    if "xPos" not in level or "zPos" not in level:
        return False
    step = _vertical_offset(delta)
    bounds = _shift_sections(nbt, level, step) if step else None
    chunks = (delta[0] // 16, delta[2] // 16)
    _fields(level, ("xPos", "zPos"), chunks)
    for key in ("block_entities", "TileEntities", "block_ticks", "fluid_ticks",
                "TileTicks", "LiquidTicks"):
        for record in level.get(key, ()):
            if bounds and "y" in record and (record["y"] + delta[1]) // 16 not in bounds:
                raise ValueError(f"偏移后 {key} 超出高度范围")
            if key in ("block_entities", "TileEntities"):
                _block_entity(record, delta)
            else:
                _fields(record, "xyz", delta)
    for key in ("Entities", "entities"):
        for entity in level.get(key, ()):
            _entity(entity, delta)
    for key in ("Structures", "structures"):
        if key in level:
            _structures(level[key], delta, chunks)
    return True


def relocate_entities_chunk(nbt, offset_blocks):
    """移动独立实体区块的区块坐标和实体的绝对坐标。"""
    delta = tuple(offset_blocks)
    if not any(delta):
        return True
    _vertical_offset(delta)
    level = nbt.get("Level", nbt)
    if "Position" not in level:
        return False
    _vector(level, "Position", (delta[0] // 16, delta[2] // 16))
    for entity in level.get("Entities", ()):
        _entity(entity, delta)
    return True


def relocate_poi_chunk(nbt, offset_blocks, *, bounds=None):
    """POI 的 Sections 键是有符号区段编号，Records.pos 是绝对方块坐标。"""
    delta = tuple(offset_blocks)
    if not any(delta):
        return True
    step = _vertical_offset(delta)
    sections = nbt.get("Sections")
    if sections is None:
        return False
    if isinstance(sections, dict):
        moved = tag.Compound()
        for name, section in sections.items():
            dest = str(int(name) + step) if step else name
            if step and bounds is not None and int(dest) not in bounds:
                if len(section.get("Records", ())) or not section.keys() <= {"Records", "Valid"}:
                    raise ValueError("偏移后 POI 区段超出高度范围")
                continue
            if dest in moved:
                raise ValueError("POI 偏移后区段编号冲突")
            moved[dest] = section
        nbt["Sections"] = moved
        sections = moved.values()
    elif not isinstance(sections, tag.List):
        raise ValueError("POI 区段格式不正确")
    for section in sections:
        _fields(section, "Y", (step,))
        records = section.get("Records", ())
        if len(records) and not isinstance(records, tag.List):
            raise ValueError("暂不支持该格式的 POI 记录偏移")
        if step and bounds is not None and records and "Y" in section and section["Y"] not in bounds:
            raise ValueError("偏移后 POI 区段超出高度范围")
        for record in records:
            if "pos" not in record:
                raise ValueError("POI 记录缺少坐标")
            _vector(record, "pos", delta)
            if step and bounds is not None and record["pos"][1] // 16 not in bounds:
                raise ValueError("偏移后 POI 坐标超出高度范围")
    return True
