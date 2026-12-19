"""#246: a counterfactual replay reads the prices each run had, not what arrived since.

Synthetic data; fixture provider, real scheduler, no network. Stock and ETF 50 % each,
10,000 EUR start capital: 50 units each at 100 EUR. From 2024-01-04 the stock is at 10 EUR.
"""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text

from foliosimlab.app.ledger_service import LedgerService, encode_event
from foliosimlab.core.events import Sell
from foliosimlab.core.instruments import Instrument, InstrumentType
from foliosimlab.data.ports import Bar, CorporateAction, CorporateActionKind
from foliosimlab.data.store import MarketStore
from foliosimlab.decisions.records import list_decisions
from foliosimlab.sim.config import DividendMode, SimConfig, WithdrawalPlan
from foliosimlab.sim.counterfactual import Alternative, fork
from test_late_actions import DAYS, ETF, EX, STOCK, Env, Provider
from test_sim import NOW, bars, world


@dataclass
class Prices(Provider):
    """``Provider`` with corrected closes and, unless ``split``, no corporate action."""

    closes: dict[tuple[str, date], str] = field(default_factory=dict)

    def bars(self, instrument_id: str, start: date, end: date) -> list[Bar]:
        out = []
        for d in self._days(instrument_id, start, end):
            close = "10" if instrument_id == STOCK and d >= EX else "100"
            close = self.closes.get((instrument_id, d), close)
            out.append(Bar(instrument_id, d, D(close), D(1), None, "fixture", f"f:{d}"))
        return out

    def corporate_actions(
        self, instrument_id: str, start: date, end: date
    ) -> list[CorporateAction]:
        return super().corporate_actions(instrument_id, start, end) if self.split else []


def env(path: Path, split: bool = False, mode: DividendMode = DividendMode.REINVEST) -> Env:
    e = Env(path, Prices(split))
    cfg = SimConfig(
        (ETF, STOCK), date(2024, 1, 2), D("10000"), dividend_mode=mode,
        strategy={"kind": "target_weights", "weights": {ETF: "0.5", STOCK: "0.5"}},
        withdrawal=WithdrawalPlan.from_dict(
            {"mode": "fixed", "amount": "1000", "start": "2024-01", "day": 4}
        ),
    )  # fmt: skip
    e.sim().create("p", "p", cfg, NOW)
    assert e.update(date(2024, 1, 3)) == "ok"
    return e


def dump(engine: Engine) -> dict[str, Any]:
    with engine.connect() as c:
        snaps = c.execute(text("SELECT * FROM valuation_snapshot ORDER BY day")).all()
    return {
        "events": [(e.sequence, encode_event(e)) for e in LedgerService(engine).events("p")],
        "decisions": list_decisions(engine, "p"),
        "snapshots": [tuple(s) for s in snaps],
    }


def assert_replays(e: Env, forks: list[date] = DAYS[:3]) -> None:
    for day in forks:
        b = fork(e.engine, MarketStore(e.path), "p", day, Alternative("replay"))
        b.sim.advance("p", b.end)
        assert dump(b.engine) == dump(e.engine), day


def sells(e: Env) -> list[tuple[date, str, D]]:
    return [
        (x.event_time.date(), x.instrument_id, x.quantity)
        for x in e.sim().ledger.events("p")
        if isinstance(x, Sell)
    ]


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("failure", ["network", "no_row"])
def test_replay_equals_the_ledger_after_a_late_price(
    tmp_path: Path, failure: str, split: bool
) -> None:
    e = env(tmp_path, split)
    assert isinstance(e.provider, Prices)
    if failure == "network":
        e.provider.network_down = {STOCK}
        assert e.update(EX) == "failed"
    else:
        e.provider.visible_until = {STOCK: date(2024, 1, 3)}
        assert e.update(EX) == "ok"
    e.provider.network_down, e.provider.visible_until = set(), {}
    assert e.update(date(2024, 1, 5)) == "ok"
    assert e.update(date(2024, 1, 8)) == "ok"
    # The carried 100 EUR did not fund the withdrawal on 01-04; it was paid on 01-05.
    assert sells(e) and {d for d, _, _ in sells(e)} == {date(2024, 1, 5)}
    assert_replays(e, DAYS[:4])


@pytest.mark.parametrize("mode", [DividendMode.REINVEST, DividendMode.PAYOUT])
def test_replay_reads_the_prices_of_each_same_day_booking(
    tmp_path: Path, mode: DividendMode
) -> None:
    """Two late dividends without a new day, a corrected close in between (#241, #246)."""
    e = env(tmp_path, mode=mode)
    assert isinstance(e.provider, Prices)
    assert e.update(EX) == "ok"
    for iid, correction in ((STOCK, "8"), (ETF, "90")):
        e.provider.closes[(iid, EX)] = correction
        assert e.update(EX) == "ok"  # fetches the correction; no new day
        MarketStore(tmp_path).write_actions(
            [CorporateAction(iid, EX, CorporateActionKind.DIVIDEND, D("20"), "csv", f"c:{iid}")],
            NOW,
        )
        assert e.sim().advance("p").events > 0
    assert_replays(e, DAYS[:3])
    assert e.update(date(2024, 1, 5)) == "ok"
    assert_replays(e, DAYS[:4])


