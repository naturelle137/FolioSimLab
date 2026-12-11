"""Strategy config versions: immutability, effective dates, determinism, REST."""

import json
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DatabaseError

from foliosimlab.app import db
from foliosimlab.app.db import make_engine
from foliosimlab.app.server import create_app
from foliosimlab.data.instruments import Instrument, InstrumentMaster
from foliosimlab.data.ports import InstrumentType
from foliosimlab.decisions.records import list_decisions
from foliosimlab.sim.versions import add_version, list_versions
from test_sim import NOW, snapshot, three_years

HOLD = {"kind": "hold"}


def test_initial_version_and_immutability(tmp_path: Path) -> None:
    w, pid = three_years(tmp_path)
    (v1,) = list_versions(w.engine, pid)
    assert (v1.version, v1.effective_from, v1.reason) == (1, date(2021, 1, 1), "initial")
    assert v1.strategy == {"kind": "target_weights", "weights": {"S": "1"}}
    with pytest.raises(DatabaseError, match="immutable"), w.engine.begin() as c:
        c.execute(text("UPDATE strategy_config_version SET reason='x'"))
    with pytest.raises(DatabaseError, match="immutable"), w.engine.begin() as c:
        c.execute(text("DELETE FROM strategy_config_version"))


def test_change_applies_from_next_step_and_replay_is_deterministic(tmp_path: Path) -> None:
    a, pa = three_years(tmp_path / "a")
    a.sim.advance(pa, date(2022, 6, 30))
    assert a.sim.last_day(pa) == date(2022, 6, 4)
    guards = list_versions(a.engine, pa)[-1].guardrails
    v2 = add_version(a.engine, pa, date(2022, 6, 5), "stop buying", HOLD, guards, NOW)
    assert v2.version == 2
    a.sim.advance(pa)
    assert a.sim.config(pa).strategy == HOLD  # current config = latest version
    assert a.sim.base_config(pa).strategy["kind"] == "target_weights"

    # Same history in another data dir, whole run in one call: identical events and decisions.
    b, pb = three_years(tmp_path / "b")
    add_version(b.engine, pb, date(2022, 6, 5), "stop buying", HOLD, guards, NOW)
    b.sim.advance(pb)
    ea, da = snapshot(a, pa)
    eb, db = snapshot(b, pb)
    assert ea == eb
    assert [(d.day, d.kind, d.config_version) for d in da] == [
        (d.day, d.kind, d.config_version) for d in db
    ]

    # Savings stop being invested after the change: no buy after 2022-06-04 except dividends.
    st = a.ledger.state(pa)
    assert st.positions()["S"] < D("1221.418")
    assert st.cash["EUR"] > 0  # the 100 EUR instalments stay uninvested under "hold"
    # Decisions carry the version they were made under.
    by_version = {d.config_version for d in da}
    assert by_version == {1, 2}
    assert all(d.config_version == (1 if d.day <= date(2022, 6, 4) else 2) for d in da)
    # Old version rows unchanged by the later change.
    assert list_versions(a.engine, pa)[0].strategy["kind"] == "target_weights"


def test_migration_seeds_version_one_for_existing_portfolios(tmp_path: Path) -> None:
    engine = make_engine(tmp_path)
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(db.__file__).parent / "migrations"))
    cfg.attributes["connection"] = (conn := engine.connect())
    command.upgrade(cfg, "0007")
    conn.execute(
        text(
            "INSERT INTO portfolio VALUES ('old','Alt','EUR','2020-01-01T00:00:00',"
            "'2020-01-01','passive@1',0)"
        )
    )
    conn.execute(
        text("INSERT INTO sim_portfolio VALUES ('old', :c, NULL)"),
        {
            "c": json.dumps(
                {
                    "start_date": "2020-01-01",
                    "strategy": {"kind": "passive", "instrument": "E"},
                    "max_position_weight": "0.5",
                }
            )
        },
    )
    conn.execute(
        text(
            "INSERT INTO decision VALUES "
            "('d','old','2020-01-02',1,'proposal','passive@1',"
            "'executed',NULL,'{}')"
        )
    )
    conn.commit()
    command.upgrade(cfg, "head")
    conn.commit()
    conn.close()
    (v1,) = list_versions(engine, "old")
    assert (v1.version, v1.effective_from, v1.reason) == (1, date(2020, 1, 1), "initial")
    assert v1.strategy == {"kind": "passive", "instrument": "E"}
    assert v1.guardrails["max_position_weight"] == "0.5"
    assert v1.guardrails["min_cash_weight"] is None
    assert [d.config_version for d in list_decisions(engine, "old")] == [1]


