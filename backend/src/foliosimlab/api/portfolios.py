"""Portfolio, backtest and continuation endpoints; long runs are background jobs with progress."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text

from foliosimlab.api.settings import fee_profiles
from foliosimlab.app import dividend_expectations as dividend_expected
from foliosimlab.app import open_items, tax_year, tax_year_text, vorabpauschale_forecast
from foliosimlab.app import portfolio_admin as admin
from foliosimlab.app import savings_expectations as expectations
from foliosimlab.app.backup import BackupError, create_backup
from foliosimlab.app.instrument_registry import TYPES, ledger_instrument, register
from foliosimlab.app.language import get_language
from foliosimlab.app.ledger_service import LedgerService, encode_event
from foliosimlab.app.notifications import load_settings, save_settings
from foliosimlab.app.real_booking import (
    RealBooking,
    RealBookingError,
    RealBookings,
)
from foliosimlab.app.reconcile import Reconciler
from foliosimlab.app.stop_reasons import stop_reason
from foliosimlab.core.events import (
    SAVINGS_PLAN_CAUSE,
    SOURCE_REAL,
    Deposit,
    Reversal,
    TransferIn,
    Vorabpauschale,
)
from foliosimlab.core.instruments import InstrumentType, simulatable
from foliosimlab.core.ledger import LedgerError
from foliosimlab.core.money import round_cents
from foliosimlab.data.depot_export import DepotExportError
from foliosimlab.data.holdings import HoldingsStore
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.store import DERIVED, MANUAL, AsOfResult, MarketStore
from foliosimlab.decisions.records import list_decisions
from foliosimlab.perf.depot_summary import depot_summary
from foliosimlab.perf.risk import Position, compute_risk
from foliosimlab.sim import basis as price_basis
from foliosimlab.sim.config import (
    DividendMode,
    Execution,
    OpeningPosition,
    SavingsPlan,
    SimConfig,
    SimNotModelled,
    WithdrawalMode,
    WithdrawalPlan,
    check_input_amount,
)
from foliosimlab.sim.engine import MAX_STALENESS_DAYS, Simulator
from foliosimlab.sim.opening import (
    OpeningCsvError,
    parse_opening_csv,
)
from foliosimlab.sim.versions import (
    REINVEST_MIN,
    ConfigVersion,
    PlanVersion,
    add_plan_version,
    add_version,
    diff,
    guardrails_of,
    list_plan_versions,
    list_versions,
)
from foliosimlab.strategy.crisis import CrisisRules
from foliosimlab.strategy.factory import parse_strategy_yaml
from foliosimlab.strategy.inputs import (
    StrategyReferenceError,
    check_references,
    check_shape,
    named_instruments,
)
from foliosimlab.tax.fees import FeeProfile

router = APIRouter()


class WithdrawalIn(BaseModel):
    mode: WithdrawalMode = WithdrawalMode.FIXED
    amount: Decimal = Decimal(0)  # fixed / indexed: EUR per month; percent: leave 0
    rate: Decimal | None = None  # percent: annual rate in % of the portfolio value
    indexation: Decimal | None = None  # indexed: annual raise in % (user input)
    day: int = 1
    start: str  # YYYY-MM
    end: str | None = None


class SavingsPlanIn(BaseModel):
    id: str | None = None  # an existing plan; None: a new one
    instrument_id: str
    amount: Decimal  # EUR per month
    day: int = 1
    start: str  # YYYY-MM
    end: str | None = None
    pause_start: str | None = None  # YYYY-MM, no instalments from here ...
    pause_end: str | None = None  # ... to here (None: until changed)

    def to_plan(self, plan_id: str) -> SavingsPlan:
        check_input_amount("savings plan amount", self.amount)
        return SavingsPlan(**{**self.model_dump(), "id": plan_id})


class OpeningIn(BaseModel):
    """A position of an existing depot (quantity as held at the start of ``start_date``)."""

    isin: str
    quantity: Decimal  # up to 6 decimals
    avg_cost: Decimal  # average acquisition cost per share in EUR, fees included
    acquired: date | None = None  # None: unknown, before the start date
    tradable: bool = True
    manual_price: Decimal | None = None  # EUR per share; only if not tradable


class ConfigIn(BaseModel):
    instruments: list[str] = []  # opening positions are added to these
    start_date: date
    start_capital: Decimal
    savings_amount: Decimal = Decimal(0)
    savings_day: int = 1
    dividend_mode: DividendMode = DividendMode.REINVEST
    reinvest_share: Decimal = Decimal(1)
    reinvest_min_amount: Decimal | None = (
        None  # EUR net after tax; only with dividend_mode reinvest
    )
    broker_profile: str = "neobroker"
    church_tax_rate: Decimal = Decimal(0)
    joint: bool = False
    freistellungsauftrag_share: Decimal = Decimal(1)
    execution: Execution = Execution.CLOSE
    strategy: dict[str, Any] = {"kind": "hold"}
    strategy_yaml: str | None = None  # versioned YAML config; replaces ``strategy`` if given
    max_position_weight: Decimal | None = None
    max_single_stock_weight: Decimal | None = None
    max_direct_stock_allocation: Decimal | None = None
    min_cash_weight: Decimal | None = None
    max_monthly_turnover: Decimal | None = None
    withdrawal: WithdrawalIn | None = None  # monthly withdrawal plan (fixed, percent, indexed)
    # Plans per instrument, numbered "1".. in this order; they exclude ``savings_amount``.
    savings_plans: list[SavingsPlanIn] = []
    # Existing depot taken over at ``start_date``: a list, or CSV text
    # ``isin,quantity,avg_cost[,acquired]`` (not both).
    opening_positions: list[OpeningIn] = []
    opening_csv: str | None = None

    def to_config(
        self,
        fee_profile: FeeProfile | None = None,
        opening: tuple[OpeningPosition, ...] = (),
    ) -> SimConfig:
        """``fee_profile``: the values of ``broker_profile``, snapshotted into the config."""
        check_input_amount("start_capital", self.start_capital)
        check_input_amount("savings_amount", self.savings_amount)
        if self.withdrawal is not None:
            check_input_amount("withdrawal amount", self.withdrawal.amount)
        d = self.model_dump()
        d["fee_profile"] = fee_profile
        yaml_text = d.pop("strategy_yaml")
        if yaml_text is not None:
            d["strategy"] = parse_strategy_yaml(yaml_text)
        plans = tuple(p.to_plan(str(n)) for n, p in enumerate(self.savings_plans, 1))
        d["savings_plans"] = plans or None
        del d["opening_csv"]
        d["opening_positions"] = opening
        d["instruments"] = tuple(
            dict.fromkeys([*d["instruments"], *(p.instrument_id for p in opening)])
        )
        if d["withdrawal"] is not None:
            d["withdrawal"] = WithdrawalPlan(**d["withdrawal"])
        return SimConfig(**d)


class PortfolioIn(BaseModel):
    name: str
    config: ConfigIn
    # None: "real" if the depot is taken over from opening positions, else "simulation".
    kind: Literal["real", "simulation"] | None = None


class BacktestIn(PortfolioIn):
    end: date | None = None  # None: up to the latest available data


class AdvanceIn(BaseModel):
    to: date | None = None


class JobOut(BaseModel):
    job_id: str
    portfolio_id: str
    state: str  # running | done | failed
    done_days: int
    total_days: int
    last_day: date | None = None
    error_key: str | None = None
    error: str | None = None
    error_params: dict[str, str] | None = None  # for an explained stop, e.g. name and year
    result: dict[str, int] | None = None  # extraction jobs: outcome counts


@dataclass
class _Job:
    id: str
    portfolio_id: str
    state: str = "running"
    done: int = 0
    total: int = 0
    last_day: date | None = None
    error_key: str | None = None
    error: str | None = None
    error_params: dict[str, str] | None = None
    result: dict[str, int] | None = None

    def out(self) -> JobOut:
        return JobOut(
            job_id=self.id, portfolio_id=self.portfolio_id, state=self.state,
            done_days=self.done, total_days=self.total, last_day=self.last_day,
            error_key=self.error_key, error=self.error, error_params=self.error_params,
            result=self.result,
        )  # fmt: skip


class Jobs:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.by_id: dict[str, _Job] = {}


def _sim(request: Request) -> Simulator:
    app = request.app
    return Simulator(LedgerService(app.state.engine), MarketStore(app.state.data_dir),
                     app.state.engine)  # fmt: skip


def _instrument_exists(request: Request) -> Callable[[str], bool]:
    master = InstrumentMaster(request.app.state.engine)
    return lambda iid: master.get(iid) is not None


def _sync_instruments(
    request: Request, ids: list[str], check: Callable[[], None] = lambda: None
) -> None:
    """Add the portfolio's instruments to the ledger; ``check`` may still reject beforehand."""
    master = InstrumentMaster(request.app.state.engine)
    ledger = LedgerService(request.app.state.engine)
    found = []
    for iid in ids:  # check all before writing any
        m = master.get(iid)
        if m is None:
            raise HTTPException(422, f"sim.instrument_unknown:{iid}")
        if m.type not in TYPES:
            raise HTTPException(422, f"sim.instrument_type_not_modelled:{iid}")
        if not simulatable(m.currency) or iid in _not_simulatable(ledger, [iid]):
            raise HTTPException(422, f"sim.currency_not_modelled:{iid}")
        found.append(m)
    check()
    for m in found:
        register(ledger, ledger_instrument(m))


