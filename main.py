
from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(
    title="MCPRed API",
    version="0.1.0"
)

# Temporary project storage
projects = []


# Project input model
class Project(BaseModel):
    name: str
    description: str


@app.get("/")
def home():
    return {
        "project": "MCPRed",
        "status": "running"
    }


@app.get("/health")
def health_check():
    return {"status": "healthy"}


# Create a new project
@app.post("/projects")
def create_project(project: Project):
    new_project = {
        "id": len(projects) + 1,
        "name": project.name,
        "description": project.description
    }

    projects.append(new_project)

    return new_project


# Retrieve all projects
@app.get("/projects")
def get_projects():
    return projects
