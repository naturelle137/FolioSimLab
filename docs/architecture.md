# Architecture

Modular monolith with ports/adapters; heavy ML/LLM work moves to worker
processes later. Decisions below are binding until replaced by an ADR in
`docs/adr/`.

## Stack (ADR-0001)
| Layer | Choice |
| --- | --- |
| Language (core) | Python 3.12, managed with `uv` (`backend/`) |
| API | FastAPI on `127.0.0.1` only, OpenAPI as contract |
| UI | Vue 3 + TypeScript + Vite, `vue-i18n`, Pinia, ECharts (`frontend/`) |
| State DB | SQLite (ledger events, portfolios, decisions, config), migrations via Alembic |
| Market data | Parquet files queried with DuckDB |
| Money | `decimal.Decimal`, integer minor units at storage boundaries; never float |
| MCP | official `mcp` Python SDK; stdio (`foliosimlab mcp`) and streamable HTTP on localhost |
| Desktop shell | PyInstaller one-folder bundle; native window via `pywebview` on Windows (WebView2) and macOS (WKWebView); Linux opens the default browser (app mode) |
| Packaging | GitHub Actions native builds: Windows Inno Setup installer + portable zip, macOS arm64 `.dmg` (unsigned, ad-hoc), Linux AppImage + `tar.gz` |
| Tests | pytest + hypothesis (backend), Vitest + Playwright (frontend) |
| Lint/format | ruff, mypy (strict for `core`), ESLint, Prettier, vue-tsc |

Rejected: forking Qlib/LEAN/NautilusTrader/Portfolio Performance (wrong
product core); Electron (size); Tauri (extra Rust toolchain for no MVP gain;
revisit if pywebview limits us); vectorbt (Commons Clause).

## Modules (`backend/src/foliosimlab/`)
- `core/` — domain: instruments, money, ledger events, positions, tax lots,
  cash. Pure, no I/O.
- `tax/` — versioned German tax rules per tax year (KapESt, Soli, KiSt,
  Sparer-Pauschbetrag, loss pots, Teilfreistellung, Vorabpauschale,
  withholding tax). Fee models per broker profile.
- `data/` — provider ports (`MarketDataProvider`, `FxProvider`,
  `FundamentalProvider`) with declared capabilities and licence metadata;
  adapters (CSV import, Yahoo via yfinance, ECB FX); `Observation` with
  `observed_at`/`available_at`/`source`; `ObservationStore`; quality checks.
- `sim/` — simulation clock, scheduler of savings plans/dividends/corporate
  actions, execution model (raw prices, costs), backtest and forward paper
  trading share one engine.
- `strategy/` — `StrategyAgent.observe/propose/explain`; versioned YAML
  configs; hard risk guardrails enforced outside strategies.
