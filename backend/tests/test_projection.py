"""Golden tests for the Monte-Carlo goal projection (hand-computed, synthetic data)."""

import random
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from foliosimlab.api.performance import _benchmark_returns
from foliosimlab.app.server import create_app
from foliosimlab.data.ports import Bar, CorporateAction, CorporateActionKind
from foliosimlab.data.store import MarketStore
from foliosimlab.perf.projection import BLOCK_DAYS, WithdrawalTax, project
from foliosimlab.sim.config import SimConfig
from foliosimlab.tax.profile import TaxProfile
from test_sim import NOW, bars, world

KW: dict[str, Any] = {
    "start_value": D("1000"),
    "monthly_contribution": D("100"),
    "years": 1,
    "target": D("2000"),
}


def test_constant_return_matches_closed_form() -> None:
    r = D("0.001")
    g = (1 + r) ** BLOCK_DAYS
    expected = D("1000") * g**12 + D("100") * (g**12 - 1) / (g - 1)
    out = project([r] * 300, **KW, paths=100)
    final = {p: v[-1] for p, v in out["percentiles"].items()}
    assert set(final.values()) == {str(expected.quantize(D("0.01")))}
    assert out["percentiles"]["50"][0] == "1000.00"
    # Month 1 by hand: 1000 * g + 100 with g = 1.001**21.
    assert out["percentiles"]["50"][1] == str((1000 * g + 100).quantize(D("0.01")))
    assert out["probability"] == "0" if expected < 2000 else "1"


def test_zero_return_is_contributions_only() -> None:
    out = project([D(0)] * 300, **KW, paths=100)
    assert out["percentiles"]["95"][-1] == "2200.00" and out["probability"] == "1"
    assert project([D(0)] * 300, **{**KW, "target": D("2200.01")}, paths=100)["probability"] == "0"


def _noisy() -> list[D]:
    rng = random.Random(1)
    return [D(rng.randint(-150, 160)) / 10000 for _ in range(400)]


def test_deterministic_with_seed_and_ordered_percentiles() -> None:
    a = project(_noisy(), **KW, seed=7, paths=200)
    assert a == project(_noisy(), **KW, seed=7, paths=200)
    assert a != project(_noisy(), **KW, seed=8, paths=200)
    p = {k: [D(x) for x in v] for k, v in a["percentiles"].items()}
    for i in range(a["months"] + 1):
        col = [p[k][i] for k in ("5", "25", "50", "75", "95")]
        assert col == sorted(col)
    assert p["5"][-1] < p["95"][-1] and 0 < D(a["probability"]) < 1


def test_short_history_stops() -> None:
    out = project([D("0.01")] * 10, **KW)
    assert out["status"] == "insufficient_history" and "percentiles" not in out


def test_projection_endpoint(tmp_path: Path) -> None:
    w = world(tmp_path)
    d1 = date(2021, 1, 4)
    bars(w, "S", {d1: "10", d1 + timedelta(1): "10"})
    bars(w, "BM", {d1 + timedelta(i): str(100 + i) for i in range(300)})
    cfg = SimConfig(
        ("S",), d1, D("1000"), strategy={"kind": "target_weights", "weights": {"S": "1"}}
    )
    w.sim.create("p", "p", cfg, NOW)
    w.sim.advance("p")
    client = TestClient(create_app(tmp_path))
    body = {"target": "5000", "years": 5, "monthly_contribution": "50", "paths": 200}
    short = client.post("/api/portfolios/p/projection", json=body).json()
    assert short["status"] == "insufficient_history"
    r = client.post("/api/portfolios/p/projection", json={**body, "benchmark": "BM"}).json()
    assert r["status"] == "ok" and r["return_source"] == "benchmark" and r["months"] == 60
    assert r["benchmark_price_return_only"] is True and r["not_modelled"]
    assert r == client.post("/api/portfolios/p/projection", json={**body, "benchmark": "BM"}).json()
    assert client.post("/api/portfolios/p/projection", json={**body, "years": 0}).status_code == 422
    assert client.post("/api/portfolios/zzz/projection", json=body).status_code == 404


