"""Shadow alternatives of a real depot (#367): the same depot, one decision made differently.

On request the depot's opening state (positions, cash, savings plans, dividends, fees, taxes) is
copied into new simulated portfolios that start on the take-over day and run in the daily run:

``keep``    the depot as it is: the same strategy, nothing sold;
``switch``  on the first day every tradable position is sold (fee, FIFO tax and Teilfreistellung
            as for any sale), the cash left is invested in the benchmark of the registry (default:
            the world ETF) and the savings plans are redirected to it;
``rebalance`` threshold rebalancing (strategy ``rebalance``) towards target weights taken from
            the opening state or entered; every sale pays fee, FIFO tax and Teilfreistellung;
``hybrid``  the rule-based hybrid strategy (``strategy/agents.py``): the benchmark's single
            instrument as core, the depot's stocks as universe.

``rebalance`` and ``hybrid`` are strategy shadows: they were chosen with hindsight of the days
between the take-over and their creation (*in-sample*, ``Shadow.in_sample_until``); only the days
after that are *out-of-sample*.

All alternatives share the depot's external cashflows, so their values are comparable: the
start capital and savings plans are copied at creation, and every real deposit or withdrawal
booked on the depot later (also back-dated) reaches each shadow as the same cashflow on the same
day (:func:`sync_cashflows`, #392). A shadow receives money only when the depot does (#402): a
plan instalment the depot only expects reaches neither; a confirmed execution reaches both, and
the shadow buys with it (``keep``: exactly the broker's purchase; ``switch``: the benchmark).
``keep`` is the depot without its other trades: it also takes the broker's dividends and their
taxes, fees, position corrections and Vorabpauschale debits, and like the depot it books nothing
it only expects. The other shadows decide for themselves: no other real booking reaches them.

A shadow is an ordinary portfolio plus a row in ``portfolio_shadow``; at most ``LIMIT`` per
depot, one per alternative. Descriptive simulation, not investment advice.
"""

from __future__ import annotations

import logging
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Engine, text

from foliosimlab.app import portfolio_admin as admin
from foliosimlab.app.language import get_language
from foliosimlab.core.events import (
    SOURCE_REAL,
    Buy,
    Deposit,
    DividendPaid,
    Fee,
    PositionCorrection,
    TaxPaid,
    TaxRefund,
)
from foliosimlab.core.instruments import InstrumentType
from foliosimlab.decisions.records import list_decisions
from foliosimlab.perf.compare import redirect_plans
from foliosimlab.research.benchmarks import BenchmarkError, BenchmarkRef, BenchmarkRegistry
from foliosimlab.sim import basis as price_basis
from foliosimlab.sim.config import GUARDRAIL_FIELDS, SimConfig
from foliosimlab.sim.engine import MIRROR, Simulator
from foliosimlab.sim.versions import add_plan_version, list_plan_versions, plan_instruments

LIMIT = 4
KEEP = "keep"
SWITCH = "switch"
REBALANCE = "rebalance"
HYBRID = "hybrid"
STRATEGY_KINDS = (REBALANCE, HYBRID)
KINDS = (KEEP, SWITCH, REBALANCE, HYBRID)
BAND = Decimal("0.05")  # rebalancing threshold: 5 percentage points off a target weight
DEFAULT_BENCHMARK = "msci-world"  # the world ETF of ``research/benchmarks.yaml``


log = logging.getLogger(__name__)


class ShadowError(ValueError):
    """The alternatives cannot be created; the message is a UI message key."""

    def __init__(self, key: str, status: int = 422) -> None:
        super().__init__(key)
        self.status = status


