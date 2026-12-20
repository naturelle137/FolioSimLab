"""Performance derived from immutable ledger events and valuation snapshots."""

from collections.abc import Iterator
from datetime import UTC, date, datetime, time
from decimal import Decimal
from functools import cached_property
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import Engine, text

from foliosimlab.api.portfolios import _sim
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.app.optimise_service import run_optimise
from foliosimlab.core.events import (
    TAX_BOOKINGS,
    Fee,
    Sell,
    TaxPaid,
    TaxRefund,
)
from foliosimlab.core.instruments import InstrumentType
from foliosimlab.core.ledger import LedgerState
from foliosimlab.core.money import Money, round_cents
from foliosimlab.data.adjust import return_closes
from foliosimlab.data.instruments import InstrumentMaster, instrument_labels
from foliosimlab.data.store import AsOfResult, AsOfStatus, MarketStore
from foliosimlab.perf.compare import external_flows, portfolio_metrics
from foliosimlab.perf.metrics import daily_returns
from foliosimlab.perf.optimise import OBJECTIVES, OptimiseError
from foliosimlab.perf.projection import NOT_MODELLED, WithdrawalTax, project
from foliosimlab.perf.withdrawals import Snapshot, withdrawal_report
from foliosimlab.sim import basis as price_basis
from foliosimlab.sim.config import SimConfig
from foliosimlab.sim.counterfactual import (
    CounterfactualError,
    alternative_from_dict,
    run_counterfactual,
)
from foliosimlab.sim.engine import MAX_STALENESS_DAYS, booked_fund_prices
from foliosimlab.sim.opening import (
    SplitKey,
    Splits,
    StoredSplitCheck,
    booked_splits,
    price_at,
)
from foliosimlab.sim.received import instrument_map
from foliosimlab.tax.engine import VORAB_START_LATE, TaxEngine, TaxNotModelled
from foliosimlab.tax.rules import TEILFREISTELLUNG

router = APIRouter()


# What ``performance`` derives from the hypothetical sale of all positions on each stored day:
# the net liquidation value and its notices, only the notices, or nothing.
Liquidation = Literal["values", "flags", "none"]


