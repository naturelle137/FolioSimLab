# Data compatibility

FolioSimLab upgrades existing SQLite data automatically on startup and through
CLI commands. Supported starting points are all released schemas: v0.1.0
(revision 0008), v0.2.0-alpha (0011), v0.3.0-alpha (0012), v0.4.0-alpha and
v0.5.0-alpha (0013), v0.6.0-alpha and v0.7.0-alpha (0014), and v0.8.0-alpha
(0016). The upgrade matrix builds each released schema and checks ledger replay
and backup/restore. v0.9.0, v1.0.0, v1.1.0, v1.1.1, v1.1.2, v1.1.3, v1.1.4, v1.1.5 and v1.1.6 use schema 0016 (v0.9.0, v1.0.0, v1.1.0, v1.1.1, v1.1.2, v1.1.3, v1.1.4, v1.1.5 and v1.1.6 are tested matrix entries), so among these versions a v0.8.0-alpha, v0.9.0, v1.0.0, v1.1.0, v1.1.1, v1.1.2, v1.1.3, v1.1.4, v1.1.5 or v1.1.6 data directory opens unchanged.

v1.1.7 uses schema 0017, which adds the table `sim_price_basis` (additive; see the
counterfactual engine in [architecture](architecture.md)). Data from v1.1.6 and older is
migrated after an automatic backup; existing rows are not changed. Older app versions
cannot open the data directory afterwards. v1.1.8 keeps schema 0017 (v1.1.7 is a tested
matrix entry), so a v1.1.7 data directory opens unchanged.

v1.2.0 uses schema 0019. Schema 0018 adds the table `savings_plan_version`
and schema 0019 the columns `data_from` and `user_added` of the instrument master (both additive;
v1.1.8 is a tested matrix entry). Data of v1.1.8 and older is migrated after an automatic
backup; older app versions cannot open the data directory afterwards. No plan version is
written for existing portfolios: they keep saving by the savings amount of their setup. With the
first data update, the US equities of the starter universe switch from their USD to their EUR
listing: cached USD prices are moved to `market/retired/` (not deleted), and portfolios created
earlier keep treating these instruments as foreign, so they continue and replay unchanged and
cannot add them to a savings plan.

v1.2.1 keeps schema 0019 (v1.2.0 is a tested matrix entry), so a v1.2.0 data directory opens
unchanged. Stored values and ledger events are not rewritten.

v1.2.2 keeps schema 0019 (v1.2.1 is a tested matrix entry), so a v1.2.1 data directory opens
unchanged; its database is switched to write-ahead logging (below), and v1.2.1 opens it again
after a clean exit. Stored values and ledger events are not rewritten. Figures calculated on
request can differ from v1.2.1 where the [changelog](../CHANGELOG.md) names a correction.

v1.2.3 keeps schema 0019 (v1.2.2 is a tested matrix entry), so a v1.2.2 data directory opens
unchanged. Stored values and ledger events are not rewritten. A portfolio that a withdrawal
plan had stopped continues with the next simulation run. Backups of v1.2.2 stay restorable
(below).

v1.2.4 keeps schema 0019 (v1.2.3 is a tested matrix entry), so a v1.2.3 data directory opens
unchanged. Stored values and ledger events are not rewritten. A fund whose first price of a year
is dated after 10 January is now named in the tax notices, also for years already booked.