def _not_simulatable(ledger: LedgerService, ids: list[str]) -> list[str]:
    """Those of ``ids`` already in the ledger that the engine cannot trade."""
    out = []
    for iid in ids:
        try:
            currency = ledger.get_instrument(iid).currency
        except LedgerError:
            continue
        if not simulatable(currency):
            out.append(iid)
    return out


def _start(request: Request, pid: str, to: date | None) -> JobOut:
    # One Simulator per job: a run keeps its price view on the instance (#432).
    sim = _sim(request)
    jobs: Jobs = request.app.state.jobs
    with jobs.lock:
        if any(j.portfolio_id == pid and j.state == "running" for j in jobs.by_id.values()):
            raise HTTPException(409, "sim.job_running")
        job = _Job(uuid.uuid4().hex, pid, total=len(sim.pending_days(pid, to)))
        jobs.by_id[job.id] = job

    def progress(done: int, total: int) -> None:
        job.done, job.total = done, total

    def run() -> None:
        try:
            res = sim.advance(pid, to, progress)
            job.last_day = res.last_day
            job.state = "done"
        except (SimNotModelled, LedgerError, ValueError) as exc:
            stop = stop_reason(sim.db, pid, exc)
            job.error_params = stop.params if stop else None
            error = str(exc)
            if stop and not error.startswith(stop.message_key):  # the UI reads the key here
                error = f"{stop.message_key}:{error}"
            job.error_key, job.error, job.state = "sim.step_failed", error, "failed"
        except Exception as exc:  # keep the job inspectable instead of a dead thread
            job.error_key, job.error, job.state = "sim.internal_error", repr(exc), "failed"

    threading.Thread(target=run, name=f"sim-{job.id}", daemon=True).start()
    return job.out()


def _opening_positions(request: Request, cfg: ConfigIn) -> tuple[OpeningPosition, ...]:
    """Resolve the ISINs against the instrument master; instruments are never invented."""
    rows = list(cfg.opening_positions)
    if cfg.opening_csv is not None:
        if rows:
            raise HTTPException(422, "sim.invalid_config:opening_csv and opening_positions")
        try:
            rows = [OpeningIn(isin=r.isin, quantity=r.quantity, avg_cost=r.avg_cost,
                              acquired=r.acquired)
                    for r in parse_opening_csv(cfg.opening_csv)]  # fmt: skip
        except OpeningCsvError as exc:
            raise HTTPException(422, str(exc)) from exc
    if not rows:
        return ()
    # ISINs are unique in the instrument master.
    known = {m.isin.upper(): m for m in InstrumentMaster(request.app.state.engine).list() if m.isin}
    out: list[OpeningPosition] = []
    for row in rows:
        isin = row.isin.strip().upper()
        found = known.get(isin)
        if found is None:
            raise HTTPException(422, f"sim.isin_unknown:{isin}")
        try:
            out.append(
                OpeningPosition(found.id, row.quantity, row.avg_cost, row.acquired,
                                row.tradable, row.manual_price)
            )  # fmt: skip
        except (ValueError, ArithmeticError) as exc:
            raise HTTPException(422, f"sim.invalid_config:{isin}: {exc}") from exc
    return tuple(out)


class OpeningCsvIn(BaseModel):
    csv: str = Field(max_length=100_000)


class OpeningCsvRowOut(BaseModel):
    isin: str
    quantity: Decimal
    avg_cost: Decimal
    acquired: date | None


@router.post("/api/opening-positions/csv")
def parse_opening(body: OpeningCsvIn) -> list[OpeningCsvRowOut]:
    """Parse an opening-positions CSV (the form's import); nothing is stored."""
    try:
        rows = parse_opening_csv(body.csv)
    except OpeningCsvError as exc:
        raise HTTPException(422, str(exc)) from exc
    return [OpeningCsvRowOut.model_validate(r, from_attributes=True) for r in rows]


def _create(request: Request, body: PortfolioIn) -> str:
    fees = {p.id: p for p in fee_profiles(request.app.state.engine)}.get(body.config.broker_profile)
    if fees is None:
        raise HTTPException(422, f"sim.fee_profile_unknown:{body.config.broker_profile}")
    opening = _opening_positions(request, body.config)
    try:
        cfg = body.config.to_config(fees.to_profile(), opening)
    except SimNotModelled as exc:
        raise HTTPException(422, f"sim.not_modelled:{exc}") from exc
    except ValueError as exc:
        raise HTTPException(422, f"sim.invalid_config:{exc}") from exc
    master = InstrumentMaster(request.app.state.engine)
    for iid in named_instruments(cfg.strategy):  # may name ids outside cfg.instruments
        m = master.get(iid)
        if m is not None and not simulatable(m.currency):
            raise HTTPException(422, f"sim.currency_not_modelled:{iid}")

    def check_strategy() -> None:
        try:
            check_shape(cfg.strategy)
            check_references(cfg.strategy, cfg.instruments, _instrument_exists(request))
        except StrategyReferenceError as exc:
            raise HTTPException(422, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, f"sim.invalid_config:{exc}") from exc

    _sync_instruments(request, list(cfg.instruments), check_strategy)
    pid = uuid.uuid4().hex
    try:
        _sim(request).create(pid, body.name, cfg, kind=body.kind)
    except ValueError as exc:
        raise HTTPException(422, f"sim.invalid_config:{exc}") from exc
    return pid


@router.post("/api/portfolios", status_code=201)
def create_portfolio(request: Request, body: PortfolioIn) -> dict[str, str]:
    return {"portfolio_id": _create(request, body)}