def test_withdrawal_constant_return_matches_annuity() -> None:
    r = D("0.001")
    g = (1 + r) ** BLOCK_DAYS
    kw = {**KW, "years": 2, "monthly_withdrawal": D("50"), "withdrawal_start_month": 6}
    out = project([r] * 300, **kw, paths=50)
    v = D("1000")
    for m in range(1, 25):
        v = v * g + 100 if m <= 6 else v * g - 50
    assert {p[-1] for p in out["percentiles"].values()} == {str(v.quantize(D("0.01")))}
    assert out["success_probability"] == "1" and out["depletion_month"] == {
        "5": None,
        "25": None,
        "50": None,
    }


def test_zero_return_depletion_month_is_v0_over_w() -> None:
    kw = {**KW, "monthly_contribution": D(0), "years": 2, "monthly_withdrawal": D("100")}
    out = project([D(0)] * 300, **kw, paths=50)
    assert out["depletion_month"] == {"5": 10, "25": 10, "50": 10}
    assert out["success_probability"] == "0"
    assert out["percentiles"]["50"][10:] == ["0.00"] * 15  # stays 0


def test_indexation_and_no_withdrawal_unchanged() -> None:
    kw = {**KW, "monthly_contribution": D(0), "years": 3, "monthly_withdrawal": D("100")}
    # w = 100 in months 1..12, 110 in 13..24: 1000 lasts 10 months; with start 12: 12 free months.
    out = project(
        [D(0)] * 300, **{**kw, "indexation": D(10), "withdrawal_start_month": 12}, paths=20
    )
    assert out["depletion_month"]["50"] == 22
    base = project(_noisy(), **KW, seed=7, paths=200)
    same = project(_noisy(), **KW, seed=7, paths=200, monthly_withdrawal=D(0))
    assert base == same and base["success_probability"] == "1"


def test_withdrawal_endpoint_validates_start(tmp_path: Path) -> None:
    w = world(tmp_path)
    d1 = date(2021, 1, 4)
    bars(w, "S", {d1: "10"})
    cfg = SimConfig(
        ("S",), d1, D("1000"), strategy={"kind": "target_weights", "weights": {"S": "1"}}
    )
    w.sim.create("p", "p", cfg, NOW)
    w.sim.advance("p")
    client = TestClient(create_app(tmp_path))
    body = {"target": "5000", "years": 1, "monthly_withdrawal": "10", "withdrawal_start_month": 13}
    assert client.post("/api/portfolios/p/projection", json=body).status_code == 422


# --- tax on withdrawals (gain_share, #172) -----------------------------------------------

TAX_KW: dict[str, Any] = {
    "start_value": D("10000"),
    "monthly_contribution": D(0),
    "years": 1,
    "target": D("1"),
    "monthly_withdrawal": D("500"),
    "paths": 20,
}


def _tax(basis: str, tf: str = "0", **profile: Any) -> WithdrawalTax:
    return WithdrawalTax(D(basis), D(tf), TaxProfile(**profile), 2026, 1)


def test_tax_model_off_equals_untaxed() -> None:
    plain = project([D(0)] * 300, **TAX_KW)
    assert plain["tax_model"] is None and "taxes" in plain["not_modelled"]
    assert "tax_flags" not in plain
    zero = project([D(0)] * 300, **TAX_KW, tax=_tax("10000"))  # basis = value: no gain, no tax
    assert zero["percentiles"] == plain["percentiles"]
    assert zero["tax_model"] == "gain_share" and "taxes" not in zero["not_modelled"]
    assert zero["tax_paid_median"] == "0.00"


