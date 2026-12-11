# Strategies (YAML configs, version 1)

A strategy config is a YAML mapping stored with the portfolio (`strategy_yaml`
in the API). `version` is required; unknown versions are rejected. Common
optional keys: `cash_reserve` (fraction never invested, default 0),
`min_order` (default 1 EUR), `deploy_threshold` (idle cash share that makes a
day a decision day, default 0.01). Decision days are: first clock day of a
month, days with a savings instalment, days with idle cash above the
threshold. Hard guardrails live in the portfolio setup, not here.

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