@router.post("/api/backtests", status_code=202)
def run_backtest(request: Request, body: BacktestIn) -> JobOut:
    pid = _create(request, body)
    return _start(request, pid, body.end)


@router.post("/api/portfolios/{pid}/advance", status_code=202)
def advance(request: Request, pid: str, body: AdvanceIn) -> JobOut:
    sim = _sim(request)
    try:
        sim.config(pid)
    except KeyError:
        raise HTTPException(404, "sim.portfolio_unknown") from None
    if admin.is_archived(request.app.state.engine, pid):
        raise HTTPException(409, "portfolio.archived")
    return _start(request, pid, body.to)


@router.get("/api/jobs/{job_id}")
def get_job(request: Request, job_id: str) -> JobOut:
    job: _Job | None = request.app.state.jobs.by_id.get(job_id)
    if job is None:
        raise HTTPException(404, "sim.job_unknown")
    return job.out()


class PositionOut(BaseModel):
    instrument_id: str
    quantity: str


class NotSimulatableOut(BaseModel):
    instrument_id: str
    name: str
    currency: str


class ExpectedSavingsOut(BaseModel):
    key: str
    instrument_id: str
    name: str
    due: date
    amount: str


class ExpectedDividendOut(BaseModel):
    """A dividend of a real depot waiting for the broker's credit (#401); amounts estimated."""

    key: str
    instrument_id: str
    name: str
    due: date
    gross: str
    withholding: str
    kapest: str
    soli: str
    kist: str
    net: str


class PortfolioOut(BaseModel):
    portfolio_id: str
    name: str
    config: dict[str, Any]
    last_day: date | None
    cash: dict[str, str]
    positions: list[PositionOut]
    total_value: str | None  # latest snapshot, base currency
    unpriced_positions: int
    withdrawal_status: str | None = None  # None: no plan | active | shortfall
    not_simulatable: list[NotSimulatableOut] = []  # configured, but never traded (currency)
    kind: Literal["real", "simulation"] = "simulation"
    archived: bool = False
    shadow_of: str | None = None  # the real depot this portfolio is an alternative of (#367)
    auto_confirm_savings: bool = False  # book savings plans at the close (#381)
    # Open instalments of a real depot, "erwartet" until confirmed or failed (#381).
    expected_savings: list[ExpectedSavingsOut] = []
    # Vorabpauschale of a real depot: forecast, expected or just recorded (#404).
    tax_year: dict[str, Any] | None = None
    vorabpauschale: list[dict[str, Any]] = []
    expected_dividends: list[ExpectedDividendOut] = []


def _instrument_name(master: InstrumentMaster, iid: str) -> str:
    found = master.get(iid)
    return found.name if found else iid


@router.get("/api/portfolios")
def list_portfolios(request: Request, archived: bool = False) -> list[PortfolioOut]:
    """The active portfolios; ``archived=true``: only the archived ones."""
    with request.app.state.engine.connect() as c:
        ids = c.execute(
            text(
                "SELECT p.id FROM portfolio p JOIN sim_portfolio s ON s.portfolio_id=p.id "
                "WHERE p.archived=:a AND p.id NOT IN (SELECT shadow_id FROM portfolio_shadow) "
                "ORDER BY p.created_at, p.id"
            ),
            {"a": int(archived)},
        )
        portfolio_ids = [row[0] for row in ids]
    return [get_portfolio(request, pid) for pid in portfolio_ids]


@router.get("/api/portfolios/{pid}")
def get_portfolio(request: Request, pid: str) -> PortfolioOut:
    sim = _sim(request)
    try:
        cfg = sim.config(pid)
    except KeyError:
        raise HTTPException(404, "sim.portfolio_unknown") from None
    ledger = LedgerService(request.app.state.engine)
    state = ledger.state(pid)
    master = InstrumentMaster(request.app.state.engine)
    blocked = []
    legacy = sim.legacy_currencies(pid)
    foreign = set(_not_simulatable(ledger, list(cfg.instruments))) | set(legacy)
    for iid in [i for i in cfg.instruments if i in foreign]:
        m = master.get(iid)
        blocked.append(
            NotSimulatableOut(
                instrument_id=iid,
                name=m.name if m else iid,
                currency=legacy.get(iid, ledger.get_instrument(iid).currency),
            )
        )
    with request.app.state.engine.connect() as c:
        snap = c.execute(
            text("SELECT total_cents, unpriced FROM valuation_snapshot WHERE portfolio_id=:p "
                 "ORDER BY day DESC LIMIT 1"),
            {"p": pid},
        ).one_or_none()  # fmt: skip
    return PortfolioOut(
        portfolio_id=pid,
        name=ledger.get_portfolio(pid).name,
        config=cfg.to_dict(),
        last_day=sim.last_day(pid),
        cash={k: str(v) for k, v in sorted(state.cash.items())},
        positions=[
            PositionOut(instrument_id=i, quantity=str(q))
            for i, q in sorted(state.positions().items())
        ],  # fmt: skip
        total_value=None if snap is None else str(Decimal(snap[0]).scaleb(-2)),
        unpriced_positions=0 if snap is None else snap[1],
        withdrawal_status=(
            None
            if cfg.withdrawal is None
            else "shortfall"
            if sim.withdrawal_shortfall(pid)
            else "active"
        ),  # fmt: skip
        not_simulatable=blocked,
        kind=admin.kind_of(request.app.state.engine, pid),
        archived=admin.is_archived(request.app.state.engine, pid),
        shadow_of=admin.shadow_of(request.app.state.engine, pid),
        auto_confirm_savings=admin.auto_confirms_savings(request.app.state.engine, pid),
        vorabpauschale=_vorab(request, pid),
        tax_year=_tax_year(request, pid),
        expected_savings=[
            ExpectedSavingsOut(
                key=e.key,
                instrument_id=e.instrument_id,
                name=_instrument_name(master, e.instrument_id),
                due=e.due,
                amount=str(e.amount),
            )
            for e in expectations.listing(request.app.state.engine, pid, expectations.EXPECTED)
        ],
        expected_dividends=[
            ExpectedDividendOut(
                **dividend_expected.as_dict(e), name=_instrument_name(master, e.instrument_id)
            )
            for e in dividend_expected.listing(
                request.app.state.engine, pid, dividend_expected.EXPECTED
            )
        ],
    )


def _vorab(request: Request, pid: str) -> list[dict[str, Any]]:
    store = MarketStore(request.app.state.data_dir)
    return [
        x.to_dict()
        for x in vorabpauschale_forecast.status(request.app.state.engine, store, pid, _today())
    ]


def _tax_year(request: Request, pid: str) -> dict[str, Any] | None:
    """The report of the last closed year with the new year's allowance (#405); real depots."""
    engine, today = request.app.state.engine, _today()
    store = MarketStore(request.app.state.data_dir)
    report = tax_year.build(engine, store, pid, today.year - 1, today)
    if report is None:
        return None
    sim = _sim(request)
    new = tax_year.new_year(sim, pid, today, report)
    return {
        **report.to_dict(),
        "new_year": asdict(new),
        "reminder": tax_year.needs_reminder(sim, pid, today),
    }


class AllowanceConfirmIn(BaseModel):
    amount: Decimal


