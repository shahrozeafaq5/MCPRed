"""API integration checks. Run: venv/Scripts/python -m unittest discover -s tests -v"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy import URL, create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
import database

# Replace the engine BEFORE importing main: startup must never touch the real DB.
engine = database.configure_sqlite_engine(create_engine(
    "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
))
database.engine = engine
import main
import models
from fastapi.testclient import TestClient

Session = sessionmaker(bind=engine)


def test_db():
    with Session() as session:
        yield session


class APIIntegrationTests(unittest.TestCase):
    def setUp(self):
        database.Base.metadata.drop_all(engine)
        database.Base.metadata.create_all(engine)
        main.app.dependency_overrides[database.get_db] = test_db
        self.client = TestClient(main.app)

    def tearDown(self):
        self.client.close()
        main.app.dependency_overrides.clear()

    def request(self, method, path, status=200, **kwargs):
        response = self.client.request(method, path, **kwargs)
        self.assertEqual(response.status_code, status, (method, path, response.text))
        return response.json()

    def test_concurrent_artifact_registration_acquires_write_intent_before_lookup(self):
        with tempfile.TemporaryDirectory() as directory:
            test_engine = database.configure_sqlite_engine(create_engine(
                URL.create("sqlite", database=str(Path(directory) / "registrations.sqlite")),
                connect_args={"check_same_thread": False},
            ))
            try:
                database.Base.metadata.create_all(test_engine)
                factory = sessionmaker(bind=test_engine, expire_on_commit=False)
                with factory.begin() as session:
                    project = models.Project(name="Concurrent registrations", description="Testing")
                    session.add(project)
                    session.flush()
                    project_id = project.id

                statements = []

                @event.listens_for(test_engine, "before_cursor_execute")
                def capture_transaction(connection, cursor, statement, parameters, context, executemany):
                    if statement.startswith("BEGIN") or "FROM projects" in statement:
                        statements.append((connection, statement))

                waiting = threading.Barrier(2)

                def concurrent_db():
                    with factory() as session:
                        waiting.wait(timeout=5)
                        yield session

                def register(version):
                    with TestClient(main.app, raise_server_exceptions=False) as client:
                        return client.post(f"/projects/{project_id}/artifacts", json={
                            "source": "test", "version": str(version), "launch_command": "unused",
                        })

                main.app.dependency_overrides[database.get_db] = concurrent_db
                with ThreadPoolExecutor(max_workers=2) as pool:
                    responses = list(pool.map(register, (1, 2)))
                self.assertEqual([response.status_code for response in responses], [201, 201])
                self.assertEqual({response.json()["version"] for response in responses}, {"1", "2"})
                lookups = [conn for conn, sql in statements if "FROM projects" in sql]
                self.assertEqual(len(lookups), 2)
                for conn in lookups:
                    self.assertEqual(next(sql for captured, sql in statements if captured is conn), "BEGIN IMMEDIATE")
            finally:
                main.app.dependency_overrides[database.get_db] = test_db
                test_engine.dispose()

    def project(self):
        return self.request("POST", "/projects", json={"name": "Test", "description": "API check"})["id"]

    def artifact(self, project_id=None):
        if project_id is None:
            project_id = self.project()
        return self.request("POST", f"/projects/{project_id}/artifacts", 201, json={
            "source": "local", "version": "1", "launch_command": "python server.py"
        })["id"]

    def upload(self, artifact_id, data=b"print('test')", status=201, previous=None):
        return self.request("POST", f"/artifacts/{artifact_id}/content", status,
                            files={"file": ("server.py", data, "text/plain")},
                            data={} if previous is None else {"previous_artifact_id": str(previous)})

    def configured(self):
        artifact_id = self.artifact()
        self.upload(artifact_id)
        config = self.request("POST", f"/artifacts/{artifact_id}/assessment-configs", 201, json={})
        return artifact_id, config

    def test_health_docs_and_route_inventory(self):
        self.assertEqual(self.request("GET", "/")["status"], "running")
        self.assertEqual(self.request("GET", "/health"), {"status": "healthy"})
        schema = self.request("GET", "/openapi.json")
        operations = sum(len(set(v) & {"get", "post", "put", "delete", "patch"}) for v in schema["paths"].values())
        self.assertEqual(operations, 29)
        self.assertEqual(set(schema["paths"]["/generation/seeds/{run_id}/{profile_id}"]), {"get", "post"})
        self.assertEqual(self.client.get("/docs").status_code, 200)
        self.assertEqual(self.client.get("/redoc").status_code, 200)

    def test_project_crud_and_delete_protection(self):
        self.assertEqual(self.request("GET", "/projects"), [])
        pid = self.project()
        self.assertEqual(self.request("GET", f"/projects/{pid}")["name"], "Test")
        updated = self.request("PUT", f"/projects/{pid}", json={"name": "Changed", "description": "Updated"})
        self.assertEqual(updated["name"], "Changed")
        self.assertEqual(len(self.request("GET", "/projects")), 1)
        self.request("DELETE", f"/projects/{pid}")
        self.request("GET", f"/projects/{pid}", 404)
        pid = self.project()
        self.artifact(pid)
        self.request("DELETE", f"/projects/{pid}", 409)
        self.request("GET", f"/projects/{pid}")

    def test_missing_records(self):
        for method, path, kwargs in [
            ("GET", "/projects/999", {}),
            ("PUT", "/projects/999", {"json": {"name": "x", "description": "x"}}),
            ("DELETE", "/projects/999", {}),
            ("GET", "/projects/999/artifacts", {}),
            ("POST", "/projects/999/artifacts", {"json": {"source": "x", "version": "1", "launch_command": "x"}}),
            ("GET", "/artifacts/999/content", {}),
            ("GET", "/artifacts/999/assessment-configs", {}),
            ("POST", "/artifacts/999/assessment-configs", {"json": {}}),
            ("GET", "/artifacts/999/assessments", {}),
            ("POST", "/assessment-configs/999/assessments", {}),
            ("GET", "/assessments/999", {}),
        ]:
            with self.subTest(method=method, path=path):
                self.request(method, path, 404, **kwargs)
        self.upload(999, status=404)

    def test_artifact_defaults_listing_hash_and_duplicate(self):
        pid = self.project()
        self.assertEqual(self.request("GET", f"/projects/{pid}/artifacts"), [])
        aid = self.artifact(pid)
        artifact = self.request("GET", f"/projects/{pid}/artifacts")[0]
        self.assertEqual(artifact["transport"], "stdio")
        self.assertEqual(artifact["environment_profile"], "default")
        self.request("GET", f"/artifacts/{aid}/content", 404)
        self.assertEqual(self.request("GET", f"/artifacts/{aid}/assessments"), [])
        data = b"sample artifact bytes"
        uploaded = self.upload(aid, data)
        self.assertEqual(uploaded["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(uploaded["size_bytes"], len(data))
        metadata = self.request("GET", f"/artifacts/{aid}/content")
        self.assertEqual(metadata["sha256"], uploaded["sha256"])
        self.assertNotIn("content", metadata)
        self.upload(aid, status=409)

    def test_upload_limits_and_lineage(self):
        pid = self.project()
        first = self.artifact(pid)
        second = self.artifact(pid)
        other = self.artifact()
        self.upload(first, b"", 400)
        self.upload(first, b"x" * (10 * 1024 * 1024 + 1), 413)
        for previous in [999, first, second]:
            with self.subTest(previous=previous):
                self.upload(first, status=400, previous=previous)
        self.upload(other)
        self.upload(first, status=400, previous=other)
        self.upload(first, b"x" * (10 * 1024 * 1024))
        self.assertEqual(self.upload(second, previous=first)["previous_artifact_id"], first)

    def test_config_defaults_and_validation(self):
        aid = self.artifact()
        self.request("POST", f"/artifacts/{aid}/assessment-configs", 404, json={})
        self.upload(aid)
        path = f"/artifacts/{aid}/assessment-configs"
        self.assertEqual(self.request("GET", path), [])
        defaults = self.request("POST", path, 201, json={})
        for field, expected in {"per_tool_budget": 100, "saturation_threshold": 20,
                                "confirmation_count": 3, "mutation_profile": "balanced", "worker_limit": 2}.items():
            self.assertEqual(defaults[field], expected)
        for field, values in {"per_tool_budget": [9, 10001], "saturation_threshold": [0, 1001],
                              "confirmation_count": [0, 11], "worker_limit": [0, 9],
                              "mutation_profile": ["invalid"]}.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    self.request("POST", path, 422, json={field: value})
        self.request("POST", path, 400, json={"per_tool_budget": 10, "saturation_threshold": 11})
        self.request("POST", path, 400, json={"per_tool_budget": 10, "saturation_threshold": 10, "confirmation_count": 10})
        self.request("POST", path, 201, json={"per_tool_budget": 10, "saturation_threshold": 10, "confirmation_count": 9, "worker_limit": 1, "mutation_profile": "conservative"})
        self.request("POST", path, 201, json={"per_tool_budget": 10000, "saturation_threshold": 1000, "confirmation_count": 10, "worker_limit": 8, "mutation_profile": "aggressive"})
        self.assertEqual(len(self.request("GET", path)), 3)

    def test_assessment_snapshots_ordering_and_isolation(self):
        aid, config = self.configured()
        path = f'/assessment-configs/{config["id"]}/assessments'
        first = self.request("POST", path, 201)
        second = self.request("POST", path, 201)
        self.assertEqual(first["artifact_snapshot"]["artifact_id"], aid)
        self.assertEqual(first["config_snapshot"]["per_tool_budget"], 100)
        self.assertTrue(first["created_at"].endswith("+00:00"))
        with Session() as session:
            session.get(models.Artifact, aid).version = "2"
            session.get(models.AssessmentConfig, config["id"]).worker_limit = 4
            session.commit()
        self.assertEqual(self.request("GET", f'/assessments/{first["id"]}'), first)
        history = self.request("GET", f"/artifacts/{aid}/assessments")
        self.assertEqual([a["id"] for a in history], [second["id"], first["id"]])
        other = self.artifact()
        self.assertEqual(self.request("GET", f"/artifacts/{other}/assessments"), [])

    def test_request_validation(self):
        pid = self.project()
        aid = self.artifact(pid)
        for method, path, kwargs in [
            ("POST", "/projects", {"json": {}}),
            ("PUT", f"/projects/{pid}", {"json": {"name": "x"}}),
            ("POST", f"/projects/{pid}/artifacts", {"json": {}}),
            ("POST", f"/artifacts/{aid}/content", {}),
            ("GET", "/projects/not-an-int", {}),
            ("GET", "/assessments/not-an-int", {}),
            ("POST", f"/artifacts/{aid}/assessment-configs", {"json": {"worker_limit": "abc"}}),
        ]:
            with self.subTest(method=method, path=path):
                self.request(method, path, 422, **kwargs)


if __name__ == "__main__":
    unittest.main(verbosity=2)
