"""Daily or not: the one rule for annualisation, projection and optimiser (#321, #325).

Golden values are computed by hand; all prices are synthetic.
"""

import random
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from foliosimlab.api.performance import _benchmark_returns
from foliosimlab.app.server import create_app
from foliosimlab.core.instruments import Instrument, InstrumentType
from foliosimlab.perf import metrics
from foliosimlab.perf.compare import portfolio_metrics
from foliosimlab.research.walkforward import _metrics
from foliosimlab.sim.config import OpeningPosition, SimConfig
from test_sim import NOW, bars, world

Q = D("0.0000000001")
START = date(2021, 1, 4)  # a Monday


def _series(days: list[date], values: list[str]) -> list[tuple[date, D]]:
    return [(d, D(v)) for d, v in zip(days, values, strict=True)]


def _from_steps(steps: list[int]) -> list[date]:
    out = [START]
    for s in steps:
        out.append(out[-1] + timedelta(s))
    return out


# -- golden values ----------------------------------------------------------------------

VALUES = ["100", "110", "99", "108.9"]  # returns +10 %, -10 %, +10 %


def test_weekly_series_golden() -> None:
    """mean = 1/30, sample std = sqrt(1/75), downside dev = sqrt(1/300), 365/7 steps a year."""
    series = _series(_from_steps([7, 7, 7]), VALUES)
    out = metrics.risk_figures(series)
    assert out["volatility"] == (D(365) / 525).sqrt().quantize(Q)  # sqrt(1/75 * 365/7)
    assert out["sharpe"] == (D(365) / 84).sqrt().quantize(Q)  # sqrt(75)/30 * sqrt(365/7)
    assert out["sortino"] == (D(365) / 21).sqrt().quantize(Q)  # sqrt(300)/30 * sqrt(365/7)
    assert out["annualisation_flag"] == "performance.prices_not_daily"
    assert out["steps_per_year"] == D("52.14")


def test_monthly_series_golden() -> None:
    """Steps of 31, 28 and 31 days: 3 * 365 / 90 = 365/30 steps a year."""
    days = [date(2021, m, 4) for m in (1, 2, 3, 4)]
    out = metrics.risk_figures(_series(days, VALUES))
    assert out["volatility"] == (D(365) / 2250).sqrt().quantize(Q)
    assert out["sharpe"] == (D(365) / 360).sqrt().quantize(Q)
    assert out["sortino"] == (D(365) / 90).sqrt().quantize(Q)
    assert out["steps_per_year"] == D("12.17")


def test_risk_free_rate_uses_the_observed_steps() -> None:
    """rf = 3.65 % p.a. is 0.0007 per week (0.0365 * 7 / 365), not 0.0365 / 252."""
    series = _series(_from_steps([7, 7, 7]), VALUES)
    out = metrics.risk_figures(series, risk_free=D("0.0365"))
    excess = D(1) / 30 - D("0.0007")
    n = D(365) / 7
    assert out["sharpe"] == (excess * D(75).sqrt() * n.sqrt()).quantize(Q)
    downside = (D("0.1007") ** 2 / 3).sqrt()
    assert out["sortino"] == (excess / downside * n.sqrt()).quantize(Q)


def _daily(steps: list[int]) -> bool:
    return metrics.is_daily(metrics.date_spans(_from_steps(steps)))


def _weekdays(count: int, without: frozenset[int] | set[int] = frozenset()) -> list[date]:
    """``count`` weekdays from a Monday, minus those at the positions in ``without``."""
    days = [START + timedelta(i) for i in range(count * 2)]
    return [
        d for i, d in enumerate([d for d in days if d.weekday() < 5][:count]) if i not in without
    ]


def test_long_step_threshold_from_both_sides() -> None:
    assert metrics.is_daily([])
    assert _daily([5])  # 5 days is not a long step (4 weekdays missing)
    assert not _daily([6])  # 3 weekdays missing: only the long step fails it
    assert _daily([1] * 9 + [6])  # exactly 10 % long
    assert not _daily([1] * 8 + [6])  # 1 of 9
    assert metrics.periods_per_year(metrics.date_spans(_from_steps([1] * 9 + [6]))) == 252
    weekly = metrics.date_spans(_from_steps([6] * 10))
    assert metrics.periods_per_year(weekly) == D(3650) / 60


