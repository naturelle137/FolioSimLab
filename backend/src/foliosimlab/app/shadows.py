"""Shadow alternatives of a real depot (#367): the same depot, one decision made differently.

On request the depot's opening state (positions, cash, savings plans, dividends, fees, taxes) is
copied into new simulated portfolios that start on the take-over day and run in the daily run:

``keep``    the depot as it is: the same strategy, nothing sold;
``switch``  on the first day every tradable position is sold (fee, FIFO tax and Teilfreistellung
            as for any sale), the cash left is invested in the benchmark of the registry (default:
            the world ETF) and the savings plans are redirected to it.

All alternatives share the depot's external cashflows, so their values are comparable. A shadow is
an ordinary portfolio plus a row in ``portfolio_shadow``; at most ``LIMIT`` per depot, one per
alternative. Descriptive simulation, not investment advice. Not modelled: transactions booked on
the depot after the shadows were created are not copied to them.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Engine, text

from foliosimlab.app import portfolio_admin as admin
from foliosimlab.app.language import get_language
from foliosimlab.perf.compare import redirect_plans
from foliosimlab.research.benchmarks import BenchmarkError, BenchmarkRef, BenchmarkRegistry
from foliosimlab.sim.config import GUARDRAIL_FIELDS, SimConfig
from foliosimlab.sim.engine import Simulator
from foliosimlab.sim.versions import add_plan_version, list_plan_versions, plan_instruments

LIMIT = 4
KEEP = "keep"
SWITCH = "switch"
DEFAULT_BENCHMARK = "msci-world"  # the world ETF of ``research/benchmarks.yaml``


class ShadowError(ValueError):
    """The alternatives cannot be created; the message is a UI message key."""

    def __init__(self, key: str, status: int = 422) -> None:
        super().__init__(key)
        self.status = status


@dataclass(frozen=True, slots=True)
class Shadow:
    shadow_id: str
    source_id: str
    alternative: str  # ``keep`` | ``switch:<benchmark id>@<version>``
    created_at: str

    @property
    def kind(self) -> str:
        return self.alternative.partition(":")[0]

    @property
    def benchmark(self) -> str | None:
        return self.alternative.partition(":")[2] or None


def alternative_key(kind: str, ref: BenchmarkRef | None) -> str:
    return KEEP if kind == KEEP else f"{SWITCH}:{ref}"


def list_shadows(engine: Engine, source_id: str) -> list[Shadow]:
    with engine.connect() as c:
        rows = c.execute(
            text("SELECT shadow_id, source_id, alternative, created_at FROM portfolio_shadow "
                 "WHERE source_id=:p ORDER BY created_at, shadow_id"),
            {"p": source_id},
        ).all()  # fmt: skip
    return [Shadow(*r) for r in rows]


def resolve_benchmark(registry: BenchmarkRegistry, name: str | None, now: datetime) -> BenchmarkRef:
    """The newest registered version of benchmark ``name`` (default: the world ETF)."""
    registry.register(now)  # the shipped definitions, idempotent
    wanted = name or DEFAULT_BENCHMARK
    versions = [r.definition.version for r in registry.list() if r.definition.id == wanted]
    if not versions:
        raise ShadowError("alternatives.benchmark_unknown")
    return BenchmarkRef(wanted, max(versions))


def _label(kind: str, benchmark: str | None, lang: str) -> str:
    if kind == KEEP:
        return "Alternative: Depot beibehalten" if lang == "de" else "Alternative: keep the depot"
    word = "Umstieg in" if lang == "de" else "switch into"
    return f"Alternative: {word} {(benchmark or '').partition('@')[0]}"


def build_config(base: SimConfig, kind: str, weights: dict[str, Decimal] | None) -> SimConfig:
    """The shadow's creation config: the depot's, without guardrails, plus the alternative."""
    d = base.to_dict()
    d.update(dict.fromkeys(GUARDRAIL_FIELDS))  # a shadow is not subject to the depot's limits
    if kind == SWITCH:
        assert weights is not None
        d["strategy"] = {"kind": "switch", "weights": {k: str(v) for k, v in weights.items()}}
        d["instruments"] = list(dict.fromkeys([*base.instruments, *weights]))
        if base.savings_plans is not None:
            d["savings_plans"] = [p.to_dict() for p in redirect_plans(base.savings_plans, weights)]
    return SimConfig.from_dict(d)


def create_shadow(
    sim: Simulator,
    registry: BenchmarkRegistry,
    source_id: str,
    kind: str,
    ref: BenchmarkRef | None,
    now: datetime | None = None,
    sync_instruments: Any = None,
) -> str:
    """Create one shadow of ``source_id``; the caller checked the limit and advances it.

    ``sync_instruments(ids)`` registers the instruments of the new portfolio in the ledger.
    """
    now = now or datetime.now(UTC)
    engine = sim.db
    base = sim.base_config(source_id)
    plans = list_plan_versions(engine, source_id)
    weights: dict[str, Decimal] | None = None
    if kind == SWITCH:
        assert ref is not None
        try:
            weights = dict(registry.verify(ref, now).definition.weights)
        except BenchmarkError:
            raise ShadowError("alternatives.benchmark_unknown") from None
    cfg = build_config(base, kind, weights)
    universe = tuple(dict.fromkeys([*cfg.instruments, *plan_instruments(plans)])) if kind == KEEP \
        else cfg.instruments  # fmt: skip
    if universe != cfg.instruments:  # keep: plans may have added instruments
        cfg = SimConfig.from_dict({**cfg.to_dict(), "instruments": list(universe)})
    if sync_instruments is not None:
        sync_instruments(list(cfg.instruments))
    pid = uuid.uuid4().hex
    name = admin_name(engine, source_id)
    lang = get_language(engine)
    benchmark = None if ref is None else str(ref)
    sim.create(pid, f"{name} – {_label(kind, benchmark, lang)}", cfg, now, kind="simulation")
    for v in plans[1:] if base.savings_plans is not None else plans:  # [0]: added by ``create``
        redirected = redirect_plans(v.plans, weights) if weights is not None else v.plans
        add_plan_version(engine, pid, v.effective_from, v.reason, redirected, now)
    with engine.begin() as c:
        c.execute(
            text("INSERT INTO portfolio_shadow VALUES (:s,:p,:a,:t)"),
            {"s": pid, "p": source_id, "a": alternative_key(kind, ref), "t": now.isoformat()},
        )
    return pid


def admin_name(engine: Engine, portfolio_id: str) -> str:
    with engine.connect() as c:
        return str(c.execute(text("SELECT name FROM portfolio WHERE id=:p"),
                             {"p": portfolio_id}).scalar() or "")  # fmt: skip


def check_source(engine: Engine, portfolio_id: str) -> None:
    if not admin.exists(engine, portfolio_id):
        raise ShadowError("sim.portfolio_unknown", 404)
    if admin.is_shadow(engine, portfolio_id) or admin.kind_of(engine, portfolio_id) != "real":
        raise ShadowError("alternatives.not_a_real_depot")
