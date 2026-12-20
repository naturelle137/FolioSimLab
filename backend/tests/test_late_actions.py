"""#241: actions that arrive after their ex-date was simulated are booked once, visibly.

Synthetic data; fixture provider, no network.
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal as D
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from foliosimlab.app.ledger_service import LedgerService, encode_event
from foliosimlab.app.scheduler import Scheduler
from foliosimlab.app.server import create_app
from foliosimlab.core.events import (
    CashMerger,
    Delisting,
    DividendPaid,
    LedgerEvent,
    SpinOff,
    Split,
)
from foliosimlab.core.instruments import Instrument, InstrumentType
from foliosimlab.data.ports import (
    Bar,
    CorporateAction,
    CorporateActionKind,
    FxRate,
    InstrumentRef,
    ProviderCapabilities,
    ProviderError,
)
from foliosimlab.data.store import MarketStore
from foliosimlab.decisions.explain import build_fact_sheet
from foliosimlab.decisions.records import DecisionRecord, list_decisions
from foliosimlab.sim.config import DividendMode, SimConfig, WithdrawalPlan
from foliosimlab.sim.counterfactual import Alternative, fork
from foliosimlab.sim.engine import Simulator
from foliosimlab.tax.engine import LATE_DISTRIBUTION, TaxEngine
from test_sim import NOW, World, action, bars, world

SPLIT, DIV = CorporateActionKind.SPLIT, CorporateActionKind.DIVIDEND
STOCK, ETF = "DE0007164600", "IE00B4L5Y983"  # both in the starter universe (EUR)
CAPS = ProviderCapabilities("fixture", False, True, False, False, "test")
DAYS = [date(2024, 1, d) for d in (2, 3, 4, 5, 8)]
EX = date(2024, 1, 4)


@dataclass
class Provider:
    """Stock at 100 (10 after a split), ETF at 100; failures are switched per instrument."""

    split: bool
    last: date = EX
    network_down: set[str] = field(default_factory=set)
    visible_until: dict[str, date] = field(default_factory=dict)  # "no row yet"

    def capabilities(self) -> ProviderCapabilities:
        return CAPS

    def instruments(self) -> list[InstrumentRef]:
        return []

    def _days(self, iid: str, start: date, end: date) -> list[date]:
        if iid in self.network_down:
            raise ProviderError("data.provider.network", "offline")
        last = min(self.last, self.visible_until.get(iid, date.max), end)
        return [d for d in DAYS if start <= d <= last]

    def bars(self, instrument_id: str, start: date, end: date) -> list[Bar]:
        price = {d: D("100") for d in DAYS}
        if self.split and instrument_id == STOCK:
            price |= {d: D("10") for d in DAYS if d >= EX}
        return [
            Bar(instrument_id, d, price[d], D(1), None, "fixture", f"f:{d}")
            for d in self._days(instrument_id, start, end)
        ]

    def corporate_actions(
        self, instrument_id: str, start: date, end: date
    ) -> list[CorporateAction]:
        if instrument_id != STOCK or EX not in self._days(instrument_id, start, end):
            return []
        kind, value = (SPLIT, "10") if self.split else (DIV, "5")
        return [CorporateAction(STOCK, EX, kind, D(value), "fixture", "f:a")]


class NoFx:
    def capabilities(self) -> ProviderCapabilities:
        return CAPS

    def rates(self, base: str, quote: str, start: date, end: date) -> list[FxRate]:
        raise AssertionError("EUR-only")


@dataclass
class Env:
    path: Path
    provider: Provider

    def __post_init__(self) -> None:
        app = create_app(self.path)
        self.engine, self.progress = app.state.engine, app.state.update_progress
        ledger = LedgerService(self.engine)
        ledger.add_instrument(Instrument(STOCK, InstrumentType.STOCK, "EUR"))
        ledger.add_instrument(Instrument(ETF, InstrumentType.ETF, "EUR"))

    def create(self, mode: DividendMode) -> None:
        cfg = SimConfig(
            (ETF, STOCK), date(2024, 1, 2), D("10000"), dividend_mode=mode,
            strategy={"kind": "target_weights", "weights": {ETF: "0.5", STOCK: "0.5"}},
        )  # fmt: skip
        self.sim().create("p", "p", cfg, NOW)

    def sim(self) -> Simulator:
        return Simulator(LedgerService(self.engine), MarketStore(self.path), self.engine)

    def update(self, day: date) -> str:
        """One real scheduler run on the evening of ``day`` (a new scheduler: app restart)."""
        self.provider.last = day
        now = datetime(day.year, day.month, day.day, 20)
        sched = Scheduler(
            self.engine, self.path, lambda: (self.provider, NoFx()), self.progress, lambda: now
        )
        assert sched.run("manual") is not None
        return str(sched.runs()[0]["status"])

    def result(self) -> tuple[D, dict[str, D]]:
        with self.engine.connect() as c:
            total = c.execute(
                text("SELECT total_cents FROM valuation_snapshot ORDER BY day DESC LIMIT 1")
            ).scalar_one()
        return D(total) / 100, self.sim().ledger.state("p").positions()

    def booked(self) -> list[LedgerEvent]:
        return [
            e for e in self.sim().ledger.events("p") if isinstance(e, Split | DividendPaid)
        ]  # fmt: skip


def run(
    path: Path, split: bool, failure: str | None, mode: DividendMode = DividendMode.PAYOUT
) -> Env:
    e = Env(path, Provider(split))
    e.create(mode)
    assert e.update(date(2024, 1, 3)) == "ok"
    if failure == "network":
        e.provider.network_down = {STOCK}
        assert e.update(EX) == "failed"
    elif failure == "no_row":
        e.provider.visible_until = {STOCK: date(2024, 1, 3)}
        assert e.update(EX) == "ok"
    else:
        assert e.update(EX) == "ok"
    assert e.sim().last_day("p") == EX  # one instrument must not stop the portfolio
    e.provider.network_down, e.provider.visible_until = set(), {}
    assert e.update(date(2024, 1, 5)) == "ok"
    return e


@pytest.mark.parametrize("failure", ["network", "no_row"])
@pytest.mark.parametrize(
    "split, mode",
    [(True, DividendMode.PAYOUT), (False, DividendMode.PAYOUT), (False, DividendMode.REINVEST)],
)
def test_late_action_equals_the_undisturbed_run(
    tmp_path: Path, failure: str, split: bool, mode: DividendMode
) -> None:
    good = run(tmp_path / "good", split, None, mode)
    late = run(tmp_path / "late", split, failure, mode)
    assert late.result() == good.result()
    assert len(good.booked()) == len(late.booked()) == 1
    assert late.booked()[0].event_time.date() == date(2024, 1, 5)
    if split:  # 4999 EUR at 100 EUR: 49.99 shares become 499.9
        assert late.result()[1][STOCK] == D("499.9")
    else:
        paid = late.booked()[0]
        assert isinstance(paid, DividendPaid) and paid.gross.amount == D("249.95")
    (record,) = [d for d in list_decisions(late.engine, "p") if d.kind in ("split", "dividend")]
    assert record.day == date(2024, 1, 5) and record.outcome == "executed"
    assert record.payload["ex_date"] == "2024-01-04" and record.payload["booking"] == "late"


@pytest.mark.parametrize("split", [True, False])
def test_late_action_is_booked_exactly_once(tmp_path: Path, split: bool) -> None:
    e = run(tmp_path, split, "network")
    before = e.booked()
    e.update(date(2024, 1, 8))  # restarted app, further update
    kind, value = (SPLIT, "10") if split else (DIV, "5")
    # A second provider reporting the same action, sorting before the first one.
    MarketStore(tmp_path).write_actions(
        [CorporateAction(STOCK, EX, kind, D(value), "aaa", "a")], NOW
    )
    e.update(date(2024, 1, 8))
    assert e.sim().advance("p").days == 0
    assert e.booked() == before and len(before) == 1


def test_late_booking_ledger_rebuilds_replays_and_reports(tmp_path: Path) -> None:
    for split, name in ((True, "split"), (False, "div")):
        e = run(tmp_path / name, split, "network")
        e.update(date(2024, 1, 8))
        sim = e.sim()
        events, state = sim.ledger.events("p"), sim.ledger.state("p").to_dict()
        sim.ledger.rebuild("p")
        assert sim.ledger.state("p").to_dict() == state
        for fork_day in (date(2024, 1, 2), date(2024, 1, 5)):
            branch = fork(e.engine, MarketStore(e.path), "p", fork_day, Alternative("replay"))
            branch.sim.advance("p", branch.end)
            assert branch.ledger.events("p") == events
        perf = TestClient(create_app(e.path)).get("/api/portfolios/p/performance").json()
        last = perf["valuations"][-1]
        assert D(last["value"]) == e.result()[0] and last["net_liquidation_value"] is not None


def old_portfolio(e: Env) -> None:
    """A database as written before #241: no cut-over stored with the portfolio."""
    with e.engine.begin() as c:
        c.execute(text("UPDATE sim_portfolio SET config=json_remove(config,'$.late_actions_from')"))


