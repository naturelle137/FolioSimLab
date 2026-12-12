"""SEC EDGAR adapter: synthetic companyfacts fixtures, no network."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from foliosimlab.data.edgar import (
    EdgarFundamentalProvider,
    RateLimiter,
    fetch_fundamentals,
)
from foliosimlab.data.observations import ObservationStatus, ObservationStore
from foliosimlab.data.ports import FundamentalProvider, ProviderError

FIX = Path(__file__).parent / "fixtures" / "edgar"
NOW = datetime(2024, 3, 1, tzinfo=UTC)


def fake_fetch(calls: list[tuple[str, str]]):  # type: ignore[no-untyped-def]
    def fetch(url: str, ua: str) -> str:
        calls.append((url, ua))
        name = "company_tickers.json" if "company_tickers" in url else "companyfacts_synthetic.json"
        return (FIX / name).read_text(encoding="utf-8")

    return fetch


def provider(tmp_path: Path, ua: str | None = "TestApp test@example.invalid", calls=None):  # type: ignore[no-untyped-def]
    return EdgarFundamentalProvider(
        tmp_path / "cache",
        ua,
        {"SYN": "syna"},
        fetch=fake_fetch([] if calls is None else calls),
        limiter=RateLimiter(10, sleep=lambda s: None),
        now=lambda: NOW,
    )


def dt(y: int, m: int, d: int) -> datetime:
    return datetime(y, m, d, tzinfo=UTC)


def test_protocol_and_capabilities(tmp_path: Path) -> None:
    p = provider(tmp_path)
    assert isinstance(p, FundamentalProvider)
    assert p.capabilities().licence_id == "us-gov-public-domain"
    assert p.capabilities().has_publication_timestamp


def test_mapping_amendment_and_dedupe(tmp_path: Path) -> None:
    p = provider(tmp_path)
    obs = p.observations("SYN", date(2000, 1, 1), date(2030, 1, 1))
    rev = [o for o in obs if o.field == "revenue"]
    # 10-K, 10-K/A (changed value) kept; 2024 comparative with unchanged amended value dropped
    assert [(o.value, o.available_at.date(), o.source_ref) for o in rev] == [
        (Decimal(1000), date(2023, 2, 15), "0001-23-000001|10-K"),
        (Decimal(990), date(2023, 6, 1), "0001-23-000050|10-K/A"),
    ]
    assert all(o.observed_at == dt(2022, 12, 31) for o in rev)
    q = [o for o in obs if o.field == "revenue_quarterly"]
    assert [o.value for o in q] == [Decimal(260)]  # 6-month YTD not modelled
    assets = next(o for o in obs if o.field == "total_assets")
    assert assets.value == Decimal("5000.5") and assets.unit == "USD"
    assert next(o for o in obs if o.field == "shares_outstanding").unit == "shares"
    assert {o.source for o in obs} == {"sec_edgar"}


def test_skipped_are_reported_not_invented(tmp_path: Path) -> None:
    p = provider(tmp_path)
    obs = p.observations("SYN", date(2000, 1, 1), date(2030, 1, 1))
    fields = {o.field for o in obs}
    assert "net_income" not in fields and "total_liabilities" not in fields
    skipped = "\n".join(p.report.skipped)
    assert "net_income: no data" in skipped
    assert "Liabilities: unit ['EUR'] not modelled" in skipped
    assert "180-day period not modelled" in skipped


def test_as_of_before_filing_is_missing(tmp_path: Path) -> None:
    store = ObservationStore(tmp_path)
    store.append(provider(tmp_path).observations("SYN", date(2000, 1, 1), date(2030, 1, 1)))
    assert store.as_of("SYN", "revenue", dt(2023, 2, 14)).status is ObservationStatus.MISSING
    r = store.as_of("SYN", "revenue", dt(2023, 2, 15))
    assert r.observation and r.observation.value == Decimal(1000)
    r = store.as_of("SYN", "revenue", dt(2023, 7, 1))
    assert r.observation and r.observation.value == Decimal(990)  # amendment is later revision
    assert store.as_of("SYN", "revenue", dt(2023, 2, 15)).observation.value == Decimal(1000)  # type: ignore[union-attr]


def test_missing_user_agent(tmp_path: Path) -> None:
    calls: list[tuple[str, str]] = []
    for ua in (None, "  "):
        with pytest.raises(ProviderError) as e:
            provider(tmp_path, ua, calls).observations("SYN", date(2000, 1, 1), date(2030, 1, 1))
        assert e.value.key == "data.edgar.user_agent_missing"
    assert calls == []


def test_user_agent_sent_and_cache_used(tmp_path: Path) -> None:
    calls: list[tuple[str, str]] = []
    p = provider(tmp_path, calls=calls)
    p.observations("SYN", date(2000, 1, 1), date(2030, 1, 1))
    assert len(calls) == 2 and {ua for _, ua in calls} == {"TestApp test@example.invalid"}
    assert "CIK0001234567.json" in calls[1][0]
    p.observations("SYN", date(2000, 1, 1), date(2030, 1, 1))
    assert len(calls) == 2  # served from the raw-response cache


def test_unknown_ticker_and_instrument(tmp_path: Path) -> None:
    p = provider(tmp_path)
    with pytest.raises(ProviderError) as e:
        p.observations("NOPE", date(2000, 1, 1), date(2030, 1, 1))
    assert e.value.key == "data.error.unknown_instrument"
    p._tickers["X"] = "zzzz"
    with pytest.raises(ProviderError) as e2:
        p.observations("X", date(2000, 1, 1), date(2030, 1, 1))
    assert e2.value.key == "data.edgar.unknown_ticker"


def test_rate_limiter() -> None:
    t = [0.0]
    sleeps: list[float] = []

    def sleep(s: float) -> None:
        sleeps.append(s)
        t[0] += s

    lim = RateLimiter(10, clock=lambda: t[0], sleep=sleep)
    for _ in range(10):
        lim.wait()
    assert sleeps == []
    lim.wait()  # 11th within the same second must wait
    assert sleeps == [pytest.approx(1.0)]
    for _ in range(25):
        lim.wait()
    assert t[0] <= 3.0 + 1e-9  # 36 calls at <=10/s need >= 3 s


def test_fetch_fundamentals_end_to_end(tmp_path: Path) -> None:
    from foliosimlab.app.db import make_engine, run_migrations
    from foliosimlab.data.instruments import Instrument, InstrumentMaster
    from foliosimlab.data.ports import InstrumentType

    engine = make_engine(tmp_path)
    run_migrations(engine)
    InstrumentMaster(engine).upsert(
        Instrument("SYN", "Synthetic", "USD", InstrumentType.EQUITY, tickers={"sec": "syna"})
    )
    with pytest.raises(ProviderError) as e:
        fetch_fundamentals(engine, tmp_path, date(2024, 3, 1), fetch=fake_fetch([]))
    assert e.value.key == "data.edgar.user_agent_missing"
    with pytest.raises(ValueError):
        fetch_fundamentals(engine, tmp_path, date(2024, 3, 1), "OTHER", "A a@b.invalid")
    n, report = fetch_fundamentals(
        engine, tmp_path, date(2024, 3, 1), "SYN", "A a@b.invalid", fetch=fake_fetch([])
    )
    assert n > 0 and report.skipped
    # the User-Agent was saved: a second run needs no argument
    n2, _ = fetch_fundamentals(engine, tmp_path, date(2024, 3, 1), fetch=fake_fetch([]))
    assert n2 == n
    assert ObservationStore(tmp_path).as_of("SYN", "revenue", dt(2024, 1, 1)).observation
