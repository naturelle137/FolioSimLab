"""Savings plans per instrument and separate fee terms (#258); expected values hand-computed."""

from datetime import date
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import text
from sqlalchemy.exc import DatabaseError

from foliosimlab.app import db
from foliosimlab.app.db import make_engine
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.app.server import create_app
from foliosimlab.core.events import Buy, Deposit, Fee, Sell, Withdrawal
from foliosimlab.core.instruments import Instrument, InstrumentType
from foliosimlab.data.instruments import Instrument as MasterInstrument
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.ports import Bar, CorporateActionKind
from foliosimlab.data.ports import InstrumentType as DataType
from foliosimlab.data.store import MarketStore
from foliosimlab.decisions.explain import explain, validate_sentences
from foliosimlab.decisions.records import DecisionRecord, list_decisions
from foliosimlab.perf.compare import redirect_plans
from foliosimlab.sim.config import OpeningPosition, SavingsPlan, SimConfig, WithdrawalPlan
from foliosimlab.sim.counterfactual import Alternative, run_counterfactual
from foliosimlab.sim.engine import Simulator
from foliosimlab.sim.versions import add_plan_version, list_plan_versions
from foliosimlab.tax.fees import EXAMPLE_PROFILES, FeeProfile
from test_sim import NOW, World, action, bars, snapshot, world

# Single order 1.00 + 2.00 venue fee; ETF plans free, stock plans 1.5 %; reinvest 0.5 %.
FEES = FeeProfile(
    "t",
    flat=D("1.00"),
    free_savings_plans=True,
    stock_savings_plan_percent=D("0.015"),
    venue_fee=D("2.00"),
    stock_reinvest_percent=D("0.005"),
)
JAN, FEB, FEB20, MAR, MAR20, APR, MAY = (
    date(2024, 1, 2), date(2024, 2, 2), date(2024, 2, 20), date(2024, 3, 4),
    date(2024, 3, 20), date(2024, 4, 22), date(2024, 5, 2),
)  # fmt: skip
DAYS = (JAN, FEB, FEB20, MAR, MAR20, APR, MAY)
ETF = SavingsPlan("1", "E", D("100"), 2, "2024-01", end="2024-03")
STOCK = SavingsPlan("2", "S", D("200"), 15, "2024-02", pause_start="2024-03", pause_end="2024-03")


def plan_world(
    tmp_path: Path, plans: tuple[SavingsPlan, ...] | None = (ETF, STOCK), **kw: Any
) -> World:
    w = world(tmp_path, ())
    w.ledger.add_instrument(Instrument("E", InstrumentType.ETF, "EUR"))
    w.ledger.add_instrument(Instrument("S", InstrumentType.STOCK, "EUR"))
    bars(w, "E", {d: "100.00" for d in DAYS})
    bars(w, "S", {d: "50.00" for d in DAYS})
    cfg = SimConfig(
        ("E", "S"), JAN, kw.pop("capital", D("0")), savings_plans=plans, fee_profile=FEES, **kw
    )
    w.sim.create("p", "t", cfg, NOW, kind="simulation")
    return w


def paid_in(w: World) -> list[tuple[date, str, D]]:
    return [(e.event_time.date(), e.causation_id or "", e.amount.amount)
            for e in w.ledger.events("p") if isinstance(e, Deposit)]  # fmt: skip


def runs(w: World) -> list[DecisionRecord]:
    return [d for d in list_decisions(w.engine, "p") if d.kind == "savings_plan"]