@router.post("/api/portfolios/{pid}/tax-year/{year}/allowance", status_code=201)
def confirm_allowance(
    request: Request, pid: str, year: int, body: AllowanceConfirmIn
) -> dict[str, str]:
    """Confirm the Freistellungsauftrag at this broker for the running year (#405)."""
    get_portfolio_or_404(request, pid)
    # settles the depot again and resets its alternatives: not while one of them is running
    touched = {pid, *admin.shadow_ids_of(request.app.state.engine, pid)}
    jobs: Jobs = request.app.state.jobs
    with jobs.lock:
        if any(j.portfolio_id in touched and j.state == "running" for j in jobs.by_id.values()):
            raise HTTPException(409, "sim.job_running")
    store = MarketStore(request.app.state.data_dir)
    try:
        tax_year.confirm(request.app.state.engine, store, pid, year, body.amount, _today())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return {"status": "confirmed"}


@router.get("/api/portfolios/{pid}/tax-year/{year}/export")
def export_tax_year(
    request: Request, pid: str, year: int, format: Literal["html", "csv"] = "html"
) -> Response:
    """The report of a closed year of a real depot as a file (not tax advice, #405)."""
    get_portfolio_or_404(request, pid)
    engine = request.app.state.engine
    store = MarketStore(request.app.state.data_dir)
    report = tax_year.build(engine, store, pid, year, _today())
    if report is None:
        raise HTTPException(404, "tax_year.not_available")
    render = tax_year_text.html if format == "html" else tax_year_text.as_csv
    name = f"foliosimlab-{'steuerjahr' if get_language(engine) != 'en' else 'tax-year'}-{year}"
    return Response(
        render(report, get_language(engine)),
        media_type=f"text/{format}; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}.{format}"'},
    )


def get_portfolio_or_404(request: Request, pid: str) -> None:
    try:
        _sim(request).config(pid)
    except KeyError:
        raise HTTPException(404, "sim.portfolio_unknown") from None


class PortfolioPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    kind: Literal["real", "simulation"] | None = None
    archived: bool | None = None
    auto_confirm_savings: bool | None = None

    @field_validator("name")
    @classmethod
    def _stripped(cls, v: str | None) -> str | None:
        if v is not None and not v.strip():
            raise ValueError("name must not be blank")
        return v if v is None else v.strip()


@router.patch("/api/portfolios/{pid}")
def patch_portfolio(request: Request, pid: str, body: PortfolioPatch) -> PortfolioOut:
    """Rename a portfolio, change its type (real depot / simulation) or archive / restore it."""
    engine = request.app.state.engine
    if not admin.exists(engine, pid):
        raise HTTPException(404, "sim.portfolio_unknown")
    admin.update(
        engine, pid, name=body.name, kind=body.kind, archived=body.archived,
        auto_confirm_savings=body.auto_confirm_savings,
    )  # fmt: skip
    return get_portfolio(request, pid)


class DeleteOut(BaseModel):
    portfolio_id: str
    backup: str  # name of the backup taken before the delete


@router.delete("/api/portfolios/{pid}")
def delete_portfolio(request: Request, pid: str) -> DeleteOut:
    """Delete a portfolio with its events (a backup is taken first)."""
    engine, data_dir = request.app.state.engine, request.app.state.data_dir
    if not admin.exists(engine, pid):
        raise HTTPException(404, "sim.portfolio_unknown")
    jobs: Jobs = request.app.state.jobs
    with jobs.lock:
        if any(j.portfolio_id == pid and j.state == "running" for j in jobs.by_id.values()):
            raise HTTPException(409, "portfolio.delete_running")
    try:
        info = create_backup(data_dir, label="before-delete")
    except BackupError as exc:
        raise HTTPException(500, exc.key) from exc
    admin.delete(engine, pid)
    s = load_settings(engine)
    if s.depots is not None and pid in s.depots:
        s.depots = [d for d in s.depots if d != pid]
        save_settings(engine, s)
    with jobs.lock:
        for jid in [j.id for j in jobs.by_id.values() if j.portfolio_id == pid]:
            del jobs.by_id[jid]
    return DeleteOut(portfolio_id=pid, backup=info.name)


@router.get("/api/portfolios/{pid}/summary")
def get_summary(request: Request, pid: str) -> dict[str, Any]:
    """Start screen figures of one depot (``perf/depot_summary.py``): value, changes (day, week,
    year to date), unrealised gain, tax if sold, allowance, dividends, next savings plan, price
    warnings. ``kind`` is ``real`` for a depot taken over from a real one."""
    sim = _sim(request)
    try:
        sim.config(pid)
    except KeyError:
        raise HTTPException(404, "sim.portfolio_unknown") from None
    store = MarketStore(request.app.state.data_dir)
    return depot_summary(request.app.state.engine, store, sim, pid).to_dict()


def _derived_flag(e: Any) -> dict[str, bool]:
    """``price_derived`` on a booking whose price is a close derived from the home listing."""
    ref = getattr(e, "data_ref", None) or ""
    return {"price_derived": True} if ref.startswith(f"bar:{DERIVED}:") else {}


@router.get("/api/portfolios/{pid}/journal")
def get_journal(request: Request, pid: str) -> list[dict[str, Any]]:
    """Every event as booked, cancelled ones and their reversals included.

    ``origin`` on a real depot: ``real`` (entered from the broker, #360) or ``estimate`` (the
    simulation's figure, until a real booking replaces it); ``null`` elsewhere. ``reversed_by``:
    the reversal that cancels the event."""
    try:
        _sim(request).config(pid)
    except KeyError:
        raise HTTPException(404, "sim.portfolio_unknown") from None
    engine = request.app.state.engine
    real_depot = admin.kind_of(engine, pid) == "real"
    events = LedgerService(engine).events(pid, raw=True)
    cancelled = {e.reverses: e.sequence for e in events if isinstance(e, Reversal)}
    # Confirmed without the broker's statement (#401): the booking and what belongs to it.
    # True: a savings-plan purchase, which comes with its funding deposit.
    estimated = {
        x.booking_sequence: True
        for x in expectations.listing(engine, pid)
        if x.unverified and x.booking_sequence is not None
    } | {
        d.booking_sequence: False
        for d in dividend_expected.listing(engine, pid)
        if d.unverified and d.booking_sequence is not None
    }

    def unverified(e: Any) -> bool:
        if e.sequence in estimated or any(e.causation_id == f"{pid}:{s}" for s in estimated):
            return True
        return isinstance(e, Deposit) and estimated.get(e.sequence + 1, False)  # its funding

    def origin(e: Any) -> str | None:
        if not real_depot or isinstance(e, TransferIn | Vorabpauschale):
            return None
        return "real" if e.source == SOURCE_REAL else "estimate"

    return [
        {
            "sequence": e.sequence,
            "event_time": e.event_time.isoformat(),
            "type": type(e).__name__,
            # The lot ids of a Vorabpauschale are internal to the tax replay.
            "payload": {k: v for k, v in encode_event(e).items() if k not in ("lots", "source")}
            | _derived_flag(e),
            "causation_id": e.causation_id,  # names the savings plan of a plan's bookings
            "origin": origin(e),
            "reversed_by": cancelled.get(e.sequence),
            # What the form can cancel: a real booking itself, not its fee and taxes (they go
            # with it) nor a reversal.
            "reversible": e.source == SOURCE_REAL
            and not isinstance(e, Reversal)
            and e.sequence not in cancelled
            and (
                not (e.causation_id or "").startswith(f"{pid}:")
                or (e.causation_id or "").startswith(f"{pid}:vorabpauschale:")
            ),
            "savings_plan_execution": e.causation_id == SAVINGS_PLAN_CAUSE,
            "unverified": unverified(e),
        }
        for e in events
    ]


