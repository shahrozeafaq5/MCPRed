"""Explicit, additive SQLite schema for offline example observations."""
from sqlalchemy import (
    CheckConstraint, Column, DDL, ForeignKey, ForeignKeyConstraint, Integer,
    LargeBinary, String, UniqueConstraint, event, inspect,
)
from sqlalchemy.orm import DeclarativeBase

from models import DiscoveryRunTool, ToolProfile, require_discovery_integrity
from .storage_integrity import upgrade_generation_guards


class GenerationBase(DeclarativeBase):
    """Separate metadata keeps Module 1 startup from installing these tables."""


class GenerationRun(GenerationBase):
    __tablename__ = "generation_runs"
    id = Column(Integer, primary_key=True)
    discovery_run_id = Column(Integer, nullable=False)
    profile_id = Column(Integer, nullable=False, index=True)
    manifest_digest = Column(String(64), nullable=False)
    created_at = Column(String, nullable=False)
    report = Column(LargeBinary, nullable=False)
    events = Column(LargeBinary, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["discovery_run_id", "profile_id"],
            [DiscoveryRunTool.run_id, DiscoveryRunTool.tool_profile_id],
        ),
        UniqueConstraint("id", "profile_id", "manifest_digest"),
        CheckConstraint("length(report) <= 16384 AND json_valid(CAST(report AS TEXT))"),
        CheckConstraint("length(events) <= 2097152 AND json_valid(CAST(events AS TEXT))"),
    )


class StoredCandidate(GenerationBase):
    __tablename__ = "generated_candidates"
    id = Column(Integer, primary_key=True)
    profile_id = Column(Integer, ForeignKey(ToolProfile.id), nullable=False)
    manifest_digest = Column(String(64), nullable=False)
    candidate_hash = Column(String(64), nullable=False)
    arguments = Column(LargeBinary, nullable=False)
    __table_args__ = (
        UniqueConstraint("profile_id", "manifest_digest", "candidate_hash"),
        UniqueConstraint("id", "profile_id", "manifest_digest"),
        CheckConstraint("typeof(arguments) = 'blob' AND length(arguments) <= 65536 "
                        "AND json_valid(CAST(arguments AS TEXT)) "
                        "AND json_type(CAST(arguments AS TEXT)) = 'object'"),
    )


class GenerationExample(GenerationBase):
    __tablename__ = "generation_examples"
    run_id = Column(Integer, primary_key=True)
    position = Column(Integer, primary_key=True)
    candidate_id = Column(Integer, nullable=False, index=True)
    profile_id = Column(Integer, nullable=False)
    manifest_digest = Column(String(64), nullable=False)
    bindings = Column(LargeBinary, nullable=False)
    __table_args__ = (
        UniqueConstraint("run_id", "candidate_id"),
        CheckConstraint("position BETWEEN 0 AND 127"),
        CheckConstraint("length(bindings) <= 65536 AND json_valid(CAST(bindings AS TEXT))"),
        ForeignKeyConstraint(["run_id", "profile_id", "manifest_digest"],
                             [GenerationRun.id, GenerationRun.profile_id, GenerationRun.manifest_digest]),
        ForeignKeyConstraint(["candidate_id", "profile_id", "manifest_digest"],
                             [StoredCandidate.id, StoredCandidate.profile_id, StoredCandidate.manifest_digest]),
    )


for table in GenerationBase.metadata.tables.values():
    event.listen(table, "after_create", DDL(
        f"CREATE TRIGGER immutable_{table.name} BEFORE UPDATE ON {table.name} "
        "BEGIN SELECT RAISE(ABORT, 'immutable generation record'); END"
    ))


# SQLite REPLACE is an insert, so an UPDATE trigger alone cannot protect a
# candidate whose primary key and foreign-key references would remain valid.
event.listen(StoredCandidate.__table__, "after_create", DDL(
    "CREATE TRIGGER generation_guard_candidate_insert BEFORE INSERT ON generated_candidates "
    "WHEN EXISTS (SELECT 1 FROM generated_candidates c WHERE c.id = NEW.id) "
    "OR EXISTS (SELECT 1 FROM generated_candidates c WHERE c.profile_id = NEW.profile_id "
    "AND c.manifest_digest = NEW.manifest_digest AND c.candidate_hash = NEW.candidate_hash "
    "AND c.arguments IS NOT NEW.arguments) "
    "BEGIN SELECT RAISE(ABORT, 'immutable candidate identity'); END"
))


# The referenced profile carries the schema and scope; never allow it to drift
# underneath an already recorded observation (including an empty result).
event.listen(GenerationRun.__table__, "after_create", DDL(
    "CREATE TRIGGER generation_guard_profile BEFORE UPDATE ON tool_profiles "
    "WHEN EXISTS (SELECT 1 FROM generation_runs WHERE profile_id = OLD.id) "
    "BEGIN SELECT RAISE(ABORT, 'profile has generation history'); END"
))


def install_generation_storage(connection):
    """Explicit installation on a discovery database, inside a caller transaction."""
    require_discovery_integrity(connection)
    existing = set(inspect(connection).get_table_names()) & set(GenerationBase.metadata.tables)
    if existing:
        raise ValueError("Generation tables already present; inspect schema before installation")
    GenerationBase.metadata.create_all(connection)
    upgrade_generation_guards(connection)