def test_missing_weekday_count_threshold_from_both_sides() -> None:
    """Every third weekday of 18 or 21 is missing (above 20 %): 5 are fine, 6 are not."""
    five = _weekdays(18, {1, 4, 7, 10, 13})
    six = _weekdays(21, {1, 4, 7, 10, 13, 16})
    assert metrics.is_daily(metrics.date_spans(five))
    assert not metrics.is_daily(metrics.date_spans(six))


def test_missing_weekday_share_threshold_from_both_sides() -> None:
    """6 of 30 weekdays missing are exactly 20 % (daily); 6 of 29 are more."""
    every_fourth = {1, 5, 9, 13, 17, 21}
    assert metrics.is_daily(metrics.date_spans(_weekdays(30, every_fourth)))
    assert not metrics.is_daily(metrics.date_spans(_weekdays(29, every_fourth)))


def test_weekend_observations_are_no_weekdays() -> None:
    days = [START + timedelta(i) for i in range(60)]
    assert metrics.is_daily(metrics.date_spans(days))
    weekends = [d for d in days if d.weekday() >= 4]  # Friday, Saturday, Sunday
    assert not metrics.is_daily(metrics.date_spans(weekends))


def test_twice_a_week_golden() -> None:
    """Monday and Thursday: steps of 3, 4, 3, 4 days, 6 of 11 weekdays missing.

    Returns +10, -10, +10, +10 %: mean 0.05, sample std 0.1, downside dev 0.05,
    4 * 365 / 14 = 730/7 steps a year.
    """
    series = _series(_from_steps([3, 4, 3, 4]), ["100", "110", "99", "108.9", "119.79"])
    out = metrics.risk_figures(series)
    assert out["volatility"] == (D(73) / 70).sqrt().quantize(Q)  # 0.1 * sqrt(730/7)
    assert out["sharpe"] == (D(365) / 14).sqrt().quantize(Q)  # 0.5 * sqrt(730/7)
    assert out["sortino"] == (D(730) / 7).sqrt().quantize(Q)  # 1 * sqrt(730/7)
    assert out["annualisation_flag"] == "performance.prices_not_daily"
    assert out["steps_per_year"] == D("104.29")


def test_three_times_a_week_golden() -> None:
    """Monday, Wednesday, Friday for three weeks: 9 steps in 21 days, 6 of 16 weekdays missing.

    Returns five of +10 % and four of -8 %: mean 0.02, sample variance 0.009, downside dev
    0.16/3, 9 * 365 / 21 = 1095/7 steps a year.
    """
    value, values = D(100), ["100"]
    for r in ["0.1", "-0.08"] * 4 + ["0.1"]:
        value *= 1 + D(r)
        values.append(str(value))
    out = metrics.risk_figures(_series(_from_steps([2, 2, 3] * 3), values))
    assert out["volatility"] == (D("0.009") * 1095 / 7).sqrt().quantize(Q)
    assert out["sharpe"] == (D(146) / 21).sqrt().quantize(Q)  # sqrt(0.0004/0.009 * 1095/7)
    assert out["sortino"] == (D(9855) / 448).sqrt().quantize(Q)  # 3/8 * sqrt(1095/7)
    assert out["annualisation_flag"] == "performance.prices_not_daily"
    assert out["steps_per_year"] == D("156.43")


def test_few_days_across_christmas_are_daily() -> None:
    """Wed 23, Mon 28, Wed 30 December, Mon 4 January: 5 of 9 weekdays missing."""
    days = [date(2026, 12, 23), date(2026, 12, 28), date(2026, 12, 30), date(2027, 1, 4)]
    out = metrics.risk_figures(_series(days, VALUES))
    assert "annualisation_flag" not in out
    returns = [r for _, r in metrics.daily_returns(_series(days, VALUES))]
    assert out["volatility"] == metrics.volatility(returns, 252)


def test_a_portfolio_empty_for_months_stays_daily() -> None:
    """The empty time has no return, so it is neither a step nor a missing weekday."""
    before, after = _weekdays(30), [d + timedelta(180) for d in _weekdays(30)]
    values = [str(100 + i % 7) for i in range(29)] + ["0"]
    series = _series(before + after, values + [str(100 + i % 5) for i in range(30)])
    assert "annualisation_flag" not in metrics.risk_figures(series)
    assert not metrics.is_daily(metrics.date_spans(before[::2] + after[::2]))


