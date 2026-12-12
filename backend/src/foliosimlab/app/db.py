"""SQLite engine factory and Alembic migrations."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine

DB_FILENAME = "foliosimlab.sqlite"


def db_path(data_dir: Path) -> Path:
    return data_dir / DB_FILENAME


def make_engine(data_dir: Path) -> Engine:
    data_dir.mkdir(parents=True, exist_ok=True)
    return create_engine(f"sqlite:///{db_path(data_dir).as_posix()}")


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
