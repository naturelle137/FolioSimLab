"""Backup and restore of the local data directory.

A backup is one zip: ``manifest.json`` (app version, schema revision, creation time, SHA-256 of
every file), ``foliosimlab.sqlite`` (a consistent copy made with the SQLite online backup API,
safe while the app runs) and optionally the Parquet cache below ``market/``. What the user typed
in or imported cannot simply be downloaded again, so every backup holds the manual prices, the
original documents (``documents/``) and the point-in-time figures (``observations/``); restoring
one replaces all of them with the backed-up ones. Nothing else of the data directory is read.

Restore validates the manifest and checksums, refuses archives written by a newer schema,
migrates older ones, and keeps the replaced state as an automatic pre-restore backup.
A process-wide lock serialises backup, restore and migration so they never interleave.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, text

from foliosimlab import __version__
from foliosimlab.app.db import DB_FILENAME, _run_migrations, db_path, make_engine

BACKUP_DIR = "backups"
CACHE_DIR = "market"
MANUAL_PRICES = "bars/manual__*.parquet"  # below CACHE_DIR
# Directories that are part of every backup, with the only file names the stores write there
# (temporary files start with a dot and never match).
IMPORT_DIRS = {
    "documents": re.compile(r"[0-9a-f]{64}"),
    "observations": re.compile(r"[A-Za-z0-9_-]+\.parquet"),
}
MANIFEST = "manifest.json"
FORMAT = 1
ENV_RETENTION = "FOLIOSIMLAB_BACKUP_RETENTION"
DEFAULT_RETENTION = 5

_LOCK = threading.RLock()


class BackupError(Exception):
    """Backup problem; ``key`` is a message key for the UI, ``detail`` is for logs."""

    def __init__(self, key: str, detail: str = "") -> None:
        super().__init__(f"{key}: {detail}" if detail else key)
        self.key = key
        self.detail = detail


@dataclass(frozen=True)
class BackupInfo:
    name: str
    path: Path
    created_at: str
    app_version: str
    schema_revision: str | None
    includes_cache: bool
    size: int


def backups_dir(data_dir: Path) -> Path:
    return data_dir / BACKUP_DIR


def retention() -> int:
    raw = os.environ.get(ENV_RETENTION)
    try:
        return max(1, int(raw)) if raw else DEFAULT_RETENTION
    except ValueError:
        return DEFAULT_RETENTION


def head_revision() -> str:
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    head = ScriptDirectory.from_config(cfg).get_current_head()
    assert head is not None
    return head


def _known_revisions() -> set[str]:
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    return {s.revision for s in ScriptDirectory.from_config(cfg).walk_revisions()}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _db_revision(db_file: Path) -> str | None:
    con = sqlite3.connect(db_file)
    try:
        row = con.execute("SELECT version_num FROM alembic_version").fetchone()
    except sqlite3.DatabaseError:
        return None
    finally:
        con.close()
    return None if row is None else str(row[0])


def _snapshot(src: Path, dest: Path) -> None:
    """Copy ``src`` over ``dest`` via the SQLite online backup API (consistent, live-safe)."""
    s, d = sqlite3.connect(src), sqlite3.connect(dest)
    try:
        s.backup(d)
    finally:
        d.close()
        s.close()


def _self_contained(db_file: Path) -> None:
    """Drop the WAL flag copied from the source: an archive is one plain database file."""
    con = sqlite3.connect(db_file)
    try:
        con.execute("PRAGMA journal_mode=DELETE")
    finally:
        con.close()


def _prune(data_dir: Path, keep_name: str | None = None) -> None:
    files = sorted(backups_dir(data_dir).glob("foliosimlab-*.zip"), reverse=True)
    for old in files[retention() :]:
        if old.name != keep_name:
            old.unlink(missing_ok=True)


def create_backup(
    data_dir: Path, *, include_cache: bool = False, label: str = "backup"
) -> BackupInfo:
    with _LOCK:
        return _create(data_dir, include_cache, label)


def _create(data_dir: Path, include_cache: bool, label: str) -> BackupInfo:
    source = db_path(data_dir)
    if not source.is_file():
        raise BackupError("backup.no_database")
    out_dir = backups_dir(data_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC)
    name = f"foliosimlab-{stamp:%Y%m%dT%H%M%S%f}-{label}.zip"
    target = out_dir / name
    with tempfile.TemporaryDirectory(dir=out_dir, prefix=".tmp-") as tmp:
        snap = Path(tmp) / DB_FILENAME
        _snapshot(source, snap)
        _self_contained(snap)
        files: dict[str, Path] = {DB_FILENAME: snap}
        cache = data_dir / CACHE_DIR
        if cache.is_dir():
            for p in sorted(cache.rglob("*") if include_cache else cache.glob(MANUAL_PRICES)):
                if p.is_file():
                    files[f"{CACHE_DIR}/{p.relative_to(cache).as_posix()}"] = p
        for folder, pattern in IMPORT_DIRS.items():
            for p in sorted((data_dir / folder).glob("*")):
                if p.is_file() and pattern.fullmatch(p.name):
                    files[f"{folder}/{p.name}"] = p
        manifest = {
            "format": FORMAT,
            "app_version": __version__,
            "schema_revision": _db_revision(snap),
            "created_at": stamp.isoformat(),
            "includes_cache": include_cache,
            "includes_manual_prices": True,
            "includes_imports": True,
            "files": {n: _sha256(p) for n, p in files.items()},
        }
        partial = Path(tmp) / "out.zip"
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(MANIFEST, json.dumps(manifest, indent=2))
            for n, p in files.items():
                z.write(p, n)
        partial.replace(target)
    _prune(data_dir, keep_name=name)
    return _info(target, manifest)


def _info(path: Path, manifest: dict[str, Any]) -> BackupInfo:
    return BackupInfo(
        name=path.name,
        path=path,
        created_at=manifest["created_at"],
        app_version=manifest["app_version"],
        schema_revision=manifest["schema_revision"],
        includes_cache=bool(manifest["includes_cache"]),
        size=path.stat().st_size,
    )


def list_backups(data_dir: Path) -> list[BackupInfo]:
    """Newest first. Unreadable archives are skipped."""
    out: list[BackupInfo] = []
    for p in sorted(backups_dir(data_dir).glob("foliosimlab-*.zip"), reverse=True):
        try:
            with zipfile.ZipFile(p) as z:
                out.append(_info(p, json.loads(z.read(MANIFEST))))
        except (zipfile.BadZipFile, KeyError, ValueError, OSError):
            continue
    return out


def _validate(z: zipfile.ZipFile) -> dict[str, Any]:
    """Check manifest, entry names and checksums; returns the manifest."""
    try:
        manifest = json.loads(z.read(MANIFEST))
        files: dict[str, str] = manifest["files"]
        if manifest["format"] != FORMAT:
            raise BackupError("backup.unsupported_format", str(manifest["format"]))
        manifest["schema_revision"], manifest["app_version"], manifest["created_at"]  # noqa: B018
    except (KeyError, ValueError, TypeError) as exc:
        raise BackupError("backup.invalid_manifest", repr(exc)) from exc
    if DB_FILENAME not in files:
        raise BackupError("backup.invalid_manifest", "database missing")
    names = {i.filename for i in z.infolist()} - {MANIFEST}
    if names != set(files):
        raise BackupError("backup.invalid_manifest", "file list mismatch")
    for n in files:
        parts = PurePosixPath(n).parts
        ok = n == DB_FILENAME or (len(parts) > 1 and parts[0] == CACHE_DIR)
        folder, _, name = n.partition("/")
        if folder in IMPORT_DIRS:
            ok = IMPORT_DIRS[folder].fullmatch(name) is not None
        if not ok or ".." in parts or PurePosixPath(n).is_absolute() or "\\" in n:
            raise BackupError("backup.invalid_manifest", f"unsafe name {n!r}")
    for n, digest in files.items():
        h = hashlib.sha256()
        with z.open(n) as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        if h.hexdigest() != digest:
            raise BackupError("backup.checksum_mismatch", n)
    return dict(manifest)


@contextmanager
def _replaced(
    data_dir: Path, work: Path, folders: list[str], *, keep_others: bool
) -> Iterator[None]:
    """Move the staged ``folders`` into place; put the live ones back if anything fails."""
    old = work / "replaced"
    old.mkdir()
    swapped: list[str] = []
    try:
        for folder in folders:
            live, staged = data_dir / folder, work / folder
            staged.mkdir(exist_ok=True)
            if keep_others and live.is_dir():
                for p in live.iterdir():
                    if p.is_file() and not (staged / p.name).exists():
                        shutil.copy2(p, staged / p.name)
            if live.exists():
                live.rename(old / folder)
            swapped.append(folder)
            staged.rename(live)
        yield
    except BaseException:
        for folder in reversed(swapped):
            live = data_dir / folder
            if live.exists():
                live.rename(work / folder)
            if (old / folder).exists():
                (old / folder).rename(live)
        raise


def restore_backup(engine: Engine, data_dir: Path, archive: Path) -> BackupInfo | None:
    """Restore ``archive``; returns the pre-restore backup (None if there was no database)."""
    with _LOCK:
        data_dir.mkdir(parents=True, exist_ok=True)
        try:
            z = zipfile.ZipFile(archive)
        except (zipfile.BadZipFile, OSError) as exc:
            raise BackupError("backup.not_an_archive", str(archive)) from exc
        with z, tempfile.TemporaryDirectory(dir=data_dir, prefix=".restore-") as tmp:
            manifest = _validate(z)
            revision = manifest["schema_revision"]
            if revision is not None and revision not in _known_revisions():
                raise BackupError("backup.schema_newer", str(revision))
            work = Path(tmp)
            z.extract(DB_FILENAME, work)
            check = sqlite3.connect(work / DB_FILENAME)
            try:
                result = check.execute("PRAGMA integrity_check").fetchone()
            except sqlite3.DatabaseError as exc:
                raise BackupError("backup.corrupt_database", str(exc)) from exc
            finally:
                check.close()
            if result != ("ok",):
                raise BackupError("backup.corrupt_database", str(result))
            # Migrate the extracted copy first so a failing migration leaves live data untouched.
            staged = make_engine(work)
            try:
                _run_migrations(staged)
            finally:
                staged.dispose()
            # Everything is extracted before anything live is touched.
            for n in manifest["files"]:
                if n != DB_FILENAME:
                    z.extract(n, work)

            pre = None
            if db_path(data_dir).is_file():
                pre = _create(
                    data_dir, include_cache=manifest["includes_cache"], label="pre-restore"
                )
            # Older archives hold no imported files: keep what is there. Without a database there
            # is no pre-restore backup, so existing files are only added to, never removed.
            folders = list(IMPORT_DIRS) if manifest.get("includes_imports") else []
            with _replaced(data_dir, work, folders, keep_others=pre is None):
                _snapshot(work / DB_FILENAME, db_path(data_dir))
            if manifest["includes_cache"]:
                live = data_dir / CACHE_DIR
                if live.exists():
                    shutil.rmtree(live)
                if (work / CACHE_DIR).is_dir():
                    shutil.move(str(work / CACHE_DIR), live)
            elif manifest.get("includes_manual_prices"):  # older backups: keep what is there
                for old in (data_dir / CACHE_DIR).glob(MANUAL_PRICES):
                    old.unlink()
                for new in (work / CACHE_DIR).glob(MANUAL_PRICES):
                    dest = data_dir / CACHE_DIR / "bars" / new.name
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(new), dest)
        engine.dispose()
        return pre


def migrate_with_backup(engine: Engine, data_dir: Path) -> BackupInfo | None:
    """Back up and migrate a staged copy, leaving the live database intact on failure."""
    with _LOCK:
        source = db_path(data_dir)
        if not source.is_file():
            _run_migrations(engine)
            return None
        with engine.connect() as c:
            has = c.execute(
                text("SELECT 1 FROM sqlite_master WHERE name='alembic_version'")
            ).fetchone()
            current = (
                c.execute(text("SELECT version_num FROM alembic_version")).scalar() if has else None
            )
        if current is not None and current not in _known_revisions():
            raise BackupError(
                "backup.schema_newer",
                "Diese Datenbankversion wird nicht unterstützt. Bitte FolioSimLab aktualisieren.",
            )
        if current == head_revision():
            return None
        info = _create(data_dir, include_cache=False, label=f"pre-migration-{current or 'base'}")
        with tempfile.TemporaryDirectory(dir=data_dir, prefix=".migration-") as tmp:
            work = Path(tmp)
            with zipfile.ZipFile(info.path) as z:
                _validate(z)
                z.extract(DB_FILENAME, work)
            staged = make_engine(work)
            try:
                _run_migrations(staged)
            finally:
                staged.dispose()
            engine.dispose()
            _snapshot(work / DB_FILENAME, source)
        return info