@dataclass(frozen=True, slots=True)
class Shadow:
    shadow_id: str
    source_id: str
    alternative: str  # ``keep`` | ``rebalance`` | ``switch|hybrid:<benchmark id>@<version>``
    created_at: str

    @property
    def kind(self) -> str:
        return self.alternative.partition(":")[0]

    @property
    def benchmark(self) -> str | None:
        return self.alternative.partition(":")[2] or None

    def in_sample_until(self, takeover: date) -> str | None:
        """Strategy shadows only: the day up to which the strategy was chosen with hindsight.

        ``None``: not a strategy shadow, or created on the take-over day (all of it is
        out-of-sample).
        """
        created = datetime.fromisoformat(self.created_at).date()
        if self.kind not in STRATEGY_KINDS or created <= takeover:
            return None
        return created.isoformat()


def alternative_key(kind: str, ref: BenchmarkRef | None) -> str:
    if kind in (KEEP, REBALANCE):
        return kind
    return f"{kind}:{ref}"


def list_shadows(engine: Engine, source_id: str) -> list[Shadow]:
    with engine.connect() as c:
        rows = c.execute(
            text("SELECT shadow_id, source_id, alternative, created_at FROM portfolio_shadow "
                 "WHERE source_id=:p ORDER BY created_at, shadow_id"),
            {"p": source_id},
        ).all()  # fmt: skip
    return [Shadow(*r) for r in rows]


def any_shadow(engine: Engine) -> bool:
    with engine.connect() as c:
        return c.execute(text("SELECT 1 FROM portfolio_shadow LIMIT 1")).first() is not None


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
    if kind == REBALANCE:
        return "Alternative: Rebalancing" if lang == "de" else "Alternative: rebalancing"
    if kind == HYBRID:
        return "Alternative: Hybrid-Strategie" if lang == "de" else "Alternative: hybrid strategy"
    word = "Umstieg in" if lang == "de" else "switch into"
    return f"Alternative: {word} {(benchmark or '').partition('@')[0]}"


def opening_weights(sim: Simulator, base: SimConfig) -> dict[str, Decimal]:
    """Target weights from the opening state: each tradable position's share of their total
    value at the close of the take-over day, six decimals, summing to exactly 1.

    A position without a price on that day stops the creation (no price is invented).
    """
    from foliosimlab.sim.engine import MAX_STALENESS_DAYS

    values: dict[str, Decimal] = {}
    for p in base.opening_positions:
        if not p.tradable:
            continue
        close = sim.store.price_as_of(p.instrument_id, base.start_date, MAX_STALENESS_DAYS).close
        if close is None:
            raise ShadowError(f"alternatives.prices_missing:{p.instrument_id}")
        values[p.instrument_id] = p.quantity * close
    total = sum(values.values(), Decimal(0))
    if total <= 0:
        raise ShadowError("alternatives.no_positions")
    step = Decimal("0.000001")
    weights = {i: (v / total).quantize(step) for i, v in values.items()}
    weights = {i: w for i, w in weights.items() if w > 0}
    biggest = max(weights, key=lambda i: (weights[i], i))
    weights[biggest] += 1 - sum(weights.values())  # rounding remainder
    return dict(sorted(weights.items()))


def check_entered_weights(weights: dict[str, Decimal], known: set[str]) -> dict[str, Decimal]:
    for iid, w in weights.items():
        if iid not in known:
            raise ShadowError(f"alternatives.weights_unknown:{iid}")
        if not Decimal(0) < w <= 1:
            raise ShadowError("alternatives.weights_invalid")
    if sum(weights.values()) != 1:
        raise ShadowError("alternatives.weights_invalid")
    return dict(sorted(weights.items()))


def hybrid_spec(core: str, universe: list[str]) -> dict[str, Any]:
    return {"version": 1, "kind": "hybrid", "core": core, "universe": sorted(universe),
            "holdings": min(3, len(universe))}  # fmt: skip


_SHORT = {
    "de": {KEEP: "Depot unverändert", REBALANCE: "Rebalancing", HYBRID: "Hybrid-Strategie",
           SWITCH: "Umstieg in {benchmark}"},
    "en": {KEEP: "keep the depot", REBALANCE: "rebalancing", HYBRID: "hybrid strategy",
           SWITCH: "switch into {benchmark}"},
}  # fmt: skip
_BENCHMARKS = {"de": {"msci-world": "Welt-ETF"}, "en": {"msci-world": "world ETF"}}


