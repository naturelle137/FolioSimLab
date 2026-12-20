"""A split on a day without a bar for the instrument (#270); expected values are hand-computed.

100 CCC and 7 BBB taken over on 2021-03-01 with 500 EUR cash. CCC closes at 30 before the split,
BBB always at 10: 100 * 30 + 7 * 10 + 500 = 3570 whatever the split does to the share count.
"""

from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from foliosimlab.core.events import Buy, Split, TransferIn
from foliosimlab.data.ports import CorporateActionKind
from foliosimlab.decisions.records import DecisionRecord, list_decisions
from foliosimlab.research.comparison import render_markdown
from foliosimlab.sim.counterfactual import Alternative, run_counterfactual
from foliosimlab.sim.engine import SPLIT_TOTALS_KEY, Simulator
from test_opening import START, App, position

MAR = [date(2021, 3, n) for n in range(1, 6)]
HISTORY = [START - timedelta(days=n) for n in range(90, 0, -1)]


@pytest.fixture
def app(tmp_path: Path) -> App:
    a = App(tmp_path)
    a.instrument("BBB", "DE000SYNTH02")
    a.instrument("CCC", "DE000SYNTH04")
    a.bars("BBB", {d: "10" for d in MAR})
    return a


def depot(app: App, ccc: dict[date, str], ex: date, ratio: str, **kw: Any) -> str:
    app.bars("CCC", ccc)
    app.action("CCC", ex, CorporateActionKind.SPLIT, ratio)
    held = position("DE000SYNTH04", **kw)
    return app.create(start_capital="500", opening_positions=[held, position("DE000SYNTH02", "7")])


def values(app: App, pid: str, key: str = "value") -> dict[str, str]:
    return {v["day"][-5:]: v[key] for v in app.get(f"{pid}/performance")["valuations"]}


def assert_replays(app: App, pid: str) -> None:
    out = run_counterfactual(app.app.state.engine, app.store, pid, Alternative("replay"), MAR[-1])
    assert out["actual"] == out["counterfactual"]
    assert out["diverging_decisions"] == []
    assert app.ledger.rebuild(pid).to_dict() == app.ledger.state(pid).to_dict()


@pytest.mark.parametrize(
    "ccc,ex,ratio,quantity",
    [
        pytest.param({MAR[0]: "30", MAR[2]: "15"}, MAR[1], "2", "200", id="closed-ex-date"),
        pytest.param({MAR[0]: "30", MAR[2]: "60"}, MAR[1], "0.5", "50", id="reverse"),
        pytest.param({MAR[0]: "30", MAR[3]: "15"}, MAR[1], "2", "200", id="two-closed-days"),
        pytest.param({MAR[0]: "30", MAR[1]: "15"}, MAR[1], "2", "200", id="bar-on-ex-date"),
        pytest.param(
            {date(2021, 2, 26): "30", MAR[2]: "15"},
            MAR[0],
            "2",
            "200",
            id="ex-date-is-start-without-bar",
        ),  # fmt: skip
        pytest.param(
            {date(2021, 2, 26): "30", MAR[0]: "15"},
            MAR[0],
            "2",
            "200",
            id="ex-date-is-start-with-bar",
        ),  # fmt: skip
        pytest.param(
            {date(2021, 2, 26): "30", MAR[0]: "10"}, MAR[0], "3", "300", id="three-for-one"
        ),  # fmt: skip
    ],
)
def test_split_never_changes_the_value(
    app: App, ccc: dict[date, str], ex: date, ratio: str, quantity: str
) -> None:
    pid = depot(app, ccc, ex, ratio)
    app.run(pid)
    assert values(app, pid) == {d.isoformat()[-5:]: "3570.00" for d in MAR}
    # The liquidation of the same value costs the same on every day, closed or not.
    assert len(set(values(app, pid, "net_liquidation_value").values())) == 1
    opening = next(e for e in app.ledger.events(pid) if isinstance(e, TransferIn))
    assert (opening.quantity, opening.value.amount) == (D(100), D("3000.00"))
    held = {h["instrument_id"]: h for h in app.get(f"{pid}/holdings")}["CCC"]
    assert (D(held["quantity"]), held["value"]) == (D(quantity), "3000.00")
    assert_replays(app, pid)


