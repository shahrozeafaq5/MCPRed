"""Store supplied tool observations with explicit discovery provenance.

Databases with the earlier discovery table layout require a migration.
SQLAlchemy create_all only creates missing tables.
"""

import json
import re
from datetime import datetime, timezone

from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from database import require_configured_sqlite
from discovery.profiler import generate_fingerprint
from models import (
    ArtifactContent,
    Assessment,
    AssessmentConfig,
    AssessmentDiscovery,
    DiscoveryRun,
    DiscoveryRunTool,
    DiscoveryScope,
    ToolProfile,
    require_discovery_integrity,
)


_PROFILE_FIELDS = {
    "name", "description", "input_schema", "output_schema", "annotations",
    "schema_hash", "metadata_hash", "parameter_semantics",
    "unsupported_schema_reasons", "metadata",
}


def _json_copy(value, label, *, sort_keys=False):
    try:
        copy = json.loads(json.dumps(value, allow_nan=False, sort_keys=sort_keys))
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError(f"{label} must contain valid JSON values") from exc
    if copy != value:
        raise ValueError(f"{label} would change during JSON serialization")
    return copy


def _nonempty_text(value):
    return isinstance(value, str) and bool(value.strip())


def _ordered_limitations(value):
    """Canonicalize the order of independent reasons, retaining duplicates.

    Use this only in hash material; observation payloads keep their input order.
    Arrays inside an individual reason retain their declared order.
    """
    return sorted(value, key=lambda reason: json.dumps(
        reason, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        allow_nan=False,
    ))


def _utc_timestamp(value):
    if value is None:
        value = datetime.now(timezone.utc)
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("discovered_at must be an ISO timestamp") from exc
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("discovered_at must be a timezone-aware timestamp")
    try:
        return value.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except OverflowError as exc:
        raise ValueError("discovered_at is outside the representable UTC range") from exc


def _tool_profile(observation):
    if not isinstance(observation, dict) or observation.keys() != _PROFILE_FIELDS:
        raise ValueError("Each tool must contain the fields from profile_tool")
    profile = _json_copy(observation, "Tool profile")
    metadata = profile["metadata"]
    if not isinstance(metadata, dict) or not _nonempty_text(profile["name"]):
        raise ValueError("Tool metadata must be an object and its name must be nonempty")
    if not isinstance(profile["input_schema"], dict):
        raise ValueError("Tool input_schema must be an object")
    for field, expected_type in (
        ("description", str), ("output_schema", dict), ("annotations", dict),
    ):
        if profile[field] is not None and not isinstance(profile[field], expected_type):
            raise ValueError(f"Tool {field} has an invalid type")
    for field, metadata_key in (
        ("name", "name"), ("description", "description"),
        ("input_schema", "inputSchema"), ("output_schema", "outputSchema"),
        ("annotations", "annotations"),
    ):
        if generate_fingerprint(profile[field]) != generate_fingerprint(metadata.get(metadata_key)):
            raise ValueError(f"Tool {field} must match its metadata")
    if profile["schema_hash"] != generate_fingerprint(profile["input_schema"]):
        raise ValueError("Tool schema_hash must match its input_schema")
    if profile["metadata_hash"] != generate_fingerprint(metadata):
        raise ValueError("Tool metadata_hash must match its metadata")
    semantics = profile["parameter_semantics"]
    reasons = profile["unsupported_schema_reasons"]
    if (
        not isinstance(semantics, dict)
        or not isinstance(reasons, list)
        or not isinstance(semantics.get("limitations"), list)
        or generate_fingerprint(_ordered_limitations(reasons))
        != generate_fingerprint(_ordered_limitations(semantics["limitations"]))
    ):
        raise ValueError("Tool unsupported_schema_reasons must match parameter_semantics limitations")
    canonical_profile = {
        **profile,
        "parameter_semantics": {
            **semantics, "limitations": _ordered_limitations(semantics["limitations"]),
        },
        "unsupported_schema_reasons": _ordered_limitations(reasons),
    }
    return {**profile, "profile_hash": generate_fingerprint({
        "version": 2, "profile": canonical_profile,
    })}


