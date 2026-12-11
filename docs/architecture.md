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
  Sparer-Pauschbetrag, loss pots, Teilfreistellung, later Vorabpauschale,
  withholding tax). Fee models per broker profile.
- `data/` — provider ports (`MarketDataProvider`, `FxProvider`,
  `FundamentalProvider`) with declared capabilities and licence metadata;
  adapters (CSV import, Yahoo via yfinance, ECB FX); `Observation` with
  `observed_at`/`available_at`/`source`; quality checks.
- `sim/` — simulation clock, scheduler of savings plans/dividends/corporate
  actions, execution model (raw prices, costs), backtest and forward paper
  trading share one engine.
- `strategy/` — `StrategyAgent.observe/propose/explain`; versioned YAML
  configs; hard risk guardrails enforced outside strategies.
- `perf/` — TWR, XIRR, CAGR, volatility, max drawdown, Sharpe/Sortino,
  turnover, costs, taxes, net liquidation value, benchmark comparison.
- `decisions/` — immutable decision records: inputs, alternatives,
  rationale, strategy version, data snapshot.
- `api/` — FastAPI routers; `mcp/` — MCP server over the same application
  services; `app/` — launcher, paths, portable mode, desktop window.

## Rules
- Ledger events are the economic truth; positions, lots, cash and snapshots
  are materialised and rebuildable by replay (bit-exact).
- Only `sim/` writes ledger events; strategies and models only propose.
- No real-order adapters. Secrets outside config files; no telemetry.
- Data dir: OS user data dir, or `./data` next to the executable when a
  `portable.flag` file exists.
- All UI strings via i18n keys; all colours via design tokens
  (`frontend/src/theme/`). Themes: `light` (MVP), `dark`, `hc-light`,
  `hc-dark` (v0.9.0).

## Data dir resolution (implemented)
`FOLIOSIMLAB_DATA_DIR` overrides everything; else `portable.flag` next to the
executable (repo root in dev) selects `<that dir>/data`; else the
`platformdirs` user data dir. SQLite file `foliosimlab.sqlite`; Alembic
migrations run on server startup. `foliosimlab serve --static-dir DIR` (or
`FOLIOSIMLAB_STATIC_DIR`) serves a built frontend at `/`.

## Market data (implemented, `data/`)
Ports `MarketDataProvider` / `FxProvider` with `ProviderCapabilities`; CSV
adapter (`docs/data-import.md`). Bars and corporate actions are cached as
Parquet under `<data_dir>/market/` (`decimal128(20,8)`, rows carry provider,
fetched_at, source_ref) and read via DuckDB. `MarketStore.price_as_of` returns
`ok`/`stale`/`missing`, never interpolated. Instrument master and provider
error log live in SQLite (migration 0003). `GET /api/data/status` reports last
bar, staleness, gaps and errors per instrument plus ECB FX freshness. Adapters:
Yahoo (`yfinance`) and ECB FX, see `docs/data-sources.md`. Not yet modelled: exchange
calendars (gaps use a calendar-day threshold) and `available_at` filtering.

## Ledger (implemented)
- `core/` is pure: `Money`, `Instrument`, `Portfolio`, the ten immutable event
  types (`events.py`) and `LedgerState` (`ledger.py`), a deterministic fold
  over events: cash per currency, FIFO tax lots (partial sells, split
  adjustment, cost basis preserved), realised P/L per consumed lot.
- Rounding: cent amounts round half-even; a partial sell takes
  `round(lot.cost * taken / lot.quantity)`, the last lot of a sell takes the
  remainder, so cost and proceeds reconcile to the cent. Fees are cash-only
  (not added to lot cost basis; tax module must flag this).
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

## Tax and fee engine v1 (`tax/`)
- `rules.py`: `rules_for(year)` — rules versioned per tax year (2009–2026;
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
- Flags (`TaxFlag`, queryable by event sequence or code, UI key
  `tax.flag.<code>`): Vorabpauschale, withholding-tax credit, pre-2018 fund
  taxation, fees not in acquisition cost, unknown fund type, extrapolated
  rules. Non-EUR amounts raise `TaxNotModelled` (no FX in v1).
- `fees.py`: `FeeProfile` (flat, percent with min/max, savings-plan fee, free
  savings plans) and three *example* profiles (`neobroker`, `direktbank`,
  `filialbank`) with invented values, not real broker prices.
