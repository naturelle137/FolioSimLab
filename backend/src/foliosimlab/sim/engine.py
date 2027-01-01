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
  * Opening positions of an existing depot are booked as ``TransferIn`` on the first clock
    day, before start capital, actions and orders; their market value there is an external
    inflow. A position of a tradable instrument is valued at the close of that day, else at the
    latest earlier one within ``MAX_STALENESS_DAYS``; without one the step stops, nothing is
    booked. A run without any clock day fails instead of ending without the opening.
  * Tax on the Vorabpauschale that cash does not cover is paid in by the investor
    (§ 44 Abs. 1 Satz 7, Abs. 1b EStG) and recorded as a ``tax_shortfall`` decision.
    A real depot books neither: its broker debits the tax and the investor records it.
  * A split is applied before the dividends of the same ex-date, so a dividend
    per share is paid on the post-split quantity.
  * Corporate actions are applied on the first clock day on/after their
    ex-date; duplicates from several providers collapse to one per
    (ex-date, kind), the provider with the smallest id winning.
  * An action that arrives after its ex-date was simulated is booked once, on the
    current clock day with that day's tax, for the units held before the ex-date
    (``sim.actions``). A late split or spin-off leaves later purchases alone; where the
    ledger cannot express a late action it is rejected with a reason. Without a new clock
    day it is booked on the last simulated day, after that day's orders.
  * Fractional quantities down to 1e-6 (savings plans); amounts round down.
  * Providers deliver dividends gross. Foreign withholding is derived from the
    instrument's source country (``tax.withholding``); stocks of unknown country and
    funds carry none (the tax engine's flags stay).
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, ROUND_UP, Decimal
from typing import Any

from sqlalchemy import Connection, Engine, text

from foliosimlab.app import allowance
from foliosimlab.app import dividend_expectations as dividend_expected
from foliosimlab.app import portfolio_admin as admin
from foliosimlab.app import savings_expectations as expectations
from foliosimlab.app.db import relaxed_durability
from foliosimlab.app.instrument_registry import TYPES, ledger_instrument, register
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.app.portfolio_admin import default_kind
from foliosimlab.app.savings_expectations import Expectation
from foliosimlab.core.events import (
    SAVINGS_PLAN_CAUSE,
    SOURCE_REAL,
    SOURCE_SIM,
    TAX_BOOKINGS,
    Buy,
    CashMerger,
    Delisting,
    Deposit,
    DividendPaid,
    Fee,
    LedgerEvent,
    PositionCorrection,
    Reversal,
    Sell,
    SpinOff,
    Split,
    StockMerger,
    TaxPaid,
    TaxRefund,
    TransferIn,
    Withdrawal,
    parse_ref,
)
from foliosimlab.core.instruments import Instrument, InstrumentType, Portfolio, simulatable
from foliosimlab.core.ledger import QTY_QUANTUM, LedgerError, LedgerState
from foliosimlab.core.money import Money, round_cents, split_amount
from foliosimlab.data.instruments import InstrumentMaster, instrument_labels
from foliosimlab.data.ports import CorporateAction, CorporateActionKind, effective_actions
from foliosimlab.data.store import AsOfResult, AsOfStatus, MarketStore
from foliosimlab.decisions.records import DecisionRecord, insert_decisions, list_decisions
from foliosimlab.sim import basis as price_basis
from foliosimlab.sim.actions import ActionBook, Key, action_ref
from foliosimlab.sim.clock import Clock, savings_due_date, savings_key
from foliosimlab.sim.config import (
    DividendMode,
    SavingsPlan,
    SimConfig,
    SimNotModelled,
    WithdrawalMode,
    parse_month,
)
from foliosimlab.sim.opening import StoredSplitCheck, price_at
from foliosimlab.sim.received import instrument_map
from foliosimlab.sim.versions import (
    PlanVersion,
    add_plan_version,
    insert_initial,
    list_plan_versions,
    list_versions,
    plan_instruments,
    plan_version_for,
    version_for,
)
from foliosimlab.strategy.agents import Common
from foliosimlab.strategy.base import (
    MIN_ORDER,
    Explanation,
    Proposal,
    Side,
    StepContext,
    Strategy,
)
from foliosimlab.strategy.crisis import (
    CrisisRules,
    Level,
    PortfolioIndex,
    evaluate,
    last_crisis,
    rebalance_proposals,
    stored_snapshots,
)
from foliosimlab.strategy.factory import make_strategy
from foliosimlab.tax.engine import FundPrices, FundYear, TaxEngine, vorab_cause
from foliosimlab.tax.fees import FeeProfile
from foliosimlab.tax.withholding import rule_for as withholding_rule

QTY = Decimal("0.000001")
CENT = Decimal("0.01")
WITHDRAWAL_STOPPED = "withdrawal:shortfall"  # marker in ``done``: the plan ended in a shortfall
MAX_GROSS_UP_ROUNDS = 25
START_CAPITAL = "start_capital"
OPENING = "opening_positions"
MAX_STALENESS_DAYS = 5

Progress = Callable[[int, int], None]  # (days done, days total)


# Key in ``sim_portfolio.config`` next to the creation config (ignored by ``SimConfig``).
SPLIT_RULES_KEY = "split_rules_from"
CREDIT_RULES_KEY = "credit_rules_from"
LATE_ACTIONS_KEY = "late_actions_from"
ORDER_RULES_KEY = "order_rules_from"
SPLIT_TOTALS_KEY = "split_totals_from"
SALE_RULES_KEY = "sale_rules_from"


@dataclass(frozen=True, slots=True)
class AdvanceResult:
    days: int
    last_day: date | None
    events: int


@dataclass(slots=True)
class CrisisState:
    """Crisis tracking carried across the days of one ``advance`` (rebuilt from stored data)."""

    index: PortfolioIndex
    level: Level | None
    skipped: bool  # the latest record says "data missing" (no new record until data returns)


class Simulator:
    def __init__(
        self,
        ledger: LedgerService,
        store: MarketStore,
        engine: Engine,
        skip_decisions: frozenset[str] = frozenset(),
        master: InstrumentMaster | None = None,
        action_days: Mapping[Key, date | None] | None = None,
        after_close: Mapping[Key, int] | None = None,
        replay_prices: price_basis.ReplayStore | None = None,
    ) -> None:
        # Source of shares handed out by corporate actions. Scratch and branch databases have no
        # instrument master of their own; their callers pass the real one.
        self.master = master or InstrumentMaster(engine)
        self.skip_decisions = skip_decisions  # counterfactual: orders rejected as skipped
        self.action_days = action_days  # counterfactual: when the original booked each action
        self.after_close = after_close  # counterfactual: batch of those booked after the orders
        self.replay_prices = replay_prices  # counterfactual: the prices the original runs saw
        # A replay or branch of a real depot: its dividends stay cash, as at the broker (#401).
        # Set by the comparison report for its scratch benchmarks (:class:`Followed`).
        self.followed: dict[str, Followed] = {}
        self.cash_dividends = False
        self.ledger = ledger
        self.store = store
        self.reads = store  # during ``advance``: a cached view of ``store``
        self.db = engine
        self.bar_cache: dict[str, list[tuple[date, Decimal]]] = {}

    # -- setup -----------------------------------------------------------------
    def create(
        self,
        portfolio_id: str,
        name: str,
        config: SimConfig,
        created_at: datetime | None = None,
        base_currency: str = "EUR",
        kind: str | None = None,
    ) -> None:
        """``kind``: ``real`` or ``simulation``; default: a taken-over depot is a real depot."""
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
                text("UPDATE portfolio SET kind=:k WHERE id=:p"),
                {"p": portfolio_id, "k": kind or default_kind(bool(config.opening_positions))},
            )
            c.execute(
                text("INSERT INTO sim_portfolio VALUES (:p,:cfg,NULL)"),
                {"p": portfolio_id, "cfg": json.dumps(config.to_dict(), sort_keys=True)},
            )
            insert_initial(c, portfolio_id, config, created_at or datetime.now(UTC))
        if config.savings_plans is not None:
            add_plan_version(self.db, portfolio_id, config.start_date, "initial",
                             config.savings_plans, created_at)  # fmt: skip

    def config(self, portfolio_id: str) -> SimConfig:
        """The current configuration: the creation config with the latest versions applied."""
        base = self.base_config(portfolio_id)
        cfg = list_versions(self.db, portfolio_id)[-1].apply(base)
        plans = list_plan_versions(self.db, portfolio_id)
        cfg = with_plans(cfg, plans, plans[-1] if plans else None)
        if taken := self._taken_instruments(portfolio_id, self.mirrored_flows(portfolio_id), cfg):
            cfg = replace(cfg, instruments=(*cfg.instruments, *taken))
        # Confirmed per year by the investor (#405); a depot's alternatives follow it.
        owner = admin.shadow_of(self.db, portfolio_id) or portfolio_id
        confirmed = allowance.confirmed(self.db, owner)
        return replace(cfg, allowance_by_year=confirmed) if confirmed else cfg

    def _taken_instruments(
        self, portfolio_id: str, flows: list[MirroredFlow], cfg: SimConfig
    ) -> dict[str, date]:
        """What the depot bought or was paid for and a shadow does not have yet (a plan the
        depot added later), with the first day."""
        if portfolio_id in self.followed:  # a benchmark buys its own instruments only
            return {}
        return {
            iid: f.day
            for f in reversed(flows)  # the first day wins
            if (iid := getattr(f.event, "instrument_id", None)) is not None
            and iid not in cfg.instruments
        }

    def base_config(self, portfolio_id: str) -> SimConfig:
        """The creation config (version 1); versions override strategy and guardrails."""
        with self.db.connect() as c:
            r = c.execute(
                text("SELECT config FROM sim_portfolio WHERE portfolio_id=:p"),
                {"p": portfolio_id},
            ).one_or_none()
        if r is None:
            raise KeyError(portfolio_id)
        return SimConfig.from_dict(json.loads(r[0]))

    def split_rules_from(self, portfolio_id: str) -> int:
        """First year whose Vorabpauschale counts a split exactly once (0: every year).

        Years settled by versions up to 1.1.5 keep their old calculation on replay, so a later
        sale deducts (§ 19 Abs. 1 InvStG) what was actually taxed. Stored with the portfolio by
        the first ``advance``; until then it follows from the last simulated day.
        """
        with self.db.connect() as c:
            r = c.execute(
                text("SELECT config, last_day FROM sim_portfolio WHERE portfolio_id=:p"),
                {"p": portfolio_id},
            ).one()
        stored = json.loads(r[0]).get(SPLIT_RULES_KEY)
        if stored is not None:
            return int(stored)
        return date.fromisoformat(r[1]).year if r[1] else 0

    def store_split_rules_from(self, portfolio_id: str, year: int) -> None:
        with self.db.begin() as c:
            c.execute(
                text(
                    "UPDATE sim_portfolio SET config=json_set(config, :k, :y) WHERE portfolio_id=:p"
                ),
                {"k": f"$.{SPLIT_RULES_KEY}", "y": year, "p": portfolio_id},
            )

    def credit_rules_from(self, portfolio_id: str) -> date:
        """First day whose dividends credit foreign tax by § 32d Abs. 1 Satz 4 EStG.

        Days simulated before the #235 fix deducted the credit in full from the church-taxed
        Kapitalertragsteuer; replaying them that way books no correction for the past.
        """
        return self._rules_from_day(portfolio_id, CREDIT_RULES_KEY)

    def store_credit_rules_from(self, portfolio_id: str, day: date) -> None:
        self._store_rules_from_day(portfolio_id, CREDIT_RULES_KEY, day)

    def late_actions_from(self, portfolio_id: str) -> date:
        """First ex-date of a corporate action that may be booked after it was simulated.

        Versions before #241 dropped such actions; none of them is booked now for an ex-date
        up to the last day simulated then. Stored like :meth:`credit_rules_from`.
        """
        return self._rules_from_day(portfolio_id, LATE_ACTIONS_KEY)

    def store_late_actions_from(self, portfolio_id: str, day: date) -> None:
        self._store_rules_from_day(portfolio_id, LATE_ACTIONS_KEY, day)

    def order_rules_from(self, portfolio_id: str) -> date:
        """First day that splits buys into a savings-plan part and a normal order (#242).

        Earlier days were simulated with one order per buy; a counterfactual replays them
        that way, so that only the alternative itself makes a difference.
        """
        return self._rules_from_day(portfolio_id, ORDER_RULES_KEY)

    def store_order_rules_from(self, portfolio_id: str, day: date) -> None:
        self._store_rules_from_day(portfolio_id, ORDER_RULES_KEY, day)

    def split_totals_from(self, portfolio_id: str) -> date:
        """First day whose drawdown index corrects stored values wrong for a split (#275).

        Earlier days were decided with the stored values as they are; a counterfactual
        replays them that way. Stored like :meth:`credit_rules_from`.
        """
        return self._rules_from_day(portfolio_id, SPLIT_TOTALS_KEY)

    def store_split_totals_from(self, portfolio_id: str, day: date) -> None:
        self._store_rules_from_day(portfolio_id, SPLIT_TOTALS_KEY, day)

    def sale_rules_from(self, portfolio_id: str) -> date:
        """First day whose withdrawals sell no position that brings no more than its fee (#292).

        Earlier days sold pro rata whatever the part was worth, paid from cash; they replay
        that way. Stored like :meth:`credit_rules_from`.
        """
        return self._rules_from_day(portfolio_id, SALE_RULES_KEY)

    def store_sale_rules_from(self, portfolio_id: str, day: date) -> None:
        self._store_rules_from_day(portfolio_id, SALE_RULES_KEY, day)

    def split_closed_days(self, portfolio_id: str) -> list[dict[str, Any]]:
        """Stored days that are wrong for a split on a closed day, with the instruments."""
        portfolio = self.ledger.get_portfolio(portfolio_id)
        check = StoredSplitCheck(self.store, self.config(portfolio_id), MAX_STALENESS_DAYS)
        found = check.days(
            portfolio_id,
            portfolio.allow_negative_cash,
            self.ledger.events(portfolio_id),
            stored_snapshots(self.db, portfolio_id),
        )
        return [
            {"day": day, "instruments": instrument_labels(self.master, w.instruments)}
            for day, w in found.items()
        ]

    def _portfolio_index(
        self,
        portfolio: Portfolio,
        cfg: SimConfig,
        events: list[LedgerEvent],
        before: date,
        correct: bool,
    ) -> PortfolioIndex:
        """The time-weighted index of the stored days before ``before``.

        ``correct``: a day that v1.2.0 or older stored wrong for a split on a closed day
        counts with its correct value (``StoredSplitCheck``). The stored row stays as it is.
        """
        rows = [
            r for r in stored_snapshots(self.db, portfolio.id) if date.fromisoformat(r.day) < before
        ]
        wrong = {}
        if correct:
            check = StoredSplitCheck(self.reads, cfg, MAX_STALENESS_DAYS)
            wrong = check.days(portfolio.id, portfolio.allow_negative_cash, events, rows)
        totals = []
        for r in rows:
            day, cents = date.fromisoformat(r.day), r.total_cents
            if found := wrong.get(day):
                cents += found.positions_cents - r.positions_cents
            totals.append((day, Decimal(cents).scaleb(-2)))
        return PortfolioIndex.rebuild(totals, net_flows(events))

    def _rules_from_day(self, portfolio_id: str, key: str) -> date:
        """The stored cutover ``key``; stored by the first ``advance``, until then it follows
        from the last simulated day (none: ``date.min``)."""
        with self.db.connect() as c:
            r = c.execute(
                text("SELECT config, last_day FROM sim_portfolio WHERE portfolio_id=:p"),
                {"p": portfolio_id},
            ).one()
        stored = json.loads(r[0]).get(key)
        if stored is not None:
            return date.fromisoformat(stored)
        return date.fromisoformat(r[1]) + timedelta(days=1) if r[1] else date.min

    def _store_rules_from_day(self, portfolio_id: str, key: str, day: date) -> None:
        with self.db.begin() as c:
            c.execute(
                text(
                    "UPDATE sim_portfolio SET config=json_set(config, :k, :d) WHERE portfolio_id=:p"
                ),
                {"k": f"$.{key}", "d": day.isoformat(), "p": portfolio_id},
            )

    def legacy_currencies(self, portfolio_id: str) -> dict[str, str]:
        """Instruments this portfolio keeps in the foreign currency they had when it was
        created (they got a EUR listing later, #257)."""
        with self.db.connect() as c:
            config = c.execute(
                text("SELECT config FROM sim_portfolio WHERE portfolio_id=:p"),
                {"p": portfolio_id},
            ).scalar_one()
        return dict(json.loads(config).get("legacy_currencies", {}))

    def _instruments(
        self, portfolio_id: str, cfg: SimConfig, history: list[LedgerEvent], later: dict[str, date]
    ) -> dict[str, Instrument]:
        """``later``: the instruments the savings plans add to those of ``cfg``."""
        instruments = instrument_map(self.ledger, (*cfg.instruments, *later), history)
        for iid, currency in self.legacy_currencies(portfolio_id).items():
            if iid in instruments:
                instruments[iid] = replace(instruments[iid], currency=currency)
        return instruments

    def action_book(self, portfolio_id: str, store: MarketStore) -> ActionBook:
        return ActionBook(
            portfolio_id,
            store,
            self.ledger.events(portfolio_id),
            list_decisions(self.db, portfolio_id),
            max(self.late_actions_from(portfolio_id), self.base_config(portfolio_id).start_date),
            self.action_days,
            self.after_close,
        )

    def withdrawal_shortfall(self, portfolio_id: str) -> bool:
        """Whether a withdrawal ended in a shortfall (later withdrawals are skipped)."""
        with self.db.connect() as c:
            return c.execute(
                text("SELECT 1 FROM decision WHERE portfolio_id=:p AND kind='withdrawal' "
                     "AND outcome='shortfall' "
                     "AND json_extract(payload,'$.key') NOT LIKE 'mirror:%' LIMIT 1"),
                {"p": portfolio_id},
            ).first() is not None  # fmt: skip

    def shadow_source(self, portfolio_id: str) -> tuple[str, str] | None:
        """``(depot, alternative)`` if the portfolio is a shadow of a depot."""
        with self.db.connect() as c:
            row = c.execute(
                text("SELECT source_id, alternative FROM portfolio_shadow WHERE shadow_id=:p"),
                {"p": portfolio_id},
            ).first()
        return None if row is None else (row[0], row[1])

    @staticmethod
    def mirrored_keys(events: list[LedgerEvent]) -> set[str]:
        """The mirrored bookings ``events`` already hold. A direct copy names its booking in
        ``causation_id``, a recorded Vorabpauschale debit in ``data_ref``."""
        refs = (r for e in events for r in (e.causation_id, e.data_ref))
        return {r for r in refs if r and r.startswith(MIRROR)}

    def mirrored_flows(self, portfolio_id: str) -> list[MirroredFlow]:
        """What the shadow of a depot takes over from the depot's real bookings (#392, #402).

        Every shadow: money paid in or out by the user (real ``Deposit`` / ``Withdrawal``
        bookings that are not reversed, but not the payment that covered a recorded
        Vorabpauschale debit) and the confirmed savings-plan executions.

        Only the unchanged depot (``keep``), which is what the depot is without its other
        trades, also takes the broker's dividends with their taxes, fees without a trade,
        position corrections and the recorded Vorabpauschale debits. Sales and other purchases
        are never copied. Only from the shadow's start day on; empty for any portfolio that is
        not a shadow.
        """
        if portfolio_id in self.followed:
            return self.followed[portfolio_id].flows
        found = self.shadow_source(portfolio_id)
        if found is None:
            return []
        source, alternative = found
        start = self.base_config(portfolio_id).start_date
        return self.depot_flows(source, start, alternative == "keep")

    def depot_flows(self, source: str, start: date, keep: bool = False) -> list[MirroredFlow]:
        """The real bookings of ``source`` from ``start`` on that :meth:`mirrored_flows` names."""
        real = [e for e in self.ledger.events(source) if e.source == SOURCE_REAL]
        linked: dict[str, list[LedgerEvent]] = {}  # what was booked together with an event
        for e in real:
            if isinstance(e, Fee | TaxPaid | TaxRefund) and e.causation_id:
                linked.setdefault(e.causation_id, []).append(e)
        debit = f"{source}:vorabpauschale:"
        out = []
        for e in real:
            day = e.event_time.date()
            if day < start:
                continue
            with_it = tuple(linked.get(f"{source}:{e.sequence}", ()))
            vorab = (e.causation_id or "").startswith(debit)
            if isinstance(e, Deposit | Withdrawal):
                take = keep or not vorab
            elif isinstance(e, Buy):
                take = e.causation_id == SAVINGS_PLAN_CAUSE
            elif isinstance(e, TaxPaid | TaxRefund):
                take = keep and vorab
            elif isinstance(e, Fee):
                take = keep and e.causation_id is None
            else:
                take = keep and isinstance(e, DividendPaid | PositionCorrection)
            if take:
                out.append(MirroredFlow(f"{MIRROR}{e.sequence}", day, e, with_it))
        return out

    def unfunded_instalments(self, source: str) -> Callable[[str], bool]:
        """For a shadow of ``source``: whether the plan instalment ``savings:<plan>:<month>`` is
        not the shadow's to pay in (#402): the depot waits for (or closed) its execution, or
        expects it and has paid nothing in. A confirmed execution arrives as a mirrored flow."""
        keys = expectations.keys(self.db, source)
        if not admin.expects_savings(self.db, source):
            return keys.__contains__
        paid = {
            e.causation_id
            for e in self.ledger.events(source)
            if isinstance(e, Deposit) and e.source == SOURCE_SIM
        }
        return lambda key: key in keys or key not in paid

    def replaced_instalments(self, source: str) -> dict[str, tuple[int, int, str]]:
        """Plan instalments the depot booked itself (auto-confirm) and the broker's execution then
        replaced: ``savings:<plan>:<month>`` -> (year, month, instrument).

        The money stays the simulated ``Deposit``; the purchase is the broker's. So a shadow is
        paid the instalment, but places no order of its own for it: the unchanged depot copies the
        broker's purchase and every other shadow buys with it, once. Also after the execution is
        cancelled: the depot does not get its simulated purchase back.
        """
        raw = self.ledger.events(source, raw=True)
        by_sequence = {e.sequence: e for e in raw}
        out: dict[str, tuple[int, int, str]] = {}
        for i, e in enumerate(raw):
            if not isinstance(e, Reversal) or e.source != SOURCE_REAL:
                continue
            gone = by_sequence[e.reverses]
            cause = gone.causation_id or ""
            if not (isinstance(gone, Buy) and gone.source == SOURCE_SIM
                    and cause.startswith("savings:") and cause.count(":") == 2):  # fmt: skip
                continue
            booked = next((x for x in raw[i + 1 :] if isinstance(x, Buy | Sell)), None)
            if booked is not None and booked.causation_id == SAVINGS_PLAN_CAUSE:
                day = gone.event_time.date()
                out[cause] = (day.year, day.month, gone.instrument_id)
        return out

    def last_day(self, portfolio_id: str) -> date | None:
        with self.db.connect() as c:
            r = c.execute(
                text("SELECT last_day FROM sim_portfolio WHERE portfolio_id=:p"),
                {"p": portfolio_id},
            ).one()
        return date.fromisoformat(r[0]) if r[0] else None

    def pending_days(
        self, portfolio_id: str, to: date | None = None, store: MarketStore | None = None
    ) -> list[date]:
        """Clock days the next ``advance`` will walk, as far as today's holdings tell."""
        cfg, last = self.config(portfolio_id), self.last_day(portfolio_id)
        history = self.ledger.events(portfolio_id)
        later = plan_instruments(list_plan_versions(self.db, portfolio_id))
        instruments = self._instruments(portfolio_id, cfg, history, later)
        base = self.ledger.get_portfolio(portfolio_id).base_currency
        store = store or self.store
        book = self.action_book(portfolio_id, store)
        clock = self._clock(store, cfg, instruments, base, book, to, later)
        after = last if last else cfg.start_date - timedelta(days=1)
        return clock.known_days(after, self.ledger.state(portfolio_id).positions())

    def _clock(
        self,
        store: MarketStore,
        cfg: SimConfig,
        instruments: dict[str, Instrument],
        base: str,
        book: ActionBook,
        to: date | None,
        later: Mapping[str, date] | None = None,
    ) -> Clock:
        def accepts(iid: str, a: CorporateAction, held: Decimal) -> bool:
            return self._check_action(a, instruments[iid], held, base)[1] is None

        def due(iid: str, after: date) -> list[tuple[CorporateAction, date]]:
            return book.due(iid, after, to or date.max)

        return Clock(store, cfg.instruments, accepts, due, to, later)

    def _check_action(
        self, a: CorporateAction, parent: Instrument, held: Decimal, base: str
    ) -> tuple[Instrument | None, str | None]:
        """The share ``a`` hands out, or the reason why ``a`` cannot be applied."""
        if a.kind is CorporateActionKind.SPIN_OFF:
            if a.child_instrument_id is None or a.cost_share is None:
                return None, "spin_off_data_incomplete"  # cost basis split is never guessed
            return self._received(a.child_instrument_id, "child_instrument_unknown")
        if a.kind is CorporateActionKind.STOCK_MERGER:
            if a.child_instrument_id is None or a.value <= 0:
                return None, "stock_merger_data_incomplete"  # ratio / target never guessed
            received, reason = self._received(a.child_instrument_id, "new_instrument_unknown")
            if received is None:
                return None, reason
            if received.currency != parent.currency:
                return None, "currency_not_modelled"
            fractional = (held * a.value) % 1 != 0
            if fractional and a.fraction_price is None:
                return None, "stock_merger_data_incomplete"  # fractions need a price
            if (fractional or (a.cash_per_share or 0) > 0) and parent.currency != base:
                return None, "currency_not_modelled"  # cash needs FX
            return received, None
        if parent.currency != base:
            return None, "currency_not_modelled"
        return None, None

    def _received(self, iid: str, unknown: str) -> tuple[Instrument | None, str | None]:
        """The instrument a corporate action hands out, or the reason why it cannot be held.

        It usually is in no portfolio configuration, so the instrument master is asked too.
        """
        try:
            return self.ledger.get_instrument(iid), None
        except LedgerError:
            pass
        m = self.master.get(iid)
        if m is None:
            return None, unknown
        if m.type not in TYPES:
            return None, "instrument_type_not_modelled"
        if not simulatable(m.currency):
            return None, "currency_not_modelled"
        return ledger_instrument(m), None

    # -- run -------------------------------------------------------------------
    def advance(
        self, portfolio_id: str, to: date | None = None, progress: Progress | None = None
    ) -> AdvanceResult:
        """Simulate all clock days up to ``to`` (``None``: the latest available bar).

        Each day is one transaction that does not wait for the disk (``relaxed_durability``):
        a day lost in a power cut is simulated again by the next call.
        """
        with relaxed_durability():
            return self._advance(portfolio_id, to, progress)

    def _advance(
        self, portfolio_id: str, to: date | None, progress: Progress | None
    ) -> AdvanceResult:
        cfg = self.base_config(portfolio_id)
        versions = list_versions(self.db, portfolio_id)
        last = self.last_day(portfolio_id)
        # Market data may have changed since the previous call: a new view for every run.
        current = self.store.cached()
        self.bar_cache = {}
        first = (last or cfg.start_date) + timedelta(days=bool(last))
        # A shadow reads what the depot's runs read, up to the depot's last day (#422).
        view, depot, until = self.replay_prices, None, None
        if (
            view is None
            and (depot := admin.shadow_of(self.db, portfolio_id))
            and (until := self.last_day(depot))
        ):
            view = price_basis.follow(self.db, portfolio_id, depot, current, until, first)
        self.reads = view or current
        if view is not None:
            view.set_day(first)
        portfolio = self.ledger.get_portfolio(portfolio_id)
        history = self.ledger.events(portfolio_id)
        plan_versions = list_plan_versions(self.db, portfolio_id)
        later = plan_instruments(plan_versions)
        mirrored = self.mirrored_flows(portfolio_id)
        if taken := self._taken_instruments(portfolio_id, mirrored, cfg):  # they join the shadow
            cfg = replace(cfg, instruments=(*cfg.instruments, *taken))
            later = {**taken, **later}
        if self.replay_prices is None and dividend_expected.reverse_estimates(self, portfolio_id):
            history = self.ledger.events(portfolio_id)
        instruments = self._instruments(portfolio_id, cfg, history, later)
        rules_from = self.split_rules_from(portfolio_id)
        self.store_split_rules_from(portfolio_id, rules_from)
        credit_from = self.credit_rules_from(portfolio_id)
        self.store_credit_rules_from(portfolio_id, credit_from)
        self.store_late_actions_from(portfolio_id, self.late_actions_from(portfolio_id))
        split_orders_from = self.order_rules_from(portfolio_id)
        self.store_order_rules_from(portfolio_id, split_orders_from)
        totals_from = self.split_totals_from(portfolio_id)
        self.store_split_totals_from(portfolio_id, totals_from)
        sales_from = self.sale_rules_from(portfolio_id)
        self.store_sale_rules_from(portfolio_id, sales_from)
        # Only a drawdown rule reads the stored values, so only it pays for correcting them.
        drawdown_rule = any(
            (v.strategy.get("crisis") or {}).get("portfolio_drawdown") for v in versions
        )
        book = self.action_book(portfolio_id, self.reads)
        source = self.shadow_source(portfolio_id)
        followed = self.followed.get(portfolio_id)
        # The unchanged depot as an alternative takes income and debits from the depot.
        keep_of = None
        if (
            source is not None
            and source[1] == "keep"
            and admin.kind_of(self.db, source[0]) == "real"
        ):
            keep_of = source[0]
        unfunded = None if source is None else self.unfunded_instalments(source[0])
        replaced: Mapping[str, tuple[int, int, str]] = (
            {} if source is None else self.replaced_instalments(source[0])
        )
        redirect: Mapping[str, Any] | None = None
        if cfg.strategy.get("kind") == "switch":
            redirect = cfg.strategy["weights"]
        if followed is not None:
            unfunded, redirect = followed.unfunded, followed.weights
            replaced = followed.replaced
        debited = keep_of is not None or admin.kind_of(self.db, portfolio_id) == "real"

        def tax_state(events: list[LedgerEvent], until: date | None) -> TaxEngine:
            """Rebuild by replay with the prices now readable; its outputs are already booked."""
            basis = view.basis if view else None
            tax = TaxEngine(
                portfolio_id,
                instruments,
                cfg.tax_profile(),
                booked_fund_prices(self.db, self.reads, portfolio_id, rules_from, until, basis),
                rules_from,
                credit_from,
                events,
                broker_debits_vorab=debited,
            )
            for e in events:
                if not isinstance(e, TAX_BOOKINGS):
                    tax.process(e)
            if until is not None:
                tax.start_day(until)  # the Vorabpauschale due by then is already booked
            return tax

        tax = tax_state(history, last)
        expect = admin.expects_savings(self.db, portfolio_id)
        # A real depot's dividends wait for the broker; its alternatives keep them as cash too.
        shadow_of = admin.shadow_of(self.db, portfolio_id)
        real = admin.kind_of(self.db, portfolio_id) == "real"
        expect_dividends = keep_of is not None or (
            real and shadow_of is None and not self.cash_dividends
        )
        keep_cash = self.cash_dividends or (
            shadow_of is not None and admin.kind_of(self.db, shadow_of) == "real"
        )
        done = {
            e.causation_id
            for e in history
            if isinstance(e, Deposit | Withdrawal | TransferIn) and e.causation_id is not None
        }
        done |= expectations.keys(self.db, portfolio_id)
        done |= self.mirrored_keys(history)
        if self.withdrawal_shortfall(portfolio_id):
            done.add(WITHDRAWAL_STOPPED)
        recorded_before = list_decisions(self.db, portfolio_id)
        done |= {
            str(d.payload["key"])
            for d in recorded_before
            if d.kind != "withdrawal" and str(d.payload.get("key", "")).startswith(MIRROR)
        }
        # A withdrawal of 0.00 (empty percent base) is settled without a ``Withdrawal`` event.
        done.update(
            str(d.payload["key"])
            for d in recorded_before
            if d.kind == "withdrawal"
            and (
                d.outcome == "executed"
                or (d.outcome == "shortfall" and str(d.payload["key"]).startswith(MIRROR))
            )
        )
        # Percent mode: portfolio value fixed for a year, rebuilt from the records. A rejected
        # record (missing price) has no base; it only stays in the decision log.
        bases = {
            int(d.payload["year"]): Decimal(str(d.payload["base"]))
            for d in recorded_before
            if d.kind == "withdrawal_base" and d.outcome == "executed"
        }
        working = self.ledger.state(portfolio_id)
        in_force: dict[int, tuple[SimConfig, Strategy, CrisisRules | None]] = {}  # per version
        level, outcome = last_crisis(self.db, portfolio_id)
        crisis = CrisisState(
            self._portfolio_index(portfolio, cfg, history, date.max, False), level,
            outcome == "skipped",
        )  # fmt: skip
        corrected = False  # whether ``crisis.index`` counts the correct values of stored days
        prev = last if last else cfg.start_date - timedelta(days=1)
        clock = self._clock(self.reads, cfg, instruments, portfolio.base_currency, book, to, later)
        n_days = n_events = 0

        def open_day(day: date, prev: date) -> _Day:
            v = version_for(versions, day)
            if v.version not in in_force:
                vcfg = v.apply(cfg)
                strategy = make_strategy(vcfg.strategy)
                in_force[v.version] = (vcfg, strategy, CrisisRules.parse(vcfg.strategy, strategy))
            vcfg, strategy, rules = in_force[v.version]
            plans = plan_version_for(plan_versions, day)
            vcfg = with_plans(vcfg, plan_versions, plans)
            return _Day(self, portfolio, vcfg, strategy, instruments, working, tax, done, day, prev,
                        v.version, crisis, rules, bases, day >= split_orders_from,
                        book, plans, day >= sales_from, expect, mirrored,
                        expect_dividends, keep_cash, keep_of, unfunded, redirect,
                        replaced)  # fmt: skip

        day = clock.next_day(prev, working.positions())
        # What this run can read, stored before its first day is (crash-safe).
        basis = price_basis.load(self.db, portfolio_id)
        if day is not None and self.replay_prices is None:
            ids = {*instruments, *basis}
            price_basis.observe(self.db, portfolio_id, current, ids, basis, day)
            if view is not None:
                view.rebase(basis)
        while day is not None:
            restarted = view is not None and view.set_day(day)
            if restarted:
                # The original started a run here: it rebuilt the tax state with new prices.
                self.bar_cache = {}
                tax = tax_state(self.ledger.events(portfolio_id), prev)
            if drawdown_rule and day >= totals_from and (restarted or not corrected):
                events = self.ledger.events(portfolio_id)
                crisis.index = self._portfolio_index(portfolio, cfg, events, day, True)
                corrected = True
            before = copy.copy(crisis.index)
            step = open_day(day, prev)
            recorded = step.run()
            book.add(recorded, step.decisions)
            n_events += len(recorded)
            ordinal, flow = len(step.decisions), step._net_flow()
            for batch in book.closing_batches(day):
                if view is not None and view.set_day(day, batch):
                    self.bar_cache = {}
                    tax = tax_state(self.ledger.events(portfolio_id), day)
                late = open_day(day, day)
                booked = late.close(batch, ordinal)
                book.add(booked, late.decisions)
                n_events += len(booked)
                ordinal += len(late.decisions)
                if booked:  # the day now ends with another value and cashflow
                    flow += late._net_flow()
                    crisis.index = copy.copy(before)
                    crisis.index.commit(late.total, flow)
            prev = day
            n_days += 1
            day = clock.next_day(prev, working.positions())
            if progress is not None:
                rest = 0 if day is None else clock.count_after(prev, working.positions())
                progress(n_days, n_days + rest)
        if not n_days and not last and cfg.opening_positions and OPENING not in done:
            # Never end as done without the opening: no clock day exists to book it on.
            raise SimNotModelled(f"sim.opening_no_trading_day:{cfg.start_date}")
        if n_days and self.replay_prices is None:  # first read during the run (received shares)
            unseen = self.reads.read_instruments() - basis.keys()
            price_basis.observe(self.db, portfolio_id, current, unseen, basis, prev)
        # An update can bring a late action without a new clock day (same-day retry, weekend):
        # it is booked on the last simulated day instead of waiting for the next one.
        if not n_days and last and (to is None or to >= last) and self.action_days is None:
            recorded_today = list_decisions(self.db, portfolio_id, last)
            batch = 1 + max((d.payload.get("after_close", 0) for d in recorded_today), default=0)
            if depot is not None and until is not None:
                price_basis.follow(self.db, portfolio_id, depot, current, until, last, batch)
            basis = price_basis.load(self.db, portfolio_id)  # this run's prices, per batch
            price_basis.observe(
                self.db, portfolio_id, current, {*instruments, *basis}, basis, last, batch
            )
            if view is not None and depot is not None:
                view.rebase(basis)
                view.set_day(last, batch)
            late = open_day(last, last)
            booked = late.close(batch, len(recorded_today))
            n_events += len(booked)
            unseen = self.reads.read_instruments() - basis.keys()
            price_basis.observe(self.db, portfolio_id, current, unseen, basis, last, batch)
        return AdvanceResult(n_days, prev if n_days else last, n_events)

    def backtest(
        self, portfolio_id: str, end: date, progress: Progress | None = None
    ) -> AdvanceResult:
        """A historical run is an ``advance`` to ``end``; continuation is the same call later."""
        return self.advance(portfolio_id, end, progress)