def test_daily_series_with_holidays_is_unchanged() -> None:
    """Weekends, an Easter-like break (Thursday to Tuesday) and a longer closure (6 days)."""
    days = _weekdays(60, {4, 5, 27, 28, 29})
    assert {(b - a).days for a, b in metrics.date_spans(days)} == {1, 3, 5, 6}
    rng = random.Random(3)
    values = [str(1000 + rng.randint(-50, 50)) for _ in days]
    series = _series(days, values)
    returns = [r for _, r in metrics.daily_returns(series)]
    rf = D("0.02")
    ex = [r - rf / 252 for r in returns]
    mean = sum(ex, D(0)) / len(ex)
    std = (sum(((x - mean) ** 2 for x in ex), D(0)) / (len(ex) - 1)).sqrt()
    downside = (sum((min(x, D(0)) ** 2 for x in ex), D(0)) / len(ex)).sqrt()
    out, _ = portfolio_metrics(series, [], rf, inception=False)
    assert "annualisation_flag" not in out and "steps_per_year" not in out
    assert str(out["sharpe"]) == str((mean / std * D(252).sqrt()).quantize(Q))
    assert str(out["sortino"]) == str((mean / downside * D(252).sqrt()).quantize(Q))
    plain = sum(returns, D(0)) / len(returns)
    var = sum(((r - plain) ** 2 for r in returns), D(0)) / (len(returns) - 1)
    assert str(out["volatility"]) == str((var.sqrt() * D(252).sqrt()).quantize(Q))


def test_steps_without_a_return_do_not_count() -> None:
    """The portfolio is empty for a month: that step has no return, so no spacing either."""
    days = _from_steps([1, 1, 30, 1])
    series = _series(days, ["100", "0", "0", "100", "101"])
    assert metrics.step_spans(series) == [(days[0], days[1]), (days[3], days[4])]


def test_walkforward_folds_use_the_same_rule() -> None:
    weekly = _metrics(_series(_from_steps([7, 7, 7]), VALUES), [])
    assert weekly["volatility"] == str((D(365) / 525).sqrt().quantize(Q))
    assert weekly["steps_per_year"] == "52.14"
    daily = _metrics(_series(_from_steps([1, 1, 1]), VALUES), [])
    assert "annualisation_flag" not in daily and "steps_per_year" not in daily


# -- the API --------------------------------------------------------------------------


def _walk(days: list[date], seed: int) -> dict[date, str]:
    rng = random.Random(seed)
    price, out = D(100), {}
    for d in days:
        price *= 1 + D(rng.randint(-200, 230)) / 10000
        out[d] = str(price.quantize(D("0.0001")))
    return out


WEEKS = [START + timedelta(7 * i) for i in range(300)]
DAILY = [START + timedelta(i) for i in range(2100)]


TWICE_A_WEEK = [d + timedelta(o) for d in WEEKS for o in (0, 3)]  # Mon, Thu: 599 steps in 2096 days


def _manual_portfolio(tmp_path: Path, price_days: list[date]) -> tuple[TestClient, str]:
    """Two instruments with prices typed in through the manual price endpoint."""
    w = world(tmp_path, ())
    client = TestClient(create_app(tmp_path))
    for n, isin in enumerate(("DE000A000002", "DE000A000010")):
        body = {"isin": isin, "name": f"Manual {n}", "type": "equity", "dividend_country": "DE"}
        assert client.post("/api/instruments", json=body).status_code == 201, isin
        for d, p in _walk(price_days, n).items():
            r = client.post(f"/api/instruments/{isin}/prices", json={"day": str(d), "price": p})
            assert r.status_code == 204, r.text
    config = {
        "instruments": ["DE000A000002", "DE000A000010"],
        "start_date": str(START),
        "start_capital": "10000",
        "strategy": {
            "kind": "target_weights",
            "weights": {"DE000A000002": "0.5", "DE000A000010": "0.4"},
        },
    }
    r = client.post("/api/portfolios", json={"name": "p", "config": config})
    assert r.status_code == 201, r.text
    pid = r.json()["portfolio_id"]
    w.sim.advance(pid)
    for iid, days, seed in (("BM", DAILY, 7), ("BMW", WEEKS, 8)):
        w.ledger.add_instrument(Instrument(iid, InstrumentType.STOCK, "EUR"))
        bars(w, iid, _walk(days, seed))
    return client, pid


