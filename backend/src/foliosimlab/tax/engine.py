"""Deterministic German capital-income tax settlement over ledger events.

``TaxEngine.process(event)`` is fed the (tax-free) ledger events in order and
returns the ``TaxPaid``/``TaxRefund``/``Vorabpauschale`` events (sequence 0, to be
recorded by the caller) that bring the tax withheld in the current tax year to the
cumulative liability, as a German custodian bank does. A tax year is the
calendar year of ``event_time`` as given. At a year change the Sparer-
Pauschbetrag usage resets and unused loss pots carry forward.

Not modelled (each raises a queryable :class:`TaxFlag`, never a silent guess):
Vorabpauschale without a fund price source or Basiszins, withholding tax of unknown source country
or inside funds, pre-2018 fund taxation,
order fees that cannot be attributed to their order, unknown fund type, tax rules beyond the table.

Corporate actions: a cash merger (Barabfindung) and a delisting settled at a price are
sales (§ 20 Abs. 2 Satz 1 Nr. 1, Abs. 4 EStG) and realise gains/losses like a ``Sell``
(stocks: stock pot; funds: after Teilfreistellung). A worthless delisting realises the loss
the same way, without a flag: the 20,000 EUR annual cap of § 20 Abs. 6 Satz 6 EStG (tax years
from 2020) was repealed by Art. 3 Nr. 25 Buchst. e Doppelbuchst. bb JStG 2024 (BGBl. 2024 I
Nr. 387), applicable in all open cases (§ 52 Abs. 28 EStG); before 2020 no cap existed.
A spin-off (Abspaltung) is
tax neutral when the cost basis is split (§ 20 Abs. 4a Satz 7 EStG); fund or non-EUR cases
are flagged (``spin_off_conditions_not_modelled``) because the conditions are not verified.
A stock-for-stock merger (Aktientausch) is tax neutral for the share part: the new shares take
the place of the old ones at their acquisition cost and date (§ 20 Abs. 4a Satz 1 EStG; BMF
letter "Einzelfragen zur Abgeltungsteuer", section on Anteilstausch, Rz. not verified offline).
Cash received in addition (also the settlement of fractional entitlements, treated alike) is
income under § 20 Abs. 1 Nr. 1 EStG (§ 20 Abs. 4a Satz 2 EStG), pot "other",
no cost netting. Fund or non-EUR lots, and the Satz 1 condition that Germany's taxing
right is kept, are not verified and flagged (``stock_merger_conditions_not_modelled``).

Foreign withholding tax (§ 32d Abs. 5 EStG, § 43a Abs. 3 EStG): the withholding
recorded on a stock dividend whose source country has a rule in
``tax.withholding`` is credited up to the treaty rate and at most 25 % of that
dividend (§ 32d Abs. 5 Satz 1); the credits q accumulate in a per-year pot and
enter the cumulative Kapitalertragsteuer (e - 4q) / (4 + k) (§ 32d Abs. 1
Satz 4; Soli and church tax follow). With church tax k a credit of q therefore
lowers the Kapitalertragsteuer by 4q / (4 + k), not by q. A
credit that finds no tax (e.g. dividend inside the Sparer-Pauschbetrag) waits
in the pot for later tax of the same year and lapses at the year end; the
excess over the treaty rate is not refunded (flag ``withholding_refund_not_modelled``).

Vorabpauschale (§ 18 InvStG): at the first event or trading day of a year the
previous year's Vorabpauschale of every fund lot is computed from the fund
prices (``fund_prices``), taxed like other income after Teilfreistellung
(§ 20 InvStG) and recorded on the lot; a later sale subtracts the recorded
amount from the gain (§ 19 Abs. 1 InvStG). Each calculation is returned as a
``Vorabpauschale`` event per fund, to be recorded like the taxes; a replay gets
these records (``booked``) and applies them without reading prices again (#304).
Real depot (``broker_debits_vorab``): the broker debits the tax on the Vorabpauschale itself,
so from calendar year ``BROKER_DEBIT_FROM`` on the engine records the amounts per lot but emits
no tax events; the investor records what the broker took (``app.real_booking``). A year whose
estimate is already booked keeps it. Until and unless money is recorded, no later loss refunds
the part that was never debited.

Opening positions (``TransferIn``, an existing depot taken over): a later sale deducts the
given average acquisition cost (§ 20 Abs. 4 Satz 1 EStG), one lot per position, so FIFO
(§ 20 Abs. 4 Satz 7 EStG) cannot order purchases inside it (flag
``opening_cost_basis_averaged``; unknown date: ``opening_acquisition_date_unknown``). Not
modelled and flagged: Vorabpauschalen taxed and distributions received before the take-over
(§ 18, § 19 InvStG; ``opening_prior_vorabpauschale_not_modelled``), grandfathered purchases
before 2009 (§ 52 Abs. 28 Satz 11 EStG; ``pre_2009_acquisition_not_modelled``) and pre-2018
fund units (§ 56 InvStG; ``pre_2018_fund_taxation_not_modelled``). Loss pots and allowance
already used before the take-over are not entered: the start year begins with a full
allowance and empty pots.

Non-EUR amounts raise :class:`TaxNotModelled` (no FX in v1).
"""

