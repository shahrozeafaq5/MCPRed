from fastapi import FastAPI, Depends, HTTPException
from pydantic import BaseModel,Field
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from database import Base, engine, get_db
from discovery.api import router as discovery_router
from discovery.artifact_api import router as artifact_discovery_router
from compatibility import router as compatibility_router
from generation.api import router as generation_router
import models
import hashlib
from fastapi import UploadFile, File, Form
Base.metadata.create_all(bind=engine)
from typing import Literal
app = FastAPI(
    title="MCPRed API",
    version="0.1.0"
)
app.include_router(discovery_router)
app.include_router(artifact_discovery_router)
app.include_router(generation_router)
app.include_router(compatibility_router)


def get_write_db(db: Session = Depends(get_db)) -> Session:
    if not db.in_transaction():
        db.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
    return db


projects = []


class ProjectCreate(BaseModel):
    name: str
    description: str

class ArtifactCreate(BaseModel):
    source: str
    version: str
    launch_command: str
    transport: str = "stdio"
    environment_profile: str = "default"
class AssessmentConfigCreate(BaseModel):
    per_tool_budget: int = Field(default=100, ge=10, le=10000)
    saturation_threshold: int = Field(default=20, ge=1, le=1000)
    confirmation_count: int = Field(default=3, ge=1, le=10)

    mutation_profile: Literal[
        "conservative", "balanced", "aggressive"
    ] = "balanced"

    worker_limit: int = Field(default=2, ge=1, le=8)

@app.get("/")
def home():
    return {
        "project": "MCPRed",
        "status": "running"
    }


@app.get("/health")
def health_check():
    return {"status": "healthy"}


@app.post("/projects")
def create_project(
    project: ProjectCreate,
    db: Session = Depends(get_write_db)
):
    new_project = models.Project(
        name=project.name,
        description=project.description
    )

    db.add(new_project)
    db.commit()
    db.refresh(new_project)

    return {
        "id": new_project.id,
        "name": new_project.name,
        "description": new_project.description
    }


@app.get("/projects")
def get_projects(db: Session = Depends(get_db)):
    projects = db.query(models.Project).all()
    return projects


@app.get("/projects/{project_id}")
def get_project(
    project_id: int,
    db: Session = Depends(get_db)
):
    project = db.get(models.Project, project_id)

    if project is None:
        raise HTTPException(
            status_code=404,
            detail="Project not found"
        )

    return project


@app.put("/projects/{project_id}")
def update_project(
    project_id: int,
    updated_project: ProjectCreate,
    db: Session = Depends(get_write_db)
):
    project = db.get(models.Project, project_id)

    if project is None:
        raise HTTPException(
            status_code=404,
            detail="Project not found"
        )

    project.name = updated_project.name
    project.description = updated_project.description

    db.commit()
    db.refresh(project)

    return project



@app.delete("/projects/{project_id}")
def delete_project(
    project_id: int,
    db: Session = Depends(get_write_db)
):
    project = db.get(models.Project, project_id)

    if project is None:
        raise HTTPException(
            status_code=404,
            detail="Project not found"
        )

    try:
        db.delete(project)
        db.commit()

    except IntegrityError:
        db.rollback()

        raise HTTPException(
            status_code=409,
            detail="Cannot delete a project containing artifacts"
    )

    return {
        "message": "Project deleted successfully",
        "id": project_id
    }



@app.post("/projects/{project_id}/artifacts", status_code=201)
def register_artifact(
    project_id: int,
    artifact: ArtifactCreate,
    db: Session = Depends(get_write_db)
):
    project = db.get(models.Project, project_id)

    if project is None:
        raise HTTPException(
            status_code=404,
            detail="Project not found"
        )

    new_artifact = models.Artifact(
        project_id=project_id,
        **artifact.model_dump()
    )

    db.add(new_artifact)
    db.commit()
    db.refresh(new_artifact)

    return new_artifact


@app.get("/projects/{project_id}/artifacts")
def get_artifacts(
    project_id: int,
    db: Session = Depends(get_db)
):
    project = db.get(models.Project, project_id)

    if project is None:
        raise HTTPException(
            status_code=404,
            detail="Project not found"
        )

    artifacts = db.query(models.Artifact).filter(
        models.Artifact.project_id == project_id
    ).all()

    return artifacts



