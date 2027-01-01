"""离线资源发现和读取，全部使用临时实例。"""

import json
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))
from core.mca import pack_sources as packs  # noqa: E402


TEX = "assets/demo/textures/block/foo.png"
MODEL = "assets/demo/models/block/foo.json"
STATE = "assets/demo/blockstates/foo.json"


class PackSourcesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.inst = self.root / "instances" / "整合包"
        self.world = self.inst / "saves" / "世界"
        self.world.mkdir(parents=True)
        self.reader = packs.AssetReader()
        self.addCleanup(self.reader.close)

    def archive(self, path, data=None):
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for name, content in (data or {TEX: b"abc"}).items():
                z.writestr(name, content)
        return path

    def enabled(self, *names):
        self.inst.joinpath("options.txt").write_text(
            "version:3120\nresourcePacks:" + json.dumps(list(names), ensure_ascii=False),
            encoding="utf-8-sig")

    def paths(self, dim, **kwargs):
        return [Path(name) for name, version in packs.discover_sources(dim, **kwargs)]

    def test_precedence_and_dimensions(self):
        b = self.archive(self.inst / "mods" / "B.jar")
        a = self.archive(self.inst / "mods" / "a.JAR")
        self.archive(self.inst / "mods" / "off.jar.disabled")
        self.archive(self.inst / "mods" / ".hidden.jar")
        self.archive(self.inst / "mods" / "ignored" / "off.jar")
        p1 = self.archive(self.inst / "resourcepacks" / "软包.zip")
        p2 = self.archive(self.inst / "resourcepacks" / "A.zip")
        self.archive(self.inst / "resourcepacks" / "off.zip")
        world = self.archive(self.world / "resources.zip")
        self.enabled("vanilla", "mod_resources", "file/软包.zip", "A.zip")
        for sub in ("", "DIM1", "DIM-1", "DIM42", "dimensions/mod/far/moon"):
            with self.subTest(sub=sub):
                dim = self.world / sub
                dim.mkdir(exist_ok=True, parents=True)
                self.assertEqual(packs.world_and_instance(dim), (self.world, self.inst))
                self.assertEqual(self.paths(dim), [a, b, p1, p2, world])
        self.enabled("file/A.zip", "file/软包.zip")
        self.assertEqual(self.paths(self.world), [a, b, p2, p1, world])

    def test_single_world_and_explicit_instance(self):
        jar = self.archive(self.inst / "mods" / "mod.jar")
        self.archive(self.root / "mods" / "unrelated.jar")
        world = self.root / "download" / "地图"
        own = self.archive(world / "resources.zip")
        for dim in (world, world / "DIM-1", world / "dimensions" / "demo" / "moon"):
            dim.mkdir(exist_ok=True, parents=True)
            self.assertEqual(packs.world_and_instance(dim), (world, None))
            self.assertEqual(packs.world_and_instance(dim, self.inst), (world, self.inst))
            self.assertEqual(self.paths(dim), [own])
            self.assertEqual(self.paths(dim, instance=self.inst), [jar, own])
        other = self.root / "other"
        mod = self.archive(other / "mods" / "different.jar")
        self.assertEqual(self.paths(self.world, instance=other), [mod])

    def test_server(self):
        jar = self.archive(self.root / "mods" / "mod.jar")
        dim = self.root / "world" / "DIM-1"
        dim.mkdir(parents=True)
        self.assertEqual(self.paths(dim), [jar])
        other = self.root / "custom"
        other.mkdir()
        self.assertEqual(self.paths(other), [])
        (self.root / "server.properties").touch()
        self.assertEqual(self.paths(other), [jar])

    def test_disabled_and_malformed_options(self):
        self.archive(self.inst / "other.zip")
        self.archive(self.inst / "resourcepacks" / "inactive.zip")
        self.enabled("file/../other.zip", "file/..\\other.zip", "file/", None, {}, 5)
        self.assertEqual(self.paths(self.world), [])
        self.inst.joinpath("options.txt").write_bytes(b"resourcePacks:[???")
        self.assertEqual(self.paths(self.world), [])

    def test_loose_fingerprint_and_asset_changes(self):
        base = self.inst / "resourcepacks" / "loose"
        texture = base / TEX
        texture.parent.mkdir(parents=True)
        texture.write_bytes(b"blue")
        self.enabled("file/loose")
        old = packs.discover_sources(self.world)
        self.assertEqual([p for p, _ in old], [str(base)])
        self.assertEqual(list(packs.iter_assets(base)), [TEX])
        self.assertEqual(self.reader.read(base, TEX), b"blue")
        (base / "logo.png").write_bytes(b"unrelated")
        self.assertEqual(old, packs.discover_sources(self.world))
        texture.write_bytes(b"orange")
        self.assertNotEqual(old, packs.discover_sources(self.world))
        self.assertEqual(self.reader.read(base, TEX), b"orange")

    def test_archive_index_and_reuse(self):
        assets = {STATE: b"state", MODEL: b"model", TEX: b"png", TEX + ".mcmeta": b"meta"}
        invalid = ["assets/demo/lang/en_us.json", "pack.mcmeta", "../" + TEX, "x.class",
                   "assets/demo/models/../x.json", "assets/demo/textures/x:foo.png"]
        jar = self.archive(self.inst / "mods" / "a.jar",
                           {**assets, **dict.fromkeys(invalid, b"no")})
        self.assertEqual(set(packs.iter_assets(jar)), set(assets))
        with mock.patch.object(zipfile, "ZipFile", wraps=zipfile.ZipFile) as opener:
            for name, data in assets.items():
                self.assertEqual(self.reader.read(jar, name), data)
            self.assertEqual(opener.call_count, 1)
        for name in invalid:
            self.assertIsNone(self.reader.read(jar, name))
        self.assertIsNone(self.reader.read(jar, TEX.replace("foo", "missing")))
        self.reader.close()
        self.reader.close()

    def test_broken_and_oversized(self):
        bad = self.root / "bad.jar"
        bad.write_bytes(b"not a jar")
        self.assertEqual(list(packs.iter_assets(bad)), [])
        self.assertIsNone(self.reader.read(bad, TEX))
        jar = self.archive(self.root / "big.jar", {STATE: b"x" * (packs._MAX_JSON + 1)})
        self.assertIsNone(self.reader.read(jar, STATE))
        self.assertIsNone(self.reader.read(self.root, "assets/demo/models/../../bad.json"))

    def test_version_checked_on_open_and_not_on_each_asset(self):
        jar = self.archive(self.inst / "mods" / "mod.jar", {TEX: b"blue", MODEL: b"model"})
        source, stamp = packs.discover_sources(self.world)[0]
        with mock.patch.object(packs, "archive_stamp", wraps=packs.archive_stamp) as stamp_of:
            self.assertEqual(self.reader.read(source, TEX, stamp), b"blue")
            self.assertEqual(self.reader.read(source, MODEL, stamp), b"model")
            self.assertEqual(stamp_of.call_count, 1)
            with self.assertRaises(packs.SourceChangedError):
                self.reader.read(source, MODEL, "different-version")
        self.reader.close()
        self.archive(jar, {TEX: b"replacement"})
        with self.assertRaises(packs.SourceChangedError):
            self.reader.read(source, TEX, stamp)
        jar.unlink()
        with self.assertRaises(packs.SourceChangedError):
            list(packs.iter_assets(source, stamp=stamp))

    def test_cancel(self):
        jar = self.archive(self.inst / "mods" / "mod.jar", {STATE: b"state", TEX: b"png"})
        event = threading.Event()
        items = packs.iter_assets(jar, cancel=event)
        self.assertEqual(next(items), STATE)
        event.set()
        self.assertEqual(list(items), [])
        self.assertEqual(packs.discover_sources(self.world, event), [])
        self.assertEqual(list(packs.iter_assets(jar, event)), [])

    def test_loose_link_ignored(self):
        base = self.root / "pack"
        outside = self.root / "outside"
        (outside / TEX).parent.mkdir(parents=True)
        (outside / TEX).write_bytes(b"outside")
        base.mkdir()
        if sys.platform == "win32":
            import _winapi
            _winapi.CreateJunction(str(outside / "assets"), str(base / "assets"))
        else:
            (base / "assets").symlink_to(outside / "assets", target_is_directory=True)
        self.assertEqual(list(packs.iter_assets(base)), [])
        self.assertIsNone(self.reader.read(base, TEX))

    def test_lru_closes_evicted_archives(self):
        a = self.archive(self.root / "a.jar")
        b = self.archive(self.root / "b.jar", {TEX: b"second"})
        with mock.patch.object(packs, "_MAX_ARCHIVES", 1):
            self.assertEqual(self.reader.read(a, TEX), b"abc")
            self.assertEqual(self.reader.read(b, TEX), b"second")
            self.assertNotIn(a, self.reader._opened)
            self.assertEqual(self.reader.read(a, TEX), b"abc")
            self.assertNotIn(b, self.reader._opened)


if __name__ == "__main__":
    unittest.main()
