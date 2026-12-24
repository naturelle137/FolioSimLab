"""Counterfactual engine: replay a portfolio from a date with an alternative decision path.

The event-sourced ledger of a simulated portfolio is forked at ``fork_date`` into
an in-memory SQLite branch: ledger events, decision records and valuation
snapshots of the days *before* the fork are copied, the derived ledger state is
rebuilt by replay, and the ordinary ``Simulator`` then re-runs every clock day
from the fork up to the original ``last_day`` on the same market data, tax
profile, fee profile and cashflows (start capital, savings, dividends). The
original database is only read, never written, so the real history stays as it
was.

Alternatives (``Alternative.kind``):

``replay``    the original strategy versions unchanged; reproduces the original
              ledger exactly (the engine is deterministic).
``hold``      "do nothing": from the fork the strategy is ``hold``; savings and
              dividends are still booked per the portfolio's configuration.
``strategy``  an explicit strategy spec (``docs/strategies.md``) from the fork.
``version``   strategy and guardrails of another recorded config version of the
              same portfolio (``sim.versions``) from the fork.
``skip``      the original path, except that one recorded, executed order is
              rejected with the reason ``counterfactual_skipped``.

Output: the metrics of both paths via ``perf.compare.portfolio_metrics`` (TWR,
XIRR, maximum drawdown, taxes, fees, ...), their deltas, and the orders on which
the two paths differ. A simulation of a what-if; not investment advice.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.pool import StaticPool

from foliosimlab.app import portfolio_admin as admin
from foliosimlab.app.db import run_migrations
from foliosimlab.app.ledger_service import LedgerService, _ts
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.store import MarketStore
from foliosimlab.decisions.records import DecisionRecord, list_decisions
from foliosimlab.perf.compare import metric_deltas, portfolio_metrics
from foliosimlab.sim.basis import ReplayStore
from foliosimlab.sim.basis import load as load_basis
from foliosimlab.sim.engine import Simulator
from foliosimlab.sim.received import instrument_map
from foliosimlab.sim.versions import (
    add_version,
    list_plan_versions,
    list_versions,
    plan_instruments,
    version_for,
)
from foliosimlab.strategy.factory import make_strategy
from foliosimlab.strategy.inputs import check_references, check_shape

KINDS = ("replay", "hold", "strategy", "version", "skip")
ORDER_KINDS = (
    "proposal",
    "dividend_reinvest",
    "savings_plan",
)  # decision kinds that move money into/out of assets


class CounterfactualError(ValueError):
    """The request cannot be replayed; the message is a UI message key."""


@dataclass(frozen=True, slots=True)
class Alternative:
    kind: str
    strategy: dict[str, Any] | None = None
    version: int | None = None
    decision_id: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise CounterfactualError("counterfactual.unknown_alternative")
        needs = {"strategy": self.strategy, "version": self.version, "skip": self.decision_id}
        if self.kind in needs and needs[self.kind] is None:
            raise CounterfactualError(f"counterfactual.missing_{self.kind}")

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in (("kind", self.kind), ("strategy", self.strategy),
                                  ("version", self.version), ("decision_id", self.decision_id))
                if v is not None}  # fmt: skip


@dataclass(slots=True)
class Branch:
    """The in-memory fork: its own engine, ledger and simulator on the shared market data."""

    engine: Engine
    ledger: LedgerService
    sim: Simulator
    portfolio_id: str
    fork_date: date
    end: date


def _copy(src: Connection, dst: Connection, table: str, where: str, params: dict[str, Any]) -> None:
    for row in src.execute(text(f"SELECT * FROM {table} WHERE {where}"), params).mappings():
        cols = [str(c) for c in row]
        names, binds = ",".join(cols), ",".join(f":{c}" for c in cols)
        dst.execute(text(f"INSERT INTO {table} ({names}) VALUES ({binds})"), dict(row))


def _find_decision(engine: Engine, pid: str, decision_id: str) -> DecisionRecord:
    for r in list_decisions(engine, pid):
        if r.id == decision_id:
            if r.kind not in ORDER_KINDS or r.outcome != "executed":
                raise CounterfactualError("counterfactual.decision_not_an_executed_order")
            return r
    raise CounterfactualError("counterfactual.decision_unknown")


def fork(
    engine: Engine, store: MarketStore, portfolio_id: str, fork_date: date, alt: Alternative
) -> Branch:
    """Fork the ledger at ``fork_date`` and replay to the original ``last_day``.

    Everything strictly before ``fork_date`` is history shared with the original;
    ``fork_date`` is the first day on which the alternative applies.
    """
    source = Simulator(LedgerService(engine), store, engine)
    cfg = source.base_config(portfolio_id)  # KeyError: unknown portfolio
    last = source.last_day(portfolio_id)
    if last is None or not cfg.start_date <= fork_date <= last:
        raise CounterfactualError("counterfactual.fork_outside_history")
    versions = list_versions(engine, portfolio_id)
    # Savings plans may have added instruments after the creation config.
    universe = (*cfg.instruments, *plan_instruments(list_plan_versions(engine, portfolio_id)))
    skip = frozenset({_find_decision(engine, portfolio_id, alt.decision_id).id}
                     if alt.kind == "skip" and alt.decision_id else ())  # fmt: skip

    branch_engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    run_migrations(branch_engine)
    before = _ts(datetime.combine(fork_date, time(0), tzinfo=UTC))
    p = {"p": portfolio_id}
    day = {**p, "d": fork_date.isoformat()}
    with engine.connect() as src, branch_engine.begin() as dst:
        _copy(src, dst, "instrument", "1=1", {})
        _copy(src, dst, "portfolio", "id=:p", p)
        _copy(src, dst, "ledger_event", "portfolio_id=:p AND event_time<:t", {**p, "t": before})
        _copy(src, dst, "decision", "portfolio_id=:p AND day<:d", day)
        _copy(src, dst, "valuation_snapshot", "portfolio_id=:p AND day<:d", day)
        keep = "1=1" if alt.kind in ("replay", "skip") else "effective_from<:d"
        _copy(src, dst, "strategy_config_version", f"portfolio_id=:p AND {keep}", day)
        _copy(src, dst, "sim_portfolio", "portfolio_id=:p", p)
        # The plans are the investor's cashflows: every alternative keeps all their versions.
        _copy(src, dst, "savings_plan_version", "portfolio_id=:p", p)
        dst.execute(
            text("UPDATE sim_portfolio SET last_day=(SELECT MAX(day) FROM valuation_snapshot "
                 "WHERE portfolio_id=:p) WHERE portfolio_id=:p"),
            p,
        )  # fmt: skip
    ledger = LedgerService(branch_engine)
    ledger.rebuild(portfolio_id)  # derived state by replay of the copied events
    # The past is taxed and ordered as in the original (not judged by the branch's last day).
    branch = Simulator(ledger, store, branch_engine)
    branch.store_split_rules_from(portfolio_id, source.split_rules_from(portfolio_id))
    branch.store_credit_rules_from(portfolio_id, source.credit_rules_from(portfolio_id))
    branch.store_late_actions_from(portfolio_id, source.late_actions_from(portfolio_id))
    branch.store_order_rules_from(portfolio_id, source.order_rules_from(portfolio_id))
    branch.store_split_totals_from(portfolio_id, source.split_totals_from(portfolio_id))
    branch.store_sale_rules_from(portfolio_id, source.sale_rules_from(portfolio_id))
    if alt.kind in ("hold", "strategy", "version"):
        # On the portfolio's first day no version precedes the fork: the initial one is the base.
        base = version_for(
            [v for v in versions if v.effective_from < fork_date] or versions[:1], fork_date
        )
        if alt.kind == "version":
            target = next((v for v in versions if v.version == alt.version), None)
            if target is None:
                raise CounterfactualError("counterfactual.version_unknown")
            strategy, guards, reason = (
                target.strategy,
                target.guardrails,
                f"version {target.version}",
            )
        else:
            strategy = {"kind": "hold"} if alt.kind == "hold" else dict(alt.strategy or {})
            guards, reason = base.guardrails, alt.kind
        try:
            if alt.kind == "strategy":  # user input; a recorded version replays as it is
                master = InstrumentMaster(engine)
                check_shape(strategy)
                check_references(strategy, universe, lambda i: master.get(i) is not None)
            make_strategy(strategy)
            add_version(branch_engine, portfolio_id, fork_date, f"counterfactual: {reason}",
                        strategy, guards)  # fmt: skip
        except ValueError as exc:
            raise CounterfactualError(f"counterfactual.invalid_strategy:{exc}") from exc
    # Late bookings replay on the day the original made them, not on their ex-date.
    events = source.ledger.events(portfolio_id)
    held = instrument_map(source.ledger, universe, events)
    book = source.action_book(portfolio_id, store)
    prices = ReplayStore(store.data_dir, load_basis(engine, portfolio_id))
    sim = Simulator(
        ledger, store, branch_engine, skip, InstrumentMaster(engine),
        book.booking_days(held, last), book.booked_after_close, prices,
    )  # fmt: skip
    sim.cash_dividends = admin.kind_of(engine, portfolio_id) == "real"
    return Branch(branch_engine, ledger, sim, portfolio_id, fork_date, last)


def _series(engine: Engine, pid: str) -> list[tuple[date, Decimal]]:
    """Daily values; empty if any observation is unpriced (never join across a gap)."""
    with engine.connect() as c:
        rows = c.execute(
            text("SELECT day, total_cents, unpriced FROM valuation_snapshot "
                 "WHERE portfolio_id=:p ORDER BY day"),
            {"p": pid},
        ).all()  # fmt: skip
    if any(r.unpriced for r in rows):
        return []
    return [(date.fromisoformat(r.day), Decimal(r.total_cents).scaleb(-2)) for r in rows]


def _summary(engine: Engine, pid: str, risk_free: Decimal) -> dict[str, Any]:
    series = _series(engine, pid)
    events = LedgerService(engine).events(pid)
    metrics, _ = portfolio_metrics(series, events, risk_free, inception=True)  # whole history
    return {"final_value": series[-1][1] if series else None, "metrics": metrics}


def _orders(engine: Engine, pid: str, fork_date: date) -> dict[date, list[tuple[Any, ...]]]:
    out: dict[date, list[tuple[Any, ...]]] = {}
    for r in list_decisions(engine, pid):
        if r.day >= fork_date and r.kind in ORDER_KINDS:
            pl = r.payload
            out.setdefault(r.day, []).append((
                r.kind, pl.get("instrument_id"), pl.get("side"), r.outcome, r.reason_key,
                pl.get("quantity"), pl.get("value"), r.id,
            ))  # fmt: skip
    return out


def _diverging(
    actual: dict[date, list[tuple[Any, ...]]], other: dict[date, list[tuple[Any, ...]]]
) -> list[dict[str, Any]]:
    """Orders (without the record id) that only one of the two paths made, per day."""
    out: list[dict[str, Any]] = []
    for d in sorted(actual.keys() | other.keys()):
        a, b = actual.get(d, []), other.get(d, [])
        left, right = Counter(x[:-1] for x in a), Counter(x[:-1] for x in b)
        for path, mine, theirs, rows in (
            ("actual", left, right, a),
            ("counterfactual", right, left, b),
        ):
            for sig in sorted((mine - theirs).elements(), key=str):
                rid = next(x[-1] for x in rows if x[:-1] == sig)
                kind, iid, side, outcome, reason, qty, value = sig
                out.append({"day": d, "path": path, "decision_id": rid, "kind": kind,
                            "instrument_id": iid, "side": side, "outcome": outcome,
                            "reason": reason, "quantity": qty, "value": value})  # fmt: skip
    return out


def _jsonable(v: Any) -> Any:
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_jsonable(x) for x in v]
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, date):
        return v.isoformat()
    return v


def run_counterfactual(
    engine: Engine,
    store: MarketStore,
    portfolio_id: str,
    alt: Alternative,
    fork_date: date | None = None,
    risk_free: Decimal = Decimal(0),
) -> dict[str, Any]:
    """Replay ``portfolio_id`` with ``alt`` from ``fork_date`` and compare with the real path.

    ``fork_date`` defaults to the day of the skipped decision. Raises ``KeyError`` for an
    unknown portfolio and ``CounterfactualError`` for an impossible request.
    """
    if fork_date is None:
        if alt.kind != "skip" or alt.decision_id is None:
            raise CounterfactualError("counterfactual.fork_date_required")
        fork_date = _find_decision(engine, portfolio_id, alt.decision_id).day
    branch = fork(engine, store, portfolio_id, fork_date, alt)
    try:
        branch.sim.advance(portfolio_id, branch.end)
        if branch.sim.last_day(portfolio_id) != branch.end:
            raise CounterfactualError("counterfactual.branch_incomplete")
        actual = _summary(engine, portfolio_id, risk_free)
        other = _summary(branch.engine, portfolio_id, risk_free)
        deltas = metric_deltas(actual["metrics"], other["metrics"])
        fv = (actual["final_value"], other["final_value"])
        deltas["final_value"] = None if None in fv else fv[1] - fv[0]
        diverging = _diverging(_orders(engine, portfolio_id, fork_date),
                               _orders(branch.engine, portfolio_id, fork_date))  # fmt: skip
        reader = Simulator(LedgerService(engine), store.cached(), engine)
        split = reader.split_closed_days(portfolio_id)  # they distort the "actual" figures
    finally:
        branch.engine.dispose()
    result: dict[str, Any] = _jsonable(
        {
            "portfolio_id": portfolio_id,
            "fork_date": fork_date,
            "as_of": branch.end,
            "alternative": alt.to_dict(),
            "actual": actual,
            "counterfactual": other,
            "deltas": deltas,
            "diverging_decisions": diverging,
            **({"split_closed_day": split} if split else {}),
        }
    )
    return result  # fmt: skip


def alternative_from_dict(d: dict[str, Any]) -> Alternative:
    """Parse a JSON-like alternative (CLI/API/MCP): ``{"kind": ..., ...}``."""
    return Alternative(
        str(d.get("kind", "")),
        d.get("strategy"),
        None if d.get("version") is None else int(d["version"]),
        d.get("decision_id"),
    )
