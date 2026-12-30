"""Shadow alternatives of a real depot (#367); expected values are hand-computed in comments."""

from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest

from foliosimlab.app import portfolio_admin as admin
from foliosimlab.app import shadows
from foliosimlab.app.scheduler import Scheduler
from foliosimlab.core.events import Buy, Deposit, Fee, Sell, TaxPaid, TaxRefund, Withdrawal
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
    assert out["available"] == ["rebalance"]  # a hybrid needs a stock in the depot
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


# -- rebalance and hybrid shadows (#382) -----------------------------------------------------
BOND_ISIN = "DE000SYNTH02"
STOCK_ISIN = "DE000SYNTH03"
FIFTY = "world-allworld-50-50"  # a second benchmark: another key, so not a duplicate


def two_funds(tmp_path: Path, later: str = "100") -> tuple[App, str]:
    """100 FND (cost 10, 2019) and 100 BND (cost 20): 3000 + 2000 at the take-over, weights
    0.6 / 0.4. From the second day FND closes at ``later``; default 100: 10000 + 2000, FND
    weight 0.8333."""
    a = App(tmp_path)
    a.instrument("FND", FUND_ISIN, DataType.ETF)
    a.instrument("BND", BOND_ISIN, DataType.ETF)
    a.instrument(WORLD, WORLD, DataType.ETF)
    a.bars("FND", {DAYS[0]: "30", DAYS[1]: later, DAYS[2]: later})
    a.bars("BND", {d: "20" for d in DAYS})
    a.bars(WORLD, {d: "50" for d in DAYS})
    pos = [position(FUND_ISIN, "100", "10", acquired="2019-01-01"),
           position(BOND_ISIN, "100", "20", acquired="2019-01-01")]  # fmt: skip
    pid = a.create(opening_positions=pos, broker_profile="neobroker")
    a.run(pid)
    return a, pid


def test_rebalance_shadow_sells_the_excess_and_pays_fee_and_tax(tmp_path: Path) -> None:
    a, pid = two_funds(tmp_path)
    created = alternatives(a, pid, {"alternatives": [{"kind": "rebalance"}]})
    sid = shadow(a, created, "rebalance")
    cfg = a.get(sid)["config"]["strategy"]
    assert cfg["kind"] == "rebalance" and cfg["weights"] == {"BND": "0.400000", "FND": "0.600000"}
    day2 = [e for e in a.ledger.events(sid) if e.event_time.date() == DAYS[1]]
    sells = [e for e in day2 if isinstance(e, Sell)]
    # Weights 10000/12000 = 0.8333 vs 0.6: off by more than the band 0.05. Target 0.6 * 12000 =
    # 7200, excess 2800 = 28 shares at 100.
    assert [(s.instrument_id, s.quantity, s.price) for s in sells] == [("FND", D(28), D(100))]
    # Sale 2800.00, fee 1.00 (neobroker flat). Gain 2800 - 28 * 10 - 1 = 2519.00; Teilfreistellung
    # 30 % (§ 20 Abs. 1 InvStG): 70 % = 1763.30; Sparer-Pauschbetrag 801.00 (§ 20 Abs. 9 EStG,
    # 2021): 962.30; KapESt 25 % = 240.575 -> 240.58 (§ 32d EStG); Soli 5.5 % of it = 13.23
    # (§ 4 SolzG 1995).
    # (Booked as 240.75 + 13.24 on the gain before the fee, less 0.17 + 0.01 refunded for the fee.)
    tax = sum((e.amount.amount for e in day2 if isinstance(e, TaxPaid)), D(0)) - sum(
        (e.amount.amount for e in day2 if isinstance(e, TaxRefund)), D(0)
    )
    assert tax == D("253.81")
    assert [e.amount.amount for e in day2 if isinstance(e, Fee)] == [D("1.00"), D("1.00")]
    buys = [e for e in day2 if isinstance(e, Buy)]
    # Cash 2800 - 1 - 253.81 = 2545.19; buy fee 1.00; (2545.19 - 1.00) / 20 = 127.2095 shares.
    assert [(b.instrument_id, b.quantity) for b in buys] == [("BND", D("127.2095"))]
    assert a.ledger.state(sid).positions() == {"FND": D(72), "BND": D("227.2095")}
    out = a.client.get(f"/api/portfolios/{pid}/alternatives").json()
    assert out["alternatives"][0]["kind"] == "rebalance" and "rebalance" not in out["available"]


def test_rebalance_within_the_band_sells_nothing(tmp_path: Path) -> None:
    a, pid = two_funds(tmp_path, later="31")  # 3100 / 5100 = 0.608: within 0.05 of 0.6
    sid = shadow(a, alternatives(a, pid, {"alternatives": [{"kind": "rebalance"}]}), "rebalance")
    assert not [e for e in a.ledger.events(sid) if isinstance(e, Sell)]


