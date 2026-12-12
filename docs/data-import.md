# CSV import format

For users who bring their own market data (`foliosimlab.data.csv_import.CsvProvider`).
UTF-8 (BOM allowed), header row required, `,` separator, `.` decimal point, ISO dates.
Values need at most 8 decimals; more is rejected, not rounded.

**Bars** (`backend/tests/fixtures/sample_bars.csv`)

| column | required | meaning |
| --- | --- | --- |
| `date` | yes | `YYYY-MM-DD` |
| `close` | yes | raw (unadjusted) close, must be > 0 |
| `adj_factor` | no | multiplier giving the adjusted close; left empty if unknown |
| `volume` | no | traded volume |

**Corporate actions** (`backend/tests/fixtures/sample_actions.csv`):
`date,kind,value[,child_instrument,cost_share]`; `kind` is

| kind | `value` | extra columns |
| --- | --- | --- |
| `dividend` | gross cash per share | |
| `split` | new shares per old share | |
| `spin_off` | child shares per parent share | `child_instrument` (registered instrument id) and `cost_share` (0..1, share of the parent cost basis moved to the child) are required |
| `delisting` | settlement price per share, `0` = worthless | |
| `cash_merger` | cash per share | |

The cost-basis split of a spin-off is never guessed: a row without `cost_share` is rejected on
import, and a stored spin-off the simulation cannot apply (no cost share, unregistered child) is
recorded as a rejected decision. Provider adapters (Yahoo) map these kinds only where the
provider supplies them; today none does. Amounts are in the instrument currency; the
simulation applies delisting/cash merger only for base-currency instruments.

Imported rows are cached as Parquet with provider `csv`, `fetched_at` and the
source reference `<file>:<line>`. Non-positive prices and duplicate dates are
flagged in the import report and not stored; extreme jumps (>50 % day over day,
raw close) are flagged and stored. Imported data is marked non-redistributable.
`GET /api/data/status[?as_of=YYYY-MM-DD]` reports per instrument the last bar,
staleness, gaps (>5 calendar days between bars) and recent provider errors.
