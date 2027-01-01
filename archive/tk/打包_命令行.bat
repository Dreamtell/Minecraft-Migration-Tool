@echo off
setlocal
chcp 65001 >nul
rem ============================================================
rem  One-click build for the Minecraft migration tool.
rem
rem  Why --onedir:
rem    * --onefile re-extracts the WHOLE archive every time the app
rem      re-launches itself (the splash child does exactly that).
rem      With Qt inside that takes seconds, the parent gives up after
rem      1.2s and kills it -> no Qt splash AND a wasted extraction.
rem
rem  Paths are all absolute (%~dp0) because --specpath changes how
rem  relative --add-data / --icon are resolved.
rem
rem  NOTE: this file must stay UTF-8 (no BOM) and CRLF, otherwise
rem  the Chinese folder name below gets mangled by cmd.
rem
rem  Usage: 打包_命令行.bat                 (pause at the end)
rem         打包_命令行.bat nopause         (no pause, for scripts)
rem         打包_命令行.bat keyonly         (only write/refresh the built-in key)
rem         打包_命令行.bat keyonly nopause
rem         打包_命令行.bat gui             (auto-py-to-exe with the same setup/cleanup)
rem
rem  Built-in CurseForge settings (see utils/secrets.py):
rem    Nothing secret is EVER in this repository. Two kinds of values can be
rem    injected at build time from env vars by 生成内置Key.py into a gitignored
rem    module (Minecraft迁移工具\utils\_build_seed.py), stored as obfuscated
rem    BLOBs (XOR + base64) so that `strings` on the built exe does not reveal
rem    them. That is NOT encryption - see utils/secrets.py.
rem    1) MCTOOL_CF_KEY - a raw CurseForge API key. Maintainer's private build
rem       only. A key is issued to a person, so baking one into a distributed
rem       .exe hands the same credential to every downloader (shared quota, no
rem       attribution, gets throttled or revoked). Do NOT distribute such a build.
rem    2) MCTOOL_CF_PROXY_URL + MCTOOL_CF_PROXY_TOKEN - Cloudflare Worker proxy
rem       URL and APP_TOKEN. The real CurseForge
rem       key stays in the Worker's Secret, the app only sends APP_TOKEN in a
rem       request header (X-MCT-App-Token). The Worker whitelists just
rem       /mods/search, /mods/{id}/files and /fingerprints/432 (one mod).
rem       A bundled token is recoverable. Limit traffic at the Worker.
rem       Set BOTH vars. A partial pair stops the build.
rem    Set them for one build:
rem        set MCTOOL_CF_PROXY_URL=https://xxx.workers.dev
rem        set MCTOOL_CF_PROXY_TOKEN=your-app-token
rem        set MCTOOL_CF_KEY=your-key-here        (optional, private build only)
rem        打包_命令行.bat
rem    Not set -> the build has no built-in key/proxy; users can still paste
rem    their own key in Settings -> Migration & Categories.
rem ============================================================
set "ROOT=%~dp0"
set "PROJ=%ROOT%Minecraft迁移工具"
set "SEED_HELPER=%ROOT%生成内置Key.py"

rem ---- arguments (nopause may be %1 or %2 now that keyonly exists) ----
set "NOPAUSE="
set "KEYONLY="
if /i "%1"=="nopause" set "NOPAUSE=1"
if /i "%2"=="nopause" set "NOPAUSE=1"
if /i "%1"=="keyonly" set "KEYONLY=1"
set "GUI_BUILD="
if /i "%1"=="gui" set "GUI_BUILD=1"

rem Do not let a stale module survive failed Qt preflight checks.
py -3.12 -B "%SEED_HELPER%" --clean
if errorlevel 1 exit /b 1

rem Prefer the installed Qt. Only use a portable copy if it can load multimedia.
if not defined KEYONLY (
  py -3.12 -c "from PySide6 import QtMultimedia, QtQuick, QtQml" 2>nul
  if errorlevel 1 (
    set "PYTHONPATH=%PROJ%\_qt;%ROOT%_qt;%PYTHONPATH%"
    py -3.12 -c "from PySide6 import QtMultimedia, QtQuick, QtQml"
    if errorlevel 1 (
      echo [Qt] Missing QtMultimedia, QtQuick or QtQml. Install the full PySide6 package before building.
      if not defined NOPAUSE pause
      exit /b 1
    )
  )
)

