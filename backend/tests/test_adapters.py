"""Yahoo/ECB adapters, universe and update flow. Offline: backends are injected fakes."""

import time
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from foliosimlab.app.db import make_engine, run_migrations
from foliosimlab.app.server import create_app
from foliosimlab.data.ecb import ATTRIBUTION, EcbFxProvider
from foliosimlab.data.ports import (
    CorporateActionKind,
    FxProvider,
    MarketDataProvider,
    ProviderError,
)
from foliosimlab.data.service import data_status, fx_status
from foliosimlab.data.store import MarketStore
from foliosimlab.data.universe import isin_is_valid, load_universe, read_universe
from foliosimlab.data.update import update_all
from foliosimlab.data.yahoo import YahooProvider, YahooRow

D = Decimal
NOW = datetime(2024, 3, 1, 8, 0, tzinfo=UTC)
FIX = Path(__file__).parent / "fixtures"


def row(day: int, close: str, adj: str, div: str = "0", split: str = "0") -> YahooRow:
    return YahooRow(date(2024, 1, day), D(close), D(adj), D(1000), D(div), D(split))


# Hand-computed: 2-for-1 split on 2024-01-04. Yahoo shows split-adjusted closes
# (50.00 before the split = 100.00 raw). A 0.25 dividend on 01-03 is quoted split-adjusted
# (0.25 -> raw 0.50). Adj Close of 01-03: 49.00 (split-adjusted, dividend-adjusted).
ROWS = [
    row(2, "50.0", "49.5"),
    row(3, "51.0", "50.5", div="0.25"),
    row(4, "52.0", "52.0", split="2"),
    row(5, "53.0", "53.0"),
]


def yahoo(history, **kw) -> YahooProvider:  # type: ignore[no-untyped-def]
    return YahooProvider({"X": "X.DE"}, {"X": "EUR"}, history=history, sleep=lambda s: None, **kw)


def test_yahoo_unadjusts_splits_and_reports_actions() -> None:
    p = yahoo(lambda t, s, e: ROWS)
    assert isinstance(p, MarketDataProvider)
    assert p.capabilities().redistribution_allowed is False
    bars = p.bars("X", date(2024, 1, 1), date(2024, 1, 31))
    # raw = split-adjusted close * later split ratio; later days unchanged
    assert [b.close for b in bars] == [D("100.0000"), D("102.0000"), D("52.0000"), D("53.0000")]
    # adj_factor = Yahoo's (split- and dividend-adjusted) Adj Close / raw close = 49.5 / 100
    assert bars[0].adj_factor == D("0.49500000")
    assert bars[2].adj_factor == D("1.00000000")
    assert bars[0].volume == D(500) and bars[3].volume == D(1000)  # split-adjusted volume reversed
    assert bars[0].provider == "yahoo" and bars[0].source_ref == "yahoo:X.DE:2024-01-02"
    acts = p.corporate_actions("X", date(2024, 1, 1), date(2024, 1, 31))
    assert [(a.ex_date.day, a.kind, a.value) for a in acts] == [
        (3, CorporateActionKind.DIVIDEND, D("0.500000")),
        (4, CorporateActionKind.SPLIT, D("2.00000000")),
    ]


def test_yahoo_shares_one_request_for_bars_and_actions() -> None:
    calls: list[str] = []

    def history(t: str, s: date, e: date) -> list[YahooRow]:
        calls.append(t)
        return ROWS

    p = yahoo(history)
    p.bars("X", date(2024, 1, 1), date(2024, 1, 31))
    p.corporate_actions("X", date(2024, 1, 1), date(2024, 1, 31))
    assert calls == ["X.DE"]


