"""Multi-agent comparison report: all virtual investors and passive benchmarks, one period.

Agents are the simulated portfolios (each runs its own strategy); benchmarks are registered
definitions (``research.benchmarks``) simulated over the same period with the cashflows, costs
and tax profile of the *reference* portfolio (the first one named). Everything is derived from
existing data: the ledger events, valuation snapshots and decision records of the portfolios,
which are only read. A benchmark is simulated in a scratch database that is discarded.

Per entry (period ``start`` .. ``end``):

* metrics from ``perf.compare.portfolio_metrics``; valuations already contain every fee and
  tax booked in the ledger, so the figures are after costs and taxes. Ledger events count for
  the period when they fall after ``start`` (the value of ``start`` already contains them) or,
  if ``start`` is the first valuation day of the portfolio, on or after it. In that case TWR,
  XIRR, CAGR and drawdown include the costs of that day (``perf.metrics``, inception); a period
  that starts later is measured from the value of ``start``. A benchmark is always a new
  portfolio and pays for its first purchases.
* decision counts by kind and outcome from the decision records of the period; "do nothing" is
  the number of strategy decisions that held (``strategy`` / ``hold``).
* crisis-rule triggers: the ``crisis`` records of the period (one per level change).
* ``split_closed_day``: days of the period whose stored value is wrong for a split on a closed
  day (``sim.opening.StoredSplitCheck``), with the instruments. The figures stay as stored and
  are distorted; the key is absent without such a day.
* adopted strategy variants whose new config version took effect within the period.
* the counterfactual "do nothing" delta (``sim.counterfactual``, alternative ``hold``; not of an
  alternative of a depot) from ``counterfactual_from`` (default ``start``) to the portfolio's last
  simulated day; a portfolio
  forked on its first day therefore compares against never investing. If the replay is not
  possible the entry carries ``status = not_available`` and the reason key; nothing is estimated.

A portfolio whose set-up (capital, savings, dividends, broker, tax) differs from the reference is
listed under ``conditions.differences``; metrics stay comparable but the report flags it.
A benchmark whose data stops more than ``MAX_STALENESS_DAYS`` before ``end`` is ``data_missing``.

Descriptive statistics of simulations; not investment advice.
"""

from __future__ import annotations

import html
import json
import tempfile
from collections import Counter
from collections.abc import Sequence
from contextlib import suppress
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from importlib.resources import files
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, text

from foliosimlab.app import portfolio_admin as admin
from foliosimlab.app.db import make_engine, run_migrations
from foliosimlab.app.instrument_registry import ledger_instrument
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.app.shadows import list_shadows
from foliosimlab.core.events import LedgerEvent
from foliosimlab.core.ledger import LedgerError
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.store import MarketStore
from foliosimlab.decisions.records import DecisionRecord, list_decisions
from foliosimlab.perf.compare import benchmark_config, portfolio_metrics, redirect_plans
from foliosimlab.research.benchmarks import BenchmarkRef, BenchmarkRegistry
from foliosimlab.sim.config import SimConfig
from foliosimlab.sim.counterfactual import Alternative, CounterfactualError, run_counterfactual
from foliosimlab.sim.engine import (
    MAX_STALENESS_DAYS,
    Followed,
    MirroredFlow,
    Simulator,
    with_plans,
)
from foliosimlab.sim.received import announced_instruments
from foliosimlab.sim.versions import (
    PlanVersion,
    add_plan_version,
    list_plan_versions,
    list_versions,
    plan_version_for,
    version_for,
)

REPORT_VERSION = 3  # 2, 3: risk figures annualised by the spacing of the prices (#321, #325)
DISCLAIMER = "Descriptive statistics of a simulation; not investment advice."
CONDITION_FIELDS = (
    "start_capital", "savings_amount", "savings_day", "savings_plans",
    "dividend_mode", "reinvest_share",
    "broker_profile", "fee_profile", "church_tax_rate", "joint", "freistellungsauftrag_share",
    "opening_positions",
)  # fmt: skip
METRIC_KEYS = ("twr", "xirr", "cagr", "volatility", "max_drawdown", "sharpe", "sortino",
               "turnover", "fees", "taxes", "dividends")  # fmt: skip