@pytest.mark.parametrize("manual", [True, False])
def test_split_on_the_start_date_of_a_position_not_tradable(app: App, manual: bool) -> None:
    extra = {"tradable": False, **({"manual_price": "30"} if manual else {})}
    pid = depot(app, {date(2021, 2, 26): "30"}, MAR[0], "2", **extra)
    app.run(pid)
    assert set(values(app, pid).values()) == {"3570.00"}
    assert_replays(app, pid)


def test_holdings_and_optimiser_agree_on_the_closed_day(app: App) -> None:
    app.bars("BBB", {d: "10" for d in HISTORY})
    pid = depot(app, {**{d: "30" for d in HISTORY}, MAR[0]: "30"}, MAR[1], "2")
    app.run(pid, MAR[1])
    assert values(app, pid)["03-02"] == "3570.00"
    held = {h["instrument_id"]: h["value"] for h in app.get(f"{pid}/holdings")}
    assert held == {"BBB": "70.00", "CCC": "3000.00"}
    risk = app.get(f"{pid}/risk")
    assert risk["as_of"] == MAR[1].isoformat()
    r = app.client.post(f"/api/portfolios/{pid}/optimise", json={"objective": "min_variance"})
    assert r.status_code == 200, r.text
    assert r.json()["trades"]["invested_value"] == "3070.00"


def test_split_known_after_the_closed_day(app: App) -> None:
    app.bars("CCC", {MAR[0]: "30"})
    pid = app.create(
        start_capital="500",
        opening_positions=[position("DE000SYNTH04"), position("DE000SYNTH02", "7")],
    )
    app.run(pid, MAR[1])  # CCC has no bar on 2 March and the split is not known yet
    before = values(app, pid, "net_liquidation_value")
    app.action("CCC", MAR[1], CorporateActionKind.SPLIT, "2")
    app.bars("CCC", {MAR[2]: "15"})
    app.run(pid)
    split = next(e for e in app.ledger.events(pid) if isinstance(e, Split))
    assert split.event_time.date() == MAR[2]
    # 2 March still has 100 shares: its close of 30 must not be halved afterwards.
    assert set(values(app, pid).values()) == {"3570.00"}
    assert values(app, pid, "net_liquidation_value")["03-02"] == before["03-02"]
    assert_replays(app, pid)


# Stored days of v1.2.0 and older (#273): the quantity counted the split, the close did not.
# 500 EUR cash, 7 BBB = 70 EUR: 6570.00 stored is 200 CCC * 30 + 570, correct is 3570.00.
FLAG = "performance.split_closed_day_value"


def store_value(app: App, pid: str, day: date, total: str) -> None:
    """Overwrite a snapshot with what an earlier version stored (500 EUR of it is cash)."""
    cents = int(D(total) * 100)
    with app.app.state.engine.begin() as c:
        c.execute(
            text(
                "UPDATE valuation_snapshot SET total_cents=:t, positions_cents=:t - cash_cents "
                "WHERE portfolio_id=:p AND day=:d"
            ),
            {"t": cents, "p": pid, "d": day.isoformat()},
        )


def marked(app: App, pid: str) -> dict[str, list[str]]:
    return {
        v["day"][-5:]: [i["instrument_id"] for i in v["split_closed_day_instruments"]]
        for v in app.get(f"{pid}/performance")["valuations"]
        if FLAG in v["flags"]
    }


@pytest.mark.parametrize(
    "ccc,ex,ratio,wrong,days",
    [
        pytest.param(
            {MAR[0]: "30", MAR[2]: "15"}, MAR[1], "2", "6570.00", [MAR[1]], id="closed-ex-date"
        ),
        pytest.param(
            {MAR[0]: "30", MAR[2]: "60"}, MAR[1], "0.5", "2070.00", [MAR[1]], id="reverse"
        ),
        pytest.param(
            {MAR[0]: "30", MAR[3]: "15"}, MAR[1], "2", "6570.00", MAR[1:3], id="two-closed-days"
        ),
        pytest.param(
            {date(2021, 2, 26): "30", MAR[2]: "15"},
            MAR[0],
            "2",
            "6570.00",
            MAR[:2],
            id="ex-date-is-start",
        ),
    ],
)
def test_stored_wrong_value_is_marked(
    app: App, ccc: dict[date, str], ex: date, ratio: str, wrong: str, days: list[date]
) -> None:
    pid = depot(app, ccc, ex, ratio)
    app.run(pid)
    assert marked(app, pid) == {}  # this version stored 3570.00
    fresh = values(app, pid, "net_liquidation_value")
    for d in days:
        store_value(app, pid, d, wrong)
    events = app.ledger.events(pid)
    assert marked(app, pid) == {d.isoformat()[-5:]: ["CCC"] for d in days}
    # Reading changes nothing: the stored value stays, the ledger too.
    assert values(app, pid)[days[0].isoformat()[-5:]] == wrong
    assert app.ledger.events(pid) == events
    # The net liquidation value starts from the correct positions value (#279).
    assert values(app, pid, "net_liquidation_value") == fresh