def short_name(alternative: str, lang: str) -> str:
    """A short name of an alternative key for messages."""
    kind, _, ref = alternative.partition(":")
    bench = ref.partition("@")[0]
    lang = "en" if lang == "en" else "de"
    return _SHORT[lang][kind].format(benchmark=_BENCHMARKS[lang].get(bench, bench))


def build_config(
    base: SimConfig,
    kind: str,
    weights: dict[str, Decimal] | None,
    spec: dict[str, Any] | None = None,
) -> SimConfig:
    """The shadow's creation config: the depot's, without guardrails, plus the alternative.

    ``spec``: the strategy of a strategy shadow (its instruments are added to the universe).
    """
    d = base.to_dict()
    d.update(dict.fromkeys(GUARDRAIL_FIELDS))  # a shadow is not subject to the depot's limits
    if spec is not None:
        d["strategy"] = spec
    if kind == SWITCH:
        assert weights is not None
        d["strategy"] = {"kind": "switch", "weights": {k: str(v) for k, v in weights.items()}}
        d["instruments"] = list(dict.fromkeys([*base.instruments, *weights]))
        if base.savings_plans is not None:
            d["savings_plans"] = [p.to_dict() for p in redirect_plans(base.savings_plans, weights)]
    return SimConfig.from_dict(d)


def prepare(
    sim: Simulator,
    registry: BenchmarkRegistry,
    source_id: str,
    kind: str,
    ref: BenchmarkRef | None,
    now: datetime,
    weights_in: dict[str, Decimal] | None = None,
) -> tuple[SimConfig, dict[str, Decimal] | None, Any]:
    """The creation config of the alternative, its redirect weights and the depot's plan
    versions; raises :class:`ShadowError` if it cannot be created. Writes nothing.

    ``weights_in``: entered target weights of a ``rebalance`` (default: the opening state's).
    """
    base = sim.base_config(source_id)
    plans = list_plan_versions(sim.db, source_id)
    weights: dict[str, Decimal] | None = None
    if kind == SWITCH:
        assert ref is not None
        try:
            weights = dict(registry.verify(ref, now).definition.weights)
        except BenchmarkError:
            raise ShadowError("alternatives.benchmark_unknown") from None
    spec: dict[str, Any] | None = None
    extra: list[str] = []
    if kind == REBALANCE:
        known = set(base.instruments) | set(plan_instruments(plans))
        target = check_entered_weights(weights_in, known) if weights_in else \
            opening_weights(sim, base)  # fmt: skip
        spec = {"version": 1, "kind": "rebalance", "band": str(BAND),
                "weights": {k: str(v) for k, v in target.items()}}  # fmt: skip
        extra = list(target)
    elif kind == HYBRID:
        assert ref is not None
        spec, extra = _hybrid(sim, registry, ref, base, plans, now)
    cfg = build_config(base, kind, weights, spec)
    universe = cfg.instruments if kind == SWITCH else tuple(
        dict.fromkeys([*cfg.instruments, *plan_instruments(plans), *extra])
    )  # fmt: skip
    if universe != cfg.instruments:  # plans may have added instruments
        cfg = SimConfig.from_dict({**cfg.to_dict(), "instruments": list(universe)})
    return cfg, weights, plans


def create_shadow(
    sim: Simulator,
    registry: BenchmarkRegistry,
    source_id: str,
    kind: str,
    ref: BenchmarkRef | None,
    now: datetime | None = None,
    sync_instruments: Any = None,
    weights_in: dict[str, Decimal] | None = None,
) -> str:
    """Create one shadow of ``source_id``; the caller checked the limit and advances it.

    ``sync_instruments(ids)`` registers the instruments of the new portfolio in the ledger.
    """
    now = now or datetime.now(UTC)
    engine = sim.db
    base = sim.base_config(source_id)
    cfg, weights, plans = prepare(sim, registry, source_id, kind, ref, now, weights_in)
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


