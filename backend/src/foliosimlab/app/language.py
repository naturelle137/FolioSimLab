"""UI language (``de`` | ``en``): persisted in the ``setting`` table, OS locale on first start.

Existing installs (disclaimer already accepted before this setting existed) keep ``de``;
a fresh install follows the operating-system locale and stores the result, so later
changes of the OS locale do not flip the language behind the user's back.
"""

from __future__ import annotations

import json
import locale
import os
import sys

from sqlalchemy import Engine, text

LANGUAGES = ("de", "en")
DEFAULT = "de"
_KEY = "language"


def _os_locale_tag() -> str:
    for var in ("LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG"):
        value = os.environ.get(var, "")
        if value and value not in {"C", "POSIX"}:
            return value.split(":")[0]
    if sys.platform == "win32":  # pragma: no cover - platform specific
        import ctypes

        buf = ctypes.create_unicode_buffer(85)
        if ctypes.windll.kernel32.GetUserDefaultLocaleName(buf, len(buf)):  # type: ignore[attr-defined]
            return buf.value
    return locale.getlocale()[0] or ""


def detect_os_language() -> str:
    """``en`` for English locales, otherwise ``de`` (the only other shipped language)."""
    tag = _os_locale_tag().lower().replace("-", "_")
    return "en" if tag == "en" or tag.startswith("en_") else DEFAULT


def _read(engine: Engine, key: str) -> str | None:
    with engine.connect() as c:
        row = c.execute(text("SELECT value FROM setting WHERE key = :k"), {"k": key}).fetchone()
    return None if row is None else str(json.loads(row[0]))


def get_language(engine: Engine) -> str:
    stored = _read(engine, _KEY)
    if stored in LANGUAGES:
        return str(stored)
    lang = DEFAULT if _read(engine, "disclaimer") is not None else detect_os_language()
    set_language(engine, lang)
    return lang


def set_language(engine: Engine, lang: str) -> None:
    if lang not in LANGUAGES:
        raise ValueError(lang)
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO setting (key, value) VALUES (:k, :v) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
            ),
            {"k": _KEY, "v": json.dumps(lang)},
        )
