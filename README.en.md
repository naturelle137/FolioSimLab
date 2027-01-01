<p align="center"><img src="assets/brand/foliosimlab-logo.svg" alt="FolioSimLab" width="560"></p>

[Deutsch](README.md) · **English**

# FolioSimLab – Open Investment Simulation Laboratory

FolioSimLab is a free, non-commercial open-source application in which
virtual investors manage persistent stock and ETF portfolios with real
market data, realistic German taxes and fees, savings plans and dividends –
and compete against passive benchmark portfolios. Every decision is
explained; "do nothing" is a first-class option.

> **Not investment advice.** FolioSimLab is a simulation and learning tool.
> It never places real orders.

## Features (v1.5.1)
- Local, no account, no cloud; Windows 11 (x64), macOS (Apple Silicon), Linux (x64)
- Installer **and** portable build, ships all its dependencies
- Multiple persistent virtual portfolios, backtest from a historical start date and continuation to today
- Take over an existing depot (ISIN, quantity, average cost; form, CSV, API, MCP), including positions that cannot be traded
- Add your own instruments by ISIN, with manual prices where there is no market data; US shares of the starter universe in EUR
- German capital gains tax, saver's allowance, loss pots, partial exemption, broker fees (ETF and stock savings plans priced separately), Vorabpauschale and foreign withholding tax
- Yearly tax report for the real depot (from January, HTML/CSV, not tax advice)
- Metrics such as TWR, XIRR, CAGR, max drawdown, Sharpe
- Automatic daily run (data update and continuation), backup and restore, optional Telegram notifications
- Optional update check (off by default): at most one anonymous request per day to the GitHub Releases API (`api.github.com`), shows "Version X available"; installing only on a click (checksum, data backup, rollback) or, if you allow it, automatically
- Versioned strategy configuration with version history
- Concentration and currency risk for portfolio positions; optional ETF look-through from holdings you import
- Research tools with point-in-time data, feature snapshots, walk-forward tests, and versioned benchmarks and promotion gates
- Optional local language model (Ollama or llama.cpp on 127.0.0.1, only Apache-2.0/MIT weights): optional, local, no cloud, never needed for core functions
- Crisis rules (observe / review / act) as part of the versioned strategy
- Counterfactuals: replay a portfolio from a date with an alternative decision path (do nothing, another strategy, skip a decision); the real history stays unchanged
- Strategy variants: parameter grid, adopted only through pre-registered out-of-sample gates after costs and taxes
- Probabilistic forecasts: walk-forward quantile models, conformal calibration with a coverage gate, Chronos-2 as an optional benchmark only (not PIT-clean) and a forecast view
- Comparison reports: all simulated portfolios and passive benchmarks over one period, after costs and taxes, exported as Markdown/HTML
- Portfolio optimisation (minimum variance, mean-variance) as a suggestion only, no orders (optional extra `optimise`)
- ESEF/iXBRL import (Arelle) and knowledge view: documents, full-text search, facts with source quotes; decision explanations with a fixed template as fallback
- Several savings plans per portfolio: instrument, instalment, day, first month, pause and end, changeable later as a new version
- Withdrawal planning (simulation): fixed amount, percent of value or indexed amount, funded by pro-rata sales after fees and German tax; annual withdrawal report; Monte-Carlo projection with range, success probability and optional tax on withdrawals
- MCP server for AI assistants
- German and English UI with language switch; themes light, dark, high-contrast (light and dark) and system; WCAG 2.2 AA (axe gate); first-run onboarding; data kept across upgrades (automatic backup before migration)

## Screenshots
| Overview and comparison | Portfolio with decisions |
|---|---|
| ![Overview](docs/screenshots/en/overview.png) | ![Portfolio](docs/screenshots/en/portfolio.png) |

(Synthetic sample data.)

## Status
Version 1.5.0 closes the tax year: from January a yearly tax report is available (depot page, Telegram, HTML/CSV), alternatives receive money only when the depot does, a broad world ETF is no longer a concentration risk, and an internet outage no longer costs a message. Data of v1.4.0 opens unchanged. Version 1.4.0 keeps a real depot in step with the broker: savings-plan executions and dividends are **expected** until you confirm them (also in bulk), differences show up when reconciling with the depot statement, an accepted proposal opens the pre-filled booking form, and the January Vorabpauschale debit is known in advance. Data of v1.3.0 is migrated after an automatic backup; estimated dividends a real depot had already booked are cancelled then. Version 1.3.0 puts real depots first, records real trades, dividends and withheld taxes, proposes at year end, on concentration, crisis and top-up (never executed), runs alternatives alongside the depot and adds daily and weekly depot messages and one-click updates. Data from v0.1.0 onward is supported; schema changes are preceded by a backup. Version 1.2.9: the fund holdings CSV (ETF look-through) is also accepted as a German Excel saves it, and a cut-off decimal comma in fund holdings and market data is refused. Since 1.2.8: the CSV of an existing depot is also accepted as a German Excel saves it. Since 1.2.7: weekly and monthly prices are no longer treated as daily ones, which corrects risk figures, target projection and optimiser. Since 1.2.6: prices corrected later no longer change figures of days already simulated, and number fields accept a decimal comma. Since 1.2.5: a booked advance lump sum no longer changes with prices added or corrected later; after the upgrade, versions 1.2.4 and older cannot open the data. Since 1.2.0: take over a real depot, own instruments and savings plans per security. Data of v1.1.8 and older is migrated after an automatic backup; older versions cannot open it afterwards. Plan: [Roadmap](docs/roadmap.md) · [Vision](docs/vision.md) ·
[Architecture](docs/architecture.md) · [Changelog](CHANGELOG.md).

## Download and installation
Packages for Windows x64 (installer, portable ZIP), macOS arm64 (DMG) and Linux x64
(AppImage, tar.gz) with `SHA256SUMS` are on
[Releases](https://github.com/naturelle137/FolioSimLab/releases).
First-launch notes (SmartScreen, Gatekeeper), usage, MCP setup, limitations and FAQ are in the
[user guide (English)](docs/user-guide.en.md) · [Benutzerhandbuch (Deutsch)](docs/user-guide.de.md). Package details: [docs/packaging.md](docs/packaging.md). Accessibility (WCAG 2.2 AA): [docs/accessibility.md](docs/accessibility.md).

## Development
See [AGENTS.md](AGENTS.md) and [development strategy](docs/strategy.md).
Local checks: `scripts/check.sh`; vulnerability audit of runtime dependencies (needs network): `scripts/audit-deps.sh`.

## Licence
[EUPL-1.2](LICENSE). Market data is fetched at runtime from data providers
under their terms; it is not part of this project.