def _hybrid(
    sim: Simulator,
    registry: BenchmarkRegistry,
    ref: BenchmarkRef,
    base: SimConfig,
    plans: Any,
    now: datetime,
) -> tuple[dict[str, Any], list[str]]:
    """The hybrid strategy: the benchmark's one instrument as core, the depot's stocks as pool."""
    try:
        core_ids = list(registry.verify(ref, now).definition.instruments)
    except BenchmarkError:
        raise ShadowError("alternatives.benchmark_unknown") from None
    if len(core_ids) != 1:
        raise ShadowError("alternatives.hybrid_core")
    core = core_ids[0]
    stocks = [
        i for i in dict.fromkeys([*base.instruments, *plan_instruments(plans)])
        if i != core and sim.ledger.get_instrument(i).type is InstrumentType.STOCK
    ]  # fmt: skip
    if not stocks:
        raise ShadowError("alternatives.hybrid_no_stocks")
    return hybrid_spec(core, stocks), [core, *stocks]


def admin_name(engine: Engine, portfolio_id: str) -> str:
    with engine.connect() as c:
        return str(c.execute(text("SELECT name FROM portfolio WHERE id=:p"),
                             {"p": portfolio_id}).scalar() or "")  # fmt: skip


def check_source(engine: Engine, portfolio_id: str) -> None:
    if not admin.exists(engine, portfolio_id):
        raise ShadowError("sim.portfolio_unknown", 404)
    if admin.is_shadow(engine, portfolio_id) or admin.kind_of(engine, portfolio_id) != "real":
        raise ShadowError("alternatives.not_a_real_depot")


REBUILT = "alternatives.rebuilt_426"


def rebuild_once(engine: Engine) -> list[str]:
    """Throw away the runs of all alternatives once, so the next daily run simulates them again.

    Before #432 alternatives started together shared one price view and could store wrong
    values. A stored run does not show whether it happened. Returns the shadows reset.
    """
    with engine.connect() as c:
        if c.execute(text("SELECT 1 FROM setting WHERE key=:k"), {"k": REBUILT}).first():
            return []
        ids = [r[0] for r in c.execute(text("SELECT shadow_id FROM portfolio_shadow"))]
    for sid in ids:
        admin.reset_run(engine, sid)
    with engine.begin() as c:  # last: a start cut short does it again
        c.execute(
            text("INSERT OR IGNORE INTO setting (key, value) VALUES (:k, '1')"), {"k": REBUILT}
        )
    return ids


def sync_cashflows(sim: Simulator, source_id: str, advance: bool = False) -> list[str]:
    """Make the shadows of a depot carry its real bookings (#392, #402).

    A booking entered or reversed on a day the shadow already simulated changes everything after
    it (what the shadow buys, sells, pays in tax), so the shadow's run is thrown away and
    simulated again from its start day with the bookings as they are now (events are never
    edited). So is a run that holds what the shadow must not have booked by itself. A booking
    that lies after the shadow's last day needs no reset: the next advance books it. Returns the
    shadows reset. ``advance``: simulate them again now (a failure stays for the daily run).
    """
    reset: list[str] = []
    for sid in admin.shadow_ids_of(sim.db, source_id):
        last = sim.last_day(sid)
        if last is None:
            continue  # not run yet: the first advance takes the bookings as they are
        wanted = {f.key: f.day for f in sim.mirrored_flows(sid)}
        booked = _booked_keys(sim, sid)
        stale = booked - wanted.keys()  # reversed after it was copied
        missing = {k for k, d in wanted.items() if k not in booked and d <= last}
        twice = _copied_twice(sim, sid)
        other = _read_other_closes(sim, source_id, sid)
        if stale or missing or twice or other or _booked_by_itself(sim, source_id, sid):
            admin.reset_run(sim.db, sid)
            reset.append(sid)
    if advance:
        for sid in reset:
            try:
                sim.advance(sid)
            except Exception:  # the daily run tries again and shows the stop
                log.exception("shadow %s could not be advanced after a cashflow change", sid)
    return reset


