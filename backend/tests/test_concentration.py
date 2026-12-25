"""Concentration proposal and watch rules (#378); expected values computed by hand.

Synthetic depot, day 2026-03-16, close 150 for A and 50 for B and C, quantities 10 / 5 / 5:
A 1500, B 250, C 250, total 2000, weight of A 75 % (threshold 20 %). Plans: A 100, B 60, C 40
per month. Redirecting A's 100 pro rata to B and C gives B 120 and C 80. The months until A is at
or below 20 %: A stays 1500, total 2000 + 200 m >= 7500 => m = 27.5 => 28. Sale of the part above
the threshold: x = (1500 - 0.2 * 2000) / (1 - 0.2) = 1375 => 9.166666666667 shares.
"""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from foliosimlab.api import portfolios
from foliosimlab.app import concentration, notifications, watch_rules
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.app.server import create_app
from foliosimlab.core.events import TransferIn
from foliosimlab.core.instruments import Instrument, InstrumentType
from foliosimlab.core.money import Money
from foliosimlab.data.instruments import Instrument as DataInstrument
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.ports import Bar
from foliosimlab.data.ports import InstrumentType as DataType
from foliosimlab.data.store import MarketStore
from foliosimlab.sim.config import OpeningPosition, SavingsPlan, SimConfig
from foliosimlab.sim.engine import Simulator
from foliosimlab.strategy import concentration as rule

DAY = date(2026, 3, 16)
PLANS = (
    SavingsPlan("1", "A", D("100"), 2, "2026-01"),
    SavingsPlan("2", "B", D("60"), 2, "2026-01"),
    SavingsPlan("3", "C", D("40"), 2, "2026-01"),
)


def test_redirect_split_golden() -> None:
    moves = rule.redirect(PLANS, {"A"}, 2026, 3)
    assert moves is not None
    assert {m.instrument_id: (m.old_amount, m.new_amount) for m in moves} == {
        "A": (D("100"), D("0")),
        "B": (D("60"), D("120.00")),
        "C": (D("40"), D("80.00")),
    }
    assert rule.redirect(PLANS[:1], {"A"}, 2026, 3) is None  # no other plan to receive it
    assert rule.redirect(PLANS, {"Z"}, 2026, 3) is None  # nothing to redirect


def test_months_and_sale_golden() -> None:
    e, t, s, limit = D("1500"), D("2000"), D("200"), D("0.2")
    assert rule.months_until_below(e, t, s, limit) == 28
    assert rule.months_until_below(e, t, D("0"), limit) is None  # no fresh money
    assert rule.months_until_below(D("100"), t, s, limit) == 0
    # Plans unchanged: 100 of 200 still go to A, so the weight never falls to 20 %.
    assert rule.months_without_redirect(e, t, D("100"), s, limit) is None
    # With 30 of 400 into A: slope 0.2 * 400 - 30 = 50; (1500 - 400) / 50 = 22.
    assert rule.months_without_redirect(e, t, D("30"), D("400"), limit) == 22
    assert rule.sale_value_to_threshold(e, t, limit) == D("1375")
    assert rule.sale_quantity(D("1375"), D("150"), D("10")) == D("9.166666666667")


def make(
    tmp_path: Path,
    plans: tuple[SavingsPlan, ...] | None = PLANS,
    quantities: tuple[str, str, str] = ("10", "5", "5"),
) -> Any:
    app = create_app(tmp_path)
    db = app.state.engine
    ledger, store = LedgerService(db), MarketStore(tmp_path)
    master = InstrumentMaster(db)
    for iid, name in (("A", "Alpha AG"), ("B", "Beta AG"), ("C", "Gamma AG")):
        ledger.add_instrument(Instrument(iid, InstrumentType.STOCK, "EUR"))
        master.upsert(DataInstrument(iid, name, "EUR", DataType.EQUITY))
    store.write_bars(
        [
            Bar(i, DAY, D(p), None, None, "test", f"test:{i}")
            for i, p in (("A", "150"), ("B", "50"), ("C", "50"))
        ],
        datetime(2026, 3, 16, 18, tzinfo=UTC),
    )
    cfg = SimConfig(
        ("A", "B", "C"),
        DAY,
        D("0"),
        opening_positions=(
            OpeningPosition("A", D(quantities[0]), D("10"), None),
            OpeningPosition("B", D(quantities[1]), D("50"), None),
            OpeningPosition("C", D(quantities[2]), D("50"), None),
        ),
        savings_plans=plans,
    )
    Simulator(ledger, store, db).create("p", "Test", cfg, datetime(2026, 3, 16, tzinfo=UTC))
    ledger.record(
        [
            TransferIn(
                portfolio_id="p",
                event_time=datetime(2026, 3, 16, tzinfo=UTC),
                instrument_id=iid,
                quantity=D(q),
                cost=Money(D(q) * D(c), "EUR"),
                value=Money(D(q) * D(p), "EUR"),
                price=D(p),
            )
            for iid, q, c, p in (
                ("A", quantities[0], "10", "150"),
                ("B", quantities[1], "50", "50"),
                ("C", quantities[2], "50", "50"),
            )
        ]
    )
    with db.begin() as c:
        c.execute(
            text("UPDATE sim_portfolio SET last_day=:d WHERE portfolio_id='p'"),
            {"d": DAY.isoformat()},
        )
    return app


