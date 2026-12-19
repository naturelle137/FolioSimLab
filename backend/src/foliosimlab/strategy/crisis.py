"""Crisis rules: deterministic, explainable reactions to market stress (observe / review / act).

The rules live in the strategy spec under ``crisis`` and are therefore part of the
versioned strategy configuration (``sim.versions``); a change applies from the next
simulation step and never re-interprets past days. Example (``docs/strategies.md``)::

    crisis:
      benchmark: WORLD_ETF            # instrument for the benchmark metrics
      volatility_window_days: 20      # N daily returns for the volatility
      annualisation_days: 252         # volatility is scaled by sqrt(this)
      act: pause_buys                 # or ``rebalance``
      rebalance_band: "0.05"          # only for ``rebalance``
      portfolio_drawdown:  {observe: "0.10", review: "0.20", act: "0.30"}
      benchmark_drawdown:  {observe: "0.10", review: "0.20", act: "0.30"}
      benchmark_volatility: {observe: "0.25", review: "0.40", act: "0.60"}

Metrics (all point-in-time, i.e. computed from data up to and including the day):
  * portfolio drawdown  = 1 - index / running peak of the portfolio's time-weighted
                          index. The index is chained from end-of-day values with the
                          day's deposits/withdrawals removed, so savings instalments
                          and payouts never mask or fake a drawdown. Today's value is
                          the pre-trade valuation at the close.
  * benchmark drawdown  = 1 - close / highest close up to the day (split-adjusted).
  * benchmark volatility = sample standard deviation of the last N simple daily
                          returns * sqrt(``annualisation_days``).
A metric reaches a level when it is **at or above** that level's threshold (``>=``);
the crisis level of a day is the highest level any metric reaches. A metric whose data
is missing or stale (no valuation for a position, no recent benchmark bar, too short a
history) is *unavailable*, never approximated.

Levels: ``observe`` only logs, ``review`` adds an explained decision record, neither
changes the ledger. ``act`` applies the strategy-defined action to that day's
proposals: ``pause_buys`` drops the strategy's buy orders (cash stays cash),
``rebalance`` replaces the proposals by a rebalancing towards the strategy's target
weights (trims positions above target + band, buys deficits from cash on hand). Neither
can lever or short: orders still pass the engine's guardrails and cash checks.
A decision record (kind ``crisis``) is written whenever the level changes, with all
measured values; the latest record is the current level.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_DOWN, Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import Engine, text

from foliosimlab.strategy.base import (
    DEPLOY_THRESHOLD,
    MIN_ORDER,
    Proposal,
    Side,
    StepContext,
    split_savings,
)

CENT = Decimal("0.01")
QTY = Decimal("0.000001")
MAX_STALENESS_DAYS = 5  # a benchmark bar older than this is stale (same as the engine's)


class Level(StrEnum):
    OBSERVE = "observe"
    REVIEW = "review"
    ACT = "act"


LEVELS = tuple(Level)  # ascending severity
METRICS = ("portfolio_drawdown", "benchmark_drawdown", "benchmark_volatility")
ACTIONS = ("pause_buys", "rebalance")
_KEYS = {"benchmark", "volatility_window_days", "annualisation_days", "act", "rebalance_band",
         *METRICS}  # fmt: skip


def _dec(v: Any, name: str) -> Decimal:
    try:
        d = Decimal(str(v))
    except Exception as exc:
        raise ValueError(f"crisis {name} must be a number") from exc
    if not d.is_finite():
        raise ValueError(f"crisis {name} must be a number")
    return d


@dataclass(frozen=True, slots=True)
class CrisisRules:
    thresholds: dict[str, dict[Level, Decimal]]
    benchmark: str | None = None
    volatility_window_days: int = 20
    annualisation_days: int = 252
    act: str = "pause_buys"
    rebalance_band: Decimal = Decimal("0.05")

    @classmethod
    def parse(cls, spec: dict[str, Any], strategy: object | None = None) -> CrisisRules | None:
        """Rules of a strategy spec (``None`` without ``crisis``); ``ValueError`` if unusable.

        ``strategy`` (when given) is checked for the ``rebalance`` action, which needs
        target weights; other strategies are reported as not modelled.
        """
        raw = spec.get("crisis")
        if raw is None:
            return None
        if not isinstance(raw, dict):
            raise ValueError("crisis must be a mapping")
        if unknown := sorted(set(raw) - _KEYS):
            raise ValueError(f"unknown crisis parameter {unknown[0]!r}")
        thresholds: dict[str, dict[Level, Decimal]] = {}
        for metric in METRICS:
            if raw.get(metric) is None:
                continue
            levels = raw[metric]
            if not isinstance(levels, dict) or not levels or set(levels) - set(LEVELS):
                raise ValueError(f"crisis {metric} needs thresholds for observe, review, act")
            parsed = {Level(k): _dec(v, f"{metric}.{k}") for k, v in levels.items()}
            ordered = [parsed[lv] for lv in LEVELS if lv in parsed]
            pairs = zip(ordered, ordered[1:], strict=False)
            if any(t <= 0 for t in ordered) or any(a >= b for a, b in pairs):
                raise ValueError(f"crisis {metric} thresholds must be positive and increasing")
            if metric.endswith("drawdown") and ordered[-1] > 1:
                raise ValueError(f"crisis {metric} thresholds must be at most 1")
            thresholds[metric] = parsed
        if not thresholds:
            raise ValueError("crisis needs at least one of " + ", ".join(METRICS))
        benchmark = raw.get("benchmark")
        if any(m.startswith("benchmark") for m in thresholds) and not benchmark:
            raise ValueError("crisis benchmark metrics need a benchmark instrument")
        window, ann = raw.get("volatility_window_days", 20), raw.get("annualisation_days", 252)
        if not isinstance(window, int) or not isinstance(ann, int) or window < 2 or ann < 1:
            raise ValueError("volatility_window_days must be >= 2, annualisation_days >= 1")
        act = str(raw.get("act", "pause_buys"))
        if act not in ACTIONS:
            raise ValueError(f"crisis act must be one of {', '.join(ACTIONS)}")
        band = _dec(raw.get("rebalance_band", "0.05"), "rebalance_band")
        if not Decimal(0) <= band < 1:
            raise ValueError("crisis rebalance_band must be within [0, 1)")
        if act == "rebalance" and strategy is not None and not hasattr(strategy, "weights"):
            raise ValueError(
                "crisis act 'rebalance' needs target weights (target_weights, core_satellite);"
                " not modelled for this strategy kind"
            )
        return cls(thresholds, None if benchmark is None else str(benchmark), window, ann, act,
                   band)  # fmt: skip

    def level_of(self, metric: str, value: Decimal) -> Level | None:
        """Highest level whose threshold ``value`` reaches (``>=``), else ``None``."""
        hit = [lv for lv, t in self.thresholds[metric].items() if value >= t]
        return max(hit, key=LEVELS.index) if hit else None


# -- metrics ---------------------------------------------------------------------


def drawdown_of(closes: list[Decimal]) -> Decimal | None:
    """1 - last / highest, ``None`` for an empty series or a non-positive peak."""
    if not closes or (peak := max(closes)) <= 0:
        return None
    return 1 - closes[-1] / peak


def realised_volatility(closes: list[Decimal], window: int, annualisation: int) -> Decimal | None:
    """Annualised sample volatility of the last ``window`` simple returns; ``None`` if too short."""
    if len(closes) < window + 1 or any(c <= 0 for c in closes[-window - 1 :]):
        return None
    tail = closes[-window - 1 :]
    rets = [b / a - 1 for a, b in zip(tail, tail[1:], strict=False)]
    mean = sum(rets, Decimal(0)) / window
    var = sum(((r - mean) ** 2 for r in rets), Decimal(0)) / (window - 1)
    return (var * annualisation).sqrt()


@dataclass(slots=True)
class PortfolioIndex:
    """Time-weighted index of the portfolio built from end-of-day values and net cashflows."""

    prev: Decimal = Decimal(0)  # previous end-of-day value
    index: Decimal = Decimal(1)
    peak: Decimal = Decimal(1)

    def _next(self, value: Decimal, flow: Decimal) -> Decimal:
        return self.index * (value - flow) / self.prev if self.prev > 0 else self.index

    def drawdown(self, value: Decimal, flow: Decimal) -> Decimal:
        """Drawdown if the day closed at ``value`` (does not change the state)."""
        idx = self._next(value, flow)
        return 1 - idx / max(self.peak, idx)

    def commit(self, value: Decimal, flow: Decimal) -> None:
        self.index = self._next(value, flow)
        self.peak = max(self.peak, self.index)
        self.prev = value

    @classmethod
    def rebuild(cls, totals: list[tuple[date, Decimal]], flows: dict[date, Decimal]
                ) -> PortfolioIndex:  # fmt: skip
        """Replay of the stored end-of-day values: identical to the live state."""
        out = cls()
        for day, value in totals:
            out.commit(value, flows.get(day, Decimal(0)))
        return out


# -- evaluation ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Evaluation:
    level: Level | None
    metrics: dict[str, dict[str, Any]]  # metric -> {value, level}
    unavailable: list[str] = field(default_factory=list)


def evaluate(
    rules: CrisisRules, day: date, portfolio_drawdown: Decimal | None,
    benchmark: list[tuple[date, Decimal]],
) -> Evaluation:  # fmt: skip
    """Measure every configured metric from data up to ``day`` and derive the level."""
    closes = [c for _, c in benchmark]
    fresh = bool(benchmark) and (day - benchmark[-1][0]).days <= MAX_STALENESS_DAYS
    values: dict[str, Decimal | None] = {
        "portfolio_drawdown": portfolio_drawdown,
        "benchmark_drawdown": drawdown_of(closes) if fresh else None,
        "benchmark_volatility": (
            realised_volatility(closes, rules.volatility_window_days, rules.annualisation_days)
            if fresh else None
        ),
    }  # fmt: skip
    metrics: dict[str, dict[str, Any]] = {}
    unavailable: list[str] = []
    levels: list[Level] = []
    for m in METRICS:
        if m not in rules.thresholds:
            continue
        v = values[m]
        if v is None:
            unavailable.append(m)
            continue
        lv = rules.level_of(m, v)
        limits = {k.value: t for k, t in rules.thresholds[m].items()}
        metrics[m] = {"value": v, "level": lv.value if lv else None, "thresholds": limits}
        if lv:
            levels.append(lv)
    level = max(levels, key=LEVELS.index) if levels else None
    return Evaluation(level, metrics, unavailable)


# -- act -------------------------------------------------------------------------


def rebalance_proposals(
    ctx: StepContext,
    weights: dict[str, Decimal],
    band: Decimal,
    min_order: Decimal = MIN_ORDER,
    deploy_threshold: Decimal = DEPLOY_THRESHOLD,
) -> list[Proposal]:  # fmt: skip
    """Trim positions above ``target + band`` back to target, buy deficits from cash on hand.

    Sell proceeds are not spent the same day (their fee is unknown here); an ``act`` level
    that persists finishes the rebalancing on the following days. No leverage, no shorting.
    """
    total = ctx.cash + sum(ctx.values.values(), Decimal(0))
    sells: list[Proposal] = []
    deficits: dict[str, Decimal] = {}
    for iid, w in sorted(weights.items()):
        price = ctx.prices.get(iid)
        value = ctx.values.get(iid, Decimal(0))
        if price is None or total <= 0 or iid in ctx.locked:
            continue
        if value > (w + band) * total:
            qty = min(((value - w * total) / price).quantize(QTY, rounding=ROUND_DOWN),
                      ctx.positions.get(iid, Decimal(0)))  # fmt: skip
            if qty > 0:
                sells.append(Proposal(iid, Side.SELL, quantity=qty, rationale="crisis rebalance"))
        elif (d := w * total - value) > 0:
            deficits[iid] = d
    need = sum(deficits.values(), Decimal(0))
    buys: list[Proposal] = []
    if need > 0 and ctx.cash > 0:
        scale = min(Decimal(1), ctx.cash / need)
        for iid, d in deficits.items():
            amount = (d * scale).quantize(CENT, rounding=ROUND_DOWN)
            if amount >= min_order:
                buys.append(Proposal(iid, Side.BUY, amount=amount, rationale="crisis rebalance"))
    return sells + split_savings(buys, ctx, min_order, deploy_threshold)


# -- persisted state (rebuilt from the ledger and the decision log) --------------


def last_crisis(engine: Engine, portfolio_id: str) -> tuple[Level | None, str | None]:
    """Level and outcome of the latest crisis record (``(None, None)`` without one)."""
    with engine.connect() as c:
        row = c.execute(
            text("SELECT payload, outcome FROM decision WHERE portfolio_id=:p AND kind='crisis' "
                 "ORDER BY day DESC, ordinal DESC LIMIT 1"),
            {"p": portfolio_id},
        ).one_or_none()  # fmt: skip
    if row is None:
        return None, None
    lv = json.loads(row[0]).get("level")
    return (Level(lv) if lv in LEVELS else None), row[1]


def stored_totals(engine: Engine, portfolio_id: str) -> list[tuple[date, Decimal]]:
    with engine.connect() as c:
        rows = c.execute(
            text("SELECT day, total_cents FROM valuation_snapshot WHERE portfolio_id=:p "
                 "ORDER BY day"),
            {"p": portfolio_id},
        ).all()  # fmt: skip
    return [(date.fromisoformat(d), Decimal(cents).scaleb(-2)) for d, cents in rows]
