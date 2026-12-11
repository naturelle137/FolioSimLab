"""Starter universe: identifiers only (ISIN, provider tickers, currency, fund tax type)."""

from __future__ import annotations

from pathlib import Path

import yaml
from sqlalchemy import Engine

from foliosimlab.data.instruments import Instrument, InstrumentMaster
from foliosimlab.data.ports import FundTaxType, InstrumentType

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
            )
        )
    return out


def load_universe(engine: Engine, path: Path = STARTER_PATH) -> list[Instrument]:
    """Upsert the universe into the instrument master and return it."""
    master = InstrumentMaster(engine)
    instruments = read_universe(path)
    for inst in instruments:
        master.upsert(inst)
    return instruments
