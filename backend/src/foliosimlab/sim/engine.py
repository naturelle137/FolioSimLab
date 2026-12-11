"""The simulation engine: one clock, historical backtest and forward continuation alike.

``Simulator.advance`` walks the trading days after the portfolio's ``last_day``
and, per day: books cashflows (start capital, savings instalments), applies
corporate actions (splits, then dividends with tax and the dividend mode), asks
the strategy for proposals, applies the hard guardrails and executes at the raw
close with fees, lets the tax engine settle, and stores events, decision
records and a valuation snapshot in one transaction. Portfolios are never
reset; a later ``advance`` appends. Prices come only from ``MarketStore``
as-of queries; a missing or stale price stops that trade with a recorded
reason, and nothing is interpolated.

Rules and assumptions (documented in ``docs/architecture.md``):
  * Events of a day carry the day's date at 00:00 UTC as ``event_time``.
  * A split is applied before the dividends of the same ex-date, so a dividend
    per share is paid on the post-split quantity.
  * Corporate actions are applied on the first clock day on/after their
    ex-date; duplicates from several providers collapse to one per
    (ex-date, kind), the provider with the smallest id winning.
  * Fractional quantities down to 1e-6 (savings plans); amounts round down.
  * Dividends carry no foreign withholding (providers deliver gross only).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_DOWN, Decimal

from sqlalchemy import Connection, Engine, text

from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.core.events import (
    Buy,
    Deposit,
    DividendPaid,
    Fee,
    LedgerEvent,
    Sell,
    Split,
    TaxPaid,
    TaxRefund,
    Withdrawal,
)
from foliosimlab.core.instruments import Instrument, Portfolio
from foliosimlab.core.ledger import LedgerState
from foliosimlab.core.money import Money, round_cents
from foliosimlab.data.ports import CorporateAction, CorporateActionKind
from foliosimlab.data.store import AsOfResult, AsOfStatus, MarketStore
from foliosimlab.decisions.records import DecisionRecord, insert_decisions
from foliosimlab.sim.clock import savings_due_date, savings_key, trading_days
from foliosimlab.sim.config import DividendMode, SimConfig
from foliosimlab.strategy.base import Proposal, Side, StepContext, Strategy, make_strategy
from foliosimlab.tax.engine import TaxEngine
from foliosimlab.tax.fees import EXAMPLE_PROFILES, FeeProfile

QTY = Decimal("0.000001")
START_CAPITAL = "start_capital"
MAX_STALENESS_DAYS = 5

Progress = Callable[[int, int], None]  # (days done, days total)


@dataclass(frozen=True, slots=True)
class AdvanceResult:
    days: int
    last_day: date | None
    events: int


class Simulator:
    def __init__(self, ledger: LedgerService, store: MarketStore, engine: Engine) -> None:
        self.ledger = ledger
        self.store = store
        self.db = engine

    # -- setup -----------------------------------------------------------------
    def create(
        self,
        portfolio_id: str,
        name: str,
        config: SimConfig,
        created_at: datetime | None = None,
        base_currency: str = "EUR",
    ) -> None:
        for iid in config.instruments:
            self.ledger.get_instrument(iid)  # raises LedgerError if unknown
        strategy = make_strategy(config.strategy)
        self.ledger.create_portfolio(
            Portfolio(
                portfolio_id,
                name,
                created_at or datetime.now(UTC),
                config.start_date,
                base_currency,
                strategy.ref,
            )  # fmt: skip
        )
        with self.db.begin() as c:
            c.execute(
                text("INSERT INTO sim_portfolio VALUES (:p,:cfg,NULL)"),
                {"p": portfolio_id, "cfg": json.dumps(config.to_dict(), sort_keys=True)},
            )

    def config(self, portfolio_id: str) -> SimConfig:
        with self.db.connect() as c:
            r = c.execute(
                text("SELECT config FROM sim_portfolio WHERE portfolio_id=:p"),
                {"p": portfolio_id},
            ).one_or_none()
        if r is None:
            raise KeyError(portfolio_id)
        return SimConfig.from_dict(json.loads(r[0]))

    def last_day(self, portfolio_id: str) -> date | None:
        with self.db.connect() as c:
            r = c.execute(
                text("SELECT last_day FROM sim_portfolio WHERE portfolio_id=:p"),
                {"p": portfolio_id},
            ).one()
        return date.fromisoformat(r[0]) if r[0] else None

    def pending_days(self, portfolio_id: str, to: date | None = None) -> list[date]:
        cfg, last = self.config(portfolio_id), self.last_day(portfolio_id)
        after = last if last else cfg.start_date - timedelta(days=1)
        return trading_days(self.store, cfg.instruments, after, to)

    # -- run -------------------------------------------------------------------
    def advance(
        self, portfolio_id: str, to: date | None = None, progress: Progress | None = None
    ) -> AdvanceResult:
        """Simulate all clock days up to ``to`` (``None``: the latest available bar)."""
        cfg = self.config(portfolio_id)
        last = self.last_day(portfolio_id)
        days = self.pending_days(portfolio_id, to)
        if not days:
            return AdvanceResult(0, last, 0)
        portfolio = self.ledger.get_portfolio(portfolio_id)
        instruments = {i: self.ledger.get_instrument(i) for i in cfg.instruments}
        history = self.ledger.events(portfolio_id)
        tax = TaxEngine(portfolio_id, instruments, cfg.tax_profile())
        for e in history:  # rebuild the tax state by replay; its outputs are already booked
            if not isinstance(e, TaxPaid | TaxRefund):
                tax.process(e)
        done = {
            e.causation_id for e in history if isinstance(e, Deposit) and e.causation_id is not None
        }
        working = self.ledger.state(portfolio_id)
        strategy = make_strategy(cfg.strategy)
        prev = last if last else cfg.start_date - timedelta(days=1)
        n_events = 0
        for i, day in enumerate(days):
            step = _Day(self, portfolio, cfg, strategy, instruments, working, tax, done, day, prev)
            n_events += len(step.run())
            prev = day
            if progress is not None:
                progress(i + 1, len(days))
        return AdvanceResult(len(days), prev, n_events)

    def backtest(
        self, portfolio_id: str, end: date, progress: Progress | None = None
    ) -> AdvanceResult:
        """A historical run is an ``advance`` to ``end``; continuation is the same call later."""
        return self.advance(portfolio_id, end, progress)


class _Day:
    """One simulated trading day; mutates the working state, stores nothing until ``run`` ends."""

    def __init__(
        self,
        sim: Simulator,
        portfolio: Portfolio,
        cfg: SimConfig,
        strategy: Strategy,
        instruments: dict[str, Instrument],
        working: LedgerState,
        tax: TaxEngine,
        done: set[str],
        day: date,
        prev: date,
    ) -> None:
        self.sim, self.cfg, self.strategy = sim, cfg, strategy
        self.pid, self.base = portfolio.id, portfolio.base_currency
        self.instruments, self.w, self.tax, self.done = instruments, working, tax, done
        self.day, self.prev = day, prev
        self.at = datetime.combine(day, time(0), tzinfo=UTC)
        self.fees: FeeProfile = EXAMPLE_PROFILES[cfg.broker_profile]
        self.events: list[LedgerEvent] = []
        self.decisions: list[DecisionRecord] = []
        self._px: dict[str, AsOfResult] = {}

    # -- bookkeeping ---------------------------------------------------------
    def emit(self, e: LedgerEvent) -> list[LedgerEvent]:
        """Sequence, validate and apply ``e``; returns the tax events it triggered."""
        e = replace(e, sequence=self.w.last_sequence + 1)
        self.w.apply(e)
        self.events.append(e)
        out: list[LedgerEvent] = []
        for t in self.tax.process(e):
            t = replace(t, sequence=self.w.last_sequence + 1)
            self.w.apply(t)
            self.events.append(t)
            out.append(t)
        return out

    def _decision_id(self) -> str:
        return f"{self.pid}:{self.day.isoformat()}:{len(self.decisions) + 1}"

    def _record(
        self, did: str, kind: str, outcome: str, reason: str | None, payload: dict[str, object]
    ) -> None:
        self.decisions.append(
            DecisionRecord(
                did,
                self.pid,
                self.day,
                len(self.decisions) + 1,
                kind,
                self.strategy.ref,
                outcome,
                reason,
                payload,
            )  # fmt: skip
        )

    def price(self, iid: str) -> AsOfResult:
        if iid not in self._px:
            self._px[iid] = self.sim.store.price_as_of(iid, self.day, MAX_STALENESS_DAYS)
        return self._px[iid]

    def cash(self) -> Decimal:
        return self.w.cash.get(self.base, Decimal(0))

    def values(self) -> tuple[dict[str, Decimal], int]:
        """Position values at the latest known price and the count of unpriced positions."""
        out: dict[str, Decimal] = {}
        unpriced = 0
        for iid, qty in self.w.positions().items():
            r = self.price(iid)
            if r.close is None:
                unpriced += 1
            else:
                out[iid] = round_cents(qty * r.close)
        return out, unpriced

    # -- the day -------------------------------------------------------------
    def run(self) -> list[LedgerEvent]:
        savings_today = self._cashflows()
        self._corporate_actions()
        values, _ = self.values()
        ctx = StepContext(
            self.day,
            self.cash(),
            savings_today,
            self.w.positions(),
            values,
            {i: (r.close if (r := self.price(i)).status is AsOfStatus.OK else None)
             for i in self.cfg.instruments},
        )  # fmt: skip
        for p in self.strategy.propose(ctx):
            self._order(p, "proposal")
        values, unpriced = self.values()
        positions = sum(values.values(), Decimal(0))
        cash = self.cash()

        def store(c: Connection) -> None:
            insert_decisions(c, self.decisions)
            c.execute(
                text("INSERT INTO valuation_snapshot VALUES (:p,:d,:c,:v,:t,:u)"),
                {"p": self.pid, "d": self.day.isoformat(), "c": int(cash.scaleb(2)),
                 "v": int(positions.scaleb(2)), "t": int((cash + positions).scaleb(2)),
                 "u": unpriced},
            )  # fmt: skip
            c.execute(
                text("UPDATE sim_portfolio SET last_day=:d WHERE portfolio_id=:p"),
                {"d": self.day.isoformat(), "p": self.pid},
            )

        return self.sim.ledger.record(self.events, within=store)

    def _cashflows(self) -> Decimal:
        cfg = self.cfg
        savings_today = Decimal(0)
        if not any(k == START_CAPITAL for k in self.done) and cfg.start_capital > 0:
            self.emit(
                Deposit(
                    portfolio_id=self.pid,
                    event_time=self.at,
                    amount=Money(cfg.start_capital, self.base),
                    causation_id=START_CAPITAL,
                )  # fmt: skip
            )
        self.done.add(START_CAPITAL)
        if cfg.savings_amount > 0:
            y, m = cfg.start_date.year, cfg.start_date.month
            while (y, m) <= (self.day.year, self.day.month):
                due = savings_due_date(y, m, cfg.savings_day)
                key = savings_key(due)
                if cfg.start_date <= due <= self.day and key not in self.done:
                    self.emit(
                        Deposit(
                            portfolio_id=self.pid,
                            event_time=self.at,
                            amount=Money(cfg.savings_amount, self.base),
                            causation_id=key,
                        )  # fmt: skip
                    )
                    self.done.add(key)
                    savings_today += cfg.savings_amount
                y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        return savings_today

    def _actions(self, iid: str) -> list[CorporateAction]:
        seen: dict[tuple[date, CorporateActionKind], CorporateAction] = {}
        found = sorted(
            self.sim.store.corporate_actions(iid, self.day),
            key=lambda a: (a.ex_date, a.kind.value, a.provider),
        )
        for a in found:
            if a.ex_date > self.prev:
                seen.setdefault((a.ex_date, a.kind), a)
        return sorted(
            seen.values(), key=lambda a: (a.ex_date, a.kind is not CorporateActionKind.SPLIT)
        )

    def _corporate_actions(self) -> None:
        for iid in self.cfg.instruments:
            for a in self._actions(iid):
                ref = f"action:{a.provider}:{iid}:{a.ex_date.isoformat()}:{a.kind.value}"
                held = self.w.position(iid)
                if held <= 0:
                    continue
                if a.kind is CorporateActionKind.SPLIT:
                    num, den = a.value.as_integer_ratio()
                    self.emit(
                        Split(
                            portfolio_id=self.pid,
                            event_time=self.at,
                            instrument_id=iid,
                            numerator=num,
                            denominator=den,
                            data_ref=ref,
                        )  # fmt: skip
                    )
                else:
                    self._dividend(iid, held * a.value, ref)

    def _dividend(self, iid: str, gross_raw: Decimal, ref: str) -> None:
        did = self._decision_id()
        gross = round_cents(gross_raw)
        if gross <= 0:
            return
        if self.instruments[iid].currency != self.base:
            self._record(did, "dividend", "rejected", "currency_not_modelled",
                         {"instrument_id": iid, "gross": str(gross), "data_ref": ref})  # fmt: skip
            return
        taxes = self.emit(
            DividendPaid(
                portfolio_id=self.pid,
                event_time=self.at,
                instrument_id=iid,
                gross=Money(gross, self.base),
                withholding=Money(Decimal("0.00"), self.base),
                net=Money(gross, self.base),
                decision_id=did,
                data_ref=ref,
            )  # fmt: skip
        )
        div_seq = self.w.last_sequence - len(taxes)
        net = gross
        for t in taxes:
            if isinstance(t, TaxPaid):
                net -= t.amount.amount
            elif isinstance(t, TaxRefund):
                net += t.amount.amount
        mode = self.cfg.dividend_mode
        share = {
            DividendMode.REINVEST: Decimal(1),
            DividendMode.PAYOUT: Decimal(0),
            DividendMode.SPLIT: self.cfg.reinvest_share,
        }[mode]
        reinvest = round_cents(net * share)
        payout = net - reinvest
        self._record(did, "dividend", "executed", None,
                     {"instrument_id": iid, "gross": str(gross), "net_after_tax": str(net),
                      "mode": mode.value, "reinvest": str(reinvest), "payout": str(payout),
                      "data_ref": ref})  # fmt: skip
        if payout > 0:
            self.emit(
                Withdrawal(
                    portfolio_id=self.pid,
                    event_time=self.at,
                    amount=Money(payout, self.base),
                    causation_id=f"{self.pid}:{div_seq}",
                    decision_id=did,
                )  # fmt: skip
            )
        if reinvest > 0:
            self._order(
                Proposal(iid, Side.BUY, amount=reinvest, rationale="dividend reinvestment"),
                "dividend_reinvest",
            )

    def _order(self, p: Proposal, kind: str) -> None:
        """Guardrails, execution at the raw close, fee; every outcome is a decision record."""
        did = self._decision_id()
        base: dict[str, object] = {
            "instrument_id": p.instrument_id, "side": p.side.value, "rationale": p.rationale,
            "amount": None if p.amount is None else str(p.amount),
            "quantity": None if p.quantity is None else str(p.quantity),
        }  # fmt: skip

        def reject(reason: str) -> None:
            self._record(did, kind, "rejected", reason, base)

        iid = p.instrument_id
        if iid not in self.cfg.instruments:
            return reject("instrument_not_in_universe")
        if self.instruments[iid].currency != self.base:
            return reject("currency_not_modelled")
        r = self.price(iid)
        if r.status is not AsOfStatus.OK or r.close is None:
            return reject("price_stale" if r.status is AsOfStatus.STALE else "price_missing")
        price: Decimal = r.close
        ref = f"bar:{r.provider}:{iid}:{r.bar_date}"
        cash = self.cash()
        if p.side is Side.BUY:
            amount = p.amount
            if amount is None or amount <= 0:
                return reject("invalid_order")
            if amount > cash:
                return reject("insufficient_cash")
            fee = self.fees.fee(amount, savings_plan=p.savings_plan)
            qty = ((amount - fee) / price).quantize(QTY, rounding=ROUND_DOWN)
            if qty <= 0:
                return reject("amount_too_small")
            value = round_cents(qty * price)
            if value + fee > cash:
                return reject("insufficient_cash")
            cap = self.cfg.max_position_weight
            if cap is not None:
                values, _ = self.values()
                total = cash + sum(values.values(), Decimal(0))
                if values.get(iid, Decimal(0)) + value > cap * total:
                    return reject("guardrail_max_position_weight")
            order: LedgerEvent = Buy(
                portfolio_id=self.pid, event_time=self.at, instrument_id=iid, quantity=qty,
                price=price, currency=self.base, decision_id=did, data_ref=ref,
            )  # fmt: skip
        else:
            qty = p.quantity if p.quantity is not None else Decimal(0)
            if qty <= 0:
                return reject("invalid_order")
            if qty > self.w.position(iid):
                return reject("guardrail_no_short")
            value = round_cents(qty * price)
            fee = self.fees.fee(value)
            if cash + value - fee < 0:
                return reject("insufficient_cash")
            order = Sell(
                portfolio_id=self.pid, event_time=self.at, instrument_id=iid, quantity=qty,
                price=price, currency=self.base, decision_id=did, data_ref=ref,
            )  # fmt: skip
        self.emit(order)
        if fee > 0:
            self.emit(
                Fee(
                    portfolio_id=self.pid,
                    event_time=self.at,
                    amount=Money(fee, self.base),
                    instrument_id=iid,
                    decision_id=did,
                    data_ref=ref,
                )  # fmt: skip
            )
        self._record(did, kind, "executed", None,
                     {**base, "quantity": str(qty), "price": str(price), "fee": str(fee),
                      "value": str(value), "data_ref": ref})  # fmt: skip
