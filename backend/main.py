from fastapi import FastAPI, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from database import Base, engine, get_db
import models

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
