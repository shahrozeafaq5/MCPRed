"""Read-only inspection of persisted offline synthetic examples."""
import json
import math
import sqlite3
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from pydantic import BaseModel
from sqlalchemy import LargeBinary, case, cast, func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from database import get_db, require_configured_sqlite
from models import DiscoveryIntegrityError, DiscoveryRun
from .storage_models import GenerationRun, StoredCandidate, GenerationExample
from .storage_integrity import GenerationStorageError, require_generation_storage

router = APIRouter(tags=["generation"])
Database = Annotated[Session, Depends(get_db)]
RecordId = Annotated[int, Path(gt=0, le=2**63-1)]
PageLimit = Annotated[int, Query(ge=1, le=100)]
ExampleLimit = Annotated[int, Query(ge=1, le=16)]
PageOffset = Annotated[int, Query(ge=0, le=10000)]


class RunSummary(BaseModel):
    id: int
    discovery_run_id: int
    profile_id: int
    manifest_digest: str
    created_at: str


class RunDetail(RunSummary):
    report: dict
    events: list


class CandidateResponse(BaseModel):
    id: int
    profile_id: int
    manifest_digest: str
    candidate_hash: str
    arguments: dict


class ExampleResponse(BaseModel):
    position: int
    candidate: CandidateResponse
    bindings: list


class RunPage(BaseModel):
    items: list[RunSummary]
    total: int
    limit: int
    offset: int


class ExamplePage(BaseModel):
    items: list[ExampleResponse]
    total: int
    limit: int
    offset: int


class _MalformedStorage(Exception):
    pass


def _require_storage(connection):
    require_generation_storage(connection)


def _error(error):
    if isinstance(error, (DiscoveryIntegrityError, GenerationStorageError)):
        return HTTPException(503, "Generation storage migration required. See docs/generation-storage-integrity.md.")
    if isinstance(error, OperationalError):
        code = getattr(error.orig, "sqlite_errorcode", 0) or 0
        message = str(error.orig).lower()
        if (code & 255) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or any(
            word in message for word in ("database is locked", "database table is locked",
                                         "database schema is locked", "database is busy")
        ):
            return HTTPException(503, "Generation storage is busy", headers={"Retry-After": "1"})
    return HTTPException(500, "Generation storage read failed")


@contextmanager
def _read(db, response):
    try:
        require_configured_sqlite(db.get_bind())
        _require_storage(db.connection())
        response.headers["Cache-Control"] = "no-store"
        yield
    except HTTPException:
        db.rollback()
        raise
    except Exception as error:
        db.rollback()
        raise _error(error) from None


def _blob(column, maximum):
    # Refuse an oversized or non-BLOB payload before copying it to Python.
    return case(( (func.typeof(column) == "blob") & (func.length(column) <= maximum),
                  cast(column, LargeBinary)), else_=None)


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise _MalformedStorage
        result[key] = value
    return result


def _reject_constant(_):
    raise _MalformedStorage


def _finite_float(value):
    result = float(value)
    if not math.isfinite(result):
        raise _MalformedStorage
    return result


def _decode(raw, expected, maximum):
    if type(raw) is not bytes or len(raw) > maximum:
        raise _MalformedStorage
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                           parse_constant=_reject_constant, parse_float=_finite_float)
        if type(value) is not expected:
            raise _MalformedStorage
        # Ensure escaped lone surrogates cannot break response serialization.
        # Parsing is already bounded by the persisted byte ceiling.
        pending = [(value, 0)]
        while pending:
            item, depth = pending.pop()
            if depth > 64:
                raise _MalformedStorage
            if type(item) is str:
                item.encode("utf-8")
            elif type(item) is dict:
                for key, child in item.items():
                    key.encode("utf-8")
                    pending.append((child, depth+1))
            elif type(item) is list:
                pending.extend((child, depth+1) for child in item)
        return value
    except (ValueError, UnicodeError, RecursionError, OverflowError) as exc:
        raise _MalformedStorage from exc


_RUN_COLUMNS = (GenerationRun.id, GenerationRun.discovery_run_id, GenerationRun.profile_id,
                GenerationRun.manifest_digest, GenerationRun.created_at)
_CANDIDATE_COLUMNS = (StoredCandidate.id, StoredCandidate.profile_id, StoredCandidate.manifest_digest,
                      StoredCandidate.candidate_hash, _blob(StoredCandidate.arguments, 65536))


def _summary(row):
    return RunSummary(id=row[0], discovery_run_id=row[1], profile_id=row[2],
                      manifest_digest=row[3], created_at=row[4])


def _candidate(row):
    return CandidateResponse(id=row[0], profile_id=row[1], manifest_digest=row[2],
                             candidate_hash=row[3], arguments=_decode(row[4], dict, 65536))


