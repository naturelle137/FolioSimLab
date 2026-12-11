from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from foliosimlab.app.db import make_engine, run_migrations
from foliosimlab.app.server import create_app
from foliosimlab.data.csv_import import CsvProvider
from foliosimlab.data.instruments import Instrument, InstrumentMaster
from foliosimlab.data.ports import (
    Bar,
    FundTaxType,
    InstrumentRef,
    InstrumentType,
    MarketDataProvider,
    ProviderError,
)
from foliosimlab.data.quality import check_bars
from foliosimlab.data.service import data_status, find_gaps, ingest
from foliosimlab.data.store import AsOfStatus, MarketStore

FIX = Path(__file__).parent / "fixtures"
NOW = datetime(2024, 1, 16, 8, 0, tzinfo=UTC)
D = Decimal


def provider() -> CsvProvider:
    return CsvProvider(
        InstrumentRef("X", "EUR"), FIX / "sample_bars.csv", FIX / "sample_actions.csv"
    )


def setup(tmp_path: Path) -> tuple[Engine, MarketStore]:
    engine = make_engine(tmp_path)
    run_migrations(engine)
    store = MarketStore(tmp_path)
    InstrumentMaster(engine).upsert(Instrument("X", "Test X", "EUR", InstrumentType.EQUITY))
    return engine, store


def test_csv_is_a_provider_and_import_roundtrips(tmp_path: Path) -> None:
    p = provider()
    assert isinstance(p, MarketDataProvider)
    assert p.capabilities().redistribution_allowed is False
    engine, store = setup(tmp_path)
    rep = ingest(p, store, engine, "X", date(2024, 1, 1), date(2024, 12, 31), NOW)
    assert (rep.bars_stored, rep.actions_stored, rep.issues) == (5, 2, [])
    bars = store.bars("X")
    assert bars[2].volume is None and bars[0].close == D("100")
    assert bars[0].source_ref == "sample_bars.csv:2" and bars[0].provider == "csv"
    acts = store.corporate_actions("X", date(2024, 1, 10))
    assert [(a.kind.value, a.value) for a in acts] == [("dividend", D("0.45"))]


def test_as_of_ok_stale_missing_no_lookahead(tmp_path: Path) -> None:
    engine, store = setup(tmp_path)
    ingest(provider(), store, engine, "X", date(2024, 1, 1), date(2024, 12, 31), NOW)
    assert store.price_as_of("X", date(2024, 1, 3)).status is AsOfStatus.OK
    sat = store.price_as_of("X", date(2024, 1, 6))
    assert (sat.status, sat.bar_date, sat.close, sat.staleness_days) == (
        AsOfStatus.STALE,
        date(2024, 1, 5),
        D("101"),
        1,
    )
    assert store.price_as_of("X", date(2024, 1, 1)).status is AsOfStatus.MISSING  # before first
    too_old = store.price_as_of("X", date(2024, 1, 11))  # 6 days after Jan 5
    assert too_old.status is AsOfStatus.MISSING and too_old.close is None
    assert store.price_as_of("X", date(2024, 1, 3)).close == D("101.5")  # not Jan 4's
    assert store.price_as_of("nope", date(2024, 1, 3)).status is AsOfStatus.MISSING


def test_as_of_empty_store(tmp_path: Path) -> None:
    assert MarketStore(tmp_path).price_as_of("X", date(2024, 1, 1)).status is AsOfStatus.MISSING


def test_upsert_replaces_same_day_and_keeps_others(tmp_path: Path) -> None:
    store = MarketStore(tmp_path)

    def mk(d: date, c: str) -> Bar:
        return Bar("X", d, D(c), None, None, "t", "r")

    store.write_bars([mk(date(2024, 1, 2), "1"), mk(date(2024, 1, 3), "2")], NOW)
    store.write_bars([mk(date(2024, 1, 3), "3")], NOW)
    assert [b.close for b in store.bars("X")] == [D("1"), D("3")]


def test_rejects_excess_decimals_and_naive_time(tmp_path: Path) -> None:
    store = MarketStore(tmp_path)
    b = Bar("X", date(2024, 1, 2), D("1.123456789"), None, None, "t", "r")
    with pytest.raises(ValueError):
        store.write_bars([b], NOW)
    ok = Bar("X", date(2024, 1, 2), D("1"), None, None, "t", "r")
    with pytest.raises(ValueError):
        store.write_bars([ok], datetime(2024, 1, 1))


def test_quality_checks() -> None:
    def mk(d: int, c: str) -> Bar:
        return Bar("X", date(2024, 1, d), D(c), None, None, "t", "r")

    bars = [mk(2, "10"), mk(3, "10"), mk(3, "11"), mk(4, "0"), mk(5, "-1"), mk(8, "20")]
    keys = [(i.key.split(".")[-1], i.day) for i in check_bars(bars)]
    assert keys == [
        ("duplicate_date", "2024-01-03"),
        ("non_positive_price", "2024-01-04"),
        ("non_positive_price", "2024-01-05"),
    ]
    jump = check_bars([mk(2, "10"), mk(3, "20.01")])
    assert [i.key for i in jump] == ["data.quality.extreme_jump"]
    assert check_bars([mk(2, "10"), mk(3, "15")]) == []  # exactly +50 % is not flagged


