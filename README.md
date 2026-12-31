<img src="Minecraft迁移工具/cube_icon_256.png" width="88" align="right" alt="Minecraft Modpack Migration Tool">

# Minecraft Modpack Migration Tool

**English** · [简体中文](README.zh-CN.md)

A free, open-source Windows desktop tool that moves **mods, configs, saves and other files** from
one Minecraft instance to another — so updating a modpack no longer means losing the setup you
have tuned for months.

- 🆓 Free and open source (MIT) — no ads, no donations, no paid tier, **no telemetry**
- 📴 The core job (migration) works fully offline
- 🪟 Windows 10 / 11 · Python 3.12 · Qt desktop interface (PySide6)
- 🌐 Chinese / English UI — switch it in *Settings → Appearance → Language*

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
- Ships in Chinese and English. Switch it in **Settings → Appearance → Language**;
  the change applies the next time you start the app (the interface is built once at startup).
- Translations cover the main window, settings, card views, dialogs and execution log.
- The dictionary (`utils/i18n.py`, ~1,700 entries) is the only thing you touch to add a string, and
  values assembled from several pieces use `trf`/`trp` templates so they can be translated too.
- Under the hood: in Chinese (the default) the translation layer is **not installed at all**, so
  the behaviour is byte-for-byte what it was before.

### 🎨 UI
- Settings are grouped by task. Use the sidebar or, in smaller windows, the tabs at the top.
  Press `Ctrl+F` to find a setting or a toolbar button by name. Press `Esc` to clear the search
  and return to your original position. Preferences save automatically; connection credentials
  have their own Save buttons.
- Dark / light themes, applied consistently — including the Qt windows (see *Architecture*
  below for how they are hosted).
- Customisable toolbar: hide the buttons you never use and reorder the rest.
- Closing the window can keep a running task in the system tray.
- Each Windows account can run one main window. Starting another copy from source or from the
  packaged app restores that window, even when it is minimized or in the tray.
- Animated splash screen that stays smooth (60 fps) while the main window is being built.
- **Qt desktop interface** with custom image or video backgrounds, framing controls,
  a cached settings backdrop and crisp rounded inputs. No backend selection is needed.

---

### Crash diagnostics in Qt

Select an instance folder to inspect the latest run. Hover over the log name beside the results
to see which files were used and how many were skipped. To investigate an older failure, add
the specific report or archived log. Once you add files, only your selection is used.
Large logs are sampled at the beginning and end. Diagnosis runs locally.
Choose **Copy report** or press `Ctrl+Shift+C` to copy a plain-text report. You can also
copy the overview or one finding instead of sharing the entire report.

## 🔍 Online mod search (optional)

Opening mod cards in **Big view** or **Mod diff** starts a background file check.
Right-click a verified match to read its Modrinth project or CurseForge file summary.
Until there is a match, right-click shows local information. Double-click always shows local details.

**Online search** stays on the results list, even for exact matches. Pick the platform
you want, then double-click a result or use its project link. To disable automatic
matching, open **Settings → Mod platforms → Mod cards**. This does not disable manual search.

Two sources, both **read-only**:

