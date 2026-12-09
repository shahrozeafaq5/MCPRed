from sqlalchemy import (
    Column,
    Integer,
    String,
    ForeignKey,
    ForeignKeyConstraint,
    LargeBinary,
    JSON,
    CheckConstraint,
    UniqueConstraint,
    event,
)

from datetime import datetime, timezone
from database import Base, require_configured_sqlite


# Project Management
class Project(Base):
    __tablename__ = "projects"

    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    description = Column(String, nullable=False)


# Artifact Registration
class Artifact(Base):
    __tablename__ = "artifacts"

    id = Column(Integer, primary_key=True)

    project_id = Column(
        Integer,
        ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=False
    )

    source = Column(String, nullable=False)
    version = Column(String, nullable=False)
    launch_command = Column(String, nullable=False)
    transport = Column(String, nullable=False)
    environment_profile = Column(String, nullable=False)


# Artifact Content, Hashing and Version Lineage
class ArtifactContent(Base):
    __tablename__ = "artifact_contents"

    artifact_id = Column(
        Integer,
        ForeignKey("artifacts.id", ondelete="RESTRICT"),
        primary_key=True
    )

    sha256 = Column(String(64), nullable=False)
    size_bytes = Column(Integer, nullable=False)
    content = Column(LargeBinary, nullable=False)

    previous_artifact_id = Column(
        Integer,
        ForeignKey("artifact_contents.artifact_id"),
        nullable=True
    )


# Assessment Configuration
class AssessmentConfig(Base):
    __tablename__ = "assessment_configs"

    id = Column(Integer, primary_key=True)

    artifact_id = Column(
        Integer,
        ForeignKey(
            "artifact_contents.artifact_id",
            ondelete="RESTRICT"
        ),
        nullable=False
    )

    per_tool_budget = Column(
        Integer, nullable=False, default=100
    )

    saturation_threshold = Column(
        Integer, nullable=False, default=20
    )

    confirmation_count = Column(
        Integer, nullable=False, default=3
    )

    mutation_profile = Column(
        String, nullable=False, default="balanced"
    )

    worker_limit = Column(
        Integer, nullable=False, default=2
    )


# Immutable Assessment History
class Assessment(Base):
    __tablename__ = "assessments"

    id = Column(Integer, primary_key=True)

    config_id = Column(
        Integer,
        ForeignKey(
            "assessment_configs.id",
            ondelete="RESTRICT"
        ),
        nullable=False
    )

    artifact_snapshot = Column(
        JSON,
        nullable=False
    )

    config_snapshot = Column(
        JSON,
        nullable=False
    )

    created_at = Column(
        String,
        nullable=False,
        default=lambda: datetime.now(timezone.utc).isoformat()
    )


class DiscoveryScope(Base):
    __tablename__ = "discovery_scopes"
    __table_args__ = (
        UniqueConstraint("scope_key", name="uq_discovery_scopes_scope_key"),
        CheckConstraint(
            "source IN ('controlled_fixture', 'artifact_observation')",
            name="ck_discovery_scopes_source",
        ),
        CheckConstraint(
            "(source = 'controlled_fixture' AND artifact_id IS NULL "
            "AND artifact_sha256 IS NULL) OR "
            "(source = 'artifact_observation' AND artifact_id IS NOT NULL "
            "AND artifact_sha256 IS NOT NULL AND source_fingerprint = artifact_sha256)",
            name="ck_discovery_scopes_provenance",
        ),
    )

    id = Column(Integer, primary_key=True)
    artifact_id = Column(
        Integer,
        ForeignKey("artifact_contents.artifact_id", ondelete="RESTRICT"),
        index=True,
    )
    artifact_sha256 = Column(String(64))
    source = Column(String, nullable=False)
    source_fingerprint = Column(String(64), nullable=False)
    execution_environment = Column(JSON(none_as_null=True), nullable=False)
    environment_hash = Column(String(64), nullable=False)
    scope_key = Column(String(64), nullable=False)


class DiscoveryRun(Base):
    __tablename__ = "discovery_runs"
    __table_args__ = (
        UniqueConstraint("scope_id", "discovery_hash", name="uq_discovery_runs_scope_hash"),
        UniqueConstraint("scope_id", "id", name="uq_discovery_runs_scope_id"),
        CheckConstraint(
            "status IN ('complete', 'partial')", name="ck_discovery_runs_status"
        ),
        CheckConstraint("tool_count >= 0", name="ck_discovery_runs_tool_count"),
        CheckConstraint("observation_count >= 1", name="ck_discovery_runs_observation_count"),
    )

    id = Column(Integer, primary_key=True)
    scope_id = Column(
        Integer, ForeignKey("discovery_scopes.id", ondelete="RESTRICT"), nullable=False
    )
    discovery_hash = Column(String(64), nullable=False)
    status = Column(String, nullable=False)
    limitations = Column(JSON(none_as_null=True), nullable=False)
    server_name = Column(String, nullable=False)
    server_version = Column(String, nullable=False)
    protocol_version = Column(String, nullable=False)
    tool_count = Column(Integer, nullable=False)
    first_seen_at = Column(String, nullable=False)
    last_seen_at = Column(String, nullable=False)
    observation_count = Column(Integer, nullable=False)


