"""Return figures contain the costs of the portfolio's first day (#283); hand-computed."""

from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest

from foliosimlab.perf import metrics as perf_metrics
from foliosimlab.perf import projection
from foliosimlab.research.walkforward import parse_spec, run_walkforward
from foliosimlab.sim.counterfactual import Alternative, run_counterfactual
from test_opening import App, position
from wf_support import INSTRUMENTS, constant_bars, make_registry

# One year apart (365 days), so XIRR and CAGR over D0..D1 equal the TWR.
D0, D1, D2 = date(2021, 1, 4), date(2022, 1, 4), date(2022, 1, 5)
PASSIVE = {"version": 1, "kind": "passive", "instrument": "S"}
ISIN = "DE000SYNTH01"


@pytest.fixture
def app(tmp_path: Path) -> App:
    a = App(tmp_path)
    a.instrument("S", ISIN)
    a.bars("S", {D0: "10", D1: "10", D2: "10"})
    return a


def portfolio(app: App, start: date = D0, to: date = D1, **config: Any) -> str:
    pid = app.create(
        start_date=start.isoformat(),
        **{"instruments": ["S"], "strategy": PASSIVE, "broker_profile": "direktbank", **config},
    )
    app.run(pid, to)
    return pid


def figures(app: App, pid: str, *keys: str) -> list[D]:
    metrics = app.get(f"{pid}/performance")["metrics"]
    return [D(metrics[k]) for k in keys]


def close(a: D, b: str) -> bool:
    return abs(a - D(b)) <= D("1e-8")


@pytest.mark.parametrize(
    ("profile", "value", "expected"),
    [
        # 1000 EUR in, first order costs 7.40 / 1.00 / 10.00, price constant at 10.
        ("direktbank", "992.60", "-0.0074"),
        ("neobroker", "999.00", "-0.0010"),
        ("filialbank", "990.00", "-0.0100"),
    ],
)
def test_golden_first_day_costs(app: App, profile: str, value: str, expected: str) -> None:
    pid = portfolio(app, start_capital="1000", broker_profile=profile)
    perf = app.get(f"{pid}/performance")
    assert perf["valuations"][0]["value"] == value
    m = perf["metrics"]
    # TWR = V0 / 1000 - 1; XIRR: -1000 on D0, V on D0 + 365 days; drawdown from the base 1.
    assert D(m["twr"]) == D(expected)
    assert close(D(m["xirr"]), expected) and close(D(m["cagr"]), expected)
    assert D(m["max_drawdown"]) == D(expected) and m["time_under_water_days"] == 365
    assert D(m["volatility"] or "0") == 0  # the one-off is no day-to-day fluctuation
    assert [D(p["value"]) for p in perf["series"]] == [1 + D(expected)] * 2


def test_one_simulated_day_has_a_return(app: App) -> None:
    pid = portfolio(app, to=D0, start_capital="1000")
    m = app.get(f"{pid}/performance")["metrics"]
    assert D(m["twr"]) == D(m["max_drawdown"]) == D("-0.0074")
    assert m["xirr"] is None and m["cagr"] is None  # no time span to annualise


def test_savings_plan_without_starting_capital(app: App) -> None:
    plan = {"id": "1", "instrument_id": "S", "amount": "100", "day": 4, "start": "2021-01"}
    pid = portfolio(app, to=D0, savings_plans=[plan], broker_profile="filialbank")
    perf = app.get(f"{pid}/performance")
    value = D(perf["valuations"][0]["value"])
    # Instalment 100 pays its fee 1.50 + 1 % = 2.50: order 97.50, value 97.50.
    assert value == D("97.50")
    assert D(perf["metrics"]["twr"]) == D("-0.025")


@pytest.mark.parametrize(
    ("capital", "value", "expected"),
    [
        # Take-over of 100 shares at 10 = 1000, nothing is bought: no cost, no return.
        ("0", "1000.00", "0"),
        # Plus 1000 cash invested for 7.40: 1992.60 / 2000 - 1.
        ("1000", "1992.60", "-0.0037"),
    ],
)
def test_take_over(app: App, capital: str, value: str, expected: str) -> None:
    pid = portfolio(app, start_capital=capital, opening_positions=[position(ISIN)])
    perf = app.get(f"{pid}/performance")
    assert perf["valuations"][0]["value"] == value
    assert D(perf["metrics"]["twr"]) == D(expected)
    assert close(D(perf["metrics"]["xirr"]), expected)
    assert D(perf["metrics"]["max_drawdown"]) == D(expected)