from collections.abc import Callable, Iterable
from copy import copy
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import NamedTuple

from foliosimlab.core.events import (
    SOURCE_REAL,
    TAX_BOOKINGS,
    Buy,
    CashMerger,
    Delisting,
    DividendPaid,
    Fee,
    InterestPaid,
    LedgerEvent,
    Sell,
    SpinOff,
    Split,
    StockMerger,
    TaxPaid,
    TaxRefund,
    TransferIn,
    Vorabpauschale,
    effective_day,
)
from foliosimlab.core.instruments import FundType, Instrument, InstrumentType
from foliosimlab.core.ledger import LedgerState, Lot, RealisedLot
from foliosimlab.core.money import Money, round_cents
from foliosimlab.tax.profile import TaxProfile
from foliosimlab.tax.rules import (
    BASISERTRAG_FACTOR,
    FUND_REGIME_FROM,
    TEILFREISTELLUNG,
    TaxYearRules,
    basiszins_for,
    rules_for,
)
from foliosimlab.tax.withholding import WithholdingRule
from foliosimlab.tax.withholding import rule_for as withholding_rule

EUR = "EUR"
ZERO = Decimal(0)
BROKER_DEBIT_FROM = 2026  # first calendar year whose debit a real depot waits for (#404)


def vorab_cause(portfolio_id: str, year: int) -> str:
    """``causation_id`` of the tax events on the Vorabpauschale of ``year``."""
    return f"{portfolio_id}:vorabpauschale:{year}"


VORABPAUSCHALE = "vorabpauschale_not_modelled"  # no fund price source or no Basiszins for the year
WITHHOLDING_CREDIT = "withholding_credit_not_modelled"  # unknown country / inside a fund
WITHHOLDING_REFUND = "withholding_refund_not_modelled"  # withheld above the treaty rate
PRE_2018_FUND = "pre_2018_fund_taxation_not_modelled"
FEES_IN_COST = "fees_in_acquisition_cost_not_modelled"  # fee not attributable to an order
# A fund distribution booked in a later year than its ex-date counts in the booking year;
# the Vorabpauschale already settled for the ex-date's year (§ 18 Abs. 1 InvStG) is kept.
LATE_DISTRIBUTION = "late_distribution_year_not_modelled"
FUND_TYPE_UNKNOWN = "fund_type_unknown_no_teilfreistellung"
RULES_EXTRAPOLATED = "tax_rules_extrapolated"
SPIN_OFF_CONDITIONS = "spin_off_conditions_not_modelled"
STOCK_MERGER_CONDITIONS = "stock_merger_conditions_not_modelled"
OPENING_AVERAGED = "opening_cost_basis_averaged"
OPENING_DATE_UNKNOWN = "opening_acquisition_date_unknown"
OPENING_PRIOR_VORAB = "opening_prior_vorabpauschale_not_modelled"
OPENING_NOT_TRADABLE = "opening_position_not_tradable"
PRE_2009 = "pre_2009_acquisition_not_modelled"


# The price used for the start of the year is dated after ``START_PRICE_LATEST`` (#302). The
# flag's ``tax_year`` is the calendar year of the Vorabpauschale, the one lacking the price.
VORAB_START_LATE = "vorabpauschale_start_price_late"
# (month, day): the latest first price of a year that passes as the price "zu Beginn des
# Kalenderjahres" (§ 18 Abs. 1 Satz 2 InvStG). Project threshold, not a legal limit.
START_PRICE_LATEST = (1, 10)


class FundYear(NamedTuple):
    """Value per unit of a fund in a calendar year."""

    start: Decimal  # at the first trading day with a price
    end: Decimal  # at the last trading day
    start_day: date  # date of the price behind ``start``


def vorab_awaits_debit(record: Vorabpauschale) -> bool:
    """Whether a booked record leaves a debit of the broker to record: an amount above 0, or a
    fund without a usable start price, whose 0 or amount says nothing about the debit (#404)."""
    day = record.start_price_day
    return record.amount.amount > 0 or day is None or day > date(record.year, *START_PRICE_LATEST)


class LotAssessment(NamedTuple):
    lot: Lot
    prices: FundYear
    distributed: Decimal  # this year's distributions on the lot


# ``None`` when a price is missing (stops the step, no invented prices).
FundPrices = Callable[[str, int], FundYear | None]


class TaxNotModelled(ValueError):
    """A case the engine cannot tax without guessing; the step must stop."""


class FundPriceMissing(TaxNotModelled):
    """No fund price for the Vorabpauschale of ``year`` (§ 18 Abs. 1 InvStG); the text is a
    message key with instrument and year."""

    def __init__(self, instrument_id: str, year: int) -> None:
        super().__init__(f"sim.vorab_price_missing:{instrument_id}:{year}")
        self.instrument_id, self.year = instrument_id, year


@dataclass(frozen=True, slots=True)
class TaxFlag:
    code: str  # UI message key: ``tax.flag.<code>``
    tax_year: int
    sequence: int  # ledger sequence of the affected event
    instrument_id: str | None = None


