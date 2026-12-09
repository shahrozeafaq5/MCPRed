"""SQLite tests for discovery scope, snapshot, and tool-profile deduplication.

Each test uses a fresh file-backed database. The suite never imports ``main``
or opens the repository database.
"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy import create_engine, event, inspect, select, text, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import sessionmaker

import database
import models
from discovery.persistence import generate_discovery_hash, persist_discovery_run
from discovery.profiler import generate_fingerprint
from discovery.semantics import extract_parameter_semantics


def _sha(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class DiscoveryPersistenceTests(unittest.TestCase):
    @staticmethod
    def _seed(factory):
        blob = b"same registered artifact bytes"
        digest = hashlib.sha256(blob).hexdigest()
        with factory() as session:
            project = models.Project(name="Persistence test", description="isolated fixture")
            session.add(project)
            session.flush()
            artifacts = []
            for version in ("1", "2"):
                artifact = models.Artifact(
                    project_id=project.id,
                    source="test",
                    version=version,
                    launch_command="python server.py",
                    transport="stdio",
                    environment_profile="test",
                )
                session.add(artifact)
                session.flush()
                session.add(models.ArtifactContent(
                    artifact_id=artifact.id,
                    sha256=digest,
                    size_bytes=len(blob),
                    content=blob,
                ))
                config = models.AssessmentConfig(artifact_id=artifact.id)
                session.add(config)
                session.flush()
                artifacts.append((artifact.id, config.id))
            assessments = []
            for config_id in (artifacts[0][1], artifacts[0][1], artifacts[1][1]):
                assessment = models.Assessment(
                    config_id=config_id,
                    artifact_snapshot={"artifact_id": artifacts[0 if config_id == artifacts[0][1] else 1][0],
                                      "sha256": digest},
                    config_snapshot={"worker_limit": 2},
                )
                session.add(assessment)
                session.flush()
                assessments.append(assessment.id)
            session.commit()
            return project.id, artifacts[0][0], artifacts[1][0], assessments[0], assessments[1], assessments[2], digest

    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        db_path = Path(self.tempdir.name) / "persistence.sqlite"
        self.engine = database.configure_sqlite_engine(create_engine(
            f"sqlite:///{db_path.as_posix()}",
            connect_args={"check_same_thread": False, "timeout": 15},
        ))
        database.Base.metadata.create_all(self.engine)
        self.factory = sessionmaker(bind=self.engine, expire_on_commit=False)
        (self.project_id, self.artifact_id, self.same_bytes_artifact_id, self.assessment_id,
         self.second_assessment_id, self.other_artifact_assessment_id,
         self.artifact_sha) = self._seed(self.factory)
        self.session = self.factory()

    def tearDown(self):
        self.session.rollback()
        self.session.close()
        database.Base.metadata.drop_all(self.engine)
        self.engine.dispose()
        self.tempdir.cleanup()

    @staticmethod
    def profile(name="lookup", *, schema=None, description="Search by term",
                annotation=None, semantics=None):
        input_schema = schema or {
            "type": "object",
            "properties": {"term": {"type": "string", "minLength": 1}},
            "required": ["term"],
            "additionalProperties": False,
        }
        annotations = {"readOnlyHint": True} if annotation is None else annotation
        output_schema = {"type": "object", "properties": {"matches": {"type": "array"}}}
        metadata = {
            "name": name,
            "description": description,
            "inputSchema": input_schema,
            "outputSchema": output_schema,
            "annotations": annotations,
        }
        if semantics is None:
            semantics = extract_parameter_semantics(input_schema)
        return {
            "name": name,
            "description": description,
            "input_schema": input_schema,
            "output_schema": output_schema,
            "annotations": annotations,
            "schema_hash": generate_fingerprint(input_schema),
            "metadata_hash": generate_fingerprint(metadata),
            "parameter_semantics": semantics,
            "unsupported_schema_reasons": semantics["limitations"],
            "metadata": metadata,
        }

    @staticmethod
    def result(*profiles, server_version="1.2.3", status=None, limitations=None):
        result = {
            "server_name": "fixture-server",
            "server_version": server_version,
            "protocol_version": "2025-03-26",
            "tool_count": len(profiles),
            "tools": list(profiles),
        }
        if status is not None:
            result["status"] = status
        if limitations is not None:
            result["limitations"] = limitations
        return result

    def persist(self, result=None, *, source="controlled_fixture", fingerprint=None,
                environment=None, status="complete", assessment_id=None, at=None, limitations=None):
        if result is None:
            result = self.result(self.profile())
        if fingerprint is None:
            fingerprint = self.artifact_sha if source == "artifact_observation" else _sha("fixture-bytes")
        if environment is None:
            environment = {"os": "test", "vars": {"MODE": "safe"}}
        kwargs = {
            "source": source,
            "source_fingerprint": fingerprint,
            "execution_environment": environment,
            "status": status,
        }
        if assessment_id is not None:
            kwargs["assessment_id"] = assessment_id
        if at is not None:
            kwargs["discovered_at"] = at
        if limitations is not None:
            kwargs["limitations"] = limitations
        return persist_discovery_run(self.session, result, **kwargs)

    def scope_for(self, run):
        return self.session.get(models.DiscoveryScope, run.scope_id)

    def links_for(self, run):
        return list(self.session.scalars(
            select(models.DiscoveryRunTool).where(models.DiscoveryRunTool.run_id == run.id)
        ))

    def tools_for(self, scope_id):
        return list(self.session.scalars(
            select(models.ToolProfile).where(models.ToolProfile.scope_id == scope_id)
        ))

    def test_repeat_and_reverse_order_reuse_snapshot_with_monotonic_observation_times(self):
        alpha, beta = self.profile("alpha"), self.profile("beta")
        initial = self.persist(self.result(alpha, beta), at="2026-12-08T12:00:00+00:00")
        repeated = self.persist(self.result(beta, alpha), at="2026-12-08T13:00:00+00:00")
        older = self.persist(self.result(alpha, beta), at="2026-12-08T11:00:00+00:00")
        self.assertEqual(initial.id, repeated.id)
        self.assertEqual(initial.id, older.id)
        self.assertEqual(initial.discovery_hash, generate_discovery_hash(
            self.result(beta, alpha), status="complete"
        ))
        stored = self.session.get(models.DiscoveryRun, initial.id)
        self.assertEqual(stored.first_seen_at, "2026-12-08T12:00:00.000000+00:00")
        self.assertEqual(stored.last_seen_at, "2026-12-08T13:00:00.000000+00:00")
        self.assertEqual(stored.observation_count, 3)
        self.assertEqual(stored.tool_count, 2)
        self.assertEqual(len(self.links_for(stored)), 2)

    def test_hash_changes_for_status_limitations_server_schema_metadata_and_semantics(self):
        base_profile = self.profile()
        base = self.result(base_profile)
        base_run = self.persist(base)
        variants = [
            (base, "partial", [{"code": "connection_closed"}]),
            (self.result(base_profile, server_version="9.9"), "complete", []),
            (self.result(self.profile(schema={"type": "object", "properties": {
                "term": {"type": "string", "minLength": 2}}, "required": ["term"]})), "complete", []),
            (self.result(self.profile(annotation={"readOnlyHint": False})), "complete", []),
        ]
        changed_semantics = dict(base_profile["parameter_semantics"])
        changed_semantics["status"] = "partially_supported"
        changed_semantics["limitations"] = [{"code": "new_semantic_limit"}]
        semantics_profile = self.profile(semantics=changed_semantics)
        variants.append((self.result(semantics_profile), "complete", []))

        hashes = [base_run.discovery_hash]
        runs = [base_run]
        for result, status, limitations in variants:
            if status == "partial":
                result = self.result(base_profile, status="partial", limitations=limitations)
            runs.append(self.persist(result, status=status, limitations=limitations))
            hashes.append(runs[-1].discovery_hash)
        self.assertEqual(len(set(hashes)), len(hashes))
        self.assertEqual(base_profile["schema_hash"], semantics_profile["schema_hash"])
        self.assertEqual(base_profile["metadata_hash"], semantics_profile["metadata_hash"])
        self.assertGreater(self.session.query(models.DiscoveryRun).count(), 1)

    def test_adding_removing_tools_reuses_unchanged_profiles(self):
        shared, old, added = self.profile("shared"), self.profile("old"), self.profile("added")
        first = self.persist(self.result(shared, old))
        expanded = self.persist(self.result(shared, old, added))
        reduced = self.persist(self.result(shared))
        self.assertEqual([first.tool_count, expanded.tool_count, reduced.tool_count], [2, 3, 1])
        self.assertEqual(len(self.tools_for(first.scope_id)), 3)
        first_names = {link.name for link in self.links_for(first)}
        expanded_names = {link.name for link in self.links_for(expanded)}
        reduced_names = {link.name for link in self.links_for(reduced)}
        self.assertEqual(first_names, {"shared", "old"})
        self.assertEqual(expanded_names, {"shared", "old", "added"})
        self.assertEqual(reduced_names, {"shared"})
        self.assertEqual(len({tool.profile_hash for tool in self.tools_for(first.scope_id)}), 3)

    def test_a_b_a_reuses_first_snapshot_and_profiles(self):
        original = self.persist(self.result(self.profile()))
        changed = self.persist(self.result(self.profile(), server_version="2.0"))
        again = self.persist(self.result(self.profile()), at="2026-12-09T00:00:00+00:00")
        self.assertEqual(original.id, again.id)
        self.assertNotEqual(original.id, changed.id)
        self.assertEqual(len(self.tools_for(original.scope_id)), 1)
        self.assertEqual(self.session.get(models.DiscoveryRun, original.id).observation_count, 2)

    def test_scope_identity_canonical_environment_fixtures_and_artifact_ids(self):
        env1 = {"os": "test", "vars": {"A": "1", "B": "2"}}
        env2 = {"vars": {"B": "2", "A": "1"}, "os": "test"}
        first = self.persist(environment=env1)
        same_scope = self.persist(environment=env2, at="2026-12-08T13:00:00+00:00")
        changed_env = self.persist(environment={"os": "test", "vars": {"A": "changed"}})
        other_fixture = self.persist(fingerprint=_sha("different-fixture"))
        first_artifact = self.persist(
            source="artifact_observation", assessment_id=self.assessment_id,
        )
        same_artifact_again = self.persist(
            source="artifact_observation", assessment_id=self.second_assessment_id,
        )
        same_bytes_different_artifact = self.persist(
            source="artifact_observation", assessment_id=self.other_artifact_assessment_id,
        )
        self.assertEqual(first.scope_id, same_scope.scope_id)
        self.assertNotEqual(first.scope_id, changed_env.scope_id)
        self.assertNotEqual(first.scope_id, other_fixture.scope_id)
        self.assertEqual(first_artifact.scope_id, same_artifact_again.scope_id)
        self.assertNotEqual(first_artifact.scope_id, same_bytes_different_artifact.scope_id)
        self.assertEqual(self.scope_for(first_artifact).artifact_id, self.artifact_id)
        self.assertEqual(self.scope_for(same_bytes_different_artifact).artifact_id, self.same_bytes_artifact_id)

    def test_assessments_link_to_shared_snapshot_without_changing_content(self):
        first = self.persist(source="artifact_observation", assessment_id=self.assessment_id)
        self.session.flush()
        before_hash, before_count = first.discovery_hash, first.observation_count
        second = self.persist(source="artifact_observation", assessment_id=self.second_assessment_id)
        self.assertEqual(first.id, second.id)
        self.assertEqual(self.session.get(models.DiscoveryRun, first.id).discovery_hash, before_hash)
        self.assertEqual(self.session.get(models.DiscoveryRun, first.id).observation_count, before_count + 1)
        links = list(self.session.scalars(select(models.AssessmentDiscovery).where(
            models.AssessmentDiscovery.run_id == first.id
        )))
        self.assertEqual({link.assessment_id for link in links}, {self.assessment_id, self.second_assessment_id})
        self.persist(source="artifact_observation", assessment_id=self.assessment_id)
        self.assertEqual(self.session.query(models.AssessmentDiscovery).filter_by(run_id=first.id).count(), 2)

    def test_partial_and_complete_are_distinct_snapshots(self):
        complete = self.persist(self.result(self.profile()), status="complete")
        partial_result = self.result(
            self.profile(), status="partial", limitations=[{"code": "connection_closed"}]
        )
        partial = self.persist(partial_result, status="partial")
        self.assertNotEqual(complete.id, partial.id)
        self.assertEqual(partial.status, "partial")
        self.assertEqual(partial.limitations, [{"code": "connection_closed"}])

    def test_limit_order_is_normalized_only_for_hashes_and_original_json_is_kept(self):
        reasons = [{"code": "z_reason"}, {"code": "a_reason"}]

        def partial_result(ordered):
            profile = self.profile()
            semantics = dict(profile["parameter_semantics"])
            semantics["status"] = "partially_supported"
            semantics["limitations"] = list(ordered)
            profile["parameter_semantics"] = semantics
            profile["unsupported_schema_reasons"] = list(ordered)
            return self.result(profile, status="partial", limitations=list(ordered))

        first_input = partial_result(reasons)
        second_input = partial_result(list(reversed(reasons)))
        expected_hash = generate_discovery_hash(first_input, status="partial")
        self.assertEqual(expected_hash, generate_discovery_hash(second_input, status="partial"))
        first = self.persist(first_input, status="partial")
        second = self.persist(second_input, status="partial")
        self.assertEqual(first.id, second.id)
        stored = self.session.get(models.DiscoveryRun, first.id)
        stored_profile = self.tools_for(first.scope_id)[0]
        self.assertEqual(stored.limitations, reasons)
        self.assertEqual(stored_profile.parameter_semantics["limitations"], reasons)
        self.assertEqual(stored_profile.unsupported_schema_reasons, reasons)

    def test_invalid_provenance_status_partial_reasons_duplicate_names_and_json_rejected(self):
        with self.assertRaises(ValueError):
            self.persist(source="artifact_observation", assessment_id=999)
        with self.assertRaises(ValueError):
            self.persist(source="artifact_observation", assessment_id=self.assessment_id,
                         fingerprint=_sha("wrong content"))
        with self.assertRaises(ValueError):
            self.persist(self.result(self.profile(), status="partial"), status="complete")
        with self.assertRaises(ValueError):
            self.persist(self.result(), status="partial")
        with self.assertRaises(ValueError):
            self.persist(self.result(self.profile("dup"), self.profile("dup")))
        bad = self.profile()
        bad["input_schema"]["non_json"] = {1, 2}
        bad["metadata"]["inputSchema"] = bad["input_schema"]
        with self.assertRaises(ValueError):
            self.persist(self.result(bad))
        self.assertEqual(self.session.query(models.DiscoveryScope).count(), 0)
        self.assertEqual(self.session.query(models.DiscoveryRun).count(), 0)

    def test_assessment_snapshot_must_match_config_and_current_artifact_content(self):
        bad_snapshots = [
            {"artifact_id": self.artifact_id + 50, "sha256": self.artifact_sha},
            {"artifact_id": self.artifact_id, "sha256": "0" * 64},
        ]
        for snapshot in bad_snapshots:
            with self.subTest(snapshot=snapshot):
                with self.session.begin_nested():
                    self.session.execute(
                        text("UPDATE assessments SET artifact_snapshot = :snapshot WHERE id = :id"),
                        {"snapshot": json.dumps(snapshot), "id": self.assessment_id},
                    )
                    with self.assertRaises(ValueError):
                        self.persist(source="artifact_observation", assessment_id=self.assessment_id)
        self.session.rollback()

    def test_fresh_caller_savepoint_does_not_commit_observations(self):
        with self.session.begin_nested():
            run = self.persist()
            run_id = run.id
            self.assertIs(self.session.get(models.DiscoveryRun, run_id), run)
        self.session.rollback()
        self.assertTrue(inspect(run).transient)
        with self.factory() as verifier:
            self.assertIsNone(verifier.get(models.DiscoveryRun, run_id))
            self.assertEqual(verifier.query(models.DiscoveryScope).count(), 0)
            self.assertEqual(verifier.query(models.ToolProfile).count(), 0)

    def test_nested_caller_rollback_restores_loaded_run_and_removes_new_identities(self):
        initial = self.persist(source="artifact_observation", assessment_id=self.assessment_id)
        self.session.commit()
        first_last_seen = initial.last_seen_at
        project = self.session.get(models.Project, self.project_id)
        with self.session.begin_nested() as caller:
            with self.session.begin_nested():
                reused = self.persist(
                    source="artifact_observation", assessment_id=self.second_assessment_id,
                    at="2099-01-01T00:00:00Z",
                )
                self.assertIs(reused, initial)
                self.assertEqual(reused.observation_count, 2)
                link = self.session.get(models.AssessmentDiscovery, (self.second_assessment_id, initial.id))
                created = self.persist(self.result(self.profile("new")))
                run_id = created.id
                scope = self.session.get(models.DiscoveryScope, created.scope_id)
                profile = self.session.scalars(select(models.ToolProfile).filter_by(scope_id=scope.id)).one()
            caller.rollback()
        self.assertFalse(inspect(project).expired)
        self.assertEqual(self.session.get(models.DiscoveryRun, initial.id).observation_count, 1)
        self.assertEqual(initial.last_seen_at, first_last_seen)
        for obj in (link, created, scope, profile):
            with self.subTest(rolled_back=type(obj).__name__):
                self.assertTrue(inspect(obj).transient)
        self.assertIsNone(self.session.get(models.DiscoveryRun, run_id))
        self.assertIsNone(self.session.get(models.AssessmentDiscovery, (self.second_assessment_id, initial.id)))

    def test_unconfigured_engine_is_rejected_before_caller_savepoint_is_emitted(self):
        engine = create_engine("sqlite://")
        try:
            with sessionmaker(bind=engine)() as session:
                with session.begin_nested():
                    with self.assertRaisesRegex(ValueError, "configured by configure_sqlite_engine"):
                        persist_discovery_run(
                            session, self.result(self.profile()), source="controlled_fixture",
                            status="complete", source_fingerprint=_sha("source"), execution_environment={"os": "test"},
                        )
        finally:
            engine.dispose()

    def test_immediate_begin_does_not_leak_to_following_read_transaction(self):
        begin_statements = []

        def record_begin(conn, cursor, statement, parameters, context, executemany):
            if statement.startswith("BEGIN"):
                begin_statements.append(statement)

        event.listen(self.engine, "before_cursor_execute", record_begin)
        try:
            self.persist()
            self.session.commit()
            with self.factory() as reader:
                self.assertEqual(reader.query(models.DiscoveryRun).count(), 1)
        finally:
            event.remove(self.engine, "before_cursor_execute", record_begin)
        self.assertEqual(begin_statements, ["BEGIN IMMEDIATE", "BEGIN"])

    def test_database_provenance_guards_reject_direct_link_and_parent_changes(self):
        fixture = self.persist()
        valid = self.persist(source="artifact_observation", assessment_id=self.assessment_id)
        other = self.persist(source="artifact_observation", assessment_id=self.other_artifact_assessment_id)
        for run in (fixture, other):
            with self.subTest(run=run.id):
                with self.assertRaises(IntegrityError), self.session.begin_nested():
                    self.session.add(models.AssessmentDiscovery(assessment_id=self.second_assessment_id, run_id=run.id))
                with self.assertRaises(IntegrityError), self.session.begin_nested():
                    self.session.execute(update(models.AssessmentDiscovery).where(
                        models.AssessmentDiscovery.assessment_id == self.assessment_id,
                    ).values(run_id=run.id))

        assessment = self.session.get(models.Assessment, self.assessment_id)
        other_assessment = self.session.get(models.Assessment, self.other_artifact_assessment_id)
        # Use a zero-tool snapshot so changing its scope is not rejected by the tool link FK.
        empty = self.persist(self.result(), source="artifact_observation", assessment_id=self.assessment_id)
        wrong_digest = "0" * 64
        statements = (
            update(models.Assessment).filter_by(id=self.assessment_id).values(config_id=other_assessment.config_id),
            update(models.Assessment).filter_by(id=self.assessment_id).values(
                artifact_snapshot={"artifact_id": self.artifact_id, "sha256": wrong_digest},
            ),
            update(models.AssessmentConfig).filter_by(id=assessment.config_id).values(artifact_id=self.same_bytes_artifact_id),
            update(models.ArtifactContent).filter_by(artifact_id=self.artifact_id).values(sha256=wrong_digest),
            update(models.DiscoveryRun).filter_by(id=empty.id).values(scope_id=fixture.scope_id),
            update(models.DiscoveryScope).filter_by(id=valid.scope_id).values(
                artifact_sha256=wrong_digest, source_fingerprint=wrong_digest,
            ),
        )
        for statement in statements:
            with self.subTest(table=statement.table.name):
                with self.assertRaises(IntegrityError), self.session.begin_nested():
                    self.session.execute(statement)

        with self.assertRaises(IntegrityError), self.session.begin_nested():
            self.session.add(models.DiscoveryScope(
                source="artifact_observation", artifact_id=self.artifact_id,
                artifact_sha256=wrong_digest, source_fingerprint=wrong_digest,
                scope_key="0" * 64, execution_environment={"os": "test"}, environment_hash="1" * 64,
            ))
        self.session.execute(update(models.AssessmentConfig).filter_by(id=assessment.config_id).values(worker_limit=3))
        self.session.flush()

    def test_explicit_guard_install_rejects_invalid_existing_links_and_create_all_does_not_upgrade(self):
        fixture_id = self.persist().id
        self.session.commit()
        with self.engine.begin() as connection:
            connection.exec_driver_sql("DROP TRIGGER mcpred_discovery_v1_assessment_link_insert")
            connection.execute(text("INSERT INTO assessment_discoveries VALUES (:assessment, :run)"),
                               {"assessment": self.assessment_id, "run": fixture_id})
        database.Base.metadata.create_all(self.engine)
        with self.assertRaisesRegex(models.DiscoveryIntegrityError, "migration required"):
            self.persist()
        self.session.rollback()
        with self.assertRaisesRegex(models.DiscoveryIntegrityError, "invalid provenance"):
            with self.engine.begin() as connection:
                models.install_discovery_integrity(connection)
        with self.engine.begin() as connection:
            connection.exec_driver_sql("DELETE FROM assessment_discoveries")
            models.install_discovery_integrity(connection)
            models.require_discovery_integrity(connection)
        self.assertEqual(self.persist().observation_count, 2)

    def test_assessment_snapshot_rejects_duplicate_provenance_keys_in_guards_and_migration(self):
        self.persist(source="artifact_observation", assessment_id=self.assessment_id)
        self.session.commit()
        snapshots = {
            "artifact_id": (
                f'{{"artifact_id":{self.artifact_id},"artifact_id":{self.same_bytes_artifact_id},'
                f'"sha256":"{self.artifact_sha}"}}'
            ),
            "sha256": (
                f'{{"artifact_id":{self.artifact_id},"sha256":"{self.artifact_sha}",'
                f'"sha256":"{"0" * 64}"}}'
            ),
        }
        replace = text("UPDATE assessments SET artifact_snapshot = :snapshot WHERE id = :id")
        for key, snapshot in snapshots.items():
            with self.subTest(key=key), self.assertRaises(IntegrityError), self.session.begin_nested():
                self.session.execute(replace, {"snapshot": snapshot, "id": self.assessment_id})
        self.session.rollback()

        with self.engine.begin() as connection:
            connection.exec_driver_sql("DROP TRIGGER mcpred_discovery_v1_assessment_update")
            for key, snapshot in snapshots.items():
                with self.subTest(key=key):
                    connection.execute(replace, {"snapshot": snapshot, "id": self.assessment_id})
                    with self.assertRaisesRegex(models.DiscoveryIntegrityError, "invalid provenance"):
                        models.install_discovery_integrity(connection)

    def test_pending_orm_changes_are_rejected(self):
        self.session.add(models.Project(name="pending", description="caller must flush"))
        with self.assertRaises(ValueError):
            self.persist()
        self.assertEqual(len(self.session.new), 1)
        self.session.rollback()

    def test_caller_rollback_of_deduplicated_observation_and_assessment_link(self):
        initial = self.persist(source="artifact_observation", assessment_id=self.assessment_id)
        self.session.commit()
        repeated = self.persist(source="artifact_observation", assessment_id=self.second_assessment_id)
        self.assertEqual(initial.id, repeated.id)
        self.assertEqual(repeated.observation_count, 2)
        self.session.rollback()
        with self.factory() as observer:
            stored = observer.get(models.DiscoveryRun, initial.id)
            self.assertEqual(stored.observation_count, 1)
            self.assertEqual(observer.query(models.AssessmentDiscovery).filter_by(
                run_id=initial.id, assessment_id=self.second_assessment_id
            ).count(), 0)

    def test_failure_while_linking_new_assessment_rolls_back_count_update(self):
        with self.engine.begin() as connection:
            connection.execute(text("""CREATE TRIGGER reject_assessment_link
                BEFORE INSERT ON assessment_discoveries
                WHEN NEW.assessment_id = %d
                BEGIN SELECT RAISE(ABORT, 'injected link failure'); END""" % self.second_assessment_id))
        try:
            initial = self.persist(source="artifact_observation", assessment_id=self.assessment_id)
            self.session.flush()
            with self.assertRaises(SQLAlchemyError):
                self.persist(source="artifact_observation", assessment_id=self.second_assessment_id)
            stored = self.session.get(models.DiscoveryRun, initial.id)
            self.assertEqual(stored.observation_count, 1)
            self.assertEqual(self.session.query(models.AssessmentDiscovery).filter_by(
                run_id=initial.id, assessment_id=self.second_assessment_id
            ).count(), 0)
            self.assertEqual(self.session.execute(select(models.Project.id)).scalar_one(), self.project_id)
        finally:
            self.session.rollback()
            with self.engine.begin() as connection:
                connection.execute(text("DROP TRIGGER reject_assessment_link"))

    def test_late_new_snapshot_failure_rolls_back_scope_run_profiles_and_links(self):
        with self.engine.begin() as connection:
            connection.execute(text("""CREATE TRIGGER reject_second_tool_link
                BEFORE INSERT ON discovery_run_tools WHEN NEW.name = 'second'
                BEGIN SELECT RAISE(ABORT, 'injected tool link failure'); END"""))
        try:
            with self.assertRaises(SQLAlchemyError):
                self.persist(self.result(self.profile("first"), self.profile("second")))
            self.assertEqual(self.session.query(models.DiscoveryScope).count(), 0)
            self.assertEqual(self.session.query(models.DiscoveryRun).count(), 0)
            self.assertEqual(self.session.query(models.ToolProfile).count(), 0)
            self.assertEqual(self.session.query(models.DiscoveryRunTool).count(), 0)
            self.assertEqual(self.session.execute(select(models.Project.id)).scalar_one(), self.project_id)
        finally:
            self.session.rollback()
            with self.engine.begin() as connection:
                connection.execute(text("DROP TRIGGER reject_second_tool_link"))

    def test_commit_reload_round_trip_and_sqlite_integrity(self):
        profile = self.profile()
        run = self.persist(self.result(profile), source="artifact_observation",
                           assessment_id=self.assessment_id, at="2026-12-08T12:00:00+00:00")
        run_id, scope_id = run.id, run.scope_id
        profile_hash = generate_fingerprint({"version": 2, "profile": profile})
        self.session.commit()
        repeated = self.persist(
            self.result(profile), source="artifact_observation",
            assessment_id=self.second_assessment_id, at="2026-12-08T13:00:00+00:00",
        )
        self.assertEqual(repeated.id, run_id)
        self.session.commit()
        with self.factory() as observer:
            stored = observer.get(models.DiscoveryRun, run_id)
            scope = observer.get(models.DiscoveryScope, scope_id)
            tool = observer.scalars(select(models.ToolProfile).where(
                models.ToolProfile.scope_id == scope_id,
                models.ToolProfile.profile_hash == profile_hash,
            )).one()
            link = observer.get(models.AssessmentDiscovery, (self.assessment_id, run_id))
            run_tool = observer.scalars(select(models.DiscoveryRunTool).where(
                models.DiscoveryRunTool.run_id == run_id
            )).one()
            self.assertEqual(stored.first_seen_at, "2026-12-08T12:00:00.000000+00:00")
            self.assertEqual(stored.last_seen_at, "2026-12-08T13:00:00.000000+00:00")
            self.assertEqual(stored.observation_count, 2)
            self.assertEqual(stored.tool_count, 1)
            self.assertEqual(scope.source, "artifact_observation")
            self.assertEqual(scope.artifact_id, self.artifact_id)
            self.assertEqual(scope.artifact_sha256, self.artifact_sha)
            self.assertEqual(scope.execution_environment, {"os": "test", "vars": {"MODE": "safe"}})
            self.assertEqual(tool.input_schema, profile["input_schema"])
            self.assertEqual(tool.output_schema, profile["output_schema"])
            self.assertEqual(tool.annotations, profile["annotations"])
            self.assertEqual(tool.schema_hash, profile["schema_hash"])
            self.assertEqual(tool.metadata_hash, profile["metadata_hash"])
            self.assertEqual(tool.parameter_semantics, profile["parameter_semantics"])
            self.assertEqual(tool.unsupported_schema_reasons, profile["unsupported_schema_reasons"])
            self.assertEqual(tool.tool_metadata, profile["metadata"])
            self.assertEqual(link.assessment_id, self.assessment_id)
            self.assertEqual(observer.query(models.AssessmentDiscovery).filter_by(run_id=run_id).count(), 2)
            self.assertEqual(run_tool.name, profile["name"])
        with self.engine.connect() as connection:
            self.assertEqual(connection.exec_driver_sql("PRAGMA foreign_key_check").all(), [])
            self.assertEqual(connection.exec_driver_sql("PRAGMA integrity_check").scalar_one(), "ok")

    def test_database_constraints_indexes_and_relationship_foreign_keys(self):
        inspector = inspect(self.engine)
        scope_checks = {item["name"] for item in inspector.get_check_constraints("discovery_scopes")}
        self.assertTrue({"ck_discovery_scopes_source", "ck_discovery_scopes_provenance"} <= scope_checks)
        run_checks = {item["name"] for item in inspector.get_check_constraints("discovery_runs")}
        self.assertTrue({"ck_discovery_runs_status", "ck_discovery_runs_tool_count",
                         "ck_discovery_runs_observation_count"} <= run_checks)
        unique = {item["name"] for table in (
            "discovery_scopes", "discovery_runs", "tool_profiles", "discovery_run_tools"
        ) for item in inspector.get_unique_constraints(table)}
        self.assertTrue({"uq_discovery_scopes_scope_key", "uq_discovery_runs_scope_hash",
                         "uq_tool_profiles_scope_hash", "uq_discovery_run_tools_run_name"} <= unique)
        self.assertIn("ix_discovery_scopes_artifact_id", {i["name"] for i in inspector.get_indexes("discovery_scopes")})
        self.assertIn("ix_discovery_run_tools_tool_profile_id", {i["name"] for i in inspector.get_indexes("discovery_run_tools")})
        self.assertIn("ix_assessment_discoveries_run_id", {i["name"] for i in inspector.get_indexes("assessment_discoveries")})

        run = self.persist(source="artifact_observation", assessment_id=self.assessment_id)
        profile = self.session.scalars(select(models.ToolProfile).where(
            models.ToolProfile.scope_id == run.scope_id
        )).one()
        other_scope_run = self.persist(self.result(self.profile("other-scope")), fingerprint=_sha("other-scope"))
        other_scope_profile = self.session.scalars(select(models.ToolProfile).where(
            models.ToolProfile.scope_id == other_scope_run.scope_id
        )).one()
        bad_inserts = [
            ("INSERT INTO discovery_scopes (source, source_fingerprint, execution_environment, environment_hash, scope_key, artifact_id, artifact_sha256) VALUES ('controlled_fixture', :fp, '{}', :hash, :hash, :artifact, :sha)",
             {"fp": "a" * 64, "hash": "b" * 64, "artifact": self.artifact_id, "sha": self.artifact_sha}),
            ("INSERT INTO discovery_runs (scope_id, discovery_hash, status, limitations, server_name, server_version, protocol_version, tool_count, first_seen_at, last_seen_at, observation_count) VALUES (:scope, :hash, 'bogus', '[]', 's', '1', 'v1', 0, 't', 't', 1)",
             {"scope": run.scope_id, "hash": "c" * 64}),
            ("INSERT INTO discovery_runs (scope_id, discovery_hash, status, limitations, server_name, server_version, protocol_version, tool_count, first_seen_at, last_seen_at, observation_count) VALUES (:scope, :hash, 'complete', '[]', 's', '1', 'v1', -1, 't', 't', 1)",
             {"scope": run.scope_id, "hash": "d" * 64}),
            ("INSERT INTO discovery_runs (scope_id, discovery_hash, status, limitations, server_name, server_version, protocol_version, tool_count, first_seen_at, last_seen_at, observation_count) VALUES (:scope, :hash, 'complete', '[]', 's', '1', 'v1', 0, 't', 't', 0)",
             {"scope": run.scope_id, "hash": "e" * 64}),
            ("INSERT INTO discovery_run_tools (run_id, tool_profile_id, scope_id, name) VALUES (:run, :profile, :scope, :name)",
             {"run": run.id, "profile": profile.id, "scope": run.scope_id, "name": profile.name}),
            ("INSERT INTO discovery_run_tools (run_id, tool_profile_id, scope_id, name) VALUES (999999, :profile, :scope, :name)",
             {"profile": profile.id, "scope": run.scope_id, "name": profile.name}),
            ("INSERT INTO discovery_run_tools (run_id, tool_profile_id, scope_id, name) VALUES (:run, :profile, :scope, :name)",
             {"run": run.id, "profile": other_scope_profile.id, "scope": run.scope_id, "name": other_scope_profile.name}),
            ("INSERT INTO assessment_discoveries (assessment_id, run_id) VALUES (999999, :run)", {"run": run.id}),
        ]
        for statement, params in bad_inserts:
            with self.subTest(statement=statement[:65]):
                with self.assertRaises(SQLAlchemyError):
                    with self.session.begin_nested():
                        self.session.execute(text(statement), params)

    def test_concurrent_identical_artifact_observations_serialize_to_one_snapshot(self):
        barrier = threading.Barrier(3)
        result = self.result(self.profile())

        def observe(assessment_id):
            with self.factory() as session:
                barrier.wait(timeout=10)
                run = persist_discovery_run(
                    session, result,
                    source="artifact_observation",
                    source_fingerprint=self.artifact_sha,
                    execution_environment={"os": "test", "vars": {"MODE": "safe"}},
                    status="complete",
                    assessment_id=assessment_id,
                )
                run_id = run.id
                session.commit()
                return run_id

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(observe, self.assessment_id),
                       pool.submit(observe, self.second_assessment_id)]
            barrier.wait(timeout=10)
            ids = [future.result(timeout=30) for future in futures]
        self.assertEqual(ids[0], ids[1])
        with self.factory() as observer:
            runs = observer.query(models.DiscoveryRun).all()
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0].observation_count, 2)
            self.assertEqual(observer.query(models.AssessmentDiscovery).filter_by(run_id=ids[0]).count(), 2)
            self.assertEqual(observer.query(models.ToolProfile).count(), 1)


if __name__ == "__main__":
    unittest.main()