def with_plans(
    cfg: SimConfig, versions: list[PlanVersion], version: PlanVersion | None
) -> SimConfig:
    """``cfg`` with the savings plans of ``version`` (``None``: unchanged).

    The instruments of all versions join the universe, so that whatever a plan bought stays
    priced and handled after the plan is gone.
    """
    if version is None:
        return cfg
    instruments = tuple(dict.fromkeys((*cfg.instruments, *plan_instruments(versions))))
    return replace(
        cfg, instruments=instruments, savings_amount=Decimal(0), savings_plans=version.plans
    )


MIRROR = "mirror:"  # causation prefix of a real cashflow copied into a shadow (``<MIRROR><seq>``)


@dataclass(frozen=True, slots=True)
class Followed:
    """The depot's cashflows a benchmark of the comparison report receives, as a shadow does."""

    flows: list[MirroredFlow]
    unfunded: Callable[[str], bool]
    weights: Mapping[str, Any]
    replaced: Mapping[str, tuple[int, int, str]]


@dataclass(frozen=True, slots=True)
class MirroredFlow:
    """A real booking of the source depot that a shadow takes over."""

    key: str
    day: date
    event: LedgerEvent
    linked: tuple[LedgerEvent, ...] = ()  # its order fee and the taxes the broker withheld

    @property
    def amount(self) -> Decimal:
        assert isinstance(self.event, Deposit | Withdrawal)
        return self.event.amount.amount