class RealBookingIn(BaseModel):
    """The form "Echte Buchung erfassen". Amounts are strings of decimals (no floats)."""

    kind: Literal["buy", "sell", "savings_plan", "dividend", "fee", "deposit", "withdrawal"]
    day: date
    instrument_id: str | None = None
    quantity: Decimal | None = None
    price: Decimal | None = None
    fee: Decimal = Decimal(0)
    amount: Decimal | None = None
    gross: Decimal | None = None
    withholding: Decimal = Decimal(0)
    kapest: Decimal | None = None
    soli: Decimal | None = None
    kist: Decimal | None = None
    proposal_id: str | None = None  # the accepted proposal the form was opened from (#393)
    expectation_key: str | None = None  # the expected dividend this one confirms (#401)

    def booking(self) -> RealBooking:
        return RealBooking(**self.model_dump(exclude={"proposal_id", "expectation_key"}))


class RealBookingOut(BaseModel):
    sequences: list[int]  # the real events booked
    reversed: list[int]  # estimates and earlier entries cancelled by it
    estimated_taxes: int  # estimated tax events booked or corrected after it


class VorabDebitIn(BaseModel):
    """The broker's debit for the Vorabpauschale; 0: nothing was debited ("ausgefallen")."""

    amount: Decimal
    day: date


class ReverseIn(BaseModel):
    reason: str | None = None


def _real_bookings(request: Request, pid: str) -> RealBookings:
    sim = _sim(request)
    try:
        sim.config(pid)
    except KeyError:
        raise HTTPException(404, "sim.portfolio_unknown") from None
    jobs: Jobs = request.app.state.jobs
    with jobs.lock:
        if any(j.portfolio_id == pid and j.state == "running" for j in jobs.by_id.values()):
            raise HTTPException(409, "sim.job_running")
    return RealBookings(sim, MarketStore(request.app.state.data_dir))


def _real_error(exc: RealBookingError) -> HTTPException:
    key = str(exc)
    return HTTPException(409 if key == "real.not_a_real_depot" else 422, key)


@router.post("/api/portfolios/{pid}/real-bookings", status_code=201)
def record_real_booking(request: Request, pid: str, body: RealBookingIn) -> RealBookingOut:
    """Record a trade, dividend, fee, deposit or withdrawal of the real depot, with the tax the
    broker withheld. No broker connection, no order. Estimates it replaces are cancelled."""
    service = _real_bookings(request, pid)
    try:
        done = service.record(
            pid, body.booking(), proposal_id=body.proposal_id, today=_today(),
            expectation_key=body.expectation_key,
        )  # fmt: skip
    except RealBookingError as exc:
        raise _real_error(exc) from exc
    return RealBookingOut(
        sequences=done.sequences, reversed=done.reversed, estimated_taxes=done.estimated_taxes
    )


@router.post("/api/portfolios/{pid}/vorabpauschale/{year}", status_code=201)
def record_vorabpauschale(
    request: Request, pid: str, year: int, body: VorabDebitIn
) -> RealBookingOut:
    """Record the broker's debit for the Vorabpauschale of ``year`` (0: nothing debited)."""
    service = _real_bookings(request, pid)
    try:
        done = service.record_vorab(pid, year, body.amount, body.day)
    except RealBookingError as exc:
        raise _real_error(exc) from None
    return RealBookingOut(
        sequences=done.sequences,
        reversed=done.reversed,
        estimated_taxes=done.estimated_taxes,
    )


@router.post("/api/portfolios/{pid}/real-bookings/{sequence}/reverse", status_code=201)
def reverse_real_booking(
    request: Request, pid: str, sequence: int, body: ReverseIn
) -> RealBookingOut:
    """Cancel a real booking by a reversal event (the journal keeps both)."""
    service = _real_bookings(request, pid)
    try:
        done = service.reverse(pid, sequence, body.reason)
    except RealBookingError as exc:
        raise _real_error(exc) from exc
    return RealBookingOut(
        sequences=done.sequences, reversed=done.reversed, estimated_taxes=done.estimated_taxes
    )


class ReconcileIn(BaseModel):
    csv: str = Field(max_length=300_000)
    as_of: date | None = None  # the statement date; else the file's, else the last simulated day


class ReconcileBookIn(ReconcileIn):
    isins: list[str] | None = None  # None: every bookable difference


def _reconciler(request: Request, pid: str) -> Reconciler:
    service = _real_bookings(request, pid)
    return Reconciler(service, InstrumentMaster(request.app.state.engine))


@router.post("/api/portfolios/{pid}/reconcile")
def reconcile_depot_diff(request: Request, pid: str, body: ReconcileIn) -> dict[str, Any]:
    """Compare the broker's depot statement (generic CSV or ING Depotübersicht) with the real
    depot as of the statement date, per position. Nothing is booked, no broker connection."""
    reconciler = _reconciler(request, pid)
    try:
        return reconciler.diff(pid, body.csv, body.as_of).out()
    except DepotExportError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RealBookingError as exc:
        raise _real_error(exc) from exc


@router.post("/api/portfolios/{pid}/reconcile/book", status_code=201)
def reconcile_depot_book(request: Request, pid: str, body: ReconcileBookIn) -> dict[str, Any]:
    """Book the chosen differences as real position corrections (units and cost basis, no cash
    movement). All or nothing; the result is the comparison afterwards."""
    reconciler = _reconciler(request, pid)
    try:
        return reconciler.book(pid, body.csv, body.as_of, body.isins).out()
    except DepotExportError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RealBookingError as exc:
        raise _real_error(exc) from exc


class ExpectationOut(BaseModel):
    key: str
    plan_id: str
    instrument_id: str
    name: str
    due: date
    amount: str
    status: Literal["expected", "confirmed", "failed"]
    booking_sequence: int | None


class ConfirmIn(BaseModel):
    """What the broker executed. Amounts are strings of decimals (no floats)."""

    price: Decimal
    quantity: Decimal
    fee: Decimal = Decimal(0)
    day: date | None = None  # default: the plan day


@router.get("/api/portfolios/{pid}/savings-expectations")
def list_savings_expectations(
    request: Request, pid: str, status: str | None = None
) -> list[ExpectationOut]:
    """Savings-plan instalments of a real depot: ``expected`` until confirmed or failed (#381)."""
    engine = request.app.state.engine
    if not admin.exists(engine, pid):
        raise HTTPException(404, "sim.portfolio_unknown")
    master = InstrumentMaster(engine)

    def name(iid: str) -> str:
        found = master.get(iid)
        return found.name if found else iid

    return [
        ExpectationOut(
            key=e.key,
            plan_id=e.plan_id,
            instrument_id=e.instrument_id,
            name=name(e.instrument_id),
            due=e.due,
            amount=str(e.amount),
            status=e.status,  # type: ignore[arg-type]
            booking_sequence=e.booking_sequence,
        )
        for e in expectations.listing(engine, pid, status)
    ]


@router.post("/api/portfolios/{pid}/savings-expectations/confirm", status_code=201)
def confirm_savings_expectation(
    request: Request, pid: str, key: str, body: ConfirmIn
) -> RealBookingOut:
    """Book the broker's execution of an expected instalment (price, quantity, fee)."""
    service = _real_bookings(request, pid)
    try:
        done = expectations.confirm(
            service, pid, key, body.price, body.quantity, body.fee, body.day
        )
    except RealBookingError as exc:
        raise _real_error(exc) from exc
    return RealBookingOut(sequences=done, reversed=[], estimated_taxes=0)


@router.post("/api/portfolios/{pid}/savings-expectations/fail", status_code=201)
def fail_savings_expectation(request: Request, pid: str, key: str) -> dict[str, str]:
    """Close an expected instalment without a booking ("ausgefallen")."""
    _real_bookings(request, pid)
    try:
        expectations.fail(request.app.state.engine, pid, key)
    except RealBookingError as exc:
        raise _real_error(exc) from exc
    return {"key": key, "status": expectations.FAILED}


