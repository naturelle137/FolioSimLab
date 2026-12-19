"""Benchmark comparison: benchmark series are read through the benchmark registry only."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from decimal import ROUND_DOWN, Decimal, DecimalException
from typing import Any

from foliosimlab.core.events import (
    Buy,
    Deposit,
    DividendPaid,
    Fee,
    LedgerEvent,
    Sell,
    TaxPaid,
    TaxRefund,
    TransferIn,
    Withdrawal,
)
from foliosimlab.core.money import round_cents
from foliosimlab.perf.metrics import (
    Series,
    cagr,
    daily_returns,
    max_drawdown,
    sharpe,
    sortino,
    turnover,
    twr,
    twr_index,
    volatility,
    xirr,
)
from foliosimlab.research.benchmarks import (
    BenchmarkRef,
    BenchmarkRegistry,
    Registration,
)
from foliosimlab.sim.config import GUARDRAIL_FIELDS, SavingsPlan, SimConfig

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


def portfolio_metrics(
    series: Series, events: Sequence[LedgerEvent], risk_free: Decimal = Decimal(0)
) -> tuple[dict[str, Any], list[tuple[Any, Decimal]]]:
    """Performance metrics of a value series and its ledger events, plus the TWR index.

    An empty ``series`` (e.g. an unpriced observation) yields ``None`` metrics.
    """
    flows = [  # opening positions flow in at their market value: not a return
        (
            e.event_time.date(),
            e.value.amount
            if isinstance(e, TransferIn)
            else e.amount.amount * (1 if isinstance(e, Deposit) else -1),
        )
        for e in events
        if isinstance(e, Deposit | Withdrawal | TransferIn)
    ]
    returns = [r for _, r in daily_returns(series, flows)]
    index = twr_index(series, flows)
    drawdown, underwater = max_drawdown(index)
    try:
        annual_growth = cagr(index)
    except DecimalException:
        annual_growth = None
    metrics: dict[str, Any] = {
        "twr": twr(series, flows),
        "xirr": xirr(series, flows),
        "cagr": annual_growth,
        "volatility": volatility(returns),
        "max_drawdown": drawdown if index else None,
        "time_under_water_days": underwater if index else None,
        "sharpe": sharpe(returns, risk_free),
        "sortino": sortino(returns, risk_free),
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
