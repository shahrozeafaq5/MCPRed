"""Generation persistence tests use an explicitly installed temporary SQLite file."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from sqlalchemy import create_engine, func, inspect, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

import database
import models
import test_persistence as discovery_tests
from discovery.persistence import persist_discovery_run
from generation import Limits, Manifest, generate
from generation.canonical import InputLimit
from generation.contracts import candidate_identity
from generation.engine import Result
from generation.persistence import generation_context, persist_generation
from generation.storage_models import GenerationRun, StoredCandidate, GenerationExample, install_generation_storage


class ExamplePersistenceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.engine = database.configure_sqlite_engine(create_engine(
            "sqlite:///" + (Path(directory.name) / "examples.sqlite").as_posix()))
        self.addCleanup(self.engine.dispose)
        database.Base.metadata.create_all(self.engine)
        with self.engine.begin() as conn:
            self.assertNotIn("generation_runs", inspect(conn).get_table_names())
            install_generation_storage(conn)
        self.factory = sessionmaker(self.engine, expire_on_commit=False)
        self.session = self.factory()
        self.addCleanup(self.session.close)
        helpers = discovery_tests.DiscoveryPersistenceTests
        profile = helpers.profile(schema={"type": "object", "properties": {"n": {"enum": [1, 2]}},
                                          "required": ["n"], "additionalProperties": False})
        self.discovery = persist_discovery_run(self.session, helpers.result(profile),
            status="complete", source="controlled_fixture", source_fingerprint="a"*64,
            execution_environment={"id": "synthetic"})
        self.profile_id = self.session.scalar(select(models.ToolProfile.id))
        self.context = generation_context(self.session, self.discovery.id, self.profile_id)
        self.session.commit()
        self.limits = Limits(max_candidates=1)
        self.manifest = Manifest()
        self.result = generate(self.context, self.manifest, self.limits)

    def persist(self, session=None, **changes):
        args = dict(discovery_run_id=self.discovery.id, profile_id=self.profile_id,
                    result=self.result, limits=self.limits, manifest=self.manifest, synthetic_only=True)
        return persist_generation(session or self.session, **(args | changes))

    def counts(self):
        return tuple(self.session.scalar(select(func.count()).select_from(table))
                     for table in (GenerationRun, StoredCandidate, GenerationExample))

    def test_reload_and_reuse_across_configs(self):
        first = self.persist()
        other = replace(self.limits, max_attempts=50)
        second = self.persist(result=generate(self.context, self.manifest, other), limits=other)
        self.session.commit()
        self.session.expunge_all()
        self.assertEqual(self.counts(), (2, 1, 2))
        reports = [json.loads(self.session.get(GenerationRun, r.id).report) for r in (first, second)]
        self.assertEqual(reports[0], self.result.report)
        self.assertEqual(reports[0]["status"], "partial")
        self.assertNotEqual(reports[0]["generation_config_digest"], reports[1]["generation_config_digest"])
        stored = self.session.scalars(select(StoredCandidate)).one()
        self.assertEqual(candidate_identity(self.context, self.manifest, json.loads(stored.arguments),
                                            self.limits), stored.candidate_hash)
        self.assertEqual(json.loads(first.events), list(self.result.events))
        self.assertEqual(self.session.connection().exec_driver_sql("pragma foreign_key_check").all(), [])

    def test_commit_and_nested_rollback(self):
        first = self.persist()
        with self.session.begin_nested() as nested:
            second = self.persist()
            nested.rollback()
        self.assertTrue(inspect(second).transient)
        self.assertTrue(inspect(first).persistent)
        self.assertEqual(self.counts(), (1, 1, 1))
        self.session.rollback()
        self.assertTrue(inspect(first).transient)
        self.assertEqual(self.counts(), (0, 0, 0))

    def test_failed_association_is_atomic(self):
        self.session.execute(text("CREATE TEMP TRIGGER fail_link BEFORE INSERT ON generation_examples "
                                  "BEGIN SELECT RAISE(ABORT, 'test failure'); END"))
        with self.assertRaises(IntegrityError):
            self.persist()
        self.session.commit()
        self.assertEqual(self.counts(), (0, 0, 0))

    def test_invalid_provenance_payload_and_diagnostics(self):
        c = self.result.candidates[0]
        for change in (dict(profile_id=999), dict(discovery_run_id=999), dict(synthetic_only=False),
                       dict(manifest=Manifest(environment_id="other")),
                       dict(result=Result((replace(c, _arguments=b"{"),), self.result.events, self.result.report)),
                       dict(result=Result((replace(c, candidate_hash="b"*64),), self.result.events, self.result.report)),
                       dict(result=Result((replace(c, _arguments=b"x"*65537),), (), self.result.report)),
                       dict(result=Result((c,), (), self.result.report | {"status": "complete"}))):
            with self.assertRaises(InputLimit):
                self.persist(**change)
        self.assertEqual(self.counts(), (0, 0, 0))

    def test_distinct_discovery_scopes(self):
        helpers = discovery_tests.DiscoveryPersistenceTests
        profile = helpers.profile(schema=self.context.schema)
        other = persist_discovery_run(self.session, helpers.result(profile), status="complete",
            source="controlled_fixture", source_fingerprint="a"*64,
            execution_environment={"id": "other synthetic environment"})
        profile_id = self.session.scalar(select(models.DiscoveryRunTool.tool_profile_id)
                                         .where(models.DiscoveryRunTool.run_id == other.id))
        with self.assertRaises(InputLimit):
            self.persist(discovery_run_id=other.id)
        with self.assertRaises(InputLimit):
            self.persist(discovery_run_id=other.id, profile_id=profile_id)
        context = generation_context(self.session, other.id, profile_id)
        run = self.persist(discovery_run_id=other.id, profile_id=profile_id,
                           result=generate(context, self.manifest, self.limits))
        self.persist()
        self.assertEqual(self.counts(), (2, 2, 2))
        wrong = self.session.scalar(select(StoredCandidate.id)
                                    .where(StoredCandidate.profile_id == self.profile_id))
        with self.assertRaises(IntegrityError), self.session.begin_nested():
            self.session.execute(GenerationExample.__table__.insert().values(
                run_id=run.id, position=1, candidate_id=wrong, profile_id=profile_id,
                manifest_digest=self.manifest.fingerprint, bindings=b"[]"))
        with self.assertRaises(IntegrityError), self.session.begin_nested():
            self.session.execute(update(models.ToolProfile).where(models.ToolProfile.id == profile_id)
                                 .values(input_schema={"type": "string"}))

    def test_database_guards(self):
        run = self.persist()
        self.session.commit()
        c = self.session.scalars(select(StoredCandidate)).one()
        for stmt in (
            update(StoredCandidate).values(arguments=b"{}"),
            StoredCandidate.__table__.insert().prefix_with("OR REPLACE").values(
                id=c.id, profile_id=c.profile_id, manifest_digest=c.manifest_digest,
                candidate_hash=c.candidate_hash, arguments=b"{}"),
            StoredCandidate.__table__.insert().values(profile_id=c.profile_id, candidate_hash=c.candidate_hash,
                manifest_digest=c.manifest_digest, arguments=c.arguments),
            GenerationExample.__table__.insert().values(run_id=run.id, position=1, candidate_id=c.id+1,
                profile_id=c.profile_id, manifest_digest=c.manifest_digest, bindings=b"[]"),
        ):
            with self.assertRaises(IntegrityError), self.session.begin_nested():
                self.session.execute(stmt)
        self.assertEqual(self.counts(), (1, 1, 1))

    def test_concurrent_observations(self):
        barrier = threading.Barrier(2)
        def record(_):
            with self.factory() as session:
                barrier.wait(timeout=5)
                self.persist(session)
                session.commit()
        with ThreadPoolExecutor(2) as workers:
            list(workers.map(record, range(2)))
        self.assertEqual(self.counts(), (2, 1, 2))
