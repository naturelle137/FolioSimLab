"""Instruments added by the user and US shares through their EUR listing (#257).

All prices are synthetic. ``FakeMarket`` plays Yahoo (history and search), the ECB adapter reads
a CSV built here, so nothing touches the network.
"""

from __future__ import annotations

import time
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from foliosimlab.app import backup, user_instruments
from foliosimlab.app.cli import main
from foliosimlab.app.db import make_engine, run_migrations
from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.app.server import create_app
from foliosimlab.core.events import DividendPaid
from foliosimlab.data import listings
from foliosimlab.data.ecb import EcbFxProvider
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.data.listings import Lookup, suggest, usable_from
from foliosimlab.data.ports import Bar, ProviderError
from foliosimlab.data.service import data_status
from foliosimlab.data.store import DERIVED, AsOfStatus, MarketStore
from foliosimlab.data.universe import load_universe, read_universe
from foliosimlab.data.update import update_all, yahoo_provider
from foliosimlab.data.yahoo import YahooRow

D = Decimal
TODAY = date.today()
START = TODAY - timedelta(days=200)
DIVIDEND_DAY = TODAY - timedelta(days=100)
ISIN = "US0000000002"  # synthetic, valid check digit
MANUAL_ISIN = "DE000A000002"
RATE = D("1.25")  # USD per EUR, constant: the EUR close is exactly 80 % of the USD close


def _weekdays(start: date, end: date) -> list[date]:
    days = (start + timedelta(n) for n in range((end - start).days + 1))
    return [d for d in days if d.weekday() < 5]


def _ex_date() -> date:
    return _weekdays(DIVIDEND_DAY, TODAY)[0]


class FakeMarket:
    """EUR listing ``SYN.DE`` and home listing ``SYN`` (USD, one dividend of 2.00 USD)."""

    def __init__(self) -> None:
        self.currency = {"SYN.DE": "EUR", "SYN": "USD", "USD.DE": "USD"}
        self.closes = {"SYN.DE": D(80), "SYN": D(100), "USD.DE": D(100)}
        self.broken_until: date | None = None  # EUR closes before this are 40 times too high
        self.eur_from: date | None = None  # the EUR listing exists from this day on

    def history(self, ticker: str, start: date, end: date) -> list[YahooRow]:
        if ticker not in self.closes:
            raise ProviderError("data.error.no_data", ticker)
        rows = []
        for day in _weekdays(start, min(end, TODAY - timedelta(days=1))):
            close = self.closes[ticker]
            if self.eur_from and ticker == "SYN.DE" and day < self.eur_from:
                continue
            if self.broken_until and ticker == "SYN.DE" and day < self.broken_until:
                close *= 40
            paid = day == _ex_date()
            dividend = D(0)
            if paid:  # Yahoo's EUR line converts at today's rate: a wrong amount to ignore
                dividend = D("2.00") if ticker == "SYN" else D("9.99")
            adj = close if day >= _ex_date() else close * D("0.98")
            rows.append(
                YahooRow(
                    day, close, adj, D(10), dividend, D(0), "UTC", currency=self.currency[ticker]
                )
            )
        return rows

    def search(self, query: str) -> list[dict[str, Any]]:
        def hit(symbol: str, name: str = "Synthetic Inc.") -> dict[str, Any]:
            return {"symbol": symbol, "longname": name, "quoteType": "EQUITY", "exchDisp": "X"}

        if query == ISIN:
            return [hit("SYN"), {"symbol": "SYN=F", "quoteType": "FUTURE"}]
        return [hit("SYN"), hit("SYN.F"), hit("SYN.DE"), hit("SYN.TO")]


def _fx(rate: Decimal = RATE) -> EcbFxProvider:
    def fetch(url: str) -> str:
        lines = ["KEY,TIME_PERIOD,OBS_VALUE"]
        lines += [f"k,{d},{rate}" for d in _weekdays(date(2015, 1, 1), TODAY)]
        return "\n".join(lines) + "\n"

    return EcbFxProvider(fetch=fetch)


def _new(**over: Any) -> user_instruments.NewInstrument:
    base = user_instruments.NewInstrument(
        ISIN, "Synthetic Inc.", "equity", None, "US", "SYN.DE", "SYN"
    )
    return replace(base, **over)


def _setup(tmp_path: Path) -> tuple[Engine, MarketStore, FakeMarket, Lookup]:
    engine = make_engine(tmp_path)
    run_migrations(engine)
    market = FakeMarket()
    return engine, MarketStore(tmp_path), market, Lookup(market.history, market.search)


# -- the EUR listing with its home listing ------------------------------------


def test_prices_from_eur_listing_dividends_from_home_at_the_ecb_rate(tmp_path: Path) -> None:
    engine, store, _, lookup = _setup(tmp_path)
    added = user_instruments.add(engine, store, _new(), lookup, _fx())
    assert added.warnings == [] and added.instrument.data_from is None
    bar = store.bars(ISIN)[0]
    assert bar.close == D(80) and bar.source_ref.startswith("yahoo:SYN.DE:")
    # adj factor: the home listing's dividend ratio (0.98 before the ex-date, 1 from it on)
    assert bar.adj_factor == D("0.98")
    assert store.bars(ISIN)[-1].adj_factor == D(1)
    [dividend] = store.corporate_actions(ISIN, TODAY)
    # by hand: 2.00 USD / 1.25 USD per EUR = 1.60 EUR (not the 9.99 of the EUR line)
    assert (dividend.ex_date, dividend.value) == (_ex_date(), D("1.60"))
    assert f"2.000000USD/ecb:{_ex_date()}:1.25" in dividend.source_ref