def _run_page(db, limit, offset, discovery_run_id=None, profile_id=None):
    count = select(func.count()).select_from(GenerationRun)
    statement = select(*_RUN_COLUMNS)
    if discovery_run_id is not None:
        condition = GenerationRun.discovery_run_id == discovery_run_id
        count = count.where(condition)
        statement = statement.where(condition)
    if profile_id is not None:
        count = count.where(GenerationRun.profile_id == profile_id)
        statement = statement.where(GenerationRun.profile_id == profile_id)
    total = db.scalar(count)
    rows = db.execute(statement.order_by(GenerationRun.id.desc()).limit(limit).offset(offset))
    return RunPage(items=[_summary(row) for row in rows], total=total, limit=limit, offset=offset)


@router.get("/generation/runs", response_model=RunPage)
def list_generation_runs(db: Database, response: Response, limit: PageLimit=20, offset: PageOffset=0):
    with _read(db, response):
        return _run_page(db, limit, offset)


@router.get("/generation/runs/{run_id}", response_model=RunDetail)
def get_generation_run(run_id: RecordId, db: Database, response: Response):
    with _read(db, response):
        row = db.execute(select(*_RUN_COLUMNS, _blob(GenerationRun.report, 16384),
                                _blob(GenerationRun.events, 2097152))
                         .where(GenerationRun.id == run_id)).one_or_none()
        if row is None:
            raise HTTPException(404, "Generation run not found")
        return RunDetail(**_summary(row).model_dump(), report=_decode(row[5], dict, 16384),
                         events=_decode(row[6], list, 2097152))


@router.get("/generation/runs/{run_id}/examples", response_model=ExamplePage)
def list_generation_examples(run_id: RecordId, db: Database, response: Response,
                             limit: ExampleLimit=16, offset: PageOffset=0):
    with _read(db, response):
        if db.scalar(select(GenerationRun.id).where(GenerationRun.id == run_id)) is None:
            raise HTTPException(404, "Generation run not found")
        total = db.scalar(select(func.count()).select_from(GenerationExample)
                          .where(GenerationExample.run_id == run_id))
        rows = db.execute(select(GenerationExample.position, *_CANDIDATE_COLUMNS,
                                 _blob(GenerationExample.bindings, 65536))
                          .select_from(GenerationExample)
                          .join(StoredCandidate, (StoredCandidate.id == GenerationExample.candidate_id)
                                & (StoredCandidate.profile_id == GenerationExample.profile_id)
                                & (StoredCandidate.manifest_digest == GenerationExample.manifest_digest))
                          .join(GenerationRun, (GenerationRun.id == GenerationExample.run_id)
                                & (GenerationRun.profile_id == GenerationExample.profile_id)
                                & (GenerationRun.manifest_digest == GenerationExample.manifest_digest))
                          .where(GenerationExample.run_id == run_id)
                          .order_by(GenerationExample.position).limit(limit).offset(offset))
        items = [ExampleResponse(position=row[0], candidate=_candidate(row[1:6]),
                                 bindings=_decode(row[6], list, 65536)) for row in rows]
        if len(items) != min(limit, max(0, total-offset)):
            raise _MalformedStorage
        return ExamplePage(items=items, total=total, limit=limit, offset=offset)


@router.get("/generation/candidates/{candidate_id}", response_model=CandidateResponse)
def get_generation_candidate(candidate_id: RecordId, db: Database, response: Response):
    with _read(db, response):
        row = db.execute(select(*_CANDIDATE_COLUMNS).where(StoredCandidate.id == candidate_id)).one_or_none()
        if row is None:
            raise HTTPException(404, "Generation candidate not found")
        return _candidate(row)


@router.get("/discovery/runs/{run_id}/generation-runs", response_model=RunPage)
def list_discovery_generation_runs(run_id: RecordId, db: Database, response: Response,
                                   limit: PageLimit=20, offset: PageOffset=0, profile_id: int | None = None):
    with _read(db, response):
        if db.scalar(select(DiscoveryRun.id).where(DiscoveryRun.id == run_id)) is None:
            raise HTTPException(404, "Discovery run not found")
        return _run_page(db, limit, offset, run_id, profile_id)

# --- Offline arithmetic demonstration (UI) ---
from threading import Lock
from urllib.parse import urlsplit
from fastapi import Request
from pydantic import ConfigDict
from generation import Limits, Manifest, generate
from generation.canonical import InputLimit
from generation.persistence import generation_context, persist_generation

