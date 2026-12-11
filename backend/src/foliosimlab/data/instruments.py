"""Instrument master in SQLite (ISIN, per-provider tickers, currency, type, fund tax type)."""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import Engine, text

from foliosimlab.data.ports import FundTaxType, InstrumentType


@dataclass(frozen=True)
class Instrument:
    id: str
    name: str
    currency: str
    type: InstrumentType
    isin: str | None = None
    fund_tax_type: FundTaxType | None = None
    tickers: dict[str, str] = field(default_factory=dict)  # provider -> ticker
    dividend_country: str | None = None  # ISO 3166 alpha-2 source country of dividends


class InstrumentMaster:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def upsert(self, inst: Instrument) -> None:
        if inst.fund_tax_type is not None and inst.type not in (
            InstrumentType.ETF,
            InstrumentType.FUND,
        ):
            raise ValueError("fund_tax_type only applies to ETF/fund instruments")
        with self.engine.begin() as c:
            c.execute(
                text(
                    "insert into instruments (id, isin, name, currency, type, fund_tax_type, "
                    "dividend_country) values (:id, :isin, :name, :cur, :type, :ftt, :dc) "
                    "on conflict(id) do update set isin=:isin, name=:name, currency=:cur, "
                    "type=:type, fund_tax_type=:ftt, dividend_country=:dc"
                ),
                {
                    "id": inst.id,
                    "isin": inst.isin,
                    "name": inst.name,
                    "cur": inst.currency,
                    "type": inst.type.value,
                    "ftt": inst.fund_tax_type.value if inst.fund_tax_type else None,
                    "dc": inst.dividend_country,
                },
            )
            c.execute(text("delete from instrument_tickers where instrument_id=:i"), {"i": inst.id})
            for provider, ticker in inst.tickers.items():
                c.execute(
                    text("insert into instrument_tickers values (:i, :p, :t)"),
                    {"i": inst.id, "p": provider, "t": ticker},
                )

    def list(self) -> list[Instrument]:
        with self.engine.connect() as c:
            tickers: dict[str, dict[str, str]] = {}
            for i, p, t in c.execute(
                text("select instrument_id, provider, ticker from instrument_tickers")
            ):
                tickers.setdefault(i, {})[p] = t
            rows = c.execute(
                text(
                    "select id, isin, name, currency, type, fund_tax_type, dividend_country "
                    "from instruments order by id"
                )
            )
            return [
                Instrument(
                    id=r[0],
                    isin=r[1],
                    name=r[2],
                    currency=r[3],
                    type=InstrumentType(r[4]),
                    fund_tax_type=FundTaxType(r[5]) if r[5] else None,
                    dividend_country=r[6],
                    tickers=tickers.get(r[0], {}),
                )
                for r in rows
            ]

    def get(self, instrument_id: str) -> Instrument | None:
        return next((i for i in self.list() if i.id == instrument_id), None)