@pytest.mark.parametrize("split", [True, False])
def test_upgrade_books_no_surprise(tmp_path: Path, split: bool) -> None:
    e = Env(tmp_path, Provider(split))
    e.create(DividendMode.PAYOUT)
    e.update(date(2024, 1, 3))
    e.provider.network_down = {STOCK}
    e.update(EX)  # the old version simulated the ex-date without the action
    old_portfolio(e)
    e.provider.network_down = set()
    e.update(date(2024, 1, 5))
    e.update(date(2024, 1, 8))
    assert e.booked() == []
    assert e.sim().late_actions_from("p") == date(2024, 1, 5)
    # A replay across the missed ex-date does not book it either.
    branch = fork(e.engine, MarketStore(tmp_path), "p", date(2024, 1, 2), Alternative("replay"))
    branch.sim.advance("p", branch.end)
    assert branch.ledger.events("p") == e.sim().ledger.events("p")


# -- entitlement: trades between the ex-date and the booking --------------------------

WEEKS = [date(2024, 1, 2), date(2024, 2, 1), date(2024, 2, 2), date(2024, 2, 5)]


BUY = {"kind": "target_weights", "weights": {"S": "1"}}


def saver(tmp_path: Path, **config: object) -> World:
    """1000 EUR at 100 (10 shares less fee), then 100 EUR more on 2024-02-01."""
    w = world(tmp_path, ("S",))
    bars(w, "S", {d: "100" if d == WEEKS[0] else "10" for d in WEEKS})
    values: dict[str, object] = {
        "savings_amount": D("100"),
        "savings_day": 1,
        "strategy": BUY,
    } | config
    w.sim.create("p", "p", SimConfig(("S",), WEEKS[0], D("1000"), **values), NOW)  # type: ignore[arg-type]
    return w


