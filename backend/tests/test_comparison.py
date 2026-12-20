"""Multi-agent comparison report: golden test on synthetic portfolios, hand-computed in comments."""

import json
from datetime import UTC, date, datetime
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from foliosimlab.app import cli
from foliosimlab.app.ledger_service import encode_event
from foliosimlab.app.server import create_app
from foliosimlab.data.instruments import Instrument as MasterInstrument
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.ports import InstrumentType as DataType
from foliosimlab.decisions.records import list_decisions
from foliosimlab.research import benchmarks as bench_module
from foliosimlab.research.benchmarks import BenchmarkError, BenchmarkRef, BenchmarkRegistry
from foliosimlab.research.comparison import (
    ComparisonError,
    build_comparison,
    render_html,
    render_markdown,
    write_report,
)
from foliosimlab.sim.config import SimConfig
from foliosimlab.strategy.base import Proposal, Side
from foliosimlab.strategy.factory import make_strategy as real_make_strategy
from test_sim import NOW, Scripted, World, bars, world

D1, D2, D3 = date(2021, 3, 1), date(2021, 4, 1), date(2021, 5, 3)
GENERATED = datetime(2021, 6, 1, tzinfo=UTC)
BENCH = """
benchmarks:
  - {id: syn-s, version: 1, kind: single_instrument, instruments: [S],
     rebalancing: cashflow, currency: EUR}
"""
IDS = ["active", "passive", "cautious"]


def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[World, BenchmarkRegistry]:
    """S costs 10, 25, 25 on D1..D3. Three agents with 10 000 start capital:

    ``active``   buys 2000 on D1 and sells 100 shares on D2 (scripted);
    ``passive``  invests everything on D1 and keeps it;
    ``cautious`` core/satellite, core weight 0.9, satellite T without prices: invests 90 % on
    D1 and holds (does nothing) on the later decision days D2 and D3.
    """
    w = world(tmp_path, ("S", "T"))
    bars(w, "S", {D1: "10.00", D2: "25.00", D3: "25.00"})
    script = {
        D1: [Proposal("S", Side.BUY, amount=D("2000"))],
        D2: [Proposal("S", Side.SELL, quantity=D("100"))],
    }
    monkeypatch.setattr(
        "foliosimlab.sim.engine.make_strategy",
        lambda spec: Scripted(script) if spec["kind"] == "scripted" else real_make_strategy(spec),
    )
    specs: dict[str, tuple[tuple[str, ...], dict[str, Any]]] = {
        "active": (("S",), {"kind": "scripted"}),
        "passive": (("S",), {"version": 1, "kind": "passive", "instrument": "S"}),
        "cautious": (("S", "T"), {"version": 1, "kind": "core_satellite", "core": "S",
                                  "core_weight": "0.9", "satellites": ["T"]}),
    }  # fmt: skip
    for pid, (instruments, spec) in specs.items():
        w.sim.create(pid, pid, SimConfig(instruments, D1, D("10000"), strategy=spec), NOW)
        w.sim.advance(pid)
    file = tmp_path / "benchmarks.yaml"
    file.write_text(BENCH, encoding="utf-8")
    registry = BenchmarkRegistry(w.engine, file)
    registry.register(datetime(2021, 1, 1, tzinfo=UTC))
    return w, registry


def report(w: World, registry: BenchmarkRegistry, ids: list[str] | None = None,
           **kw: Any) -> dict[str, Any]:  # fmt: skip
    return build_comparison(
        w.engine, w.store, registry, ids or IDS, [BenchmarkRef("syn-s", 1)], now=GENERATED, **kw
    )


def dump(w: World) -> dict[str, Any]:
    with w.engine.connect() as c:
        snaps = c.execute(text("SELECT * FROM valuation_snapshot ORDER BY portfolio_id, day")).all()
        versions = c.execute(text("SELECT * FROM strategy_config_version")).all()
    return {
        "events": [(p, encode_event(e)) for p in IDS for e in w.ledger.events(p)],
        "decisions": [list_decisions(w.engine, p) for p in IDS],
        "snaps": snaps, "versions": versions, "state": [w.ledger.state(p).to_dict() for p in IDS],
    }  # fmt: skip