_demo_slot = Lock()
def _seed_context(db, run_id, profile_id):
    from asyncio import run
    import hashlib
    from discovery.api import _fixture_digest
    from discovery.profiler import profile_tool, generate_fingerprint
    from models import ArtifactContent, DiscoveryScope, ToolProfile, require_discovery_integrity
    from generation import SchemaValidator

    require_discovery_integrity(db.connection())
    try:
        context = generation_context(db, run_id, profile_id)
    except InputLimit as exc:
        raise HTTPException(404 if "association" in str(exc) else 422, str(exc)) from None
    validator = SchemaValidator(context.schema)
    reason = None
    profile = db.get(ToolProfile, profile_id)
    scope = db.get(DiscoveryScope, profile.scope_id) if profile is not None else None
    if context.discovery_status != "complete":
        reason = "Discovery is incomplete"
    elif validator.status != "supported":
        reason = validator.reason
    elif profile is None or scope is None:
        reason = "Stored tool profile or discovery scope is unavailable"
    elif context.source_kind == "controlled_fixture":
        from fixtures.sample_server import mcp
        # Re-verify only the repository-controlled fixture; never import uploaded code.
        if (scope.source_fingerprint != _fixture_digest() or
                profile.input_schema != context.schema or
                not any(tool.name == context.tool_name and
                        profile_tool(tool)["metadata_hash"] == profile.metadata_hash and
                        generate_fingerprint(tool.inputSchema) == context.schema_hash
                        for tool in run(mcp.list_tools()))):
            reason = "Stored declaration does not match the current bundled fixture"
    elif context.source_kind == "artifact_observation":
        content = db.get(ArtifactContent, scope.artifact_id) if type(scope.artifact_id) is int else None
        if (
            content is None
            or scope.artifact_sha256 != scope.source_fingerprint
            or content.sha256 != scope.artifact_sha256
            or hashlib.sha256(bytes(content.content)).hexdigest() != content.sha256
            or profile.input_schema != context.schema
            or generate_fingerprint(profile.input_schema) != context.schema_hash
            or not isinstance(profile.tool_metadata, dict)
            or profile.tool_metadata.get("inputSchema") != profile.input_schema
        ):
            reason = "Stored artifact declaration no longer matches its registered content and schema fingerprints"
    else:
        reason = "Unsupported discovery provenance"
    return context, dict(eligible=reason is None, reason=reason,
                         schema_support=validator.status, schema_reason=validator.reason)


@router.get("/generation/seeds/{run_id}/{profile_id}")
def seed_availability(run_id: RecordId, profile_id: RecordId, db: Database):
    try:
        return _seed_context(db, run_id, profile_id)[1]
    except (DiscoveryIntegrityError, OperationalError) as exc:
        raise _error(exc) from None


class ArithmeticDemoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ArithmeticDemoResponse(BaseModel):
    id: int
    example_count: int
    status: str


@router.post("/generation/seeds/{run_id}/{profile_id}", response_model=ArithmeticDemoResponse, status_code=201)
@router.post("/generation/demo/arithmetic/{run_id}/{profile_id}",
             response_model=ArithmeticDemoResponse, status_code=201)
def create_arithmetic_demo(run_id: RecordId, profile_id: RecordId,
                           body: ArithmeticDemoRequest, db: Database, response: Response, request: Request):
    """Persist a bounded example batch for the verified synthetic fixture declaration."""
    response.headers["Cache-Control"] = "no-store"
    origin = request.headers.get("origin")
    if origin:
        try:
            parsed = urlsplit(origin)
            allowed = (parsed.scheme in ("http", "https") and parsed.hostname in ("localhost", "127.0.0.1", "::1")
                       and parsed.username is None and parsed.password is None and not parsed.path
                       and not parsed.query and not parsed.fragment)
        except ValueError:
            allowed = False
        if not allowed:
            raise HTTPException(403, "Local demonstration only")
    if not _demo_slot.acquire(blocking=False):
        raise HTTPException(503, "Offline example demonstration is busy", headers={"Retry-After": "1"})
    try:
        require_configured_sqlite(db.get_bind())
        _require_storage(db.connection(execution_options={"sqlite_begin_mode": "IMMEDIATE"}))
        context, availability = _seed_context(db, run_id, profile_id)
        if not availability["eligible"]:
            raise HTTPException(422, availability["reason"])
        # No client-supplied schema, resources, payloads, mutation settings or execution options.
        limits = Limits(max_candidates=8, probe_quota=0)
        manifest = Manifest()
        result = generate(context, manifest, limits)
        if not result.candidates:
            raise HTTPException(409, "No schema-valid object examples within the generation budget")
        run = persist_generation(db, run_id, profile_id, result,
                                 manifest=manifest, limits=limits, synthetic_only=True)
        output = ArithmeticDemoResponse(id=run.id, example_count=len(result.candidates),
                                        status=result.report["status"])
        db.commit()
        return output
    except HTTPException:
        db.rollback()
        raise
    except Exception as error:
        db.rollback()
        mapped = _error(error)
        if mapped.status_code == 500:
            mapped = HTTPException(500, "Offline example storage failed")
        raise mapped from None
    finally:
        _demo_slot.release()