def test_proposal_redirect_first_sale_second_and_cooldown(tmp_path: Path) -> None:
    app = make(tmp_path)
    db = app.state.engine
    ledger = LedgerService(db)
    before = ledger.events("p")
    result = concentration.generate(db, tmp_path, "p", DAY)
    assert result["status"] == "open"
    (item,) = result["items"]
    p = item["proposal"]["payload"]
    assert (p["key"], p["weight"], p["threshold"]) == ("A", "0.750000", "0.20")
    assert p["name"] == "Alpha AG" and p["alternative"] == "do_nothing"
    moves = {m["instrument_id"]: m["new_amount"] for m in p["redirect"]["moves"]}
    assert moves == {"A": "0", "B": "120.00", "C": "80.00"}
    assert p["redirect"]["months_after"] == 28 and p["redirect"]["months_before"] is None
    sale = p["sale"]
    # 9.166666666667 sh * (150 - 10) = 1283.33; fee 1.00 => 1282.33; allowance 1000 =>
    # 282.33 taxable: KapESt 25 % = 70.58, Soli 5.5 % = 3.88 => 74.46.
    assert sale["quantity"] == "9.166666666667" and sale["proceeds"] == "1375.00"
    assert sale["fee"] == "1.00" and sale["tax"] == "74.46" and sale["estimated"]
    # Idempotent: one open proposal per depot and instrument.
    again = concentration.generate(db, tmp_path, "p", DAY)
    assert again["created"] == [] and len(again["items"]) == 1
    # Dismissal with reason: kept in the decision log, cool-down of 30 days.
    pid = item["proposal"]["id"]
    done = concentration.resolve(db, "p", pid, "dismissed", "Hold it", DAY)
    assert done["items"][0]["status"] == "dismissed"
    with pytest.raises(ValueError):
        concentration.resolve(db, "p", pid, "accepted", "again", DAY)
    with pytest.raises(ValueError):
        concentration.resolve(db, "p", pid, "dismissed", " ", DAY)
    assert concentration.generate(db, tmp_path, "p", DAY + timedelta(days=29))["created"] == []
    later = concentration.generate(db, tmp_path, "p", DAY + timedelta(days=30))
    assert len(later["created"]) == 1
    kinds = [d["kind"] for d in TestClient(app).get("/api/portfolios/p/decisions").json()]
    assert kinds.count("concentration_proposal") == 2 and kinds.count("concentration_response") == 1
    assert ledger.events("p") == before


def test_below_threshold_and_disabled_create_nothing(tmp_path: Path) -> None:
    app = make(tmp_path)
    db = app.state.engine
    watch_rules.save_rules(db, {"concentration": {"threshold": "0.75"}})  # 75 % is not above 75 %
    assert concentration.generate(db, tmp_path, "p", DAY)["created"] == []
    watch_rules.save_rules(db, {"concentration": {"threshold": "0.7", "enabled": False}})
    assert concentration.generate(db, tmp_path, "p", DAY)["status"] == "disabled"
    watch_rules.save_rules(db, {"concentration": {"enabled": True}})
    assert len(concentration.generate(db, tmp_path, "p", DAY)["created"]) == 1


