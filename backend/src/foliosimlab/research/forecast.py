"""Walk-forward forward-return quantile forecasts; descriptive research, not advice.

Per instrument-day and horizon (in calendar samples, as in ``ranking``) a model predicts
quantiles of the forward return instead of a point score. Features, labels and the
point-in-time rule come from ``ranking.load_panel``; folds, purging and embargo from
``walkforward.make_folds``. A training label counts only if its end day lies before the
test window and its bars were fetched before the window starts (cutoff).

Models: ``naive`` (empirical quantiles of the training labels, ignores features),
``linear`` (linear quantile regression on standardised features, fitted by iteratively
reweighted least squares on the pinball loss, numpy only) and ``lgbm`` (LightGBM, MIT,
quantile objective, optional extra ``gbm``). Predicted quantiles are sorted per row to
remove crossings; the number of fixed rows is reported.

Metrics: pinball loss per level, empirical coverage and mean width of each symmetric
interval of the configured levels (0.25-0.75 = 50 %, 0.05-0.95 = 90 % by default). The
report is deterministic: no timestamps, floats rounded to 10 places, sorted keys.
Registry versions are returned separately because they depend on the registry state.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from foliosimlab.research.calibration import coverage_report
from foliosimlab.research.conformal import assert_disjoint, calibrate, split_calibration
from foliosimlab.research.gates import GateError, evaluate_coverage, load_gates
from foliosimlab.research.models import ModelRegistry
from foliosimlab.research.ranking import _gbm_params, load_panel
from foliosimlab.research.walkforward import Mode, SplitSpec, make_folds

DEFAULT_QUANTILES = (0.05, 0.25, 0.5, 0.75, 0.95)
KINDS = {"naive", "linear", "lgbm"}
FORECASTS_DIR = Path("research") / "forecasts"
DEFAULT_CALIBRATION_FRACTION = 0.25
DISCLAIMER = "Descriptive statistics of a simulation; not investment advice."
_IRLS_ITERATIONS = 200
_EPS = 1e-8
_RIDGE = 1e-6


def fit_linear_quantile(z: np.ndarray, y: np.ndarray, tau: float) -> np.ndarray:
    """Coefficients ``[intercept, *slopes]`` minimising the pinball loss (IRLS, deterministic)."""
    a = np.column_stack([np.ones(len(z)), z])
    ridge = _RIDGE * np.eye(a.shape[1])
    ridge[0, 0] = 0.0
    beta = np.linalg.solve(a.T @ a + ridge, a.T @ y)
    for _ in range(_IRLS_ITERATIONS):
        resid = y - a @ beta
        # check loss rho(r) = r*(tau - 1[r<0]) = w(r)*r^2/2 with w = 2*|tau-1[r<0]|/|r|
        w = np.where(resid >= 0, tau, 1 - tau) / np.maximum(np.abs(resid), _EPS)
        nxt = np.linalg.solve((a * w[:, None]).T @ a + ridge, (a * w[:, None]).T @ y)
        done = float(np.max(np.abs(nxt - beta))) < 1e-10
        beta = nxt
        if done:
            break
    return beta


def _fit_lgbm(x: np.ndarray, y: np.ndarray, tau: float, params: dict[str, Any]) -> str:
    try:
        import lightgbm as lgb
    except ImportError as exc:  # optional extra `gbm`
        raise ValueError(
            "kind 'lgbm' needs the optional extra: pip install foliosimlab[gbm]"
        ) from exc
    booster = lgb.train(
        {
            "objective": "quantile",
            "alpha": tau,
            "learning_rate": float(params["learning_rate"]),
            "num_leaves": int(params["num_leaves"]),
            "min_data_in_leaf": int(params["min_child_samples"]),
            "seed": int(params["seed"]),
            "deterministic": True,
            "force_row_wise": True,
            "num_threads": 1,
            "verbosity": -1,
        },
        lgb.Dataset(x, label=y),
        num_boost_round=int(params["n_estimators"]),
    )
    return str(booster.model_to_string())


def _pinball(y: np.ndarray, q: np.ndarray, tau: float) -> np.ndarray:
    d = y - q
    return np.asarray(np.maximum(tau * d, (tau - 1) * d))


def _intervals(levels: list[float]) -> list[tuple[float, float, float]]:
    """Symmetric ``(lo, hi, nominal)`` pairs among the levels, widest first."""
    pairs = [
        (lo, hi, round(hi - lo, 10))
        for lo in levels
        for hi in levels
        if lo < 0.5 < hi and abs(lo + hi - 1) < 1e-9
    ]
    return sorted(pairs, key=lambda p: -p[2])


def _r(v: float) -> float:
    return round(float(v), 10)


class _Acc:
    """Sums of pinball loss, coverage hits and widths; pooled over folds for the overall row."""

    def __init__(self, levels: list[float]) -> None:
        self.levels = levels
        self.n = 0
        self.crossings = 0
        self.loss = [0.0] * len(levels)
        self.hits = [0] * len(_intervals(levels))
        self.width = [0.0] * len(_intervals(levels))

    def add(self, y: np.ndarray, q: np.ndarray, crossings: int) -> None:
        self.n += len(y)
        self.crossings += crossings
        for k, tau in enumerate(self.levels):
            self.loss[k] += float(_pinball(y, q[:, k], tau).sum())
        for k, (lo, hi, _) in enumerate(_intervals(self.levels)):
            i, j = self.levels.index(lo), self.levels.index(hi)
            self.hits[k] += int(np.sum((y >= q[:, i]) & (y <= q[:, j])))
            self.width[k] += float((q[:, j] - q[:, i]).sum())

    def merge(self, other: _Acc) -> None:
        self.n += other.n
        self.crossings += other.crossings
        self.loss = [a + b for a, b in zip(self.loss, other.loss, strict=True)]
        self.hits = [a + b for a, b in zip(self.hits, other.hits, strict=True)]
        self.width = [a + b for a, b in zip(self.width, other.width, strict=True)]

    def metrics(self) -> dict[str, Any]:
        n = max(self.n, 1)
        return {
            "n": self.n,
            "crossings_fixed": self.crossings,
            "pinball": {f"{t:g}": _r(v / n) for t, v in zip(self.levels, self.loss, strict=True)},
            "intervals": {
                f"{nominal:g}": {"coverage": _r(h / n), "width": _r(w / n)}
                for (_, _, nominal), h, w in zip(
                    _intervals(self.levels), self.hits, self.width, strict=True
                )
            },
        }


def _flat(metrics: dict[str, Any]) -> dict[str, Decimal]:
    out = {"n": Decimal(metrics["n"]), "crossings_fixed": Decimal(metrics["crossings_fixed"])}
    for t, v in metrics["pinball"].items():
        out[f"pinball_{t}"] = Decimal(str(v))
    for nom, d in metrics["intervals"].items():
        out[f"coverage_{nom}"] = Decimal(str(d["coverage"]))
        out[f"width_{nom}"] = Decimal(str(d["width"]))
    return out


def _check(config: dict[str, Any]) -> tuple[list[float], list[int]]:
    levels = [float(q) for q in config.get("quantiles", DEFAULT_QUANTILES)]
    horizons = [int(h) for h in config.get("horizons", [int(config.get("horizon", 1))])]
    if (
        not levels
        or levels != sorted(set(levels))
        or any(not 0 < q < 1 for q in levels)
        or not horizons
        or len(set(horizons)) != len(horizons)
        or any(h < 1 for h in horizons)
    ):
        raise ValueError("invalid quantile levels or horizons")
    features = list(config["features"])
    conf = config.get("conformal")
    if conf is not None and (
        not isinstance(conf, dict)
        or set(conf) - {"fraction"}
        or not 0 < float(conf.get("fraction", DEFAULT_CALIBRATION_FRACTION)) < 1
    ):
        raise ValueError("invalid conformal config")
    if config["kind"] not in KINDS or not features or len(set(features)) != len(features):
        raise ValueError("invalid model kind or features")
    return levels, horizons


def train(
    data_dir: Path, config: dict[str, Any], registry: ModelRegistry
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Evaluate every fold and horizon; return ``(deterministic report, registered versions)``."""
    levels, horizons = _check(config)
    kind, features = config["kind"], list(config["features"])
    snapshot = str(config["snapshot_id"])
    gbm = _gbm_params(config) if kind == "lgbm" else None
    sp = config["splits"]
    splits = SplitSpec(
        Mode(sp["mode"]),
        int(sp["train_size"]),
        int(sp["test_size"]),
        int(sp["step"]) if sp.get("step") is not None else None,
        int(sp.get("purge", 0)),
        int(sp.get("embargo", 0)),
    )
    chash = hashlib.sha256(
        json.dumps(
            {"config": config, "levels": levels, "horizons": horizons},
            sort_keys=True,
            default=str,
        ).encode()
    ).hexdigest()
    conf = config.get("conformal")
    fraction = float(conf.get("fraction", DEFAULT_CALIBRATION_FRACTION)) if conf is not None else 0
    cov_rows: list[dict[str, Any]] = []
    registered: list[dict[str, Any]] = []
    by_horizon: list[dict[str, Any]] = []
    for horizon in horizons:
        dates, samples, missing, label = load_panel(data_dir, snapshot, features, horizon)
        folds = make_folds(len(dates), splits)
        if not folds:
            raise ValueError("no walk-forward folds")
        overall = _Acc(levels)
        fold_rows: list[dict[str, Any]] = []
        for fold in folds:
            test_start = dates[fold.test[0]]
            cutoff = datetime.combine(test_start, time.min, tzinfo=UTC)
            rows: list[tuple[date, list[float], float]] = []
            cal_rows: list[tuple[list[float], float]] = []
            cal_kept: set[int] = set()
            train_idx = list(fold.train)
            cal_idx: set[int] = set()
            if conf is not None:
                split = split_calibration(train_idx, fraction, horizon)
                train_idx, cal_idx = split.train, set(split.calibration)
            excluded_train = sum(missing[dates[i]] for i in fold.train)
            for idx in train_idx + sorted(cal_idx):
                day = dates[idx]
                for iid, x in samples[day]:
                    target = label(day, iid, cutoff)
                    if target is None or target[1] >= test_start:
                        excluded_train += 1
                    elif idx in cal_idx:
                        cal_rows.append((x, target[0]))
                        cal_kept.add(idx)
                    else:
                        rows.append((day, x, target[0]))
            if not rows:
                raise ValueError("fold has no training labels available before its test window")
            x_tr = np.asarray([r[1] for r in rows])
            y_tr = np.asarray([r[2] for r in rows])
            mean, scale = x_tr.mean(axis=0), x_tr.std(axis=0)
            scale[scale == 0] = 1
            artifact: dict[str, Any] = {"kind": kind, "features": features, "levels": levels}
            if kind == "naive":
                artifact["quantiles"] = [float(np.quantile(y_tr, q)) for q in levels]
                predict = _predict_naive(artifact["quantiles"])
            elif kind == "linear":
                z = (x_tr - mean) / scale
                coef = [fit_linear_quantile(z, y_tr, q).tolist() for q in levels]
                artifact |= {"mean": mean.tolist(), "scale": scale.tolist(), "coef": coef}
                predict = _predict_linear(mean, scale, np.asarray(coef))
            else:
                import lightgbm as lgb

                assert gbm is not None
                dumps = [_fit_lgbm(x_tr, y_tr, q, gbm) for q in levels]
                artifact["boosters"] = dumps
                boosters = [lgb.Booster(model_str=d) for d in dumps]
                predict = _predict_lgbm(boosters)
            cal_pairs: list[tuple[int, int, float, np.ndarray, np.ndarray]] = []
            if conf is not None:
                if not cal_rows:
                    raise ValueError("fold has no calibration labels before its test window")
                # labels reaching the test window were dropped above; the rest must be disjoint
                assert_disjoint(sorted(cal_kept), list(fold.test), horizon)
                cal_pred = np.sort(predict(np.asarray([x for x, _ in cal_rows])), axis=1)
                y_cal = np.asarray([t for _, t in cal_rows])
                cal_pairs = [
                    (
                        levels.index(lo_q),
                        levels.index(hi_q),
                        nominal,
                        cal_pred[:, levels.index(lo_q)],
                        cal_pred[:, levels.index(hi_q)],
                    )
                    for lo_q, hi_q, nominal in _intervals(levels)
                ]
            acc = _Acc(levels)
            excluded_test = sum(missing[dates[i]] for i in fold.test)
            for idx in fold.test:
                day = dates[idx]
                kept = [(x, label(day, iid, None)) for iid, x in samples[day]]
                excluded_test += sum(t is None for _, t in kept)
                kept = [(x, t) for x, t in kept if t is not None]
                if not kept:
                    continue
                raw = predict(np.asarray([x for x, _ in kept]))
                srt = np.sort(raw, axis=1)
                crossings = int(np.sum(np.any(raw != srt, axis=1)))
                y_test = np.asarray([t[0] for _, t in kept if t is not None])
                acc.add(y_test, srt, crossings)
                for i, j, nominal, lo_cal, hi_cal in cal_pairs:
                    clo, chi = calibrate(
                        y_cal.tolist(), lo_cal.tolist(), hi_cal.tolist(),
                        srt[:, i].tolist(), srt[:, j].tolist(), 1 - nominal,
                    )  # fmt: skip
                    cov_rows += [
                        dict(fold=fold.index, horizon=horizon, level=nominal, y=float(y),
                             lo=float(a), hi=float(b), clo=c, chi=d)
                        for y, a, b, c, d in zip(
                            y_test, srt[:, i], srt[:, j], clo, chi, strict=True
                        )
                    ]  # fmt: skip
            if acc.n == 0:
                raise ValueError("fold has no evaluable observations")
            overall.merge(acc)
            metrics = acc.metrics()
            record = registry.register(
                str(config["model_id"]),
                f"forecast-{kind}",
                json.dumps(artifact, sort_keys=True, separators=(",", ":")).encode(),
                hyperparameters={
                    "horizon": horizon,
                    "quantiles": [str(q) for q in levels],
                    "splits": splits.to_dict(),
                    **({"conformal_fraction": str(fraction)} if conf is not None else {}),
                    **({"gbm": {k: str(v) for k, v in gbm.items()}} if gbm else {}),
                },
                training_start=min(d for d, _, _ in rows),
                training_end=max(d for d, _, _ in rows),
                feature_set_id=snapshot,
                benchmark_id=str(config["benchmark_id"]),
                metrics=_flat(metrics),
            )
            registered.append({"horizon": horizon, "fold": fold.index, "version": record.version})
            fold_rows.append(
                {
                    "fold": fold.index,
                    "test_start": test_start.isoformat(),
                    "train_samples": len(rows),
                    "excluded_train": excluded_train,
                    "excluded_test": excluded_test,
                    **metrics,
                }
            )
        by_horizon.append({"horizon": horizon, "folds": fold_rows, "overall": overall.metrics()})
    report = {
        "report_version": 1,
        "config_hash": chash,
        "model_id": str(config["model_id"]),
        "kind": kind,
        "snapshot_id": snapshot,
        "features": features,
        "quantiles": levels,
        "splits": splits.to_dict(),
        "horizons": by_horizon,
        "disclaimer": DISCLAIMER,
    }
    if conf is not None:
        report["conformal"] = _conformal_section(cov_rows, fraction)
    return report, registered


