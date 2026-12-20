"""Strategy variants with out-of-sample adoption gates (vision principle 4).

A virtual investor may only switch to a parameter variant that beats its current
configuration out of sample, after fees and taxes.

* **Variants**: a parameter grid over the current strategy (dotted keys such as
  ``weights.AAA``) and the hard guardrails; at most ``max_variants`` combinations
  (more is refused, so the multiple-testing burden stays bounded). Every variant is
  validated through ``SimConfig``,
  ``make_strategy`` and, for instruments the grid introduces, ``strategy.inputs``.
* **Evaluation**: champion and every variant run through the walk-forward runner
  (``research.walkforward``: point-in-time reads, purge/embargo, fees and taxes by the
  engine). The calendar is capped at the portfolio's ``last_day``; data after the day the
  decision is taken is never read.
* **Gates**: the pre-registered promotion gates (``research.gates``, verified against
  their registration) decide. Fold score slot ``rank_ic`` carries the net TWR of the fold
  (after costs and taxes); ``turnover`` is traded value / mean NAV, ``max_drawdown`` the
  worst fold drawdown. The in-sample TWR (the span before the first test window) is
  reported for information only and never decides.
* **Multiple testing**: the number of variants tried is stored in the result; only the
  variant with the best mean fold score among those passing all gates is adoptable.
* **Outdated evaluations**: a stored evaluation is immutable. It is not adoptable
  (``variants.evaluation_outdated``) if its gates judged distorted values: before report
  version 6 the fold TWR and drawdown left out the costs of the first day, which differ
  between variants, so it is refused for every fee profile that charges anything; before
  version 5 also with savings, savings plans, withdrawals or paid-out dividends, which the
  drawdown gate counted as price movement. Before version 7 the same held for the costs of
  money put into an empty portfolio, so it is refused if fees are charged and a fold can be
  empty after its first day: no starting capital and no opening position, or a withdrawal plan.
* **Adoption** appends a new strategy config version (``sim.versions``) effective from the
  next simulation step; earlier versions and the ledger are never touched. Adoption and
  rejection are stored as immutable decision rows citing the evaluation and gate result.

Not investment advice; descriptive statistics of a simulation.
"""

from __future__ import annotations

import hashlib
import itertools
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import yaml
from sqlalchemy import Engine, text

from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.core.instruments import Instrument
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.store import MarketStore
from foliosimlab.research import gates as gate_mod
from foliosimlab.research.benchmarks import BenchmarkRef, BenchmarkRegistry
from foliosimlab.research.walkforward import (
    REPORT_VERSION,
    Mode,
    SplitSpec,
    WalkForwardSpec,
    _Loader,
    parse_spec,
    run_walkforward,
)
from foliosimlab.sim.config import GUARDRAIL_FIELDS, DividendMode, SimConfig
from foliosimlab.sim.engine import Simulator
from foliosimlab.sim.versions import (
    add_version,
    guardrails_of,
    list_plan_versions,
    list_versions,
)
from foliosimlab.strategy.factory import make_strategy
from foliosimlab.strategy.inputs import check_references, check_targets
from foliosimlab.tax.fees import FeeProfile

MAX_VARIANTS_LIMIT = 20
FLOW_NEUTRAL_REPORT_VERSION = 5  # first walk-forward report version with flow-neutral drawdown
FIRST_DAY_COSTS_REPORT_VERSION = 6  # first one whose fold returns include the first day's costs
EMPTY_OPENING_REPORT_VERSION = 7  # first one with the costs of money put into an empty portfolio
DEFAULT_MAX_VARIANTS = 8


class VariantError(ValueError):
    """Invalid grid, stale or unknown evaluation, or a variant that may not be adopted.

    The message is a key (``variants.<reason>``) optionally followed by ``:detail``.
    """


@dataclass(frozen=True, slots=True)
class VariantsConfig:
    grid: dict[str, list[Any]]
    max_variants: int
    benchmark: BenchmarkRef
    configured_at: datetime
    splits: SplitSpec
    calendar_start: date | None = None
    calendar_end: date | None = None


