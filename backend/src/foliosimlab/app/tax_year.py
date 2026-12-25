"""What the tax year of a real depot came to (#405): a report derived by replay, never stored.

The report of year Y replays the ledger up to 31 December Y through the tax engine. It holds what
was received in Y, so the Vorabpauschale *for* Y-1 (received in January Y, § 18 Abs. 3 InvStG)
belongs to it, while the one for Y is only an outlook for Y+1. Foreign withholding tax is shown
per source country with the creditable part (§ 32d Abs. 5 EStG, ``tax.withholding``) and what was
withheld above the treaty rate, reclaimable from that state; a country without a rule and
withholding inside a fund are "not modelled".

Every figure says where it comes from: ``broker`` only for amounts the investor entered from the
broker (dividend, withheld taxes, debited Vorabpauschale tax), ``estimate`` for everything this
program calculates or assumed. A sum of German taxes is ``broker`` only if the KapESt of every
sale and payment behind it was entered: an estimate of 0 books nothing and would not show
otherwise. Expected, unconfirmed dividends and savings-plan executions are in
no sum; the report names how many are open. A depot taken over during Y is "captured from" that
day and never presented as the full tax year.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Engine

from foliosimlab.app import allowance as confirmations
from foliosimlab.app import dividend_expectations as dividend_expected
from foliosimlab.app import portfolio_admin as admin
from foliosimlab.app import savings_expectations as savings_expected
from foliosimlab.app import vorabpauschale_forecast as vorab
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.core.events import (
    SOURCE_REAL,
    TAX_BOOKINGS,
    DividendPaid,
    InterestPaid,
    LedgerEvent,
    Sell,
    TaxPaid,
    TaxRefund,
    Vorabpauschale,
)
from foliosimlab.core.instruments import FundType, Instrument, InstrumentType
from foliosimlab.core.money import round_cents
from foliosimlab.data.store import MarketStore
from foliosimlab.sim.config import SimConfig
from foliosimlab.sim.engine import Simulator, booked_fund_prices
from foliosimlab.sim.received import instrument_map
from foliosimlab.tax.engine import (
    BROKER_DEBIT_FROM,
    TaxEngine,
    TaxNotModelled,
    creditable_withholding,
    vorab_cause,
)
from foliosimlab.tax.rules import TEILFREISTELLUNG, TaxYearNotModelled, rules_for
from foliosimlab.tax.withholding import rule_for

BROKER, ESTIMATE = "broker", "estimate"
ZERO = Decimal(0)
# A depot not advanced past this day (December) may miss bookings of the last days of the year.
YEAR_END_FROM = (12, 28)


@dataclass
class Row:
    key: str
    amount: Decimal | None  # None: not available (see the report's ``modelled``)
    source: str = ESTIMATE


@dataclass
class Section:
    key: str
    rows: list[Row]


@dataclass
class Country:
    country: str | None  # ISO 3166 alpha-2; None: the instrument has no source country
    fund: bool  # withheld inside a fund
    withheld: Decimal = ZERO
    creditable: Decimal | None = None  # None: not modelled
    reclaimable: Decimal | None = None
    source: str = BROKER  # of ``withheld``; the two others are always calculated


@dataclass
class Report:
    portfolio_id: str
    name: str
    year: int
    captured_from: date | None = None  # taken over during the year
    opening_history_unknown: bool = False  # positions taken over in this or an earlier year
    nothing_taxable: bool = False
    modelled: bool = True  # False: the tax engine could not calculate the year
    sections: list[Section] = field(default_factory=list)
    countries: list[Country] = field(default_factory=list)
    open_items: int = 0
    # Loss pots carried into the next year, also when the report shows no table.
    stock_loss_carry: Decimal | None = None
    other_loss_carry: Decimal | None = None
    notes: list[str] = field(default_factory=list)  # tax flag codes of the year
    vorab_outlook: Decimal | None = None  # for ``year``: belongs to the report of year + 1
    data_until: date | None = None  # the depot is not advanced to the end of the year

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def amount(self, key: str) -> Decimal | None:
        return next((r.amount for s in self.sections for r in s.rows if r.key == key), None)


def first_year(sim: Simulator, portfolio_id: str) -> int:
    return sim.config(portfolio_id).start_date.year


def is_real_depot(engine: Engine, portfolio_id: str) -> bool:
    return admin.kind_of(engine, portfolio_id) == "real" and not admin.is_shadow(
        engine, portfolio_id
    )


def available(sim: Simulator, portfolio_id: str, year: int, today: date) -> bool:
    """A closed year of a real depot that was running in it."""
    engine = sim.db
    if not is_real_depot(engine, portfolio_id) or sim.last_day(portfolio_id) is None:
        return False
    return first_year(sim, portfolio_id) <= year < today.year


def build(
    engine: Engine, store: MarketStore, portfolio_id: str, year: int, today: date
) -> Report | None:
    """The report of a closed ``year``; ``None`` without one (see :func:`available`)."""
    sim = Simulator(LedgerService(engine), store, engine)
    if not available(sim, portfolio_id, year, today):
        return None
    cfg = sim.config(portfolio_id)
    ledger = sim.ledger
    everything = ledger.events(portfolio_id)
    events = [e for e in everything if e.event_time.date() <= date(year, 12, 31)]
    instruments = instrument_map(ledger, cfg.instruments, everything)
    of_year = [e for e in events if e.event_time.year == year]
    last = sim.last_day(portfolio_id)
    assert last is not None
    out = Report(portfolio_id, ledger.get_portfolio(portfolio_id).name, year)
    if cfg.opening_positions:
        out.opening_history_unknown = True
        if cfg.start_date.year == year and cfg.start_date > date(year, 1, 1):
            out.captured_from = cfg.start_date
    if last < date(year, *YEAR_END_FROM):
        out.data_until = last
    due = [x.due for x in savings_expected.listing(engine, portfolio_id, savings_expected.EXPECTED)]
    due += [
        x.due for x in dividend_expected.listing(engine, portfolio_id, dividend_expected.EXPECTED)
    ]
    out.open_items = sum(1 for d in due if d <= date(year, 12, 31))
    unverified = _unverified(engine, portfolio_id)
    taxes = [e for e in of_year if isinstance(e, TaxPaid | TaxRefund)]
    dividends = [e for e in of_year if isinstance(e, DividendPaid)]
    interest = [e for e in of_year if isinstance(e, InterestPaid)]

    tax = TaxEngine(
        portfolio_id,
        instruments,
        cfg.tax_profile(),
        booked_fund_prices(engine, store, portfolio_id, sim.split_rules_from(portfolio_id), last),
        sim.split_rules_from(portfolio_id),
        sim.credit_rules_from(portfolio_id),
        everything,
        broker_debits_vorab=True,
    )
    summary = None
    try:
        for e in events:
            if not isinstance(e, TAX_BOOKINGS):
                tax.process(e)
        tax.start_day(date(year, 1, 1))  # without an event this year: last year's is its
        summary = tax.summary_for(year)
        out.stock_loss_carry = summary.stock_loss_carry_out
        out.other_loss_carry = summary.other_loss_carry_out
    except (TaxNotModelled, TaxYearNotModelled, ValueError):
        out.modelled = False
    out.notes = sorted({f.code for f in tax.flags if f.tax_year == year})

    sales = [amount for (y, _), (_, amount) in tax.sale_log.items() if y == year]
    records = [e for e in events if isinstance(e, Vorabpauschale) and e.year == year - 1]
    vorab_amount = sum((r.amount.amount for r in records), ZERO)
    debit = [
        e
        for e in events
        if isinstance(e, TaxPaid | TaxRefund)
        and e.causation_id == vorab_cause(portfolio_id, year - 1)
    ]
    out.nothing_taxable = out.captured_from is not None and not (
        sales
        or dividends
        or interest
        or taxes
        or vorab_amount
        or not out.modelled
        or (summary and (summary.stock_pnl or summary.other_income))
    )
    if out.nothing_taxable:
        out.countries = []
    else:
        out.sections = _sections(
            tax, summary, instruments, year, dividends, interest, taxes, unverified, records, debit,
            portfolio_id, [e for e in of_year if isinstance(e, Sell)],
        )  # fmt: skip
        out.countries = _countries(dividends, instruments, unverified)
    out.vorab_outlook = _outlook(engine, store, portfolio_id, year, today, everything)
    return out


def _unverified(engine: Engine, portfolio_id: str) -> set[int]:
    """Sequences of dividends confirmed at the estimate, without the broker's statement (#401)."""
    return {
        d.booking_sequence
        for d in dividend_expected.listing(engine, portfolio_id)
        if d.unverified and d.booking_sequence is not None
    }