def performance(
    request: Request,
    pid: str,
    risk_free: Decimal,
    store: MarketStore | None = None,
    liquidation: Liquidation = "values",
) -> dict[str, Any]:
    """``store``: the cached market view of the current request (default: a new one).

    ``flags``: every day carries the same ``flags`` as with ``values``, but no
    ``net_liquidation_value``. The sale's notices and whether it can be taxed depend only on
    the tax year, the instruments and currencies of the lots sold and the flag codes the ledger
    has raised so far, so one trial sale per combination answers for all its days.
    ``none``: no tax replay and no liquidation notices; ``metrics`` and ``series`` are
    unaffected.
    """
    sim = _sim(request)
    try:
        cfg = sim.config(pid)
    except KeyError:
        raise HTTPException(404, "sim.portfolio_unknown") from None
    ledger = LedgerService(request.app.state.engine)
    events = ledger.events(pid)
    instruments = instrument_map(ledger, cfg.instruments, events)
    store = store or MarketStore(request.app.state.data_dir).cached()
    with request.app.state.engine.connect() as c:
        rows = c.execute(
            text(
                "SELECT day, cash_cents, positions_cents, total_cents, unpriced "
                "FROM valuation_snapshot WHERE portfolio_id=:p ORDER BY day"
            ),
            {"p": pid},
        ).all()
    # Ledger and tax state are carried forward; each event is applied once.
    state = LedgerState(pid, ledger.get_portfolio(pid).allow_negative_cash)
    # ``None`` once an event cannot be taxed: every later day includes that event.
    rules_from = sim.split_rules_from(pid)
    tax: TaxEngine | None = None
    if liquidation != "none":
        tax = TaxEngine(
            pid,
            instruments,
            cfg.tax_profile(),
            booked_fund_prices(request.app.state.engine, store, pid, rules_from, sim.last_day(pid)),
            rules_from,
            sim.credit_rules_from(pid),
            events,
        )
    # ``flags`` mode: notices of the trial sale per combination, ``None`` if not modelled.
    trials: dict[tuple[Any, ...], list[str] | None] = {}
    applied = 0
    replayed = tax  # keeps the notices raised up to the point where ``tax`` is given up
    splits = Splits(store, cfg)
    booked: set[SplitKey] = set()
    valuations: list[dict[str, Any]] = []
    split_days = StoredSplitCheck(store, cfg, MAX_STALENESS_DAYS).days(
        pid, ledger.get_portfolio(pid).allow_negative_cash, events, rows
    )
    master = InstrumentMaster(request.app.state.engine)
    booked_prices = _BookedPrices(request.app.state.engine, store, cfg, pid)
    for row in rows:
        day = date.fromisoformat(row.day)
        at = datetime.combine(day, time.max, tzinfo=UTC)
        while applied < len(events) and events[applied].event_time <= at:
            e = events[applied]
            applied += 1
            state.apply(e)
            booked |= booked_splits((e,))
            if tax is not None and not isinstance(e, TAX_BOOKINGS):
                try:
                    tax.process(e)
                except (TaxNotModelled, ValueError):
                    tax = None
        if tax is not None:
            # As ``Simulator.advance``: the Vorabpauschale due at the turn of the year is
            # booked (and in ``total_cents``) even without a ledger event in the new year.
            try:
                tax.start_day(day)
            except (TaxNotModelled, ValueError):
                tax = None
        wrong = split_days.get(day)
        net = None
        flags = []
        if row.unpriced:
            flags = ["performance.price_missing"]
        elif liquidation == "none":
            pass
        elif tax is None:
            flags = ["performance.liquidation_not_modelled"]
        else:
            try:
                sales: list[Sell] = []
                stale = False
                locked = False
                positions = state.positions()
                unbooked = splits.uncounted(positions, booked)
                prices = booked_prices(
                    positions,
                    day,
                    unbooked,
                    wrong.positions_cents if wrong else row.positions_cents,
                )
                for iid, qty in sorted(positions.items()):
                    if iid in cfg.locked():  # cannot be sold: stays at its carrying value
                        locked = True
                        continue
                    price = prices[iid]
                    assert price.close is not None
                    if qty <= 0 or price.close <= 0:  # the ledger refuses such a sale
                        raise ValueError("performance.liquidation_not_modelled")
                    stale = stale or price.status is AsOfStatus.STALE
                    sales.append(
                        Sell(
                            portfolio_id=pid,
                            event_time=at,
                            instrument_id=iid,
                            quantity=qty,
                            price=price.close,
                            currency=instruments[iid].currency,
                        )
                    )
                if liquidation == "values":
                    costs, codes = _sell_all(tax, cfg, sales)
                    total = row.total_cents
                    if wrong:  # start from the correct value; the stored one stays as it is
                        total += wrong.positions_cents - row.positions_cents
                    net = str(Decimal(total).scaleb(-2) - costs)
                else:
                    sold = {s.instrument_id for s in sales}
                    key = (
                        day.year,
                        frozenset(f.code for f in tax.flags),
                        frozenset(
                            (x.instrument_id, x.currency)
                            for x in state.lots
                            if x.instrument_id in sold
                        ),
                    )
                    if key not in trials:
                        try:
                            trials[key] = _sell_all(tax, cfg, sales)[1]
                        except (TaxNotModelled, ValueError):
                            trials[key] = None
                    known = trials[key]
                    if known is None:
                        raise TaxNotModelled("sale not modelled")
                    codes = known
                flags = list(codes)
                if stale:
                    flags.append("performance.price_stale")
                if locked:
                    flags.append("performance.not_tradable_not_liquidated")
            except _PricesChanged:
                flags = ["performance.liquidation_price_changed"]
            except (TaxNotModelled, ValueError):
                flags = ["performance.liquidation_not_modelled"]
        if wrong:
            flags.append("performance.split_closed_day_value")
        valuations.append(
            {
                "day": row.day,
                "cash": str(Decimal(row.cash_cents).scaleb(-2)),
                "market_value": None
                if row.unpriced
                else str(Decimal(row.positions_cents).scaleb(-2)),
                "value": None if row.unpriced else str(Decimal(row.total_cents).scaleb(-2)),
                **({"net_liquidation_value": net} if liquidation == "values" else {}),
                "flags": flags,
            }
        )
        if wrong:
            valuations[-1]["split_closed_day_instruments"] = instrument_labels(
                master, wrong.instruments
            )
    # Never join returns across an unpriced observation.
    valid = all(v["value"] is not None for v in valuations)
    series = (
        [(date.fromisoformat(v["day"]), Decimal(v["value"])) for v in valuations] if valid else []
    )
    # The snapshots start on the portfolio's first day.
    metrics, index = portfolio_metrics(series, events, risk_free, inception=True)
    return {
        "portfolio_id": pid,
        "valuations": valuations,
        "metrics": {k: str(v) if isinstance(v, Decimal) else v for k, v in metrics.items()},
        "risk_free_rate": str(risk_free),
        "risk_free_source": "configured" if risk_free else "zero_no_ecb_rate",
        "series": [{"day": d.isoformat(), "value": str(v)} for d, v in index],
        "tax_notices": _tax_notices(replayed, master),
    }


