"""Shadow alternatives of a real depot (#367); expected values are hand-computed in comments."""

from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest

from foliosimlab.app import portfolio_admin as admin
from foliosimlab.app import shadows
from foliosimlab.app.scheduler import Scheduler
from foliosimlab.core.events import Buy, Fee, Sell, TaxPaid, TaxRefund
from foliosimlab.data.ports import InstrumentType as DataType
from foliosimlab.data.update import UpdateProgress
from foliosimlab.strategy.factory import make_strategy
from foliosimlab.strategy.inputs import check_shape
from test_opening import START, App, position

DAYS = [START, date(2021, 3, 2), date(2021, 3, 3)]
FUND_ISIN = "DE000SYNTH01"
WORLD = "IE00B4L5Y983"  # the instrument of the default benchmark ``msci-world``


@pytest.fixture
def app(tmp_path: Path) -> App:
    a = App(tmp_path)
    a.instrument("FND", FUND_ISIN, DataType.ETF)  # an equity fund: Teilfreistellung 30 %
    a.instrument(WORLD, WORLD, DataType.ETF)
    a.bars("FND", {d: "30" for d in DAYS})
    a.bars(WORLD, {d: "50" for d in DAYS})
    return a


def depot(app: App, **config: Any) -> str:
    # 100 fund shares bought for 10.00 in 2019: worth 3000.00 on the take-over day, gain 2000.00.
    pos = [position(FUND_ISIN, "100", "10", acquired="2019-01-01")]
    pid = app.create(opening_positions=pos, broker_profile="neobroker", **config)
    app.run(pid)
    return pid


def alternatives(app: App, pid: str, body: dict[str, Any] | None = None) -> Any:
    r = app.client.post(f"/api/portfolios/{pid}/alternatives", json=body or {})
    assert r.status_code == 201, r.text
    for s in r.json()["shadows"]:
        while (job := app.client.get(f"/api/jobs/{s['job']['job_id']}").json())[
            "state"
        ] == "running":
            pass
        assert job["state"] == "done", job
    return r.json()["shadows"]


def shadow(app: App, created: list[Any], key: str) -> str:
    return str(next(s["shadow_id"] for s in created if s["alternative"].startswith(key)))


def test_switch_pays_fifo_tax_and_fees_on_day_one(app: App) -> None:
    pid = depot(app)
    sid = shadow(app, alternatives(app, pid), "switch")
    events = [e for e in app.ledger.events(sid) if e.event_time.date() == START]
    sells = [e for e in events if isinstance(e, Sell)]
    assert [(s.instrument_id, s.quantity, s.price) for s in sells] == [("FND", D(100), D(30))]
    # Sale 3000.00, fee 1.00 (neobroker flat). Gain 3000 - 1000 (lot of 2019) - 1 = 1999.00;
    # Teilfreistellung 30 % (§ 20 Abs. 1 InvStG): 70 % = 1399.30 taxable; Sparer-Pauschbetrag
    # 801.00 (§ 20 Abs. 9 EStG, 2021): 598.30; KapESt 25 % = 149.575 -> 149.58 (§ 32d EStG);
    # Soli 5.5 % of it = 8.23 (§ 4 SolzG 1995).
    tax = sum((e.amount.amount for e in events if isinstance(e, TaxPaid)), D(0)) - sum(
        (e.amount.amount for e in events if isinstance(e, TaxRefund)), D(0)
    )
    assert tax == D("157.81")
    fees = [e.amount.amount for e in events if isinstance(e, Fee)]
    assert fees == [D("1.00"), D("1.00")]  # selling and buying
    buys = [e for e in events if isinstance(e, Buy)]
    # Cash 3000 - 1 - 157.81 = 2841.19; buy fee 1.00; (2841.19 - 1.00) / 50 = 56.8038 shares.
    assert [(b.instrument_id, b.quantity) for b in buys] == [(WORLD, D("56.8038"))]
    assert app.ledger.state(sid).positions() == {WORLD: D("56.8038")}
    perf = app.get(f"{sid}/performance")["valuations"][0]
    assert perf["value"] == "2840.19"  # 56.8038 * 50
    # Selling the ETF again: proceeds 2840.19 - fee 1.00 = 2839.19; the lot cost 2841.19 (buy fee
    # included), so there is a loss. The cost loss 1.00 and the sale fee 1.00 are each 70 % taxable
    # (Teilfreistellung): 0.70 * 25 % = 0.175 -> 0.18 KapESt and 0.01 Soli refunded each time of
    # the tax already paid in the year (§ 43a Abs. 3 EStG): 2839.19 + 2 * 0.19 = 2839.57.
    assert perf["net_liquidation_value"] == "2839.57"


def test_comparison_of_depot_keep_and_switch(app: App) -> None:
    pid = depot(app)
    alternatives(app, pid)
    r = app.client.get(f"/api/portfolios/{pid}/alternatives")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["takeover"] == START.isoformat() and out["as_of"] == DAYS[-1].isoformat()
    # The depot sold today: 3000.00 - 1.00 fee - 157.81 tax = 2841.19.
    assert out["depot"]["value"] == "3000.00"
    assert out["depot"]["net_liquidation_value"] == "2841.19"
    by_kind = {a["kind"]: a for a in out["alternatives"]}
    keep, switch = by_kind["keep"], by_kind["switch"]
    assert (keep["verdict"], keep["difference"], keep["basis"]) == ("equal", "0.00", "net")
    # 2839.57 (see above) - 2841.19: the two fees less the refund of 0.38 on the later loss; the
    # tax on the gain was paid in both cases.
    assert (switch["verdict"], switch["difference"]) == ("worse", "-1.62")
    assert D(switch["value"]) - D(out["depot"]["value"]) == D("-159.81")  # 1 + 1 + 157.81
    assert out["available"] == []
    assert [p["day"] for p in switch["series"]] == [d.isoformat() for d in DAYS]