def test_marked_day_names_the_instrument(app: App) -> None:
    pid = depot(app, {MAR[0]: "30", MAR[2]: "15"}, MAR[1], "2")
    app.run(pid)
    store_value(app, pid, MAR[1], "6570.00")
    day = app.get(f"{pid}/performance")["valuations"][1]
    assert day["split_closed_day_instruments"] == [
        {"instrument_id": "CCC", "name": "Synthetic CCC"}
    ]


def test_overview_and_page_requests_keep_the_marked_days(app: App) -> None:
    """The requests the UI sends instead of the full performance answer (#284)."""
    pid = depot(app, {MAR[0]: "30", MAR[2]: "15"}, MAR[1], "2")
    app.run(pid)
    store_value(app, pid, MAR[1], "6570.00")
    full = app.get(f"{pid}/performance")["valuations"]
    expected = [v for v in full if FLAG in v["flags"]]
    compare = app.client.get(f"/api/compare?ids={pid}&details=true").json()["portfolios"][0]
    wrong = compare["split_closed_day_valuations"]
    assert [(v["day"], v["split_closed_day_instruments"]) for v in wrong] == [
        (v["day"], v["split_closed_day_instruments"]) for v in expected
    ]
    assert all(v["flags"] == [FLAG] for v in wrong)
    page = app.get(f"{pid}/performance?net_values=false")["valuations"]
    assert page == [{k: x for k, x in v.items() if k != "net_liquidation_value"} for v in full]


def test_value_matching_neither_is_not_marked(app: App) -> None:
    """Market data changed since the day was stored."""
    pid = depot(app, {MAR[0]: "30", MAR[2]: "15"}, MAR[1], "2")
    app.run(pid)
    store_value(app, pid, MAR[1], "6570.01")
    assert marked(app, pid) == {}


def test_split_with_a_bar_on_the_ex_date_is_never_marked(app: App) -> None:
    pid = depot(app, {MAR[0]: "30", MAR[1]: "15"}, MAR[1], "2")
    app.run(pid)
    store_value(app, pid, MAR[1], "6570.00")
    assert marked(app, pid) == {}


def test_stored_split_booked_late(app: App) -> None:
    app.bars("CCC", {MAR[0]: "30"})
    pid = app.create(
        start_capital="500",
        opening_positions=[position("DE000SYNTH04"), position("DE000SYNTH02", "7")],
    )
    app.run(pid, MAR[1])  # the split is not known yet
    app.action("CCC", MAR[1], CorporateActionKind.SPLIT, "2")
    app.run(pid)  # booked on 3 March, which has no CCC bar either
    # 2 March counts 100 shares, so a close of 30 is right whatever is stored.
    store_value(app, pid, MAR[1], "6570.00")
    store_value(app, pid, MAR[2], "6570.00")
    assert marked(app, pid) == {"03-03": ["CCC"]}


def test_position_not_tradable_was_always_adjusted(app: App) -> None:
    pid = depot(app, {MAR[0]: "30", MAR[2]: "15"}, MAR[1], "2", tradable=False)
    app.run(pid)
    assert marked(app, pid) == {}
    store_value(app, pid, MAR[1], "6570.00")
    assert marked(app, pid) == {}


def test_affected_position_next_to_one_not_tradable(app: App) -> None:
    app.bars("CCC", {MAR[0]: "30", MAR[2]: "15"})
    app.action("CCC", MAR[1], CorporateActionKind.SPLIT, "2")
    other = position("DE000SYNTH02", "7", tradable=False, manual_price="10")
    pid = app.create(start_capital="500", opening_positions=[position("DE000SYNTH04"), other])
    app.run(pid)
    store_value(app, pid, MAR[1], "6570.00")
    assert marked(app, pid) == {"03-02": ["CCC"]}


