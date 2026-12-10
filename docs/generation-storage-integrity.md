# Generation storage integrity — Checkpoint 3E

## Changes

Generation observations, candidate payloads and example associations are append-only through the supported SQLite storage interface. Existing update triggers alone did not protect SQLite `INSERT OR REPLACE`. V2 guards reject a conflicting insert before SQLite can replace the record, including both association uniqueness keys and candidate conflicts with identical bytes. Direct deletion of generation records is rejected. A profile insert that reuses a profile ID with generation history is also rejected. This is an integrity control, not access control.

Candidate reuse now selects the existing unique key first. When it does not exist, persistence inserts a new row. The run flush already acquired SQLite's write reservation; the unique constraint remains a second line of defense. Existing transaction ownership and retry guidance still apply. No hash formats, JSON bytes, tables or columns change.

## Installation

Fresh installations via `install_generation_storage(connection)` receive v2 guards. Existing generation storage requires an explicit upgrade. The API and persistence service refuse legacy, incomplete or unexpected v2 guard definitions; they never install guards automatically. Legacy objects are checked for presence, not a full SQL definition audit. The upgrade checks generation-table foreign keys before installing guards, is transactional, and returns `False` if all correct v2 guards already exist. It refuses partial upgrades instead of guessing how to repair them. It does not authenticate historical content or reconstruct missing data.

Stop application writers and take a SQLite-consistent backup of the selected database before any installation or upgrade (include WAL state via the SQLite backup API; do not simply copy a busy database file). From the backend directory, use the actual selected database path and configured SQLAlchemy engine. The following is an example of the *explicit* upgrade for an already installed generation database:

```python
from sqlalchemy import create_engine
from database import configure_sqlite_engine
from generation.storage_integrity import upgrade_generation_guards

engine = configure_sqlite_engine(create_engine(selected_sqlite_url))
with engine.begin() as connection:
    changed = upgrade_generation_guards(connection)
    print('Guards installed:', changed)
engine.dispose()
```

For a database without generation tables, use the existing 3B explicit installer instead. A partial installation or unexpected guard definition requires manual inspection; do not drop objects simply to silence a migration error. No live database is modified by the source-code patch or regression tests.

## Boundaries

Database administrators, schema-changing writers, writers with foreign keys disabled, and direct SQL fabrication of new records are outside the supported integrity boundary. The guards do not prove that every previously stored observation is authentic, enforce completeness of associations, implement retention/deletion workflows, or prevent privileged tampering. They do not add authorization or process isolation. Any future retention feature needs a deliberate migration/design. Existing synthetic-only, depth-zero persistence restrictions remain unchanged.

## Verification

`python -B -m unittest discover -s tests -p "test_generation_integrity.py" -v` exercises eight cases covering replacement conflicts, deletion, reuse, explicit upgrade, rollback, partial/tampered guard refusal and API/persistence migration behavior. Run the entire repository suite as well. The real database checksum should remain unchanged during tests. No test executes generated inputs.