def _conformal_section(rows: list[dict[str, Any]], fraction: float) -> dict[str, Any]:
    """Coverage per horizon/level/fold plus the coverage gate status (never silently skipped)."""
    section: dict[str, Any] = {
        "method": "cqr",
        "calibration_fraction": fraction,
        **coverage_report(rows),
    }
    try:
        gates = load_gates()
        section["gate"] = {"status": "evaluated", "gate_version": gates["version"],
                           "results": evaluate_coverage(section, gates)}  # fmt: skip
    except GateError as exc:
        section["gate"] = {"status": "not_evaluated", "reason": str(exc), "results": {}}
    return section


def _predict_naive(quantiles: list[float]) -> Any:
    q = np.asarray(quantiles)
    return lambda x: np.tile(q, (len(x), 1))


def _predict_linear(mean: np.ndarray, scale: np.ndarray, coef: np.ndarray) -> Any:
    def predict(x: np.ndarray) -> np.ndarray:
        z = (x - mean) / scale
        return np.asarray(np.column_stack([np.ones(len(z)), z]) @ coef.T)

    return predict


def _predict_lgbm(boosters: list[Any]) -> Any:
    return lambda x: np.column_stack([b.predict(x) for b in boosters])


def report_json(report: dict[str, Any]) -> str:
    return json.dumps(report, indent=2, sort_keys=True) + "\n"


def parse_config(text: str) -> dict[str, Any]:
    config = yaml.safe_load(text)
    if not isinstance(config, dict):
        raise ValueError("forecast config must be a mapping")
    return config
