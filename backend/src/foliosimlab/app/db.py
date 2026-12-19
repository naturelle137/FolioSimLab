"""SQLite engine factory and Alembic migrations.

A file database uses write-ahead logging (WAL). Commits are synced to disk one by one
(``synchronous=FULL``), except inside :func:`relaxed_durability`, which the simulation uses:
there a commit waits for no disk (``synchronous=NORMAL``). A crash of the app loses nothing
either way; a power cut can lose the last simulated days, never a part of one. Everything
the user enters is written outside that block, and the next synced commit also secures all
commits before it.

Where WAL is not available, the database keeps its previous journal mode and syncs every
commit.
"""

from __future__ import annotations

import atexit
import sqlite3
import weakref
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, event

DB_FILENAME = "foliosimlab.sqlite"

_relaxed: ContextVar[bool] = ContextVar("foliosimlab_relaxed_durability", default=False)
_engines: weakref.WeakSet[Engine] = weakref.WeakSet()


@atexit.register
def _close_databases() -> None:
    """Close pooled connections on a clean exit: SQLite then folds the WAL into the database."""
    for engine in list(_engines):
        engine.dispose()


@contextmanager
def relaxed_durability() -> Iterator[None]:
    """Commits of this thread may be lost in a power cut (only for results that can be redone)."""
    token = _relaxed.set(True)
    try:
        yield
    finally:
        _relaxed.reset(token)


def _pragma(con: sqlite3.Connection, statement: str) -> Any:
    cur = con.execute(statement)
    try:
        row = cur.fetchone()
        return None if row is None else row[0]
    finally:
        cur.close()


def _enable_wal(con: sqlite3.Connection) -> bool:
    """Switch to WAL if this file system supports it; ``False`` keeps the previous mode."""
    try:
        if _pragma(con, "PRAGMA journal_mode=WAL") != "wal":
            return False
        _pragma(con, "SELECT count(*) FROM sqlite_master")  # WAL needs shared memory to read
    except sqlite3.OperationalError:
        # Suppressed: in use by another process or unreadable, the next query reports that.
        with suppress(sqlite3.OperationalError):
            _pragma(con, "PRAGMA journal_mode=DELETE")
        return False
    return True


def db_path(data_dir: Path) -> Path:
    return data_dir / DB_FILENAME


def make_engine(data_dir: Path, *, scratch: bool = False) -> Engine:
    """Engine of the database in ``data_dir``.

    ``scratch``: a throwaway database that is deleted after use; it is never synced to disk.
    """
    data_dir.mkdir(parents=True, exist_ok=True)
    engine = create_engine(f"sqlite:///{db_path(data_dir).as_posix()}")

    def on_connect(con: sqlite3.Connection, record: Any) -> None:
        if scratch:
            _pragma(con, "PRAGMA journal_mode=MEMORY")
            _pragma(con, "PRAGMA synchronous=OFF")
        else:
            record.info["wal"] = _enable_wal(con)
            _pragma(con, "PRAGMA synchronous=FULL")
            record.info["relaxed"] = False

    def on_checkout(con: sqlite3.Connection, record: Any, proxy: Any) -> None:
        relaxed = _relaxed.get() and record.info.get("wal", False)
        if relaxed != record.info.get("relaxed", False):
            _pragma(con, f"PRAGMA synchronous={'NORMAL' if relaxed else 'FULL'}")
            record.info["relaxed"] = relaxed

    event.listen(engine, "connect", on_connect)
    if not scratch:
        event.listen(engine, "checkout", on_checkout)
        _engines.add(engine)
    return engine


def run_migrations(engine: Engine) -> None:
    """Safely upgrade a file-backed database, including CLI entry points."""
    database = engine.url.database
    if database and database != ":memory:":
        from foliosimlab.app.backup import migrate_with_backup

        migrate_with_backup(engine, Path(database).parent)
    else:
        _run_migrations(engine)


def _run_migrations(engine: Engine) -> None:
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