def test_replay_counterfactual_equals_the_original(app: App) -> None:
    pid = portfolio(app, start_capital="1000")
    out = run_counterfactual(app.app.state.engine, app.store, pid, Alternative("replay"), D0)
    assert out["actual"] == out["counterfactual"]
    assert D(out["actual"]["metrics"]["twr"]) == D("-0.0074")
    assert D(out["deltas"]["twr"]) == D(out["deltas"]["xirr"]) == 0


def test_comparison_period_on_and_after_the_first_day(app: App) -> None:
    pid = portfolio(app, to=D2, start_capital="1000")

    def entry(start: date) -> dict[str, Any]:
        r = app.client.post(
            "/api/comparison",
            json={"portfolio_ids": [pid], "start": start.isoformat(), "export": False},
        )
        assert r.status_code == 200, r.text
        return dict(r.json()["report"]["agents"][0]["metrics"])

    on, after = entry(D0), entry(D1)
    assert (D(on["twr"]), D(on["fees"])) == (D("-0.0074"), D("7.40"))
    assert D(on["max_drawdown"]) == D("-0.0074")
    # The value of D1 already contains the cost: it stays the base of the later period.
    assert [D(after[k]) for k in ("twr", "fees", "max_drawdown")] == [D(0)] * 3


def test_overview_chart_with_different_start_dates(app: App) -> None:
    early = portfolio(app, to=D2, start_capital="1000")
    late = portfolio(app, start=D1, to=D2, start_capital="1000", broker_profile="neobroker")

    def chart(*ids: str) -> list[list[D]]:
        r = app.client.get(f"/api/compare?ids={','.join(ids)}")
        assert r.status_code == 200, r.text
        return [[D(p["value"]) for p in x["series"]] for x in r.json()["portfolios"]]

    # Common days D1, D2: the older portfolio is rebased to 1 on D1; the one that starts on
    # D1 keeps what its first day cost (999 / 1000).
    assert chart(early, late) == [[1, 1], [D("0.999")] * 2]
    # Alone, a portfolio starts on its first day and shows its cost: 992.60 / 1000.
    assert chart(early) == [[D("0.9926")] * 3]


