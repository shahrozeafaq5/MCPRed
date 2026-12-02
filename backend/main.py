from fastapi import FastAPI, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from database import Base, engine, get_db
import models
import hashlib
from fastapi import UploadFile, File, Form
Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="MCPRed API",
    version="0.1.0"
)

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
    db: Session = Depends(get_db)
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
    db: Session = Depends(get_db)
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
    db: Session = Depends(get_db)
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
    db: Session = Depends(get_db)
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
    db: Session = Depends(get_db)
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