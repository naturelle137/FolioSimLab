"""Ingest (provider -> cache) and the data status service."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from sqlalchemy import Engine, text

from foliosimlab.core.instruments import simulatable
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.ports import MarketDataProvider, ProviderError
from foliosimlab.data.quality import QualityIssue, check_bars, usable_bars
from foliosimlab.data.store import MarketStore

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
    pid = provider.capabilities().provider_id
    try:
        bars = provider.bars(instrument_id, start, end)
        actions = provider.corporate_actions(instrument_id, start, end)
    except ProviderError as exc:
        log_provider_error(engine, pid, instrument_id, exc, now)
        raise
    issues = check_bars(bars)
    stored = store.write_bars(usable_bars(bars), now)
    n_actions = store.write_actions(actions, now)
    return IngestReport(stored, n_actions, issues)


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
    gaps: list[Gap] = field(default_factory=list)
    errors: list[ProviderErrorInfo] = field(default_factory=list)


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
            inst.id, inst.name, inst.currency, simulatable(inst.currency), "no_data"
        )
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
]