def test_rebalance_with_entered_weights_and_invalid_ones(tmp_path: Path) -> None:
    a, pid = two_funds(tmp_path)
    for weights, key in (({"FND": "0.7", "BND": "0.2"}, "alternatives.weights_invalid"),
                         ({"XXX": "1"}, "alternatives.weights_unknown:XXX")):  # fmt: skip
        r = a.client.post(
            f"/api/portfolios/{pid}/alternatives",
            json={"alternatives": [{"kind": "rebalance", "weights": weights}]},
        )
        assert (r.status_code, r.json()["detail"]) == (422, key)
    created = alternatives(a, pid, {"alternatives": [
        {"kind": "rebalance", "weights": {"FND": "0.5", "BND": "0.5"}}]})  # fmt: skip
    cfg = a.get(shadow(a, created, "rebalance"))["config"]["strategy"]
    assert cfg["weights"] == {"BND": "0.5", "FND": "0.5"}


def test_hybrid_shadow_has_the_same_cashflows_and_is_labelled(tmp_path: Path) -> None:
    a = App(tmp_path)
    a.instrument("STK", STOCK_ISIN, DataType.EQUITY)
    a.instrument(WORLD, WORLD, DataType.ETF)
    a.bars("STK", {d: "10" for d in DAYS})
    a.bars(WORLD, {d: "50" for d in DAYS})
    plan = {"id": "1", "instrument_id": "STK", "amount": "100", "day": 2, "start": "2021-03"}
    pos = [position(STOCK_ISIN, "10", "5", acquired="2019-01-01")]
    pid = a.create(opening_positions=pos, savings_plans=[plan], broker_profile="neobroker")
    # Instalments booked at the close (#381): an expected one is no cashflow the shadow could copy.
    a.client.patch(f"/api/portfolios/{pid}", json={"auto_confirm_savings": True})
    a.run(pid)
    created = alternatives(a, pid, {"alternatives": [{"kind": "hybrid"}, {"kind": "keep"}]})
    sid = shadow(a, created, "hybrid")
    cfg = a.get(sid)["config"]
    assert cfg["strategy"]["kind"] == "hybrid"
    assert (cfg["strategy"]["core"], cfg["strategy"]["universe"]) == (WORLD, ["STK"])
    assert cfg["savings_plans"] == a.get(pid)["config"]["savings_plans"]  # not redirected
    # The same instalment is paid in on the depot and on the hybrid shadow.
    from foliosimlab.core.events import Deposit

    def deposits(p: str) -> list[tuple[Any, D]]:
        return [(e.event_time.date(), e.amount.amount) for e in a.ledger.events(p)
                if isinstance(e, Deposit)]  # fmt: skip

    assert deposits(sid) == deposits(pid) != []
    report = a.client.post(
        "/api/comparison", json={"portfolio_ids": [pid, sid], "export": False}
    ).json()["report"]
    assert report["conditions"]["identical"] is True
    out = a.client.get(f"/api/portfolios/{pid}/alternatives").json()
    by_kind = {x["kind"]: x for x in out["alternatives"]}
    # Strategy shadows were chosen after the days since the take-over: in-sample until today.
    assert by_kind["hybrid"]["in_sample_until"] is not None
    assert by_kind["keep"]["in_sample_until"] is None


def test_hybrid_needs_a_stock(app: App) -> None:
    pid = depot(app)
    r = app.client.post(
        f"/api/portfolios/{pid}/alternatives", json={"alternatives": [{"kind": "hybrid"}]}
    )
    assert (r.status_code, r.json()["detail"]) == (422, "alternatives.hybrid_no_stocks")
    assert app.client.get(f"/api/portfolios/{pid}/alternatives").json()["alternatives"] == []


def test_four_alternatives_fit_and_no_fifth(tmp_path: Path) -> None:
    a = App(tmp_path)
    a.instrument("STK", STOCK_ISIN, DataType.EQUITY)
    a.instrument(WORLD, WORLD, DataType.ETF)
    a.bars("STK", {d: "10" for d in DAYS})
    a.bars(WORLD, {d: "50" for d in DAYS})
    pid = a.create(opening_positions=[position(STOCK_ISIN, "10", "5", acquired="2019-01-01")],
                   broker_profile="neobroker")  # fmt: skip
    a.run(pid)
    both = {"alternatives": [{"kind": k} for k in ("keep", "switch", "rebalance", "hybrid")]}
    assert len(alternatives(a, pid, both)) == 4
    assert a.client.get(f"/api/portfolios/{pid}/alternatives").json()["available"] == []
    r = a.client.post(
        f"/api/portfolios/{pid}/alternatives",
        json={"alternatives": [{"kind": "hybrid", "benchmark": FIFTY}]},
    )
    assert (r.status_code, r.json()["detail"]) == (409, "alternatives.limit")


