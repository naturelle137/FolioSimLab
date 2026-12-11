"""ECB FX adapter: euro foreign exchange reference rates from the ECB Data Portal.

Source: European Central Bank, dataflow ``EXR`` (``D.<ccy>.EUR.SP00.A``), fixed at
2.15 pm CET on TARGET working days. Attribution (ECB reuse policy requires the
source to be acknowledged): "Source: European Central Bank, euro foreign exchange
reference rates". Rates are quoted as units of foreign currency per 1 EUR, so only
``base == "EUR"`` is supported; other pairs are not modelled and raise a visible error.
"""

from __future__ import annotations

import csv
import io
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import date
from decimal import Decimal, InvalidOperation

from foliosimlab.data.ports import FxRate, ProviderCapabilities, ProviderError

PROVIDER_ID = "ecb"
BASE_URL = "https://data-api.ecb.europa.eu/service/data/EXR"
ATTRIBUTION = "Source: European Central Bank, euro foreign exchange reference rates"
TIMEOUT_SECONDS = 30

Fetch = Callable[[str], str]


def http_fetch(url: str) -> str:
    # Only the fixed https ECB endpoint is ever requested.
    req = urllib.request.Request(url, headers={"User-Agent": "foliosimlab"})  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:  # noqa: S310
            return str(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        key = "data.error.no_data" if exc.code == 404 else "data.error.network"
        raise ProviderError(key, f"HTTP {exc.code} {url}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError("data.error.network", f"{url}: {exc}") from exc


class EcbFxProvider:
    def __init__(self, fetch: Fetch = http_fetch) -> None:
        self._fetch = fetch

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

    def rates(self, base: str, quote: str, start: date, end: date) -> list[FxRate]:
        if base != "EUR" or quote == "EUR":
            raise ProviderError("data.error.fx_pair_not_modelled", f"{base}/{quote}")
        query = urllib.parse.urlencode(
            {"startPeriod": start.isoformat(), "endPeriod": end.isoformat(), "format": "csvdata"}
        )
        url = f"{BASE_URL}/D.{quote}.EUR.SP00.A?{query}"
        body = self._fetch(url)
        out = []
        for row in csv.DictReader(io.StringIO(body)):
            raw = row.get("OBS_VALUE", "")
            if raw == "":  # ECB leaves the value empty for missing observations
                continue
            try:
                rate = Decimal(raw)
                day = date.fromisoformat(row["TIME_PERIOD"])
            except (InvalidOperation, ValueError, KeyError) as exc:
                raise ProviderError("data.error.bad_response", f"{url}: {row}") from exc
            if rate <= 0:
                raise ProviderError("data.error.bad_response", f"{url}: non-positive {rate}")
            out.append(FxRate(base, quote, day, rate, PROVIDER_ID, url))
        if not out:
            raise ProviderError("data.error.no_data", url)
        return sorted(out, key=lambda r: r.day)
