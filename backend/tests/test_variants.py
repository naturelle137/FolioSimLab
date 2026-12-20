"""Strategy variants: out-of-sample gates, adoption as a new version, recorded rejections.

Synthetic prices only (no network). Instrument AAA is a story that either holds up out of
sample or not; BBB is the benchmark and the steady one.
"""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DatabaseError

from foliosimlab.app import cli
from foliosimlab.app.db import make_engine, run_migrations
from foliosimlab.app.language import set_language
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.data.instruments import Instrument as Master
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.ports import Bar, InstrumentType
from foliosimlab.data.store import MarketStore
from foliosimlab.perf import metrics as perf_metrics
from foliosimlab.research import walkforward
from foliosimlab.research.benchmarks import BenchmarkRegistry
from foliosimlab.research.gates import register_gates
from foliosimlab.sim.config import DividendMode, SavingsPlan, SimConfig, WithdrawalPlan
from foliosimlab.sim.engine import Simulator
from foliosimlab.sim.versions import add_plan_version, list_versions
from foliosimlab.strategy.variants import (
    VariantError,
    adopt_variant,
    evaluate_variants,
    list_variant_decisions,
    parse_variants,
)
from foliosimlab.tax.fees import FeeProfile
from wf_support import BENCH_YAML, INSTRUMENTS, make_registry

walkforward_metrics = walkforward._metrics
START = date(2024, 1, 1)
DAYS = 130
CONFIG = """
grid: {"weights.AAA": ["0.6"]}
benchmark: {id: bbb, version: 1}
configured_at: "2024-04-01T00:00:00+00:00"
splits: {mode: expanding, train_size: 30, test_size: 20, purge: 2, embargo: 1}
"""
CHAMPION = {"kind": "target_weights", "weights": {"AAA": "0.05", "BBB": "0.05"}}


def prices(aaa_daily: list[D]) -> dict[str, list[D]]:
    """Closes for AAA and BBB (BBB +0.2 % per day), one per calendar day."""
    out: dict[str, list[D]] = {"AAA": [D(100)], "BBB": [D(50)]}
    for i in range(1, DAYS):
        out["AAA"].append((out["AAA"][-1] * (1 + aaa_daily[i])).quantize(D("0.0001")))
        out["BBB"].append((out["BBB"][-1] * D("1.002")).quantize(D("0.0001")))
    return out


def setup(
    tmp: Path, aaa_daily: list[D], **cashflows: Any
) -> tuple[Engine, MarketStore, BenchmarkRegistry]:
    registry = make_registry(tmp, BENCH_YAML)
    engine = make_engine(tmp)
    store = MarketStore(tmp)
    bars = [
        Bar(i, START + timedelta(days=n), close, None, None, "synthetic", f"s:{i}:{n}")
        for i, closes in prices(aaa_daily).items()
        for n, close in enumerate(closes)
    ]
    store.write_bars(bars, datetime(2024, 4, 1, tzinfo=UTC))
    ledger = LedgerService(engine)
    for inst in INSTRUMENTS.values():
        ledger.add_instrument(inst)
    sim = Simulator(ledger, store, engine)
    sim.create(
        "main", "main",
        SimConfig(("AAA", "BBB"), START, cashflows.pop("start_capital", D(1000)), strategy=CHAMPION,
                  **cashflows),
        datetime(2024, 1, 1, tzinfo=UTC),
    )  # fmt: skip
    sim.advance("main", START + timedelta(days=DAYS - 1))
    register_gates(engine)
    return engine, store, registry


# AAA rises strongly in the first 40 days, then falls: a variant leaning on AAA looks great
# in sample and loses out of sample.
IN_SAMPLE_ONLY = [D("0.01") if i < 40 else D("-0.005") for i in range(DAYS)]
# AAA stays flat while BBB keeps rising: a variant leaning on BBB wins in every test fold.
FLAT = [D(0)] * DAYS


def run(
    engine: Engine, store: MarketStore, registry: BenchmarkRegistry, config: str = CONFIG
) -> dict[str, Any]:
    return evaluate_variants(engine, store, INSTRUMENTS, registry, "main", parse_variants(config))