@dataclass(frozen=True, slots=True)
class YearSummary:
    year: int
    stock_pnl: Decimal
    other_income: Decimal
    allowance: Decimal
    allowance_used: Decimal
    stock_loss_carry_out: Decimal
    other_loss_carry_out: Decimal
    kapest: Decimal
    soli: Decimal
    church_tax: Decimal


@dataclass(slots=True)
class _Year:
    year: int
    rules: TaxYearRules
    stock: Decimal = ZERO  # net stock gains(+)/losses(-) this year
    other: Decimal = ZERO  # net other income after Teilfreistellung
    credit: Decimal = ZERO  # creditable foreign withholding tax q of this year
    # Credit deducted from the rounded tax: no church tax, or dividends booked before the #235 fix.
    booked_credit: Decimal = ZERO
    paid: dict[str, Decimal] = field(
        default_factory=lambda: {"kapest": ZERO, "soli": ZERO, "kist": ZERO}
    )
    # Tax counted in ``paid`` that the broker has not (or not fully) debited, per kind.
    undebited: dict[str, Decimal] = field(default_factory=dict)


def creditable_withholding(
    rule: WithholdingRule, gross: Decimal, withheld: Decimal, kapest_rate: Decimal
) -> Decimal:
    """Creditable part of the foreign withholding tax on one dividend.

    § 32d Abs. 5 Satz 1 EStG: at most 25 % foreign tax on the single dividend (``kapest_rate``)
    and, by the treaty, at most the treaty rate; never more than was withheld.
    """
    return min(withheld, round_cents(gross * min(rule.treaty_rate, kapest_rate)))


