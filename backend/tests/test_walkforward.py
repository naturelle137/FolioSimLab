"""Walk-forward splits (hand-checked on a synthetic calendar) and an end-to-end run."""

import json
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from foliosimlab.app import cli
from foliosimlab.app.db import make_engine, run_migrations
from foliosimlab.perf import metrics
from foliosimlab.research import benchmarks
from foliosimlab.research.walkforward import (
    Mode,
    SplitSpec,
    _metrics,
    make_folds,
    parse_spec,
    report_json,
    run_walkforward,
)
from wf_support import (
    BENCH_YAML,
    CONFIG,
    INSTRUMENTS,
    constant_bars,
    load_bars,
    make_registry,
)


def test_expanding_boundaries_purge_and_embargo() -> None:
    # n=20 samples 0..19; train_size 6, test 4, purge 2, embargo 1.
    folds = make_folds(20, SplitSpec(Mode.EXPANDING, 6, 4, purge=2, embargo=1))
    assert [f.test for f in folds] == [(6, 7, 8, 9), (10, 11, 12, 13), (14, 15, 16, 17)]
    # Fold 0: candidates 0..5, purge drops i with i+2 >= 6 -> 4, 5.
    assert (folds[0].train, folds[0].purged, folds[0].embargoed) == ((0, 1, 2, 3), 2, 0)
    # Fold 1: candidates 0..9 minus embargo {10}->none (test0 ends 9, embargo = 10, outside);
    # purge drops 8, 9.
    assert folds[1].train == tuple(range(8)) and folds[1].purged == 2
    # Fold 2: embargo of test0 = {10}, test1 = {14}; candidates 0..13 minus {10} ->
    # purge drops 12, 13 -> 0..9, 11.
    assert folds[2].train == (*range(10), 11)
    assert (folds[2].purged, folds[2].embargoed) == (2, 1)  # 11 is kept, 12 and 13 purged


def test_rolling_window_and_step() -> None:
    folds = make_folds(12, SplitSpec(Mode.ROLLING, 4, 2, step=3))
    assert [(f.train, f.test) for f in folds] == [
        ((0, 1, 2, 3), (4, 5)),
        ((3, 4, 5, 6), (7, 8)),
        ((6, 7, 8, 9), (10, 11)),
    ]


def test_too_short_calendar_has_no_folds() -> None:
    assert make_folds(5, SplitSpec(Mode.EXPANDING, 4, 2)) == []


@given(
    n=st.integers(1, 120),
    mode=st.sampled_from(Mode),
    train=st.integers(1, 30),
    test=st.integers(1, 15),
    step=st.none() | st.integers(1, 20),
    purge=st.integers(0, 10),
    embargo=st.integers(0, 10),
)
def test_train_never_overlaps_test_or_its_labels(
    n: int, mode: Mode, train: int, test: int, step: int | None, purge: int, embargo: int
) -> None:
    spec = SplitSpec(mode, train, test, step, purge, embargo)
    folds = make_folds(n, spec)
    for f in folds:
        assert set(f.train).isdisjoint(f.test)
        assert all(i + purge < f.test[0] for i in f.train)  # label horizon clear of the test
        for prev in folds[: f.index]:
            gap = range(prev.test[-1] + 1, prev.test[-1] + 1 + embargo)
            assert set(f.train).isdisjoint(gap)
        assert f.test[-1] < n


def test_two_folds_end_to_end_and_reproducible(tmp_path: Path) -> None:
    spec = parse_spec(CONFIG)
    store = load_bars(tmp_path / "data")
    reg = make_registry(tmp_path / "reg")
    a = run_walkforward(spec, store, INSTRUMENTS, reg)
    reg2 = make_registry(tmp_path / "reg2")
    b = run_walkforward(parse_spec(CONFIG), load_bars(tmp_path / "data2"), INSTRUMENTS, reg2)
    assert report_json(a) == report_json(b)  # same input -> identical report
    assert len(a["folds"]) == 2
    f0, f1 = a["folds"]
    # 65 weekdays 2024-01-01..2024-03-29; test windows are samples 30..44 and 45..59.
    assert (f0["test_start"], f0["test_end"]) == ("2024-02-12", "2024-03-01")
    assert (f1["test_start"], f1["test_end"]) == ("2024-03-04", "2024-03-22")
    # Fold 0 train: samples 0..29 minus the purged 28, 29 (labels reach 2 days ahead).
    assert f0["train_segments"] == [["2024-01-01", "2024-02-07"]]
    assert (f0["train_samples"], f0["purged"], f0["embargoed"]) == (28, 2, 0)
    # Fold 1: samples 0..44 minus the embargo after test 0 (sample 45, outside) and purge 43, 44.
    assert f1["train_samples"] == 43
    assert f1["train_segments"] == [["2024-01-01", "2024-02-28"]]
    for fold in a["folds"]:
        assert fold["strategy"]["status"] == fold["benchmark"]["status"] == "ok"
        assert D(fold["strategy"]["metrics"]["twr"]) != 0
    assert a["aggregate"]["twr"]["n"] == 2
    assert a["aggregate"]["excess_twr_vs_benchmark"]["n"] == 2
    assert len(a["config_hash"]) == 64
    assert a["benchmark"]["id"] == "bbb" and a["benchmark"]["version"] == 1
    assert a["benchmark"]["hash"] == reg.get(spec.benchmark).content_hash  # type: ignore[union-attr]
    # A different split changes the hash.
    other = parse_spec(CONFIG.replace("purge: 2", "purge: 3"))
    assert run_walkforward(other, store, INSTRUMENTS, reg)["config_hash"] != a["config_hash"]