@router.post("/api/portfolios/{pid}/dividend-expectations/fail", status_code=201)
def fail_dividend_expectation(request: Request, pid: str, key: str) -> dict[str, str]:
    """Close an expected dividend without a booking ("ausgefallen")."""
    service = _real_bookings(request, pid)
    try:
        open_items.fail_dividend(service, pid, key)
    except RealBookingError as exc:
        raise _real_error(exc) from exc
    return {"key": key, "status": dividend_expected.FAILED}


class ResolveIn(BaseModel):
    action: Literal["confirm", "fail"]
    savings: list[str] = Field(default_factory=list, max_length=1000)
    dividends: list[str] = Field(default_factory=list, max_length=1000)


class ResolveFailure(BaseModel):
    kind: Literal["savings", "dividend"]
    key: str
    error: str


class ResolveOut(BaseModel):
    done: int
    failed: list[ResolveFailure]


@router.post("/api/portfolios/{pid}/open-items", status_code=201)
def resolve_open_items(request: Request, pid: str, body: ResolveIn) -> ResolveOut:
    """Confirm selected open executions and dividends at their expected values, or mark them
    failed. An item that cannot be booked stays open and is listed in ``failed``."""
    service = _real_bookings(request, pid)
    try:
        done = open_items.resolve_all(service, pid, body.action, body.savings, body.dividends)
    except RealBookingError as exc:
        raise _real_error(exc) from exc
    return ResolveOut(
        done=done.done,
        failed=[ResolveFailure(kind=f.kind, key=f.key, error=f.error) for f in done.failed],
    )


@router.get("/api/portfolios/{pid}/holdings")
def get_holdings(request: Request, pid: str) -> list[dict[str, Any]]:
    sim = _sim(request)
    try:
        sim.config(pid)
    except KeyError:
        raise HTTPException(404, "sim.portfolio_unknown") from None
    ledger = LedgerService(request.app.state.engine)
    state = ledger.state(pid)
    events = ledger.events(pid)
    opening = {e.sequence: e for e in events if isinstance(e, TransferIn)}
    cfg = sim.config(pid)
    store = MarketStore(request.app.state.data_dir).cached()
    positions = state.positions()
    # Every figure rests on the prices of the stored value of the last day (#310).
    stored = price_basis.stored_day(
        request.app.state.engine, store, cfg, pid, MAX_STALENESS_DAYS, events,
        ledger.get_portfolio(pid).allow_negative_cash, positions,
    )  # fmt: skip
    prices: dict[str, AsOfResult] = (stored.prices or {}) if stored else {}
    total = stored.total if stored else None
    changed = stored is not None and stored.prices is None
    instruments = {i.id: i for i in InstrumentMaster(request.app.state.engine).list()}
    booked = price_basis.BookedPrices(request.app.state.engine, store, cfg, pid, MAX_STALENESS_DAYS)
    result = []
    for iid, quantity in sorted(positions.items()):
        lots = [lot for lot in state.lots if lot.instrument_id == iid]
        cost = sum((lot.cost for lot in lots), Decimal(0))
        price = prices.get(iid)
        value = round_cents(quantity * price.close) if price and price.close is not None else None
        inst = instruments.get(iid)
        previous = None
        if stored and price and price.bar_date and price.close is not None:
            # Compare only the same provider and do not mix a revised stored close.
            for view in booked._views(stored.day):
                current = view.price_as_of(iid, price.bar_date, 0, price.provider)
                if current.close != price.close:
                    continue
                previous = view.price_as_of(
                    iid, price.bar_date - timedelta(days=1), MAX_STALENESS_DAYS, price.provider
                )
                if previous.bar_date and any(
                    previous.bar_date < action.ex_date <= price.bar_date
                    for action in view.corporate_actions(iid, price.bar_date)
                ):
                    previous = None
                break
        change = None
        if price and price.close is not None and previous and previous.close:
            change = price.close / previous.close - 1
        price_date = price.bar_date if price else None
        result.append(
            {
                "instrument_id": iid,
                "name": inst.name if inst else iid,
                "isin": inst.isin if inst else None,
                "price": str(price.close) if price and price.close is not None else None,
                "price_date": price_date.isoformat() if price_date else None,
                "price_age": (stored.day - price_date).days if stored and price_date else None,
                "day_change": str(change) if change is not None else None,
                "gain_percent": str((value - cost) / cost) if value is not None and cost else None,
                "quantity": str(quantity),
                "cost": str(cost),
                "value": str(value) if value is not None else None,
                "price_status": (
                    "stale"
                    if stored and price.bar_date and price.bar_date < stored.day
                    else price.status.value
                )
                if price
                else "changed"
                if changed
                else "missing",
                "price_manual": bool(price and price.provider == MANUAL),
                "price_derived": bool(price and price.provider == DERIVED),
                "pnl": str(value - cost) if value is not None else None,
                "weight": str(value / total) if value is not None and total else None,
                "tradable": iid not in cfg.locked(),
                # an average of the old depot, not a purchase history
                "cost_basis_averaged": any(lot.lot_id in opening for lot in lots),
                "lots": [
                    {
                        "id": lot.lot_id,
                        "acquired_at": lot.acquired_at.isoformat(),
                        "acquired_unknown": lot.lot_id in opening
                        and opening[lot.lot_id].acquired_on is None,
                        "quantity": str(lot.quantity),
                        "cost": str(lot.cost),
                        "currency": lot.currency,
                    }
                    for lot in lots
                ],
            }
        )
    return result


@router.get("/api/portfolios/{pid}/risk")
def get_risk(
    request: Request, pid: str, as_of: date | None = None, look_through: bool = False
) -> dict[str, Any]:
    """Concentration, currency and asset-type exposure as of ``as_of`` (default: last sim day).

    ``look_through=true`` replaces funds by their imported constituents (``as_of <=`` day).
    """
    sim = _sim(request)
    try:
        sim.config(pid)
    except KeyError:
        raise HTTPException(404, "sim.portfolio_unknown") from None
    day = as_of or sim.last_day(pid)
    ledger = LedgerService(request.app.state.engine)
    if day is None:
        return {"as_of": None, **compute_risk([], look_through)}
    state = ledger.state(pid, datetime.combine(day, time.max, UTC))
    store = MarketStore(request.app.state.data_dir).cached()
    holdings = HoldingsStore(request.app.state.engine)
    cfg = sim.config(pid)
    # The prices of the stored value of that day, as in the holdings table (#314).
    prices = price_basis.day_prices(
        request.app.state.engine, store, cfg, pid, MAX_STALENESS_DAYS, ledger.events(pid),
        ledger.get_portfolio(pid).allow_negative_cash, state.positions(), day,
    )  # fmt: skip
    if prices is None:
        return {"as_of": day.isoformat(), "status": "price_changed", "unpriced": []}
    positions = []
    for iid, quantity in sorted(state.positions().items()):
        inst = ledger.get_instrument(iid)
        price = prices[iid]
        value = round_cents(quantity * price.close) if price.close is not None else None
        kind = "equity" if inst.type is InstrumentType.STOCK else "fund"
        # No sector: the instrument master carries none yet, so it is reported as "unknown".
        version = holdings.as_of(iid, day) if look_through and kind == "fund" else None
        positions.append(Position(iid, value, inst.currency, kind, None, inst.isin, version))
    return {"as_of": day.isoformat(), **compute_risk(positions, look_through)}


