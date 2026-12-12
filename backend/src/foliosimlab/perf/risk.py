"""Concentration and currency risk of a portfolio on one date (pure functions, ``Decimal`` only).

Weights are shares of the summed market value of all held positions (cash excluded), so they
add up to one. Every ratio is rounded half-even to ``WEIGHT_PLACES`` decimals at the output
boundary only; the Herfindahl index is computed from the unrounded weights.

Scope limits, reported to the user rather than approximated:

* Funds/ETFs count as one position in their fund currency unless the optional look-through is
  requested *and* the user imported a holdings version with ``as_of <=`` the evaluation date
  (``data.holdings``). Without such a version the fund stays opaque and is listed in
  ``not_looked_through``; constituents, sectors and countries are never invented.
* Look-through weights: a fund's constituent weights summing to 100 % +- 0.5 % are rescaled to
  100 %; a smaller sum leaves the remainder as ``unknown`` (currency, sector, country); a larger
  sum is inconsistent, so the fund stays opaque and is flagged in ``inconsistent_holdings``.
  Exposures are aggregated per constituent (ISIN, else name) across funds and direct holdings,
  so concentration and the Herfindahl index are computed on the aggregated exposures.
* Sector exposure uses only a sector the instrument carries. The instrument master has no
  sector field yet, so callers pass ``None`` and the exposure lands in ``"unknown"`` -- a sector
  is never guessed from names, tickers or fund types.
* A position without a usable price makes the whole result ``incomplete`` (no weights): a gap is
  never filled with an invented price.

Herfindahl-Hirschman index: ``HHI = sum(w_i ** 2)`` over position weights ``w_i`` (1/n for ``n``
equal positions, 1 for a single position); a standard concentration measure, not a tax rule.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

from foliosimlab.data.holdings import HoldingsVersion

WEIGHT_PLACES = Decimal("0.000001")
TOP_N = (1, 3, 5)
UNKNOWN = "unknown"
NOT_LOOKED_THROUGH = "not_looked_through"
LOOKED_THROUGH = "looked_through"
WEIGHT_TOLERANCE = Decimal("0.005")


@dataclass(frozen=True)
class Position:
    instrument_id: str
    value: Decimal | None  # market value as of the date; ``None`` = no usable price
    currency: str
    asset_type: str  # "equity" | "fund"
    sector: str | None = None  # only a sector the instrument really carries
    isin: str | None = None  # aggregation key with fund constituents
    holdings: HoldingsVersion | None = None  # point-in-time holdings of a fund, if imported


@dataclass(frozen=True)
class _Exposure:
    key: str
    value: Decimal
    currency: str
    sector: str
    country: str
    asset_type: str
    via: str | None = None


def _q(v: Decimal) -> Decimal:
    return v.quantize(WEIGHT_PLACES, rounding=ROUND_HALF_EVEN)


def _split(values: dict[str, Decimal], total: Decimal) -> dict[str, str]:
    return {k: str(_q(v / total)) for k, v in sorted(values.items())}


def _expose(
    p: Position, value: Decimal, look_through: bool, inconsistent: list[str], details: list[Any]
) -> list[_Exposure]:
    kind = p.asset_type
    h = p.holdings if look_through and kind == "fund" else None
    if h is not None:
        total = sum((c.weight for c in h.constituents), Decimal(0))
        if total > 1 + WEIGHT_TOLERANCE:
            inconsistent.append(p.instrument_id)
        else:
            scale = 1 / total if total and 1 - total <= WEIGHT_TOLERANCE else Decimal(1)
            out = [
                _Exposure(
                    c.key,
                    value * c.weight * scale,
                    c.currency or UNKNOWN,
                    c.sector or UNKNOWN,
                    c.country or UNKNOWN,
                    kind,
                    p.instrument_id,
                )
                for c in h.constituents
            ]
            rest = 1 - total * scale
            if rest:
                out.append(
                    _Exposure(
                        f"{UNKNOWN}:{p.instrument_id}",
                        value * rest,
                        UNKNOWN,
                        UNKNOWN,
                        UNKNOWN,
                        kind,
                        p.instrument_id,
                    )
                )
            details.append(
                {
                    "instrument_id": p.instrument_id,
                    "as_of": h.as_of.isoformat(),
                    "source": h.source,
                    "unknown": str(_q(rest)),
                }
            )
            return out
    return [
        _Exposure(
            (p.isin if look_through and p.isin else p.instrument_id),
            value,
            p.currency,
            p.sector or UNKNOWN,
            UNKNOWN,
            kind,
        )
    ]


def compute_risk(positions: Sequence[Position], look_through: bool = False) -> dict[str, Any]:
    """Risk breakdown; ``status`` is ``empty``, ``incomplete`` (unpriced positions) or ``ok``."""
    held = [p for p in positions if p.value != 0]
    missing = sorted(p.instrument_id for p in held if p.value is None)
    result: dict[str, Any] = {"status": "ok", "unpriced": missing}
    if not held:
        return {**result, "status": "empty"}
    if missing:
        return {**result, "status": "incomplete"}
    priced = [(p, p.value) for p in held if p.value is not None]
    total = sum((v for _, v in priced), Decimal(0))
    if total <= 0:
        return {**result, "status": "incomplete"}  # short/negative values: not modelled
    inconsistent: list[str] = []
    details: list[dict[str, str]] = []
    exposures = [e for p, v in priced for e in _expose(p, v, look_through, inconsistent, details)]
    merged: dict[str, list[_Exposure]] = {}
    for e in exposures:
        merged.setdefault(e.key, []).append(e)
    totals = {k: sum((e.value for e in es), Decimal(0)) for k, es in merged.items()}
    weights = sorted(((v / total, k) for k, v in totals.items()), key=lambda t: (-t[0], t[1]))
    # Unknown remainders are not positions: they may be many small holdings, so they stay
    # out of top-N / HHI (which are therefore lower bounds) instead of inventing concentration.
    known = [(w, k) for w, k in weights if not k.startswith(f"{UNKNOWN}:")]
    by_currency: dict[str, Decimal] = {}
    by_sector: dict[str, Decimal] = {}
    by_country: dict[str, Decimal] = {}
    for e in exposures:
        by_currency[e.currency] = by_currency.get(e.currency, Decimal(0)) + e.value
        by_sector[e.sector] = by_sector.get(e.sector, Decimal(0)) + e.value
        by_country[e.country] = by_country.get(e.country, Decimal(0)) + e.value
    by_type: dict[str, Decimal] = {}
    for p, v in priced:
        by_type[p.asset_type] = by_type.get(p.asset_type, Decimal(0)) + v
    looked = {d["instrument_id"] for d in details}
    opaque = sorted(
        p.instrument_id
        for p, _ in priced
        if p.asset_type == "fund" and p.instrument_id not in looked
    )
    result_positions: list[dict[str, Any]] = []
    for w, k in weights:
        es = merged[k]
        currencies = {e.currency for e in es}
        first = es[0]
        result_positions.append(
            {
                "instrument_id": k,
                "weight": str(_q(w)),
                "value": str(totals[k]),
                "currency": currencies.pop() if len(currencies) == 1 else "mixed",
                "asset_type": first.asset_type,
                "sector": first.sector,
                "look_through": (
                    LOOKED_THROUGH
                    if first.via
                    else NOT_LOOKED_THROUGH
                    if first.asset_type == "fund"
                    else None
                ),
                "via": sorted({e.via for e in es if e.via}),
            }
        )
    out: dict[str, Any] = {
        **result,
        "total": str(total),
        "positions": result_positions,
        "top_n": {str(n): str(_q(sum((w for w, _ in known[:n]), Decimal(0)))) for n in TOP_N},
        "herfindahl": str(_q(sum((w * w for w, _ in known), Decimal(0)))),
        "currency": _split(by_currency, total),
        "asset_type": _split(by_type, total),
        "sector": _split(by_sector, total),
        "not_looked_through": opaque,
    }
    if look_through:
        out["look_through"] = True
        out["country"] = _split(by_country, total)
        out["holdings"] = sorted(details, key=lambda d: d["instrument_id"])
        out["inconsistent_holdings"] = sorted(inconsistent)
    return out