FREE_FEES = (
    'name: free, flat: "0", percent: "0", minimum: "0", savings_plan_flat: "0",'
    ' savings_plan_percent: "0", free_savings_plans: true'
)
FLOWS_CONFIG = """
sim:
  instruments: [AAA, BBB]
  start_capital: 1000
  fee_profile: {FREE}
  strategy: {kind: target_weights, weights: {AAA: "0.05", BBB: "0.05"}}
  FLOWS
benchmark: {id: bbb, version: 1}
configured_at: "2024-04-01T00:00:00+00:00"
splits: {mode: expanding, train_size: 30, test_size: 20, purge: 2, embargo: 1}
"""


@pytest.mark.parametrize(
    "flows",
    [
        "savings_amount: 300\n  savings_day: 20",
        'savings_plans: [{id: "1", instrument_id: AAA, amount: "50", day: 5, start: "2024-01"},'
        ' {id: "2", instrument_id: BBB, amount: "70", day: 20, start: "2024-01"}]',
        'withdrawal: {amount: "100", day: 5, start: "2024-02"}',
    ],
    ids=["savings", "savings-plans", "withdrawal"],
)
def test_external_flows_are_not_performance(tmp_path: Path, flows: str) -> None:
    store = constant_bars(tmp_path / "data", {"AAA": [D(100)] * 90, "BBB": [D(50)] * 90})
    spec = parse_spec(FLOWS_CONFIG.replace("FLOWS", flows).replace("FREE", FREE_FEES))
    report = run_walkforward(spec, store, INSTRUMENTS, make_registry(tmp_path / "reg"))
    assert report["report_version"] == 7 and len(report["folds"]) == 3
    for fold in report["folds"]:
        for key in ("strategy", "benchmark"):
            m = fold[key]["metrics"]
            assert D(m["cagr"]) == D(m["max_drawdown"]) == D(m["twr"]) == 0, (key, fold["index"])
    assert D(report["aggregate"]["cagr"]["mean"]) == 0


def test_drawdown_of_a_fall_on_a_deposit_day_is_flow_neutral(tmp_path: Path) -> None:
    # Fold from 2024-01-31: 1000 EUR buy 10 AAA at 100. On 2024-02-05 AAA falls to 80 and 500 EUR
    # are paid in: value 800 + 500 = 1300, return (1300 - 500) / 1000 - 1 = -20 %. Then flat.
    closes = [D(100)] * 35 + [D(80)] * 15
    store = constant_bars(tmp_path / "data", {"AAA": closes, "BBB": [D(50)] * 50})
    config = """
sim:
  instruments: [AAA, BBB]
  start_capital: 1000
  savings_amount: 500
  savings_day: 5
  fee_profile: {FREE}
  strategy: {kind: target_weights, weights: {AAA: "1"}}
benchmark: {id: bbb, version: 1}
configured_at: "2024-04-01T00:00:00+00:00"
splits: {mode: expanding, train_size: 30, test_size: 20}
"""
    spec = parse_spec(config.replace("FREE", FREE_FEES))
    report = run_walkforward(spec, store, INSTRUMENTS, make_registry(tmp_path / "reg"))
    (fold,) = report["folds"]
    m = fold["strategy"]["metrics"]
    assert fold["test_start"] == "2024-01-31" and D(m["twr"]) == D("-0.2")
    assert D(m["max_drawdown"]) == D("-0.2")  # the raw value only ever rose: it showed 0
    # 2024-01-31 .. 2024-02-19 is 19 days: 0.8 ** (365 / 19) - 1
    assert D(m["cagr"]) == (D("0.8") ** (D(365) / 19) - 1).quantize(D("0.0000000001"))


def test_metrics_without_flows_equal_those_of_the_value_series() -> None:
    values = ["1000", "1013.37", "987.01", "987.01", "1101.99"]
    series = [(date(2024, 1, 1 + n), D(v)) for n, v in enumerate(values)]
    m = _metrics(series, [])
    assert m["cagr"] == str(metrics.cagr(series))
    assert m["max_drawdown"] == str(metrics.max_drawdown(series)[0])


def test_missing_instrument_and_short_calendar(tmp_path: Path) -> None:
    store = load_bars(tmp_path)
    reg = make_registry(tmp_path / "reg")
    with pytest.raises(ValueError, match="not available"):
        run_walkforward(parse_spec(CONFIG), store, {"AAA": INSTRUMENTS["AAA"]}, reg)
    big = parse_spec(CONFIG.replace("train_size: 30", "train_size: 200"))
    with pytest.raises(ValueError, match="too short"):
        run_walkforward(big, store, INSTRUMENTS, reg)


