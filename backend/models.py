from sqlalchemy import (
    Column,
    Integer,
    String,
    ForeignKey,
    LargeBinary,
    JSON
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
