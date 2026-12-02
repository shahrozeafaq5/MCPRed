
from sqlalchemy import Column, Integer, String, ForeignKey, LargeBinary
from database import Base


class Project(Base):
    __tablename__ = "projects"

    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    description = Column(String, nullable=False)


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