def late(w: World, kind: CorporateActionKind, value: str, ex: date = date(2024, 1, 15)) -> None:
    w.sim.advance("p", WEEKS[1])
    action(w, "S", ex, kind, value)
    w.sim.advance("p", WEEKS[2])


def records(w: World, *kinds: str) -> list[DecisionRecord]:
    return [d for d in list_decisions(w.engine, "p") if d.kind in kinds]


def lots(w: World) -> list[D]:
    return [x.quantity for x in w.ledger.state("p").lots]


def test_late_split_leaves_later_purchases_alone(tmp_path: Path) -> None:
    w = saver(tmp_path)
    late(w, SPLIT, "10")
    first, second, *_ = lots(w)
    assert first > 90 and second == D(10)  # 100 EUR at the post-split price of 10
    (split,) = [e for e in w.ledger.events("p") if isinstance(e, Split)]
    assert split.acquired_before == date(2024, 1, 15)
    assert encode_event(split)["acquired_before"] == "2024-01-15"


def test_on_time_events_carry_no_late_fields(tmp_path: Path) -> None:
    w = saver(tmp_path)
    action(w, "S", date(2024, 1, 15), SPLIT, "10")
    action(w, "S", date(2024, 2, 1), DIV, "1")
    w.sim.advance("p")
    for e in w.ledger.events("p"):
        assert not {"acquired_before", "per_unit"} & set(encode_event(e))
    assert records(w, "split") == []


