"""The per-run market view and the carried-forward performance state (#207).

Both are optimisations: each test compares them with the uncached query or with a
replay from scratch for every day, or counts how often the Parquet files are read.
"""

from copy import deepcopy
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from foliosimlab.app.server import create_app
from foliosimlab.core.events import (
    TAX_BOOKINGS,
    Fee,
    LedgerEvent,
    Sell,
    SpinOff,
    TaxPaid,
    TaxRefund,
)
from foliosimlab.core.instruments import FundType, Instrument, InstrumentType
from foliosimlab.core.money import Money, round_cents
from foliosimlab.data.ports import Bar, CorporateAction, CorporateActionKind
from foliosimlab.data.store import AsOfStatus, MarketStore
from foliosimlab.sim.config import DividendMode, SimConfig
from foliosimlab.sim.engine import MAX_STALENESS_DAYS, fund_prices
from foliosimlab.sim.received import instrument_map
from foliosimlab.tax.engine import TaxEngine, TaxNotModelled
from test_sim import NOW, World, action, bars, world


def write(store: MarketStore, provider: str, fetched: datetime, prices: dict[int, str]) -> None:
    """Bars of instrument X on the given January 2024 days."""
    store.write_bars(
        [
            Bar("X", date(2024, 1, d), D(p), D("0.5"), D(100), provider, f"{provider}:{d}")
            for d, p in prices.items()
        ],
        fetched,
    )


def test_cached_view_answers_like_the_query(tmp_path: Path) -> None:
    store = MarketStore(tmp_path)
    early, late = NOW, NOW + timedelta(days=1)
    # "b" was fetched last and wins shared days, except day 9 where "a" was refetched later.
    # Gap between day 4 and day 16; day 3 only from "a", day 5 only from "b".
    write(store, "a", early, {2: "10", 3: "11", 4: "12", 16: "13"})
    write(store, "b", late, {2: "20", 4: "22", 5: "23", 9: "24", 16: "25"})
    write(store, "a", late + timedelta(days=1), {9: "14"})
    write(store, "c", late, {4: "32"})  # same fetch time as "b"
    store.write_bars([Bar("Y", date(2024, 1, 3), D("99"), None, None, "a", "y")], late)
    store.write_actions(
        [
            CorporateAction("X", date(2024, 1, d), kind, D("2"), p, "s")
            for d, kind, p in [
                (16, CorporateActionKind.SPLIT, "b"),
                (4, CorporateActionKind.DIVIDEND, "b"),
                (4, CorporateActionKind.DIVIDEND, "a"),
            ]
        ],
        late,
    )
    cached = store.cached()
    seen = set()
    for iid in ("X", "Y", "unknown"):
        assert cached.bar_dates(iid) == store.bar_dates(iid)
        for provider in (None, "a", "b", "c", "none"):
            assert cached.bars(iid, provider) == store.bars(iid, provider)
            for offset in range(-3, 30):  # before the first bar, over gaps, past the last bar
                day = date(2024, 1, 1) + timedelta(days=offset)
                for staleness in (0, 5, 30):
                    expected = store.price_as_of(iid, day, staleness, provider)
                    assert cached.price_as_of(iid, day, staleness, provider) == expected
                    seen.add(expected.status)
        for offset in range(0, 20):
            day = date(2024, 1, 1) + timedelta(days=offset)
            assert cached.corporate_actions(iid, day) == store.corporate_actions(iid, day)
    assert seen == set(AsOfStatus)  # the cases above reach every status
    assert cached.price_as_of("X", date(2024, 1, 9)).provider == "a"
    assert cached.price_as_of("X", date(2024, 1, 2)).provider == "b"
    assert cached.price_as_of("X", date(2024, 1, 4)).provider == "c"  # equal fetch times


def test_cached_view_of_an_empty_store(tmp_path: Path) -> None:
    cached = MarketStore(tmp_path).cached()
    assert cached.price_as_of("X", date(2024, 1, 1)).status is AsOfStatus.MISSING
    assert cached.bars("X") == [] and cached.bar_dates("X") == []
    assert cached.corporate_actions("X", date(2024, 1, 1)) == []