def test_no_plans_means_no_redirect_and_unmodelled_sale_is_flagged(tmp_path: Path) -> None:
    app = make(tmp_path, plans=None)
    db = app.state.engine
    # B is held by a fund-like exposure only if look-through says so; here a locked ETF without
    # a fund type cannot be taxed: replace A's instrument type to provoke "not modelled".
    with db.begin() as c:
        # A narrow index fund (Euro Stoxx Select Dividend 30) is judged like a single holding.
        c.execute(text("UPDATE instrument SET type='etf', isin='IE00B0M62S72' WHERE id='A'"))
    result = concentration.generate(db, tmp_path, "p", DAY)
    p = result["items"][0]["proposal"]["payload"]
    assert p["redirect"] is None
    assert p["sale"]["status"] == "not_modelled"


def test_look_through_exposure_across_fund_and_direct_holding(tmp_path: Path) -> None:
    """Fund A (1500) holds 60 % X and 40 % Y; B (250) is X itself: X = 900 + 250 = 1150 of 2000
    = 57.5 %, Y = 600 = 30 %. With a threshold of 50 % only X dominates; B alone is too small to
    sell it down, so the sale is "not modelled"; a plan into the fund would be redirected."""
    plans = (
        SavingsPlan("1", "A", D("100"), 2, "2026-01"),
        SavingsPlan("2", "C", D("100"), 2, "2026-01"),
    )
    app = make(tmp_path, plans=plans)
    db = app.state.engine
    with db.begin() as c:
        c.execute(text("UPDATE instrument SET type='etf', isin='DE000FUND001' WHERE id='A'"))
        c.execute(text("UPDATE instrument SET isin='DE000XXXX001' WHERE id='B'"))
        v = c.execute(
            text(
                "INSERT INTO fund_holdings_version (instrument_id, as_of, source, file_sha256, "
                "imported_at, row_count) VALUES ('A', '2026-01-01', 't', 'h', '2026-01-01', 2)"
            )
        ).lastrowid
        for n, (isin, w) in enumerate((("DE000XXXX001", "60"), ("DE000YYYY001", "40")), 1):
            c.execute(
                text("INSERT INTO fund_holding VALUES (:v,:n,:i,:nm,:w,'EUR',NULL,NULL)"),
                {"v": v, "n": n, "i": isin, "nm": isin, "w": w},
            )
    watch_rules.save_rules(db, {"concentration": {"threshold": "0.5"}})
    result = concentration.generate(db, tmp_path, "p", DAY)
    (item,) = result["items"]
    p = item["proposal"]["payload"]
    assert (p["key"], p["weight"], p["look_through"]) == (
        "DE000XXXX001",
        "0.575000",
        "looked_through",
    )
    assert p["via"] == ["A"] and p["not_looked_through"] == []
    # Plan 1 (into fund A, which holds X) moves to plan 2: C 200; months: 1150 / 0.5 = 2300,
    # (2300 - 2000) / 200 = 1.5 => 2.
    assert {m["instrument_id"]: m["new_amount"] for m in p["redirect"]["moves"]} == {
        "A": "0",
        "C": "200.00",
    }
    assert p["redirect"]["months_after"] == 2
    assert p["sale"]["status"] == "not_modelled"


