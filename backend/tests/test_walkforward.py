"""Walk-forward splits (hand-checked on a synthetic calendar) and an end-to-end run."""

import csv
import json
from datetime import UTC, date, datetime
from decimal import Decimal as D
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from foliosimlab.app import cli
from foliosimlab.core.instruments import Instrument, InstrumentType
from foliosimlab.data.ports import Bar
from foliosimlab.data.store import MarketStore
from foliosimlab.research.walkforward import (
    Mode,
    SplitSpec,
    make_folds,
    parse_spec,
    report_json,
    run_walkforward,
)

FIXTURE = Path(__file__).parent / "fixtures" / "walkforward_bars.csv"
CONFIG = """
sim:
  instruments: [AAA, BBB]
  start_capital: 1000
  savings_amount: 100
  broker_profile: neobroker
  strategy: {kind: target_weights, weights: {AAA: "0.5", BBB: "0.5"}}
benchmark: BBB
splits: {mode: expanding, train_size: 30, test_size: 15, purge: 2, embargo: 1}
"""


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


def load_bars(tmp: Path) -> MarketStore:
    store = MarketStore(tmp)
    with FIXTURE.open() as fh:
        bars = [
            Bar(r["instrument_id"], date.fromisoformat(r["day"]), D(r["close"]), None, None,
                "synthetic", f"synthetic:{r['instrument_id']}:{r['day']}")
            for r in csv.DictReader(fh)
        ]  # fmt: skip
    store.write_bars(bars, datetime(2024, 4, 1, tzinfo=UTC))
    return store


INSTRUMENTS = {i: Instrument(i, InstrumentType.STOCK, "EUR") for i in ("AAA", "BBB")}


def test_two_folds_end_to_end_and_reproducible(tmp_path: Path) -> None:
    spec = parse_spec(CONFIG)
    store = load_bars(tmp_path / "data")
    a = run_walkforward(spec, store, INSTRUMENTS)
    b = run_walkforward(parse_spec(CONFIG), load_bars(tmp_path / "data2"), INSTRUMENTS)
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
    # A different split changes the hash.
    other = parse_spec(CONFIG.replace("purge: 2", "purge: 3"))
    assert run_walkforward(other, store, INSTRUMENTS)["config_hash"] != a["config_hash"]


def test_missing_instrument_and_short_calendar(tmp_path: Path) -> None:
    store = load_bars(tmp_path)
    with pytest.raises(ValueError, match="not available"):
        run_walkforward(parse_spec(CONFIG), store, {"AAA": INSTRUMENTS["AAA"]})
    big = parse_spec(CONFIG.replace("train_size: 30", "train_size: 200"))
    with pytest.raises(ValueError, match="too short"):
        run_walkforward(big, store, INSTRUMENTS)


def test_floats_in_config_stay_exact() -> None:
    spec = parse_spec(CONFIG.replace("start_capital: 1000", "start_capital: 1000.10"))
    assert spec.sim.start_capital == D("1000.10")


def test_cli_prints_a_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                             capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    from foliosimlab.app.db import make_engine, run_migrations
    from foliosimlab.data.instruments import Instrument as Master
    from foliosimlab.data.instruments import InstrumentMaster
    from foliosimlab.data.ports import InstrumentType as DataType

    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(tmp_path))
    engine = make_engine(tmp_path)
    run_migrations(engine)
    for i in ("AAA", "BBB"):
        InstrumentMaster(engine).upsert(Master(i, i, "EUR", DataType.EQUITY))
    load_bars(tmp_path)
    cfg = tmp_path / "wf.yaml"
    cfg.write_text(CONFIG, encoding="utf-8")
    out = tmp_path / "report.json"
    assert cli.main(["research", "walkforward", "--config", str(cfg), "--output", str(out)]) == 0
    assert len(json.loads(out.read_text())["folds"]) == 2
    assert cli.main(["research", "walkforward", "--config", str(tmp_path / "nope.yaml")]) == 1
    assert "foliosimlab research" in capsys.readouterr().err