def test_gain_share_golden_zero_return_one_year() -> None:
    # g = 1, V0 = 10000, B0 = 5000, w = 500 net, no church tax, single, 2026 (allowance 1000).
    # tau = 0.25 * 1.055 = 0.26375. Month 1: h = 5000/10000 = 0.5; h*w = 250 <= 1000 -> s = 500,
    #   used = 250; V = 9500, B = 5000 * (1 - 500/10000) = 4750.
    # Month 2: h = 4750/9500 = 0.5 again (proportional basis keeps the gain share at g = 1);
    #   s = 500, used = 500; V = 9000. Month 3: s = 500, used = 750; V = 8500.
    # Month 4: h*w = 250 > free 250? no, equal -> s = 500, used = 1000; V = 8000, B = 4000.
    # Month 5: free = 0, h = 0.5: s = (500 - 0) / (1 - 0.26375 * 0.5) = 500 / 0.868125 = 575.9539...
    #   tax = 0.26375 * (0.5 * s) = 75.9539... - check: s - tax = 500.
    # From month 5 on every sale is grossed up; the allowance renews in January 2027 (outside).
    out = project([D(0)] * 300, **TAX_KW, tax=_tax("5000"))
    path = [D(x) for x in out["percentiles"]["50"]]
    assert path[:5] == [D("10000"), D("9500"), D("9000"), D("8500"), D("8000")]
    s5 = D(500) / (1 - D("0.26375") * D("0.5"))
    assert path[5] == (D(8000) - s5).quantize(D("0.01"))
    assert s5.quantize(D("0.01")) == D("575.95")
    # Net check: gross sale minus tax equals the withdrawal in a month after the allowance.
    assert (s5 - D("0.26375") * D("0.5") * s5).quantize(D("0.01")) == D("500.00")


def test_allowance_renews_each_calendar_year() -> None:
    # Month 0 = November 2026, so month 1 = December 2026, months 2.. = 2027 onwards (2027 is in
    # the table; extrapolation starts with 2028 = month 14). Zero return, B = 0 -> h = 1,
    # w = 500, allowance 1000.
    # Month 1: s = 500, used 500 (2026). Month 2 (Jan 2027): allowance renewed, s = 500, used 500.
    # Month 3: s = 500, used 1000. Month 4: free = 0, s = 500 / (1 - 0.26375) = 679.0...
    t = WithdrawalTax(D(0), D(0), TaxProfile(), 2026, 11)
    out = project([D(0)] * 300, **TAX_KW, tax=t)
    path = [D(x) for x in out["percentiles"]["50"]]
    assert path[:4] == [D(10000), D(9500), D(9000), D(8500)]
    assert path[4] == (D(8500) - D(500) / (1 - D("0.26375"))).quantize(D("0.01"))
    assert out["tax_paid_median"] != "0.00"
    assert "rules_extrapolated" not in out["tax_flags"]  # horizon ends Nov 2027
    longer = project([D(0)] * 300, **{**TAX_KW, "years": 2}, tax=t)
    assert "rules_extrapolated" in longer["tax_flags"]  # month 14 = Jan 2028


def test_projection_flag_starts_in_2028() -> None:
    t = WithdrawalTax(D(0), D(0), TaxProfile(), 2026, 1)
    # Month m is in year 2026 + m // 12: months 1..12 reach 2027, month 24 is Jan 2028.
    at_2027_end = project([D(0)] * 300, **TAX_KW, tax=t)
    assert "rules_extrapolated" not in at_2027_end["tax_flags"]
    into_2028 = project([D(0)] * 300, **{**TAX_KW, "years": 2}, tax=t)
    assert "rules_extrapolated" in into_2028["tax_flags"]


def test_teilfreistellung_equity_fund_golden() -> None:
    # Basis 0 (full gain), equity fund tf = 0.30: h = 0.7. w = 1000, g = 1, V0 = 100000.
    # Allowance 1000: h*w = 700 <= 1000 -> s = 1000, used 700. Month 2: free = 300, h*w = 700 > 300
    # -> s = (1000 - 0.26375 * 300) / (1 - 0.26375 * 0.7) = 920.875 / 0.815375 = 1129.39
    kw = {**TAX_KW, "start_value": D("100000"), "monthly_withdrawal": D("1000")}
    out = project([D(0)] * 300, **kw, tax=_tax("0", "0.30"))
    path = [D(x) for x in out["percentiles"]["50"]]
    assert path[1] == D("99000.00")
    # The basis stays 0, the gain share stays 1 at g = 1, h = 0.7 throughout.
    s2 = (D(1000) - D("0.26375") * D(300)) / (1 - D("0.26375") * D("0.7"))
    assert s2.quantize(D("0.01")) == D("1129.39")
    assert path[2] == (D(99000) - s2).quantize(D("0.01"))
    # Without Teilfreistellung the same sale costs more.
    no_tf = project([D(0)] * 300, **kw, tax=_tax("0", "0"))
    assert D(no_tf["percentiles"]["50"][2]) < path[2]