SPACING_KEYS = ("annualisation_flag", "steps_per_year")  # only if not daily


class ComparisonError(ValueError):
    """The report cannot be built; the message is a UI message key."""


def _jsonable(v: Any) -> Any:
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, list | tuple):
        return [_jsonable(x) for x in v]
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, date):
        return v.isoformat()
    return v


def _instalments(plans: Sequence[Any] | None) -> dict[tuple[Any, ...], Decimal] | None:
    """Money paid in per schedule, whatever instrument the plans buy."""
    if plans is None:
        return None
    out: dict[tuple[Any, ...], Decimal] = {}
    for q in plans:
        key = (q.day, q.start, q.end, q.pause_start, q.pause_end)
        out[key] = out.get(key, Decimal(0)) + q.amount
    return out


class _Window:
    def __init__(self, start: date, end: date, first_day: date) -> None:
        self.start, self.end, self.first_day = start, end, first_day

    def has(self, day: date) -> bool:
        """Whether something dated ``day`` belongs to the period (see module docstring)."""
        return (day > self.start or (day == self.start == self.first_day)) and day <= self.end


def _snapshots(engine: Engine, pid: str) -> list[Any]:
    with engine.connect() as c:
        return list(c.execute(
            text("SELECT day, total_cents, unpriced FROM valuation_snapshot "
                 "WHERE portfolio_id=:p ORDER BY day"),
            {"p": pid},
        ).all())  # fmt: skip


def _decision_summary(records: Sequence[DecisionRecord], win: _Window) -> dict[str, Any]:
    inside = [r for r in records if win.has(r.day)]
    counts = Counter((r.kind, r.outcome) for r in inside)
    return {
        "total": len(inside),
        "do_nothing": counts[("strategy", "hold")],
        "by_type": [{"kind": k, "outcome": o, "count": n} for (k, o), n in sorted(counts.items())],
    }


def _crisis_summary(records: Sequence[DecisionRecord], win: _Window) -> dict[str, Any]:
    rows = [r for r in records if r.kind == "crisis" and win.has(r.day)]
    levels = [{"day": r.day, "level": r.payload.get("level"), "outcome": r.outcome} for r in rows]
    by_level = Counter(str(x["level"]) for x in levels)
    return {"triggers": len(rows), "by_level": dict(sorted(by_level.items())), "events": levels}


def _adopted_variants(engine: Engine, pid: str, win: _Window) -> list[dict[str, Any]]:
    effective = {v.version: v.effective_from for v in list_versions(engine, pid)}
    with engine.connect() as c:
        rows = c.execute(
            text("SELECT evaluation_id, variant_id, config_version FROM variant_decision "
                 "WHERE portfolio_id=:p AND outcome='adopted' ORDER BY config_version"),
            {"p": pid},
        ).all()  # fmt: skip
    return [
        {"evaluation_id": r.evaluation_id, "variant_id": r.variant_id,
         "config_version": r.config_version, "effective_from": effective[r.config_version]}
        for r in rows
        if r.config_version in effective and win.has(effective[r.config_version])
    ]  # fmt: skip


def _counterfactual(
    engine: Engine, store: MarketStore, pid: str, fork: date, end: date, risk_free: Decimal
) -> dict[str, Any]:
    try:
        r = run_counterfactual(engine, store, pid, Alternative("hold"), fork, risk_free)
    except CounterfactualError as exc:
        return {"status": "not_available", "reason": str(exc)}
    return {
        "status": "ok", "fork_date": r["fork_date"], "as_of": r["as_of"],
        "matches_period": r["as_of"] == end.isoformat(),
        "final_value": r["actual"]["final_value"],
        "do_nothing_final_value": r["counterfactual"]["final_value"],
        "deltas": r["deltas"],  # do nothing minus actual
    }  # fmt: skip


