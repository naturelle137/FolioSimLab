"""Chronos-2 benchmark: a contemporary pretrained model on the folds of ``research.forecast``.

**Not point-in-time clean.** Chronos-2's pretraining data (Apache-2.0 weights
``amazon/chronos-2``) may include the evaluation period, so its results say nothing about
what was knowable then. Every report carries ``pit_clean: false`` and the fixed label
``LABEL``; ``gates`` refuses such reports and no model version is registered. The result is
only a benchmark column next to the PIT-clean models.

The adapter reuses ``forecast`` for panel, folds, metrics and the report shape. Per test
observation the predictor receives the instrument's past forward returns (label of the same
horizon, only those whose end day is not after the decision day) and returns the quantiles
of the next forward return. The fold's training window is not used (zero-shot).

The ``chronos`` extra (``chronos-forecasting``, Apache-2.0, pulls in torch) is optional and
never bundled. Weights are downloaded only with explicit user action (``--download``) into
``<data dir>/models/chronos-2``; tests inject a fake predictor.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np

from foliosimlab.research import forecast
from foliosimlab.research.forecast import _Acc, _check
from foliosimlab.research.ranking import load_panel
from foliosimlab.research.walkforward import Mode, SplitSpec, make_folds

MODEL = "chronos-2"
LABEL = "contemporary pretrained, not PIT-clean"
HF_REPO = "amazon/chronos-2"
WEIGHTS_DIR = Path("models") / MODEL
MIN_CONTEXT = 8
_NEED_EXTRA = "model 'chronos-2' needs the optional extra: pip install foliosimlab[chronos]"

# (contexts, quantile levels) -> array (len(contexts), len(levels)) of forward-return quantiles
Predictor = Callable[[Sequence[np.ndarray], list[float]], np.ndarray]


def load_predictor(data_dir: Path, *, download: bool = False) -> Predictor:
    """Chronos-2 predictor from local weights; raises ``ValueError`` with the fix if missing."""
    try:
        import torch
        from chronos import Chronos2Pipeline
    except ImportError as exc:
        raise ValueError(_NEED_EXTRA) from exc
    path = data_dir / WEIGHTS_DIR
    if download and not path.exists():
        from huggingface_hub import snapshot_download

        snapshot_download(HF_REPO, local_dir=path)
    if not path.is_dir():
        raise ValueError(
            f"chronos-2 weights not found in {path}; download them explicitly with --download"
        )
    pipeline = Chronos2Pipeline.from_pretrained(str(path), device_map="cpu")

    def predict(contexts: Sequence[np.ndarray], levels: list[float]) -> np.ndarray:
        quantiles, _ = pipeline.predict_quantiles(
            [torch.tensor(c, dtype=torch.float32) for c in contexts],
            prediction_length=1,
            quantile_levels=levels,
        )
        return np.stack([q[0, 0, :].numpy() for q in quantiles])

    return predict


def benchmark(data_dir: Path, config: dict[str, Any], predictor: Predictor) -> dict[str, Any]:
    """Evaluate ``predictor`` on the folds of a forecast config; same report schema, no registry."""
    levels, horizons = _check({**config, "kind": "naive"})
    features, snapshot = list(config["features"]), str(config["snapshot_id"])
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
            {"config": config, "levels": levels, "horizons": horizons, "model": MODEL},
            sort_keys=True,
            default=str,
        ).encode()
    ).hexdigest()
    by_horizon: list[dict[str, Any]] = []
    for horizon in horizons:
        dates, samples, missing, label = load_panel(data_dir, snapshot, features, horizon)
        folds = make_folds(len(dates), splits)
        if not folds:
            raise ValueError("no walk-forward folds")
        # per instrument: (decision day, label end day, forward return), chronological
        history: dict[str, list[tuple[date, date, float]]] = {}
        for day in dates:
            for iid, _ in samples[day]:
                got = label(day, iid, None)
                if got is not None:
                    history.setdefault(iid, []).append((day, got[1], got[0]))
        overall = _Acc(levels)
        fold_rows: list[dict[str, Any]] = []
        for fold in folds:
            acc = _Acc(levels)
            excluded_test = sum(missing[dates[i]] for i in fold.test)
            for idx in fold.test:
                day = dates[idx]
                ctx: list[np.ndarray] = []
                ys: list[float] = []
                for iid, _ in samples[day]:
                    got = label(day, iid, None)
                    past = [r for d, end, r in history.get(iid, []) if end <= day]
                    if got is None or len(past) < MIN_CONTEXT:
                        excluded_test += 1
                        continue
                    ctx.append(np.asarray(past, dtype=float))
                    ys.append(got[0])
                if not ctx:
                    continue
                raw = np.asarray(predictor(ctx, levels), dtype=float)
                if raw.shape != (len(ctx), len(levels)) or not np.isfinite(raw).all():
                    raise ValueError("predictor returned an invalid quantile array")
                srt = np.sort(raw, axis=1)
                acc.add(np.asarray(ys), srt, int(np.sum(np.any(raw != srt, axis=1))))
            if acc.n == 0:
                raise ValueError("fold has no evaluable observations")
            overall.merge(acc)
            fold_rows.append(
                {
                    "fold": fold.index,
                    "test_start": dates[fold.test[0]].isoformat(),
                    "excluded_test": excluded_test,
                    **acc.metrics(),
                }
            )
        by_horizon.append({"horizon": horizon, "folds": fold_rows, "overall": overall.metrics()})
    return {
        "report_version": 1,
        "config_hash": chash,
        "model_id": MODEL,
        "kind": MODEL,
        "pit_clean": False,
        "label": LABEL,
        "snapshot_id": snapshot,
        "features": features,
        "quantiles": levels,
        "splits": splits.to_dict(),
        "horizons": by_horizon,
        "disclaimer": forecast.DISCLAIMER,
    }
