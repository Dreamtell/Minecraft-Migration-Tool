# -*- coding: utf-8 -*-
"""core/mca/scan.py：单进程 / 进程池扫描的等价性与调度。

run: python tools/test_mca_scan.py
"""
import struct
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Minecraft迁移工具"))

import nbtlib                                   # noqa: E402
import numpy as np                              # noqa: E402
from nbtlib import tag                          # noqa: E402

from core.mca import compression as C           # noqa: E402
from core.mca import maprender                  # noqa: E402
from core.mca import scan as scan_mod           # noqa: E402
from core.mca.region import Region              # noqa: E402
from core.mca.height_render import HeightCache  # noqa: E402


def modern_chunk(x, z, block="minecraft:stone"):
    return nbtlib.File({
        "DataVersion": tag.Int(3465),
        "xPos": tag.Int(x), "zPos": tag.Int(z), "yPos": tag.Int(-4),
        "Status": tag.String("minecraft:full"),
        "sections": tag.List[tag.Compound]([
            tag.Compound({
                "Y": tag.Byte(0),
                "block_states": tag.Compound({
                    "palette": tag.List[tag.Compound](
                        [tag.Compound({"Name": tag.String(block)})]),
                }),
            }),
        ]),
    }, root_name="")


def write_region(path, chunks):
    path.parent.mkdir(parents=True, exist_ok=True)
    region = Region.open(path)
    for index, nbt in chunks.items():
        region.set_chunk(index, nbt, compression=C.ZLIB, timestamp=100)
    region.save()


def make_grid(root, size=3, block="minecraft:stone"):
    """size×size 个区域，每个区域只有一个区块（区块坐标 rx*32, rz*32）。"""
    (root / "region").mkdir(parents=True, exist_ok=True)
    for rx in range(size):
        for rz in range(size):
            write_region(root / "region" / ("r.%d.%d.mca" % (rx, rz)),
                         {0: modern_chunk(rx * 32, rz * 32, block)})
    return root


class WorkerCountTests(unittest.TestCase):
    def test_too_few_regions_stays_sequential(self):
        self.assertEqual(scan_mod._worker_count(None, 7), 1)

    def test_explicit_workers_capped_by_region_count(self):
        self.assertEqual(scan_mod._worker_count(8, 3), 3)
        self.assertEqual(scan_mod._worker_count(2, 9), 2)

    def test_explicit_workers_are_capped_at_max(self):
        self.assertEqual(scan_mod._worker_count(999, 500), scan_mod.MAX_WORKERS)
        self.assertEqual(scan_mod._worker_count(999, 3), 3)

    def test_small_regions_do_not_auto_parallelize(self):
        from unittest import mock
        coords = [(i, 0) for i in range(9)]
        with mock.patch.object(scan_mod, "_region_bytes", return_value=1024):
            self.assertFalse(scan_mod._should_parallel(Path("x"), coords))
        with mock.patch.object(scan_mod, "_region_bytes",
                               return_value=scan_mod.PARALLEL_MIN_BYTES):
            self.assertTrue(scan_mod._should_parallel(Path("x"), coords))

    def test_env_override(self):
        old = scan_mod.os.environ.get(scan_mod._WORKERS_ENV)
        scan_mod.os.environ[scan_mod._WORKERS_ENV] = "3"
        try:
            self.assertEqual(scan_mod._worker_count(None, 9), 3)
        finally:
            if old is None:
                scan_mod.os.environ.pop(scan_mod._WORKERS_ENV, None)
            else:
                scan_mod.os.environ[scan_mod._WORKERS_ENV] = old


class ParallelScanTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="mca-scan-mp-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.world = make_grid(self.tmp / "world", 3)

    def test_parallel_matches_sequential(self):
        seq = scan_mod.scan_dimension(self.world, "", workers=1, terrain=True)
        par = scan_mod.scan_dimension(self.world, "", workers=2, terrain=True)
        self.assertTrue(seq["ok"], seq.get("error"))
        self.assertTrue(par["ok"], par.get("error"))
        self.assertEqual(par["count"], 9)
        self.assertEqual(par["scanned_regions"], 9)
        self.assertEqual(par["selection"], seq["selection"])
        self.assertEqual(par["terrain"], seq["terrain"])
        for key, raw in par["terrain"].items():
            self.assertEqual(len(raw), 4096)
            self.assertIn(key, seq["terrain"])

    def test_parallel_filter_and_broken_region(self):
        (self.world / "region" / "r.9.9.mca").write_bytes(b"garbage" * 100)
        seen = []
        data = scan_mod.scan_dimension(
            self.world, 'Palette contains "minecraft:stone"', workers=2,
            progress=seen.append)
        self.assertTrue(data["ok"], data.get("error"))
        self.assertEqual(data["count"], 9)
        self.assertGreaterEqual(data["broken_total"], 1)
        self.assertTrue(data["broken_regions"])
        self.assertEqual(seen[-1]["done"], seen[-1]["total"], "坏区域也要计入进度")

    def test_parallel_progress_reaches_total(self):
        seen = []
        data = scan_mod.scan_dimension(self.world, "", workers=2, progress=seen.append)
        self.assertTrue(data["ok"], data.get("error"))
        self.assertTrue(seen)
        self.assertTrue(all(item["phase"] == "scan" for item in seen))
        self.assertEqual(seen[-1]["done"], 9)
        self.assertEqual(seen[-1]["total"], 9)


    def test_duplicate_region_filenames_are_counted_once(self):
        # r.02.0.mca 和 r.2.0.mca 都解析成 (2, 0)，底层读的是同一份文件。
        write_region(self.world / "region" / "r.02.0.mca",
                     {0: modern_chunk(2 * 32, 0)})
        seq = scan_mod.scan_dimension(self.world, "", workers=1)
        par = scan_mod.scan_dimension(self.world, "", workers=2)
        for data in (seq, par):
            self.assertTrue(data["ok"], data.get("error"))
            self.assertEqual(data["regions"], 9)
            self.assertEqual(data["scanned_regions"], 9)
            self.assertEqual(data["count"], 9)

    def test_preset_cancel_returns_empty(self):
        import threading
        event = threading.Event()
        event.set()
        for workers in (1, 2):
            data = scan_mod.scan_dimension(self.world, "", workers=workers, cancel=event)
            self.assertTrue(data["ok"], data.get("error"))
            self.assertTrue(data["cancelled"])
            self.assertEqual(data["count"], 0)