def test_projection_sample_leaves_the_first_day_out(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Daily prices: the projection runs on daily returns only (#321).
    days = [D0 + timedelta(i) for i in range(3)]
    app.bars("S", {d: "10" for d in days})
    pid = portfolio(app, to=days[-1], start_capital="1000")
    seen: list[list[D]] = []

    def spy(returns: list[D], **kw: Any) -> dict[str, Any]:
        seen.append(list(returns))
        return projection.project(returns, **kw)

    monkeypatch.setattr("foliosimlab.api.performance.project", spy)
    r = app.client.post(f"/api/portfolios/{pid}/projection", json={"target": "2000", "years": 1})
    assert r.status_code == 200, r.text
    assert seen == [[D(0), D(0)]]


def test_walk_forward_folds_include_their_first_day(tmp_path: Path) -> None:
    store = constant_bars(tmp_path / "data", {"AAA": [D(10)] * 70, "BBB": [D(10)] * 70})
    config = """
sim:
  instruments: [AAA, BBB]
  start_capital: 1000
  broker_profile: direktbank
  strategy: {kind: target_weights, weights: {AAA: "1"}}
benchmark: {id: bbb, version: 1}
configured_at: "2024-04-01T00:00:00+00:00"
splits: {mode: expanding, train_size: 30, test_size: 20}
"""
    report = run_walkforward(
        parse_spec(config), store, INSTRUMENTS, make_registry(tmp_path / "reg")
    )
    assert report["report_version"] == 9 and len(report["folds"]) == 2
    # Every fold is a new portfolio that pays 7.40 on its first of 20 days (19 days apart).
    cagr = (D("0.9926") ** (D(365) / 19) - 1).quantize(D("0.0000000001"))
    for fold in report["folds"]:
        for key in ("strategy", "benchmark"):
            m = fold[key]["metrics"]
            assert D(m["twr"]) == D(m["max_drawdown"]) == D("-0.0074"), (key, fold["index"])
            assert D(m["cagr"]) == cagr and D(m["volatility"]) == 0


# -- money put into an empty portfolio (#289) ------------------------------------------

# Filialbank: an instalment of 100 pays 1.50 + 1 % = 2.50; the price stays at 10.
FEB, MAR, JAN22 = date(2021, 2, 4), date(2021, 3, 4), date(2022, 1, 4)
END = date(2023, 1, 4)


def saver(app: App, first: str, last: str | None = None, to: date = END, **config: Any) -> str:
    app.bars("S", {d: "10" for d in (FEB, MAR, END)})
    plan = {"id": "1", "instrument_id": "S", "amount": "100", "day": 4, "start": first}
    plan |= {"end": last} if last else {}
    return portfolio(app, to=to, savings_plans=[plan], broker_profile="filialbank", **config)


def growth(total: str, days: int) -> D:
    return ((1 + D(total)) ** (D(365) / days) - 1).quantize(D("0.0000000001"))


@pytest.mark.parametrize(
    ("first", "last", "to", "value", "fees", "twr", "since"),
    [
        # Day 1: 97.50 / 100 - 1 = -0.025. Day 2: (195 - 100) / 97.50 - 1 = -2.50 / 97.50.
        # Linked: 0.975 * 95 / 97.5 - 1 = -0.05.
        ("2021-02", "2021-03", MAR, "195.00", "5.00", "-0.05", FEB),
        ("2022-01", None, D1, "97.50", "2.50", "-0.025", JAN22),
    ],
)
def test_golden_first_instalment_after_the_first_day(
    app: App, first: str, last: str | None, to: date, value: str, fees: str, twr: str, since: date
) -> None:
    app.bars("S", {D2: "10"})
    pid = saver(app, first, last, to=to)
    if to == D1:  # one more day, so the funded span can be annualised
        app.run(pid, D2)
        to = D2
    perf = app.get(f"{pid}/performance")
    m = perf["metrics"]
    assert (perf["valuations"][-1]["value"], D(m["fees"])) == (value, D(fees))
    assert D(m["twr"]) == D(m["max_drawdown"]) == D(twr)
    # CAGR from the first instalment, not from the idle days before it.
    assert D(m["cagr"]) == growth(twr, (to - since).days)
    assert m["time_under_water_days"] == (to - since).days
    assert D(perf["series"][0]["value"]) == 1
    assert D(perf["series"][-1]["value"]).quantize(D("1e-10")) == 1 + D(twr)


def test_one_off_stays_out_of_volatility_sharpe_sortino_and_projection(
    app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Daily prices: the projection runs on daily returns only (#321).
    last = MAR + timedelta(6)
    app.bars("S", {FEB + timedelta(i): "10" for i in range((last - FEB).days + 1)})
    pid = saver(app, "2021-02", "2021-03", to=last)
    seen: list[list[D]] = []

    def spy(returns: list[D], **kw: Any) -> dict[str, Any]:
        seen.append(list(returns))
        return projection.project(returns, **kw)

    monkeypatch.setattr("foliosimlab.api.performance.project", spy)
    r = app.client.post(f"/api/portfolios/{pid}/projection", json={"target": "2000", "years": 1})
    assert r.status_code == 200, r.text
    # FEB..MAR: the second instalment opens with money (ordinary return), then a flat day. The
    # first instalment, put into the empty portfolio, is in neither the sample nor the ratios.
    second = D("-2.5") / D("97.5")
    [only] = [r for r in seen[0] if r != 0]
    assert only.quantize(D("1e-20")) == second.quantize(D("1e-20"))
    assert len(seen[0]) == (last - FEB).days
    perf = app.get(f"{pid}/performance")
    values = [(date.fromisoformat(v["day"]), D(v["value"])) for v in perf["valuations"]]
    flows = [(FEB, D(100)), (MAR, D(100))]
    rets = [r for _, r in perf_metrics.daily_returns(values, flows)]
    m = perf["metrics"]
    for key, fn in (("volatility", perf_metrics.volatility), ("sharpe", perf_metrics.sharpe),
                    ("sortino", perf_metrics.sortino)):  # fmt: skip
        assert m[key] == (None if fn(rets) is None else str(fn(rets))), key


APR = date(2021, 4, 6)
IDLE = date(2021, 1, 11)  # after the first day, before the first instalment: value 0


def emptied(app: App) -> str:
    """Instalment in February, everything withdrawn in March, instalment again in April."""
    app.bars("S", {d: "10" for d in (IDLE, FEB, MAR, APR)})
    buy = {"instrument_id": "S", "amount": "100", "day": 4}
    plans = [
        buy | {"id": "1", "start": "2021-02", "end": "2021-02"},
        buy | {"id": "2", "start": "2021-04"},
    ]
    withdrawal = {"amount": "1000", "day": 4, "start": "2021-03", "end": "2021-03"}
    return portfolio(
        app, to=APR, savings_plans=plans, withdrawal=withdrawal, broker_profile="filialbank"
    )


def test_emptied_and_paid_into_again(app: App) -> None:
    pid = emptied(app)
    perf = app.get(f"{pid}/performance")
    assert [D(v["value"]) for v in perf["valuations"]][-4:] == [0, D("97.50"), 0, D("97.50")]
    # FEB: 97.50 / 100. MAR: the sale of 97.50 is a single order (fee 9.90), 87.60 is paid
    # out: (0 + 87.60) / 97.50. APR: 97.50 / 100 again. Linked: 0.876 * 0.975 - 1.
    total = "-0.1459"
    m = perf["metrics"]
    assert D(m["twr"]).quantize(D("1e-8")) == D(total).quantize(D("1e-8"))
    assert D(m["max_drawdown"]).quantize(D("1e-8")) == D(total).quantize(D("1e-8"))
    # Annualised from the first instalment; the empty month counts.
    assert close(D(m["cagr"]), str(growth(total, (APR - FEB).days)))
    assert D(m["volatility"] or "0") == 0 or m["volatility"] is None


def test_comparison_period_starting_while_empty(app: App) -> None:
    pid = emptied(app)

    def twr_from(start: date) -> D:
        r = app.client.post(
            "/api/comparison",
            json={"portfolio_ids": [pid], "start": start.isoformat(), "export": False},
        )
        assert r.status_code == 200, r.text
        return D(r.json()["report"]["agents"][0]["metrics"]["twr"]).quantize(D("1e-8"))

    assert twr_from(IDLE) == D("-0.1459")
    # From the day it was emptied (value 0): only the new instalment.
    assert twr_from(MAR) == D("-0.025")


def test_overview_chart_of_a_saver(app: App) -> None:
    pid = saver(app, "2021-02", "2021-03", to=MAR)
    r = app.client.get(f"/api/compare?ids={pid}")
    assert r.status_code == 200, r.text
    values = [D(p["value"]) for p in r.json()["portfolios"][0]["series"]]
    assert values[0] == 1 and values[-1].quantize(D("1e-10")) == D("0.95")


def test_replay_counterfactual_of_a_saver_equals_the_original(app: App) -> None:
    pid = saver(app, "2021-02", "2021-03", to=MAR)
    out = run_counterfactual(app.app.state.engine, app.store, pid, Alternative("replay"), D0)
    assert out["actual"] == out["counterfactual"]
    assert D(out["actual"]["metrics"]["twr"]) == D("-0.05")
    assert D(out["deltas"]["twr"]) == 0


def test_walk_forward_fold_with_its_first_instalment_after_its_first_day(tmp_path: Path) -> None:
    store = constant_bars(tmp_path / "data", {"AAA": [D(10)] * 70, "BBB": [D(10)] * 70})
    config = """
sim:
  instruments: [AAA, BBB]
  start_capital: 0
  savings_amount: 100
  savings_day: 5
  broker_profile: filialbank
  strategy: {kind: target_weights, weights: {AAA: "1"}}
benchmark: {id: bbb, version: 1}
configured_at: "2024-04-01T00:00:00+00:00"
splits: {mode: expanding, train_size: 30, test_size: 20}
"""
    report = run_walkforward(
        parse_spec(config), store, INSTRUMENTS, make_registry(tmp_path / "reg")
    )
    assert report["report_version"] == 9 and len(report["folds"]) == 2
    # Folds 2024-01-31..02-19 and 02-20..03-10: one instalment each, on 02-05 and 03-05.
    for fold, days in zip(report["folds"], (14, 5), strict=True):
        for key in ("strategy", "benchmark"):
            m = fold[key]["metrics"]
            assert D(m["twr"]) == D(m["max_drawdown"]) == D("-0.025"), (key, fold["index"])
            assert D(m["cagr"]) == growth("-0.025", days)
            assert D(m["volatility"]) == 0 and m["sharpe"] is None