| Source | API key | Used for |
|---|---|---|
| [Modrinth](https://modrinth.com) public API | not needed | match a local jar to a project, show the latest version and a download link |
| [CurseForge](https://www.curseforge.com) Core API | personal key or proxy | identify the same JAR independently and look up compatible releases |

### How the CurseForge API is used — metadata only

- The tool matches a **mod the user already has on disk** to its CurseForge project and shows the
  project name, author, latest file version and supported game versions / loader.
- It **never downloads, mirrors or redistributes mod files** through the API. It shows a link to
  the **official CurseForge project / file page**, and the download happens there — on CurseForge,
  on the author's own page, with their monetisation untouched. The tool deliberately does **not**
  use the CDN `downloadUrl` returned by the API, because that would bypass the author's page.
- Background matching checks Modrinth in batches, then tries configured CurseForge for misses.
  Keyword searches only run in Online search. The network indicator
  separately checks connectivity without calling the API or spending quota.
- The desktop client identifies itself with a project contact URL. The Worker uses its own
  User-Agent for requests to CurseForge.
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

Modrinth needs no key. CurseForge is available with a personal key or a configured proxy.
Release builds may include a default proxy. Only the Worker needs the upstream key in that mode.

- In **Settings → Mod platforms → CurseForge connection**, enter a personal key or expand **Custom proxy**
  and save a trusted HTTPS base URL and APP_TOKEN together. Leave the personal key field empty
  to test the active route. A pending key is tested directly against CurseForge.
- The app checks the environment proxy first, then the saved proxy, your saved key,
  `MCTOOL_CURSEFORGE_KEY`, the bundled proxy and finally a private build's key.
  It never combines a URL and token from different sources. Removing one saved credential
  leaves the other in place. Local values are stored in `~/.minecraft_migrate_secret.json`.
  Keep this file private. Saved tokens are never filled back into the editor.
- A proxy operator can see your IP address, User-Agent, search terms, filters and project IDs.
  For a local JAR the app sends Modrinth a SHA-512 digest. A compatible CurseForge proxy
  receives one 32-bit fingerprint. The client checks the file size and SHA-1 locally.
  The app uploads neither the JAR nor its path. Editing the search text switches to a keyword search.
- Empty results keep your selected game version and loader. File identity and the latest compatible
  version are separate. A verified local release stays identifiable even if no update matches.
- Never distribute a build containing `MCTOOL_CF_KEY`. Bundled values can be recovered.
  See the [deployment and packaging guide](docs/DEVELOPMENT.md#部署-cloudflare-worker).

---

## 📦 Download & install

### Option 1 — prebuilt executable (recommended)
Extract the entire release folder, then run `app.exe`. No Python installation required.

### Option 2 — run from source

```bash
python -m pip install -r requirements.txt
cd Minecraft迁移工具
python app.py
```

Use Python 3.12 and the full PySide6 distribution, including Qt Quick and multimedia.
The Qt interface handles file drops, the system tray and the platform latency chart.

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
selection and search controls:

![Card view](docs/card-view.png)

---

## 🛠️ Build from source

Run `打包_命令行.bat` in the repository root for a release build.

```bat
打包_命令行.bat
打包_命令行.bat nopause
打包_命令行.bat keyonly
```

The first two commands run PyInstaller in `--onedir` mode, with and without a final pause.
This avoids unpacking the archive again when the splash process starts. The third command
only prepares the local build module.

- The script checks the installed PySide6 first, then tries a portable `_qt` directory.
- The alternative `打包.bat` opens auto-py-to-exe. It shares the credential checks and cleanup.
  Its build options and output still depend on the settings in the GUI.
- Both build entry points require a complete proxy pair when configured. Failed injection
  stops the build. Normal builds remove the temporary module and its bytecode.
  After `keyonly`, run `py -3.12 -B 生成内置Key.py --clean` when done.

---

## 📁 Project structure

```
Minecraft迁移工具/
├── app.py                 # entry point: single instance, splash, tray, close policy
├── core/                  # migrator (backup/rollback/history), scanner, Modrinth+CurseForge client
├── ui/                    # card views, mod details, dialogs, Qt rendering
│   └── qt_main/           # Qt main window (the v6 mainline; runs in-process)
└── utils/                 # self-drawn widgets, theme, config, secrets (API key handling)
```

### Architecture note

The main window, card views and mod details share one Qt event loop. The splash and
crash analysis use separate processes. Legacy interface preferences are ignored.
The [classic Tk sources](archive/tk/README.md) are preserved for reference only;
they are not imported, tested or packaged with the current app.

---

## 📚 Documentation

- [Documentation index](docs/README.md) — choose the right guide for users, developers, testing,
  hand-off work and release preparation.
- [Developer guide](docs/DEVELOPMENT.md) — source setup, Qt startup, configuration,
  test commands, troubleshooting and packaging.
- [Project hand-off](docs/HANDOFF.md) — current implementation details and known pitfalls for
  maintainers taking over the codebase.

## 🔐 Privacy & data

Everything the tool writes stays on your machine:

| File | Contents |
|---|---|
| `~/.minecraft_migrate_config.json` | paths, lists, preferences (review before sharing) |
| `~/.minecraft_migrate_secret.json` | personal CurseForge API key and optional custom proxy URL and token |
| `~/migration_logs/` | one log file per run (the newest 30 are kept) |
| `~/.minecraft_migrate_clicks.log` | UI click trace, used to diagnose crashes |
| `~/.minecraft_migrate_tags.json` | cached Modrinth category names |
| `~/.minecraft_migrate_icons/` | project icons downloaded by the online search |
| `~/migration_history/` | one JSON archive per migration (includes the execution log, capped at 200k characters) |
| `~/crash_snapshots/` | mod-list snapshots taken by the crash analyser |
| `<target>/.migrate_backup/` | the backup taken before a migration |
| `<target>/.migration_history.json` | legacy per-instance history file (still written for older installs) |

The app has no telemetry or analytics. Network features include connectivity checks, background file matching (on by default),
optional category and project lookups, images and links you open. See [API key handling](#api-key-handling)
for the information shared during online mod identification.

---

## 📝 Changelog

**v6.0.0** uses Qt throughout. It adds background card matching, keeps search results
selectable across platforms, and supports copying the crash report in one click.
The settings layout and scrolling have also been updated. Click the update reminder to read
the modpack upgrade guidance. Preview the last migration record and confirm before it
fills in paths, the world name and file lists. You can undo the changes. Migration only
starts when you choose to run it.

See the [Chinese changelog](README.zh-CN.md) for earlier versions, including the 5.0
notification centre and toasts. The 4.0 line introduced the following changes.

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
