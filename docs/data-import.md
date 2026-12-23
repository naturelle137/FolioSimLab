# CSV import format

For users who bring their own market data (`foliosimlab.data.csv_import.CsvProvider`).
UTF-8 (BOM allowed), header row required, `,` separator, `.` decimal point, ISO dates.
Values need at most 8 decimals; more is rejected, not rounded.

A decimal comma is not a decimal point: unquoted, `100,5` splits into two cells; quoted, `"100,5"`
is an unreadable number. In both files a row is refused with file and line
(`data.csv.surplus_cells`), and nothing of the file is imported, if

- it has a non-empty cell beyond the last named header column, or
- it has more cells than the header and a whole number in `close`, `adj_factor`, `value`,
  `cost_share`, `cash_per_share` or `fraction_price` is directly followed by another bare number
  (`100,5,` could be 100.5).

Other empty trailing cells are accepted. A row with no more cells than the header cannot be told
apart from intended values. Rows cached before this check are kept as stored: if a source file may
have contained decimal commas, correct it and import it again.

**Bars** (`backend/tests/fixtures/sample_bars.csv`)

| column | required | meaning |
| --- | --- | --- |
| `date` | yes | `YYYY-MM-DD` |
| `close` | yes | raw (unadjusted) close, must be > 0 |
| `adj_factor` | no | multiplier giving the adjusted close; left empty if unknown |
| `volume` | no | traded volume |

**Corporate actions** (`backend/tests/fixtures/sample_actions.csv`):
`date,kind,value[,child_instrument,cost_share,cash_per_share,fraction_price]`; `kind` is

| kind | `value` | extra columns |
| --- | --- | --- |
| `dividend` | gross cash per share | |
| `split` | new shares per old share | |
| `spin_off` | child shares per parent share | `child_instrument` (registered instrument id) and `cost_share` (0..1, share of the parent cost basis moved to the child) are required |
| `stock_merger` | new shares per old share | `child_instrument` (the new instrument, registered) is required; optional `cash_per_share` (additional cash per old share) and `fraction_price` (price per new share for the fractional entitlement, required when the ratio yields fractions) |
| `delisting` | settlement price per share, `0` = worthless | |
| `cash_merger` | cash per share | |

The cost-basis split of a spin-off is never guessed: a row without `cost_share` is rejected on
import, and a stored spin-off the simulation cannot apply (no cost share, unregistered child) is
recorded as a rejected decision. A stock merger is tax neutral for the share part (§ 20 Abs. 4a Satz 1 EStG: cost basis,
acquisition date and FIFO order carry over); cash (also for fractions) is income under Satz 2.
Missing ratio, target or fraction price stop the action as a rejected decision; fund or
non-EUR cases are flagged `stock_merger_conditions_not_modelled`. Provider adapters (Yahoo) map these kinds only where the
provider supplies them; today none does. Amounts are in the instrument currency; the
simulation applies delisting/cash merger only for base-currency instruments.

Imported rows are cached as Parquet with provider `csv`, `fetched_at` and the
source reference `<file>:<line>`. Non-positive prices and duplicate dates are
flagged in the import report and not stored; extreme jumps (>50 % day over day,
raw close) are flagged and stored. Imported data is marked non-redistributable.
`GET /api/data/status[?as_of=YYYY-MM-DD]` reports per instrument the last bar,
staleness, gaps (>5 calendar days between bars) and recent provider errors.

## Opening positions (existing depot)

Used by the "take over an existing depot" option of the portfolio form, and by the API and MCP
(`opening_csv`). UTF-8 (BOM allowed), header row, at most 500 rows. Any invalid row rejects the
whole file with its line number. The header row decides the separator, `,` or `;`; a German Excel
saves `;`, decimal commas and `TT.MM.JJJJ` dates.

```csv
isin,quantity,avg_cost,acquired
DE000SYNTH03,123.456789,71.20,2019-04-01
DE000SYNTH01,40,35.50,
```

```csv
isin;quantity;avg_cost;acquired
DE000SYNTH03;123,456789;71,20;01.04.2019
DE000SYNTH01;40;35,50;
```

| column | required | meaning |
| --- | --- | --- |
| `isin` | yes | an instrument known to the app, in EUR; one row per ISIN |
| `quantity` | yes | > 0, at most 6 decimals, as held at the start of the start date |
| `avg_cost` | yes | average acquisition cost per share in EUR, fees included, >= 0 |
| `acquired` | no | `YYYY-MM-DD` or `DD.MM.YYYY`, before the start date; empty = unknown, before the start |

Numbers never carry thousands separators (`1.000,50` is refused) or currency signs.

| separator | decimal mark | refused as ambiguous |
| --- | --- | --- |
| `;` | comma or point: `12,5`, `12.5` | a point followed by exactly three digits after 1 to 3 digits (`1.234`, `0.125`; write `1234` or `0,125`), as in the German form fields |
| `,` | point: `12.5` (`1.234` is 1.234); a comma only inside quotes: `"12,5"` | a quoted comma that could group thousands (`"1,234"`; write `1234` or `1.234`) |

An unreadable or ambiguous number is reported as `opening.csv_invalid:<line>:quantity_format` or
`avg_cost_format`.

