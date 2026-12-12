"""ESEF / Inline-XBRL fundamentals (via Arelle) -> point-in-time observations.

Parsing is delegated to Arelle (``arelle-release``, Apache-2.0); there is no own XBRL
engine. Input is an ESEF report package (``.zip``) or a single iXBRL ``.xhtml``.

Mapping: a small IFRS concept set (``CONCEPTS``) becomes observation fields
(``revenue``, ``operating_cash_flow`` -> feature ``ocf_margin``, ...). ``observed_at`` is
the period end (the reporting period's last day, 00:00 UTC), ``available_at`` is the
publication time and **never** the period end. It comes from the source (filings.xbrl.org
``date_added``, the time the package became available there, never earlier than the
``published`` time it carries) or from an explicit value for local files. Without one the
import is refused. A date without a time is read as the *end* of that day (next midnight
UTC) so nothing leaks into earlier decision times. Naive timestamps are refused.

Kept per fact: unit (currency code or ``shares``), decimals and entity identifier
(LEI) in ``source_ref`` = ``<lei>|<report>|decimals=<n>``. Skipped, with a counted
reason in ``EsefReport.skipped``: facts with dimensions, concepts outside the set,
nil facts, non-annual flow periods, unmodelled units and conflicting duplicates.
Restatements are later revisions: a value that differs from what the store holds for the
same (entity, field, period) is appended with the newer ``available_at``; an unchanged
value is not re-appended.

Source: filings.xbrl.org (XBRL International; public JSON:API
``/api/entities/<LEI>?include=filings``). German issuers are not reliably listed there
(the official register is the Unternehmensregister, not scraped here), so local import is
the primary path. Raw packages are cached under ``<data_dir>/cache/esef``.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from foliosimlab.data.ports import Observation, ProviderCapabilities, ProviderError

PROVIDER_ID = "esef"
BASE_URL = "https://filings.xbrl.org"
ENTITY_URL = BASE_URL + "/api/entities/{lei}?include=filings"
TIMEOUT_SECONDS = 60
_LEI = re.compile(r"[A-Z0-9]{20}")


@dataclass(frozen=True)
class Concept:
    field: str
    qname: str  # local name in the ifrs-full namespace
    flow: bool  # True: duration (annual only), False: instant


# IFRS taxonomy (ifrs-full) concepts; matched on the ``…/ifrs-full`` namespace and local name.
CONCEPTS: tuple[Concept, ...] = (
    Concept("revenue", "Revenue", True),
    Concept("operating_cash_flow", "CashFlowsFromUsedInOperatingActivities", True),
    Concept("profit_loss", "ProfitLoss", True),
    Concept("dividends_paid", "DividendsPaid", True),
    Concept("equity", "Equity", False),
    Concept("total_assets", "Assets", False),
    Concept("shares_outstanding", "NumberOfSharesOutstanding", False),
)
_BY_LOCAL = {c.qname: c for c in CONCEPTS}
_IFRS_NS_SUFFIX = "/ifrs-full"


@dataclass
class EsefReport:
    """What an import did not deliver: nothing is silently dropped."""

    skipped: Counter[str] = field(default_factory=Counter)
    messages: list[str] = field(default_factory=list)

    def merge(self, other: EsefReport) -> None:
        self.skipped.update(other.skipped)
        self.messages.extend(other.messages)


def parse_available_at(raw: str) -> datetime:
    """Explicit publication time: ISO datetime with offset, or a date (end of that day UTC)."""
    text = raw.strip()
    try:
        if len(text) == 10:
            d = date.fromisoformat(text)
            return datetime(d.year, d.month, d.day, tzinfo=UTC) + timedelta(days=1)
        ts = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ProviderError("data.esef.available_at_invalid", raw) from exc
    if ts.tzinfo is None:
        raise ProviderError("data.esef.available_at_naive", raw)
    return ts.astimezone(UTC)


def _is_ifrs(namespace: str | None) -> bool:
    return bool(namespace and namespace.endswith(_IFRS_NS_SUFFIX))


def _utc(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=UTC)


def _entry_points(path: Path) -> list[str]:
    """Arelle entry points: the file itself, or each report document inside a package zip."""
    if path.suffix.lower() != ".zip":
        return [str(path)]
    try:
        with zipfile.ZipFile(path) as z:
            names = sorted(n for n in z.namelist() if n.lower().endswith((".xhtml", ".html")))
    except zipfile.BadZipFile as exc:
        raise ProviderError("data.esef.load_failed", f"{path}: not a zip") from exc
    inline = [n for n in names if "/reports/" in "/" + n]
    if not inline:
        raise ProviderError("data.esef.no_report", str(path))
    return [f"{path}/{n}" for n in inline]


def read_facts(
    path: Path, entity_id: str, available_at: datetime, fetched: datetime, report: EsefReport
) -> list[Observation]:
    """Load ``path`` with Arelle and map the modelled concepts to observations."""
    from arelle import Cntlr  # heavy import, only when needed

    if not path.is_file():
        raise ProviderError("data.esef.file_missing", str(path))
    entries = _entry_points(path)
    ctrl = Cntlr.Cntlr(logFileName="logToBuffer")
    rows: list[Observation] = []
    try:
        for entry in entries:
            model = ctrl.modelManager.load(entry)
            if model is None or model.modelDocument is None:
                raise ProviderError("data.esef.load_failed", entry)
            facts = list(model.facts)
            if not facts:
                raise ProviderError("data.esef.no_facts", f"{entry}: {model.errors[:3]}")
            rows += _map(facts, entity_id, path.name, available_at, fetched, report)
            model.close()
    finally:
        ctrl.close()
    return rows


def _map(
    facts: list[Any],
    entity_id: str,
    name: str,
    available_at: datetime,
    fetched: datetime,
    report: EsefReport,
) -> list[Observation]:
    found: dict[tuple[str, datetime], list[Observation]] = {}
    for f in facts:
        c = _BY_LOCAL.get(f.qname.localName) if _is_ifrs(f.qname.namespaceURI) else None
        if c is None:
            report.skipped["unknown_concept"] += 1
            continue
        ctx = f.context
        if ctx is None or ctx.qnameDims:
            report.skipped["dimensions"] += 1
            continue
        if f.isNil:
            report.skipped["nil"] += 1
            continue
        if ctx.isForeverPeriod or (ctx.isStartEndPeriod != c.flow):
            report.skipped["period_type"] += 1
            continue
        end_excl = ctx.endDatetime
        end = (end_excl - timedelta(days=1)).date()  # Arelle stores the exclusive end
        if c.flow:
            days = (end_excl - ctx.startDatetime).days
            if not 350 <= days <= 380:
                report.skipped["non_annual_period"] += 1
                continue
        unit = _unit(f)
        if unit is None:
            report.skipped["unit_not_modelled"] += 1
            continue
        try:
            value = Decimal(str(f.value).strip())
        except InvalidOperation:
            report.skipped["non_numeric"] += 1
            continue
        lei = ctx.entityIdentifier[1]
        obs = Observation(
            entity_id=entity_id,
            field=c.field,
            value=value,
            unit=unit,
            observed_at=_utc(end),
            available_at=available_at,
            source=PROVIDER_ID,
            source_ref=f"{lei}|{name}|decimals={f.decimals}",
            fetched_at=fetched,
        )
        found.setdefault((c.field, obs.observed_at), []).append(obs)
    out: list[Observation] = []
    for rows in found.values():
        if len({(r.value, r.unit) for r in rows}) > 1:
            report.skipped["conflicting_duplicate"] += len(rows)
            continue
        if len(rows) > 1:
            report.skipped["duplicate"] += len(rows) - 1
        out.append(rows[0])
    return sorted(out, key=lambda o: (o.field, o.observed_at))


def _unit(fact: Any) -> str | None:
    u = fact.unit
    if u is None or len(u.measures) != 2 or u.measures[1] or len(u.measures[0]) != 1:
        return None
    return str(u.measures[0][0].localName)


class EsefFundamentalProvider:
    """``FundamentalProvider`` over one local report file for one entity."""

    def __init__(
        self,
        path: Path,
        entity_id: str,
        available_at: datetime | None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if available_at is None:
            raise ProviderError("data.esef.available_at_missing", str(path))
        if available_at.tzinfo is None:
            raise ProviderError("data.esef.available_at_naive", str(available_at))
        self._path, self._entity, self._available = path, entity_id, available_at
        self._now = now
        self.report = EsefReport()

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider_id=PROVIDER_ID,
            has_delisted=True,
            has_corporate_actions=False,
            has_publication_timestamp=True,
            redistribution_allowed=False,
            licence_id="issuer-filing",
            rate_limit_per_minute=None,
        )

    def observations(self, entity_id: str, start: date, end: date) -> list[Observation]:
        if entity_id != self._entity:
            raise ProviderError("data.error.unknown_instrument", entity_id)
        rows = read_facts(self._path, entity_id, self._available, self._now(), self.report)
        late = [o for o in rows if o.available_at <= o.observed_at]
        if late:  # a report cannot be known before the period it describes ended
            raise ProviderError("data.esef.available_before_period", str(late[0].observed_at))
        return [o for o in rows if start <= o.observed_at.date() <= end]


def import_report(
    data_dir: Path,
    path: Path,
    entity_id: str,
    available_at: datetime | None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> tuple[int, EsefReport]:
    """Import one local report into the store. Returns ``(rows appended, report)``."""
    from foliosimlab.data.observations import ObservationStore

    provider = EsefFundamentalProvider(path, entity_id, available_at, now)
    rows = provider.observations(entity_id, date(1900, 1, 1), date(2999, 12, 31))
    store = ObservationStore(data_dir)
    known: dict[str, dict[datetime, Decimal | str]] = {}
    fresh = []
    for o in rows:
        prev = known.setdefault(o.field, store.latest_values(entity_id, o.field))
        if prev.get(o.observed_at) == o.value:
            provider.report.skipped["unchanged"] += 1
            continue
        fresh.append(o)
    return store.append(fresh), provider.report


Fetch = Callable[[str], bytes]


def http_fetch(url: str) -> bytes:
    if not url.startswith(BASE_URL + "/"):
        raise ProviderError("data.error.network", f"refusing non-filings.xbrl.org URL {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "FolioSimLab"})  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:  # noqa: S310
            return bytes(resp.read())
    except urllib.error.HTTPError as exc:
        key = "data.error.no_data" if exc.code == 404 else "data.error.network"
        raise ProviderError(key, f"HTTP {exc.code} {url}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError("data.error.network", f"{url}: {exc}") from exc


@dataclass(frozen=True)
class Filing:
    package_url: str
    period_end: str
    available_at: datetime


def parse_filings(body: bytes, report: EsefReport) -> list[Filing]:
    """Filings from the entity JSON:API response; ``date_added`` is the availability time."""
    try:
        included = json.loads(body).get("included", [])
        out = []
        for item in included:
            if item.get("type") != "filing":
                continue
            a = item["attributes"]
            raw = a.get("date_added")
            if not raw or not a.get("package_url"):
                report.skipped["no_publication_time"] += 1
                continue
            added = datetime.fromisoformat(str(raw)).replace(tzinfo=UTC)  # API times are UTC
            out.append(Filing(str(a["package_url"]), str(a.get("period_end", "")), added))
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ProviderError("data.error.bad_response", "filings.xbrl.org") from exc
    return sorted(out, key=lambda f: (f.available_at, f.package_url))


def fetch_reports(
    data_dir: Path,
    lei: str,
    entity_id: str,
    fetch: Fetch = http_fetch,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> tuple[int, EsefReport]:
    """Fetch all filings.xbrl.org packages of ``lei`` into the store (oldest first)."""
    lei = lei.strip().upper()
    if not _LEI.fullmatch(lei):
        raise ProviderError("data.esef.lei_invalid", lei)
    report = EsefReport()
    filings = parse_filings(fetch(ENTITY_URL.format(lei=lei)), report)
    if not filings:
        raise ProviderError("data.error.no_data", lei)
    cache = data_dir / "cache" / "esef"
    appended = 0
    for f in filings:
        rel = urllib.parse.urlsplit(f.package_url).path
        if not rel.startswith("/") or ".." in rel.split("/"):
            raise ProviderError("data.error.bad_response", f.package_url)
        target = cache / lei / Path(rel).relative_to("/")
        if not target.is_file():
            data = fetch(BASE_URL + rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        n, sub = import_report(data_dir, target, entity_id, f.available_at, now)
        appended += n
        report.merge(sub)
    return appended, report
