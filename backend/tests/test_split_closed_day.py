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

from foliosimlab.core.events import Split, TransferIn
from foliosimlab.data.ports import CorporateActionKind
from foliosimlab.sim.counterfactual import Alternative, run_counterfactual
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
    for d in days:
        store_value(app, pid, d, wrong)
    events = app.ledger.events(pid)
    assert marked(app, pid) == {d.isoformat()[-5:]: ["CCC"] for d in days}
    # Reading changes nothing: the stored value stays, the ledger too.
    assert values(app, pid)[days[0].isoformat()[-5:]] == wrong
    assert app.ledger.events(pid) == events


def test_marked_day_names_the_instrument(app: App) -> None:
    pid = depot(app, {MAR[0]: "30", MAR[2]: "15"}, MAR[1], "2")
    app.run(pid)
    store_value(app, pid, MAR[1], "6570.00")
    day = app.get(f"{pid}/performance")["valuations"][1]
    assert day["split_closed_day_instruments"] == [
        {"instrument_id": "CCC", "name": "Synthetic CCC"}
    ]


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
