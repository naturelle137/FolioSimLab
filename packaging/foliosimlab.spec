# PyInstaller spec (one-folder). Run via packaging/build.py, which builds the frontend first.
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

root = Path(SPECPATH).parent
backend = root / "backend"
web = root / "frontend" / "dist"
assert (web / "index.html").is_file(), "build the frontend first (pnpm build)"
icon = root / "packaging" / "build" / ("icon.ico" if sys.platform == "win32" else "icon.icns")
icon_arg = [str(icon)] if icon.is_file() and sys.platform != "linux" else None

datas = [
    (str(web), "web"),
    (str(root / "frontend/src/locales/de.json"), "foliosimlab/research/report_assets/locales"),
    (str(root / "frontend/src/locales/en.json"), "foliosimlab/research/report_assets/locales"),
    (str(root / "frontend/src/theme/light.css"), "foliosimlab/research/report_assets/theme"),
    (str(backend / "src/foliosimlab/app/migrations"), "foliosimlab/app/migrations"),
    (str(root / "packaging" / "build" / "THIRD_PARTY_LICENSES.txt"), "."),
    (str(root / "LICENSE"), "."),
    # Linux `install-desktop` (app/desktop_entry.py) reads these from <bundle>/brand
    (str(root / "assets/brand/icons"), "brand/icons"),
    (str(root / "packaging/linux/foliosimlab.desktop"), "brand"),
]
# Package resources read at runtime (starter universe, research/macro/LLM YAML).
datas += collect_data_files("foliosimlab")
hidden = collect_submodules("uvicorn") + collect_submodules("foliosimlab") + ["sqlalchemy.dialects.sqlite"]
if sys.platform in ("win32", "darwin"):
    hidden += collect_submodules("webview")
# Arelle (ESEF/iXBRL import) loads plugins, config and resource files at runtime
arelle_datas, arelle_binaries, arelle_hidden = collect_all("arelle")
datas += arelle_datas
hidden += arelle_hidden

a = Analysis(
    [str(root / "packaging" / "entry.py")],
    pathex=[str(backend / "src")],
    binaries=arelle_binaries,
    datas=datas,
    hiddenimports=hidden,
    excludes=["lightgbm", "chronos", "torch"],  # optional extra `gbm`, kept out of the desktop bundle (docs/packaging.md)
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    exclude_binaries=True,
    name="FolioSimLab",
    console=sys.platform == "linux",
    icon=icon_arg,
)
coll = COLLECT(exe, a.binaries, a.datas, name="FolioSimLab")
if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="FolioSimLab.app",
        icon=str(icon) if icon.is_file() else None,
        bundle_identifier="io.github.naturelle137.foliosimlab",
        info_plist={"CFBundleShortVersionString": "1.4.0", "NSHighResolutionCapable": True},
    )