def api(tmp_path: Path) -> tuple[TestClient, str]:
    app = create_app(tmp_path)
    master = InstrumentMaster(app.state.engine)
    for iid in ("E", "F"):
        master.upsert(Instrument(iid, iid, "EUR", InstrumentType.ETF))
    client = TestClient(app)
    body = {
        "name": "T",
        "config": {
            "instruments": ["E", "F"],
            "start_date": "2020-01-01",
            "start_capital": "1000",
            "strategy_yaml": "version: 1\nkind: passive\ninstrument: E\n",
            "max_position_weight": "0.5",
        },
    }
    r = client.post("/api/portfolios", json=body)
    assert r.status_code == 201
    return client, r.json()["portfolio_id"]


def test_rest_list_create_diff(tmp_path: Path) -> None:
    client, pid = api(tmp_path)
    url = f"/api/portfolios/{pid}/strategy-versions"
    (v1,) = client.get(url).json()
    assert v1["version"] == 1 and v1["guardrails"]["max_position_weight"] == "0.5"
    r = client.post(
        url,
        json={
            "reason": "umstellen",
            "strategy_yaml": "version: 1\nkind: passive\ninstrument: F\n",
            "guardrails": {"max_position_weight": "0.50", "min_cash_weight": "0.05"},
        },
    )
    assert r.status_code == 201, r.text
    v2 = r.json()
    assert (v2["version"], v2["effective_from"], v2["reason"]) == (2, "2020-01-01", "umstellen")
    assert client.get(url).json()[0] == v1  # version 1 untouched
    changes = client.get(f"{url}/diff", params={"to": 2}).json()
    assert changes == [
        {"section": "strategy", "key": "instrument", "old": "E", "new": "F"},
        {"section": "guardrails", "key": "min_cash_weight", "old": None, "new": "0.05"},
    ]
    assert client.get(f"/api/portfolios/{pid}").json()["config"]["strategy"]["instrument"] == "F"


def test_rest_rejections(tmp_path: Path) -> None:
    client, pid = api(tmp_path)
    url = f"/api/portfolios/{pid}/strategy-versions"
    same = {"reason": "x", "strategy_yaml": "version: 1\nkind: passive\ninstrument: E\n"}
    assert client.post(url, json=same).json()["detail"] == "sim.config_unchanged"
    assert client.post(url, json={**same, "reason": ""}).status_code == 422
    bad = client.post(url, json={"reason": "x", "strategy_yaml": "version: 9\nkind: passive"})
    assert bad.json()["detail"].startswith("sim.invalid_config")
    out = client.post(url, json={"reason": "x", "guardrails": {"max_position_weight": "2"}})
    assert out.json()["detail"].startswith("sim.invalid_config")
    other = client.post(
        url, json={"reason": "x", "strategy_yaml": "version: 1\nkind: passive\ninstrument: Z\n"}
    )
    assert other.json()["detail"] == "sim.instrument_not_in_portfolio:Z"
    assert client.get(f"{url}/diff", params={"to": 1}).status_code == 404
    assert client.get("/api/portfolios/nope/strategy-versions").status_code == 404
    assert len(client.get(url).json()) == 1


def test_effective_date_is_day_after_last_day(tmp_path: Path) -> None:
    w, pid = three_years(tmp_path)
    w.sim.advance(pid, date(2021, 3, 31))
    last = w.sim.last_day(pid)
    assert last is not None
    v = add_version(
        w.engine,
        pid,
        last + timedelta(days=1),
        "r",
        HOLD,
        list_versions(w.engine, pid)[0].guardrails,
        NOW,
    )
    assert v.effective_from == date(2021, 3, 5)