def test_api_settings_and_proposal_flow_with_telegram(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = make(tmp_path)
    monkeypatch.setattr(portfolios, "_today", lambda: DAY)
    sent: list[str] = []

    def transport(url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
        sent.append(json.loads(body)["text"])
        return 200, b"{}"

    notifications.save_token(tmp_path, "123456789:ABCdefGhIJKlmNoPQRsTUVwxyz0123456789")
    notifications.save_settings(
        app.state.engine, notifications.NotificationSettings(True, "42", ["new_decision"])
    )
    app.state.scheduler.notify_transport = transport
    client = TestClient(app)
    assert client.get("/api/settings/watch-rules").json() == {
        "year_end": {"enabled": True},
        "concentration": {"enabled": True, "threshold": "0.20"},
        "crisis": {"enabled": True, "threshold": "0.20"},
        "opportunity": {"enabled": True, "threshold": "0.15"},
    }
    r = client.put("/api/settings/watch-rules", json={"concentration": {"threshold": "0.9"}})
    assert r.status_code == 200 and r.json()["concentration"]["threshold"] == "0.9"
    assert (
        client.put(
            "/api/settings/watch-rules", json={"concentration": {"threshold": "1.5"}}
        ).status_code
        == 422
    )
    assert (
        client.put("/api/settings/watch-rules", json={"year_end": {"threshold": "0.2"}}).status_code
        == 422
    )
    assert client.put("/api/settings/watch-rules", json={"other": {}}).status_code == 422
    client.put("/api/settings/watch-rules", json={"concentration": {"threshold": "0.2"}})
    assert client.get("/api/portfolios/p/concentration").json()["status"] == "none"
    result = client.post("/api/portfolios/p/concentration/evaluate").json()
    assert result["status"] == "open" and len(sent) == 1
    for word in (
        "Alpha AG",
        "75,0 %",
        "20,0 %",
        "Sparpläne umlenken",
        "28 Monaten",
        "Verkauf",
        "74,46",
        "Nichts tun",
        "keine Anlageberatung",
    ):
        assert word in sent[0], word
    pid = result["items"][0]["proposal"]["id"]
    done = client.post(
        f"/api/portfolios/p/concentration/{pid}/response",
        json={"action": "accepted", "reason": "Redirect"},
    ).json()
    assert done["items"][0]["status"] == "accepted"
    assert (
        client.post(
            f"/api/portfolios/p/concentration/{pid}/response",
            json={"action": "accepted", "reason": "x"},
        ).status_code
        == 409
    )
    # Switching the rule off hides it.
    client.put("/api/settings/watch-rules", json={"concentration": {"enabled": False}})
    assert client.get("/api/portfolios/p/concentration").json()["status"] == "disabled"


def test_year_end_rule_can_be_switched_off(tmp_path: Path) -> None:
    from foliosimlab.app import year_end

    app = make(tmp_path)
    db = app.state.engine
    watch_rules.save_rules(db, {"year_end": {"enabled": False}})
    assert year_end.generate(db, tmp_path, "p", date(2026, 11, 20))["status"] == "disabled"
    with pytest.raises(ValueError):
        watch_rules.save_rules(db, {"year_end": {"threshold": "0.2"}})


WORLD_ETF, DIVIDEND_ETF = "IE00B4L5Y983", "IE00B0M62S72"  # MSCI World; Euro Stoxx Select Div. 30


def at_35_percent(tmp_path: Path, kind: str, isin: str | None) -> Any:
    """A: 7 x 150 = 1050 of 3000 = 35 %; B and C: 19.5 x 50 = 975 = 32.5 % each."""
    app = make(tmp_path, quantities=("7", "19.5", "19.5"))
    db = app.state.engine
    with db.begin() as c:
        c.execute(text("UPDATE instrument SET type=:t, isin=:i WHERE id='A'"), dict(t=kind, i=isin))
    watch_rules.save_rules(db, {"concentration": {"threshold": "0.34"}})  # only A is above
    return app


@pytest.mark.parametrize(
    ("kind", "isin", "proposed", "unassessed"),
    [
        ("etf", WORLD_ETF, False, False),  # broad index: no concentrated position
        ("etf", DIVIDEND_ETF, True, False),  # narrow index
        ("etf", "DE000UNKNOWN1", False, True),  # unknown index: one notice, no sale
        ("stock", None, True, False),
    ],
)
def test_funds_are_judged_by_their_index(
    tmp_path: Path, kind: str, isin: str | None, proposed: bool, unassessed: bool
) -> None:
    app = at_35_percent(tmp_path, kind, isin)
    result = concentration.generate(app.state.engine, tmp_path, "p", DAY)
    weights = [i["proposal"]["payload"]["weight"] for i in result["items"]]
    assert weights == (["0.350000"] if proposed else [])
    notice = [{"instrument_id": "A", "name": "Alpha AG"}] if unassessed else []
    assert result["unassessed"] == notice
    assert concentration.unassessed(app.state.engine, tmp_path, "p") == notice


@pytest.mark.parametrize(("isin", "listed"), [(WORLD_ETF, False), (DIVIDEND_ETF, True)])
def test_stored_fund_proposals_follow_the_index(tmp_path: Path, isin: str, listed: bool) -> None:
    """A proposal stored before #403 on a world ETF disappears; the record stays."""
    app = make(tmp_path)
    db = app.state.engine
    payload = {"key": isin, "look_through": "not_looked_through", "weight": "0.350000"}
    assert concentration._insert(db, "p", DAY, payload)
    assert bool(concentration.status(db, "p", DAY)["items"]) is listed
    kinds = [d["kind"] for d in TestClient(app).get("/api/portfolios/p/decisions").json()]
    assert kinds == ["concentration_proposal"]