def test_each_plan_buys_its_instrument_with_pause_and_last_month(tmp_path: Path) -> None:
    w = plan_world(tmp_path)
    w.sim.advance("p")
    # Plan 1: day 2 from January to March. Plan 2: day 15 from February, March paused
    # (not caught up on 2024-04-22).
    assert paid_in(w) == [
        (JAN, "savings:1:2024-01", D("100")),
        (FEB, "savings:1:2024-02", D("100")),
        (FEB20, "savings:2:2024-02", D("200")),
        (MAR, "savings:1:2024-03", D("100")),
        (APR, "savings:2:2024-04", D("200")),
    ]
    # ETF plan free: 100 / 100 = 1 unit. Stock plan 1.5 % of 200 = 3.00: 197 / 50 = 3.94.
    assert w.ledger.state("p").positions() == {"E": D("3"), "S": D("7.88")}
    assert w.ledger.state("p").cash["EUR"] == 0
    assert [(d.day, d.payload["savings_plan_id"], d.payload["month"], d.payload["instrument_id"],
             d.payload["fee"]) for d in runs(w)] == [
        (JAN, "1", "2024-01", "E", "0.00"),
        (FEB, "1", "2024-02", "E", "0.00"),
        (FEB20, "2", "2024-02", "S", "3.00"),
        (MAR, "1", "2024-03", "E", "0.00"),
        (APR, "2", "2024-04", "S", "3.00"),
    ]  # fmt: skip
    events = w.ledger.events("p")
    booked = [e for e in events if isinstance(e, Buy | Fee)]
    assert {e.causation_id for e in booked} == {f"savings:{p}" for p in (
        "1:2024-01", "1:2024-02", "2:2024-02", "1:2024-03", "2:2024-04")}  # fmt: skip


def test_start_capital_pays_the_single_order_and_venue_fee(tmp_path: Path) -> None:
    w = plan_world(tmp_path, (ETF,), capital=D("1000"),
                   strategy={"kind": "passive", "instrument": "E"})  # fmt: skip
    w.sim.advance("p", JAN)
    fees = {d.kind: d.payload["fee"] for d in list_decisions(w.engine, "p") if "fee" in d.payload}
    # 1000 as one single order: 1.00 + 2.00 venue; the instalment of 100 stays free.
    assert fees == {"savings_plan": "0.00", "proposal": "3.00"}


def test_plan_without_price_is_rejected_and_keeps_the_cash(tmp_path: Path) -> None:
    w = world(tmp_path, ("S",))
    bars(w, "S", {JAN: "50.00"})
    w.ledger.add_instrument(Instrument("E", InstrumentType.ETF, "EUR"))
    cfg = SimConfig(("E", "S"), JAN, D("0"), savings_plans=(SavingsPlan(
        "1", "E", D("100"), 2, "2024-01"),), fee_profile=FEES)  # fmt: skip
    w.sim.create("p", "t", cfg, NOW, kind="simulation")
    w.sim.advance("p")
    (run,) = runs(w)
    assert (run.outcome, run.reason_key) == ("rejected", "price_missing")
    assert w.ledger.state("p").cash["EUR"] == D("100")


def test_withdrawal_of_the_same_day_leaves_the_instalment_alone(tmp_path: Path) -> None:
    plan = SavingsPlan("1", "E", D("100"), 2, "2024-02")
    w = plan_world(tmp_path, (plan,), capital=D("1000"),
                   strategy={"kind": "passive", "instrument": "E"},
                   withdrawal=WithdrawalPlan(D("50"), 2, "2024-02", "2024-02"))  # fmt: skip
    w.sim.advance("p", FEB)
    events = [e for e in w.ledger.events("p") if e.event_time.date() == FEB]
    assert [e.amount.amount for e in events if isinstance(e, Withdrawal)] == [D("50")]
    assert any(isinstance(e, Sell) for e in events)  # funded by a sale, not by the instalment
    (run,) = [d for d in runs(w) if d.day == FEB]
    assert (run.outcome, run.payload["value"]) == ("executed", "100.00")


def test_crisis_pause_blocks_plan_buys(tmp_path: Path) -> None:
    w = world(tmp_path, ("S",))
    days = [date(2021, 1, 4), date(2021, 1, 5)]
    bars(w, "S", dict(zip(days, ["10", "5"], strict=True)))
    spec = {"kind": "target_weights", "weights": {"S": "1"},
            "crisis": {"portfolio_drawdown": {"act": "0.30"}}}  # fmt: skip
    cfg = SimConfig(("S",), days[0], D("1001"), strategy=spec, savings_plans=(
        SavingsPlan("1", "S", D("100"), 5, "2021-01"),))  # fmt: skip
    w.sim.create("p", "t", cfg, NOW, kind="simulation")
    w.sim.advance("p")
    (run,) = runs(w)
    assert (run.outcome, run.reason_key) == ("rejected", "crisis_pause")