def _entered(events: Sequence[LedgerEvent], unverified: set[int], portfolio_id: str) -> str:
    """``broker`` only if there is something and every booking of it was entered by the user."""
    doubtful = {f"{portfolio_id}:{s}" for s in unverified}
    entered = events and all(
        e.source == SOURCE_REAL and e.sequence not in unverified and e.causation_id not in doubtful
        for e in events
    )
    return BROKER if entered else ESTIMATE


def _tax_source(
    taxable: Sequence[LedgerEvent], taxes: Sequence[LedgerEvent], unverified: set[int], pid: str
) -> str:
    """The source of a sum of German taxes: ``broker`` only if the bookings in it are entered
    and no sale or payment in ``taxable`` was left to the estimate, which may be 0 and unbooked."""
    entered = {t.causation_id for t in taxes if isinstance(t, TaxPaid) and t.kind == "kapest"}
    entered |= {t.causation_id for t in taxes if isinstance(t, TaxRefund) and t.kind == "kapest"}
    if any(f"{pid}:{e.sequence}" not in entered for e in taxable):
        return ESTIMATE
    return _entered(taxes, unverified, pid)


def _signed(e: LedgerEvent) -> Decimal:
    assert isinstance(e, TaxPaid | TaxRefund)
    return e.amount.amount if isinstance(e, TaxPaid) else -e.amount.amount


