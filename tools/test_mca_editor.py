"""单区块 NBT 编辑和批量字段校验，使用临时区域文件。"""

import sys
import tempfile
import unittest
from pathlib import Path

import nbtlib as nbt

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

from core.mca import editor
from core.mca.region import Region
from core.mca.selection import Selection


class ScalarTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.world = Path(tmp.name) / "world"
        self.file = self.world / "region/r.0.0.mca"
        self.file.parent.mkdir(parents=True)
        self.selection = Selection()
        self.selection.add_chunk(0, 0)

    def write_chunk(self, legacy=False):
        fields = nbt.Compound({
            "xPos": nbt.Int(0), "zPos": nbt.Int(0), "Status": nbt.String("full"),
            "InhabitedTime": nbt.Long(123), "LastUpdate": nbt.Long(456),
            "isLightOn": nbt.Byte(1), "TerrainPopulated": nbt.Byte(0),
            "LightPopulated": nbt.Byte(1),
            "mod": nbt.Compound({
                "Status": nbt.Int(-1), "Power": nbt.Float(2.5), "Cost": nbt.Double(-0.125),
                "Levels": nbt.List[nbt.Short]([nbt.Short(3)]),
            }),
        })
        data = nbt.File({"Level": fields} if legacy else fields)
        data["DataVersion"] = nbt.Int(2586 if legacy else 3465)
        region = Region.open(self.file)
        region.set_chunk(0, data)
        region.save()

    def test_numeric_text_round_trip_and_nested_mod_fields(self):
        self.write_chunk()
        info = editor.inspect_chunk(self.world, (0, 0))
        values = {path: text for path, kind, text in info["fields"]}
        self.assertEqual(values[("InhabitedTime",)], "123")
        self.assertEqual(values[("mod", "Power")], "2.5")
        self.assertEqual(values[("mod", "Cost")], "-0.125")
        self.assertEqual(values[("mod", "Levels", 0)], "3")
        plan = editor.edit_chunks(self.world, self.selection, {"changes": values})
        self.assertEqual(plan["changed"], 0)

        changes = {("mod", "Status"): "-2", ("mod", "Levels", 0): "7",
                   ("InhabitedTime",): "999"}
        request = {"changes": changes}
        plan = editor.edit_chunks(self.world, self.selection, request, expected=info["stamps"])
        editor.edit_chunks(self.world, self.selection, request, expected=plan["stamps"],
                           backup=self.world.parent / "backup")
        saved = Region.open(self.file).get_chunk(0)
        self.assertEqual(saved["mod"]["Status"], -2)
        self.assertIsInstance(saved["mod"]["Status"], nbt.Int)
        self.assertEqual(saved["mod"]["Levels"][0], 7)
        self.assertIsInstance(saved["mod"]["Levels"][0], nbt.Short)
        self.assertEqual(saved["InhabitedTime"], 999)
        self.assertIsInstance(saved["InhabitedTime"], nbt.Long)

    def test_chunk_fields_have_same_checks_in_both_editors(self):
        invalid = {"Status": "  ", "LastUpdate": "-1", "InhabitedTime": "-2",
                   "isLightOn": "2", "TerrainPopulated": "-1", "LightPopulated": "2"}
        for legacy in (False, True):
            self.write_chunk(legacy)
            before = self.file.read_bytes()
            for name, text in invalid.items():
                path = ("Level", name) if legacy else (name,)
                for request in ({"field": name, "value": text}, {"changes": {path: text}}):
                    with self.subTest(request=request), self.assertRaises(ValueError):
                        editor.edit_chunks(self.world, self.selection, request)
            self.assertEqual(self.file.read_bytes(), before)

    def test_refuse_protected_or_non_scalar_paths(self):
        self.write_chunk()
        for path in (("xPos",), ("mod",), ("mod", "Levels")):
            with self.subTest(path=path), self.assertRaises(ValueError):
                editor.edit_chunks(self.world, self.selection, {"changes": {path: "1"}})


if __name__ == "__main__":
    unittest.main()
