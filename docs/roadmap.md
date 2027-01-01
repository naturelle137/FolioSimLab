# Roadmap

Each milestone is a GitHub milestone; each item one issue. Releases are
GitHub releases with installers/binaries for Windows 11 x64, macOS arm64 and
Linux x64.

Rolling milestones: only the next unreleased milestone is detailed (goal,
scope, acceptance). Later milestones stay outline-only until the previous
one is released.

## v0.1.0 — MVP (German, light theme, i18n-ready)
Closed loop on real data, usable on all three platforms.
- **Foundation:** backend/frontend scaffold, gate, CI matrix, i18n and theme
  token architecture, design system with brand colours.
- **Brand:** harmonised colours, vector logo (mark, wordmark, combined),
  app icons for all platforms.
- **Ledger core:** event-sourced ledger (deposit, withdrawal, buy, sell, fee,
  dividend, split, tax), FIFO tax lots, replay determinism.
- **German taxes and fees (v1 scope):** KapESt + Soli (+ optional KiSt),
  Sparer-Pauschbetrag, loss pots (stocks / other), Teilfreistellung for
  equity funds, configurable broker fee profiles. Unimplemented cases
  (withholding tax of unknown source country or inside funds) are flagged
  visibly.
- **Market data:** provider ports with capabilities/licence metadata,
  CSV import, Yahoo adapter (daily OHLCV, dividends, splits), ECB FX, local
  Parquet cache, freshness and gap reporting, curated starter universe
  (≈30 large caps + ≈10 UCITS ETFs).
- **Simulation engine:** clock, savings plans, dividend reinvestment modes,
  execution at raw prices with costs; historical start date + continuation
  to today (paper trading) with the same engine.
- **Strategies:** passive world-ETF benchmark, static core-satellite,
  rule-based quality/value/momentum hybrid; risk guardrails; "hold" as action.
- **Performance:** TWR, XIRR, CAGR, volatility, max drawdown, Sharpe,
  Sortino, turnover, costs, taxes, net liquidation value.
- **Decision log:** every proposal/decision with rationale and alternatives.
- **UI (de):** portfolio overview + comparison chart, portfolio detail
  (positions, journal, decisions), create-portfolio wizard, data status,
  settings (investor/tax profile, broker), disclaimer.
- **MCP server:** read tools (portfolios, positions, performance, decisions,
  data status) and safe simulation tools (create portfolio, advance, run
  backtest); stdio + localhost HTTP.
- **Distribution:** self-contained bundles, Windows installer + portable
  zip, macOS dmg, Linux AppImage + tar.gz, portable mode, release workflow on
  tag, README (de/en), user guide (de).

## v0.2.0 — Continuous paper trading
Background scheduler (daily update), backups/restore, Telegram notifications
(opt-in), Vorabpauschale, withholding tax and credit, more corporate actions
(spin-off, delisting, merger cash), strategy config versioning UI.

## v0.3.0 — Reproducible research
Point-in-time observation store with `available_at`, feature snapshots
(Parquet/DuckDB), walk-forward runner with purging, SEC EDGAR fundamentals,
ECB/FRED macro, benchmark registry fixed before results.

## v0.4.0 — ML baselines
Naive → linear → LightGBM/CatBoost ranking models, model registry with
provenance, champion-challenger promotion gates, calibration report.

## v0.5.0 — Portfolio and risk
ETF look-through (provider-dependent holdings), concentration/currency/
sector risk, CVXPY optimisation, Monte-Carlo goal projection, crisis rules
(observe / review / act).

## v0.6.0 — Learning loop
Counterfactual engine, strategy variants with out-of-sample gates,
multi-agent comparison reports.

## v0.7.0 — Probabilistic forecasting
Quantile models (walk-forward `research/forecast.py`: naive, linear, LightGBM), conformal calibration, Chronos-2 benchmark (marked as
contemporary pretrained, not PIT-clean).

## v0.8.0 — Text and knowledge layer
ESEF/XBRL via Arelle, local LLM via Ollama/llama.cpp (Apache-licensed
weights), evidence-linked extraction, natural-language decision explanations.

## v0.9.0 — First product release
English UI and docs, themes `dark`, `hc-light`, `hc-dark` (plus `light`),
WCAG 2.2 AA audit, onboarding, opt-in update check, stability and data
migration guarantees.