def test_late_dividend_pays_the_units_held_before_the_ex_date(tmp_path: Path) -> None:
    w = saver(tmp_path)
    w.sim.advance("p", WEEKS[0])
    held = w.ledger.state("p").position("S")
    late(w, DIV, "2")  # the purchase of 02-01 does not count
    (paid,) = [e for e in w.ledger.events("p") if isinstance(e, DividendPaid)]
    assert paid.gross.amount == (held * 2).quantize(D("0.01"))
    assert paid.per_unit == D(2) and paid.acquired_before == date(2024, 1, 15)


def test_late_dividend_before_a_booked_split(tmp_path: Path) -> None:
    w = saver(tmp_path)
    action(w, "S", date(2024, 1, 25), SPLIT, "10")  # on time
    late(w, DIV, "2")
    (paid,) = [e for e in w.ledger.events("p") if isinstance(e, DividendPaid)]
    assert paid.gross.amount < D("20.00")  # about 10 shares then, not about 100
    assert paid.per_unit is not None and abs(paid.per_unit - D("0.2")) < D("0.001")


@pytest.mark.parametrize("dividend_ex", [date(2024, 1, 15), date(2024, 1, 22)])
def test_late_split_and_dividend_arriving_together(tmp_path: Path, dividend_ex: date) -> None:
    w = saver(tmp_path)
    w.sim.advance("p", WEEKS[0])
    held = w.ledger.state("p").position("S")
    w.sim.advance("p", WEEKS[1])
    action(w, "S", date(2024, 1, 15), SPLIT, "10")
    action(w, "S", dividend_ex, DIV, "0.2")
    w.sim.advance("p", WEEKS[2])
    (paid,) = [e for e in w.ledger.events("p") if isinstance(e, DividendPaid)]
    assert paid.gross.amount == (held * 10 * D("0.2")).quantize(D("0.01"))
    assert paid.per_unit == D("0.2")


def test_late_dividend_is_paid_for_shares_sold_since(tmp_path: Path) -> None:
    w = saver(tmp_path, savings_amount=D(0), withdrawal=WithdrawalPlan(D("50"), 1, "2024-02"))
    w.sim.advance("p", WEEKS[0])
    held = w.ledger.state("p").position("S")
    late(w, DIV, "2")
    assert w.ledger.state("p").position("S") < held  # sold for the withdrawal
    (paid,) = [e for e in w.ledger.events("p") if isinstance(e, DividendPaid)]
    assert paid.gross.amount == (held * 2).quantize(D("0.01"))


def test_late_split_after_a_sale_is_rejected_once(tmp_path: Path) -> None:
    w = saver(tmp_path, savings_amount=D(0), withdrawal=WithdrawalPlan(D("50"), 1, "2024-02"))
    late(w, SPLIT, "10")
    w.sim.advance("p")
    (record,) = records(w, "split")
    assert (record.outcome, record.reason_key) == ("rejected", "late_split_position_changed")
    assert not [e for e in w.ledger.events("p") if isinstance(e, Split)]


@pytest.mark.parametrize("kind", [SPLIT, DIV])
def test_not_held_before_the_ex_date_books_nothing(
    tmp_path: Path, kind: CorporateActionKind
) -> None:
    w = saver(tmp_path)
    late(w, kind, "10", ex=WEEKS[0])  # the first purchase is on the ex-date itself
    w.sim.advance("p")
    assert not [e for e in w.ledger.events("p") if isinstance(e, Split | DividendPaid)]
    assert records(w, "split", "dividend") == []


def test_late_split_is_explained_in_both_languages(tmp_path: Path) -> None:
    w = saver(tmp_path)
    late(w, SPLIT, "10")
    (record,) = records(w, "split")
    events = [e for e in w.ledger.events("p") if e.decision_id == record.id]
    for lang, words in (("de", ("Aktiensplit", "Ex-Tag")), ("en", ("Stock split", "Ex-date"))):
        sheet = str(build_fact_sheet(record, events, {"S"}, lang))
        assert all(x in sheet for x in words), sheet