def test_price_on_time_still_replays(tmp_path: Path) -> None:
    e = env(tmp_path)
    assert e.update(EX) == "ok"
    assert {d for d, _, _ in sells(e)} == {EX}
    assert_replays(e)


def test_day_without_any_price_is_not_added_by_the_replay(tmp_path: Path) -> None:
    e = env(tmp_path)
    e.provider.visible_until = {STOCK: date(2024, 1, 3), ETF: date(2024, 1, 3)}
    assert e.update(EX) == "ok"
    e.provider.visible_until = {STOCK: date(2024, 1, 5), ETF: date(2024, 1, 5)}
    assert e.sim().advance("p").days == 0
    e.provider.visible_until = {}
    assert e.update(date(2024, 1, 8)) == "ok"  # walks 01-04, 01-05 and 01-08 in one run
    assert e.sim().last_day("p") == date(2024, 1, 8)
    assert_replays(e)
    # A price for a day the ledger skipped: simulate 01-04 to 01-08 without it, then deliver.
    other = env(tmp_path / "gap")
    other.provider.visible_until = {STOCK: date(2024, 1, 3), ETF: date(2024, 1, 3)}
    assert other.update(EX) == "ok"
    bar = Bar(ETF, date(2024, 1, 5), D("100"), D(1), None, "fixture", "f")
    MarketStore(other.path).write_bars([bar], NOW)
    assert other.sim().advance("p").days == 1  # 01-05 only
    MarketStore(other.path).write_bars([Bar(ETF, EX, D("100"), D(1), None, "fixture", "f")], NOW)
    assert_replays(other, DAYS[:2])


def test_replay_uses_the_close_each_day_had_before_a_correction(tmp_path: Path) -> None:
    e = env(tmp_path)
    assert isinstance(e.provider, Prices)
    assert e.update(EX) == "ok"
    before = dump(e.engine)
    e.provider.closes = {(STOCK, EX): "20", (ETF, date(2024, 1, 3)): "90"}
    assert e.update(date(2024, 1, 5)) == "ok"
    assert dump(e.engine)["events"] == before["events"]  # history is not rewritten
    assert_replays(e)


def test_alternatives_use_the_same_prices_as_the_replay(tmp_path: Path) -> None:
    e = env(tmp_path)
    e.provider.network_down = {STOCK}
    assert e.update(EX) == "failed"
    e.provider.network_down = set()
    assert e.update(date(2024, 1, 5)) == "ok"
    b = fork(e.engine, MarketStore(e.path), "p", EX, Alternative("hold"))
    b.sim.advance("p", b.end)
    # "Do nothing" still has to pay the withdrawal, and can only do so on 01-05 too.
    days = {x.event_time.date() for x in b.ledger.events("p") if isinstance(x, Sell)}
    assert days == {date(2024, 1, 5)}


def test_price_delivered_after_the_last_run_is_not_replayed(tmp_path: Path) -> None:
    e = env(tmp_path)
    e.provider.network_down = {STOCK}
    assert e.update(EX) == "failed"
    bar = Bar(STOCK, EX, D("10"), D(1), None, "fixture", "f")
    MarketStore(e.path).write_bars([bar], NOW)  # imported, nothing simulated since
    assert_replays(e)


def test_portfolio_simulated_by_an_earlier_version(tmp_path: Path) -> None:
    """No record of what earlier runs read: the replay sees the cache as before."""
    e = env(tmp_path)
    e.provider.network_down = {STOCK}
    assert e.update(EX) == "failed"
    with e.engine.begin() as c:
        c.execute(text("DELETE FROM sim_price_basis"))  # as left by an earlier version
    e.provider.network_down = set()
    assert e.update(date(2024, 1, 5)) == "ok"
    b = fork(e.engine, MarketStore(e.path), "p", EX, Alternative("replay"))
    b.sim.advance("p", b.end)
    days = {x.event_time.date() for x in b.ledger.events("p") if isinstance(x, Sell)}
    assert days == {EX} and {d for d, _, _ in sells(e)} == {date(2024, 1, 5)}


def test_late_year_end_fund_price_then_a_sale(tmp_path: Path) -> None:
    """The next run rebuilds the Vorabpauschale state with the late price; so does the replay."""
    w = world(tmp_path, ())
    w.ledger.add_instrument(Instrument("F", InstrumentType.ETF, "EUR"))
    bars(w, "F", {date(2023, 1, 2): "100", date(2023, 12, 28): "101"})
    bars(w, "F", {date(2024, 1, 2): "130"})
    cfg = SimConfig(
        ("F",), date(2023, 1, 2), D("1000000"),
        strategy={"kind": "target_weights", "weights": {"F": "0.9"}},
        withdrawal=WithdrawalPlan.from_dict(
            {"mode": "fixed", "amount": "500000", "start": "2024-02", "day": 1}
        ),
    )  # fmt: skip
    w.sim.create("p", "p", cfg, NOW)
    w.sim.advance("p")
    bars(w, "F", {date(2023, 12, 29): "130", date(2024, 2, 1): "130"})  # 12-29 is late
    w.sim.advance("p")
    b = fork(w.engine, w.store, "p", date(2023, 1, 2), Alternative("replay"))
    b.sim.advance("p", b.end)
    assert any(isinstance(x, Sell) for x in b.ledger.events("p"))
    assert dump(b.engine) == dump(w.engine)
