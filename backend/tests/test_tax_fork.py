"""``TaxEngine.fork`` isolates a hypothetical sale as a deep copy would (#279)."""

from copy import deepcopy
from datetime import UTC, date, datetime
from decimal import Decimal as D
from typing import Any

from foliosimlab.core.events import Buy, DividendPaid, Fee, LedgerEvent, Sell
from foliosimlab.core.instruments import FundType, Instrument, InstrumentType
from foliosimlab.core.money import Money
from foliosimlab.tax.engine import FundYear, TaxEngine


def state(engine: TaxEngine) -> dict[str, Any]:
    """Every attribute, so that a new one that ``fork`` misses is noticed."""
    return {k: v for k, v in vars(engine).items() if k != "fund_prices"}


def eur(amount: str) -> Money:
    return Money(D(amount), "EUR")


def test_processing_a_fork_leaves_the_original_unchanged() -> None:
    at = datetime(2023, 3, 1, tzinfo=UTC)
    next_year = datetime(2024, 3, 1, tzinfo=UTC)
    instruments = {"E": Instrument("E", InstrumentType.ETF, "EUR", fund_type=FundType.EQUITY)}
    engine = TaxEngine(
        "p", instruments, fund_prices=lambda iid, year: FundYear(D(10), D(30), date(year, 1, 2))
    )
    history: list[LedgerEvent] = [
        Buy(portfolio_id="p", event_time=at, sequence=1, instrument_id="E",
            quantity=D(100000), price=D(10), currency="EUR"),
        DividendPaid(portfolio_id="p", event_time=at, sequence=2, instrument_id="E",
                     gross=eur("100"), withholding=eur("0"), net=eur("100")),
    ]  # fmt: skip
    for e in history:
        engine.process(e)
    before = deepcopy(state(engine))
    reference, fork = deepcopy(engine), engine.fork()
    # The sale in the next year settles the Vorabpauschale first, then sells and books the fee.
    later: list[LedgerEvent] = [
        Sell(portfolio_id="p", event_time=next_year, instrument_id="E", quantity=D(100000),
             price=D(30), currency="EUR"),
        Fee(portfolio_id="p", event_time=next_year, amount=eur("25"), instrument_id="E"),
    ]  # fmt: skip
    assert fork.run(later) == reference.run(later)
    assert fork.summary() == reference.summary() and fork.summaries == reference.summaries
    assert state(engine) == before
    assert engine.start_day(date(2024, 1, 2))  # the original still owes the Vorabpauschale
