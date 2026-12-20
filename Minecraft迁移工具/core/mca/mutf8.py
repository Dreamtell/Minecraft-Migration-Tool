# core/mca/mutf8.py
"""Java「修改版 UTF-8」(MUTF-8) 编解码，并把它装进 nbtlib。

为什么需要：
    Minecraft 的 NBT 字符串走 Java 的 DataOutputStream.writeUTF，那是 MUTF-8，
    和标准 UTF-8 有两处不同：
      1. U+0000 写成 C0 80，而不是 00；
      2. 码点 >= U+10000 先拆成 UTF-16 代理对，两个代理各写成 3 字节（共 6 字节）。
    nbtlib 用的是标准 UTF-8（读时 errors="replace"），所以：
      - 读到含 NUL 或 emoji 的字符串，内容变成替换字符，信息已经丢了；
      - 写出去的 emoji 是 4 字节序列，Minecraft 的 readUTF 读不了，整个区块报废。
    只要这个工具会改写区块，就必须先修这个。

做法：
    nbtlib 里读写字符串的函数是模块级名字，tag.py 与 nbt.py 各有一份绑定，
    install() 把这两处都换成 MUTF-8 版本。重复调用无副作用。

解码对"别的工具写出的标准 UTF-8 四字节序列"是宽容的（照标准 UTF-8 解开），
写回时统一规整成 MUTF-8。Minecraft 本身读不了那种数据，所以它不会出现在能正常
运行的存档里；宽容只是为了让修复它成为可能。
"""

import struct

_NBTLIB_PATCHED = "_mca_mutf8"


def encode_mutf8(text):
    """str -> MUTF-8 字节。"""
    if text.isascii() and "\0" not in text:
        return text.encode("ascii")
    # 先转 UTF-16：码点 >= U+10000 自动拆成代理对，孤立代理原样放行
    units = text.encode("utf-16-be", "surrogatepass")
    out = bytearray()
    for (u,) in struct.iter_unpack(">H", units):
        if 0 < u < 0x80:
            out.append(u)
        elif u < 0x800:                      # 含 u == 0：C0 80
            out.append(0xC0 | (u >> 6))
            out.append(0x80 | (u & 0x3F))
        else:
            out.append(0xE0 | (u >> 12))
            out.append(0x80 | ((u >> 6) & 0x3F))
            out.append(0x80 | (u & 0x3F))
    return bytes(out)


def decode_mutf8(data):
    """MUTF-8 字节 -> str。格式非法时抛 ValueError。"""
    try:
        # 合法的标准 UTF-8（不含 C0 80 / 代理）两者解出来完全一样，走 C 实现
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return _decode_slow(data)


def _decode_slow(data):
    units = []
    i, n = 0, len(data)
    while i < n:
        c = data[i]
        if c < 0x80:
            units.append(c)
            i += 1
        elif c >> 5 == 0b110:
            _need(data, i, 2)
            units.append(((c & 0x1F) << 6) | (data[i + 1] & 0x3F))
            i += 2
        elif c >> 4 == 0b1110:
            _need(data, i, 3)
            units.append(((c & 0x0F) << 12) | ((data[i + 1] & 0x3F) << 6)
                         | (data[i + 2] & 0x3F))
            i += 3
        elif c >> 3 == 0b11110:              # 宽容：标准 UTF-8 的 4 字节写法
            _need(data, i, 4)
            cp = (((c & 0x07) << 18) | ((data[i + 1] & 0x3F) << 12)
                  | ((data[i + 2] & 0x3F) << 6) | (data[i + 3] & 0x3F))
            if not 0x10000 <= cp <= 0x10FFFF:
                raise ValueError("非法的四字节序列，偏移 %d" % i)
            cp -= 0x10000
            units.append(0xD800 | (cp >> 10))
            units.append(0xDC00 | (cp & 0x3FF))
            i += 4
        else:
            raise ValueError("非法的 MUTF-8 起始字节 0x%02X，偏移 %d" % (c, i))
    raw = struct.pack(">%dH" % len(units), *units)
    return raw.decode("utf-16-be", "surrogatepass")


def _need(data, i, count):
    if i + count > len(data):
        raise ValueError("MUTF-8 序列被截断，偏移 %d" % i)
    for k in range(1, count):
        if data[i + k] & 0xC0 != 0x80:
            raise ValueError("MUTF-8 后续字节格式不对，偏移 %d" % (i + k))


def install():
    """把 nbtlib 的字符串读写换成 MUTF-8。返回 True 表示这次真的换了。"""
    import nbtlib.nbt as nbt_mod
    import nbtlib.tag as tag_mod

    if getattr(tag_mod.read_string, _NBTLIB_PATCHED, False):
        return False

    def read_string(fileobj, byteorder="big"):
        length = tag_mod.read_numeric(tag_mod.USHORT, fileobj, byteorder)
        data = fileobj.read(length)
        if len(data) != length:
            raise EOFError("NBT 字符串被截断：需要 %d 字节，只有 %d" % (length, len(data)))
        return decode_mutf8(data)

    def write_string(value, fileobj, byteorder="big"):
        data = encode_mutf8(value)
        if len(data) > 0xFFFF:
            raise ValueError("NBT 字符串编码后 %d 字节，超过 65535 上限" % len(data))
        tag_mod.write_numeric(tag_mod.USHORT, len(data), fileobj, byteorder)
        fileobj.write(data)

    setattr(read_string, _NBTLIB_PATCHED, True)
    setattr(write_string, _NBTLIB_PATCHED, True)
    for mod in (tag_mod, nbt_mod):           # 两个模块各自绑定了一份名字
        mod.read_string = read_string
        mod.write_string = write_string
    return True
