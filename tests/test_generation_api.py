"""Read-only generation routes with real persistence and disposable SQLite."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, inspect, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

import database
import models
import test_discovery_api as discovery_api_tests
import test_persistence as discovery_tests
from discovery.persistence import persist_discovery_run
from generation import Limits, Manifest, generate
from generation import api
from generation.persistence import generation_context, persist_generation
from generation.storage_models import (GenerationRun, StoredCandidate, GenerationExample,
                                       install_generation_storage)


class GenerationReadAPITests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.engine = database.configure_sqlite_engine(create_engine(
            'sqlite:///' + (Path(folder.name) / 'generation_api.sqlite').as_posix(),
            connect_args={'check_same_thread': False}))
        self.addCleanup(self.engine.dispose)

        def wal(connection, _):
            cursor = connection.cursor()
            try:
                cursor.execute('PRAGMA journal_mode=WAL')
            finally:
                cursor.close()

        event.listen(self.engine, 'connect', wal)
        database.Base.metadata.create_all(self.engine)
        with self.engine.begin() as connection:
            install_generation_storage(connection)
        self.factory = sessionmaker(self.engine, expire_on_commit=False)
        self.app = discovery_api_tests.main.app
        previous = self.app.dependency_overrides.copy()
        self.addCleanup(self._restore_overrides, previous)
        self.app.dependency_overrides[database.get_db] = self.get_db
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        with self.factory.begin() as db:
            helpers = discovery_tests.DiscoveryPersistenceTests
            profile = helpers.profile(schema={
                'type': 'object', 'properties': {'n': {'enum': [1, 2]}},
                'required': ['n'], 'additionalProperties': False})
            first = persist_discovery_run(db, helpers.result(profile), status='complete',
                source='controlled_fixture', source_fingerprint='a'*64,
                execution_environment={'id': 'synthetic'})
            other = persist_discovery_run(db, helpers.result(profile), status='complete',
                source='controlled_fixture', source_fingerprint='b'*64,
                execution_environment={'id': 'other synthetic'})
            self.discovery_id, self.other_discovery_id = first.id, other.id
            self.profile_id = db.scalar(select(models.DiscoveryRunTool.tool_profile_id)
                                        .where(models.DiscoveryRunTool.run_id == first.id))
            ctx = generation_context(db, self.discovery_id, self.profile_id)
            limits, manifest = Limits(max_candidates=2), Manifest()
            result = generate(ctx, manifest, limits)
            self.assertTrue(result.candidates)
            runs = [persist_generation(db, self.discovery_id, self.profile_id, result,
                        manifest=manifest, limits=limits, synthetic_only=True) for _ in range(2)]
            self.ids = [r.id for r in runs]
            self.report, self.events = result.report, list(result.events)
            self.expected = [c.arguments for c in result.candidates]
            self.manifest_digest = manifest.fingerprint

    def _restore_overrides(self, previous):
        self.app.dependency_overrides.clear()
        self.app.dependency_overrides.update(previous)

    def get_db(self):
        with self.factory() as db:
            yield db

    def get(self, path, **kwargs):
        response = self.client.get(path, **kwargs)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers.get('cache-control'), 'no-store')
        return response.json()

    def counts(self):
        with self.factory() as db:
            return tuple(db.scalar(select(func.count()).select_from(table))
                         for table in (GenerationRun, StoredCandidate, GenerationExample))

    def test_run_list_order_and_pagination(self):
        page = self.get('/generation/runs', params={'limit': 1})
        self.assertEqual((page['total'], page['limit'], page['offset']), (2, 1, 0))
        self.assertEqual(page['items'][0]['id'], self.ids[1])
        self.assertNotIn('report', page['items'][0])
        self.assertNotIn('events', page['items'][0])
        self.assertEqual(self.get('/generation/runs?limit=1&offset=1')['items'][0]['id'], self.ids[0])
        self.assertEqual(self.get('/generation/runs?offset=2')['items'], [])

    def test_detail_examples_and_candidate_reuse(self):
        before = self.counts()
        with patch('generation.persistence.generate', side_effect=AssertionError('GET cannot generate')):
            detail = self.get(f'/generation/runs/{self.ids[0]}')
            self.assertEqual(detail['report'], self.report)
            self.assertEqual(detail['events'], self.events)
            page = self.get(f'/generation/runs/{self.ids[0]}/examples')
            other = self.get(f'/generation/runs/{self.ids[1]}/examples')
            self.assertEqual(page['total'], len(self.expected))
            self.assertEqual([x['candidate']['arguments'] for x in page['items']], self.expected)
            self.assertEqual(page['items'], other['items'])
            self.assertEqual([x['position'] for x in page['items']], list(range(len(self.expected))))
            first = page['items'][0]['candidate']
            self.assertEqual(self.get(f"/generation/candidates/{first['id']}"), first)
            self.assertEqual(self.get(f'/generation/runs/{self.ids[0]}/examples?limit=1&offset=1')['items'],
                             page['items'][1:2])
        self.assertEqual(self.counts(), before)

    def test_discovery_history_filter(self):
        page = self.get(f'/discovery/runs/{self.discovery_id}/generation-runs')
        self.assertEqual([r['id'] for r in page['items']], self.ids[::-1])
        self.assertEqual(self.get(f'/discovery/runs/{self.other_discovery_id}/generation-runs')['total'], 0)

    def test_invalid_identifiers_and_pagination(self):
        for path in ('/generation/runs/0', '/generation/runs/-1', '/generation/runs/9223372036854775808',
                     '/generation/runs?limit=101', '/generation/runs?offset=-1', '/generation/runs?offset=10001',
                     f'/generation/runs/{self.ids[0]}/examples?limit=17'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 422)
        for path in ('/generation/runs/999999', '/generation/runs/999999/examples',
                     '/generation/candidates/999999', '/discovery/runs/999999/generation-runs'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)

    def test_missing_storage_does_not_install_it(self):
        with self.engine.begin() as connection:
            connection.exec_driver_sql('DROP TABLE generation_examples')
        response = self.client.get('/generation/runs')
        self.assertEqual(response.status_code, 503)
        self.assertIn('migration required', response.json()['detail'])
        with self.engine.connect() as connection:
            self.assertNotIn('generation_examples', inspect(connection).get_table_names())

    def test_missing_guard_requires_migration(self):
        with self.engine.begin() as connection:
            connection.exec_driver_sql('DROP TRIGGER immutable_generation_runs')
        self.assertEqual(self.client.get('/generation/runs').status_code, 503)

    def test_storage_error_is_sanitized(self):
        with patch.object(api, '_require_storage', side_effect=OperationalError(
                'private SQL', {}, Exception('database is locked'))):
            response = self.client.get('/generation/runs')
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers.get('retry-after'), '1')
        self.assertNotIn('private SQL', response.text)
        self.assertEqual(self.get('/generation/runs')['total'], 2)

    def test_wrong_shape_stored_json_is_sanitized(self):
        with self.factory.begin() as db:
            row = GenerationRun(discovery_run_id=self.discovery_id, profile_id=self.profile_id,
                    manifest_digest=self.manifest_digest, created_at='2026-01-01T00:00:00+00:00',
                    report=b'[]', events=b'[]')
            db.add(row)
            db.flush()
            run_id = row.id
        response = self.client.get(f'/generation/runs/{run_id}')
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json(), {'detail': 'Generation storage read failed'})

    def test_count_and_items_share_snapshot(self):
        wrote = False
        def after_count(conn, cursor, statement, params, context, executemany):
            nonlocal wrote
            if not wrote and 'select count(' in statement.lower() and 'from generation_runs' in statement.lower():
                wrote = True
                with self.factory.begin() as writer:
                    original = writer.get(GenerationRun, self.ids[0])
                    writer.add(GenerationRun(discovery_run_id=original.discovery_run_id,
                        profile_id=original.profile_id, manifest_digest=original.manifest_digest,
                        created_at=original.created_at, report=original.report, events=original.events))
        event.listen(self.engine, 'after_cursor_execute', after_count)
        try:
            page = self.get('/generation/runs')
        finally:
            event.remove(self.engine, 'after_cursor_execute', after_count)
        self.assertTrue(wrote)
        self.assertEqual((page['total'], len(page['items'])), (2, 2))
        self.assertEqual(self.get('/generation/runs')['total'], 3)

    def test_decoder_rejects_ambiguous_or_invalid_json(self):
        for data in (b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":1e999}', b'{"x":"\\ud800"}',
                     b'{"x":', b'[]', b'\xff', b'{' + b' '*65536 + b'}'):
            with self.subTest(data=data[:40]), self.assertRaises(api._MalformedStorage):
                api._decode(data, dict, 65536)
        self.assertEqual(api._decode(b'{"n":1.0}', dict, 65536), {'n': 1.0})


    def test_uploaded_artifact_profile_can_generate_offline_examples(self):
        import hashlib
        from discovery.persistence import persist_discovery_run

        blob = b"registered synthetic MCP server source"
        digest = hashlib.sha256(blob).hexdigest()
        schema = {
            "type": "object",
            "properties": {"value": {"type": "integer", "minimum": 1, "maximum": 3}},
            "required": ["value"],
            "additionalProperties": False,
        }
        helpers = discovery_tests.DiscoveryPersistenceTests
        profile = helpers.profile("uploaded_tool", schema=schema)
        result = helpers.result(profile)

        with self.factory.begin() as db:
            project = models.Project(name="Uploaded generation", description="test")
            db.add(project)
            db.flush()
            artifact = models.Artifact(
                project_id=project.id, source="uploaded", version="1.0",
                launch_command="python server.py", transport="stdio", environment_profile="test",
            )
            db.add(artifact)
            db.flush()
            db.add(models.ArtifactContent(
                artifact_id=artifact.id, sha256=digest, size_bytes=len(blob), content=blob,
            ))
            db.flush()
            run = persist_discovery_run(
                db, result, source="artifact_observation", source_fingerprint=digest,
                execution_environment={"runtime": "test", "sandbox": "restricted"},
                status="complete", artifact_id=artifact.id,
            )
            profile_id = db.scalar(select(models.DiscoveryRunTool.tool_profile_id)
                                   .where(models.DiscoveryRunTool.run_id == run.id))
            run_id = run.id

        availability = self.client.get(f"/generation/seeds/{run_id}/{profile_id}")
        self.assertEqual(availability.status_code, 200, availability.text)
        self.assertTrue(availability.json()["eligible"], availability.json())
        response = self.client.post(f"/generation/seeds/{run_id}/{profile_id}", json={})
        self.assertEqual(response.status_code, 201, response.text)
        generated = response.json()
        self.assertGreater(generated["example_count"], 0)
        examples = self.get(f"/generation/runs/{generated['id']}/examples")
        self.assertGreater(examples["total"], 0)


if __name__ == '__main__':
    unittest.main()