@pytest.mark.parametrize(
    ("price_days", "steps_per_year"),
    [(WEEKS, "52.14"), (TWICE_A_WEEK, "104.31")],
    ids=["weekly", "twice-a-week"],
)
def test_api_with_manual_prices_that_are_not_daily(
    tmp_path: Path, price_days: list[date], steps_per_year: str
) -> None:
    client, pid = _manual_portfolio(tmp_path, price_days)
    figures = client.get(f"/api/portfolios/{pid}/performance").json()["metrics"]
    assert figures["annualisation_flag"] == "performance.prices_not_daily"
    assert figures["steps_per_year"] == steps_per_year
    assert D(figures["volatility"]) < D("0.2")  # annualised with 252 days it would be above it
    [compared] = client.get(f"/api/compare?ids={pid}&details=true").json()["portfolios"]
    assert compared["metrics"]["steps_per_year"] == steps_per_year

    url = f"/api/portfolios/{pid}/projection"
    body: dict[str, Any] = {"target": "50000", "years": 5, "paths": 100}
    out = client.post(url, json=body).json()
    assert out == {
        "status": "prices_not_daily", "steps_per_year": steps_per_year,
        "return_source": "portfolio", "benchmark": None,
        "not_modelled": ["taxes", "fees", "inflation"],
    }  # fmt: skip
    taxed = {**body, "monthly_withdrawal": "100", "tax_model": "gain_share"}
    assert client.post(url, json=taxed).json()["status"] == "prices_not_daily"
    out = client.post(url, json={**body, "benchmark": "BM"}).json()
    assert out["status"] == "ok" and out["return_source"] == "benchmark"
    assert out["benchmark"] == "BM" and out["returns"] == len(DAILY) - 1
    out = client.post(url, json={**body, "benchmark": "BMW"}).json()
    assert out["status"] == "prices_not_daily" and "percentiles" not in out
    assert (out["return_source"], out["benchmark"]) == ("benchmark", "BMW")

    day = str(price_days[-1])
    for objective in ("min_variance", "mean_variance"):
        r = client.post(
            f"/api/portfolios/{pid}/optimise", json={"objective": objective, "as_of": day}
        ).json()
        assert r["status"] == "prices_not_daily" and r["steps_per_year"] == steps_per_year
        assert "weights" not in r and "trades" not in r


def test_short_daily_history_with_a_weekly_benchmark_does_not_run(tmp_path: Path) -> None:
    w = world(tmp_path, ("S", "BMW"))
    bars(w, "S", _walk(DAILY[:30], 1))
    bars(w, "BMW", _walk(WEEKS, 2))
    cfg = SimConfig(
        ("S",), START, D("1000"), strategy={"kind": "target_weights", "weights": {"S": "1"}}
    )
    w.sim.create("p", "p", cfg, NOW, kind="simulation")
    w.sim.advance("p")
    client = TestClient(create_app(tmp_path))
    body = {"target": "5000", "years": 5, "paths": 100}
    url = "/api/portfolios/p/projection"
    assert client.post(url, json=body).json()["status"] == "insufficient_history"
    out = client.post(url, json={**body, "benchmark": "BMW"}).json()
    assert (out["status"], out["benchmark"]) == ("prices_not_daily", "BMW")
    assert _benchmark_returns(w.store, "BMW")[2] == metrics.date_spans(WEEKS)


def test_daily_etf_with_a_monthly_priced_fund_stays_daily(tmp_path: Path) -> None:
    """The monthly fund is held as not tradable: it keeps its last price between two prices."""
    w = world(tmp_path, ("ETF",))
    fund = "DE000A000002"
    w.ledger.add_instrument(Instrument(fund, InstrumentType.STOCK, "EUR", isin=fund))
    days = DAILY[:500]
    bars(w, "ETF", _walk(days, 1))
    bars(w, fund, _walk(days[::30], 2))
    cfg = SimConfig(
        ("ETF", fund), START, D("1000"),
        strategy={"kind": "target_weights", "weights": {"ETF": "1"}},
        opening_positions=(OpeningPosition(fund, D(10), D(90), tradable=False),),
    )  # fmt: skip
    w.sim.create("p", "p", cfg, NOW, kind="simulation")
    w.sim.advance("p")
    client = TestClient(create_app(tmp_path))
    figures = client.get("/api/portfolios/p/performance").json()["metrics"]
    assert figures["volatility"] is not None
    assert "annualisation_flag" not in figures and "steps_per_year" not in figures
    body = {"target": "5000", "years": 5, "paths": 100}
    out = client.post("/api/portfolios/p/projection", json=body).json()
    assert (out["status"], out["return_source"]) == ("ok", "portfolio")
    r = client.post(
        "/api/portfolios/p/optimise", json={"objective": "min_variance", "as_of": str(days[-1])}
    ).json()
    assert r["status"] == "ok" and r["weights"] == {"ETF": "1.000000"}
