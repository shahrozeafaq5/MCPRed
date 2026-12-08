"""Discovery HTTP routes on an isolated SQLite database."""
import asyncio
import hashlib
from datetime import datetime
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.orm import sessionmaker

import database

# main creates its imported engine's tables at import time. In a focused run,
# give that import a disposable in-memory engine instead of the repository DB.
if "main" not in sys.modules:
    from sqlalchemy.pool import StaticPool
    _bootstrap_engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    database.engine = _bootstrap_engine

import main
import models
from discovery.persistence import persist_discovery_run
from discovery.profiler import generate_fingerprint


class DiscoveryAPITests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.engine = create_engine(
            f"sqlite:///{(Path(self.tempdir.name) / 'api.sqlite').as_posix()}",
            connect_args={"check_same_thread": False},
        )

        def enable_fk(connection, _record):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        event.listen(self.engine, "connect", enable_fk)
        database.Base.metadata.create_all(self.engine)
        self.factory = sessionmaker(bind=self.engine, expire_on_commit=False)
        main.app.dependency_overrides[database.get_db] = self.get_db
        self.client = TestClient(main.app)

    def tearDown(self):
        self.client.close()
        main.app.dependency_overrides.clear()
        database.Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        self.tempdir.cleanup()

    def get_db(self):
        session = self.factory()
        try:
            yield session
        finally:
            session.close()

    @staticmethod
    def profile(name="lookup", *, version=1, annotation=True):
        schema = {"type": "object", "properties": {"term": {"type": "string", "minLength": version}},
                  "required": ["term"]}
        metadata = {
            "name": name,
            "description": "Search by term",
            "inputSchema": schema,
            "outputSchema": {"type": "object"},
            "annotations": {"readOnlyHint": annotation},
        }
        from discovery.semantics import extract_parameter_semantics
        semantics = extract_parameter_semantics(schema)
        return {
            "name": name, "description": metadata["description"],
            "input_schema": schema, "output_schema": metadata["outputSchema"],
            "annotations": metadata["annotations"],
            "schema_hash": generate_fingerprint(schema),
            "metadata_hash": generate_fingerprint(metadata),
            "parameter_semantics": semantics,
            "unsupported_schema_reasons": semantics["limitations"],
            "metadata": metadata,
        }

    def result(self, version=1, *, server_version="1.0", status="complete", limitations=None):
        tool = self.profile(version=version)
        result = {
            "server_name": "fixture-server",
            "server_version": server_version,
            "protocol_version": "2025-03-26",
            "tool_count": 1,
            "tools": [tool],
            "status": status,
        }
        if limitations is not None:
            result["limitations"] = limitations
        return result

    def post_fixture(self, result=None):
        with patch("discovery.client.discover_tools", new=AsyncMock(return_value=result or self.result())):
            return self.client.post("/discovery/fixture", json={})

    def test_fixture_post_is_repeatable_and_returns_flattened_scope_dto(self):
        created = self.post_fixture()
        repeated = self.post_fixture()
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(repeated.status_code, 200, repeated.text)
        first, second = created.json(), repeated.json()
        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(second["observation_count"], 2)
        self.assertEqual(second["first_seen_at"], first["first_seen_at"])
        self.assertGreater(datetime.fromisoformat(second["last_seen_at"]),
                           datetime.fromisoformat(first["last_seen_at"]))
        self.assertEqual(first["scope"]["source"], "controlled_fixture")
        self.assertIsNone(first["scope"]["artifact_id"])
        self.assertIsNone(first["scope"]["artifact_sha256"])
        for field in ("scope_id", "discovery_hash", "status", "tool_count", "first_seen_at", "last_seen_at"):
            self.assertIn(field, first)
        self.assertEqual(first["scope"]["execution_environment"], second["scope"]["execution_environment"])

    def test_partial_client_result_is_persisted_as_explicit_partial(self):
        limitations = [{"code": "page_limit"}]
        response = self.post_fixture(self.result(status="partial", limitations=limitations))
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["status"], "partial")
        self.assertEqual(response.json()["limitations"], limitations)

    def test_real_repository_fixture_can_be_posted_twice(self):
        first = self.client.post("/discovery/fixture", json={})
        second = self.client.post("/discovery/fixture", json={})
        self.assertIn(first.status_code, (200, 201), first.text)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(first.json()["id"], second.json()["id"])
        self.assertGreaterEqual(second.json()["observation_count"], 2)

    def test_run_tool_lists_return_profile_payload_and_pagination(self):
        self.post_fixture(self.result(server_version="1.0"))
        self.post_fixture(self.result(server_version="2.0"))
        listed = self.client.get("/discovery/runs", params={"limit": 1, "offset": 0})
        self.assertEqual(listed.status_code, 200, listed.text)
        page = listed.json()
        self.assertEqual((page["total"], page["limit"], page["offset"]), (2, 1, 0))
        self.assertEqual(len(page["items"]), 1)
        run_id = page["items"][0]["id"]
        older_page = self.client.get("/discovery/runs", params={"limit": 1, "offset": 1}).json()
        self.assertEqual(older_page["total"], 2)
        older_run_id = older_page["items"][0]["id"]
        self.assertNotEqual(run_id, older_run_id)
        single = self.client.get(f"/discovery/runs/{run_id}")
        self.assertEqual(single.status_code, 200)
        self.assertIn("scope", single.json())
        tools = self.client.get(f"/discovery/runs/{run_id}/tools", params={"limit": 1})
        self.assertEqual(tools.status_code, 200, tools.text)
        tool_page = tools.json()
        self.assertEqual((tool_page["total"], tool_page["limit"], tool_page["offset"]), (1, 1, 0))
        tool = tool_page["items"][0]
        self.assertEqual(tool["name"], "lookup")
        self.assertIn("input_schema", tool)
        self.assertIn("metadata", tool)
        self.assertNotIn("content", tool)
        self.assertNotIn("launch_command", tool)
        older_tool = self.client.get(f"/discovery/runs/{older_run_id}/tools").json()["items"][0]
        self.assertEqual(tool["id"], older_tool["id"])

    def _seed_artifact_assessments(self):
        blob = b"registered artifact"
        digest = hashlib.sha256(blob).hexdigest()
        with self.factory() as session:
            project = models.Project(name="API", description="fixture")
            session.add(project)
            session.flush()
            artifact = models.Artifact(
                project_id=project.id, source="test", version="1",
                launch_command="python server.py", transport="stdio", environment_profile="test",
            )
            session.add(artifact)
            session.flush()
            session.add(models.ArtifactContent(artifact_id=artifact.id, sha256=digest,
                                                size_bytes=len(blob), content=blob))
            config = models.AssessmentConfig(artifact_id=artifact.id)
            session.add(config)
            session.flush()
            assessment_ids = []
            for _ in range(2):
                assessment = models.Assessment(
                    config_id=config.id,
                    artifact_snapshot={"artifact_id": artifact.id, "sha256": digest},
                    config_snapshot={"worker_limit": 1},
                )
                session.add(assessment)
                session.flush()
                assessment_ids.append(assessment.id)
            session.commit()
            return artifact.id, digest, assessment_ids

    def test_assessment_route_contains_only_linked_artifact_runs(self):
        artifact_id, digest, assessment_ids = self._seed_artifact_assessments()
        with self.factory() as session:
            run = persist_discovery_run(
                session, self.result(), source="artifact_observation", source_fingerprint=digest,
                execution_environment={"os": "test"}, status="complete", assessment_id=assessment_ids[0],
            )
            linked = persist_discovery_run(
                session, self.result(), source="artifact_observation", source_fingerprint=digest,
                execution_environment={"os": "test"}, status="complete", assessment_id=assessment_ids[1],
            )
            self.assertEqual(run.id, linked.id)
            session.commit()
        self.post_fixture()
        for assessment_id in assessment_ids:
            response = self.client.get(f"/assessments/{assessment_id}/discovery-runs")
            self.assertEqual(response.status_code, 200, response.text)
            page = response.json()
            self.assertEqual(page["total"], 1)
            self.assertEqual(page["items"][0]["id"], run.id)
            self.assertEqual(page["items"][0]["scope"]["artifact_id"], artifact_id)

    def test_missing_ids_pagination_and_fixture_body_validation(self):
        self.assertEqual(self.client.get("/discovery/runs/999").status_code, 404)
        self.assertEqual(self.client.get("/discovery/runs/999/tools").status_code, 404)
        self.assertEqual(self.client.get("/assessments/999/discovery-runs").status_code, 404)
        for params in ({"limit": 0}, {"limit": 101}, {"offset": -1}, {"offset": 10001}):
            with self.subTest(params=params):
                self.assertEqual(self.client.get("/discovery/runs", params=params).status_code, 422)
        for body in ({"launch_command": "python malicious.py"}, {"assessment_id": 1}, {"artifact_id": 1}):
            with self.subTest(body=body):
                self.assertEqual(self.client.post("/discovery/fixture", json=body).status_code, 422)

    def test_upstream_protocol_and_timeout_errors_are_sanitized(self):
        from discovery.client import DiscoveryProtocolError, DiscoveryTimeoutError
        for error, expected in ((DiscoveryProtocolError("private server detail"), 502),
                                (DiscoveryTimeoutError("private timeout detail"), 504)):
            with patch("discovery.client.discover_tools", new=AsyncMock(side_effect=error)):
                response = self.client.post("/discovery/fixture", json={})
            self.assertEqual(response.status_code, expected)
            self.assertNotIn("private", response.text)

    def test_database_lock_maps_to_retryable_503(self):
        from sqlalchemy.exc import OperationalError
        # Invoke discovery normally, then fail at the write boundary with the
        # same SQLite busy/locked exception a competing writer can raise.
        with patch("discovery.client.discover_tools", new=AsyncMock(return_value=self.result())), \
             patch("discovery.api.persist_discovery_run", side_effect=OperationalError(
                 "BEGIN IMMEDIATE", {}, Exception("database is locked")
             )):
            response = self.client.post("/discovery/fixture", json={})
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.headers.get("retry-after"), "1")
        with self.factory() as session:
            self.assertEqual(session.query(models.DiscoveryRun).count(), 0)
            self.assertEqual(session.query(models.DiscoveryScope).count(), 0)

    def test_commit_failure_rolls_back_the_flushed_snapshot(self):
        def fail_commit(_session):
            if not _session.in_nested_transaction():
                raise SQLAlchemyError("injected commit failure")

        event.listen(Session, "before_commit", fail_commit)
        try:
            with patch("discovery.client.discover_tools", new=AsyncMock(return_value=self.result())):
                response = self.client.post("/discovery/fixture", json={})
        finally:
            event.remove(Session, "before_commit", fail_commit)
        self.assertEqual(response.status_code, 500, response.text)
        self.assertNotIn("injected", response.text)
        with self.factory() as session:
            self.assertEqual(session.query(models.DiscoveryScope).count(), 0)
            self.assertEqual(session.query(models.DiscoveryRun).count(), 0)
            self.assertEqual(session.query(models.ToolProfile).count(), 0)


if __name__ == "__main__":
    unittest.main()
