"""WAL mode, sync level, fallback, crash and concurrent access (#285)."""

import sqlite3
import subprocess
import sys
import threading
import time
import zipfile
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from foliosimlab.app import backup, db
from foliosimlab.app.db import db_path, make_engine, relaxed_durability, run_migrations
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.app.server import create_app
from foliosimlab.data.store import MarketStore
from foliosimlab.sim.engine import Simulator
from test_sim import World, three_years

OFF, NORMAL, FULL = 0, 1, 2


def _fresh(data_dir: Path) -> Engine:
    engine = make_engine(data_dir)
    run_migrations(engine)
    return engine


def _modes(engine: Engine) -> tuple[str, int]:
    with engine.connect() as c:
        return (
            str(c.execute(text("PRAGMA journal_mode")).scalar()),
            int(str(c.execute(text("PRAGMA synchronous")).scalar())),
        )


def _rows(engine: Engine) -> dict[str, list[tuple[Any, ...]]]:
    with engine.connect() as c:
        return {
            table: [tuple(r) for r in c.execute(text(f"SELECT * FROM {table} ORDER BY {order}"))]
            for table, order in (
                ("ledger_event", "sequence"),
                ("decision", "rowid"),
                ("valuation_snapshot", "day"),
            )
        }


def _assert_replay_matches(ledger: LedgerService, pid: str) -> None:
    stored = ledger.state(pid)
    ledger.rebuild(pid)
    assert ledger.state(pid) == stored


def _wal_file(data_dir: Path) -> Path:
    return data_dir / f"{db.DB_FILENAME}-wal"


def test_commits_are_synced_except_inside_relaxed_durability(tmp_path: Path) -> None:
    engine = _fresh(tmp_path)
    assert _modes(engine) == ("wal", FULL)
    with relaxed_durability():
        assert _modes(engine) == ("wal", NORMAL)
        other: list[tuple[str, int]] = []
        t = threading.Thread(target=lambda: other.append(_modes(engine)))
        t.start()
        t.join()
        assert other == [("wal", FULL)]  # a user write beside a running simulation
    assert _modes(engine) == ("wal", FULL)


def test_scratch_database_is_never_synced(tmp_path: Path) -> None:
    engine = make_engine(tmp_path, scratch=True)
    run_migrations(engine)
    with relaxed_durability():
        assert _modes(engine) == ("memory", OFF)
    engine.dispose()


def test_only_the_simulated_days_skip_the_sync(tmp_path: Path) -> None:
    w, pid = three_years(tmp_path)  # creating the portfolio is a user write
    assert _modes(w.engine) == ("wal", FULL)
    seen: list[tuple[str, int]] = []
    w.sim.advance(pid, progress=lambda done, total: seen.append(_modes(w.engine)))
    assert seen and set(seen) == {("wal", NORMAL)}
    assert _modes(w.engine) == ("wal", FULL)


@pytest.mark.parametrize("failure", ["refused", "error", "unreadable"])
def test_without_wal_the_database_keeps_the_previous_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    real = db._pragma

    def unsupported(con: sqlite3.Connection, statement: str) -> Any:
        if statement == "PRAGMA journal_mode=WAL":
            if failure == "refused":
                return "delete"
            if failure == "error":
                raise sqlite3.OperationalError("disk I/O error")
        if failure == "unreadable" and "sqlite_master" in statement:
            raise sqlite3.OperationalError("locking protocol")
        return real(con, statement)

    monkeypatch.setattr(db, "_pragma", unsupported)
    w, pid = three_years(tmp_path)
    with relaxed_durability():
        assert _modes(w.engine) == ("delete", FULL)  # no NORMAL without WAL
    assert w.sim.advance(pid).days == 36
    assert backup.create_backup(tmp_path).path.is_file()


def test_wal_locked_out_by_another_process_falls_back(tmp_path: Path) -> None:
    path = db_path(tmp_path)
    holder = sqlite3.connect(path, isolation_level=None)
    holder.execute("CREATE TABLE t (x)")
    holder.execute("BEGIN")
    holder.execute("SELECT * FROM t").fetchall()  # holds a shared lock in rollback mode
    engine = make_engine(tmp_path)
    assert _modes(engine) == ("delete", FULL)
    holder.close()
    engine.dispose()


CHILD = """
import os, sys, time
from pathlib import Path

from foliosimlab.app.db import make_engine
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.data.store import MarketStore
from foliosimlab.sim import engine as sim_engine

data, mode = Path(sys.argv[1]), sys.argv[2]
db = make_engine(data)
sim = sim_engine.Simulator(LedgerService(db), MarketStore(data), db)
real, calls = sim_engine.insert_decisions, []

def insert_then_die(c, decisions):
    real(c, decisions)
    calls.append(1)
    if len(calls) == 20:
        os._exit(9)  # inside the day's transaction, its events already written

def progress(done, total):
    if done == 20:
        print("day 20", flush=True)
        time.sleep(60)

if mode == "mid_day":
    sim_engine.insert_decisions = insert_then_die
sim.advance("p", progress=progress if mode == "between_days" else None)
"""


