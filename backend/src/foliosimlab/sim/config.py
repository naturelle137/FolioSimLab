"""Portfolio setup for the simulation engine (stored as JSON next to the portfolio)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Any

from foliosimlab.core.money import CENT
from foliosimlab.tax.fees import EXAMPLE_PROFILES, FeeProfile
from foliosimlab.tax.profile import TaxProfile

GUARDRAIL_FIELDS = (
    "max_position_weight",
    "max_single_stock_weight",
    "max_direct_stock_allocation",
    "min_cash_weight",
    "max_monthly_turnover",
)


MAX_AMOUNT = Decimal("1e12")  # EUR; amounts entered by a user stay below this


def check_cents(name: str, amount: Decimal) -> None:
    """The ledger books whole cents only; a finer amount is refused, never rounded."""
    if amount != amount.quantize(CENT):
        raise ValueError(f"{name} must have at most 2 decimal places")


def check_input_amount(name: str, amount: Decimal) -> None:
    """A new EUR amount. Not for ``__post_init__``: stored configs must keep loading."""
    if not amount.is_finite():
        raise ValueError(f"{name} must be a finite number")
    if abs(amount) >= MAX_AMOUNT:  # before ``quantize``, which fails on huge numbers
        raise ValueError(f"{name} must be below {MAX_AMOUNT:f}")
    check_cents(name, amount)


class SimNotModelled(ValueError):
    """A requested setup the engine does not model; it never approximates silently."""


class DividendMode(StrEnum):
    REINVEST = "reinvest"  # whole net dividend is bought back into the same instrument
    PAYOUT = "payout"  # net dividend leaves the portfolio as a Withdrawal
    SPLIT = "split"  # ``reinvest_share`` reinvested, the rest paid out


class Execution(StrEnum):
    CLOSE = "close"  # raw close of the decision day
    NEXT_OPEN = "next_open"  # needs open prices; bars carry only closes (not modelled)


class WithdrawalMode(StrEnum):
    FIXED = "fixed"  # the same amount every month
    PERCENT = "percent"  # annual rate of the gross portfolio value, paid in 12 monthly parts
    INDEXED = "indexed"  # fixed amount raised each January by a user-entered rate


def parse_month(value: str) -> tuple[int, int]:
    """``YYYY-MM`` -> (year, month)."""
    try:
        d = date.fromisoformat(f"{value}-01")
    except (ValueError, TypeError):
        raise ValueError(f"month must be YYYY-MM, got {value!r}") from None
    if len(value) != 7:
        raise ValueError(f"month must be YYYY-MM, got {value!r}")
    return d.year, d.month


@dataclass(frozen=True, slots=True)
class WithdrawalPlan:
    """A monthly withdrawal (Entnahmeplan) in EUR, funded by selling holdings.

    ``fixed``: ``amount`` per month. ``indexed``: ``amount`` in the start year, raised each
    January by ``indexation`` % p.a. (compounded, cents half-even each step); the rate is a user
    input, no inflation data is used. ``percent``: ``rate`` % p.a. of the gross portfolio value
    on the first clock day of each year (first partial year: on the plan start day), paid in 12
    monthly parts of ``base * rate / 100 / 12`` (cents half-even); ``amount`` is 0.
    """

    amount: Decimal  # per month, base currency, > 0 (0 for ``percent``)
    day: int = 1  # day of month; clamped to the month end, next trading day if closed
    start: str = ""  # first month, YYYY-MM
    end: str | None = None  # last month, YYYY-MM (inclusive); None: open-ended
    mode: WithdrawalMode = WithdrawalMode.FIXED
    rate: Decimal | None = None  # percent: annual rate in %, within (0, 100]
    indexation: Decimal | None = None  # indexed: annual raise in %, within [0, 100]

    def __post_init__(self) -> None:
        mode = WithdrawalMode(self.mode)
        object.__setattr__(self, "mode", mode)
        if mode is WithdrawalMode.PERCENT:
            if self.amount != 0 or self.indexation is not None:
                raise ValueError("percent withdrawal takes only a rate (amount 0, no indexation)")
            if self.rate is None or not Decimal(0) < self.rate <= Decimal(100):
                raise ValueError("withdrawal rate must be within (0, 100] percent")
        else:
            if not self.amount > 0:
                raise ValueError("withdrawal amount must be greater than 0")
            if self.rate is not None:
                raise ValueError("withdrawal rate is only used by the percent mode")
            if mode is WithdrawalMode.INDEXED:
                if self.indexation is None or not Decimal(0) <= self.indexation <= Decimal(100):
                    raise ValueError("withdrawal indexation must be within [0, 100] percent")
            elif self.indexation is not None:
                raise ValueError("withdrawal indexation is only used by the indexed mode")
        if not 1 <= self.day <= 31:
            raise ValueError("withdrawal day must be within 1..31")
        first = parse_month(self.start)
        if self.end is not None and parse_month(self.end) < first:
            raise ValueError("withdrawal end must not be before start")

    def to_dict(self) -> dict[str, Any]:
        return {
            "amount": str(self.amount), "day": self.day, "start": self.start, "end": self.end,
            "mode": self.mode.value,
            "rate": None if self.rate is None else str(self.rate),
            "indexation": None if self.indexation is None else str(self.indexation),
        }  # fmt: skip

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> WithdrawalPlan:
        return cls(
            Decimal(d["amount"]), int(d["day"]), d["start"], d.get("end"),
            WithdrawalMode(d.get("mode", "fixed")),
            None if d.get("rate") is None else Decimal(d["rate"]),
            None if d.get("indexation") is None else Decimal(d["indexation"]),
        )  # fmt: skip


QUANTITY_DECIMALS = 6  # fractional shares from savings plans


@dataclass(frozen=True, slots=True)
class OpeningPosition:
    """A position of an existing depot, held at the start of ``start_date``."""

    instrument_id: str
    quantity: Decimal
    avg_cost: Decimal  # EUR per share, fees included
    acquired: date | None = None  # None: unknown, before the start date
    tradable: bool = True
    manual_price: Decimal | None = None  # EUR per share; only for positions not tradable

    def __post_init__(self) -> None:
        for name in ("quantity", "avg_cost", "manual_price"):
            v = getattr(self, name)
            if v is not None and not (v.is_finite() and 0 <= v < Decimal("1e12")):
                raise ValueError(f"opening {name} must be a non-negative number")
        if self.quantity <= 0 or self.quantity != self.quantity.quantize(
            Decimal(1).scaleb(-QUANTITY_DECIMALS)
        ):
            raise ValueError("opening quantity must be positive with at most 6 decimals")
        if self.manual_price is not None and self.tradable:
            raise ValueError("a manual price is only for positions marked not tradable")

    def to_dict(self) -> dict[str, Any]:
        return {
            "instrument_id": self.instrument_id,
            "quantity": str(self.quantity),
            "avg_cost": str(self.avg_cost),
            "acquired": None if self.acquired is None else self.acquired.isoformat(),
            "tradable": self.tradable,
            "manual_price": None if self.manual_price is None else str(self.manual_price),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> OpeningPosition:
        return cls(
            d["instrument_id"],
            Decimal(d["quantity"]),
            Decimal(d["avg_cost"]),
            None if d.get("acquired") is None else date.fromisoformat(d["acquired"]),
            bool(d.get("tradable", True)),
            None if d.get("manual_price") is None else Decimal(d["manual_price"]),
        )


@dataclass(frozen=True, slots=True)
class SavingsPlan:
    """A monthly savings plan (Sparplan) buying one instrument with a fixed EUR amount.

    Months are inclusive ``YYYY-MM``. No instalment is paid in the months ``pause_start`` ..
    ``pause_end`` (``pause_end`` ``None``: paused until a later version says otherwise) and
    paused months are not caught up.
    """

    id: str  # stable across versions, so an edited plan never pays a month twice
    instrument_id: str
    amount: Decimal  # per month, base currency, > 0, whole cents
    day: int  # day of month; clamped to the month end, next trading day if closed
    start: str  # first month
    end: str | None = None  # last month; None: open-ended
    pause_start: str | None = None
    pause_end: str | None = None

    def __post_init__(self) -> None:
        if not self.id or not self.id.isdigit():
            raise ValueError("savings plan id must be a number")
        if not self.instrument_id:
            raise ValueError("savings plan needs an instrument")
        if not (self.amount.is_finite() and self.amount > 0):
            raise ValueError("savings plan amount must be greater than 0")
        check_cents("savings plan amount", self.amount)
        if not 1 <= self.day <= 31:
            raise ValueError("savings plan day must be within 1..31")
        first = parse_month(self.start)
        if self.end is not None and parse_month(self.end) < first:
            raise ValueError("savings plan end must not be before start")
        if self.pause_end is not None and self.pause_start is None:
            raise ValueError("savings plan pause end needs a pause start")
        if self.pause_start is not None:
            paused = parse_month(self.pause_start)
            if self.pause_end is not None and parse_month(self.pause_end) < paused:
                raise ValueError("savings plan pause end must not be before pause start")

    def pays_in(self, year: int, month: int) -> bool:
        """Whether the plan has an instalment in this month."""
        m = f"{year:04d}-{month:02d}"
        if m < self.start or (self.end is not None and m > self.end):
            return False
        paused = self.pause_start is not None and m >= self.pause_start
        return not (paused and (self.pause_end is None or m <= self.pause_end))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "instrument_id": self.instrument_id, "amount": str(self.amount),
            "day": self.day, "start": self.start, "end": self.end,
            "pause_start": self.pause_start, "pause_end": self.pause_end,
        }  # fmt: skip

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> SavingsPlan:
        return cls(
            str(d["id"]), d["instrument_id"], Decimal(d["amount"]), int(d["day"]), d["start"],
            d.get("end"), d.get("pause_start"), d.get("pause_end"),
        )  # fmt: skip


@dataclass(frozen=True, slots=True)
class SimConfig:
    instruments: tuple[str, ...]  # price universe; the clock is the union of their bar days
    start_date: date
    start_capital: Decimal
    savings_amount: Decimal = Decimal("0")  # per month, base currency
    savings_day: int = 1  # day of month; clamped to the month end, next trading day if closed
    dividend_mode: DividendMode = DividendMode.REINVEST
    reinvest_share: Decimal = Decimal("1")  # only used by DividendMode.SPLIT
    # Only with DividendMode.REINVEST: a dividend whose net amount (EUR, after tax) is below this
    # is paid out, at or above it reinvested. Versioned (``sim.versions``). ``None``: no minimum.
    reinvest_min_amount: Decimal | None = None
    broker_profile: str = "neobroker"  # id of the profile; the values are in ``fee_profile``
    church_tax_rate: Decimal = Decimal("0")
    joint: bool = False
    freistellungsauftrag_share: Decimal = Decimal("1")
    # Confirmed Freistellungsauftrag per year (``app.allowance``); kept in the settings, not in
    # the stored config (not part of ``to_dict``).
    allowance_by_year: tuple[tuple[int, Decimal], ...] = ()
    execution: Execution = Execution.CLOSE
    strategy: dict[str, Any] = field(default_factory=lambda: {"kind": "hold"})
    # Hard guardrails, enforced by the engine on every order whatever the strategy proposes.
    # Weights are fractions of the portfolio value (cash included).
    max_position_weight: Decimal | None = None  # any instrument, e.g. 0.5
    max_single_stock_weight: Decimal | None = None  # any single stock
    max_direct_stock_allocation: Decimal | None = None  # all stocks together
    min_cash_weight: Decimal | None = None  # cash left after a buy
    max_monthly_turnover: Decimal | None = None  # sold value per calendar month
    withdrawal: WithdrawalPlan | None = None
    # Snapshot of the fee profile values taken when the portfolio was created, so later edits in
    # Settings never change a re-run. ``None`` (portfolios created before snapshots existed):
    # the shipped example profile ``broker_profile``.
    fee_profile: FeeProfile | None = None
    # Plans per instrument; they replace ``savings_amount`` (which the strategy allocates).
    # ``None``: no such plans. Later changes are versions (``sim.versions``).
    savings_plans: tuple[SavingsPlan, ...] | None = None
    opening_positions: tuple[OpeningPosition, ...] = ()  # existing depot taken over at start

    def __post_init__(self) -> None:
        if not self.instruments:
            raise ValueError("instruments must not be empty")
        if self.start_capital < 0 or self.savings_amount < 0:
            raise ValueError("start_capital and savings_amount must not be negative")
        if self.savings_plans is not None:
            if self.savings_amount != 0:
                raise ValueError("savings_amount and savings_plans exclude each other")
            if len({p.id for p in self.savings_plans}) != len(self.savings_plans):
                raise ValueError("savings plan ids must be unique")
            if unknown := [
                p for p in self.savings_plans if p.instrument_id not in self.instruments
            ]:
                raise ValueError(
                    f"savings plan instrument {unknown[0].instrument_id!r} is not in instruments"
                )
        if not 1 <= self.savings_day <= 31:
            raise ValueError("savings_day must be within 1..31")
        if not Decimal(0) <= self.reinvest_share <= Decimal(1):
            raise ValueError("reinvest_share must be within 0..1")
        if self.reinvest_min_amount is not None:
            if self.dividend_mode is not DividendMode.REINVEST:
                raise ValueError("reinvest_min_amount needs dividend_mode reinvest")
            if not Decimal(0) < self.reinvest_min_amount < MAX_AMOUNT:
                raise ValueError("reinvest_min_amount must be greater than 0")
            check_cents("reinvest_min_amount", self.reinvest_min_amount)
        if self.fee_profile is None and self.broker_profile not in EXAMPLE_PROFILES:
            raise ValueError(f"unknown broker profile {self.broker_profile!r}")
        for name in GUARDRAIL_FIELDS:
            v = getattr(self, name)
            if v is not None and not (Decimal(0) < v <= Decimal(1) if name != "min_cash_weight"
                                      else Decimal(0) <= v < Decimal(1)):  # fmt: skip
                raise ValueError(f"{name} must be within (0, 1]" if name != "min_cash_weight"
                                 else "min_cash_weight must be within [0, 1)")  # fmt: skip
        if self.execution is not Execution.CLOSE:
            raise SimNotModelled("execution at the next open needs open prices (not modelled)")
        self.tax_profile()  # validates the tax fields
        held = [p.instrument_id for p in self.opening_positions]
        if len(set(held)) != len(held):
            raise ValueError("opening positions must not repeat an instrument")
        for p in self.opening_positions:
            if p.instrument_id not in self.instruments:
                raise ValueError(f"opening position {p.instrument_id} is not in instruments")
            if p.acquired is not None and p.acquired >= self.start_date:
                raise ValueError("opening acquisition date must be before the start date")

    def locked(self) -> dict[str, OpeningPosition]:
        """Opening positions marked not tradable, by instrument id."""
        return {p.instrument_id: p for p in self.opening_positions if not p.tradable}

    def fees(self) -> FeeProfile:
        """The fee profile in force: the snapshot, else the shipped example profile."""
        return self.fee_profile or EXAMPLE_PROFILES[self.broker_profile]

    def tax_profile(self) -> TaxProfile:
        return TaxProfile(
            self.church_tax_rate,
            self.joint,
            self.freistellungsauftrag_share,
            self.allowance_by_year,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "instruments": list(self.instruments),
            "start_date": self.start_date.isoformat(),
            "start_capital": str(self.start_capital),
            "savings_amount": str(self.savings_amount),
            "savings_day": self.savings_day,
            "dividend_mode": self.dividend_mode.value,
            "reinvest_share": str(self.reinvest_share),
            "broker_profile": self.broker_profile,
            "church_tax_rate": str(self.church_tax_rate),
            "joint": self.joint,
            "freistellungsauftrag_share": str(self.freistellungsauftrag_share),
            "execution": self.execution.value,
            "strategy": self.strategy,
            "withdrawal": None if self.withdrawal is None else self.withdrawal.to_dict(),
            # Omitted without a snapshot: configs of older portfolios stay byte-identical.
            **(
                {}
                if self.reinvest_min_amount is None
                else {"reinvest_min_amount": str(self.reinvest_min_amount)}
            ),
            **({} if self.fee_profile is None else {"fee_profile": self.fee_profile.to_dict()}),
            **(
                {}
                if self.savings_plans is None
                else {"savings_plans": [p.to_dict() for p in self.savings_plans]}
            ),
            **(
                {"opening_positions": [p.to_dict() for p in self.opening_positions]}
                if self.opening_positions
                else {}
            ),
            **{n: None if (v := getattr(self, n)) is None else str(v) for n in GUARDRAIL_FIELDS},
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> SimConfig:
        guards = {n: None if d.get(n) is None else Decimal(d[n]) for n in GUARDRAIL_FIELDS}
        return cls(
            instruments=tuple(d["instruments"]),
            start_date=date.fromisoformat(d["start_date"]),
            start_capital=Decimal(d["start_capital"]),
            savings_amount=Decimal(d["savings_amount"]),
            savings_day=int(d["savings_day"]),
            dividend_mode=DividendMode(d["dividend_mode"]),
            reinvest_share=Decimal(d["reinvest_share"]),
            reinvest_min_amount=None
            if d.get("reinvest_min_amount") is None
            else Decimal(d["reinvest_min_amount"]),
            broker_profile=d["broker_profile"],
            church_tax_rate=Decimal(d["church_tax_rate"]),
            joint=bool(d["joint"]),
            freistellungsauftrag_share=Decimal(d["freistellungsauftrag_share"]),
            execution=Execution(d["execution"]),
            strategy=dict(d["strategy"]),
            withdrawal=None
            if d.get("withdrawal") is None
            else WithdrawalPlan.from_dict(d["withdrawal"]),
            allowance_by_year=(),  # from the settings (``Simulator.config``)
            fee_profile=None
            if d.get("fee_profile") is None
            else FeeProfile.from_dict(d["fee_profile"]),
            savings_plans=None
            if d.get("savings_plans") is None
            else tuple(SavingsPlan.from_dict(p) for p in d["savings_plans"]),
            opening_positions=tuple(
                OpeningPosition.from_dict(p) for p in d.get("opening_positions", ())
            ),
            **guards,
        )
