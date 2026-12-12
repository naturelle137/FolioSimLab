"""FRED/ALFRED macro series adapter -> point-in-time observations.

Source: Federal Reserve Bank of St. Louis, ``https://api.stlouisfed.org/fred/series/observations``
(https://fred.stlouisfed.org/docs/api/fred/series_observations.html). Terms of use:
https://fred.stlouisfed.org/docs/api/terms_of_use.html and the copyright notes of each
series (https://fred.stlouisfed.org/legal/); the series modelled here are US government
statistics (BLS, Federal Reserve Board), but the data is fetched for local, non-redistributed
use only (``redistribution_allowed=False``). A free API key from the user is required.

Vintages (ALFRED): the request spans the whole real-time period
(``realtime_start=1776-07-04`` .. ``realtime_end=9999-12-31``), so FRED returns one row per
(observation date, vintage). ``observed_at`` = observation date, ``available_at`` = the
vintage's ``realtime_start``, so every revision is a separate point-in-time row. For the
oldest data the first ALFRED vintage is not the original release date; those rows are
available no earlier than ``realtime_start`` and never earlier. Missing values (``"."``) are
skipped and listed in the report, never filled.

Key handling: the key lives in ``<data_dir>/secrets/fred_api_key`` (mode 0600), outside
SQLite, backups and exports. FRED only accepts it as a query parameter, so every error
raised here carries the series id and an HTTP status but never the URL, and the key is
never logged nor returned by the API.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml

from foliosimlab.data.ports import Observation, ProviderCapabilities, ProviderError

PROVIDER_ID = "fred"
OBSERVATIONS_URL = "https://api.stlouisfed.org/fred/series/observations"
SERIES_PATH = Path(__file__).parent / "macro" / "fred.yaml"
KEY_FILE = Path("secrets") / "fred_api_key"
KEY_RE = re.compile(r"[a-z0-9]{32}")  # FRED keys: 32 lowercase alphanumerics
ALL_VINTAGES = ("1776-07-04", "9999-12-31")
PAGE = 100_000  # FRED maximum ``limit`` for observations
TIMEOUT_SECONDS = 30
ENTITY_PREFIX = "macro:fred:"


@dataclass(frozen=True)
class Series:
    id: str
    title: str
    unit: str

    @property
    def entity_id(self) -> str:
        return ENTITY_PREFIX + self.id


def read_series(path: Path = SERIES_PATH) -> list[Series]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [Series(str(s["id"]), str(s["title"]), str(s["unit"])) for s in raw["series"]]


# --- key storage (same pattern as the Telegram token) ----------------------------------------


def key_path(data_dir: Path) -> Path:
    return data_dir / KEY_FILE


def load_key(data_dir: Path) -> str | None:
    p = key_path(data_dir)
    return (p.read_text(encoding="utf-8").strip() or None) if p.is_file() else None


def save_key(data_dir: Path, key: str) -> None:
    p = key_path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(key)
    p.chmod(0o600)  # a pre-existing file keeps its old mode otherwise


def clear_key(data_dir: Path) -> None:
    key_path(data_dir).unlink(missing_ok=True)


# --- HTTP -------------------------------------------------------------------------------------

Fetch = Callable[[str], str]  # url (contains the key) -> body


def http_fetch(url: str) -> str:
    # Only the fixed https FRED endpoint above is ever requested. Errors must not echo ``url``.
    req = urllib.request.Request(url)  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:  # noqa: S310
            return str(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in (400, 401, 403):  # FRED answers 400 for an invalid key
            raise ProviderError("data.fred.bad_key", f"HTTP {exc.code}") from None
        key = "data.error.no_data" if exc.code == 404 else "data.error.network"
        raise ProviderError(key, f"HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ProviderError("data.error.network", "request failed") from None


@dataclass
class FredReport:
    """What a fetch did not deliver: nothing is silently dropped."""

    skipped: list[str] = field(default_factory=list)


def _utc(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=UTC)


class FredProvider:
    """``FundamentalProvider`` for FRED/ALFRED; entity ids are ``macro:fred:<series>``."""

    def __init__(
        self,
        api_key: str | None,
        series: list[Series] | None = None,
        fetch: Fetch = http_fetch,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._key = (api_key or "").strip()
        self._series = {s.entity_id: s for s in (series if series is not None else read_series())}
        self._fetch = fetch
        self._now = now
        self.report = FredReport()

    @property
    def available(self) -> bool:
        return bool(self._key)

    @property
    def entity_ids(self) -> list[str]:
        return sorted(self._series)

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider_id=PROVIDER_ID,
            has_delisted=False,
            has_corporate_actions=False,
            has_publication_timestamp=True,
            redistribution_allowed=False,
            licence_id="fred-terms-of-use",
            rate_limit_per_minute=120,  # FRED API documented limit
        )

    def _page(self, series: Series, start: date, end: date, offset: int) -> dict[str, Any]:
        query = urllib.parse.urlencode(
            {
                "series_id": series.id,
                "api_key": self._key,
                "file_type": "json",
                "realtime_start": ALL_VINTAGES[0],
                "realtime_end": ALL_VINTAGES[1],
                "observation_start": start.isoformat(),
                "observation_end": end.isoformat(),
                "limit": PAGE,
                "offset": offset,
            }
        )
        body = self._fetch(f"{OBSERVATIONS_URL}?{query}")
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            raise ProviderError("data.error.bad_response", series.id) from None
        if not isinstance(data, dict):
            raise ProviderError("data.error.bad_response", series.id)
        return data

    def observations(self, entity_id: str, start: date, end: date) -> list[Observation]:
        if not self._key:
            raise ProviderError("data.fred.key_missing", "fred_api_key")
        series = self._series.get(entity_id)
        if series is None:
            raise ProviderError("data.error.unknown_instrument", entity_id)
        fetched = self._now()
        out: list[Observation] = []
        offset = 0
        while True:
            data = self._page(series, start, end, offset)
            try:
                rows = data["observations"]
                count = int(data["count"])
                for row in rows:
                    obs = self._row(series, row, fetched)
                    if obs is not None:
                        out.append(obs)
            except (KeyError, TypeError, ValueError):
                raise ProviderError("data.error.bad_response", series.id) from None
            offset += len(rows)
            if not rows or offset >= count:
                break
        return out

    def _row(self, series: Series, row: dict[str, Any], fetched: datetime) -> Observation | None:
        try:
            observed = date.fromisoformat(row["date"])
            vintage = date.fromisoformat(row["realtime_start"])
            raw = str(row["value"])
        except (KeyError, ValueError):
            raise ProviderError("data.error.bad_response", series.id) from None
        if raw == ".":  # FRED's marker for a missing value
            self.report.skipped.append(f"{series.id} {observed} (vintage {vintage}): missing value")
            return None
        try:
            value = Decimal(raw)
        except InvalidOperation:
            raise ProviderError("data.error.bad_response", series.id) from None
        return Observation(
            entity_id=series.entity_id,
            field="value",
            value=value,
            unit=series.unit,
            observed_at=_utc(observed),
            available_at=_utc(vintage),
            source=PROVIDER_ID,
            source_ref=f"{series.id}|{vintage.isoformat()}",
            fetched_at=fetched,
        )


def fetch_macro(
    data_dir: Path,
    today: date,
    series_id: str | None = None,
    fetch: Fetch = http_fetch,
) -> tuple[int, FredReport]:
    """Fetch the configured FRED series (all vintages) into the observation store.

    Raises ``ProviderError("data.fred.key_missing")`` before any request when no key is set.
    Returns ``(rows appended, report)``.
    """
    from foliosimlab.data.observations import ObservationStore

    provider = FredProvider(load_key(data_dir), fetch=fetch)
    if not provider.available:
        raise ProviderError("data.fred.key_missing", "fred_api_key")
    ids = provider.entity_ids
    if series_id is not None:
        ids = [i for i in ids if i == ENTITY_PREFIX + series_id]
        if not ids:
            raise ValueError(f"series {series_id!r} is not configured")
    store = ObservationStore(data_dir)
    appended = 0
    for eid in ids:
        try:
            appended += store.append(provider.observations(eid, date(1776, 7, 4), today))
        except ProviderError as exc:
            if exc.key in ("data.fred.key_missing", "data.fred.bad_key"):
                raise
            provider.report.skipped.append(f"{eid}: {exc}")
    return appended, provider.report