def _observation_artifact(session, artifact_id, assessment_id, source_fingerprint):
    # Verify registered artifact bytes directly; an assessment link is optional.
    if artifact_id is None:
        if assessment_id is None:
            raise ValueError("Artifact observations require an artifact_id or legacy assessment_id")
        statement = (
            select(Assessment.artifact_snapshot, AssessmentConfig.artifact_id, ArtifactContent.sha256)
            .join(AssessmentConfig, AssessmentConfig.id == Assessment.config_id)
            .join(ArtifactContent, ArtifactContent.artifact_id == AssessmentConfig.artifact_id)
            .where(Assessment.id == assessment_id)
        )
        assessment = session.execute(statement).one_or_none()
        if assessment is None:
            raise ValueError("Assessment artifact snapshot is unavailable")
        snapshot, resolved_artifact_id, current_sha256 = assessment
        if (
            not isinstance(snapshot, dict)
            or type(snapshot.get("artifact_id")) is not int
            or snapshot["artifact_id"] != resolved_artifact_id
            or snapshot.get("sha256") != current_sha256
        ):
            raise ValueError("Assessment artifact snapshot must match its configuration and current content")
        if source_fingerprint != snapshot["sha256"]:
            raise ValueError("Observation source_fingerprint must match the assessment artifact hash")
        return snapshot["artifact_id"], snapshot["sha256"]

    if type(artifact_id) is not int or artifact_id <= 0:
        raise ValueError("artifact_id must be a positive integer")
    current_sha256 = session.scalar(
        select(ArtifactContent.sha256).where(ArtifactContent.artifact_id == artifact_id)
    )
    if current_sha256 is None:
        raise ValueError("Artifact observations require registered artifact content")
    if source_fingerprint != current_sha256:
        raise ValueError("Observation source_fingerprint must match the registered artifact hash")

    if assessment_id is not None:
        statement = (
            select(Assessment.artifact_snapshot, AssessmentConfig.artifact_id, ArtifactContent.sha256)
            .join(AssessmentConfig, AssessmentConfig.id == Assessment.config_id)
            .join(ArtifactContent, ArtifactContent.artifact_id == AssessmentConfig.artifact_id)
            .where(Assessment.id == assessment_id)
        )
        assessment = session.execute(statement).one_or_none()
        if assessment is None:
            raise ValueError("Assessment artifact snapshot is unavailable")
        snapshot, assessment_artifact_id, assessment_sha256 = assessment
        if (
            assessment_artifact_id != artifact_id
            or not isinstance(snapshot, dict)
            or type(snapshot.get("artifact_id")) is not int
            or snapshot["artifact_id"] != artifact_id
            or snapshot.get("sha256") != assessment_sha256
            or assessment_sha256 != current_sha256
        ):
            raise ValueError("Assessment must reference the same registered artifact version")
    return artifact_id, current_sha256


