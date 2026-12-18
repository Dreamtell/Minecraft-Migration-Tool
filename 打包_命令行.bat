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
rem
rem  Built-in CurseForge API key (see utils/secrets.py):
rem    The key is NEVER in this repository. It is injected at build time
rem    from the env var MCTOOL_CF_KEY by 生成内置Key.py into a gitignored
rem    module (Minecraft迁移工具\utils\_build_seed.py), stored as an
rem    obfuscated BLOB (XOR + base64) so that `strings` on the built exe
rem    does not reveal it. That is NOT encryption - see utils/secrets.py.
rem    The Git URL a reviewer clicks therefore stays clean, while the
rem    released exe ships with a working default.
rem    Set it for one build:
rem        set MCTOOL_CF_KEY=your-key-here
rem        打包_命令行.bat
rem    Not set -> the build has no built-in key; users can still paste
rem    their own key in Settings -> Migration & Categories.
rem    ! RELEASES SHIP WITHOUT A KEY. The built-in path exists only so the
rem    maintainer can make a private build for their own machine - a key is
rem    issued to a person, so baking one into a distributed .exe hands the same
rem    credential to every downloader (shared quota, no attribution, and it gets
rem    throttled or revoked). Do not distribute a build made with MCTOOL_CF_KEY set.
rem ============================================================
set "ROOT=%~dp0"
set "PROJ=%ROOT%Minecraft迁移工具"
set "SEED_FILE=%PROJ%\utils\_build_seed.py"

rem ---- arguments (nopause may be %1 or %2 now that keyonly exists) ----
set "NOPAUSE="
set "KEYONLY="
if /i "%1"=="nopause" set "NOPAUSE=1"
if /i "%2"=="nopause" set "NOPAUSE=1"
if /i "%1"=="keyonly" set "KEYONLY=1"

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

rem ---- inject (or clear) the built-in CurseForge key ----
rem The helper writes an obfuscated BLOB from MCTOOL_CF_KEY, or deletes a stale
rem seed file when the variable is not set (so a previous build can never leak
rem into this one). It also self-checks that encode/decode round-trips.
py -3.12 "%ROOT%生成内置Key.py"
if errorlevel 1 echo [key] WARNING: key injection failed -- continuing anyway

if defined KEYONLY (
  echo [key] keyonly: stopping before PyInstaller.
  if not defined NOPAUSE pause
  exit /b 0
)

cd /d "%PROJ%"
rem 网络延迟图改用 matplotlib（TkAgg 后端），它依赖 numpy —— 不能再排除 numpy，
rem 否则打包后的 exe 里图表会 import 失败；代价是产物大约多 20MB。
rem TkAgg 是运行时动态 import 的，PyInstaller 的钩子不一定能扫到，显式加上。
rem 不要 --uac-admin：迁移只写用户自己的实例目录，不需要管理员；带上它会让
rem 普通双击弹 UAC，且非提权进程（快捷启动器、脚本、自动化测试）根本拉不起来。
py -3.12 -m PyInstaller --noconfirm --onedir --windowed ^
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

rem The key is already inside the bundle by now; do not leave it in the
rem source tree (and .gitignore is the second line of defence).
if exist "%SEED_FILE%" del /q "%SEED_FILE%"

if not "%BUILD_RESULT%"=="0" exit /b %BUILD_RESULT%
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
