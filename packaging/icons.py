"""Create app icons (png/ico/icns) from assets/brand; plain placeholder if the mark is missing."""

from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "packaging" / "build"


def main() -> None:
    BUILD.mkdir(parents=True, exist_ok=True)
    mark = ROOT / "assets/brand/source/mark.png"
    img = (
        Image.open(mark).convert("RGBA")
        if mark.is_file()
        else Image.new("RGBA", (512, 512), "#1f4e79")
    )
    img = img.resize((512, 512))
    img.save(BUILD / "icon.png")
    img.save(BUILD / "icon.ico", sizes=[(s, s) for s in (16, 32, 48, 64, 128, 256)])
    img.save(BUILD / "icon.icns")


if __name__ == "__main__":
    main()