## v1.0.0 — Stabilisation
Released 2026-12-12 (schema unchanged at revision 0016; v0.9.0 data opens
unchanged). Tax correctness fixes: order fees in the tax basis
(§ 20 Abs. 4 EStG), stock-for-stock merger (Aktientausch) as tax-neutral
corporate action (§ 20 Abs. 4a EStG), repealed 20,000 EUR delisting loss cap
(§ 20 Abs. 6 Satz 6 EStG, JStG 2024) no longer flagged. See `CHANGELOG.md`.

## v1.1.0 — Withdrawal planning
Released 2026-12-13 (schema unchanged at revision 0016; v1.0.0 data opens
unchanged). Withdrawal plans in the simulation (fixed amount, percent of value, indexed
by a user-entered rate) funded by pro-rata sales with fees and German tax on
the realised gains; annual withdrawal report; Monte-Carlo projection with
withdrawals, range (Reichweite), success probability and optional tax on
withdrawals; setup and detail UI; MCP tools.

## v1.1.1 — Patch
Released 2026-12-16 (schema unchanged at revision 0016; v1.1.0 data opens
unchanged). Tax rule table through 2027 (no `RULES_EXTRAPOLATED` on 2027
events) and custom broker fee profiles used by simulations. See `CHANGELOG.md`.

## v1.1.2 — Patch
Released 2026-12-18 (schema unchanged at revision 0016; v1.1.1 data opens
unchanged). Foreign-currency instruments are blocked with a reason instead of
never being traded; the English guide matches the English UI. See `CHANGELOG.md`.

## v1.1.3 — Patch
Released 2026-12-18 (schema unchanged at revision 0016; v1.1.2 data opens
unchanged). Strategies that cannot work as written are rejected with a reason, and
reloading or bookmarking a page inside the app works. See `CHANGELOG.md`.

## v1.1.4 — Patch
Released 2026-12-18 (schema unchanged at revision 0016; v1.1.3 data opens
unchanged). The net liquidation value stays visible after spin-offs and share
swaps, and portfolio pages and simulations are faster. See `CHANGELOG.md`.

## v1.1.5 — Patch
Released 2026-12-18 (schema unchanged at revision 0016; v1.1.4 data opens
unchanged). The decision list names reasons, received shares add simulation days
only when the portfolio holds them, and instrument ids and unknown pages display
correctly. See `CHANGELOG.md`.

## v1.1.6 — Patch
Released 2026-12-19 (schema unchanged at revision 0016; v1.1.5 data opens
unchanged). The net liquidation value is right after the turn of the year, share
splits count exactly once in the Vorabpauschale and price history, and adjusted
prices no longer jump at splits and dividends. See `CHANGELOG.md`.

## v1.1.7 — Patch
Released 2026-12-19 (schema 0017, additive; v1.1.6 data is migrated after an
automatic backup). Foreign withholding tax is credited correctly with church tax,
only closing prices are stored, late corporate actions are booked once,
savings-plan fees apply to the instalment only, counterfactuals use the prices
each simulated day had and a simulation no longer stops when the Vorabpauschale
tax exceeds free cash. See `CHANGELOG.md`.

## v1.1.8 — Patch
Released 2026-12-19 (schema unchanged at revision 0017; v1.1.7 data opens
unchanged). The latest finished trading day of Xetra and Euronext instruments
arrives with its closing price when Yahoo leaves the daily close empty. See
`CHANGELOG.md`.

## v1.2.0 — Real depot
Released 2026-12-19. Take over an existing depot as opening positions, add own
instruments by ISIN (with manual prices where there is no market data), trade the US
shares of the starter universe in EUR, and set savings plans per instrument with a
pause and separate ETF and stock fees. Schema 0019 (additive): v1.1.8 and older data
is migrated after an automatic backup, and older app versions cannot open it
afterwards. See `CHANGELOG.md`.

## v1.2.1 — Patch
Released 2026-12-19 (schema unchanged at revision 0019; v1.2.0 data opens
unchanged). A split on a day when the instrument's exchange is closed no longer
multiplies the portfolio value, and values stored wrong by v1.2.0 and older are
named and no longer pause purchases. See `CHANGELOG.md`.

## v1.2.2 — Patch
Released 2026-12-20 (schema unchanged at revision 0019; v1.2.1 data opens
unchanged). Return figures no longer count deposits and withdrawals as performance and
contain the costs of the first day and of money put into an empty portfolio, the net
liquidation value taxes the selling fee, and long portfolios open and simulate in seconds.
See `CHANGELOG.md`.

