"""``/api/portfolios/{pid}/alternatives``: shadow alternatives of a real depot (#367).

``POST`` creates linked shadow portfolios from the depot's opening state (``app.shadows``) and
advances them to the depot's last day; ``GET`` compares value and net liquidation value after tax
of the depot and each alternative, with the difference since the take-over. Descriptive
statistics of simulations, not investment advice.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from foliosimlab.api.performance import performance
from foliosimlab.api.portfolios import JobOut, _sim, _start, _sync_instruments
from foliosimlab.app import portfolio_admin as admin
from foliosimlab.app import shadows
from foliosimlab.data.store import MarketStore
from foliosimlab.decisions.records import list_decisions
from foliosimlab.perf.depot_summary import AlternativeDiff, VsAlternatives
from foliosimlab.research.benchmarks import BenchmarkRef, BenchmarkRegistry

router = APIRouter()


class AlternativeIn(BaseModel):
    kind: Literal["keep", "switch", "rebalance", "hybrid"]
    # switch: the target; hybrid: its single instrument is the core (default: the world ETF)
    benchmark: str | None = None
    # rebalance: target weights per instrument id, summing to 1 (default: the opening state's)
    weights: dict[str, Decimal] | None = None


class AlternativesIn(BaseModel):
    alternatives: list[AlternativeIn] = [AlternativeIn(kind="keep"), AlternativeIn(kind="switch")]


class ShadowOut(BaseModel):
    shadow_id: str
    alternative: str
    job: JobOut


class CreatedOut(BaseModel):
    shadows: list[ShadowOut]


@router.post("/api/portfolios/{pid}/alternatives", status_code=201)
def create_alternatives(request: Request, pid: str, body: AlternativesIn) -> CreatedOut:
    """Let alternatives run from the take-over day; at most ``shadows.LIMIT`` per depot."""
    engine = request.app.state.engine
    try:
        shadows.check_source(engine, pid)
        registry = BenchmarkRegistry(engine)
        now = datetime.now(UTC)
        wanted: list[tuple[str, BenchmarkRef | None]] = []
        for a in body.alternatives:
            ref = shadows.resolve_benchmark(registry, a.benchmark, now) \
                if a.kind in (shadows.SWITCH, shadows.HYBRID) else None  # fmt: skip
            wanted.append((a.kind, ref))
        entered: dict[str, dict[str, Decimal]] = {
            a.kind: a.weights for a in body.alternatives if a.weights
        }
        keys = [shadows.alternative_key(k, r) for k, r in wanted]
        have = {s.alternative for s in shadows.list_shadows(engine, pid)}
        if len(set(keys)) != len(keys) or have & set(keys):
            raise shadows.ShadowError("alternatives.exists", 409)
        if len(have) + len(keys) > shadows.LIMIT:
            raise shadows.ShadowError("alternatives.limit", 409)
        sim = _sim(request)
        _check_prices(request, pid, wanted, registry, now)
        for kind, ref in wanted:  # nothing is created if one of them is refused
            shadows.prepare(sim, registry, pid, kind, ref, now, entered.get(kind))
        out = []
        last = sim.last_day(pid)
        for kind, ref in wanted:
            sid = shadows.create_shadow(
                sim, registry, pid, kind, ref, now,
                lambda ids: _sync_instruments(request, ids), entered.get(kind),
            )  # fmt: skip
            out.append(ShadowOut(shadow_id=sid, alternative=shadows.alternative_key(kind, ref),
                                 job=_start(request, sim, sid, last)))  # fmt: skip
    except shadows.ShadowError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    return CreatedOut(shadows=out)


def _check_prices(
    request: Request,
    pid: str,
    wanted: list[tuple[str, BenchmarkRef | None]],
    registry: BenchmarkRegistry,
    now: datetime,
) -> None:
    """The target of a switch needs a price on the take-over day: no price is invented."""
    from foliosimlab.sim.engine import MAX_STALENESS_DAYS

    start = _sim(request).base_config(pid).start_date
    store = MarketStore(request.app.state.data_dir)
    for kind, ref in wanted:
        if kind not in (shadows.SWITCH, shadows.HYBRID) or ref is None:
            continue
        for iid in registry.verify(ref, now).definition.instruments:
            if store.price_as_of(iid, start, MAX_STALENESS_DAYS).close is None:
                raise shadows.ShadowError(f"alternatives.prices_missing:{iid}")


def _available(
    request: Request, pid: str, registry: BenchmarkRegistry, have: set[str]
) -> list[str]:
    """The alternatives that can still be added; a rebalance needs a tradable position, a hybrid
    a stock to rank."""
    now = datetime.now(UTC)
    ref = shadows.resolve_benchmark(registry, None, now)
    sim = _sim(request)
    out = []
    for kind in shadows.KINDS:
        key = shadows.alternative_key(
            kind, ref if kind in (shadows.SWITCH, shadows.HYBRID) else None
        )
        if key in have:
            continue
        if kind in (shadows.REBALANCE, shadows.HYBRID):
            try:
                shadows.prepare(sim, registry, pid, kind, ref, now)
            except shadows.ShadowError as exc:
                if not str(exc).startswith("alternatives.prices_missing"):
                    continue  # impossible for this depot (no position / no stock)
        out.append(key)
    return out


def _money(v: Decimal) -> str:
    return str(v)


def _entry(perf: dict[str, Any], as_of: str) -> dict[str, Any]:
    row = next(v for v in perf["valuations"] if v["day"] == as_of)
    m = perf["metrics"]
    return {
        "value": row["value"], "net_liquidation_value": row.get("net_liquidation_value"),
        "flags": row["flags"], "fees": m.get("fees"), "taxes": m.get("taxes"),
        "series": [
            {"day": v["day"], "value": v["value"],
             "net_liquidation_value": v.get("net_liquidation_value")}
            for v in perf["valuations"] if v["day"] <= as_of
        ],
    }  # fmt: skip


def _verdict(depot: dict[str, Any], alt: dict[str, Any]) -> dict[str, Any]:
    """The alternative minus the depot, after tax if both net values exist, else the value."""
    for basis, key in (("net", "net_liquidation_value"), ("value", "value")):
        a, d = alt[key], depot[key]
        if a is not None and d is not None:
            diff = Decimal(a) - Decimal(d)
            word = "better" if diff > 0 else "worse" if diff < 0 else "equal"
            return {"verdict": word, "basis": basis, "difference": _money(diff)}
    return {"verdict": "unavailable", "basis": None, "difference": None}


@router.get("/api/portfolios/{pid}/alternatives")
def get_alternatives(request: Request, pid: str) -> dict[str, Any]:
    """The depot and its alternatives on the last day all of them have, with the difference."""
    engine = request.app.state.engine
    if not admin.exists(engine, pid):
        raise HTTPException(404, "sim.portfolio_unknown")
    sim = _sim(request)
    cfg = sim.base_config(pid)
    if admin.is_shadow(engine, pid) or admin.kind_of(engine, pid) != "real":
        return {"portfolio_id": pid, "takeover": cfg.start_date.isoformat(), "limit": 0,
                "as_of": None, "depot": None, "alternatives": [], "available": []}  # fmt: skip
    registry = BenchmarkRegistry(engine)
    store = MarketStore(request.app.state.data_dir).cached()
    items = shadows.list_shadows(engine, pid)
    out: dict[str, Any] = {
        "portfolio_id": pid,
        "takeover": cfg.start_date.isoformat(),
        "limit": shadows.LIMIT,
        "as_of": None,
        "depot": None,
        "alternatives": [],
        "available": _available(request, pid, registry, {s.alternative for s in items}),
    }
    perfs = {
        x: performance(request, x, Decimal(0), store) for x in [pid, *(s.shadow_id for s in items)]
    }
    depot_last = sim.last_day(pid)
    ready = {
        s.shadow_id
        for s in items
        if sim.last_day(s.shadow_id) is not None
        and depot_last is not None
        and sim.last_day(s.shadow_id) >= depot_last  # type: ignore[operator]
    }
    # Only the alternatives that caught up with the depot decide the day all of them share.
    days = [
        {v["day"] for v in perfs[x]["valuations"] if v["value"] is not None} for x in [pid, *ready]
    ]
    common = set.intersection(*days) if days else set()
    if not common:
        out["alternatives"] = [_pending(s, sim, cfg.start_date) for s in items]
        return out
    as_of = max(common)
    out["as_of"] = as_of
    depot = _entry(perfs[pid], as_of)
    out["depot"] = depot
    for s in items:
        row: dict[str, Any] = {
            "shadow_id": s.shadow_id,
            "alternative": s.alternative,
            "kind": s.kind,
            "benchmark": s.benchmark,
            "last_day": _day(sim.last_day(s.shadow_id)),
            "in_sample_until": s.in_sample_until(cfg.start_date),
            "decided": _decided(engine, s),
        }
        if s.shadow_id in ready:
            alt = _entry(perfs[s.shadow_id], as_of)
            row |= {"status": "ok", **alt, **_verdict(depot, alt)}
        else:
            row |= {"status": "pending", "verdict": "pending", "basis": None, "difference": None}
        out["alternatives"].append(row)
    return out


def _decided(engine: Any, s: shadows.Shadow) -> bool | None:
    """Strategy shadows only: whether the strategy has traded on its own yet."""
    if s.kind not in shadows.STRATEGY_KINDS:
        return None
    return any(
        d.kind == "proposal" and d.outcome == "executed"
        for d in list_decisions(engine, s.shadow_id)
    )


def _day(d: date | None) -> str | None:
    return None if d is None else d.isoformat()


def _pending(s: shadows.Shadow, sim: Any, takeover: date) -> dict[str, Any]:
    return {"shadow_id": s.shadow_id, "alternative": s.alternative, "kind": s.kind,
            "benchmark": s.benchmark, "last_day": _day(sim.last_day(s.shadow_id)),
            "in_sample_until": s.in_sample_until(takeover),
            "status": "pending", "verdict": "pending", "basis": None,
            "difference": None}  # fmt: skip


def digest_line(engine: Any, data_dir: Any, pid: str) -> VsAlternatives | None:
    """Best and worst alternative of a depot since the take-over, EUR after tax, for the weekly
    digest; ``None`` if the depot has no shadows. Only comparisons on the net basis count."""
    if not shadows.list_shadows(engine, pid):
        return None
    shim = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(engine=engine, data_dir=data_dir))
    )
    out = get_alternatives(shim, pid)  # type: ignore[arg-type]
    takeover = date.fromisoformat(out["takeover"])
    if out["as_of"] is None:
        return VsAlternatives(takeover, takeover)
    found = [
        AlternativeDiff(a["alternative"], Decimal(a["difference"]))
        for a in out["alternatives"]
        if a["status"] == "ok" and a["basis"] == "net"
    ]
    result = VsAlternatives(takeover, date.fromisoformat(out["as_of"]))
    if found:
        result.best = max(found, key=lambda x: x.difference)
        result.worst = min(found, key=lambda x: x.difference)
    return result