def test_rebalance_strategy_spec_is_checked() -> None:
    check_shape({"kind": "rebalance", "weights": {"A": "0.5", "B": "0.5"}, "band": "0.1"})
    with pytest.raises(ValueError, match="sum to 1"):
        make_strategy({"kind": "rebalance", "weights": {"A": "0.5"}})
    with pytest.raises(ValueError, match="band"):
        make_strategy({"kind": "rebalance", "weights": {"A": "1"}, "band": "0"})


def weekly_text(a: App) -> str:
    from foliosimlab.app import notifications as n

    return str(n.preview(a.app.state.engine, a.store.data_dir, "weekly")["text"])


def test_weekly_digest_line_only_with_shadows_best_and_worst(tmp_path: Path) -> None:
    a, pid = two_funds(tmp_path)
    assert "Alternativen" not in weekly_text(a)
    alternatives(a, pid, {"alternatives": [{"kind": "keep"}, {"kind": "rebalance"}]})
    out = a.client.get(f"/api/portfolios/{pid}/alternatives").json()
    diff = {x["kind"]: D(x["difference"]) for x in out["alternatives"]}
    assert diff["keep"] == D("0.00") and diff["rebalance"] != 0  # keep = the depot's own path
    text = weekly_text(a)
    line = next(x for x in text.splitlines() if x.startswith("Dein Depot vs. Alternativen"))
    best, worst = sorted(diff, key=lambda k: diff[k], reverse=True)

    def eur(v: D) -> str:
        return f"{v:+,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") + " €"

    names = {"keep": "Depot unverändert", "rebalance": "Rebalancing"}
    assert line == (
        "Dein Depot vs. Alternativen seit 01.03.2021 (nach Steuern bei Verkauf): "
        f"beste {names[best]} {eur(diff[best])}, schlechteste {names[worst]} {eur(diff[worst])}"
    )


def test_weekly_digest_line_of_a_single_and_a_pending_alternative(tmp_path: Path) -> None:
    from foliosimlab.api.alternatives import digest_line
    from foliosimlab.app.notifications import render_weekly
    from foliosimlab.perf.depot_summary import AlternativeDiff, DepotSummary, VsAlternatives

    one = VsAlternatives(date(2021, 3, 1), date(2021, 3, 3), AlternativeDiff("keep", D("-5")),
                         AlternativeDiff("keep", D("-5")))  # fmt: skip
    s = DepotSummary("p", "Depot", date(2021, 3, 3), None, D("100"), vs_alternatives=one)
    assert "nach Steuern bei Verkauf): Depot unverändert -5,00 €" in render_weekly(s, "de")
    assert "Your depot vs. alternatives since 2021-03-01 (after tax if sold): keep the depot " \
        "-€5.00" in render_weekly(s, "en")  # fmt: skip
    s.vs_alternatives = VsAlternatives(date(2021, 3, 1), date(2021, 3, 1))
    assert "Dein Depot vs. Alternativen: noch nicht verfügbar" in render_weekly(s, "de")
    a, pid = two_funds(tmp_path)
    assert digest_line(a.app.state.engine, a.store.data_dir, pid) is None  # no shadows


# -- real deposits and withdrawals reach the alternatives (#392) ---------------------------


def book(app: App, pid: str, **body: Any) -> dict[str, Any]:
    r = app.client.post(f"/api/portfolios/{pid}/real-bookings", json=body)
    assert r.status_code == 201, r.text
    return dict(r.json())


def totals(app: App, sid: str) -> dict[str, D]:
    return {v["day"]: D(v["value"]) for v in app.get(f"{sid}/performance")["valuations"]}


def flows(app: App, sid: str) -> list[tuple[str, str, D]]:
    return [
        (e.event_time.date().isoformat(), type(e).__name__, e.amount.amount)
        for e in app.ledger.events(sid)
        if isinstance(e, Deposit | Withdrawal)
    ]


