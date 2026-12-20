# Data sources and update

`foliosimlab data update` (or `POST /api/data/update`, progress via `GET /api/data/update`)
loads the starter universe into the instrument master, then fetches Yahoo bars and ECB FX
rates into the local Parquet cache. Re-runs are incremental (last cached day minus a
7-day overlap). One failing ticker or currency never stops the rest; failures appear in
the command output, in the update progress and in `GET /api/data/status`. The gate and all
tests run without network; `pytest -m live` runs the opt-in smoke test against Yahoo and ECB.

## Adjustment factors

Yahoo's adjusted close changes for the whole past after every split or dividend. An update
therefore fetches an instrument's full stored history again (one extra request) when

* a factor in the 7-day overlap differs by more than 0.001 % from the stored one,
* the overlap holds a split or dividend that is not cached yet, or
* a cached bar before a recorded ex-date was fetched before that date and no full refetch
  happened since, or
* the cache was written by v1.1.5 or older (no entry in `market/adjustments/`) and holds bars
  before a recorded split: those versions left splits out of `adj_factor`.

`market/adjustments/` keeps the date of the first load or last full refetch.

Otherwise the update stays at one request. Older bars only get the new `adj_factor`; raw
close, volume and fetch time stay, so valuations and simulations do not change. A cached day
Yahoo no longer returns is rescaled like the next later day. If a request fails, nothing is
written for that instrument, the data error is shown and the next update tries again.

A full answer that starts more than 5 days after the first cached bar is applied, but asked
for once more with the next update. If that one starts no later, Yahoo simply has no older
data and the refetch counts as done, so it does not repeat with every update.

Without a factor on every bar (e.g. CSV data without `adj_factor`), projection benchmark and
optimiser use price returns: raw closes divided by the recorded splits, one per ex-date.

## Yahoo Finance (`data/yahoo.py`)
Via `yfinance` (Apache-2.0). Yahoo's terms allow personal use; data is fetched by the user at
runtime, cached locally, never committed or redistributed (`redistribution_allowed=False`).
Daily OHLCV close, dividends and splits. Yahoo delivers split-adjusted `Close`/`Dividends`/
`Volume`; the adapter multiplies them back by all later splits so the cache holds raw prices
and the split appears as a corporate action. Rounding (half-even): prices 4, dividends 6
decimals, volume whole shares, `adj_factor = Adj Close / raw close` 8 decimals. Requests are
rate limited (30/min) and retried with exponential backoff on network/rate-limit errors;
"no data" is not retried. Error keys: `data.error.network`, `.rate_limited`, `.no_data`,
`.unknown_instrument`.

### Only finished trading days
During trading hours Yahoo returns a row for the running day whose close is the latest price.
The adapter delivers a day only once its session is over, judged by the exchange's own time:

* A day before the current date in the exchange's time zone is delivered.
* The current day is delivered 25 minutes after the regular session end from the response
  metadata (`currentTradingPeriod.regular.end`), which covers the closing auction and Yahoo's
  quote delay (Xetra: 17:30, delivered from 17:55).
* Without a session end for that day it is not delivered until the date has changed at the
  exchange; without a usable time zone, until the date has ended everywhere (UTC-12).

A split or dividend dated on a withheld day is withheld too, and Yahoo's restatement of the
earlier rows for it is undone, so action and price arrive together with the next update after
the close. A run before the close is not an error. This covers updates from now on: days that
were already simulated with an intraday price are not recalculated. CSV imports are stored as
supplied; they are expected to hold closing prices.

### Finished day without a close
Yahoo can leave `close` and `adjclose` of a finished day empty for hours or longer (seen for
Xetra and Euronext instruments) while the chart metadata already holds the price. The adapter
then takes `regularMarketPrice` as that day's close, only if

* it is the newest row of the response,
* `regularMarketTime`, in the exchange's time zone, falls on the row's day, and
* the session is over by the rule above.

The adjusted close of that day equals the close; a split or dividend on the day arrives with it.
The bar's source reference ends in `:regularMarketPrice`. Once Yahoo fills the row, the 7-day
overlap replaces the bar; days already simulated keep the price they read. Otherwise the day
stays missing: older rows without a close are never filled, and open, high, low, previous
close or estimates are never used.

## ECB FX (`data/ecb.py`)
ECB Data Portal, dataflow `EXR` (daily euro reference rates, units of foreign currency per
EUR). Only `EUR/<ccy>` is modelled; other pairs raise `data.error.fx_pair_not_modelled`.
Missing observations are skipped, never filled. Attribution (shown in the status API as
`fx_attribution`): "Source: European Central Bank, euro foreign exchange reference rates".