def _rows(currency: str, closes: dict[date, str], splits: dict[date, str] | None = None,
          dividends: dict[date, str] | None = None) -> list[YahooRow]:  # fmt: skip
    return [
        YahooRow(
            d,
            D(c),
            D(c),
            None,
            D((dividends or {}).get(d, "0")),
            D((splits or {}).get(d, "0")),
            "UTC",
            currency=currency,
        )  # fmt: skip
        for d, c in closes.items()
    ]


def _provider(eur: list[YahooRow], home: list[YahooRow], **kw: Any) -> Any:
    books = {"X.DE": eur, "X": home}
    inst = replace(read_universe()[0], id="X", tickers={"yahoo": "X.DE", "yahoo_home": "X"}, **kw)
    return yahoo_provider(
        [inst], kw.pop("fx", _fx()),
        lambda t, a, b: [r for r in books[t] if a <= r.day <= b],
    )  # fmt: skip


def test_split_known_only_on_the_home_listing_restores_raw_prices() -> None:
    a, b, c = date(2020, 3, 2), date(2020, 3, 3), date(2020, 3, 4)
    later = date(2020, 5, 4)  # the split is old by then: an unlisted one is accepted
    eur = _rows("EUR", {a: "10", b: "10", c: "10", later: "10"})  # split-adjusted, unlisted
    home = _rows("USD", {a: "12.5", b: "12.5", c: "12.5", later: "12.5"}, {b: "4"}, {a: "0.5"})
    market = _provider(eur, home)
    assert [x.close for x in market.bars("X", a, later)] == [D(40), D(10), D(10), D(10)]
    dividend, split = market.corporate_actions("X", a, later)
    # 0.5 (split-adjusted) * 4 = 2.00 USD per old share, / 1.25 = 1.60 EUR
    assert (dividend.ex_date, dividend.value) == (a, D("1.60"))
    assert (split.ex_date, split.value) == (b, D(4))


def test_recent_home_split_missing_on_eur_listing_stops_the_update() -> None:
    a, b = date(2020, 3, 2), date(2020, 3, 3)
    eur = _rows("EUR", {a: "10", b: "10"})
    market = _provider(eur, _rows("USD", {a: "1", b: "1"}, {b: "2"}))
    # the split is within 30 days of the last day and after the first one
    with pytest.raises(ProviderError) as exc:
        market.bars("X", a, b)
    assert exc.value.key == "data.error.split_mismatch"


def test_missing_rate_stops_the_update_and_pence_are_pounds() -> None:
    a = date(2020, 3, 2)
    eur = _rows("EUR", {a: "10"})
    home = _rows("GBp", {a: "800"}, dividends={a: "25"})
    market = _provider(eur, home)
    [dividend] = market.corporate_actions("X", a, a)
    assert dividend.value == D("0.20") and "0.250000GBP" in dividend.source_ref  # 0.25 / 1.25
    market = _provider(eur, home)
    market._fx = EcbFxProvider(fetch=lambda u: "KEY,TIME_PERIOD,OBS_VALUE\nk,2020-01-02,1.1\n")
    with pytest.raises(ProviderError) as exc:
        market.corporate_actions("X", a, a)
    assert exc.value.key == "data.error.fx_missing"


def test_one_rate_request_serves_all_instruments_and_a_timeout_is_retried() -> None:
    a = date(2020, 3, 2)
    eur = _rows("EUR", {a: "10"})
    home = _rows("USD", {a: "12"}, dividends={a: "1"})
    market = _provider(eur, home)
    urls: list[str] = []

    def fetch(url: str) -> str:
        urls.append(url)
        if len(urls) == 1:
            raise ProviderError("data.error.network", "timed out")
        return "KEY,TIME_PERIOD,OBS_VALUE\nk,2020-03-02,1.25\n"

    market._fx, market._sleep = EcbFxProvider(fetch=fetch), lambda s: None
    for _ in range(2):
        assert [x.value for x in market.corporate_actions("X", a, a)] == [D("0.80")]
    assert len(urls) == 2  # the retry, then from memory


def test_data_from_cuts_off_the_unusable_years() -> None:
    a, b = date(2020, 3, 2), date(2020, 4, 1)
    eur = _rows("EUR", {a: "999", b: "10"})
    market = _provider(eur, _rows("USD", {a: "1", b: "1"}), data_from=b)
    assert [x.day for x in market.bars("X", a, b)] == [b]
    assert market.bars("X", a, a) == []


def test_starter_us_shares_trade_in_eur_and_keep_their_source_country() -> None:
    us = [i for i in read_universe() if i.id.startswith("US")]
    assert len(us) == 12
    for i in us:
        assert i.currency == "EUR" and i.dividend_country == "US", i.name
        assert i.tickers["yahoo"].endswith((".DE", ".VI")) and i.tickers["yahoo_home"]
        assert i.tickers["sec"] == i.tickers["yahoo_home"]  # EDGAR keeps working