class ToolProfile(Base):
    __tablename__ = "tool_profiles"
    __table_args__ = (
        UniqueConstraint("scope_id", "profile_hash", name="uq_tool_profiles_scope_hash"),
        UniqueConstraint("scope_id", "id", "name", name="uq_tool_profiles_scope_id_name"),
    )

    id = Column(Integer, primary_key=True)
    scope_id = Column(
        Integer, ForeignKey("discovery_scopes.id", ondelete="RESTRICT"), nullable=False
    )
    profile_hash = Column(String(64), nullable=False)
    name = Column(String, nullable=False)
    description = Column(String)
    input_schema = Column(JSON(none_as_null=True), nullable=False)
    output_schema = Column(JSON(none_as_null=True))
    annotations = Column(JSON(none_as_null=True))
    schema_hash = Column(String(64), nullable=False)
    metadata_hash = Column(String(64), nullable=False)
    parameter_semantics = Column(JSON(none_as_null=True), nullable=False)
    unsupported_schema_reasons = Column(JSON(none_as_null=True), nullable=False)
    tool_metadata = Column("metadata", JSON(none_as_null=True), nullable=False)


class DiscoveryRunTool(Base):
    __tablename__ = "discovery_run_tools"
    __table_args__ = (
        UniqueConstraint("run_id", "name", name="uq_discovery_run_tools_run_name"),
        ForeignKeyConstraint(
            ["scope_id", "run_id"],
            ["discovery_runs.scope_id", "discovery_runs.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["scope_id", "tool_profile_id", "name"],
            ["tool_profiles.scope_id", "tool_profiles.id", "tool_profiles.name"],
            ondelete="RESTRICT",
        ),
    )

    run_id = Column(Integer, primary_key=True)
    tool_profile_id = Column(Integer, primary_key=True, index=True)
    scope_id = Column(Integer, nullable=False)
    name = Column(String, nullable=False)


class AssessmentDiscovery(Base):
    __tablename__ = "assessment_discoveries"

    assessment_id = Column(
        Integer, ForeignKey("assessments.id", ondelete="RESTRICT"), primary_key=True
    )
    run_id = Column(
        Integer, ForeignKey("discovery_runs.id", ondelete="RESTRICT"),
        primary_key=True, index=True,
    )


class DiscoveryIntegrityError(RuntimeError):
    """Discovery provenance guards are missing or existing rows violate them."""


def _registered_digest(scope):
    return f"""EXISTS (
        SELECT 1 FROM artifact_contents AS registered
        WHERE registered.artifact_id = {scope}.artifact_id
          AND registered.sha256 = {scope}.artifact_sha256
          AND registered.sha256 = {scope}.source_fingerprint
    )"""


def _matching_assessment_link(link):
    return f"""EXISTS (
        SELECT 1
        FROM assessments AS assessment
        JOIN assessment_configs AS config ON config.id = assessment.config_id
        JOIN discovery_runs AS run ON run.id = {link}.run_id
        JOIN discovery_scopes AS scope ON scope.id = run.scope_id
        WHERE assessment.id = {link}.assessment_id
          AND scope.source = 'artifact_observation'
          AND scope.artifact_id = config.artifact_id
          AND {_registered_digest('scope')}
          AND CASE WHEN json_valid(assessment.artifact_snapshot) THEN
              json_type(assessment.artifact_snapshot, '$.artifact_id') = 'integer'
              AND json_extract(assessment.artifact_snapshot, '$.artifact_id') = scope.artifact_id
              AND json_type(assessment.artifact_snapshot, '$.sha256') = 'text'
              AND json_extract(assessment.artifact_snapshot, '$.sha256') = scope.artifact_sha256
              AND (SELECT count(*) FROM json_each(assessment.artifact_snapshot) WHERE key = 'artifact_id') = 1
              AND (SELECT count(*) FROM json_each(assessment.artifact_snapshot) WHERE key = 'sha256') = 1
          ELSE 0 END
    )"""


_DISCOVERY_TRIGGER_PREFIX = "mcpred_discovery_v1_"


def _discovery_trigger(name, event_sql, condition, message):
    trigger_name = _DISCOVERY_TRIGGER_PREFIX + name
    return trigger_name, f"""CREATE TRIGGER IF NOT EXISTS {trigger_name}
        {event_sql} WHEN {condition}
        BEGIN SELECT RAISE(ABORT, '{message}'); END"""


def _linked_assessment_guard(name, event_sql, condition):
    return _discovery_trigger(
        name, event_sql,
        f"""EXISTS (
            SELECT 1 FROM assessment_discoveries AS link
            WHERE ({condition}) AND NOT {_matching_assessment_link('link')}
        )""",
        "Update would invalidate an assessment discovery link",
    )


_DISCOVERY_TRIGGERS = dict([
    _discovery_trigger(
        f"scope_{operation.lower()}", f"BEFORE {operation} ON discovery_scopes",
        f"NEW.source = 'artifact_observation' AND NOT {_registered_digest('NEW')}",
        "Discovery scope must match the registered artifact digest",
    ) for operation in ("INSERT", "UPDATE")
] + [
    _discovery_trigger(
        f"assessment_link_{operation.lower()}", f"BEFORE {operation} ON assessment_discoveries",
        f"NOT {_matching_assessment_link('NEW')}",
        "Assessment discovery link must match its registered artifact provenance",
    ) for operation in ("INSERT", "UPDATE")
] + [
    _discovery_trigger(
        "scope_identity_update", "BEFORE UPDATE ON discovery_scopes",
        "OLD.source IS NOT NEW.source OR OLD.artifact_id IS NOT NEW.artifact_id "
        "OR OLD.artifact_sha256 IS NOT NEW.artifact_sha256 "
        "OR OLD.source_fingerprint IS NOT NEW.source_fingerprint "
        "OR OLD.environment_hash IS NOT NEW.environment_hash "
        "OR OLD.execution_environment IS NOT NEW.execution_environment "
        "OR OLD.scope_key IS NOT NEW.scope_key",
        "Discovery scope identity is immutable",
    ),
    _discovery_trigger(
        "artifact_digest_update", "AFTER UPDATE OF sha256 ON artifact_contents",
        "EXISTS (SELECT 1 FROM discovery_scopes AS scope "
        "WHERE scope.artifact_id = NEW.artifact_id AND scope.artifact_sha256 IS NOT NEW.sha256)",
        "Artifact digest is referenced by a discovery scope",
    ),
    _linked_assessment_guard(
        "assessment_update", "AFTER UPDATE OF config_id, artifact_snapshot ON assessments",
        "link.assessment_id = NEW.id",
    ),
    _linked_assessment_guard(
        "assessment_config_update", "AFTER UPDATE OF artifact_id ON assessment_configs",
        "link.assessment_id IN (SELECT id FROM assessments WHERE config_id = NEW.id)",
    ),
    _linked_assessment_guard(
        "run_scope_update", "AFTER UPDATE OF scope_id ON discovery_runs",
        "link.run_id = NEW.id",
    ),
])


def require_discovery_integrity(connection):
    """Fail closed when the database still needs the discovery guard migration."""
    require_configured_sqlite(connection)
    existing = set(connection.exec_driver_sql(
        "SELECT name FROM main.sqlite_master WHERE type = 'trigger' AND name LIKE ?",
        (_DISCOVERY_TRIGGER_PREFIX + "%",),
    ).scalars())
    if _DISCOVERY_TRIGGERS.keys() - existing:
        raise DiscoveryIntegrityError("Discovery storage migration required. See docs/checkpoint-a-migration.md.")


def _create_discovery_guards(connection):
    for statement in _DISCOVERY_TRIGGERS.values():
        connection.exec_driver_sql(statement)


def install_discovery_integrity(connection):
    """Validate persisted provenance and install guards within the caller's transaction."""
    require_configured_sqlite(connection)
    if not connection.in_transaction() or not connection.connection.driver_connection.in_transaction:
        raise ValueError("Install discovery integrity guards inside an active SQLite transaction")
    invalid_scope = connection.exec_driver_sql(f"""
        SELECT scope.id FROM discovery_scopes AS scope
        WHERE scope.source = 'artifact_observation' AND NOT {_registered_digest('scope')}
        LIMIT 1
    """).scalar()
    if invalid_scope is not None:
        raise DiscoveryIntegrityError(f"Discovery scope {invalid_scope} disagrees with its registered artifact digest")
    invalid_link = connection.exec_driver_sql(f"""
        SELECT link.assessment_id, link.run_id FROM assessment_discoveries AS link
        WHERE NOT {_matching_assessment_link('link')}
        LIMIT 1
    """).one_or_none()
    if invalid_link is not None:
        assessment_id, run_id = invalid_link
        raise DiscoveryIntegrityError(f"Assessment {assessment_id} has invalid provenance for discovery run {run_id}")
    _create_discovery_guards(connection)


@event.listens_for(Base.metadata, "after_create")
def _create_guards_for_new_discovery_tables(metadata, connection, *, tables, **kwargs):
    discovery_tables = {
        DiscoveryScope.__table__, DiscoveryRun.__table__, ToolProfile.__table__,
        DiscoveryRunTool.__table__, AssessmentDiscovery.__table__,
    }
    if connection.dialect.name == "sqlite" and discovery_tables.issubset(tables):
        _create_discovery_guards(connection)
