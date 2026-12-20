"""Daily or not: the one rule for annualisation, projection and optimiser (#321).

Golden values are computed by hand; all prices are synthetic.
"""

import random
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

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


def test_threshold_from_both_sides() -> None:
    assert metrics.is_daily([])
    assert metrics.is_daily([5] * 10)  # 5 days is not a long step
    assert metrics.is_daily([1] * 9 + [6])  # exactly 10 % long
    assert not metrics.is_daily([1] * 8 + [6, 6])
    assert metrics.is_daily([1] * 18 + [30, 30])
    assert not metrics.is_daily([1] * 17 + [30, 30])  # 2 of 19
    assert metrics.periods_per_year([1] * 9 + [6]) == 252
    assert metrics.periods_per_year([6] * 10) == D(3650) / 60


def test_daily_series_with_holidays_is_unchanged() -> None:
    """Weekends, Easter (Thursday to Tuesday, 5 days) and one longer closure."""
    steps = [1, 1, 1, 3, 1, 1, 5, 1, 1, 1, 3, 1, 1, 1, 6, 1, 1, 1, 3, 1]
    rng = random.Random(3)
    values = [str(1000 + rng.randint(-50, 50)) for _ in range(len(steps) + 1)]
    series = _series(_from_steps(steps), values)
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
    assert metrics.step_days(series) == [1, 1]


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


def _weekly_portfolio(tmp_path: Path) -> tuple[TestClient, str]:
    """Two instruments with weekly prices, typed in through the manual price endpoint."""
    w = world(tmp_path, ())
    client = TestClient(create_app(tmp_path))
    for n, isin in enumerate(("DE000A000002", "DE000A000010")):
        body = {"isin": isin, "name": f"Manual {n}", "type": "equity", "dividend_country": "DE"}
        assert client.post("/api/instruments", json=body).status_code == 201, isin
        for d, p in _walk(WEEKS, n).items():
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


def test_api_with_manual_weekly_prices(tmp_path: Path) -> None:
    client, pid = _weekly_portfolio(tmp_path)
    figures = client.get(f"/api/portfolios/{pid}/performance").json()["metrics"]
    assert figures["annualisation_flag"] == "performance.prices_not_daily"
    assert figures["steps_per_year"] == "52.14"
    assert D(figures["volatility"]) < D("0.2")  # annualised with 252 days it would be above it
    [compared] = client.get(f"/api/compare?ids={pid}&details=true").json()["portfolios"]
    assert compared["metrics"]["steps_per_year"] == "52.14"

    url = f"/api/portfolios/{pid}/projection"
    body: dict[str, Any] = {"target": "50000", "years": 5, "paths": 100}
    out = client.post(url, json=body).json()
    assert out == {
        "status": "prices_not_daily", "steps_per_year": "52.14", "return_source": "portfolio",
        "benchmark": None, "not_modelled": ["taxes", "fees", "inflation"],
    }  # fmt: skip
    taxed = {**body, "monthly_withdrawal": "100", "tax_model": "gain_share"}
    assert client.post(url, json=taxed).json()["status"] == "prices_not_daily"
    out = client.post(url, json={**body, "benchmark": "BM"}).json()
    assert out["status"] == "ok" and out["return_source"] == "benchmark"
    assert out["benchmark"] == "BM" and out["returns"] == len(DAILY) - 1
    out = client.post(url, json={**body, "benchmark": "BMW"}).json()
    assert out["status"] == "prices_not_daily" and "percentiles" not in out
    assert (out["return_source"], out["benchmark"]) == ("benchmark", "BMW")

    day = str(WEEKS[-1])
    for objective in ("min_variance", "mean_variance"):
        r = client.post(
            f"/api/portfolios/{pid}/optimise", json={"objective": objective, "as_of": day}
        ).json()
        assert r["status"] == "prices_not_daily" and r["steps_per_year"] == "52.14"
        assert "weights" not in r and "trades" not in r


def test_short_daily_history_with_a_weekly_benchmark_does_not_run(tmp_path: Path) -> None:
    w = world(tmp_path, ("S", "BMW"))
    bars(w, "S", _walk(DAILY[:30], 1))
    bars(w, "BMW", _walk(WEEKS, 2))
    cfg = SimConfig(
        ("S",), START, D("1000"), strategy={"kind": "target_weights", "weights": {"S": "1"}}
    )
    w.sim.create("p", "p", cfg, NOW)
    w.sim.advance("p")
    client = TestClient(create_app(tmp_path))
    body = {"target": "5000", "years": 5, "paths": 100}
    url = "/api/portfolios/p/projection"
    assert client.post(url, json=body).json()["status"] == "insufficient_history"
    out = client.post(url, json={**body, "benchmark": "BMW"}).json()
    assert (out["status"], out["benchmark"]) == ("prices_not_daily", "BMW")
    assert _benchmark_returns(w.store, "BMW")[2] == [7] * (len(WEEKS) - 1)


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
    w.sim.create("p", "p", cfg, NOW)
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
