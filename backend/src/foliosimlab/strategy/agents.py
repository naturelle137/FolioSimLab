"""The MVP strategies: passive benchmark, static core-satellite, rule-based hybrid.

All three only *propose* (the engine applies the hard guardrails and executes)
and are deterministic functions of the observed context. They share one
principle: cashflow rebalancing first, i.e. new money is spent on the most
underweight positions and nothing is sold unless a rule explicitly asks for it.
Every decision day yields an ``Explanation`` with an i18n rationale key.

Hybrid scoring uses only price data (no fundamentals; nothing is invented):
  * value proxy      = mean close over ``value_window_days`` / last close - 1
                       (a discount to the long-run average price),
  * quality proxy    = 1 - maximum drawdown over ``quality_window_days``
                       (shallow drawdowns ~ stable profitability; a *proxy*),
  * momentum (12-1)  = close(t - skip) / close(t - lookback) - 1, skipping the most
                       recent month (Jegadeesh/Titman short-term reversal).
Each factor is turned into an average-rank percentile within the universe
(0..1) and combined with the configured weights into a score in 0..1.
History is split-adjusted but not dividend-adjusted (price return).
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Any

from foliosimlab.strategy.base import (
    CENT,
    DEPLOY_THRESHOLD,
    MIN_ORDER,
    Explanation,
    Proposal,
    Side,
    StepContext,
    StrategyBase,
    split_savings,
)

QTY = Decimal("0.000001")
SIX = Decimal("0.000001")
# KapESt 25 % (EStG § 32d (1)) + Solidaritätszuschlag 5.5 % of it (SolzG § 4): 26.375 %.
# Used only as a switching *hurdle* heuristic; the real tax comes from the tax engine.
TAX_HURDLE_RATE = Decimal("0.26375")


def _dec(v: Any, name: str) -> Decimal:
    try:
        return Decimal(str(v))
    except Exception as exc:
        raise ValueError(f"{name} must be a number") from exc


def _opt(spec: dict[str, Any], key: str) -> Decimal | None:
    return None if spec.get(key) is None else _dec(spec[key], key)


@dataclass(frozen=True, slots=True)
class Common:
    cash_reserve: Decimal  # fraction of the portfolio value never invested by the strategy
    min_order: Decimal  # smallest order amount (base currency)
    deploy_threshold: Decimal  # idle cash (fraction of value) that triggers a decision day

    @classmethod
    def parse(cls, spec: dict[str, Any]) -> Common:
        c = cls(
            _dec(spec.get("cash_reserve", "0"), "cash_reserve"),
            _dec(spec.get("min_order", MIN_ORDER), "min_order"),
            _dec(spec.get("deploy_threshold", DEPLOY_THRESHOLD), "deploy_threshold"),
        )
        if not Decimal(0) <= c.cash_reserve < Decimal(1):
            raise ValueError("cash_reserve must be within [0, 1)")
        if c.min_order <= 0 or c.deploy_threshold < 0:
            raise ValueError("min_order must be positive, deploy_threshold not negative")
        return c


def _total(ctx: StepContext) -> Decimal:
    return ctx.cash + sum(ctx.values.values(), Decimal(0))


def _budget(ctx: StepContext, common: Common) -> Decimal:
    return max(ctx.cash - common.cash_reserve * _total(ctx), Decimal(0))


def _is_review_day(ctx: StepContext) -> bool:
    """First clock day of a calendar month (stateless, so a resumed run behaves alike)."""
    p = ctx.prev_day
    return p is None or (p.year, p.month) != (ctx.day.year, ctx.day.month)


def _decision_day(ctx: StepContext, common: Common) -> bool:
    total = _total(ctx)
    idle = _budget(ctx, common) >= max(common.deploy_threshold * total, common.min_order)
    return _is_review_day(ctx) or ctx.savings_today > 0 or idle


def buy_deficits(
    ctx: StepContext, weights: dict[str, Decimal], common: Common
) -> tuple[list[Proposal], list[dict[str, Any]]]:
    """Spend the cash budget on the positions furthest below their target weight."""
    total = _total(ctx)
    budget = _budget(ctx, common)
    skipped: list[dict[str, Any]] = []
    deficits: dict[str, Decimal] = {}
    for iid, w in sorted(weights.items()):
        if iid in ctx.locked:
            skipped.append({"action": "buy", "instrument_id": iid, "reason_key": "not_tradable"})
            continue
        if ctx.prices.get(iid) is None:
            skipped.append({"action": "buy", "instrument_id": iid, "reason_key": "no_price_today"})
            continue
        d = w * total - ctx.values.get(iid, Decimal(0))
        if d > 0:
            deficits[iid] = d
    need = sum(deficits.values(), Decimal(0))
    out: list[Proposal] = []
    if need > 0 and budget > 0:
        scale = min(Decimal(1), budget / need)
        for iid, d in deficits.items():
            amount = (d * scale).quantize(CENT, rounding=ROUND_DOWN)
            if amount >= common.min_order:
                out.append(Proposal(iid, Side.BUY, amount=amount, rationale="cashflow rebalancing"))
    return split_savings(out, ctx, common.min_order, common.deploy_threshold), skipped


def _hold(key: str, params: dict[str, Any], inputs: dict[str, Any],
          alternatives: list[dict[str, Any]]) -> tuple[list[Proposal], Explanation]:  # fmt: skip
    return (
        [Proposal("", Side.HOLD, rationale=key)],
        Explanation(key, params, inputs, alternatives),
    )


def _inputs(ctx: StepContext) -> dict[str, Any]:
    total = _total(ctx)
    return {
        "cash": ctx.cash,
        "total_value": total,
        "savings_today": ctx.savings_today,
        "weights": {i: v / total for i, v in sorted(ctx.values.items()) if total > 0},
    }


class _Agent(StrategyBase):
    """Computes ``(proposals, explanation)`` once per ``observe``; serves both getters."""

    def observe(self, ctx: StepContext) -> None:
        super().observe(ctx)
        self._proposals: list[Proposal] = []
        self._explanation: Explanation | None = None
        self._decide(ctx)

    def _decide(self, ctx: StepContext) -> None:
        raise NotImplementedError

    def _set(self, proposals: list[Proposal], explanation: Explanation) -> None:
        self._proposals, self._explanation = proposals, explanation

    def propose(self) -> list[Proposal]:
        return list(self._proposals)

    def explain(self) -> Explanation | None:
        return self._explanation


class PassiveStrategy(_Agent):
    """World-ETF benchmark: every cashflow is invested into one instrument."""

    def __init__(self, spec: dict[str, Any]) -> None:
        self.instrument = str(spec["instrument"])
        self.common = Common.parse(spec)
        self.ref = f"passive@{spec.get('version', 1)}"

    def _decide(self, ctx: StepContext) -> None:
        amount = _budget(ctx, self.common).quantize(CENT, rounding=ROUND_DOWN)
        if amount < self.common.min_order:
            return
        if self.instrument in ctx.locked:
            held = {"instrument_id": self.instrument, "amount": amount}
            self._set(*_hold("strategy.hold.not_tradable", held, _inputs(ctx), []))
            return
        buys = split_savings(
            [Proposal(self.instrument, Side.BUY, amount=amount, rationale="invest cashflow")],
            ctx,
            self.common.min_order,
            self.common.deploy_threshold,
        )
        if not buys:
            return
        amount = sum((p.amount or Decimal(0) for p in buys), Decimal(0))
        params: dict[str, Any] = {"instrument_id": self.instrument, "amount": amount}
        if ctx.prices.get(self.instrument) is None:
            self._set(*_hold("strategy.hold.no_price", params, _inputs(ctx), []))
            return
        self._set(buys, Explanation("strategy.passive.invest_cashflow", params, _inputs(ctx), []))


class CoreSatelliteStrategy(_Agent):
    """ETF core plus equal-weight satellite stocks; cashflow rebalancing first.

    ``rebalancing: cashflow`` never sells. ``band`` additionally sells the excess
    of a position that, even after spending the cash, exceeds its target by more
    than ``band`` (a taxable event, hence second choice).
    """

    def __init__(self, spec: dict[str, Any]) -> None:
        self.core = str(spec["core"])
        self.satellites = tuple(str(s) for s in spec.get("satellites", []))
        if not self.satellites or self.core in self.satellites:
            raise ValueError("satellites must be a non-empty list without the core")
        core_w = _dec(spec["core_weight"], "core_weight")
        if not Decimal(0) < core_w < Decimal(1):
            raise ValueError("core_weight must be within (0, 1)")
        sat_w = (Decimal(1) - core_w) / len(self.satellites)
        cap = _opt(spec, "max_single_stock_weight")
        if cap is not None and sat_w > cap:
            raise ValueError("satellite weight exceeds max_single_stock_weight")
        alloc = _opt(spec, "max_direct_stock_allocation")
        if alloc is not None and Decimal(1) - core_w > alloc:
            raise ValueError("satellite sleeve exceeds max_direct_stock_allocation")
        self.weights = {self.core: core_w, **{s: sat_w for s in self.satellites}}
        self.mode = str(spec.get("rebalancing", "cashflow"))
        if self.mode not in ("cashflow", "band"):
            raise ValueError("rebalancing must be 'cashflow' or 'band'")
        self.band = _dec(spec.get("band", "0.05"), "band")
        self.common = Common.parse(spec)
        self.ref = f"core_satellite@{spec.get('version', 1)}"

    def _decide(self, ctx: StepContext) -> None:
        if not _decision_day(ctx, self.common):
            return
        total = _total(ctx)
        buys, alts = buy_deficits(ctx, self.weights, self.common)
        bought: dict[str, Decimal] = {}
        for p in buys:
            bought[p.instrument_id] = bought.get(p.instrument_id, Decimal(0)) + (p.amount or 0)
        sells: list[Proposal] = []
        for iid, w in sorted(self.weights.items()):
            after = ctx.values.get(iid, Decimal(0)) + bought.get(iid, Decimal(0))
            price = ctx.prices.get(iid)
            if total <= 0 or price is None or iid in ctx.locked or after <= (w + self.band) * total:
                continue
            excess = after - w * total
            alt = {"action": "sell", "instrument_id": iid, "excess": excess.quantize(CENT),
                   "reason_key": "taxable_sell_avoided"}  # fmt: skip
            if self.mode == "band":
                qty = min((excess / price).quantize(QTY, rounding=ROUND_DOWN),
                          ctx.positions.get(iid, Decimal(0)))  # fmt: skip
                if qty > 0:
                    sells.append(
                        Proposal(iid, Side.SELL, quantity=qty, rationale="band rebalancing")
                    )
                    continue
            alts.append(alt)
        params: dict[str, Any] = {"core": self.core, "mode": self.mode}
        proposals = sells + buys
        if proposals:
            key = "strategy.core_satellite.rebalance" if sells else "strategy.core_satellite.invest"
            self._set(proposals, Explanation(key, params, _inputs(ctx), alts))
        else:
            self._set(*_hold("strategy.core_satellite.hold", params, _inputs(ctx), alts))


# -- hybrid ---------------------------------------------------------------------


def _at_or_before(hist: list[tuple[date, Decimal]], d: date) -> Decimal | None:
    i = bisect_right([x[0] for x in hist], d)
    return hist[i - 1][1] if i else None


def momentum_12_1(hist: list[tuple[date, Decimal]], day: date, lookback: int, skip: int
                  ) -> Decimal | None:  # fmt: skip
    old = _at_or_before(hist, day - timedelta(days=lookback))
    recent = _at_or_before(hist, day - timedelta(days=skip))
    if old is None or recent is None or old <= 0:
        return None
    return recent / old - 1


def value_proxy(hist: list[tuple[date, Decimal]], day: date, window: int) -> Decimal | None:
    closes = [c for d, c in hist if d >= day - timedelta(days=window)]
    if not closes or closes[-1] <= 0:
        return None
    return sum(closes, Decimal(0)) / len(closes) / closes[-1] - 1


def quality_proxy(hist: list[tuple[date, Decimal]], day: date, window: int) -> Decimal | None:
    closes = [c for d, c in hist if d >= day - timedelta(days=window)]
    if not closes:
        return None
    peak, worst = closes[0], Decimal(0)
    for c in closes:
        peak = max(peak, c)
        worst = max(worst, (peak - c) / peak)
    return Decimal(1) - worst


def percentile_ranks(values: dict[str, Decimal]) -> dict[str, Decimal]:
    """Average-rank percentile in 0..1 (ties share the mean rank); a lone value gets 0.5."""
    n = len(values)
    if n == 1:
        return {k: Decimal("0.5") for k in values}
    out: dict[str, Decimal] = {}
    for k, v in values.items():
        below = sum(1 for x in values.values() if x < v)
        equal = sum(1 for x in values.values() if x == v)
        out[k] = (Decimal(below) + Decimal(equal - 1) / 2) / (n - 1)
    return out


class HybridStrategy(_Agent):
    """Rule-based value + quality + 12-1 momentum ranking over a stock universe."""

    def __init__(self, spec: dict[str, Any]) -> None:
        self.core = str(spec["core"])
        self.universe = tuple(sorted(str(s) for s in spec["universe"]))
        if not self.universe or self.core in self.universe:
            raise ValueError("universe must be a non-empty list without the core")
        self.holdings = int(spec.get("holdings", 3))
        if not 1 <= self.holdings <= len(self.universe):
            raise ValueError("holdings must be within 1..len(universe)")
        f = spec.get("factor_weights", {"value": 1, "quality": 1, "momentum": 1})
        self.factor_w = {k: _dec(f.get(k, 0), f"factor_weights.{k}")
                         for k in ("value", "quality", "momentum")}  # fmt: skip
        if any(w < 0 for w in self.factor_w.values()) or sum(self.factor_w.values()) <= 0:
            raise ValueError("factor_weights must be non-negative with a positive sum")
        self.max_single = _dec(
            spec.get("max_single_stock_weight", "0.10"), "max_single_stock_weight"
        )
        self.max_alloc = _dec(spec.get("max_direct_stock_allocation", "0.30"),
                              "max_direct_stock_allocation")  # fmt: skip
        self.slot = min(self.max_alloc / self.holdings, self.max_single)
        self.min_advantage = _dec(spec.get("min_advantage", "0.15"), "min_advantage")
        self.tax_aware = bool(spec.get("tax_aware", True))
        self.lookback = int(spec.get("momentum_lookback_days", 365))
        self.skip = int(spec.get("momentum_skip_days", 30))
        self.value_window = int(spec.get("value_window_days", 1095))
        self.quality_window = int(spec.get("quality_window_days", 730))
        if not 0 < self.skip < self.lookback:
            raise ValueError("momentum_skip_days must be within (0, lookback)")
        self.common = Common.parse(spec)
        self.ref = f"hybrid@{spec.get('version', 1)}"

    def scores(self, ctx: StepContext) -> tuple[dict[str, Decimal], dict[str, str]]:
        """Combined score per eligible stock and the reasons the others are excluded."""
        raw: dict[str, tuple[Decimal, Decimal, Decimal]] = {}
        excluded: dict[str, str] = {}
        for iid in self.universe:
            hist = ctx.history(iid)
            if not hist or hist[0][0] > ctx.day - timedelta(days=self.lookback + 5):
                excluded[iid] = "insufficient_history"
                continue
            if (ctx.day - hist[-1][0]).days > 5:
                excluded[iid] = "stale_data"
                continue
            v = value_proxy(hist, ctx.day, self.value_window)
            q = quality_proxy(hist, ctx.day, self.quality_window)
            m = momentum_12_1(hist, ctx.day, self.lookback, self.skip)
            if v is None or q is None or m is None:
                excluded[iid] = "insufficient_history"
                continue
            raw[iid] = (v, q, m)
        if not raw:
            return {}, excluded
        ranks = [percentile_ranks({i: r[k] for i, r in raw.items()}) for k in range(3)]
        w = [self.factor_w["value"], self.factor_w["quality"], self.factor_w["momentum"]]
        denom = sum(w, Decimal(0))
        score = {
            i: (sum((w[k] * ranks[k][i] for k in range(3)), Decimal(0)) / denom).quantize(SIX)
            for i in raw
        }
        return score, excluded

    def _hurdle(self, ctx: StepContext, iid: str) -> Decimal:
        value, cost = ctx.values.get(iid, Decimal(0)), ctx.cost_basis.get(iid, Decimal(0))
        if self.tax_aware and value > cost > 0:
            return self.min_advantage + (value - cost) / value * TAX_HURDLE_RATE
        return self.min_advantage

    def _decide(self, ctx: StepContext) -> None:
        if not _decision_day(ctx, self.common):
            return
        score, excluded = self.scores(ctx)
        ranked = sorted(score, key=lambda i: (-score[i], i))
        universe = [i for i in self.universe if i not in ctx.locked]
        held = [i for i in universe if ctx.positions.get(i, Decimal(0)) > 0]
        chosen = list(held)
        alts: list[dict[str, Any]] = []
        buys_new = [
            i for i in ranked if i in universe and i not in held and ctx.prices.get(i) is not None
        ]
        free = max(self.holdings - len(chosen), 0)
        chosen += buys_new[:free]
        rest = buys_new[free:]
        sells: list[Proposal] = []
        swaps: list[dict[str, Any]] = []
        for worst in sorted((i for i in held if i in score), key=lambda i: (score[i], i)):
            if not rest or ctx.prices.get(worst) is None:
                break
            best, hurdle = rest[0], self._hurdle(ctx, worst)
            adv = score[best] - score[worst]
            if adv >= hurdle:
                sells.append(Proposal(worst, Side.SELL, quantity=ctx.positions[worst],
                                      rationale="switch to higher score"))  # fmt: skip
                chosen.remove(worst)
                chosen.append(rest.pop(0))
                swaps.append({"sell": worst, "buy": best, "advantage": adv, "hurdle": hurdle})
            else:
                alts.append({"action": "switch", "sell": worst, "buy": best, "advantage": adv,
                             "hurdle": hurdle, "reason_key": "advantage_below_hurdle"})  # fmt: skip
                break
        targets = {i: self.slot for i in chosen if i not in {p.instrument_id for p in sells}}
        targets[self.core] = Decimal(1) - self.slot * len(targets)
        buys, skipped = buy_deficits(ctx, targets, self.common)
        alts += skipped
        inputs = {**_inputs(ctx), "scores": score, "excluded": excluded, "held": held}
        params: dict[str, Any] = {"holdings": self.holdings, "min_advantage": self.min_advantage}
        proposals = sells + buys
        if swaps:
            self._set(proposals, Explanation("strategy.hybrid.switch", {**params, "swaps": swaps},
                                             inputs, alts))  # fmt: skip
        elif proposals:
            self._set(proposals, Explanation("strategy.hybrid.invest", params, inputs, alts))
        else:
            self._set(*_hold("strategy.hybrid.hold", params, inputs, alts))