class TaxEngine:
    def __init__(
        self,
        portfolio_id: str,
        instruments: dict[str, Instrument],
        profile: TaxProfile | None = None,
        fund_prices: FundPrices | None = None,
        split_rules_from: int = 0,  # earlier years: rebuilt as booked up to v1.1.5
        credit_rules_from: date = date.min,  # earlier dividends: credit as booked before #235
        booked: Iterable[LedgerEvent] = (),  # recorded ledger: its Vorabpauschalen are applied
        broker_debits_vorab: bool = False,  # a real depot (module docstring)
    ) -> None:
        booked = list(booked)
        self.broker_debits_vorab = broker_debits_vorab
        self._vorab_taxes = [b for b in booked if isinstance(b, TaxPaid | TaxRefund)]
        self.fund_prices = fund_prices
        self._booked: dict[int, dict[str, Vorabpauschale]] = {}  # year -> fund -> record
        for b in booked:
            if isinstance(b, Vorabpauschale):
                self._booked.setdefault(b.year, {})[b.instrument_id] = b
        self.split_rules_from = split_rules_from
        self.credit_rules_from = credit_rules_from
        self._locked: set[str] = set()  # opening positions marked not tradable
        self._vorab_year: int | None = None  # last year whose Vorabpauschale is settled up to
        self._last_seq = 0
        self._taxed: dict[int, Decimal] = {}  # lot_id -> Vorabpauschale already taxed (§ 19 Abs. 1)
        self._dist: dict[int, Decimal] = {}  # lot_id -> distributions per unit, current year
        self._received: dict[int, date] = {}  # lot_id -> day of the merger/spin-off
        self.profile = profile or TaxProfile()
        self.instruments = instruments
        self.flags: list[TaxFlag] = []
        self._state = LedgerState(portfolio_id, allow_negative_cash=True)
        self._stock_cf = ZERO  # loss pots carried into the current year (positive amounts)
        self._other_cf = ZERO
        self._cur: _Year | None = None
        self.summaries: list[YearSummary] = []  # closed years
        # What each sold lot added to its pot (a fund after Teilfreistellung), by (tax year,
        # index of the realised lot): the gains and losses behind the pot's net figure.
        self.sale_log: dict[tuple[int, int], tuple[str, Decimal]] = {}

    def fork(self) -> "TaxEngine":
        """An independent engine to try out events on; far cheaper than ``deepcopy``.

        Copies what processing changes in place. Lots, realised lots, flags and summaries
        are frozen, and ``LedgerState.apply`` replaces its containers, so those are shared.
        """
        other = copy(self)
        other._state = copy(self._state)
        other._locked = set(self._locked)
        other._taxed, other._dist = dict(self._taxed), dict(self._dist)
        other._received = dict(self._received)
        other._booked = dict(self._booked)
        other.flags, other.summaries = list(self.flags), list(self.summaries)
        other.sale_log = dict(self.sale_log)
        if self._cur is not None:
            other._cur = replace(self._cur, paid=dict(self._cur.paid))
        return other

    def add_expected_distribution(self, instrument_id: str, gross: Decimal, before: date) -> None:
        """Count a distribution that is expected but not booked (a real depot before the broker's
        credit is confirmed, #401) in the running year's Vorabpauschale: distributions reduce the
        Basisertrag (§ 18 Abs. 1 Satz 2 InvStG). Call before :meth:`start_day` settles the year;
        applies to the lots acquired before ``before``.
        """
        lots = [
            x for x in self._state.lots
            if x.instrument_id == instrument_id and x.acquired_at.date() < before
        ]  # fmt: skip
        units = sum((x.quantity for x in lots), ZERO)
        if units <= 0:
            return
        self._dist = dict(self._dist)
        for lot in lots:
            self._dist[lot.lot_id] = self._dist.get(lot.lot_id, ZERO) + gross / units

    # -- queries ---------------------------------------------------------
    def flags_for(self, sequence: int) -> list[TaxFlag]:
        return [f for f in self.flags if f.sequence == sequence]

    def flags_with(self, code: str) -> list[TaxFlag]:
        return [f for f in self.flags if f.code == code]

    def summary(self) -> YearSummary | None:
        """Summary of the current (open) year."""
        return self._compute(self._cur)[0] if self._cur else None

    def summary_for(self, year: int) -> YearSummary:
        """Summary of ``year`` as if it were open now (loss pots carried in); changes nothing.

        :meth:`summary` is the year of the last processed event, which may be an earlier one.
        """
        trial = self.fork()
        trial._roll_year(year)
        assert trial._cur is not None
        return trial._compute(trial._cur)[0]

    # -- processing ------------------------------------------------------
    def run(self, events: list[LedgerEvent]) -> list[LedgerEvent]:
        return [t for e in events for t in self.process(e)]

    def start_day(self, day: date) -> list[LedgerEvent]:
        """Settle the Vorabpauschale due at the start of ``day``'s year (idempotent per year)."""
        return self._vorab_roll(day.year, datetime.combine(day, time(0), tzinfo=UTC))

    def process(self, e: LedgerEvent) -> list[LedgerEvent]:
        n_real = len(self._state.realised)
        if isinstance(e, TAX_BOOKINGS):
            raise TaxNotModelled("input ledger must not already contain tax events")
        out = self._vorab_roll(e.event_time.year, e.event_time)
        self._last_seq = e.sequence
        pre = (
            {x.lot_id: x.quantity for x in self._state.lots}
            if isinstance(e, Sell | Delisting | CashMerger)
            else {}
        )
        return out + self._process(e, n_real, pre)

    def _process(self, e: LedgerEvent, n_real: int, pre: dict[int, Decimal]) -> list[LedgerEvent]:
        # The mirror state sees only tax-free events but takes their ledger sequence, so lot
        # ids are the ledger's: ``Vorabpauschale`` records name lots that way, and the ids must
        # not depend on which events this engine was fed. An unsequenced trial event (net
        # liquidation value) is numbered after the last one.
        before = list(self._state.realised)
        cash_before = self._state.cash.get(e.currency, ZERO) if isinstance(e, StockMerger) else ZERO
        lot_ids = {x.lot_id for x in self._state.lots}
        # A booking on a past day has a later sequence than events that follow it in time.
        sequence = e.sequence or self._state.last_sequence + 1
        self._state.apply(replace(e, sequence=sequence))
        if isinstance(e, SpinOff | StockMerger):
            day = effective_day(e)
            self._received |= {x.lot_id: day for x in self._state.lots if x.lot_id not in lot_ids}
        year = e.event_time.year
        self._roll_year(year)
        assert self._cur is not None
        cur = self._cur
        if cur.rules.year != year:
            self._flag(RULES_EXTRAPOLATED, e)

        taxable = False
        match e:
            case TransferIn():
                self._opening_flags(e)
            case Buy() if self._is_fund(e.instrument_id):
                self._fund_flags(e, e.instrument_id)
            case Fee(instrument_id=iid) if iid is not None:
                if not self._state.fee_attributed:
                    self._flag(FEES_IN_COST, e, iid)
                else:
                    # Buy fee: ledger added it to the lot cost, nothing is taxed now. Sell fee:
                    # proceeds shrink (§ 20 Abs. 4 Satz 1 EStG, BMF Einzelfragen zur
                    # Abgeltungsteuer Rz. 92 f.); the gain was already settled, so book the
                    # (negative) change per lot (fund: before Teilfreistellung) and re-settle.
                    for i, (old, new) in enumerate(zip(before, self._state.realised, strict=True)):
                        if new.proceeds != old.proceeds:
                            diff = new.proceeds - old.proceeds
                            added = self._add(cur, new.instrument_id, diff, e)
                            self._log_sale(cur, i, new.instrument_id, added)
                            taxable = True
            case SpinOff():
                # § 20 Abs. 4a Satz 7 EStG: no income; the ledger already split the cost basis.
                for iid in (e.instrument_id, e.child_instrument_id):
                    if self._is_fund(iid):
                        self._flag(SPIN_OFF_CONDITIONS, e, iid)
                if any(
                    x.currency != EUR
                    for x in self._state.lots
                    if x.instrument_id in (e.instrument_id, e.child_instrument_id)
                ):
                    self._flag(SPIN_OFF_CONDITIONS, e, e.instrument_id)
            case Split() if year >= self.split_rules_from:
                self._split_distributions(e)
            case StockMerger():
                for iid in (e.instrument_id, e.new_instrument_id):
                    if self._is_fund(iid):
                        self._flag(STOCK_MERGER_CONDITIONS, e, iid)
                if any(x.currency != EUR for x in self._state.lots
                       if x.instrument_id == e.new_instrument_id):  # fmt: skip
                    self._flag(STOCK_MERGER_CONDITIONS, e, e.instrument_id)
                cash = self._state.cash.get(e.currency, ZERO) - cash_before
                if cash > 0:
                    self._need_eur(e.currency)
                    cur.other += cash
                    taxable = True
            case Sell() | Delisting() | CashMerger():
                for i, r in enumerate(self._state.realised[n_real:], n_real):
                    self._need_eur(r.currency)
                    added = self._add(cur, r.instrument_id, r.pnl - self._untax(r, pre), e)
                    self._log_sale(cur, i, r.instrument_id, added)
                self._fund_flags(e, e.instrument_id)
                taxable = True
            case DividendPaid():
                self._need_eur(e.gross.currency)
                if e.withholding.amount > 0:
                    self._credit_withholding(cur, e)
                self._add(cur, e.instrument_id, e.gross.amount, e, dividend=True)
                self._record_distribution(e)
                self._fund_flags(e, e.instrument_id)
                taxable = True
            case InterestPaid(amount=a):
                self._need_eur(a.currency)
                cur.other += a.amount
                taxable = True
        return self._settle(e.sequence, e.event_time) if taxable else []

    # -- internals -------------------------------------------------------
    def _inst(self, instrument_id: str) -> Instrument:
        try:
            return self.instruments[instrument_id]
        except KeyError:
            raise TaxNotModelled(f"unknown instrument {instrument_id}") from None

    def _is_fund(self, instrument_id: str) -> bool:
        return self._inst(instrument_id).type is InstrumentType.ETF

    @staticmethod
    def _need_eur(currency: str) -> None:
        if currency != EUR:
            raise TaxNotModelled(f"{currency} amounts need FX conversion (not modelled)")

    def _flag(self, code: str, e: LedgerEvent, instrument_id: str | None = None) -> None:
        f = TaxFlag(code, e.event_time.year, e.sequence, instrument_id)
        if f not in self.flags:
            self.flags.append(f)

    def _credit_withholding(self, cur: _Year, e: DividendPaid) -> None:
        """Add the creditable part of the withholding to the year's credit pot.

        § 32d Abs. 5 Satz 1 EStG: at most 25 % foreign tax on the single dividend (and, by the
        treaty, at most the treaty rate). The limit applies before the church tax reduction of
        Abs. 1 Satz 4. Dividends before ``credit_rules_from`` were booked before the #235 fix,
        which deducted the credit in full; they keep that so replay equals the ledger.
        """
        inst = self._inst(e.instrument_id)
        rule = withholding_rule(inst.dividend_country, e.event_time.year)
        if rule is None or self._is_fund(e.instrument_id):
            self._flag(WITHHOLDING_CREDIT, e, e.instrument_id)
            return
        w, g = e.withholding.amount, e.gross.amount
        credit = creditable_withholding(rule, g, w, cur.rules.kapest_rate)
        # Without church tax q is deducted after rounding, as always (same result by the law).
        if e.event_time.date() < self.credit_rules_from or not self.profile.church_tax_rate:
            cur.booked_credit += credit
        else:
            cur.credit += credit
        if w > rule.treaty_rate * g:
            self._flag(WITHHOLDING_REFUND, e, e.instrument_id)

    def _opening_flags(self, e: TransferIn) -> None:
        iid = e.instrument_id
        self._need_eur(e.cost.currency)
        self._flag(OPENING_AVERAGED, e, iid)
        if not e.tradable:
            self._locked.add(iid)
            self._flag(OPENING_NOT_TRADABLE, e, iid)
        day = e.acquired_on
        if day is None:
            self._flag(OPENING_DATE_UNKNOWN, e, iid)
        elif day.year < 2009:
            self._flag(PRE_2009, e, iid)
        if self._is_fund(iid):
            self._flag(OPENING_PRIOR_VORAB, e, iid)
            if day is not None and day.year < 2018:
                self._flag(PRE_2018_FUND, e, iid)
            self._fund_flags(e, iid)

    def _fund_flags(self, e: LedgerEvent, iid: str) -> None:
        inst = self._inst(iid)
        if inst.type is not InstrumentType.ETF:
            return
        if e.event_time.year < 2018:
            self._flag(PRE_2018_FUND, e, iid)
        if inst.fund_type is None:
            self._flag(FUND_TYPE_UNKNOWN, e, iid)

    def _log_sale(self, cur: _Year, index: int, iid: str, added: Decimal) -> None:
        _, before = self.sale_log.get((cur.year, index), (iid, ZERO))
        self.sale_log[cur.year, index] = (iid, before + added)

    def _add(
        self, cur: _Year, iid: str, amount: Decimal, e: LedgerEvent, dividend: bool = False
    ) -> Decimal:
        inst = self._inst(iid)
        if inst.type is InstrumentType.STOCK:
            if dividend:
                cur.other += amount
            else:
                cur.stock += amount
            return amount
        # Fund: Teilfreistellung applies to gains and losses alike (§ 16, § 20 InvStG).
        ft = inst.fund_type or FundType.OTHER
        rate = TEILFREISTELLUNG[ft] if cur.rules.fund_regime_2018 else ZERO
        taxable = round_cents(amount * (1 - rate))
        cur.other += taxable
        return taxable

    # -- Vorabpauschale (§ 18, § 19 InvStG) --------------------------------------
    def _untax(self, r: RealisedLot, pre: dict[int, Decimal]) -> Decimal:
        """Vorabpauschale already taxed on the sold part of a lot (§ 19 Abs. 1 InvStG)."""
        taxed = self._taxed.get(r.lot_id, ZERO)
        if not taxed:
            return ZERO
        part = (
            taxed
            if r.quantity == pre[r.lot_id]
            else round_cents(taxed * r.quantity / pre[r.lot_id])
        )
        self._taxed[r.lot_id] = taxed - part
        return part

    def _record_distribution(self, e: DividendPaid) -> None:
        if not self._is_fund(e.instrument_id):
            return
        if e.vorab_year is not None and e.vorab_year != e.event_time.year:
            return  # deducted in that year already (:meth:`add_expected_distribution`)
        if e.per_unit is not None:  # booked late: the lots held before the ex-date
            assert e.acquired_before is not None
            if e.acquired_before.year < e.event_time.year:
                self._flag(LATE_DISTRIBUTION, e, e.instrument_id)
            for lot in self._state.lots:
                if (lot.instrument_id == e.instrument_id
                        and lot.acquired_at.date() < e.acquired_before
                        # not received from another share on or after the ex-date
                        and self._received.get(lot.lot_id, date.min)
                        < e.acquired_before):  # fmt: skip
                    self._dist[lot.lot_id] = self._dist.get(lot.lot_id, ZERO) + e.per_unit
            return
        qty = self._state.position(e.instrument_id)
        if qty > 0:
            for lot in self._state.lots:
                if lot.instrument_id == e.instrument_id:
                    self._dist[lot.lot_id] = self._dist.get(lot.lot_id, ZERO) + e.gross.amount / qty

    def _split_distributions(self, e: Split) -> None:
        """Restate this year's distributions per unit on the post-split units, so they are
        multiplied by quantities on the same basis (§ 18 Abs. 1 Satz 3 InvStG)."""
        for lot in self._state.lots:
            if (
                lot.instrument_id == e.instrument_id
                and lot.lot_id in self._dist
                and (e.acquired_before is None or lot.acquired_at.date() < e.acquired_before)
            ):
                self._dist[lot.lot_id] *= Decimal(e.denominator) / e.numerator

    def _vorab_roll(self, year: int, at: datetime) -> list[LedgerEvent]:
        """Settle the Vorabpauschale of every finished year before ``year`` (§ 18 Abs. 3 InvStG:
        deemed received on the first trading day of the following year)."""
        last, self._vorab_year = self._vorab_year, max(year, self._vorab_year or year)
        out: list[LedgerEvent] = []
        for y in range(last if last is not None else year, year):
            when = at if y + 1 == year else datetime(y + 1, 1, 1, tzinfo=UTC)
            records, added = self._vorab_for_year(y, when)
            out += records
            if added:
                taxes = self._settle(f"vorabpauschale:{y}", when)
                out += [] if self._debited_by_broker(y, taxes) else taxes
        return out

    def _debited_by_broker(self, y: int, taxes: list[LedgerEvent]) -> bool:
        """Whether the tax on the Vorabpauschale of ``y`` is the broker's to debit; if so, note
        how much of the estimate no recorded debit covers."""
        if not self.broker_debits_vorab or y < BROKER_DEBIT_FROM:
            return False
        cause = vorab_cause(self._state.portfolio_id, y)
        booked = [t for t in self._vorab_taxes if t.causation_id == cause]
        if any(t.source != SOURCE_REAL for t in booked):  # estimate booked before #404
            return False
        cur = self._cur
        assert cur is not None
        for t in taxes:
            assert isinstance(t, TaxPaid | TaxRefund)
            cur.undebited[t.kind] = t.amount.amount
        for t in booked:
            assert isinstance(t, TaxPaid | TaxRefund)
            sign = 1 if isinstance(t, TaxPaid) else -1
            cur.undebited[t.kind] = cur.undebited.get(t.kind, ZERO) - sign * t.amount.amount
        return True

    def assess_year(self, y: int, prices: FundPrices) -> dict[str, list[LotAssessment] | str]:
        """The Vorabpauschale of year ``y`` per fund as of the events processed so far, with
        ``prices``; changes nothing. A fund that cannot be calculated gets a reason instead,
        also one whose year is booked from a late start price."""
        trial = self.fork()
        trial.start_day(date(y, 1, 1))  # earlier years are settled; distributions are ``y``'s
        trial.fund_prices = prices
        zins = basiszins_for(y)
        out: dict[str, list[LotAssessment] | str] = {}
        funds = [x for x in trial._state.lots if trial._is_fund(x.instrument_id)]
        for iid in sorted({x.instrument_id for x in funds}):
            lots = [x for x in funds if x.instrument_id == iid]
            if zins is None:
                out[iid] = "basiszins"
            elif trial._inst(iid).fund_type is None:
                out[iid] = "fund_type"
            elif any(x.currency != EUR for x in lots):
                out[iid] = "currency"
            elif (found := prices(iid, y)) is None:
                out[iid] = "price"
            elif found.start_day > date(y, *START_PRICE_LATEST):
                out[iid] = "price_history"
            else:
                out[iid] = [
                    LotAssessment(x, found, trial._dist.get(x.lot_id, ZERO) * x.quantity)
                    for x in lots
                ]
        return out

    def vorab_amounts(
        self, y: int, lots: list[LotAssessment]
    ) -> dict[int, Decimal]:  # § 18 Abs. 1-2 InvStG, the formula of the booking itself
        """Vorabpauschale per lot id of one fund's assessed ``lots``."""
        trial = self.fork()
        trial.fund_prices = lambda iid, year: lots[0].prices
        zins = basiszins_for(y)
        assert zins is not None
        dist = {a.lot.lot_id: a.distributed / a.lot.quantity for a in lots}
        records = trial._assess(
            y, datetime(y, 12, 31, tzinfo=UTC), max(zins, ZERO), [a.lot for a in lots], dist
        )
        return dict(records[lots[0].lot.instrument_id].lots)

    def tax_on_income(self, year: int, income: Decimal, allowance_share: Decimal) -> Decimal:
        """Tax (KapESt, Soli, KiSt) that fund income of ``income`` (after Teilfreistellung)
        causes at the start of ``year``, with ``allowance_share`` of the Sparer-Pauschbetrag
        (§ 20 Abs. 9 EStG) here and the loss pots carried in (§ 20 Abs. 6 EStG)."""
        trial = self.fork()
        trial.profile = replace(
            self.profile, freistellungsauftrag_share=allowance_share, allowance_by_year=()
        )
        trial._roll_year(year)
        assert trial._cur is not None
        cur = trial._cur

        def total() -> Decimal:
            s = trial._compute(cur)[0]
            return s.kapest + s.soli + s.church_tax

        before = total()
        cur.other += income
        return total() - before

    def _vorab_for_year(self, y: int, at: datetime) -> tuple[list[LedgerEvent], bool]:
        """Add the Vorabpauschale of year ``y`` to the open year: from the recorded events if
        the year is booked, else calculated. Returns the events newly calculated (to be
        recorded) and whether income was added."""
        dist, self._dist = self._dist, {}
        funds = [x for x in self._state.lots if self._is_fund(x.instrument_id)]
        if y < FUND_REGIME_FROM or not funds:
            return [], False
        records = self._booked.get(y)
        new: list[LedgerEvent] = []
        if records is None:
            zins = basiszins_for(y)
            if zins is None or self.fund_prices is None:
                for iid in sorted({x.instrument_id for x in funds}):
                    self.flags.append(TaxFlag(VORABPAUSCHALE, y + 1, self._last_seq, iid))
                return [], False
            if zins <= 0:  # § 18 Abs. 1 InvStG: no Basisertrag, hence no Vorabpauschale
                return [], False
            records = self._assess(y, at, zins, funds, dist)
            new = list(records.values())
        self._roll_year(y + 1)
        cur = self._cur
        assert cur is not None
        added = False
        for lot in funds:
            record = records.get(lot.instrument_id)
            if record is None:  # nothing was booked for this fund, so nothing is deducted
                continue
            if record.start_price_day is None:  # no market any more
                self._flag_at(VORABPAUSCHALE, y + 1, lot.instrument_id)
                continue
            if record.start_price_day > date(y, *START_PRICE_LATEST):
                # Also when the result is 0: with one price in the year, gain and tax vanish.
                # The first later price stays in use; none is substituted.
                self._flag_at(VORAB_START_LATE, y, lot.instrument_id)
            vorab = dict(record.lots).get(lot.lot_id, ZERO)
            if vorab == 0:
                continue
            self._taxed[lot.lot_id] = self._taxed.get(lot.lot_id, ZERO) + vorab
            inst = self._inst(lot.instrument_id)
            if inst.fund_type is None:
                self._flag_at(FUND_TYPE_UNKNOWN, y + 1, lot.instrument_id)
            rate = TEILFREISTELLUNG[inst.fund_type or FundType.OTHER]
            cur.other += round_cents(vorab * (1 - rate))  # § 20 InvStG
            added = True
        return new, added

    def _assess(
        self, y: int, at: datetime, zins: Decimal, funds: list[Lot], dist: dict[int, Decimal]
    ) -> dict[str, Vorabpauschale]:
        """§ 18 Abs. 1-2 InvStG: the Vorabpauschale of every fund lot, one record per fund."""
        assert self.fund_prices is not None
        found: dict[str, FundYear | None] = {}
        amounts: dict[str, list[tuple[int, Decimal]]] = {}
        for lot in funds:
            self._need_eur(lot.currency)
            prices = self.fund_prices(lot.instrument_id, y)
            if prices is None and lot.instrument_id not in self._locked:
                raise FundPriceMissing(lot.instrument_id, y)
            found[lot.instrument_id] = prices
            vorab = ZERO
            if prices is not None:
                start, end, _ = prices
                basis = start * lot.quantity * BASISERTRAG_FACTOR * zins
                distributed = dist.get(lot.lot_id, ZERO) * lot.quantity
                gain = (end - start) * lot.quantity
                vorab = max(ZERO, min(basis, gain + distributed) - distributed)
                if (
                    lot.acquired_at.year == y
                ):  # § 18 Abs. 2 InvStG: 1/12 less per full month before purchase
                    vorab = vorab * (13 - lot.acquired_at.month) / 12
                vorab = round_cents(vorab)
            amounts.setdefault(lot.instrument_id, []).append((lot.lot_id, vorab))
        return {
            iid: Vorabpauschale(
                portfolio_id=self._state.portfolio_id,
                event_time=at,
                causation_id=f"{self._state.portfolio_id}:vorabpauschale:{y}",
                instrument_id=iid,
                year=y,
                amount=Money(sum((a for _, a in lots), ZERO), EUR),
                lots=tuple(lots),
                start_price=prices.start if (prices := found[iid]) else None,
                end_price=prices.end if prices else None,
                start_price_day=prices.start_day if prices else None,
            )
            for iid, lots in sorted(amounts.items())
        }

    def _flag_at(self, code: str, year: int, iid: str) -> None:
        f = TaxFlag(code, year, self._last_seq, iid)
        if f not in self.flags:
            self.flags.append(f)

    def _roll_year(self, year: int) -> None:
        if self._cur is not None and self._cur.year == year:
            return
        if self._cur is not None:
            s, stock_out, other_out = self._compute(self._cur)
            self.summaries.append(s)
            self._stock_cf, self._other_cf = stock_out, other_out
        self._cur = _Year(year, rules_for(year))

    def _compute(self, cur: _Year | None) -> tuple[YearSummary, Decimal, Decimal]:
        """Cumulative liability of the year so far.

        § 20 Abs. 6 EStG: stock losses (Satz 4) offset only stock gains, other
        losses offset all positive capital income; unused losses carry forward.

        § 32d Abs. 1 EStG: 25 % of the income (Satz 1), less the creditable foreign tax
        (Satz 2), reduced by 25 % of the church tax on it (Satz 3), hence
        (e - 4q) / (4 + k) (Satz 4) with e the income, q the credit and k the church tax
        rate (Satz 5). Never below zero: unused credit causes no refund (Abs. 5 Satz 3).
        """
        assert cur is not None
        rules, p = cur.rules, self.profile
        stock = cur.stock - self._stock_cf
        stock_out = max(-stock, ZERO)
        stock_net = max(stock, ZERO)
        other = cur.other + stock_net - self._other_cf
        other_out = max(-other, ZERO)
        taxable_before = max(other, ZERO)
        full = rules.pauschbetrag_joint if p.joint else rules.pauschbetrag_single
        confirmed = [a for y, a in sorted(p.allowance_by_year) if y <= cur.year]
        allowance = round_cents(
            min(confirmed[-1], full) if confirmed else full * p.freistellungsauftrag_share
        )  # § 20 Abs. 9 EStG
        used = min(taxable_before, allowance)
        base = taxable_before - used
        # § 32d Abs. 1 Satz 4 EStG / § 43a Abs. 3 EStG: (e - 4q) / (4 + k), written as
        # (25 % * e - q) / (1 + 25 % * k); KiSt = k * Steuer.
        k = p.church_tax_rate
        reduced = max(base * rules.kapest_rate - cur.credit, ZERO)
        kapest = round_cents(reduced / (1 + rules.kapest_rate * k))
        kapest = max(kapest - cur.booked_credit, ZERO)
        soli = round_cents(kapest * rules.soli_rate)  # SolZG § 4
        kist = round_cents(kapest * k)
        s = YearSummary(
            cur.year,
            cur.stock,
            cur.other,
            allowance,
            used,
            stock_out,
            other_out,
            kapest,
            soli,
            kist,
        )
        return s, stock_out, other_out

    def _settle(self, cause: int | str, at: datetime) -> list[LedgerEvent]:
        cur = self._cur
        assert cur is not None
        s = self._compute(cur)[0]
        target = {"kapest": s.kapest, "soli": s.soli, "kist": s.church_tax}
        out: list[LedgerEvent] = []
        for kind, want in target.items():
            want = max(want, cur.undebited.get(kind, ZERO))
            delta = want - cur.paid[kind]
            if delta == 0:
                continue
            cur.paid[kind] = want
            out.append(self._tax_event(self._state.portfolio_id, at, kind, delta, cause))
        return out

    @staticmethod
    def _tax_event(
        pid: str, at: datetime, kind: str, delta: Decimal, cause: int | str
    ) -> LedgerEvent:
        cls = TaxPaid if delta > 0 else TaxRefund
        return cls(
            portfolio_id=pid,
            event_time=at,
            amount=Money(abs(delta), EUR),
            kind=kind,
            causation_id=f"{pid}:{cause}",
        )
