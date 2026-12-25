"""Crisis review and opportunity top-up: pure rules on a daily adjusted-close series (#379).

Both rules only *propose*; nothing is booked. Simulation, never investment advice.

Crisis review. Basis: no statutory rule; the levels follow the crisis levels of the strategy
engine (``strategy.crisis``). For a real depot one threshold is set (the *review* level, default
20 %); *observe* is half of it. A single holding never reaches more than *review*: *act* belongs
to the depot or market levels the investor configured in ``strategy.crisis``. The drawdown of an
instrument on the day is ``1 - close / highest close up to the day``. A proposal exists from the
review level on; below it the level is only "observe". Comparable earlier drawdowns of the same
instrument come from its cached history: every completed fall of at least ``EPISODE_MIN_DEPTH``
from a peak to a trough and back to the peak's level, with the months from the trough to that
recovery. They are history, not a forecast. Selling now is priced by the tax engine (§ 20 Abs. 2,
Abs. 4 Satz 7 EStG, FIFO; § 20 InvStG; § 20 Abs. 9 EStG) and the fee profile.

Opportunity. Basis: no statutory rule; the common technical reference points "52-week high"
(highest close of the 365 days up to the day) and "200-day mean" (mean of the last 200 daily
closes). An instrument with an active savings plan triggers when its close is at least the
threshold X (default 15 %) below the 52-week high, or at least X below the 200-day mean. The
proposal is a one-off top-up of one monthly instalment, shown with the fee of a single order
against the fee of the plan execution (``tax.fees``).

Prices are the adjusted closes (``close * adj_factor``); a bar without an adjustment factor,
a history shorter than needed, or a last bar older than ``MAX_STALENESS_DAYS`` raises
``NotModelled`` — nothing is filled in.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from foliosimlab.data.ports import Bar

MAX_STALENESS_DAYS = 5
YEAR_DAYS = 365
MEAN_BARS = 200
MIN_BARS = 20  # fewer bars: no usable history
EPISODE_MIN_DEPTH = Decimal("0.10")
MAX_EPISODES = 3
QUANT = Decimal("0.0001")

Series = list[tuple[date, Decimal]]


class NotModelled(Exception):
    """The rule cannot be evaluated; the message is a reason code, shown as "nicht modelliert"."""


def adjusted_series(bars: Sequence[Bar], as_of: date) -> Series:
    """Ascending ``(day, adjusted close)`` up to ``as_of``; the last bar of a day wins."""
    by_day: dict[date, Decimal] = {}
    for bar in bars:
        if bar.day > as_of:
            continue
        if bar.adj_factor is None:
            raise NotModelled("market_watch.no_adjusted_close")
        by_day[bar.day] = bar.close * bar.adj_factor
    series = sorted(by_day.items())
    if len(series) < MIN_BARS:
        raise NotModelled("market_watch.history_missing")
    if (as_of - series[-1][0]).days > MAX_STALENESS_DAYS:
        raise NotModelled("market_watch.stale")
    if any(price <= 0 for _, price in series):
        raise NotModelled("market_watch.invalid_price")
    return series


def require_year(series: Series) -> None:
    """The series reaches back a full year before its last bar, else ``NotModelled``."""
    if (series[-1][0] - series[0][0]).days < YEAR_DAYS:
        raise NotModelled("market_watch.history_too_short")


def ratio(value: Decimal) -> Decimal:
    return value.quantize(QUANT)


@dataclass(frozen=True)
class Drawdown:
    peak_day: date
    peak: Decimal
    day: date
    price: Decimal
    depth: Decimal  # ``1 - price / peak``, 0 at a new high


def drawdown(series: Series) -> Drawdown:
    peak_day, peak = series[0]
    for day, price in series:
        if price >= peak:  # the latest day of equal highs counts as the peak
            peak_day, peak = day, price
    day, price = series[-1]
    return Drawdown(peak_day, peak, day, price, ratio(1 - price / peak))


def levels(threshold: Decimal) -> dict[str, Decimal]:
    """Levels of a single holding from the review threshold: observe = half, no *act*."""
    return {
        "observe": ratio(threshold / 2),
        "review": ratio(threshold),
    }


def level_of(depth: Decimal, threshold: Decimal) -> str | None:
    """Highest level ``depth`` reaches (``>=``), else ``None``."""
    reached = None
    for name, value in levels(threshold).items():
        if depth >= value:
            reached = name
    return reached


def _months(start: date, end: date) -> int:
    whole = (end.year - start.year) * 12 + end.month - start.month
    return whole - (1 if end.day < start.day else 0)


def episodes(series: Series) -> list[dict[str, object]]:
    """Completed earlier drawdowns of at least ``EPISODE_MIN_DEPTH``, deepest first (max 3).

    An episode runs from a peak to the first day the close is back at or above that peak; the
    fall still open on the last day is not part of it. ``months_to_recover`` counts whole
    months from the trough to that day.
    """
    out: list[dict[str, object]] = []
    peak_day, peak = series[0]
    trough_day, trough = peak_day, peak
    for day, price in series[1:]:
        if price >= peak:
            depth = 1 - trough / peak
            if depth >= EPISODE_MIN_DEPTH:
                out.append(
                    {
                        "peak_day": peak_day.isoformat(),
                        "trough_day": trough_day.isoformat(),
                        "recovered_day": day.isoformat(),
                        "depth": str(ratio(depth)),
                        "months_to_recover": _months(trough_day, day),
                    }
                )
            peak_day, peak, trough_day, trough = day, price, day, price
        elif price < trough:
            trough_day, trough = day, price
    out.sort(key=lambda e: (-Decimal(str(e["depth"])), str(e["peak_day"])))
    return out[:MAX_EPISODES]


@dataclass(frozen=True)
class Opportunity:
    high_day: date
    high: Decimal
    below_high: Decimal
    mean: Decimal
    below_mean: Decimal  # negative: the close is above the mean
    triggers: tuple[str, ...]


def opportunity(series: Series, threshold: Decimal) -> Opportunity:
    """52-week high and 200-day mean against the last close; ``NotModelled`` on short history."""
    require_year(series)
    if len(series) < MEAN_BARS:
        raise NotModelled("market_watch.history_too_short")
    last_day, price = series[-1]
    window = [(d, p) for d, p in series if d > last_day - timedelta(days=YEAR_DAYS)]
    high_day, high = window[0]
    for day, p in window:
        if p >= high:
            high_day, high = day, p
    mean = sum((p for _, p in series[-MEAN_BARS:]), Decimal(0)) / MEAN_BARS
    below_high, below_mean = ratio(1 - price / high), ratio(1 - price / mean)
    triggers = tuple(
        name
        for name, value in (("high_52w", below_high), ("mean_200d", below_mean))
        if value >= threshold
    )
    return Opportunity(high_day, high, below_high, ratio(mean), below_mean, triggers)