def test_yahoo_retries_with_backoff_then_succeeds() -> None:
    attempts: list[int] = []
    sleeps: list[float] = []

    def history(t: str, s: date, e: date) -> list[YahooRow]:
        attempts.append(1)
        if len(attempts) < 3:
            raise ProviderError("data.error.rate_limited")
        return ROWS

    p = YahooProvider(
        {"X": "X.DE"}, history=history, backoff_seconds=2.0, sleep=sleeps.append, clock=lambda: 0.0
    )
    assert len(p.bars("X", date(2024, 1, 1), date(2024, 1, 31))) == 4
    # backoff 2s after failure 1, 4s after failure 2; between requests the 30/min rate limit
    # (2s) applies, and the frozen clock makes it wait in full: backoff, wait, backoff, wait.
    assert sleeps == [2.0, 2.0, 4.0, 2.0]


def test_yahoo_gives_up_and_does_not_retry_no_data() -> None:
    n = []

    def network(t: str, s: date, e: date) -> list[YahooRow]:
        n.append(1)
        raise ProviderError("data.error.network", "offline")

    with pytest.raises(ProviderError) as exc:
        yahoo(network, max_attempts=3).bars("X", date(2024, 1, 1), date(2024, 1, 2))
    assert exc.value.key == "data.error.network" and len(n) == 3

    n.clear()

    def no_data(t: str, s: date, e: date) -> list[YahooRow]:
        n.append(1)
        return []

    with pytest.raises(ProviderError) as exc2:
        yahoo(no_data).bars("X", date(2024, 1, 1), date(2024, 1, 2))
    assert exc2.value.key == "data.error.no_data" and len(n) == 1
    with pytest.raises(ProviderError) as exc3:
        yahoo(no_data).bars("nope", date(2024, 1, 1), date(2024, 1, 2))
    assert exc3.value.key == "data.error.unknown_instrument"


def ecb_fetch(url: str) -> str:
    assert "D.USD.EUR.SP00.A" in url and "format=csvdata" in url
    return (FIX / "ecb_usd.csv").read_text()


def test_ecb_parses_reference_rates_with_source() -> None:
    p = EcbFxProvider(fetch=ecb_fetch)
    assert isinstance(p, FxProvider)
    rates = p.rates("EUR", "USD", date(2024, 1, 2), date(2024, 1, 5))
    # 2024-01-04 has an empty OBS_VALUE in the fixture and is skipped, not invented
    assert [(r.day.day, r.rate) for r in rates] == [
        (2, D("1.0956")),
        (3, D("1.0919")),
        (5, D("1.0921")),
    ]
    assert rates[0].provider == "ecb" and rates[0].source_ref.startswith("https://data-api.ecb")
    assert "European Central Bank" in ATTRIBUTION


def test_ecb_rejects_unmodelled_pairs_and_empty_responses() -> None:
    p = EcbFxProvider(fetch=lambda u: "KEY,TIME_PERIOD,OBS_VALUE\n")
    with pytest.raises(ProviderError) as exc:
        p.rates("USD", "EUR", date(2024, 1, 1), date(2024, 1, 2))
    assert exc.value.key == "data.error.fx_pair_not_modelled"
    with pytest.raises(ProviderError) as exc2:
        p.rates("EUR", "USD", date(2024, 1, 1), date(2024, 1, 2))
    assert exc2.value.key == "data.error.no_data"
    bad = EcbFxProvider(fetch=lambda u: "KEY,TIME_PERIOD,OBS_VALUE\nk,2024-01-02,abc\n")
    with pytest.raises(ProviderError) as exc3:
        bad.rates("EUR", "USD", date(2024, 1, 1), date(2024, 1, 2))
    assert exc3.value.key == "data.error.bad_response"


def test_starter_universe_is_well_formed() -> None:
    inst = read_universe()
    assert 38 <= len(inst) <= 45
    assert len({i.id for i in inst}) == len(inst) == len({i.isin for i in inst})
    assert all(i.isin and isin_is_valid(i.isin) and "yahoo" in i.tickers for i in inst)
    etfs = [i for i in inst if i.type.value == "etf"]
    assert len(etfs) == 10 and all(i.fund_tax_type for i in etfs)
    assert {i.currency for i in inst} == {"EUR", "USD", "CHF"}


def test_isin_check_digit() -> None:
    assert isin_is_valid("US0378331005")  # Apple
    assert not isin_is_valid("US0378331006")
    assert not isin_is_valid("US037833100")