rem ---- inject (or clear) the built-in CurseForge key / proxy defaults ----
rem The helper writes obfuscated BLOBs from MCTOOL_CF_KEY and
rem MCTOOL_CF_PROXY_URL / MCTOOL_CF_PROXY_TOKEN, or deletes a stale
rem seed file when none of them are set (so a previous build can never leak
rem into this one). It also self-checks that encode/decode round-trips.
py -3.12 -B "%SEED_HELPER%"
if errorlevel 1 exit /b 1

if defined KEYONLY (
  echo [key] keyonly: stopping before PyInstaller.
  if not defined NOPAUSE pause
  exit /b 0
)

rem Keep PyInstaller's clean build scoped to this project. A previous private
rem build must not supply a cached analysis or PYZ to a public build.
set "PYINSTALLER_CONFIG_DIR=%ROOT%build\pyinstaller-cache"
set "MCTOOL_CF_KEY="
set "MCTOOL_CF_PROXY_URL="
set "MCTOOL_CF_PROXY_TOKEN="
if defined GUI_BUILD goto build_gui
cd /d "%PROJ%" || goto build_failed
rem 网络延迟图改用 matplotlib（TkAgg 后端），它依赖 numpy —— 不能再排除 numpy，
rem 否则打包后的 exe 里图表会 import 失败；代价是产物大约多 20MB。
rem TkAgg 是运行时动态 import 的，PyInstaller 的钩子不一定能扫到，显式加上。
rem 不要 --uac-admin：迁移只写用户自己的实例目录，不需要管理员；带上它会让
rem 普通双击弹 UAC，且非提权进程（快捷启动器、脚本、自动化测试）根本拉不起来。
py -3.12 -m PyInstaller --clean --noconfirm --onedir --windowed ^
  --icon "%PROJ%\1.ico" ^
  --version-file "%PROJ%\version_info.txt" ^
  --add-data "%PROJ%\1.ico;." ^
  --add-data "%PROJ%\assets\sfx;assets\sfx" ^
  --add-data "%PROJ%\ui\CardSurface.qml;ui" ^
  --add-data "%PROJ%\core\mca\data;core\mca\data" ^
  --additional-hooks-dir "%PROJ%" ^
  --hidden-import tkinterdnd2 ^
  --hidden-import matplotlib.backends.backend_tkagg ^
  --exclude-module cv2 ^
  --hidden-import PySide6.QtMultimedia ^
  --hidden-import PySide6.QtQuick ^
  --hidden-import PySide6.QtQml ^
  --distpath "%ROOT%dist" ^
  --workpath "%ROOT%build" ^
  --specpath "%ROOT%build" ^
  app.py
set "BUILD_RESULT=%ERRORLEVEL%"
goto cleanup

:build_gui
py -3.12 -m auto_py_to_exe
set "BUILD_RESULT=%ERRORLEVEL%"
goto cleanup

:build_failed
set "BUILD_RESULT=1"

:cleanup
rem The key is already inside the bundle by now; do not leave it in the
rem source tree (and .gitignore is the second line of defence).
py -3.12 -B "%SEED_HELPER%" --clean
if errorlevel 1 exit /b 1

if not "%BUILD_RESULT%"=="0" exit /b %BUILD_RESULT%
if defined GUI_BUILD exit /b 0
for %%F in (CardSurface.qml QtQuick.pyd Qt6Quick.dll QtQml.pyd qtquick2plugin.dll QtMultimedia.pyd Qt6Multimedia.dll ffmpegmediaplugin.dll avcodec-*.dll avformat-*.dll avutil-*.dll swresample-*.dll swscale-*.dll) do (
  dir /s /b "%ROOT%dist\app\%%F" >nul 2>nul
  if errorlevel 1 (
    echo [Qt] Missing Qt dependency in dist\app: %%F
    if not defined NOPAUSE pause
    exit /b 1
  )
)

echo.
if not defined NOPAUSE pause