- `perf/` — TWR, XIRR, CAGR, volatility, max drawdown, Sharpe/Sortino,
  turnover, costs, taxes, net liquidation value, benchmark comparison. **First day** (one
  rule for performance API, comparison report, counterfactual and walk-forward): a series
  that starts on the portfolio's first day has a first period return of value at the end of
  that day / net external inflow of that day - 1, so the costs of the first purchases are
  performance. TWR, CAGR and drawdown measure from an index base of 1 before that day, XIRR
  from the inflow instead of the first value. Zero or negative inflow: no such return. A
  take-over counts with its take-over value. A period that starts later uses its first value
  as base. **Empty portfolio**: a later period that opens with value 0 and has a positive net
  external inflow returns value / inflow - 1 the same way (first instalment after the first
  day, or money paid in again after everything was withdrawn); without such an inflow it has
  no return and the index stays flat. CAGR and drawdown start at the first observation with
  money in the portfolio; later empty days count. Volatility, Sharpe, Sortino and the
  projection sample (`perf.metrics.daily_returns`) leave these one-off returns
  out. The crisis rule has its own index (`strategy/crisis.py`), which is unaffected.
  **Daily or not** (`perf.metrics.is_daily`, the one rule for all readers of period
  returns, #321, #325): a series is daily if both hold: at most 10 % of its steps are longer
  than 5 calendar days, and not more than 20 % **and** more than 5 of the weekdays (Monday to
  Friday) between its first and last day are without an observation (project thresholds, not a
  standard). Steps without a return (empty portfolio) do not count. A daily series is annualised
  with 252 days. Any other series (e.g. manual prices entered monthly or twice a week): volatility, Sharpe and Sortino use the
  observed `steps * 365 / calendar days`, also for the risk-free rate, and the metrics carry
  `annualisation_flag: performance.prices_not_daily` and `steps_per_year`; the projection
  answers `prices_not_daily` (or runs on a daily benchmark, as for a short history); the
  optimiser stops with `prices_not_daily`. A daily-priced ETF next to a fund with monthly
  prices gives a daily portfolio series; the optimiser judges the dates common to its
  instruments. No price is interpolated.
- `research/` — reproducible research runs. `walkforward.py`: expanding/rolling
  split generator with purge and embargo, runner over the `sim` engine per fold
  (clock bounded to the fold), per-fold `perf` metrics (CAGR and drawdown from the TWR
  index via `perf.metrics.index_growth`, shared with `perf/compare.py`, so external flows
  are never performance; report version 9, risk figures annualised by the spacing of the
  prices; since version 7 every fold includes the costs of its
  first day and of money put into an empty portfolio), aggregate report with
  config hash and benchmark id/version/hash fixed before any result. CLI:
  `foliosimlab research walkforward --config <yaml|json> [--output report.json]`.
  `benchmarks.py` + `benchmarks.yaml`: benchmark registry. Definitions (id, version,
  kind `single_instrument|passive`, instruments/weights, rebalancing `cashflow`,
  currency) are registered immutably (migration 0010, table `benchmark_registration`,
  SHA-256 content hash, `registered_at`; update/delete are rejected by triggers). A changed
  definition needs a new version; old versions stay resolvable. A walk-forward config
  names `benchmark: {id, version}` and `configured_at`; the run refuses to start if the
  benchmark is unregistered, changed in the YAML after registration, or registered after
  `configured_at`. `perf/compare.py` builds the benchmark simulation only via the
  registry. The report carries benchmark id, version, hash. CLI:
  `foliosimlab research benchmarks list|register`.
- `strategy/variants.py` — strategy variants with out-of-sample adoption gates. A grid
  over the current strategy parameters (dotted keys, e.g. `weights.AAA`) and guardrails,
  at most `max_variants` (default 8, hard cap 20). Champion and each variant run through
  the walk-forward runner (calendar capped at the portfolio's `last_day`, so nothing after
  the decision day is read) and are compared with the pre-registered gates
  (`research/gates.py`, verified against `gate_registration`): the gate slot `rank_ic`
  carries the net TWR per test fold (after fees and taxes), `turnover` the traded value /
  mean NAV, `max_drawdown` the worst fold. The in-sample TWR is reported but never
  decides. The result stores `multiple_testing.n_trials`; only the passing variant with
  the best mean fold score is adoptable. Adoption appends a strategy config version
  (`sim/versions.py`, effective the day after `last_day`) whose reason cites evaluation
  and gate; ledger and earlier versions stay untouched. Evaluations and adopt/reject
  decisions are immutable rows (migration 0014, `variant_evaluation`, `variant_decision`).
  The result carries the walk-forward `report_version` (none: made before version 5). A
  stored evaluation is refused (`variants.evaluation_outdated`) if it is older than version 6
  and the fee profile charges anything, because its gates compared fold returns without the
  first-day costs, which differ between variants; or older than version 5 for a portfolio
  with external flows, because its drawdown gate judged distorted values.
- `research/conformal.py` — conformalised quantile regression (Romano et al. 2019) on a
  calibration window carved from the end of each walk-forward training segment
  (`split_calibration`, purged by the label horizon; `assert_disjoint` refuses any overlap
  with a test fold), plus a rolling variant that uses only labels already realised
  (`lag` = horizon). Too few calibration samples raise instead of approximating.
  `research/calibration.coverage_report` gives nominal vs empirical coverage per fold,
  horizon and level, raw vs conformal width and an exact binomial acceptance band;
  `gates.evaluate_coverage` (gate version 2: `coverage_level`, `coverage_tolerance`,
  `coverage_min_n`) requires conformalised 90 % coverage within tolerance on every horizon.
  `foliosimlab research forecast train --conformal` (or `conformal: {fraction: 0.25}` in
  the config) carves the last `fraction` of each fold's training segment out as calibration
  window (`split_calibration`, purged by the horizon; labels reaching the test window are
  dropped and `assert_disjoint` checks the rest against the test fold), fits on the remainder,
  conformalises every symmetric interval and adds a `conformal` section to the report:
  coverage rows, plus `gate` (`evaluated` with `evaluate_coverage` results, or
  `not_evaluated` with a reason, e.g. no 0.05/0.95 levels). `/api/research/forecasts` returns
  the pooled rows and gate status; `forecast report` renders them (`--conformal` fails if the
  section is missing). The gate result is informational for forecast reports; model promotion
  still uses the four rank-IC gates.
  CLI: `foliosimlab strategy variants evaluate --portfolio P --config variants.yaml
  [--output r.json]` and `... adopt --portfolio P --evaluation E --variant V`. Config:
  `grid`, `max_variants`, `benchmark`, `configured_at`, `splits` (as for walk-forward).
  Gates must be registered first (`foliosimlab research gates register`).
- `research/comparison.py` — multi-agent comparison report. Agents are simulated portfolios,
  benchmarks are registered definitions simulated in a scratch database over the same period with
  the cashflows, costs and tax profile of the reference (first) portfolio and its value at the
  period start as capital. Per entry: `perf` metrics of the period (valuations already contain
  fees and taxes), decision counts by kind/outcome (`strategy`/`hold` is "do nothing"; strategies
  that write no strategy decision, e.g. `hold`, `target_weights`, count 0), crisis records, adopted
  variants whose config version takes effect in the period, and the counterfactual `hold` delta
  (`sim/counterfactual.py`, forked at `counterfactual_from`, default period start, replayed to the
  portfolio's last day; if that is not possible `status = not_available` with a reason key).
  Events/decisions count for the period after `start` (the start value contains them), or from
  `start` if it is the portfolio's first day. Differing set-ups (capital, savings, dividends,
  broker, tax) are listed under `conditions.differences`; a benchmark without data up to `end`
  is `data_missing`. Equal TWR, equal rank. Ledgers are only read. Export (`write_report`):
  content-addressed `.json`, `.md`, `.html` in `<data_dir>/reports/comparison/` with German labels
  and light theme tokens from the frontend assets. CLI `foliosimlab research compare --portfolio P
  [--portfolio Q] [--benchmark ID@V] [--start D] [--end D]`, API `POST /api/comparison`.
- `knowledge/` — local document store and facts with exact source references (migration
  0015). `document` is identified by the SHA-256 of the original bytes (stored unchanged under
  `<data_dir>/documents/<sha256>`; re-import is a no-op), `document_section` holds page/heading
  sections with character offsets into the normalised text and an FTS5 index; both are
  append-only (triggers reject UPDATE/DELETE). `fact` (entity, field, `Decimal` or text value,
  unit, period, `available_at`, document hash + section + char span + verbatim quote, method
  `xbrl|manual|llm:<model>`, confidence) is frozen apart from the one-way status change
  `proposed` → `accepted|rejected` (reason key). `accept` runs schema validation (field, unit,
  period, method) and the plausibility check (quote verbatim at the span, numeric value among
  the numbers of the quote, English or German separators); failure raises and leaves the fact
  `proposed`. Search and fact listings are point-in-time (`available_at <= as_of`). Extraction
  is stdlib only: HTML/XHTML (headings start sections) and plain text (form feed = page); PDF is
  not supported (no permissively licensed dependency) and fails with `knowledge.pdf_not_supported`.
  CLI `foliosimlab knowledge import|search|facts`, API `GET /api/knowledge/documents`,
  `/documents/{sha}`, `/facts`.
  `knowledge/facts.py` — evidence-linked LLM extraction (`extract_facts`): per section the
  `LlmProvider` returns JSON `(field, value, unit, period, quote, scale)`; each proposal is
  recorded via `propose_fact` and accepted only if `validate` passes and no non-LLM observation
  (XBRL/EDGAR) for the same entity, field, period and unit differs by more than the rounding of
  the stated figure (`knowledge.reject.xbrl_mismatch`; a match is reported). Accepted numbers
  are appended to the `ObservationStore` (source `llm:<model>`, `available_at` of the document,
  `source_ref` = `<sha>:<start>-<end>[|x<scale>]`); rejections keep their reason key. All LLM
  calls precede the first write; model not ready → `knowledge.llm_not_ready`, nothing written.
  Re-runs skip already recorded proposals. CLI `foliosimlab knowledge extract --document SHA
  [--fields ...]`, API `POST /api/knowledge/documents/{sha}/extract` (job via `/api/jobs/{id}`).
  UI view `/wissen` (`KnowledgeView.vue`) uses `POST /api/knowledge/documents` (raw body, metadata in
  the query string, 20 MiB cap), `GET /api/knowledge/search`, the read endpoints above and
  `/api/llm/status`; extraction is disabled with the LLM status unless the model is ready.
- `decisions/` — immutable decision records: inputs, alternatives,
  rationale, strategy version, data snapshot.
- `api/` — FastAPI routers; `mcp/` — MCP server over the same application
  services; `app/` — launcher, paths, portable mode, desktop window.

## Expected bookings of a real depot (#381, #401)
The simulation books no savings-plan purchase and no dividend on a real depot: it stores an
expectation (`savings_expectation`, `dividend_expectation`), and only the user's confirmation
writes real ledger events. Estimated dividends booked before are cancelled by `Reversal` events
(`app/dividend_expectations.reverse_estimates`, at server start and before an advance). An open
fund distribution is added to the Vorabpauschale of its year when that year is settled (§ 18
Abs. 1 InvStG), and may then be booked into that closed year or, dated as the broker paid it, a
later one: the event carries `vorab_year`, so no other year deducts it again. A distribution thus
counts for the Vorabpauschale by its ex-date, its income tax by the booking day. A booking that
changes the units held before an open ex-date (a confirmed instalment) resizes the expected
dividend.

## Rules
- Ledger events are the economic truth; positions, lots, cash and snapshots
  are materialised and rebuildable by replay (bit-exact).
- Only `sim/` writes ledger events; strategies and models only propose.
- No real-order adapters. Secrets outside config files; no telemetry.
- Data dir: OS user data dir, or `./data` next to the executable when a
  `portable.flag` file exists.
- All UI strings via i18n keys; all colours via design tokens
  (`frontend/src/theme/`). Themes: `light`, `dark`, `hc-light`,
  `hc-dark`; the setting adds `system` (follows `prefers-color-scheme` and
  `prefers-contrast: more`). The choice is stored in the `setting` table
  (`/api/settings/theme`, mirrored to localStorage); the pywebview window
  background is taken from it (`app/desktop.py`, kept equal to `--color-bg`
  by a test). `frontend/tests/theme.test.ts` checks WCAG 2.2 contrast of
  all token pairs (AA; AAA text in hc themes). ECharts reads tokens via
  `chartBase()` and redraws on theme change.

## Data dir resolution (implemented)
`FOLIOSIMLAB_DATA_DIR` overrides everything; else `portable.flag` next to the
executable (repo root in dev) selects `<that dir>/data`; else the
`platformdirs` user data dir. SQLite file `foliosimlab.sqlite`; Alembic
migrations run on server startup. `foliosimlab serve --static-dir DIR` (or
`FOLIOSIMLAB_STATIC_DIR`) serves a built frontend at `/`; without either, a packaged
app serves its bundled one (`_internal/web`), for `serve` and `desktop` alike. A GET for a path without
a file answers `index.html` (client-side routes survive reload and bookmarks);
unknown paths below `/api` and `/mcp` stay 404.

## Journal mode and durability (implemented, `app/db.py`)
The database uses write-ahead logging (`-wal` and `-shm` files next to it), set
for every connection by `make_engine`. Every commit is synced
(`synchronous=FULL`), except inside `relaxed_durability()`, which only
`Simulator.advance` enters (`synchronous=NORMAL`, this thread only). Each
simulated day stays one transaction. A crash of the app loses nothing; a power
cut can lose the last simulated days, never a part of one, and the next run
simulates them again. User entries (portfolio, take-over, savings plans,
strategy versions, settings, instruments) are written outside that block, so
they are as durable as before; a new write is synced unless it opts out. Where
WAL cannot be set or read (some network or removable drives), the previous mode
stays and every commit is synced. Scratch databases of comparison and
walk-forward runs (`scratch=True`) are never synced. A clean exit closes the
pooled connections, which folds the WAL into the database; older app versions
open it. After a crash, or an exit while a background job held a connection, the
`-wal` file holds committed data: keep it with the database.

## Backup and restore (implemented, `app/backup.py`)
`foliosimlab backup create [--include-cache] | list | restore PATH` and
`/api/backups` (`GET`, `POST`, `POST /{name}/restore`). A backup is one zip in
`<data_dir>/backups/`: `manifest.json` (app version, schema revision, SHA-256
per file), the SQLite file copied with the online backup API (consistent while
the app runs; stored without the WAL flag), the manual prices, the original documents
(`documents/`), the point-in-time figures (`observations/`) and optionally the rest of the
Parquet cache (`market/`). `secrets/`, `models/`, `cache/`, `features/` and reports are never
read. Restore validates
manifest, entry names and checksums, refuses a newer schema revision, migrates
a staged copy of an older one, then overwrites the live database; the replaced
state is saved first as a `pre-restore` backup. Every migration of an existing
database is preceded by a `pre-migration-<rev>` backup; automatic backups contain documents
and figures too. A restore extracts everything first, then replaces `documents/` and
`observations/` with the archive's state and puts them back if replacing fails. Archives of
v1.2.2 and older hold neither, so existing files stay. Without a live database there is no
`pre-restore` backup, so existing documents and figures are then kept. Backups, restore and
migration share one process-wide lock. Retention: newest 5 archives, override
with `FOLIOSIMLAB_BACKUP_RETENTION`. Restore over a running server replaces
data in place; restart the app afterwards. No UI yet.

## Market data (implemented, `data/`)
Ports `MarketDataProvider` / `FxProvider` with `ProviderCapabilities`; CSV
adapter (`docs/data-import.md`). Bars and corporate actions are cached as
Parquet under `<data_dir>/market/` (`decimal128(20,8)`, rows carry provider,
fetched_at, source_ref) and read via DuckDB. `MarketStore.price_as_of` returns
`ok`/`stale`/`missing`, never interpolated. Among providers on one day the most
recently fetched bar wins (equal fetch times: the last provider id). Code that
looks up many days (simulation run, performance request) reads through
`MarketStore.cached()`: each instrument's bars and actions are read once and
later lookups are answered from memory. Such a view lives for one run or request
only, so the next one sees newly written data. Instrument master and provider
error log live in SQLite (migration 0003). `GET /api/data/status` reports last
bar, staleness, gaps and errors per instrument plus ECB FX freshness. Adapters:
Yahoo (`yfinance`) and ECB FX, see `docs/data-sources.md`. Not yet modelled: exchange
calendars (gaps use a calendar-day threshold) and `available_at` filtering of
bars.

## Point-in-time observations (implemented, `data/observations.py`)
`Observation` (`ports.py`): entity id, field, value (`Decimal` or text), unit,
`observed_at`, `available_at`, source, source_ref, fetched_at (all timestamps
timezone-aware, stored UTC). `FundamentalProvider.observations(entity, start,
end)` returns all known revisions. `ObservationStore.append` writes an
immutable Parquet segment under `<data_dir>/observations/`; nothing is
rewritten. A restatement is a row with the same `observed_at` and a later
`available_at`. `as_of(entity, field, decision_time, max_age=None)` queries via
DuckDB, sees only rows with `available_at <= decision_time`, picks the latest
`observed_at` and its latest revision, and returns `ok`/`stale`/`missing`
(stale: older than `max_age`); values are never interpolated.

## Feature snapshots (implemented, `research/features.py`)
Features are `(name, inputs, function, version)` computed per instrument and
decision date. Decision time is the end of the decision date (UTC): bars with
`day <= date` and observations with `available_at <= decision time` are
visible, nothing later (bars have no `available_at` yet). Initial features:
trailing returns 1/3/6/12 months, 12-1 momentum, 60-day volatility (sample
std of 60 daily simple returns, not annualised), 12-month max drawdown,
trailing-12-month dividend yield (raw dividends / latest raw close; `missing`
with no dividend data or a split in the window) and `ocf_margin` (operating
cash flow / revenue of the same period, observations only). Price features use
`close * adj_factor`; reference prices may be at most 5 calendar days old.
Anything that cannot be computed is a row with `status = missing` and a
`reason`, never filled. Values are `Decimal`, rounded half-even to 12 places
(`decimal128(38,12)`).

`build_snapshot(data_dir, universe, dates, feature_set)` writes
`<data_dir>/features/<snapshot_id>.parquet` plus `<snapshot_id>.manifest.json`
(feature versions, per-instrument SHA-256 input fingerprints of bars, corporate
actions and the observations read, code version). `snapshot_id` is the SHA-256
of the canonical rows and feature name/version pairs, so identical inputs give
the identical id; an existing snapshot is never rewritten. `read_snapshot`
reads through DuckDB. CLI: `foliosimlab research features build --config
<yaml|json>` with `universe`, `dates` (list or `{start, end, step_days}`) and
optional `features`. A walk-forward config may name a snapshot with
`feature_snapshot: <id>`: the run calls `verify_snapshot` (manifest matches the
Parquet rows, rows still hash to the id) and stops with an error if the
snapshot is missing or altered. The id is part of the spec and so of
`config_hash`; the report and every fold carry `snapshot_id` and the
feature name/version list (`REPORT_VERSION` 3).

FRED/ALFRED macro series (`data/macro_fred.py`, key in `<data_dir>/secrets/fred_api_key`)
land in the same store as `macro:fred:<series>`, one row per vintage; see
`docs/data-sources.md`.

ESEF/iXBRL fundamentals (`data/esef.py`) are parsed by Arelle (no own XBRL engine) and land
in the same store as IFRS fields of the issuer's entity id. `available_at` is the source's
publication time (filings.xbrl.org `date_added`) or explicit, never the period end;
restatements are later revisions.

## Ledger (implemented)
- `core/` is pure: `Money`, `Instrument`, `Portfolio`, the ten immutable event
  types (`events.py`) and `LedgerState` (`ledger.py`), a deterministic fold
  over events: cash per currency, FIFO tax lots (partial sells, split
  adjustment, cost basis preserved), realised P/L per consumed lot.
- Rounding: cent amounts round half-even; a partial sell takes
  `round(lot.cost * taken / lot.quantity)`, the last lot of a sell takes the
  remainder, so cost and proceeds reconcile to the cent. A `Fee` with an
  `instrument_id` that follows an order of the same instrument (only tax events
  in between) belongs to it: a buy fee is added to the lot cost
  (§ 20 Abs. 4 Satz 1 EStG, BMF "Einzelfragen zur Abgeltungsteuer" Rz. 92 f.), a
  sell fee reduces the proceeds of the consumed lots pro rata (cents half-even,
  remainder on the last lot). Fees without instrument (custody) are cash-only
  (§ 20 Abs. 9 EStG). No schema change: state is rebuilt by replay.
- Invariants (violation raises `LedgerError`, the whole `record()` batch is
  rolled back): no negative cash unless `Portfolio.allow_negative_cash`, no
  selling more than held (hence no shorting), cent-exact positive amounts,
  gap-free sequence, non-decreasing `event_time`, known instruments.
- Persistence (migration `0002`): `ledger_event` is append-only (SQLite
  triggers reject UPDATE/DELETE); `ledger_cash`, `ledger_lot`,
  `ledger_realised` are derived (money as integer cents) and updated in the
  same transaction as the events. `LedgerService.rebuild()` recomputes them
  by replay and equals the incremental state.
- API: `LedgerService.record(events)`, `state(portfolio_id, as_of)` (latest
  from derived tables, historical by replay), `events()`, `rebuild()`.

## Existing depot (opening positions, #256)

- `SimConfig.opening_positions` (instrument, quantity, average cost, optional acquisition date,
  `tradable`, `manual_price`); omitted from stored configs without one, so older portfolios are
  unchanged and no migration is needed. API/MCP take ISINs (`opening_positions` or
  `opening_csv`) and resolve them against the instrument master; the instruments are added to
  `instruments`. `POST /api/opening-positions/csv` only parses, for the form.
- The first clock day books one `TransferIn` per position before start capital, corporate actions
  and orders: quantity, `cost` = quantity × average cost (cents half-even), `value` = quantity ×
  price of that day. It creates one FIFO lot and moves no cash. An unknown acquisition date
  counts as 31 December of the year before the booking. The price of a tradable position is the
  close of that day, else (exchange closed) the latest earlier one within 5 days; never a later
  one. It is restated per share as held before the start date, because a split from the start
  date on is applied to the quantity right after. The decision names it
  (`price_date`). Without such a close the step stops
  (`sim.opening_price_missing:<id>:<day>`); nothing is booked.
- A run that has no clock day at all from the start date on (no bars, or only earlier ones)
  fails with `sim.opening_no_trading_day:<start>` instead of ending as done; a later run with
  data books the opening. The scheduler reports this as waiting until 5 days after the start date
  (weekends and holidays; there is no exchange calendar), afterwards as failed.
  Quantities are those held before the start date's corporate actions.
- `value` is an external inflow in TWR, XIRR and the crisis index: the take-over is not
  performance, and unrealised gains from before it are not part of the returns.
- Tax: a later sale deducts the average cost. Flags: `opening_cost_basis_averaged`,
  `opening_acquisition_date_unknown`, for funds `opening_prior_vorabpauschale_not_modelled`
  (earlier Vorabpauschalen and distributions), `pre_2009_acquisition_not_modelled`,
  `pre_2018_fund_taxation_not_modelled`. Loss pots and used allowance are not entered.
- Not tradable (`sim/opening.py:price_at`): never bought or sold by strategies, dividend
  reinvestment (reason `not_tradable`) or withdrawals (a plan that could only be paid from them
  ends in `shortfall`). Valued at the manual price (may be 0), else the last known close however
  old, divided by later splits; with neither, unpriced. Corporate actions (e.g. a delisting)
  still apply; shares received through them are not locked. Net liquidation value keeps them at
  carrying value without a sale (`performance.not_tradable_not_liquidated`), the projection
  treats them as sellable (flagged), optimisation leaves them out, and a fund without year
  prices gets `vorabpauschale_not_modelled` instead of stopping the run.
- Benchmarks in the comparison report start with the depot's value in cash (no latent gains).
  Strategy-variant evaluation is refused (`variants.opening_positions_not_modelled`).

## Carried-forward closes and splits (#270)
`sim/opening.py:price_at` is the one valuation price of a position (simulation, holdings, risk,
net liquidation value, projection, optimiser). A close before a split's ex-date that is carried to
a later day is divided by the split ratio, so it matches that day's share count; a close on or
after the ex-date is not adjusted.

A split that the quantities of a day do not count is not applied either (`sim.opening.Splits`,
the one rule for holdings, risk, optimiser, projection, net liquidation value and the stored-day
check, #279): a split from the start date on without a split event up to that day (booked
later, or brought by a data update and not booked yet). A split before the start date of a
taken-over depot is already in its quantities. Purchases need a price of their day, so shares
bought after an ex-date never get an earlier close. The simulator's replays use
`ActionBook.unbooked_splits`.

Snapshots stored by v1.2.0 and older are not rewritten. `api/performance.py` detects the
wrong ones on reading (`sim.opening.StoredSplitCheck`, #273): the latest close is older than
the day, a split booked in the ledger lies in between, and the stored positions value equals
the valuation with the unadjusted close and not the current one. Positions not tradable were
always adjusted. Days whose value matches neither (market data changed) are not flagged.
On a flagged day the net liquidation value starts from the correct positions value (#279).

The same check serves the other readers of stored totals (#275):
- **Drawdown rule.** `Simulator._portfolio_index` rebuilds the time-weighted index with the
  correct value of an affected day, only for portfolios with a `portfolio_drawdown` rule. A false
  `act` ends with an ordinary `resolved` record on the next simulated day; stored rows, events
  and earlier decisions stay. `split_totals_from` in the `sim_portfolio.config` JSON holds the
  first day decided this way, so a counterfactual replays earlier days with the stored values.
- **Reports.** Comparison report (JSON `split_closed_day` per portfolio, UI, Markdown, HTML),
  overview page and counterfactual result (`split_closed_day`) name the affected days; their
  figures stay as stored.
- The withdrawal report and the projection are shown on the portfolio page under its notice.

Limit: a day whose market data changed since it was stored is not recognised, neither for the
notices nor for the drawdown rule.

## Tax and fee engine v1 (`tax/`)
- `rules.py`: `rules_for(year)` — rules versioned per tax year (2009–2027;
  later years reuse the latest rules and are flagged). 25 % KapESt, 5.5 %
  Soli, KiSt 0/8/9 % via the § 32d(1) EStG formula `e / (4 + k)`,
  Sparer-Pauschbetrag 801/1602 € (≤ 2022) and 1000/2000 € (≥ 2023),
  Teilfreistellung (InvStG § 20: equity 30 %, mixed 15 %, real estate
  60 %/80 %, other 0 %; from 2018). Each constant cites its source.
- `engine.py`: `TaxEngine.process(event)` takes the tax-free ledger events in
  order, replays them through `LedgerState` (FIFO realised lots) and returns
  `TaxPaid`/`TaxRefund` events (one per component `kapest`/`soli`/`kist`,
  sequence 0, `causation_id` = causing event) that bring the year's tax to the
  cumulative liability. Stock losses offset only stock gains, other losses
  offset everything (§ 20(6) EStG); loss pots carry across years, the
  allowance resets at the year change. Tax year = calendar year of `event_time`.
- Foreign withholding (`withholding.py`, versioned per-country rule data with
  sources; starter-universe countries only): the simulator books the source
  country's withholding on stock dividends (`DividendPaid` gross/withholding/net,
  country from `Instrument.dividend_country`, set in `starter.yaml`). The tax
  engine credits min(withheld, treaty rate x gross, German tax on the dividend)
  (at most 25 % of it) per § 32d(5) EStG into a per-year credit pot q that enters the
  cumulative KapESt `(e - 4q) / (4 + k)` (§ 32d(1) Satz 4, § 43a(3) EStG; Soli/KiSt
  follow). Dividends on days simulated before #235 keep the full deduction
  (`credit_rules_from` in `sim_portfolio.config`, the day after the last one then
  simulated), so replay equals the ledger; unused credit lapses at year end,
  excess over the treaty rate is not refunded (flagged). Unknown country and
  withholding inside funds stay flagged and uncredited.
- Flags (`TaxFlag`, queryable by event sequence or code, UI key
  `tax.flag.<code>`): Vorabpauschale without fund prices or Basiszins,
  withholding-tax credit (unknown country, funds), withholding refund (above
  treaty rate), pre-2018 fund
  taxation, order fees that cannot be attributed to an order, unknown fund type, extrapolated
  rules. Non-EUR amounts raise `TaxNotModelled` (no FX in v1).
- Vorabpauschale (§ 18 InvStG, `rules.BASISZINS` per year with the BMF letter
  cited): on the first event/trading day of a year (`TaxEngine.start_day`) the
  previous year's amount is computed per fund lot from `fund_prices` (first and
  last close of the year; a first close dated after 10 January is flagged
  `vorabpauschale_start_price_late` with instrument and calculation year and listed in
  the performance response's `tax_notices`, #302), after Teilfreistellung added to the open year's
  income and recorded on the lot (`_taxed`); a sale subtracts it from the gain
  (§ 19 Abs. 1). Missing prices stop the step (`TaxNotModelled`).
- Booked Vorabpauschale (#304): the calculation is returned as one `Vorabpauschale`
  ledger event per fund and year (amount per lot, also 0; start and end price and
  the start price's date; no cash effect). A replay (`Simulator.advance`, the
  performance view) applies these events (`TaxEngine(booked=...)`) through the same
  code as the booking and reads no prices, so later prices change neither the tax
  state nor the #302 notice. Years booked up to v1.2.4 have no event; they are
  recalculated from the closes the booking run saw (`sim.basis`, stored since
  #246), else from the cache as it is (`sim.engine.booked_fund_prices`).
  Corporate actions are not part of that basis.
- Tax on the Vorabpauschale above the free cash (#249): no money flows with the
  Vorabpauschale, so the investor has to provide the shortfall (§ 44 Abs. 1
  Satz 7 EStG, applied by § 44 Abs. 1b EStG). The simulation books the missing
  amount, no more, as a `Deposit` from outside (`causation_id`
  `tax_shortfall:<day>`) before the `TaxPaid` events, with a `tax_shortfall`
  decision. It is an external flow in TWR/XIRR, not a return; nothing is sold
  and no overdraft is used. Not simulated: the investor not paying, which the
  paying agent reports to the tax office (§ 44 Abs. 1 Satz 10-11).
- Real depot (#404): the broker debits that tax, so from calendar year 2026 on
  (`tax.engine.BROKER_DEBIT_FROM`) the engine books only the `Vorabpauschale`
  records, no tax event and no `tax_shortfall` (`broker_debits_vorab`). The
  debit is "erwartet" until `RealBookings.record_vorab` books the broker's
  amount (0 = not debited) as `TaxPaid` with source `real` and causation
  `<pid>:vorabpauschale:<year>`, plus a real `Deposit` for missing cash, which
  only the unchanged-depot alternative mirrors (#402). A later loss never refunds the part
  that was not debited. A year already booked as an estimate (upgrade after
  January) keeps it until a debit is recorded, which replaces it. The card and
  the Telegram message come from `app/vorabpauschale_forecast.py`: the same
  `TaxEngine._assess` with the last close (at most 14 days old) as year-end
  price; tax with the full Sparer-Pauschbetrag of the following year and with a
  Freistellungsauftrag of 0 here; the cash check uses the latter. Dedup of the
  messages: setting `vorabpauschale_notified`. An expected debit is also an open
  item (#401 list and `expected_vorab` of the summary). The forecast counts
  unconfirmed distributions as the booking does. A fund that cannot be
  calculated (also one whose year is booked from a start price after 10 January)
  stays "nicht modelliert" and outside the sums; its year awaits the debit even
  with a booked 0 (`tax.engine.vorab_awaits_debit`). No schema change.
- Yearly tax report of a real depot (#405, `app/tax_year.py`): derived, never
  stored: a replay of the ledger up to 31 December through `TaxEngine`; gains
  and losses per pot come from `TaxEngine.sale_log` (what each sold lot added).
  `app/tax_year_text.py` renders HTML, CSV (`GET
  /api/portfolios/{id}/tax-year/{year}/export?format=html|csv`) and the Telegram
  text; the depot response carries it as `tax_year`, MCP as `tax_year_report`.
  A figure is `broker` only for amounts the investor entered; a sum of German
  taxes only if the KapESt of every sale and payment in it was entered. January messages
  are deduplicated in the setting `tax_year_notified`. The Freistellungsauftrag
  confirmed per year (`POST .../tax-year/{year}/allowance`, setting
  `allowance_confirmed`) reaches the engine as `TaxProfile.allowance_by_year`
  through `Simulator.config`; the estimates of that year are settled again
  (409 `sim.job_running` while the depot or an alternative runs). The card
  reopens the amount at any time of the year. No
  schema change.
- Splits and duplicate providers: `data.ports.effective_actions` collapses
  stored corporate actions to one per (ex-date, kind), smallest provider id
  first; the clock, `fund_prices`, the strategy price history and the
  dividend-yield feature all use it. The start value is adjusted only for splits
  after the day of the start price, and a `Split` event restates the year's
  distributions per unit. Years settled by v1.1.5 or older keep the old
  calculation on replay (`split_rules_from` in the `sim_portfolio.config` JSON,
  written by the first `advance`), so a later sale deducts what was taxed.
- `fees.py`: `FeeProfile` (flat, percent with min/max, savings-plan fee, free
  savings plans) and three *example* profiles (`neobroker`, `direktbank`,
  `filialbank`) with invented values, not real broker prices.

## Simulation engine (implemented, `sim/`)
- One engine for backtest and forward continuation: `Simulator.advance(pid, to)`
  walks the clock days after the portfolio's `last_day` (`backtest` is an
  `advance` to an end date; `to=None` runs to the latest bar, paper trading).
  Portfolios are never reset; later calls append. The clock (`sim.clock.Clock`) is the union of
  the bar days of the configured instruments and of the received shares the portfolio holds;
  an instrument without a bar on a day cannot trade that day. A share that is about to be
  handed out (parent held, action not rejected) counts from the ex-date, so the spin-off or
  merger is applied even if the old share no longer trades. The next day is therefore decided
  after each day; the progress total can change during a run. On a day on which only a
  received share trades, a holding whose last price is older than the staleness limit is
  unpriced (`price_missing`), as on any other day; no price is filled in.
- Setup (`SimConfig`, JSON in `sim_portfolio`, migration `0004`): instruments,
  start date/capital, monthly savings (amount, day clamped to the month end,
  paid on the next clock day, missed months catch up), dividend mode
  (`reinvest` / `payout` as `Withdrawal` / `split` share), example broker fee
  profile, tax profile, strategy spec, optional `max_position_weight`
  guardrail. `execution=next_open` raises `SimNotModelled` (bars have no opens).
- Per day: start capital and savings deposits → splits, spin-offs, then dividends
  (gross = quantity × per-share value, tax via `TaxEngine`, mode applied to the
  net), then position-ending delistings and cash mergers and stock-for-stock mergers
  (`SpinOff`, `StockMerger`, `Delisting`, `CashMerger` events; tax rules in the `tax/engine.py` docstring). Shares handed out by a spin-off or stock merger usually belong to no
  configuration: the instrument is taken from the instrument master and added to the ledger when
  the action is applied. Unknown instruments, unsupported types and non-EUR ones reject the action
  visibly (`child_instrument_unknown` / `new_instrument_unknown`,
  `instrument_type_not_modelled`, `currency_not_modelled`) → `Strategy.observe/propose/explain` (`strategy/`) → guardrails (universe, EUR
  only, no shorting, cash, configurable limits, see below) → execution
  at the raw close of the day with fees (fractional quantities down to 1e-6) →
  tax settlement. Only a bar *on* the day is tradable: a stale or missing price
  rejects the order with `price_stale` / `price_missing`; nothing is
  interpolated. Events, decision records (`decision`, append-only, reason keys
  `sim.reason.<key>`) and a `valuation_snapshot` are stored in one transaction
  per day (`LedgerService.record(..., within=...)`).
- Late corporate actions (`sim/actions.py`, #241): an action that reaches the store after
  its ex-date was simulated is booked on the current clock day, with that day's tax. If the
  update brings no new clock day (same-day retry, weekend), `advance` books it on the last
  simulated day, after that day's orders, and renews that day's valuation snapshot; the
  record's `after_close` numbers these runs per day, so a replay books the same batches in the
  same order. It is
  *handled* once a ledger event or decision record names its instrument, ex-date and kind
  (`data_ref` `action:<provider>:<instrument>:<ex-date>:<kind>`), whatever the provider;
  rejected actions count. Entitlement follows the ex-date: units held before it, replayed
  from the ledger, in the share units of that day. A late split or spin-off carries
  `acquired_before`, so lots bought since are untouched; a late `DividendPaid` carries
  `acquired_before` and `per_unit` for the fund distribution per lot (§ 18 Abs. 1 InvStG;
  flag `late_distribution_year_not_modelled` if the ex-date lies in an earlier year).
  Rejected where the ledger cannot express it: a split after shares were sold or exchanged
  (`late_split_position_changed`), another structural action after the position changed
  (`late_action_position_changed`; purchases do not block a spin-off). Shares received
  through a merger or spin-off into the instrument on or after the ex-date also reject
  both: their lots keep the older acquisition date, so `acquired_before` cannot exclude
  them. A late merger or spin-off is rejected (`late_action_received_share_changed`) if the
  share it hands out has a split, spin-off, merger or delisting in the market store from the
  ex-date on: its ratio counts units before that action, also while the share was not held.
  Dividends of the received share already booked without the new shares are listed on the
  record (`received_share_dividends`) and not corrected. A replay ignores actions that were
  not yet booked on that day. `tests/test_late_action_pairs.py` compares every pair of
  actions with the on-time run. A late fund distribution skips lots received that way for the
  Vorabpauschale. Every late booking has a decision record with `ex_date` and
  `booking: late`; a late split also lists dividends already booked without it. Apart from
  that last day, valuations of days already simulated stay as they are. Portfolios simulated by earlier versions book nothing late for ex-dates up to their
  last day (`late_actions_from` in `sim_portfolio.config`, no schema change). The
  counterfactual replay books each action on the day the original did.
- Savings plans per instrument (`SimConfig.savings_plans`, #258): each plan has a stable id,
  instrument, amount, day of month, first month, optional last month and one optional pause
  interval (months inclusive; paused months are not caught up). They exclude `savings_amount`,
  which the strategy allocates. On a plan's due day the engine books a `Deposit`
  (`causation_id` `savings:<id>:<YYYY-MM>`, also on its `Buy`/`Fee`) and buys the instrument on
  savings-plan terms; the decision record (`savings_plan`) names plan and month. Order of a day:
  deposits, corporate actions, withdrawals (which leave the day's instalments alone), crisis
  rules, plan buys, strategy. Guardrails and a crisis pause apply to plan buys; a rejected buy
  leaves the cash, which the strategy may then invest as a normal order.
- Changes are immutable rows in `savings_plan_version` (separate from strategy versions, so a
  counterfactual keeps the investor's cashflows). A version pays only what falls due from its
  `effective_from` (the day after `last_day`) on; ids are never reused. A month already paid by the
  single `savings_amount` (`savings:<YYYY-MM>`) is not paid again by a plan that replaces it. A version may add an
  instrument, which joins the universe and the clock from that day. A portfolio without rows
  behaves as before. A passive benchmark receives the same instalments, split by its weights.
- Fee terms: `savings_plan_*`/`free_savings_plans` price ETF and fund plans;
  `stock_savings_plan_*` (optional) replaces them for equities; `venue_fee` is added to every
  single order (buy, sell, liquidation) but not to savings plans; `stock_reinvest_*` (optional)
  replaces the single-order price of an equity dividend reinvestment. Unset terms price as
  before and are left out of the stored snapshot.
- Fee conditions (`split_savings`, `strategy/base.py`; rules in
  `docs/strategies.md`): only the instalment(s) booked that day are bought as
  savings plan; other cash is a second order with its own `Fee`, so each fee
  stays with its lot (§ 20 Abs. 4 EStG). Buy decision records carry
  `execution` (`savings_plan` | `order`); older records have no such key. Days simulated
  before #242 keep one order per buy on replay (`order_rules_from` in the
  `sim_portfolio.config` JSON, written by the first `advance`, carried into counterfactual
  forks), also for an alternative strategy that starts before that day.
- Withdrawal plan (`SimConfig.withdrawal`: `amount` EUR/month > 0, `day` 1..31 clamped
  like savings, `start`/optional `end` as `YYYY-MM`; JSON in `sim_portfolio`, old configs
  without the key load unchanged, no schema change). On the due clock day, after
  corporate actions and before the strategy, free cash pays first. If short, holdings are
  sold pro rata to market value (largest sale first, quantities rounded up to 1e-6) so
  that after sell fees **and** the tax settlement of these sales (`TaxEngine`: FIFO gains,
  Teilfreistellung, allowance, loss pots; § 20 Abs. 2 und 4, § 32d EStG, § 20 InvStG) cash
  covers the amount: the gross sale value is raised by the remaining deficit and the
  sales are replayed on a deep copy of ledger state and tax engine (dry run) until covered
  (at most 25 rounds, else the step stops with `withdrawal_gross_up_failed`).
  No position is sold that would bring no more than its fee (#292), including the case that
  the tax withheld before the fee is booked leaves too little for it: such parts are left out,
  the smallest first, and the others raise the amount. A single remaining position sells more
  than needed to get over its fee (the rest stays as cash); if the others cannot cover the
  amount alone, every position that brings more than its fee is sold in full. The `withdrawal`
  record lists what was not sold in `left_out`. The result does not depend on instrument ids
  (ties: cost basis, then price). Days simulated before this rule keep pro-rata sales of every
  position (`sale_rules_from` in the `sim_portfolio.config` JSON, written by the first
  `advance`, carried into counterfactual forks). A `Withdrawal`
  with `causation_id` `withdrawal:YYYY-MM` is booked; missed months catch up. Decision
  records: `withdrawal_sale` per sale and one `withdrawal` (amount, paid, sales, fees,
  tax; reason `withdrawal_from_cash` / `withdrawal_sold_to_fund` / `withdrawal_shortfall`).
  A needed price that is stale or missing (or a non-EUR position) rejects the withdrawal
  for that day (`price_stale`, `price_missing`, `currency_not_modelled`; nothing
  interpolated) and it is retried on the next clock day. If the portfolio cannot fund the
  amount, everything that brings more than its fee is sold (the rest stays in the portfolio),
  the remaining cash is withdrawn, the record outcome is
  `shortfall` and later withdrawals are skipped (`GET /api/portfolios/{id}` →
  `withdrawal_status` `active` | `shortfall`, `null` without a plan). `ConfigIn.withdrawal`
  (also MCP `create_portfolio`) accepts the plan.
- Annual withdrawal report (#170, `perf/withdrawals.py`, `GET /api/portfolios/{id}/withdrawals`,
  MCP `get_withdrawal_report`): a pure function of the ledger events and `valuation_snapshot`,
  nothing stored. The engine stamps the sales of a plan withdrawal (`Sell`, `Fee`) with the
  withdrawal key as `causation_id`; the tax engine's `TaxPaid`/`TaxRefund` carry
  `<pid>:<sequence>` of the triggering event, which attributes taxes (net of refunds, per
  KapESt/Soli/KiSt) to the withdrawal. Per calendar year and in total: `net` (sum of
  `Withdrawal`), `gross = net + fees + taxes`, sales `proceeds`, `realised_gain` (FIFO lots after
  the sell fee, before Teilfreistellung/allowance), `rate = net / value at year start` (last
  snapshot of the previous year, else the first snapshot) and `end_value`. An unpriced snapshot
  gives no value and the flag `withdrawal.value_missing`. Sales booked before #170 carry no
  key and are not attributed. Portfolio detail shows it as "Entnahmen je Jahr".
  Modes (`withdrawal.mode`, default `fixed`, old configs load as `fixed`): `percent`
  (`rate` in (0, 100] % p.a., `amount` 0) pays `base * rate / 100 / 12`, cents half-even, per
  month. The base is the gross portfolio value (cash plus positions at the as-of close) on the
  first clock day of each year, in the plan's first year on the first clock day on or after
  the plan start day; it is stored as decision `withdrawal_base` (`year`, `base`, `as_of`) and
  reloaded on resume, so replay and continuation are deterministic. A stale/missing price or
  non-EUR position rejects the base (`withdrawal_base` `rejected`) and retries next day; only
  `executed` records give a base, the rejected ones stay in the decision log.
  `indexed` (`amount` > 0, `indexation` in [0, 100] % p.a., a user input, no inflation data is
  fetched) raises the amount each January after the start year by the rate, rounding to cents
  half-even at every step. Withdrawal records carry `mode`, `base`/`rate` or `indexation`
  and the resulting `amount`.
- Savings/start-capital deposits carry `causation_id` (`savings:YYYY-MM`,
  `start_capital`), so the engine rebuilds its progress and the tax state from
  the ledger by replay (`TaxEngine` now numbers its mirror state itself, so
  ledgers with interleaved tax events replay). Same inputs give an identical
  ledger (tested), also when a run is split into backtest + continuation.
- API: `POST /api/portfolios`, `POST /api/backtests` and
  `POST /api/portfolios/{id}/advance` (202, background job; one per portfolio),
  `GET /api/jobs/{id}` (`done_days`/`total_days`), `GET /api/portfolios/{id}`,
  `GET /api/portfolios/{id}/decisions`.
- Strategies (`strategy/`): `StrategyAgent` = `observe(ctx)` → `propose()` →
  `explain()`; strategies never write events and never see guardrails.
  Kinds: `passive` (world-ETF benchmark, buys with every cashflow),
  `core_satellite` (ETF core + equal-weight stocks, cashflow rebalancing
  first, optional band sells), `hybrid` (value + quality + 12-1 momentum
  ranking from price data only; minimum score advantage before a switch,
  raised by the unrealised-gain share × 26.375 % when `tax_aware`), plus the
  test strategies `hold` and `target_weights`. Config is versioned YAML
  (`version: 1`, see `docs/strategies.md`), accepted as `strategy_yaml` by the
  API and stored as parsed JSON; `kind@version` is the strategy reference.
  "Hold" is an explicit `Side.HOLD` proposal with a rationale.
- Hard guardrails (`SimConfig`, enforced in `Simulator` per order, whatever a
  strategy proposes; a violation rejects the order and logs
  `guardrail_*`): no short (`guardrail_no_short`), no leverage
  (`insufficient_cash`), `max_position_weight`, `max_single_stock_weight`,
  `max_direct_stock_allocation`, `min_cash_weight` (cash left after a buy),
  `max_monthly_turnover` (sold value per calendar month ÷ portfolio value).
- Decision records: besides one `proposal` record per order (outcome
  `executed`/`rejected`, linking its `strategy_decision`), every decision day
  stores a `strategy` record (outcome `decided`/`hold`) with `as_of`,
  `strategy_version`, `inputs`, `proposals`, `alternatives`, `chosen`,
  `rationale {key, params}` (i18n key `strategy.<kind>.<case>`) and
  `data_refs` (bars used). `GET /api/portfolios/{id}/decisions[?day=]`.
- Crisis rules (`strategy/crisis.py`, config in `strategy.crisis`, see
  `docs/strategies.md`): evaluated each step from point-in-time data before the
  strategy proposes; a `crisis` decision record on every level change
  (`observe`/`review`/`act`/`resolved`/`skipped`); only `act` alters that day's
  proposals (`pause_buys` → rejected `crisis_pause`, or `rebalance`). Tracking
  state is rebuilt from `valuation_snapshot`, ledger cashflows and the last
  crisis record, so chunked and one-shot runs are identical.
- Not modelled yet: non-EUR instruments (rejected `currency_not_modelled`;
  dividends in other currencies are recorded as rejected), exchange calendars,
  `available_at` filtering of bars.
- Own instruments (#257, `app/user_instruments.py`, `data/listings.py`; REST `/api/instruments`,
  `/api/instruments/suggest`, `/api/instruments/{id}/prices`, CLI `foliosimlab instruments`):
  rows of the instrument master with `user_added` (migration 0019), id = ISIN, always EUR.
  Data rules in [data sources](data-sources.md). A starter US share that switched from USD to its
  EUR listing stays foreign in portfolios created before (`legacy_currencies` in
  `sim_portfolio.config`), so they continue and replay unchanged.
- `core.instruments.simulatable` is the one rule for that limit: creating a
  portfolio or backtest with a non-EUR instrument (listed in `instruments` or
  named by the strategy) is a 422
  `sim.currency_not_modelled:<id>`; `/api/data/status` and MCP
  `list_instruments` expose it, and `PortfolioOut.not_simulatable` names such
  instruments in portfolios stored earlier.
- `strategy/inputs.py` is the one check for a strategy a user supplies: unknown
  keys, traded instruments outside the portfolio and unknown crisis benchmarks
  are rejected at creation (before anything is written), for new config versions,
  what-if strategies and variant grids. The engine uses `make_strategy` only, so
  stored configs are never re-judged and replay unchanged.

## Portfolio setup UI

The overview lists created simulation portfolios. Under Depots, the setup form
uses instruments with cached bars and the saved tax profile. It offers the
implemented hold, target-weight, passive, core-satellite and hybrid strategies;
a comparison creates passive and hybrid portfolios with matching settings. Creation does not run a
backtest. The chosen broker fee profile (shipped example or custom from
Settings) is snapshotted into the portfolio config at creation. Instruments
with `simulatable: false` are listed disabled.

## Risk API
`GET /api/portfolios/{id}/risk[?as_of=YYYY-MM-DD]` (`perf/risk.py`) returns position weights
(share of invested market value, cash excluded), top-1/3/5 concentration, the Herfindahl index
and currency and asset-type (equity/fund) splits as of the date, valued through `as_of` price
queries. Funds are one position in their fund currency, flagged `not_looked_through`. The
instrument master has no sector field, so sector exposure is reported as `unknown`; it is never
inferred. A position without a usable price yields `status: incomplete` and no weights.

## Projection API
`POST /api/portfolios/{id}/projection` (`perf/projection.py`; body: `target`, `years` 1-40,
`monthly_contribution`, optional `seed`, `paths`, `benchmark`) bootstraps the portfolio's
flow-neutral daily returns (TWR index) in overlapping 21-day blocks, one block per simulated
month, with a savings contribution at each month end. It returns monthly 5/25/50/75/95
percentile paths (nearest rank) and the share of paths ending at or above the target. The seed
makes it deterministic; a constant return reproduces the closed-form annuity value. With fewer
than 252 daily returns the optional `benchmark` instrument's history is used and marked
(`return_source: benchmark`, price-only when adjustment factors are missing); without it the
status is `insufficient_history` and nothing is invented. Taxes, fees and inflation are
reported as `not_modelled`. The UI labels it a projection, not a forecast.

Withdrawals (#171): optional `monthly_withdrawal` (>= 0), `withdrawal_start_month` (0..horizon
months, else 422) and `indexation` (% p.a., user input, default 0, applied after every 12
withdrawal months). Per path and month `V <- V * g + c - w`; contributions stop when the
withdrawals start. A path with `V * g - w <= 0` is depleted (value 0, month recorded). The
response adds `success_probability` (paths never depleted) and `depletion_month` (5/25/50th
percentile by nearest rank, `null` = not depleted within the horizon; the median is the
Reichweite). Without a withdrawal results are unchanged. The MCP tool `project_portfolio` exposes
the same projection.

Tax on withdrawals (#172): `tax_model: "gain_share"` (optional, default off = identical results).
Per path the cost basis `B` starts at the portfolio's FIFO lot costs plus cash and grows with
contributions. A gross sale `s` at grown value `V` realises `s * max(V - B, 0) / V` and reduces
`B` proportionally. The taxable share after Teilfreistellung (§ 20 InvStG, weighted by the market
value of the current fund types; stocks and unknown fund types 0) minus the remaining
Sparer-Pauschbetrag of the projected calendar year (§ 20 Abs. 9 EStG; profile of the portfolio
config; full allowance at the start of every year, year-to-date usage is not read) is taxed with
`KapESt/(1 + KapESt*k) * (1 + Soli + k)` (§ 32d EStG, same formula as `tax/engine.py`; rules
via `tax/rules.py`, years after the table reuse the latest). Sales are grossed up in closed form so
the net withdrawal is paid: `s = w` if `h*w <= A`, else `s = (w - tau*A) / (1 - tau*h)`. The
response carries `tax_model`, `tax_flags` (`vorabpauschale_not_modelled`, `loss_pots_simplified`,
`rules_extrapolated`, `fund_type_unknown`), `tax_paid_median` and `not_modelled` without `taxes`.
Foreign-currency lots or a missing price give `status: tax_not_modelled` (nothing approximated).

Portfolio returns that are not daily (see `perf/` above) are not used: the answer is
`status: prices_not_daily` with `steps_per_year`, `return_source` and `benchmark`, because a
block of 21 weekly returns is not a month. A given benchmark is used instead if its own prices
are daily.

## Portfolio optimisation (`perf/optimise.py`, `app/optimise_service.py`)
`POST /api/portfolios/{id}/optimise` (body: `objective` `min_variance` | `mean_variance`,
optional `as_of`, `risk_aversion` > 0, `max_weight`, `type_bounds` {`equity`|`fund`: [min, max]},
`lookback`) and `foliosimlab research optimise --portfolio ID --objective ... --as-of DATE`
return target weights, annualised expected volatility and an informational trade list against
the current holdings (invested value, cash excluded). It is a research/suggestion tool: it never
creates ledger events or orders.
- Universe: the instruments of the portfolio config. Long-only, fully invested, weight cap per
  position, optional bounds per asset type. Infeasible constraints give `optimise.infeasible`
  (HTTP 422); nothing is relaxed.
- Inputs: daily returns from bars dated on/before `as_of` (adjusted closes if every bar has a
  factor, else raw closes, flagged `price_return_only`), on the dates common to all instruments;
  at most `lookback` returns (default 756); fewer than 60 stop with `insufficient_history`.
- Covariance: Ledoit-Wolf shrinkage towards `mu * I` (formula and source in the module
  docstring). Mean-variance uses the historical mean return, which is noisy and not a forecast
  (`expected_returns: historical_mean`). Taxes, fees, FX and liquidity are `not_modelled`;
  trade amounts are given only when all involved instruments share one currency.
- Solver and licences: CVXPY 1.9 (Apache-2.0) with Clarabel (Apache-2.0, used here); its
  other dependencies OSQP (Apache-2.0), SCS (MIT), qdldl (Apache-2.0), HiGHS/highspy (MIT) and
  sparsediffpy (Apache-2.0) are compatible with EUPL-1.2. Bundle size: installing the extra adds
  about 225 MB on Linux x64 (measured in the venv; mostly SCS and sparsediffpy, which each ship
  an OpenBLAS copy), so like LightGBM it is the optional extra `optimise`
  (`pip install foliosimlab[optimise]`) and not part of the default desktop bundle; without it
  the endpoint answers `optimise.solver_missing`.

## Counterfactual engine (`sim/counterfactual.py`)
`fork(engine, store, pid, fork_date, alternative)` copies instruments, ledger events,
decision records and valuation snapshots of the days *before* `fork_date` (and the
config versions, see below) into an in-memory SQLite branch (own migrated schema), rebuilds
the derived ledger state by replay and runs the ordinary `Simulator` from `fork_date` to the
original `last_day`. Market data is shared read-only (as-of queries); the original database is
only read. Replaying the original versions reproduces the original ledger, decisions and
snapshots exactly (the engine is deterministic; tested).

Prices (`sim/basis.py`, #246): the market cache is not point-in-time, so every `advance` stores
in `sim_price_basis` (migration 0017, per portfolio and instrument) each close it could read,
with the first clock day of the first run that read it (for late actions booked without a new
clock day: the last day and the batch number); corrected closes are appended. All
alternatives read through `ReplayStore`: a replayed day sees only what its run had seen, so a
price that arrived late, or a correction, does not reach back, and the tax state is rebuilt
where a later run did so. Portfolios simulated up to version 1.1.6 have no record of what was
read then: for those days the replay uses the cache as it is now and can differ from the
ledger if a price arrived late. Recording starts with their next simulated day.

Alternatives: `replay`; `hold` (do nothing: strategy `hold` from the fork, savings and
dividends still follow the portfolio configuration); `strategy` (a strategy spec);
`version` (strategy and guardrails of a recorded config version); `skip` (the original path
but one executed order decision is rejected with reason `counterfactual_skipped`; the
fork date defaults to that decision's day). Config versions effective on/after the fork are
dropped for `hold`/`strategy`/`version` and replaced by one version effective from the fork.

Result: `actual` and `counterfactual` summaries (final value and the metrics of
`perf.compare.portfolio_metrics`, the same function behind the performance API), `deltas`
(counterfactual minus actual: `twr`, `xirr`, `max_drawdown`, `taxes`, `fees`, `dividends`,
`final_value`; `null` where a side is not computable) and `diverging_decisions` (orders only
one path made, per day). Metrics span the whole history; the shared part before the fork
cancels in the deltas. Interfaces: `foliosimlab sim counterfactual --portfolio ID
--alternative replay|hold|strategy|version|skip [--fork-date D] [--strategy FILE.yaml]
[--version N] [--decision ID]`, `POST /api/portfolios/{id}/counterfactual`
(`{"alternative": {"kind": ...}, "fork_date": "YYYY-MM-DD", "risk_free": "0"}`), MCP tool
`run_counterfactual`. Errors are message keys (`counterfactual.*`). A what-if simulation,
not investment advice.

## Shadow alternatives of a real depot (`app/shadows.py`, `api/alternatives.py`, #367)
"Alternativen mitlaufen lassen" copies a real depot's opening state into new simulated portfolios
that start on its take-over day: positions with cost and acquisition date, start capital,
savings plans (all versions), withdrawal plan, dividend mode, fee and tax profile; guardrails are
dropped. Same cashflows and conditions, one decision made differently:

- `keep`: the depot's own strategy, nothing sold.
- `switch:<benchmark id>@<version>`: strategy `switch` (`strategy/base.py`): the first step sells all
  tradable positions outside the benchmark (`Proposal.share` lets the engine size the buy from the
  cash left after the sales' fee and tax), then invests that cash in the benchmark's weights; the
  savings plans are redirected to the benchmark (`perf.compare.redirect_plans`). The default
  benchmark is `msci-world` of `research/benchmarks.yaml` (registered when first used).

- `rebalance`: strategy `rebalance` (`strategy/base.py`): target weights from the opening state
  (each tradable position's share of their value at the take-over close, six decimals) or entered
  (`weights` in the request, summing to 1, instruments of the depot). A day on which any weighted
  position is more than the band (5 percentage points) off its weight sells the excess of the
  overweight positions (fee, FIFO tax and Teilfreistellung as for any sale) and buys the
  underweight ones with the cash left (`Proposal.share`); within the band new money is invested
  towards the weights. A weighted instrument without a price that day stops the rebalancing.
- `hybrid:<benchmark id>@<version>`: strategy `hybrid` (`strategy/agents.py`) with the benchmark's
  single instrument as core and the depot's stocks as universe (`alternatives.hybrid_no_stocks`
  if there is none); the savings plans stay as they are, so the cashflows are identical to the
  depot's.

`rebalance` and `hybrid` are *strategy shadows*: the strategy is chosen on the day of creation, so
the days between the take-over and then are known in hindsight. `GET` marks this with
`in_sample_until` (the creation day; `null` if created on the take-over day, then all of it is
out-of-sample and for the other alternatives); the depot page prints it per row.

The link is table `portfolio_shadow` (migration 0022: shadow id, depot id, alternative key;
unique per depot and alternative, at most `shadows.LIMIT` = 4 per depot). A shadow is an ordinary
portfolio of kind `simulation`: the daily run advances it (`active_ids(shadows=True)`), the
overview, the depot list, messages and the MCP list leave it out (`shadow_of` in
`GET /api/portfolios/{id}`), deleting the depot deletes its shadows. The comparison report names a
depot's shadows with `conditions.identical = true` (a switch's redirected instalments count as the
same cashflows). Creation refuses a switch whose target has no price on the take-over day
(`alternatives.prices_missing:<id>`).

**One Simulator per job** (#432): a run keeps its price view on the `Simulator` instance, so
every background job builds its own. `shadows.rebuild_once` discards the stored runs of all
alternatives once, because a run stored before does not show whether it read another job's view.

**Identical prices** (#422): up to the depot's last day a shadow's run reads the depot's price
basis (`sim.basis.follow`): a close that arrived or was corrected after the depot simulated a day
does not reach the shadow's value of that day. Closes the depot's runs have not seen are recorded
as found after its last day; later days read the current cache. A shadow that read another close
than the depot (simulated by an earlier version, or ahead of the depot) is reset by
`sync_cashflows` (`sim.basis.read_other_closes`).

**Identical cashflows** (#392, #402): a shadow receives money only when the depot does. Bookings
reach a shadow as `causation_id = mirror:<source sequence>` (`Simulator.mirrored_flows`):

- every shadow: real `Deposit` / `Withdrawal` (not reversed, from the start day on; a deposit is
  invested by its own rules, a withdrawal is paid from cash or by its own sales, decision kind
  `withdrawal`, `mode = real`) and real savings-plan executions;
- its own plan instalments are not paid in while the depot only expects them
  (`Simulator.unfunded_instalments`); the confirmed execution brings the money, and the shadow
  buys with it (`switch`: split by the benchmark weights);
- an auto-confirming depot books instalments itself; a broker execution entered afterwards replaces
  its simulated purchase while the simulated deposit stays (`Simulator.replaced_instalments`). The
  shadow is paid that deposit but places no order of its own: `keep` copies the broker's purchase,
  the others buy with it once, at most with the cash they have (also benchmarks);
- only `keep` also takes the broker's purchase of an execution as it is, confirmed dividends (with
  the real taxes if it holds the same units at the ex-date, else the amount per unit), fees without
  a trade, position corrections and recorded Vorabpauschale debits. Like the depot it books no
  expected dividend and no Vorabpauschale tax itself. Sales and other purchases are never copied.

A position correction is taken over after that day's orders, since it corrects the holdings at the
end of its day. A later run takes nothing over twice: what a shadow already holds is read from `causation_id` or
`data_ref` of its events (`Simulator.mirrored_keys`) and from its decision records.

A booking changed on a day a shadow already simulated resets its run (events, decisions,
valuations; `portfolio_admin.reset_run`) and simulates it again from its start day
(`shadows.sync_cashflows`, after each real booking and before the daily run). The same reset heals
runs that booked money or income by themselves (from before #402), and runs of the unchanged depot
that hold a copy twice or rejected a booking they already hold (`shadows._copied_twice`). A booking a shadow cannot follow
(cash or units missing) is a `rejected` decision record, never a silent difference.

**Comparison report:** `POST /api/comparison` adds the running shadows of each chosen depot and,
if no benchmark is chosen, the default one. Added shadows never change the period: one that does
not cover it is listed in `left_out` (first and last day; UI, Markdown, HTML). Benchmarks of a real depot follow the same confirmed
cashflows (`sim.engine.Followed`). Shadows get no "do nothing" counterfactual: a replay of one
alone lacks the depot's bookings.

`POST /api/portfolios/{id}/alternatives` (`{"alternatives": [{"kind": "keep"}, {"kind":
"switch", "benchmark": "msci-world"}]}`, default both; 409 `alternatives.exists` /
`alternatives.limit`, 422 `alternatives.not_a_real_depot`) creates them and starts their jobs.
`GET` returns the depot and each alternative on the last day all of them share: value, net
liquidation value after tax (the performance API's hypothetical sale), fees and taxes paid, the
difference to the depot (net, else gross: `basis`), the series for the chart and a `verdict`
(`better|worse|equal|unavailable|pending`) the depot page turns into one sentence. `available`
lists the alternatives that can still be added (a rebalance needs a tradable position, a hybrid a
stock). The weekly digest (`app/notifications.py`, `api.alternatives.digest_line`) of a real depot
with shadows carries "Dein Depot vs. Alternativen": the best and the worst alternative since the
take-over, EUR difference after tax if sold (only comparisons on the net basis count); no shadows,
no line. A simulation,
not investment advice.

## Performance API
`GET /api/portfolios/{id}/performance` derives daily gross valuations from
snapshots and estimates net liquidation value by replaying the tax engine and
selling all holdings at their as-of prices, applying the configured
fee profile. The sale of a day is priced so that it gives the stored positions value, so
market value and net liquidation value rest on one price (#309): from the cache, and where
that no longer gives it, from the closes the simulation runs saw on the day
(`sim.basis.ReplayStore`, latest run first). If neither does (no price basis, price changed
since) the day carries `performance.liquidation_price_changed` and no net value. The holdings
of the last day are priced by the same rule (`sim.basis.BookedPrices`, #310), with weights
against the stored total (the corrected one on a split-affected day); without a match they have
no value, weight or P&L and `price_status` `changed`. Each hypothetical sale is followed by its fee through the tax engine, as
`Simulator._sell` books a real one, so the fee reduces the taxable gain (§ 20 Abs. 4 Satz 1
EStG). Tax model flags accompany the estimate; unavailable prices or
unmodelled taxation leave the estimate unavailable. Returns use gross value,
external deposits and withdrawals, with flows assumed at the end of each day.
Any unpriced snapshot makes the return series unavailable. The optional annual
`risk_free` query parameter sets the Sharpe/Sortino rate; the default is zero
because the ECB adapter currently supplies FX rates, not interest rates.
`GET /api/compare?ids=a,b` returns TWR indices rebased to one on the first
common observation date. A portfolio whose own first day is that date is measured from its
base of one before it, so its first point shows the first-day costs; a portfolio with
earlier history starts at exactly one.
`details=true` adds each portfolio's metrics and its days with a wrong stored split value
(`split_closed_day_valuations`). Ratios and monetary values are decimal strings.

The hypothetical sale on every stored day is by far the most expensive part, so it only runs
where its result is used (#284). `net_values=false` leaves out `net_liquidation_value` and
keeps every day's flags: a sale's flags and whether it can be taxed depend only on the tax
year, the instruments and currencies of the lots sold and the flag codes raised so far, so one
trial sale per combination answers for all its days. A new tax rule whose notice or refusal
depends on something else (amounts, the day within the year) must extend that key.
`compare` and the projection run no tax replay and no sale. The default answers of REST and
MCP `get_performance` are complete. The overview sends one `compare?details=true` request;
a portfolio page requests only its own `performance?net_values=false`. Nothing is cached
across requests.
These statistics describe simulations, not investment advice.

## Background scheduler (implemented, `app/scheduler.py`)
An in-process asyncio task, started in the server lifespan (no extra service),
ticks every 30 s. A run is due once per day at the configured local time
(setting `scheduler`: `enabled`, default true; `run_time`, default `18:00`;
`GET/PUT /api/settings/scheduler`). At start, a due run that has no successful
run since is caught up (trigger `catchup`); a failed run is retried at the next
start. A run whose providers were unreachable (`data.error.network`,
`rate_limited`) is also retried while the app runs (trigger `retry`): 5, 15, 45
and 120 minutes after the previous attempt, never past the next due time. The
run detail carries `unreachable` (subjects to ask again), `done` (not asked
again), `since` (start of the first fetch) and `attempt` (#417). One run refreshes market data for the instruments in
use (`update_all(only=...)`), then calls `Simulator.advance` for every
portfolio; a failing portfolio is recorded and the others continue. Provider
failures leave stored bars unchanged (nothing is invented) and mark the run
`failed`. History lives in `scheduler_run` (migration 0006, per-portfolio
results as JSON); `GET /api/scheduler/runs`, `POST /api/scheduler/run`
(202, manual run, 409 while one is running). Runs that were interrupted by a
crash are closed as `failed` at the next start. An explained stop (a fund
without a year-end price, `app/stop_reasons.py`) also has `message_key` and
`params` in its portfolio result; `GET /api/scheduler/runs` adds `message` in the
current UI language. The job of `advance` carries the same values as
`error_params`.

### Message outbox (`app/outbox.py`, #417)
Every Telegram message is stored in the setting `notification_outbox` before it
is sent and removed after its own successful request, so it survives a restart.
An entry is one message of keyed blocks: a newer run replaces waiting depot
summaries, weekly digests, warnings and data problems; the `outage` notice is
dropped when a retry succeeds and is held back between runs while a retry is
still to come. It is only sent when it names something not reported since that
source last answered (`about` in the block, `reported` in the outbox); failed
depots and errors no retry repeats are separate blocks and are never muted by it
(a retry only skips texts already sent that day). Blocks without a key (proposals, notices, decisions) are never
dropped. Between runs the tick delivers with pauses of 1, 2, 5, 10 and 15
minutes. HTTP 429 waits `retry_after`; another 4xx blocks delivery until the
next run or a change of the settings. A late message starts with the day of its
run; the run history records `delivered_at` or `replaced`, and
`GET /api/data/status` returns the last 10 runs. Switching notifications off
clears the outbox. No schema change.

## Optional local LLM port (implemented, `llm/`)
Never required by any core function; off by default (`provider = none`). Port
`LlmProvider` (`available()`, `models()`, `generate(prompt, schema=None, seed=0,
temperature=0.0)` → `LlmResult(text, data)`) with adapters for Ollama (`/api/tags`,
`/api/chat` with `format`) and the llama.cpp server (`/health`, `/v1/models`,
OpenAI-compatible `/v1/chat/completions` with a JSON schema). `httpx` only, no redirects,
no proxy env; endpoints must be loopback (`localhost`, `127.0.0.0/8`, `::1`), anything
else is refused (`llm.endpoint_not_local`). Allowlist `llm/models.yaml`: model id, weight
licence (Apache-2.0 or MIT only; the loader rejects other licences) and source URL; a model
not on it is refused (`llm.model_not_allowed`) before any request. The app never downloads
weights (user runs `ollama pull`; for llama.cpp start the server with `--alias <id>`).
A failure raises `LlmError` with a message key (`llm.timeout`, `llm.unreachable`,
`llm.schema_mismatch`, …); JSON output is validated against the schema and never
repaired or invented. Every call logs model id, SHA-256 of the prompt, seed and duration
(no prompt text). Settings (`setting` key `llm`): `GET/PUT /api/settings/llm`
(422 with the key on refusal); `GET /api/llm/status` →
`not_configured|unreachable|model_missing|ready` plus the allowlisted models and whether
they are installed. The settings view shows both.

## Update check (implemented, `app/updatecheck.py`)
Opt-in, off by default (never pre-ticked). The check itself only notifies; installing
is a separate, explicit step (see "Self-update" below). Setting `update_check`
(`GET/PUT /api/settings/update-check`, `{enabled, auto_install}`); the scheduler loop calls `check_if_due` every tick, which returns
without any request unless enabled and the last attempt is a day old. Then one
`GET https://api.github.com/repos/naturelle137/FolioSimLab/releases` (5 s timeout,
stdlib `urllib` behind an injectable transport) picks the newest non-draft release
newer than the running version by SemVer 2.0.0 ordering (PEP 440 `0.7.0a0` and tag
`v0.7.0-alpha` compare equal); pre-releases only count if the running version is one.
Only release URLs under `github.com/naturelle137/FolioSimLab/` are accepted.
Offline, HTTP, and parse errors log one line and keep the previous result; a failed
attempt still counts as the day's attempt. `GET /api/update` returns the notice
(version, release-notes excerpt, release page link) unless dismissed
(`POST /api/update/dismiss`, per version); the shell shows it above the view.

## Self-update (implemented, `app/updater.py`)
One click (`POST /api/update/install`, progress via `GET /api/update/status`) or, opt-in and
off by default, the scheduler (`auto_install`, only with the check on, never again for a
version that failed). Steps, in this order, any failure stops the chain and leaves the
running version untouched, with a message key `update.error.<key>`:

1. fresh release list; the asset for this installation is picked by name
   (`FolioSimLab-<v>-linux-x64.AppImage` / `-linux-x64.tar.gz` / `-windows-x64-portable.zip`);
2. `SHA256SUMS` and the asset are downloaded over HTTPS. The first URL must be
   `https://github.com/naturelle137/FolioSimLab/releases/download/…`; redirects may only end on
   `github.com` or `*.githubusercontent.com` over HTTPS. Size is bounded, a short body is an
   error;
3. SHA-256 of the file must equal the `SHA256SUMS` line of that asset. Nothing is unpacked,
   imported or run before this. (The sums come from the same release: this protects against
   corrupt, truncated or swapped assets, not against a compromised release.);
4. data backup (`backup.create_backup`, label `pre-update`);
5. unpack next to the installation (`<program>.new`; tar `data` filter, zip names checked;
   `portable.flag` follows the existing installation so the data location cannot change);
6. the app shuts down (stop hooks of the launcher), then `Updater.finish` renames the program
   to `<program>.old`, moves the portable `data/` along and renames `.new` into place. A failing
   rename puts everything back; the old version restarts and the reason lands in
   `update/last.json`;
7. restart with the same arguments and port: `exec` (with `PYINSTALLER_RESET_ENVIRONMENT=1`),
   exit code 75 when `INVOCATION_ID` is set (systemd `Restart=on-failure`), a detached batch
   script on Windows (a running `.exe` cannot be renamed; this path has no CI coverage).

`update/pending.json` marks the first start of the new version; `confirm_started` (server
lifespan) clears it and writes `update/previous.json`. A second start while it is still there
means the new version never came up: `startup_guard` restores the data backup and the previous
program. `POST /api/update/rollback` ("Zurück zur vorherigen Version") does the same on demand
for one release (restores the pre-update backup, so later changes are lost; they stay in the
automatic pre-restore backup). Installer, dmg, read-only and development installations only
get the release link (`manual_reason`).

### Privacy: network calls
The update check is the only call to a GitHub API endpoint, made only after opt-in; a click
on "Jetzt aktualisieren" (or the opt-in automatic update) additionally downloads the release
files from `github.com` and its CDN. The
request has no body, cookies, account or install identifier; the only application
detail is the generic `User-Agent: FolioSimLab/<version>` GitHub requires. GitHub
sees the user's IP address like any web request. Disabling the setting stops all
requests and forgets the cached notice. Other outbound calls are listed under their
own sections (market data, FRED, Telegram, local LLM on loopback).

## Telegram notifications (implemented, `app/notifications.py`)
Opt-in, off by default, outbound only. `Notifier` port with a Telegram Bot API
adapter (`sendMessage`, stdlib `urllib` behind an injectable `Transport`; tests
use a fake). Settings (`setting` key `notifications`): `enabled`, `chat_id`,
`events` (`daily_summary`, `weekly_digest`, `new_decision`, `data_problem`), `weekly_weekday` (0 = Monday, default 4) and `weekly_last` (ISO week of the digest sent last). The bot token is
stored only in `<data_dir>/secrets/telegram_token` (mode 0600): not in SQLite,
so not in backups; the API never returns it (`token_set` only). It is never
logged: failures are reduced to a message key + HTTP status. After each
scheduler run the message with the selected events is sent (split at Telegram's
4096 characters). The daily summary renders the read model `perf/depot_summary.py`
(`as_of` query: value, change vs the previous trading day and since start, unrealised
gain, three biggest movers by name, next savings plan; the last known close with date
and age when today's close is missing) for each depot that advanced (`days > 0`), so
it is silent on weekends, holidays and without portfolios. The same read model feeds the start
screen (#363; `GET /api/portfolios/{id}/summary`, MCP `depot_summary`): week and year-to-date
change, tax if everything were sold (`perf/liquidation.py`: trial sale on a fork of the tax
engine; fees and Kapitalertragsteuer/Soli/church tax), Sparer-Pauschbetrag used/left
(`TaxEngine.summary_for`), dividends this year and expected for the next 12 months (trailing 12
months of stored dividends per share × current quantity, an estimate) and `kind` (`real` when
the depot has opening positions, else `simulation`). Real depots are listed first.
The weekly digest (#358, `render_weekly`) is sent by the same run once per ISO week:
`weekly_target` is the latest day on or before the run day with the chosen weekday; each depot is read
`as_of` that day (a holiday on it gives the last stored day before it, e.g. Thursday), depots without a valued
day in that week are left out, a digest missed while the app was closed is caught up for 3 days. It adds
`realised` (year's net gains and taxes from `TaxEngine.summary_for`) to the summary; realised gains,
taxes and allowance of a taken-over depot are marked estimated and an unpriced or not modelled depot shows
"not available" instead of a figure. `GET /api/notifications/preview?kind=weekly`.
Data warnings (#357, `depot_warnings`): per depot and held instrument, a last close older than
`stale_days` trading days (weekdays; no exchange calendar), a manual latest price with its age,
no close at all; a failed advance names the depot and the reason (stop-reason key text); a run in
which no held, fetchable instrument got a provider bar (`MarketStore.last_fetch` >= run start;
`detail.refresh`) is `failed` with `scheduler.no_price_refreshed`, never `ok`. Warnings always
send (event `data_problem`). Quiet day: a depot with `|day change| < quiet_pct` (setting, default
1 %), no warning and no new decision is left out of the daily summary; nothing sends if nothing
is left. Settings `quiet_pct`, `stale_days`, `depots`; the preview applies them (`warnings`,
`quiet`). Setting `depots` (ids,
`null` = all) limits the depots; the outcome
(`sent`/`skipped`/`failed` + key) is stored in the run's `detail.notification`
and shown in the settings section; a failure never changes the run status or
blocks it. REST: `GET/PUT /api/notifications` (token `null` keeps, `""`
removes), `GET /api/notifications/preview` (text, messages and structured summaries; MCP
`notification_preview`), `POST /api/notifications/test` (sends the preview; works while disabled; 422 if
token/chat id missing, 502 with the key on failure). The message text follows the
selected language (German or English, since #135) and ends with the disclaimer
"Simulation, keine Anlageberatung." / "Simulation, not investment advice." Opting in to put the
token into backups is not implemented.

### Dividend and corporate-action notices (#377, `app/event_notices.py`)
Event `dividend_corporate_action` (on by default, also for settings saved before). For each
real depot (`kind` real, chosen depots) the run's message carries what the run booked: the
scheduler stores `seq_before` / `day_before` per depot in `detail.portfolios`; events with a higher
ledger sequence count, one block per depot and day. Dividend: gross, foreign withholding,
creditable part (`tax.engine.creditable_withholding`, § 32d Abs. 5 EStG), KapESt/Soli/KiSt from the
`TaxPaid`/`TaxRefund` events caused by the dividend, net, allowance used by it and left (tax-engine
replay), paid out or reinvested with the reinvest-minimum rule (from the decision record);
"geschätzt" when the depot has taken-over lots. Split, reverse split, spin-off, merger, cash
buy-out, delisting: lots (quantity, cost basis) before and after and the received shares as
booked. A refused action (decision `rejected`) is a `not_modelled` notice. Only booked
events, nothing derived from announcements. Nothing is stored: the notices are recomputed from the
ledger. The same notices (last 30 days before the depot's last day) are in
`GET /api/portfolios/{id}/performance` as `event_notices`, in `GET /api/portfolios/{id}/event-notices`,
the MCP tool `event_notices` and the preview (`notices`); the depot page shows them above the tabs,
each dismissable (browser `localStorage`).

The portfolio views use `GET /api/portfolios` for simulated portfolios,
`GET /api/portfolios/{id}/holdings` for ledger lots and as-of valuations,
and `GET /api/portfolios/{id}/journal` for immutable events. Missing prices
remain unavailable; the journal does not modify the ledger.

The withdrawal plan UI (#169) sends `config.withdrawal` from the portfolio form (client validation mirrors `WithdrawalPlan`) and shows it on the detail view from `config.withdrawal`, `last_day` and the `withdrawal` shortfall decision; no new endpoint.

## Strategy config versions (implemented, `sim/versions.py`)
See [Strategies](strategies.md#config-versions-per-portfolio): immutable versions (migration 0008) with effective date and reason, decisions reference `config_version`, REST and the portfolio "Strategie" tab.

## Model registry (implemented, `research/models.py`)
Trained models are registered with provenance: id, per-id version, kind, hyperparameters, training window, feature set id, benchmark id, code version (`git describe`, else package version), Decimal metrics (stored as strings) and the artifact `<data_dir>/models/<id>/v<n>.bin` with its sha256 (migration 0009). Version rows and the status event log are immutable (DB triggers); the artifact file is created exclusively, so registering never overwrites. `load_artifact` re-hashes and raises `ArtifactError` on mismatch. Status `candidate|champion|retired` is the latest event; `promote(model, gate_results)` records a promotion (retiring the previous champion) only if gate results are non-empty and all passed; the gates themselves belong to the champion-challenger work. CLI: `foliosimlab research models list|show <id> [--version N]`. Artifacts are opaque bytes to the registry.

## MCP
The optional local MCP interface shares the REST simulation services. See [MCP setup](mcp.md).

## Ranking calibration

`foliosimlab research models calibration <id> <version> --input rows.csv` reads
UTF-8 CSV with `date,instrument,score,return`. Dates are ISO dates; score and
realised forward return are decimal numbers, or empty for missing data. Rows
must be unique per date and instrument and should be out-of-sample; the tool
cannot establish their provenance. It reports coverage, equal-count score
quintiles per date (ties remain together), pooled mean scores and realised
returns, and per-date Spearman rank IC (null for constant ranks or fewer than
two observations). The reliability table compares score and realised return;
scores are not assumed to be probabilities or returns. Deterministic JSON and
a self-contained German HTML report are stored under `reports/`, with paths
and SHA-256 hashes attached to the registered model version. Reports describe
simulation research and are not investment advice. The report embeds the German
locale and light theme from the canonical frontend sources at generation time;
installed packages and desktop builds include those sources.

## Ranking baselines
`research/ranking.py` trains naive single-feature and standardised ridge models on
feature snapshots, evaluates cross-sectional rank IC, top-minus-bottom return
spread and top-quantile positive-return hit rate per walk-forward fold, and
registers each fitted fold in the model registry. Targets use adjusted closes on
the decision day and N subsequent union-calendar trading days; missing exact
bars, adjustments or features are excluded and counted. Scores include all rows
with complete features, even when their future labels are unavailable; only metrics
exclude and count those labels. Training labels must end strictly before the test
window and use bars fetched before that window, in addition to configured purge
and embargo. The cache overwrites earlier provider revisions, so unavailable
historical vintages are excluded and counted, never replaced with later revisions.
The report and registered JSON artifacts contain scores and fitted parameters.
Run `foliosimlab research models train --config ranking.yaml` with, for example:

```yaml
snapshot_id: <feature snapshot id>
model_id: baseline
kind: linear # or naive (exactly one feature), or lgbm (optional extra `gbm`)
features: [mom_12_1]
horizon: 5
benchmark_id: world
alpha: 1
quantile: 0.2
splits: {mode: expanding, train_size: 60, test_size: 20, purge: 0, embargo: 0}
```

Kind `lgbm` fits a LightGBM gradient-boosted regression tree ensemble on the same
folds and labels (extra `gbm`, see [packaging](packaging.md); not in the desktop
bundle). Optional `gbm:` keys: `n_estimators` (100), `learning_rate` (0.1),
`num_leaves` (7), `min_child_samples` (5), `seed` (0); unknown keys are rejected.
Training is single-threaded and deterministic, so equal seed and data give equal
scores. The registered artifact JSON carries the LightGBM text dump (`booster`).
Without LightGBM installed the kind fails with a visible message.

Bars have no source availability timestamps; fetched timestamps bound training
labels, but feature snapshots can still contain revised historical bars and
adjustment factors. Therefore this is not a vintage-clean total-return dataset. Results are
research statistics, not investment advice.

## Quantile forecasts
`research/forecast.py` predicts forward-return quantiles per instrument-day and horizon
instead of a point score, on the same snapshots, labels (`ranking.load_panel`),
walk-forward folds, purge and embargo as the ranking baselines. Training labels must end
before the test window and use bars fetched before it. Kinds: `naive` (empirical
quantiles of the training labels), `linear` (linear quantile regression on standardised
features, iteratively reweighted least squares on the pinball loss, numpy only) and `lgbm`
(LightGBM quantile objective, extra `gbm`; fails visibly when absent). Predicted quantiles
are sorted per row; the number of rows that needed it is reported (`crossings_fixed`).
Metrics per fold and pooled over all folds, per horizon: pinball loss per level, empirical
coverage and mean width of each symmetric interval (0.25-0.75 is the 50 % and 0.05-0.95
the 90 % interval by default). Each fold and horizon registers a `forecast-<kind>` model
version with provenance. The JSON report has no timestamps and is byte-identical for equal
config and data.

```yaml
snapshot_id: <feature snapshot id>
model_id: fc
kind: linear # or naive, lgbm
features: [vol_20]
horizons: [1, 5]
quantiles: [0.05, 0.25, 0.5, 0.75, 0.95] # optional, this is the default
benchmark_id: world
splits: {mode: expanding, train_size: 60, test_size: 20, purge: 5, embargo: 0}
```

`foliosimlab research forecast train --config fc.yaml` writes
`<data dir>/research/forecasts/<model_id>.json`; `forecast report FILE.json` renders a
German HTML page next to it; `GET /api/research/forecasts` lists the stored reports
read-only. Results are research statistics, not investment advice.

## Promotion gates

Register `research/gates.yaml` with `foliosimlab research gates register` before
registering candidate results. Definitions are immutable by version and SHA-256;
changed thresholds require a new version. Candidate metrics contain aligned
`rank_ic` fold lists, `turnover`, and negative `max_drawdown` as decimal strings.
`foliosimlab research models promote ID VERSION` evaluates all gates against the
current champion of that model id. The first promotion additionally requires
`--benchmark-metrics FILE`: JSON containing the registered benchmark's
`benchmark_id`, `version`, and `metrics` (`rank_ic` fold list and `max_drawdown`).
The caller must supply comparable out-of-sample results; the registry does not
calculate or verify their provenance. The benchmark must be registered before the
candidate. Refusals leave status unchanged; successful history records the gate
version, hash, and individual results. This is research, not investment advice.

The portfolio positions tab displays the price behind the stored valuation, its date and age
at that valuation, and the change from the previous available close when comparable. A manual
price without a recorded date has no invented date or change. Notices and routine decisions
can be expanded, while journal and analysis have their own tabs.
