"""Deterministic calibration of model-independent, out-of-sample ranking rows."""

from __future__ import annotations

import csv
import hashlib
import json
import math
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from statistics import mean
from typing import Any

from sqlalchemy import text

from foliosimlab.research.models import ModelRegistry


def _ranks(values: list[Decimal]) -> list[float]:
    ordered = sorted(set(values))
    result = {}
    start = 0
    for value in ordered:
        count = values.count(value)
        result[value] = start + (count + 1) / 2
        start += count
    return [result[v] for v in values]


def _ic(scores: list[Decimal], returns: list[Decimal]) -> float | None:
    x, y = _ranks(scores), _ranks(returns)
    mx, my = mean(x), mean(y)
    xx, yy = sum((v - mx) ** 2 for v in x), sum((v - my) ** 2 for v in y)
    if not xx or not yy:
        return None
    return round(
        sum((a - mx) * (b - my) for a, b in zip(x, y, strict=True)) / math.sqrt(xx * yy), 12
    )


def calibration(rows: list[dict[str, str]]) -> dict[str, Any]:
    """Score and return are decimal strings; empty values mark missing observations."""
    groups: dict[str, list[tuple[str, Decimal, Decimal]]] = defaultdict(list)
    seen: set[tuple[str, str]] = set()
    missing_score = missing_return = complete = 0
    for row in rows:
        try:
            day = date.fromisoformat(row["date"]).isoformat()
            instrument = row["instrument"].strip()
            if not instrument or (day, instrument) in seen:
                raise ValueError("empty or duplicate instrument/date")
            seen.add((day, instrument))
            score, ret = row["score"].strip(), row["return"].strip()
            missing_score += not bool(score)
            missing_return += not bool(ret)
            if not score or not ret:
                continue
            s, r = Decimal(score), Decimal(ret)
            if not s.is_finite() or not r.is_finite():
                raise ValueError("non-finite score or return")
            groups[day].append((instrument, s, r))
            complete += 1
        except (KeyError, AttributeError, InvalidOperation) as exc:
            raise ValueError("invalid calibration row") from exc
    if not rows or not complete:
        raise ValueError("no complete calibration rows")
    buckets: list[list[tuple[Decimal, Decimal]]] = [[] for _ in range(5)]
    ic = []
    for day, entries in sorted(groups.items()):
        entries.sort(key=lambda e: (e[1], e[0]))
        # Equal scores share a quantile, assigned from their average rank.
        ranks = _ranks([e[1] for e in entries])
        for (_, bucket_score, bucket_return), rank in zip(entries, ranks, strict=True):
            buckets[min(4, int((rank - 1) * 5 / len(entries)))].append(
                (bucket_score, bucket_return)
            )
        ic.append(
            {
                "date": day,
                "count": len(entries),
                "rank_ic": _ic([e[1] for e in entries], [e[2] for e in entries]),
            }
        )
    table = []
    for i, bucket in enumerate(buckets):
        n = len(bucket)
        table.append(
            {
                "quantile": i + 1,
                "count": n,
                "mean_score": str(sum((s for s, _ in bucket), Decimal(0)) / n) if n else None,
                "mean_return": str(sum((r for _, r in bucket), Decimal(0)) / n) if n else None,
            }
        )
    return {
        "coverage": {
            "total": len(rows),
            "complete": complete,
            "missing_score": missing_score,
            "missing_return": missing_return,
        },
        "quantiles": table,
        "rank_ic": ic,
    }


def write_report(reg: ModelRegistry, model_id: str, version: int, source: Path) -> tuple[str, str]:
    model = reg.get(model_id, version)
    with source.open(encoding="utf-8-sig", newline="") as f:
        report = calibration(list(csv.DictReader(f)))
    report["model"] = {
        "id": model.model_id,
        "version": model.version,
        "artifact_sha256": model.artifact_sha256,
    }
    data = (json.dumps(report, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode()
    digest = hashlib.sha256(data).hexdigest()
    rel = f"reports/{model_id}-v{version}-{digest}.json"
    target = reg._dir / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    # Content-addressed names cannot replace earlier reports.
    if target.exists() and target.read_bytes() != data:
        raise ValueError("report content mismatch")
    if not target.exists():
        target.write_bytes(data)
    from foliosimlab.research.report_html import render

    page = target.with_suffix(".html")
    page_data = render(report).encode("utf-8")
    if page.exists() and page.read_bytes() != page_data:
        raise ValueError("HTML report content mismatch")
    if not page.exists():
        page.write_bytes(page_data)
    with reg._engine.begin() as c:
        c.execute(
            text(
                "INSERT OR IGNORE INTO model_calibration "
                "(model_id,version,path,sha256,html_path,html_sha256) "
                "VALUES (:m,:v,:p,:s,:h,:hs)"
            ),
            {
                "m": model_id,
                "v": version,
                "p": rel,
                "s": digest,
                "h": page.relative_to(reg._dir).as_posix(),
                "hs": hashlib.sha256(page.read_bytes()).hexdigest(),
            },
        )
    return rel, digest


def binomial_band(n: int, p: float, confidence: float = 0.95) -> tuple[float, float]:
    """Central acceptance band for the coverage fraction of ``n`` hits at nominal ``p``."""
    if n < 1 or not 0 < p < 1:
        raise ValueError("n must be positive and p in (0, 1)")
    tail = (1 - confidence) / 2
    pmf = [
        math.exp(
            math.lgamma(n + 1)
            - math.lgamma(k + 1)
            - math.lgamma(n - k + 1)
            + k * math.log(p)
            + (n - k) * math.log1p(-p)
        )
        for k in range(n + 1)
    ]
    low, acc = 0, 0.0
    while acc + pmf[low] <= tail:
        acc += pmf[low]
        low += 1
    high, acc = n, 0.0
    while acc + pmf[high] <= tail:
        acc += pmf[high]
        high -= 1
    return low / n, high / n


def coverage_report(rows: list[dict[str, Any]], confidence: float = 0.95) -> dict[str, Any]:
    """Nominal vs empirical interval coverage, before and after conformalisation.

    Each row is one out-of-sample forecast: ``fold``, ``horizon``, ``level`` (nominal
    coverage, e.g. 0.9), realised ``y``, raw interval ``lo``/``hi`` and conformalised
    ``clo``/``chi``. Output is grouped per fold and pooled over folds, per horizon and level.
    """
    if not rows:
        raise ValueError("no forecast rows")
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        groups[(r["horizon"], r["level"], r["fold"])].append(r)
        groups[(r["horizon"], r["level"], None)].append(r)

    def summary(items: list[dict[str, Any]], level: float) -> dict[str, Any]:
        n = len(items)
        raw = sum(r["lo"] <= r["y"] <= r["hi"] for r in items)
        cal = sum(r["clo"] <= r["y"] <= r["chi"] for r in items)
        band = binomial_band(n, level, confidence)
        return {
            "n": n,
            "nominal": level,
            "raw_covered": raw,
            "conformal_covered": cal,
            "raw_coverage": raw / n,
            "conformal_coverage": cal / n,
            "raw_width": mean(r["hi"] - r["lo"] for r in items),
            "conformal_width": mean(r["chi"] - r["clo"] for r in items),
            "band": [band[0], band[1]],
            "in_band": band[0] <= cal / n <= band[1],
        }

    out = [
        {"horizon": h, "level": lv, "fold": f, **summary(items, lv)}
        for (h, lv, f), items in sorted(groups.items(), key=lambda kv: tuple(map(str, kv[0])))
    ]
    return {"confidence": confidence, "coverage": out}
