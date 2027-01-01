<img src="Minecraft迁移工具/cube_icon_256.png" width="88" align="right" alt="Minecraft Modpack Migration Tool" />

# Minecraft Modpack Migration Tool

**English** · [简体中文](README.zh-CN.md) · [Quick start](#first-migration) · [Rollback](#restoring-lists-and-files) · [v6.0.0 release notes](Minecraft迁移工具/RELEASE_NOTES.md)

A free, open-source Windows desktop tool that copies **mods, configs, saves and other files** from
one Minecraft instance to another — so updating a modpack no longer means losing the setup you
have tuned for months.

- 🆓 Free and open source (MIT) — no ads, no donations, no paid tier, **no telemetry**
- 📴 The core job (migration) works fully offline
- 🪟 Windows 10 / 11 · Python 3.12 · Qt desktop interface (PySide6)
- 🌐 Chinese / English UI — switch it in *Settings → Appearance → Language*

---

## ✨ What it does

### 🚚 Migration
- Copy a world and the files you choose in **Mods**, **Config** and **Other files**. Add `options.txt` to **Other files** if you want to bring your game settings across.
- **Dry run** uses the same planning rules as a real migration. It can save local logs and history without copying game files or creating a target backup.
- Before a real migration, the app estimates the space needed for planned copies and backups, adds a margin and stops if it detects insufficient free space.
- Open **History** to search the records, inspect errors, reuse your lists or [restore files](#restoring-lists-and-files).

### 🧩 Mod diff scanning

- **Scan diff** compares mod IDs, versions and loader information from the two `mods/` folders. The direction is always source to target. If the target has a newer version, copying the source would be a **Downgrade**.
- Clicking **Scan diff** again for the same pair of instances brings the existing window back with its search, selections and scroll position intact. If you changed files in `mods/`, close the diff window and scan again.
- Bulk selection only affects filtered results. **Apply selected** also includes checked items hidden by the filter.
- **New** items start selected. Check **Updated** and **Downgrade** entries before applying. You can select **Target-only** items for review, but they have no source file to copy.
- **Apply selected** replaces the current Mods list. Save a copy first if you need it. Target-only entries are excluded. If no eligible entries remain, the current list stays intact. Applying a selection leaves game files untouched.

### 📁 List management & big view
- Each of the three tabs shows a live item count. Use **Check existence** on any tab to highlight missing or duplicate entries in the source list.
- Drag files or folders onto a list, or paste files into **Big view** with `Ctrl+V`.
- In **Big view** or **Scan diff**, double-click a mod to see its local metadata. Right-click to see the matched project when available, or the local details otherwise.

### 🌐 Language
Choose Chinese or English in **Settings → Appearance → Language**. The main window, settings and tray menu update immediately. Reopen other windows to see the new language.

### 🎨 UI
- Settings are grouped by task. Use the sidebar or, in smaller windows, the tabs at the top.
  Press `Ctrl+F` to find a setting or a toolbar button by name. Press `Esc` to clear the search
  and return to your original position. Most settings save automatically. Connection credentials
  have their own Save buttons.
- New profiles start with a plain background. To try the bundled video, go to **Settings → Appearance → Background and framing → Sample**. The video plays muted and loops. Supported dialogs use a blurred still frame.
- **Choose file…** selects your own image or video. Keep that file in place. **Clear** restores the plain background. Your choice is saved immediately.
- Customisable toolbar: hide the buttons you never use and reorder the rest.
- Closing the window can keep a running task in the system tray.
- Each Windows account can run one main window. Starting another copy from source or from the
  packaged app restores that window, even when it is minimized or in the tray.
- An optional splash screen runs in a separate process while the main window starts.

### Chunk manager

The world editor is based on [MCA Selector 2.9](https://github.com/Querz/mcaselector) by **Querz**.
We ported parts of its chunk processing code and reused its terrain color tables.
See the [original MIT license](Minecraft迁移工具/core/mca/data/LICENSE-MCA-Selector.txt).

Open **Chunk manager** from the main window to load a world, choose a dimension and inspect terrain.
Standalone saves use [built-in mod block colors](docs/MCA_MODULE.md#地图配色) automatically. You can preview a world without installing a collector mod or importing a palette.

Close the game or server and keep a full copy of the world outside the save folder. Before importing or deleting chunks, check the selection, enable backups and note the destination and dimension in the log. Chunk edits have a separate [manual restore procedure](docs/MCA_MODULE.md#7-备份与手动恢复) (in Chinese). The rollback button in **History** applies to migrations.

### Crash diagnostics in Qt

Select an instance folder to inspect the latest run. Hover over the log name beside the results
to see which files were used and how many were skipped. To investigate an older failure, add
the specific report or archived log. Once you add files, only your selection is used.
Large logs are sampled at the beginning and end. Diagnosis runs locally.
Choose **Copy report** or press `Ctrl+Shift+C` to copy a plain-text report. You can also
copy the overview or one finding instead of sharing the entire report.

## 🔍 Online mod search (optional)

Opening mod cards in **Big view** or the diff window starts an online file check by default.
Right-click a verified match to read its Modrinth project or CurseForge file summary.
Until there is a match, right-click shows local information. Double-click always shows local details.

**Online search** keeps you on the results list. An exact match identifies a particular release of your local JAR. It can still appear when no newer release matches your game version and loader. A name or metadata match is only a candidate.

Under **Settings → Mod platforms → Mod cards**, the first two features below have separate switches. You can still search manually with both switched off.

| Feature | When it runs | Information sent |
| --- | --- | --- |
| Match mod files online in the background | On by default when viewing mod cards | SHA-512 digests in batches to [Modrinth](https://modrinth.com). For unmatched files, one fingerprint at a time to [CurseForge](https://www.curseforge.com) if configured |
| Get mod categories online | Off by default. Reopen **Big view** after changing it | On a cache miss, a mod ID or name goes to Modrinth. If no exact slug or title matches, local tags remain |
| Online search | When you open the search panel or submit a query | Checks the local JAR with each configured service, then may search by name, mod ID or keywords. Changing the original query switches to text search |
| Modrinth project images | Loaded automatically when you open a description, changelog or gallery | Image hosts see the request IP address, User-Agent and image URL. Requests contain no platform keys or local file information. |

The gallery wraps in both directions. Select **Previous** on the first image to see the last one, or **Next** on the last image to return to the first. Project pages display PNG, JPEG, GIF and WebP images from direct, public HTTPS links. If an inline image fails to load or exceeds the size limit, its link stays available.

### How the CurseForge API is used — metadata only

- The tool matches a **mod the user already has on disk** to its CurseForge project and shows the
  project name, author, latest file version and supported game versions / loader.
- It **never downloads, mirrors or redistributes mod files** through the API. It shows a link to
  the **official CurseForge project / file page**, and the download happens there — on CurseForge,
  on the author's own page, with their monetisation untouched. The tool deliberately does **not**
  use the CDN `downloadUrl` returned by the API, because that would bypass the author's page.
- The network indicator checks connectivity separately without calling the CurseForge API.
- The desktop client identifies itself with a project contact URL. The Worker uses its own
  User-Agent for requests to CurseForge.
- The client caches project icons locally. The optional Modrinth category lookup has a separate cache and setting.
- Migration works offline. Use your launcher to install missing mods.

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
  The app does not upload the JAR or its local path.
- Empty results keep your selected game version and loader. File identity and the latest compatible
  version are separate. A verified local release stays identifiable even if no update matches.
- Never distribute a build containing `MCTOOL_CF_KEY`. Bundled values can be recovered.
  See the [deployment and packaging guide](docs/DEVELOPMENT.md#部署-cloudflare-worker).

---

## 📦 Download & install

### Option 1 — prebuilt executable (recommended)
Choose one of the Windows x64 packages available for your version on [Releases](https://github.com/Dreamtell/Minecraft-Migration-Tool/releases). Each includes Python and the sample video.

| Package | How to use it |
| --- | --- |
| `MCTool-v6-Portable.exe` | Carry just the EXE. The first launch prepares a local copy under `%LOCALAPPDATA%\MCTool\Portable\`. Later launches reuse it. A new build gets a separate cache. |
| `MCTool-v6-Setup.exe` | Choose a writable folder after selecting components. Upgrades reuse your current installation folder. To move the app, uninstall it in Windows Settings first, then install it in the new location. |
| ZIP | Extract the entire archive and run `app.exe`. Keep the `_internal` folder beside it. |

All three use the same settings for the current Windows account. Exit the running copy from the system tray before switching builds. On another computer, select **Sample** again to enable the built-in background.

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

### First migration

Close the game or server using either instance. Keep a separate copy of important worlds outside both instance folders.

1. **Choose the source and target.** Use the instance roots, the folders directly containing `mods/`, `config/` and `saves/`. Both must exist. They cannot be the same folder or be nested inside each other.
2. **Enter the save name.** For `saves/My World/`, type `My World`. The main window requires a name. If the source world is missing, continuing past the warning skips that world.
3. **Add at least one entry across the three lists.** Use one entry per line. Drag in files, import a mod changelog or enable **Edit lists** to type directly. Opening a list in **Big view** or opening the diff window makes the main lists read-only. Closing all of those windows restores your previous edit setting.

   | List | Example entry | Relative to |
   | --- | --- | --- |
   | Mods | `example-1.0.jar` | Source `mods/` folder |
   | Config | `jei/jei.toml` | Source `config/` folder. For `config/jei/jei.toml`, omit the `config/` prefix to avoid searching an extra level. Matching files will be overwritten |
   | Other files | `options.txt` or `resourcepacks/` | Source instance root |

4. **Preview first.** Enable **Dry run (preview only)** and click **Dry run**. Review missing items, skipped files, conflicts, overwrites and any older mods to be moved aside.
5. **Run the migration.** Check the overwrite options, disable Dry run and click **Start migration**. Review the result and any failures before launching the target instance.

> **Check the world name before you start.** If a world with that name already exists in the target, incoming files overwrite files at the same paths inside it. Turning off mod overwrites still allows matching world and config files to be overwritten.

During a migration or scan, closing the main window offers to keep the task running in the tray when available. Click the tray icon or start the app again to restore the window.

### Restoring lists and files

| Goal | Action | Effect |
| --- | --- | --- |
| Reuse a record | Preview and confirm **Apply last record**, or choose **History → Apply to main window** | Fills in the paths, save name and three lists. Start migration separately |
| Undo that change | **Undo apply** | Restores the previous form values |
| Reset only the lists | Hold **Restore lists** for about one second after applying a record | Restores the three lists from that record, keeping the current paths and save name |
| Restore files on disk | **History → Roll back to before migration** → choose categories → **Rollback preview** | Confirmation changes the **original target recorded in History**, even if the main window now points elsewhere |

A real migration backs up the target's `mods/`, `config/`, `saves/`, root `options.txt` and items in **Other files**. The backup also records which items were absent. Copying the source `options.txt` still requires adding it to **Other files**.

**Is the rollback button disabled?** Dry runs have no backup. For a real migration, make sure the original target is still at the recorded path and its `.migrate_backup/rec_<record ID>/` folder exists and matches the selected record.

Close the game or server using the target world before rolling back. Restoring an entire mods or config directory can remove files added later. Review the preview carefully. Worlds are compared individually. Other newly created worlds stay in place. A current world that needs to be replaced or removed is first saved in a `.migrate_backup_recovery-*` folder under the target.

---

## 🖥️ Screenshots

These screenshots illustrate the main areas. Layouts vary with the version, window size and toolbar preferences.

**Main window**

![Main window](docs/main-window.png)

**Main window in English**

![Main window, English](docs/main-window-en.png)

**Mod diff scan** shows differences and their distribution. Target-only rows are for review.

![Mod diff scan](docs/mod-diff.png)

**Card view** shows mod icons, versions, loaders and descriptions.

![Card view](docs/card-view.png)

---

## 🛠️ Build from source

The release script uses `py -3.12`. Install the dependencies for that interpreter, then choose a command in Command Prompt at the repository root.

```bat
打包_命令行.bat
打包_命令行.bat nopause
打包_命令行.bat keyonly
```

The first two commands run PyInstaller in `--onedir` mode, with and without a final pause.
This avoids unpacking the archive again when the splash process starts. The third command
only prepares the local build module.

Once `dist/app` is ready, run `py -3.12 tools/windows/build.py --portable-only` for the portable EXE. To build both EXEs, put NSIS 3's `makensis.exe` on PATH and run `py -3.12 tools/windows/build.py`. The [Windows build guide](docs/DEVELOPMENT.md#封装免安装版和安装版) covers prerequisites and verification.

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
├── app.py                 # process dispatch and single-instance startup
├── core/                  # migration plans, backups, rollback, mod lookup, crash analysis and chunk I/O
├── ui/                    # card views, mod details, dialogs, Qt rendering
│   └── qt_main/           # main window, settings, tray, history, diagnostics and chunk manager
└── utils/                 # language, config, logs, history and credentials
```

### Architecture note

The main window, card views and mod details share one Qt event loop. The splash runs separately, and crash analysis normally uses a worker process. Legacy backend preferences are ignored. The [classic Tk sources](archive/tk/README.md) are archived separately from the current app and its tests.

---

## 📚 Documentation

- [Documentation index](docs/README.md) — choose the right guide for users, developers, testing,
  hand-off work and release preparation.
- [Developer guide](docs/DEVELOPMENT.md) — source setup, Qt startup, configuration,
  test commands, troubleshooting and packaging.
- [Project hand-off](docs/HANDOFF.md) — current implementation details and known pitfalls for
  maintainers taking over the codebase.

## 🔐 Privacy & data

These are the default locations. `~` is your home folder. Set `MCTOOL_CONFIG` to a JSON **file** to relocate the configuration, logs, records, messages, click trace, project icons and crash snapshots together. Category data and the fatal error log stay in your home folder. Set `MCTOOL_SECRET_FILE` separately to relocate credentials.

| File | Contents |
|---|---|
| `~/.minecraft_migrate_config.json` | paths, lists, preferences (review before sharing) |
| `~/.minecraft_migrate_secret.json` | personal CurseForge API key and optional custom proxy URL and token |
| `~/migration_logs/` | one log file per run (the newest 30 are kept) |
| `~/.minecraft_migrate_messages.json` | message history |
| `~/.minecraft_migrate_clicks.log` | UI click trace, used to diagnose crashes |
| `~/.minecraft_migrate_fatal.log` | fatal process errors |
| `~/.minecraft_migrate_tags.json` | cached Modrinth category names |
| `~/.minecraft_migrate_icons/` | project icons downloaded by the online search |
| `~/migration_history/` | one JSON archive per migration (includes the execution log, capped at 200k characters) |
| `~/crash_snapshots/` | mod-list snapshots taken by the crash analyser |
| `<target>/.migrate_backup/rec_<record-id>/` | backup for one migration record |
| `<target>/.migrate_backup_recovery-*/` | worlds saved separately during rollback |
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
