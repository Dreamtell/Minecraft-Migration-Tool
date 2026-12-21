<img src="Minecraft迁移工具/cube_icon_256.png" width="88" align="right" alt="Minecraft Modpack Migration Tool">

# Minecraft Modpack Migration Tool

**English** · [简体中文](README.zh-CN.md)

A free, open-source Windows desktop tool that moves **mods, configs, saves and other files** from
one Minecraft instance to another — so updating a modpack no longer means losing the setup you
have tuned for months.

- 🆓 Free and open source (MIT) — no ads, no donations, no paid tier, **no telemetry**
- 📴 The core job (migration) works fully offline
- 🪟 Windows 10 / 11 · Python 3.12 · Tk main window (default) + optional PySide6 Qt main window
- 🌐 Chinese / English UI — switch it in *Settings → Appearance & startup → Language*

---

## ✨ What it does

### 🚚 Migration
- Copies **mods → saves → config** from a source instance to a target instance.
- **Nothing else is touched unless you ask for it.** The **"Other files" list is the single source
  of truth**: an empty list means "don't move anything else". `options.txt` is *not* copied
  automatically any more — add it to that list if you want it (there is a one-click
  `＋ options.txt` button).
- **Dry run** — previews every action without modifying a single file (recommended the first time).
- **Disk space check** before starting: the tool refuses to run when the target disk cannot hold
  the incoming data *plus* the backup it is about to make.
- **Backup & rollback** — everything this migration will touch is backed up first: `mods/`,
  `config/`, `saves/` **plus every entry of your "Other files" list**. Entries that did not exist
  before are recorded in the manifest, so a rollback can delete what the migration created.
  Backups made by older versions (no extras section) still roll back.
- **Migration history** as one archive per migration under `~/migration_history/` (each entry
  records source, target and rollback markers).

### 🧩 Mod diff scanning
- Compares the source and target `mods` folders and classifies every jar:
  **new / updated / downgrade / target-only**.
- Versions are compared as versions (not as strings), so "the target is newer" is reported as a
  **downgrade** and left unchecked by default — copying it over would silently downgrade the pack.
- Reads metadata straight out of the jars: name, mod id, version, loader, MC version, description,
  icon; category tags are guessed from keywords (clearly marked as *guessed*) or fetched online.

### 📁 List management & big view
- The three lists (mods / config / other files) share one tabbed area with live item counts.
- Existence checks against the source directory, per-line colour feedback, duplicate detection.
- A **big view** window (card layout) for searching, sorting, selecting and editing —
  it follows changes made in the main window in real time.
- Drag & drop files and folders into the lists; paste paths in the Qt big view.

### 🌐 Language
- Ships in Chinese and English. Switch it in **Settings → 🎨 Appearance & startup → Language**;
  the change applies the next time you start the app (the interface is built once at startup).
- Coverage today: **the whole interface** — main window, settings, every Tk dialog and fallback
  window, the Qt windows (big view, mod diff; rendered by the `--qt-host` child process under the
  Tk main window and in-process under the Qt main window, through their own translation layer),
  the execution log, and the system message boxes. Two independent checks
  report **zero** untranslated strings: a source scan over ~380 text-API literals, and a walk of
  the real widget tree in English mode.
- The dictionary (`utils/i18n.py`, ~1,700 entries) is the only thing you touch to add a string, and
  values assembled from several pieces use `trf`/`trp` templates so they can be translated too.
- Under the hood: in Chinese (the default) the translation layer is **not installed at all**, so
  the behaviour is byte-for-byte what it was before.

### 🎨 UI
- Dark / light themes, applied consistently — including the Qt windows (see *Architecture*
  below for how they are hosted).
- Customisable toolbar: hide the buttons you never use and reorder the rest.
- Closing the window can keep a running task in the system tray.
- Each Windows account can run one main window. Starting another copy from source or from the
  packaged app restores that window, even when it is minimized or in the tray.