v1.2.5 uses schema 0020 (v1.2.4 is a tested matrix entry). No table changes: the ledger
gains the event `Vorabpauschale` (#304), and the revision makes older versions
refuse such data and backups instead of failing on the unknown event. Data directories of v1.2.4 and older
are migrated on first start after an automatic backup; existing ledger
events are not rewritten.

v1.2.6 keeps schema 0020 (v1.2.5 is a tested matrix entry), so a v1.2.5 data directory opens
unchanged, and v1.2.5 opens it again after a clean exit. Stored values and ledger events are not
rewritten. Figures calculated on request can differ from v1.2.5 where the
[changelog](../CHANGELOG.md) names a correction.

v1.2.7 keeps schema 0020 (v1.2.6 is a tested matrix entry), so a v1.2.6 data directory opens
unchanged, and v1.2.6 opens it again after a clean exit. Stored values and ledger events are not
rewritten. Risk figures, projection and optimiser results calculated on request differ from v1.2.6
where prices are not daily (see the [changelog](../CHANGELOG.md)).

v1.2.8 keeps schema 0020 (v1.2.7 is a tested matrix entry), so a v1.2.7 data directory opens
unchanged, and v1.2.7 opens it again after a clean exit. Stored values and ledger events are not
rewritten, and figures are the same as in v1.2.7; only the reading of the existing depot CSV
changed (see the [changelog](../CHANGELOG.md)).

v1.2.9 keeps schema 0020 (checked on `main`; v1.2.8 is a tested matrix entry), so a v1.2.8 data
directory opens unchanged, and v1.2.8 opens it again after a clean exit. Stored values, ledger
events and imported fund holdings versions are not rewritten, and figures are the same as in
v1.2.8; only the reading of fund holdings and market data CSV files changed (see the
[changelog](../CHANGELOG.md)).

v1.3.0 changes the schema from 0020 to 0022, adding portfolio type, archival and shadow alternatives.
Existing portfolios with opening positions are classified as real depots. v1.2.9
is included in the upgrade matrix. Older applications cannot open the migrated data;
keep the backup and the matching older application.

v1.4.0 uses schema 0024. Schema 0023 adds `savings_expectation` and
`portfolio.auto_confirm_savings`, schema 0024 `dividend_expectation` and
`savings_expectation.unverified` (all additive). v1.3.0 data (0022) is migrated after an automatic
backup; older applications cannot open the data directory afterwards. Estimated dividends booked on
a real depot are then cancelled by `Reversal` events at startup: the events stay in the journal and
the dividends are listed as expected (#401). The upgrade matrix includes v1.3.0, with a real depot
written by the v1.3.0 code that has booked estimated dividends.

v1.5.0 keeps schema 0024 (v1.4.0 is a tested matrix entry, with a real depot written by the v1.4.0
code that has open savings-plan executions, a hold shadow and concentration proposals), so a v1.4.0
data directory opens unchanged, without a migration or an automatic backup: keep your own backup
(`foliosimlab backup create`). No ledger event of a depot is rewritten. The first daily run simulates
alternatives that received money or income the depot did not (#402) again from their start day;
stored concentration proposals on broad or unassessed funds are no longer listed, their decision
records stay (#403). Downgrading is not supported.

v1.5.1 keeps schema 0024. The first start discards the runs of all alternatives once (they are
derived data) and the first daily run simulates them again (#432).

Before upgrading, the application creates a consistent SQLite archive under
`<data_dir>/backups/`. Migrations run on a copy of that backup; a failure leaves
the original database untouched and the backup available. An unknown revision
is refused before migration; use a compatible newer application. Backups keep
the newest five archives by default; `FOLIOSIMLAB_BACKUP_RETENTION` changes
the count. `foliosimlab backup create --include-cache` also includes the market
cache. `foliosimlab backup list` and `foliosimlab backup restore PATH` list and
restore archives; restore checks checksums and creates a pre-restore backup.
Close other FolioSimLab processes using the same data directory before upgrading
or restoring; the backup lock only coordinates operations within one process.
Restart the app after restoring. Back up other data directory contents separately:
archives do not include models, secrets, caches, feature snapshots or reports.

Every archive, including the automatic ones, holds the original documents and the
point-in-time figures; restoring replaces both directories with the archived state.
Archives of v1.2.2 and older do not hold them: restoring one leaves the existing files as
they are. If an original is already missing after such a restore, import the same file
again. Archives that contain documents or figures cannot be restored with v1.2.2 or older
(`backup.invalid_manifest`, nothing is changed). Manually entered
prices are always included.

The database uses SQLite write-ahead logging where the drive supports it. While
the app runs, and after a crash, recent data is in `foliosimlab.sqlite-wal` next
to the database. Before copying the data directory by hand, close the app (and
any running `foliosimlab` command) and copy the whole directory. The schema is
unchanged, and older app versions open the database after a clean exit.

From v0.9.0, schema changes must be additive where possible and preserve existing
data and replay. Removal or incompatible changes require a documented deprecation
window of at least one minor release and a tested migration. Downgrading a data
directory is not supported; keep a backup and the corresponding older application.
Documented export formats are stable interfaces: incompatible changes require a
versioned format and the same deprecation window. Internal SQLite tables are not
an export interface.
