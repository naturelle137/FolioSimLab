"""A spin-off or stock merger registers the new instrument from the instrument master (#211).

Setup of ``sim_world``: 1000 EUR on 2024-01-01, all into S at 10.00, fee 1.00 per order, so
99.9 S are bought on 01-04. All fixtures are synthetic.
"""

import json
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from foliosimlab.app.cli import _load_instruments
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.app.server import create_app
from foliosimlab.core.instruments import FundType, InstrumentType
from foliosimlab.core.ledger import LedgerError, LedgerState
from foliosimlab.data.instruments import Instrument, InstrumentMaster
from foliosimlab.data.ports import CorporateAction, CorporateActionKind, FundTaxType
from foliosimlab.data.ports import InstrumentType as DataType
from foliosimlab.data.store import MarketStore
from foliosimlab.decisions.records import list_decisions
from foliosimlab.sim.config import SimConfig
from foliosimlab.sim.counterfactual import Alternative, fork
from test_comparison import by_id, report
from test_comparison import setup as comparison_setup
from test_corporate_actions import act
from test_sim import NOW, World, bars, world

SPIN = CorporateActionKind.SPIN_OFF
MERGER = CorporateActionKind.STOCK_MERGER
EX = date(2024, 2, 5)
DAYS = (date(2024, 1, 4), EX, date(2024, 3, 4))


def setup(
    tmp_path: Path,
    action: tuple[date, CorporateAction],
    master: Instrument | None = None,
    strategy: dict[str, Any] | None = None,
) -> World:
    w = world(tmp_path)  # only S is in the ledger
    if master is not None:
        InstrumentMaster(w.engine).upsert(master)
    bars(w, "S", dict.fromkeys(DAYS, "10.00"))
    bars(w, "N", dict.fromkeys(DAYS, "4.00"))
    w.store.write_actions([action[1]], NOW)
    spec = strategy or {"kind": "target_weights", "weights": {"S": "1"}}
    w.sim.create("p", "t", SimConfig(("S",), date(2024, 1, 1), D("1000"), strategy=spec), NOW)
    return w


def new(currency: str = "EUR", type_: DataType = DataType.EQUITY, **kw: Any) -> Instrument:
    return Instrument("N", "New", currency, type_, **kw)


def spin_off() -> tuple[date, CorporateAction]:
    return act(SPIN, EX, "0.5", child_instrument_id="N", cost_share=D("0.2"))


def merger(**kw: Any) -> tuple[date, CorporateAction]:
    kw.setdefault("fraction_price", D("10"))
    return act(MERGER, EX, "0.5", child_instrument_id="N", **kw)


def outcomes(w: World) -> list[tuple[str, str | None]]:
    return [
        (d.outcome, d.reason_key)
        for d in list_decisions(w.engine, "p")
        if d.kind in ("spin_off", "stock_merger")
    ]


@pytest.mark.parametrize(
    ("action", "positions"),
    [
        (spin_off(), {"S": D("99.9"), "N": D("49.95")}),  # 99.9 x 0.5 new shares, S stays
        # 49.95 N -> 49 whole; 0.95 x 10 = 9.50 cash, reinvested: (9.50 - 1.00) / 10 = 0.85 S
        (merger(), {"N": D("49"), "S": D("0.85")}),
    ],
    ids=["spin_off", "stock_merger"],
)
def test_instrument_known_to_the_master_is_registered_when_handed_out(
    tmp_path: Path, action: tuple[date, CorporateAction], positions: dict[str, D]
) -> None:
    w = setup(tmp_path, action, new(isin="DE0000000001", dividend_country="DE"))
    w.sim.advance("p", date(2024, 2, 4))
    with pytest.raises(LedgerError):  # not before the action hands it out
        w.ledger.get_instrument("N")
    w.sim.advance("p")
    assert outcomes(w) == [("executed", None)]
    assert w.ledger.state("p").positions() == positions
    n = w.ledger.get_instrument("N")
    assert (n.type, n.currency, n.isin, n.dividend_country) == (
        InstrumentType.STOCK, "EUR", "DE0000000001", "DE",
    )  # fmt: skip
    events = w.ledger.events("p")
    assert LedgerState.replay("p", events).to_dict() == w.ledger.state("p").to_dict()
    assert w.sim.advance("p").days == 0  # continuation rebuilds the tax state


def test_fund_tax_type_is_carried_over(tmp_path: Path) -> None:
    fund = new(type_=DataType.ETF, fund_tax_type=FundTaxType.EQUITY_FUND)
    w = setup(tmp_path, spin_off(), fund)
    w.sim.advance("p")
    n = w.ledger.get_instrument("N")
    assert (n.type, n.fund_type) == (InstrumentType.ETF, FundType.EQUITY)