## ECB macro series (`data/macro_ecb.py`)
`foliosimlab data macro --source ecb` fetches the series in `data/macro/ecb.yaml` from the ECB
Data Portal (SDMX CSV) and appends them to the `ObservationStore` as entity `macro:ecb:<key>`,
field `value`: HICP euro area annual rate (`hicp_ea_annual`), deposit facility rate
(`deposit_facility_rate`), €STR (`estr`), 10y euro area government bond yield, AAA spot curve
(`gov_yield_10y`). Values are `Decimal` percent. `observed_at` = period end. The CSV carries no
publication time, so `available_at` = midnight UTC after `period_end + lag_days` (YAML field,
conservative: HICP 20 days, the daily series 1 day; never shorter than the true release).
Re-runs append only new or changed values; a changed value is a revision whose `available_at`
is not earlier than the fetch time, so `as_of` never shows it in the past. Each series is
appended atomically; a network failure leaves its data unchanged and exits non-zero. Licence:
ECB reuse policy (reuse with attribution): "Source: European Central Bank".

### Shares without a EUR listing (#343)
An instrument with only `yahoo_home` (no `yahoo`) has its EUR close derived per day: home close
(`GBp`, `ZAc`, `ILA` divided by 100 first, split-adjusted history scaled back to the raw price) divided
by the ECB reference rate (units per EUR) **of the same day**, rounded half-even to 4 decimals. A day
without a rate of its own gets no close (no neighbouring rate, no interpolation); the update derives the
whole history again, so a rate published later fills the day. Bars and actions of the home listing are
stored under the provider id `yahoo-derived` and the source reference names quote, currency and rate
(`yahoo-derived:SYN:2026-01-05:100.00000000USD/ecb:2026-01-05:1.25`). That id marks the instrument in the
data status (`derived`, `derived_days`), holdings (`price_derived`) and the journal (`price_derived` on a
booking made at such a close). Dividends and splits come from the home listing as below. A home listing
in EUR is refused (`instrument.home_is_eur`). Adding the EUR ticker later (re-adding the same ISIN with the
same home ticker, also while a portfolio holds it) writes the real bars under `yahoo`: they win from their
first day on, the derived history before and its bookings stay. Another home ticker retires the derived
data like any listing change.

### EUR listings of foreign shares (#257)
An instrument with a second ticker `yahoo_home` takes raw closes from the EUR listing and splits,
dividends and the dividend part of `adj_factor` from the home listing. Reason: Yahoo converts the
whole dividend history of a German listing with one current exchange rate (checked 2026-12-19:
dividends of `APC.DE` are the US amounts divided by the same rate in 2010 as today, up to 35 %
off). Each dividend is divided by the ECB reference rate (units per EUR) of its ex-date, or the
last one of the 7 days before it, rounded half-even to 6 decimals; the source reference keeps
amount, currency, rate date and rate. `GBp`, `ZAc` and `ILA` are divided by 100 first. A missing
rate (`data.error.fx_missing`) or a home split of the last 30 days that the EUR listing does not
show (`data.error.split_mismatch`) stops the update of that instrument; nothing is assumed.

`data_from` is the first usable day of a listing; earlier days are not requested. For instruments
a user adds it is derived from the comparison of EUR close and converted home close: the month
after the last day that differs by more than 20 %. A difference in the last 90 days rejects the
listing. Smaller errors and isolated wrong days within 20 % are not detected.

A changed ticker or currency moves the cached files of the instrument to `market/retired/`.

## Manual prices
For a user's instrument without provider or CSV data: one EUR close per day, stored as provider
`manual` (`market/bars/manual__<id>.parquet`, source reference `manual:<entry time>`), without
`adj_factor`. Included in every backup.

## Starter universe (`data/universe/starter.yaml`)
31 large caps (DE/EU/US) and 10 UCITS ETFs (world, ACWI, EM, Europe, dividend, bond) with
ISIN (check digit validated in tests), Yahoo ticker, currency and fund tax type. Each Yahoo
ticker was verified to return daily bars on 2026-12-11 (EUR listings of the US shares on
2026-12-19, with their `data_from` where the older history is wrong: NVIDIA, Microsoft,
JPMorgan, Visa, Procter & Gamble; Exxon Mobil has no Xetra line at Yahoo and uses Vienna); tickers can change over time, in which
case the status shows `data.error.no_data` for that instrument. The file holds identifiers only.

## SEC EDGAR fundamentals (`data/edgar.py`)
`foliosimlab data fundamentals [--instrument ID] [--user-agent "AppName contact@example.org"]`
fetches XBRL company facts for starter-universe instruments that have a `sec` ticker (the US
equities) and appends them to the point-in-time `ObservationStore`. Source: SEC EDGAR
(`data.sec.gov` company facts, `company_tickers.json`), US government public-domain data
(`licence_id=us-gov-public-domain`). Fair-access rules: the SEC requires a declared
User-Agent with contact details, so it is a user setting (`sec_user_agent`, saved by
`--user-agent`; no default, a missing one raises `data.edgar.user_agent_missing` before any
request), and requests are limited to 10 per second. Raw responses are cached for 24 h under
`<data_dir>/cache/edgar`.

