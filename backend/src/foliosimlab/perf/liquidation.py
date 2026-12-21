"""Fees and taxes of selling positions now, tried out on a fork of the tax engine."""

from decimal import Decimal

from foliosimlab.core.events import Fee, Sell, TaxPaid, TaxRefund
from foliosimlab.core.money import Money, round_cents
from foliosimlab.sim.config import SimConfig
from foliosimlab.tax.engine import TaxEngine


def liquidate(
    tax: TaxEngine, cfg: SimConfig, sales: list[Sell]
) -> tuple[Decimal, Decimal, list[str]]:
    """Fees, taxes (Kapitalertragsteuer, Soli, church tax) and tax notice codes of ``sales``.

    ``tax`` stays unchanged. As ``Simulator._sell``: the fee follows its sale and reduces the
    taxable gain (§ 20 Abs. 4 Satz 1 EStG). Raises ``TaxNotModelled`` / ``ValueError`` for a
    sale that cannot be taxed without guessing.
    """
    trial = tax.fork()
    fees = Decimal(0)
    taxes = Decimal(0)
    for sale in sales:
        fee = cfg.fees().fee(round_cents(sale.quantity * sale.price))
        fees += fee
        booked_tax = trial.process(sale)
        if fee > 0:
            booked_tax += trial.process(
                Fee(
                    portfolio_id=sale.portfolio_id,
                    event_time=sale.event_time,
                    amount=Money(fee, sale.currency),
                    instrument_id=sale.instrument_id,
                )
            )
        for event in booked_tax:
            if isinstance(event, TaxPaid):
                taxes += event.amount.amount
            elif isinstance(event, TaxRefund):
                taxes -= event.amount.amount
    return fees, taxes, sorted({f.code for f in trial.flags})


def sell_all(tax: TaxEngine, cfg: SimConfig, sales: list[Sell]) -> tuple[Decimal, list[str]]:
    """Fees plus taxes of selling ``sales`` now, and the tax notices; ``tax`` stays unchanged."""
    fees, taxes, codes = liquidate(tax, cfg, sales)
    return fees + taxes, codes
