"""Linux desktop integration: install/remove the ``.desktop`` entry and hicolor icons.

Everything goes below ``$XDG_DATA_HOME`` (default ``~/.local/share``); nothing outside the
user's home is touched. The tar.gz has no installer, so ``FolioSimLab install-desktop`` does it.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path

from foliosimlab.app.paths import app_base_dir

ICON_NAME = "foliosimlab"
DESKTOP_NAME = "foliosimlab.desktop"
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256, 512)


def data_home(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    xdg = env.get("XDG_DATA_HOME")
    return Path(xdg) if xdg else Path(env.get("HOME") or Path.home()) / ".local" / "share"


def brand_dir() -> Path:
    """Bundled brand files (frozen: ``<bundle>/brand``), else the checkout's ``assets/brand``."""
    root = getattr(sys, "_MEIPASS", None)
    return Path(root) / "brand" if root else app_base_dir() / "assets" / "brand"


def desktop_template() -> Path:
    root = getattr(sys, "_MEIPASS", None)
    if root:
        return Path(root) / "brand" / DESKTOP_NAME
    return app_base_dir() / "packaging" / "linux" / DESKTOP_NAME


def _exec_path(env: Mapping[str, str]) -> str:
    """Command the launcher runs: the AppImage itself, the frozen binary, or this interpreter."""
    appimage = env.get("APPIMAGE")
    if appimage:
        target = Path(appimage).resolve()
    elif getattr(sys, "frozen", False):
        target = Path(sys.executable).resolve()
    else:
        script = Path(sys.executable).parent / "foliosimlab"  # dev checkout: the console script
        return f'"{script}" desktop'
    return f'"{target}"'


def install(env: Mapping[str, str] | None = None) -> list[Path]:
    """Write the entry and icons; return the written files."""
    env = os.environ if env is None else env
    home = data_home(env)
    written: list[Path] = []
    for size in ICON_SIZES:
        src = brand_dir() / "icons" / f"icon-{size}.png"
        dest = home / "icons" / "hicolor" / f"{size}x{size}" / "apps" / f"{ICON_NAME}.png"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
        written.append(dest)
    svg = brand_dir() / "icons" / "favicon.svg"
    if svg.is_file():
        dest = home / "icons" / "hicolor" / "scalable" / "apps" / f"{ICON_NAME}.svg"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(svg, dest)
        written.append(dest)
    lines = desktop_template().read_text(encoding="utf-8").splitlines()
    text = "\n".join(
        f"Exec={_exec_path(env)}" if line.startswith("Exec=") else line for line in lines
    )
    entry = home / "applications" / DESKTOP_NAME
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text(text + "\n", encoding="utf-8")
    written.append(entry)
    return written


def uninstall(env: Mapping[str, str] | None = None) -> list[Path]:
    """Remove what :func:`install` wrote; return the removed files."""
    home = data_home(os.environ if env is None else env)
    candidates = [home / "applications" / DESKTOP_NAME]
    candidates += [
        home / "icons" / "hicolor" / f"{s}x{s}" / "apps" / f"{ICON_NAME}.png" for s in ICON_SIZES
    ]
    candidates.append(home / "icons" / "hicolor" / "scalable" / "apps" / f"{ICON_NAME}.svg")
    removed = [p for p in candidates if p.is_file()]
    for p in removed:
        p.unlink()
    return removed