def _discovery_snapshot(result, status, limitations):
    if not isinstance(result, dict):
        raise ValueError("Discovery result must be an object")
    if status not in ("complete", "partial"):
        raise ValueError("Discovery status must be complete or partial")
    if "status" in result and result["status"] != status:
        raise ValueError("Discovery status must match the result status")
    if "limitations" in result:
        result_limitations = result["limitations"]
        if not isinstance(result_limitations, list):
            raise ValueError("Result limitations must be a JSON list")
        result_limitations = _json_copy(result_limitations, "Result limitations")
        if limitations is not None and (
            not isinstance(limitations, list)
            or generate_fingerprint(_ordered_limitations(_json_copy(limitations, "limitations")))
            != generate_fingerprint(_ordered_limitations(result_limitations))
        ):
            raise ValueError("Discovery limitations must match the result limitations")
        limitations = result_limitations
    if limitations is None:
        limitations = []
    if not isinstance(limitations, list):
        raise ValueError("limitations must be a JSON list")
    limitations = _json_copy(limitations, "limitations")
    if status == "partial" and not any(
        _nonempty_text(reason) or (isinstance(reason, dict) and reason)
        for reason in limitations
    ):
        raise ValueError("Partial discovery requires a reason in limitations")
    identity_fields = ("server_name", "server_version", "protocol_version")
    if not all(_nonempty_text(result.get(field)) for field in identity_fields):
        raise ValueError("Discovery result requires server_name, server_version, and protocol_version")
    observations = result.get("tools")
    tool_count = result.get("tool_count")
    if not isinstance(observations, list) or type(tool_count) is not int or tool_count != len(observations):
        raise ValueError("tool_count must match the number of tools in the discovery result")
    profiles = sorted((_tool_profile(tool) for tool in observations), key=lambda tool: tool["name"])
    if len({profile["name"] for profile in profiles}) != tool_count:
        raise ValueError("Discovery run contains duplicate tool names")

    snapshot = {
        **{field: result[field] for field in identity_fields},
        "status": status,
        "limitations": limitations,
        "tool_count": tool_count,
    }
    tool_fingerprint_fields = ("name", "schema_hash", "metadata_hash", "profile_hash")
    snapshot["discovery_hash"] = generate_fingerprint({
        "version": 2,
        **snapshot,
        "limitations": _ordered_limitations(limitations),
        "tools": [{field: profile[field] for field in tool_fingerprint_fields} for profile in profiles],
    })
    return snapshot, profiles


def generate_discovery_hash(result: dict, *, status: str, limitations: list | None = None) -> str:
    """Hash discovery content independently of tool order, scope, and observation time.

    Independent limitation reasons are order-independent. Stored payloads keep
    their original order. Version 2 describes the canonical hash format. Changes
    to extraction affect the hash when the resulting profile differs. Existing
    stored hashes stay as recorded.
    """
    snapshot, _ = _discovery_snapshot(result, status, limitations)
    return snapshot["discovery_hash"]


_NEW_DISCOVERY_RECORDS = "mcpred_new_discovery_records"


@event.listens_for(Session, "after_transaction_end")
def _release_discovery_records(session, transaction):
    if transaction.parent is None:
        session.info.pop(_NEW_DISCOVERY_RECORDS, None)


@event.listens_for(Session, "persistent_to_transient")
@event.listens_for(Session, "pending_to_transient")
def _release_rolled_back_record(session, record):
    records = session.info.get(_NEW_DISCOVERY_RECORDS)
    if records is not None:
        records.discard(record)


def _add_discovery_record(session, record):
    session.add(record)
    # Keep the original ORM identity alive until rollback can expunge it.
    session.info.setdefault(_NEW_DISCOVERY_RECORDS, set()).add(record)


def _get_or_add(session, model, values, identity):
    record = session.scalars(select(model).filter_by(**{key: values[key] for key in identity})).one_or_none()
    if record is None:
        record = model(**values)
        _add_discovery_record(session, record)
        session.flush()
    return record


