# core/mca/versions.py
"""按 DataVersion 读区块里的字段。

Minecraft 的区块 NBT 布局随版本变过三次，这里只分三段处理，边界与 MCA Selector 的
@MCVersionImplementation 对齐：

    2844  1.18 pre1（21w43a）：去掉 Level 复合标签，sections / block_entities 提到根上，
          方块调色板变成 block_states.palette，群系变成字符串调色板
    1444  1.13：方块扁平化，调色板里是名字（minecraft:stone）而不是数字 id
    100   没有 DataVersion 时的默认值（与 Java 版一致）

能力差异（返回 None 表示"这个版本查不了"，不是"没有"）：
    方块名 Palette    1.13+ 支持；更早是数字 id，需要整张 id→名字映射表，这里不做
    群系名 Biome      1.18+ 支持；1.13–1.17 的 Biomes 是 IntArray 数字 id，同样需要映射表
    状态 Status       1.13+ 有字符串 Status；更早是 TerrainPopulated 位，语义不同，不做

其它字段（InhabitedTime、LastUpdate、xPos/yPos/zPos）在 1.18 之前都在 Level 里，
1.18 起在根上，用 root-or-Level 的统一查找就能覆盖。
"""

DEFAULT_DATA_VERSION = 100
MODERN_ROOT = 2844          # Level 被去掉
FLATTENED = 1444            # 方块扁平化


def data_version(nbt):
    """区块的 DataVersion；没有就返回 100（与 Java 版 Helper.getDataVersion 一致）。"""
    if nbt is None:
        return DEFAULT_DATA_VERSION
    value = nbt.get("DataVersion")
    if value is None:
        level = nbt.get("Level")
        if level is not None:
            value = level.get("DataVersion")
    try:
        return int(value) if value is not None else DEFAULT_DATA_VERSION
    except (TypeError, ValueError):
        return DEFAULT_DATA_VERSION


def _root_or_level(nbt, key):
    """先找根上的 key，再找 Level.key（1.18 前后两种布局）。"""
    if nbt is None:
        return None
    value = nbt.get(key)
    if value is not None:
        return value
    level = nbt.get("Level")
    if level is not None:
        return level.get(key)
    return None


def _int_or_none(value):
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def palette_name(entry):
    """方块和群系共用。5009 起复合标签用空键或 id，旧版用 Name。"""
    if isinstance(entry, str):
        return str(entry)
    if hasattr(entry, "get"):
        for key in ("", "id", "Name"):
            name = entry.get(key)
            if isinstance(name, str) and name:
                return str(name)
    return None


def _list(value):
    return [] if value is None else list(value)


class Access:
    """一个 DataVersion 段内的字段访问器。"""

    # 与版本无关的字段 -------------------------------------------------------

    def inhabited_time(self, nbt):
        return _int_or_none(_root_or_level(nbt, "InhabitedTime"))

    def last_update(self, nbt):
        return _int_or_none(_root_or_level(nbt, "LastUpdate"))

    def x_pos(self, nbt):
        return _int_or_none(_root_or_level(nbt, "xPos"))

    def z_pos(self, nbt):
        return _int_or_none(_root_or_level(nbt, "zPos"))

    def y_pos(self, nbt):
        return _int_or_none(_root_or_level(nbt, "yPos"))

    def status(self, nbt):
        value = _root_or_level(nbt, "Status")
        return None if value is None else str(value)

    @staticmethod
    def _entities(entities_nbt, region_nbt):
        """独立实体区块优先，缺失时回读旧区块的 Level.Entities。"""
        source = entities_nbt if entities_nbt is not None else region_nbt
        return _list(_root_or_level(source, "Entities"))

    def entity_ids(self, entities_nbt, region_nbt=None):
        ids = set()
        for entity in self._entities(entities_nbt, region_nbt):
            if hasattr(entity, "get"):
                name = entity.get("id")
                if name is not None:
                    ids.add(str(name))
        return frozenset(ids)

    def entity_count(self, entities_nbt, region_nbt=None):
        return len(self._entities(entities_nbt, region_nbt))

    def proto_entity_count(self, nbt):
        """还没搬进 entities 文件、仍留在区块里的实体。

        只认根上的小写 entities 列表。旧版 Level.Entities 保存的是正式实体。
        """
        if nbt is None:
            return 0
        return len(_list(nbt.get("entities")))

    def light_populated(self, nbt):
        """1.14+ 用 isLightOn，1.9–1.13 用 Level.LightPopulated；更早没有这个概念。"""
        value = _root_or_level(nbt, "isLightOn")
        if value is None:
            value = _root_or_level(nbt, "LightPopulated")
        return _int_or_none(value)

    # 与版本有关的字段 -------------------------------------------------------

    def block_names(self, nbt):
        raise NotImplementedError

    def biome_names(self, nbt):
        raise NotImplementedError

    def tile_entity_count(self, nbt):
        return len(_list(_root_or_level(nbt, "TileEntities")))


class _Modern(Access):
    """1.18+：sections / block_entities 在根上。"""
    min_version = MODERN_ROOT

    def _sections(self, nbt):
        if nbt is None:
            return None
        return nbt.get("sections")

    def block_names(self, nbt):
        sections = self._sections(nbt)
        if sections is None:
            return None
        names = set()
        for section in sections:
            block_states = section.get("block_states") if hasattr(section, "get") else None
            palette = block_states.get("palette") if block_states is not None else None
            for entry in _list(palette):
                name = palette_name(entry)
                if name is not None:
                    names.add(name)
        return frozenset(names)

    def biome_names(self, nbt):
        sections = self._sections(nbt)
        if sections is None:
            return None
        names = set()
        for section in sections:
            biomes = section.get("biomes") if hasattr(section, "get") else None
            palette = biomes.get("palette") if biomes is not None else None
            for entry in _list(palette):
                name = palette_name(entry)
                if name is not None:
                    names.add(name)
        return frozenset(names)

    def tile_entity_count(self, nbt):
        if nbt is None:
            return 0
        return len(_list(nbt.get("block_entities")))


class _Flattened(_Modern):
    """1.13 – 1.17：仍然有 Level，方块是名字，群系是数字 id。"""
    min_version = FLATTENED

    def _sections(self, nbt):
        return _root_or_level(nbt, "Sections")

    def block_names(self, nbt):
        sections = self._sections(nbt)
        if sections is None:
            return None
        names = set()
        for section in sections:
            palette = section.get("Palette") if hasattr(section, "get") else None
            for entry in _list(palette):
                name = palette_name(entry)
                if name is not None:
                    names.add(name)
        return frozenset(names)

    def biome_names(self, nbt):
        return None                      # Level.Biomes 是 IntArray 数字 id

    def tile_entity_count(self, nbt):
        return len(_list(_root_or_level(nbt, "TileEntities")))


class _Legacy(Access):
    """1.12 及更早：方块和群系都是数字 id，名字查询不支持。"""
    min_version = 0

    def block_names(self, nbt):
        return None

    def biome_names(self, nbt):
        return None


_IMPLS = (_Modern(), _Flattened(), _Legacy())


def access_for(version):
    """取 DataVersion 对应的访问器（取不超过它的最近一档）。"""
    for impl in _IMPLS:                  # 已按版本从高到低排列
        if version >= impl.min_version:
            return impl
    return _Legacy()


def access_for_chunk(nbt):
    return access_for(data_version(nbt))
