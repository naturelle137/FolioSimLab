"""Pure performance metrics over a dated value series and external cash flows.

Inputs and outputs are ``Decimal``; floats appear only inside the XIRR root-finder
and the result is quantised back to ``Decimal``. No I/O, no market data.

Conventions (shared by all functions):

* A *series* is a date-ordered sequence of ``(date, value)`` end-of-day portfolio
  values (NAV). Dates must be strictly increasing.
* A *flow* is ``(date, amount)``: an external cash flow, positive = deposit into the
  portfolio, negative = withdrawal. A flow on day ``t`` is assumed to occur at the end
  of day ``t`` and is already contained in ``V_t``.
* Inception: a series that starts on the portfolio's first day (``inception=True``) has one
  more period, ``r_0 = V_0 / F_0 - 1`` with ``F_0`` the net external inflow up to the end of
  that day, so the costs of the first purchases are part of the return. ``F_0 <= 0`` gives no
  ``r_0``. Any other series (a period inside the history) uses ``V_0`` as its base.
* Money put into an empty portfolio: a period that opens with ``V_{t-1} = 0`` and has a
  positive net external inflow ``F_t`` returns ``r_t = V_t / F_t - 1`` (the same rule) in TWR,
  index, CAGR and drawdown, so no purchase is free of charge. CAGR and drawdown start at the
  first observation with money in the portfolio; empty days after it count. Volatility,
  Sharpe and Sortino use :func:`daily_returns`, which leaves these one-off returns out.
* Day count: actual/365 (calendar days) for XIRR and CAGR.
* Daily or not (:func:`is_daily`, the one rule for every reader of period returns): a series is
  daily if both hold (project thresholds, not a standard):

  1. at most 10 % of its steps are longer than 5 calendar days, and
  2. not too many weekdays (Monday to Friday) between its first and last day have no
     observation: it fails when more than 20 % **and** more than 5 weekdays are missing (the
     second number keeps short series around Christmas and Easter daily).

  Only the steps that have a return count (:func:`step_spans`), so the time a portfolio was
  empty is no missing weekday. Weekends and ordinary exchange holidays stay below both limits.
* Annualisation: a daily series uses 252 trading days per year for volatility, Sharpe and
  Sortino; any other series (e.g. weekly or monthly manual prices) uses its observed number of
  steps per year, ``steps * 365 / calendar days`` (:func:`periods_per_year`). The annual
  risk-free rate is converted to the period rate by simple division ``rf / periods``.
* Standard deviation: sample (n - 1).
* Not investment advice; these are descriptive statistics of a simulation.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, Decimal, DecimalException
from typing import Any

Series = Sequence[tuple[date, Decimal]]
Flows = Sequence[tuple[date, Decimal]]
Span = tuple[date, date]  # first and last day of one step between two observations

TRADING_DAYS = 252
DAYS_PER_YEAR = 365
DAILY_MAX_STEP_DAYS = 5  # project threshold: a longer step is not a day-to-day step
DAILY_MAX_LONG_SHARE = Decimal("0.1")  # project threshold: share of longer steps still "daily"
# Project thresholds: a series is not daily if both limits on missing weekdays are exceeded.
DAILY_MAX_MISSING_SHARE = Decimal("0.2")
DAILY_MAX_MISSING_WEEKDAYS = 5
NOT_DAILY = "performance.prices_not_daily"
_Q = Decimal("0.0000000001")  # 10 decimal places for ratios


def _q(x: Decimal) -> Decimal:
    return x.quantize(_Q)


def _check(series: Series) -> None:
    for (a, _), (b, _) in zip(series, series[1:], strict=False):
        if b <= a:
            raise ValueError("series dates must be strictly increasing")


def _flow_by_day(flows: Flows) -> dict[date, Decimal]:
    out: dict[date, Decimal] = {}
    for d, amt in flows:
        out[d] = out.get(d, Decimal(0)) + amt
    return out


def daily_returns(series: Series, flows: Flows = ()) -> list[tuple[date, Decimal]]:
    """Flow-neutral period returns ``r_t = (V_t - F_t) / V_{t-1} - 1``.

    Periods whose opening value is zero (or negative) have no defined return and are
    skipped. Periods are consecutive observations, not necessarily calendar days.
    """
    _check(series)
    fl = _flow_by_day(flows)
    out: list[tuple[date, Decimal]] = []
    for (_, prev), (d, cur) in zip(series, series[1:], strict=False):
        if prev <= 0:
            continue
        out.append((d, (cur - fl.get(d, Decimal(0))) / prev - 1))
    return out


def step_spans(series: Series) -> list[Span]:
    """``(start, end)`` of each step that has a return in :func:`daily_returns`."""
    return [(p, d) for (p, prev), (d, _) in zip(series, series[1:], strict=False) if prev > 0]


def date_spans(dates: Sequence[date]) -> list[Span]:
    """``(start, end)`` of the steps between consecutive ``dates``."""
    return list(zip(dates, dates[1:], strict=False))


def _weekdays_between(start: date, end: date) -> int:
    """Mondays to Fridays strictly between ``start`` and ``end``."""
    weeks, rest = divmod((end - start).days - 1, 7)
    return weeks * 5 + sum((start + timedelta(i)).weekday() < 5 for i in range(1, rest + 1))


def is_daily(spans: Sequence[Span]) -> bool:
    """Whether these steps form a daily series (see the module docstring).

    No step at all counts as daily: there is nothing to annualise differently.
    """
    long = sum((b - a).days > DAILY_MAX_STEP_DAYS for a, b in spans)
    if long > len(spans) * DAILY_MAX_LONG_SHARE:
        return False
    missing = sum(_weekdays_between(a, b) for a, b in spans)
    observed = sum(d.weekday() < 5 for d in {d for span in spans for d in span})
    return not (
        missing > DAILY_MAX_MISSING_WEEKDAYS
        and missing > (missing + observed) * DAILY_MAX_MISSING_SHARE
    )


def periods_per_year(spans: Sequence[Span]) -> Decimal | int:
    """252 for a daily series, else the observed ``steps * 365 / calendar days``."""
    if is_daily(spans):
        return TRADING_DAYS
    return Decimal(len(spans) * DAYS_PER_YEAR) / sum((b - a).days for a, b in spans)


def observed_steps_per_year(spans: Sequence[Span]) -> Decimal:
    """:func:`periods_per_year` as shown to the user, half-even to two places."""
    return Decimal(periods_per_year(spans)).quantize(Decimal("0.01"), ROUND_HALF_EVEN)


def _opening_inflow(series: Series, flows: Flows) -> Decimal | None:
    """Net external inflow ``F_0`` up to the end of the first day; ``None`` unless positive."""
    if not series:
        return None
    total = sum((a for d, a in flows if d <= series[0][0]), Decimal(0))
    return total if total > 0 else None


def _opening_return(series: Series, flows: Flows) -> Decimal | None:
    """``r_0 = V_0 / F_0 - 1`` of a series that starts on the portfolio's first day."""
    inflow = _opening_inflow(series, flows)
    return None if inflow is None else series[0][1] / inflow - 1


