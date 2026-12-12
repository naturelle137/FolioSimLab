"""SEC EDGAR fundamentals adapter (XBRL company facts) -> point-in-time observations.

Sources (public-domain US government data, https://www.sec.gov/privacy.htm#dissemination):
``https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json`` and
``https://www.sec.gov/files/company_tickers.json``. SEC fair-access policy
(https://www.sec.gov/os/webmaster-faq#developers) requires a declared User-Agent with
contact details and at most 10 requests per second; both are enforced here. The
User-Agent comes from the user (setting ``sec_user_agent``); there is no default.

Mapping: ``observed_at`` = period end, ``available_at`` = filing date (``filed``),
``source_ref`` = ``<accession>|<form>``. Each filing that reports a (concept, period) is
a revision; a 10-K/A or 10-Q/A is simply a later filing, nothing is overwritten.
Repeats of an unchanged value in later filings (prior-year comparatives) are dropped,
except amendments, which are always kept. Flow concepts are modelled for annual
(~1 year) and quarterly (~3 months) periods only: field ``<name>`` is annual,
``<name>_quarterly`` quarterly; year-to-date periods are reported as not modelled.
Raw responses are cached under ``<data_dir>/cache/edgar``.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, text

from foliosimlab.data.ports import Observation, ProviderCapabilities, ProviderError

PROVIDER_ID = "sec_edgar"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
MAX_REQUESTS_PER_SECOND = 10
CACHE_TTL = timedelta(hours=24)
TIMEOUT_SECONDS = 30
USER_AGENT_SETTING = "sec_user_agent"


@dataclass(frozen=True)
class Concept:
    field: str
    tags: tuple[str, ...]  # us-gaap tags in priority order
    unit: str  # unit key in companyfacts
    flow: bool  # True: duration (needs ``start``), False: instant


CONCEPTS: tuple[Concept, ...] = (
    Concept(
        "revenue",
        (
            "Revenues",
            "RevenueFromContractWithCustomerExcludingAssessedTax",
            "SalesRevenueNet",
        ),
        "USD",
        True,
    ),
    Concept("net_income", ("NetIncomeLoss",), "USD", True),
    Concept("total_assets", ("Assets",), "USD", False),
    Concept("total_liabilities", ("Liabilities",), "USD", False),
    Concept(
        "stockholders_equity",
        (
            "StockholdersEquity",
            "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
        ),
        "USD",
        False,
    ),
    Concept(
        "operating_cash_flow",
        ("NetCashProvidedByUsedInOperatingActivities",),
        "USD",
        True,
    ),
    Concept("shares_outstanding", ("EntityCommonStockSharesOutstanding",), "shares", False),
    Concept("eps_diluted", ("EarningsPerShareDiluted",), "USD/shares", True),
)
# shares outstanding lives in the ``dei`` taxonomy, the rest in ``us-gaap``
_TAXONOMY = {"shares_outstanding": "dei"}


class RateLimiter:
    """Blocks so that at most ``per_second`` calls start in any sliding one-second window."""

    def __init__(
        self,
        per_second: int = MAX_REQUESTS_PER_SECOND,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._per_second, self._clock, self._sleep = per_second, clock, sleep
        self._starts: list[float] = []
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = self._clock()
            self._starts = [t for t in self._starts if now - t < 1.0]
            if len(self._starts) >= self._per_second:
                self._sleep(1.0 - (now - self._starts[0]))
                now = self._clock()
                self._starts = [t for t in self._starts if now - t < 1.0]
            self._starts.append(now)


Fetch = Callable[[str, str], str]  # (url, user_agent) -> body


def http_fetch(url: str, user_agent: str) -> str:
    # Only the fixed https SEC endpoints above are ever requested.
    req = urllib.request.Request(url, headers={"User-Agent": user_agent})  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:  # noqa: S310
            return str(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        key = "data.error.no_data" if exc.code == 404 else "data.error.network"
        raise ProviderError(key, f"HTTP {exc.code} {url}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError("data.error.network", f"{url}: {exc}") from exc


@dataclass
class EdgarReport:
    """What a fetch did not deliver: nothing is silently dropped."""

    skipped: list[str] = field(default_factory=list)


def _utc(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=UTC)


class EdgarFundamentalProvider:
    def __init__(
        self,
        cache_dir: Path,
        user_agent: str | None,
        tickers: Mapping[str, str],
        fetch: Fetch = http_fetch,
        limiter: RateLimiter | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """``tickers`` maps entity id (instrument id) to the SEC ticker symbol."""
        self._cache = cache_dir
        self._ua = (user_agent or "").strip()
        self._tickers = dict(tickers)
        self._fetch = fetch
        self._limiter = limiter or RateLimiter()
        self._now = now
        self.report = EdgarReport()

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider_id=PROVIDER_ID,
            has_delisted=True,
            has_corporate_actions=False,
            has_publication_timestamp=True,
            redistribution_allowed=True,
            licence_id="us-gov-public-domain",
            rate_limit_per_minute=MAX_REQUESTS_PER_SECOND * 60,
        )

    def _get_json(self, url: str, name: str) -> Any:
        if not self._ua:
            raise ProviderError("data.edgar.user_agent_missing", USER_AGENT_SETTING)
        path = self._cache / name
        fresh = path.is_file() and (
            self._now() - datetime.fromtimestamp(path.stat().st_mtime, UTC) < CACHE_TTL
        )
        if fresh:
            body = path.read_text(encoding="utf-8")
        else:
            self._limiter.wait()
            body = self._fetch(url, self._ua)
            self._cache.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8")
        try:
            return json.loads(body)
        except json.JSONDecodeError as exc:
            path.unlink(missing_ok=True)  # do not keep a corrupt cache entry
            raise ProviderError("data.error.bad_response", url) from exc

    def cik_for_ticker(self, ticker: str) -> int:
        raw = self._get_json(TICKERS_URL, "company_tickers.json")
        try:
            for row in raw.values():
                if str(row["ticker"]).upper() == ticker.upper():
                    return int(row["cik_str"])
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise ProviderError("data.error.bad_response", TICKERS_URL) from exc
        raise ProviderError("data.edgar.unknown_ticker", ticker)

    def observations(self, entity_id: str, start: date, end: date) -> list[Observation]:
        ticker = self._tickers.get(entity_id)
        if ticker is None:
            raise ProviderError("data.error.unknown_instrument", entity_id)
        cik = self.cik_for_ticker(ticker)
        url = FACTS_URL.format(cik=cik)
        facts = self._get_json(url, f"companyfacts_CIK{cik:010d}.json")
        fetched = self._now()
        try:
            return self._map(entity_id, facts, start, end, fetched)
        except (AttributeError, KeyError, TypeError) as exc:
            raise ProviderError("data.error.bad_response", url) from exc

    def _skip(self, entity_id: str, what: str) -> None:
        self.report.skipped.append(f"{entity_id}: {what}")

    def _map(
        self, entity_id: str, facts: Mapping[str, Any], start: date, end: date, fetched: datetime
    ) -> list[Observation]:
        out: list[Observation] = []
        for c in CONCEPTS:
            by_tag = facts.get("facts", {}).get(_TAXONOMY.get(c.field, "us-gaap"), {})
            seen: set[tuple[str, date, date]] = set()  # (field, end, filed) from a higher tag
            rows: list[Observation] = []
            found = False
            for tag in c.tags:
                units = by_tag.get(tag, {}).get("units", {})
                if not units:
                    continue
                found = True
                if c.unit not in units:
                    self._skip(entity_id, f"{tag}: unit {sorted(units)} not modelled")
                    continue
                for f in units[c.unit]:
                    obs = self._fact(entity_id, c, tag, f, seen, fetched)
                    if obs is not None:
                        rows.append(obs)
            if not found:
                self._skip(entity_id, f"{c.field}: no data for {', '.join(c.tags)}")
            out.extend(self._dedupe(rows))
        return [o for o in out if start <= o.observed_at.date() <= end]

    def _fact(
        self,
        entity_id: str,
        c: Concept,
        tag: str,
        f: Mapping[str, Any],
        seen: set[tuple[str, date, date]],
        fetched: datetime,
    ) -> Observation | None:
        try:
            end_d = date.fromisoformat(f["end"])
            filed = date.fromisoformat(f["filed"])
            value = Decimal(str(f["val"]))
            ref = f"{f['accn']}|{f['form']}"
        except (KeyError, ValueError, InvalidOperation) as exc:
            self._skip(entity_id, f"{tag}: malformed fact {f!r}")
            raise ProviderError("data.error.bad_response", f"{tag}: {f!r}") from exc
        name = c.field
        if c.flow:
            try:
                days = (end_d - date.fromisoformat(f["start"])).days
            except (KeyError, ValueError):
                self._skip(entity_id, f"{tag} {end_d}: flow fact without start")
                return None
            if 350 <= days <= 380:
                pass
            elif 80 <= days <= 100:
                name += "_quarterly"
            else:
                self._skip(entity_id, f"{tag} {end_d}: {days}-day period not modelled")
                return None
        key = (name, end_d, filed)
        if key in seen:  # lower-priority tag for a period a preferred tag already covers
            return None
        seen.add(key)
        return Observation(
            entity_id=entity_id,
            field=name,
            value=value,
            unit=c.unit,
            observed_at=_utc(end_d),
            available_at=_utc(filed),
            source=PROVIDER_ID,
            source_ref=ref,
            fetched_at=fetched,
        )

    @staticmethod
    def _dedupe(rows: list[Observation]) -> list[Observation]:
        """Drop later filings that merely repeat an unchanged value (not amendments)."""
        last: dict[tuple[str, datetime], Decimal] = {}
        out = []
        for o in sorted(rows, key=lambda o: (o.field, o.observed_at, o.available_at, o.source_ref)):
            k = (o.field, o.observed_at)
            amendment = o.source_ref.endswith("/A")
            if not amendment and last.get(k) == o.value:
                continue
            last[k] = o.value  # type: ignore[assignment]
            out.append(o)
        return out


def fetch_fundamentals(
    engine: Engine,
    data_dir: Path,
    today: date,
    instrument_id: str | None = None,
    user_agent: str | None = None,
    fetch: Fetch = http_fetch,
) -> tuple[int, EdgarReport]:
    """Fetch EDGAR fundamentals for universe instruments with an ``sec`` ticker into the store.

    ``user_agent`` (if given) is saved as the user setting first. Returns
    ``(rows appended, report)``.
    """
    from foliosimlab.data.instruments import InstrumentMaster
    from foliosimlab.data.observations import ObservationStore

    if user_agent is not None:
        _save_setting(engine, user_agent.strip())
    tickers = {
        i.id: i.tickers["sec"]
        for i in InstrumentMaster(engine).list()
        if "sec" in i.tickers and instrument_id in (None, i.id)
    }
    if instrument_id is not None and not tickers:
        raise ValueError(f"instrument {instrument_id!r} has no SEC ticker")
    provider = EdgarFundamentalProvider(
        data_dir / "cache" / "edgar", _load_setting(engine), tickers, fetch=fetch
    )
    store = ObservationStore(data_dir)
    appended = 0
    for iid in sorted(tickers):
        try:
            appended += store.append(provider.observations(iid, date(1990, 1, 1), today))
        except ProviderError as exc:
            if exc.key == "data.edgar.user_agent_missing":
                raise
            provider.report.skipped.append(f"{iid}: {exc}")
    return appended, provider.report


def _save_setting(engine: Engine, value: str) -> None:
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO setting (key, value) VALUES (:k, :v) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
            ),
            {"k": USER_AGENT_SETTING, "v": json.dumps(value)},
        )


def _load_setting(engine: Engine) -> str | None:
    with engine.connect() as c:
        row = c.execute(
            text("SELECT value FROM setting WHERE key = :k"), {"k": USER_AGENT_SETTING}
        ).fetchone()
    return None if row is None else str(json.loads(row[0]))