def test_comparison_report_lists_the_shadows_with_identical_conditions(app: App) -> None:
    plan = {"id": "1", "instrument_id": "FND", "amount": "100", "day": 2, "start": "2021-03"}
    pid = depot(app, savings_plans=[plan])
    created = alternatives(app, pid)
    ids = [pid, *(s["shadow_id"] for s in created)]
    r = app.client.post("/api/comparison", json={"portfolio_ids": ids, "export": False})
    assert r.status_code == 200, r.text
    report = r.json()["report"]
    assert report["conditions"]["identical"] is True and report["conditions"]["differences"] == []
    assert len(report["agents"]) == 3
    # The switch pays the instalment into the world ETF.
    cfg = app.get(shadow(app, created, "switch"))["config"]
    assert [p["instrument_id"] for p in cfg["savings_plans"]] == [WORLD]
    assert cfg["strategy"]["kind"] == "switch"
    # A real difference of set-up is still reported.
    other = app.create(start_capital="1", instruments=["FND"])
    app.run(other)
    r = app.client.post("/api/comparison", json={"portfolio_ids": [pid, other]})
    assert r.json()["report"]["conditions"]["identical"] is False


def test_limit_duplicates_and_real_depot_only(app: App) -> None:
    pid = depot(app)
    alternatives(app, pid, {"alternatives": [{"kind": "keep"}]})
    again = app.client.post(
        f"/api/portfolios/{pid}/alternatives", json={"alternatives": [{"kind": "keep"}]}
    )
    assert (again.status_code, again.json()["detail"]) == (409, "alternatives.exists")
    alternatives(app, pid, {"alternatives": [{"kind": "switch"}]})
    other = app.client.post(
        f"/api/portfolios/{pid}/alternatives",
        json={"alternatives": [{"kind": "switch", "benchmark": "world-allworld-50-50"}]},
    )
    assert other.status_code == 422  # the second instrument of that benchmark has no prices
    sim = app.create(start_capital="100", instruments=["FND"], opening_positions=[])
    r = app.client.post(f"/api/portfolios/{sim}/alternatives", json={})
    assert (r.status_code, r.json()["detail"]) == (422, "alternatives.not_a_real_depot")
    shadow_id = app.client.get(f"/api/portfolios/{pid}/alternatives").json()["alternatives"][0]
    r = app.client.post(f"/api/portfolios/{shadow_id['shadow_id']}/alternatives", json={})
    assert r.json()["detail"] == "alternatives.not_a_real_depot"


def test_limit_of_four(app: App, monkeypatch: pytest.MonkeyPatch) -> None:
    assert shadows.LIMIT == 4
    monkeypatch.setattr(shadows, "LIMIT", 1)
    pid = depot(app)
    alternatives(app, pid, {"alternatives": [{"kind": "keep"}]})
    r = app.client.post(
        f"/api/portfolios/{pid}/alternatives", json={"alternatives": [{"kind": "switch"}]}
    )
    assert (r.status_code, r.json()["detail"]) == (409, "alternatives.limit")


def test_switch_strategy_spec_is_checked() -> None:
    check_shape({"kind": "switch", "weights": {"A": "1"}})
    with pytest.raises(ValueError, match="sum to 1"):
        make_strategy({"kind": "switch", "weights": {"A": "0.5"}})
    with pytest.raises(ValueError, match="unknown strategy parameter"):
        check_shape({"kind": "switch", "weights": {"A": "1"}, "target": "A"})


def test_missing_price_of_the_target_refuses_creation(tmp_path: Path) -> None:
    a = App(tmp_path)
    a.instrument("FND", FUND_ISIN, DataType.ETF)
    a.instrument(WORLD, WORLD, DataType.ETF)
    a.bars("FND", {d: "30" for d in DAYS})  # no prices of the world ETF
    pid = depot(a)
    r = a.client.post(f"/api/portfolios/{pid}/alternatives", json={})
    assert (r.status_code, r.json()["detail"]) == (422, f"alternatives.prices_missing:{WORLD}")
    assert a.client.get(f"/api/portfolios/{pid}/alternatives").json()["alternatives"] == []


def test_shadows_are_hidden_advance_in_the_daily_run_and_go_with_the_depot(app: App) -> None:
    pid = depot(app)
    sids = [s["shadow_id"] for s in alternatives(app, pid)]
    engine = app.app.state.engine
    assert [p["portfolio_id"] for p in app.client.get("/api/portfolios").json()] == [pid]
    assert admin.active_ids(engine) == [pid]
    assert set(admin.active_ids(engine, shadows=True)) == {pid, *sids}
    assert app.get(sids[0])["shadow_of"] == pid
    app.bars("FND", {date(2021, 3, 4): "30"})
    app.bars(WORLD, {date(2021, 3, 4): "51"})
    detail: dict[str, Any] = {"portfolios": []}
    Scheduler(engine, app.store.data_dir, lambda: (_ for _ in ()).throw(RuntimeError()),
              UpdateProgress())._advance_all(detail)  # fmt: skip
    assert {p["portfolio_id"]: p["last_day"] for p in detail["portfolios"]} == {
        i: "2021-03-04" for i in (pid, *sids)
    }
    r = app.client.delete(f"/api/portfolios/{pid}")
    assert r.status_code == 200
    assert admin.active_ids(engine, shadows=True) == []


def test_a_simulation_has_no_alternatives_to_show(app: App) -> None:
    sim = app.create(start_capital="100", instruments=["FND"])
    out = app.client.get(f"/api/portfolios/{sim}/alternatives").json()
    assert out["alternatives"] == [] and out["available"] == [] and out["depot"] is None