def parse_variants(source: str) -> VariantsConfig:
    """Parse the YAML/JSON variants config (floats stay exact text)."""
    raw = yaml.load(source, Loader=_Loader)  # noqa: S506 - SafeLoader subclass
    if not isinstance(raw, dict) or not isinstance(raw.get("grid"), dict) or not raw["grid"]:
        raise VariantError("variants.grid_missing")
    grid: dict[str, list[Any]] = {}
    for key, values in raw["grid"].items():
        if not isinstance(values, list) or not values:
            raise VariantError(f"variants.grid_values:{key}")
        grid[str(key)] = values
    maximum = int(raw.get("max_variants", DEFAULT_MAX_VARIANTS))
    if not 1 <= maximum <= MAX_VARIANTS_LIMIT:
        raise VariantError(f"variants.max_variants:1..{MAX_VARIANTS_LIMIT}")
    # benchmark, configured_at, splits and calendar bounds are parsed like a walk-forward config
    wf = parse_spec(
        yaml.safe_dump({**{k: raw[k] for k in ("benchmark", "configured_at", "splits") if k in raw},
                        **{k: str(raw[k]) for k in ("calendar_start", "calendar_end") if k in raw},
                        "sim": {"instruments": ["X"], "start_capital": "0"}})
    )  # fmt: skip
    return VariantsConfig(grid, maximum, wf.benchmark, wf.configured_at, wf.splits,
                          wf.calendar_start, wf.calendar_end)  # fmt: skip


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def _set_path(strategy: dict[str, Any], dotted: str, value: Any) -> None:
    *parents, leaf = dotted.split(".")
    node = strategy
    for p in parents:
        child = node.get(p)
        if not isinstance(child, dict):
            raise VariantError(f"variants.unknown_parameter:{dotted}")
        node = child
    if leaf not in node:
        raise VariantError(f"variants.unknown_parameter:{dotted}")
    node[leaf] = value


def expand_grid(
    base: SimConfig,
    grid: Mapping[str, list[Any]],
    maximum: int,
    exists: Callable[[str], bool],
) -> list[dict[str, Any]]:
    """Variants (``id``, ``params``, ``strategy``, ``guardrails``) other than the champion."""
    count = 1
    for values in grid.values():
        count *= len(values)
    if count > maximum:
        raise VariantError(f"variants.too_many:{count}>{maximum}")
    champion = (base.strategy, guardrails_of(base))
    out: list[dict[str, Any]] = []
    keys = list(grid)
    for combo in itertools.product(*(grid[k] for k in keys)):
        strategy = json.loads(json.dumps(base.strategy))  # deep copy of plain JSON data
        guards = guardrails_of(base)
        for key, value in zip(keys, combo, strict=True):
            if key in GUARDRAIL_FIELDS:
                guards[key] = None if value is None else str(value)
            else:
                _set_path(
                    strategy, key, value if isinstance(value, bool | int | list) else str(value)
                )
        try:
            SimConfig.from_dict({**base.to_dict(), "strategy": strategy,
                                 **{k: guards[k] for k in GUARDRAIL_FIELDS}})  # fmt: skip
            make_strategy(strategy)
            # only what the grid introduced: the stored champion is not judged again
            check_targets(strategy, already=base.strategy)
            check_references(strategy, base.instruments, exists, already=base.strategy)
        except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
            raise VariantError(
                f"variants.invalid:{dict(zip(keys, combo, strict=True))}: {exc}"
            ) from exc
        if (strategy, guards) == champion:
            continue  # identical to the current configuration
        params = dict(zip(keys, (None if v is None else str(v) for v in combo), strict=True))
        vid = "v" + hashlib.sha256(_canonical([strategy, guards]).encode()).hexdigest()[:10]
        out.append({"id": vid, "params": params, "strategy": strategy, "guardrails": guards})
    return out