*Not tradable* and a manual price are set in the form, or per position in the API/MCP list
`opening_positions` (`tradable`, `manual_price`).

## Depot statement of a broker (reconciliation of a real depot)

**Reconcile depot statement** (journal of a real depot, API `POST /api/portfolios/{id}/reconcile`, MCP
`reconcile_depot`) reads the statement you export from your broker. Two formats are detected:

- **generic**: `isin,quantity,avg_cost[,acquired]` exactly as for opening positions (above).
- **ING Depotübersicht** (`ing-depotuebersicht`, version 1): `;`-separated with German numbers
  (`1.234,56`). A few lines of header information come first (a line with `Stand`, `Bewertungsdatum` or
  `per` and a date `TT.MM.JJJJ` gives the statement date); the table starts at the row that contains
  `ISIN` and a quantity column (`Stück/Nominal`, `Stück`, `Nominal`, `Bestand`, `Anzahl`) and needs
  `Einstandskurs` (average cost per unit) or `Einstandswert` (total cost); `Währung` must be EUR if
  present; other columns are ignored; the table ends at the first empty line. The adapter follows the
  documented column layout and is tested with a synthetic file; if a real export differs it is refused
  with line and reason, never read on a guess.

The whole file is refused (`reconcile.import_invalid:<line>:<code>`, nothing booked) for an unknown
format, a missing or duplicated ISIN, an unreadable quantity or cost, or a non-EUR currency.

## Fund holdings (ETF look-through)

For the optional look-through in the risk analysis (`GET /api/portfolios/{id}/risk?look_through=true`,
toggle in the risk panel). FolioSimLab bundles and scrapes no holdings: only files you import
are used (`backend/tests/fixtures/holdings/fund_a.csv`). There is no UI upload.

```
foliosimlab data holdings import <ISIN> <file.csv> --as-of YYYY-MM-DD --source "<provenance>" \
    [--delimiter '|'] [--map weight="Anteil am Fonds" --map name=Wertpapier ...]
```

The ISIN must belong to an ETF instrument used in a portfolio. The first line is the header row
(no preamble lines; no Excel files). A file as a German Excel saves it works as it is:

- **Separator:** `--delimiter` always wins. Without it `,` is tried first; if the required columns
  are not found, `;`.
- **Encoding:** UTF-8 (BOM allowed); a file that is not valid UTF-8 is read as Windows-1252. A file
  that is neither is refused.
- **Weight:** percent with a decimal point or a decimal comma. A weight is at most 100, so there
  is no thousands separator: `4.123` and `4,123` both mean 4.123 %. A value with both characters,
  or more than one of them (`1.234,5`, `1,2,3`), is refused with its line number.

| field | required | default header names (case-insensitive; English wins over German) |
| --- | --- | --- |
| `weight` | yes | `weight`, `weight %`, `weight (%)`, `weight_percent`, `% of net assets`, `gewicht`, `gewichtung` (both also with ` %` or ` (%)`); percent, `%` suffix allowed, also after a space |
| `isin` | one of `isin`/`name` | `isin`, `constituent_isin` |
| `name` | one of `isin`/`name` | `name`, `constituent`, `holding`, `security` |
| `currency` | no | `currency`, `ccy`, `währung` |
| `sector` | no | `sector`, `sektor`, `branche` |
| `country` | no | `country`, `location`, `land`, `standort` |

Sector and country names are not translated (country cells are upper-cased): `Deutschland` and `DE`
count as two countries.

In a `,` separated file an unquoted decimal comma (`4,5`) splits into two cells. With every
separator a row with a non-empty cell beyond the last named header column is refused with its line
number; in a `,` separated file so is a row whose column right after the weight holds a bare number
(`currency` always; `isin`, `name`, `sector`, `country` when the row also has more cells than the
header). Digits followed by `%` (`5%`, `5 %`) in that column are refused for every one of these
fields, with or without surplus cells: they are never a legitimate value there. If the column right
after the weight is not an imported field (for example a market value), a cut-off weight cannot
be detected there. `4.5%`, quoted `"4,5%"` and `4,5%` in a `;` file stay accepted. Empty trailing cells are accepted. Versions imported before this check are kept as stored: if a source
file may have contained decimal commas, correct it and import it again.

`--map FIELD=HEADER` overrides the header of a field. A row with an invalid weight (outside
0..100), a duplicate constituent, or a file whose weights sum to more than 100.5 % rejects the
whole file; nothing is stored then. Missing currency/sector/country stay `unknown`, never guessed.

Each import is an immutable version per fund and `as_of` with its source label and a hash of the parsed rows;
re-importing identical content is a no-op; changed content (file or column mapping) for the same date becomes a new version
(the newest one wins). Risk on a day `d` uses the latest version with `as_of <= d`; later files
are never used. Without such a version the fund stays one opaque position and is listed as
not looked through. Weights summing to 100 % +- 0.5 % are rescaled to 100 %; a smaller sum leaves
the remainder as `unknown` (shown per fund in the response under `holdings`). Exposures are
aggregated per constituent (ISIN, else name) across funds and directly held stocks with the same
ISIN; concentration and the Herfindahl index use the aggregated known exposures. Unknown
remainders (one per fund, key `unknown:<fund>`) are listed but excluded from top-N and Herfindahl,
which are then lower bounds.