def persist_discovery_run(
    session: Session,
    result: dict,
    *,
    source: str,
    source_fingerprint: str,
    execution_environment: dict,
    status: str,
    assessment_id: int | None = None,
    artifact_id: int | None = None,
    discovered_at: datetime | str | None = None,
    limitations: list | None = None,
) -> DiscoveryRun:
    """Record an observation in SQLite and let the caller commit or roll it back.

    A fixture fingerprint describes the executed fixture bytes supplied by the
    caller. Artifact provenance is checked directly against registered content;
    an assessment association is optional. This service does not execute source.
    Flush any pending ORM changes before calling this service.

    An existing caller transaction may encounter a SQLite busy or locked error
    when upgrading a read to a write. Roll back and retry the whole transaction.
    """
    if source not in ("controlled_fixture", "artifact_observation"):
        raise ValueError("Invalid discovery source")
    if not isinstance(source_fingerprint, str) or not re.fullmatch(r"[0-9a-f]{64}", source_fingerprint):
        raise ValueError("source_fingerprint must be a lowercase SHA-256 hex digest")
    if source == "controlled_fixture" and (assessment_id is not None or artifact_id is not None):
        raise ValueError("Controlled fixture observations cannot reference an artifact or assessment")
    if source == "artifact_observation" and assessment_id is None and artifact_id is None:
        raise ValueError("Artifact observations require an artifact_id or assessment_id")
    if not isinstance(execution_environment, dict) or not execution_environment:
        raise ValueError("execution_environment must be a nonempty JSON object")
    environment = _json_copy(execution_environment, "execution_environment", sort_keys=True)
    environment_hash = generate_fingerprint(environment)
    timestamp = _utc_timestamp(discovered_at)
    snapshot, profiles = _discovery_snapshot(result, status, limitations)

    # begin_nested flushes all pending ORM state before opening the savepoint.
    if session.new or session.dirty or session.deleted:
        raise ValueError("Flush pending session changes before persisting a discovery run")

    # Verify the engine before connection acquisition can emit a caller's SAVEPOINT.
    require_configured_sqlite(session.get_bind())
    if not session.in_transaction():
        session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})

    with session.begin_nested():
        require_discovery_integrity(session.connection())
        resolved_artifact_id = resolved_artifact_sha256 = None
        source_identity = {"source_fingerprint": source_fingerprint}
        if source == "artifact_observation":
            resolved_artifact_id, resolved_artifact_sha256 = _observation_artifact(
                session, artifact_id, assessment_id, source_fingerprint
            )
            source_identity = {
                "artifact_id": resolved_artifact_id,
                "artifact_sha256": resolved_artifact_sha256,
            }
        scope_key = generate_fingerprint({
            "version": 1, "source": source, "environment_hash": environment_hash, **source_identity,
        })
        scope = _get_or_add(
            session,
            DiscoveryScope,
            {
                "source": source,
                "source_fingerprint": source_fingerprint,
                "artifact_id": resolved_artifact_id,
                "artifact_sha256": resolved_artifact_sha256,
                "execution_environment": environment,
                "environment_hash": environment_hash,
                "scope_key": scope_key,
            },
            ("scope_key",),
        )
        run = session.scalars(select(DiscoveryRun).filter_by(
            scope_id=scope.id, discovery_hash=snapshot["discovery_hash"],
        )).one_or_none()
        if run is None:
            run = DiscoveryRun(
                scope_id=scope.id,
                first_seen_at=timestamp,
                last_seen_at=timestamp,
                observation_count=1,
                **snapshot,
            )
            _add_discovery_record(session, run)
            session.flush()
            for profile in profiles:
                profile_values = {"scope_id": scope.id, **profile}
                profile_values["tool_metadata"] = profile_values.pop("metadata")
                stored_profile = _get_or_add(
                    session,
                    ToolProfile,
                    profile_values,
                    ("scope_id", "profile_hash"),
                )
                _add_discovery_record(session, DiscoveryRunTool(
                    run_id=run.id, scope_id=scope.id, tool_profile_id=stored_profile.id, name=profile["name"],
                ))
        else:
            # Flushed ORM state participates in the caller's savepoint rollback.
            run.observation_count = DiscoveryRun.observation_count + 1
            run.last_seen_at = func.max(DiscoveryRun.last_seen_at, timestamp)
        if assessment_id is not None and session.get(AssessmentDiscovery, (assessment_id, run.id)) is None:
            _add_discovery_record(session, AssessmentDiscovery(assessment_id=assessment_id, run_id=run.id))
        session.flush()
        session.refresh(run, ("observation_count", "last_seen_at"))
    return run
