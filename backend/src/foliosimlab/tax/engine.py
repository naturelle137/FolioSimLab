"""Deterministic German capital-income tax settlement over ledger events.

``TaxEngine.process(event)`` is fed the (tax-free) ledger events in order and
returns the ``TaxPaid``/``TaxRefund`` events (sequence 0, to be recorded by
the caller) that bring the tax withheld in the current tax year to the
cumulative liability, as a German custodian bank does. A tax year is the
calendar year of ``event_time`` as given. At a year change the Sparer-
Pauschbetrag usage resets and unused loss pots carry forward.

Not modelled (each raises a queryable :class:`TaxFlag`, never a silent guess):
Vorabpauschale, withholding tax of unknown source country or inside funds, pre-2018 fund taxation,
fees in acquisition cost, unknown fund type, tax rules beyond the table.

Foreign withholding tax (§ 32d Abs. 5 EStG, § 43a Abs. 3 EStG): the withholding
recorded on a stock dividend whose source country has a rule in
``tax.withholding`` is credited up to the treaty rate and up to the German
tax on that dividend; the credits accumulate in a per-year pot and reduce the
cumulative Kapitalertragsteuer (Soli and church tax follow the reduced tax). A
credit that finds no tax (e.g. dividend inside the Sparer-Pauschbetrag) waits
in the pot for later tax of the same year and lapses at the year end; the
excess over the treaty rate is not refunded (flag ``withholding_refund_not_modelled``).
Non-EUR amounts raise :class:`TaxNotModelled` (no FX in v1).
"""

from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal

from foliosimlab.core.events import (
    Buy,
    DividendPaid,
    Fee,
    InterestPaid,
    LedgerEvent,
    Sell,
    TaxPaid,
    TaxRefund,
)
from foliosimlab.core.instruments import FundType, Instrument, InstrumentType
from foliosimlab.core.ledger import LedgerState
from foliosimlab.core.money import Money, round_cents
from foliosimlab.tax.profile import TaxProfile
from foliosimlab.tax.rules import TEILFREISTELLUNG, TaxYearRules, rules_for
from foliosimlab.tax.withholding import rule_for as withholding_rule

EUR = "EUR"
ZERO = Decimal(0)

VORABPAUSCHALE = "vorabpauschale_not_modelled"
WITHHOLDING_CREDIT = "withholding_credit_not_modelled"  # unknown country / inside a fund
WITHHOLDING_REFUND = "withholding_refund_not_modelled"  # withheld above the treaty rate
PRE_2018_FUND = "pre_2018_fund_taxation_not_modelled"
FEES_IN_COST = "fees_in_acquisition_cost_not_modelled"
FUND_TYPE_UNKNOWN = "fund_type_unknown_no_teilfreistellung"
RULES_EXTRAPOLATED = "tax_rules_extrapolated"


class TaxNotModelled(ValueError):
    """A case the engine cannot tax without guessing; the step must stop."""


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
    credit: Decimal = ZERO  # creditable foreign withholding tax accumulated this year
    paid: dict[str, Decimal] = field(
        default_factory=lambda: {"kapest": ZERO, "soli": ZERO, "kist": ZERO}
    )


