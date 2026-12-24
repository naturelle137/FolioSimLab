"""Notices about booked dividends and corporate actions of a real depot (#377).

Read model over the immutable ledger: what a depot received (dividend: gross, foreign
withholding tax, creditable part, Kapitalertragsteuer / Soli / church tax, net, allowance used)
or what changed (split, reverse split, spin-off, merger: quantity and cost basis per lot before
and after). Only events that were booked are described: never an announced or invented amount.
An action the simulation refused (data incomplete, currency or instrument type not modelled)
becomes a notice with the reason ``not_modelled`` instead of a guess.

Sources of the figures (all recomputed from the ledger, nothing is stored):

* tax per dividend: the ``TaxPaid`` / ``TaxRefund`` events whose ``causation_id`` names the
  dividend's sequence (KapESt, Soli, KiSt; § 32d EStG, § 43a EStG, SolZG);
* creditable part of the withholding: ``tax.engine.creditable_withholding`` (§ 32d Abs. 5 EStG);
* allowance used by the dividend: the Sparer-Pauschbetrag use (§ 20 Abs. 9 EStG) of the tax engine
  replay before and after the dividend; left = the year's allowance minus the use so far.
  A depot with taken-over positions has an unknown earlier use at the broker: ``estimate``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Engine, text

from foliosimlab.app import dividend_expectations as dividends
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.core.events import (
    SOURCE_REAL,
    TAX_BOOKINGS,
    CashMerger,
    Delisting,
    DividendPaid,
    LedgerEvent,
    SpinOff,
    Split,
    StockMerger,
    TaxPaid,
    TaxRefund,
    TransferIn,
    Withdrawal,
)
from foliosimlab.core.instruments import InstrumentType
from foliosimlab.core.ledger import LedgerState, Lot
from foliosimlab.core.money import round_cents
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.store import MarketStore
from foliosimlab.decisions.records import DecisionRecord, list_decisions
from foliosimlab.sim.engine import Simulator, booked_fund_prices
from foliosimlab.sim.received import instrument_map
from foliosimlab.tax.engine import TaxEngine, TaxNotModelled, creditable_withholding
from foliosimlab.tax.rules import rules_for
from foliosimlab.tax.withholding import rule_for as withholding_rule

ACTION_KINDS = ("split", "spin_off", "stock_merger", "cash_merger", "delisting")
_EVENT_KIND = {
    Split: "split",
    SpinOff: "spin_off",
    StockMerger: "stock_merger",
    CashMerger: "cash_merger",
    Delisting: "delisting",
}


@dataclass
class LotView:
    acquired_on: date | None
    quantity: Decimal
    cost: Decimal


@dataclass
class Notice:
    """One booked dividend or corporate action (or one refused action: ``not_modelled``)."""

    kind: str  # dividend | split | reverse_split | spin_off | stock_merger | cash_merger |
    # delisting | not_modelled
    portfolio_id: str
    day: date  # booking day (refused action: the day it was tried)
    instrument: str  # name
    currency: str = "EUR"
    sequence: int = 0
    # dividend
    gross: Decimal | None = None
    withholding: Decimal | None = None
    creditable: Decimal | None = None  # None: not modelled for this instrument or country
    kapest: Decimal | None = None
    soli: Decimal | None = None
    church_tax: Decimal | None = None
    net: Decimal | None = None  # after withholding and taxes
    allowance_used_by: Decimal | None = None
    allowance_left: Decimal | None = None
    payout: Decimal | None = None
    reinvested: Decimal | None = None
    rule: str | None = None  # below_minimum | minimum_reached
    minimum: Decimal | None = None
    estimate: bool = False  # taken-over lots: tax figures are estimates
    expected: bool = False  # a real depot: announced, not booked until confirmed (#401)
    # corporate action
    ratio: str | None = None  # "2:1", "1:10", "0.5"
    cost_share: Decimal | None = None  # spin-off: share of the cost basis moved to the child
    cash: Decimal | None = None  # cash received (merger, fractions)
    before: list[LotView] = field(default_factory=list)
    after: list[LotView] = field(default_factory=list)
    new_instrument: str | None = None
    new_lots: list[LotView] = field(default_factory=list)  # received shares as booked
    reason: str | None = None  # not_modelled: reason key
    action: str | None = None  # not_modelled: the kind of action that was refused

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _lots(state: LedgerState, instrument_id: str) -> list[LotView]:
    return [
        LotView(x.acquired_at.date(), x.quantity, x.cost)
        for x in state.lots
        if x.instrument_id == instrument_id
    ]


def _ratio(n: int, d: int) -> str:
    return f"{n}:{d}"


def _tax_by_dividend(events: list[LedgerEvent], pid: str) -> dict[int, dict[str, Decimal]]:
    out: dict[int, dict[str, Decimal]] = {}
    for e in events:
        if not isinstance(e, TaxPaid | TaxRefund) or e.causation_id is None:
            continue
        head, _, tail = e.causation_id.rpartition(":")
        if head != pid or not tail.isdigit():
            continue
        sign = 1 if isinstance(e, TaxPaid) else -1
        kinds = out.setdefault(int(tail), {})
        kinds[e.kind] = kinds.get(e.kind, Decimal(0)) + sign * e.amount.amount
    return out


def _allowance_use(
    sim: Simulator, engine: Engine, store: MarketStore, ledger: LedgerService, pid: str,
    events: list[LedgerEvent], wanted: set[int],
) -> dict[int, tuple[Decimal, Decimal]]:  # fmt: skip
    """Per dividend sequence in ``wanted``: (allowance used by it, allowance left after it).

    Replays the tax engine over the booked events as the depot summary does; a case it cannot
    tax (``TaxNotModelled``) ends the replay: the later dividends get no allowance figures.
    """
    if not wanted:
        return {}
    cfg = sim.config(pid)
    instruments = instrument_map(ledger, cfg.instruments, events)
    rules_from = sim.split_rules_from(pid)
    tax = TaxEngine(
        pid, instruments, cfg.tax_profile(),
        booked_fund_prices(engine, store, pid, rules_from, sim.last_day(pid)),
        rules_from, sim.credit_rules_from(pid), events,
    )  # fmt: skip
    out: dict[int, tuple[Decimal, Decimal]] = {}
    try:
        for e in events:
            if isinstance(e, TAX_BOOKINGS):
                continue
            if e.sequence in wanted and isinstance(e, DividendPaid):
                year = e.event_time.year
                before = tax.summary_for(year).allowance_used
                tax.process(e)
                after = tax.summary_for(year)
                out[e.sequence] = (
                    after.allowance_used - before,
                    after.allowance - after.allowance_used,
                )
            else:
                tax.process(e)
    except TaxNotModelled:
        pass
    return out


def _decision_payload(decisions: list[DecisionRecord], decision_id: str | None) -> dict[str, Any]:
    for d in decisions:
        if d.id == decision_id and d.kind == "dividend":
            return d.payload
    return {}


def collect(
    engine: Engine,
    data_dir: Any,
    portfolio_id: str,
    *,
    since_sequence: int | None = None,
    since_day: date | None = None,
    after_day: date | None = None,
) -> list[Notice]:
    """Notices of the depot, oldest first.

    A booked event counts when its sequence is above ``since_sequence`` (the daily run) and its
    booking day is on or after ``since_day`` (depot page: last 30 days); a refused corporate
    action counts when its day is after ``after_day`` (the last day before the run) and on or
    after ``since_day``. Without any bound everything is returned.
    """
    ledger = LedgerService(engine)
    store = MarketStore(data_dir)
    sim = Simulator(ledger, store, engine)
    events = ledger.events(portfolio_id)
    master = InstrumentMaster(engine)

    def name(iid: str) -> str:
        m = master.get(iid)
        return m.name if m else iid

    def in_scope(e: LedgerEvent) -> bool:
        if since_sequence is not None and e.sequence <= since_sequence:
            return False
        return since_day is None or e.event_time.date() >= since_day

    selected = [
        e for e in events
        if in_scope(e) and isinstance(e, DividendPaid | Split | SpinOff | StockMerger
                                      | CashMerger | Delisting)
    ]  # fmt: skip
    decisions = list_decisions(engine, portfolio_id)
    refused = _refused(decisions, since_day, after_day, name)
    waiting = _expected(engine, portfolio_id, decisions, since_day, after_day, name)
    if not selected and not refused:
        return waiting
    taken_over = any(isinstance(e, TransferIn) for e in events)
    taxes = _tax_by_dividend(events, portfolio_id)
    wanted = {e.sequence for e in selected if isinstance(e, DividendPaid)}
    allowance = _allowance_use(sim, engine, store, ledger, portfolio_id, events, wanted)
    portfolio = ledger.get_portfolio(portfolio_id)
    state = LedgerState(portfolio_id, portfolio.allow_negative_cash)
    chosen = {e.sequence for e in selected}
    out: list[Notice] = []
    for e in events:
        before = list(state.lots) if e.sequence in chosen else []
        state.apply(e)
        if e.sequence not in chosen:
            continue
        day = e.event_time.date()
        if isinstance(e, DividendPaid):
            payload = _decision_payload(decisions, e.decision_id)
            inst = ledger.get_instrument(e.instrument_id)
            tax = taxes.get(e.sequence, {})
            out.append(
                _dividend(
                    e,
                    name(e.instrument_id),
                    day,
                    tax,
                    allowance.get(e.sequence),
                    payload,
                    taken_over,
                    inst,
                    events,
                )  # fmt: skip
            )
        else:
            out.append(_action(e, name, day, before, state))
    out += refused + waiting
    out.sort(key=lambda n: (n.day, n.sequence))
    return out


def _expected(
    engine: Engine, portfolio_id: str, decisions: list[DecisionRecord], since_day: date | None,
    after_day: date | None, name: Callable[[str], str],
) -> list[Notice]:  # fmt: skip
    """Open expected dividends of a real depot announced in the same window as refusals."""
    announced = {
        d.payload.get("data_ref")
        for d in decisions
        if d.kind == "dividend" and d.outcome == "expected"
        and (after_day is None or d.day > after_day) and (since_day is None or d.day >= since_day)
    }  # fmt: skip
    return [
        Notice(
            "dividend", portfolio_id, e.due, name(e.instrument_id), gross=e.gross,
            withholding=e.withholding, kapest=e.kapest, soli=e.soli, church_tax=e.kist,
            net=e.net, estimate=True, expected=True,
        )
        for e in dividends.listing(engine, portfolio_id, dividends.EXPECTED)
        if e.key in announced
    ]  # fmt: skip


def _dividend(
    e: DividendPaid, name: str, day: date, tax: dict[str, Decimal],
    allowance: tuple[Decimal, Decimal] | None, payload: dict[str, Any], taken_over: bool,
    instrument: Any, events: list[LedgerEvent],
) -> Notice:  # fmt: skip
    gross, withheld = e.gross.amount, e.withholding.amount
    creditable: Decimal | None = None
    rule = withholding_rule(instrument.dividend_country, day.year)
    if rule is not None and instrument.type is InstrumentType.STOCK:
        creditable = creditable_withholding(rule, gross, withheld, rules_for(day.year).kapest_rate)
    elif withheld == 0:
        creditable = Decimal("0.00")
    kapest, soli, kist = (tax.get(k, Decimal("0.00")) for k in ("kapest", "soli", "kist"))
    net = e.net.amount - kapest - soli - kist
    n = Notice(
        "dividend", e.portfolio_id, day, name, e.gross.currency, e.sequence,
        gross=gross, withholding=withheld, creditable=creditable,
        kapest=kapest, soli=soli, church_tax=kist, net=net, estimate=taken_over,
    )  # fmt: skip
    if allowance is not None:
        n.allowance_used_by, n.allowance_left = allowance
    if payload:
        n.payout = Decimal(payload["payout"])
        n.reinvested = Decimal(payload["reinvest"])
        n.rule = payload.get("rule")
        if "reinvest_min_amount" in payload:
            n.minimum = Decimal(payload["reinvest_min_amount"])
    elif e.source != SOURCE_REAL:  # a payout is a withdrawal caused by the dividend
        paid = sum(
            (x.amount.amount for x in events
             if isinstance(x, Withdrawal) and x.causation_id == f"{e.portfolio_id}:{e.sequence}"),
            Decimal(0),
        )  # fmt: skip
        n.payout = paid
        n.reinvested = max(net - paid, Decimal(0))
    return n


def _action(
    e: LedgerEvent, name: Any, day: date, before: list[Lot], state: LedgerState
) -> Notice:  # fmt: skip
    iid: str = e.instrument_id  # type: ignore[attr-defined]
    kind = _EVENT_KIND[type(e)]
    held = LedgerState(state.portfolio_id)
    held.lots = before
    n = Notice(kind, e.portfolio_id, day, name(iid), sequence=e.sequence,
               before=_lots(held, iid), after=_lots(state, iid))  # fmt: skip
    if isinstance(e, Split):
        n.kind = "reverse_split" if e.numerator < e.denominator else "split"
        n.ratio = _ratio(e.numerator, e.denominator)
    elif isinstance(e, SpinOff):
        n.ratio = f"{e.ratio.normalize():f}"
        n.cost_share = e.cost_share
        n.new_instrument = name(e.child_instrument_id)
        n.new_lots = _lots(state, e.child_instrument_id)
    elif isinstance(e, StockMerger):
        n.ratio = f"{e.ratio.normalize():f}"
        n.new_instrument = name(e.new_instrument_id)
        n.new_lots = _lots(state, e.new_instrument_id)
        paid = e.cash_per_share * sum((x.quantity for x in before if x.instrument_id == iid),
                                      Decimal(0))  # fmt: skip
        n.cash = round_cents(paid) if paid else None
        n.currency = e.currency
    elif isinstance(e, CashMerger):
        n.cash = round_cents(
            e.cash_per_share
            * sum((x.quantity for x in before if x.instrument_id == iid), Decimal(0))
        )
        n.currency = e.currency
    elif isinstance(e, Delisting):
        n.cash = round_cents(
            e.settlement_price
            * sum((x.quantity for x in before if x.instrument_id == iid), Decimal(0))
        )
        n.currency = e.currency
    return n


def _refused(
    decisions: list[DecisionRecord], since_day: date | None, after_day: date | None, name: Any
) -> list[Notice]:
    """Corporate actions the simulation refused: the visible ``not_modelled`` flag."""
    seen: dict[str, Notice] = {}
    for d in decisions:
        if d.kind not in ACTION_KINDS or d.outcome != "rejected":
            continue
        if (since_day is not None and d.day < since_day) or (
            after_day is not None and d.day <= after_day
        ):
            continue
        key = str(d.payload.get("data_ref") or f"{d.kind}:{d.day}")
        iid = str(d.payload.get("instrument_id", ""))
        seen.setdefault(
            key,
            Notice(
                "not_modelled",
                d.portfolio_id,
                d.day,
                name(iid) if iid else "–",
                reason=d.reason_key,
                action=d.kind,
            ),  # fmt: skip
        )
    return list(seen.values())


def reference_day(engine: Engine, portfolio_id: str, today: date | None = None) -> date:
    """The day "the last 30 days" count back from: the depot's last simulated day (it is
    advanced daily; a stopped depot keeps showing what it last booked), else today."""
    with engine.connect() as c:
        row = c.execute(
            text("SELECT last_day FROM sim_portfolio WHERE portfolio_id=:p"), {"p": portfolio_id}
        ).scalar()
    return date.fromisoformat(row) if row else (today or date.today())


def recent(
    engine: Engine, data_dir: Any, portfolio_id: str, days: int = 30, today: date | None = None
) -> list[Notice]:
    """Notices of the last ``days`` days (page, preview), oldest first."""
    since = reference_day(engine, portfolio_id, today) - timedelta(days=days)
    return collect(engine, data_dir, portfolio_id, since_day=since)