Mapping: `observed_at` = period end, `available_at` = filing date, `source_ref` =
`<accession>|<form>`. Fields: `revenue`, `net_income`, `operating_cash_flow`, `eps_diluted`
(annual; `*_quarterly` for ~3-month periods), `total_assets`, `total_liabilities`,
`stockholders_equity`, `shares_outstanding` (dei cover-page count, as of the cover date).
Amendments (10-K/A, 10-Q/A) are later revisions; unchanged repeats in later filings are
dropped. Year-to-date periods, unexpected units and concepts a company does not report are
skipped and listed in the command output (`skipped ...`), never filled. Re-running appends
the (identical) rows again; `as_of` is unaffected. Limits: only the curated us-gaap tags, no
foreign filers (IFRS), US dollar values only.

## ESEF / Inline-XBRL fundamentals (`data/esef.py`)
`foliosimlab data esef import PATH --entity ID --available-at TS` loads an ESEF report package
(`.zip`) or an iXBRL `.xhtml` through Arelle (`arelle-release`, Apache-2.0, pinned) and appends
a small IFRS concept set to the point-in-time `ObservationStore`.
`foliosimlab data esef fetch --lei LEI --entity ID` does the same for every filing that
filings.xbrl.org lists for the LEI (JSON API `/api/entities/<LEI>?include=filings`, packages
cached under `<data_dir>/cache/esef`). Source: filings.xbrl.org (XBRL International), the
filings are the issuers' public disclosures; they are not redistributed
(`redistribution_allowed=False`). Loading a real package makes Arelle fetch the IFRS/ESEF
taxonomy from xbrl.org on first use (Arelle's own web cache).

Fields (ifrs-full): `revenue`, `operating_cash_flow` (so `ocf_margin` works for EU issuers),
`profit_loss`, `dividends_paid`, `equity`, `total_assets`, `shares_outstanding`; annual
duration facts only. `observed_at` = period end; `unit` = currency code or `shares`;
`source_ref` = `<LEI>|<report file>|decimals=<n>`.

`available_at` is never the period end: filings.xbrl.org `date_added` for fetched filings
(time the package became available there, a conservative upper bound of the real publication
time), `--available-at` for local files (ISO datetime with offset, or a date meaning the end of
that day UTC). Without it the import is refused; so is a time before the period end. A changed
value for an existing (entity, field, period) is a later revision (restatement); unchanged
values are not appended again. Skipped facts are counted by reason in the command output
(`dimensions`, `unknown_concept`, `nil`, `non_annual_period`, `unit_not_modelled`,
`conflicting_duplicate`, `unchanged`, ...).

Limit (Germany): German issuers file at the Unternehmensregister, which is not reliably
mirrored on filings.xbrl.org and is not scraped here. Download the package yourself and use
`import`. Not modelled: facts with dimensions (segments), non-IFRS taxonomies, quarterly data.

## FRED/ALFRED macro series (`data/macro_fred.py`)
`foliosimlab data macro --source fred [--series UNRATE]` fetches the series listed in
`data/macro/fred.yaml` (initial set: CPIAUCSL, FEDFUNDS, DGS10, UNRATE; add a series by
appending an entry) and appends them to the point-in-time `ObservationStore` as entity
`macro:fred:<series>`, field `value`. Source: Federal Reserve Bank of St. Louis,
`api.stlouisfed.org/fred/series/observations`; licence `fred-terms-of-use`
(https://fred.stlouisfed.org/docs/api/terms_of_use.html), fetched by the user at runtime for
local use, never redistributed (`redistribution_allowed=False`).

API key: free, user-supplied (https://fred.stlouisfed.org/docs/api/api_key.html). Set it via
`PUT /api/settings/fred` (`{"api_key": "<32 chars>"}`; `""` removes it, omitted keeps it);
`GET` returns only `key_set`/`available`. It is stored in `<data_dir>/secrets/fred_api_key`
(mode 0600), not in SQLite, so backups and exports cannot contain it, and it is never
logged: errors carry the series id and HTTP status, never the request URL. Without a key the
source is unavailable: the command exits 1 with `data.fred.key_missing` before any request.

Vintages: the request spans the whole real-time period, so FRED returns one row per
(observation date, vintage). `observed_at` = observation date, `available_at` = the vintage's
`realtime_start`, so each revision is its own row and `as_of` returns the value known at the
decision time. For old data the first ALFRED vintage is not the original release date; such
rows count as known from that vintage on, never earlier. Missing values (`.`) are skipped
and listed in the output, never filled. Re-running appends identical rows again; `as_of` is
unaffected. Limits: no UI yet; series are not seasonally re-adjusted or transformed.

