"""Starter universe: identifiers only (ISIN, provider tickers, currency, fund tax type)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

import yaml
from sqlalchemy import Engine, text

from foliosimlab.core.instruments import simulatable
from foliosimlab.data.instruments import Instrument, InstrumentMaster
from foliosimlab.data.ports import FundTaxType, InstrumentType
from foliosimlab.data.store import MarketStore

STARTER_PATH = Path(__file__).parent / "universe" / "starter.yaml"


def isin_is_valid(isin: str) -> bool:
    """ISO 6166 check digit (Luhn over the letter-expanded digits)."""
    if len(isin) != 12 or not isin.isalnum() or not isin[-1].isdigit():
        return False
    digits = "".join(str(int(ch, 36)) for ch in isin.upper())
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 1:
            n = n * 2 - 9 if n > 4 else n * 2
        total += n
    return total % 10 == 0


def read_universe(path: Path = STARTER_PATH) -> list[Instrument]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    out = []
    for r in raw["instruments"]:
        isin = r.get("isin")
        if isin is not None and not isin_is_valid(isin):
            raise ValueError(f"invalid ISIN check digit: {isin}")
        ftt = r.get("fund_tax_type")
        out.append(
            Instrument(
                id=r["id"],
                name=r["name"],
                currency=r["currency"],
                type=InstrumentType(r["type"]),
                isin=isin,
                fund_tax_type=FundTaxType(ftt) if ftt else None,
                dividend_country=r.get("dividend_country"),
                tickers=dict(r.get("tickers", {})),
                data_from=date.fromisoformat(str(r["data_from"])) if "data_from" in r else None,
            )
        )
    return out


@dataclass(frozen=True)
class FundIndex:
    name: str
    broad: bool  # diversified enough that the fund is no concentrated position


@lru_cache(maxsize=4)
def _fund_indices(path: Path) -> dict[str, FundIndex]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    indices = {k: FundIndex(k, bool(v["broad"])) for k, v in raw.get("indices", {}).items()}
    out: dict[str, FundIndex] = {}
    for r in raw["instruments"]:
        if "index" in r:
            for key in (r["id"], r.get("isin")):
                if key:
                    out[key] = indices[r["index"]]
    return out


def fund_index(key: str | None, path: Path = STARTER_PATH) -> FundIndex | None:
    """Index of the fund with this instrument id or ISIN; ``None``: not known."""
    return _fund_indices(path).get(key) if key else None


def adopt_listing(
    engine: Engine, store: MarketStore, old: Instrument | None, new: Instrument
) -> None:
    """Make the stored data fit the listing of ``new`` before it replaces ``old``.

    Cached prices of another currency or ticker are moved aside, never mixed. If a foreign
    instrument now trades in EUR, portfolios created before keep treating it as foreign
    (``legacy_currencies`` in their config), so that they continue and replay unchanged, while
    new portfolios can buy it.
    """
    if old is not None and old.currency != new.currency:
        store.retire(new.id)
    elif (ticker := new.tickers.get("yahoo")) and store.foreign_listing(new.id, ticker):
        store.retire(new.id, ["yahoo"])
    if old is None or simulatable(old.currency) or not simulatable(new.currency):
        return
    with engine.begin() as c:
        for pid, config in c.execute(text("select portfolio_id, config from sim_portfolio")).all():
            cfg = json.loads(config)
            if new.id in cfg.get("instruments", []):
                cfg.setdefault("legacy_currencies", {}).setdefault(new.id, old.currency)
                c.execute(
                    text("update sim_portfolio set config=:c where portfolio_id=:p"),
                    {"c": json.dumps(cfg), "p": pid},
                )
        c.execute(
            text("update instrument set currency=:cur where id=:i"),
            {"cur": new.currency, "i": new.id},
        )


def load_universe(
    engine: Engine, path: Path = STARTER_PATH, store: MarketStore | None = None
) -> list[Instrument]:
    """Upsert the universe into the instrument master and return it. With a ``store`` the
    cached data follows changed listings (:func:`adopt_listing`)."""
    master = InstrumentMaster(engine)
    instruments = read_universe(path)
    known = {i.id: i for i in master.list()}
    for inst in instruments:
        if store is not None:
            adopt_listing(engine, store, known.get(inst.id), inst)
        master.upsert(inst)
    return instruments