class _PricesChanged(Exception):
    """No known closes give the stored positions value of a day."""


class _BookedPrices:
    """The prices that give the stored positions value of a day (#309).

    The cache answers almost every day. Where it does not give the stored value (a price added
    or changed since), the closes the runs of that day saw are read (``sim.basis``), latest
    first, as late bookings revalue a day. If those do not give it either (simulated before
    #246), no sale is valued: two prices are never mixed.
    """

    def __init__(self, engine: Engine, store: MarketStore, cfg: SimConfig, pid: str) -> None:
        self.engine, self.store, self.cfg, self.pid = engine, store, cfg, pid

    @cached_property
    def seen(self) -> price_basis.ReplayStore:
        basis = price_basis.load(self.engine, self.pid)
        return price_basis.ReplayStore(self.store.data_dir, basis)

    def __call__(
        self,
        positions: dict[str, Decimal],
        day: date,
        unbooked: set[SplitKey],
        positions_cents: int,
    ) -> dict[str, AsOfResult]:
        missing = False
        for store in self._views(day):
            prices = {
                iid: price_at(store, self.cfg, iid, day, MAX_STALENESS_DAYS, unbooked=unbooked)
                for iid in positions
            }
            closes = {iid: r.close for iid, r in prices.items() if r.close is not None}
            if len(closes) < len(positions):
                missing = True
                continue
            value = sum((round_cents(q * closes[i]) for i, q in positions.items()), Decimal(0))
            if value == Decimal(positions_cents).scaleb(-2):
                return prices
        if missing:
            raise ValueError("performance.price_missing")
        raise _PricesChanged

    def _views(self, day: date) -> Iterator[MarketStore]:
        yield self.store
        for batch in reversed(self.seen.batches(day)):
            self.seen.set_day(day, batch)
            yield self.seen


def _tax_notices(tax: TaxEngine | None, master: InstrumentMaster) -> list[dict[str, Any]]:
    """Tax flags that need the instrument and the year to be understood."""
    if tax is None:
        return []
    out = []
    found = {(f.instrument_id, f.tax_year) for f in tax.flags_with(VORAB_START_LATE)}
    for iid, year in sorted((str(i), y) for i, y in found):
        m = master.get(iid)
        out.append(
            {
                "code": VORAB_START_LATE,
                "instrument_id": iid,
                "name": m.name if m else iid,
                "year": year,
            }
        )
    return out