def _sum(values: Any) -> Decimal:
    return sum(values, ZERO)


def _sections(
    tax: TaxEngine, summary: Any, instruments: dict[str, Instrument], year: int,
    dividends: list[DividendPaid], interest: list[InterestPaid], taxes: list[TaxPaid | TaxRefund],
    unverified: set[int], records: list[Vorabpauschale], debit: list[TaxPaid | TaxRefund], pid: str,
    sold: list[Sell],
) -> list[Section]:  # fmt: skip
    ok = summary is not None

    def calc(v: Decimal) -> Decimal | None:
        return v if ok else None

    pots: dict[bool, list[Decimal]] = {True: [], False: []}  # is a stock -> added amounts
    for (y, _), (iid, amount) in tax.sale_log.items():
        if y == year:
            pots[instruments[iid].type is InstrumentType.STOCK].append(amount)
    sales = []
    for name, values in (("stock", pots[True]), ("fund", pots[False])):
        gains, losses = _sum(v for v in values if v > 0), -_sum(v for v in values if v < 0)
        sales += [
            Row(f"{name}_gains", calc(gains)),
            Row(f"{name}_losses", calc(losses)),
            Row(f"{name}_net", calc(gains - losses)),
        ]

    caused = {f"{pid}:{e.sequence}" for e in dividends}
    dividend_taxes = [t for t in taxes if t.causation_id in caused]
    gross = _sum(e.gross.amount for e in dividends)
    withheld = _sum(e.withholding.amount for e in dividends)
    german = _sum(_signed(t) for t in dividend_taxes)
    paid = _entered(dividends, unverified, pid)
    german_source = _tax_source(dividends, dividend_taxes, unverified, pid)
    net_source = paid if german_source == BROKER else ESTIMATE
    income = [
        Row("dividends_gross", gross, paid),
        Row("dividends_withholding", withheld, paid),
        Row("dividends_tax", german, german_source),
        Row("dividends_net", gross - withheld - german, net_source),
    ]
    if interest:
        amount = _sum(e.amount.amount for e in interest)
        income.append(Row("interest", amount, _entered(interest, unverified, pid)))
    income.append(Row("other_taxable", summary.other_income if ok else None))

    def source(of_kind: list[TaxPaid | TaxRefund]) -> str:
        # the entered KapESt covers the other kinds, which are levied on it
        if _tax_source([*sold, *dividends, *interest], taxes, unverified, pid) == ESTIMATE:
            return ESTIMATE
        return _entered(of_kind, unverified, pid)

    withheld_rows = []
    for kind, key in (("kapest", "kapest"), ("soli", "soli"), ("kist", "church_tax")):
        of_kind = [t for t in taxes if isinstance(t, TaxPaid | TaxRefund) and t.kind == kind]
        withheld_rows.append(Row(key, _sum(_signed(t) for t in of_kind), source(of_kind)))

    used = summary.allowance_used if ok else None
    allowance = [
        Row("allowance_total", summary.allowance if ok else None),
        Row("allowance_used", used),
        Row("allowance_unused", summary.allowance - used if ok else None),
    ]
    carry = [
        Row("stock_loss_carry", summary.stock_loss_carry_out if ok else None),
        Row("other_loss_carry", summary.other_loss_carry_out if ok else None),
    ]

    taxable = ZERO
    for r in records:
        inst = instruments[r.instrument_id]
        rate = TEILFREISTELLUNG[inst.fund_type or FundType.OTHER]  # § 20 InvStG
        taxable += _sum(round_cents(v * (1 - rate)) for _, v in r.lots)
    vorab_rows = [
        Row("vorab_amount", _sum(r.amount.amount for r in records)),
        Row("vorab_taxable", taxable),
    ]
    # Before ``BROKER_DEBIT_FROM`` the tax was booked with the year turn, if any was due.
    if records and (year - 1 >= BROKER_DEBIT_FROM or debit):
        vorab_rows.append(
            Row(
                "vorab_debited",
                _sum(_signed(t) for t in debit) if debit else None,
                _entered(debit, unverified, pid),
            )
        )
    return [
        Section("sales", sales),
        Section("income", income),
        Section("withheld", withheld_rows),
        Section("allowance", allowance),
        Section("carry", carry),
        Section("vorab", vorab_rows),
    ]


