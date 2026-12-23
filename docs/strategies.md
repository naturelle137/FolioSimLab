# Strategies (YAML configs, version 1)

A strategy config is a YAML mapping stored with the portfolio (`strategy_yaml`
in the API). `version` is required; unknown versions are rejected. Common
optional keys: `cash_reserve` (fraction never invested, default 0),
`min_order` (default 1 EUR), `deploy_threshold` (idle cash share that makes a
day a decision day, default 0.01). Decision days are: first clock day of a
month, days with a savings instalment, days with idle cash above the
threshold. Hard guardrails live in the portfolio setup, not here.

## Savings instalment and other cash

This section is about the portfolio's single savings amount, which the strategy allocates.
Savings plans per instrument (#258, `docs/architecture.md`) buy their instrument themselves,
before the strategy acts; for the strategy a day has no instalment then, so whatever cash it
spends is a normal order.
Every buy a strategy (or the crisis rule `rebalance`) plans goes through one
function, `split_savings` in `strategy/base.py`:

- Savings-plan fee conditions apply to at most the instalment(s) booked that
  day, spread over the buys in proportion to their amounts.
- All other cash (start capital, leftovers, proceeds) is a separate normal order
  with the normal order fee. It is ordered only if the day's total of it reaches
  both `min_order` and `deploy_threshold` of the portfolio value; otherwise it
  stays in cash. This holds on every day, so a leftover does not pay a minimum
  fee on the following day either. An instalment that could not be bought on
  its day (no price, guardrail, crisis pause) is other cash from then on.
- A part below `min_order` is not ordered on its own.
- `target_weights` has neither key: the default values apply.
- Days simulated before this rule keep one order per buy when a counterfactual
  replays them (`order_rules_from`, `docs/architecture.md`).

## Input checks
A strategy that could not work as written is rejected with 422 before anything
is stored or simulated (portfolio and backtest creation, REST and MCP; new
config versions; what-if strategies):

- Every instrument named in `instrument`, `core`, `satellites`, `universe` or
  `weights` must belong to the portfolio (`instruments`):
  `sim.instrument_not_in_portfolio:<id>`. On creation a foreign-currency
  instrument is reported as `sim.currency_not_modelled:<id>` instead.
- `instrument` and `core` must name an instrument (an empty line, `null` or a
  list is rejected) and `satellites` and `universe` must be lists:
  `sim.invalid_config` names the key.
- `crisis.benchmark` must exist in the instrument master:
  `sim.instrument_unknown:<id>`. It need not belong to the portfolio and may be
  in a foreign currency (price signal only, never traded).
- Only the keys listed on this page for the kind are accepted (`version`,
  `kind`, `crisis`, the common keys and the kind's own):
  `sim.invalid_config` names the unknown key. `target_weights` takes `weights`
  (instrument to share); `hold` has no keys of its own.

Portfolios stored before these checks are not re-checked: they open, continue
and replay as before. To save a new version for one, correct the named key or
instrument first. Variant grids are checked only for the values they
introduce.

```yaml
# passive world-ETF benchmark
version: 1
kind: passive
instrument: WORLD_ETF
```

```yaml
# static core-satellite; rebalancing: cashflow (never sells) | band (sells excess beyond band)
version: 1
kind: core_satellite
core: WORLD_ETF
core_weight: 0.7
satellites: [STOCK_A, STOCK_B, STOCK_C]   # equal weight
max_single_stock_weight: 0.10
max_direct_stock_allocation: 0.30
rebalancing: cashflow
band: 0.05
```

```yaml
# rule-based hybrid
version: 1
kind: hybrid
core: WORLD_ETF
universe: [STOCK_A, STOCK_B, STOCK_C, STOCK_D]
holdings: 3                    # satellite slots, each min(allocation/holdings, single weight)
max_single_stock_weight: 0.10
max_direct_stock_allocation: 0.30
factor_weights: {value: 1, quality: 1, momentum: 1}
min_advantage: 0.15            # score points (0..1) a challenger needs to replace a holding
tax_aware: true                # hurdle += unrealised gain share * 26.375 %
momentum_lookback_days: 365
momentum_skip_days: 30
value_window_days: 1095
quality_window_days: 730
```

Hybrid factors use price data only: value proxy (discount to the long-run
mean close), quality proxy (1 − max drawdown), 12-1 momentum. Each is an
average-rank percentile within the universe; the score is their weighted mean.
Instruments with less than `momentum_lookback_days` of history are excluded
and listed in the decision inputs. The strategy never sells at a gain unless
the score advantage clears the (tax-aware) hurdle; proceeds of a switch are
invested on the next decision day. The 26.375 % (KapESt 25 % + Soli) only
raises the hurdle, actual tax comes from the tax engine. Output is a
simulation, not investment advice.

## Switch (shadow alternatives of a real depot)
`switch` sells every tradable position outside `weights` on the portfolio's first
day (fee, FIFO tax and Teilfreistellung as for any sale), then invests the cash
left towards `weights` (which must sum to 1); positions marked not tradable stay.
On later days new money is invested towards the weights, nothing is sold. It is
used by the "switch" alternative of a real depot (`docs/architecture.md`, Shadow
alternatives) and can be chosen like any other kind.
```yaml
version: 1
kind: switch
weights: {WORLD_ETF: "1"}
```

## Rebalance (shadow alternatives of a real depot)
`rebalance` keeps `weights` (sum 1) with a threshold: on a day on which a weighted
position is more than `band` (default 0.05, absolute share of the weighted holdings and cash) off
its weight, the excess of the overweight positions is sold (fee, FIFO tax and
Teilfreistellung as for any sale) and the cash left is bought into the underweight ones in
proportion to their deficits. Within the band new money is invested towards the weights.
Without a price of a weighted instrument that day nothing is rebalanced. Positions outside
`weights` or marked not tradable stay.
```yaml
version: 1
kind: rebalance
weights: {WORLD_ETF: "0.6", STOCK_A: "0.4"}
band: "0.05"
```

## Crisis rules (observe / review / act)
Optional `crisis` block in any strategy config; part of the versioned strategy,
so thresholds change only through a new config version (next step on).
```yaml
crisis:
  benchmark: WORLD_ETF             # instrument for the benchmark metrics (store data)
  volatility_window_days: 20       # N daily returns (>= 2)
  annualisation_days: 252          # volatility * sqrt(this)
  act: pause_buys                  # pause_buys | rebalance
  rebalance_band: "0.05"           # rebalance only: trim above target + band
  portfolio_drawdown:   {observe: "0.10", review: "0.20", act: "0.30"}
  benchmark_drawdown:   {observe: "0.10", review: "0.20", act: "0.30"}
  benchmark_volatility: {observe: "0.25", review: "0.40", act: "0.60"}
```
Metrics use only data up to the simulated day: portfolio drawdown from the peak
of a time-weighted index (deposits and payouts removed, today's pre-trade
valuation), benchmark drawdown from the highest split-adjusted close, benchmark
volatility as the sample standard deviation of the last N daily returns. A
level is reached when a metric is **at or above** its threshold; the day's level
is the highest any metric reaches. Missing or stale data makes a metric
unavailable (never approximated); if none is measurable a `skipped` record
(`crisis_data_missing`) is written once and the level stays as it was.

The window counts returns between stored benchmark closes, not calendar days, and
`annualisation_days` is used as you set it: it is not adjusted to the prices. For a benchmark
with only weekly prices set `annualisation_days: 52` (monthly: 12), and note that
`volatility_window_days: 20` then spans about 20 weeks; with 252 the volatility would be far too
high. A benchmark whose latest close is older than 5 days is unavailable, so monthly prices are
measurable only on the few days after each price.

- `observe`: only the decision record (kind `crisis`) with all measured values.
- `review`: the same with an explanation; neither changes the ledger.
- `act`: the strategy-defined rule applies to that day's proposals.
  `pause_buys` rejects the strategy's buy orders (reason `crisis_pause`, cash
  stays cash; dividend reinvestment is not a strategy proposal and continues).
  `rebalance` (only `target_weights`, `core_satellite`; other kinds are "not
  modelled" and rejected at validation) replaces the proposals by trimming
  positions above target + band and buying deficits from cash on hand; sale
  proceeds are used on the following day while `act` persists.
  Orders still pass the guardrails: never leverage, never short.

A crisis record is written whenever the level changes (`observe`, `review`,
`act`, `resolved` back below all thresholds, `skipped`); the latest one is the
current level. REST: `GET /api/portfolios/{id}/crisis` (level, history); the
portfolio detail view shows the badge and history. Simulation only, not
investment advice.

## Config versions per portfolio
The creation config is version 1. Changing the strategy or the hard guardrails
(`max_position_weight`, `max_single_stock_weight`, `max_direct_stock_allocation`,
`min_cash_weight`, `max_monthly_turnover`) appends a new, immutable version
(table `strategy_config_version`, protected by triggers) with a reason. It is
effective from the next simulation step: the day after the portfolio's last
simulated day (the start date before the first run). Already simulated days
are never re-interpreted; the engine picks per day the latest version with
`effective_from <= day`, so a replay is deterministic. Every decision record
carries `config_version`. Instruments, tax profile and savings plan are not
versioned. REST: `GET /api/portfolios/{id}/strategy-versions`,
`GET .../strategy-versions/diff?to=N[&base=M]`,
`POST .../strategy-versions` (`reason`, optional `strategy_yaml`/`strategy`,
optional full `guardrails` set; 422 `sim.config_unchanged` for a no-op, 409
while a simulation job runs). UI: tab "Strategie" in the portfolio detail.
