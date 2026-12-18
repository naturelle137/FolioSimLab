"""Shares received through a spin-off or stock merger are valued, updated and simulated (#206).

Setup of ``sim_world``: 1000 EUR on 2024-01-01, all into S at 10.00, fee 1.00 per order, so
99.9 S are bought on 01-04. C trades at 4.00. All fixtures are synthetic.
"""

from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.app.server import create_app
from foliosimlab.core.events import DividendPaid, SpinOff
from foliosimlab.core.instruments import Instrument, InstrumentType
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.ports import CorporateAction, CorporateActionKind
from foliosimlab.data.universe import load_universe
from foliosimlab.sim.config import SimConfig
from foliosimlab.sim.engine import Simulator
from foliosimlab.sim.received import announced_instruments
from test_corporate_actions import act, sim_world
from test_sim import NOW, bars

SPIN = CorporateActionKind.SPIN_OFF
MERGER = CorporateActionKind.STOCK_MERGER
EX = date(2024, 2, 5)


def spin_off() -> tuple[date, CorporateAction]:
    return act(SPIN, EX, "0.5", child_instrument_id="C", cost_share=D("0.2"))


def merger() -> tuple[date, CorporateAction]:
    return act(MERGER, EX, "0.5", child_instrument_id="C", fraction_price=D("10"))


def performance(tmp_path: Path) -> dict[str, dict[str, Any]]:
    client = TestClient(create_app(tmp_path))
    body = client.get("/api/portfolios/p/performance").json()
    return {v["day"]: v for v in body["valuations"]}


@pytest.mark.parametrize(
    ("action", "value", "net"),
    [
        # 99.9 S x 10 = 999.00 and 49.95 C x 4 = 199.80 -> 1198.80, two sales -> 1196.80.
        # Gain S 999 - 800 = 199, C 199.80 - 200 = -0.20: within the allowance, no tax.
        (spin_off(), "1198.80", "1196.80"),
        # 99.9 x 0.5 = 49.95 C -> 49 whole, 0.95 x 10 = 9.50 cash, reinvested into S the same
        # day: (9.50 - 1.00) / 10 = 0.85 S. 49 x 4 + 0.85 x 10 = 204.50, two sales -> 202.50.
        (merger(), "204.50", "202.50"),
    ],
    ids=["spin_off", "stock_merger"],
)
def test_net_liquidation_value_includes_received_shares(
    tmp_path: Path, action: tuple[date, CorporateAction], value: str, net: str
) -> None:
    w = sim_world(tmp_path, [action])
    w.sim.advance("p")
    v = performance(tmp_path)
    for day in ("2024-02-05", "2024-03-04"):
        assert (v[day]["value"], v[day]["net_liquidation_value"]) == (value, net)
        assert v[day]["flags"] == []
    # before the action: 999.00 - 1.00 fee
    assert v["2024-01-04"]["net_liquidation_value"] == "998.00"


def test_liquidation_stays_not_modelled_for_a_foreign_currency_child(tmp_path: Path) -> None:
    w = sim_world(tmp_path, [act(SPIN, EX, "0.5", child_instrument_id="U", cost_share=D("0.2"))])
    w.ledger.add_instrument(Instrument("U", InstrumentType.STOCK, "USD"))
    bars(w, "U", {EX: "4.00", date(2024, 3, 4): "4.00"})
    w.sim.advance("p")
    v = performance(tmp_path)["2024-03-04"]
    assert v["net_liquidation_value"] is None
    assert v["flags"] == ["performance.liquidation_not_modelled"]


def test_received_shares_pay_dividends_and_split(tmp_path: Path) -> None:
    w = sim_world(tmp_path, [spin_off()])
    w.store.write_actions(
        [
            CorporateAction("C", date(2024, 3, 4), CorporateActionKind.SPLIT, D("2"), "t", "s"),
            CorporateAction("C", date(2024, 3, 4), CorporateActionKind.DIVIDEND, D("1"), "t", "d"),
        ],
        NOW,
    )
    w.sim.advance("p")
    st = w.ledger.state("p")
    assert st.position("C") == D("99.9")  # 49.95 x 2
    # dividend of 1.00 on the post-split quantity
    paid = [e for e in w.ledger.events("p") if isinstance(e, DividendPaid)]
    assert [(e.instrument_id, e.gross.amount) for e in paid] == [("C", D("99.90"))]