def test_variant_better_only_in_sample_is_rejected(tmp_path: Path) -> None:
    engine, store, registry = setup(tmp_path, IN_SAMPLE_ONLY)
    result = run(engine, store, registry)
    (v,) = result["variants"]
    assert D(v["in_sample_twr"]) > D(result["champion"]["in_sample_twr"])  # looks better ...
    assert not v["passed"] and v["gates"]["rank_ic"] is False  # ... but not out of sample
    assert not v["selected"]
    assert result["multiple_testing"]["n_trials"] == 1
    (d,) = list_variant_decisions(engine, "main")
    assert (d["outcome"], d["reason_key"], d["variant_id"]) == (
        "rejected", "variants.gates_failed", v["id"],
    )  # fmt: skip
    with pytest.raises(VariantError, match="gates_failed"):
        adopt_variant(engine, store, "main", result["id"], v["id"])
    assert len(list_versions(engine, "main")) == 1


def test_variant_better_out_of_sample_is_adopted_as_new_version(tmp_path: Path) -> None:
    engine, store, registry = setup(tmp_path, FLAT)
    cfg = CONFIG.replace('"weights.AAA": ["0.6"]', '"weights.BBB": ["0.2", "0.9", "0.95"]')
    before_versions = list_versions(engine, "main")
    ledger = LedgerService(engine)
    events_before = ledger.events("main")
    result = run(engine, store, registry, cfg)
    assert result["multiple_testing"]["n_trials"] == 3  # all three tried, count recorded
    assert sorted(v["passed"] for v in result["variants"]) == [False, True, True]
    (best,) = [v for v in result["variants"] if v["selected"]]
    assert best["params"] == {"weights.BBB": "0.95"}  # best mean fold score among the passers
    assert len(best["metrics"]["rank_ic"]) == 5  # five test folds, after fees and taxes
    assert best["gates"] == {"min_folds": True, "rank_ic": True, "turnover": True,
                             "drawdown": True}  # fmt: skip

    (weak,) = [v for v in result["variants"] if not v["passed"]]
    other = next(v for v in result["variants"] if v["passed"] and not v["selected"])
    with pytest.raises(VariantError, match="gates_failed"):
        adopt_variant(engine, store, "main", result["id"], weak["id"])
    with pytest.raises(VariantError, match="not_selected"):
        adopt_variant(engine, store, "main", result["id"], other["id"])

    done = adopt_variant(engine, store, "main", result["id"], best["id"])
    after = list_versions(engine, "main")
    assert after[:1] == before_versions  # history unchanged, one version appended
    assert [v.version for v in after] == [1, 2] and done["version"] == 2
    assert after[1].strategy["weights"] == {"AAA": "0.05", "BBB": "0.95"}
    assert after[1].effective_from == START + timedelta(days=DAYS)  # day after last_day
    assert result["id"] in after[1].reason and "3 variants tried" in after[1].reason
    assert ledger.events("main") == events_before  # the ledger is never modified
    outcomes = sorted(
        (d["variant_id"], d["outcome"]) for d in list_variant_decisions(engine, "main")
    )
    assert outcomes == sorted(
        [(best["id"], "adopted"), (other["id"], "rejected"), (weak["id"], "rejected")]
    )
    adopted = next(d for d in list_variant_decisions(engine, "main") if d["outcome"] == "adopted")
    assert adopted["config_version"] == 2 and adopted["gate_results"]["rank_ic"] is True
    with pytest.raises(VariantError, match="stale_evaluation"):  # base version moved on
        adopt_variant(engine, store, "main", result["id"], best["id"])


def test_records_are_immutable_and_gates_must_be_registered(tmp_path: Path) -> None:
    engine, store, registry = setup(tmp_path, IN_SAMPLE_ONLY)
    run(engine, store, registry)
    for table in ("variant_evaluation", "variant_decision"):
        with pytest.raises(DatabaseError, match="immutable"), engine.begin() as c:
            c.execute(text(f"DELETE FROM {table}"))
    with engine.begin() as c:
        c.execute(text("PRAGMA foreign_keys=OFF"))
    fresh = make_engine(tmp_path / "other")
    run_migrations(fresh)
    with pytest.raises(VariantError, match="not_simulated|unknown_portfolio"):
        run(fresh, store, registry)


def test_grid_limits_and_unknown_parameters(tmp_path: Path) -> None:
    engine, store, registry = setup(tmp_path, FLAT)
    many = CONFIG.replace('["0.6"]', '["0.4","0.5","0.6","0.7"]') + "max_variants: 3\n"
    with pytest.raises(VariantError, match="too_many:4>3"):
        run(engine, store, registry, many)
    with pytest.raises(VariantError, match="unknown_parameter:weights.CCC"):
        run(engine, store, registry, CONFIG.replace("weights.AAA", "weights.CCC"))
    with pytest.raises(VariantError, match="invalid"):  # weights summing above one
        run(engine, store, registry, CONFIG.replace('["0.6"]', '["0.96"]'))
    with pytest.raises(VariantError, match="future_data"):
        run(engine, store, registry, CONFIG + "calendar_end: 2030-01-01\n")


