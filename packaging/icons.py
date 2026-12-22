"""Stage the app icons (png/ico/icns) from the generated brand kit in assets/brand/icons."""

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "packaging" / "build"
ICONS = ROOT / "assets" / "brand" / "icons"


def main() -> None:
    BUILD.mkdir(parents=True, exist_ok=True)
    for src, dest in (("icon-512.png", "icon.png"), ("icon.ico", "icon.ico"), ("icon.icns", "icon.icns")):
        shutil.copyfile(ICONS / src, BUILD / dest)


if __name__ == "__main__":
    main()
