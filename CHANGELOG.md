# Changelog

All notable changes are documented here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versions follow [Semantic Versioning](https://semver.org/) (pre-release below 0.9.0).

## [Unreleased]

### Added
- Monte-Carlo goal projection (`POST /api/portfolios/{id}/projection`, panel in the portfolio
  detail view): block bootstrap of historical returns, savings plan, 5/25/50/75/95 percentile
  paths and probability of reaching a target; deterministic per seed; taxes, fees and inflation
  not modelled (#78).
- Research view "Forschung" (`/forschung`, read-only): registered models with promotion history, benchmark registry, walk-forward reports from `<data_dir>/research/reports/*.json`; API `/api/research/{models,benchmarks,reports}` (#76).
- Ranking kind `lgbm`: LightGBM gradient-boosted ranker in the walk-forward harness, optional extra `gbm` (not bundled in the desktop app; +≈92 MB measured) (#73).

## [0.2.0-alpha] - 2026-12-12
Continuous paper trading. Pre-release; tagged `v0.2.0-alpha`.

### Added
- Background scheduler: daily data update followed by continuation of all simulated
  portfolios; missed runs are caught up at start; run history via the API (#35).
- Backup and restore of the local data directory (`foliosimlab backup create|list|restore`),
  restore keeps a pre-restore backup (#36).
- Optional Telegram notifications after automatic runs (opt-in, off by default) (#42).
- Vorabpauschale for investment funds (§ 18 InvStG) (#34).
- Foreign dividend withholding tax and its creditable amount (§ 32d Abs. 5 EStG) for the
  countries of the starter universe (#40).
- Strategy configuration versioning with version history in the UI (#43).
- Point-in-time observation store with `available_at`, walk-forward runner with purging and
  embargo (`foliosimlab research walkforward`), SEC EDGAR fundamentals and ECB macro series
  (`foliosimlab data macro --source ecb`, `data fundamentals`) (#47, #48, #55, #56).
- `foliosimlab research features build`: immutable feature snapshots (Parquet/DuckDB) with content-hash ids and manifest (#58).
- Corporate actions: spin-off, delisting and cash merger as ledger events with tax handling, CSV import and simulation on the effective date (#44).
- `foliosimlab data macro --source ecb`: ECB macro series (HICP, deposit rate, €STR, 10y yield) as point-in-time observations (#56).
- FRED/ALFRED macro series (CPI, federal funds rate, 10y Treasury, unemployment) as
  point-in-time observations with one row per vintage; optional user-supplied API key
  (`PUT /api/settings/fred`, stored outside SQLite); `foliosimlab data macro --source fred` (#57).
- Benchmark registry: immutable, hashed benchmark definitions (`research/benchmarks.yaml`, migration 0010); walk-forward runs must reference a registered `id`+`version` and refuse changed or late-registered benchmarks; CLI `foliosimlab research benchmarks list|register` (#59).
- Model registry with immutable versions, artifact checksums and provenance (#60).
- Walk-forward reports can reference verified feature snapshots and include their ids and
  feature versions (#71).
- Preregistered champion-challenger promotion gates compare candidate metrics with the
  current champion or a registered benchmark and record the results (#74).
- Concentration and currency risk per portfolio and date: position weights, top-N,
  Herfindahl index, currency and asset type split in the API and portfolio view (#77).
- ETF look-through for the risk analysis from user-imported holdings
  (`foliosimlab data holdings import`, `GET /api/portfolios/{id}/risk?look_through=true`,
  toggle in the risk panel): immutable holdings versions per fund and `as_of`, aggregated
  constituent, currency, sector and country exposure, `unknown` remainder, funds without
  holdings flagged (#89).

### Known limitations
- Corporate actions: tax effects outside the modelled spin-off, delisting and cash-merger
  cases are flagged as not modelled.
- Withholding tax: countries outside the starter universe, tax withheld inside funds and the
  refund claim for amounts above the treaty rate are flagged as not modelled.
- Risk weights exclude cash; fund holdings are looked through only where the user imported
  them (no bundled holdings) and unknown sectors are not inferred. Missing prices leave the risk calculation incomplete.
- Promotion gates do not verify the provenance or comparability of supplied benchmark metrics.
- macOS builds are not notarised and Windows builds are not signed.

## [0.1.0] - 2026-12-12
First MVP: a closed loop on real data for Windows x64, macOS arm64 and Linux x64.

### Added
- Event-sourced ledger (deposit, withdrawal, buy, sell, fee, dividend, split, tax) with
  FIFO tax lots and deterministic replay.
- German taxes and fees: Abgeltungsteuer + Soli (+ optional Kirchensteuer),
  Sparer-Pauschbetrag, loss pots, Teilfreistellung, configurable broker fee profiles.
  Unmodelled cases are flagged visibly.
- Market data: CSV import, Yahoo adapter, ECB FX, local Parquet cache, freshness and gap
  reporting, starter universe (≈30 large caps, ≈10 UCITS ETFs).
- Simulation engine with savings plans, dividend modes, historical backtest and
  continuation to today; strategies (passive, core-satellite, hybrid, hold) with versioned
  configuration and risk guardrails.
- Performance metrics (TWR, XIRR, CAGR, volatility, max drawdown, Sharpe, Sortino,
  turnover, costs, taxes) and a decision log with rejected alternatives.
- German UI (light theme): overview and comparison, portfolio detail, data status,
  settings (tax profile, fee profiles, storage, optional Telegram notifications).
- MCP server (stdio and opt-in HTTP) for AI assistants.
- Optional scheduler, backups, point-in-time observation store, walk-forward runner.
- Packaging: Windows installer and portable ZIP, macOS DMG, Linux AppImage and tar.gz,
  `SHA256SUMS`, third-party licence notices; release workflow publishing a pre-release.
- German user guide (`docs/user-guide.de.md`) and README screenshots.

### Known limitations
See the "Grenzen" section of the user guide: Vorabpauschale without fund prices or
Basiszins, foreign withholding tax
credit, fees in acquisition cost and several corporate actions are not modelled; macOS
builds are not notarised and Windows builds are not signed.

[Unreleased]: https://github.com/naturelle137/FolioSimLab/compare/v0.2.0-alpha...HEAD
[0.2.0-alpha]: https://github.com/naturelle137/FolioSimLab/releases/tag/v0.2.0-alpha
[0.1.0]: https://github.com/naturelle137/FolioSimLab/releases/tag/v0.1.0
