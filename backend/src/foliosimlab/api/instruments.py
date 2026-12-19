"""``/api/instruments``: the user's own instruments and manual prices (#257)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from foliosimlab.app import user_instruments as service
from foliosimlab.data.instruments import Instrument, InstrumentMaster
from foliosimlab.data.listings import suggest
from foliosimlab.data.ports import ProviderError
from foliosimlab.data.store import MANUAL, MarketStore
from foliosimlab.data.universe import isin_is_valid

router = APIRouter()


class InstrumentIn(BaseModel):
    isin: str = Field(max_length=20)
    name: str = Field(max_length=120)
    type: str
    fund_tax_type: str | None = None
    dividend_country: str | None = None
    ticker: str | None = Field(None, max_length=30)
    home_ticker: str | None = Field(None, max_length=30)


class InstrumentOut(BaseModel):
    instrument_id: str
    name: str
    type: str
    currency: str
    fund_tax_type: str | None
    dividend_country: str | None
    ticker: str | None
    home_ticker: str | None
    user_added: bool
    data_from: date | None
    manual_prices: bool  # prices can be typed in


class AddedOut(BaseModel):
    instrument: InstrumentOut
    bars: int
    warnings: list[str]


class CandidateOut(BaseModel):
    ticker: str
    name: str
    exchange: str


class SuggestionOut(BaseModel):
    name: str | None
    type: str | None
    listings: list[CandidateOut]
    home: list[CandidateOut]


class PriceIn(BaseModel):
    day: date
    price: str = Field(max_length=40)  # a decimal string, never a float


class PriceOut(BaseModel):
    day: date
    price: str


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except service.InstrumentError as exc:
        raise HTTPException(exc.status, exc.key) from exc
    except ProviderError as exc:
        raise HTTPException(502, exc.key) from exc


def _out(store: MarketStore, i: Instrument) -> InstrumentOut:
    return InstrumentOut(
        instrument_id=i.id,
        name=i.name,
        type=i.type.value,
        currency=i.currency,
        fund_tax_type=i.fund_tax_type.value if i.fund_tax_type else None,
        dividend_country=i.dividend_country,
        ticker=i.tickers.get("yahoo"),
        home_ticker=i.tickers.get("yahoo_home"),
        user_added=i.user_added,
        data_from=i.data_from,
        manual_prices=service.accepts_manual_prices(store, i),
    )


@router.get("/api/instruments")
def list_instruments(request: Request) -> list[InstrumentOut]:
    """The user's own instruments."""
    store = MarketStore(request.app.state.data_dir)
    master = InstrumentMaster(request.app.state.engine)
    return [_out(store, i) for i in master.list() if i.user_added]


@router.get("/api/instruments/suggest")
def suggest_listings(request: Request, isin: str) -> SuggestionOut:
    isin = isin.strip().upper()
    if not isin_is_valid(isin):
        raise HTTPException(422, "instrument.isin_invalid")
    with _errors():
        found = suggest(isin, request.app.state.instrument_lookup.search)
    return SuggestionOut.model_validate(asdict(found))


@router.post("/api/instruments", status_code=201)
def add_instrument(request: Request, body: InstrumentIn) -> AddedOut:
    state = request.app.state
    store = MarketStore(state.data_dir)
    with _errors():
        _, fx = state.provider_factory()
        added = service.add(
            state.engine,
            store,
            service.NewInstrument(**body.model_dump()),
            state.instrument_lookup,
            fx,
        )
    return AddedOut(
        instrument=_out(store, added.instrument), bars=added.bars, warnings=added.warnings
    )


@router.get("/api/instruments/{instrument_id}/prices")
def get_prices(request: Request, instrument_id: str) -> list[PriceOut]:
    """Manual prices, newest first."""
    bars = MarketStore(request.app.state.data_dir).bars(instrument_id, MANUAL)
    return [PriceOut(day=b.day, price=f"{b.close.normalize():f}") for b in reversed(bars)]


@router.post("/api/instruments/{instrument_id}/prices", status_code=204)
def set_price(request: Request, instrument_id: str, body: PriceIn) -> None:
    state = request.app.state
    with _errors():
        service.set_price(
            state.engine, MarketStore(state.data_dir), instrument_id, body.day, body.price
        )


@router.delete("/api/instruments/{instrument_id}/prices/{day}", status_code=204)
def delete_price(request: Request, instrument_id: str, day: date) -> None:
    state = request.app.state
    with _errors():
        service.delete_price(state.engine, MarketStore(state.data_dir), instrument_id, day)