def test_cli_evaluate_and_adopt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    engine, _, _ = setup(tmp_path, FLAT)
    for i in ("AAA", "BBB"):
        InstrumentMaster(engine).upsert(Master(i, i, "EUR", InstrumentType.EQUITY))
    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(tmp_path))
    cfg = tmp_path / "variants.yaml"
    cfg.write_text(CONFIG.replace('"weights.AAA": ["0.6"]', '"weights.BBB": ["0.95"]'))
    out = tmp_path / "eval.json"
    assert cli.main(["strategy", "variants", "evaluate", "--portfolio", "main",
                     "--config", str(cfg), "--output", str(out)]) == 0  # fmt: skip
    result = json.loads(out.read_text())
    vid = result["variants"][0]["id"]
    assert cli.main(["strategy", "variants", "adopt", "--portfolio", "main",
                     "--evaluation", result["id"], "--variant", vid]) == 0  # fmt: skip
    assert "version 2" in capsys.readouterr().out
    assert cli.main(["strategy", "variants", "adopt", "--portfolio", "main",
                     "--evaluation", "nope", "--variant", vid]) == 1  # fmt: skip


# AAA rises 1 % a day with one fall of 20 % on 2024-03-05, the day the savings are paid in.
ONE_FALL = [D("-0.2") if i == 64 else D("0.01") for i in range(DAYS)]
SAVINGS = {"savings_amount": D(300), "savings_day": 5}
FREE_FEES = FeeProfile("free", free_savings_plans=True)
WITHDRAWAL = {"withdrawal": WithdrawalPlan(D(50), day=5, start="2024-02")}
ALL_GATES = {"min_folds": True, "rank_ic": True, "turnover": True, "drawdown": True}


def _distorted_metrics(series: Any, flows: Any) -> dict[str, str | None]:
    """The calculation up to report version 4: drawdown of the raw value series."""
    out = walkforward_metrics(series, flows)
    out["max_drawdown"] = str(perf_metrics.max_drawdown(series)[0])
    return out


def _judged(tmp: Path, cashflows: dict[str, Any]) -> dict[str, Any]:
    engine, store, registry = setup(tmp, ONE_FALL, fee_profile=FREE_FEES, **cashflows)
    (v,) = run(engine, store, registry)["variants"]
    return dict(v)


@pytest.mark.parametrize(
    "cashflows", [{}, SAVINGS, WITHDRAWAL], ids=["none", "savings", "withdrawal"]
)
def test_gates_judge_the_same_with_and_without_external_flows(
    tmp_path: Path, cashflows: dict[str, Any]
) -> None:
    v = _judged(tmp_path, cashflows)
    assert v["gates"] == {**ALL_GATES, "drawdown": False} and not v["passed"]


def test_old_calculation_passed_a_variant_that_now_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The deposit on the day of the fall hid it from the drawdown of the value series.
    monkeypatch.setattr(walkforward, "_metrics", _distorted_metrics)
    old = _judged(tmp_path, SAVINGS)
    assert old["gates"] == ALL_GATES and old["passed"]


def _store_old_evaluation(engine: Engine, version: int | None = None) -> None:
    """An evaluation as stored before a fix: a passing, selected variant, an older version."""
    result = {
        "portfolio_id": "main",
        "base_version": 1,
        "gate": {"version": 2, "hash": "0" * 64},
        "multiple_testing": {"n_trials": 1},
        "variants": [
            {"id": "v1", "passed": True, "selected": True, "gates": ALL_GATES,
             "strategy": {"kind": "target_weights", "weights": {"BBB": "0.5"}},
             "guardrails": {}},
        ],
    }  # fmt: skip
    if version is not None:
        result["report_version"] = version
    with engine.begin() as c:
        c.execute(
            text("INSERT INTO variant_evaluation VALUES ('old','main',1,'t',2,'h',1,:r)"),
            {"r": json.dumps(result)},
        )


PLAN = SavingsPlan("1", "BBB", D(25), 5, "2024-01")