def _sell_all(tax: TaxEngine, cfg: SimConfig, sales: list[Sell]) -> tuple[Decimal, list[str]]:
    """Fees plus taxes of selling ``sales`` now, and the tax notices; ``tax`` stays unchanged."""
    trial = tax.fork()
    costs = Decimal(0)
    for sale in sales:
        fee = cfg.fees().fee(round_cents(sale.quantity * sale.price))
        costs += fee
        # As ``Simulator._sell``: the fee follows its sale and reduces the taxable
        # gain (§ 20 Abs. 4 Satz 1 EStG).
        booked_tax = trial.process(sale)
        if fee > 0:
            booked_tax += trial.process(
                Fee(
                    portfolio_id=sale.portfolio_id,
                    event_time=sale.event_time,
                    amount=Money(fee, sale.currency),
                    instrument_id=sale.instrument_id,
                )
            )
        for event in booked_tax:
            if isinstance(event, TaxPaid):
                costs += event.amount.amount
            elif isinstance(event, TaxRefund):
                costs -= event.amount.amount
    return costs, sorted({f.code for f in trial.flags})


@router.get("/api/portfolios/{pid}/performance")
def get_performance(
    request: Request, pid: str, risk_free: Decimal = Decimal(0), net_values: bool = True
) -> dict[str, Any]:
    """``net_values=false`` leaves out ``net_liquidation_value``; all notices stay (much faster)."""
    return performance(request, pid, risk_free, liquidation="values" if net_values else "flags")


@router.get("/api/portfolios/{pid}/withdrawals")
def get_withdrawals(request: Request, pid: str) -> dict[str, Any]:
    """Annual withdrawal report (simulation) from ledger events and valuation snapshots."""
    sim = _sim(request)
    try:
        cfg = sim.config(pid)
    except KeyError:
        raise HTTPException(404, "sim.portfolio_unknown") from None
    with request.app.state.engine.connect() as c:
        rows = c.execute(
            text(
                "SELECT day, total_cents, unpriced FROM valuation_snapshot "
                "WHERE portfolio_id=:p ORDER BY day"
            ),
            {"p": pid},
        ).all()
    snaps = [
        Snapshot(r.day, None if r.unpriced else Decimal(r.total_cents).scaleb(-2)) for r in rows
    ]
    events = LedgerService(request.app.state.engine).events(pid)
    return {
        "portfolio_id": pid,
        "has_plan": cfg.withdrawal is not None,
        **withdrawal_report(pid, events, snaps),
    }


@router.get("/api/compare")
def compare(
    request: Request, ids: str, risk_free: Decimal = Decimal(0), details: bool = False
) -> dict[str, Any]:
    """``details``: also each portfolio's metrics and its days with a wrong stored split value,
    so that the overview needs no second computation per portfolio."""
    pids = ids.split(",")
    if not ids or any(not p for p in pids) or len(set(pids)) != len(pids):
        raise HTTPException(422, "performance.invalid_ids")
    store = MarketStore(request.app.state.data_dir).cached()
    portfolios = [performance(request, pid, risk_free, store, "none") for pid in pids]
    common = set.intersection(
        *(set(p["day"] for p in portfolio["series"]) for portfolio in portfolios)
    )
    days = sorted(common)
    result = []
    for portfolio in portfolios:
        points = {p["day"]: p["value"] for p in portfolio["series"]}
        # A portfolio that starts on the first common day is measured from its base 1, so its
        # first-day costs stay visible; one with earlier history is rebased to 1 on that day.
        base = None
        if days:
            base = "1" if days[0] == portfolio["series"][0]["day"] else points[days[0]]
        result.append(
            {
                "portfolio_id": portfolio["portfolio_id"],
                "series": [
                    {"day": d, "value": str(Decimal(points[d]) / Decimal(base))} for d in days
                ]
                if base and Decimal(base) != 0
                else [],
            }
        )
        if details:
            result[-1]["metrics"] = portfolio["metrics"]
            result[-1]["split_closed_day_valuations"] = [
                v for v in portfolio["valuations"] if "split_closed_day_instruments" in v
            ]
    return {"portfolios": result}


