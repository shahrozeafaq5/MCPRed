from sqlalchemy import (
    Column,
    Integer,
    String,
    ForeignKey,
    ForeignKeyConstraint,
    LargeBinary,
    JSON,
    CheckConstraint,
    UniqueConstraint
)

from datetime import datetime, timezone
from database import Base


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
