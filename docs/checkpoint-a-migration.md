# Checkpoint A: explicit discovery integrity upgrade

This checkpoint changes SQLite transaction configuration and adds database-level
provenance guards. It does not rewrite discovery payloads, hashes, observation
counts, assessment snapshots, or configuration snapshots.

## New databases and external sessions

New databases receive the guards when the complete discovery schema is first
created. Configure every SQLite engine with
`database.configure_sqlite_engine(engine)` **before opening connections**. This
enables foreign keys and real outer transactions, including before savepoints.
The production engine is configured in `backend/database.py`.

Custom integrations must configure their own engines. Discovery persistence
rejects unsafe, unconfigured engines rather than relying on SQLite's legacy
savepoint behavior. Keep commits and rollbacks under caller control. A caller
that already holds a read transaction may encounter SQLite busy/snapshot errors
when writing; roll back and retry the entire transaction.

## Existing databases

Normal application startup does not silently install missing guards into an
existing discovery schema. Discovery operations fail closed with an explicit
migration-required error until the upgrade has been approved and applied.
Module 1 endpoints retain their existing interfaces.

The following is an **explicit maintenance procedure**, not an automatic startup
step. Stop the application and other writers first. Run from `E:\MCPRed`, using
the project's virtual environment. Confirm the database path before running it.
The backup must not already exist.

```python
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, "backend")
from sqlalchemy import create_engine
from database import configure_sqlite_engine
from models import install_discovery_integrity, require_discovery_integrity

database_path = Path("backend/mcpred.db").resolve()
backup_path = database_path.with_name("mcpred.before-checkpoint-a.db")
if not database_path.is_file() or backup_path.exists():
    raise RuntimeError("Check the database path and choose an unused backup path")

with sqlite3.connect(database_path.as_uri() + "?mode=ro", uri=True) as source:
    with sqlite3.connect(str(backup_path)) as backup:
        source.backup(backup)

engine = create_engine("sqlite:///" + database_path.as_posix())
configure_sqlite_engine(engine)
try:
    with engine.begin() as connection:
        # Validate existing provenance before installing any guards. Invalid
        # records stop the upgrade; they are never deleted or repaired here.
        install_discovery_integrity(connection)
        require_discovery_integrity(connection)
        violations = connection.exec_driver_sql("PRAGMA foreign_key_check").all()
        if violations:
            raise RuntimeError("Foreign-key violations require investigation")
        if connection.exec_driver_sql("PRAGMA integrity_check").scalar_one() != "ok":
            raise RuntimeError("SQLite integrity check failed")
finally:
    engine.dispose()
```

The guard installation and validation occur within one real database transaction.
Any exception rolls back installation. Retain the backup and investigate invalid
links, mismatched artifact fingerprints, or unsupported schemas before retrying.
Do not reset the database or discard records as a shortcut.

This procedure targets the deduplicated discovery layout. Databases using the
earlier per-observation layout require a separately reviewed structural migration
before guard installation. `Base.metadata.create_all()` is not such a migration.

## Fingerprint compatibility

Checkpoint A does not change fingerprint algorithms or versions. Existing v1 and
v2 records remain unchanged. Cross-version content deduplication still requires
an explicit, separately approved rehash-and-association migration; installing
provenance guards does not perform it.