class RenderModeScanTests(unittest.TestCase):
    """懒渲染 / 0 字节区域 / 全空气区域：不能把「没有地形」画成黑块。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="mca-scan-render-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.world = make_grid(self.tmp / "world", 1)
        self.cache = self.tmp / "cache"

    def cache_file(self, key, zoom=1):
        return maprender.load_region_tile(self.cache, self.world, 0, 0, zoom, key=key)

    def test_count_chunks_reads_headers_only(self):
        data = scan_mod.count_chunks(self.world)
        self.assertTrue(data["ok"], data.get("error"))
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["regions"], 1)
        self.assertEqual(data["selection"],
                         {"version": 1, "inverted": False, "regions": {}})

    def test_count_chunks_ignores_zero_byte_regions(self):
        write_region(self.world / "region" / "r.1.0.mca",
                     {0: modern_chunk(32, 0)})
        (self.world / "region" / "r.5.5.mca").write_bytes(b"")
        data = scan_mod.count_chunks(self.world)
        self.assertTrue(data["ok"], data.get("error"))
        self.assertEqual(data["count"], 2)
        self.assertEqual(data["regions"], 3)          # 0 字节文件仍算一个区域文件

    def test_short_headers_and_unreachable_slots_are_reported(self):
        folder = self.world / "region"
        (folder / "r.1.0.mca").write_bytes(b"truncated")
        (folder / "r.2.0.mca").write_bytes(struct.pack(">I", 0x201) + bytes(4092))
        with (folder / "r.0.0.mca").open("r+b") as stream:
            stream.seek(4)
            stream.write(struct.pack(">I", 0x6301))
        occupancy = {}
        for data in (scan_mod.count_chunks(self.world, occupancy=occupancy),
                     scan_mod.scan_dimension(self.world, workers=1),
                     scan_mod.scan_dimension(self.world, "xPos >= 0", workers=2)):
            self.assertTrue(data["ok"])
            self.assertEqual((data["count"], data["scanned_regions"]), (1, 1))
            self.assertEqual(data["broken_total"], 2)
            self.assertEqual(data["unreadable_total"], 1)
            self.assertEqual(data["unreadable"][0][:2], [1, 0])
        self.assertEqual(occupancy[0, 0], b"\x80" + bytes(127))
        self.assertFalse(occupancy[2, 0])

    def test_misplaced_chunks_do_not_enter_selection_or_map_cache(self):
        path = self.world / "region" / "r.0.0.mca"
        legacy = nbtlib.File({"Level": tag.Compound({"xPos": tag.Int(-2),
                                                    "zPos": tag.Int(0)})})
        write_region(path, {1: modern_chunk(0, 0), 2: legacy})
        for expression in ("", "xPos = 0"):
            data = scan_mod.scan_dimension(self.world, expression, workers=1,
                                           render=True, cache_dir=self.cache)
            self.assertTrue(data["ok"], data["error"])
            self.assertEqual(data["count"], 1)
            self.assertEqual(data["unreadable_total"], 2)
            self.assertEqual([row[:2] for row in data["unreadable"]], [[1, 0], [2, 0]])
            self.assertFalse(data["rendered"])
        report = scan_mod.render_regions(self.world, [(0, 0)], cache_dir=self.cache)
        self.assertEqual(report["failures"], 2)
        self.assertIsNone(self.cache_file(report["key"]))
        self.assertEqual(HeightCache().get(path, threading.Event()).failures, 2)

    def test_corrupt_palette_does_not_cache_partial_tiles(self):
        path = self.world / "region" / "r.0.0.mca"
        damaged = modern_chunk(1, 0)
        states = damaged["sections"][0]["block_states"]
        states["palette"].append(tag.Compound({"Name": tag.String("minecraft:air")}))
        for words in ([1], [2] * 256):
            states["data"] = tag.LongArray(words)
            write_region(path, {1: damaged})
            tiles = []
            report = scan_mod.render_regions(self.world, [(0, 0)], cache_dir=self.cache,
                                              on_tile=tiles.append)
            self.assertEqual(report["failed_regions"], [[0, 0]])
            self.assertTrue(tiles[0]["pixels"][0, 0])
            self.assertIsNone(tiles[0]["stamp"])
            self.assertIsNone(self.cache_file(report["key"]))
            cache = HeightCache()
            self.assertGreater(cache.get(path, threading.Event()).failures, 0)
            self.assertFalse(cache.regions)

    def test_filter_rejects_entities_from_wrong_slot(self):
        path = self.world / "entities" / "r.0.0.mca"
        write_region(path, {0: nbtlib.File({"Position": tag.IntArray([1, 0])})})
        data = scan_mod.scan_dimension(self.world, "xPos = 0", workers=1)
        self.assertEqual(data["count"], 0)
        self.assertEqual(data["unreadable_total"], 1)
        self.assertIn("实体区块坐标", data["unreadable"][0][2])

    def test_caves_span_omitted_air_sections_in_individual_chunks(self):
        path = self.world / "region" / "r.0.0.mca"
        chunks = {}
        for x in range(3):
            chunks[x] = modern_chunk(x, 0)
            sections = chunks[x]["sections"]
            for y in (1, 2):
                if y == 1 and x == 0:
                    continue
                block = "minecraft:air" if y == 1 and x == 1 else "minecraft:stone"
                section = modern_chunk(x, 0, block)["sections"][0]
                section["Y"] = tag.Byte(y)
                sections.append(section)
        write_region(path, chunks)
        ref = maprender.new_buffers()
        for x, chunk in chunks.items():
            maprender.render_chunk(chunk, x, 0, ref, caves=True)
        self.assertEqual(ref.touched.sum(), 512)
        self.assertTrue((ref.terrain_h[:16, :32] == 15).all())
        stop = threading.Event()
        actual = HeightCache().get(path, stop).render(319, False, True, stop)
        np.testing.assert_array_equal(actual.terrain_h, ref.terrain_h)
        np.testing.assert_array_equal(actual.color, ref.color)

    def test_external_chunk_refreshes_disk_and_height_cache(self):
        path = self.world / "region" / "r.0.0.mca"
        region = Region.open(path)
        external = path.with_name("c.0.0.mcc")
        external.write_bytes(region.get_slot(0).data)
        with path.open("r+b") as stream:
            stream.seek(8192)
            stream.write(struct.pack(">IB", 1, C.EXTERNAL_FLAG | C.ZLIB))
        cache = HeightCache()
        stop = threading.Event()
        before = cache.get(path, stop)
        result = scan_mod.render_regions(self.world, [(0, 0)], cache_dir=self.cache)
        tile = self.cache_file(result["key"])
        region.set_chunk(0, modern_chunk(0, 0, "minecraft:gold_block"), compression=C.ZLIB)
        external.write_bytes(region.get_slot(0).data)
        after = cache.get(path, stop)
        self.assertNotEqual(before.stamp, after.stamp)
        self.assertNotEqual(before.render(15, False, False, stop).color[8, 8],
                            after.render(15, False, False, stop).color[8, 8])
        result = scan_mod.render_regions(self.world, [(0, 0)], cache_dir=self.cache)
        self.assertNotEqual(tile[8, 8], self.cache_file(result["key"])[8, 8])
        external.unlink()
        result = scan_mod.render_regions(self.world, [(0, 0)], cache_dir=self.cache)
        self.assertEqual(result["failures"], 1)
        self.assertFalse(result["rendered"])

    def test_clear_dimension_cache_leaves_other_world_and_palette(self):
        other = make_grid(self.tmp / "other", 1)
        for world in (self.world, other):
            for height in (319, 8):
                scan_mod.render_regions(world, [(0, 0)], cache_dir=self.cache,
                                         render_height=height)
        palette = self.cache / "colors.sqlite"
        palette.write_bytes(b"untouched")
        self.assertEqual(maprender.clear_dimension_cache(self.world, self.cache), 10)
        self.assertIsNone(self.cache_file(maprender.render_key()))
        self.assertIsNotNone(maprender.load_region_tile(self.cache, other, 0, 0, 1))
        self.assertEqual(palette.read_bytes(), b"untouched")

    def test_render_regions_parallel_matches_serial(self):
        world = make_grid(self.tmp / "grid", 3)
        coords = [(rx, rz) for rz in range(3) for rx in range(3)]
        serial = scan_mod.render_regions(world, coords,
                                          cache_dir=self.tmp / "c1", workers=1)
        tiles = []
        parallel = scan_mod.render_regions(world, coords, cache_dir=self.tmp / "c2",
                                            workers=3, on_tile=tiles.append)
        self.assertCountEqual([t["rendered"][0] for t in tiles], coords)
        self.assertTrue(all(t["pixels"].shape == (512, 512) and t["pixels"][0, 0]
                            for t in tiles))
        self.assertTrue(serial["ok"], serial.get("error"))
        self.assertTrue(parallel["ok"], parallel.get("error"))
        self.assertEqual(sorted(serial["rendered"]), sorted(parallel["rendered"]))
        self.assertEqual(serial["key"], parallel["key"])
        key = serial["key"]
        for rx, rz in coords:
            a = maprender.load_region_tile(self.tmp / "c1", world, rx, rz, 1, key=key)
            b = maprender.load_region_tile(self.tmp / "c2", world, rx, rz, 1, key=key)
            self.assertIsNotNone(a)
            np.testing.assert_array_equal(a, b)

    def test_render_regions_reports_attempted_without_tile(self):
        write_region(self.world / "region" / "r.1.0.mca",
                     {0: modern_chunk(32, 0, "minecraft:air")})
        result = scan_mod.render_regions(
            self.world, [(0, 0), (1, 0)], cache_dir=self.cache, workers=1)
        self.assertTrue(result["ok"], result.get("error"))
        self.assertEqual(sorted(result["attempted"]), [[0, 0], [1, 0]])
        self.assertEqual(result["rendered"], [[0, 0]])

    def test_count_chunks_matches_scan_dimension(self):
        world = make_grid(self.tmp / "grid2", 3)
        write_region(world / "region" / "r.5.5.mca", {0: modern_chunk(160, 160)})
        data = scan_mod.count_chunks(world)
        scanned = scan_mod.scan_dimension(world, "", workers=1)
        self.assertTrue(data["ok"], data.get("error"))
        self.assertEqual(data["count"], scanned["count"])
        self.assertEqual(data["count"], 10)

    def test_requested_zoom_is_rebuilt_when_missing_or_corrupt(self):
        path = self.world / "region" / "r.0.0.mca"
        result = scan_mod.render_regions(self.world, [(0, 0)], cache_dir=self.cache)
        for zoom in (1, 4, 8):
            target = maprender.tile_path(self.cache, self.world, 0, 0, zoom,
                                         result["key"], maprender.region_stamp(path))
            if zoom == 4:
                target.unlink()
            else:
                target.write_bytes(target.read_bytes()[:-2])
            tiles = []
            repaired = scan_mod.render_regions(self.world, [(0, 0)], cache_dir=self.cache,
                                                zoom=zoom, on_tile=tiles.append)
            self.assertEqual(repaired["rendered"], [[0, 0]])
            self.assertEqual(len(tiles), 1)
            self.assertEqual(tiles[0]["pixels"].shape, (512 // zoom,) * 2)
            cached = maprender.load_region_tile(self.cache, self.world, 0, 0, zoom,
                                                result["key"], path)
            np.testing.assert_array_equal(tiles[0]["pixels"], cached)

    def test_interrupted_cache_replace_preserves_good_tile_and_returns_pixels(self):
        from unittest import mock
        scan_mod.render_regions(self.world, [(0, 0)], cache_dir=self.cache)
        path = self.world / "region" / "r.0.0.mca"
        stamp = maprender.region_stamp(path)
        target = maprender.tile_path(self.cache, self.world, 0, 0, 1, maprender.render_key(), stamp)
        before = target.read_bytes()
        maprender.tile_path(self.cache, self.world, 0, 0, 2, maprender.render_key(), stamp).unlink()
        tiles = []
        with mock.patch.object(maprender.os, "replace", side_effect=PermissionError):
            report = scan_mod.render_regions(self.world, [(0, 0)], cache_dir=self.cache,
                                              zoom=2, on_tile=tiles.append)
        self.assertEqual(report["failures"], 1)
        self.assertEqual(report["rendered"], [[0, 0]])
        self.assertTrue(tiles[0]["pixels"][0, 0])
        self.assertEqual(target.read_bytes(), before)
        self.assertTrue(tiles[0]["stamp"])

    def test_invalid_palette_name_does_not_hide_lower_section(self):
        chunk = modern_chunk(0, 0)
        unknown = modern_chunk(0, 0, "")["sections"][0]
        unknown["Y"] = tag.Byte(1)
        chunk["sections"].append(unknown)
        write_region(self.world / "region" / "r.0.0.mca", {0: chunk})
        tiles = []
        scan_mod.render_regions(self.world, [(0, 0)], cache_dir=self.cache, on_tile=tiles.append)
        self.assertEqual(tiles[0]["ceiling"], 15)
        self.assertTrue(tiles[0]["pixels"][:16, :16].all())

    def test_partial_region_is_displayed_but_not_cached_or_reused(self):
        from unittest import mock
        write_region(self.world / "region" / "r.0.0.mca",
                     {0: modern_chunk(0, 0), 1: modern_chunk(1, 0)})
        write_region(self.world / "region" / "r.1.0.mca",
                     {0: modern_chunk(32, 0, "minecraft:air")})
        render = maprender.render_chunk

        def break_second(nbt, x, *args, **kwargs):
            if x == 1:
                raise ValueError("broken chunk")
            return render(nbt, x, *args, **kwargs)

        tiles = []
        with mock.patch.object(maprender, "render_chunk", side_effect=break_second):
            report = scan_mod.render_regions(self.world, [(0, 0), (1, 0)], cache_dir=self.cache,
                                              workers=1, on_tile=tiles.append)
        self.assertEqual(report["failed_regions"], [[0, 0]])
        self.assertTrue(tiles[0]["pixels"][0, 0])
        self.assertFalse(tiles[0]["stamp"])
        self.assertIsNone(self.cache_file(report["key"]))

    def test_parallel_cancel_stops_callbacks(self):
        import threading
        world = make_grid(self.tmp / "cancel", 3)
        stop = threading.Event()
        tiles = []

        def first(tile):
            tiles.append(tile)
            stop.set()

        scan_mod.render_regions(world, [(x, z) for x in range(3) for z in range(3)],
                                workers=2, cache_dir=self.cache, cancel=stop, on_tile=first)
        self.assertEqual(len(tiles), 1)

    def test_fresh_tile_skips_parsing_chunks(self):
        from unittest import mock
        scan_mod.render_regions(self.world, [(0, 0)], cache_dir=self.cache,
                                workers=1)
        with mock.patch.object(Region, "get_chunk",
                               side_effect=AssertionError("不该重新解析")):
            again = scan_mod.render_regions(self.world, [(0, 0)],
                                            cache_dir=self.cache, workers=1)
        self.assertTrue(again["ok"], again.get("error"))
        self.assertEqual(again["rendered"], [[0, 0]])

    def test_cancel_mid_region_never_caches_partial_tile(self):
        import threading
        from unittest import mock
        write_region(self.world / "region" / "r.0.0.mca",
                     {0: modern_chunk(0, 0), 1: modern_chunk(1, 0)})
        cancel = threading.Event()
        render = maprender.render_chunk

        def stop_after_first(*args, **kwargs):
            render(*args, **kwargs)
            cancel.set()

        with mock.patch.object(maprender, "render_chunk", side_effect=stop_after_first):
            result = scan_mod.render_regions(self.world, [(0, 0)], workers=1,
                                             cache_dir=self.cache, cancel=cancel)
        self.assertTrue(cancel.is_set())
        self.assertEqual(result["attempted"], [])
        self.assertEqual(result["rendered"], [])
        self.assertIsNone(self.cache_file(maprender.render_key()))

    def test_render_regions_writes_the_requested_key(self):
        key = maprender.render_key(319, False, False)
        result = scan_mod.render_regions(self.world, [(0, 0)], cache_dir=self.cache)
        self.assertTrue(result["ok"], result.get("error"))
        self.assertEqual(result["rendered"], [[0, 0]])
        self.assertEqual(result["key"], key)
        self.assertIsNotNone(self.cache_file(key))

    def test_render_regions_uses_layer_and_caves_keys(self):
        layer = scan_mod.render_regions(
            self.world, [(0, 0)], render_height=0, render_layer_only=True,
            cache_dir=self.cache)
        self.assertIsNotNone(self.cache_file(layer["key"]))
        self.assertNotEqual(layer["key"], maprender.render_key(319, False, False))

    def test_zero_byte_region_does_not_leave_a_black_tile(self):
        # 先占位一份旧缓存，确认 0 字节区域会把它清掉
        stale = maprender.new_buffers()
        stale.color[:] = np.uint32(0xFF000000)
        stale.touched[:] = True
        key = maprender.render_key(319, False, False)
        maprender.write_region_cache(self.cache, self.world, 0, 0,
                                     "r.0.0.mca", stale, key=key)
        self.assertIsNotNone(self.cache_file(key))

        (self.world / "region" / "r.0.0.mca").write_bytes(b"")
        result = scan_mod.render_regions(self.world, [(0, 0)], cache_dir=self.cache)
        self.assertTrue(result["ok"], result.get("error"))
        self.assertEqual(result["rendered"], [])
        self.assertIsNone(self.cache_file(key))

    def test_air_only_region_does_not_leave_a_black_tile(self):
        write_region(self.world / "region" / "r.0.0.mca",
                     {0: modern_chunk(0, 0, "minecraft:air")})
        stale = maprender.new_buffers()
        stale.color[:] = np.uint32(0xFF000000)
        stale.touched[:] = True
        key = maprender.render_key(319, False, False)
        maprender.write_region_cache(self.cache, self.world, 0, 0,
                                     "r.0.0.mca", stale, key=key)
        result = scan_mod.render_regions(self.world, [(0, 0)], cache_dir=self.cache)
        self.assertTrue(result["ok"], result.get("error"))
        self.assertEqual(result["rendered"], [])
        self.assertIsNone(self.cache_file(key))

if __name__ == "__main__":
    unittest.main(verbosity=2)
