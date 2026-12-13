"""HTTP-level semantic comparisons on disposable, statically populated SQLite."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import database
# This helper imports main only after redirecting its startup engine to memory.
import test_discovery_api as bootstrap
import test_persistence as discovery
from compatibility import install_compatibility
from discovery.persistence import persist_discovery_run
from models import DiscoveryRunTool


class CompatibilityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "comparisons.db"
        self.engine = database.configure_sqlite_engine(create_engine(
            "sqlite:///" + path.as_posix(), connect_args={"check_same_thread": False}))
        self.addCleanup(self.engine.dispose)
        database.Base.metadata.create_all(self.engine)
        self.factory = sessionmaker(self.engine)
        overrides = bootstrap.main.app.dependency_overrides
        with_override = patch.dict(overrides, {database.get_db: self.get_db})
        with_override.start()
        self.addCleanup(with_override.stop)
        self.client = TestClient(bootstrap.main.app)
        self.addCleanup(self.client.close)
        if self._testMethodName != "test_missing_storage":
            with self.engine.begin() as conn:
                install_compatibility(conn)

    def get_db(self):
        with self.factory() as session:
            yield session

    def snapshot(self, spec, version="1", *, tool="lookup", server="catalog", source="a"):
        helpers = discovery.DiscoveryPersistenceTests
        schema = {"type": "object", "required": ["item"], "additionalProperties": False,
                  "properties": {"item": spec}}
        profile = helpers.profile(tool, schema=schema)
        data = helpers.result(profile, server_version=version)
        data["server_name"] = server
        with self.factory.begin() as session:
            run = persist_discovery_run(session, data, status="complete",
                                        source="controlled_fixture", source_fingerprint=source * 64,
                                        execution_environment={"name": "synthetic"})
            profile_id = session.scalar(select(DiscoveryRunTool.tool_profile_id)
                                        .where(DiscoveryRunTool.run_id == run.id))
            return run.id, profile_id

    @staticmethod
    def body(old, new):
        return dict(old_run_id=old[0], old_profile_id=old[1],
                    new_run_id=new[0], new_profile_id=new[1])

    def compare(self, old, new):
        response = self.client.post("/compatibility/compare", json=self.body(old, new))
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_missing_storage(self):
        self.assertEqual(self.client.get("/compatibility/history").status_code, 503)

    def test_empty_and_capabilities(self):
        self.assertEqual(self.client.get("/compatibility/history").json()["total"], 0)
        self.assertEqual(self.client.get("/compatibility/tools").json()["items"], [])
        self.assertEqual(self.client.get("/compatibility/history/999").status_code, 404)
        response = self.client.get("/compatibility/capabilities")
        self.assertEqual(response.status_code, 200)
        self.assertIn("3.4", response.text)

    def test_analytic_directions_and_history(self):
        old = self.snapshot({"type": "integer", "minimum": 0})
        new = self.snapshot({"type": "number"}, "2")
        latest = self.snapshot({"type": "integer", "maximum": -1}, "3")
        first = self.compare(old, new)
        self.assertEqual(first["classification"], "expanded")
        self.assertIs(first["old_subset_new"], True)
        self.assertIs(first["new_subset_old"], False)
        self.assertNotEqual(first["old_hash"], first["new_hash"])
        self.assertGreaterEqual(first["duration_ms"], 0)
        second = self.compare(new, latest)
        self.assertEqual(second["classification"], "restricted")
        self.assertEqual(self.compare(old, latest)["classification"], "incomparable")
        for offset, expected in ((1, second), (2, first)):
            page = self.client.get("/compatibility/history", params={"offset": offset, "limit": 1}).json()
            self.assertEqual(page["total"], 3)
            self.assertEqual([item["id"] for item in page["items"]], [expected["id"]])
            detail = self.client.get(f"/compatibility/history/{expected['id']}").json()
            self.assertEqual(detail, expected)
        with self.engine.connect() as conn:
            self.assertEqual(conn.exec_driver_sql("PRAGMA foreign_key_check").all(), [])

    def test_finite_fallback_is_exhaustive(self):
        old = self.snapshot({"type": "integer", "minimum": 0, "maximum": 2, "not": {"const": 1}})
        new = self.snapshot({"enum": [0, 2]}, "2")
        report = self.compare(old, new)
        self.assertEqual(report["classification"], "equivalent")
        self.assertTrue(report["old_subset_new"] and report["new_subset_old"])
        self.assertTrue(report["evidence"])

    def test_unsupported_reference_is_offline_and_unknown(self):
        old = self.snapshot({"type": "string"})
        new = self.snapshot({"$ref": "https://example.invalid/no-fetch"}, "2")
        with patch("socket.getaddrinfo", side_effect=AssertionError("unexpected DNS")) as resolver:
            report = self.compare(old, new)
            resolver.assert_not_called()
        self.assertEqual(report["classification"], "unknown")
        self.assertIsNone(report["old_subset_new"])
        self.assertIsNone(report["new_subset_old"])
        self.assertTrue(report["reason"])

    def test_history_selection_checks_scope_server_and_name(self):
        old = self.snapshot({"type": "integer"})
        new = self.snapshot({"type": "number"}, "2")
        wrong = [self.snapshot({"type": "number"}, "2", **changes)
                 for changes in ({"server": "other"}, {"source": "b"}, {"tool": "elsewhere"})]
        response = self.client.get("/compatibility/tools", params={"run_id": new[0], "profile_id": new[1]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual({(r["run_id"], r["profile_id"]) for r in response.json()["items"]}, {old, new})
        for item in wrong + [old, (old[0], new[1]), (999, 999)]:
            r = self.client.post("/compatibility/compare", json=self.body(old, item))
            self.assertIn(r.status_code, (400, 404, 409, 422), r.text)
        self.assertEqual(self.client.get("/compatibility/history").json()["total"], 0)

    def test_chronology_and_metadata_only(self):
        old = self.snapshot({"type": "string", "description": "Item label"})
        new = self.snapshot({"type": "string", "description": "Catalog item"}, "2")
        reverse = self.client.post("/compatibility/compare", json=self.body(new, old))
        self.assertEqual(reverse.status_code, 422)
        report = self.compare(old, new)
        self.assertEqual(report["classification"], "equivalent")
        self.assertNotEqual(report["old_hash"], report["new_hash"])

    def test_artifact_scope_is_independent_of_same_bytes_and_fixture(self):
        helpers = discovery.DiscoveryPersistenceTests
        _, first, other, assessment, _, other_assessment, sha = helpers._seed(self.factory)
        self.snapshot({"type": "integer"})
        with self.factory.begin() as session:
            for assessment_id in (assessment, other_assessment):
                persist_discovery_run(session, helpers.result(helpers.profile()),
                                      source="artifact_observation", source_fingerprint=sha,
                                      execution_environment={"name": "synthetic"}, status="complete",
                                      assessment_id=assessment_id)
        pairs = []
        for artifact_id in (first, other):
            response = self.client.get("/compatibility/tools", params={"artifact_id": artifact_id})
            self.assertEqual(response.status_code, 200, response.text)
            page = response.json()
            self.assertEqual(page["total"], 1)
            item = page["items"][0]
            self.assertEqual(item["artifact_id"], artifact_id)
            pairs.append((item["run_id"], item["profile_id"]))
        self.assertEqual(self.client.post("/compatibility/compare", json=self.body(*pairs)).status_code, 422)

    def test_tampered_profile_fails_history_retrieval(self):
        old = self.snapshot({"type": "integer"})
        new = self.snapshot({"type": "number"}, "2")
        comparison = self.compare(old, new)
        with self.engine.begin() as connection:
            connection.exec_driver_sql("UPDATE tool_profiles SET input_schema = ? WHERE id = ?",
                                       ('{"type":"object"}', old[1]))
        response = self.client.get(f"/compatibility/history/{comparison['id']}")
        self.assertEqual(response.status_code, 409, response.text)

    def test_stored_schema_size_is_checked(self):
        old = self.snapshot({"type": "integer"})
        new = self.snapshot({"type": "integer", "description": "x"*70000}, "2")
        response = self.client.post("/compatibility/compare", json=self.body(old, new))
        self.assertEqual(response.status_code, 413, response.text)
        self.assertEqual(self.client.get("/compatibility/history").json()["total"], 0)

    def test_invalid_requests_do_not_store_history(self):
        for body in ({}, self.body((1, 2), (3, 4)) | {"schema": {}},
                     self.body((-1, 2), (3, 4)), self.body((2**64, 2), (3, 4))):
            response = self.client.post("/compatibility/compare", json=body)
            self.assertEqual(response.status_code, 422, response.text)
        for params in ({"offset": -1}, {"limit": 0}, {"limit": 101}):
            self.assertEqual(self.client.get("/compatibility/history", params=params).status_code, 422)
        self.assertEqual(self.client.get("/compatibility/history").json()["total"], 0)