def test_church_tax_rate_in_gross_up() -> None:
    # k = 0.09: tau = 0.25 / 1.0225 * (1 + 0.055 + 0.09) = 0.279951...
    kw = {**TAX_KW, "start_value": D("100000"), "monthly_withdrawal": D("5000")}
    out = project([D(0)] * 300, **kw, tax=_tax("0", church_tax_rate=D("0.09")))
    tau = D("0.25") / D("1.0225") * D("1.145")
    # Month 1: h = 1, free = 1000: s = (5000 - tau * 1000) / (1 - tau).
    s1 = (D(5000) - tau * 1000) / (1 - tau)
    assert D(out["percentiles"]["50"][1]) == (D(100000) - s1).quantize(D("0.01"))


def test_loss_position_pays_no_tax() -> None:
    out = project([D(0)] * 300, **TAX_KW, tax=_tax("20000"))
    assert D(out["percentiles"]["50"][-1]) == D(10000) - 12 * D(500)
    assert out["tax_paid_median"] == "0.00" and "loss_pots_simplified" in out["tax_flags"]


def test_tax_endpoint(tmp_path: Path) -> None:
    w = world(tmp_path)
    d1 = date(2021, 1, 4)
    bars(w, "S", {d1: "10", d1 + timedelta(1): "10"})
    bars(w, "BM", {d1 + timedelta(i): str(100 + i) for i in range(300)})
    cfg = SimConfig(
        ("S",), d1, D("1000"), strategy={"kind": "target_weights", "weights": {"S": "1"}}
    )
    w.sim.create("p", "p", cfg, NOW)
    w.sim.advance("p")
    client = TestClient(create_app(tmp_path))
    body = {
        "target": "100", "years": 2, "paths": 100, "benchmark": "BM",
        "monthly_withdrawal": "20", "tax_model": "gain_share",
    }  # fmt: skip
    r = client.post("/api/portfolios/p/projection", json=body).json()
    assert r["status"] == "ok" and r["tax_model"] == "gain_share"
    assert "taxes" not in r["not_modelled"]
    assert {"vorabpauschale_not_modelled", "loss_pots_simplified"} <= set(r["tax_flags"])
    assert "fund_type_unknown" not in r["tax_flags"]  # a stock
    off = client.post("/api/portfolios/p/projection", json={**body, "tax_model": None}).json()
    assert off["tax_model"] is None and "taxes" in off["not_modelled"]
    assert (
        client.post("/api/portfolios/p/projection", json={**body, "tax_model": "x"}).status_code
        == 422
    )


@pytest.mark.parametrize("providers", [("csv",), ("csv", "other")])
def test_benchmark_without_factors_is_split_adjusted(
    tmp_path: Path, providers: tuple[str, ...]
) -> None:
    store = MarketStore(tmp_path)
    days = [date(2024, 1, i) for i in range(2, 6)]
    store.write_bars(
        [
            Bar("B", d, D(c), None, None, "csv", "t")
            for d, c in zip(days, ["100", "100", "50", "50"], strict=True)
        ],
        NOW,
    )
    store.write_actions(
        [CorporateAction("B", days[2], CorporateActionKind.SPLIT, D(2), p, "t") for p in providers],
        NOW,
    )
    assert _benchmark_returns(store, "B") == (
        [D(0)] * 3,
        False,
        list(zip(days, days[1:], strict=False)),
    )