def _countries(
    dividends: list[DividendPaid], instruments: dict[str, Instrument], unverified: set[int]
) -> list[Country]:
    """Foreign withholding tax per source country, with the creditable part per dividend
    (§ 32d Abs. 5 Satz 1 EStG: at most 25 % and at most the treaty rate) and the part withheld
    above the treaty rate, to be reclaimed from the source state."""
    out: dict[tuple[str, bool], Country] = {}
    for e in dividends:
        w = e.withholding.amount
        if w <= 0:
            continue
        inst = instruments[e.instrument_id]
        fund = inst.type is InstrumentType.ETF
        country = inst.dividend_country
        key = (country or "", fund)
        rule = None if fund else rule_for(country, e.event_time.year)
        row = out.get(key)
        if row is None:
            row = out[key] = Country(country, fund)
            if rule is not None:
                row.creditable = row.reclaimable = ZERO
        row.withheld += w
        if e.source != SOURCE_REAL or e.sequence in unverified:
            row.source = ESTIMATE
        if rule is not None and row.creditable is not None and row.reclaimable is not None:
            g = e.gross.amount
            rate = rules_for(e.event_time.year).kapest_rate
            row.creditable += creditable_withholding(rule, g, w, rate)
            row.reclaimable += max(w - round_cents(g * rule.treaty_rate), ZERO)
    return [out[k] for k in sorted(out)]


