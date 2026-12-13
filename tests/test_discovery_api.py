"""Discovery HTTP routes on an isolated SQLite database."""
import asyncio
import hashlib
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from datetime import datetime
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.orm import sessionmaker

import database

# main creates its imported engine's tables at import time. In a focused run,
# give that import a disposable in-memory engine instead of the repository DB.
if "main" not in sys.modules:
    from sqlalchemy.pool import StaticPool
    _bootstrap_engine = database.configure_sqlite_engine(create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    ))
    database.engine = _bootstrap_engine

import main
import models
from discovery.persistence import persist_discovery_run
from discovery.profiler import generate_fingerprint


class DiscoveryAPITests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.engine = database.configure_sqlite_engine(create_engine(
            f"sqlite:///{(Path(self.tempdir.name) / 'api.sqlite').as_posix()}",
            connect_args={"check_same_thread": False},
        ))

        def enable_wal(connection, _record):
            cursor = connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()

        event.listen(self.engine, "connect", enable_wal)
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

    def _read_page_while_writing(self, path, table, write):
        wrote = False

        def write_after_count(conn, cursor, statement, parameters, context, executemany):
            nonlocal wrote
            query = statement.lower()
            if not wrote and "select count(" in query and f"from {table}" in query:
                wrote = True
                with self.factory.begin() as writer:
                    write(writer)

        event.listen(self.engine, "after_cursor_execute", write_after_count)
        try:
            response = self.client.get(path)
        finally:
            event.remove(self.engine, "after_cursor_execute", write_after_count)
        self.assertTrue(wrote)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["total"], 0)
        self.assertEqual(response.json()["items"], [])
        latest = self.client.get(path).json()
        self.assertEqual(latest["total"], 1)
        self.assertEqual(len(latest["items"]), 1)

    def test_run_page_reads_one_snapshot_during_a_wal_commit(self):
        def write(writer):
            persist_discovery_run(
                writer, self.result(), source="controlled_fixture", source_fingerprint="1" * 64,
                execution_environment={"os": "test"}, status="complete",
            )

        self._read_page_while_writing("/discovery/runs", "discovery_runs", write)

    def test_tool_page_reads_one_snapshot_during_a_wal_commit(self):
        empty = self.post_fixture({**self.result(), "tools": [], "tool_count": 0}).json()
        self.assertEqual(self.post_fixture().status_code, 201)

        def write(writer):
            profile = writer.scalars(select(models.ToolProfile).filter_by(scope_id=empty["scope_id"])).one()
            writer.add(models.DiscoveryRunTool(
                run_id=empty["id"], scope_id=profile.scope_id, tool_profile_id=profile.id, name=profile.name,
            ))
            writer.execute(update(models.DiscoveryRun).filter_by(id=empty["id"]).values(tool_count=1))

        self._read_page_while_writing(f"/discovery/runs/{empty['id']}/tools", "discovery_run_tools", write)

    def test_assessment_page_reads_one_snapshot_during_a_wal_commit(self):
        _, digest, assessment_ids = self._seed_artifact_assessments()
        assessment_id = assessment_ids[0]

        def write(writer):
            persist_discovery_run(
                writer, self.result(), source="artifact_observation", source_fingerprint=digest,
                execution_environment={"os": "test"}, status="complete", assessment_id=assessment_id,
            )

        self._read_page_while_writing(
            f"/assessments/{assessment_id}/discovery-runs", "assessment_discoveries", write,
        )

    def test_missing_provenance_guard_returns_migration_required_for_reads_and_writes(self):
        with self.engine.begin() as connection:
            connection.exec_driver_sql("DROP TRIGGER mcpred_discovery_v1_assessment_link_insert")
        responses = (self.client.get("/discovery/runs"), self.post_fixture())
        for response in responses:
            self.assertEqual(response.status_code, 503, response.text)
            self.assertIn("migration required", response.json()["detail"])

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


    def test_concurrent_fixture_requests_are_rejected_and_slot_is_reusable(self):
        entered = Event()
        release = Event()
        result = self.result()

        async def controlled_discovery():
            if not entered.is_set():
                entered.set()
                while not release.is_set():
                    await asyncio.sleep(0.01)
            return result

        def background_post():
            other = TestClient(main.app)
            try:
                return other.post("/discovery/fixture", json={})
            finally:
                other.close()

        with patch("discovery.client.discover_tools", side_effect=controlled_discovery) as discover:
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(background_post)
                try:
                    self.assertTrue(entered.wait(5), "First discovery did not start")
                    busy = self.client.post("/discovery/fixture", json={})
                    self.assertEqual(busy.status_code, 503, busy.text)
                    self.assertEqual(busy.headers.get("retry-after"), "1")
                    self.assertEqual(discover.call_count, 1)
                finally:
                    release.set()
                first = future.result(timeout=10)
        self.assertEqual(first.status_code, 201, first.text)
        repeated = self.post_fixture(result)
        self.assertEqual(repeated.status_code, 200, repeated.text)
        self.assertEqual(repeated.json()["observation_count"], 2)

    def test_cancelled_discovery_does_not_persist_and_releases_slot(self):
        from discovery import api

        async def swallowed_cancellation():
            asyncio.current_task().cancel()
            try:
                await asyncio.sleep(0)
            except asyncio.CancelledError:
                pass
            return self.result()

        async def invoke():
            request = AsyncMock()
            request.body.return_value = b""
            task = asyncio.create_task(api.discover_fixture(request, None))
            with self.assertRaises(asyncio.CancelledError):
                await task

        with patch.object(api, "_fixture_digest", return_value="a" * 64), \
             patch.object(api.client, "discover_tools", side_effect=swallowed_cancellation), \
             patch.object(api, "_persist_fixture") as persist:
            asyncio.run(invoke())
            persist.assert_not_called()
        self.assertEqual(self.post_fixture().status_code, 201)


    def test_uploaded_artifact_discovery_persists_without_assessment_and_deduplicates(self):
        blob = b"synthetic uploaded Python MCP source"
        digest = hashlib.sha256(blob).hexdigest()
        with self.factory() as session:
            project = models.Project(name="Uploaded discovery", description="test")
            session.add(project)
            session.flush()
            artifact = models.Artifact(
                project_id=project.id, source="MCPRed Sample", version="1.0.0",
                launch_command="python mcpred_sample_server.py", transport="stdio",
                environment_profile="test",
            )
            session.add(artifact)
            session.flush()
            session.add(models.ArtifactContent(
                artifact_id=artifact.id, sha256=digest, size_bytes=len(blob), content=blob,
            ))
            session.commit()
            artifact_id = artifact.id

        result = self.result()
        with patch("discovery.artifact_api.sandbox.inspect_runtime", return_value="sha256:" + "a" * 64), \
             patch("discovery.artifact_api.client.discover_tools", new=AsyncMock(return_value=result)) as discover, \
             patch("discovery.artifact_api.sandbox.cleanup_container"):
            first = self.client.post(f"/discovery/artifacts/{artifact_id}", json={})
            self.assertEqual(first.status_code, 201, first.text)
            second = self.client.post(f"/discovery/artifacts/{artifact_id}", json={})
            self.assertEqual(second.status_code, 200, second.text)

        one, two = first.json(), second.json()
        self.assertEqual(one["scope"]["source"], "artifact_observation")
        self.assertEqual(one["scope"]["artifact_id"], artifact_id)
        self.assertEqual(one["scope"]["artifact_sha256"], digest)
        self.assertEqual(one["observation_count"], 1)
        self.assertTrue(one["created"])
        self.assertFalse(two["created"])
        self.assertEqual(two["id"], one["id"])
        self.assertEqual(two["observation_count"], 2)
        self.assertEqual(discover.call_count, 2)
        history = self.client.get("/discovery/runs", params={"artifact_id": artifact_id})
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(history.json()["total"], 1)
        self.assertEqual(history.json()["items"][0]["scope"]["artifact_id"], artifact_id)
        with self.factory() as session:
            self.assertIsNone(session.scalar(select(models.Assessment.id)))

    def test_uploaded_artifact_discovery_rejects_shell_launch_command(self):
        blob = b"synthetic uploaded Python MCP source"
        digest = hashlib.sha256(blob).hexdigest()
        with self.factory() as session:
            project = models.Project(name="Rejected upload", description="test")
            session.add(project)
            session.flush()
            artifact = models.Artifact(
                project_id=project.id, source="bad", version="1",
                launch_command="python server.py && whoami", transport="stdio",
                environment_profile="test",
            )
            session.add(artifact)
            session.flush()
            session.add(models.ArtifactContent(
                artifact_id=artifact.id, sha256=digest, size_bytes=len(blob), content=blob,
            ))
            session.commit()
            artifact_id = artifact.id
        with patch("discovery.artifact_api.sandbox.inspect_runtime") as inspect_runtime:
            response = self.client.post(f"/discovery/artifacts/{artifact_id}", json={})
        self.assertEqual(response.status_code, 422)
        inspect_runtime.assert_not_called()


if __name__ == "__main__":
    unittest.main()
