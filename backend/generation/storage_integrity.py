"""Explicit generation storage guard installation and verification (SQLite)."""
from database import require_configured_sqlite
from models import require_discovery_integrity


class GenerationStorageError(RuntimeError):
    """Generation storage is absent, incomplete, or has unexpected guards."""


_TABLES = ("generation_runs", "generated_candidates", "generation_examples")
_LEGACY = {("table", table, table) for table in _TABLES} | {
    ("trigger", "immutable_" + table, table) for table in _TABLES
} | {
    ("trigger", "generation_guard_candidate_insert", "generated_candidates"),
    ("trigger", "generation_guard_profile", "tool_profiles"),
}


def _insert_guard(name, table, condition):
    return (table, f"CREATE TRIGGER {name} BEFORE INSERT ON {table} "
            f"WHEN {condition} BEGIN SELECT RAISE(ABORT, 'immutable generation identity'); END")


_GUARDS = {
    "generation_v2_run_insert": _insert_guard(
        "generation_v2_run_insert", "generation_runs",
        "EXISTS (SELECT 1 FROM generation_runs WHERE id = NEW.id)"),
    "generation_v2_example_insert": _insert_guard(
        "generation_v2_example_insert", "generation_examples",
        "EXISTS (SELECT 1 FROM generation_examples WHERE run_id = NEW.run_id "
        "AND (position = NEW.position OR candidate_id = NEW.candidate_id))"),
    "generation_v2_candidate_insert": _insert_guard(
        "generation_v2_candidate_insert", "generated_candidates",
        "EXISTS (SELECT 1 FROM generated_candidates WHERE id = NEW.id OR "
        "(profile_id = NEW.profile_id AND manifest_digest = NEW.manifest_digest "
        "AND candidate_hash = NEW.candidate_hash))"),
    "generation_v2_profile_insert": _insert_guard(
        "generation_v2_profile_insert", "tool_profiles",
        "EXISTS (SELECT 1 FROM generation_runs WHERE profile_id = NEW.id)"),
}
for _table in _TABLES:
    _name = "generation_v2_no_delete_" + _table
    _GUARDS[_name] = (_table, f"CREATE TRIGGER {_name} BEFORE DELETE ON {_table} "
                      "BEGIN SELECT RAISE(ABORT, 'immutable generation record'); END")


def _inventory(connection):
    require_configured_sqlite(connection)
    require_discovery_integrity(connection)
    if not connection.in_transaction() or connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() != 1:
        raise GenerationStorageError("Configured transaction and foreign keys required")
    names = sorted({name for _, name, _ in _LEGACY} | set(_GUARDS))
    placeholders = ",".join("?" for _ in names)
    rows = connection.exec_driver_sql(
        "SELECT type, name, tbl_name, sql FROM main.sqlite_master WHERE name IN (" + placeholders + ")",
        tuple(names)).all()
    if not _LEGACY.issubset({(kind, name, table) for kind, name, table, _ in rows}):
        raise GenerationStorageError("Generation storage installation required")
    found = {name: (kind, table, sql) for kind, name, table, sql in rows if name in _GUARDS}
    for name, (kind, table, sql) in found.items():
        expected_table, expected_sql = _GUARDS[name]
        if kind != "trigger" or table != expected_table or sql != expected_sql:
            raise GenerationStorageError("Unexpected generation guard definition")
    return found


def require_generation_storage(connection):
    """Check required objects in the caller's current transaction; never install."""
    if set(_inventory(connection)) != set(_GUARDS):
        raise GenerationStorageError("Generation storage guard upgrade required")


def upgrade_generation_guards(connection):
    """Explicit v1-to-v2 upgrade. Caller owns commit/rollback; refuses partial guards."""
    found = _inventory(connection)
    if found and set(found) != set(_GUARDS):
        raise GenerationStorageError("Partial generation guard upgrade; inspect database")
    if found:
        return False
    for table in _TABLES:
        if connection.exec_driver_sql(f"PRAGMA foreign_key_check({table})").first() is not None:
            raise GenerationStorageError("Generation foreign key violations; inspect database")
    # Nested savepoint prevents partial installation even if caller catches an error.
    with connection.begin_nested():
        for _, sql in _GUARDS.values():
            connection.exec_driver_sql(sql)
        require_generation_storage(connection)
    return True
