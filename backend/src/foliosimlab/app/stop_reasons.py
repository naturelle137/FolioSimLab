"""Why a simulation stopped, for the job and the run history: message key, parameters and text."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Engine

from foliosimlab.data.instruments import InstrumentMaster
from foliosimlab.tax.engine import FundPriceMissing

VORAB_PRICE_MISSING = "sim.vorab_price_missing"

# The portfolio page has the same sentences (``portfolio.vorabPriceMissing``).
_TEXTS = {
    VORAB_PRICE_MISSING: {
        "de": "Die Simulation hält an: Für {name} ({instrument_id}) fehlt ein Kurs vom "
        "Jahresende {year}; ohne ihn lässt sich die Vorabpauschale nicht berechnen. Einen Kurs "
        "mit Datum vom 27. bis 31.12.{year} ergänzen (manueller Kurs oder Datenaktualisierung); "
        "der nächste Lauf setzt dann fort.",
        "en": "The simulation stops: there is no price for {name} ({instrument_id}) at the end of "
        "{year}, so the advance lump sum (Vorabpauschale) cannot be calculated. Add a price dated "
        "27 to 31 December {year} (manual price or data update); the next run then continues.",
    }
}


@dataclass(frozen=True)
class Stop:
    message_key: str
    params: dict[str, str]


def stop_reason(engine: Engine, exc: BaseException) -> Stop | None:
    """The explained stop behind ``exc``; ``None`` for any other failure."""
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
