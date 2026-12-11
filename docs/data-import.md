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

**Corporate actions** (`backend/tests/fixtures/sample_actions.csv`): `date,kind,value`;
`kind` is `dividend` (gross cash per share) or `split` (new shares per old share).

Imported rows are cached as Parquet with provider `csv`, `fetched_at` and the
source reference `<file>:<line>`. Non-positive prices and duplicate dates are
flagged in the import report and not stored; extreme jumps (>50 % day over day,
raw close) are flagged and stored. Imported data is marked non-redistributable.
`GET /api/data/status[?as_of=YYYY-MM-DD]` reports per instrument the last bar,
staleness, gaps (>5 calendar days between bars) and recent provider errors.
