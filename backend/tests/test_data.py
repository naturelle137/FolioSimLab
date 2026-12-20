from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from foliosimlab.app.db import make_engine, run_migrations
from foliosimlab.app.server import create_app
from foliosimlab.data.csv_import import CsvProvider
from foliosimlab.data.ecb import EcbFxProvider
from foliosimlab.data.instruments import Instrument, InstrumentMaster
from foliosimlab.data.ports import (
    Bar,
    FundTaxType,
    FxRate,
    InstrumentRef,
    InstrumentType,
    MarketDataProvider,
    ProviderError,
)
from foliosimlab.data.quality import check_bars
from foliosimlab.data.service import data_status, find_gaps, ingest, refresh
from foliosimlab.data.store import AsOfStatus, MarketStore
from foliosimlab.data.update import update_all
from foliosimlab.data.yahoo import YahooProvider, YahooRow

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


# -- adjustment factors over incremental updates (#228) ------------------------
START = date(2024, 1, 1)


class FakeYahoo(YahooProvider):
    """Yahoo adapter over an in-memory history; splits and dividends re-adjust the past."""

    def __init__(self, days: int) -> None:
        super().__init__({"X": "X"}, history=self._rows_for, sleep=lambda _: None)
        self.days = days
        self.split: tuple[int, D] | None = None  # (day index, ratio)
        self.dividend: tuple[int, D] | None = None  # (day index, cash per share)
        self.requests: list[tuple[date, date]] = []
        self.missing: set[date] = set()
        self.fail_full = False
        self.broken: set[date] = set()  # delivered with a zero close

    def _rows_for(self, ticker: str, start: date, end: date) -> list[YahooRow]:
        self.requests.append((start, end))
        if self.fail_full and start == START:
            raise ProviderError("data.error.network", "down")
        rows = []
        for i in range(self.days):
            day = START + timedelta(i)
            if not start <= day <= end or day in self.missing:
                continue
            adj = D(100)
            split = dividend = D(0)
            if self.split:
                adj = D(100) / self.split[1]  # Yahoo's close and adj close: split-adjusted
                split = self.split[1] if i == self.split[0] else D(0)
            close = adj
            if self.dividend:
                if i < self.dividend[0]:
                    adj = close * (1 - self.dividend[1] / close)
                dividend = self.dividend[1] if i == self.dividend[0] else D(0)
            if day in self.broken:
                close = adj = D(0)
            rows.append(YahooRow(day, close, adj, D(1000), dividend, split))
        return rows


def day(i: int) -> date:
    return START + timedelta(i)


def update(engine: Engine, store: MarketStore, fake: FakeYahoo) -> int:
    """One incremental update on the fake's last day; returns the number of requests."""
    last = day(fake.days - 1)
    now = datetime(last.year, last.month, last.day, 22, tzinfo=UTC)
    before = len(fake.requests)
    fresh = YahooProvider({"X": "X"}, history=fake._history, sleep=lambda _: None)
    have = store.bar_dates("X")
    refresh(fresh, store, engine, "X", have[-1] - timedelta(7) if have else START, last, now)
    return len(fake.requests) - before


def adjusted_closes(store: MarketStore) -> list[D]:
    return [b.close * b.adj_factor for b in store.bars("X") if b.adj_factor is not None]


def assert_no_jump(store: MarketStore) -> None:
    closes = adjusted_closes(store)
    assert len(closes) == len(store.bars("X"))
    assert max(closes) - min(closes) < D("0.001"), sorted(set(closes))


@pytest.mark.parametrize(
    ("kind", "value"), [("split", D(2)), ("dividend", D(2))], ids=["split", "dividend"]
)
def test_update_after_action_readjusts_history(tmp_path: Path, kind: str, value: D) -> None:
    engine, store = setup(tmp_path)
    fake = FakeYahoo(41)
    update(engine, store, fake)
    raw = [(b.day, b.close) for b in store.bars("X")]
    fake.days = 43
    setattr(fake, kind, (41, value))
    assert update(engine, store, fake) == 2  # overlap, then the full history
    bars = store.bars("X")
    assert [(b.day, b.close) for b in bars][:41] == raw
    if kind == "split":
        assert_no_jump(store)
    else:
        assert {b.close * b.adj_factor for b in bars if b.adj_factor} == {D(98), D(100)}
        assert bars[0].adj_factor == D("0.98") and bars[40].adj_factor == D("0.98")
    fake.days = 44
    assert update(engine, store, fake) == 1  # nothing changed: no further full refetch


def test_update_without_change_is_one_request(tmp_path: Path) -> None:
    engine, store = setup(tmp_path)
    fake = FakeYahoo(41)
    fake.split = (10, D(2))  # already known at the first load
    update(engine, store, fake)
    fake.days = 42
    assert update(engine, store, fake) == 1
    assert_no_jump(store)


