# Vision

FolioSimLab — Open Investment Simulation Laboratory. Free, open-source
(EUPL-1.2), local-first. Non-commercial is a project goal (no paid tiers,
no ads, no data selling), not a licence condition: EUPL-1.2 stays the
licence.

## Product
A local desktop application in which autonomous, rule-based and later
ML-supported "virtual investors" manage persistent virtual stock and ETF
portfolios with real market data, realistic German taxes and fees, savings
plans, dividends and withdrawals. They are compared against passive
benchmarks under identical conditions. The system explains every decision.

Not a trading bot: long horizons, no leverage, no shorting, no day trading.
"Do nothing" is a first-class decision. No real orders, ever.

## Principles
1. **Trustworthy core first.** Ledger, taxes, fees, cashflows and corporate
   actions are deterministic, tested and replayable (event-sourced). ML never
   owns bookkeeping or tax law.
2. **Point-in-time honesty.** Decisions use only data available at that
   time. Data gaps, stale prices and unimplemented tax cases are shown, never
   hidden or invented.
3. **Persistence and accountability.** Portfolios are never reset; mistakes,
   taxes paid and missed chances stay in the history.
4. **Baselines before AI.** Every model must beat a simpler one out of sample
   after costs and taxes before it becomes a champion.
5. **Usable early.** Ship a closed loop (data → decision → ledger →
   performance → explanation → UI) before research features.
6. **Open and portable.** Runs on Windows 11 x64, macOS arm64 and Linux x64,
   ships its own runtime, works as portable app. Code, schemas and test data
   are open; real market data is fetched by the user through provider
   adapters and never redistributed unless the licence allows it.
7. **Agent-friendly.** An MCP server exposes portfolios, decisions and
   simulations to AI assistants.
8. **Accessible and international.** German first, English from v0.9.0;
   light, dark and high-contrast themes.
9. **Real depot: mirror, watch, propose, never execute.** Show the user's
   holdings and explain proposals; the user decides what to do outside the app.

## Not investment advice
FolioSimLab is a simulation and learning tool. Outputs are not investment,
tax or legal advice.

## Sources
Founding concept and research (German): `docs/research/`.
