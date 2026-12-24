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

Start screen figures (#363), all estimates for a depot taken over from a real one:

* *week* and *year to date* change as the day change, against the last stored valuation on or
  before ``day - 7`` and on or before 31 December of the year before; ``None`` without such a day.
* *tax if sold*: fees and taxes (Kapitalertragsteuer, Soli, church tax) of selling every
  tradable position at the last known close now, by a trial sale on the tax engine (``tax/``;
  legal sources there); ``net_value`` = value - fees - taxes. A case the engine cannot tax
  gives status ``not_modelled`` and no figure.
* *allowance*: the Sparer-Pauschbetrag of the year (§ 20 Abs. 9 EStG, scaled by the
  Freistellungsauftrag share) and how much of it the booked income used so far. Use at the
  broker before the take-over is unknown and not included.
* *realised* (#358): the year's net realised gains (``stock_pnl`` of the tax engine) and other
  income, and the Kapitalertragsteuer, Soli and church tax of the year so far, as the tax engine
  computes them for the booked events (estimate for a taken-over depot).
* *dividends*: net dividends booked this year; expected next 12 months = gross dividends per
  share of the last 12 months (ex-dates after ``day - 365``, split-adjusted) x the current
  quantity, EUR instruments only. An estimate, not a forecast.
* ``kind``: "real" when the user marked the depot as a real one (default for a taken-over
  depot), else "simulation".
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

from sqlalchemy import Engine, text

from foliosimlab.app import dividend_expectations as dividend_expected
from foliosimlab.app import savings_expectations as expectations
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.app.portfolio_admin import kind_of
from foliosimlab.app.vorabpauschale_forecast import open_debits
from foliosimlab.core.events import (
    TAX_BOOKINGS,
    Buy,
    DividendPaid,
    LedgerEvent,
    Sell,
    TransferIn,
)
from foliosimlab.core.ledger import LedgerState
from foliosimlab.core.money import round_cents
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.ports import CorporateActionKind, effective_actions
from foliosimlab.data.store import AsOfStatus, MarketStore
from foliosimlab.perf.liquidation import liquidate
from foliosimlab.sim.basis import day_prices
from foliosimlab.sim.clock import savings_due_date
from foliosimlab.sim.config import SavingsPlan, SimConfig
from foliosimlab.sim.engine import MAX_STALENESS_DAYS, booked_fund_prices, net_flows
from foliosimlab.sim.opening import Splits, booked_splits, price_at
from foliosimlab.sim.received import instrument_map
from foliosimlab.sim.versions import list_plan_versions, plan_version_for
from foliosimlab.tax.engine import TaxEngine, TaxNotModelled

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
class TaxIfSold:
    status: str  # "ok" | "not_modelled" | "unavailable" (a price is missing)
    fees: Decimal | None = None
    tax: Decimal | None = None
    net_value: Decimal | None = None
    estimate: bool = False  # taken-over lots: average cost, earlier allowance use unknown
    notices: list[str] = field(default_factory=list)  # tax notice codes of the trial sale
    not_sold: list[str] = field(default_factory=list)  # names of positions that cannot be sold


@dataclass
class Allowance:
    year: int
    total: Decimal
    used: Decimal
    left: Decimal
    estimate: bool = False


@dataclass
class Realised:
    """Booked this year (weekly digest, #358)."""

    year: int
    gains: Decimal  # net realised gains (+) / losses (-) on stocks and funds after Teilfreistellung
    other_income: Decimal  # dividends and interest after Teilfreistellung, before the allowance
    taxes: Decimal  # Kapitalertragsteuer + Soli + church tax of the year
    estimate: bool = False


@dataclass
class Dividends:
    year: int
    received_net: Decimal  # booked this year
    expected_12m: Decimal | None  # gross, trailing 12 months x current quantity (estimate)
    not_modelled: list[str] = field(default_factory=list)  # names of non-EUR positions


@dataclass
class AlternativeDiff:
    alternative: str  # key of the shadow (``keep``, ``rebalance``, ``switch:<benchmark>@<v>`` ...)
    difference: Decimal  # the alternative minus the depot, EUR after tax if sold


@dataclass
class VsAlternatives:
    """The depot against its shadow alternatives since the take-over (weekly digest, #382)."""

    takeover: date
    as_of: date
    best: AlternativeDiff | None = None  # None for both: no alternative can be compared now
    worst: AlternativeDiff | None = None


@dataclass
class ExpectedDividend:
    key: str
    instrument_id: str
    name: str
    due: date
    gross: Decimal
    withholding: Decimal
    net: Decimal


@dataclass
class ExpectedSavings:
    """An instalment of a savings plan the broker has not been confirmed to execute (#381)."""

    key: str
    instrument_id: str
    name: str
    due: date
    amount: Decimal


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
    kind: str = "simulation"  # "real" | "simulation"
    week_change: Decimal | None = None
    week_change_pct: Decimal | None = None
    ytd_change: Decimal | None = None
    ytd_change_pct: Decimal | None = None
    tax_if_sold: TaxIfSold | None = None
    allowance: Allowance | None = None
    dividends: Dividends | None = None
    realised: Realised | None = None
    vs_alternatives: VsAlternatives | None = None  # only a depot with shadow alternatives
    expected_savings: list[ExpectedSavings] = field(default_factory=list)  # open, "erwartet"
    expected_dividends: list[ExpectedDividend] = field(default_factory=list)  # open (#401)
    expected_vorab: list[int] = field(default_factory=list)  # years awaiting the debit (#404)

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
        self.closes: dict[str, Decimal] = {}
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
    engine: Engine, store: MarketStore, cfg: SimConfig, events: list[LedgerEvent],
    state: LedgerState, base: str, day: date,
) -> _Valuation:  # fmt: skip
    """Value of ``state`` on ``day``.

    The closes are those of the stored valuation of the day (``sim.basis.day_prices``, #314), so
    a price added or corrected later does not change the value of a simulated day. What the
    stored valuation lacked (no price within the staleness bound) and days without one take the
    last known close however old.
    """
    val = _Valuation(state, base)
    positions = state.positions()
    unbooked = Splits(store, cfg).uncounted(positions, booked_splits(events, day))
    booked = day_prices(
        engine, store, cfg, state.portfolio_id, MAX_STALENESS_DAYS, events,
        state.allow_negative_cash, positions, day,
    )  # fmt: skip
    for iid, qty in sorted(positions.items()):
        r = None if booked is None else booked.get(iid)
        if r is None or r.status is AsOfStatus.MISSING or r.close is None:
            r = price_at(store, cfg, iid, day, _ANY_AGE, unbooked=unbooked)
        if r.status is AsOfStatus.MISSING or r.close is None:
            val.unpriced.append(iid)
            continue
        val.values[iid] = round_cents(qty * r.close)
        val.closes[iid] = r.close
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
        try:
            plans = (SavingsPlan("1", "-", cfg.savings_amount, cfg.savings_day, "0001-01"),)
        except ValueError:  # an old config with a sub-cent amount: the run stops there anyway
            return NextSavings("none")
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


def _snapshot_on_or_before(engine: Engine, portfolio_id: str, day: date) -> date | None:
    with engine.connect() as c:
        row = c.execute(
            text("SELECT MAX(day) FROM valuation_snapshot WHERE portfolio_id=:p AND day<=:d"),
            {"p": portfolio_id, "d": day.isoformat()},
        ).scalar()
    return None if row is None else date.fromisoformat(row)


def _tax_if_sold(
    engine: Engine, store: MarketStore, simulator: Any, ledger: LedgerService, cfg: SimConfig,
    portfolio_id: str, events: list[LedgerEvent], day: date, now: _Valuation, label: Any,
) -> tuple[TaxIfSold, Allowance | None, Realised | None]:  # fmt: skip
    """Trial sale of every tradable position at the closes of ``day`` and the allowance used."""
    estimate = bool(cfg.opening_positions)
    if now.unpriced:
        return TaxIfSold("unavailable", estimate=estimate), None, None
    upto = [e for e in events if e.event_time.date() <= day]
    instruments = instrument_map(ledger, cfg.instruments, upto)
    rules_from = simulator.split_rules_from(portfolio_id)
    tax = TaxEngine(
        portfolio_id,
        instruments,
        cfg.tax_profile(),
        booked_fund_prices(
            engine, store, portfolio_id, rules_from, simulator.last_day(portfolio_id)
        ),
        rules_from,
        simulator.credit_rules_from(portfolio_id),
        events,
    )  # fmt: skip
    try:
        for e in upto:
            if not isinstance(e, TAX_BOOKINGS):
                tax.process(e)
        tax.start_day(day)
        year = tax.summary_for(day.year)
        allowance = Allowance(
            year.year, year.allowance, year.allowance_used, year.allowance - year.allowance_used,
            estimate,
        )  # fmt: skip
        realised = Realised(
            year.year, year.stock_pnl, year.other_income,
            year.kapest + year.soli + year.church_tax, estimate,
        )  # fmt: skip
        at = datetime.combine(day, time.max, tzinfo=UTC)
        locked = cfg.locked()
        sales = [
            Sell(portfolio_id=portfolio_id, event_time=at, instrument_id=iid, quantity=qty,
                 price=now.closes[iid], currency=instruments[iid].currency)
            for iid, qty in sorted(now.state.positions().items())
            if iid not in locked
        ]  # fmt: skip
        if any(x.quantity <= 0 or x.price <= 0 for x in sales):
            raise ValueError("liquidation not modelled")  # the ledger refuses such a sale
        fees, taxes, codes = liquidate(tax, cfg, sales)
    except (TaxNotModelled, ValueError):
        return TaxIfSold("not_modelled", estimate=estimate), None, None
    assert now.total is not None
    not_sold = [label(i) for i in sorted(locked) if i in now.values]
    return TaxIfSold(
        "ok", fees, taxes, now.total - fees - taxes, estimate, codes, not_sold
    ), allowance, realised  # fmt: skip


def _dividends(
    store: MarketStore, ledger: LedgerService, events: list[LedgerEvent], day: date,
    now: _Valuation, label: Any,
) -> Dividends:  # fmt: skip
    """Dividends booked this year and the expected ones of the next 12 months (see docstring)."""
    received = sum(
        (
            e.net.amount
            for e in events
            if isinstance(e, DividendPaid) and e.event_time.date() <= day
            and e.event_time.year == day.year
        ),
        Decimal(0),
    )  # fmt: skip
    since = day - timedelta(days=365)
    expected = Decimal(0)
    skipped: list[str] = []
    for iid, qty in sorted(now.state.positions().items()):
        if ledger.get_instrument(iid).currency != "EUR":
            skipped.append(label(iid))
            continue
        actions = effective_actions(store.corporate_actions(iid, day))
        splits = [a for a in actions if a.kind is CorporateActionKind.SPLIT and a.ex_date > since]
        per_share = Decimal(0)
        for a in actions:
            if a.kind is CorporateActionKind.DIVIDEND and since < a.ex_date <= day:
                factor = Decimal(1)
                for sp in splits:  # a split after the payment: per share in today's units
                    if sp.ex_date > a.ex_date and sp.value > 0:
                        factor *= sp.value
                per_share += a.value / factor
        expected += qty * per_share
    return Dividends(day.year, received, round_cents(expected), skipped)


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
        return DepotSummary(
            portfolio_id, name, None, None, None, kind=kind_of(engine, portfolio_id)
        )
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
    now = _value(
        engine, store, cfg, events, _state(engine, ledger, portfolio_id, events, day), base, day
    )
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
    out.kind = kind_of(engine, portfolio_id)
    out.expected_savings = [
        ExpectedSavings(e.key, e.instrument_id, label(e.instrument_id), e.due, e.amount)
        for e in expectations.listing(engine, portfolio_id, expectations.EXPECTED)
    ]
    out.expected_dividends = [
        ExpectedDividend(e.key, e.instrument_id, label(e.instrument_id), e.due, e.gross,
                         e.withholding, e.net)
        for e in dividend_expected.listing(engine, portfolio_id, dividend_expected.EXPECTED)
    ]  # fmt: skip
    if out.kind == "real":
        out.expected_vorab = open_debits(ledger.events(portfolio_id), portfolio_id)
    out.dividends = _dividends(store, ledger, events, day, now, label)
    out.tax_if_sold, out.allowance, out.realised = _tax_if_sold(
        engine, store, simulator, ledger, cfg, portfolio_id, events, day, now, label
    )
    if now.total is not None:
        for target, attr in (
            (day - timedelta(days=7), "week"),
            (date(day.year - 1, 12, 31), "ytd"),
        ):
            base_day = _snapshot_on_or_before(engine, portfolio_id, target)
            if base_day is None or base_day >= day:
                continue
            then = _value(
                engine, store, cfg, events, _state(engine, ledger, portfolio_id, events, base_day),
                base, base_day,
            )  # fmt: skip
            if then.total is None:
                continue
            flows_between = net_flows([e for e in events if base_day < e.event_time.date() <= day])
            change = now.total - then.total - sum(flows_between.values(), Decimal(0))
            setattr(out, f"{attr}_change", change)
            setattr(out, f"{attr}_change_pct", _pct(change, then.total))
    if prev_day is None:
        return out
    before = _value(
        engine,
        store,
        cfg,
        events,
        _state(engine, ledger, portfolio_id, events, prev_day),
        base,
        prev_day,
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
