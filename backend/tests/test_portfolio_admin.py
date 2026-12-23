"""Portfolio type, rename, archive and delete (#359)."""

import json
import sqlite3
import time
import zipfile
from datetime import UTC, date, datetime
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text

from foliosimlab.app import db
from foliosimlab.app.db import make_engine
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.app.notifications import (
    NotificationSettings,
    load_settings,
    save_settings,
)
from foliosimlab.app.scheduler import Scheduler
from foliosimlab.app.server import create_app
from foliosimlab.data.instruments import Instrument, InstrumentMaster
from foliosimlab.data.ports import Bar
from foliosimlab.data.ports import InstrumentType as DataType
from foliosimlab.data.store import MarketStore

NOW = datetime(2024, 1, 1, tzinfo=UTC)
START = date(2021, 3, 1)
DAYS = [date(2021, 3, 1), date(2021, 3, 2), date(2021, 3, 3)]


class Fx:
    def __init__(self, path: Path) -> None:
        self.app = create_app(path)
        self.client = TestClient(self.app)
        self.engine = self.app.state.engine
        InstrumentMaster(self.engine).upsert(
            Instrument("AAA", "Synthetic AAA", "EUR", DataType.EQUITY, "DE000SYNTH01", None)
        )
        MarketStore(path).write_bars(
            [Bar("AAA", d, D("30"), D(1), None, "t", f"t:{d}") for d in DAYS], NOW
        )

    def create(self, name: str = "Depot", opening: bool = False, **extra: Any) -> str:
        config: dict[str, Any] = {"start_date": START.isoformat(), "start_capital": "1000"}
        if opening:
            config["start_capital"] = "0"
            config["opening_positions"] = [
                {"isin": "DE000SYNTH01", "quantity": "10", "avg_cost": "20"}
            ]
        else:
            config["instruments"] = ["AAA"]
        r = self.client.post("/api/portfolios", json={"name": name, "config": config, **extra})
        assert r.status_code == 201, r.text
        return str(r.json()["portfolio_id"])

    def run(self, pid: str) -> None:
        job = self.client.post(f"/api/portfolios/{pid}/advance", json={"to": None}).json()
        while job["state"] == "running":
            time.sleep(0.01)
            job = self.client.get(f"/api/jobs/{job['job_id']}").json()
        assert job["state"] == "done", job

    def count(self, table: str, pid: str, col: str = "portfolio_id") -> int:
        with self.engine.connect() as c:
            return int(
                c.execute(text(f"SELECT count(*) FROM {table} WHERE {col}=:p"), {"p": pid}).scalar()  # noqa: S608
            )

    def triggers(self) -> list[tuple[str, str]]:
        with self.engine.connect() as c:
            return sorted(
                (r[0], r[1])
                for r in c.execute(text("SELECT name, sql FROM sqlite_master WHERE type='trigger'"))
            )


@pytest.fixture
def fx(tmp_path: Path) -> Fx:
    return Fx(tmp_path)


def test_type_defaults_to_real_for_a_takeover_and_can_be_chosen(fx: Fx) -> None:
    taken = fx.create("Echt", opening=True)
    sim = fx.create("Sim")
    forced = fx.create("Doch Sim", opening=True, kind="simulation")
    as_real = fx.create("Doch echt", kind="real")
    kinds = {p["name"]: p["kind"] for p in fx.client.get("/api/portfolios").json()}
    assert kinds == {
        "Echt": "real",
        "Sim": "simulation",
        "Doch Sim": "simulation",
        "Doch echt": "real",
    }
    assert fx.client.get(f"/api/portfolios/{taken}/summary").json()["kind"] == "real"
    assert fx.client.get(f"/api/portfolios/{sim}/summary").json()["kind"] == "simulation"
    assert forced != as_real
    r = fx.client.post("/api/portfolios", json={"name": "x", "kind": "other", "config": {}})
    assert r.status_code == 422