def by_id(r: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {e["id"]: e for e in (*r["agents"], *r["benchmarks"])}


def test_golden_report_matches_hand_computed_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w, registry = setup(tmp_path, monkeypatch)
    before = dump(w)
    r = report(w, registry, counterfactual_from=D2)
    assert r["period"] == {"start": "2021-03-01", "end": "2021-05-03"}
    assert r["conditions"] == {"reference_portfolio": "active", "benchmark_capital": "10000",
                               "identical": True, "differences": []}  # fmt: skip
    e = by_id(r)
    # active: buy fee 1.00, 1999/10 = 199.9 sh; D1 value 8000 + 1999 = 9999.00. D2: sell 100 @ 25,
    # cost 1000.50 incl. buy fee, proceeds 2499 after sell fee, gain 1498.50 - 801 allowance =
    # 697.50: KapESt 174.38 + Soli 9.59 = 183.97, fee 1.00; cash
    # 10315.03 + 99.9 sh * 25 = 12812.53 (D2 and D3). TWR = 12812.53 / 10000 - 1
    # (the period starts on the first day, so the buy fee counts).
    a = e["active"]
    assert (a["start_value"], a["final_value"]) == ("9999.00", "12812.53")
    assert a["metrics"]["twr"] == "0.2812530000"
    assert (a["metrics"]["fees"], a["metrics"]["taxes"]) == ("2.00", "183.97")
    assert a["decisions"] == {
        "total": 2, "do_nothing": 0,
        "by_type": [{"kind": "proposal", "outcome": "executed", "count": 2}],
    }  # fmt: skip
    # Do nothing from D2: 8000 cash + 199.9 sh * 25 = 12997.50, no tax, fee 1.00 -> +184.97.
    cf = a["counterfactual"]
    assert (cf["status"], cf["fork_date"], cf["matches_period"]) == ("ok", "2021-04-01", True)
    assert (cf["final_value"], cf["do_nothing_final_value"]) == ("12812.53", "12997.50")
    assert cf["deltas"]["final_value"] == "184.97"
    assert (cf["deltas"]["taxes"], cf["deltas"]["fees"]) == ("-183.97", "-1.00")
    # passive and the registered benchmark: all in on D1, fee 1.00, 9999 / 10 = 999.9 sh ->
    # 9999.00 on D1, 999.9 * 25 = 24997.50 from D2; TWR 24997.50 / 10000 - 1 = 1.49975.
    for key in ("passive", "syn-s@1"):
        x = e[key]
        assert (x["start_value"], x["final_value"]) == ("9999.00", "24997.50")
        assert x["metrics"]["twr"] == "1.4997500000"
        assert (x["metrics"]["fees"], x["metrics"]["taxes"]) == ("1.00", "0")
        assert x["rank"] == 1  # equal TWR, equal rank
    assert e["syn-s@1"]["kind"] == "benchmark" and len(e["syn-s@1"]["content_hash"]) == 64
    assert e["passive"]["decisions"]["by_type"] == [
        {"kind": "proposal", "outcome": "executed", "count": 1},
        {"kind": "strategy", "outcome": "decided", "count": 1},
    ]  # fmt: skip
    assert e["passive"]["counterfactual"]["deltas"]["final_value"] == "0.00"
    # cautious: D1 buys 8999 (fee 1.00): 899.9 sh + 1000 cash = 9999.00; D2: 899.9 * 25 + 1000 =
    # 23497.50; TWR 23497.50 / 10000 - 1. Holds on D2 and D3: two "do nothing" decisions.
    c = e["cautious"]
    assert (c["final_value"], c["metrics"]["twr"]) == ("23497.50", "1.3497500000")
    assert c["decisions"]["do_nothing"] == 2 and c["decisions"]["total"] == 4
    assert c["decisions"]["by_type"] == [
        {"kind": "proposal", "outcome": "executed", "count": 1},
        {"kind": "strategy", "outcome": "decided", "count": 1},
        {"kind": "strategy", "outcome": "hold", "count": 2},
    ]  # fmt: skip
    assert (c["crisis"]["triggers"], c["variants"]) == (0, [])
    assert [e[k]["rank"] for k in ("active", "cautious")] == [4, 3]
    assert r["disclaimer"].endswith("not investment advice.")
    assert dump(w) == before  # the original ledger and decisions are untouched
    assert report(w, registry, counterfactual_from=D2) == r  # deterministic


def test_period_inside_the_history_excludes_what_the_start_value_contains(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w, registry = setup(tmp_path, monkeypatch)
    r = report(w, registry, start=D2)
    e = by_id(r)
    # From D2 on, the sale (D2) is already in the start value 12812.53: nothing else happens.
    a = e["active"]
    assert (a["start_value"], a["final_value"]) == ("12812.53", "12812.53")
    assert (a["metrics"]["twr"], a["metrics"]["fees"], a["metrics"]["taxes"]) == (
        "0E-10", "0", "0")  # fmt: skip
    assert a["decisions"]["total"] == 0
    # The benchmark starts with that value on D2: 12812.53 - fee 1.00 = 12811.53 at 25.
    assert r["conditions"]["benchmark_capital"] == "12812.53"
    b = e["syn-s@1"]
    assert (b["start_value"], b["final_value"], b["metrics"]["fees"]) == (
        "12811.53", "12811.53", "1.00")  # fmt: skip
    # The counterfactual defaults to the period start D2 and agrees with the golden test.
    assert a["counterfactual"]["fork_date"] == "2021-04-01"
    assert a["counterfactual"]["deltas"]["final_value"] == "184.97"


def test_differing_conditions_are_flagged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    w, registry = setup(tmp_path, monkeypatch)
    cfg = SimConfig(("S",), D1, D("10000"), D("100"), strategy={"kind": "hold"}, joint=True)
    w.sim.create("saver", "saver", cfg, NOW)
    w.sim.advance("saver")
    r = build_comparison(w.engine, w.store, registry, ["active", "saver"], now=GENERATED)
    assert r["conditions"]["identical"] is False
    assert r["conditions"]["differences"] == [
        {"portfolio_id": "saver", "field": "savings_amount"},
        {"portfolio_id": "saver", "field": "joint"},
    ]  # fmt: skip
    assert "benchmark_capital" in r["conditions"] and r["benchmarks"] == []


def test_impossible_requests_raise_visible_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w, registry = setup(tmp_path, monkeypatch)
    for ids in ([], ["active", "active"]):
        with pytest.raises(ComparisonError, match="comparison.invalid_portfolios"):
            build_comparison(w.engine, w.store, registry, ids)
    with pytest.raises(KeyError):
        build_comparison(w.engine, w.store, registry, ["zzz"])
    for start, end in ((date(2021, 2, 1), None), (None, date(2021, 6, 1)), (D3, D2)):
        with pytest.raises(ComparisonError, match="comparison.period_not_covered"):
            report(w, registry, start=start, end=end)
    with pytest.raises(BenchmarkError):
        build_comparison(w.engine, w.store, registry, IDS, [BenchmarkRef("nope", 1)])
    # A counterfactual that cannot be replayed is reported, never estimated.
    r = report(w, registry, counterfactual_from=date(2021, 7, 1))
    assert by_id(r)["active"]["counterfactual"] == {
        "status": "not_available", "reason": "counterfactual.fork_outside_history"}  # fmt: skip


def test_benchmark_without_data_in_the_period_is_marked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w, registry = setup(tmp_path, monkeypatch)
    bars(w, "T", {D1: "10.00"})  # the benchmark universe ends long before the period does
    (tmp_path / "benchmarks.yaml").write_text(BENCH.replace("syn-s", "syn-t").replace("[S]", "[T]"))
    registry = BenchmarkRegistry(w.engine, tmp_path / "benchmarks.yaml")
    registry.register(datetime(2021, 1, 2, tzinfo=UTC))
    b = by_id(build_comparison(w.engine, w.store, registry, ["active"],
                               [BenchmarkRef("syn-t", 1)], now=GENERATED))["syn-t@1"]  # fmt: skip
    assert (b["status"], b["metrics"], b["final_value"], b["rank"]) == (
        "data_missing",
        None,
        None,
        None,
    )


def test_export_writes_german_markdown_and_html_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w, registry = setup(tmp_path, monkeypatch)
    r = report(w, registry, counterfactual_from=D2)
    files = write_report(r, tmp_path)
    assert {k: p.parent for k, p in files.items()} == dict.fromkeys(
        ("json", "md", "html"), tmp_path / "reports" / "comparison")  # fmt: skip
    assert write_report(r, tmp_path) == files
    assert json.loads(files["json"].read_text(encoding="utf-8")) == r
    md = files["md"].read_text(encoding="utf-8")
    assert md == render_markdown(r)
    assert md.startswith("# Vergleichsbericht\n")
    assert "Zeitraum: 2021-03-01 – 2021-05-03" in md
    assert "| 4 | active | Depot | scripted | ok | 28.13 % |" in md
    assert "| 1 | syn-s | Benchmark | target_weights | ok | 149.98 % |" in md
    assert "| active | 2 | 0 | 0 | 0 | +184.97 |" in md  # decisions, do nothing, crisis, variants
    assert "| cautious | 4 | 2 | 0 | 0 | +0.00 |" in md
    assert "| cautious | Strategie | nichts getan | 2 |" in md
    page = files["html"].read_text(encoding="utf-8")
    assert page == render_html(r)
    assert page.startswith("<!doctype html>") and "var(--color-surface)" in page
    assert '<th scope="col">Rang</th>' in page and "keine Anlageberatung" in page


def test_adopted_variants_and_crisis_records_in_the_period(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w, registry = setup(tmp_path, monkeypatch)
    with w.engine.begin() as c:  # a crisis record on D2 and a variant adopted from D3
        c.execute(
            text("INSERT INTO decision (id, portfolio_id, day, ordinal, kind, strategy_ref, "
                 "outcome, reason_key, payload, config_version) VALUES "
                 "('c1','passive','2021-04-01',9,'crisis','x','decided',NULL,'{\"level\":\"act\"}',1)")
        )  # fmt: skip
        c.execute(text("INSERT INTO strategy_config_version VALUES "
                       "('passive',2,'2021-05-03','2021-05-02','variant','{}','{}')"))  # fmt: skip
        c.execute(
            text("INSERT INTO variant_evaluation VALUES "
                 "('ev1','passive',1,'2021-05-02',1,'h',1,'{}')")
        )  # fmt: skip
        c.execute(
            text("INSERT INTO variant_decision VALUES "
                 "('vd1','ev1','passive','v1','adopted',NULL,'{}',2,'2021-05-02')")
        )  # fmt: skip
    p = by_id(report(w, registry))["passive"]
    assert p["crisis"]["triggers"] == 1 and p["crisis"]["by_level"] == {"act": 1}
    assert p["crisis"]["events"] == [{"day": "2021-04-01", "level": "act", "outcome": "decided"}]
    assert p["variants"] == [{"evaluation_id": "ev1", "variant_id": "v1", "config_version": 2,
                              "effective_from": "2021-05-03"}]  # fmt: skip
    # A variant effective after the period is not part of it.
    q = by_id(report(w, registry, end=D2))["passive"]
    assert q["variants"] == []


def test_rest_endpoint_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    w, registry = setup(tmp_path, monkeypatch)
    monkeypatch.setattr(bench_module, "DEFINITIONS_FILE", tmp_path / "benchmarks.yaml")
    InstrumentMaster(w.engine).upsert(MasterInstrument("S", "Test S", "EUR", DataType.EQUITY))
    client = TestClient(create_app(tmp_path))
    body = {"portfolio_ids": IDS, "benchmarks": [{"id": "syn-s", "version": 1}], "export": True}
    ok = client.post("/api/comparison", json=body)
    assert ok.status_code == 200
    out = ok.json()
    assert [a["id"] for a in out["report"]["agents"]] == IDS
    assert [a["id"] for a in out["report"]["benchmarks"]] == ["syn-s@1"]
    assert all((tmp_path / rel).is_file() for rel in out["files"].values())
    assert out["files"]["html"].startswith("reports/comparison/")
    assert client.post("/api/comparison", json={**body, "export": False}).json()["files"] is None
    for payload, code, detail in (
        ({**body, "portfolio_ids": ["zzz"]}, 404, "sim.portfolio_unknown"),
        ({**body, "portfolio_ids": ["active", "active"]}, 422, "comparison.invalid_portfolios"),
        ({**body, "start": "2020-01-01"}, 422, "comparison.period_not_covered"),
        ({**body, "benchmarks": [{"id": "nope", "version": 1}]}, 422,
         "comparison.benchmark_unavailable"),
    ):  # fmt: skip
        r = client.post("/api/comparison", json=payload)
        assert (r.status_code, r.json()["detail"]) == (code, detail)
    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(tmp_path))
    argv = ["research", "compare", "--portfolio", "active", "--portfolio", "passive",
            "--benchmark", "syn-s@1"]  # fmt: skip
    assert cli.main(argv) == 0
    paths = json.loads(capsys.readouterr().out)
    assert Path(paths["md"]).is_file() and Path(paths["html"]).is_file()
    assert cli.main([*argv, "--start", "2020-01-01"]) == 1
    assert cli.main(["research", "compare", "--portfolio", "zzz"]) == 1
