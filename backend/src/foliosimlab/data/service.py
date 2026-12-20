"""Ingest (provider -> cache) and the data status service."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal

from sqlalchemy import Engine, text

from foliosimlab.core.instruments import simulatable
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.ports import (
    Bar,
    CorporateAction,
    CorporateActionKind,
    MarketDataProvider,
    ProviderError,
    bar_provider_id,
)
from foliosimlab.data.quality import QualityIssue, check_bars, usable_bars
from foliosimlab.data.store import DERIVED, MANUAL, MarketStore

MAX_GAP_DAYS = 5  # calendar days between bars; longer spans are reported as gaps
STALE_AFTER_DAYS = 5  # last bar older than this (vs. as_of) is reported stale


@dataclass(frozen=True)
class IngestReport:
    bars_stored: int
    actions_stored: int
    issues: list[QualityIssue]


def log_provider_error(
    engine: Engine, provider: str, instrument_id: str | None, exc: ProviderError, now: datetime
) -> None:
    with engine.begin() as c:
        c.execute(
            text(
                "insert into provider_errors "
                "(provider, instrument_id, occurred_at, message_key, detail) "
                "values (:p, :i, :t, :k, :d)"
            ),
            {
                "p": provider,
                "i": instrument_id,
                "t": now.isoformat(),
                "k": exc.key,
                "d": exc.detail,
            },
        )


def _fetch(
    provider: MarketDataProvider,
    engine: Engine,
    instrument_id: str,
    start: date,
    end: date,
    now: datetime,
) -> tuple[list[Bar], list[CorporateAction]]:
    try:
        bars = provider.bars(instrument_id, start, end)
        return bars, provider.corporate_actions(instrument_id, start, end)
    except ProviderError as exc:
        log_provider_error(engine, provider.capabilities().provider_id, instrument_id, exc, now)
        raise


def ingest(
    provider: MarketDataProvider,
    store: MarketStore,
    engine: Engine,
    instrument_id: str,
    start: date,
    end: date,
    now: datetime | None = None,
) -> IngestReport:
    """Fetch, quality-check and cache one instrument. Provider errors are logged and re-raised."""
    now = datetime.now(UTC) if now is None else now
    bars, actions = _fetch(provider, engine, instrument_id, start, end, now)
    issues = check_bars(bars)
    stored = store.write_bars(usable_bars(bars), now)
    n_actions = store.write_actions(actions, now)
    return IngestReport(stored, n_actions, issues)


# Relative change of a stored factor that counts as "the provider re-adjusted the past";
# smaller differences are float noise of the delivered adjusted close.
FACTOR_TOLERANCE = Decimal("0.00001")
_FACTOR_QUANTUM = Decimal("0.00000001")
_ADJUSTING = (CorporateActionKind.SPLIT, CorporateActionKind.DIVIDEND)


def refresh(
    provider: MarketDataProvider,
    store: MarketStore,
    engine: Engine,
    instrument_id: str,
    start: date,
    end: date,
    now: datetime | None = None,
) -> IngestReport:
    """Incremental :func:`ingest` that keeps ``adj_factor`` consistent over the whole history.

    A split or dividend changes the provider's factors for the entire past. If the refetched
    tail shows that (or the cache still carries factors from before a recorded action), the
    full stored history is fetched again and the older bars get the new factors only. Nothing
    is written unless every request succeeded.
    """
    now = datetime.now(UTC) if now is None else now
    pid = bar_provider_id(provider, instrument_id)
    stored = {b.day: b for b in store.bars(instrument_id, pid)}
    today = now.astimezone(UTC).date()
    if not stored:
        report = ingest(provider, store, engine, instrument_id, start, end, now)
        store.mark_factors_synced(pid, instrument_id, today)
        return report
    bars, actions = _fetch(provider, engine, instrument_id, start, end, now)
    known = {
        (a.ex_date, a.kind): a
        for a in store.corporate_actions(instrument_id, end)
        if a.provider == pid and a.kind in _ADJUSTING
    }
    outdated = (
        any(
            b.day in stored and _factor_changed(stored[b.day].adj_factor, b.adj_factor)
            for b in bars
        )
        or any(a.kind in _ADJUSTING and (a.ex_date, a.kind) not in known for a in actions)
        or _cache_outdated(store, pid, instrument_id, set(known))
    )
    factors: dict[date, Decimal] = {}
    complete = False
    if outdated:
        first = min(stored)
        full, full_actions = _fetch(provider, engine, instrument_id, first, end, now)
        usable = usable_bars(full)
        factors = _new_factors(stored, usable)
        complete = _covers_history(store, pid, instrument_id, first, usable)
        bars = [b for b in full if b.day >= start]
        actions = [
            a for a in full_actions if a.ex_date >= start or (a.ex_date, a.kind) not in known
        ]
    issues = check_bars(bars)
    if factors:
        store.set_adj_factors(pid, instrument_id, factors)
    n_bars = store.write_bars(usable_bars(bars), now)
    n_actions = store.write_actions(actions, now)
    if complete:  # a truncated answer is tried again with the next update
        store.mark_factors_synced(pid, instrument_id, today)
    return IngestReport(n_bars, n_actions, issues)


def _factor_changed(old: Decimal | None, new: Decimal | None) -> bool:
    if old is None or new is None:
        return old is not new
    return abs(new - old) > FACTOR_TOLERANCE * abs(old)


def _cache_outdated(
    store: MarketStore,
    provider: str,
    instrument_id: str,
    known: set[tuple[date, CorporateActionKind]],
) -> bool:
    """Whether stored factors may lack a recorded action; finds caches of v1.1.5 and older.

    Without a sync mark, the factors come from a version that left splits out of them. A bar
    before an ex-date that was fetched before it cannot include that action.
    """
    synced = store.factors_synced(provider, instrument_id)
    pending = [(ex, kind) for ex, kind in known if synced is None or synced < ex]
    if not pending:
        return False
    fetched = store.fetch_days(provider, instrument_id)
    return any(
        day < ex and (at < ex or (synced is None and kind is CorporateActionKind.SPLIT))
        for ex, kind in pending
        for day, at in fetched.items()
    )


def _covers_history(
    store: MarketStore, provider: str, instrument_id: str, first: date, full: list[Bar]
) -> bool:
    """Whether a full refetch is all there is to get.

    An answer that starts well after the first stored bar may be a hiccup, so it is tried
    again. Once the next one starts no later, the provider's history simply is shorter.
    """
    if not full:
        return False
    start = min(b.day for b in full)
    if start <= first + timedelta(MAX_GAP_DAYS):
        return True
    before = store.history_start(provider, instrument_id)
    store.set_history_start(provider, instrument_id, start)
    return before is not None and start <= before


def _new_factors(stored: dict[date, Bar], full: list[Bar]) -> dict[date, Decimal]:
    """Factors for the stored raw closes that give the provider's current adjusted closes.

    A stored day the provider no longer returns is rescaled like the next later day.
    """
    fresh = {b.day: b for b in full}
    out: dict[date, Decimal] = {}
    scale = Decimal(1)
    for day in sorted(stored, reverse=True):
        old, new = stored[day], fresh.get(day)
        if new is not None and new.adj_factor is not None and old.close > 0:
            factor = new.adj_factor * new.close / old.close
            if old.adj_factor:
                scale = factor / old.adj_factor
        elif old.adj_factor is not None:
            factor = old.adj_factor * scale
        else:
            continue
        out[day] = factor.quantize(_FACTOR_QUANTUM, rounding=ROUND_HALF_EVEN)
    return out


@dataclass(frozen=True)
class Gap:
    after: date
    before: date
    days: int


@dataclass(frozen=True)
class ProviderErrorInfo:
    provider: str
    occurred_at: str
    message_key: str
    detail: str


@dataclass
class InstrumentStatus:
    instrument_id: str
    name: str
    currency: str
    simulatable: bool
    state: str  # ok | stale | no_data
    first_bar: date | None = None
    last_bar: date | None = None
    bar_count: int = 0
    staleness_days: int | None = None
    isin: str | None = None
    gaps: list[Gap] = field(default_factory=list)
    errors: list[ProviderErrorInfo] = field(default_factory=list)
    user_added: bool = False
    manual: bool = False  # some prices were typed in by the user
    derived: bool = False  # some closes are derived from the home listing and ECB rates
    derived_days: int = 0  # days with such a close


def find_gaps(days: list[date], max_gap_days: int = MAX_GAP_DAYS) -> list[Gap]:
    """Spans between consecutive bar dates longer than ``max_gap_days`` calendar days.

    No exchange calendar yet: weekends and short holiday breaks stay under the limit.
    """
    return [
        Gap(a, b, (b - a).days)
        for a, b in zip(days, days[1:], strict=False)
        if (b - a).days > max_gap_days
    ]


def data_status(
    engine: Engine, store: MarketStore, as_of: date, errors_per_instrument: int = 5
) -> list[InstrumentStatus]:
    master = InstrumentMaster(engine)
    out: list[InstrumentStatus] = []
    for inst in master.list():
        days = [d for d in store.bar_dates(inst.id) if d <= as_of]
        st = InstrumentStatus(
            inst.id,
            inst.name,
            inst.currency,
            simulatable(inst.currency),
            "no_data",
            isin=inst.isin,
        )
        st.user_added = inst.user_added
        st.manual = inst.user_added and bool(store.bars(inst.id, MANUAL))
        st.derived_days = len([b for b in store.bars(inst.id, DERIVED) if b.day <= as_of])
        st.derived = st.derived_days > 0
        if days:
            st.first_bar, st.last_bar, st.bar_count = days[0], days[-1], len(days)
            st.staleness_days = (as_of - days[-1]).days
            st.state = "stale" if st.staleness_days > STALE_AFTER_DAYS else "ok"
            st.gaps = find_gaps(days)
        with engine.connect() as c:
            rows = c.execute(
                text(
                    "select provider, occurred_at, message_key, detail from provider_errors "
                    "where instrument_id=:i order by id desc limit :n"
                ),
                {"i": inst.id, "n": errors_per_instrument},
            )
            st.errors = [ProviderErrorInfo(*r) for r in rows]
        out.append(st)
    return out


@dataclass(frozen=True)
class FxStatus:
    base: str
    quote: str
    last_day: date | None
    staleness_days: int | None
    state: str  # ok | stale | no_data


def fx_status(store: MarketStore, currencies: list[str], as_of: date) -> list[FxStatus]:
    out = []
    for quote in sorted(currencies):
        days = [r.day for r in store.fx_rates("EUR", quote) if r.day <= as_of]
        if not days:
            out.append(FxStatus("EUR", quote, None, None, "no_data"))
            continue
        age = (as_of - max(days)).days
        out.append(
            FxStatus("EUR", quote, max(days), age, "stale" if age > STALE_AFTER_DAYS else "ok")
        )
    return out


__all__ = [
    "FxStatus",
    "Gap",
    "IngestReport",
    "InstrumentStatus",
    "data_status",
    "find_gaps",
    "fx_status",
    "ingest",
    "log_provider_error",
    "refresh",
]