# -- adding ------------------------------------------------------------------


def test_broken_old_history_of_the_eur_listing_is_cut_off(tmp_path: Path) -> None:
    engine, store, market, lookup = _setup(tmp_path)
    market.broken_until = date(2019, 6, 14)
    added = user_instruments.add(engine, store, _new(), lookup, _fx())
    assert added.instrument.data_from == date(2019, 7, 1)
    assert added.warnings == ["instrument.warning.history_cut"]
    assert store.bar_dates(ISIN)[0] == date(2019, 7, 1)
    stored = InstrumentMaster(engine).get(ISIN)
    assert stored is not None and stored.data_from == date(2019, 7, 1) and stored.user_added


def test_listing_that_disagrees_now_is_rejected() -> None:
    a = TODAY - timedelta(days=3)
    with pytest.raises(ProviderError) as exc:
        usable_from(_rows("EUR", {a: "10"}), _rows("EUR", {a: "20"}), _fx(), "EUR", TODAY)
    assert exc.value.key == "instrument.listing_mismatch"


@pytest.mark.parametrize(
    ("over", "key"),
    [
        ({"isin": "US0000000003"}, "instrument.isin_invalid"),
        ({"name": "  "}, "instrument.name_missing"),
        ({"type": "bond"}, "instrument.type_invalid"),
        ({"type": "etf"}, "instrument.fund_type_required"),
        ({"fund_tax_type": "equity_fund"}, "instrument.fund_type_not_allowed"),
        ({"dividend_country": "USA"}, "instrument.country_invalid"),
        ({"home_ticker": None}, "instrument.home_ticker_required"),
        (
            {"type": "etf", "fund_tax_type": "equity_fund", "ticker": None},
            "instrument.home_without_ticker",
        ),  # only a share can be derived
        ({"ticker": "NOPE.DE"}, "instrument.ticker_no_data"),
        ({"ticker": "USD.DE"}, "instrument.ticker_not_eur"),
        ({"home_ticker": "NOPE"}, "instrument.home_no_data"),
        ({"isin": "US0378331005"}, "instrument.exists"),  # starter universe
    ],
)
def test_rejected_input_stores_nothing(tmp_path: Path, over: dict[str, Any], key: str) -> None:
    engine, store, _, lookup = _setup(tmp_path)
    with pytest.raises(user_instruments.InstrumentError) as exc:
        user_instruments.add(engine, store, _new(**over), lookup, _fx())
    assert exc.value.key == key
    assert InstrumentMaster(engine).list() == [] and not (tmp_path / "market").exists()


def test_suggestions_list_eur_venues_xetra_first(tmp_path: Path) -> None:
    market = FakeMarket()
    found = suggest(ISIN, market.search)
    assert (found.name, found.type) == ("Synthetic Inc.", "equity")
    assert [c.ticker for c in found.listings] == ["SYN.DE", "SYN.F"]
    assert [c.ticker for c in found.home] == ["SYN"]
    assert suggest(ISIN, lambda q: []) == listings.Suggestion()


def test_re_adding_replaces_the_cache_and_is_refused_once_used(tmp_path: Path) -> None:
    engine, store, market, lookup = _setup(tmp_path)
    user_instruments.add(engine, store, _new(), lookup, _fx())
    market.closes["SYN.F"], market.currency["SYN.F"] = D(80), "EUR"
    user_instruments.add(engine, store, _new(ticker="SYN.F"), lookup, _fx())
    assert {b.source_ref.split(":")[1] for b in store.bars(ISIN)} == {"SYN.F"}
    assert list((tmp_path / "market" / "retired").rglob("*.parquet"))  # moved, not deleted
    inst = InstrumentMaster(engine).get(ISIN)
    assert inst is not None
    from foliosimlab.app.instrument_registry import ledger_instrument

    LedgerService(engine).add_instrument(ledger_instrument(inst))
    with pytest.raises(user_instruments.InstrumentError) as exc:
        user_instruments.add(engine, store, _new(), lookup, _fx())
    assert (exc.value.key, exc.value.status) == ("instrument.in_use", 409)


def test_data_update_covers_user_instruments_and_keeps_them(tmp_path: Path) -> None:
    engine, store, market, lookup = _setup(tmp_path)
    user_instruments.add(engine, store, _new(), lookup, _fx())
    user_instruments.add(
        engine, store, _new(isin=MANUAL_ISIN, ticker=None, home_ticker=None), lookup, _fx()
    )
    added = [i for i in InstrumentMaster(engine).list() if i.user_added]
    provider = yahoo_provider(added, _fx(), market.history)
    provider._sleep = lambda s: None
    progress = update_all(engine, store, provider, _fx(), TODAY, only={ISIN, MANUAL_ISIN})
    assert progress.errors == [] and progress.total == 1  # the manual one is not fetched
    assert {i.id for i in InstrumentMaster(engine).list() if i.user_added} == {ISIN, MANUAL_ISIN}


# -- manual prices ------------------------------------------------------------