def _entry(
    engine: Engine, ledger: LedgerService, pid: str, win: _Window, risk_free: Decimal
) -> dict[str, Any]:
    """Metrics and decision statistics of one simulated portfolio within the period."""
    rows = [r for r in _snapshots(engine, pid) if win.start <= date.fromisoformat(r.day) <= win.end]
    entry: dict[str, Any] = {"status": "ok", "metrics": None, "start_value": None,
                             "final_value": None}  # fmt: skip
    if any(r.unpriced for r in rows):
        entry["status"] = "unpriced_positions"  # never join returns across a gap
    elif len(rows) < 2:
        entry["status"] = "too_few_days"
    else:
        series = [(date.fromisoformat(r.day), Decimal(r.total_cents).scaleb(-2)) for r in rows]
        events: list[LedgerEvent] = [e for e in ledger.events(pid) if win.has(e.event_time.date())]
        metrics, _ = portfolio_metrics(
            series, events, risk_free, inception=series[0][0] == win.first_day
        )
        entry.update(metrics={k: metrics[k] for k in (*METRIC_KEYS, *SPACING_KEYS) if k in metrics},
                     start_value=series[0][1], final_value=series[-1][1])  # fmt: skip
    records = list_decisions(engine, pid)
    entry["decisions"] = _decision_summary(records, win)
    entry["crisis"] = _crisis_summary(records, win)
    return entry


def _benchmark_entry(
    engine: Engine, store: MarketStore, registry: BenchmarkRegistry, ref: BenchmarkRef,
    base: SimConfig, plans: list[PlanVersion], capital: Decimal, win: _Window,
    risk_free: Decimal, now: datetime, followed: tuple[list[MirroredFlow], Any, Any] | None = None,
) -> dict[str, Any]:  # fmt: skip
    cfg, reg = benchmark_config(registry, ref, now, base)
    cfg = SimConfig.from_dict({**cfg.to_dict(), "start_date": win.start.isoformat(),
                               "start_capital": str(capital)})  # fmt: skip
    source = LedgerService(engine)
    with tempfile.TemporaryDirectory(prefix="foliosimlab-cmp-") as tmp:
        scratch = make_engine(Path(tmp), scratch=True)
        try:
            run_migrations(scratch)
            ledger = LedgerService(scratch)
            master = InstrumentMaster(engine)
            for iid in cfg.instruments:
                try:
                    instrument = source.get_instrument(iid)
                except LedgerError:
                    if (found := master.get(iid)) is None:  # no data of it at all: say so
                        return _no_data_benchmark(ref, reg, cfg)
                    instrument = ledger_instrument(found)
                ledger.add_instrument(instrument)
            for iid in announced_instruments(store, cfg.instruments):
                with suppress(LedgerError):  # unknown: the run rejects the action visibly
                    ledger.add_instrument(source.get_instrument(iid))
            sim = Simulator(ledger, store, scratch, master=master)
            if followed is not None:
                flows, unfunded, replaced = followed
                sim.followed["benchmark"] = Followed(
                    flows, unfunded, reg.definition.weights, replaced
                )
            sim.create("benchmark", str(ref), cfg, now, kind="simulation")
            for v in plans:  # later changes of the reference's plans: the same cashflows
                add_plan_version(scratch, "benchmark", v.effective_from, v.reason,
                                 redirect_plans(v.plans, reg.definition.weights), now)  # fmt: skip
            sim.advance("benchmark", win.end)
            first = _snapshots(scratch, "benchmark")
            first_day = date.fromisoformat(first[0].day) if first else win.start
            last = sim.last_day("benchmark")
            bwin = _Window(win.start, win.end, first_day)
            entry = _entry(scratch, ledger, "benchmark", bwin, risk_free)
        finally:
            scratch.dispose()
    if last is None or last < win.end - timedelta(days=MAX_STALENESS_DAYS):
        entry.update(status="data_missing", metrics=None, start_value=None, final_value=None)
    entry.update(
        kind="benchmark", id=str(ref), name=reg.definition.id, strategy_kind=cfg.strategy["kind"],
        version=ref.version, content_hash=reg.content_hash,
    )  # fmt: skip
    return entry


def _no_data_benchmark(ref: BenchmarkRef, reg: Any, cfg: SimConfig) -> dict[str, Any]:
    empty = _Window(date.max, date.max, date.max)
    return {
        "status": "data_missing", "metrics": None, "start_value": None, "final_value": None,
        "decisions": _decision_summary([], empty), "crisis": _crisis_summary([], empty),
        "kind": "benchmark", "id": str(ref), "name": reg.definition.id,
        "strategy_kind": cfg.strategy["kind"], "version": ref.version,
        "content_hash": reg.content_hash,
    }  # fmt: skip