class ProjectionIn(BaseModel):
    target: Decimal = Field(gt=0)
    years: int = Field(ge=1, le=40)
    monthly_contribution: Decimal = Field(default=Decimal(0), ge=0)
    monthly_withdrawal: Decimal = Field(default=Decimal(0), ge=0)
    withdrawal_start_month: int = Field(default=0, ge=0, le=480)
    indexation: Decimal = Field(default=Decimal(0), ge=0, le=100)  # % p.a., user input
    seed: int = 42
    paths: int = Field(default=1000, ge=100, le=5000)
    benchmark: str | None = None  # instrument id used when the portfolio history is too short
    tax_model: Literal["gain_share"] | None = None  # German tax on withdrawals (#172)


def _benchmark_returns(store: MarketStore, instrument_id: str) -> tuple[list[Decimal], bool]:
    """Daily returns of the benchmark and whether they are total returns (adjusted)."""
    by_day, adjusted = return_closes(store, instrument_id, date.max)
    closes = list(by_day.values())
    return [b / a - 1 for a, b in zip(closes, closes[1:], strict=False) if a > 0], adjusted


def _withdrawal_tax(
    request: Request, pid: str, day: date, store: MarketStore
) -> tuple[WithdrawalTax | None, list[str]]:
    """Start basis, Teilfreistellung weights and profile of the portfolio; ``None`` if not modelled.

    Basis: FIFO lot costs plus cash at face value. Teilfreistellung (§ 20 InvStG): market value
    weighted over the positions on ``day``; stocks and funds of unknown type count as 0.
    """
    cfg = _sim(request).config(pid)
    ledger = LedgerService(request.app.state.engine)
    state = ledger.state(pid)
    if any(lot.currency != "EUR" for lot in state.lots) or any(c != "EUR" for c in state.cash):
        return None, ["tax_foreign_currency"]
    flags: list[str] = []
    weighted = total = Decimal(0)
    unbooked = Splits(store, cfg).uncounted(
        state.positions(), booked_splits(ledger.events(pid), day)
    )
    for iid, qty in state.positions().items():
        inst = ledger.get_instrument(iid)
        price = price_at(store, cfg, iid, day, MAX_STALENESS_DAYS, unbooked=unbooked).close
        if price is None:
            return None, ["performance.price_missing"]
        rate = Decimal(0)
        if iid in cfg.locked():  # the projection draws on the whole value
            flags.append("not_tradable_sale_assumed")
        if inst.type is InstrumentType.ETF:
            if inst.fund_type is None:
                flags.append("fund_type_unknown")
            else:
                rate = TEILFREISTELLUNG[inst.fund_type]
        weighted += qty * price * rate
        total += qty * price
    basis = sum((lot.cost for lot in state.lots), Decimal(0)) + sum(state.cash.values(), Decimal(0))
    return WithdrawalTax(
        basis, weighted / total if total else Decimal(0), cfg.tax_profile(), day.year, day.month
    ), flags


