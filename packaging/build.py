"""Build the self-contained bundle and release artifacts for the current OS.

Usage: python packaging/build.py [--version X.Y.Z] [--skip-frontend]
Artifacts land in packaging/out/. Needs uv, pnpm, and per OS: Inno Setup (Windows),
hdiutil/codesign (macOS), appimagetool on PATH or in APPIMAGETOOL (Linux).
"""

import argparse
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "packaging"
BUILD = PKG / "build"
OUT = PKG / "out"
BACKEND = ROOT / "backend"


def run(cmd: list[str | Path], cwd: Path = ROOT, env: dict[str, str] | None = None) -> None:
    print("+", " ".join(map(str, cmd)), flush=True)
    subprocess.run(cmd, cwd=cwd, check=True, env=env)


def pnpm() -> list[str]:
    found = shutil.which("pnpm")
    return [found] if found else [shutil.which("corepack") or "corepack", "pnpm"]


def fresh_portable(folder: Path) -> Path:
    portable = BUILD / "portable" / "FolioSimLab"
    shutil.rmtree(portable.parent, ignore_errors=True)
    shutil.copytree(folder, portable, symlinks=True)
    (portable / "portable.flag").touch()
    return portable


def windows(dist: Path, version: str) -> None:
    folder = dist / "FolioSimLab"
    portable = fresh_portable(folder)
    with zipfile.ZipFile(
        OUT / f"FolioSimLab-{version}-windows-x64-portable.zip", "w", zipfile.ZIP_DEFLATED
    ) as z:
        for f in sorted(portable.rglob("*")):
            z.write(f, Path("FolioSimLab") / f.relative_to(portable))
    iscc = shutil.which("iscc") or r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
    run(
        [
            iscc,
            f"/DAppVersion={version}",
            f"/DSourceDir={folder}",
            f"/DOutDir={OUT}",
            PKG / "windows/foliosimlab.iss",
        ]
    )


def macos(dist: Path, version: str) -> None:
    app = dist / "FolioSimLab.app"
    run(["codesign", "--force", "--deep", "--sign", "-", app])  # ad-hoc, no Developer ID
    stage = BUILD / "dmg"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    run(["ditto", app, stage / "FolioSimLab.app"])
    (stage / "Applications").symlink_to("/Applications")
    run(
        [
            "hdiutil",
            "create",
            "-volname",
            "FolioSimLab",
            "-srcfolder",
            stage,
            "-ov",
            "-format",
            "UDZO",
            OUT / f"FolioSimLab-{version}-macos-arm64.dmg",
        ]
    )


def linux(dist: Path, version: str) -> None:
    folder = dist / "FolioSimLab"
    portable = fresh_portable(folder)
    with tarfile.open(OUT / f"FolioSimLab-{version}-linux-x64.tar.gz", "w:gz") as t:
        t.add(portable, arcname="FolioSimLab")
    appdir = BUILD / "FolioSimLab.AppDir"
    shutil.rmtree(appdir, ignore_errors=True)
    shutil.copytree(folder, appdir / "usr/bin", symlinks=True)
    shutil.copy(PKG / "linux/foliosimlab.desktop", appdir)
    shutil.copy(BUILD / "icon.png", appdir / "foliosimlab.png")
    shutil.copy(BUILD / "icon.png", appdir / ".DirIcon")
    for size in (16, 24, 32, 48, 64, 128, 256, 512):  # hicolor icons, as install-desktop does
        dest = appdir / f"usr/share/icons/hicolor/{size}x{size}/apps/foliosimlab.png"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / f"assets/brand/icons/icon-{size}.png", dest)
    apprun = appdir / "AppRun"
    apprun.write_text(
        '#!/bin/sh\nexec "$(dirname "$(readlink -f "$0")")/usr/bin/FolioSimLab" "$@"\n'
    )
    apprun.chmod(apprun.stat().st_mode | stat.S_IEXEC)
    tool = os.environ.get("APPIMAGETOOL") or shutil.which("appimagetool")
    if not tool:
        raise SystemExit("appimagetool not found (set APPIMAGETOOL or put it on PATH)")
    run(
        [
            tool,
            "--appimage-extract-and-run",
            appdir,
            OUT / f"FolioSimLab-{version}-linux-x64.AppImage",
        ],
        env={**os.environ, "ARCH": "x86_64"},
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default=None)
    ap.add_argument("--skip-frontend", action="store_true")
    args = ap.parse_args()
    version = args.version or re.search(
        r'__version__ = "([^"]+)"', (BACKEND / "src/foliosimlab/__init__.py").read_text()
    ).group(1)  # type: ignore[union-attr]
    version = version.removeprefix("v")

    if not args.skip_frontend:
        run([*pnpm(), "install", "--frozen-lockfile"], ROOT / "frontend")
        run([*pnpm(), "build"], ROOT / "frontend")
    uv = ["uv", "run", "--frozen", "--group", "packaging", "--extra", "desktop"]
    run([*uv, "python", PKG / "icons.py"], BACKEND)
    run([*uv, "python", PKG / "licenses.py", BUILD / "THIRD_PARTY_LICENSES.txt"], BACKEND)
    dist = BUILD / "dist"
    shutil.rmtree(dist, ignore_errors=True)
    run(
        [
            *uv,
            "pyinstaller",
            "--noconfirm",
            "--distpath",
            dist,
            "--workpath",
            BUILD / "work",
            PKG / "foliosimlab.spec",
        ],
        BACKEND,
    )
    OUT.mkdir(parents=True, exist_ok=True)
    system = platform.system()
    {"Windows": windows, "Darwin": macos, "Linux": linux}[system](dist, version)
    exe = {
        "Windows": dist / "FolioSimLab/FolioSimLab.exe",
        "Darwin": dist / "FolioSimLab.app/Contents/MacOS/FolioSimLab",
        "Linux": dist / "FolioSimLab/FolioSimLab",
    }[system]
    run([sys.executable, PKG / "smoke.py", exe])
    print("artifacts:", *sorted(p.name for p in OUT.iterdir()), sep="\n  ")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
