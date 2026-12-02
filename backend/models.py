
from sqlalchemy import Column, Integer, String, ForeignKey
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
