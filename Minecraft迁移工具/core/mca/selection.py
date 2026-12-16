# core/mca/selection.py
"""区块选择集：按区域存 1024 位掩码，可带"反选"标志。

移植自 MCA Selector 的 selection/ChunkSet 与 Selection，语义保持一致：

  * 区块在区域内的序号 = (x & 31) + (z & 31) * 32，区域坐标 = 区块坐标 >> 5
  * 每个区域一个 1024 位掩码（这里直接用 Python int，位运算和 bit_count 都是 C 速度）
  * 反选（inverted）表示"除了存下来的这些区块，其它全选"。世界是无限的，所以
    反选状态下 count()/iter_chunks() 没有意义，直接报错，而不是编一个数出来
  * 半径扩展用 (半径 + 0.3)² 做圆判据，与 Java 版一致（避免边缘锯齿）

这个模块不做 I/O，也不碰 NBT；存盘格式是本项目自己的 JSON（见 dump/load），
不是 MCA Selector 的 CSV 选区文件。
"""

import json
import operator
from pathlib import Path

CHUNKS_PER_REGION = 1024
REGION_WIDTH = 32
_ALL = (1 << CHUNKS_PER_REGION) - 1
_BYTES = CHUNKS_PER_REGION // 8          # 128
# 每行最低位为 1。乘以一个 32 位行掩码，就把它复制到区域的全部 32 行。
_ROW_STARTS = sum(1 << (z * REGION_WIDTH) for z in range(REGION_WIDTH))


def chunk_index(chunk_x, chunk_z):
    """区块坐标 -> 区域内序号 0..1023（负坐标也对）。"""
    return (chunk_x & 31) + (chunk_z & 31) * 32


def chunk_to_region(chunk_x, chunk_z):
    """区块坐标 -> 区域坐标（算术右移 5，负坐标与 Java 一致）。"""
    return (chunk_x >> 5, chunk_z >> 5)


class ChunkSet:
    """一个区域里最多 1024 个区块的位集合。"""

    __slots__ = ("_bits",)

    def __init__(self, bits=0):
        if not 0 <= bits <= _ALL:
            raise ValueError("bits 超出 1024 位范围")
        self._bits = bits

    # ---------------------------------------------------------------- 位操作

    def get(self, index):
        self._check(index)
        return bool((self._bits >> index) & 1)

    def set(self, index):
        self._check(index)
        self._bits |= 1 << index

    def clear(self, index):
        self._check(index)
        self._bits &= ~(1 << index)

    def toggle(self, index):
        self._check(index)
        self._bits ^= 1 << index

    def clear_all(self):
        self._bits = 0

    def fill(self):
        self._bits = _ALL

    def flip(self):
        """返回补集（在 1024 位范围内）。"""
        return ChunkSet(_ALL ^ self._bits)

    @staticmethod
    def _check(index):
        if not 0 <= index < CHUNKS_PER_REGION:
            raise IndexError("区块序号要在 0..1023：%r" % (index,))

    # ---------------------------------------------------------------- 运算

    def __or__(self, other):
        return ChunkSet(self._bits | other._bits)

    def __and__(self, other):
        return ChunkSet(self._bits & other._bits)

    def __sub__(self, other):                # Java 的 andNot
        return ChunkSet(self._bits & ~other._bits)

    def __xor__(self, other):
        return ChunkSet(self._bits ^ other._bits)

    def xnor(self, other):
        return ChunkSet(_ALL ^ (self._bits ^ other._bits))

    def __ior__(self, other):
        self._bits |= other._bits
        return self

    def __iand__(self, other):
        self._bits &= other._bits
        return self

    def __isub__(self, other):
        self._bits &= ~other._bits
        return self

    def __ixor__(self, other):
        self._bits ^= other._bits
        return self

    # ---------------------------------------------------------------- 查询

    def __len__(self):
        return self._bits.bit_count()

    def __bool__(self):
        return self._bits != 0

    def __contains__(self, index):
        return self.get(index)

    def __iter__(self):
        """按序号升序产出已选中的区块序号。"""
        bits = self._bits
        while bits:
            low = bits & -bits
            yield low.bit_length() - 1
            bits ^= low

    @property
    def bits(self):
        """1024 位整数本身（只读用法）。"""
        return self._bits

    def __eq__(self, other):
        return isinstance(other, ChunkSet) and self._bits == other._bits

    def __hash__(self):
        return hash(self._bits)

    def __repr__(self):
        return "<ChunkSet %d/%d>" % (len(self), CHUNKS_PER_REGION)

    def indices(self):
        return list(self)

    def copy(self):
        return ChunkSet(self._bits)

    # ---------------------------------------------------------------- 序列化

    def to_bytes(self):
        return self._bits.to_bytes(_BYTES, "little")

    @classmethod
    def from_bytes(cls, data):
        if len(data) != _BYTES:
            raise ValueError("ChunkSet 需要 %d 字节，收到 %d" % (_BYTES, len(data)))
        return cls(int.from_bytes(data, "little"))

    def to_hex(self):
        return self.to_bytes().hex()

    @classmethod
    def from_hex(cls, text):
        return cls.from_bytes(bytes.fromhex(text))


