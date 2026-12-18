"""Turn instrument master entries into the ledger's instruments.

The ledger keeps its own instrument table. It is filled when a portfolio names an instrument and
when a corporate action hands out shares of one.
"""

from sqlalchemy.exc import IntegrityError

from foliosimlab.app.ledger_service import LedgerService
from foliosimlab.core.instruments import FundType, Instrument, InstrumentType
from foliosimlab.core.ledger import LedgerError
from foliosimlab.data import instruments as master
from foliosimlab.data.ports import FundTaxType
from foliosimlab.data.ports import InstrumentType as DataType

# Master types the engine can hold; all others are not modelled.
TYPES = {DataType.EQUITY: InstrumentType.STOCK, DataType.ETF: InstrumentType.ETF,
         DataType.FUND: InstrumentType.ETF}  # fmt: skip
_FUNDS = {
    FundTaxType.EQUITY_FUND: FundType.EQUITY,
    FundTaxType.MIXED_FUND: FundType.MIXED,
    FundTaxType.REAL_ESTATE_FUND: FundType.REAL_ESTATE,
    FundTaxType.FOREIGN_REAL_ESTATE_FUND: FundType.REAL_ESTATE_FOREIGN,
    FundTaxType.OTHER_FUND: FundType.OTHER,
}


def ledger_instrument(m: master.Instrument) -> Instrument:
    """The ledger form of ``m``; its type must be in ``TYPES``."""
    return Instrument(
        m.id,
        TYPES[m.type],
        m.currency,
        m.isin,
        None,
        _FUNDS[m.fund_tax_type] if m.fund_tax_type else None,
        m.dividend_country,
    )


def register(ledger: LedgerService, instrument: Instrument) -> None:
    """Add ``instrument`` to the ledger unless it is there already (the stored one wins)."""
    try:
        ledger.get_instrument(instrument.id)
    except LedgerError:
        try:
            ledger.add_instrument(instrument)
        except IntegrityError:  # another simulation job registered it in between
            ledger.get_instrument(instrument.id)
