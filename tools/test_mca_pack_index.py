"""分包缓存复用、覆盖、限额回退和并行读取。"""

import multiprocessing
import os
import pickle
import sys
import tempfile
import threading
import unittest
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))
from core.mca import pack_index as index  # noqa: E402
from core.mca import pack_sources as sources  # noqa: E402


TEX = "assets/test/textures/block/ore.png"
MODEL = "assets/test/models/block/ore.json"


def _read(plan, path=TEX):
    assets = index.IndexedAssets(plan)
    try:
        return assets.read(path)
    finally:
        assets.close()


def _versioned(path):
    return path, sources.archive_stamp(Path(path).stat())


class IndexTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cache = self.root / "cache"
        self.low = self.pack("base.jar", {TEX: b"base", MODEL: b"model"})
        self.high = self.pack("overlay.zip", {TEX: b"overlay"})
        self.sources = [_versioned(self.low), _versioned(self.high)]

    def pack(self, name, entries):
        path = self.root / name
        with zipfile.ZipFile(path, "w") as z:
            for key, value in entries.items():
                z.writestr(key, value)
        return str(path)

    def test_priority_and_disappearing_overlay(self):
        plan = index.prepare_index(self.sources, self.cache)
        self.assertEqual(_read(plan), b"overlay")
        self.assertEqual(_read(plan, MODEL), b"model")
        self.assertIsNone(_read(plan, "assets/test/models/block/not_here.json"))
        self.assertEqual(_read(index.prepare_index(self.sources[::-1], self.cache)), b"base")
        Path(self.high).unlink()
        with self.assertRaises(index.SourceChangedError):
            _read(plan)
        self.assertEqual(_read(index.prepare_index(self.sources[:1], self.cache)), b"base")

    def test_changed_archive_aborts_indexing_and_first_read(self):
        old = index.prepare_index(self.sources, self.cache)
        self.pack("overlay.zip", {TEX: b"replacement"})
        with self.assertRaises(index.SourceChangedError):
            _read(old)
        with self.assertRaises(index.SourceChangedError):
            index.prepare_index([self.sources[1]], self.root / "other")
        self.assertFalse(list((self.root / "other").rglob("*.idx")))
        new = index.prepare_index([self.sources[0], _versioned(self.high)], self.cache)
        self.assertEqual(_read(new), b"replacement")

    def test_evicted_archive_rechecked_even_with_same_size_and_mtime(self):
        plan = index.prepare_index(self.sources, self.cache)
        assets = index.IndexedAssets(plan)
        self.addCleanup(assets.close)
        with mock.patch.object(sources, "_MAX_ARCHIVES", 1):
            self.assertEqual(assets.read(TEX), b"overlay")
            self.assertEqual(assets.read(MODEL), b"model")
            other = self.pack("swap.zip", {TEX: b"changed"})
            stamp = Path(self.high).stat().st_mtime_ns
            os.utime(other, ns=(stamp, stamp))
            os.replace(other, self.high)
            with self.assertRaises(index.SourceChangedError):
                assets.read(TEX)

    def test_directory_version_checked_without_rescanning(self):
        world = self.root / "saves" / "world"
        world.mkdir(parents=True)
        path = self.root / "resourcepacks" / "loose" / TEX
        path.parent.mkdir(parents=True)
        path.write_bytes(b"first")
        (self.root / "options.txt").write_text('resourcePacks:["file/loose"]', encoding="utf-8")
        initial = sources.discover_sources(world)
        plan = index.prepare_index(initial, self.cache)
        with mock.patch.object(index, "_last", None), mock.patch.object(
                sources, "_loose_assets", side_effect=AssertionError("unexpected directory scan")):
            assets = index.IndexedAssets(plan)
            self.addCleanup(assets.close)
            self.assertEqual(assets.read(TEX), b"first")
            path.write_bytes(b"second")
            with self.assertRaises(index.SourceChangedError):
                assets.read(TEX)
            path.unlink()
            with self.assertRaises(index.SourceChangedError):
                assets.read(TEX)
        with self.assertRaises(index.SourceChangedError):
            index.prepare_index(initial, self.root / "other")
        path.write_bytes(b"third!")
        self.assertEqual(_read(index.prepare_index(sources.discover_sources(world), self.cache)), b"third!")

    def test_reorder_reuses_cache_and_update_only_scans_changed_archive(self):
        with mock.patch.object(index, "iter_assets", wraps=index.iter_assets) as scan:
            index.prepare_index(self.sources, self.cache)
            self.assertEqual(scan.call_count, 2)
            scan.reset_mock()
            index.prepare_index(self.sources[::-1], self.cache)
            scan.assert_not_called()
            self.pack("overlay.zip", {MODEL: b"custom"})
            current = _versioned(self.high)
            changed = index.prepare_index([self.sources[0], current], self.cache)
            scan.assert_called_once_with(self.high, None, current[1])
            self.assertEqual(_read(changed), b"base")
            self.assertEqual(_read(changed, MODEL), b"custom")

    def test_directory_over_budget_rechecks_individual_files(self):
        world = self.root / "saves" / "world"
        world.mkdir(parents=True)
        path = self.root / "resourcepacks" / "loose" / TEX
        path.parent.mkdir(parents=True)
        path.write_bytes(b"first")
        (self.root / "options.txt").write_text('resourcePacks:["file/loose"]', encoding="utf-8")
        with mock.patch.object(index, "_MAX_ENTRIES", 1):
            plan = index.prepare_index(sources.discover_sources(world), self.cache)
            assets = index.IndexedAssets(plan)
            self.addCleanup(assets.close)
            self.assertIsNone(assets.read(MODEL))
            self.assertEqual(assets.read(TEX), b"first")
            path.write_bytes(b"second")
            with self.assertRaises(index.SourceChangedError):
                assets.read(TEX)

    def test_corrupt_cache_does_not_supply_paths_or_block_read(self):
        plan = index.prepare_index(self.sources, self.cache)
        files = list(self.cache.rglob("*.idx"))
        self.assertEqual(len(files), 2)
        for file in files:
            file.write_bytes(b"not-a-real-entry" + b"bad-data")
        with mock.patch.object(index, "_last", None), mock.patch.object(
                index.AssetReader, "read", return_value=b"overlay") as read:
            self.assertEqual(_read(plan), b"overlay")
            read.assert_called_once_with(self.high, TEX, self.sources[1][1], None)
        with mock.patch.object(index, "_last", None):
            self.assertEqual(_read(index.prepare_index(self.sources, self.cache)), b"overlay")

    def test_unwritable_cache_and_no_cache(self):
        self.cache.touch()
        for cache in (self.cache, None):
            plan = index.prepare_index(self.sources, cache)
            with mock.patch.object(index, "_last", None):
                self.assertEqual(_read(plan), b"overlay")
                self.assertEqual(_read(plan, MODEL), b"model")

    def test_cancellation_never_publishes_partial_source(self):
        cancel = threading.Event()

        def stop(*_):
            yield MODEL
            cancel.set()

        with mock.patch.object(index, "iter_assets", side_effect=stop):
            result = index.prepare_index(self.sources, self.cache, cancel=cancel)
        self.assertEqual(result.sources, ())
        self.assertEqual(list(self.cache.rglob("*.idx")), [])
        self.assertEqual(_read(index.prepare_index(self.sources, self.cache)), b"overlay")

    def test_budget_and_collisions_preserve_original_name_and_order(self):
        for field, value in (("_MAX_ENTRIES", 2), ("_key", lambda _: 0)):
            with mock.patch.object(index, field, value), mock.patch.object(index, "_last", None):
                plan = index.prepare_index(self.sources, None)
                self.assertEqual(_read(plan), b"overlay")
                self.assertEqual(_read(plan, MODEL), b"model")
                self.assertIsNone(_read(plan, "assets/demo/models/missing.json"))

    def test_spawn_workers_read_small_plan_without_rewriting_cache(self):
        extra = self.pack("extras.jar", {f"assets/test/models/block/a{n}.json": b"{}"
                                         for n in range(1000)})
        plan = index.prepare_index(self.sources + [_versioned(extra)], self.cache)
        self.assertLess(len(pickle.dumps(plan)), 4096)
        stamps = {p: p.stat().st_mtime_ns for p in self.cache.rglob("*.idx")}
        with ProcessPoolExecutor(2, mp_context=multiprocessing.get_context("spawn")) as pool:
            reads = [pool.submit(_read, plan, name) for name in (TEX, MODEL)]
            self.assertEqual([job.result(timeout=20) for job in reads], [b"overlay", b"model"])
            self.pack("overlay.zip", {TEX: b"changed after indexing"})
            with self.assertRaises(index.SourceChangedError) as stale:
                pool.submit(_read, plan).result(timeout=20)
            self.assertEqual(str(stale.exception), self.high)
        self.assertEqual(stamps, {p: p.stat().st_mtime_ns for p in self.cache.rglob("*.idx")})


if __name__ == "__main__":
    unittest.main()