def test_new_version_keeps_history_and_never_pays_a_month_twice(tmp_path: Path) -> None:
    w = plan_world(tmp_path)
    w.sim.advance("p", FEB)
    before = w.ledger.events("p")
    # Plan 1 moves to day 25 after February was paid; plan 3 starts "2024-01" but is new.
    moved = SavingsPlan("1", "E", D("100"), 25, "2024-01", end="2024-03")
    new = SavingsPlan("3", "S", D("50"), 1, "2024-01")
    add_plan_version(w.engine, "p", date(2024, 2, 3), "move", (moved, new), NOW)
    w.sim.advance("p")
    assert w.ledger.events("p")[: len(before)] == before
    assert paid_in(w)[2:] == [
        # February of plan 1 is not paid again on day 25; March (day 25) falls due by April.
        # Plan 3 pays from its version on: due 03-01, 04-01, 05-01, never January/February.
        (MAR, "savings:3:2024-03", D("50")),
        (APR, "savings:1:2024-03", D("100")),
        (APR, "savings:3:2024-04", D("50")),
        (MAY, "savings:3:2024-05", D("50")),
    ]
    assert w.sim.config("p").savings_plans == (moved, new)
    assert w.sim.base_config("p").savings_plans == (ETF, STOCK)
    with pytest.raises(DatabaseError, match="immutable"), w.engine.begin() as c:
        c.execute(text("DELETE FROM savings_plan_version"))


def test_legacy_savings_amount_is_replaced_only_from_the_new_version(tmp_path: Path) -> None:
    w = plan_world(tmp_path, None, savings_amount=D("100"), savings_day=2,
                   strategy={"kind": "passive", "instrument": "E"})  # fmt: skip
    w.sim.advance("p", FEB)
    assert [key for _, key, _ in paid_in(w)] == ["savings:2024-01", "savings:2024-02"]
    assert list_plan_versions(w.engine, "p") == []
    before = w.ledger.events("p")
    add_plan_version(w.engine, "p", date(2024, 2, 3), "per instrument",
                     (SavingsPlan("1", "S", D("200"), 2, "2024-01"),), NOW)  # fmt: skip
    w.sim.advance("p", APR)
    assert w.ledger.events("p")[: len(before)] == before
    assert [key for _, key, _ in paid_in(w)][2:] == ["savings:1:2024-03", "savings:1:2024-04"]
    cfg = w.sim.config("p")
    assert cfg.savings_amount == 0 and cfg.savings_plans is not None


@pytest.mark.parametrize(
    ("old_day", "new_day", "february"),
    [
        (2, 15, [("savings:2024-02", D("100"))]),  # booked under the old key: not paid again
        (15, 1, []),  # old day not reached, new day before the version date: not saved
        (15, 20, [("savings:1:2024-02", D("200"))]),  # still open: the plan pays it
    ],
)
def test_switch_month_is_never_paid_twice(
    tmp_path: Path, old_day: int, new_day: int, february: list[tuple[str, D]]
) -> None:
    w = plan_world(tmp_path, None, savings_amount=D("100"), savings_day=old_day,
                   strategy={"kind": "passive", "instrument": "E"})  # fmt: skip
    w.sim.advance("p", FEB)
    add_plan_version(w.engine, "p", date(2024, 2, 3), "per instrument",
                     (SavingsPlan("1", "S", D("200"), new_day, "2024-02"),), NOW)  # fmt: skip
    w.sim.advance("p", MAR20)
    paid = paid_in(w)
    assert [(k, a) for _, k, a in paid if k.endswith("2024-02")] == february
    march = [(k, a) for _, k, a in paid if k.endswith("2024-03")]
    assert march == [("savings:1:2024-03", D("200"))]