def external_flow(e: LedgerEvent) -> Decimal | None:
    """Value an event brings into (+) or takes out of (-) the portfolio from outside."""
    if isinstance(e, Deposit):
        return e.amount.amount
    if isinstance(e, Withdrawal):
        return -e.amount.amount
    if isinstance(e, TransferIn):
        return e.value.amount
    return None


def net_flows(events: list[LedgerEvent]) -> dict[date, Decimal]:
    """Net external inflow per day, to keep the portfolio index clean."""
    out: dict[date, Decimal] = {}
    for e in events:
        if (amount := external_flow(e)) is not None:
            d = e.event_time.date()
            out[d] = out.get(d, Decimal(0)) + amount
    return out


def fund_prices(
    store: MarketStore,
    split_rules_from: int = 0,
    until: date | None = None,
    staleness_days: int = MAX_STALENESS_DAYS,
) -> FundPrices:
    """Per-unit fund value at the first and last trading day of a year (§ 18 Abs. 1 InvStG).

    Closes are split-adjusted to the year-end share count; ``None`` if a price is missing.
    Years before ``split_rules_from`` were booked by versions up to 1.1.5 and are rebuilt as
    booked (:meth:`Simulator.split_rules_from`). ``until`` cuts the year short (forecast
    before 31 December): the year-end price is then the last close up to that day.
    """

    def prices(iid: str, year: int) -> FundYear | None:
        last = date(year, 12, 31) if until is None else min(until, date(year, 12, 31))
        end = store.price_as_of(iid, last, staleness_days)
        first = next((b for b in store.bars(iid) if b.day >= date(year, 1, 1)), None)
        if end.close is None or first is None or first.day > last:
            return None
        start = first.close
        actions = store.corporate_actions(iid, last)
        since = date(year - 1, 12, 31)
        if year >= split_rules_from:
            # A close on or after the ex-date is already a post-split price.
            actions, since = effective_actions(actions), first.day
        for a in actions:
            if a.kind is CorporateActionKind.SPLIT and a.value > 0 and a.ex_date > since:
                start = start / a.value
        close = end.close
        if year >= split_rules_from and end.bar_date is not None:
            # A split after the last close of the year (no bar on its ex-date).
            for a in actions:
                if a.kind is CorporateActionKind.SPLIT and a.value > 0 and a.ex_date > end.bar_date:
                    close = close / a.value
        return FundYear(start, close, first.day)

    return prices


