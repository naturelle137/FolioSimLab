"""Vorabpauschale of a real depot: forecast before the turn of the year, expected debit after it
(#404). Read model; nothing is stored or booked here.

* **Forecast** (from 15 December, and in January until the year is booked): per fund what the
  booking would calculate (``TaxEngine.assess_year``, the formula of § 18 InvStG itself), with
  the last close as the year-end price, shown with its date.
* **Expected** (booked year, broker debit not recorded): the same figures with the prices of the
  booked record.
* **Recorded** (January and February after the year): what the broker took.

The Vorabpauschale of year Y is received on the first working day of Y+1 (§ 18 Abs. 3 InvStG),
so the tax uses the Sparer-Pauschbetrag of Y+1. How it splits between banks is unknown: the tax
is given with the full allowance and with a Freistellungsauftrag of 0 € here (§ 20 Abs. 9 EStG).
Missing data gives "nicht modelliert" with a reason, never a figure, also once the year is
booked (the booking itself stays as it is); such a fund is left out of the sums.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Engine

from foliosimlab.app import dividend_expectations as dividend_expected
from foliosimlab.app import portfolio_admin as admin
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.core.events import (
    SOURCE_REAL,
    TAX_BOOKINGS,
    Deposit,
    LedgerEvent,
    TaxPaid,
    TaxRefund,
    TransferIn,
    Vorabpauschale,
)
from foliosimlab.core.instruments import InstrumentType
from foliosimlab.core.money import round_cents
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.store import MarketStore
from foliosimlab.sim.engine import Simulator, booked_fund_prices, fund_prices
from foliosimlab.sim.received import instrument_map
from foliosimlab.tax.engine import (
    BROKER_DEBIT_FROM,
    FundYear,
    LotAssessment,
    TaxEngine,
    TaxNotModelled,
    vorab_awaits_debit,
    vorab_cause,
)
from foliosimlab.tax.rules import (
    BASISERTRAG_FACTOR,
    BASISZINS_LETTER,
    TEILFREISTELLUNG,
    basiszins_for,
    rules_for,
)

SEASON_FROM = (12, 15)  # (month, day) from which the card forecasts the running year
RECORDED_SHOWN_UNTIL_MONTH = 2  # a recorded debit stays on the card until the end of February
MAX_PRICE_AGE_DAYS = 14  # an older last close is no year-end price (project threshold)
ZERO = Decimal(0)
ONE = Decimal(1)


@dataclass
class FundLine:
    instrument_id: str
    name: str
    reason: str | None = None  # not modelled: basiszins | fund_type | currency | price |
    # price_history
    start_day: date | None = None
    end_day: date | None = None
    value_start: Decimal | None = None
    value_end: Decimal | None = None
    basisertrag: Decimal | None = None
    gain: Decimal | None = None  # value_end - value_start, before distributions
    distributions: Decimal | None = None
    vorabpauschale: Decimal | None = None
    teilfreistellung: Decimal | None = None  # tax-free share (§ 20 InvStG)
    taxable: Decimal | None = None
    tax: Decimal | None = None  # this fund alone, no allowance left here
    prorated: bool = False  # bought during the year (§ 18 Abs. 2 InvStG)


@dataclass
class Item:
    year: int
    state: str  # forecast | expected | recorded | not_modelled
    funds: list[FundLine] = field(default_factory=list)
    basiszins: Decimal | None = None
    basiszins_letter: date | None = None
    allowance: Decimal | None = None  # full Sparer-Pauschbetrag of year + 1
    vorabpauschale: Decimal = ZERO
    tax_allowance: Decimal | None = None  # with the full allowance
    tax_no_allowance: Decimal | None = None  # Freistellungsauftrag 0 € here
    cash: Decimal | None = None
    cash_check: str = "none"  # covered | short | unknown | none
    missing: Decimal | None = None  # short: cash missing without a Freistellungsauftrag
    covered_with_allowance: bool = False  # short, but enough with the full allowance
    complete: bool = True  # every fund could be calculated
    upper_estimate: bool = False  # positions taken over during the year
    estimate_booked: bool = False  # an estimate was already booked (upgrade after January)
    recorded_amount: Decimal | None = None
    recorded_day: date | None = None
    recorded_paid_in: Decimal | None = None  # payment booked with it to cover the debit

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _money(v: Decimal) -> Decimal:
    return round_cents(v)


def status(engine: Engine, store: MarketStore, pid: str, today: date) -> list[Item]:
    """The items of a real depot, oldest year first; empty for a simulation or without funds."""
    if admin.kind_of(engine, pid) != "real" or admin.is_shadow(engine, pid):
        return []
    sim = Simulator(LedgerService(engine), store, engine)
    last = sim.last_day(pid)
    if last is None:
        return []
    events = sim.ledger.events(pid)
    records: dict[int, dict[str, Vorabpauschale]] = {}
    for e in events:
        if isinstance(e, Vorabpauschale) and e.year >= BROKER_DEBIT_FROM:
            records.setdefault(e.year, {})[e.instrument_id] = e
    out: list[Item] = []
    for year, booked in sorted(records.items()):
        if not any(vorab_awaits_debit(r) for r in booked.values()):
            continue
        cause = vorab_cause(pid, year)
        taxes = [
            e for e in events if isinstance(e, TaxPaid | TaxRefund) and e.causation_id == cause
        ]
        real = [e for e in taxes if e.source == SOURCE_REAL]
        if real and not (today.year == year + 1 and today.month <= RECORDED_SHOWN_UNTIL_MONTH):
            continue
        item = _item(engine, store, sim, pid, events, year, today, booked)
        if item is None:
            continue
        if real:
            item.state = "recorded"
            item.cash_check, item.missing = "none", None
            item.recorded_amount = sum(
                (t.amount.amount if isinstance(t, TaxPaid) else -t.amount.amount for t in real),
                ZERO,
            )
            item.recorded_day = real[0].event_time.date()
            paid = sum(
                (
                    e.amount.amount
                    for e in events
                    if isinstance(e, Deposit)
                    and e.source == SOURCE_REAL
                    and e.causation_id == cause
                ),
                ZERO,
            )
            item.recorded_paid_in = paid or None
        else:
            item.estimate_booked = bool(taxes)
        out.append(item)
    season: int | None = None
    if (today.month, today.day) >= SEASON_FROM:
        season = today.year
    elif today.month == 1 and last.year < today.year:
        season = today.year - 1  # the turn of the year is not booked yet
    if season is not None and season >= BROKER_DEBIT_FROM and season not in records:
        item = _item(engine, store, sim, pid, events, season, today, None)
        if item is not None:
            out.append(item)
    return out


def _item(
    engine: Engine, store: MarketStore, sim: Simulator, pid: str, events: list[LedgerEvent],
    year: int, today: date, booked: dict[str, Vorabpauschale] | None,
) -> Item | None:  # fmt: skip
    cfg = sim.config(pid)
    history = [e for e in events if e.event_time.year <= year]
    instruments = instrument_map(sim.ledger, cfg.instruments, events)
    rules_from = sim.split_rules_from(pid)
    tax = TaxEngine(
        pid, instruments, cfg.tax_profile(),
        booked_fund_prices(engine, store, pid, rules_from, sim.last_day(pid)),
        rules_from, sim.credit_rules_from(pid), history, broker_debits_vorab=True,
    )  # fmt: skip
    upto = min(today, date(year, 12, 31))
    forecast_prices = fund_prices(store, rules_from, upto, MAX_PRICE_AGE_DAYS)

    def prices(iid: str, y: int) -> FundYear | None:
        record = (booked or {}).get(iid)
        if record is None:
            return forecast_prices(iid, y)
        if record.start_price is None or record.end_price is None or not record.start_price_day:
            return None
        return FundYear(record.start_price, record.end_price, record.start_price_day)

    zins = basiszins_for(year)
    item = Item(year, "expected" if booked else "forecast", basiszins=zins)
    item.basiszins_letter = BASISZINS_LETTER.get(year)
    try:
        for e in history:
            if not isinstance(e, TAX_BOOKINGS):
                tax.process(e)
        tax.start_day(date(year, 1, 1))  # without an event this year: distributions are its
        for d in _unbooked_distributions(engine, pid, history, year):
            if instruments[d.instrument_id].type is InstrumentType.ETF:
                tax.add_expected_distribution(d.instrument_id, d.gross, d.due)
        assessed = tax.assess_year(year, prices)
        master = InstrumentMaster(engine)
        for iid, found in assessed.items():
            meta = master.get(iid)
            line = FundLine(iid, meta.name if meta else iid)
            if isinstance(found, str):
                line.reason = found
                item.complete = False
            else:
                record = (booked or {}).get(iid)
                if not _fill(line, tax, year, found, instruments[iid], record):
                    continue
                price = store.price_as_of(
                    iid, date(year, 12, 31) if booked else upto, MAX_PRICE_AGE_DAYS
                )
                line.end_day = price.bar_date
            item.funds.append(line)
    except (TaxNotModelled, ValueError):
        item.state, item.funds, item.complete = "not_modelled", [], False
        return item
    if not item.funds:
        return None
    rules = rules_for(year + 1)
    profile = cfg.tax_profile()
    item.allowance = rules.pauschbetrag_joint if profile.joint else rules.pauschbetrag_single
    lines = [x for x in item.funds if x.reason is None]
    item.vorabpauschale = sum((x.vorabpauschale or ZERO for x in lines), ZERO)
    taxable = sum((x.taxable or ZERO for x in lines), ZERO)
    if lines or item.complete:  # no fund calculated: no sum, not 0
        item.tax_allowance = tax.tax_on_income(year + 1, taxable, ONE)
        item.tax_no_allowance = tax.tax_on_income(year + 1, taxable, ZERO)
    item.cash = sim.ledger.state(pid).cash.get("EUR", ZERO)
    if item.tax_no_allowance is not None and item.tax_no_allowance > item.cash:
        assert item.tax_allowance is not None
        item.cash_check = "short"
        item.missing = item.tax_no_allowance - item.cash
        item.covered_with_allowance = item.tax_allowance <= item.cash
    elif not item.complete:
        item.cash_check = "unknown"
    elif item.tax_no_allowance is not None and item.tax_no_allowance > 0:
        item.cash_check = "covered"
    funds = {x.instrument_id for x in lines}
    item.upper_estimate = any(
        isinstance(e, TransferIn) and e.instrument_id in funds and e.event_time.year == year
        for e in history
    )
    return item


def _unbooked_distributions(
    engine: Engine, pid: str, history: list[LedgerEvent], year: int
) -> list[dividend_expected.DividendExpectation]:
    """Distributions of ``year`` the Vorabpauschale deducts although ``history`` holds no booking
    (#401): still expected, or confirmed after the year turn that had counted them."""
    booked = {e.sequence for e in history}
    return [
        d
        for d in dividend_expected.listing(engine, pid)
        if d.due.year == year
        and (
            d.status == dividend_expected.EXPECTED
            or (
                d.status == dividend_expected.CONFIRMED
                and d.in_vorab
                and d.booking_sequence not in booked
            )
        )
    ]


def _fill(
    line: FundLine, tax: TaxEngine, year: int, lots: list[LotAssessment], instrument: Any,
    record: Vorabpauschale | None,
) -> bool:  # fmt: skip
    """The figures of one fund; False: a distributing fund with nothing left to tax."""
    zins = basiszins_for(year)
    assert zins is not None
    start, end, start_day = lots[0].prices
    quantity = sum((a.lot.quantity for a in lots), ZERO)
    line.start_day = start_day
    line.value_start = _money(start * quantity)
    line.value_end = _money(end * quantity)
    line.gain = line.value_end - line.value_start
    line.basisertrag = _money(max(start * quantity * BASISERTRAG_FACTOR * zins, ZERO))
    line.distributions = _money(sum((a.distributed for a in lots), ZERO))
    line.prorated = any(a.lot.acquired_at.year == year for a in lots)
    amounts = dict(record.lots) if record else tax.vorab_amounts(year, lots)
    rate = TEILFREISTELLUNG[instrument.fund_type]
    line.teilfreistellung = rate
    per_lot = [amounts.get(a.lot.lot_id, ZERO) for a in lots]
    line.vorabpauschale = sum(per_lot, ZERO)
    line.taxable = sum((round_cents(v * (1 - rate)) for v in per_lot), ZERO)  # § 20 InvStG
    line.tax = tax.tax_on_income(year + 1, line.taxable, ZERO)
    return not (line.distributions > 0 and line.distributions >= line.basisertrag > 0)


def open_debits(events: list[LedgerEvent], pid: str) -> list[int]:
    """Years whose booked Vorabpauschale still waits for the broker's debit (open items)."""
    years = {
        e.year
        for e in events
        if isinstance(e, Vorabpauschale) and e.year >= BROKER_DEBIT_FROM and vorab_awaits_debit(e)
    }
    taxed = {e.causation_id for e in events if isinstance(e, TaxPaid | TaxRefund)}
    return sorted(y for y in years if vorab_cause(pid, y) not in taxed)


def recorded(engine: Engine, pid: str, since_year: int) -> dict[int, tuple[Decimal, date]]:
    """Recorded debits of the years from ``since_year``: year -> (amount, booking day)."""
    out: dict[int, tuple[Decimal, date]] = {}
    prefix = f"{pid}:vorabpauschale:"
    for e in LedgerService(engine).events(pid):
        if (
            isinstance(e, TaxPaid | TaxRefund)
            and e.source == SOURCE_REAL
            and (e.causation_id or "").startswith(prefix)
        ):
            year = int((e.causation_id or "").rpartition(":")[2])
            if year >= since_year:
                amount = out.get(year, (ZERO, e.event_time.date()))[0]
                sign = 1 if isinstance(e, TaxPaid) else -1
                out[year] = (amount + sign * e.amount.amount, e.event_time.date())
    return out