class Selection:
    """跨区域的区块选择。regions 的键是 (区域x, 区域z)，值是 ChunkSet。"""

    def __init__(self, inverted=False):
        self.regions = {}
        self.inverted = bool(inverted)

    # ---------------------------------------------------------------- 单个区块

    def _raw(self, region):
        chunk_set = self.regions.get(region)
        return chunk_set.bits if chunk_set is not None else 0

    def _set_raw(self, region, bits):
        if bits:
            self.regions[region] = ChunkSet(bits)
        else:
            self.regions.pop(region, None)

    def is_chunk_selected(self, chunk_x, chunk_z):
        """是否被选中（已经考虑反选）。"""
        raw = (self._raw(chunk_to_region(chunk_x, chunk_z)) >> chunk_index(chunk_x, chunk_z)) & 1
        return bool(raw) != self.inverted

    def add_chunk(self, chunk_x, chunk_z):
        """把区块加进原始集（不看反选；与 Java 的 addChunk 一致）。"""
        region = chunk_to_region(chunk_x, chunk_z)
        self._set_raw(region, self._raw(region) | (1 << chunk_index(chunk_x, chunk_z)))

    def remove_chunk(self, chunk_x, chunk_z):
        """把区块从原始集里去掉（不看反选）。"""
        region = chunk_to_region(chunk_x, chunk_z)
        self._set_raw(region, self._raw(region) & ~(1 << chunk_index(chunk_x, chunk_z)))

    def set_selected(self, chunk_x, chunk_z, selected=True):
        """让 is_chunk_selected 结果变成 selected（会考虑反选）。"""
        raw_should_be_set = bool(selected) != self.inverted
        if raw_should_be_set:
            self.add_chunk(chunk_x, chunk_z)
        else:
            self.remove_chunk(chunk_x, chunk_z)

    def toggle_chunk(self, chunk_x, chunk_z):
        self.set_selected(chunk_x, chunk_z, not self.is_chunk_selected(chunk_x, chunk_z))

    # ---------------------------------------------------------------- 区域

    def chunks_in_region(self, region_x, region_z):
        """该区域原始集的副本（不含反选含义）；没登记过返回空集。"""
        chunk_set = self.regions.get((region_x, region_z))
        return chunk_set.copy() if chunk_set is not None else ChunkSet()

    def region_coords(self):
        """登记过的区域坐标，升序。"""
        return sorted(self.regions)

    def __len__(self):
        return len(self.regions)

    def is_empty(self):
        return not self.inverted and not self.regions

    def clear(self):
        self.regions.clear()
        self.inverted = False

    # ---------------------------------------------------------------- 批量选择

    def select_area(self, x1, z1, x2, z2, selected=True):
        """把区块坐标矩形 [x1..x2] × [z1..z2]（含端点）设为 selected。"""
        x1, x2 = sorted((operator.index(x1), operator.index(x2)))
        z1, z2 = sorted((operator.index(z1), operator.index(z2)))
        rx1, left = divmod(x1, REGION_WIDTH)
        rx2, right = divmod(x2, REGION_WIDTH)
        rz1, top = divmod(z1, REGION_WIDTH)
        rz2, bottom = divmod(z2, REGION_WIDTH)
        first_rows = _ALL << (top * REGION_WIDTH)
        last_rows = (1 << ((bottom + 1) * REGION_WIDTH)) - 1
        clear_bits = selected == self.inverted  # 反选时选中区块要清掉原始位

        for rx in range(rx1, rx2 + 1):
            start = left if rx == rx1 else 0
            stop = right + 1 if rx == rx2 else REGION_WIDTH
            row = ((1 << (stop - start)) - 1) << start
            columns = row * _ROW_STARTS
            for rz in range(rz1, rz2 + 1):
                mask = columns
                # 同一个区域可能同时落在两条边上，需分别裁剪。
                if rz == rz1:
                    mask &= first_rows
                if rz == rz2:
                    mask &= last_rows
                region = (rx, rz)
                current = self._raw(region)
                updated = current & ~mask if clear_bits else current | mask
                if updated != current:
                    self._set_raw(region, updated)

    def deselect_area(self, x1, z1, x2, z2):
        self.select_area(x1, z1, x2, z2, selected=False)

    def select_disc(self, center_x, center_z, radius, bounds=None):
        """选中以 (center_x, center_z) 为圆心、半径 radius 个区块的圆盘。

        bounds 不为 None 时只在 bounds 选中的区块里选（与 Java 的 addRadius 一致）。
        半径判据是 (radius + 0.3)²，与 Java 版相同。
        """
        self._disc(center_x, center_z, radius, bounds, lambda x, z: self._select_effective(x, z))

    def add_radius(self, radius, bounds=None):
        """以当前已选中的每个区块为圆心向外扩 radius（Java 的 addRadius）。"""
        if self.inverted:
            raise ValueError("反选状态下没有有限的区块集合可以扩展")
        centers = list(self.iter_chunks())
        for cx, cz in centers:
            self._disc(cx, cz, radius, bounds, lambda x, z: self._select_effective(x, z))

    def _select_effective(self, x, z):
        self.set_selected(x, z, True)

    def _disc(self, center_x, center_z, radius, bounds, action):
        if radius < 0:
            raise ValueError("半径不能是负数")
        radius_squared = (float(radius) + 0.3) ** 2
        for x in range(center_x - radius, center_x + radius + 1):
            for z in range(center_z - radius, center_z + radius + 1):
                dx = x - center_x
                dz = z - center_z
                if dx * dx + dz * dz > radius_squared:
                    continue
                if bounds is not None and not bounds.is_chunk_selected(x, z):
                    continue
                action(x, z)

    # ---------------------------------------------------------------- 集合运算

    def per_region_bits(self, region):
        """该区域的有效位（已把反选算进去）。"""
        bits = self._raw(region)
        return (_ALL ^ bits) if self.inverted else bits

    def merged(self, other):
        """返回 self ∪ other（按有效集合算）。"""
        result = Selection()
        if not self.inverted and not other.inverted:
            for region in set(self.regions) | set(other.regions):
                result._set_raw(region, self._raw(region) | other._raw(region))
            return result
        result.inverted = True
        # 并集 = ~(两个反选集的"洞"的交集)；非反选的一边贡献自己已选的位
        keys = set(self.regions) | set(other.regions)
        for region in keys:
            holes_self = self._raw(region) if self.inverted else 0
            holes_other = other._raw(region) if other.inverted else 0
            if self.inverted and other.inverted:
                holes = holes_self & holes_other
            elif self.inverted:
                holes = holes_self & ~other._raw(region)
            else:
                holes = holes_other & ~self._raw(region)
            result._set_raw(region, holes)
        return result

    def subtracted(self, other):
        """返回 self - other（按有效集合算）。"""
        result = Selection()
        keys = set(self.regions) | set(other.regions)
        if not self.inverted and not other.inverted:
            for region in keys:
                result._set_raw(region, self._raw(region) & ~other._raw(region))
            return result
        if not self.inverted and other.inverted:
            # 自己的位 ∧ 对方的有效集 = 自己的位 ∧ ~(对方的洞)
            for region in keys:
                result._set_raw(region, self._raw(region) & ~other._raw(region))
            return result
        result.inverted = True
        for region in keys:
            holes_self = self._raw(region) if self.inverted else 0
            if self.inverted and other.inverted:
                # ~H_self - ~H_other = H_other - H_self
                holes = other._raw(region) & ~holes_self
            else:
                # ~H_self - B_other = ~(H_self ∪ B_other)
                holes = holes_self | other._raw(region)
            result._set_raw(region, holes)
        return result

    def merge(self, other):
        merged = self.merged(other)
        self.regions, self.inverted = merged.regions, merged.inverted
        return self

    def subtract(self, other):
        subtracted = self.subtracted(other)
        self.regions, self.inverted = subtracted.regions, subtracted.inverted
        return self

    def inverted_selection(self):
        """返回有效集合的补集（只翻标志，位不动）。"""
        result = Selection(not self.inverted)
        result.regions = {region: chunk_set.copy()
                          for region, chunk_set in self.regions.items()}
        return result

    def invert(self):
        """就地取补。"""
        self.inverted = not self.inverted
        return self

    def copy(self):
        result = Selection(self.inverted)
        result.regions = {region: chunk_set.copy()
                          for region, chunk_set in self.regions.items()}
        return result

    # ---------------------------------------------------------------- 统计与遍历

    def count(self):
        """选中的区块数。反选时无意义，报错。"""
        if self.inverted:
            raise ValueError("反选状态下区块数是无限的；请先 invert() 回来或指定范围")
        return sum(chunk_set.bits.bit_count() for chunk_set in self.regions.values())

    def count_in_area(self, x1, z1, x2, z2):
        """矩形（区块坐标，含端点）里被选中的区块数，反选状态也能算。"""
        x1, x2 = sorted((x1, x2))
        z1, z2 = sorted((z1, z2))
        total = 0
        for x in range(x1, x2 + 1):
            for z in range(z1, z2 + 1):
                if self.is_chunk_selected(x, z):
                    total += 1
        return total

    def iter_chunks(self):
        """按区域、再按序号产出被选中的 (区块x, 区块z)。反选时没有有限集合，报错。"""
        if self.inverted:
            raise ValueError("反选状态下没有有限的区块集合可以遍历")
        for (rx, rz) in sorted(self.regions):
            chunk_set = self.regions[(rx, rz)]
            for i in chunk_set:
                yield rx * 32 + i % 32, rz * 32 + i // 32

    def __iter__(self):
        return self.iter_chunks()

    def __contains__(self, chunk):
        return self.is_chunk_selected(chunk[0], chunk[1])

    # ---------------------------------------------------------------- 持久化

    def dump(self):
        """JSON 可序列化的字典。只为非空区域写位串。"""
        return {
            "version": 1,
            "inverted": self.inverted,
            "regions": {"%d,%d" % r: chunk_set.to_hex()
                        for r, chunk_set in sorted(self.regions.items()) if chunk_set},
        }

    @classmethod
    def load(cls, data):
        version = data.get("version")
        if version != 1:
            raise ValueError("不认识的选择集版本：%r" % (version,))
        result = cls(bool(data.get("inverted", False)))
        for key, hexed in (data.get("regions") or {}).items():
            rx, rz = key.split(",")
            chunk_set = ChunkSet.from_hex(hexed)
            if chunk_set:                        # 空位串不登记，和 dump 对称
                result.regions[(int(rx), int(rz))] = chunk_set
        return result

    def save(self, path):
        Path(path).write_text(json.dumps(self.dump(), ensure_ascii=False, indent=1),
                              encoding="utf-8")

    @classmethod
    def load_file(cls, path):
        return cls.load(json.loads(Path(path).read_text(encoding="utf-8")))

    @classmethod
    def from_chunks(cls, chunks):
        """[(x, z), ...] -> Selection。"""
        selection = cls()
        for x, z in chunks:
            selection.add_chunk(x, z)
        return selection

    def __repr__(self):
        return "<Selection %s%d 个区域>" % ("反选 " if self.inverted else "", len(self.regions))
