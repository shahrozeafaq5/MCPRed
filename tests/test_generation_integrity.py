"""Regression tests for append-only generation storage and explicit guard upgrades."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
import database
import models
import test_persistence as discovery_tests
from discovery.persistence import persist_discovery_run
from generation import Limits, Manifest, generate
from generation.api import router
from generation.persistence import generation_context, persist_generation
from generation.storage_models import install_generation_storage
from generation.storage_integrity import (
    _GUARDS, GenerationStorageError, require_generation_storage, upgrade_generation_guards,
)


class GenerationIntegrityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.engine = database.configure_sqlite_engine(create_engine(
            'sqlite:///' + (Path(folder.name) / 'integrity.sqlite').as_posix(),
            connect_args={'check_same_thread': False}))
        self.addCleanup(self.engine.dispose)
        database.Base.metadata.create_all(self.engine)
        with self.engine.begin() as conn:
            install_generation_storage(conn)
        self.factory = sessionmaker(self.engine, expire_on_commit=False)
        with self.factory.begin() as db:
            helpers = discovery_tests.DiscoveryPersistenceTests
            p = helpers.profile(schema={'type': 'object', 'properties': {'n': {'enum': [1, 2]}},
                                       'required': ['n'], 'additionalProperties': False})
            d = persist_discovery_run(db, helpers.result(p), status='complete',
                source='controlled_fixture', source_fingerprint='a'*64,
                execution_environment={'id': 'synthetic'})
            self.did = d.id
            self.pid = db.scalar(select(models.DiscoveryRunTool.tool_profile_id)
                                 .where(models.DiscoveryRunTool.run_id == self.did))
            self.context = generation_context(db, self.did, self.pid)
            self.limits, self.manifest = Limits(max_candidates=2), Manifest()
            self.result = generate(self.context, self.manifest, self.limits)
            self.assertEqual(len(self.result.candidates), 2)
            self.rid = self.persist(db).id

    def persist(self, db):
        return persist_generation(db, self.did, self.pid, self.result,
                                  manifest=self.manifest, limits=self.limits, synthetic_only=True)

    def snapshot(self):
        with self.engine.connect() as conn:
            return tuple(tuple(conn.exec_driver_sql(f'SELECT * FROM {table} ORDER BY {order}').all())
                         for table, order in (('generation_runs','id'),('generated_candidates','id'),
                                              ('generation_examples','run_id, position')))

    def reject(self, sql, params=()):
        before = self.snapshot()
        with self.assertRaises(IntegrityError), self.engine.begin() as conn:
            conn.exec_driver_sql(sql, params)
        self.assertEqual(self.snapshot(), before)

    def drop_v2(self):
        with self.engine.begin() as conn:
            for name in _GUARDS:
                conn.exec_driver_sql('DROP TRIGGER ' + name)

    def client(self):
        app = FastAPI()
        app.include_router(router)
        def get_db():
            with self.factory() as db:
                yield db
        app.dependency_overrides[database.get_db] = get_db
        client = TestClient(app)
        self.addCleanup(client.close)
        return client

    def test_run_replacement_rejected(self):
        self.reject('INSERT OR REPLACE INTO generation_runs '
            'SELECT id, discovery_run_id, profile_id, manifest_digest, created_at, ?, events '
            'FROM generation_runs WHERE id=?', (b'{"status":"changed"}', self.rid))

    def test_example_primary_and_unique_replacements_rejected(self):
        self.reject('INSERT OR REPLACE INTO generation_examples '
            'SELECT run_id,position,candidate_id,profile_id,manifest_digest,? '
            'FROM generation_examples WHERE run_id=? AND position=0', (b'[1]', self.rid))
        self.reject('INSERT OR REPLACE INTO generation_examples '
            'SELECT run_id,127,candidate_id,profile_id,manifest_digest,bindings '
            'FROM generation_examples WHERE run_id=? AND position=0', (self.rid,))

    def test_candidate_conflicts_rejected_even_for_identical_bytes(self):
        self.reject('INSERT OR REPLACE INTO generated_candidates '
            '(profile_id,manifest_digest,candidate_hash,arguments) '
            'SELECT profile_id,manifest_digest,candidate_hash,arguments '
            'FROM generated_candidates WHERE id=(SELECT min(id) FROM generated_candidates)')
        self.reject('INSERT OR REPLACE INTO generated_candidates '
            'SELECT * FROM generated_candidates WHERE id=(SELECT min(id) FROM generated_candidates)')

    def test_profile_replacement_rejected(self):
        self.reject('INSERT OR REPLACE INTO tool_profiles SELECT * FROM tool_profiles WHERE id=?', (self.pid,))

    def test_direct_deletion_rejected(self):
        for table in ('generation_examples','generation_runs','generated_candidates'):
            with self.subTest(table=table):
                self.reject('DELETE FROM ' + table)

    def test_deduplication_and_new_observations_still_work(self):
        with self.factory.begin() as db:
            other = self.persist(db).id
        self.assertNotEqual(other, self.rid)
        self.assertEqual(tuple(map(len,self.snapshot())), (2,2,4))

    def test_legacy_upgrade_is_explicit_preserves_data_and_rolls_back(self):
        self.drop_v2()
        before = self.snapshot()
        client = self.client()
        self.assertEqual(client.get('/generation/runs').status_code, 503)
        with self.factory() as db:
            with self.assertRaises(GenerationStorageError):
                self.persist(db)
        with self.engine.connect() as conn:
            tx = conn.begin()
            self.assertTrue(upgrade_generation_guards(conn))
            require_generation_storage(conn)
            tx.rollback()
        self.assertEqual(client.get('/generation/runs').status_code, 503)
        with self.engine.begin() as conn:
            self.assertTrue(upgrade_generation_guards(conn))
            self.assertFalse(upgrade_generation_guards(conn))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(client.get('/generation/runs').status_code, 200)

    def test_partial_and_tampered_guards_fail_closed(self):
        client = self.client()
        name = 'generation_v2_run_insert'
        with self.engine.begin() as conn:
            conn.exec_driver_sql('DROP TRIGGER ' + name)
        self.assertEqual(client.get('/generation/runs').status_code, 503)
        with self.engine.begin() as conn:
            with self.assertRaises(GenerationStorageError):
                upgrade_generation_guards(conn)
            conn.exec_driver_sql('CREATE TRIGGER ' + name + ' BEFORE INSERT ON generation_runs BEGIN SELECT 1; END')
        self.assertEqual(client.get('/generation/runs').status_code, 503)
        with self.engine.begin() as conn:
            with self.assertRaises(GenerationStorageError):
                upgrade_generation_guards(conn)


if __name__ == '__main__':
    unittest.main()