def booked_fund_prices(
    db: Engine,
    store: MarketStore,
    portfolio_id: str,
    split_rules_from: int,
    last_day: date | None,
    basis: price_basis.Basis | None = None,
) -> FundPrices:
    """:func:`fund_prices` for a replay of a portfolio simulated up to ``last_day``.

    Booked years normally come from their ``Vorabpauschale`` events. Versions up to 1.2.4
    recorded none: such a year is read as the run that booked it saw the prices
    (``sim.basis``), so that prices added or corrected later do not change it (#304). A
    portfolio without a price basis (simulated before #246) reads the prices held now.
    """
    now = fund_prices(store, split_rules_from)
    seen: dict[int, FundPrices] = {}

    def as_booked(year: int) -> FundPrices:
        if last_day is None or year >= last_day.year:
            return now  # not settled yet
        with db.connect() as c:
            day = c.execute(  # the first simulated day of the next year booked it
                text("SELECT MIN(day) FROM valuation_snapshot WHERE portfolio_id=:p AND day>=:d"),
                {"p": portfolio_id, "d": date(year + 1, 1, 1).isoformat()},
            ).scalar()
        if day is None:
            return now
        known = price_basis.load(db, portfolio_id) if basis is None else basis
        view = price_basis.ReplayStore(store.data_dir, known)
        view.set_day(date.fromisoformat(day))
        return fund_prices(view, split_rules_from)

    def prices(iid: str, year: int) -> FundYear | None:
        if year not in seen:
            seen[year] = as_booked(year)
        return seen[year](iid, year)

    return prices


def _cost_basis(w: LedgerState) -> dict[str, Decimal]:
    out: dict[str, Decimal] = {}
    for lot in w.lots:
        out[lot.instrument_id] = out.get(lot.instrument_id, Decimal(0)) + lot.cost
    return out


def _execution(p: Proposal) -> str:
    """Stored on buy orders: under which fee conditions the order ran."""
    return "savings_plan" if p.savings_plan else "order"