# The stored values and the drawdown rule (#275). Constant prices after the split: a portfolio
# that never lost anything. 200 CCC * 15 + 7 BBB * 10 + 500 cash = 3570; v1.2.0 stored 6570 for
# 2 March, a drawdown of 1 - 3770/6570 = 42.6 % after the instalment of the 4th.
END = date(2021, 6, 28)
SPRING = [d for n in range(120) if (d := MAR[0] + timedelta(days=n)) <= END and d.weekday() < 5]
LEVELS = {"observe": "0.1", "review": "0.2", "act": "0.3"}


def guarded(
    app: App,
    ccc: dict[date, str] | None = None,
    ratio: str = "2",
    drawdown: dict[str, str] = LEVELS,
    savings_day: int = 4,
    bbb: dict[date, str] | None = None,
) -> str:
    """A depot under a drawdown rule, simulated up to nothing yet."""
    after = str(D("30") / D(ratio))
    closes = ccc or {d: "30" if d == MAR[0] else after for d in SPRING if d != MAR[1]}
    app.bars("BBB", {**{d: "10" for d in SPRING}, **(bbb or {})})
    strategy = {
        "kind": "target_weights",
        "weights": {"BBB": "0.5", "CCC": "0.5"},
        "crisis": {"portfolio_drawdown": drawdown},
    }
    app.bars("CCC", closes)
    app.action("CCC", MAR[1], CorporateActionKind.SPLIT, ratio)
    pid = app.create(
        start_capital="500",
        savings_amount="200",
        savings_day=savings_day,
        strategy=strategy,
        opening_positions=[position("DE000SYNTH04"), position("DE000SYNTH02", "7")],
    )
    with app.app.state.engine.begin() as c:  # no fees: 3570.00 to the cent, as in the issue
        c.execute(
            text(
                "UPDATE sim_portfolio SET config=json_set(config, '$.fee_profile.flat', '0') "
                "WHERE portfolio_id=:p"
            ),
            {"p": pid},
        )
    return pid


def simulator(app: App) -> Simulator:
    return Simulator(app.ledger, app.store, app.app.state.engine)


def as_before_the_fix(app: App, pid: str) -> None:
    """Forget the cutover: the next run finds a portfolio simulated by an earlier version."""
    with app.app.state.engine.begin() as c:
        c.execute(
            text("UPDATE sim_portfolio SET config=json_remove(config, :k) WHERE portfolio_id=:p"),
            {"k": f"$.{SPLIT_TOTALS_KEY}", "p": pid},
        )


def crisis(app: App, pid: str) -> list[DecisionRecord]:
    return [r for r in list_decisions(app.app.state.engine, pid) if r.kind == "crisis"]


def trail(app: App, pid: str) -> list[tuple[Any, ...]]:
    return [
        (r.day, r.ordinal, r.kind, r.outcome, r.reason_key, r.payload.get("instrument_id"),
         r.payload.get("value"), r.payload.get("level"))
        for r in list_decisions(app.app.state.engine, pid)
    ]  # fmt: skip


def rows(app: App, pid: str, until: date) -> list[Any]:
    with app.app.state.engine.connect() as c:
        return list(
            c.execute(
                text("SELECT * FROM valuation_snapshot WHERE portfolio_id=:p AND day<=:d"),
                {"p": pid, "d": until.isoformat()},
            ).all()
        )


def bought_after(app: App, pid: str, day: date) -> list[date]:
    return [
        e.event_time.date()
        for e in app.ledger.events(pid)
        if isinstance(e, Buy) and e.event_time.date() > day
    ]


