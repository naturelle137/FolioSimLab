<p align="center"><img src="assets/brand/source/logo-mark-wordmark.png" alt="FolioSimLab" width="560"></p>

[Deutsch](README.md) · **English**

# FolioSimLab – Open Investment Simulation Laboratory

FolioSimLab is a free, non-commercial open-source application in which
virtual investors manage persistent stock and ETF portfolios with real
market data, realistic German taxes and fees, savings plans and dividends –
and compete against passive benchmark portfolios. Every decision is
explained; "do nothing" is a first-class option.

> **Not investment advice.** FolioSimLab is a simulation and learning tool.
> It never places real orders.

## Features (target v0.1.0)
- Local, no account, no cloud; Windows 11 (x64), macOS (Apple Silicon), Linux (x64)
- Installer **and** portable build, ships all its dependencies
- Multiple persistent virtual portfolios, backtest from a historical start date and continuation to today
- German capital gains tax, saver's allowance, loss pots, partial exemption, broker fees
- Metrics such as TWR, XIRR, CAGR, max drawdown, Sharpe
- MCP server for AI assistants
- German UI (English from v0.9.0), light theme (dark and high-contrast from v0.9.0)

## Status
Early development. Plan: [Roadmap](docs/roadmap.md) · [Vision](docs/vision.md) ·
[Architecture](docs/architecture.md). Downloads will appear under
[Releases](https://github.com/naturelle137/FolioSimLab/releases).

## Installation
Packages and the macOS first-launch step (Gatekeeper): [docs/packaging.md](docs/packaging.md).

## Development
See [AGENTS.md](AGENTS.md) and [development strategy](docs/strategy.md).
Local checks: `scripts/check.sh`.

## Licence
[EUPL-1.2](LICENSE). Market data is fetched at runtime from data providers
under their terms; it is not part of this project.