# -- other kinds --------------------------------------------------------------


def child(w: World) -> None:
    w.ledger.add_instrument(Instrument("C", InstrumentType.STOCK, "EUR"))
    bars(w, "C", {d: "5" for d in WEEKS})


def test_late_spin_off_skips_later_purchases(tmp_path: Path) -> None:
    w = saver(tmp_path)
    child(w)
    w.sim.advance("p", WEEKS[1])
    before = lots(w)
    w.store.write_actions(
        [CorporateAction("S", date(2024, 1, 15), CorporateActionKind.SPIN_OFF, D(1), "csv", "r",
                         "C", D("0.25"))], NOW,
    )  # fmt: skip
    w.sim.advance("p", WEEKS[2])
    assert w.ledger.state("p").position("C") == before[0]
    (spin,) = [e for e in w.ledger.events("p") if isinstance(e, SpinOff)]
    assert spin.acquired_before == date(2024, 1, 15)


@pytest.mark.parametrize("kind", [CorporateActionKind.DELISTING, CorporateActionKind.CASH_MERGER])
def test_late_closing_action(tmp_path: Path, kind: CorporateActionKind) -> None:
    w = saver(tmp_path / "held", savings_amount=D(0))
    late(w, kind, "7")
    w.sim.advance("p")
    # The proceeds are reinvested by the strategy afterwards, so check the closing booking.
    (closed,) = [e for e in w.ledger.events("p") if type(e) in (Delisting, CashMerger)]
    assert closed.event_time.date() == WEEKS[2]
    (record,) = records(w, kind.value)
    assert record.outcome == "executed" and record.payload["booking"] == "late"
    bought = saver(tmp_path / "bought")  # bought again after the ex-date
    late(bought, kind, "7")
    (record,) = records(bought, kind.value)
    assert record.reason_key == "late_action_position_changed"
    assert bought.ledger.state("p").position("S") > 0


def test_late_stock_merger_of_a_share_that_stopped_trading(tmp_path: Path) -> None:
    w = world(tmp_path, ("S",))
    bars(w, "S", {WEEKS[0]: "100", WEEKS[1]: "100"})
    w.sim.create("p", "p", SimConfig(("S",), WEEKS[0], D("1000"), strategy=BUY), NOW)
    child(w)
    w.sim.advance("p")
    held = w.ledger.state("p").position("S")
    w.store.write_actions(
        [CorporateAction("S", date(2024, 1, 15), CorporateActionKind.STOCK_MERGER, D(2), "csv",
                         "r", "C", None, D(0), D("5"))], NOW,
    )  # fmt: skip
    assert w.sim.pending_days("p") == [WEEKS[2], WEEKS[3]]  # only the new share still trades
    w.sim.advance("p")
    positions = w.ledger.state("p").positions()
    assert set(positions) == {"C"} and positions["C"] == (held * 2).to_integral_value("ROUND_FLOOR")


# -- shares received from another instrument after the ex-date ------------------------

RECEIVED_EX = date(2024, 1, 22)


def receiver(w: World, kind: CorporateActionKind, ex: date = RECEIVED_EX) -> None:
    """``T`` hands out shares of ``S``: by a merger into ``S`` or by spinning ``S`` off."""
    merger = kind is CorporateActionKind.STOCK_MERGER
    w.store.write_actions(
        [CorporateAction("T", ex, kind, D(1), "csv", "t", "S",
                         None if merger else D("0.25"), D(0), D("10") if merger else None)], NOW,
    )  # fmt: skip


def two_shares(tmp_path: Path) -> World:
    w = world(tmp_path, ("S", "T"))
    for iid in ("S", "T"):
        bars(w, iid, {d: "100" if d == WEEKS[0] else "10" for d in WEEKS})
    cfg = SimConfig(
        ("S", "T"), WEEKS[0], D("2000"),
        strategy={"kind": "target_weights", "weights": {"S": "0.5", "T": "0.5"}},
    )  # fmt: skip
    w.sim.create("p", "p", cfg, NOW)
    return w