class DecisionOut(BaseModel):
    id: str
    day: date
    kind: str
    strategy_ref: str
    outcome: str
    reason_key: str | None
    payload: dict[str, Any]
    config_version: int


@router.get("/api/portfolios/{pid}/decisions")
def get_decisions(request: Request, pid: str, day: date | None = None) -> list[DecisionOut]:
    return [
        DecisionOut.model_validate(d, from_attributes=True)
        for d in list_decisions(request.app.state.engine, pid, day)
    ]


class YearEndAllowanceIn(BaseModel):
    amount: Decimal = Field(ge=0, max_digits=12, decimal_places=2)


class YearEndResponseIn(BaseModel):
    action: str
    reason: str


def _today() -> date:
    return date.today()


@router.get("/api/portfolios/{pid}/year-end")
def get_year_end(request: Request, pid: str) -> dict[str, Any]:
    from foliosimlab.app import year_end

    today = _today()
    try:
        cfg = _sim(request).config(pid)
    except KeyError:
        raise HTTPException(404, "sim.portfolio_unknown") from None
    if not cfg.opening_positions:
        return {"status": "not_real"}
    from foliosimlab.app import watch_rules

    if not watch_rules.enabled(request.app.state.engine, "year_end"):
        return {"status": "disabled"}
    if not date(today.year, 11, 15) <= today <= date(today.year, 12, 31):
        return {"status": "out_of_season"}
    return year_end.status(request.app.state.engine, pid, today)


@router.post("/api/portfolios/{pid}/year-end/allowance")
def set_year_end_allowance(request: Request, pid: str, body: YearEndAllowanceIn) -> dict[str, Any]:
    from foliosimlab.app import year_end

    today = _today()
    current = get_year_end(request, pid)
    if current["status"] in ("not_real", "out_of_season", "disabled"):
        raise HTTPException(409, "year_end.not_available")
    year_end.save_allowance(request.app.state.engine, pid, today.year, body.amount)
    return evaluate_year_end(request, pid)


@router.post("/api/portfolios/{pid}/year-end/evaluate")
def evaluate_year_end(request: Request, pid: str) -> dict[str, Any]:
    from foliosimlab.app import year_end
    from foliosimlab.app.notifications import notify_run

    today = _today()
    get_year_end(request, pid)  # validates the portfolio
    result = year_end.generate(request.app.state.engine, request.app.state.data_dir, pid, today)
    if result.get("created"):
        notify_run(
            request.app.state.engine,
            request.app.state.data_dir,
            {"decisions": 1, "portfolios": [], "advisory_proposals": [result["proposal"]]},
            "ok",
            today.isoformat(),
            request.app.state.scheduler.notify_transport,
            request.app.state.scheduler.clock(),
        )
    return result


