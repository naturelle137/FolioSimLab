"""Why a simulation stopped, for the job and the run history: message key, parameters and text."""

from __future__ import annotations

import json
from dataclasses import dataclass

from sqlalchemy import Engine, text

from foliosimlab.core.ledger import LedgerError
from foliosimlab.core.money import round_cents
from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.sim.config import SimConfig
from foliosimlab.tax.engine import FundPriceMissing

VORAB_PRICE_MISSING = "sim.vorab_price_missing"
AMOUNT_NOT_CENT_EXACT = "sim.amount_not_cent_exact"

# The portfolio page has the same reasons (``portfolio.vorabPriceMissing``,
# ``portfolio.amountNotCentExact``).
_TEXTS = {
    VORAB_PRICE_MISSING: {
        "de": "Die Simulation hält an: Für {name} ({instrument_id}) fehlt ein Kurs vom "
        "Jahresende {year}; ohne ihn lässt sich die Vorabpauschale nicht berechnen. Einen Kurs "
        "mit Datum vom 27. bis 31.12.{year} ergänzen (manueller Kurs oder Datenaktualisierung); "
        "der nächste Lauf setzt dann fort.",
        "en": "The simulation stops: there is no price for {name} ({instrument_id}) at the end of "
        "{year}, so the advance lump sum (Vorabpauschale) cannot be calculated. Add a price dated "
        "27 to 31 December {year} (manual price or data update); the next run then continues.",
    },
    AMOUNT_NOT_CENT_EXACT: {
        "de": "Die Simulation hält an: Ein Betrag dieses Depots (Startkapital, Sparrate oder "
        "Entnahme) hat Bruchteile eines Cents. Bitte ein neues Depot mit höchstens zwei "
        "Nachkommastellen anlegen.",
        "en": "The simulation stops: an amount of this portfolio (start capital, savings amount "
        "or withdrawal) has fractions of a cent. Create a new portfolio with at most two decimal "
        "places.",
    },
}


@dataclass(frozen=True)
class Stop:
    message_key: str
    params: dict[str, str]


def _has_fraction_of_a_cent(engine: Engine, portfolio_id: str) -> bool:
    """Whether the creation config holds such an amount (accepted up to v1.2.5, #317)."""
    with engine.connect() as c:
        row = c.execute(
            text("SELECT config FROM sim_portfolio WHERE portfolio_id=:p"), {"p": portfolio_id}
        ).one()
    cfg = SimConfig.from_dict(json.loads(row[0]))
    amounts = [cfg.start_capital, cfg.savings_amount]
    if cfg.withdrawal is not None:
        amounts.append(cfg.withdrawal.amount)
    return any(a != round_cents(a) for a in amounts)


def stop_reason(engine: Engine, portfolio_id: str, exc: BaseException) -> Stop | None:
    """The explained stop behind ``exc``; ``None`` for any other failure."""
    if isinstance(exc, LedgerError) and str(exc).startswith("amount not cent-exact:"):
        if _has_fraction_of_a_cent(engine, portfolio_id):
            return Stop(AMOUNT_NOT_CENT_EXACT, {})
        return None
    if not isinstance(exc, FundPriceMissing):
        return None
    instrument = InstrumentMaster(engine).get(exc.instrument_id)
    params = {
        "instrument_id": exc.instrument_id,
        "name": instrument.name if instrument else exc.instrument_id,
        "year": str(exc.year),
    }
    return Stop(VORAB_PRICE_MISSING, params)


def stop_text(message_key: str, params: dict[str, str], lang: str) -> str:
    return _TEXTS[message_key][lang].format(**params)