@app.post("/artifacts/{artifact_id}/content", status_code=201)
def upload_artifact(
    artifact_id: int,
    file: UploadFile = File(...),
    previous_artifact_id: int | None = Form(None),
    db: Session = Depends(get_write_db)
):
    artifact = db.get(models.Artifact, artifact_id)

    if artifact is None:
        raise HTTPException(404, "Artifact not found")

    existing = db.get(models.ArtifactContent, artifact_id)

    if existing is not None:
        raise HTTPException(409, "Artifact content already registered")

    # Validate the optional previous version
    if previous_artifact_id is not None:
        previous = db.get(models.Artifact, previous_artifact_id)

        if (
            previous is None
            or previous.project_id != artifact.project_id
            or previous_artifact_id == artifact_id
            or db.get(
                models.ArtifactContent, previous_artifact_id
            ) is None
        ):
            raise HTTPException(400, "Invalid previous artifact")

    # Read up to 10 MiB
    max_size = 10 * 1024 * 1024
    content = file.file.read(max_size + 1)

    if len(content) > max_size:
        raise HTTPException(413, "Artifact exceeds size limit")

    if not content:
        raise HTTPException(400, "Artifact file is empty")

    # Generate SHA-256 fingerprint
    digest = hashlib.sha256(content).hexdigest()

    artifact_content = models.ArtifactContent(
        artifact_id=artifact_id,
        sha256=digest,
        size_bytes=len(content),
        content=content,
        previous_artifact_id=previous_artifact_id
    )

    db.add(artifact_content)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Artifact registration conflict")

    return {
        "artifact_id": artifact_id,
        "version": artifact.version,
        "sha256": digest,
        "size_bytes": len(content),
        "previous_artifact_id": previous_artifact_id
    }
@app.get("/artifacts/{artifact_id}/content")
def get_artifact_content(
    artifact_id: int,
    db: Session = Depends(get_db)
):
    content = db.get(models.ArtifactContent, artifact_id)

    if content is None:
        raise HTTPException(404, "Artifact content not found")

    return {
        "artifact_id": content.artifact_id,
        "sha256": content.sha256,
        "size_bytes": content.size_bytes,
        "previous_artifact_id": content.previous_artifact_id
    }

@app.post("/artifacts/{artifact_id}/assessment-configs", status_code=201)
def create_assessment_config(
    artifact_id: int,
    config: AssessmentConfigCreate,
    db: Session = Depends(get_write_db)
):
    content = db.get(models.ArtifactContent, artifact_id)

    if content is None:
        raise HTTPException(
            404, "Artifact content not registered"
        )

    if config.saturation_threshold > config.per_tool_budget:
        raise HTTPException(
            400, "Saturation threshold cannot exceed tool budget"
        )

    if config.confirmation_count >= config.per_tool_budget:
        raise HTTPException(
            400, "Confirmation count must be below tool budget"
        )

    new_config = models.AssessmentConfig(
        artifact_id=artifact_id,
        **config.model_dump()
    )

    db.add(new_config)
    db.commit()
    db.refresh(new_config)

    return new_config


@app.get("/artifacts/{artifact_id}/assessment-configs")
def get_assessment_configs(
    artifact_id: int,
    db: Session = Depends(get_db)
):
    content = db.get(models.ArtifactContent, artifact_id)

    if content is None:
        raise HTTPException(
            404, "Artifact content not registered"
        )

    return db.query(models.AssessmentConfig).filter(
        models.AssessmentConfig.artifact_id == artifact_id
    ).all()

@app.post(
    "/assessment-configs/{config_id}/assessments",
    status_code=201
)
def create_assessment(
    config_id: int,
    db: Session = Depends(get_write_db)
):
    config = db.get(models.AssessmentConfig, config_id)

    if config is None:
        raise HTTPException(
            404, "Assessment configuration not found"
        )

    artifact = db.get(
        models.Artifact, config.artifact_id
    )

    content = db.get(
        models.ArtifactContent, config.artifact_id
    )

    if artifact is None or content is None:
        raise HTTPException(
            409, "Artifact is not ready for assessment"
        )

    assessment = models.Assessment(
        config_id=config_id,

        artifact_snapshot={
            "artifact_id": artifact.id,
            "project_id": artifact.project_id,
            "source": artifact.source,
            "version": artifact.version,
            "sha256": content.sha256,
            "launch_command": artifact.launch_command,
            "transport": artifact.transport,
            "environment_profile": artifact.environment_profile,
            "previous_artifact_id": content.previous_artifact_id
        },

        config_snapshot={
            "per_tool_budget": config.per_tool_budget,
            "saturation_threshold": config.saturation_threshold,
            "confirmation_count": config.confirmation_count,
            "mutation_profile": config.mutation_profile,
            "worker_limit": config.worker_limit
        }
    )

    db.add(assessment)
    db.commit()
    db.refresh(assessment)

    return assessment
@app.get("/artifacts/{artifact_id}/assessments")
def get_assessments(
    artifact_id: int,
    db: Session = Depends(get_db)
):
    artifact = db.get(models.Artifact, artifact_id)

    if artifact is None:
        raise HTTPException(404, "Artifact not found")

    return db.query(models.Assessment).join(
        models.AssessmentConfig,
        models.Assessment.config_id ==
        models.AssessmentConfig.id
    ).filter(
        models.AssessmentConfig.artifact_id == artifact_id
    ).order_by(
        models.Assessment.id.desc()
    ).all()
@app.get("/assessments/{assessment_id}")
def get_assessment(
    assessment_id: int,
    db: Session = Depends(get_db)
):
    assessment = db.get(
        models.Assessment, assessment_id
    )

    if assessment is None:
        raise HTTPException(404, "Assessment not found")

    return assessment
