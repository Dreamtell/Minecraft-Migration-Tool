"""MCA Selector CSV 和项目 JSON 的有限选区互通，测试仅操作临时目录。"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

from core.mca.selection import Selection
from core.mca.selection_io import load_selection, save_selection


class SelectionIOTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="mca-selection-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.csv = self.root / "区块.CSV"
        self.json = self.root / "选区.json"
        self.selection = Selection.from_chunks([(-33, 7), (-1, -1), (1000, -1000)])
        self.selection.select_area(32, -64, 63, -33)

    def test_java_csv_output_has_absolute_chunks_and_compact_regions(self):
        save_selection(self.selection, self.csv)
        self.assertEqual(self.csv.read_bytes(),
                         b"-2;0;-33;7\n-1;-1;-1;-1\n1;-2\n31;-32;1000;-1000\n")
        self.assertEqual(load_selection(self.csv).dump(), self.selection.dump())

    def test_csv_with_bom_crlf_repeats_and_overlapping_whole_regions(self):
        self.csv.write_bytes(b"\xef\xbb\xbf-1;0;-1;1\r\n-1;0\r\n-1;0;-2;1\r\n"
                             b"0;0;2;3\r\n0;0;2;3")
        result = load_selection(str(self.csv))
        self.assertEqual(result.count(), 1025)
        self.assertIn((-32, 31), result)
        self.assertIn((-1, 0), result)
        self.assertIn((2, 3), result)

    def test_csv_rejects_mismatched_coordinates(self):
        for row in ("0;0;32;0", "-1;0;-33;7", "0;0;0;-1"):
            with self.subTest(row=row):
                self.csv.write_text("0;1\n" + row, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "第 2 行.*不属于"):
                    load_selection(self.csv)

    def test_csv_requires_two_or_four_integer_fields(self):
        for row in ("rx;rz", "1,2", "1;2;3", "1;2;", "1;2;3;4;5", "1; 0",
                    "1;1_0", "0;1.0", "2147483648;0", "0;-2147483649", ""):
            with self.subTest(row=row):
                self.csv.write_text(row + "\n", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "第 1 行"):
                    load_selection(self.csv)

    def test_native_json_in_both_directions(self):
        self.selection.save(self.json)
        self.assertEqual(load_selection(self.json).dump(), self.selection.dump())
        replacement = Selection.from_chunks([(9, -2)])
        save_selection(replacement, self.json)
        self.assertEqual(Selection.load_file(self.json).dump(), replacement.dump())

    def test_rejects_wrong_json_structure_or_version(self):
        valid = self.selection.dump()
        for data in (None, [], {}, {"version": 1}, {**valid, "extra": 3},
                     {**valid, "version": 2}, {**valid, "version": True},
                     {**valid, "version": 1.0}, {**valid, "inverted": 0},
                     {**valid, "inverted": "false"}, {**valid, "regions": []}):
            with self.subTest(data=data):
                self.json.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_selection(self.json)

    def test_json_requires_canonical_keys_and_1024_bit_masks(self):
        mask = "ff" * 128
        for key, value in [("1", mask), ("00,1", mask), ("+1,-2", mask),
                           ("1,2,3", mask), ("0,2147483648", mask), ("1,2", None),
                           ("1,2", "gg" * 128), ("1,2", mask[:-2]),
                           ("1,2", "00" * 128), ("1,2", mask + "00")]:
            with self.subTest(key=key, value=value):
                data = {**self.selection.dump(), "regions": {key: value}}
                self.json.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_selection(self.json)

    def test_json_rejects_duplicate_keys_and_truncation(self):
        self.json.write_text('{"version":1,"inverted":false,"regions":{},"regions":{}}',
                             encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "重复"):
            load_selection(self.json)
        self.json.write_text('{"version":', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "第 1 行"):
            load_selection(self.json)

    def test_no_inverted_selections_in_either_format(self):
        self.csv.write_text("inverted\n1;2\n", encoding="utf-8")
        inverted = self.selection.inverted_selection()
        inverted.save(self.json)
        for path in (self.csv, self.json):
            before = path.read_bytes()
            with self.assertRaisesRegex(ValueError, "反选"):
                load_selection(path)
            with self.assertRaisesRegex(ValueError, "反选"):
                save_selection(inverted, path)
            self.assertEqual(path.read_bytes(), before)

    def test_empty_and_large_selections_roundtrip(self):
        batch = Selection.from_chunks((x, x // 3) for x in range(-8000, 8000))
        for path in (self.csv, self.json):
            save_selection(Selection(), path)
            self.assertTrue(load_selection(path).is_empty())
            save_selection(batch, path)
            self.assertEqual(load_selection(path).dump(), batch.dump())

    def test_unknown_suffix_or_unrelated_file_preserved(self):
        for path, original in ((self.root / "other.txt", b"1;2\n"),
                               (self.csv, b"column,other\n"), (self.json, b'{"settings":true}')):
            path.write_bytes(original)
            with self.assertRaises(ValueError):
                load_selection(path)
            with self.assertRaises(ValueError):
                save_selection(self.selection, path)
            self.assertEqual(path.read_bytes(), original)

    def test_invalid_encoding_rejected(self):
        for path in (self.csv, self.json):
            path.write_bytes(b"\xff\xfe")
            with self.assertRaisesRegex(ValueError, "UTF-8"):
                load_selection(path)

    def test_replace_or_flush_failure_preserves_original_and_cleans_up(self):
        self.csv.write_bytes(b"1;2\n")
        for operation in ("replace", "fsync"):
            with mock.patch("core.mca.selection_io.os." + operation,
                            side_effect=OSError("failure")):
                with self.assertRaises(OSError):
                    save_selection(self.selection, self.csv)
            self.assertEqual(self.csv.read_bytes(), b"1;2\n")
            self.assertEqual(list(self.root.iterdir()), [self.csv])

    def test_concurrent_external_change_is_not_overwritten(self):
        self.csv.write_bytes(b"1;2\n")
        with mock.patch("core.mca.selection_io.os.fsync",
                        side_effect=lambda _: self.csv.write_bytes(b"edited elsewhere")):
            with self.assertRaisesRegex(ValueError, "变化"):
                save_selection(self.selection, self.csv)
        self.assertEqual(self.csv.read_bytes(), b"edited elsewhere")
        self.assertEqual(list(self.root.iterdir()), [self.csv])

    def test_whole_region_must_expand_to_valid_absolute_coordinates(self):
        for rx in (1 << 26, -(1 << 26) - 1):
            self.csv.write_text(f"{rx};0", encoding="utf-8")
            out_of_bounds = Selection()
            out_of_bounds.select_area(rx * 32, 0, rx * 32 + 31, 31)
            out_of_bounds.save(self.json)
            for path in (self.csv, self.json):
                with self.subTest(rx=rx, suffix=path.suffix):
                    with self.assertRaisesRegex(ValueError, "32 位"):
                        load_selection(path)
                    with self.assertRaisesRegex(ValueError, "32 位"):
                        save_selection(out_of_bounds, path)
        self.csv.write_text("-67108864;67108863", encoding="utf-8")
        self.assertEqual(load_selection(self.csv).count(), 1024)

    def test_invalid_chunk_coordinate_aborts_before_publish(self):
        self.csv.write_bytes(b"1;2\n")
        self.selection.add_chunk(1 << 31, 0)
        with self.assertRaisesRegex(ValueError, "32 位"):
            save_selection(self.selection, self.csv)
        self.assertEqual(self.csv.read_bytes(), b"1;2\n")
        self.assertEqual(list(self.root.iterdir()), [self.csv])


if __name__ == "__main__":
    unittest.main()
