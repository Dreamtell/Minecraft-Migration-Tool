"""Small, read-only Wallpaper Engine library discovery helper for demos.

This module deliberately does not launch Wallpaper Engine and never writes to
Steam or Wallpaper Engine files.  It is suitable for an experimental Qt host
that needs to present files or hand a project directory to another process.
"""

from __future__ import annotations

import json
import os
import re
import winreg
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


_APP_ID = "431960"
_DEFAULT_PROJECTS = ("projects", "defaultprojects")
_VIDEO_EXTS = {".mp4", ".webm", ".mov", ".mkv", ".avi", ".m4v"}
_REJECT_EXTS = {".exe", ".dll", ".bat", ".cmd", ".ps1", ".js", ".vbs"}
_KNOWN_TYPES = {"scene", "video", "web"}


@dataclass(frozen=True)
class Wallpaper:
    title: str
    kind: str
    project: Path
    file: Path
    builtin: bool


def _norm(path: Path) -> Path:
    try:
        return path.expanduser().resolve()
    except OSError:
        return path.expanduser().absolute()


def _inside(path: Path, roots: Iterable[Path]) -> bool:
    path = _norm(path)
    for root in roots:
        try:
            path.relative_to(_norm(root))
            return True
        except ValueError:
            continue
    return False


def _reg_value(root: int, subkey: str, name: str) -> str | None:
    try:
        with winreg.OpenKey(root, subkey) as key:
            value, _ = winreg.QueryValueEx(key, name)
            return str(value) if value else None
    except (FileNotFoundError, OSError):
        return None


def _parse_vdf(path: Path) -> list[tuple[str, str]]:
    """Extract only ``"path"`` and app-id lines from libraryfolders.vdf."""
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return []
    paths: list[tuple[str, str]] = []
    current: str | None = None
    for line in text.splitlines():
        match = re.search(r'"path"\s*"((?:\\.|[^"\\])*)"', line)
        if match:
            current = match.group(1).replace('\\\\', '\\').replace('\\"', '"')
            paths.append((current, ""))
            continue
        match = re.search(r'"' + re.escape(_APP_ID) + r'"\s*"([^"\\]*)"', line)
        if match and paths:
            paths[-1] = (paths[-1][0], match.group(1))
    return paths


def _steam_roots() -> list[Path]:
    values = [
        _reg_value(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        _reg_value(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
        _reg_value(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
    ]
    roots: list[Path] = []
    for value in values:
        if value:
            roots.append(_norm(Path(value)))
    for steam in list(roots):
        for path, appid in _parse_vdf(steam / "steamapps" / "libraryfolders.vdf"):
            if path:
                roots.append(_norm(Path(path)))
    result: list[Path] = []
    for root in roots:
        if root not in result and (root / "steamapps").is_dir():
            result.append(root)
    return result


def _engine_roots(exe: Path | None) -> list[Path]:
    if exe:
        candidate = _norm(exe)
        if candidate.is_file():
            for parent in (candidate.parent, *candidate.parents):
                if (parent / "projects").is_dir() and (parent / "wallpaper32.exe").exists():
                    return [parent]
    configured = _reg_value(winreg.HKEY_CURRENT_USER, r"Software\WallpaperEngine", "installPath")
    if configured:
        candidate = _norm(Path(configured))
        if candidate.name.lower() in {"wallpaper32.exe", "wallpaper64.exe"}:
            candidate = candidate.parent
        if (candidate / "projects").is_dir():
            # This is the install selected by the running/user-facing engine.
            return [candidate]
    roots: list[Path] = []
    for steam in _steam_roots():
        for name in ("wallpaper_engine", "Wallpaper Engine"):
            root = steam / "steamapps" / "common" / name
            if (root / "projects").is_dir():
                roots.append(root)
    return roots


def _title(data: dict, project: Path) -> str:
    value = data.get("title") or data.get("name") or project.parent.name
    if isinstance(value, dict):
        value = value.get("en") or value.get("english") or value.get("zh") or ""
    return str(value).strip() or project.parent.name


def _wallpaper(project: Path, builtin: bool, roots: list[Path]) -> Wallpaper | None:
    try:
        data = json.loads(project.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not _inside(project.parent, roots):
        return None
    kind = str(data.get("type") or "").lower()
    if kind == "web":
        kind = "web"
    elif kind == "video":
        kind = "video"
    elif kind == "scene":
        kind = "scene"
    else:
        return None
    raw_file = data.get("file")
    if not isinstance(raw_file, str) or not raw_file or Path(raw_file).is_absolute():
        return None
    file = _norm(project.parent / raw_file)
    if not _inside(file, [project.parent]) or file.suffix.lower() in _REJECT_EXTS:
        return None
    if kind == "video" and file.suffix.lower() not in _VIDEO_EXTS:
        return None
    if kind == "web" and file.suffix.lower() not in {".html", ".htm"}:
        return None
    # A default project references a JSON scene.  Workshop scene packages
    # reference scene.json in metadata while scene.pkg is the usable payload.
    if kind == "scene" and not file.is_file():
        package = project.parent / "scene.pkg"
        if package.is_file():
            file = package
    if not file.is_file():
        return None
    return Wallpaper(_title(data, project), kind, project, file, builtin)


def discover(exe: Path | None = None) -> tuple[Path | None, list[Wallpaper]]:
    """Return the matched Wallpaper Engine install and safe local projects."""
    roots = _engine_roots(exe)
    if not roots:
        return None, []
    install = roots[0]
    found: list[Wallpaper] = []
    for root in roots:
        default = root / "projects" / "defaultprojects"
        steam_root = root.parents[2] if len(root.parents) > 2 else None
        workshop = (
            steam_root / "steamapps" / "workshop" / "content" / _APP_ID
            if steam_root and (steam_root / "steamapps" / "workshop" / "content" / _APP_ID).is_dir()
            else None
        )
        local = root / "projects" / "myprojects"
        for project_root, builtin in ((default, True), (local, False), (workshop, False)):
            if not project_root or not project_root.is_dir():
                continue
            try:
                projects = sorted(project_root.glob("*/project.json"), key=lambda p: p.parent.name.lower())
            except OSError:
                continue
            for project in projects:
                item = _wallpaper(project, builtin, [project_root])
                if item:
                    found.append(item)
    # The built-in silent Neon Sunset is the safest first preview.
    found.sort(key=lambda item: (not item.builtin, item.title.casefold() != "neon sunset", item.title.casefold()))
    dedup: list[Wallpaper] = []
    seen: set[Path] = set()
    for item in found:
        key = _norm(item.project)
        if key not in seen:
            seen.add(key)
            dedup.append(item)
    return install, dedup


__all__ = ["Wallpaper", "discover"]
