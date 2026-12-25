"""Crisis review and opportunity top-up (#379); expected values computed by hand.

Pure rules: a monthly series 2023-01-01 .. 2026-03-01 (index i = month i):
100 for i 0-5; 80 at i 6 (trough, -20 %); 90; 100 at i 8 (recovered, trough 2023-07 -> 2023-09 =
2 months); up to 120 at i 12; 114 at i 13 (-5 %, below the 10 % minimum of an episode); 120 at
i 14; down to 90 at i 20 (-25 %, trough 2024-09-01) and back to 120 at i 26 (2025-03-01, 6 months);
up to 130 at i 32-36; 104 at i 37 (exactly -20 %); 97.5 at i 38 (-25 %, open).
Depot: A 10 shares (cost 10 each) at 112.5 on 2026-03-16 after 150 on every day before; plan 100.
Sale of all: 10 * 112.5 = 1125.00, fee 1.00, gain 1125 - 100 = 1025.00, taxable 1024.00 - 1000
allowance = 24.00: KapESt 25 % = 6.00, Soli 5.5 % of 6.00 = 0.33 => tax 6.33, net 1117.67.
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
from foliosimlab.app import market_watch, notifications, watch_rules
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
from foliosimlab.strategy import market_watch as rule
from foliosimlab.strategy.crisis import CrisisRules, Level, evaluate
from test_concentration import DAY

MONTHLY = [
    *[100] * 6, 80, 90, 100, 105, 110, 115, 120, 114, 120,
    115, 110, 105, 100, 95, 90, 95, 100, 105, 110, 115, 120,
    122, 124, 126, 128, 129, 130, 130, 130, 130, 130, 104, D("97.5"),
]  # fmt: skip


def bars(prices: list[Any], days: list[date], factor: str | None = "1") -> list[Bar]:
    return [
        Bar("X", d, D(str(p)), None if factor is None else D(factor), None, "t", "t:x")
        for p, d in zip(prices, days, strict=True)
    ]


def monthly_days() -> list[date]:
    return [date(2023 + i // 12, i % 12 + 1, 1) for i in range(len(MONTHLY))]


def daily(prices: list[Any]) -> list[Bar]:
    last = date(2026, 3, 16)
    return bars(prices, [last - timedelta(days=len(prices) - 1 - i) for i in range(len(prices))])


def test_drawdown_levels_and_episodes_golden() -> None:
    days = monthly_days()
    series = rule.adjusted_series(bars(MONTHLY, days), days[-1])
    dd = rule.drawdown(series)
    assert (dd.peak, dd.peak_day, dd.depth) == (D("130"), date(2026, 1, 1), D("0.2500"))
    assert rule.level_of(dd.depth, D("0.20")) == "review"
    assert rule.level_of(D("0.2000"), D("0.20")) == "review"  # reaching the level counts
    assert rule.level_of(D("0.1999"), D("0.20")) == "observe"
    assert rule.level_of(D("0.0999"), D("0.20")) is None
    assert rule.level_of(D("0.30"), D("0.20")) == "review"  # a single holding goes no higher
    assert rule.level_of(D("0.99"), D("0.20")) == "review"
    assert rule.levels(D("0.8")) == {"observe": D("0.4000"), "review": D("0.8000")}
    assert rule.episodes(series) == [
        {
            "peak_day": "2024-03-01", "trough_day": "2024-09-01", "recovered_day": "2025-03-01",
            "depth": "0.2500", "months_to_recover": 6,
        },
        {
            "peak_day": "2023-06-01", "trough_day": "2023-07-01", "recovered_day": "2023-09-01",
            "depth": "0.2000", "months_to_recover": 2,
        },
    ]  # fmt: skip
    # No crossing: the same series ending at the 2025-03 recovery has no drawdown.
    cut = rule.adjusted_series(bars(MONTHLY, days), date(2025, 3, 1))
    assert rule.drawdown(cut).depth == D("0.0000")
    # Crossing exactly 20 % one month earlier (i 37 = 104).
    on_edge = rule.adjusted_series(bars(MONTHLY, days), date(2026, 2, 1))
    assert rule.drawdown(on_edge).depth == D("0.2000")


def test_missing_history_is_not_modelled_never_invented() -> None:
    days = monthly_days()
    with pytest.raises(rule.NotModelled, match="history_missing"):
        rule.adjusted_series(bars(MONTHLY[:10], days[:10]), days[9])
    with pytest.raises(rule.NotModelled, match="no_adjusted_close"):
        rule.adjusted_series(bars(MONTHLY, days, factor=None), days[-1])
    with pytest.raises(rule.NotModelled, match="stale"):
        rule.adjusted_series(bars(MONTHLY, days), date(2026, 3, 20))
    short = rule.adjusted_series(bars(MONTHLY[:34], days[:34]), days[33])
    rule.require_year(short)  # a full year of history is there
    with pytest.raises(rule.NotModelled, match="history_too_short"):
        rule.require_year(rule.adjusted_series(daily([100] * 40), date(2026, 3, 16)))
    with pytest.raises(rule.NotModelled, match="history_too_short"):
        rule.opportunity(
            rule.adjusted_series(daily([100] * 399)[-300:], date(2026, 3, 16)), D("0.15")
        )


def test_opportunity_triggers_golden() -> None:
    day = date(2026, 3, 16)

    def run(prices: list[Any], threshold: str = "0.15") -> rule.Opportunity:
        return rule.opportunity(rule.adjusted_series(daily(prices), day), D(threshold))

    # 399 x 100, last 84: 16 % below the high; mean of the last 200 = (199 * 100 + 84) / 200 =
    # 99.92, 84 / 99.92 = 0.84067 => 15.93 % below the mean.
    both = run([100] * 399 + [84])
    assert (both.below_high, both.mean, both.below_mean) == (D("0.1600"), D("99.9200"), D("0.1593"))
    assert both.triggers == ("high_52w", "mean_200d")
    # Exactly 15 % below the high triggers; the mean is 99.925, 85 / 99.925 => 14.94 %.
    edge = run([100] * 399 + [85])
    assert edge.below_high == D("0.1500") and edge.triggers == ("high_52w",)
    # 10 % below: no crossing.
    assert run([100] * 399 + [90]).triggers == ()
    # An old high (index 100, still within 365 days) and 82 since: high only, the mean is 82.
    old_high = run([82] * 100 + [100] + [82] * 299)
    assert old_high.below_high == D("0.1800") and old_high.triggers == ("high_52w",)
    assert old_high.high_day == day - timedelta(days=299)
    # A high older than 365 days does not count.
    assert run([200] * 20 + [100] * 380).triggers == ()


def make_depot(tmp_path: Path, a_prices: list[Any], profile: str = "neobroker") -> Any:
    app = create_app(tmp_path)
    db = app.state.engine
    ledger, store = LedgerService(db), MarketStore(tmp_path)
    master = InstrumentMaster(db)
    for iid, name in (("A", "Alpha AG"), ("B", "Beta AG")):
        ledger.add_instrument(Instrument(iid, InstrumentType.STOCK, "EUR"))
        master.upsert(DataInstrument(iid, name, "EUR", DataType.EQUITY))
    first = DAY - timedelta(days=len(a_prices) - 1)
    rows = [
        Bar("A", first + timedelta(days=i), D(str(p)), D("1"), None, "test", "test:A")
        for i, p in enumerate(a_prices)
    ]
    rows.append(Bar("B", DAY, D("50"), D("1"), None, "test", "test:B"))  # B: one bar only
    store.write_bars(rows, datetime(2026, 3, 16, 18, tzinfo=UTC))
    cfg = SimConfig(
        ("A", "B"),
        DAY,
        D("0"),
        opening_positions=(
            OpeningPosition("A", D("10"), D("10"), None),
            OpeningPosition("B", D("5"), D("50"), None),
        ),
        savings_plans=(
            SavingsPlan("1", "A", D("100"), 2, "2026-01"),
            SavingsPlan("2", "B", D("50"), 2, "2026-01"),
        ),
        broker_profile=profile,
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
            for iid, q, c, p in (("A", "10", "10", str(a_prices[-1])), ("B", "5", "50", "50"))
        ]
    )
    with db.begin() as c:
        c.execute(
            text("UPDATE sim_portfolio SET last_day=:d WHERE portfolio_id='p'"),
            {"d": DAY.isoformat()},
        )
    return app


CRASH = [100] * 300 + [150] * 99 + [D("112.5")]  # peak 150, now 112.5: -25 %


def test_crisis_and_opportunity_proposals_cooldown_and_limits(tmp_path: Path) -> None:
    app = make_depot(tmp_path, CRASH)
    db = app.state.engine
    ledger = LedgerService(db)
    before = ledger.events("p")
    result = market_watch.generate(db, tmp_path, "p", DAY)
    by_kind = {i["proposal"]["kind"]: i["proposal"]["payload"] for i in result["items"]}
    assert set(by_kind) == {"crisis_proposal", "opportunity_proposal"}
    crisis, opp = by_kind["crisis_proposal"], by_kind["opportunity_proposal"]
    assert (crisis["key"], crisis["level"], crisis["drawdown"]) == ("A", "review", "0.2500")
    assert crisis["peak"] == "150" and crisis["price"] == "112.5"
    assert crisis["alternative"] == "do_nothing" and crisis["history"] == []
    sale = crisis["sale"]
    assert (sale["quantity"], sale["proceeds"], sale["fee"], sale["tax"], sale["net"]) == (
        "10", "1125.00", "1.00", "6.33", "1117.67",
    )  # fmt: skip
    # Opportunity: 25 % below the 52-week high of 150; neobroker: single order 1.00, plan 0.00.
    # Mean of the last 200 closes: (100 * 100 + 99 * 150 + 112.5) / 200 = 124.8125 (9.86 % below).
    assert opp["triggers"] == ["high_52w"] and opp["below_high"] == "0.2500"
    assert (opp["mean_200d"], opp["below_mean"]) == ("124.8125", "0.0986")
    assert (opp["amount"], opp["fee_single"], opp["fee_plan"], opp["fee_extra"]) == (
        "100.00", "1.00", "0.00", "1.00",
    )  # fmt: skip
    # B has a single bar: not modelled, no proposal for it.
    assert result["not_modelled"] == [
        {"instrument_id": "B", "name": "Beta AG", "reason": "market_watch.history_missing"}
    ]
    assert ledger.events("p") == before
    # One open proposal per rule and instrument.
    assert market_watch.generate(db, tmp_path, "p", DAY)["created"] == []
    # Dismissal with reason; cool-down of 30 days.
    crisis_id = next(
        i["proposal"]["id"] for i in result["items"] if i["proposal"]["kind"] == "crisis_proposal"
    )
    done = market_watch.resolve(db, "p", crisis_id, "dismissed", "Hold", DAY)
    assert {i["status"] for i in done["items"]} == {"dismissed", "open"}
    with pytest.raises(ValueError):
        market_watch.resolve(db, "p", crisis_id, "accepted", "again", DAY)
    with pytest.raises(ValueError):
        market_watch.resolve(db, "p", "nope", "accepted", "x", DAY)
    assert market_watch.generate(db, tmp_path, "p", DAY + timedelta(days=29))["created"] == []
    # After the cool-down the same instrument is proposed again, but the weekly limit counts
    # per rule and depot: two proposals in the last seven days stop a third.
    assert market_watch.WEEKLY_LIMIT == 2
    again = market_watch.generate(db, tmp_path, "p", DAY + timedelta(days=30))
    assert [c["kind"] for c in again["created"]] == ["crisis_proposal"]


def test_weekly_limit_and_opportunity_cost_of_single_order(tmp_path: Path) -> None:
    app = make_depot(tmp_path, CRASH, profile="direktbank")
    db = app.state.engine
    watch_rules.save_rules(db, {"crisis": {"enabled": False}})
    result = market_watch.generate(db, tmp_path, "p", DAY)
    (item,) = result["items"]
    opp = item["proposal"]["payload"]
    # Direktbank: single order 4.90 + 0.25 % of 100 = 5.15; plan 1.5 % of 100 = 1.50; +3.65.
    assert (opp["fee_single"], opp["fee_plan"], opp["fee_extra"]) == ("5.15", "1.50", "3.65")
    assert opp["triggers"] == ["high_52w"]


def test_weekly_limit_per_rule(tmp_path: Path) -> None:
    app = make_depot(tmp_path, CRASH)
    db = app.state.engine
    watch_rules.save_rules(db, {"crisis": {"enabled": False}})
    for key in ("Z1", "Z2"):  # two proposals of the rule two days ago fill the week
        market_watch._insert(db, "p", DAY - timedelta(days=2), "opportunity_proposal", {"key": key})
    assert market_watch.generate(db, tmp_path, "p", DAY + timedelta(days=0))["created"] == []
    # Seven days after the first ones the week is free again.
    later = market_watch.generate(db, tmp_path, "p", DAY + timedelta(days=5))
    assert [c["kind"] for c in later["created"]] == ["opportunity_proposal"]


def test_thresholds_disabled_and_no_crossing(tmp_path: Path) -> None:
    app = make_depot(tmp_path, CRASH)
    db = app.state.engine
    watch_rules.save_rules(
        db, {"crisis": {"threshold": "0.30"}, "opportunity": {"threshold": "0.3"}}
    )
    assert market_watch.generate(db, tmp_path, "p", DAY)["created"] == []  # 25 % < 30 %
    watch_rules.save_rules(db, {"crisis": {"enabled": False}, "opportunity": {"enabled": False}})
    assert market_watch.generate(db, tmp_path, "p", DAY)["status"] == "disabled"
    watch_rules.save_rules(db, {"crisis": {"enabled": True, "threshold": "0.25"}})
    created = market_watch.generate(db, tmp_path, "p", DAY)["created"]
    assert [c["kind"] for c in created] == ["crisis_proposal"]  # exactly 25 % reaches the level


def test_short_history_flags_instead_of_proposing(tmp_path: Path) -> None:
    app = make_depot(tmp_path, [100] * 50 + [60])
    result = market_watch.generate(app.state.engine, tmp_path, "p", DAY)
    assert result["created"] == []
    assert {n["reason"] for n in result["not_modelled"]} == {
        "market_watch.history_too_short",
        "market_watch.history_missing",
    }


def test_api_telegram_and_rules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = make_depot(tmp_path, CRASH)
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
    rules = client.get("/api/settings/watch-rules").json()
    assert rules["crisis"] == {"enabled": True, "threshold": "0.20"}
    assert rules["opportunity"] == {"enabled": True, "threshold": "0.15"}
    assert (
        client.put("/api/settings/watch-rules", json={"opportunity": {"threshold": "0.99"}})
        .status_code == 422
    )  # fmt: skip
    assert client.get("/api/portfolios/p/market-watch").json()["status"] == "none"
    result = client.post("/api/portfolios/p/market-watch/evaluate").json()
    assert result["status"] == "open" and len(result["created"]) == 2
    assert len(sent) == 1
    for word in (
        "Krisenprüfung", "Alpha AG", "25,0 %", "(Stufe Prüfen)", "Verkauf jetzt: Gebühr", "6,33",
        "Nachkaufvorschlag",
        "52-Wochen-Hoch", "Einzelorder", "Nichts tun", "keine Anlageberatung",
    ):  # fmt: skip
        assert word in sent[0], word
    pid = result["items"][0]["proposal"]["id"]
    body = {"action": "accepted", "reason": "Look at it"}
    done = client.post(f"/api/portfolios/p/market-watch/{pid}/response", json=body).json()
    assert "accepted" in {i["status"] for i in done["items"]}
    assert (
        client.post(f"/api/portfolios/p/market-watch/{pid}/response", json=body).status_code == 409
    )
    kinds = [d["kind"] for d in client.get("/api/portfolios/p/decisions").json()]
    assert "market_watch_response" in kinds
    client.put(
        "/api/settings/watch-rules",
        json={"crisis": {"enabled": False}, "opportunity": {"enabled": False}},
    )
    assert client.get("/api/portfolios/p/market-watch").json()["status"] == "disabled"


def test_single_stock_stops_at_review_depot_reaches_act(tmp_path: Path) -> None:
    # The stock falls 40 % (150 -> 90): review, never act.
    app = make_depot(tmp_path / "stock", [100] * 300 + [150] * 99 + [90])
    db = app.state.engine
    result = market_watch.generate(db, tmp_path / "stock", "p", DAY)
    crisis = next(
        i["proposal"] for i in result["items"] if i["proposal"]["kind"] == "crisis_proposal"
    )
    assert (crisis["payload"]["level"], crisis["payload"]["drawdown"]) == ("review", "0.4000")
    # The depot level the investor configured: -25 % with "act" at 20 % is act.
    rules = CrisisRules.parse({"crisis": {"portfolio_drawdown": {"review": "0.1", "act": "0.2"}}})
    assert rules is not None
    assert evaluate(rules, DAY, D("0.25"), []).level == Level.ACT


def test_stored_act_level_reads_as_review(tmp_path: Path) -> None:
    app = make_depot(tmp_path, CRASH)
    db = app.state.engine
    payload = {"key": "A", "level": "act"}
    assert market_watch._insert(db, "p", DAY, "crisis_proposal", payload)
    (item,) = market_watch.status(db, "p", DAY)["items"]
    assert item["proposal"]["payload"]["level"] == "review"