def _linked_returns(series: Series, flows: Flows, inception: bool) -> list[tuple[date, Decimal]]:
    """The returns TWR links: :func:`daily_returns` plus those of the days that put money
    into an empty portfolio (with ``inception`` also ``r_0``).
    """
    _check(series)
    fl = _flow_by_day(flows)
    out = daily_returns(series, flows)
    for (_, prev), (d, cur) in zip(series, series[1:], strict=False):
        if prev == 0 and (inflow := fl.get(d, Decimal(0))) > 0:
            out.append((d, cur / inflow - 1))
    if inception and (first := _opening_return(series, flows)) is not None:
        out.append((series[0][0], first))
    return sorted(out)


def twr_index(
    series: Series, flows: Flows = (), *, inception: bool = False
) -> list[tuple[date, Decimal]]:
    """Daily-linked TWR wealth index with base 1, one point per observation.

    The first point is 1, or ``1 + r_0`` with ``inception``: the base 1 then stands before the
    first day, and :func:`index_growth` measures from it. A period without a defined return
    (the portfolio is empty) leaves the index unchanged.
    """
    returns = dict(_linked_returns(series, flows, inception))
    idx = Decimal(1)
    out: list[tuple[date, Decimal]] = []
    for d, _ in series:
        idx *= 1 + returns.get(d, Decimal(0))
        out.append((d, idx))
    return out


