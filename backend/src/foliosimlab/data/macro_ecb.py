"""ECB macro series as point-in-time observations (``FundamentalProvider`` adapter).

Source: ECB Data Portal (SDMX CSV), series configured in ``data/macro/ecb.yaml``.
Attribution (ECB reuse policy): "Source: European Central Bank".

Timing rule: ``observed_at`` is the period end (00:00 UTC of its last day). The API
gives no publication time, so ``available_at`` is the midnight UTC following
``period_end + lag_days`` (a conservative per-series lag, never earlier than the true
release). A value that differs from what the store already holds is a revision; its
``available_at`` is never earlier than ``fetched_at`` because it was not known before.
"""

from __future__ import annotations

import calendar
import csv
import io
import urllib.parse
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

import yaml

from foliosimlab.data.ecb import Fetch, http_fetch
from foliosimlab.data.observations import ObservationStore
from foliosimlab.data.ports import Observation, ProviderCapabilities, ProviderError

PROVIDER_ID = "ecb-macro"
BASE_URL = "https://data-api.ecb.europa.eu/service/data"
ATTRIBUTION = "Source: European Central Bank"
ENTITY_PREFIX = "macro:ecb:"
FIELD = "value"
SERIES_PATH = Path(__file__).parent / "macro" / "ecb.yaml"


@dataclass(frozen=True)
class MacroSeries:
    key: str
    name: str
    flow: str
    series: str
    unit: str
    frequency: str
    lag_days: int
    start: date

    @property
    def entity_id(self) -> str:
        return ENTITY_PREFIX + self.key


def load_series(path: Path = SERIES_PATH) -> list[MacroSeries]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    out = []
    for e in raw["series"]:
        lag = int(e["lag_days"])
        if lag < 0:
            raise ValueError(f"{e['key']}: lag_days must be >= 0")
        out.append(
            MacroSeries(
                e["key"],
                e["name"],
                e["flow"],
                e["series"],
                e["unit"],
                e["frequency"],
                lag,
                date.fromisoformat(str(e["start"])),
            )
        )
    return out


def period_end(period: str) -> date:
    """Last day of an SDMX ``YYYY-MM`` or ``YYYY-MM-DD`` period."""
    parts = period.split("-")
    if len(parts) == 3:
        return date.fromisoformat(period)
    if len(parts) == 2:
        y, m = int(parts[0]), int(parts[1])
        return date(y, m, calendar.monthrange(y, m)[1])
    raise ValueError(period)


def _midnight(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=UTC)


def availability(end: date, lag_days: int) -> datetime:
    """Conservative ``available_at``: midnight after ``end + lag_days``."""
    return _midnight(end + timedelta(days=lag_days + 1))


class EcbMacroProvider:
    def __init__(
        self,
        fetch: Fetch = http_fetch,
        series: list[MacroSeries] | None = None,
        now: datetime | None = None,
    ) -> None:
        self._fetch = fetch
        self._series = {s.entity_id: s for s in (series if series is not None else load_series())}
        self._now = now

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider_id=PROVIDER_ID,
            has_delisted=False,
            has_corporate_actions=False,
            has_publication_timestamp=False,
            redistribution_allowed=True,
            licence_id="ecb-reuse-with-attribution",
            rate_limit_per_minute=None,
        )

    def series(self) -> list[MacroSeries]:
        return list(self._series.values())

    def observations(self, entity_id: str, start: date, end: date) -> list[Observation]:
        spec = self._series.get(entity_id)
        if spec is None:
            raise ProviderError("data.error.unknown_instrument", entity_id)
        query = urllib.parse.urlencode(
            {"startPeriod": start.isoformat(), "endPeriod": end.isoformat(), "format": "csvdata"}
        )
        url = f"{BASE_URL}/{spec.flow}/{spec.series}?{query}"
        body = self._fetch(url)
        fetched = self._now or datetime.now(UTC)
        out = []
        for row in csv.DictReader(io.StringIO(body)):
            raw = row.get("OBS_VALUE", "")
            if raw == "":  # missing observation: skipped, never filled
                continue
            try:
                value = Decimal(raw)
                ends = period_end(row["TIME_PERIOD"])
            except (InvalidOperation, ValueError, KeyError) as exc:
                raise ProviderError("data.error.bad_response", f"{url}: {row}") from exc
            if not value.is_finite():
                raise ProviderError("data.error.bad_response", f"{url}: non-finite {raw}")
            out.append(
                Observation(
                    entity_id=entity_id,
                    field=FIELD,
                    value=value,
                    unit=spec.unit,
                    observed_at=_midnight(ends),
                    available_at=availability(ends, spec.lag_days),
                    source=PROVIDER_ID,
                    source_ref=url,
                    fetched_at=fetched,
                )
            )
        if not out:
            raise ProviderError("data.error.no_data", url)
        return sorted(out, key=lambda o: o.observed_at)


def new_or_revised(store: ObservationStore, fetched: list[Observation]) -> list[Observation]:
    """Drop rows the store already holds; a changed value becomes a revision row."""
    out = []
    known: dict[str, dict[datetime, Decimal | str]] = {}
    for o in fetched:
        known_for = known.setdefault(o.entity_id, store.latest_values(o.entity_id, o.field))
        if o.observed_at not in known_for:
            out.append(o)
        elif known_for[o.observed_at] != o.value:
            # Revision: not knowable before we fetched it.
            out.append(
                Observation(
                    **{
                        **o.__dict__,
                        "available_at": max(o.available_at, o.fetched_at),
                    }
                )
            )
    return out


@dataclass(frozen=True)
class MacroUpdateResult:
    appended: dict[str, int]
    errors: dict[str, ProviderError]


def update_macro(
    store: ObservationStore, provider: EcbMacroProvider, end: date
) -> MacroUpdateResult:
    """Fetch every configured series; each series is appended atomically or not at all."""
    appended: dict[str, int] = {}
    errors: dict[str, ProviderError] = {}
    for spec in provider.series():
        try:
            fetched = provider.observations(spec.entity_id, spec.start, end)
        except ProviderError as exc:
            errors[spec.entity_id] = exc
            continue
        appended[spec.entity_id] = store.append(new_or_revised(store, fetched))
    return MacroUpdateResult(appended, errors)