@router.post("/api/portfolios/{pid}/year-end/{proposal_id}/response")
def respond_year_end(
    request: Request, pid: str, proposal_id: str, body: YearEndResponseIn
) -> dict[str, Any]:
    from foliosimlab.app import year_end

    try:
        return year_end.resolve(
            request.app.state.engine, pid, proposal_id, body.action, body.reason, _today()
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None


@router.get("/api/portfolios/{pid}/concentration")
def get_concentration(request: Request, pid: str) -> dict[str, Any]:
    """Open concentration proposals of a real depot and those answered within the cool-down."""
    from foliosimlab.app import concentration, watch_rules

    try:
        cfg = _sim(request).config(pid)
    except KeyError:
        raise HTTPException(404, "sim.portfolio_unknown") from None
    engine = request.app.state.engine
    if not cfg.opening_positions:
        return {"status": "not_real", "items": []}
    if not watch_rules.enabled(engine, concentration.RULE):
        return {"status": "disabled", "items": []}
    found = concentration.status(engine, pid, _today())
    notices = concentration.unassessed(engine, request.app.state.data_dir, pid)
    return {**found, "unassessed": notices}


@router.post("/api/portfolios/{pid}/concentration/evaluate")
def evaluate_concentration(request: Request, pid: str) -> dict[str, Any]:
    from foliosimlab.app import concentration
    from foliosimlab.app.notifications import notify_run

    today = _today()
    get_concentration(request, pid)  # validates the portfolio
    result = concentration.generate(
        request.app.state.engine, request.app.state.data_dir, pid, today
    )
    if result.get("created"):
        notify_run(
            request.app.state.engine,
            request.app.state.data_dir,
            {"decisions": len(result["created"]), "portfolios": [],
             "advisory_proposals": result["created"]},
            "ok",
            today.isoformat(),
            request.app.state.scheduler.notify_transport,
            request.app.state.scheduler.clock(),
        )  # fmt: skip
    return result


@router.post("/api/portfolios/{pid}/concentration/{proposal_id}/response")
def respond_concentration(
    request: Request, pid: str, proposal_id: str, body: YearEndResponseIn
) -> dict[str, Any]:
    from foliosimlab.app import concentration

    try:
        return concentration.resolve(
            request.app.state.engine, pid, proposal_id, body.action, body.reason, _today()
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None


@router.get("/api/portfolios/{pid}/market-watch")
def get_market_watch(request: Request, pid: str) -> dict[str, Any]:
    """Open crisis-review and opportunity proposals of a real depot (and answered ones in the
    cool-down)."""
    from foliosimlab.app import market_watch, watch_rules

    try:
        cfg = _sim(request).config(pid)
    except KeyError:
        raise HTTPException(404, "sim.portfolio_unknown") from None
    engine = request.app.state.engine
    if not cfg.opening_positions:
        return {"status": "not_real", "items": []}
    rules = watch_rules.get_rules(engine)
    if not any(rules[name]["enabled"] for name in market_watch.KINDS):
        return {"status": "disabled", "items": []}
    return market_watch.status(engine, pid, _today())


@router.post("/api/portfolios/{pid}/market-watch/evaluate")
def evaluate_market_watch(request: Request, pid: str) -> dict[str, Any]:
    from foliosimlab.app import market_watch
    from foliosimlab.app.notifications import notify_run

    today = _today()
    get_market_watch(request, pid)  # validates the portfolio
    result = market_watch.generate(request.app.state.engine, request.app.state.data_dir, pid, today)
    if result.get("created"):
        notify_run(
            request.app.state.engine,
            request.app.state.data_dir,
            {"decisions": len(result["created"]), "portfolios": [],
             "advisory_proposals": result["created"]},
            "ok",
            today.isoformat(),
            request.app.state.scheduler.notify_transport,
            request.app.state.scheduler.clock(),
        )  # fmt: skip
    return result


@router.post("/api/portfolios/{pid}/market-watch/{proposal_id}/response")
def respond_market_watch(
    request: Request, pid: str, proposal_id: str, body: YearEndResponseIn
) -> dict[str, Any]:
    from foliosimlab.app import market_watch

    try:
        return market_watch.resolve(
            request.app.state.engine, pid, proposal_id, body.action, body.reason, _today()
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None


@router.get("/api/portfolios/{pid}/crisis")
def get_crisis(request: Request, pid: str) -> dict[str, Any]:
    """Current crisis level and the history of its changes (newest first)."""
    sim = _known(request, pid)
    cfg = sim.config(pid)
    try:
        enabled = CrisisRules.parse(cfg.strategy) is not None
    except ValueError:
        enabled = False
    history = [d for d in list_decisions(request.app.state.engine, pid) if d.kind == "crisis"]
    return {
        "enabled": enabled,
        "level": history[-1].payload["level"] if history else "none",
        "history": [
            {"id": d.id, "day": d.day.isoformat(), "outcome": d.outcome,
             "reason_key": d.reason_key, "config_version": d.config_version, **d.payload}
            for d in reversed(history)
        ],
    }  # fmt: skip


class VersionOut(BaseModel):
    version: int
    effective_from: date
    created_at: str
    reason: str
    strategy: dict[str, Any]
    guardrails: dict[str, str | None]


class VersionIn(BaseModel):
    """Omitted parts stay as in the current version; ``guardrails`` replaces the whole set.

    Exception: ``reinvest_min_amount`` (EUR net after tax, only with dividend mode reinvest)
    stays unless named; ``null`` removes it.
    """

    reason: str = Field(min_length=1)
    strategy: dict[str, Any] | None = None
    strategy_yaml: str | None = None
    guardrails: dict[str, Decimal | None] | None = None


def _out(v: ConfigVersion) -> VersionOut:
    return VersionOut(version=v.version, effective_from=v.effective_from, created_at=v.created_at,
                      reason=v.reason, strategy=v.strategy, guardrails=v.guardrails)  # fmt: skip


def _known(request: Request, pid: str) -> Simulator:
    sim = _sim(request)
    try:
        sim.config(pid)
    except KeyError:
        raise HTTPException(404, "sim.portfolio_unknown") from None
    return sim


@router.get("/api/portfolios/{pid}/strategy-versions")
def get_strategy_versions(request: Request, pid: str) -> list[VersionOut]:
    _known(request, pid)
    return [_out(v) for v in list_versions(request.app.state.engine, pid)]


@router.get("/api/portfolios/{pid}/strategy-versions/diff")
def diff_strategy_versions(
    request: Request, pid: str, to: int, base: int | None = None
) -> list[dict[str, Any]]:
    """Changes from version ``base`` (default ``to - 1``) to version ``to``."""
    _known(request, pid)
    by_no = {v.version: v for v in list_versions(request.app.state.engine, pid)}
    old, new = by_no.get(to - 1 if base is None else base), by_no.get(to)
    if old is None or new is None:
        raise HTTPException(404, "sim.version_unknown")
    return diff(old, new)


@router.post("/api/portfolios/{pid}/strategy-versions", status_code=201)
def create_strategy_version(request: Request, pid: str, body: VersionIn) -> VersionOut:
    """Append a version effective from the next simulation step; earlier versions stay."""
    sim = _known(request, pid)
    jobs: Jobs = request.app.state.jobs
    with jobs.lock:
        if any(j.portfolio_id == pid and j.state == "running" for j in jobs.by_id.values()):
            raise HTTPException(409, "sim.job_running")
    current = list_versions(request.app.state.engine, pid)[-1]
    cfg = sim.config(pid)
    try:
        strategy = current.strategy
        if body.strategy_yaml is not None:
            strategy = parse_strategy_yaml(body.strategy_yaml)
        elif body.strategy is not None:
            strategy = body.strategy
        guards = {n: getattr(cfg, n) for n in current.guardrails}
        if body.guardrails is not None:
            # the reinvestment minimum stays unless it is named
            guards = {n: body.guardrails.get(n, getattr(cfg, n) if n == REINVEST_MIN else None)
                      for n in current.guardrails}  # fmt: skip
        new_cfg = replace(cfg, strategy=strategy, **guards)  # validates the guardrails
        if body.strategy_yaml is not None or body.strategy is not None:  # input only
            check_shape(strategy)
            check_references(strategy, cfg.instruments, _instrument_exists(request))
    except SimNotModelled as exc:
        raise HTTPException(422, f"sim.not_modelled:{exc}") from exc
    except StrategyReferenceError as exc:
        raise HTTPException(422, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, f"sim.invalid_config:{exc}") from exc
    new_guards = guardrails_of(new_cfg)
    # "version" defaults to 1, so spelling it out is not a change.
    unchanged = {"version": 1, **strategy} == {"version": 1, **current.strategy}
    if unchanged and new_guards == current.guardrails:
        raise HTTPException(422, "sim.config_unchanged")
    last = sim.last_day(pid)
    effective = cfg.start_date if last is None else last + timedelta(days=1)
    return _out(add_version(request.app.state.engine, pid, effective, body.reason.strip(),
                            strategy, new_guards))  # fmt: skip


class PlanVersionOut(BaseModel):
    version: int
    effective_from: date
    created_at: str
    reason: str
    plans: list[dict[str, Any]]


class SavingsPlansOut(BaseModel):
    # What a portfolio without plan versions saves (allocated by its strategy).
    savings_amount: str
    savings_day: int
    versions: list[PlanVersionOut]


class PlanVersionIn(BaseModel):
    """``plans`` replaces the whole set; an empty list stops saving."""

    reason: str = Field(min_length=1)
    plans: list[SavingsPlanIn]


def _plan_out(v: PlanVersion) -> PlanVersionOut:
    return PlanVersionOut(version=v.version, effective_from=v.effective_from,
                          created_at=v.created_at, reason=v.reason,
                          plans=[p.to_dict() for p in v.plans])  # fmt: skip


@router.get("/api/portfolios/{pid}/savings-plans")
def get_savings_plans(request: Request, pid: str) -> SavingsPlansOut:
    base = _known(request, pid).base_config(pid)
    return SavingsPlansOut(
        savings_amount=str(base.savings_amount),
        savings_day=base.savings_day,
        versions=[_plan_out(v) for v in list_plan_versions(request.app.state.engine, pid)],
    )


@router.post("/api/portfolios/{pid}/savings-plans", status_code=201)
def create_plan_version(request: Request, pid: str, body: PlanVersionIn) -> PlanVersionOut:
    """Append a version effective from the next simulation step; earlier versions stay."""
    sim = _known(request, pid)
    engine = request.app.state.engine
    jobs: Jobs = request.app.state.jobs
    with jobs.lock:
        if any(j.portfolio_id == pid and j.state == "running" for j in jobs.by_id.values()):
            raise HTTPException(409, "sim.job_running")
    reason = body.reason.strip()
    if not reason:
        raise HTTPException(422, "sim.invalid_config:reason must not be blank")
    versions = list_plan_versions(engine, pid)
    base = sim.base_config(pid)
    known = {p.id for v in versions for p in v.plans}
    number = max((int(i) for i in known), default=0)
    plans: list[SavingsPlan] = []
    try:
        for item in body.plans:
            if item.id is None:
                number += 1
                plans.append(item.to_plan(str(number)))
            elif item.id in known:
                plans.append(item.to_plan(item.id))
            else:
                raise HTTPException(422, f"sim.savings_plan_unknown:{item.id}")
        if len({p.id for p in plans}) != len(plans):
            raise ValueError("savings plan ids must be unique")
    except ValueError as exc:
        raise HTTPException(422, f"sim.invalid_config:{exc}") from exc
    current = versions[-1].plans if versions else None
    stops_nothing = current is None and not plans and base.savings_amount == 0
    if stops_nothing or current == tuple(plans):
        raise HTTPException(422, "sim.config_unchanged")
    legacy = sim.legacy_currencies(pid)
    for p in plans:  # the engine would reject every order of such a plan
        if p.instrument_id in legacy:
            raise HTTPException(422, f"sim.savings_plan_legacy_currency:{p.instrument_id}")
    _sync_instruments(request, list(dict.fromkeys(p.instrument_id for p in plans)))
    last = sim.last_day(pid)
    effective = base.start_date if last is None else last + timedelta(days=1)
    return _plan_out(add_plan_version(engine, pid, effective, reason, tuple(plans)))
