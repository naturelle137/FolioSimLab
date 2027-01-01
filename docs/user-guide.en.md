# FolioSimLab – User guide (v1.5.1)

> **Not investment advice.** FolioSimLab simulates virtual portfolios with historical market data. It never places real orders or connects to brokers. Past results do not predict future returns; tax and fee models are assumptions, not tax advice.

FolioSimLab runs locally, without an account, cloud or telemetry. Its server listens only on `127.0.0.1`. The interface is available in German and English; this guide and its screenshots use the English one (switch under **Settings → Display language**).

## Contents
1. [Installation](#1-installation)
2. [Portable mode](#2-portable-mode)
3. [First launch](#3-first-launch)
4. [Updating data](#4-updating-data)
5. [Creating portfolios](#5-creating-portfolios)
6. [Reading decisions](#6-reading-decisions)
7. [Settings](#7-settings)
8. [MCP for AI assistants](#8-mcp-for-ai-assistants)
9. [Limitations](#9-limitations)
10. [FAQ](#10-faq)
11. [Reproducible research](#11-reproducible-research)
12. [Comparison report](#12-comparison-report)
13. [Text and knowledge](#13-text-and-knowledge)

## 1. Installation
All packages are on the [Releases](https://github.com/naturelle137/FolioSimLab/releases) page and ship their dependencies (Python, user interface). Version 1.2.0 models a real depot more closely: take over an existing depot, own instruments, US shares in EUR and savings plans per security. Version 1.2.1 corrects values on days when an exchange is closed. Version 1.2.2 corrects return figures (deposits and withdrawals, costs of the first day and of money put into an empty portfolio) and the net liquidation value, and is much faster with long portfolios. Version 1.2.3 keeps withdrawal plans running, explains a missing year-end fund price and includes imported documents and figures in backups. Version 1.2.4 names every fund without a price at the start of a year in the tax notices. Version 1.2.5 keeps a booked advance lump sum unchanged when prices are added or corrected later. Version 1.2.6 also keeps net liquidation value, holdings table, risk figures, trade list and withdrawal projection with tax on the prices of the stored value, and accepts a decimal comma in number fields. Version 1.2.7 no longer treats weekly and monthly prices as daily ones, which corrects risk figures, target projection and optimiser. Version 1.2.8 also accepts the CSV of an existing depot as a German Excel saves it (`;`, decimal comma, `TT.MM.JJJJ`). Version 1.2.9 also accepts the fund holdings CSV that way and refuses rows with a cut-off decimal comma. Earlier versions and their fixes are in the [changelog](../CHANGELOG.md). The file `SHA256SUMS` holds the checksums of all packages:

```sh
sha256sum -c SHA256SUMS --ignore-missing      # Linux
shasum -a 256 -c SHA256SUMS --ignore-missing  # macOS
```

| System | Package |
|---|---|
| Windows 11 (x64) | `FolioSimLab-<Version>-windows-x64-setup.exe` (installer, no administrator rights needed) or `…-windows-x64-portable.zip` |
| macOS (Apple Silicon) | `FolioSimLab-<Version>-macos-arm64.dmg` |
| Linux (x64) | `FolioSimLab-<Version>-linux-x64.AppImage` or `…-linux-x64.tar.gz` |

The applications are not signed by a certification authority, so Windows and macOS warn on first launch. This is expected and needed only once.

### Windows (SmartScreen)
1. Run `…-setup.exe`. If "Windows protected your PC" appears, choose **More info**, then **Run anyway**.
2. The installer installs for the current user; launch from the Start menu.
3. For the portable version, extract the ZIP and run `FolioSimLab.exe` (see [portable mode](#2-portable-mode)).

The interface uses WebView2, which is preinstalled on Windows 11.

### macOS (Gatekeeper)
1. Open the DMG and drag `FolioSimLab.app` to Applications.
2. On first launch, right-click and choose **Open**, then **Open**. Alternatively choose **Open Anyway** at the bottom of System Settings → Privacy & Security.
3. If neither helps, remove the quarantine attribute in Terminal: `xattr -dr com.apple.quarantine /Applications/FolioSimLab.app`

### Linux
- AppImage: `chmod +x FolioSimLab-*.AppImage`, then launch it. Some distributions require FUSE 2 (for example `libfuse2`); alternatively run `./FolioSimLab-*.AppImage --appimage-extract-and-run`.
- tar.gz: extract it and run `./FolioSimLab`. `./FolioSimLab install-desktop` adds the launcher entry and icons under `~/.local/share` (`uninstall-desktop` removes them).

Linux opens the interface in the default browser; Windows and macOS use a separate window. The server runs until the program exits (Ctrl+C in the terminal).

## 2. Portable mode
A `portable.flag` file beside the program stores all data in the adjacent `data` directory. ZIP and tar.gz packages include it; installers do not. This way you can carry program and data on a USB stick. Without the flag, data lives in the system's user data directory. The **Data storage** section under **Settings** shows the active **Data folder** and mode. The environment variable `FOLIOSIMLAB_DATA_DIR` takes precedence over both.

Only one instance runs at a time; a second launch opens the running instance.

## 3. First launch
The first launch shows a notice (**Please read before use**): no investment advice, no real orders, market data from third parties. Select **Understood and accepted** to enter the app.

A short setup follows: (1) language and **Colour theme**, (2) **Tax settings** (**Church tax**, **Joint assessment (doubled saver's allowance)**, **Share of the exemption order at this broker (0 to 1)**; the **Base currency** is EUR), (3) **Load market data** from the configured providers, and (4) **First simulated portfolio**, where your first deposit is the starting capital. Nothing is pre-filled with sample prices; all values come from your input and the fetched data. Own price data can be imported as CSV instead (see [data import](data-import.md)). **Continue later** skips the setup and keeps your step; empty views then offer **Continue setup**. A finished setup is not shown again; **Restart setup** under **Settings** starts over.

![Overview with a synthetic sample portfolio](screenshots/en/overview.png)

The navigation has **Overview** (all portfolios and their comparison), **Portfolios**, **Data**, **Research**, **Knowledge**, **Comparison report** and **Settings**. Recommended order:

1. Check the **Tax profile** under **Settings**.
2. Load price data under **Data**.
3. Create a portfolio.

## 4. Updating data
Under **Data**, select **Update data** to download the starter universe (about 30 large companies and 10 UCITS ETFs): daily prices, dividends and splits from Yahoo Finance and exchange rates from the ECB. This requires internet and may take several minutes; later updates fetch only new data. The equivalent terminal command is `foliosimlab data update`.

![Data status with synthetic instruments](screenshots/en/data.png)

The table shows per instrument the **Status** (**Current**, **Stale** or **No data**), **First price**, **Last price**, **Gaps** and **Errors**. If one instrument fails, the others still load. Missing prices are never invented: the affected step stops with a visible message.

**Data licences:** data is fetched and cached on your computer, is not part of the project, and is not redistributed. Provider terms apply (Yahoo Finance: personal use; ECB: credit “European Central Bank, euro foreign exchange reference rates”). Redistribution of the data or of analyses containing it is not intended. See [data sources](data-sources.md).

### US shares in EUR
The US shares of the starter universe come with their EUR listing (Xetra; Exxon Mobil: Vienna). Dividends and splits are taken from the US exchange; dividends are converted at the ECB reference rate of the ex-date, and US withholding tax is credited as before. For some shares the prices start later because Yahoo's older prices of the EUR listing are wrong or missing: Microsoft from 09/2010, JPMorgan from 02/2012, Visa from 05/2014, NVIDIA from 05/2017, Exxon Mobil from 06/2017, Procter & Gamble from 07/2019.

### Your own instruments
Under **Data → Add an instrument** you add shares and ETFs by ISIN (the check digit is validated). "Suggest tickers" searches Yahoo for listings; check name and share class yourself. Before saving, the ticker must return daily prices in EUR. Shares from countries without the euro also need the home listing's ticker: dividends and splits come from there, and the prices of both venues are compared. If the EUR listing differs strongly in older years, prices start after that (a note appears when saving). ETFs need their fund type for the partial exemption. If a German-listed ETF distributes in a foreign currency, give the home listing too, otherwise dividend amounts are inaccurate. Without a home listing no price comparison takes place. If a share has no EUR listing (for example a recent US IPO), enter only the home listing: the EUR price of each day is then its close divided by the ECB reference rate of the same day. A day without an ECB rate has no price; the price of another day is never used. Such prices are marked "Prices derived" under **Data**, "derived price" in the portfolio holdings and on purchases in the journal. If a EUR listing appears later, add its ticker (same ISIN, same home listing, even while a portfolio holds the share): its prices apply from its first day, the derived prices before stay.

**Without market data:** leave the ticker empty and enter date and EUR price under **Enter prices by hand** (no thousands separators). Such prices are marked "manual". Trades happen only on days with a price; when the latest price is too old, the position is unpriced. There are no dividends or splits for these instruments. If a portfolio only has weekly or monthly prices, volatility, Sharpe and Sortino (API/MCP) are annualised with the actual number of price steps a year and say so; the target projection and the optimiser do not run on such prices.

**Funds and ETFs need a price at the start and at the end of every year:** the advance lump sum (Vorabpauschale, § 18 InvStG) is calculated from both. Enter for every year at least one price in the first days of January (1 to 10 January) **and** one dated 27 to 31 December.

- **No December price:** the simulation stops at the start of the following year and names the fund and the year. Add the price (by hand or by a data update) and continue the simulation; it resumes where it stopped. Taken-over positions marked as not tradable do not stop the simulation; they are only flagged.
- **No January price** (the first price of the year is dated after 10 January): the simulation continues, calculates with the first later price, and the portfolio page names the fund and the year. The tax can be too high or too low; with a single price in the year it is 0. A fund launched or first priced during the year keeps this note, because no earlier price exists.
- **Prices added or corrected later do not change years that are already booked.** The journal shows every booked advance lump sum (type “Vorabpauschale”) with the two prices used. A later sale (§ 19 (1) InvStG, also in the net liquidation value) deducts exactly that amount, and the note about a missing January price stays. So enter both prices before you simulate the year's end. Years booked with version 1.2.4 or earlier have no journal entry; for them the application uses the prices that the booking run saw (stored since version 1.1.7). Portfolios simulated only before that still calculate with the prices held today.

No price is ever estimated.

Your instruments and manual prices live in the data directory, survive updates and are part of every backup. An instrument can be changed by adding it again as long as no portfolio uses it.

## 5. Creating portfolios
Open **Portfolios** and fill in the **New portfolio** form:

Number fields take a comma or a point as the decimal separator, without thousands separators (`1000.50`, not `1,000.50`); in German `1.234` is refused as ambiguous.

| Field | Meaning |
|---|---|
| **Portfolio name** | Any name |
| **Instrument** | Core instrument from the loaded data |
| **Start date** | Start of the simulation, also in the past |
| **Starting capital (€)** / **Monthly savings amount (€)** | One-off deposit and savings plan; **Savings plan: day of the month** sets the day. Only the instalment pays savings-plan fees; start capital and other cash pay the normal order fee, also on the same day, and amounts below the strategy's minimum (1 % of the portfolio by default) stay in cash |
| **Take over an existing depot** (API/MCP: `opening_positions` or `opening_csv`; German UI: "Bestehendes Depot übernehmen") | Optional: the positions of a real depot as the starting holdings. Per position ISIN (a known instrument in EUR), quantity (up to 6 decimals, as held at the start of the start date; a split on that day is applied to it), average cost per share including fees and optionally the acquisition date (empty = unknown, before the start date). Enter them in the form or import a CSV (`isin,quantity,avg_cost[,acquired]`, [format](data-import.md); also as a German Excel saves it: `;` as separator, decimal comma, `DD.MM.YYYY` dates, no thousands separators). Starting capital is then only additional money. The take-over does not count as performance (TWR/XIRR start at its value). Each position becomes one tax lot at the average cost; allowance already used, loss pots and earlier Vorabpauschalen are not considered. **Not tradable** (no market, or not worth selling): held, never traded, valued at a manual price (also 0) or the last known price. If an exchange is closed on the first day, the latest close of the 5 days before counts; the opening decision names its date. Without one, or if the price data has no trading day from the start date on, nothing is booked and the simulation stops with a message. Simulation, not advice |
| **Dividends** | **Reinvest**, **Pay out** or **Split** proportionally |
| **Separate savings plan per security** | Ticking the box allows several plans, each with instrument, instalment, day, first execution month, optional last month and one pause (from/until; no end = until changed). Each plan pays in its instalment and buys its instrument on savings-plan terms; paused months are not caught up. The portfolio view lists plans and status; **Change savings plans** stores a new version that applies from the next simulation step. Journal and decisions name the plan that executed. Portfolios with one savings amount behave as before until separate plans are saved. API: `savings_plans`, `GET`/`POST /api/portfolios/{id}/savings-plans` |
| **Withdrawal plan (optional)** | Ticking the box reveals **Withdrawal type** (**Fixed amount**, **Percent of portfolio value per year** or **Amount with yearly increase**), **Monthly withdrawal (€)** or **Withdrawal rate (% p.a.)**, **Withdrawal: day of the month**, **First withdrawal month**, **Last withdrawal month (optional)** and **Yearly increase in January (%)**. Invalid input is reported at the field. In a comparison group the plan applies to every portfolio. The portfolio view shows **Withdrawal plan (simulation)** with the summary and **Status** (**Not started yet**, **Active**, **Ended** or **Portfolio ran out**); withdrawals appear in the transaction journal with their sales, fees and taxes. Simulation, not advice |
| Withdrawal plan via API/MCP (`withdrawal`) | One of three modes (`mode`): `fixed` EUR amount; `percent` annual rate (`rate`) of the portfolio value on the first trading day of the year (first year: on the plan start day), paid in 12 monthly parts; `indexed` fixed amount raised every January by `indexation` % p.a. (your input, no inflation data). Free cash pays first; otherwise holdings are sold pro rata so that the amount is covered after fees and German tax on the gains. A position is not sold if the sale would bring no more than its fee (and the tax withheld): the other positions raise the amount, and the decision names the positions left out. If the portfolio is exhausted, everything that brings more than its fee is sold (the rest stays in the portfolio), the money is withdrawn and later withdrawals stop (status `shortfall`). If a needed price is missing, the withdrawal is made on the next trading day that has it. Simulation, not advice |
| **Example broker profile** | Fee profile of the portfolio: the shipped examples (**Neobroker**, **Direct bank**, **Branch bank**; fictional values) or any profile you created under **Settings** (marked "custom profile"). Its values are copied into the portfolio when it is created; later edits under **Settings** do not change existing portfolios. The portfolio view shows the **Fees** used. Fees apply to buys, savings plans, withdrawal sales and the liquidation costs. API/MCP: `broker_profile` takes the profile id; unknown ids are rejected |
| **Strategy** | **Hold**, **Passive**, **Target weight**, **Core and satellites** or **Hybrid** |

The option **Comparison group: passive and hybrid under identical conditions** creates both portfolios side by side. Select **Create portfolio**. A new portfolio has not been simulated yet: on its page, enter an **Until date** and select **Continue simulation**, or select **Continue up to the latest data**. The same process covers historical backtesting and continuation to today.

![Portfolio page with positions, journal and decisions](screenshots/en/portfolio.png)

**Costs of the first day:** TWR, XIRR, CAGR and maximum drawdown contain every cost, including the fees of the first purchases: they are measured from the money paid in on the first day (when taking over a depot: take-over value plus cash). Example: 1,000 € paid in, a 7.40 € fee and an unchanged price give −0.74 %. The same applies to the comparison report, counterfactuals and each walk-forward test window. A period that starts later is measured from its first value. The same rule applies when money goes into an empty portfolio (first instalment after the start day, paying in again after everything was withdrawn): a 100 € instalment with a 2.50 € fee gives −2.5 %. CAGR and maximum drawdown start on the first day with money in the portfolio; later empty days count. Volatility, Sharpe, Sortino and the target projection leave this one-off effect out. In the comparison chart a portfolio that starts on that day therefore begins below 1.

The portfolio page shows **Portfolio value**, **TWR**, **XIRR** and **Maximum drawdown**, **Portfolio value over time**, **Positions** with **Tax lots**, the **Transaction journal** (filter by **Event type**) and **Decisions**. The **Strategy** tab shows the **Current configuration**; a change creates a new version that applies from the next simulation step, without changing earlier versions or decisions.

**Concentration and currency risk** shows position weights and their distribution by currency and asset class. Weights refer to the invested market value without cash. Funds are not automatically decomposed and unknown sectors are not estimated. Without a usable price the analysis stays incomplete.

**Optional ETF look-through:** import a fund's holdings yourself with `foliosimlab data holdings import <ISIN> <file.csv> --as-of YYYY-MM-DD --source <source>` ([format](data-import.md); the file may stay as a German Excel saves it: `;` as separator, decimal comma, Windows-1252 or UTF-8 and German column names such as `Gewichtung (%)`, `Währung`, `Branche`, `Land`; sector and country names are not translated), then tick **Look through funds (imported holdings)** in the risk section. Positions, currency, sector and country are then aggregated over the holdings; unknowns are shown as "unknown" and funds without imported holdings are marked.

**Optional research optimisation:** `foliosimlab research optimise --portfolio <ID> --objective min_variance` (or `mean_variance`) computes long-only target weights with a position limit (`--max-weight`) and an informational trade list. It uses prices only up to the selected date and stops visibly for stale or incomplete data. It creates no orders and changes no portfolio. The `optimise` extra (`pip install "foliosimlab[optimise]"`) is not included in the desktop app. Results are examples, not investment advice.

**Counterfactuals:** `foliosimlab sim counterfactual --portfolio <ID> --alternative hold --fork-date YYYY-MM-DD` replays the portfolio from that date along another path (`hold` = do nothing, `strategy` with `--strategy file.yaml`, `version` with `--version N`, `skip` with `--decision <ID>` to leave out an executed order). Prices, tax, fees and deposits remain as in the original: every day uses the prices that were available when it was simulated, even if a price arrived later or was corrected. For days simulated with version 1.1.6 or older this was not recorded, so their replay can differ if a price arrived late. The output shows the differences in TWR, XIRR, maximum drawdown, taxes and fees and the differing orders. The real history is not changed; the result is an example, not investment advice.

**Strategy variants:** `foliosimlab strategy variants evaluate --portfolio <ID> --config variants.yaml` tests a bounded parameter grid with walk-forward runs after fees and taxes. Only preregistered out-of-sample gates decide; in-sample metrics are informational. `foliosimlab strategy variants adopt --portfolio <ID> --evaluation <evaluation> --variant <variant>` adopts a passing variant as a new strategy version from the next simulation step. Earlier versions and the journal remain unchanged; rejections and the number of variants tried (multiple testing) are recorded. Deposits and withdrawals do not count in the drawdown gate. An older evaluation (`report_version` below 6, or none) cannot be adopted (`variants.evaluation_outdated`) if the fee profile charges anything: it left out the costs of the first day, which differ between variants. The same holds for `report_version` 6 and a portfolio with no starting capital and no taken-over positions, or with a withdrawal plan: the costs of money paid into the empty portfolio are missing. One without `report_version` is also refused for a portfolio with a savings amount, savings plans, a withdrawal plan or paid-out dividends: it counted these flows as price movement. Run `evaluate` again. The result is an example, not investment advice.

The ledger is immutable: the portfolio state can be rebuilt from its events at any time.

### Withdrawals per year
If a portfolio has a withdrawal plan, the portfolio view shows the table **Withdrawals per year**: per calendar year and in **Total** the **Gross withdrawal** and **Net withdrawal** (net = paid out), **Sales proceeds**, **Realised gain**, **Capital gains tax**, **Solidarity surcharge**, **Church tax** and **Fees** of the sales made for the withdrawal, the **Withdrawal rate** (net withdrawal / value at year start), the **Value at year start** and the **Value at year end**. It is computed from events and valuations (API `GET /api/portfolios/{id}/withdrawals`, MCP `get_withdrawal_report`). Simulation, not investment advice.

![Withdrawals per year (synthetic sample data)](screenshots/en/withdrawals.png)

### Target projection and withdrawals
The **Target projection (Monte Carlo)** (block bootstrap over historical returns) is a **projection, not a forecast** and not investment advice. Enter **Target value (€)**, **Horizon (years)** and **Monthly savings (€)** and select **Calculate projection**. With **Monthly withdrawal (€)**, **Withdrawal start (month)** and **Withdrawal indexation (% p.a.)** it shows the success probability (share of simulated paths never depleted within the horizon) and the Reichweite, i.e. how long the money lasts (median, 25th and 5th percentile of the depletion month; "not depleted within the horizon" if the path lasts to the end). Savings continue until the withdrawal start. Fees and inflation are not modelled.

The projection needs **daily prices**. A price series counts as daily if both hold (thresholds of this project): at most 10 % of its steps are longer than 5 calendar days, and of the weekdays (Monday to Friday) between its first and last day not more than 20 % **and** more than 5 are missing. Time in which the portfolio was empty does not count. Otherwise, for example with prices typed in monthly, weekly or two or three times a week, the projection does not run and says why. Way out: enter an instrument with daily prices as **Benchmark instrument**.

**Include tax on withdrawals** simulates German flat-rate tax on withdrawals (the "gain share" model): each sale realises the position's gain share (value against cost basis), less the partial exemption (Teilfreistellung, by the current fund types) and the remaining saver's allowance of the calendar year, taxed with capital gains tax, solidarity surcharge and church tax if any, per the portfolio's tax profile. Sales are grossed up so the net withdrawal is paid out; the Reichweite therefore refers to money after tax. The panel lists the assumptions: no Vorabpauschale, losses are not carried forward, years after the last rule table (2027) use the latest year's rules, and the allowance is fully available at the start of every year. Without the tick the result is unchanged.

### Type, rename, archive and delete
Every depot is a **real depot** ("Echtdepot") or a **simulation** (choose "Type" on creation; taking over an existing depot defaults to real depot). The type can be changed later under **Actions** and shows as a badge on the overview, the depot list, the depot page and in the Telegram message. First-run setup offers "Take over existing depot" next to "First simulated depot". The **Actions** menu (depot list and depot page) offers:

- **Rename** and **change type**.
- **Archive**: the depot disappears from the overview, the daily run no longer advances it and no message mentions it. Restore it under Depots → **Archive**.
- **Delete**: after typing the depot name. A backup (`…-before-delete.zip`) is taken automatically first; then the depot, its bookings, decisions and versions are removed. Undo only by restoring that backup. Delete is refused while a calculation runs.

API: `PATCH /api/portfolios/{id}` (`name`, `kind`, `archived`), `DELETE /api/portfolios/{id}`; MCP: `update_portfolio`, `delete_portfolio`.

### Compare with alternatives
On the depot page of a real depot the section **Comparison with alternatives** lets alternatives run from the take-over day: **keep the depot unchanged** and **switch everything into a world ETF** (the switch sells all positions on day one and pays fees and tax on the gains – FIFO, Teilfreistellung, saver's allowance – then buys the ETF; savings plans go into the ETF too). All alternatives get the same deposits, fees and tax rules. The section shows value and value after tax if sold for the depot and each alternative, the difference to the depot in EUR since the take-over, a chart and one sentence per alternative. There is also **rebalancing** to the depot's target weights (threshold 5 percentage points; sales pay fee and tax) and the **hybrid strategy** (world ETF as core, your single stocks as the pool). Both are chosen on the day they are created: the period before is chosen with hindsight (in-sample) and meaningful only afterwards (out-of-sample); the table says so. The weekly Telegram digest then carries a line "Your depot vs. alternatives" with the best and worst alternative since the take-over in euro after tax. At most four alternatives per depot; they advance with the daily run and do not appear in the overview or in messages. The alternatives get money only when your depot does: booked **deposits and withdrawals** (also back-dated) and **confirmed savings-plan executions** reach all of them on the same day; an expected execution that is not confirmed yet reaches neither side. The alternatives buy with the money of an execution (the switch: the ETF). If your depot books savings plans automatically and you enter the broker's execution afterwards, the alternatives buy that month only once too. **Keep the depot unchanged** is the depot without its other purchases and sales: it takes over the executions at the broker's price, confirmed dividends with the tax withheld, fees, position corrections and recorded Vorabpauschale debits; without sales of your own it is level with the depot to the cent. Earlier days in the chart can differ if a closing price reached the app only after that day had been simulated. The other alternatives decide for themselves. Reversing a booking removes it from the alternatives too and recalculates them. A strategy that has not bought or sold anything yet says so in its row. The **comparison report** of a real depot includes its running alternatives automatically and, if you choose no benchmark, the world ETF; benchmarks get the same payments as the depot. An alternative whose simulation does not cover the depot's period does not shorten the report: the report lists it, with its days, as not included. A simulation, not investment advice.

## 6. Reading decisions
**Decisions** lists each strategy proposal with date, outcome (**Hold**, **Decided**, **Executed** or **Rejected**), rationale and the **Alternatives considered** (buy, sell, switch, hold), each with its reason, for example "Taxable sale avoided" or "Advantage below the hurdle". **Doing nothing is a first-class decision.** If no price is available, the position is held and this is recorded visibly.

**Vorabpauschale of a real depot:** from 15 December the depot page shows the card
**Vorabpauschale {year}** with the figures per fund (value at the start of the year, base rate
with its source, basic return, cap by the actual gain, partial exemption, tax), marked as an
**estimate**; before 31 December the last close counts, shown with its date. The amount is taxed
in the following year, so the card uses that year's saver's allowance: once in full and once with
an exemption order of 0 € at this broker. The "enough / not enough" check uses the second, cautious
figure against the cash in the depot. **Nothing** is booked at the turn of the year (no estimated
tax, no deposit): the debit is "expected" until you record what the broker took or choose **Not
debited**; it is also listed with the open items (not part of the bulk confirmation, the amount
is the broker's). If cash falls short, the difference is booked as a deposit. Cancelling the entry opens
the debit again. With Telegram set up (event "new decision") you get one message in the last week
of December (or at the first run after that while nothing is recorded) and one after recording.
Without price history from January, base rate or fund type the card says "not modelled" with the
reason, also after the turn of the year; the fund is left out of the sums, and you can still record
what the broker took. For a depot taken over during that year the figure is an upper estimate. Simulations are
unchanged: they pay the tax at the turn of the year, depositing what cash does not cover.

Notes such as "Vorabpauschale (advance lump sum) not modelled" or "Price stale" on a portfolio mean that the value contains a known gap (see [limitations](#9-limitations)).

### Crisis rules
Optional `crisis` rules in the strategy configuration measure portfolio and benchmark drawdown and benchmark volatility using only data up to the simulated day. The levels **Observe**, **Review** and **Act** appear in the portfolio under **Crisis rules** with their history. Only **Act** changes proposals, by pausing buys or returning to target weights. Missing data skips the measurement with a visible note. See [strategies](strategies.md). This is simulation, not investment advice.

## 7. Settings
- **Tax profile:** **Church tax** (**None**, 8 % or 9 %), **Joint assessment (doubled saver's allowance)** and **Share of the exemption order at this broker (0 to 1)**. The saver's allowance is €1,000 single or €2,000 joint (§ 20(9) EStG). The profile applies to new simulations.
- **Broker fee profiles:** your own flat and percentage fees, minimum and maximum fees, savings-plan terms separately for ETFs/funds and stocks (empty stock fields = like ETF/fund), an optional venue fee per single order and an own price for reinvesting stock dividends (**Add profile**, **Edit**).
- **Data storage:** **Data folder** and portable mode.
- **Language:** under **Display language**, German or English, stored in the app; the first start follows your operating system language. Numbers, percentages and dates follow the language, as do explanatory texts and reports.
- **Appearance:** under **Colour theme**, **System**, **Light**, **Dark**, **Light, high contrast** or **Dark, high contrast**. **System** follows the operating system, including the high-contrast preference, and switches live.
- **Accessibility:** the interface targets WCAG 2.2 level AA and is checked automatically on every page and dialog. You can use it with the keyboard only (skip link, Tab, arrow keys on tabs, Escape closes dialogs); charts offer their data as tables. Details: [accessibility](accessibility.md).
- **Update:** the check is off by default. When **Check for updates (request to api.github.com)** is enabled, the app asks the GitHub Releases API at most once a day and shows "Version X available" with the changes (the changelog section). **Update now** downloads the package for your installation from github.com, compares it with the release's `SHA256SUMS`, backs up your data, swaps the program directory, restarts and shows the new version. Any failure (wrong checksum, interrupted download, no disk space …) leaves the old version running and names the reason; nothing from the download is run before the checksum matched. **Back to the previous version** in the settings restores the previous version and the data backup taken before the update for one release (changes since the update are lost). Installing automatically is a separate option, off by default. Linux (AppImage, `.tar.gz`) and Windows (portable `.zip`) update themselves; for the Windows installer and the macOS `.dmg` the app shows the download link and installing stays manual (your data is kept). As a systemd service the app restarts through exit code 75; the unit needs `Restart=on-failure` (or `always`).
- **Setup:** **Restart setup** repeats the first-run setup.
- **Telegram notifications:** optional and off by default. With **Enable notifications**, the app messages your own Telegram bot after automatic runs. Enter **Bot token** and **Chat ID**; **Send test message** checks them. The token stays on this computer. The daily message names, per depot, the value, the change vs the previous trading day and since start (EUR and %), the unrealised gain, the three biggest movers by name and the next savings plan (or "paused until …"). If today's close is missing, the last known close is used, with its date and age. There is no message on weekends, exchange holidays or when no depot advanced. Warnings always send, naming depot and instrument: a last close older than the set trading days (default 3), a manual price with its age, a failed advance with the reason, and a run that refreshed no price of any held instrument (such a run counts as failed). Quiet days (a depot's day change below the threshold, default 1 %, with no warning and no new decision) send nothing. Threshold, trading days and depots are set in Settings. **Send test message** sends the text built from the current data; `GET /api/notifications/preview` returns it too. The **weekly digest** (event "Weekly digest", weekday selectable, default Friday) is sent once a week after the last trading day up to that weekday (a holiday moves it to the day before, e.g. Thursday). Per depot it names the value, the change of the week and of the year (EUR and %), dividends, realised gains and taxes of the year, and the Sparer-Pauschbetrag used and left; for a taken-over depot gains, taxes and allowance are marked "estimated". The preview in the settings switches between the daily message and the weekly digest.

![Settings (synthetic sample data)](screenshots/en/settings.png)

### Automatic daily run
At the configured time (default 18:00 local time), the app updates prices and then advances all portfolios to the latest price. A missed run is caught up on the next start while the app runs. If a download fails, cached prices remain unchanged and the run is marked as failed; no prices are invented.

If data providers were unreachable, FolioSimLab retries the run by itself the same day: after 5, 15, 45 and 120 minutes, at most four times. A retry asks only for what was missing. **Data → Recent runs** shows the runs, the retries and what became of the Telegram message.

A message Telegram did not take (no internet, outage) is kept and sent as soon as Telegram answers again, also after a restart. It names the day of its run. Proposals, dividend and corporate-action notices and new decisions are never lost; a waiting daily summary is replaced by a newer one, and one outage gives at most one "data problem" message; another one only follows if something new fails. Failed depots and other errors are still reported. If Telegram rejects the token or chat ID, it is not retried in a loop: only the next run or saving the settings tries again. Switching notifications off discards waiting messages. If only Telegram's answer gets lost, a message can exceptionally arrive twice.

### Run as a background service
The daily run only happens while FolioSimLab is running. As a background service it starts
when you log in, without a window; open the interface at <http://127.0.0.1:8765/> (this
computer only). Starting the app normally then opens this running instance in the browser.
If port 8765 is taken, choose another one. The paths below match a default installation;
adjust them otherwise. Stop the service before restoring a backup; the service can apply an update itself (see Update).

Use `desktop --headless`: `serve` shows the same interface but does not prevent a second
instance on the same data directory.

**Linux (systemd user unit).** Put the AppImage at `~/Applications/FolioSimLab.AppImage` (or
set `ExecStart` to the extracted `FolioSimLab`) and save this file as
`~/.config/systemd/user/foliosimlab.service`:

```ini
[Unit]
Description=FolioSimLab

[Service]
ExecStart=%h/Applications/FolioSimLab.AppImage desktop --headless --port 8765
KillMode=mixed
Restart=on-failure

[Install]
WantedBy=default.target
```

```sh
systemctl --user daemon-reload
systemctl --user enable --now foliosimlab    # start now and at every login
loginctl enable-linger                       # optional: also run while logged out
systemctl --user disable --now foliosimlab   # remove again
```

**Windows (Task Scheduler).** In PowerShell, for the app installed with the installer:

```powershell
$exe = "$env:LOCALAPPDATA\Programs\FolioSimLab\FolioSimLab.exe"
$action = New-ScheduledTaskAction -Execute $exe -Argument "desktop --headless --port 8765"
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName FolioSimLab -Action $action -Trigger $trigger -Settings $settings
Start-ScheduledTask -TaskName FolioSimLab
```

Stop with `Stop-ScheduledTask -TaskName FolioSimLab`; remove with
`Unregister-ScheduledTask -TaskName FolioSimLab`.

**macOS (LaunchAgent).** Save this file as
`~/Library/LaunchAgents/io.github.naturelle137.foliosimlab.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>io.github.naturelle137.foliosimlab</string>
  <key>ProgramArguments</key>
  <array>
    <string>/Applications/FolioSimLab.app/Contents/MacOS/FolioSimLab</string>
    <string>desktop</string>
    <string>--headless</string>
    <string>--port</string>
    <string>8765</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
</dict>
</plist>
```

```sh
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/io.github.naturelle137.foliosimlab.plist
launchctl bootout gui/$(id -u)/io.github.naturelle137.foliosimlab   # stop
```

### Strategy configuration and versions
Every change to a strategy configuration (**Create new version** on the **Strategy** tab) creates a version that applies from the next simulation step. **Version history** lists all versions; previous versions and decisions stay unchanged.

### Data compatibility
On every start the app upgrades an existing database automatically. Before a schema change it writes a consistent backup to `<data directory>/backups/` and migrates a copy first; if that fails your data stays untouched. All released versions (v0.1.0 to v1.5.1) are supported starting points. Downgrading a data directory is not supported: keep a backup and the matching older app. Version 1.2.0 changes the database schema: data of v1.1.8 and older is migrated on first start after an automatic backup, and older versions can no longer open the data directory afterwards. Version 1.2.5 changes the schema again (0020, no table changes): data of v1.2.4 and older is migrated on first start after an automatic backup, and v1.2.4 and older can no longer open it afterwards. Version 1.3.0 migrates schema 0020 to 0022 and marks taken-over portfolios as real depots; older versions cannot open the migrated data. Version 1.4.0 migrates schema 0022 to 0024 and cancels estimated dividends a real depot had already booked (they show as expected); older versions cannot open the migrated data. Version 1.5.0 keeps schema 0024: data of v1.4.0 opens unchanged; alternatives of a real depot are recalculated by the first daily run. Version 1.5.1 keeps schema 0024 and recalculates existing alternatives once more by the first daily run. See [data compatibility](data-compatibility.md).

### Backup
`foliosimlab backup create` creates a ZIP in the data directory, `foliosimlab backup list` lists backups, and `foliosimlab backup restore <path-to-zip>` restores one after backing up the previous state.

**Included** in every backup (automatic ones too): the database, manual prices, the original files of imported documents (`documents/`) and the point-in-time figures (`observations/`, including those from your own ESEF reports and accepted facts). `backup create --include-cache` adds the rest of the market data cache. **Not included:** API keys and the Telegram token (`secrets/`), downloaded models, `cache/`, feature snapshots (`features/`) and reports.

A restore replaces documents and figures with the backed-up state; the automatic `pre-restore` backup holds the previous one. Backups of v1.2.2 and older contain neither, so existing files stay as they are. If the original file of a document is missing after such a restore, import the same file again. Backups that contain documents or figures cannot be restored with v1.2.2 or older.

If you copy the data directory by hand instead, close the app first and copy the whole directory: while the app runs, and after a crash, recent data is in `foliosimlab.sqlite-wal`.

## 8. MCP for AI assistants
The MCP server lets AI assistants such as Claude Desktop and Claude Code read and compare portfolios and create simulations. It has no real-order or delete tool. Every result carries `disclaimer: true`.

Example Claude Desktop `claude_desktop_config.json` (adjust the path):

```json
{"mcpServers": {"foliosimlab": {"command": "/Applications/FolioSimLab.app/Contents/MacOS/FolioSimLab", "args": ["mcp"]}}}
```

On Windows check the installation path, e.g. `C:\\Users\\<Name>\\AppData\\Local\\Programs\\FolioSimLab\\FolioSimLab.exe`, and double backslashes in JSON. On Linux use the AppImage or extracted `FolioSimLab` path. For Claude Code: `claude mcp add --transport stdio foliosimlab -- <path> mcp`. See [MCP details](mcp.md), including HTTP. Your assistant can then read portfolio data; enable HTTP only for trusted local programs.

## 9. Limitations
Version 1.5.0 is a minimum, not a complete tax program. Modelled: 25% German capital gains tax plus solidarity surcharge and optional church tax, saver's allowance, stock and other loss pots, equity-fund partial exemption, advance lump sum (§ 18 InvStG, flagged if fund prices or base rate are missing), foreign dividend withholding tax credit (§ 32d(5) EStG, up to treaty rate for starter-universe countries; with church tax by the formula (e − 4q) / (4 + k) of § 32d(1) EStG), and configurable broker fees.

Not modelled cases are visibly flagged instead of silently approximated:
- Advance lump sum without fund prices or a stored base rate.
- Not paying the tax on the advance lump sum. If the cash does not cover it, the simulation assumes you provide the shortfall, as § 44(1) sentence 7 and (1b) EStG require: exactly that amount is booked as a deposit from outside (an inflow, not a return), nothing is sold, and the portfolio page and decision list name year, tax, available cash and the amount paid in.
- Withholding for countries outside the starter universe, withholding inside funds, and refunds above treaty rates.
- Fees that cannot be attributed to an order (order fees enter acquisition cost or reduce proceeds; custody fees are not deductible, § 20(9) EStG); fund types outside the recorded types (assumed without partial exemption).
- Tax years without stored rules (rules are stored through 2027; later years are carried forward and flagged); stored exchange rates are not applied to simulations.
- **Instruments in a foreign currency:** only instruments quoted in EUR can be simulated. The US shares of the starter universe trade through their EUR listing (see section 4). Others (for example the Swiss shares) are data only: no currency conversion, no orders, valuations or dividends. They are shown disabled when you create a portfolio; portfolios created earlier keep running unchanged and name them on their page, including those that held a US share in USD before the switch.
- Corporate actions other than splits, spin-offs, stock-for-stock mergers (tax neutral under § 20 para. 4a EStG; funds and foreign currency are flagged), delistings and cash settlements, such as subscription rights.

**Corporate actions that arrive late:** if a split, dividend or other corporate action
reaches the app after its ex-date was already simulated, it is booked once on the current
simulation day (with that day's tax) for the shares held before the ex-date. If the update
brings no new trading day (for example a second update on the same day or at the weekend),
it is booked right away on the last simulated day. The decision
list names the ex-date. Where this cannot be booked correctly (for example a split after a
sale, or after shares of the same instrument arrived through a merger or spin-off), the
action is rejected with a reason. A late merger or spin-off is also rejected if the received
share has had a split or another corporate action since the ex-date. Dividends of the
received share already booked without the new shares are listed in the decision list and are
not corrected. Portfolios simulated with version 1.1.6 or
older get no late booking for ex-dates already simulated.

**Wrong stored values from versions 1.2.0 and older:** if a split fell on a day without a
price (exchange closed), these versions stored the portfolio value of that day with the old
price and the new number of shares. Stored values are not recalculated. The portfolio page
names the affected days and instruments: their stored value, the volatility and the maximum
drawdown are distorted. The net liquidation value of these days, however, is calculated from the
correct position value. A new portfolio with the same settings calculates these days
correctly. The overview and the comparison report (including its export) name these days too
when their figures are affected. The portfolio drawdown crisis rule uses the correct value from
the next simulated day on: a purchase pause it triggered wrongly then ends with a "resolved"
record. Earlier decisions stay and missed purchases are not made up. If the market data has
changed since and the stored value can no longer be reproduced, the day is neither named nor
corrected.

**Prices corrected later:** market value, value and net liquidation value of a simulated day stay on the prices the simulation used. Portfolios simulated before version 1.1.7 did not store these prices: if a price of such a day changes, the day shows no net liquidation value and the portfolio page says why. The same holds for the holdings table: weight and profit/loss rest on the prices of the simulation; if they cannot be reproduced, both are left out with the note *Price changed later* until a new day is simulated. The *Concentration and currency risk* section, the trade list of the optimisation (current weights and invested value) and the tax on withdrawals in the goal projection use the prices of the simulation too. If these cannot be reproduced, the risk metrics, the trade list (status `price_changed`) and the projection with tax are left out, each with the reason; the projection without tax still works. The optimiser's target weights, volatility and expected return are still estimated from the current price history.

Prices are daily closing prices and execution assumes the close without market impact. Third-party data may have gaps or errors; the starter universe is small and ticker changes can result in missing data (**No data**). macOS packages are not notarised and Windows packages are unsigned. The interface is available in German and English.

## 10. FAQ
**Account or internet?** No account. Internet is needed to fetch market data; simulations run offline.

**Why does it say "Market data is incomplete or stale."?** At least one instrument has old prices or gaps. Update under **Data**.

**Can I place real orders?** No, never.

**Where is my data?** See **Data storage** under **Settings**.

**How do I uninstall?** Use Apps on Windows, delete the app on macOS, or delete the file on Linux. The data directory remains and can be deleted manually.

**The interface does not open on Linux.** Open the address (`http://127.0.0.1:<port>`) from `instance.json` in the data directory in your browser.

**Report a problem:** [GitHub Issues](https://github.com/naturelle137/FolioSimLab/issues), without personal data.

## 11. Reproducible research
These terminal commands use the active data directory. On an installed system use the full program path if needed. Load prices first; missing values are never invented.

### Benchmarks and feature snapshots
Register and inspect the supplied benchmarks before a run:

```sh
foliosimlab research benchmarks register
foliosimlab research benchmarks list
```

Registration fixes version and content hash immutably; a changed definition needs a new version. Register the benchmark before the run's configuration time. For example, `features.yaml`:

```yaml
universe: [IE00B4L5Y983]
dates: ['2024-03-31', '2024-06-30']
features: [ret_1m, vol_60d]
```

`foliosimlab research features build --config features.yaml` creates an immutable snapshot and prints its ID and path. Missing or stale inputs are flagged. The manifest contains feature versions and input fingerprints; historical observations are used only from their known availability time.

### Walk-forward
The YAML or JSON config includes `sim` (at least `instruments` and `start_capital`), `benchmark` with `id` and `version`, timezone-aware `configured_at`, and `splits` with `mode` (`expanding` or `rolling`), `train_size` and `test_size`. Optional `calendar_start` and `calendar_end` limit the period; `purge` and `embargo` separate training and test samples. `feature_snapshot` records the snapshot ID.

```sh
foliosimlab research walkforward --config walkforward.yaml --output report.json
```

CAGR and maximum drawdown of each test window, like TWR, volatility and Sharpe, exclude deposits and withdrawals (savings, savings plans, withdrawals, paid-out dividends): they are computed from the time-weighted return. Reports before version 5 with such flows show distorted CAGR and drawdown. From report version 6 the figures of each test window also include the costs of its first day, and from version 7 those of money paid into an empty portfolio. From version 8 volatility and Sharpe of prices that are not daily are annualised by their actual spacing, from version 9 also with two or three prices a week; run older reports again.

Without `--output`, JSON is printed to the terminal. Missing or changed snapshots and unregistered, changed or late benchmarks stop the run. The report records configuration hash, benchmark and, if supplied, snapshot ID and feature versions. The snapshot is checked and referenced, but not used as strategy input. Existing strategies are not fitted in the training window; simulation occurs in each test window. Results are research, not investment advice.

### Probabilistic forecasts
`foliosimlab research forecast train --config forecast.yaml` computes walk-forward quantile forecasts (naive empirical quantiles, linear quantile regression, optional LightGBM via `gbm`) for configured horizons and levels. The report includes pinball loss, coverage and interval width per window. `--conformal` or `conformal: {fraction: …}` calibrates intervals on a separate earlier calibration window; the report compares raw and calibrated coverage to target and tolerance and shows the coverage gate. Missing data yields “not evaluated”, never a silent pass. `foliosimlab research forecast report <report.json> [--conformal] [--benchmark]` produces HTML; the **Research** view shows intervals, coverage per window and gate status.

**Chronos-2 (comparison only):** `foliosimlab research forecast benchmark --model chronos-2` compares the pretrained model on the same windows. It is labelled contemporary pretrained, not point-in-time clean, because training data extends beyond forecast dates; it is never registered and passes no gate. The `chronos` extra (with PyTorch) is not in the installer. Weights are downloaded to `models/chronos-2` in the data directory only with explicit `--download`. Results are examples, not advice.

### Macro data and FRED key
`foliosimlab data macro --source ecb` loads supported ECB series. FRED/ALFRED requires your own free [API key](https://fred.stlouisfed.org/docs/api/api_key.html). Local API `PUT /api/settings/fred` accepts JSON field `api_key`; an empty value removes it. The key is outside the database at `secrets/fred_api_key` in the data directory and excluded from backups. Do not copy it into configuration examples or reports. `foliosimlab data macro --source fred` loads configured series; `--series UNRATE` selects one. Without a key the fetch fails visibly. ALFRED vintages are used from their respective availability; for older data the first available vintage need not match the original publication date. See [data sources](data-sources.md) for terms.

## 12. Comparison report
The **Comparison report** view compares virtual portfolios and passive benchmarks over the same period: metrics after costs and tax, decisions by type (including doing nothing), crisis triggers, adopted variants and the counterfactual **“Do nothing” delta (final value)** from the start of the period. Choose **Portfolios (virtual investors)** and **Passive benchmarks**, then select **Create report**. **Export as Markdown and HTML** stores the report under `reports/comparison/` in the data directory. CLI: `foliosimlab research compare --portfolio <ID> --portfolio <ID> --benchmark <ID>@<Version>`. Differences in capital, savings plan, tax or broker are reported; the portfolios remain unchanged. Simulation, not advice.

## 13. Text and knowledge
FolioSimLab can store annual reports and other documents as point-in-time evidence and explain decisions in words. Everything stays on your computer; a language model is optional and never decides. Not investment advice.

### ESEF import
ESEF/iXBRL reports (Arelle) supply figures to the point-in-time store:

```sh
foliosimlab data esef import <report.zip> --entity <instrument-ID> --available-at 2026-03-31
foliosimlab data esef fetch --lei <LEI> --entity <instrument-ID>
```

`import` reads a local `.zip` or `.xhtml` report; `fetch` retrieves it from filings.xbrl.org. The time when a figure became available (`available_at`) comes from the source or is explicitly supplied, never inferred from the period end. Corrections appear as later revisions. Skipped entries are counted with reasons.

### Knowledge view
Under **Knowledge** (`/wissen`), use **Import document** (HTML, XHTML or plain text; PDF is not supported) or `foliosimlab knowledge import`, search with **Full-text search** and see **Sections** with highlighted quotations. The **Facts** table shows status and **Rejection reason**. **Extract** starts the extraction, which needs a ready local language model; a fact is accepted only when its verbatim quotation appears at the indicated source position and, where available, agrees with XBRL. Documents are immutable and append-only, identified by SHA-256. See [architecture](architecture.md) for formats and limitations.

### Optional local language model
Under **Settings**, section **Local language model**, choose the **Provider** (**Ollama** or **llama.cpp server**). The **Address (local only)** must be on this computer (`127.0.0.1`/`localhost`); nothing leaves the computer. Only models with Apache-2.0 or MIT weights are allowed (see `llm/models.yaml`, for example `qwen3:4b`, `qwen3.5:9b`, `gpt-oss:20b` and `phi4-mini:3.8b`). FolioSimLab does not download weights; for Ollama use e.g. `ollama pull qwen3:4b`, or start the llama.cpp server with `--alias <model-ID>`. The entire application works without a model; the installer starts without an installed LLM.

### Decision explanations
**Show explanation** in the decision journal gives a source-labelled explanation of a decision. It starts as a fixed template in the interface language, based on stored facts. A model-generated text is accepted only if every number, date and instrument appears in the cited facts; otherwise the template is used and the reason recorded. Explanations are cached immutably. Internal record references and technical field names are not shown; the cited facts carry translated labels and values. They document the simulation and are not recommendations.

## Real bookings on a real depot

On a real depot the journal offers **Record a real booking**: buy, sell,
savings-plan execution, dividend (gross, foreign withholding), fee, deposit and withdrawal with the
real date, price, quantity and order fee. Nothing is sent to the broker. A date in the past (at most
the last calculated day) changes that day and all later ones: positions, FIFO lots, tax pots and
performance are recalculated from the events.

If the broker withheld tax (capital gains tax, solidarity surcharge, church tax), enter it on a sale
or dividend; it replaces the tax engine's estimate for that booking (also an entered 0). Blank
fields stay estimates. The journal marks bookings **real** and the simulation's figures
**estimated**. A correction is a reversal: original and reversal stay visible, then you
book again. A real dividend closes the expected one of the same security (see below). Not modelled and refused: a fund purchase or distribution in a closed year (advance lump
sum already booked), securities outside the depot, foreign currency, negative cash. Not investment advice.

## Reconcile the depot statement

In the journal of a real depot, **Reconcile depot statement** reads your broker's depot statement as CSV
(generic `isin,quantity,avg_cost[,acquired]` or the ING "Depotübersicht"; see `docs/data-import.md`).
The file stays on your computer, there is no broker connection. Each position is compared as of the
statement date (the date entered, else the one in the file, else the last calculated day): units and cost
basis, missing and extra positions, each with one plain sentence. Positions that match are collapsed.

You book the chosen differences as a **position correction**: units and cost basis are adjusted, no money
moves and no sale is recorded. If the difference is an actual sale or dividend, record it as a real
booking instead so the tax is right. Afterwards the same statement shows no difference; holdings, tax lots
and valuation are recalculated from the events. A file in an unknown format or with an unreadable row is
refused with line and reason and nothing is booked. An ISIN outside the instrument list is shown but not
booked. Not investment advice.

## Hints for real depots (concentration)

If after the daily run one position of a real depot is above the weight threshold (default 20 %; with look-through where fund holdings are imported), a **proposal** with status "open" appears on the depot page in the **Proposals** list below value and gain and arrives via Telegram (event "New decision"). Funds without imported holdings are judged by their index: a broad index fund (e.g. MSCI World, MSCI ACWI, FTSE All-World, STOXX Europe 600) is no concentrated position; a narrow one (e.g. Euro Stoxx Select Dividend 30) is flagged like a single holding. With an unknown index (such as funds you added yourself) the list only says "fund holdings without look-through, not assessed", with no sale option. Each list entry shows title, trigger and tax effect with **Accept** and **Dismiss**; **Details** expands the rest. The proposal names weight and threshold, first recommends to **redirect the savings plans** (new split, months until below the threshold at current amounts and unchanged prices; no sale, no tax), then a **sale** as second option with fee and estimated tax (or "not modelled"), and lists "do nothing" as the alternative. Accepting or dismissing needs a reason and is kept in the decision log; nothing is executed. There is at most one open proposal per depot and position, and a 30-day pause after an answer. Under **Settings → Hints for real depots** each rule (year end, concentration) can be switched on or off and its threshold set (API `/api/settings/watch-rules`, MCP `get_watch_rules`, `set_watch_rules`, `concentration_proposals`). Simulation, not investment advice.


## Hints for real depots (crisis and top-up)

**Crisis review:** when a position of a real depot falls from its highest adjusted close to or beyond the "review" crisis level (default 20 %; "observe" is half; a single holding reaches "review" at most – "act" exists only for the depot or market thresholds configured in the strategy), a **proposal** appears with the drawdown, comparable earlier, fully recovered falls of the same holding from the stored prices (depth, months to recover), fee and estimated tax of selling the whole holding now (or "not modelled") and "do nothing" as the first alternative. **Top-up:** when a holding with an active savings plan is at least X % (default 15 %) below its 52-week high or 200-day mean, the app proposes a one-off top-up of one plan instalment with the fee of a single order against the plan execution. Both rules can be switched on/off with thresholds under **Settings → Hints for real depots**. Per rule and position one proposal is open at most, an answer silences it for 30 days, and each rule creates at most two proposals per depot within seven days. Accepting or dismissing needs a reason (decision log); Telegram reports new proposals. Where the price history is missing (too short, stale, no adjustment factor) the position is listed as "not modelled"; nothing is filled in. Nothing is executed. Simulation, not investment advice.

## Savings plans on a real depot: expected until the broker executes

On a real depot the simulation does not buy at a simulated close. On the plan day the
execution shows as **expected** on the depot page, in the journal and in the daily message;
holdings do not change. **Confirm** opens the form (date and amount pre-filled): enter price,
quantity and order fee from the statement. **Failed** closes it without a booking. Per depot,
**Confirm savings plans automatically at the close** books them as an estimate like a
simulation. Open expectations older than 5 trading days appear as a data warning in the daily
message.

## Tax year closed (real depot)

From 1 January the depot page shows **Tax year {year} closed**: realised gains and losses by pot
(stocks, funds), dividends gross and net, withheld capital gains tax, solidarity surcharge and
church tax, foreign withholding tax by country with the creditable part and the part reclaimable
from the source state (§ 32d (5) EStG; countries without a rule and funds: "not modelled"),
allowance used and unused, loss pots carried forward and the Vorabpauschale. It contains the
Vorabpauschale **of the year before** (received in January of the report's year, § 18 (3)
InvStG); the one of the report's year is only an outlook. Each figure is marked **from the
broker** (entered by you) or **estimate** (calculated); gains, credit, allowance and loss pots
are always calculated. Expected, unconfirmed dividends and savings-plan executions are in no sum;
one line names how many there are. A depot taken over during the year says **captured from
{date}**; if nothing taxable happened since, one sentence says so instead of a table. **Save as
HTML** or **Save as CSV** keeps the report. It is not tax advice: check it against the broker's
annual tax certificate.

In January the card asks for your exemption order at this broker for the new year. The confirmed
amount applies to estimates from that year on (estimates already booked are adjusted); closed
years do not change. Mistyped or changed? **Change amount** next to the sentence below the
figures reopens the field, also outside January. While a calculation for the depot is running,
nothing is saved. With Telegram set up (event "new decision"), the first run in January sends
the report once and, while nothing is confirmed, the reminder once.

## Dividends and open items on a real depot

A real depot never reinvests a dividend and books no estimate. On the ex-date (or the next
trading day) the dividend shows as **expected** with estimated gross, withholding tax and net: on
the depot page, in the journal and in the daily message. Holdings and cash change only when you
**confirm the credit** (form pre-filled; enter day, gross and taxes from the statement).
**Failed** closes it without a booking. Confirming savings-plan instalments or entering trades
dated before the ex-date resizes the expected dividend to the units then held; so does cancelling
a confirmed dividend.

A fund distribution still expected or already booked at the turn of the year reduces that year's
Vorabpauschale; correcting it later does not deduct it a second time. Closed years are not
assessed again: if you mark such a distribution **Failed** after the turn of the year, or enter
other figures, the booked Vorabpauschale stays as it is.
The tax booked on it stays too. If cash no longer covers it after a cancellation, the missing
amount is booked as paid in (an estimate, § 44 (1) sentence 7 EStG) and cancelled again once a
later booking makes it unnecessary.

Start screen and depot page show one line ("N executions open · M dividends open"). There you
confirm all or selected items at once at their expected values (savings plan: close of the plan
day with the savings-plan fee; dividend: the estimate) or mark them failed. The journal marks
such bookings **confirmed without statement**; to correct one, reverse it and book again. An item
without a close stays open.

Estimated dividends a real depot booked earlier are cancelled at the first start (with their
reinvestment or payout) and listed as expected. If the reinvested units were sold since, the
dividend stays booked and the decision log says why. Open dividends older than 30 trading days
are a data warning. Simulations keep their dividend handling; the alternatives of a real depot
keep dividends as cash like the depot ("keep the depot unchanged" only once you confirm them). Not investment advice.
