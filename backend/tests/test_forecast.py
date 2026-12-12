"""Walk-forward quantile forecasts on synthetic Gaussian and heteroscedastic series."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient

from foliosimlab.app.cli import main
from foliosimlab.app.db import make_engine, run_migrations
from foliosimlab.app.server import create_app
from foliosimlab.data.ports import Bar
from foliosimlab.data.store import MarketStore
from foliosimlab.research import forecast
from foliosimlab.research.features import FEATURE_SCHEMA
from foliosimlab.research.models import ModelRegistry
from foliosimlab.research.report_html import render_forecast

SID = "c" * 64
START = date(2020, 1, 1)
DAYS, N_INST = 150, 40
SPLITS = dict(mode="expanding", train_size=60, test_size=30)


def build(data_dir: Path, hetero: bool) -> None:
    """Instrument i has volatility sigma_i (the feature) and iid normal log returns."""
    rng = np.random.default_rng(11)
    sigmas = np.linspace(0.005, 0.05, N_INST) if hetero else np.full(N_INST, 0.02)
    rows, bars = [], []
    for i in range(N_INST):
        price = 100.0
        for n in range(DAYS):
            day = START + timedelta(days=n)
            bars.append(
                Bar(str(i), day, Decimal(repr(round(price, 8))), Decimal(1), None, "s", "t")
            )
            price *= float(np.exp(sigmas[i] * rng.standard_normal()))
            rows.append(
                dict(decision_date=day, instrument_id=str(i), feature="sigma", version=1,
                     value=Decimal(repr(round(float(sigmas[i]), 6))), status="ok", reason=None)
            )  # fmt: skip
    (data_dir / "features").mkdir(exist_ok=True)
    pq.write_table(
        pa.Table.from_pylist(rows, schema=FEATURE_SCHEMA), data_dir / "features" / f"{SID}.parquet"
    )
    MarketStore(data_dir).write_bars(bars, datetime(2020, 1, 1, tzinfo=UTC))


def config(kind: str, **extra: Any) -> dict[str, Any]:
    return dict(snapshot_id=SID, features=["sigma"], kind=kind, horizons=[1], model_id="fc",
                benchmark_id="bm", splits=SPLITS) | extra  # fmt: skip


def registry(data_dir: Path) -> ModelRegistry:
    engine = make_engine(data_dir)
    run_migrations(engine)
    return ModelRegistry(engine, data_dir)


@pytest.mark.parametrize("hetero", [False, True])
@pytest.mark.parametrize("kind", ["naive", "linear"])
def test_near_nominal_coverage(tmp_path: Path, kind: str, hetero: bool) -> None:
    build(tmp_path, hetero)
    report, registered = forecast.train(tmp_path, config(kind), registry(tmp_path))
    overall = report["horizons"][0]["overall"]
    assert overall["n"] > 3000 and len(registered) == 3
    assert abs(overall["intervals"]["0.5"]["coverage"] - 0.5) < 0.05
    assert abs(overall["intervals"]["0.9"]["coverage"] - 0.9) < 0.04
    assert overall["intervals"]["0.9"]["width"] > overall["intervals"]["0.5"]["width"] > 0
    assert set(overall["pinball"]) == {"0.05", "0.25", "0.5", "0.75", "0.95"}
    assert "not investment advice" in report["disclaimer"]


def test_linear_beats_naive_when_heteroscedastic(tmp_path: Path) -> None:
    build(tmp_path, True)
    reg = registry(tmp_path)
    naive = forecast.train(tmp_path, config("naive"), reg)[0]["horizons"][0]["overall"]
    linear = forecast.train(tmp_path, config("linear"), reg)[0]["horizons"][0]["overall"]
    assert sum(linear["pinball"].values()) < 0.95 * sum(naive["pinball"].values())
    # conditional scale is learned: low-vol and high-vol instruments get different widths
    assert linear["intervals"]["0.9"]["width"] < naive["intervals"]["0.9"]["width"] * 1.05


def test_no_future_information_in_folds(tmp_path: Path) -> None:
    build(tmp_path, True)
    reg = registry(tmp_path)
    report, registered = forecast.train(tmp_path, config("linear", horizons=[1, 5]), reg)
    starts = {(h["horizon"], f["fold"]): f["test_start"] for h in report["horizons"]
              for f in h["folds"]}  # fmt: skip
    for item in registered:
        m = reg.get("fc", item["version"])
        assert m.training_end < date.fromisoformat(starts[(item["horizon"], item["fold"])])
    base = forecast.report_json(report)
    store = MarketStore(tmp_path)
    # Revision fetched after every cutoff, inside the first training window: invisible.
    day = START + timedelta(days=10)
    store.write_bars([Bar("3", day, Decimal(900), Decimal(1), None, "rev", "t")],
                     datetime(2030, 1, 1, tzinfo=UTC))  # fmt: skip
    assert (
        forecast.report_json(forecast.train(tmp_path, config("linear", horizons=[1, 5]), reg)[0])
        == base
    )
    # Control: a revision known before the first cutoff does change the training labels.
    store.write_bars([Bar("3", day, Decimal(900), Decimal(1), None, "rev", "t")],
                     datetime(2020, 2, 1, tzinfo=UTC))  # fmt: skip
    assert (
        forecast.report_json(forecast.train(tmp_path, config("linear", horizons=[1, 5]), reg)[0])
        != base
    )


def test_deterministic_report_and_registry(tmp_path: Path) -> None:
    build(tmp_path, True)
    reg = registry(tmp_path)
    a = forecast.report_json(forecast.train(tmp_path, config("linear"), reg)[0])
    b = forecast.report_json(forecast.train(tmp_path, config("linear"), reg)[0])
    assert a == b
    assert render_forecast(json.loads(a)) == render_forecast(json.loads(b))
    versions = reg.list_models("fc")
    assert len(versions) == 6 and versions[0].kind == "forecast-linear"
    assert reg.load_artifact(versions[0])
    assert "pinball_0.05" in versions[0].metrics and versions[0].feature_set_id == SID


def test_fit_linear_quantile_recovers_known_quantile() -> None:
    rng = np.random.default_rng(1)
    z = rng.standard_normal((20000, 1))
    y = 2 * z[:, 0] + rng.standard_normal(20000)
    beta = forecast.fit_linear_quantile(z, y, 0.9)
    assert abs(beta[0] - 1.2816) < 0.08 and abs(beta[1] - 2) < 0.08


def test_pinball_golden() -> None:
    # y=1, q=0.5, tau=0.9 -> 0.9*0.5 ; y=0, q=0.5 -> (0.9-1)*(-0.5)=0.05
    got = forecast._pinball(np.array([1.0, 0.0]), np.array([0.5, 0.5]), 0.9)
    assert got.tolist() == pytest.approx([0.45, 0.05])


def test_crossing_fixed_and_counted() -> None:
    acc = forecast._Acc([0.25, 0.75])
    acc.add(np.array([0.0]), np.array([[-1.0, 1.0]]), 2)
    assert acc.metrics()["crossings_fixed"] == 2
    assert acc.metrics()["intervals"]["0.5"] == {"coverage": 1.0, "width": 2.0}


def test_invalid_config(tmp_path: Path) -> None:
    build(tmp_path, False)
    with pytest.raises(ValueError, match="quantile"):
        forecast.train(tmp_path, config("naive", quantiles=[0.9, 0.1]), registry(tmp_path))
    with pytest.raises(ValueError, match="kind"):
        forecast.train(tmp_path, config("magic"), registry(tmp_path))


def test_lgbm_skips_cleanly_without_extra(tmp_path: Path) -> None:
    pytest.importorskip("lightgbm")
    build(tmp_path, True)
    report, _ = forecast.train(tmp_path, config("lgbm", horizons=[1]), registry(tmp_path))
    assert report["horizons"][0]["overall"]["n"] > 0


def test_cli_and_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    build(tmp_path, True)
    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(tmp_path))
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps(config("naive")))
    assert main(["research", "forecast", "train", "--config", str(cfg)]) == 0
    out = tmp_path / "research" / "forecasts" / "fc.json"
    assert out.is_file() and "3 model versions" in capsys.readouterr().out
    assert main(["research", "forecast", "report", str(out)]) == 0
    html_text = out.with_suffix(".html").read_text(encoding="utf-8")
    assert "Quantilsprognose" in html_text and "keine Anlageberatung" in html_text
    (out.parent / "bad.json").write_text("{")
    data = TestClient(create_app(tmp_path)).get("/api/research/forecasts").json()
    assert data["unreadable"] == ["bad.json"]
    assert data["reports"][0]["model_id"] == "fc" and data["reports"][0]["horizons"][0]["overall"]
    cfg.write_text(json.dumps(config("magic")))
    assert main(["research", "forecast", "train", "--config", str(cfg)]) == 1


def test_conformal_coverage_and_gate(tmp_path: Path) -> None:
    from foliosimlab.research.gates import register_gates

    build(tmp_path, True)
    reg = registry(tmp_path)
    register_gates(reg._engine)
    report, _ = forecast.train(tmp_path, config("linear", conformal={"fraction": 0.3}), reg)
    c = report["conformal"]
    pooled = [r for r in c["coverage"] if r["fold"] is None and r["level"] == 0.9]
    assert len(pooled) == 1 and abs(pooled[0]["conformal_coverage"] - 0.9) < 0.03
    assert c["gate"]["status"] == "evaluated" and c["gate"]["results"]["coverage"] is True
    assert "conformal" not in forecast.train(tmp_path, config("naive"), reg)[0]


def test_conformal_not_evaluated_without_gate_level(tmp_path: Path) -> None:
    build(tmp_path, False)
    cfg = config("naive", quantiles=[0.25, 0.5, 0.75], conformal={})
    report, _ = forecast.train(tmp_path, cfg, registry(tmp_path))
    assert report["conformal"]["gate"]["status"] == "not_evaluated"


def test_conformal_too_few_calibration_samples(tmp_path: Path) -> None:
    build(tmp_path, False)
    with pytest.raises(ValueError, match="calibration window is empty"):
        forecast.train(tmp_path, config("naive", conformal={"fraction": 0.001}), registry(tmp_path))
    with pytest.raises(ValueError, match="invalid conformal"):
        forecast.train(tmp_path, config("naive", conformal={"fraction": 2}), registry(tmp_path))


def test_conformal_cli_api_html(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    build(tmp_path, True)
    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(tmp_path))
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps(config("linear")))
    assert main(["research", "gates", "register"]) == 0
    assert main(["research", "forecast", "train", "--config", str(cfg), "--conformal"]) == 0
    out = tmp_path / "research" / "forecasts" / "fc.json"
    assert main(["research", "forecast", "report", str(out), "--conformal"]) == 0
    html_text = out.with_suffix(".html").read_text(encoding="utf-8")
    assert "Konformale Kalibrierung" in html_text and "bestanden" in html_text
    api = TestClient(create_app(tmp_path)).get("/api/research/forecasts").json()
    conf = api["reports"][0]["conformal"]
    assert conf["gate"]["status"] == "evaluated"
    assert all(r["fold"] is None for r in conf["coverage"])
    plain = tmp_path / "plain.json"
    data = json.loads(out.read_text())
    del data["conformal"]
    plain.write_text(json.dumps(data))
    assert main(["research", "forecast", "report", str(plain), "--conformal"]) == 1


# --- Chronos-2 benchmark (fake predictor: no torch, no weights, no network) ---


def fake_predictor(contexts: Any, levels: list[float]) -> np.ndarray:
    from statistics import NormalDist

    z = np.asarray([NormalDist().inv_cdf(q) for q in levels])
    return np.asarray([c.mean() + c.std() * z for c in contexts])


def test_chronos_benchmark_schema_and_label(tmp_path: Path) -> None:
    from foliosimlab.research import chronos_bench

    build(tmp_path, True)
    bench = chronos_bench.benchmark(tmp_path, config("naive"), fake_predictor)
    own = forecast.train(tmp_path, config("naive"), registry(tmp_path))[0]
    assert bench["pit_clean"] is False and bench["label"] == chronos_bench.LABEL
    assert bench["label"] == "contemporary pretrained, not PIT-clean"
    assert bench["kind"] == "chronos-2"
    assert bench["quantiles"] == own["quantiles"] and bench["splits"] == own["splits"]
    b, o = bench["horizons"][0], own["horizons"][0]
    assert [f["test_start"] for f in b["folds"]] == [f["test_start"] for f in o["folds"]]
    assert set(b["overall"]) == set(o["overall"])
    assert set(b["overall"]["pinball"]) == set(o["overall"]["pinball"])
    assert 0.5 < b["overall"]["intervals"]["0.9"]["coverage"] <= 1
    # deterministic, and the registry gets no model version from the benchmark
    assert forecast.report_json(bench) == forecast.report_json(
        chronos_bench.benchmark(tmp_path, config("naive"), fake_predictor)
    )
    assert len(registry(tmp_path).list_models("chronos-2")) == 0


def test_chronos_context_has_no_future_labels(tmp_path: Path) -> None:
    from foliosimlab.research import chronos_bench

    build(tmp_path, True)
    seen: list[int] = []

    def spy(contexts: Any, levels: list[float]) -> np.ndarray:
        seen.extend(len(c) for c in contexts)
        return fake_predictor(contexts, levels)

    chronos_bench.benchmark(tmp_path, config("naive", horizons=[5]), spy)
    # at most one past label per earlier decision day, minus the horizon still unrealised
    assert max(seen) <= DAYS - 5 and min(seen) >= chronos_bench.MIN_CONTEXT


def test_chronos_bad_predictor_output(tmp_path: Path) -> None:
    from foliosimlab.research import chronos_bench

    build(tmp_path, False)
    with pytest.raises(ValueError, match="invalid quantile array"):
        chronos_bench.benchmark(tmp_path, config("naive"), lambda c, lv: np.zeros((1, 1)))


def test_gates_refuse_not_pit_clean(tmp_path: Path) -> None:
    from foliosimlab.research import chronos_bench, gates

    build(tmp_path, False)
    bench = chronos_bench.benchmark(tmp_path, config("naive"), fake_predictor)
    g = gates.load_gates()
    with pytest.raises(gates.GateError, match="point-in-time"):
        gates.evaluate_coverage(bench, g)
    ok = {"rank_ic": ["0.1"], "turnover": "0", "max_drawdown": "0"}
    with pytest.raises(gates.GateError, match="point-in-time"):
        gates.evaluate(ok | {"pit_clean": False}, ok, g)
    with pytest.raises(gates.GateError, match="point-in-time"):
        gates.evaluate(ok, ok | {"pit_clean": "false"}, g)


def test_benchmark_column_in_report(tmp_path: Path) -> None:
    from foliosimlab.research import chronos_bench

    build(tmp_path, False)
    own = forecast.train(tmp_path, config("naive"), registry(tmp_path))[0]
    bench = chronos_bench.benchmark(tmp_path, config("naive"), fake_predictor)
    page = render_forecast(own, bench)
    assert "zeitgenössisch vortrainiert, nicht PIT-sauber" in page
    assert "zeitgenössisch" not in render_forecast(own)


def test_missing_extra_and_weights(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                   monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    import sys

    from foliosimlab.research import chronos_bench

    monkeypatch.setitem(sys.modules, "chronos", None)  # simulate the extra being absent
    with pytest.raises(ValueError, match=r"foliosimlab\[chronos\]"):
        chronos_bench.load_predictor(tmp_path)
    cfg = tmp_path / "c.json"
    cfg.write_text(json.dumps(config("naive")))
    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(tmp_path))
    rc = main(["research", "forecast", "benchmark", "--model", "chronos-2", "--config", str(cfg)])
    assert rc == 1 and "optional extra" in capsys.readouterr().err


def test_missing_weights_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    import types

    from foliosimlab.research import chronos_bench

    monkeypatch.setitem(sys.modules, "torch", types.ModuleType("torch"))
    fake = types.ModuleType("chronos")
    fake.Chronos2Pipeline = object  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "chronos", fake)
    with pytest.raises(ValueError, match="--download"):
        chronos_bench.load_predictor(tmp_path)  # never downloads without the explicit flag
    assert not (tmp_path / chronos_bench.WEIGHTS_DIR).exists()