def _v115_cache_with_jump(engine: Engine, store: MarketStore) -> FakeYahoo:
    """What v1.1.5 left behind: plain ingest of the tail after a 2:1 split."""
    fake = FakeYahoo(41)
    ingest(fake, store, engine, "X", START, day(40), datetime(2024, 2, 10, 22, tzinfo=UTC))
    fake.split, fake.days, fake._memo = (41, D(2)), 43, None
    ingest(fake, store, engine, "X", day(33), day(42), datetime(2024, 2, 12, 22, tzinfo=UTC))
    assert len(set(adjusted_closes(store))) > 1  # the jump
    fake.days = 60  # long enough ago that the split is outside the overlap
    fake._memo = None
    ingest(fake, store, engine, "X", day(35), day(59), datetime(2024, 2, 29, 22, tzinfo=UTC))
    fake.days = 61
    return fake


def test_update_heals_a_v115_cache(tmp_path: Path) -> None:
    engine, store = setup(tmp_path)
    fake = _v115_cache_with_jump(engine, store)
    before = [(b.day, b.close, b.volume, b.source_ref) for b in store.bars("X")]
    fetched = store.fetch_days("yahoo", "X")
    fake.missing = {day(3)}  # a day the provider no longer returns is rescaled
    assert update(engine, store, fake) == 2
    assert_no_jump(store)
    assert [(b.day, b.close, b.volume, b.source_ref) for b in store.bars("X")][:60] == before
    assert store.fetch_days("yahoo", "X")[day(0)] == fetched[day(0)]  # provider priority kept
    fake.days = 62
    assert update(engine, store, fake) == 1


def test_update_heals_v115_split_factors(tmp_path: Path) -> None:
    """v1.1.5 left splits out of the factor, even when everything was loaded after the split."""
    engine, store = setup(tmp_path)
    fake = FakeYahoo(41)
    fake.split = (20, D(2))
    ingest(fake, store, engine, "X", START, day(40), datetime(2024, 2, 10, 22, tzinfo=UTC))
    store.set_adj_factors("yahoo", "X", {day(i): D(1) for i in range(41)})
    fake.days = 42
    assert update(engine, store, fake) == 2
    assert_no_jump(store)
    fake.days = 43
    assert update(engine, store, fake) == 1


def test_failed_full_refetch_leaves_bars_untouched(tmp_path: Path) -> None:
    engine, store = setup(tmp_path)
    fake = FakeYahoo(41)
    update(engine, store, fake)
    before = store.bars("X")
    fake.split, fake.days, fake.fail_full = (41, D(2)), 43, True
    with pytest.raises(ProviderError) as err:
        update(engine, store, fake)
    assert err.value.key == "data.error.network"
    assert store.bars("X") == before and store.corporate_actions("X", day(42)) == []
    status = data_status(engine, store, day(42))
    assert status[0].errors[0].message_key == "data.error.network"
    fake.fail_full = False
    assert update(engine, store, fake) == 2
    assert_no_jump(store)


def test_truncated_full_refetch_is_retried(tmp_path: Path) -> None:
    engine, store = setup(tmp_path)
    fake = FakeYahoo(41)
    update(engine, store, fake)
    fake.split, fake.days = (41, D(2)), 43
    fake.missing = {day(i) for i in range(20)}
    update(engine, store, fake)
    assert store.factors_synced("yahoo", "X") == day(40)  # not moved: still to do
    fake.missing, fake.days = set(), 44
    assert update(engine, store, fake) == 2
    assert_no_jump(store)
    assert store.factors_synced("yahoo", "X") == day(43)


def test_permanently_shorter_history_stops_the_full_refetch(tmp_path: Path) -> None:
    engine, store = setup(tmp_path)
    fake = FakeYahoo(41)
    update(engine, store, fake)
    fake.split, fake.days = (41, D(2)), 43
    fake.missing = {day(i) for i in range(20)}  # the provider no longer has these days
    assert update(engine, store, fake) == 2
    fake.days = 44
    assert update(engine, store, fake) == 2  # tried once more: it could have been a hiccup
    fake.days = 45
    assert update(engine, store, fake) == 1  # same answer twice: this is all there is
    assert_no_jump(store)


def test_full_refetch_keeps_dropped_rows_in_the_quality_report(tmp_path: Path) -> None:
    engine, store = setup(tmp_path)
    fake = FakeYahoo(41)
    update(engine, store, fake)
    fake.split, fake.days, fake.broken = (41, D(2)), 43, {day(40)}
    now = datetime(2024, 2, 12, 22, tzinfo=UTC)
    fake._memo = None
    report = refresh(fake, store, engine, "X", day(33), day(42), now)
    assert [(i.key, i.day) for i in report.issues] == [
        ("data.quality.non_positive_price", day(40).isoformat())
    ]


