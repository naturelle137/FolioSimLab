"""Data directory resolution.

Order: ``FOLIOSIMLAB_DATA_DIR`` > portable mode > OS user data dir.
Portable mode: a ``portable.flag`` file next to the executable (frozen app) or
at the repository root (development) selects ``<that dir>/data``.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path

from platformdirs import user_data_path

APP_NAME = "FolioSimLab"
ENV_DATA_DIR = "FOLIOSIMLAB_DATA_DIR"
PORTABLE_FLAG = "portable.flag"


def app_base_dir() -> Path:
    """Directory holding the executable (frozen) or the repo root (dev checkout)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    # .../backend/src/foliosimlab/app/paths.py -> repo root is parents[4]
    return Path(__file__).resolve().parents[4]


def bundled_static_dir() -> Path | None:
    """Built frontend inside a PyInstaller bundle (``<bundle>/web``), else ``None``."""
    root = getattr(sys, "_MEIPASS", None)
    return Path(root) / "web" if root else None


def resolve_data_dir(env: Mapping[str, str] | None = None, base_dir: Path | None = None) -> Path:
    env = os.environ if env is None else env
    override = env.get(ENV_DATA_DIR)
    if override:
        return Path(override).expanduser().resolve()
    base = app_base_dir() if base_dir is None else base_dir
    if (base / PORTABLE_FLAG).is_file():
        return base / "data"
    return user_data_path(APP_NAME, appauthor=False)