- Animated splash screen that stays smooth (60 fps) while the main window is being built.
- **Optional Qt main window** — *Settings → Main window implementation*: keep the classic Tk
  window (default) or switch to the PySide6 build (includes custom main-window background image &
  framing controls, animated settings backdrop, crisp physical-pixel rounded inputs, and the
  🩺 Crash Diagnostics window). Both run the same `core/` engine and read the same config; the
  switch takes effect on the next start.

---

## 🔍 Online mod search (optional)

Two sources, both **read-only**:

| Source | API key | Used for |
|---|---|---|
| [Modrinth](https://modrinth.com) public API | not needed | match a local jar to a project, show the latest version and a download link |
| [CurseForge](https://www.curseforge.com) Core API | optional — see below | the same, for mods that only exist on CurseForge |

### How the CurseForge API is used — metadata only

- The tool matches a **mod the user already has on disk** to its CurseForge project and shows the
  project name, author, latest file version and supported game versions / loader.
- It **never downloads, mirrors or redistributes mod files** through the API. It shows a link to
  the **official CurseForge project / file page**, and the download happens there — on CurseForge,
  on the author's own page, with their monetisation untouched. The tool deliberately does **not**
  use the CDN `downloadUrl` returned by the API, because that would bypass the author's page.
- Requests are **triggered by explicit user action only** (opening a mod's details or pressing
  *search*). There is no background polling, no bulk crawling and no scheduled refresh.
- Every request carries a **descriptive `User-Agent` with a contact URL**
  (`MinecraftMigrateTool/1.0 (+https://github.com/Dreamtell/Minecraft-Migration-Tool)`), so the
  API operator can always tell who is calling and reach the maintainer.
- Project **metadata** is **not cached on disk** — the 3rd-party API terms forbid saving or
  caching it. Project **icon images** are the exception: each one is downloaded once and cached
  under `~/.minecraft_migrate_icons/`.
  (Modrinth's public API is used the same way; its local cache only stores category *names*.)
- Online lookup is optional and isolated: if it fails, or there is no network, the migration
  itself is unaffected.
- **This tool never downloads mods.** It only *moves files you already have* from one instance
  to another. Missing mods are for you to install with your launcher (PCL, the CurseForge App,
  Prism, ...) - the tool just tells you which ones are missing and links to their pages.

### API key handling

**Released builds ship without any API key.** Online lookup works out of the box because it falls
back to Modrinth's public API, which needs no key; the CurseForge endpoint is only used when *you*
paste your own key (Settings → *Migration & Categories*).

That is deliberate, for the API operator's sake as much as ours:

- A key belongs to **the person it was issued to**. Baking one into a distributed `.exe` would hand
  the same credential to every downloader — the quota gets shared with anonymous users, abuse
  cannot be attributed to anyone, and the key would eventually be throttled or revoked.
- So the resolution order is: **your own key → environment variable → (developer-only built-in key)**.
  The third step exists purely so the maintainer can build a private copy for their own machine.
  `打包_命令行.bat` injects it **only when you explicitly set `MCTOOL_CF_KEY`**; without that, the
  build has no built-in key at all.
- **The repository never contains a key.** If one is injected, it lands in a git-ignored module,
  stored obfuscated (XOR + base64) so `strings` on the built exe will not reveal it.
  To be explicit: **that is not encryption** — the algorithm and salt are in
  [`utils/secrets.py`](Minecraft迁移工具/utils/secrets.py) and the repository is public. It only
  defeats a casual string search. A key baked into any desktop application can always be
  extracted; that is true of every launcher in this ecosystem — which is exactly why we don't ship
  one.
- **You can always use your own key** (Settings → *Migration & Categories*). It is stored in
  `~/.minecraft_migrate_secret.json` — **separate from the config file**, because users paste that
  config into bug reports.
- The key is **never written to logs, error messages, crash reports, the Qt child process'
  temporary request/result files, or URLs** (it travels in the `x-api-key` request header). Logs
  mention it only as "last 4 characters + fingerprint + source".
- The settings field is masked (`••••••••1234`), is cleared as soon as you save, and can be
  deleted at any time.

---

## 📦 Download & install

### Option 1 — prebuilt executable (recommended)
Download the released `.exe` and run it. No Python installation required.

> If drag & drop does not work in that build, `tkinterdnd2`'s platform files were not bundled —
> use option 2 and rebuild (the repository ships the PyInstaller hook it needs).

### Option 2 — run from source

```bash
cd Minecraft迁移工具
pip install winotify comtypes tkinterdnd2 pillow pywin32 pywinstyles matplotlib numpy
python app.py
```

`requirements.txt` in the repository root is the authoritative list (`pip install -r requirements.txt`).

Optional extras:

- `pywin32` — system tray (without it, closing the window exits the app)
- `pywinstyles` — native dark title bars / Win11 rounded corners
- `PySide6` — the big-view / diff windows, the out-of-process splash screen, and the
  **optional Qt main window** (without it the tool falls back to classic Tk windows automatically)
- `matplotlib` — the network-latency chart (without it that window just shows no curve)
- `numpy` — vectorised particle drawing in the network widget (pulled in by matplotlib anyway)
- `comtypes` — **required**, not optional: native multi-select folder dialogs (already in the
  command above)

---

## 🎮 Quick start

1. **Source instance** (📤 old) — e.g. `D:\.minecraft\versions\1.20.1-old`
   (the folder that directly contains `mods`, `saves`, `config`, …)
2. **Target instance** (📥 new) — e.g. `D:\.minecraft\versions\1.21-new`
3. **Save name** — the folder inside `saves/`; its existence in the source is checked as you type.
4. **Mod list** — one `.jar` per line. Fill it from a changelog (`Added`/`Updated` entries), from a
   diff scan of the two instances, by dragging jars in, or through the big view.
5. **Config list** — one relative path per line, relative to the source `config/` folder.
6. **Options** — *Dry run* (strongly recommended the first time) and *overwrite existing mods*.
7. **Start migration** — disk space is checked and the target is backed up before anything is
   written.

Closing the window while a task is running asks whether to keep it running in the tray; it will
not let you kill a migration by accident.

---

## 🖥️ Screenshots

**Main window** — source/target instances, save name with a live existence check, the three lists,
the options row and the live log:

![Main window](docs/main-window.png)

**Main window in English** — the same window with the language set to English:

![Main window, English](docs/main-window-en.png)

**Mod diff scan** — every jar classified as *new / updated / downgrade / target-only*, with
per-row selection, notes, and the distribution bar on the right:

![Mod diff scan](docs/mod-diff.png)

**Card view** — the big view and diff windows use the card layout; both share
the same data, selection state and search (the table view remains only in the Tk fallback used
when PySide6 is unavailable):

![Card view](docs/card-view.png)

---

## 🛠️ Build from source

The build script is `打包_命令行.bat` (repository root):

```bat
打包_命令行.bat                 :: build (pause at the end) — no built-in key
打包_命令行.bat nopause         :: build, no pause (for scripts)
set MCTOOL_CF_KEY=... && 打包_命令行.bat   :: developer-only: also bake in *your* key
打包_命令行.bat keyonly         :: only refresh the built-in key module
```

It runs PyInstaller with `--onedir` (plus `--paths ..\_qt` when PySide6 lives in the repo's
portable `_qt` folder):

- **`--onedir`, not `--onefile`** — the app relaunches itself for the splash screen; a onefile
  build would re-extract the whole archive every time and start noticeably slower.
- **`--paths ..\_qt`** — only needed if PySide6 was installed into the repository's `_qt`
  folder (the portable layout) instead of `site-packages`; the code searches both locations, so a
  normal `pip install PySide6` works too.
- The CurseForge key is injected at build time (see *API key handling*) and removed from the
  source tree again when the build finishes.

---

## 📁 Project structure

```
Minecraft迁移工具/
├── app.py                 # entry point: single instance, splash, tray, close policy
├── core/                  # migrator (backup/rollback/history), scanner, Modrinth+CurseForge client
├── ui/                    # Tk main window + mw_*.py mixins, Qt subprocess windows, dialogs
│   └── qt_main/           # Qt main window (the v5 mainline; runs in-process)
└── utils/                 # self-drawn widgets, theme, config, secrets (API key handling)
```

### Architecture note

Tkinter and PySide6 cannot share one main thread in this application — doing so repeatedly caused
fatal GIL errors, so the two never run together in one process:

- **Default (Tk) main window** — all Qt windows (big view, mod diff) run in a child process
  (`app.py --qt-host <request.json>`) and the main process never imports Qt.
- **Qt main window** (`main_window_backend=qt`, or `MCTOOL_MAIN=qt`) — the whole application
  *is* the Qt process; the big view and diff windows are created in-process.

In the child-process layout the two processes exchange small JSON files, and the request, command
and result files are scrubbed of secrets before they are written.

---

## 📚 Documentation

- [Documentation index](docs/README.md) — choose the right guide for users, developers, testing,
  hand-off work and release preparation.
- [Developer guide](docs/DEVELOPMENT.md) — source setup, Tk/Qt startup modes, configuration,
  test commands, troubleshooting and packaging.
- [Project hand-off](docs/HANDOFF.md) — current implementation details and known pitfalls for
  maintainers taking over the codebase.

## 🔐 Privacy & data

Everything the tool writes stays on your machine:

| File | Contents |
|---|---|
| `~/.minecraft_migrate_config.json` | paths, lists, preferences (safe to share) |
| `~/.minecraft_migrate_secret.json` | your CurseForge API key, if you set one |
| `~/migration_logs/` | one log file per run (the newest 30 are kept) |
| `~/.minecraft_migrate_hang.log` | main-thread stack dumps when the UI freezes |
| `~/.minecraft_migrate_clicks.log` | UI click trace, used to diagnose crashes |
| `~/.minecraft_migrate_tags.json` | cached Modrinth category names |
| `~/.minecraft_migrate_icons/` | project icons downloaded by the online search |
| `~/migration_history/` | one JSON archive per migration (includes the execution log, capped at 200k characters) |
| `~/crash_snapshots/` | mod-list snapshots taken by the crash analyser |
| `<target>/.migrate_backup/` | the backup taken before a migration |
| `<target>/.migration_history.json` | legacy per-instance history file (still written for older installs) |

There is **no telemetry and no analytics**. The only network traffic is the optional Modrinth /
CurseForge lookup you trigger yourself, plus opening links in your browser.

---

## 📝 Changelog

The detailed, up-to-date changelog is written in Chinese:
[README.zh-CN.md](README.zh-CN.md). Current version: **5.0.0** — highlights of the 5.0 line
(notification centre + toasts) are in the Chinese changelog. Earlier, the 4.0 line brought:

- All Qt windows moved into a child process (root fix for the fatal GIL crashes; since v5 the
  optional Qt main window runs in-process)
- "Other files" became the single source of truth for everything outside mods / config / saves
- Backups and rollback now cover every entry of that list (manifest v4)
- Self-drawn settings controls, pixel-smooth scrolling, liquid progress bars
- Optional CurseForge source with metadata-only, no-cache, no-redistribution behaviour

---

## ⚠️ Disclaimer

- This tool is free, for personal use; **do not sell it or bundle it commercially**.
- Migration **overwrites files in the target instance**. Always try *Dry run* first, and keep your
  own backup of anything irreplaceable.
- The author takes no responsibility for data loss.

## 📄 License

[MIT](LICENSE) © 2026 Dreamtell

## 📧 Contact

Bugs and feature requests: please open an issue in this repository.
