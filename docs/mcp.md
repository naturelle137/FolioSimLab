# MCP server

FolioSimLab exposes local simulation data to MCP clients. Results describe simulations
and are not investment, tax or legal advice; each tool result includes
`disclaimer: true`. No real broker or delete tool exists. Write tools create or advance
persistent simulations. Backtests and advances return a job ID; poll `get_job` for
completion or errors. Decimal amounts should be supplied as strings.

EUR amounts (`start_capital`, `savings_amount`, `withdrawal.amount`, `savings_plans[].amount`)
take at most two decimals and must be below 1,000,000,000,000. Anything else is rejected before
it is stored (`sim.invalid_config:<field> must ...`); nothing is rounded. To split an amount,
send whole cents (100 EUR in three parts: `33.34`, `33.33`, `33.33`).

## Stdio

Install the backend with `uv sync --frozen` in `backend`, then configure Claude Desktop
(or any MCP client supporting stdio) with the absolute path to the Python environment's
`foliosimlab` executable. Set `FOLIOSIMLAB_DATA_DIR` to use a specific data directory.
Example Claude Desktop configuration (replace paths; JSON backslashes on Windows must
be escaped):

```json
{"mcpServers": {"foliosimlab": {"command": "/absolute/path/to/backend/.venv/bin/foliosimlab", "args": ["mcp"]}}}
```

On Windows use `C:\\path\\to\\backend\\.venv\\Scripts\\foliosimlab.exe`; on macOS and
Linux use `.venv/bin/foliosimlab`. For bundled installations use the absolute path to
the installed FolioSimLab executable with the same `mcp` argument, for example
`C:\\path\\to\\FolioSimLab.exe`, `/Applications/FolioSimLab.app/Contents/MacOS/FolioSimLab`,
or `/path/to/FolioSimLab` on Linux. Bundle distribution is a separate roadmap item;
verify the executable path for the installed release.

Claude Code: `claude mcp add --transport stdio foliosimlab -- /absolute/path/to/foliosimlab mcp`
(use the platform-specific executable path above). Other clients can use the same
command and argument in their stdio server configuration.

## Instruments and currencies

`list_instruments` returns `currency` and `simulatable` per instrument. Only EUR instruments
can be simulated; `create_portfolio` and `run_backtest` with any other one fail with
`sim.currency_not_modelled:<id>`. A strategy that names an instrument outside
`instruments`, an unknown crisis benchmark or an unknown key is rejected too
(`sim.instrument_not_in_portfolio:<id>`, `sim.instrument_unknown:<id>`,
`sim.invalid_config`; see `docs/strategies.md`).

## Existing depot

`create_portfolio` and `run_backtest` take `opening_positions` in `config` (`isin`, `quantity`,
`avg_cost` per share in EUR with fees, optional `acquired`, `tradable`, `manual_price`) or
`opening_csv` (`isin,quantity,avg_cost[,acquired]`, see `docs/data-import.md`), not both.
`instruments` may then be empty. Errors: `sim.isin_unknown:<isin>`,
`opening.csv_invalid:<line>:<code>`; no price on or shortly before the first day fails the job with
`sim.opening_price_missing:<id>:<day>`; no trading day from the start date on fails it with
`sim.opening_no_trading_day:<start>`.

## Portfolio type, archive and delete

`list_portfolios` returns `kind` (`real` | `simulation`) and `archived`; `archived=true` lists the
archived ones. `create_portfolio` takes `kind` (default: `real` with opening positions, else
`simulation`). `update_portfolio(portfolio_id, name?, kind?, archived?)` renames, retypes, archives
or restores. `delete_portfolio(portfolio_id, confirm_name)` needs the exact name; it takes a backup
first and then removes the portfolio with its events (refused while a job runs). Archived portfolios
are not advanced by the daily run.

`record_vorabpauschale_debit(portfolio_id, year, amount, day)` records what the broker debited for
the Vorabpauschale (0: nothing). `get_portfolio` returns forecast and expected debit under
`vorabpauschale`.

`tax_year_report(portfolio_id, year)` returns what a closed tax year of a real depot came to
(gains and losses by pot, dividends, taxes withheld, foreign withholding, allowance, loss pots,
Vorabpauschalen), each figure marked `broker` or `estimate`. Not tax advice.