def test_patch_renames_changes_type_archives_and_restores(fx: Fx) -> None:
    pid = fx.create("Alt")
    other = fx.create("Bleibt")
    r = fx.client.patch(f"/api/portfolios/{pid}", json={"name": "  Neu  ", "kind": "real"})
    assert r.status_code == 200, r.text
    assert (r.json()["name"], r.json()["kind"], r.json()["archived"]) == ("Neu", "real", False)
    assert LedgerService(fx.engine).get_portfolio(pid).name == "Neu"

    r = fx.client.patch(f"/api/portfolios/{pid}", json={"archived": True})
    assert (r.json()["archived"], r.json()["name"]) == (True, "Neu")  # other fields untouched
    active = [p["portfolio_id"] for p in fx.client.get("/api/portfolios").json()]
    archived = [p["portfolio_id"] for p in fx.client.get("/api/portfolios?archived=true").json()]
    assert (active, archived) == ([other], [pid])
    assert fx.client.get(f"/api/portfolios/{pid}").status_code == 200  # still reachable

    r = fx.client.patch(f"/api/portfolios/{pid}", json={"archived": False})
    assert r.json()["archived"] is False
    assert {p["portfolio_id"] for p in fx.client.get("/api/portfolios").json()} == {pid, other}


def test_patch_rejects_blank_names_bad_types_and_unknown_ids(fx: Fx) -> None:
    pid = fx.create()
    for body in ({"name": "   "}, {"name": ""}, {"kind": "broker"}):
        assert fx.client.patch(f"/api/portfolios/{pid}", json=body).status_code == 422, body
    assert fx.client.patch("/api/portfolios/nope", json={"name": "x"}).status_code == 404
    assert fx.client.get(f"/api/portfolios/{pid}").json()["name"] == "Depot"


def test_archived_portfolio_is_not_advanced_nor_reported(fx: Fx) -> None:
    keep, gone = fx.create("A"), fx.create("B")
    fx.client.patch(f"/api/portfolios/{gone}", json={"archived": True})
    assert fx.client.post(f"/api/portfolios/{gone}/advance", json={}).status_code == 409
    sched = Scheduler(fx.engine, fx.app.state.data_dir, fx.app.state.provider_factory,
                      fx.app.state.update_progress)  # fmt: skip
    assert sched._portfolio_ids() == [keep]
    from foliosimlab.app.notifications import depot_names, summaries_for

    assert depot_names(fx.engine) == {keep: "A"}
    assert [s.portfolio_id for s in summaries_for(fx.engine, fx.app.state.data_dir)] == [keep]
    fx.client.patch(f"/api/portfolios/{gone}", json={"archived": False})
    assert sorted(sched._portfolio_ids()) == sorted([keep, gone])