def twr(series: Series, flows: Flows = (), *, inception: bool = False) -> Decimal | None:
    """Time-weighted return: product of ``1 + r_t`` minus 1 (neutral to external flows).

    ``None`` when no period return is defined: fewer than two points, unless ``inception``
    adds the return of the first day.
    """
    rets = _linked_returns(series, flows, inception)
    if not rets:
        return None
    idx = Decimal(1)
    for _, r in rets:
        idx *= 1 + r
    return _q(idx - 1)


def _xnpv(rate: float, cfs: list[tuple[float, float]]) -> float:
    return float(sum(a / (1 + rate) ** t for t, a in cfs))


def xirr(series: Series, flows: Flows = (), *, inception: bool = False) -> Decimal | None:
    """Money-weighted annual return (XIRR), actual/365, investor perspective.

    Cash flows: the first value as an outflow, every external flow negated (deposit =
    outflow), the last value as inflow. With ``inception`` the net inflow of the first day
    replaces the first value (if it is positive). Returns ``None`` when there are fewer than two
    points, no sign change, or no root in ``(-0.9999, 1e6)``. Root found by bisection.
    """
    _check(series)
    if len(series) < 2:
        return None
    paid_in = _opening_inflow(series, flows) if inception else None
    return xirr_cashflows(
        [(series[0][0], -(series[0][1] if paid_in is None else paid_in))]
        + [(d, -a) for d, a in flows if series[0][0] < d <= series[-1][0]]
        + [(series[-1][0], series[-1][1])]
    )


def xirr_cashflows(cashflows: Sequence[tuple[date, Decimal]]) -> Decimal | None:
    """XIRR of raw dated cash flows (negative = paid in, positive = received)."""
    cfs = [(d, a) for d, a in cashflows if a != 0]
    if not any(a > 0 for _, a in cfs) or not any(a < 0 for _, a in cfs):
        return None
    t0 = min(d for d, _ in cfs)
    fl = [((d - t0).days / DAYS_PER_YEAR, float(a)) for d, a in cfs]
    lo, hi = -0.9999, 1e6
    f_lo, f_hi = _xnpv(lo, fl), _xnpv(hi, fl)
    if f_lo * f_hi > 0 or math.isnan(f_lo) or math.isnan(f_hi):
        return None
    for _ in range(300):
        mid = (lo + hi) / 2
        f_mid = _xnpv(mid, fl)
        if (f_mid > 0) == (f_lo > 0):
            lo, f_lo = mid, f_mid
        else:
            hi = mid
    return _q(Decimal((lo + hi) / 2))


def cagr(series: Series) -> Decimal | None:
    """Compound annual growth rate ``(V_end / V_start) ** (365 / days) - 1``.

    Flow-free: external flows distort it; use :func:`xirr` or :func:`twr` then.
    ``None`` if fewer than two points, non-positive start/end or zero span.
    """
    _check(series)
    if len(series) < 2:
        return None
    (d0, v0), (d1, v1) = series[0], series[-1]
    days = (d1 - d0).days
    if v0 <= 0 or v1 <= 0 or days <= 0:
        return None
    return _q((v1 / v0) ** (Decimal(DAYS_PER_YEAR) / days) - 1)


def _mean(xs: Sequence[Decimal]) -> Decimal:
    return sum(xs, Decimal(0)) / len(xs)


def _sample_std(xs: Sequence[Decimal]) -> Decimal:
    m = _mean(xs)
    return (sum(((x - m) ** 2 for x in xs), Decimal(0)) / (len(xs) - 1)).sqrt()


def volatility(returns: Sequence[Decimal], periods: Decimal | int = TRADING_DAYS) -> Decimal | None:
    """Annualised volatility: sample std of period returns times sqrt(``periods``).

    ``periods``: returns per year (:func:`periods_per_year`). ``None`` for fewer than two returns.
    """
    if len(returns) < 2:
        return None
    return _q(_sample_std(returns) * Decimal(periods).sqrt())


def max_drawdown(series: Series, base: Decimal | None = None) -> tuple[Decimal, int]:
    """Maximum drawdown and longest time under water.

    Drawdown ``V_t / max(V_0..V_t) - 1`` (<= 0). Returns ``(depth, days)``: the worst
    drawdown (``0`` when none) and the longest calendar-day span from a peak until a
    value at or above it is regained (or the series end if never regained).
    ``base``: a value held on the first date before its observation, so it is the first peak.
    Pass :func:`twr_index` values to make it neutral to external flows.
    """
    _check(series)
    if not series:
        return Decimal(0), 0
    peak_d, peak = series[0]
    if base is not None:
        peak = base
    depth = Decimal(0)
    longest = 0
    underwater = False
    for d, v in series if base is not None else series[1:]:
        if v >= peak:
            if peak_d != d and underwater:
                longest = max(longest, (d - peak_d).days)
            peak_d, peak, underwater = d, v, False
            continue
        underwater = True
        if peak > 0:
            depth = min(depth, v / peak - 1)
        longest = max(longest, (d - peak_d).days)
    return _q(depth), longest