`record_real_transaction(portfolio_id, kind, day, …)` records what the broker actually did on a real
depot (`kind`: `buy`, `sell`, `savings_plan`, `dividend`, `fee`, `deposit`, `withdrawal`; `day` up to the
last calculated day, also in the past). Trades take `instrument_id`, `quantity`, `price`, `fee`; a
dividend `gross` and `withholding`; sale and dividend the tax the broker withheld (`kapest`, `soli`,
`kist`: entered, it replaces the estimate, left out the estimate stays). `reverse_real_transaction(
portfolio_id, sequence)` cancels a real booking by a reversal event. No broker connection, no orders;
refused on a simulation.

`reconcile_depot(portfolio_id, statement, as_of=None, book=None)` compares the broker's depot statement
(`statement`: the CSV text, generic `isin,quantity,avg_cost[,acquired]` or the ING "Depotübersicht") with a
real depot per position as of the statement date (`as_of`, else the date in the file, else the last
calculated day): `differences` (status `quantity`, `cost`, `quantity_cost`, `missing_in_app`,
`extra_in_app`, `unknown_isin`, with units, total cost and a plain-language `text`) and `matches`.
Without `book` nothing changes. `book` = a list of ISINs or `"all"` books those differences as real
position corrections (units and cost basis only, no cash, no sale; all or nothing) and returns the
comparison afterwards. An unknown format or unreadable row is refused with line and reason. No broker
connection; refused on a simulation.

## Counterfactuals

`run_counterfactual(portfolio_id, alternative, fork_date?)` replays a portfolio from
`fork_date` with `{"kind": "hold"}` (do nothing), `{"kind": "strategy", "strategy": {...}}`,
`{"kind": "version", "version": N}`, `{"kind": "skip", "decision_id": "..."}` or
`{"kind": "replay"}` and returns metric deltas and the diverging orders. The portfolio's
real history is not changed.

## Performance

`get_performance(portfolio_id, risk_free?)` always returns the complete answer, including the
daily `net_liquidation_value`; for long portfolios it takes several seconds. Only REST has
`net_values=false` to leave that value out.

## Projection

`project_portfolio(portfolio_id, projection)` runs the Monte-Carlo projection (a projection, not
a forecast) with the REST body fields `target`, `years`, `monthly_contribution` and optionally
`monthly_withdrawal`, `withdrawal_start_month`, `indexation` (% p.a.). It returns percentile paths,
`success_probability` and `depletion_month` (5/25/50; `null` = not depleted within the horizon).
Taxes, fees and inflation are not modelled.

## Withdrawal report

`get_withdrawal_report(portfolio_id)` returns the annual withdrawal report of a simulated
portfolio (same as `GET /api/portfolios/{id}/withdrawals`): per calendar year and in total gross
and net withdrawals, sales proceeds, realised gains, taxes (KapESt/Soli/KiSt, net of refunds),
fees, withdrawal rate (net / value at year start) and year-end value. `has_plan` is false and
`years` empty without a withdrawal plan. Money is a string; simulation, not investment advice.

## Decision explanations

`explain_decision(portfolio_id, seq)` (`seq` = 1-based position in the decision journal) returns
a German explanation built only from recorded facts: `sentences` each cite `facts` ids,
`source` is `template` or `llm:<model>`. A local-LLM text is used only if every number, date
and instrument in it occurs in the facts it cites; otherwise the template is returned with
`fallback_reason` and `violations`. Same data as `GET /api/portfolios/{id}/decisions/{seq}/explanation`.

## Streamable HTTP

Start `foliosimlab serve --port 8000 --mcp-http` and connect an MCP streamable HTTP
client to `http://127.0.0.1:8000/mcp/`. HTTP is disabled by default; the application
binds to loopback only. Only enable it for trusted local clients: they can read local
portfolio data and run simulations. Example Claude Code configuration:

```sh
claude mcp add --transport http foliosimlab http://127.0.0.1:8000/mcp/
```

The `foliosimlab://portfolios` resource provides summaries. The
`explain_last_decision` prompt supplies the latest recorded decision and a disclaimer.