def test_manual_prices_are_validated_and_marked(tmp_path: Path) -> None:
    engine, store, _, lookup = _setup(tmp_path)
    plain = _new(isin=MANUAL_ISIN, ticker=None, home_ticker=None, dividend_country="DE")
    user_instruments.add(engine, store, plain, lookup, _fx())
    day = date(2024, 3, 1)
    user_instruments.set_price(engine, store, MANUAL_ISIN, day, "101.25")
    user_instruments.set_price(engine, store, MANUAL_ISIN, day, "102.5")  # correction
    [bar] = store.bars(MANUAL_ISIN)
    assert (bar.close, bar.adj_factor, bar.provider) == (D("102.5"), None, "manual")
    for price in ("0", "-1", "abc", "NaN", "Infinity", "1.123456789", "1e12", ""):
        with pytest.raises(user_instruments.InstrumentError) as exc:
            user_instruments.set_price(engine, store, MANUAL_ISIN, day, price)
        assert exc.value.key == "instrument.price_invalid", price
    with pytest.raises(user_instruments.InstrumentError) as exc:
        user_instruments.set_price(engine, store, MANUAL_ISIN, TODAY + timedelta(2), "1")
    assert exc.value.key == "instrument.date_invalid"
    user_instruments.delete_price(engine, store, MANUAL_ISIN, day)
    assert store.bars(MANUAL_ISIN) == []
    # an instrument with market data takes no manual price
    user_instruments.add(engine, store, _new(), lookup, _fx())
    with pytest.raises(user_instruments.InstrumentError) as exc:
        user_instruments.set_price(engine, store, ISIN, day, "1")
    assert exc.value.key == "instrument.has_market_data"


def test_readding_with_a_ticker_retires_the_manual_prices(tmp_path: Path) -> None:
    engine, store, _, lookup = _setup(tmp_path)
    user_instruments.add(engine, store, _new(ticker=None, home_ticker=None), lookup, _fx())
    gap = TODAY  # the market has no bar for today: a manual one would fill it
    user_instruments.set_price(engine, store, ISIN, gap, "1")

    added = user_instruments.add(engine, store, _new(), lookup, _fx())

    assert added.warnings == ["instrument.warning.manual_retired"]
    assert store.bars(ISIN) and {b.provider for b in store.bars(ISIN)} == {"yahoo"}
    assert list((tmp_path / "market" / "retired").rglob(f"manual__{ISIN}.parquet"))


def test_manual_prices_are_in_every_backup_and_restored(tmp_path: Path) -> None:
    engine, store, _, lookup = _setup(tmp_path)
    plain = _new(isin=MANUAL_ISIN, ticker=None, home_ticker=None, dividend_country="DE")
    user_instruments.add(engine, store, plain, lookup, _fx())
    day = date(2024, 3, 1)
    user_instruments.set_price(engine, store, MANUAL_ISIN, day, "50")
    store.write_bars([Bar("CACHE", day, D(1), None, None, "yahoo", "x")], datetime.now(UTC))
    info = backup.create_backup(tmp_path)  # without the cache
    user_instruments.set_price(engine, store, MANUAL_ISIN, day, "60")
    pre = backup.restore_backup(engine, tmp_path, info.path)
    assert [b.close for b in store.bars(MANUAL_ISIN)] == [D(50)]
    assert store.bars("CACHE"), "the rest of the cache is untouched"
    assert InstrumentMaster(engine).get(MANUAL_ISIN) is not None
    assert pre is not None
    backup.restore_backup(engine, tmp_path, pre.path)
    assert [b.close for b in store.bars(MANUAL_ISIN)] == [D(60)]


# -- REST, simulation, CLI ----------------------------------------------------


def _client(tmp_path: Path, market: FakeMarket) -> TestClient:
    app = create_app(tmp_path)
    app.state.instrument_lookup = Lookup(market.history, market.search)
    app.state.provider_factory = lambda: (yahoo_provider([], _fx(), market.history), _fx())
    return TestClient(app)


def _backtest(client: TestClient, instrument: str) -> str:
    config = {
        "instruments": [instrument],
        "start_date": START.isoformat(),
        "start_capital": "10000",
        "savings_amount": "0",
        "broker_profile": "neobroker",
        "dividend_mode": "payout",
        "strategy": {"kind": "target_weights", "weights": {instrument: "0.9"}},
    }
    r = client.post(
        "/api/backtests",
        json={"name": "t", "config": config, "end_date": (TODAY - timedelta(1)).isoformat()},
    )
    assert r.status_code == 202, r.text
    job = r.json()
    for _ in range(600):
        state = client.get(f"/api/jobs/{job['job_id']}").json()
        if state["state"] != "running":
            break
        time.sleep(0.05)
    assert state["state"] == "done", state
    return str(job["portfolio_id"])


def test_added_us_share_is_simulated_in_eur_with_us_withholding(tmp_path: Path) -> None:
    market = FakeMarket()
    client = _client(tmp_path, market)
    body = {"isin": ISIN, "name": "Synthetic Inc.", "type": "equity", "dividend_country": "US",
            "ticker": "SYN.DE", "home_ticker": "SYN"}  # fmt: skip
    r = client.post("/api/instruments", json=body)
    assert r.status_code == 201, r.text
    assert r.json()["bars"] > 100 and r.json()["instrument"]["manual_prices"] is False
    status = client.get("/api/data/status").json()["instruments"]
    assert [(s["user_added"], s["manual"], s["simulatable"]) for s in status] == [
        (True, False, True)
    ]
    pid = _backtest(client, ISIN)
    ledger = LedgerService(client.app.state.engine)  # type: ignore[attr-defined]
    [dividend] = [e for e in ledger.events(pid) if isinstance(e, DividendPaid)]
    shares = ledger.state(pid).positions()[ISIN]
    gross = (shares * D("1.60")).quantize(D("0.01"))
    assert abs(dividend.gross.amount - gross) <= D("0.01")
    # US source tax of 15 % of the gross dividend, as for every US share
    assert dividend.withholding.amount == (dividend.gross.amount * D("0.15")).quantize(D("0.01"))