@pytest.mark.parametrize(
    "case,wrong,days",
    [
        pytest.param({}, "6570.00", [MAR[1]], id="closed-ex-date"),
        pytest.param(
            {"ccc": {d: "30" if d == MAR[0] else "15" for d in SPRING if d not in MAR[1:3]}},
            "6570.00",
            MAR[1:3],
            id="two-closed-days",
        ),
        # A reverse split stores too little; with the instalment of that day the index loses 3.7 %.
        pytest.param(
            {"ratio": "0.5", "drawdown": {"observe": "0.03"}, "savings_day": 2},
            "2270.00",
            [MAR[1]],
            id="reverse",
        ),
    ],
)
def test_stored_wrong_value_starts_no_crisis(
    app: App, case: dict[str, Any], wrong: str, days: list[date]
) -> None:
    pids = [guarded(app, **case) for _ in range(3)]
    for pid in pids:
        app.run(pid, days[-1] + timedelta(days=1))
        for d in days:
            store_value(app, pid, d, wrong)
        as_before_the_fix(app, pid)
    old, fixed, stepped = pids
    simulator(app).store_split_totals_from(old, date.max)  # what an earlier version does
    stored = rows(app, fixed, days[-1])

    app.run(old)
    assert crisis(app, old), "the wrong value alone has to trigger, else the test proves nothing"
    app.run(fixed)
    assert crisis(app, fixed) == []
    assert {4, 5, 6} <= {d.month for d in bought_after(app, fixed, days[-1])}
    assert rows(app, fixed, days[-1]) == stored
    for d in (d for d in SPRING if d > days[-1]):
        app.run(stepped, d)
    assert trail(app, stepped) == trail(app, fixed)
    assert_replays(app, fixed)


def test_false_pause_is_resolved_and_history_stays(app: App) -> None:
    pid = guarded(app)
    app.run(pid, MAR[2])
    store_value(app, pid, MAR[1], "6570.00")
    as_before_the_fix(app, pid)
    simulator(app).store_split_totals_from(pid, date.max)
    app.run(pid, date(2021, 4, 30))  # stuck: the peak of 6570 is never reached again
    assert [r.outcome for r in crisis(app, pid)] == ["act"]
    assert crisis(app, pid)[0].day == date(2021, 3, 4)
    assert not [d for d in bought_after(app, pid, date(2021, 3, 4))]
    before = trail(app, pid)
    events = app.ledger.events(pid)

    as_before_the_fix(app, pid)  # the update: the cutover is the next simulated day
    app.run(pid)
    act, resolved = crisis(app, pid)
    assert (resolved.outcome, resolved.day) == ("resolved", date(2021, 5, 3))
    assert bought_after(app, pid, date(2021, 4, 30))
    assert trail(app, pid)[: len(before)] == before  # nothing rewritten
    assert app.ledger.events(pid)[: len(events)] == events  # missed buys are not booked later
    # The days before the cutover replay with the values they were decided with.
    out = run_counterfactual(app.app.state.engine, app.store, pid, Alternative("replay"), MAR[2])
    assert out["actual"] == out["counterfactual"]
    assert out["diverging_decisions"] == []
    assert [d["day"] for d in out["split_closed_day"]] == [MAR[1].isoformat()]


def test_real_drawdown_still_triggers_on_the_same_day(app: App) -> None:
    crash = date(2021, 3, 10)
    bbb = {d: "0.01" for d in SPRING if d >= crash}
    ccc = {d: "30" if d == MAR[0] else "5" if d >= crash else "15" for d in SPRING if d != MAR[1]}
    correct, repaired = (guarded(app, ccc=ccc, bbb=bbb) for _ in range(2))
    for pid in (correct, repaired):
        app.run(pid, MAR[2])
        as_before_the_fix(app, pid)
    store_value(app, repaired, MAR[1], "6570.00")
    for pid in (correct, repaired):
        app.run(pid)
    assert [(r.day, r.outcome) for r in crisis(app, repaired)] == [(crash, "act")]
    assert trail(app, repaired) == trail(app, correct)


def compare(app: App, pid: str, **body: Any) -> dict[str, Any]:
    r = app.client.post("/api/comparison", json={"portfolio_ids": [pid], **body})
    assert r.status_code == 200, r.text
    return dict(r.json())