@pytest.mark.parametrize(
    "receipt", [CorporateActionKind.STOCK_MERGER, CorporateActionKind.SPIN_OFF]
)
@pytest.mark.parametrize(
    "kind", [SPLIT, CorporateActionKind.SPIN_OFF, CorporateActionKind.DELISTING]
)
def test_late_action_after_shares_were_received_is_rejected(
    tmp_path: Path, receipt: CorporateActionKind, kind: CorporateActionKind
) -> None:
    w = two_shares(tmp_path)
    child(w)
    receiver(w, receipt)
    w.sim.advance("p", WEEKS[1])
    before = w.ledger.state("p").positions()
    spin = kind is CorporateActionKind.SPIN_OFF
    w.store.write_actions(
        [CorporateAction("S", date(2024, 1, 15), kind, D("10") if kind is SPLIT else D(1), "csv",
                         "r", "C" if spin else None, D("0.25") if spin else None)], NOW,
    )  # fmt: skip
    w.sim.advance("p", WEEKS[2])
    (record,) = [d for d in records(w, kind.value) if d.payload["instrument_id"] == "S"]
    reason = "late_split" if kind is SPLIT else "late_action"
    assert (record.outcome, record.reason_key) == ("rejected", f"{reason}_position_changed")
    assert w.ledger.state("p").positions() == before


def test_late_split_takes_shares_received_before_the_ex_date(tmp_path: Path) -> None:
    w = two_shares(tmp_path)
    receiver(w, CorporateActionKind.STOCK_MERGER, date(2024, 1, 10))
    w.sim.advance("p", WEEKS[1])
    held = w.ledger.state("p").position("S")
    action(w, "S", date(2024, 1, 15), SPLIT, "10")
    w.sim.advance("p", WEEKS[2])
    assert w.ledger.state("p").position("S") == held * 10


# -- tax ----------------------------------------------------------------------


@pytest.mark.parametrize("ex_year, flagged", [(2024, False), (2023, True)])
def test_late_fund_distribution_counts_for_lots_held_before(
    tmp_path: Path, ex_year: int, flagged: bool
) -> None:
    w = world(tmp_path, ())
    w.ledger.add_instrument(Instrument("F", InstrumentType.ETF, "EUR"))
    day = date(ex_year, 12, 1) if flagged else date(2024, 1, 2)
    days = [day, date(2023, 12, 29), date(2024, 2, 1), date(2024, 2, 2)]
    bars(w, "F", {d: "100" for d in days if d >= day})
    cfg = SimConfig(
        ("F",), day, D("1000"), D("100"), 1, dividend_mode=DividendMode.PAYOUT,
        strategy={"kind": "target_weights", "weights": {"F": "1"}},
    )  # fmt: skip
    w.sim.create("p", "p", cfg, NOW)
    w.sim.advance("p", date(2024, 2, 1))
    action(w, "F", date(ex_year, 12, 15) if flagged else date(2024, 1, 15), DIV, "1")
    w.sim.advance("p")
    tax = TaxEngine("p", {"F": w.ledger.get_instrument("F")})
    tax.run(
        [
            e
            for e in w.ledger.events("p")
            if type(e).__name__ not in ("TaxPaid", "TaxRefund", "Vorabpauschale")
        ]
    )
    ex = date(ex_year, 12, 15) if flagged else date(2024, 1, 15)
    # Start capital and instalment are separate lots (#242).
    before = [x.lot_id for x in w.ledger.state("p").lots if x.acquired_at.date() < ex]
    assert before and tax._dist == dict.fromkeys(before, D(1))
    assert bool(tax.flags_with(LATE_DISTRIBUTION)) is flagged