def _fold_metrics(report: Mapping[str, Any]) -> dict[str, Any] | None:
    """Gate inputs from a walk-forward report; ``None`` if a fold could not be evaluated."""
    scores, dds, turns = [], [], []
    for fold in report["folds"]:
        s = fold["strategy"]
        if (
            s["status"] != "ok"
            or s["metrics"]["twr"] is None
            or s["metrics"]["max_drawdown"] is None
        ):
            return None
        scores.append(s["metrics"]["twr"])
        dds.append(Decimal(s["metrics"]["max_drawdown"]))
        turns.append(Decimal(s["turnover"] or "0"))
    return {"rank_ic": scores, "max_drawdown": str(min(dds)), "turnover": str(max(turns))}


def _mean(scores: list[str]) -> Decimal:
    return sum((Decimal(x) for x in scores), Decimal(0)) / len(scores)


def _in_sample_twr(wf: WalkForwardSpec, store: MarketStore, instruments: Mapping[str, Instrument],
                   registry: BenchmarkRegistry) -> str | None:  # fmt: skip
    """TWR over the span before the first test window (informational, never gating)."""
    one = SplitSpec(Mode.EXPANDING, 1, wf.splits.train_size, step=10**6)
    report = run_walkforward(WalkForwardSpec(wf.sim, wf.benchmark, wf.configured_at, one,
                                             wf.calendar_start, wf.calendar_end),
                             store, instruments, registry)  # fmt: skip
    s = report["folds"][0]["strategy"]
    return s["metrics"]["twr"] if s["status"] == "ok" else None


