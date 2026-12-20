"""Benchmark comparison: benchmark series are read through the benchmark registry only."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime
from decimal import ROUND_DOWN, Decimal
from typing import Any

from foliosimlab.core.events import (
    Buy,
    DividendPaid,
    Fee,
    LedgerEvent,
    Sell,
    TaxPaid,
    TaxRefund,
)
from foliosimlab.core.money import round_cents
from foliosimlab.perf.metrics import (
    Series,
    index_growth,
    risk_figures,
    turnover,
    twr,
    twr_index,
    xirr,
)
from foliosimlab.research.benchmarks import (
    BenchmarkRef,
    BenchmarkRegistry,
    Registration,
)
from foliosimlab.sim.config import GUARDRAIL_FIELDS, SavingsPlan, SimConfig
from foliosimlab.sim.engine import external_flow

CENT = Decimal("0.01")


def benchmark_config(
    registry: BenchmarkRegistry, ref: BenchmarkRef, configured_at: datetime, base: SimConfig
) -> tuple[SimConfig, Registration]:
    """Sim config of a registered benchmark with the costs, taxes and cashflows of ``base``."""
    reg = registry.verify(ref, configured_at)
    d = reg.definition
    plans = base.savings_plans
    cfg = SimConfig.from_dict(
        {
            **base.to_dict(),
            **(
                {}
                if plans is None
                else {"savings_plans": [p.to_dict() for p in redirect_plans(plans, d.weights)]}
            ),
            **dict.fromkeys(GUARDRAIL_FIELDS),  # a benchmark is not subject to guardrails
            "instruments": list(d.instruments),
            "opening_positions": [],  # a benchmark starts with the depot's value in cash
            "strategy": d.strategy(),
        }
    )
    return cfg, reg


def redirect_plans(
    plans: Sequence[SavingsPlan], weights: Mapping[str, Decimal]
) -> tuple[SavingsPlan, ...]:
    """The same instalments on the same days, invested in a benchmark's instruments.

    Each amount is split by the benchmark weights (cents rounded down, the last instrument
    takes the rest); a part below one cent is left out.
    """
    out: list[SavingsPlan] = []
    targets = sorted(weights.items())
    total = sum(weights.values(), Decimal(0))
    for plan in plans:
        rest = plan.amount
        for n, (iid, weight) in enumerate(targets):
            last = n == len(targets) - 1
            share = rest if last else (plan.amount * weight / total).quantize(CENT, ROUND_DOWN)
            rest -= share
            if share > 0:
                pid = plan.id if len(targets) == 1 else f"{plan.id}{n:03d}"
                out.append(replace(plan, id=pid, instrument_id=iid, amount=share))
    return tuple(out)


DELTA_KEYS = ("twr", "xirr", "max_drawdown", "taxes", "fees", "dividends")


def external_flows(events: Sequence[LedgerEvent]) -> list[tuple[date, Decimal]]:
    """Dated external flows; opening positions flow in at their market value: not a return."""
    return [(e.event_time.date(), v) for e in events if (v := external_flow(e)) is not None]


def portfolio_metrics(
    series: Series,
    events: Sequence[LedgerEvent],
    risk_free: Decimal = Decimal(0),
    *,
    inception: bool,
) -> tuple[dict[str, Any], list[tuple[Any, Decimal]]]:
    """Performance metrics of a value series and its ledger events, plus the TWR index.

    ``inception``: the series starts on the portfolio's first day, so TWR, XIRR, CAGR and
    drawdown include what that day cost (``perf.metrics``). Volatility, Sharpe and Sortino
    describe the day-to-day returns and leave this one-off out; a series that is not daily is
    annualised by its observed spacing and flagged (:func:`perf.metrics.risk_figures`).
    An empty ``series`` (e.g. an unpriced observation) yields ``None`` metrics.
    """
    flows = external_flows(events)
    risk = risk_figures(series, flows, risk_free)
    index = twr_index(series, flows, inception=inception)
    annual_growth, drawdown, underwater = index_growth(index, series)
    metrics: dict[str, Any] = {
        "twr": twr(series, flows, inception=inception),
        "xirr": xirr(series, flows, inception=inception),
        "cagr": annual_growth,
        "volatility": risk.pop("volatility"),
        "max_drawdown": drawdown if index else None,
        "time_under_water_days": underwater if index else None,
        "sharpe": risk.pop("sharpe"),
        "sortino": risk.pop("sortino"),
        **risk,  # annualisation flag of a series that is not daily
        "turnover": turnover(
            [round_cents(e.quantity * e.price) for e in events if isinstance(e, Buy | Sell)], series
        ),
        "fees": sum((e.amount.amount for e in events if isinstance(e, Fee)), Decimal(0)),
        "taxes": sum(
            (
                e.amount.amount * (1 if isinstance(e, TaxPaid) else -1)
                for e in events
                if isinstance(e, TaxPaid | TaxRefund)
            ),
            Decimal(0),
        ),
        "dividends": sum(
            (e.gross.amount for e in events if isinstance(e, DividendPaid)), Decimal(0)
        ),
    }
    return metrics, index


def metric_deltas(
    actual: dict[str, Any], alternative: dict[str, Any], keys: Sequence[str] = DELTA_KEYS
) -> dict[str, Decimal | None]:
    """``alternative - actual`` per metric; ``None`` where either side is not computable."""
    return {
        k: None if actual.get(k) is None or alternative.get(k) is None
        else alternative[k] - actual[k]
        for k in keys
    }  # fmt: skip