def test_bad_rows_not_stored(tmp_path: Path) -> None:
    csv = tmp_path / "b.csv"
    csv.write_text("date,close\n2024-01-02,10\n2024-01-02,11\n2024-01-03,0\n")
    engine, store = setup(tmp_path)
    p = CsvProvider(InstrumentRef("X", "EUR"), csv)
    rep = ingest(p, store, engine, "X", date(2024, 1, 1), date(2024, 2, 1), NOW)
    assert rep.bars_stored == 1 and len(rep.issues) == 2
    assert [b.close for b in store.bars("X")] == [D("10")]


def test_gap_detection() -> None:
    days = [date(2024, 1, 2), date(2024, 1, 5), date(2024, 1, 15), date(2024, 1, 20)]
    gaps = find_gaps(days)
    assert [(g.after, g.before, g.days) for g in gaps] == [
        (date(2024, 1, 5), date(2024, 1, 15), 10)
    ]
    assert find_gaps([]) == []


def test_status_and_provider_errors(tmp_path: Path) -> None:
    engine, store = setup(tmp_path)
    InstrumentMaster(engine).upsert(Instrument("EMPTY", "Empty", "EUR", InstrumentType.ETF))
    ingest(provider(), store, engine, "X", date(2024, 1, 1), date(2024, 12, 31), NOW)
    bad = CsvProvider(InstrumentRef("EMPTY", "EUR"), tmp_path / "missing.csv")
    with pytest.raises(ProviderError):
        ingest(bad, store, engine, "EMPTY", date(2024, 1, 1), date(2024, 2, 1), NOW)
    st = {s.instrument_id: s for s in data_status(engine, store, date(2024, 1, 16))}
    x = st["X"]
    assert (x.state, x.last_bar, x.staleness_days, x.bar_count) == (
        "stale",
        date(2024, 1, 15),
        1,
        5,
    ) or x.state == "ok"
    assert [(g.after, g.days) for g in x.gaps] == [(date(2024, 1, 5), 10)]
    assert st["EMPTY"].state == "no_data"
    assert st["EMPTY"].errors[0].message_key == "data.csv.unreadable"
    late = {s.instrument_id: s for s in data_status(engine, store, date(2024, 2, 1))}
    assert late["X"].state == "stale"


def test_csv_errors_carry_keys(tmp_path: Path) -> None:
    def err(content: str) -> str:
        f = tmp_path / "e.csv"
        f.write_text(content)
        with pytest.raises(ProviderError) as ei:
            CsvProvider(InstrumentRef("X", "EUR"), f).bars("X", date.min, date.max)
        return ei.value.key

    assert err("date,price\n") == "data.csv.missing_column"
    assert err("date,close\nnot-a-date,1\n") == "data.csv.bad_date"
    assert err("date,close\n2024-01-02,abc\n") == "data.csv.bad_number"
    assert err("date,close\n2024-01-02,1.123456789\n") == "data.csv.bad_number"


def test_instrument_master(tmp_path: Path) -> None:
    engine = make_engine(tmp_path)
    run_migrations(engine)
    m = InstrumentMaster(engine)
    m.upsert(
        Instrument(
            "IWDA",
            "World ETF",
            "EUR",
            InstrumentType.ETF,
            "IE00B4L5Y983",
            FundTaxType.EQUITY_FUND,
            {"yahoo": "IWDA.AS", "csv": "iwda"},
        )
    )
    got = m.get("IWDA")
    assert got is not None and got.tickers["yahoo"] == "IWDA.AS"
    assert got.fund_tax_type is FundTaxType.EQUITY_FUND
    with pytest.raises(ValueError):
        m.upsert(
            Instrument("S", "Share", "EUR", InstrumentType.EQUITY, None, FundTaxType.EQUITY_FUND)
        )
    assert m.get("none") is None


def test_status_endpoint(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path))
    app = client.app
    engine, store = app.state.engine, MarketStore(tmp_path)  # type: ignore[attr-defined]
    InstrumentMaster(engine).upsert(Instrument("X", "Test X", "EUR", InstrumentType.EQUITY))
    ingest(provider(), store, engine, "X", date(2024, 1, 1), date(2024, 12, 31), NOW)
    r = client.get("/api/data/status", params={"as_of": "2024-01-16"})
    assert r.status_code == 200
    body = r.json()
    inst = body["instruments"][0]
    assert body["as_of"] == "2024-01-16" and inst["last_bar"] == "2024-01-15"
    assert inst["gaps"] == [{"after": "2024-01-05", "before": "2024-01-15", "days": 10}]
    assert client.get("/api/data/status").status_code == 200
