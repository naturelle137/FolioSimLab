"""``/api/comparison``: multi-agent comparison report over existing portfolios and benchmarks.

Read-only with respect to portfolios and the ledger; with ``export`` the report is also
written as JSON, Markdown and HTML below ``<data_dir>/reports/comparison/``.
Descriptive statistics of simulations, not investment advice.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from foliosimlab.app.language import get_language
from foliosimlab.data.store import MarketStore
from foliosimlab.research.benchmarks import BenchmarkError, BenchmarkRef, BenchmarkRegistry
from foliosimlab.research.comparison import ComparisonError, build_comparison, write_report

router = APIRouter()


class BenchmarkIn(BaseModel):
    id: str
    version: int


class ComparisonIn(BaseModel):
    portfolio_ids: list[str] = Field(min_length=1)
    benchmarks: list[BenchmarkIn] = []
    start: date | None = None
    end: date | None = None
    risk_free: Decimal = Decimal(0)
    counterfactual_from: date | None = None
    export: bool = False


@router.post("/api/comparison")
def post_comparison(request: Request, body: ComparisonIn) -> dict[str, Any]:
    engine = request.app.state.engine
    data_dir = request.app.state.data_dir
    try:
        report = build_comparison(
            engine, MarketStore(data_dir), BenchmarkRegistry(engine), body.portfolio_ids,
            [BenchmarkRef(b.id, b.version) for b in body.benchmarks], body.start, body.end,
            body.risk_free, body.counterfactual_from,
        )  # fmt: skip
    except KeyError:
        raise HTTPException(404, "sim.portfolio_unknown") from None
    except BenchmarkError:
        raise HTTPException(422, "comparison.benchmark_unavailable") from None
    except ComparisonError as exc:
        raise HTTPException(422, str(exc)) from None
    files = None
    if body.export:
        written = write_report(report, data_dir, get_language(engine))
        files = {k: p.relative_to(data_dir).as_posix() for k, p in written.items()}
    return {"report": report, "files": files}
