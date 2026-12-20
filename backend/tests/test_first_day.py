"""Return figures contain the costs of the portfolio's first day (#283); hand-computed."""

from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest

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
    pid = portfolio(app, to=D2, start_capital="1000")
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
    assert report["report_version"] == 6 and len(report["folds"]) == 2
    # Every fold is a new portfolio that pays 7.40 on its first of 20 days (19 days apart).
    cagr = (D("0.9926") ** (D(365) / 19) - 1).quantize(D("0.0000000001"))
    for fold in report["folds"]:
        for key in ("strategy", "benchmark"):
            m = fold[key]["metrics"]
            assert D(m["twr"]) == D(m["max_drawdown"]) == D("-0.0074"), (key, fold["index"])
            assert D(m["cagr"]) == cagr and D(m["volatility"]) == 0
