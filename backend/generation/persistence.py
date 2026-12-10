"""Persist verified synthetic seed-generation observations without owning the commit."""
from datetime import datetime, timezone
import json

from sqlalchemy import LargeBinary, cast, func, select
from sqlalchemy import insert

from database import require_configured_sqlite
from models import DiscoveryRun, DiscoveryRunTool, DiscoveryScope, ToolProfile
from .canonical import InputLimit
from .contracts import Limits, Manifest, ToolContext
from .engine import Candidate, Result, generate
from .storage_models import GenerationExample, GenerationRun, StoredCandidate
from .storage_integrity import require_generation_storage


def generation_context(session, discovery_run_id, profile_id):
    """Bind the existing identity algorithm to a persisted scope and profile."""
    if any(type(i) is not int or not 0 < i <= 2**63-1 for i in (discovery_run_id, profile_id)):
        raise InputLimit("invalid discovery identifiers")
    schema_bytes = cast(ToolProfile.input_schema, LargeBinary)
    row = session.execute(
        select(DiscoveryScope.source, DiscoveryScope.scope_key, DiscoveryRun.status,
               ToolProfile.name, schema_bytes, ToolProfile.schema_hash, ToolProfile.profile_hash)
        .select_from(DiscoveryRunTool)
        .join(DiscoveryRun, DiscoveryRun.id == DiscoveryRunTool.run_id)
        .join(DiscoveryScope, DiscoveryScope.id == DiscoveryRun.scope_id)
        .join(ToolProfile, ToolProfile.id == DiscoveryRunTool.tool_profile_id)
        .where(DiscoveryRunTool.run_id == discovery_run_id, ToolProfile.id == profile_id,
               func.length(schema_bytes) <= 2 * 1024 * 1024)
    ).one_or_none()
    if row is None:
        raise InputLimit("unknown discovery/profile association or oversized stored schema")
    try:
        schema = json.loads(row[4])
    except (ValueError, RecursionError) as exc:
        raise InputLimit("invalid stored schema") from exc
    return ToolContext(source_kind=row[0], scope_fingerprint=row[1], discovery_status=row[2],
                       tool_name=row[3], schema=schema, schema_hash=row[5], profile_hash=row[6])


def _verified_inputs(result, limits, manifest):
    if type(result) is not Result or type(limits) is not Limits or type(manifest) is not Manifest:
        raise InputLimit("invalid generation contracts")
    limits = Limits(**{name: getattr(limits, name) for name in Limits.__dataclass_fields__})
    if limits.probe_quota:
        raise InputLimit("only offline example generation is supported")
    if type(manifest._data) is not bytes or len(manifest._data) > 262144:
        raise InputLimit("invalid manifest encoding")
    try:
        data = manifest.data
        checked = Manifest(environment_id=data["environment_id"], reset_mode=data["reset_mode"],
                           resources=data["resources"])
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise InputLimit("invalid manifest") from exc
    if checked._data != manifest._data:
        raise InputLimit("manifest identity mismatch")
    if (type(result.candidates) is not tuple or len(result.candidates) > limits.max_candidates
            or type(result._events) is not bytes or len(result._events) > limits.max_pool_bytes
            or type(result._report) is not bytes or len(result._report) > 16384):
        raise InputLimit("generation result size or type mismatch")
    total = len(result._events)
    for c in result.candidates:
        if (type(c) is not Candidate or type(c.depth) is not int or c.depth != 0
                or type(c._arguments) is not bytes or len(c._arguments) > limits.max_candidate_bytes
                or type(c._bindings) is not bytes or len(c._bindings) > 65536
                or any(type(h) is not str or len(h) != 64 for h in
                       (c.candidate_hash, c.context_identity, c.manifest_digest))):
            raise InputLimit("invalid generated example")
        total += len(c._arguments) + len(c._bindings)
    if total > limits.max_pool_bytes:
        raise InputLimit("generation pool size mismatch")
    return limits, checked


def persist_generation(session, discovery_run_id, profile_id, result, *, manifest, limits, synthetic_only):
    """Record one observation. synthetic_only is a caller declaration of data origin."""
    if synthetic_only is not True:
        raise InputLimit("synthetic inputs required")
    limits, manifest = _verified_inputs(result, limits, manifest)
    require_configured_sqlite(session.get_bind())
    if session.new or session.dirty or session.deleted:
        raise ValueError("Flush pending session changes before persisting generation")
    if not session.in_transaction():
        session.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"})
    with session.begin_nested():
        require_generation_storage(session.connection())
        context = generation_context(session, discovery_run_id, profile_id)
        # Replay verifies provenance and diagnostics even for empty/partial results.
        # Compare bounded immutable representations without parsing caller JSON.
        expected = generate(context, manifest, limits)
        if (expected._report != result._report or expected._events != result._events
                or expected.candidates != result.candidates):
            raise InputLimit("result differs from verified offline generation")
        scope = dict(profile_id=profile_id, manifest_digest=manifest.fingerprint)
        run = GenerationRun(discovery_run_id=discovery_run_id, **scope,
                            created_at=datetime.now(timezone.utc).isoformat(),
                            report=expected._report, events=expected._events)
        session.add(run)
        session.flush()
        for position, candidate in enumerate(expected.candidates):
            key = dict(**scope, candidate_hash=candidate.candidate_hash)
            # The run was flushed above, so this SQLite transaction already owns
            # the write reservation. Reuse an existing row without attempting a
            # conflicting insert; v2 guards reject all candidate replacements.
            stored = session.execute(select(StoredCandidate.id, StoredCandidate.arguments)
                                     .filter_by(**key)).one_or_none()
            if stored is None:
                session.execute(insert(StoredCandidate).values(**key, arguments=candidate._arguments))
                stored = session.execute(select(StoredCandidate.id, StoredCandidate.arguments)
                                         .filter_by(**key)).one()
            stored_id, raw = stored
            if raw != candidate._arguments:
                raise InputLimit("stored candidate identity collision")
            session.add(GenerationExample(run_id=run.id, position=position, candidate_id=stored_id,
                                          **scope, bindings=candidate._bindings))
        session.flush()
    return run