def test_plans_run_on_top_of_an_existing_depot_but_never_buy_a_locked_position(
    tmp_path: Path,
) -> None:
    held = (
        OpeningPosition("E", D("2"), D("90")),
        OpeningPosition("S", D("4"), D("40"), tradable=False),
    )
    w = plan_world(tmp_path, opening_positions=held)
    w.sim.advance("p", FEB20)
    buys = {(e.instrument_id, e.causation_id) for e in w.ledger.events("p") if isinstance(e, Buy)}
    assert buys == {("E", "savings:1:2024-01"), ("E", "savings:1:2024-02")}
    stock = [r for r in runs(w) if r.payload.get("savings_plan_id") == "2"]
    assert [(r.outcome, r.reason_key) for r in stock] == [("rejected", "not_tradable")]
    assert ("savings:2:2024-02", D("200")) in [(k, a) for _, k, a in paid_in(w)]


def test_replay_and_hold_keep_the_plans(tmp_path: Path) -> None:
    w = plan_world(tmp_path, capital=D("1000"), strategy={"kind": "passive", "instrument": "E"})
    w.sim.advance("p", FEB)
    add_plan_version(w.engine, "p", date(2024, 2, 3), "stock only", (STOCK,), NOW)
    w.sim.advance("p")
    store = MarketStore(tmp_path)
    same = run_counterfactual(w.engine, store, "p", Alternative("replay"), JAN)
    assert same["diverging_decisions"] == []
    hold = run_counterfactual(w.engine, store, "p", Alternative("hold"), FEB20)
    assert not [d for d in hold["diverging_decisions"] if d["kind"] == "savings_plan"]
    first = runs(w)[0]
    skipped = run_counterfactual(w.engine, store, "p", Alternative("skip", decision_id=first.id))
    assert {(d["path"], d["outcome"]) for d in skipped["diverging_decisions"]
            if d["day"] == JAN.isoformat() and d["kind"] == "savings_plan"} == {
        ("actual", "executed"), ("counterfactual", "rejected")}  # fmt: skip
    events, _ = snapshot(w, "p")
    assert events  # the original is untouched by the branches above


def test_counterfactual_strategy_may_name_an_instrument_a_plan_added(tmp_path: Path) -> None:
    w = plan_world(tmp_path, None, capital=D("1000"))
    w.ledger.add_instrument(Instrument("N", InstrumentType.ETF, "EUR"))
    bars(w, "N", {d: "10.00" for d in DAYS})
    InstrumentMaster(w.engine).upsert(MasterInstrument("N", "N", "EUR", DataType.ETF))
    w.sim.advance("p", JAN)
    add_plan_version(w.engine, "p", date(2024, 1, 3), "new",
                     (SavingsPlan("1", "N", D("50"), 2, "2024-01"),), NOW)  # fmt: skip
    w.sim.advance("p")
    spec = {"version": 1, "kind": "passive", "instrument": "N"}
    result = run_counterfactual(
        w.engine, MarketStore(tmp_path), "p", Alternative("strategy", strategy=spec), FEB
    )
    assert any(d["instrument_id"] == "N" for d in result["diverging_decisions"])


def test_dividend_reinvestment_of_a_stock_has_its_own_price(tmp_path: Path) -> None:
    w = plan_world(tmp_path, (SavingsPlan("1", "S", D("200"), 2, "2024-01", end="2024-01"),))
    action(w, "S", FEB, CorporateActionKind.DIVIDEND, "10.00")
    w.sim.advance("p", FEB)
    # 3.94 units * 10.00 = 39.40 below the allowance; fee 0.5 % = 0.197 -> 0.20.
    (again,) = [d for d in list_decisions(w.engine, "p") if d.kind == "dividend_reinvest"]
    assert (again.payload["amount"], again.payload["fee"]) == ("39.40", "0.20")


@pytest.mark.parametrize(
    ("kw", "expected"),
    [
        ({"savings_plan": True}, "0.00"),  # ETF plan free
        ({"savings_plan": True, "stock": True}, "15.00"),  # 1.5 % of 1000, no venue fee
        ({}, "3.00"),  # 1.00 + 2.00 venue
        ({"stock": True}, "3.00"),
        ({"reinvest": True}, "3.00"),  # ETF reinvestment is a normal order
        ({"reinvest": True, "stock": True}, "5.00"),  # 0.5 %, no venue fee
    ],
)
def test_fee_terms(kw: dict[str, bool], expected: str) -> None:
    assert FEES.fee(D("1000"), **kw) == D(expected)
    assert FeeProfile.from_dict(FEES.to_dict()) == FEES


