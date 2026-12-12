# Changelog

All notable changes are documented here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versions follow [Semantic Versioning](https://semver.org/) (pre-release below 0.9.0).

## [Unreleased]

### Added
- `foliosimlab data macro --source ecb`: ECB macro series (HICP, deposit rate, €STR, 10y yield) as point-in-time observations (#56).
- Benchmark registry: immutable, hashed benchmark definitions (`research/benchmarks.yaml`, migration 0009); walk-forward runs must reference a registered `id`+`version` and refuse changed or late-registered benchmarks; CLI `foliosimlab research benchmarks list|register` (#59).

## [0.1.0] - Unreleased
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

[Unreleased]: https://github.com/naturelle137/FolioSimLab/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/naturelle137/FolioSimLab/releases/tag/v0.1.0