def build_comparison(
    engine: Engine,
    store: MarketStore,
    registry: BenchmarkRegistry,
    portfolio_ids: Sequence[str],
    benchmarks: Sequence[BenchmarkRef] = (),
    start: date | None = None,
    end: date | None = None,
    risk_free: Decimal = Decimal(0),
    counterfactual_from: date | None = None,
    now: datetime | None = None,
    alternatives: Sequence[str] = (),
) -> dict[str, Any]:
    """Build the comparison of ``portfolio_ids`` and ``benchmarks`` over ``start`` .. ``end``.

    Defaults to the period all portfolios cover. Raises ``KeyError`` for an unknown portfolio and
    ``ComparisonError`` for an impossible request. The portfolios are only read.

    ``alternatives``: shadows the report adds by itself. They never change the period: one that
    does not cover it is listed in ``left_out`` with the days it has.
    """
    now = now or datetime.now(UTC)
    if not portfolio_ids or len(set(portfolio_ids)) != len(portfolio_ids):
        raise ComparisonError("comparison.invalid_portfolios")
    ledger = LedgerService(engine)
    sim = Simulator(ledger, store, engine)
    configs = {p: sim.base_config(p) for p in portfolio_ids}  # KeyError: unknown portfolio
    spans: dict[str, tuple[date, date]] = {}
    for p in portfolio_ids:
        snaps = _snapshots(engine, p)
        if not snaps:
            raise ComparisonError("comparison.no_history")
        spans[p] = (date.fromisoformat(snaps[0].day), date.fromisoformat(snaps[-1].day))
    start = start or max(s for s, _ in spans.values())
    end = end or min(e for _, e in spans.values())
    if not start < end or any(not s <= start or not end <= e for s, e in spans.values()):
        raise ComparisonError("comparison.period_not_covered")
    chosen, left_out = list(portfolio_ids), []
    for p in alternatives:
        snaps = _snapshots(engine, p)
        first, last = date.fromisoformat(snaps[0].day), date.fromisoformat(snaps[-1].day)
        if first <= start and end <= last:
            chosen.append(p)
            configs[p], spans[p] = sim.base_config(p), (first, last)
        else:
            name = ledger.get_portfolio(p).name
            left_out.append({"id": p, "name": name, "first_day": first, "last_day": last})
    portfolio_ids = chosen
    fork = counterfactual_from or start
    ref_id = portfolio_ids[0]
    ref_cfg = configs[ref_id]
    plan_versions = {p: list_plan_versions(engine, p) for p in portfolio_ids}
    # The set-ups as of the end of the period, savings-plan changes included.
    final = {
        p: with_plans(c, plan_versions[p], plan_version_for(plan_versions[p], end))
        for p, c in configs.items()
    }
    linked = {s.shadow_id for s in list_shadows(engine, ref_id)}  # alternatives of the reference

    def differs(p: str, field: str) -> bool:
        mine, ref = getattr(final[p], field), getattr(final[ref_id], field)
        if field == "savings_plans" and p in linked:  # the same instalments, maybe another target
            mine, ref = _instalments(mine), _instalments(ref)
        return bool(mine != ref)

    differences = [
        {"portfolio_id": p, "field": f}
        for p in portfolio_ids[1:]
        for f in CONDITION_FIELDS
        if differs(p, f)
    ]
    agents: list[dict[str, Any]] = []
    split_reader = Simulator(ledger, store.cached(), engine)
    for p in portfolio_ids:
        win = _Window(start, end, spans[p][0])
        entry = _entry(engine, ledger, p, win, risk_free)
        strategy = version_for(list_versions(engine, p), end).strategy
        entry.update(
            kind="portfolio", id=p, name=ledger.get_portfolio(p).name,
            strategy_kind=strategy.get("kind"),
            variants=_adopted_variants(engine, p, win),
        )  # fmt: skip
        # An alternative takes its money from its depot, which a replay of it alone does not
        # have (#402): it gets no "do nothing" delta.
        if not admin.is_shadow(engine, p):
            entry["counterfactual"] = _counterfactual(engine, store, p, fork, end, risk_free)
        # The "do nothing" delta compares the values of the last simulated day.
        compared = entry.get("counterfactual", {}).get("as_of")
        if split := [
            d
            for d in split_reader.split_closed_days(p)
            if start <= d["day"] <= end or d["day"].isoformat() == compared
        ]:
            entry["split_closed_day"] = split
        agents.append(entry)
    opening = bool(ref_cfg.opening_positions)
    if opening and benchmarks and not agents[0]["start_value"]:
        raise ComparisonError("comparison.no_history")  # no opening value to start from
    # An existing depot: the benchmark starts with its whole value, not only the added cash.
    from_value = bool(agents[0]["start_value"]) and (opening or start != ref_cfg.start_date)
    capital = agents[0]["start_value"] if from_value else ref_cfg.start_capital
    followed = None
    if benchmarks and admin.kind_of(engine, ref_id) == "real":
        # The benchmark is paid what the depot is paid (#402). A start value holds that day's.
        since = start + timedelta(days=1) if from_value else start
        followed = (
            sim.depot_flows(ref_id, since),
            sim.unfunded_instalments(ref_id),
            sim.replaced_instalments(ref_id),
        )
    bench = [
        _benchmark_entry(engine, store, registry, ref, ref_cfg, plan_versions[ref_id], capital,
                         _Window(start, end, start), risk_free, now, followed)
        for ref in benchmarks
    ]  # fmt: skip
    entries = [*agents, *bench]
    twrs = {
        id(e): e["metrics"]["twr"]
        for e in entries
        if e["metrics"] and e["metrics"]["twr"] is not None
    }
    for e in entries:  # equal TWR, equal rank; entries without a TWR are not ranked
        e["rank"] = 1 + sum(v > twrs[id(e)] for v in twrs.values()) if id(e) in twrs else None
    out: dict[str, Any] = _jsonable({
        "report_version": REPORT_VERSION,
        "generated_at": now,
        "period": {"start": start, "end": end},
        "risk_free_rate": risk_free,
        "conditions": {
            "reference_portfolio": ref_id,
            "benchmark_capital": capital,
            **({"benchmark_opening_as_cash": True} if opening and benchmarks else {}),
            "identical": not differences,
            "differences": differences,
        },
        "agents": agents,
        "benchmarks": bench,
        **({"left_out": left_out} if left_out else {}),
        "disclaimer": DISCLAIMER,
    })  # fmt: skip
    return out


