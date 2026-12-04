# core/mca/nbtio.py
"""NBT 字节 <-> nbtlib 对象。

导入本模块会把 nbtlib 的字符串读写换成 Java 的 MUTF-8（见 mutf8.py），这是
进程级的：同一进程里别处用 nbtlib 读写 Minecraft 数据也会因此变得正确。
"""

import io

import nbtlib

from . import mutf8
from .errors import ChunkReadError

mutf8.install()


def parse_nbt(data):
    """未压缩的 NBT 字节 -> nbtlib.File（根必须是 Compound，保留根名）。

    任何解析失败都包成 ChunkReadError：nbtlib 对坏数据抛的异常五花八门
    （KeyError、TypeError、struct.error……），调用方不该逐个去接。
    """
    try:
        return nbtlib.File.parse(io.BytesIO(data))
    except Exception as exc:
        raise ChunkReadError("区块 NBT 解析失败：%s: %s" % (type(exc).__name__, exc)) from exc


def serialize_nbt(nbt_file):
    """nbtlib.File -> 未压缩的 NBT 字节（含根标签头）。"""
    buf = io.BytesIO()
    nbt_file.write(buf)
    return buf.getvalue()


def data_version(nbt_file):
    """区块根上的 DataVersion；1.9 之前的区块没有这个字段，返回 0（与 Java 版一致）。"""
    value = nbt_file.get("DataVersion")
    if value is None:
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0