@router.post("/api/portfolios/{pid}/projection")
def post_projection(request: Request, pid: str, body: ProjectionIn) -> dict[str, Any]:
    """Monte-Carlo projection of the portfolio value towards a target (not a forecast)."""
    if body.withdrawal_start_month > body.years * 12:
        raise HTTPException(422, "withdrawal_start_month beyond horizon")
    store = MarketStore(request.app.state.data_dir).cached()
    perf = performance(request, pid, Decimal(0), store, "none")
    values = [v["value"] for v in perf["valuations"]]
    if not values or values[-1] is None:
        return {"status": "no_valuation", "not_modelled": ["taxes", "fees", "inflation"]}
    returns: list[Decimal] = []
    if None not in values:  # never join returns across an unpriced observation
        # The day-to-day returns: the index also holds the one-off costs of putting money into
        # an empty portfolio, which are no sample of the market.
        series = [(date.fromisoformat(v["day"]), Decimal(v["value"])) for v in perf["valuations"]]
        flows = external_flows(LedgerService(request.app.state.engine).events(pid))
        returns = [r for _, r in daily_returns(series, flows)]
    source, price_only = "portfolio", False
    if len(returns) < 252 and body.benchmark:
        returns, adjusted = _benchmark_returns(store, body.benchmark)
        source, price_only = "benchmark", not adjusted
    tax: WithdrawalTax | None = None
    tax_flags: list[str] = []
    if body.tax_model:
        tax, tax_flags = _withdrawal_tax(
            request, pid, date.fromisoformat(perf["valuations"][-1]["day"]), store
        )
        if tax is None:
            return {"status": "tax_not_modelled", "flags": tax_flags, "not_modelled": NOT_MODELLED}
    result = project(
        returns,
        start_value=Decimal(values[-1]),
        monthly_contribution=body.monthly_contribution,
        years=body.years,
        target=body.target,
        monthly_withdrawal=body.monthly_withdrawal,
        withdrawal_start_month=body.withdrawal_start_month,
        indexation=body.indexation,
        seed=body.seed,
        paths=body.paths,
        tax=tax,
    )
    if tax and result["status"] == "ok":
        result["tax_flags"] = sorted({*result["tax_flags"], *tax_flags})
    return {
        **result,
        "return_source": source,
        "benchmark": body.benchmark if source == "benchmark" else None,
        "benchmark_price_return_only": price_only,
        "as_of": perf["valuations"][-1]["day"],
    }


class OptimiseIn(BaseModel):
    objective: str
    as_of: date | None = None
    risk_aversion: Decimal = Field(default=Decimal(1), gt=0)
    max_weight: Decimal = Field(default=Decimal(1), gt=0, le=1)
    # asset type ("equity" | "fund") -> [min, max] share of the portfolio
    type_bounds: dict[str, tuple[Decimal, Decimal]] | None = None
    lookback: int = Field(default=756, ge=60, le=5000)


@router.post("/api/portfolios/{pid}/optimise")
def post_optimise(request: Request, pid: str, body: OptimiseIn) -> dict[str, Any]:
    """Target weights and an informational trade list; research only, no orders."""
    if body.objective not in OBJECTIVES:
        raise HTTPException(422, "optimise.unknown_objective")
    try:
        return run_optimise(
            request.app.state.engine,
            MarketStore(request.app.state.data_dir).cached(),
            pid,
            objective=body.objective,
            as_of=body.as_of,
            risk_aversion=body.risk_aversion,
            max_weight=body.max_weight,
            type_bounds=body.type_bounds,
            lookback=body.lookback,
        )
    except OptimiseError as exc:
        code = 404 if str(exc) == "sim.portfolio_unknown" else 422
        raise HTTPException(code, str(exc)) from None


class CounterfactualIn(BaseModel):
    alternative: dict[str, Any]  # {"kind": replay|hold|strategy|version|skip, ...}
    fork_date: date | None = None  # default for ``skip``: the day of the skipped decision
    risk_free: Decimal = Decimal(0)


@router.post("/api/portfolios/{pid}/counterfactual")
def post_counterfactual(request: Request, pid: str, body: CounterfactualIn) -> dict[str, Any]:
    """Replay the portfolio from ``fork_date`` on an alternative path; the original is unchanged."""
    try:
        return run_counterfactual(
            request.app.state.engine,
            MarketStore(request.app.state.data_dir),
            pid,
            alternative_from_dict(body.alternative),
            body.fork_date,
            body.risk_free,
        )
    except KeyError:
        raise HTTPException(404, "sim.portfolio_unknown") from None
    except CounterfactualError as exc:
        raise HTTPException(422, str(exc)) from None