def test_profiles_without_the_new_terms_price_and_snapshot_as_before() -> None:
    for p in EXAMPLE_PROFILES.values():
        assert p.fee(D("1000"), savings_plan=True, stock=True) == p.fee(
            D("1000"), savings_plan=True
        )
        assert p.fee(D("1000"), reinvest=True, stock=True) == p.fee(D("1000"))
        assert not {"venue_fee", "stock_savings_plan_flat"} & p.to_dict().keys()
    # A stock flat fee alone replaces the free ETF terms; the unset percentage counts as 0.
    p = FeeProfile("x", free_savings_plans=True, stock_savings_plan_flat=D("0.99"))
    assert p.fee(D("100"), savings_plan=True, stock=True) == D("0.99")


@pytest.mark.parametrize(
    "bad",
    [
        {"amount": D("0")}, {"amount": D("1.005")}, {"amount": D("NaN")}, {"day": 0},
        {"start": "2024-13"}, {"end": "2023-12"}, {"pause_end": "2024-03"},
        {"pause_start": "2024-05", "pause_end": "2024-04"}, {"id": "a"}, {"instrument_id": ""},
    ],
)  # fmt: skip
def test_invalid_plans_are_rejected(bad: dict[str, Any]) -> None:
    base: dict[str, Any] = {
        "id": "1",
        "instrument_id": "E",
        "amount": D("10"),
        "day": 1,
        "start": "2024-01",
    }
    with pytest.raises(ValueError):
        SavingsPlan(**(base | bad))


def test_config_excludes_amount_plus_plans_and_unknown_instruments() -> None:
    with pytest.raises(ValueError, match="exclude"):
        SimConfig(("E",), JAN, D("0"), D("1"), savings_plans=(ETF,))
    with pytest.raises(ValueError, match="not in instruments"):
        SimConfig(("E",), JAN, D("0"), savings_plans=(STOCK,))
    cfg = SimConfig(("E", "S"), JAN, D("0"), savings_plans=(ETF, STOCK))
    assert SimConfig.from_dict(cfg.to_dict()) == cfg
    assert "savings_plans" not in SimConfig(("E",), JAN, D("0")).to_dict()


def test_benchmark_gets_the_same_instalments() -> None:
    assert redirect_plans((STOCK,), {"X": D("1")}) == (
        SavingsPlan("2", "X", D("200"), 15, "2024-02", pause_start="2024-03", pause_end="2024-03"),
    )
    split = redirect_plans((ETF,), {"X": D("0.333"), "Y": D("0.667")})
    assert [(p.id, p.instrument_id, p.amount) for p in split] == [
        ("1000", "X", D("33.30")), ("1001", "Y", D("66.70"))]  # fmt: skip


def test_migration_leaves_existing_portfolios_without_plan_versions(tmp_path: Path) -> None:
    engine = make_engine(tmp_path)
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(db.__file__).parent / "migrations"))
    cfg.attributes["connection"] = (conn := engine.connect())
    command.upgrade(cfg, "0017")
    conn.commit()
    command.upgrade(cfg, "head")
    conn.commit()
    assert conn.execute(text("SELECT COUNT(*) FROM savings_plan_version")).scalar_one() == 0


def api(tmp_path: Path) -> tuple[TestClient, str]:
    app = create_app(tmp_path)
    master = InstrumentMaster(app.state.engine)
    for iid, kind in (("E", DataType.ETF), ("F", DataType.ETF), ("S", DataType.EQUITY)):
        master.upsert(MasterInstrument(iid, iid, "EUR", kind))
    master.upsert(MasterInstrument("U", "U", "USD", DataType.EQUITY))
    client = TestClient(app)
    plan = {"instrument_id": "E", "amount": "100", "day": 2, "start": "2024-01"}
    body = {"name": "T", "config": {"instruments": ["E"], "start_date": "2024-01-01",
                                    "start_capital": "0", "savings_plans": [plan]}}  # fmt: skip
    r = client.post("/api/portfolios", json=body)
    assert r.status_code == 201, r.text
    return client, r.json()["portfolio_id"]