class FakeYahoo(YahooProvider):
    def __init__(self, fail: set[str] = frozenset()) -> None:  # type: ignore[assignment]
        tickers = {i.id: i.tickers["yahoo"] for i in read_universe()}
        super().__init__(
            tickers, history=self.fake, sleep=lambda s: None, rate_limit_per_minute=10**6
        )
        self.fail = fail
        self.starts: list[date] = []

    def fake(self, ticker: str, start: date, end: date) -> list[YahooRow]:
        if ticker in self.fail:
            raise ProviderError("data.error.no_data", ticker)
        self.starts.append(start)
        return ROWS


def test_update_loads_universe_and_reports_partial_failures(tmp_path: Path) -> None:
    engine = make_engine(tmp_path)
    run_migrations(engine)
    store = MarketStore(tmp_path)
    market = FakeYahoo(fail={"SAP.DE"})
    fx = EcbFxProvider(fetch=lambda u: (FIX / "ecb_usd.csv").read_text() if "USD" in u else "")
    prog = update_all(engine, store, market, fx, date(2024, 1, 10), now=NOW)
    n = len(read_universe())
    assert prog.state == "done" and prog.done == prog.total == n + 2  # USD, CHF
    assert sorted(e.subject for e in prog.errors) == ["DE0007164600", "EUR/CHF"]
    rows = {r.instrument_id: r for r in data_status(engine, store, date(2024, 1, 10))}
    assert rows["DE0007164600"].state == "no_data" and rows["DE0007164600"].errors
    assert rows["US0378331005"].state == "ok" and rows["US0378331005"].last_bar == date(2024, 1, 5)
    fxs = {f.quote: f for f in fx_status(store, ["USD", "CHF"], date(2024, 1, 10))}
    assert fxs["USD"].state == "ok" and fxs["CHF"].state == "no_data"
    # second run is incremental: refetch only the tail (last bar 01-05 minus 7 days overlap)
    market.starts.clear()
    update_all(engine, store, market, fx, date(2024, 1, 10), now=NOW)
    assert set(market.starts) == {date(2023, 12, 29)}
    assert len(load_universe(engine)) == n  # idempotent


def test_update_api_runs_in_background_with_progress(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    app.state.provider_factory = lambda: (
        FakeYahoo(),
        EcbFxProvider(fetch=lambda u: (FIX / "ecb_usd.csv").read_text() if "USD" in u else ""),
    )
    client = TestClient(app)
    assert client.get("/api/data/update").json()["state"] == "idle"
    r = client.post("/api/data/update")
    assert r.status_code == 202
    app.state.update_thread.join(timeout=60)
    deadline = time.time() + 10
    while time.time() < deadline and client.get("/api/data/update").json()["state"] != "done":
        time.sleep(0.05)
    body = client.get("/api/data/update").json()
    n = len(read_universe())
    assert body["state"] == "done" and body["done"] == body["total"] == n + 2
    assert [e["subject"] for e in body["errors"]] == ["EUR/CHF"]  # fixture has USD only
    status = client.get("/api/data/status", params={"as_of": "2024-01-10"}).json()
    assert len(status["instruments"]) == n and "European Central Bank" in status["fx_attribution"]
    assert {f["quote"]: f["state"] for f in status["fx"]} == {"CHF": "no_data", "USD": "ok"}


def test_update_api_rejects_concurrent_runs(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    app.state.update_progress.state = "running"
    r = TestClient(app).post("/api/data/update")
    assert r.status_code == 409 and r.json()["detail"] == "data.update.already_running"


@pytest.mark.live
def test_live_smoke_yahoo_and_ecb() -> None:
    """Opt-in (``pytest -m live``): real network, one ticker and one currency."""
    from foliosimlab.data.yahoo import yfinance_history

    end = date.today()
    start = date(end.year, end.month, 1) if end.day > 10 else date(end.year - 1, 12, 1)
    assert yfinance_history("SAP.DE", start, end)
    assert EcbFxProvider().rates("EUR", "USD", start, end)
