"""把已构建的 PyInstaller 目录版封装成 Windows 免安装版和当前用户安装版。"""
import argparse
import hashlib
import mmap
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = "MCTool-v6/"
PORTABLE = "MCTool-v6-Portable.exe"
SETUP = "MCTool-v6-Setup.exe"
REQUIRED = (
    "app.exe",
    "_internal/1.ico",
    "_internal/python312.dll",
    "_internal/base_library.zip",
    "_internal/PySide6/plugins/platforms/qwindows.dll",
    "_internal/PySide6/plugins/multimedia/ffmpegmediaplugin.dll",
    "_internal/PySide6/Qt6Core.dll",
    "_internal/PySide6/Qt6Widgets.dll",
    "_internal/PySide6/Qt6Gui.dll",
    "_internal/ui/CardSurface.qml",
    "_internal/core/mca/data/mod_colors_1_20.json",
    "_internal/core/crash_analyser/rules/catalog.json",
    "_internal/assets/backgrounds/main.mp4",
)


def write_payload(source, archive):
    for name in REQUIRED:
        path = source / name
        if not path.is_file() or not path.stat().st_size:
            raise SystemExit(f"目录版缺少资源或文件为空，检查 {path}")

    with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED) as payload:
        for path in sorted(source.rglob("*")):
            # 仅接受干净的目录版，避免将个人配置、其它产物或外部目录带入包内。
            name = path.relative_to(source).as_posix()
            if (path.is_symlink() or path.is_junction() or "$" in name
                    or name.split("/")[0] not in {"app.exe", "_internal"}
                    or path.name.startswith((".minecraft_migrate", "_build_seed"))):
                raise SystemExit(f"请检查目录版里的非发布文件或不支持的路径 {path}")
            if path.is_file():
                payload.write(path, ROOT + name)


def build_portable(work, archive, icon, compiler):
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest().upper()
    with zipfile.ZipFile(archive) as payload:
        with payload.open(ROOT + "app.exe") as stream:
            exe_digest = hashlib.file_digest(stream, "sha256").hexdigest().upper()
        sizes = [f'        {{"{key}", {payload.getinfo(ROOT + key).file_size}L}},' for key in REQUIRED]
        count = len(payload.infolist())

    (work / "Payload.cs").write_text(f"""using System.Collections.Generic;
internal static class Payload
{{
    public const string Hash = "{digest}", ExeHash = "{exe_digest}", Root = "{ROOT}";
    public const int Count = {count};
    public static readonly Dictionary<string, long> Required = new Dictionary<string, long>
    {{
{chr(10).join(sizes)}
    }};
}}
""", encoding="utf-8")
    subprocess.run([
        compiler, "/nologo", "/target:winexe", "/platform:x64", "/optimize+", "/codepage:65001",
        "/r:System.IO.Compression.dll", "/r:System.Drawing.dll", "/r:System.Windows.Forms.dll",
        f"/out:{PORTABLE}", f"/win32icon:{icon}", f"/resource:{archive.name},Program.zip",
        HERE / "Portable.cs", "Payload.cs",
    ], cwd=work, check=True)

    # 直接校验 EXE 内嵌的 ZIP，避免在构建机运行 GUI。
    with (work / PORTABLE).open("rb") as stream, archive.open("rb") as zipped:
        with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as image:
            start = image.find(zipped.read(4096))
            end = start + archive.stat().st_size
            if start < 0 or hashlib.sha256(memoryview(image)[start:end]).hexdigest().upper() != digest:
                raise SystemExit("免安装 EXE 内嵌数据校验失败")
    print(f"免安装缓存标识 {digest[:16]}，共 {count} 个文件", flush=True)


def build_setup(work, archive, makensis):
    # 两种发布方式使用同一份程序文件。卸载器只删除清单中的文件和已空的目录。
    with zipfile.ZipFile(archive) as payload:
        payload.extractall(work)
        total = sum(entry.file_size for entry in payload.infolist())
        files = [Path(key.removeprefix(ROOT)) for key in payload.namelist()]
    dirs = {p for name in files for p in name.parents if p != Path(".")}
    remove = [f'Delete "$INSTDIR\\{name}"' for name in files if name != Path("app.exe")]
    remove.extend(f'RMDir "$INSTDIR\\{p}"' for p in sorted(dirs, reverse=True))
    (work / "remove_files.nsh").write_text("\n".join(remove) + "\n", encoding="utf-8-sig")
    template = (HERE / "installer.nsi").read_text(encoding="utf-8")
    (work / "installer.nsi").write_text(template, encoding="utf-8-sig")
    subprocess.run([
        makensis, "/V2", f"/DSIZE_KIB={-(-total // 1024)}",
        f"/DSIZE_MIB={-(-total // 1048576)}", "installer.nsi",
    ], cwd=work, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--onedir", type=Path, default=Path("dist/app"), help="PyInstaller 目录版")
    parser.add_argument("--out", type=Path, default=Path("dist"), help="EXE 输出目录")
    parser.add_argument("--makensis", default="makensis.exe", help="NSIS 3 的 makensis.exe 路径")
    parser.add_argument("--portable-only", action="store_true", help="仅生成免安装版，无需 NSIS")
    args = parser.parse_args()
    source, out = args.onedir.resolve(), args.out.resolve()
    if out.is_relative_to(source):
        parser.error("输出目录不能放在目录版内")
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    if not compiler.is_file():
        parser.error(f"未找到 .NET Framework 编译器 {compiler}")
    makensis = shutil.which(args.makensis) if not args.portable_only else None
    if not args.portable_only and not makensis:
        parser.error("未找到 NSIS，请指定 --makensis 或使用 --portable-only")

    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out, prefix="mct-") as tmp:
        work = Path(tmp)
        archive = work / "Program.zip"
        write_payload(source, archive)
        build_portable(work, archive, source / "_internal/1.ico", compiler)
        outputs = [PORTABLE]
        if makensis:
            build_setup(work, archive, Path(makensis).resolve())
            outputs.append(SETUP)
        for name in outputs:
            print((work / name).replace(out / name))


if __name__ == "__main__":
    main()