def test_rest_versions_ids_universe_and_rejections(tmp_path: Path) -> None:
    client, pid = api(tmp_path)
    url = f"/api/portfolios/{pid}/savings-plans"
    first = client.get(url).json()
    (v1,) = first["versions"]
    assert (v1["version"], v1["effective_from"], v1["reason"]) == (1, "2024-01-01", "initial")
    old = v1["plans"][0]
    assert (old["id"], old["instrument_id"]) == ("1", "E")
    new = {"instrument_id": "S", "amount": "25.50", "start": "2024-03", "pause_start": "2024-05"}

    def post(plans: list[dict[str, Any]], reason: str = "r") -> Response:
        r: Response = client.post(url, json={"reason": reason, "plans": plans})
        return r

    r = post([old, new])
    assert r.status_code == 201, r.text
    assert [p["id"] for p in r.json()["plans"]] == ["1", "2"]
    cfg = client.get(f"/api/portfolios/{pid}").json()["config"]
    assert cfg["instruments"] == ["E", "S"]  # the new instrument joined the universe
    # A removed plan's number is not given out again.
    assert post([old]).status_code == 201
    third = post([old, {**new, "instrument_id": "F"}]).json()
    assert [p["id"] for p in third["plans"]] == ["1", "3"]

    def detail(r: Response) -> str:
        return str(r.json()["detail"])

    assert detail(post(third["plans"])) == "sim.config_unchanged"
    assert detail(post([{**old, "id": "9"}])) == "sim.savings_plan_unknown:9"
    assert detail(post([old, old])).startswith("sim.invalid_config")
    assert detail(post([{**old, "amount": "0"}])).startswith("sim.invalid_config")
    assert detail(post([old], "   ")).startswith("sim.invalid_config")
    assert detail(post([{**new, "instrument_id": "U"}])) == "sim.currency_not_modelled:U"
    assert detail(post([{**new, "instrument_id": "Z"}])) == "sim.instrument_unknown:Z"
    assert post([]).status_code == 201  # stops saving
    assert client.get("/api/portfolios/nope/savings-plans").status_code == 404
    assert len(client.get(url).json()["versions"]) == 5


def test_rest_journal_names_the_plan(tmp_path: Path) -> None:
    client, pid = api(tmp_path)
    MarketStore(tmp_path).write_bars([Bar("E", JAN, D("10"), None, None, "t", "t:1")], NOW)
    engine = client.app.state.engine  # type: ignore[attr-defined]
    Simulator(LedgerService(engine), MarketStore(tmp_path), engine).advance(pid)
    journal = client.get(f"/api/portfolios/{pid}/journal").json()
    assert [(e["type"], e["causation_id"]) for e in journal] == [
        ("Deposit", "savings:1:2024-01"), ("Buy", "savings:1:2024-01")]  # fmt: skip


@pytest.mark.parametrize("lang", ["de", "en"])
def test_plan_decision_can_be_explained(tmp_path: Path, lang: str) -> None:
    w = plan_world(tmp_path, (ETF,))
    w.sim.advance("p", JAN)
    (run,) = runs(w)
    out = explain(w.engine, run, 1, w.ledger.events("p"), lang=lang)
    text_ = " ".join(s.text for s in out.sentences)
    expected = {
        "de": ("Sparplan-Ausführung", "Sparplan Nr.: 1"),
        "en": ("Savings-plan execution", "Savings plan no.: 1"),
    }[lang]
    assert all(e in text_ for e in expected), text_
    # Every number and date of the text is backed by a fact (the check an LLM text must pass).
    items = [{"text": s.text, "facts": list(s.facts)} for s in out.sentences]
    bad = validate_sentences(items, out.facts, {"E", "S"}, lang)
    assert {b["code"] for b in bad} <= {"no_citation"}, bad  # "no alternatives" cites nothing