@pytest.mark.parametrize(
    "cashflows",
    [
        SAVINGS,
        {"savings_plans": (PLAN,)},
        WITHDRAWAL,
        {"dividend_mode": DividendMode.PAYOUT},
        {"dividend_mode": DividendMode.SPLIT, "reinvest_share": D("0.5")},
    ],
    ids=["savings", "savings-plans", "withdrawal", "payout", "split"],
)
def test_old_evaluation_of_a_portfolio_with_external_flows_is_refused(
    tmp_path: Path, cashflows: dict[str, Any]
) -> None:
    engine, store, _ = setup(tmp_path, FLAT, **cashflows)
    _store_old_evaluation(engine)
    with pytest.raises(VariantError, match="variants.evaluation_outdated"):
        adopt_variant(engine, store, "main", "old", "v1")
    assert len(list_versions(engine, "main")) == 1
    assert list_variant_decisions(engine, "main") == []


def test_old_evaluation_is_refused_after_the_savings_plan_was_removed(tmp_path: Path) -> None:
    engine, store, _ = setup(tmp_path, FLAT, savings_plans=(PLAN,))
    _store_old_evaluation(engine)
    add_plan_version(engine, "main", START + timedelta(days=DAYS), "stop saving", ())
    with pytest.raises(VariantError, match="variants.evaluation_outdated"):
        adopt_variant(engine, store, "main", "old", "v1")


@pytest.mark.parametrize("version", [None, 5])
def test_old_evaluation_without_flows_and_fees_is_still_adoptable(
    tmp_path: Path, version: int | None
) -> None:
    engine, store, _ = setup(tmp_path, FLAT, fee_profile=FREE_FEES)
    _store_old_evaluation(engine, version)
    assert adopt_variant(engine, store, "main", "old", "v1")["version"] == 2


@pytest.mark.parametrize(
    "fees",
    [
        {},
        {"fee_profile": FeeProfile("venue", venue_fee=D("2"), free_savings_plans=True)},
        {"fee_profile": FeeProfile("percent", percent=D("0.001"), free_savings_plans=True)},
    ],
    ids=["example-profile", "venue-fee", "percent"],
)
def test_evaluation_without_first_day_costs_is_refused(
    tmp_path: Path, fees: dict[str, Any]
) -> None:
    engine, store, _ = setup(tmp_path, FLAT, **fees)
    _store_old_evaluation(engine, 5)
    with pytest.raises(VariantError, match="variants.evaluation_outdated"):
        adopt_variant(engine, store, "main", "old", "v1")
    assert len(list_versions(engine, "main")) == 1


@pytest.mark.parametrize(
    "cashflows", [{"start_capital": D(0), **SAVINGS}, WITHDRAWAL], ids=["empty-start", "withdrawal"]
)
def test_evaluation_without_the_costs_of_an_empty_opening_is_refused(
    tmp_path: Path, cashflows: dict[str, Any]
) -> None:
    engine, store, _ = setup(tmp_path, FLAT, **cashflows)
    _store_old_evaluation(engine, 6)
    with pytest.raises(VariantError, match="variants.evaluation_outdated"):
        adopt_variant(engine, store, "main", "old", "v1")


@pytest.mark.parametrize(
    "config",
    [{}, SAVINGS, {"start_capital": D(0), "fee_profile": FREE_FEES, **SAVINGS}],
    ids=["capital", "capital-and-savings", "empty-start-free-fees"],
)
def test_evaluation_of_version_6_stays_adoptable_where_figures_cannot_differ(
    tmp_path: Path, config: dict[str, Any]
) -> None:
    engine, store, _ = setup(tmp_path, FLAT, **config)
    _store_old_evaluation(engine, 6)
    assert adopt_variant(engine, store, "main", "old", "v1")["version"] == 2


def test_new_evaluation_of_a_portfolio_with_savings_is_adoptable(tmp_path: Path) -> None:
    engine, store, registry = setup(tmp_path, FLAT, savings_amount=D(50), savings_day=5)
    cfg = CONFIG.replace('"weights.AAA": ["0.6"]', '"weights.BBB": ["0.5"]')
    result = run(engine, store, registry, cfg)
    assert result["report_version"] == 9
    (v,) = result["variants"]
    assert adopt_variant(engine, store, "main", result["id"], v["id"])["version"] == 2


@pytest.mark.parametrize(
    ("lang", "words"),
    [("de", "neu auswerten"), ("en", "evaluate the variants again")],
)
def test_cli_explains_an_outdated_evaluation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    lang: str,
    words: str,
) -> None:
    engine, _, _ = setup(tmp_path, FLAT, **SAVINGS)
    _store_old_evaluation(engine)
    set_language(engine, lang)
    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(tmp_path))
    assert cli.main(["strategy", "variants", "adopt", "--portfolio", "main",
                     "--evaluation", "old", "--variant", "v1"]) == 1  # fmt: skip
    err = capsys.readouterr().err
    assert "variants.evaluation_outdated: " in err and words in err