def evaluate_variants(
    engine: Engine,
    store: MarketStore,
    instruments: Mapping[str, Instrument],
    registry: BenchmarkRegistry,
    portfolio_id: str,
    cfg: VariantsConfig,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Evaluate the grid out of sample, store the result and the rejections, return it."""
    now = now or datetime.now(UTC)
    sim = Simulator(LedgerService(engine), store, engine)
    try:
        champion_cfg = sim.config(portfolio_id)
    except KeyError as exc:
        raise VariantError(f"variants.unknown_portfolio:{portfolio_id}") from exc
    last = sim.last_day(portfolio_id)
    if champion_cfg.opening_positions:  # walk-forward folds start from cash only
        raise VariantError("variants.opening_positions_not_modelled")
    if last is None:
        raise VariantError("variants.not_simulated")
    if cfg.calendar_end is not None and cfg.calendar_end > last:
        raise VariantError("variants.future_data")  # nothing after the decision day is read
    versions = list_versions(engine, portfolio_id)
    try:
        gates = gate_mod.verify_gates(engine, now.isoformat())
    except gate_mod.GateError as exc:
        raise VariantError(f"variants.gates:{exc}") from exc
    master = InstrumentMaster(engine)
    variants = expand_grid(
        champion_cfg, cfg.grid, cfg.max_variants, lambda i: master.get(i) is not None
    )
    if not variants:
        raise VariantError("variants.no_variants")
    end = cfg.calendar_end or last

    def run(sim_cfg: SimConfig) -> tuple[dict[str, Any], str | None]:
        wf = WalkForwardSpec(sim_cfg, cfg.benchmark, cfg.configured_at, cfg.splits,
                             cfg.calendar_start, end)  # fmt: skip
        return run_walkforward(wf, store, instruments, registry), _in_sample_twr(
            wf, store, instruments, registry
        )

    champ_report, champ_in = run(champion_cfg)
    champ_metrics = _fold_metrics(champ_report)
    if champ_metrics is None:
        raise VariantError("variants.champion_not_evaluable")
    results: list[dict[str, Any]] = []
    for v in variants:
        v_cfg = SimConfig.from_dict({**champion_cfg.to_dict(), "strategy": v["strategy"],
                                     **v["guardrails"]})  # fmt: skip
        report, in_sample = run(v_cfg)
        metrics = _fold_metrics(report)
        entry: dict[str, Any] = {**v, "config_hash": report["config_hash"],
                                 "in_sample_twr": in_sample, "metrics": metrics}  # fmt: skip
        if metrics is None:
            entry.update(gates=None, passed=False, mean_fold_score=None)
        else:
            res = gate_mod.evaluate(metrics, champ_metrics, gates)
            entry.update(gates=res, passed=all(res.values()),
                         mean_fold_score=str(_mean(metrics["rank_ic"])))  # fmt: skip
        results.append(entry)
    passers = [r for r in results if r["passed"]]
    best = max(passers, key=lambda r: Decimal(r["mean_fold_score"]))["id"] if passers else None
    for r in results:
        r["selected"] = r["id"] == best
    result: dict[str, Any] = {
        "report_version": REPORT_VERSION,
        "portfolio_id": portfolio_id,
        "base_version": versions[-1].version,
        "created_at": now.isoformat(),
        "decision_day": last.isoformat(),
        "gate": {"version": gates["version"], "hash": gate_mod.gate_hash(gates)},
        "champion": {"in_sample_twr": champ_in, "metrics": champ_metrics},
        "splits": cfg.splits.to_dict(),
        "benchmark": {"id": cfg.benchmark.id, "version": cfg.benchmark.version},
        "fold_score": "net TWR per test fold after fees and taxes (gate slot rank_ic)",
        "multiple_testing": {
            "n_trials": len(results),
            "selection": "best mean fold score among variants passing all gates",
        },
        "variants": results,
        "disclaimer": "Descriptive statistics of a simulation; not investment advice.",
    }
    eid = hashlib.sha256(_canonical(result).encode()).hexdigest()[:16]
    result["id"] = eid
    with engine.begin() as c:
        c.execute(
            text("INSERT INTO variant_evaluation VALUES (:i,:p,:b,:t,:gv,:gh,:n,:r)"),
            {"i": eid, "p": portfolio_id, "b": versions[-1].version, "t": now.isoformat(),
             "gv": gates["version"], "gh": result["gate"]["hash"], "n": len(results),
             "r": json.dumps(result, sort_keys=True)},
        )  # fmt: skip
        for r in results:
            if not r["passed"]:
                _decision(c, eid, portfolio_id, r["id"], "rejected",
                          "variants.gates_failed" if r["gates"] else "variants.not_evaluable",
                          r["gates"] or {}, None, now)  # fmt: skip
    return result


def _decision(c: Any, eid: str, pid: str, vid: str, outcome: str, reason: str | None,
              gates: Mapping[str, bool], version: int | None, now: datetime) -> None:  # fmt: skip
    c.execute(
        text("INSERT INTO variant_decision VALUES (:i,:e,:p,:v,:o,:r,:g,:cv,:t)"),
        {"i": f"{eid}:{vid}:{outcome}", "e": eid, "p": pid, "v": vid, "o": outcome, "r": reason,
         "g": json.dumps(gates, sort_keys=True), "cv": version, "t": now.isoformat()},
    )  # fmt: skip


def load_evaluation(engine: Engine, evaluation_id: str) -> dict[str, Any]:
    with engine.connect() as c:
        row = c.execute(text("SELECT result FROM variant_evaluation WHERE id=:i"),
                        {"i": evaluation_id}).first()  # fmt: skip
    if row is None:
        raise VariantError(f"variants.unknown_evaluation:{evaluation_id}")
    return dict(json.loads(row[0]))


def list_variant_decisions(engine: Engine, portfolio_id: str) -> list[dict[str, Any]]:
    with engine.connect() as c:
        rows = c.execute(
            text("SELECT * FROM variant_decision WHERE portfolio_id=:p ORDER BY created_at, id"),
            {"p": portfolio_id},
        ).mappings().all()  # fmt: skip
    return [{**r, "gate_results": json.loads(r["gate_results"])} for r in rows]


def _has_external_flows(engine: Engine, sim: Simulator, portfolio_id: str) -> bool:
    """Whether money can enter or leave the portfolio after its start.

    Savings plans are versioned apart from the strategy, so every plan version counts: a plan
    removed since the evaluation must not make it look free of flows.
    """
    base = sim.base_config(portfolio_id)
    return (
        base.savings_amount > 0
        or bool(base.savings_plans)
        or any(v.plans for v in list_plan_versions(engine, portfolio_id))
        or base.withdrawal is not None
        or base.dividend_mode is not DividendMode.REINVEST
    )


def _charges_fees(profile: FeeProfile) -> bool:
    """Whether any order can cost something (probed with a large order, so no fee rounds to 0)."""
    order = Decimal(10**9)
    return any(
        profile.fee(order, savings_plan=plan, stock=stock) > 0
        for plan in (False, True)
        for stock in (False, True)
    )


def _can_be_empty(config: SimConfig) -> bool:
    """Whether a fold can hold no money on a day after which money is paid in."""
    return config.withdrawal is not None or (
        config.start_capital == 0 and not config.opening_positions
    )


def _outdated(ev: Mapping[str, Any], engine: Engine, sim: Simulator, portfolio_id: str) -> bool:
    """Whether the gates of the evaluation judged values that are computed differently now."""
    # Evaluations stored without a version were all made before version 5.
    version = ev.get("report_version", 0)
    if version >= EMPTY_OPENING_REPORT_VERSION:
        return False
    base = sim.base_config(portfolio_id)
    if _charges_fees(base.fees()) and (
        version < FIRST_DAY_COSTS_REPORT_VERSION or _can_be_empty(base)
    ):
        return True
    return version < FLOW_NEUTRAL_REPORT_VERSION and _has_external_flows(engine, sim, portfolio_id)


def adopt_variant(
    engine: Engine, store: MarketStore, portfolio_id: str, evaluation_id: str, variant_id: str,
    now: datetime | None = None,
) -> dict[str, Any]:  # fmt: skip
    """Adopt the selected, gate-passing variant as a new config version (never edits history)."""
    now = now or datetime.now(UTC)
    ev = load_evaluation(engine, evaluation_id)
    if ev["portfolio_id"] != portfolio_id:
        raise VariantError("variants.wrong_portfolio")
    variant = next((v for v in ev["variants"] if v["id"] == variant_id), None)
    if variant is None:
        raise VariantError(f"variants.unknown_variant:{variant_id}")
    if not variant["passed"]:
        raise VariantError("variants.gates_failed")  # already recorded as rejected
    versions = list_versions(engine, portfolio_id)
    if versions[-1].version != ev["base_version"]:
        raise VariantError("variants.stale_evaluation")  # the configuration changed meanwhile
    sim = Simulator(LedgerService(engine), store, engine)
    if _outdated(ev, engine, sim, portfolio_id):
        raise VariantError("variants.evaluation_outdated")
    if not variant["selected"]:
        with engine.begin() as c:
            _decision(c, evaluation_id, portfolio_id, variant_id, "rejected",
                      "variants.not_selected", variant["gates"], None, now)  # fmt: skip
        raise VariantError("variants.not_selected")
    last = sim.last_day(portfolio_id)
    effective = (
        sim.base_config(portfolio_id).start_date if last is None else last + timedelta(days=1)
    )
    n = ev["multiple_testing"]["n_trials"]
    reason = (
        f"variant {variant_id} adopted: out-of-sample evaluation {evaluation_id}, gates v"
        f"{ev['gate']['version']} ({ev['gate']['hash'][:12]}) passed, {n} variants tried"
    )
    with engine.begin() as c:  # version and decision row are written together
        new = add_version(engine, portfolio_id, effective, reason, variant["strategy"],
                          variant["guardrails"], now, conn=c)  # fmt: skip
        _decision(c, evaluation_id, portfolio_id, variant_id, "adopted", None, variant["gates"],
                  new.version, now)  # fmt: skip
    return {"evaluation_id": evaluation_id, "variant_id": variant_id, "version": new.version,
            "effective_from": effective.isoformat(), "reason": reason}  # fmt: skip