def test_backdated_deposit_reaches_every_shadow_and_its_reversal_removes_it(app: App) -> None:
    pid = depot(app)
    created = alternatives(app, pid, {"alternatives": [{"kind": "keep"}, {"kind": "switch"}]})
    keep, switch = shadow(app, created, "keep"), shadow(app, created, "switch")
    before = {s: totals(app, s) for s in (keep, switch)}
    assert before[switch][DAYS[-1].isoformat()] == D("2840.19")  # 56.8038 * 50, see above

    done = book(app, pid, kind="deposit", day=DAYS[1].isoformat(), amount="1000.00")
    # Same cashflow on the same day in every shadow, nothing else copied.
    for s in (keep, switch):
        assert flows(app, s) == [(DAYS[1].isoformat(), "Deposit", D("1000.00"))]
        assert not [
            e
            for e in app.ledger.events(s)
            if isinstance(e, Buy | Sell) and e.event_time.date() == DAYS[1] and s == keep
        ]  # keep never trades
    after = {s: totals(app, s) for s in (keep, switch)}
    # Keep: the depot's rules buy nothing; the 1000.00 stay as cash: 3000.00 + 1000.00.
    assert after[keep][DAYS[0].isoformat()] == before[keep][DAYS[0].isoformat()]
    assert after[keep][DAYS[-1].isoformat()] == D("4000.00")
    # Switch: the deposit is invested in the world ETF by its rules on that day: fee 1.00, then
    # (1000.00 - 1.00) / 50 = 19.98 units; value 2840.19 + 19.98 * 50 = 3839.19 = previous
    # value + deposit - fee.
    assert after[switch][DAYS[0].isoformat()] == before[switch][DAYS[0].isoformat()]
    assert after[switch][DAYS[-1].isoformat()] == D("3839.19")
    assert app.ledger.state(switch).positions() == {WORLD: D("76.7838")}

    # The comparison follows: the depot has the same deposit (3000 + 1000).
    out = app.client.get(f"/api/portfolios/{pid}/alternatives").json()
    assert out["depot"]["value"] == "4000.00"
    by_kind = {a["kind"]: a for a in out["alternatives"]}
    assert by_kind["keep"]["value"] == "4000.00"
    assert D(by_kind["switch"]["value"]) == D("3839.19")

    # Reversing the deposit removes it everywhere and restores the earlier values.
    r = app.client.post(
        f"/api/portfolios/{pid}/real-bookings/{done['sequences'][0]}/reverse", json={}
    )
    assert r.status_code == 201, r.text
    for s in (keep, switch):
        assert flows(app, s) == []
        assert totals(app, s) == before[s]
    assert app.ledger.state(switch).positions() == {WORLD: D("56.8038")}


def test_real_trades_dividends_and_fees_are_not_copied(app: App) -> None:
    pid = depot(app)
    created = alternatives(app, pid, {"alternatives": [{"kind": "keep"}, {"kind": "switch"}]})
    keep, switch = shadow(app, created, "keep"), shadow(app, created, "switch")
    before = {s: totals(app, s) for s in (keep, switch)}
    n = {s: len(app.ledger.events(s)) for s in (keep, switch)}
    book(app, pid, kind="sell", day=DAYS[1].isoformat(), instrument_id="FND", quantity="10",
         price="30.00", fee="1.00")  # fmt: skip
    book(app, pid, kind="fee", day=DAYS[1].isoformat(), amount="2.00")
    book(app, pid, kind="buy", day=DAYS[2].isoformat(), instrument_id="FND", quantity="5",
         price="30.00", fee="1.00")  # fmt: skip
    # The cash the sale brought into the depot is no external money: no cashflow anywhere.
    for s in (keep, switch):
        assert flows(app, s) == []
        assert len(app.ledger.events(s)) == n[s]
        assert totals(app, s) == before[s]


def test_withdrawal_reaches_the_shadows_through_their_own_sales(app: App) -> None:
    pid = depot(app)
    created = alternatives(app, pid, {"alternatives": [{"kind": "keep"}]})
    keep = shadow(app, created, "keep")
    # The depot sold 10 units (real sale: a trade, never copied) and pays 100.00 out of the cash.
    book(app, pid, kind="sell", day=DAYS[1].isoformat(), instrument_id="FND", quantity="10",
         price="30.00", fee="1.00")  # fmt: skip
    book(app, pid, kind="withdrawal", day=DAYS[2].isoformat(), amount="100.00")
    # The keep shadow has no cash: it sells units of its own to pay the 100.00 (its sale rules).
    assert flows(app, keep) == [(DAYS[2].isoformat(), "Withdrawal", D("100.00"))]
    assert len([e for e in app.ledger.events(keep) if isinstance(e, Sell)]) == 1
    # 3000.00 - 100.00 withdrawn - 1.00 fee of the sale (the sale gain lies within the
    # allowance of the shadow: no tax); the fee is the only cost.
    assert totals(app, keep)[DAYS[-1].isoformat()] == D("2899.00")


def test_deposit_on_the_last_day_is_part_of_that_day(app: App) -> None:
    pid = depot(app)
    created = alternatives(app, pid, {"alternatives": [{"kind": "keep"}]})
    keep = shadow(app, created, "keep")
    # A flow on the last day of the shadow: replayed, that day carries it.
    book(app, pid, kind="deposit", day=DAYS[2].isoformat(), amount="500.00")
    assert flows(app, keep) == [(DAYS[2].isoformat(), "Deposit", D("500.00"))]
    assert totals(app, keep)[DAYS[2].isoformat()] == D("3500.00")
