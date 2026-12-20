# -*- coding: utf-8 -*-
"""core.mca 编码层：MUTF-8、LZ4Block、压缩分发、nbtlib 补丁。

标准答案来自真实的 JDK / lz4-java（tools/_mca_truth.py），不是手算的；
run: python tools/test_mca_codec.py
"""

import gzip
import io
import random
import struct
import sys
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Minecraft迁移工具"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import nbtlib
from nbtlib import tag

from core.mca import compression as C
from core.mca import lz4block as L
from core.mca import mutf8, nbtio
from core.mca.errors import (ChunkReadError, DecompressionError,
                             UnsupportedCompressionError)

import _mca_truth as T

try:
    import xxhash
except ImportError:                                  # 可选依赖
    xxhash = None

PLAIN_A = (b"minecraft:stone " * 200)[:3000]
PLAIN_B = bytes.fromhex(T.LZ4_B_IN)
PLAIN_C = bytes((i * 7) % 251 for i in range(150000))
PLAIN_D = b""


class Mutf8Tests(unittest.TestCase):
    def test_encode_matches_jdk(self):
        for text, hexed in T.MUTF8:
            with self.subTest(text=text):
                self.assertEqual(mutf8.encode_mutf8(text).hex(), hexed)

    def test_decode_matches_jdk(self):
        for text, hexed in T.MUTF8:
            with self.subTest(text=text):
                self.assertEqual(mutf8.decode_mutf8(bytes.fromhex(hexed)), text)

    def test_roundtrip_random_unicode(self):
        # Python 的 str 能装"相邻的高、低代理"两个独立字符，Java 的 UTF-16 里这一对
        # 就是同一个补充平面字符，写出的字节必然相同、读回来是规范形式。
        # 所以比较前先规范化，并断言规范化不改变写出的字节。
        def canonical(s):
            return s.encode("utf-16-be", "surrogatepass").decode("utf-16-be", "surrogatepass")

        rnd = random.Random(7)
        pool = [0, 1, 0x7F, 0x80, 0x7FF, 0x800, 0xFFFF, 0x10000, 0x1F600, 0x10FFFF, 0xD800, 0xDFFF]
        for _ in range(500):
            chars = []
            for _ in range(rnd.randint(0, 12)):
                cp = rnd.choice(pool) if rnd.random() < 0.6 else rnd.randint(0, 0x2FFFF)
                chars.append(chr(cp))
            text = "".join(chars)
            encoded = mutf8.encode_mutf8(text)
            self.assertEqual(encoded, mutf8.encode_mutf8(canonical(text)), repr(text))
            self.assertEqual(mutf8.decode_mutf8(encoded), canonical(text), repr(text))
            self.assertEqual(mutf8.encode_mutf8(mutf8.decode_mutf8(encoded)), encoded, repr(text))

    def test_decode_rejects_garbage(self):
        for bad in (b"\xff", b"\xe4\xb8", b"\xc3\x28", b"\x80", b"\xf8\x88\x80\x80\x80"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    mutf8.decode_mutf8(bad)

    def test_decode_tolerates_standard_utf8_four_byte_form(self):
        # 别的工具写出的标准 UTF-8 emoji：宽容地读，写回时规整成 MUTF-8
        text = mutf8.decode_mutf8("\U0001F600".encode("utf-8"))
        self.assertEqual(text, "\U0001F600")
        self.assertEqual(mutf8.encode_mutf8(text).hex(), "eda0bdedb880")

    def test_install_is_idempotent(self):
        mutf8.install()
        self.assertFalse(mutf8.install())

    def test_nbtlib_writes_java_compatible_strings(self):
        f = nbtlib.File({"name": tag.String("a\0b \U0001F600")}, root_name="")
        raw = nbtio.serialize_nbt(f)
        self.assertIn(b"a\xc0\x80b ", raw)                       # NUL 写成 C0 80
        self.assertIn(bytes.fromhex("eda0bdedb880"), raw)          # emoji 写成代理对
        self.assertNotIn(b"\xf0\x9f", raw)                         # 不能有标准 UTF-8 四字节
        back = nbtio.parse_nbt(raw)
        self.assertEqual(str(back["name"]), "a\0b \U0001F600")

    def test_nbtlib_root_name_goes_through_mutf8(self):
        f = nbtlib.File({"x": tag.Int(1)}, root_name="中\0")
        back = nbtio.parse_nbt(nbtio.serialize_nbt(f))
        self.assertEqual(back.root_name, "中\0")

    def test_write_rejects_string_over_65535_bytes(self):
        f = nbtlib.File({"s": tag.String("a" * 70000)}, root_name="")
        with self.assertRaises(ValueError):
            nbtio.serialize_nbt(f)

    def test_truncated_string_is_chunk_read_error(self):
        raw = b"\x0a\x00\x00" + b"\x08\x00\x01s" + b"\x00\x05ab"          # 声明 5 字节只有 2
        with self.assertRaises(ChunkReadError):
            nbtio.parse_nbt(raw)

    def test_non_compound_root_is_chunk_read_error(self):
        with self.assertRaises(ChunkReadError):
            nbtio.parse_nbt(b"\x09\x00\x00\x01\x00\x00\x00\x00")


class Xxh32Tests(unittest.TestCase):
    def test_known_values(self):
        self.assertEqual(L.xxh32_py(b"", 0), 0x02CC5D05)
        self.assertEqual(L.xxh32_py(b"a", 0), 0x550D7456)
        self.assertEqual(L.xxh32_py(b"abc", 0), 0x32D153FF)

    def test_matches_checksum_field_written_by_lz4_java(self):
        raw = bytes.fromhex(T.LZ4_A_OUT)
        (check,) = struct.unpack_from("<I", raw, 17)
        self.assertEqual(L.xxh32_py(PLAIN_A, L.SEED) & L.CHECK_MASK, check)

    @unittest.skipIf(xxhash is None, "xxhash 没装，跳过与 C 实现的对拍")
    def test_matches_c_implementation_for_every_branch(self):
        data = bytes((i * 31) % 253 for i in range(5000))
        for n in list(range(0, 70)) + [127, 128, 1000, 4097]:
            for seed in (0, L.SEED):
                self.assertEqual(L.xxh32_py(data[:n], seed),
                                 xxhash.xxh32_intdigest(data[:n], seed=seed), (n, seed))


class Lz4BlockTests(unittest.TestCase):
    PLAINS = {"A": PLAIN_A, "B": PLAIN_B, "C": PLAIN_C, "D": PLAIN_D}
    JDK = {"A": T.LZ4_A_OUT, "B": T.LZ4_B_OUT, "C": T.LZ4_C_OUT, "D": T.LZ4_D_OUT}

    def test_decompress_what_lz4_java_wrote(self):
        for k, plain in self.PLAINS.items():
            with self.subTest(case=k):
                self.assertEqual(L.decompress(bytes.fromhex(self.JDK[k])), plain)

    def test_compress_matches_lz4_java_where_output_is_deterministic(self):
        # B 是 RAW 块、D 只有结束块：与压缩器实现无关，必须逐字节相同。
        # A、C 的 LZ4 载荷取决于 liblz4 版本，只验证往返和块结构（见下）。
        self.assertEqual(L.compress(PLAIN_B).hex(), T.LZ4_B_OUT)
        self.assertEqual(L.compress(PLAIN_D).hex(), T.LZ4_D_OUT)

    def test_roundtrip(self):
        for k, plain in self.PLAINS.items():
            with self.subTest(case=k):
                self.assertEqual(L.decompress(L.compress(plain)), plain)

    def test_block_structure_of_compressed_output(self):
        out = L.compress(PLAIN_C)
        pos, sizes = 0, []
        while True:
            self.assertEqual(out[pos:pos + 8], b"LZ4Block")
            token = out[pos + 8]
            comp_len, orig_len, check = struct.unpack_from("<III", out, pos + 9)
            self.assertIn(token & 0xF0, (L.METHOD_RAW, L.METHOD_LZ4))
            self.assertEqual(token & 0x0F, 6)
            pos += L.HEADER_LENGTH
            if orig_len == 0:
                self.assertEqual((comp_len, check), (0, 0))
                break
            raw = L.decompress(out[pos - L.HEADER_LENGTH:pos + comp_len] + L.compress(b"")[-21:])
            self.assertEqual(check, L.xxh32_py(raw, L.SEED) & L.CHECK_MASK)
            sizes.append(orig_len)
            pos += comp_len
        self.assertEqual(sizes, [65536, 65536, 150000 - 2 * 65536])
        self.assertEqual(pos, len(out))

    def test_stream_without_end_block_is_accepted_at_block_boundary(self):
        out = L.compress(PLAIN_A)
        self.assertEqual(L.decompress(out[:-L.HEADER_LENGTH]), PLAIN_A)

    def _corrupt(self, mutate, data=None):
        buf = bytearray(data if data is not None else bytes.fromhex(T.LZ4_A_OUT))
        mutate(buf)
        with self.assertRaises(DecompressionError):
            L.decompress(bytes(buf))

    def test_bad_magic(self):
        self._corrupt(lambda b: b.__setitem__(0, ord("X")))

    def test_truncated_header(self):
        with self.assertRaises(DecompressionError):
            L.decompress(bytes.fromhex(T.LZ4_A_OUT)[:10])

    def test_truncated_payload(self):
        with self.assertRaises(DecompressionError):
            L.decompress(bytes.fromhex(T.LZ4_A_OUT)[:L.HEADER_LENGTH + 5])

    def test_flipped_payload_byte(self):
        self._corrupt(lambda b: b.__setitem__(L.HEADER_LENGTH + 3, b[L.HEADER_LENGTH + 3] ^ 0xFF))

    def test_flipped_checksum(self):
        self._corrupt(lambda b: b.__setitem__(17, b[17] ^ 0x01))

    def test_unknown_method(self):
        self._corrupt(lambda b: b.__setitem__(8, 0x30 | 6))

    def test_original_length_above_block_size(self):
        self._corrupt(lambda b: struct.pack_into("<I", b, 13, (1 << 16) + 1))

    def test_negative_length_fields(self):
        self._corrupt(lambda b: struct.pack_into("<I", b, 9, 0xFFFFFFFF))
        self._corrupt(lambda b: struct.pack_into("<I", b, 13, 0x80000000))

    def test_decompression_bomb_ratio(self):
        # 声明 64KiB 原始长度、却只有 100 字节载荷：超过 255 倍压缩比，不予解压
        def make(b):
            struct.pack_into("<I", b, 9, 100)
            struct.pack_into("<I", b, 13, 1 << 16)
        self._corrupt(make, bytes.fromhex(T.LZ4_A_OUT) + b"\0" * 200)

    def test_end_block_with_nonzero_checksum(self):
        end = bytearray(L.compress(b"")[-21:])
        end[17] = 1
        with self.assertRaises(DecompressionError):
            L.decompress(bytes(end))


class CompressionTests(unittest.TestCase):
    RAW = bytes((i * 13) % 256 for i in range(5000))

    def test_roundtrip_every_writable_type(self):
        for comp in sorted(C.WRITABLE):
            with self.subTest(comp=C.name_of(comp)):
                self.assertEqual(C.decompress(comp, C.compress(comp, self.RAW)), self.RAW)

    def test_type_zero_is_read_as_uncompressed(self):
        self.assertEqual(C.decompress(C.NONE, self.RAW), self.RAW)

    def test_custom_and_unknown_types_are_unsupported_chunk_errors(self):
        for comp in (C.CUSTOM, 9, 50):
            with self.subTest(comp=comp):
                with self.assertRaises(UnsupportedCompressionError) as cm:
                    C.decompress(comp, b"anything")
                self.assertIsInstance(cm.exception, ChunkReadError)

    def test_cannot_write_unsupported_types(self):
        for comp in (C.NONE, C.CUSTOM, 9):
            with self.assertRaises(UnsupportedCompressionError):
                C.compress(comp, self.RAW)

    def test_truncated_zlib_is_an_error(self):
        with self.assertRaises(DecompressionError):
            C.decompress(C.ZLIB, zlib.compress(b"x" * 1000)[:-5])

    def test_garbage_zlib_and_gzip_are_errors(self):
        with self.assertRaises(DecompressionError):
            C.decompress(C.ZLIB, b"not zlib at all")
        with self.assertRaises(DecompressionError):
            C.decompress(C.GZIP, b"not gzip at all")
        with self.assertRaises(DecompressionError):
            C.decompress(C.GZIP, gzip.compress(b"x" * 1000)[:-8])

    def test_gzip_output_is_deterministic(self):
        self.assertEqual(C.compress(C.GZIP, self.RAW), C.compress(C.GZIP, self.RAW))

    def test_external_flag_is_a_separate_bit(self):
        self.assertEqual(0x80 | C.ZLIB, 0x82)
        self.assertEqual(0x80 | C.LZ4, 0x84)
        self.assertEqual(C.EXTERNAL_FLAG, 0x80)


if __name__ == "__main__":
    unittest.main()