def test_update_all_uses_the_refresh(tmp_path: Path) -> None:
    engine = make_engine(tmp_path)
    run_migrations(engine)
    store = MarketStore(tmp_path)
    fake = FakeYahoo(41)
    fake.tickers = {"DE0007164600": "X"}

    class NoFx(EcbFxProvider):
        def rates(self, base: str, quote: str, start: date, end: date) -> list[FxRate]:
            return []

    kw: dict[str, Any] = {"since": START, "only": {"DE0007164600"}}
    update_all(engine, store, fake, NoFx(), day(40), now=datetime(2024, 2, 10, tzinfo=UTC), **kw)
    assert store.bar_dates("DE0007164600")
    fake.split, fake.days, fake._memo = (41, D(2)), 43, None
    update_all(engine, store, fake, NoFx(), day(42), now=datetime(2024, 2, 12, tzinfo=UTC), **kw)
    bars = store.bars("DE0007164600")
    assert {b.close * b.adj_factor for b in bars if b.adj_factor} == {D(50)}


BARS = "date,close,adj_factor,volume\n"
ACTIONS = "date,kind,value,child_instrument,cost_share,cash_per_share,fraction_price\n"


def _read(tmp_path: Path, content: str) -> list[object]:
    f = tmp_path / "s.csv"
    f.write_text(content, encoding="utf-8")
    ref = InstrumentRef("X", "EUR")
    if content.startswith("date,kind") or content.startswith("value"):
        p = CsvProvider(ref, tmp_path / "unused.csv", f)
        return list(p.corporate_actions("X", date.min, date.max))
    return list(CsvProvider(ref, f).bars("X", date.min, date.max))


@pytest.mark.parametrize(
    ("content", "line"),
    [
        ("date,close\n2024-01-02,100,5\n", 2),
        ("date,close\n2024-01-02,1\n\n2024-01-03,100,5,\n", 4),
        ("date,close,,\n2024-01-02,100,5\n", 2),
        (BARS + "2024-01-02,100,5,0.98,1000\n", 2),
        # the surplus cell is empty, the shift shows in the next column
        (BARS + "2024-01-02,100,5,0.98,\n", 2),
        (BARS + "2024-01-02,100.00,0,98,\n", 2),
        ("date,close,volume\n2024-01-02,100,5,\n", 2),
        ("date,kind,value\n2024-01-02,dividend,0,45\n", 2),
        (ACTIONS + "2024-01-02,dividend,0,45,,,,\n", 2),
        (ACTIONS + "2024-01-02,spin_off,1,C,0,4,,\n", 2),
        (ACTIONS + "2024-01-02,stock_merger,1,N,,2,5,\n", 2),
        (ACTIONS + "2024-01-02,stock_merger,1,N,,,2,5\n", 2),
    ],
)
def test_csv_unquoted_decimal_comma_is_refused(tmp_path: Path, content: str, line: int) -> None:
    with pytest.raises(ProviderError) as ei:
        _read(tmp_path, content)
    assert ei.value.key == "data.csv.surplus_cells"
    assert f"s.csv:{line}" in str(ei.value)


@pytest.mark.parametrize(
    "content",
    [
        "date,close\n2024-01-02,100,\n",
        "date,close\n2024-01-02,100, ,\n",
        "date,close,,\n2024-01-02,100,,\n",
        "date,close,volume\n2024-01-02,100.00,1000,\n",
        "date,close,volume\n2024-01-02,100,1000\n",
        BARS + "2024-01-02,100\n",
        ACTIONS + "2024-01-02,split,2,,,,,\n",
        ACTIONS + "2024-01-02,stock_merger,1,N,,2.5,30,\n",
    ],
)
def test_csv_complete_or_empty_trailing_cells_stay_accepted(tmp_path: Path, content: str) -> None:
    assert len(_read(tmp_path, content)) == 1


def test_csv_missing_required_cell_and_quoted_comma(tmp_path: Path) -> None:
    for content, key in (
        ("date,close\n2024-01-02\n", "data.csv.bad_number"),
        ('date,close\n2024-01-02,"100,5"\n', "data.csv.bad_number"),
        ("value,date,kind\n1\n", "data.csv.bad_date"),
    ):
        with pytest.raises(ProviderError) as ei:
            _read(tmp_path, content)
        assert ei.value.key == key


def test_csv_surplus_cell_stores_nothing(tmp_path: Path) -> None:
    f = tmp_path / "b.csv"
    f.write_text("date,close\n2024-01-02,10\n2024-01-03,100,5\n", encoding="utf-8")
    engine, store = setup(tmp_path)
    p = CsvProvider(InstrumentRef("X", "EUR"), f)
    with pytest.raises(ProviderError):
        ingest(p, store, engine, "X", date(2024, 1, 1), date(2024, 1, 2), NOW)
    assert store.bars("X") == []
