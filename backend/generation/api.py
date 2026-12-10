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
from models import DiscoveryIntegrityError, DiscoveryRun, require_discovery_integrity
from .storage_models import GenerationRun, StoredCandidate, GenerationExample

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


_REQUIRED_OBJECTS = {
    ("table", "generation_runs", "generation_runs"),
    ("table", "generated_candidates", "generated_candidates"),
    ("table", "generation_examples", "generation_examples"),
    ("trigger", "immutable_generation_runs", "generation_runs"),
    ("trigger", "immutable_generated_candidates", "generated_candidates"),
    ("trigger", "immutable_generation_examples", "generation_examples"),
    ("trigger", "generation_guard_candidate_insert", "generated_candidates"),
    ("trigger", "generation_guard_profile", "tool_profiles"),
}


class _MissingStorage(Exception):
    pass


class _MalformedStorage(Exception):
    pass


def _require_storage(connection):
    require_discovery_integrity(connection)
    # A presence check for the explicit 3B installation, not a full DB audit.
    rows = connection.exec_driver_sql(
        "SELECT type, name, tbl_name FROM main.sqlite_master "
        "WHERE name IN ('generation_runs','generated_candidates','generation_examples',"
        "'immutable_generation_runs','immutable_generated_candidates',"
        "'immutable_generation_examples','generation_guard_candidate_insert',"
        "'generation_guard_profile')"
    )
    if not _REQUIRED_OBJECTS.issubset(set(map(tuple, rows))):
        raise _MissingStorage


def _error(error):
    if isinstance(error, (DiscoveryIntegrityError, _MissingStorage)):
        return HTTPException(503, "Generation storage migration required. See docs/generation-persistence.md.")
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


def _run_page(db, limit, offset, discovery_run_id=None):
    count = select(func.count()).select_from(GenerationRun)
    statement = select(*_RUN_COLUMNS)
    if discovery_run_id is not None:
        condition = GenerationRun.discovery_run_id == discovery_run_id
        count = count.where(condition)
        statement = statement.where(condition)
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
                                   limit: PageLimit=20, offset: PageOffset=0):
    with _read(db, response):
        if db.scalar(select(DiscoveryRun.id).where(DiscoveryRun.id == run_id)) is None:
            raise HTTPException(404, "Discovery run not found")
        return _run_page(db, limit, offset, run_id)