@pytest.mark.parametrize("merger_ex, entitled", [(date(2024, 1, 22), 1), (date(2024, 1, 10), 2)])
def test_late_fund_distribution_and_merged_lots(
    tmp_path: Path, merger_ex: date, entitled: int
) -> None:
    w = world(tmp_path, ())
    for iid in ("F", "G"):
        w.ledger.add_instrument(Instrument(iid, InstrumentType.ETF, "EUR"))
        bars(w, iid, {d: "100" for d in WEEKS})
    cfg = SimConfig(
        ("F", "G"), WEEKS[0], D("1000"), dividend_mode=DividendMode.PAYOUT,
        strategy={"kind": "target_weights", "weights": {"F": "0.5", "G": "0.5"}},
    )  # fmt: skip
    w.sim.create("p", "p", cfg, NOW)
    w.store.write_actions(
        [CorporateAction("G", merger_ex, CorporateActionKind.STOCK_MERGER, D(1), "csv", "g",
                         "F", None, D(0), D("100"))], NOW,
    )  # fmt: skip
    w.sim.advance("p", WEEKS[1])
    action(w, "F", date(2024, 1, 15), DIV, "1")
    w.sim.advance("p", WEEKS[2])
    tax = TaxEngine("p", {i: w.ledger.get_instrument(i) for i in ("F", "G")})
    tax.run(
        [
            e
            for e in w.ledger.events("p")
            if type(e).__name__ not in ("TaxPaid", "TaxRefund", "Vorabpauschale")
        ]
    )
    lots_f = [x.lot_id for x in w.ledger.state("p").lots if x.instrument_id == "F"]
    assert len(lots_f) == 2
    assert tax._dist == dict.fromkeys(lots_f[:entitled], D(1))


def test_events_stored_without_the_new_fields_still_load(tmp_path: Path) -> None:
    w = saver(tmp_path)
    action(w, "S", date(2024, 1, 15), SPLIT, "10")
    w.sim.advance("p")
    with w.engine.connect() as c:
        payload = c.execute(
            text("SELECT payload FROM ledger_event WHERE type='Split'")
        ).scalar_one()
    assert "acquired_before" not in payload
    (split,) = [e for e in w.ledger.events("p") if isinstance(e, Split)]
    assert split.acquired_before is None


def retried_same_day(path: Path, split: bool, failure: str | None) -> Env:
    """The successful update brings no new trading day: it repeats the failed one's day."""
    e = Env(path, Provider(split))
    e.create(DividendMode.REINVEST)
    assert e.update(date(2024, 1, 3)) == "ok"
    if failure == "network":
        e.provider.network_down = {STOCK}
    elif failure == "no_row":
        e.provider.visible_until = {STOCK: date(2024, 1, 3)}
    e.update(EX)
    e.provider.network_down, e.provider.visible_until = set(), {}
    assert e.update(EX) == "ok"
    return e


def holdings(e: Env) -> list[tuple[str, str, str]]:
    rows = TestClient(create_app(e.path)).get("/api/portfolios/p/holdings").json()
    return [(r["instrument_id"], r["quantity"], r["value"]) for r in rows]


@pytest.mark.parametrize("failure", ["network", "no_row"])
@pytest.mark.parametrize("split", [True, False])
def test_late_action_without_a_new_day_is_booked_at_once(
    tmp_path: Path, failure: str, split: bool
) -> None:
    good = retried_same_day(tmp_path / "good", split, None)
    late = retried_same_day(tmp_path / "late", split, failure)
    assert late.result() == good.result()
    assert holdings(late) == holdings(good)
    (paid,) = late.booked()
    assert paid.event_time.date() == EX
    (record,) = [d for d in list_decisions(late.engine, "p") if d.kind in ("split", "dividend")]
    assert record.day == EX and record.payload["booking"] == "late"
    # once: a further run on the same day, a restart and the next day add nothing
    before = late.booked()
    late.update(EX)
    assert late.sim().advance("p").events == 0
    late.update(date(2024, 1, 5))
    assert late.booked() == before

    events = late.sim().ledger.events("p")
    for fork_day in (date(2024, 1, 2), EX, date(2024, 1, 5)):
        branch = fork(late.engine, MarketStore(late.path), "p", fork_day, Alternative("replay"))
        branch.sim.advance("p", branch.end)
        assert branch.ledger.events("p") == events, fork_day
    perf = TestClient(create_app(late.path)).get("/api/portfolios/p/performance").json()
    assert D(perf["valuations"][-1]["value"]) == late.result()[0]


