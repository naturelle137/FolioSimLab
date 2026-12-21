"""Read model of one simulated depot: value, change, unrealised gain, movers, next savings plan.

``depot_summary(..., day)`` is an ``as_of`` query: it reads the ledger events up to ``day`` and
the closes on or before ``day`` and nothing later. All money is ``Decimal`` rounded half-even to
cents (``round_cents``); percentages are fractions (``0.0123`` = 1.23 %), rounded to 4 places.

Valuation of a real depot uses the last known close however old (never an invented price); every
instrument whose close is older than ``day`` is listed in ``stale`` with the date and age. An
instrument without any close at all makes the value ``None`` and is listed in ``unpriced``.

Definitions:

* *change* vs the previous trading day = value(day) - value(previous day) - net external flows
  booked in between (savings instalments, withdrawals and taken-over positions are not a gain);
  percentage relative to the previous value.
* *since start* = value(day) - net external flows since the start (a taken-over position counts
  at its value on the take-over day); percentage relative to those flows.
* *unrealised gain* = market value of the positions - FIFO cost basis of the open lots.
* *mover impact* of an instrument = value(day) - value(previous day) - what was bought +
  what was sold + taken over in between + net dividends received (EUR; fees ignored).
  The three largest by absolute impact are listed.
* *next savings plan*: the earliest future instalment of the plans in force (date as scheduled;
  a closed exchange moves the booking to the next trading day), or the pause with its end.

The previous trading day is the previous stored valuation day of the portfolio.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

from sqlalchemy import Engine, text

from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.core.events import Buy, DividendPaid, LedgerEvent, Sell, TransferIn
from foliosimlab.core.ledger import LedgerState
from foliosimlab.core.money import round_cents
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.store import AsOfStatus, MarketStore
from foliosimlab.sim.clock import savings_due_date
from foliosimlab.sim.config import SavingsPlan, SimConfig
from foliosimlab.sim.engine import net_flows
from foliosimlab.sim.opening import Splits, booked_splits, price_at
from foliosimlab.sim.versions import list_plan_versions, plan_version_for

_ANY_AGE = 36500  # the last known close however old (a real depot is only valued, not traded)
_PCT = Decimal("0.0001")
_SEARCH_MONTHS = 36


def _pct(part: Decimal, base: Decimal) -> Decimal | None:
    return None if base == 0 else (part / base).quantize(_PCT, ROUND_HALF_EVEN)


@dataclass
class Mover:
    instrument_id: str
    name: str
    impact: Decimal  # EUR
    pct: Decimal | None  # impact relative to the instrument's value the day before


@dataclass
class StalePrice:
    instrument_id: str
    name: str
    bar_date: date
    age_days: int


@dataclass
class NextSavings:
    status: str  # "scheduled" | "paused" | "none"
    date: date | None = None  # scheduled: due date
    amount: Decimal | None = None  # scheduled: sum of the instalments due that day
    paused_until: str | None = None  # paused: first month paying again (YYYY-MM); None: open


@dataclass
class DepotSummary:
    portfolio_id: str
    name: str
    day: date | None  # last simulated day
    previous_day: date | None
    value: Decimal | None
    previous_value: Decimal | None = None
    change: Decimal | None = None
    change_pct: Decimal | None = None
    invested: Decimal | None = None  # net external flows since the start
    since_start: Decimal | None = None
    since_start_pct: Decimal | None = None
    cost_basis: Decimal | None = None
    unrealised: Decimal | None = None
    unrealised_pct: Decimal | None = None
    movers: list[Mover] = field(default_factory=list)
    stale: list[StalePrice] = field(default_factory=list)
    unpriced: list[str] = field(default_factory=list)
    next_savings: NextSavings = field(default_factory=lambda: NextSavings("none"))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _snapshot_days(engine: Engine, portfolio_id: str, day: date) -> list[date]:
    with engine.connect() as c:
        rows = c.execute(
            text("SELECT day FROM valuation_snapshot WHERE portfolio_id=:p AND day<=:d "
                 "ORDER BY day DESC LIMIT 2"),
            {"p": portfolio_id, "d": day.isoformat()},
        )  # fmt: skip
        return [date.fromisoformat(r[0]) for r in rows]


class _Valuation:
    """Positions and closes of one day."""

    def __init__(self, state: LedgerState, base: str) -> None:
        self.state, self.base = state, base
        self.values: dict[str, Decimal] = {}
        self.ages: dict[str, tuple[date, int]] = {}
        self.unpriced: list[str] = []

    @property
    def cash(self) -> Decimal:
        return self.state.cash.get(self.base, Decimal(0))

    @property
    def total(self) -> Decimal | None:
        if self.unpriced:
            return None
        return self.cash + sum(self.values.values(), Decimal(0))


def _value(
    store: MarketStore, cfg: SimConfig, events: list[LedgerEvent], state: LedgerState,
    base: str, day: date,
) -> _Valuation:  # fmt: skip
    val = _Valuation(state, base)
    positions = state.positions()
    unbooked = Splits(store, cfg).uncounted(positions, booked_splits(events, day))
    for iid, qty in sorted(positions.items()):
        r = price_at(store, cfg, iid, day, _ANY_AGE, unbooked=unbooked)
        if r.status is AsOfStatus.MISSING or r.close is None:
            val.unpriced.append(iid)
            continue
        val.values[iid] = round_cents(qty * r.close)
        if r.bar_date is not None and r.bar_date < day and r.provider != "manual":
            val.ages[iid] = (r.bar_date, (day - r.bar_date).days)
    return val


def _state(engine: Engine, ledger: LedgerService, pid: str, events: list[LedgerEvent],
           day: date) -> LedgerState:  # fmt: skip
    negative = ledger.get_portfolio(pid).allow_negative_cash
    return LedgerState.replay(pid, [e for e in events if e.event_time.date() <= day], negative)


def next_savings(cfg: SimConfig, plans: tuple[SavingsPlan, ...] | None, day: date) -> NextSavings:
    """The next instalment after ``day`` (see module docstring)."""
    if plans is None:  # the creation config's single amount
        if cfg.savings_amount <= 0:
            return NextSavings("none")
        plans = (SavingsPlan("1", "-", cfg.savings_amount, cfg.savings_day, "0001-01"),)
    best: dict[date, Decimal] = {}
    paused: list[str | None] = []
    for p in plans:
        y, m = day.year, day.month
        for _ in range(_SEARCH_MONTHS):
            month = f"{y:04d}-{m:02d}"
            if p.end is not None and month > p.end:
                break
            due = savings_due_date(y, m, p.day)
            if due > day and month >= p.start:
                if p.pays_in(y, m):
                    best[due] = best.get(due, Decimal(0)) + p.amount
                    break
                if p.pause_start is not None and month >= p.pause_start:
                    if p.pause_end is None:
                        paused.append(None)
                        break
                    ny, nm = int(p.pause_end[:4]), int(p.pause_end[5:])
                    ny, nm = (ny + 1, 1) if nm == 12 else (ny, nm + 1)
                    resume = f"{ny:04d}-{nm:02d}"
                    if p.end is None or resume <= p.end:
                        paused.append(resume)
                    break
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    if best:
        due = min(best)
        return NextSavings("scheduled", due, best[due])
    if paused:
        known = [p for p in paused if p is not None]
        return NextSavings("paused", paused_until=None if None in paused else min(known))
    return NextSavings("none")


def depot_summary(
    engine: Engine, store: MarketStore, simulator: Any, portfolio_id: str, day: date | None = None
) -> DepotSummary:
    """Summary as of ``day`` (default: the portfolio's last simulated day).

    ``simulator``: a :class:`~foliosimlab.sim.engine.Simulator` (config and last day).
    """
    ledger = LedgerService(engine)
    cfg: SimConfig = simulator.config(portfolio_id)
    name = ledger.get_portfolio(portfolio_id).name
    day = day or simulator.last_day(portfolio_id)
    if day is None:
        return DepotSummary(portfolio_id, name, None, None, None)
    days = _snapshot_days(engine, portfolio_id, day)
    day = days[0] if days else day
    prev_day = days[1] if len(days) > 1 else None
    store = store.cached() if hasattr(store, "cached") else store
    events = ledger.events(portfolio_id)
    master = InstrumentMaster(engine)

    def label(iid: str) -> str:
        m = master.get(iid)
        return m.name if m else iid

    base = ledger.get_portfolio(portfolio_id).base_currency
    now = _value(store, cfg, events, _state(engine, ledger, portfolio_id, events, day), base, day)
    out = DepotSummary(portfolio_id, name, day, prev_day, now.total)
    out.unpriced = [label(i) for i in now.unpriced]
    out.stale = [StalePrice(i, label(i), d, a) for i, (d, a) in sorted(now.ages.items())]
    flows = net_flows([e for e in events if e.event_time.date() <= day])
    out.invested = sum(flows.values(), Decimal(0))
    positions_value = sum(now.values.values(), Decimal(0))
    cost = sum((lot.cost for lot in now.state.lots), Decimal(0))
    out.cost_basis = cost
    if not now.unpriced:
        out.unrealised = positions_value - cost
        out.unrealised_pct = _pct(out.unrealised, cost)
    if now.total is not None:
        out.since_start = now.total - out.invested
        out.since_start_pct = _pct(out.since_start, out.invested)
    plans = plan_version_for(list_plan_versions(engine, portfolio_id), day)
    out.next_savings = next_savings(cfg, None if plans is None else plans.plans, day)
    if prev_day is None:
        return out
    before = _value(
        store, cfg, events, _state(engine, ledger, portfolio_id, events, prev_day), base, prev_day
    )
    out.previous_value = before.total
    between = [e for e in events if prev_day < e.event_time.date() <= day]
    if now.total is not None and before.total is not None:
        out.change = now.total - before.total - sum(net_flows(between).values(), Decimal(0))
        out.change_pct = _pct(out.change, before.total)
    booked: dict[str, Decimal] = {}  # money put into (+) or taken out of (-) each instrument
    for e in between:
        if isinstance(e, Buy):
            booked[e.instrument_id] = booked.get(e.instrument_id, Decimal(0)) + round_cents(
                e.quantity * e.price
            )
        elif isinstance(e, Sell):
            booked[e.instrument_id] = booked.get(e.instrument_id, Decimal(0)) - round_cents(
                e.quantity * e.price
            )
        elif isinstance(e, TransferIn):
            booked[e.instrument_id] = booked.get(e.instrument_id, Decimal(0)) + e.value.amount
        elif isinstance(e, DividendPaid):
            booked[e.instrument_id] = booked.get(e.instrument_id, Decimal(0)) - e.net.amount
    movers = []
    for iid in sorted(set(now.values) | set(before.values) | set(booked)):
        if iid in now.unpriced or iid in before.unpriced:
            continue
        v0 = before.values.get(iid, Decimal(0))
        impact = now.values.get(iid, Decimal(0)) - v0 - booked.get(iid, Decimal(0))
        if impact != 0:
            movers.append(Mover(iid, label(iid), impact, _pct(impact, v0)))
    movers.sort(key=lambda m: (-abs(m.impact), m.instrument_id))
    out.movers = movers[:3]
    return out