@pytest.mark.parametrize(("mode", "complete_days"), [("mid_day", 19), ("between_days", 20)])
def test_killed_advance_leaves_complete_days_and_resumes_identically(
    tmp_path: Path, mode: str, complete_days: int
) -> None:
    whole, pid = three_years(tmp_path / "whole")
    whole.sim.advance(pid)
    cut, _ = three_years(tmp_path / "cut")
    cut.engine.dispose()

    proc = subprocess.Popen(
        [sys.executable, "-c", CHILD, str(tmp_path / "cut"), mode],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None
    if mode == "between_days":
        assert proc.stdout.readline().strip() == "day 20"
        proc.kill()
    assert proc.wait(timeout=60) != 0
    proc.stdout.close()
    assert _wal_file(tmp_path / "cut").is_file()  # nobody closed the database

    after = _rows(cut.engine)
    days = [r[1] for r in after["valuation_snapshot"]]
    assert len(days) == complete_days
    assert cut.sim.last_day(pid) == date.fromisoformat(days[-1])
    _assert_replay_matches(cut.ledger, pid)
    assert max(e.event_time.date() for e in cut.ledger.events(pid)) <= date.fromisoformat(days[-1])

    cut.sim.advance(pid)
    expected = _rows(whole.engine)
    resumed = _rows(cut.engine)
    for table in expected:
        assert resumed[table] == expected[table], table


def _running(w: World, pid: str, at: int) -> tuple[threading.Thread, threading.Event, list[Any]]:
    """``advance`` in a thread, returned at day ``at``; it cannot end before the event is set."""
    reached, release = threading.Event(), threading.Event()
    errors: list[Any] = []

    def progress(done: int, total: int) -> None:
        if done == at:
            reached.set()
        if done == 30:
            release.wait(timeout=60)
        time.sleep(0.01)

    def run() -> None:
        try:
            w.sim.advance(pid, progress=progress)
        except Exception as exc:  # reported by the test
            errors.append(exc)

    t = threading.Thread(target=run)
    t.start()
    assert reached.wait(timeout=60)
    return t, release, errors


def test_backup_taken_while_a_run_is_writing_is_consistent(tmp_path: Path) -> None:
    live = tmp_path / "live"
    w, pid = three_years(live)
    t, release, errors = _running(w, pid, 10)
    info = backup.create_backup(live)
    assert t.is_alive()  # the run was still writing
    release.set()
    t.join()
    assert not errors

    with zipfile.ZipFile(info.path) as z:
        header = z.read(db.DB_FILENAME)[:20]
    assert header[18:20] == b"\x01\x01"  # a plain database file, not flagged as WAL

    other = tmp_path / "other"
    engine = _fresh(other)
    backup.restore_backup(engine, other, info.path)
    ledger = LedgerService(engine)
    sim = Simulator(ledger, MarketStore(live), engine)
    days = [r[1] for r in _rows(engine)["valuation_snapshot"]]
    assert 10 <= len(days) <= 30
    assert sim.last_day(pid) == date.fromisoformat(days[-1])
    _assert_replay_matches(ledger, pid)
    sim.advance(pid)
    assert _rows(engine) == _rows(w.engine)


def test_restore_over_a_database_with_a_wal_file(tmp_path: Path) -> None:
    w, pid = three_years(tmp_path)
    info = backup.create_backup(tmp_path)  # before the run
    reader = sqlite3.connect(db_path(tmp_path))  # keeps the -wal file in place
    reader.execute("SELECT count(*) FROM portfolio").fetchone()
    w.sim.advance(pid)
    assert _wal_file(tmp_path).stat().st_size > 0

    backup.restore_backup(w.engine, tmp_path, info.path)
    count = "SELECT count(*) FROM valuation_snapshot"
    assert reader.execute(count).fetchone() == (0,)
    reader.close()
    assert _rows(w.engine)["valuation_snapshot"] == []
    assert _rows(w.engine)["ledger_event"] == []
    assert _modes(w.engine) == ("wal", FULL)


def test_api_writes_during_a_running_simulation_succeed(tmp_path: Path) -> None:
    w, pid = three_years(tmp_path)
    app = create_app(tmp_path)
    client = TestClient(app)
    t, release, errors = _running(w, pid, 2)
    writes = 0
    while t.is_alive():
        r = client.put("/api/settings/theme", json={"theme": "light"})
        assert r.status_code == 200, r.text
        writes += 1
        if writes == 20:
            release.set()
    t.join()
    assert not errors and writes >= 20


def test_clean_exit_leaves_one_plain_to_open_file(tmp_path: Path) -> None:
    """A process that never disposes its engine still folds the WAL into the database."""
    code = (
        "import sys; from pathlib import Path; "
        "from foliosimlab.app.db import make_engine, run_migrations; "
        "e = make_engine(Path(sys.argv[1])); run_migrations(e); e.connect().close()"
    )
    subprocess.run([sys.executable, "-c", code, str(tmp_path)], check=True, timeout=60)
    assert not _wal_file(tmp_path).exists()
    with sqlite3.connect(db_path(tmp_path)) as c:
        assert c.execute("SELECT version_num FROM alembic_version").fetchone()


def test_server_shutdown_closes_the_database(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    app.state.scheduler.start = lambda: None  # its thread may still hold a connection
    with TestClient(app) as client:
        assert client.put("/api/settings/disclaimer", json={"accepted": True}).status_code == 200
        assert _wal_file(tmp_path).exists()
    assert not _wal_file(tmp_path).exists()