@pytest.mark.parametrize(
    "kind, outcome", [(SPLIT, "executed"), (CorporateActionKind.SPIN_OFF, "rejected")]
)
def test_action_imported_without_a_new_day(
    tmp_path: Path, kind: CorporateActionKind, outcome: str
) -> None:
    """A later import (no update): booked by the next ``advance``; a rejection moves nothing."""
    e = Env(tmp_path, Provider(split=False, visible_until={STOCK: date(2024, 1, 3)}))
    e.create(DividendMode.PAYOUT)
    e.update(date(2024, 1, 3))
    e.update(EX)
    before = e.result()
    # A spin-off without child instrument and cost share is incomplete and gets refused.
    MarketStore(tmp_path).write_actions(
        [CorporateAction(STOCK, EX, kind, D("10"), "csv", "c")], NOW
    )
    assert e.sim().advance("p").days == 0
    (record,) = [d for d in list_decisions(e.engine, "p") if d.kind == kind.value]
    assert (record.day, record.outcome) == (EX, outcome)
    assert (e.result() == before) is (outcome == "rejected")
    records = len(list_decisions(e.engine, "p"))
    assert e.sim().advance("p").events == 0
    assert len(list_decisions(e.engine, "p")) == records
    assert len({d.id for d in list_decisions(e.engine, "p")}) == records


@pytest.mark.parametrize("mode", [DividendMode.REINVEST, DividendMode.PAYOUT])
@pytest.mark.parametrize("order", [(STOCK, ETF), (ETF, STOCK)])
def test_replay_keeps_the_order_of_late_bookings_of_one_day(
    tmp_path: Path, order: tuple[str, str], mode: DividendMode
) -> None:
    """Two imports, two runs, no new day: the tax allowance goes to the first dividend."""
    e = Env(tmp_path, Provider(split=False))
    e.provider.corporate_actions = lambda *_: []  # type: ignore[method-assign]
    e.create(mode)
    e.update(date(2024, 1, 3))
    e.update(EX)
    for iid in order:
        MarketStore(tmp_path).write_actions(
            [CorporateAction(iid, EX, DIV, D("20"), "csv", f"c:{iid}")], NOW
        )
        assert e.sim().advance("p").events > 0
    events = e.sim().ledger.events("p")
    records = list_decisions(e.engine, "p")
    assert [x.instrument_id for x in events if isinstance(x, DividendPaid)] == list(order)
    for fork_day in (date(2024, 1, 2), EX):
        branch = fork(e.engine, MarketStore(e.path), "p", fork_day, Alternative("replay"))
        branch.sim.advance("p", branch.end)
        assert branch.ledger.events("p") == events, fork_day
        assert list_decisions(branch.engine, "p") == records, fork_day
    # a replay of the replay's records keeps the batches too
    again = fork(branch.engine, MarketStore(e.path), "p", EX, Alternative("replay"))
    again.sim.advance("p", again.end)
    assert again.ledger.events("p") == events


def test_replay_with_sales_between_ex_date_and_a_late_split(tmp_path: Path) -> None:
    """Prices on time, only the action late: a withdrawal that sells in between replays alike."""
    e = Env(tmp_path, Provider(split=True))
    announced = e.provider.corporate_actions
    e.provider.corporate_actions = lambda *_: []  # type: ignore[method-assign]
    cfg = SimConfig(
        (ETF, STOCK), date(2024, 1, 2), D("10000"),
        withdrawal=WithdrawalPlan(D("1000"), 4, "2024-01"),
        strategy={"kind": "target_weights", "weights": {ETF: "0.5", STOCK: "0.5"}},
    )  # fmt: skip
    e.sim().create("p", "p", cfg, NOW)
    e.update(date(2024, 1, 3))
    e.update(EX)
    e.provider.corporate_actions = announced  # type: ignore[method-assign]
    e.update(date(2024, 1, 5))
    events = e.sim().ledger.events("p")
    branch = fork(e.engine, MarketStore(e.path), "p", date(2024, 1, 2), Alternative("replay"))
    branch.sim.advance("p", branch.end)
    assert branch.ledger.events("p") == events