@pytest.mark.parametrize("action", [spin_off(), merger()], ids=["spin_off", "stock_merger"])
@pytest.mark.parametrize(
    ("master", "reason"),
    [
        (None, None),  # unknown: the reason depends on the action
        (new(type_=DataType.BOND), "instrument_type_not_modelled"),
        (new("USD"), "currency_not_modelled"),
    ],
    ids=["unknown", "bond", "usd"],
)
def test_instrument_that_cannot_be_held_is_rejected_and_not_registered(
    tmp_path: Path,
    action: tuple[date, CorporateAction],
    master: Instrument | None,
    reason: str | None,
) -> None:
    unknown = "child_instrument_unknown" if action[1].kind is SPIN else "new_instrument_unknown"
    w = setup(tmp_path, action, master)
    w.sim.advance("p")
    assert outcomes(w) == [("rejected", reason or unknown)]
    assert w.ledger.state("p").positions() == {"S": D("99.9")}
    with pytest.raises(LedgerError):
        w.ledger.get_instrument("N")


def test_rejected_merger_registers_nothing(tmp_path: Path) -> None:
    w = setup(tmp_path, merger(fraction_price=None), new())  # fractions have no price
    w.sim.advance("p")
    assert outcomes(w) == [("rejected", "stock_merger_data_incomplete")]
    with pytest.raises(LedgerError):
        w.ledger.get_instrument("N")


def test_portfolio_created_through_the_api_receives_the_child(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path))
    engine = client.app.state.engine  # type: ignore[attr-defined]
    master = InstrumentMaster(engine)
    master.upsert(Instrument("S", "Parent", "EUR", DataType.EQUITY))
    master.upsert(new())
    w = World(None, LedgerService(engine), MarketStore(tmp_path), engine)  # type: ignore[arg-type]
    bars(w, "S", dict.fromkeys(DAYS, "10.00"))
    bars(w, "N", dict.fromkeys(DAYS, "4.00"))
    w.store.write_actions([spin_off()[1]], NOW)
    config = {
        "instruments": ["S"], "start_date": "2024-01-01", "start_capital": "1000",
        "strategy_yaml": "version: 1\nkind: target_weights\nweights: {S: '1'}\n",
    }  # fmt: skip
    res = client.post("/api/portfolios", json={"name": "t", "config": config})
    assert res.status_code == 201, res.text
    pid = res.json()["portfolio_id"]
    assert client.post(f"/api/portfolios/{pid}/advance", json={}).status_code == 202
    for thread in _sim_threads():
        thread.join(timeout=30)
    assert "N" in w.ledger.state(pid).positions()


def _sim_threads() -> list[Any]:
    import threading

    return [t for t in threading.enumerate() if t.name.startswith("sim-")]


def test_counterfactual_takes_the_instrument_from_the_real_master(tmp_path: Path) -> None:
    w = setup(tmp_path, spin_off(), new(), strategy={"kind": "hold"})  # original never holds S
    w.sim.advance("p")
    assert outcomes(w) == []
    invest = {"kind": "target_weights", "weights": {"S": "1"}}
    branch = fork(w.engine, w.store, "p", date(2024, 1, 1), Alternative("strategy", invest))
    branch.sim.advance("p", branch.end)
    assert "N" in branch.ledger.state("p").positions()
    with pytest.raises(LedgerError):  # the real ledger stays untouched
        w.ledger.get_instrument("N")


def test_benchmark_run_takes_the_instrument_from_the_real_master(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w, registry = comparison_setup(tmp_path, monkeypatch)
    plain = by_id(report(w, registry, ["passive"]))["syn-s@1"]["final_value"]
    InstrumentMaster(w.engine).upsert(new())
    bars(w, "N", dict.fromkeys((date(2021, 3, 1), date(2021, 4, 1), date(2021, 5, 3)), "4.00"))
    w.store.write_actions(
        [CorporateAction("S", date(2021, 4, 1), SPIN, D("0.5"), "t", "t:spin",
                         child_instrument_id="N", cost_share=D("0.2"))], NOW)  # fmt: skip
    entry = by_id(report(w, registry, ["passive"]))["syn-s@1"]
    assert D(entry["final_value"]) > D(plain)  # holds the received N on top of its S


@pytest.mark.parametrize("lang", ["de", "en"])
def test_decision_list_has_labels_for_corporate_actions(lang: str) -> None:
    path = Path(__file__).parents[2] / "frontend" / "src" / "locales" / f"{lang}.json"
    ui = json.loads(path.read_text(encoding="utf-8"))["portfolio"]
    assert {k.value for k in (SPIN, MERGER)} | {"cash_merger", "delisting"} <= set(ui["kinds"])
    assert {
        "spin_off_data_incomplete", "child_instrument_unknown", "stock_merger_data_incomplete",
        "new_instrument_unknown", "instrument_type_not_modelled", "currency_not_modelled",
    } <= set(ui["reasons"])  # fmt: skip


@pytest.mark.parametrize("currency", ["EUR", "USD"])
def test_research_runs_preload_only_instruments_that_can_be_held(
    tmp_path: Path, currency: str
) -> None:
    w = world(tmp_path)
    master = InstrumentMaster(w.engine)
    master.upsert(Instrument("S", "Parent", "EUR", DataType.EQUITY))
    master.upsert(new(currency))
    found = _load_instruments(w.engine, ["S"], ["N"])
    assert set(found) == ({"S", "N"} if currency == "EUR" else {"S"})
