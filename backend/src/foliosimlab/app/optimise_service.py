"""Portfolio optimisation run: point-in-time returns, optimiser, informational trade list.

Reads market data only through ``MarketStore`` rows dated on/before ``as_of``. The result is a
suggestion for research; nothing here creates ledger events or orders.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

from sqlalchemy import Engine

from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.core.instruments import InstrumentType
from foliosimlab.core.money import round_cents
from foliosimlab.data.adjust import return_closes
from foliosimlab.data.store import MarketStore
from foliosimlab.perf.metrics import date_spans, is_daily, observed_steps_per_year
from foliosimlab.perf.optimise import (
    WEIGHT_PLACES,
    Constraints,
    OptimiseError,
    optimise,
)
from foliosimlab.sim.basis import day_prices
from foliosimlab.sim.config import SimConfig
from foliosimlab.sim.engine import MAX_STALENESS_DAYS, Simulator

NOT_MODELLED = ["taxes", "fees", "fx", "liquidity"]
MAX_GAP_DAYS = 7  # longer holes in the shared price dates are missing data, not a holiday
DEFAULT_LOOKBACK = 756  # about three years of daily returns


def run_optimise(
    engine: Engine,
    store: MarketStore,
    pid: str,
    *,
    objective: str,
    as_of: date | None = None,
    risk_aversion: Decimal = Decimal(1),
    max_weight: Decimal = Decimal(1),
    type_bounds: dict[str, tuple[Decimal, Decimal]] | None = None,
    lookback: int = DEFAULT_LOOKBACK,
) -> dict[str, Any]:
    ledger = LedgerService(engine)
    sim = Simulator(ledger, store, engine)
    try:
        cfg = sim.config(pid)
    except KeyError:
        raise OptimiseError("sim.portfolio_unknown") from None
    day = as_of or sim.last_day(pid)
    if day is None:
        raise OptimiseError("optimise.no_as_of")
    held = ledger.state(pid, datetime.combine(day, time.max, UTC)).positions()
    ids = sorted(
        {*cfg.instruments, *held} - cfg.locked().keys()
    )  # not tradable: left alone  # held: also shares from spin-offs and mergers
    instruments = {i: ledger.get_instrument(i) for i in ids}
    kinds = {
        i: "equity" if x.type is InstrumentType.STOCK else "fund" for i, x in instruments.items()
    }
    closes = {}
    price_only = False
    for iid in ids:
        closes[iid], adjusted = return_closes(store, iid, day)
        price_only = price_only or not adjusted
    base = {"as_of": day.isoformat(), "not_modelled": NOT_MODELLED, "price_return_only": price_only}
    # Stale or missing history stops the run with a visible status; no weights are invented.
    stale = [i for i in ids if not closes[i] or (day - max(closes[i])).days > MAX_STALENESS_DAYS]
    if stale:
        return {**base, "status": "stale_data", "instrument_ids": stale}
    common = sorted(set.intersection(*(set(c) for c in closes.values())) if closes else set())
    common = common[-(lookback + 1) :]
    spans = date_spans(common)
    if not is_daily(spans):  # mean and covariance are annualised with 252 days
        return {
            **base,
            "status": "prices_not_daily",
            "steps_per_year": str(observed_steps_per_year(spans)),
        }
    gaps = [
        b.isoformat()
        for a, b in zip(common, common[1:], strict=False)
        if (b - a).days > MAX_GAP_DAYS
    ]
    if gaps:
        return {**base, "status": "data_gap", "gap_ends": gaps[:10]}
    returns = {
        i: [closes[i][b] / closes[i][a] - 1 for a, b in zip(common, common[1:], strict=False)]
        for i in ids
    }
    result = optimise(
        returns, kinds, objective=objective, risk_aversion=risk_aversion,
        constraints=Constraints(max_weight, type_bounds),
    )  # fmt: skip
    if result["status"] != "ok":
        return {**base, **result}
    weights: dict[str, Decimal] = result["weights"]
    out = {**base, **result, "weights": {k: str(v) for k, v in weights.items()}}
    out["trades"] = _trades(engine, ledger, store, cfg, pid, day, instruments, weights)
    return out


def _trades(
    engine: Engine,
    ledger: LedgerService,
    store: MarketStore,
    cfg: SimConfig,
    pid: str,
    day: date,
    instruments: dict[str, Any],
    target: dict[str, Decimal],
) -> dict[str, Any]:
    """Informational difference to the current holdings (invested value, cash excluded)."""
    state = ledger.state(pid, datetime.combine(day, time.max, UTC))
    held = state.positions()
    # The prices of the stored value of that day, of all held positions (#314).
    prices = day_prices(
        engine, store, cfg, pid, MAX_STALENESS_DAYS, ledger.events(pid),
        ledger.get_portfolio(pid).allow_negative_cash, held, day,
    )  # fmt: skip
    if prices is None:
        return {"status": "price_changed", "items": []}
    values: dict[str, Decimal] = {}
    for iid in sorted(target):
        quantity = held.get(iid, Decimal(0))
        if quantity == 0:
            values[iid] = Decimal(0)
            continue
        price = prices[iid]
        if price.close is None:
            return {"status": "unpriced", "items": []}
        values[iid] = round_cents(quantity * price.close)
    total = sum(values.values(), Decimal(0))
    if total <= 0:
        return {"status": "no_holdings", "items": []}
    currencies = {instruments[i].currency for i in target if values[i] != 0 or target[i] != 0}
    single = len(currencies) == 1
    items: list[dict[str, Any]] = []
    deltas: list[Decimal] = []
    for iid in sorted(target):
        current = (values[iid] / total).quantize(WEIGHT_PLACES, ROUND_HALF_EVEN)
        delta = target[iid] - current
        deltas.append(delta)
        items.append(
            {
                "instrument_id": iid,
                "current_weight": str(current),
                "target_weight": str(target[iid]),
                "delta_weight": str(delta),
                "side": "buy" if delta > 0 else "sell" if delta < 0 else "hold",
                # Amounts only in one currency; no FX conversion is invented.
                "value": str(round_cents(delta * total)) if single else None,
                "currency": min(currencies) if single else None,
            }
        )
    turnover = sum((abs(d) for d in deltas), Decimal(0)) / 2
    return {"status": "ok", "items": items, "turnover": str(turnover), "invested_value": str(total)}
