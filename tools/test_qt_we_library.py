"""Pure filesystem regression tests for the Wallpaper Engine demo helper."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _we_library import discover


class WallpaperLibraryTests(unittest.TestCase):
    def make_install(self) -> tuple[Path, Path]:
        temp = Path(tempfile.mkdtemp(prefix="we-library-test-"))
        root = temp / "steamapps" / "common" / "wallpaper_engine"
        root.mkdir(parents=True)
        (root / "wallpaper64.exe").write_bytes(b"")
        default = root / "projects" / "defaultprojects" / "Neon"
        default.mkdir(parents=True)
        (default / "project.json").write_text(json.dumps({"title": "Neon Sunset", "type": "scene", "file": "scene.json"}), encoding="utf-8")
        (default / "scene.json").write_text("{}", encoding="utf-8")
        workshop = temp / "steamapps" / "workshop" / "content" / "431960" / "123"
        workshop.mkdir(parents=True)
        (workshop / "project.json").write_text(json.dumps({"title": "Video", "type": "video", "file": "clip.mp4"}), encoding="utf-8")
        (workshop / "clip.mp4").write_bytes(b"video")
        return temp, root

    def test_discover_prioritizes_builtin_and_supports_workshop(self) -> None:
        temp, root = self.make_install()
        with mock.patch("_we_library._engine_roots", return_value=[root]):
            install, items = discover()
        self.assertEqual(install, root)
        self.assertEqual([x.title for x in items], ["Neon Sunset", "Video"])
        self.assertTrue(items[0].builtin)
        self.assertEqual(items[1].file.suffix, ".mp4")

    def test_scene_package_is_used_when_scene_json_is_missing(self) -> None:
        temp, root = self.make_install()
        scene = root / "projects" / "defaultprojects" / "Neon"
        (scene / "scene.json").unlink()
        (scene / "scene.pkg").write_bytes(b"pkg")
        with mock.patch("_we_library._engine_roots", return_value=[root]):
            _install, items = discover()
        self.assertEqual(items[0].file.name, "scene.pkg")

    def test_executable_payload_is_rejected(self) -> None:
        temp, root = self.make_install()
        project = root / "projects" / "defaultprojects" / "Neon" / "project.json"
        project.write_text(json.dumps({"title": "Bad", "type": "video", "file": "wallpaper.exe"}), encoding="utf-8")
        (project.parent / "wallpaper.exe").write_bytes(b"no")
        with mock.patch("_we_library._engine_roots", return_value=[root]):
            _install, items = discover()
        self.assertEqual([x.title for x in items], ["Video"])


if __name__ == "__main__":
    unittest.main()