def test_clock_runs_on_received_shares_after_the_old_share_stops(tmp_path: Path) -> None:
    w = sim_world(tmp_path, [merger()])
    bars(w, "C", {date(2024, 1, 15): "4.00", date(2024, 4, 4): "4.00"})
    w.sim.advance("p", date(2024, 2, 5))  # continuing in steps gives the same days
    w.sim.advance("p")
    days = performance(tmp_path)
    assert "2024-04-04" in days
    assert "2024-01-15" not in days  # C bars before it can be received add no clock day


def test_announced_instruments_follows_chains_and_ex_dates(tmp_path: Path) -> None:
    w = sim_world(tmp_path, [spin_off()])
    w.store.write_actions(
        [CorporateAction("C", date(2024, 1, 2), MERGER, D("1"), "t", "m", "E")], NOW
    )
    # E cannot be received before C was
    assert announced_instruments(w.store, ["S"]) == {"C": EX, "E": EX}
    assert announced_instruments(w.store, ["S"], date(2024, 1, 31)) == {}


def test_optimiser_counts_received_shares(tmp_path: Path) -> None:
    from foliosimlab.app.optimise_service import run_optimise

    w = sim_world(tmp_path, [spin_off()])
    days = [date(2024, 3, 5) + timedelta(n) for n in range(70)]
    bars(w, "S", {d: ("10.00" if d.day % 2 else "10.10") for d in days})
    bars(w, "C", {d: ("4.00" if d.day % 3 else "4.10") for d in days})
    w.sim.advance("p")
    out = run_optimise(w.engine, w.store, "p", objective="min_variance", lookback=60)
    assert out["status"] == "ok"
    assert {t["instrument_id"] for t in out["trades"]["items"]} == {"S", "C"}


def test_scheduler_fetches_announced_shares_before_advancing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from test_scheduler import ISIN, at, env

    class WithSpinOff:
        """The action arrives with this very run; the child has no prices yet."""

        def __init__(self, inner: Any, child: str) -> None:
            self.inner, self.child = inner, child

        def capabilities(self) -> Any:
            return self.inner.capabilities()

        def bars(self, iid: str, start: date, end: date) -> Any:
            return self.inner.bars(iid, start, end)

        def corporate_actions(self, iid: str, start: date, end: date) -> Any:
            if iid != ISIN:
                return []
            ex = date(2024, 1, 4)
            return [CorporateAction(ISIN, ex, SPIN, D("1"), "fixture", "a", self.child, D("0.5"))]

    e = env(tmp_path, at(5, 23), portfolios=())
    weights = {"kind": "target_weights", "weights": {ISIN: "1"}}
    e.sim.create("p", "t", SimConfig((ISIN,), date(2024, 1, 2), D("1000"), strategy=weights), NOW)
    master = InstrumentMaster(e.engine)
    child = next(i.id for i in load_universe(e.engine) if i.id != ISIN and i.currency == "EUR")
    assert master.get(child) is not None
    ledger = LedgerService(e.engine)
    ledger.add_instrument(Instrument(child, InstrumentType.STOCK, "EUR"))
    _, fx = e.sched.provider_factory()
    market = WithSpinOff(e.provider, child)
    monkeypatch.setattr(e.sched, "provider_factory", lambda: (market, fx))
    e.sched.tick()
    assert e.store.bar_dates(child)
    assert any(isinstance(x, SpinOff) for x in ledger.events("p"))
    assert ledger.state("p").position(child) > 0
    with e.engine.connect() as c:
        assert c.execute(text("SELECT MAX(unpriced) FROM valuation_snapshot")).scalar_one() == 0


@pytest.mark.parametrize("registered", [True, False])
def test_scratch_runs_apply_the_spin_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, registered: bool
) -> None:
    from foliosimlab.research import walkforward

    w = sim_world(tmp_path, [spin_off()])
    instruments = {i: w.ledger.get_instrument(i) for i in ("S", "C") if registered or i == "S"}
    seen: list[list[str]] = []
    real = Simulator.advance

    def advance(self: Any, pid: str, to: date | None = None) -> Any:
        result = real(self, pid, to)
        seen.append(sorted(self.ledger.state(pid).positions()))
        return result

    monkeypatch.setattr(Simulator, "advance", advance)
    cfg = w.sim.config("p")
    (tmp_path / "scratch").mkdir()
    walkforward._run_portfolio(cfg, date(2024, 3, 4), w.store, instruments, tmp_path / "scratch")
    assert seen == [["C", "S"] if registered else ["S"]]  # unknown child: rejected as before