def _jsonable(v: Any) -> Any:
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, list | tuple):
        return [_jsonable(x) for x in v]
    if isinstance(v, Decimal | date):
        return str(v) if isinstance(v, Decimal) else v.isoformat()
    return v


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
        config_version: int = 1,
        crisis: CrisisState | None = None,
        rules: CrisisRules | None = None,
        bases: dict[int, Decimal] | None = None,
        split_orders: bool = True,
        book: ActionBook | None = None,
        plans: PlanVersion | None = None,
        spare_small: bool = True,
        expect_plans: bool = False,
        mirrored: list[MirroredFlow] | None = None,
        expect_dividends: bool = False,
        keep_cash: bool = False,
        keep_of: str | None = None,
        unfunded: Callable[[str], bool] | None = None,
        redirect: Mapping[str, Any] | None = None,
        replaced: Mapping[str, tuple[int, int, str]] | None = None,
    ) -> None:
        self.plans = plans
        self.mirrored = mirrored or []  # what a shadow takes over of the depot (#392, #402)
        self.corrections: list[MirroredFlow] = []  # of this day, booked after its orders
        # ``keep_of``: the depot this shadow is the unchanged copy of. ``unfunded``: the plan
        # instalments a shadow leaves to the depot's confirmed executions.
        self.keep_of, self.unfunded = keep_of, unfunded
        self.redirect = redirect  # weights the depot's executions are bought with instead
        self.replaced = replaced or {}  # :meth:`Simulator.replaced_instalments` of the depot
        # The depot's confirmed executions booked today, to be bought by this shadow.
        self.copied_orders: list[tuple[str, Decimal, str]] = []
        # A real depot without auto-confirm: instalments wait for the broker (#381).
        self.expect_plans = expect_plans
        self.expectations: list[Expectation] = []
        # A real depot: dividends are expected, not booked; a branch of one keeps them (#401).
        self.expect_dividends, self.keep_cash = expect_dividends, keep_cash
        self.expected_dividends: list[dividend_expected.DividendExpectation] = []
        self.counted_in_vorab: list[str] = []
        self._estimator: TaxEngine | None = None
        self.spare_small = spare_small  # :meth:`Simulator.sale_rules_from`
        # Instalments of per-instrument plans booked today, not yet ordered.
        self.instalments: list[tuple[SavingsPlan, str, date]] = []
        self.reserved = Decimal(0)  # their cash, which a withdrawal of the day leaves alone
        self.book = book or ActionBook(portfolio.id, sim.reads, [], [], date.min)
        self.bases = {} if bases is None else bases
        self.split_orders = split_orders
        self.sim, self.cfg, self.strategy = sim, cfg, strategy
        self.crisis = crisis or CrisisState(PortfolioIndex(), None, False)
        self.rules = rules
        self.config_version = config_version
        self.pid, self.base = portfolio.id, portfolio.base_currency
        self.instruments, self.w, self.tax, self.done = instruments, working, tax, done
        self.day, self.prev = day, prev
        self.at = datetime.combine(day, time(0), tzinfo=UTC)
        self.fees: FeeProfile = cfg.fees()
        self.locked = cfg.locked()
        self.events: list[LedgerEvent] = []
        self.decisions: list[DecisionRecord] = []
        self.batch = 0  # > 0: late actions only, after the day's orders (:meth:`close`)
        self.ordinal = 0  # decision records the day already has
        self.total = Decimal(0)  # value at the end of ``close``
        self._px: dict[str, AsOfResult] = {}

    # -- bookkeeping ---------------------------------------------------------
    def emit(self, e: LedgerEvent) -> list[LedgerEvent]:
        """Sequence, validate and apply ``e``; returns the tax events it triggered."""
        e = replace(e, sequence=self.w.last_sequence + 1)
        self.w.apply(e)
        self.events.append(e)
        return self._book(self.tax.process(e))

    def _book(self, taxes: list[LedgerEvent]) -> list[LedgerEvent]:
        out: list[LedgerEvent] = []
        for t in taxes:
            t = replace(t, sequence=self.w.last_sequence + 1)
            self.w.apply(t)
            self.events.append(t)
            out.append(t)
        return out

    def _book_advance_tax(self, taxes: list[LedgerEvent]) -> None:
        """Book the tax on the Vorabpauschale; the investor pays in what cash does not cover.

        No money flows with the Vorabpauschale, so the investor has to provide the shortfall
        to the paying agent (§ 44 Abs. 1 Satz 7 EStG, applied to the Vorabpauschale by § 44
        Abs. 1b EStG). The simulation assumes the investor does so: the missing amount, and no
        more, is a ``Deposit`` from outside the portfolio (an external flow, not a return),
        with a decision record. Nothing is sold and no overdraft is used. The case that the
        investor does not pay (report to the tax office, § 44 Abs. 1 Satz 10-11) is not
        simulated.
        """
        due = sum(
            (t.amount.amount if isinstance(t, TaxPaid) else -t.amount.amount
             for t in taxes if isinstance(t, TaxPaid | TaxRefund)),
            Decimal(0),
        )  # fmt: skip
        cash = self.cash()
        missing = due - cash
        if missing <= 0:
            self._book(taxes)
            return
        did = self._decision_id()
        years = sorted({(t.causation_id or "").rpartition(":")[2] for t in taxes})
        # Dated like the first tax it pays for: event times must not go backwards. The tax
        # engine is not fed it here: a deposit is not taxable, and lot ids are ledger
        # sequences, so a replay that does see it names the same lots.
        deposit = Deposit(
            portfolio_id=self.pid,
            event_time=taxes[0].event_time,
            amount=Money(missing, self.base),
            causation_id=f"tax_shortfall:{self.day.isoformat()}",
            decision_id=did,
        )
        self._book(
            [
                deposit,
                *(
                    replace(t, decision_id=did) if isinstance(t, TaxPaid | TaxRefund) else t
                    for t in taxes
                ),
            ]
        )
        self._record(did, "tax_shortfall", "executed", "vorabpauschale_shortfall",
                     {"as_of": self.day.isoformat(), "year": ", ".join(years), "tax": str(due),
                      "cash_before": str(cash), "amount": str(missing),
                      "rationale": {"key": "tax.rationale.vorabpauschale_shortfall",
                                    "params": {}}})  # fmt: skip

    def _decision_id(self) -> str:
        return f"{self.pid}:{self.day.isoformat()}:{self.ordinal + len(self.decisions) + 1}"

    def _record(
        self, did: str, kind: str, outcome: str, reason: str | None, payload: dict[str, object]
    ) -> None:
        self.decisions.append(
            DecisionRecord(
                did,
                self.pid,
                self.day,
                self.ordinal + len(self.decisions) + 1,
                kind,
                self.strategy.ref,
                outcome,
                reason,
                payload,
                self.config_version,
            )  # fmt: skip
        )

    def price(self, iid: str) -> AsOfResult:
        if iid not in self._px:
            self._px[iid] = self._price_at(iid)
        return self._px[iid]

    def _price_at(self, iid: str, share_day: date | None = None) -> AsOfResult:
        return price_at(
            self.sim.reads,
            self.cfg,
            iid,
            self.day,
            MAX_STALENESS_DAYS,
            unbooked=self.book.unbooked_splits(self.day, self.batch),
            share_day=share_day,
        )

    def _count_expected_distributions(self) -> None:
        """Year turn of a real depot: the fund distributions still expected for the finished year
        reduce its Vorabpauschale (§ 18 Abs. 1 Satz 2 InvStG), as booked ones do."""
        if not self.expect_dividends or self.prev.year >= self.day.year:
            return
        for e in dividend_expected.listing(self.sim.db, self.keep_of or self.pid):
            # A shadow reads the depot's: also what the depot counted and confirmed later.
            if e.status != dividend_expected.EXPECTED and not (self.keep_of and e.in_vorab):
                continue
            inst = self.instruments.get(e.instrument_id)
            if inst and inst.type is InstrumentType.ETF and e.due.year == self.day.year - 1:
                self.tax.add_expected_distribution(e.instrument_id, e.gross, e.due)
                if not self.keep_of:
                    self.counted_in_vorab.append(e.key)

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
        self._count_expected_distributions()
        self._book_advance_tax(self.tax.start_day(self.day))  # Vorabpauschale of the previous year
        self._opening()
        savings_today = self._cashflows()
        self._corporate_actions()
        self._withdrawals()
        flow = self._net_flow()
        values, unpriced_now = self.values()

        def context() -> StepContext:
            return StepContext(
                self.day,
                self.cash(),
                savings_today,
                self.w.positions(),
                values,
                {i: (r.close if (r := self.price(i)).status is AsOfStatus.OK else None)
                 for i in self.cfg.instruments},
                self.prev if self.prev >= self.cfg.start_date else None,
                {i: self.instruments[i].type.value for i in self.cfg.instruments},
                _cost_basis(self.w),
                self.history,
                self.split_orders,
                frozenset(self.locked),
            )  # fmt: skip

        ctx = context()
        act = self._crisis(ctx, flow, unpriced_now)
        pause = act and self.rules is not None and self.rules.act != "rebalance"
        if self.instalments or self.copied_orders:
            self._savings_orders(pause)
            values, _ = self.values()
            ctx = context()  # the strategy sees the portfolio after the plans bought
        self.strategy.observe(ctx)
        proposals = self.strategy.propose()
        parent = self._strategy_decision(self.strategy.explain(), proposals, ctx)
        if act and self.rules is not None and not pause:
            weights: dict[str, Decimal] = self.strategy.weights  # type: ignore[attr-defined]
            common = Common.parse(self.cfg.strategy)
            proposals = rebalance_proposals(
                ctx,
                weights,
                self.rules.rebalance_band,
                # Before #242 the crisis rebalance used the default minimum order.
                common.min_order if ctx.split_orders else MIN_ORDER,
                common.deploy_threshold,
            )
        pool: Decimal | None = None  # cash after the sales of a switch (:class:`SwitchStrategy`)
        for p in proposals:
            if p.side is Side.BUY and p.share is not None:
                pool = self.cash() if pool is None else pool
                p = replace(p, amount=(pool * p.share).quantize(CENT, rounding=ROUND_DOWN))
            if p.side is not Side.HOLD:
                self._order(p, "proposal", parent,
                            "crisis_pause" if pause and p.side is Side.BUY else None)  # fmt: skip
        for f in self.corrections:
            self._take_over(f)
        values, unpriced = self.values()
        positions = sum(values.values(), Decimal(0))
        cash = self.cash()

        def store(c: Connection) -> None:
            insert_decisions(c, self.decisions)
            expectations.insert(c, self.pid, self.expectations)
            dividend_expected.insert(c, self.pid, self._own_expectations())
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

        recorded = self.sim.ledger.record(self.events, within=store)
        if self.counted_in_vorab:
            dividend_expected.counted_in_vorab(self.sim.db, self.pid, self.counted_in_vorab)
        self.crisis.index.commit(cash + positions, flow)
        return recorded

    def _own_expectations(self) -> list[dividend_expected.DividendExpectation]:
        return [] if self.keep_of else self.expected_dividends  # a shadow has no open items

    def close(self, batch: int, ordinal: int) -> list[LedgerEvent]:
        """Book late actions on an already simulated day; revalue it if anything moved."""
        self.batch, self.ordinal = batch, ordinal
        self._corporate_actions()
        if not self.events and not self.decisions:
            return []
        values, unpriced = self.values()
        positions = sum(values.values(), Decimal(0))
        cash = self.cash()
        self.total = cash + positions

        def store(c: Connection) -> None:
            insert_decisions(c, self.decisions)
            dividend_expected.insert(c, self.pid, self._own_expectations())
            if self.events:
                c.execute(
                    text("UPDATE valuation_snapshot SET cash_cents=:c, positions_cents=:v, "
                         "total_cents=:t, unpriced=:u WHERE portfolio_id=:p AND day=:d"),
                    {"p": self.pid, "d": self.day.isoformat(), "c": int(cash.scaleb(2)),
                     "v": int(positions.scaleb(2)), "t": int(self.total.scaleb(2)),
                     "u": unpriced},
                )  # fmt: skip

        return self.sim.ledger.record(self.events, within=store)

    def _net_flow(self) -> Decimal:
        """External inflows minus outflows booked today (none follows the strategy step)."""
        return sum((external_flow(e) or Decimal(0) for e in self.events), Decimal(0))

    def _crisis(self, ctx: StepContext, flow: Decimal, unpriced: int) -> bool:
        """Evaluate the crisis rules; a record on every level change. True: ``act`` is active."""
        st, rules = self.crisis, self.rules
        if rules is None:
            if st.level is not None:  # rules switched off by a new config version
                self._crisis_record(None, "resolved", "crisis_disabled", None, {})
                st.level = None
            return False
        total = ctx.cash + sum(ctx.values.values(), Decimal(0))
        drawdown = None if unpriced else st.index.drawdown(total, flow)
        bench = self.history(rules.benchmark) if rules.benchmark else []
        ev = evaluate(rules, self.day, drawdown, bench)
        extra = {"metrics": ev.metrics, "unavailable": ev.unavailable,
                 "benchmark": rules.benchmark,
                 "benchmark_as_of": bench[-1][0] if bench else None}  # fmt: skip
        if not ev.metrics:  # nothing measurable: stop visibly, never guess a level
            if not st.skipped:
                self._crisis_record(st.level, "skipped", "crisis_data_missing", st.level, extra)
            st.skipped = True
            return False
        st.skipped = False
        if ev.level is not st.level:
            outcome = ev.level.value if ev.level else "resolved"
            self._crisis_record(ev.level, outcome, None, st.level, extra, rules.act)
            st.level = ev.level
        return ev.level is Level.ACT

    def _crisis_record(
        self, level: Level | None, outcome: str, reason: str | None, prev: Level | None,
        extra: dict[str, Any], action: str | None = None,
    ) -> None:  # fmt: skip
        payload = {
            "as_of": self.day,
            "level": level.value if level else "none",
            "previous_level": prev.value if prev else "none",
            "action": action if level is Level.ACT else None,
            "rationale": {"key": f"crisis.rationale.{outcome}", "params": {}},
            **extra,
        }
        self._record(self._decision_id(), "crisis", outcome, reason, _jsonable(payload))

    def history(self, iid: str) -> list[tuple[date, Decimal]]:
        """Closes up to today (never later), adjusted for splits with ex-date up to today."""
        cache = self.sim.bar_cache
        if iid not in cache:
            seen: dict[date, Decimal] = {}
            for b in self.sim.reads.bars(iid):  # ordered by (day, provider): smallest provider wins
                seen.setdefault(b.day, b.close)
            cache[iid] = sorted(seen.items())
        out = [(d, c) for d, c in cache[iid] if d <= self.day]
        for a in effective_actions(self.sim.reads.corporate_actions(iid, self.day)):
            if a.kind is CorporateActionKind.SPLIT and a.value > 0:
                out = [(d, c / a.value if d < a.ex_date else c) for d, c in out]
        return out

    def _strategy_decision(
        self, ex: Explanation | None, proposals: list[Proposal], ctx: StepContext
    ) -> str | None:
        """Record why the strategy acted or held; orders reference it as ``strategy_decision``."""
        if ex is None:
            return None
        did = self._decision_id()
        acting = [p for p in proposals if p.side is not Side.HOLD]
        refs = {
            i: f"bar:{r.provider}:{i}:{r.bar_date}"
            for i in self.cfg.instruments
            if (r := self.price(i)).bar_date is not None
        }
        payload = {
            "as_of": self.day,
            "strategy_version": self.strategy.ref,
            "inputs": ex.inputs,
            "proposals": [
                {"instrument_id": p.instrument_id, "side": p.side.value, "amount": p.amount,
                 "quantity": p.quantity, "rationale": p.rationale,
                 **({"execution": _execution(p)} if p.side is Side.BUY else {})}
                for p in proposals
            ],
            "alternatives": ex.alternatives,
            "chosen": "hold" if not acting else ",".join(sorted({p.side.value for p in acting})),
            "rationale": {"key": ex.rationale_key, "params": ex.params},
            "data_refs": refs,
        }  # fmt: skip
        self._record(did, "strategy", "hold" if not acting else "decided", None, _jsonable(payload))
        return did

    def month_sold(self) -> Decimal:
        """Value sold so far in the current calendar month (stored decisions + today's)."""
        first = self.day.replace(day=1)
        total = Decimal(0)
        with self.sim.db.connect() as c:
            rows = c.execute(
                text("SELECT payload FROM decision WHERE portfolio_id=:p AND kind='proposal' "
                     "AND outcome='executed' AND day>=:a AND day<=:b"),
                {"p": self.pid, "a": first.isoformat(), "b": self.day.isoformat()},
            ).all()  # fmt: skip
        for (pl,) in rows:
            d = json.loads(pl)
            if d.get("side") == "sell":
                total += Decimal(d["value"])
        for r in self.decisions:
            if r.kind == "proposal" and r.outcome == "executed" and r.payload.get("side") == "sell":
                total += Decimal(r.payload["value"])
        return total

    def _opening(self) -> None:
        """Take over the existing depot once: one ``TransferIn`` lot per position."""
        positions = self.cfg.opening_positions
        if not positions or OPENING in self.done:
            return
        for p in positions:  # check all before booking any
            r = self.price(p.instrument_id)
            if r.close is None:  # nothing on the day or recent enough before it
                raise SimNotModelled(f"sim.opening_price_missing:{p.instrument_id}:{self.day}")
        # The quantities are those held before the start date: a split from then on is applied
        # to them right after, so the take-over is priced per share as held before it.
        before_start = self.cfg.start_date - timedelta(days=1)
        for p in positions:
            r = self._price_at(p.instrument_id, before_start)
            assert r.close is not None
            did = self._decision_id()
            ref = f"bar:{r.provider}:{p.instrument_id}:{r.bar_date}" if r.bar_date else None
            cost = round_cents(p.quantity * p.avg_cost)
            value = round_cents(p.quantity * r.close)
            self.emit(
                TransferIn(
                    portfolio_id=self.pid,
                    event_time=self.at,
                    instrument_id=p.instrument_id,
                    quantity=p.quantity,
                    cost=Money(cost, self.base),
                    value=Money(value, self.base),
                    price=r.close,
                    acquired_on=p.acquired,
                    tradable=p.tradable,
                    causation_id=OPENING,
                    decision_id=did,
                    data_ref=ref,
                )  # fmt: skip
            )
            info: dict[str, object] = {
                "instrument_id": p.instrument_id, "quantity": str(p.quantity), "cost": str(cost),
                "value": str(value), "price": str(r.close), "as_of": self.day.isoformat(),
            }  # fmt: skip
            if r.bar_date is not None:  # none: the user's manual price
                info["price_date"] = r.bar_date.isoformat()
            if ref is not None:
                info["data_ref"] = ref
            self._record(did, "opening", "executed", None, info)
        self.done.add(OPENING)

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
        if self.plans is not None:
            self._plan_deposits(self.plans)
        elif cfg.savings_amount > 0:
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
        # After the instalments: the depot's executions are paid from them.
        for f in self.mirrored:  # catching up like savings: a flow of a non-trading day comes next
            open_flow = f.day <= self.day and f.key not in self.done
            if open_flow and not isinstance(f.event, Withdrawal):  # withdrawals: ``_withdrawals``
                if isinstance(f.event, PositionCorrection) and f.day == self.day:
                    # it corrects the holdings at the end of its day: after that day's orders
                    self.corrections.append(f)
                else:
                    self._take_over(f)
                self.done.add(f.key)  # not ``savings_today``: no savings-plan fee conditions
        return savings_today

    def _copy(self, e: LedgerEvent, key: str) -> LedgerEvent:
        return replace(e, portfolio_id=self.pid, event_time=self.at, sequence=0,
                       causation_id=key, decision_id=None, source=SOURCE_SIM)  # fmt: skip

    def _take_over(self, f: MirroredFlow) -> None:
        """Book one real booking of the depot (:meth:`Simulator.mirrored_flows`); one the
        shadow cannot follow (it lacks the cash or the units) is a rejected record."""
        e = f.event
        if isinstance(e, Buy):
            fees = [x for x in f.linked if isinstance(x, Fee)]
            total = round_cents(e.quantity * e.price) + sum(
                (x.amount.amount for x in fees), Decimal(0)
            )
            info: dict[str, object] = {"instrument_id": e.instrument_id, "amount": str(total),
                                       "key": f.key}  # fmt: skip
            if self.keep_of is None:  # its own purchase, at its own price
                if (f.day.year, f.day.month, e.instrument_id) in self.replaced.values():
                    # it has that instalment's money, not the depot's spare cash for an extra fee
                    total = min(total, self.cash() - self.reserved)
                self.copied_orders.append((e.instrument_id, total, f.key))
                self.reserved += total
            elif total > self.cash():
                self._record(self._decision_id(), "savings_plan", "rejected",
                             "insufficient_cash", info)  # fmt: skip
            else:
                for x in (e, *fees):
                    self.emit(self._copy(x, f.key))
        elif isinstance(e, DividendPaid):
            self._take_dividend(f, e)
        elif isinstance(e, TaxPaid | TaxRefund):  # a recorded Vorabpauschale debit
            year = int((e.causation_id or "").rpartition(":")[2])
            tax = replace(e, portfolio_id=self.pid, event_time=self.at, sequence=0,
                          causation_id=vorab_cause(self.pid, year), decision_id=None,
                          data_ref=f.key)  # fmt: skip
            # Without the cash (the depot had it from a trade of its own) it is paid in.
            self._book_advance_tax([tax])
        else:
            try:
                self.emit(self._copy(e, f.key))
            except LedgerError:
                self._record(self._decision_id(), "broker_booking", "rejected",
                             "insufficient_cash", {"key": f.key})  # fmt: skip

    def _take_dividend(self, f: MirroredFlow, e: DividendPaid) -> None:
        """The depot's confirmed dividend for the units the shadow holds: the same booking with
        the broker's taxes if they are the same units, else the amount per unit."""
        assert self.keep_of is not None
        found = parse_ref(e.data_ref)
        ex_date = found[1] if found else f.day
        theirs = self._units_before(self.sim.ledger.events(self.keep_of), e.instrument_id, ex_date)
        mine = self._units_before(
            [*self.sim.ledger.events(self.pid), *self.events], e.instrument_id, ex_date
        )
        if mine <= 0:
            self._record(self._decision_id(), "dividend", "rejected", "not_held",
                         {"instrument_id": e.instrument_id, "key": f.key})  # fmt: skip
            return
        paid = self._copy(e, f.key)
        assert isinstance(paid, DividendPaid)
        same = theirs <= 0 or theirs == mine
        if not same:
            gross = round_cents(e.gross.amount * mine / theirs)
            held = round_cents(e.withholding.amount * gross / e.gross.amount)
            paid = replace(paid, gross=Money(gross, self.base), withholding=Money(held, self.base),
                           net=Money(gross - held, self.base))  # fmt: skip
        paid = replace(paid, sequence=self.w.last_sequence + 1)
        self.w.apply(paid)
        self.events.append(paid)
        real = [x for x in f.linked if isinstance(x, TaxPaid | TaxRefund)] if same else []
        entered = {x.kind for x in real}
        self._book(
            [
                t
                for t in self.tax.process(paid)
                if not (isinstance(t, TaxPaid | TaxRefund) and t.kind in entered)
            ]
        )
        # An entered 0 ("the broker withheld nothing") has only replaced the estimate above.
        self._book([self._copy(x, f.key) for x in real if x.amount.amount != 0])

    def _units_before(self, events: list[LedgerEvent], iid: str, day: date) -> Decimal:
        state = LedgerState(self.pid, allow_negative_cash=True)
        for x in sorted(events, key=lambda x: (x.event_time, x.sequence)):
            if x.event_time.date() < day and not isinstance(x, TaxPaid | TaxRefund):
                state.apply(replace(x, portfolio_id=self.pid))
        return state.position(iid)

    def _plan_deposits(self, version: PlanVersion) -> None:
        """Pay in every due instalment of the plans in force, catching up like ``savings_amount``.

        A version pays only what falls due from its first day on: earlier months belonged to
        the version before it (or to nobody, for a plan added later). A month already paid by
        the single ``savings_amount`` the plans replaced is not paid again.
        """
        since = max(self.cfg.start_date, version.effective_from)
        for plan in version.plans:
            y, m = since.year, since.month
            while (y, m) <= (self.day.year, self.day.month):
                due = savings_due_date(y, m, plan.day)
                key = f"savings:{plan.id}:{y:04d}-{m:02d}"
                open_month = key not in self.done and savings_key(due) not in self.done
                if self.unfunded is not None and self.unfunded(self._depot_key(plan, y, m)):
                    open_month = False  # the depot's confirmed execution brings the money
                if since <= due <= self.day and open_month and plan.pays_in(y, m):
                    if self.expect_plans:
                        self.expectations.append(
                            Expectation(key, plan.id, plan.instrument_id, due, plan.amount,
                                        expectations.EXPECTED)
                        )  # fmt: skip
                        self.done.add(key)
                        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
                        continue
                    self.emit(Deposit(portfolio_id=self.pid, event_time=self.at,
                                      amount=Money(plan.amount, self.base),
                                      causation_id=key))  # fmt: skip
                    self.done.add(key)
                    if self._depot_key(plan, y, m) not in self.replaced:  # else: the broker's
                        self.instalments.append((plan, key, due))
                        self.reserved += plan.amount
                y, m = (y + 1, 1) if m == 12 else (y, m + 1)

    def _depot_key(self, plan: SavingsPlan, y: int, m: int) -> str:
        """The depot's key of a shadow's instalment (a redirected plan carries a suffix)."""
        split = self.redirect is not None and len(self.redirect) > 1
        return f"savings:{plan.id[:-3] if split else plan.id}:{y:04d}-{m:02d}"

    def _savings_orders(self, pause: bool) -> None:
        """Buy each instalment's instrument under savings-plan fee conditions."""
        self.reserved = Decimal(0)
        for plan, key, due in self.instalments:
            self._order(
                Proposal(plan.instrument_id, Side.BUY, amount=plan.amount,
                         rationale="savings plan", savings_plan=True),
                "savings_plan",
                blocked="crisis_pause" if pause else None,
                extra={"savings_plan_id": plan.id, "month": f"{due.year:04d}-{due.month:02d}"},
                cause=key,
            )  # fmt: skip
        for iid, amount, key in self.copied_orders:
            targets = [(0, iid, amount)]
            if self.redirect is not None:  # redirected like its plans
                targets = split_amount(amount, {k: Decimal(v) for k, v in self.redirect.items()})
            for _, target, share in targets:
                self._order(
                    Proposal(target, Side.BUY, amount=share, rationale="savings plan",
                             savings_plan=True),
                    "savings_plan",
                    blocked="crisis_pause" if pause else None,
                    extra={"key": key},
                    cause=key,
                )  # fmt: skip

    # -- withdrawal plan -------------------------------------------------------
    def _mirrored_withdrawals(self) -> bool:
        """Pay the depot's real withdrawals that fall due, from the shadow's own cash and, if that
        does not cover them, by its own sales (like its withdrawal plan). False: a missing price
        stopped the step (retried on the next clock day)."""
        for f in self.mirrored:
            if isinstance(f.event, Withdrawal) and f.key not in self.done and f.day <= self.day:
                extra: dict[str, object] = {"mode": "real", "real_day": f.day.isoformat()}
                if not self._withdraw(f.key, f.amount, extra):
                    return False
                self.done.add(f.key)
        return True

    def _withdrawals(self) -> None:
        """Pay every due, unpaid monthly withdrawal (oldest first, catching up like savings)."""
        if not self._mirrored_withdrawals():
            return
        plan = self.cfg.withdrawal
        if plan is None:
            return
        y, m = parse_month(plan.start)
        last = (self.day.year, self.day.month)
        if plan.end is not None:
            last = min(last, parse_month(plan.end))
        y0 = y
        if (
            plan.mode is WithdrawalMode.PERCENT
            and (self.day.year, 1) <= last  # plan not yet over this year
            and self.day.year not in self.bases
            and self.day >= savings_due_date(y0, m, plan.day)
            and WITHDRAWAL_STOPPED not in self.done
            and not self._take_base(self.day.year)
        ):
            return  # blocked by missing data: retried on the next clock day
        amount = plan.amount
        while (y, m) <= last and WITHDRAWAL_STOPPED not in self.done:
            due = savings_due_date(y, m, plan.day)
            key = f"withdrawal:{y:04d}-{m:02d}"
            if m == 1 and y > y0 and plan.mode is WithdrawalMode.INDEXED:
                assert plan.indexation is not None
                amount = round_cents(amount * (1 + plan.indexation / 100))
            if self.cfg.start_date <= due <= self.day and key not in self.done:
                extra: dict[str, object] = {"mode": plan.mode.value}
                if plan.mode is WithdrawalMode.PERCENT:
                    assert plan.rate is not None
                    if y not in self.bases and not self._take_base(y):
                        return
                    amount = round_cents(self.bases[y] * plan.rate / 100 / 12)
                    extra |= {"base": str(self.bases[y]), "rate": str(plan.rate)}
                elif plan.mode is WithdrawalMode.INDEXED:
                    extra["indexation"] = str(plan.indexation)
                if not self._withdraw(key, amount, extra):
                    return  # blocked by missing data: retried on the next clock day
                self.done.add(key)
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)

    def _unusable(self, iid: str) -> str | None:
        """Why the position cannot be valued or sold today (``None``: it can)."""
        r = self.price(iid)
        return (
            "currency_not_modelled" if self.instruments[iid].currency != self.base
            else None if r.status is AsOfStatus.OK and r.close is not None
            else "price_stale" if r.status is AsOfStatus.STALE else "price_missing"
        )  # fmt: skip

    def _take_base(self, year: int) -> bool:
        """Fix the gross portfolio value (cash and positions) the percent plan uses for ``year``."""
        held = {i: q for i, q in sorted(self.w.positions().items()) if q > 0}
        for iid in held:
            if bad := self._unusable(iid):
                self._record(self._decision_id(), "withdrawal_base", "rejected", bad,
                             {"year": year, "instrument_id": iid,
                              "as_of": self.day.isoformat()})  # fmt: skip
                return False
        priced = (round_cents(q * (self.price(i).close or Decimal(0))) for i, q in held.items())
        base = round_cents(self.cash() + sum(priced, Decimal(0)))
        self.bases[year] = base
        self._record(self._decision_id(), "withdrawal_base", "executed", None,
                     {"year": year, "base": str(base), "as_of": self.day.isoformat()})  # fmt: skip
        return True

    def _withdraw(self, key: str, amount: Decimal, extra: dict[str, object]) -> bool:
        """Book one withdrawal; False if a missing price stopped the step (nothing booked)."""
        cash0 = self.cash() - self.reserved
        sales: list[tuple[str, Decimal]] = []
        left_out: list[str] = []
        reason = "withdrawal_from_cash"
        shortfall = False
        if cash0 < amount:
            held = {i: q for i, q in sorted(self.w.positions().items())
                    if q > 0 and i not in self.locked}  # fmt: skip
            for iid in held:
                if bad := self._unusable(iid):
                    self._record(self._decision_id(), "withdrawal", "rejected", bad,
                                 {"key": key, "amount": str(amount), "instrument_id": iid,
                                  "as_of": self.day.isoformat()})  # fmt: skip
                    return False
            planned = self._plan_sales(amount, held)
            if planned is None:
                self._record(
                    self._decision_id(),
                    "withdrawal",
                    "rejected",
                    "withdrawal_gross_up_failed",
                    {"key": key, "amount": str(amount), "as_of": self.day.isoformat()},
                )
                return False
            sales, shortfall = planned
            reason = "withdrawal_shortfall" if shortfall else "withdrawal_sold_to_fund"
            left_out = sorted(held.keys() - dict(sales).keys())
        done_sales: list[dict[str, str]] = []
        fees = tax = Decimal(0)
        for iid, qty in sales:
            did = self._decision_id()
            value, fee, t, ref, price = self._sell(iid, qty, did, key)
            fees += fee
            tax += t
            rec: dict[str, object] = {"instrument_id": iid, "side": "sell", "quantity": str(qty),
                   "price": str(price), "fee": str(fee), "value": str(value),
                   "data_ref": ref, "withdrawal": key}  # fmt: skip
            self._record(did, "withdrawal_sale", "executed", None, rec)
            keys = ("instrument_id", "quantity", "price", "value", "fee", "data_ref")
            done_sales.append({k: str(rec[k]) for k in keys})
        paid = min(amount, self.cash() - self.reserved)
        did = self._decision_id()
        if paid > 0:
            self.emit(Withdrawal(portfolio_id=self.pid, event_time=self.at,
                                 amount=Money(paid, self.base), causation_id=key,
                                 decision_id=did))  # fmt: skip
        if shortfall and not key.startswith(MIRROR):  # a real withdrawal does not end the plan
            self.done.add(WITHDRAWAL_STOPPED)
        rationale = {"key": f"withdrawal.rationale.{reason}", "params": {}}
        self._record(did, "withdrawal", "shortfall" if shortfall else "executed", reason,
                     {"key": key, "as_of": self.day.isoformat(), "amount": str(amount),
                      "paid": str(paid), "cash_before": str(cash0), "sales": done_sales,
                      "fees": str(fees), "tax": str(tax), "rationale": rationale,
                      **({"left_out": left_out} if left_out else {}),
                      **extra})  # fmt: skip
        return True

    def _sell(
        self, iid: str, qty: Decimal, did: str, cause: str | None = None
    ) -> tuple[Decimal, Decimal, Decimal, str, Decimal]:
        """Sell at the raw close with fee; returns value, fee, net tax booked, data ref, price.

        ``cause`` (a withdrawal key) is stored as ``causation_id`` of the Sell and Fee, so the
        taxes they trigger (``causation_id`` = ``<pid>:<sequence>``) can be attributed.
        """
        r = self.price(iid)
        assert r.close is not None
        price = r.close
        ref = f"bar:{r.provider}:{iid}:{r.bar_date}"
        value = round_cents(qty * price)
        fee = self.fees.fee(value, stock=self._is_stock(iid))
        taxes = self.emit(Sell(portfolio_id=self.pid, event_time=self.at, instrument_id=iid,
                               quantity=qty, price=price, currency=self.base, decision_id=did,
                               data_ref=ref, causation_id=cause))  # fmt: skip
        if fee > 0:
            taxes += self.emit(Fee(portfolio_id=self.pid, event_time=self.at,
                                   amount=Money(fee, self.base), instrument_id=iid,
                                   decision_id=did, data_ref=ref, causation_id=cause))  # fmt: skip
        net = Decimal(0)
        for t in taxes:
            if isinstance(t, TaxPaid):
                net += t.amount.amount
            elif isinstance(t, TaxRefund):
                net -= t.amount.amount
        return value, fee, net, ref, price

    def _dry_cash(self, sales: list[tuple[str, Decimal]]) -> Decimal:
        """Cash after ``sales`` incl. fees and tax settlement, on copies of the state."""
        w, tax, events, decisions = self.w, self.tax, self.events, self.decisions
        self.w, self.tax, self.events, self.decisions = copy.deepcopy(w), copy.deepcopy(tax), [], []
        try:
            for iid, qty in sales:
                self._sell(iid, qty, "dry-run")
            return self.cash() - self.reserved
        finally:
            self.w, self.tax, self.events, self.decisions = w, tax, events, decisions

    def _plan_sales(
        self, amount: Decimal, held: dict[str, Decimal]
    ) -> tuple[list[tuple[str, Decimal]], bool] | None:
        """The sales that fund ``amount`` and whether it is a shortfall; ``None``: not found.

        No position is sold that would bring no more than its fee: the others raise the
        amount. What cannot be sold this way stays in the portfolio.
        """
        if not self.spare_small:
            # Stored days replay as simulated (:meth:`Simulator.sale_rules_from`). Where cash
            # cannot pay a fee (only an alternative history gets there), today's rule applies.
            try:
                everything = list(held.items())
                if self._dry_cash(everything) < amount:
                    return everything, True
                funded = self._gross_up(amount, held)
                return None if funded is None else (funded, False)
            except LedgerError:
                pass
        everything = self._largest_first((i, q) for i, q in held.items() if self._beats_fee(i, q))
        while True:
            try:
                reachable = self._dry_cash(everything)
                break
            except LedgerError:  # the tax withheld before the fee leaves too little for it
                everything.pop()
        if reachable < amount:
            return everything, True
        funded = self._gross_up_over_fees(amount, everything)
        return None if funded is None else (funded, False)

    def _largest_first(self, sales: Iterable[tuple[str, Decimal]]) -> list[tuple[str, Decimal]]:
        """Largest value first, so its proceeds are there for the fees of the small ones.

        Ties are broken by cost basis and price; the instrument id decides only between
        positions that are alike in all three.
        """
        cost = _cost_basis(self.w)

        def key(sale: tuple[str, Decimal]) -> tuple[Decimal, Decimal, Decimal, str]:
            iid, qty = sale
            price = self.price(iid).close or Decimal(0)
            return -round_cents(qty * price), cost.get(iid, Decimal(0)), price, iid

        return sorted(sales, key=key)

    def _fee_of(self, iid: str, qty: Decimal) -> tuple[Decimal, Decimal]:
        """Value and fee of a sale of ``qty``."""
        value = round_cents(qty * (self.price(iid).close or Decimal(0)))
        return value, self.fees.fee(value, stock=self._is_stock(iid))

    def _beats_fee(self, iid: str, qty: Decimal) -> bool:
        value, fee = self._fee_of(iid, qty)
        return value > fee

    def _pro_rata(self, target: Decimal, held: dict[str, Decimal]) -> list[tuple[str, Decimal]]:
        """Parts of ``held``, in its order, worth about ``target`` together."""
        values = {i: round_cents(q * (self.price(i).close or Decimal(0))) for i, q in held.items()}
        frac = min(target / sum(values.values(), Decimal(0)), Decimal(1))
        sales = [
            (i, q if frac >= 1 else min(q, (q * frac).quantize(QTY, rounding=ROUND_UP)))
            for i, q in held.items()
        ]
        return [(i, q) for i, q in sales if q > 0]

    def _gross_up(
        self, amount: Decimal, held: dict[str, Decimal]
    ) -> list[tuple[str, Decimal]] | None:
        """Pro-rata sales whose proceeds, after fees and tax, lift cash to ``amount``.

        The gross sale value is raised by the remaining deficit until the dry run covers
        the withdrawal (bounded; ``None`` if it does not converge).
        """
        target = amount - (self.cash() - self.reserved)
        for _ in range(MAX_GROSS_UP_ROUNDS):
            sales = self._pro_rata(target, held)
            deficit = amount - self._dry_cash(sales)
            if deficit <= 0:
                return sales
            target += deficit
        return None

    def _gross_up_over_fees(
        self, amount: Decimal, everything: list[tuple[str, Decimal]]
    ) -> list[tuple[str, Decimal]] | None:
        """:meth:`_gross_up` without sales that bring no more than their fee.

        ``everything`` (largest first) covers ``amount``. A position whose part is too small
        is left out, the smallest first; a single remaining one sells more than needed to
        get over its fee. If the rest cannot cover the amount alone, ``everything`` is sold.
        """
        pool = dict(everything)
        need = amount - (self.cash() - self.reserved)
        target, rounds = need, 0
        while rounds < MAX_GROSS_UP_ROUNDS:
            sales = self._pro_rata(target, pool)
            small = [(i, q) for i, q in sales if not self._beats_fee(i, q)]
            deficit: Decimal | None = None
            if not small:
                try:
                    deficit = amount - self._dry_cash(sales)
                except LedgerError:
                    small = sales[-1:]
            if small and len(pool) > 1:
                del pool[small[-1][0]]
                target, rounds = need, 0
                continue
            if deficit is not None and deficit <= 0:
                return sales
            if all(q >= pool[i] for i, q in sales):
                return everything
            # Too small for the single position left: raise the sale by its fee.
            target += deficit if deficit is not None else self._fee_of(*small[0])[1] + CENT
            rounds += 1
        return None

    def _corporate_actions(self) -> None:
        # Received shares pay dividends and split like configured ones; one that left the
        # portfolio again can still have a late action for the time it was held.
        received = sorted(set(self.instruments) - set(self.cfg.instruments))
        for iid in (*self.cfg.instruments, *received):
            for a, _ in self.book.due(iid, self.prev, self.day, self.batch):
                ref = action_ref(a)
                late = a.ex_date <= self.prev
                held = self.book.entitled(a, self.events) if late else self.w.position(iid)
                if held <= 0:
                    continue
                if a.kind is CorporateActionKind.SPLIT:
                    self._split(iid, a, ref, late)
                elif a.kind is CorporateActionKind.DIVIDEND:
                    self._dividend(iid, held * a.value, ref, a if late else None)
                else:
                    self._structural(iid, a, ref, late)

    def _late_info(self, a: CorporateAction) -> dict[str, object]:
        info: dict[str, object] = {"ex_date": a.ex_date.isoformat(), "booking": "late"}
        if self.batch:
            info["after_close"] = self.batch
        return info

    def _split(self, iid: str, a: CorporateAction, ref: str, late: bool) -> None:
        """A split on time is just the event; a late one also gets a decision record."""
        did = self._decision_id() if late else None
        if did is not None:
            info = {"instrument_id": iid, "value": str(a.value), "data_ref": ref,
                    **self._late_info(a)}  # fmt: skip
            if self.book.changed_since(a, self.events):
                self._record(did, "split", "rejected", "late_split_position_changed", info)
                return
            if paid := self.book.dividends_from(iid, a.ex_date):
                info["unadjusted_dividends"] = ", ".join(d.isoformat() for d in paid)
        num, den = a.value.as_integer_ratio()
        self.emit(
            Split(
                portfolio_id=self.pid,
                event_time=self.at,
                instrument_id=iid,
                numerator=num,
                denominator=den,
                acquired_before=a.ex_date if late else None,
                decision_id=did,
                data_ref=ref,
            )  # fmt: skip
        )
        if did is not None:
            self._record(did, "split", "executed", None, info)

    def _hold_new(self, inst: Instrument) -> None:
        register(self.sim.ledger, inst)
        self.instruments.setdefault(inst.id, inst)

    def _structural(self, iid: str, a: CorporateAction, ref: str, late: bool) -> None:
        """Spin-off, stock/cash merger, delisting; missing inputs stop the action visibly."""
        did = self._decision_id()
        kind = a.kind.value
        info: dict[str, object] = {"instrument_id": iid, "value": str(a.value), "data_ref": ref}

        child = a.child_instrument_id
        if a.kind is CorporateActionKind.SPIN_OFF:
            info["child_instrument_id"] = child
        elif a.kind is CorporateActionKind.STOCK_MERGER:
            info["new_instrument_id"] = child
        if late:
            info |= self._late_info(a)
            if self.book.changed_since(a, self.events):
                self._record(did, kind, "rejected", "late_action_position_changed", info)
                return
            if self.book.received_share_changed(a, self.day, self.batch):
                self._record(did, kind, "rejected", "late_action_received_share_changed", info)
                return
        parent = self.instruments[iid]
        received, refusal = self.sim._check_action(a, parent, self.w.position(iid), self.base)
        if refusal is not None:
            self._record(did, kind, "rejected", refusal, info)
            return
        if received is not None:
            self._hold_new(received)
        ev: LedgerEvent
        if a.kind is CorporateActionKind.SPIN_OFF:
            assert child is not None and a.cost_share is not None
            ev = SpinOff(portfolio_id=self.pid, event_time=self.at, instrument_id=iid,
                         child_instrument_id=child, ratio=a.value, cost_share=a.cost_share,
                         acquired_before=a.ex_date if late else None,
                         decision_id=did, data_ref=ref)  # fmt: skip
        elif a.kind is CorporateActionKind.STOCK_MERGER:
            assert child is not None
            ev = StockMerger(portfolio_id=self.pid, event_time=self.at, instrument_id=iid,
                             new_instrument_id=child, ratio=a.value,
                             cash_per_share=a.cash_per_share or Decimal(0),
                             fraction_price=a.fraction_price, currency=parent.currency,
                             decision_id=did, data_ref=ref)  # fmt: skip
        elif a.kind is CorporateActionKind.DELISTING:
            ev = Delisting(portfolio_id=self.pid, event_time=self.at, instrument_id=iid,
                           settlement_price=a.value, currency=self.base,
                           decision_id=did, data_ref=ref)  # fmt: skip
        else:
            ev = CashMerger(portfolio_id=self.pid, event_time=self.at, instrument_id=iid,
                            cash_per_share=a.value, currency=self.base,
                            decision_id=did, data_ref=ref)  # fmt: skip
        # Dividends of the received share that were booked before these shares arrived.
        if (
            late
            and child is not None
            and (paid := self.book.dividends_from(child, a.ex_date, self.events))
        ):
            info["received_share_dividends"] = ", ".join(d.isoformat() for d in paid)
        self.emit(ev)
        self._record(did, kind, "executed", None, info)

    def _dividend(
        self, iid: str, gross_raw: Decimal, ref: str, late: CorporateAction | None
    ) -> None:
        did = self._decision_id()
        gross = round_cents(gross_raw)
        if gross <= 0:
            return
        info = {} if late is None else self._late_info(late)
        per_unit = None
        if late is not None:  # units held before the ex-date, restated by later splits
            units = gross_raw / late.value * self.book.split_factor_after(late, self.events)
            per_unit = (gross / units).quantize(QTY_QUANTUM, rounding=ROUND_HALF_EVEN)
        if self.instruments[iid].currency != self.base:
            self._record(did, "dividend", "rejected", "currency_not_modelled",
                         {"instrument_id": iid, "gross": str(gross), "data_ref": ref,
                          **info})  # fmt: skip
            return
        inst = self.instruments[iid]
        rule = (
            withholding_rule(inst.dividend_country, self.at.year)
            if inst.type is InstrumentType.STOCK
            else None
        )
        withheld = round_cents(gross * rule.withheld_rate) if rule else Decimal("0.00")
        if self.expect_dividends:
            self._expect_dividend(did, iid, gross, withheld, ref, info)
            return
        taxes = self.emit(
            DividendPaid(
                portfolio_id=self.pid,
                event_time=self.at,
                instrument_id=iid,
                gross=Money(gross, self.base),
                withholding=Money(withheld, self.base),
                net=Money(gross - withheld, self.base),
                acquired_before=None if late is None else late.ex_date,
                per_unit=per_unit,
                decision_id=did,
                data_ref=ref,
            )  # fmt: skip
        )
        div_seq = self.w.last_sequence - len(taxes)
        net = gross - withheld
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
        minimum = self.cfg.reinvest_min_amount
        minimum_rule: dict[str, str] = {}
        if minimum is not None:  # only with REINVEST (SimConfig); compared with the net amount
            below = net < minimum
            if below:
                share = Decimal(0)
            minimum_rule = {"rule": "below_minimum" if below else "minimum_reached",
                    "reinvest_min_amount": str(minimum)}  # fmt: skip
        reinvest = round_cents(net * share)
        payout = net - reinvest
        if self.keep_cash:  # as at the broker: neither reinvested nor paid out
            reinvest = payout = Decimal(0)
        self._record(did, "dividend", "executed", None,
                     {"instrument_id": iid, "gross": str(gross), "net_after_tax": str(net),
                      "mode": mode.value, "reinvest": str(reinvest), "payout": str(payout),
                      "data_ref": ref, **minimum_rule, **info})  # fmt: skip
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

    def _expect_dividend(
        self, did: str, iid: str, gross: Decimal, withheld: Decimal, ref: str,
        info: dict[str, object],
    ) -> None:  # fmt: skip
        """A real depot: nothing is booked until the broker's credit is confirmed (#401). The
        German tax is estimated on a fork of the tax state, so the depot's is untouched."""
        if self._estimator is None:  # dividends of one day share the allowance in the estimate
            self._estimator = self.tax.fork()
        event = DividendPaid(
            portfolio_id=self.pid, event_time=self.at, instrument_id=iid,
            gross=Money(gross, self.base), withholding=Money(withheld, self.base),
            net=Money(gross - withheld, self.base), data_ref=ref,
            sequence=self.w.last_sequence + 1 + len(self.expected_dividends),
        )  # fmt: skip
        tax = dict.fromkeys(("kapest", "soli", "kist"), Decimal("0.00"))
        for t in self._estimator.process(event):
            if isinstance(t, TaxPaid | TaxRefund) and t.kind in tax:
                tax[t.kind] += t.amount.amount if isinstance(t, TaxPaid) else -t.amount.amount
        e = dividend_expected.DividendExpectation(
            ref, iid, self.day, gross, withheld, tax["kapest"], tax["soli"], tax["kist"]
        )
        self.expected_dividends.append(e)
        self._record(did, "dividend", "expected", None,
                     {"instrument_id": iid, "gross": str(gross), "withholding": str(withheld),
                      "tax": str(sum(tax.values(), Decimal(0))), "net_after_tax": str(e.net),
                      "data_ref": ref, **info})  # fmt: skip

    def _buy_guardrail(self, iid: str, value: Decimal, fee: Decimal, cash: Decimal) -> str | None:
        """Hard limits on a buy; the reason key of the first one violated, else ``None``."""
        c = self.cfg
        values, _ = self.values()
        total = cash + sum(values.values(), Decimal(0))
        after = values.get(iid, Decimal(0)) + value
        if c.max_position_weight is not None and after > c.max_position_weight * total:
            return "guardrail_max_position_weight"
        is_stock = self.instruments[iid].type is InstrumentType.STOCK
        cap = c.max_single_stock_weight
        if is_stock and cap is not None and after > cap * total:
            return "guardrail_max_stock_weight"
        if is_stock and c.max_direct_stock_allocation is not None:
            stocks = sum(
                (v for i, v in values.items() if self.instruments[i].type is InstrumentType.STOCK),
                Decimal(0),
            )
            if stocks + value > c.max_direct_stock_allocation * total:
                return "guardrail_max_stock_allocation"
        if c.min_cash_weight is not None and cash - value - fee < c.min_cash_weight * total:
            return "guardrail_min_cash"
        return None

    def _is_stock(self, iid: str) -> bool:
        return self.instruments[iid].type is InstrumentType.STOCK

    def _order(
        self,
        p: Proposal,
        kind: str,
        parent: str | None = None,
        blocked: str | None = None,
        extra: dict[str, str] | None = None,
        cause: str | None = None,
    ) -> None:
        """Guardrails, execution at the raw close, fee; every outcome is a decision record."""
        did = self._decision_id()
        base: dict[str, object] = {
            "instrument_id": p.instrument_id, "side": p.side.value, "rationale": p.rationale,
            "amount": None if p.amount is None else str(p.amount),
            "quantity": None if p.quantity is None else str(p.quantity),
            **(extra or {}),
        }  # fmt: skip
        if p.side is Side.BUY:
            base["execution"] = _execution(p)
        if parent is not None:
            base["strategy_decision"] = parent

        def reject(reason: str) -> None:
            self._record(did, kind, "rejected", reason, base)

        if blocked:
            return reject(blocked)
        if did in self.sim.skip_decisions:
            return reject("counterfactual_skipped")
        iid = p.instrument_id
        if iid not in self.cfg.instruments:
            return reject("instrument_not_in_universe")
        if iid in self.locked:
            return reject("not_tradable")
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
            fee = self.fees.fee(
                amount,
                savings_plan=p.savings_plan,
                stock=self._is_stock(iid),
                reinvest=kind == "dividend_reinvest",
            )
            qty = ((amount - fee) / price).quantize(QTY, rounding=ROUND_DOWN)
            if qty <= 0:
                return reject("amount_too_small")
            value = round_cents(qty * price)
            if value + fee > cash:
                return reject("insufficient_cash")
            blocked = self._buy_guardrail(iid, value, fee, cash)
            if blocked:
                return reject(blocked)
            order: LedgerEvent = Buy(
                portfolio_id=self.pid, event_time=self.at, instrument_id=iid, quantity=qty,
                price=price, currency=self.base, decision_id=did, data_ref=ref,
                causation_id=cause,
            )  # fmt: skip
        else:
            qty = p.quantity if p.quantity is not None else Decimal(0)
            if qty <= 0:
                return reject("invalid_order")
            if qty > self.w.position(iid):
                return reject("guardrail_no_short")
            value = round_cents(qty * price)
            fee = self.fees.fee(value, stock=self._is_stock(iid))
            if cash + value - fee < 0:
                return reject("insufficient_cash")
            cap = self.cfg.max_monthly_turnover
            if cap is not None:
                values, _ = self.values()
                total = cash + sum(values.values(), Decimal(0))
                if self.month_sold() + value > cap * total:
                    return reject("guardrail_max_turnover")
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
                    causation_id=cause,
                )  # fmt: skip
            )
        self._record(did, kind, "executed", None,
                     {**base, "quantity": str(qty), "price": str(price), "fee": str(fee),
                      "value": str(value), "data_ref": ref})  # fmt: skip