def test_delete_removes_everything_after_a_backup_and_keeps_triggers(fx: Fx) -> None:
    doomed, kept = fx.create("Weg", opening=True), fx.create("Bleibt")
    fx.run(doomed)
    fx.run(kept)
    before = fx.triggers()
    events = fx.count("ledger_event", doomed)
    assert events > 0 and fx.count("decision", doomed) > 0
    assert fx.count("strategy_config_version", doomed) == 1
    kept_events = fx.count("ledger_event", kept)
    save_settings(fx.engine, NotificationSettings(depots=[doomed, kept]))

    r = fx.client.delete(f"/api/portfolios/{doomed}")
    assert r.status_code == 200, r.text
    backup = fx.app.state.data_dir / "backups" / r.json()["backup"]
    assert backup.is_file() and "before-delete" in backup.name

    for table, col in [
        ("ledger_event", "portfolio_id"), ("ledger_cash", "portfolio_id"),
        ("ledger_lot", "portfolio_id"), ("ledger_realised", "portfolio_id"),
        ("decision", "portfolio_id"), ("valuation_snapshot", "portfolio_id"),
        ("strategy_config_version", "portfolio_id"), ("savings_plan_version", "portfolio_id"),
        ("sim_price_basis", "portfolio_id"), ("sim_portfolio", "portfolio_id"),
        ("portfolio", "id"),
    ]:  # fmt: skip
        assert fx.count(table, doomed, col) == 0, table
    assert fx.triggers() == before  # immutability protection is back
    with fx.engine.begin() as c, pytest.raises(Exception, match="immutable"):
        c.execute(text("DELETE FROM ledger_event"))
    assert fx.count("ledger_event", kept) == kept_events
    assert [p["portfolio_id"] for p in fx.client.get("/api/portfolios").json()] == [kept]
    assert fx.client.get(f"/api/portfolios/{doomed}").status_code == 404
    assert fx.client.delete(f"/api/portfolios/{doomed}").status_code == 404
    assert load_settings(fx.engine).depots == [kept]

    # the backup still holds the deleted portfolio, so the delete can be undone by a restore
    with zipfile.ZipFile(backup) as z, z.open("foliosimlab.sqlite") as f:
        copy = fx.app.state.data_dir / "copy.sqlite"
        copy.write_bytes(f.read())
    with sqlite3.connect(copy) as con:
        n = con.execute("SELECT count(*) FROM ledger_event WHERE portfolio_id=?", (doomed,))
        assert n.fetchone() == (events,)


def test_failed_delete_leaves_data_and_triggers(fx: Fx, monkeypatch: pytest.MonkeyPatch) -> None:
    pid = fx.create("Bleibt")
    fx.run(pid)
    before, events = fx.triggers(), fx.count("ledger_event", pid)
    from foliosimlab.app import portfolio_admin

    original = portfolio_admin._BY_PORTFOLIO
    monkeypatch.setattr(portfolio_admin, "_BY_PORTFOLIO", (*original[:-1], "no_such_table"))
    with pytest.raises(Exception, match="no_such_table"):
        portfolio_admin.delete(fx.engine, pid)
    assert fx.triggers() == before
    assert fx.count("ledger_event", pid) == events
    assert fx.count("portfolio", pid, "id") == 1


def test_delete_refuses_while_a_job_runs(fx: Fx) -> None:
    from foliosimlab.api.portfolios import _Job

    pid = fx.create()
    jobs = fx.app.state.jobs
    jobs.by_id["j"] = _Job("j", pid)
    assert fx.client.delete(f"/api/portfolios/{pid}").status_code == 409
    assert fx.count("portfolio", pid, "id") == 1
    jobs.by_id["j"].state = "done"
    assert fx.client.delete(f"/api/portfolios/{pid}").status_code == 200


def test_migration_marks_portfolios_with_opening_positions_as_real(tmp_path: Path) -> None:
    engine = make_engine(tmp_path)
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(db.__file__).parent / "migrations"))
    cfg.attributes["connection"] = (conn := engine.connect())
    command.upgrade(cfg, "0020")
    for pid, opening in (("taken", [{"isin": "X"}]), ("plain", []), ("legacy", None)):
        conn.execute(
            text(
                "INSERT INTO portfolio VALUES (:p,:p,'EUR','2020-01-01T00:00:00','2020-01-01',"
                "'passive@1',0)"
            ),
            {"p": pid},
        )
        body = {"start_date": "2020-01-01"}
        if opening is not None:
            body["opening_positions"] = opening  # type: ignore[assignment]
        conn.execute(
            text("INSERT INTO sim_portfolio VALUES (:p, :c, NULL)"),
            {"p": pid, "c": json.dumps(body)},
        )
    conn.commit()
    command.upgrade(cfg, "head")
    conn.commit()
    rows: dict[str, str] = {
        r[0]: r[1] for r in conn.execute(text("SELECT id, kind FROM portfolio"))
    }
    archived = conn.execute(text("SELECT sum(archived) FROM portfolio")).scalar()
    conn.close()
    assert rows == {"taken": "real", "plain": "simulation", "legacy": "simulation"}
    assert archived == 0