def test_floats_in_config_stay_exact() -> None:
    spec = parse_spec(CONFIG.replace("start_capital: 1000", "start_capital: 1000.10"))
    assert spec.sim.start_capital == D("1000.10")


def test_cli_prints_a_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                             capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    from foliosimlab.data.instruments import Instrument as Master
    from foliosimlab.data.instruments import InstrumentMaster
    from foliosimlab.data.ports import InstrumentType as DataType

    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(tmp_path))
    engine = make_engine(tmp_path)
    run_migrations(engine)
    for i in ("AAA", "BBB"):
        InstrumentMaster(engine).upsert(Master(i, i, "EUR", DataType.EQUITY))
    load_bars(tmp_path)
    bench_file = tmp_path / "b.yaml"
    bench_file.write_text(BENCH_YAML, encoding="utf-8")
    monkeypatch.setattr(benchmarks, "DEFINITIONS_FILE", bench_file)
    assert cli.main(["research", "benchmarks", "register"]) == 0
    assert "bbb@1" in capsys.readouterr().out
    cfg = tmp_path / "wf.yaml"
    # the benchmark was registered just now: configure the run after that
    cfg.write_text(CONFIG.replace("2024-04-01", "2099-01-01"), encoding="utf-8")
    out = tmp_path / "report.json"
    assert cli.main(["research", "walkforward", "--config", str(cfg), "--output", str(out)]) == 0
    assert len(json.loads(out.read_text())["folds"]) == 2
    assert cli.main(["research", "walkforward", "--config", str(tmp_path / "nope.yaml")]) == 1
    assert "foliosimlab research" in capsys.readouterr().err


def _snapshot(data: Path) -> str:
    from datetime import date

    from foliosimlab.research.features import build_snapshot

    days = [date(2024, 2, 1), date(2024, 3, 1)]
    return build_snapshot(data, ["AAA", "BBB"], days, ["ret_1m", "vol_60d"]).snapshot_id


def _with_snapshot(sid: str) -> str:
    return CONFIG + f'feature_snapshot: "{sid}"\n'


def test_report_references_snapshot_and_is_reproducible(tmp_path: Path) -> None:
    store = load_bars(tmp_path / "data")
    sid = _snapshot(tmp_path / "data")
    reg = make_registry(tmp_path / "reg")
    a = run_walkforward(parse_spec(_with_snapshot(sid)), store, INSTRUMENTS, reg)
    b = run_walkforward(parse_spec(_with_snapshot(sid)), store, INSTRUMENTS, reg)
    assert report_json(a) == report_json(b)
    feats = [{"name": "ret_1m", "version": 1}, {"name": "vol_60d", "version": 1}]
    assert a["report_version"] == 7
    assert a["feature_snapshot"] == {"snapshot_id": sid, "features": feats}
    assert all(f["snapshot_id"] == sid and f["features"] == feats for f in a["folds"])
    assert a["spec"]["feature_snapshot"] == sid
    plain = run_walkforward(parse_spec(CONFIG), store, INSTRUMENTS, reg)
    assert plain["feature_snapshot"] is None and "snapshot_id" not in plain["folds"][0]
    assert plain["config_hash"] != a["config_hash"]  # the snapshot id is part of the hash


def test_missing_snapshot_is_an_error(tmp_path: Path) -> None:
    store = load_bars(tmp_path / "data")
    reg = make_registry(tmp_path / "reg")
    with pytest.raises(ValueError, match="not found"):
        run_walkforward(parse_spec(_with_snapshot("0" * 64)), store, INSTRUMENTS, reg)


def test_tampered_manifest_is_an_error(tmp_path: Path) -> None:
    store = load_bars(tmp_path / "data")
    sid = _snapshot(tmp_path / "data")
    reg = make_registry(tmp_path / "reg")
    mpath = tmp_path / "data" / "features" / f"{sid}.manifest.json"
    manifest = json.loads(mpath.read_text())
    manifest["feature_versions"]["ret_1m"] = 2
    mpath.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="altered"):
        run_walkforward(parse_spec(_with_snapshot(sid)), store, INSTRUMENTS, reg)
    mpath.unlink()
    with pytest.raises(ValueError, match="manifest unreadable"):
        run_walkforward(parse_spec(_with_snapshot(sid)), store, INSTRUMENTS, reg)


def test_tampered_snapshot_rows_are_an_error(tmp_path: Path) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    store = load_bars(tmp_path / "data")
    sid = _snapshot(tmp_path / "data")
    reg = make_registry(tmp_path / "reg")
    path = tmp_path / "data" / "features" / f"{sid}.parquet"
    table = pq.read_table(path)
    reasons = table.column("reason").to_pylist()
    reasons[0] = "edited"
    pq.write_table(table.set_column(table.schema.get_field_index("reason"), "reason",
                                    pa.array(reasons)), path)  # fmt: skip
    with pytest.raises(ValueError, match="altered"):
        run_walkforward(parse_spec(_with_snapshot(sid)), store, INSTRUMENTS, reg)
