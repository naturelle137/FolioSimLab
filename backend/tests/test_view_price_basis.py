"""Every view of a simulated day keeps the prices of its stored value (#314).

Synthetic equity ETF ``F`` and stock ``S``, target weights 50/50, one close per weekday.
"""

from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from foliosimlab.app.server import create_app
from foliosimlab.core.instruments import FundType, Instrument, InstrumentType
from foliosimlab.sim.config import SimConfig
from foliosimlab.sim.counterfactual import Alternative, run_counterfactual
from test_liquidation_price_basis import forget_basis
from test_sim import NOW, World, bars, world

START = date(2023, 1, 2)
DAYS = [d for i in range(420) if (d := START + timedelta(days=i)).weekday() < 5]
LAST, PAST = DAYS[-1], DAYS[-60]
PROJECTION = {
    "target": "20000",
    "years": 20,
    "monthly_withdrawal": "100",
    "tax_model": "gain_share",
    "paths": 200,
}


def closes(i: int, iid: str, trend: str) -> str:
    """A wiggle that ends at 0, so both close the flat series at 100 on the last day."""
    back = len(DAYS) - 1 - i
    wiggle = D(back % (3 if iid == "F" else 5))
    return str(100 + wiggle - back * D(trend))


def portfolio(path: Path, trend: str = "0") -> World:
    w = world(path, ())
    w.ledger.add_instrument(Instrument("F", InstrumentType.ETF, "EUR", fund_type=FundType.EQUITY))
    w.ledger.add_instrument(Instrument("S", InstrumentType.STOCK, "EUR"))
    for iid in ("F", "S"):
        bars(w, iid, {d: closes(i, iid, trend) for i, d in enumerate(DAYS)})
    cfg = SimConfig(
        ("F", "S"), START, D("10000"), D(0), 1,
        strategy={"kind": "target_weights", "weights": {"F": "0.5", "S": "0.5"}},
        freistellungsauftrag_share=D(0),
    )  # fmt: skip
    w.sim.create("p", "t", cfg, NOW, kind="simulation")
    w.sim.advance("p")
    return w


def correct(w: World) -> None:
    """A later fetch corrects the close of ``S`` on the last and on a past day."""
    bars(w, "S", {LAST: "60", PAST: "60"})


def get(client: TestClient, url: str) -> Any:
    got = client.get(url)
    assert got.status_code == 200, (url, got.text)
    return got.json()


def figures(path: Path) -> dict[str, Any]:
    client = TestClient(create_app(path))
    base = "/api/portfolios/p"
    trades = client.post(f"{base}/optimise", json={"objective": "min_variance"}).json()["trades"]
    return {
        "holdings": get(client, f"{base}/holdings"),
        "risk": get(client, f"{base}/risk"),
        "past": get(client, f"{base}/risk?as_of={PAST}"),
        "stored_past": next(
            v["market_value"]
            for v in get(client, f"{base}/performance")["valuations"]
            if v["day"] == PAST.isoformat()
        ),
        "trades": trades,
        "projection": client.post(f"{base}/projection", json=PROJECTION).json(),
    }


def current(trades: dict[str, Any]) -> tuple[str, dict[str, str]]:
    """What the trade list says about the holdings; the targets use today's history."""
    return trades["invested_value"], {
        i["instrument_id"]: i["current_weight"] for i in trades["items"]
    }


def test_golden_a_corrected_close_leaves_risk_trades_and_projection(tmp_path: Path) -> None:
    w = portfolio(tmp_path)
    before = figures(tmp_path)
    values = {h["instrument_id"]: D(h["value"]) for h in before["holdings"]}
    held = w.ledger.state("p").positions()
    # Both close at 100 on the last day: value = quantity * 100.
    assert values == {i: (q * 100).quantize(D("0.01")) for i, q in held.items()}
    total = sum(values.values())
    weights = {i: str((v / total).quantize(D("0.000001"))) for i, v in values.items()}
    assert before["risk"]["asset_type"] == {"equity": weights["S"], "fund": weights["F"]}
    assert current(before["trades"]) == (str(total), weights)
    assert before["projection"]["status"] == "ok"

    correct(w)
    after = figures(tmp_path)
    for key in ("holdings", "risk", "past", "projection", "stored_past"):
        assert after[key] == before[key], key
    assert current(after["trades"]) == current(before["trades"])


def test_golden_projection_tax_keeps_the_stored_gain(tmp_path: Path) -> None:
    w = portfolio(tmp_path, trend="0.2")
    before = figures(tmp_path)["projection"]
    assert D(before["tax_paid_median"]) > 0
    correct(w)
    assert figures(tmp_path)["projection"] == before


def test_without_stored_closes_no_figure_mixes_prices(tmp_path: Path) -> None:
    w = portfolio(tmp_path)
    forget_basis(w)
    correct(w)
    after = figures(tmp_path)
    assert {h["price_status"] for h in after["holdings"]} == {"changed"}
    for key, day in (("risk", LAST), ("past", PAST)):
        assert after[key] == {"as_of": day.isoformat(), "status": "price_changed", "unpriced": []}
    assert after["trades"] == {"status": "price_changed", "items": []}
    assert after["projection"]["status"] == "tax_not_modelled"
    assert after["projection"]["flags"] == ["tax_price_changed"]
    client = TestClient(create_app(tmp_path))
    untaxed = {k: v for k, v in PROJECTION.items() if k != "tax_model"}
    assert client.post("/api/portfolios/p/projection", json=untaxed).json()["status"] == "ok"


def test_a_day_without_a_stored_value_reads_the_current_price(tmp_path: Path) -> None:
    w = portfolio(tmp_path)
    after_last = f"/api/portfolios/p/risk?as_of={LAST + timedelta(days=1)}"
    before = get(TestClient(create_app(tmp_path)), after_last)
    correct(w)
    after = get(TestClient(create_app(tmp_path)), after_last)
    assert D(after["asset_type"]["equity"]) < D(before["asset_type"]["equity"])


def every_view(w: World, path: Path) -> dict[str, Any]:
    """Every read endpoint of a portfolio, found in the API schema so that new ones are
    included, plus the reports computed on request."""
    app = create_app(path)
    client = TestClient(app)
    urls = [
        p.replace("{pid}", "p").replace("{seq}", "1")
        for p, operations in app.openapi()["paths"].items()
        if "{pid}" in p and "get" in operations
    ]
    assert len(urls) >= 10
    urls += [
        f"/api/portfolios/p/risk?as_of={PAST}",
        "/api/portfolios/p/risk?look_through=true",
        "/api/portfolios/p/performance?net_values=false",
        "/api/portfolios",
        "/api/compare?ids=p&details=true",
    ]
    out: dict[str, Any] = {}
    for url in urls:
        got = client.get(url)
        assert got.status_code < 500, (url, got.text)
        out[url] = (got.status_code, got.json())
    out["projection"] = client.post("/api/portfolios/p/projection", json=PROJECTION).json()
    optimised = client.post("/api/portfolios/p/optimise", json={"objective": "min_variance"})
    out["optimise"] = current(optimised.json()["trades"])
    out["counterfactual"] = run_counterfactual(
        w.engine, w.store, "p", Alternative("hold"), PAST - timedelta(days=30)
    )
    return out


def test_no_view_of_a_simulated_day_changes_with_a_price_correction(tmp_path: Path) -> None:
    w = portfolio(tmp_path, trend="0.2")
    before = every_view(w, tmp_path)
    correct(w)
    after = every_view(w, tmp_path)
    assert after.keys() == before.keys()
    assert [k for k in before if after[k] != before[k]] == []