# -- export ---------------------------------------------------------------------------------------


def asset_text(*parts: str) -> str:
    """A packaged frontend asset (German labels, light theme); the source tree in development."""
    assets = files("foliosimlab.research").joinpath("report_assets")
    if not assets.is_dir():
        assets = Path(__file__).resolve().parents[4] / "frontend" / "src"
    return assets.joinpath(*parts).read_text(encoding="utf-8")


def _labels(lang: str = "de") -> dict[str, Any]:
    labels: dict[str, Any] = json.loads(asset_text("locales", f"{_lang(lang)}.json"))["comparison"]
    return labels


def _lang(lang: str) -> str:
    return lang if lang in {"de", "en"} else "de"


def _theme() -> str:
    return asset_text("theme", "light.css")


def _table(report: dict[str, Any], labels: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    na = labels["unavailable"]

    def pct(v: str | None) -> str:
        return na if v is None else f"{Decimal(v) * 100:.2f} %"

    def money(v: str | None) -> str:
        return na if v is None else f"{Decimal(v):.2f}"

    head = [labels[k] for k in ("rank", "name", "kind", "strategy", "status", "twr", "xirr",
                                "maxDrawdown", "fees", "taxes", "finalValue")]  # fmt: skip
    rows = []
    for e in (*report["agents"], *report["benchmarks"]):
        m = e["metrics"] or {}
        rows.append([
            str(e["rank"] or na), e["name"], labels[e["kind"]], str(e["strategy_kind"]),
            labels["statuses"].get(e["status"], e["status"]), pct(m.get("twr")),
            pct(m.get("xirr")), pct(m.get("max_drawdown")), money(m.get("fees")),
            money(m.get("taxes")), money(e["final_value"]),
        ])  # fmt: skip
    return head, rows


def _decision_rows(
    report: dict[str, Any], labels: dict[str, Any]
) -> tuple[list[str], list[list[str]]]:
    head = [labels[k] for k in ("name", "decisionsTotal", "doNothing", "crisisTriggers",
                                "adoptedVariants", "doNothingDelta")]  # fmt: skip
    na = labels["unavailable"]
    rows = []
    for e in (*report["agents"], *report["benchmarks"]):
        cf = e.get("counterfactual")
        delta = na
        if cf and cf["status"] == "ok" and cf["deltas"]["final_value"] is not None:
            delta = f"{Decimal(cf['deltas']['final_value']):+.2f}"
        elif cf:
            delta = labels["notAvailable"]
        rows.append([
            e["name"], str(e["decisions"]["total"]), str(e["decisions"]["do_nothing"]),
            str(e["crisis"]["triggers"]), str(len(e.get("variants", []))) if cf else na, delta,
        ])  # fmt: skip
    return head, rows


def _type_rows(report: dict[str, Any], labels: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    head = [labels[k] for k in ("name", "decisionType", "decisionOutcome", "count")]
    rows = [
        [e["name"], labels["kinds"].get(t["kind"], t["kind"]),
         labels["outcomes"].get(t["outcome"], t["outcome"]), str(t["count"])]
        for e in (*report["agents"], *report["benchmarks"])
        for t in e["decisions"]["by_type"]
    ]  # fmt: skip
    return head, rows


def _split_notes(report: dict[str, Any], lang: str) -> list[str]:
    """One line per portfolio and affected day; empty without any."""
    colon = ": "
    return [
        e["name"] + colon
        + (d["day"] if _lang(lang) == "en" else f"{date.fromisoformat(d['day']):%d.%m.%Y}")
        + colon
        + ", ".join(f"{i['name']} ({i['instrument_id']})" for i in d["instruments"])
        for e in report["agents"]
        for d in e.get("split_closed_day", [])
    ]  # fmt: skip


def _left_out_notes(report: dict[str, Any], lang: str) -> list[str]:
    """One line per alternative that does not cover the period; empty without any."""

    def day(value: str) -> str:
        return value if _lang(lang) == "en" else f"{date.fromisoformat(value):%d.%m.%Y}"

    return [
        f"{e['name']}: {day(e['first_day'])} – {day(e['last_day'])}"
        for e in report.get("left_out", [])
    ]


def render_markdown(report: dict[str, Any], lang: str = "de") -> str:
    labels = _labels(lang)

    def md(head: list[str], rows: list[list[str]]) -> str:
        lines = ["| " + " | ".join(head) + " |", "|" + " --- |" * len(head)]
        lines += ["| " + " | ".join(c.replace("|", "\\|") for c in r) + " |" for r in rows]
        return "\n".join(lines)

    p = report["period"]
    cond = report["conditions"]
    split = _split_notes(report, lang)
    notice = (
        [labels["splitClosedDay"]["title"], "", *(f"- {n}" for n in split), "",
         labels["splitClosedDay"]["effect"], ""]
        if split else []
    )  # fmt: skip
    if left := _left_out_notes(report, lang):
        notice += [labels["leftOut"], "", *(f"- {n}" for n in left), ""]
    parts = [
        f"# {labels['title']}", "",
        f"{labels['period']}: {p['start']} – {p['end']}  ", f"{labels['disclaimer']}", "",
        *notice,
        f"## {labels['metrics']}", "", md(*_table(report, labels)), "",
        f"## {labels['decisions']}", "", md(*_decision_rows(report, labels)), "",
        f"## {labels['decisionTypes']}", "", md(*_type_rows(report, labels)), "",
        f"## {labels['conditions']}", "",
        labels["identical"] if cond["identical"] else labels["differing"],
    ]  # fmt: skip
    if cond.get("benchmark_opening_as_cash"):
        parts.append(labels["openingAsCash"])
    parts += [f"- {d['portfolio_id']}: {d['field']}" for d in cond["differences"]]
    return "\n".join(parts) + "\n"


def render_html(report: dict[str, Any], lang: str = "de") -> str:
    labels = _labels(lang)

    def esc(v: object) -> str:
        return html.escape(str(v))

    def tbl(head: list[str], rows: list[list[str]]) -> str:
        th = "".join(f'<th scope="col">{esc(h)}</th>' for h in head)
        body = "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>" for r in rows)
        table = f"<table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>"
        return f'<div class="scroll">{table}</div>'

    cond = report["conditions"]
    notes = "".join(
        f"<li>{esc(d['portfolio_id'])}: {esc(d['field'])}</li>" for d in cond["differences"]
    )
    p = report["period"]
    split = _split_notes(report, lang)
    split_notice = ""
    if split:
        items = "".join(f"<li>{esc(n)}</li>" for n in split)
        split_notice = (
            f"<section><p><strong>{esc(labels['splitClosedDay']['title'])}</strong></p>"
            f"<ul>{items}</ul><p>{esc(labels['splitClosedDay']['effect'])}</p></section>"
        )
    left_notice = ""
    if left := _left_out_notes(report, lang):
        items = "".join(f"<li>{esc(n)}</li>" for n in left)
        left_notice = f"<section><p>{esc(labels['leftOut'])}</p><ul>{items}</ul></section>"
    style = (
        "body{margin:0;background:var(--color-bg);color:var(--color-text);"
        "font-family:var(--font-family);line-height:var(--line-height)}"
        "main{max-width:70rem;margin:auto;padding:var(--space-4)}"
        "section{background:var(--color-surface);padding:var(--space-4);margin-block:var(--space-4)}"
        ".scroll{overflow-x:auto}table{border-collapse:collapse;width:100%}"
        "th,td{text-align:left;padding:var(--space-2);border-bottom:1px solid var(--color-border)}"
    )

    def section(title: str, body: str) -> str:
        return f"<section><h2>{esc(title)}</h2>{body}</section>"

    head = (
        f'<!doctype html><html lang="{_lang(lang)}" data-theme="light"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{esc(labels['title'])}</title><style>{_theme()} {style}</style></head>"
    )
    verdict = labels["identical"] if cond["identical"] else labels["differing"]
    opening = (
        f"<p>{esc(labels['openingAsCash'])}</p>" if cond.get("benchmark_opening_as_cash") else ""
    )
    return (
        f"{head}<body><main><h1>{esc(labels['title'])}</h1>"
        f"<p>{esc(labels['period'])}: {esc(p['start'])} – {esc(p['end'])}</p>"
        f"<p>{esc(labels['disclaimer'])}</p>"
        + split_notice
        + left_notice
        + section(labels["metrics"], tbl(*_table(report, labels)))
        + section(labels["decisions"], tbl(*_decision_rows(report, labels)))
        + section(labels["decisionTypes"], tbl(*_type_rows(report, labels)))
        + section(labels["conditions"], f"<p>{esc(verdict)}</p><ul>{notes}</ul>{opening}")
        + "</main></body></html>"
    )


def write_report(report: dict[str, Any], data_dir: Path, lang: str = "de") -> dict[str, Path]:
    """Write ``.md``, ``.html`` and ``.json`` of the report to ``<data_dir>/reports/comparison/``.

    The file name carries the period and the SHA-256 prefix of the JSON, so a different report
    never replaces an earlier one and the same content is written once.
    """
    import hashlib

    body = (json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode()
    p = report["period"]
    stem = f"comparison-{p['start']}-{p['end']}-{hashlib.sha256(body).hexdigest()[:12]}"
    folder = data_dir / "reports" / "comparison"
    folder.mkdir(parents=True, exist_ok=True)
    out = {"json": folder / f"{stem}.json", "md": folder / f"{stem}.md",
           "html": folder / f"{stem}.html"}  # fmt: skip
    out["json"].write_bytes(body)
    out["md"].write_text(render_markdown(report, lang), encoding="utf-8")
    out["html"].write_text(render_html(report, lang), encoding="utf-8")
    return out
