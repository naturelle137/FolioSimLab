"""Foreign-currency instruments: rejected at creation, old portfolios unchanged (#193)."""

from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from foliosimlab.app.ledger_service import LedgerService, encode_event
from foliosimlab.app.server import create_app
from foliosimlab.core.instruments import Instrument, InstrumentType
from foliosimlab.data.instruments import Instrument as MasterInstrument
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.ports import Bar
from foliosimlab.data.ports import InstrumentType as DataType
from foliosimlab.data.store import MarketStore
from foliosimlab.decisions.records import list_decisions
from foliosimlab.sim.config import SimConfig
from foliosimlab.sim.engine import Simulator
from test_sim import NOW

CURRENCIES = {"EUR1": "EUR", "USD1": "USD", "CHF1": "CHF"}


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    app = create_app(tmp_path)
    for iid, cur in CURRENCIES.items():
        InstrumentMaster(app.state.engine).upsert(MasterInstrument(iid, iid, cur, DataType.EQUITY))
    return TestClient(app)


def body(*ids: str) -> dict[str, object]:
    return {
        "name": "T",
        "config": {
            "instruments": list(ids),
            "start_date": "2020-01-01",
            "start_capital": "1000",
            "strategy": {"kind": "passive", "instrument": ids[0]},
        },
    }


def test_status_carries_currency_and_flag(client: TestClient) -> None:
    rows = client.get("/api/data/status").json()["instruments"]
    assert {r["instrument_id"]: (r["currency"], r["simulatable"]) for r in rows} == {
        "EUR1": ("EUR", True),
        "USD1": ("USD", False),
        "CHF1": ("CHF", False),
    }


@pytest.mark.parametrize("url", ["/api/portfolios", "/api/backtests"])
@pytest.mark.parametrize("foreign", ["USD1", "CHF1"])
@pytest.mark.parametrize("satellite", [False, True])
def test_creation_rejects_foreign_currency(
    client: TestClient, url: str, foreign: str, satellite: bool
) -> None:
    ids = ("EUR1", foreign) if satellite else (foreign, "EUR1")
    r = client.post(url, json=body(*ids))
    assert (r.status_code, r.json()["detail"]) == (422, f"sim.currency_not_modelled:{foreign}")
    assert client.get("/api/portfolios").json() == []
    ledger = LedgerService(client.app.state.engine)  # type: ignore[attr-defined]
    with pytest.raises(ValueError):
        ledger.get_instrument("EUR1")  # nothing written before the rejection


@pytest.mark.parametrize("url", ["/api/portfolios", "/api/backtests"])
@pytest.mark.parametrize(
    "strategy",
    [
        {"kind": "passive", "instrument": "USD1"},
        {"kind": "target_weights", "weights": {"EUR1": "0.5", "USD1": "0.5"}},
        {"kind": "core_satellite", "core": "USD1", "satellites": [], "core_weight": "1"},
        {"kind": "core_satellite", "core": "EUR1", "satellites": ["USD1"], "core_weight": "0.8"},
        {"kind": "hybrid", "core": "EUR1", "universe": ["USD1"], "core_weight": "0.8"},
    ],
)
def test_creation_rejects_foreign_currency_named_only_by_strategy(
    client: TestClient, url: str, strategy: dict[str, object]
) -> None:
    request = {
        "name": "T",
        "config": {
            "instruments": ["EUR1"],
            "start_date": "2020-01-01",
            "start_capital": "1000",
            "strategy": strategy,
        },
    }
    r = client.post(url, json=request)
    assert (r.status_code, r.json()["detail"]) == (422, "sim.currency_not_modelled:USD1")
    assert client.get("/api/portfolios").json() == []


def test_stored_foreign_portfolio_opens_continues_and_replays(
    client: TestClient, tmp_path: Path
) -> None:
    """As created before #193: directly through the simulator, past the API check."""
    engine = client.app.state.engine  # type: ignore[attr-defined]
    store, ledger = MarketStore(tmp_path), LedgerService(engine)
    for iid in ("EUR1", "USD1"):
        ledger.add_instrument(Instrument(iid, InstrumentType.STOCK, CURRENCIES[iid]))
        store.write_bars(
            [Bar(iid, date(2021, m, 4), D("10"), None, None, "t", f"t:{m}") for m in range(1, 5)],
            NOW,
        )
    config = SimConfig(
        ("EUR1", "USD1"), date(2021, 1, 1), D("1000"), D("100"), 1,
        strategy={"kind": "target_weights", "weights": {"EUR1": "0.5", "USD1": "0.5"}},
    )  # fmt: skip
    sim = Simulator(ledger, store, engine)
    for pid in ("chunked", "once"):
        sim.create(pid, pid, config, NOW)
    sim.advance("chunked", date(2021, 2, 28))
    sim.advance("chunked")
    sim.advance("once")

    def journal(pid: str) -> list[object]:
        return [(type(e).__name__, e.event_time, encode_event(e)) for e in ledger.events(pid)]

    assert journal("chunked") == journal("once")
    assert any(
        d.reason_key and "currency_not_modelled" in d.reason_key
        for d in list_decisions(engine, "once")
    )
    assert not any(getattr(e, "instrument_id", None) == "USD1" for e in ledger.events("once"))

    opened = client.get("/api/portfolios/once")
    assert opened.status_code == 200
    assert opened.json()["not_simulatable"] == [
        {"instrument_id": "USD1", "name": "USD1", "currency": "USD"}
    ]
    assert opened.json()["config"]["instruments"] == ["EUR1", "USD1"]
    assert client.get("/api/portfolios/once/holdings").status_code == 200
