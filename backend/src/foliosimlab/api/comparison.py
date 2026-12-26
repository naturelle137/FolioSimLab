"""``/api/comparison``: multi-agent comparison report over existing portfolios and benchmarks.

Read-only with respect to portfolios and the ledger; with ``export`` the report is also
written as JSON, Markdown and HTML below ``<data_dir>/reports/comparison/``.
Descriptive statistics of simulations, not investment advice.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import Engine

from foliosimlab.app import shadows
from foliosimlab.app.language import get_language
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.data.store import MarketStore
from foliosimlab.research.benchmarks import BenchmarkError, BenchmarkRef, BenchmarkRegistry
from foliosimlab.research.comparison import ComparisonError, build_comparison, write_report
from foliosimlab.sim.engine import Simulator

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


def _with_alternatives(
    engine: Engine,
    store: MarketStore,
    registry: BenchmarkRegistry,
    ids: list[str],
    benchmarks: list[BenchmarkRef],
) -> tuple[list[str], list[BenchmarkRef]]:
    """The alternatives a depot brings into the report (#402), and the benchmarks: with
    alternatives the default world-ETF benchmark unless benchmarks were chosen."""
    now = datetime.now(UTC)
    sim = Simulator(LedgerService(engine), store, engine)
    alternatives = []
    for pid in ids:
        for s in shadows.list_shadows(engine, pid):
            if s.shadow_id not in ids and sim.last_day(s.shadow_id) is not None:
                alternatives.append(s.shadow_id)
    if alternatives and not benchmarks:
        benchmarks = [shadows.resolve_benchmark(registry, None, now)]
    return alternatives, benchmarks


@router.post("/api/comparison")
def post_comparison(request: Request, body: ComparisonIn) -> dict[str, Any]:
    engine = request.app.state.engine
    data_dir = request.app.state.data_dir
    registry = BenchmarkRegistry(engine)
    try:
        alternatives, benchmarks = _with_alternatives(
            engine, MarketStore(data_dir), registry, body.portfolio_ids,
            [BenchmarkRef(b.id, b.version) for b in body.benchmarks],
        )  # fmt: skip
        report = build_comparison(
            engine, MarketStore(data_dir), registry, body.portfolio_ids,
            benchmarks, body.start, body.end,
            body.risk_free, body.counterfactual_from,
            alternatives=alternatives,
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
