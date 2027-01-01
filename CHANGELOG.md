# Changelog

All notable changes are documented here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versions follow [Semantic Versioning](https://semver.org/) (pre-release below 0.9.0).

## [Unreleased]

## [1.5.1] - 2027-01-01

Patch release. Schema unchanged at 0024. Simulation only, not investment advice.

### Fixed
- Alternatives started together (the default: keep the depot and switch into a world ETF) could take over each other's prices (#432): "keep the depot unchanged" then differed from the depot or had no value on some days. Each alternative is now simulated on its own; existing alternatives are simulated again by the first daily run. No schema change.

## [1.5.0] - 2027-01-01

Minor release. Schema unchanged at 0024: v1.4.0 data opens unchanged and no ledger event of a depot is rewritten; alternatives of a real depot are simulated again by the first daily run. Simulation only, not investment advice.

### Added
- A short internet outage no longer costs a depot message (#417): a run whose data providers were unreachable is retried the same day (after 5, 15, 45 and 120 minutes, only for what was missing); a Telegram message that could not be delivered is kept, also across a restart, and sent later naming its day. Proposals, notices and new decisions are never lost. The data page shows the recent runs, retries and late deliveries. No schema change.
- Tax year closed (#405): from 1 January a real depot shows the report of the closed year (gains and losses by pot, dividends, taxes withheld, foreign withholding by country, allowance, loss pots, Vorabpauschale of the year before), each figure marked "vom Broker" or "Schätzung", saved as HTML or CSV; sent once in Telegram in January. A reminder asks for the new year's Freistellungsauftrag at the broker; the confirmed amount applies to estimates from that year on. No schema change. Not tax advice.

### Changed
- Alternatives of a real depot run on identical cashflows (#402): they receive money only when the depot does, so an expected savings-plan execution reaches them once you confirm it, at the broker's price. **Keep the depot unchanged** also takes over the depot's confirmed dividends with the tax withheld, fees, position corrections and recorded Vorabpauschale debits; without sales and purchases of your own outside the savings plan its latest value equals the depot to the cent. The comparison report of a real depot includes its running alternatives and, if no benchmark is chosen, the world ETF, and names alternatives it has to leave out. A strategy that has not decided yet says so.
- Concentration hints (#403): a broad index fund without imported look-through holdings (MSCI World, ACWI, FTSE All-World and similar) is no concentrated position; narrow funds and single stocks are flagged as before; a fund with unknown index is only named as not assessed. Stored proposals on such funds are no longer listed (the decision records stay).
- A single holding's drawdown reaches the review level at most (#403); "Handeln" exists only for the configured depot and market crisis levels.
- Depot page (#403): a real depot starts with value, today's change and unrealised gain, followed by a compact proposal list (title, trigger, tax effect, accept/dismiss; details on demand). No schema change.

### Fixed
- Alternatives value every day with the closes the depot's own run of that day had (#422): a close that reached the app or was corrected after the depot simulated a day made "keep the depot" differ from the depot on that day. Alternatives already affected are simulated again by the next daily run. No schema change.

## [1.4.0] - 2026-12-25

Minor release. Schema 0024 (0023: expected savings-plan executions; 0024: expected dividends); v1.3.0 data (0022) migrates after a backup, and estimated dividends a real depot had booked are cancelled and listed as expected. Simulation only, not investment advice.

### Changed
- Dividends of a real depot are expected, never reinvested (#401): a due dividend shows as **erwartet** (estimated gross, foreign withholding, German tax, net) on the depot page, journal tab, start screen and in the daily message and dividend notice; holdings and cash change only on **Gutschrift bestätigen** (the real-booking form pre-filled with the estimates) or are never changed (**Ausgefallen**). Real depots that booked estimated dividends get them cancelled by `Reversal` events at the first start or update (with the reinvestment or payout, taxes settled again, valuations restated); they reappear as expected, sized on the units really held. A reinvested unit sold since keeps that dividend booked and records why. Simulations keep their dividend mode; alternatives of a real depot keep dividends as cash like the depot. An open fund distribution is counted in that year's Vorabpauschale (§ 18 Abs. 1 InvStG). Open ones older than 30 trading days are a data warning. Booking on a real depot is much faster: re-valuing the stored days reads each price file once instead of once per day. Schema revision **0024** (`dividend_expectation`, `savings_expectation.unverified`).

### Fixed
- The Vorabpauschale tax booked at the turn of the year stays when something dated before it is booked or cancelled later on a real depot (#412); before, both tax events were reversed and not booked again. If cash no longer covers the tax after a cancellation, the missing amount is booked as paid in (§ 44 Abs. 1 Satz 7 EStG) and cancelled again once unnecessary.

### Added
- Accepting a proposal on a real depot (#393: year end, concentration, crisis, top-up) records the answer and opens **Echte Buchung erfassen** pre-filled with the proposed order (instrument, quantity, date, last close of the proposal; all editable); a year-end realisation is a sale and then the re-purchase. A booking made this way is linked to the proposal in the decision log (`proposal_id` of `POST …/real-bookings`). Closing the form books nothing. No schema change.
- Real deposits and withdrawals reach the depot's alternatives as cashflows (#392): every alternative gets the same amount on the same day and invests or pays it by its own rules; real purchases, sales, dividends, fees and taxes are not copied. A cashflow booked or cancelled on a day already simulated recalculates the alternative from its start. No schema change.
- Savings plans of a real depot are expectations (#381): on a plan day the depot shows **erwartet** (amount, instrument) on the depot page, journal tab, start-screen card and in the daily message; no deposit, purchase or holding change is booked. **Bestätigen** opens a form pre-filled with date and amount, the user enters the broker's price, quantity and fee: a real savings-plan purchase plus a real deposit of what the broker took (cancelling the purchase makes the instalment expected again); **Ausgefallen** closes it without a booking. Per depot setting **Sparpläne automatisch zum Schlusskurs bestätigen** (off by default; on = booked at the simulated close as before; simulations are unchanged). Open expectations older than 5 trading days are a data warning of the daily message. API `GET /api/portfolios/{id}/savings-expectations`, `POST …/savings-expectations/confirm|fail?key=`, `expected_savings` and `auto_confirm_savings` in `GET /api/portfolios/{id}`, `PATCH` accepts `auto_confirm_savings`. Schema revision **0023** (`savings_expectation`, `portfolio.auto_confirm_savings`); existing real depots expect from the next update on, instalments already booked stay.
- Vorabpauschale forecast for real depots (#404): from 15 December the depot page shows per fund what the broker will debit in early January (value at the start of the year, Basiszins with source, Basisertrag, cap by the actual gain, Teilfreistellung, tax), the tax with the full Sparer-Pauschbetrag of the following year and with a Freistellungsauftrag of 0 here, and whether the depot's cash covers it. A real depot now books **no** estimated Vorabpauschale tax and no payment at the turn of the year: the debit is *erwartet* until **Abbuchung erfassen** (the broker's amount) or **Ausgefallen**; missing cash is booked as a deposit. The expected debit is listed with the open items. Telegram sends one message in the last week of December and one after the debit is recorded. The daily update fetches prices back to the start of the year for histories that begin later. API `POST /api/portfolios/{id}/vorabpauschale/{year}`, `vorabpauschale` in `GET /api/portfolios/{id}`, MCP `record_vorabpauschale_debit`. Simulations are unchanged. No schema change.
- Open items in one line (#401): start screen and depot page show "N Ausführungen offen · M Dividenden offen"; the list confirms all or selected items at their expected values (savings plan at the plan-day close, dividend at its estimate, marked **bestätigt ohne Abrechnung**) or fails them in one step. API `POST /api/portfolios/{id}/open-items`, `…/dividend-expectations/fail?key=`, `expected_dividends` in `GET /api/portfolios/{id}`, `expectation_key` for `POST …/real-bookings`, `unverified` in the journal.
- Reconcile a real depot with the broker's depot statement (#380): on the journal tab of a real depot **Depotauszug abgleichen** takes the generic CSV (`isin,quantity,avg_cost[,acquired]`, German Excel variants as for opening positions) or the ING **Depotübersicht** CSV (versioned adapter built from the documented column layout, synthetic fixture; format `ing-depotuebersicht` v1) and compares per position, as of the statement date (the date entered, else the one in the file, else the last calculated day): units, cost basis, positions missing here, extra positions here; matching positions are collapsed. A cost difference of one cent or less counts as equal. The chosen differences are booked as real `PositionCorrection` events (new ledger event, source `real`, journal label *Bestandskorrektur*): signed change of units and cost basis, no cash, no sale (added units form one lot on the statement date, removed units leave FIFO with their cost); afterwards the same statement shows no difference and holdings, lots, tax pots and valuations replay from the events. A file in an unknown format or with an unreadable row is refused with line and reason (`reconcile.import_invalid:<line>:<code>`) and nothing is booked; an ISIN outside the instrument list is shown but never booked; a fund correction in a closed year is refused like a fund purchase (Vorabpauschale already booked). API `POST /api/portfolios/{id}/reconcile` (diff) and `…/reconcile/book`, MCP `reconcile_depot`. No broker connection. No schema change.

## [1.3.0] - 2026-12-23

Minor release. Schema 0022 adds portfolio type, archival and shadow alternatives; v1.2.9 data (0020) migrates after a backup. Simulation only, not investment advice.

### Added
- Real bookings (#360): on a real depot the journal tab offers **Echte Buchung erfassen** for buy, sell, savings-plan execution, dividend (gross, foreign withholding, KapESt/Soli/KiSt withheld), fee, deposit and withdrawal, each with the real date (also in the past, up to the last calculated day), price, quantity and fee. Real bookings are ledger events with `source = real`; the journal marks them **echt** and the simulation's figures on a real depot **geschätzt**. A correction is a `Reversal` event (both stay in the journal; **Stornieren** cancels a booking with its fee and taxes). The broker's tax replaces the engine's estimate for that event, kind by kind (an entered 0 counts); the taxes of the depot are settled again after every booking, so estimated taxes after it follow the new events and real ones stay. A real dividend replaces the simulated one of the instrument (and its payout or reinvestment); a real purchase or sale replaces a simulated one of the same day and instrument. Replays order events by day, ignore cancelled ones, and restate the stored valuations from the booking day on. Not modelled and refused with a reason: fund purchases or distributions in a closed year (Vorabpauschale already booked), non-EUR instruments, instruments outside the depot, negative cash, units not held. API `POST /api/portfolios/{id}/real-bookings` and `…/{sequence}/reverse`, `origin`/`reversed_by`/`reversible` in the journal; MCP `record_real_transaction`, `reverse_real_transaction`. No broker connection, no orders. No schema change.
- Concentration proposal for real depots (#378): after the daily run a position above the weight threshold (default 20 %, fund look-through where holdings are imported) gets a **Vorschlag** on the depot page and via Telegram: weight and threshold, first redirect the savings plans (new split, months until below the threshold at current amounts), then a sale with fee and estimated tax (or "nicht modelliert"), and "Nichts tun". One open proposal per depot and position, 30 days quiet after an answer; accept/dismiss needs a reason and lands in the decision log. Settings **Hinweise für Echtdepots** switch the year-end and concentration rules on/off with thresholds (API `/api/settings/watch-rules`, MCP `get_watch_rules`, `set_watch_rules`, `concentration_proposals`). Nothing is executed. No schema change.
- Data warnings in the daily message (#357): last close older than N trading days (default 3), manual price with its age, missing close and failed advance, per depot and instrument name; a run in which no held instrument got a fresh price is reported as a data problem. Quiet days (day change below the threshold, default 1 %, no warning, no new decision) send nothing; warnings always send. Settings `quiet_pct`, `stale_days` and per-depot opt-in.
- Crisis review and opportunity top-up proposals for real depots (#379): after the daily run a holding at or beyond the crisis level (drawdown from its highest adjusted close; *review* threshold default 20 %, *observe* half, *act* one and a half times) gets a **Krisenprüfung** proposal with the drawdown, comparable completed earlier falls of the same instrument from the cached history (depth, months from trough to recovery), fee and estimated tax of selling the whole holding now (or "nicht modelliert") and "Nichts tun" as alternative; a holding with an active savings plan at least X % (default 15 %) below its 52-week high or 200-day mean gets a **Nachkaufvorschlag** for one instalment as one-off top-up, with the fee of a single order against the plan execution. Both rules are on/off with thresholds under *Hinweise für Echtdepots* (`crisis`, `opportunity` in `/api/settings/watch-rules`, MCP `set_watch_rules`); one open proposal per rule and instrument, 30 days quiet after an answer, at most two new proposals per rule and depot within seven days; accept/dismiss needs a reason and lands in the decision log; sent via Telegram (`new_decision`). Missing, stale or too short history or a missing adjustment factor is reported as `not_modelled`, never filled. API `GET/POST /api/portfolios/{id}/market-watch[/evaluate|/{proposal}/response]`, MCP `market_watch_proposals`. Nothing is executed. No schema change.
- Rebalance and hybrid shadows for a real depot (#382): **Alternativen mitlaufen lassen** also offers *rebalancing* (new strategy kind `rebalance`: target weights from the opening state or entered via `weights`, 5-point threshold, sales pay fee, FIFO tax and Teilfreistellung) and the *hybrid strategy* (world ETF as core, the depot's stocks as pool, same cashflows); four shadows per depot at most, chosen by checkbox. Strategy shadows carry `in_sample_until` (the days between take-over and creation were chosen with hindsight) and a label per row. The weekly digest of a depot with shadows gets **Dein Depot vs. Alternativen**: best and worst alternative since the take-over in EUR after tax. No schema change.
- Dividend and corporate-action notices for real depots (#377): Telegram, depot page, API and MCP describe booked dividends (gross, withholding tax, creditable part, KapESt/Soli/church tax, net, allowance used) and splits, mergers and spin-offs (quantity and cost basis before and after). Only booked events are described; a refused action becomes a "not modelled" notice. No schema change.
- Year-end proposal (#366): in the last weeks of the year a real depot gets a proposal to realise gains up to the remaining Sparer-Pauschbetrag. It is advice only, never executed, and can be accepted or dismissed. No schema change.
- Depot positions show instrument names, price dates, daily change and gain, with tabs and collapsed routine notices (#364).
- Local model choices include qwen3.5:4b, qwen3.5:9b and gpt-oss:20b (#344).
- Opening-decision explanations accept ledger sequence numbers in fact IDs (#345).
- Shadow alternatives for a real depot (#367): **Alternativen mitlaufen lassen** on the depot page creates linked simulated portfolios from the depot's opening state with the same deposits, savings plans, fees and taxes: *keep as is* and *switch everything into a world ETF* (default benchmark `msci-world`). The switch sells all tradable positions on day one with fee, FIFO tax and Teilfreistellung, then buys the ETF with what is left (new strategy kind `switch`; savings plans are redirected to the ETF). Section **Vergleich mit Alternativen**: value and value after tax if sold per alternative, EUR difference since the take-over, chart and one sentence each. The shadows advance in the daily run, are left out of overview, messages and the MCP list, and appear in the comparison report with `identical = true`; at most four per depot. API `POST/GET /api/portfolios/{id}/alternatives`, `shadow_of` in `GET /api/portfolios/{id}`. Schema revision **0022** adds `portfolio_shadow`. Not modelled: bookings made on the depot after creation are not copied.
- Lab area (#365): **Forschung** and **Wissen** move into one **Labor** entry that appears in the navigation once switched on in Settings or once a lab page was opened (remembered in the browser storage; no backend change). Empty states show no CLI commands (forecast, model hints, calibration note) but explain in words and link to the UI. The target projection form shows the depot's current value and is pre-filled with the monthly amount of the savings plans running now.
- Weekly digest on Telegram (#358): once per week after the last trading day up to a chosen weekday (default Friday; a holiday moves it to the day before) each depot gets value, change of the week and the year (EUR and %), dividends of the year, realised gains and taxes of the year (tax engine) and Sparer-Pauschbetrag used and left, marked "geschätzt" for taken-over positions and "nicht verfügbar" when a price is missing or the case is not modelled. New event `weekly_digest` and setting `weekly_weekday` (`GET/PUT /api/notifications`), `?kind=weekly` on preview and test message (also MCP `notification_preview`), Settings section with weekday and a daily/weekly preview toggle. `perf/depot_summary.py` gains `realised`. German/English, same disclaimer and chunking as the daily message. No schema change.
- Portfolio type and housekeeping (#359): a portfolio is a **Echtdepot** (real depot) or a **Simulation**, chosen at creation (a take-over from opening positions defaults to real), changeable later, shown as a badge on the overview, the depot page, the depot list and in the Telegram message (`Depot „X“ (Echtdepot) – Stand …`). First-run setup offers **Bestehendes Depot übernehmen** next to **Erstes simuliertes Depot**. Actions menu per portfolio: rename, change type, archive (hidden from the overview, not advanced by the daily run, not in messages; restorable under **Archiv**) and delete (name typed to confirm; a backup `…-before-delete.zip` is taken first, then the portfolio and its events, decisions and versions are removed; the immutability triggers are lifted only inside that one transaction). API `PATCH /api/portfolios/{id}` (`name`, `kind`, `archived`), `DELETE /api/portfolios/{id}`, `GET /api/portfolios?archived=true`, `kind` in `POST /api/portfolios`; MCP `update_portfolio`, `delete_portfolio` (needs `confirm_name`), `kind` in `create_portfolio`. Schema revision **0021** adds `portfolio.kind` and `portfolio.archived`; existing portfolios with opening positions become real depots.
- One-click self-update (#362): with the update check on, the notice reads "Version X verfügbar – Jetzt aktualisieren" and shows the release's changelog section. One click downloads the asset for this installation from `github.com` (HTTPS only; redirects only to GitHub's own domains), verifies it against the release's `SHA256SUMS`, takes a data backup, swaps the program directory, restarts (exec; exit code 75 under a systemd service with `Restart=on-failure`) and shows the new version. Nothing from the download is run before the checksum matched. Any failure keeps the old version running and names the reason; **Zurück zur vorherigen Version** restores the previous program and the pre-update backup for one release, and a new version that does not come up is rolled back automatically at the next start. Optional automatic update (`auto_install`, off by default, needs the check). Scope: Linux AppImage and `.tar.gz`, Windows portable `.zip` (the Windows swap runs through a batch script and has no CI coverage); Windows installer and macOS `.dmg` show the download link (`manual_reason`). New `app/updater.py`; API `GET /api/update/status`, `POST /api/update/install|rollback|acknowledge`; `GET /api/update` gains `installable` and `manual_reason`; release notes are no longer cut at 600 characters (4000). No schema change.
- FolioSimLab mark and wordmark in the app (#361): header (on-dark lockup, dark in every theme), browser tab and window (`favicon.svg`, `favicon-32.png`), disclaimer dialog, start screen and onboarding welcome, all from `assets/brand/`; the scaffold `logo.svg` is gone. Linux: `FolioSimLab install-desktop` writes the `.desktop` entry and hicolor icons to `~/.local/share` (`uninstall-desktop` removes them); the AppImage carries entry and icons; Windows/macOS use `icon.ico`/`icon.icns` from the brand kit. No schema change.
- Start screen shows real depots first (#363): a depot taken over from a real one is listed under **Echtdepots** with value, change today / week / year to date / since purchase (EUR and %), unrealised gain, estimated tax and net value if everything were sold (trial sale on the tax engine, fees included), Sparer-Pauschbetrag used and left this year, dividends this year and expected for the next 12 months (gross dividends per share of the last 12 months, split-adjusted, × current quantity; marked as estimate), next savings plan and data warnings (last known close with date and age, tax notices). Simulations follow under **Simulationen**; the TWR/XIRR/last-decision line is gone for taken-over depots. `perf/depot_summary.py` gains week/YTD change, `tax_if_sold`, `allowance`, `dividends` and `kind` (`real` = opening positions); new `GET /api/portfolios/{id}/summary` and MCP tool `depot_summary`. Tax-if-sold on taken-over lots is an estimate (average cost, earlier allowance use unknown). No schema change.
- Daily Telegram message per depot (#356): value, change vs the previous trading day and since start (EUR and %), unrealised gain vs cost basis, the three biggest movers by EUR impact **with instrument names**, next savings-plan instalment (date, amount) or "paused until …". No message when no depot advanced (weekend, exchange holiday, no portfolios); the counts-only line is gone. Valuation uses the last known close and names it with date and age when today's close is missing (never an invented price). New read model `perf/depot_summary.py`; `GET /api/notifications/preview` returns the text and the structured summary (also MCP tool `notification_preview`); "Send test message" sends that same text. Split at Telegram's 4096 characters; German/English; ends with "Simulation, keine Anlageberatung". Optional `depots` setting (API) limits the depots; default all. AGENTS.md rule on missing data clarified. No schema change.
- Shares without a EUR listing (#343): enter only the home listing under **Data → Add an instrument** and the EUR close of each day is derived as home close ÷ ECB reference rate of the same day (a day without a rate has no price, nothing is interpolated). The prices are stored as `yahoo-derived` and marked in the data status, the holdings and the journal; dividends and splits come from the home listing. Adding the EUR ticker later keeps the derived history and bookings, also while a portfolio holds the share. A home listing in EUR is refused. No schema change.
- Dividend reinvestment only above a minimum net amount (#342): optional `reinvest_min_amount` (EUR, net after tax) with `dividend_mode=reinvest`. A dividend whose net amount is below it is paid out; at or above it is reinvested (equity reinvest fee applies as before). Set at creation (wizard, REST, MCP `create_portfolio`) and changed as a new config version (strategy tab, `POST /api/portfolios/{id}/strategy-versions`, effective from the next simulation step; omitted in `guardrails` it stays, `null` removes it). The dividend decision records `rule` (`below_minimum` / `minimum_reached`) and the minimum. Refused with payout/split mode, 0, or sub-cent amounts. Configs and versions without a minimum behave and hash as before; no schema change.

## [1.2.9] - 2026-12-20
Patch release (not a pre-release); tagged `v1.2.9`. Simulation only, not investment advice. Schema unchanged at 0020 (checked on `main`): v1.2.8 data directories open as they are, including an imported fund holdings version. The upgrade matrix includes v1.2.8. No other changes to features.

### Changed
- Version 1.2.9 (backend, packaging specs, installer script, guides, READMEs).
- `data holdings import` (ETF look-through) reads a CSV as a German Excel saves it (#333): without `--delimiter`, `;` is tried if the required columns are not found with `,`; weights accept a decimal comma; a file that is not valid UTF-8 is read as Windows-1252; German default column names (`Gewicht`, `Gewichtung`, `Währung`, `Sektor`, `Branche`, `Land`, `Standort`). A weight with a thousands separator or more than one separator is refused with its line number. Stored data is unchanged and no schema change.

### Fixed
- Fund holdings import: an unquoted decimal comma with a percent sign in a `,` separated file (`4,5%`) is refused too (#339). A row whose column right after the weight holds digits followed by `%` (with or without a space) is refused with its line number, for `currency`, `isin`, `name`, `sector` and `country`, also without surplus cells. Nothing is stored; stored versions are unchanged.
- Market data CSV (bars and corporate actions): an unquoted decimal comma (`100,5`) no longer imports the cut-off value (100) without a message (#335). A row with a non-empty cell beyond the header, or showing shifted decimals before an empty surplus cell, is refused with file and line; other empty trailing cells stay accepted. A row that lacks a required cell is refused with its line instead of crashing. Already cached rows are not changed: import a corrected file again.
- Fund holdings import: an unquoted decimal comma in a `,` separated file (`4,5`) no longer stores the cut-off weight (4 %) without a message (#334). A row with a non-empty cell beyond the header, or showing the shifted decimals in the column after the weight, is refused with its line number and nothing is stored; empty trailing cells stay accepted. Already imported versions are not changed: import a corrected file again.

## [1.2.8] - 2026-12-20
Patch release (not a pre-release); tagged `v1.2.8`. Simulation only, not investment advice. Schema unchanged at 0020: v1.2.7 data directories open as they are. The upgrade matrix includes v1.2.7. No other changes to features.

### Changed
- Version 1.2.8 (backend, packaging specs, installer script, guides, READMEs).
- The CSV of an existing depot (form, API, MCP) can be saved by a German Excel (#328): `;` as separator (the header row decides), a decimal comma, and `TT.MM.JJJJ` dates next to `JJJJ-MM-TT`. In files with `,` a decimal comma is accepted inside quotes; unquoted content is read as before. Thousands separators and ambiguous numbers (`1.234` with `;`, `"1,234"` with `,`) are refused, and an unreadable number is reported as such (`opening.csv_invalid:<line>:quantity_format` or `avg_cost_format`) instead of "greater than 0". Column names, the 500 row limit, API answers and stored data are unchanged.

## [1.2.7] - 2026-12-20
Patch release (not a pre-release); tagged `v1.2.7`. Simulation only, not investment advice. Schema unchanged at 0020: v1.2.6 data directories open as they are. The upgrade matrix includes v1.2.6. No new features.

### Changed
- Version 1.2.7 (backend, packaging specs, installer script, guides, READMEs).

### Fixed
- Weekly or monthly prices (for example typed in by hand) are no longer treated as daily ones (#321), which gave far too high volatility, Sharpe, Sortino, projection values and optimiser returns. A series is daily if at most 10 % of its steps are longer than 5 calendar days (project threshold); daily series give the same results as before. Otherwise volatility, Sharpe and Sortino are annualised with the observed number of steps per year and flagged (`performance.prices_not_daily`, `steps_per_year`; also in compare, counterfactual, comparison report version 2 and walk-forward report version 8), the goal projection answers `prices_not_daily` unless a benchmark with daily prices is given, and the optimiser stops with `prices_not_daily`. No schema change; ledger, booked taxes and stored values are unchanged.
- Prices entered two or three times a week no longer count as daily ones (#325), which gave too high volatility, Sharpe, Sortino, projection values and optimiser returns. A series is now daily only if, besides the step rule of #321, not more than 20 % **and** more than 5 of the weekdays between its first and last day are without a price (project thresholds). Otherwise the behaviour of #321 applies (observed steps per year, flag, `prices_not_daily`, benchmark as way out). Daily series with exchange holidays, a few days around Christmas and time with an empty portfolio give the same results as before. Comparison report version 3 and walk-forward report version 9. No schema change; ledger, booked taxes and stored values are unchanged.

## [1.2.6] - 2026-12-20
Patch release (not a pre-release); tagged `v1.2.6`. Simulation only, not investment advice. Schema unchanged at 0020: v1.2.5 data directories open as they are. The upgrade matrix includes v1.2.5. No new features.

### Changed
- Version 1.2.6 (backend, packaging specs, installer script, guides, READMEs).
- Number fields accept a decimal comma or point (#318): portfolio wizard, first start, savings plans, existing depot, guardrails, allowance share and fee profiles. Thousands separators are refused, and in German `1.234` is refused as ambiguous, also where `0.001` was accepted before (type `0,001`). A refused value is named at the field; stored values show the comma in German. API, CSV formats and stored data are unchanged.

### Fixed
- A start capital, savings amount or withdrawal with fractions of a cent is now rejected when the portfolio is created over the API or MCP (HTTP 422), as savings plans already were (#317). Before, the portfolio was stored and every simulation run stopped. Non-finite and absurdly large amounts, including savings plan amounts, get a 422 instead of an internal error. Portfolios created earlier with such an amount stay readable; their run now names the reason and asks for a new portfolio. No schema change.
- Risk figures, the optimiser's trade list (current weights, invested value) and the withdrawal projection with tax use the same prices as the stored portfolio value (#314). A close corrected after the day was simulated no longer changes them. If the stored value cannot be reproduced from any known close (portfolios simulated before v1.1.7), they are left out with the reason (risk status `price_changed`, trade list status `price_changed`, projection flag `tax_price_changed`). No schema change.
- Weight and profit/loss in the holdings table use the same prices as the stored portfolio value (#310). A close corrected after the day was simulated no longer changes only the table. If the stored value cannot be reproduced from any known close (portfolios simulated before v1.1.7), the table leaves weight and profit/loss out and says why. No schema change.
- The net liquidation value of a past day uses the same prices as its market value (#309). A close corrected after the day was simulated no longer changes only the net value. If the stored value cannot be reproduced from any known close (portfolios simulated before v1.1.7), the day has no net liquidation value and the flag `performance.liquidation_price_changed` says why. No schema change.

## [1.2.5] - 2026-12-20
Patch release (not a pre-release); tagged `v1.2.5`. Simulation only, not investment advice. Schema 0020 (no table changes): data of v1.2.4 and older is migrated on first start after an automatic backup, and v1.2.4 and older cannot open it afterwards. The upgrade matrix includes v1.2.4. No new features.

### Changed
- Version 1.2.5 (backend, packaging specs, installer script, guides, READMEs).

### Fixed
- A price added or corrected later no longer changes a Vorabpauschale that is already booked (#304). It is now recorded in the ledger (event `Vorabpauschale` per fund and year, shown in the journal) and a later sale deducts that record; the notice about a late start price stays. Years booked up to v1.2.4 are read with the prices the booking run saw (stored since v1.1.7). Schema 0020 (no table changes): older versions cannot open the data afterwards.

## [1.2.4] - 2026-12-20
Patch release (not a pre-release); tagged `v1.2.4`. Simulation only, not investment advice. Schema unchanged at 0019: v1.2.3 data directories open as they are. The upgrade matrix includes v1.2.3. No new features.

### Changed
- Version 1.2.4 (backend, packaging specs, installer script, guides, READMEs).

### Fixed
- A fund without a price at the start of a year no longer gets a Vorabpauschale without any note (#302). If the first price of the year is dated after 10 January, the portfolio page and the performance API (also via MCP) name fund and year (flag `vorabpauschale_start_price_late`, `tax_notices` with `instrument_id`, `name`, `year`), also when the tax is 0. The calculation, booked events and net liquidation values are unchanged and no price is estimated. The hint at the manual price form and both user guides now ask for a January and a December price. No schema change.

## [1.2.3] - 2026-12-20
Patch release (not a pre-release); tagged `v1.2.3`. Simulation only, not investment advice. Schema unchanged at 0019: v1.2.2 data directories open as they are. The upgrade matrix includes v1.2.2. No new features.

### Changed
- Version 1.2.3 (backend, packaging specs, installer script, guides, READMEs).
- Browser tests start their own server on a free port and never reuse a running one, so they test the build of the checkout (#295). Development only; the app is unchanged.

### Fixed
- A withdrawal plan no longer stops a portfolio for good (#292). Percent plan: a missing price on the day the yearly base is taken is retried on the next day, as documented, instead of failing every later run. A withdrawal sells no position whose sale would bring no more than its fee: the other positions raise the amount, what cannot be sold stays in the portfolio, and the decision names it. Affected portfolios continue with the next simulation run. Days already simulated, their replays and counterfactuals are unchanged. No schema change.
- A simulation that stops because a fund has no price at the end of a year says why (#293): the portfolio page and the scheduler run history name the fund, the year and the way out (a price dated 27 to 31 December) in German and English, instead of a generic message. The job error is `sim.vorab_price_missing:<instrument>:<year>` with `error_params` (also CLI and MCP). The form for manual prices says that funds need these prices. The stop itself and the tax calculation are unchanged; no schema change.
- Backups contain the original files of imported documents (`documents/`) and the point-in-time figures (`observations/`), including automatic backups (#294). Until now a restore into an empty data directory listed documents without their original and accepted facts without their figure. Restore replaces both directories with the backed-up state; archives of v1.2.2 and older stay restorable and leave existing files as they are. Importing a document again stores a missing original without creating a second entry. Archives with these files cannot be restored with v1.2.2 or older. No schema change.

## [1.2.2] - 2026-12-20
Patch release (not a pre-release); tagged `v1.2.2`. Simulation only, not investment advice. Schema unchanged at 0019: v1.2.1 data directories open as they are, and v1.2.1 opens them again after a clean exit. The upgrade matrix includes v1.2.1. No new features.

### Changed
- Version 1.2.2 (backend, packaging specs, installer script, guides, READMEs).

### Fixed
- Return figures contain the costs of money put into an empty portfolio (#289): a first instalment after the first day, or paying in again after everything was withdrawn, is measured from the money paid in, so TWR, CAGR and maximum drawdown no longer show 0 % (or too little loss) there. CAGR annualises from the first day with money in the portfolio. Volatility, Sharpe, Sortino, the projection sample, the crisis rule and everything stored are unchanged; portfolios that were never empty at the start of a day keep their figures. Walk-forward report version 7. A stored variant evaluation of version 6 is not adoptable if the fee profile charges fees and the portfolio has no starting capital and no taken-over positions, or has a withdrawal plan: evaluate again (`variants.evaluation_outdated`). No schema change.
- The overview and the portfolio page open in under a second instead of up to a minute with several long portfolios (#284): the overview computes each portfolio once, a portfolio page only its own, and neither runs the hypothetical sale of all positions on every day. Figures and notices are unchanged. REST: `performance?net_values=false` and `compare?details=true`; the default answers are unchanged, `compare` and the projection are just faster.
- Return figures contain the costs of the first day (#283): for a series that starts on a portfolio's first day, TWR, XIRR, CAGR and maximum drawdown are measured from the money paid in that day, not from the value left after the first fees. This applies to the performance API, comparison report, counterfactuals, the overview comparison chart and every walk-forward fold, so these figures are lower than before wherever the first purchase cost something. Volatility, Sharpe, Sortino, the projection sample, the crisis rule and everything stored are unchanged. Walk-forward report version 6. A stored variant evaluation of an earlier version is not adoptable if the fee profile charges fees: evaluate again (`variants.evaluation_outdated`). No schema change.
- Simulating many years no longer takes about a minute (#285): the database uses write-ahead logging and a simulated day no longer waits for the disk; comparison benchmarks and walk-forward folds use unsynced scratch databases. Results are unchanged. A power cut can now lose the last simulated days (never a part of a day); the next run simulates them again. Your own entries are saved as before. Where the drive does not support this, the previous mode is used. If you copy the data directory by hand, close the app first. No schema change.
- The net liquidation value deducts the fee of the hypothetical sale from the taxable gain, as a real sale does (§ 20 Abs. 4 Satz 1 EStG), so it is slightly higher than before wherever tax is due or a loss is realised (#279).
- On days that v1.2.0 and older stored wrong for a split on a closed day, the net liquidation value starts from the correct positions value (#279). The stored and displayed values stay.
- A split that a data update brings before the next simulation run no longer divides the price of shares that are not split yet: holdings, risk, optimiser, projection and net liquidation value stay as they were until the run books it (#279).
- Walk-forward CAGR and maximum drawdown no longer count deposits and withdrawals (savings, savings plans, withdrawals, paid-out dividends) as performance (#278), so the drawdown gate of strategy variants judges the strategy. Report version 5; reports without external flows keep their figures. A variant evaluation stored before this fix is not adoptable for a portfolio with such flows: evaluate again (`variants.evaluation_outdated`). No schema change.

## [1.2.1] - 2026-12-19
Patch release (not a pre-release); tagged `v1.2.1`. Simulation only, not investment advice. Schema unchanged at 0019: v1.2.0 data directories open as they are. The upgrade matrix includes v1.2.0. No new features.

### Changed
- Version 1.2.1 (backend, packaging specs, installer script, guides, READMEs).

### Fixed
- A value that v1.2.0 and older stored wrong for a split on a closed day no longer pauses purchases for good (#275): the portfolio drawdown rule uses the correct value from the next simulated day, so a false pause is resolved. Stored values and earlier decisions are unchanged and missed purchases are not booked. The comparison report (UI, JSON, Markdown, HTML), the overview page and counterfactual results name the affected days. A day whose market data changed since it was stored is not recognised. No schema change.
- Portfolios that stored a wrong value for a split on a day without a price (v1.2.0 and older) now say so: the portfolio page names the affected days and instruments, and the performance API flags those days `performance.split_closed_day_value` with `split_closed_day_instruments` (#273). Nothing stored is changed. The net liquidation value of such a day is computed from the wrong stored value, so it stays wrong and can differ from the one v1.2.0 showed. No schema change.
- A split whose ex-date has no price for that instrument (exchange closed, missing bar) no longer multiplies the position's value until the next price (#270): a carried-over close is divided by the split ratio, in the simulation, holdings, risk, net liquidation value and optimiser. A depot take-over starting on a split's ex-date is valued per share as held before the split. Values and decisions already stored are not recalculated; a portfolio that contains such a day keeps them, and a replay or counterfactual of it can differ from there on.
- The scheduler no longer reports a failed run for a depot take-over starting on a weekend or holiday: it waits for the first prices until 5 days after the start date (#270).

## [1.2.0] - 2026-12-19
Feature release (not a pre-release); tagged `v1.2.0`. Simulation only, not investment advice. Schema 0019 (additive: table `savings_plan_version` in 0018, instrument master columns `data_from`, `user_added` in 0019): data directories of v1.1.8 and older are migrated on first start after an automatic backup, and older app versions cannot open them afterwards. The upgrade matrix includes v1.1.8.

### Added
- Take over an existing depot (#256): ISIN, quantity, average cost per share and optional acquisition date as the starting holdings of a portfolio, by form, CSV, REST or MCP. The take-over value is an external inflow (no performance), each position is one tax lot at the average cost, and positions marked not tradable are held but never traded.
- Own instruments by ISIN (#257): name, share or ETF with fund tax type, dividend country and Yahoo ticker, in the UI (**Data**), CLI (`foliosimlab instruments`) and REST (`/api/instruments`). Tickers are suggested and must return daily EUR prices before saving. Foreign shares need their home listing for splits and dividends.
- Manual prices (date and EUR price) for instruments without market data, marked as manual in the data status and holdings; they are part of every backup. Giving such an instrument a ticker later moves its manual prices to `market/retired/`.
- Savings plans per instrument (#258): several plans per portfolio with instalment, day, first and optional last month and a pause; later changes are stored as a new version. Journal and decisions name the plan that executed.
- Broker fee profiles (#258): separate savings-plan fees for ETFs and stocks, an optional venue fee per single order and an own price for reinvesting stock dividends. Existing portfolios keep their fees.
- User guides: running FolioSimLab as a background service on Linux, Windows and macOS.

### Changed
- Version 1.2.0 (backend, packaging specs, installer script, guides, READMEs, screenshots).
- The US shares of the starter universe are traded in EUR through their European listing (Xetra, Exxon Mobil: Vienna); splits and dividends come from the US listing, dividends converted at the ECB rate of the ex-date, US withholding tax credited as before. The first data update moves their cached USD prices to `market/retired/`. Portfolios created earlier keep treating them as foreign, continue unchanged and reject them in savings plans with a reason.
- Prices of some of these shares start later, where Yahoo's history of the EUR listing is wrong or missing: Microsoft 09/2010, JPMorgan 02/2012, Visa 05/2014, NVIDIA 05/2017, Exxon Mobil 06/2017, Procter & Gamble 07/2019.

### Fixed
- Installed apps can update market data and add own instruments again (#268): the packages lacked the YAML files with the starter universe, macro series and research and model settings, so both failed.
- Taking over an existing depot no longer stops when one exchange is closed on the first day (#264): the position is valued at its latest close of the 5 days before, and the opening decision and the portfolio page name that price date. No later price is used.
- A take-over that cannot be booked because there is no trading day from the start date on now fails with a visible reason instead of finishing without booking anything (#264).
- The packaged app's `serve` command shows the UI again instead of `{"detail":"Not Found"}`: without `--static-dir` it serves the bundled frontend, like `desktop` (#259). `FOLIOSIMLAB_STATIC_DIR` now also overrides the bundled frontend for `desktop`.

## [1.1.8] - 2026-12-19
Patch release (not a pre-release); tagged `v1.1.8`. Schema unchanged at 0017: v1.1.7 data directories open as they are. The upgrade matrix includes v1.1.7. No new features.

### Changed
- Version 1.1.8 (backend, packaging specs, installer script, guides, READMEs).

### Fixed
- The latest finished trading day is no longer missing when Yahoo leaves its close empty, as seen for Xetra and Euronext instruments (#252): the newest row then takes `regularMarketPrice` from Yahoo's chart metadata, if it was traded on that day and the session is over; the bar's source reference ends in `:regularMarketPrice`. Older rows without a close stay missing; no price is estimated. No schema change.

## [1.1.7] - 2026-12-19
Patch release (not a pre-release); tagged `v1.1.7`. Schema 0017 (additive: table `sim_price_basis`, #246): v1.1.6 (and older) data directories are migrated on first start after an automatic backup, and older app versions cannot open them afterwards. The upgrade matrix includes v1.1.6. No new features.

### Changed
- Development: E2E screenshots are written to `test-results/` unless `E2E_SCREENSHOT_DIR` names a folder, so running the gate no longer rewrites committed images (#237). `E2E_SCREENSHOT_DIR` replaces `UPDATE_DOC_SCREENSHOTS`.
- Version 1.1.7 (backend, packaging specs, installer script, guides, READMEs).

### Fixed
- A simulation no longer stops with an error when the tax on the Vorabpauschale is larger than the free cash (#249). As § 44 Abs. 1 Satz 7 and Abs. 1b EStG require the investor to provide the shortfall, exactly the missing amount is booked as a deposit from outside (not a return); nothing is sold. The portfolio page and the decision list show it. Portfolios that stopped there can simply be advanced again. No schema change.
- Counterfactuals use, for every simulated day, the prices that were available when it was simulated (#246). Before, a price that arrived afterwards (failed provider call, late row) or a later correction reached back into the replay, which then traded on other days or prices than the portfolio. Portfolios simulated with version 1.1.6 or older have no record of what was read: for those days the replay still uses the cache as it is now; recording starts with their next simulated day.
- Savings-plan fees now apply to the savings instalment only (#242). Start capital and other cash invested on a savings day are a separate order with the normal fee (start capital 50,000 EUR plus 100 EUR instalment, "Direktbank" example profile: 61.40 EUR instead of 751.50 EUR). Cash other than the instalment is invested only from `min_order` and the `deploy_threshold` share of the portfolio value, also on days without an instalment; smaller amounts stay in cash (`target_weights` uses the default values). The decision log shows which order ran as savings plan. Days already simulated are not recalculated: fees booked before stay as they are, and counterfactuals replay those days with the earlier order rules. No schema change.
- Splits, dividends, spin-offs, mergers and delistings that arrive after their ex-date was already simulated (a failed provider call, a missing row, a later CSV import) are no longer lost (#241): they are booked once, on the current simulation day with that day's tax (on the last simulated day if the update brings no new trading day), for the shares held before the ex-date. The decision list names the original ex-date and that the booking is late. A late split or spin-off does not change shares bought since. Where the ledger cannot express a late action (e.g. a split after shares were sold, or after shares of the same instrument arrived through a merger or spin-off), it is rejected with a visible reason. The same applies to a late merger or spin-off whose received share has had a split or another corporate action since its ex-date; dividends of the received share booked without the new shares are listed on the decision and not corrected.
- Effect on existing portfolios: nothing is booked for ex-dates up to the last day simulated before this version, so no surprise bookings appear; actions missed until then stay missed. Days already simulated are not recalculated.
- An update during trading hours no longer stores the running price as the day's close and simulates with it (#236): a day is taken over only after its exchange session has ended (by the exchange's clock, including closing auction and Yahoo's delay); splits and dividends of that day wait with it. Days already simulated with an intraday price are not recalculated. CSV imports are unchanged. No schema change.
- With church tax, foreign withholding tax is now credited as § 32d Abs. 1 Satz 4 EStG defines it, (e - 4q) / (4 + k): a credit q lowers the Kapitalertragsteuer by 4q / (4 + k), not by q (#235). Before, too little tax was withheld (dividend 1000 EUR, 150 EUR US withholding, 9 % church tax, no allowance: 108.20 EUR instead of 111.98 EUR). Results without church tax are unchanged.
- Effect on existing portfolios: days already simulated are not recalculated and no correction is booked; their dividends keep the full credit, also in the performance view and in counterfactuals. Dividends from the next simulated day on use the statutory formula. No schema change.

## [1.1.6] - 2026-12-19
Patch release (not a pre-release); tagged `v1.1.6`. Schema stays at revision 0016, so v1.1.5 (and older) data directories open unchanged; the upgrade matrix includes v1.1.5. No new features.

### Fixed
- Yahoo `adj_factor` now includes splits; before, it only reflected dividends, so adjusted prices jumped at every split (#228).
- Splits and dividends no longer leave artificial jumps in the adjusted prices used by the projection, the optimiser and the research features (#228): after a split or dividend the update fetches that instrument's history again and renews the stored adjustment factors; existing caches are healed by the next update. Raw closes are unchanged; no schema change.
- If the provider permanently delivers less history than is cached, the full refetch after a split or dividend no longer repeats with every update (#228).
- Prices without adjustment factors (e.g. CSV imports) are adjusted for recorded splits in the projection benchmark and the optimiser; they stay marked as price-only returns (#228).
- A share split is now applied exactly once in the Vorabpauschale and in the prices strategies and crisis rules see (#227): distributions recorded before a split are restated on the new units (§ 18 InvStG); a split reported by two data providers no longer halves the year's start value or the price history twice; a split on or before the year's first price no longer reduces that start value. The dividend yield feature counts a dividend reported by two providers once.
- Effect on existing portfolios: days already simulated are not recalculated and booked tax is not corrected, so an affected Vorabpauschale that was too low stays as booked. For years already settled, a resumed run (and the performance view and counterfactuals) keeps the old calculation, so a later sale deducts what was actually taxed (§ 19 Abs. 1 InvStG). Later years use the corrected one. Strategy decisions from the next simulated day on see the corrected price history.
- The liquidation value no longer deducts the tax on the Vorabpauschale a second time after the turn of the year, until the first booking of the new year (#226). It is calculated on request, so existing portfolios show the corrected value without re-simulation. No schema change.

### Changed
- Version 1.1.6 (backend, packaging specs, installer script, guides, READMEs).

## [1.1.5] - 2026-12-18
Patch release (not a pre-release); tagged `v1.1.5`. Schema stays at revision 0016, so v1.1.4 (and older) data directories open unchanged; the upgrade matrix includes v1.1.4. No new features.

### Fixed
- The simulation calendar no longer gets extra days from spun-off or merger shares the portfolio never receives (#218): a received share adds its trading days only while it is held, or when the portfolio is about to receive it (so that the hand-out still happens after the old share has stopped trading). Days already simulated are not recalculated. No schema change.
- The decision list showed "Keine Angaben" instead of a reason (#213): orders, reinvestments, withdrawals and rejected orders now name their reason; bookings without a recorded reason (e.g. dividends) show no reason line. Stored decisions are unchanged; no schema change.
- The decision explanation shows instrument ids made only of digits unchanged, no longer as numbers (e.g. `840400`, not `840.400`), and accepts them in texts of a local language model (#219). Cached model explanations are generated again once.
- The decision explanation no longer shows internal references (decision id, strategy version, withdrawal key) or technical field names; labels and values are translated in the sentences and the cited facts (#222).
- An unknown address inside the app (e.g. a mistyped bookmark) shows "page not found" with a link to the overview instead of an empty page (#219).

### Changed
- Version 1.1.5 (backend, packaging specs, installer script, guides, READMEs).

## [1.1.4] - 2026-12-18
Patch release (not a pre-release); tagged `v1.1.4`. Schema stays at revision 0016, so v1.1.3 (and older) data directories open unchanged; the upgrade matrix includes v1.1.3. No new features.

### Fixed
- Spin-offs, stock mergers, cash mergers and delistings no longer show as "Keine Angaben" or with raw field names in the transaction journal, the decision list, the portfolio comparison and the decision explanation (#210). The same applies to split fields, the tax type of tax bookings and the reasons for rejected orders and actions. Stored data is unchanged.
- Portfolio pages and simulations no longer rescan all price files for every price lookup (#207): a simulation run or performance request reads each instrument's prices and corporate actions once, and the performance view applies each ledger event once instead of replaying the ledger for every day. Results are unchanged; data written in between is seen by the next run or request. Providers tied on day and fetch time now resolve in a fixed order (the last provider id). No schema change.
- The net liquidation value no longer disappears after a spin-off or a stock-for-stock merger (#206).
- Shares received that way are now handled like configured ones where they were left out (#206): their splits and dividends are applied, the simulation keeps running when the old share gets no more prices, the scheduled data refresh fetches them, the optimiser counts them among the holdings, and benchmark, walk-forward and variant runs apply the spin-off or merger instead of rejecting it. Days already simulated are not recalculated.
- A spin-off or stock-for-stock merger is no longer rejected because the new instrument is in no portfolio yet (#211): an instrument known to the instrument master (stock, ETF or fund in EUR) is added when the action hands it out, also in counterfactual and benchmark runs. Unknown ones stay rejected; unsupported types and foreign currencies are rejected with their own reason. The portfolio's decision list names spin-offs, mergers and delistings and shows these reasons as text. Days already simulated are not recalculated. No schema change.

### Changed
- Version 1.1.4 (backend, packaging specs, installer script, guides, READMEs).

## [1.1.3] - 2026-12-18
Patch release (not a pre-release); tagged `v1.1.3`. Schema stays at revision 0016, so v1.1.2 (and older) data directories open unchanged; the upgrade matrix includes v1.1.2. No new features.

### Fixed
- Strategies that silently did nothing are now rejected before anything is stored or simulated (#200): an instrument outside the portfolio (422 `sim.instrument_not_in_portfolio:<id>`), an unknown crisis benchmark (`sim.instrument_unknown:<id>`), an empty `instrument`/`core` and unknown strategy keys (`sim.invalid_config`, naming the key). Applies to portfolio and backtest creation (REST and MCP), new strategy versions, what-if strategies and variant grids; the strategy tab names the instrument or key. Stored portfolios are not re-checked and replay unchanged. No schema change.
- The strategy tab can save changes to portfolios created by the setup form or first-run assistant; before, every change was rejected as an invalid configuration because the stored strategy carries no `version`.
- Reloading or bookmarking a page inside the app (e.g. a portfolio detail page, `/depots/<id>`) showed `{"detail":"Not Found"}` in the packaged app and `foliosimlab serve` (#202). Unknown GET paths without a file now serve the UI; unknown `/api` and `/mcp` paths still answer 404.
- The withdrawals screenshots in the user guides use synthetic rows that add up (#201).

### Changed
- Version 1.1.3 (backend, packaging specs, installer script, guides, READMEs).

## [1.1.2] - 2026-12-18
Patch release (not a pre-release); tagged `v1.1.2`. Schema stays at revision 0016, so v1.1.1 (and older) data directories open unchanged; the upgrade matrix includes v1.1.1. No new features.

### Fixed
- Foreign-currency instruments can no longer be chosen for a portfolio that would never trade them (#193): only EUR instruments can be simulated. The setup form and first-run assistant show the others with their currency, disabled with a reason; creating a portfolio or backtest with one returns 422 `sim.currency_not_modelled:<id>` (API and MCP). `GET /api/data/status` instruments and MCP `list_instruments` carry `currency` and `simulatable`. Existing portfolios containing such instruments open, continue and replay unchanged; their detail page names the affected instruments (`not_simulatable`). No schema change.
- A portfolio or backtest whose strategy names a foreign-currency instrument that is not listed in `instruments` is now rejected with the same 422 (#193).
- English documentation (#194): the English user guide and README name controls by their English UI labels, show English screenshots (synthetic data) and cover the same information as the German guide; the Gatekeeper note in `docs/packaging.md` is now English. The documentation gate rejects German UI labels in bold in English documents.

### Changed
- Version 1.1.2 (backend, packaging specs, installer script, guides, READMEs).

## [1.1.1] - 2026-12-16
Patch release (not a pre-release); tagged `v1.1.1`. Schema stays at revision 0016, so v1.1.0 (and older) data directories open unchanged; the upgrade matrix includes v1.1.0. No new features.

### Fixed
- Custom broker fee profiles in simulations (#187): profiles created in Settings had no effect on simulations in v1.1.0; a portfolio can now use any stored fee profile (example or custom from Settings). The profile's values are snapshotted into the stored portfolio config (`config.fee_profile`) when the portfolio is created, so later edits in Settings never change re-runs or continuations. Engine fees (buys, savings plans, withdrawal sales) and the liquidation costs in `/performance` use the snapshot. Unknown profile id: 422 `sim.fee_profile_unknown:<id>`. Portfolios created before this change have no snapshot and keep using the shipped example profile (no schema change; stored configs unchanged). The wizard lists stored profiles (custom ones marked) and the portfolio detail shows the fee values; MCP `create_portfolio`/`run_backtest` accept the same ids. The Monte-Carlo projection still lists fees as not modelled (it starts from the simulated value, which already contains the fees paid).
- Tax year 2027 (#189): the rule table now runs through 2027 (`LAST_TABLE_YEAR = 2027`), so portfolios and projections reaching 2027 no longer raise `RULES_EXTRAPOLATED`; the flag starts at 2028. Values for 2027 are unchanged against 2026 (KapESt 25 %, Soli 5.5 %, Sparer-Pauschbetrag 1000/2000 EUR, Teilfreistellung 30/15/60/80 %; no enacted amendment found, sources cited in `tax/rules.py`). Basiszins 2027 is not yet published by the BMF and stays missing (the Vorabpauschale due in January 2027 uses Basiszins 2026; the 2028 one stays flagged until the value is added).
- Ledger journal rows with money payloads (e.g. `Fee`) show the amount instead of raw JSON.

### Changed
- Version 1.1.1 (backend, packaging specs, installer script, guides, READMEs).

## [1.1.0] - 2026-12-13
Withdrawal planning release (not a pre-release); tagged `v1.1.0`. Schema stays at revision 0016, so v1.0.0 (and older) data directories open unchanged; the upgrade matrix includes v1.0.0.

### Added
- Withdrawal plan UI (#169): optional "Entnahmeplan" section in the portfolio form (mode fixed / percent / indexed, amount or rate, day, start and optional end month, indexation) with client validation mirroring the API and field errors; the plan is passed to every portfolio of a comparison group. The portfolio detail shows the plan summary and its status (not started / active / ended / shortfall with month); withdrawals, sales, fees and taxes appear in the journal. German and English strings, Playwright checks at 1440/390 px, light and dark, axe green.
- Withdrawal plan (Entnahmeplan, #167): `SimConfig.withdrawal` / `ConfigIn.withdrawal` (fixed monthly EUR amount, day, start, optional end). Cash pays first; otherwise holdings are sold pro rata, grossed up on a dry run so that fees and the tax on the sales (FIFO, Teilfreistellung, Sparer-Pauschbetrag, loss pots) are covered. Books `Withdrawal` `withdrawal:YYYY-MM`, decision records `withdrawal` / `withdrawal_sale`, visible shortfall status in `GET /api/portfolios/{id}`. No schema change; portfolios without a plan simulate unchanged.
- Annual withdrawal report (#170): `GET /api/portfolios/{id}/withdrawals` and MCP `get_withdrawal_report` derive, per calendar year and in total, gross/net withdrawals, sales proceeds, realised gains, taxes (KapESt/Soli/KiSt, via the `causation_id` of the sales), fees, withdrawal rate and year-end value from ledger events and `valuation_snapshot`; portfolio detail table "Entnahmen je Jahr". Sales of plan withdrawals now carry the withdrawal key as `causation_id` (`Sell`, `Fee`); no schema change.
- Withdrawal plan modes (#168): `withdrawal.mode` `fixed` (default) | `percent` (`rate` % p.a. of the gross portfolio value on the first clock day of each year, first partial year: on the plan start day, paid in 12 monthly parts, cents half-even) | `indexed` (`amount` raised each January by `indexation` % p.a., compounded, cents half-even per step; user input, no inflation data). Decision records `withdrawal_base` (year, base) and `withdrawal` (mode, base, rate/indexation, amount). Plans saved before load unchanged.
- Projection with withdrawals (#171): `monthly_withdrawal`, `withdrawal_start_month`, `indexation` in `POST /api/portfolios/{id}/projection`; success probability and depletion-month percentiles (Reichweite); depletion marker in the projection panel; MCP tool `project_portfolio`. Taxes stay `not_modelled`.
- Projection: German tax on withdrawals (#172). Optional `tax_model: "gain_share"` tracks the cost basis per path (start: FIFO basis), taxes the gain share of each sale after Teilfreistellung (§ 20 InvStG) and the remaining Sparer-Pauschbetrag (§ 20 Abs. 9 EStG) with KapESt, Soli and KiSt (§ 32d EStG) and grosses sales up so the net withdrawal is paid. The response lists the assumptions (`tax_flags`: `vorabpauschale_not_modelled`, `loss_pots_simplified`, `rules_extrapolated`, `fund_type_unknown`); `taxes` leaves `not_modelled` only when the model is on. UI toggle "Steuer auf Entnahmen berücksichtigen".
- `scripts/audit-deps.sh` audits runtime dependencies (`pip-audit` on the exported `uv.lock`, `pnpm audit --prod`); accepted unfixed advisories go in `scripts/audit-exceptions.txt` (#165). The v1.0.0 audit found no advisories, so no dependency changed and no v1.0.1 release is needed.

### Changed
- Version 1.1.0 (backend, packaging specs, installer script, guides, READMEs); user guides de/en cover withdrawal planning with a screenshot of the annual report.

## [1.0.0] - 2026-12-12
Stabilisation release (not a pre-release); tagged `v1.0.0`. Tax correctness fixes on top of v0.9.0; schema stays at revision 0016, so v0.9.0 data directories open unchanged (upgrade matrix includes v0.9.0).

### Added
- Stock-for-stock merger (Aktientausch) as a tax-neutral corporate action `stock_merger` (#153): the new lots carry the old cost basis, acquisition dates and FIFO order (§ 20 Abs. 4a Satz 1 EStG); fractional entitlements and an additional cash component are credited and taxed as income (Satz 2); fund or foreign-currency cases are flagged `stock_merger_conditions_not_modelled`. CSV columns `cash_per_share`, `fraction_price`.

### Changed
- Worthless delisting no longer raises `worthless_loss_limit_not_modelled` (#158): the 20,000 EUR loss cap of § 20 Abs. 6 Satz 6 EStG was repealed by the JStG 2024 (BGBl. 2024 I Nr. 387) for all open cases; the loss offsets fully in the stock pot (funds: after Teilfreistellung). Stored flags of older runs still load.
- Tax: order fees now enter the tax basis (#152): buy fees raise the lot's acquisition cost, sell fees reduce the proceeds (§ 20 Abs. 4 Satz 1 EStG), also across partial FIFO sells and splits; funds deduct them before Teilfreistellung. Custody fees stay non-deductible (§ 20 Abs. 9 EStG). The flag `fees_in_acquisition_cost_not_modelled` now only marks a fee that cannot be attributed to an order. No schema change; existing ledgers are replayed.
- Version 1.0.0 (backend, packaging specs, installer script, guides, READMEs).

## [0.9.0] - 2026-12-12
First product release (not a pre-release); tagged `v0.9.0`. FolioSimLab is usable in German and English, offers four themes plus system, passes an automated WCAG 2.2 AA gate, guides a new user to a first simulated portfolio and upgrades existing data without loss.

### Added
- English UI (#135): complete `en` catalogue with a de/en key-parity test, language setting in Settings (`GET/PUT /api/settings/language`, persisted; OS locale on first start, `de` for existing installs), `Intl` formatting of numbers, percentages and dates per language, and backend texts (decision explanations incl. LLM prompt/validation, notifications, comparison/calibration/forecast reports) following the language.
- Theme switch (#136): `system | light | dark | hc-light | hc-dark` in Settings, persisted (`GET/PUT /api/settings/theme` plus localStorage); `system` follows `prefers-color-scheme` and `prefers-contrast: more` live; WCAG 2.2 contrast tests over all token pairs (AA, AAA text for hc themes) with corrected chart tokens; ECharts axes, tooltip and legend read tokens and redraw on change; pywebview window background matches the stored theme.
- First-run onboarding (#138): skippable, resumable flow from language and theme to a first simulated portfolio; "Restart setup" in Settings (`GET/PUT /api/settings/onboarding`).
- Opt-in update check (#139), off by default: at most one anonymous GitHub Releases request per day with SemVer comparison incl. `-alpha`, dismissible notice with release-notes excerpt and link, nothing is downloaded; `GET/PUT /api/settings/update-check`, `GET /api/update`, `POST /api/update/dismiss`; network call documented in README and architecture.
- WCAG 2.2 AA audit (#137): axe gate on all routes and dialogs in `light` and `hc-dark`, dialog focus handling, tab keys, skip link, 24 px targets, reduced motion, data tables for charts. See [docs/accessibility.md](docs/accessibility.md).
- Data compatibility guarantees (#148): consistent backup before every schema upgrade, migration on a copy, unknown revisions refused, upgrade matrix over all released schemas. See [docs/data-compatibility.md](docs/data-compatibility.md).
- English user guide and README parity (#127, #140).

### Changed
- Version 0.9.0 (backend, packaging specs, installer script). Guides and READMEs cover language, themes, accessibility, onboarding, update check and data compatibility.
- From this release, schema changes are additive where possible; removals need a documented deprecation window of one minor release.

## [0.8.0-alpha] - 2026-12-12
Text and knowledge layer. Pre-release; tagged `v0.8.0-alpha`. Everything works without a local LLM; the model is optional and never decides.

### Added
- Optional local LLM port (`llm/`): Ollama and llama.cpp adapters, loopback endpoints only, Apache-2.0/MIT weight allowlist, `GET/PUT /api/settings/llm`, `GET /api/llm/status`, settings section (#123).
- ESEF/iXBRL fundamentals via Arelle into the point-in-time store (`data/esef.py`): local report import and filings.xbrl.org fetch by LEI, `available_at` from the source or explicit (never the period end), restatements as later revisions, counted skip reasons. `foliosimlab data esef import|fetch`; PyInstaller bundle collects Arelle (#121).
- Knowledge layer (`knowledge/`, migration 0015): append-only SHA-256 document store, sections with FTS5, facts with source span and verbatim quote validated before acceptance; `foliosimlab knowledge import|search|facts`, `GET /api/knowledge/*` (#122).
- Natural-language decision explanations (`decisions/explain.py`, migration 0016): fact sheet with stable ids, always-available German template, optional local-LLM text accepted only if every number, date and instrument is in the cited facts (else template fallback with recorded reason), immutable cache per decision + model + prompt version; `GET /api/portfolios/{id}/decisions/{seq}/explanation`, MCP `explain_decision`, journal UI with source badge (#125).
- Knowledge view (`/wissen`, `KnowledgeView.vue`): document list and import, full-text search, sections with the fact quote highlighted at its span, facts table with status and reject reason, "Extrahieren" with job progress and LLM status. New `POST /api/knowledge/documents` (raw body upload) and `GET /api/knowledge/search` (#126).
- User guide chapter "Texte und Wissen" (ESEF import, knowledge view, optional local LLM, decision explanations) (#127).

### Changed
- Version 0.8.0-alpha (backend, packaging specs, installer script).

## [0.7.0-alpha] - 2026-12-12
Probabilistic forecasting. Pre-release; tagged `v0.7.0-alpha`.

### Added
- Walk-forward quantile forecast models (`research/forecast.py`): naive empirical quantile, linear quantile regression and LightGBM quantile (extra `gbm`), configurable levels and horizons, quantile crossings sorted and counted, pinball loss, coverage and width per fold and pooled. `foliosimlab research forecast train|report`, `GET /api/research/forecasts`, German HTML report (#110).
- Conformal calibration of forecast intervals (CQR with finite-sample correction, rolling/adaptive variant, purged calibration split disjoint from the test folds) and a coverage gate (`gates.yaml` v2: `coverage_level`, `coverage_tolerance`, `coverage_min_n`) that fails closed. `research forecast train --conformal`; reports and API show raw vs conformal coverage, binomial band and gate status (#111).
- Chronos-2 forecast benchmark (`research forecast benchmark --model chronos-2`): same folds, horizons and report schema, always labelled "contemporary pretrained, not PIT-clean" and refused by the gates. Optional extra `chronos` (not bundled); weights are downloaded only with `--download` (#112).
- Forecast view in the research UI (`ForecastPanel`): model/horizon selection, per-fold interval coverage chart, raw vs conformal coverage table with gate status, Chronos-2 benchmark row with a "nicht PIT-sauber" badge, empty state with the CLI command. `GET /api/research/forecasts` also returns `pit_clean` and `label` (#113).

## [0.6.0-alpha] - 2026-12-12
Learning loop. Pre-release; tagged `v0.6.0-alpha`.

### Added
- Multi-agent comparison reports (`research/comparison.py`): all simulated portfolios and registered passive benchmarks over one period under identical conditions, with metrics after costs and taxes, decision counts by type (incl. "do nothing"), crisis-rule triggers, adopted variants and the counterfactual do-nothing delta per agent. Export as JSON/Markdown/HTML in `<data_dir>/reports/comparison/`; `foliosimlab research compare`, `POST /api/comparison`, UI view "Vergleichsbericht". Counterfactual forks on a portfolio's first day now work (#94).
- Strategy variants with out-of-sample adoption gates (`foliosimlab strategy variants evaluate|adopt`): parameter grid evaluated by the walk-forward runner after fees and taxes, decided by the pre-registered gates; adoption creates a new strategy version with a decision record, rejections and the multiple-testing count are recorded (#93).
- Counterfactual engine (`sim/counterfactual.py`): fork a simulated portfolio's event-sourced ledger at a date into an in-memory branch and replay it to the original last day on the same data, taxes, fees and cashflows with an alternative path (do nothing, another strategy or config version, or skipping one recorded decision). Reports TWR, XIRR, max drawdown, taxes, fees deltas and the diverging orders; the real history is never modified. `foliosimlab sim counterfactual`, `POST /api/portfolios/{id}/counterfactual`, MCP tool `run_counterfactual` (#92).

### Changed
- Walk-forward report version 4: per-fold `turnover` (traded value / mean NAV) next to the metrics.

## [0.5.0-alpha] - 2026-12-12
Portfolio optimisation. Pre-release; tagged `v0.5.0-alpha`. ETF look-through (#89) and crisis rules (#91) shipped in 0.4.0-alpha, the risk analysis and goal projection (#77, #78) in 0.3.0-alpha; none of them is repeated here.

### Added
- Portfolio optimisation with CVXPY (`POST /api/portfolios/{id}/optimise`, `foliosimlab research optimise`): long-only minimum-variance and mean-variance with Ledoit-Wolf covariance, weight caps and asset-type bounds, informational trade list; optional extra `optimise` (+≈225 MB, not bundled); research only, no orders (#90).

## [0.4.0-alpha] - 2026-12-12
ML baselines and crisis rules. Pre-release; tagged `v0.4.0-alpha`. The ML-baseline items (#60, #72–#76) shipped in 0.3.0-alpha and are not repeated here.

### Added
- ETF look-through for the risk analysis from user-imported holdings
  (`foliosimlab data holdings import`, `GET /api/portfolios/{id}/risk?look_through=true`,
  toggle in the risk panel): immutable holdings versions per fund and `as_of`, aggregated
  constituent, currency, sector and country exposure, `unknown` remainder, funds without
  holdings flagged (#89).
- Crisis rules `observe` / `review` / `act` (`crisis` block of the strategy config, versioned): portfolio and benchmark drawdown, benchmark volatility on point-in-time data; decision records with measured values, `pause_buys` / `rebalance` actions, `GET /api/portfolios/{id}/crisis`, level badge and history in the portfolio detail view (#91).

## [0.3.0-alpha] - 2026-12-12
Reproducible research. Pre-release; tagged `v0.3.0-alpha`.

### Added
- Concentration and currency risk per portfolio and date (`GET /api/portfolios/{id}/risk`,
  panel in the portfolio detail view): weights, top-N, Herfindahl index, currency and asset
  type split; sector only where known, otherwise `unknown`; funds not looked through (#77).
- Research guide covering benchmark registration, immutable feature snapshots,
  walk-forward reports and ECB/FRED macro data (#79).
- Monte-Carlo goal projection (`POST /api/portfolios/{id}/projection`, panel in the portfolio
  detail view): block bootstrap of historical returns, savings plan, 5/25/50/75/95 percentile
  paths and probability of reaching a target; deterministic per seed; taxes, fees and inflation
  not modelled (#78).
- Research view "Forschung" (`/forschung`, read-only): registered models with promotion history, benchmark registry, walk-forward reports from `<data_dir>/research/reports/*.json`; API `/api/research/{models,benchmarks,reports}` (#76).
- Ranking kind `lgbm`: LightGBM gradient-boosted ranker in the walk-forward harness, optional extra `gbm` (not bundled in the desktop app; +≈92 MB measured) (#73).

## [0.2.0-alpha] - 2026-12-12
Continuous paper trading: portfolios now keep running automatically, taxes cover more real-world cases, and a research toolkit for reproducible strategy evaluation is included. Pre-release.

### Added
**Automation and operations**
- Background scheduler: daily data update, then continuation of all simulated portfolios; missed runs are caught up at start; run history via the API (#35).
- Backup and restore of the local data directory (`foliosimlab backup create|list|restore`); a restore keeps a pre-restore backup (#36).
- Optional Telegram notifications after automatic runs (off by default) (#42).

**Taxes and corporate actions**
- Vorabpauschale for investment funds (§ 18 InvStG) (#34).
- Foreign dividend withholding tax and its creditable amount (§ 32d Abs. 5 EStG) for the starter-universe countries (#40).
- Corporate actions: spin-off, delisting and cash merger as ledger events with tax handling, CSV import and simulation on the effective date (#44).

**Portfolio and strategies**
- Strategy configuration versioning with version history in the UI (#43).
- Concentration and currency risk per portfolio: position weights, top-N, Herfindahl index, currency and asset-type split in the API and portfolio view (#77).

**Data and research**
- Point-in-time observation store (`available_at`) and walk-forward runner with purging and embargo (`foliosimlab research walkforward`) (#47, #48).
- Point-in-time data sources: SEC EDGAR fundamentals, ECB macro series (HICP, deposit rate, €STR, 10y yield) and FRED/ALFRED series with one row per vintage and an optional API key (`foliosimlab data fundamentals`, `data macro --source ecb|fred`) (#55, #56, #57).
- Immutable feature snapshots (Parquet/DuckDB) with content-hash ids (`foliosimlab research features build`); walk-forward reports can reference them (#58, #71).
- Benchmark and model registries with immutable, hashed versions; walk-forward runs refuse changed or late-registered benchmarks (#59, #60).
- Preregistered champion-challenger promotion gates against the current champion or a registered benchmark (#74).

### Known limitations
- Corporate actions and withholding tax: cases outside the modelled scope (other countries, tax withheld inside funds, refunds above the treaty rate) are flagged as not modelled.
- Risk figures exclude cash, do not look through funds and are incomplete when prices are missing.
- Promotion gates do not verify the provenance of supplied benchmark metrics.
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

[Unreleased]: https://github.com/naturelle137/FolioSimLab/compare/v1.3.0...HEAD
[1.3.0]: https://github.com/naturelle137/FolioSimLab/compare/v1.2.9...v1.3.0
[1.2.7]: https://github.com/naturelle137/FolioSimLab/compare/v1.2.6...v1.2.7
[1.2.6]: https://github.com/naturelle137/FolioSimLab/compare/v1.2.5...v1.2.6
[1.2.5]: https://github.com/naturelle137/FolioSimLab/compare/v1.2.4...v1.2.5
[1.2.4]: https://github.com/naturelle137/FolioSimLab/compare/v1.2.3...v1.2.4
[1.2.3]: https://github.com/naturelle137/FolioSimLab/compare/v1.2.2...v1.2.3
[1.2.2]: https://github.com/naturelle137/FolioSimLab/compare/v1.2.1...v1.2.2
[1.2.1]: https://github.com/naturelle137/FolioSimLab/compare/v1.2.0...v1.2.1
[1.2.0]: https://github.com/naturelle137/FolioSimLab/compare/v1.1.8...v1.2.0
[1.1.8]: https://github.com/naturelle137/FolioSimLab/compare/v1.1.7...v1.1.8
[1.1.7]: https://github.com/naturelle137/FolioSimLab/compare/v1.1.6...v1.1.7
[1.1.6]: https://github.com/naturelle137/FolioSimLab/compare/v1.1.5...v1.1.6
[1.1.5]: https://github.com/naturelle137/FolioSimLab/compare/v1.1.4...v1.1.5
[1.1.4]: https://github.com/naturelle137/FolioSimLab/compare/v1.1.3...v1.1.4
[1.1.3]: https://github.com/naturelle137/FolioSimLab/compare/v1.1.2...v1.1.3
[1.1.2]: https://github.com/naturelle137/FolioSimLab/compare/v1.1.1...v1.1.2
[1.1.1]: https://github.com/naturelle137/FolioSimLab/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/naturelle137/FolioSimLab/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/naturelle137/FolioSimLab/compare/v0.9.0...v1.0.0
[0.9.0]: https://github.com/naturelle137/FolioSimLab/compare/v0.8.0-alpha...v0.9.0
[0.8.0-alpha]: https://github.com/naturelle137/FolioSimLab/compare/v0.7.0-alpha...v0.8.0-alpha
[0.7.0-alpha]: https://github.com/naturelle137/FolioSimLab/compare/v0.6.0-alpha...v0.7.0-alpha
[0.6.0-alpha]: https://github.com/naturelle137/FolioSimLab/compare/v0.5.0-alpha...v0.6.0-alpha
[0.5.0-alpha]: https://github.com/naturelle137/FolioSimLab/compare/v0.4.0-alpha...v0.5.0-alpha
[0.4.0-alpha]: https://github.com/naturelle137/FolioSimLab/compare/v0.3.0-alpha...v0.4.0-alpha
[0.3.0-alpha]: https://github.com/naturelle137/FolioSimLab/compare/v0.2.0-alpha...v0.3.0-alpha
[0.2.0-alpha]: https://github.com/naturelle137/FolioSimLab/compare/v0.1.0...v0.2.0-alpha
[0.1.0]: https://github.com/naturelle137/FolioSimLab/releases/tag/v0.1.0