def test_rest_manual_instrument_holding_is_flagged(tmp_path: Path) -> None:
    client = _client(tmp_path, FakeMarket())
    body = {"isin": MANUAL_ISIN, "name": "Unlisted", "type": "equity", "dividend_country": "DE"}
    assert client.post("/api/instruments", json=body).status_code == 201
    url = f"/api/instruments/{MANUAL_ISIN}/prices"
    for n, day in enumerate(_weekdays(START, TODAY - timedelta(1))):
        r = client.post(url, json={"day": day.isoformat(), "price": str(100 + n % 3)})
        assert r.status_code == 204, r.text
    assert client.post(url, json={"day": START.isoformat(), "price": "x"}).status_code == 422
    assert client.get(url).json()[0]["price"] in {"100", "101", "102"}
    pid = _backtest(client, MANUAL_ISIN)
    [holding] = client.get(f"/api/portfolios/{pid}/holdings").json()
    assert holding["price_manual"] is True and holding["value"] is not None
    assert holding["name"] == "Unlisted"
    assert holding["price_date"] is not None
    assert holding["day_change"] is not None
    assert client.delete(f"{url}/{_weekdays(START, TODAY)[0]}").status_code == 204
    assert client.get("/api/instruments").json()[0]["manual_prices"] is True


def test_rest_suggest_and_errors(tmp_path: Path) -> None:
    client = _client(tmp_path, FakeMarket())
    r = client.get("/api/instruments/suggest", params={"isin": ISIN.lower()})
    assert r.json()["listings"][0]["ticker"] == "SYN.DE"
    bad = client.get("/api/instruments/suggest", params={"isin": "nope"})
    assert (bad.status_code, bad.json()["detail"]) == (422, "instrument.isin_invalid")
    r = client.post(
        "/api/instruments", json={"isin": "US0378331005", "name": "A", "type": "equity"}
    )
    assert (r.status_code, r.json()["detail"]) == (409, "instrument.exists")