def weekdays(start: date, n: int) -> list[date]:
    out: list[date] = []
    while len(out) < n:
        if start.weekday() < 5:
            out.append(start)
        start += timedelta(days=1)
    return out


def fund_and_stock(tmp_path: Path, days: list[date], **config: Any) -> World:
    """Portfolio "p": a fund F and a stock S with savings plan, dividends and a split."""
    w = world(tmp_path)
    w.ledger.add_instrument(Instrument("F", InstrumentType.ETF, "EUR", fund_type=FundType.EQUITY))
    for iid, base in (("S", 20), ("F", 50)):
        bars(w, iid, {d: str(D(base) + D(i % 17) / 10) for i, d in enumerate(days)})
    action(w, "S", days[len(days) // 4], CorporateActionKind.SPLIT, "2")
    action(w, "F", days[len(days) // 3], CorporateActionKind.DIVIDEND, "0.80")
    cfg = SimConfig(
        ("S", "F"), days[0], D("20000"), D("500"), 1,
        dividend_mode=DividendMode.PAYOUT,
        strategy={"kind": "target_weights", "weights": {"S": "0.5", "F": "0.5"}},
        **config,
    )  # fmt: skip
    w.sim.create("p", "t", cfg, NOW)
    return w


class Reads:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.n = 0
        original = MarketStore._read

        def counting(
            store: MarketStore, sql: str, params: list[object]
        ) -> list[tuple[object, ...]]:
            self.n += 1
            return original(store, sql, params)

        monkeypatch.setattr(MarketStore, "_read", counting)

    def take(self) -> int:
        n, self.n = self.n, 0
        return n


def test_store_reads_do_not_grow_with_the_number_of_days(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = Reads(monkeypatch)
    counts = []
    # Both runs cross a year boundary (Vorabpauschale: fund prices and actions).
    for n in (40, 100):
        w = fund_and_stock(tmp_path / str(n), weekdays(date(2023, 12, 1), n))
        reads.take()
        assert w.sim.advance("p").days == n
        advanced = reads.take()
        client = TestClient(create_app(tmp_path / str(n)))
        result = client.get("/api/portfolios/p/performance").json()
        assert len(result["valuations"]) == n
        assert all(v["net_liquidation_value"] is not None for v in result["valuations"])
        counts.append((advanced, reads.take()))
    # Bars and actions once per instrument; performance needs the actions of the fund only.
    assert counts[0] == counts[1] == (4, 4)


def test_next_run_and_request_see_data_written_in_between(tmp_path: Path) -> None:
    days = weekdays(date(2024, 3, 1), 30)
    w = fund_and_stock(tmp_path, days[:20])
    client = TestClient(create_app(tmp_path))
    assert w.sim.advance("p").days == 20
    before = client.get("/api/portfolios/p/performance").json()["valuations"][-1]
    # A corrected close of the last day and ten new days arrive.
    bars(w, "S", {days[19]: "99.00", **{d: "99.00" for d in days[20:]}})
    bars(w, "F", {d: "50.00" for d in days[20:]})
    after = client.get("/api/portfolios/p/performance").json()["valuations"][-1]
    assert after == before  # a simulated day keeps the price it was valued with (#309)
    assert w.sim.advance("p").days == 10  # the same Simulator, a new view
    assert w.sim.pending_days("p") == []
    last = client.get("/api/portfolios/p/performance").json()["valuations"][-1]
    assert last["day"] == days[29].isoformat()
    assert last["market_value"] != before["market_value"]
    assert last["net_liquidation_value"] is not None
    assert "performance.liquidation_price_changed" not in last["flags"]


def replayed(w: World, data_dir: Path, pid: str) -> list[tuple[str | None, list[str]]]:
    """Reference for net liquidation value and flags: ledger and tax replayed for every day."""
    cfg = w.sim.config(pid)
    store = MarketStore(data_dir)
    events = w.ledger.events(pid)
    instruments = instrument_map(w.ledger, cfg.instruments, events)
    with w.engine.connect() as c:
        rows = c.execute(text("SELECT * FROM valuation_snapshot ORDER BY day")).all()
    out: list[tuple[str | None, list[str]]] = []
    for row in rows:
        day = date.fromisoformat(row.day)
        at = datetime.combine(day, time.max, tzinfo=UTC)
        if row.unpriced:
            out.append((None, ["performance.price_missing"]))
            continue
        tax = TaxEngine(pid, instruments, cfg.tax_profile(), fund_prices(store), booked=events)
        try:
            for e in events:
                if e.event_time <= at and not isinstance(e, TAX_BOOKINGS):
                    tax.process(e)
            tax.start_day(day)
            tax = deepcopy(tax)
            costs, stale = D(0), False
            for iid, qty in sorted(w.ledger.state(pid, as_of=at).positions().items()):
                price = store.price_as_of(iid, day, MAX_STALENESS_DAYS)
                if price.close is None:
                    raise ValueError("price")
                stale = stale or price.status is AsOfStatus.STALE
                fee = cfg.fees().fee(round_cents(qty * price.close))
                costs += fee
                sale = Sell(portfolio_id=pid, event_time=at, instrument_id=iid, quantity=qty,
                            price=price.close, currency="EUR")  # fmt: skip
                booked = tax.process(sale)
                if fee > 0:
                    money = Money(fee, "EUR")
                    booked += tax.process(
                        Fee(portfolio_id=pid, event_time=at, amount=money, instrument_id=iid)
                    )
                for t in booked:
                    if isinstance(t, TaxPaid):
                        costs += t.amount.amount
                    elif isinstance(t, TaxRefund):
                        costs -= t.amount.amount
            flags = sorted({f.code for f in tax.flags})
            if stale:
                flags.append("performance.price_stale")
            out.append((str(D(row.total_cents).scaleb(-2) - costs), flags))
        except (TaxNotModelled, ValueError):
            out.append((None, ["performance.liquidation_not_modelled"]))
    return out


@pytest.mark.parametrize("case", ["plain", "spin_off", "untaxable"])
def test_performance_matches_a_replay_for_every_day(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    days = weekdays(date(2023, 10, 2), 150)  # crosses a year change
    w = fund_and_stock(tmp_path, days, church_tax_rate=D("0.09"))
    # F pauses for three weeks: the clock runs on S, F goes stale and then missing.
    path = tmp_path / "market" / "bars" / "t__F.parquet"
    path.unlink()
    bars(w, "F", {d: str(D(80) - D(i) / 20) for i, d in enumerate(days) if not 80 <= i < 95})
    if case != "plain":  # the child is received, not configured
        w.ledger.add_instrument(Instrument("C", InstrumentType.STOCK, "EUR"))
        bars(w, "C", {d: "5.00" for d in days})
        w.store.write_actions(
            [CorporateAction("S", days[110], CorporateActionKind.SPIN_OFF, D("0.5"), "t", "s",
                             "C", D("0.2"))],
            NOW,
        )  # fmt: skip
    assert w.sim.advance("p").days == len(days)
    if case == "untaxable":  # an event the tax engine rejects: every later day includes it
        process = TaxEngine.process

        def reject(engine: TaxEngine, event: LedgerEvent) -> list[LedgerEvent]:
            if isinstance(event, SpinOff):
                raise TaxNotModelled("spin-off")
            return process(engine, event)

        monkeypatch.setattr(TaxEngine, "process", reject)
    result = TestClient(create_app(tmp_path)).get("/api/portfolios/p/performance").json()
    got = [(v["net_liquidation_value"], v["flags"]) for v in result["valuations"]]
    assert got == replayed(w, tmp_path, "p")
    flags = {f for _, day_flags in got for f in day_flags}
    assert {"performance.price_stale", "performance.price_missing"} <= flags
    assert ("performance.liquidation_not_modelled" in flags) is (case == "untaxable")
    assert (got[-1][0] is None) is (case == "untaxable")
    assert got[0][0] is not None