def test_comparison_names_affected_days_in_the_period(app: App) -> None:
    pid = depot(app, {MAR[0]: "30", MAR[2]: "15"}, MAR[1], "2")
    app.run(pid)
    clean = compare(app, pid, export=True)
    assert "split_closed_day" not in clean["report"]["agents"][0]
    store_value(app, pid, MAR[1], "6570.00")

    out = compare(app, pid, export=True)
    agent = out["report"]["agents"][0]
    assert agent["split_closed_day"] == [
        {"day": "2021-03-02",
         "instruments": [{"instrument_id": "CCC", "name": "Synthetic CCC"}]}
    ]  # fmt: skip
    assert D(agent["metrics"]["max_drawdown"]) < D("-0.4")  # stored values, only named
    data = app.app.state.data_dir
    for kind in ("md", "html"):
        written = (data / out["files"][kind]).read_text(encoding="utf-8")
        assert "Gespeicherter Depotwert ist falsch" in written
        assert "Depot: 02.03.2021: Synthetic CCC (CCC)" in written
        assert "Gespeicherter Depotwert" not in (data / clean["files"][kind]).read_text("utf-8")
    english = render_markdown(out["report"], "en")
    assert "The stored portfolio value is wrong" in english
    assert "Depot: 2021-03-02: Synthetic CCC (CCC)" in english

    after = compare(app, pid, start="2021-03-03")["report"]["agents"][0]
    assert "split_closed_day" not in after


def test_comparison_names_an_affected_last_day_outside_the_period(app: App) -> None:
    """The "do nothing" delta is taken from the last simulated day, whatever the period."""
    pid = depot(app, {MAR[0]: "30", MAR[1]: "30"}, MAR[2], "2")
    app.run(pid, MAR[2])
    store_value(app, pid, MAR[2], "6570.00")
    agent = compare(app, pid, start="2021-03-01", end="2021-03-02")["report"]["agents"][0]
    assert [d["day"] for d in agent["split_closed_day"]] == ["2021-03-03"]


# A split the quantities of a day do not count (#279).
def shown(app: App, pid: str) -> dict[str, Any]:
    """Every figure calculated from today's quantities and prices."""
    optimise = app.client.post(
        f"/api/portfolios/{pid}/optimise", json={"objective": "min_variance"}
    )
    projection = app.client.post(
        f"/api/portfolios/{pid}/projection",
        json={"target": "10000", "years": 2, "benchmark": "BBB", "tax_model": "gain_share"},
    )
    assert optimise.status_code == projection.status_code == 200, (optimise.text, projection.text)
    assert optimise.json()["trades"]["status"] == projection.json()["status"] == "ok"
    return {
        "holdings": app.get(f"{pid}/holdings"),
        "risk": app.get(f"{pid}/risk"),
        "trades": optimise.json()["trades"],
        "projection": projection.json(),
        "net": values(app, pid, "net_liquidation_value"),
    }


@pytest.mark.parametrize("ratio,after,quantity", [("2", "15", "200"), ("0.5", "60", "50")])
def test_split_brought_by_an_update_without_a_run(
    app: App, ratio: str, after: str, quantity: str
) -> None:
    year = [START - timedelta(days=n) for n in range(300, 0, -1)]  # enough for a projection
    app.bars("BBB", {d: str(10 + n % 3) for n, d in enumerate(year)})
    app.bars("CCC", {**{d: str(30 + n % 2) for n, d in enumerate(year)}, MAR[0]: "30"})
    pid = app.create(
        start_capital="500",
        opening_positions=[position("DE000SYNTH04"), position("DE000SYNTH02", "7")],
    )
    app.run(pid, MAR[1])  # CCC has no bar on 2 March
    before = shown(app, pid)
    app.action("CCC", MAR[1], CorporateActionKind.SPLIT, ratio)  # data update, no run
    assert shown(app, pid) == before

    app.bars("CCC", {MAR[2]: after})
    app.run(pid)
    held = {h["instrument_id"]: h for h in app.get(f"{pid}/holdings")}["CCC"]
    assert (D(held["quantity"]), held["value"]) == (D(quantity), "3000.00")
    assert values(app, pid, "net_liquidation_value") == {
        d.isoformat()[-5:]: before["net"]["03-02"] for d in MAR
    }


def test_split_before_the_start_of_a_taken_over_depot(app: App) -> None:
    """The quantity entered is already in new shares."""
    pid = depot(app, {date(2021, 2, 26): "30", MAR[2]: "15"}, date(2021, 2, 27), "2")
    app.run(pid, MAR[1])
    held = {h["instrument_id"]: h["value"] for h in app.get(f"{pid}/holdings")}
    assert held["CCC"] == "1500.00"
    assert values(app, pid)["03-02"] == "2070.00"
    assert marked(app, pid) == {}