def test_cli_adds_an_instrument_and_prices(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("FOLIOSIMLAB_DATA_DIR", str(tmp_path))
    add = ["instruments", "add", "--isin", MANUAL_ISIN, "--name", "Unlisted", "--type", "equity"]
    assert main(add) == 0
    assert main(["instruments", "price", MANUAL_ISIN, "2024-03-01", "12.5"]) == 0
    assert [b.close for b in MarketStore(tmp_path).bars(MANUAL_ISIN)] == [D("12.5")]
    assert main(["instruments", "price", MANUAL_ISIN, "2024-03-01", "--delete"]) == 0
    assert main(["instruments", "price", MANUAL_ISIN, "2024-03-01"]) == 1
    assert main(["instruments", "list"]) == 0
    assert f"{MANUAL_ISIN}\tUnlisted\tequity\tmanual" in capsys.readouterr().out
    assert main(["instruments", "add", "--isin", "X", "--name", "a", "--type", "equity"]) == 1


# -- upgrading a data directory that holds the USD listing --------------------


def test_usd_data_is_retired_and_old_portfolios_stay_as_they_were(tmp_path: Path) -> None:
    client = _client(tmp_path, FakeMarket())
    engine: Engine = client.app.state.engine  # type: ignore[attr-defined]
    store = MarketStore(tmp_path)
    master = InstrumentMaster(engine)
    new = {i.id: i for i in read_universe()}["US0378331005"]
    sap = {i.id: i for i in read_universe()}["DE0007164600"]
    master.upsert(replace(new, currency="USD", tickers={"yahoo": "AAPL"}))  # as before #257
    master.upsert(sap)
    now = datetime.now(UTC)
    days = _weekdays(START, START + timedelta(20))
    for iid, ticker in ((new.id, "AAPL"), (sap.id, "SAP.DE")):
        store.write_bars(
            [Bar(iid, d, D(100), D(1), None, "yahoo", f"yahoo:{ticker}:{d}") for d in days], now
        )
    # a portfolio created before #193 could name a USD instrument: recreate one
    from foliosimlab.app.instrument_registry import ledger_instrument, register
    from foliosimlab.core.instruments import Instrument
    from foliosimlab.core.instruments import InstrumentType as Kind
    from foliosimlab.sim.config import SimConfig
    from foliosimlab.sim.engine import Simulator
    from foliosimlab.tax.fees import EXAMPLE_PROFILES

    register(
        LedgerService(engine), Instrument(new.id, Kind.STOCK, "USD", new.isin, None, None, "US")
    )
    register(LedgerService(engine), ledger_instrument(sap))
    sim = Simulator(LedgerService(engine), store, engine)
    fees = next(iter(EXAMPLE_PROFILES.values()))
    cfg = SimConfig(
        instruments=(sap.id, new.id), start_date=days[0], start_capital=D(10000),
        fee_profile=fees,
        strategy={"kind": "target_weights", "weights": {sap.id: "0.5", new.id: "0.5"}},
    )  # fmt: skip
    old = "old"
    sim.create(old, "old", cfg)
    sim.advance(old, days[4])
    before = LedgerService(engine).events(old)

    load_universe(engine, store=store)

    assert store.bars(new.id) == [] and store.bars(sap.id), "only the changed listing moves"
    assert list((tmp_path / "market" / "retired").rglob(f"*{new.id}.parquet"))
    assert LedgerService(engine).get_instrument(new.id).currency == "EUR"
    assert sim.legacy_currencies(old) == {new.id: "USD"}
    store.write_bars(
        [Bar(new.id, d, D(80), D(1), None, "yahoo", f"yahoo:APC.DE:{d}") for d in days], now
    )
    sim.advance(old, days[-1])
    events = LedgerService(engine).events(old)
    assert events[: len(before)] == before
    assert new.id not in LedgerService(engine).state(old).positions()
    detail = client.get(f"/api/portfolios/{old}").json()
    assert [(n["instrument_id"], n["currency"]) for n in detail["not_simulatable"]] == [
        (new.id, "USD")  # the currency this portfolio treats it in, not the new listing's
    ]
    # a savings plan on the legacy share would only be rejected: refused on save, with a reason
    url = f"/api/portfolios/{old}/savings-plans"
    plan = {"instrument_id": new.id, "amount": "100", "day": 1, "start": "2000-01"}
    r = client.post(url, json={"reason": "r", "plans": [plan]})
    assert (r.status_code, r.json()["detail"]) == (
        422,
        f"sim.savings_plan_legacy_currency:{new.id}",
    )
    assert client.get(url).json()["versions"] == []
    ok = client.post(url, json={"reason": "r", "plans": [{**plan, "instrument_id": sap.id}]})
    assert ok.status_code == 201, ok.text
    sim.advance(old, days[-1])  # the plan instruments keep the legacy override
    assert new.id not in LedgerService(engine).state(old).positions()
    # a new portfolio buys the EUR listing
    fresh = "new"
    sim.create(fresh, "new", cfg)
    sim.advance(fresh, days[-1])
    assert LedgerService(engine).state(fresh).positions()[new.id] > 0
    load_universe(engine, store=store)  # running it again changes nothing
    assert store.bars(new.id) and sim.legacy_currencies(fresh) == {}


def test_own_instruments_are_taken_over_as_opening_positions(tmp_path: Path) -> None:
    client = _client(tmp_path, FakeMarket())
    us = {"isin": ISIN, "name": "Synthetic Inc.", "type": "equity", "dividend_country": "US",
          "ticker": "SYN.DE", "home_ticker": "SYN"}  # fmt: skip
    own = {"isin": MANUAL_ISIN, "name": "Unlisted", "type": "equity", "dividend_country": "DE"}
    for body in (us, own):
        assert client.post("/api/instruments", json=body).status_code == 201
    for day in _weekdays(START, TODAY - timedelta(1)):
        url = f"/api/instruments/{MANUAL_ISIN}/prices"
        assert client.post(url, json={"day": day.isoformat(), "price": "50"}).status_code == 204
    config = {
        "start_date": _weekdays(START, TODAY)[0].isoformat(),
        "start_capital": "0",
        "opening_positions": [
            {"isin": isin, "quantity": "10", "avg_cost": "40"} for isin in (ISIN, MANUAL_ISIN)
        ],
    }
    r = client.post("/api/portfolios", json={"name": "Depot", "config": config})
    assert r.status_code == 201, r.text
    pid = r.json()["portfolio_id"]
    end = (TODAY - timedelta(1)).isoformat()
    job = client.post(f"/api/portfolios/{pid}/advance", json={"to": end}).json()
    for _ in range(600):
        job = client.get(f"/api/jobs/{job['job_id']}").json()
        if job["state"] != "running":
            break
        time.sleep(0.05)
    assert job["state"] == "done", job
    held = {h["instrument_id"]: h for h in client.get(f"/api/portfolios/{pid}/holdings").json()}
    # by hand: 800 (10 x 80 EUR); a real depot's dividend is expected, not reinvested (#401):
    # 10 x 1.60 EUR gross, 15 % US withholding = 2.40. The manual one: 10 x 50 EUR.
    assert D(held[ISIN]["value"]) == D("800.00") and held[ISIN]["price_manual"] is False
    (due,) = client.get(f"/api/portfolios/{pid}").json()["expected_dividends"]
    assert (due["gross"], due["withholding"]) == ("16.00", "2.40")
    assert D(held[MANUAL_ISIN]["value"]) == D(500) and held[MANUAL_ISIN]["price_manual"] is True


# -- no EUR listing: closes derived from the home listing and ECB rates (#343) ---


def _fx_without(*missing: date, rate: Decimal = RATE) -> EcbFxProvider:
    def fetch(url: str) -> str:
        lines = ["KEY,TIME_PERIOD,OBS_VALUE"]
        lines += [f"k,{d},{rate}" for d in _weekdays(date(2015, 1, 1), TODAY) if d not in missing]
        return "\n".join(lines) + "\n"

    return EcbFxProvider(fetch=fetch)


def _home_only(**over: Any) -> user_instruments.NewInstrument:
    return _new(ticker=None, **over)


def test_home_listing_alone_gives_derived_closes_dividends_and_a_flag(tmp_path: Path) -> None:
    engine, store, _, lookup = _setup(tmp_path)
    added = user_instruments.add(engine, store, _home_only(), lookup, _fx())
    assert added.warnings == ["instrument.warning.derived_prices"]
    assert "yahoo" not in added.instrument.tickers and added.instrument.currency == "EUR"
    assert store.bars(ISIN, "yahoo") == []  # nothing is passed off as a EUR quote
    bars = store.bars(ISIN, DERIVED)
    assert len(bars) == added.bars > 100
    # by hand: 100 USD / 1.25 USD per EUR = 80 EUR; the rate of that day is in the reference
    assert bars[0].close == D(80)
    assert (
        bars[0].source_ref == f"{DERIVED}:SYN:{bars[0].day}:100.00000000USD/ecb:{bars[0].day}:1.25"
    )
    assert bars[0].adj_factor == D("0.98") and bars[-1].adj_factor == D(1)
    [dividend] = store.corporate_actions(ISIN, TODAY)
    assert (dividend.provider, dividend.value) == (DERIVED, D("1.60"))  # 2.00 USD / 1.25
    [status] = [s for s in data_status(engine, store, TODAY) if s.instrument_id == ISIN]
    assert status.derived and status.derived_days == len(bars) and not status.manual
    assert status.simulatable and status.state in {"ok", "stale"}
    inst = InstrumentMaster(engine).get(ISIN)
    assert inst is not None and not user_instruments.accepts_manual_prices(store, inst)


def test_derived_close_is_rounded_half_even_to_four_places() -> None:
    a = date(2020, 3, 2)
    home = _rows("USD", {a: "100.37"})
    market = _provider([], home)
    market.tickers.clear()  # no EUR ticker
    market._fx = EcbFxProvider(fetch=lambda u: "KEY,TIME_PERIOD,OBS_VALUE\nk,2020-03-02,1.0837\n")
    [bar] = market.bars("X", a, a)
    # by hand: 100.37 / 1.0837 = 92.61789 (...) -> 92.6179
    assert bar.close == D("92.6179") and bar.provider == DERIVED
    pence = _provider([], _rows("GBp", {a: "800"}))
    pence.tickers.clear()
    pence._fx = EcbFxProvider(fetch=lambda u: "KEY,TIME_PERIOD,OBS_VALUE\nk,2020-03-02,0.8\n")
    [bar] = pence.bars("X", a, a)
    assert bar.close == D(10)  # 800 pence = 8 GBP / 0.8 GBP per EUR


def test_day_without_its_own_ecb_rate_has_no_price_and_is_never_interpolated(
    tmp_path: Path,
) -> None:
    engine, store, market, lookup = _setup(tmp_path)
    days = _weekdays(START, TODAY - timedelta(days=1))
    hole = days[len(days) // 2]
    fx = _fx_without(hole)
    user_instruments.add(engine, store, _home_only(), lookup, fx)
    assert hole not in store.bar_dates(ISIN)
    assert days[len(days) // 2 - 1] in store.bar_dates(ISIN)
    assert days[len(days) // 2 + 1] in store.bar_dates(ISIN)
    # the day shows the earlier close as stale, with the bar date of the earlier day
    seen = store.price_as_of(ISIN, hole)
    assert seen.status is AsOfStatus.STALE and seen.bar_date == days[len(days) // 2 - 1]
    # the ECB publishes the rate later: the next update fills exactly that day
    provider = yahoo_provider(
        [i for i in InstrumentMaster(engine).list() if i.user_added], _fx(), market.history
    )
    update_all(engine, store, provider, _fx(), TODAY, only={ISIN})
    assert hole in store.bar_dates(ISIN)
    assert store.price_as_of(ISIN, hole).status is AsOfStatus.OK


def test_home_listing_in_euro_or_without_rates_is_refused(tmp_path: Path) -> None:
    engine, store, market, lookup = _setup(tmp_path)
    market.currency["SYN"] = "EUR"
    with pytest.raises(user_instruments.InstrumentError) as exc:
        user_instruments.add(engine, store, _home_only(), lookup, _fx())
    assert exc.value.key == "instrument.home_is_eur"
    market.currency["SYN"] = "USD"
    broken = EcbFxProvider(
        fetch=lambda u: (_ for _ in ()).throw(ProviderError("data.error.no_data", u))
    )
    with pytest.raises(user_instruments.InstrumentError) as exc:
        user_instruments.add(engine, store, _home_only(), lookup, broken)
    assert exc.value.key == "instrument.home_no_data"
    assert InstrumentMaster(engine).list() == [] and not (tmp_path / "market").exists()


def test_split_of_the_home_listing_restores_raw_derived_prices() -> None:
    a, b, c = date(2020, 3, 2), date(2020, 3, 3), date(2020, 3, 4)
    home = _rows("USD", {a: "25", b: "100", c: "100"}, {b: "4"})  # split-adjusted history
    market = _provider([], home)
    market.tickers.clear()
    market._fx = EcbFxProvider(
        fetch=lambda u: (
            "KEY,TIME_PERIOD,OBS_VALUE\nk,2020-03-02,1.25\nk,2020-03-03,1.25\nk,2020-03-04,1.25\n"
        )
    )
    bars = market.bars("X", a, c)
    # by hand: 25 USD * 4 (split of the next day) / 1.25 = 80 EUR; later days 100 / 1.25 = 80
    assert [x.close for x in bars] == [D(80), D(80), D(80)]
    [split] = [x for x in market.corporate_actions("X", a, c) if x.value == D(4)]
    assert (split.ex_date, split.provider) == (b, DERIVED)


def test_switch_to_the_real_listing_keeps_history_and_bookings(tmp_path: Path) -> None:
    engine, store, market, lookup = _setup(tmp_path)
    user_instruments.add(engine, store, _home_only(), lookup, _fx())
    derived = store.bars(ISIN, DERIVED)
    inst = InstrumentMaster(engine).get(ISIN)
    assert inst is not None
    from foliosimlab.app.instrument_registry import ledger_instrument

    LedgerService(engine).add_instrument(ledger_instrument(inst))  # now in use by a depot
    first_real = _weekdays(START, TODAY)[60]
    market.eur_from, market.closes["SYN.DE"] = first_real, D("79.5")
    added = user_instruments.add(engine, store, _new(), lookup, _fx())  # EUR listing appears
    assert added.instrument.tickers == {"yahoo": "SYN.DE", "yahoo_home": "SYN"}
    assert store.bars(ISIN, DERIVED) == derived  # the derived history is untouched
    real = store.bars(ISIN, "yahoo")
    assert real[0].day == first_real and real[0].close == D("79.5")
    before, after = _weekdays(START, TODAY)[59], first_real
    assert store.price_as_of(ISIN, before).provider == DERIVED
    assert store.price_as_of(ISIN, before).close == D(80)
    assert store.price_as_of(ISIN, after).provider == "yahoo"
    assert store.price_as_of(ISIN, after).close == D("79.5")
    # one dividend on that ex-date, whichever listing delivered it
    day = _ex_date()
    assert len([a for a in store.corporate_actions(ISIN, TODAY) if a.ex_date == day]) == 2
    # later updates continue the real listing
    provider = yahoo_provider(
        [i for i in InstrumentMaster(engine).list() if i.user_added], _fx(), market.history
    )
    update_all(engine, store, provider, _fx(), TODAY, only={ISIN})
    assert store.bars(ISIN, DERIVED) == derived
    # a share in use may not otherwise change, e.g. another EUR ticker
    market.closes["SYN.F"], market.currency["SYN.F"] = D(80), "EUR"
    with pytest.raises(user_instruments.InstrumentError) as exc:
        user_instruments.add(engine, store, _new(ticker="SYN.F"), lookup, _fx())
    assert exc.value.key == "instrument.in_use"


def test_other_home_ticker_never_continues_derived_closes(tmp_path: Path) -> None:
    engine, store, market, lookup = _setup(tmp_path)
    user_instruments.add(engine, store, _home_only(), lookup, _fx())
    market.closes["SYN2"], market.currency["SYN2"] = D(50), "USD"
    user_instruments.add(engine, store, _home_only(home_ticker="SYN2"), lookup, _fx())
    assert {b.close for b in store.bars(ISIN, DERIVED)} == {D(40)}
    assert list((tmp_path / "market" / "retired").rglob(f"{DERIVED}__*.parquet"))


def test_simulation_with_derived_prices_flags_holding_journal_and_status(tmp_path: Path) -> None:
    market = FakeMarket()
    client = _client(tmp_path, market)
    body = {"isin": ISIN, "name": "Synthetic Inc.", "type": "equity", "dividend_country": "US",
            "home_ticker": "SYN"}  # fmt: skip
    r = client.post("/api/instruments", json=body)
    assert r.status_code == 201, r.text
    assert r.json()["instrument"]["ticker"] is None and r.json()["bars"] > 100
    assert r.json()["warnings"] == ["instrument.warning.derived_prices"]
    assert r.json()["instrument"]["manual_prices"] is False
    [status] = client.get("/api/data/status").json()["instruments"]
    assert (status["derived"], status["manual"], status["simulatable"]) == (True, False, True)
    assert status["derived_days"] == status["bar_count"]
    pid = _backtest(client, ISIN)
    [holding] = client.get(f"/api/portfolios/{pid}/holdings").json()
    assert holding["price_derived"] is True and holding["price_manual"] is False
    journal = client.get(f"/api/portfolios/{pid}/journal").json()
    buys = [e for e in journal if e["type"] == "Buy"]
    assert buys and all(e["payload"]["price_derived"] is True for e in buys)
    assert all("price_derived" not in e["payload"] for e in journal if e["type"] == "Deposit")
    assert all(
        e["payload"]["price"] == "80.0000" or D(e["payload"]["price"]) == D(80) for e in buys
    )
    # the manual price endpoints stay closed for derived instruments
    url = f"/api/instruments/{ISIN}/prices"
    assert client.post(url, json={"day": START.isoformat(), "price": "1"}).status_code == 409