def _outlook(
    engine: Engine, store: MarketStore, pid: str, year: int, today: date,
    events: list[LedgerEvent],
) -> Decimal | None:  # fmt: skip
    """The Vorabpauschale *for* ``year``: booked at the turn of the year, else the forecast."""
    records = [e for e in events if isinstance(e, Vorabpauschale) and e.year == year]
    if records:
        return _sum(r.amount.amount for r in records) or None
    for item in vorab.status(engine, store, pid, today):
        if item.year == year and item.complete and item.state != "not_modelled":
            return item.vorabpauschale or None
    return None


# -- the new year ------------------------------------------------------------------------------
@dataclass
class NewYear:
    """The Freistellungsauftrag of the running year at this broker."""

    year: int
    amount: Decimal  # as it applies now
    maximum: Decimal  # the whole Sparer-Pauschbetrag (§ 20 Abs. 9 EStG)
    confirmed: bool
    stock_loss_carry: Decimal | None  # carried over from last year
    other_loss_carry: Decimal | None


def _allowance_here(cfg: SimConfig, year: int) -> tuple[Decimal, Decimal]:
    """(Freistellungsauftrag at this broker in ``year``, the whole Sparer-Pauschbetrag)."""
    rules = rules_for(year)
    full = rules.pauschbetrag_joint if cfg.joint else rules.pauschbetrag_single
    earlier = [a for y, a in cfg.allowance_by_year if y <= year]
    amount = earlier[-1] if earlier else full * cfg.freistellungsauftrag_share
    return round_cents(min(amount, full)), full


def new_year(sim: Simulator, portfolio_id: str, today: date, report: Report) -> NewYear:
    cfg = sim.config(portfolio_id)
    amount, full = _allowance_here(cfg, today.year)
    return NewYear(
        today.year,
        amount,
        full,
        today.year in dict(cfg.allowance_by_year),
        report.stock_loss_carry,
        report.other_loss_carry,
    )


def needs_reminder(sim: Simulator, portfolio_id: str, today: date) -> bool:
    """In January, for a depot that ran last year and has no confirmation for this one."""
    return (
        today.month == 1
        and available(sim, portfolio_id, today.year - 1, today)
        and today.year not in dict(confirmations.confirmed(sim.db, portfolio_id))
    )


def confirm(
    engine: Engine, store: MarketStore, portfolio_id: str, year: int, amount: Decimal, today: date
) -> None:
    """Record the Freistellungsauftrag at this broker for the running year; estimated taxes of
    the year are settled with it. ``ValueError`` with a message key when it cannot be."""
    sim = Simulator(LedgerService(engine), store, engine)
    if year != today.year or not available(sim, portfolio_id, year - 1, today):
        raise ValueError("tax_year.not_available")
    current, full = _allowance_here(sim.config(portfolio_id), year)
    if not amount.is_finite() or not ZERO <= amount <= full or amount != round_cents(amount):
        raise ValueError("tax_year.invalid_amount")
    before = dict(confirmations.confirmed(engine, portfolio_id))
    changed = amount != current
    confirmations.store(engine, portfolio_id, year, amount)
    last = sim.last_day(portfolio_id)
    assert last is not None
    if changed and last.year >= year:
        from foliosimlab.app.real_booking import RealBookingError, RealBookings

        try:
            RealBookings(sim, store).resettle(portfolio_id, date(year, 1, 1))
        except RealBookingError:
            confirmations.restore(engine, portfolio_id, before)
            raise ValueError("tax_year.not_modelled") from None
        # The alternatives follow the depot's allowance: the next run simulates them again.
        for shadow in admin.shadow_ids_of(engine, portfolio_id):
            admin.reset_run(engine, shadow)