def index_growth(index: Series, series: Series) -> tuple[Decimal | None, Decimal, int]:
    """``(cagr, max_drawdown, time_under_water_days)`` of a :func:`twr_index`.

    Deposits and withdrawals are not performance, so CAGR and drawdown of a portfolio with
    external flows are read from the index, never from its value series. ``cagr`` is ``None``
    where it is undefined or too large to represent (a short span with a large gain).
    Both measure from the base 1 of the index, which lies before a first point other than 1.
    They start at the first observation of ``series`` (the values behind ``index``) with money
    in the portfolio: a value, or a return although nothing is left of it (index not 1).
    """
    funded = (i for i, ((_, v), (_, x)) in enumerate(zip(series, index, strict=True))
              if v > 0 or x != 1)  # fmt: skip
    index = index[next(funded, len(index)) :]
    try:
        growth = cagr([(index[0][0], Decimal(1)), *index[1:]] if index else index)
    except DecimalException:
        growth = None
    return (growth, *max_drawdown(index, Decimal(1)))


def sharpe(
    returns: Sequence[Decimal],
    risk_free: Decimal = Decimal(0),
    periods: Decimal | int = TRADING_DAYS,
) -> Decimal | None:
    """Annualised Sharpe: ``mean(r - rf/n) / sample_std(r - rf/n) * sqrt(n)``.

    ``risk_free`` is an annual rate, ``n = periods`` the returns per year. ``None`` for fewer
    than two returns or zero std.
    """
    if len(returns) < 2:
        return None
    ex = [r - risk_free / periods for r in returns]
    sd = _sample_std(ex)
    if sd == 0:
        return None
    return _q(_mean(ex) / sd * Decimal(periods).sqrt())


def sortino(
    returns: Sequence[Decimal],
    risk_free: Decimal = Decimal(0),
    periods: Decimal | int = TRADING_DAYS,
) -> Decimal | None:
    """Annualised Sortino: ``mean(ex) / downside_dev * sqrt(n)``.

    ``ex = r - rf/n`` with ``n = periods`` returns per year; downside deviation
    ``sqrt(mean(min(ex, 0)^2))`` over all periods (target = risk-free). ``None`` for no returns
    or no downside.
    """
    if not returns:
        return None
    ex = [r - risk_free / periods for r in returns]
    dd = (sum((min(x, Decimal(0)) ** 2 for x in ex), Decimal(0)) / len(ex)).sqrt()
    if dd == 0:
        return None
    return _q(_mean(ex) / dd * Decimal(periods).sqrt())


def risk_figures(
    series: Series, flows: Flows = (), risk_free: Decimal = Decimal(0)
) -> dict[str, Any]:
    """``volatility``, ``sharpe`` and ``sortino`` of a value series, annualised by its spacing.

    A series that is not daily adds ``annualisation_flag`` (:data:`NOT_DAILY`) and
    ``steps_per_year``, the number it was annualised with.
    """
    returns = [r for _, r in daily_returns(series, flows)]
    spans = step_spans(series)
    periods = periods_per_year(spans)
    out: dict[str, Any] = {
        "volatility": volatility(returns, periods),
        "sharpe": sharpe(returns, risk_free, periods),
        "sortino": sortino(returns, risk_free, periods),
    }
    if not is_daily(spans):
        out["annualisation_flag"] = NOT_DAILY
        out["steps_per_year"] = observed_steps_per_year(spans)
    return out


def turnover(traded_values: Sequence[Decimal], series: Series) -> Decimal | None:
    """Turnover = sum(|traded value|) / mean(NAV) over the series.

    ``None`` when the series is empty or its average NAV is not positive.
    """
    if not series:
        return None
    avg = _mean([v for _, v in series])
    if avg <= 0:
        return None
    return _q(sum((abs(t) for t in traded_values), Decimal(0)) / avg)