class TaxEngine:
    def __init__(
        self,
        portfolio_id: str,
        instruments: dict[str, Instrument],
        profile: TaxProfile | None = None,
    ) -> None:
        self.profile = profile or TaxProfile()
        self.instruments = instruments
        self.flags: list[TaxFlag] = []
        self._state = LedgerState(portfolio_id, allow_negative_cash=True)
        self._stock_cf = ZERO  # loss pots carried into the current year (positive amounts)
        self._other_cf = ZERO
        self._cur: _Year | None = None
        self.summaries: list[YearSummary] = []  # closed years

    # -- queries ---------------------------------------------------------
    def flags_for(self, sequence: int) -> list[TaxFlag]:
        return [f for f in self.flags if f.sequence == sequence]

    def flags_with(self, code: str) -> list[TaxFlag]:
        return [f for f in self.flags if f.code == code]

    def summary(self) -> YearSummary | None:
        """Summary of the current (open) year."""
        return self._compute(self._cur)[0] if self._cur else None

    # -- processing ------------------------------------------------------
    def run(self, events: list[LedgerEvent]) -> list[LedgerEvent]:
        return [t for e in events for t in self.process(e)]

    def process(self, e: LedgerEvent) -> list[LedgerEvent]:
        n_real = len(self._state.realised)
        if isinstance(e, TaxPaid | TaxRefund):
            raise TaxNotModelled("input ledger must not already contain tax events")
        # The mirror state counts only tax-free events, so it is fed a local gap-free
        # sequence; flags and ``causation_id`` keep the caller's ledger sequence.
        self._state.apply(replace(e, sequence=self._state.last_sequence + 1))
        year = e.event_time.year
        self._roll_year(year)
        assert self._cur is not None
        cur = self._cur
        if cur.rules.year != year:
            self._flag(RULES_EXTRAPOLATED, e)

        taxable = False
        match e:
            case Buy() if self._is_fund(e.instrument_id):
                self._fund_flags(e, e.instrument_id)
            case Fee(instrument_id=iid) if iid is not None:
                self._flag(FEES_IN_COST, e, iid)
            case Sell():
                for r in self._state.realised[n_real:]:
                    self._need_eur(r.currency)
                    self._add(cur, r.instrument_id, r.pnl, e)
                self._fund_flags(e, e.instrument_id)
                taxable = True
            case DividendPaid():
                self._need_eur(e.gross.currency)
                if e.withholding.amount > 0:
                    self._credit_withholding(cur, e)
                self._add(cur, e.instrument_id, e.gross.amount, e, dividend=True)
                self._fund_flags(e, e.instrument_id, vorab=False)
                taxable = True
            case InterestPaid(amount=a):
                self._need_eur(a.currency)
                cur.other += a.amount
                taxable = True
        return self._settle(e) if taxable else []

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
        """Add the creditable part of the withholding to the year's credit pot."""
        rule = withholding_rule(self._inst(e.instrument_id).dividend_country, e.event_time.year)
        if rule is None or self._is_fund(e.instrument_id):
            self._flag(WITHHOLDING_CREDIT, e, e.instrument_id)
            return
        w, g = e.withholding.amount, e.gross.amount
        k = self.profile.church_tax_rate
        german_tax = round_cents(g * cur.rules.kapest_rate / (1 + cur.rules.kapest_rate * k))
        cap = min(round_cents(g * rule.treaty_rate), german_tax)
        cur.credit += min(w, cap)
        if w > rule.treaty_rate * g:
            self._flag(WITHHOLDING_REFUND, e, e.instrument_id)

    def _fund_flags(self, e: LedgerEvent, iid: str, vorab: bool = True) -> None:
        inst = self._inst(iid)
        if inst.type is not InstrumentType.ETF:
            return
        if vorab and e.event_time.year >= 2018:
            self._flag(VORABPAUSCHALE, e, iid)
        if e.event_time.year < 2018:
            self._flag(PRE_2018_FUND, e, iid)
        if inst.fund_type is None:
            self._flag(FUND_TYPE_UNKNOWN, e, iid)

    def _add(
        self, cur: _Year, iid: str, amount: Decimal, e: LedgerEvent, dividend: bool = False
    ) -> None:
        inst = self._inst(iid)
        if inst.type is InstrumentType.STOCK:
            if dividend:
                cur.other += amount
            else:
                cur.stock += amount
            return
        # Fund: Teilfreistellung applies to gains and losses alike (§ 16, § 20 InvStG).
        ft = inst.fund_type or FundType.OTHER
        rate = TEILFREISTELLUNG[ft] if cur.rules.fund_regime_2018 else ZERO
        cur.other += round_cents(amount * (1 - rate))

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
        """
        assert cur is not None
        rules, p = cur.rules, self.profile
        stock = cur.stock - self._stock_cf
        stock_out = max(-stock, ZERO)
        stock_net = max(stock, ZERO)
        other = cur.other + stock_net - self._other_cf
        other_out = max(-other, ZERO)
        taxable_before = max(other, ZERO)
        allowance = round_cents(
            (rules.pauschbetrag_joint if p.joint else rules.pauschbetrag_single)
            * p.freistellungsauftrag_share
        )  # § 20 Abs. 9 EStG
        used = min(taxable_before, allowance)
        base = taxable_before - used
        # § 32d Abs. 1 Satz 3-4 EStG / § 43a Abs. 1 Satz 2: with church tax k the
        # Steuer is e / (4 + k) (= 25 % * e / (1 + 25 % * k)); KiSt = k * Steuer.
        k = p.church_tax_rate
        kapest = round_cents(base * rules.kapest_rate / (1 + rules.kapest_rate * k))
        kapest = max(kapest - cur.credit, ZERO)  # § 32d Abs. 5 / § 43a Abs. 3 EStG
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

    def _settle(self, e: LedgerEvent) -> list[LedgerEvent]:
        cur = self._cur
        assert cur is not None
        s = self._compute(cur)[0]
        target = {"kapest": s.kapest, "soli": s.soli, "kist": s.church_tax}
        out: list[LedgerEvent] = []
        for kind, want in target.items():
            delta = want - cur.paid[kind]
            if delta == 0:
                continue
            cur.paid[kind] = want
            out.append(self._tax_event(e.portfolio_id, e.event_time, kind, delta, e.sequence))
        return out

    @staticmethod
    def _tax_event(pid: str, at: datetime, kind: str, delta: Decimal, cause: int) -> LedgerEvent:
        cls = TaxPaid if delta > 0 else TaxRefund
        return cls(
            portfolio_id=pid,
            event_time=at,
            amount=Money(abs(delta), EUR),
            kind=kind,
            causation_id=f"{pid}:{cause}",
        )