def _read_other_closes(sim: Simulator, source_id: str, shadow_id: str) -> bool:
    """Whether the run valued a day with a close the depot's run of that day did not have, or
    with another one (#422: alternatives simulated by earlier versions, or ahead of the depot)."""
    depot_last, last = sim.last_day(source_id), sim.last_day(shadow_id)
    if depot_last is None or last is None:
        return False
    return price_basis.read_other_closes(
        price_basis.load(sim.db, shadow_id),
        price_basis.load(sim.db, source_id),
        min(depot_last, last),
    )


def _booked_by_itself(sim: Simulator, source_id: str, shadow_id: str) -> bool:
    """Whether the run holds money or income the depot does not have (a run from before #402,
    or the depot's savings mode changed): a plan instalment the depot did not pay, an own
    purchase of an instalment the broker's execution replaced, or in the
    unchanged depot a dividend or a Vorabpauschale tax the simulation booked itself."""
    found = sim.shadow_source(shadow_id)
    assert found is not None
    keep = found[1] == KEEP and admin.kind_of(sim.db, source_id) == "real"
    unfunded = sim.unfunded_instalments(source_id)
    replaced = sim.replaced_instalments(source_id)
    for e in sim.ledger.events(shadow_id):
        cause = e.causation_id or ""
        if cause.startswith("savings:") and cause.count(":") == 2:
            plan, month = cause.split(":")[1:]
            ids = [plan]
            if found[1].startswith(SWITCH) and len(plan) > 3:  # may carry a redirect suffix
                ids.append(plan[:-3])
            keys = [f"savings:{i}:{month}" for i in ids]
            if isinstance(e, Deposit) and all(unfunded(k) for k in keys):
                return True
            if isinstance(e, Buy) and any(k in replaced for k in keys):
                return True
        if keep and isinstance(e, DividendPaid) and not cause.startswith(MIRROR):
            return True
        vorab = cause.startswith(f"{shadow_id}:vorabpauschale:")
        if keep and isinstance(e, TaxPaid | TaxRefund) and vorab and e.source != SOURCE_REAL:
            return True
    return False


def _copied_twice(sim: Simulator, shadow_id: str) -> bool:
    """Whether a later run of the unchanged depot took a copied booking over again (#402):
    the same copy booked twice, or rejected although it is booked."""
    found = sim.shadow_source(shadow_id)
    assert found is not None
    if found[1] != KEEP:  # only ``keep`` books copies directly
        return False
    copies = Counter(
        (type(e), getattr(e, "kind", None), getattr(e, "instrument_id", None), e.causation_id)
        for e in sim.ledger.events(shadow_id)
        if isinstance(e, Buy | Fee | DividendPaid | PositionCorrection)
        and (e.causation_id or "").startswith(MIRROR)
    )
    if any(n > 1 for n in copies.values()):
        return True
    booked = {key for *_, key in copies}
    return any(
        d.outcome == "rejected" and d.kind != "withdrawal" and d.payload.get("key") in booked
        for d in list_decisions(sim.db, shadow_id)
    )


def _booked_keys(sim: Simulator, shadow_id: str) -> set[str]:
    """The mirrored bookings a shadow has dealt with: booked events and settled records."""
    keys = sim.mirrored_keys(sim.ledger.events(shadow_id))
    keys |= {
        str(d.payload["key"])
        for d in list_decisions(sim.db, shadow_id)
        if str(d.payload.get("key", "")).startswith(MIRROR)
        and (d.kind != "withdrawal" or d.outcome in ("executed", "shortfall"))
    }  # fmt: skip
    return keys