## v1.2.3 — Patch
Released 2026-12-20 (schema unchanged at revision 0019; v1.2.2 data opens
unchanged). A withdrawal plan no longer stops a portfolio for good, a simulation stopped
by a missing year-end fund price says why, and backups contain imported documents and
point-in-time figures. See `CHANGELOG.md`.

## v1.2.4 — Patch
Released 2026-12-20 (schema unchanged at revision 0019; v1.2.3 data opens
unchanged). A fund without a price at the start of the year is named in the tax notices;
the calculation is unchanged. See `CHANGELOG.md`.

## v1.2.5 — Patch
Released 2026-12-20 (schema 0020, no table changes; data of v1.2.4 and older is migrated
after an automatic backup, older versions cannot open it afterwards). A booked
Vorabpauschale no longer changes with prices added or corrected later. See
`CHANGELOG.md`.

## v1.2.6 — Patch
Released 2026-12-20 (schema unchanged at revision 0020; v1.2.5 data opens unchanged). A price
corrected after a day was simulated no longer changes the figures of that day, number fields
accept a decimal comma, and amounts with fractions of a cent are refused when a portfolio is
created. See `CHANGELOG.md`.

## v1.2.7 — Patch
Released 2026-12-20 (schema unchanged at revision 0020; v1.2.6 data opens unchanged). Weekly,
twice-weekly and monthly prices are no longer treated as daily ones in volatility, Sharpe,
Sortino, goal projection and optimiser. See `CHANGELOG.md`.

## v1.2.8 — Patch
Released 2026-12-20 (schema unchanged at revision 0020; v1.2.7 data opens unchanged). The CSV
of an existing depot is also accepted as a German Excel saves it (`;`, decimal comma,
`TT.MM.JJJJ`). See `CHANGELOG.md`.

## v1.2.9 — Patch
Released 2026-12-20 (schema unchanged at revision 0020; v1.2.8 data opens unchanged). The fund
holdings CSV is also accepted as a German Excel saves it, and rows with a cut-off decimal comma
in fund holdings and market data files are refused. See `CHANGELOG.md`.

## v1.3.0 — Daily depot message and real depots first

Schema 0022 adds portfolio type, archival and shadow alternatives (#367); v1.2.9 data migrates after a backup.
Daily and weekly messages with data warnings, the real-depot overview, real bookings
(#360), dividend and corporate-action notices (#377), year-end (#366), concentration
(#378), crisis and top-up (#379) proposals, keep/switch/rebalance/hybrid shadows
(#367, #382), self-update and the Labor area are described in `CHANGELOG.md`.

## v1.4.0 — Real depot in sync with the broker
Released 2026-12-25 (schema 0024; v1.3.0 data migrates after a backup). Savings plans (#381) and
dividends (#401) of a real depot are expected until confirmed, confirmed in bulk; differences are
found with the broker's depot statement (#380); an accepted proposal opens the pre-filled booking
form (#393); deposits and withdrawals reach the alternatives (#392); the January Vorabpauschale
debit is forecast per fund with a cash check (#404). See `CHANGELOG.md`.

## v1.5.0 — Proposals and alternatives that read right
Released 2027-01-01 (schema unchanged at 0024; v1.4.0 data opens unchanged). A hold shadow equals
the held depot to the cent (without own trades outside the savings plan; #402, #422) and
running alternatives are in the comparison report; no
concentration noise from broad world ETFs, single-stock drawdowns at review level, compact
proposal list (#403); yearly tax report of the closed year, on the depot, in Telegram and as
HTML/CSV (#405); an internet outage no longer costs a depot message (#417). See `CHANGELOG.md`.

## v1.5.1 — Alternatives started together
Patch release (schema 0024): alternatives started together are simulated independently and
existing ones are simulated again (#432). See `CHANGELOG.md`.

## v1.6.0 — Tax figures match the broker, answers from Telegram
Scope (open milestone):
- tax state from the broker: allowance used, loss pots, taxed Vorabpauschale (#406)
- answers from Telegram: confirm executions and dividends, accept or dismiss proposals (#407)
- real purchase lots from the broker's transaction history (#408)
- Telegram commands `/depot`, `/steuer`, `/offen`, `/hilfe` (#409)

## Later
Experiments only with proven value: offline RL (only once a baseline looks
beatable), graph and multimodal models.
